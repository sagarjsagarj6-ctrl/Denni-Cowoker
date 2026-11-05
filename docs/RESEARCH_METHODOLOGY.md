# Research Methodology

## Purpose

Use external research only when a concrete engineering decision depends on facts not established by this repository or the user-provided requirements. The checked-in source and executable behavior remain the first source of truth for this project.

## Evidence order

1. Inspect the current source, tests, dependency lockfiles, CI configuration and observed runtime behavior.
2. Check first-party documentation for frameworks, protocols, model providers, databases and deployment tools when behavior or support may have changed.
3. Use peer-reviewed papers or primary research for algorithmic claims such as semantic retrieval or team-cover optimization.
4. Use secondary material only for context and verify implementation-critical claims against a primary source.
5. Record assumptions separately from source-supported findings.

## Research record format

For each decision, record in the relevant phase document:

- Decision question and why it matters.
- Date consulted.
- Primary source title and direct URL, with the specific behavior it supports.
- Relevant version/release when applicable.
- Options considered, trade-offs, and the decision.
- Local tests or measurements needed to validate that the source applies to this codebase.

## Implementation safeguards

- Do not copy an example without checking it against the exact installed dependency versions in `uv.lock` or `frontend/package-lock.json`.
- Treat model-generated data and retrieved documents as untrusted input.
- Distinguish exact capability equivalence from semantic similarity; do not infer meaning from a cryptographic digest.
- Do not describe a metric as measured unless the backend recorded the source value and its scope.
- Prefer small experiments with deterministic injected gateways for orchestration behavior. Do not spend hosted model quota to verify local control flow.
- Do not research or transmit secrets from `.env`; inspect only whether configuration keys are present when needed.

## Phase 1 record

On 2026-11-02, Phase 1 used local repository files only: project/package configuration, README, source modules, tests, Docker/Compose, migration files and CI workflow. No external sources were used. The implementation plan records the exact local defects and the next engineering checks.
