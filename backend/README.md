# NERO Backend Foundation — этап 2А

Самостоятельное приложение Python 3.12. Есть служебные проверки состояния и
явная одноразовая проверка Starimg по кнопке; полного чата, БД, аудио, исполнения
команд и Tauri IPC в backend нет. GPU не требуется.
Зависимости установлены в изолированном окружении; полный набор точных версий
зафиксирован в `requirements.lock` для Python 3.12 / Windows. Проверены pytest,
реальные loopback HTTP-запросы и graceful shutdown Uvicorn.

## Подготовка Windows

Установите Python 3.12 с python.org и проверьте `py -3.12 --version`.
Из корня репозитория:

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.lock
```

Выбран один способ: **venv + pip**, без Poetry/uv и глобальной установки пакетов.
`requirements.in` фиксирует прямые зависимости; httpx нужен только TestClient.
`requirements.lock` содержит прямые и транзитивные версии без абсолютных путей.
Для осознанного обновления в чистом Python 3.12 окружении сначала установите
`requirements.in`, затем сформируйте lock и проверьте зависимости:

```powershell
.\.venv\Scripts\python.exe -m pip freeze | Set-Content -Encoding ascii requirements.lock
.\.venv\Scripts\python.exe -m pip check
```

Lock создан из успешно установленного окружения, `pip check` проходит.
Отдельная повторная установка в ещё одно чистое окружение пока не проверена.
Lock фиксирует версии, но не хеши артефактов; это не полная supply-chain гарантия.
Исходники запускаются из `backend/`; `pip install .` пока не поддерживается.
Обновление lock должно быть отдельным осознанным действием, не частью запуска.

## Запуск

Из `backend/`:

```powershell
.\.venv\Scripts\python.exe -m nero_backend
```

По умолчанию `http://127.0.0.1:8765`. Завершение: Ctrl+C; Uvicorn вызывает
lifespan cleanup, который снимает readiness. Reload и несколько workers не включены.
Никаких внешних обращений, скачивания моделей и файлов конфигурации при запуске.

Настройки читаются из окружения процесса, а не из `.env`:

```powershell
$env:NERO_BACKEND_PORT = '8766'
$env:NERO_BACKEND_LOG_LEVEL = 'warning'
.\.venv\Scripts\python.exe -m nero_backend
```

| Переменная | Значение / проверка |
| --- | --- |
| `NERO_BACKEND_HOST` | Только `127.0.0.1`, другие значения отклоняются |
| `NERO_BACKEND_PORT` | 1–65535, по умолчанию 8765 |
| `NERO_BACKEND_LOG_LEVEL` | info, warning, error, critical; по умолчанию info |

Неизвестные `NERO_BACKEND_*` отклоняются, чтобы выявлять опечатки. Невалидная
конфигурация завершает CLI с кодом 2 без печати сырых значений. Занятый порт —
ошибка запуска, а не причина автоматически открывать другой интерфейс.
`.env.example` — справка, не секреты и не автоматически загружаемый файл.
Не запускайте альтернативную команду Uvicorn с `--host 0.0.0.0`.

## API

```powershell
Invoke-RestMethod http://127.0.0.1:8765/health
Invoke-RestMethod http://127.0.0.1:8765/ready
```

- `/health`: HTTP 200, `{"service":"nero-backend","status":"ok"}`.
  Показывает, что процесс способен обслужить HTTP-запрос.
- `/ready`: HTTP 200, `{"service":"nero-backend","status":"ready"}` после
  инициализации; HTTP 503 и `status: "not_ready"`, когда готовность снята.
- Оба ответа имеют `Cache-Control: no-store`; путей, ключей и настроек в них нет.
- Непредвиденная ошибка: HTTP 500, `{"error":"internal_error"}`, без деталей.
- `/docs`, `/redoc`, `/openapi.json` отключены; CORS не добавлен.

При старте Uvicorn ждёт завершения lifespan до обслуживания запросов. Поэтому
внешний клиент до старта обычно получает отказ соединения, а не HTTP 503.
Состояние not_ready дополнительно проверяется in-process тестами.

**Аутентификации сейчас нет.** Это открытые локальные probes, а не защищённый
канал Tauri. Loopback и отсутствие CORS не являются аутентификацией. До добавления
данных или действий нужны отдельные защищённые маршруты, проверка токена и Origin.
Не расширять этот router пользовательскими операциями без security review.

## Тесты

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Если ограничения рабочего окружения запрещают запись pytest-кэша:
`python -m pytest -p no:cacheprovider` тем же интерпретатором `.venv`.

TestClient работает внутри процесса. Автоматическая fixture запрещает исходящие
socket connect/connect_ex, create_connection и DNS; она действует при создании
приложения, lifespan и probes. Единственное исключение — точный stdlib-вызов
`socket._fallback_socketpair`, нужный внутреннему wake-up каналу Windows asyncio;
соединения прикладного кода, включая loopback, по-прежнему блокируются.
Это проверка используемых сетевых путей, не
полноценная OS-песочница. Никакие внешние сервисы для тестов не требуются.

Проверяются структуры ответов, статусы 200/503/500, readiness до/после lifespan,
независимость health, изоляция экземпляров, отсутствие CORS и лишних маршрутов,
валидация конфигурации и безопасные параметры CLI.

## Модули

- `api.py` — HTTP-граница и router публичных probes.
- `config.py` — валидация окружения через Pydantic.
- `core.py` — состояние жизненного цикла конкретного экземпляра приложения.
- `health.py` — модели ответов.
- `app.py` — фабрика и startup/shutdown; `__main__.py` — локальный запуск.
- `tests/` — pytest. Пустых подсистем будущих функций нет.

Известное предупреждение: Starlette TestClient использует deprecated alias AnyIO
BlockingPortal. Тесты проходят; версии существующих пакетов не менялись ради
подавления предупреждения. Проверка известных уязвимостей по внешним базам не выполнена.

Следующий шаг — отдельно согласовать защищённую интеграцию Tauri: временный токен,
проверку Origin и контроль процесса. Пока не добавлять AI и Windows-команды.

## Discord bot process

В `tauri dev` пункт «Discord-бот» запускает `nero_backend.discord_bot` отдельным
процессом без shell. Нужен `discord.py==2.5.2` в `backend/.venv`; токен хранится
в Windows Credential Manager. Relay token имеет scope только на Discord status и
message, не на историю/память/owner routes. Сейчас dependency install может зависеть
от доступности PyPI; без установленного discord.py UI покажет ошибку старта.

## Этап 2Б: desktop-режим разработки

При `npm run tauri dev` Rust запускает Python из `backend/.venv` с фиксированной
точкой входа `nero_backend.desktop`, без shell. Ручной запуск standalone для этого
не требуется. Python резервирует случайный порт на 127.0.0.1 и генерирует 32 байта
случайности через `secrets`; порт и токен передаются Rust по private stdout pipe
только после готовности. Не запускать desktop entry point вручную с выводом в
терминал: stdout содержит временный токен и предназначен только родительскому процессу.

В этом режиме все HTTP-маршруты требуют Bearer token; любой Origin отклоняется,
включая Tauri: браузер не общается с backend напрямую. IPC `backend_status` не
принимает URL/команды/заголовки и возвращает только состояние или общий код ошибки.
Токен не попадает в React, URL, argv, конфигурацию и обычные логи. Секрет в памяти
и pipe не защищает от отладчика/вредоносного процесса с правами этого пользователя.

При закрытии Tauri передаёт stop по stdin, ждёт до 5 секунд, затем при необходимости
завершает и reap-ит дочерний процесс. Закрытие родительского pipe также запрашивает
остановку. Timeout bootstrap — 15 секунд. Повторного автоматического старта нет.
При сбое UI показывает недоступность по следующей проверке (обычно до 3 секунд,
плюс timeout HTTP). В release backend не запускается: Python ещё не упакован.

Standalone `python -m nero_backend` сохраняет прежние открытые probes и не
предназначен для пользовательских данных. Desktop-тесты: 31 pytest-тест, отдельный
реальный subprocess smoke-test с 401/403/200 и штатной остановкой; Rust cargo check
и frontend build прошли. При попытке GUI smoke-test WebView2 вернул
`0x800700AA` («ресурс занят»); после этого повторный разрешённый GUI smoke-test
успешно создал отзывчивое окно NERO. После Ctrl+C dev-сессии процессы NERO/backend
не обнаружены. Причину первоначального HRESULT не установили; настройки Windows
не менялись.
Rust integration-тесты реального дочернего процесса запускаются отдельно:
`cargo test --manifest-path src-tauri/Cargo.toml --locked --offline -- --ignored`.
Два таких теста прошли: readiness и освобождение порта после штатного Drop,
а также обнаружение аварийного завершения дочернего процесса.
