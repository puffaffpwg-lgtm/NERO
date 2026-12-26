import { useEffect, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import "./Settings.css";
import SystemPermissions from "./SystemPermissions";
import UpdateSettings from "./UpdateSettings";
import ProviderManager from "./ProviderManager";
import UsageBilling from "./BillingSettings";
import { activationVolume, desktopAudio, readActivationSettings, saveActivationSettings, type ActivationSettings } from "./activationSound";
import { readDialogueSettings, saveDialogueSettings, type DialogueSettings } from "./voiceDialogue";
import { PERSONALITY_STORAGE_KEY, PERSONALITY_STYLES, PersonalityStyle, readPersonalityStyle } from "./personality";
import {
  speech,
  VOICE_PRESET_KEY,
  VOICE_PRESETS,
  readVoiceEnabled,
  readVoicePreset,
  voiceErrorText,
  VOICE_STORAGE_KEY,
  SPEECH_PROVIDER_KEY,
  ELEVENLABS_VOICE_KEY,
  ELEVENLABS_MODEL_KEY,
  RESELLAPI_VOICE_KEY,
  RESELLAPI_MODEL_KEY,
  readLegacySpeechProvider as readSpeechProvider,
  readElevenLabsSettings,
  readResellApiSettings,
  splitCloudSpeech,
  type SpeechProvider,
  type TtsStatus,
} from "./voice";

const STARIMG_BASE_URL = "https://ai.starimg.ru/v1";
const MODEL_STORAGE_KEY = "nero.starimg.model";
const OLLAMA_MODEL_STORAGE_KEY = "nero.ollama.model";

export default function Settings({ desktopVoiceAvailable, isDesktopVoiceAllowed, onVoicePreviewSettled, prepareUpdate }: {
  prepareUpdate: () => void;
  desktopVoiceAvailable: boolean;
  isDesktopVoiceAllowed: () => boolean;
  onVoicePreviewSettled: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const elevenKeyInput = useRef<HTMLInputElement>(null);
  const resellKeyInput = useRef<HTMLInputElement>(null);
  const modelInput = useRef<HTMLInputElement>(null);
  const [stored, setStored] = useState<boolean | null>(null);
  const [model, setModel] = useState(() => {
    try { return localStorage.getItem(MODEL_STORAGE_KEY) ?? ""; }
    catch { return ""; }
  });
  const [provider, setProvider] = useState<"starimg" | "ollama">(() => {
    try { return localStorage.getItem("nero.provider") === "ollama" ? "ollama" : "starimg"; } catch { return "starimg"; }
  });
  const [ollamaModel, setOllamaModel] = useState("");
  const [ollamaModels, setOllamaModels] = useState<string[]>([]);
  const [personality, setPersonality] = useState<PersonalityStyle>(readPersonalityStyle);
  const [voice, setVoice] = useState<string>(readVoicePreset);
  const [voiceEnabled, setVoiceEnabled] = useState<boolean>(readVoiceEnabled);
  const [activation, setActivation] = useState(readActivationSettings);
  const [dialogue, setDialogue] = useState(readDialogueSettings);
  const syncActivation = useRef(Promise.resolve());
  const [speechProvider, setSpeechProvider] = useState<SpeechProvider>(readSpeechProvider);
  const [elevenSettings, setElevenSettings] = useState(readElevenLabsSettings);
  const [elevenKeyStored, setElevenKeyStored] = useState<boolean | null>(null);
  const [resellKeyStored, setResellKeyStored] = useState<boolean | null>(null);
  const [resellSettings, setResellSettings] = useState(readResellApiSettings);
  const [tts, setTts] = useState<TtsStatus | null>(null);
  const [voiceBusy, setVoiceBusy] = useState(false);
  const [busy, setBusy] = useState(true);
  const [notice, setNotice] = useState("");
  const desktop = isTauri();

  function changeActivation(next: ActivationSettings) {
    setActivation(next);
    try { saveActivationSettings(next); }
    catch { setNotice("Не удалось сохранить настройку сигнала."); return; }
    if (desktop) {
      syncActivation.current = syncActivation.current.then(() =>
        invoke<void>("discord_bot_activation_volume", { volume: activationVolume(next) })
      ).catch(() => setNotice("Не удалось передать громкость сигнала боту Discord."));
    }
  }

  function changeDialogue(next: DialogueSettings) {
    try { saveDialogueSettings(next); setDialogue(next); }
    catch { setNotice("Не удалось сохранить настройку диалога."); return; }
    if (desktop) {
      syncActivation.current = syncActivation.current.then(() =>
        invoke<void>("discord_bot_dialogue", { settings: next })
      ).catch(() => setNotice("Не удалось передать настройки диалога боту Discord."));
    }
  }

  useEffect(() => {
    let active = true;
    if (!desktop) { setBusy(false); return; }
    invoke<boolean>("starimg_key_exists")
      .then(value => { if (active) setStored(value); })
      .catch(() => { if (active) setNotice("Не удалось проверить хранилище Windows."); })
      .finally(() => { if (active) setBusy(false); });
    return () => {
      active = false;
      if (input.current) input.current.value = "";
    };
  }, [desktop]);

  useEffect(() => {
    if (!desktop) return;
    void invoke<boolean>("elevenlabs_key_exists")
      .then(setElevenKeyStored).catch(() => setElevenKeyStored(null));
    void invoke<boolean>("resellapi_key_exists")
      .then(setResellKeyStored).catch(() => setResellKeyStored(null));
  }, [desktop]);

  useEffect(() => {
    if (!desktop) return;
    invoke<{status: string; models: string[]}>("ollama_models")
      .then(result => { if (result.status === "ok") setOllamaModels(result.models); })
      .catch(() => {});
    try { setOllamaModel(localStorage.getItem(OLLAMA_MODEL_STORAGE_KEY) ?? ""); } catch { /* default */ }
  }, [desktop]);

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !desktop || !input.current) return;
    const key = input.current.value.trim();
    if (!key || key.length > 2048 || !/^[\x21-\x7e]+$/.test(key)) {
      setNotice("Введите ключ без пробелов, до 2048 символов.");
      input.current.value = "";
      return;
    }
    setBusy(true);
    input.current.value = "";
    try {
      await invoke("starimg_key_save", { key });
      setStored(true);
      setNotice("Ключ сохранён в Windows. Соединение с провайдером не проверялось.");
    } catch {
      setNotice("Не удалось сохранить ключ в хранилище Windows. Попробуйте ещё раз.");
    } finally { setBusy(false); }
  }

  async function remove() {
    if (busy || !desktop) return;
    setBusy(true);
    if (input.current) input.current.value = "";
    try {
      await invoke("starimg_key_delete");
      setStored(false);
      setNotice("Ключ удалён из NERO. Отзыв ключа у провайдера выполняется отдельно.");
    } catch { setNotice("Не удалось удалить ключ из хранилища Windows."); }
    finally { setBusy(false); }
  }

  function saveModel(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = modelInput.current?.value.trim() ?? "";
    if (!value || value.length > 200 || !/^[\x21-\x7e]+$/.test(value)) {
      setNotice("Введите точный ID модели без пробелов, до 200 символов.");
      return;
    }
    try {
      localStorage.setItem(MODEL_STORAGE_KEY, value);
      setModel(value);
      setNotice("ID модели сохранён локально. Запрос к провайдеру ещё не выполнялся.");
    } catch {
      setNotice("Не удалось сохранить ID модели в локальных настройках.");
    }
  }

  function saveProvider(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      localStorage.setItem("nero.provider", provider);
      if (provider === "ollama") localStorage.setItem(OLLAMA_MODEL_STORAGE_KEY, ollamaModel);
      setNotice(provider === "ollama" ? "Локальный режим Ollama выбран." : "Облачный режим Starimg выбран.");
    } catch { setNotice("Не удалось сохранить режим модели."); }
  }

  function savePersonality(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      localStorage.setItem(PERSONALITY_STORAGE_KEY, personality);
      setNotice("Профиль поведения NERO сохранён локально.");
    } catch { setNotice("Не удалось сохранить профиль поведения."); }
  }

  function saveVoice(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      if (speechProvider === "elevenlabs") {
        if (!/^[A-Za-z0-9]{1,80}$/.test(elevenSettings.voiceId) ||
            !/^[A-Za-z0-9_-]{1,80}$/.test(elevenSettings.modelId)) {
          setNotice("Проверь Voice ID и Model ID ElevenLabs."); return;
        }
        localStorage.setItem(ELEVENLABS_VOICE_KEY, elevenSettings.voiceId);
        localStorage.setItem(ELEVENLABS_MODEL_KEY, elevenSettings.modelId);
      }
      if (speechProvider === "resellapi") {
        if (!/^[A-Za-z0-9_-]{1,80}$/.test(resellSettings.voiceId) ||
            !/^[A-Za-z0-9_-]{1,80}$/.test(resellSettings.modelId)) {
          setNotice("Проверь Voice ID и Model ID ResellAPI."); return;
        }
        localStorage.setItem(RESELLAPI_VOICE_KEY, resellSettings.voiceId);
        localStorage.setItem(RESELLAPI_MODEL_KEY, resellSettings.modelId);
      }
      localStorage.setItem(VOICE_PRESET_KEY, voice);
      localStorage.setItem(SPEECH_PROVIDER_KEY, speechProvider);
      setNotice(speechProvider === "qwen" ? "Локальный голос Qwen3-TTS выбран." :
        speechProvider === "resellapi" ? "ResellAPI выбран. Облачная озвучка потребует подтверждения." :
          "ElevenLabs выбран. Текст будет отправляться в облако только после подтверждения при озвучке.");
    } catch { setNotice("Не удалось сохранить голос."); }
  }

  async function saveElevenKey(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const key = elevenKeyInput.current?.value.trim() ?? "";
    if (!key || key.length > 2048 || !/^[\x21-\x7e]+$/.test(key)) {
      setNotice("Введите ключ ElevenLabs без пробелов, до 2048 символов."); return;
    }
    if (elevenKeyInput.current) elevenKeyInput.current.value = "";
    try {
      await invoke("elevenlabs_key_save", { key });
      setElevenKeyStored(true);
      setNotice("Ключ ElevenLabs сохранён в Windows Credential Manager.");
    } catch { setNotice("Не удалось сохранить ключ ElevenLabs."); }
  }

  async function saveResellKey(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const key = resellKeyInput.current?.value.trim() ?? "";
    if (!key.startsWith("resell_api_")) {
      setNotice("Нужен API-ключ ResellAPI, начинающийся с resell_api_. Код покупки resell_ не подходит.");
      return;
    }
    try {
      await invoke("resellapi_key_save", { key });
      setResellKeyStored(true);
      if (resellKeyInput.current) resellKeyInput.current.value = "";
      setNotice("Ключ ResellAPI сохранён в Windows Credential Manager.");
    } catch { setNotice("Не удалось сохранить ключ ResellAPI."); }
  }

  async function removeResellKey() {
    try {
      await invoke("resellapi_key_delete");
      setResellKeyStored(false);
      setNotice("Ключ ResellAPI удалён из NERO.");
    } catch { setNotice("Не удалось удалить ключ ResellAPI."); }
  }

  async function removeElevenKey() {
    try {
      await invoke("elevenlabs_key_delete");
      setElevenKeyStored(false);
      setNotice("Ключ ElevenLabs удалён из NERO. При необходимости отзови его также в кабинете ElevenLabs.");
    } catch { setNotice("Не удалось удалить ключ ElevenLabs."); }
  }

  useEffect(() => {
    if (!desktop) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try { const status = await invoke<TtsStatus>("tts_status"); if (active) setTts(status); }
      catch { if (active) setTts(null); }
      if (active) timer = setTimeout(refresh, 8000);
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [desktop]);

  async function loadVoice() {
    if (!desktop) return;
    if (!import.meta.env.DEV) { setNotice("Qwen runtime не входит в этот Alpha-установщик. Выберите настроенный облачный TTS; автоматического переключения нет."); return; }
    setVoiceBusy(true);
    setNotice("Загружаем локальную модель голоса…");
    try { await invoke("tts_load"); setNotice("Модель голоса загружается. Обычно около 10 секунд."); }
    catch (error) { setNotice(voiceErrorText(String(error))); }
    finally { setVoiceBusy(false); }
  }

  async function unloadVoice() {
    if (!desktop) return;
    speech.stop();
    setVoiceBusy(true);
    try { await invoke("tts_unload"); setNotice("Модель голоса выгружена, VRAM освобождена."); }
    catch (error) { setNotice(voiceErrorText(String(error))); }
    finally { setVoiceBusy(false); }
  }

  async function previewVoice() {
    if (!desktop || !isDesktopVoiceAllowed() || speech.active) return;
    if (speechProvider === "elevenlabs") {
      const saved = readElevenLabsSettings();
      if (readSpeechProvider() !== "elevenlabs"
          || saved.voiceId !== elevenSettings.voiceId
          || saved.modelId !== elevenSettings.modelId) {
        setNotice("Сначала сохраните Voice ID и Model ID ElevenLabs."); return;
      }
    }
    if (speechProvider === "resellapi") {
      const saved = readResellApiSettings();
      if (readSpeechProvider() !== "resellapi" ||
          saved.voiceId !== resellSettings.voiceId ||
          saved.modelId !== resellSettings.modelId) {
        setNotice("Сначала сохрани Voice ID и Model ID ResellAPI."); return;
      }
      if (!resellKeyStored) { setNotice("Сначала сохрани ключ resell_api_…"); return; }
    }
    setVoiceBusy(true);
    setNotice("Синтезируем пример…");
    try {
      const phrase = "Привет! Я Неро. Ну что, чем сегодня займёмся?";
      if (speechProvider !== "qwen" && !window.confirm(
        speechProvider === "resellapi"
          ? "Отправить тестовую фразу в ResellAPI для озвучки через ElevenLabs? Это создаст платное задание."
          : "Отправить тестовую фразу в ElevenLabs? Облачный синтез может расходовать баланс."
      )) { setNotice("Облачная озвучка отменена."); return; }
      const phrases = speechProvider === "qwen"
        ? await invoke<string[]>("tts_split", { text: phrase })
        : speechProvider === "resellapi" ? [phrase] : splitCloudSpeech(phrase);
      if (!isDesktopVoiceAllowed() || speech.active) return;
      await desktopAudio.enqueue(async () => {
        if (isDesktopVoiceAllowed()) await speech.speak(phrases, voice, undefined, speechProvider);
      });
      setNotice(speechProvider === "qwen" ? "Пример озвучен локально." :
        speechProvider === "resellapi" ? "Пример озвучен через ResellAPI." : "Пример озвучен через ElevenLabs.");
    } catch (error) { setNotice(voiceErrorText(String(error))); }
    finally { setVoiceBusy(false); onVoicePreviewSettled(); }
  }

  async function testConnection() {
    if (busy || !desktop || !stored) return;
    const modelId = modelInput.current?.value.trim() ?? "";
    if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(modelId)) {
      setNotice("Укажите точный ID модели латиницей, без пробелов."); return;
    }
    if (!window.confirm(`Отправить Starimg короткий текст «Reply OK.» с моделью ${modelId}? Запрос может расходовать баланс. История переписки не отправляется.`)) return;
    setBusy(true);
    setNotice("Проверяем соединение…");
    const labels: Record<string, string> = {
      connected: "Подключение успешно: модель приняла тестовый запрос.",
      invalid_model: "Некорректный ID модели.",
      key_unavailable: "Ключ недоступен. Сохраните его в настройках Windows-приложения.",
      invalid_key: "Провайдер отклонил ключ.",
      access_denied: "Доступ запрещён провайдером. Проверьте тариф и ключ.",
      model_unavailable: "Модель или маршрут недоступны. Проверьте ID.",
      rate_limited: "Лимит запросов или баланса. Повторите позже вручную.",
      provider_error: "Провайдер не принял запрос или вернул неожиданный ответ.",
      network_or_protocol_error: "Ошибка сети, тайм-аут или некорректный ответ.",
    };
    try {
      const result = await invoke<string>("starimg_test", { modelId });
      setNotice(labels[result] ?? "Неожиданный результат проверки.");
    } catch { setNotice("Backend недоступен или проверка завершилась ошибкой."); }
    finally { setBusy(false); }
  }

  return (
    <section className="provider-settings" aria-labelledby="provider-title">
      <h1 id="provider-title">Настройки</h1>
      <UpdateSettings prepare={prepareUpdate} />
      <ProviderManager />
      <UsageBilling />
      <details className="legacy-settings"><summary>Личность, микрофон и совместимость прежних настроек</summary>
      <p>Существующие значения и ключи сохранены. Явные назначения в AI-провайдерах имеют приоритет; изменение прежнего поля не переключает их автоматически.</p>
      <SystemPermissions />
      <h2>Starimg · API-ключ</h2>
      <p>Хранение в Windows Credential Manager для текущего пользователя.
        Сохранённый ключ нельзя показать обратно в NERO.</p>
      {!desktop && <p role="status">Сохранение доступно только в Windows-приложении NERO.</p>}
      <p>Статус: {!desktop ? "недоступно в браузере" : stored === null ? "неизвестен" : stored ? "ключ сохранён" : "ключ не сохранён"}.</p>
      <form onSubmit={save} autoComplete="off">
        <label htmlFor="starimg-key">{stored ? "Новый ключ (заменит сохранённый)" : "API-ключ"}</label>
        <input ref={input} id="starimg-key" type="password" autoComplete="new-password"
          spellCheck={false} autoCapitalize="none" maxLength={2048}
          disabled={busy || !desktop} placeholder="Вставьте новый API-ключ" />
        <div className="settings-actions">
          <button type="submit" disabled={busy || !desktop}>Сохранить ключ</button>
          <button type="button" onClick={() => void remove()} disabled={busy || !desktop || stored !== true}>Удалить ключ</button>
        </div>
      </form>
      <p role="status" aria-live="polite">{notice}</p>
      <h2>Личность NERO</h2>
      <p>Стиль влияет на формулировки и тон ответа, но не выдаёт NERO системных
        разрешений и не отменяет ограничения выбранной модели.</p>
      <form onSubmit={savePersonality}>
        <label htmlFor="nero-personality">Профиль поведения</label>
        <select id="nero-personality" value={personality}
          onChange={(event) => setPersonality(event.target.value as PersonalityStyle)}>
          <option value="adaptive">Адаптивный · подстраиваться под собеседника</option>
          <option value="direct">Прямой · коротко и по делу</option>
          <option value="calm">Спокойный · внимательно и мягко</option>
          <option value="toxic">Токсичный · сарказм и дружеские подколы</option>
          <option value="max_toxic">Без цензуры · мат и жёсткий роаст</option>
        </select>
        <p className="settings-note">{PERSONALITY_STYLES[personality]}</p>
        <div className="settings-actions"><button type="submit">Сохранить профиль</button></div>
      </form>
      <h2>Голос NERO</h2>
      <p>Qwen3-TTS работает локально. ElevenLabs — необязательный облачный вариант:
        текст ответа отправляется туда только после подтверждения. Аудио в NERO
        не сохраняется на диск.</p>
      <form onSubmit={saveVoice}>
        <label htmlFor="speech-provider">Провайдер озвучки</label>
        <select id="speech-provider" value={speechProvider}
          onChange={event => setSpeechProvider(event.target.value as SpeechProvider)}>
          <option value="qwen">Qwen3-TTS · локально</option>
          <option value="elevenlabs">ElevenLabs · облако</option>
          <option value="resellapi">ResellAPI → ElevenLabs · задания</option>
        </select>
        {speechProvider === "qwen" ? <>
          <label htmlFor="nero-voice">Тембр и манера речи</label>
          <select id="nero-voice" value={voice} onChange={(event) => setVoice(event.target.value)}>
            {Object.entries(VOICE_PRESETS).map(([key, label]) => (
              <option key={key} value={key}>{label}</option>
            ))}
          </select>
          <p>Локальная модель: <strong>{tts?.phase ?? "не запущена"}</strong>.</p>
        </> : speechProvider === "elevenlabs" ? <>
          <label htmlFor="eleven-voice-id">ElevenLabs Voice ID</label>
          <input id="eleven-voice-id" value={elevenSettings.voiceId}
            onChange={event => setElevenSettings(current => ({ ...current, voiceId: event.target.value }))}
            maxLength={80} spellCheck={false} />
          <label htmlFor="eleven-model-id">ElevenLabs Model ID</label>
          <input id="eleven-model-id" value={elevenSettings.modelId}
            onChange={event => setElevenSettings(current => ({ ...current, modelId: event.target.value }))}
            maxLength={80} spellCheck={false} />
          <p className="settings-note">Предложенные ID заполнены по умолчанию.
            Доступность конкретного голоса зависит от твоего ключа и тарифа.
            Сохрани настройки перед прослушиванием.</p>
        </> : <>
          <label htmlFor="resell-voice-id">ResellAPI Voice ID</label>
          <input id="resell-voice-id" value={resellSettings.voiceId}
            onChange={event => setResellSettings(current => ({ ...current, voiceId: event.target.value }))}
            maxLength={80} spellCheck={false} placeholder="ID из GET /v1/voices?provider=elevenlabs" />
          <label htmlFor="resell-model-id">ResellAPI Model ID</label>
          <input id="resell-model-id" value={resellSettings.modelId}
            onChange={event => setResellSettings(current => ({ ...current, modelId: event.target.value }))}
            maxLength={80} spellCheck={false} placeholder="ID из GET /v1/voices/models?provider=elevenlabs" />
          <p className="settings-note">ResellAPI создаёт задание, проверяет его статус и скачивает MP3.
            Нужны реальные Voice ID и Model ID из каталога ResellAPI.</p>
        </>}
        <div className="settings-actions">
          <button type="submit">Сохранить голос</button>
          <button type="button" disabled={!desktop || !desktopVoiceAvailable || voiceBusy} onClick={() => void previewVoice()}>Прослушать пример</button>
          {speechProvider === "qwen" && (tts?.phase === "ready"
            ? <button type="button" disabled={voiceBusy} onClick={() => void unloadVoice()}>Выгрузить из VRAM</button>
            : <button type="button" disabled={!desktop || voiceBusy} onClick={() => void loadVoice()}>Загрузить модель</button>)}
        </div>
      </form>
      {speechProvider === "elevenlabs" && <form onSubmit={saveElevenKey} autoComplete="off">
        <p>API-ключ ElevenLabs: {elevenKeyStored === null ? "неизвестно" : elevenKeyStored ? "сохранён" : "не сохранён"}.</p>
        <label htmlFor="eleven-key">Новый API-ключ</label>
        <input ref={elevenKeyInput} id="eleven-key" type="password"
          autoComplete="new-password" maxLength={2048} disabled={!desktop}
          placeholder="Вставьте ключ ElevenLabs" />
        <div className="settings-actions">
          <button type="submit" disabled={!desktop}>Сохранить ключ</button>
          <button type="button" disabled={!desktop || !elevenKeyStored}
            onClick={() => void removeElevenKey()}>Удалить ключ</button>
        </div>
      </form>}
      {speechProvider === "resellapi" && <form onSubmit={saveResellKey} autoComplete="off">
        <p>API-ключ ResellAPI: {resellKeyStored === null ? "неизвестно" : resellKeyStored ? "сохранён" : "не сохранён"}.</p>
        <label htmlFor="resell-key">Новый API-ключ</label>
        <input ref={resellKeyInput} id="resell-key" type="password"
          autoComplete="new-password" maxLength={2048} disabled={!desktop}
          placeholder="resell_api_…" />
        <p className="settings-note">Используй API-ключ из «Профиль и API». Код покупки resell_ не подходит.</p>
        <div className="settings-actions">
          <button type="submit" disabled={!desktop}>Сохранить ключ</button>
          <button type="button" disabled={!desktop || !resellKeyStored}
            onClick={() => void removeResellKey()}>Удалить ключ</button>
        </div>
      </form>}
      <label className="settings-toggle">
        <input type="checkbox" checked={voiceEnabled}
          onChange={(event) => {
            setVoiceEnabled(event.target.checked);
            try { localStorage.setItem(VOICE_STORAGE_KEY, event.target.checked ? "1" : "0"); }
            catch { /* setting is optional */ }
            if (!event.target.checked) speech.stop();
          }} />
        Озвучивать ответы NERO на главной странице
      </label>
      <label className="settings-toggle">
        <input type="checkbox" checked={activation.enabled}
          onChange={event => changeActivation({ ...activation, enabled: event.target.checked })} />
        Звук принятия голосового запроса в Desktop и Discord
      </label>
      <label htmlFor="activation-volume">Громкость сигнала · {activation.volume}%</label>
      <input id="activation-volume" type="range" min={0} max={100} value={activation.volume}
        disabled={!activation.enabled}
        onChange={event => changeActivation({ ...activation, volume: event.target.valueAsNumber })} />
      <label className="settings-toggle">
        <input type="checkbox" checked={dialogue.enabled}
          onChange={event => changeDialogue({ ...dialogue, enabled: event.target.checked })} />
        Продолжать голосовой диалог без повторного имени
      </label>
      <label htmlFor="dialogue-timeout">Окно после ответа · {dialogue.timeout} с</label>
      <input id="dialogue-timeout" type="range" min={5} max={60} value={dialogue.timeout} disabled={!dialogue.enabled}
        onChange={event => changeDialogue({ ...dialogue, timeout: event.target.valueAsNumber })} />
      <label className="settings-toggle">
        <input type="checkbox" checked={dialogue.speakerOnly} disabled={!dialogue.enabled}
          onChange={event => changeDialogue({ ...dialogue, speakerOnly: event.target.checked })} />
        В Discord только текущий собеседник продолжает без имени
      </label>
      <label className="settings-toggle">
        <input type="checkbox" checked={dialogue.repeatCue} disabled={!dialogue.enabled}
          onChange={event => changeDialogue({ ...dialogue, repeatCue: event.target.checked })} />
        Повторять сигнал при продолжении разговора
      </label>
      {tts?.phase === "ready" && tts.avg_rtf ? (
        <p className="settings-note">Синтез идёт в {tts.avg_rtf}× медленнее речи, поэтому
          ответ разбивается на фразы: первая зазвучит быстрее всего ответа.</p>
      ) : null}
      <h2>Модель</h2>
      <form onSubmit={saveProvider}>
        <label htmlFor="ai-provider">Провайдер</label>
        <select id="ai-provider" value={provider} onChange={event => setProvider(event.target.value as "starimg" | "ollama")}>
          <option value="starimg">Starimg · облачная модель</option>
          <option value="ollama">Ollama · локальная модель</option>
        </select>
        {provider === "ollama" ? <>
          <label htmlFor="ollama-model">Локальная модель Ollama</label>
          <select id="ollama-model" value={ollamaModel} onChange={event => setOllamaModel(event.target.value)}>
            <option value="">Выберите установленную модель</option>
            {ollamaModels.map(name => <option key={name} value={name}>{name}</option>)}
          </select>
          {!ollamaModels.length && <p className="settings-note">Ollama не запущена или локальных моделей нет.</p>}
        </> : null}
        <div className="settings-actions"><button type="submit">Сохранить режим</button></div>
      </form>
      <p>Укажи точный ID модели из кабинета Starimg, например в формате
        <code>gpt-6.1-terra</code>. Пример с сайта не считается реальным ID.</p>
      <form onSubmit={saveModel} autoComplete="off">
        <label htmlFor="starimg-base-url">Base URL</label>
        <input id="starimg-base-url" value={STARIMG_BASE_URL} readOnly aria-readonly="true" />
        <label htmlFor="starimg-model">ID модели</label>
        <input ref={modelInput} id="starimg-model" type="text" defaultValue={model}
          autoComplete="off" spellCheck={false} autoCapitalize="none" maxLength={200}
          placeholder="Например: gpt-6.1-terra" />
        <div className="settings-actions">
          <button type="submit">Сохранить модель</button>
          <button type="button" disabled={busy || !desktop || stored !== true}
            onClick={() => void testConnection()}>Проверить подключение</button>
        </div>
      </form>
      <p>Сохранение не отправляет запросы в облако. Проверка подключения отправляет
        только тестовый текст после подтверждения. На главной странице сообщения
        отправляются в выбранную сохранённую модель после согласия на облачный диалог.
        Раскрытый ранее ключ сначала отзовите в кабинете Starimg.</p>
      </details>
    </section>
  );
}
