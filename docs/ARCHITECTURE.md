# Architecture

## Current architecture

```mermaid
flowchart LR
  User[User] --> UI[React workspace]
  UI -->|Chat Mode| Intake[FastAPI conversation intake]
  UI -->|Dynamic Mode| Runs[FastAPI run API]
  UI -->|poll run status| Runs
  UI -->|SSE EventSource| EventAPI[Run event API]
  UI -.->|cursor polling fallback| EventAPI
  EventAPI --> Repo
  UI --> Docs[Knowledge API]
  Intake --> RAG[Company-scoped lexical retrieval]
  Runs --> Service[OrchestrationService]
  Service --> Normalize[InputNormalizer]
  Service --> Planner[MasterPlanner]
  Planner --> Registry[Persistent AgentRegistry]
  Registry --> Repo
  Planner --> Plan[Typed TeamPlan]
  Plan --> Graph[Dependency-wave TaskGraph]
  Graph --> Runtime[AgentRuntime instances]
  Runtime --> Tools[Permission-checked ToolRegistry]
  Runtime --> Gateway[ModelGateway]
  Service --> Verify[Verification and decision synthesis]
  Service --> Repo[Repository]
  RAG --> Repo
  Repo --> DB[(SQLite)]
  UI --> Workflow[WorkflowVisualizer]
```

The diagram shows registry-backed agent selection and SSE delivery backed by the persisted event cursor. It does not imply WebSocket support or distributed event delivery.

## Agreed target architecture

The local product has two layers:

- **Framework core:** provider-independent orchestration, typed agent/task/capability contracts, registry and persistence interfaces, permissioned tools, verification, and event callbacks. Public framework entry points must not require FastAPI, browser sessions, a web frontend, or a particular deployment vendor.
- **Local web platform adapter:** HTTP contracts, local provider configuration, upload/knowledge UX, and the Dynamic workflow workspace. Local settings may be saved by the operator in `.env` or the setup flow.

The current scope is local, single-operator operation, with the API bound to loopback and no authentication. Public release is future work and will require anonymous session ownership, request-scoped BYOK, abuse limits, HTTPS, and retention controls. Those requirements must not be presented as implemented by the local architecture.

The initial supported embedding facade is `dynamic_agents.DynamicAgents`. It wraps orchestration behind a small async API, while accepting injected `ModelGateway`, `Repository`, and custom `Tool` implementations. The `web` package extra contains FastAPI/Uvicorn and upload dependencies; consumers of the framework core do not need to install or import the web API.

These are target constraints, not claims about the current implementation. The current setup endpoint persists keys in `.env`, and repository data is not yet scoped to a browser session. Do not expose the current implementation publicly before the corresponding phase and cross-session tests pass.

## Request paths

### Chat mode

`ConversationPanel` sends bounded user/assistant turns to `POST /v1/conversation/respond`. The API retrieves up to eight knowledge chunks for the supplied company ID, labels chunk citations with the same `ev_rag_<chunk_id>` scheme used by runs, and passes the context to `ConversationalIntake`. The intake returns either a conversational reply or a proposed task. In Chat mode, a task-ready response asks the user to switch to Dynamic mode instead of launching a run.

### Dynamic mode

`ConversationPanel` carries up to twelve recent turns as bounded context, then calls `POST /v1/runs` (or the resume endpoint). Dynamic mode submits `orchestration_mode=supervisor` by default, or `single_agent` when selected. Supervisor mode uses the capability team plus its reviewer; single-agent mode composes one registered or new agent that covers the full validated capability set. During execution, the browser polls `GET /v1/runs/{run_id}` roughly every 500 ms. While accepted, planning, executing, or paused, it can send text amendments to `POST /v1/runs/{run_id}/requirements`; the service queues up to eight changes per run and applies them after a task wave. The workflow panel offers pause, resume, and cancel while task execution is active. Pause and cancel take effect after the current task wave has checkpointed its results. Paused time does not consume the run execution timeout. Resume releases a paused run in the same API process. The API returns the run payload and any associated team/snapshot; the workflow panel displays persisted progress and final state.

### Orchestration service

`OrchestrationService.run` currently performs these steps:

1. Persist an accepted run and progress record.
2. Normalize user text and uploaded-path evidence.
3. Retrieve company-scoped lexical RAG chunks and add them as untrusted evidence.
4. Ask the configured model for a strict `CapabilityRequirementSet`; canonicalize and fingerprint the capabilities.
5. Reuse an exact whole-team registry match when available; otherwise greedily select a bounded set of registered agents for mandatory capability keys and required tools. Generate and register specialists for remaining requirements, scope reused tools to assigned work, map requirement dependencies into task dependencies, and validate capability/tool coverage.
6. Execute ready dependency waves using `TaskGraph` concurrency and bounded retries. A task receives only the structured results of its direct prerequisites; the runtime serializes summaries, findings, risks, recommendations, and evidence IDs under a strict prompt budget and labels them as untrusted data. Persist the handoff link and emit `agent.handoff` with sender, recipient, task IDs, timestamp, and safe counts. Checkpoint each resolved task; pause and cancel are checked at wave boundaries so in-flight tasks can finish and save results. After exhausted failure, create a new registered specialist within the reserved run-wide replacement budget unless the provider returned HTTP 429.
7. Verify outputs and synthesize a decision.
8. Persist provider-reported token/cost usage when present, save a snapshot, tear down the runtime team, and issue a one-way-hash-backed resume token.

The compatibility progress list is updated and persisted by rewriting the serialized `RunRecord`. Each active record stores its local worker PID for startup recovery; the PID is removed from public API payloads. On first API service initialization, recovery checks which recorded processes are still alive, then atomically marks stale active or paused runs failed and appends a `run.interrupted` event. Existing task results, team ID, and input fingerprint are retained so a task-execution interruption can use the normal fingerprint-checked resume route. Pause state lives in the active API process; resuming requires that same process to still own the paused run. Event messages and metadata are operational summaries, not model chain-of-thought.

### Failed-run checkpoint retry

`POST /v1/runs/{run_id}/resume` accepts a failed run that has a persisted team plan, including a stale active run marked failed during API service initialization after its owning process has exited. The caller resubmits the original text, files, company scope, conversation context and web-research evidence. A SHA-256 fingerprint over that input, normalized evidence and current company RAG chunks must match before successful task checkpoints are reused. Only successful task results are skipped; failed and incomplete tasks run again. The fingerprint is stored instead of a second copy of the raw prompt. If company documents or input changed, the API rejects reuse and preserves the checkpoint. Planning failures with no saved team remain nonresumable. Recovery uses local process IDs and SQLite, so it assumes API workers share one host and local database; distributed hosts need a lease/heartbeat design.

## Backend modules

| Module | Responsibility |
|---|---|
| `api/app.py` | FastAPI app, health/readiness, conversation, run/pause/resume/cancel, upload, knowledge, registry, config and case endpoints |
| `master/conversation.py` | Structured conversational intake and company knowledge context |
| `master/planner.py` | Model-generated task capabilities, bounded specialist plan construction, and a synchronous fixed-role compatibility planner |
| `models/capabilities.py` | Capability requirement contracts, canonical keys, schema-versioned SHA-256 fingerprints and collision-safe exact comparison |
| `agents/registry.py` | Persistent agent definitions, exact fingerprint lookup, explainable key-overlap suggestions, bounded mandatory-coverage selection, replacement versions, and legacy role labels for the compatibility planner |
| `agents/runtime.py` | One task execution through the model gateway; scoped evidence, bounded direct-dependency handoffs, and typed result |
| `tasks/graph.py` | Topological dependency waves, bounded parallelism, timeout, same-agent retries, replacement callback, successful-result reuse, and task-result checkpoints |
| `core/orchestrator.py` | Normalize, retrieve RAG evidence, plan, execute, verify, synthesize and persist |
| `core/events.py` | Strict event envelope, fixed type/source vocabulary, safe metadata allowlist and event limits |
| `core/lifecycle.py` | Builds ephemeral `Team` and runtime-state records; teardown stamps time |
| `models/domain.py` | Pydantic request, plan, agent, runtime, task, result, persisted structured handoff, run and snapshot contracts |
| `models/gateway.py` | Deterministic test gateway plus hosted model gateways, provider error handling, and optional operator-rate cost estimation |
| `persistence/db.py`, `repositories.py` | SQLite schema and record/retrieval persistence |
| `knowledge/` | Document parsing/chunking, lexical search and evidence citation helpers |
| `tools/` | Tool definitions and permission/call-budget enforcement |
| `security/` | Policy, sandbox, limits and redaction utilities; verify each utility is wired into routes/runtime before relying on it |
| `cli/main.py` | Doctor, run/resume, inspect, ingest, serve and database commands |

## Persistence

The runtime repository uses SQLite and automatically applies the idempotent schema on repository creation. It stores runs, teams, snapshots, resume token records, evaluations, knowledge chunks, and `registered_agents` with separate versioned identity metadata, configuration payload, fingerprint lookup columns, lifecycle state, and timestamps. `agent_execution_history` stores immutable safe records for each actual specialist attempt: run/task/agent IDs, outcome, assigned capability keys, elapsed time, model/tool call counts, provider-reported prompt/completion tokens and cost when available, tool failures, a safe error class, and completion time. SQL aggregates expose agent-level and capability-assigned task success rates, plus a separately smoothed agent reliability score. These capability rates describe outcomes of tasks tagged with each capability; they are not an independent quality evaluation of the capability itself. Run JSON includes the selected orchestration mode, task-result checkpoints, aggregate call/retry/replacement counts, provider response usage totals when returned, an input fingerprint, and the operator-supplied input/output rates used for any cost estimate; it does not store a second raw request copy for retries. Provider-reported cost remains separate from the optional estimate, which is computed only from provider-reported prompt/completion tokens and both configured per-million-token rates. No provider price catalog is bundled. A separate `run_events` table stores immutable event payloads with unique `(run_id, sequence)` and an ordered lookup index. `RunProgressEvent` remains nested in run JSON for compatibility. The SQL marker and minimal Alembic environment do not currently provide a complete versioned relational migration history for the active custom SQLite schema.

The configured `DATABASE_URL` is only interpreted as a local SQLite path by `Settings.database_path`; other schemes fall back to `.data/dynamic_agents.db`. Redis and Postgres in Compose are not used by `Repository`.

## Models and tools

`ModelRouter` chooses a profile by role, and a lazily constructed gateway communicates with hosted OpenRouter or Gemini models. Run providers are checked for configuration before orchestration. The deterministic gateway is designed for dependency injection in tests; `test` is not a supported user-configured provider.

Agents receive a shared normalized request, scoped evidence excerpts, and bounded structured results from only their direct prerequisite tasks. Handoff references are persisted with the run; full outputs remain in task-result checkpoints. The model may request up to four strict tool calls; `AgentRuntime` checks assignment and permission, and `ToolRegistry` enforces the call budget. File tools receive only an evidence ID; runtime resolves it to a supplied local path and verifies the extension, so the model cannot choose a filesystem path. Tool results are capped and passed to one follow-up model call only when budget remains. Calculator expressions are AST-limited and bounded by depth, exponent, finite-value, and magnitude checks. Live runs ask the configured model for capabilities, reuse exact registered agents where possible, select an explainable bounded set for mandatory coverage, and construct/register specialists for uncovered work with framework-controlled system instructions. Reused agents receive only the tools needed by their assigned requirements. Tool IDs are restricted to a fixed allowlist; unknown model-requested tools fail plan generation. Supervisor and single-agent modes are supported; the compatibility planner still uses fixed roles.

Capability fingerprints are exact-match keys, not semantic vectors. The comparison helper requires matching schema, algorithm, count, digest, and normalized capability keys. When exact retrieval leaves mandatory work, the planner sends up to 16 available, model-compatible candidates and 32 requirements to a structured model reranker. Only proposed links at or above 0.84 confidence are considered; the score is an uncalibrated retrieval estimate, never verification. The server confirms the referenced capability exists on that agent and that required tools are exactly available, stores selected requirement/agent/capability/confidence provenance in `TeamPlan`, and the plan validator enforces it. Registry selection prioritizes coverage and persisted Beta(2,2)-smoothed reliability first. Among equal-coverage, equal-reliability choices it uses a per-attempt cost estimate when provider token history and both operator rates are available, then measured duration, tool count, and ID. Unknown cost is not treated as zero. The registry API exposes observed token averages, optional estimated cost, the selection score, and the raw observed success rate; `GET /v1/agents/registry/{agent_id}/history?limit=N` returns only safe execution metadata.

## Frontend

`App.jsx` owns the selected sidebar area, Chat/Dynamic mode, active run, run progress, recent-run list, event cursor feed, health/config flags and shared company scope. `ConversationPanel.jsx` handles intake, uploads, messages and full-run status polling; built-in incident, current-research, and finance demos load into Dynamic mode, while research stops for explicit consent. `WorkflowVisualizer.jsx` renders a backend-derived team topology, dependency-depth task graph, safe agent/task inspectors, event timeline, stage view, assignment view, cross-evaluation and result/export view. Its recent-execution selector loads one of the latest 20 records through `GET /v1/runs/{id}`, then reconnects the event view to that run's persisted event log. It consumes events through SSE `EventSource`; native reconnect sends `Last-Event-ID`. Events are deduplicated by sequence, and HTTP cursor polling is activated after stream failures or when `EventSource` is unavailable. Saved runs replay from cursor zero, reconstructing the event history. Run and task metrics are computed from persisted timestamps, counters, results and planning events. `AgentsRegisterPanel.jsx` renders persisted safe agent profiles, lifecycle/version details, measured outcomes, the separate smoothed selection score, and expandable safe recent execution history. `DocumentPanel.jsx` uploads, lists and searches the scoped company knowledge store.

There is no graph visualization dependency; the team topology and dependency-depth graph use native React/CSS. Workspace status, team membership, dependencies, outputs and registry labels come from the run plan, results and events. Explanatory stage descriptions are frontend-defined. The SSE transport polls persisted SQLite event pages at a bounded interval, with browser reconnection and cursor polling fallback; it is not backed by a multi-process pub/sub system.

## API surface

- Health/readiness: `/health`, `/ready`.
- Runs: `GET /v1/runs`, `POST /v1/runs`, `GET /v1/runs/{id}`, active requirement update, pause, resume, and cancel routes.
- Run event history: `GET /v1/runs/{id}/events?after=<sequence>&limit=<1..500>` returns ordered pages and a next cursor.
- Run event stream: `GET /v1/runs/{id}/events/stream?after=<sequence>` returns persisted and newly appended events as SSE; `Last-Event-ID` resumes the exclusive cursor and `stream-end` closes terminal runs.
- Intake/research: `/v1/conversation/respond`, `/v1/research`.
- Teams/snapshots: `/v1/teams/{id}`, `/v1/snapshots/{id}`.
- Files/knowledge: `/v1/upload`, knowledge upload/ingest/documents/search.
- Registry/config/cases: `/v1/agents/registry`, `/v1/agents/registry/{agent_id}/history?limit=N`, config read/update/test, cases list/detail.

## Trust boundaries and operational limits

- No authentication middleware is implemented. CLI and Compose defaults are local-only, and CORS is restricted to configured origins. Explicit network binding still requires authentication and authorization before deployment.
- API run/resume file paths and knowledge-ingest roots are constrained to the resolved `DATA_DIR`; knowledge ingestion does not follow resolved file targets outside the chosen root. CLI local file arguments keep their existing operator-controlled behavior.
- Config returns masked key indicators, but config mutation and environment-file storage need an authorization/secrets review before network exposure.
- The registry response no longer returns system instructions. It returns safe profile descriptions, capabilities, tools and model routes.
- Uploaded and retrieved document contents are treated as untrusted context in prompts. Keep that rule when evolving prompts and event metadata.
- Event metadata keys are allowlisted scalar counts or exception class identifiers. Do not add raw prompts, document text, credentials, or unbounded model output to event payloads.
- Failed-run retry compares a hash of the resubmitted context and current retrieval results before reusing prior outputs. Keep the hash free of raw text, and never reuse a successful result when company scope or evidence changed.
- Do not add chain-of-thought to events; expose typed milestones, status, safe metadata, and bounded result summaries.
- Workspace labels for generated, reused, registered and run-scoped agents derive from explicit planning events and registry identity references. Do not infer or display missing provenance as fact.
- SSE connections poll the persisted SQLite event cursor at a bounded interval; data survives browser disconnects and is replayed from the event ID. HTTP pagination remains the client fallback. This is a single-process request stream, not a distributed worker or pub/sub service.
- Run execution is awaited in the request. Pause/resume/cancel controls are cooperative and process-local; there is no durable worker queue or cross-process control channel. If the API process stops while a run is paused, startup recovery marks it interrupted and retains its checkpoints.
