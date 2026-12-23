import { useEffect, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import "./DiscordBot.css";
import { ensureProviderMigration, routeProfile } from "./providerRegistry";
import DiscordOwnerLink from "./DiscordOwnerLink";
import { activationVolume } from "./activationSound";
import { readDialogueSettings } from "./voiceDialogue";
import { readPersonalityStyle } from "./personality";
import { readElevenLabsSettings, readResellApiSettings, readSpeechProvider } from "./voice";

export default function DiscordBot({ changeVoiceMode }: {
  changeVoiceMode: (run: boolean, change: () => Promise<void>) => Promise<void>;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [stored, setStored] = useState(false);
  const [status, setStatus] = useState("stopped");
  const [notice, setNotice] = useState("");
  const [sttMode, setSttMode] = useState(() => localStorage.getItem("nero.discord.sttMode") === "sequential" ? "sequential" : "parallel");
  const desktop = isTauri();
  async function refresh() {
    if (!desktop) return;
    try { setStored(await invoke<boolean>("discord_token_exists")); setStatus(await invoke<string>("discord_bot_status")); }
    catch { setNotice("Discord-бот недоступен в браузере."); }
  }
  useEffect(() => { void refresh(); }, [desktop]);
  async function save(event: React.FormEvent) {
    event.preventDefault(); const token = input.current?.value.trim() ?? "";
    if (!token) return;
    try { await invoke("discord_token_save", { token }); if (input.current) input.current.value = ""; setStored(true); setNotice("Токен сохранён в Windows Credential Manager."); }
    catch { setNotice("Не удалось сохранить токен."); }
  }
  async function start() {
    let registry;
    try { registry = await ensureProviderMigration(); }
    catch { setNotice("Не удалось проверить назначения AI-провайдеров. Бот не запущен."); return; }
    const dialogue = routeProfile(registry, "dialogue");
    const modelId = dialogue.route ? dialogue.route.enabled ? "configured-route" : "" : localStorage.getItem("nero.starimg.model") ?? "";
    if (!modelId) { setNotice("Назначьте основной диалог в AI-провайдерах."); return; }
    const speechProvider = readSpeechProvider();
    const voice = speechProvider === "elevenlabs" ? readElevenLabsSettings()
      : speechProvider === "resellapi" ? readResellApiSettings() : { voiceId: "", modelId: "" };
    const speech = routeProfile(registry, "speech");
    let relayProvider = speechProvider === "elevenlabs" ? "elevenlabs" : speechProvider === "resellapi" ? "resellapi" : "disabled";
    if (speech.route?.enabled && speech.profile && speech.profile.legacy !== "qwen") {
      relayProvider = "registered";
      voice.voiceId = speech.profile.id;
      voice.modelId = `${speech.profile.revision}_${speech.route.route_version}`;
    }
    try {
      await changeVoiceMode(true, async () => {
        setStatus(await invoke<string>("discord_bot_start", { modelId, personalityStyle: readPersonalityStyle(),
          voiceId: voice.voiceId, voiceModelId: voice.modelId, activationVolume: activationVolume(), dialogueSettings: readDialogueSettings(), sttMode,
          speechProvider: relayProvider }));
      });
      setNotice(`Discord-бот запущен. Озвучка: ${relayProvider === "registered" ? speech.profile?.name : relayProvider === "disabled" ? "не назначена для Discord (локальный Qwen — Desktop)" : relayProvider}. Голосовой режим: /nero join и /nero leave от администратора.`);
    }
    catch (error) { const code = String(error); setNotice(code.includes("desktop_voice_busy") ? "Дождитесь окончания голосового ответа и очереди Desktop." : code.includes("voice_mode_busy") ? "Переключение режима уже выполняется." : code.includes("discord_token_invalid") ? "Discord отклонил токен. Создай новый Bot Token в Developer Portal." : code.includes("message_content_intent_required") ? "Включи Message Content Intent в Discord Developer Portal." : code.includes("discord_start_timeout") ? "Discord не подтвердил подключение за 20 секунд. Проверь интернет и токен." : "Не удалось запустить бота. Проверьте токен и статус backend."); }
  }
  async function stop() { try { await changeVoiceMode(false, () => invoke("discord_bot_stop")); setStatus("stopped"); setNotice("Discord-бот остановлен. Голос возвращён в Desktop."); } catch { setNotice("Не удалось остановить бота."); } }
  async function remove() { await invoke("discord_token_delete"); setStored(false); setStatus("stopped"); setNotice("Токен удалён."); }
  return <>
    <label htmlFor="discord-stt-mode">Производительность распознавания Discord</label>
    <select id="discord-stt-mode" value={sttMode} disabled={status === "running"} onChange={event => {
      setSttMode(event.target.value);
      localStorage.setItem("nero.discord.sttMode", event.target.value);
    }}>
      <option value="sequential">Последовательный режим</option>
      <option value="parallel">Параллельный режим (2 worker)</option>
    </select>
    <section className="discord-bot" aria-labelledby="discord-title"><h1 id="discord-title">Discord-бот</h1><p>Тонкая интеграция. Бот не хранит личность, память или AI-ключ и не отвечает без NERO Desktop.</p><p>Статус: <strong>{status === "running" ? "запущен" : "остановлен"}</strong>. Токен: {stored ? "сохранён" : "не задан"}.</p><form onSubmit={save}><label htmlFor="discord-token">Bot Token</label><input ref={input} id="discord-token" type="password" autoComplete="new-password" placeholder="Вставьте Discord Bot Token" disabled={!desktop} /><div className="discord-actions"><button type="submit" disabled={!desktop}>Сохранить токен</button><button type="button" onClick={() => void start()} disabled={!desktop || !stored || status === "running"}>Запустить</button><button type="button" onClick={() => void stop()} disabled={!desktop || status !== "running"}>Остановить</button><button type="button" onClick={() => void remove()} disabled={!desktop || !stored || status === "running"}>Удалить токен</button></div></form><p role="status" aria-live="polite">{notice}</p><p>Discord использует провайдера и Voice ID/Model ID из настроек голоса на момент запуска бота. Для смены провайдера перезапустите бота.</p><p>Голосовой канал: администратор использует <code>/nero join</code> и <code>/nero leave</code>. Для диагностики — <code>/nero status</code>. Бесплатная проверка Discord-звука — <code>/nero testtone</code>; <code>/nero testvoice</code> расходует кредиты выбранного TTS-провайдера. Участников нужно предупредить о прослушивании.</p><p>В release-режиме упаковка Discord-зависимостей ещё не готова. Пока это режим разработки через <code>backend/.venv</code>.</p></section>
    {desktop && <DiscordOwnerLink />}
  </>;
}
