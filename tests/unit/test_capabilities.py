import pytest
from pydantic import ValidationError

from dynamic_agents.models.capabilities import (
    AgentIdentity,
    CapabilityDescriptor,
    CapabilityFingerprint,
    CapabilityRequirement,
    CapabilityRequirementSet,
    fingerprint_capabilities,
    has_exact_capability_match,
    normalize_capabilities,
)
from dynamic_agents.models.domain import AgentSpec, ModelProfile


def make_requirement(
    requirement_id: str,
    capability: str,
    *,
    depends_on: list[str] | None = None,
) -> CapabilityRequirement:
    return CapabilityRequirement(
        requirement_id=requirement_id,
        capability=CapabilityDescriptor(key=capability),
        depends_on=depends_on or [],
    )


def test_capability_normalization_is_unicode_aware_sorted_and_deduplicated() -> None:
    capabilities = normalize_capabilities(
        [" API Debugging ", "api-debugging", "Ｆｉｌｅ Analysis"]
    )

    assert capabilities == ["api_debugging", "file_analysis"]


def test_fingerprint_is_deterministic_for_equivalent_capability_sets() -> None:
    first = fingerprint_capabilities(["Log Analysis", "API Debugging", "log_analysis"])
    second = fingerprint_capabilities(["api-debugging", "LOG ANALYSIS"])

    assert first == second
    assert first.capability_count == 2


def test_fingerprint_exact_match_checks_schema_and_canonical_keys() -> None:
    capabilities = ["log analysis", "api debugging"]
    fingerprint = fingerprint_capabilities(capabilities)
    incompatible = CapabilityFingerprint(
        schema_version=2,
        digest=fingerprint.digest,
        capability_count=fingerprint.capability_count,
    )
    collision_candidate = fingerprint_capabilities(["database diagnostics"])
    collision_candidate = collision_candidate.model_copy(
        update={"digest": fingerprint.digest, "capability_count": fingerprint.capability_count}
    )

    assert has_exact_capability_match(
        fingerprint, fingerprint, capabilities, ["API Debugging", "Log Analysis"]
    )
    assert not has_exact_capability_match(
        fingerprint, incompatible, capabilities, capabilities
    )
    assert not has_exact_capability_match(
        fingerprint, collision_candidate, capabilities, ["database diagnostics"]
    )


def test_requirement_set_accepts_dependency_order_and_normalizes_ids() -> None:
    requirements = CapabilityRequirementSet(
        requirements=[
            make_requirement("req_logs", "Log Analysis"),
            make_requirement("req_root_cause", "Root Cause Analysis", depends_on=["REQ-LOGS"]),
        ]
    )

    assert requirements.requirements[1].depends_on == ["req_logs"]


@pytest.mark.parametrize(
    "items",
    [
        [make_requirement("req_same", "Log Analysis"), make_requirement("req-same", "API Debugging")],
        [make_requirement("req_a", "Log Analysis"), make_requirement("req_b", "log-analysis")],
        [make_requirement("req_a", "Log Analysis", depends_on=["req_missing"])],
        [
            make_requirement("req_a", "Log Analysis", depends_on=["req_b"]),
            make_requirement("req_b", "API Debugging", depends_on=["req_a"]),
        ],
    ],
)
def test_requirement_set_rejects_duplicate_or_invalid_dependencies(items) -> None:
    with pytest.raises(ValidationError):
        CapabilityRequirementSet(requirements=items)


def test_agent_identity_fingerprint_must_match_agent_capabilities() -> None:
    capabilities = [CapabilityDescriptor(key="log analysis")]
    profile = ModelProfile(profile_id="test", provider="test", model="mock")
    wrong_identity = AgentIdentity(
        agent_id="agent_logs",
        capability_fingerprint=fingerprint_capabilities(["api debugging"]),
    )

    with pytest.raises(ValidationError, match="fingerprint does not match"):
        AgentSpec(
            agent_id="agent_logs",
            role="logs",
            objective="Analyze logs",
            model_profile=profile,
            system_instruction="cite evidence",
            capabilities=capabilities,
            identity=wrong_identity,
        )
