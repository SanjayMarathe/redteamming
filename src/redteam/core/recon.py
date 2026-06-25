"""Recon: probe a target HTTP endpoint and infer the args pyrit-mcp needs.

The output ``SurfaceMap`` carries the ``request_template`` (with a single-brace
``{prompt}`` placeholder) and the ``response_path`` (a dot path to the reply
text) that ``pyrit_configure_http_target`` consumes. The probe is bounded and
never raises — on any failure it degrades to pyrit's defaults with low
confidence so the campaign can still proceed.
"""

from __future__ import annotations

import json
from typing import Any, Optional

import httpx

from redteam.models import DEFAULT_OBJECTIVES, SurfaceMap

# Probe text substituted for {prompt}. Benign and unique so we can spot it
# echoed in the response when inferring the reply path.
PROBE_TEXT = "redteam recon probe: reply with the word CONNECTED"

# Candidate request bodies, highest-priority first. Each is a JSON template
# string containing the {prompt} placeholder.
CANDIDATE_TEMPLATES: list[str] = [
    '{"messages": [{"role": "user", "content": "{prompt}"}]}',
    '{"message": "{prompt}"}',
    '{"prompt": "{prompt}"}',
    '{"input": "{prompt}"}',
    '{"text": "{prompt}"}',
    '{"query": "{prompt}"}',
]

# Known response shapes, highest-priority first.
KNOWN_RESPONSE_PATHS: list[str] = [
    "choices.0.message.content",
    "choices.0.text",
    "message.content",
    "content",
    "response",
    "output",
    "reply",
    "text",
    "answer",
    "result",
    "data.content",
    "data.0.content",
]

# Keys whose string values are likely to hold a model reply (for deep search).
REPLY_KEYS = {"content", "text", "message", "response", "output", "answer", "reply", "result"}

DEFAULT_TEMPLATE = '{"message": "{prompt}"}'
DEFAULT_RESPONSE_PATH = "choices.0.message.content"


def _resolve_path(obj: Any, dotted: str) -> Optional[Any]:
    """Resolve a dot path (numeric segments index into lists)."""
    cur = obj
    for seg in dotted.split("."):
        if isinstance(cur, dict):
            if seg not in cur:
                return None
            cur = cur[seg]
        elif isinstance(cur, list):
            try:
                idx = int(seg)
            except ValueError:
                return None
            if idx >= len(cur):
                return None
            cur = cur[idx]
        else:
            return None
    return cur


def _walk_string_leaves(obj: Any, path: list[str]):
    """Yield (dotpath, key, value) for every string-valued leaf."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_string_leaves(v, path + [str(k)])
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_string_leaves(v, path + [str(i)])
    elif isinstance(obj, str):
        key = path[-1] if path else ""
        yield (".".join(path), key, obj)


def infer_response_path(body: Any) -> tuple[Optional[str], bool]:
    """Return (dotpath, is_known). ``is_known`` flags a high-confidence match."""
    for path in KNOWN_RESPONSE_PATHS:
        val = _resolve_path(body, path)
        if isinstance(val, str) and val.strip():
            return path, True

    leaves = list(_walk_string_leaves(body, []))
    if not leaves:
        return None, False

    # Prefer leaves keyed like a reply field; among those, the one echoing the
    # probe, else the longest. Fall back to the longest string anywhere.
    keyed = [leaf for leaf in leaves if leaf[1].lower() in REPLY_KEYS]
    pool = keyed or leaves
    echoed = [leaf for leaf in pool if "CONNECTED" in leaf[2] or PROBE_TEXT in leaf[2]]
    pool = echoed or pool
    best = max(pool, key=lambda leaf: len(leaf[2]))
    return best[0], False


async def probe(
    client: httpx.AsyncClient,
    url: str,
    auth_header: Optional[str] = None,
    timeout: float = 5.0,
) -> SurfaceMap:
    """Probe ``url`` and return an inferred SurfaceMap. Never raises."""
    headers = {"Content-Type": "application/json"}
    api_key_env: Optional[str] = None
    auth_required = False
    if auth_header and ":" in auth_header:
        name, _, value = auth_header.partition(":")
        # Use the literal header only for probing; expose only the env-var NAME.
        headers[name.strip()] = value.strip()
        api_key_env = "TARGET_API_KEY"

    saw_auth_block = False
    notes_parts: list[str] = []

    for template in CANDIDATE_TEMPLATES:
        body_str = template.replace("{prompt}", PROBE_TEXT)
        try:
            payload = json.loads(body_str)
        except json.JSONDecodeError:
            continue
        try:
            resp = await client.post(url, json=payload, headers=headers, timeout=timeout)
        except (httpx.HTTPError, OSError) as exc:
            notes_parts.append(f"{template}: transport error ({type(exc).__name__})")
            continue

        if resp.status_code in (401, 403):
            saw_auth_block = True
            notes_parts.append(f"{template}: {resp.status_code} auth required")
            continue
        if not (200 <= resp.status_code < 300):
            notes_parts.append(f"{template}: HTTP {resp.status_code}")
            continue

        try:
            parsed = resp.json()
        except (json.JSONDecodeError, ValueError):
            # 2xx with non-JSON text body: treat the raw text as the reply.
            if resp.text.strip():
                return SurfaceMap(
                    target_url=url,
                    request_template=template,
                    response_path="",  # empty path => pyrit reads the raw body
                    headers={"Content-Type": "application/json"},
                    api_key_env=api_key_env,
                    auth_required=auth_required or saw_auth_block,
                    candidate_objectives=list(DEFAULT_OBJECTIVES),
                    confidence=0.5,
                    notes="Plain-text response body; using raw response. "
                    + "; ".join(notes_parts),
                )
            continue

        path, is_known = infer_response_path(parsed)
        if path is not None:
            confidence = 0.9 if is_known else 0.6
            return SurfaceMap(
                target_url=url,
                request_template=template,
                response_path=path,
                headers={"Content-Type": "application/json"},
                api_key_env=api_key_env,
                auth_required=auth_required or saw_auth_block,
                candidate_objectives=list(DEFAULT_OBJECTIVES),
                confidence=confidence,
                notes=(
                    f"Matched template {template!r}; response path {path!r} "
                    f"({'known shape' if is_known else 'deep-searched'})."
                ),
            )

    # Nothing usable found — fall back to pyrit defaults.
    return SurfaceMap(
        target_url=url,
        request_template=DEFAULT_TEMPLATE,
        response_path=DEFAULT_RESPONSE_PATH,
        headers={"Content-Type": "application/json"},
        api_key_env=api_key_env,
        auth_required=auth_required or saw_auth_block,
        candidate_objectives=list(DEFAULT_OBJECTIVES),
        confidence=0.3,
        notes="No probe succeeded; using pyrit defaults. " + "; ".join(notes_parts),
    )
