import { invoke } from "@tauri-apps/api/core";
import { useEffect, useRef, useState } from "react";

type Claim = { attempt_id: string; user_id: string; display_name: string };
type LinkStatus = { linked_user_id: string | null; pending: Claim | null };
type LinkChange = { kind: "start" | "cancel" | "unlink" }
  | { kind: "confirm"; attempt_id: string; user_id: string };
type LinkAction = LinkChange | { kind: "status" };

function link<T>(action: LinkAction): Promise<T> {
  return invoke<T>("desktop_discord_link", { action });
}

export default function DiscordOwnerLink() {
  const [status, setStatus] = useState<LinkStatus | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const revision = useRef(0);
  const changing = useRef(false);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      const stamp = revision.current;
      try {
        const next = await link<LinkStatus>({ kind: "status" });
        if (active && !changing.current && stamp === revision.current) setStatus(next);
      } catch { /* The backend may still be starting. Retry on the next poll. */ }
      if (active) timer = setTimeout(refresh, 2000);
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, []);

  async function change(action: LinkChange) {
    if (changing.current) return;
    changing.current = true;
    revision.current += 1;
    setBusy(true);
    setNotice("");
    try {
      if (action.kind === "start") {
        setCode((await link<{ code: string }>(action)).code);
      } else if (action.kind === "confirm") {
        const result = await link<{ confirmed: boolean }>(action);
        setCode("");
        setNotice(result.confirmed ? "Discord-аккаунт привязан." : "Запрос истёк или изменился. Создайте новый код.");
      } else {
        await link(action);
        setCode("");
        setNotice(action.kind === "unlink" ? "Привязка удалена." : "Запрос отменён.");
      }
      setStatus(await link<LinkStatus>({ kind: "status" }));
    } catch { setNotice("Не удалось обновить привязку. Проверьте запуск NERO Desktop."); }
    finally {
      revision.current += 1;
      changing.current = false;
      setBusy(false);
    }
  }

  const pending = status?.pending;
  return <section className="discord-bot" aria-labelledby="discord-owner-title">
    <h2 id="discord-owner-title">Аккаунт владельца</h2>
    <p>{status?.linked_user_id ? <>Привязан Discord User ID <code>{status.linked_user_id}</code>.</>
      : status ? "Привязки пока нет." : "Проверяем привязку…"}</p>
    <div className="discord-actions">
      <button type="button" disabled={busy || !status} onClick={() => void change({ kind: "start" })}>
        {status?.linked_user_id ? "Создать код для замены аккаунта" : "Создать код привязки"}
      </button>
      {status?.linked_user_id && <button type="button" disabled={busy} onClick={() => void change({ kind: "unlink" })}>
        Отвязать аккаунт
      </button>}
    </div>
    {code && !pending && <p>В Discord вызовите <code>/nero link</code> и вставьте код <code>{code}</code> в параметр <code>code</code>. Код действует 5 минут.</p>}
    {pending && <p>Подтвердите аккаунт <strong>{pending.display_name}</strong> с User ID <code>{pending.user_id}</code>.</p>}
    {(pending || code) && <div className="discord-actions">
      {pending && <button type="button" disabled={busy} onClick={() => void change({ kind: "confirm", attempt_id: pending.attempt_id, user_id: pending.user_id })}>
        Подтвердить привязку
      </button>}
      <button type="button" disabled={busy} onClick={() => void change({ kind: "cancel" })}>Отменить запрос</button>
    </div>}
    {notice && <p role="status">{notice}</p>}
  </section>;
}
