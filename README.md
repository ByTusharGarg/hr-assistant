# HR Assistant

A chat assistant for employees and managers. It answers HR policy questions from the company handbook, with citations, and carries out HR actions in [Horilla](https://github.com/horilla-opensource/horilla) (an open-source HRMS) through [horilla-mcp](https://github.com/ByTusharGarg/horilla-mcp): checking leave balances, applying for leave, approving or rejecting team requests, and clocking in and out.

> "Can I carry forward my casual leave?" → answered from the handbook, citing `[leave-carry-forward]`.
> "Then apply for a half day on 15 Dec." → the agent finds the leave type and prepares `apply_leave`, the UI asks **Approve / Decline**, and only then does the request reach Horilla.

**Status:** the backend (agent, MCP tools, handbook search, approval step, streaming API) and the Next.js chat UI are done, with offline tests for both. Per-user login, evals and deployment are next; see [Roadmap](#roadmap).

## Architecture

```
Next.js chat UI  (streaming text, tool activity, citation badges, Approve / Decline card)
    │  SSE: text deltas, tool calls, confirmation requests
    ▼
FastAPI  ──►  LangGraph agent ──► Claude (Anthropic SDK, streaming, tool use)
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
- **Claude via the official SDK.** The `anthropic` SDK is called directly inside a LangGraph node: streaming, adaptive thinking with `effort`, prompt caching on the tools, system prompt and conversation, and server-side fallback if a request is declined. LangGraph handles the loop, per-conversation memory and the human-in-the-loop pause.
- **Append-only history.** Claude's full content blocks (including thinking blocks) are stored and sent back unchanged.
- **Prompt injection.** Tool results and handbook text are data; the system prompt says so, and the approval gate means injected text can't trigger a write without the user seeing it.

## Run it locally

Prerequisites: Python 3.11+, the [horilla-mcp](https://github.com/ByTusharGarg/horilla-mcp) checkout next to this repo (`../horilla-mcp`) with its `.env` set up, Horilla running at `http://localhost:8000`, and a Claude API key.

```powershell
cd backend
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e ../../horilla-mcp -e ".[dev]"
copy .env.example .env        # then set ANTHROPIC_API_KEY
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
| `POST /api/chat` | `{"message", "thread_id"?}` | SSE events |
| `POST /api/chat/{thread_id}/confirm` | `{"approved": bool}` | SSE events |
| `GET /api/health` | | `{"ok", "model"}` |

Events (`data: {json}`): `thread`, `text`, `tool_start`, `tool_end`, `tool_skipped`, `confirm` (with `actions`), `retry` (discard partial text), `error`, `done`.

### Configuration (`backend/.env`)

| Variable | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | | required |
| `CLAUDE_MODEL` | `claude-opus-5-5` | e.g. `claude-sonnet-5-5` to cut cost |
| `CLAUDE_EFFORT` | `medium` | `low` / `medium` / `high` |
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

The tests are offline and cost nothing. A scripted fake Claude drives the real LangGraph agent through read-only tool calls, approve, decline, a new message while an action is pending, the step limit and error handling. The tool classification is checked against the real horilla-mcp server in process, and the SSE API is checked too. The frontend tests cover the event reducer (streaming, tool status, confirm and decline, retry, errors), citation parsing and the SSE parser.

## Roadmap

- [x] Agent graph with Claude streaming, MCP tools, handbook search and the approval gate
- [x] SSE API and offline tests
- [x] Next.js chat UI: streaming text, tool activity, citation badges, Approve / Decline card, backend status
- [ ] Login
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
    agent.py                  LangGraph graph, Claude model node, approval interrupt
    tools.py                  MCP tools + search_handbook, approval classification
    handbook.py               Markdown chunking and retrieval
    api.py                    FastAPI SSE endpoints, startup wiring
    config.py                 settings from env / .env
  tests/test_agent.py
frontend/
  src/lib/chat.ts             chat state and the reducer for SSE events
  src/lib/api.ts              fetch + SSE parsing
  src/components/             Chat, Transcript, ConfirmCard, Markdown
  tests/chat.test.ts
```
