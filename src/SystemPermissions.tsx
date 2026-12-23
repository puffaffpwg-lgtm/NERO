import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { changeActionPermissions, type ActionPermissions, type ActionSnapshot } from "./systemActions";

export default function SystemPermissions() {
  const [snapshot, setSnapshot] = useState<ActionSnapshot | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!isTauri()) return;
    let active = true;
    void invoke<ActionSnapshot>("desktop_actions_get")
      .then(value => { if (active) setSnapshot(value); })
      .catch(() => { if (active) setNotice("Разрешения системного управления недоступны."); });
    return () => { active = false; };
  }, []);

  async function change(next: ActionPermissions) {
    if (!snapshot) return;
    setBusy(true);
    try {
      const result = await changeActionPermissions(snapshot.permissions, next,
        () => window.confirm("Разрешить выбранные локальные действия текущему владельцу NERO? Доступ действует до перезапуска backend и может быть отозван здесь."),
        payload => invoke<ActionSnapshot & { status: string }>("desktop_actions_permissions", { payload }));
      if (result) {
        setSnapshot(result);
        setNotice(result.status === "ok" ? "Разрешения обновлены." : "Расширение доступа требует подтверждения.");
      } else setNotice("Изменение разрешений отменено.");
    } catch { setNotice("Не удалось изменить разрешения."); }
    finally { setBusy(false); }
  }

  return <section className="system-permissions" aria-labelledby="system-permissions-title">
    <h2 id="system-permissions-title">Системное управление Windows</h2>
    <p>Локальные команды владельца в Desktop. Разрешения и регистрации действуют до перезапуска backend.</p>
    {snapshot && <>
      <label><input type="checkbox" checked={snapshot.permissions.enabled} disabled={busy}
        onChange={event => void change({ ...snapshot.permissions, enabled: event.target.checked })} />Разрешить системное управление</label>
      {([ ["launch", "Запуск приложений"], ["activate", "Активация окон"], ["volume", "Громкость"] ] as const).map(([key, label]) =>
        <label key={key}><input type="checkbox" checked={snapshot.permissions[key]} disabled={busy}
          onChange={event => void change({ ...snapshot.permissions, [key]: event.target.checked })} />{label}</label>)}
      <p>Зарегистрированные приложения</p>
      {snapshot.applications.map(app => <label key={app.id}>
        <input type="checkbox" checked={snapshot.permissions.registered_apps.includes(app.id)} disabled={busy}
          onChange={event => void change({ ...snapshot.permissions, registered_apps: event.target.checked
            ? [...snapshot.permissions.registered_apps, app.id] : snapshot.permissions.registered_apps.filter(id => id !== app.id) })} />{app.name}
      </label>)}
      <p>Команды «открой блокнот», «покажи калькулятор», «сделай тише», «переключи беззвучный режим». Закрытие приложений и открытие файлов недоступны.</p>
      <details><summary>Журнал текущего сеанса</summary>
        <ul>{snapshot.audit.slice(-10).map((entry, index) => <li key={index}>{new Date(entry.time).toLocaleTimeString()} · {entry.action} · {entry.status}</li>)}</ul>
      </details>
    </>}
    <p role="status">{notice || (!isTauri() ? "Доступно в приложении NERO Desktop." : "")}</p>
  </section>;
}
