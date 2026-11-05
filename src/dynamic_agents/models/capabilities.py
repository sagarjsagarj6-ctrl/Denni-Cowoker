"""Validated capability requirements and compact, versioned agent identity."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CAPABILITY_SCHEMA_VERSION = 1
SEMANTIC_MATCH_THRESHOLD = 0.84


class CapabilityModel(BaseModel):
    """Strict base for capability and identity contracts."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def normalize_capability_key(value: str) -> str:
    """Create a stable key from a human-readable capability label."""
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    normalized = re.sub(r"[^\w]+", "_", normalized, flags=re.UNICODE)
    return re.sub(r"_+", "_", normalized).strip("_")


class CapabilityDescriptor(CapabilityModel):
    """A reusable capability label and its safe descriptive summary."""

    key: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=500)

    @field_validator("key")
    @classmethod
    def normalize_key(cls, value: str) -> str:
        normalized = normalize_capability_key(value)
        if len(normalized) < 2:
            raise ValueError("capability key must contain at least two letters or numbers")
        return normalized


class CapabilityRequirement(CapabilityModel):
    """One mandatory or optional capability needed by a requested task."""

    requirement_id: str = Field(min_length=3, max_length=128)
    capability: CapabilityDescriptor
    mandatory: bool = True
    depends_on: list[str] = Field(default_factory=list, max_length=64)
    required_tools: list[str] = Field(default_factory=list, max_length=32)
    expected_outputs: list[str] = Field(default_factory=list, max_length=32)
    execution_constraints: dict[str, Any] = Field(default_factory=dict)
    verification_requirements: list[str] = Field(default_factory=list, max_length=32)

    @field_validator("requirement_id")
    @classmethod
    def normalize_requirement_id(cls, value: str) -> str:
        normalized = normalize_capability_key(value)
        if not normalized:
            raise ValueError("requirement_id must contain letters or numbers")
        return normalized

    @field_validator("depends_on")
    @classmethod
    def normalize_dependencies(cls, values: list[str]) -> list[str]:
        normalized = [normalize_capability_key(value) for value in values]
        if any(not value for value in normalized):
            raise ValueError("dependency IDs must contain letters or numbers")
        return list(dict.fromkeys(normalized))

    @field_validator("required_tools")
    @classmethod
    def normalize_tools(cls, values: list[str]) -> list[str]:
        normalized = [normalize_capability_key(value) for value in values]
        if any(not value for value in normalized):
            raise ValueError("tool requirements must contain letters or numbers")
        return list(dict.fromkeys(normalized))


class CapabilityRequirementSet(CapabilityModel):
    """Validated task requirements with unique IDs and acyclic dependencies."""

    schema_version: int = Field(default=1, ge=1)
    requirements: list[CapabilityRequirement] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def validate_requirements(self) -> CapabilityRequirementSet:
        by_id = {item.requirement_id: item for item in self.requirements}
        if len(by_id) != len(self.requirements):
            raise ValueError("requirement IDs must be unique")
        capability_keys = [item.capability.key for item in self.requirements]
        if len(set(capability_keys)) != len(capability_keys):
            raise ValueError("capability requirements must not repeat a normalized capability")

        for requirement in self.requirements:
            if requirement.requirement_id in requirement.depends_on:
                raise ValueError("a capability requirement cannot depend on itself")
            unknown = set(requirement.depends_on) - by_id.keys()
            if unknown:
                raise ValueError(f"unknown capability requirement dependencies: {sorted(unknown)}")

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(requirement_id: str) -> None:
            if requirement_id in visiting:
                raise ValueError("capability requirement dependencies must be acyclic")
            if requirement_id in visited:
                return
            visiting.add(requirement_id)
            for dependency in by_id[requirement_id].depends_on:
                visit(dependency)
            visiting.remove(requirement_id)
            visited.add(requirement_id)

        for requirement_id in by_id:
            visit(requirement_id)
        return self


class SemanticCapabilityMatch(CapabilityModel):
    """Auditable model-reranker link between one requirement and a stored skill."""

    requirement_id: str = Field(min_length=3, max_length=128)
    agent_id: str = Field(min_length=2, max_length=128)
    agent_capability_key: str = Field(min_length=2, max_length=120)
    confidence: float = Field(ge=0, le=1)

    @field_validator("requirement_id")
    @classmethod
    def normalize_requirement_id(cls, value: str) -> str:
        return normalize_capability_key(value)

    @field_validator("agent_capability_key")
    @classmethod
    def normalize_agent_capability_key(cls, value: str) -> str:
        return normalize_capability_key(value)


class SemanticCapabilityMatchSet(CapabilityModel):
    """Bounded structured response from the semantic capability reranker."""

    matches: list[SemanticCapabilityMatch] = Field(default_factory=list, max_length=256)

    @model_validator(mode="after")
    def unique_requirement_agent_pairs(self) -> SemanticCapabilityMatchSet:
        pairs = [(item.requirement_id, item.agent_id) for item in self.matches]
        if len(pairs) != len(set(pairs)):
            raise ValueError("semantic matches must not repeat a requirement and agent pair")
        return self


class CapabilityFingerprint(CapabilityModel):
    """Versioned exact-match digest; it is not a semantic similarity score."""

    schema_version: int = Field(default=CAPABILITY_SCHEMA_VERSION, ge=1)
    algorithm: Literal["sha256"] = "sha256"
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    capability_count: int = Field(ge=0)


class AgentIdentity(CapabilityModel):
    """Stable registry identity kept separate from an agent's full configuration."""

    agent_id: str = Field(min_length=2, max_length=128)
    capability_fingerprint: CapabilityFingerprint
    version: int = Field(default=1, ge=1)
    schema_version: int = Field(default=1, ge=1)
    registry_ref: str | None = Field(default=None, max_length=256)


def normalize_capabilities(
    capabilities: Iterable[str | CapabilityDescriptor],
) -> list[str]:
    """Normalize, deduplicate and sort capability keys for exact matching."""
    normalized = {
        normalize_capability_key(item.key if isinstance(item, CapabilityDescriptor) else item)
        for item in capabilities
    }
    normalized.discard("")
    return sorted(normalized)


def fingerprint_capabilities(
    capabilities: Iterable[str | CapabilityDescriptor],
) -> CapabilityFingerprint:
    """Return a deterministic SHA-256 fingerprint over canonical capability keys."""
    canonical = normalize_capabilities(capabilities)
    payload = json.dumps(
        {"schema_version": CAPABILITY_SCHEMA_VERSION, "capabilities": canonical},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return CapabilityFingerprint(
        schema_version=CAPABILITY_SCHEMA_VERSION,
        digest=hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        capability_count=len(canonical),
    )


def has_exact_capability_match(
    left: CapabilityFingerprint,
    right: CapabilityFingerprint,
    left_capabilities: Iterable[str | CapabilityDescriptor],
    right_capabilities: Iterable[str | CapabilityDescriptor],
) -> bool:
    """Compare fingerprints and canonical keys to guard against hash collisions."""
    fingerprints_equal = (
        left.schema_version == right.schema_version
        and left.algorithm == right.algorithm
        and left.capability_count == right.capability_count
        and left.digest == right.digest
    )
    return fingerprints_equal and normalize_capabilities(
        left_capabilities
    ) == normalize_capabilities(right_capabilities)
