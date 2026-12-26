
import { useEffect, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import "./App.css";
import Settings from "./Settings";
import NeroCore from "./NeroCore";
import NeroMark from "./NeroMark";
import PresenceWave from "./PresenceWave";
import AnimatedReply from "./AnimatedReply";
import { micVisuals } from "./visualSignals";
import { ensureProviderMigration, routeProfile, routingReason } from "./providerRegistry";
import WindowTitlebar from "./WindowTitlebar";
import InterfaceIcon from "./InterfaceIcon";
import RuntimeStatus from "./RuntimeStatus";
import SystemPermissions from "./SystemPermissions";
import { presenceState } from "./uiState";
import DiscordBot from "./DiscordBot";
import MemoryView from "./MemoryView";
import { personalityPrompt, readPersonalityStyle } from "./personality";
import { Microphone, type MicMode } from "./microphone";
import { activationVolume, desktopAudio, playActivationSound } from "./activationSound";
import { isStopCommand } from "./wakeWord";
import { desktopDialogue, isFarewell, isFollowup, readDialogueSettings } from "./voiceDialogue";
import { buildChatPayload } from "./chatPayload";
import {
  speech,
  VOICE_STORAGE_KEY,
  readVoiceEnabled,
  readVoicePreset,
  readSpeechProvider,
  speechRouteLabel,
  readElevenLabsSettings,
  readResellApiSettings,
  splitCloudSpeech,
  voiceErrorText,
  waitTtsReady,
  type TtsStatus,
} from "./voice";

type Message = {
  role: "nero" | "user";
  text: string;
};
function HistoryView({ messages, onClear }: { messages: Message[]; onClear: () => Promise<void> }) {
  const clear = async () => {
    if (!messages.length || !window.confirm("Удалить всю локальную историю NERO? Это действие нельзя отменить.")) return;
    await onClear();
  };
  return (
    <section className="history-view" aria-labelledby="history-title">
      <div className="history-heading">
        <div>
          <h1 id="history-title">История</h1>
          <p>Локальные сообщения из SQLite. Они не отправляются в облако при просмотре.</p>
        </div>
        <button type="button" className="history-clear" disabled={!messages.length} onClick={() => void clear()}>
          Очистить историю
        </button>
      </div>
      {messages.length ? (
        <div className="history-list">
          {messages.map((item, index) => (
            <article className={`history-entry ${item.role}`} key={`${item.role}-${index}`}>
              <span>{item.role === "nero" ? "NERO" : "ВЫ"}</span>
              <p>{item.text}</p>
            </article>
          ))}
        </div>
      ) : <p className="history-empty">История пока пуста.</p>}
    </section>
  );
}

function App() {
  useEffect(() => { performance.mark("nero-main-mounted"); }, []);
  const [message, setMessage] = useState("");
  const [hideConversation, setHideConversation] = useState(false);
  const [activation, setActivation] = useState(0);
  const [replyStartedAt, setReplyStartedAt] = useState(0);
  const [messages, setMessages] = useState<Message[]>([]);
  const messagesRef = useRef<Message[]>([]);
  const [activeSection, setActiveSection] = useState("Главная");
  const [voiceActive, setVoiceActive] = useState(false);
  const [ttsStatus, setTtsStatus] = useState<TtsStatus | null>(null);
  const [voiceError, setVoiceError] = useState("");
  const [micMode, setMicMode] = useState<MicMode>("idle");
  const [micStatus, setMicStatus] = useState("");
  const [discordMode, setDiscordMode] = useState(false);
  const [voiceModeReady, setVoiceModeReady] = useState(!isTauri());
  const mic = useRef<Microphone | null>(null);
  const drainVoiceRef = useRef<() => Promise<void>>(async () => {});
  const wakeRequested = useRef(false);
  const pendingVoiceCommands = useRef<{ text: string; fromWake: boolean; ticket?: number }[]>([]);
  const speechPending = useRef(false);
  const speechGeneration = useRef(0);
  const suppressSpeech = useRef(false);
  const [speaking, setSpeaking] = useState(false);
  const [playbackPhase, setPlaybackPhase] = useState<"idle" | "preparing" | "playing">("idle");
  const [sending, setSending] = useState(false);
  const [chatError, setChatError] = useState("");
  const [routeNotice, setRouteNotice] = useState("");
  const [memoryReply, setMemoryReply] = useState("");
  const inFlight = useRef(false);
  const consentModel = useRef("");
  const elevenConsent = useRef("");
  const discordModeRef = useRef(false);
  const voiceModeReadyRef = useRef(!isTauri());
  const modeTransition = useRef(false);
  const modeRevision = useRef(0);
  const wakeStarting = useRef(false);
  const [backendStatus, setBackendStatus] = useState("BACKEND НЕ ПОДКЛЮЧЁН");
  useEffect(() => {
    if (activeSection === "Главная") setVoiceActive(readVoiceEnabled());
  }, [activeSection]);

  useEffect(() => {
    function acceptVoice(text: string, fromWake: boolean, continuing = false) {
      if (!desktopVoiceAllowed()) return;
      if (fromWake && isFarewell(text)) {
        desktopDialogue.close();
        setMicStatus("Голосовой диалог завершён.");
        return;
      }
      if (fromWake && isStopCommand(text)) {
        setMicStatus("Озвучка продолжается. Для остановки нажмите ■.");
        return;
      }
      if (!fromWake) { mic.current?.stop(); setMicMode("idle"); }
      if (pendingVoiceCommands.current.length >= 4) {
        setMicStatus("Очередь голосовых команд заполнена");
        return;
      }
      const busy = inFlight.current || speechPending.current || speech.active;
      pendingVoiceCommands.current.push({ text, fromWake, ticket: fromWake ? desktopDialogue.begin() : undefined });
      if (fromWake && (!continuing || readDialogueSettings().repeatCue) && activationVolume()) {
        void desktopAudio.enqueue(async () => {
          if (desktopVoiceAllowed()) await playActivationSound(activationVolume(), muted => {
            mic.current?.setActivationSoundPlaying(muted);
          });
        }).catch(() => { /* An audio failure must not stop the request. */ });
      }
      setMicStatus(busy ? "Команду услышала — сначала закончу ответ"
        : fromWake ? "Неро услышала команду" : "Речь распознана");
      queueMicrotask(() => void drainVoiceRef.current());
    }
    mic.current = new Microphone(acceptVoice, setMicStatus, setMicMode, (text, captured) => {
      if (desktopDialogue.available(captured, readDialogueSettings()) && (isFarewell(text) || isFollowup(text))) {
        acceptVoice(text, true, true);
      }
    }, event => {
      if (event.kind === "level") micVisuals.set(event.level);
      else setActivation(value => value + 1);
    });
    return () => {
      desktopDialogue.close();
      wakeRequested.current = false;
      mic.current?.stop();
      mic.current = null;
    };
  }, []);

  function desktopVoiceAllowed() {
    return voiceModeReadyRef.current && !discordModeRef.current;
  }

  function applyVoiceMode(running: boolean) {
    const changed = discordModeRef.current !== running;
    if (changed) desktopDialogue.close();
    voiceModeReadyRef.current = true;
    discordModeRef.current = running;
    setVoiceModeReady(true);
    setDiscordMode(running);
    if (running) {
      mic.current?.stop();
      setMicStatus("Режим Discord: локальный микрофон отключён");
    } else if (changed) {
      setMicStatus("Режим Desktop: локальный микрофон доступен");
      void resumeWake();
    }
  }

  async function changeDiscordMode(run: boolean, change: () => Promise<void>) {
    if (modeTransition.current) throw new Error("voice_mode_busy");
    if (run && (inFlight.current || speechPending.current || desktopAudio.busy || pendingVoiceCommands.current.length)) {
      throw new Error("desktop_voice_busy");
    }
    modeTransition.current = true;
    modeRevision.current += 1;
    if (run) applyVoiceMode(true);
    try { await change(); }
    finally {
      try { applyVoiceMode((await invoke<string>("discord_bot_status")) === "running"); }
      catch { /* Keep the last known mode until the status can be read. */ }
      modeRevision.current += 1;
      modeTransition.current = false;
    }
  }

  useEffect(() => {
    if (!isTauri()) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refreshDiscordMode() {
      const revision = modeRevision.current;
      try {
        const running = (await invoke<string>("discord_bot_status")) === "running";
        if (disposed) return;
        if (!modeTransition.current && revision === modeRevision.current &&
            (!voiceModeReadyRef.current || running !== discordModeRef.current)) {
          applyVoiceMode(running);
        }
      } catch { /* Keep the last known mode until the status can be read. */ }
      if (!disposed) timer = setTimeout(refreshDiscordMode, 1000);
    }
    void refreshDiscordMode();
    return () => { disposed = true; clearTimeout(timer); };
  }, []);

  async function resumeWake() {
    if (!desktopVoiceAllowed() || !wakeRequested.current || !mic.current || wakeStarting.current) return;
    if (mic.current.mode !== "idle") return;
    wakeStarting.current = true;
    try {
      await mic.current.start("wake");
    } catch (error) {
      if (desktopVoiceAllowed()) {
        wakeRequested.current = false;
        setMicStatus(`Микрофон: ${String(error)}`);
      }
    } finally {
      wakeStarting.current = false;
      if (desktopVoiceAllowed() && wakeRequested.current && mic.current?.mode === "idle") {
        void resumeWake();
      }
    }
  }

  async function toggleMic(mode: "push" | "wake") {
    desktopDialogue.close();
    if (!desktopVoiceAllowed()) {
      setMicStatus("Локальный микрофон доступен только в режиме Desktop");
      return;
    }
    if (micMode === mode) {
      if (mode === "push") mic.current?.finishPush();
      else { wakeRequested.current = false; mic.current?.stop(); setMicMode("idle"); setMicStatus("Ожидание «Неро» выключено"); }
      return;
    }
    wakeRequested.current = mode === "wake";
    mic.current?.stop();
    setMicMode("idle");
    try {
      await mic.current?.start(mode);
      if (desktopVoiceAllowed() && mic.current?.mode === mode) setActivation(value => value + 1);
    } catch (error) {
      if (!desktopVoiceAllowed()) return;
      wakeRequested.current = false;
      setMicStatus(`Микрофон недоступен: ${String(error)}`);
    }
  }

  async function clearHistory() {
    if (isTauri()) await invoke("history_clear");
    replaceMessages([]);
  }

  function replaceMessages(next: Message[]) {
    messagesRef.current = next;
    setMessages(next);
  }

  // Озвучка включается только в desktop: в браузере нет локального TTS-процесса.
  useEffect(() => {
    if (!isTauri()) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const status = await invoke<TtsStatus>("tts_status");
        if (active) setTtsStatus(status);
      } catch {
        if (active) setTtsStatus(null);
      }
      if (active) timer = setTimeout(refresh, 8000);
    }
    setVoiceActive(readVoiceEnabled());
    // WebView мог перезагрузиться (dev hot-reload), а живой TTS-процесс помнить
    // старый номер очереди: синхронизируем счётчики до первой озвучки.
    speech.reset();
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, []);

  function toggleVoice() {
    const next = !voiceActive;
    if (next && readSpeechProvider() === "none") { setVoiceError("Выберите активный TTS в Настройки → AI-провайдеры → Голос."); return; }
    setVoiceActive(next);
    try { localStorage.setItem(VOICE_STORAGE_KEY, next ? "1" : "0"); } catch { /* setting is optional */ }
    if (!next) {
      desktopDialogue.close();
      speechGeneration.current += 1;
      speechPending.current = false;
      speech.stop(); setSpeaking(false); setPlaybackPhase("idle"); setVoiceError("");
    }
    else if (isTauri() && readSpeechProvider() === "qwen") {
      // Грузим модель по первому включению: ~10 с и ~5 ГБ VRAM держим не вечно.
      void invoke("tts_load").catch((error) => setVoiceError(voiceErrorText(String(error))));
    }
  }

  async function speakAnswer(text: string, ticket?: number) {
    if (!desktopVoiceAllowed() || !readVoiceEnabled() || !isTauri()) return;
    const provider = readSpeechProvider();
    if (provider === "none") { setVoiceError("Провайдер озвучки не назначен."); return; }
    if (provider !== "qwen" && provider !== "configured") {
      const settings = provider === "resellapi" ? readResellApiSettings() : readElevenLabsSettings();
      const consent = `${provider}:${settings.voiceId}:${settings.modelId}`;
      if (elevenConsent.current !== consent) {
        if (!window.confirm(`Отправлять текст ответов Неро в ${provider === "resellapi" ? "ResellAPI (через ElevenLabs)" : "ElevenLabs"} для озвучки (${settings.modelId}, ${settings.voiceId})? Это облачный сервис, запросы могут расходовать баланс. Согласие действует до перезапуска NERO или смены голоса.`)) return;
        elevenConsent.current = consent;
      }
    }
    const generation = ++speechGeneration.current;
    speechPending.current = true;
    setSpeaking(true);
    setPlaybackPhase("preparing");
    setVoiceError("");
    try {
      // Первый запуск грузит веса ~11-15 с. Без ожидания первая озвучка после
      // включения голоса провалилась бы в model_not_ready.
      if (provider === "qwen" && !(await waitTtsReady())) { setVoiceError(voiceErrorText("model_not_ready")); return; }
      if (generation !== speechGeneration.current) return;
      const phrases = provider === "qwen"
        ? await invoke<string[]>("tts_split", { text })
        : splitCloudSpeech(text);
      if (!phrases.length) return;
      if (generation !== speechGeneration.current) return;
      await desktopAudio.enqueue(async () => {
        if (generation === speechGeneration.current && desktopVoiceAllowed()) {
          const completed = await speech.speak(phrases, readVoicePreset(), (phase) => { setSpeaking(phase === "playing"); setPlaybackPhase(phase === "playing" ? "playing" : "idle"); }, provider);
          if (completed && ticket !== undefined && wakeRequested.current && desktopVoiceAllowed()) {
            desktopDialogue.complete(ticket, performance.now(), readDialogueSettings());
          }
        }
      });
    } catch (error) {
      setVoiceError(voiceErrorText(String(error)));
    } finally {
      if (generation === speechGeneration.current) {
        speechPending.current = false;
        setSpeaking(false); setPlaybackPhase("idle");
      }
    }
  }

  useEffect(() => {
    if (!isTauri()) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        await invoke("backend_status");
        if (!disposed) setBackendStatus("BACKEND READY");
      } catch {
        if (!disposed) setBackendStatus("BACKEND НЕДОСТУПЕН");
      }
      if (!disposed) timer = setTimeout(refresh, 3000);
    }
    setBackendStatus("BACKEND ЗАПУСКАЕТСЯ");
    void refresh();
    return () => { disposed = true; clearTimeout(timer); };
  }, []);

  useEffect(() => {
    if (!isTauri()) return;
    let active = true;
    const load = async () => {
      try {
        const loaded = await invoke<{role: "user" | "assistant"; content: string}[]>("history_get");
        if (active && loaded.length && !messagesRef.current.length && !inFlight.current) replaceMessages(loaded.map(item => ({
          role: item.role === "assistant" ? "nero" : "user", text: item.content,
        })));
      } catch { /* backend may still be booting; chat flow will report its own error */ }
    };
    void load();
    return () => { active = false; };
  }, []);

  async function sendText(text: string, fromWake = false) {
    if (inFlight.current) return;
    desktopDialogue.close();
    await sendDesktopText(text, fromWake);
    await drainVoiceCommands();
  }

  async function drainVoiceCommands() {
    while (!inFlight.current && !speech.active && desktopVoiceAllowed() && pendingVoiceCommands.current.length) {
      const next = pendingVoiceCommands.current.shift()!;
      await sendDesktopText(next.text, next.fromWake, next.ticket);
    }
  }

  async function sendDesktopText(text: string, fromWake: boolean, ticket?: number) {
    text = text.trim();
    if (!text) return;
    if (!desktopVoiceAllowed() && fromWake) return;
    if (inFlight.current) { if (wakeRequested.current) void resumeWake(); return; }
    suppressSpeech.current = false;
    if (wakeRequested.current && !fromWake) { mic.current?.stop(); setMicMode("idle"); }
    setChatError("");
    setRouteNotice("");
    setMemoryReply("");
    if (!isTauri()) { setChatError("Откройте Windows-приложение NERO, а не страницу в браузере."); void resumeWake(); return; }
    if (text.length > 8000) { setChatError("Сообщение слишком длинное: максимум 8000 символов."); void resumeWake(); return; }
    inFlight.current = true;
    try {
      const action = await invoke<{ handled: boolean; text: string | null }>("desktop_action_command", { content: text });
      if (action.handled) {
        setMemoryReply(action.text ?? "Системная команда обработана.");
        setMessage("");
        void resumeWake();
        return;
      }
      const local = await invoke<{ text: string | null }>("memory_command", { content: text });
      if (local.text !== null) {
        setMemoryReply(local.text);
        setMessage("");
        void resumeWake();
        return;
      }
    } catch {
      setChatError("Локальный обработчик недоступен. Сообщение не отправлено. Повторите после запуска NERO Desktop.");
      void resumeWake();
      return;
    } finally { inFlight.current = false; }
    let modelId = "";
    let provider = "starimg";
    try {
      provider = localStorage.getItem("nero.provider") === "ollama" ? "ollama" : "starimg";
      modelId = localStorage.getItem(provider === "ollama" ? "nero.ollama.model" : "nero.starimg.model") ?? "";
    } catch { /* report below */ }
    try {
      const selection = routeProfile(await ensureProviderMigration(), "dialogue");
      if (selection.route) {
        if (!selection.route.enabled) { setChatError("Выберите основной диалог в Настройки → AI-провайдеры → Модели."); void resumeWake(); return; }
        provider = "registered"; modelId = "configured-route";
      }
    } catch { setChatError("Не удалось проверить назначение AI-провайдера. Запрос не отправлен."); void resumeWake(); return; }
    if (!modelId) { setChatError("Выберите провайдера и сохраните модель в «Настройках»."); void resumeWake(); return; }
    if (provider === "starimg" && consentModel.current !== `starimg:${modelId}`) {
      if (!window.confirm(`Отправлять сообщения этого диалога и последние ответы в Starimg (модель ${modelId})? Запросы расходуют баланс. Согласие действует до перезапуска приложения или смены модели.`)) { void resumeWake(); return; }
      consentModel.current = `starimg:${modelId}`;
    }
    if (provider === "ollama") consentModel.current = "";
    inFlight.current = true;
    const history = [...messagesRef.current, { role: "user" as const, text }];
    const personality = personalityPrompt(readPersonalityStyle());
    const payload = buildChatPayload(history, personality);
    replaceMessages(history);
    setMessage("");
    void invoke("history_append", { messages: [{ role: "user", content: text }] }).catch(() => {});
    setSending(true);
    try {
      const result = await invoke<{status: string; text?: string; routing_reason?: string}>("starimg_chat", { provider, modelId, messages: payload });
      setRouteNotice(routingReason(result.routing_reason));
      if (result.status === "ok" && result.text) {
        setReplyStartedAt(performance.now());
        replaceMessages([...messagesRef.current, { role: "nero", text: result.text }]);
        void invoke("history_append", { messages: [{ role: "assistant", content: result.text }] }).catch(() => {});
        setSending(false);
        void resumeWake();
        if (!suppressSpeech.current) await speakAnswer(result.text, ticket);
      } else {
        const errors: Record<string, string> = {
          smart_route_unavailable: "Smart Router: простая модель недоступна или согласие изменилось. Проверьте назначение либо отключите Router в AI-провайдерах. Запрос не перенаправлен.",
          model_context_too_small: "Окно выбранной модели слишком мало для системных правил и запроса. Увеличьте бюджет в AI-провайдерах.",
          ollama_unavailable: "Ollama недоступна. Запустите Ollama и обновите список моделей.",
          ollama_timeout: "Локальная модель не ответила вовремя. Попробуйте меньшую модель.",
          local_model_required: "Нужна установленная локальная GGUF-модель, не облачная модель Ollama.",
          key_unavailable: "Ключ недоступен: сохраните его в настройках.",
          invalid_key: "Starimg отклонил ключ.", access_denied: "Starimg запретил доступ. Проверьте тариф.",
          model_unavailable: "Модель недоступна. Проверьте ID модели.", invalid_model: "Неверный ID модели.",
          rate_limited: "Лимит запросов или баланса. Повторите позже.",
          network_or_protocol_error: "Ошибка сети или тайм-аут Starimg.",
        };
        setChatError(errors[result.status] ?? (provider === "registered" ? "Выбранный AI-провайдер не вернул ответ. Проверьте назначение, согласие и протокол в настройках." : "Starimg не вернул текстовый ответ. Проверьте модель или попробуйте позже."));
      }
    } catch (error) {
      const code = String(error);
      setChatError(code.includes("invalid_request")
        ? "Контекст диалога слишком велик. Сократи сообщение или очисти историю."
        : code.includes("backend_request_failed")
          ? "Backend отклонил запрос чата. Проверь модель и попробуй ещё раз."
          : code.includes("backend_protocol_error")
            ? "Ответ backend имеет неверный формат. Перезапусти NERO."
            : code.includes("backend_timeout")
              ? "Ответ модели не пришёл вовремя. Попробуй повторить."
              : "Backend недоступен. Проверь статус вверху экрана и перезапусти NERO.");
    }
    finally {
      inFlight.current = false; setSending(false);
      void resumeWake();
    }
  }
  drainVoiceRef.current = drainVoiceCommands;

  function sendMessage(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (hideConversation) return;
    void sendText(message);
  }

  const presence = presenceState({ desktop: isTauri(), discord: discordMode, sending: sending || playbackPhase === "preparing", speaking: playbackPhase === "playing", micMode });
  const presenceDetail = !isTauri() ? "Откройте Desktop, чтобы начать общение"
    : discordMode ? "Режим Discord · состояние речи доступно через /nero status"
    : playbackPhase === "playing" ? "Озвучиваю ответ. Я рядом."
    : playbackPhase === "preparing" ? "Подготавливаю озвучку ответа"
    : sending ? "Обрабатываю ваше сообщение"
    : micMode === "wake" ? "Обратитесь ко мне по имени"
    : micMode === "push" ? "Нажмите микрофон ещё раз, когда закончите"
    : backendStatus === "BACKEND READY" ? "Готова к новому разговору" : "Ожидаю подключения к backend";

  return (
    <main className="nero-app">
      <WindowTitlebar />
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-symbol"><NeroMark /></div>
          <div>
            <div className="brand-name">NERO</div>
          </div>
        </div>

        <div className="sidebar-label">РАБОЧЕЕ ПРОСТРАНСТВО</div>

        <nav className="navigation" aria-label="Основные разделы">
          {[
            ["home", "Главная"], ["history", "История"], ["memory", "Память"],
            ["discord", "Discord"], ["actions", "Действия"], ["settings", "Настройки"],
          ].map(([icon, label]) => (
            <button
              className={`nav-item ${activeSection === label ? "active" : ""}`}
              key={label}
              aria-current={activeSection === label ? "page" : undefined}
              onClick={() => setActiveSection(label)}
              type="button"
            >
              <span className="nav-icon"><InterfaceIcon name={icon} /></span>
              {label}
            </button>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <div className="connection-indicator">
            <span className="status-dot" />
            <span>{isTauri() ? "Desktop / Windows" : "Предпросмотр UI"}</span>
          </div>
          <div className="version">NERO SYSTEM · 0.1.0</div>
        </div>
      </aside>

      <section className={`main-panel ${activeSection === "Главная" ? "home-panel" : ""}`}>
        <header className="topbar">
          <div className="breadcrumb">
            <span> NERO </span>
            <span className="breadcrumb-separator">/</span>
            <span className="breadcrumb-current">{activeSection}</span>
          </div>

          <div className="topbar-right">
            <details className="voice-tools"><summary aria-label="Голосовые инструменты" title="Голосовые инструменты"><InterfaceIcon name="settings" /></summary><div className="voice-tools-popover"><span>Озвучка ответов</span>              <button
                className={`voice-button ${voiceActive ? "selected" : ""}`}
                type="button"
                onClick={toggleVoice}
                disabled={!voiceModeReady || discordMode}
                title="Включить или выключить выбранный голос"
                aria-label="Озвучка ответов" aria-pressed={voiceActive}
              >
                ◉
              </button>


<span>Ожидание имени «Неро»</span><button className={`voice-button ${micMode === "wake" ? "selected" : ""}`} type="button" onClick={() => void toggleMic("wake")} disabled={!voiceModeReady || discordMode} aria-label={micMode === "wake" ? "Выключить ожидание Неро" : "Ожидать слово Неро"} aria-pressed={micMode === "wake"}>Н</button></div></details>
            <span className="system-status">
              <span className="status-dot" />
              {backendStatus}
            </span>
            <button type="button" className="privacy-view" aria-pressed={hideConversation}
              aria-label={hideConversation ? "Показать переписку на главной" : "Скрыть переписку на главной"}
              title="Временно скрыть переписку без удаления" onClick={() => setHideConversation(value => !value)}><InterfaceIcon name="eye" /></button>
          </div>
        </header>

        <div key={activeSection} className={`workspace ${activeSection === "Главная" ? "home-workspace" : "page-workspace"}`}>
          {activeSection === "Discord" ? <DiscordBot changeVoiceMode={changeDiscordMode} /> : activeSection === "Настройки" ? (
            <Settings prepareUpdate={() => {
              if (inFlight.current || speechPending.current || speech.active || desktopAudio.busy || pendingVoiceCommands.current.length) throw new Error("Дождитесь завершения ответа и озвучки");
              wakeRequested.current = false; mic.current?.stop(); setMicMode("idle");
            }} desktopVoiceAvailable={voiceModeReady && !discordMode} isDesktopVoiceAllowed={desktopVoiceAllowed}
              onVoicePreviewSettled={() => void drainVoiceCommands()} />
          ) : activeSection === "История" ? (
            <HistoryView messages={messages} onClear={clearHistory} />
          ) : activeSection === "Память" ? <MemoryView /> : activeSection === "Действия" ? (
            <section className="provider-settings actions-page"><p className="eyebrow">DESKTOP CAPABILITIES</p><h1>Действия</h1>
              <p>Ваш компьютер. Ваши разрешения.</p><SystemPermissions />
            </section>
          ) : <>
          <div className="home-heading"><p className="eyebrow">PERSONAL INTELLIGENCE / NERO</p><span className="session-label">{discordMode ? "DISCORD MODE" : "DESKTOP MODE"}</span></div>
          <section className={`presence-stage ${presence.kind}`} aria-label="Состояние NERO">
            <NeroCore presence={presence.kind} activation={activation} />
            <div className="presence-copy">
              <span className="presence-kicker"><span className="status-dot" />{!isTauri() ? "NERO / ПРЕДПРОСМОТР" : backendStatus === "BACKEND READY" ? "NERO / НА СВЯЗИ" : "NERO / ПОДКЛЮЧЕНИЕ"}</span>
              <div className="presence-title"><span className="state-bars" aria-hidden="true">{[12, 26, 42, 26, 12].map((height, i) => <i key={i} style={{ height }} />)}</span><h1 aria-live="polite" aria-atomic="true">{presence.label}</h1></div>
              <p className="presence-detail">{presenceDetail}</p>
              <p className="tts-detail">{!voiceActive ? "Озвучка выключена" : readSpeechProvider() === "qwen" ? `Локальный TTS: ${ttsStatus?.phase ?? "нет данных"}` : speechRouteLabel()}</p>
              <PresenceWave presence={presence.kind} />
              <div className="last-exchange" aria-live="polite">
                {hideConversation ? <p className="exchange-placeholder">Переписка скрыта на главной</p> : messages.length ? messages.slice(-1).map((item, index) => <div className={`exchange-line ${item.role}`} key={index}><span>{item.role === "nero" ? "NERO" : "Вы"}</span><p><AnimatedReply key={`${messages.length}:${replyStartedAt}`} text={item.text} startedAt={item.role === "nero" ? replyStartedAt : 0} /></p></div>) : <><span className="exchange-label">NERO</span><p className="exchange-placeholder">Начнём разговор?<br />Я здесь, когда понадоблюсь.</p></>}
              </div>
            </div>
          </section>
          <div className="conversation">
            {sending && <p role="status">Неро отвечает…</p>}
            {speaking && <p role="status">Неро говорит…</p>}
            {chatError && <p role="alert">{chatError}</p>}
            {routeNotice && !hideConversation && <p className="settings-note" role="status">{routeNotice}</p>}
            {!hideConversation && memoryReply && <p className="memory-reply" role="status">{memoryReply}</p>}
            {voiceError && <p role="alert">{voiceError}</p>}
            {micStatus && <p role="status">{micStatus}</p>}
            <form className="composer" onSubmit={sendMessage}>
              <div className="composer-field">
              <input
                value={hideConversation ? "" : message}
                readOnly={hideConversation}
                onChange={(event) => setMessage(event.target.value)}
                placeholder={hideConversation ? "Переписка скрыта · включите показ для ввода" : "Напишите Неро…"}
                aria-label="Сообщение для Неро"
              />

              {speaking && (
                <button
                  className="voice-stop-button"
                  type="button"
                  onClick={() => { speech.stop(); setSpeaking(false); setPlaybackPhase("idle"); }}
                  aria-label="Остановить озвучку"
                  title="Остановить озвучку"
                >
                  ■
                </button>
              )}

              <button className="send-button" type="submit" aria-label="Отправить сообщение" disabled={hideConversation || sending || !message.trim()}>
                <InterfaceIcon name="arrow" />
              </button>
              </div>
              <button className={`voice-button primary-mic ${micMode === "push" ? "selected" : ""}`}
                type="button" onClick={() => void toggleMic("push")}
                disabled={!voiceModeReady || discordMode}
                title="Нажми, говори и нажми снова — локальное распознавание"
                aria-label={micMode === "push" ? "Завершить запись" : "Голосовой ввод"}
                aria-pressed={micMode === "push"}><InterfaceIcon name="mic" /></button>
            </form>
            <div className="composer-hint">
              ENTER — ОТПРАВИТЬ
            <span>{voiceActive ? speechRouteLabel() : "ГОЛОС ВЫКЛЮЧЕН · ВКЛЮЧИТЕ В НАСТРОЙКАХ"}</span>
            </div>
          </div>
          </>}
        </div>

        <footer className="footer"><span>NERO PERSONAL INTELLIGENCE</span><span>{isTauri() ? "DESKTOP SESSION" : "UI PREVIEW"} · 0.1.0</span></footer>
      </section>
      <RuntimeStatus discord={isTauri() && voiceModeReady ? discordMode : null} micMode={micMode} backend={backendStatus} section={activeSection} />
    </main>
  );
}

export default App;
