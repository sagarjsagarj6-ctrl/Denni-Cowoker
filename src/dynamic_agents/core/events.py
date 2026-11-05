"""Typed, safe orchestration events with an ordered per-run cursor."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import Field, field_validator

from dynamic_agents.models.domain import StrictModel

ToolEventType = Literal["tool.started", "tool.completed", "tool.failed"]

RunEventType = Literal[
    "run.accepted",
    "run.resumed",
    "run.interrupted",
    "run.paused",
    "run.cancelled",
    "requirements.generated",
    "requirements.updated",
    "requirements.update_failed",
    "registry.search_started",
    "registry.search_completed",
    "agent.retrieved",
    "agent.created",
    "team.composition_completed",
    "stage.started",
    "stage.updated",
    "stage.completed",
    "stage.failed",
    "task.started",
    "task.completed",
    "task.failed",
    "task.checkpointed",
    "agent.replacement_assigned",
    "agent.handoff",
    "tool.started",
    "tool.completed",
    "tool.failed",
]

RunEventSource = Literal[
    "api", "orchestrator", "task_graph", "registry", "verification", "tool_registry"
]
SAFE_EVENT_METADATA_KEYS = frozenset(
    {
        "error_class",
        "failure_class",
        "model_calls",
        "tool_calls",
        "retry_count",
        "replacement_count",
        "preserved_task_count",
        "requirement_count",
        "revision",
        "invalidated_task_count",
        "mandatory_count",
        "optional_count",
        "available_agents",
        "scanned_agents",
        "lifecycle_excluded_count",
        "model_mismatch_count",
        "no_capability_overlap_count",
        "tool_gap_candidate_count",
        "exact_match_count",
        "partial_match_count",
        "semantic_candidate_count",
        "semantic_match_count",
        "semantic_search_error_count",
        "registry_duration_ms",
        "orchestration_mode",
        "reused_count",
        "created_count",
        "capability_count",
        "registered_count",
        "tool_id",
        "agent_count",
        "task_count",
        "finding_count",
        "risk_count",
        "recommendation_count",
        "evidence_ref_count",
    }
)


class RunEvent(StrictModel):
    """A provenance-stamped event containing operational metadata, never model reasoning."""

    event_id: str = Field(min_length=1, max_length=96)
    run_id: str = Field(min_length=1, max_length=96)
    sequence: int = Field(ge=1)
    event_type: RunEventType
    source: RunEventSource
    stage: str | None = Field(default=None, max_length=32)
    task_id: str | None = Field(default=None, max_length=100)
    agent_id: str | None = Field(default=None, max_length=100)
    recipient_agent_id: str | None = Field(default=None, max_length=100)
    status: Literal[
        "accepted", "active", "update", "completed", "failed", "succeeded", "paused", "cancelled"
    ] | None = None
    message: str = Field(min_length=1, max_length=500)
    data: dict[str, str | int | bool | None] = Field(default_factory=dict, max_length=16)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("data")
    @classmethod
    def validate_safe_metadata(
        cls, value: dict[str, str | int | bool | None]
    ) -> dict[str, str | int | bool | None]:
        for key, item in value.items():
            if key not in SAFE_EVENT_METADATA_KEYS:
                raise ValueError("event metadata key is not in the safe operational allowlist")
            if key in {"error_class", "failure_class"}:
                if not isinstance(item, str) or len(item) > 80 or not item.isidentifier():
                    raise ValueError("event failure classes must be identifiers")
            elif key == "tool_id":
                if not isinstance(item, str) or len(item) > 64 or not item.replace("_", "").isalnum():
                    raise ValueError("tool IDs must be safe identifiers")
            elif key == "orchestration_mode":
                if item not in {"supervisor", "single_agent"}:
                    raise ValueError("orchestration mode must be a supported mode")
            elif type(item) is not int or item < 0:
                raise ValueError("event counters must be non-negative integers")
        return value
