# NERO Alpha V1

Windows AI companion with Desktop and Discord Text/Voice, local Faster-Whisper Small CPU INT8, configurable LLM/TTS providers, personal memory and permission-controlled Desktop actions.

## Install

Use the unsigned Windows x64 NSIS installer from the [v0.1.1-alpha.2 prerelease](https://github.com/puffaffpwg-lgtm/NERO/releases/tag/v0.1.1-alpha.2). Verify SHA256SUMS.txt. Windows 10/11 and WebView2 are required; the installer can obtain WebView2. Python/Node are not required for installed use. Whisper Small is an explicit optional download (~486 MB), with local speech processing. First launch has no private keys, accounts, voice/model selections, history or memory. Add your own providers and give cloud/memory consent explicitly. No hidden fallback.

See [installation](docs/INSTALLATION.md), [providers](docs/AI_PROVIDERS.md) and [manual acceptance](docs/ALPHA_ACCEPTANCE_CHECKLIST.md). Alpha is unsigned; final live Discord, cloud TTS/LLM, microphone permissions and upgrade/uninstall remain manual checks. Headless checks do not prove live service operation. KWS/T-one/3D are not production features.

## Build

Use Node/npm, Rust, licensed MSVC/Windows SDK and Python 3.12. Run npm.cmd ci, prepare pinned audio dependencies following [audio build instructions](docs/AUDIO_RUNTIME_BUILD.md), including scripts/build-discord-opus.ps1, then py -3.12 scripts/prepare-release.py --fetch and npm.cmd run release:windows. Release preparation never bundles a working profile or downloaded speech models. Exact corresponding upstream sources and build recipes accompany the release in NERO_0.1.1-alpha.2_sources.zip. Compiler output hashes require review when rebuilding with a different environment.

## License

Author code: [MIT](LICENSE), Copyright (c) 2026 PUFF. Third-party components retain their own licenses; see [notices](packaging/THIRD_PARTY_NOTICES.md) and the installer runtime/licenses directory. LGPL shared libraries may be replaced with compatible builds; corresponding sources and build flags are supplied separately. No warranty of fitness or legal advice.

Offline checks from a fresh checkout: run node scripts/ensure-activation-sound.mjs before backend voice tests (generated WAV is ignored), then run pytest with PYTHONPATH=backend and node --test tests/*.test.mjs. No user recordings are required.
