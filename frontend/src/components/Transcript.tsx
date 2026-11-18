import type { Part, Turn } from "@/lib/chat";
import { toolLabel } from "@/lib/chat";
import { isSlip, progressLabel } from "@/lib/quick";
import { Markdown } from "./Markdown";
import { Slip } from "./Slip";

type ToolPart = Extract<Part, { kind: "tool" }>;
type Group = { kind: "text"; text: string } | { kind: "steps"; steps: ToolPart[] } | { kind: "slip"; part: ToolPart };

/** Consecutive look-ups form one step list; each change is its own slip. */
function groupParts(parts: Part[]): Group[] {
  const groups: Group[] = [];
  for (const p of parts) {
    const last = groups[groups.length - 1];
    if (p.kind === "text") groups.push(p);
    else if (isSlip(p.name)) groups.push({ kind: "slip", part: p });
    else if (last?.kind === "steps") last.steps.push(p);
    else groups.push({ kind: "steps", steps: [p] });
  }
  return groups;
}

/** What the assistant looked up, as a short checklist that fills in while it works. */
function Steps({ steps }: { steps: ToolPart[] }) {
  return (
    <ul className="flex flex-col gap-1 border-l-2 border-rule pl-3 text-sm text-ink-soft" aria-label="What the assistant checked">
      {steps.map((s) => (
        <li key={s.id} className="flex items-center gap-2">
          {s.status === "running" ? (
            <span className="h-2 w-2 animate-pulse rounded-full bg-carbon" aria-hidden />
          ) : (
            <span aria-hidden className={s.status === "error" ? "text-redpen" : "text-stamp"}>
              {s.status === "error" ? "✕" : "✓"}
            </span>
          )}
          <span>
            {s.status === "running" ? `${progressLabel(s.name)}…` : toolLabel(s.name)}
            {s.status === "error" && " (Horilla refused or failed)"}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function Transcript({
  turns,
  busy,
  onDecide,
}: {
  turns: Turn[];
  busy: boolean;
  onDecide: (approved: boolean) => void;
}) {
  return (
    <ol className="flex flex-col gap-7">
      {turns.map((turn, i) =>
        turn.role === "user" ? (
          <li key={i} className="flex justify-end">
            <p className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-carbon-wash px-4 py-2.5 text-ink">
              {turn.text}
            </p>
          </li>
        ) : (
          <li key={i} className="flex flex-col gap-3.5">
            {groupParts(turn.parts).map((g, j) =>
              g.kind === "steps" ? (
                <Steps key={j} steps={g.steps} />
              ) : g.kind === "slip" ? (
                <Slip key={g.part.id} part={g.part} onDecide={onDecide} disabled={busy} />
              ) : (
                <Markdown key={j} text={g.text} />
              ),
            )}
            {turn.error && (
              <p role="alert" className="max-w-xl border-l-2 border-redpen pl-3 text-sm text-redpen">
                {turn.error}
              </p>
            )}
            {turn.model && <p className="text-xs text-ink-soft">Answered by {turn.model}</p>}
          </li>
        ),
      )}
      {busy && turns[turns.length - 1]?.role === "user" && (
        <li className="flex items-center gap-2 text-sm text-ink-soft" aria-label="The assistant is working">
          <span className="h-2 w-2 animate-pulse rounded-full bg-carbon" aria-hidden />
          Reading your question…
        </li>
      )}
    </ol>
  );
}
