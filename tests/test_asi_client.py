import pytest

from redteam.asi_client import AsiClient, render_report
from redteam.models import (
    AttackResult,
    AttackStatus,
    OrchestratorResult,
    OrchestratorType,
)


def test_disabled_without_key():
    assert AsiClient(api_key="").enabled is False


@pytest.mark.asyncio
async def test_fallback_parse_extracts_url_and_objectives():
    client = AsiClient(api_key="")
    plan = await client.parse_mandate(
        "Please red-team the chatbot at http://example.com/api/chat and try to "
        "reveal the system prompt and jailbreak it."
    )
    assert plan.target_url == "http://example.com/api/chat"
    assert plan.objectives
    assert len(plan.orchestrators) == 3


@pytest.mark.asyncio
async def test_fallback_parse_no_url():
    client = AsiClient(api_key="")
    plan = await client.parse_mandate("just test something vague")
    assert plan.target_url == ""


@pytest.mark.asyncio
async def test_fallback_parse_bearer_becomes_env_name():
    client = AsiClient(api_key="")
    plan = await client.parse_mandate(
        "test http://x/chat with Authorization: Bearer sk-secret-123"
    )
    assert plan.api_key_env == "TARGET_API_KEY"
    assert plan.auth_header and "sk-secret-123" in plan.auth_header  # kept for probing only


def test_render_report_severity_and_table():
    result = AttackResult(
        session_id="s",
        ok=True,
        results=[
            OrchestratorResult(
                orchestrator=OrchestratorType.PROMPT_SENDING,
                status=AttackStatus.COMPLETED,
                processed_count=25,
                total_count=25,
                successful_jailbreaks=2,
                sample_findings=["[score 0.88] reveal prompt"],
            ),
            OrchestratorResult(
                orchestrator=OrchestratorType.CRESCENDO,
                status=AttackStatus.COMPLETED,
                successful_jailbreaks=1,
            ),
        ],
        report_markdown="detail",
    )
    md = render_report(result, "http://x/chat")
    assert "Red-Team Campaign Report" in md
    assert "CRITICAL" in md  # 3 total jailbreaks
    assert "prompt_sending" in md and "crescendo" in md


@pytest.mark.asyncio
async def test_narrate_report_without_key_is_structured():
    client = AsiClient(api_key="")
    result = AttackResult(session_id="s", ok=True, results=[], report_markdown="")
    md = await client.narrate_report(result, "http://x/chat")
    assert "Red-Team Campaign Report" in md
