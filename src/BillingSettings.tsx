import { useRef, useState } from "react";
import VoiceBilling from "./VoiceBilling";
import { invoke, isTauri } from "@tauri-apps/api/core";
import type { RegistrySnapshot } from "./providerRegistry";
import { accuracyLabel, displayDecimal, registeredModels, usageErrors, loadUsage, usageAction, configureUsage, type UsageAction, type UsageSnapshot } from "./usageBilling";

export default function UsageBilling() {
  const [registry, setRegistry] = useState<RegistrySnapshot | null>(null);
  const [usage, setUsage] = useState<UsageSnapshot | null>(null);
  const [catalogs, setCatalogs] = useState<Record<string, string[]>>({});
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [op, setOp] = useState<"balance" | "top_up">("balance");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const opened = useRef(false);
  const [task, setTask] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  async function refresh() {
    if (!isTauri()) { setNotice("Расходы и баланс доступны в NERO Desktop."); return; }
    setBusy(true);
    try {
      const next = await loadUsage(invoke);
      setRegistry(next.registry); setUsage(next.usage); setCatalogs(next.catalogs);
      setNotice("Обновлено из локального учёта. Запросов к провайдерам не было.");
    } catch { setNotice("Не удалось обновить локальный учёт. Проверьте backend и повторите. Показанные данные могли устареть."); }
    finally { setBusy(false); }
  }
  const account = usage?.accounts.find(a => a.provider_id === provider);
  const coefficient = usage?.coefficients.find(c => c.provider_id === provider && c.model_id === model);
  const models = registry ? registeredModels(registry, provider, catalogs[provider] ?? []) : [];
  const key = (kind: string) => JSON.stringify([provider, kind, kind === "coefficient" ? model : ""]);
  async function save(kind: UsageAction["op"]) {
    let action: UsageAction;
    try {
      action = usageAction(kind, provider, model, values[key(kind)] ?? "", models);
    } catch (error) { setNotice((error as Error).message); return; }
    setBusy(true);
    try {
      const result = await configureUsage(invoke, action);
      if (result.status !== "ok") { setNotice(usageErrors[result.status] ?? "Операция не выполнена. Обновите данные и повторите."); return; }
      if (result.usage) setUsage(result.usage);
      setNotice("Сохранено в локальном учёте.");
    } catch { setNotice("Не удалось подтвердить сохранение. Обновите данные перед повтором, чтобы не повторить пополнение."); }
    finally { setBusy(false); }
  }
  function field(kind: UsageAction["op"], label: string) {
    return <form onSubmit={e => { e.preventDefault(); void save(kind); }}>
      <label>{label}<input inputMode="decimal" maxLength={128} value={values[key(kind)] ?? ""}
        onChange={e => setValues(old => ({ ...old, [key(kind)]: e.target.value }))} placeholder="Не задано" /></label>
      <button disabled={busy || !provider || (kind === "coefficient" && !models.includes(model)) || (kind === "top_up" && !account)}>Сохранить {kind === "top_up" ? "пополнение" : kind === "coefficient" ? "коэффициент" : "остаток"}</button>
    </form>;
  }
  const groups = usage?.groups.filter(g => (!provider || g.provider_id === provider) && (!model || g.model_id === model) && (!task || g.task === task));
  return <details className="usage-billing" onToggle={e => { if (e.currentTarget.open && !opened.current) { opened.current = true; void refresh(); } }}>
    <summary>Расходы и баланс</summary>
    <h2>Расходы и баланс LLM</h2>
    <p>Ручной расчёт в условных единицах провайдера. Автоматической синхронизации нет: внешние расходы требуют ручной корректировки. Озвучка учитывается отдельно ниже. При общем аккаунте LLM/TTS сверяйте остатки вручную.</p>
    <button disabled={busy} onClick={() => void refresh()}>Обновить без затрат</button>
    <p role="status">{notice}</p>
    {registry && <><label>Провайдер<select value={provider} onChange={e => { setProvider(e.target.value); setModel(""); }}>
      <option value="">Все провайдеры / выберите для настройки</option>{registry.providers.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select></label>{!registry.providers.length && <p>Нет подключений. Добавьте провайдера в существующем менеджере моделей.</p>}
    <label>Модель<select value={model} onChange={e => setModel(e.target.value)}><option value="">Все модели / выберите для коэффициента</option>{models.map(m => <option key={m}>{m}</option>)}</select></label>
    {provider && <>
      <p>Расчётный остаток: <strong>{account ? displayDecimal(account.calculated_balance) : "Не настроен"}</strong> · {account ? account.accuracy === "exact" ? "Точен относительно ручной точки отсчёта и коэффициентов" : accuracyLabel[account.accuracy] : "Нет данных"}
        {account && account.accuracy === "unknown" && <>. Вычтен только известный расход; неизвестных списаний: {account.unpriced_requests}</>}</p>
      <label>Ручная операция<select value={op} onChange={e => setOp(e.target.value as typeof op)}><option value="balance">Задать / скорректировать текущий остаток</option><option value="top_up">Пополнить</option></select></label>
      <p className="settings-note">Корректировка задаёт новую точку отсчёта. Пополнение сохраняет неопределённость. От 0 до 1000000000000, до 12 десятичных знаков; точка или запятая.</p>
      {field(op, op === "balance" ? "Текущий расчётный остаток провайдера" : "Сумма пополнения")}
      {model && <><p>Коэффициент: {coefficient ? displayDecimal(coefficient.coefficient) : "Не задан — стоимость неизвестна"}</p>{field("coefficient", "Единиц за один input/output token")}</>}
      <p className="settings-note">Коэффициент применяется только к будущему usage. Локальные запросы не списывают облачный баланс. Числа показаны до 12 знаков; ≈ означает усечение.</p>
      {account?.forecast.accuracy === "estimated" ? <p>Оценочный прогноз по последним 7 суткам: {displayDecimal(account.forecast.cost_per_day)} ед./сутки; {account.forecast.days_remaining === null ? "срок не определён" : `${displayDecimal(account.forecast.days_remaining)} дней при том же темпе`}. Это не гарантия.</p> : <p>Прогноз за 7 суток: нет полных данных.</p>}
    </>}
    </>}
    {usage && <>
      <VoiceBilling voice={usage.voice} registry={registry} provider={provider} model={model} models={models} busy={busy} save={async action => {
        setBusy(true);
        try { const result = await configureUsage(invoke, action); if (result.usage) setUsage(result.usage); setNotice(result.status === "ok" ? "Сохранено в голосовом учёте." : usageErrors[result.status] ?? "Операция не выполнена."); }
        catch { setNotice("Не удалось подтвердить сохранение. Обновите данные."); } finally { setBusy(false); }
      }} />
      <h3>Статистика запросов LLM</h3>
      <label>Задача<select value={task} onChange={e => setTask(e.target.value)}><option value="">Все задачи</option>{[...new Set(usage.groups.map(g => g.task))].map(t => <option key={t}>{t}</option>)}</select></label>
      <p className="settings-note">Период учёта: {usage.since} — {usage.until}. Текущий остаток не зависит от периода статистики.</p>
      <label>Начало периода (UTC)<input type="datetime-local" value={since} onChange={e => setSince(e.target.value)} /></label>
      <label>Конец периода (UTC, не включительно)<input type="datetime-local" value={until} onChange={e => setUntil(e.target.value)} /></label>
      <button disabled={busy} onClick={async () => {
        if (since && until && since >= until) { setNotice("Конец периода должен быть позже начала."); return; }
        setBusy(true);
        try { setUsage(await invoke<UsageSnapshot>("ai_usage_get", { since: since ? `${since}:00Z` : undefined, until: until ? `${until}:00Z` : undefined })); setNotice("Период обновлён из локального учёта."); }
        catch { setNotice("Не удалось получить период. Проверьте даты и backend."); } finally { setBusy(false); }
      }}>Применить период</button>
      {!groups?.length ? <p>Нет данных за выбранный период.</p> : <div className="usage-table"><table><thead><tr>{["Провайдер / модель", "Задача / источник", "Достоверность", "Запросы", "Input / output tokens", "Расход"].map(h => <th key={h}>{h}</th>)}</tr></thead><tbody>
        {groups.map((g, i) => <tr key={i}><td>{registry?.providers.find(p => p.id === g.provider_id)?.name ?? g.provider_id ?? "Прежний маршрут"}<br />{g.model_id}{g.local ? " · локально" : ""}</td><td>{g.task} / {g.source}<br />{g.protocol} · {g.statuses.join(", ")}</td><td>{accuracyLabel[g.accuracy]}</td><td>{g.requests}</td><td>{g.input_tokens ?? "Нет данных"} / {g.output_tokens ?? "Нет данных"}<br /><small>Известно в {g.known_input_requests} / {g.known_output_requests} запросах</small></td><td>{displayDecimal(g.cost)}<br /><small>Цена известна: {g.priced_requests} из {g.requests}{g.priced_requests < g.requests ? " · неполный расход" : ""}</small></td></tr>)}
      </tbody></table></div>}
      <h3>Последние ручные операции</h3>
      {!usage.adjustments.filter(a => !provider || a.provider_id === provider).length ? <p>Нет операций.</p> : <ul>{usage.adjustments.filter(a => !provider || a.provider_id === provider).map(a => <li key={a.id}>{a.created_at} · {registry?.providers.find(p => p.id === a.provider_id)?.name ?? a.provider_id} · {a.kind === "top_up" ? "Пополнение" : "Корректировка"}: {displayDecimal(a.amount)}</li>)}</ul>}
    </>}
  </details>;
}
