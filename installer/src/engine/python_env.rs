// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Python virtual environment setup, pip retry/streaming, PySide6 fallback, and ASR v2 sync.

use super::hardware::{
    detect_hardware_tier, host_pyside6_requirement, is_host_macos_below_14_4, HardwareTier,
};
use crate::os;
use crate::state::{
    emit_log, emit_predownload_state, emit_progress, emit_progress_sub, EventSender,
};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};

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
pub(super) fn run_pip_install_streaming(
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

/// Finds the system Python executable (Python 3.10 - 3.12 compatible with DaVinci Resolve)
pub(super) fn find_python() -> Option<String> {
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
pub(super) fn ensure_pyside6_with_fallback(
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
pub(super) fn check_missing_dependencies(v_py: &Path, tier: HardwareTier) -> Vec<String> {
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
pub(super) fn setup_python_environment(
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
pub(super) fn link_site_packages_for_resolve(target_dir: &Path, sender: &EventSender) {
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
pub(super) fn reconfigure_relocated_python_environment(to_dir: &Path, sender: &EventSender) -> bool {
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
pub(super) fn run_asr_sync_and_predownload(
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

#[cfg(test)]
mod tests {
    use super::*;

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
}
