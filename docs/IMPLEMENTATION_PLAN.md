# Implementation Plan

This plan follows the requested sequence. Statuses reflect inspected code and validated work; a feature is not complete just because its UI or schema exists.

## Agreed product target

The immediate target is correct local, single-operator use. It has two deliverables:

1. **Dynamic Agents web platform** — a complete local workflow from intake and clarification through master-agent planning, capability-based agent selection/creation, task assignment and handoff, verification, and a final decision.
2. **Reusable developer framework** — an installable Python package with a stable public API, documented extension points, and examples developers can embed in their applications. The framework core should not require the web UI or FastAPI.

The user plans to make the project public in the future, but public deployment is explicitly out of current scope. Local provider-key setup in `.env` or the local Setup page is acceptable for this phase. Keep the API bound to loopback and document the no-auth limitation. Anonymous session isolation, per-request BYOK, public abuse controls, production database support, and public deployment hardening are future release requirements, not blockers to local completion.

## Completion phases and exit criteria

| Phase | Status | Exit criteria |
|---|---|---|
| A. End-to-end workflow correctness | **Partial** | Tests exercise intake, planning, agent selection/creation, dependency/handoff, tools, verification, persistence, retry/recovery, and final UI state. Every displayed status corresponds to backend state. |
| B. Extract the developer framework | **In progress** | The package exposes `DynamicAgents` from the top-level import with injectable gateways, repositories, and tools; web dependencies are optional. It supports run/resume, records, teams, snapshots, and events. Custom tools execute through bounded JSON requests. Continue with framework packaging/install checks and define any remaining extension stability requirements. |
| C. Local platform UX and validation | **Partial** | A developer can configure a local provider, run the full workflow, inspect results and recover failures; backend/frontend tests pass; browser smoke test and Docker validation are recorded when available. |
| D. Public deployment (future) | **Out of scope for local completion** | Before public release: anonymous session ownership, request-scoped BYOK, abuse controls, retention policy, HTTPS/deployment validation, and cross-session isolation tests. |

| Phase | Status | Scope and exit checks |
|---|---|---|
| 1. Inspect and document | **Complete** | Inspect existing repository and write the six persistent engineering documents. Confirm docs accurately distinguish working, partial, and missing behavior. |
| 2. Fix existing architectural defects | **Complete** | Remove the absent dataset copy, correct the example provider, confine API document paths, restrict CORS, remove prompt disclosure, make cancellation truthful, add frontend CI and regression coverage. Local/network limits and unverified Docker build are documented. |
| 3. Capability and identity | **Complete** | Add validated model-generated requirement schemas, dependency validation, canonical normalization, versioned exact fingerprints with collision checks, agent identity references, dynamic bounded specialist plans and regression tests. Semantic matching is not approximated by the hash. |
| 4. Registry and composition | **Complete with bounded semantic reranking** | Persist reusable definitions, lifecycle and attempt history; exact fingerprint lookup; model-rerank bounded compatible candidates with explicit confidence provenance; reliability-informed coverage; preserve uncovered work and enforce tool scope. |
| 5. Dynamic creation and adaptation | **Complete** | Persist safe input fingerprints and task-result checkpoints; add bounded replacement/retry; preserve successful tasks on failed-run resume; reject changed inputs; test failure, recovery and resume. |
| 6. Structured event instrumentation | **Complete** | Define typed event envelope and allowlisted safe metadata; emit from actual operations; persist ordered event history and cursor pagination; test provenance, redaction and duplicate rejection. |
| 7. Interactive agent workspace | **Complete** | Render actual team topology, clickable dependency layers, safe agent/task inspection, cursor-fed event timeline and final results; label registered/reused/run-scoped agents only where recorded. Keep unsupported operations and unmeasured values honest. |
| 8. Streaming and persistence | **Complete** | Stream the persisted event cursor over SSE; support `Last-Event-ID`, replay/history reconstruction, active event delivery, terminal close, browser native reconnect, deduplication and HTTP polling fallback. Verify replay and active streams. |
| 9. Metrics and demonstrations | **Complete** | Add directly measured runtime/task metrics; wire permissioned tools into task execution; add software troubleshooting, consent-gated research and financial-analysis demos. |
| 10. Testing, docs, validation | **Partial** | Agent-attempt history, capability-tagged outcome rates, reliability-informed selection, bounded model-based semantic retrieval, API prompt redaction, in-run requirement updates, structured agent handoffs, measured registry planning duration, selectable execution modes, provider usage, optional operator-rate cost estimates, single-host API process-crash recovery, cooperative task-wave pause/resume/cancel, and selectable prior-run history are implemented. Visual browser testing and Docker validation remain outstanding; distributed-worker event delivery is not implemented. |

Recent incremental work adds API-backed selection of prior runs and per-agent historical cost estimation based on provider-reported token counts plus explicitly configured rates. Cost affects selection only after coverage and reliability tie; unknowns remain unestimated. The frontend has compile/lint coverage, but visual browser interaction still cannot be inspected here.

## Local framework extraction slice

Added `dynamic_agents.DynamicAgents` and top-level framework contracts for Python-library installation/use (not a hosted HTTP API). The facade supports async run/resume/retry, persisted run/team/snapshot/event queries, in-run requirement updates, cooperative pause/continue/cancel, resource cleanup, and gateway/repository/tool injection. Custom tool IDs are included in planning and checked against registered tools; runtime accepts bounded JSON arguments and executes only assigned/permitted tools. FastAPI, Uvicorn, and multipart upload dependencies are isolated in the optional `web` extra; CI, Docker, Makefile, and local web-install instructions request that extra. README and `examples/embed_framework.py` show local/GitHub Python installation and embedding without calling FastAPI.

Validation on 2026-11-04: full Python suite **134 passed**; Ruff and mypy passed; frontend lint completed with six React purity warnings and frontend production build passed; framework wheel built; a fresh-process package import did not import FastAPI; wheel metadata confirmed web dependencies are conditional on the `web` extra. Docker and browser visual checks remain unavailable.

## Phase 2 outcome

Completed: removed the invalid `COPY dataset` instruction; switched the example to configured supported providers; limited API-supplied file and ingest paths to `DATA_DIR`, including symlink resolution; added explicit CORS origins and loopback-only Compose port bindings; removed system prompts from registry responses; returned HTTP 501 from unsupported cancellation; added a frontend CI job; and corrected a progress-status type error.

Docker/Compose could not be built or parsed with Docker because it is not installed in the current environment. No authentication layer was added; only local defaults are treated as supported until authentication is designed.

## Phase 3 outcome

Live orchestration now requests structured capability requirements from the configured model, validates unique IDs/dependencies/tool IDs, fingerprints canonical capability keys, groups requirements into budget-bounded temporary specialist agents, preserves dependency ordering, and validates that every requirement is assigned to an agent with the stated capabilities and tools. Each generated agent has a versioned identity that contains no prompt or model configuration. The old synchronous role planner remains for compatibility/tests, but is no longer used by `OrchestrationService.run`.

Capability fingerprints remain exact-match keys. When exact lookup leaves mandatory gaps, the async planner sends a bounded candidate/requirement set to a structured model reranker. It accepts only links at confidence >=0.84, exact registered capability keys, and exact required-tool compatibility; selected mappings are persisted as plan provenance and rechecked by the validator. The score is not calibrated truth. The deterministic greedy selector uses coverage and measured historical reliability first, then historical token-based cost estimates only among equally reliable choices when both operator rates are configured. Cost estimates are omitted when usage evidence is missing; exact tool checks remain mandatory.

## Phase 4 outcome

Reusable agent definitions, identity versions, lifecycle state and configuration are persisted separately from per-run runtime instances. Live planning reuses an exact whole-team configuration when possible; otherwise it selects a bounded greedy set of available registered agents covering mandatory capability keys and required tools. Remaining requirements are assigned to newly generated specialists, and reused agents' tools are narrowed to their assigned requirements. Lifecycle transitions and API profile privacy are regression-tested. Partial matching remains explainable normalized-key overlap, not semantic similarity.

## Phase 5 outcome

`TaskGraph` checkpoints task outcomes as attempts resolve, retries exhausted tasks with a fresh registered specialist within `MAX_AGENT_REPLACEMENTS_PER_RUN`, and passes successful upstream results to replacements. The run persists task results, model-call/retry counts, and an input fingerprint over request text, file/web/RAG evidence, company/case scope and conversation context. `POST /v1/runs/{run_id}/resume` can retry a failed run with a persisted team plan; it reuses successful tasks only when the caller resubmits matching input and current company knowledge. Evidence IDs for repeated file/web inputs are stable so citations remain valid. Rate-limited provider failures do not create a replacement on the same route. API service initialization marks runs from exited local processes as failed while preserving checkpoints; process IDs are checked for liveness and excluded from public run responses. Planning failures without a saved team remain nonresumable, and recovery requires a shared local host/database.

## Phase 6 outcome

`RunEvent` is now a strict event envelope with allowed event types/sources, per-run sequence cursor, bounded message, task/agent fields, and an allowlist of scalar operational metadata. Actual run/stage/task/checkpoint/replacement and planning operations append events to SQLite; unique `(run_id, sequence)` constraints prevent duplicate ordering. `GET /v1/runs/{id}/events` supports exclusive `after` cursor pagination. Tests verify event provenance, ordering, paging, duplicate rejection, and prompt-key rejection. Existing run progress remains for compatibility; the frontend polls both run status and event history, and SSE/WebSocket are deferred to Phase 8.

## Phase 7 outcome

`WorkflowVisualizer` now opens on an interactive workspace for Dynamic mode. It shows the Master Agent/team planner and run-scoped agents, with reuse/new/registration labels derived from planning events. Task cards are arranged into dependency-depth waves with clickable upstream relationships. Agent and task inspectors show safe model/configuration summaries, scoped tools, task status, bounded output summaries, fingerprints and event history; system instructions and credentials remain hidden. The event timeline supports run/stage versus agent/task and failure filters, and can expand safe event metadata. A results view presents the final decision, task findings, evidence references, verification and measured call/replacement counters, with a JSON export. Values not recorded by the backend are called out rather than estimated.

The frontend consumes persisted events through native `EventSource`; the server replays from `after` or `Last-Event-ID`, emits new records from an active run, and sends a terminal `stream-end`. The browser uses EventSource's reconnect cursor, merges by event sequence, and switches to cursor HTTP polling after stream failures or when EventSource is unavailable. Focused API tests cover completed-run replay, `Last-Event-ID`, cursor validation, missing runs and events added while a run is active. This SSE route polls SQLite internally; there is no process-independent pub/sub or durable run worker. Pause/resume/cancel controls act cooperatively at task-wave boundaries in the API process that owns the run. Full browser visual verification could not be completed because the in-app browser could not reach the local development server.

## Phase 8 outcome

Added `GET /v1/runs/{id}/events/stream?after=N` as an SSE view over the append-only event log. The route validates and resumes from `Last-Event-ID`, pages in bounded batches, checks disconnects, sends 15-second keep-alives, and closes after it observes a terminal run state. The frontend `EventSource` reconnects natively, uses sequence-keyed deduplication, closes on the terminal frame, and has an explicit paginated HTTP fallback with visible polling/reconnecting state. Saved runs replay from the beginning so a page refresh reconstructs history. Event stream and run state remain in SQLite; live delivery checks the database every 500 ms, so deployments with multiple API workers require a shared event notification/worker design before scaling out.

## Phase 9 outcome

`AgentRuntime` now executes strict model-requested tools only when they are assigned and permitted by the agent plan. File-tool requests accept an evidence ID, never a model-supplied path; the runtime resolves it from the normalized local evidence list and checks the file type. Calls are bounded by the per-agent plan and a four-call request cap, emit safe `tool.started`/`tool.completed`/`tool.failed` events, and pass capped results to one follow-up model call only when budget remains. The calculator now bounds expression length, AST size/depth, exponent size, numeric magnitude and finite results. A focused orchestration test verifies that a real calculator call reaches the persisted event stream and run counters.

The Conversation page has three inline demos: software incident triage, current official security research, and illustrative revenue/margin analysis. Selecting any demo switches to Dynamic mode and loads the prompt without submitting it. The research demo pauses for explicit Google Search consent before any search request. Existing chat and Dynamic flows retain their shared company-scoped RAG context.

The workspace reports live elapsed time and, from persisted run/task records and planning events, run duration, average successful-task duration, completion/failure counts, retries, replacement count, model/tool calls, capability coverage, and reused/created agent counts. The registry also stores per-agent attempt outcomes and displays observed success, capability-assigned task success rates, the separately smoothed selection reliability, duration, call counts, tool failures, and safe recent attempt metadata. Capability rates count a task outcome for each capability assigned to that task; they are not a standalone quality evaluation. Provider-reported cost is separate from an optional estimate calculated using operator-configured per-million-token input/output rates and provider-reported token counts; no bundled price table is used. Registry duration covers candidate matching, semantic reranking, and selection rather than database access alone. Hosted provider availability and quota still govern whether a real model-backed demo completes.

## Phase 10 outcome — agent execution history and reliability

Each actual specialist execution attempt is appended to `agent_execution_history`; failures, bounded replacements, and successful attempts remain distinct records. Registry selection prefers the higher historical reliability only among candidates with equal current coverage, then uses measured-token cost estimates when available, measured duration, and narrower tool access as tie-breakers. The API provides aggregate profiles and bounded safe history pages, and the agent registry UI displays measured outcome rates, historical cost estimates, and the separate smoothed ranking score. Persistence, replacement, selection, and API privacy are covered by focused tests. Browser behavior remains outstanding.

## Phase 10 semantic retrieval and API privacy

The planner now uses a separate structured model reranker for a bounded set of eligible registered agents; exact fingerprints are still used only for exact equivalence. Accepted matches require >=0.84 model confidence, an exact stored agent capability key, exact model-route/lifecycle compatibility, and exact required-tool availability. Accepted links are persisted in the team plan, revalidated by `TeamPlanValidator`, and shown with the confidence estimate in the capability view. Lower-confidence, invalid, tool-incompatible, or provider-failed matches fall back to newly generated specialists. A one-requirement team can now reuse one registered specialist without the old reserved-slot rule incorrectly excluding it. Public team and snapshot responses also strip private `system_instruction` values.

Semantic candidate scores are model estimates, not calibrated probabilities or output verification. The resolver caps one lookup at 16 candidates and 32 requirements. Explicit semantic score calibration remains open work.

## Phase 10 in-run requirement updates

Active runs accept bounded text amendments through `POST /v1/runs/{run_id}/requirements`. The conversation composer remains available while a run is accepted, planning, or executing. Amendments are queued and applied after the current task wave settles; the planner refreshes company-scoped RAG context and generates a revised plan. The task graph preserves a successful result only when its task contract, assigned agent configuration, dependency chain, and assignee still match. Changed, new, and dependency-affected tasks run again. A failed replan is reported through progress/events while the current plan continues. Queue capacity is eight amendments per active run, and completed runs reject updates.

Focused graph, API, and orchestration tests cover contract-based checkpoint preservation, changed-task reruns, active-run-only queuing, and the full orchestration path.

## Phase 10 structured task handoffs

Dependency results now reach ordinary specialist prompts as bounded structured summaries. The runtime passes only direct prerequisite results, caps summaries/findings/risks/recommendations/evidence IDs, and explicitly treats prior agent output as untrusted data. Every actual transfer appends a safe `AgentMessage` reference to the run and emits `agent.handoff` with source/recipient agents, source/receiving tasks, outcome, and bounded counts. The workspace shows persisted handoff edges in the agent topology and includes sender/recipient events in the agent inspector. Focused runtime, graph, and orchestration tests verify the input and persisted trace.

The earlier validation baseline is superseded by the final validation recorded below after the hosted-only provider update.

Registry search events also report a measured planning duration. It covers registry candidate matching, optional semantic reranking, and team selection; it is not database-only latency.

Full validation before structured handoff changes on 2026-11-03: `.venv\Scripts\python.exe -m pytest -q` — **98 tests passed**, one Starlette/httpx deprecation warning. `.venv\Scripts\ruff.exe check src tests examples`, `.venv\Scripts\mypy.exe src` (56 files), compileall, frontend lint/build, and `git diff --check` passed. No hosted provider call was made. Browser visual validation is unavailable in Work settings; Docker is not installed.

## Acceptance rules

- Each phase starts with this plan, `PROJECT_STATE.md`, the relevant architecture docs, and focused source inspection.
- Keep changes scoped and backward-compatible where practical; never reset or overwrite pre-existing working-tree changes.
- Keep the reusable framework boundary independent of FastAPI, browser state, and hosting-specific concerns; keep HTTP and local UI behavior in the platform adapter.
- Local mode may use `.env` or local Setup-page provider configuration. Never claim this is safe for anonymous public use.
- Keep the local API loopback-bound by default and state clearly that no authentication exists.
- Treat public session ownership, request-scoped BYOK, rate limiting, and retention enforcement as required future public-release criteria, not current local acceptance criteria.
- Add focused tests for new behavior and run the broader relevant suite; report exact command, pass/fail, and warnings.
- UI status must be derived from backend state. Do not synthesize progress, metrics, registry matches, or agent activity.
- Controls are shown only when their backend operation exists and has tests.
- Mark a capability complete only after a test or other concrete verification demonstrates it.

## Remaining validation limits

The local browser inventory reports that browser use is disabled in Work settings, so visual interaction with the current Vite page could not be verified. Docker is not installed, so image/Compose validation remains outstanding. The app supports hosted OpenRouter and Gemini routes. Provider quota failures such as HTTP 429 cannot be prevented by this repository, although runs preserve checkpoints and report failures safely.
