// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Application file deployment, release/branch discovery, and version resolution.

use super::safety::{clean_wipe_target_dir, copy_dir_all};
use super::APP_VERSION;
use crate::os;
use crate::state::{emit_log, emit_progress_sub, EventSender};
use std::fs;
use std::path::{Path, PathBuf};

/// Downloads a file over HTTP(S) to the specified destination with live byte progress
pub(super) fn download_file_with_progress(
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

/// Extracts a ZIP archive to a destination directory using the zip crate
pub(super) fn extract_zip(archive_path: &Path, destination: &Path) -> std::io::Result<()> {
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
pub(super) fn deploy_application_files(target_dir: &Path, sender: &EventSender) -> bool {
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
pub(super) fn deploy_branch_files(target_dir: &Path, branch: &str, sender: &EventSender) -> bool {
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
pub(super) fn deploy_version_files(target_dir: &Path, version: &str, sender: &EventSender) -> bool {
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

#[cfg(test)]
mod tests {
    use super::*;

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
}
