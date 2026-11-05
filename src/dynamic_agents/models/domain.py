"""Pydantic domain contracts shared by planning, execution, API, and persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from dynamic_agents.models.capabilities import (
    AgentIdentity,
    CapabilityDescriptor,
    CapabilityFingerprint,
    CapabilityRequirementSet,
    SemanticCapabilityMatch,
    fingerprint_capabilities,
    normalize_capability_key,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RunStatus(StrEnum):
    accepted = "accepted"
    planning = "planning"
    executing = "executing"
    verifying = "verifying"
    paused = "paused"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class RunProgressEvent(StrictModel):
    """A safe, user-facing summary of an orchestration milestone."""

    sequence: int = Field(ge=1)
    stage: str = Field(min_length=1, max_length=32)
    status: Literal["active", "update", "completed", "failed"]
    message: str = Field(min_length=1, max_length=500)
    created_at: datetime = Field(default_factory=utc_now)


class InputKind(StrEnum):
    text = "text"
    file = "file"
    image = "image"
    audio = "audio"
    video = "video"


class InputFile(StrictModel):
    path: str
    display_name: str | None = None
    mime_type: str | None = None


class InputEnvelope(StrictModel):
    request_id: str
    text: str = ""
    files: list[InputFile] = Field(default_factory=list)
    company_id: str | None = None
    case_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvidenceItem(StrictModel):
    evidence_id: str
    source_name: str
    mime_type: str
    checksum_sha256: str
    source_location: str
    kind: InputKind = InputKind.file
    extracted_text: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    reference: str | None = None
    trusted: bool = False


class NormalizedInput(StrictModel):
    request_id: str
    text: str
    evidence: list[EvidenceItem] = Field(default_factory=list)
    company_id: str | None = None
    case_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CompanyContext(StrictModel):
    company_id: str
    company_name: str | None = None
    product: str | None = None
    retrieved_evidence_ids: list[str] = Field(default_factory=list)
    access_scope: str = "default"


class ModelProfile(StrictModel):
    profile_id: str
    provider: str
    model: str
    capabilities: list[str] = Field(default_factory=list)
    context_window: int = Field(default=8192, ge=256)
    supports_tools: bool = False
    supports_vision: bool = False
    cost_class: str = "low"
    latency_class: str = "normal"


class ToolPermission(StrictModel):
    tool_id: str
    allowed: bool = True
    reason: str = ""
    max_calls: int = Field(default=20, ge=0)


class ResourceLimits(StrictModel):
    max_model_calls: int = Field(default=10, ge=0)
    max_tool_calls: int = Field(default=20, ge=0)
    timeout_seconds: int = Field(default=300, ge=1)
    max_output_chars: int = Field(default=12000, ge=100)


class AgentSpec(StrictModel):
    agent_id: str
    role: str
    objective: str
    model_profile: ModelProfile
    system_instruction: str
    capabilities: list[CapabilityDescriptor] = Field(default_factory=list)
    identity: AgentIdentity | None = None
    context_policy: dict[str, Any] = Field(default_factory=dict)
    tool_ids: list[str] = Field(default_factory=list)
    permissions: list[ToolPermission] = Field(default_factory=list)
    input_requirements: list[str] = Field(default_factory=list)
    output_schema: str = "TaskResult"
    dependencies: list[str] = Field(default_factory=list)
    resource_limits: ResourceLimits = Field(default_factory=ResourceLimits)

    @model_validator(mode="after")
    def identity_matches_configuration(self) -> AgentSpec:
        if self.identity is None:
            return self
        if self.identity.agent_id != self.agent_id:
            raise ValueError("agent identity ID must match the configured agent ID")
        expected = fingerprint_capabilities(self.capabilities)
        if expected != self.identity.capability_fingerprint:
            raise ValueError("agent capability fingerprint does not match its capabilities")
        return self


class AgentLifecycleState(StrEnum):
    created = "created"
    registered = "registered"
    available = "available"
    assigned = "assigned"
    running = "running"
    idle = "idle"
    suspended = "suspended"
    failed = "failed"
    disabled = "disabled"
    archived = "archived"


class RegisteredAgent(StrictModel):
    """Persisted reusable agent configuration, separate from run runtime state."""

    identity: AgentIdentity
    configuration: AgentSpec
    lifecycle_state: AgentLifecycleState = AgentLifecycleState.available
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def identity_matches_configuration(self) -> RegisteredAgent:
        if self.identity.agent_id != self.configuration.agent_id:
            raise ValueError("registered identity ID must match configuration ID")
        if self.configuration.identity is not None:
            raise ValueError("registered configuration must not embed its registry identity")
        expected = fingerprint_capabilities(self.configuration.capabilities)
        if expected != self.identity.capability_fingerprint:
            raise ValueError("registered fingerprint does not match configured capabilities")
        return self


class AgentRuntimeState(StrEnum):
    created = "created"
    ready = "ready"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


class AgentRuntime(StrictModel):
    runtime_id: str
    agent_id: str
    state: AgentRuntimeState = AgentRuntimeState.created
    current_task_id: str | None = None
    usage: dict[str, int] = Field(default_factory=dict)


class TaskDependency(StrictModel):
    task_id: str
    depends_on: list[str] = Field(default_factory=list)


class Task(StrictModel):
    task_id: str
    title: str
    objective: str
    agent_id: str
    depends_on: list[str] = Field(default_factory=list)
    priority: int = Field(default=50, ge=0, le=100)
    timeout_seconds: int = Field(default=300, ge=1)
    max_retries: int = Field(default=1, ge=0, le=5)
    required: bool = True
    capability_requirement_ids: list[str] = Field(default_factory=list)


class TaskResult(StrictModel):
    task_id: str
    agent_id: str
    status: str
    summary: str
    findings: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    structured_output: dict[str, Any] = Field(default_factory=dict)
    retry_count: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime = Field(default_factory=utc_now)
    error_class: str | None = None


class AgentExecutionRecord(StrictModel):
    """One actual specialist invocation, stored independently of agent configuration."""

    execution_id: str = Field(min_length=1, max_length=96)
    run_id: str = Field(min_length=1, max_length=96)
    task_id: str = Field(min_length=1, max_length=100)
    agent_id: str = Field(min_length=1, max_length=128)
    status: Literal["succeeded", "failed"]
    duration_ms: int = Field(ge=0)
    model_calls: int = Field(default=0, ge=0)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    reported_cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    tool_calls: int = Field(default=0, ge=0)
    tool_failures: int = Field(default=0, ge=0)
    capability_keys: list[str] = Field(default_factory=list, max_length=64)
    error_class: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
    completed_at: datetime = Field(default_factory=utc_now)

    @field_validator("capability_keys")
    @classmethod
    def normalize_capability_keys(cls, values: list[str]) -> list[str]:
        normalized = [normalize_capability_key(value) for value in values]
        if any(len(value) < 2 for value in normalized):
            raise ValueError("execution capability keys must contain at least two characters")
        return list(dict.fromkeys(normalized))


class CapabilityPerformanceSummary(StrictModel):
    """Observed task outcomes for one capability assigned to an agent."""

    capability_key: str = Field(min_length=2, max_length=120)
    attempted_count: int = Field(default=0, ge=0)
    succeeded_count: int = Field(default=0, ge=0)
    failed_count: int = Field(default=0, ge=0)
    success_rate: float | None = Field(default=None, ge=0, le=1)


class AgentPerformanceSummary(StrictModel):
    """Measured execution aggregates with a conservative smoothed reliability score."""

    attempted_count: int = Field(default=0, ge=0)
    succeeded_count: int = Field(default=0, ge=0)
    failed_count: int = Field(default=0, ge=0)
    success_rate: float | None = Field(default=None, ge=0, le=1)
    reliability_score: float = Field(default=0.5, ge=0, le=1)
    average_duration_ms: int | None = Field(default=None, ge=0)
    model_calls: int = Field(default=0, ge=0)
    average_prompt_tokens: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    average_completion_tokens: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    token_usage_attempt_count: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    tool_failures: int = Field(default=0, ge=0)
    last_execution_at: datetime | None = None
    capability_success_rates: list[CapabilityPerformanceSummary] = Field(default_factory=list)


class AgentMessage(StrictModel):
    """A persisted reference linking a dependency result to its receiving task."""

    message_id: str = Field(min_length=1, max_length=96)
    run_id: str = Field(min_length=1, max_length=96)
    sender_agent_id: str = Field(min_length=1, max_length=100)
    recipient_agent_id: str = Field(min_length=1, max_length=100)
    source_task_id: str = Field(min_length=1, max_length=100)
    recipient_task_id: str = Field(min_length=1, max_length=100)
    message_type: Literal["task_result_handoff"]
    status: Literal["succeeded", "failed"]
    error_class: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
    finding_count: int = Field(default=0, ge=0)
    risk_count: int = Field(default=0, ge=0)
    recommendation_count: int = Field(default=0, ge=0)
    evidence_refs: list[str] = Field(default_factory=list, max_length=8)
    created_at: datetime = Field(default_factory=utc_now)


class VerificationResult(StrictModel):
    passed: bool
    score: float = Field(ge=0, le=1)
    contradictions: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    required_gates: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class Decision(StrictModel):
    outcome: str
    confidence: float = Field(ge=0, le=1)
    rationale: str
    conditions: list[str] = Field(default_factory=list)
    critical_risks: list[str] = Field(default_factory=list)
    required_tests: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)


class VerificationPlan(StrictModel):
    reviewer_agent_id: str
    checks: list[str] = Field(default_factory=list)
    required_evidence: list[str] = Field(default_factory=list)


class AgentCostEstimate(StrictModel):
    """Historical per-attempt cost estimate using measured tokens and operator rates."""

    agent_id: str = Field(min_length=1, max_length=128)
    estimated_cost_usd: float = Field(ge=0, allow_inf_nan=False)
    token_usage_attempt_count: int = Field(ge=1)
    average_prompt_tokens: float = Field(ge=0, allow_inf_nan=False)
    average_completion_tokens: float = Field(ge=0, allow_inf_nan=False)


class TeamPlan(StrictModel):
    request_id: str
    business_objective: str
    orchestration_mode: Literal["supervisor", "single_agent"] = "supervisor"
    assumptions: list[str] = Field(default_factory=list)
    agents: list[AgentSpec]
    tasks: list[Task]
    dependencies: list[TaskDependency] = Field(default_factory=list)
    shared_context_policy: dict[str, Any] = Field(default_factory=dict)
    verification_plan: VerificationPlan
    expected_deliverables: list[str] = Field(default_factory=list)
    resource_limits: ResourceLimits = Field(default_factory=ResourceLimits)
    capability_requirements: CapabilityRequirementSet | None = None
    capability_fingerprint: CapabilityFingerprint | None = None
    semantic_matches: list[SemanticCapabilityMatch] = Field(default_factory=list, max_length=256)
    registry_cost_estimates: list[AgentCostEstimate] = Field(default_factory=list, max_length=100)

    @field_validator("agents", "tasks")
    @classmethod
    def non_empty(cls, value: list[Any]) -> list[Any]:
        if not value:
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def requirement_fingerprint_matches(self) -> TeamPlan:
        if self.capability_requirements is None:
            if self.capability_fingerprint is not None:
                raise ValueError("team capability fingerprint requires capability requirements")
            return self
        if self.capability_fingerprint is None:
            raise ValueError("capability requirements require a capability fingerprint")
        expected = fingerprint_capabilities(
            requirement.capability
            for requirement in self.capability_requirements.requirements
        )
        if expected != self.capability_fingerprint:
            raise ValueError("team capability fingerprint does not match its requirements")
        return self


class Team(StrictModel):
    team_id: str
    request_id: str
    plan: TeamPlan
    runtimes: list[AgentRuntime] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    torn_down_at: datetime | None = None


class TeamSnapshot(StrictModel):
    snapshot_id: str
    team_id: str
    run_id: str
    original_objective: str
    team_plan: TeamPlan
    task_results: list[TaskResult] = Field(default_factory=list)
    final_decision: Decision
    verification: VerificationResult
    unresolved_questions: list[str] = Field(default_factory=list)
    useful_team_memory: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    model_metadata: list[ModelProfile] = Field(default_factory=list)
    framework_version: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ResumeTokenRecord(StrictModel):
    token_id: str
    token_hash: str
    snapshot_id: str
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime | None = None
    revoked: bool = False


class RunRecord(StrictModel):
    run_id: str
    request_id: str
    worker_pid: int | None = Field(default=None, ge=1)
    orchestration_mode: Literal["supervisor", "single_agent"] = "supervisor"
    status: RunStatus = RunStatus.accepted
    team_id: str | None = None
    snapshot_id: str | None = None
    input_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    company_id: str | None = None
    case_id: str | None = None
    error: str | None = None
    progress: list[RunProgressEvent] = Field(default_factory=list)
    task_results: list[TaskResult] = Field(default_factory=list)
    agent_messages: list[AgentMessage] = Field(default_factory=list)
    verification: VerificationResult | None = None
    decision: Decision | None = None
    model_calls: int = 0
    provider_response_calls: int = Field(default=0, ge=0)
    reported_token_calls: int = Field(default=0, ge=0)
    provider_prompt_tokens: int | None = Field(default=None, ge=0)
    provider_completion_tokens: int | None = Field(default=None, ge=0)
    provider_total_tokens: int | None = Field(default=None, ge=0)
    reported_cost_calls: int = Field(default=0, ge=0)
    provider_reported_cost_usd: float | None = Field(default=None, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    estimated_input_rate_per_million_usd: float | None = Field(
        default=None, ge=0, allow_inf_nan=False
    )
    estimated_output_rate_per_million_usd: float | None = Field(
        default=None, ge=0, allow_inf_nan=False
    )
    tool_calls: int = 0
    retry_count: int = 0
    replacement_count: int = Field(default=0, ge=0)
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None


class EvaluationRecord(StrictModel):
    evaluation_id: str
    case_id: str
    run_id: str
    passed: bool
    metrics: dict[str, float] = Field(default_factory=dict)
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
