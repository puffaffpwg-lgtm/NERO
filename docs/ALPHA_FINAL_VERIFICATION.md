# Alpha V1: final Opus replacement

The legacy discord.py Opus DLL is replaced at packaging time with the unmodified
official Opus 1.5.2 source build. The x64 DLL keeps discord.py's expected filename
`discord/bin/libopus-0.x64.dll`; other legacy Opus DLLs are excluded. Application
voice routing and providers are unchanged. The source archive hash, resulting DLL
hash and destination are recorded in `packaging/audio-runtime.json`.

Replay: prepare the pinned archive in the audio build instructions, then run
`powershell -File scripts/build-discord-opus.ps1`, review the resulting DLL hash,
and build the backend with `scripts/build-runtimes.py --kind backend`.
No source patches are applied. Shared Release CMake build uses MSVC, two build
jobs, no programs/tests/DNN. Source companion contains the exact archive,
COPYING/patent references, build scripts and the source closure manifest.

## Microsoft provenance

Installed toolchain: Visual Studio Community 2026 18.13.2, installation
18.13.12514.329, `isPrerelease=false`; MSVC 14.52.37025 / compiler 19.52.37032,
Windows SDK 10.0.28000.0. Runtime pins record unchanged official VS CRT files;
the NumPy hashed MSVCP DLL matches the signed Microsoft 14.40.33810 redist CAB.
UCRT/API sets are supplied by Windows 10/11, not copied from the build machine.

- [VS 2026 redistribution list](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution)
- [Community 2026 terms](https://visualstudio.microsoft.com/license-terms/vs2026-ga-community/)
- [VC redistribution guidance](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)
- [Windows SDK](https://learn.microsoft.com/en-us/windows/apps/windows-sdk/)

The official Community terms DOCX was retrieved with SHA256
`02ac07637f4a513a807cd3721c7620433fc483bc049d25784b0c10c54b05e1fb`.
PUFF explicitly confirmed permitted individual/organizational Community use and
compliance with redistribution terms in this session. No agreement was accepted
on the user's behalf. This records evidence and confirmation, not a legal warranty.

## Acceptance boundary

The previous candidate was installed by the owner under a new Windows account:
empty personal configuration/history/memory and fast startup were confirmed.
The final Opus replacement requires the headless extracted-installer checks
recorded in DEV_STATE. Live Discord/cloud providers, microphone permissions,
upgrade/uninstall and this final candidate's interactive first launch remain
manual acceptance items. No live credentials, paid API calls or host GUI launch
are used for automated verification.
