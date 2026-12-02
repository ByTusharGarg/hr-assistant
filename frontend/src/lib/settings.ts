// Shapes of GET/PUT /api/settings, plus helpers for the model picker and Settings page.

export type ProviderInfo = {
  key: string;
  label: string;
  fields: ("api_key" | "base_url")[];
  efforts: boolean;
  env_key: string | null;
  key_source: "settings" | "env" | null;
  key_hint: string | null; // last four characters of a stored key
  base_url: string | null;
  configured: boolean;
};

export type ModelInfo = {
  id: string;
  label: string;
  provider: string;
  model: string;
  effort: string | null;
  available: boolean; // its provider has credentials
};

export type SettingsData = {
  providers: ProviderInfo[];
  models: ModelInfo[];
  default_model: string;
  efforts: string[];
};

export type SettingsUpdate = {
  // api_key: omitted or null keeps the stored key, "" removes it
  providers: Record<string, { api_key?: string | null; base_url?: string }>;
  models: { id: string; label: string; provider: string; model: string; effort: string | null }[];
  default_model: string;
};

export const MODEL_EXAMPLES: Record<string, string> = {
  anthropic: "claude-sonnet-5-5",
  openai: "gpt-5",
  gemini: "gemini-3.5-flash-lite",
  groq: "llama-3.3-70b-versatile",
  mistral: "mistral-large-latest",
  deepseek: "deepseek-chat",
  openrouter: "meta-llama/llama-3.3-70b-instruct",
  xai: "grok-4",
  ollama: "llama3.3",
};

export function slugify(text: string): string {
  return (
    text
      .toLowerCase()
      .replace(/[^a-z0-9._-]+/g, "-")
      .replace(/^[-._]+|-+$/g, "")
      .slice(0, 64) || "model"
  );
}

/** The model to preselect: the user's last pick if it still exists and has a key, else the
 * default if it has one, else the first model that does (so Send works straight away). */
export function pickModel(settings: SettingsData, remembered: string | null): string {
  const usable = (id: string | null) => settings.models.some((m) => m.id === id && m.available);
  if (usable(remembered)) return remembered as string;
  if (usable(settings.default_model)) return settings.default_model;
  return settings.models.find((m) => m.available)?.id ?? settings.default_model;
}
