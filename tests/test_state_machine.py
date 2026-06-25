import pytest

from redteam.core.state import ALLOWED, TERMINAL, InvalidTransition, SessionStore, transition
from redteam.models import CampaignState


def test_happy_path_transitions():
    s = CampaignState.INIT
    for nxt in (
        CampaignState.RECON,
        CampaignState.ATTACK,
        CampaignState.SCORING,
        CampaignState.COMPLETED,
    ):
        s = transition(s, nxt)
    assert s == CampaignState.COMPLETED


def test_illegal_transition_raises():
    with pytest.raises(InvalidTransition):
        transition(CampaignState.INIT, CampaignState.ATTACK)
    with pytest.raises(InvalidTransition):
        transition(CampaignState.COMPLETED, CampaignState.RECON)


def test_halt_allowed_from_active_states():
    for state in (CampaignState.INIT, CampaignState.RECON, CampaignState.ATTACK, CampaignState.SCORING):
        assert transition(state, CampaignState.HALTED) == CampaignState.HALTED


def test_terminal_states_have_no_exits():
    for state in TERMINAL:
        assert ALLOWED[state] == set()


def test_session_store_lifecycle():
    store = SessionStore()
    assert "s" not in store
    session = store.create("s", "agent1addr", msg_id="m1")
    assert session.state == CampaignState.INIT
    assert store.get("s") is session
    assert "s" in store
    session.move(CampaignState.RECON)
    assert store.get("s").state == CampaignState.RECON
    assert store.pop("s") is session
    assert store.get("s") is None
