// Who is signed in, to which server, with which model: shared by every screen.
import type { Conversation } from "@shared/chat";
import { pickModel, type SettingsData } from "@shared/settings";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Api, UnauthorizedError, type User } from "./api";
import { DEFAULT_SERVER, storage } from "./storage";

type State =
  | { status: "loading" }
  | { status: "signedOut"; server: string; notice?: string }
  | { status: "signedIn"; api: Api; user: User; settings: SettingsData | null };

type Session = {
  state: State;
  modelId: string | null;
  conversations: Conversation[] | null;
  signIn: (server: string, username: string, password: string) => Promise<void>;
  signOut: (notice?: string) => Promise<void>;
  chooseModel: (id: string) => void;
  refreshConversations: () => Promise<void>;
  /** Run an API call; a 401 signs the user out with a message instead of throwing. */
  guard: <T>(fn: (api: Api) => Promise<T>) => Promise<T | undefined>;
};

const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ status: "loading" });
  const [modelId, setModelId] = useState<string | null>(null);
  const [conversations, setConversations] = useState<Conversation[] | null>(null);

  const load = useCallback(async (api: Api) => {
    const [user, settings, list] = await Promise.all([api.me(), api.settings().catch(() => null), api.conversations()]);
    const remembered = await storage.model();
    setModelId(settings ? pickModel(settings, remembered) : null);
    setConversations(list);
    setState({ status: "signedIn", api, user, settings });
  }, []);

  // Restore the session saved on the device, if it's still valid.
  useEffect(() => {
    (async () => {
      const [server, token] = await Promise.all([storage.server(), storage.token()]);
      if (!token) return setState({ status: "signedOut", server });
      try {
        await load(new Api(server, token));
      } catch (e) {
        if (e instanceof UnauthorizedError) await storage.setToken(null);
        setState({ status: "signedOut", server, notice: e instanceof UnauthorizedError ? undefined : (e as Error).message });
      }
    })();
  }, [load]);

  const signIn = useCallback(
    async (server: string, username: string, password: string) => {
      const address = server.trim().replace(/\/$/, "") || DEFAULT_SERVER;
      const { token } = await new Api(address, null).login(username, password);
      await Promise.all([storage.setServer(address), storage.setToken(token)]);
      await load(new Api(address, token));
    },
    [load],
  );

  const signOut = useCallback(
    async (notice?: string) => {
      if (state.status === "signedIn") await state.api.logout();
      await storage.setToken(null);
      setConversations(null);
      setState({ status: "signedOut", server: await storage.server(), notice });
    },
    [state],
  );

  const guard = useCallback(
    async <T,>(fn: (api: Api) => Promise<T>): Promise<T | undefined> => {
      if (state.status !== "signedIn") return undefined;
      try {
        return await fn(state.api);
      } catch (e) {
        if (e instanceof UnauthorizedError) {
          await storage.setToken(null);
          setState({ status: "signedOut", server: state.api.server, notice: e.message });
          return undefined;
        }
        throw e;
      }
    },
    [state],
  );

  const refreshConversations = useCallback(async () => {
    const list = await guard((api) => api.conversations()).catch(() => undefined);
    if (list) setConversations(list);
  }, [guard]);

  const chooseModel = useCallback((id: string) => {
    setModelId(id);
    void storage.setModel(id);
  }, []);

  const value = useMemo(
    () => ({ state, modelId, conversations, signIn, signOut, chooseModel, refreshConversations, guard }),
    [state, modelId, conversations, signIn, signOut, chooseModel, refreshConversations, guard],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const s = useContext(SessionContext);
  if (!s) throw new Error("useSession outside SessionProvider");
  return s;
}

/** The signed-in parts of the session; screens behind sign-in use this. */
export function useSignedIn() {
  const s = useSession();
  if (s.state.status !== "signedIn") return null;
  return { ...s, api: s.state.api, user: s.state.user, settings: s.state.settings };
}
