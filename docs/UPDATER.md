# Signed Alpha updates (not published)

Official Rust and JS updater pinned to 2.14.1 (MIT OR Apache-2.0).
Exact dependency declarations: packaging/updater-dependencies.json; Cargo.lock
and package-lock.json pin resolution. Regenerate bundled notices when building.
No third-party component is relicensed by NERO MIT. New notices/source closure
must be refreshed for the next installer before publication.

## User flow

Settings -> Updates NERO -> Check -> review version/notes -> Update.
Check is manual. HTTPS channel is fixed to
https://raw.githubusercontent.com/puffaffpwg-lgtm/NERO/updates/alpha.json .
This is a dedicated channel branch, not GitHub latest (which excludes prerelease).
It has not been published: 404 is a visible recoverable check error.

Stop Discord through its existing control after playback completes first. The
updater conservatively refuses any running bot because cross-process speech
telemetry is unavailable; it never kills active Discord speech. Desktop refuses
an in-flight answer, pending/playing audio or queued voice command. Local wake
capture stops. Checks repeat after download. The official plugin verifies the
signature and signed version BEFORE stopping services. Backend/TTS/STT use their
existing Drop cleanup; Discord stop is idempotent. NSIS launches and restarts NERO.
No AppData, SQLite or Credential Manager deletion/migration is introduced.
Installer failure after service shutdown requires restarting NERO.

## Signing and release (owner only)

The production public key is embedded in tauri.conf.json from the owner's .pub.
No private key or password is included. Keep the matching private key and backup
outside the repository and distribution. The owner supplies signing secrets to
his build shell/CI only (never commit .env or log environment contents):

- TAURI_SIGNING_PRIVATE_KEY: path/content supplied by the owner.
- TAURI_SIGNING_PRIVATE_KEY_PASSWORD: supplied privately by the owner.
- Run the existing release:windows build. createUpdaterArtifacts is enabled.
- Increment package/Cargo/Tauri versions together before release, e.g.
  0.1.1-alpha.1, then 0.1.1-alpha.2. No same-version or downgrade updates.
- Tauri build binds signatures to app version automatically. Manual signing must
  use `tauri signer sign --app-version <exact-version>`.
- Publish the installer and its signature only after validation. Generate a static
  JSON with `version`, `notes`, `pub_date`, and `platforms.windows-x86_64` containing
  `signature` (full generated .sig contents) and `url` pointing to HTTPS GitHub
  Release asset for that exact version tag. Never announce a different version.
- Upload artifacts first, verify public bytes/signature, update alpha.json last.
  requireSignedVersion=true and allowDowngrades=false remain mandatory.

This is updater signing, separate from Windows Authenticode. No key generation,
production signing, manifest publication or release replacement was performed.
The current installed 0.1.0 lacks updater: ONE manual install of the new updater-
enabled build is necessary. Subsequent versions can update from the button.

## Acceptance on an isolated Windows profile

1. Install updater-enabled A; create dummy memory/history/provider configuration
   (no paid API), restart and record DB/settings preservation.
2. Offer signed higher-version B through a test HTTPS manifest using an isolated
   test build/public key, never the production key. Check notes/progress/errors.
3. Test missing channel, timeout, invalid signature, manifest/signed-version
   mismatch, older/equal version: no installation or service shutdown.
4. Desktop playing/queued speech or in-flight reply -> refuse. Running Discord
   -> refuse until owner stops after playback. Confirm no interrupted TTS.
5. Install B: child processes terminate, installer runs, NERO restarts; dummy DB,
   history, settings and credential entry remain. Verify second update B->C.
6. Cancel/fail installer; verify restart recovers services and existing data.

Live update/installer, invalid-signature runtime and GUI acceptance are pending;
compilation and offline regressions do not prove these flows.
Official reference: https://v2.tauri.app/plugin/updater/ .

## Prepared local candidate 0.2.0-alpha.1

From the project directory in interactive PowerShell 7:

```powershell
pwsh -NoProfile -File .\scripts\build-signed-release.ps1
```

The script prompts securely (no literal password in history), supplies signing
variables only to the build child process, clears its environment map/BSTR in
finally, and never opens/copies the private key. Do not enable transcripts/debug
logging. A password necessarily exists briefly in child process memory.
The existing release:windows pipeline rebuilds public UI, freezes backend/STT,
regenerates Rust/Python/JS notices (including updater), then builds signed NSIS
update artifacts. Runtime resources remain an explicit runtime/ bundle, not the
project/key directory. The owner built this candidate with updater signing; publication remains pending.

Expected installer and detached signature:
`src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis/NERO_0.2.0-alpha.1_x64-setup.exe`
and the adjacent `.exe.sig`. Confirm actual output names in the build log.
Do not publish until artifact/notice/source closure scans and upgrade acceptance
are repeated for these newly built binaries. No secrets belong in the manifest.
