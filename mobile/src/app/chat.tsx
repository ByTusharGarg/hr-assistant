import { chatReducer, initialState, type ServerEvent } from "@shared/chat";
import { Redirect, router, useLocalSearchParams } from "expo-router";
import { useEffect, useReducer, useRef, useState } from "react";
import { ActivityIndicator, KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, View, type ScrollViewInstance } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { CitationSheet } from "@/components/CitationSheet";
import { Composer } from "@/components/Composer";
import { Transcript } from "@/components/Transcript";
import { T } from "@/components/ui";
import { OfflineError, UnauthorizedError } from "@/lib/api";
import { useSession, useSignedIn } from "@/lib/session";
import { useColors } from "@/theme";

/** One conversation. Opened with ?id= to continue a saved one, or ?message= to start one. */
export default function Chat() {
  const c = useColors();
  const params = useLocalSearchParams<{ id?: string; message?: string }>();
  const session = useSession();
  const signedIn = useSignedIn();
  const [state, dispatch] = useReducer(chatReducer, initialState);
  const stateRef = useRef(state);
  const [loading, setLoading] = useState(!!params.id);
  const [notFound, setNotFound] = useState(false);
  const [citation, setCitation] = useState<string | null>(null);
  const scroll = useRef<ScrollViewInstance>(null);
  const started = useRef(false);

  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  /** Feed a stream of server events into the reducer; report a dropped connection. */
  async function consume(make: () => AsyncGenerator<ServerEvent>) {
    let finished = false;
    try {
      for await (const event of make()) {
        if (event.type === "done") finished = true;
        dispatch({ type: "event", event });
      }
      if (!finished) dispatch({ type: "failed", message: "The connection to the assistant dropped. Send your message again." });
    } catch (e) {
      if (e instanceof UnauthorizedError) {
        await session.signOut(e.message);
        return;
      }
      dispatch({ type: "failed", message: e instanceof OfflineError ? e.message : `Something went wrong: ${(e as Error).message}` });
    }
  }

  async function send(text: string) {
    if (!signedIn || stateRef.current.busy) return;
    const { pending, threadId } = stateRef.current;
    if (pending && threadId) {
      dispatch({ type: "resolve", approved: false });
      await consume(() => signedIn.api.confirm(threadId, false));
    }
    dispatch({ type: "send", text });
    await consume(() => signedIn.api.send(text, stateRef.current.threadId ?? threadId, session.modelId));
    void session.refreshConversations();
  }

  async function decide(approved: boolean) {
    const { threadId } = stateRef.current;
    if (!signedIn || !threadId) return;
    dispatch({ type: "resolve", approved });
    await consume(() => signedIn.api.confirm(threadId, approved));
    void session.refreshConversations();
  }

  // Open the saved conversation, or send the first message, once.
  useEffect(() => {
    if (started.current || !signedIn) return;
    started.current = true;
    if (params.id) {
      session
        .guard((api) => api.conversation(params.id!))
        .then((saved) => {
          if (saved) dispatch({ type: "load", conversation: saved });
          else setNotFound(true);
        })
        .catch(() => setNotFound(true))
        .finally(() => setLoading(false));
    } else if (params.message) {
      void send(params.message);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedIn]);

  if (!signedIn) return <Redirect href="/login" />;

  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: c.paper }} edges={["top", "left", "right"]}>
      <View style={[styles.header, { borderColor: c.rule }]}>
        <Pressable accessibilityRole="button" accessibilityLabel="Back to home" onPress={() => router.back()} hitSlop={12}>
          <T size={16} color={c.carbon} weight="bold">
            ‹ Home
          </T>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="New conversation"
          disabled={state.busy || state.turns.length === 0}
          onPress={() => router.replace("/chat")}
          hitSlop={12}
          style={{ opacity: state.busy || state.turns.length === 0 ? 0.4 : 1 }}
        >
          <T size={16} color={c.carbon}>
            New
          </T>
        </Pressable>
      </View>

      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        <ScrollView
          ref={scroll}
          contentContainerStyle={{ padding: 18, paddingBottom: 28 }}
          onContentSizeChange={() => scroll.current?.scrollToEnd({ animated: true })}
          keyboardShouldPersistTaps="handled"
        >
          {loading && <ActivityIndicator color={c.carbon} />}
          {notFound && <T soft>This conversation was deleted or isn&apos;t yours. Go back and start a new one.</T>}
          {!loading && !notFound && state.turns.length === 0 && (
            <T soft size={17}>
              Ask anything about your leave, your team or company policy.
            </T>
          )}
          <Transcript turns={state.turns} busy={state.busy} onDecide={decide} onCite={setCitation} />
        </ScrollView>
        <Composer
          onSend={send}
          disabled={state.busy || notFound}
          placeholder={state.pending ? "Or type a reply (this cancels the slip above)…" : undefined}
        />
      </KeyboardAvoidingView>
      <CitationSheet id={citation} onClose={() => setCitation(null)} />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  header: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    paddingHorizontal: 18,
    paddingVertical: 12,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
});
