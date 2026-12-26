# NERO 0.2.0-alpha.1

Windows AI companion: Desktop/Discord text and voice, local Whisper Small CPU INT8, configurable LLM/TTS providers and scoped memory/history by consent.

Local publication candidate; no release upload has been performed. See [release notes and limitations](docs/RELEASE_0_2_0_ALPHA_1.md), [installation](docs/INSTALLATION.md), [providers](docs/AI_PROVIDERS.md), [Router](docs/SMART_ROUTER.md) and [usage/billing](docs/USAGE_BILLING_API.md). Router is opt-in and heuristic; savings are not guaranteed. Semantic retrieval is not included. Usage is marked exact/estimated/unknown, not an authoritative external balance.

Windows x64 and WebView2 are required; NSIS is per-user. Python/Node are not required for installed use. Whisper Small is an explicit separate download (~486 MB). First launch contains no private keys, provider selections, history or memory. No hidden fallback. Updater signatures are separate from Windows Authenticode. Owner upgrade acceptance is pending.

## Build

Use Node/npm, Rust, licensed MSVC/Windows SDK and Python 3.12. Run `npm.cmd ci`, prepare pinned audio dependencies following [audio build instructions](docs/AUDIO_RUNTIME_BUILD.md), then `py -3.12 scripts/prepare-release.py --fetch`. Owner signing uses `powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\build-signed-release.ps1` in an interactive console without transcripts/debug logging. See [packaging](packaging/README.md) and [updater](docs/UPDATER.md). Never include signing keys, profiles or downloaded models in release resources. Unsigned preparation: `npm.cmd run build:release`.

Offline source checks: generate the deterministic cue with `node scripts/ensure-activation-sound.mjs`; use pytest with PYTHONPATH=backend and `node --test tests/*.test.mjs`. No user recordings are required.

## License

Author code: [MIT](LICENSE), Copyright (c) 2026 PUFF. Third-party components retain their licenses: [notices](packaging/THIRD_PARTY_NOTICES.md) and installer runtime/licenses. `NERO_0.2.0-alpha.1_sources.zip` supplies corresponding upstream sources/build recipes/notices; `NERO_0.2.0-alpha.1_public-source.zip` supplies NERO source. LGPL shared libraries may be replaced with compatible builds. No legal certification or warranty of fitness is claimed.
