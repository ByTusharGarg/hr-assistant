import type { ServerEvent } from "./chat";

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

export function sendMessage(message: string, threadId: string | null) {
  return post("/api/chat", threadId ? { message, thread_id: threadId } : { message });
}

export function confirmActions(threadId: string, approved: boolean) {
  return post(`/api/chat/${encodeURIComponent(threadId)}/confirm`, { approved });
}

export async function health(): Promise<{ ok: boolean; model: string }> {
  const res = await fetch(`${API_URL}/api/health`, { cache: "no-store" });
  if (!res.ok) throw new Error(String(res.status));
  return res.json();
}
