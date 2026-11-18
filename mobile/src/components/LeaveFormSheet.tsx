// A blank leave slip to fill in. It writes the request; the assistant then checks the
// balance and policy and comes back with a slip to approve. Same rules as the web form.
import DateTimePicker, { type DateTimePickerEvent } from "@react-native-community/datetimepicker";
import { checkLeaveForm, formatDate, leavePrompt, type DayPart, type LeaveForm } from "@shared/quick";
import { useState } from "react";
import { Platform, Pressable, StyleSheet, TextInput, View } from "react-native";
import { Button, Sheet, T, textInput } from "./ui";
import { useColors } from "@/theme";

const TYPES = ["Casual", "Sick", "Earned", "Compensatory"];
const PARTS: { value: DayPart; label: string }[] = [
  { value: "full_day", label: "Full day" },
  { value: "first_half", label: "First half" },
  { value: "second_half", label: "Second half" },
];

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const fromIso = (s: string) => (s ? new Date(`${s}T12:00:00`) : new Date());

function Choice<V extends string>({ options, value, onChange, label }: { options: { value: V; label: string }[]; value: V; onChange: (v: V) => void; label: string }) {
  const c = useColors();
  return (
    <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }} accessibilityRole="radiogroup" accessibilityLabel={label}>
      {options.map((o) => {
        const on = o.value === value;
        return (
          <Pressable
            key={o.value}
            accessibilityRole="radio"
            accessibilityState={{ checked: on }}
            onPress={() => onChange(o.value)}
            style={[styles.chip, { borderColor: on ? c.carbon : c.rule, backgroundColor: on ? c.carbonWash : "transparent" }]}
          >
            <T size={15} weight={on ? "bold" : "regular"} color={on ? c.carbonDeep : c.ink}>
              {o.label}
            </T>
          </Pressable>
        );
      })}
    </View>
  );
}

export function LeaveFormSheet({ visible, onClose, onSubmit }: { visible: boolean; onClose: () => void; onSubmit: (prompt: string) => void }) {
  const c = useColors();
  const [form, setForm] = useState<LeaveForm>({ type: "Casual", from: "", to: "", firstDay: "full_day", lastDay: "full_day", reason: "" });
  const [errors, setErrors] = useState<string[]>([]);
  const [picking, setPicking] = useState<"from" | "to" | null>(null);

  const update = (patch: Partial<LeaveForm>) => {
    setForm((f) => {
      const next = { ...f, ...patch };
      if (patch.from && (!next.to || next.to < patch.from)) next.to = patch.from;
      return next;
    });
    setErrors([]);
  };

  function picked(e: DateTimePickerEvent, date?: Date) {
    const which = picking;
    if (Platform.OS !== "ios") setPicking(null);
    if (e.type === "set" && date && which) update({ [which]: iso(date) });
  }

  function submit() {
    const problems = checkLeaveForm(form);
    setErrors(problems);
    if (problems.length) return;
    onSubmit(leavePrompt(form));
    onClose();
  }

  const multiDay = !!form.from && !!form.to && form.to !== form.from;
  const typeOptions = TYPES.map((t) => ({ value: t, label: t }));

  return (
    <Sheet visible={visible} onClose={onClose} title="Apply for leave">
      <View style={{ gap: 16 }}>
        <T soft size={15}>
          The assistant checks your balance and the policy, then shows you the application to approve.
        </T>

        <View style={{ gap: 6 }}>
          <T soft size={14}>
            Leave type
          </T>
          <Choice label="Leave type" options={typeOptions} value={TYPES.includes(form.type) ? form.type : ""} onChange={(type) => update({ type })} />
          <TextInput
            accessibilityLabel="Other leave type"
            placeholder="Or type another, e.g. Maternity"
            placeholderTextColor={c.inkSoft}
            value={TYPES.includes(form.type) ? "" : form.type}
            onChangeText={(type) => update({ type })}
            style={textInput(c)}
          />
        </View>

        <View style={{ flexDirection: "row", gap: 12 }}>
          {(["from", "to"] as const).map((which) => (
            <Pressable
              key={which}
              accessibilityRole="button"
              accessibilityLabel={`${which === "from" ? "From" : "To"} date: ${form[which] ? formatDate(form[which]) : "not set"}`}
              onPress={() => setPicking(which)}
              style={{ flex: 1, gap: 6 }}
            >
              <T soft size={14}>
                {which === "from" ? "From" : "To"}
              </T>
              <View style={[textInput(c), { paddingVertical: 12 }]}>
                <T color={form[which] ? c.carbonDeep : c.inkSoft}>{form[which] ? formatDate(form[which]) : "Pick a date"}</T>
              </View>
            </Pressable>
          ))}
        </View>
        {picking && (
          <DateTimePicker
            value={fromIso(form[picking] || form.from)}
            mode="date"
            minimumDate={picking === "to" && form.from ? fromIso(form.from) : new Date()}
            onChange={picked}
          />
        )}

        <View style={{ gap: 6 }}>
          <T soft size={14}>
            {multiDay ? "First day" : "How much of the day"}
          </T>
          <Choice label="First day" options={PARTS} value={form.firstDay} onChange={(firstDay) => update({ firstDay })} />
        </View>
        {multiDay && (
          <View style={{ gap: 6 }}>
            <T soft size={14}>
              Last day
            </T>
            <Choice label="Last day" options={PARTS} value={form.lastDay} onChange={(lastDay) => update({ lastDay })} />
          </View>
        )}

        <View style={{ gap: 6 }}>
          <T soft size={14}>
            Reason (optional)
          </T>
          <TextInput
            accessibilityLabel="Reason"
            value={form.reason}
            maxLength={300}
            onChangeText={(reason) => update({ reason })}
            style={textInput(c)}
          />
        </View>

        {errors.length > 0 && (
          <View accessibilityRole="alert">
            {errors.map((e) => (
              <T key={e} size={14} color={c.redpen}>
                {e}
              </T>
            ))}
          </View>
        )}

        <View style={{ flexDirection: "row", gap: 10 }}>
          <Button label="Prepare application" onPress={submit} style={{ flex: 1 }} />
          <Button label="Cancel" kind="quiet" onPress={onClose} />
        </View>
      </View>
    </Sheet>
  );
}

const styles = StyleSheet.create({
  chip: { borderWidth: 1, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 7 },
});
