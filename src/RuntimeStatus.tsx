import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import InterfaceIcon from "./InterfaceIcon";
import { speechRouteLabel, readManagedSpeech, readSpeechProvider } from "./voice";

export default function RuntimeStatus({ discord, micMode, backend, section }: {
  discord: boolean | null; micMode: string; backend: string; section: string;
}) {
  const [automatic, setAutomatic] = useState<boolean | null>(null);
  const [route, setRoute] = useState<{llm: string; tts: string; llmLocal: boolean | null; ttsLocal: boolean | null}>({ llm: "Не настроено", tts: "Неизвестно", llmLocal: null, ttsLocal: null });
  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const provider = discord || localStorage.getItem("nero.provider") !== "ollama" ? "starimg" : "ollama";
        const configured = !!localStorage.getItem(`nero.${provider}.model`);
        const managedRaw = localStorage.getItem("nero.ai.dialogue.route.v1");
        const managed = managedRaw ? JSON.parse(managedRaw) : null;
        const speechProvider = readSpeechProvider();
        const ttsLocal = speechProvider === "none" ? null : speechProvider === "configured" ? !!readManagedSpeech()?.local : speechProvider === "qwen";
        if (active) setRoute({ llm: managed ? managed.enabled ? `${managed.name} · ${managed.local ? "локально" : "облако"}` : "Не настроено" : configured ? provider === "ollama" ? "Ollama · локально" : "Starimg · облако" : "Не настроено",
          tts: speechRouteLabel(), llmLocal: managed ? managed.enabled ? !!managed.local : null : configured ? provider === "ollama" : null, ttsLocal });
      } catch { if (active) setRoute({ llm: "Неизвестно", tts: "Неизвестно", llmLocal: null, ttsLocal: null }); }
      if (!isTauri()) return;
      try {
        const result = await invoke<{ enabled: boolean }>("memory_automatic", { enabled: null });
        if (active) setAutomatic(result.enabled);
      } catch { if (active) setAutomatic(null); }
    }
    void refresh();
    const timer = setInterval(() => void refresh(), 15000);
    return () => { active = false; clearInterval(timer); };
  }, [discord, section]);

  const routeLabel = route.llmLocal === null ? "Маршрут не настроен" : route.llmLocal === false || route.ttsLocal === false ? "Есть облачные этапы" : route.ttsLocal === null ? "Голос не назначен" : "Локальный маршрут";
  return <aside className="runtime-panel" aria-label="Состояние сервисов">
    <div className="status-cards">
      <section className="status-card"><div className="card-icon"><InterfaceIcon name="discord" /></div><div className="card-content"><h3>Discord</h3>
        <p className="card-value"><i className={`service-dot ${discord ? "online" : ""}`} />{discord === null ? "Нет данных" : discord ? "Процесс запущен" : "Остановлен"}</p></div></section>
      <section className="status-card"><div className="card-icon"><InterfaceIcon name="mic" /></div><div className="card-content"><h3>Микрофон</h3>
        <p className="card-value"><i className={`service-dot ${!discord && micMode !== "idle" ? "online" : ""}`} />{discord ? "Отключён · Discord" : micMode === "idle" ? "Не слушает" : micMode === "wake" ? "Ожидает имя" : "Слушает"}</p></div></section>
      <section className="status-card"><div className="card-icon"><InterfaceIcon name="memory" /></div><div className="card-content"><h3>Память</h3>
        <p className="card-value"><i className={`service-dot ${automatic === true ? "online" : ""}`} />{automatic === null ? "Нет данных" : automatic ? "Автопамять вкл." : "Автопамять выкл."}</p><span className="scope-note">Desktop</span></div></section>
    </div>
    <details className="route-disclosure"><summary><InterfaceIcon name="route" /><span>{routeLabel}</span></summary><div className="route-details">
      <h3>Выбранный маршрут</h3><dl className="route-list"><div><dt>Речь</dt><dd>Whisper · локально</dd></div><div><dt>Ответ</dt><dd>{route.llm}</dd></div><div><dt>Голос</dt><dd>{route.tts}</dd></div></dl>
      <p className="panel-note">Настройки, не телеметрия запроса. Discord применяет голос при запуске. Состояние канала — в /nero status.</p>
    </div></details>
    <p className="backend-caption">{backend === "BACKEND READY" ? "Backend готов" : isTauri() ? "Backend: нет связи / запуск" : "Предпросмотр · Desktop API недоступен"}</p>
  </aside>;
}
