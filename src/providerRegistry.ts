import { invoke } from "@tauri-apps/api/core";

export type Task = "dialogue" | "simple_dialogue" | "memory" | "speech" | "image_generation" | "image_edit" | "vision";
export type ProviderDraft = { name: string; base_url: string; chat_protocol: "chat_completions" | "responses" | "anthropic" | null;
  tts_protocol: "resellapi_jobs" | "elevenlabs_tts" | "openai_speech" | null; model_id: string; voice_id: string; streaming: boolean };
export type ProviderProfile = ProviderDraft & { id: string; revision: number; legacy: string | null; credential_bound: boolean; network_allowed: boolean };
export type TaskRoute = { task: Task; provider_id: string | null; model_id: string; voice_id: string; enabled: number; consent_revision: number | null; context_tokens?: number | null; route_version?: string | null };
export type RegistrySnapshot = { providers: ProviderProfile[]; routes: TaskRoute[];
  checks: { provider_id: string; model_id: string; capability: string; revision: number; status: string; latency_ms: number; checked_at: string }[];
  catalogs: { provider_id: string; count: number; revision: number; updated_at: string }[]; future_tasks: Task[] };
export type RegistryResult = { status: string; state?: RegistrySnapshot; provider_id?: string; models?: string[]; latency_ms?: number; capability?: string };
export const SPEECH_ROUTE_CACHE = "nero.ai.speech.route.v1";

export function legacyMigration(storage: Pick<Storage, "getItem">) {
  return { provider: storage.getItem("nero.provider") ?? "", starimg_model: storage.getItem("nero.starimg.model") ?? "",
    ollama_model: storage.getItem("nero.ollama.model") ?? "", speech_provider: storage.getItem("nero.voice.provider") || (storage.getItem("nero.voice.enabled") === "1" ? "qwen" : ""),
    eleven_voice: storage.getItem("nero.elevenlabs.voice_id") ?? "", eleven_model: storage.getItem("nero.elevenlabs.model_id") ?? "",
    resell_voice: storage.getItem("nero.resellapi.voice_id") ?? "", resell_model: storage.getItem("nero.resellapi.model_id") ?? "",
    qwen_voice: storage.getItem("nero.voice.preset") ?? "" };
}

export function routeProfile(snapshot: RegistrySnapshot, task: Task) {
  const route = snapshot.routes.find(item => item.task === task);
  const profile = route?.provider_id ? snapshot.providers.find(item => item.id === route.provider_id) : undefined;
  return { route, profile };
}

export function cacheSpeechRoute(snapshot: RegistrySnapshot, storage: Pick<Storage, "setItem"> = localStorage) {
  const dialogue = routeProfile(snapshot, "dialogue");
  if (dialogue.route) storage.setItem("nero.ai.dialogue.route.v1", JSON.stringify({ enabled: !!dialogue.route.enabled && !!dialogue.profile,
    name: dialogue.profile?.name, local: dialogue.profile ? /^(?:https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\]))(?::|\/)/.test(dialogue.profile.base_url) : false }));
  const { route, profile } = routeProfile(snapshot, "speech");
  if (!route) return; // Do not touch the previous user's route before an explicit selection.
  storage.setItem(SPEECH_ROUTE_CACHE, JSON.stringify({ enabled: !!route.enabled && !!profile,
    id: profile?.id, revision: profile?.revision, name: profile?.name, legacy: profile?.legacy,
    voice: route.voice_id, routeToken: profile ? `${profile.revision}_${route.route_version}` : undefined, local: profile ? /^(?:https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\]))(?::|\/)/.test(profile.base_url) : false }));
}

export async function registryAction(action: Record<string, unknown>): Promise<RegistryResult> {
  const result = await invoke<RegistryResult>("ai_manage", { action });
  if (result.state) cacheSpeechRoute(result.state);
  return result;
}

let migration: Promise<RegistrySnapshot> | null = null;
export async function ensureProviderMigration(): Promise<RegistrySnapshot> {
  if (!migration) {
    migration = (async () => {
      const result = await registryAction({ op: "migrate", legacy: legacyMigration(localStorage) });
      if (result.status !== "ok" || !result.state) throw Error(result.status);
      return result.state;
    })().catch(error => { migration = null; throw error; });
  }
  await migration;
  const snapshot = await invoke<RegistrySnapshot>("ai_registry_get");
  cacheSpeechRoute(snapshot);
  return snapshot;
}

export const registryErrors: Record<string, string> = {
  smart_route_unavailable: "Smart Router: простая модель недоступна или согласие изменилось. Проверьте назначение либо отключите Router. Запрос не перенаправлен.",
  model_context_too_small: "Окно выбранной модели слишком мало для системных правил и запроса. Увеличьте бюджет модели.",
  key_unavailable: "Сохраните API-ключ в Credential Manager.", invalid_key: "Провайдер отклонил API-ключ.",
  invalid_request: "Проверьте поля и допустимый адрес API.", protocol_required: "Выберите хотя бы один поддерживаемый протокол.",
  route_not_configured: "Назначьте провайдера и модель для этой задачи.", route_consent_required: "Подтвердите назначение после изменения провайдера.",
  network_consent_required: "Сначала разрешите соединение с этим провайдером.", unsupported: "Эта функция не поддерживается выбранным адаптером.",
  configuration_changed: "Конфигурация изменилась. Обновите список и повторите выбор.",
  assigned_provider_confirmation_required: "Изменение затронет назначенные задачи. Требуется подтверждение.",
  invalid_response: "Ответ не соответствует выбранному протоколу.", invalid_stream: "Поток оборвался или завершился некорректно.",
  network_error: "Не удалось подключиться к выбранному адресу.", timeout: "Провайдер не ответил вовремя.",
  redirect_denied: "Перенаправление отклонено: ключ на другой адрес не отправлен.", unsafe_destination: "Адрес назначения недопустим.",
  rate_limited: "Превышен лимит запросов или баланса.", quota_exceeded: "Недостаточно кредитов у провайдера.",
  capability_not_confirmed: "Поддержка возможности не подтвердилась.", endpoint_or_model_unavailable: "Endpoint или модель недоступны.",
  model_required: "Укажите Model ID.", voice_required: "Для этого протокола нужен Voice ID.",
  voice_and_model_required: "Для этого протокола нужны Voice ID и Model ID.",
  credential_cleanup_required: "Не удалось очистить ключ. Профиль сохранён без привязки ключа; повторите удаление после восстановления доступа к Credential Manager.",
};
export function registryError(code: string) { return registryErrors[code] ?? `Операция не выполнена (${code}).`; }

export function routingReason(reason?: string): string {
  return ({ simple_greeting: "Smart Router · простая модель: точное приветствие без истории.",
    simple_fact: "Smart Router · простая модель: общий вопрос из разрешённого списка без истории.",
    main_context: "Smart Router · основная модель: есть предыдущий контекст или личная тема.",
    main_uncertain: "Smart Router · основная модель: нет уверенного совпадения с простым обращением." } as Record<string, string>)[reason ?? ""] ?? "";
}

export function simpleRouteReady(profile: ProviderProfile | undefined, model: string): boolean {
  if (!profile || !model.trim() || !(profile.chat_protocol || ["starimg", "ollama"].includes(profile.legacy ?? ""))) return false;
  const local = /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::|\/)/.test(profile.base_url);
  return local || !!profile.legacy || profile.credential_bound;
}

// User supplied context window, never inferred from an arbitrary Model ID.
export function contextWindow(value: string): number | null {
  if (!value.trim()) return null;
  if (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)) || Number(value) < 1025 || Number(value) > 10_000_000) {
    throw new Error("Укажите целое окно от 1025 до 10000000 токенов или оставьте поле пустым.");
  }
  return Number(value);
}
