import asyncio

from dynamic_agents.models.domain import (
    AgentSpec,
    ModelProfile,
    Task,
    TeamPlan,
    VerificationPlan,
)
from dynamic_agents.tasks.graph import TaskGraph


def test_graph_runs_dependency_waves() -> None:
    profile = ModelProfile(profile_id="p", provider="test", model="m")
    agent = AgentSpec(
        agent_id="a",
        role="engineering",
        objective="x",
        model_profile=profile,
        system_instruction="x",
    )
    plan = TeamPlan(
        request_id="r",
        business_objective="x",
        agents=[agent],
        tasks=[
            Task(task_id="one", title="one", objective="one", agent_id="a"),
            Task(task_id="two", title="two", objective="two", agent_id="a"),
            Task(
                task_id="three",
                title="three",
                objective="three",
                agent_id="a",
                depends_on=["one", "two"],
            ),
        ],
        verification_plan=VerificationPlan(reviewer_agent_id="a"),
    )

    async def runner(task, prior):
        from dynamic_agents.models.domain import TaskResult

        return TaskResult(
            task_id=task.task_id,
            agent_id=task.agent_id,
            status="succeeded",
            summary=str(len(prior)),
        )

    handoffs: list[tuple[str, str, str]] = []
    results = asyncio.run(
        TaskGraph(plan, 2).run(
            runner,
            on_handoff=lambda task, result: handoffs.append(
                (result.task_id, result.agent_id, task.task_id)
            ),
        )
    )
    assert [result.task_id for result in results] == ["one", "two", "three"]
    assert results[-1].summary == "2"
    assert {(source_task, destination_task) for source_task, _, destination_task in handoffs} == {
        ("one", "three"),
        ("two", "three"),
    }


def test_graph_pause_waits_at_wave_boundary_then_resumes() -> None:
    profile = ModelProfile(profile_id="p", provider="test", model="m")
    agent = AgentSpec(
        agent_id="a",
        role="engineering",
        objective="x",
        model_profile=profile,
        system_instruction="x",
    )
    plan = TeamPlan(
        request_id="pause",
        business_objective="x",
        agents=[agent],
        tasks=[Task(task_id="one", title="one", objective="one", agent_id="a")],
        verification_plan=VerificationPlan(reviewer_agent_id="a"),
    )

    async def scenario():
        from dynamic_agents.models.domain import TaskResult

        pause_reached = asyncio.Event()
        resume = asyncio.Event()
        boundary_count = 0

        async def runner(task, prior):
            return TaskResult(
                task_id=task.task_id,
                agent_id=task.agent_id,
                status="succeeded",
                summary="checkpointed",
            )

        async def boundary():
            nonlocal boundary_count
            boundary_count += 1
            if boundary_count == 2:
                pause_reached.set()
                await resume.wait()

        task = asyncio.create_task(
            TaskGraph(plan).run(runner, on_wave_boundary=boundary)
        )
        await pause_reached.wait()
        assert not task.done()
        resume.set()
        results = await task
        assert results[0].summary == "checkpointed"

    asyncio.run(scenario())


def test_graph_cancel_preserves_finished_task_checkpoint() -> None:
    import pytest

    from dynamic_agents.core.errors import RunCancelled
    from dynamic_agents.models.domain import TaskResult

    profile = ModelProfile(profile_id="p", provider="test", model="m")
    agent = AgentSpec(
        agent_id="a",
        role="engineering",
        objective="x",
        model_profile=profile,
        system_instruction="x",
    )
    plan = TeamPlan(
        request_id="cancel",
        business_objective="x",
        agents=[agent],
        tasks=[Task(task_id="one", title="one", objective="one", agent_id="a")],
        verification_plan=VerificationPlan(reviewer_agent_id="a"),
    )
    checkpoints: list[TaskResult] = []
    boundary_count = 0

    async def runner(task, prior):
        return TaskResult(
            task_id=task.task_id,
            agent_id=task.agent_id,
            status="succeeded",
            summary="checkpointed",
        )

    async def boundary():
        nonlocal boundary_count
        boundary_count += 1
        if boundary_count == 2:
            raise RunCancelled("cancel requested")

    with pytest.raises(RunCancelled):
        asyncio.run(
            TaskGraph(plan).run(
                runner,
                on_result=checkpoints.append,
                on_wave_boundary=boundary,
            )
        )
    assert [result.task_id for result in checkpoints] == ["one"]


def test_graph_replans_at_wave_boundary_and_preserves_only_unchanged_work() -> None:
    from dynamic_agents.models.domain import TaskResult

    profile = ModelProfile(profile_id="p", provider="test", model="m")
    agent = AgentSpec(
        agent_id="a",
        role="engineering",
        objective="x",
        model_profile=profile,
        system_instruction="x",
    )
    plan = TeamPlan(
        request_id="r",
        business_objective="initial",
        agents=[agent],
        tasks=[
            Task(task_id="one", title="One", objective="stable", agent_id="a"),
            Task(task_id="two", title="Two", objective="old scope", agent_id="a"),
        ],
        verification_plan=VerificationPlan(reviewer_agent_id="a"),
    )
    revised = plan.model_copy(
        update={
            "business_objective": "amended",
            "tasks": [
                plan.tasks[0],
                plan.tasks[1].model_copy(update={"objective": "new scope"}),
                Task(
                    task_id="three",
                    title="Three",
                    objective="additional scope",
                    agent_id="a",
                    depends_on=["one"],
                ),
            ],
        }
    )
    executions: list[str] = []
    applied: list[tuple[str, ...]] = []
    updates = 0

    async def runner(task, prior):
        executions.append(task.task_id)
        return TaskResult(
            task_id=task.task_id,
            agent_id=task.agent_id,
            status="succeeded",
            summary=task.objective,
        )

    async def update_plan(_completed):
        nonlocal updates
        updates += 1
        return revised if updates == 1 else None

    results = asyncio.run(
        TaskGraph(plan, 1).run(
            runner,
            update_plan=update_plan,
            on_plan_updated=lambda _plan, preserved: applied.append(
                tuple(result.task_id for result in preserved)
            ),
        )
    )

    assert executions.count("one") == 1
    assert executions.count("two") == 2
    assert executions.count("three") == 1
    assert applied == [("one",)]
    assert [result.task_id for result in results] == ["one", "two", "three"]
    assert results[1].summary == "new scope"


def test_graph_recovers_failed_task_and_checkpoints_completed_results() -> None:
    from dynamic_agents.models.domain import TaskResult

    profile = ModelProfile(profile_id="p", provider="test", model="m")
    agent = AgentSpec(
        agent_id="original",
        role="engineering",
        objective="x",
        model_profile=profile,
        system_instruction="x",
    )
    plan = TeamPlan(
        request_id="recovery",
        business_objective="x",
        agents=[agent],
        tasks=[
            Task(task_id="complete", title="Complete", objective="one", agent_id="original"),
            Task(
                task_id="recover",
                title="Recover",
                objective="two",
                agent_id="original",
                depends_on=["complete"],
                max_retries=0,
            ),
        ],
        verification_plan=VerificationPlan(reviewer_agent_id="original"),
    )
    checkpoints: dict[str, TaskResult] = {}

    async def runner(task, prior):
        if task.task_id == "recover" and task.agent_id == "original":
            raise RuntimeError("simulated agent failure")
        if task.task_id == "recover":
            assert [result.task_id for result in prior] == ["complete"]
        return TaskResult(
            task_id=task.task_id,
            agent_id=task.agent_id,
            status="succeeded",
            summary="completed",
        )

    async def recovery(task, failure):
        assert failure.status == "failed"
        return task.model_copy(update={"agent_id": "replacement"})

    results = asyncio.run(
        TaskGraph(plan, 1).run(
            runner,
            recovery=recovery,
            max_replacements=1,
            on_result=lambda result: checkpoints.__setitem__(result.task_id, result),
        )
    )

    assert [result.status for result in results] == ["succeeded", "succeeded"]
    assert results[0].task_id in checkpoints
    assert results[1].agent_id == "replacement"
    assert results[1].retry_count == 1


def test_graph_stops_after_bounded_replacement_failure() -> None:
    import pytest

    from dynamic_agents.core.errors import OrchestrationError

    profile = ModelProfile(profile_id="p", provider="test", model="m")
    agent = AgentSpec(
        agent_id="original",
        role="engineering",
        objective="x",
        model_profile=profile,
        system_instruction="x",
    )
    plan = TeamPlan(
        request_id="recovery_limit",
        business_objective="x",
        agents=[agent],
        tasks=[
            Task(
                task_id="fail",
                title="Fail",
                objective="fail",
                agent_id="original",
                max_retries=0,
            )
        ],
        verification_plan=VerificationPlan(reviewer_agent_id="original"),
    )

    async def runner(task, prior):
        raise RuntimeError("simulated failure")

    async def recovery(task, failure):
        return task.model_copy(update={"agent_id": f"replacement_{failure.retry_count}"})

    with pytest.raises(OrchestrationError, match="required task failed"):
        asyncio.run(
            TaskGraph(plan, 1).run(runner, recovery=recovery, max_replacements=2)
        )
