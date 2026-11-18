import { greeting, groupByDay, quickActions, type QuickAction } from "@shared/quick";
import { Redirect, router } from "expo-router";
import { useCallback, useState } from "react";
import { Alert, KeyboardAvoidingView, Platform, Pressable, RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { Composer } from "@/components/Composer";
import { LeaveFormSheet } from "@/components/LeaveFormSheet";
import { Rule, T } from "@/components/ui";
import { roleLabel } from "@/lib/api";
import { useSession, useSignedIn } from "@/lib/session";
import { useColors } from "@/theme";

export default function Home() {
  const c = useColors();
  const session = useSession();
  const signedIn = useSignedIn();
  const [leaveForm, setLeaveForm] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [hour] = useState(() => new Date().getHours());

  const refresh = useCallback(async () => {
    setRefreshing(true);
    await session.refreshConversations();
    setRefreshing(false);
  }, [session]);

  if (!signedIn) return <Redirect href="/login" />;
  const { user, settings, conversations } = signedIn;
  const noModel = !!settings && !settings.models.some((m) => m.available);

  const ask = (message: string) => router.push({ pathname: "/chat", params: { message } });
  const open = (id: string) => router.push({ pathname: "/chat", params: { id } });

  function action(a: QuickAction) {
    if (a.form === "leave") setLeaveForm(true);
    else if (a.prompt) ask(a.prompt);
  }

  function remove(id: string, title: string) {
    Alert.alert("Delete conversation?", `"${title}" will be deleted. This can't be undone.`, [
      { text: "Keep", style: "cancel" },
      {
        text: "Delete",
        style: "destructive",
        onPress: async () => {
          await session.guard((api) => api.deleteConversation(id)).catch(() => undefined);
          await session.refreshConversations();
        },
      },
    ]);
  }

  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: c.paper }} edges={["top", "left", "right"]}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        <ScrollView
          contentContainerStyle={styles.page}
          keyboardShouldPersistTaps="handled"
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={c.carbon} colors={[c.carbon]} />}
        >
          <View style={styles.top}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
              <View style={[styles.mark, { backgroundColor: c.carbon }]}>
                <T weight="heavy" size={13} color={c.onCarbon}>
                  HR
                </T>
              </View>
              <View>
                <T weight="bold" size={15}>
                  {user.name}
                </T>
                <T soft size={13}>
                  {roleLabel(user)}
                </T>
              </View>
            </View>
            <Pressable accessibilityRole="button" onPress={() => session.signOut()} hitSlop={10}>
              <T size={15} soft style={{ textDecorationLine: "underline" }}>
                Sign out
              </T>
            </Pressable>
          </View>

          <T weight="heavy" size={36} style={{ lineHeight: 42, marginTop: 28 }} accessibilityRole="header">
            {greeting(user.name, hour)}
          </T>
          <T soft size={17} style={{ marginTop: 8 }}>
            Ask about a policy or your leave. Anything that changes Horilla comes back to you as a slip to approve first.
          </T>

          {noModel && (
            <View style={[styles.notice, { borderColor: c.marigold }]}>
              <T size={15}>No model has an API key yet. {user.is_admin ? "Add one in Settings on the web app." : "Ask an admin to add one."}</T>
            </View>
          )}

          <T weight="bold" size={18} style={{ marginTop: 28, marginBottom: 6 }} accessibilityRole="header">
            I want to…
          </T>
          <Rule />
          {quickActions(user).map((a) => (
            <View key={a.id}>
              <Pressable
                accessibilityRole="button"
                accessibilityHint={a.hint}
                disabled={noModel}
                onPress={() => action(a)}
                style={({ pressed }) => [styles.action, pressed && { backgroundColor: c.sheet }, noModel && { opacity: 0.45 }]}
              >
                <View style={{ flex: 1 }}>
                  <T weight="bold" size={17}>
                    {a.label}
                  </T>
                  <T soft size={14}>
                    {a.hint}
                  </T>
                </View>
                {a.form && (
                  <T size={13} color={c.carbon}>
                    Opens a form
                  </T>
                )}
              </Pressable>
              <Rule />
            </View>
          ))}

          <T weight="bold" size={18} style={{ marginTop: 32 }} accessibilityRole="header">
            Your conversations
          </T>
          {conversations === null ? (
            <T soft style={{ marginTop: 6 }}>
              Loading…
            </T>
          ) : conversations.length === 0 ? (
            <T soft style={{ marginTop: 6 }}>
              Conversations you start appear here, so you can pick them up later.
            </T>
          ) : (
            groupByDay(conversations).map((g) => (
              <View key={g.label} style={{ marginTop: 14 }}>
                <T soft weight="bold" size={14} style={{ marginBottom: 4 }}>
                  {g.label}
                </T>
                {g.items.map((conv) => (
                  <Pressable
                    key={conv.id}
                    accessibilityRole="button"
                    accessibilityHint="Opens the conversation. Long-press to delete it."
                    onPress={() => open(conv.id)}
                    onLongPress={() => remove(conv.id, conv.title)}
                    style={({ pressed }) => [styles.conv, pressed && { backgroundColor: c.sheet }]}
                  >
                    <T numberOfLines={1}>{conv.title}</T>
                  </Pressable>
                ))}
              </View>
            ))
          )}
          {conversations && conversations.length > 0 && (
            <T soft size={13} style={{ marginTop: 10 }}>
              Long-press a conversation to delete it. Pull down to refresh.
            </T>
          )}
        </ScrollView>
        <Composer onSend={ask} disabled={noModel} />
      </KeyboardAvoidingView>
      <LeaveFormSheet visible={leaveForm} onClose={() => setLeaveForm(false)} onSubmit={ask} />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 20, paddingBottom: 32 },
  top: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  mark: { width: 30, height: 30, borderRadius: 7, alignItems: "center", justifyContent: "center" },
  notice: { marginTop: 16, borderLeftWidth: 2, paddingLeft: 10 },
  action: { flexDirection: "row", alignItems: "center", gap: 10, paddingVertical: 13, paddingHorizontal: 2 },
  conv: { paddingVertical: 10, paddingHorizontal: 2 },
});
