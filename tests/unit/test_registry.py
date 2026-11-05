import sqlite3

from dynamic_agents.agents.registry import AgentRegistry
from dynamic_agents.models.capabilities import (
    AgentIdentity,
    CapabilityDescriptor,
    CapabilityRequirement,
    fingerprint_capabilities,
)
from dynamic_agents.models.domain import (
    AgentExecutionRecord,
    AgentLifecycleState,
    AgentSpec,
    ModelProfile,
    ResourceLimits,
)
from dynamic_agents.persistence.db import Database


def make_agent(agent_id: str, capabilities: list[str], tools: list[str] | None = None) -> AgentSpec:
    descriptors = [CapabilityDescriptor(key=capability) for capability in capabilities]
    return AgentSpec(
        agent_id=agent_id,
        role="capability_specialist",
        objective="Provide evidence-based analysis for the configured capabilities.",
        model_profile=ModelProfile(
            profile_id="reasoning",
            provider="openrouter",
            model="test-model",
        ),
        system_instruction="Follow the current task and cite evidence.",
        capabilities=descriptors,
        identity=AgentIdentity(
            agent_id=agent_id,
            capability_fingerprint=fingerprint_capabilities(descriptors),
        ),
        tool_ids=tools or [],
        resource_limits=ResourceLimits(),
    )


def test_registry_persists_and_reuses_exact_agent_definition(repository) -> None:
    registry = AgentRegistry(repository)
    created = registry.get_or_register(make_agent("agent_first", ["log analysis", "api debugging"]))
    reused = registry.get_or_register(make_agent("agent_second", ["API-Debugging", "LOG ANALYSIS"]))

    stored = registry.list_registered()
    assert created.agent_id == "agent_first"
    assert reused.agent_id == "agent_first"
    assert reused.identity is not None
    assert reused.identity.version == 1
    assert len(stored) == 1
    assert stored[0].configuration.identity is None
    assert stored[0].lifecycle_state == AgentLifecycleState.available


def test_registry_versions_tool_configuration_without_changing_identity_fingerprint(repository) -> None:
    registry = AgentRegistry(repository)
    first = registry.get_or_register(make_agent("agent_first", ["file analysis"], ["file_reader"]))
    second = registry.get_or_register(
        make_agent("agent_candidate", ["file analysis"], ["file_reader", "calculator"])
    )

    assert first.agent_id != second.agent_id
    assert second.identity is not None
    assert second.identity.version == 2
    assert len(registry.list_registered()) == 2


def test_registry_overlap_is_explained_and_does_not_claim_semantic_coverage(repository) -> None:
    registry = AgentRegistry(repository)
    registered = registry.get_or_register(
        make_agent("agent_logs", ["log analysis", "api debugging"])
    )

    matches = registry.partial_matches(
        [
            CapabilityDescriptor(key="log analysis"),
            CapabilityDescriptor(key="database diagnostics"),
        ],
        model_profile=registered.model_profile,
    )

    assert len(matches) == 1
    assert matches[0].matched_capabilities == ("log_analysis",)
    assert matches[0].uncovered_capabilities == ("database_diagnostics",)
    assert "exact normalized keys" in matches[0].explanation.lower()


def test_registry_persists_lifecycle_transitions_and_excludes_suspended_agents(
    repository,
) -> None:
    registry = AgentRegistry(repository)
    agent = registry.get_or_register(make_agent("agent_suspended", ["log analysis"]))

    suspended = registry.transition(agent.agent_id, AgentLifecycleState.suspended)

    assert suspended is not None
    assert suspended.lifecycle_state == AgentLifecycleState.suspended
    assert registry.list_registered()[0].lifecycle_state == AgentLifecycleState.suspended
    assert not registry.exact_matches(
        [CapabilityDescriptor(key="log analysis")],
        model_profile=agent.model_profile,
    )


def test_team_composition_prefers_one_registered_agent_that_covers_all_mandatory_needs(
    repository,
) -> None:
    registry = AgentRegistry(repository)
    full_agent = registry.get_or_register(
        make_agent("agent_full", ["log analysis", "api debugging", "database diagnostics"])
    )
    requirements = [
        CapabilityRequirement(
            requirement_id=f"req_{capability}",
            capability=CapabilityDescriptor(key=capability),
        )
        for capability in ("log analysis", "api debugging", "database diagnostics")
    ]

    selected = registry.select_covering_team(
        requirements,
        model_profile=full_agent.model_profile,
    )

    assert len(selected) == 1
    assert selected[0].registered_agent.identity.agent_id == "agent_full"
    assert set(selected[0].requirement_ids) == {item.requirement_id for item in requirements}
    assert selected[0].coverage_ratio == 1.0


def test_team_composition_prefers_historically_reliable_agent(repository) -> None:
    registry = AgentRegistry(repository)
    less_reliable = registry.get_or_register(
        make_agent("agent_unreliable", ["log analysis", "quality checks"])
    )
    more_reliable = registry.get_or_register(
        make_agent("agent_reliable", ["log analysis", "api debugging"])
    )
    for index in range(3):
        repository.save_agent_execution(
            AgentExecutionRecord(
                execution_id=f"exec_unreliable_{index}",
                run_id=f"run_{index}",
                task_id=f"task_{index}",
                agent_id=less_reliable.agent_id,
                status="failed",
                duration_ms=500,
            )
        )
        repository.save_agent_execution(
            AgentExecutionRecord(
                execution_id=f"exec_reliable_{index}",
                run_id=f"run_{index}",
                task_id=f"task_{index}",
                agent_id=more_reliable.agent_id,
                status="succeeded",
                duration_ms=500,
            )
        )
    requirement = CapabilityRequirement(
        requirement_id="req_logs",
        capability=CapabilityDescriptor(key="log analysis"),
    )

    selected = registry.select_covering_team([requirement], model_profile=more_reliable.model_profile)

    assert len(selected) == 1
    assert selected[0].registered_agent.identity.agent_id == more_reliable.agent_id


def test_team_composition_uses_measured_cost_after_coverage_and_reliability(repository) -> None:
    registry = AgentRegistry(repository)
    lower_cost = registry.get_or_register(make_agent("agent_z_lower_cost", ["log analysis"]))
    higher_cost = registry.get_or_register(
        make_agent("agent_a_higher_cost", ["log analysis"], ["calculator"])
    )
    for agent, tokens in ((lower_cost, 1_000), (higher_cost, 10_000)):
        repository.save_agent_execution(
            AgentExecutionRecord(
                execution_id=f"exec_cost_{agent.agent_id}",
                run_id=f"run_cost_{agent.agent_id}",
                task_id=f"task_cost_{agent.agent_id}",
                agent_id=agent.agent_id,
                status="succeeded",
                duration_ms=500,
                model_calls=1,
                prompt_tokens=tokens,
                completion_tokens=tokens,
            )
        )

    selected = registry.select_covering_team(
        [CapabilityRequirement(
            requirement_id="req_logs",
            capability=CapabilityDescriptor(key="log analysis"),
        )],
        model_profile=lower_cost.model_profile,
        input_cost_per_million_usd=2.0,
        output_cost_per_million_usd=8.0,
    )

    assert len(selected) == 1
    assert selected[0].registered_agent.identity.agent_id == lower_cost.agent_id
    assert selected[0].cost_estimate is not None
    assert selected[0].cost_estimate.estimated_cost_usd == 0.01


def test_cost_estimate_does_not_outweigh_reliability(repository) -> None:
    registry = AgentRegistry(repository)
    cheap_unreliable = registry.get_or_register(
        make_agent("agent_a_cheap_unreliable", ["log analysis"])
    )
    reliable = registry.get_or_register(
        make_agent("agent_z_reliable", ["log analysis"], ["calculator"])
    )
    for index in range(3):
        for agent, status, tokens in (
            (cheap_unreliable, "failed", 100),
            (reliable, "succeeded", 10_000),
        ):
            repository.save_agent_execution(
                AgentExecutionRecord(
                    execution_id=f"exec_quality_{index}_{agent.agent_id}",
                    run_id=f"run_quality_{index}_{agent.agent_id}",
                    task_id=f"task_quality_{index}_{agent.agent_id}",
                    agent_id=agent.agent_id,
                    status=status,
                    duration_ms=500,
                    model_calls=1,
                    prompt_tokens=tokens,
                    completion_tokens=tokens,
                )
            )

    selected = registry.select_covering_team(
        [CapabilityRequirement(
            requirement_id="req_logs",
            capability=CapabilityDescriptor(key="log analysis"),
        )],
        model_profile=reliable.model_profile,
        input_cost_per_million_usd=2.0,
        output_cost_per_million_usd=8.0,
    )

    assert len(selected) == 1
    assert selected[0].registered_agent.identity.agent_id == reliable.agent_id


def test_performance_summary_reports_observed_success_by_capability(repository) -> None:
    agent = AgentRegistry(repository).get_or_register(
        make_agent("agent_capability_metrics", ["log analysis", "api debugging"])
    )
    repository.save_agent_execution(
        AgentExecutionRecord(
            execution_id="exec_capability_success",
            run_id="run_capability_metrics",
            task_id="task_capability_success",
            agent_id=agent.agent_id,
            status="succeeded",
            duration_ms=100,
            capability_keys=["log analysis", "api debugging"],
        )
    )
    repository.save_agent_execution(
        AgentExecutionRecord(
            execution_id="exec_capability_failure",
            run_id="run_capability_metrics",
            task_id="task_capability_failure",
            agent_id=agent.agent_id,
            status="failed",
            duration_ms=200,
            capability_keys=["log analysis"],
        )
    )

    performance = repository.get_agent_performance_summaries([agent.agent_id])[agent.agent_id]
    by_capability = {
        item.capability_key: item for item in performance.capability_success_rates
    }

    assert by_capability["log_analysis"].attempted_count == 2
    assert by_capability["log_analysis"].success_rate == 0.5
    assert by_capability["api_debugging"].attempted_count == 1
    assert by_capability["api_debugging"].success_rate == 1.0
    assert performance.average_prompt_tokens is None
    assert performance.token_usage_attempt_count == 0


def test_execution_history_upgrade_adds_capability_key_storage(settings, tmp_path) -> None:
    database_path = tmp_path / "legacy-history.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE agent_execution_history ("
            "execution_id TEXT PRIMARY KEY,run_id TEXT NOT NULL,task_id TEXT NOT NULL,"
            "agent_id TEXT NOT NULL,status TEXT NOT NULL,duration_ms INTEGER NOT NULL,"
            "model_calls INTEGER NOT NULL,tool_calls INTEGER NOT NULL,"
            "tool_failures INTEGER NOT NULL,error_class TEXT,completed_at TEXT NOT NULL)"
        )
    legacy_settings = settings.model_copy(
        update={"database_url": f"sqlite:///{database_path}"}
    )

    migrated = Database(legacy_settings)
    migrated.upgrade()

    with migrated.connect() as connection:
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(agent_execution_history)")
        }
    assert "capability_keys" in columns
    assert {"prompt_tokens", "completion_tokens", "reported_cost_usd"} <= columns
