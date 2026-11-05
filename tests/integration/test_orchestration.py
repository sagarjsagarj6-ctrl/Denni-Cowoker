import asyncio

import pytest

from dynamic_agents.agents.runtime import AgentAnalysis
from dynamic_agents.core.errors import ModelProviderError, OrchestrationError
from dynamic_agents.core.orchestrator import OrchestrationService
from dynamic_agents.input.envelope import make_envelope
from dynamic_agents.models.capabilities import CapabilityRequirementSet
from dynamic_agents.models.domain import (
    AgentSpec,
    InputEnvelope,
    ModelProfile,
    Task,
    TeamPlan,
    VerificationPlan,
)
from dynamic_agents.models.gateway import DeterministicGateway, _active_model_usage


class CapturingGateway(DeterministicGateway):
    def __init__(self) -> None:
        super().__init__()
        self.prompts: list[str] = []

    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        self.prompts.append(prompt)
        return await super().generate_structured(
            prompt,
            profile=profile,
            output_type=output_type,
            system=system,
        )


class UsageReportingGateway(DeterministicGateway):
    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        usage = _active_model_usage.get()
        if usage is not None:
            usage.record_response(
                {
                    "usage": {
                        "prompt_tokens": 1_000,
                        "completion_tokens": 250,
                        "total_tokens": 1_250,
                    }
                }
            )
        return await super().generate_structured(
            prompt,
            profile=profile,
            output_type=output_type,
            system=system,
        )


class FailsOriginalSpecialistGateway(DeterministicGateway):
    def __init__(self) -> None:
        self.original_specialist_calls = 0

    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        if output_type is AgentAnalysis and profile.profile_id != "reviewer":
            if "bounded replacement agent" not in system:
                self.original_specialist_calls += 1
                if self.original_specialist_calls <= 2:
                    raise RuntimeError("simulated specialist failure")
        return await super().generate_structured(
            prompt,
            profile=profile,
            output_type=output_type,
            system=system,
        )


class RateLimitedSpecialistGateway(DeterministicGateway):
    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        if output_type is AgentAnalysis and profile.profile_id != "reviewer":
            raise ModelProviderError("provider request was rate limited", status_code=429)
        return await super().generate_structured(
            prompt,
            profile=profile,
            output_type=output_type,
            system=system,
        )


class CalculatorToolGateway(DeterministicGateway):
    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        if output_type is CapabilityRequirementSet:
            return output_type.model_validate(
                {
                    "requirements": [
                        {
                            "requirement_id": "req_finance_math",
                            "capability": {
                                "key": "financial_analysis",
                                "description": "Calculate financial values",
                            },
                            "mandatory": True,
                            "required_tools": ["calculator"],
                            "expected_outputs": ["Calculated totals and margins"],
                            "verification_requirements": ["Check arithmetic"],
                        }
                    ]
                }
            )
        if output_type is AgentAnalysis:
            if profile.profile_id == "reviewer":
                return output_type.model_validate({"findings": ["Tool usage reviewed."]})
            if "Validated results from the permissioned tools" in prompt:
                return output_type.model_validate(
                    {"findings": ["The calculator verified the requested total."]}
                )
            return output_type.model_validate(
                {"tool_requests": [{"tool_id": "calculator", "expression": "1200 - 800"}]}
            )
        return await super().generate_structured(
            prompt,
            profile=profile,
            output_type=output_type,
            system=system,
        )


def test_run_creates_snapshot_and_resume(settings, tmp_path) -> None:
    evidence = tmp_path / "request.md"
    evidence.write_text(
        "supplier component change; validation test; thermal risk", encoding="utf-8"
    )
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    run, token = asyncio.run(
        service.run(make_envelope("Replace supplier component", [str(evidence)]))
    )
    assert run.status.value == "completed"
    assert service.get_snapshot(run.snapshot_id) is not None
    assert service.get_team(run.team_id).torn_down_at is not None
    resumed, new_token = asyncio.run(service.resume(token, "Recheck the supplier change"))
    assert resumed.status.value == "completed"
    assert len(resumed.task_results) == len(run.task_results)
    assert new_token


def test_run_supports_single_agent_orchestration_mode(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())

    run, token = asyncio.run(
        service.run(make_envelope("Investigate a service outage.", orchestration_mode="single_agent"))
    )
    team = service.get_team(run.team_id)

    assert run.status.value == "completed"
    assert run.orchestration_mode == "single_agent"
    assert team.plan.orchestration_mode == "single_agent"
    assert len(team.plan.agents) == len(team.plan.tasks) == 1

    resumed, _ = asyncio.run(service.resume(token, "Check the outage follow-up."))
    resumed_team = service.get_team(resumed.team_id)
    assert resumed.orchestration_mode == "single_agent"
    assert resumed_team.plan.orchestration_mode == "single_agent"


def test_run_persists_operator_rate_based_cost_estimate(settings) -> None:
    configured = settings.model_copy(
        update={
            "model_input_cost_per_million_usd": 2.0,
            "model_output_cost_per_million_usd": 8.0,
        }
    )
    service = OrchestrationService(configured, gateway=UsageReportingGateway())

    run, _token = asyncio.run(service.run(make_envelope("Investigate a service outage.")))

    assert run.provider_prompt_tokens is not None
    assert run.provider_completion_tokens is not None
    expected = (
        run.provider_prompt_tokens * 2.0 + run.provider_completion_tokens * 8.0
    ) / 1_000_000
    assert run.estimated_cost_usd == pytest.approx(expected)
    assert run.estimated_input_rate_per_million_usd == 2.0
    assert run.estimated_output_rate_per_million_usd == 8.0
    persisted = service.get_run(run.run_id)
    assert persisted is not None
    assert persisted.estimated_cost_usd == pytest.approx(expected)
    agent_history = [
        record
        for agent in service.agent_registry.list_registered()
        for record in service.repository.list_agent_execution_history(agent.identity.agent_id)
    ]
    assert any(record.prompt_tokens == 1_000 for record in agent_history)
    assert any(record.completion_tokens == 250 for record in agent_history)


def test_run_persists_per_agent_execution_history(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())

    run, _ = asyncio.run(service.run(make_envelope("Investigate a service outage.")))

    records = [
        record
        for agent in service.agent_registry.list_registered()
        for record in service.repository.list_agent_execution_history(agent.identity.agent_id)
    ]
    assert run.status.value == "completed"
    assert records
    assert all(record.run_id == run.run_id for record in records)
    assert all(record.duration_ms >= 0 for record in records)
    assert all(record.status in {"succeeded", "failed"} for record in records)


def test_run_uses_company_rag_and_chat_context(settings) -> None:
    gateway = CapturingGateway()
    service = OrchestrationService(settings, gateway=gateway)
    service.repository.add_knowledge_chunk(
        "chunk_supplier_policy",
        "Apex-Mobility",
        {
            "chunk_id": "chunk_supplier_policy",
            "source_name": "Supplier Quality Policy",
            "text": "RAG_POLICY_MATCH: supplier component changes require vibration qualification.",
        },
    )
    service.repository.add_knowledge_chunk(
        "chunk_other_company",
        "Other-Company",
        {
            "chunk_id": "chunk_other_company",
            "source_name": "Other Company Policy",
            "text": "OTHER_COMPANY_SECRET supplier component changes require testing.",
        },
    )
    envelope = InputEnvelope(
        request_id="req_shared_context",
        text="Review the supplier component change.",
        company_id="Apex-Mobility",
        metadata={"conversation_context": "Earlier chat agreed to include a vibration test."},
    )

    run, _ = asyncio.run(service.run(envelope))

    assert run.status.value == "completed"
    assert any("RAG_POLICY_MATCH" in prompt for prompt in gateway.prompts)
    assert any("ev_rag_chunk_supplier_policy" in prompt for prompt in gateway.prompts)
    assert any("Earlier chat agreed to include a vibration test." in prompt for prompt in gateway.prompts)
    assert all("OTHER_COMPANY_SECRET" not in prompt for prompt in gateway.prompts)
    assert any("1 shared company knowledge chunk" in event.message for event in run.progress)


def test_active_run_replans_amendment_and_reexecutes_changed_task(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    original_planner = service.planner.plan_for_task
    planner_calls = 0
    initial_plan = None

    async def controlled_planner(normalized, gateway, registry=None, event_callback=None):
        nonlocal planner_calls, initial_plan
        planner_calls += 1
        if planner_calls == 1:
            initial_plan = await original_planner(
                normalized, gateway, registry, event_callback
            )
            return initial_plan
        assert initial_plan is not None
        first_task = initial_plan.tasks[0]
        changed_task = first_task.model_copy(
            update={"objective": f"{first_task.objective} Include the amended safety review."}
        )
        return initial_plan.model_copy(
            update={
                "business_objective": normalized.text,
                "tasks": [changed_task, *initial_plan.tasks[1:]],
            }
        )

    service.planner.plan_for_task = controlled_planner
    run_id = f"run_{'e' * 32}"

    async def run_with_amendment():
        running = asyncio.create_task(
            service.run(make_envelope("Review a supplier component change."), run_id=run_id)
        )
        while run_id not in service._active_requirement_updates:
            await asyncio.sleep(0)
        service.queue_requirement_update(run_id, "Include the revised safety test requirement.")
        return await running

    run, _ = asyncio.run(run_with_amendment())

    assert run.status.value == "completed"
    assert planner_calls == 2
    assert "revised safety test requirement" in service.get_team(run.team_id).plan.business_objective
    events, _ = service.repository.list_run_events(run_id, limit=500)
    assert any(event.event_type == "requirements.updated" for event in events)
    assert not service._active_requirement_updates

    updated_task_id = initial_plan.tasks[0].task_id
    history = [
        execution
        for agent in service.get_team(run.team_id).plan.agents
        for execution in service.repository.list_agent_execution_history(agent.agent_id)
        if execution.run_id == run_id and execution.task_id == updated_task_id
    ]
    assert len(history) == 2


def test_orchestration_pauses_checkpoints_and_resumes_at_wave_boundary(
    settings, monkeypatch
) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    profile = ModelProfile(profile_id="control_profile", provider="test", model="m")
    agent = AgentSpec(
        agent_id="agent_control",
        role="operations",
        objective="Review the request.",
        model_profile=profile,
        system_instruction="Review the supplied operational request.",
    )
    plan = TeamPlan(
        request_id="req_control_pause",
        business_objective="Review the operational change.",
        agents=[agent],
        tasks=[
            Task(
                task_id="task_control",
                title="Review change",
                objective="Identify the key risks.",
                agent_id=agent.agent_id,
            )
        ],
        verification_plan=VerificationPlan(reviewer_agent_id=agent.agent_id),
    )
    run_id = f"run_{'a' * 32}"

    async def scenario():
        checkpointed = asyncio.Event()
        allow_boundary = asyncio.Event()

        async def controlled_graph_run(
            self,
            runner,
            *,
            on_result=None,
            on_wave_boundary=None,
            **_kwargs,
        ):
            task = self.plan.tasks[0]
            result = await runner(task, [])
            on_result(result)
            checkpointed.set()
            await allow_boundary.wait()
            await on_wave_boundary()
            return [result]

        monkeypatch.setattr(
            "dynamic_agents.core.orchestrator.TaskGraph.run", controlled_graph_run
        )
        running = asyncio.create_task(
            service.run(
                make_envelope("Review the operational change."),
                plan_override=plan,
                run_id=run_id,
            )
        )
        await checkpointed.wait()
        assert service.request_run_pause(run_id) == "pause_requested"
        allow_boundary.set()
        while service.get_run(run_id).status.value != "paused":
            await asyncio.sleep(0)
        assert service.get_run(run_id).task_results[0].status == "succeeded"
        assert service.request_run_resume(run_id) == "resume_requested"
        run, token = await running
        assert run.status.value == "completed"
        assert token
        events, _ = service.repository.list_run_events(run_id, limit=500)
        assert [event.event_type for event in events if event.event_type.startswith("run.")] == [
            "run.accepted",
            "run.paused",
            "run.resumed",
        ]

    asyncio.run(scenario())


def test_orchestration_cancels_after_checkpointing_current_wave(settings, monkeypatch) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    profile = ModelProfile(profile_id="control_profile", provider="test", model="m")
    agent = AgentSpec(
        agent_id="agent_control",
        role="operations",
        objective="Review the request.",
        model_profile=profile,
        system_instruction="Review the supplied operational request.",
    )
    plan = TeamPlan(
        request_id="req_control_cancel",
        business_objective="Review the operational change.",
        agents=[agent],
        tasks=[
            Task(
                task_id="task_control",
                title="Review change",
                objective="Identify the key risks.",
                agent_id=agent.agent_id,
            )
        ],
        verification_plan=VerificationPlan(reviewer_agent_id=agent.agent_id),
    )
    run_id = f"run_{'b' * 32}"

    async def scenario():
        checkpointed = asyncio.Event()
        allow_boundary = asyncio.Event()

        async def controlled_graph_run(
            self,
            runner,
            *,
            on_result=None,
            on_wave_boundary=None,
            **_kwargs,
        ):
            task = self.plan.tasks[0]
            result = await runner(task, [])
            on_result(result)
            checkpointed.set()
            await allow_boundary.wait()
            await on_wave_boundary()
            return [result]

        monkeypatch.setattr(
            "dynamic_agents.core.orchestrator.TaskGraph.run", controlled_graph_run
        )
        running = asyncio.create_task(
            service.run(
                make_envelope("Review the operational change."),
                plan_override=plan,
                run_id=run_id,
            )
        )
        await checkpointed.wait()
        assert service.request_run_cancel(run_id) == "cancel_requested"
        allow_boundary.set()
        run, token = await running
        assert run.status.value == "cancelled"
        assert run.task_results[0].status == "succeeded"
        assert token == ""
        events, _ = service.repository.list_run_events(run_id, limit=500)
        assert any(event.event_type == "run.cancelled" for event in events)

    asyncio.run(scenario())


def test_orchestration_executes_calculator_and_persists_tool_events(settings) -> None:
    service = OrchestrationService(settings, gateway=CalculatorToolGateway())

    run, _ = asyncio.run(service.run(make_envelope("Calculate the net amount: 1200 minus 800.")))

    assert run.status.value == "completed"
    assert run.tool_calls == 1
    assert sum(result.tool_calls for result in run.task_results) == 1
    events, _ = service.repository.list_run_events(run.run_id, limit=500)
    tool_events = [event for event in events if event.event_type.startswith("tool.")]
    assert [event.event_type for event in tool_events] == ["tool.started", "tool.completed"]
    assert all(event.data["tool_id"] == "calculator" for event in tool_events)
    assert all(event.source == "tool_registry" for event in tool_events)


def test_run_persists_structured_agent_handoffs(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    profile = ModelProfile(profile_id="handoff_test", provider="test", model="test")
    upstream = AgentSpec(
        agent_id="agent_diagnostics",
        role="diagnostics",
        objective="Inspect service logs.",
        model_profile=profile,
        system_instruction="Review supplied evidence safely.",
    )
    downstream = AgentSpec(
        agent_id="agent_quality",
        role="quality_review",
        objective="Verify the diagnostic output.",
        model_profile=profile,
        system_instruction="Verify upstream findings safely.",
    )
    plan = TeamPlan(
        request_id="req_handoff",
        business_objective="Diagnose and verify the incident.",
        agents=[upstream, downstream],
        tasks=[
            Task(
                task_id="task_diagnostics",
                title="Diagnostics",
                objective="Inspect the incident evidence.",
                agent_id=upstream.agent_id,
            ),
            Task(
                task_id="task_verification",
                title="Verification",
                objective="Check prior findings for support and conflicts.",
                agent_id=downstream.agent_id,
                depends_on=["task_diagnostics"],
            ),
        ],
        verification_plan=VerificationPlan(reviewer_agent_id=downstream.agent_id),
    )
    run_id = f"run_{'f' * 32}"

    run, _ = asyncio.run(
        service.run(
            make_envelope("Investigate the payment incident."),
            plan_override=plan,
            run_id=run_id,
        )
    )

    assert run.status.value == "completed"
    assert len(run.agent_messages) == 1
    message = run.agent_messages[0]
    assert message.sender_agent_id == upstream.agent_id
    assert message.recipient_agent_id == downstream.agent_id
    assert message.source_task_id == "task_diagnostics"
    assert message.recipient_task_id == "task_verification"
    events, _ = service.repository.list_run_events(run_id, limit=500)
    handoff_events = [event for event in events if event.event_type == "agent.handoff"]
    assert len(handoff_events) == 1
    assert handoff_events[0].agent_id == upstream.agent_id
    assert handoff_events[0].recipient_agent_id == downstream.agent_id


def test_orchestration_reuses_persisted_exact_capability_agents(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())

    first_run, _ = asyncio.run(service.run(make_envelope("Investigate a service outage.")))
    second_run, _ = asyncio.run(service.run(make_envelope("Investigate a service outage.")))

    first_team = service.get_team(first_run.team_id)
    second_team = service.get_team(second_run.team_id)
    assert first_team is not None and second_team is not None
    first_specialist = next(agent for agent in first_team.plan.agents if agent.role != "reviewer")
    second_specialist = next(agent for agent in second_team.plan.agents if agent.role != "reviewer")
    assert first_specialist.agent_id == second_specialist.agent_id
    assert first_team.runtimes[0].runtime_id != second_team.runtimes[0].runtime_id
    assert len(service.agent_registry.list_registered()) == 1
    events, has_more = service.repository.list_run_events(first_run.run_id, limit=500)
    second_events, second_has_more = service.repository.list_run_events(
        second_run.run_id, limit=500
    )
    assert has_more is False
    assert second_has_more is False
    assert events[0].event_type == "run.accepted"
    assert any(event.event_type == "requirements.generated" for event in events)
    assert any(event.event_type == "registry.search_started" for event in events)
    assert any(event.event_type == "team.composition_completed" for event in events)
    assert any(
        event.event_type == "agent.created"
        and event.agent_id == first_specialist.agent_id
        and event.data.get("registered_count") == 1
        for event in events
    )
    assert any(
        event.event_type == "agent.retrieved"
        and event.agent_id == second_specialist.agent_id
        for event in second_events
    )
    registry_summary = next(
        event for event in second_events if event.event_type == "registry.search_completed"
    )
    assert registry_summary.data["exact_match_count"] == 1
    assert registry_summary.data["reused_count"] == 1
    assert any(event.event_type == "task.started" for event in events)
    assert any(event.event_type == "task.checkpointed" for event in events)
    assert [event.sequence for event in events] == sorted(event.sequence for event in events)
    assert all("Investigate a service outage." not in event.message for event in events)
    assert all("prompt" not in event.data for event in events)


def test_orchestration_recovers_failed_task_with_replacement_and_checkpoint(
    settings,
) -> None:
    gateway = FailsOriginalSpecialistGateway()
    service = OrchestrationService(settings, gateway=gateway)

    run, _ = asyncio.run(service.run(make_envelope("Investigate a service outage.")))

    assert run.status.value == "completed"
    assert gateway.original_specialist_calls == 2
    recovered_result = next(
        result for result in run.task_results if result.task_id.startswith("task_capability_")
    )
    assert recovered_result.status == "succeeded"
    assert recovered_result.retry_count == 2
    assert recovered_result.model_calls == 3
    assert any("assigned a replacement" in event.message for event in run.progress)
    team = service.get_team(run.team_id)
    assert team is not None
    assert recovered_result.agent_id in {agent.agent_id for agent in team.plan.agents}
    assert next(
        agent for agent in team.plan.agents if agent.agent_id == recovered_result.agent_id
    ).role.endswith("_replacement")
    assert len(service.agent_registry.list_registered()) == 2
    attempts = [
        record
        for agent in service.agent_registry.list_registered()
        for record in service.repository.list_agent_execution_history(agent.identity.agent_id)
        if record.run_id == run.run_id
    ]
    assert any(record.status == "failed" for record in attempts)
    assert any(record.status == "succeeded" for record in attempts)


def test_rate_limit_failure_is_checkpointed_without_replacement(settings) -> None:
    service = OrchestrationService(settings, gateway=RateLimitedSpecialistGateway())
    run_id = "run_rate_limited"

    with pytest.raises(OrchestrationError, match="required task failed"):
        asyncio.run(service.run(make_envelope("Investigate a service outage."), run_id=run_id))

    saved_run = service.repository.get_run(run_id)
    assert saved_run is not None
    assert saved_run.status.value == "failed"
    assert saved_run.task_results[0].status == "failed"
    assert saved_run.model_calls == 2
    assert len(service.agent_registry.list_registered()) == 1
    assert any("rate-limited" in event.message for event in saved_run.progress)
