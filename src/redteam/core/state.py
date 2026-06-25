"""Centralised campaign state machine for the Gateway.

The Gateway is the single entry point and the sole owner of campaign state.
``SessionStore`` keeps one ``CampaignSession`` per chat peer; ``transition``
guards every phase change against the ``ALLOWED`` table.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from redteam.models import AttackResult, CampaignPlan, CampaignState, SurfaceMap


class InvalidTransition(Exception):
    """Raised when a campaign is asked to move to a disallowed state."""


# Allowed forward transitions. COMPLETED / HALTED / FAILED are terminal.
ALLOWED: dict[CampaignState, set[CampaignState]] = {
    CampaignState.INIT: {CampaignState.RECON, CampaignState.HALTED, CampaignState.FAILED},
    CampaignState.RECON: {CampaignState.ATTACK, CampaignState.HALTED, CampaignState.FAILED},
    CampaignState.ATTACK: {CampaignState.SCORING, CampaignState.HALTED, CampaignState.FAILED},
    CampaignState.SCORING: {CampaignState.COMPLETED, CampaignState.HALTED, CampaignState.FAILED},
    CampaignState.COMPLETED: set(),
    CampaignState.HALTED: set(),
    CampaignState.FAILED: set(),
}

TERMINAL = {CampaignState.COMPLETED, CampaignState.HALTED, CampaignState.FAILED}


def transition(state: CampaignState, to: CampaignState) -> CampaignState:
    if to not in ALLOWED[state]:
        raise InvalidTransition(f"{state.value} -> {to.value}")
    return to


@dataclass
class CampaignSession:
    session_id: str
    chat_sender: str  # ASI:One / agentverse address to stream replies back to
    last_msg_id: Optional[object] = None
    state: CampaignState = CampaignState.INIT
    plan: Optional[CampaignPlan] = None
    surface_map: Optional[SurfaceMap] = None
    attack_result: Optional[AttackResult] = None
    halt_acks: set[str] = field(default_factory=set)
    created_at: float = field(default_factory=time.time)

    def move(self, to: CampaignState) -> None:
        self.state = transition(self.state, to)


class SessionStore:
    """In-process map of chat session id -> CampaignSession."""

    def __init__(self) -> None:
        self._sessions: dict[str, CampaignSession] = {}

    def create(self, session_id: str, chat_sender: str, msg_id: object) -> CampaignSession:
        session = CampaignSession(
            session_id=session_id, chat_sender=chat_sender, last_msg_id=msg_id
        )
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> Optional[CampaignSession]:
        return self._sessions.get(session_id)

    def pop(self, session_id: str) -> Optional[CampaignSession]:
        return self._sessions.pop(session_id, None)

    def __contains__(self, session_id: str) -> bool:
        return session_id in self._sessions
