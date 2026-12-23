# Audio-only Windows runtime: source closure и rebuild

Авторский NERO — MIT, Copyright (c) 2026 PUFF. Сторонние лицензии сохраняются. Этот документ описывает инженерную воспроизводимость, **не сертификат legal compliance**. Публичная публикация/clean Windows приёмка требуют отдельного решения PUFF. Глобальные PATH/Windows components не изменялись, installer на хосте не исполнялся.

## Точные входы

- [Audio binary/source manifest](../packaging/audio-runtime.json): FFmpeg commit `fc652537fd46691a7f29c9dcd2de4aaca45cec6f`, Opus 1.5.2, PyAV 15.1.0, repaired wheel, actual DLL/import/hash map. Ни x264/x265, ни GPL/nonfree libraries не включены. FFmpeg exported license — LGPL v2.1 or later; внешний codec implementation только статический Opus, BSD-3-Clause с указанными upstream patent references.
- [Toolchain pins](../packaging/audio-toolchain.json): MSYS2 base **2026-12-16**, SHA256 и detached PGP signature. Primary key `0EBF782C5D53F7E5FB02A66746BD761F7A49B0EC`, signing subkey `E0AA0F031DBD80FFBA57B06D5A62D0CAB6264964`; signature verified в отдельном ignored keyring. Make 4.4.1-3, pkgconf 3.0.11-1, diffutils 3.12-1, nasm 3.02-1: pacman подтвердил SHA-256 + Signature; package и `.sig` hashes записаны.
- CPython 3.12.16, MSVC 14.52.37025 / cl 19.52.37032, CMake/Ninja из установленного VS2026, Cython 3.1.3, setuptools 84.2.1, wheel 0.45.1, delvewheel 1.13.4. Build tools не являются частью приложения; их бинарники не включены в source companion. [Небольшие PyAV inputs](../packaging/pyav-prototype/inputs.json), [CPython pins](../packaging/sources.json).

[Официальный FFmpeg MSVC/MSYS2 путь](https://ffmpeg.org/platform.html), [MSYS2 package management](https://www.msys2.org/docs/package-management/), [проверка MSYS2 архивов](https://www.msys2.org/docs/installer/). Используется только MSYS2 Bash/Make одной среды; native GNU Make/Git Bash из прежней неудачной попытки не подмешиваются.

## Подготовка изолированной среды

Все каталоги ниже внутри проекта и ignored. Нужны Windows 10/11 x64, действующим образом лицензированный non-preview MSVC/SDK, Git for Windows (GPG), CMake/Ninja и bootstrap Python. Права владельца по VS terms не выводятся из наличия файлов.

1. `py -3.12 scripts/prepare-release.py --fetch --bootstrap-only`: CPython/build env, без моделей и старого полного FFmpeg. Системные Python/настройки пользователя не меняются.
2. По exact URL/hash из manifests получить MSYS2 SFX и `.sig`, импортировать опубликованный public key только в `.release-tools/msys2-build/gnupg`; проверить **ожидаемый fingerprint + VALIDSIG**, затем распаковать verified SFX в `.release-tools/msys2-build/portable` (это self-extractor файлов, не Windows installer). Инициализировать его `usr/bin/bash.exe --login`. Глобальный PATH не менять.
3. Signed `pacman -U` с pinned package archives/`.sig`, либо исходный `pacman -Sy --noconfirm --needed make pkgconf diffutils nasm` с обязательной проверкой совпадения полученных версий/hashes с manifest. **Не принимать latest вместо pins**, не отключать signature checking. В текущем прогоне использован второй путь; все четыре validation подтверждены.
4. Получить/verify exact FFmpeg и Opus source archives из audio manifest. Распаковать только внутри `.release-tools/audio-minimal`; FFmpeg root — `FFmpeg-fc652537fd46691a7f29c9dcd2de4aaca45cec6f`, Opus — `opus-1.5.2`. Пути tar проверять на traversal/symlinks. Их complete archives включены в source companion.
5. Создать `.release-tools/pyav-prototype-env` тем же CPython, offline установить exact Cython/setuptools/wheel/delvewheel inputs. Распаковать PyAV **sdist** `av-15.1.0.tar.gz` в `.release-tools/pyav-lgpl-prototype`; не брать wheel PyPI с прежними x264/x265 DLL.

## Сборка и контроль

```powershell
py -3.12 scripts/build-audio-runtime.py --build
# После review новых observed hashes закрепить packaging/audio-runtime.json.
# Затем подготовить только release env с pinned repaired wheel, без PyPI av fallback:
py -3.12 scripts/prepare-release.py --fetch
py -3.12 scripts/build-audio-runtime.py
npm.cmd run release:windows
```

Build helper запускает CMake Opus, затем [точные FFmpeg flags](../scripts/build-audio-runtime.sh) и PyAV compilation **с минимальными headers/import libraries**, затем delvewheel repair. Максимум 2 compile worker, subprocess timeouts; app GUI/API не запускаются. Подготовленный pinned MSYS2 toolchain обязателен, скачивания/глобальных installers helper не делает. `--build` сам не переписывает tracked hashes: процедура rebuild не является обещанием byte-identical результата при других timestamps/compiler. Новый output hash принимается только после той же проверки/тестов.

У FFmpeg явно отключены autodetect/GPL/nonfree/version3/network/devices, оставлены нужные audio demuxers/decoders/resampling/PCM+Opus output. Native CLI `-f s16le` требует configure **`--enable-muxer=pcm_s16le`**; прежнее имя `s16le` не выбирало muxer, ошибка поймана штатным self-test и исправлена. `REVISION=n8.1.4-43-gfc652537fd` — поддерживаемая Make переменная: исключает ошибочное получение версии из родительского Git NERO. Source code патчей FFmpeg/Opus/PyAV C нет. Единственное изменение PyAV Python bootstrap генерируется pinned delvewheel и сохраняется отдельным diff.

## Microsoft runtime и Windows minimum

UCRT/API-set DLL предоставляются поддерживаемыми Windows 10/11; копии из host System32 не включаются. Plain VCRUNTIME/MSVCP — неизменённые exact VS2026 `VC/Redist/MSVC/14.52.37025/x64/Microsoft.VC145.CRT`, hashes/signatures проверены. NumPy hashed MSVCP 14.40.33810 сохранён без byte modification: он **совпал** с CAB payload официального VC redist 14.40.33810, installer SHA `3642e3f95d50cc193e4b5a0b0ffbf7fe2c08801517758b4c8aeb7105a091208a`, подпись Microsoft Valid; URL/hash подтверждены official Microsoft winget manifest. Installer/CAB читались как данные, не исполнялись.

Один VS LTSC `.vsman` не совпал с ожидаемым channel hash и был отклонён как authority. Независимая точная provenance установлена через official winget payload hash + Microsoft Authenticode + byte matching DLL, не через этот mismatch. Никаких неизвестных DLL не удаляли/подменяли наугад.

[VS2026 REDIST list](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution), [VC distribution terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files), [OS UCRT](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment). Эти документы задают условия, а подпись подтверждает publisher/integrity. **Владелец должен соблюдать применимые non-preview VS/SDK license terms**; его entitlement/частные аккаунты не читались и не сертифицированы.

## Source companion и приёмка

[Source closure manifest](../packaging/audio-source-closure.json) содержит complete FFmpeg/Opus/PyAV source, bootstrap tool source/pins, conservative DAVE required Cargo и NERO MPL sources; прежние спорные vendor FFmpeg recipes не используются и не включаются. MSYS2/MSVC toolchain не раздаётся вместе с NERO. Их exact download/build instructions и hashes остаются в manifest. Notices сохраняют собственные grants, MIT NERO не применяется к ним.

Обязательные проверки: frozen WAV/WebM-Opus/MP4-AAC/MP3, 2 workers, audio/DAVE bootstrap, queues/IDs mocks, full app regression, extracted NSIS manifest equality/secret scan. Инструкция чистого ручного теста — [ALPHA_ACCEPTANCE_CHECKLIST.md](ALPHA_ACCEPTANCE_CHECKLIST.md). Ни live Discord/cloud TTS, ни clean Windows/GUI не подтверждаются headless-проверками. Публичный target `https://github.com/puffaffpwg-lgtm/NERO` оставлен без push/release до личной приёмки PUFF.
