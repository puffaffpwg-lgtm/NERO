# Third-party redistribution notes — private Alpha candidate

Release assembly writes the actual dependency inventory and license texts into
`runtime/licenses/`. It records Python distribution names/versions, Windows Rust
dependency metadata, and the six frontend/build-runtime packages used by the UI.
It does not relicense third-party components or certify public redistribution.
NERO author code is MIT, Copyright (c) 2026 PUFF, explicitly approved by the owner;
see the separate root LICENSE. Existing binary candidates are not silently rebuilt.

Follow-up evidence, exact source manifests, collected notice texts and unresolved
gates: [release readiness](../docs/RELEASE_READINESS.md). These are a separate
private companion; the existing installer has not been silently modified.

- CPython **3.12.16** is built from the SHA-256 verified official source under the
  PSF license; `PCbuild/amd64/LICENSE.txt` supplies its runtime notices. This is a
  local MSVC v145 build, not a Python.org Windows binary. Official source pins
  bring OpenSSL 3.0.16 and SQLite 3.49.1; this is not a claim that every bundled
  dependency has received a fresh vulnerability audit.
- PyInstaller **6.22.3**: GPL-2.0-or-later with its explicit bootloader exception;
  runtime hooks use Apache-2.0. Its complete COPYING text is included.
- Standalone FFmpeg: pinned **8.1.4-43-gfc652537fd, LGPL-shared** build from the
  upstream FFmpeg-Builds release. The imageio wheel's GPL executable is excluded.
  The selected archive's LGPL-v3 text is included; shared DLLs remain replaceable.
- PyAV **15.1.0** wrapper is BSD-3-Clause. Its native DLLs report **LGPL v3+**,
  but actual x264/x265 DLLs and enable flags are present. Its pinned upstream
  configure patch removes these from the GPL-check list. Absence of enable-gpl
  is therefore not evidence of an LGPL-only grant. Public redistribution is
  blocked pending a controlled compatible rebuild or reviewed licensing path,
  plus complete corresponding sources/dependencies. Wrapper BSD is insufficient.
- Existing voice-recv-dave and davey Python wrapper: MIT. No DAVE cryptographic
  implementation is changed by packaging. Native transitive component notices
  require final review in addition to the Python wrapper's declared license.
- Faster-Whisper and Whisper model conversion: MIT; CTranslate2: MIT; tokenizers:
  Apache-2.0. Missing wheel license files are fetched only from pinned upstream
  tags and checked against `license-sources.json`.
- NumPy/PyNaCl/ONNX Runtime and their shipped native dependency notices are
  collected from installed distribution license files. Small library assets
  (including the existing faster-whisper VAD ONNX asset) may remain part of the
  runtime; Whisper Small weights, Qwen and experimental models are not bundled.
- Rust crates with no published standalone license file retain their published
  Cargo license/author declarations in the inventory. These declarations are
  marked as such, not represented as full upstream copyright notices.
- MSVC/UCRT redistributable DLLs are build/runtime components covered by the
  relevant Microsoft redistribution terms; Windows/WebView2 licenses apply to
  their own runtime/installers. No Windows/system runtime installer is executed
  on the development host by NERO's build scripts.

Before public GitHub/installer publication: review the generated inventory,
complete native corresponding-source/attribution obligations and verify
clean-Windows installation. The local unsigned installer is
an internal test candidate, not an assertion of public release readiness.

Current audio-only candidate: FFmpeg LGPL-2.1-or-later with static Opus 1.5.2, rebuilt PyAV 15.1.0 and MIT delvewheel bootstrap; no old PyAV vendor build or x264/x265 is shipped. Complete source companion/build instructions are supplied beside the local installer. Microsoft runtime hashes are from official redist sources; applicable VS/SDK terms remain the owner responsibility. This supersedes legacy audio-build warnings above without claiming legal certification.
