# Windows release assembly

Baseline before this stage: `4bb83a4`. Build outputs are ignored. Never copy a
working venv, user database, logs, recordings, model cache or credentials into the
installer. Do not execute the generated installer on PUFF's working profile.

## Inputs and commands

1. Windows x64, MSVC/Windows SDK, Rust, npm/Node, and an existing Python 3.12 for
   bootstrap. The bootstrap interpreter is not shipped.
2. `py -3.12 scripts/prepare-release.py --fetch` explicitly fetches pinned public
   CPython/FFmpeg/build dependencies. CPython 3.12.16 is compiled separately; two
   fresh environments use the existing exact-version backend/STT locks, plus
   `build-tools.lock`. Working environments are not modified. No models are
   downloaded by preparation/build.
3. `npm.cmd run release:windows` runs clean public frontend, freezes both onedir
   runtimes, collects notices and builds real target Release EXE + NSIS. The
   application itself is not started. The default Tauri build uses the same
   `build:release` step.

Inputs are pinned by version/commit/source SHA-256 and build-tool lock. This is a
rebuild procedure, not a demonstrated bit-for-bit reproducible build: compiler,
native package provenance and timestamps still affect output. Keep the generated
hash manifest with each candidate. CPython 3.12.16 uses the installed v145 toolset
here; its upstream build warns that this differs from its official toolset.

## Runtime layout

`nero.exe` expects sibling `runtime/backend/nero-backend.exe`,
`runtime/stt/nero-stt.exe` and their `_internal` folders, plus `runtime/licenses`.
Tauri resolves the installed resource directory. Release has no repository/venv
fallback; missing files produce a visible startup error. The backend executable
also runs the Discord relay in a fixed separate mode. Its STT subprocess uses the
fixed sibling frozen STT executable and resets PyInstaller child environment.

JSON files `wake_words.json`, `voice_dialogue.json`, `whisper_model.json` and a new
deterministic activation WAV are bundled for backend. Local preferred WAV remains
untouched. The standalone FFmpeg is the pinned LGPL-shared build, not imageio's
GPL executable. CFFI/Opus/VAD/DAVE runtime imports are checked by a real frozen
self-test. Required library VAD assets are not replaced with a new VAD algorithm.

Whisper Small is optional **installation**, mandatory for local speech recognition:
the user explicitly requests ~486 MB in Settings → AI providers → Voice. Every
file is size/SHA-256 checked against a pinned revision before atomic install to
`%LOCALAPPDATA%/NERO/models/faster-whisper-small`. Existing directories are verified,
never overwritten. No user audio or API key is involved. No automatic cloud STT.
Qwen weights/runtime and KWS/T-one remain outside the main installer.

## Inspection (no GUI or paid APIs)

- `scripts/smoke-packaged-runtime.py`: relocates the packaged files, uses a fresh
  isolated profile and minimal PATH, verifies empty defaults/local boundaries,
  actual audio helpers and frozen Discord→STT child bootstrap. Never connects to
  Discord or reads real provider credentials.
- `scripts/test-packaged-stt.py`: explicit local test using only hash-verified
  existing public model files copied to a fresh test profile and a Windows-SAPI
  generated synthetic WAV. That test WAV/model copy are never release resources.
- `scripts/audit-release-runtime.py`: scans only shipping runtime, binary bytes,
  decompressed Python archive constants and stdlib ZIP for known secret formats;
  rejects unexpected runtime data and unrecognized audio. It prints locations,
  never matching values. It cannot recognize every conceivable secret format.
- `scripts/prepare-inspector.py`: obtains pinned official 7-Zip MSI and extracts
  the archive tool through read-only MSI APIs; it does not install/execute MSI.
  Use the tool to extract NSIS as data, then compare runtime hashes and repeat
  inspection/self-tests against the actual installer payload.

NSIS is current-user x64, WebView2 downloadBootstrapper, unsigned unless an owner
certificate is explicitly configured later. Silent install does not launch NERO
unless `/R` is supplied (verified generated template). GUI install offers a
finish-page Run checkbox; manual test must occur only in a clean VM/Sandbox.

Production CSP permits local scripts/assets, narrow IPC origins and audio blobs;
no remote provider is accessed directly from WebView. Inline early startup script
is hashed by Tauri; event-handler attributes are removed. `style-src` stays
`'self'`; only `style-src-attr` permits `unsafe-inline` for existing React/SVG
style attributes. Native trusted origins include the
exact Tauri HTTP/HTTPS origin, never arbitrary HTTP hosts/ports. The existing
scheme/identifier is preserved, rather than silently moving old release storage.

See [third-party obligations](THIRD_PARTY_NOTICES.md) and
[manual installation test](../docs/INSTALLATION.md). Headless checks do not prove
WebView/cold start, microphone access, speaker output, upgrade or uninstall in a
clean Windows environment.

The follow-up [licensing/readiness packet](../docs/RELEASE_READINESS.md) provides
pinned source retrieval and a private companion, with explicit PyAV GPL/source
and Microsoft runtime blockers. `prepare-release-readiness.py` never changes the
installer and a successful hash verification does not mean release approval.

An [isolated PyAV rebuild](../docs/PYAV_LGPL_PROTOTYPE.md) now passes real frozen
audio/Whisper checks without x264/x265 files. It has not been promoted: source
closure and Microsoft redistribution gates remain, and the bounded minimal
FFmpeg compile failed. Do not treat its wheel as a complete standalone runtime.

Current production uses the [minimal audio-only source build](../docs/AUDIO_RUNTIME_BUILD.md), not the legacy full BtbN/PyPI av artifacts described in historical prototype notes. Final hashes/tests: [Windows audio release](../docs/WINDOWS_AUDIO_RELEASE.md).
