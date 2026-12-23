import { useEffect, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { performWindowAction, type WindowAction } from "./windowActions";

export default function WindowTitlebar() {
  const [maximized, setMaximized] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!isTauri()) return;
    let active = true;
    let unlisten: (() => void) | undefined;
    const app = getCurrentWindow();
    const refresh = () => { void app.isMaximized().then(value => { if (active) setMaximized(value); }).catch(() => {}); };
    refresh();
    void app.onResized(refresh).then(stop => { if (active) unlisten = stop; else stop(); }).catch(() => {});
    return () => { active = false; unlisten?.(); };
  }, []);
  async function act(kind: WindowAction) {
    if (!isTauri()) return;
    try {
      const state = await performWindowAction(getCurrentWindow(), kind);
      if (state !== undefined) setMaximized(state);
      setError("");
    } catch { setError("Управление окном недоступно"); }
  }
  return <><header className="window-titlebar">
    <div className="window-drag" data-tauri-drag-region><span data-tauri-drag-region className="window-brand">NERO</span><span data-tauri-drag-region className="window-caption">Твой персональный AI-компаньон</span></div>
    {error && <span role="status" className="window-error">{error}</span>}
    <div className="window-controls" aria-label="Управление окном">
      <button disabled={!isTauri()} onClick={() => void act("minimize")} title="Свернуть" aria-label="Свернуть окно"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8h10" /></svg></button>
      <button disabled={!isTauri()} onClick={() => void act("maximize")} title={maximized ? "Восстановить" : "Развернуть"} aria-label={maximized ? "Восстановить окно" : "Развернуть окно"}><svg viewBox="0 0 16 16" aria-hidden="true">{maximized ? <path d="M5 5V2h9v9h-3M2 5h9v9H2Z" /> : <path d="M3 3h10v10H3Z" />}</svg></button>
      <button disabled={!isTauri()} className="window-close" onClick={() => void act("close")} title="Закрыть" aria-label="Закрыть окно"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 4 8 8m0-8-8 8" /></svg></button>
    </div>
  </header>
    {isTauri() && !maximized && (["North", "South", "East", "West", "NorthEast", "NorthWest", "SouthEast", "SouthWest"] as const).map(direction =>
      <div key={direction} className={`window-resize-handle resize-${direction}`} aria-hidden="true" onPointerDown={event => {
        if (event.button !== 0) return;
        event.preventDefault();
        void getCurrentWindow().startResizeDragging(direction).catch(() => setError("Изменение размера окна недоступно"));
      }} />)}
  </>;
}
