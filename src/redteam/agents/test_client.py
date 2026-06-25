"""Local test client — an internal agent that exercises the exact ASI:One chat
path against the Gateway, with zero Agentverse dependency.

Used by ``main()`` for a one-command local demo (set DEMO_MANDATE) and by the
end-to-end test. It sends one mandate on startup, records everything the Gateway
streams back, and prints an ``E2E_COMPLETE`` sentinel (plus sets ``done``) when
the final EndSessionContent arrives.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    EndSessionContent,
    TextContent,
    chat_protocol_spec,
)


@dataclass
class ClientState:
    received: list[str] = field(default_factory=list)
    acks: int = 0
    done: threading.Event = field(default_factory=threading.Event)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def make_test_client(
    gateway_addr: str,
    mandate: str,
    seed: str = "redteam-test-client-seed",
    halt_after: float = 0.0,
) -> tuple[Agent, ClientState]:
    agent = Agent(name="test-client", seed=seed)
    state = ClientState()
    chat = Protocol(spec=chat_protocol_spec)

    async def _send_text(ctx: Context, text: str) -> None:
        await ctx.send(
            gateway_addr,
            ChatMessage(timestamp=_now(), msg_id=uuid4(), content=[TextContent(type="text", text=text)]),
        )

    @agent.on_event("startup")
    async def kick(ctx: Context):
        ctx.logger.info(f"[client] sending mandate to {gateway_addr}")
        await _send_text(ctx, mandate)
        if halt_after > 0:
            async def _halt():
                await asyncio.sleep(halt_after)
                ctx.logger.info("[client] sending HALT")
                await _send_text(ctx, "halt")

            asyncio.create_task(_halt())

    @chat.on_message(ChatMessage)
    async def on_msg(ctx: Context, sender: str, msg: ChatMessage):
        await ctx.send(
            sender, ChatAcknowledgement(timestamp=_now(), acknowledged_msg_id=msg.msg_id)
        )
        texts = [c.text for c in msg.content if isinstance(c, TextContent)]
        ended = any(isinstance(c, EndSessionContent) for c in msg.content)
        for t in texts:
            state.received.append(t)
            ctx.logger.info(f"[client] <<<\n{t}\n")
        if ended:
            state.done.set()
            print("E2E_COMPLETE", flush=True)
            sys.stdout.flush()

    @chat.on_message(ChatAcknowledgement)
    async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
        state.acks += 1

    agent.include(chat)
    return agent, state
