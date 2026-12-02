import { clearToken, getToken, UnauthorizedError, type User } from "./auth.ts";
import type { Conversation, SavedConversation, ServerEvent } from "./chat";
import { parseSSE } from "./sse.ts";

export { parseSSE };
import type { SettingsData, SettingsUpdate } from "./settings";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8100").replace(/\/$/, "");

/** fetch with the session token; a 401 signs the browser out and throws UnauthorizedError. */
async function call(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body) headers.set("Content-Type", "application/json");
  const res = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init, headers });
  if (res.status === 401) {
    clearToken();
    throw new UnauthorizedError();
  }
  return res;
}

/** The server's error message (FastAPI's `detail`), or a fallback. */
async function detail(res: Response, fallback: string): Promise<string> {
  const body = await res.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : `${fallback} (${res.status})`;
}

async function* post(path: string, body: unknown): AsyncGenerator<ServerEvent> {
  const res = await call(path, { method: "POST", body: JSON.stringify(body) });
  if (!res.ok || !res.body) {
    throw new Error(`The assistant returned ${res.status} ${res.statusText}`.trim());
  }
  yield* parseSSE(res.body);
}

export function sendMessage(message: string, threadId: string | null, modelId: string | null) {
  return post("/api/chat", {
    message,
    ...(threadId ? { thread_id: threadId } : {}),
    ...(modelId ? { model_id: modelId } : {}),
  });
}

export function confirmActions(threadId: string, approved: boolean) {
  return post(`/api/chat/${encodeURIComponent(threadId)}/confirm`, { approved });
}

export async function listConversations(): Promise<Conversation[]> {
  const res = await call("/api/conversations");
  if (!res.ok) throw new Error(await detail(res, "Could not load conversations"));
  return (await res.json()).conversations;
}

/** A saved conversation, or null when it doesn't exist (or isn't this user's). */
export async function getConversation(id: string): Promise<SavedConversation | null> {
  const res = await call(`/api/conversations/${encodeURIComponent(id)}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(await detail(res, "Could not load the conversation"));
  return res.json();
}

export type HandbookSection = { id: string; section: string; text: string };

/** A handbook section a reply cited, or null when there's no such section. */
export async function getHandbookSection(id: string): Promise<HandbookSection | null> {
  const res = await call(`/api/handbook/${encodeURIComponent(id)}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(await detail(res, "Could not load the handbook section"));
  return res.json();
}

export async function deleteConversation(id: string): Promise<void> {
  const res = await call(`/api/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!res.ok && res.status !== 404) throw new Error(await detail(res, "Could not delete the conversation"));
}

/** Sign in with a Horilla username and password; throws with the server's message. */
export async function login(username: string, password: string): Promise<{ token: string; user: User }> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
  } catch {
    throw new Error(`Could not reach the assistant at ${API_URL}. Is the backend running?`);
  }
  if (!res.ok) throw new Error(await detail(res, "Sign-in failed"));
  return res.json();
}

export async function logout(): Promise<void> {
  try {
    await call("/api/auth/logout", { method: "POST" });
  } catch {
    // already signed out on the server, or it's unreachable: forget the token anyway
  } finally {
    clearToken();
  }
}

export async function me(): Promise<User> {
  const res = await call("/api/auth/me");
  if (!res.ok) throw new Error(await detail(res, "Could not load your account"));
  return res.json();
}

export async function getSettings(): Promise<SettingsData> {
  const res = await call("/api/settings");
  if (!res.ok) throw new Error(await detail(res, "Could not load settings"));
  return res.json();
}

/** Save settings; throws with the server's message when it rejects them. */
export async function saveSettings(update: SettingsUpdate): Promise<SettingsData> {
  const res = await call("/api/settings", { method: "PUT", body: JSON.stringify(update) });
  if (!res.ok) throw new Error(await detail(res, "Could not save settings"));
  return res.json();
}

/** Query configured providers for available chat models and update saved models. */
export async function syncSettingsModels(): Promise<SettingsData & { warnings?: string[] }> {
  const res = await call("/api/settings/sync", { method: "POST" });
  if (!res.ok) throw new Error(await detail(res, "Could not sync models"));
  return res.json();
}
