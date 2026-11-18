// The session token and the server address, kept in the device's secure storage.
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";

const TOKEN = "hr-assistant.session";
const SERVER = "hr-assistant.server";
const MODEL = "hr-assistant.model";

/** Where the API is by default. On an Android emulator or a phone on USB, forward the port
 * first (`adb reverse tcp:8100 tcp:8100`) and this address works as is. Over Wi-Fi, use the
 * computer's address instead (and start the API with --host 0.0.0.0). */
export const DEFAULT_SERVER = process.env.EXPO_PUBLIC_API_URL ?? "http://127.0.0.1:8100";

async function read(key: string): Promise<string | null> {
  try {
    if (Platform.OS === "web") return globalThis.localStorage?.getItem(key) ?? null;
    return await SecureStore.getItemAsync(key);
  } catch {
    return null;
  }
}

async function write(key: string, value: string | null): Promise<void> {
  try {
    if (Platform.OS === "web") {
      if (value === null) globalThis.localStorage?.removeItem(key);
      else globalThis.localStorage?.setItem(key, value);
    } else if (value === null) await SecureStore.deleteItemAsync(key);
    else await SecureStore.setItemAsync(key, value);
  } catch {
    // storage unavailable: the user signs in again next time
  }
}

export const storage = {
  token: () => read(TOKEN),
  setToken: (t: string | null) => write(TOKEN, t),
  server: async () => (await read(SERVER)) ?? DEFAULT_SERVER,
  setServer: (s: string) => write(SERVER, s.trim().replace(/\/$/, "")),
  model: () => read(MODEL),
  setModel: (m: string) => write(MODEL, m),
};
