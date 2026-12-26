# NERO 0.2.0-alpha.1

Локально подготовленный prerelease; публикация ожидает отдельного решения владельца и результата проверки установки поверх предыдущей версии.

## Изменения

- Единая женская личность Desktop/Discord, bounded recent context, lexical retrieval, scoped Discord history по отдельному согласию и бюджет контекста модели.
- Usage & Billing LLM и независимый голосовой учёт: коэффициенты, ручные корректировки, exact/estimated/unknown. Это локальный расчёт, не официальный баланс провайдера; внешние расходы требуют корректировки. Только подтверждённый ElevenLabs character-cost означает exact billed characters. ResellAPI cost не подтверждён; символы и credits не взаимозаменяемы.
- Smart Router выключен по умолчанию и требует согласия на маршрут. Узкая эвристика простых первых обращений; история/неопределённость идут в main. После первой сохранённой пары Desktop почти всегда main; экономия не гарантирована, скрытого fallback нет.
- Ручная проверка подписанных обновлений из настроек. Подпись updater проверяется до остановки служб; текущие запросы/озвучка Desktop и работающий Discord блокируют установку.

Semantic E5/hybrid, генеративное сжатие и новый Voice Input Engine не включены. Экспериментальные модели и веса не поставляются.

## Установка и проверки

Windows x64, WebView2; NSIS для текущего пользователя. Whisper Small загружается отдельно по явному действию. Первый запуск нового пользователя без личных ключей/истории/назначений. 0.1.0 без updater требует первой ручной установки updater-enabled версии.

Сверьте SHA256SUMS.txt. Подпись updater не является Windows Authenticode. Установщик 0.2.0-alpha.1 и detached signature проверены тем же публичным ключом; извлечённые 1351 runtime-файл совпадают с проверенным runtime. Scan 402156 runtime-элементов: известных secret candidates нет. Offline regression до сборки: 598 Python, 88 frontend, 12 Rust passed; 7 live-only Rust skipped. Public build и targeted packaging checks passed.

Ручная проверка установки поверх предыдущей версии выполняется владельцем. Live Discord/API, GUI/audio и end-to-end update/restart не считаются подтверждёнными этими offline проверками. Нет гарантии точности затрат, экономии Router или универсальной совместимости Windows/CPU.

## Исходники и лицензии

Авторский код — MIT; зависимости сохраняют собственные лицензии. 234 закреплённых source-архива проверены по SHA256, включая все 52 updater entries. Sources companion содержит corresponding sources/build recipes/notices; public-source ZIP содержит текущую публичную копию NERO. Историческая публичная Git-история сохраняется только как ancestry локального descendant commit; старая внутренняя dev-история не импортирована. Юридическая сертификация не заявляется.

[Установка](INSTALLATION.md) · [Провайдеры](AI_PROVIDERS.md) · [Router](SMART_ROUTER.md) · [Usage/Billing](USAGE_BILLING_API.md) · [Updater](UPDATER.md) · [Сборка аудио](AUDIO_RUNTIME_BUILD.md).
