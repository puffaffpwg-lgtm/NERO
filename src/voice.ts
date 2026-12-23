/**
 * Озвучка ответов NERO локальным Qwen3-TTS либо облачным ElevenLabs по выбору.
 *
 * Rust-команды отдают WAV или MP3 байтами, поэтому во frontend нет API-ключей
 * или прямых сетевых запросов к TTS. Аудио живёт как временный Blob URL.
 */
import { invoke } from "@tauri-apps/api/core";

// "stopped" означает, что TTS-процесс не запущен: Rust возвращает его без
// запуска child-процесса, чтобы опрос статуса не поднимал модель зря.
export type TtsPhase = "stopped" | "starting" | "loading" | "ready" | "failed" | "disabled";

export type TtsStatus = {
  phase: TtsPhase;
  error?: string | null;
  load_seconds?: number;
  sample_rate?: number;
  avg_rtf?: number;
  voices?: string[];
  local_only?: boolean;
};

export const VOICE_STORAGE_KEY = "nero.voice.enabled";
export const VOICE_PRESET_KEY = "nero.voice.preset";
export const SPEECH_PROVIDER_KEY = "nero.voice.provider";
export const ELEVENLABS_VOICE_KEY = "nero.elevenlabs.voice_id";
export const ELEVENLABS_MODEL_KEY = "nero.elevenlabs.model_id";
export const RESELLAPI_VOICE_KEY = "nero.resellapi.voice_id";
export const RESELLAPI_MODEL_KEY = "nero.resellapi.model_id";
export const DEFAULT_ELEVENLABS_VOICE_ID = "";
export const DEFAULT_ELEVENLABS_MODEL_ID = "";
export type SpeechProvider = "qwen" | "elevenlabs" | "resellapi" | "configured" | "none";
export function readLegacySpeechProvider(): SpeechProvider {
  try {
    const value = localStorage.getItem(SPEECH_PROVIDER_KEY);
    return value === "elevenlabs" || value === "resellapi" ? value : "qwen";
  }
  catch { return "qwen"; }
}
export function readManagedSpeech() {
  try {
    const raw = localStorage.getItem("nero.ai.speech.route.v1");
    if (!raw) return null;
    const value = JSON.parse(raw);
    return typeof value.enabled === "boolean" ? value as { enabled: boolean; id?: string; revision?: number; legacy?: string; name?: string; local?: boolean; voice?: string; routeToken?: string } : null;
  } catch { return null; }
}
export function readSpeechProvider(): SpeechProvider {
  const managed = readManagedSpeech();
  if (managed) return !managed.enabled ? "none" : managed.legacy === "qwen" ? "qwen" : "configured";
  try { return localStorage.getItem(SPEECH_PROVIDER_KEY) ? readLegacySpeechProvider() : localStorage.getItem(VOICE_STORAGE_KEY) === "1" ? "qwen" : "none"; }
  catch { return "none"; }
}
export function speechRouteLabel(): string {
  const provider = readSpeechProvider();
  if (provider === "none") return "Не назначено";
  if (provider === "configured") {
    const managed = readManagedSpeech();
    return `${managed?.name ?? "Выбранный TTS"} · ${managed?.local ? "локально" : "облако"}`;
  }
  return provider === "qwen" ? "Qwen3-TTS · локально" : provider === "resellapi" ? "ResellAPI → ElevenLabs · облако" : "ElevenLabs · облако";
}
export function readElevenLabsSettings() {
  try {
    return {
      voiceId: localStorage.getItem(ELEVENLABS_VOICE_KEY) || DEFAULT_ELEVENLABS_VOICE_ID,
      modelId: localStorage.getItem(ELEVENLABS_MODEL_KEY) || DEFAULT_ELEVENLABS_MODEL_ID,
    };
  } catch {
    return { voiceId: DEFAULT_ELEVENLABS_VOICE_ID, modelId: DEFAULT_ELEVENLABS_MODEL_ID };
  }
}
export function readResellApiSettings() {
  try {
    return {
      voiceId: localStorage.getItem(RESELLAPI_VOICE_KEY) || "",
      modelId: localStorage.getItem(RESELLAPI_MODEL_KEY) || "",
    };
  } catch { return { voiceId: "", modelId: "" }; }
}
/** Sentence-level chunks; never split a voice request on individual tokens. */
export function splitCloudSpeech(text: string): string[] {
  const sentences = text.replace(/```[\s\S]*?```/g, " ").replace(/\s+/g, " ").trim()
    .split(/(?<=[.!?…])\s+/);
  const chunks: string[] = [];
  let current = "";
  const add = (piece: string) => {
    if (!piece) return;
    if (current && current.length + piece.length + 1 > 500) {
      chunks.push(current);
      current = "";
    }
    current = current ? `${current} ${piece}` : piece;
  };
  for (const sentence of sentences) {
    if (sentence.length <= 500) { add(sentence); continue; }
    // Only an exceptionally long sentence is split at word boundaries.
    let fragment = "";
    const words = sentence.split(/\s+/);
    for (const word of words) {
      if (!word) continue;
      if (word.length > 600) continue;
      if (fragment && fragment.length + word.length + 1 > 500) {
        add(fragment); fragment = "";
      }
      fragment = fragment ? `${fragment} ${word}` : word;
    }
    add(fragment);
  }
  if (current) chunks.push(current);
  return chunks;
}

export const VOICE_PRESETS: Record<string, string> = {
  nero: "Нейтральный · тёплый разговорный женский",
  nero_playful: "Дерзкий · игривый и чуть хриплый",
  nero_calm: "Спокойный · мягкий и неспешный",
};

export function readVoiceEnabled(): boolean {
  try { return localStorage.getItem(VOICE_STORAGE_KEY) === "1"; }
  catch { return false; }
}

export function readVoicePreset(): string {
  const managed = readManagedSpeech();
  if (managed?.enabled && managed.legacy === "qwen" && managed.voice && managed.voice in VOICE_PRESETS) return managed.voice;
  try {
    const value = localStorage.getItem(VOICE_PRESET_KEY);
    return value && value in VOICE_PRESETS ? value : "nero";
  } catch { return "nero"; }
}

export function voiceErrorText(code: string): string {
  const known = [
    "elevenlabs_key_unavailable", "elevenlabs_invalid_key", "elevenlabs_access_denied",
    "elevenlabs_voice_unavailable", "elevenlabs_model_unavailable",
    "elevenlabs_output_format_unavailable", "elevenlabs_text_rejected",
    "elevenlabs_request_rejected", "elevenlabs_provider_unavailable",
    "elevenlabs_redirect_blocked",
    "elevenlabs_rate_limited", "elevenlabs_quota_exceeded",
    "elevenlabs_network_error", "audio_playback_failed",
    "elevenlabs_provider_error", "invalid_settings", "backend_unavailable",
    "resellapi_key_unavailable", "resellapi_invalid_key", "resellapi_quota_exceeded",
    "resellapi_access_denied", "resellapi_voice_unavailable", "resellapi_invalid_settings",
    "resellapi_rate_limited", "resellapi_job_conflict", "resellapi_job_failed",
    "resellapi_job_timeout", "resellapi_provider_unavailable", "resellapi_redirect_blocked",
    "resellapi_network_error", "resellapi_unsafe_audio_url", "resellapi_invalid_audio",
    "resellapi_provider_error",
    "model_not_ready", "tts_not_packaged", "tts_unavailable", "tts_start_failed",
    "tts_start_timeout", "synthesis_failed", "tts_timeout", "empty_text",
  ].find(item => code.includes(item)) ?? code;
  switch (known) {
    case "model_not_ready": return "Модель голоса ещё загружается.";
    case "tts_not_packaged": return "Голос доступен только в режиме разработки.";
    case "tts_not_configured":
    case "configured_tts_not_configured": return "Назначьте активную озвучку в AI-провайдерах → Голос.";
    case "configured_tts_quota": return "Лимит или недостаток кредитов выбранного TTS.";
    case "configured_tts_credentials": return "Проверьте ключ и разрешения выбранного TTS.";
    case "configured_tts_changed": return "Настройки TTS изменились. Подтвердите назначение; для Discord перезапустите бота.";
    case "configured_tts_network": return "Выбранный TTS не ответил. Автоматического переключения нет.";
    case "configured_tts_destination": return "Адрес TTS отклонён. Ключ на другой хост не отправлен.";
    case "configured_speech_failed": return "Выбранный TTS не вернул совместимое аудио.";
    case "tts_unavailable":
    case "tts_start_failed":
    case "tts_start_timeout": return "Не удалось запустить локальный TTS. Проверь backend/tts/.venv.";
    case "synthesis_failed": return "Синтез речи не удался.";
    case "tts_timeout": return "Голос не ответил вовремя.";
    case "empty_text": return "Нечего озвучивать.";
    case "elevenlabs_key_unavailable": return "Сохрани API-ключ ElevenLabs в настройках.";
    case "elevenlabs_invalid_key": return "ElevenLabs отклонил API-ключ. Создай новый ключ ElevenLabs с доступом к Text to Speech и сохрани его в настройках NERO.";
    case "elevenlabs_access_denied": return "ElevenLabs запретил доступ к модели или голосу.";
    case "elevenlabs_voice_unavailable": return "Этот Voice ID недоступен для ключа ElevenLabs.";
    case "elevenlabs_model_unavailable": return "ElevenLabs не принимает этот Model ID. Проверь модель в настройках.";
    case "elevenlabs_output_format_unavailable": return "ElevenLabs не разрешает выбранный формат MP3 для этого аккаунта.";
    case "elevenlabs_text_rejected": return "ElevenLabs отклонил текст озвучки.";
    case "elevenlabs_request_rejected": return "ElevenLabs отклонил запрос (HTTP 400/422). Проверь Voice ID, Model ID и доступ к ним.";
    case "elevenlabs_provider_unavailable": return "Сервис ElevenLabs временно недоступен (HTTP 500/503).";
    case "elevenlabs_redirect_blocked": return "Вместо аудио получено перенаправление HTTP 3xx. Из соображений безопасности NERO не отправляет ключ по неизвестному адресу. Проверь доступ к api.elevenlabs.io и настройки сети.";
    case "elevenlabs_rate_limited": return "Лимит ElevenLabs или недостаточно баланса.";
    case "elevenlabs_quota_exceeded": return "На аккаунте ElevenLabs недостаточно кредитов для озвучки.";
    case "elevenlabs_network_error": return "Ошибка связи с ElevenLabs.";
    case "audio_playback_failed": return "Аудио получено, но не воспроизводится. Проверь устройство вывода звука.";
    case "elevenlabs_provider_error": return "ElevenLabs вернул неожиданный ответ вместо аудио.";
    case "backend_unavailable": return "Backend недоступен для ElevenLabs.";
    case "invalid_settings": return "Проверь Voice ID и Model ID ElevenLabs.";
    case "resellapi_key_unavailable": return "Сохрани ключ resell_api_… в настройках ResellAPI.";
    case "resellapi_invalid_key": return "ResellAPI отклонил ключ. Нужен API-ключ из «Профиль и API», не код покупки.";
    case "resellapi_quota_exceeded": return "Недостаточно кредитов озвучки в ResellAPI.";
    case "resellapi_access_denied": return "ResellAPI запретил доступ к озвучке.";
    case "resellapi_voice_unavailable": return "Голос или задание недоступны в ResellAPI.";
    case "resellapi_invalid_settings": return "Проверь Voice ID и Model ID по каталогу ResellAPI.";
    case "resellapi_rate_limited": return "ResellAPI ограничил частоту запросов. Попробуй позже.";
    case "resellapi_job_conflict": return "Задание уже существует или выполняется. Повторно создавать его нельзя.";
    case "resellapi_job_failed": return "Задание озвучки завершилось ошибкой в ResellAPI.";
    case "resellapi_job_timeout": return "Задание ещё выполняется в ResellAPI. Не запускай его повторно сразу: это может списать кредиты.";
    case "resellapi_provider_unavailable": return "Сервис ResellAPI временно недоступен.";
    case "resellapi_redirect_blocked": return "ResellAPI перенаправил запрос. NERO не отправляет ключ на другой адрес.";
    case "resellapi_network_error": return "Ошибка сети ResellAPI. Задание могло создаться: не повторяй сразу.";
    case "resellapi_unsafe_audio_url": return "ResellAPI вернул адрес аудио вне разрешённого пути. Ключ туда не отправлялся.";
    case "resellapi_invalid_audio": return "ResellAPI вернул файл не в формате MP3 или слишком большой файл.";
    case "resellapi_provider_error": return "Неожиданный ответ ResellAPI. Проверь настройки и статус задания.";
    default: return "Голос недоступен. Проверь настройки и подключение.";
  }
}

/**
 * Ждёт готовности модели. Первый запуск грузит веса ~11-15 с, и без ожидания
 * первая же озвучка после включения голоса молча провалилась бы в 503.
 */
export async function waitTtsReady(timeoutMs = 45000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  let requested = false;
  for (;;) {
    try {
      const status = await invoke<TtsStatus>("tts_status");
      if (status.phase === "ready") return true;
      if (status.phase === "failed") return false;
      // Процесс ещё не поднят (phase "stopped"): поднимаем его один раз.
      // tts_load сам запускает child-процесс и начинает загрузку весов.
      if (status.phase === "stopped" && !requested) {
        requested = true;
        await invoke("tts_load").catch(() => { /* статус покажет проблему */ });
      }
    } catch {
      // Процесс поднимается: ответ ещё не готов, пробуем снова до дедлайна.
    }
    if (Date.now() > deadline) return false;
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
}

/**
 * Последовательный воспроизводитель фраз с опережающим синтезом.
 *
 * Пока играет фраза N, фраза N+1 уже синтезируется. Это не потоковый режим
 * модели (в qwen-tts 0.1.1 настоящего стриминга вывода нет), а честная
 * очередь законченных фраз: пауза между ними — только время синтеза,
 * а не вся длина ответа.
 */
export class SpeechQueue {
  private audio: HTMLAudioElement | null = null;
  private urls: string[] = [];
  private token = 0;
  private playing = false;
  // Активный ожидающий проигрыватель: pause() не вызывает onended, поэтому
  // остановку нужно доводить до resolve вручную, иначе очередь зависнет.
  private abort: (() => void) | null = null;

  get active(): boolean { return this.playing; }

  async speak(phrases: string[], voice: string, onPhase?: (phase: string) => void,
              provider: SpeechProvider = "qwen"): Promise<boolean> {
    this.stop();
    const myToken = ++this.token;
    if (!phrases.length) return false;
    this.playing = true;
    const managed = provider === "configured" ? readManagedSpeech() : null;

    try {
      // Опережающий синтез: стартуем следующую фразу, не дожидаясь окончания
      // воспроизведения текущей.
      let pending = this.synthesize(phrases[0], voice, myToken, provider, managed);
      for (let index = 0; index < phrases.length; index += 1) {
        if (this.token !== myToken) return false;
        const current = await pending;
        if (this.token !== myToken) return false;
        if (current.error) throw current.error;
        if (!current.buffer) throw new Error("synthesis_failed");
        // Do not prepay for another cloud phrase while the user may stop playback.
        const next = provider === "qwen" && index + 1 < phrases.length
          ? this.synthesize(phrases[index + 1], voice, myToken, provider, managed) : null;
        onPhase?.("playing");
        await this.play(current.buffer, provider === "qwen" ? "audio/wav" : "audio/mpeg");
        if (this.token !== myToken) return false;
        if (next) pending = next;
        else if (index + 1 < phrases.length) pending = this.synthesize(phrases[index + 1], voice, myToken, provider, managed);
      }
      return true;
    } finally {
      if (this.token === myToken) { this.playing = false; onPhase?.("idle"); }
    }
  }

  private async synthesize(text: string, voice: string, myToken: number,
                           provider: SpeechProvider, managed: ReturnType<typeof readManagedSpeech> = null): Promise<{buffer?: ArrayBuffer; error?: unknown}> {
    try {
      if (provider === "none") throw new Error("tts_not_configured");
      const buffer = provider === "configured"
        ? await invoke<ArrayBuffer>("ai_speech_speak", { text, expectedProvider: managed?.id ?? null, routeToken: managed?.routeToken ?? null })
        : provider === "elevenlabs"
        ? await invoke<ArrayBuffer>("elevenlabs_speak", {
            text, voiceId: readElevenLabsSettings().voiceId,
            modelId: readElevenLabsSettings().modelId,
          })
        : provider === "resellapi"
        ? await invoke<ArrayBuffer>("resellapi_speak", {
            text, voiceId: readResellApiSettings().voiceId,
            modelId: readResellApiSettings().modelId,
          })
        : await invoke<ArrayBuffer>("tts_speak", { text, voice, generation: myToken });
      return { buffer };
    } catch (error) { return { error }; }
  }

  private play(buffer: ArrayBuffer, mime: string): Promise<void> {
    return new Promise((resolve, reject) => {
      // Копируем: ArrayBuffer уже отдан WebView, повторное использование не гарантировано.
      const url = URL.createObjectURL(new Blob([buffer.slice(0)], { type: mime }));
      this.urls.push(url);
      const audio = new Audio(url);
      this.audio = audio;
      let settled = false;
      const finish = (failed = false) => {
        if (settled) return;
        settled = true;
        this.abort = null;
        // Пауза именно здесь: stop() обнуляет this.audio до своей проверки,
        // иначе прерванная фраза продолжила бы играть после revoke.
        audio.pause();
        URL.revokeObjectURL(url);
        this.urls = this.urls.filter((item) => item !== url);
        if (this.audio === audio) this.audio = null;
        if (failed) reject(new Error("audio_playback_failed"));
        else resolve();
      };
      this.abort = () => finish();
      audio.onended = () => finish();
      audio.onerror = () => finish(true);
      audio.play().catch(() => finish(true));
    });
  }

  stop(): void {
    this.token += 1;
    this.playing = false;
    if (this.abort) { const abort = this.abort; this.abort = null; abort(); }
    if (this.audio) { this.audio.pause(); this.audio = null; }
    for (const url of this.urls) URL.revokeObjectURL(url);
    this.urls = [];
    // Сообщаем серверу, чтобы он перестал синтезировать оставшиеся фразы
    // прерванного ответа: каждый лишний синтез стоит секунды GPU-времени.
    void invoke("tts_cancel", { generation: this.token }).catch(() => { /* best effort */ });
  }

  /**
   * Синхронизация после перезагрузки WebView: счётчик клиента обнулился, а
   * живой TTS-процесс может помнить больший номер и отклонить первую озвучку.
   */
  reset(): void {
    this.token = 0;
    void invoke("tts_cancel", { generation: 0 }).catch(() => { /* best effort */ });
  }
}

export const speech = new SpeechQueue();
