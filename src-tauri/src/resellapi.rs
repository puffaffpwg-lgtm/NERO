//! Narrow localhost proxy: only the authenticated desktop backend holds the ResellAPI key.
use std::{
    io::{Read, Write},
    net::{Ipv4Addr, SocketAddrV4, TcpStream},
    time::Duration,
};

#[tauri::command]
pub async fn resellapi_speak(
    text: String,
    voice_id: String,
    model_id: String,
    state: tauri::State<'_, crate::backend::Backend>,
) -> Result<tauri::ipc::Response, &'static str> {
    if text.is_empty() || text.chars().count() > 600
        || voice_id.is_empty() || voice_id.len() > 80
        || model_id.is_empty() || model_id.len() > 80
        || !voice_id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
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
        stream.set_read_timeout(Some(Duration::from_secs(145))).map_err(|_| "backend_timeout")?;
        stream.set_write_timeout(Some(Duration::from_secs(3))).map_err(|_| "backend_unavailable")?;
        write!(stream, "POST /internal/resellapi/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len())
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
                Some("key_unavailable") => "resellapi_key_unavailable",
                Some("invalid_key") => "resellapi_invalid_key",
                Some("quota_exceeded") => "resellapi_quota_exceeded",
                Some("access_denied") => "resellapi_access_denied",
                Some("voice_unavailable") => "resellapi_voice_unavailable",
                Some("invalid_settings") => "resellapi_invalid_settings",
                Some("rate_limited") => "resellapi_rate_limited",
                Some("job_conflict") => "resellapi_job_conflict",
                Some("job_failed") => "resellapi_job_failed",
                Some("job_timeout") => "resellapi_job_timeout",
                Some("provider_unavailable") => "resellapi_provider_unavailable",
                Some("redirect_blocked") => "resellapi_redirect_blocked",
                Some("network_error") => "resellapi_network_error",
                Some("unsafe_audio_url") => "resellapi_unsafe_audio_url",
                Some("invalid_audio") | Some("audio_too_large") => "resellapi_invalid_audio",
                _ => "resellapi_provider_error",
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
