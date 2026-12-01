# Dynamic Agents

Dynamic Agents is a conversational workspace for engineering and operational change reviews. Its online intake agent answers questions and asks for missing details before it starts a temporary, policy-checked team of specialists. The team analyzes the request and uploaded company documents, checks its findings, and returns a structured decision with evidence references. A completed run can be continued with its resume token.

The web app uses hosted OpenRouter or Google Gemini models for conversation and task processing. Configure a provider and API key in **Setup & API Keys** before using the chat. The project does not include company source documents; upload your own documents or submit a text-only request.

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/) for Python dependencies and commands
- Node.js 20.19 or newer (or 22.12 or newer) and npm for the web interface
- Docker Compose is optional

## Install

From the project root, install the Python application and development tools:

```powershell
uv sync --extra dev --extra web
```

The reusable framework can be installed without the web server or frontend using `uv sync`. The `web` extra adds FastAPI, Uvicorn, and multipart upload support.

Create the local environment file if you do not already have one:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

The example configuration selects OpenRouter. Set the key for your selected hosted provider before chatting or starting a review. Keep `.env` private and do not commit API keys.

Install optional Python dependency groups when you need their integrations:

```powershell
uv sync --extra dev --extra web --extra documents
```

The `web` group includes PDF parsing for the document-upload screen. The optional `documents` group adds DOCX parsing. The `production` group adds optional infrastructure integrations.

Install the web interface dependencies in a second terminal:

```powershell
Set-Location frontend
npm ci
```

The Company Documents page includes a fictional PDF you can download and upload to try the knowledge search. After upload, try searching for `sensor cutoff temperature` or `supplier lead time`. The sample contains synthetic data only.

## Configure a model provider

You can set provider values in `.env` or use the **Setup & API Keys** page in the web interface to choose **OpenRouter** or **Google Gemini**.

### OpenRouter (cloud)

```dotenv
MODEL_PROVIDER=openrouter
OPENROUTER_API_KEY=your-key
OPENROUTER_MODEL=google/gemma-4-31b-it:free
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
```

The default model `google/gemma-4-31b-it:free` is a free-tier model — no credit card needed. Free models are limited to 20 requests/minute and 50 requests/day (1,000/day after a one-time $10 top-up).

### Google Gemini (cloud)

Create an API key in [Google AI Studio](https://aistudio.google.com/app/apikey), then configure it:

```dotenv
MODEL_PROVIDER=gemini
GOOGLE_API_KEY=your-key
GOOGLE_MODEL=gemini-3.5-flash-lite
```

The app uses Google's OpenAI-compatible Gemini endpoint. Gemini API quotas and pricing depend on the model and your account; check Google AI Studio before relying on a particular free quota.

For requests needing current information, Denni asks before using web search. With OpenRouter selected, the app uses the free DDGS metasearch library (Bing, with DuckDuckGo as a fallback; no separate search API key) and asks the configured model to summarize the returned snippets with citations. With Google Gemini selected, it uses Gemini's Google Search grounding. Search availability and free-model quotas are controlled by their providers; free access is not guaranteed. Approval applies to the current browser session; search results are shown with source links and included as untrusted research evidence for the multi-agent analysis. Conversation history is stored in this browser and can be removed with **Clear history**. The Agents Register includes **Clear registry**, which removes registered agent definitions and their execution/performance history without deleting runs, documents, or settings. Agents can prepare plans and drafts, but external actions still need your confirmation.

The setup page tests the selected hosted-provider credentials. Without a valid API key, the app remains available for setup and health checks but cannot generate chat replies or run a review.

## Run the backend

From the project root, check the local configuration and start the API:

```powershell
uv run dynamic-agents doctor
uv run dynamic-agents serve
```

The API listens at `http://127.0.0.1:8000`. Open `http://127.0.0.1:8000/docs` for the API reference.

Operational events are available through `GET /v1/runs/{run_id}/events?after=<sequence>&limit=<n>` with an exclusive cursor (`limit` 1–500), and through `GET /v1/runs/{run_id}/events/stream?after=<sequence>` as Server-Sent Events. The stream honors `Last-Event-ID`, replays saved history, sends new events while a run is active, and closes with a `stream-end` event after completion or failure. The Dynamic workspace reconnects from the last event ID, deduplicates by sequence, and falls back to paginated HTTP polling if SSE is unavailable. The current SSE route checks SQLite every 500 ms and is intended for the single-process local deployment; it does not use cross-worker pub/sub.

The API currently has no authentication. Keep it on the local machine; do not bind it to a public or shared network. `CORS_ALLOWED_ORIGINS` defaults to the local Vite development origins and can be set explicitly in `.env` when using a different local UI origin.

Task replacement is bounded by `MAX_AGENT_REPLACEMENTS_PER_RUN` (default `1`; set it to `0` to disable replacement agents). A failed run with a saved team plan can be retried through `POST /v1/runs/{run_id}/resume` by resubmitting the same request, files, conversation context and company scope. Successful tasks are reused only when the request and current company knowledge match the saved fingerprint; changed input is rejected. HTTP 429 provider failures keep the checkpoint and do not generate a new agent on the same model route.

In the conversation, **Retry Failed Tasks** appears on eligible failed runs while the original request context is available in the current page session. It resubmits that context to the fingerprint-checked resume endpoint and replaces the old run card with the updated result. The retry context is deliberately not saved to browser history, so after a page reload use the API resume endpoint with the original matching input.

If the API process exits during a run, the next API service initialization checks recorded local process IDs and marks runs from exited processes as failed while preserving their checkpoints. Runs with a saved plan can then use the same fingerprint-checked resume route. This recovery assumes API processes share one host and SQLite database.

While a Dynamic run is executing, the workflow panel offers **Pause**, **Resume**, and **Cancel**. Pause and cancel take effect at a task-wave boundary after completed task results have been checkpointed. Paused time does not consume the run execution timeout. Resume continues a paused run in the same API process. If that process exits while paused, startup recovery marks the run interrupted and preserves retryable checkpoints.

The workflow panel also lets you select any of the 20 most recent saved executions. Selecting one reloads its run record, team plan, results, and persisted event timeline from the API.

Registry reuse uses historical provider-reported per-agent token averages as an estimated task cost only when both input and output rates are configured. Cost breaks ties only after capability coverage and reliability; missing usage or rates produce no estimate. These are planning estimates, not provider quotes.

You can also submit a request from the command line:

```powershell
uv run dynamic-agents run "Review this operational change and identify risks and required validation."
```

Run `uv run dynamic-agents --help` to see all CLI commands.

## Embed the framework

After this repository has been pushed and is accessible to the developer, they can install the framework directly from GitHub with Python's package installer (Python 3.12+):

```powershell
py -m pip install "git+https://github.com/sagarjsagarj6-ctrl/Denni-Cowoker.git"
```

Or, from a local clone, run `py -m pip install .`. The framework can run without the FastAPI web server. The same repository can also be installed from Python with `uv add git+https://github.com/sagarjsagarj6-ctrl/Denni-Cowoker.git`.

The Python framework accepts `Settings` and optional gateway, repository, and custom tools:

```python
import asyncio

from dynamic_agents import DynamicAgents, Settings


async def main():
    async with DynamicAgents(Settings()) as framework:
        run, resume_token = await framework.run(
            "Review an operational change and identify risks."
        )
        print(run.status.value)
        print(run.decision.outcome if run.decision else "unavailable")


asyncio.run(main())
```

`DynamicAgents.run()` returns the persisted `RunRecord` and its resume token. The same object exposes run/team/snapshot/event queries, `resume()`, `retry_failed_run()`, `update_run_requirements()`, and pause/continue/cancel controls. Run controls apply cooperatively at task-wave boundaries. Supply optional web research evidence to `run()` and resume methods as structured `web_research` data. Implement the exported `ModelGateway` protocol to provide a custom model backend, inject a `Repository` for persistence, or pass exported `Tool` implementations through `tools`; registered tools are exposed to planning and checked during execution. Custom tool requests are JSON-bounded and still require explicit team assignment and permission. See [`examples/embed_framework.py`](examples/embed_framework.py). Install the web extra only when using the included local API/UI.

## Run the web interface

In another terminal:

```powershell
Set-Location frontend
npm run dev
```

Open the local URL printed by Vite, usually `http://localhost:5173`. The Vite development server forwards API requests to the backend on port 8000.

## Try the built-in demos

On the Conversation page, select one of the built-in **Quick Cases** to load its prompt into Dynamic mode, then press **Send**:

- **Software incident** reviews an inline service log and recommends diagnostic checks. It does not edit or deploy code.
- **Current security research** asks for current Python support and security information. The app displays a consent step before it calls Google Search and shows the returned source links.
- **Revenue and margin** analyzes small illustrative monthly figures and asks the assigned specialist to verify the arithmetic with the calculator tool.

Chat mode and Dynamic mode continue to use the same selected company knowledge scope. Dynamic mode opens the live workflow panel and lets you select a supervisor-led specialist team or one agent for the full validated capability set. Both modes can use the shared RAG context. Team selection first checks exact capability fingerprints, then can reuse a compatible registered agent through a bounded model-based semantic match (minimum score 0.84) while still enforcing exact tool permissions. Match provenance is shown in the workspace, and the registry stores measured attempt history to guide equal-coverage selections. Provider-reported cost and an optional rate-based estimate appear separately. To enable an estimate, set the selected model's current input and output prices per million tokens in `.env` using `MODEL_INPUT_COST_PER_MILLION_USD` and `MODEL_OUTPUT_COST_PER_MILLION_USD`. The estimate is shown only when both rates and provider-reported prompt/completion token counts are available; each run stores the rates it used.

## Run checks

From the project root:

```powershell
uv run ruff check src tests
uv run mypy src
uv run pytest
```

For the frontend:

```powershell
Set-Location frontend
npm run lint
npm run build
```

## Project layout

- `src/dynamic_agents/` contains the API, CLI, orchestration, agent, model, persistence, and security code.
- `frontend/` contains the React and Vite web interface.
- `tests/` contains unit and integration checks that do not require bundled business data.
- `examples/` contains a text-only workflow example.
- `.env.example` lists the supported local configuration values.

## Engineering documentation

For the reviewed architecture, current implementation state, engineering decisions, phased roadmap, research method, and handoff notes, see [`docs/`](docs/PROJECT_STATE.md).
