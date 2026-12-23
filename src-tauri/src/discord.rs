use std::{
    io::{BufRead, BufReader, Write},
    process::{Child, Stdio},
    sync::Mutex,
    sync::mpsc,
    time::Duration,
};

pub struct DiscordBot(pub Mutex<Option<Child>>);

#[derive(serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VoiceDialogueSettings {
    enabled: bool,
    timeout: u8,
    speaker_only: bool,
    repeat_cue: bool,
}

impl VoiceDialogueSettings {
    fn wire(&self) -> Result<String, &'static str> {
        if !(5..=60).contains(&self.timeout) { return Err("invalid_dialogue_timeout"); }
        Ok(format!("{},{},{},{}", u8::from(self.enabled), self.timeout,
                   u8::from(self.speaker_only), u8::from(self.repeat_cue)))
    }
}

impl Drop for DiscordBot {
    fn drop(&mut self) {
        if let Ok(mut guard) = self.0.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

#[tauri::command]
pub fn discord_bot_start(
    model_id: String,
    personality_style: String,
    voice_id: String,
    voice_model_id: String,
    activation_volume: u8,
    dialogue_settings: VoiceDialogueSettings,
    stt_mode: Option<String>,
    speech_provider: Option<String>,
    state: tauri::State<'_, DiscordBot>,
    backend: tauri::State<'_, crate::backend::Backend>,
) -> Result<&'static str, &'static str> {
    if activation_volume > 100 {
        return Err("invalid_activation_volume");
    }
    let stt_mode = stt_mode.unwrap_or_else(|| "parallel".to_owned());
    if stt_mode != "parallel" && stt_mode != "sequential" {
        return Err("invalid_stt_mode");
    }
    let speech_provider = speech_provider.unwrap_or_else(|| "resellapi".to_owned());
    if !matches!(speech_provider.as_str(), "resellapi" | "elevenlabs" | "registered" | "disabled") {
        return Err("invalid_speech_provider");
    }
    let token = crate::credentials::discord_token_read()?;
    let guard = backend.0.lock().map_err(|_| "backend_unavailable")?;
    let session = guard.as_ref().ok_or("desktop_offline")?;
    let relay_token = session.relay_token.clone();
    let port = session.port;
    drop(guard);
    // Профиль приходит из UI, поэтому его значение ограничивается белым списком:
    // в дочерний процесс не должно попасть ничего кроме известного ключа стиля.
    const STYLES: [&str; 5] = ["adaptive", "direct", "calm", "toxic", "max_toxic"];
    let style = STYLES
        .iter()
        .copied()
        .find(|known| known == &personality_style.as_str())
        .unwrap_or("adaptive");
    if voice_id.len() > 80 || voice_model_id.len() > 80
        || !voice_id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        || !voice_model_id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        return Err("invalid_voice_settings");
    }
    let mut bot = state.0.lock().map_err(|_| "bot_unavailable")?;
    if bot.is_some() {
        return Ok("running");
    }
    let mut command = crate::runtime::command(crate::runtime::Kind::Discord)?;
    command
        .env("NERO_DISCORD_TOKEN", token)
        .env("NERO_RELAY_TOKEN", relay_token)
        .env("NERO_RELAY_URL", format!("http://127.0.0.1:{port}/internal/discord/message"))
        .env("NERO_RELAY_SPEECH_URL", format!("http://127.0.0.1:{port}/internal/discord/speech"))
        .env("NERO_VOICE_ID", voice_id)
        .env("NERO_VOICE_MODEL_ID", voice_model_id)
        .env("NERO_ACTIVATION_VOLUME", activation_volume.to_string())
        .env("NERO_VOICE_DIALOGUE", dialogue_settings.wire()?)
        .env("NERO_DISCORD_STT_MODE", stt_mode)
        .env("NERO_DISCORD_SPEECH_PROVIDER", speech_provider)
        .env("NERO_MODEL_ID", model_id)
        .env("NERO_PERSONALITY_STYLE", style)
        .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
    #[cfg(windows)]
    { use std::os::windows::process::CommandExt; command.creation_flags(0x08000000); }
    let mut child = command.spawn().map_err(|_| "bot_start_failed")?;
    let stdout = child.stdout.take().ok_or("bot_start_failed")?;
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let mut reader = BufReader::new(stdout);
        let mut line = String::new();
        let _ = reader.read_line(&mut line);
        let _ = tx.send(line);
        // Keep stdout open after READY: the bot may emit fixed diagnostic
        // codes during its lifetime. Discard them, never expose credentials.
        while reader.read_line(&mut String::new()).is_ok_and(|bytes| bytes > 0) {}
    });
    match rx
        .recv_timeout(Duration::from_secs(20))
        .map(|line| line.trim().to_owned())
    {
        Ok(line) if line == "READY" => {}
        Ok(line) if line == "AUTH_FAILED" => {
            let _ = child.wait();
            return Err("discord_token_invalid");
        }
        Ok(line) if line == "MESSAGE_CONTENT_INTENT_REQUIRED" => {
            let _ = child.wait();
            return Err("message_content_intent_required");
        }
        Ok(_) | Err(_) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err("discord_start_timeout");
        }
    }
    *bot = Some(child);
    Ok("running")
}

#[tauri::command]
pub fn discord_bot_activation_volume(
    volume: u8,
    state: tauri::State<'_, DiscordBot>,
) -> Result<(), &'static str> {
    if volume > 100 {
        return Err("invalid_activation_volume");
    }
    write_bot_setting(state, &volume.to_string())
}

#[tauri::command]
pub fn discord_bot_dialogue(settings: VoiceDialogueSettings, state: tauri::State<'_, DiscordBot>) -> Result<(), &'static str> {
    write_bot_setting(state, &format!("dialogue:{}", settings.wire()?))
}

fn write_bot_setting(state: tauri::State<'_, DiscordBot>, line: &str) -> Result<(), &'static str> {
    let mut guard = state.0.lock().map_err(|_| "bot_unavailable")?;
    let Some(child) = guard.as_mut() else { return Ok(()); };
    if child.try_wait().map_err(|_| "bot_unavailable")?.is_some() {
        *guard = None;
        return Ok(());
    }
    let stdin = child.stdin.as_mut().ok_or("bot_unavailable")?;
    writeln!(stdin, "{line}").map_err(|_| "bot_unavailable")
}

#[tauri::command]
pub fn discord_bot_stop(state: tauri::State<'_, DiscordBot>) -> Result<(), &'static str> {
    if let Some(mut child) = state.0.lock().map_err(|_| "bot_unavailable")?.take() {
        let _ = child.kill();
        let _ = child.wait();
    }
    Ok(())
}

#[tauri::command]
pub fn discord_bot_status(
    state: tauri::State<'_, DiscordBot>,
) -> Result<&'static str, &'static str> {
    let mut guard = state.0.lock().map_err(|_| "bot_unavailable")?;
    if let Some(child) = guard.as_mut() {
        if child.try_wait().map_err(|_| "bot_unavailable")?.is_some() {
            *guard = None;
            return Ok("stopped");
        }
        return Ok("running");
    }
    Ok("stopped")
}
