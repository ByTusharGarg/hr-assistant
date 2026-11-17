import type { Part, ToolStatus, Turn } from "@/lib/chat";
import { toolLabel } from "@/lib/chat";
import { Markdown } from "./Markdown";

const STATUS_STYLE: Record<ToolStatus, string> = {
  running: "text-zinc-600 ring-zinc-200 dark:text-zinc-300 dark:ring-zinc-700",
  done: "text-zinc-600 ring-zinc-200 dark:text-zinc-300 dark:ring-zinc-700",
  error: "text-red-700 ring-red-200 dark:text-red-300 dark:ring-red-900",
  skipped: "text-amber-700 ring-amber-200 line-through dark:text-amber-300 dark:ring-amber-900",
};

function ToolChip({ part }: { part: Extract<Part, { kind: "tool" }> }) {
  const icon = { running: "", done: "✓", error: "!", skipped: "✕" }[part.status];
  const suffix = { running: "", done: "", error: " (failed)", skipped: " (declined)" }[part.status];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 text-xs ring-1 dark:bg-zinc-900 ${STATUS_STYLE[part.status]}`}
    >
      {part.status === "running" ? (
        <span className="h-2 w-2 animate-pulse rounded-full bg-sky-500" aria-hidden />
      ) : (
        <span aria-hidden>{icon}</span>
      )}
      {toolLabel(part.name)}
      {suffix}
    </span>
  );
}

/** Consecutive tool parts are shown together as one row of chips. */
function groupParts(parts: Part[]) {
  const groups: ({ kind: "text"; text: string } | { kind: "tools"; tools: Extract<Part, { kind: "tool" }>[] })[] = [];
  for (const p of parts) {
    const last = groups[groups.length - 1];
    if (p.kind === "tool") {
      if (last?.kind === "tools") last.tools.push(p);
      else groups.push({ kind: "tools", tools: [p] });
    } else {
      groups.push(p);
    }
  }
  return groups;
}

export function Transcript({ turns, busy }: { turns: Turn[]; busy: boolean }) {
  return (
    <ol className="flex flex-col gap-6">
      {turns.map((turn, i) =>
        turn.role === "user" ? (
          <li key={i} className="flex justify-end">
            <p className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-sky-600 px-4 py-2.5 text-white">
              {turn.text}
            </p>
          </li>
        ) : (
          <li key={i} className="flex flex-col gap-3">
            {groupParts(turn.parts).map((g, j) =>
              g.kind === "tools" ? (
                <div key={j} className="flex flex-wrap gap-2">
                  {g.tools.map((t) => (
                    <ToolChip key={t.id} part={t} />
                  ))}
                </div>
              ) : (
                <Markdown key={j} text={g.text} />
              ),
            )}
            {turn.model && <p className="text-xs text-zinc-400 dark:text-zinc-500">{turn.model}</p>}
            {turn.error && (
              <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-950 dark:text-red-200">
                {turn.error}
              </p>
            )}
          </li>
        ),
      )}
      {busy && turns[turns.length - 1]?.role === "user" && (
        <li className="flex gap-1 py-2" aria-label="Assistant is thinking">
          {[0, 150, 300].map((d) => (
            <span key={d} className="h-2 w-2 animate-bounce rounded-full bg-zinc-400" style={{ animationDelay: `${d}ms` }} />
          ))}
        </li>
      )}
    </ol>
  );
}
