// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Core installation, repair, move, and uninstallation engine.
//! Organized into cohesive submodules under `engine/` (Roadmap Point 20).

mod deploy;
mod hardware;
mod media_tools;
mod python_env;
mod resolve;
mod safety;

#[allow(unused_imports)]
pub use deploy::{
    configure_no_self_upgrade, detect_local_version, fetch_git_branches, fetch_git_releases,
    fetch_git_versions, fetch_latest_github_release, fetch_latest_gitlab_release, find_local_repo,
    is_prerelease_tag, normalize_and_sort_v4_releases, parse_github_releases_json,
    parse_gitlab_releases_json, parse_semver_key, read_app_version_from_dir,
    resolve_deployed_version, PreIdent, ReleaseVersion,
};
#[allow(unused_imports)]
pub use hardware::{
    classify_macos_hardware_tier, detect_hardware_tier, detect_nvidia_gpu, detect_vulkan_gpu,
    host_pyside6_requirement, is_eligible_vulkan_gpu, is_host_macos_below_14_4,
    is_legacy_or_igpu_name, is_macos_below_14_4_from_parts, is_modern_discrete_vulkan_name,
    nvidia_driver_major, parse_darwin_release_tuple, parse_nvidia_driver_major,
    parse_vulkaninfo_summary, parse_vulkaninfo_vram_bytes, pyside6_requirement_for_parts,
    HardwareTier, MIN_NVIDIA_DRIVER_MAJOR, MIN_VULKAN_VRAM_BYTES,
};
#[allow(unused_imports)]
pub use media_tools::linux_ffmpeg_urls_for_arch;
#[allow(unused_imports)]
pub use python_env::{create_short_pip_tmp_dir, is_transient_pip_lock_error};
#[allow(unused_imports)]
pub use resolve::{
    deploy_davinci_wrapper, generate_davinci_bridge, remove_davinci_wrappers, ResolveEdition,
    ResolveInfo,
};
#[allow(unused_imports)]
pub use safety::{
    clean_badwords_code_whitelist, has_badwords_install_signature, is_git_repo_dir,
    is_legitimate_badwords_dir, is_same_or_nested_dir, is_unsafe_dir_to_delete,
    WHITELIST_APP_ROOT_FILES, WHITELIST_APP_SUBDIRS,
};

use deploy::{deploy_application_files, deploy_branch_files, deploy_version_files};
use media_tools::{ensure_ffmpeg, ensure_whisper_cpp};
use python_env::{
    check_missing_dependencies, ensure_pyside6_with_fallback, find_python,
    link_site_packages_for_resolve, reconfigure_relocated_python_environment,
    run_asr_sync_and_predownload, run_pip_install_streaming, setup_python_environment,
};
use safety::{copy_dir_with_progress, delete_dir_with_progress, mark_v4_complete};
use crate::os;
use crate::state::{emit_complete, emit_log, emit_progress, EventSender};
use std::fs;
use std::path::PathBuf;
use std::sync::{atomic::AtomicBool, Arc};

pub const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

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

        // INVARIANT (Point 20): Reject git repos and same/nested moves before copying or deleting.
        if is_git_repo_dir(&from_dir) || is_git_repo_dir(&to_dir) {
            emit_log(
                &sender,
                "ERROR",
                "Safety block: Refusing to move a git repository directory.",
            );
            emit_complete(
                &sender,
                "move",
                false,
                "Safety block: git repository directories cannot be moved.",
            );
            return;
        }

        if is_same_or_nested_dir(&from_dir, &to_dir) {
            emit_log(
                &sender,
                "ERROR",
                &format!(
                    "Safety block: Source and destination overlap or are nested: {} <-> {}",
                    from_dir.display(),
                    to_dir.display()
                ),
            );
            emit_complete(
                &sender,
                "move",
                false,
                "Safety block: source and destination directories cannot be identical or nested.",
            );
            return;
        }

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

        if is_git_repo_dir(&target_dir) {
            emit_log(
                &sender,
                "ERROR",
                &format!(
                    "Safety block: Refusing to reset a git repository directory: {}",
                    target_dir.display()
                ),
            );
            emit_complete(
                &sender,
                "reset",
                false,
                "Safety block: target directory is a git repository.",
            );
            return;
        }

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
            if old.exists()
                && !is_same_or_nested_dir(old, &target_dir)
                && !is_git_repo_dir(old)
                && !is_unsafe_dir_to_delete(old)
            {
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
        if is_git_repo_dir(&target_dir) {
            emit_log(
                &sender,
                "ERROR",
                &format!(
                    "Safety block: Refusing to uninstall a git repository directory: {}",
                    target_dir.display()
                ),
            );
            emit_complete(
                &sender,
                "uninstall",
                false,
                "Safety block: target directory is a git repository.",
            );
            return;
        }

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

#[cfg(test)]
mod tests {
    use super::*;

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
    fn test_hf19_escape_applescript_str_quotes_and_newlines() {
        assert_eq!(
            crate::os::escape_applescript_str("Err \"bad\" \\path\nnext"),
            "Err \\\"bad\\\" \\\\path\\nnext"
        );
    }

    #[test]
    fn test_point20_is_same_or_nested_dir() {
        let base = std::env::temp_dir().join("bw_point20_overlap_test");
        let _ = fs::remove_dir_all(&base);
        let a = base.join("BadWords");
        let child = a.join("BadWords");
        let sibling = base.join("BadWords2");
        fs::create_dir_all(&a).unwrap();
        fs::create_dir_all(&sibling).unwrap();

        // Identical
        assert!(is_same_or_nested_dir(&a, &a));
        // Nested non-existent child inside existing parent
        assert!(is_same_or_nested_dir(&a, &child));
        // Reverse (parent inside child)
        assert!(is_same_or_nested_dir(&child, &a));
        // Non-nested sibling with shared prefix must return false
        assert!(!is_same_or_nested_dir(&a, &sibling));
        assert!(!is_same_or_nested_dir(&sibling, &a));

        let _ = fs::remove_dir_all(&base);
    }

    fn wait_for_complete_success(rx: &std::sync::mpsc::Receiver<crate::state::IpcEvent>, action: &str) -> bool {
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
        while std::time::Instant::now() < deadline {
            if let Ok(ev) = rx.recv_timeout(std::time::Duration::from_millis(200)) {
                if ev.event == "complete" && ev.data.get("action").and_then(|v| v.as_str()) == Some(action) {
                    return ev.data.get("success").and_then(|v| v.as_bool()).unwrap_or(false);
                }
            }
        }
        panic!("Timed out waiting for complete event for action: {}", action);
    }

    #[test]
    fn test_point20_git_repo_blocks_move_reset_uninstall() {
        let root = std::env::temp_dir().join("bw_point20_git_block_test");
        let _ = fs::remove_dir_all(&root);
        let repo = root.join("BadWords");
        let dest = root.join("BadWords_Dest");
        fs::create_dir_all(repo.join(".git")).unwrap();
        fs::write(repo.join("main.py"), "# repo").unwrap();

        let (tx1, rx1) = std::sync::mpsc::channel();
        run_uninstall(repo.clone(), false, tx1);
        assert!(!wait_for_complete_success(&rx1, "uninstall"));
        assert!(repo.join("main.py").is_file());

        let (tx2, rx2) = std::sync::mpsc::channel();
        run_reset(repo.clone(), None, false, false, None, tx2);
        assert!(!wait_for_complete_success(&rx2, "reset"));
        assert!(repo.join("main.py").is_file());

        let (tx3, rx3) = std::sync::mpsc::channel();
        run_move(repo.clone(), dest, tx3);
        assert!(!wait_for_complete_success(&rx3, "move"));
        assert!(repo.join("main.py").is_file());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn test_point20_move_blocks_same_or_nested_dir() {
        let root = std::env::temp_dir().join("bw_point20_nested_move_test");
        let _ = fs::remove_dir_all(&root);
        let src = root.join("BadWords");
        let nested = src.join("BadWords");
        fs::create_dir_all(&src).unwrap();
        fs::write(src.join("main.py"), "# keep").unwrap();

        let (tx1, rx1) = std::sync::mpsc::channel();
        run_move(src.clone(), src.clone(), tx1);
        assert!(!wait_for_complete_success(&rx1, "move"));
        assert!(src.join("main.py").is_file());

        let (tx2, rx2) = std::sync::mpsc::channel();
        run_move(src.clone(), nested.clone(), tx2);
        assert!(!wait_for_complete_success(&rx2, "move"));
        assert!(src.join("main.py").is_file());
        assert!(!nested.exists());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn test_point20_linux_ffmpeg_urls_arch() {
        let arm_urls = linux_ffmpeg_urls_for_arch("aarch64");
        assert!(!arm_urls.is_empty());
        assert!(arm_urls.iter().all(|u| u.contains("arm64")));

        let arm_alias = linux_ffmpeg_urls_for_arch("arm64");
        assert_eq!(arm_alias, arm_urls);

        let x64_urls = linux_ffmpeg_urls_for_arch("x86_64");
        assert!(!x64_urls.is_empty());
        assert!(x64_urls.iter().any(|u| u.contains("linux64")));
        assert!(x64_urls.iter().any(|u| u.contains("amd64")));
    }

    #[test]
    fn test_point20_windows_sac_launcher_decision() {
        assert!(os::windows::should_use_native_windows_launcher_from_flags(false, None));
        assert!(os::windows::should_use_native_windows_launcher_from_flags(false, Some("0")));
        assert!(os::windows::should_use_native_windows_launcher_from_flags(false, Some("false")));
        assert!(!os::windows::should_use_native_windows_launcher_from_flags(true, None));
        assert!(!os::windows::should_use_native_windows_launcher_from_flags(false, Some("1")));
        assert!(!os::windows::should_use_native_windows_launcher_from_flags(false, Some("TRUE")));
        assert!(!os::windows::should_use_native_windows_launcher_from_flags(false, Some("Yes")));
    }

    #[test]
    fn test_point20_davinci_wrapper_and_bridge_generation() {
        let target = PathBuf::from(r"C:\Users\Editor\BadWords");
        let wrapper = resolve::generate_davinci_wrapper(&target);
        assert!(wrapper.contains("C:/Users/Editor/BadWords"));
        assert!(!wrapper.contains("__BADWORDS_INSTALL_DIR__"));
        let bridge = generate_davinci_bridge(&target);
        assert!(bridge.contains("C:/Users/Editor/BadWords"));
        assert!(!bridge.contains("__BADWORDS_INSTALL_DIR__"));
        assert!(!bridge.contains("__BADWORDS_SHORT_INSTALL_DIR__"));
    }
}
