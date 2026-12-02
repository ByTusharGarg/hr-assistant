"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { getSettings, me, saveSettings, syncSettingsModels } from "@/lib/api";
import { getToken, UnauthorizedError } from "@/lib/auth";
import { MODEL_EXAMPLES, slugify, type ProviderInfo, type SettingsData } from "@/lib/settings";

type ModelRow = {
  key: string; // React key; stays the same while the row is edited
  id: string; // server id ("" for rows added here; generated on save)
  label: string;
  provider: string;
  model: string;
  effort: string | null;
};

type ProviderDraft = { apiKey: string; removeKey: boolean; baseUrl: string };

let counter = 0;
const newKey = () => `row-${++counter}`;

function rowsFrom(data: SettingsData): ModelRow[] {
  return data.models.map((m) => ({ ...m, key: newKey() }));
}

function draftsFrom(data: SettingsData): Record<string, ProviderDraft> {
  return Object.fromEntries(
    data.providers.map((p) => [p.key, { apiKey: "", removeKey: false, baseUrl: p.base_url ?? "" }]),
  );
}

const input =
  "w-full rounded-lg bg-paper px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-carbon";

function KeyStatus({ p, draft }: { p: ProviderInfo; draft: ProviderDraft }) {
  if (!p.fields.includes("api_key")) return <Badge tone="neutral">No key needed</Badge>;
  if (draft.apiKey) return <Badge tone="info">New key, not saved yet</Badge>;
  if (draft.removeKey) return <Badge tone="warn">Key will be removed</Badge>;
  if (p.key_source === "settings") return <Badge tone="ok">Key saved{p.key_hint ? ` ····${p.key_hint}` : ""}</Badge>;
  if (p.key_source === "env") return <Badge tone="ok">From environment ({p.env_key})</Badge>;
  return <Badge tone="neutral">Not set</Badge>;
}

function Badge({ tone, children }: { tone: "ok" | "info" | "warn" | "neutral"; children: React.ReactNode }) {
  const tones = {
    ok: "bg-emerald-50 text-emerald-800 ring-emerald-200 dark:bg-emerald-950 dark:text-emerald-300 dark:ring-emerald-900",
    info: "bg-sky-50 text-sky-800 ring-sky-200 dark:bg-sky-950 dark:text-sky-300 dark:ring-sky-900",
    warn: "bg-amber-50 text-amber-800 ring-amber-200 dark:bg-amber-950 dark:text-amber-300 dark:ring-amber-900",
    neutral: "bg-zinc-50 text-zinc-600 ring-rule",
  };
  return <span className={`rounded-full px-2 py-0.5 text-xs ring-1 ${tones[tone]}`}>{children}</span>;
}

export function SettingsForm() {
  const router = useRouter();
  const [notAdmin, setNotAdmin] = useState(false);
  const [data, setData] = useState<SettingsData | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [rows, setRows] = useState<ModelRow[]>([]);
  const [drafts, setDrafts] = useState<Record<string, ProviderDraft>>({});
  const [defaultKey, setDefaultKey] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  function load(d: SettingsData) {
    const r = rowsFrom(d);
    setData(d);
    setRows(r);
    setDrafts(draftsFrom(d));
    setDefaultKey(r.find((x) => x.id === d.default_model)?.key ?? r[0]?.key ?? "");
  }

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    let live = true;
    me()
      .then(async (user) => {
        if (!live) return;
        if (!user.is_admin) {
          setNotAdmin(true);
          return;
        }
        const d = await getSettings();
        if (live) load(d);
      })
      .catch((e: Error) => {
        if (!live) return;
        if (e instanceof UnauthorizedError) router.replace("/login");
        else setLoadError(`${e.message}. Is the backend running?`);
      });
    return () => {
      live = false;
    };
  }, [router]);

  if (notAdmin) {
    return (
      <Shell>
        <p className="rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-900 ring-1 ring-amber-200 dark:bg-amber-950/40 dark:text-amber-200 dark:ring-amber-900">
          Only an admin can change Settings. Sign in as an admin to manage providers, keys and models.
        </p>
      </Shell>
    );
  }
  if (loadError) {
    return (
      <Shell>
        <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-800 dark:bg-red-950 dark:text-red-200">
          {loadError}
        </p>
      </Shell>
    );
  }
  if (!data) {
    return (
      <Shell>
        <p className="text-sm text-ink-soft">Loading…</p>
      </Shell>
    );
  }

  const providerOf = (key: string) => data.providers.find((p) => p.key === key);
  const setRow = (key: string, patch: Partial<ModelRow>) =>
    setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  const setDraft = (key: string, patch: Partial<ProviderDraft>) =>
    setDrafts((ds) => ({ ...ds, [key]: { ...ds[key], ...patch } }));

  async function save() {
    setSaving(true);
    setMessage(null);
    // New rows get an id from their provider and model name, made unique.
    const used = new Set(rows.filter((r) => r.id).map((r) => r.id));
    const withIds = rows.map((r) => {
      if (r.id) return r;
      const base = slugify(`${r.provider}-${r.model}`);
      let id = base;
      for (let n = 2; used.has(id); n++) id = `${base}-${n}`;
      used.add(id);
      return { ...r, id };
    });
    const providers = Object.fromEntries(
      data!.providers.map((p) => {
        const d = drafts[p.key];
        const entry: { api_key?: string | null; base_url?: string } = {};
        if (p.fields.includes("api_key")) entry.api_key = d.apiKey.trim() ? d.apiKey.trim() : d.removeKey ? "" : null;
        if (p.fields.includes("base_url")) entry.base_url = d.baseUrl.trim();
        return [p.key, entry];
      }),
    );
    try {
      const saved = await saveSettings({
        providers,
        models: withIds.map(({ id, label, provider, model, effort }) => ({ id, label, provider, model, effort })),
        default_model: withIds.find((r) => r.key === defaultKey)?.id ?? withIds[0]?.id ?? "",
      });
      load(saved);
      setMessage({ ok: true, text: "Saved." });
    } catch (e) {
      if (e instanceof UnauthorizedError) {
        router.replace("/login");
        return;
      }
      setMessage({ ok: false, text: (e as Error).message });
    } finally {
      setSaving(false);
    }
  }

  async function sync() {
    setSyncing(true);
    setMessage(null);
    try {
      const synced = await syncSettingsModels();
      load(synced);
      const warns = synced.warnings?.filter(Boolean) ?? [];
      if (warns.length > 0) {
        setMessage({ ok: false, text: warns.join(" ") });
      } else {
        setMessage({ ok: true, text: `Synced ${synced.models.length} model(s) from your configured API keys.` });
      }
    } catch (e) {
      if (e instanceof UnauthorizedError) {
        router.replace("/login");
        return;
      }
      setMessage({ ok: false, text: (e as Error).message });
    } finally {
      setSyncing(false);
    }
  }

  return (
    <Shell>
      <section aria-labelledby="providers" className="flex flex-col gap-3">
        <div>
          <h2 id="providers" className="text-lg font-semibold">
            Providers
          </h2>
          <p className="text-sm text-ink-soft">
            Keys are stored on the backend and never sent back to the browser. Claude models use the Anthropic SDK;
            the others go through aisuite.
          </p>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {data.providers.map((p) => {
            const d = drafts[p.key];
            return (
              <div key={p.key} className="flex flex-col gap-2 rounded-xl p-4 ring-1 ring-rule">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-medium">{p.label}</h3>
                  <KeyStatus p={p} draft={d} />
                </div>
                {p.fields.includes("api_key") && (
                  <div className="flex gap-2">
                    <label className="sr-only" htmlFor={`key-${p.key}`}>
                      {p.label} API key
                    </label>
                    <input
                      id={`key-${p.key}`}
                      type="password"
                      autoComplete="off"
                      placeholder={p.key_source ? "Paste a new key to replace it" : "API key"}
                      value={d.apiKey}
                      onChange={(e) => setDraft(p.key, { apiKey: e.target.value, removeKey: false })}
                      className={input}
                    />
                    {p.key_source === "settings" && !d.apiKey && (
                      <button
                        type="button"
                        onClick={() => setDraft(p.key, { removeKey: !d.removeKey })}
                        className="shrink-0 rounded-lg px-3 text-sm ring-1 ring-rule hover:bg-sheet"
                      >
                        {d.removeKey ? "Keep" : "Remove"}
                      </button>
                    )}
                  </div>
                )}
                {p.fields.includes("base_url") && (
                  <>
                    <label className="sr-only" htmlFor={`url-${p.key}`}>
                      {p.label} base URL
                    </label>
                    <input
                      id={`url-${p.key}`}
                      type="url"
                      placeholder={p.key === "ollama" ? "Base URL (default http://localhost:11434)" : "Base URL (optional)"}
                      value={d.baseUrl}
                      onChange={(e) => setDraft(p.key, { baseUrl: e.target.value })}
                      className={input}
                    />
                  </>
                )}
              </div>
            );
          })}
        </div>
      </section>

      <section aria-labelledby="models" className="flex flex-col gap-3">
        <div>
          <h2 id="models" className="text-lg font-semibold">
            Models
          </h2>
          <p className="text-sm text-ink-soft">
            These appear in the chat&apos;s model picker. Saving an API key auto-fetches available models from that
            provider; you can also sync or customize them below.
          </p>
        </div>
        <ul className="flex flex-col gap-3">
          {rows.map((r) => {
            const p = providerOf(r.provider);
            return (
              <li key={r.key} className="grid gap-2 rounded-xl p-4 ring-1 ring-rule sm:grid-cols-12">
                <label className="flex flex-col gap-1 text-xs text-ink-soft sm:col-span-3">
                  Name in picker
                  <input value={r.label} onChange={(e) => setRow(r.key, { label: e.target.value })} className={input} />
                </label>
                <label className="flex flex-col gap-1 text-xs text-ink-soft sm:col-span-3">
                  Provider
                  <select
                    value={r.provider}
                    onChange={(e) =>
                      setRow(r.key, {
                        provider: e.target.value,
                        effort: providerOf(e.target.value)?.efforts ? r.effort ?? "medium" : null,
                      })
                    }
                    className={input}
                  >
                    {data.providers.map((x) => (
                      <option key={x.key} value={x.key}>
                        {x.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex flex-col gap-1 text-xs text-ink-soft sm:col-span-3">
                  Model name
                  <input
                    value={r.model}
                    placeholder={`e.g. ${MODEL_EXAMPLES[r.provider] ?? ""}`}
                    onChange={(e) => setRow(r.key, { model: e.target.value })}
                    className={input}
                  />
                </label>
                <label className="flex flex-col gap-1 text-xs text-ink-soft sm:col-span-3">
                  Effort
                  <select
                    value={r.effort ?? ""}
                    disabled={!p?.efforts}
                    onChange={(e) => setRow(r.key, { effort: e.target.value || null })}
                    className={`${input} disabled:opacity-50`}
                  >
                    {!p?.efforts && <option value="">Not supported</option>}
                    {p?.efforts && data.efforts.map((x) => <option key={x} value={x}>{x}</option>)}
                  </select>
                </label>
                <div className="flex items-center justify-between gap-2 sm:col-span-12">
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="radio"
                      name="default-model"
                      checked={defaultKey === r.key}
                      onChange={() => setDefaultKey(r.key)}
                    />
                    Default
                    {p && !p.configured && (
                      <span className="text-xs text-amber-700 dark:text-amber-400">· {p.label} has no API key</span>
                    )}
                  </label>
                  <button
                    type="button"
                    disabled={rows.length === 1}
                    onClick={() => {
                      setRows((rs) => rs.filter((x) => x.key !== r.key));
                      if (defaultKey === r.key) setDefaultKey(rows.find((x) => x.key !== r.key)?.key ?? "");
                    }}
                    className="rounded-lg px-3 py-1 text-sm text-red-700 ring-1 ring-red-200 hover:bg-red-50 disabled:opacity-40 dark:text-red-300 dark:ring-red-900 dark:hover:bg-red-950"
                  >
                    Remove
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() =>
              setRows((rs) => [...rs, { key: newKey(), id: "", label: "", provider: "openai", model: "", effort: null }])
            }
            className="rounded-lg px-3 py-1.5 text-sm ring-1 ring-rule hover:bg-sheet"
          >
            Add model
          </button>
          <button
            type="button"
            onClick={sync}
            disabled={syncing || saving}
            className="rounded-lg px-3 py-1.5 text-sm ring-1 ring-rule hover:bg-sheet disabled:opacity-40"
          >
            {syncing ? "Syncing models…" : "Sync models from API keys"}
          </button>
        </div>
      </section>

      <div className="sticky bottom-0 flex items-center gap-3 border-t border-rule bg-paper py-3">
        <button
          type="button"
          onClick={save}
          disabled={saving || syncing}
          className="rounded-lg bg-carbon px-4 py-2 text-sm font-medium text-white hover:bg-carbon-deep disabled:opacity-40"
        >
          {saving ? "Saving…" : "Save settings"}
        </button>
        {message && (
          <p
            role={message.ok ? "status" : "alert"}
            className={`text-sm ${message.ok ? "text-emerald-700 dark:text-emerald-400" : "text-red-700 dark:text-red-300"}`}
          >
            {message.text}
          </p>
        )}
      </div>
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex items-center justify-between border-b border-rule px-4 py-3">
        <h1 className="text-base font-semibold">Settings</h1>
        <Link
          href="/"
          className="rounded-lg px-3 py-1.5 text-sm ring-1 ring-rule hover:bg-sheet"
        >
          Back to chat
        </Link>
      </header>
      <main className="mx-auto flex w-full max-w-4xl flex-col gap-8 px-4 py-6">{children}</main>
    </div>
  );
}
