"""End-to-end case orchestration service."""

from __future__ import annotations

import asyncio
import ctypes
import errno
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from dynamic_agents._version import __version__
from dynamic_agents.agents.registry import AgentRegistry
from dynamic_agents.agents.runtime import AgentRuntime
from dynamic_agents.config.settings import Settings
from dynamic_agents.core.errors import (
    ConfigurationError,
    NotFoundError,
    OrchestrationError,
    RunCancelled,
)
from dynamic_agents.core.events import RunEvent, RunEventSource, RunEventType, ToolEventType
from dynamic_agents.core.lifecycle import TeamBuilder
from dynamic_agents.input.normalizer import InputNormalizer
from dynamic_agents.knowledge.retrieval import KnowledgeRetriever
from dynamic_agents.master.planner import MasterPlanner
from dynamic_agents.master.policies import TeamPlanValidator
from dynamic_agents.models.domain import (
    AgentExecutionRecord,
    AgentMessage,
    Decision,
    EvidenceItem,
    InputEnvelope,
    InputFile,
    NormalizedInput,
    RunProgressEvent,
    RunRecord,
    RunStatus,
    TaskResult,
    TeamPlan,
    TeamSnapshot,
    VerificationResult,
)
from dynamic_agents.models.domain import AgentRuntime as AgentRuntimeRecord
from dynamic_agents.models.gateway import (
    ModelGateway,
    ModelUsageTotals,
    activate_model_usage,
    make_gateway,
    reset_model_usage,
)
from dynamic_agents.models.router import ModelRouter
from dynamic_agents.persistence.repositories import Repository
from dynamic_agents.persistence.tokens import TokenManager
from dynamic_agents.tasks.graph import TaskGraph
from dynamic_agents.tools.base import Tool
from dynamic_agents.tools.builtin import (
    CalculatorTool,
    CsvAnalyzerTool,
    DocxTextExtractorTool,
    FileReaderTool,
    JsonReaderTool,
    PdfTextExtractorTool,
    SpreadsheetAnalyzerTool,
)
from dynamic_agents.tools.registry import ToolRegistry

#: The closed set of decision outcomes the platform is allowed to emit.
DECISION_OUTCOMES = (
    "approved",
    "conditional_approval",
    "requires_review",
    "insufficient_evidence",
    "rejected",
)


def _process_is_alive(process_id: int) -> bool:
    """Check local process ownership conservatively before interrupting a run."""
    if os.name == "nt":
        loader_name = "WinDLL"
        kernel32 = getattr(ctypes, loader_name)("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
        open_process.restype = ctypes.c_void_p
        handle = open_process(0x1000, 0, process_id)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            # ERROR_INVALID_PARAMETER means the PID is absent. Other errors,
            # including access denied, are treated as live to avoid false recovery.
            return ctypes.get_last_error() != 87
        exit_code = ctypes.c_ulong()
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
        get_exit_code.restype = ctypes.c_int
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = (ctypes.c_void_p,)
        close_handle.restype = ctypes.c_int
        try:
            if not get_exit_code(handle, ctypes.byref(exit_code)):
                return True
            return exit_code.value == 259  # STILL_ACTIVE
        finally:
            close_handle(handle)
    try:
        os.kill(process_id, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.ESRCH or getattr(exc, "winerror", None) == 87:
            return False
        # Unknown OS errors are ambiguous; never risk interrupting a live owner.
        return True


class DecisionDraft(BaseModel):
    """Structured shape requested from the model during decision synthesis."""

    outcome: str
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    rationale: str = ""
    conditions: list[str] = Field(default_factory=list)
    required_tests: list[str] = Field(default_factory=list)
    critical_risks: list[str] = Field(default_factory=list)


class _RunControl:
    """In-process cooperative controls for one active task graph."""

    def __init__(self) -> None:
        self.resume_gate = asyncio.Event()
        self.resume_gate.set()
        self.pause_requested = False
        self.paused = False
        self.cancel_requested = False


class OrchestrationService:
    """Coordinates input, planning, policy, execution, verification, and persistence."""

    def __init__(
        self,
        settings: Settings,
        repository: Repository | None = None,
        gateway: ModelGateway | None = None,
        tools: list[Tool] | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository or Repository(
            __import__("dynamic_agents.persistence.db", fromlist=["Database"]).Database(settings)
        )
        self.agent_registry = AgentRegistry(self.repository)
        self.token_manager = TokenManager(self.repository)
        self._gateway = gateway
        model = settings.active_model
        self.router = ModelRouter(settings.provider, model)
        self.normalizer = InputNormalizer(settings)
        self.builder = TeamBuilder()
        self.tools = ToolRegistry(
            [
                CalculatorTool(),
                FileReaderTool(),
                JsonReaderTool(),
                CsvAnalyzerTool(),
                PdfTextExtractorTool(),
                DocxTextExtractorTool(),
                SpreadsheetAnalyzerTool(),
                *(tools or []),
            ]
        )
        self.planner = MasterPlanner(
            settings,
            self.router,
            available_tool_ids=self.tools.tool_ids,
        )
        self.validator = TeamPlanValidator(
            settings,
            allowed_tool_ids=self.tools.tool_ids,
        )
        self._active_requirement_updates: dict[str, asyncio.Queue[str]] = {}
        self._active_run_controls: dict[str, _RunControl] = {}

    def recover_interrupted_runs(self) -> list[str]:
        """Mark runs owned by a previous API process failed, retaining checkpoints."""
        recovered: list[str] = []
        for run in self.repository.list_active_runs():
            if run.worker_pid is not None and _process_is_alive(run.worker_pid):
                continue
            retryable_checkpoint = bool(run.team_id and run.input_fingerprint)
            message = (
                "The previous API process stopped during this run. Its checkpoint is preserved "
                "and can be retried with the original inputs."
                if retryable_checkpoint
                else "The previous API process stopped before a retryable team checkpoint was saved. "
                "Start a new run to continue."
            )
            interrupted = run.model_copy(
                update={
                    "status": RunStatus.failed,
                    "error": "Run interrupted when its previous API process stopped.",
                    "completed_at": datetime.now(timezone.utc),
                    "progress": [
                        *run.progress,
                        RunProgressEvent(
                            sequence=len(run.progress) + 1,
                            stage="recovery",
                            status="failed",
                            message=message,
                        ),
                    ],
                }
            )
            event = RunEvent(
                event_id=f"evt_{uuid4().hex}",
                run_id=run.run_id,
                sequence=1,
                event_type="run.interrupted",
                source="orchestrator",
                stage="recovery",
                status="failed",
                message=message,
                data={"error_class": "ProcessRestart"},
            )
            if self.repository.save_interrupted_run(interrupted, event):
                recovered.append(run.run_id)
        return recovered

    def queue_requirement_update(self, run_id: str, text: str) -> None:
        """Queue a user amendment for the next safe task-graph boundary."""
        updates = self._active_requirement_updates.get(run_id)
        if updates is None:
            raise OrchestrationError("This run is not accepting requirement updates.")
        try:
            updates.put_nowait(text.strip())
        except asyncio.QueueFull as exc:
            raise OrchestrationError("This run already has several pending updates.") from exc

    def request_run_pause(self, run_id: str) -> str:
        """Pause an executing run after its current task wave is checkpointed."""
        run = self.get_run(run_id)
        control = self._active_run_controls.get(run_id)
        if run is None:
            raise NotFoundError("run not found")
        if run.status == RunStatus.paused and control is not None:
            return "paused"
        if run.status != RunStatus.executing or control is None:
            raise OrchestrationError("Only an executing run can be paused.")
        if control.cancel_requested:
            raise OrchestrationError("This run is already stopping.")
        control.pause_requested = True
        return "pause_requested"

    def request_run_resume(self, run_id: str) -> str:
        """Release a paused run so it can continue at the next task wave."""
        run = self.get_run(run_id)
        control = self._active_run_controls.get(run_id)
        if run is None:
            raise NotFoundError("run not found")
        if run.status != RunStatus.paused or control is None or not control.paused:
            raise OrchestrationError("This run is not paused in the current API process.")
        if control.cancel_requested:
            raise OrchestrationError("This run is already stopping.")
        control.pause_requested = False
        control.resume_gate.set()
        return "resume_requested"

    def request_run_cancel(self, run_id: str) -> str:
        """Cancel an executing or paused run at its next safe task boundary."""
        run = self.get_run(run_id)
        control = self._active_run_controls.get(run_id)
        if run is None:
            raise NotFoundError("run not found")
        if run.status not in {RunStatus.executing, RunStatus.paused} or control is None:
            raise OrchestrationError("Only an executing or paused run can be cancelled.")
        control.cancel_requested = True
        control.resume_gate.set()
        return "cancel_requested"

    @property
    def gateway(self) -> ModelGateway:
        """Create the model gateway only when a chat or run needs it."""
        if self._gateway is None:
            self._gateway = make_gateway(
                self.settings.provider,
                api_key=self.settings.openrouter_api_key,
                google_api_key=self.settings.google_api_key,
                base_url=self.settings.openrouter_base_url,
                model=self.settings.active_model,
            )
        return self._gateway

    async def aclose(self) -> None:
        """Release pooled provider connections held by the gateway."""
        gateway = self._gateway
        self._gateway = None
        if gateway is None:
            return
        closer = getattr(gateway, "aclose", None)
        if closer is None:
            return
        try:
            await closer()
        except Exception:  # pragma: no cover - shutdown must never raise
            pass

    async def run(
        self,
        envelope: InputEnvelope,
        plan_override: TeamPlan | None = None,
        run_id: str | None = None,
        *,
        completed_results: list[TaskResult] | None = None,
        checkpoint_run: RunRecord | None = None,
        expected_input_fingerprint: str | None = None,
    ) -> tuple[RunRecord, str]:
        if checkpoint_run is None:
            run = RunRecord(
                run_id=run_id or f"run_{uuid4().hex}",
                request_id=envelope.request_id,
                worker_pid=os.getpid(),
                orchestration_mode=(
                    envelope.metadata.get("orchestration_mode", "supervisor")
                    if envelope.metadata.get("orchestration_mode") in {"supervisor", "single_agent"}
                    else "supervisor"
                ),
            )
            baseline_model_calls = 0
            baseline_tool_calls = 0
            baseline_retry_count = 0
            baseline_replacement_count = 0
            prior_failure_model_calls: dict[str, int] = {}
            prior_failure_retry_counts: dict[str, int] = {}
            estimated_input_rate = self.settings.model_input_cost_per_million_usd
            estimated_output_rate = self.settings.model_output_cost_per_million_usd
        else:
            if run_id is not None and run_id != checkpoint_run.run_id:
                raise ValueError("checkpoint resume must keep the original run ID")
            run = checkpoint_run.model_copy(
                update={
                    "status": RunStatus.accepted,
                    "worker_pid": os.getpid(),
                    "error": None,
                    "snapshot_id": None,
                    "verification": None,
                    "decision": None,
                    "completed_at": None,
                    "task_results": checkpoint_run.task_results,
                }
            )
            baseline_model_calls = checkpoint_run.model_calls
            baseline_tool_calls = checkpoint_run.tool_calls
            baseline_retry_count = checkpoint_run.retry_count
            baseline_replacement_count = checkpoint_run.replacement_count
            prior_failure_model_calls = {
                item.task_id: item.model_calls
                for item in checkpoint_run.task_results
                if item.status == "failed"
            }
            prior_failure_retry_counts = {
                item.task_id: item.retry_count
                for item in checkpoint_run.task_results
                if item.status == "failed"
            }
            prior_failure_tool_calls = {
                item.task_id: item.tool_calls
                for item in checkpoint_run.task_results
                if item.status == "failed"
            }
            estimated_input_rate = checkpoint_run.estimated_input_rate_per_million_usd
            estimated_output_rate = checkpoint_run.estimated_output_rate_per_million_usd
        if checkpoint_run is None:
            prior_failure_tool_calls = {}
        task_model_call_counts = dict(prior_failure_model_calls)
        task_tool_call_counts = dict(prior_failure_tool_calls)
        task_current_model_calls: dict[str, int] = {}
        task_current_tool_calls: dict[str, int] = {}
        task_current_retry_counts: dict[str, int] = {}
        task_retry_baselines = {
            task_id: retry_count + 1
            for task_id, retry_count in prior_failure_retry_counts.items()
        }
        model_usage = ModelUsageTotals(
            provider_response_calls=run.provider_response_calls,
            reported_token_calls=run.reported_token_calls,
            prompt_tokens=run.provider_prompt_tokens,
            completion_tokens=run.provider_completion_tokens,
            total_tokens=run.provider_total_tokens,
            reported_cost_calls=run.reported_cost_calls,
            reported_cost_usd=run.provider_reported_cost_usd,
        )
        run = run.model_copy(
            update={
                "estimated_input_rate_per_million_usd": estimated_input_rate,
                "estimated_output_rate_per_million_usd": estimated_output_rate,
            }
        )
        self.repository.save_run(run)
        requirement_updates: asyncio.Queue[str] = asyncio.Queue(maxsize=8)
        self._active_requirement_updates[run.run_id] = requirement_updates
        control = _RunControl()
        self._active_run_controls[run.run_id] = control
        current_stage = "input"
        event_sequence = self.repository.last_run_event_sequence(run.run_id)
        tool_failures_by_task_agent: dict[tuple[str, str], int] = {}

        def record_event(
            event_type: RunEventType,
            *,
            source: RunEventSource,
            message: str,
            stage: str | None = None,
            task_id: str | None = None,
            agent_id: str | None = None,
            recipient_agent_id: str | None = None,
            status: Literal[
                "accepted", "active", "update", "completed", "failed", "succeeded",
                "paused", "cancelled",
            ]
            | None = None,
            data: dict[str, str | int | bool | None] | None = None,
        ) -> None:
            nonlocal event_sequence
            event_sequence += 1
            self.repository.append_run_event(
                RunEvent(
                    event_id=f"evt_{uuid4().hex}",
                    run_id=run.run_id,
                    sequence=event_sequence,
                    event_type=event_type,
                    source=source,
                    stage=stage,
                    task_id=task_id,
                    agent_id=agent_id,
                    recipient_agent_id=recipient_agent_id,
                    status=status,
                    message=message,
                    data=data or {},
                )
            )

        def record_progress(
            stage: str,
            message: str,
            status: Literal["active", "update", "completed", "failed"] = "update",
            *,
            event_type: RunEventType | None = None,
            source: RunEventSource = "orchestrator",
            task_id: str | None = None,
            agent_id: str | None = None,
            data: dict[str, str | int | bool | None] | None = None,
        ) -> None:
            nonlocal run
            event = RunProgressEvent(
                sequence=len(run.progress) + 1,
                stage=stage,
                status=status,
                message=message,
            )
            run = run.model_copy(
                update={
                    "progress": [*run.progress, event],
                    "provider_response_calls": model_usage.provider_response_calls,
                    "reported_token_calls": model_usage.reported_token_calls,
                    "provider_prompt_tokens": model_usage.prompt_tokens,
                    "provider_completion_tokens": model_usage.completion_tokens,
                    "provider_total_tokens": model_usage.total_tokens,
                    "reported_cost_calls": model_usage.reported_cost_calls,
                    "provider_reported_cost_usd": model_usage.reported_cost_usd,
                    "estimated_cost_usd": model_usage.estimate_cost_usd(
                        estimated_input_rate, estimated_output_rate
                    ),
                    "estimated_input_rate_per_million_usd": estimated_input_rate,
                    "estimated_output_rate_per_million_usd": estimated_output_rate,
                }
            )
            self.repository.save_run(run)
            stage_event_types: dict[str, RunEventType] = {
                "active": "stage.started",
                "update": "stage.updated",
                "completed": "stage.completed",
                "failed": "stage.failed",
            }
            resolved_event_type = event_type or stage_event_types[status]
            record_event(
                resolved_event_type,
                source=source,
                stage=stage,
                task_id=task_id,
                agent_id=agent_id,
                status=status,
                message=message,
                data=data,
            )

        def record_planner_event(
            event_type: RunEventType,
            message: str,
            data: dict[str, str | int | bool | None],
            agent_id: str | None,
        ) -> None:
            registry_events = {
                "registry.search_started",
                "registry.search_completed",
                "agent.retrieved",
                "agent.created",
            }
            record_event(
                event_type,
                source="registry" if event_type in registry_events else "orchestrator",
                stage="planning",
                agent_id=agent_id,
                status="active" if event_type == "registry.search_started" else "completed",
                message=message,
                data=data,
            )

        def record_tool_event(
            event_type: ToolEventType,
            tool_id: str,
            task_id: str,
            agent_id: str,
            error_class: str | None,
        ) -> None:
            if event_type == "tool.failed":
                key = (task_id, agent_id)
                tool_failures_by_task_agent[key] = tool_failures_by_task_agent.get(key, 0) + 1
            event_messages: dict[
                ToolEventType, tuple[str, Literal["active", "completed", "failed"]]
            ] = {
                "tool.started": ("started", "active"),
                "tool.completed": ("completed", "completed"),
                "tool.failed": ("failed", "failed"),
            }
            verb, status = event_messages[event_type]
            message = f"Tool {tool_id} {verb} for the assigned task."
            data: dict[str, str | int | bool | None] = {"tool_id": tool_id}
            if error_class is not None:
                data["error_class"] = error_class
                message = f"Tool {tool_id} failed ({error_class})."
            record_event(
                event_type,
                source="tool_registry",
                stage="execution",
                task_id=task_id,
                agent_id=agent_id,
                status=status,
                message=message,
                data=data,
            )

        model_usage_context = activate_model_usage(model_usage)
        try:
            record_progress(
                "input",
                "Retry request received." if checkpoint_run else "Case request received.",
                "completed",
                event_type="stage.completed" if checkpoint_run else "run.accepted",
                source="api",
            )
            current_stage = "normalization"
            record_progress(
                current_stage,
                "Normalizing the request and extracting attached evidence.",
                "active",
            )
            normalized = self.normalizer.normalize(envelope)
            if checkpoint_run is not None:
                normalized = normalized.model_copy(
                    update={
                        "metadata": {
                            **normalized.metadata,
                            "orchestration_mode": checkpoint_run.orchestration_mode,
                        }
                    }
                )
            conversation_context = str(
                normalized.metadata.get("conversation_context", "")
            )[-4_000:]
            retrieval_query = "\n".join(
                part for part in (conversation_context, normalized.text) if part
            )[-8_000:]
            retrieved_chunks = KnowledgeRetriever(
                self.repository, min(self.settings.knowledge_top_k, 8)
            ).search(retrieval_query, company_id=normalized.company_id)
            rag_evidence = []
            for chunk in retrieved_chunks:
                chunk_id = str(chunk.get("chunk_id") or uuid4().hex)
                text = str(chunk.get("text") or "")[:8_000]
                if not text.strip():
                    continue
                rag_evidence.append(
                    EvidenceItem(
                        evidence_id=f"ev_rag_{chunk_id}",
                        source_name=str(chunk.get("source_name") or "Company knowledge document")[:200],
                        mime_type="text/plain",
                        checksum_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                        source_location=f"knowledge://{chunk_id}",
                        extracted_text=text,
                        metadata={
                            "source": "company_knowledge_base",
                            "chunk_id": chunk_id,
                            "company_id": normalized.company_id,
                        },
                        reference=chunk_id,
                        trusted=False,
                    )
                )
            if rag_evidence:
                normalized = normalized.model_copy(
                    update={"evidence": [*normalized.evidence, *rag_evidence]}
                )
            input_fingerprint = self._input_fingerprint(normalized)
            if (
                expected_input_fingerprint is not None
                and input_fingerprint != expected_input_fingerprint
            ):
                raise OrchestrationError(
                    "retry input or company knowledge changed; successful checkpoints were not reused"
                )
            if checkpoint_run is not None:
                record_event(
                    "run.resumed",
                    source="api",
                    stage="execution",
                    status="update",
                    message="Retry input fingerprint verified; successful task checkpoints may be reused.",
                    data={"preserved_task_count": len(completed_results or [])},
                )
            run = run.model_copy(
                update={
                    "input_fingerprint": input_fingerprint,
                    "company_id": normalized.company_id,
                    "case_id": normalized.case_id,
                    "task_results": completed_results or [],
                }
            )
            self.repository.save_run(run)
            evidence_count = len(normalized.evidence)
            rag_count = len(rag_evidence)
            record_progress(
                current_stage,
                f"Input is ready with {evidence_count} evidence item(s), including {rag_count} shared company knowledge chunk(s).",
                "completed",
            )

            current_stage = "planning"
            run = run.model_copy(update={"status": RunStatus.planning})
            self.repository.save_run(run)
            record_progress(
                current_stage,
                "Master Agent is analyzing the request and generating capability requirements.",
                "active",
            )
            if plan_override is None:
                plan = await self.planner.plan_for_task(
                    normalized,
                    self.gateway,
                    self.agent_registry,
                    event_callback=record_planner_event,
                )
            else:
                plan = plan_override.model_copy(
                    update={
                        "request_id": normalized.request_id,
                        "business_objective": normalized.text or plan_override.business_objective,
                    }
                )
            capability_count = (
                len(plan.capability_requirements.requirements)
                if plan.capability_requirements
                else 0
            )
            fingerprint = (
                plan.capability_fingerprint.digest[:12]
                if plan.capability_fingerprint
                else "unavailable"
            )
            record_progress(
                current_stage,
                f"Master Agent generated {capability_count} task capability requirement(s); "
                f"fingerprint {fingerprint}.",
                "update",
            )
            roles = [agent.role.replace("_", " ").title() for agent in plan.agents]
            record_progress(
                current_stage,
                f"Built a temporary team of {len(roles)} agents: {', '.join(roles)}.",
                "completed",
            )

            current_stage = "assignment"
            record_progress(
                current_stage,
                "Validating dependencies and assigning scoped specialist tasks.",
                "active",
            )
            self.validator.validate(plan)
            team = self.builder.build(plan)
            self.repository.save_team(team)
            record_progress(
                current_stage,
                f"Assigned {len(plan.tasks)} tasks across {len(plan.agents)} agents.",
                "completed",
            )
            record_event(
                "team.composition_completed",
                source="orchestrator",
                stage="assignment",
                status="completed",
                message="The validated team plan is ready for task execution.",
                data={
                    "agent_count": len(plan.agents),
                    "task_count": len(plan.tasks),
                    "orchestration_mode": plan.orchestration_mode,
                },
            )
            run = run.model_copy(update={"status": RunStatus.executing, "team_id": team.team_id})
            self.repository.save_run(run)
            runtimes = {
                agent.agent_id: AgentRuntime(
                    agent, self.gateway, self.tools, event_callback=record_tool_event
                )
                for agent in plan.agents
            }
            runtime_specs = {agent.agent_id: agent for agent in plan.agents}
            current_stage = "execution"
            record_progress(
                current_stage,
                f"Specialist agents are working through {len(plan.tasks)} tasks.",
                "active",
            )
            completed_task_ids: set[str] = set()
            task_failure_status: dict[str, int | None] = {}

            def record_agent_handoff(task, source_result) -> None:
                nonlocal run
                succeeded = source_result.status == "succeeded"
                handoff = AgentMessage(
                    message_id=f"msg_{uuid4().hex}",
                    run_id=run.run_id,
                    sender_agent_id=source_result.agent_id,
                    recipient_agent_id=task.agent_id,
                    source_task_id=source_result.task_id,
                    recipient_task_id=task.task_id,
                    message_type="task_result_handoff",
                    status="succeeded" if succeeded else "failed",
                    error_class=source_result.error_class,
                    finding_count=len(source_result.findings),
                    risk_count=len(source_result.risks),
                    recommendation_count=len(source_result.recommendations),
                    evidence_refs=source_result.evidence_refs[:8],
                )
                run = run.model_copy(update={"agent_messages": [*run.agent_messages, handoff]})
                self.repository.save_run(run)
                record_event(
                    "agent.handoff",
                    source="task_graph",
                    stage="execution",
                    task_id=task.task_id,
                    agent_id=source_result.agent_id,
                    recipient_agent_id=task.agent_id,
                    status="completed" if succeeded else "failed",
                    message="Structured prerequisite results were handed to the assigned specialist task.",
                    data={
                        "finding_count": len(source_result.findings),
                        "risk_count": len(source_result.risks),
                        "recommendation_count": len(source_result.recommendations),
                        "evidence_ref_count": len(source_result.evidence_refs),
                    },
                )

            async def runner(task, prior):
                runtime = runtimes.get(task.agent_id)
                runtime_spec = runtime_specs.get(task.agent_id)
                if runtime is None or runtime_spec is None:
                    raise RuntimeError("assigned task has no active agent runtime")
                role = runtime_spec.role.replace("_", " ").title()
                timer_started = time.perf_counter()
                tool_failure_key = (task.task_id, task.agent_id)
                tool_failures_before = tool_failures_by_task_agent.get(tool_failure_key, 0)
                calls_before = runtime.model_calls
                tool_calls_before = runtime.tool_calls

                def save_execution_record(
                    *,
                    status: Literal["succeeded", "failed"],
                    model_calls: int,
                    tool_calls: int,
                    usage: ModelUsageTotals,
                    error_class: str | None = None,
                ) -> None:
                    capability_keys_by_id = {
                        requirement.requirement_id: requirement.capability.key
                        for requirement in (
                            plan.capability_requirements.requirements
                            if plan.capability_requirements
                            else []
                        )
                    }
                    self.repository.save_agent_execution(
                        AgentExecutionRecord(
                            execution_id=f"exec_{uuid4().hex}",
                            run_id=run.run_id,
                            task_id=task.task_id,
                            agent_id=task.agent_id,
                            status=status,
                            duration_ms=max(0, round((time.perf_counter() - timer_started) * 1000)),
                            model_calls=model_calls,
                            prompt_tokens=usage.prompt_tokens,
                            completion_tokens=usage.completion_tokens,
                            reported_cost_usd=usage.reported_cost_usd,
                            tool_calls=tool_calls,
                            tool_failures=max(
                                0,
                                tool_failures_by_task_agent.get(tool_failure_key, 0)
                                - tool_failures_before,
                            ),
                            capability_keys=[
                                capability_keys_by_id[requirement_id]
                                for requirement_id in task.capability_requirement_ids
                                if requirement_id in capability_keys_by_id
                            ],
                            error_class=error_class,
                            completed_at=datetime.now(timezone.utc),
                        )
                    )

                record_progress(
                    "execution",
                    f"{role} agent started: {task.title}.",
                    "update",
                    event_type="task.started",
                    source="task_graph",
                    task_id=task.task_id,
                    agent_id=task.agent_id,
                )
                try:
                    agent_usage = ModelUsageTotals()
                    agent_usage_context = activate_model_usage(agent_usage)
                    try:
                        result = await runtime.execute(task, normalized, prior)
                    finally:
                        reset_model_usage(agent_usage_context)
                        model_usage.merge(agent_usage)
                except BaseException as exc:
                    model_call_delta = runtime.model_calls - calls_before
                    tool_call_delta = runtime.tool_calls - tool_calls_before
                    save_execution_record(
                        status="failed",
                        model_calls=model_call_delta,
                        tool_calls=tool_call_delta,
                        usage=agent_usage,
                        error_class=type(exc).__name__,
                    )
                    task_model_call_counts[task.task_id] = task_model_call_counts.get(
                        task.task_id, 0
                    ) + model_call_delta
                    task_tool_call_counts[task.task_id] = task_tool_call_counts.get(
                        task.task_id, 0
                    ) + tool_call_delta
                    task_current_model_calls[task.task_id] = (
                        task_current_model_calls.get(task.task_id, 0) + model_call_delta
                    )
                    task_current_tool_calls[task.task_id] = (
                        task_current_tool_calls.get(task.task_id, 0) + tool_call_delta
                    )
                    status_code = getattr(exc, "status_code", None)
                    task_failure_status[task.task_id] = (
                        status_code if isinstance(status_code, int) else None
                    )
                    record_progress(
                        "execution",
                        f"{role} agent attempt failed for {task.title} ({type(exc).__name__}).",
                        "update",
                        event_type="task.failed",
                        source="task_graph",
                        task_id=task.task_id,
                        agent_id=task.agent_id,
                        data={"error_class": type(exc).__name__},
                    )
                    raise
                model_call_delta = runtime.model_calls - calls_before
                tool_call_delta = runtime.tool_calls - tool_calls_before
                save_execution_record(
                    status="failed" if result.status == "failed" else "succeeded",
                    model_calls=model_call_delta,
                    tool_calls=tool_call_delta,
                    usage=agent_usage,
                    error_class=result.error_class,
                )
                task_model_call_counts[task.task_id] = task_model_call_counts.get(
                    task.task_id, 0
                ) + model_call_delta
                task_tool_call_counts[task.task_id] = task_tool_call_counts.get(
                    task.task_id, 0
                ) + tool_call_delta
                task_current_model_calls[task.task_id] = (
                    task_current_model_calls.get(task.task_id, 0) + model_call_delta
                )
                task_current_tool_calls[task.task_id] = (
                    task_current_tool_calls.get(task.task_id, 0) + tool_call_delta
                )
                result = result.model_copy(
                    update={
                        "model_calls": task_model_call_counts[task.task_id],
                        "tool_calls": task_tool_call_counts[task.task_id],
                    }
                )
                completed_task_ids.add(task.task_id)
                task_failure_status.pop(task.task_id, None)
                record_progress(
                    "execution",
                    f"{role} agent finished {task.title} ({len(completed_task_ids)}/{len(plan.tasks)}).",
                    "update",
                    event_type="task.completed",
                    source="task_graph",
                    task_id=task.task_id,
                    agent_id=task.agent_id,
                    data={"model_calls": model_call_delta, "tool_calls": tool_call_delta},
                )
                return result

            replacement_count = 0

            async def recover_failed_task(task, failure):
                nonlocal plan, run, team, replacement_count
                if task_failure_status.get(task.task_id) == 429:
                    record_progress(
                        "execution",
                        f"Recovery stopped for {task.title} after the model provider rate-limited the request; completed task checkpoints are preserved.",
                        "update",
                    )
                    return None
                if (
                    baseline_replacement_count + replacement_count
                    >= self.settings.max_agent_replacements_per_run
                    or len(plan.agents) >= self.settings.max_agents_per_run
                ):
                    return None
                failed_spec = runtime_specs.get(task.agent_id)
                if failed_spec is None:
                    return None
                replacement = self.agent_registry.create_replacement(
                    failed_spec,
                    failure_class=failure.error_class or "TaskError",
                )
                replacement_count += 1
                run = run.model_copy(
                    update={
                        "replacement_count": baseline_replacement_count + replacement_count
                    }
                )
                runtime_specs[replacement.agent_id] = replacement
                runtimes[replacement.agent_id] = AgentRuntime(
                    replacement,
                    self.gateway,
                    self.tools,
                    event_callback=record_tool_event,
                )
                plan = plan.model_copy(update={"agents": [*plan.agents, replacement]})
                self.validator.validate(plan)
                team = team.model_copy(
                    update={
                        "plan": plan,
                        "runtimes": [
                            *team.runtimes,
                            AgentRuntimeRecord(
                                runtime_id=f"rt_{uuid4().hex}",
                                agent_id=replacement.agent_id,
                                state="ready",
                            ),
                        ],
                    }
                )
                self.repository.save_team(team)
                record_progress(
                    "execution",
                    f"Master Agent assigned a replacement for {task.title} after {failure.error_class or 'TaskError'}; recovery slot {replacement_count} of {self.settings.max_agent_replacements_per_run}.",
                    "update",
                    event_type="agent.replacement_assigned",
                    source="registry",
                    task_id=task.task_id,
                    agent_id=replacement.agent_id,
                    data={
                        "failure_class": failure.error_class or "TaskError",
                        "replacement_count": replacement_count,
                    },
                )
                return task.model_copy(update={"agent_id": replacement.agent_id})

            def checkpoint_task_result(result) -> None:
                nonlocal run
                if result.status == "failed":
                    result = result.model_copy(
                        update={
                            "model_calls": task_model_call_counts.get(result.task_id, 0),
                            "tool_calls": task_tool_call_counts.get(result.task_id, 0),
                        }
                    )
                saved_results = {item.task_id: item for item in run.task_results}
                saved_results[result.task_id] = result
                task_current_retry_counts[result.task_id] = max(
                    0,
                    result.retry_count
                    - prior_failure_retry_counts.get(result.task_id, 0),
                )
                ordered_results = [
                    saved_results[task.task_id]
                    for task in plan.tasks
                    if task.task_id in saved_results
                ]
                run = run.model_copy(
                    update={
                        "task_results": ordered_results,
                        "model_calls": baseline_model_calls
                        + sum(task_current_model_calls.values()),
                        "tool_calls": baseline_tool_calls
                        + sum(task_current_tool_calls.values()),
                        "retry_count": baseline_retry_count
                        + sum(task_current_retry_counts.values()),
                    }
                )
                self.repository.save_run(run)
                record_event(
                    "task.checkpointed",
                    source="task_graph",
                    stage="execution",
                    task_id=result.task_id,
                    agent_id=result.agent_id,
                    status=(
                        result.status
                        if result.status in {"succeeded", "failed"}
                        else "update"
                    ),
                    message="Task result checkpointed.",
                    data={
                        "retry_count": result.retry_count,
                        "model_calls": result.model_calls,
                        "tool_calls": result.tool_calls,
                    },
                )

            amendment_revision = 0

            async def update_plan_after_amendment(_completed):
                nonlocal normalized, plan, team, runtimes, runtime_specs
                nonlocal rag_evidence, amendment_revision
                amendments: list[str] = []
                while True:
                    try:
                        amendments.append(requirement_updates.get_nowait())
                    except asyncio.QueueEmpty:
                        break
                if not amendments:
                    return None

                amendment_revision += 1
                combined_text = "\n".join(
                    f"- {amendment}" for amendment in amendments
                )
                updated_text = (
                    f"{normalized.text}\n\n"
                    "Additional user requirements added during execution:\n"
                    f"{combined_text}"
                )
                source_evidence = [item for item in normalized.evidence if item not in rag_evidence]
                amended_input = normalized.model_copy(
                    update={"text": updated_text, "evidence": source_evidence}
                )
                amended_context = str(amended_input.metadata.get("conversation_context", ""))[-4_000:]
                amended_query = "\n".join(
                    part for part in (amended_context, amended_input.text) if part
                )[-8_000:]
                chunks = KnowledgeRetriever(
                    self.repository, min(self.settings.knowledge_top_k, 8)
                ).search(amended_query, company_id=amended_input.company_id)
                rag_evidence = []
                for chunk in chunks:
                    chunk_id = str(chunk.get("chunk_id") or uuid4().hex)
                    chunk_text = str(chunk.get("text") or "")[:8_000]
                    if not chunk_text.strip():
                        continue
                    rag_evidence.append(
                        EvidenceItem(
                            evidence_id=f"ev_rag_{chunk_id}",
                            source_name=str(chunk.get("source_name") or "Company knowledge document")[:200],
                            mime_type="text/plain",
                            checksum_sha256=hashlib.sha256(chunk_text.encode("utf-8")).hexdigest(),
                            source_location=f"knowledge://{chunk_id}",
                            extracted_text=chunk_text,
                            metadata={
                                "source": "company_knowledge_base",
                                "chunk_id": chunk_id,
                                "company_id": amended_input.company_id,
                            },
                            reference=chunk_id,
                            trusted=False,
                        )
                    )
                amended_input = amended_input.model_copy(
                    update={"evidence": [*source_evidence, *rag_evidence]}
                )
                try:
                    revised_plan = await self.planner.plan_for_task(
                        amended_input,
                        self.gateway,
                        self.agent_registry,
                        event_callback=record_planner_event,
                    )
                    self.validator.validate(revised_plan)
                except Exception as exc:
                    record_event(
                        "requirements.update_failed",
                        source="orchestrator",
                        stage="execution",
                        status="failed",
                        message="The requested requirements could not be replanned; the existing task plan will continue.",
                        data={"revision": amendment_revision, "error_class": type(exc).__name__},
                    )
                    record_progress(
                        "execution",
                        f"Requirement update could not be replanned ({type(exc).__name__}); the current task plan will continue.",
                        "update",
                    )
                    return None

                normalized = amended_input
                revised_plan = revised_plan.model_copy(
                    update={"business_objective": updated_text}
                )
                plan = revised_plan
                previous_specs = runtime_specs
                runtime_specs = {agent.agent_id: agent for agent in plan.agents}
                runtimes = {
                    agent.agent_id: (
                        runtimes[agent.agent_id]
                        if agent.agent_id in runtimes
                        and previous_specs.get(agent.agent_id) == agent
                        else AgentRuntime(
                            agent,
                            self.gateway,
                            self.tools,
                            event_callback=record_tool_event,
                        )
                    )
                    for agent in plan.agents
                }
                team = self.builder.build(plan)
                self.repository.save_team(team)
                return plan

            def save_updated_plan(updated_plan, preserved_results) -> None:
                nonlocal run
                completed_task_ids.intersection_update(
                    result.task_id for result in preserved_results
                )
                run = run.model_copy(
                    update={
                        "team_id": team.team_id,
                        "input_fingerprint": self._input_fingerprint(normalized),
                        "task_results": preserved_results,
                    }
                )
                self.repository.save_run(run)
                record_event(
                    "requirements.updated",
                    source="orchestrator",
                    stage="execution",
                    status="update",
                    message="Updated requirements were replanned; unaffected completed tasks were preserved.",
                    data={
                        "revision": amendment_revision,
                        "preserved_task_count": len(preserved_results),
                        "task_count": len(updated_plan.tasks),
                    },
                )
                record_progress(
                    "execution",
                    f"Requirement update {amendment_revision} applied; {len(preserved_results)} unaffected completed task(s) were preserved.",
                    "update",
                )

            async def handle_run_control_boundary() -> None:
                nonlocal run
                if control.cancel_requested:
                    raise RunCancelled("Run cancellation requested by the user.")
                if not control.pause_requested:
                    return

                control.paused = True
                control.resume_gate.clear()
                run = run.model_copy(update={"status": RunStatus.paused})
                self.repository.save_run(run)
                record_event(
                    "run.paused",
                    source="orchestrator",
                    stage="execution",
                    status="paused",
                    message="Run paused after the current task wave was checkpointed.",
                )
                record_progress(
                    "execution",
                    "Run paused at a safe task boundary. Resume it to continue.",
                    "update",
                )
                await control.resume_gate.wait()
                if control.cancel_requested:
                    raise RunCancelled("Run cancellation requested by the user.")

                control.paused = False
                run = run.model_copy(update={"status": RunStatus.executing})
                self.repository.save_run(run)
                record_event(
                    "run.resumed",
                    source="api",
                    stage="execution",
                    status="update",
                    message="Run resumed at the next safe task boundary.",
                )
                record_progress(
                    "execution",
                    "Run resumed; specialist agents are continuing.",
                    "active",
                )

            async def run_graph_with_active_timeout() -> list[TaskResult]:
                graph_task = asyncio.create_task(
                    TaskGraph(plan, self.settings.max_parallel_tasks).run(
                        runner,
                        recovery=recover_failed_task,
                        update_plan=update_plan_after_amendment,
                        on_plan_updated=save_updated_plan,
                        on_handoff=record_agent_handoff,
                        max_replacements=self.settings.max_agent_replacements_per_run,
                        on_result=checkpoint_task_result,
                        on_wave_boundary=handle_run_control_boundary,
                        completed_results=completed_results,
                        prior_retry_counts=task_retry_baselines,
                    )
                )
                remaining = float(self.settings.run_timeout_seconds)
                loop = asyncio.get_running_loop()
                try:
                    while not graph_task.done():
                        if control.paused:
                            await control.resume_gate.wait()
                            await asyncio.sleep(0)
                            continue
                        if remaining <= 0:
                            raise TimeoutError("run execution timed out")
                        interval_start = loop.time()
                        await asyncio.wait(
                            {graph_task},
                            timeout=min(0.25, remaining),
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if not control.paused:
                            remaining -= loop.time() - interval_start
                    return await graph_task
                except BaseException:
                    if not graph_task.done():
                        graph_task.cancel()
                        await asyncio.gather(graph_task, return_exceptions=True)
                    raise

            try:
                results = await run_graph_with_active_timeout()
            except RunCancelled:
                run = run.model_copy(
                    update={
                        "status": RunStatus.cancelled,
                        "completed_at": datetime.now(timezone.utc),
                        "error": None,
                    }
                )
                self.repository.save_run(run)
                record_event(
                    "run.cancelled",
                    source="api",
                    stage="execution",
                    status="cancelled",
                    message="Run cancelled at a safe task boundary; completed task checkpoints were preserved.",
                )
                record_progress(
                    "execution",
                    "Run cancelled. Completed task checkpoints were preserved.",
                    "update",
                )
                return run, ""
            self._active_requirement_updates.pop(run.run_id, None)
            record_progress(
                current_stage,
                f"All {len(results)} specialist tasks finished.",
                "completed",
            )

            current_stage = "verification"
            run = run.model_copy(update={"status": RunStatus.verifying, "task_results": results})
            self.repository.save_run(run)
            record_progress(
                current_stage,
                "Cross-functional checks are comparing evidence, risks, and task findings.",
                "active",
            )
            verification = self._verify(normalized, results)
            record_progress(
                current_stage,
                f"Verification finished with a {round(verification.score * 100)}% evidence score and {len(verification.contradictions)} surfaced risk(s).",
                "completed",
            )

            current_stage = "synthesis"
            record_progress(
                current_stage,
                "Master Agent is preparing the decision and required follow-up actions.",
                "active",
            )
            decision = await self._decide(normalized, results, verification)
            record_progress(
                current_stage,
                f"Decision prepared: {decision.outcome.replace('_', ' ').title()}.",
                "completed",
            )
            snapshot = TeamSnapshot(
                snapshot_id=f"snap_{uuid4().hex}",
                team_id=team.team_id,
                run_id=run.run_id,
                original_objective=plan.business_objective,
                team_plan=plan,
                task_results=results,
                final_decision=decision,
                verification=verification,
                unresolved_questions=verification.missing_evidence,
                useful_team_memory=decision.conditions,
                evidence_refs=decision.evidence_refs,
                model_metadata=[agent.model_profile for agent in plan.agents],
                framework_version=__version__,
            )
            self.repository.save_snapshot(snapshot)
            token = self.token_manager.issue(snapshot.snapshot_id)
            self.repository.save_team(self.builder.teardown(team))
            run = run.model_copy(
                update={
                    "status": RunStatus.completed,
                    "snapshot_id": snapshot.snapshot_id,
                    "verification": verification,
                    "decision": decision,
                    "model_calls": baseline_model_calls
                    + sum(task_current_model_calls.values()),
                    "provider_response_calls": model_usage.provider_response_calls,
                    "reported_token_calls": model_usage.reported_token_calls,
                    "provider_prompt_tokens": model_usage.prompt_tokens,
                    "provider_completion_tokens": model_usage.completion_tokens,
                    "provider_total_tokens": model_usage.total_tokens,
                    "reported_cost_calls": model_usage.reported_cost_calls,
                    "provider_reported_cost_usd": model_usage.reported_cost_usd,
                    "estimated_cost_usd": model_usage.estimate_cost_usd(
                        estimated_input_rate, estimated_output_rate
                    ),
                    "estimated_input_rate_per_million_usd": estimated_input_rate,
                    "estimated_output_rate_per_million_usd": estimated_output_rate,
                    "tool_calls": baseline_tool_calls
                    + sum(task_current_tool_calls.values()),
                    "retry_count": baseline_retry_count
                    + sum(task_current_retry_counts.values()),
                    "replacement_count": baseline_replacement_count + replacement_count,
                }
            )
            self.repository.save_run(run)
            record_progress(
                current_stage,
                f"Case complete. Outcome: {decision.outcome.replace('_', ' ').title()}.",
                "completed",
            )
            return run, token
        except Exception as exc:
            run = run.model_copy(
                update={"status": RunStatus.failed, "error": self._safe_error(exc)}
            )
            record_progress(
                current_stage,
                f"{current_stage.replace('_', ' ').title()} failed: {run.error or 'The run could not finish.'}",
                "failed",
            )
            self.repository.save_run(run)
            raise
        finally:
            self._active_requirement_updates.pop(run.run_id, None)
            reset_model_usage(model_usage_context)

    async def resume(
        self,
        token: str,
        new_request: str = "",
        files: list[str] | None = None,
        run_id: str | None = None,
        company_id: str | None = None,
        conversation_context: str = "",
        web_research: dict[str, Any] | None = None,
    ) -> tuple[RunRecord, str]:
        record = self.token_manager.resolve(token)
        snapshot = self.repository.get_snapshot(record.snapshot_id)
        if snapshot is None:
            raise NotFoundError("snapshot for resume token was not found")
        text = new_request or snapshot.original_objective
        metadata: dict[str, Any] = {
            "resumed_from": snapshot.snapshot_id,
            "conversation_context": conversation_context[:16_000],
            "orchestration_mode": snapshot.team_plan.orchestration_mode,
        }
        if web_research is not None:
            metadata["web_research"] = web_research
        envelope = InputEnvelope(
            request_id=f"req_resume_{uuid4().hex}",
            text=text,
            files=[InputFile(path=path) for path in files or []],
            company_id=company_id,
            metadata=metadata,
        )
        return await self.run(envelope, plan_override=snapshot.team_plan, run_id=run_id)

    async def retry_failed_run(
        self,
        run_id: str,
        *,
        new_request: str = "",
        files: list[str] | None = None,
        company_id: str | None = None,
        conversation_context: str = "",
        web_research: dict[str, Any] | None = None,
    ) -> tuple[RunRecord, str]:
        """Retry an incomplete run from persisted successful task checkpoints."""
        checkpoint = self.repository.get_run(run_id)
        if checkpoint is None or checkpoint.status != RunStatus.failed:
            raise NotFoundError("failed run checkpoint was not found")
        if not checkpoint.input_fingerprint or not checkpoint.team_id:
            raise OrchestrationError(
                "this failed run has no retryable execution checkpoint"
            )
        team = self.repository.get_team(checkpoint.team_id)
        if team is None:
            raise NotFoundError("team plan for the failed run was not found")

        known_agents = {agent.agent_id for agent in team.plan.agents}
        failure_by_task = {
            result.task_id: result
            for result in checkpoint.task_results
            if result.status == "failed"
        }
        tasks = [
            task.model_copy(update={"agent_id": failure_by_task[task.task_id].agent_id})
            if task.task_id in failure_by_task
            and failure_by_task[task.task_id].agent_id in known_agents
            else task
            for task in team.plan.tasks
        ]
        plan = team.plan.model_copy(update={"tasks": tasks})
        completed = [
            result for result in checkpoint.task_results if result.status == "succeeded"
        ]
        metadata: dict[str, object] = {
            "conversation_context": conversation_context[:16_000]
        }
        if web_research is not None:
            metadata["web_research"] = web_research
        envelope = InputEnvelope(
            request_id=checkpoint.request_id,
            text=new_request.strip() or plan.business_objective,
            files=[InputFile(path=path) for path in files or []],
            company_id=checkpoint.company_id if company_id is None else company_id,
            case_id=checkpoint.case_id,
            metadata=metadata,
        )
        record_progress_message = (
            f"Retrying failed run with {len(completed)} successful task checkpoint(s) preserved."
        )
        checkpoint = checkpoint.model_copy(
            update={
                "progress": [
                    *checkpoint.progress,
                    RunProgressEvent(
                        sequence=len(checkpoint.progress) + 1,
                        stage="execution",
                        status="update",
                        message=record_progress_message,
                    ),
                ]
            }
        )
        self.repository.save_run(checkpoint)
        self.repository.append_run_event(
            RunEvent(
                event_id=f"evt_{uuid4().hex}",
                run_id=checkpoint.run_id,
                sequence=self.repository.last_run_event_sequence(checkpoint.run_id) + 1,
                event_type="stage.updated",
                source="orchestrator",
                stage="execution",
                status="update",
                message=record_progress_message,
                data={"preserved_task_count": len(completed)},
            )
        )
        return await self.run(
            envelope,
            plan_override=plan,
            run_id=checkpoint.run_id,
            completed_results=completed,
            checkpoint_run=checkpoint,
            expected_input_fingerprint=checkpoint.input_fingerprint,
        )

    def _verify(self, normalized: NormalizedInput, results) -> VerificationResult:
        """Score the run from evidence coverage rather than a fixed constant.

        The previous formula added points for *finding* contradictions, which
        inverted the meaning of the score. Coverage now drives the score and
        contradictions reduce it.
        """
        contradictions: list[str] = []
        for result in results:
            contradictions.extend(result.risks)
        contradictions = list(dict.fromkeys(contradictions))
        refs = {ref for result in results for ref in result.evidence_refs}
        missing: list[str] = []
        if not normalized.evidence:
            missing.append("source documents and controlled requirements")

        total = len(results)
        if total == 0:
            score = 0.0
            coverage = 0.0
        else:
            citing = sum(1 for result in results if result.evidence_refs)
            coverage = citing / total
            grounded = min(1.0, len(refs) / 4.0)
            score = 0.2 + (0.45 * coverage) + (0.25 * grounded)
            if normalized.evidence:
                score += 0.1
            score -= min(0.3, 0.05 * len(contradictions))
            score = max(0.0, min(1.0, score))

        unsupported = [
            f"{result.agent_id}: {finding}"
            for result in results
            for finding in result.findings
            if not result.evidence_refs
        ][:10]

        return VerificationResult(
            passed=bool(results) and score >= 0.5,
            score=score,
            contradictions=contradictions,
            missing_evidence=missing,
            unsupported_claims=unsupported,
            required_gates=[
                "engineering requirement reconciliation",
                "validation approval",
                "change-control sign-off",
            ],
            notes=[
                "All claims are expected to be traced to evidence IDs or marked as assumptions."
            ],
        )

    async def _decide(
        self, normalized: NormalizedInput, results, verification: VerificationResult
    ) -> Decision:
        """Synthesize the final decision from the run, preferring the model.

        The model proposes the outcome, rationale, conditions, and required
        tests. Its proposal is then *validated*: an unknown outcome, an
        over-confident score, or invented evidence references are discarded in
        favour of the deterministic baseline. If the provider is unavailable
        the deterministic baseline is used directly, so a run never fails
        because of a model outage.
        """
        risks = list(dict.fromkeys(risk for result in results for risk in result.risks))
        refs = sorted({ref for result in results for ref in result.evidence_refs})
        baseline = self._baseline_decision(normalized, results, verification, risks, refs)

        try:
            draft = await self.gateway.generate_structured(
                self._decision_prompt(normalized, results, verification),
                profile=self.router.route("reviewer"),
                output_type=DecisionDraft,
                system=(
                    "You are the final decision authority for a multi-agent business review. "
                    "Base every statement only on the specialist outputs provided. Never invent "
                    "evidence, approvals, or test results. Choose exactly one outcome from: "
                    + ", ".join(DECISION_OUTCOMES)
                    + ". Prefer conditional_approval or requires_review when any risk or missing "
                    "evidence remains."
                ),
            )
        except Exception:
            return baseline

        if draft.outcome.strip().lower() not in DECISION_OUTCOMES:
            return baseline
        if not draft.rationale.strip():
            return baseline

        conditions = [item for item in draft.conditions if item.strip()][:12]
        required_tests = [item for item in draft.required_tests if item.strip()][:12]
        if not conditions:
            conditions = baseline.conditions
        if not required_tests:
            required_tests = baseline.required_tests

        # Risks and evidence refs stay anchored to what the agents actually reported.
        critical_risks = list(dict.fromkeys([*risks, *draft.critical_risks]))
        confidence = max(0.0, min(0.95, draft.confidence))
        if verification.contradictions:
            confidence = min(confidence, 0.8)
        if not normalized.evidence:
            confidence = min(confidence, 0.5)

        return Decision(
            outcome=draft.outcome.strip().lower(),
            confidence=confidence,
            rationale=draft.rationale.strip(),
            conditions=conditions,
            critical_risks=critical_risks,
            required_tests=required_tests,
            evidence_refs=refs,
        )

    def _decision_prompt(
        self, normalized: NormalizedInput, results, verification: VerificationResult
    ) -> str:
        """Render the run into a bounded prompt for decision synthesis."""
        context_limit = 12_000
        summary = json.dumps(
            [
                {
                    "agent": result.agent_id,
                    "status": result.status,
                    "findings": result.findings,
                    "risks": result.risks,
                    "recommendations": result.recommendations,
                    "evidence_refs": result.evidence_refs,
                }
                for result in results
            ],
            ensure_ascii=False,
        )[:context_limit]
        conversation_context = str(
            normalized.metadata.get("conversation_context", "")
        )[:8_000]
        return (
            f"Business request:\n{normalized.text[:context_limit]}\n\n"
            + (
                "Recent conversation context for continuity (the business request is authoritative):\n"
                f"{conversation_context}\n\n"
                if conversation_context
                else ""
            )
            + f"Specialist outputs:\n{summary}\n\n"
            + f"Verification score: {verification.score:.2f} "
            + f"(passed={verification.passed})\n"
            + f"Contradictions: {verification.contradictions}\n"
            + f"Missing evidence: {verification.missing_evidence}\n\n"
            + "Produce the final decision: outcome, confidence, rationale, the conditions that "
            + "must be met, and the tests that are still required."
        )

    def _baseline_decision(
        self,
        normalized: NormalizedInput,
        results,
        verification: VerificationResult,
        risks: list[str],
        refs: list[str],
    ) -> Decision:
        """Deterministic decision used when the model is unavailable or unusable."""
        if not normalized.evidence:
            return Decision(
                outcome="insufficient_evidence",
                confidence=0.35,
                rationale=(
                    "No source evidence was supplied, so a business approval cannot be "
                    "responsibly issued."
                ),
                conditions=["supply controlled source evidence"],
                critical_risks=risks,
                required_tests=[],
                evidence_refs=refs,
            )
        if risks:
            return Decision(
                outcome="conditional_approval",
                confidence=0.82 if verification.passed else 0.68,
                rationale=(
                    "The review surfaced unresolved risks, so the case is not ready for "
                    "unrestricted release and can proceed only through controlled gates."
                ),
                conditions=[
                    "Reconcile every contradiction between specialist outputs and source evidence.",
                    "Complete role-specific qualification and validation testing.",
                    "Obtain the required functional approvals before release.",
                ],
                critical_risks=risks,
                required_tests=[
                    "requirements-based verification against controlled documents",
                    "electrical/functional regression testing",
                    "pilot build with process capability evidence",
                ],
                evidence_refs=refs,
            )
        return Decision(
            outcome="requires_review",
            confidence=0.55,
            rationale=(
                "The available evidence supports further review but does not establish "
                "release readiness."
            ),
            conditions=["complete cross-functional review"],
            critical_risks=risks,
            required_tests=["requirements-based validation"],
            evidence_refs=refs,
        )

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        if isinstance(exc, (ConfigurationError, NotFoundError, OrchestrationError)):
            return str(exc)
        return f"{type(exc).__name__}: orchestration failed; inspect server logs with run ID"

    @staticmethod
    def _input_fingerprint(normalized: NormalizedInput) -> str:
        """Hash the exact request/evidence context required for safe checkpoint reuse."""
        evidence = sorted(
            (
                item.evidence_id,
                item.source_name,
                item.mime_type,
                item.checksum_sha256,
                hashlib.sha256(item.extracted_text.encode("utf-8")).hexdigest(),
            )
            for item in normalized.evidence
        )
        payload = {
            "text": normalized.text,
            "company_id": normalized.company_id,
            "case_id": normalized.case_id,
            "conversation_context": str(
                normalized.metadata.get("conversation_context", "")
            )[-16_000:],
            "evidence": evidence,
        }
        canonical = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get_run(self, run_id: str) -> RunRecord | None:
        return self.repository.get_run(run_id)

    def get_team(self, team_id: str):
        return self.repository.get_team(team_id)

    def get_snapshot(self, snapshot_id: str):
        return self.repository.get_snapshot(snapshot_id)

    def list_runs(self, limit: int = 20) -> list[RunRecord]:
        return self.repository.list_runs(limit)
