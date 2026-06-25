"""Recon Worker — internal agent (no mailbox).

On ``ReconRequest`` it probes the target with httpx and returns a ``SurfaceMap``
the Gateway bundles into the ``AttackRequest`` (shared-context passing). Recon is
fast, so ``HaltRequest`` is effectively a no-op that just acks.
"""

from __future__ import annotations

import httpx
from uagents import Agent, Context

from redteam.config import Settings
from redteam.core.recon import probe
from redteam.models import HaltAck, HaltRequest, ReconRequest, ReconResult


def make_recon_worker(settings: Settings) -> Agent:
    worker = Agent(name="recon", seed=settings.recon_seed)

    @worker.on_message(model=ReconRequest)
    async def on_recon(ctx: Context, sender: str, req: ReconRequest):
        ctx.logger.info(f"[recon] probing {req.target_url}")
        try:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                surface = await probe(
                    client, req.target_url, req.auth_header, settings.recon_timeout_seconds
                )
            # Supplement candidate objectives with any hints from the mandate.
            for hint in req.objectives_hint:
                if hint not in surface.candidate_objectives:
                    surface.candidate_objectives.append(hint)
            ctx.logger.info(
                f"[recon] template={surface.request_template} "
                f"path={surface.response_path!r} confidence={surface.confidence}"
            )
            await ctx.send(
                sender, ReconResult(session_id=req.session_id, ok=True, surface_map=surface)
            )
        except Exception as exc:  # never crash the worker
            ctx.logger.exception("[recon] failed")
            await ctx.send(
                sender, ReconResult(session_id=req.session_id, ok=False, error=str(exc))
            )

    @worker.on_message(model=HaltRequest)
    async def on_halt(ctx: Context, sender: str, req: HaltRequest):
        await ctx.send(
            sender, HaltAck(session_id=req.session_id, agent="recon", cancelled_attack_ids=[])
        )

    return worker
