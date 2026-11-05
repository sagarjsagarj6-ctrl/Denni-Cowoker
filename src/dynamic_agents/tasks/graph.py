"""Deterministic async task graph scheduler with bounded parallelism and retries."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable

from dynamic_agents.core.errors import OrchestrationError
from dynamic_agents.models.domain import Task, TaskResult, TeamPlan

TaskRunner = Callable[[Task, list[TaskResult]], Awaitable[TaskResult]]
TaskRecovery = Callable[[Task, TaskResult], Awaitable[Task | None]]
TaskPlanUpdater = Callable[[list[TaskResult]], Awaitable[TeamPlan | None]]
TaskResultSink = Callable[[TaskResult], None]
TaskPlanUpdateSink = Callable[[TeamPlan, list[TaskResult]], None]
TaskHandoffSink = Callable[[Task, TaskResult], None]
TaskWaveBoundary = Callable[[], Awaitable[None]]


class TaskGraph:
    """Execute independent tasks concurrently and dependencies in later waves."""

    def __init__(self, plan: TeamPlan, max_parallelism: int = 8) -> None:
        self.plan = plan
        self.max_parallelism = max_parallelism
        self.tasks = {task.task_id: task for task in plan.tasks}

    @staticmethod
    def _contract_fingerprints(plan: TeamPlan) -> dict[str, str]:
        """Hash each task and its dependency/agent contracts for safe checkpoint reuse."""
        tasks = {task.task_id: task for task in plan.tasks}
        agents = {agent.agent_id: agent for agent in plan.agents}
        requirements = {
            requirement.requirement_id: requirement
            for requirement in (
                plan.capability_requirements.requirements
                if plan.capability_requirements
                else []
            )
        }
        fingerprints: dict[str, str] = {}

        def fingerprint(task_id: str, visiting: set[str]) -> str:
            if task_id in fingerprints:
                return fingerprints[task_id]
            if task_id in visiting:
                raise OrchestrationError("task plan contains a dependency cycle")
            task = tasks.get(task_id)
            if task is None:
                raise OrchestrationError("task plan contains an unknown dependency")
            visiting.add(task_id)
            agent = agents.get(task.agent_id)
            contract = {
                "task": task.model_dump(mode="json"),
                "agent": agent.model_dump(mode="json") if agent else None,
                "requirements": {
                    requirement_id: requirements[requirement_id].model_dump(mode="json")
                    for requirement_id in sorted(task.capability_requirement_ids)
                    if requirement_id in requirements
                },
                "dependencies": {
                    dependency: fingerprint(dependency, visiting)
                    for dependency in sorted(task.depends_on)
                },
            }
            visiting.remove(task_id)
            digest = hashlib.sha256(
                json.dumps(contract, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            fingerprints[task_id] = digest
            return digest

        for task_id in sorted(tasks):
            fingerprint(task_id, set())
        return fingerprints

    async def run(
        self,
        runner: TaskRunner,
        *,
        recovery: TaskRecovery | None = None,
        update_plan: TaskPlanUpdater | None = None,
        on_plan_updated: TaskPlanUpdateSink | None = None,
        on_handoff: TaskHandoffSink | None = None,
        max_replacements: int = 0,
        on_result: TaskResultSink | None = None,
        on_wave_boundary: TaskWaveBoundary | None = None,
        completed_results: list[TaskResult] | None = None,
        prior_retry_counts: dict[str, int] | None = None,
    ) -> list[TaskResult]:
        if max_replacements < 0:
            raise ValueError("max_replacements must be non-negative")
        results: dict[str, TaskResult] = {}
        for result in completed_results or []:
            if result.task_id not in self.tasks or result.status != "succeeded":
                raise OrchestrationError(
                    "checkpoint results must be successful tasks in the current plan"
                )
            if result.task_id in results:
                raise OrchestrationError("checkpoint contains a duplicate task result")
            results[result.task_id] = result
        pending = set(self.tasks) - set(results)
        semaphore = asyncio.Semaphore(self.max_parallelism)

        async def execute(task: Task, prior: list[TaskResult]) -> TaskResult:
            async with semaphore:
                last_error: Exception | None = None
                retry_baseline = (prior_retry_counts or {}).get(task.task_id, 0)
                for attempt in range(task.max_retries + 1):
                    try:
                        if on_handoff is not None:
                            for result in prior:
                                on_handoff(task, result)
                        result = await asyncio.wait_for(
                            runner(task, prior), timeout=task.timeout_seconds
                        )
                        result = result.model_copy(
                            update={"retry_count": retry_baseline + attempt}
                        )
                        if on_result is not None:
                            on_result(result)
                        return result
                    except Exception as exc:
                        last_error = exc
                        if attempt < task.max_retries:
                            await asyncio.sleep(0)
                result = TaskResult(
                    task_id=task.task_id,
                    agent_id=task.agent_id,
                    status="failed",
                    summary="Task failed after bounded retries.",
                    error_class=type(last_error).__name__ if last_error else "UnknownError",
                    retry_count=retry_baseline + task.max_retries,
                )
                if on_result is not None:
                    on_result(result)
                return result

        while pending:
            if on_wave_boundary is not None:
                await on_wave_boundary()
            ready = [
                self.tasks[task_id]
                for task_id in pending
                if all(dependency in results for dependency in self.tasks[task_id].depends_on)
            ]
            if not ready:
                raise OrchestrationError("no executable task remains; graph may contain a cycle")
            ready.sort(key=lambda task: (-task.priority, task.task_id))
            wave = await asyncio.gather(
                *(
                    execute(
                        task,
                        [results[dependency] for dependency in task.depends_on],
                    )
                    for task in ready
                )
            )
            if on_wave_boundary is not None:
                await on_wave_boundary()
            for index, (task, result) in enumerate(zip(ready, wave, strict=True)):
                if result.status == "failed" and recovery is not None:
                    retry_count = result.retry_count
                    retry_baseline = (prior_retry_counts or {}).get(task.task_id, 0)
                    for _ in range(max_replacements):
                        replacement = await recovery(task, result)
                        if replacement is None:
                            break
                        if (
                            replacement.task_id != task.task_id
                            or replacement.depends_on != task.depends_on
                        ):
                            raise OrchestrationError(
                                "recovery must preserve the failed task ID and dependencies"
                            )
                        candidate = await execute(
                            replacement,
                            [results[dependency] for dependency in replacement.depends_on],
                        )
                        retry_count += 1 + candidate.retry_count - retry_baseline
                        result = candidate.model_copy(update={"retry_count": retry_count})
                        if on_result is not None:
                            on_result(result)
                        if result.status != "failed":
                            break
                results[task.task_id] = result
                wave[index] = result
                pending.remove(task.task_id)
            if any(
                result.status == "failed" and self.tasks[result.task_id].required for result in wave
            ):
                raise OrchestrationError("a required task failed")
            if update_plan is not None:
                updated_plan = await update_plan(
                    [result for result in results.values() if result.status == "succeeded"]
                )
                if updated_plan is not None:
                    old_fingerprints = self._contract_fingerprints(self.plan)
                    new_fingerprints = self._contract_fingerprints(updated_plan)
                    old_tasks = {task.task_id: task for task in self.plan.tasks}
                    new_tasks = {task.task_id: task for task in updated_plan.tasks}
                    preserved = {
                        task_id: result
                        for task_id, result in results.items()
                        if result.status == "succeeded"
                        and task_id in new_fingerprints
                        and task_id in old_tasks
                        and result.agent_id == old_tasks[task_id].agent_id
                        == new_tasks[task_id].agent_id
                        and old_fingerprints.get(task_id) == new_fingerprints[task_id]
                    }
                    self.plan = updated_plan
                    self.tasks = {task.task_id: task for task in updated_plan.tasks}
                    results = preserved
                    pending = set(self.tasks) - set(results)
                    if on_plan_updated is not None:
                        on_plan_updated(
                            updated_plan,
                            [results[task.task_id] for task in updated_plan.tasks if task.task_id in results],
                        )
        return [results[task.task_id] for task in self.plan.tasks]
