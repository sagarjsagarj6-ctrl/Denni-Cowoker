from dynamic_agents.api.app import create_app
from dynamic_agents.core.errors import OrchestrationError
from dynamic_agents.core.orchestrator import OrchestrationService, _RunControl
from dynamic_agents.models.domain import RunRecord, RunStatus


def test_run_control_requests_follow_persisted_status(repository, settings) -> None:
    service = OrchestrationService(settings, repository=repository)
    run_id = "run_" + "d" * 32
    run = RunRecord(run_id=run_id, request_id="req_controls", status=RunStatus.executing)
    repository.save_run(run)
    control = _RunControl()
    service._active_run_controls[run_id] = control

    assert service.request_run_pause(run_id) == "pause_requested"
    assert control.pause_requested

    control.paused = True
    control.resume_gate.clear()
    repository.save_run(run.model_copy(update={"status": RunStatus.paused}))
    assert service.request_run_resume(run_id) == "resume_requested"
    assert not control.pause_requested
    assert control.resume_gate.is_set()

    control.paused = True
    control.resume_gate.clear()
    assert service.request_run_cancel(run_id) == "cancel_requested"
    assert control.cancel_requested
    assert control.resume_gate.is_set()


def test_pause_and_cancel_reject_runs_without_active_execution(repository, settings) -> None:
    service = OrchestrationService(settings, repository=repository)
    run_id = "run_" + "e" * 32
    repository.save_run(
        RunRecord(run_id=run_id, request_id="req_terminal", status=RunStatus.completed)
    )
    service._active_run_controls[run_id] = _RunControl()

    try:
        service.request_run_pause(run_id)
    except OrchestrationError as exc:
        assert "executing run" in str(exc)
    else:
        raise AssertionError("completed run should not accept pause")

    try:
        service.request_run_cancel(run_id)
    except OrchestrationError as exc:
        assert "executing or paused run" in str(exc)
    else:
        raise AssertionError("completed run should not accept cancellation")


def test_pause_resume_and_cancel_routes_are_registered() -> None:
    paths = create_app().openapi()["paths"]

    assert "post" in paths["/v1/runs/{run_id}/pause"]
    assert "post" in paths["/v1/runs/{run_id}/resume"]
    assert "post" in paths["/v1/runs/{run_id}/cancel"]


def test_process_recovery_marks_paused_run_failed_and_keeps_its_checkpoint(
    repository, settings, monkeypatch
) -> None:
    service = OrchestrationService(settings, repository=repository)
    run_id = "run_" + "f" * 32
    paused = RunRecord(
        run_id=run_id,
        request_id="req_paused_recovery",
        status=RunStatus.paused,
        worker_pid=12345,
        team_id="team_saved",
        input_fingerprint="a" * 64,
    )
    repository.save_run(paused)
    monkeypatch.setattr(
        "dynamic_agents.core.orchestrator._process_is_alive", lambda _pid: False
    )

    assert service.recover_interrupted_runs() == [run_id]
    recovered = repository.get_run(run_id)
    assert recovered is not None
    assert recovered.status == RunStatus.failed
    assert recovered.team_id == "team_saved"
    assert recovered.input_fingerprint == "a" * 64
    events, _has_more = repository.list_run_events(run_id)
    assert [event.event_type for event in events] == ["run.interrupted"]
