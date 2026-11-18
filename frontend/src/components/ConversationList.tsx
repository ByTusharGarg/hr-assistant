import { relativeTime, type Conversation } from "@/lib/chat";

type Props = {
  conversations: Conversation[] | null; // null while loading
  activeId: string | null;
  disabled: boolean;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
};

/** The signed-in user's saved conversations, newest first. */
export function ConversationList({ conversations, activeId, disabled, onOpen, onDelete }: Props) {
  if (conversations === null) {
    return <p className="px-3 py-2 text-xs text-zinc-400">Loading…</p>;
  }
  if (conversations.length === 0) {
    return <p className="px-3 py-2 text-xs text-zinc-500 dark:text-zinc-400">No conversations yet.</p>;
  }
  return (
    <ul className="flex flex-col gap-0.5" aria-label="Conversations">
      {conversations.map((c) => {
        const active = c.id === activeId;
        return (
          <li key={c.id} className="group relative">
            <button
              type="button"
              onClick={() => onOpen(c.id)}
              disabled={disabled}
              aria-current={active ? "true" : undefined}
              className={`w-full rounded-lg py-2 pl-3 pr-8 text-left disabled:opacity-60 ${
                active ? "bg-zinc-200 dark:bg-zinc-800" : "hover:bg-zinc-100 dark:hover:bg-zinc-900"
              }`}
            >
              <span className="block truncate text-sm">{c.title}</span>
              <span className="block text-xs text-zinc-500 dark:text-zinc-400">{relativeTime(c.updated_at)}</span>
            </button>
            <button
              type="button"
              onClick={() => onDelete(c.id)}
              disabled={disabled}
              aria-label={`Delete conversation: ${c.title}`}
              title="Delete"
              className="absolute right-1.5 top-2 rounded-md px-1.5 py-0.5 text-sm text-zinc-400 opacity-0 hover:bg-zinc-200 hover:text-red-600 focus:opacity-100 group-hover:opacity-100 disabled:hidden dark:hover:bg-zinc-800"
            >
              ✕
            </button>
          </li>
        );
      })}
    </ul>
  );
}
