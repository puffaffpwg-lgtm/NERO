# NERO 0.1.1-alpha.2

- Fix Discord voice playback with the bundled minimal FFmpeg by using explicit stdin pipe input.
- Fix /nero testtone using a synthetic in-memory tone, without cloud TTS or lavfi.
- Preserve existing settings and signed update support.

34 focused Discord/audio tests passed, including MP3 and WAV conversion through the exact Alpha.1 FFmpeg. Live Discord and real signed upgrade acceptance remain to be tested. This is an Alpha prerelease; Windows Authenticode remains unsigned.

# NERO 0.1.1-alpha.1

- Add ResellAPI ElevenLabs jobs as a selectable TTS protocol for clean Desktop/Discord profiles. Existing settings remain intact.
- Add official signed in-app updater: explicit check/install, notes, progress/errors, mandatory signed version and downgrade protection.
- Stop Discord after speech before updating; Desktop refuses active/pending replies. Services stop only after verified download. User data is preserved.

Updater signature is provided; Windows Authenticode remains unsigned. Published 0.1.0 needs one manual install to gain the updater. Live Discord, final GUI and real signed upgrade/data-preservation acceptance are not confirmed by offline mocks. Alpha channel manifest is prepared locally only.

Initial 0.1.0-alpha public snapshot remains in Git history.
