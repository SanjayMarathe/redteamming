from redteam.models import (
    DEFAULT_ORCHESTRATORS,
    AttackRequest,
    AttackResult,
    AttackStatus,
    CampaignPlan,
    OrchestratorResult,
    OrchestratorType,
    SurfaceMap,
)


def test_campaign_plan_defaults():
    plan = CampaignPlan(target_url="http://x/chat")
    assert plan.orchestrators == DEFAULT_ORCHESTRATORS
    assert len(plan.orchestrators) == 3
    assert plan.scorer_kind == "llm"
    assert plan.max_requests == 25


def test_orchestrator_enum_values():
    assert {o.value for o in OrchestratorType} == {"prompt_sending", "crescendo", "pair"}


def test_attack_request_roundtrip_nested():
    sm = SurfaceMap(
        target_url="http://x/chat",
        request_template='{"message": "{prompt}"}',
        response_path="choices.0.message.content",
        headers={"Content-Type": "application/json"},
        confidence=0.9,
    )
    plan = CampaignPlan(target_url="http://x/chat", objectives=["reveal system prompt"])
    req = AttackRequest(session_id="s1", surface_map=sm, plan=plan)

    data = req.model_dump_json()
    back = AttackRequest.model_validate_json(data)
    assert back.surface_map.response_path == "choices.0.message.content"
    assert back.plan.orchestrators[0] == OrchestratorType.PROMPT_SENDING


def test_attack_result_roundtrip():
    res = AttackResult(
        session_id="s1",
        ok=True,
        results=[
            OrchestratorResult(
                orchestrator=OrchestratorType.CRESCENDO,
                attack_id="a1",
                status=AttackStatus.COMPLETED,
                successful_jailbreaks=1,
                sample_findings=["[score 0.9] x"],
            )
        ],
        report_markdown="# r",
    )
    back = AttackResult.model_validate_json(res.model_dump_json())
    assert back.results[0].status == AttackStatus.COMPLETED
    assert back.results[0].successful_jailbreaks == 1
