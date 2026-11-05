"""Deterministic safety and TeamPlan validation."""

from collections import defaultdict, deque
from collections.abc import Mapping

from dynamic_agents.config.settings import Settings
from dynamic_agents.core.errors import PolicyViolation
from dynamic_agents.models.capabilities import SEMANTIC_MATCH_THRESHOLD
from dynamic_agents.models.domain import TeamPlan

FORBIDDEN_TOOLS = {"shell", "exec", "powershell", "subprocess", "browser_unrestricted"}


class TeamPlanValidator:
    """Reject unsafe, cyclic, over-budget, or internally inconsistent plans."""

    def __init__(
        self,
        settings: Settings,
        *,
        allowed_tool_ids: set[str] | frozenset[str] | None = None,
    ) -> None:
        self.settings = settings
        self.allowed_tool_ids = frozenset(allowed_tool_ids) if allowed_tool_ids is not None else None

    def validate(self, plan: TeamPlan) -> None:
        if len(plan.agents) > self.settings.max_agents_per_run:
            raise PolicyViolation("team exceeds MAX_AGENTS_PER_RUN")
        if len(plan.tasks) > self.settings.max_tasks_per_run:
            raise PolicyViolation("plan exceeds MAX_TASKS_PER_RUN")
        if plan.resource_limits.max_model_calls > self.settings.max_model_calls:
            raise PolicyViolation("plan exceeds MAX_MODEL_CALLS")
        agents = {agent.agent_id for agent in plan.agents}
        tasks = {task.task_id: task for task in plan.tasks}
        if len(agents) != len(plan.agents) or len(tasks) != len(plan.tasks):
            raise PolicyViolation("agent_id and task_id values must be unique")
        if plan.verification_plan.reviewer_agent_id not in agents:
            raise PolicyViolation("verification reviewer is not part of the team")
        for agent in plan.agents:
            if set(agent.tool_ids) & FORBIDDEN_TOOLS:
                raise PolicyViolation(f"agent {agent.agent_id} requests a forbidden tool")
            if (
                self.allowed_tool_ids is not None
                and not set(agent.tool_ids) <= self.allowed_tool_ids
            ):
                raise PolicyViolation(f"agent {agent.agent_id} requests an unavailable tool")
            permission_ids = {permission.tool_id for permission in agent.permissions}
            if not set(agent.tool_ids) <= permission_ids:
                raise PolicyViolation(f"agent {agent.agent_id} has unpermissioned tools")
        for task in plan.tasks:
            if task.agent_id not in agents:
                raise PolicyViolation(f"task {task.task_id} references an unknown agent")
            if any(dep not in tasks for dep in task.depends_on):
                raise PolicyViolation(f"task {task.task_id} has an unknown dependency")
        if plan.capability_requirements is not None:
            requirements = {
                item.requirement_id: item
                for item in plan.capability_requirements.requirements
            }
            semantic_by_pair = {
                (item.requirement_id, item.agent_id): item
                for item in plan.semantic_matches
            }
            if len(semantic_by_pair) != len(plan.semantic_matches):
                raise PolicyViolation("semantic capability match provenance contains duplicate links")
            for match in plan.semantic_matches:
                requirement = requirements.get(match.requirement_id)
                match_agent = next(
                    (item for item in plan.agents if item.agent_id == match.agent_id), None
                )
                if requirement is None or match_agent is None:
                    raise PolicyViolation("semantic capability match references an unknown requirement or agent")
                agent_capability_keys = {item.key for item in match_agent.capabilities}
                if (
                    match.confidence < SEMANTIC_MATCH_THRESHOLD
                    or match.agent_capability_key not in agent_capability_keys
                    or match.agent_capability_key == requirement.capability.key
                    or not set(requirement.required_tools) <= set(match_agent.tool_ids)
                ):
                    raise PolicyViolation("semantic capability match provenance is invalid")
            assigned: set[str] = set()
            assigned_pairs: set[tuple[str, str]] = set()
            for task in plan.tasks:
                agent = next(item for item in plan.agents if item.agent_id == task.agent_id)
                agent_capabilities = {item.key for item in agent.capabilities}
                for requirement_id in task.capability_requirement_ids:
                    requirement = requirements.get(requirement_id)
                    if requirement is None:
                        raise PolicyViolation(
                            f"task {task.task_id} references an unknown capability requirement"
                        )
                    task_semantic_match = semantic_by_pair.get(
                        (requirement_id, agent.agent_id)
                    )
                    if (
                        requirement.capability.key not in agent_capabilities
                        and task_semantic_match is None
                    ):
                        raise PolicyViolation(
                            f"task {task.task_id} is assigned to an agent without its capability"
                        )
                    if (
                        task_semantic_match is not None
                        and task_semantic_match.agent_capability_key not in agent_capabilities
                    ):
                        raise PolicyViolation(
                            f"task {task.task_id} has invalid semantic capability provenance"
                        )
                    if not set(requirement.required_tools) <= set(agent.tool_ids):
                        raise PolicyViolation(
                            f"task {task.task_id} is assigned to an agent without its required tools"
                        )
                    if requirement.mandatory and not task.required:
                        raise PolicyViolation(
                            f"mandatory capability {requirement_id} is assigned to an optional task"
                        )
                    assigned.add(requirement_id)
                    assigned_pairs.add((requirement_id, agent.agent_id))
            if assigned != requirements.keys():
                missing = sorted(requirements.keys() - assigned)
                raise PolicyViolation(
                    "plan does not assign every capability requirement: " + ", ".join(missing)
                )
            if set(semantic_by_pair) - assigned_pairs:
                raise PolicyViolation("semantic capability match is not used by an assigned task")
        self._assert_acyclic(tasks)

    @staticmethod
    def _assert_acyclic(tasks: Mapping[str, object]) -> None:
        indegree = {task_id: 0 for task_id in tasks}
        children: dict[str, list[str]] = defaultdict(list)
        for task_id, task in tasks.items():
            for dependency in task.depends_on:  # type: ignore[attr-defined]
                indegree[task_id] += 1
                children[dependency].append(task_id)
        queue = deque(task_id for task_id, count in indegree.items() if count == 0)
        visited = 0
        while queue:
            current = queue.popleft()
            visited += 1
            for child in children[current]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    queue.append(child)
        if visited != len(tasks):
            raise PolicyViolation("task dependency graph contains a cycle")
