// Server-Sent Events parsing, shared by the web app and the mobile app.

import type { ServerEvent } from "./chat";

/** Incremental UTF-8 decoding: TextDecoder where it exists, else a small decoder that
 * holds back a multi-byte character split across chunks. */
export function utf8Decoder(): (bytes: Uint8Array | undefined, done: boolean) => string {
  if (typeof TextDecoder !== "undefined") {
    const d = new TextDecoder();
    return (bytes, done) => d.decode(bytes, { stream: !done });
  }
  let carry: number[] = [];
  return (bytes, done) => {
    const all = [...carry, ...(bytes ?? [])];
    carry = [];
    let out = "";
    let i = 0;
    while (i < all.length) {
      const b = all[i];
      const size = b < 0x80 ? 1 : b >= 0xf0 ? 4 : b >= 0xe0 ? 3 : b >= 0xc0 ? 2 : 1;
      if (i + size > all.length) {
        if (!done) carry = all.slice(i);
        else out += "�";
        break;
      }
      let code = size === 1 ? b : b & (0xff >> (size + 1));
      for (let k = 1; k < size; k++) code = (code << 6) | (all[i + k] & 0x3f);
      out += String.fromCodePoint(code);
      i += size;
    }
    return out;
  };
}

/** Parse a Server-Sent Events body (`data: <json>` blocks separated by blank lines). */
export async function* parseSSE(body: ReadableStream<Uint8Array>): AsyncGenerator<ServerEvent> {
  const reader = body.getReader();
  const decode = utf8Decoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decode(value, done).replaceAll("\r\n", "\n");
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
