// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Core installation, repair, move, and uninstallation engine
//! Matches setupfiles/setup.py feature-for-feature: System Python detection & auto-installation,
//! GPU detection, venv, pip packages, ffmpeg, libs link, DaVinci Resolve wrappers, and OS standalone integration.

use crate::os::{self, resolve_script_dirs};
use crate::state::{
    emit_complete, emit_log, emit_predownload_state, emit_progress, emit_progress_sub, EventSender,
};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};

pub const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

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
fn copy_dir_with_progress(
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
fn delete_dir_with_progress(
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
fn copy_dir_all(src: impl AsRef<Path>, dst: impl AsRef<Path>) -> std::io::Result<()> {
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
fn mark_v4_complete(target_dir: &Path) {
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

/// Downloads a file over HTTP(S) to the specified destination with live byte progress
fn download_file_with_progress(
    url: &str,
    dest: &Path,
    main_pct: u32,
    status_label: &str,
    details_prefix: &str,
    sender: &EventSender,
) -> Result<(), String> {
    let resp = ureq::get(url)
        .timeout(std::time::Duration::from_secs(180))
        .call()
        .map_err(|e| format!("Download error from {}: {}", url, e))?;

    let total_bytes = resp
        .header("content-length")
        .and_then(|l| l.parse::<u64>().ok());
    let mut reader = resp.into_reader();
    let mut out = fs::File::create(dest).map_err(|e| {
        format!(
            "Failed to create destination file {}: {}",
            dest.display(),
            e
        )
    })?;

    let mut buffer = [0u8; 64 * 1024];
    let mut downloaded: u64 = 0;
    let mut last_emit = std::time::Instant::now();

    loop {
        use std::io::Read;
        let bytes_read = reader
            .read(&mut buffer)
            .map_err(|e| format!("Read error: {}", e))?;
        if bytes_read == 0 {
            break;
        }
        use std::io::Write;
        out.write_all(&buffer[..bytes_read])
            .map_err(|e| format!("Write error: {}", e))?;
        downloaded += bytes_read as u64;

        if last_emit.elapsed().as_millis() >= 120 {
            last_emit = std::time::Instant::now();
            let mb_down = downloaded as f64 / 1_048_576.0;
            if let Some(total) = total_bytes {
                let mb_total = total as f64 / 1_048_576.0;
                let sub_pct = ((downloaded as f64 / total as f64) * 100.0).clamp(0.0, 100.0) as u32;
                let det = format!("{} ({:.1}/{:.1} MB)", details_prefix, mb_down, mb_total);
                emit_progress_sub(sender, main_pct, sub_pct, status_label, &det);
            } else {
                let det = format!("{} ({:.1} MB downloaded)", details_prefix, mb_down);
                emit_progress_sub(sender, main_pct, 50, status_label, &det);
            }
        }
    }

    emit_progress_sub(
        sender,
        main_pct,
        100,
        status_label,
        &format!("{} (Done)", details_prefix),
    );
    Ok(())
}

/// Converts raw wheel / package filenames into clean, user-friendly names
fn friendly_pkg_name(raw: &str) -> String {
    let lower = raw.to_lowercase();
    if lower.contains("pyside6_essentials") {
        "PySide6 Essentials".to_string()
    } else if lower.contains("pyside6_addons") {
        "PySide6 Addons".to_string()
    } else if lower.contains("pyside6") {
        "PySide6 Framework".to_string()
    } else if lower.contains("cudnn") {
        "NVIDIA cuDNN CUDA 12".to_string()
    } else if lower.contains("cublas") {
        "NVIDIA cuBLAS CUDA 12".to_string()
    } else if lower.contains("faster_whisper") || lower.contains("faster-whisper") {
        "Faster-Whisper AI Engine".to_string()
    } else if lower.contains("ctranslate2") {
        "CTranslate2 Runtime".to_string()
    } else if lower.contains("onnxruntime") {
        "ONNX Runtime Aligner".to_string()
    } else if lower.contains("anyascii") || lower.contains("num2words") {
        "Multilingual CTC Text Engine".to_string()
    } else if lower.contains("huggingface") {
        "HuggingFace Model Downloader".to_string()
    } else if lower.contains("pypdf") {
        "PyPDF Library".to_string()
    } else if lower.contains("shiboken6") {
        "Shiboken6 Core".to_string()
    } else {
        let name = raw.split('-').next().unwrap_or(raw);
        name.trim_end_matches(".whl")
            .trim_end_matches(".tar.gz")
            .to_string()
    }
}

/// Detects transient Windows Defender / antivirus file-lock errors from pip output
pub fn is_transient_pip_lock_error(output: &str) -> bool {
    let lower = output.to_lowercase();
    lower.contains("filenotfounderror")
        || lower.contains("winerror 32")
        || lower.contains("permissionerror")
        || lower.contains("access is denied")
        || lower.contains("used by another process")
}

/// Creates a short isolated temp directory for pip to avoid Windows MAX_PATH and Defender cache collisions
pub fn create_short_pip_tmp_dir() -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        let short_root = PathBuf::from(format!("C:\\bw_t{}", std::process::id()));
        if fs::create_dir_all(&short_root).is_ok() {
            return short_root;
        }
    }
    let fb = std::env::temp_dir().join(format!("bw_p{}", std::process::id()));
    let _ = fs::create_dir_all(&fb);
    fb
}

/// Executes pip install once (inner attempt with isolated short TMP/TEMP); returns (ok, combined_stderr)
fn run_pip_install_attempt(
    py_bin: &Path,
    args: &[&str],
    pip_tmp: &Path,
    main_pct_start: u32,
    main_pct_end: u32,
    status_label: &str,
    default_detail: &str,
    sender: &EventSender,
) -> (bool, String) {
    let mut cmd = os::create_hidden_command(py_bin);
    cmd.env("TMP", pip_tmp);
    cmd.env("TEMP", pip_tmp);
    cmd.args(["-m", "pip", "install", "--no-cache-dir"]);
    for arg in args {
        cmd.arg(arg);
    }
    cmd.stdout(std::process::Stdio::piped());
    cmd.stderr(std::process::Stdio::piped());

    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            emit_log(sender, "ERROR", &format!("Failed to start pip: {}", e));
            return (false, e.to_string());
        }
    };

    let mut stdout = child.stdout.take();
    let mut stderr = child.stderr.take();
    emit_progress_sub(sender, main_pct_start, 0, status_label, default_detail);
    let sender_clone = sender.clone();
    let status_str = status_label.to_string();

    let reader_thread = std::thread::spawn(move || {
        if let Some(ref mut out) = stdout {
            use std::io::Read;
            let mut byte_buf = [0u8; 1024];
            let mut line_buf = String::new();

            while let Ok(n) = out.read(&mut byte_buf) {
                if n == 0 {
                    break;
                }
                for &b in &byte_buf[..n] {
                    if b == b'\n' || b == b'\r' {
                        let line = line_buf.trim();
                        if !line.is_empty() {
                            if line.contains("Downloading") {
                                if let Some(pkg_name) = line.split("Downloading").nth(1) {
                                    let clean_name =
                                        pkg_name.split_whitespace().next().unwrap_or("package");
                                    let friendly = friendly_pkg_name(clean_name);
                                    let size_str = pkg_name
                                        .split('(')
                                        .nth(1)
                                        .and_then(|s| s.split(')').next())
                                        .unwrap_or("");
                                    let current_detail = if !size_str.is_empty() {
                                        format!("Downloading {} ({})", friendly, size_str)
                                    } else {
                                        format!("Downloading {}", friendly)
                                    };
                                    emit_progress_sub(
                                        &sender_clone,
                                        main_pct_start,
                                        0,
                                        &status_str,
                                        &current_detail,
                                    );
                                }
                            } else if line.contains("Collecting") {
                                if let Some(pkg_name) = line.split("Collecting").nth(1) {
                                    let clean_name =
                                        pkg_name.split_whitespace().next().unwrap_or("package");
                                    let friendly = friendly_pkg_name(clean_name);
                                    let current_detail = format!("Collecting {}", friendly);
                                    emit_progress_sub(
                                        &sender_clone,
                                        main_pct_start,
                                        0,
                                        &status_str,
                                        &current_detail,
                                    );
                                }
                            } else if line.contains("Using cached") {
                                if let Some(pkg_name) = line.split("Using cached").nth(1) {
                                    let clean_name =
                                        pkg_name.split_whitespace().next().unwrap_or("package");
                                    let friendly = friendly_pkg_name(clean_name);
                                    let current_detail = format!("Using cached {}", friendly);
                                    emit_progress_sub(
                                        &sender_clone,
                                        main_pct_start,
                                        0,
                                        &status_str,
                                        &current_detail,
                                    );
                                }
                            } else if line.contains("Installing collected packages") {
                                let current_detail =
                                    "Unpacking & configuring Python packages...".to_string();
                                emit_progress_sub(
                                    &sender_clone,
                                    main_pct_end - 1,
                                    0,
                                    &status_str,
                                    &current_detail,
                                );
                            }
                        }
                        line_buf.clear();
                    } else {
                        line_buf.push(b as char);
                    }
                }
            }
        }
    });

    let mut err_output = String::new();
    if let Some(ref mut err) = stderr {
        use std::io::Read;
        let _ = err.read_to_string(&mut err_output);
    }

    let status = child.wait();
    let _ = reader_thread.join();

    match status {
        Ok(st) => (st.success(), err_output),
        Err(e) => {
            emit_log(sender, "ERROR", &format!("pip process error: {}", e));
            (false, e.to_string())
        }
    }
}

/// Executes pip install with live streaming progress updates, short isolated TMP/TEMP,
/// and 1 automatic retry (1.5s backoff) on transient Windows Defender file locks.
fn run_pip_install_streaming(
    py_bin: &Path,
    args: &[&str],
    main_pct_start: u32,
    main_pct_end: u32,
    status_label: &str,
    default_detail: &str,
    sender: &EventSender,
) -> bool {
    let pip_tmp = create_short_pip_tmp_dir();
    let (ok1, err1) = run_pip_install_attempt(
        py_bin,
        args,
        &pip_tmp,
        main_pct_start,
        main_pct_end,
        status_label,
        default_detail,
        sender,
    );
    if ok1 {
        let _ = fs::remove_dir_all(&pip_tmp);
        return true;
    }

    if is_transient_pip_lock_error(&err1) {
        emit_log(
            sender,
            "WARN",
            "Transient file lock detected during pip install (antivirus scan); retrying in 1.5s...",
        );
        std::thread::sleep(std::time::Duration::from_millis(1500));
        let (ok2, err2) = run_pip_install_attempt(
            py_bin,
            args,
            &pip_tmp,
            main_pct_start,
            main_pct_end,
            status_label,
            default_detail,
            sender,
        );
        let _ = fs::remove_dir_all(&pip_tmp);
        if !ok2 && !err2.trim().is_empty() {
            emit_log(sender, "WARN", &format!("pip output: {}", err2.trim()));
        }
        return ok2;
    }

    let _ = fs::remove_dir_all(&pip_tmp);
    if !err1.trim().is_empty() {
        emit_log(sender, "WARN", &format!("pip output: {}", err1.trim()));
    }
    false
}

/// Extracts a ZIP archive to a destination directory using the zip crate
fn extract_zip(archive_path: &Path, destination: &Path) -> std::io::Result<()> {
    let file = fs::File::open(archive_path)?;
    let mut archive = zip::ZipArchive::new(file)?;

    for i in 0..archive.len() {
        let mut file = archive.by_index(i)?;
        let outpath = match file.enclosed_name() {
            Some(path) => destination.join(path),
            None => continue,
        };

        if file.name().ends_with('/') {
            fs::create_dir_all(&outpath)?;
        } else {
            if let Some(p) = outpath.parent() {
                if !p.exists() {
                    fs::create_dir_all(p)?;
                }
            }
            let mut outfile = fs::File::create(&outpath)?;
            std::io::copy(&mut file, &mut outfile)?;
        }

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if let Some(mode) = file.unix_mode() {
                let _ = fs::set_permissions(&outpath, fs::Permissions::from_mode(mode));
            }
        }
    }
    Ok(())
}

/// Finds the system Python executable (Python 3.10 - 3.12 compatible with DaVinci Resolve)
fn find_python() -> Option<String> {
    #[cfg(target_os = "windows")]
    {
        if let Some(p) = os::windows::find_compatible_system_python() {
            return Some(p.to_string_lossy().to_string());
        }
    }

    #[cfg(not(target_os = "windows"))]
    {
        if let Some(standalone) = os::find_standalone_python() {
            return Some(standalone.to_string_lossy().to_string());
        }

        let mut candidates: Vec<String> = Vec::new();
        #[cfg(target_os = "macos")]
        {
            for ver in ["3.12", "3.11", "3.10"] {
                candidates.push(format!("/Library/Frameworks/Python.framework/Versions/{}/bin/python3", ver));
                candidates.push(format!("/opt/homebrew/opt/python@{}/bin/python{}", ver, ver));
                candidates.push(format!("/usr/local/opt/python@{}/bin/python{}", ver, ver));
            }
        }
        for cmd in ["python3.12", "python3.11", "python3.10", "python3", "python"] {
            candidates.push(cmd.to_string());
        }

        for cmd in candidates {
            if os::is_python_venv_capable(&cmd) {
                return Some(cmd);
            }
        }
    }
    None
}

/// Detected hardware acceleration tier and corresponding disk space requirements
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[allow(dead_code)]
pub enum HardwareTier {
    NvidiaCuda,
    VulkanGpu,
    AppleSilicon,
    StandardCpu,
}

impl HardwareTier {
    /// Realistic disk space requirement in Gigabytes factoring in the OS runtime and
    /// detected ASR v2 hardware tier + pre-downloaded default large-v3 + dual ONNX aligners (~3.55 GB).
    pub fn required_gb_for(os_name: &str, tier: HardwareTier) -> f32 {
        match os_name {
            "windows" => match tier {
                HardwareTier::NvidiaCuda => 6.0,
                HardwareTier::VulkanGpu => 5.0,
                HardwareTier::AppleSilicon => 4.6,
                HardwareTier::StandardCpu => 4.8,
            },
            "macos" => match tier {
                HardwareTier::AppleSilicon => 4.6,
                HardwareTier::NvidiaCuda => 5.3,
                HardwareTier::VulkanGpu => 5.0,
                HardwareTier::StandardCpu => 4.8,
            },
            _ => match tier {
                HardwareTier::NvidiaCuda => 5.3,
                HardwareTier::VulkanGpu => 4.6,
                HardwareTier::AppleSilicon => 4.6,
                HardwareTier::StandardCpu => 4.4,
            },
        }
    }

    /// Approximate realistic disk space requirement in Gigabytes for the current platform
    pub fn required_gb(&self) -> f32 {
        #[cfg(target_os = "windows")]
        let current_os = "windows";
        #[cfg(target_os = "macos")]
        let current_os = "macos";
        #[cfg(not(any(target_os = "windows", target_os = "macos")))]
        let current_os = "linux";

        Self::required_gb_for(current_os, *self)
    }

    /// User-friendly hardware identification badge
    pub fn tag(&self) -> &'static str {
        match self {
            HardwareTier::NvidiaCuda => "NVIDIA CUDA",
            HardwareTier::VulkanGpu => "AMD / Intel Vulkan GPU",
            HardwareTier::AppleSilicon => "Apple Silicon",
            HardwareTier::StandardCpu => {
                #[cfg(target_os = "macos")]
                {
                    "Intel CPU"
                }
                #[cfg(not(target_os = "macos"))]
                {
                    "CPU"
                }
            }
        }
    }
}

pub const MIN_NVIDIA_DRIVER_MAJOR: u32 = 525;

/// Parses major driver version from nvidia-smi or /proc/driver/nvidia/version output (e.g. "551.86" -> Some(551)).
pub fn parse_nvidia_driver_major(raw: &str) -> Option<u32> {
    for token in raw.split(|c: char| !c.is_ascii_digit() && c != '.') {
        let trimmed = token.trim_matches('.');
        if let Some((maj_str, _rest)) = trimmed.split_once('.') {
            if let Ok(maj) = maj_str.parse::<u32>() {
                if (300..=999).contains(&maj) {
                    return Some(maj);
                }
            }
        }
    }
    None
}

/// Queries active NVIDIA driver major version via nvidia-smi or Linux /proc/driver/nvidia/version.
pub fn nvidia_driver_major() -> Option<u32> {
    if let Ok(output) = os::create_hidden_command("nvidia-smi")
        .args(["--query-gpu=driver_version", "--format=csv,noheader"])
        .output()
    {
        if output.status.success() {
            if let Some(maj) = parse_nvidia_driver_major(&String::from_utf8_lossy(&output.stdout)) {
                return Some(maj);
            }
        }
    }
    #[cfg(target_os = "linux")]
    if let Ok(proc_ver) = fs::read_to_string("/proc/driver/nvidia/version") {
        if let Some(maj) = parse_nvidia_driver_major(&proc_ver) {
            return Some(maj);
        }
    }
    None
}

/// Parses Darwin kernel release (e.g. "23.3.0" on macOS 14.3) into (major, minor).
#[allow(dead_code)]
pub fn parse_darwin_release_tuple(release: &str) -> Option<(u32, u32)> {
    let mut parts = release.trim().split('.');
    let major = parts.next()?.parse::<u32>().ok()?;
    let minor = parts.next().and_then(|p| p.parse::<u32>().ok()).unwrap_or(0);
    Some((major, minor))
}

/// Returns true when host Darwin kernel corresponds to macOS < 14.4 (Darwin < 23.4).
#[allow(dead_code)]
pub fn is_macos_below_14_4_from_parts(os_name: &str, darwin_release: &str) -> bool {
    if os_name != "macos" {
        return false;
    }
    match parse_darwin_release_tuple(darwin_release) {
        Some((maj, min)) => maj < 23 || (maj == 23 && min < 4),
        None => false,
    }
}

/// Returns true on macOS < 14.4 (Sonoma 14.4 = Darwin 23.4, where Qt 6.12+ _os_sync_wait_on_address exists).
pub fn is_host_macos_below_14_4() -> bool {
    #[cfg(target_os = "macos")]
    {
        if let Ok(out) = os::create_hidden_command("uname").arg("-r").output() {
            if out.status.success() {
                let rel = String::from_utf8_lossy(&out.stdout);
                return is_macos_below_14_4_from_parts("macos", &rel);
            }
        }
    }
    false
}

/// Returns compatible PySide6 pip requirement for target host ("PySide6<6.10" on macOS < 14.4, else "PySide6").
#[allow(dead_code)]
pub fn pyside6_requirement_for_parts(os_name: &str, darwin_release: &str) -> &'static str {
    if is_macos_below_14_4_from_parts(os_name, darwin_release) {
        "PySide6<6.10"
    } else {
        "PySide6"
    }
}

pub fn host_pyside6_requirement() -> &'static str {
    if is_host_macos_below_14_4() {
        "PySide6<6.10"
    } else {
        "PySide6"
    }
}

fn has_nvidia_hardware_candidate() -> bool {
    #[cfg(target_os = "windows")]
    {
        if Path::new(r"C:\Windows\System32\nvcuda.dll").exists()
            || Path::new(r"C:\Windows\System32\nvapi64.dll").exists()
        {
            return true;
        }
        let hklm = winreg::RegKey::predef(winreg::enums::HKEY_LOCAL_MACHINE);
        if let Ok(class_key) = hklm.open_subkey(
            r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
        ) {
            for subkey in class_key.enum_keys().filter_map(|k| k.ok()) {
                if let Ok(dev) = class_key.open_subkey(&subkey) {
                    if let Ok(desc) = dev.get_value::<String, _>("DriverDesc") {
                        if desc.to_lowercase().contains("nvidia") {
                            return true;
                        }
                    }
                }
            }
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        if Path::new("/dev/nvidia0").exists() || Path::new("/proc/driver/nvidia").exists() {
            return true;
        }
        if Path::new("/usr/lib/wsl/lib/libcuda.so.1").exists()
            || Path::new("/usr/lib/wsl/lib/libcuda.so").exists()
        {
            return true;
        }
        if let Ok(output) = os::create_hidden_command("lspci").output() {
            if String::from_utf8_lossy(&output.stdout)
                .to_lowercase()
                .contains("nvidia")
            {
                return true;
            }
        }
        if let Ok(output) = os::create_hidden_command("lshw")
            .args(["-C", "display"])
            .output()
        {
            if String::from_utf8_lossy(&output.stdout)
                .to_lowercase()
                .contains("nvidia")
            {
                return true;
            }
        }
    }
    false
}

/// Detects NVIDIA GPU hardware AND CUDA 12 compatible driver (>= 525).
pub fn detect_nvidia_gpu() -> bool {
    if !has_nvidia_hardware_candidate() {
        return nvidia_driver_major().is_some_and(|maj| maj >= MIN_NVIDIA_DRIVER_MAJOR);
    }
    match nvidia_driver_major() {
        Some(maj) => maj >= MIN_NVIDIA_DRIVER_MAJOR,
        None => {
            #[cfg(target_os = "windows")]
            {
                Path::new(r"C:\Windows\System32\nvcuda.dll").exists()
            }
            #[cfg(not(target_os = "windows"))]
            {
                Path::new("/dev/nvidia0").exists()
                    || Path::new("/proc/driver/nvidia/version").exists()
                    || Path::new("/usr/lib/wsl/lib/libcuda.so.1").exists()
            }
        }
    }
}

/// Minimum dedicated VRAM required for Vulkan FP16 ggml-large-v3.bin (3.1 GB weights +
/// ~1-1.5 GB buffers without Flash Attention + OS/Resolve headroom -> >= 6 GB cards only).
pub const MIN_VULKAN_VRAM_BYTES: u64 = 5_800_000_000;

fn normalize_gpu_tokens(adapter_name: &str) -> Vec<String> {
    let cleaned = adapter_name
        .to_lowercase()
        .replace("(tm)", "")
        .replace("(r)", "");
    cleaned
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
        .map(|s| s.to_string())
        .collect()
}

fn is_discrete_intel_arc_tokens(tokens: &[String]) -> bool {
    for win in tokens.windows(2) {
        if win[0] == "arc" {
            let next = win[1].as_str();
            if next == "pro" {
                return true;
            }
            let b = next.as_bytes();
            if b.len() == 4
                && (b[0] == b'a' || b[0] == b'b')
                && b[1].is_ascii_digit()
                && b[2].is_ascii_digit()
                && b[3].is_ascii_digit()
            {
                return true;
            }
        }
    }
    false
}

fn is_discrete_amd_modern_tokens(tokens: &[String]) -> bool {
    for i in 0..tokens.len() {
        let tok = tokens[i].as_str();
        if tok == "rx" && i + 1 < tokens.len() {
            let next = tokens[i + 1].as_str();
            let b = next.as_bytes();
            let digit_len = b.iter().take_while(|c| c.is_ascii_digit()).count();
            if (3..=4).contains(&digit_len) && b.len() <= digit_len + 1 {
                return true;
            }
            if next == "vega" && i + 2 < tokens.len() {
                let vnum = tokens[i + 2].as_str();
                if vnum == "56" || vnum == "64" {
                    return true;
                }
            }
        }
        if tok == "radeon" && i + 1 < tokens.len() {
            let next = tokens[i + 1].as_str();
            if next == "pro" || next == "vii" {
                return true;
            }
        }
        if tok == "vega" && i + 1 < tokens.len() && tokens[i + 1] == "frontier" {
            return true;
        }
    }
    false
}

/// Decision 4A (S2B) unified iGPU / legacy GPU / software renderer blacklist.
/// MUST match Python `wcpp_backend.is_legacy_vulkan_igpu()` 1:1.
/// Blacklist always takes precedence over generic `RX` / `Arc` rules.
pub fn is_legacy_or_igpu_name(adapter_name: &str) -> bool {
    let trimmed = adapter_name.trim();
    if trimmed.is_empty() {
        return false;
    }
    let low = trimmed.to_lowercase();
    let sw_markers = [
        "llvmpipe",
        "lavapipe",
        "swiftshader",
        "microsoft basic render",
        "microsoft remote display",
        "basic display",
        "softpipe",
        "qxl",
        "virtio",
        "vmware",
        "virtualbox",
        "bochs",
        "cirrus",
        "hyper-v",
    ];
    if sw_markers.iter().any(|m| low.contains(m)) {
        return true;
    }

    let tokens = normalize_gpu_tokens(trimmed);
    let has_tok = |target: &str| tokens.iter().any(|t| t == target);

    // Intel: ONLY discrete Arc Axxx / Bxxx / Pro is non-iGPU
    let is_intel_like = has_tok("intel")
        || has_tok("iris")
        || tokens.windows(2).any(|w| (w[0] == "uhd" || w[0] == "hd") && w[1] == "graphics")
        || (has_tok("arc") && !has_tok("radeon") && !has_tok("amd"));
    if is_intel_like {
        return !is_discrete_intel_arc_tokens(&tokens);
    }

    // AMD iGPU traps MUST run BEFORE generic RX checks:
    // 1. RX Vega 1..11 / M / Graphics (APUs like Ryzen 2400G/3400G/3700U)
    for win in tokens.windows(3) {
        if win[0] == "rx" && win[1] == "vega" {
            let v = win[2].as_str();
            if matches!(
                v,
                "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "10" | "11" | "m" | "graphics"
            ) {
                return true;
            }
        }
    }

    // 2. Mobile RDNA APU series (610M/660M/680M/740M/760M/780M/880M/890M)
    for tok in &tokens {
        let b = tok.as_bytes();
        if b.len() == 4
            && matches!(b[0], b'6' | b'7' | b'8')
            && b[1].is_ascii_digit()
            && b[2].is_ascii_digit()
            && b[3] == b'm'
        {
            return true;
        }
    }

    // 3. Any other Vega except discrete desktop RX Vega 56/64, Radeon Pro Vega, Vega Frontier
    if has_tok("vega") {
        let is_discrete_vega = tokens
            .windows(3)
            .any(|w| w[0] == "rx" && w[1] == "vega" && (w[2] == "56" || w[2] == "64"))
            || tokens.windows(2).any(|w| w[0] == "pro" && w[1] == "vega")
            || tokens.windows(2).any(|w| w[0] == "vega" && w[1] == "frontier");
        if !is_discrete_vega {
            return true;
        }
    }

    // 4. Bare "AMD Radeon(TM) Graphics" APU without modern discrete model designation
    if tokens.windows(2).any(|w| w[0] == "radeon" && w[1] == "graphics")
        && !is_discrete_amd_modern_tokens(&tokens)
    {
        return true;
    }

    // 5. Legacy pre-RX AMD GPUs (Radeon HD, R2-R9, old GCN / APU codenames)
    if tokens.windows(2).any(|w| {
        w[0] == "radeon"
            && (w[1] == "hd"
                || matches!(
                    w[1].as_str(),
                    "r2" | "r3" | "r4" | "r5" | "r6" | "r7" | "r8" | "r9"
                ))
    }) {
        return true;
    }

    let legacy_codenames = [
        "kaveri", "kabini", "mullins", "carrizo", "stoney", "bonaire", "hawaii",
        "tahiti", "pitcairn", "oland", "hainan", "raven", "picasso", "renoir",
        "cezanne", "lucienne", "barcelo", "rembrandt", "phoenix", "vangogh", "mendocino",
    ];
    if low.contains("cape verde") || tokens.iter().any(|t| legacy_codenames.contains(&t.as_str())) {
        return true;
    }

    false
}

/// Returns true ONLY for explicitly recognized modern discrete AMD/Intel GPUs
/// not blacklisted by `is_legacy_or_igpu_name()`.
pub fn is_modern_discrete_vulkan_name(adapter_name: &str) -> bool {
    let trimmed = adapter_name.trim();
    if trimmed.is_empty() {
        return false;
    }
    let low = trimmed.to_lowercase();
    if low.contains("nvidia") || low.contains("geforce") || low.contains("quadro") || low.contains("tesla") {
        return false;
    }
    if is_legacy_or_igpu_name(trimmed) {
        return false;
    }
    let tokens = normalize_gpu_tokens(trimmed);
    is_discrete_amd_modern_tokens(&tokens) || is_discrete_intel_arc_tokens(&tokens)
}

/// Shared Decision 4A (S2B) Vulkan eligibility gate (1:1 identical with Python `wcpp_backend.is_eligible_vulkan_gpu`).
/// `device_type`: Some(2) = DISCRETE_GPU, Some(1) = INTEGRATED_GPU, Some(3) = VIRTUAL_GPU, Some(4) = CPU, None = unknown.
pub fn is_eligible_vulkan_gpu(
    device_type: Option<u32>,
    adapter_name: &str,
    vram_bytes: Option<u64>,
) -> bool {
    let trimmed = adapter_name.trim();
    if trimmed.is_empty() {
        return false;
    }
    if matches!(device_type, Some(1) | Some(3) | Some(4)) {
        return false;
    }
    let low = trimmed.to_lowercase();
    if low.contains("nvidia") || low.contains("geforce") || low.contains("quadro") || low.contains("tesla") {
        return false;
    }
    if is_legacy_or_igpu_name(trimmed) {
        return false;
    }
    let vram = match vram_bytes {
        Some(v) if v >= MIN_VULKAN_VRAM_BYTES => v,
        _ => return false,
    };
    let _ = vram;
    if device_type == Some(2) {
        return true;
    }
    is_modern_discrete_vulkan_name(trimmed)
}

/// Parses `vulkaninfo --summary` output into `(device_type, device_name)` tuples.
pub fn parse_vulkaninfo_summary(summary_stdout: &str) -> Vec<(u32, String)> {
    let mut adapters = Vec::new();
    let mut cur_type: u32 = 0;
    for line in summary_stdout.lines() {
        let trimmed = line.trim();
        let low = trimmed.to_lowercase();
        if low.starts_with("devicetype") {
            if low.contains("discrete_gpu") {
                cur_type = 2;
            } else if low.contains("integrated_gpu") {
                cur_type = 1;
            } else if low.contains("virtual_gpu") {
                cur_type = 3;
            } else if low.contains("cpu") {
                cur_type = 4;
            } else {
                cur_type = 0;
            }
        } else if low.starts_with("devicename") {
            if let Some((_, val)) = trimmed.split_once('=') {
                let name = val.trim().to_string();
                if !name.is_empty() {
                    adapters.push((cur_type, name));
                    cur_type = 0;
                }
            }
        }
    }
    adapters
}

/// Parses largest `MEMORY_HEAP_DEVICE_LOCAL_BIT` size (in bytes) per GPU block from full `vulkaninfo` output.
pub fn parse_vulkaninfo_vram_bytes(full_stdout: &str) -> Vec<u64> {
    let mut per_gpu = Vec::new();
    let mut in_gpu = false;
    let mut cur_max: u64 = 0;
    let mut pending_size: u64 = 0;

    for raw_line in full_stdout.lines() {
        let s = raw_line.trim();
        let low = s.to_lowercase();
        if low.starts_with("gpu") {
            let after_gpu = &low[3..];
            let digit_len = after_gpu.bytes().take_while(|b| b.is_ascii_digit()).count();
            if digit_len > 0 && after_gpu[digit_len..].trim_start().starts_with(':') {
                if in_gpu {
                    per_gpu.push(cur_max);
                }
                in_gpu = true;
                cur_max = 0;
                pending_size = 0;
                continue;
            }
        }
        if !in_gpu {
            continue;
        }
        if low.starts_with("size") {
            if let Some((_, rhs)) = s.split_once('=') {
                let num_str: String = rhs
                    .trim_start()
                    .chars()
                    .take_while(|c| c.is_ascii_digit())
                    .collect();
                pending_size = num_str.parse::<u64>().unwrap_or(0);
            }
        } else if low.contains("memory_heap_device_local_bit") && pending_size > 0 {
            if pending_size > cur_max {
                cur_max = pending_size;
            }
            pending_size = 0;
        } else if low.starts_with("memoryheaps[") {
            pending_size = 0;
        }
    }
    if in_gpu {
        per_gpu.push(cur_max);
    }
    per_gpu
}

/// Detects modern dedicated non-NVIDIA Vulkan GPU (>= 6 GB VRAM) eligible for wcpp_vulkan.
/// All integrated GPUs (AMD Vega/APU, Intel HD/UHD/Iris/Arc iGPU), legacy pre-RX GPUs,
/// software renderers, < 6 GB cards, and unknown-VRAM cards return `false` (-> StandardCpu).
pub fn detect_vulkan_gpu() -> bool {
    if detect_nvidia_gpu() {
        return false;
    }

    #[cfg(target_os = "windows")]
    {
        if !Path::new(r"C:\Windows\System32\vulkan-1.dll").exists() {
            return false;
        }
        // 1. Windows GPU class registry with 64-bit HardwareInformation.qwMemorySize
        // (NEVER 32-bit WMI AdapterRAM which truncates > 4 GB to ~4 GB!)
        let hklm = winreg::RegKey::predef(winreg::enums::HKEY_LOCAL_MACHINE);
        if let Ok(class_key) = hklm.open_subkey(
            r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
        ) {
            for subkey in class_key.enum_keys().filter_map(|k| k.ok()) {
                if let Ok(dev) = class_key.open_subkey(&subkey) {
                    if let Ok(desc) = dev.get_value::<String, _>("DriverDesc") {
                        let vram_bytes = dev
                            .get_value::<u64, _>("HardwareInformation.qwMemorySize")
                            .ok()
                            .or_else(|| {
                                dev.get_raw_value("HardwareInformation.qwMemorySize")
                                    .ok()
                                    .and_then(|rv| {
                                        if rv.bytes.len() >= 8 {
                                            let arr: [u8; 8] = rv.bytes[..8].try_into().ok()?;
                                            Some(u64::from_le_bytes(arr))
                                        } else {
                                            None
                                        }
                                    })
                            });
                        if is_eligible_vulkan_gpu(None, &desc, vram_bytes) {
                            return true;
                        }
                    }
                }
            }
        }
        // 2. Fallback to vulkaninfo --summary + memoryHeaps (strict DISCRETE_GPU + >= 6 GB VRAM)
        if let Ok(output) = os::create_hidden_command("vulkaninfo")
            .args(["--summary"])
            .output()
        {
            if output.status.success() {
                let parsed = parse_vulkaninfo_summary(&String::from_utf8_lossy(&output.stdout));
                let has_discrete_cand = parsed
                    .iter()
                    .any(|(dt, name)| *dt == 2 && !is_legacy_or_igpu_name(name));
                if has_discrete_cand {
                    let vrams = os::create_hidden_command("vulkaninfo")
                        .output()
                        .ok()
                        .filter(|o| o.status.success())
                        .map(|o| parse_vulkaninfo_vram_bytes(&String::from_utf8_lossy(&o.stdout)))
                        .unwrap_or_default();
                    for (idx, (dt, name)) in parsed.iter().enumerate() {
                        let vram = vrams.get(idx).copied().filter(|&v| v > 0);
                        if is_eligible_vulkan_gpu(Some(*dt), name, vram) {
                            return true;
                        }
                    }
                }
            }
        }
    }

    #[cfg(target_os = "linux")]
    {
        let has_vk_loader = [
            "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
            "/usr/lib/libvulkan.so.1",
            "/usr/lib64/libvulkan.so.1",
            "/lib/x86_64-linux-gnu/libvulkan.so.1",
        ]
        .iter()
        .any(|p| Path::new(p).exists());
        if !has_vk_loader {
            return false;
        }

        // Collect DRM VRAM entries for AMD/Intel cards
        let mut drm_cards: Vec<(String, u64)> = Vec::new();
        if let Ok(entries) = fs::read_dir("/sys/class/drm") {
            for entry in entries.flatten() {
                let fname = entry.file_name().to_string_lossy().to_string();
                if !fname.starts_with("card") || !fname[4..].chars().all(|c| c.is_ascii_digit()) {
                    continue;
                }
                let dev_dir = entry.path().join("device");
                let vendor = fs::read_to_string(dev_dir.join("vendor"))
                    .unwrap_or_default()
                    .trim()
                    .to_lowercase();
                if vendor != "0x1002" && vendor != "0x8086" {
                    continue;
                }
                let vram_bytes = fs::read_to_string(dev_dir.join("mem_info_vram_total"))
                    .or_else(|_| fs::read_to_string(dev_dir.join("lmem_total_bytes")))
                    .ok()
                    .and_then(|s| s.trim().parse::<u64>().ok())
                    .unwrap_or(0);
                let pci_slot = fs::read_to_string(dev_dir.join("uevent"))
                    .unwrap_or_default()
                    .lines()
                    .find_map(|l| l.strip_prefix("PCI_SLOT_NAME="))
                    .unwrap_or("")
                    .trim()
                    .to_string();
                drm_cards.push((pci_slot, vram_bytes));
            }
        }

        // 1. Primary Linux path: vulkaninfo --summary (DISCRETE_GPU + name + VRAM)
        if let Ok(output) = os::create_hidden_command("vulkaninfo")
            .args(["--summary"])
            .output()
        {
            if output.status.success() {
                let parsed = parse_vulkaninfo_summary(&String::from_utf8_lossy(&output.stdout));
                let has_discrete_cand = parsed
                    .iter()
                    .any(|(dt, name)| *dt == 2 && !is_legacy_or_igpu_name(name));
                if has_discrete_cand {
                    let vrams = os::create_hidden_command("vulkaninfo")
                        .output()
                        .ok()
                        .filter(|o| o.status.success())
                        .map(|o| parse_vulkaninfo_vram_bytes(&String::from_utf8_lossy(&o.stdout)))
                        .unwrap_or_default();
                    let nonzero_drm: Vec<u64> = drm_cards.iter().filter_map(|(_, v)| (*v > 0).then_some(*v)).collect();
                    for (idx, (dt, name)) in parsed.iter().enumerate() {
                        let mut vram = vrams.get(idx).copied().filter(|&v| v > 0);
                        if vram.is_none() && *dt == 2 && nonzero_drm.len() == 1 {
                            vram = Some(nonzero_drm[0]);
                        }
                        if is_eligible_vulkan_gpu(Some(*dt), name, vram) {
                            return true;
                        }
                    }
                }
                return false;
            }
        }

        // 2. Fallback when vulkaninfo is not installed: lspci (card name) + mem_info_vram_total
        for (pci_slot, vram_bytes) in drm_cards {
            if pci_slot.is_empty() || vram_bytes < MIN_VULKAN_VRAM_BYTES {
                continue;
            }
            if let Ok(out) = os::create_hidden_command("lspci")
                .args(["-s", &pci_slot])
                .output()
            {
                if out.status.success() {
                    let line = String::from_utf8_lossy(&out.stdout);
                    let first = line.lines().next().unwrap_or("").trim();
                    let desc = first.rsplit_once(':').map(|(_, r)| r.trim()).unwrap_or(first);
                    if is_eligible_vulkan_gpu(None, desc, Some(vram_bytes)) {
                        return true;
                    }
                }
            }
        }
    }

    false
}

/// Classifies macOS host hardware tier (Apple Silicon vs Intel Mac x86_64).
#[allow(dead_code)]
pub fn classify_macos_hardware_tier(
    arch: &str,
    cpu_brand: &str,
    proc_translated: bool,
) -> HardwareTier {
    let arch_low = arch.trim().to_ascii_lowercase();
    if arch_low == "aarch64" || arch_low == "arm64" || proc_translated {
        return HardwareTier::AppleSilicon;
    }
    if cpu_brand.to_ascii_lowercase().contains("apple") {
        return HardwareTier::AppleSilicon;
    }
    HardwareTier::StandardCpu
}

/// Detects the target hardware tier for the current machine
pub fn detect_hardware_tier() -> HardwareTier {
    #[cfg(all(target_os = "macos", target_arch = "aarch64"))]
    {
        return HardwareTier::AppleSilicon;
    }

    #[cfg(target_os = "macos")]
    {
        // Check for Apple Silicon if running in translated x86_64 mode (Rosetta 2)
        let proc_translated = os::create_hidden_command("sysctl")
            .args(["-n", "sysctl.proc_translated"])
            .output()
            .ok()
            .is_some_and(|o| String::from_utf8_lossy(&o.stdout).trim() == "1");
        let brand = os::create_hidden_command("sysctl")
            .args(["-n", "machdep.cpu.brand_string"])
            .output()
            .ok()
            .map(|o| String::from_utf8_lossy(&o.stdout).to_string())
            .unwrap_or_default();
        return classify_macos_hardware_tier(std::env::consts::ARCH, &brand, proc_translated);
    }

    #[cfg(not(target_os = "macos"))]
    {
        if detect_nvidia_gpu() {
            return HardwareTier::NvidiaCuda;
        }
        if detect_vulkan_gpu() {
            return HardwareTier::VulkanGpu;
        }
        HardwareTier::StandardCpu
    }
}

/// Locates local source repository if available
pub fn find_local_repo() -> Option<PathBuf> {
    let mut candidates = vec![
        PathBuf::from("."),
        PathBuf::from(".."),
        PathBuf::from("../.."),
    ];
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            candidates.push(parent.to_path_buf());
            if let Some(p2) = parent.parent() {
                candidates.push(p2.to_path_buf());
            }
        }
    }

    for candidate in candidates {
        if candidate.join("src").join("main.py").is_file()
            || (candidate.join("main.py").is_file() && candidate.join("setupfiles").is_dir())
        {
            if let Ok(canon) = candidate.canonicalize() {
                return Some(canon);
            }
        }
    }
    None
}

/// Reads the version string from app_constants.py, .version, or Python scripts in a directory
pub fn read_app_version_from_dir(dir: &Path) -> Option<String> {
    let dot_version = dir.join(".version");
    if let Ok(v) = fs::read_to_string(&dot_version) {
        let trimmed = v.trim().trim_matches(|c| c == 'v' || c == 'V');
        if !trimmed.is_empty() {
            return Some(trimmed.to_string());
        }
    }
    let candidates = [
        dir.join("src").join("config").join("app_constants.py"),
        dir.join("config").join("app_constants.py"),
        dir.join("src").join("config.py"),
        dir.join("config.py"),
        dir.join("src").join("main.py"),
        dir.join("main.py"),
        dir.join("BadWords.py"),
        dir.join("updater.py"),
        dir.join("osdoc.py"),
    ];
    for config_path in candidates {
        if let Ok(content) = fs::read_to_string(&config_path) {
            for line in content.lines() {
                let trimmed = line.trim();
                if trimmed.starts_with("VERSION")
                    || trimmed.starts_with("APP_VERSION")
                    || trimmed.starts_with("CURRENT_VERSION")
                    || trimmed.starts_with("_DEFAULT_VERSION")
                    || trimmed.starts_with("base_ver")
                    || trimmed.starts_with("__version__")
                    || trimmed.starts_with("__VERSION__")
                {
                    if let Some((_, val)) = trimmed.split_once('=') {
                        let clean = val.trim().trim_matches(|c| c == '"' || c == '\'').trim();
                        if !clean.is_empty()
                            && !clean.contains('(')
                            && !clean.contains(')')
                            && clean.chars().any(|c| c.is_ascii_digit())
                        {
                            let clean_v = clean.trim_start_matches(|c| c == 'v' || c == 'V');
                            return Some(clean_v.to_string());
                        }
                    }
                }
            }
        }
    }
    None
}

/// Detects version from local files if running from repo/source directory
pub fn detect_local_version() -> Option<String> {
    if let Some(repo_dir) = find_local_repo() {
        if let Some(v) = read_app_version_from_dir(&repo_dir) {
            return Some(v);
        }
        return Some(APP_VERSION.to_string());
    }
    None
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
fn clean_wipe_target_dir(target_dir: &Path, sender: &EventSender) {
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

/// Resolves the version string to stamp into `.version` after remote/branch deployment.
pub fn resolve_deployed_version(detected_tag: Option<&str>, target_dir: &Path) -> String {
    detected_tag
        .map(|t| {
            t.trim()
                .trim_start_matches(|c| c == 'v' || c == 'V')
                .to_string()
        })
        .filter(|s| !s.is_empty())
        .or_else(|| read_app_version_from_dir(target_dir))
        .unwrap_or_else(|| APP_VERSION.to_string())
}

/// Commits an already-extracted archive directory into `target_dir`.
/// Wipes obsolete application files ONLY AFTER verifying valid extracted sources so
/// interrupted downloads never leave the user's installation broken.
fn commit_extracted_package_to_target(
    extract_dest: &Path,
    target_dir: &Path,
    explicit_version: Option<&str>,
    detected_tag: Option<&str>,
    success_log: &str,
    sender: &EventSender,
) -> bool {
    if let Ok(entries) = fs::read_dir(extract_dest) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir()
                && (p.join("src").join("main.py").is_file() || p.join("main.py").is_file())
            {
                clean_wipe_target_dir(target_dir, sender);

                let src_sub = if p.join("src").is_dir() {
                    p.join("src")
                } else {
                    p.clone()
                };
                let _ = copy_dir_all(&src_sub, target_dir);

                let assets_sub = p.join("assets");
                if assets_sub.is_dir() {
                    let _ = copy_dir_all(&assets_sub, target_dir.join("assets"));
                }

                let setup_sub = p.join("setupfiles");
                if setup_sub.is_dir() {
                    let _ = copy_dir_all(&setup_sub, target_dir.join("setupfiles"));
                    let up_py = setup_sub.join("updater.py");
                    if up_py.is_file() {
                        let _ = fs::copy(up_py, target_dir.join("updater.py"));
                    }
                }

                let installer_dest_name = if cfg!(target_os = "windows") {
                    "badwords-installer.exe"
                } else {
                    "badwords-installer"
                };
                if let Ok(cur_exe) = std::env::current_exe() {
                    let dest_bin = target_dir.join(installer_dest_name);
                    if cur_exe != dest_bin {
                        let _ = fs::copy(&cur_exe, &dest_bin);
                        #[cfg(unix)]
                        {
                            use std::os::unix::fs::PermissionsExt;
                            let _ =
                                fs::set_permissions(&dest_bin, fs::Permissions::from_mode(0o755));
                        }
                    }
                }

                let ver_text = match explicit_version {
                    Some(v) => v.trim_start_matches(|c| c == 'v' || c == 'V').to_string(),
                    None => resolve_deployed_version(detected_tag, target_dir),
                };
                let _ = fs::write(target_dir.join(".version"), format!("{}\n", ver_text));

                emit_log(sender, "OK", success_log);
                return true;
            }
        }
    }
    false
}

/// Deploys BadWords application files (from local repo or online GitHub/GitLab zip)
fn deploy_application_files(target_dir: &Path, sender: &EventSender) -> bool {
    if let Some(repo_dir) = find_local_repo() {
        emit_log(
            sender,
            "INFO",
            &format!("Using local repository: {}", repo_dir.display()),
        );

        let src_dir = repo_dir.join("src");
        if !src_dir.is_dir() {
            emit_log(sender, "ERROR", "Local repository is missing src/ directory.");
            return false;
        }
        clean_wipe_target_dir(target_dir, sender);
        let _ = copy_dir_all(&src_dir, target_dir);

        let src_assets = repo_dir.join("assets");
        if src_assets.is_dir() {
            let _ = copy_dir_all(&src_assets, target_dir.join("assets"));
        }

        let setupfiles_dir = repo_dir.join("setupfiles");
        if setupfiles_dir.is_dir() {
            let _ = copy_dir_all(&setupfiles_dir, target_dir.join("setupfiles"));
        }

        let updater_src = repo_dir.join("setupfiles").join("updater.py");
        if updater_src.is_file() {
            let _ = fs::copy(updater_src, target_dir.join("updater.py"));
        }

        for doc in ["CHANGELOG.md", "LICENSE", "README.md"] {
            let doc_path = repo_dir.join(doc);
            if doc_path.is_file() {
                let _ = fs::copy(doc_path, target_dir.join(doc));
            }
        }

        let bw_cand = repo_dir.join("BadWords.exe");
        if bw_cand.is_file() {
            let dest_bw = target_dir.join("BadWords.exe");
            let _ = fs::copy(&bw_cand, &dest_bw);
            os::unblock_file(&dest_bw);
        }
        let bw_linux_cand = repo_dir.join("BadWords");
        if bw_linux_cand.is_file() {
            let dest_bw = target_dir.join("BadWords");
            let _ = fs::copy(&bw_linux_cand, &dest_bw);
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let _ = fs::set_permissions(&dest_bw, fs::Permissions::from_mode(0o755));
            }
        }

        let installer_dest_name = if cfg!(target_os = "windows") {
            "badwords-installer.exe"
        } else {
            "badwords-installer"
        };
        if let Ok(cur_exe) = std::env::current_exe() {
            let dest_bin = target_dir.join(installer_dest_name);
            if cur_exe != dest_bin {
                let _ = fs::copy(&cur_exe, &dest_bin);
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = fs::set_permissions(&dest_bin, fs::Permissions::from_mode(0o755));
                }
            }
        }

        let ver = read_app_version_from_dir(&repo_dir).unwrap_or_else(|| APP_VERSION.to_string());
        let _ = fs::write(target_dir.join(".version"), format!("{}\n", ver));

        emit_log(
            sender,
            "OK",
            "Local application files deployed successfully.",
        );
        return true;
    }

    // Remote download
    deploy_remote_files(target_dir, sender)
}

/// Queries GitHub API for the latest published release tag and zipball URL
pub fn fetch_latest_github_release() -> Option<(String, String)> {
    let resp = ureq::get("https://api.github.com/repos/veritus-git/BadWords/releases/latest")
        .set("User-Agent", "badwords-installer")
        .timeout(std::time::Duration::from_secs(5))
        .call()
        .ok()?;

    let json: serde_json::Value = resp.into_json().ok()?;
    let tag = json.get("tag_name").and_then(|v| v.as_str())?.to_string();
    let zip_url = json
        .get("zipball_url")
        .and_then(|v| v.as_str())?
        .to_string();
    Some((tag, zip_url))
}

/// Queries GitLab API for the latest stable release if GitHub API fails
pub fn fetch_latest_gitlab_release() -> Option<(String, String)> {
    let resp = ureq::get("https://gitlab.com/api/v4/projects/badwords%2FBadWords/releases")
        .set("User-Agent", "badwords-installer")
        .timeout(std::time::Duration::from_secs(5))
        .call()
        .ok()?;

    let json: serde_json::Value = resp.into_json().ok()?;
    let arr = json.as_array()?;
    let chosen = arr
        .iter()
        .find(|rel| {
            rel.get("tag_name")
                .and_then(|v| v.as_str())
                .is_some_and(|t| !is_prerelease_tag(t))
        })
        .or_else(|| arr.first())?;
    let tag = chosen.get("tag_name").and_then(|v| v.as_str())?.to_string();
    let zip_url =
        format!("https://gitlab.com/badwords/BadWords/-/archive/{tag}/BadWords-{tag}.zip");
    Some((tag, zip_url))
}

/// Downloads and deploys BadWords from latest GitHub Release or repository
fn deploy_remote_files(target_dir: &Path, sender: &EventSender) -> bool {
    let temp_dir = std::env::temp_dir();
    let zip_dest = temp_dir.join("badwords_release.zip");
    let extract_dest = temp_dir.join("badwords_release_extracted");

    let _ = fs::remove_file(&zip_dest);
    let _ = fs::remove_dir_all(&extract_dest);
    let _ = fs::create_dir_all(&extract_dest);

    let mut downloaded = false;
    let mut candidate_urls = Vec::new();
    let mut detected_tag: Option<String> = None;

    if let Some((tag, zip_url)) = fetch_latest_github_release() {
        emit_log(
            sender,
            "INFO",
            &format!("Detected latest GitHub release: {}", tag),
        );
        detected_tag = Some(tag.clone());
        candidate_urls.push(zip_url);
        candidate_urls.push(format!(
            "https://github.com/veritus-git/BadWords/archive/refs/tags/{}.zip",
            tag
        ));
    } else if let Some((tag, zip_url)) = fetch_latest_gitlab_release() {
        emit_log(
            sender,
            "INFO",
            &format!("Detected latest GitLab release: {}", tag),
        );
        detected_tag = Some(tag.clone());
        candidate_urls.push(zip_url);
    }

    // Git branch archives as reliable dynamic fallbacks
    candidate_urls
        .push("https://github.com/veritus-git/BadWords/archive/refs/heads/main.zip".to_string());
    candidate_urls
        .push("https://github.com/veritus-git/BadWords/archive/refs/heads/dev-v4.zip".to_string());
    candidate_urls
        .push("https://gitlab.com/badwords/BadWords/-/archive/main/BadWords-main.zip".to_string());

    for url in candidate_urls {
        emit_log(
            sender,
            "INFO",
            &format!("Fetching release source from: {}", url),
        );
        if download_file_with_progress(
            &url,
            &zip_dest,
            30,
            "Deploying application files...",
            "Downloading release archive",
            sender,
        )
        .is_ok()
        {
            downloaded = true;
            break;
        }
    }

    if !downloaded {
        emit_log(
            sender,
            "ERROR",
            "Failed to download BadWords source package. Check internet connection.",
        );
        return false;
    }

    emit_log(sender, "INFO", "Extracting BadWords application files...");
    if extract_zip(&zip_dest, &extract_dest).is_err() {
        emit_log(sender, "ERROR", "Failed to extract downloaded archive.");
        let _ = fs::remove_file(&zip_dest);
        let _ = fs::remove_dir_all(&extract_dest);
        return false;
    }

    let ok = commit_extracted_package_to_target(
        &extract_dest,
        target_dir,
        None,
        detected_tag.as_deref(),
        "Remote application files deployed successfully.",
        sender,
    );
    let _ = fs::remove_file(&zip_dest);
    let _ = fs::remove_dir_all(&extract_dest);
    ok
}

/// Downloads and deploys BadWords from a specific git branch
fn deploy_branch_files(target_dir: &Path, branch: &str, sender: &EventSender) -> bool {
    let temp_dir = std::env::temp_dir();
    let zip_dest = temp_dir.join(format!("badwords_branch_{}.zip", branch));
    let extract_dest = temp_dir.join(format!("badwords_branch_{}_extracted", branch));

    let _ = fs::remove_file(&zip_dest);
    let _ = fs::remove_dir_all(&extract_dest);
    let _ = fs::create_dir_all(&extract_dest);

    let mut downloaded = false;
    let candidate_urls = vec![
        format!(
            "https://github.com/veritus-git/BadWords/archive/refs/heads/{}.zip",
            branch
        ),
        format!(
            "https://gitlab.com/badwords/BadWords/-/archive/{}/BadWords-{}.zip",
            branch, branch
        ),
    ];

    for url in candidate_urls {
        emit_log(
            sender,
            "INFO",
            &format!("Fetching branch source from: {}", url),
        );
        if download_file_with_progress(
            &url,
            &zip_dest,
            30,
            "Deploying branch files...",
            &format!("Downloading branch '{}'", branch),
            sender,
        )
        .is_ok()
        {
            downloaded = true;
            break;
        }
    }

    if !downloaded {
        emit_log(
            sender,
            "ERROR",
            &format!(
                "Failed to download branch '{}'. Check internet connection.",
                branch
            ),
        );
        return false;
    }

    emit_log(sender, "INFO", "Extracting BadWords branch files...");
    if extract_zip(&zip_dest, &extract_dest).is_err() {
        emit_log(
            sender,
            "ERROR",
            "Failed to extract downloaded branch archive.",
        );
        let _ = fs::remove_file(&zip_dest);
        let _ = fs::remove_dir_all(&extract_dest);
        return false;
    }

    let msg = format!("Branch '{}' deployed successfully.", branch);
    let ok = commit_extracted_package_to_target(&extract_dest, target_dir, None, None, &msg, sender);
    let _ = fs::remove_file(&zip_dest);
    let _ = fs::remove_dir_all(&extract_dest);
    ok
}

/// Fetches the list of git branch names from GitHub or GitLab API
pub fn fetch_git_branches() -> Vec<String> {
    if let Ok(resp) = ureq::get("https://api.github.com/repos/veritus-git/BadWords/branches")
        .set("User-Agent", "badwords-installer")
        .timeout(std::time::Duration::from_secs(6))
        .call()
    {
        if let Ok(json) = resp.into_json::<serde_json::Value>() {
            if let Some(arr) = json.as_array() {
                let branches: Vec<String> = arr
                    .iter()
                    .filter_map(|b| {
                        b.get("name")
                            .and_then(|n| n.as_str())
                            .map(|s| s.to_string())
                    })
                    .collect();
                if !branches.is_empty() {
                    return branches;
                }
            }
        }
    }

    // GitLab fallback
    if let Ok(resp) =
        ureq::get("https://gitlab.com/api/v4/projects/badwords%2FBadWords/repository/branches")
            .set("User-Agent", "badwords-installer")
            .timeout(std::time::Duration::from_secs(6))
            .call()
    {
        if let Ok(json) = resp.into_json::<serde_json::Value>() {
            if let Some(arr) = json.as_array() {
                let branches: Vec<String> = arr
                    .iter()
                    .filter_map(|b| {
                        b.get("name")
                            .and_then(|n| n.as_str())
                            .map(|s| s.to_string())
                    })
                    .collect();
                if !branches.is_empty() {
                    return branches;
                }
            }
        }
    }

    vec!["main".to_string(), "dev-v4".to_string()]
}

/// Downloads and deploys BadWords from a specific git release tag (>= 4.0.0)
fn deploy_version_files(target_dir: &Path, version: &str, sender: &EventSender) -> bool {
    let temp_dir = std::env::temp_dir();
    let zip_dest = temp_dir.join(format!("badwords_version_{}.zip", version));
    let extract_dest = temp_dir.join(format!("badwords_version_{}_extracted", version));

    let _ = fs::remove_file(&zip_dest);
    let _ = fs::remove_dir_all(&extract_dest);
    let _ = fs::create_dir_all(&extract_dest);

    let mut downloaded = false;
    let alt_ver = if version.starts_with('v') || version.starts_with('V') {
        version[1..].to_string()
    } else {
        format!("v{}", version)
    };
    let candidate_urls = vec![
        format!(
            "https://github.com/veritus-git/BadWords/archive/refs/tags/{}.zip",
            version
        ),
        format!(
            "https://github.com/veritus-git/BadWords/archive/refs/tags/{}.zip",
            alt_ver
        ),
        format!(
            "https://gitlab.com/badwords/BadWords/-/archive/{}/BadWords-{}.zip",
            version, version
        ),
        format!(
            "https://gitlab.com/badwords/BadWords/-/archive/{}/BadWords-{}.zip",
            alt_ver, alt_ver
        ),
    ];

    for url in candidate_urls {
        emit_log(
            sender,
            "INFO",
            &format!("Fetching version package from: {}", url),
        );
        if download_file_with_progress(
            &url,
            &zip_dest,
            30,
            "Deploying version files...",
            &format!("Downloading version '{}'", version),
            sender,
        )
        .is_ok()
        {
            downloaded = true;
            break;
        }
    }

    if !downloaded {
        emit_log(
            sender,
            "ERROR",
            &format!(
                "Failed to download version '{}'. Check internet connection.",
                version
            ),
        );
        return false;
    }

    emit_log(sender, "INFO", "Extracting BadWords package files...");
    if extract_zip(&zip_dest, &extract_dest).is_err() {
        emit_log(
            sender,
            "ERROR",
            "Failed to extract downloaded version archive.",
        );
        let _ = fs::remove_file(&zip_dest);
        let _ = fs::remove_dir_all(&extract_dest);
        return false;
    }

    let msg = format!("Version '{}' deployed successfully.", version);
    let ok = commit_extracted_package_to_target(
        &extract_dest,
        target_dir,
        Some(version),
        None,
        &msg,
        sender,
    );
    let _ = fs::remove_file(&zip_dest);
    let _ = fs::remove_dir_all(&extract_dest);
    ok
}

/// Metadata about a discovered release version (stable vs prerelease/beta)
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct ReleaseVersion {
    pub tag_name: String,
    pub is_prerelease: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub enum PreIdent {
    Num(u32),
    Word(String),
}

/// Returns true when a git tag carries a prerelease suffix such as `-beta`, `-alpha`, or `-rc`.
pub fn is_prerelease_tag(tag: &str) -> bool {
    let clean = tag.trim().trim_start_matches(|c| c == 'v' || c == 'V');
    if let Some((_, suffix)) = clean.split_once('-') {
        let low = suffix.trim().to_ascii_lowercase();
        if low.is_empty() {
            return false;
        }
        return low.starts_with("beta")
            || low.starts_with("alpha")
            || low.starts_with("rc")
            || low.starts_with("pre")
            || low.starts_with("dev")
            || low.contains("beta")
            || low.contains("alpha")
            || low.contains("rc");
    }
    false
}

/// Parses a version tag so `4.1.2 < 4.2.0-beta < 4.2.0-beta.2 < 4.2.0`.
pub fn parse_semver_key(tag: &str) -> (u32, u32, u32, u8, Vec<PreIdent>) {
    let clean = tag.trim().trim_start_matches(|c| c == 'v' || c == 'V');
    if clean.is_empty() {
        return (0, 0, 0, 0, Vec::new());
    }
    let (core, pre_raw) = match clean.find(|c: char| !c.is_ascii_digit() && c != '.') {
        Some(idx) => (
            &clean[..idx],
            Some(clean[idx..].trim_start_matches(['-', '_', '.', '+'])),
        ),
        None => (clean, None),
    };
    let mut nums = [0u32; 3];
    for (i, part) in core.split('.').filter(|s| !s.is_empty()).take(3).enumerate() {
        if let Ok(v) = part.parse::<u32>() {
            nums[i] = v;
        }
    }
    let pre_str = pre_raw.unwrap_or("").trim();
    if pre_str.is_empty() {
        return (nums[0], nums[1], nums[2], 1, Vec::new());
    }
    let mut tokens = Vec::new();
    let bytes = pre_str.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i].is_ascii_digit() {
            let start = i;
            while i < bytes.len() && bytes[i].is_ascii_digit() {
                i += 1;
            }
            if let Ok(n) = pre_str[start..i].parse::<u32>() {
                tokens.push(PreIdent::Num(n));
            }
        } else if bytes[i].is_ascii_alphabetic() {
            let start = i;
            while i < bytes.len() && bytes[i].is_ascii_alphabetic() {
                i += 1;
            }
            let w = pre_str[start..i].to_ascii_lowercase();
            let norm = match w.as_str() {
                "dev" => "0dev".to_string(),
                "a" | "alpha" => "1alpha".to_string(),
                "b" | "beta" => "2beta".to_string(),
                "pre" => "3pre".to_string(),
                "rc" => "4rc".to_string(),
                _ => format!("5{}", w),
            };
            tokens.push(PreIdent::Word(norm));
        } else {
            i += 1;
        }
    }
    (nums[0], nums[1], nums[2], 0, tokens)
}

pub fn parse_github_releases_json(arr: &[serde_json::Value]) -> Vec<ReleaseVersion> {
    arr.iter()
        .filter(|rel| !rel.get("draft").and_then(|d| d.as_bool()).unwrap_or(false))
        .filter_map(|rel| {
            let tag = rel.get("tag_name").and_then(|n| n.as_str())?.trim().to_string();
            if tag.is_empty() {
                return None;
            }
            let api_pre = rel
                .get("prerelease")
                .and_then(|p| p.as_bool())
                .unwrap_or(false);
            Some(ReleaseVersion {
                is_prerelease: api_pre || is_prerelease_tag(&tag),
                tag_name: tag,
            })
        })
        .collect()
}

pub fn parse_gitlab_releases_json(arr: &[serde_json::Value]) -> Vec<ReleaseVersion> {
    arr.iter()
        .filter_map(|rel| {
            let tag = rel.get("tag_name").and_then(|n| n.as_str())?.trim().to_string();
            if tag.is_empty() {
                return None;
            }
            Some(ReleaseVersion {
                is_prerelease: is_prerelease_tag(&tag),
                tag_name: tag,
            })
        })
        .collect()
}

pub fn normalize_and_sort_v4_releases(raw: Vec<ReleaseVersion>) -> Vec<ReleaseVersion> {
    let mut v4: Vec<ReleaseVersion> = Vec::new();
    for item in raw {
        let clean = item.tag_name.trim_start_matches(|c| c == 'v' || c == 'V');
        let maj_ok = clean
            .split('.')
            .next()
            .and_then(|m| m.parse::<u32>().ok())
            .is_some_and(|maj| maj >= 4);
        if !maj_ok {
            continue;
        }
        let is_pre = item.is_prerelease || is_prerelease_tag(&item.tag_name);
        if let Some(existing) = v4.iter_mut().find(|x| x.tag_name == item.tag_name) {
            existing.is_prerelease |= is_pre;
        } else {
            v4.push(ReleaseVersion {
                tag_name: item.tag_name,
                is_prerelease: is_pre,
            });
        }
    }
    v4.sort_by(|a, b| {
        let ka = parse_semver_key(&a.tag_name);
        let kb = parse_semver_key(&b.tag_name);
        kb.cmp(&ka).then_with(|| a.is_prerelease.cmp(&b.is_prerelease))
    });
    v4
}

/// Fetches the sorted list of release versions (>= 4.0.0) with prerelease metadata.
pub fn fetch_git_releases() -> Vec<ReleaseVersion> {
    let mut raw_list: Vec<ReleaseVersion> = Vec::new();
    if let Ok(resp) = ureq::get("https://api.github.com/repos/veritus-git/BadWords/releases")
        .set("User-Agent", "badwords-installer")
        .timeout(std::time::Duration::from_secs(6))
        .call()
    {
        if let Ok(json) = resp.into_json::<serde_json::Value>() {
            if let Some(arr) = json.as_array() {
                raw_list = parse_github_releases_json(arr);
            }
        }
    }

    if raw_list.is_empty() {
        if let Ok(output) = os::create_hidden_command("curl")
            .args([
                "-s",
                "-H",
                "User-Agent: badwords-installer",
                "https://api.github.com/repos/veritus-git/BadWords/releases",
            ])
            .output()
        {
            if output.status.success() {
                if let Ok(json) = serde_json::from_slice::<serde_json::Value>(&output.stdout) {
                    if let Some(arr) = json.as_array() {
                        raw_list = parse_github_releases_json(arr);
                    }
                }
            }
        }
    }

    if raw_list.is_empty() {
        if let Ok(resp) =
            ureq::get("https://gitlab.com/api/v4/projects/badwords%2FBadWords/releases")
                .set("User-Agent", "badwords-installer")
                .timeout(std::time::Duration::from_secs(6))
                .call()
        {
            if let Ok(json) = resp.into_json::<serde_json::Value>() {
                if let Some(arr) = json.as_array() {
                    raw_list = parse_gitlab_releases_json(arr);
                }
            }
        }
    }

    if raw_list.is_empty() {
        raw_list.push(ReleaseVersion {
            tag_name: "4.0.0".to_string(),
            is_prerelease: false,
        });
    }

    normalize_and_sort_v4_releases(raw_list)
}

/// Fetches the list of git release tags (>= 4.0.0) from GitHub or GitLab API
#[allow(dead_code)]
pub fn fetch_git_versions() -> Vec<String> {
    fetch_git_releases()
        .into_iter()
        .map(|r| r.tag_name)
        .collect()
}

/// Configures developer mode marker and settings.json flag
pub fn configure_no_self_upgrade(target_dir: &Path, sender: &EventSender) {
    let marker = target_dir.join(".no_self_upgrade");
    let _ = fs::write(marker, "1");

    let settings_file = target_dir.join("settings.json");
    let mut json_obj: serde_json::Value = if settings_file.is_file() {
        fs::read_to_string(&settings_file)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_else(|| serde_json::json!({}))
    } else {
        serde_json::json!({})
    };

    if let Some(map) = json_obj.as_object_mut() {
        map.insert("no_self_upgrade".to_string(), serde_json::Value::Bool(true));
        if let Ok(formatted) = serde_json::to_string_pretty(&json_obj) {
            let _ = fs::write(&settings_file, formatted);
        }
    }
    emit_log(
        sender,
        "OK",
        "Developer mode configured: Updater self-upgrade disabled.",
    );
}

/// Ensures portable FFmpeg (and companion FFprobe when available) are present in bin/
fn ensure_ffmpeg(bin_dir: &Path, sender: &EventSender) {
    let ffmpeg_name = if cfg!(target_os = "windows") {
        "ffmpeg.exe"
    } else {
        "ffmpeg"
    };
    let ffprobe_name = if cfg!(target_os = "windows") {
        "ffprobe.exe"
    } else {
        "ffprobe"
    };
    let ffmpeg_bin = bin_dir.join(ffmpeg_name);
    let ffprobe_bin = bin_dir.join(ffprobe_name);

    let copy_companion_ffprobe = |src_ffmpeg: &Path| {
        if ffprobe_bin.exists() {
            return;
        }
        if let Some(parent) = src_ffmpeg.parent() {
            let cand = parent.join(ffprobe_name);
            if cand.is_file() && fs::copy(&cand, &ffprobe_bin).is_ok() {
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = fs::set_permissions(&ffprobe_bin, fs::Permissions::from_mode(0o755));
                }
                #[cfg(target_os = "windows")]
                {
                    os::unblock_file(&ffprobe_bin);
                }
            }
        }
    };

    let verify_ffmpeg_bin = |path: &Path| -> bool {
        if !path.is_file() {
            return false;
        }
        os::create_hidden_command(path)
            .arg("-version")
            .output()
            .map(|o| o.status.success())
            .unwrap_or(false)
    };

    #[cfg(target_os = "macos")]
    let link_homebrew_ffmpeg = |brew_ff: &Path| -> bool {
        if !verify_ffmpeg_bin(brew_ff) {
            return false;
        }
        let _ = fs::remove_file(&ffmpeg_bin);
        if std::os::unix::fs::symlink(brew_ff, &ffmpeg_bin).is_ok() {
            if let Some(parent) = brew_ff.parent() {
                let brew_probe = parent.join(ffprobe_name);
                if brew_probe.is_file() {
                    let _ = fs::remove_file(&ffprobe_bin);
                    let _ = std::os::unix::fs::symlink(&brew_probe, &ffprobe_bin);
                }
            }
            return true;
        }
        false
    };

    if ffmpeg_bin.exists() && verify_ffmpeg_bin(&ffmpeg_bin) {
        if !ffprobe_bin.exists() {
            if let Some(repo) = find_local_repo() {
                copy_companion_ffprobe(&repo.join("bin").join(ffmpeg_name));
            }
            let which_cmd = if cfg!(target_os = "windows") { "where" } else { "which" };
            if !ffprobe_bin.exists() {
                if let Ok(out) = os::create_hidden_command(which_cmd).arg(ffprobe_name).output() {
                    if out.status.success() {
                        let sys_p = String::from_utf8_lossy(&out.stdout).lines().next().unwrap_or("").trim().to_string();
                        if !sys_p.is_empty() && Path::new(&sys_p).is_file() {
                            #[cfg(target_os = "macos")]
                            {
                                let _ = fs::remove_file(&ffprobe_bin);
                                let _ = std::os::unix::fs::symlink(&sys_p, &ffprobe_bin);
                            }
                            #[cfg(not(target_os = "macos"))]
                            {
                                let _ = fs::copy(&sys_p, &ffprobe_bin);
                                #[cfg(unix)]
                                {
                                    use std::os::unix::fs::PermissionsExt;
                                    let _ = fs::set_permissions(&ffprobe_bin, fs::Permissions::from_mode(0o755));
                                }
                                #[cfg(target_os = "windows")]
                                {
                                    os::unblock_file(&ffprobe_bin);
                                }
                            }
                        }
                    }
                }
            }
        }
        emit_log(sender, "OK", "Portable FFmpeg binary is present and verified.");
        return;
    } else if ffmpeg_bin.exists() {
        emit_log(
            sender,
            "WARN",
            "Existing bin/ffmpeg failed verification; replacing with a working binary...",
        );
        let _ = fs::remove_file(&ffmpeg_bin);
    }

    // 1. Check if local repo already has bin/ffmpeg
    if let Some(repo) = find_local_repo() {
        let repo_ffmpeg = repo.join("bin").join(ffmpeg_name);
        if repo_ffmpeg.is_file() && fs::copy(&repo_ffmpeg, &ffmpeg_bin).is_ok() {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let _ = fs::set_permissions(&ffmpeg_bin, fs::Permissions::from_mode(0o755));
            }
            copy_companion_ffprobe(&repo_ffmpeg);
            emit_log(sender, "OK", "Copied local portable FFmpeg binary.");
            return;
        }
    }

    // 2. Check if system ffmpeg exists on the machine (non-macOS copy; macOS uses static download or symlink)
    #[cfg(not(target_os = "macos"))]
    {
        let which_cmd = if cfg!(target_os = "windows") {
            "where"
        } else {
            "which"
        };
        if let Ok(output) = os::create_hidden_command(which_cmd)
            .arg(ffmpeg_name)
            .output()
        {
            if output.status.success() {
                let sys_ff = String::from_utf8_lossy(&output.stdout)
                    .lines()
                    .next()
                    .unwrap_or("")
                    .trim()
                    .to_string();
                if !sys_ff.is_empty()
                    && Path::new(&sys_ff).is_file()
                    && fs::copy(&sys_ff, &ffmpeg_bin).is_ok()
                {
                    #[cfg(unix)]
                    {
                        use std::os::unix::fs::PermissionsExt;
                        let _ = fs::set_permissions(&ffmpeg_bin, fs::Permissions::from_mode(0o755));
                    }
                    if verify_ffmpeg_bin(&ffmpeg_bin) {
                        copy_companion_ffprobe(Path::new(&sys_ff));
                        emit_log(
                            sender,
                            "OK",
                            &format!("Copied system FFmpeg ({}) as local runtime binary.", sys_ff),
                        );
                        return;
                    }
                    let _ = fs::remove_file(&ffmpeg_bin);
                }
            }
        }
    }

    #[cfg(target_os = "macos")]
    {
        // INVARIANT (Decision 5A): Never copy dynamically-linked Homebrew ffmpeg into bin/
        // (brew upgrade breaks dylib links). Symlink live Homebrew binary or download static binary.
        for path in ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/local/bin/ffmpeg"] {
            let p = Path::new(path);
            if link_homebrew_ffmpeg(p) {
                emit_log(
                    sender,
                    "OK",
                    &format!("Linked system/Homebrew FFmpeg ({}) into bin/ directory.", path),
                );
                return;
            }
        }
    }

    emit_log(sender, "INFO", "Downloading portable FFmpeg...");

    #[cfg(target_os = "windows")]
    {
        let urls = [
            "https://github.com/GyanD/codexffmpeg/releases/download/7.1.1/ffmpeg-7.1.1-essentials_build.zip",
            "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
        ];
        let temp_dir = std::env::temp_dir();
        let archive = temp_dir.join("ffmpeg_win.zip");
        let extract_dir = temp_dir.join("ffmpeg_extracted");

        for url in urls {
            let _ = fs::remove_dir_all(&extract_dir);
            let _ = fs::create_dir_all(&extract_dir);

            if download_file_with_progress(
                url,
                &archive,
                48,
                "Configuring FFmpeg...",
                "Downloading portable FFmpeg (Windows)",
                sender,
            )
            .is_ok()
            {
                if extract_zip(&archive, &extract_dir).is_ok() {
                    if let Ok(entries) = fs::read_dir(&extract_dir) {
                        for entry in entries.flatten() {
                            let candidate = entry.path().join("bin").join("ffmpeg.exe");
                            if candidate.is_file() {
                                let _ = fs::copy(&candidate, &ffmpeg_bin);
                                os::unblock_file(&ffmpeg_bin);
                                copy_companion_ffprobe(&candidate);
                                emit_log(
                                    sender,
                                    "OK",
                                    "Portable FFmpeg for Windows installed successfully.",
                                );
                                let _ = fs::remove_file(&archive);
                                let _ = fs::remove_dir_all(&extract_dir);
                                return;
                            }
                        }
                    }
                }
            }
        }
    }

    #[cfg(target_os = "linux")]
    {
        let urls = [
            "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz",
            "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz",
        ];
        let parent = bin_dir.parent().unwrap_or(bin_dir);
        let archive = parent.join("ffmpeg_static.tar.xz");

        for url in urls {
            if download_file_with_progress(
                url,
                &archive,
                48,
                "Configuring FFmpeg...",
                "Downloading portable FFmpeg (Linux)",
                sender,
            )
            .is_ok()
            {
                let _ = os::create_hidden_command("tar")
                    .args([
                        "-xf",
                        &archive.to_string_lossy(),
                        "-C",
                        &parent.to_string_lossy(),
                    ])
                    .status();

                if let Ok(entries) = fs::read_dir(parent) {
                    for entry in entries.flatten() {
                        let p = entry.path();
                        if p.is_dir()
                            && p.file_name()
                                .is_some_and(|n| n.to_string_lossy().starts_with("ffmpeg-"))
                        {
                            let src_ff = if p.join("bin").join("ffmpeg").is_file() {
                                p.join("bin").join("ffmpeg")
                            } else {
                                p.join("ffmpeg")
                            };
                            if src_ff.is_file() {
                                let _ = fs::copy(&src_ff, &ffmpeg_bin);
                                #[cfg(unix)]
                                {
                                    use std::os::unix::fs::PermissionsExt;
                                    let _ = fs::set_permissions(
                                        &ffmpeg_bin,
                                        fs::Permissions::from_mode(0o755),
                                    );
                                }
                                copy_companion_ffprobe(&src_ff);
                            }
                            let _ = fs::remove_dir_all(p);
                            break;
                        }
                    }
                }
                let _ = fs::remove_file(&archive);
                if ffmpeg_bin.is_file() {
                    emit_log(
                        sender,
                        "OK",
                        "Portable FFmpeg for Linux installed successfully.",
                    );
                    return;
                }
            }
        }
    }

    #[cfg(target_os = "macos")]
    {
        // 1. Direct static binary download first (self-contained, immune to brew dylib upgrades)
        let arch = if std::env::consts::ARCH == "aarch64" {
            "arm64"
        } else {
            "x64"
        };
        let url = format!(
            "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/ffmpeg-darwin-{}",
            arch
        );

        emit_log(
            sender,
            "INFO",
            &format!(
                "Downloading static FFmpeg binary for macOS ({}) from GitHub...",
                arch
            ),
        );
        let dl_ok = download_file_with_progress(
            &url,
            &ffmpeg_bin,
            48,
            "Configuring FFmpeg...",
            "Downloading portable FFmpeg (macOS)",
            sender,
        )
        .is_ok()
            || os::create_hidden_command("curl")
                .args([
                    "-L",
                    "-f",
                    "-s",
                    "--max-time",
                    "180",
                    &url,
                    "-o",
                    &ffmpeg_bin.to_string_lossy(),
                ])
                .status()
                .map(|s| s.success())
                .unwrap_or(false);

        if dl_ok && ffmpeg_bin.is_file() {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(&ffmpeg_bin, fs::Permissions::from_mode(0o755));
            let _ = os::create_hidden_command("xattr")
                .args(["-d", "com.apple.quarantine", &ffmpeg_bin.to_string_lossy()])
                .status();
            if verify_ffmpeg_bin(&ffmpeg_bin) {
                emit_log(
                    sender,
                    "OK",
                    &format!(
                        "Portable static FFmpeg for macOS ({}) installed and verified.",
                        arch
                    ),
                );
                return;
            }
            let _ = fs::remove_file(&ffmpeg_bin);
            emit_log(
                sender,
                "WARN",
                "Downloaded static FFmpeg failed verification on macOS; trying Homebrew fallback...",
            );
        }

        // 2. Homebrew fallback via symlink (never copies dynamic Mach-O binary)
        for brew_p in ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/local/bin/ffmpeg"] {
            if link_homebrew_ffmpeg(Path::new(brew_p)) {
                emit_log(
                    sender,
                    "OK",
                    &format!("Linked Homebrew FFmpeg ({}) into bin/ directory.", brew_p),
                );
                return;
            }
        }

        if let Ok(output) = os::create_hidden_command("which").arg("brew").output() {
            if output.status.success() {
                emit_log(
                    sender,
                    "INFO",
                    "Homebrew detected; installing FFmpeg via brew...",
                );
                let _ = os::create_hidden_command("brew")
                    .args(["install", "ffmpeg"])
                    .status();
                for brew_p in ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"] {
                    if link_homebrew_ffmpeg(Path::new(brew_p)) {
                        emit_log(sender, "OK", "Installed and linked Homebrew FFmpeg.");
                        return;
                    }
                }
            }
        }
    }

    // Secondary fallback: check system ffmpeg on any platform
    #[cfg(not(target_os = "macos"))]
    {
        let which_cmd = if cfg!(target_os = "windows") {
            "where"
        } else {
            "which"
        };
        if let Ok(output) = os::create_hidden_command(which_cmd)
            .arg(ffmpeg_name)
            .output()
        {
            if output.status.success() {
                let sys_ff = String::from_utf8_lossy(&output.stdout)
                    .lines()
                    .next()
                    .unwrap_or("")
                    .trim()
                    .to_string();
                if !sys_ff.is_empty()
                    && Path::new(&sys_ff).is_file()
                    && fs::copy(&sys_ff, &ffmpeg_bin).is_ok()
                {
                    #[cfg(unix)]
                    {
                        use std::os::unix::fs::PermissionsExt;
                        let _ = fs::set_permissions(&ffmpeg_bin, fs::Permissions::from_mode(0o755));
                    }
                    if verify_ffmpeg_bin(&ffmpeg_bin) {
                        emit_log(
                            sender,
                            "OK",
                            &format!("Copied system FFmpeg ({}) as local runtime binary.", sys_ff),
                        );
                        return;
                    }
                    let _ = fs::remove_file(&ffmpeg_bin);
                }
            }
        }
    }

    #[cfg(target_os = "macos")]
    {
        for path in ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/local/bin/ffmpeg"] {
            if link_homebrew_ffmpeg(Path::new(path)) {
                emit_log(
                    sender,
                    "OK",
                    &format!("Linked Homebrew FFmpeg ({}) into bin/ directory.", path),
                );
                return;
            }
        }
    }

    emit_log(
        sender,
        "WARN",
        "Could not download portable FFmpeg. System FFmpeg will be used if present.",
    );
}

fn find_whisper_server_parent(dir: &Path, exe_name: &str) -> Option<PathBuf> {
    if dir.join(exe_name).is_file() {
        return Some(dir.to_path_buf());
    }
    if let Ok(entries) = fs::read_dir(dir) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir() {
                if let Some(found) = find_whisper_server_parent(&p, exe_name) {
                    return Some(found);
                }
            }
        }
    }
    None
}

fn resolve_wcpp_release_url(asset_suffix: &str, fallback_url: &str) -> String {
    if let Ok(resp) = ureq::get("https://api.github.com/repos/lemonade-sdk/whisper.cpp-rocm/releases/latest")
        .set("User-Agent", "badwords-installer")
        .timeout(std::time::Duration::from_secs(6))
        .call()
    {
        if let Ok(json) = resp.into_json::<serde_json::Value>() {
            if let Some(assets) = json.get("assets").and_then(|a| a.as_array()) {
                for asset in assets {
                    if let Some(dl) = asset.get("browser_download_url").and_then(|u| u.as_str()) {
                        if dl.ends_with(asset_suffix) {
                            return dl.to_string();
                        }
                    }
                }
            }
        }
    }
    fallback_url.to_string()
}

/// Ensures prebuilt whisper-server (+ Vulkan/CPU shared libs) exists under bin/whisper_cpp/.
/// Downloads directly from external upstream lemonade-sdk/whisper.cpp-rocm releases.
fn ensure_whisper_cpp(bin_dir: &Path, use_vulkan: bool, sender: &EventSender) -> bool {
    let wcpp_dir = bin_dir.join("whisper_cpp");
    let exe_name = if cfg!(target_os = "windows") {
        "whisper-server.exe"
    } else {
        "whisper-server"
    };
    let vk_lib_name = if cfg!(target_os = "windows") {
        "ggml-vulkan.dll"
    } else {
        "libggml-vulkan.so"
    };

    let exe_path = wcpp_dir.join(exe_name);
    let already_ready = exe_path.is_file() && (!use_vulkan || wcpp_dir.join(vk_lib_name).is_file());
    if already_ready {
        emit_log(
            sender,
            "OK",
            &format!("whisper-server binary verified ({})", exe_path.display()),
        );
        return true;
    }

    let (asset_suffix, fallback_url, is_zip) = if cfg!(target_os = "windows") {
        if use_vulkan {
            (
                "windows-vulkan-x64.zip",
                "https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-windows-vulkan-x64.zip",
                true,
            )
        } else {
            (
                "windows-cpu-x64.zip",
                "https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-windows-cpu-x64.zip",
                true,
            )
        }
    } else if cfg!(target_os = "macos") {
        if detect_hardware_tier() != HardwareTier::AppleSilicon {
            emit_log(
                sender,
                "INFO",
                "Intel Mac (x86_64) uses CPU Faster-Whisper; skipping arm64 whisper-server binary.",
            );
            return false;
        }
        (
            "darwin-metal-arm64.tar.gz",
            "https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-darwin-metal-arm64.tar.gz",
            false,
        )
    } else if use_vulkan {
        (
            "linux-vulkan-x86_64.tar.gz",
            "https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-linux-vulkan-x86_64.tar.gz",
            false,
        )
    } else {
        (
            "linux-cpu-x86_64.tar.gz",
            "https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-linux-cpu-x86_64.tar.gz",
            false,
        )
    };

    let url = resolve_wcpp_release_url(asset_suffix, fallback_url);
    emit_log(
        sender,
        "INFO",
        &format!(
            "Downloading prebuilt whisper.cpp server ({}) from {}...",
            if use_vulkan { "Vulkan GPU" } else { "CPU" },
            url
        ),
    );

    let temp_root = std::env::temp_dir().join("badwords_wcpp_dl");
    let _ = fs::remove_dir_all(&temp_root);
    let _ = fs::create_dir_all(&temp_root);
    let archive_path = temp_root.join(if is_zip { "wcpp.zip" } else { "wcpp.tar.gz" });
    let extract_dir = temp_root.join("extracted");
    let _ = fs::create_dir_all(&extract_dir);

    let mut dl_ok = download_file_with_progress(
        &url,
        &archive_path,
        52,
        "Configuring AI engine...",
        "Downloading whisper.cpp native runtime",
        sender,
    )
    .is_ok();
    if !dl_ok && url != fallback_url {
        dl_ok = download_file_with_progress(
            fallback_url,
            &archive_path,
            52,
            "Configuring AI engine...",
            "Downloading whisper.cpp native runtime",
            sender,
        )
        .is_ok();
    }
    if !dl_ok {
        let _ = fs::remove_dir_all(&temp_root);
        emit_log(
            sender,
            "WARN",
            "Failed to download prebuilt whisper.cpp runtime archive.",
        );
        return false;
    }

    let extracted_ok = if is_zip {
        extract_zip(&archive_path, &extract_dir).is_ok()
    } else {
        os::create_hidden_command("tar")
            .args([
                "-xzf",
                &archive_path.to_string_lossy(),
                "-C",
                &extract_dir.to_string_lossy(),
            ])
            .status()
            .is_ok_and(|s| s.success())
    };

    if extracted_ok {
        if let Some(src_dir) = find_whisper_server_parent(&extract_dir, exe_name) {
            let _ = fs::create_dir_all(&wcpp_dir);
            if let Ok(entries) = fs::read_dir(&src_dir) {
                for entry in entries.flatten() {
                    let sp = entry.path();
                    if !sp.is_file() {
                        continue;
                    }
                    let fname = entry.file_name().to_string_lossy().to_string();
                    let keep = fname == exe_name
                        || fname.ends_with(".dll")
                        || fname.contains(".so")
                        || fname.ends_with(".dylib");
                    if !keep {
                        continue;
                    }
                    let dp = wcpp_dir.join(&fname);
                    if fs::copy(&sp, &dp).is_ok() {
                        os::unblock_file(&dp);
                        #[cfg(unix)]
                        if fname == exe_name || fname.contains(".so") || fname.ends_with(".dylib") {
                            use std::os::unix::fs::PermissionsExt;
                            let _ = fs::set_permissions(&dp, fs::Permissions::from_mode(0o755));
                        }
                    }
                }
            }
        }
    }

    let _ = fs::remove_dir_all(&temp_root);
    let installed = exe_path.is_file();
    if installed {
        emit_log(
            sender,
            "OK",
            &format!("whisper.cpp server installed in {}", wcpp_dir.display()),
        );
    } else {
        emit_log(sender, "WARN", "whisper-server executable not found in archive.");
    }
    installed
}

fn tier_name_for_sync(tier: HardwareTier) -> &'static str {
    match tier {
        HardwareTier::NvidiaCuda => "NvidiaCuda",
        HardwareTier::VulkanGpu => "VulkanGpu",
        HardwareTier::AppleSilicon => "AppleSilicon",
        HardwareTier::StandardCpu => "StandardCpu",
    }
}

fn is_macos_symbol_error_text(err_text: &str) -> bool {
    let low = err_text.to_lowercase();
    low.contains("symbol not found")
        || low.contains("_os_sync_wait_on_address")
        || low.contains("built for macos")
        || low.contains("which is newer than running os")
}

fn is_linux_shared_lib_error_text(err_text: &str) -> bool {
    let low = err_text.to_lowercase();
    low.contains("cannot open shared object file")
        || low.contains("libegl.so")
        || low.contains("libgl.so")
        || low.contains("libopengl.so")
        || low.contains("libxkbcommon")
}

fn probe_pyside6_widgets_real(v_py: &Path) -> Result<(), String> {
    match os::create_hidden_command(v_py)
        .env("QT_QPA_PLATFORM", "offscreen")
        .args(["-c", "import PySide6.QtCore, PySide6.QtWidgets"])
        .output()
    {
        Ok(out) if out.status.success() => Ok(()),
        Ok(out) => {
            let err = format!(
                "{}\n{}",
                String::from_utf8_lossy(&out.stderr),
                String::from_utf8_lossy(&out.stdout)
            );
            Err(err.trim().to_string())
        }
        Err(e) => Err(e.to_string()),
    }
}

fn uninstall_pyside6_packages(v_py: &Path) {
    let _ = os::create_hidden_command(v_py)
        .args([
            "-m",
            "pip",
            "uninstall",
            "-y",
            "PySide6",
            "PySide6_Essentials",
            "PySide6_Addons",
            "shiboken6",
        ])
        .output();
}

/// Ensures PySide6.QtCore + PySide6.QtWidgets import cleanly, automatically downgrading to
/// PySide6<6.10 (or <6.9) on macOS < 14.4 symbol-lookup errors (#014).
fn ensure_pyside6_with_fallback(
    v_py: &Path,
    main_pct_start: u32,
    main_pct_end: u32,
    sender: &EventSender,
) -> bool {
    if let Ok(()) = probe_pyside6_widgets_real(v_py) {
        if !is_host_macos_below_14_4() {
            return true;
        }
        // On macOS < 14.4 also make sure PySide6 is strictly < 6.10
        let ver_ok = os::create_hidden_command(v_py)
            .args([
                "-c",
                "import PySide6; p=[int(x) for x in PySide6.__version__.split('.')[:2]]; assert tuple(p) < (6, 10)",
            ])
            .output()
            .is_ok_and(|o| o.status.success());
        if ver_ok {
            return true;
        }
    }

    let primary_spec = host_pyside6_requirement();
    emit_log(
        sender,
        "INFO",
        &format!("Installing/repairing PySide6 framework ({})...", primary_spec),
    );
    let ok = run_pip_install_streaming(
        v_py,
        &["--upgrade", "--force-reinstall", primary_spec],
        main_pct_start,
        main_pct_end,
        "Installing GUI framework...",
        "Downloading and installing PySide6 Qt framework",
        sender,
    );
    if !ok {
        emit_log(sender, "WARN", "PySide6 pip installation returned non-zero status; probing import...");
    }

    match probe_pyside6_widgets_real(v_py) {
        Ok(()) => true,
        Err(err_text) if cfg!(target_os = "macos") || is_macos_symbol_error_text(&err_text) => {
            emit_log(
                sender,
                "WARN",
                "PySide6 macOS symbol mismatch detected; downgrading cleanly to PySide6<6.10...",
            );
            uninstall_pyside6_packages(v_py);
            let _ = run_pip_install_streaming(
                v_py,
                &["PySide6<6.10"],
                main_pct_start,
                main_pct_end,
                "Installing compatible GUI framework...",
                "Downgrading PySide6 for macOS compatibility (< 6.10)",
                sender,
            );
            if probe_pyside6_widgets_real(v_py).is_ok() {
                return true;
            }
            emit_log(
                sender,
                "WARN",
                "PySide6<6.10 still mismatched; trying final fallback PySide6<6.9...",
            );
            uninstall_pyside6_packages(v_py);
            let _ = run_pip_install_streaming(
                v_py,
                &["PySide6<6.9"],
                main_pct_start,
                main_pct_end,
                "Installing compatible GUI framework...",
                "Installing PySide6 6.8 LTS for macOS compatibility",
                sender,
            );
            probe_pyside6_widgets_real(v_py).is_ok()
        }
        Err(err_text) if cfg!(target_os = "linux") && is_linux_shared_lib_error_text(&err_text) => {
            emit_log(
                sender,
                "ERROR",
                &format!(
                    "Missing Linux OS GUI runtime library while loading PySide6 ({}). Install desktop OpenGL/EGL packages (e.g. Debian/Ubuntu: sudo apt install libegl1 libgl1 libopengl0 libxkbcommon-x11-0).",
                    err_text.lines().next().unwrap_or("shared library missing")
                ),
            );
            false
        }
        Err(err_text) => {
            emit_log(sender, "ERROR", &format!("PySide6 probe failed: {}", err_text));
            false
        }
    }
}

/// Verifies presence and live importability of critical BadWords packages in venv.
/// Returns list of pip requirement specifiers that failed to import or verify for `tier`.
/// S2B 4-tier policy:
/// - NvidiaCuda: core + faster-whisper + av<19 + nvidia-cublas-cu12 + nvidia-cudnn-cu12
/// - VulkanGpu / StandardCpu: core + lightweight faster-whisper + av<19 (ZERO nvidia-*/torch!)
/// - AppleSilicon: core (+ MLX installed separately; no faster-whisper/nvidia-*)
fn check_missing_dependencies(v_py: &Path, tier: HardwareTier) -> Vec<String> {
    let mut missing = Vec::new();

    // 1. PySide6 (real QtCore + QtWidgets import guarded with QT_QPA_PLATFORM=offscreen)
    let mut pyside_ok = probe_pyside6_widgets_real(v_py).is_ok();
    if pyside_ok && is_host_macos_below_14_4() {
        pyside_ok = os::create_hidden_command(v_py)
            .args([
                "-c",
                "import PySide6; p=[int(x) for x in PySide6.__version__.split('.')[:2]]; assert tuple(p) < (6, 10)",
            ])
            .output()
            .is_ok_and(|o| o.status.success());
    }
    if !pyside_ok {
        missing.push(host_pyside6_requirement().to_string());
    }

    // 2. ONNX Runtime + numpy (hybrid CTC word aligner & Silero VAD on all platforms)
    let ort_ok = os::create_hidden_command(v_py)
        .args(["-c", "import onnxruntime, numpy"])
        .output()
        .is_ok_and(|o| o.status.success());
    if !ort_ok {
        missing.push("onnxruntime".to_string());
        missing.push("numpy".to_string());
    }

    // 3. anyascii (multilingual romanization for CTC forced alignment)
    let anyascii_ok = os::create_hidden_command(v_py)
        .args(["-c", "import anyascii"])
        .output()
        .is_ok_and(|o| o.status.success());
    if !anyascii_ok {
        missing.push("anyascii".to_string());
    }

    // 4. num2words (localized cardinal number expansion for CTC)
    let num2words_ok = os::create_hidden_command(v_py)
        .args(["-c", "import num2words"])
        .output()
        .is_ok_and(|o| o.status.success());
    if !num2words_ok {
        missing.push("num2words".to_string());
    }

    // 5. pypdf
    let pypdf_ok = os::create_hidden_command(v_py)
        .args(["-c", "import pypdf"])
        .output()
        .is_ok_and(|o| o.status.success());
    if !pypdf_ok {
        missing.push("pypdf".to_string());
    }

    // 6. certifi (TLS root CA bundle for GitHub release & webhook HTTPS requests)
    let certifi_ok = os::create_hidden_command(v_py)
        .args(["-c", "import certifi"])
        .output()
        .is_ok_and(|o| o.status.success());
    if !certifi_ok {
        missing.push("certifi".to_string());
    }

    // 7. huggingface_hub (model downloads without symlink privilege issues)
    let hf_ok = os::create_hidden_command(v_py)
        .args(["-c", "import huggingface_hub"])
        .output()
        .is_ok_and(|o| o.status.success());
    if !hf_ok {
        missing.push("huggingface_hub".to_string());
    }

    // 8. faster-whisper + PyAV (< 19): required on NvidiaCuda, VulkanGpu (Option 1 CPU fallback),
    // and StandardCpu (primary cpu_fw engine). Skipped ONLY on AppleSilicon (MLX).
    // HARD INVARIANT: nvidia-cublas-cu12 / nvidia-cudnn-cu12 verified directly via real import on NvidiaCuda!
    if tier != HardwareTier::AppleSilicon {
        let whisper_ok = os::create_hidden_command(v_py)
            .args(["-c", "import faster_whisper, ctranslate2"])
            .output()
            .is_ok_and(|o| o.status.success());
        if !whisper_ok {
            missing.push("faster-whisper".to_string());
        }
        if tier == HardwareTier::NvidiaCuda {
            let cublas_ok = os::create_hidden_command(v_py)
                .args(["-c", "import nvidia.cublas"])
                .output()
                .is_ok_and(|o| o.status.success());
            if !cublas_ok {
                missing.push("nvidia-cublas-cu12".to_string());
            }
            let cudnn_ok = os::create_hidden_command(v_py)
                .args(["-c", "import nvidia.cudnn"])
                .output()
                .is_ok_and(|o| o.status.success());
            if !cudnn_ok {
                missing.push("nvidia-cudnn-cu12".to_string());
            }
        }
        let av_ok = os::create_hidden_command(v_py)
            .args(["-c", "import av; assert int(av.__version__.split('.')[0]) < 19"])
            .output()
            .is_ok_and(|o| o.status.success());
        if !av_ok {
            missing.push("av<19".to_string());
        }
    }

    missing
}

/// Configures the Python virtual environment, upgrades pip tools, and installs all dependencies
fn setup_python_environment(
    target_dir: &Path,
    python_cmd: Option<&str>,
    tier: HardwareTier,
    sender: &EventSender,
) -> bool {
    emit_progress(
        sender,
        55,
        2,
        "Configuring Python environment...",
        "Setting up isolated virtual environment",
    );
    let venv_dir = target_dir.join("venv");

    // Determine venv python & pip binaries
    #[cfg(target_os = "windows")]
    let v_py = venv_dir.join("Scripts").join("python.exe");
    #[cfg(not(target_os = "windows"))]
    let v_py = venv_dir.join("bin").join("python");

    let venv_valid = v_py.is_file()
        && os::create_hidden_command(&v_py)
            .arg("-c")
            .arg("import sys, encodings, pip; sys.exit(0 if (3, 10) <= sys.version_info < (3, 13) else 1)")
            .output()
            .is_ok_and(|o| o.status.success());
    if !venv_valid {
        if venv_dir.exists() {
            emit_log(
                sender,
                "WARN",
                "Existing venv is invalid or broken; recreating clean environment...",
            );
            let _ = fs::remove_dir_all(&venv_dir);
        }

        let resolved_py = python_cmd.map(|s| s.to_string()).or_else(find_python);
        let py_exec = match resolved_py {
            Some(p) => p,
            None => {
                emit_log(sender, "INFO", "Compatible Python runtime (3.10 - 3.12) not detected; downloading Python 3.12...");
                if os::install_system_python(sender) {
                    find_python().unwrap_or_else(|| "python".to_string())
                } else {
                    emit_log(
                        sender,
                        "ERROR",
                        "Could not obtain a compatible Python 3.10-3.12 runtime.",
                    );
                    return false;
                }
            }
        };

        emit_log(
            sender,
            "INFO",
            &format!(
                "Creating Python virtual environment in venv/ using {}...",
                py_exec
            ),
        );
        let status = os::create_hidden_command(&py_exec)
            .args(["-m", "venv", &venv_dir.to_string_lossy()])
            .status();

        if let Ok(st) = status {
            if st.success() {
                emit_log(
                    sender,
                    "OK",
                    "Virtual environment initialized successfully.",
                );
            } else {
                emit_log(
                    sender,
                    "WARN",
                    "Standard venv creation failed; attempting virtualenv fallback.",
                );
                let _ = os::create_hidden_command(&py_exec)
                    .args(["-m", "pip", "install", "virtualenv", "--quiet"])
                    .status();
                let _ = os::create_hidden_command(&py_exec)
                    .args(["-m", "virtualenv", &venv_dir.to_string_lossy()])
                    .status();
            }
        }
    } else {
        emit_log(sender, "OK", "Virtual environment verified and ready.");
    }

    if v_py.exists() {
        // Sub-step: pip, setuptools & wheel
        emit_log(sender, "INFO", "Upgrading pip, setuptools & wheel...");
        if run_pip_install_streaming(
            &v_py,
            &["--upgrade", "pip", "setuptools", "wheel"],
            60,
            68,
            "Configuring Python packages...",
            "Upgrading pip, setuptools & wheel",
            sender,
        ) {
            emit_log(sender, "OK", "Package manager tools updated.");
        } else {
            emit_log(
                sender,
                "WARN",
                "pip/setuptools/wheel upgrade returned non-zero status; continuing with existing tools.",
            );
        }

        // Sub-step: PySide6 (real QtCore + QtWidgets import + macOS < 14.4 symbol-safe pin)
        if !ensure_pyside6_with_fallback(&v_py, 68, 78, sender) {
            emit_log(
                sender,
                "WARN",
                "PySide6 verification failed; retry step will attempt recovery.",
            );
        } else {
            emit_progress_sub(
                sender,
                78,
                100,
                "Installing GUI framework...",
                "PySide6 framework verified",
            );
            emit_log(sender, "OK", "PySide6 is ready.");
        }

        // Sub-step: Core ASR v2 packages (onnxruntime + CTC helpers + pypdf + certifi + huggingface_hub)
        emit_log(sender, "INFO", "Installing/upgrading ASR v2 ONNX runtime & core libraries...");
        let core_ok = run_pip_install_streaming(
            &v_py,
            &[
                "--upgrade",
                "onnxruntime",
                "numpy",
                "anyascii",
                "num2words",
                "pypdf",
                "certifi",
                "huggingface_hub",
            ],
            78,
            85,
            "Installing AI speech engine...",
            "Downloading ONNX aligner runtime & core dependencies",
            sender,
        );
        if core_ok {
            emit_log(sender, "OK", "ONNX Runtime, anyascii, num2words, PyPDF and certifi ready.");
        } else {
            emit_log(
                sender,
                "WARN",
                "One or more core ASR v2 packages failed to install cleanly; verification will retry.",
            );
        }

        // Sub-step: Hardware Acceleration (4-tier S2B policy)
        // - NvidiaCuda: faster-whisper + av<19 + nvidia-cublas-cu12 + nvidia-cudnn-cu12
        // - VulkanGpu / StandardCpu: lightweight faster-whisper + av<19 (~60 MB, ZERO nvidia-*/torch!)
        // - AppleSilicon: MLX engine below (no faster-whisper/nvidia-*)
        if tier == HardwareTier::NvidiaCuda {
            emit_log(
                sender,
                "INFO",
                "Installing/upgrading faster-whisper, av<19, nvidia-cublas-cu12 and nvidia-cudnn-cu12...",
            );
            let cuda_ok = run_pip_install_streaming(
                &v_py,
                // av<19: PyAV 19 removed av.open(metadata_errors=...), which faster-whisper <= 1.2.1 still passes
                &[
                    "--upgrade",
                    "faster-whisper",
                    "av<19",
                    "nvidia-cublas-cu12",
                    "nvidia-cudnn-cu12",
                ],
                85,
                90,
                "Installing GPU acceleration...",
                "Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)",
                sender,
            );
            if cuda_ok {
                emit_log(
                    sender,
                    "OK",
                    "NVIDIA CUDA 12 hardware acceleration packages installed.",
                );
            } else {
                emit_log(
                    sender,
                    "WARN",
                    "NVIDIA CUDA 12 package installation reported an issue; verification will retry.",
                );
            }
        } else if tier != HardwareTier::AppleSilicon {
            emit_log(
                sender,
                "INFO",
                "Installing lightweight CPU Faster-Whisper runtime (faster-whisper, av<19; zero CUDA/PyTorch)...",
            );
            let cpu_fw_ok = run_pip_install_streaming(
                &v_py,
                // av<19: PyAV 19 removed av.open(metadata_errors=...), which faster-whisper <= 1.2.1 still passes
                &["--upgrade", "faster-whisper", "av<19"],
                85,
                90,
                "Configuring AI engine...",
                "Installing lightweight Faster-Whisper CPU runtime (no CUDA)",
                sender,
            );
            if cpu_fw_ok {
                emit_log(
                    sender,
                    "OK",
                    "Lightweight Faster-Whisper CPU runtime installed (zero NVIDIA/CUDA bloat).",
                );
            } else {
                emit_log(
                    sender,
                    "WARN",
                    "Faster-Whisper CPU runtime installation reported an issue; verification will retry.",
                );
            }
        } else {
            emit_progress_sub(
                sender,
                90,
                100,
                "Configuring AI engine...",
                "Preparing Apple Silicon MLX runtime",
            );
        }

        // Apple Silicon: GPU transcription engine (mlx-whisper), without PyTorch (only its model
        // converter needs torch). Optional: on failure BadWords keeps using the CPU engine.
        if tier == HardwareTier::AppleSilicon {
            emit_log(sender, "INFO", "Installing Apple GPU engine (MLX)...");
            let mlx_ok = run_pip_install_streaming(
                &v_py,
                &["--upgrade", "--no-deps", "mlx-whisper"],
                90,
                90,
                "Installing Apple GPU engine...",
                "Downloading MLX Whisper",
                sender,
            ) && run_pip_install_streaming(
                &v_py,
                &[
                    "--upgrade",
                    "mlx",
                    "numba",
                    "scipy",
                    "tiktoken",
                    "more-itertools",
                    "tqdm",
                    "huggingface_hub",
                ],
                90,
                90,
                "Installing Apple GPU engine...",
                "Downloading MLX runtime",
                sender,
            );
            if mlx_ok {
                emit_log(sender, "OK", "Apple GPU engine (MLX) installed.");
            } else {
                emit_log(sender, "WARN", "Apple GPU engine (MLX) could not be installed. Transcription will use the CPU.");
            }
        }

        // ── Comprehensive Package Verification & Auto-Recovery ──
        emit_progress_sub(
            sender,
            90,
            0,
            "Verifying packages...",
            "Checking installed AI and GUI modules",
        );
        let pkg_summary = if tier != HardwareTier::AppleSilicon {
            "PySide6, ONNX Runtime, ASR v2 core, faster-whisper, pypdf, certifi"
        } else {
            "PySide6, ONNX Runtime, ASR v2 core, pypdf, certifi"
        };
        emit_log(
            sender,
            "INFO",
            &format!("Verifying installed dependencies ({})...", pkg_summary),
        );

        let mut missing = check_missing_dependencies(&v_py, tier);
        let mut retry_count = 0;
        const MAX_RETRIES: usize = 2;

        while !missing.is_empty() && retry_count < MAX_RETRIES {
            retry_count += 1;
            emit_log(
                sender,
                "WARN",
                &format!(
                    "Missing or incomplete dependencies detected: {}. Network or download issue suspected. Retrying download (attempt {}/{})...",
                    missing.join(", "), retry_count, MAX_RETRIES
                ),
            );
            emit_progress_sub(
                sender,
                90,
                0,
                "Retrying missing packages...",
                &format!(
                    "Re-downloading {} (attempt {}/{})",
                    missing.join(", "),
                    retry_count,
                    MAX_RETRIES
                ),
            );

            let mut repair_args: Vec<&str> = vec!["--upgrade", "--force-reinstall"];
            for m in &missing {
                repair_args.push(m.as_str());
            }
            let retry_ok = run_pip_install_streaming(
                &v_py,
                &repair_args,
                90,
                92,
                "Repairing missing/broken libraries...",
                "Recovering failed package downloads",
                sender,
            );
            if !retry_ok {
                emit_log(sender, "WARN", "Retry pip command exited with non-zero status.");
            }

            if is_host_macos_below_14_4()
                || missing.iter().any(|m| m.starts_with("PySide6"))
            {
                let _ = ensure_pyside6_with_fallback(&v_py, 90, 92, sender);
            }

            missing = check_missing_dependencies(&v_py, tier);
        }

        if !missing.is_empty() {
            let linux_so_err = if cfg!(target_os = "linux") && missing.iter().any(|m| m.starts_with("PySide6")) {
                probe_pyside6_widgets_real(&v_py).err().filter(|e| is_linux_shared_lib_error_text(e))
            } else {
                None
            };
            if let Some(so_err) = linux_so_err {
                emit_log(
                    sender,
                    "ERROR",
                    &format!(
                        "Missing Linux system GUI runtime library for PySide6 ({}). Install desktop OpenGL/EGL packages (Debian/Ubuntu: sudo apt install libegl1 libgl1 libopengl0 libxkbcommon-x11-0).",
                        so_err.lines().next().unwrap_or("shared library missing")
                    ),
                );
                emit_progress_sub(
                    sender,
                    90,
                    0,
                    "System GUI library missing",
                    "Install libegl1 / libgl1 on Linux and retry",
                );
            } else {
                emit_log(
                    sender,
                    "ERROR",
                    &format!(
                        "Network error: Failed to download and verify required packages: {}. Please check your internet connection.",
                        missing.join(", ")
                    ),
                );
                emit_progress_sub(
                    sender,
                    90,
                    0,
                    "Package verification failed",
                    "Network error: missing required libraries",
                );
            }
            return false;
        }

        emit_log(
            sender,
            "OK",
            &format!("All required packages ({}) successfully verified.", pkg_summary),
        );

        // Final linking
        emit_progress_sub(
            sender,
            91,
            100,
            "Creating library links...",
            "Linking site-packages for DaVinci Resolve integration",
        );
        link_site_packages_for_resolve(target_dir, sender);
        return true;
    }
    false
}

/// Links site-packages to target_dir/libs for DaVinci Resolve script execution
fn link_site_packages_for_resolve(target_dir: &Path, sender: &EventSender) {
    let libs_dir = target_dir.join("libs");
    let venv_dir = target_dir.join("venv");

    if libs_dir.is_symlink() || libs_dir.exists() {
        let _ = fs::remove_file(&libs_dir);
        let _ = fs::remove_dir_all(&libs_dir);
    }

    #[cfg(unix)]
    {
        let site_packages_parent = venv_dir.join("lib");
        if let Ok(entries) = fs::read_dir(&site_packages_parent) {
            for entry in entries.flatten() {
                let sp = entry.path().join("site-packages");
                if sp.is_dir() {
                    let _ = std::os::unix::fs::symlink(&sp, &libs_dir);
                    emit_log(sender, "OK", "Libs symlink created.");
                    return;
                }
            }
        }
    }
    #[cfg(target_os = "windows")]
    {
        let sp = venv_dir.join("Lib").join("site-packages");
        if sp.is_dir() {
            let _ = std::os::windows::fs::symlink_dir(&sp, &libs_dir);
            emit_log(sender, "OK", "Libs junction created.");
        }
    }
}

/// Fast reconfiguration of relocated Python virtual environment preserving all copied packages without re-downloading
fn reconfigure_relocated_python_environment(to_dir: &Path, sender: &EventSender) -> bool {
    emit_log(
        sender,
        "INFO",
        "Reconfiguring relocated Python virtual environment...",
    );
    let venv_dir = to_dir.join("venv");
    if !venv_dir.is_dir() {
        return false;
    }

    link_site_packages_for_resolve(to_dir, sender);

    #[cfg(target_os = "windows")]
    let v_py = venv_dir.join("Scripts").join("python.exe");
    #[cfg(not(target_os = "windows"))]
    let v_py = venv_dir.join("bin").join("python");

    #[cfg(not(target_os = "windows"))]
    {
        if !v_py.exists() {
            if let Some(sys_py) = find_python() {
                let bin_dir = venv_dir.join("bin");
                let _ = fs::create_dir_all(&bin_dir);
                let _ = fs::remove_file(&v_py);
                let _ = std::os::unix::fs::symlink(&sys_py, &v_py);
                let py3 = bin_dir.join("python3");
                let _ = fs::remove_file(&py3);
                let _ = std::os::unix::fs::symlink(&sys_py, &py3);
            }
        }
    }

    if v_py.is_file() {
        let test_ok = os::create_hidden_command(&v_py)
            .env("QT_QPA_PLATFORM", "offscreen")
            .args(["-c", "import PySide6.QtCore, onnxruntime, numpy, anyascii, num2words, pypdf"])
            .output()
            .is_ok_and(|o| o.status.success());
        if test_ok {
            emit_log(sender, "OK", "Preserved all existing packages and GPU acceleration libraries from previous location.");
            return true;
        }
    }

    emit_log(
        sender,
        "WARN",
        "Relocated venv needed refresh; rebuilding environment...",
    );
    let tier = detect_hardware_tier();
    setup_python_environment(to_dir, None, tier, sender)
}

fn remove_part_files_recursively(dir: &Path) {
    if let Ok(entries) = fs::read_dir(dir) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir() {
                remove_part_files_recursively(&p);
            } else if p.extension().is_some_and(|e| e == "part") {
                let _ = fs::remove_file(&p);
            }
        }
    }
}

/// Runs `setupfiles/asr_sync.py` to:
/// 1) Sync ASR v2 pip packages & Decision 2A obsolete artifact cleanup
/// 2) Pre-download default large-v3 + dual ONNX aligners + Silero VAD unless skipped/cancelled.
fn run_asr_sync_and_predownload(
    target_dir: &Path,
    tier: HardwareTier,
    prev_version: Option<&str>,
    mode: &str,
    skip_pip: bool,
    skip_models: bool,
    skip_flag: &Arc<AtomicBool>,
    sender: &EventSender,
) {
    let script_path = target_dir.join("setupfiles").join("asr_sync.py");
    if !script_path.is_file() {
        emit_log(
            sender,
            "WARN",
            "asr_sync.py helper not found; skipping ASR model sync/pre-download.",
        );
        return;
    }

    #[cfg(target_os = "windows")]
    let v_py = target_dir.join("venv").join("Scripts").join("python.exe");
    #[cfg(not(target_os = "windows"))]
    let v_py = {
        let p3 = target_dir.join("venv").join("bin").join("python3");
        if p3.is_file() {
            p3
        } else {
            target_dir.join("venv").join("bin").join("python")
        }
    };
    if !v_py.is_file() {
        emit_log(
            sender,
            "WARN",
            "Virtual environment Python not found; skipping ASR model sync.",
        );
        return;
    }

    let wants_predownload = (mode == "predownload" || mode == "all") && !skip_models;
    if wants_predownload {
        if skip_flag.load(Ordering::Relaxed) {
            emit_log(sender, "INFO", "AI model pre-download skipped by user.");
            return;
        }
        emit_predownload_state(sender, true);
        emit_progress_sub(
            sender,
            92,
            0,
            "Downloading AI models...",
            "Preparing default large-v3 model & ONNX aligners",
        );
    }

    let mut cmd = os::create_hidden_command(&v_py);
    cmd.env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .arg(&script_path)
        .arg("--install-dir")
        .arg(target_dir)
        .arg("--tier")
        .arg(tier_name_for_sync(tier))
        .arg("--mode")
        .arg(mode);
    if let Some(prev) = prev_version {
        if !prev.trim().is_empty() {
            cmd.arg("--prev-version").arg(prev.trim());
        }
    }
    if skip_pip {
        cmd.arg("--skip-pip");
    }
    if skip_models {
        cmd.arg("--skip-models");
    }
    cmd.stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped());

    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            if wants_predownload {
                emit_predownload_state(sender, false);
            }
            emit_log(
                sender,
                "WARN",
                &format!("Could not launch ASR model sync helper: {}. Models will download later.", e),
            );
            return;
        }
    };

    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    let sender_out = sender.clone();
    let skip_out = Arc::clone(skip_flag);
    let out_handle = std::thread::spawn(move || {
        use std::io::BufRead;
        if let Some(out) = stdout {
            let reader = std::io::BufReader::new(out);
            for line in reader.lines().map_while(Result::ok) {
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    continue;
                }
                if let Some(rest) = trimmed.strip_prefix("BW_DL_PROGRESS:") {
                    let parts: Vec<&str> = rest.trim().splitn(4, '|').collect();
                    if parts.len() == 4 {
                        let ov = parts[0].trim().parse::<u32>().unwrap_or(0).min(100);
                        let sub = parts[1].trim().parse::<u32>().unwrap_or(0).min(100);
                        let stage = parts[2].trim();
                        let detail = parts[3].trim();
                        let mapped = 92 + ((ov * 7) / 100);
                        if !skip_out.load(Ordering::Relaxed) {
                            emit_progress_sub(&sender_out, mapped, sub, stage, detail);
                        }
                    }
                } else if let Some(msg) = trimmed.strip_prefix("[WARN]") {
                    emit_log(&sender_out, "WARN", msg.trim());
                } else if let Some(msg) = trimmed.strip_prefix("[SYNC]") {
                    emit_log(&sender_out, "INFO", msg.trim());
                } else if let Some(msg) = trimmed.strip_prefix("[OK]") {
                    emit_log(&sender_out, "OK", msg.trim());
                } else if let Some(msg) = trimmed.strip_prefix("[INFO]") {
                    emit_log(&sender_out, "INFO", msg.trim());
                } else {
                    emit_log(&sender_out, "INFO", trimmed);
                }
            }
        }
    });

    let err_handle = std::thread::spawn(move || {
        use std::io::Read;
        let mut buf = String::new();
        if let Some(mut err) = stderr {
            let _ = err.read_to_string(&mut buf);
        }
        buf
    });

    let mut skipped_by_user = false;
    loop {
        if wants_predownload && skip_flag.load(Ordering::Relaxed) {
            let _ = child.kill();
            skipped_by_user = true;
            break;
        }
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) => std::thread::sleep(std::time::Duration::from_millis(120)),
            Err(_) => break,
        }
    }
    let _ = child.wait();
    let _ = out_handle.join();
    let err_text = err_handle.join().unwrap_or_default();

    if skipped_by_user {
        remove_part_files_recursively(&target_dir.join("models"));
        emit_log(
            sender,
            "INFO",
            "AI model pre-download skipped by user; models will be downloaded on first analysis.",
        );
    } else if !err_text.trim().is_empty() {
        emit_log(
            sender,
            "WARN",
            &format!("ASR sync note: {}", err_text.trim()),
        );
    }

    if wants_predownload {
        emit_predownload_state(sender, false);
    }
}

/// Internal core installation engine supporting standard and developer installs
fn run_install_core(
    target_dir: PathBuf,
    create_desktop: bool,
    #[allow(unused_variables)] create_menu: bool,
    is_dev: bool,
    branch: Option<String>,
    version: Option<String>,
    skip_models: bool,
    skip_flag: Arc<AtomicBool>,
    sender: EventSender,
) {
    std::thread::spawn(move || {
        emit_log(
            &sender,
            "INFO",
            &format!("Starting BadWords {} installation...", APP_VERSION),
        );
        emit_progress(
            &sender,
            5,
            0,
            "Checking environment...",
            "Detecting Python runtime & GPU hardware",
        );

        // Capture existing version BEFORE deploying over target_dir (needed for Decision 2A migration).
        let prev_version = read_app_version_from_dir(&target_dir);
        if let Some(ref pv) = prev_version {
            emit_log(&sender, "INFO", &format!("Detected existing BadWords version: {}", pv));
        }

        // 1. Hardware detection (S2B unified 4-tier classification + NVIDIA driver >= 525)
        let tier = detect_hardware_tier();
        let has_vulkan = tier == HardwareTier::VulkanGpu;
        let gpu_label = match tier {
            HardwareTier::NvidiaCuda => "NVIDIA CUDA 12 (Faster-Whisper)",
            HardwareTier::VulkanGpu => "AMD / Intel Vulkan GPU (whisper.cpp FP16 + CPU Faster-Whisper fallback)",
            HardwareTier::AppleSilicon => "Apple Silicon (MLX)",
            HardwareTier::StandardCpu => "CPU (Faster-Whisper int8)",
        };
        emit_log(
            &sender,
            "INFO",
            &format!("AI Acceleration Mode: {}", gpu_label),
        );

        // 1b. On fresh Windows 10/11 PCs, ensure Microsoft VC++ 2015-2022 Redistributable is installed
        #[cfg(target_os = "windows")]
        {
            os::windows::ensure_vc_redist(&sender);
        }

        // 2. System Python Check & Auto-Installation (Required for DaVinci Resolve scripts menu!)
        let has_sys_py = os::has_system_python();
        if !has_sys_py {
            emit_log(&sender, "WARN", "Compatible System Python (3.10 - 3.12) not detected. Installing official Python 3.12...");
            emit_progress(
                &sender,
                10,
                0,
                "Installing System Python...",
                "Downloading and setting up official Python 3.12",
            );

            if os::install_system_python(&sender) {
                // Leave marker file so uninstaller knows Python was auto-installed
                let _ = fs::create_dir_all(&target_dir);
                let _ = fs::write(target_dir.join(".python_auto_installed"), "1");
            } else {
                emit_log(&sender, "ERROR", "Could not automatically install system Python. DaVinci Resolve script integration may not be visible.");
            }
        } else {
            emit_log(
                &sender,
                "OK",
                "Compatible System Python (3.10 - 3.12) detected.",
            );
        }

        let python_cmd = find_python();
        if let Some(ref py) = python_cmd {
            emit_log(
                &sender,
                "OK",
                &format!("Using Python executable for venv: {}", py),
            );
        } else {
            emit_log(
                &sender,
                "WARN",
                "Python 3.10-3.12 binary not found in PATH; attempting fallback...",
            );
        }

        // 3. Prepare target directories
        let mut target_dir = target_dir;
        if target_dir.is_file() {
            if let Some(parent) = target_dir.parent() {
                emit_log(
                    &sender,
                    "WARN",
                    &format!("Target '{}' is a file, using parent directory '{}'.", target_dir.display(), parent.display()),
                );
                target_dir = parent.to_path_buf();
            }
        }

        emit_progress(
            &sender,
            18,
            1,
            "Creating directories...",
            "Setting up application folders",
        );
        let bin_dir = target_dir.join("bin");
        let models_dir = target_dir.join("models");
        let assets_parent = target_dir.join("assets");
        let assets_dir = assets_parent.join("icons");
        let bridge_dir = target_dir.join("bridge");
        let venv_dir = target_dir.join("venv");

        if let Err(e) = fs::create_dir_all(&target_dir) {
            if !target_dir.is_dir() {
                emit_log(
                    &sender,
                    "ERROR",
                    &format!("Failed to create destination directory: {}", e),
                );
                emit_complete(
                    &sender,
                    "install",
                    false,
                    "Failed to create installation directory.",
                );
                return;
            }
        }
        if bin_dir.is_file() { let _ = fs::remove_file(&bin_dir); }
        let _ = fs::create_dir_all(&bin_dir);
        if models_dir.is_file() { let _ = fs::remove_file(&models_dir); }
        let _ = fs::create_dir_all(&models_dir);
        if assets_parent.is_file() { let _ = fs::remove_file(&assets_parent); }
        if assets_dir.is_file() { let _ = fs::remove_file(&assets_dir); }
        let _ = fs::create_dir_all(&assets_dir);
        if bridge_dir.is_file() { let _ = fs::remove_file(&bridge_dir); }
        let _ = fs::create_dir_all(&bridge_dir);
        if venv_dir.is_file() { let _ = fs::remove_file(&venv_dir); }
        emit_log(
            &sender,
            "OK",
            &format!("Destination folder ready: {}", target_dir.display()),
        );

        // 4. Sync / Download source files first; deploy helpers clean old code ONLY after valid archive ready
        if is_dev || version.as_deref() == Some("LOCAL") {
            if let Some(ref br) = branch {
                emit_progress(
                    &sender,
                    30,
                    1,
                    &format!("Deploying branch '{}'...", br),
                    "Downloading branch archive",
                );
                if !deploy_branch_files(&target_dir, br, &sender) {
                    emit_complete(
                        &sender,
                        "install",
                        false,
                        "Failed to deploy BadWords branch package.",
                    );
                    return;
                }
            } else {
                emit_progress(
                    &sender,
                    30,
                    1,
                    "Deploying local files...",
                    "Copying local repository",
                );
                if !deploy_application_files(&target_dir, &sender) {
                    emit_complete(
                        &sender,
                        "install",
                        false,
                        "Failed to deploy BadWords application files.",
                    );
                    return;
                }
            }
            configure_no_self_upgrade(&target_dir, &sender);
        } else if let Some(ref ver) = version {
            emit_progress(
                &sender,
                30,
                1,
                &format!("Deploying version '{}'...", ver),
                "Downloading release archive",
            );
            if !deploy_version_files(&target_dir, ver, &sender) {
                emit_complete(
                    &sender,
                    "install",
                    false,
                    "Failed to deploy BadWords version package.",
                );
                return;
            }
        } else {
            emit_progress(
                &sender,
                30,
                1,
                "Deploying application files...",
                "Copying BadWords source and assets",
            );
            if !deploy_application_files(&target_dir, &sender) {
                emit_complete(
                    &sender,
                    "install",
                    false,
                    "Failed to deploy BadWords application files.",
                );
                return;
            }
        }

        // 5. Ensure portable FFmpeg + native whisper.cpp Vulkan runtime (VulkanGpu ONLY)
        emit_progress(
            &sender,
            45,
            1,
            "Checking FFmpeg...",
            "Configuring portable media engine",
        );
        ensure_ffmpeg(&bin_dir, &sender);
        if has_vulkan {
            ensure_whisper_cpp(&bin_dir, true, &sender);
        }

        // 6. Virtual Environment & Python Packages (1:1 with setup.py)
        if !setup_python_environment(&target_dir, python_cmd.as_deref(), tier, &sender) {
            emit_log(
                &sender,
                "ERROR",
                "Failed to initialize Python virtual environment.",
            );
            emit_complete(
                &sender,
                "install",
                false,
                "Failed to initialize Python virtual environment.",
            );
            return;
        }

        // 7. DaVinci Resolve Wrapper (1:1 with setup.py)
        emit_progress(
            &sender,
            92,
            3,
            "Configuring DaVinci Resolve...",
            "Writing Fusion utility script wrappers",
        );
        deploy_davinci_wrapper(&target_dir, &sender);

        // 8. Copy installer binary as uninstaller / setup inside target_dir
        if let Ok(current_exe) = std::env::current_exe() {
            let uninstaller_dest = if cfg!(target_os = "windows") {
                target_dir.join("uninstall.exe")
            } else {
                target_dir.join("badwords-installer")
            };
            let _ = fs::copy(&current_exe, &uninstaller_dest);
            os::unblock_file(&uninstaller_dest);
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let _ = fs::set_permissions(&uninstaller_dest, fs::Permissions::from_mode(0o755));
            }
        }

        #[allow(unused_variables)]
        let dynamic_version = read_app_version_from_dir(&target_dir)
            .or_else(detect_local_version)
            .unwrap_or_else(|| APP_VERSION.to_string());

        // 9. System Shortcuts & Registry (Full Standalone Integration)
        emit_progress(
            &sender,
            96,
            3,
            "Creating shortcuts...",
            "Registering application in OS",
        );
        #[cfg(target_os = "windows")]
        {
            os::unblock_file(&target_dir.join("BadWords.exe"));
            let _ = os::windows::register_uninstall_entry(&target_dir, &dynamic_version);
            let _ = os::windows::create_windows_shortcuts(
                &target_dir,
                create_desktop,
                create_menu,
                Some(&dynamic_version),
            );
            os::unblock_file(&target_dir.join("BadWords.exe"));
            os::unblock_dir(&target_dir);
            emit_log(&sender, "OK", "Windows shortcuts & uninstaller registered.");
        }
        #[cfg(target_os = "macos")]
        {
            let _ =
                os::macos::create_macos_app_bundle(&target_dir, &dynamic_version, create_desktop);
            emit_log(&sender, "OK", "macOS application bundle (.app) registered.");
        }
        #[cfg(target_os = "linux")]
        {
            let _ = os::linux::create_linux_desktop_entry(&target_dir, create_desktop, create_menu);
            emit_log(&sender, "OK", "Linux desktop launcher (.desktop) created.");
        }

        mark_v4_complete(&target_dir);
        os::record_installed_location(&target_dir);

        // 10. Sync ASR v2 environment cleanup (Decision 2A) + Pre-download default large-v3 & ONNX aligners (Decision 3A + 1A)
        // skip_pip=true avoids redundant onnxruntime pip pass right after setup_python_environment()
        run_asr_sync_and_predownload(
            &target_dir,
            tier,
            prev_version.as_deref(),
            "all",
            true,
            skip_models,
            &skip_flag,
            &sender,
        );

        emit_progress(
            &sender,
            100,
            3,
            "Installation complete!",
            "BadWords is ready to use",
        );
        emit_log(
            &sender,
            "OK",
            "BadWords installation completed successfully.",
        );
        os::record_installed_location(&target_dir);
        emit_complete(
            &sender,
            "install",
            true,
            "BadWords has been successfully installed and configured!",
        );
    });
}

/// Executes standard installation or update with optional model pre-download skip controls
pub fn run_install_with_options(
    target_dir: PathBuf,
    create_desktop: bool,
    #[allow(unused_variables)] create_menu: bool,
    version: Option<String>,
    skip_models: bool,
    skip_flag: Arc<AtomicBool>,
    sender: EventSender,
) {
    run_install_core(
        target_dir,
        create_desktop,
        create_menu,
        false,
        None,
        version,
        skip_models,
        skip_flag,
        sender,
    );
}

/// Executes standard installation or update
pub fn run_install(
    target_dir: PathBuf,
    create_desktop: bool,
    #[allow(unused_variables)] create_menu: bool,
    version: Option<String>,
    sender: EventSender,
) {
    run_install_with_options(
        target_dir,
        create_desktop,
        create_menu,
        version,
        false,
        Arc::new(AtomicBool::new(false)),
        sender,
    );
}

/// Executes developer installation with optional model pre-download skip controls
pub fn run_dev_install_with_options(
    target_dir: PathBuf,
    create_desktop: bool,
    #[allow(unused_variables)] create_menu: bool,
    branch: Option<String>,
    skip_models: bool,
    skip_flag: Arc<AtomicBool>,
    sender: EventSender,
) {
    let clean_branch = match branch {
        Some(ref b) if b.contains("local") => None,
        other => other,
    };
    run_install_core(
        target_dir,
        create_desktop,
        create_menu,
        true,
        clean_branch,
        None,
        skip_models,
        skip_flag,
        sender,
    );
}

/// Executes developer installation (local repo or branch archive, disabling updater self-upgrade)
pub fn run_dev_install(
    target_dir: PathBuf,
    create_desktop: bool,
    #[allow(unused_variables)] create_menu: bool,
    branch: Option<String>,
    sender: EventSender,
) {
    run_dev_install_with_options(
        target_dir,
        create_desktop,
        create_menu,
        branch,
        false,
        Arc::new(AtomicBool::new(false)),
        sender,
    );
}

/// Executes file verification and repair with optional model pre-download skip controls
pub fn run_repair_with_options(
    mut target_dir: PathBuf,
    version: Option<String>,
    skip_models: bool,
    skip_flag: Arc<AtomicBool>,
    sender: EventSender,
) {
    std::thread::spawn(move || {
        emit_log(&sender, "INFO", "Starting verification and repair...");
        emit_progress(
            &sender,
            10,
            0,
            "Scanning files...",
            "Verifying directory structure",
        );

        if !target_dir.exists() {
            if let Some(detected) = os::detect_existing_install() {
                emit_log(
                    &sender,
                    "INFO",
                    &format!(
                        "Recovered target path from DaVinci wrapper: {}",
                        detected.display()
                    ),
                );
                target_dir = detected;
            } else {
                emit_log(
                    &sender,
                    "ERROR",
                    &format!(
                        "Installation directory does not exist: {}",
                        target_dir.display()
                    ),
                );
                emit_complete(
                    &sender,
                    "repair",
                    false,
                    "Installation directory not found.",
                );
                return;
            }
        }

        // Capture prior version before deploying updated files (Decision 2A)
        let prev_version = read_app_version_from_dir(&target_dir);

        // Windows: enforce VC++ >= 14.40.33810.0 during repair too (#011)
        #[cfg(target_os = "windows")]
        {
            os::windows::ensure_vc_redist(&sender);
        }

        // Re-deploy application core files (deploy helpers wipe obsolete files ONLY after valid package ready)
        emit_progress(
            &sender,
            30,
            1,
            "Repairing core files...",
            "Re-syncing files from repository",
        );
        let deploy_ok = match version.as_deref() {
            Some(ver) if ver != "LOCAL" => {
                emit_progress(
                    &sender,
                    30,
                    1,
                    &format!("Repairing files from release '{}'...", ver),
                    "Downloading release archive",
                );
                deploy_version_files(&target_dir, ver, &sender)
            }
            _ => deploy_application_files(&target_dir, &sender),
        };
        if !deploy_ok {
            emit_log(
                &sender,
                "ERROR",
                "Failed to deploy core files during repair.",
            );
            emit_complete(
                &sender,
                "repair",
                false,
                "Failed to deploy BadWords files during repair.",
            );
            return;
        }

        // Verify FFmpeg
        emit_progress(
            &sender,
            45,
            1,
            "Checking media engine...",
            "Verifying FFmpeg binary",
        );
        let bin_dir = target_dir.join("bin");
        let _ = fs::create_dir_all(&bin_dir);
        ensure_ffmpeg(&bin_dir, &sender);

        // Verify virtual environment and packages
        emit_progress(
            &sender,
            60,
            2,
            "Checking dependencies...",
            "Verifying Python virtual environment",
        );
        let venv_dir = target_dir.join("venv");
        #[cfg(target_os = "windows")]
        let v_py = venv_dir.join("Scripts").join("python.exe");
        #[cfg(not(target_os = "windows"))]
        let v_py = {
            let p3 = venv_dir.join("bin").join("python3");
            if p3.is_file() {
                p3
            } else {
                venv_dir.join("bin").join("python")
            }
        };

        let tier = detect_hardware_tier();
        if tier == HardwareTier::VulkanGpu {
            ensure_whisper_cpp(&target_dir.join("bin"), true, &sender);
        }
        let v_py_ok = v_py.is_file()
            && os::create_hidden_command(&v_py)
                .arg("-c")
                .arg("import sys")
                .output()
                .is_ok_and(|o| o.status.success());
        if !v_py_ok {
            emit_log(
                &sender,
                "WARN",
                "Virtual environment missing or damaged; rebuilding fresh environment...",
            );
            if !setup_python_environment(&target_dir, None, tier, &sender) {
                emit_log(&sender, "ERROR", "Failed to repair virtual environment.");
                emit_complete(
                    &sender,
                    "repair",
                    false,
                    "Failed to repair Python virtual environment.",
                );
                return;
            }
        } else {
            // Sync/remove legacy torch or wrong-tier CUDA packages first
            run_asr_sync_and_predownload(
                &target_dir,
                tier,
                prev_version.as_deref(),
                "sync",
                false,
                true,
                &skip_flag,
                &sender,
            );

            if !ensure_pyside6_with_fallback(&v_py, 65, 75, &sender) {
                emit_log(&sender, "ERROR", "PySide6 GUI repair failed.");
                emit_complete(
                    &sender,
                    "repair",
                    false,
                    "Failed to repair PySide6 GUI framework. Check internet connection.",
                );
                return;
            }

            let mut missing = check_missing_dependencies(&v_py, tier);
            let mut attempt = 0usize;
            while !missing.is_empty() && attempt < 2 {
                attempt += 1;
                emit_log(
                    &sender,
                    "WARN",
                    &format!(
                        "Missing or corrupted packages detected during repair: {}. Retrying installation (attempt {}/2)...",
                        missing.join(", "),
                        attempt
                    ),
                );
                let missing_refs: Vec<&str> = missing.iter().map(|s| s.as_str()).collect();
                let mut repair_args: Vec<&str> = vec!["--upgrade", "--force-reinstall"];
                repair_args.extend(missing_refs);
                let pip_ok = run_pip_install_streaming(
                    &v_py,
                    &repair_args,
                    75,
                    88,
                    "Repairing missing packages...",
                    "Downloading required Python dependencies",
                    &sender,
                );
                if !pip_ok {
                    emit_log(
                        &sender,
                        "WARN",
                        "Repair pip installation exited with non-zero status; re-checking imports...",
                    );
                }
                if is_host_macos_below_14_4()
                    || missing.iter().any(|m| m.starts_with("PySide6"))
                {
                    let _ = ensure_pyside6_with_fallback(&v_py, 75, 88, &sender);
                }
                missing = check_missing_dependencies(&v_py, tier);
            }

            if !missing.is_empty() {
                emit_log(
                    &sender,
                    "ERROR",
                    &format!(
                        "Repair failed: Required packages missing or damaged: {}. Please check your internet connection.",
                        missing.join(", ")
                    ),
                );
                emit_complete(
                    &sender,
                    "repair",
                    false,
                    "Failed to restore required packages due to network or installation error. Please check your internet connection.",
                );
                return;
            }
            link_site_packages_for_resolve(&target_dir, &sender);
            emit_log(
                &sender,
                "OK",
                "All virtual environment dependencies verified.",
            );
        }

        // Re-create DaVinci wrapper & shortcuts
        emit_progress(
            &sender,
            90,
            2,
            "Updating integrations...",
            "Rebuilding DaVinci wrapper and shortcuts",
        );
        deploy_davinci_wrapper(&target_dir, &sender);

        #[allow(unused_variables)]
        let dynamic_version = read_app_version_from_dir(&target_dir)
            .or_else(detect_local_version)
            .unwrap_or_else(|| APP_VERSION.to_string());

        #[cfg(target_os = "windows")]
        {
            let _ = os::windows::register_uninstall_entry(&target_dir, &dynamic_version);
            let _ = os::windows::create_windows_shortcuts(
                &target_dir,
                true,
                true,
                Some(&dynamic_version),
            );
            os::unblock_dir(&target_dir);
        }
        #[cfg(target_os = "macos")]
        let _ = os::macos::create_macos_app_bundle(&target_dir, &dynamic_version, true);
        #[cfg(target_os = "linux")]
        let _ = os::linux::create_linux_desktop_entry(&target_dir, true, true);

        mark_v4_complete(&target_dir);
        os::record_installed_location(&target_dir);

        // Pre-download missing default large-v3 & ONNX aligners if needed
        run_asr_sync_and_predownload(
            &target_dir,
            tier,
            prev_version.as_deref(),
            "predownload",
            true,
            skip_models,
            &skip_flag,
            &sender,
        );

        emit_progress(
            &sender,
            100,
            3,
            "Repair complete!",
            "All files and integrations restored",
        );
        emit_complete(
            &sender,
            "repair",
            true,
            "BadWords has been successfully verified and repaired!",
        );
    });
}

/// Executes file verification and repair
#[allow(dead_code)]
pub fn run_repair(target_dir: PathBuf, version: Option<String>, sender: EventSender) {
    run_repair_with_options(
        target_dir,
        version,
        false,
        Arc::new(AtomicBool::new(false)),
        sender,
    );
}

/// Executes moving the installation to a new directory
pub fn run_move(from_dir: PathBuf, to_dir: PathBuf, sender: EventSender) {
    std::thread::spawn(move || {
        emit_log(
            &sender,
            "INFO",
            &format!(
                "Relocating BadWords from {} to {}",
                from_dir.display(),
                to_dir.display()
            ),
        );

        if is_unsafe_dir_to_delete(&from_dir) || !is_legitimate_badwords_dir(&from_dir) {
            emit_log(
                &sender,
                "ERROR",
                &format!(
                    "Safety block: Refusing to move from non-BadWords or protected system directory: {}",
                    from_dir.display()
                ),
            );
            emit_complete(
                &sender,
                "move",
                false,
                "Safety block: source directory is protected or does not belong to BadWords.",
            );
            return;
        }

        if is_unsafe_dir_to_delete(&to_dir) || !is_legitimate_badwords_dir(&to_dir) {
            emit_log(
                &sender,
                "ERROR",
                &format!(
                    "Safety block: Destination path is a protected system directory or does not contain 'BadWords': {}",
                    to_dir.display()
                ),
            );
            emit_complete(
                &sender,
                "move",
                false,
                "Safety block: destination path is protected or does not contain 'BadWords'.",
            );
            return;
        }

        if !from_dir.exists() {
            emit_log(&sender, "ERROR", "Source installation directory not found!");
            emit_complete(
                &sender,
                "move",
                false,
                "Source installation directory not found.",
            );
            return;
        }

        // Step 1: Copy files progressively with live MB and file count updates (5% -> 70%)
        emit_progress(
            &sender,
            5,
            0,
            "Transferring files...",
            "Scanning source files",
        );
        if let Err(e) =
            copy_dir_with_progress(&from_dir, &to_dir, 5, 70, "Transferring files...", &sender)
        {
            emit_log(&sender, "ERROR", &format!("Failed to copy files: {}", e));
            emit_complete(
                &sender,
                "move",
                false,
                "Failed to copy files to new location.",
            );
            return;
        }

        // Step 2: Reconfigure Python environment preserving all 10 GB of existing packages (70% -> 80%)
        emit_progress(
            &sender,
            70,
            1,
            "Reconfiguring Python environment...",
            "Updating virtual environment paths",
        );
        reconfigure_relocated_python_environment(&to_dir, &sender);

        // Step 3: Update DaVinci Resolve wrappers (80% -> 85%)
        emit_progress(
            &sender,
            80,
            2,
            "Updating wrappers...",
            "Updating DaVinci Resolve script paths",
        );
        deploy_davinci_wrapper(&to_dir, &sender);

        // Step 4: Clean old directory progressively (85% -> 98%)
        emit_progress(
            &sender,
            85,
            2,
            "Cleaning old directory...",
            "Removing old installation files",
        );
        delete_dir_with_progress(&from_dir, 85, 98, "Cleaning old directory...", &sender);

        #[allow(unused_variables)]
        let dynamic_version = read_app_version_from_dir(&to_dir)
            .or_else(detect_local_version)
            .unwrap_or_else(|| APP_VERSION.to_string());

        #[cfg(target_os = "windows")]
        {
            let _ = os::windows::register_uninstall_entry(&to_dir, &dynamic_version);
            let _ =
                os::windows::create_windows_shortcuts(&to_dir, true, true, Some(&dynamic_version));
            os::unblock_dir(&to_dir);
        }
        #[cfg(target_os = "macos")]
        let _ = os::macos::create_macos_app_bundle(&to_dir, &dynamic_version, true);
        #[cfg(target_os = "linux")]
        let _ = os::linux::create_linux_desktop_entry(&to_dir, true, true);

        mark_v4_complete(&to_dir);
        os::record_installed_location(&to_dir);

        emit_progress(
            &sender,
            100,
            3,
            "Move complete!",
            "Relocation finished successfully",
        );
        emit_complete(
            &sender,
            "move",
            true,
            "BadWords has been successfully relocated!",
        );
    });
}

/// Executes complete reset and clean reinstall
pub fn run_reset(
    target_dir: PathBuf,
    old_dir: Option<PathBuf>,
    create_desktop: bool,
    create_menu: bool,
    version: Option<String>,
    sender: EventSender,
) {
    std::thread::spawn(move || {
        emit_log(
            &sender,
            "INFO",
            &format!("Resetting BadWords in: {}", target_dir.display()),
        );

        if is_unsafe_dir_to_delete(&target_dir) || !is_legitimate_badwords_dir(&target_dir) {
            emit_log(
                &sender,
                "ERROR",
                &format!(
                    "Safety block: Refusing to reset in non-BadWords or protected system directory: {}",
                    target_dir.display()
                ),
            );
            emit_complete(
                &sender,
                "reset",
                false,
                "Safety block: target directory is protected or does not belong to BadWords.",
            );
            return;
        }

        // If a previous installation was detected at a different location, clean it up as part of the reset
        if let Some(ref old) = old_dir {
            if old.exists() && old != &target_dir && !is_unsafe_dir_to_delete(old) {
                let looks_like_badwords = old.join("main.py").is_file()
                    || old.join("src").join("main.py").is_file()
                    || old.join(".version").is_file()
                    || old.join("BadWords.exe").is_file()
                    || old.join("BadWords").is_file();

                if looks_like_badwords {
                    emit_log(
                        &sender,
                        "INFO",
                        &format!("Cleaning previous installation at: {}", old.display()),
                    );
                    emit_progress(
                        &sender,
                        5,
                        0,
                        "Removing previous installation...",
                        "Deleting old installation files",
                    );
                    delete_dir_with_progress(
                        old,
                        5,
                        20,
                        "Removing previous installation...",
                        &sender,
                    );
                    emit_log(
                        &sender,
                        "OK",
                        &format!("Previous installation at {} removed.", old.display()),
                    );
                }
            }
        }

        if target_dir.exists() {
            emit_progress(
                &sender,
                20,
                0,
                "Removing old files...",
                "Deleting existing installation files in target directory",
            );
            delete_dir_with_progress(&target_dir, 20, 35, "Removing old files...", &sender);
            emit_log(&sender, "OK", "Target installation directory prepared.");
        }

        emit_progress(
            &sender,
            35,
            1,
            "Reinstalling fresh copy...",
            "Beginning clean installation",
        );
        if version.as_deref() == Some("LOCAL") {
            run_dev_install(target_dir, create_desktop, create_menu, None, sender);
        } else {
            run_install(target_dir, create_desktop, create_menu, version, sender);
        }
    });
}

/// Executes complete uninstallation with live file-by-file progress
pub fn run_uninstall(target_dir: PathBuf, uninstall_system_python: bool, sender: EventSender) {
    std::thread::spawn(move || {
        if is_unsafe_dir_to_delete(&target_dir) || !is_legitimate_badwords_dir(&target_dir) {
            emit_log(
                &sender,
                "ERROR",
                &format!(
                    "Safety block: Refusing to uninstall from non-BadWords or protected system directory: {}",
                    target_dir.display()
                ),
            );
            emit_complete(
                &sender,
                "uninstall",
                false,
                "Safety block: target directory is protected or does not belong to BadWords.",
            );
            return;
        }

        emit_log(
            &sender,
            "INFO",
            &format!("Uninstalling BadWords from: {}", target_dir.display()),
        );

        let auto_py_marker = target_dir.join(".python_auto_installed");
        let had_auto_python = auto_py_marker.exists();

        if target_dir.exists() {
            emit_progress(
                &sender,
                5,
                0,
                "Removing files...",
                "Deleting installation folder",
            );
            delete_dir_with_progress(&target_dir, 5, 70, "Removing files...", &sender);
            emit_log(&sender, "OK", "Installation files deleted.");
        }

        emit_progress(
            &sender,
            75,
            1,
            "Removing integrations...",
            "Deleting DaVinci Resolve wrappers",
        );
        remove_davinci_wrappers(&sender);

        emit_progress(
            &sender,
            90,
            2,
            "Cleaning system entries...",
            "Removing desktop launchers and shortcuts",
        );
        #[cfg(target_os = "windows")]
        {
            let _ = os::windows::remove_windows_shortcuts();
            let _ = os::windows::unregister_uninstall_entry();
        }
        #[cfg(target_os = "macos")]
        let _ = os::macos::remove_macos_app_bundle();
        #[cfg(target_os = "linux")]
        let _ = os::linux::remove_linux_desktop_entry();

        if had_auto_python && uninstall_system_python {
            emit_progress(
                &sender,
                95,
                2,
                "Cleaning system entries...",
                "Uninstalling auto-installed System Python",
            );
            os::uninstall_system_python(&sender);
        } else if had_auto_python {
            emit_log(
                &sender,
                "INFO",
                "Note: Official Python installed during setup was kept intact as requested.",
            );
        }

        os::remove_installed_location();

        emit_progress(
            &sender,
            100,
            3,
            "Uninstallation complete!",
            "BadWords removed",
        );
        emit_complete(
            &sender,
            "uninstall",
            true,
            "BadWords has been completely uninstalled from your system.",
        );
    });
}

const WRAPPER_TEMPLATE: &str = include_str!("../../setupfiles/resolve_wrapper_template.py");

/// Generates the Python wrapper script for DaVinci Resolve from unified template
fn generate_davinci_wrapper(install_dir: &Path) -> String {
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

const BRIDGE_LUA_CODE: &str = include_str!("../../setupfiles/BadWords Bridge.lua");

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
    let mut info = ResolveInfo {
        installed: false,
        edition: ResolveEdition::Unknown,
        is_21_1_or_newer: false,
    };

    let exe =
        std::path::Path::new(r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe");
    if exe.is_file() {
        info.installed = true;

        let cmd = format!(
            "(Get-Item -LiteralPath '{}').VersionInfo | Select-Object -Property ProductName,ProductVersion | ConvertTo-Json",
            exe.display()
        );
        let mut process = os::create_hidden_command("powershell");
        process.args(["-NoProfile", "-NonInteractive", "-Command", &cmd]);
        if let Ok(out) = process.output() {
            let text = String::from_utf8_lossy(&out.stdout);
            let lower = text.to_lowercase();
            if lower.contains("studio") {
                info.edition = ResolveEdition::Studio;
            } else if lower.contains("davinci resolve") {
                info.edition = ResolveEdition::Free;
            }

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
    fn test_read_app_version_from_dir() {
        let repo_opt = find_local_repo();
        if let Some(repo) = repo_opt {
            let ver = read_app_version_from_dir(&repo);
            assert!(ver.is_some());
            let v_str = ver.unwrap();
            assert!(!v_str.is_empty());
            assert!(v_str.chars().any(|c| c.is_ascii_digit()));
        }
    }

    #[test]
    fn test_hardware_tier_requirements() {
        // Platform-specific calculations (S6A: full 3.1 GB large-v3 + dual ONNX aligners + venv)
        assert_eq!(
            HardwareTier::required_gb_for("windows", HardwareTier::NvidiaCuda),
            6.0
        );
        assert_eq!(
            HardwareTier::required_gb_for("windows", HardwareTier::VulkanGpu),
            5.0
        );
        assert_eq!(
            HardwareTier::required_gb_for("windows", HardwareTier::StandardCpu),
            4.8
        );

        assert_eq!(
            HardwareTier::required_gb_for("macos", HardwareTier::AppleSilicon),
            4.6
        );
        assert_eq!(
            HardwareTier::required_gb_for("macos", HardwareTier::StandardCpu),
            4.8
        );

        assert_eq!(
            HardwareTier::required_gb_for("linux", HardwareTier::NvidiaCuda),
            5.3
        );
        assert_eq!(
            HardwareTier::required_gb_for("linux", HardwareTier::VulkanGpu),
            4.6
        );
        assert_eq!(
            HardwareTier::required_gb_for("linux", HardwareTier::StandardCpu),
            4.4
        );

        // Tags
        assert_eq!(HardwareTier::NvidiaCuda.tag(), "NVIDIA CUDA");
        assert_eq!(HardwareTier::VulkanGpu.tag(), "AMD / Intel Vulkan GPU");
        assert_eq!(HardwareTier::AppleSilicon.tag(), "Apple Silicon");
        assert!(!HardwareTier::StandardCpu.tag().is_empty());

        let detected = detect_hardware_tier();
        assert!(detected.required_gb() >= 1.0);
        assert!(!detected.tag().is_empty());
    }

    #[test]
    fn test_s2b_vulkan_gpu_classification_and_vram_gate() {
        let gb = 1024_u64 * 1024 * 1024;

        // Integrated GPUs, APU traps (RX Vega 10/11, 780M, Core Ultra Arc iGPU), old pre-RX, software -> StandardCpu (false)
        for bad_name in [
            "AMD Radeon Vega 8",
            "AMD Radeon(TM) Vega 8 Graphics",
            "AMD Radeon RX Vega 10",
            "AMD Radeon RX Vega 11",
            "AMD Radeon(TM) Graphics",
            "AMD Radeon 780M Graphics",
            "AMD Radeon 680M",
            "AMD Radeon 890M",
            "AMD Radeon HD 6850",
            "AMD Radeon R7 260X",
            "AMD Radeon(TM) R5 Graphics",
            "Intel(R) HD Graphics 530",
            "Intel(R) UHD Graphics 630",
            "Intel(R) Iris(R) Xe Graphics",
            "Intel(R) Arc(TM) Graphics",
            "llvmpipe (LLVM 15.0.7, 256 bits)",
            "Microsoft Basic Render Driver",
        ] {
            assert!(
                is_legacy_or_igpu_name(bad_name),
                "Expected legacy/iGPU blacklist for: {}",
                bad_name
            );
            assert!(
                !is_eligible_vulkan_gpu(None, bad_name, Some(8 * gb)),
                "Expected StandardCpu for: {}",
                bad_name
            );
            assert!(
                !is_eligible_vulkan_gpu(Some(1), bad_name, Some(8 * gb)),
                "Expected StandardCpu (device_type=1) for: {}",
                bad_name
            );
        }

        // 4 GB discrete cards and unknown VRAM -> StandardCpu (false)
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6500 XT", Some(4 * gb)));
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6400", Some(4 * gb)));
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 570", Some(4 * gb)));
        assert!(!is_eligible_vulkan_gpu(Some(2), "Intel(R) Arc(TM) A310 Graphics", Some(4 * gb)));
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6700 XT", None));
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6700 XT", Some(0)));

        // Modern discrete GPUs with >= 6 GB VRAM -> VulkanGpu (true)
        assert!(is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6600", Some(8 * gb)));
        assert!(is_eligible_vulkan_gpu(None, "AMD Radeon RX 6600", Some(8 * gb)));
        assert!(is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6700 XT", Some(12 * gb)));
        assert!(is_eligible_vulkan_gpu(None, "AMD Radeon RX 6700 XT", Some(12 * gb)));
        assert!(is_eligible_vulkan_gpu(Some(2), "Intel(R) Arc(TM) A770 Graphics", Some(16 * gb)));
        assert!(is_eligible_vulkan_gpu(None, "Intel(R) Arc(TM) A770 Graphics", Some(16 * gb)));
        assert!(is_eligible_vulkan_gpu(Some(2), "Intel(R) Arc(TM) B580 Graphics", Some(12 * gb)));
        assert!(is_eligible_vulkan_gpu(None, "AMD Radeon PRO W6800", Some(32 * gb)));

        // Linux vulkaninfo --summary + memoryHeaps parser
        let sample_summary = "\
GPU0:
    deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU
    deviceName = Intel(R) UHD Graphics 630 (CFL GT2)
GPU1:
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = AMD Radeon RX 6700 XT (RADV NAVI22)
";
        let parsed = parse_vulkaninfo_summary(sample_summary);
        assert_eq!(parsed.len(), 2);
        assert_eq!(parsed[0], (1, "Intel(R) UHD Graphics 630 (CFL GT2)".to_string()));
        assert_eq!(parsed[1], (2, "AMD Radeon RX 6700 XT (RADV NAVI22)".to_string()));

        let sample_full = "\
GPU0:
    memoryHeaps[0]:
        size = 8589934592 (0x200000000) (8.00 GiB)
        flags: count = 1
            MEMORY_HEAP_DEVICE_LOCAL_BIT
GPU1:
    memoryHeaps[0]:
        size = 12884901888 (0x300000000) (12.00 GiB)
        flags: count = 1
            MEMORY_HEAP_DEVICE_LOCAL_BIT
";
        let vrams = parse_vulkaninfo_vram_bytes(sample_full);
        assert_eq!(vrams, vec![8 * gb, 12 * gb]);
        assert!(!is_eligible_vulkan_gpu(Some(parsed[0].0), &parsed[0].1, Some(vrams[0])));
        assert!(is_eligible_vulkan_gpu(Some(parsed[1].0), &parsed[1].1, Some(vrams[1])));
    }

    #[test]
    fn test_record_and_detect_installed_location() {
        let test_dir = std::env::temp_dir().join("badwords_test_install_loc");
        let _ = fs::create_dir_all(&test_dir);
        let _ = fs::write(test_dir.join("main.py"), "#!/usr/bin/env python3\n");
        let _ = fs::write(test_dir.join(".version"), "4.0.1\n");

        let test_marker = std::env::temp_dir().join("badwords_test_marker_isolated");
        std::env::set_var("BADWORDS_TEST_MARKER_PATH", &test_marker);

        os::record_installed_location(&test_dir);

        let detected = os::detect_existing_install();
        assert!(detected.is_some());
        assert_eq!(detected.unwrap(), test_dir);

        let ver = read_app_version_from_dir(&test_dir);
        assert_eq!(ver.as_deref(), Some("4.0.1"));

        os::remove_installed_location();
        std::env::remove_var("BADWORDS_TEST_MARKER_PATH");
        let _ = fs::remove_file(&test_marker);
        let _ = fs::remove_dir_all(&test_dir);
    }

    #[test]
    fn test_legacy_version_detection() {
        let legacy_dir = std::env::temp_dir().join("badwords_test_legacy_324");
        let _ = fs::create_dir_all(&legacy_dir);
        let _ = fs::write(legacy_dir.join("main.py"), "VERSION = '3.2.4'\n");

        let ver = read_app_version_from_dir(&legacy_dir);
        assert_eq!(ver.as_deref(), Some("3.2.4"));

        let _ = fs::remove_dir_all(&legacy_dir);
    }

    #[test]
    fn test_version_pep396_detection() {
        let temp_dir = std::env::temp_dir().join("badwords_test_pep396");
        let _ = fs::create_dir_all(&temp_dir);
        let _ = fs::write(temp_dir.join("main.py"), "__version__ = '3.2.4'\n");
        let ver = read_app_version_from_dir(&temp_dir);
        assert_eq!(ver.as_deref(), Some("3.2.4"));
        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_fetch_git_versions_order_and_fallback() {
        let versions = fetch_git_versions();
        assert!(!versions.is_empty());
        let first = &versions[0];
        let clean_first = first.trim_start_matches(|c| c == 'v' || c == 'V');
        let maj = clean_first.split('.').next().unwrap().parse::<u32>().unwrap();
        assert!(maj >= 4);
    }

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

    #[test]
    fn test_resolve_deployed_version_extraction() {
        let temp_dir = std::env::temp_dir().join("badwords_test_resolve_ver");
        let _ = fs::remove_dir_all(&temp_dir);
        let _ = fs::create_dir_all(temp_dir.join("config"));
        let _ = fs::write(
            temp_dir.join("config").join("app_constants.py"),
            "_DEFAULT_VERSION = \"4.1.0\"\n",
        );

        assert_eq!(resolve_deployed_version(Some("4.1.0"), &temp_dir), "4.1.0");
        assert_eq!(resolve_deployed_version(Some("v4.1.0"), &temp_dir), "4.1.0");
        assert_eq!(resolve_deployed_version(None, &temp_dir), "4.1.0");

        let _ = fs::remove_dir_all(&temp_dir);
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

    #[test]
    fn test_badwords_exe_candidate_urls_order() {
        let urls = os::windows::build_badwords_exe_candidate_urls(Some("4.1.0"));
        assert_eq!(
            urls,
            vec![
                "https://github.com/veritus-git/BadWords/releases/download/4.1.0/BadWords.exe",
                "https://github.com/veritus-git/BadWords/releases/download/v4.1.0/BadWords.exe",
                "https://github.com/veritus-git/BadWords/releases/latest/download/BadWords.exe",
            ]
        );

        let urls_v = os::windows::build_badwords_exe_candidate_urls(Some("v4.1.0"));
        assert_eq!(urls_v, urls);

        let urls_none = os::windows::build_badwords_exe_candidate_urls(None);
        assert_eq!(
            urls_none,
            vec!["https://github.com/veritus-git/BadWords/releases/latest/download/BadWords.exe"]
        );
    }

    #[cfg(unix)]
    #[test]
    fn test_linux_local_bin_entry_no_dangling_symlink() {
        let root = std::env::temp_dir().join("badwords_test_linux_bin_entry");
        let _ = fs::remove_dir_all(&root);
        let local_bin = root.join("local_bin");
        let install_dir = root.join("install");
        fs::create_dir_all(&local_bin).unwrap();
        fs::create_dir_all(install_dir.join("venv").join("bin")).unwrap();
        fs::write(install_dir.join("venv").join("bin").join("python3"), "#!/bin/sh\n").unwrap();
        fs::write(install_dir.join("main.py"), "print('ok')\n").unwrap();

        // Pre-seed a broken dangling symlink
        let bin_entry = local_bin.join("badwords");
        std::os::unix::fs::symlink(install_dir.join("MissingBinary"), &bin_entry).unwrap();

        os::linux::ensure_linux_local_bin_entry(&local_bin, &install_dir, false);
        assert!(!fs::symlink_metadata(&bin_entry).unwrap().file_type().is_symlink());
        let content = fs::read_to_string(&bin_entry).unwrap();
        assert!(content.starts_with("#!/bin/sh\nexec "));
        assert!(content.contains("python3"));
        assert!(content.contains("main.py"));

        // When launcher_ready = true, symlink points to install_dir/BadWords
        fs::write(install_dir.join("BadWords"), "elf").unwrap();
        os::linux::ensure_linux_local_bin_entry(&local_bin, &install_dir, true);
        assert!(fs::symlink_metadata(&bin_entry).unwrap().file_type().is_symlink());
        assert_eq!(fs::read_link(&bin_entry).unwrap(), install_dir.join("BadWords"));

        let _ = fs::remove_dir_all(&root);
    }

    #[cfg(unix)]
    #[test]
    fn test_check_missing_dependencies_real_probe() {
        use std::os::unix::fs::PermissionsExt;
        let root = std::env::temp_dir().join("badwords_test_dep_probe");
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();

        // S2B 4-tier verification:
        // - StandardCpu & VulkanGpu require lightweight faster-whisper + av<19, ZERO nvidia-*!
        // - NvidiaCuda requires faster-whisper + av<19 + nvidia-cublas-cu12 + nvidia-cudnn-cu12
        // - AppleSilicon skips faster-whisper & nvidia-*
        let fake_py = root.join("fake_py.sh");
        fs::write(
            &fake_py,
            "#!/bin/sh\ncase \"$*\" in\n  *PySide6.QtCore*) exit 0 ;;\n  *onnxruntime*) exit 0 ;;\n  *anyascii*) exit 1 ;;\n  *num2words*) exit 0 ;;\n  *pypdf*) exit 1 ;;\n  *certifi*) exit 1 ;;\n  *huggingface_hub*) exit 0 ;;\n  *faster_whisper*) exit 1 ;;\n  *av.__version__*) exit 1 ;;\n  *) exit 1 ;;\nesac\n",
        )
        .unwrap();
        fs::set_permissions(&fake_py, fs::Permissions::from_mode(0o755)).unwrap();

        let missing_apple = check_missing_dependencies(&fake_py, HardwareTier::AppleSilicon);
        assert_eq!(
            missing_apple,
            vec!["anyascii".to_string(), "pypdf".to_string(), "certifi".to_string()]
        );

        for non_nv_tier in [HardwareTier::StandardCpu, HardwareTier::VulkanGpu] {
            let missing_tier = check_missing_dependencies(&fake_py, non_nv_tier);
            assert!(missing_tier.contains(&"faster-whisper".to_string()));
            assert!(missing_tier.contains(&"av<19".to_string()));
            assert!(!missing_tier.contains(&"nvidia-cublas-cu12".to_string()));
            assert!(!missing_tier.contains(&"nvidia-cudnn-cu12".to_string()));
        }

        let missing_nv = check_missing_dependencies(&fake_py, HardwareTier::NvidiaCuda);
        assert!(missing_nv.contains(&"faster-whisper".to_string()));
        assert!(missing_nv.contains(&"nvidia-cublas-cu12".to_string()));
        assert!(missing_nv.contains(&"nvidia-cudnn-cu12".to_string()));
        assert!(missing_nv.contains(&"av<19".to_string()));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn test_commit_extracted_preserves_target_on_missing_or_invalid_archive() {
        let root = std::env::temp_dir().join("badwords_test_transactional_wipe");
        let _ = fs::remove_dir_all(&root);
        let target_dir = root.join("target");
        let extract_dir = root.join("extract");
        fs::create_dir_all(target_dir.join("gui")).unwrap();
        fs::create_dir_all(&extract_dir).unwrap();
        fs::write(target_dir.join("main.py"), "# existing 4.1.0").unwrap();
        fs::write(target_dir.join("osdoc.py"), "# existing osdoc").unwrap();
        fs::write(target_dir.join("settings.json"), "{}").unwrap();
        fs::write(target_dir.join("gui").join("main_window.py"), "# ok").unwrap();

        // Empty or invalid extract folder must NOT wipe existing target installation
        let (tx, _rx) = std::sync::mpsc::channel();
        assert!(!commit_extracted_package_to_target(
            &extract_dir,
            &target_dir,
            Some("4.1.1"),
            None,
            "ok",
            &tx,
        ));
        assert!(target_dir.join("main.py").is_file());
        assert!(target_dir.join("gui").join("main_window.py").is_file());
        assert!(target_dir.join("settings.json").is_file());

        // Valid extracted package cleanly replaces old code while keeping settings.json
        let pkg = extract_dir.join("BadWords-4.1.1");
        fs::create_dir_all(pkg.join("src")).unwrap();
        fs::write(pkg.join("src").join("main.py"), "# new 4.1.1").unwrap();
        assert!(commit_extracted_package_to_target(
            &extract_dir,
            &target_dir,
            Some("4.1.1"),
            None,
            "ok",
            &tx,
        ));
        assert_eq!(
            fs::read_to_string(target_dir.join("main.py")).unwrap(),
            "# new 4.1.1"
        );
        assert!(target_dir.join("settings.json").is_file());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn test_nvidia_driver_major_parser_min_525() {
        assert_eq!(parse_nvidia_driver_major("551.86\n"), Some(551));
        assert_eq!(
            parse_nvidia_driver_major("NVRM version: NVIDIA UNIX x86_64 Kernel Module  535.183.01  Sun May 12"),
            Some(535)
        );
        assert_eq!(parse_nvidia_driver_major("470.239.06"), Some(470));
        assert!(parse_nvidia_driver_major("524.99").unwrap() < MIN_NVIDIA_DRIVER_MAJOR);
        assert!(parse_nvidia_driver_major("525.60").unwrap() >= MIN_NVIDIA_DRIVER_MAJOR);
        assert_eq!(parse_nvidia_driver_major("no driver"), None);
    }

    #[test]
    fn test_macos_below_14_4_pyside6_pin() {
        // Darwin 23.3.0 = macOS 14.3, Darwin 22.6.0 = macOS 13.x, Darwin 21.6.0 = macOS 12.x -> pinned < 6.10
        assert!(is_macos_below_14_4_from_parts("macos", "23.3.0"));
        assert!(is_macos_below_14_4_from_parts("macos", "22.6.0"));
        assert!(is_macos_below_14_4_from_parts("macos", "21.6.0"));
        assert_eq!(pyside6_requirement_for_parts("macos", "23.3.0"), "PySide6<6.10");

        // Darwin 23.4.0 = macOS 14.4, Darwin 24.1.0 = macOS 15.x -> unpinned PySide6
        assert!(!is_macos_below_14_4_from_parts("macos", "23.4.0"));
        assert!(!is_macos_below_14_4_from_parts("macos", "24.1.0"));
        assert_eq!(pyside6_requirement_for_parts("macos", "23.4.0"), "PySide6");
        assert!(!is_macos_below_14_4_from_parts("linux", "22.0.0"));
    }

    #[test]
    fn test_windows_vcpp_version_check() {
        assert!(!os::windows::is_vc_runtime_version_ok(None));
        assert!(!os::windows::is_vc_runtime_version_ok(Some((14, 29, 30133, 0))));
        assert!(!os::windows::is_vc_runtime_version_ok(Some((14, 38, 33135, 0))));
        assert!(!os::windows::is_vc_runtime_version_ok(Some((14, 40, 33807, 0))));
        assert!(os::windows::is_vc_runtime_version_ok(Some((14, 40, 33810, 0))));
        assert!(os::windows::is_vc_runtime_version_ok(Some((14, 42, 34433, 0))));
    }

    #[test]
    fn test_remove_part_files_recursively_on_skip() {
        let root = std::env::temp_dir().join("badwords_test_part_cleanup");
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("nested")).unwrap();
        fs::write(root.join("ggml-large-v3.bin.part"), "partial").unwrap();
        fs::write(root.join("nested").join("model.onnx.part"), "partial").unwrap();
        fs::write(root.join("nested").join("silero_vad_v6.onnx"), "good").unwrap();

        remove_part_files_recursively(&root);
        assert!(!root.join("ggml-large-v3.bin.part").exists());
        assert!(!root.join("nested").join("model.onnx.part").exists());
        assert!(root.join("nested").join("silero_vad_v6.onnx").is_file());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn test_s6b_semver_ordering_with_prereleases() {
        let mut versions = vec![
            "v4.1.2",
            "v4.2.0",
            "v4.2.0-beta.2",
            "v4.2.0-beta",
            "v4.2.0-alpha.1",
            "v4.2.0-rc.1",
        ];
        versions.sort_by(|a, b| parse_semver_key(a).cmp(&parse_semver_key(b)));
        assert_eq!(
            versions,
            vec![
                "v4.1.2",
                "v4.2.0-alpha.1",
                "v4.2.0-beta",
                "v4.2.0-beta.2",
                "v4.2.0-rc.1",
                "v4.2.0",
            ]
        );
    }

    #[test]
    fn test_s6b_github_and_gitlab_release_parsing_and_prerelease_detection() {
        let gh_json = serde_json::json!([
            {"tag_name": "v4.2.0-beta.2", "prerelease": true, "draft": false},
            {"tag_name": "v4.2.0-rc.1", "prerelease": false, "draft": false},
            {"tag_name": "v4.2.1-draft", "prerelease": false, "draft": true},
            {"tag_name": "v4.1.2", "prerelease": false, "draft": false},
            {"tag_name": "v3.2.4", "prerelease": false, "draft": false}
        ]);
        let parsed_gh = normalize_and_sort_v4_releases(parse_github_releases_json(gh_json.as_array().unwrap()));
        assert_eq!(parsed_gh.len(), 3);
        // Sorted descending, with stable v4.2.0 missing and v4.2.0-rc.1 < v4.2.0-beta.2 < v4.1.2 descending:
        assert_eq!(parsed_gh[0].tag_name, "v4.2.0-rc.1");
        assert!(parsed_gh[0].is_prerelease, "-rc tag must be treated as prerelease");
        assert_eq!(parsed_gh[1].tag_name, "v4.2.0-beta.2");
        assert!(parsed_gh[1].is_prerelease);
        assert_eq!(parsed_gh[2].tag_name, "v4.1.2");
        assert!(!parsed_gh[2].is_prerelease);

        let gl_json = serde_json::json!([
            {"tag_name": "v4.2.0-beta"},
            {"tag_name": "v4.1.2"},
            {"tag_name": "v4.2.0-alpha"}
        ]);
        let parsed_gl = normalize_and_sort_v4_releases(parse_gitlab_releases_json(gl_json.as_array().unwrap()));
        assert_eq!(parsed_gl.len(), 3);
        assert_eq!(parsed_gl[0].tag_name, "v4.2.0-beta");
        assert!(parsed_gl[0].is_prerelease);
        assert_eq!(parsed_gl[1].tag_name, "v4.2.0-alpha");
        assert!(parsed_gl[1].is_prerelease);
        assert_eq!(parsed_gl[2].tag_name, "v4.1.2");
        assert!(!parsed_gl[2].is_prerelease);
    }

    #[test]
    fn test_s6b_intel_mac_x86_64_vs_apple_silicon() {
        assert_eq!(
            classify_macos_hardware_tier("x86_64", "Intel(R) Core(TM) i9-9880H CPU @ 2.30GHz", false),
            HardwareTier::StandardCpu
        );
        assert_eq!(
            classify_macos_hardware_tier("arm64", "Apple M3 Pro", false),
            HardwareTier::AppleSilicon
        );
        assert_eq!(
            classify_macos_hardware_tier("aarch64", "Apple M1", false),
            HardwareTier::AppleSilicon
        );
        assert_eq!(
            classify_macos_hardware_tier("x86_64", "Apple M2", true),
            HardwareTier::AppleSilicon
        );
    }

    #[test]
    fn test_s6b_linux_shared_lib_error_classification() {
        assert!(is_linux_shared_lib_error_text(
            "ImportError: libEGL.so.1: cannot open shared object file: No such file or directory"
        ));
        assert!(is_linux_shared_lib_error_text(
            "libGL.so.1: cannot open shared object file"
        ));
        assert!(!is_linux_shared_lib_error_text(
            "No module named 'PySide6'"
        ));
    }

    #[test]
    fn test_hf21_pip_lock_error_detection_and_short_tmp() {
        assert!(is_transient_pip_lock_error(
            "ERROR: Could not install packages due to an OSError: [WinError 32] The process cannot access the file because it is being used by another process"
        ));
        assert!(is_transient_pip_lock_error(
            "FileNotFoundError: [Errno 2] No such file or directory: '...\\METADATA'"
        ));
        assert!(is_transient_pip_lock_error(
            "PermissionError: [WinError 5] Access is denied"
        ));
        assert!(!is_transient_pip_lock_error(
            "ERROR: No matching distribution found for nonexistent_pkg"
        ));

        let tmp_p = create_short_pip_tmp_dir();
        assert!(tmp_p.is_dir());
        let _ = std::fs::remove_dir_all(&tmp_p);
    }

    #[test]
    fn test_hf19_escape_applescript_str_quotes_and_newlines() {
        assert_eq!(
            crate::os::escape_applescript_str("Err \"bad\" \\path\nnext"),
            "Err \\\"bad\\\" \\\\path\\nnext"
        );
    }
}
