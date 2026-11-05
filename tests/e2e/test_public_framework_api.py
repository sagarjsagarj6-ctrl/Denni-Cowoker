import asyncio

import pytest

from dynamic_agents import DynamicAgents, Repository
from dynamic_agents.agents.runtime import AgentAnalysis
from dynamic_agents.core.errors import NotFoundError, OrchestrationError
from dynamic_agents.models.capabilities import CapabilityRequirementSet
from dynamic_agents.models.gateway import DeterministicGateway
from dynamic_agents.persistence.db import Database


class CustomToolGateway(DeterministicGateway):
    def __init__(self) -> None:
        self.tool_result_prompt = ""

    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        if output_type is CapabilityRequirementSet:
            return output_type.model_validate(
                {
                    "requirements": [
                        {
                            "requirement_id": "req_lookup",
                            "capability": {
                                "key": "example_lookup",
                                "description": "Retrieve the requested application data.",
                            },
                            "mandatory": True,
                            "required_tools": ["example_lookup"],
                        }
                    ]
                }
            )
        if output_type is AgentAnalysis and profile.profile_id == "reviewer":
            return output_type.model_validate({"findings": ["The lookup was reviewed."]})
        if output_type is AgentAnalysis and "Validated results from the permissioned tools" in prompt:
            self.tool_result_prompt = prompt
            return output_type.model_validate({"findings": ["Retrieved example data."]})
        if output_type is AgentAnalysis:
            return output_type.model_validate(
                {
                    "tool_requests": [
                        {"tool_id": "example_lookup", "arguments": {"query": "status"}}
                    ]
                }
            )
        return await super().generate_structured(
            prompt,
            profile=profile,
            output_type=output_type,
            system=system,
        )


class ExampleLookupTool:
    tool_id = "example_lookup"
    description = "Look up a value in the host application's example data."

    def __init__(self) -> None:
        self.calls = 0

    def execute(self, payload):
        self.calls += 1
        return {"value": f"lookup-{payload.get('query', '')}"}


def test_public_framework_api_runs_and_persists_workflow(settings) -> None:
    repository = Repository(Database(settings))
    framework = DynamicAgents(
        settings,
        gateway=DeterministicGateway(),
        repository=repository,
    )

    run, resume_token = asyncio.run(
        framework.run(
            "Review an operational change and identify its risks.",
            orchestration_mode="single_agent",
        )
    )

    assert run.status == "completed"
    assert run.decision is not None
    assert run.snapshot_id is not None
    assert resume_token
    assert framework.get_run(run.run_id) == run
    assert repository.get_run(run.run_id) == run
    assert framework.list_runs()[0].run_id == run.run_id
    team = framework.get_team(run.team_id)
    snapshot = framework.get_snapshot(run.snapshot_id)
    events, has_more = framework.list_run_events(run.run_id, limit=500)
    assert team is not None and team.plan.tasks
    assert snapshot is not None and snapshot.verification == run.verification
    assert not has_more
    assert any(event.event_type == "task.completed" for event in events)
    assert any(
        event.event_type == "stage.completed" and event.stage == "verification"
        for event in events
    )

    resumed, new_token = asyncio.run(
        framework.resume(resume_token, new_request="Summarize outstanding validation.")
    )
    assert resumed.status == "completed"
    assert resumed.run_id != run.run_id
    assert new_token


def test_framework_custom_tools_are_available_to_dynamic_planning(settings) -> None:
    gateway = CustomToolGateway()
    tool = ExampleLookupTool()
    framework = DynamicAgents(
        settings,
        gateway=gateway,
        tools=[tool],
    )

    run, _resume_token = asyncio.run(framework.run("Review the example request."))

    assert run.status == "completed"
    assert tool.calls == 1
    assert run.tool_calls == 1
    assert "lookup-status" in gateway.tool_result_prompt


def test_custom_tool_arguments_are_bounded_json() -> None:
    from pydantic import ValidationError

    from dynamic_agents.agents.runtime import AgentToolRequest

    request = AgentToolRequest(
        tool_id="example_lookup",
        arguments={"filter": {"active": True}, "limit": 4},
    )
    assert request.arguments == {"filter": {"active": True}, "limit": 4}

    with pytest.raises(ValidationError, match="structural limit"):
        AgentToolRequest(
            tool_id="example_lookup",
            arguments={"a": {"b": {"c": {"d": {"e": {"f": "too deep"}}}}}},
        )


def test_framework_exposes_run_controls_and_retry(settings) -> None:
    framework = DynamicAgents(settings, gateway=DeterministicGateway())

    with pytest.raises(NotFoundError, match="run not found"):
        framework.pause_run("run_" + "0" * 32)
    with pytest.raises(NotFoundError, match="run not found"):
        framework.continue_run("run_" + "0" * 32)
    with pytest.raises(NotFoundError, match="run not found"):
        framework.cancel_run("run_" + "0" * 32)
    with pytest.raises(NotFoundError, match="failed run checkpoint"):
        asyncio.run(framework.retry_failed_run("run_" + "0" * 32))
    with pytest.raises(OrchestrationError, match="not accepting requirement updates"):
        framework.update_run_requirements("run_" + "0" * 32, "Add a validation task.")
