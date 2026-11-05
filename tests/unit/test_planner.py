import asyncio

import pytest

from dynamic_agents.agents.registry import AgentRegistry
from dynamic_agents.core.errors import PolicyViolation
from dynamic_agents.master.planner import MasterPlanner
from dynamic_agents.master.policies import TeamPlanValidator
from dynamic_agents.models.capabilities import (
    AgentIdentity,
    CapabilityDescriptor,
    CapabilityRequirement,
    CapabilityRequirementSet,
    SemanticCapabilityMatchSet,
    fingerprint_capabilities,
)
from dynamic_agents.models.domain import AgentSpec, NormalizedInput, ResourceLimits
from dynamic_agents.models.gateway import DeterministicGateway


class SemanticMatchingGateway(DeterministicGateway):
    def __init__(self, requirements, matches, *, fail_matching: bool = False) -> None:
        super().__init__()
        self.requirements = requirements
        self.matches = matches
        self.fail_matching = fail_matching

    async def generate_structured(self, prompt, *, profile, output_type, system=""):
        if output_type is CapabilityRequirementSet:
            return self.requirements
        if output_type is SemanticCapabilityMatchSet:
            if self.fail_matching:
                raise RuntimeError("simulated semantic lookup failure")
            return self.matches
        return await super().generate_structured(
            prompt, profile=profile, output_type=output_type, system=system
        )


def test_planner_selects_market_research_specialists(settings) -> None:
    planner = MasterPlanner(settings)

    plan = planner.plan(
        NormalizedInput(
            request_id="request_market",
            text=(
                "Conduct market research on competitor pricing, customer adoption, "
                "unit economics, and strategic options."
            ),
        )
    )

    roles = {agent.role for agent in plan.agents}
    assert {"market_research", "competitive_analysis", "customer_insights"} <= roles
    assert "finance" in roles
    assert "strategy" in roles
    assert len(plan.agents) <= settings.max_agents_per_run
    assert plan.capability_requirements is not None
    assert plan.capability_fingerprint is not None
    assert all(agent.identity is not None for agent in plan.agents)
    assert {
        requirement.capability.key
        for requirement in plan.capability_requirements.requirements
    } <= {
        capability.key
        for agent in plan.agents
        for capability in agent.capabilities
    }


def test_dynamic_planner_preserves_requirements_and_dependency_order(settings) -> None:
    bounded_settings = settings.model_copy(
        update={
            "max_agents_per_run": 3,
            "max_tasks_per_run": 3,
            "max_agent_replacements_per_run": 0,
        }
    )
    requirements = CapabilityRequirementSet(
        requirements=[
            CapabilityRequirement(
                requirement_id="req_root_cause",
                capability=CapabilityDescriptor(key="Root Cause Analysis"),
                depends_on=["req_log_analysis"],
            ),
            CapabilityRequirement(
                requirement_id="req_log_analysis",
                capability=CapabilityDescriptor(key="Log Analysis"),
            ),
            CapabilityRequirement(
                requirement_id="req_recommendations",
                capability=CapabilityDescriptor(key="Fix Recommendations"),
                mandatory=False,
                depends_on=["req_root_cause"],
            ),
        ]
    )
    planner = MasterPlanner(bounded_settings)

    plan = planner.plan_from_requirements(
        NormalizedInput(request_id="req_dynamic", text="Investigate an app failure."),
        requirements,
    )
    TeamPlanValidator(bounded_settings).validate(plan)

    assert {agent.role for agent in plan.agents} == {
        "capability_specialist_01",
        "capability_specialist_02",
        "reviewer",
    }
    assert plan.tasks[1].depends_on == ["task_capability_01"]
    assert {item for task in plan.tasks for item in task.capability_requirement_ids} == {
        "req_log_analysis",
        "req_root_cause",
        "req_recommendations",
    }
    assert all(agent.identity is not None for agent in plan.agents)


def test_single_agent_plan_covers_all_requirements_and_validates(settings) -> None:
    requirements = CapabilityRequirementSet(
        requirements=[
            CapabilityRequirement(
                requirement_id="req_log_review",
                capability=CapabilityDescriptor(key="Log Review"),
            ),
            CapabilityRequirement(
                requirement_id="req_calculation",
                capability=CapabilityDescriptor(key="Cost Calculation"),
                required_tools=["calculator"],
            ),
        ]
    )
    planner = MasterPlanner(settings)

    plan = planner.plan_from_requirements(
        NormalizedInput(request_id="req_single", text="Review logs and estimate cost."),
        requirements,
        orchestration_mode="single_agent",
    )
    TeamPlanValidator(settings).validate(plan)

    assert plan.orchestration_mode == "single_agent"
    assert len(plan.agents) == len(plan.tasks) == 1
    assert plan.tasks[0].capability_requirement_ids == [
        "req_log_review",
        "req_calculation",
    ]
    assert plan.agents[0].tool_ids == ["calculator"]


def test_dynamic_planner_reuses_small_registered_team_for_mandatory_coverage(
    settings, repository
) -> None:
    planner = MasterPlanner(settings)
    registry = AgentRegistry(repository)
    profile = planner.router.route("engineering")
    registered_ids = {"agent_compatibility_impact", "agent_diagnostics"}
    for agent_id, capability_keys in (
        ("agent_compatibility_impact", ["compatibility analysis", "impact assessment"]),
        ("agent_diagnostics", ["system diagnostics"]),
    ):
        capabilities = [CapabilityDescriptor(key=key) for key in capability_keys]
        registry.get_or_register(
            AgentSpec(
                agent_id=agent_id,
                role="registered_specialist",
                objective="Provide evidence-based analysis for the configured capabilities.",
                model_profile=profile,
                system_instruction="Analyze assigned work and cite evidence.",
                capabilities=capabilities,
                identity=AgentIdentity(
                    agent_id=agent_id,
                    capability_fingerprint=fingerprint_capabilities(capabilities),
                ),
                resource_limits=ResourceLimits(),
            )
        )

    requirements = CapabilityRequirementSet(
        requirements=[
            CapabilityRequirement(
                requirement_id=f"req_{key.replace(' ', '_')}",
                capability=CapabilityDescriptor(key=key),
            )
            for key in ("compatibility analysis", "impact assessment", "system diagnostics")
        ]
    )
    plan = planner.plan_from_requirements(
        NormalizedInput(request_id="req_registry_team", text="Assess a system change."),
        requirements,
        registry=registry,
    )
    TeamPlanValidator(settings).validate(plan)

    specialist_ids = {task.agent_id for task in plan.tasks if task.task_id != "task_review"}
    assigned_requirements = {
        requirement_id
        for task in plan.tasks
        for requirement_id in task.capability_requirement_ids
    }
    assert specialist_ids == registered_ids
    assert assigned_requirements == {
        item.requirement_id for item in requirements.requirements
    }


def test_semantic_retrieval_reuses_agent_with_auditable_provenance(settings, repository) -> None:
    planner = MasterPlanner(settings)
    registry = AgentRegistry(repository)
    profile = planner.router.route("engineering")
    stored_capability = CapabilityDescriptor(
        key="observability diagnostics",
        description="Diagnose production incidents from service logs and performance signals.",
    )
    registered = registry.get_or_register(
        AgentSpec(
            agent_id="agent_observability",
            role="incident_specialist",
            objective="Analyze assigned operational diagnostics.",
            model_profile=profile,
            system_instruction="Diagnose the assigned operational issue.",
            capabilities=[stored_capability],
            identity=AgentIdentity(
                agent_id="agent_observability",
                capability_fingerprint=fingerprint_capabilities([stored_capability]),
            ),
            resource_limits=ResourceLimits(),
        )
    )
    requirements = CapabilityRequirementSet(
        requirements=[
            CapabilityRequirement(
                requirement_id="req_incident_cause",
                capability=CapabilityDescriptor(
                    key="incident root cause analysis",
                    description="Find why a production service outage happened.",
                ),
            )
        ]
    )
    gateway = SemanticMatchingGateway(
        requirements,
        SemanticCapabilityMatchSet(
            matches=[
                {
                    "requirement_id": "req_incident_cause",
                    "agent_id": registered.agent_id,
                    "agent_capability_key": "observability diagnostics",
                    "confidence": 0.93,
                }
            ]
        ),
    )
    registry_events = []
    plan = asyncio.run(
        planner.plan_for_task(
            NormalizedInput(request_id="req_semantic", text="Find the cause of a service outage."),
            gateway,
            registry,
            event_callback=lambda event_type, _message, data, _agent_id: registry_events.append(
                (event_type, data)
            ),
        )
    )
    TeamPlanValidator(settings).validate(plan)

    search_result = next(
        data for event_type, data in registry_events if event_type == "registry.search_completed"
    )
    assert search_result["semantic_candidate_count"] == 1
    assert search_result["semantic_match_count"] == 1
    assert plan.tasks[0].agent_id == registered.agent_id
    assert len(plan.semantic_matches) == 1
    assert plan.semantic_matches[0].confidence == 0.93
    assert plan.semantic_matches[0].agent_capability_key == "observability_diagnostics"
    with pytest.raises(PolicyViolation, match="without its capability"):
        TeamPlanValidator(settings).validate(plan.model_copy(update={"semantic_matches": []}))


def test_semantic_retrieval_rejects_low_confidence_matches(settings, repository) -> None:
    planner = MasterPlanner(settings)
    registry = AgentRegistry(repository)
    profile = planner.router.route("engineering")
    stored_capability = CapabilityDescriptor(key="observability diagnostics")
    registered = registry.get_or_register(
        AgentSpec(
            agent_id="agent_low_confidence",
            role="incident_specialist",
            objective="Analyze operational diagnostics.",
            model_profile=profile,
            system_instruction="Diagnose the assigned operational issue.",
            capabilities=[stored_capability],
            identity=AgentIdentity(
                agent_id="agent_low_confidence",
                capability_fingerprint=fingerprint_capabilities([stored_capability]),
            ),
            resource_limits=ResourceLimits(),
        )
    )
    requirements = CapabilityRequirementSet(
        requirements=[
            CapabilityRequirement(
                requirement_id="req_incident_cause",
                capability=CapabilityDescriptor(key="incident root cause analysis"),
            )
        ]
    )
    gateway = SemanticMatchingGateway(
        requirements,
        SemanticCapabilityMatchSet(
            matches=[
                {
                    "requirement_id": "req_incident_cause",
                    "agent_id": registered.agent_id,
                    "agent_capability_key": "observability diagnostics",
                    "confidence": 0.6,
                }
            ]
        ),
    )

    plan = asyncio.run(
        planner.plan_for_task(
            NormalizedInput(request_id="req_semantic_low", text="Find the outage cause."),
            gateway,
            registry,
        )
    )

    assert plan.tasks[0].agent_id != registered.agent_id
    assert plan.semantic_matches == []


def test_semantic_retrieval_never_overrides_required_tool_compatibility(
    settings, repository
) -> None:
    planner = MasterPlanner(settings)
    registry = AgentRegistry(repository)
    profile = planner.router.route("engineering")
    stored_capability = CapabilityDescriptor(key="observability diagnostics")
    registered = registry.get_or_register(
        AgentSpec(
            agent_id="agent_without_calculator",
            role="incident_specialist",
            objective="Analyze operational diagnostics.",
            model_profile=profile,
            system_instruction="Diagnose the assigned operational issue.",
            capabilities=[stored_capability],
            identity=AgentIdentity(
                agent_id="agent_without_calculator",
                capability_fingerprint=fingerprint_capabilities([stored_capability]),
            ),
            resource_limits=ResourceLimits(),
        )
    )
    requirements = CapabilityRequirementSet(
        requirements=[
            CapabilityRequirement(
                requirement_id="req_incident_cause",
                capability=CapabilityDescriptor(key="incident root cause analysis"),
                required_tools=["calculator"],
            )
        ]
    )
    gateway = SemanticMatchingGateway(
        requirements,
        SemanticCapabilityMatchSet(
            matches=[
                {
                    "requirement_id": "req_incident_cause",
                    "agent_id": registered.agent_id,
                    "agent_capability_key": "observability diagnostics",
                    "confidence": 0.99,
                }
            ]
        ),
    )

    plan = asyncio.run(
        planner.plan_for_task(
            NormalizedInput(request_id="req_semantic_tool", text="Find the outage cause."),
            gateway,
            registry,
        )
    )

    assert plan.tasks[0].agent_id != registered.agent_id
    assert plan.semantic_matches == []
    assert "calculator" in next(
        agent.tool_ids for agent in plan.agents if agent.agent_id == plan.tasks[0].agent_id
    )
