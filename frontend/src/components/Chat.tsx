"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useReducer, useRef, useState } from "react";
import { chatReducer, initialState, type Conversation, type ServerEvent } from "@/lib/chat";
import {
  API_URL,
  confirmActions,
  deleteConversation,
  getConversation,
  getSettings,
  listConversations,
  logout,
  me,
  sendMessage,
} from "@/lib/api";
import { getToken, roleLabel, UnauthorizedError, type User } from "@/lib/auth";
import type { QuickAction } from "@/lib/quick";
import { pickModel, type SettingsData } from "@/lib/settings";
import { ConversationList } from "./ConversationList";
import { Home } from "./Home";
import { LeaveForm } from "./LeaveForm";
import { Transcript } from "./Transcript";

const MODEL_KEY = "hr-assistant:model";

function remembered(): string | null {
  try {
    return localStorage.getItem(MODEL_KEY);
  } catch {
    return null;
  }
}

type Status = { state: "checking" } | { state: "up"; settings: SettingsData; user: User } | { state: "down" };

export function Chat() {
  const router = useRouter();
  const [state, dispatch] = useReducer(chatReducer, initialState);
  const [draft, setDraft] = useState("");
  const [status, setStatus] = useState<Status>({ state: "checking" });
  const [modelId, setModelId] = useState<string | null>(null);
  const stateRef = useRef(state);
  const modelRef = useRef(modelId);
  const bottomRef = useRef<HTMLDivElement>(null);
  const sessionRef = useRef<string | null>(null); // the session the shown conversation belongs to
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [conversations, setConversations] = useState<Conversation[] | null>(null);
  const [showList, setShowList] = useState(false); // the list on small screens
  const [leaveFormOpen, setLeaveFormOpen] = useState(false);
  const openingRef = useRef<string | null>(null); // conversation in the URL, being loaded

  useEffect(() => {
    stateRef.current = state;
    modelRef.current = modelId;
  }, [state, modelId]);

  // Check the session and load models and conversations. This also re-runs when the user
  // comes back from another page (Settings, or signing in as someone else).
  useEffect(() => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    if (sessionRef.current !== token) {
      if (sessionRef.current) dispatch({ type: "reset" });
      sessionRef.current = token;
    }
    // A conversation named in the URL (?c=<id>) is reopened, e.g. after a reload.
    const fromUrl = new URLSearchParams(window.location.search).get("c");
    if (fromUrl && !stateRef.current.threadId) openingRef.current = fromUrl;
    let live = true;
    Promise.all([me(), getSettings(), listConversations()])
      .then(([user, settings, list]) => {
        if (!live) return;
        setStatus({ state: "up", settings, user });
        setModelId((current) => pickModel(settings, current ?? remembered()));
        setConversations(list);
        const opening = openingRef.current;
        if (!opening) return;
        return getConversation(opening)
          .then((saved) => {
            if (live && saved) dispatch({ type: "load", conversation: saved });
          })
          .finally(() => {
            openingRef.current = null;
            // not found (deleted, or someone else's): drop it from the URL
            if (live && !stateRef.current.threadId) window.history.replaceState(null, "", window.location.pathname);
          });
      })
      .catch((e) => {
        if (!live) return;
        if (e instanceof UnauthorizedError) router.replace("/login");
        else setStatus({ state: "down" });
      });
    return () => {
      live = false;
    };
  }, [router]);

  // Keep the open conversation in the URL, so a reload (or a bookmark) brings it back.
  useEffect(() => {
    if (!state.threadId && openingRef.current) return;
    const search = state.threadId ? `?c=${encodeURIComponent(state.threadId)}` : "";
    if (window.location.search !== search) {
      window.history.replaceState(null, "", search || window.location.pathname);
    }
  }, [state.threadId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [state.turns, state.pending]);

  function chooseModel(id: string) {
    setModelId(id);
    try {
      localStorage.setItem(MODEL_KEY, id);
    } catch {
      // storage unavailable: the choice still applies for this session
    }
  }

  /** Feed a stream of server events into the reducer; report a dropped connection. */
  async function consume(events: AsyncGenerator<ServerEvent>) {
    let finished = false;
    try {
      for await (const event of events) {
        if (event.type === "done") finished = true;
        dispatch({ type: "event", event });
      }
      if (!finished) dispatch({ type: "failed", message: "The connection to the assistant dropped. Send your message again." });
    } catch (e) {
      if (e instanceof UnauthorizedError) {
        dispatch({ type: "failed", message: e.message });
        router.replace("/login");
        return;
      }
      dispatch({ type: "failed", message: `Can't reach the assistant at ${API_URL}. Check that the backend is running.` });
      setStatus({ state: "down" });
    }
  }

  async function refreshList() {
    try {
      setConversations(await listConversations());
    } catch {
      // keep the current list; the next action will report a real problem
    }
  }

  async function openConversation(id: string) {
    setShowList(false);
    if (stateRef.current.busy) return;
    try {
      const saved = await getConversation(id);
      if (saved) dispatch({ type: "load", conversation: saved });
      else {
        dispatch({ type: "reset" });
        setConversations((list) => list?.filter((c) => c.id !== id) ?? list);
      }
    } catch (e) {
      if (e instanceof UnauthorizedError) router.replace("/login");
    } finally {
      openingRef.current = null;
    }
  }

  async function removeConversation(id: string) {
    const title = conversations?.find((c) => c.id === id)?.title ?? "this conversation";
    if (!window.confirm(`Delete "${title}"? This can't be undone.`)) return;
    try {
      await deleteConversation(id);
    } catch (e) {
      if (e instanceof UnauthorizedError) router.replace("/login");
      return;
    }
    if (stateRef.current.threadId === id) dispatch({ type: "reset" });
    setConversations((list) => list?.filter((c) => c.id !== id) ?? list);
  }

  function newChat() {
    setShowList(false);
    dispatch({ type: "reset" });
    inputRef.current?.focus();
  }

  async function signOut() {
    await logout();
    dispatch({ type: "reset" });
    setConversations(null);
    sessionRef.current = null;
    setStatus({ state: "checking" });
    router.replace("/login");
  }

  async function send(text: string) {
    const message = text.trim();
    if (!message || stateRef.current.busy) return;
    setDraft("");
    const { pending, threadId } = stateRef.current;
    if (pending && threadId) {
      // Typing a new message instead of answering the slip cancels it first,
      // so its result stays with the turn that asked for it.
      dispatch({ type: "resolve", approved: false });
      await consume(confirmActions(threadId, false));
    }
    dispatch({ type: "send", text: message });
    await consume(sendMessage(message, stateRef.current.threadId ?? threadId, modelRef.current));
    void refreshList();
    inputRef.current?.focus();
  }

  async function decide(approved: boolean) {
    const { threadId } = stateRef.current;
    if (!threadId) return;
    dispatch({ type: "resolve", approved });
    await consume(confirmActions(threadId, approved));
    void refreshList();
    inputRef.current?.focus();
  }

  function quickAction(a: QuickAction) {
    if (a.form === "leave") setLeaveFormOpen(true);
    else if (a.prompt) void send(a.prompt);
  }

  const empty = state.turns.length === 0;
  const models = status.state === "up" ? status.settings.models : [];
  const user = status.state === "up" ? status.user : null;
  const selected = models.find((m) => m.id === modelId);
  const noUsableModel = status.state === "up" && !models.some((m) => m.available);
  const canSend = !state.busy && !!selected?.available;

  return (
    <div className="flex h-dvh">
      {showList && (
        <button
          type="button"
          aria-label="Close conversations"
          onClick={() => setShowList(false)}
          className="fixed inset-0 z-20 bg-ink/30 md:hidden"
        />
      )}
      <aside
        id="conversations"
        className={`${
          showList ? "fixed inset-y-0 left-0 z-30 flex shadow-xl" : "hidden"
        } w-72 shrink-0 flex-col border-r border-rule bg-paper md:static md:flex md:shadow-none`}
      >
        <div className="flex items-center gap-2.5 px-4 pb-3 pt-4">
          <span aria-hidden className="grid h-8 w-8 place-items-center rounded-md bg-carbon text-sm font-extrabold text-white dark:text-paper">
            HR
          </span>
          <span className="text-lg font-extrabold tracking-tight">HR Assistant</span>
        </div>
        <div className="px-3 pb-3">
          <button
            type="button"
            onClick={newChat}
            disabled={state.busy}
            className="w-full rounded-lg border border-dashed border-carbon/50 px-3 py-2 text-left font-bold text-carbon hover:bg-carbon-wash disabled:opacity-50"
          >
            + New conversation
          </button>
        </div>
        <nav className="min-h-0 flex-1 overflow-y-auto px-2 pb-4" aria-label="Conversations">
          <ConversationList
            conversations={conversations}
            activeId={state.threadId}
            disabled={state.busy}
            onOpen={openConversation}
            onDelete={removeConversation}
          />
        </nav>
        <div className="border-t border-rule px-4 py-3">
          {user ? (
            <>
              <p className="font-bold leading-tight">{user.name}</p>
              <p className="text-sm text-ink-soft">{roleLabel(user)}</p>
              <div className="mt-2 flex gap-3 text-sm">
                {user.is_admin && (
                  <Link href="/settings" className="text-carbon underline underline-offset-2">
                    Settings
                  </Link>
                )}
                <button type="button" onClick={signOut} disabled={state.busy} className="text-ink-soft underline underline-offset-2 hover:text-ink">
                  Sign out
                </button>
              </div>
            </>
          ) : (
            <p className="text-sm text-ink-soft">{status.state === "down" ? "Backend offline" : "Connecting…"}</p>
          )}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between gap-3 border-b border-rule px-4 py-2.5 md:hidden">
          <button
            type="button"
            onClick={() => setShowList(true)}
            aria-expanded={showList}
            aria-controls="conversations"
            className="rounded-md px-2.5 py-1.5 font-bold ring-1 ring-rule"
          >
            Conversations
          </button>
          <button type="button" onClick={newChat} disabled={state.busy || empty} className="rounded-md px-2.5 py-1.5 text-carbon ring-1 ring-rule disabled:opacity-40">
            New
          </button>
        </header>

        <main className="flex-1 overflow-y-auto">
          <div className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-6 sm:px-6">
            {status.state === "down" && (
              <p role="alert" className="border-l-2 border-redpen pl-3 text-redpen">
                Can&apos;t reach the assistant at {API_URL}. Check that the backend is running, then reload.
              </p>
            )}
            {noUsableModel && (
              <p className="border-l-2 border-marigold pl-3 text-ink">
                No model has an API key yet.{" "}
                {user?.is_admin ? (
                  <Link href="/settings" className="font-bold text-carbon underline">
                    Add one in Settings
                  </Link>
                ) : (
                  "Ask an admin to add one in Settings."
                )}
              </p>
            )}
            {empty ? (
              <Home user={user} disabled={!canSend} onAction={quickAction} />
            ) : (
              <Transcript turns={state.turns} busy={state.busy} onDecide={decide} />
            )}
            <div ref={bottomRef} />
          </div>
        </main>

        <footer className="px-4 pb-4 pt-2 sm:px-6">
          <form
            className="mx-auto max-w-3xl rounded-2xl bg-sheet p-2 shadow-[0_1px_0_var(--rule),0_10px_30px_-18px_rgb(28_35_64/0.5)] ring-1 ring-rule focus-within:ring-2 focus-within:ring-carbon"
            onSubmit={(e) => {
              e.preventDefault();
              send(draft);
            }}
          >
            <label htmlFor="message" className="sr-only">
              Message
            </label>
            <textarea
              id="message"
              ref={inputRef}
              rows={1}
              value={draft}
              maxLength={4000}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  send(draft);
                }
              }}
              placeholder={state.pending ? "Or type a reply (this cancels the slip above)…" : "Ask about leave, policy or your team…"}
              className="field-sizing-content block max-h-40 min-h-11 w-full resize-none bg-transparent px-3 py-2 text-[1.05rem] outline-none placeholder:text-ink-soft focus-visible:outline-none"
            />
            <div className="flex items-center justify-between gap-2 px-1">
              {models.length > 0 ? (
                <label className="flex min-w-0 items-center gap-1.5 text-sm text-ink-soft">
                  <span className="shrink-0">Model</span>
                  <select
                    id="model"
                    aria-label="Model for this message"
                    value={modelId ?? ""}
                    onChange={(e) => chooseModel(e.target.value)}
                    className="min-w-0 max-w-56 truncate rounded-md bg-paper px-2 py-1 text-ink outline-none ring-1 ring-rule focus:ring-2 focus:ring-carbon"
                  >
                    {models.map((m) => (
                      <option key={m.id} value={m.id} disabled={!m.available}>
                        {m.label}
                        {m.available ? "" : " (no API key)"}
                      </option>
                    ))}
                  </select>
                </label>
              ) : (
                <span />
              )}
              <button
                type="submit"
                disabled={!canSend || !draft.trim()}
                className="rounded-xl bg-carbon px-4 py-2 font-bold text-white hover:bg-carbon-deep disabled:opacity-40 dark:text-paper"
              >
                Send
              </button>
            </div>
          </form>
        </footer>
      </div>

      <LeaveForm open={leaveFormOpen} onClose={() => setLeaveFormOpen(false)} onSubmit={(prompt) => void send(prompt)} />
    </div>
  );
}
