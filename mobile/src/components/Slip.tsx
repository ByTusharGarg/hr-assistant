// A change to Horilla, shown as a leave slip: buttons while it waits for you, a stamp once
// decided. The same idea and wording as the web app (frontend/src/components/Slip.tsx).
import { describeInput, type Part } from "@shared/chat";
import { formatDate, SLIP_TITLES, slipAction, slipStamp } from "@shared/quick";
import * as Haptics from "expo-haptics";
import { useEffect, useState } from "react";
import { AccessibilityInfo, Animated, StyleSheet, View } from "react-native";
import { Button, T } from "./ui";
import { useColors } from "@/theme";

type ToolPart = Extract<Part, { kind: "tool" }>;

function Stamp({ text, color }: { text: string; color: string }) {
  const [press] = useState(() => new Animated.Value(0)); // created once, read during render
  useEffect(() => {
    AccessibilityInfo.isReduceMotionEnabled().then((reduce) => {
      if (reduce) press.setValue(1);
      else Animated.spring(press, { toValue: 1, friction: 5, tension: 160, useNativeDriver: true }).start();
    });
  }, [press]);
  return (
    <Animated.View
      accessibilityRole="text"
      accessibilityLabel={text}
      style={[
        styles.stamp,
        { borderColor: color },
        {
          opacity: press,
          transform: [{ rotate: "-6deg" }, { scale: press.interpolate({ inputRange: [0, 1], outputRange: [1.6, 1] }) }],
        },
      ]}
    >
      <T weight="heavy" size={15} color={color}>
        {text}
      </T>
    </Animated.View>
  );
}

export function Slip({ part, onDecide, disabled }: { part: ToolPart; onDecide?: (approved: boolean) => void; disabled?: boolean }) {
  const c = useColors();
  const rows = describeInput(part.input ?? {}, part.labels).map((r) => ({ ...r, value: formatDate(r.value) }));
  const stamp = slipStamp(part.name, part.status);
  const pending = part.status === "pending";
  const stampColor = stamp?.tone === "done" ? c.stamp : stamp?.tone === "failed" ? c.redpen : c.inkSoft;

  function decide(approved: boolean) {
    void Haptics.notificationAsync(approved ? Haptics.NotificationFeedbackType.Success : Haptics.NotificationFeedbackType.Warning);
    onDecide?.(approved);
  }

  return (
    <View
      accessibilityLabel={SLIP_TITLES[part.name] ?? part.name}
      style={[
        styles.slip,
        { backgroundColor: pending ? c.marigoldWash : c.sheet, borderColor: pending ? c.marigold : c.rule },
      ]}
    >
      <View style={[styles.perforation, { borderColor: c.rule }]} />
      <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
        <View style={{ flex: 1 }}>
          <T weight="bold" size={18}>
            {SLIP_TITLES[part.name] ?? part.name}
          </T>
          {pending && (
            <T size={14} color={c.marigold}>
              Waiting for your approval. Nothing is sent until you approve.
            </T>
          )}
          {part.status === "running" && (
            <T size={14} soft>
              Sending to Horilla…
            </T>
          )}
        </View>
        {stamp && <Stamp text={stamp.text} color={stampColor} />}
      </View>

      {rows.length > 0 && (
        <View style={{ marginTop: 12, gap: 2 }}>
          {rows.map((r) => (
            <View key={r.label} style={[styles.row, { borderColor: c.rule }]}>
              <T soft size={15} style={{ width: 96 }}>
                {r.label}
              </T>
              <T size={15} color={c.carbonDeep} style={{ flex: 1 }}>
                {r.value}
              </T>
            </View>
          ))}
        </View>
      )}

      {pending && onDecide && (
        <View style={{ flexDirection: "row", gap: 10, marginTop: 16 }}>
          <Button label={slipAction(part.name)} onPress={() => decide(true)} disabled={disabled} style={{ flex: 1 }} />
          <Button label="Cancel" kind="quiet" onPress={() => decide(false)} disabled={disabled} />
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  slip: { borderWidth: 1, borderTopLeftRadius: 4, borderTopRightRadius: 4, borderBottomLeftRadius: 12, borderBottomRightRadius: 12, padding: 16, paddingTop: 18 },
  perforation: { position: "absolute", top: -1, left: 10, right: 10, borderTopWidth: 2, borderStyle: "dashed" },
  row: { flexDirection: "row", gap: 12, paddingVertical: 5, borderBottomWidth: StyleSheet.hairlineWidth },
  stamp: { borderWidth: 2.5, borderRadius: 6, paddingHorizontal: 10, paddingVertical: 2 },
});
