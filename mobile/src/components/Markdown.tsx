// The subset of Markdown the assistant writes: paragraphs, headings, bullet and numbered
// lists, simple tables, **bold**, *italic*, `code`, links, and handbook citations like
// [leave-carry-forward], which open the section they quote.
import { citationLabel } from "@shared/quick";
import { Linking, StyleSheet, View } from "react-native";
import { T } from "./ui";
import { font, useColors } from "@/theme";

type Block =
  | { kind: "p"; text: string }
  | { kind: "h"; text: string }
  | { kind: "list"; ordered: boolean; items: string[] }
  | { kind: "table"; rows: string[][] };

export function parseBlocks(md: string): Block[] {
  const blocks: Block[] = [];
  const lines = md.replace(/\r\n/g, "\n").split("\n");
  let para: string[] = [];
  const flush = () => {
    if (para.length) blocks.push({ kind: "p", text: para.join(" ").trim() });
    para = [];
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trimEnd();
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line);
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (!line.trim()) flush();
    else if (/^#{1,6}\s/.test(line)) {
      flush();
      blocks.push({ kind: "h", text: line.replace(/^#+\s*/, "") });
    } else if (bullet || numbered) {
      flush();
      const ordered = !bullet;
      const last = blocks[blocks.length - 1];
      const item = (bullet ?? numbered)![1];
      if (last?.kind === "list" && last.ordered === ordered) last.items.push(item);
      else blocks.push({ kind: "list", ordered, items: [item] });
    } else if (line.trim().startsWith("|")) {
      flush();
      const cells = line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue; // the separator row
      const last = blocks[blocks.length - 1];
      if (last?.kind === "table") last.rows.push(cells);
      else blocks.push({ kind: "table", rows: [cells] });
    } else {
      const last = blocks[blocks.length - 1];
      // a wrapped list item continues on an indented line
      if (!para.length && last?.kind === "list" && /^\s{2,}/.test(lines[i])) last.items[last.items.length - 1] += " " + line.trim();
      else para.push(line.trim());
    }
  }
  flush();
  return blocks;
}

type Span = { text: string; bold?: boolean; italic?: boolean; code?: boolean; href?: string; cite?: string };

const INLINE = /(\*\*[^*]+\*\*|__[^_]+__|\*[^*\s][^*]*\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|\[[a-z0-9]+(?:-[a-z0-9]+)*\])/g;

export function parseInline(text: string): Span[] {
  const spans: Span[] = [];
  let at = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index! > at) spans.push({ text: text.slice(at, m.index) });
    const t = m[0];
    if (t.startsWith("**") || t.startsWith("__")) spans.push({ text: t.slice(2, -2), bold: true });
    else if (t.startsWith("`")) spans.push({ text: t.slice(1, -1), code: true });
    else if (t.startsWith("*")) spans.push({ text: t.slice(1, -1), italic: true });
    else if (t.includes("](")) {
      const [, label, href] = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(t)!;
      spans.push({ text: label, href });
    } else spans.push({ text: t.slice(1, -1), cite: t.slice(1, -1) });
    at = m.index! + t.length;
  }
  if (at < text.length) spans.push({ text: text.slice(at) });
  return spans;
}

function Inline({ text, onCite, size = 16 }: { text: string; onCite: (id: string) => void; size?: number }) {
  const c = useColors();
  return (
    <T size={size}>
      {parseInline(text).map((s, i) => {
        if (s.cite) {
          return (
            <T
              key={i}
              size={size * 0.9}
              weight="bold"
              color={c.carbon}
              onPress={() => onCite(s.cite!)}
              accessibilityRole="button"
              accessibilityLabel={`Open handbook section ${citationLabel(s.cite)}`}
              style={{ textDecorationLine: "underline", textDecorationStyle: "dotted" }}
            >
              {` § ${citationLabel(s.cite)} `}
            </T>
          );
        }
        if (s.href) {
          return (
            <T key={i} size={size} color={c.carbon} style={{ textDecorationLine: "underline" }} onPress={() => Linking.openURL(s.href!)}>
              {s.text}
            </T>
          );
        }
        return (
          <T
            key={i}
            size={size}
            weight={s.bold ? "bold" : "regular"}
            style={[s.italic && { fontStyle: "italic" }, s.code && { fontFamily: font.medium, backgroundColor: c.carbonWash }]}
          >
            {s.text}
          </T>
        );
      })}
    </T>
  );
}

export function Markdown({ text, onCite }: { text: string; onCite: (id: string) => void }) {
  const c = useColors();
  return (
    <View style={{ gap: 10 }}>
      {parseBlocks(text).map((b, i) => {
        if (b.kind === "p") return <Inline key={i} text={b.text} onCite={onCite} />;
        if (b.kind === "h") return <Inline key={i} text={`**${b.text.replace(/\*\*/g, "")}**`} onCite={onCite} size={18} />;
        if (b.kind === "list") {
          return (
            <View key={i} style={{ gap: 6 }}>
              {b.items.map((item, j) => (
                <View key={j} style={{ flexDirection: "row", gap: 8, paddingRight: 8 }}>
                  <T soft style={{ minWidth: 16 }}>
                    {b.ordered ? `${j + 1}.` : "•"}
                  </T>
                  <View style={{ flex: 1 }}>
                    <Inline text={item} onCite={onCite} />
                  </View>
                </View>
              ))}
            </View>
          );
        }
        return (
          <View key={i} style={{ borderTopWidth: StyleSheet.hairlineWidth, borderColor: c.rule }}>
            {b.rows.map((row, j) => (
              <View key={j} style={{ flexDirection: "row", borderBottomWidth: StyleSheet.hairlineWidth, borderColor: c.rule, paddingVertical: 6, gap: 10 }}>
                {row.map((cell, k) => (
                  <View key={k} style={{ flex: 1 }}>
                    <Inline text={j === 0 ? `**${cell.replace(/\*\*/g, "")}**` : cell} onCite={onCite} size={14} />
                  </View>
                ))}
              </View>
            ))}
          </View>
        );
      })}
    </View>
  );
}
