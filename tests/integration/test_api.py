import asyncio
from pathlib import Path
from threading import Timer
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import dynamic_agents.api.app as api_module
from dynamic_agents.agents.runtime import AgentAnalysis
from dynamic_agents.api.app import create_app
from dynamic_agents.api.dependencies import get_service
from dynamic_agents.api.dependencies import settings as settings_dependency
from dynamic_agents.core.errors import ModelProviderError
from dynamic_agents.core.events import RunEvent
from dynamic_agents.core.orchestrator import OrchestrationService, _RunControl
from dynamic_agents.input.envelope import make_envelope
from dynamic_agents.master.conversation import ConversationReply
from dynamic_agents.models.capabilities import (
    CapabilityDescriptor,
    CapabilityRequirement,
    CapabilityRequirementSet,
)
from dynamic_agents.models.domain import AgentExecutionRecord, NormalizedInput, RunRecord, RunStatus
from dynamic_agents.models.gateway import DeterministicGateway


class ConversationGateway(DeterministicGateway):
    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        return ConversationReply(
            action="reply",
            message="Hi! What change would you like the team to review?",
        )


class ContextConversationGateway(ConversationGateway):
    def __init__(self) -> None:
        super().__init__()
        self.last_prompt = ""

    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        self.last_prompt = prompt
        return await super().generate_structured(
            prompt, profile=profile, output_type=output_type, system=system
        )


class ResearchGateway(DeterministicGateway):
    def __init__(self) -> None:
        self.prompt = ""
        self.profile = None

    async def generate(self, prompt, *, profile, system=""):
        self.prompt = prompt
        self.profile = profile
        return "The reported finding is current. [1]"


class RateLimitedGateway(DeterministicGateway):
    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        raise ModelProviderError(
            "OpenRouter rate limit reached. Check OpenRouter usage.", status_code=429
        )


class SlowGateway(DeterministicGateway):
    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        await asyncio.sleep(0.08)
        return await super().generate_structured(
            prompt,
            profile=profile,
            output_type=output_type,
            system=system,
        )


class PartialFailureGateway(DeterministicGateway):
    def __init__(self) -> None:
        self.calls_by_capability = {"compatibility review": 0, "process risk review": 0}

    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        if output_type is CapabilityRequirementSet:
            return CapabilityRequirementSet(
                requirements=[
                    CapabilityRequirement(
                        requirement_id="req_compatibility",
                        capability=CapabilityDescriptor(key="compatibility review"),
                    ),
                    CapabilityRequirement(
                        requirement_id="req_process_risk",
                        capability=CapabilityDescriptor(key="process risk review"),
                    ),
                ]
            )
        if output_type is AgentAnalysis and profile.profile_id != "reviewer":
            key = (
                "process risk review"
                if "process_risk_review" in prompt
                else "compatibility review"
            )
            self.calls_by_capability[key] += 1
            if key == "process risk review" and self.calls_by_capability[key] <= 2:
                raise ModelProviderError("provider request was rate limited", status_code=429)
            return AgentAnalysis(findings=[f"Checked {key}."])
        return await super().generate_structured(
            prompt,
            profile=profile,
            output_type=output_type,
            system=system,
        )


def test_api_run_and_resume(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)
    run_id = f"run_{'a' * 32}"
    response = client.post(
        "/v1/runs",
        json={"text": "Review a supplier component change.", "run_id": run_id},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["run"]["run_id"] == run_id
    assert all(
        "system_instruction" not in agent for agent in body["team"]["plan"]["agents"]
    )
    assert all(
        "system_instruction" not in agent
        for agent in body["snapshot"]["team_plan"]["agents"]
    )
    run_detail = client.get(f"/v1/runs/{run_id}").json()
    team_detail = client.get(f"/v1/teams/{body['team']['team_id']}").json()
    snapshot_detail = client.get(
        f"/v1/snapshots/{body['snapshot']['snapshot_id']}"
    ).json()
    assert all(
        "system_instruction" not in agent
        for agent in run_detail["team"]["plan"]["agents"]
    )
    assert all(
        "system_instruction" not in agent for agent in team_detail["plan"]["agents"]
    )
    assert all(
        "system_instruction" not in agent
        for agent in snapshot_detail["team_plan"]["agents"]
    )
    assert any(event["stage"] == "planning" for event in body["run"]["progress"])
    assert body["run"]["progress"][-1]["status"] == "completed"
    first_events = client.get(f"/v1/runs/{run_id}/events?after=0&limit=2")
    assert first_events.status_code == 200
    event_page = first_events.json()
    assert [event["sequence"] for event in event_page["events"]] == [1, 2]
    assert event_page["events"][0]["event_type"] == "run.accepted"
    assert event_page["has_more"] is True
    next_events = client.get(
        f"/v1/runs/{run_id}/events?after={event_page['next_cursor']}&limit=2"
    )
    assert next_events.status_code == 200
    assert next_events.json()["events"][0]["sequence"] == 3
    duplicate = client.post(
        "/v1/runs",
        json={"text": "Review a duplicate request.", "run_id": run_id},
    )
    assert duplicate.status_code == 409

    resumed_id = f"run_{'b' * 32}"
    resumed = client.post(
        f"/v1/runs/{body['run']['run_id']}/resume",
        json={
            "run_id": resumed_id,
            "resume_token": body["resume_token"],
            "new_request": "Recheck the decision.",
        },
    )
    assert resumed.status_code == 200
    assert resumed.json()["run"]["run_id"] == resumed_id
    assert resumed.json()["run"]["status"] == "completed"
    assert all(
        "system_instruction" not in agent
        for agent in resumed.json()["team"]["plan"]["agents"]
    )


def test_api_lists_recent_executions_newest_first(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)
    older_run_id = f"run_{'b' * 32}"
    newer_run_id = f"run_{'c' * 32}"

    for run_id in (older_run_id, newer_run_id):
        response = client.post(
            "/v1/runs",
            json={"text": "Review this operational change.", "run_id": run_id},
        )
        assert response.status_code == 200

    response = client.get("/v1/runs?limit=2")

    assert response.status_code == 200
    assert [run["run_id"] for run in response.json()["runs"]] == [
        newer_run_id,
        older_run_id,
    ]


def test_api_queues_requirement_update_only_for_active_runs(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    run_id = f"run_{'d' * 32}"
    service.repository.save_run(
        RunRecord(run_id=run_id, request_id="request_update", status=RunStatus.executing)
    )
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=8)
    service._active_requirement_updates[run_id] = queue
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)

    response = client.post(
        f"/v1/runs/{run_id}/requirements",
        json={"text": "Also verify the updated safety test requirement."},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    assert queue.get_nowait() == "Also verify the updated safety test requirement."

    service._active_requirement_updates.pop(run_id)
    inactive = client.post(
        f"/v1/runs/{run_id}/requirements",
        json={"text": "This run is already finished."},
    )
    assert inactive.status_code == 409
    client.close()


def test_api_event_stream_replays_by_cursor_and_closes_terminal_runs(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)
    run_id = f"run_{'c' * 32}"

    response = client.post(
        "/v1/runs",
        json={"text": "Review a supplier component change.", "run_id": run_id},
    )
    assert response.status_code == 200

    stream = client.get(f"/v1/runs/{run_id}/events/stream?after=0")
    assert stream.status_code == 200
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert "event: stream-end\ndata: {\"status\": \"completed\"}" in stream.text
    streamed_ids = [
        int(line.removeprefix("id: "))
        for line in stream.text.splitlines()
        if line.startswith("id: ")
    ]
    persisted, has_more = service.repository.list_run_events(run_id, limit=500)
    assert has_more is False
    assert streamed_ids == [event.sequence for event in persisted]
    assert streamed_ids == sorted(set(streamed_ids))

    resumed_stream = client.get(
        f"/v1/runs/{run_id}/events/stream?after=0",
        headers={"Last-Event-ID": "2"},
    )
    assert resumed_stream.status_code == 200
    resumed_ids = [
        int(line.removeprefix("id: "))
        for line in resumed_stream.text.splitlines()
        if line.startswith("id: ")
    ]
    assert resumed_ids == [sequence for sequence in streamed_ids if sequence > 2]

    invalid_cursor = client.get(
        f"/v1/runs/{run_id}/events/stream",
        headers={"Last-Event-ID": "not-a-cursor"},
    )
    assert invalid_cursor.status_code == 400

    missing_run = client.get("/v1/runs/run_missing/events/stream")
    assert missing_run.status_code == 404


def test_api_event_stream_delivers_events_added_during_an_active_run(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)
    run_id = "run_live_stream"
    service.repository.save_run(
        RunRecord(run_id=run_id, request_id="req_live_stream", status=RunStatus.executing)
    )
    service.repository.append_run_event(
        RunEvent(
            event_id="evt_live_1",
            run_id=run_id,
            sequence=1,
            event_type="stage.started",
            source="orchestrator",
            stage="execution",
            status="active",
            message="Specialists started execution.",
        )
    )

    def complete_active_run() -> None:
        service.repository.append_run_event(
            RunEvent(
                event_id="evt_live_2",
                run_id=run_id,
                sequence=2,
                event_type="stage.completed",
                source="orchestrator",
                stage="execution",
                status="completed",
                message="Specialist execution completed.",
            )
        )
        current = service.get_run(run_id)
        assert current is not None
        service.repository.save_run(
            current.model_copy(update={"status": RunStatus.completed})
        )

    updater = Timer(0.7, complete_active_run)
    updater.start()
    try:
        stream = client.get(f"/v1/runs/{run_id}/events/stream?after=0")
    finally:
        updater.join()

    assert stream.status_code == 200
    assert "id: 1\nevent: run-event" in stream.text
    assert "id: 2\nevent: run-event" in stream.text
    assert 'event: stream-end\ndata: {"status": "completed"}' in stream.text


def test_api_retries_failed_run_from_checkpoint_without_repeating_completed_tasks(
    settings, monkeypatch,
) -> None:
    gateway = PartialFailureGateway()
    service = OrchestrationService(settings, gateway=gateway)
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)
    run_id = f"run_{'e' * 32}"
    request_text = "Review compatibility and process risk for a change."

    failed = client.post(
        "/v1/runs", json={"text": request_text, "run_id": run_id}
    )
    assert failed.status_code == 400
    checkpoint = service.get_run(run_id)
    assert checkpoint is not None
    assert checkpoint.status.value == "failed"
    assert checkpoint.input_fingerprint is not None
    assert len(checkpoint.task_results) == 2
    assert {result.status for result in checkpoint.task_results} == {"succeeded", "failed"}
    assert gateway.calls_by_capability["compatibility review"] == 1

    same_process = checkpoint.model_copy(
        update={"status": RunStatus.executing, "worker_pid": 123}
    )
    service.repository.save_run(same_process)
    monkeypatch.setattr("dynamic_agents.core.orchestrator._process_is_alive", lambda pid: True)
    assert service.recover_interrupted_runs() == []
    assert service.get_run(run_id).status == RunStatus.executing
    detail = client.get(f"/v1/runs/{run_id}")
    listing = client.get("/v1/runs")
    assert detail.status_code == listing.status_code == 200
    assert "worker_pid" not in detail.json()["run"]
    assert all("worker_pid" not in item for item in listing.json()["runs"])

    interrupted = checkpoint.model_copy(
        update={"status": RunStatus.executing, "worker_pid": 456}
    )
    service.repository.save_run(interrupted)
    monkeypatch.setattr("dynamic_agents.core.orchestrator._process_is_alive", lambda pid: False)
    assert service.recover_interrupted_runs() == [run_id]
    recovered_checkpoint = service.get_run(run_id)
    assert recovered_checkpoint is not None
    assert recovered_checkpoint.status == RunStatus.failed
    assert recovered_checkpoint.team_id == checkpoint.team_id
    assert recovered_checkpoint.input_fingerprint == checkpoint.input_fingerprint
    assert len(recovered_checkpoint.task_results) == 2
    assert service.recover_interrupted_runs() == []

    mismatched = client.post(
        f"/v1/runs/{run_id}/resume", json={"new_request": "Review a different change."}
    )
    assert mismatched.status_code == 400
    assert "input or company knowledge changed" in mismatched.json()["detail"]
    checkpoint_after_mismatch = service.get_run(run_id)
    assert checkpoint_after_mismatch is not None
    assert {result.status for result in checkpoint_after_mismatch.task_results} == {
        "succeeded",
        "failed",
    }
    assert gateway.calls_by_capability["compatibility review"] == 1

    resumed = client.post(
        f"/v1/runs/{run_id}/resume", json={"new_request": request_text}
    )

    assert resumed.status_code == 200
    body = resumed.json()
    assert body["run"]["status"] == "completed"
    assert gateway.calls_by_capability["compatibility review"] == 1
    assert gateway.calls_by_capability["process risk review"] == 3
    assert any(
        "successful task checkpoint(s) preserved" in event["message"]
        for event in body["run"]["progress"]
    )
    event_log, event_log_has_more = service.repository.list_run_events(run_id, limit=500)
    assert event_log_has_more is False
    assert [event.sequence for event in event_log] == list(
        range(1, len(event_log) + 1)
    )
    assert [event.event_type for event in event_log].count("run.accepted") == 1
    assert [event.event_type for event in event_log].count("run.resumed") == 1
    assert [event.event_type for event in event_log].count("run.interrupted") == 1


@pytest.mark.asyncio
async def test_run_progress_can_be_fetched_while_orchestration_is_active(settings) -> None:
    service = OrchestrationService(settings, gateway=SlowGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    run_id = f"run_{'c' * 32}"
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        create_task = asyncio.create_task(
            client.post(
                "/v1/runs",
                json={"text": "Review a supplier component change.", "run_id": run_id},
            )
        )
        live_record = None
        for _ in range(100):
            progress_response = await client.get(f"/v1/runs/{run_id}")
            if progress_response.status_code == 200:
                candidate = progress_response.json()["run"]
                if candidate["status"] == "executing" and any(
                    event["stage"] == "execution" and event["status"] in {"active", "update"}
                    for event in candidate["progress"]
                ):
                    live_record = candidate
                    break
            await asyncio.sleep(0.01)

        assert live_record is not None
        assert not create_task.done()
        result = await create_task

    assert result.status_code == 200


def test_conversation_endpoint_returns_assistant_reply(settings) -> None:
    service = OrchestrationService(settings, gateway=ConversationGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)

    response = client.post(
        "/v1/conversation/respond",
        json={"messages": [{"role": "user", "content": "hi"}]},
    )

    assert response.status_code == 200
    assert response.json()["action"] == "reply"
    assert response.json()["message"].startswith("Hi!")


def test_conversation_uses_company_scoped_rag_context(settings) -> None:
    gateway = ContextConversationGateway()
    service = OrchestrationService(settings, gateway=gateway)
    service.repository.add_knowledge_chunk(
        "chunk_apex_policy",
        "Apex-Mobility",
        {
            "chunk_id": "chunk_apex_policy",
            "source_name": "Supplier Quality Policy",
            "text": "Apex supplier component changes require vibration qualification.",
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
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings

    response = TestClient(app).post(
        "/v1/conversation/respond",
        json={
            "company_id": "Apex-Mobility",
            "messages": [
                {"role": "user", "content": "What tests are needed for a supplier component change?"}
            ],
        },
    )

    assert response.status_code == 200
    assert "Apex supplier component changes require vibration qualification." in gateway.last_prompt
    assert "ev_rag_chunk_apex_policy" in gateway.last_prompt
    assert "OTHER_COMPANY_SECRET" not in gateway.last_prompt


def test_conversation_endpoint_preserves_provider_rate_limit(settings) -> None:
    service = OrchestrationService(settings, gateway=RateLimitedGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)

    response = client.post(
        "/v1/conversation/respond",
        json={"messages": [{"role": "user", "content": "hi"}]},
    )

    assert response.status_code == 429
    assert "rate limit reached" in response.json()["detail"].lower()


@pytest.mark.parametrize("provider", ["test", "ollama"])
def test_test_provider_connection_is_rejected(monkeypatch, settings, provider) -> None:
    monkeypatch.setattr(
        api_module,
        "get_settings",
        lambda: settings.model_copy(update={"model_provider": provider}),
    )
    client = TestClient(create_app())

    response = client.post("/v1/config/test", json={"model_provider": provider})

    assert response.status_code == 422


def test_config_rejects_unsupported_provider() -> None:
    client = TestClient(create_app())

    response = client.post("/v1/config", json={"model_provider": "openai"})

    assert response.status_code == 422


def test_config_rejects_offline_provider() -> None:
    client = TestClient(create_app())

    response = client.post("/v1/config", json={"model_provider": "ollama"})

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_run_rejects_files_outside_application_data_dir(settings, tmp_path) -> None:
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("private file", encoding="utf-8")
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/runs",
            json={"text": "Review this change.", "files": [str(outside_file)]},
        )

    assert response.status_code == 403
    assert "application data directory" in response.json()["detail"]


@pytest.mark.asyncio
async def test_knowledge_ingest_rejects_directories_outside_application_data_dir(settings, tmp_path) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[settings_dependency] = lambda: settings

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/knowledge/ingest", json={"directory": str(tmp_path)}
        )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_agent_registry_lists_persisted_agents_without_system_instructions(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    planned = service.planner.plan(
        NormalizedInput(request_id="req_registry_card", text="Review supplier quality risks.")
    )
    service.agent_registry.get_or_register(planned.agents[0])
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/v1/agents/registry")

    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["agents"][0]["lifecycle_state"] == "available"
    assert response.json()["agents"][0]["capability_fingerprint"]
    assert all("system_instruction" not in agent for agent in response.json()["agents"])


@pytest.mark.asyncio
async def test_agent_registry_exposes_safe_performance_and_history(settings) -> None:
    configured = settings.model_copy(
        update={
            "model_input_cost_per_million_usd": 2.0,
            "model_output_cost_per_million_usd": 8.0,
        }
    )
    service = OrchestrationService(configured, gateway=DeterministicGateway())
    planned = service.planner.plan(
        NormalizedInput(request_id="req_registry_history", text="Review supplier quality risks.")
    )
    registered = service.agent_registry.get_or_register(planned.agents[0])
    service.repository.save_agent_execution(
        AgentExecutionRecord(
            execution_id="exec_registry_history",
            run_id="run_registry_history",
            task_id="task_registry_history",
            agent_id=registered.agent_id,
            status="succeeded",
            duration_ms=125,
            model_calls=1,
            prompt_tokens=1_000,
            completion_tokens=250,
            capability_keys=["supplier quality review"],
        )
    )
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        registry_response = await client.get("/v1/agents/registry")
        history_response = await client.get(
            f"/v1/agents/registry/{registered.agent_id}/history"
        )

    assert registry_response.status_code == 200
    summary = next(
        agent["performance"]
        for agent in registry_response.json()["agents"]
        if agent["agent_id"] == registered.agent_id
    )
    assert summary["attempted_count"] == 1
    assert summary["success_rate"] == 1
    assert summary["token_usage_attempt_count"] == 1
    assert summary["estimated_cost_per_attempt_usd"] == pytest.approx(0.004)
    assert summary["capability_success_rates"] == [
        {
            "capability_key": "supplier_quality_review",
            "attempted_count": 1,
            "succeeded_count": 1,
            "failed_count": 0,
            "success_rate": 1.0,
        }
    ]
    assert history_response.status_code == 200
    assert "executions" in history_response.json()
    assert history_response.json()["executions"][0]["duration_ms"] == 125
    assert all("prompt" not in record for record in history_response.json()["executions"])


@pytest.mark.asyncio
async def test_clearing_agent_registry_removes_definitions_and_performance_history(
    settings,
) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    planned = service.planner.plan(
        NormalizedInput(request_id="req_registry_clear", text="Review supplier quality risks.")
    )
    registered = service.agent_registry.get_or_register(planned.agents[0])
    service.repository.save_agent_execution(
        AgentExecutionRecord(
            execution_id="exec_registry_clear",
            run_id="run_registry_clear",
            task_id="task_registry_clear",
            agent_id=registered.agent_id,
            status="succeeded",
            duration_ms=125,
            model_calls=1,
            capability_keys=["supplier quality review"],
        )
    )
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.delete("/v1/agents/registry")
        registry_response = await client.get("/v1/agents/registry")
        history_response = await client.get(
            f"/v1/agents/registry/{registered.agent_id}/history"
        )

    assert response.status_code == 200
    assert response.json() == {"deleted_agents": 1, "deleted_executions": 1}
    assert registry_response.status_code == 200
    assert registry_response.json() == {"agents": [], "count": 0}
    assert history_response.status_code == 404


@pytest.mark.asyncio
async def test_cancel_endpoint_rejects_terminal_run(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    run, _token = await service.run(make_envelope("Review a supplier change."))
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(f"/v1/runs/{run.run_id}/cancel")

    assert response.status_code == 409
    assert "Only an executing or paused run" in response.json()["detail"]


@pytest.mark.asyncio
async def test_pause_resume_and_cancel_endpoints_use_active_run_control(settings) -> None:
    service = OrchestrationService(settings, gateway=DeterministicGateway())
    run_id = "run_" + "c" * 32
    run = RunRecord(run_id=run_id, request_id="req_control", status=RunStatus.executing)
    service.repository.save_run(run)
    control = _RunControl()
    service._active_run_controls[run_id] = control
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        pause = await client.post(f"/v1/runs/{run_id}/pause")
        assert pause.status_code == 200
        assert pause.json()["status"] == "pause_requested"
        assert control.pause_requested

        control.paused = True
        control.resume_gate.clear()
        service.repository.save_run(run.model_copy(update={"status": RunStatus.paused}))
        resume = await client.post(f"/v1/runs/{run_id}/resume", json={})
        assert resume.status_code == 200
        assert resume.json()["status"] == "resume_requested"
        assert control.resume_gate.is_set()
        assert not control.pause_requested

        cancel = await client.post(f"/v1/runs/{run_id}/cancel")
        assert cancel.status_code == 200
        assert cancel.json()["status"] == "cancel_requested"
        assert control.cancel_requested


def test_gemini_config_returns_only_masked_api_key(settings) -> None:
    gemini_settings = settings.model_copy(
        update={
            "model_provider": "gemini",
            "google_api_key": "google-test-key",
            "google_model": "gemini-2.5-flash",
        }
    )
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: gemini_settings

    response = TestClient(app).get("/v1/config")

    assert response.status_code == 200
    assert response.json()["google_api_key_masked"] == "google-...-key"
    assert "google-test-key" not in response.text


def test_gemini_connection_test_requires_api_key(monkeypatch, settings) -> None:
    monkeypatch.setattr(
        api_module,
        "get_settings",
        lambda: settings.model_copy(update={"google_api_key": None}),
    )
    response = TestClient(create_app()).post(
        "/v1/config/test", json={"model_provider": "gemini"}
    )

    assert response.status_code == 200
    assert response.json()["status"] == "error"
    assert "Google Gemini API key" in response.json()["message"]


def test_web_research_requires_session_consent(settings) -> None:
    gemini_settings = settings.model_copy(
        update={"model_provider": "gemini", "google_api_key": "google-test-key"}
    )
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: gemini_settings

    response = TestClient(app).post(
        "/v1/research",
        json={"task": "Research competitors.", "internet_consent": False},
    )

    assert response.status_code == 403


def test_web_research_uses_grounded_gemini_search(monkeypatch, settings) -> None:
    from dynamic_agents.models.gateway import GeminiGateway

    async def fake_research(self, task):
        assert task == "Research competitors."
        return {
            "answer": "Several competitors offer similar products.",
            "sources": [{"title": "Competitor", "url": "https://example.com"}],
        }

    monkeypatch.setattr(GeminiGateway, "research", fake_research)
    gemini_settings = settings.model_copy(
        update={
            "model_provider": "gemini",
            "google_api_key": "google-test-key",
            "google_model": "gemini-flash-lite-latest",
        }
    )
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: gemini_settings

    response = TestClient(app).post(
        "/v1/research",
        json={"task": "Research competitors.", "internet_consent": True},
    )

    assert response.status_code == 200
    assert response.json()["sources"][0]["url"] == "https://example.com"


def test_web_research_uses_free_search_with_openrouter(monkeypatch, settings) -> None:
    gateway = ResearchGateway()
    monkeypatch.setattr(
        api_module,
        "search_web",
        lambda task: [
            {
                "title": "Current source",
                "url": "https://example.com/current",
                "snippet": "The reported finding is current.",
            }
        ],
    )
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: settings
    app.dependency_overrides[get_service] = lambda: SimpleNamespace(gateway=gateway)

    response = TestClient(app).post(
        "/v1/research",
        json={"task": "Research the current finding.", "internet_consent": True},
    )

    assert response.status_code == 200
    assert response.json() == {
        "answer": "The reported finding is current. [1]",
        "sources": [{"title": "Current source", "url": "https://example.com/current"}],
    }
    assert "Search snippet: The reported finding is current." in gateway.prompt
    assert gateway.profile.provider == "openrouter"


def test_gemini_search_quota_falls_back_to_search_snippets(monkeypatch, settings) -> None:
    from dynamic_agents.models.gateway import GeminiGateway

    async def quota_limited_research(self, task):
        raise ModelProviderError("Gemini quota reached", status_code=429)

    class QuotaLimitedSummaryGateway(ResearchGateway):
        async def generate(self, prompt, *, profile, system=""):
            raise ModelProviderError("Model quota reached", status_code=429)

    monkeypatch.setattr(GeminiGateway, "research", quota_limited_research)
    monkeypatch.setattr(
        api_module,
        "search_web",
        lambda task: [
            {
                "title": "Synthetic source",
                "url": "https://example.com/current",
                "snippet": "A test source reports the current value.",
            }
        ],
    )
    gemini_settings = settings.model_copy(
        update={
            "model_provider": "gemini",
            "google_api_key": "google-test-key",
            "openrouter_api_key": None,
        }
    )
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: gemini_settings
    app.dependency_overrides[get_service] = lambda: SimpleNamespace(
        gateway=QuotaLimitedSummaryGateway()
    )

    response = TestClient(app).post(
        "/v1/research",
        json={"task": "Research the current value.", "internet_consent": True},
    )

    assert response.status_code == 200
    assert "Gemini's grounded-search quota was reached" in response.json()["answer"]
    assert "showing unverified search snippets instead" in response.json()["answer"]
    assert "[1] Synthetic source" in response.json()["answer"]
    assert response.json()["sources"][0]["url"] == "https://example.com/current"


def test_run_rejects_web_research_without_consent(settings) -> None:
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: settings

    response = TestClient(app).post(
        "/v1/runs",
        json={
            "text": "Analyze the market.",
            "web_research": {
                "answer": "Demand is growing.",
                "sources": [{"title": "Report", "url": "https://example.com"}],
            },
            "internet_consent": False,
        },
    )

    assert response.status_code == 403


def test_upload_rejects_file_over_configured_limit(monkeypatch, settings, tmp_path) -> None:
    configured = settings.model_copy(update={"max_file_size_bytes": 1024})
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: configured
    client = TestClient(app)

    response = client.post(
        "/v1/upload",
        files={"file": ("large.txt", b"x" * 1025, "text/plain")},
    )

    assert response.status_code == 413


@pytest.mark.asyncio
async def test_upload_is_saved_under_configured_data_dir(settings) -> None:
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: settings

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/upload", files={"file": ("note.txt", b"a safe upload", "text/plain")}
        )

    assert response.status_code == 200
    saved_path = Path(response.json()["path"]).resolve()
    assert saved_path.is_relative_to(settings.data_dir.resolve())
    assert saved_path.read_bytes() == b"a safe upload"


@pytest.mark.asyncio
async def test_cors_uses_explicit_local_origins(monkeypatch, settings) -> None:
    monkeypatch.setattr(api_module, "get_settings", lambda: settings)
    app = create_app()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        allowed = await client.options(
            "/v1/config",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        denied = await client.options(
            "/v1/config",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in denied.headers
    assert allowed.headers.get("access-control-allow-credentials") is None
