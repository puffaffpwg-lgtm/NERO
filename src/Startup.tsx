import { Component, lazy, Suspense, useEffect, useState, type ReactNode } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import WindowTitlebar from "./WindowTitlebar";
import "./Startup.css";

const App = lazy(() => import("./App"));

export class StartupErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed ? <><WindowTitlebar /><Loading title="Интерфейс не загрузился" busy={false}><button onClick={() => location.reload()}>Повторить загрузку</button></Loading></> : this.props.children;
  }
}

export default function Startup() {
  const [ready, setReady] = useState(!isTauri());
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    performance.mark("nero-react-ready");
    if (!isTauri()) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const started = performance.now();
    async function check() {
      try {
        await invoke("backend_status");
        if (!stopped) { performance.mark("nero-backend-ready"); setReady(true); }
        return;
      } catch (failure) {
        if (stopped) return;
        const code = String(failure);
        if (["backend_not_packaged", "runtime_missing", "runtime_unavailable", "backend_start_failed", "backend_start_timeout"].includes(code) || performance.now() - started > 20000) {
          setError(code === "backend_not_packaged" ? "Локальный backend ещё не включён в эту сборку." : "Локальный backend не готов. Проверьте окружение и повторите запуск.");
          return;
        }
      }
      if (!stopped) timer = setTimeout(() => void check(), 250);
    }
    setError("");
    void check();
    return () => { stopped = true; clearTimeout(timer); };
  }, [attempt]);
  async function retry() {
    try { await invoke("backend_retry"); setAttempt(value => value + 1); }
    catch { setError("Повторный запуск недоступен. Перезапустите NERO."); }
  }
  if (ready) return <Suspense fallback={<><WindowTitlebar /><Loading title="Подготовка интерфейса" /></>}><App /></Suspense>;
  return <><WindowTitlebar /><Loading busy={!error} title={error ? "Запуск не завершён" : "Подключение локального backend"}>
    {error ? <><p role="alert">{error}</p><button onClick={() => void retry()}>Повторить запуск</button></> : <p>Интерфейс готов. Ожидаю локальный процесс.<br />AI-модели и облачные запросы не запускаются.</p>}
  </Loading></>;
}

function Loading({ title, children, busy = true }: { title: string; children?: ReactNode; busy?: boolean }) {
  return <main className="startup-screen" aria-busy={busy}><div className="startup-mark" aria-hidden="true">N</div><h1>NERO</h1><h2 role="status">{title}</h2>{children}{busy && <div className="startup-progress" />}</main>;
}
