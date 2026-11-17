import type { ServerEvent } from "./chat";
import type { SettingsData, SettingsUpdate } from "./settings";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8100").replace(/\/$/, "");

/** Parse a Server-Sent Events body (`data: <json>` blocks separated by blank lines). */
export async function* parseSSE(body: ReadableStream<Uint8Array>): AsyncGenerator<ServerEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done }).replaceAll("\r\n", "\n");
    let end;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const data = block
        .split("\n")
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).trimStart())
        .join("\n");
      if (data) yield JSON.parse(data) as ServerEvent;
    }
    if (done) return;
  }
}

async function* post(path: string, body: unknown): AsyncGenerator<ServerEvent> {
  const res = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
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

export async function health(): Promise<{ ok: boolean; model: string }> {
  const res = await fetch(`${API_URL}/api/health`, { cache: "no-store" });
  if (!res.ok) throw new Error(String(res.status));
  return res.json();
}

export async function getSettings(): Promise<SettingsData> {
  const res = await fetch(`${API_URL}/api/settings`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Could not load settings (${res.status})`);
  return res.json();
}

/** Save settings; throws with the server's message when it rejects them. */
export async function saveSettings(update: SettingsUpdate): Promise<SettingsData> {
  const res = await fetch(`${API_URL}/api/settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(update),
  });
  if (!res.ok) {
    const detail = await res.json().then((b) => b?.detail, () => null);
    throw new Error(typeof detail === "string" ? detail : `Could not save settings (${res.status})`);
  }
  return res.json();
}
