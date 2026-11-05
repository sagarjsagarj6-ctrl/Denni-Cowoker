"""Stable, application-embeddable entry point for Dynamic Agents."""

from __future__ import annotations

from typing import Any, Literal

from dynamic_agents.config.settings import Settings
from dynamic_agents.core.events import RunEvent
from dynamic_agents.core.orchestrator import OrchestrationService
from dynamic_agents.input.envelope import make_envelope
from dynamic_agents.models.domain import RunRecord, Team, TeamSnapshot
from dynamic_agents.models.gateway import ModelGateway
from dynamic_agents.persistence.repositories import Repository
from dynamic_agents.tools.base import Tool


class DynamicAgents:
    """Run dynamic-agent workflows without depending on the web API.

    Applications may inject a model gateway, persistence repository, or
    additional permission-scoped tools. The returned run and resume token can
    be persisted or presented by the host application as appropriate.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        repository: Repository | None = None,
        gateway: ModelGateway | None = None,
        tools: list[Tool] | None = None,
    ) -> None:
        self._service = OrchestrationService(
            settings,
            repository=repository,
            gateway=gateway,
            tools=tools,
        )

    async def run(
        self,
        text: str,
        *,
        files: list[str] | None = None,
        company_id: str | None = None,
        case_id: str | None = None,
        orchestration_mode: Literal["supervisor", "single_agent"] = "supervisor",
        metadata: dict[str, Any] | None = None,
        web_research: dict[str, Any] | None = None,
    ) -> tuple[RunRecord, str]:
        """Execute a request and return its persisted run and resume token."""
        request_metadata = dict(metadata or {})
        request_metadata["orchestration_mode"] = orchestration_mode
        if web_research is not None:
            request_metadata["web_research"] = web_research
        envelope = make_envelope(
            text,
            files,
            company_id=company_id,
            case_id=case_id,
            **request_metadata,
        )
        return await self._service.run(envelope)

    async def resume(
        self,
        token: str,
        *,
        new_request: str = "",
        files: list[str] | None = None,
        company_id: str | None = None,
        conversation_context: str = "",
        web_research: dict[str, Any] | None = None,
    ) -> tuple[RunRecord, str]:
        """Continue a completed workflow using its one-time resume token."""
        return await self._service.resume(
            token=token,
            new_request=new_request,
            files=files,
            company_id=company_id,
            conversation_context=conversation_context,
            web_research=web_research,
        )

    def get_run(self, run_id: str) -> RunRecord | None:
        """Return a previously persisted run, if present."""
        return self._service.get_run(run_id)

    def list_runs(self, limit: int = 20) -> list[RunRecord]:
        """Return recent persisted runs."""
        return self._service.list_runs(limit)

    def get_team(self, team_id: str) -> Team | None:
        """Return the persisted plan and runtime metadata for a team."""
        return self._service.get_team(team_id)

    def get_snapshot(self, snapshot_id: str) -> TeamSnapshot | None:
        """Return the final snapshot produced by a completed workflow."""
        return self._service.get_snapshot(snapshot_id)

    def list_run_events(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> tuple[list[RunEvent], bool]:
        """Read persisted workflow events after an exclusive sequence cursor."""
        return self._service.repository.list_run_events(
            run_id,
            after_sequence=after_sequence,
            limit=limit,
        )

    def update_run_requirements(self, run_id: str, text: str) -> None:
        """Queue a user amendment for an active workflow's next task boundary."""
        self._service.queue_requirement_update(run_id, text)

    def pause_run(self, run_id: str) -> str:
        """Request a cooperative pause at the next completed task-wave boundary."""
        return self._service.request_run_pause(run_id)

    def continue_run(self, run_id: str) -> str:
        """Resume a workflow paused in this framework process."""
        return self._service.request_run_resume(run_id)

    def cancel_run(self, run_id: str) -> str:
        """Request cooperative cancellation after the current task wave."""
        return self._service.request_run_cancel(run_id)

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
        """Retry a failed workflow when its original input fingerprint matches."""
        return await self._service.retry_failed_run(
            run_id,
            new_request=new_request,
            files=files,
            company_id=company_id,
            conversation_context=conversation_context,
            web_research=web_research,
        )

    async def aclose(self) -> None:
        """Close provider resources owned by this framework instance."""
        await self._service.aclose()

    async def __aenter__(self) -> DynamicAgents:
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        await self.aclose()
