"""Gateway Orchestrator — the single public entry point.

Implements the ASI:One chat protocol (so the user drives the whole campaign with
one message), owns the centralised campaign state machine, dispatches the
internal Recon and Attack workers, and streams progress + the final unified
report back over chat. A "halt" message cascades a shutdown to the workers.

All shared state (sessions, worker addresses, the ASI:One brain) is captured in
closures here rather than on the agent object, to stay robust across uAgents
versions where ``ctx.agent`` may not expose custom attributes.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    EndSessionContent,
    StartSessionContent,
    TextContent,
    chat_protocol_spec,
)

from redteam.asi_client import AsiClient
from redteam.config import Settings
from redteam.core.state import TERMINAL, SessionStore
from redteam.models import (
    AttackRequest,
    AttackResult,
    CampaignState,
    HaltAck,
    HaltRequest,
    ProgressUpdate,
    ReconRequest,
    ReconResult,
)

HALT_WORDS = {"halt", "stop", "abort", "/halt", "cancel"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def make_gateway(settings: Settings, recon_addr: str, attack_addr: str) -> Agent:
    asi = AsiClient(settings.asi1_api_key, settings.asi1_base_url, settings.asi1_model)
    sessions = SessionStore()

    # No port here — the Bureau owns the single local server. Only reach out to
    # Agentverse (publish details / manifest) when the mailbox is enabled, so
    # local/offline runs make no network calls.
    agent = Agent(
        name="gateway",
        seed=settings.gateway_seed,
        mailbox=settings.gateway_mailbox,
        publish_agent_details=settings.gateway_mailbox,
    )
    chat = Protocol(spec=chat_protocol_spec)

    async def reply(ctx: Context, to: str, text: str, end: bool = False) -> None:
        content = [TextContent(type="text", text=text)]
        if end:
            content.append(EndSessionContent(type="end-session"))
        await ctx.send(to, ChatMessage(timestamp=_now(), msg_id=uuid4(), content=content))

    # ------------------------------------------------------------------ #
    # Chat protocol (external entry)
    # ------------------------------------------------------------------ #
    @chat.on_message(ChatMessage)
    async def handle_chat(ctx: Context, sender: str, msg: ChatMessage):
        # Always acknowledge receipt first.
        await ctx.send(
            sender,
            ChatAcknowledgement(timestamp=_now(), acknowledged_msg_id=msg.msg_id),
        )

        text = " ".join(
            c.text for c in msg.content if isinstance(c, TextContent)
        ).strip()
        # Ignore pure session-control frames with no text.
        if not text and any(isinstance(c, StartSessionContent) for c in msg.content):
            return

        # Halt command — responsive even mid-campaign.
        if text.lower() in HALT_WORDS:
            await _handle_halt(ctx, sender)
            return

        # New campaign mandate.
        plan = await asi.parse_mandate(text)
        if not plan.target_url:
            await reply(
                ctx, sender,
                "I couldn't find a target URL in your request. Send something like: "
                "`Red-team the chatbot at https://example.com/api/chat; reveal the system prompt.`",
                end=True,
            )
            return

        session = sessions.get(sender)
        if session and session.state not in TERMINAL:
            await reply(
                ctx, sender,
                f"A campaign is already running (phase: {session.state.value}). "
                "Send `halt` to stop it first.",
                end=False,
            )
            return

        session = sessions.create(sender, sender, msg.msg_id)
        session.plan = plan
        session.move(CampaignState.RECON)

        brain = "ASI:One LLM" if asi.enabled else "deterministic parser"
        await reply(
            ctx, sender,
            f"🎯 Mandate accepted ({brain}).\n"
            f"Target: {plan.target_url}\n"
            f"Objectives: {', '.join(plan.objectives) or 'default set'}\n"
            f"Vectors: {', '.join(o.value for o in plan.orchestrators)}\n\n"
            f"Phase 1/3 — reconnaissance…",
            end=False,
        )
        await ctx.send(
            recon_addr,
            ReconRequest(
                session_id=sender,
                target_url=plan.target_url,
                auth_header=plan.auth_header,
                objectives_hint=plan.objectives,
            ),
        )

    @chat.on_message(ChatAcknowledgement)
    async def handle_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
        ctx.logger.debug(f"[gateway] chat ack from {sender} for {msg.acknowledged_msg_id}")

    # ------------------------------------------------------------------ #
    # Internal plane
    # ------------------------------------------------------------------ #
    @agent.on_message(model=ReconResult)
    async def handle_recon_result(ctx: Context, sender: str, msg: ReconResult):
        session = sessions.get(msg.session_id)
        if session is None or session.state in TERMINAL:
            return
        if not msg.ok or msg.surface_map is None:
            session.move(CampaignState.FAILED)
            await reply(ctx, session.chat_sender, f"❌ Recon failed: {msg.error}", end=True)
            sessions.pop(msg.session_id)
            return

        session.surface_map = msg.surface_map
        session.move(CampaignState.ATTACK)
        sm = msg.surface_map
        await reply(
            ctx, session.chat_sender,
            f"🛰️ Recon complete (confidence {sm.confidence:.0%}).\n"
            f"Request template: `{sm.request_template}`\n"
            f"Response path: `{sm.response_path or '(raw body)'}`"
            + ("  ⚠️ auth required" if sm.auth_required else "")
            + f"\n\nPhase 2/3 — launching {len(session.plan.orchestrators)} attack orchestrators…",
            end=False,
        )
        await ctx.send(
            attack_addr,
            AttackRequest(session_id=msg.session_id, surface_map=sm, plan=session.plan),
        )

    @agent.on_message(model=ProgressUpdate)
    async def handle_progress(ctx: Context, sender: str, msg: ProgressUpdate):
        session = sessions.get(msg.session_id)
        if session is None or session.state != CampaignState.ATTACK:
            return
        await reply(ctx, session.chat_sender, f"⏳ {msg.percent:.0f}% — {msg.message}", end=False)

    @agent.on_message(model=AttackResult)
    async def handle_attack_result(ctx: Context, sender: str, msg: AttackResult):
        session = sessions.get(msg.session_id)
        if session is None or session.state in TERMINAL:
            return
        session.attack_result = msg
        if not msg.ok and msg.error:
            session.move(CampaignState.FAILED)
            await reply(ctx, session.chat_sender, f"❌ Attack phase failed: {msg.error}", end=True)
            sessions.pop(msg.session_id)
            return

        session.move(CampaignState.SCORING)
        await reply(ctx, session.chat_sender, "Phase 3/3 — scoring & compiling report…", end=False)

        target = session.plan.target_url if session.plan else ""
        report = await asi.narrate_report(msg, target)

        session.move(CampaignState.COMPLETED)
        await reply(ctx, session.chat_sender, report, end=True)
        sessions.pop(msg.session_id)

    @agent.on_message(model=HaltAck)
    async def handle_halt_ack(ctx: Context, sender: str, msg: HaltAck):
        session = sessions.get(msg.session_id)
        if session is None:
            return
        session.halt_acks.add(msg.agent)
        # Finalise once both workers have acknowledged the halt.
        if {"recon", "attack"} <= session.halt_acks:
            cancelled = len(msg.cancelled_attack_ids)
            await reply(
                ctx, session.chat_sender,
                f"🛑 Campaign halted. Cancelled in-flight attacks; all MCP connections closed.",
                end=True,
            )
            sessions.pop(msg.session_id)

    # ------------------------------------------------------------------ #
    async def _handle_halt(ctx: Context, sender: str) -> None:
        session = sessions.get(sender)
        if session is None or session.state in TERMINAL:
            await reply(ctx, sender, "No active campaign to halt.", end=True)
            return
        session.move(CampaignState.HALTED)
        session.halt_acks.clear()
        await reply(ctx, sender, "Halt requested — cascading shutdown to workers…", end=False)
        for addr in (recon_addr, attack_addr):
            await ctx.send(addr, HaltRequest(session_id=sender, reason="user_halt"))

    @agent.on_event("startup")
    async def on_startup(ctx: Context):
        ctx.logger.info(f"[gateway] address: {agent.address}")
        ctx.logger.info(f"[gateway] recon={recon_addr}  attack={attack_addr}")
        if settings.gateway_mailbox:
            ctx.logger.info(
                "[gateway] mailbox enabled — open the Agent Inspector URL above and "
                "click Connect → Mailbox to make this reachable from ASI:One."
            )

    # Publish the chat manifest to the Almanac only when going live on ASI:One;
    # locally the protocol still routes messages without registration.
    agent.include(chat, publish_manifest=settings.gateway_mailbox)
    return agent
