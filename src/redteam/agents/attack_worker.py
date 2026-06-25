"""Attack/Mutation Worker — internal agent (no mailbox).

Acts as an MCP client to pyrit-mcp. On ``AttackRequest`` it spawns a background
asyncio task running ``PyritMcpRunner`` and returns from the handler immediately,
so the worker mailbox stays free to receive ``HaltRequest`` mid-campaign.

Cascading shutdown is two-layered: the per-session ``cancel`` event (checked each
poll iteration → graceful ``pyrit_cancel_attack`` + clean stdio teardown) plus
``task.cancel()`` to preempt a blocked await.
"""

from __future__ import annotations

import asyncio

from uagents import Agent, Context

from redteam.config import Settings, build_transport
from redteam.core.mcp_runner import PyritMcpRunner
from redteam.models import (
    AttackRequest,
    AttackResult,
    CampaignState,
    HaltAck,
    HaltRequest,
    ProgressUpdate,
)


def make_attack_worker(settings: Settings) -> Agent:
    worker = Agent(name="attack", seed=settings.attack_seed)

    # Per-session bookkeeping so Halt can find in-flight work.
    tasks: dict[str, asyncio.Task] = {}
    cancels: dict[str, asyncio.Event] = {}
    runners: dict[str, PyritMcpRunner] = {}

    @worker.on_message(model=AttackRequest)
    async def on_attack(ctx: Context, sender: str, req: AttackRequest):
        ctx.logger.info(f"[attack] launching campaign {req.session_id}")
        cancel = asyncio.Event()
        cancels[req.session_id] = cancel

        async def progress(snapshot: dict):
            await ctx.send(
                sender,
                ProgressUpdate(
                    session_id=req.session_id,
                    phase=CampaignState.ATTACK,
                    message=snapshot["text"],
                    percent=snapshot["pct"],
                ),
            )

        runner = PyritMcpRunner(
            transport=build_transport(settings),
            plan=req.plan,
            surface_map=req.surface_map,
            cancel=cancel,
            scorer_model=settings.scorer_model,
            scorer_base_url=settings.scorer_base_url,
            on_progress=progress,
            poll_interval=settings.poll_interval_seconds,
            poll_timeout=settings.poll_timeout_seconds,
        )
        runners[req.session_id] = runner

        async def _run():
            try:
                result = await runner.run()
                out = AttackResult(
                    session_id=req.session_id,
                    ok=result.ok,
                    results=result.results,
                    report_markdown=result.report_markdown,
                    error=result.error,
                )
            except asyncio.CancelledError:
                out = AttackResult(session_id=req.session_id, ok=False, error="halted")
            except Exception as exc:
                ctx.logger.exception("[attack] campaign failed")
                out = AttackResult(session_id=req.session_id, ok=False, error=str(exc))
            finally:
                tasks.pop(req.session_id, None)
                cancels.pop(req.session_id, None)
                runners.pop(req.session_id, None)
            try:
                await ctx.send(sender, out)
            except Exception:
                ctx.logger.warning("[attack] could not deliver AttackResult (post-halt)")

        tasks[req.session_id] = asyncio.create_task(_run())

    @worker.on_message(model=HaltRequest)
    async def on_halt(ctx: Context, sender: str, req: HaltRequest):
        ctx.logger.info(f"[attack] halt for {req.session_id}")
        runner = runners.get(req.session_id)
        live_ids = list(runner.live_attack_ids) if runner else []

        cancel = cancels.get(req.session_id)
        if cancel is not None:
            cancel.set()  # graceful: poll loop cancels in-flight ids + closes session
        task = tasks.get(req.session_id)
        if task is not None:
            task.cancel()  # backup: preempt a blocked await

        await ctx.send(
            sender,
            HaltAck(session_id=req.session_id, agent="attack", cancelled_attack_ids=live_ids),
        )

    return worker
