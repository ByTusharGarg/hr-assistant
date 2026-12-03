# HR Assistant

A chat assistant for employees and managers. It answers HR policy questions from the company handbook, with citations, and carries out HR actions in [Horilla](https://github.com/horilla-opensource/horilla) (an open-source HRMS) through [horilla-mcp](https://github.com/ByTusharGarg/horilla-mcp): checking leave balances, applying for leave, approving or rejecting team requests, and clocking in and out.

> "Can I carry forward my casual leave?" → answered from the handbook, citing `[leave-carry-forward]`.
> "Then apply for a half day on 15 Dec." → the agent finds the leave type and comes back with a **leave slip** to approve; only then does the request reach Horilla, and the slip gets a "Sent" stamp.

Pick the model for each message: Claude through the Anthropic SDK, or OpenAI, Gemini, Groq, Mistral, DeepSeek, OpenRouter, xAI and local Ollama models through [aisuite](https://github.com/andrewyng/aisuite). Providers, API keys and the list of models are managed on the app's Settings page.

People sign in with their Horilla account, and the assistant acts with that person's Horilla permissions: an employee sees their own leave, a manager can approve their team's requests, an admin can do everything and manage the app's Settings.

There's a web app (Next.js) and a mobile app (React Native with Expo) with the same features and look; both talk to the same API and share their chat logic.

**Live test app:** [hr-assistant-olive.vercel.app](https://hr-assistant-olive.vercel.app) · **Horilla HRMS UI:** [hrms.130-210-17-20.sslip.io](https://hrms.130-210-17-20.sslip.io)

**Status:** deployed and running (Vercel frontend + Oracle Cloud VM with Horilla HRMS, `horilla-mcp`, FastAPI backend, PostgreSQL + pgvector RAG, and Caddy HTTPS). Evals and tracing are next; see [Roadmap](#roadmap).

## Try it live

- **HR Assistant:** [hr-assistant-olive.vercel.app](https://hr-assistant-olive.vercel.app)
- **Horilla HRMS UI** *(verify leave requests, approvals, and attendance directly)*: [hrms.130-210-17-20.sslip.io](https://hrms.130-210-17-20.sslip.io)

Sign in with the hosted Horilla demo accounts (all share password `Horilla@Demo1`):

| Role | Username | What you can try |
|---|---|---|
| Employee | `emma.lee@horilla.com` | Check leave balance, apply for leave, clock in/out |
| Reporting manager | `christopher.miller@horilla.com` | Review and approve/reject Emma's leave requests |
| HR manager | `michael.brown@horilla.com` | View company leave requests and the holiday list |

Try the cross-user flow: sign in as `emma.lee@horilla.com`, submit a leave application and confirm the slip, sign out, then sign in as `christopher.miller@horilla.com` to approve it — and open [hrms.130-210-17-20.sslip.io](https://hrms.130-210-17-20.sslip.io) to see the updated record in Horilla.

## The interface

The design borrows from the paperwork it replaces: leave slips, carbon copies and rubber stamps, in carbon-copy blue on cool paper, set in Atkinson Hyperlegible Next (a typeface made for legibility, since everyone in a company uses this). Light and dark themes follow the system.

- **"I want to…"** The home screen greets you by name and lists what people come here to do, for your role: apply for leave, see your balance, check your requests, ask about a policy, clock in, and for managers and HR, review the team's requests. One tap starts it.
- **A leave form instead of a prompt.** "Apply for leave" opens a short form (type, dates, full or half days, reason). It writes the request for you; the assistant checks your balance and the policy and comes back with the slip to approve.
- **Every change is a slip.** Applying, approving, rejecting and clocking in or out appear in the conversation as a leave slip with readable values ("Casual Leave", "Emma Lee: Sick Leave, 28 Nov 2026 to 29 Nov 2026", not ids), the button says what happens ("Send application", "Reject request"), and nothing is sent until you press it. Once decided, the slip is stamped Sent, Approved, Rejected, Cancelled or Failed and stays in the conversation as the record.
- **You see what it checked.** Look-ups show as a short checklist that fills in while the agent works ("Checking your leave balance…" then "✓ Checked your leave balance").
- **Citations open the handbook.** A `§ Carry forward` mark in an answer opens the exact handbook section it quotes.
- **Conversations stay.** They're listed by day (Today, Yesterday, This week, Earlier), reopen with their slips and stamps, and survive a reload or a sign-in on another device.

## Architecture

```
Next.js web app ─────────┐   both: sign-in, quick actions, leave form, streaming chat with
React Native (Expo) app ─┤   slips to approve, citations, conversations; web also has
                         │   Settings (admins: providers, keys, models)
    │  Bearer session token on every request; SSE for chat
    ▼
FastAPI (any number of copies) ── /api/auth/login ──► Horilla (checks the password, returns JWTs)
   │    │
   │    └── Postgres: sessions (Horilla tokens encrypted), conversation owners,
   │                  LangGraph checkpoints (history + pending approvals), Settings
   │
   └─ LangGraph agent ──► ModelRouter ─┬─► Claude: Anthropic SDK
        │                              └─► others: aisuite
        ├── search_handbook ──► pgvector RAG in Postgres (keyword fallback without DB/key)
        └── 14 Horilla tools ──► MCP client ──HTTP──► horilla-mcp --delegated (any number
                                 (user's JWT in each      of copies) ──REST as that user──► Horilla
                                  call's _meta)
```

Without `DATABASE_URL` and `HORILLA_MCP_URL` the same code runs as one process: state in memory and horilla-mcp over stdio.

The agent graph:

```
START → call_model ─(no tool calls)──────────────────────────→ END
            ▲   ├─(read-only tools)──→ run_tools ─┐
            │   └─(any write tool)──→ confirm ──→ run_tools
            └──────────────────────────────────────┘
```

Design choices worth knowing:

- **Approval enforced in code, not by prompt.** Every MCP tool not annotated read-only (`apply_leave`, `approve_leave_request`, `reject_leave_request`, `clock_in`, `clock_out`) goes through `confirm`, a LangGraph `interrupt`. Declined actions never run; Claude gets a tool result saying the user declined. A new message sent while an action is pending declines it, so the history never has a tool call without a result.
- **Sign in with Horilla, act as that user.** Login checks the username and password against Horilla and keeps only the tokens Horilla returns, never the password. Every tool call carries the signed-in user's Horilla access token to horilla-mcp (in the MCP request's `_meta`), so Horilla itself enforces what each person may see and do. The API renews the access token shortly before it expires; Horilla rotates refresh tokens, so renewals take turns under a row lock in Postgres, even across servers. The browser gets an opaque random session token (only its hash is stored); the Horilla tokens never leave the backend. Each conversation belongs to the user who started it: nobody else can continue it or approve its pending action, even with its id. Sign out deletes the session and revokes the Horilla refresh token; sessions also end after 8 idle hours.
- **Horizontal scaling.** With `DATABASE_URL` set, the API keeps nothing in memory that matters: sessions, conversation owners, LangGraph checkpoints (so a pending approval proposed on one server can be approved on another) and Settings are all in Postgres. horilla-mcp runs as a separate stateless HTTP service in delegated mode, so it scales the same way. Neither needs sticky sessions. SSE is fine behind a load balancer: each stream is just the response to one `POST`, produced by the server that took it; set the proxy's idle timeout above your longest reply and don't buffer `text/event-stream`. Tokens and API keys are encrypted at rest with a key derived from `SESSION_SECRET`, and the token passed to tools is kept out of saved checkpoints.
- **Conversations come back.** The sidebar lists each user's conversations, newest first, titled by their first message. Opening one rebuilds the transcript from the LangGraph checkpoint (text, the steps the agent took, and each slip with its stamp, or with its buttons if it's still waiting); the open conversation's id is in the URL (`?c=…`), so a reload or a bookmark returns to it, on any server. Users can delete their own conversations.
- **MCP client and server.** The assistant consumes horilla-mcp over stdio (one process) or HTTP (a shared service). Tool definitions come from the server's tool list, so new Horilla tools show up without code changes here, and the read-only annotation decides whether they need approval.
- **A model per message.** Each chat request carries a `model_id` from the models configured in Settings; the graph keeps it in state, so a confirmed action continues on the model that proposed it. `ModelRouter` sends Claude models to the `anthropic` SDK (streaming, adaptive thinking with `effort`, prompt caching, server-side fallback) and every other provider to aisuite. LangGraph handles the loop, per-conversation memory and the human-in-the-loop pause.
- **One history, two formats.** The conversation is stored in the Anthropic Messages format and never rewritten, so Claude always gets its full content blocks, including thinking blocks, even after other models answered in between. For other providers the history is converted to OpenAI chat messages on the way out (tool_use to tool_calls, tool_result to tool messages, thinking left out of that copy), and their replies are converted back to text and tool_use blocks.
- **Keys stay on the server.** The Settings page writes providers, keys and models to `backend/data/settings.json` (git-ignored), or with `DATABASE_URL` to Postgres, encrypted. The API never returns a key, only whether one is set and its last four characters. Keys can also come from the usual environment variables. Every signed-in user can read the model list (for the picker); only admins (`ADMIN_USERS`) can change it.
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

Horilla must be running (see the horilla-mcp README, section 4). With no further settings the API keeps its state in memory and starts one horilla-mcp over stdio in delegated mode, so each tool call runs as the signed-in user; horilla-mcp's own `.env` login isn't used.

To run it the way it would be deployed, with shared state and a separate MCP service (still all on your machine):

```powershell
# terminal: horilla-mcp as an HTTP service (put MCP_AUTH_TOKEN=<random 32+ chars> in horilla-mcp's .env)
cd ..\horilla-mcp
.venv\Scripts\horilla-mcp --http --delegated --port 9000

# backend/.env
DATABASE_URL=postgresql://user:password@localhost:5432/hr_assistant
SESSION_SECRET=<random 32+ chars>
HORILLA_MCP_URL=http://127.0.0.1:9000/mcp
HORILLA_MCP_TOKEN=<the same MCP_AUTH_TOKEN>

# then start as many API servers as you like
.venv\Scripts\hr-assistant --port 8100
.venv\Scripts\hr-assistant --port 8101
```

The API creates its tables on startup. To keep them in a schema of an existing database (e.g. Horilla's), add `?options=-csearch_path%3Dhr_assistant` to `DATABASE_URL` and create the schema once. On Windows the API switches to the selector event loop when `DATABASE_URL` is set (psycopg's async driver needs it). That loop can't start subprocesses, so a stdio horilla-mcp then runs on its own Proactor loop in a background thread (`mcp_thread.py`); Postgres with stdio works, no HTTP service needed.

Any model in Settings works, including a local one: with [Ollama](https://ollama.com) running, add a model with provider "Ollama (local)" and e.g. `qwen3:8b` (no key needed). Local models get a 5-minute request timeout, since the first call has to load the model and read the whole tool list.

Then start the UI in a second terminal and open http://localhost:3000:

```powershell
cd frontend
npm install
copy .env.example .env.local  # points the UI at http://127.0.0.1:8100
npm run dev
```

### Mobile app (Android and iOS)

The app in `mobile/` is built with Expo (SDK 58) and runs in Expo Go during development. It imports the web app's chat reducer, SSE parser and quick actions from `frontend/src/lib`, so both apps behave the same. Sign-in tokens are kept in the device's secure storage.

```powershell
cd mobile
npm install
npx expo start               # scan the QR code with Expo Go, or press "a" for an Android emulator
```

The app connects to `http://127.0.0.1:8100` by default (change it under "Server" on the sign-in screen):

- **Android emulator, or a phone on USB:** forward the port once with `adb reverse tcp:8100 tcp:8100` and keep the default.
- **Phone on the same Wi-Fi:** start the API with `hr-assistant --host 0.0.0.0` and enter your computer's address, e.g. `http://192.168.1.20:8100`.

Admins change Settings in the web app; the mobile app lists the configured models and lets you pick one per message.

### First run

Sign in as `admin` / `Horilla@Demo1`, open **Settings**, add an API key for a provider (Claude Opus 5.5 and Sonnet 5.5 are listed by default), add any other models you want, pick a default and save. Then sign out and try the other [test users](#test-users). In the chat, the picker under the message box chooses the model for each message, and every reply is labelled with the model that wrote it.

### Test users

These are Horilla demo-data accounts. Give them the shared password with the one-line command in the [horilla-mcp README](https://github.com/ByTusharGarg/horilla-mcp#test-users) (section 1, "Test users").

| Kind of user | Username | Password | In the app |
|---|---|---|---|
| Admin | `admin` | `Horilla@Demo1` | Adam Admin. Sees everyone's leave, approves or rejects any request, and is the only one who sees **Settings** (listed in `ADMIN_USERS`) |
| HR manager | `michael.brown@horilla.com` | `Horilla@Demo1` | Michael Brown ("HR" in the header). Sees and decides company leave requests; applies for his own leave |
| Leave manager | `emily.clark@horilla.com` | `Horilla@Demo1` | Emily Clark. Approves or rejects leave requests; applies for her own |
| Reporting manager | `christopher.miller@horilla.com` | `Horilla@Demo1` | Christopher Miller ("Manager"). Sees and decides his team's 7 people's requests |
| Employee | `emma.lee@horilla.com` | `Horilla@Demo1` | Emma Lee ("Employee"). Her own balance, requests and attendance; Horilla refuses her requests for team leave and for the holiday list, so the assistant says she can't see them |

Only admin and Michael can see the holiday list: Horilla's API needs its `view_holiday` permission, which the demo data gives no other user.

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
| `GET /api/conversations` | | `{"conversations": [{"id", "title", "updated_at"}]}`, the user's own, newest first |
| `GET /api/conversations/{id}` | | `{"thread_id", "turns", "pending"}`: the transcript as the UI shows it, and actions awaiting approval; 404 if it isn't yours |
| `DELETE /api/conversations/{id}` | | 204; removes it and its checkpoints |
| `GET /api/settings` | | providers (no secrets), models, default model |
| `PUT /api/settings` | `{"providers": {key: {"api_key"?, "base_url"?}}, "models": [...], "default_model"}`; `api_key` null keeps, `""` removes | the saved settings, 422 with a message, or 403 for non-admins |
| `GET /api/health` | | `{"ok", "model"}` (default model) |

Everything except login and health needs `Authorization: Bearer <token>` and returns 401 without a valid session.

Events (`data: {json}`): `thread`, `model` (which model is answering), `text`, `tool_start`, `tool_end`, `tool_skipped`, `confirm` (with `actions`), `retry` (discard partial text), `error`, `done`.

### Configuration (`backend/.env`)

| Variable | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, ... | | optional; used when Settings has no key for that provider |
| `SETTINGS_PATH` | `data/settings.json` | where Settings are saved without `DATABASE_URL` (with it, they're in Postgres) |
| `CLAUDE_MODEL` | `claude-opus-5-5` | default model before any settings are saved |
| `CLAUDE_EFFORT` | `medium` | default effort for Claude models (`low` / `medium` / `high`) |
| `HORILLA_URL` | `http://localhost:8000` | the Horilla that users sign in to |
| `ADMIN_USERS` | `admin` | comma-separated Horilla usernames that may change Settings |
| `SESSION_IDLE_MINUTES` | `480` | sign users out after this long without a request |
| `DATABASE_URL` | | Postgres for sessions, conversations and Settings; unset keeps them in memory (one server) |
| `SESSION_SECRET` | | required with `DATABASE_URL`: 32+ random characters; encrypts Horilla tokens and API keys at rest |
| `HORILLA_MCP_URL`, `HORILLA_MCP_TOKEN` | | a shared `horilla-mcp --http --delegated` and its `MCP_AUTH_TOKEN`; unset starts horilla-mcp over stdio |
| `MAX_SESSIONS` | `10000` | most people signed in at once |
| `HANDBOOK_PATH` | `data/handbook.md` | your policy handbook (Markdown, `##`/`###` sections) |
| `RAG_MODE` | `auto` | `auto` (pgvector with `DATABASE_URL` + embedding key, else keyword), `pgvector`, or `keyword` |
| `EMBEDDING_PROVIDER` | | `openai`, `gemini`, `ollama`, `mistral`, or `openrouter` (auto-detected from Settings/env if unset) |
| `EMBEDDING_MODEL` | | override default embedding model (e.g. `text-embedding-3-small`, `gemini-embedding-001`, `nomic-embed-text`) |
| `EMBEDDING_DIMENSIONS` | | optional output vector dimension override |
| `CORS_ORIGINS` | `http://localhost:3000` | the UI's origin |

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest -q
cd ..\frontend
npm test; npm run typecheck; npm run lint
cd ..\mobile
npx tsc --noEmit; npx expo lint
```

The tests are offline and cost nothing. The auth tests cover login (Horilla tokens never reach the browser), wrong passwords, every endpoint refusing requests without a session, admin-only Settings, tool calls carrying the signed-in user's own token, conversations private to their owner, the conversation list and reloading a conversation (with a pending card, or a declined action marked), renewing an expiring token (once, even under concurrent requests) and signing out when renewal fails, logout revoking the Horilla token, idle expiry and Horilla's error codes.

With `TEST_DATABASE_URL` set, three more tests run two API servers against one Postgres: a session made on one works on the other, an action proposed on one is approved through the other and its conversation reloads from either, Settings saved on one are served by the other, sign-out on one ends the session everywhere; Horilla tokens and API keys are encrypted at rest and the tools' token never lands in a checkpoint; a changed `SESSION_SECRET` signs everyone out instead of failing. They use their own schema, `hr_assistant_test`:

```powershell
$env:TEST_DATABASE_URL = "postgresql://user:password@localhost:5432/dbname"
.venv\Scripts\python -m pytest -q tests\test_auth.py
```
 A scripted fake model drives the real LangGraph agent through read-only tool calls, approve, decline, a new message while an action is pending, the step limit, error handling and a different model per message. The model tests cover the settings store (keys never returned, keep and remove semantics, validation, environment keys), the history conversion in both directions, the router with fake aisuite streams (text, tool-call fragments, non-streaming fallback, readable errors) and the settings API. The tool classification is checked against the real horilla-mcp server in process. The frontend tests cover the session token (sent on every call, cleared on a 401), role labels, the event reducer (streaming, tool status, confirm and decline, retry, errors, model labels), the model picker default (a model that has a key), reloading a saved conversation, proposed changes becoming pending slips, quick actions per role, the greeting, grouping conversations by day, the leave form's request text and checks, date and citation labels, the SSE parser and its UTF-8 fallback, and citation parsing. The agent tests also cover slips naming what their ids refer to, and the API test a cited handbook section opening. One test starts the real horilla-mcp over stdio from Windows' selector loop through the threaded client.

## Roadmap

- [x] Agent graph with Claude streaming, MCP tools, handbook search and the approval gate
- [x] SSE API and offline tests
- [x] Next.js chat UI: streaming text, tool activity, citation badges, Approve / Decline card, backend status
- [x] Model per message across providers (Anthropic SDK for Claude, aisuite for the rest), Settings page for providers, keys and models
- [x] Login with Horilla accounts, acting with each user's permissions; admin-only Settings
- [x] Horizontal scaling: sessions, conversations (Postgres checkpointer) and Settings in Postgres; horilla-mcp as a stateless delegated HTTP service
- [x] Conversation list: reopen, reload (`?c=` in the URL) and delete saved conversations
- [x] Redesigned interface: role-aware quick actions, leave form, slips with stamps, citations that open the handbook, dark mode
- [x] Mobile app (React Native, Expo) sharing the web app's chat logic
- [x] pgvector retriever with embeddings in place of keyword search
- [ ] Evals: groundedness of policy answers and correct tool choice; Langfuse tracing
- [x] Live deployment: Next.js on Vercel + Horilla, horilla-mcp, backend, Postgres/pgvector and Caddy HTTPS on Oracle Cloud VM ([deploy guide](deploy/DEPLOY.md))
- [ ] Demo GIF

## Project layout

```
backend/
  data/handbook.md            sample HR policy handbook (fictional)
  src/hr_assistant/
    auth.py                   Horilla login, sessions, token renewal
    storage.py                in-memory or Postgres state: sessions, conversation owners, checkpoints, Settings
    agent.py                  LangGraph graph, model node, approval interrupt
    llm.py                    ModelRouter: Claude via Anthropic SDK, others via aisuite; history conversion
    models.py                 providers, model list and keys (settings.json), validation
    tools.py                  MCP tools + search_handbook, approval classification
    mcp_thread.py             stdio MCP client on its own loop (Windows + Postgres)
    embeddings.py             embedding clients (OpenAI, Gemini, Ollama, Mistral, OpenRouter)
    handbook.py               Markdown chunking, pgvector RAG and keyword fallback
    api.py                    FastAPI SSE endpoints, startup wiring
    config.py                 settings from env / .env
  tests/test_agent.py, tests/test_models.py, tests/test_auth.py, tests/test_rag.py
frontend/
  src/lib/chat.ts             chat state and the reducer for SSE events (shared with mobile)
  src/lib/quick.ts            quick actions, greeting, leave form, slip wording (shared with mobile)
  src/lib/sse.ts              SSE parser (shared with mobile)
  src/lib/api.ts              API calls from the browser
  src/lib/auth.ts             session token, signed-in user, role labels
  src/lib/settings.ts         settings types, model picker helpers
  src/app/login/              Sign-in page
  src/app/settings/           Settings page (admins)
  src/components/             Chat, Home, LeaveForm, Slip, Transcript, ConversationList, Markdown, SettingsForm, LoginForm
  tests/chat.test.ts
mobile/
  src/app/                    screens (Expo Router): sign-in, home, chat
  src/components/             Slip, Transcript, Markdown, Composer, LeaveFormSheet, CitationSheet
  src/lib/                    API client, session, secure storage
  metro.config.js             lets the app import ../frontend/src/lib
```
