// The message box: text, the model for this message, and Send.
import { useState } from "react";
import { Pressable, StyleSheet, TextInput, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { useSession } from "@/lib/session";
import { font, useColors } from "@/theme";
import { Sheet, T } from "./ui";

export function Composer({
  onSend,
  disabled,
  placeholder = "Ask about leave, policy or your team…",
}: {
  onSend: (text: string) => void;
  disabled?: boolean;
  placeholder?: string;
}) {
  const c = useColors();
  const insets = useSafeAreaInsets();
  const { state, modelId, chooseModel } = useSession();
  const [draft, setDraft] = useState("");
  const [picking, setPicking] = useState(false);
  const models = state.status === "signedIn" ? (state.settings?.models ?? []) : [];
  const selected = models.find((m) => m.id === modelId);
  const canSend = !disabled && !!selected?.available && !!draft.trim();

  function send() {
    if (!canSend) return;
    onSend(draft.trim());
    setDraft("");
  }

  return (
    <View style={[styles.wrap, { backgroundColor: c.paper, paddingBottom: Math.max(insets.bottom, 10) }]}>
      <View style={[styles.box, { backgroundColor: c.sheet, borderColor: c.rule }]}>
        <TextInput
          accessibilityLabel="Message"
          multiline
          maxLength={4000}
          value={draft}
          onChangeText={setDraft}
          placeholder={placeholder}
          placeholderTextColor={c.inkSoft}
          style={[styles.input, { color: c.ink, fontFamily: font.regular }]}
        />
        <View style={styles.bar}>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`Model for this message: ${selected?.label ?? "none"}. Change model`}
            onPress={() => setPicking(true)}
            style={[styles.pill, { borderColor: c.rule }]}
            hitSlop={6}
          >
            <T size={13} soft numberOfLines={1}>
              {selected ? selected.label : "Choose a model"}
            </T>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Send"
            accessibilityState={{ disabled: !canSend }}
            disabled={!canSend}
            onPress={send}
            style={({ pressed }) => [styles.send, { backgroundColor: pressed ? c.carbonDeep : c.carbon, opacity: canSend ? 1 : 0.4 }]}
          >
            <T weight="bold" color={c.onCarbon}>
              Send
            </T>
          </Pressable>
        </View>
      </View>

      <Sheet visible={picking} onClose={() => setPicking(false)} title="Model for this message">
        <View style={{ gap: 4 }}>
          {models.map((m) => {
            const on = m.id === modelId;
            return (
              <Pressable
                key={m.id}
                accessibilityRole="radio"
                accessibilityState={{ checked: on, disabled: !m.available }}
                disabled={!m.available}
                onPress={() => {
                  chooseModel(m.id);
                  setPicking(false);
                }}
                style={[styles.option, { backgroundColor: on ? c.carbonWash : "transparent", opacity: m.available ? 1 : 0.5 }]}
              >
                <T weight={on ? "bold" : "regular"} color={on ? c.carbonDeep : c.ink}>
                  {m.label}
                </T>
                <T size={13} soft>
                  {m.available ? m.model : "No API key yet: an admin can add one in Settings on the web"}
                </T>
              </Pressable>
            );
          })}
        </View>
      </Sheet>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { paddingHorizontal: 12, paddingTop: 6 },
  box: { borderWidth: 1, borderRadius: 18, padding: 8 },
  input: { fontSize: 17, minHeight: 44, maxHeight: 140, paddingHorizontal: 8, paddingVertical: 6, textAlignVertical: "top" },
  bar: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 8 },
  pill: { flexShrink: 1, borderWidth: 1, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 4 },
  send: { borderRadius: 12, paddingHorizontal: 18, paddingVertical: 9 },
  option: { borderRadius: 10, padding: 12 },
});
