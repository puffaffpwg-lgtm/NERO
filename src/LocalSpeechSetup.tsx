import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";

type State = { ready: boolean; phase: string; downloaded_bytes: number; total_bytes: number; license: string };
export default function LocalSpeechSetup() {
  const [state, setState] = useState<State | null>(null);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!isTauri()) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try { const result = await invoke<State>("stt_model_status"); if (active) setState(result); }
      catch { if (active) setNotice("Статус локальной модели недоступен."); }
      if (active) timer = setTimeout(() => void refresh(), 2000);
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, []);
  async function download() {
    if (!window.confirm("Получить Whisper Small с Hugging Face? Загрузка около 486 МБ, лицензия MIT. Аудио/ключи не отправляются. Существующие файлы только проверяются и не перезаписываются. Продолжить?")) return;
    try { const result = await invoke<{status: string}>("stt_model_download", { confirmed: true }); setNotice(result.status === "started" || result.status === "already_running" ? "Загрузка/проверка запущена." : "Запуск недоступен."); }
    catch { setNotice("Не удалось запустить загрузку. Рабочие файлы не удалены."); }
  }
  return <section className="ai-routing"><h3>Локальное распознавание · Whisper Small</h3>
    <p>CPU INT8. Аудио распознаётся на ПК. Модель не включена в основной установщик и не загружается автоматически.</p>
    <p role="status">{state ? state.ready ? "Файлы модели найдены." : "Модель ещё не установлена." : "Проверяю локальную установку…"}</p>
    {state?.phase === "downloading" && <progress aria-label="Загрузка Whisper" value={state.downloaded_bytes} max={state.total_bytes} />}
    {state?.phase.startsWith("failed") || state?.phase === "download_failed" ? <p role="alert">Загрузка/проверка не завершена. Существующие файлы сохранены; проверьте сеть и свободное место. При несовпадении своей модели сохраните её отдельно перед повтором.</p> : null}
    <button type="button" disabled={!isTauri() || state?.phase === "downloading"} onClick={() => void download()}>{state?.ready ? "Проверить файлы модели" : "Загрузить модель"}</button>
    <p role="status">{notice}</p>
  </section>;
}
