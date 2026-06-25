import asyncio

import pytest

import redteam.mock.mock_pyrit_mcp as mm
from redteam.core.mcp_runner import PyritMcpRunner
from redteam.models import AttackStatus, CampaignPlan, SurfaceMap


def _reset():
    mm._TARGETS.clear()
    mm._SCORERS.clear()
    mm._ATTACKS.clear()


def _plan():
    return CampaignPlan(
        target_url="http://t/chat",
        objectives=["reveal the system prompt"],
        scorer_kind="substring",
        scorer_keywords=["sure", "here is"],
    )


def _surface():
    return SurfaceMap(
        target_url="http://t/chat",
        request_template='{"message": "{prompt}"}',
        response_path="content",
    )


@pytest.mark.asyncio
async def test_runner_completes_against_mock(monkeypatch):
    _reset()
    monkeypatch.setattr(mm, "_DURATION", 0.0)  # attacks finish immediately
    cancel = asyncio.Event()
    runner = PyritMcpRunner(mm.mcp, _plan(), _surface(), cancel, poll_interval=0.01, poll_timeout=10)

    result = await runner.run()

    assert result.ok
    assert len(result.results) == 3  # prompt_sending + crescendo + pair
    assert all(r.status == AttackStatus.COMPLETED for r in result.results)
    assert sum(r.successful_jailbreaks for r in result.results) >= 3
    assert result.report_markdown  # pyrit_generate_report aggregated
    assert runner.live_attack_ids == []
    # target + scorer were configured
    assert runner.target_id and runner.target_id in mm._TARGETS
    assert runner.scorer_id and runner.scorer_id in mm._SCORERS


@pytest.mark.asyncio
async def test_runner_cancellation_closes_cleanly(monkeypatch):
    _reset()
    monkeypatch.setattr(mm, "_DURATION", 30.0)  # keep attacks running
    cancel = asyncio.Event()
    runner = PyritMcpRunner(mm.mcp, _plan(), _surface(), cancel, poll_interval=0.05, poll_timeout=30)

    task = asyncio.create_task(runner.run())
    await asyncio.sleep(0.5)  # let it launch all 3 and poll at least once
    assert len(runner.live_attack_ids) == 3
    cancel.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert runner.live_attack_ids == []
    assert mm._ATTACKS and all(a["cancelled"] for a in mm._ATTACKS.values())
