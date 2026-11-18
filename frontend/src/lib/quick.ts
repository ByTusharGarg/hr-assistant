// What the home screen offers and how the transcript words things. Shared by the web app
// and the mobile app (which imports this file directly), so pure functions only.

import type { Conversation } from "./chat";

type Who = { name: string; role: string; is_admin: boolean };

export type QuickAction = {
  id: string;
  label: string; // what the user wants to do, in their words
  hint: string; // one line on what happens
  prompt?: string; // sent as a message
  form?: "leave"; // opens the leave form instead
};

/** True for users who decide other people's leave. */
export function decidesLeave(user: Pick<Who, "role" | "is_admin">): boolean {
  return user.is_admin || user.role === "manager" || user.role === "hrexec";
}

/** The "I want to…" list, for this user's role. */
export function quickActions(user: Pick<Who, "role" | "is_admin">): QuickAction[] {
  const actions: QuickAction[] = [
    { id: "apply", label: "Apply for leave", hint: "Fill in the dates; you approve the slip before it's sent", form: "leave" },
    { id: "balance", label: "See my leave balance", hint: "Days left for each type of leave", prompt: "How much leave do I have left?" },
    { id: "requests", label: "Check my requests", hint: "Status of the leave you've applied for", prompt: "Show my leave requests and their status." },
  ];
  if (decidesLeave(user)) {
    actions.splice(1, 0, {
      id: "team",
      label: "Review my team's requests",
      hint: "Requests waiting for your decision",
      prompt: "Show my team's leave requests waiting for approval.",
    });
  }
  actions.push(
    { id: "policy", label: "Ask about a policy", hint: "Answers quote the handbook section they come from", prompt: "What does the handbook say about carrying forward unused leave?" },
    { id: "clock", label: "Clock in", hint: "Starts today's attendance; you confirm first", prompt: "Clock me in." },
  );
  return actions;
}

/** "Good morning, Emma." */
export function greeting(name: string, hour: number): string {
  const first = name.trim().split(/\s+/)[0] || "there";
  const part = hour < 5 ? "Good evening" : hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  return `${part}, ${first}.`;
}

export type DayGroup = { label: string; items: Conversation[] };

/** Conversations under "Today", "Yesterday", "This week" and "Earlier", newest first. */
export function groupByDay(conversations: Conversation[], now: Date = new Date()): DayGroup[] {
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000;
  const day = 86400;
  const bucket = (t: number) =>
    t >= startOfToday ? "Today" : t >= startOfToday - day ? "Yesterday" : t >= startOfToday - 6 * day ? "This week" : "Earlier";
  const groups: DayGroup[] = [];
  for (const c of [...conversations].sort((a, b) => b.updated_at - a.updated_at)) {
    const label = bucket(c.updated_at);
    const last = groups[groups.length - 1];
    if (last?.label === label) last.items.push(c);
    else groups.push({ label, items: [c] });
  }
  return groups;
}

export type DayPart = "full_day" | "first_half" | "second_half";
export type LeaveForm = { type: string; from: string; to: string; firstDay: DayPart; lastDay: DayPart; reason: string };

const PART_WORDS: Record<DayPart, string> = { full_day: "full day", first_half: "first half", second_half: "second half" };

/** Problems with a leave form, as messages; empty when it can be sent. Dates are YYYY-MM-DD. */
export function checkLeaveForm(f: LeaveForm): string[] {
  const errors: string[] = [];
  if (!f.type.trim()) errors.push("Choose a leave type.");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(f.from)) errors.push("Pick a start date.");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(f.to)) errors.push("Pick an end date.");
  else if (f.from && f.to < f.from) errors.push("The end date is before the start date.");
  return errors;
}

/** The message the leave form sends. The agent finds the leave type and proposes a slip. */
export function leavePrompt(f: LeaveForm): string {
  const type = f.type.trim().toLowerCase().replace(/\s*leave$/, "");
  const single = f.from === f.to;
  const when = single
    ? `on ${f.from} (${PART_WORDS[f.firstDay]})`
    : `from ${f.from} (${PART_WORDS[f.firstDay]}) to ${f.to} (${PART_WORDS[f.lastDay]})`;
  const reason = f.reason.trim() ? ` Reason: ${f.reason.trim()}` : "";
  return `Apply for ${type} leave ${when}.${reason}`;
}

/** Tools that change data in Horilla, shown as slips with a stamp. */
export const SLIP_TITLES: Record<string, string> = {
  apply_leave: "Leave application",
  approve_leave_request: "Approve a leave request",
  reject_leave_request: "Reject a leave request",
  clock_in: "Clock in",
  clock_out: "Clock out",
};

const SLIP_VERBS: Record<string, [action: string, done: string]> = {
  apply_leave: ["Send application", "Sent"],
  approve_leave_request: ["Approve request", "Approved"],
  reject_leave_request: ["Reject request", "Rejected"],
  clock_in: ["Clock in", "Clocked in"],
  clock_out: ["Clock out", "Clocked out"],
};

/** The approve button says what happens, e.g. "Send application". */
export function slipAction(toolName: string): string {
  return SLIP_VERBS[toolName]?.[0] ?? "Approve";
}

/** The stamp a decided slip carries, or null while it's still open or running. */
export function slipStamp(toolName: string, status: string): { text: string; tone: "done" | "cancelled" | "failed" } | null {
  if (status === "done") return { text: SLIP_VERBS[toolName]?.[1] ?? "Done", tone: "done" };
  if (status === "skipped") return { text: "Cancelled", tone: "cancelled" };
  if (status === "error") return { text: "Failed", tone: "failed" };
  return null;
}

export function isSlip(toolName: string): boolean {
  return toolName in SLIP_TITLES;
}

const PROGRESS: Record<string, string> = {
  search_handbook: "Reading the handbook",
  get_my_profile: "Looking up your profile",
  search_employees: "Searching employees",
  get_employee: "Looking up an employee",
  list_leave_types: "Checking leave types",
  get_my_leave_balance: "Checking your leave balance",
  list_my_leave_requests: "Checking your leave requests",
  list_leave_requests: "Checking team leave requests",
  list_holidays: "Checking holidays",
  list_my_attendance: "Checking your attendance",
};

/** What a read-only step says while it runs, e.g. "Checking your leave balance". */
export function progressLabel(toolName: string): string {
  return PROGRESS[toolName] ?? toolName.replaceAll("_", " ");
}

/** "leave-carry-forward" -> "Leave carry forward", until the section's own title is loaded. */
export function citationLabel(id: string): string {
  const words = id.replaceAll("-", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Dates in a value read naturally: "2026-12-15" -> "15 Dec 2026", also inside longer text
 * ("Emma Lee: Sick Leave, 2026-11-28 to 2026-11-29"). Everything else is left alone. */
export function formatDate(value: string): string {
  return value.replace(/(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d-])/g, (whole, y, mo, d) =>
    Number(mo) >= 1 && Number(mo) <= 12 ? `${Number(d)} ${MONTHS[Number(mo) - 1]} ${y}` : whole,
  );
}
