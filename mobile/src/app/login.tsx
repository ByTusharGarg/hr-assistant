import { Redirect } from "expo-router";
import { useState } from "react";
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { Button, T, textInput } from "@/components/ui";
import { useSession } from "@/lib/session";
import { DEFAULT_SERVER } from "@/lib/storage";
import { useColors } from "@/theme";

export default function Login() {
  const c = useColors();
  const { state, signIn } = useSession();
  // This screen opens once the saved session has been checked, so the signed-out state
  // (the last server, and why the user was signed out) is known on the first render.
  const signedOut = state.status === "signedOut" ? state : null;
  const [server, setServer] = useState(() => signedOut?.server ?? DEFAULT_SERVER);
  const [showServer, setShowServer] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(() => signedOut?.notice ?? null);

  if (state.status === "signedIn") return <Redirect href="/home" />;

  async function submit() {
    if (busy || !username.trim() || !password) return;
    setBusy(true);
    setError(null);
    try {
      await signIn(server, username.trim(), password);
      setPassword("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: c.paper }}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        <ScrollView contentContainerStyle={styles.page} keyboardShouldPersistTaps="handled">
          <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
            <View style={[styles.mark, { backgroundColor: c.carbon }]}>
              <T weight="heavy" color={c.onCarbon}>
                HR
              </T>
            </View>
            <T weight="heavy" size={20}>
              HR Assistant
            </T>
          </View>

          <View style={{ marginTop: 40, gap: 8 }}>
            <T weight="heavy" size={34} style={{ lineHeight: 40 }} accessibilityRole="header">
              Sign in
            </T>
            <T soft size={17}>
              Use your Horilla username and password. The assistant can see and do only what your Horilla account can.
            </T>
          </View>

          <View style={[styles.slip, { backgroundColor: c.sheet, borderColor: c.rule }]}>
            <View style={[styles.perforation, { borderColor: c.rule }]} />
            <View style={{ gap: 6 }}>
              <T soft size={14}>
                Username
              </T>
              <TextInput
                accessibilityLabel="Username"
                autoCapitalize="none"
                autoCorrect={false}
                autoComplete="username"
                keyboardType="email-address"
                value={username}
                onChangeText={setUsername}
                style={textInput(c)}
              />
            </View>
            <View style={{ gap: 6 }}>
              <T soft size={14}>
                Password
              </T>
              <TextInput
                accessibilityLabel="Password"
                secureTextEntry
                autoComplete="current-password"
                value={password}
                onChangeText={setPassword}
                onSubmitEditing={submit}
                returnKeyType="go"
                style={textInput(c)}
              />
            </View>
            {error && (
              <View style={{ borderLeftWidth: 2, borderColor: c.redpen, paddingLeft: 10 }} accessibilityRole="alert">
                <T size={14} color={c.redpen}>
                  {error}
                </T>
              </View>
            )}
            <Button label={busy ? "Signing in…" : "Sign in"} onPress={submit} busy={busy} disabled={!username.trim() || !password} />
          </View>

          <View style={{ marginTop: 20, gap: 8 }}>
            <Pressable accessibilityRole="button" onPress={() => setShowServer((v) => !v)} accessibilityState={{ expanded: showServer }}>
              <T size={15} color={c.carbon}>
                {showServer ? "Hide server address" : `Server: ${server || "…"}`}
              </T>
            </Pressable>
            {showServer && (
              <View style={{ gap: 6 }}>
                <TextInput
                  accessibilityLabel="Server address"
                  autoCapitalize="none"
                  autoCorrect={false}
                  keyboardType="url"
                  value={server}
                  onChangeText={setServer}
                  style={textInput(c)}
                />
                <T soft size={13}>
                  Emulator or phone on USB: run adb reverse tcp:8100 tcp:8100 and keep http://127.0.0.1:8100. Over Wi-Fi: use
                  your computer&apos;s address, e.g. http://192.168.1.20:8100, and start the API with --host 0.0.0.0.
                </T>
              </View>
            )}
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 24, paddingTop: 32 },
  mark: { width: 38, height: 38, borderRadius: 8, alignItems: "center", justifyContent: "center" },
  slip: { marginTop: 28, gap: 16, borderWidth: 1, borderTopLeftRadius: 4, borderTopRightRadius: 4, borderBottomLeftRadius: 12, borderBottomRightRadius: 12, padding: 18 },
  perforation: { position: "absolute", top: -1, left: 10, right: 10, borderTopWidth: 2, borderStyle: "dashed" },
});
