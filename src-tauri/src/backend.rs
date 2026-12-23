//! Development-only Python child. Credentials never cross the WebView boundary.
use serde::Deserialize;
use tauri::Manager;
use std::{
    io::{BufRead, BufReader, Read, Write},
    net::{Ipv4Addr, SocketAddrV4, TcpStream},
    process::{Child, Stdio},
    sync::{Mutex, mpsc},
    time::{Duration, Instant},
};

pub struct Backend(
    pub Mutex<Option<Session>>,
    pub std::sync::atomic::AtomicBool,
);

static STARTING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
static START_ERROR: Mutex<Option<&'static str>> = Mutex::new(None);

pub(crate) fn start_backend(handle: tauri::AppHandle) {
    use std::sync::atomic::Ordering;
    if STARTING.compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst).is_err() { return; }
    if let Ok(mut error) = START_ERROR.lock() { *error = None; }
    std::thread::spawn(move || {
        struct StartingGuard;
        impl Drop for StartingGuard { fn drop(&mut self) { STARTING.store(false, Ordering::SeqCst); } }
        let _starting = StartingGuard;
        let started = Instant::now();
        let backend = handle.state::<Backend>();
        if let Ok(mut state) = backend.0.lock() {
            if state.as_mut().is_some_and(|session| session.ready().is_ok()) { return; }
            state.take();
        }
        match Session::start() {
            Ok(session) => {
                if let Ok(mut state) = backend.0.lock() {
                    if !backend.1.load(Ordering::SeqCst) { *state = Some(session); }
                }
                eprintln!("NERO startup: backend_ready_ms={}", started.elapsed().as_millis());
            }
            Err(code) => {
                if let Ok(mut error) = START_ERROR.lock() { *error = Some(code); }
                eprintln!("NERO startup: {code}");
            }
        }
    });
}

#[tauri::command]
pub fn backend_retry(window: tauri::WebviewWindow, handle: tauri::AppHandle) -> Result<(), &'static str> {
    verify_action_window(&window)?;
    start_backend(handle);
    Ok(())
}

/// A read timeout alone restarts on every byte; enforce an overall deadline too.
pub(crate) fn read_bounded(stream: &mut TcpStream, limit: usize, budget: Duration) -> Result<Vec<u8>, &'static str> {
    let deadline = Instant::now() + budget;
    let mut result = Vec::new();
    let mut chunk = [0_u8; 16384];
    loop {
        let remaining = deadline.checked_duration_since(Instant::now()).ok_or("backend_timeout")?;
        stream.set_read_timeout(Some(remaining)).map_err(|_| "backend_unavailable")?;
        let count = stream.read(&mut chunk).map_err(|_| "backend_timeout")?;
        if count == 0 { return Ok(result); }
        if result.len() + count > limit { return Err("backend_response_too_large"); }
        result.extend_from_slice(&chunk[..count]);
    }
}

pub struct Session {
    pub(crate) child: Child,
    pub(crate) port: u16,
    pub(crate) token: String,
    pub(crate) relay_token: String,
}

#[derive(Deserialize)]
struct Bootstrap {
    port: u16,
    token: String,
    relay_token: String,
}

impl Session {
    pub fn start() -> Result<Self, &'static str> {
        let mut command = crate::runtime::command(crate::runtime::Kind::Backend)?;
        command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let child = command.spawn().map_err(|_| "backend_start_failed")?;
        // Own the child with the cleanup guard before any fallible operation.
        let mut session = Self {
            child,
            port: 0,
            token: String::new(),
            relay_token: String::new(),
        };
        let stdout = session.child.stdout.take().ok_or("backend_start_failed")?;
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            let mut line = String::new();
            let _ = BufReader::new(stdout).take(2048).read_line(&mut line);
            let _ = tx.send(line);
        });
        let line = rx
            .recv_timeout(Duration::from_secs(15))
            .map_err(|_| "backend_start_timeout")?;
        let bootstrap: Bootstrap =
            serde_json::from_str(&line).map_err(|_| "backend_protocol_error")?;
        if bootstrap.port == 0
            || bootstrap.token.len() != 64
            || bootstrap.relay_token.len() != 64
            || !bootstrap.token.bytes().all(|c| c.is_ascii_hexdigit())
        {
            return Err("backend_protocol_error");
        }
        session.port = bootstrap.port;
        session.token = bootstrap.token;
        session.relay_token = bootstrap.relay_token;
        session.ready()?;
        Ok(session)
    }

    pub fn ready(&mut self) -> Result<(), &'static str> {
        if self
            .child
            .try_wait()
            .map_err(|_| "backend_unavailable")?
            .is_some()
        {
            return Err("backend_stopped");
        }
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, self.port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2))
            .map_err(|_| "backend_unavailable")?;
        stream
            .set_read_timeout(Some(Duration::from_secs(2)))
            .map_err(|_| "backend_unavailable")?;
        stream
            .set_write_timeout(Some(Duration::from_secs(2)))
            .map_err(|_| "backend_unavailable")?;
        write!(stream, "GET /ready HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nAuthorization: Bearer {}\r\nConnection: close\r\n\r\n", self.port, self.token)
            .map_err(|_| "backend_unavailable")?;
        let mut response = String::new();
        stream
            .take(8192)
            .read_to_string(&mut response)
            .map_err(|_| "backend_unavailable")?;
        if !response.starts_with("HTTP/1.1 200 ") {
            return Err("backend_not_ready");
        }
        let body = response
            .split_once("\r\n\r\n")
            .ok_or("backend_protocol_error")?
            .1;
        let payload: serde_json::Value =
            serde_json::from_str(body).map_err(|_| "backend_protocol_error")?;
        if payload["service"] != "nero-backend" || payload["status"] != "ready" {
            return Err("backend_not_ready");
        }
        Ok(())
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
pub async fn starimg_test(
    model_id: String,
    state: tauri::State<'_, Backend>,
) -> Result<String, &'static str> {
    if model_id.is_empty() || model_id.len() > 200 || !model_id.is_ascii() {
        return Err("invalid_model");
    }
    let (port, token) = {
        let guard = state.0.lock().map_err(|_| "backend_unavailable")?;
        let session = guard.as_ref().ok_or("backend_unavailable")?;
        (session.port, session.token.clone())
    };
    tauri::async_runtime::spawn_blocking(move || {
        let body = serde_json::json!({"model_id": model_id}).to_string();
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2)).map_err(|_| "backend_unavailable")?;
        stream.set_read_timeout(Some(Duration::from_secs(25))).map_err(|_| "backend_unavailable")?;
        stream.set_write_timeout(Some(Duration::from_secs(2))).map_err(|_| "backend_unavailable")?;
        write!(stream, "POST /internal/provider/test HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).map_err(|_| "backend_unavailable")?;
        let mut response = String::new();
        stream.take(8192).read_to_string(&mut response).map_err(|_| "backend_timeout")?;
        if !response.starts_with("HTTP/1.1 200 ") { return Err("backend_request_failed"); }
        let body = response.split_once("\r\n\r\n").ok_or("backend_protocol_error")?.1;
        let payload: serde_json::Value = serde_json::from_str(body).map_err(|_| "backend_protocol_error")?;
        let status = payload["status"].as_str().ok_or("backend_protocol_error")?;
        match status {
            "connected" | "invalid_model" | "key_unavailable" | "invalid_key" | "access_denied" |
            "model_unavailable" | "rate_limited" | "provider_error" | "network_or_protocol_error" => Ok(status.to_owned()),
            _ => Err("backend_protocol_error"),
        }
    }).await.map_err(|_| "backend_unavailable")?
}

#[tauri::command]
pub fn backend_status(state: tauri::State<'_, Backend>) -> Result<&'static str, &'static str> {
    let mut guard = state.0.lock().map_err(|_| "backend_unavailable")?;
    let session = guard.as_mut().ok_or_else(|| START_ERROR.lock().ok().and_then(|error| *error).unwrap_or("backend_starting"))?;
    session.ready()?;
    Ok("ready")
}

#[tauri::command]
pub async fn stt_model_status(window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<serde_json::Value, &'static str> {
    verify_action_window(&window)?;
    request_backend("GET", "/internal/stt/model", String::new(), state).await
}

#[tauri::command]
pub async fn stt_model_download(confirmed: bool, window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<serde_json::Value, &'static str> {
    verify_action_window(&window)?;
    request_backend("POST", "/internal/stt/model", serde_json::json!({"confirmed":confirmed}).to_string(), state).await
}

#[tauri::command]
pub async fn starimg_chat(
    model_id: String,
    provider: String,
    messages: Vec<ChatMessage>,
    state: tauri::State<'_, Backend>,
) -> Result<serde_json::Value, &'static str> {
    if provider != "starimg" && provider != "ollama" && provider != "registered" {
        return Err("invalid_provider");
    }
    if model_id.is_empty()
        || model_id.len() > 200
        || !model_id.is_ascii()
        || messages.is_empty()
        || messages.len() > 20
        || messages.iter().any(|m| {
            !matches!(m.role.as_str(), "system" | "user" | "assistant")
                || m.content.is_empty()
                || m.content.chars().count() > 8000
        })
        || messages
            .iter()
            .map(|m| m.content.chars().count())
            .sum::<usize>()
            > 32000
    {
        return Err("invalid_request");
    }
    let (port, token) = {
        let guard = state.0.lock().map_err(|_| "backend_unavailable")?;
        let session = guard.as_ref().ok_or("backend_unavailable")?;
        (session.port, session.token.clone())
    };
    tauri::async_runtime::spawn_blocking(move || {
        let body = serde_json::json!({"provider": provider, "model_id": model_id, "messages": messages}).to_string();
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2)).map_err(|_| "backend_unavailable")?;
        stream.set_read_timeout(Some(Duration::from_secs(150))).map_err(|_| "backend_unavailable")?;
        stream.set_write_timeout(Some(Duration::from_secs(3))).map_err(|_| "backend_unavailable")?;
        write!(stream, "POST /internal/provider/chat HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).map_err(|_| "backend_unavailable")?;
        let response = String::from_utf8(read_bounded(&mut stream, 524288, Duration::from_secs(150))?).map_err(|_| "backend_protocol_error")?;
        if !response.starts_with("HTTP/1.1 200 ") { return Err("backend_request_failed"); }
        let body = response.split_once("\r\n\r\n").ok_or("backend_protocol_error")?.1;
        let payload: serde_json::Value = serde_json::from_str(body).map_err(|_| "backend_protocol_error")?;
        if payload["status"] == "ok" {
            let text = payload["text"].as_str().ok_or("backend_protocol_error")?;
            if text.chars().count() > 32000 { return Err("backend_protocol_error"); }
            return Ok(serde_json::json!({"status": "ok", "text": text}));
        }
        match payload["status"].as_str() {
            Some(code @ ("ollama_unavailable" | "ollama_timeout" | "local_model_required" | "invalid_model" | "message_too_large" | "key_unavailable" | "invalid_key" | "access_denied" | "model_unavailable" | "rate_limited" | "provider_error" | "network_or_protocol_error" | "route_not_configured" | "route_consent_required" | "network_consent_required" | "configuration_changed" | "provider_missing" | "unsupported" | "invalid_response" | "invalid_stream" | "timeout" | "network_error" | "quota_exceeded" | "unexpected_tool_call" | "credential_host_mismatch" | "unsafe_destination" | "endpoint_or_model_unavailable" | "redirect_denied" | "response_too_large")) => Ok(serde_json::json!({"status": code})),
            _ => Err("backend_protocol_error"),
        }
    }).await.map_err(|_| "backend_unavailable")?
}

#[tauri::command]
pub async fn ollama_models(
    state: tauri::State<'_, Backend>,
) -> Result<serde_json::Value, &'static str> {
    request_backend("GET", "/internal/ollama/models", String::new(), state).await
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum DiscordLinkAction {
    Status,
    Start,
    Confirm { attempt_id: String, user_id: String },
    Cancel,
    Unlink,
}

#[tauri::command]
pub async fn desktop_discord_link(
    action: DiscordLinkAction,
    state: tauri::State<'_, Backend>,
) -> Result<serde_json::Value, &'static str> {
    let (method, path, body) = match action {
        DiscordLinkAction::Status => ("GET", "/internal/profile/discord-link", String::new()),
        DiscordLinkAction::Start => ("POST", "/internal/profile/discord-link/start", String::new()),
        DiscordLinkAction::Cancel => ("DELETE", "/internal/profile/discord-link/pending", String::new()),
        DiscordLinkAction::Unlink => ("DELETE", "/internal/profile/discord-link", String::new()),
        DiscordLinkAction::Confirm { attempt_id, user_id } => {
            if attempt_id.len() != 24 || !attempt_id.bytes().all(|b| b.is_ascii_hexdigit())
                || user_id.is_empty() || user_id.len() > 20 || !user_id.bytes().all(|b| b.is_ascii_digit()) {
                return Err("invalid_discord_link");
            }
            ("POST", "/internal/profile/discord-link/confirm", serde_json::json!({"attempt_id": attempt_id, "user_id": user_id}).to_string())
        }
    };
    request_backend(method, path, body, state).await
}

#[derive(serde::Serialize, Deserialize)]
pub struct ChatMessage {
    role: String,
    content: String,
}

#[derive(Deserialize, serde::Serialize)]
pub struct MemoryItem {
    id: i64,
    category: String,
    fact_key: String,
    value: String,
    source: String,
    subject_id: String,
    status: String,
    created_by: String,
    origin: String,
    capture_method: String,
    confidence: Option<f64>,
    kind: String,
    title: Option<String>,
    occurred_at: Option<String>,
    created_at: String,
    updated_at: String,
    owner_id: String,
    access_scope: String,
}

#[derive(serde::Serialize)]
struct MemoryInput {
    category: String,
    fact_key: String,
    value: String,
    source: &'static str,
    subject_id: String,
    title: Option<String>,
}

fn memory_scope(subject_id: Option<String>) -> Result<(&'static str, String), &'static str> {
    let subject = subject_id.unwrap_or_else(|| "local-user".to_owned());
    if subject == "local-user" { return Ok(("local", subject)); }
    let mut parts = subject.split(':');
    let valid_id = |id: &str| !id.is_empty() && id.len() <= 20 && id.bytes().all(|b| b.is_ascii_digit());
    if parts.next() == Some("discord")
        && parts.next().is_some_and(|guild| guild == "dm" || valid_id(guild))
        && parts.next().is_some_and(valid_id) && parts.next().is_none() {
        Ok(("discord", subject))
    } else { Err("invalid_memory_scope") }
}

#[tauri::command]
pub async fn memory_get(subject_id: Option<String>, state: tauri::State<'_, Backend>) -> Result<Vec<MemoryItem>, &'static str> {
    let (_, subject) = memory_scope(subject_id)?;
    request_backend("GET", &format!("/internal/memory?subject_id={subject}"), String::new(), state).await
}

#[tauri::command]
pub async fn memory_scopes(state: tauri::State<'_, Backend>) -> Result<serde_json::Value, &'static str> {
    request_backend("GET", "/internal/memory/scopes", String::new(), state).await
}

#[tauri::command]
pub async fn memory_automatic(enabled: Option<bool>, state: tauri::State<'_, Backend>) -> Result<serde_json::Value, &'static str> {
    let path = "/internal/memory/automatic";
    if let Some(enabled) = enabled {
        request_backend("PUT", path, serde_json::json!({"enabled": enabled}).to_string(), state).await
    } else {
        request_backend("GET", path, String::new(), state).await
    }
}

#[tauri::command]
pub async fn memory_command(content: String, state: tauri::State<'_, Backend>) -> Result<serde_json::Value, &'static str> {
    if content.is_empty() || content.chars().count() > 8000 { return Err("invalid_memory"); }
    request_backend("POST", "/internal/memory/command", serde_json::json!({"content": content}).to_string(), state).await
}

#[tauri::command]
pub async fn memory_save(
    category: String,
    fact_key: String,
    value: String,
    subject_id: Option<String>,
    id: Option<i64>,
    title: Option<String>,
    state: tauri::State<'_, Backend>,
) -> Result<MemoryItem, &'static str> {
    if category.is_empty() || fact_key.is_empty() || value.is_empty() || value.chars().count() > 1000 {
        return Err("invalid_memory");
    }
    let (source, subject_id) = memory_scope(subject_id)?;
    let body = serde_json::to_string(&MemoryInput {
        category,
        fact_key,
        value,
        source,
        subject_id,
        title,
    })
    .map_err(|_| "invalid_memory")?;
    if let Some(id) = id {
        request_backend("PATCH", &format!("/internal/memory/{id}"), body, state).await
    } else {
        request_backend("POST", "/internal/memory", body, state).await
    }
}

#[tauri::command]
pub async fn memory_delete(id: i64, subject_id: Option<String>, state: tauri::State<'_, Backend>) -> Result<(), &'static str> {
    let (_, subject) = memory_scope(subject_id)?;
    let _: serde_json::Value = request_backend(
        "DELETE",
        &format!("/internal/memory/{id}?subject_id={subject}"),
        String::new(),
        state,
    )
    .await?;
    Ok(())
}

#[tauri::command]
pub async fn learning_pending(
    state: tauri::State<'_, Backend>,
) -> Result<Vec<MemoryItem>, &'static str> {
    request_backend("GET", "/internal/learning/pending", String::new(), state).await
}

#[tauri::command]
pub async fn learning_decide(
    id: i64,
    decision: String,
    state: tauri::State<'_, Backend>,
) -> Result<(), &'static str> {
    if decision != "approve" && decision != "reject" {
        return Err("invalid_decision");
    }
    let _: serde_json::Value = request_backend(
        "POST",
        &format!("/internal/learning/{id}/{decision}"),
        String::new(),
        state,
    )
    .await?;
    Ok(())
}

#[derive(Deserialize)]
struct HistoryPayload {
    messages: Vec<ChatMessage>,
}

#[tauri::command]
pub async fn history_get(
    state: tauri::State<'_, Backend>,
) -> Result<Vec<ChatMessage>, &'static str> {
    Ok(
        request_backend::<HistoryPayload>("GET", "/internal/history", String::new(), state)
            .await?
            .messages,
    )
}

#[tauri::command]
pub async fn history_append(
    messages: Vec<ChatMessage>,
    state: tauri::State<'_, Backend>,
) -> Result<(), &'static str> {
    if messages.is_empty() {
        return Ok(());
    }
    let body = serde_json::to_string(&messages).map_err(|_| "invalid_request")?;
    let _: serde_json::Value =
        request_backend("POST", "/internal/history/append", body, state).await?;
    Ok(())
}

#[tauri::command]
pub async fn history_clear(state: tauri::State<'_, Backend>) -> Result<(), &'static str> {
    let _: serde_json::Value =
        request_backend("DELETE", "/internal/history", String::new(), state).await?;
    Ok(())
}

fn trusted_action_origin(label: &str, scheme: &str, host: Option<&str>, port: Option<u16>) -> bool {
    label == "main" && ((scheme == "tauri" && host == Some("localhost") && port.is_none())
        || (matches!(scheme, "http" | "https") && host == Some("tauri.localhost") && port.is_none())
        || (cfg!(debug_assertions) && scheme == "http" && host == Some("127.0.0.1") && port == Some(1420)))
}

pub(crate) fn verify_action_window(window: &tauri::WebviewWindow) -> Result<(), &'static str> {
    let url = window.url().map_err(|_| "untrusted_desktop_origin")?;
    if !trusted_action_origin(window.label(), url.scheme(), url.host_str(), url.port()) {
        return Err("untrusted_desktop_origin");
    }
    Ok(())
}

#[tauri::command]
pub async fn desktop_actions_get(window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<serde_json::Value, &'static str> {
    verify_action_window(&window)?;
    request_backend("GET", "/internal/actions", String::new(), state).await
}

#[tauri::command]
pub async fn desktop_actions_permissions(payload: serde_json::Value, window: tauri::WebviewWindow,
    state: tauri::State<'_, Backend>) -> Result<serde_json::Value, &'static str> {
    verify_action_window(&window)?;
    request_backend("PUT", "/internal/actions/permissions", payload.to_string(), state).await
}

#[tauri::command]
pub async fn desktop_action_command(content: String, window: tauri::WebviewWindow,
    discord: tauri::State<'_, crate::discord::DiscordBot>, state: tauri::State<'_, Backend>) -> Result<serde_json::Value, &'static str> {
    verify_action_window(&window)?;
    if content.is_empty() || content.chars().count() > 8000 { return Err("invalid_action_text"); }
    let desktop_mode = {
        let mut bot = discord.0.lock().map_err(|_| "bot_unavailable")?;
        match bot.as_mut() {
            Some(child) => child.try_wait().map_err(|_| "bot_unavailable")?.is_some(),
            None => true,
        }
    };
    let body = serde_json::json!({"content": content, "desktop_mode": desktop_mode}).to_string();
    request_backend("POST", "/internal/actions/command", body, state).await
}

async fn request_backend<T: for<'de> Deserialize<'de> + Send + 'static>(
    method: &str,
    path: &str,
    body: String,
    state: tauri::State<'_, Backend>,
) -> Result<T, &'static str> {
    request_backend_timeout(method, path, body, state, 5).await
}

pub(crate) async fn request_backend_timeout<T: for<'de> Deserialize<'de> + Send + 'static>(
    method: &str,
    path: &str,
    body: String,
    state: tauri::State<'_, Backend>,
    timeout_seconds: u64,
) -> Result<T, &'static str> {
    let (port, token) = {
        let guard = state.0.lock().map_err(|_| "backend_unavailable")?;
        let s = guard.as_ref().ok_or("backend_unavailable")?;
        (s.port, s.token.clone())
    };
    let method = method.to_owned();
    let path = path.to_owned();
    tauri::async_runtime::spawn_blocking(move || {
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2)).map_err(|_| "backend_unavailable")?;
        stream.set_read_timeout(Some(Duration::from_secs(timeout_seconds))).map_err(|_| "backend_unavailable")?;
        let content = if body.is_empty() { String::new() } else { format!("Content-Type: application/json\r\nContent-Length: {}\r\n", body.len()) };
        write!(stream, "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\n{content}Connection: close\r\n\r\n{body}").map_err(|_| "backend_unavailable")?;
        let response = String::from_utf8(read_bounded(&mut stream, 524288, Duration::from_secs(timeout_seconds))?).map_err(|_| "backend_protocol_error")?;
        if !response.starts_with("HTTP/1.1 200 ") {
            if path.starts_with("/internal/memory") {
                if response.starts_with("HTTP/1.1 409 ") { return Err("memory_conflict"); }
                if response.starts_with("HTTP/1.1 422 ") { return Err("invalid_memory"); }
                if response.starts_with("HTTP/1.1 403 ") { return Err("memory_scope_denied"); }
            }
            return Err("backend_request_failed");
        }
        let body = response.split_once("\r\n\r\n").ok_or("backend_protocol_error")?.1;
        serde_json::from_str(body).map_err(|_| "backend_protocol_error")
    }).await.map_err(|_| "backend_unavailable")?
}

#[cfg(test)]
mod tests {
    #[test]
    fn bounded_read_stops_slow_drip_and_rejects_oversize() {
        use std::net::TcpListener;
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let addr = listener.local_addr().unwrap();
        let writer = std::thread::spawn(move || {
            let (mut client, _) = listener.accept().unwrap();
            for _ in 0..20 {
                if client.write_all(b"x").is_err() { break; }
                std::thread::sleep(Duration::from_millis(20));
            }
        });
        let mut client = TcpStream::connect(addr).unwrap();
        let started = Instant::now();
        assert_eq!(super::read_bounded(&mut client, 100, Duration::from_millis(80)), Err("backend_timeout"));
        assert!(started.elapsed() < Duration::from_secs(1));
        drop(client);
        writer.join().unwrap();
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let addr = listener.local_addr().unwrap();
        let writer = std::thread::spawn(move || listener.accept().unwrap().0.write_all(b"too large").unwrap());
        let mut client = TcpStream::connect(addr).unwrap();
        assert_eq!(super::read_bounded(&mut client, 3, Duration::from_secs(1)), Err("backend_response_too_large"));
        writer.join().unwrap();
    }
    use super::*;

    #[test]
    fn actions_accept_only_the_local_main_webview() {
        assert!(trusted_action_origin("main", "tauri", Some("localhost"), None));
        assert!(trusted_action_origin("main", "https", Some("tauri.localhost"), None));
        assert!(trusted_action_origin("main", "http", Some("tauri.localhost"), None));
        assert!(!trusted_action_origin("main", "http", Some("tauri.localhost"), Some(444)));
        assert!(!trusted_action_origin("external", "tauri", Some("localhost"), None));
        assert!(!trusted_action_origin("main", "https", Some("evil.example"), None));
        assert!(!trusted_action_origin("main", "file", None, None));
        assert!(!trusted_action_origin("main", "https", Some("tauri.localhost.evil.example"), None));
        assert!(!trusted_action_origin("main", "https", Some("tauri.localhost"), Some(444)));
        assert!(!trusted_action_origin("main", "http", Some("127.0.0.1"), Some(9999)));
        assert_eq!(trusted_action_origin("main", "http", Some("127.0.0.1"), Some(1420)), cfg!(debug_assertions));
    }

    // Explicit integration tests: require the project's Python 3.12 .venv.
    #[test]
    #[ignore = "requires backend/.venv"]
    fn real_child_is_ready_and_releases_port_on_drop() {
        let mut session = Session::start().expect("backend should start");
        session.ready().expect("authenticated readiness");
        let port = session.port;
        drop(session);
        assert!(TcpStream::connect((Ipv4Addr::LOCALHOST, port)).is_err());
    }

    #[test]
    #[ignore = "requires backend/.venv"]
    fn real_child_crash_is_reported() {
        let mut session = Session::start().expect("backend should start");
        session.child.kill().expect("kill test child");
        session.child.wait().expect("reap test child");
        assert_eq!(session.ready(), Err("backend_stopped"));
    }
}
