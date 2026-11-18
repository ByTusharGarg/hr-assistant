"use client";

import type { User } from "@/lib/auth";
import { greeting, quickActions, type QuickAction } from "@/lib/quick";

/** The empty conversation: who you are, and the things people come here to do. */
export function Home({ user, disabled, onAction }: { user: User | null; disabled: boolean; onAction: (a: QuickAction) => void }) {
  // Only read the clock once a user is known: never during the server prerender.
  const hour = user ? new Date().getHours() : 12;
  const actions = quickActions(user ?? { role: "employee", is_admin: false });

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-8 pt-[8vh]">
      <div>
        <h1 className="text-4xl font-extrabold leading-tight tracking-tight sm:text-5xl">
          {user ? greeting(user.name, hour) : "Hello."}
        </h1>
        <p className="mt-3 max-w-[52ch] text-lg text-ink-soft">
          Ask about a policy or your leave. Anything that changes Horilla comes back to you as a slip to approve first.
        </p>
      </div>

      <section aria-labelledby="quick-title">
        <h2 id="quick-title" className="mb-2 text-lg font-bold">
          I want to…
        </h2>
        <ul className="border-t border-rule">
          {actions.map((a) => (
            <li key={a.id} className="border-b border-rule">
              <button
                type="button"
                disabled={disabled}
                onClick={() => onAction(a)}
                className="group flex w-full items-baseline justify-between gap-4 px-1 py-3 text-left hover:bg-sheet disabled:opacity-50"
              >
                <span>
                  <span className="block text-[1.05rem] font-bold group-hover:text-carbon-deep">{a.label}</span>
                  <span className="block text-sm text-ink-soft">{a.hint}</span>
                </span>
                {a.form && <span className="shrink-0 text-sm text-carbon">Opens a form</span>}
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
