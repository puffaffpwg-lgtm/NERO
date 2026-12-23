//! Narrow proxy for optional ElevenLabs audio. WebView never receives API key.
use std::{
    io::{Read, Write},
    net::{Ipv4Addr, SocketAddrV4, TcpStream},
    time::Duration,
};

#[tauri::command]
pub async fn elevenlabs_speak(
    text: String,
    voice_id: String,
    model_id: String,
    state: tauri::State<'_, crate::backend::Backend>,
) -> Result<tauri::ipc::Response, &'static str> {
    if text.is_empty() || text.chars().count() > 600
        || voice_id.is_empty() || voice_id.len() > 80
        || !voice_id.bytes().all(|b| b.is_ascii_alphanumeric())
        || model_id.is_empty() || model_id.len() > 80
        || !model_id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        return Err("invalid_settings");
    }
    let (port, token) = {
        let guard = state.0.lock().map_err(|_| "backend_unavailable")?;
        let session = guard.as_ref().ok_or("backend_unavailable")?;
        (session.port, session.token.clone())
    };
    tauri::async_runtime::spawn_blocking(move || {
        let body = serde_json::json!({
            "text": text, "voice_id": voice_id, "model_id": model_id,
        }).to_string();
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2))
            .map_err(|_| "backend_unavailable")?;
        stream.set_read_timeout(Some(Duration::from_secs(75))).map_err(|_| "backend_unavailable")?;
        stream.set_write_timeout(Some(Duration::from_secs(3))).map_err(|_| "backend_unavailable")?;
        write!(stream, "POST /internal/elevenlabs/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len())
            .map_err(|_| "backend_unavailable")?;
        let mut raw = Vec::new();
        stream.take(4 * 1024 * 1024 + 8192).read_to_end(&mut raw)
            .map_err(|_| "backend_timeout")?;
        let split = raw.windows(4).position(|w| w == b"\r\n\r\n").ok_or("backend_protocol_error")?;
        let head = std::str::from_utf8(&raw[..split]).map_err(|_| "backend_protocol_error")?;
        let payload = &raw[split + 4..];
        if !head.starts_with("HTTP/1.1 200 ") {
            let status: serde_json::Value = serde_json::from_slice(payload)
                .map_err(|_| "backend_request_failed")?;
            return Err(match status["status"].as_str() {
                Some("key_unavailable") => "elevenlabs_key_unavailable",
                Some("invalid_key") => "elevenlabs_invalid_key",
                Some("access_denied") => "elevenlabs_access_denied",
                Some("voice_unavailable") => "elevenlabs_voice_unavailable",
                Some("model_unavailable") => "elevenlabs_model_unavailable",
                Some("output_format_unavailable") => "elevenlabs_output_format_unavailable",
                Some("text_rejected") => "elevenlabs_text_rejected",
                Some("request_rejected") => "elevenlabs_request_rejected",
                Some("provider_unavailable") => "elevenlabs_provider_unavailable",
                Some("redirect_blocked") => "elevenlabs_redirect_blocked",
                Some("rate_limited") => "elevenlabs_rate_limited",
                Some("quota_exceeded") => "elevenlabs_quota_exceeded",
                Some("invalid_settings") => "invalid_settings",
                Some("network_or_protocol_error") => "elevenlabs_network_error",
                _ => "elevenlabs_provider_error",
            });
        }
        if !head.to_ascii_lowercase().contains("content-type: audio/mpeg")
            || payload.len() < 100 || payload.len() > 4 * 1024 * 1024
        {
            return Err("backend_protocol_error");
        }
        Ok(tauri::ipc::Response::new(payload.to_vec()))
    }).await.map_err(|_| "backend_unavailable")?
}
