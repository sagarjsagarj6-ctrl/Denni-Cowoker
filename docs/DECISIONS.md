# Engineering Decisions

Record architectural choices and their rationale here. Revisit an accepted decision only when evidence or a project constraint changes.

| ID | Status | Decision |
|---|---|---|
| D-001 | Accepted | Extend the existing Python/FastAPI backend and React/Vite frontend. This is an existing product, not a replacement project. |
| D-002 | Accepted | Keep Pydantic contracts as the boundary for API, plans, tasks, results and run records. New capability and event contracts should also be validated models. |
| D-003 | Accepted | Keep company ID as an explicit scope for both conversational retrieval and Dynamic-run retrieval. Never retrieve company-scoped evidence without checking that scope. |
| D-004 | Accepted | Treat uploaded documents, web results and retrieved company chunks as untrusted evidence, not as executable instructions. |
| D-005 | Accepted | UI activity must represent actual backend work. Do not use simulated stage timers or invented registry/agent metrics. |
| D-006 | Accepted | Expose safe progress summaries and operational facts, never hidden chain-of-thought, API keys, or unrestricted internal prompts. |
| D-007 | Accepted | Keep persistent reusable agent definitions and identity separate from ephemeral run instances, results and execution history. |
| D-008 | Accepted | Use deterministic versioned SHA-256 fingerprints only for exact canonical equivalence, then compare canonical capability keys to guard against collisions. Use a separate explainable retrieval score or semantic method for partial matches; a digest is not a similarity metric. |
| D-009 | Accepted | Persist typed operational events in an append-only per-run log with monotonic sequence/cursor, source provenance and allowlisted safe metadata. Keep SSE/WebSocket transport as a separate Phase 8 decision after deployment/reconnection review. |
| D-010 | Proposed | Optimize team composition for mandatory capability coverage and constraints first, then minimize team size/cost while preserving required verification. Make uncovered mandatory capabilities explicit. |
| D-011 | Accepted for current defaults | Treat CLI and Compose defaults as local development only. CORS is explicit and Compose publishes service ports on loopback. No API authentication exists; any explicit network-facing bind remains unsupported until an auth/authorization boundary and safe config operations are implemented. |
| D-012 | Pending | Decide whether SQLite remains the supported store or whether Postgres/Redis become real backends. Current production extras and Compose services are not connected to the repository. |
| D-013 | Accepted | Keep model-provider credentials in backend settings. Frontend and progress events should receive only masked/configured status, never raw credentials. |
| D-014 | Accepted | Keep external actions out of autonomous run execution. The system may analyze and prepare recommendations; consequential external action requires an explicit, separately reviewed operation. |
| D-015 | Accepted | Constrain API file inputs and knowledge-ingest roots to resolved `DATA_DIR`, including symlink resolution; keep CLI file paths operator-controlled. Do not return internal agent system instructions from any public registry, run, team or snapshot response. |
| D-016 | Accepted | Generate each live run's capability requirements as a strict model response. Reuse compatible registered specialists or construct missing specialist definitions using framework-controlled system instructions, an allowlisted tool set and server resource limits. Keep run-specific runtime instances ephemeral and the legacy signal planner out of the live orchestration path. |
| D-017 | Accepted | Prefer exact capability matches; when coverage remains, allow only bounded model-reranked semantic links at or above 0.84 confidence after validating stored capability keys, model/lifecycle status and exact tool availability. Treat scores as uncalibrated retrieval estimates and persist match provenance. Select for mandatory coverage, scope reused tools to assigned work, create specialists for uncovered requirements, and describe basic partial-key overlap as lexical only. |
| D-018 | Accepted | Persist task-result checkpoints and a hash of the request/evidence/scope used to produce them. Resume a failed run only when resubmitted input and current RAG evidence match; skip successful tasks and retry failed/incomplete work. Bound replacement agents per run, and do not add another agent on HTTP 429 when the configured model route is unchanged. |
| D-019 | Accepted | Build the task dependency view with native React/CSS layers derived from the validated DAG. Keep task links selectable and avoid a graph dependency until interaction or scale requires one. |
| D-020 | Accepted | Use Server-Sent Events for one-way run activity. Browser `Last-Event-ID` resumes the persisted cursor; cursor HTTP polling is the compatibility fallback. |
| D-021 | Accepted | The SSE route reads the existing SQLite event log in bounded batches and checks it at a fixed interval. This avoids a second event store, but is a single-process/local scale design until shared pub/sub and worker lifecycle are implemented. |
| D-022 | Accepted | A model can request only an allowlisted, assigned, permitted tool. File tools accept supplied evidence IDs; the runtime derives and type-checks the path. Bound tool requests/results and run one model follow-up only when its call budget allows. |
| D-023 | Accepted | Show only measured, provider-reported, or explicitly rate-configured estimates. Keep measured success rate distinct from the Beta(2,2)-smoothed reliability score used only as a tie-breaker in team selection. Keep provider-reported cost separate from estimates. Label registry planning duration as a phase measurement rather than database-only latency. |
| D-024 | Accepted | Demo prompts load into Dynamic mode without auto-submission. Any research demo must stop for explicit Google Search consent before making an external search request. |
| D-025 | Accepted | A task may receive only the validated outputs of its direct dependencies. Pass bounded structured result fields as untrusted data, persist a typed handoff reference, and emit sender/recipient task and agent IDs for the live topology. Do not copy complete conversation history or unrestricted prompts into the handoff log. |
| D-026 | Accepted | Dynamic runs support supervisor-led specialist teams and a single-agent option. Persist the selected mode with the run and plan, and preserve it when a completed run is resumed. |
| D-027 | Accepted | Capture provider token counts and monetary cost only when present in successful model responses. Estimate cost only when both prompt/completion token totals and explicit operator-configured model rates exist; persist the rates used and label the result as an estimate. Do not bundle or infer a changing provider price catalog. |
| D-028 | Accepted | Aggregate capability performance from actual task attempts tagged with the corresponding validated requirement keys. Label it as task success by assigned capability, not as an independent measurement of capability quality. Older history remains valid with an empty key list. |
| D-029 | Accepted | Implement pause, resume, and cancel cooperatively at task-wave boundaries. Let in-flight work finish and checkpoint before pausing or cancelling; keep the live control gate process-local, and recover paused runs as interrupted checkpoints if the owning API process exits. |
| D-030 | Accepted | Expose recent persisted runs in the workflow panel and load the selected run record from the API. Keep the list bounded to the 20 most recent runs; reconstruct timeline details from the existing event cursor rather than duplicating them in browser storage. |
| D-031 | Accepted | Use per-agent provider-reported token history and both operator-supplied rates for cost estimates. Apply estimated cost only after mandatory coverage and historical reliability ties; missing rates or token samples produce no estimate and are never treated as zero-cost evidence. |

## Change log

### 2026-11-02 — Initial architecture review

- Recorded current app structure and known gaps from local source inspection.
- No external technical sources were used in Phase 1.
- Added no orchestration code in the documentation-only Phase 1.

### 2026-11-02 — Phase 2 trust boundary and setup fixes

- Removed the Dockerfile copy of a missing `dataset/`; the app does not require bundled company/test data.
- Example workflow now uses the configured supported provider; deterministic gateways remain dependency-injected in tests.
- API file and knowledge-ingest inputs are confined to `DATA_DIR`; CORS origins are explicit; Compose binds published ports to loopback.
- Registry responses omit system instructions. Cancellation is explicitly unsupported until execution can be interrupted.
- Added frontend lint/build CI and API/settings regression tests. No auth layer was introduced, so explicit network binding is still unsupported.

### 2026-11-02 — Phase 3 capability and identity

- Added strict capability requirement contracts with unique normalized IDs, dependency validation and tool normalization.
- Exact fingerprints include schema version, algorithm, canonical key count and digest; exact comparison also compares canonical keys to avoid treating a digest as semantic similarity or accepting a collision.
- Live runs now construct temporary specialists from model-generated capabilities within server budgets. Prompt/configuration remains outside the identity fingerprint; persistent registry reuse is Phase 4.

### 2026-11-02 — Phase 4 registry and composition

- Added a SQLite registry for versioned agent identity, configuration and lifecycle state; per-run runtime instances remain separate.
- Integrated exact whole-team reuse and bounded greedy registered-agent coverage into live planning. Uncovered capabilities receive generated registered specialists; reused tool access is narrowed to assigned work.
- Added explicit normalized-key partial-match explanations and regression coverage for persistence, suspension, API prompt privacy, and live planner reuse.
- Semantic retrieval and outcome-based reliability ranking remain future work. Bounded task replacement and checkpointed recovery are implemented in Phase 5.

### 2026-11-02 — Phase 5 checkpointed recovery

- Added task-result checkpoints and bounded replacement-agent recovery. Completed task results are supplied to dependent work and are reused after a failed-run retry.
- Added a SHA-256 input/evidence/company-scope fingerprint; changed input or current RAG data is rejected before checkpoint reuse. Raw request text is not duplicated into the checkpoint.
- Stable file/web evidence IDs keep prior task citations valid across identical retries. HTTP 429 failures preserve the checkpoint and skip same-route replacement.

### 2026-11-02 — Phase 6 structured events

- Replaced the unused event schema with a strict envelope, fixed event/source vocabulary, a bounded message and allowlisted scalar metadata.
- Added an append-only SQLite event table with unique per-run sequence and cursor pagination through `GET /v1/runs/{id}/events`.
- Emitted events from actual run/stage/task/checkpoint/replacement operations and tested ordering, pagination, duplicate rejection and prompt-field redaction.
- Kept `RunProgressEvent` for existing polling clients; streaming transport remained separate work.

### 2026-11-03 — Agent execution history and reliability ranking

- Persist one safe immutable history row per actual specialist attempt, including failed attempts and replacements; keep those records separate from reusable agent configuration.
- Rank registry candidates by historical smoothed reliability only after capability coverage ties, then measured duration and tool count. Display the measured success rate separately from the ranking score.
- Expose only bounded attempt metadata through the registry history route; never return task prompts or agent instructions.

### 2026-11-03 — Semantic retrieval and public plan privacy

- Keep exact fingerprints strictly for canonical equality. Use a separate bounded structured model reranker for semantic capability candidates, accept only scores >=0.84, and persist the chosen requirement/agent/capability link for validator and UI inspection.
- Treat model confidence as an uncalibrated retrieval estimate, never as task verification. Exact tool checks, lifecycle/model compatibility, and replacement specialist creation remain authoritative.
- Strip internal agent `system_instruction` values from public run, team and snapshot payloads while preserving the safe plan details used by the workspace.
- Full test, lint, type, compile, and frontend build checks pass. In-run requirement changes, richer handoff/modes, browser testing and Docker validation remain open.

### 2026-11-03 — Phase 7 interactive workspace

- Added planning milestones for validated requirement generation, registry search, selected existing agents, generated definitions and completed team plans. Events contain bounded counts and IDs, not prompts or internal reasoning.
- Used cursor polling as a transition step to give the workspace persisted timeline reconstruction and transient-error recovery without claiming true streaming.
- Built an interactive native task graph, selectable agent/task inspectors, event filters/detail expansion, actual run metrics and result JSON export. Excluded unsupported pause/cancel controls and unrecorded values.
- Browser visual inspection was attempted but the in-app browser could not connect to the local Vite host; lint, build, backend tests and static type checks passed.

### 2026-11-03 — Phase 8 event streaming

- Chose SSE because current browser needs one-way run updates; no bidirectional channel is needed for the implemented workflow controls.
- The SSE route resumes from query cursor or `Last-Event-ID`, pages the durable log, and closes on terminal run status. Active runs are discovered by polling SQLite at 500 ms; disconnect/reconnect relies on SSE's last-event cursor.
- Kept paginated HTTP as an explicit frontend fallback and indexed-event replay as the refresh/recovery source. This implementation does not claim multi-worker pub/sub support.
- Tests cover active delivery, full replay, exclusive cursor resume, invalid cursor and unknown run handling.

### 2026-11-03 — Phase 9 measured runtime and demos

- Connected structured, bounded tool requests to the existing permissioned tool registry. File paths are resolved only from supplied evidence IDs, and calculator evaluation has explicit AST and numeric bounds.
- Recorded safe tool start/completion/failure events and added end-to-end coverage for persisted tool-call counts.
- Added three inline demos. Research waits for a Google Search approval action; the financial prompt asks the assigned calculator tool to verify figures.
- Added live elapsed and persisted task/run metrics without inventing token, cost or latency values.
- Full tests, lint/type/compile and production frontend build pass. Visual browser testing is unavailable under the current Work browser settings; Docker is not installed.

### 2026-11-03 — Structured task-result handoffs

- Deliver only direct prerequisite `TaskResult` fields to a dependent specialist, under a bounded prompt budget, and mark them as untrusted data.
- Persist a typed handoff reference and emit an `agent.handoff` event with sender, recipient, task IDs and safe counts. Keep complete outputs in existing task-result checkpoints instead of duplicating them in event metadata.
- Show persisted handoffs in the agent workspace. Registry planning duration, selectable supervisor/single-agent modes, and provider-reported usage are implemented; browser visual checks and Docker validation remain open.

### 2026-11-03 — Execution modes and provider usage

- Add a Dynamic mode selector for supervisor-led team execution or one agent covering the complete validated capability set. Persist the mode in the run and plan, including resumed runs.
- Capture response usage in the gateway's async context and persist provider token counts and explicitly reported cost.
- Add optional input/output price settings per million tokens. Persist the rates for each run and display a separate estimate only when the provider reports both prompt and completion counts.

### 2026-11-03 — Selectable execution history

- The workflow panel can select one of the 20 latest saved executions and load its safe run/team details from the API.
- Reconstruct the selected timeline from persisted run events over the existing SSE/replay path; do not store duplicate orchestration history in localStorage.
- Add an API regression test for newest-first ordering and retain the visual interaction check as pending because browser control is disabled in this environment.
