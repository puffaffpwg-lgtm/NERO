# Third-party redistribution notices

NERO author code is MIT, Copyright (c) 2026 PUFF. Third-party components retain their licenses. Generated runtime/licenses contains exact Python/Rust/JS texts and inventory. No legal certification is claimed.

- CPython 3.12.16: PSF and bundled notices; locally built with MSVC. PyInstaller 6.22.3: GPL with bootloader exception, hooks Apache-2.0.
- Production FFmpeg is the pinned minimal audio-only LGPL v2.1-or-later shared build; PyAV 15.1.0 wrapper BSD-3-Clause is rebuilt against it. Legacy x264/x265/full vendor builds are excluded. Opus 1.5.2 retains BSD notices and patent references.
- voice-recv-dave/davey MIT and transitive notices remain included. No DAVE cryptographic implementation is changed by release packaging.
- Faster-Whisper/CTranslate2 MIT, tokenizers Apache-2.0; NumPy/PyNaCl/ONNX Runtime and their shipped components retain their distribution notices. Required VAD library assets remain; Whisper/Qwen/experimental weights are not bundled.
- Tauri updater Rust/JS 2.14.1 is MIT OR Apache-2.0; exact declarations are in updater-dependencies.json and resolved locks. Crates without standalone license texts retain published Cargo declarations in the inventory, marked as declarations.
- Microsoft runtime DLLs are pinned to official redist sources. Applicable Visual Studio/SDK redistribution terms remain the owner's responsibility. Windows/WebView2 terms apply to their runtimes.

The companion supplies 234 pinned source archives, build recipes and notices. LGPL shared libraries may be replaced with compatible builds. [Audio build](../docs/AUDIO_RUNTIME_BUILD.md), [packaging](README.md), [candidate verification/limits](../docs/RELEASE_0_2_0_ALPHA_1.md). Rebuilding requires review of newly produced binaries and obligations.
