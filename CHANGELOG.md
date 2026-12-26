# Changelog

## 0.2.0-alpha.1 — локальный кандидат, не опубликован

- Единая женская личность Desktop/Discord, bounded recent context, lexical retrieval и scoped Discord history по отдельному согласию; ограничение контекста по бюджету модели.
- Usage & Billing LLM и отдельный TTS ledger: общий баланс провайдера, коэффициенты, ручные корректировки, маркировка exact/estimated/unknown. Это локальный учёт, не официальный баланс API.
- Smart Router по явному opt-in: узкая локальная эвристика для первого простого обращения; история и неопределённые запросы идут в main. Экономия не гарантирована, скрытого fallback нет.
- Подписываемые updater-артефакты и проверка обновлений из настроек; живое обновление и сохранность профиля в новом installer требуют отдельной приёмки.
- Semantic E5/hybrid, генеративное сжатие и новый Voice Input Engine не включены. ResellAPI TTS cost не подтверждён; символы не равны универсальным credits.
- [Подготовка, проверки и ограничения](docs/RELEASE_0_2_0_ALPHA_1.md).

## 0.1.0 — Alpha V1, private Windows candidate

- Упакованы собственные CPython 3.12.16/backend/Discord и Whisper CPU runtimes.
  Release запускает фиксированные sidecar из installed resources, без venv/repo
  fallback. Добавлены общие JSON, generated activation WAV и LGPL-shared FFmpeg.
- Whisper Small устанавливается только явным действием, с pinned revision,
  размерами/SHA-256 и сохранением существующих файлов. Нет облачного STT.
- Добавлены production CSP, narrow IPC/asset policy, реальные NSIS/current-user
  сборка и inventory/license notices. API credentials/история/память/модели владельца
  не копируются в installer; чистые назначения пустые.
- Проверены relocated frozen bootstrap, аудиохелперы и синтетический русский
  STT на существующих публичных весах. Это не live Discord/платный LLM/TTS тест.
- Кандидат unsigned; clean-Windows GUI/install/restart/uninstall и окончательная
  native corresponding-source/license приёмка остаются до публичного релиза.
  Qwen/KWS/T-one и функции V2 не поставляются в основном установщике.

Предыдущие локальные checkpoints: `4bb83a4` (аудит/startup/память), `3f4cf63`
(AI-провайдеры), `cf27ce6` (дизайн/анимации). Полный фактический статус — в DEV_STATE.
