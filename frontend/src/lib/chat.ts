// Chat state and the reducer that turns the backend's SSE events into it.
// Pure functions only, so they run in the browser and under `node --test`.

export type Action = { id: string; name: string; input: Record<string, unknown> };

export type ServerEvent =
  | { type: "thread"; thread_id: string }
  | { type: "text"; text: string }
  | { type: "tool_start"; id: string; name: string; input: Record<string, unknown> }
  | { type: "tool_end"; id: string; name: string; is_error: boolean }
  | { type: "tool_skipped"; id: string; name: string }
  | { type: "confirm"; actions: Action[] }
  | { type: "retry" }
  | { type: "error"; message: string }
  | { type: "done" };

export type ToolStatus = "running" | "done" | "error" | "skipped";
export type Part =
  | { kind: "text"; text: string }
  | { kind: "tool"; id: string; name: string; input?: Record<string, unknown>; status: ToolStatus };

export type Turn =
  | { role: "user"; text: string }
  | { role: "assistant"; parts: Part[]; error?: string };

export type ChatState = {
  threadId: string | null;
  turns: Turn[];
  pending: Action[] | null; // write actions waiting for Approve / Decline
  busy: boolean;
};

export type ChatAction =
  | { type: "send"; text: string }
  | { type: "resolve"; approved: boolean }
  | { type: "event"; event: ServerEvent }
  | { type: "failed"; message: string }
  | { type: "reset" };

export const initialState: ChatState = { threadId: null, turns: [], pending: null, busy: false };

/** Apply `fn` to the assistant turn being streamed, creating one if the last turn is the user's. */
function withAssistant(turns: Turn[], fn: (parts: Part[], error?: string) => { parts: Part[]; error?: string }): Turn[] {
  const last = turns[turns.length - 1];
  const build = ({ parts, error }: { parts: Part[]; error?: string }): Turn =>
    error === undefined ? { role: "assistant", parts } : { role: "assistant", parts, error };
  if (last?.role === "assistant") {
    return [...turns.slice(0, -1), build(fn(last.parts, last.error))];
  }
  return [...turns, build(fn([]))];
}

function setToolStatus(parts: Part[], id: string, name: string, status: ToolStatus): Part[] {
  if (parts.some((p) => p.kind === "tool" && p.id === id)) {
    return parts.map((p) => (p.kind === "tool" && p.id === id ? { ...p, status } : p));
  }
  return [...parts, { kind: "tool", id, name, status }];
}

export function reduceEvent(state: ChatState, e: ServerEvent): ChatState {
  switch (e.type) {
    case "thread":
      return { ...state, threadId: e.thread_id };
    case "text":
      return {
        ...state,
        turns: withAssistant(state.turns, (parts, error) => {
          const last = parts[parts.length - 1];
          if (last?.kind === "text") {
            return { parts: [...parts.slice(0, -1), { kind: "text", text: last.text + e.text }], error };
          }
          return { parts: [...parts, { kind: "text", text: e.text }], error };
        }),
      };
    case "retry": {
      // The model call is being re-issued: drop the text streamed by the failed attempt,
      // which is everything after the last tool activity.
      return {
        ...state,
        turns: withAssistant(state.turns, (parts, error) => {
          let keep = parts.length;
          while (keep > 0 && parts[keep - 1].kind === "text") keep--;
          return { parts: parts.slice(0, keep), error };
        }),
      };
    }
    case "tool_start":
      return {
        ...state,
        turns: withAssistant(state.turns, (parts, error) => ({
          parts: [...parts, { kind: "tool", id: e.id, name: e.name, input: e.input, status: "running" }],
          error,
        })),
      };
    case "tool_end":
      return {
        ...state,
        turns: withAssistant(state.turns, (parts, error) => ({
          parts: setToolStatus(parts, e.id, e.name, e.is_error ? "error" : "done"),
          error,
        })),
      };
    case "tool_skipped":
      return {
        ...state,
        turns: withAssistant(state.turns, (parts, error) => ({ parts: setToolStatus(parts, e.id, e.name, "skipped"), error })),
      };
    case "confirm":
      return { ...state, pending: e.actions };
    case "error":
      return { ...state, turns: withAssistant(state.turns, (parts) => ({ parts, error: e.message })) };
    case "done":
      return { ...state, busy: false };
  }
}

export function chatReducer(state: ChatState, a: ChatAction): ChatState {
  switch (a.type) {
    case "send":
      // A new message while an action is pending declines it on the server; the
      // tool_skipped event that follows marks it in the transcript.
      return { ...state, busy: true, pending: null, turns: [...state.turns, { role: "user", text: a.text }] };
    case "resolve":
      return { ...state, busy: true, pending: null };
    case "event":
      return reduceEvent(state, a.event);
    case "failed":
      return { ...reduceEvent(state, { type: "error", message: a.message }), busy: false };
    case "reset":
      return initialState;
  }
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

/** Turn a tool input into label/value rows for the confirmation card. */
export function describeInput(input: Record<string, unknown>): { label: string; value: string }[] {
  return Object.entries(input)
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => ({
      label: FIELD_LABELS[k] ?? k.replaceAll("_", " "),
      value: k.endsWith("_id") ? `#${v}` : typeof v === "string" ? v.replaceAll("_", " ") : JSON.stringify(v),
    }));
}

/** Rewrite handbook citations like [leave-carry-forward] as links the renderer shows as badges.
 * Leaves real markdown links ([text](url)) and code alone. */
export function linkCitations(markdown: string): string {
  return markdown.replace(/\[([a-z0-9]+(?:-[a-z0-9]+)*)\](?![(:])/g, "[$1](#cite-$1)");
}
