"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { login, me } from "@/lib/api";
import { getToken, setToken } from "@/lib/auth";

export function LoginForm() {
  const router = useRouter();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Already signed in (e.g. opened /login in a second tab): go straight to the chat.
  useEffect(() => {
    if (!getToken()) return;
    let live = true;
    me().then(
      () => live && router.replace("/"),
      () => {}, // expired or unreachable: stay here
    );
    return () => {
      live = false;
    };
  }, [router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const { token } = await login(username.trim(), password);
      setToken(token);
      setPassword("");
      router.replace("/");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const input =
    "w-full rounded-md bg-paper px-3 py-2.5 text-[1.05rem] text-carbon-deep ring-1 ring-rule outline-none focus:ring-2 focus:ring-carbon";

  return (
    <main className="flex min-h-dvh items-center justify-center px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="flex items-center gap-2.5">
          <span aria-hidden className="grid h-9 w-9 place-items-center rounded-md bg-carbon font-extrabold text-white dark:text-paper">
            HR
          </span>
          <span className="text-xl font-extrabold tracking-tight">HR Assistant</span>
        </div>
        <h1 className="mt-8 text-3xl font-extrabold tracking-tight">Sign in</h1>
        <p className="mt-2 text-ink-soft">
          Use your Horilla username and password. The assistant can see and do only what your Horilla account can.
        </p>
        <form onSubmit={submit} className="slip mt-6 flex flex-col gap-4 p-5">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="username" className="text-sm text-ink-soft">
              Username
            </label>
            <input
              id="username"
              autoComplete="username"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className={input}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="password" className="text-sm text-ink-soft">
              Password
            </label>
            <input
              id="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={input}
            />
          </div>
          {error && (
            <p role="alert" className="border-l-2 border-redpen pl-3 text-sm text-redpen">
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={busy || !username.trim() || !password}
            className="h-11 rounded-lg bg-carbon font-bold text-white hover:bg-carbon-deep disabled:opacity-40 dark:text-paper"
          >
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </div>
    </main>
  );
}
