// Run with `npm test` (Node's built-in test runner; Node 22.18+ runs TypeScript directly).
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  chatReducer,
  describeInput,
  initialState,
  linkCitations,
  relativeTime,
  type ChatState,
  type ServerEvent,
} from "../src/lib/chat.ts";
import { me, parseSSE } from "../src/lib/api.ts";
import { getToken, roleLabel, setToken, UnauthorizedError } from "../src/lib/auth.ts";
import { pickModel, slugify } from "../src/lib/settings.ts";

function play(state: ChatState, ...events: ServerEvent[]): ChatState {
  return events.reduce((s, event) => chatReducer(s, { type: "event", event }), state);
}

test("streams text and tool activity into one assistant turn", () => {
  let s = chatReducer(initialState, { type: "send", text: "How much leave?" });
  assert.equal(s.busy, true);
  s = play(
    s,
    { type: "thread", thread_id: "t1" },
    { type: "text", text: "Let me " },
    { type: "text", text: "check." },
    { type: "tool_start", id: "a", name: "get_my_leave_balance", input: {} },
    { type: "tool_end", id: "a", name: "get_my_leave_balance", is_error: false },
    { type: "text", text: "You have 4 days [leave-casual-leave]." },
    { type: "done" },
  );
  assert.equal(s.threadId, "t1");
  assert.equal(s.busy, false);
  assert.deepEqual(s.turns[1], {
    role: "assistant",
    parts: [
      { kind: "text", text: "Let me check." },
      { kind: "tool", id: "a", name: "get_my_leave_balance", input: {}, status: "done" },
      { kind: "text", text: "You have 4 days [leave-casual-leave]." },
    ],
  });
});

test("confirm sets pending; declining marks the tool skipped", () => {
  let s = chatReducer(initialState, { type: "send", text: "Apply leave on 15 Dec" });
  const actions = [{ id: "x", name: "apply_leave", input: { leave_type_id: 1, start_date: "2026-12-15" } }];
  s = play(s, { type: "confirm", actions }, { type: "done" });
  assert.deepEqual(s.pending, actions);
  s = chatReducer(s, { type: "resolve", approved: false });
  assert.equal(s.pending, null);
  s = play(s, { type: "tool_skipped", id: "x", name: "apply_leave" }, { type: "text", text: "OK." }, { type: "done" });
  const turn = s.turns[1];
  assert.ok(turn.role === "assistant");
  assert.deepEqual(turn.parts[0], { kind: "tool", id: "x", name: "apply_leave", status: "skipped" });
});

test("retry drops only the text from the failed attempt", () => {
  let s = chatReducer(initialState, { type: "send", text: "hi" });
  s = play(
    s,
    { type: "text", text: "Checking." },
    { type: "tool_start", id: "a", name: "list_holidays", input: {} },
    { type: "tool_end", id: "a", name: "list_holidays", is_error: false },
    { type: "text", text: "Half an ans" },
    { type: "retry" },
    { type: "text", text: "Diwali is on 8 Nov." },
  );
  const turn = s.turns[1];
  assert.ok(turn.role === "assistant");
  assert.deepEqual(turn.parts.map((p) => (p.kind === "text" ? p.text : p.name)), ["Checking.", "list_holidays", "Diwali is on 8 Nov."]);
});

test("errors attach to the assistant turn and a failed request clears busy", () => {
  let s = chatReducer(initialState, { type: "send", text: "hi" });
  s = chatReducer(s, { type: "failed", message: "offline" });
  assert.equal(s.busy, false);
  assert.deepEqual(s.turns[1], { role: "assistant", parts: [], error: "offline" });
});

test("citations become badge links, real links are left alone", () => {
  assert.equal(linkCitations("See [leave-carry-forward] and [notice]."), "See [leave-carry-forward](#cite-leave-carry-forward) and [notice](#cite-notice).");
  assert.equal(linkCitations("[docs](https://x.y)"), "[docs](https://x.y)");
});

test("confirmation rows are readable", () => {
  assert.deepEqual(describeInput({ leave_type_id: 2, start_date: "2026-12-15", start_date_breakdown: "first_half", description: "" }), [
    { label: "Leave type", value: "#2" },
    { label: "From", value: "2026-12-15" },
    { label: "First day", value: "first half" },
  ]);
});

test("parseSSE handles events split across chunks", async () => {
  const chunks = ['data: {"type":"thread","thread_id":"t"}\n\nda', 'ta: {"type":"text","text":"hé"}\r\n\r\n', 'data: {"type":"done"}\n\n'];
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      for (const ch of chunks) c.enqueue(new TextEncoder().encode(ch));
      c.close();
    },
  });
  const events = [];
  for await (const e of parseSSE(body)) events.push(e);
  assert.deepEqual(events, [{ type: "thread", thread_id: "t" }, { type: "text", text: "hé" }, { type: "done" }]);
});

test("the model event labels the assistant turn", () => {
  let s = chatReducer(initialState, { type: "send", text: "hi" });
  s = play(s, { type: "model", model_id: "gpt", label: "GPT-5" }, { type: "text", text: "Hello" });
  assert.deepEqual(s.turns[1], { role: "assistant", parts: [{ kind: "text", text: "Hello" }], model: "GPT-5" });
});

test("pickModel keeps a remembered model only while it exists", () => {
  const settings = {
    providers: [],
    efforts: [],
    default_model: "opus",
    models: [
      { id: "opus", label: "Opus", provider: "anthropic", model: "claude-opus-5-5", effort: null, available: true },
      { id: "gpt", label: "GPT", provider: "openai", model: "gpt-5", effort: null, available: false },
    ],
  };
  assert.equal(pickModel(settings, "gpt"), "gpt");
  assert.equal(pickModel(settings, "deleted"), "opus");
  assert.equal(pickModel(settings, null), "opus");
  assert.equal(slugify("openai-GPT 5 (mini)"), "openai-gpt-5-mini");
});

// ---- sign-in ------------------------------------------------------------------

test("role labels: admins first, then Horilla's role", () => {
  assert.equal(roleLabel({ role: "hrexec", is_admin: true }), "Admin");
  assert.equal(roleLabel({ role: "hrexec", is_admin: false }), "HR");
  assert.equal(roleLabel({ role: "manager", is_admin: false }), "Manager");
  assert.equal(roleLabel({ role: "employee", is_admin: false }), "Employee");
});

function fakeStorage() {
  const data = new Map<string, string>();
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  };
}

test("API calls send the session token, and a 401 signs the browser out", async () => {
  Object.assign(globalThis, { localStorage: fakeStorage() });
  const seen: (string | null)[] = [];
  let status = 200;
  globalThis.fetch = (async (_url: string, init: RequestInit) => {
    seen.push(new Headers(init.headers).get("Authorization"));
    return new Response(JSON.stringify({ username: "emma.lee", name: "Emma Lee", role: "employee", is_admin: false }), {
      status,
    });
  }) as typeof fetch;
  setToken("tok123");
  assert.equal((await me()).name, "Emma Lee");
  assert.deepEqual(seen, ["Bearer tok123"]);
  status = 401;
  await assert.rejects(me(), UnauthorizedError);
  assert.equal(getToken(), null);
});

test("a reloaded conversation replaces the screen, pending card included, and keeps streaming into it", () => {
  const busy = chatReducer(initialState, { type: "send", text: "old" });
  const pending = [{ id: "t1", name: "apply_leave", input: { leave_type_id: 1 } }];
  const loaded = chatReducer(busy, {
    type: "load",
    conversation: {
      thread_id: "th9",
      turns: [
        { role: "user", text: "apply" },
        { role: "assistant", parts: [{ kind: "tool", id: "t1", name: "apply_leave", status: "done" }] },
      ],
      pending,
    },
  });
  assert.equal(loaded.threadId, "th9");
  assert.equal(loaded.busy, false);
  assert.deepEqual(loaded.pending, pending);
  assert.equal(loaded.turns.length, 2);
  const next = play(chatReducer(loaded, { type: "resolve", approved: true }), { type: "text", text: "Applied." });
  assert.deepEqual(next.turns[1], {
    role: "assistant",
    parts: [
      { kind: "tool", id: "t1", name: "apply_leave", status: "done" },
      { kind: "text", text: "Applied." },
    ],
  });
});

test("relative times for the conversation list", () => {
  const now = Date.UTC(2026, 10, 18, 12, 0, 0);
  const ago = (s: number) => now / 1000 - s;
  assert.equal(relativeTime(ago(10), now), "just now");
  assert.equal(relativeTime(ago(5 * 60), now), "5 min ago");
  assert.equal(relativeTime(ago(3 * 3600), now), "3 h ago");
  assert.equal(relativeTime(ago(30 * 3600), now), "yesterday");
  assert.equal(relativeTime(ago(6 * 86400), now), "12 Nov");
});
