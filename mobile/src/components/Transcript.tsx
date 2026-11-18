import { toolLabel, type Part, type Turn } from "@shared/chat";
import { isSlip, progressLabel } from "@shared/quick";
import { ActivityIndicator, StyleSheet, View } from "react-native";
import { Markdown } from "./Markdown";
import { Slip } from "./Slip";
import { T } from "./ui";
import { useColors } from "@/theme";

type ToolPart = Extract<Part, { kind: "tool" }>;
type Group = { kind: "text"; text: string } | { kind: "steps"; steps: ToolPart[] } | { kind: "slip"; part: ToolPart };

function groupParts(parts: Part[]): Group[] {
  const groups: Group[] = [];
  for (const p of parts) {
    const last = groups[groups.length - 1];
    if (p.kind === "text") groups.push(p);
    else if (isSlip(p.name)) groups.push({ kind: "slip", part: p });
    else if (last?.kind === "steps") last.steps.push(p);
    else groups.push({ kind: "steps", steps: [p] });
  }
  return groups;
}

/** What the assistant looked up, as a checklist that fills in while it works. */
function Steps({ steps }: { steps: ToolPart[] }) {
  const c = useColors();
  return (
    <View style={[styles.steps, { borderColor: c.rule }]} accessibilityLabel="What the assistant checked">
      {steps.map((s) => (
        <View key={s.id} style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
          {s.status === "running" ? (
            <ActivityIndicator size="small" color={c.carbon} />
          ) : (
            <T size={14} color={s.status === "error" ? c.redpen : c.stamp}>
              {s.status === "error" ? "✕" : "✓"}
            </T>
          )}
          <T size={14} soft>
            {s.status === "running" ? `${progressLabel(s.name)}…` : toolLabel(s.name)}
            {s.status === "error" ? " (Horilla refused or failed)" : ""}
          </T>
        </View>
      ))}
    </View>
  );
}

export function Transcript({
  turns,
  busy,
  onDecide,
  onCite,
}: {
  turns: Turn[];
  busy: boolean;
  onDecide: (approved: boolean) => void;
  onCite: (id: string) => void;
}) {
  const c = useColors();
  return (
    <View style={{ gap: 24 }}>
      {turns.map((turn, i) =>
        turn.role === "user" ? (
          <View key={i} style={{ alignItems: "flex-end" }}>
            <View style={[styles.bubble, { backgroundColor: c.carbonWash }]}>
              <T>{turn.text}</T>
            </View>
          </View>
        ) : (
          <View key={i} style={{ gap: 12 }}>
            {groupParts(turn.parts).map((g, j) =>
              g.kind === "steps" ? (
                <Steps key={j} steps={g.steps} />
              ) : g.kind === "slip" ? (
                <Slip key={g.part.id} part={g.part} onDecide={onDecide} disabled={busy} />
              ) : (
                <Markdown key={j} text={g.text} onCite={onCite} />
              ),
            )}
            {turn.error && (
              <View style={[styles.error, { borderColor: c.redpen }]} accessibilityRole="alert">
                <T size={14} color={c.redpen}>
                  {turn.error}
                </T>
              </View>
            )}
            {turn.model && (
              <T size={12} soft>
                Answered by {turn.model}
              </T>
            )}
          </View>
        ),
      )}
      {busy && turns[turns.length - 1]?.role === "user" && (
        <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }} accessibilityLabel="The assistant is working">
          <ActivityIndicator size="small" color={c.carbon} />
          <T size={14} soft>
            Reading your question…
          </T>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  steps: { borderLeftWidth: 2, paddingLeft: 10, gap: 4 },
  bubble: { maxWidth: "85%", borderRadius: 18, borderBottomRightRadius: 4, paddingHorizontal: 14, paddingVertical: 10 },
  error: { borderLeftWidth: 2, paddingLeft: 10 },
});
