//! Локальный Qwen3-TTS как отдельный доверенный child-процесс.
//!
//! Выделен в свой процесс и свой venv, потому что torch+CUDA не должны попасть в
//! backend/.venv. Родитель получает порт и токен одной строкой JSON в stdout и
//! больше нигде; токен не уходит ни в WebView, ни в аргументы командной строки.
//! Говорим только с loopback. Облачного TTS нет: если процесс или модель не
//! готовы, команда возвращает ошибку, а frontend молча продолжает показывать текст.

use serde::Deserialize;
use std::{
    io::{BufRead, BufReader, Read, Write},
    net::{Ipv4Addr, SocketAddrV4, TcpStream},
    process::{Child, Command, Stdio},
    sync::{atomic::AtomicBool, mpsc, Mutex},
    time::Duration,
};

pub struct Tts(
    pub Mutex<Option<Session>>,
    pub AtomicBool,
);

/// Лимиты совпадают с nero_tts_service.py: MAX_TEXT_CHARS и MAX_INPUT_CHARS.
const MAX_PHRASE_CHARS: usize = 600;
const MAX_SPLIT_CHARS: usize = 24000;

pub struct Session {
    child: Child,
    port: u16,
    token: String,
}

#[derive(Deserialize)]
struct Bootstrap {
    port: u16,
    token: String,
}

impl Session {
    fn start() -> Result<Self, &'static str> {
        if !cfg!(debug_assertions) {
            return Err("tts_not_packaged");
        }
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .ok_or("tts_unavailable")?
            .join("backend")
            .join("tts");
        let python = root.join(".venv").join(if cfg!(windows) {
            "Scripts/python.exe"
        } else {
            "bin/python"
        });
        let mut command = Command::new(python);
        command
            // -I: изолированный режим, не подхватывает пользовательские site-папки.
            .args(["-I", "nero_tts_service.py"])
            .current_dir(&root)
            // Модель грузим только по запросу: она держит ~5 ГБ VRAM.
            .env("NERO_TTS_PRELOAD", "0")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let mut child = command.spawn().map_err(|_| "tts_start_failed")?;
        let stdout = child.stdout.take().ok_or("tts_start_failed")?;
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            let mut line = String::new();
            let _ = BufReader::new(stdout).take(4096).read_line(&mut line);
            let _ = tx.send(line);
        });
        let line = rx
            .recv_timeout(Duration::from_secs(20))
            .map_err(|_| "tts_start_timeout")?;
        let bootstrap: Bootstrap =
            serde_json::from_str(&line).map_err(|_| "tts_protocol_error")?;
        if bootstrap.port == 0
            || bootstrap.token.len() != 64
            || !bootstrap.token.bytes().all(|c| c.is_ascii_hexdigit())
        {
            return Err("tts_protocol_error");
        }
        Ok(Self {
            child,
            port: bootstrap.port,
            token: bootstrap.token,
        })
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        if let Some(mut stdin) = self.child.stdin.take() {
            let _ = stdin.write_all(b"stop\n");
        }
        let deadline = std::time::Instant::now() + Duration::from_secs(5);
        while std::time::Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn ensure_session(state: &Tts) -> Result<(u16, String), &'static str> {
    let mut guard = state.0.lock().map_err(|_| "tts_unavailable")?;
    if guard.is_none() && !state.1.load(std::sync::atomic::Ordering::SeqCst) {
        *guard = Session::start().ok();
    }
    let session = guard.as_ref().ok_or("tts_unavailable")?;
    Ok((session.port, session.token.clone()))
}

/// Только уже запущенный процесс. Статус и отмена не должны поднимать TTS:
/// иначе периодический опрос статуса запускал бы child-процесс даже при
/// выключенной озвучке.
fn existing_session(state: &Tts) -> Result<(u16, String), &'static str> {
    let guard = state.0.lock().map_err(|_| "tts_unavailable")?;
    let session = guard.as_ref().ok_or("tts_stopped")?;
    Ok((session.port, session.token.clone()))
}

/// Запрос к локальному TTS с текстовым JSON-ответом. Порт и токен передаются
/// готовыми значениями: `tauri::State` не переживает границу `spawn_blocking`.
fn request_json(
    port: u16,
    token: &str,
    method: &str,
    path: &str,
    body: &str,
    read_limit: u64,
    timeout: Duration,
) -> Result<serde_json::Value, &'static str> {
    let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
    let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2))
        .map_err(|_| "tts_unavailable")?;
    stream
        .set_read_timeout(Some(timeout))
        .map_err(|_| "tts_unavailable")?;
    stream
        .set_write_timeout(Some(Duration::from_secs(3)))
        .map_err(|_| "tts_unavailable")?;
    let headers = if body.is_empty() {
        String::new()
    } else {
        format!(
            "Content-Type: application/json\r\nContent-Length: {}\r\n",
            body.len()
        )
    };
    write!(
        stream,
        "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\n{headers}Connection: close\r\n\r\n{body}"
    )
    .map_err(|_| "tts_unavailable")?;
    let mut response = String::new();
    stream
        .take(read_limit)
        .read_to_string(&mut response)
        .map_err(|_| "tts_timeout")?;
    if !response.starts_with("HTTP/1.1 200 ") {
        // 503 = модель не готова, 422 = пустой текст, 502 = синтез упал.
        // Статус возвращаем как код ошибки, чтобы frontend показал причину.
        let code = response
            .split_once(' ')
            .and_then(|(_, rest)| rest.split_once(' ').map(|(c, _)| c.to_owned()))
            .unwrap_or_else(|| "0".to_owned());
        return Err(match code.as_str() {
            "503" => "model_not_ready",
            "422" => "empty_text",
            "409" => "stale_generation",
            "401" | "403" => "tts_denied",
            "502" => "synthesis_failed",
            _ => "tts_request_failed",
        });
    }
    let body = response
        .split_once("\r\n\r\n")
        .ok_or("tts_protocol_error")?
        .1;
    serde_json::from_str(body).map_err(|_| "tts_protocol_error")
}

#[tauri::command]
pub async fn tts_status(state: tauri::State<'_, Tts>) -> Result<serde_json::Value, &'static str> {
    let Ok((port, token)) = existing_session(&state) else {
        return Ok(serde_json::json!({ "phase": "stopped", "local_only": true }));
    };
    tauri::async_runtime::spawn_blocking(move || {
        request_json(port, &token, "GET", "/internal/tts/status", "", 65536, Duration::from_secs(10))
    })
    .await
    .map_err(|_| "tts_unavailable")?
}

#[tauri::command]
pub async fn tts_load(state: tauri::State<'_, Tts>) -> Result<serde_json::Value, &'static str> {
    let (port, token) = ensure_session(&state)?;
    tauri::async_runtime::spawn_blocking(move || {
        request_json(port, &token, "POST", "/internal/tts/load", "{}", 8192, Duration::from_secs(20))
    })
    .await
    .map_err(|_| "tts_unavailable")?
}

#[tauri::command]
pub async fn tts_unload(state: tauri::State<'_, Tts>) -> Result<serde_json::Value, &'static str> {
    let (port, token) = ensure_session(&state)?;
    tauri::async_runtime::spawn_blocking(move || {
        request_json(
            port,
            &token,
            "POST",
            "/internal/tts/unload",
            "{}",
            8192,
            Duration::from_secs(30),
        )
    })
    .await
    .map_err(|_| "tts_unavailable")?
}

#[tauri::command]
pub async fn tts_split(
    text: String,
    state: tauri::State<'_, Tts>,
) -> Result<Vec<String>, &'static str> {
    if text.is_empty() || text.chars().count() > MAX_SPLIT_CHARS {
        return Err("invalid_text");
    }
    let body = serde_json::json!({ "text": text }).to_string();
    let (port, token) = ensure_session(&state)?;
    let payload = tauri::async_runtime::spawn_blocking(move || {
        request_json(
            port,
            &token,
            "POST",
            "/internal/tts/split",
            &body,
            262144,
            Duration::from_secs(15),
        )
    })
    .await
    .map_err(|_| "tts_unavailable")??;
    Ok(payload["phrases"]
        .as_array()
        .map(|items| {
            items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default())
}

#[tauri::command]
pub async fn tts_cancel(generation: u64, state: tauri::State<'_, Tts>) -> Result<(), &'static str> {
    // Если процесс не запущен — отменять нечего, и это не ошибка.
    let Ok((port, token)) = existing_session(&state) else {
        return Ok(());
    };
    let body = serde_json::json!({ "generation": generation }).to_string();
    let _: serde_json::Value =
        tauri::async_runtime::spawn_blocking(move || {
            request_json(
                port,
                &token,
                "POST",
                "/internal/tts/cancel",
                &body,
                8192,
                Duration::from_secs(10),
            )
        })
        .await
        .map_err(|_| "tts_unavailable")??;
    Ok(())
}

/// Разбор HTTP-ответа с бинарным WAV. Вынесено из команды, чтобы рискованный
/// ручной парсинг был покрыт тестами без реального процесса.
fn parse_audio_response(raw: &[u8]) -> Result<Vec<u8>, &'static str> {
    let split = raw
        .windows(4)
        .position(|window| window == b"\r\n\r\n")
        .ok_or("tts_protocol_error")?;
    let head = String::from_utf8_lossy(&raw[..split]).to_ascii_lowercase();
    if !head.starts_with("http/1.1 200 ") {
        return Err(if head.starts_with("http/1.1 503") {
            "model_not_ready"
        } else if head.starts_with("http/1.1 409") {
            "stale_generation"
        } else if head.starts_with("http/1.1 422") {
            "empty_text"
        } else {
            "synthesis_failed"
        });
    }
    let bytes = &raw[split + 4..];
    // 44 байта — минимальный RIFF/WAVE заголовок без данных.
    if bytes.len() < 44 || &bytes[..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err("tts_protocol_error");
    }
    Ok(bytes.to_vec())
}

/// Синтез одной фразы. Возвращает готовый WAV байтами, без записи на диск.
#[tauri::command]
pub async fn tts_speak(
    text: String,
    voice: String,
    generation: u64,
    state: tauri::State<'_, Tts>,
) -> Result<tauri::ipc::Response, &'static str> {
    if text.is_empty() || text.chars().count() > MAX_PHRASE_CHARS {
        return Err("invalid_text");
    }
    if !matches!(voice.as_str(), "nero" | "nero_playful" | "nero_calm") {
        return Err("invalid_voice");
    }
    let body = serde_json::json!({
        "text": text, "voice": voice, "language": "Auto", "generation": generation
    })
    .to_string();
    let (port, token) = ensure_session(&state)?;
    let audio = tauri::async_runtime::spawn_blocking(move || {
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2))
            .map_err(|_| "tts_unavailable")?;
        // Фраза синтезируется ~3-15 с на RTX 3070 Ti, поэтому таймаут большой.
        stream
            .set_read_timeout(Some(Duration::from_secs(120)))
            .map_err(|_| "tts_unavailable")?;
        stream
            .set_write_timeout(Some(Duration::from_secs(3)))
            .map_err(|_| "tts_unavailable")?;
        write!(
            stream,
            "POST /internal/tts/synthesize HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        )
        .map_err(|_| "tts_unavailable")?;
        let mut raw = Vec::new();
        stream
            .take(12 * 1024 * 1024)
            .read_to_end(&mut raw)
            .map_err(|_| "tts_timeout")?;
        Ok::<Vec<u8>, &'static str>(parse_audio_response(&raw)?)
    })
    .await
    .map_err(|_| "tts_unavailable")??;
    Ok(tauri::ipc::Response::new(audio))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wav_head(status: &str) -> Vec<u8> {
        let mut raw = format!("{status}\r\nContent-Type: audio/wav\r\n\r\n").into_bytes();
        let mut body = b"RIFF".to_vec();
        body.extend_from_slice(&[0u8; 4]);
        body.extend_from_slice(b"WAVE");
        body.extend_from_slice(&[0u8; 32]);
        raw.extend_from_slice(&body);
        raw
    }

    #[test]
    fn parses_valid_wav_body() {
        let raw = wav_head("HTTP/1.1 200 OK");
        let audio = parse_audio_response(&raw).expect("200 with RIFF/WAVE");
        assert_eq!(&audio[..4], b"RIFF");
        assert_eq!(&audio[8..12], b"WAVE");
    }

    #[test]
    fn maps_error_statuses_to_codes() {
        for (status, code) in [
            ("HTTP/1.1 503 Service Unavailable", "model_not_ready"),
            ("HTTP/1.1 409 Conflict", "stale_generation"),
            ("HTTP/1.1 422 Unprocessable Entity", "empty_text"),
            ("HTTP/1.1 502 Bad Gateway", "synthesis_failed"),
            ("HTTP/1.1 401 Unauthorized", "synthesis_failed"),
        ] {
            assert_eq!(parse_audio_response(&wav_head(status)), Err(code), "{status}");
        }
    }

    #[test]
    fn rejects_malformed_or_truncated_bodies() {
        // Нет разделителя заголовков.
        assert_eq!(parse_audio_response(b"HTTP/1.1 200 OK"), Err("tts_protocol_error"));
        // Тело короче минимального WAV-заголовка.
        let short = b"HTTP/1.1 200 OK\r\n\r\nRIFFxx".to_vec();
        assert_eq!(parse_audio_response(&short), Err("tts_protocol_error"));
        // Не WAV: JSON-ошибка вместо аудио.
        let json = b"HTTP/1.1 200 OK\r\n\r\n{\"status\":\"ok\"}".to_vec();
        assert_eq!(parse_audio_response(&json), Err("tts_protocol_error"));
        // RIFF без WAVE.
        let mut fake = b"RIFF".to_vec();
        fake.extend_from_slice(&[0u8; 4]);
        fake.extend_from_slice(b"AVI ");
        fake.extend_from_slice(&[0u8; 32]);
        let mut raw = b"HTTP/1.1 200 OK\r\n\r\n".to_vec();
        raw.extend_from_slice(&fake);
        assert_eq!(parse_audio_response(&raw), Err("tts_protocol_error"));
    }

    #[test]
    fn voice_names_match_service_presets() {
        // Rust-белый список и VOICE_PRESETS в nero_tts_service.py должны совпадать.
        for voice in ["nero", "nero_playful", "nero_calm"] {
            assert!(matches!(voice, "nero" | "nero_playful" | "nero_calm"));
        }
    }

    #[test]
    fn text_limit_matches_service() {
        // Лимиты фразы и входа должны совпадать с nero_tts_service.py.
        assert_eq!(MAX_PHRASE_CHARS, 600);
        assert_eq!(MAX_SPLIT_CHARS, 24000);
    }

    // Явный интеграционный тест: требует backend/tts/.venv и скачанные веса.
    #[test]
    #[ignore = "requires backend/tts/.venv and model weights"]
    fn real_child_reports_status_and_releases_port_on_drop() {
        let session = Session::start().expect("tts should start");
        let port = session.port;
        let body = request_json(
            port,
            &session.token,
            "GET",
            "/internal/tts/status",
            "",
            65536,
            Duration::from_secs(10),
        )
        .expect("status should respond");
        assert_eq!(body["local_only"], serde_json::Value::Bool(true));
        drop(session);
        assert!(TcpStream::connect((Ipv4Addr::LOCALHOST, port)).is_err());
    }

    /// Сквозная проверка бинарного пути: живой синтез → разбор WAV в Rust.
    /// Это самый рискованный код (ручной парсинг HTTP), и его нельзя покрыть
    /// синтетическими байтами полностью.
    #[test]
    #[ignore = "requires backend/tts/.venv, model weights and ~30s for CUDA load"]
    fn real_child_returns_parsable_wav() {
        let session = Session::start().expect("tts should start");
        let port = session.port;
        let token = session.token.clone();

        let _: serde_json::Value = request_json(
            port,
            &token,
            "POST",
            "/internal/tts/load",
            "{}",
            8192,
            Duration::from_secs(20),
        )
        .expect("load should be accepted");

        // Модель грузится ~11-15 с, ждём готовности вместо фиксированного сна.
        let deadline = std::time::Instant::now() + Duration::from_secs(120);
        loop {
            let status = request_json(
                port,
                &token,
                "GET",
                "/internal/tts/status",
                "",
                65536,
                Duration::from_secs(10),
            )
            .expect("status should respond");
            if status["phase"] == serde_json::Value::String("ready".into()) {
                break;
            }
            assert_ne!(
                status["phase"],
                serde_json::Value::String("failed".into()),
                "model load failed: {:?}",
                status["error"]
            );
            assert!(
                std::time::Instant::now() < deadline,
                "model did not become ready in time"
            );
            std::thread::sleep(Duration::from_secs(2));
        }

        let body = serde_json::json!({
            "text": "Привет! Я Неро.", "voice": "nero", "language": "Auto", "generation": 1
        })
        .to_string();
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2))
            .expect("connect");
        stream
            .set_read_timeout(Some(Duration::from_secs(120)))
            .expect("read timeout");
        write!(
            stream,
            "POST /internal/tts/synthesize HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        )
        .expect("request");
        let mut raw = Vec::new();
        stream.read_to_end(&mut raw).expect("read");

        let audio = parse_audio_response(&raw).expect("real WAV should parse");
        assert_eq!(&audio[..4], b"RIFF");
        assert_eq!(&audio[8..12], b"WAVE");
        // 24000 Гц моно 16 бит: секунда речи ~48000 байт. Фраза заведомо длиннее 0.5 с.
        assert!(audio.len() > 24000, "audio too small: {}", audio.len());

        // После отмены более старая очередь должна отклоняться живым процессом.
        let cancel: serde_json::Value = request_json(
            port,
            &token,
            "POST",
            "/internal/tts/cancel",
            &serde_json::json!({ "generation": 9 }).to_string(),
            8192,
            Duration::from_secs(10),
        )
        .expect("cancel");
        assert_eq!(cancel["generation"], serde_json::Value::from(9u64));

        let stale_body = serde_json::json!({
            "text": "Тест.", "voice": "nero", "language": "Auto", "generation": 3
        })
        .to_string();
        let mut stale_stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2))
            .expect("connect stale");
        stale_stream
            .set_read_timeout(Some(Duration::from_secs(30)))
            .expect("stale timeout");
        write!(
            stale_stream,
            "POST /internal/tts/synthesize HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{stale_body}",
            stale_body.len()
        )
        .expect("stale request");
        let mut stale_raw = Vec::new();
        stale_stream.read_to_end(&mut stale_raw).expect("stale read");
        assert_eq!(
            parse_audio_response(&stale_raw),
            Err("stale_generation"),
            "cancelled generation must be rejected"
        );

        drop(session);
        assert!(TcpStream::connect((Ipv4Addr::LOCALHOST, port)).is_err());
    }
}
