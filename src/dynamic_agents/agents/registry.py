"""Legacy role labels and persistent, capability-aware agent definitions."""

from __future__ import annotations

from dataclasses import dataclass

from dynamic_agents.models.capabilities import (
    SEMANTIC_MATCH_THRESHOLD,
    AgentIdentity,
    CapabilityDescriptor,
    CapabilityRequirement,
    SemanticCapabilityMatch,
    fingerprint_capabilities,
    has_exact_capability_match,
    normalize_capabilities,
)
from dynamic_agents.models.domain import (
    AgentCostEstimate,
    AgentLifecycleState,
    AgentPerformanceSummary,
    AgentSpec,
    ModelProfile,
    RegisteredAgent,
)
from dynamic_agents.persistence.repositories import Repository

ROLE_CAPABILITIES = {
    "engineering": {"requirements", "compatibility", "design"},
    "manufacturing": {"process", "tooling", "work_instructions"},
    "quality": {"quality_history", "failure_modes", "controls"},
    "supply_chain": {"supplier", "capacity", "logistics"},
    "cost": {"cost_model", "commercial"},
    "contract": {"contract", "warranty", "liability"},
    "regulatory": {"certification", "compliance", "change_control"},
    "validation": {"test", "qualification", "verification"},
    "market_research": {"market_sizing", "industry_trends", "source_quality"},
    "competitive_analysis": {"competitor_research", "positioning", "pricing_comparison"},
    "customer_insights": {"customer_segments", "customer_needs", "adoption"},
    "finance": {"unit_economics", "pricing", "financial_risk"},
    "strategy": {"strategic_options", "tradeoffs", "action_planning"},
    "reviewer": {"synthesis", "contradiction_detection", "decision"},
}


def capabilities_for(role: str) -> set[str]:
    """Return capability labels for a role."""
    return ROLE_CAPABILITIES.get(role, set())


@dataclass(frozen=True, slots=True)
class AgentCoverageSelection:
    """One exact capability-based agent selection with an auditable coverage set."""

    registered_agent: RegisteredAgent
    requirement_ids: tuple[str, ...]
    coverage_ratio: float
    semantic_matches: tuple[SemanticCapabilityMatch, ...] = ()
    cost_estimate: AgentCostEstimate | None = None


@dataclass(frozen=True, slots=True)
class AgentPartialMatch:
    """An overlap suggestion; matching keys are exact, not semantic equivalence."""

    registered_agent: RegisteredAgent
    matched_capabilities: tuple[str, ...]
    uncovered_capabilities: tuple[str, ...]
    coverage_ratio: float
    explanation: str


class AgentRegistry:
    """Persistent reusable definitions with exact matching and explainable coverage."""

    def __init__(self, repository: Repository) -> None:
        self.repository = repository

    def exact_matches(
        self,
        capabilities: list[CapabilityDescriptor],
        *,
        required_tools: list[str] | None = None,
        model_profile: ModelProfile | None = None,
        input_cost_per_million_usd: float | None = None,
        output_cost_per_million_usd: float | None = None,
    ) -> list[RegisteredAgent]:
        """Find available agents with the same canonical capability set and compatible config."""
        expected = fingerprint_capabilities(capabilities)
        required = set(required_tools or [])
        matches = []
        for candidate in self.repository.find_registered_agents_by_fingerprint(expected):
            if candidate.lifecycle_state != AgentLifecycleState.available:
                continue
            config = candidate.configuration
            if not has_exact_capability_match(
                expected,
                candidate.identity.capability_fingerprint,
                capabilities,
                config.capabilities,
            ):
                continue
            # Exact tool equality applies least-privilege to a reusable configuration.
            if set(config.tool_ids) != required:
                continue
            if model_profile and (
                config.model_profile.provider != model_profile.provider
                or config.model_profile.model != model_profile.model
            ):
                continue
            matches.append(candidate)
        performance = self.repository.get_agent_performance_summaries(
            [item.identity.agent_id for item in matches]
        )
        return sorted(
            matches,
            key=lambda item: (
                -performance[item.identity.agent_id].reliability_score,
                self._estimated_cost_key(
                    self._cost_estimate(
                        item.identity.agent_id,
                        performance[item.identity.agent_id],
                        input_cost_per_million_usd,
                        output_cost_per_million_usd,
                    )
                ),
                performance[item.identity.agent_id].average_duration_ms
                if performance[item.identity.agent_id].average_duration_ms is not None
                else float("inf"),
                item.identity.agent_id,
            ),
        )

    @staticmethod
    def _estimated_cost_key(estimate: AgentCostEstimate | None) -> float:
        """Keep unknown estimates out of cost ranking without treating them as free."""
        return estimate.estimated_cost_usd if estimate is not None else float("inf")

    @staticmethod
    def _cost_estimate(
        agent_id: str,
        performance: AgentPerformanceSummary,
        input_cost_per_million_usd: float | None,
        output_cost_per_million_usd: float | None,
    ) -> AgentCostEstimate | None:
        if (
            input_cost_per_million_usd is None
            or output_cost_per_million_usd is None
            or performance.average_prompt_tokens is None
            or performance.average_completion_tokens is None
            or performance.token_usage_attempt_count == 0
        ):
            return None
        estimated_cost = (
            performance.average_prompt_tokens * input_cost_per_million_usd
            + performance.average_completion_tokens * output_cost_per_million_usd
        ) / 1_000_000
        return AgentCostEstimate(
            agent_id=agent_id,
            estimated_cost_usd=estimated_cost,
            token_usage_attempt_count=performance.token_usage_attempt_count,
            average_prompt_tokens=performance.average_prompt_tokens,
            average_completion_tokens=performance.average_completion_tokens,
        )

    def estimate_agent_cost(
        self,
        agent_id: str,
        *,
        input_cost_per_million_usd: float | None,
        output_cost_per_million_usd: float | None,
    ) -> AgentCostEstimate | None:
        """Estimate one attempt from that agent's measured provider token history."""
        performance = self.repository.get_agent_performance_summaries([agent_id]).get(agent_id)
        if performance is None:
            return None
        return self._cost_estimate(
            agent_id,
            performance,
            input_cost_per_million_usd,
            output_cost_per_million_usd,
        )

    def get_or_register(self, configuration: AgentSpec) -> AgentSpec:
        """Reuse a compatible exact match or persist this new configuration version."""
        if configuration.identity is None:
            identity = AgentIdentity(
                agent_id=configuration.agent_id,
                capability_fingerprint=fingerprint_capabilities(configuration.capabilities),
                registry_ref=f"registered-agent:{configuration.agent_id}",
            )
            configuration = self._with_identity(configuration, identity)
        exact = self.exact_matches(
            configuration.capabilities,
            required_tools=configuration.tool_ids,
            model_profile=configuration.model_profile,
        )
        if exact:
            return self._with_identity(exact[0].configuration, exact[0].identity)

        fingerprint = fingerprint_capabilities(configuration.capabilities)
        related = [
            item
            for item in self.repository.find_registered_agents_by_fingerprint(fingerprint)
            if has_exact_capability_match(
                fingerprint,
                item.identity.capability_fingerprint,
                configuration.capabilities,
                item.configuration.capabilities,
            )
        ]
        version = max((item.identity.version for item in related), default=0) + 1
        agent_id = configuration.agent_id if not related else self._new_agent_id()
        identity = AgentIdentity(
            agent_id=agent_id,
            capability_fingerprint=fingerprint,
            version=version,
            registry_ref=f"registered-agent:{agent_id}",
        )
        persistent_config = self._with_identity(configuration, identity).model_copy(
            update={"identity": None}
        )
        record = RegisteredAgent(
            identity=identity,
            configuration=persistent_config,
            lifecycle_state=AgentLifecycleState.available,
        )
        saved = self.repository.save_registered_agent(record)
        return self._with_identity(saved.configuration, saved.identity)

    def create_replacement(
        self, configuration: AgentSpec, *, failure_class: str
    ) -> AgentSpec:
        """Persist a fresh bounded configuration version after a task agent fails."""
        base = self.get_or_register(configuration)
        fingerprint = fingerprint_capabilities(base.capabilities)
        related = [
            item
            for item in self.repository.find_registered_agents_by_fingerprint(fingerprint)
            if has_exact_capability_match(
                fingerprint,
                item.identity.capability_fingerprint,
                base.capabilities,
                item.configuration.capabilities,
            )
        ]
        version = max((item.identity.version for item in related), default=0) + 1
        agent_id = self._new_agent_id()
        safe_failure_class = "".join(
            character for character in failure_class if character.isalnum() or character == "_"
        )[:80] or "TaskError"
        replacement_payload = base.model_dump(mode="python")
        replacement_payload.update(
            {
                "agent_id": agent_id,
                "role": base.role if base.role == "reviewer" else f"{base.role}_replacement",
                "identity": None,
                "system_instruction": (
                    f"{base.system_instruction} This is a bounded replacement agent after a "
                    f"previous {safe_failure_class} failure. Independently reassess the assigned "
                    "task, follow its existing scope and permissions, and report uncertainty."
                ),
            }
        )
        replacement = AgentSpec.model_validate(replacement_payload)
        identity = AgentIdentity(
            agent_id=agent_id,
            capability_fingerprint=fingerprint,
            version=version,
            registry_ref=f"registered-agent:{agent_id}",
        )
        saved = self.repository.save_registered_agent(
            RegisteredAgent(
                identity=identity,
                configuration=replacement,
                lifecycle_state=AgentLifecycleState.available,
            )
        )
        return self._with_identity(saved.configuration, saved.identity)

    def list_registered(self, *, include_archived: bool = False) -> list[RegisteredAgent]:
        return self.repository.list_registered_agents(include_archived=include_archived)

    def transition(
        self, agent_id: str, state: AgentLifecycleState
    ) -> RegisteredAgent | None:
        return self.repository.update_registered_agent_state(agent_id, state)

    def partial_matches(
        self,
        capabilities: list[CapabilityDescriptor],
        *,
        model_profile: ModelProfile | None = None,
    ) -> list[AgentPartialMatch]:
        """Suggest reusable agents with exact-key overlap; never call overlap semantic coverage."""
        required = set(normalize_capabilities(capabilities))
        if not required:
            return []
        matches = []
        for candidate in self.list_registered():
            if candidate.lifecycle_state != AgentLifecycleState.available:
                continue
            config = candidate.configuration
            if model_profile and (
                config.model_profile.provider != model_profile.provider
                or config.model_profile.model != model_profile.model
            ):
                continue
            available = set(normalize_capabilities(config.capabilities))
            matched = tuple(sorted(required & available))
            if not matched or required <= available:
                continue
            uncovered = tuple(sorted(required - available))
            matches.append(
                AgentPartialMatch(
                    registered_agent=candidate,
                    matched_capabilities=matched,
                    uncovered_capabilities=uncovered,
                    coverage_ratio=len(matched) / len(required),
                    explanation=(
                        f"Exact normalized keys cover {len(matched)} of {len(required)} "
                        f"requested capabilities; uncovered: {', '.join(uncovered)}."
                    ),
                )
            )
        return sorted(
            matches,
            key=lambda item: (
                -item.coverage_ratio,
                len(item.registered_agent.configuration.tool_ids),
                item.registered_agent.identity.agent_id,
            ),
        )

    def select_covering_team(
        self,
        requirements: list[CapabilityRequirement],
        *,
        model_profile: ModelProfile | None = None,
        max_team_size: int | None = None,
        semantic_matches: list[SemanticCapabilityMatch] | None = None,
        input_cost_per_million_usd: float | None = None,
        output_cost_per_million_usd: float | None = None,
    ) -> list[AgentCoverageSelection]:
        """Greedily cover mandatory needs using exact or explicitly scored semantic matches."""
        if max_team_size is not None and max_team_size < 0:
            raise ValueError("max_team_size must be non-negative")
        mandatory = [requirement for requirement in requirements if requirement.mandatory]
        uncovered = {item.requirement_id: item for item in mandatory}
        candidates = [
            item
            for item in self.list_registered()
            if item.lifecycle_state == AgentLifecycleState.available
            and (
                model_profile is None
                or (
                    item.configuration.model_profile.provider == model_profile.provider
                    and item.configuration.model_profile.model == model_profile.model
                )
            )
        ]
        selected: list[AgentCoverageSelection] = []
        semantic_by_pair = {
            (item.requirement_id, item.agent_id): item
            for item in semantic_matches or []
            if item.confidence >= SEMANTIC_MATCH_THRESHOLD
        }
        performance = self.repository.get_agent_performance_summaries(
            [item.identity.agent_id for item in candidates]
        )
        while uncovered and (max_team_size is None or len(selected) < max_team_size):
            options: list[tuple[RegisteredAgent, list[str]]] = []
            for candidate in candidates:
                config = candidate.configuration
                agent_keys = set(normalize_capabilities(config.capabilities))
                covered = [
                    req_id
                    for req_id, requirement in uncovered.items()
                    if (
                        requirement.capability.key in agent_keys
                        or (
                            (match := semantic_by_pair.get((req_id, candidate.identity.agent_id)))
                            is not None
                            and match.agent_capability_key in agent_keys
                        )
                    )
                    and set(requirement.required_tools) <= set(config.tool_ids)
                ]
                if covered:
                    options.append((candidate, covered))
            if not options:
                break
            chosen, covered_ids = min(
                options,
                key=lambda item: (
                    -len(item[1]),
                    -performance[item[0].identity.agent_id].reliability_score,
                    self._estimated_cost_key(
                        self._cost_estimate(
                            item[0].identity.agent_id,
                            performance[item[0].identity.agent_id],
                            input_cost_per_million_usd,
                            output_cost_per_million_usd,
                        )
                    ),
                    performance[item[0].identity.agent_id].average_duration_ms
                    if performance[item[0].identity.agent_id].average_duration_ms is not None
                    else float("inf"),
                    len(item[0].configuration.tool_ids),
                    item[0].identity.agent_id,
                ),
            )
            chosen_capability_keys = set(normalize_capabilities(chosen.configuration.capabilities))
            selected.append(
                AgentCoverageSelection(
                    registered_agent=chosen,
                    requirement_ids=tuple(sorted(covered_ids)),
                    coverage_ratio=len(covered_ids) / max(1, len(mandatory)),
                    semantic_matches=tuple(
                        semantic_by_pair[(req_id, chosen.identity.agent_id)]
                        for req_id in sorted(covered_ids)
                        if uncovered[req_id].capability.key not in chosen_capability_keys
                        and (req_id, chosen.identity.agent_id) in semantic_by_pair
                    ),
                    cost_estimate=self._cost_estimate(
                        chosen.identity.agent_id,
                        performance[chosen.identity.agent_id],
                        input_cost_per_million_usd,
                        output_cost_per_million_usd,
                    ),
                )
            )
            for req_id in covered_ids:
                uncovered.pop(req_id)
            candidates = [item for item in candidates if item.identity.agent_id != chosen.identity.agent_id]
        return selected

    def runtime_spec_for_selection(
        self,
        selection: AgentCoverageSelection,
        *,
        required_tools: list[str],
    ) -> AgentSpec:
        """Create a run-scoped spec with only the tools needed by assigned work."""
        record = selection.registered_agent
        allowed_tools = set(required_tools)
        configured_tools = set(record.configuration.tool_ids)
        if not allowed_tools <= configured_tools:
            raise ValueError("selected agent does not have all required tools")
        payload = record.configuration.model_dump(mode="python")
        payload["agent_id"] = record.identity.agent_id
        payload["identity"] = record.identity
        payload["tool_ids"] = sorted(allowed_tools)
        payload["permissions"] = [
            permission.model_dump(mode="python")
            for permission in record.configuration.permissions
            if permission.tool_id in allowed_tools
        ]
        return AgentSpec.model_validate(payload)

    @staticmethod
    def _with_identity(configuration: AgentSpec, identity: AgentIdentity) -> AgentSpec:
        payload = configuration.model_dump(mode="python")
        payload["agent_id"] = identity.agent_id
        payload["identity"] = identity
        return AgentSpec.model_validate(payload)

    @staticmethod
    def _new_agent_id() -> str:
        from uuid import uuid4

        return f"agent_{uuid4().hex[:12]}"
