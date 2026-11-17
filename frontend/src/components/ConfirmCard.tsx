import type { Action } from "@/lib/chat";
import { describeInput, toolLabel } from "@/lib/chat";

/** Shown when the agent wants to change data in Horilla. Nothing runs until the user approves. */
export function ConfirmCard({
  actions,
  onDecide,
}: {
  actions: Action[];
  onDecide: (approved: boolean) => void;
}) {
  return (
    <section
      aria-label="Confirm action"
      className="rounded-xl border border-amber-300 bg-amber-50 p-4 shadow-sm dark:border-amber-800 dark:bg-amber-950/40"
    >
      <p className="mb-3 text-sm font-medium text-amber-900 dark:text-amber-200">
        {actions.length === 1 ? "The assistant wants to make this change:" : "The assistant wants to make these changes:"}
      </p>
      <ul className="mb-4 flex flex-col gap-3">
        {actions.map((a) => {
          const rows = describeInput(a.input);
          return (
            <li key={a.id} className="rounded-lg bg-white p-3 ring-1 ring-amber-200 dark:bg-zinc-900 dark:ring-amber-900">
              <p className="font-semibold">{toolLabel(a.name)}</p>
              {rows.length > 0 && (
                <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                  {rows.map((r) => (
                    <div key={r.label} className="contents">
                      <dt className="text-zinc-500 dark:text-zinc-400">{r.label}</dt>
                      <dd className="break-words">{r.value}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </li>
          );
        })}
      </ul>
      <div className="flex gap-2">
        <button
          type="button"
          autoFocus
          onClick={() => onDecide(true)}
          className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-600"
        >
          Approve
        </button>
        <button
          type="button"
          onClick={() => onDecide(false)}
          className="rounded-lg bg-white px-4 py-2 text-sm font-medium ring-1 ring-zinc-300 hover:bg-zinc-50 dark:bg-zinc-900 dark:ring-zinc-700 dark:hover:bg-zinc-800"
        >
          Decline
        </button>
      </div>
    </section>
  );
}
