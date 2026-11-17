# HR Assistant

A chat assistant for employees and managers. It answers HR policy questions from the company handbook, with citations, and carries out HR actions in [Horilla](https://github.com/horilla-opensource/horilla) (an open-source HRMS) through [horilla-mcp](https://github.com/ByTusharGarg/horilla-mcp): checking leave balances, applying for leave, approving or rejecting team requests, and clocking in and out.

> "Can I carry forward my casual leave?" → answered from the handbook, citing `[leave-carry-forward]`.
> "Then apply for a half day on 15 Dec." → the agent finds the leave type and prepares `apply_leave`, the UI asks **Approve / Decline**, and only then does the request reach Horilla.

Pick the model for each message: Claude through the Anthropic SDK, or OpenAI, Gemini, Groq, Mistral, DeepSeek, OpenRouter, xAI and local Ollama models through [aisuite](https://github.com/andrewyng/aisuite). Providers, API keys and the list of models are managed on the app's Settings page.

**Status:** the backend (agent, MCP tools, handbook search, approval step, streaming API, per-message model routing) and the Next.js chat UI with its Settings page are done, with offline tests for both. Per-user login, evals and deployment are next; see [Roadmap](#roadmap).

## Architecture

```
Next.js UI: chat (model picker per message, streaming, tool activity, citations,
             Approve / Decline card) and Settings (providers, keys, models)
    │  SSE: text deltas, tool calls, confirmation requests   │  /api/settings
    ▼                                                        ▼
FastAPI  ──►  LangGraph agent ──► ModelRouter ─┬─► Claude models: Anthropic SDK
                 │                             └─► other providers: aisuite (OpenAI format)
                 │
                 ├── search_handbook ──► handbook retriever (keyword now, pgvector next)
                 └── 14 Horilla tools ──► MCP client ──stdio──► horilla-mcp ──REST/JWT──► Horilla
```

The agent graph:

```
START → call_model ─(no tool calls)──────────────────────────→ END
            ▲   ├─(read-only tools)──→ run_tools ─┐
            │   └─(any write tool)──→ confirm ──→ run_tools
            └──────────────────────────────────────┘
```

Design choices worth knowing:

- **Approval enforced in code, not by prompt.** Every MCP tool not annotated read-only (`apply_leave`, `approve_leave_request`, `reject_leave_request`, `clock_in`, `clock_out`) goes through `confirm`, a LangGraph `interrupt`. Declined actions never run; Claude gets a tool result saying the user declined. A new message sent while an action is pending declines it, so the history never has a tool call without a result.
- **MCP client and server.** The assistant consumes horilla-mcp over stdio. Tool definitions come from the server's tool list, so new Horilla tools show up without code changes here, and the read-only annotation decides whether they need approval.
- **A model per message.** Each chat request carries a `model_id` from the models configured in Settings; the graph keeps it in state, so a confirmed action continues on the model that proposed it. `ModelRouter` sends Claude models to the `anthropic` SDK (streaming, adaptive thinking with `effort`, prompt caching, server-side fallback) and every other provider to aisuite. LangGraph handles the loop, per-conversation memory and the human-in-the-loop pause.
- **One history, two formats.** The conversation is stored in the Anthropic Messages format and never rewritten, so Claude always gets its full content blocks, including thinking blocks, even after other models answered in between. For other providers the history is converted to OpenAI chat messages on the way out (tool_use to tool_calls, tool_result to tool messages, thinking left out of that copy), and their replies are converted back to text and tool_use blocks.
- **Keys stay on the server.** The Settings page writes providers, keys and models to `backend/data/settings.json` (git-ignored). The API never returns a key, only whether one is set and its last four characters. Keys can also come from the usual environment variables. The settings endpoints have no auth yet, so run the API on localhost only until login lands.
- **Prompt injection.** Tool results and handbook text are data; the system prompt says so, and the approval gate means injected text can't trigger a write without the user seeing it.

## Run it locally

Prerequisites: Python 3.11+, Node 22.18+, the [horilla-mcp](https://github.com/ByTusharGarg/horilla-mcp) checkout next to this repo (`../horilla-mcp`) with its `.env` set up, Horilla running at `http://localhost:8000`, and an API key for at least one model provider (or a local Ollama).

```powershell
cd backend
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e ../../horilla-mcp -e ".[dev]"
copy .env.example .env        # optional overrides; keys can go in Settings instead
.venv\Scripts\hr-assistant    # API on http://127.0.0.1:8100
```

The API starts horilla-mcp as a subprocess, so Horilla must be running (see the horilla-mcp README, section 4).

Then start the UI in a second terminal and open http://localhost:3000:

```powershell
cd frontend
npm install
copy .env.example .env.local  # points the UI at http://127.0.0.1:8100
npm run dev
```

Open **Settings**, add an API key for a provider (Claude Opus 5.5 and Sonnet 5.5 are listed by default), add any other models you want, pick a default and save. In the chat, the picker under the message box chooses the model for each message, and every reply is labelled with the model that wrote it.

Or talk to the API directly:

```powershell
curl.exe -N -X POST http://127.0.0.1:8100/api/chat -H "Content-Type: application/json" `
  -d '{\"message\": \"How many casual leaves do I have, and can I carry them forward?\"}'
```

The first event carries a `thread_id`. If the agent wants to make a change you'll see a `confirm` event; answer it with:

```powershell
curl.exe -N -X POST http://127.0.0.1:8100/api/chat/<thread_id>/confirm -H "Content-Type: application/json" -d '{\"approved\": true}'
```

### API

| Endpoint | Body | Streams |
|---|---|---|
| `POST /api/chat` | `{"message", "thread_id"?, "model_id"?}` (default model if omitted) | SSE events |
| `POST /api/chat/{thread_id}/confirm` | `{"approved": bool}` | SSE events |
| `GET /api/settings` | | providers (no secrets), models, default model |
| `PUT /api/settings` | `{"providers": {key: {"api_key"?, "base_url"?}}, "models": [...], "default_model"}`; `api_key` null keeps, `""` removes | the saved settings, or 422 with a message |
| `GET /api/health` | | `{"ok", "model"}` (default model) |

Events (`data: {json}`): `thread`, `model` (which model is answering), `text`, `tool_start`, `tool_end`, `tool_skipped`, `confirm` (with `actions`), `retry` (discard partial text), `error`, `done`.

### Configuration (`backend/.env`)

| Variable | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, ... | | optional; used when Settings has no key for that provider |
| `SETTINGS_PATH` | `data/settings.json` | where Settings are saved |
| `CLAUDE_MODEL` | `claude-opus-5-5` | default model before any settings are saved |
| `CLAUDE_EFFORT` | `medium` | default effort for Claude models (`low` / `medium` / `high`) |
| `HORILLA_USERNAME`, `HORILLA_PASSWORD`, `HORILLA_URL` | horilla-mcp's `.env` | which Horilla user the assistant acts as |
| `HANDBOOK_PATH` | `data/handbook.md` | your policy handbook (Markdown, `##`/`###` sections) |
| `CORS_ORIGINS` | `http://localhost:3000` | the UI's origin |

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest -q
cd ..\frontend
npm test; npm run typecheck; npm run lint
```

The tests are offline and cost nothing. A scripted fake model drives the real LangGraph agent through read-only tool calls, approve, decline, a new message while an action is pending, the step limit, error handling and a different model per message. The model tests cover the settings store (keys never returned, keep and remove semantics, validation, environment keys), the history conversion in both directions, the router with fake aisuite streams (text, tool-call fragments, non-streaming fallback, readable errors) and the settings API. The tool classification is checked against the real horilla-mcp server in process. The frontend tests cover the event reducer (streaming, tool status, confirm and decline, retry, errors, model labels), the model picker default, citation parsing and the SSE parser.

## Roadmap

- [x] Agent graph with Claude streaming, MCP tools, handbook search and the approval gate
- [x] SSE API and offline tests
- [x] Next.js chat UI: streaming text, tool activity, citation badges, Approve / Decline card, backend status
- [x] Model per message across providers (Anthropic SDK for Claude, aisuite for the rest), Settings page for providers, keys and models
- [ ] Login (and protect the settings endpoints with it)
- [ ] Per-user Horilla sessions (today one configured user; next, login maps to that user's Horilla credentials)
- [ ] pgvector retriever with embeddings in place of keyword search
- [ ] Evals: groundedness of policy answers and correct tool choice; Langfuse tracing
- [ ] Persistent conversations (Postgres checkpointer)
- [ ] Deploy (Railway or a VM with Horilla demo data) and a demo GIF

## Project layout

```
backend/
  data/handbook.md            sample HR policy handbook (fictional)
  src/hr_assistant/
    agent.py                  LangGraph graph, model node, approval interrupt
    llm.py                    ModelRouter: Claude via Anthropic SDK, others via aisuite; history conversion
    models.py                 providers, model list and keys (settings.json), validation
    tools.py                  MCP tools + search_handbook, approval classification
    handbook.py               Markdown chunking and retrieval
    api.py                    FastAPI SSE endpoints, startup wiring
    config.py                 settings from env / .env
  tests/test_agent.py, tests/test_models.py
frontend/
  src/lib/chat.ts             chat state and the reducer for SSE events
  src/lib/api.ts              fetch + SSE parsing, settings API
  src/lib/settings.ts         settings types, model picker helpers
  src/app/settings/           Settings page
  src/components/             Chat, Transcript, ConfirmCard, Markdown, SettingsForm
  tests/chat.test.ts
```
