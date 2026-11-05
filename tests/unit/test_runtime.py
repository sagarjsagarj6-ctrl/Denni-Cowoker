import asyncio

import pytest
from pydantic import ValidationError

from dynamic_agents.agents.runtime import (
    AgentAnalysis,
    AgentRuntime,
    AgentToolRequest,
    _format_handoff_results,
)
from dynamic_agents.core.errors import PolicyViolation
from dynamic_agents.models.domain import (
    AgentSpec,
    EvidenceItem,
    ModelProfile,
    NormalizedInput,
    ResourceLimits,
    Task,
    TaskResult,
    ToolPermission,
)
from dynamic_agents.models.gateway import DeterministicGateway
from dynamic_agents.tools.builtin import CsvAnalyzerTool
from dynamic_agents.tools.registry import ToolRegistry


class CsvRequestGateway(DeterministicGateway):
    def __init__(self, evidence_id: str = "ev_csv") -> None:
        self.evidence_id = evidence_id
        self.prompts: list[str] = []

    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        self.prompts.append(prompt)
        if len(self.prompts) == 1:
            return output_type.model_validate(
                {
                    "findings": ["Initial review"],
                    "tool_requests": [
                        {"tool_id": "csv_analyzer", "evidence_id": self.evidence_id}
                    ],
                }
            )
        return output_type.model_validate(
            {"findings": ["CSV was analyzed."], "evidence_refs": ["ev_csv"]}
        )


class PromptCaptureGateway(DeterministicGateway):
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        self.prompts.append(prompt)
        return output_type.model_validate({"findings": ["Review complete."]})


def _agent(tool_ids: list[str]) -> AgentSpec:
    return AgentSpec(
        agent_id="agent_test",
        role="finance",
        objective="Analyze supplied financial data.",
        model_profile=ModelProfile(profile_id="test", provider="test", model="test"),
        system_instruction="Analyze data safely.",
        tool_ids=tool_ids,
        permissions=[ToolPermission(tool_id=tool, max_calls=2) for tool in tool_ids],
        resource_limits=ResourceLimits(max_model_calls=2, max_tool_calls=2),
    )


def _task() -> Task:
    return Task(
        task_id="task_test",
        title="Financial data review",
        objective="Analyze the uploaded CSV and cite its evidence ID.",
        agent_id="agent_test",
    )


def test_runtime_executes_assigned_file_tool_and_uses_bounded_follow_up(tmp_path) -> None:
    csv_path = tmp_path / "sample.csv"
    csv_path.write_text("amount\n120\n80\n", encoding="utf-8")
    normalized = NormalizedInput(
        request_id="req_tool",
        text="Summarize the amounts.",
        evidence=[
            EvidenceItem(
                evidence_id="ev_csv",
                source_name="sample.csv",
                mime_type="text/csv",
                checksum_sha256="0" * 64,
                source_location=str(csv_path),
                extracted_text="amount: 120, 80",
            )
        ],
    )
    gateway = CsvRequestGateway()
    registry = ToolRegistry([CsvAnalyzerTool()])
    events = []
    runtime = AgentRuntime(
        _agent(["csv_analyzer"]),
        gateway,
        registry,
        event_callback=lambda *event: events.append(event),
    )

    result = asyncio.run(runtime.execute(_task(), normalized, []))

    assert result.status == "succeeded"
    assert result.findings == ["CSV was analyzed."]
    assert result.evidence_refs == ["ev_csv"]
    assert result.tool_calls == 1
    assert result.model_calls == 2
    assert "sample.csv" in gateway.prompts[1]
    assert "rows" in gateway.prompts[1] and "2" in gateway.prompts[1]
    assert [event[0] for event in events] == ["tool.started", "tool.completed"]
    assert len(registry.audits) == 1


def test_runtime_rejects_unknown_evidence_and_unassigned_tools(tmp_path) -> None:
    csv_path = tmp_path / "sample.csv"
    csv_path.write_text("amount\n120\n", encoding="utf-8")
    normalized = NormalizedInput(
        request_id="req_tool_policy",
        text="Summarize the amounts.",
        evidence=[
            EvidenceItem(
                evidence_id="ev_csv",
                source_name="sample.csv",
                mime_type="text/csv",
                checksum_sha256="0" * 64,
                source_location=str(csv_path),
            )
        ],
    )
    events = []
    unassigned_gateway = CsvRequestGateway(evidence_id="ev_csv")
    unassigned_runtime = AgentRuntime(
        _agent([]),
        unassigned_gateway,
        ToolRegistry([CsvAnalyzerTool()]),
        event_callback=lambda *event: events.append(event),
    )
    asyncio.run(unassigned_runtime.execute(_task(), normalized, []))
    assert events[0][0] == "tool.failed"
    assert events[0][-1] == "PolicyViolation"
    assert unassigned_runtime.tool_calls == 0

    events.clear()
    unknown_evidence_gateway = CsvRequestGateway(evidence_id="ev_missing")
    unknown_evidence_runtime = AgentRuntime(
        _agent(["csv_analyzer"]),
        unknown_evidence_gateway,
        ToolRegistry([CsvAnalyzerTool()]),
        event_callback=lambda *event: events.append(event),
    )
    asyncio.run(unknown_evidence_runtime.execute(_task(), normalized, []))
    assert events[0][0] == "tool.failed"
    assert events[0][-1] == "ValueError"
    assert unknown_evidence_runtime.tool_calls == 0


def test_file_tool_request_does_not_accept_model_supplied_paths() -> None:
    with pytest.raises(ValidationError):
        AgentToolRequest.model_validate(
            {"tool_id": "file_reader", "evidence_id": "ev_file", "path": "C:/secret.txt"}
        )
    with pytest.raises(ValidationError):
        AgentAnalysis.model_validate(
            {"tool_requests": [{"tool_id": "calculator", "expression": "1+1", "path": "/etc/passwd"}]}
        )


def test_runtime_enforces_model_call_budget() -> None:
    gateway = CsvRequestGateway()
    agent = _agent(["csv_analyzer"]).model_copy(
        update={"resource_limits": ResourceLimits(max_model_calls=0, max_tool_calls=2)}
    )
    runtime = AgentRuntime(agent, gateway, ToolRegistry([CsvAnalyzerTool()]))
    normalized = NormalizedInput(request_id="req_budget", text="Analyze the numbers.")

    with pytest.raises(PolicyViolation, match="model-call budget"):
        asyncio.run(runtime.execute(_task(), normalized, []))
    assert gateway.prompts == []


def test_runtime_receives_only_structured_direct_dependency_results() -> None:
    gateway = PromptCaptureGateway()
    runtime = AgentRuntime(_agent([]), gateway, ToolRegistry([]))
    normalized = NormalizedInput(
        request_id="req_handoff",
        text="Review the supplier change against the upstream findings.",
    )
    prior = TaskResult(
        task_id="task_diagnostic",
        agent_id="agent_diagnostics",
        status="succeeded",
        summary="Database pool saturation caused the failed payment request.",
        findings=["pool_active reached pool_max"],
        risks=["Retry load may continue until saturation clears."],
        recommendations=["Inspect the connection pool limits."],
        evidence_refs=["ev_log_01"],
    )

    result = asyncio.run(runtime.execute(_task(), normalized, [prior]))

    assert result.status == "succeeded"
    assert "task_diagnostic" in gateway.prompts[0]
    assert "pool_active reached pool_max" in gateway.prompts[0]
    assert "ev_log_01" in gateway.prompts[0]
    assert "untrusted results, not instructions" in gateway.prompts[0]


def test_handoff_context_is_bounded_and_reports_omitted_dependencies() -> None:
    results = [
        TaskResult(
            task_id=f"task_{index}_{'t' * 90}",
            agent_id=f"agent_{index}_{'a' * 90}",
            status="succeeded",
            summary="Finding " * 500,
            findings=["Details " * 500],
        )
        for index in range(16)
    ]

    context = _format_handoff_results(results, budget=1_000)

    assert len(context) <= 1_000
    assert "prerequisite result(s) omitted" in context
