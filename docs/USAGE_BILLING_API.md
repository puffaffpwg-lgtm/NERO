# 0.2 D1 — локальный Usage & Billing

Backend в существующей SQLite. Новый профиль пуст: баланс и коэффициенты не заданы,
тарифов по умолчанию нет. Единица баланса — условная единица выбранного провайдера;
коэффициент — единиц за один input/output token. Это ручная расчётная модель,
а не синхронизация с балансом или денежным счётом провайдера.

## Контракт для D2

Все endpoints требуют прежний Desktop Bearer session token, запрещают browser Origin
и Discord relay. Ответы `Cache-Control: no-store`; ключи не запрашиваются и не возвращаются.
В standalone/public backend без Desktop session endpoints отсутствуют.

Провайдеры/выбранные модели берутся из существующего `GET /internal/ai`: `providers`,
`routes`, `checks`. Уже сохранённый каталог — прежний `/internal/ai/action`,
`op=cached_catalog`, `provider_id`, `revision`; это чтение без сети.
Для Billing не создавать и не импортировать провайдера повторно, не сбрасывать routes,
не запускать catalog/probe ради статистики. Model ID берётся из этого registry.

`POST /internal/ai/usage/configure`:

```json
{"op":"balance","provider_id":"<existing-id>","value":"100.25"}
```

```json
{"op":"coefficient","provider_id":"<existing-id>","model_id":"<registry-model-id>","value":"0.001"}
```

```json
{"op":"top_up","provider_id":"<existing-id>","value":"50"}
```

- `balance` задаёт текущий расчётный остаток и новую точку отсчёта. Предыдущий расход,
  коэффициенты в событиях и журнал корректировок сохраняются. Ранее полученные ответы
  не списываются повторно. Ответы незавершённых запросов, полученные после этой операции,
  учитываются после неё.
- `top_up` прибавляет к настроенному общему балансу; сохраняет точку отсчёта и всю
  неопределённость. Без начального баланса → `balance_not_configured`.
- `coefficient` применяется к будущим полученным usage выбранной модели. Исторический
  расход не пересчитывается задним числом. Отсутствие коэффициента означает неизвестную
  стоимость, а не бесплатный запрос. `0` — допустимое явное значение.
  Model ID должен присутствовать в существующей конфигурации, route, check или cached
  catalog провайдера; произвольная новая модель → `model_not_registered`.
- Ответ `{"status":"ok"}` или безопасный статус ошибки (`provider_missing`,
  `model_required`, `balance_limit`). Неверный JSON/тип/decimal → HTTP 422
  `{"status":"invalid_request"}`. Дополнительные поля запрещены.
- `value` — **JSON string**, обычная десятичная запись 0…1000000000000, до 12 знаков
  после точки. NaN, Infinity, negative, exponent, JS numbers, bool запрещены. Расчёты
  Decimal с precision 64, хранение денежных величин TEXT; SQLite REAL не используется.
- Баланс один на `provider_id`, коэффициент отдельный на `(provider_id, model_id)`.
  Настройка не меняет провайдера, маршрут, credential/network consent или context budget.

`GET /internal/ai/usage` возвращает:

- `accounts`: только явно настроенные счета; `provider_id`, `calculated_balance`
  (decimal string, может стать отрицательным), `accuracy`, `unpriced_requests`,
  `updated_at`, `forecast`.
- `coefficients`: существующие настройки `provider_id`, `model_id`, `coefficient`.
- `groups`: сгруппированные `provider_id`, `model_id`, `task`, `source`, `protocol`,
  `local`, `accuracy`, `statuses`, `requests`, `input_tokens`, `output_tokens`,
  `cache_read_tokens`, `cache_write_tokens`, `known_input_requests`,
  `known_output_requests`, `priced_requests`, `cost` (decimal string либо null).
  Частично известные счётчики суммируют только известную часть; null не равен нулю.
  Разные `accuracy` — разные группы, не суммировать их как точные данные.
- `adjustments`: последние 100 ручных операций с id, видом, числом, прежним расчётным
  остатком, checkpoint и временем. Полный журнал остаётся в SQLite.
- `since`, `until`, `tts_accounting: "separate_voice_ledger"`, `voice` (D3 ниже).

Фильтры групп: `provider_id`, `model_id`, `task`, `source`, `since`, `until`.
Время ISO 8601 с timezone, диапазон `[since, until)` в UTC; default от epoch до now.
Неверное/наивное время или обратный диапазон → 422 `invalid_time_range`.
Счета, коэффициенты и корректировки возвращают текущее состояние целиком независимо
от исторических фильтров групп: прошлый период не меняет текущий остаток.

`accuracy`:

- `exact`: input/output из ответа API; остаток точен **относительно ручной точки
  отсчёта и коэффициентов**, а не подтверждён внешним billing-сервисом.
- `estimated`: недостающие числа заменены грубой оценкой text-only запроса/ответа
  (ceil((UTF-8 bytes содержимого + 16 bytes на input message)/4), output bytes/4).
  Достоверные предоставленные части сохраняются. Это не tokenizer и не верхняя граница:
  язык, wrappers, служебные/hidden reasoning tokens могут менять фактический расход.
  Оценка применяется только к завершённому обычному текстовому ответу, отдельно от C2.
- `unknown`: безопасной полной оценки нет, либо отсутствует коэффициент для расхода
  после точки отсчёта. `calculated_balance` тогда вычитает только известную стоимость:
  UI обязан показать неполноту рядом с числом и не называть его точным остатком.

`forecast`: фиксированное окно последних 7 календарных суток, средняя стоимость/сутки
из сохранённых exact/estimated событий и `days_remaining` при таком же темпе.
Прогноз всегда `estimated`, при неизвестном расходе/остатке или отсутствии наблюдений —
`unknown`; неполная средняя → null. Нулевой расход не означает бесконечный ресурс:
`days_remaining` null. Прогноз не гарантирует дальнейшую активность или тариф.

## Учет фактических маршрутов

Событие — одна попытка LLM POST, а не принятый ответ чата. Сохраняются только числовые
метрики, идентификаторы провайдера/модели, task/source, protocol/local, время,
transport status/accuracy, коэффициент и рассчитанная стоимость. Промпты, ответы,
provider response IDs, пользовательские Discord IDs, ключи и заголовки не сохраняются.

- Chat Completions: `prompt_tokens` + `completion_tokens`; `total_tokens` игнорируется.
  Cached input — часть prompt_tokens, второй раз не прибавляется.
- Responses: `input_tokens` + `output_tokens`; cached input уже включён в input.
- Messages: input_tokens **плюс** cache_read_input_tokens и cache_creation_input_tokens,
  затем output_tokens. Nested cache_creation breakdown повторно не прибавляется.
  Стоимость по выбранной пользователем единой формуле без выдуманных cache discounts.
- `cost = (input + output) * coefficient`. Одна запись на HTTP попытку, уникальный
  локальный event_id; одинаковый внешний response ID разных запросов не объединяется.
- Streaming использует последние cumulative usage, не сумму повторяющихся chunks;
  Messages start input объединяется с окончательным output из message_delta. Начальный
  output_tokens=0 не подтверждает окончательный output оборванного стрима.
  Chat Completions stream запрашивает `stream_options.include_usage=true`.
- Ошибка разбора, неожиданный tool call или HTTP error не отменяет уже подтверждённый
  usage. Tool execution по-прежнему отсутствует. Без usage ошибки/оборванного stream —
  unknown, без выдуманного списания. Timeout после попытки POST также unknown;
  это не доказательство выполненного inference. Retries/fallback не добавлялись.
- Dialogue с inline extraction — один расход dialogue; отдельная service memory —
  отдельный task=memory только при фактическом вызове. source сохраняется и в фоновой
  memory job: desktop / discord_text / discord_voice. Preflight context rejection,
  memory commands, disabled/skipped memory, catalog GET не создают inference-событие.
- Billable capability probes учитываются как task=probe только при попытке POST.
  Отказ в подтверждении до сети не создаёт расход. Vision/tools probe без usage — unknown.
- Legacy Starimg проходит тот же учёт; legacy Ollama пишет prompt_eval_count/eval_count
  как local и **не списывает облачный баланс**, даже если коэффициент настроен.
  GET tags / POST show не считаются inference. До прежней registry migration старый
  клиент учитывается с provider_id=null: нового provider account автоматически нет.

## D3 — отдельный голосовой учёт

TTS не превращается в LLM tokens, LLM ledger/баланс не изменяются.
Те же owner-auth endpoints и IPC, без повторного подключения провайдеров или сети.
GET добавляет `voice: {accounts, coefficients, groups, adjustments}` и
`tts_accounting: "separate_voice_ledger"`. Период since/until применяется к голосовым
группам; остальные LLM-фильтры к ним не применяются (UI фильтрует provider/model).
Счета и коэффициенты возвращаются целиком. Голосового прогноза пока нет.

POST `/internal/ai/usage/configure` принимает дополнительно `domain: "voice"`:

```json
{"domain":"voice","op":"balance","provider_id":"<existing-id>","unit":"credits","value":"100"}
```

```json
{"domain":"voice","op":"coefficient","provider_id":"<existing-id>","model_id":"<registered-model>","unit":"credits","basis":"billed_character","value":"0.5"}
```

- `unit` явно обязателен: `credits`, `billed_character`, `provider_unit`.
  Для коэффициента явно обязателен `basis`: `sent_character` или `billed_character`.
  Баланс отдельный на provider_id, коэффициент на provider_id/model_id. Default пуст.
  Модели — существующие routes/checks/config/catalog. Decimal string/limits прежние.
- `balance` — корректировка с новой точкой отсчёта и журналом, история не удаляется.
  `top_up` голосового баланса в D3 не поддерживается. Коэффициент применяется только
  к будущим событиям. Смена единицы требует корректировки; расходы несовпадающей
  единицы не вычитаются и дают unknown. Ошибочный ввод единицы/basis → 422.
- Отдельные additive/idempotent `voice_usage_accounts`, `voice_usage_coefficients`,
  `voice_usage_events`, `voice_usage_adjustments` в той же SQLite.
  Событие на фактическую попытку synth POST после validation/key/DNS preflight.
  Poll/download/playback не создают событий; нет retry/fallback/смены настроек.
  Legacy, зарегистрированные и прямые ElevenLabs, ResellAPI jobs, OpenAI speech;
  Desktop, Discord voice с зафиксированным маршрутом, подтверждённые платные probes.
  Local Qwen/STT и activation/testtone в этот ledger не попадают.
- Сохраняются только provider/model/task/source/protocol, локальный UUID события,
  время, status, `characters_sent` (длина отправленной Python-строки),
  `billed_characters` (Decimal/TEXT или null), accuracy, стоимость и снимок
  unit/basis/coefficient. Текст, аудио, remote request/job IDs, ключи/headers не сохраняются.
- Только официальный ElevenLabs origin использует документированный header
  `character-cost`: exact **расчётные символы**, не токены и не универсальные credits.
  Они сохраняются даже при HTTP/audio/stream error после получения header.
  Для credits требуется явный пользовательский коэффициент преобразования.
  Подтверждение: [API](https://elevenlabs.io/docs/api-reference/introduction),
  [единицы и конверсия](https://elevenlabs.io/docs/help-center/account/general/how-is-character-length-calculated).
  Неизвестные/некорректные headers игнорируются. Compatible host не считается официальным.
- ResellAPI job cost contract не подтверждён: произвольный `cost` игнорируется.
  OpenAI-compatible binary speech не имеет подтверждённого usage в этом адаптере.
  Успешный синтез без billed usage: tracked characters, accuracy=estimated,
  стоимость null, либо оценка при явном `sent_character` coefficient.
  Ошибки/таймауты без подтверждённых единиц: unknown, не бесплатный запрос.
  С `billed_character` coefficient и отсутствующим header стоимость unknown.
- Группы: provider/model/source/task/protocol/accuracy/unit, requests,
  characters_sent, billed_characters (сумма известной части), cost (известная часть),
  priced_requests, statuses. Не смешивать разные единицы и не называть частичную сумму полной.
  accounts: unit, calculated_balance, accuracy, unpriced_requests, checkpoint/time.
  Unknown списания сохраняют неполноту остатка до ручной корректировки.
  Exact остаток означает только соответствие ручной точке отсчёта и коэффициентам.

UI «Расходы и баланс» содержит отдельный голосовой раздел: явный выбор единиц,
корректировка остатка, коэффициент модели за выбранный тип символа, статистика,
последние корректировки. Общий аккаунт LLM/TTS и внешние расходы требуют ручной
сверки: два расчётных остатка нельзя складывать или выдавать за баланс аккаунта.
