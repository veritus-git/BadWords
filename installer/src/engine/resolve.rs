// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! DaVinci Resolve edition/version detection, wrapper generation, and Lua Bridge deployment.

#[cfg(target_os = "windows")]
use crate::os;
use crate::os::resolve_script_dirs;
use crate::state::{emit_log, EventSender};
use std::fs;
use std::path::Path;

const WRAPPER_TEMPLATE: &str = include_str!("../../../setupfiles/resolve_wrapper_template.py");

/// Generates the Python wrapper script for DaVinci Resolve from unified template
pub(super) fn generate_davinci_wrapper(install_dir: &Path) -> String {
    let install_str = install_dir.to_string_lossy().replace('\\', "/");
    WRAPPER_TEMPLATE.replace("__BADWORDS_INSTALL_DIR__", &install_str)
}

const LEGACY_WRAPPER_NAMES: &[&str] = &[
    "BadWords.py",
    "Badwords.py",
    "BadWords (Linux).py",
    "BadWords (Mac).py",
    "BadWords (macOS).py",
    "BadWords (Windows).py",
    "BadWords_Launcher.py",
    "BadWords.lua",
];

const BRIDGE_LUA_CODE: &str = include_str!("../../../setupfiles/BadWords Bridge.lua");

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ResolveEdition {
    Studio,
    Free,
    Unknown,
}

#[derive(Debug, Clone)]
pub struct ResolveInfo {
    pub installed: bool,
    pub edition: ResolveEdition,
    pub is_21_1_or_newer: bool,
}

fn is_version_at_least_21_1(ver: &str) -> bool {
    let nums: Vec<u32> = ver
        .split(|c: char| !c.is_ascii_digit())
        .filter_map(|s| s.parse::<u32>().ok())
        .collect();
    if nums.is_empty() {
        return false;
    }
    let major = nums[0];
    let minor = if nums.len() > 1 { nums[1] } else { 0 };
    (major > 21) || (major == 21 && minor >= 1)
}

#[cfg(target_os = "macos")]
fn detect_resolve_info() -> ResolveInfo {
    let mut info = ResolveInfo {
        installed: false,
        edition: ResolveEdition::Unknown,
        is_21_1_or_newer: false,
    };

    let candidates = [
        (
            "/Applications/DaVinci Resolve Studio/DaVinci Resolve Studio.app",
            ResolveEdition::Studio,
        ),
        (
            "/Applications/DaVinci Resolve Studio.app",
            ResolveEdition::Studio,
        ),
        // Studio 21.x also installs as "DaVinci Resolve/DaVinci Resolve.app" with an identical
        // Info.plist (no "Studio" in name or bundle id), so that path alone can't tell the
        // edition apart. Keep it Unknown so deployment doesn't remove BadWords.py.
        (
            "/Applications/DaVinci Resolve/DaVinci Resolve.app",
            ResolveEdition::Unknown,
        ),
        ("/Applications/DaVinci Resolve.app", ResolveEdition::Unknown),
    ];

    let mut found_plist: Option<std::path::PathBuf> = None;
    for (app_path, ed) in candidates {
        let p = std::path::Path::new(app_path);
        if p.is_dir() {
            info.installed = true;
            info.edition = ed;
            let plist = p.join("Contents").join("Info.plist");
            if plist.is_file() {
                found_plist = Some(plist);
                break;
            }
        }
    }

    if let Some(plist) = found_plist {
        let plist_str = plist.to_string_lossy();
        if let Ok(out) = std::process::Command::new("defaults")
            .args(["read", &plist_str, "CFBundleIdentifier"])
            .output()
        {
            let id = String::from_utf8_lossy(&out.stdout).to_lowercase();
            if id.contains("studio") {
                info.edition = ResolveEdition::Studio;
            }
        }

        let mut ver_str = String::new();
        if let Ok(out) = std::process::Command::new("defaults")
            .args(["read", &plist_str, "CFBundleShortVersionString"])
            .output()
        {
            let s = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if !s.is_empty() {
                ver_str = s;
            }
        }
        if ver_str.is_empty() {
            if let Ok(out) = std::process::Command::new("defaults")
                .args(["read", &plist_str, "CFBundleVersion"])
                .output()
            {
                ver_str = String::from_utf8_lossy(&out.stdout).trim().to_string();
            }
        }

        if !ver_str.is_empty() {
            info.is_21_1_or_newer = is_version_at_least_21_1(&ver_str);
        }
    }

    // No Unknown -> Free fallback on macOS: Studio and Free share the same bundle (see above)

    info
}

#[cfg(target_os = "linux")]
fn detect_resolve_info() -> ResolveInfo {
    let mut info = ResolveInfo {
        installed: false,
        edition: ResolveEdition::Unknown,
        is_21_1_or_newer: false,
    };

    let mut resolve_root: Option<&std::path::Path> = None;
    for cand in &["/opt/resolve", "/home/resolve"] {
        let p = std::path::Path::new(cand);
        if p.join("bin").join("resolve").is_file() {
            resolve_root = Some(p);
            break;
        }
    }
    if let Some(root) = resolve_root {
        let bin = root.join("bin").join("resolve");
        info.installed = true;

        for doc in &["ReadMe.html", "Welcome.txt", "License.html"] {
            let doc_path = root.join("docs").join(doc);
            if let Ok(content) = std::fs::read_to_string(&doc_path) {
                let lower = content.to_lowercase();
                if lower.contains("davinci resolve studio") {
                    info.edition = ResolveEdition::Studio;
                    break;
                } else if info.edition == ResolveEdition::Unknown
                    && lower.contains("davinci resolve")
                {
                    info.edition = ResolveEdition::Free;
                }
            }
        }

        if info.edition != ResolveEdition::Studio {
            let lic_dir = root.join(".license");
            if lic_dir.is_dir() {
                if let Ok(entries) = std::fs::read_dir(lic_dir) {
                    if entries
                        .flatten()
                        .any(|e| !e.file_name().to_string_lossy().starts_with('.'))
                    {
                        info.edition = ResolveEdition::Studio;
                    }
                }
            }
        }

        if let Ok(out) = std::process::Command::new(&bin)
            .arg("-v")
            .output()
        {
            let text = String::from_utf8_lossy(&out.stdout).to_string()
                + " "
                + &String::from_utf8_lossy(&out.stderr);
            let lower = text.to_lowercase();
            if lower.contains("studio") {
                info.edition = ResolveEdition::Studio;
            } else if info.edition == ResolveEdition::Unknown && lower.contains("davinci resolve") {
                info.edition = ResolveEdition::Free;
            }

            for token in text.split_whitespace() {
                let cleaned = token.trim_matches(|c: char| !c.is_ascii_digit() && c != '.');
                if !cleaned.is_empty() && cleaned.contains('.') {
                    let nums: Vec<&str> = cleaned.split('.').collect();
                    if nums.len() >= 2 && nums[0].chars().all(|c| c.is_ascii_digit()) {
                        info.is_21_1_or_newer = is_version_at_least_21_1(cleaned);
                        break;
                    }
                }
            }
        }
    }

    if info.installed && info.edition == ResolveEdition::Unknown {
        info.edition = ResolveEdition::Free;
    }

    info
}

#[cfg(target_os = "windows")]
fn detect_resolve_info() -> ResolveInfo {
    use std::path::PathBuf;
    use winreg::enums::*;
    use winreg::RegKey;

    let mut info = ResolveInfo {
        installed: false,
        edition: ResolveEdition::Unknown,
        is_21_1_or_newer: false,
    };

    // INVARIANT (Point 20): Discover custom Windows Resolve install locations via Registry
    // before falling back to the default Program Files path.
    let mut candidates: Vec<(PathBuf, Option<String>)> = Vec::new();
    let push_candidate = |list: &mut Vec<(PathBuf, Option<String>)>, exe: PathBuf, label: Option<String>| {
        if !exe.as_os_str().is_empty() && !list.iter().any(|(p, _)| p.to_string_lossy().eq_ignore_ascii_case(&exe.to_string_lossy())) {
            list.push((exe, label));
        }
    };
    let clean_icon_to_exe = |raw: &str| -> Option<PathBuf> {
        let first = raw.split(',').next().unwrap_or("").trim().trim_matches('"').trim();
        if first.is_empty() {
            return None;
        }
        let p = PathBuf::from(first);
        if p.file_name().is_some_and(|n| n.to_string_lossy().eq_ignore_ascii_case("resolve.exe")) {
            Some(p)
        } else {
            p.parent().map(|par| par.join("Resolve.exe"))
        }
    };

    for root_hive in [RegKey::predef(HKEY_LOCAL_MACHINE), RegKey::predef(HKEY_CURRENT_USER)] {
        if let Ok(uninstall_key) = root_hive.open_subkey(r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall") {
            for sub_name in uninstall_key.enum_keys().flatten() {
                if let Ok(sub) = uninstall_key.open_subkey(&sub_name) {
                    let disp: String = sub.get_value("DisplayName").unwrap_or_default();
                    if disp.to_lowercase().contains("davinci resolve") {
                        if let Ok(loc) = sub.get_value::<String, _>("InstallLocation") {
                            let trimmed = loc.trim().trim_matches('"');
                            if !trimmed.is_empty() {
                                push_candidate(&mut candidates, PathBuf::from(trimmed).join("Resolve.exe"), Some(disp.clone()));
                            }
                        }
                        if let Ok(icon) = sub.get_value::<String, _>("DisplayIcon") {
                            if let Some(exe) = clean_icon_to_exe(&icon) {
                                push_candidate(&mut candidates, exe, Some(disp.clone()));
                            }
                        }
                    }
                }
            }
        }
        if let Ok(bmd_key) = root_hive.open_subkey(r"SOFTWARE\Blackmagic Design\DaVinci Resolve") {
            for val_name in ["InstallLocation", "Path"] {
                if let Ok(loc) = bmd_key.get_value::<String, _>(val_name) {
                    let trimmed = loc.trim().trim_matches('"');
                    if !trimmed.is_empty() {
                        push_candidate(&mut candidates, PathBuf::from(trimmed).join("Resolve.exe"), None);
                    }
                }
            }
        }
        if let Ok(app_path_key) = root_hive.open_subkey(r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Resolve.exe") {
            if let Ok(exe_s) = app_path_key.get_value::<String, _>("") {
                let trimmed = exe_s.trim().trim_matches('"');
                if !trimmed.is_empty() {
                    push_candidate(&mut candidates, PathBuf::from(trimmed), None);
                }
            }
        }
    }

    push_candidate(
        &mut candidates,
        PathBuf::from(r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe"),
        None,
    );

    if let Some((exe, reg_label)) = candidates.into_iter().find(|(p, _)| p.is_file()) {
        info.installed = true;

        // 1:1 parity with src/osdoc.py: fraunhofer_aac.dll is only bundled with Studio
        if exe.parent().is_some_and(|p| p.join("fraunhofer_aac.dll").is_file()) {
            info.edition = ResolveEdition::Studio;
        }
        if info.edition == ResolveEdition::Unknown {
            if let Some(lbl) = reg_label {
                let lower = lbl.to_lowercase();
                if lower.contains("studio") {
                    info.edition = ResolveEdition::Studio;
                } else if lower.contains("davinci resolve") {
                    info.edition = ResolveEdition::Free;
                }
            }
        }

        // Fast Win32 PE version lookup (zero PowerShell spawn)
        let mut got_version = false;
        if let Some((maj, min, _, _)) = os::windows::get_file_version_quad(&exe) {
            info.is_21_1_or_newer = (maj > 21) || (maj == 21 && min >= 1);
            got_version = true;
        }

        // Fallback to PowerShell VersionInfo only if version or edition is still unresolved
        if !got_version || info.edition == ResolveEdition::Unknown {
            let escaped = exe.to_string_lossy().replace('\'', "''");
            let cmd = format!(
                "(Get-Item -LiteralPath '{}').VersionInfo | Select-Object -Property ProductName,ProductVersion | ConvertTo-Json",
                escaped
            );
            let mut process = os::create_hidden_command("powershell");
            process.args(["-NoProfile", "-NonInteractive", "-Command", &cmd]);
            if let Ok(out) = process.output() {
                let text = String::from_utf8_lossy(&out.stdout);
                let lower = text.to_lowercase();
                if info.edition == ResolveEdition::Unknown {
                    if lower.contains("studio") {
                        info.edition = ResolveEdition::Studio;
                    } else if lower.contains("davinci resolve") {
                        info.edition = ResolveEdition::Free;
                    }
                }
                if !got_version {
                    for line in text.lines() {
                        if line.contains("ProductVersion") {
                            if let Some((_, v)) = line.split_once(':') {
                                let clean = v.trim().trim_matches(|c| c == '"' || c == ',' || c == '\'');
                                info.is_21_1_or_newer = is_version_at_least_21_1(clean);
                            }
                        }
                    }
                }
            }
        }
    }

    if info.installed && info.edition == ResolveEdition::Unknown {
        info.edition = ResolveEdition::Free;
    }

    info
}

#[cfg(not(any(target_os = "windows", target_os = "macos", target_os = "linux")))]
fn detect_resolve_info() -> ResolveInfo {
    ResolveInfo {
        installed: false,
        edition: ResolveEdition::Unknown,
        is_21_1_or_newer: false,
    }
}

#[cfg(target_os = "windows")]
fn short_path_or_fallback(target_dir: &Path, fallback: &str) -> String {
    use std::os::windows::ffi::{OsStrExt, OsStringExt};
    #[link(name = "kernel32")]
    extern "system" {
        fn GetShortPathNameW(lpsz_long_path: *const u16, lpsz_short_path: *mut u16, cch_buffer: u32) -> u32;
    }
    let wide: Vec<u16> = target_dir
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let needed = unsafe { GetShortPathNameW(wide.as_ptr(), std::ptr::null_mut(), 0) };
    if needed > 0 {
        let mut buf = vec![0u16; needed as usize];
        let written = unsafe { GetShortPathNameW(wide.as_ptr(), buf.as_mut_ptr(), needed) };
        if written > 0 && (written as usize) < buf.len() {
            let os_s = std::ffi::OsString::from_wide(&buf[..written as usize]);
            return os_s.to_string_lossy().replace('\\', "/");
        }
    }
    fallback.to_string()
}

#[cfg(not(target_os = "windows"))]
fn short_path_or_fallback(_target_dir: &Path, fallback: &str) -> String {
    fallback.to_string()
}

/// Generates the BadWords Bridge Lua script with target_dir and short path templated
pub fn generate_davinci_bridge(target_dir: &Path) -> String {
    let clean_target = target_dir.to_string_lossy().replace('\\', "/");
    let short_target = short_path_or_fallback(target_dir, &clean_target);
    BRIDGE_LUA_CODE
        .replace("__BADWORDS_INSTALL_DIR__", &clean_target)
        .replace("__BADWORDS_SHORT_INSTALL_DIR__", &short_target)
}

/// Deploys DaVinci Resolve scripts:
/// - Studio: installs BadWords.py; removes BadWords Bridge.lua (native external scripting used)
/// - Free / Unknown: installs BadWords.py (harmless in Free 21.1+, protects Unknown macOS bundles) and BadWords Bridge.lua
pub fn deploy_davinci_wrapper(target_dir: &Path, sender: &EventSender) -> bool {
    let resolve_dirs = resolve_script_dirs();
    let res_info = detect_resolve_info();

    let is_studio = res_info.edition == ResolveEdition::Studio;

    emit_log(
        sender,
        "INFO",
        &format!(
            "DaVinci Resolve: installed={}, edition={:?}, is_21_1+={}",
            res_info.installed, res_info.edition, res_info.is_21_1_or_newer
        ),
    );

    // Ensure dedicated bridge mailbox directory inside target_dir exists
    let _ = fs::create_dir_all(target_dir.join("bridge"));

    // 1. Clean up legacy wrappers across all candidate paths first
    for r_dir in &resolve_dirs {
        for leg in LEGACY_WRAPPER_NAMES {
            let leg_path = r_dir.join(leg);
            if leg_path.exists() {
                let _ = fs::remove_file(&leg_path);
            }
        }
    }

    let wrapper_code = generate_davinci_wrapper(target_dir);
    let mut any_deployed = false;

    if is_studio {
        // -- STUDIO EDITION ------------------------------------------------------------
        // 1. BadWords Bridge.lua MUST NOT be installed on standard Studio dirs (remove if present),
        //    but NEVER delete it inside a Mac App Store sandbox container (/Library/Containers/).
        // 2. BadWords.py MUST be installed for native scripting.
        for r_dir in &resolve_dirs {
            let dir_norm = r_dir.to_string_lossy().replace('\\', "/");
            if dir_norm.contains("/Library/Containers/") {
                continue;
            }
            let bridge_path = r_dir.join("BadWords Bridge.lua");
            if bridge_path.exists() {
                let _ = fs::remove_file(&bridge_path);
                emit_log(
                    sender,
                    "OK",
                    &format!(
                        "Removed BadWords Bridge.lua (Studio edition uses native scripting): {}",
                        bridge_path.display()
                    ),
                );
            }
        }

        for r_dir in &resolve_dirs {
            let _ = fs::create_dir_all(r_dir);
            let wrapper_path = r_dir.join("BadWords.py");
            if fs::write(&wrapper_path, &wrapper_code).is_ok() {
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = fs::set_permissions(&wrapper_path, fs::Permissions::from_mode(0o755));
                }
                emit_log(
                    sender,
                    "OK",
                    &format!("DaVinci wrapper created at: {}", wrapper_path.display()),
                );
                any_deployed = true;
                break; // Primary dir deployed
            }
        }
    } else {
        // ── FREE EDITION (or Unknown) ──────────────────────────────────────────────────
        // 1. BadWords.py: always deployed in primary dir (never deleted based on edition)
        // 2. BadWords Bridge.lua: ALWAYS installed for Free / Unknown
        for r_dir in &resolve_dirs {
            let _ = fs::create_dir_all(r_dir);
            let wrapper_path = r_dir.join("BadWords.py");
            if fs::write(&wrapper_path, &wrapper_code).is_ok() {
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = fs::set_permissions(&wrapper_path, fs::Permissions::from_mode(0o755));
                }
                emit_log(
                    sender,
                    "OK",
                    &format!("DaVinci wrapper created at: {}", wrapper_path.display()),
                );
                break;
            }
        }

        // Deploy BadWords Bridge.lua (ALWAYS for Free)
        let bridge_code = generate_davinci_bridge(target_dir);
        for r_dir in &resolve_dirs {
            let _ = fs::create_dir_all(r_dir);
            let bridge_path = r_dir.join("BadWords Bridge.lua");
            if fs::write(&bridge_path, &bridge_code).is_ok() {
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = fs::set_permissions(&bridge_path, fs::Permissions::from_mode(0o755));
                }
                emit_log(
                    sender,
                    "OK",
                    &format!("DaVinci bridge created at: {}", bridge_path.display()),
                );
                any_deployed = true;
                break; // Primary dir deployed
            }
        }
    }

    if any_deployed {
        return true;
    }

    emit_log(
        sender,
        "WARN",
        "DaVinci Resolve directory not found; please launch DaVinci once to create scripts folder.",
    );
    false
}

/// Removes all BadWords wrappers and legacy variations from all DaVinci Resolve script directories
pub fn remove_davinci_wrappers(sender: &EventSender) {
    let resolve_dirs = resolve_script_dirs();
    for r_dir in &resolve_dirs {
        for leg in LEGACY_WRAPPER_NAMES {
            let p = r_dir.join(leg);
            if p.exists() {
                let _ = fs::remove_file(&p);
                emit_log(
                    sender,
                    "OK",
                    &format!("Removed DaVinci wrapper: {}", p.display()),
                );
            }
        }
        let b = r_dir.join("BadWords Bridge.lua");
        if b.exists() {
            let _ = fs::remove_file(&b);
            emit_log(
                sender,
                "OK",
                &format!("Removed DaVinci bridge: {}", b.display()),
            );
        }
    }
}


#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    #[test]
    fn test_generate_davinci_wrapper_template_and_isolation() {
        let p = PathBuf::from(r"C:\Users\Test\BadWords");
        let generated = generate_davinci_wrapper(&p);
        assert!(generated.contains("C:/Users/Test/BadWords"));
        assert!(!generated.contains("__BADWORDS_INSTALL_DIR__"));
        assert!(!generated.contains("ctypes.CDLL(os.path.join(_bin_p"));
        assert!(generated.contains("PYTHONNOUSERSITE"));
    }

    #[test]
    fn test_generate_davinci_bridge_replaces_both_placeholders() {
        let p = PathBuf::from(r"C:\Users\Test\BadWords");
        let generated = generate_davinci_bridge(&p);
        assert!(generated.contains("C:/Users/Test/BadWords"));
        assert!(!generated.contains("__BADWORDS_INSTALL_DIR__"));
        assert!(!generated.contains("__BADWORDS_SHORT_INSTALL_DIR__"));
    }
}
