//! Narrow bridge to the local CPU speech recognizer. No microphone/AI keys here.
use serde::Deserialize;
use std::{
    io::{BufRead, BufReader, Read, Write},
    net::{Ipv4Addr, SocketAddrV4, TcpStream},
    process::{Child, Stdio},
    sync::{mpsc, Mutex},
    time::{Duration, Instant},
};

pub struct Stt(pub Mutex<Option<Session>>);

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
        let mut cmd = crate::runtime::command(crate::runtime::Kind::Stt)?;
        cmd
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
        }
        let child = cmd.spawn().map_err(|_| "stt_start_failed")?;
        let mut session = Self { child, port: 0, token: String::new() };
        let stdout = session.child.stdout.take().ok_or("stt_start_failed")?;
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            let mut line = String::new();
            let _ = BufReader::new(stdout).take(2048).read_line(&mut line);
            let _ = tx.send(line);
        });
        let line = rx.recv_timeout(Duration::from_secs(20)).map_err(|_| "stt_start_timeout")?;
        let data: Bootstrap = serde_json::from_str(&line).map_err(|_| "stt_protocol_error")?;
        if data.port == 0 || data.token.len() != 64 || !data.token.bytes().all(|c| c.is_ascii_hexdigit()) {
            return Err("stt_protocol_error");
        }
        session.port = data.port;
        session.token = data.token;
        Ok(session)
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        if let Some(mut stdin) = self.child.stdin.take() {
            let _ = stdin.write_all(b"stop\n");
        }
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[tauri::command]
pub async fn stt_transcribe(
    audio_base64: String,
    state: tauri::State<'_, Stt>,
) -> Result<serde_json::Value, &'static str> {
    if audio_base64.len() < 100 || audio_base64.len() > 2_800_000
        || !audio_base64.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'+' || b == b'/' || b == b'=')
    {
        return Err("invalid_audio");
    }
    let (port, token) = {
        let mut guard = state.0.lock().map_err(|_| "stt_unavailable")?;
        if guard.as_mut().is_some_and(|session| session.child.try_wait().ok().flatten().is_some()) {
            guard.take();
        }
        if guard.is_none() {
            *guard = Some(Session::start()?);
        }
        let session = guard.as_ref().ok_or("stt_unavailable")?;
        (session.port, session.token.clone())
    };
    tauri::async_runtime::spawn_blocking(move || {
        let body = serde_json::json!({"audio": audio_base64, "language": "ru"}).to_string();
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(3))
            .map_err(|_| "stt_unavailable")?;
        stream.set_read_timeout(Some(Duration::from_secs(90))).map_err(|_| "stt_unavailable")?;
        stream.set_write_timeout(Some(Duration::from_secs(15))).map_err(|_| "stt_unavailable")?;
        write!(stream, "POST /transcribe HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len())
            .map_err(|_| "stt_unavailable")?;
        let mut response = String::new();
        stream.take(65536).read_to_string(&mut response).map_err(|_| "stt_timeout")?;
        if !response.starts_with("HTTP/1.1 200 ") {
            return Err("stt_request_failed");
        }
        let json = response.split_once("\r\n\r\n").ok_or("stt_protocol_error")?.1;
        let result: serde_json::Value = serde_json::from_str(json).map_err(|_| "stt_protocol_error")?;
        match result["status"].as_str() {
            Some("ok") if result["text"].as_str().is_some_and(|s| s.len() <= 8000) => Ok(result),
            Some("no_speech" | "invalid_audio" | "invalid_duration" | "model_missing" | "transcription_failed") => Ok(result),
            _ => Err("stt_protocol_error"),
        }
    }).await.map_err(|_| "stt_unavailable")?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn base64_encode(input: &[u8]) -> String {
        const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        let mut output = String::with_capacity(input.len().div_ceil(3) * 4);
        for chunk in input.chunks(3) {
            let a = chunk[0];
            let b = *chunk.get(1).unwrap_or(&0);
            let c = *chunk.get(2).unwrap_or(&0);
            output.push(TABLE[(a >> 2) as usize] as char);
            output.push(TABLE[(((a & 3) << 4) | (b >> 4)) as usize] as char);
            output.push(if chunk.len() > 1 { TABLE[(((b & 15) << 2) | (c >> 6)) as usize] as char } else { '=' });
            output.push(if chunk.len() > 2 { TABLE[(c & 63) as usize] as char } else { '=' });
        }
        output
    }

    #[test]
    #[ignore = "requires local STT venv"]
    fn local_child_bootstrap_and_cleanup() {
        let session = Session::start().expect("STT starts");
        let port = session.port;
        drop(session);
        assert!(TcpStream::connect((Ipv4Addr::LOCALHOST, port)).is_err());
    }

    #[test]
    #[ignore = "requires local STT model and generated TTS sample WAV"]
    fn local_child_transcribes_russian_wav() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent().unwrap().join("backend/tts/output/nero_first.wav");
        let audio = std::fs::read(path).expect("run backend/tts/check_tts.py first");
        let session = Session::start().expect("STT starts");
        let port = session.port;
        let body = serde_json::json!({"audio": base64_encode(&audio), "language": "ru"}).to_string();
        let mut stream = TcpStream::connect((Ipv4Addr::LOCALHOST, port)).expect("connect");
        stream.set_read_timeout(Some(Duration::from_secs(60))).unwrap();
        write!(stream, "POST /transcribe HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", session.token, body.len()).unwrap();
        let mut response = String::new();
        stream.read_to_string(&mut response).unwrap();
        assert!(response.starts_with("HTTP/1.1 200 "), "{response}");
        let payload: serde_json::Value = serde_json::from_str(response.split_once("\r\n\r\n").unwrap().1).unwrap();
        assert_eq!(payload["status"], "ok", "{payload}");
        assert!(payload["text"].as_str().unwrap().contains("Привет"), "{payload}");
        drop(session);
    }
}
