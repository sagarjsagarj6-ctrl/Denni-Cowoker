import sqlite3

import pytest
from pydantic import ValidationError

from dynamic_agents.core.events import RunEvent
from dynamic_agents.models.domain import RunRecord


def make_event(run_id: str, sequence: int) -> RunEvent:
    return RunEvent(
        event_id=f"evt_{sequence}",
        run_id=run_id,
        sequence=sequence,
        event_type="task.completed",
        source="task_graph",
        stage="execution",
        task_id="task_01",
        agent_id="agent_01",
        status="completed",
        message="Task completed.",
        data={"model_calls": 1},
    )


def test_run_event_rejects_unbounded_or_nested_payloads() -> None:
    with pytest.raises(ValidationError):
        RunEvent(
            event_id="evt_bad",
            run_id="run_bad",
            sequence=1,
            event_type="task.completed",
            source="task_graph",
            message="Task completed.",
            data={"prompt": {"raw": "not allowed"}},  # type: ignore[dict-item]
        )
    with pytest.raises(ValidationError):
        RunEvent(
            event_id="evt_bad_key",
            run_id="run_bad",
            sequence=1,
            event_type="task.completed",
            source="task_graph",
            message="Task completed.",
            data={"prompt text": "not an identifier"},
        )
    with pytest.raises(ValidationError):
        RunEvent(
            event_id="evt_prompt",
            run_id="run_bad",
            sequence=1,
            event_type="task.completed",
            source="task_graph",
            message="Task completed.",
            data={"prompt": "raw model prompt"},
        )


def test_run_event_accepts_bounded_planning_metrics() -> None:
    event = RunEvent(
        event_id="evt_plan",
        run_id="run_plan",
        sequence=1,
        event_type="registry.search_completed",
        source="registry",
        stage="planning",
        status="completed",
        message="Registry matching completed.",
        data={
            "available_agents": 4,
            "reused_count": 1,
            "created_count": 2,
        },
    )

    assert event.data["reused_count"] == 1


def test_run_control_events_are_typed() -> None:
    for event_type, status in (
        ("run.paused", "paused"),
        ("run.cancelled", "cancelled"),
    ):
        event = RunEvent(
            event_id=f"evt_{event_type.replace('.', '_')}",
            run_id="run_controls",
            sequence=1,
            event_type=event_type,
            source="orchestrator",
            stage="execution",
            status=status,
            message="Run control applied at a task boundary.",
        )
        assert event.event_type == event_type


def test_repository_appends_ordered_cursor_pages_and_rejects_duplicate_sequence(
    repository,
) -> None:
    run_id = "run_events"
    repository.save_run(RunRecord(run_id=run_id, request_id="req_events"))
    for sequence in range(1, 4):
        repository.append_run_event(make_event(run_id, sequence))

    first_page, first_has_more = repository.list_run_events(
        run_id, after_sequence=0, limit=2
    )
    second_page, second_has_more = repository.list_run_events(
        run_id, after_sequence=first_page[-1].sequence, limit=2
    )

    assert [event.sequence for event in first_page] == [1, 2]
    assert first_has_more is True
    assert [event.sequence for event in second_page] == [3]
    assert second_has_more is False
    assert repository.last_run_event_sequence(run_id) == 3
    with pytest.raises(sqlite3.IntegrityError):
        repository.append_run_event(make_event(run_id, 3))
