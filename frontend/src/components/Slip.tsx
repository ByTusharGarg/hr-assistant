import type { Part } from "@/lib/chat";
import { describeInput } from "@/lib/chat";
import { formatDate, SLIP_TITLES, slipAction, slipStamp } from "@/lib/quick";

type ToolPart = Extract<Part, { kind: "tool" }>;

const STAMP_TONE = {
  done: "text-stamp",
  cancelled: "text-ink-soft",
  failed: "text-redpen",
};

/** A change to Horilla, shown as a leave slip. While pending it carries the decision
 * buttons; once decided it carries a stamp and stays in the conversation as the record. */
export function Slip({
  part,
  onDecide,
  disabled,
}: {
  part: ToolPart;
  onDecide?: (approved: boolean) => void; // only for the slip awaiting a decision
  disabled?: boolean;
}) {
  const rows = describeInput(part.input ?? {}, part.labels).map((r) => ({ ...r, value: formatDate(r.value) }));
  const stamp = slipStamp(part.name, part.status);
  const pending = part.status === "pending";

  return (
    <section
      aria-label={SLIP_TITLES[part.name] ?? part.name}
      className={`slip max-w-md px-5 pb-4 pt-4 ${pending ? "slip-pending" : ""}`}
    >
      <div className="flex items-start justify-between gap-4">
        <div>
          <h3 className="text-lg font-bold leading-tight">{SLIP_TITLES[part.name] ?? part.name}</h3>
          {pending && <p className="mt-0.5 text-sm text-marigold">Waiting for your approval. Nothing is sent until you approve.</p>}
          {part.status === "running" && <p className="mt-0.5 text-sm text-ink-soft">Sending to Horilla…</p>}
        </div>
        {stamp && (
          <span className={`stamp shrink-0 ${STAMP_TONE[stamp.tone]}`} role="status">
            {stamp.text}
          </span>
        )}
      </div>

      {rows.length > 0 && (
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-5 gap-y-1.5 text-[0.95rem]">
          {rows.map((r) => (
            <div key={r.label} className="contents">
              <dt className="text-ink-soft">{r.label}</dt>
              <dd className="filled break-words">{r.value}</dd>
            </div>
          ))}
        </dl>
      )}

      {pending && onDecide && (
        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            autoFocus
            disabled={disabled}
            onClick={() => onDecide(true)}
            className="rounded-lg bg-carbon px-4 py-2 font-bold text-white hover:bg-carbon-deep disabled:opacity-50 dark:text-paper"
          >
            {slipAction(part.name)}
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() => onDecide(false)}
            className="rounded-lg px-4 py-2 font-medium text-ink-soft ring-1 ring-rule hover:bg-paper hover:text-ink disabled:opacity-50"
          >
            Cancel
          </button>
        </div>
      )}
    </section>
  );
}
