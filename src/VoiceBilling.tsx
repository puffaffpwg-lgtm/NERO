import { useState } from "react";
import type { RegistrySnapshot } from "./providerRegistry";
import { accuracyLabel, voiceAction, displayDecimal, type VoiceSnapshot, type UsageAction } from "./usageBilling";

export default function VoiceBilling({ voice, registry, provider, model, models, busy, save }: {
  voice: VoiceSnapshot; registry: RegistrySnapshot | null; provider: string; model: string; models: string[];
  busy: boolean; save: (action: UsageAction) => Promise<void>;
}) {
  const [unit, setUnit] = useState("");
  const [basis, setBasis] = useState("sent_character");
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const account = voice?.accounts.find(a => a.provider_id === provider);
  const coefficient = voice?.coefficients.find(c => c.provider_id === provider && c.model_id === model);
  function field(op: "balance" | "coefficient", label: string) {
    const key = JSON.stringify([provider, op, op === "coefficient" ? model : "", unit, basis]);
    return <form onSubmit={e => { e.preventDefault(); try {
      const action = voiceAction(op, provider, model, drafts[key] ?? "", models, unit, basis); setError("");
      void save(action);
    } catch (e) { setError((e as Error).message); } }}>
      <label>{label}<input inputMode="decimal" value={drafts[key] ?? ""} onChange={e => setDrafts(old => ({ ...old, [key]: e.target.value }))} /></label>
      <button disabled={busy || !provider || !unit || (op === "coefficient" && !models.includes(model))}>Сохранить</button>
    </form>;
  }
  return <section><h3>Озвучка — отдельный учёт</h3>
    <p>Символы отправленного текста не являются токенами или подтверждёнными кредитами. Без стоимости API и вашего коэффициента расход неизвестен. Ошибка после отправки может быть платной. Локальная озвучка и сигналы не списываются.</p>
    {provider && <>
      <p>Голосовой расчётный остаток: {account ? `${displayDecimal(account.calculated_balance)} ${account.unit}` : "Не настроен"} · {account ? account.accuracy === "exact" ? "По ручной точке отсчёта и коэффициентам" : accuracyLabel[account.accuracy] : "Нет данных"}. Неизвестных списаний: {account?.unpriced_requests ?? 0}.</p>
      <label>Единица вашего голосового баланса<select value={unit} onChange={e => setUnit(e.target.value)}><option value="">Выберите явно</option><option value="credits">Кредиты</option><option value="billed_character">Расчётные символы</option><option value="provider_unit">Условные единицы провайдера</option></select></label>
      {unit && <>{field("balance", "Задать / скорректировать голосовой остаток")}
        <p>Корректировка задаёт новую точку отсчёта. Смена единицы требует корректировки остатка. Старые расходы не пересчитываются.</p>
        <label>Основа коэффициента<select value={basis} onChange={e => setBasis(e.target.value)}><option value="sent_character">За отправленный символ — оценка при успешном синтезе</option><option value="billed_character">За расчётный символ API — только при наличии character-cost ElevenLabs</option></select></label>
        {model && <><p>Сохранённый коэффициент: {coefficient ? `${coefficient.coefficient} ${coefficient.unit} / ${coefficient.basis}` : "Не задан"}</p>{field("coefficient", "Единиц выбранного баланса за один символ выбранного типа")}</>}
      </>}
    </>}
    <p role="status">{error}</p>
    {!voice?.groups.length ? <p>Нет голосовых запросов за период.</p> : <div className="usage-table"><table><thead><tr>{["Провайдер / модель / источник", "Достоверность / статус", "Запросы / отправленные символы", "Расчётные символы API", "Расход"].map(h => <th key={h}>{h}</th>)}</tr></thead><tbody>
      {voice.groups.filter(g => (!provider || g.provider_id === provider) && (!model || g.model_id === model)).map((g, i) => <tr key={i}><td>{registry?.providers.find(p => p.id === g.provider_id)?.name ?? g.provider_id ?? "Прежний маршрут"} / {g.model_id}<br />{g.source} · {g.protocol}</td><td>{g.accuracy === "exact" ? "Подтверждённые расчётные символы API" : accuracyLabel[g.accuracy]}<br />{g.statuses.join(", ")}</td><td>{g.requests} / {g.characters_sent}</td><td>{displayDecimal(g.billed_characters)} (известная часть)</td><td>{displayDecimal(g.cost)} {g.unit}<br />Стоимость известна: {g.priced_requests} из {g.requests}</td></tr>)}
    </tbody></table></div>}
    {!!voice?.adjustments.length && <ul>{voice.adjustments.filter(a => !provider || a.provider_id === provider).map(a => <li key={a.id}>{a.created_at} · Корректировка: {displayDecimal(a.amount)} {a.unit}</li>)}</ul>}
    <p>При общем аккаунте LLM и TTS корректируйте расчётные остатки вручную. Они отражают разные расходы; их сумма не является балансом аккаунта.</p>
  </section>;
}
