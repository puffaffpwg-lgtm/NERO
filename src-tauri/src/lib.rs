mod backend;
mod updates;
mod runtime;
mod ai;
mod credentials;
mod discord;
mod tts;
mod stt;
mod elevenlabs;
mod resellapi;
use tauri::Manager;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let started = std::time::Instant::now();
    let app = tauri::Builder::default()
        .manage(backend::Backend(
            std::sync::Mutex::new(None),
            std::sync::atomic::AtomicBool::new(false),
        ))
        .manage(discord::DiscordBot(std::sync::Mutex::new(None)))
        .manage(stt::Stt(std::sync::Mutex::new(None)))
        // TTS не грузим на старте приложения: модель держит ~5 ГБ VRAM и ~10 с
        // на загрузку. Процесс поднимается по первому запросу озвучки.
        .manage(tts::Tts(
            std::sync::Mutex::new(None),
            std::sync::atomic::AtomicBool::new(false),
        ))
        .setup(move |app| {
            runtime::initialize(app.handle())?;
            eprintln!("NERO startup: tauri_setup_ms={}", started.elapsed().as_millis());
            backend::start_backend(app.handle().clone());
            Ok(())
        })
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            updates::prepare_update,
            backend::backend_status,
            backend::stt_model_status,
            backend::stt_model_download,
            backend::backend_retry,
            ai::ai_registry_get,
            ai::ai_usage_get,
            ai::ai_usage_configure,
            ai::ai_manage,
            ai::ai_provider_key_save,
            ai::ai_provider_key_delete,
            ai::ai_speech_speak,
            backend::desktop_actions_get,
            backend::desktop_actions_permissions,
            backend::desktop_action_command,
            backend::starimg_test,
            backend::starimg_chat,
            backend::desktop_discord_link,
            backend::ollama_models,
            backend::history_get,
            backend::history_append,
            backend::history_clear,
            backend::memory_get,
            backend::memory_scopes,
            backend::memory_automatic,
            backend::memory_command,
            backend::memory_save,
            backend::memory_delete,
            backend::learning_pending,
            backend::learning_decide,
            credentials::starimg_key_save,
            credentials::starimg_key_exists,
            credentials::starimg_key_delete,
            credentials::discord_token_save,
            credentials::discord_token_exists,
            credentials::discord_token_delete,
            credentials::elevenlabs_key_save,
            credentials::elevenlabs_key_exists,
            credentials::elevenlabs_key_delete,
            credentials::resellapi_key_save,
            credentials::resellapi_key_exists,
            credentials::resellapi_key_delete,
            discord::discord_bot_start,
            discord::discord_bot_activation_volume,
            discord::discord_bot_dialogue,
            discord::discord_bot_stop,
            discord::discord_bot_status,
            tts::tts_status,
            tts::tts_load,
            tts::tts_unload,
            tts::tts_split,
            tts::tts_speak,
            tts::tts_cancel,
            stt::stt_transcribe,
            elevenlabs::elevenlabs_speak,
            resellapi::resellapi_speak
        ])
        .build(tauri::generate_context!())
        .expect("error while running tauri application");
    app.run(|handle, event| {
        if matches!(
            event,
            tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit
        ) {
            handle
                .state::<backend::Backend>()
                .1
                .store(true, std::sync::atomic::Ordering::SeqCst);
            if let Ok(mut state) = handle.state::<backend::Backend>().0.lock() {
                state.take();
            }
            if let Ok(mut bot) = handle.state::<discord::DiscordBot>().0.lock() {
                if let Some(mut child) = bot.take() {
                    let _ = child.kill();
                    let _ = child.wait();
                }
            }
            handle
                .state::<tts::Tts>()
                .1
                .store(true, std::sync::atomic::Ordering::SeqCst);
            if let Ok(mut guard) = handle.state::<tts::Tts>().0.lock() {
                guard.take();
            }
            if let Ok(mut guard) = handle.state::<stt::Stt>().0.lock() {
                guard.take();
            }
        }
    });
}
