// The HR Assistant API, as the web app uses it (frontend/src/lib/api.ts). Expo's global
// fetch streams response bodies, so the chat endpoints use the same SSE parser as the web.
import type { Conversation, SavedConversation, ServerEvent } from "@shared/chat";
import type { SettingsData } from "@shared/settings";
import { parseSSE } from "@shared/sse";

export type User = {
  username: string;
  name: string;
  employee_id: number | null;
  role: string; // Horilla's role: hrexec, manager or employee
  is_admin: boolean;
};

export type HandbookSection = { id: string; section: string; text: string };

/** The session is missing or has ended: go back to sign-in. */
export class UnauthorizedError extends Error {
  constructor(message = "Your session has ended. Sign in again.") {
    super(message);
    this.name = "UnauthorizedError";
  }
}

/** The server couldn't be reached at all. */
export class OfflineError extends Error {
  constructor(server: string) {
    super(`Can't reach the assistant at ${server}. Check the server address and that the backend is running.`);
    this.name = "OfflineError";
  }
}

const ROLE_LABELS: Record<string, string> = { hrexec: "HR", manager: "Manager", employee: "Employee" };

export function roleLabel(user: Pick<User, "role" | "is_admin">): string {
  if (user.is_admin) return "Admin";
  return ROLE_LABELS[user.role] ?? user.role;
}

async function detail(res: Response, fallback: string): Promise<string> {
  const body = await res.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : `${fallback} (${res.status})`;
}

/** One client per signed-in session: the server address and the session token. */
export class Api {
  constructor(
    readonly server: string,
    readonly token: string | null,
  ) {}

  private async call(path: string, init: RequestInit = {}): Promise<Response> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    if (init.body) headers["Content-Type"] = "application/json";
    // Give up if the server doesn't answer at all (wrong address, phone not on the same
    // network). Only the wait for the response is limited, not a streamed reply.
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 15000);
    let res: Response;
    try {
      res = await fetch(`${this.server}${path}`, { ...init, headers, signal: abort.signal });
    } catch {
      throw new OfflineError(this.server);
    } finally {
      clearTimeout(timer);
    }
    if (res.status === 401) throw new UnauthorizedError();
    return res;
  }

  async login(username: string, password: string): Promise<{ token: string; user: User }> {
    const res = await this.call("/api/auth/login", { method: "POST", body: JSON.stringify({ username, password }) });
    if (!res.ok) throw new Error(await detail(res, "Sign-in failed"));
    return res.json();
  }

  async me(): Promise<User> {
    const res = await this.call("/api/auth/me");
    if (!res.ok) throw new Error(await detail(res, "Could not load your account"));
    return res.json();
  }

  async logout(): Promise<void> {
    await this.call("/api/auth/logout", { method: "POST" }).catch(() => undefined);
  }

  async settings(): Promise<SettingsData> {
    const res = await this.call("/api/settings");
    if (!res.ok) throw new Error(await detail(res, "Could not load the models"));
    return res.json();
  }

  async conversations(): Promise<Conversation[]> {
    const res = await this.call("/api/conversations");
    if (!res.ok) throw new Error(await detail(res, "Could not load conversations"));
    return (await res.json()).conversations;
  }

  async conversation(id: string): Promise<SavedConversation | null> {
    const res = await this.call(`/api/conversations/${encodeURIComponent(id)}`);
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(await detail(res, "Could not load the conversation"));
    return res.json();
  }

  async deleteConversation(id: string): Promise<void> {
    const res = await this.call(`/api/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (!res.ok && res.status !== 404) throw new Error(await detail(res, "Could not delete the conversation"));
  }

  async handbook(id: string): Promise<HandbookSection | null> {
    const res = await this.call(`/api/handbook/${encodeURIComponent(id)}`);
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(await detail(res, "Could not load the handbook section"));
    return res.json();
  }

  private async *stream(path: string, body: unknown): AsyncGenerator<ServerEvent> {
    const res = await this.call(path, { method: "POST", body: JSON.stringify(body) });
    if (!res.ok || !res.body) throw new Error(await detail(res, "The assistant returned an error"));
    yield* parseSSE(res.body as ReadableStream<Uint8Array>);
  }

  send(message: string, threadId: string | null, modelId: string | null): AsyncGenerator<ServerEvent> {
    return this.stream("/api/chat", {
      message,
      ...(threadId ? { thread_id: threadId } : {}),
      ...(modelId ? { model_id: modelId } : {}),
    });
  }

  confirm(threadId: string, approved: boolean): AsyncGenerator<ServerEvent> {
    return this.stream(`/api/chat/${encodeURIComponent(threadId)}/confirm`, { approved });
  }
}
