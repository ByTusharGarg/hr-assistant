// Chat state and the reducer that turns the backend's SSE events into it.
// Pure functions only, so they run in the browser and under `node --test`.

// labels: readable names for ids in the input, e.g. {"leave_type_id": "Casual Leave"}
export type Action = { id: string; name: string; input: Record<string, unknown>; labels?: Record<string, string> };

export type ServerEvent =
  | { type: "thread"; thread_id: string }
  | { type: "model"; model_id: string; label: string }
  | { type: "text"; text: string }
  | { type: "tool_start"; id: string; name: string; input: Record<string, unknown> }
  | { type: "tool_end"; id: string; name: string; is_error: boolean }
  | { type: "tool_skipped"; id: string; name: string }
  | { type: "confirm"; actions: Action[] }
  | { type: "retry" }
  | { type: "error"; message: string }
  | { type: "done" };

// "pending": a change waiting for Approve / Decline
export type ToolStatus = "pending" | "running" | "done" | "error" | "skipped";
export type Part =
  | { kind: "text"; text: string }
  | { kind: "tool"; id: string; name: string; input?: Record<string, unknown>; labels?: Record<string, string>; status: ToolStatus };

export type AssistantTurn = { role: "assistant"; parts: Part[]; error?: string; model?: string };
export type Turn = { role: "user"; text: string } | AssistantTurn;

export type ChatState = {
  threadId: string | null;
  turns: Turn[];
  pending: Action[] | null; // write actions waiting for Approve / Decline
  busy: boolean;
};

/** A saved conversation, as the sidebar lists it. */
export type Conversation = { id: string; title: string; updated_at: number };
/** A saved conversation reloaded from the server. */
export type SavedConversation = { thread_id: string; turns: Turn[]; pending: Action[] | null };

export type ChatAction =
  | { type: "load"; conversation: SavedConversation }
  | { type: "send"; text: string }
  | { type: "resolve"; approved: boolean }
  | { type: "event"; event: ServerEvent }
  | { type: "failed"; message: string }
  | { type: "reset" };

export const initialState: ChatState = { threadId: null, turns: [], pending: null, busy: false };

/** Apply `fn` to the assistant turn being streamed, creating one if the last turn is the user's. */
function withAssistant(turns: Turn[], fn: (turn: AssistantTurn) => AssistantTurn): Turn[] {
  const last = turns[turns.length - 1];
  if (last?.role === "assistant") return [...turns.slice(0, -1), fn(last)];
  return [...turns, fn({ role: "assistant", parts: [] })];
}

function setToolStatus(parts: Part[], id: string, name: string, status: ToolStatus): Part[] {
  if (parts.some((p) => p.kind === "tool" && p.id === id)) {
    return parts.map((p) => (p.kind === "tool" && p.id === id ? { ...p, status } : p));
  }
  return [...parts, { kind: "tool", id, name, status }];
}

export function reduceEvent(state: ChatState, e: ServerEvent): ChatState {
  const update = (fn: (turn: AssistantTurn) => AssistantTurn) => ({ ...state, turns: withAssistant(state.turns, fn) });
  switch (e.type) {
    case "thread":
      return { ...state, threadId: e.thread_id };
    case "model":
      return update((t) => ({ ...t, model: e.label }));
    case "text":
      return update((t) => {
        const last = t.parts[t.parts.length - 1];
        if (last?.kind === "text") {
          return { ...t, parts: [...t.parts.slice(0, -1), { kind: "text", text: last.text + e.text }] };
        }
        return { ...t, parts: [...t.parts, { kind: "text", text: e.text }] };
      });
    case "retry":
      // The model call is being re-issued: drop the text streamed by the failed attempt,
      // which is everything after the last tool activity.
      return update((t) => {
        let keep = t.parts.length;
        while (keep > 0 && t.parts[keep - 1].kind === "text") keep--;
        return { ...t, parts: t.parts.slice(0, keep) };
      });
    case "tool_start":
      return update((t) => ({
        ...t,
        parts: t.parts.some((p) => p.kind === "tool" && p.id === e.id)
          ? t.parts.map((p) => (p.kind === "tool" && p.id === e.id ? { ...p, input: e.input, status: "running" } : p))
          : [...t.parts, { kind: "tool", id: e.id, name: e.name, input: e.input, status: "running" }],
      }));
    case "tool_end":
      return update((t) => ({ ...t, parts: setToolStatus(t.parts, e.id, e.name, e.is_error ? "error" : "done") }));
    case "tool_skipped":
      return update((t) => ({ ...t, parts: setToolStatus(t.parts, e.id, e.name, "skipped") }));
    case "confirm":
      // Each proposed change goes into the transcript as a pending slip.
      return {
        ...update((t) => ({
          ...t,
          parts: [
            ...t.parts,
            ...e.actions
              .filter((a) => !t.parts.some((p) => p.kind === "tool" && p.id === a.id))
              .map((a): Part => ({
                kind: "tool",
                id: a.id,
                name: a.name,
                input: a.input,
                ...(a.labels ? { labels: a.labels } : {}),
                status: "pending",
              })),
          ],
        })),
        pending: e.actions,
      };
    case "error":
      return update((t) => ({ ...t, error: e.message }));
    case "done":
      return { ...state, busy: false };
  }
}

export function chatReducer(state: ChatState, a: ChatAction): ChatState {
  switch (a.type) {
    case "load":
      return {
        threadId: a.conversation.thread_id,
        turns: a.conversation.turns,
        pending: a.conversation.pending,
        busy: false,
      };
    case "send":
      // A new message while an action is pending declines it on the server; the
      // tool_skipped event that follows marks it in the transcript.
      return { ...state, busy: true, pending: null, turns: [...state.turns, { role: "user", text: a.text }] };
    case "resolve": {
      // The slips leave "pending": a decline is marked right away, an approval runs.
      const ids = new Set((state.pending ?? []).map((a) => a.id));
      const status: ToolStatus = a.approved ? "running" : "skipped";
      const turns = state.turns.map((t) =>
        t.role === "assistant"
          ? { ...t, parts: t.parts.map((p) => (p.kind === "tool" && ids.has(p.id) ? { ...p, status } : p)) }
          : t,
      );
      return { ...state, turns, busy: true, pending: null };
    }
    case "event":
      return reduceEvent(state, a.event);
    case "failed":
      return { ...reduceEvent(state, { type: "error", message: a.message }), busy: false };
    case "reset":
      return initialState;
  }
}

/** "just now", "5 min ago", "3 h ago", "yesterday", "12 Nov": when a conversation was last active. */
export function relativeTime(unixSeconds: number, now: number = Date.now()): string {
  const s = Math.max(0, now / 1000 - unixSeconds);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 2 * 86400) return "yesterday";
  return new Date(unixSeconds * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

// ---- presentation helpers --------------------------------------------------------

export const TOOL_LABELS: Record<string, string> = {
  search_handbook: "Searched the handbook",
  get_my_profile: "Looked up your profile",
  search_employees: "Searched employees",
  get_employee: "Looked up an employee",
  list_leave_types: "Checked leave types",
  get_my_leave_balance: "Checked your leave balance",
  list_my_leave_requests: "Checked your leave requests",
  apply_leave: "Apply for leave",
  list_leave_requests: "Checked team leave requests",
  approve_leave_request: "Approve leave request",
  reject_leave_request: "Reject leave request",
  list_holidays: "Checked holidays",
  clock_in: "Clock in",
  clock_out: "Clock out",
  list_my_attendance: "Checked your attendance",
};

export function toolLabel(name: string): string {
  return TOOL_LABELS[name] ?? name.replaceAll("_", " ");
}

const FIELD_LABELS: Record<string, string> = {
  leave_type_id: "Leave type",
  start_date: "From",
  end_date: "To",
  start_date_breakdown: "First day",
  end_date_breakdown: "Last day",
  description: "Reason",
  leave_request_id: "Request",
  reason: "Reason",
};

const capitalise = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** Turn a tool input into label/value rows for a slip. `names` gives readable values for
 * ids ("Casual Leave" rather than #2) where the server knows them. */
export function describeInput(
  input: Record<string, unknown>,
  names: Record<string, string> = {},
): { label: string; value: string }[] {
  return Object.entries(input)
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => ({
      label: FIELD_LABELS[k] ?? capitalise(k.replaceAll("_", " ")),
      value:
        names[k] ??
        (k.endsWith("_id") ? `#${v}` : typeof v === "string" ? capitalise(v.replaceAll("_", " ")) : JSON.stringify(v)),
    }));
}

/** Rewrite handbook citations like [leave-carry-forward] as links the renderer shows as badges.
 * Leaves real markdown links ([text](url)) and code alone. */
export function linkCitations(markdown: string): string {
  return markdown.replace(/\[([a-z0-9]+(?:-[a-z0-9]+)*)\](?![(:])/g, "[$1](#cite-$1)");
}
