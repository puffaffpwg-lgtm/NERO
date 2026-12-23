use tauri::Manager;

// No user files or credentials are touched. Running Discord must be explicitly
// stopped by its owner first: its playback state is not exposed to this process.
#[tauri::command]
pub fn prepare_update(app: tauri::AppHandle) -> Result<(), &'static str> {
    if crate::discord::discord_bot_status(app.state())? == "running" {
        return Err("Сначала остановите Discord-бота после завершения озвучки");
    }
    crate::discord::discord_bot_stop(app.state())?;
    app.state::<crate::backend::Backend>().1.store(true, std::sync::atomic::Ordering::SeqCst);
    app.state::<crate::tts::Tts>().1.store(true, std::sync::atomic::Ordering::SeqCst);
    app.state::<crate::backend::Backend>().0.lock().map_err(|_| "backend_unavailable")?.take();
    app.state::<crate::tts::Tts>().0.lock().map_err(|_| "tts_unavailable")?.take();
    app.state::<crate::stt::Stt>().0.lock().map_err(|_| "stt_unavailable")?.take();
    Ok(())
}
