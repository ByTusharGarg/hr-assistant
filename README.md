# HR Assistant

A chat assistant for employees and managers. It answers HR policy questions from the company handbook, with citations, and carries out HR actions in [Horilla](https://github.com/horilla-opensource/horilla) (an open-source HRMS) through [horilla-mcp](https://github.com/ByTusharGarg/horilla-mcp): checking leave balances, applying for leave, approving or rejecting team requests, and clocking in and out.

> "Can I carry forward my casual leave?" → answered from the handbook, citing `[leave-carry-forward]`.
> "Then apply for a half day on 15 Dec." → the agent finds the leave type and prepares `apply_leave`, the UI asks **Approve / Decline**, and only then does the request reach Horilla.

Pick the model for each message: Claude through the Anthropic SDK, or OpenAI, Gemini, Groq, Mistral, DeepSeek, OpenRouter, xAI and local Ollama models through [aisuite](https://github.com/andrewyng/aisuite). Providers, API keys and the list of models are managed on the app's Settings page.

People sign in with their Horilla account, and the assistant acts with that person's Horilla permissions: an employee sees their own leave, a manager can approve their team's requests, an admin can do everything and manage the app's Settings.

**Status:** the backend (login with per-user sessions, agent, MCP tools, handbook search, approval step, streaming API, per-message model routing) and the Next.js UI (sign-in, chat, Settings) are done, with offline tests for both. Evals and deployment are next; see [Roadmap](#roadmap).

## Architecture

```
Next.js UI: sign-in, chat (model picker per message, streaming, tool activity, citations,
             Approve / Decline card) and Settings (admins: providers, keys, models)
    │  Bearer session token on every request; SSE for chat
    ▼
FastAPI ── /api/auth/login ──► Horilla /api/auth/login/ (checks the password, returns JWTs)
   │
   └─ one session per signed-in user:
        LangGraph agent (own conversation memory) ──► ModelRouter ─┬─► Claude: Anthropic SDK
           │                                                       └─► others: aisuite
           ├── search_handbook ──► handbook retriever (keyword now, pgvector next)
           └── 14 Horilla tools ──► MCP client ──stdio──► horilla-mcp (started with this
                                                          user's JWTs) ──REST──► Horilla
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
- **Sign in with Horilla, act as that user.** Login checks the username and password against Horilla and keeps only the tokens Horilla returns, never the password. Each session starts its own horilla-mcp process with that user's tokens, so Horilla itself enforces what each person may see and do, and a session has its own agent and conversation memory, so nobody can read or continue someone else's conversation (or approve their pending action) even with its thread id. The browser gets an opaque random session token; the Horilla tokens never leave the backend. Sign out ends the session, stops its horilla-mcp process and revokes the Horilla refresh token. Sessions end after 8 idle hours, and live in memory, so restarting the API signs everyone out.
- **MCP client and server.** The assistant consumes horilla-mcp over stdio. Tool definitions come from the server's tool list, so new Horilla tools show up without code changes here, and the read-only annotation decides whether they need approval.
- **A model per message.** Each chat request carries a `model_id` from the models configured in Settings; the graph keeps it in state, so a confirmed action continues on the model that proposed it. `ModelRouter` sends Claude models to the `anthropic` SDK (streaming, adaptive thinking with `effort`, prompt caching, server-side fallback) and every other provider to aisuite. LangGraph handles the loop, per-conversation memory and the human-in-the-loop pause.
- **One history, two formats.** The conversation is stored in the Anthropic Messages format and never rewritten, so Claude always gets its full content blocks, including thinking blocks, even after other models answered in between. For other providers the history is converted to OpenAI chat messages on the way out (tool_use to tool_calls, tool_result to tool messages, thinking left out of that copy), and their replies are converted back to text and tool_use blocks.
- **Keys stay on the server.** The Settings page writes providers, keys and models to `backend/data/settings.json` (git-ignored). The API never returns a key, only whether one is set and its last four characters. Keys can also come from the usual environment variables. Every signed-in user can read the model list (for the picker); only admins (`ADMIN_USERS`) can change it.
- **Prompt injection.** Tool results and handbook text are data; the system prompt says so, and the approval gate means injected text can't trigger a write without the user seeing it.

## Run it locally

Prerequisites: Python 3.11+, Node 22.18+, the [horilla-mcp](https://github.com/ByTusharGarg/horilla-mcp) checkout next to this repo (`../horilla-mcp`), Horilla running at `http://localhost:8000` with the [test users](#test-users) set up, and an API key for at least one model provider (or a local Ollama).

```powershell
cd backend
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e ../../horilla-mcp -e ".[dev]"
copy .env.example .env        # optional overrides; keys can go in Settings instead
.venv\Scripts\hr-assistant    # API on http://127.0.0.1:8100
```

Each signed-in user gets their own horilla-mcp subprocess, so Horilla must be running (see the horilla-mcp README, section 4). horilla-mcp's own `.env` isn't used here: it runs with the signed-in user's tokens.

Then start the UI in a second terminal and open http://localhost:3000:

```powershell
cd frontend
npm install
copy .env.example .env.local  # points the UI at http://127.0.0.1:8100
npm run dev
```

Sign in as `admin` / `Horilla@Demo1`, open **Settings**, add an API key for a provider (Claude Opus 5.5 and Sonnet 5.5 are listed by default), add any other models you want, pick a default and save. Then sign out and try the other [test users](#test-users). In the chat, the picker under the message box chooses the model for each message, and every reply is labelled with the model that wrote it.

### Test users

These are Horilla demo-data accounts. Give them the shared password with the one-line command in the [horilla-mcp README](https://github.com/ByTusharGarg/horilla-mcp#test-users) (section 1, "Test users").

| Kind of user | Username | Password | In the app |
|---|---|---|---|
| Admin | `admin` | `Horilla@Demo1` | Adam Admin. Sees everyone's leave, approves or rejects any request, and is the only one who sees **Settings** (listed in `ADMIN_USERS`) |
| HR manager | `michael.brown@horilla.com` | `Horilla@Demo1` | Michael Brown ("HR" in the header). Sees and decides company leave requests; applies for his own leave |
| Leave manager | `emily.clark@horilla.com` | `Horilla@Demo1` | Emily Clark. Approves or rejects leave requests; applies for her own |
| Reporting manager | `christopher.miller@horilla.com` | `Horilla@Demo1` | Christopher Miller ("Manager"). Sees and decides his team's 7 people's requests |
| Employee | `emma.lee@horilla.com` | `Horilla@Demo1` | Emma Lee ("Employee"). Her own balance, requests, holidays and attendance; Horilla refuses her requests for team leave, so the assistant says she can't see them |

Try the approval flow across two users: sign in as Emma and ask "Apply for casual leave on the morning of 15 Dec", approve the card, sign out; sign in as Christopher and ask "Show my team's leave requests waiting for approval", then approve hers.

These are local demo accounts only. Five wrong passwords lock an account in Horilla for 30 minutes; `manage.py axes_reset` in the Horilla folder unlocks it.

### Talk to the API directly

```powershell
$login = Invoke-RestMethod -Method Post http://127.0.0.1:8100/api/auth/login -ContentType "application/json" `
  -Body '{"username": "emma.lee@horilla.com", "password": "Horilla@Demo1"}'
curl.exe -N -X POST http://127.0.0.1:8100/api/chat -H "Authorization: Bearer $($login.token)" -H "Content-Type: application/json" `
  -d '{\"message\": \"How many casual leaves do I have, and can I carry them forward?\"}'
```

The first event carries a `thread_id`. If the agent wants to make a change you'll see a `confirm` event; answer it with:

```powershell
curl.exe -N -X POST http://127.0.0.1:8100/api/chat/<thread_id>/confirm -H "Authorization: Bearer $($login.token)" `
  -H "Content-Type: application/json" -d '{\"approved\": true}'
```

### API

| Endpoint | Body | Returns |
|---|---|---|
| `POST /api/auth/login` | `{"username", "password"}` (a Horilla account) | `{"token", "user"}`, or 401 / 403 (locked) / 429 with a message |
| `GET /api/auth/me` | | the signed-in user: `username`, `name`, `employee_id`, `role`, `is_admin` |
| `POST /api/auth/logout` | | 204; ends the session |
| `POST /api/chat` | `{"message", "thread_id"?, "model_id"?}` (default model if omitted) | SSE events |
| `POST /api/chat/{thread_id}/confirm` | `{"approved": bool}` | SSE events |
| `GET /api/settings` | | providers (no secrets), models, default model |
| `PUT /api/settings` | `{"providers": {key: {"api_key"?, "base_url"?}}, "models": [...], "default_model"}`; `api_key` null keeps, `""` removes | the saved settings, 422 with a message, or 403 for non-admins |
| `GET /api/health` | | `{"ok", "model"}` (default model) |

Everything except login and health needs `Authorization: Bearer <token>` and returns 401 without a valid session.

Events (`data: {json}`): `thread`, `model` (which model is answering), `text`, `tool_start`, `tool_end`, `tool_skipped`, `confirm` (with `actions`), `retry` (discard partial text), `error`, `done`.

### Configuration (`backend/.env`)

| Variable | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, ... | | optional; used when Settings has no key for that provider |
| `SETTINGS_PATH` | `data/settings.json` | where Settings are saved |
| `CLAUDE_MODEL` | `claude-opus-5-5` | default model before any settings are saved |
| `CLAUDE_EFFORT` | `medium` | default effort for Claude models (`low` / `medium` / `high`) |
| `HORILLA_URL` | `http://localhost:8000` | the Horilla that users sign in to |
| `ADMIN_USERS` | `admin` | comma-separated Horilla usernames that may change Settings |
| `SESSION_IDLE_MINUTES` | `480` | sign users out after this long without a request |
| `MAX_SESSIONS` | `50` | most people signed in at once (each runs a horilla-mcp process) |
| `HANDBOOK_PATH` | `data/handbook.md` | your policy handbook (Markdown, `##`/`###` sections) |
| `CORS_ORIGINS` | `http://localhost:3000` | the UI's origin |

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest -q
cd ..\frontend
npm test; npm run typecheck; npm run lint
```

The tests are offline and cost nothing. The auth tests cover login (Horilla tokens never reach the browser), wrong passwords, every endpoint refusing requests without a session, admin-only Settings, users not seeing each other's conversations, logout revoking the Horilla token, idle expiry, a session that fails to start, and Horilla's error codes; one test starts a real horilla-mcp process with token credentials. A scripted fake model drives the real LangGraph agent through read-only tool calls, approve, decline, a new message while an action is pending, the step limit, error handling and a different model per message. The model tests cover the settings store (keys never returned, keep and remove semantics, validation, environment keys), the history conversion in both directions, the router with fake aisuite streams (text, tool-call fragments, non-streaming fallback, readable errors) and the settings API. The tool classification is checked against the real horilla-mcp server in process. The frontend tests cover the session token (sent on every call, cleared on a 401), role labels, the event reducer (streaming, tool status, confirm and decline, retry, errors, model labels), the model picker default, citation parsing and the SSE parser.

## Roadmap

- [x] Agent graph with Claude streaming, MCP tools, handbook search and the approval gate
- [x] SSE API and offline tests
- [x] Next.js chat UI: streaming text, tool activity, citation badges, Approve / Decline card, backend status
- [x] Model per message across providers (Anthropic SDK for Claude, aisuite for the rest), Settings page for providers, keys and models
- [x] Login with Horilla accounts: a session and a horilla-mcp process per user, acting with their permissions; admin-only Settings
- [ ] pgvector retriever with embeddings in place of keyword search
- [ ] Evals: groundedness of policy answers and correct tool choice; Langfuse tracing
- [ ] Persistent conversations (Postgres checkpointer)
- [ ] Deploy (Railway or a VM with Horilla demo data) and a demo GIF

## Project layout

```
backend/
  data/handbook.md            sample HR policy handbook (fictional)
  src/hr_assistant/
    auth.py                   Horilla login, sessions (one agent + horilla-mcp per user)
    agent.py                  LangGraph graph, model node, approval interrupt
    llm.py                    ModelRouter: Claude via Anthropic SDK, others via aisuite; history conversion
    models.py                 providers, model list and keys (settings.json), validation
    tools.py                  MCP tools + search_handbook, approval classification
    handbook.py               Markdown chunking and retrieval
    api.py                    FastAPI SSE endpoints, startup wiring
    config.py                 settings from env / .env
  tests/test_agent.py, tests/test_models.py, tests/test_auth.py
frontend/
  src/lib/chat.ts             chat state and the reducer for SSE events
  src/lib/api.ts              fetch + SSE parsing, settings API
  src/lib/auth.ts             session token, signed-in user, role labels
  src/lib/settings.ts         settings types, model picker helpers
  src/app/login/              Sign-in page
  src/app/settings/           Settings page (admins)
  src/components/             Chat, Transcript, ConfirmCard, Markdown, SettingsForm, LoginForm
  tests/chat.test.ts
```
