//! Provider registry IPC. Keys enter Credential Manager only, never HTTP/metadata.
use crate::backend::{Backend, request_backend_timeout, verify_action_window, read_bounded};
use serde_json::{Value, json};
use std::{io::Write, net::{Ipv4Addr, SocketAddrV4, TcpStream}, time::Duration};

static CREDENTIAL_BUSY: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
struct CredentialOperation;
impl CredentialOperation {
    fn begin() -> Result<Self, &'static str> {
        use std::sync::atomic::Ordering;
        CREDENTIAL_BUSY.compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .map(|_| Self).map_err(|_| "credential_operation_busy")
    }
}
impl Drop for CredentialOperation {
    fn drop(&mut self) { CREDENTIAL_BUSY.store(false, std::sync::atomic::Ordering::SeqCst); }
}

fn validate_delete(action: &Value) -> Result<(), &'static str> {
    let object = action.as_object().ok_or("invalid_request")?;
    if object.keys().any(|key| !["op", "provider_id", "revision", "confirmed"].contains(&key.as_str()))
        || action["provider_id"].as_str().is_none()
        || !action["revision"].as_u64().is_some_and(|revision| revision > 0)
        || action["confirmed"].as_bool().is_none() {
        return Err("invalid_request");
    }
    Ok(())
}

#[tauri::command]
pub async fn ai_registry_get(window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<Value, &'static str> {
    verify_action_window(&window)?;
    request_backend_timeout("GET", "/internal/ai", String::new(), state, 10).await
}

#[tauri::command]
pub async fn ai_manage(action: Value, window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<Value, &'static str> {
    verify_action_window(&window)?;
    if matches!(action["op"].as_str(), Some("key_bound" | "key_unbound")) {
        return Err("native_credential_operation_required");
    }
    let _operation = if matches!(action["op"].as_str(), Some("update" | "delete")) { Some(CredentialOperation::begin()?) } else { None };
    if action["op"] == "delete" { validate_delete(&action)?; }
    let delete_id = if action["op"] == "delete" { action["provider_id"].as_str().map(str::to_owned) } else { None };
    if action["confirmed"] == true {
        if let Some(ref id) = delete_id {
            if crate::credentials::validate_managed_id(id).is_ok() {
                // Retain the profile on credential failure so deletion is retryable.
                let unbound: Value = request_backend_timeout("POST", "/internal/ai/action", json!({"op":"key_unbound","provider_id":id,"revision":action["revision"]}).to_string(), state.clone(), 10).await?;
                if unbound["status"] != "ok" { return Ok(unbound); }
                for scope in unbound["credential_scopes"].as_array().into_iter().flatten().filter_map(Value::as_str) {
                    if crate::credentials::managed_key_delete(id, scope).is_err() {
                        return Ok(json!({"status":"credential_cleanup_required","state":unbound["state"]}));
                    }
                }
            }
        }
    }
    let result: Value = request_backend_timeout("POST", "/internal/ai/action", action.to_string(), state, 140).await?;
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn credential_mutations_are_exclusive_and_invalid_deletion_has_no_side_effects() {
        let held = CredentialOperation::begin().unwrap();
        assert!(CredentialOperation::begin().is_err());
        drop(held);
        assert!(CredentialOperation::begin().is_ok());
        assert!(validate_delete(&json!({"op":"delete","provider_id":"x","revision":1,"confirmed":true})).is_ok());
        for value in [json!({"op":"delete"}), json!({"op":"delete","provider_id":"x","revision":1,"confirmed":true,"api_key":"dummy"})] {
            assert!(validate_delete(&value).is_err());
        }
    }
}

#[tauri::command]
pub async fn ai_provider_key_save(provider_id: String, revision: u64, key: String,
    window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<Value, &'static str> {
    verify_action_window(&window)?;
    let _operation = CredentialOperation::begin()?;
    crate::credentials::validate_managed_id(&provider_id)?;
    let snapshot: Value = request_backend_timeout("GET", "/internal/ai", String::new(), state.clone(), 10).await?;
    let profile = snapshot["providers"].as_array().and_then(|items| items.iter().find(|item|
        item["id"] == provider_id && item["revision"].as_u64() == Some(revision) && item["legacy"].is_null())).ok_or("configuration_changed")?;
    let scope = profile["credential_scope"].as_str().ok_or("invalid_credential_scope")?;
    crate::credentials::managed_key_save(&provider_id, scope, &key)?;
    // Nothing containing the key is sent to Python or serialized to disk.
    request_backend_timeout("POST", "/internal/ai/action", json!({"op":"key_bound","provider_id":provider_id,"revision":revision}).to_string(), state, 10).await
}

#[tauri::command]
pub async fn ai_provider_key_delete(provider_id: String, revision: u64,
    window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<Value, &'static str> {
    verify_action_window(&window)?;
    let _operation = CredentialOperation::begin()?;
    crate::credentials::validate_managed_id(&provider_id)?;
    let snapshot: Value = request_backend_timeout("GET", "/internal/ai", String::new(), state.clone(), 10).await?;
    let scope = snapshot["providers"].as_array().and_then(|items| items.iter().find(|item| item["id"] == provider_id))
        .and_then(|item| item["credential_scope"].as_str()).ok_or("invalid_provider")?.to_owned();
    let result: Value = request_backend_timeout("POST", "/internal/ai/action", json!({"op":"key_unbound","provider_id":provider_id,"revision":revision}).to_string(), state, 10).await?;
    if result["status"] == "ok" {
        crate::credentials::managed_key_delete(&provider_id, &scope)?;
        for item in result["credential_scopes"].as_array().into_iter().flatten().filter_map(Value::as_str) {
            crate::credentials::managed_key_delete(&provider_id, item)?;
        }
    }
    Ok(result)
}

#[tauri::command]
pub async fn ai_speech_speak(text: String, expected_provider: Option<String>, route_token: Option<String>, window: tauri::WebviewWindow,
    state: tauri::State<'_, Backend>) -> Result<tauri::ipc::Response, &'static str> {
    verify_action_window(&window)?;
    if text.is_empty() || text.chars().count() > 600 { return Err("invalid_text"); }
    let (port, token) = {
        let guard = state.0.lock().map_err(|_| "backend_unavailable")?;
        let session = guard.as_ref().ok_or("backend_unavailable")?;
        (session.port, session.token.clone())
    };
    tauri::async_runtime::spawn_blocking(move || {
        let body = json!({"text":text,"expected_provider":expected_provider,"route_token":route_token}).to_string();
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
        let mut stream = TcpStream::connect_timeout(&addr.into(), Duration::from_secs(2)).map_err(|_| "backend_unavailable")?;
        stream.set_read_timeout(Some(Duration::from_secs(145))).map_err(|_| "backend_unavailable")?;
        write!(stream,"POST /internal/ai/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",body.len()).map_err(|_| "backend_unavailable")?;
        let raw = read_bounded(&mut stream, 4*1024*1024+8192, Duration::from_secs(145))?;
        let split = raw.windows(4).position(|w| w == b"\r\n\r\n").ok_or("backend_protocol_error")?;
        let head = std::str::from_utf8(&raw[..split]).map_err(|_| "backend_protocol_error")?;
        let payload = &raw[split+4..];
        if !head.starts_with("HTTP/1.1 200 ") {
            let error: Value = serde_json::from_slice(payload).map_err(|_| "configured_speech_failed")?;
            return Err(match error["status"].as_str() {
                Some("quota_exceeded" | "rate_limited") => "configured_tts_quota",
                Some("key_unavailable" | "invalid_key" | "access_denied") => "configured_tts_credentials",
                Some("configuration_changed" | "route_consent_required") => "configured_tts_changed",
                Some("route_not_configured" | "unsupported" | "legacy_route") => "configured_tts_not_configured",
                Some("timeout" | "network_error") => "configured_tts_network",
                Some("redirect_denied" | "unsafe_destination" | "credential_host_mismatch") => "configured_tts_destination",
                _ => "configured_speech_failed",
            });
        }
        if !head.to_ascii_lowercase().contains("content-type: audio/mpeg") || !(100..=4*1024*1024).contains(&payload.len()) {
            return Err("backend_protocol_error");
        }
        Ok(tauri::ipc::Response::new(payload.to_vec()))
    }).await.map_err(|_| "backend_unavailable")?
}

// Usage IPC has fixed local endpoints and never accepts a URL or credentials.
#[derive(serde::Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
pub struct UsageAction {
    op: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    domain: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    unit: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    basis: Option<String>,
    provider_id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    model_id: Option<String>,
    value: String,
}
fn validate_usage(action: &UsageAction) -> Result<(), &'static str> {
    if action.domain.as_ref().is_some_and(|s| !matches!(s.as_str(), "llm" | "voice"))
        || action.unit.as_ref().is_some_and(|s| !matches!(s.as_str(), "credits" | "billed_character" | "provider_unit"))
        || action.basis.as_ref().is_some_and(|s| !matches!(s.as_str(), "sent_character" | "billed_character"))
        || (action.domain.as_deref() == Some("voice") && action.op == "top_up")
        || (action.domain.as_deref() == Some("voice") && (action.unit.is_none() || (action.op == "coefficient" && action.basis.is_none())))
        || !matches!(action.op.as_str(), "balance" | "top_up" | "coefficient")
        || action.provider_id.is_empty() || action.provider_id.len() > 50
        || action.model_id.as_ref().is_some_and(|s| s.len() > 200)
        || (action.op == "coefficient" && action.model_id.as_ref().is_none_or(|s| s.is_empty())) {
        return Err("invalid_request");
    }
    let parts: Vec<_> = action.value.split('.').collect();
    if parts.len() > 2 || parts.iter().any(|s| s.is_empty() || !s.bytes().all(|c| c.is_ascii_digit()))
        || action.value.len() > 128 || parts.get(1).is_some_and(|s| s.len() > 12) { return Err("invalid_request"); }
    let whole = parts[0].trim_start_matches('0');
    if whole.len() > 13 || (whole.len() == 13 && (whole > "1000000000000" || parts.get(1).is_some_and(|s| s.bytes().any(|c| c != b'0')))) {
        return Err("invalid_request");
    }
    Ok(())
}
#[tauri::command]
pub async fn ai_usage_configure(action: UsageAction, window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<Value, &'static str> {
    verify_action_window(&window)?;
    validate_usage(&action)?;
    request_backend_timeout("POST", "/internal/ai/usage/configure", serde_json::to_string(&action).map_err(|_| "invalid_request")?, state, 10).await
}
#[tauri::command]
pub async fn ai_usage_get(since: Option<String>, until: Option<String>, window: tauri::WebviewWindow, state: tauri::State<'_, Backend>) -> Result<Value, &'static str> {
    verify_action_window(&window)?;
    let mut path = String::from("/internal/ai/usage");
    for (name, value) in [("since", since), ("until", until)] {
        if let Some(value) = value {
            if value.len() > 40 || value.is_empty() || !value.bytes().all(|c| c.is_ascii_digit() || b"-:TtZz.+".contains(&c)) { return Err("invalid_time_range"); }
            path.push(if path.contains('?') { '&' } else { '?' });
            path.push_str(name); path.push('='); path.push_str(&value.replace('+', "%2B"));
        }
    }
    request_backend_timeout("GET", &path, String::new(), state, 10).await
}
#[cfg(test)]
mod usage_tests {
    use super::*;
    #[test]
    fn voice_units_are_explicit_and_do_not_accept_tokens() {
        for (unit, basis, op, valid) in [
            (Some("credits"), Some("billed_character"), "coefficient", true),
            (Some("provider_unit"), Some("sent_character"), "coefficient", true),
            (Some("tokens"), Some("sent_character"), "coefficient", false),
            (Some("credits"), Some("tokens"), "coefficient", false),
            (None, None, "balance", false),
            (Some("credits"), None, "coefficient", false),
            (Some("credits"), None, "top_up", false),
        ] {
            let a = UsageAction { domain: Some("voice".into()), unit: unit.map(String::from), basis: basis.map(String::from),
                op: op.into(), provider_id: "existing".into(), model_id: Some("model".into()), value: "0.000000000001".into() };
            assert_eq!(validate_usage(&a).is_ok(), valid);
        }
    }
    #[test]
    fn usage_actions_are_decimal_strings_and_allowlisted() {
        for value in ["0", "0.000000000001", "1000000000000", "0001.20"] {
            let a = UsageAction { domain: None, unit: None, basis: None, op: "balance".into(), provider_id: "synthetic".into(), model_id: None, value: value.into() };
            assert!(validate_usage(&a).is_ok());
        }
        for value in ["-1", "1e3", "NaN", "1,2", "1.0000000000001", "1000000000000.1", "", ".1"] {
            let a = UsageAction { domain: None, unit: None, basis: None, op: "balance".into(), provider_id: "synthetic".into(), model_id: None, value: value.into() };
            assert!(validate_usage(&a).is_err());
        }
        for a in [json!({"op":"balance","provider_id":"x","value":1}), json!({"op":"balance","provider_id":"x","value":"1","url":"https://invalid"})] {
            assert!(serde_json::from_value::<UsageAction>(a).is_err());
        }
        let a = UsageAction { domain: None, unit: None, basis: None, op: "proxy".into(), provider_id: "x".into(), model_id: None, value: "1".into() };
        assert!(validate_usage(&a).is_err());
    }
}
