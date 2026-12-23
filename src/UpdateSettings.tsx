import { installVerifiedUpdate } from "./updateFlow";
import { useEffect, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { check, type Update } from "@tauri-apps/plugin-updater";

export default function UpdateSettings({ prepare }: { prepare: () => void }) {
  const update = useRef<Update | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [version, setVersion] = useState("");
  const [notes, setNotes] = useState("");
  const [progress, setProgress] = useState(0);
  const [stopped, setStopped] = useState(false);
  useEffect(() => () => { void update.current?.close(); }, []);
  async function inspect() {
    setBusy(true); setNotice("");
    try {
      await update.current?.close(); update.current = null; setVersion(""); setNotes("");
      update.current = await check({ timeout: 20000 });
      setVersion(update.current?.version ?? ""); setNotes(update.current?.body ?? "");
      setNotice(update.current ? "Доступно обновление Alpha" : "Обновлений нет");
    } catch { setNotice("Не удалось проверить обновления: канал может быть ещё не опубликован. Повторите позже."); }
    finally { setBusy(false); }
  }
  async function install() {
    if (!update.current) return;
    setBusy(true); setProgress(0);
    try {
      const candidate = update.current;
      await installVerifiedUpdate({
        assertIdle: prepare,
        assertDiscordStopped: async () => {
          if (await invoke<string>("discord_bot_status") === "running") throw new Error("Сначала остановите Discord-бота после завершения озвучки");
        },
        download: async () => {
          let received = 0, total = 0;
          await candidate.download(event => {
        if (event.event === "Started") total = event.data.contentLength ?? 0;
        if (event.event === "Progress") received += event.data.chunkLength;
        if (event.event === "Finished") setProgress(100);
        else setProgress(total ? Math.min(99, received / total * 100) : 0);
          }, { timeout: 180000 });
        },
        shutdown: async () => { await invoke("prepare_update"); setStopped(true); },
        install: async () => {
          setNotice("Запуск установщика…");
          await candidate.install({ restartAfterInstall: true });
        },
      });
    } catch (error) {
      setNotice("Обновление не установлено. " + (error instanceof Error ? error.message : "Проверьте сеть и подпись пакета.") + " Если службы остановлены, перезапустите NERO.");
    } finally { setBusy(false); }
  }
  return <section className="provider-settings"><h2>Обновления NERO · Alpha</h2>
    <p>Проверка по запросу. Установка только после завершения ответа и остановки Discord-бота.</p>
    <button disabled={!isTauri() || busy || stopped} onClick={() => void inspect()}>Проверить обновления</button>
    {version && <><p>Новая версия: {version}</p><p style={{ whiteSpace: "pre-wrap" }}>{notes}</p>
      <button disabled={busy || stopped} onClick={() => void install()}>Обновить</button></>}
    {busy && <progress max={100} value={progress} aria-label="Загрузка обновления" />}
    <p role="status">{notice}</p></section>;
}
