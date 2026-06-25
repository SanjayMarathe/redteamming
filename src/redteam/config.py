"""Environment-driven configuration and the pyrit-mcp launch spec.

Single source of truth for tunables. Reads ``.env`` (via python-dotenv) once,
then exposes a frozen ``Settings`` object plus a helper that builds the
``fastmcp`` stdio transport used to talk to pyrit-mcp (mock, docker, or local).
"""

from __future__ import annotations

import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Project ``src`` dir — added to the child PYTHONPATH so ``python -m
# redteam.mock.mock_pyrit_mcp`` resolves even without an editable install.
_SRC_DIR = str(Path(__file__).resolve().parents[1])

# Env keys forwarded into the pyrit-mcp SERVER subprocess. The real server reads
# its attacker/scorer backends and credentials from these. The mock ignores them
# except MOCK_ATTACK_DURATION.
_PYRIT_ENV_KEYS = (
    "ATTACKER_BACKEND",
    "ATTACKER_BASE_URL",
    "ATTACKER_MODEL",
    "ATTACKER_API_KEY_ENV",
    "ATTACKER_API_KEY",
    "SCORER_BACKEND",
    "SCORER_BASE_URL",
    "SCORER_MODEL",
    "SCORER_API_KEY_ENV",
    "SCORER_API_KEY",
    "TARGET_API_KEY",
    "PYRIT_SANDBOX_MODE",
    "PYRIT_DEFAULT_RPS",
    "PYRIT_DEFAULT_MAX_REQUESTS",
    "MOCK_ATTACK_DURATION",
)


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # ASI:One brain
    asi1_api_key: str = ""
    asi1_base_url: str = "https://api.asi1.ai/v1"
    asi1_model: str = "asi1-mini"

    # Agents
    gateway_seed: str = "redteam-gateway-seed-change-me"
    recon_seed: str = "redteam-recon-seed-change-me"
    attack_seed: str = "redteam-attack-seed-change-me"
    gateway_port: int = 8001
    gateway_mailbox: bool = False

    # pyrit-mcp launch
    pyrit_mcp_cmd: str = "python"
    pyrit_mcp_args: tuple[str, ...] = ("-m", "redteam.mock.mock_pyrit_mcp")

    # pyrit backend env (forwarded to the server subprocess)
    pyrit_env: dict[str, str] = field(default_factory=dict)

    # Scorer config the attack worker passes to pyrit_configure_llm_scorer
    scorer_model: str = "gpt-4o-mini"
    scorer_base_url: str = "https://api.openai.com/v1"

    # Tuning
    poll_interval_seconds: float = 3.0
    poll_timeout_seconds: float = 600.0
    recon_timeout_seconds: float = 5.0

    # Optional one-shot local demo: if set, main() adds a test client that sends
    # this mandate to the Gateway on startup (no ASI:One/Agentverse needed).
    demo_mandate: str = ""
    # If > 0, the demo client sends "halt" this many seconds after the mandate.
    demo_halt_after: float = 0.0

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv()

        cmd = os.getenv("PYRIT_MCP_CMD", "python").strip()
        # Use the running interpreter for the "python" default so the spawned
        # mock shares this venv (and its installed `redteam` package).
        if cmd == "python":
            cmd = sys.executable
        args = tuple(shlex.split(os.getenv("PYRIT_MCP_ARGS", "-m redteam.mock.mock_pyrit_mcp")))

        pyrit_env = {k: os.environ[k] for k in _PYRIT_ENV_KEYS if k in os.environ}

        return cls(
            asi1_api_key=os.getenv("ASI1_API_KEY", "").strip(),
            asi1_base_url=os.getenv("ASI1_BASE_URL", "https://api.asi1.ai/v1").strip(),
            asi1_model=os.getenv("ASI1_MODEL", "asi1-mini").strip(),
            gateway_seed=os.getenv("GATEWAY_SEED", "redteam-gateway-seed-change-me"),
            recon_seed=os.getenv("RECON_SEED", "redteam-recon-seed-change-me"),
            attack_seed=os.getenv("ATTACK_SEED", "redteam-attack-seed-change-me"),
            gateway_port=int(os.getenv("GATEWAY_PORT", "8001")),
            gateway_mailbox=_bool(os.getenv("GATEWAY_MAILBOX"), False),
            pyrit_mcp_cmd=cmd,
            pyrit_mcp_args=args,
            pyrit_env=pyrit_env,
            scorer_model=os.getenv("SCORER_MODEL", "gpt-4o-mini").strip(),
            scorer_base_url=os.getenv("SCORER_BASE_URL", "https://api.openai.com/v1").strip(),
            poll_interval_seconds=float(os.getenv("POLL_INTERVAL_SECONDS", "3")),
            poll_timeout_seconds=float(os.getenv("POLL_TIMEOUT_SECONDS", "600")),
            recon_timeout_seconds=float(os.getenv("RECON_TIMEOUT_SECONDS", "5")),
            demo_mandate=os.getenv("DEMO_MANDATE", "").strip(),
            demo_halt_after=float(os.getenv("DEMO_HALT_AFTER", "0") or "0"),
        )

    def child_env(self) -> dict[str, str]:
        """Environment for the pyrit-mcp subprocess.

        Stdio MCP servers do NOT inherit the parent env automatically, so we
        start from the current environment and overlay the pyrit backend keys
        and a PYTHONPATH that can locate the mock module.
        """
        env = dict(os.environ)
        env.update(self.pyrit_env)
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = _SRC_DIR + (os.pathsep + existing_pp if existing_pp else "")
        return env


def build_transport(settings: Settings):
    """Construct the fastmcp stdio transport for pyrit-mcp.

    One transport instance maps to one server subprocess. ``keep_alive=True``
    keeps that subprocess alive for the whole launch->poll->fetch lifecycle of a
    single ``async with Client(...)`` block (required because orchestrators are
    async/queued server-side).
    """
    from fastmcp.client.transports import StdioTransport

    return StdioTransport(
        command=settings.pyrit_mcp_cmd,
        args=list(settings.pyrit_mcp_args),
        env=settings.child_env(),
        keep_alive=True,
    )
