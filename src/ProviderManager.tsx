import { useEffect, useRef, useState, type FormEvent } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { ensureProviderMigration, registryAction, registryError, routeProfile, contextWindow, simpleRouteReady,
  type ProviderDraft, type ProviderProfile, type RegistrySnapshot, type RegistryResult, type Task } from "./providerRegistry";
import "./ProviderManager.css";
import LocalSpeechSetup from "./LocalSpeechSetup";
import { speech } from "./voice";
import { desktopAudio } from "./activationSound";

const empty = (): ProviderDraft => ({ name: "", base_url: "", chat_protocol: null, tts_protocol: null, model_id: "", voice_id: "", streaming: false });
const tabs = [["models", "Модели"], ["voice", "Голос"], ["images", "Изображения"], ["more", "Дополнительно"]] as const;

function Routing({ task, label, snapshot, apply }: { task: Task; label: string; snapshot: RegistrySnapshot;
  apply: (action: Record<string, unknown>) => Promise<RegistryResult> }) {
  const current = routeProfile(snapshot, task);
  const [id, setId] = useState(current.route?.provider_id ?? "");
  const [model, setModel] = useState(current.route?.model_id ?? "");
  const [voice, setVoice] = useState(current.route?.voice_id ?? "");
  const [windowTokens, setWindowTokens] = useState(String(current.route?.context_tokens ?? ""));
  const [budgetError, setBudgetError] = useState("");
  const [busy, setBusy] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  useEffect(() => {
    setWindowTokens(String(current.route?.context_tokens ?? ""));
    setId(current.route?.provider_id ?? ""); setModel(current.route?.model_id ?? ""); setVoice(current.route?.voice_id ?? "");
  }, [current.route?.provider_id, current.route?.model_id, current.route?.voice_id, current.route?.enabled, current.route?.context_tokens, task]);
  const profile = snapshot.providers.find(item => item.id === id);
  const catalogStamp = snapshot.catalogs.find(item => item.provider_id === id)?.updated_at;
  useEffect(() => {
    let active = true;
    setModels([]);
    if (profile) void apply({ op: "cached_catalog", provider_id: profile.id, revision: profile.revision }).then(result => {
      if (active && result.models) setModels(result.models);
    });
    return () => { active = false; };
  }, [id, profile?.revision, catalogStamp]);
  const speech = task === "speech";
  const simple = task === "simple_dialogue";
  const providers = snapshot.providers.filter(item => speech ? item.tts_protocol || ["qwen", "elevenlabs", "resellapi"].includes(item.legacy ?? "")
    : item.chat_protocol || ["starimg", "ollama"].includes(item.legacy ?? ""));
  async function save(event: FormEvent) {
    event.preventDefault();
    let contextTokens: number | null = null;
    try { contextTokens = speech ? null : contextWindow(windowTokens); setBudgetError(""); }
    catch (error) { setBudgetError((error as Error).message); return; }
    if (!window.confirm(profile ? `Назначить «${profile.name}» (${profile.base_url}), модель «${model}» для «${label}»? ${simple ? "Это отдельное согласие на Smart Router для текущей версии подключения. Даже если провайдер отличается от основного, ему будут переданы простой запрос Desktop/Discord, единая личность и разрешённый контекст. " : ""}Этот адрес получит ${speech ? "текст ответов для озвучки" : task === "memory" ? "разрешённую текущую реплику для отдельной обработки памяти (дополнительный запрос)" : "сообщения диалогов Desktop и Discord с релевантным контекстом"}. Запросы могут расходовать баланс. Автоматического fallback нет.`
      : `Отключить задачу «${label}»? Другой провайдер автоматически выбран не будет.`)) return;
    setBusy(true);
    try { await apply({ op: "assign", task, provider_id: profile?.id ?? null, revision: profile?.revision, model_id: model, voice_id: voice, context_tokens: contextTokens, confirmed: true }); }
    finally { setBusy(false); }
  }
  return <form className="ai-routing" onSubmit={event => void save(event)}>
    <h3>{label}</h3>
    {simple && <><p className="settings-note">По умолчанию выключен: все запросы идут в основной диалог. Выберите недорогую модель и подтвердите отдельное согласие, чтобы включить. Цена и качество автоматически не проверяются.</p><p className="settings-note">Причина выбора определяется локально, без отдельной LLM: только точные короткие приветствия и небольшой список общих вопросов без предыдущих реплик → простая модель. История, неоднозначность, команды, код, память и остальные формулировки → основной диалог. При ошибке простой модели запрос не перенаправляется; можно изменить назначение или отключить Router.</p><p role="status">{current.route?.enabled === 1 ? current.profile?.revision === current.route.consent_revision ? "Smart Router включён для подтверждённого назначения." : "Smart Router требует повторного согласия; простые запросы будут остановлены." : current.route?.route_version ? "Smart Router приостановлен · требуется выбор или явное отключение." : "Smart Router выключен · основной диалог."}</p></>}
    {!current.route && !simple && <p className="settings-note">{task === "memory" ? "Сейчас память извлекается в основном запросе. Отдельная модель необязательна." : "Существующий режим сохранён до явного назначения здесь."}</p>}
    <label>Провайдер<select value={id} onChange={event => {
      const next = snapshot.providers.find(item => item.id === event.target.value);
      setId(event.target.value); setModel(next?.model_id ?? ""); setVoice(next?.voice_id ?? ""); setWindowTokens("");
    }}><option value="">{simple ? "Выключен · основной диалог" : "Не назначен / отключить"}</option>{providers.map(item => <option key={item.id} value={item.id}>{item.name} · {/^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::|\/)/.test(item.base_url) ? "локальный" : "облачный"}</option>)}</select></label>
    {profile && profile.legacy !== "qwen" && <label>Model ID {speech && profile.tts_protocol === "elevenlabs_tts" ? "(необязательно)" : ""}<input list={`ai-models-${task}`} value={model} maxLength={200} onChange={event => { setModel(event.target.value); setWindowTokens(""); }} placeholder="Точный ID из каталога или вручную" /><datalist id={`ai-models-${task}`}>{models.map(item => <option key={item} value={item} />)}</datalist></label>}
    {profile && !speech && <><label>Окно выбранной модели, токены (необязательно)<input type="number" min={1025} max={10000000} step={1} value={windowTokens} onChange={event => setWindowTokens(event.target.value)} placeholder="Не задано" /></label><p className="settings-note">Введите известный размер окна или меньший личный бюджет для этого назначения. 1024 токена резервируются под ответ. Вход оценивается консервативно: 1 байт UTF-8 ≈ 1 токен, включая обёртки; это estimate, не фактический usage. Пусто — прежний лимит 36 KB; он сохраняется и для больших окон.</p>{budgetError && <p role="alert">{budgetError}</p>}</>}
    {profile && speech && <label>{profile.legacy === "qwen" ? "Локальный пресет (необязательно)" : "Voice ID"}<input value={voice} maxLength={200} onChange={event => setVoice(event.target.value)} placeholder={profile.legacy === "qwen" ? "nero / nero_calm / nero_playful" : "ID голоса выбранного API"} /></label>}
    {profile?.legacy === "qwen" && <p className="settings-note">Локальная Qwen3-TTS в Desktop. В Discord этот локальный маршрут пока unsupported; подмены облачным нет.</p>}
    {simple && current.route?.route_version && !current.route.enabled && <p role="alert">Назначение приостановлено после удаления провайдера. Простые запросы остановлены. Выберите модель заново или явно сохраните «Выключен».</p>}
    {current.route?.enabled === 1 && current.profile?.revision !== current.route.consent_revision && <p role="status">Провайдер изменён: требуется повторное назначение.</p>}
    {simple && profile && !simpleRouteReady(profile, model) && <p className="settings-note">Для включения нужны Model ID и сохранённый ключ облачного подключения. Доступность модели проверяется только отдельной явной проверкой.</p>}
    <button disabled={busy || !isTauri() || simple && !!profile && !simpleRouteReady(profile, model)}>Сохранить назначение{simple && profile ? " и включить Router" : ""}</button>
  </form>;
}

export default function ProviderManager() {
  const [tab, setTab] = useState<(typeof tabs)[number][0]>("models");
  const [snapshot, setSnapshot] = useState<RegistrySnapshot | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [draft, setDraft] = useState<ProviderDraft>(empty);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [catalog, setCatalog] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [probeModel, setProbeModel] = useState("");
  const keyInput = useRef<HTMLInputElement>(null);
  const profile = snapshot?.providers.find(item => item.id === selected);
  useEffect(() => {
    if (!isTauri()) { setNotice("Управление подключениями доступно в NERO Desktop."); return; }
    let active = true;
    void ensureProviderMigration().then(value => { if (active) setSnapshot(value); }).catch(() => { if (active) setNotice("Реестр провайдеров недоступен. Проверьте backend."); });
    return () => { active = false; };
  }, []);
  async function apply(action: Record<string, unknown>) {
    try {
      const currentSpeech = snapshot ? routeProfile(snapshot, "speech") : undefined;
      if ((speech.active || desktopAudio.busy) && (action.op === "assign" && action.task === "speech" ||
          ["update", "delete"].includes(String(action.op)) && action.provider_id === currentSpeech?.profile?.id)) {
        setNotice("Дождитесь окончания текущей озвучки и очереди. Активный ответ не прерывается.");
        return { status: "voice_busy" };
      }
      const result = await registryAction(action);
      if (result.state) setSnapshot(result.state);
      if (action.op !== "cached_catalog") setNotice(result.status === "ok" ? "Сохранено." : result.status === "verified" ? `Проверка пройдена · ${result.latency_ms} мс.` : registryError(result.status));
      return result;
    } catch { setNotice("Backend отклонил операцию. Изменения не подтверждены."); return { status: "backend_unavailable" }; }
  }
  async function select(item: ProviderProfile) {
    if (keyInput.current) keyInput.current.value = "";
    setSelected(item.id); setEditing(false); setDraft({ name: item.name, base_url: item.base_url, chat_protocol: item.chat_protocol,
      tts_protocol: item.tts_protocol, model_id: item.model_id, voice_id: item.voice_id, streaming: item.streaming });
    setProbeModel(item.model_id); setCatalog([]); setSearch("");
    const result = await apply({ op: "cached_catalog", provider_id: item.id, revision: item.revision });
    if (result.models) setCatalog(result.models);
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    const assigned = snapshot?.routes.filter(item => item.provider_id === selected && item.enabled);
    if (profile && profile.base_url !== draft.base_url && !window.confirm(`Адрес изменится с ${profile.base_url} на ${draft.base_url}. При смене хоста старый ключ использоваться не будет; для нового адреса сохраните ключ заново. Продолжить?`)) return;
    if (profile && assigned?.length && !window.confirm(`Изменение «${profile.name}» затронет: ${assigned.map(item => item.task).join(", ")}. При смене адреса/протокола доступ будет приостановлен до повторного согласия; при смене хоста нужно заново сохранить ключ. Продолжить?`)) return;
    setBusy(true);
    try {
      const result = await apply({ op: profile ? "update" : "create", provider_id: profile?.id, revision: profile?.revision, profile: draft, confirmed: !!profile });
      if (result.status !== "ok" || !result.state) return;
      const id = profile?.id ?? result.provider_id;
      const saved = result.state.providers.find(item => item.id === id);
      if (!saved) return;
      setSelected(saved.id); setEditing(false);
      setDraft({ ...draft, base_url: saved.base_url });
      if (keyInput.current?.value) {
        const keyResult = await invoke<RegistryResult>("ai_provider_key_save", { providerId: saved.id, revision: saved.revision, key: keyInput.current.value });
        if (keyResult.state) setSnapshot(keyResult.state);
        setNotice(keyResult.status === "ok" ? "Подключение и ключ сохранены. Сеть и задачи ещё не включены автоматически." : registryError(keyResult.status));
      }
    } catch { setNotice("Профиль мог сохраниться, но сохранение ключа не подтверждено. Обновите список перед повтором."); }
    finally { if (keyInput.current) keyInput.current.value = ""; setBusy(false); }
  }
  async function refreshCatalog() {
    if (!profile || !window.confirm(`Разрешить запрос списка моделей к ${profile.base_url}? Ключ будет отправлен только этому адресу; это не подтверждает возможности моделей.`)) return;
    setBusy(true);
    try { const result = await apply({ op: "catalog", provider_id: profile.id, revision: profile.revision, confirmed: true }); if (result.models) setCatalog(result.models); }
    finally { setBusy(false); }
  }
  async function probe(capability: string) {
    if (!profile || !window.confirm(`Проверить «${capability}» на ${profile.base_url}? Будет отправлен отдельный небольшой синтетический запрос. Возможен расход кредитов. Личные данные не используются.`)) return;
    setBusy(true);
    try { await apply({ op: "probe", provider_id: profile.id, revision: profile.revision, model_id: probeModel, voice_id: draft.voice_id, capability, confirmed: true }); }
    finally { setBusy(false); }
  }
  return <section className="ai-manager" aria-labelledby="ai-manager-title">
    <div className="ai-manager-heading"><div><h2 id="ai-manager-title">AI-провайдеры</h2><p>Один реестр подключений. Независимые назначения моделей и голоса.</p></div>
      <button type="button" disabled={!isTauri() || busy} onClick={() => { if (keyInput.current) keyInput.current.value = ""; setSelected(null); setDraft(empty()); setEditing(true); setCatalog([]); }}>Добавить нового AI-провайдера</button></div>
    <div className="ai-tabs" role="tablist" aria-label="Возможности AI">{tabs.map(([id, label]) => <button key={id} id={`ai-tab-${id}`} role="tab" type="button" aria-selected={tab === id} aria-controls="ai-category" onClick={() => setTab(id)}>{label}</button>)}</div>
    {snapshot && <div id="ai-category" role="tabpanel" aria-labelledby={`ai-tab-${tab}`}>
      {tab === "models" && <><Routing task="dialogue" label="Основной диалог" snapshot={snapshot} apply={apply} /><Routing task="simple_dialogue" label="Smart Router · простые обращения (необязательно)" snapshot={snapshot} apply={apply} /><Routing task="memory" label="Память / служебная обработка" snapshot={snapshot} apply={apply} /></>}
      {tab === "voice" && <><LocalSpeechSetup /><Routing task="speech" label="Активная озвучка" snapshot={snapshot} apply={apply} />
        {routeProfile(snapshot, "speech").profile?.legacy === "qwen" && <div className="ai-routing"><h3>Локальная Qwen3-TTS</h3><p>Qwen — отдельный необязательный локальный вариант. В этом Alpha-установщике его runtime и веса не поставляются; кнопки загрузки доступны только в подготовленном dev-окружении.</p><div className="settings-actions"><button type="button" disabled={!import.meta.env.DEV} onClick={() => { if (!speech.active && !desktopAudio.busy) void invoke("tts_load").then(() => setNotice("Локальная загрузка запрошена; статус доступен в прежних настройках голоса.")).catch(() => setNotice("Локальное окружение Qwen3-TTS недоступно.")); }}>Загрузить локальный голос</button><button type="button" disabled={!import.meta.env.DEV} onClick={() => { if (!speech.active && !desktopAudio.busy) void invoke("tts_unload").then(() => setNotice("Локальный голос выгружен.")).catch(() => setNotice("Не удалось выгрузить локальный голос.")); }}>Выгрузить голос</button></div></div>}
      </>}
      {tab === "images" && <div className="ai-routing"><h3>Изображения</h3><p>Генерация и редактирование зарезервированы в маршрутизации. Адаптеры в Alpha V1 не реализованы.</p>{["Генерация изображений", "Редактирование изображений"].map(label => <label key={label}>{label}<select disabled value=""><option value="">Не назначено · unsupported</option></select></label>)}</div>}
      {tab === "more" && <div className="ai-routing"><h3>Дополнительные возможности</h3><p>Tools и vision проверяются отдельным запросом для конкретной модели. Тестовые tools никогда не исполняются. Генерация/редактирование изображений и действия LLM недоступны.</p><p>Приём изображения в probe подтверждает формат запроса, а не качество понимания. Streaming принимается и проверяется backend; чат/TTS получают только завершённый очищенный ответ.</p></div>}
    </div>}
    {snapshot && <><h3>Подключения</h3><div className="ai-provider-list">{snapshot.providers.map(item => <button type="button" key={item.id} aria-pressed={selected === item.id} onClick={() => void select(item)}><strong>{item.name}</strong><span>{item.legacy ? "Существующая интеграция" : [item.chat_protocol && "Модели", item.tts_protocol && "Голос"].filter(Boolean).join(" · ")}</span></button>)}</div></>}
    {(profile || editing) && <form key={profile?.id ?? "new"} className="ai-provider-form" onSubmit={event => void save(event)} autoComplete="off">
      <h3>{profile ? profile.name : "Новое подключение"}</h3>
      <label>Название<input value={draft.name} required maxLength={80} disabled={!!profile?.legacy || busy} onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
      <label>Base URL<input type="url" value={draft.base_url} required maxLength={500} placeholder="https://…/v1" disabled={!!profile?.legacy || busy} onChange={event => setDraft({ ...draft, base_url: event.target.value })} /></label>
      <div className="ai-protocols"><label>Протокол моделей<select value={draft.chat_protocol ?? ""} disabled={!!profile?.legacy || busy} onChange={event => setDraft({ ...draft, chat_protocol: (event.target.value || null) as ProviderDraft["chat_protocol"] })}><option value="">Не используется</option><option value="chat_completions">OpenAI Chat Completions</option><option value="responses">OpenAI Responses</option><option value="anthropic">Anthropic Messages</option></select></label>
        <label>Протокол голоса<select value={draft.tts_protocol ?? ""} disabled={!!profile?.legacy || busy} onChange={event => setDraft({ ...draft, tts_protocol: (event.target.value || null) as ProviderDraft["tts_protocol"] })}><option value="">Не используется</option><option value="resellapi_jobs">ResellAPI (ElevenLabs jobs)</option><option value="elevenlabs_tts">ElevenLabs-совместимый TTS</option><option value="openai_speech">OpenAI Speech-совместимый TTS</option></select></label></div>
      <label>Model ID по умолчанию (необязательно)<input value={draft.model_id} maxLength={200} disabled={!!profile?.legacy || busy} onChange={event => setDraft({ ...draft, model_id: event.target.value })} /></label>
      <label>Voice ID (если нужен протоколу)<input value={draft.voice_id} maxLength={200} disabled={!!profile?.legacy || busy} onChange={event => setDraft({ ...draft, voice_id: event.target.value })} /></label>
      <label><input type="checkbox" checked={draft.streaming} disabled={!draft.chat_protocol || !!profile?.legacy || busy} onChange={event => setDraft({ ...draft, streaming: event.target.checked })} />Принимать streaming-ответ модели</label>
      {!profile?.legacy && <><label>Новый API-ключ<input ref={keyInput} type="password" autoComplete="new-password" maxLength={2048} spellCheck={false} disabled={busy} placeholder={profile?.credential_bound ? "Не показывается · пусто — оставить существующий" : "Для облачного API; необязателен для локального"} /></label><p className="settings-note">Ключ из поля передаётся native в Credential Manager, не сохраняется в React state и не читается обратно. Один ключ используется всеми возможностями этого подключения.</p><button disabled={busy}>Сохранить подключение</button>{profile && <button type="button" disabled={busy} onClick={() => {
        if (window.confirm("Удалить все сохранённые ключи только этого подключения? Запросы к нему останутся без авторизации.")) void invoke<RegistryResult>("ai_provider_key_delete", { providerId: profile.id, revision: profile.revision }).then(result => { if (result.state) setSnapshot(result.state); setNotice(result.status === "ok" ? "Ключи подключения удалены." : registryError(result.status)); }).catch(() => setNotice("Удаление ключа не подтверждено."));
      }}>Удалить ключ подключения</button>}</>}
      {profile?.legacy && <p>Параметры существующей интеграции доступны в разделе совместимости ниже; ключи сохранены в прежних Credential Manager entries.</p>}
    </form>}
    {profile && !profile.legacy && <section className="ai-provider-tools"><div className="settings-actions"><button type="button" disabled={busy || !profile.chat_protocol} onClick={() => void refreshCatalog()}>Обновить каталог моделей</button><button type="button" disabled={busy} onClick={() => void apply({ op: "revoke_network", provider_id: profile.id, revision: profile.revision })}>Отозвать сетевое согласие</button><button type="button" disabled={busy} onClick={() => { if (window.confirm(`Удалить «${profile.name}» и его ключ? Все его назначения будут отключены без fallback.`)) void apply({ op: "delete", provider_id: profile.id, revision: profile.revision, confirmed: true }).then(result => { if (result.status === "ok" && result.state) { setSelected(null); setEditing(false); } }); }}>Удалить подключение</button></div>
      <label>Поиск в каталоге<input type="search" value={search} onChange={event => setSearch(event.target.value)} /></label>
      <div className="ai-catalog">{catalog.filter(id => id.toLocaleLowerCase().includes(search.toLocaleLowerCase())).map(id => <button type="button" key={id} onClick={() => setProbeModel(id)}>{id}</button>)}</div>
      {!catalog.length && <p className="settings-note">Каталог отсутствует или ещё не запрошен. Точный Model ID можно ввести вручную; отсутствие каталога не означает отсутствие модели.</p>}
      <label>Model ID для проверки<input value={probeModel} maxLength={200} onChange={event => setProbeModel(event.target.value)} /></label>
      <div className="settings-actions">{["chat", "streaming", "tools", "vision", "tts"].map(cap => <button key={cap} type="button" disabled={busy || (cap === "tts" ? !profile.tts_protocol : !profile.chat_protocol)} onClick={() => void probe(cap)}>Проверить {cap}</button>)}</div>
      <ul className="ai-checks">{snapshot?.checks.filter(item => item.provider_id === profile.id && item.revision === profile.revision).map(item => <li key={`${item.model_id}:${item.capability}`}>{item.model_id || "По умолчанию"} · {item.capability}: {item.status} · {item.latency_ms} мс</li>)}</ul>
    </section>}
    <p role="status" aria-live="polite">{notice}</p>
  </section>;
}
