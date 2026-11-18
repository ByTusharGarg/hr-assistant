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
import { pickModel, type SettingsData } from "@/lib/settings";
import { ConfirmCard } from "./ConfirmCard";
import { ConversationList } from "./ConversationList";
import { Transcript } from "./Transcript";

const SUGGESTIONS = [
  "How much leave do I have left?",
  "Can I carry forward unused casual leave?",
  "Which holidays are coming up?",
  "Show my team's leave requests waiting for approval",
];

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
  const openingRef = useRef<string | null>(null); // conversation in the URL, being loaded

  useEffect(() => {
    stateRef.current = state;
    modelRef.current = modelId;
  }, [state, modelId]);

  // Check the session and load the configured models. This effect also re-runs when the
  // user comes back from another page (Settings, or Sign in as someone else), so the
  // picker reflects saved changes and a different session starts a fresh conversation.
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
      if (!finished) dispatch({ type: "failed", message: "The connection to the assistant was lost." });
    } catch (e) {
      if (e instanceof UnauthorizedError) {
        dispatch({ type: "failed", message: e.message });
        router.replace("/login");
        return;
      }
      dispatch({
        type: "failed",
        message: `Could not reach the assistant at ${API_URL}. Is the backend running?`,
      });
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
      // Typing a new message instead of answering the card declines the action first,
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

  const empty = state.turns.length === 0;
  const models = status.state === "up" ? status.settings.models : [];
  const user = status.state === "up" ? status.user : null;
  const selected = models.find((m) => m.id === modelId);
  const noUsableModel = status.state === "up" && !models.some((m) => m.available);

  return (
    <div className="flex h-dvh flex-col">
      <header className="flex items-center justify-between gap-3 border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setShowList((v) => !v)}
            aria-expanded={showList}
            aria-controls="conversations"
            className="rounded-lg px-2 py-1.5 text-sm ring-1 ring-zinc-300 hover:bg-zinc-50 md:hidden dark:ring-zinc-700 dark:hover:bg-zinc-900"
          >
            Chats
          </button>
          <div>
          <h1 className="text-base font-semibold">HR Assistant</h1>
          <p className="flex items-center gap-1.5 text-xs text-zinc-500 dark:text-zinc-400">
            <span
              aria-hidden
              className={`h-1.5 w-1.5 rounded-full ${
                status.state === "up" ? "bg-emerald-500" : status.state === "down" ? "bg-red-500" : "bg-zinc-400"
              }`}
            />
            {status.state === "up" && "Connected"}
            {status.state === "down" && "Backend offline"}
            {status.state === "checking" && "Connecting…"}
          </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {user && (
            <p className="hidden text-right text-xs leading-tight sm:block">
              <span className="block font-medium text-zinc-800 dark:text-zinc-200">{user.name}</span>
              <span className="text-zinc-500 dark:text-zinc-400">{roleLabel(user)}</span>
            </p>
          )}
          {user?.is_admin && (
            <Link
              href="/settings"
              className="rounded-lg px-3 py-1.5 text-sm ring-1 ring-zinc-300 hover:bg-zinc-50 dark:ring-zinc-700 dark:hover:bg-zinc-900"
            >
              Settings
            </Link>
          )}
          <button
            type="button"
            onClick={newChat}
            disabled={state.busy || empty}
            className="rounded-lg px-3 py-1.5 text-sm ring-1 ring-zinc-300 hover:bg-zinc-50 disabled:opacity-40 dark:ring-zinc-700 dark:hover:bg-zinc-900"
          >
            New chat
          </button>
          {user && (
            <button
              type="button"
              onClick={signOut}
              disabled={state.busy}
              className="rounded-lg px-3 py-1.5 text-sm ring-1 ring-zinc-300 hover:bg-zinc-50 disabled:opacity-40 dark:ring-zinc-700 dark:hover:bg-zinc-900"
            >
              Sign out
            </button>
          )}
        </div>
      </header>

      <div className="relative flex min-h-0 flex-1">
      <aside
        id="conversations"
        className={`${
          showList ? "absolute inset-y-0 left-0 z-10 flex shadow-lg" : "hidden"
        } w-64 shrink-0 flex-col gap-2 overflow-y-auto border-r border-zinc-200 bg-white p-2 md:static md:flex md:shadow-none dark:border-zinc-800 dark:bg-zinc-950`}
      >
        <h2 className="px-3 pt-1 text-xs font-medium uppercase tracking-wide text-zinc-500 dark:text-zinc-400">
          Conversations
        </h2>
        <ConversationList
          conversations={conversations}
          activeId={state.threadId}
          disabled={state.busy}
          onOpen={openConversation}
          onDelete={removeConversation}
        />
      </aside>
      <main className="flex-1 overflow-y-auto">
        <div className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-6">
          {noUsableModel && (
            <p className="rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-900 ring-1 ring-amber-200 dark:bg-amber-950/40 dark:text-amber-200 dark:ring-amber-900">
              No model has an API key yet.{" "}
              {user?.is_admin ? (
                <>
                  <Link href="/settings" className="font-medium underline">
                    Add one in Settings
                  </Link>{" "}
                  to start chatting.
                </>
              ) : (
                "Ask an admin to add one in Settings."
              )}
            </p>
          )}
          {empty ? (
            <div className="mt-[12vh] flex flex-col items-center gap-6 text-center">
              <div>
                <h2 className="text-2xl font-semibold">How can I help?</h2>
                <p className="mt-2 text-sm text-zinc-500 dark:text-zinc-400">
                  Ask about HR policy, or check and apply for leave. Changes in Horilla always ask for your
                  approval first.
                </p>
              </div>
              <div className="grid w-full gap-2 sm:grid-cols-2">
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => send(s)}
                    disabled={state.busy}
                    className="rounded-xl px-4 py-3 text-left text-sm ring-1 ring-zinc-200 hover:bg-zinc-50 dark:ring-zinc-800 dark:hover:bg-zinc-900"
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <Transcript turns={state.turns} busy={state.busy} />
          )}
          {state.pending && !state.busy && <ConfirmCard actions={state.pending} onDecide={decide} />}
          <div ref={bottomRef} />
        </div>
      </main>
      </div>

      <footer className="border-t border-zinc-200 px-4 py-3 dark:border-zinc-800">
        <form
          className="mx-auto flex max-w-3xl flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            send(draft);
          }}
        >
          <div className="flex items-end gap-2">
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
              placeholder={
                state.pending ? "Or type a reply (this declines the pending action)…" : "Ask about leave, holidays, policy…"
              }
              className="field-sizing-content max-h-40 min-h-11 flex-1 resize-none rounded-xl bg-zinc-100 px-4 py-2.5 outline-none focus:ring-2 focus:ring-sky-500 dark:bg-zinc-900"
            />
            <button
              type="submit"
              disabled={state.busy || !draft.trim() || !selected?.available}
              className="h-11 rounded-xl bg-sky-600 px-4 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-40"
            >
              Send
            </button>
          </div>
          {models.length > 0 && (
            <div className="flex items-center gap-2 text-xs text-zinc-500 dark:text-zinc-400">
              <label htmlFor="model">Model for this message</label>
              <select
                id="model"
                value={modelId ?? ""}
                onChange={(e) => chooseModel(e.target.value)}
                className="max-w-[60%] rounded-md bg-zinc-100 px-2 py-1 text-zinc-800 outline-none focus:ring-2 focus:ring-sky-500 dark:bg-zinc-900 dark:text-zinc-200"
              >
                {models.map((m) => (
                  <option key={m.id} value={m.id} disabled={!m.available}>
                    {m.label}
                    {m.available ? "" : " (no API key)"}
                  </option>
                ))}
              </select>
            </div>
          )}
        </form>
      </footer>
    </div>
  );
}
