# HR Assistant frontend

Next.js chat UI for the HR Assistant API in `../backend`. See the [main README](../README.md) for the full setup.

```powershell
npm install
copy .env.example .env.local   # NEXT_PUBLIC_API_URL, default http://127.0.0.1:8100
npm run dev                    # http://localhost:3000
```

| Script | |
|---|---|
| `npm run dev` | dev server |
| `npm test` | reducer and SSE parser tests (Node test runner, no extra deps) |
| `npm run typecheck`, `npm run lint` | TypeScript and ESLint |
| `npm run build` | production build |

Layout:

```
src/lib/chat.ts             chat state, the reducer for SSE events, labels and citation helpers
src/lib/api.ts              fetch + SSE parsing for /api/chat and /api/chat/{id}/confirm
src/components/Chat.tsx     page: header with backend status, transcript, composer
src/components/Transcript.tsx   messages, tool chips, errors
src/components/ConfirmCard.tsx  Approve / Decline card for actions that change data
src/components/Markdown.tsx     assistant markdown, [section-id] citations as badges
tests/chat.test.ts
```
