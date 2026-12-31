// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Path safety guards, whitelist cleanup, and progress-tracked copy/delete helpers.

use crate::state::{emit_log, emit_progress_sub, EventSender};
use std::fs;
use std::path::{Path, PathBuf};

/// Recursively collects all files in a directory tree with relative paths and byte sizes
fn collect_all_files(dir: &Path, base: &Path) -> Vec<(PathBuf, PathBuf, u64)> {
    let mut result = Vec::new();
    if let Ok(entries) = fs::read_dir(dir) {
        for entry in entries.flatten() {
            let p = entry.path();
            let rel = p.strip_prefix(base).unwrap_or(&p).to_path_buf();
            if p.is_dir() {
                result.extend(collect_all_files(&p, base));
            } else if p.is_file() || p.is_symlink() {
                let size = p.metadata().map(|m| m.len()).unwrap_or(0);
                result.push((p, rel, size));
            }
        }
    }
    result
}

/// Recursively copies a directory tree with continuous live progress
pub(super) fn copy_dir_with_progress(
    src: &Path,
    dst: &Path,
    start_pct: i32,
    end_pct: i32,
    title: &str,
    sender: &EventSender,
) -> std::io::Result<()> {
    fs::create_dir_all(dst)?;
    let files = collect_all_files(src, src);
    let total_bytes: u64 = files.iter().map(|(_, _, s)| *s).sum();
    let total_files = files.len();
    let mut copied_bytes: u64 = 0;
    let mut last_emit = std::time::Instant::now();

    for (idx, (src_file, rel_path, file_size)) in files.into_iter().enumerate() {
        let target_file = dst.join(&rel_path);
        if let Some(parent) = target_file.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let _ = fs::copy(&src_file, &target_file);
        copied_bytes += file_size;

        if last_emit.elapsed() > std::time::Duration::from_millis(40) || idx + 1 == total_files {
            let frac = if total_bytes > 0 {
                (copied_bytes as f32 / total_bytes as f32).clamp(0.0, 1.0)
            } else {
                ((idx + 1) as f32 / total_files.max(1) as f32).clamp(0.0, 1.0)
            };
            let main_pct = start_pct + ((end_pct - start_pct) as f32 * frac) as i32;
            let sub_pct = (frac * 100.0) as i32;
            let copied_mb = (copied_bytes as f64) / 1_048_576.0;
            let total_mb = (total_bytes as f64) / 1_048_576.0;
            let details = if total_mb > 0.1 {
                format!(
                    "Copying: {} ({:.1}/{:.1} MB)",
                    rel_path.display(),
                    copied_mb,
                    total_mb
                )
            } else {
                format!(
                    "Copying: {} ({}/{})",
                    rel_path.display(),
                    idx + 1,
                    total_files
                )
            };
            emit_progress_sub(sender, main_pct as u32, sub_pct as u32, title, &details);
            last_emit = std::time::Instant::now();
        }
    }
    Ok(())
}

/// Checks if a directory is a protected OS root, system directory, or top-level user folder
pub fn is_unsafe_dir_to_delete(dir: &Path) -> bool {
    let clean_str = dir.to_string_lossy().trim().to_string();
    if clean_str.is_empty() || clean_str == "." || clean_str == ".." {
        return true;
    }

    let normalized = clean_str.replace('\\', "/");
    let lower = normalized.to_lowercase();
    let segments: Vec<&str> = lower.split('/').filter(|s| !s.is_empty()).collect();

    if segments.is_empty() {
        return true;
    }

    // Windows drive prefix detection: e.g. "c:" or "d:"
    let has_drive_prefix = segments[0].len() == 2
        && segments[0].ends_with(':')
        && segments[0].chars().next().map(|c| c.is_ascii_alphabetic()).unwrap_or(false);

    if has_drive_prefix {
        // Just the drive root: "C:" or "D:/"
        if segments.len() <= 1 {
            return true;
        }
    } else {
        // Unix root-level folders: e.g. "/", "/usr", "/home", "/etc", "/Applications", "/Library"
        if segments.len() <= 1 {
            return true;
        }
    }

    // Protect OS root directories and standard system folders
    let protected_roots = [
        "c:/windows", "c:/program files", "c:/program files (x86)",
        "c:/users", "c:/programdata", "c:/recovery", "c:/system volume information",
        "/usr", "/home", "/etc", "/var", "/root", "/boot", "/bin", "/sbin",
        "/opt", "/tmp", "/dev", "/proc", "/sys", "/applications", "/library",
        "/system", "/volumes", "/users"
    ];
    for pr in protected_roots {
        if lower == pr || lower == format!("{}/", pr) {
            return true;
        }
    }

    // User home directory protection: e.g. "/home/username", "/Users/username", "C:/Users/username"
    if (lower.starts_with("/home/") && segments.len() == 2)
        || (lower.starts_with("/users/") && segments.len() == 2)
        || (has_drive_prefix && lower.starts_with(&format!("{}/users/", segments[0])) && segments.len() == 3)
    {
        return true;
    }

    // Dynamic checks against dirs crate
    if let Some(home) = dirs::home_dir() {
        if dir == home || dir == home.as_path() {
            return true;
        }
    }
    if let Some(dt) = dirs::desktop_dir() {
        if dir == dt || dir == dt.as_path() {
            return true;
        }
    }
    if let Some(doc) = dirs::document_dir() {
        if dir == doc || dir == doc.as_path() {
            return true;
        }
    }
    if let Some(dl) = dirs::download_dir() {
        if dir == dl || dir == dl.as_path() {
            return true;
        }
    }
    if let Some(pic) = dirs::picture_dir() {
        if dir == pic || dir == pic.as_path() {
            return true;
        }
    }
    if let Some(vid) = dirs::video_dir() {
        if dir == vid || dir == vid.as_path() {
            return true;
        }
    }
    if let Some(aud) = dirs::audio_dir() {
        if dir == aud || dir == aud.as_path() {
            return true;
        }
    }
    // Protect AppData, Roaming, Local, Config, and Cache system folders
    if let Some(data_local) = dirs::data_local_dir() {
        if dir == data_local || dir == data_local.as_path() {
            return true;
        }
    }
    if let Some(config) = dirs::config_dir() {
        if dir == config || dir == config.as_path() {
            return true;
        }
    }
    if let Some(data) = dirs::data_dir() {
        if dir == data || dir == data.as_path() {
            return true;
        }
    }
    if let Some(cache) = dirs::cache_dir() {
        if dir == cache || dir == cache.as_path() {
            return true;
        }
    }

    // Protect any directory named after system/user app folders
    let lower_name = segments.last().copied().unwrap_or_default();

    let protected_dir_names = [
        "local", "roaming", "locallow", "appdata", "application support",
        "program files", "program files (x86)", "programdata", "users",
        "windows", "system32", "syswow64", "documents and settings",
        "desktop", "documents", "downloads", "pictures", "videos", "music",
        "etc", "usr", "var", "bin", "sbin", "opt", "home", "root", "tmp", "temp",
        "share", ".local", ".config", "library", "applications", "system"
    ];

    if protected_dir_names.contains(&lower_name) {
        return true;
    }

    false
}

/// Strict check: verifies that dir is a genuine BadWords directory before deleting
pub fn is_legitimate_badwords_dir(dir: &Path) -> bool {
    if is_unsafe_dir_to_delete(dir) {
        return false;
    }
    let clean_str = dir.to_string_lossy();
    let normalized = clean_str.replace('\\', "/");
    let lower_name = normalized
        .split('/')
        .filter(|s| !s.is_empty())
        .last()
        .map(|s| s.to_lowercase())
        .unwrap_or_default();

    // The directory name itself MUST contain "badwords" (e.g. BadWords, BadWords FILES, badwords)
    if !lower_name.contains("badwords") {
        return false;
    }

    // Failsafe: if directory contains other major third-party apps, refuse to delete!
    let prohibited_neighbors = [
        "microsoft", "bravesoftware", "google", "ubisoft", "steam",
        "epic games", "mozilla", "discord", "packages"
    ];
    if let Ok(entries) = fs::read_dir(dir) {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_lowercase();
            if prohibited_neighbors.iter().any(|&p| name == p || name.contains(p)) {
                return false;
            }
        }
    }

    true
}

/// Recursively deletes a directory with continuous live progress
pub(super) fn delete_dir_with_progress(
    dir: &Path,
    start_pct: i32,
    end_pct: i32,
    title: &str,
    sender: &EventSender,
) {
    if !dir.exists() {
        return;
    }
    if is_unsafe_dir_to_delete(dir) || !is_legitimate_badwords_dir(dir) {
        emit_log(
            sender,
            "ERROR",
            &format!(
                "Safety block: Refusing to delete protected or non-BadWords directory: {}",
                dir.display()
            ),
        );
        return;
    }
    let files = collect_all_files(dir, dir);
    let total_items = files.len();
    let mut last_emit = std::time::Instant::now();

    for (idx, (file_path, rel_path, _)) in files.into_iter().enumerate() {
        let _ = fs::remove_file(&file_path);

        if last_emit.elapsed() > std::time::Duration::from_millis(30) || idx + 1 == total_items {
            let frac = ((idx + 1) as f32 / total_items.max(1) as f32).clamp(0.0, 1.0);
            let main_pct = start_pct + ((end_pct - start_pct) as f32 * frac) as i32;
            let sub_pct = (frac * 100.0) as i32;
            let details = format!(
                "Removing: {} ({}/{})",
                rel_path.display(),
                idx + 1,
                total_items
            );
            emit_progress_sub(sender, main_pct as u32, sub_pct as u32, title, &details);
            last_emit = std::time::Instant::now();
        }
    }
    let _ = fs::remove_dir_all(dir);
}

/// Recursively copies a directory tree
pub(super) fn copy_dir_all(src: impl AsRef<Path>, dst: impl AsRef<Path>) -> std::io::Result<()> {
    fs::create_dir_all(&dst)?;
    for entry in fs::read_dir(src)? {
        let entry = entry?;
        let file_type = entry.file_type()?;
        let dest_path = dst.as_ref().join(entry.file_name());
        if file_type.is_dir() {
            copy_dir_all(entry.path(), dest_path)?;
        } else {
            let _ = fs::copy(entry.path(), dest_path);
        }
    }
    Ok(())
}

/// Marks v4 migration complete so the one-time milestone notice is not shown for setups performed by the official installer
pub(super) fn mark_v4_complete(target_dir: &Path) {
    let _ = fs::write(target_dir.join(".v4_migration_notified"), "1\n");
    let _ = fs::write(target_dir.join("src").join(".v4_migration_notified"), "1\n");
    for settings_path in [
        target_dir.join("settings.json"),
        target_dir.join("src").join("settings.json"),
    ] {
        if settings_path.is_file() {
            if let Ok(content) = fs::read_to_string(&settings_path) {
                if let Ok(mut json_val) = serde_json::from_str::<serde_json::Value>(&content) {
                    if let Some(obj) = json_val.as_object_mut() {
                        obj.insert(
                            "v4_migration_notified".to_string(),
                            serde_json::Value::Bool(true),
                        );
                        if let Ok(serialized) = serde_json::to_string_pretty(&json_val) {
                            let _ = fs::write(&settings_path, serialized);
                        }
                    }
                }
            }
        }
    }
}

pub const WHITELIST_APP_SUBDIRS: &[&str] = &[
    "api",
    "config",
    "engine",
    "gui",
    "handlers",
    "i18n",
    "startup",
    "assets",
    "setupfiles",
    "__pycache__",
    "bridge",
];

pub const WHITELIST_APP_ROOT_FILES: &[&str] = &[
    "main.py",
    "algorithms.py",
    "assembler.py",
    "osdoc.py",
    "updater.py",
    ".version",
    "BadWords.py",
    "config.py",
    "gui.py",
    "resolve_handler.py",
    "audio_engine.py",
    "BadWords_Launcher.py",
    "transcribe.py",
    "timeline.py",
    "silence.py",
    "audio.py",
    "BadWords.lua",
    "Badwords.py",
    "BadWords (Linux).py",
    "BadWords (Mac).py",
    "BadWords (macOS).py",
    "BadWords (Windows).py",
    "interface.py",
    "whisper_net.py",
];

/// Returns true if target_dir or its direct parent contains a .git directory.
pub fn is_git_repo_dir(target_dir: &Path) -> bool {
    target_dir.join(".git").exists()
        || target_dir
            .parent()
            .is_some_and(|p| p.join(".git").exists())
}

/// Strictly verifies that target_dir has an unmistakable BadWords installation signature.
pub fn has_badwords_install_signature(target_dir: &Path) -> bool {
    let has_main =
        target_dir.join("main.py").is_file() || target_dir.join("src").join("main.py").is_file();
    let has_core = target_dir.join("osdoc.py").is_file()
        || target_dir.join("gui").join("main_window.py").is_file()
        || target_dir.join("src").join("osdoc.py").is_file();
    has_main && has_core
}

/// Strictly removes ONLY whitelisted BadWords application code/asset entries directly
/// inside target_dir. Never uses a blacklist, never touches parent directories, and
/// 100% preserves user settings, models, saves, temp, venv, native launchers, and user files.
pub fn clean_badwords_code_whitelist(
    target_dir: &Path,
    skip_exe: Option<&Path>,
    allow_git_for_test: bool,
) -> Result<(Vec<PathBuf>, Vec<String>), String> {
    if !target_dir.is_dir() {
        return Ok((Vec::new(), Vec::new()));
    }

    if is_unsafe_dir_to_delete(target_dir) {
        return Err(format!(
            "Safety block: Refusing to clean protected system directory: {}",
            target_dir.display()
        ));
    }

    if !allow_git_for_test && is_git_repo_dir(target_dir) {
        return Err(format!(
            "Safety block: Refusing to clean development .git repository: {}",
            target_dir.display()
        ));
    }

    if !has_badwords_install_signature(target_dir) {
        // Brand-new, empty, or unverified folder: skip cleaning without deleting anything.
        return Ok((Vec::new(), Vec::new()));
    }

    let mut removed = Vec::new();
    let mut warnings = Vec::new();
    let skip_canon = skip_exe.and_then(|p| fs::canonicalize(p).ok());

    for subdir in WHITELIST_APP_SUBDIRS {
        let p = target_dir.join(subdir);
        if fs::symlink_metadata(&p).is_ok_and(|m| m.file_type().is_symlink()) {
            continue;
        }
        if p.is_dir() {
            match fs::remove_dir_all(&p) {
                Ok(()) => removed.push(p),
                Err(e) => warnings.push(format!(
                    "Could not fully remove '{}' (possibly locked by running BadWords): {}",
                    p.display(),
                    e
                )),
            }
        }
    }

    for fname in WHITELIST_APP_ROOT_FILES {
        let p = target_dir.join(fname);
        if let Some(ref sk) = skip_canon {
            if fs::canonicalize(&p).ok().as_ref() == Some(sk) {
                continue;
            }
        }
        let meta = match fs::symlink_metadata(&p) {
            Ok(m) => m,
            Err(_) => continue,
        };
        if meta.is_file() || meta.file_type().is_symlink() {
            match fs::remove_file(&p) {
                Ok(()) => removed.push(p),
                Err(e) => warnings.push(format!(
                    "Could not remove '{}' (possibly locked by running BadWords): {}",
                    p.display(),
                    e
                )),
            }
        }
    }

    Ok((removed, warnings))
}

/// Cleanly removes obsolete BadWords code entries from target_dir using a strict whitelist,
/// while 100% preserving personal user settings, models, saves, temp, venv, launchers, and user files.
pub(super) fn clean_wipe_target_dir(target_dir: &Path, sender: &EventSender) {
    if !target_dir.is_dir() {
        return;
    }

    emit_log(
        sender,
        "INFO",
        "Refreshing application code (strict whitelist; preserving user data, models, saves, temp & launchers)...",
    );

    let cur_exe = std::env::current_exe().ok();
    match clean_badwords_code_whitelist(target_dir, cur_exe.as_deref(), false) {
        Ok((removed, warnings)) => {
            for w in warnings {
                emit_log(sender, "WARN", &w);
            }
            emit_log(
                sender,
                "OK",
                &format!(
                    "Application code refreshed ({} obsolete entries cleaned).",
                    removed.len()
                ),
            );
        }
        Err(err_msg) => {
            emit_log(sender, "ERROR", &err_msg);
        }
    }
}

/// Normalizes a path lexically (resolving `.`/`..` and making relative paths absolute
/// against `current_dir`) and canonicalizes existing ancestors for safe overlap checks.
fn normalize_path_for_compare(path: &Path) -> String {
    let base = if path.is_absolute() {
        path.to_path_buf()
    } else if let Ok(cwd) = std::env::current_dir() {
        cwd.join(path)
    } else {
        path.to_path_buf()
    };

    let resolved = if base.exists() {
        fs::canonicalize(&base).unwrap_or(base)
    } else {
        let mut tail: Vec<std::ffi::OsString> = Vec::new();
        let mut cur = base.as_path();
        while !cur.exists() {
            if let Some(name) = cur.file_name() {
                tail.push(name.to_os_string());
            } else {
                break;
            }
            match cur.parent() {
                Some(p) if p != cur => cur = p,
                _ => break,
            }
        }
        let mut out = if cur.exists() {
            fs::canonicalize(cur).unwrap_or_else(|_| cur.to_path_buf())
        } else {
            cur.to_path_buf()
        };
        for comp in tail.into_iter().rev() {
            out.push(comp);
        }
        out
    };

    let mut parts: Vec<String> = Vec::new();
    let mut prefix_or_root = String::new();
    for comp in resolved.components() {
        match comp {
            std::path::Component::Prefix(p) => {
                let s = p.as_os_str().to_string_lossy().replace('\\', "/");
                prefix_or_root = s
                    .strip_prefix("//?/")
                    .map(|r| r.to_string())
                    .unwrap_or(s);
            }
            std::path::Component::RootDir => {
                if !prefix_or_root.ends_with('/') {
                    prefix_or_root.push('/');
                }
            }
            std::path::Component::CurDir => {}
            std::path::Component::ParentDir => {
                parts.pop();
            }
            std::path::Component::Normal(n) => {
                parts.push(n.to_string_lossy().to_string());
            }
        }
    }

    let mut joined = format!("{}{}", prefix_or_root, parts.join("/"));
    while joined.len() > 1 && joined.ends_with('/') && !joined.ends_with(":/") {
        joined.pop();
    }
    if cfg!(windows) {
        joined.to_ascii_lowercase()
    } else {
        joined
    }
}

// INVARIANT (Point 20): Reject move/reset cleanup when two directories are identical
// or one is nested inside the other (e.g. BadWords -> BadWords/BadWords).
pub fn is_same_or_nested_dir(a: &Path, b: &Path) -> bool {
    let norm_a = normalize_path_for_compare(a);
    let norm_b = normalize_path_for_compare(b);
    if norm_a.is_empty() || norm_b.is_empty() {
        return false;
    }
    if norm_a == norm_b {
        return true;
    }
    let prefix_a = if norm_a.ends_with('/') {
        norm_a.clone()
    } else {
        format!("{}/", norm_a)
    };
    let prefix_b = if norm_b.ends_with('/') {
        norm_b.clone()
    } else {
        format!("{}/", norm_b)
    };
    norm_b.starts_with(&prefix_a) || norm_a.starts_with(&prefix_b)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_is_unsafe_dir_to_delete() {
        assert!(is_unsafe_dir_to_delete(Path::new("")));
        assert!(is_unsafe_dir_to_delete(Path::new(".")));
        assert!(is_unsafe_dir_to_delete(Path::new("..")));

        #[cfg(unix)]
        {
            assert!(is_unsafe_dir_to_delete(Path::new("/")));
            assert!(is_unsafe_dir_to_delete(Path::new("/usr")));
            assert!(is_unsafe_dir_to_delete(Path::new("/home")));
            assert!(is_unsafe_dir_to_delete(Path::new("/etc")));
            assert!(is_unsafe_dir_to_delete(Path::new("/var")));
            assert!(is_unsafe_dir_to_delete(Path::new("/tmp")));
            assert!(is_unsafe_dir_to_delete(Path::new("/root")));
        }

        if let Some(home) = dirs::home_dir() {
            assert!(is_unsafe_dir_to_delete(&home));
        }
        if let Some(dt) = dirs::desktop_dir() {
            assert!(is_unsafe_dir_to_delete(&dt));
        }

        // Subdirectories of valid paths should NOT be marked unsafe
        #[cfg(unix)]
        {
            assert!(!is_unsafe_dir_to_delete(Path::new("/opt/BadWords/app")));
            assert!(!is_unsafe_dir_to_delete(Path::new(
                "/tmp/test_bw_dir/BadWords"
            )));
        }
    }

    #[test]
    fn test_is_legitimate_badwords_dir_cross_platform() {
        // System and user root directories must NEVER be deemed legitimate BadWords directories
        assert!(!is_legitimate_badwords_dir(Path::new("/")));
        assert!(!is_legitimate_badwords_dir(Path::new("/usr")));
        assert!(!is_legitimate_badwords_dir(Path::new("/home")));
        assert!(!is_legitimate_badwords_dir(Path::new("/home/user")));
        assert!(!is_legitimate_badwords_dir(Path::new("/home/user/.local/share")));
        assert!(!is_legitimate_badwords_dir(Path::new("/home/user/.config")));
        assert!(!is_legitimate_badwords_dir(Path::new("/Applications")));
        assert!(!is_legitimate_badwords_dir(Path::new("/Library/Application Support")));
        assert!(!is_legitimate_badwords_dir(Path::new(r"C:\Users\User\AppData\Local")));
        assert!(!is_legitimate_badwords_dir(Path::new(r"C:\Users\User\AppData\Roaming")));
        assert!(!is_legitimate_badwords_dir(Path::new(r"C:\Program Files")));
        assert!(!is_legitimate_badwords_dir(Path::new(r"C:\ProgramData")));

        // Legitimate BadWords directories containing "badwords"
        assert!(is_legitimate_badwords_dir(Path::new("/home/user/.local/share/BadWords")));
        assert!(is_legitimate_badwords_dir(Path::new("/Applications/BadWords")));
        assert!(is_legitimate_badwords_dir(Path::new("/tmp/test/BadWords")));
        assert!(is_legitimate_badwords_dir(Path::new(r"C:\Users\User\AppData\Local\BadWords")));
        assert!(is_legitimate_badwords_dir(Path::new(r"C:\Users\GoldenImage\AppData\Local\BadWords")));
        assert!(is_legitimate_badwords_dir(Path::new(r"C:\Program Files\BadWords")));
        assert!(is_legitimate_badwords_dir(Path::new(r"D:\BadWords FILES")));
        assert!(is_legitimate_badwords_dir(Path::new("/Users/username/Library/Application Support/BadWords")));

        // Bare drives must never be deleted
        assert!(!is_legitimate_badwords_dir(Path::new(r"C:\")));
        assert!(!is_legitimate_badwords_dir(Path::new(r"D:\")));
        assert!(!is_legitimate_badwords_dir(Path::new("C:")));

        // Third-party contamination check: if a directory contains another app like BraveSoftware, reject it!
        let temp_test_dir = std::env::temp_dir().join("test_badwords_safety_guard");
        let _ = fs::create_dir_all(&temp_test_dir);
        let contaminated_sub = temp_test_dir.join("BraveSoftware");
        let _ = fs::create_dir_all(&contaminated_sub);
        assert!(!is_legitimate_badwords_dir(&temp_test_dir));
        let _ = fs::remove_dir_all(&temp_test_dir);
    }

    #[test]
    fn test_clean_badwords_code_whitelist_preserves_user_and_custom_dir() {
        let root = std::env::temp_dir().join("badwords_test_whitelist_root");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::create_dir_all(&root);

        let parent_file = root.join("important_user_file.txt");
        fs::write(&parent_file, "do not touch").unwrap();

        for folder_name in ["BadWords", "BW_custom"] {
            let inst = root.join(folder_name);
            fs::create_dir_all(inst.join("gui")).unwrap();
            fs::create_dir_all(inst.join("api")).unwrap();
            fs::create_dir_all(inst.join("models")).unwrap();
            fs::create_dir_all(inst.join("saves")).unwrap();
            fs::create_dir_all(inst.join("temp")).unwrap();
            fs::create_dir_all(inst.join("venv").join("bin")).unwrap();
            fs::create_dir_all(inst.join("my_videos")).unwrap();

            // BadWords code files (whitelisted for refresh)
            fs::write(inst.join("main.py"), "# main").unwrap();
            fs::write(inst.join("osdoc.py"), "# osdoc").unwrap();
            fs::write(inst.join(".version"), "4.0.1\n").unwrap();
            fs::write(inst.join("gui").join("stale_file.py"), "# stale").unwrap();
            fs::write(inst.join("api").join("old_api.py"), "# old").unwrap();

            // Protected launchers, runtime data, and personal user files
            fs::write(inst.join("BadWords"), "elf").unwrap();
            fs::write(inst.join("BadWords.exe"), "pe").unwrap();
            fs::write(inst.join("badwords-installer"), "inst").unwrap();
            fs::write(inst.join("settings.json"), "{\"ok\":1}").unwrap();
            fs::write(inst.join("user.json"), "{\"ok\":1}").unwrap();
            fs::write(inst.join("models").join("dummy"), "model").unwrap();
            fs::write(inst.join("saves").join("dummy.bws"), "save").unwrap();
            fs::write(inst.join("temp").join("active.wav"), "wav").unwrap();
            fs::write(inst.join("venv").join("bin").join("python"), "py").unwrap();
            fs::write(inst.join("my_videos").join("clip.mp4"), "video").unwrap();
            fs::write(inst.join("notes.txt"), "personal notes").unwrap();

            let res = clean_badwords_code_whitelist(&inst, None, true).unwrap();
            assert!(!res.0.is_empty());

            // Obsolete code removed
            assert!(!inst.join("gui").exists());
            assert!(!inst.join("api").exists());
            assert!(!inst.join("main.py").exists());
            assert!(!inst.join("osdoc.py").exists());
            assert!(!inst.join(".version").exists());

            // Everything else 100% preserved
            assert!(inst.join("BadWords").is_file());
            assert!(inst.join("BadWords.exe").is_file());
            assert!(inst.join("badwords-installer").is_file());
            assert!(inst.join("settings.json").is_file());
            assert!(inst.join("user.json").is_file());
            assert!(inst.join("models").join("dummy").is_file());
            assert!(inst.join("saves").join("dummy.bws").is_file());
            assert!(inst.join("temp").join("active.wav").is_file());
            assert!(inst.join("venv").join("bin").join("python").is_file());
            assert!(inst.join("my_videos").join("clip.mp4").is_file());
            assert!(inst.join("notes.txt").is_file());
            assert!(parent_file.is_file());
        }

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn test_clean_badwords_code_whitelist_blocks_unsafe_git_and_unverified() {
        // 1. Unsafe system directory (Desktop / Root)
        if let Some(dt) = dirs::desktop_dir() {
            assert!(clean_badwords_code_whitelist(&dt, None, true).is_err());
        }

        // 2. .git repository guard (direct and parent)
        let git_root = std::env::temp_dir().join("badwords_test_git_guard");
        let _ = fs::remove_dir_all(&git_root);
        fs::create_dir_all(git_root.join(".git")).unwrap();
        fs::write(git_root.join("main.py"), "#").unwrap();
        fs::write(git_root.join("osdoc.py"), "#").unwrap();
        assert!(clean_badwords_code_whitelist(&git_root, None, false).is_err());
        assert!(git_root.join("main.py").is_file());

        let child = git_root.join("sub_install");
        fs::create_dir_all(&child).unwrap();
        fs::write(child.join("main.py"), "#").unwrap();
        fs::write(child.join("osdoc.py"), "#").unwrap();
        assert!(clean_badwords_code_whitelist(&child, None, false).is_err());
        assert!(child.join("main.py").is_file());

        // 3. Unverified folder without BadWords signature
        let unverified = std::env::temp_dir().join("badwords_test_unverified_dir");
        let _ = fs::remove_dir_all(&unverified);
        fs::create_dir_all(unverified.join("gui")).unwrap();
        fs::write(unverified.join("gui").join("user_doc.txt"), "keep").unwrap();
        let res = clean_badwords_code_whitelist(&unverified, None, true).unwrap();
        assert!(res.0.is_empty());
        assert!(unverified.join("gui").join("user_doc.txt").is_file());

        let _ = fs::remove_dir_all(&git_root);
        let _ = fs::remove_dir_all(&unverified);
    }
}
