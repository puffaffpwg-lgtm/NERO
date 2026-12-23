//! Fixed-target Windows Credential Manager access. No secret-read IPC exists.
fn validate(key: &str) -> Result<(), &'static str> {
    if key.is_empty() || key.len() > 2048 || !key.bytes().all(|c| c.is_ascii_graphic()) {
        return Err("invalid_api_key");
    }
    Ok(())
}

#[cfg(windows)]
mod store {
    use std::ffi::c_void;
    use std::ptr;

    #[repr(C)]
    struct Credential {
        flags: u32,
        kind: u32,
        target: *mut u16,
        comment: *mut u16,
        last_written: [u32; 2],
        blob_size: u32,
        blob: *mut u8,
        persist: u32,
        attribute_count: u32,
        attributes: *mut c_void,
        alias: *mut u16,
        username: *mut u16,
    }

    #[link(name = "Advapi32")]
    unsafe extern "system" {
        fn CredWriteW(credential: *const Credential, flags: u32) -> i32;
        fn CredReadW(target: *const u16, kind: u32, flags: u32, out: *mut *mut Credential) -> i32;
        fn CredDeleteW(target: *const u16, kind: u32, flags: u32) -> i32;
        fn CredFree(buffer: *mut c_void);
    }

    fn target(name: &str) -> Vec<u16> {
        format!("NERO/com.nero.desktop/{name}\0")
            .encode_utf16()
            .collect()
    }

    pub fn save_named(name: &str, key: &str) -> Result<(), &'static str> {
        let mut target = target(name);
        let mut username: Vec<u16> = "NERO\0".encode_utf16().collect();
        let credential = Credential {
            flags: 0,
            kind: 1,
            target: target.as_mut_ptr(),
            comment: ptr::null_mut(),
            last_written: [0; 2],
            blob_size: key.len() as u32,
            blob: key.as_ptr() as *mut u8,
            persist: 2,
            attribute_count: 0,
            attributes: ptr::null_mut(),
            alias: ptr::null_mut(),
            username: username.as_mut_ptr(),
        };
        // All pointers live through this synchronous call; Windows copies the blob.
        if unsafe { CredWriteW(&credential, 0) } == 0 {
            return Err("credential_store_failed");
        }
        Ok(())
    }

    pub fn exists_named(name: &str) -> Result<bool, &'static str> {
        let mut credential = ptr::null_mut();
        if unsafe { CredReadW(target(name).as_ptr(), 1, 0, &mut credential) } == 0 {
            return if std::io::Error::last_os_error().raw_os_error() == Some(1168) {
                Ok(false)
            } else {
                Err("credential_store_failed")
            };
        }
        // Never return or format the credential blob.
        unsafe {
            CredFree(credential.cast());
        }
        Ok(true)
    }

    pub fn read_named(name: &str) -> Result<String, &'static str> {
        let mut credential = ptr::null_mut();
        if unsafe { CredReadW(target(name).as_ptr(), 1, 0, &mut credential) } == 0 {
            return Err("credential_not_found");
        }
        let item = unsafe { &*credential };
        let value = unsafe { std::slice::from_raw_parts(item.blob, item.blob_size as usize) };
        let result = String::from_utf8(value.to_vec()).map_err(|_| "credential_invalid");
        unsafe {
            CredFree(credential.cast());
        }
        result
    }

    pub fn delete_named(name: &str) -> Result<(), &'static str> {
        if unsafe { CredDeleteW(target(name).as_ptr(), 1, 0) } == 0
            && std::io::Error::last_os_error().raw_os_error() != Some(1168)
        {
            return Err("credential_store_failed");
        }
        Ok(())
    }
}

#[tauri::command]
pub fn starimg_key_save(key: String) -> Result<(), &'static str> {
    validate(&key)?;
    #[cfg(windows)]
    {
        store::save_named("starimg/api-key", &key)
    }
    #[cfg(not(windows))]
    {
        Err("windows_required")
    }
}

#[tauri::command]
pub fn starimg_key_exists() -> Result<bool, &'static str> {
    #[cfg(windows)]
    {
        store::exists_named("starimg/api-key")
    }
    #[cfg(not(windows))]
    {
        Err("windows_required")
    }
}

#[tauri::command]
pub fn starimg_key_delete() -> Result<(), &'static str> {
    #[cfg(windows)]
    {
        store::delete_named("starimg/api-key")
    }
    #[cfg(not(windows))]
    {
        Err("windows_required")
    }
}

#[tauri::command]
pub fn discord_token_save(token: String) -> Result<(), &'static str> {
    validate(&token)?;
    #[cfg(windows)]
    {
        store::save_named("discord/bot-token", &token)
    }
    #[cfg(not(windows))]
    {
        Err("windows_required")
    }
}

#[tauri::command]
pub fn discord_token_exists() -> Result<bool, &'static str> {
    #[cfg(windows)]
    {
        store::exists_named("discord/bot-token")
    }
    #[cfg(not(windows))]
    {
        Err("windows_required")
    }
}

#[tauri::command]
pub fn discord_token_delete() -> Result<(), &'static str> {
    #[cfg(windows)]
    {
        store::delete_named("discord/bot-token")
    }
    #[cfg(not(windows))]
    {
        Err("windows_required")
    }
}

pub fn discord_token_read() -> Result<String, &'static str> {
    #[cfg(windows)]
    {
        store::read_named("discord/bot-token")
    }
    #[cfg(not(windows))]
    {
        Err("windows_required")
    }
}

#[tauri::command]
pub fn elevenlabs_key_save(key: String) -> Result<(), &'static str> {
    validate(&key)?;
    #[cfg(windows)]
    { store::save_named("elevenlabs/api-key", &key) }
    #[cfg(not(windows))]
    { Err("windows_required") }
}

#[tauri::command]
pub fn elevenlabs_key_exists() -> Result<bool, &'static str> {
    #[cfg(windows)]
    { store::exists_named("elevenlabs/api-key") }
    #[cfg(not(windows))]
    { Err("windows_required") }
}

#[tauri::command]
pub fn elevenlabs_key_delete() -> Result<(), &'static str> {
    #[cfg(windows)]
    { store::delete_named("elevenlabs/api-key") }
    #[cfg(not(windows))]
    { Err("windows_required") }
}

#[tauri::command]
pub fn resellapi_key_save(key: String) -> Result<(), &'static str> {
    validate(&key)?;
    if !key.starts_with("resell_api_") {
        return Err("invalid_api_key");
    }
    #[cfg(windows)]
    { store::save_named("resellapi/api-key", &key) }
    #[cfg(not(windows))]
    { Err("windows_required") }
}

#[tauri::command]
pub fn resellapi_key_exists() -> Result<bool, &'static str> {
    #[cfg(windows)]
    { store::exists_named("resellapi/api-key") }
    #[cfg(not(windows))]
    { Err("windows_required") }
}

#[tauri::command]
pub fn resellapi_key_delete() -> Result<(), &'static str> {
    #[cfg(windows)]
    { store::delete_named("resellapi/api-key") }
    #[cfg(not(windows))]
    { Err("windows_required") }
}

#[cfg(test)]
mod tests {
    use super::validate;
    #[test]
    fn validates_without_touching_real_credentials() {
        assert!(validate("example-placeholder").is_ok());
        for value in ["", "two words", "line\nbreak", "кириллица", " trailing "] {
            assert_eq!(validate(value), Err("invalid_api_key"));
        }
        assert!(validate(&"a".repeat(2049)).is_err());
    }

    #[test]
    fn managed_namespace_cannot_address_legacy_or_arbitrary_credentials() {
        use super::{validate_managed_id, validate_scope};
        assert!(validate_managed_id(&format!("p_{}", "a".repeat(32))).is_ok());
        for id in ["starimg/api-key", "../elevenlabs", "p_abc", "legacy_starimg"] {
            assert!(validate_managed_id(id).is_err());
        }
        assert!(validate_scope("aHR0cHM6Ly9leGFtcGxlLmNvbQ").is_ok());
        for scope in ["", "../api-key", "host/secret", "host key", "https://host"] { assert!(validate_scope(scope).is_err()); }
    }

    #[cfg(windows)]
    #[test]
    #[ignore = "explicit isolated dummy WinCred CRUD; never uses real provider entries"]
    fn isolated_managed_wincred_crud() {
        use super::{managed_key_save, managed_key_delete, store};
        let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let id = format!("p_{stamp:032x}");
        let scope = "aHR0cHM6Ly9hdWRpdC5leGFtcGxl";
        let target = format!("ai-providers/{id}/{scope}/api-key");
        assert_eq!(store::exists_named(&target), Ok(false), "test namespace collision");
        struct Cleanup(String, &'static str);
        impl Drop for Cleanup { fn drop(&mut self) { let _ = managed_key_delete(&self.0, self.1); } }
        let _cleanup = Cleanup(id.clone(), scope);
        assert_eq!(managed_key_save(&id, scope, "nero-audit-dummy-one"), Ok(()));
        assert_eq!(store::exists_named(&target), Ok(true));
        assert!(store::read_named(&target).is_ok_and(|value| value == "nero-audit-dummy-one"));
        // Check the actual Python reader's namespace/blob interoperability too.
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().join("backend");
        let mut command = std::process::Command::new(root.join(".venv/Scripts/python.exe"));
        command.args(["-I", "-c", "import sys; sys.path.insert(0,'.'); from nero_backend.provider import read_key; assert read_key(sys.argv[1]) == 'nero-audit-dummy-one'"])
            .arg(format!("{id}.{scope}")).current_dir(root)
            .stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null());
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
        assert!(command.status().is_ok_and(|status| status.success()), "Python dummy credential interoperability");
        assert_eq!(managed_key_save(&id, scope, "nero-audit-dummy-two"), Ok(()));
        assert!(store::read_named(&target).is_ok_and(|value| value == "nero-audit-dummy-two"));
        assert_eq!(managed_key_delete(&id, scope), Ok(()));
        assert_eq!(managed_key_delete(&id, scope), Ok(()));
        assert_eq!(store::exists_named(&target), Ok(false));
    }
}

pub(crate) fn validate_managed_id(id: &str) -> Result<(), &'static str> {
    if id.len() != 34 || !id.starts_with("p_") || !id[2..].bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) {
        return Err("invalid_provider");
    }
    Ok(())
}

fn validate_scope(scope: &str) -> Result<(), &'static str> {
    if scope.is_empty() || scope.len() > 700 || !scope.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-') {
        return Err("invalid_credential_scope");
    }
    Ok(())
}

pub(crate) fn managed_key_save(id: &str, scope: &str, key: &str) -> Result<(), &'static str> {
    validate_managed_id(id)?;
    validate_scope(scope)?;
    validate(key)?;
    #[cfg(windows)]
    { store::save_named(&format!("ai-providers/{id}/{scope}/api-key"), key) }
    #[cfg(not(windows))]
    { Err("windows_required") }
}

pub(crate) fn managed_key_delete(id: &str, scope: &str) -> Result<(), &'static str> {
    validate_managed_id(id)?;
    validate_scope(scope)?;
    #[cfg(windows)]
    {
        let target = format!("ai-providers/{id}/{scope}/api-key");
        if !store::exists_named(&target)? { return Ok(()); }
        store::delete_named(&target)
    }
    #[cfg(not(windows))]
    { Err("windows_required") }
}
