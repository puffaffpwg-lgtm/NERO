//! Fixed packaged runtimes. No user supplied executable, shell or dev fallback.
use std::{path::PathBuf, process::Command, sync::OnceLock};
use tauri::Manager;

static RESOURCE_ROOT: OnceLock<PathBuf> = OnceLock::new();
pub enum Kind { Backend, Discord, Stt }

pub fn initialize(handle: &tauri::AppHandle) -> Result<(), Box<dyn std::error::Error>> {
    let _ = RESOURCE_ROOT.set(handle.path().resource_dir()?);
    Ok(())
}

pub fn command(kind: Kind) -> Result<Command, &'static str> {
    #[cfg(debug_assertions)]
    {
        let backend = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).parent().ok_or("runtime_unavailable")?.join("backend");
        let root = if matches!(kind, Kind::Stt) { backend.join("stt") } else { backend };
        let mut command = Command::new(root.join(if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" }));
        match kind {
            Kind::Stt => { command.args(["-I", "nero_stt_service.py"]); }
            Kind::Backend => { command.args(["-I", "-c", "import sys; sys.path.insert(0,'.'); from nero_backend.desktop import main; raise SystemExit(main())"]); }
            Kind::Discord => { command.args(["-I", "-c", "import sys; sys.path.insert(0,'.'); from nero_backend.discord_bot import main; raise SystemExit(main())"]); }
        }
        command.current_dir(root);
        Ok(command)
    }
    #[cfg(not(debug_assertions))]
    {
        let root = RESOURCE_ROOT.get().ok_or("runtime_unavailable")?;
        let (directory, binary, argument) = match kind {
            Kind::Stt => ("stt", "nero-stt.exe", "--stt"),
            Kind::Backend => ("backend", "nero-backend.exe", "--backend"),
            Kind::Discord => ("backend", "nero-backend.exe", "--discord-bot"),
        };
        let executable = root.join("runtime").join(directory).join(binary);
        if !executable.is_file() { return Err("runtime_missing"); }
        let mut command = Command::new(&executable);
        command.arg(argument).current_dir(executable.parent().ok_or("runtime_missing")?)
            .env("PYINSTALLER_RESET_ENVIRONMENT", "1");
        Ok(command)
    }
}
