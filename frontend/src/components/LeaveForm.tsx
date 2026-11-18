"use client";

import { useEffect, useRef, useState } from "react";
import { checkLeaveForm, leavePrompt, type DayPart, type LeaveForm as Form } from "@/lib/quick";

const TYPES = ["Casual", "Sick", "Earned", "Compensatory", "Maternity", "Paternity"];
const PARTS: { value: DayPart; label: string }[] = [
  { value: "full_day", label: "Full day" },
  { value: "first_half", label: "First half" },
  { value: "second_half", label: "Second half" },
];

function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** A blank leave slip to fill in. It doesn't apply by itself: it writes the request,
 * and the assistant comes back with a slip to approve. */
export function LeaveForm({ open, onClose, onSubmit }: { open: boolean; onClose: () => void; onSubmit: (prompt: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [form, setForm] = useState<Form>({ type: "Casual", from: "", to: "", firstDay: "full_day", lastDay: "full_day", reason: "" });
  const [errors, setErrors] = useState<string[]>([]);

  useEffect(() => {
    const d = dialog.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);

  const minDate = open ? today() : undefined; // read the clock only when shown, never in the prerender
  // Any edit clears the previous problems; they're checked again on submit.
  const update = (fn: (f: Form) => Form) => {
    setForm(fn);
    setErrors([]);
  };
  const set = <K extends keyof Form>(k: K, v: Form[K]) => update((f) => ({ ...f, [k]: v }));
  const multiDay = form.from && form.to && form.to !== form.from;
  const field = "w-full rounded-md bg-paper px-3 py-2 text-carbon-deep ring-1 ring-rule focus:outline-none focus:ring-2 focus:ring-carbon";

  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="leave-form-title"
      className="slip m-auto w-[min(30rem,calc(100vw-2rem))] p-0 text-ink backdrop:bg-ink/40"
    >
      <form
        method="dialog"
        className="flex flex-col gap-4 p-6"
        onSubmit={(e) => {
          e.preventDefault();
          const problems = checkLeaveForm(form);
          setErrors(problems);
          if (problems.length) return;
          onSubmit(leavePrompt(form));
          onClose();
        }}
      >
        <div>
          <h2 id="leave-form-title" className="text-xl font-bold">
            Apply for leave
          </h2>
          <p className="mt-1 text-sm text-ink-soft">
            The assistant checks your balance and the policy, then shows you the application to approve.
          </p>
        </div>

        <label className="flex flex-col gap-1">
          <span className="text-sm text-ink-soft">Leave type</span>
          <input list="leave-types" value={form.type} onChange={(e) => set("type", e.target.value)} className={field} />
          <datalist id="leave-types">
            {TYPES.map((t) => (
              <option key={t} value={t} />
            ))}
          </datalist>
        </label>

        <div className="grid grid-cols-2 gap-3">
          <label className="flex flex-col gap-1">
            <span className="text-sm text-ink-soft">From</span>
            <input
              type="date"
              min={minDate}
              value={form.from}
              onChange={(e) => update((f) => ({ ...f, from: e.target.value, to: f.to && f.to >= e.target.value ? f.to : e.target.value }))}
              className={field}
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-sm text-ink-soft">To</span>
            <input type="date" min={form.from || minDate} value={form.to} onChange={(e) => set("to", e.target.value)} className={field} />
          </label>
        </div>

        <div className={`grid gap-3 ${multiDay ? "grid-cols-2" : "grid-cols-1"}`}>
          <label className="flex flex-col gap-1">
            <span className="text-sm text-ink-soft">{multiDay ? "First day" : "How much of the day"}</span>
            <select value={form.firstDay} onChange={(e) => set("firstDay", e.target.value as DayPart)} className={field}>
              {PARTS.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
          {multiDay && (
            <label className="flex flex-col gap-1">
              <span className="text-sm text-ink-soft">Last day</span>
              <select value={form.lastDay} onChange={(e) => set("lastDay", e.target.value as DayPart)} className={field}>
                {PARTS.map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>

        <label className="flex flex-col gap-1">
          <span className="text-sm text-ink-soft">Reason (optional)</span>
          <input value={form.reason} maxLength={300} onChange={(e) => set("reason", e.target.value)} className={field} />
        </label>

        {errors.length > 0 && (
          <ul role="alert" className="text-sm text-redpen">
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        )}

        <div className="flex flex-wrap gap-2 pt-1">
          <button type="submit" className="rounded-lg bg-carbon px-4 py-2 font-bold text-white hover:bg-carbon-deep dark:text-paper">
            Prepare application
          </button>
          <button type="button" onClick={onClose} className="rounded-lg px-4 py-2 text-ink-soft ring-1 ring-rule hover:text-ink">
            Cancel
          </button>
        </div>
      </form>
    </dialog>
  );
}
