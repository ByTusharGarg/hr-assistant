// Small building blocks: text in the app's typeface, buttons, and a bottom sheet.
import type { ReactNode } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
  type StyleProp,
  type TextProps,
  type TextStyle,
  type ViewStyle,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { font, useColors } from "@/theme";

type Weight = "regular" | "medium" | "bold" | "heavy";

/** Text in the app's typeface. `soft` is the secondary ink. */
export function T({
  weight = "regular",
  size = 16,
  soft,
  color,
  style,
  ...rest
}: TextProps & { weight?: Weight; size?: number; soft?: boolean; color?: string }) {
  const c = useColors();
  return (
    <Text
      {...rest}
      style={[{ fontFamily: font[weight], fontSize: size, lineHeight: Math.round(size * 1.4), color: color ?? (soft ? c.inkSoft : c.ink) }, style]}
    />
  );
}

export function Button({
  label,
  onPress,
  kind = "primary",
  disabled,
  busy,
  style,
  accessibilityLabel,
}: {
  label: string;
  onPress: () => void;
  kind?: "primary" | "quiet" | "dashed";
  disabled?: boolean;
  busy?: boolean;
  style?: StyleProp<ViewStyle>;
  accessibilityLabel?: string;
}) {
  const c = useColors();
  const primary = kind === "primary";
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? label}
      accessibilityState={{ disabled: !!disabled, busy: !!busy }}
      disabled={disabled || busy}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        primary
          ? { backgroundColor: pressed ? c.carbonDeep : c.carbon }
          : {
              borderWidth: 1,
              borderStyle: kind === "dashed" ? "dashed" : "solid",
              borderColor: kind === "dashed" ? c.carbon : c.rule,
              backgroundColor: pressed ? c.carbonWash : "transparent",
            },
        (disabled || busy) && { opacity: 0.45 },
        style,
      ]}
    >
      {busy ? (
        <ActivityIndicator color={primary ? c.onCarbon : c.carbon} />
      ) : (
        <T weight="bold" color={primary ? c.onCarbon : kind === "dashed" ? c.carbon : c.inkSoft}>
          {label}
        </T>
      )}
    </Pressable>
  );
}

/** A sheet that slides up from the bottom; tapping outside closes it. */
export function Sheet({
  visible,
  onClose,
  title,
  children,
  scroll = true,
}: {
  visible: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  scroll?: boolean;
}) {
  const c = useColors();
  const insets = useSafeAreaInsets();
  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose} statusBarTranslucent>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : "height"}>
        <Pressable style={[StyleSheet.absoluteFill, { backgroundColor: c.scrim }]} onPress={onClose} accessibilityLabel="Close" />
        <View style={{ flex: 1 }} pointerEvents="box-none" />
        <View
          accessibilityViewIsModal
          style={[styles.sheet, { backgroundColor: c.sheet, borderColor: c.rule, paddingBottom: insets.bottom + 16 }]}
        >
          <View style={[styles.grabber, { backgroundColor: c.rule }]} />
          <T weight="bold" size={20} style={{ marginBottom: 8 }} accessibilityRole="header">
            {title}
          </T>
          {scroll ? <ScrollView keyboardShouldPersistTaps="handled">{children}</ScrollView> : children}
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

export function Rule({ style }: { style?: StyleProp<ViewStyle> }) {
  const c = useColors();
  return <View style={[{ height: StyleSheet.hairlineWidth, backgroundColor: c.rule }, style]} />;
}

export const textInput = (c: ReturnType<typeof useColors>): TextStyle => ({
  fontFamily: font.regular,
  fontSize: 17,
  color: c.carbonDeep,
  backgroundColor: c.paper,
  borderWidth: 1,
  borderColor: c.rule,
  borderRadius: 8,
  paddingHorizontal: 12,
  paddingVertical: 10,
});

const styles = StyleSheet.create({
  button: { minHeight: 46, paddingHorizontal: 18, borderRadius: 10, alignItems: "center", justifyContent: "center" },
  sheet: {
    maxHeight: "88%",
    borderTopLeftRadius: 18,
    borderTopRightRadius: 18,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 20,
    paddingTop: 10,
  },
  grabber: { alignSelf: "center", width: 40, height: 4, borderRadius: 2, marginBottom: 12 },
});
