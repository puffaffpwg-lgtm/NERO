import type { RegistrySnapshot } from "./providerRegistry";

export type Accuracy = "exact" | "estimated" | "unknown";
export const accuracyLabel = { exact: "Точные usage API", estimated: "Оценка", unknown: "Неполные / неизвестные данные" };
export type UsageSnapshot = {
  accounts: { provider_id: string; calculated_balance: string; accuracy: Accuracy; unpriced_requests: number;
    forecast: { accuracy: Accuracy; cost_per_day: string | null; days_remaining: string | null } }[];
  coefficients: { provider_id: string; model_id: string; coefficient: string }[];
  groups: { provider_id: string | null; model_id: string; task: string; source: string; protocol: string; local: number;
    accuracy: Accuracy; requests: number; input_tokens: number | null; output_tokens: number | null;
    known_input_requests: number; known_output_requests: number; priced_requests: number; cost: string | null; statuses: string[] }[];
  adjustments: { id: number; provider_id: string; kind: string; amount: string; created_at: string }[];
  since: string; until: string; tts_accounting: "separate_voice_ledger"; voice: VoiceSnapshot;
};
export type VoiceSnapshot = {
  accounts: { provider_id: string; unit: string; calculated_balance: string; accuracy: Accuracy; unpriced_requests: number }[];
  coefficients: { provider_id: string; model_id: string; unit: string; basis: string; coefficient: string }[];
  groups: { provider_id: string | null; model_id: string; source: string; protocol: string; accuracy: Accuracy; requests: number; characters_sent: number; billed_characters: string | null; cost: string | null; unit: string | null; priced_requests: number; statuses: string[] }[];
  adjustments: { id: number; provider_id: string; unit: string; amount: string; created_at: string }[];
};
export type UsageAction = { domain?: "voice"; unit?: string; basis?: string; op: "balance" | "top_up" | "coefficient"; provider_id: string; model_id?: string; value: string };
export function voiceAction(op: "balance" | "coefficient", provider: string, model: string, raw: string, models: string[], unit: string, basis: string): UsageAction {
  if (!["credits", "billed_character", "provider_unit"].includes(unit) || !["sent_character", "billed_character"].includes(basis)) throw Error("Выберите единицу и основу коэффициента.");
  return { ...usageAction(op, provider, model, raw, models), domain: "voice", unit, basis };
}
export function usageAction(op: UsageAction["op"], provider: string, model: string, raw: string, models: string[]): UsageAction {
  if (!provider || (op === "coefficient" && !models.includes(model))) throw Error("Выберите провайдера и зарегистрированную модель.");
  return { op, provider_id: provider, value: decimalInput(raw), ...(op === "coefficient" ? { model_id: model } : {}) };
}
export async function configureUsage(invoke: <T>(command: string, args?: Record<string, unknown>) => Promise<T>, action: UsageAction) {
  const result = await invoke<{ status: string }>("ai_usage_configure", { action });
  if (result.status !== "ok") return { status: result.status };
  return { status: "ok", usage: await invoke<UsageSnapshot>("ai_usage_get") };
}
export async function loadUsage(invoke: <T>(command: string, args?: Record<string, unknown>) => Promise<T>) {
  const [registry, usage] = await Promise.all([invoke<RegistrySnapshot>("ai_registry_get"), invoke<UsageSnapshot>("ai_usage_get")]);
  const entries = await Promise.all(registry.providers.map(async p => {
    const result = await invoke<{ status: string; models?: string[] }>("ai_manage", { action: { op: "cached_catalog", provider_id: p.id, revision: p.revision } });
    if (result.status !== "ok") throw Error("cached_catalog_unavailable");
    return [p.id, result.models ?? []] as const;
  }));
  return { registry, usage, catalogs: Object.fromEntries(entries) };
}
export function decimalInput(raw: string): string {
  const value = raw.trim().replace(",", ".");
  if (!/^\d+(?:\.\d{1,12})?$/.test(value) || value.length > 128) throw Error("Введите число от 0 до 1000000000000, до 12 знаков после запятой, без экспоненты.");
  const [whole, fraction = ""] = value.split(".");
  const normalized = whole.replace(/^0+(?=\d)/, "");
  if (normalized.length > 13 || (normalized.length === 13 && (normalized > "1000000000000" || /[1-9]/.test(fraction)))) throw Error("Максимум — 1000000000000.");
  return normalized + (fraction ? `.${fraction}` : "");
}
// Text-only precision: never convert monetary strings through binary floating point.
export function displayDecimal(value: string | null, precision = 12): string {
  if (value === null) return "Нет данных";
  const scientific = /^(-?)(\d+)(?:\.(\d+))?[eE]([+-]?\d+)$/.exec(value);
  if (scientific) {
    const exponent = parseInt(scientific[4], 10);
    if (Math.abs(exponent) > 100) return value;
    const digits = scientific[2] + (scientific[3] ?? "");
    const point = scientific[2].length + exponent;
    value = scientific[1] + (point <= 0 ? `0.${"0".repeat(-point)}${digits}` : point >= digits.length ? digits + "0".repeat(point - digits.length) : `${digits.slice(0, point)}.${digits.slice(point)}`);
  }
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) return value;
  const fraction = (match[3] ?? "").slice(0, precision).replace(/0+$/, "");
  const truncated = /[1-9]/.test((match[3] ?? "").slice(precision));
  return `${truncated ? "≈ " : ""}${match[1]}${match[2]}${fraction ? `,${fraction}` : ""}`;
}
export function registeredModels(snapshot: RegistrySnapshot, id: string, cached: string[]) {
  return [...new Set([snapshot.providers.find(p => p.id === id)?.model_id ?? "", ...snapshot.routes.filter(r => r.provider_id === id).map(r => r.model_id),
    ...snapshot.checks.filter(c => c.provider_id === id).map(c => c.model_id), ...cached].filter(Boolean))].sort();
}
export const usageErrors: Record<string, string> = {
  provider_missing: "Провайдер удалён. Обновите список.", model_not_registered: "Модель отсутствует в реестре. Обновите список.",
  model_required: "Выберите модель.", balance_not_configured: "Сначала задайте расчётный остаток.",
  balance_limit: "Операция превышает допустимый баланс.", invalid_request: "Проверьте число и выбранную модель.",
};
