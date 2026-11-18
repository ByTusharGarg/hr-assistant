import type { Conversation } from "@/lib/chat";
import { groupByDay } from "@/lib/quick";

type Props = {
  conversations: Conversation[] | null; // null while loading
  activeId: string | null;
  disabled: boolean;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
};

/** The signed-in user's saved conversations, under Today / Yesterday / This week / Earlier. */
export function ConversationList({ conversations, activeId, disabled, onOpen, onDelete }: Props) {
  if (conversations === null) return <p className="px-3 py-2 text-sm text-ink-soft">Loading conversations…</p>;
  if (conversations.length === 0) {
    return <p className="px-3 py-2 text-sm text-ink-soft">Your conversations will appear here.</p>;
  }
  return (
    <div className="flex flex-col gap-4">
      {groupByDay(conversations).map((group) => (
        <section key={group.label} aria-label={group.label}>
          <h3 className="px-3 pb-1 text-sm font-bold text-ink-soft">{group.label}</h3>
          <ul className="flex flex-col" aria-label={`Conversations, ${group.label}`}>
            {group.items.map((c) => {
              const active = c.id === activeId;
              return (
                <li key={c.id} className="group relative">
                  <button
                    type="button"
                    onClick={() => onOpen(c.id)}
                    disabled={disabled}
                    aria-current={active ? "true" : undefined}
                    className={`w-full rounded-md py-1.5 pl-3 pr-8 text-left text-[0.95rem] disabled:opacity-60 ${
                      active ? "bg-carbon-wash font-bold text-carbon-deep" : "hover:bg-sheet"
                    }`}
                  >
                    <span className="block truncate">{c.title}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => onDelete(c.id)}
                    disabled={disabled}
                    aria-label={`Delete conversation: ${c.title}`}
                    title="Delete"
                    className="absolute right-1 top-1 rounded px-1.5 py-0.5 text-sm text-ink-soft opacity-0 hover:text-redpen focus:opacity-100 group-hover:opacity-100 disabled:hidden"
                  >
                    ✕
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
