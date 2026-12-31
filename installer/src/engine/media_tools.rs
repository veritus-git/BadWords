// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Portable FFmpeg and whisper.cpp native runtime provisioning.

use super::deploy::{download_file_with_progress, extract_zip, find_local_repo};
use super::hardware::{detect_hardware_tier, HardwareTier};
use crate::os;
use crate::state::{emit_log, EventSender};
use std::fs;
use std::path::{Path, PathBuf};

/// Returns ordered static FFmpeg download URLs for the given Linux CPU architecture.
pub fn linux_ffmpeg_urls_for_arch(arch: &str) -> Vec<&'static str> {
    match arch {
        "aarch64" | "arm64" => vec![
            "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linuxarm64-gpl.tar.xz",
            "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-arm64-static.tar.xz",
        ],
        _ => vec![
            "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz",
            "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz",
        ],
    }
}

/// Ensures portable FFmpeg (and companion FFprobe when available) are present in bin/
pub(super) fn ensure_ffmpeg(bin_dir: &Path, sender: &EventSender) {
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
                                if verify_ffmpeg_bin(&ffmpeg_bin) {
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
                                let _ = fs::remove_file(&ffmpeg_bin);
                                emit_log(
                                    sender,
                                    "WARN",
                                    "Downloaded FFmpeg binary failed verification on Windows; trying next mirror...",
                                );
                                break;
                            }
                        }
                    }
                }
            }
        }
    }

    #[cfg(target_os = "linux")]
    {
        let urls = linux_ffmpeg_urls_for_arch(std::env::consts::ARCH);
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
                    if verify_ffmpeg_bin(&ffmpeg_bin) {
                        emit_log(
                            sender,
                            "OK",
                            "Portable FFmpeg for Linux installed successfully.",
                        );
                        return;
                    }
                    let _ = fs::remove_file(&ffmpeg_bin);
                    emit_log(
                        sender,
                        "WARN",
                        "Downloaded FFmpeg binary failed verification on Linux; trying next mirror...",
                    );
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
pub(super) fn ensure_whisper_cpp(bin_dir: &Path, use_vulkan: bool, sender: &EventSender) -> bool {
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
