# Project State

**Reviewed:** 2026-11-03  
**Project:** Denni Coworker / Dynamic Agents  
**Branch:** `main`  
**Repository state:** Existing user changes were present before this review. Preserve them; do not reset, stash, or overwrite unrelated work.

## Agreed current target

The immediate goal is correct local, single-operator operation of both the Dynamic Agents web workflow and a reusable developer framework. The user plans public release later; public session isolation, request-scoped BYOK, rate limiting, and deployment hardening are future requirements and do not block local completion. Local provider configuration through `.env` or the local Setup page is acceptable. Keep the API on loopback because there is no authentication.

The framework's public API should be independently reusable and must not require the web UI or FastAPI. See `IMPLEMENTATION_PLAN.md` for the local completion phases and future public-release criteria.

The first framework facade is now available as `dynamic_agents.DynamicAgents`. It supports workflow execution, resume, run lookup/listing, and gateway/repository/custom-tool injection. FastAPI, Uvicorn, and multipart uploads are in the optional `web` extra.

## Local framework slice verification (2026-11-04)

- Full Python suite: **134 passed**.
- Ruff and mypy (58 source files): passed.
- Frontend lint completed with six React purity warnings in `ConversationPanel.jsx`; production build passed.
- Framework wheel built; import test confirmed the public package does not import FastAPI; wheel metadata confirmed FastAPI/Uvicorn/multipart are gated by the `web` extra.
- Docker and visual browser validation remain unavailable.

## Product intent

Users describe a business or operational problem. A conversational intake mode can clarify it; Dynamic mode submits a ready task to a bounded specialist workflow. Both modes use a shared, company-scoped knowledge base. The interface should make actual workforce selection, task execution, verification, and results understandable.

## Current stack and source map

| Area | Current implementation |
|---|---|
| Backend/API | Python 3.12+, FastAPI, Pydantic v2; application code in `src/dynamic_agents/` |
| Web UI | React 19, Vite 8, `lucide-react`; UI in `frontend/src/` |
| Model providers | Hosted OpenRouter and Google Gemini only; async HTTP gateway in `models/gateway.py` |
| Orchestration | `master/planner.py`, `agents/runtime.py`, `tasks/graph.py`, `core/orchestrator.py` |
| Persistence | Custom SQLite schema and repository in `persistence/`; run, team, snapshot, token, evaluation, knowledge, registered-agent, and capability-tagged agent-attempt records |
| Knowledge | Company-scoped lexical retrieval and file chunking in `knowledge/` |
| CLI | Typer commands in `cli/main.py` |
| Tests | Python unit, integration and one end-to-end injected-gateway test under `tests/` |
| Deployment | Dockerfile, Docker Compose, SQL marker file, minimal Alembic environment, Python and frontend GitHub Actions jobs |

The `.env` file exists locally and was not read during this inspection. Keep it private. `README.md` is the current installation and run guide.

## Implemented behavior

- Chat mode calls the conversational intake endpoint. Dynamic mode opens the workflow panel and can run clarified requests.
- Both modes and the document panel currently use the shared `Apex-Mobility` company scope (the UI allows changing it).
- Conversation intake and run execution retrieve company-scoped RAG chunks; run evidence uses stable `ev_rag_<chunk_id>` references. Recent chat context is passed to dynamic planning and execution.
- A run can normalize files, generate structured capability requirements, execute either one capable agent or a supervisor-led specialist team, run dependency waves with bounded concurrency/retries, verify task results, synthesize a decision, persist provider-reported usage when available, save a snapshot, and issue a resume token.
- Specialist tasks can request assigned/permitted tools using strict typed requests. The runtime derives file paths only from supplied evidence IDs, enforces type and tool budgets, records safe tool events, and sends bounded results to a follow-up model call within the agent call budget. Calculator input has expression, AST, exponent, nesting, finite-number, and magnitude bounds.
- New run planning asks the configured model for a validated capability requirement set, fingerprints the canonical requirements, and builds temporary capability specialists within agent/task budgets. Requirement dependencies map to task dependencies; all requested capabilities remain represented when several are grouped under a bounded team.
- Agent specs can carry a separate versioned `AgentIdentity` reference and normalized capability descriptors. SHA-256 fingerprints support exact matching only; comparison also checks canonical keys, schema, algorithm and capability count to guard against hash collisions. When exact lookup leaves mandatory gaps, a separate bounded model reranker evaluates up to 16 compatible registered agents against up to 32 requirements. Only scores >=0.84 with a valid registered capability key and exact required-tool access are accepted; this is an uncalibrated retrieval estimate, not verification.
- Reusable agent configurations and lifecycle state persist in a dedicated SQLite `registered_agents` table; identity metadata is separate from each configuration, and run-specific runtime IDs remain ephemeral. Compatible exact definitions are reused; changed tool/model configuration gets a new identity version.
- Live planning first tries an exact whole-team match, then greedily selects a bounded set of registered agents for mandatory capabilities using exact keys or explicitly recorded semantic matches, always with exact required-tool coverage. Remaining capabilities are grouped into new bounded specialists and registered. Reused specialists receive only the tools needed for their assigned requirements; the plan validator checks semantic matches against the referenced stored capability and task assignment.
- Partial-match suggestions list exact normalized-key overlap and uncovered keys. Those suggestions are lexical overlap, not semantic similarity. The separate model reranker must score at least 0.84; the referenced capability must exist on the agent and required tools are still checked exactly. Lifecycle state changes persist and suspended/disabled definitions are excluded. Each actual specialist attempt records safe provider token usage when returned. Team selection preserves coverage and reliability priority, then uses a historical cost estimate derived from those tokens and configured operator rates only as a tie-breaker; missing token/rate data is reported as unavailable.
- A failed run checkpoints task results and a SHA-256 input fingerprint; `POST /v1/runs/{run_id}/resume` can retry it with the same request, file/web evidence, conversation context, company scope and current RAG results. Already successful tasks are reused, failed/incomplete tasks are retried, and changed input is rejected without dropping the checkpoint. Evidence IDs for repeated file and web inputs are stable.
- Retries can use a fresh persisted specialist within `MAX_AGENT_REPLACEMENTS_PER_RUN` (default 1); planning reserves agent slots for this budget. HTTP 429 provider failures do not create replacement definitions on the same route. The next API service initialization checks active-run owner PIDs and atomically marks runs from exited local processes as failed, preserving the checkpoint and appending a recovery event.
- Actual run, stage, task, checkpoint, replacement, capability generation, registry search, agent retrieval/creation and team composition operations append typed `RunEvent` records with source provenance, an ordered per-run sequence, bounded messages and allowlisted scalar metadata. `GET /v1/runs/{run_id}/events?after=N&limit=M` provides cursor pagination, and `/events/stream` provides SSE replay/live delivery with `Last-Event-ID` reconnect.
- The Dynamic workspace shows the backend-returned team, agent origin where recorded, selectable safe agent details, dependency-depth task graph, task inspector, filtered expandable event timeline, final decision and task outputs. It reports actual elapsed/task durations, calls, retries, failures, coverage, replacements, and registry reuse/creation events. Result export downloads a JSON summary. It does not show model instructions or credentials.
- Three built-in inline demos load into Dynamic mode: software log triage, official current security research, and illustrative financial calculations. The research demo requires an explicit Google Search consent action before sending a search.
- Browser `EventSource` reconnects from the last delivered sequence, deduplicates by sequence, and falls back to the cursor-paginated API after a stream failure. The SSE route checks persisted SQLite events every 500 ms; this is not process-independent pub/sub.
- Provider errors are surfaced through the API. Resume tokens are opaque and the repository stores their hashes.
- CLI commands include `doctor`, `run`, `resume`, inspect commands, knowledge ingestion, serve, and database upgrade.
- API uploads are written under `DATA_DIR`; API run/resume paths and knowledge-ingest roots are resolved and confined to that directory, including symlink resolution. The CLI's explicit local file inputs remain available.
- CORS is restricted to explicitly configured origins (`CORS_ALLOWED_ORIGINS`); the default allows the two local Vite origins and does not allow credentialed requests. Compose service ports bind to loopback.
- The agent catalogue returns role profiles and model routes without returning system instructions. Public team and snapshot responses also strip agent system instructions. Its UI describes registry entries as profiles rather than claiming they are live or ready agents.
- Docker no longer copies the absent `dataset/` directory. The example uses the configured supported provider and fails with a setup hint if it is not configured.
- Active task execution supports cooperative pause, resume, and cancel controls at task-wave boundaries; actions are process-local and completed wave results are checkpointed first.
- Failed run cards expose **Retry Failed Tasks** when the original request context is still present in the active page session. Retry replaces the existing card and uses the fingerprint-checked resume endpoint; context is not saved to browser history.
- Progress event status values are typed against the four supported event states, resolving a mypy failure found during Phase 2.

## Partial or missing capabilities

| Capability | Observed status |
|---|---|
| Requirement analysis | Live run path uses model-generated validated capability requirements; synchronous compatibility planner still uses fixed keyword signals |
| Agent identity | Versioned `AgentIdentity` is persisted separately from configuration; exact SHA-256 fingerprinting guards against hash collisions by comparing canonical keys |
| Agent registry | SQLite registry persists reusable definitions, lifecycle and per-attempt history. API exposes safe profiles, measured outcomes and bounded safe history without system instructions |
| Team composition | Live planner reuses exact whole-team matches or a greedy bounded set covering mandatory keys through exact or >=0.84 model-reranked semantic links with exact tool checks; equal-coverage/equal-reliability candidates use measured-token cost estimates when available; remaining work is assigned to generated specialists |
| Dynamic agent generation | Missing specialists are generated with framework-controlled prompts and tool limits, registered, then reused when compatible. Failed tasks can receive a bounded registered replacement; local process-crash recovery marks interrupted runs failed and preserves resumable task checkpoints |
| Mid-run requirement changes | Bounded text amendments queue during active runs and replan at safe task-wave boundaries; completed work is preserved only when its contract and dependencies remain valid |
| Agent communication and orchestration modes | Dependency-based sequential/parallel task execution, persisted direct-dependency handoffs, supervisor-led teams, and selectable single-agent mode are implemented |
| Lifecycle/performance | Lifecycle state persists and suspended/disabled agents are excluded. Immutable per-attempt history and aggregate outcomes are persisted; higher-scoring equal-coverage candidates are preferred. The Beta(2,2)-smoothed selection score is separate from measured success rate |
| Recovery | Task graph checkpoints task outcomes, retries with a run-bounded registered replacement, and failed runs resume from successful results only when the submitted input fingerprint matches. On service initialization, active runs owned by exited local processes are marked failed and retain their checkpoints. Planning failures without a saved team remain nonresumable; distributed-host recovery is unsupported |
| Events | Typed append-only `RunEvent` is wired to run/stage/task/checkpoint/replacement operations and persisted with unique per-run sequence. Metadata is allowlisted and events carry source provenance. `RunProgressEvent` remains for compatibility |
| Streaming/reconnect | SSE replays and follows the persisted cursor; `Last-Event-ID` resumes after disconnect. HTTP cursor pagination is a client fallback. Current stream checks SQLite every 500 ms and does not provide multi-worker pub/sub |
| Execution history | Backend lists runs newest-first; the workspace restores the latest run and lets the user select any of the 20 most recent runs to load its team, results, and persisted event timeline. |
| Interactive workspace | Interactive team and dependency views, safe agent/task inspector, persisted event timeline, final results, task-wave pause/resume/cancel controls, in-session failed-run retry, and prior-run selection are implemented. |
| Tool execution | Runtime calls the existing calculator and file-analysis tools after checking assignment, permission, supplied evidence ID, suffix, and resource budgets. Tool results/events are bounded and included in task metrics. |
| Pause/cancel | Pause, resume, and cancel take effect at task-wave boundaries after resolved tasks are checkpointed. Controls require the same API process that owns the active run; a process restart recovers paused runs as failed checkpoints. |
| Metrics | UI reports run/task duration, success/failure/retries, run and agent model/tool calls, tool failures, replacement count, requirement coverage, reused/created agents, agent and capability-assigned task outcome rates, smoothed selection score, measured registry planning duration, provider-reported usage, per-agent historical token-based cost estimates, and a separately labeled run cost estimate when provider token counts and explicit operator rates are available. Capability rates reflect tagged task outcomes, not independent quality evaluations. No bundled price catalog is used |
| Authentication | No API authentication/authorization dependency is implemented. CLI defaults and Compose port publishing are local-only; explicitly binding the API to a network interface still requires an authenticated deployment boundary |
| File boundary | API run/resume files and knowledge-ingest directories are confined to `DATA_DIR`; knowledge ingestion skips symlink targets outside the selected root. CLI local file inputs are intentionally unrestricted |
| Agent prompt privacy | Registry responses omit `system_instruction`; capabilities and approved role descriptions remain visible |
| Cancellation | Cooperative cancellation is supported during task execution. Requests during planning or verification are rejected; in-flight task waves finish before cancellation is recorded. |
| Containers/CI | The missing dataset copy was removed. Docker Compose defines Redis/Postgres, but the active repository implementation is SQLite. Docker is not installed in the current environment, so image and Compose validation remain outstanding |
| Example | The example uses configured OpenRouter or Gemini settings; hosted credentials/provider availability are still required to execute it |

## Validation evidence

Phase 6 validation performed on 2026-11-02:

- `.venv\Scripts\pytest.exe`: **81 passed**, one Starlette/httpx deprecation warning. The tests inject deterministic gateways or mocks; no hosted model requests were made.
- Focused task graph/registry/planner/settings/orchestration/API recovery tests: **21 passed**, one Starlette/httpx deprecation warning.
- Focused event/API/orchestration tests: **8 passed**, one Starlette/httpx deprecation warning.
- `.venv\Scripts\ruff.exe check src tests examples`: passed.
- `.venv\Scripts\mypy.exe src`: passed, 56 source files.
- `.venv\Scripts\python.exe -m compileall -q src examples`: passed.
- In `frontend/`, `npm run lint` and `npm run build`: passed.
- `git diff --check`: passed; Git emitted only line-ending conversion warnings for working-tree files.
- Docker/Compose check was not run because the Docker executable is unavailable. `uv run` could not query the interpreter cache in this sandbox; the existing project virtual environment was used directly.

Phase 7 validation performed on 2026-11-03:

- `.venv\Scripts\pytest.exe -q`: **82 passed**, one Starlette/httpx deprecation warning. Tests use deterministic or mocked gateways; no hosted model calls were made. The full suite required the approved Windows asyncio socket permission.
- `.venv\Scripts\ruff.exe check src tests examples`, `.venv\Scripts\mypy.exe src` (56 files), and `python -m compileall -q src examples`: passed.
- In `frontend/`, `npm run lint` and `npm run build`: passed.
- Focused test `tests/integration/test_orchestration.py::test_orchestration_reuses_persisted_exact_capability_agents` verifies generated-agent and reused-agent event records.
- `git diff --check`: passed with Git line-ending conversion warnings only. Browser visual verification was attempted, but the in-app browser could not reach the local Vite host; frontend lint/build succeeded.

Phase 8 focused validation performed on 2026-11-03:

- `.venv\Scripts\pytest.exe -q tests/integration/test_api.py tests/integration/test_orchestration.py tests/unit/test_events.py`: **30 passed**, one Starlette/httpx deprecation warning.
- Focused SSE tests verify full replay, unique increasing sequences, `Last-Event-ID` resume, invalid cursor handling, 404 for missing runs, and event delivery while a run is active.
- Ruff, mypy (56 files), compileall, frontend lint and production build passed after Phase 8 changes. Full-suite final counts are recorded below after completion.
- Final `.venv\Scripts\pytest.exe -q`: **84 passed**, one Starlette/httpx deprecation warning. Ruff, mypy, compileall, frontend lint/build and `git diff --check` all passed on the final Phase 8 tree.

Phase 9 validation performed on 2026-11-03:

- `.venv\Scripts\python.exe -m pytest -q -rA`: **92 collected and passed**, one Starlette/httpx deprecation warning. The run used injected/mocked model gateways; no hosted model request was made. Windows asyncio required the approved local socket permission.
- Focused tool runtime, calculator, and orchestration-event checks before the final budget guard: **6 passed**; the final suite also covers the new model-call budget regression.
- `.venv\Scripts\ruff.exe check src tests examples`, `.venv\Scripts\mypy.exe src` (56 source files), `.venv\Scripts\python.exe -m compileall -q src tests examples`, frontend `npm run lint`, and `npm run build`: passed.
- `git diff --check`: passed with line-ending conversion warnings only.
- Visual browser inspection was not available because Work settings disable local browser access. Docker/Compose validation remains unavailable because Docker is not installed.

These checks do not establish a Docker image build, deployment/authentication behavior on a network-facing host, or browser interaction across every screen.

## Phase 1 inspection record

Inspected the root layout, README and package configuration, source module inventory, model and orchestration paths, API routes, persistence schema/repository, knowledge retrieval, security helpers, CLI, frontend workspace components, tests, examples, deployment files and CI workflow. No `AGENTS.md` or pre-existing `docs/` directory was found in the project root or inspected module trees. No external documentation was consulted during this phase.

Files added in Phase 1: `docs/PROJECT_STATE.md`, `docs/ARCHITECTURE.md`, `docs/IMPLEMENTATION_PLAN.md`, `docs/DECISIONS.md`, `docs/AGENT_HANDOFF.md`, `docs/RESEARCH_METHODOLOGY.md`, plus a README link to the engineering docs.

## Phase 2 through 6 changes

Updated files in this phase: `.env.example`, `.github/workflows/ci.yml`, `Dockerfile`, `README.md`, `docker-compose.yml`, `examples/run_workflow_example.py`, `frontend/src/components/AgentsRegisterPanel.jsx`, `src/dynamic_agents/api/app.py`, `src/dynamic_agents/config/settings.py`, `src/dynamic_agents/core/orchestrator.py`, `src/dynamic_agents/knowledge/ingestion.py`, `tests/integration/test_api.py`, and `tests/unit/test_settings.py`.

Phase 3 added `src/dynamic_agents/models/capabilities.py`, capability/identity fields in `models/domain.py`, model-generated requirement analysis and bounded specialist planning in `master/planner.py`, dynamic plan invocation in `core/orchestrator.py`, capability coverage validation in `master/policies.py`, deterministic test-gateway support, and capability/planner regression tests.

Phase 4 added persisted agent definitions and lifecycle state in `persistence/db.py` and `persistence/repositories.py`, exact and explainable coverage selection in `agents/registry.py`, bounded registered-team reuse in live planning, API/UI registry updates, and unit/integration tests. It does not yet record performance history.

Phase 5 added bounded replacement registration, run-scoped task result checkpoints and model/retry counters, stable evidence IDs, fingerprint-guarded failed-run resume, API retry handling, and regression tests that preserve successful work and reject changed input. A later recovery slice marks runs owned by exited local API processes failed, retains their checkpoints, and appends a `run.interrupted` event.

Phase 6 added the strict event envelope, safe metadata allowlist, append-only SQLite event table/index, backend provenance emission, and cursor-pagination API. Phase 7 added the interactive team/task workspace and real planning telemetry. Phase 8 adds SSE over the persisted cursor with native reconnect and a paginated HTTP fallback. Multi-worker pub/sub remains unimplemented.

Phase 7 updated `frontend/src/App.jsx`, `frontend/src/api/client.js`, `frontend/src/components/WorkflowVisualizer.jsx`, `frontend/src/index.css`, `src/dynamic_agents/core/events.py`, `src/dynamic_agents/core/orchestrator.py`, `src/dynamic_agents/master/planner.py`, and event/orchestration tests. The task graph and agent status derive from plan, event and result data; unsupported controls and unrecorded metrics are not shown as working values.

Phase 8 updated `src/dynamic_agents/api/app.py`, `frontend/src/api/client.js`, `frontend/src/App.jsx`, `frontend/src/components/WorkflowVisualizer.jsx`, `frontend/src/index.css`, `src/dynamic_agents/core/events.py`, `src/dynamic_agents/master/planner.py`, `tests/integration/test_api.py`, and registry/orchestration assertions. It implements SSE event replay and active delivery, `Last-Event-ID` cursor recovery, visible fallback state, and registry search diagnostics for exact/partial coverage plus lifecycle/model/tool/capability exclusions.

Phase 9 updated `README.md`, `docs/ARCHITECTURE.md`, `docs/PROJECT_STATE.md`, `docs/IMPLEMENTATION_PLAN.md`, `docs/DECISIONS.md`, `docs/AGENT_HANDOFF.md`, `frontend/src/components/ConversationPanel.jsx`, `frontend/src/components/WorkflowVisualizer.jsx`, `src/dynamic_agents/agents/runtime.py`, `src/dynamic_agents/core/events.py`, `src/dynamic_agents/core/orchestrator.py`, `src/dynamic_agents/tools/builtin/tools.py`, `tests/unit/test_runtime.py`, `tests/unit/test_tools.py`, and `tests/integration/test_orchestration.py`. It adds real permissioned tool execution, safe tool events, bounded calculator handling, three demos, and measured metrics.

## Remaining validation and limitations

Phases 1–10 include persisted agent-attempt history, capability outcome rates, reliability-informed selection, bounded model-based semantic retrieval, public API prompt redaction, queued in-run requirement updates, structured dependency-result handoffs with persistent traces, measured registry planning duration, selectable single-agent/supervisor execution, provider-reported usage, operator-rate cost estimates, local process-crash recovery, and cooperative task-wave pause/resume/cancel. Still open: browser visual validation and Docker/Compose validation.

The Setup panel, settings, API configuration, gateway, `.env.example`, and README now expose hosted OpenRouter and Google Gemini only. Old Ollama environment variables are ignored, and API configuration rejects `ollama`. A JSON repair request now preserves provider HTTP 429 errors so the API can report the rate limit clearly. Optional run cost estimates use frozen operator rates and provider-reported token counts; agent attempt history now associates outcomes with the capabilities on each task and the registry UI shows measured task success rates by capability. API service initialization marks runs owned by exited local worker processes failed and recoverable by the existing resume endpoint; still-live workers are left alone, recovery status/event writes are atomic, and worker PIDs are omitted from API responses.

Before the run-control change, local validation on 2026-11-03 reported `.venv\Scripts\python.exe -m pytest -ra` — **117 passed**. After adding cooperative run controls, **17 focused tests passed**; the **full 127-test suite also passed** using a temporary, command-line-only socket-free selector harness. The default Windows event loop still blocks before tests start while Python creates its local socket pair; the harness bypasses that OS operation and polls the empty selector, so it does not validate native Windows socket wakeups. Ruff, mypy (56 files), compileall (including tests), frontend lint/build, and `git diff --check` passed. No hosted model request was made. Browser visual checking is unavailable in Work settings, and Docker is not installed.

After the retry button addition, frontend lint and production build both passed. Lint reports six React purity warnings around timestamp rendering in `ConversationPanel.jsx`; the retry flow has no browser interaction test, and its preserved request context is in-memory only.

The history selector was added to the workflow panel and is backed by `GET /v1/runs` and `GET /v1/runs/{run_id}`. Selecting a record restores its run, team, and event feed; browser visual interaction remains unverified because browser access is disabled in this environment.

The new `test_api_lists_recent_executions_newest_first` and existing `test_api_run_and_resume` both passed in a focused run using the command-line-only Windows selector workaround. Frontend lint and production build pass after the selector change. The browser control tool confirms local browser use is disabled in Work settings.

Per-agent execution history now stores provider prompt/completion tokens and reported cost when present. The registry estimates historical average attempt cost only from measured tokens and both configured operator rates, and uses it as a tie-breaker after coverage and reliability. `test_team_composition_uses_measured_cost_after_coverage_and_reliability`, the operator-rate orchestration test, registry API cost test, and legacy history migration test passed in the focused validation run.

After these changes, the full **130-test suite passed** under the command-line-only Windows selector workaround; Ruff, mypy (56 files), compileall, frontend lint/build, and `git diff --check` also passed. Six existing React purity warnings remain in chat timestamp construction. Attempted local HTTP smoke checks of Vite (`127.0.0.1:5173`) and FastAPI (`127.0.0.1:8000`) were denied by the environment's socket permissions; browser control is disabled and Docker is unavailable. Generated `.data/pytest-tmp` and `.data/pytest-semantic-temp` test databases were removed; `.data/dynamic_agents.db` and other app data were preserved.
