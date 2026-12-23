import { useEffect, useState, type FormEvent } from "react";
import { invoke } from "@tauri-apps/api/core";

type MemoryItem = {
  id: number; category: string; fact_key: string; value: string; origin: string;
  capture_method: "manual" | "automatic";
  kind: "personal" | "episode";
  title: string | null;
  occurred_at: string | null;
  owner_id: string; access_scope: string; created_at: string; updated_at: string;
};
type Scope = { subject_id: string; label: string; writable: boolean };

const labels: Record<string, string> = { identity: "О тебе", preference: "Предпочтение", behavior: "Манера общения", context: "Контекст" };
const origins: Record<string, string> = { desktop_manual: "Правка в Desktop", desktop: "Команда в Desktop", discord_text: "Discord Text", discord_voice: "Discord Voice", legacy: "Ранее сохранено" };
const local = "local-user";
const blank = { category: "identity", factKey: "", value: "", title: "" };

function dateLabel(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default function MemoryView() {
  const [scopes, setScopes] = useState<Scope[]>([{ subject_id: local, label: "Локальный профиль Desktop", writable: true }]);
  const [subjectId, setSubjectId] = useState(local);
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [pending, setPending] = useState<MemoryItem[]>([]);
  const [search, setSearch] = useState("");
  const [draft, setDraft] = useState(blank);
  const [editing, setEditing] = useState<number | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [automatic, setAutomatic] = useState<boolean | null>(null);
  const scope = scopes.find(item => item.subject_id === subjectId);
  const editingEpisode = items.some(item => item.id === editing && item.kind === "episode");

  useEffect(() => {
    let active = true;
    void invoke<Scope[]>("memory_scopes").then(result => { if (active) setScopes(result); })
      .catch(() => { if (active) setNotice("Не удалось загрузить области памяти."); });
    void invoke<{ enabled: boolean }>("memory_automatic", { enabled: null })
      .then(result => { if (active) setAutomatic(result.enabled); })
      .catch(() => { if (active) setNotice("Настройка автопамяти недоступна."); });
    return () => { active = false; };
  }, []);

  async function fetchItems(scopeId: string) {
    const [records, proposals] = await Promise.all([
      invoke<MemoryItem[]>("memory_get", { subjectId: scopeId }),
      scopeId === local ? invoke<MemoryItem[]>("learning_pending") : Promise.resolve([]),
    ]);
    return { records, proposals };
  }

  useEffect(() => {
    let active = true;
    setLoading(true);
    void fetchItems(subjectId).then(({ records, proposals }) => {
      if (active) { setItems(records); setPending(proposals); }
    }).catch(() => { if (active) setNotice("Память этой области недоступна."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [subjectId]);

  function resetForm() { setEditing(null); setDraft(blank); }

  async function change(action: () => Promise<unknown>, success: string) {
    if (busy) return;
    setBusy(true);
    try {
      await action();
      const { records, proposals } = await fetchItems(subjectId);
      setItems(records);
      setPending(proposals);
      resetForm();
      setNotice(success);
    } catch (error) {
      const code = String(error);
      setNotice(code.includes("memory_conflict") ? "Такая запись уже есть. Отредактируйте её вместо создания новой."
        : code.includes("invalid_memory") ? "Укажите допустимый личный факт без секретов или инструкций."
        : code.includes("memory_scope_denied") ? "Для изменения этой памяти включите согласие в Discord."
        : "Не удалось изменить запись. Обновите список и попробуйте ещё раз.");
    } finally { setBusy(false); }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    if (!scope?.writable || !draft.factKey.trim() || !draft.value.trim()) return;
    void change(() => invoke("memory_save", { ...draft, factKey: draft.factKey.trim(), value: draft.value.trim(),
      title: editingEpisode ? draft.title.trim() : null, subjectId, id: editing }),
      editing === null ? "Факт сохранён." : "Запись обновлена.");
  }

  function edit(item: MemoryItem) {
    setDraft({ category: item.category, factKey: item.fact_key, value: item.value, title: item.title ?? "" });
    setEditing(item.id);
    setNotice("Редактирование записи.");
  }

  async function changeAutomatic(enabled: boolean) {
    if (busy) return;
    setBusy(true);
    try {
      setAutomatic((await invoke<{ enabled: boolean }>("memory_automatic", { enabled })).enabled);
      setNotice(enabled ? "Автопамять Desktop включена." : "Автопамять Desktop выключена.");
    } catch { setNotice("Не удалось изменить настройку автопамяти."); }
    finally { setBusy(false); }
  }

  const query = search.trim().toLocaleLowerCase("ru-RU");
  const visible = items.filter(item => `${item.title ?? item.fact_key} ${item.value} ${item.kind === "episode" ? "эпизод" : labels[item.category] ?? item.category}`.toLocaleLowerCase("ru-RU").includes(query));
  return <section className="memory-view" aria-labelledby="memory-title">
    <h1 id="memory-title">Память</h1>
    <p>Личные факты и эпизоды. Области Desktop и Discord хранятся отдельно.</p>
    <p>В Discord общие записи доступны через <code>/nero server-memory</code>, личные эпизоды — через <code>/nero episode</code>.</p>
    {subjectId === local ? <>
      <label className="settings-toggle">
        <input type="checkbox" checked={automatic ?? false} disabled={busy || automatic === null}
          onChange={event => void changeAutomatic(event.target.checked)} />
        Автоматически сохранять долгосрочные факты из моих реплик в Desktop
      </label>
      <p>Новые записи можно исправить или удалить. Удалённые факты не сохраняются повторно автоматически.</p>
    </> : <p>Автопамять Discord настраивается отдельно через <code>/nero auto-memory</code>.</p>}
    <div className="memory-filters">
      <label>Область <select value={subjectId} disabled={busy} onChange={event => {
        setItems([]); setPending([]); setSearch(""); resetForm(); setNotice(""); setSubjectId(event.target.value);
      }}>{scopes.map(option => <option key={option.subject_id} value={option.subject_id}>{option.label}</option>)}</select></label>
      <label>Поиск <input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Ключ или содержание" /></label>
    </div>
    {scope?.writable ? <form className="memory-form" onSubmit={save}>
      <select value={draft.category} disabled={editingEpisode} onChange={event => setDraft({ ...draft, category: event.target.value })} aria-label="Категория">
        {Object.entries(labels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select>
      {editingEpisode ? <input value={draft.title} onChange={event => setDraft({ ...draft, title: event.target.value })} placeholder="Тема эпизода" aria-label="Тема эпизода" maxLength={72} required />
        : <input value={draft.factKey} onChange={event => setDraft({ ...draft, factKey: event.target.value })} placeholder="Ключ, например city" aria-label="Ключ факта" maxLength={80} required />}
      <input value={draft.value} onChange={event => setDraft({ ...draft, value: event.target.value })} placeholder={editingEpisode ? "Краткое резюме" : "Содержание факта"} aria-label={editingEpisode ? "Краткое резюме" : "Содержание факта"} maxLength={editingEpisode ? 250 : 1000} required />
      <button type="submit" disabled={busy || loading}>{editing === null ? "Добавить" : "Сохранить"}</button>
      {editing !== null && <button type="button" onClick={resetForm}>Отменить правку</button>}
    </form> : <p>Запись и редактирование требуют согласия в Discord. Просмотр и удаление доступны.</p>}
    <p role="status">{notice}</p>
    {loading ? <p>Загружаем память…</p> : <div className="memory-list">
      {visible.map(item => <article key={item.id} className="memory-item">
        <div><strong>{item.title ?? item.fact_key}</strong><span>{item.kind === "episode" ? "Личный эпизод" : labels[item.category] ?? item.category}</span><p>{item.value}</p>
          {item.occurred_at && <span>Отмечено {dateLabel(item.occurred_at)} · </span>}
          <span>{item.capture_method === "automatic" ? "Автоматически" : "Вручную"} · {origins[item.origin] ?? item.origin} · Создано {dateLabel(item.created_at)} · Обновлено {dateLabel(item.updated_at)}</span></div>
        <div className="memory-actions">
          {scope?.writable && <button type="button" disabled={busy} onClick={() => edit(item)}>Редактировать</button>}
          <button type="button" disabled={busy} onClick={() => {
            if (window.confirm("Удалить эту запись из памяти?")) void change(() => invoke("memory_delete", { id: item.id, subjectId }), "Запись удалена.");
          }}>Удалить</button>
        </div>
      </article>)}
      {!visible.length && <p className="history-empty">{query ? "По запросу ничего не найдено." : "В этой области пока нет записей."}</p>}
    </div>}
    {!!pending.length && <><h2>Ожидают подтверждения</h2><div className="memory-list">{pending.map(item => <article key={item.id} className="memory-item">
      <div><strong>{item.fact_key}</strong><p>{item.value}</p></div><div className="memory-actions">
        <button type="button" disabled={busy} onClick={() => void change(() => invoke("learning_decide", { id: item.id, decision: "approve" }), "Факт подтверждён.")}>Разрешить</button>
        <button type="button" disabled={busy} onClick={() => void change(() => invoke("learning_decide", { id: item.id, decision: "reject" }), "Предложение отклонено.")}>Отклонить</button>
      </div>
    </article>)}</div></>}
  </section>;
}
