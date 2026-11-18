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
import {
  checkLeaveForm,
  citationLabel,
  formatDate,
  greeting,
  groupByDay,
  leavePrompt,
  quickActions,
} from "../src/lib/quick.ts";
import { utf8Decoder } from "../src/lib/sse.ts";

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
  assert.deepEqual(turn.parts[0], { kind: "tool", id: "x", name: "apply_leave", input: actions[0].input, status: "skipped" });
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
    { label: "First day", value: "First half" },
  ]);
  // Names from the server replace ids
  assert.deepEqual(describeInput({ leave_type_id: 2 }, { leave_type_id: "Casual Leave" }), [
    { label: "Leave type", value: "Casual Leave" },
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

test("pickModel prefers a model that can answer", () => {
  const settings = {
    providers: [],
    efforts: [],
    default_model: "opus",
    models: [
      { id: "opus", label: "Opus", provider: "anthropic", model: "claude-opus-5-5", effort: null, available: true },
      { id: "gpt", label: "GPT", provider: "openai", model: "gpt-5", effort: null, available: false },
    ],
  };
  assert.equal(pickModel(settings, "gpt"), "opus"); // remembered, but it has no API key now
  assert.equal(pickModel(settings, "deleted"), "opus");
  assert.equal(pickModel(settings, null), "opus");
  const withGptKey = { ...settings, models: settings.models.map((m) => ({ ...m, available: true })) };
  assert.equal(pickModel(withGptKey, "gpt"), "gpt");
  // The default has no key: preselect the first model that has one, so Send works.
  const noDefaultKey = { ...settings, default_model: "gpt", models: settings.models.map((m) => ({ ...m, available: m.id === "opus" })) };
  assert.equal(pickModel(noDefaultKey, null), "opus");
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
        { role: "assistant", parts: [{ kind: "tool", id: "t1", name: "apply_leave", status: "pending" }] },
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
      { kind: "tool", id: "t1", name: "apply_leave", status: "running" },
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

test("a proposed change becomes a pending slip, then runs once approved", () => {
  let s = chatReducer(initialState, { type: "send", text: "apply" });
  const actions = [{ id: "x", name: "apply_leave", input: { start_date: "2026-12-15" } }];
  s = play(s, { type: "text", text: "Here it is." }, { type: "confirm", actions }, { type: "done" });
  const slip = () => {
    const t = s.turns[1];
    assert.ok(t.role === "assistant");
    return t.parts.find((p) => p.kind === "tool");
  };
  assert.deepEqual(slip(), { kind: "tool", id: "x", name: "apply_leave", input: actions[0].input, status: "pending" });
  s = chatReducer(s, { type: "resolve", approved: true });
  assert.equal(slip()?.status, "running");
  s = play(s, { type: "tool_start", id: "x", name: "apply_leave", input: actions[0].input },
    { type: "tool_end", id: "x", name: "apply_leave", is_error: false });
  assert.equal(slip()?.status, "done");
  const t = s.turns[1];
  assert.ok(t.role === "assistant");
  assert.equal(t.parts.filter((p) => p.kind === "tool").length, 1); // no duplicate
});

test("quick actions follow the role", () => {
  const ids = (role: string, is_admin = false) => quickActions({ role, is_admin }).map((a) => a.id);
  assert.ok(!ids("employee").includes("team"));
  assert.equal(ids("manager")[1], "team");
  assert.ok(ids("employee", true).includes("team"));
  assert.equal(quickActions({ role: "employee", is_admin: false })[0].form, "leave");
});

test("greeting uses the first name and the time of day", () => {
  assert.equal(greeting("Emma Lee", 9), "Good morning, Emma.");
  assert.equal(greeting("Emma Lee", 14), "Good afternoon, Emma.");
  assert.equal(greeting("Emma Lee", 20), "Good evening, Emma.");
});

test("conversations group by day", () => {
  const now = new Date(2026, 10, 18, 15, 0, 0);
  const at = (d: number, h: number) => new Date(2026, 10, d, h).getTime() / 1000;
  const groups = groupByDay(
    [
      { id: "a", title: "A", updated_at: at(18, 9) },
      { id: "b", title: "B", updated_at: at(17, 22) },
      { id: "c", title: "C", updated_at: at(14, 9) },
      { id: "d", title: "D", updated_at: at(2, 9) },
      { id: "e", title: "E", updated_at: at(18, 14) },
    ],
    now,
  );
  assert.deepEqual(groups.map((g) => [g.label, g.items.map((c) => c.id).join("")]), [
    ["Today", "ea"],
    ["Yesterday", "b"],
    ["This week", "c"],
    ["Earlier", "d"],
  ]);
});

test("the leave form writes a clear request and catches mistakes", () => {
  const form = { type: "Casual", from: "2026-12-15", to: "2026-12-15", firstDay: "first_half" as const, lastDay: "full_day" as const, reason: "Family function" };
  assert.equal(leavePrompt(form), "Apply for casual leave on 2026-12-15 (first half). Reason: Family function");
  assert.equal(
    leavePrompt({ ...form, type: "Sick leave", to: "2026-12-17", reason: "" }),
    "Apply for sick leave from 2026-12-15 (first half) to 2026-12-17 (full day).",
  );
  assert.deepEqual(checkLeaveForm(form), []);
  assert.deepEqual(checkLeaveForm({ ...form, type: " ", to: "2026-12-01" }), [
    "Choose a leave type.",
    "The end date is before the start date.",
  ]);
});

test("labels for citations and dates", () => {
  assert.equal(citationLabel("leave-carry-forward"), "Leave carry forward");
  assert.equal(formatDate("2026-12-15"), "15 Dec 2026");
  assert.equal(formatDate("soon"), "soon");
  assert.equal(formatDate("Emma Lee: Sick Leave, 2026-11-28 to 2026-11-29"), "Emma Lee: Sick Leave, 28 Nov 2026 to 29 Nov 2026");
});

test("the fallback UTF-8 decoder handles characters split across chunks", () => {
  const saved = globalThis.TextDecoder;
  // @ts-expect-error: simulate a runtime without TextDecoder
  delete globalThis.TextDecoder;
  try {
    const decode = utf8Decoder();
    const bytes = new TextEncoder().encode("15–17 Dec ₹ 🙂");
    let out = "";
    for (let i = 0; i < bytes.length; i += 3) out += decode(bytes.slice(i, i + 3), false);
    out += decode(undefined, true);
    assert.equal(out, "15–17 Dec ₹ 🙂");
  } finally {
    globalThis.TextDecoder = saved;
  }
});
