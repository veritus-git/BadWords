#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: setupfiles/asr_sync.py
ROLE: Shared ASR v2 Environment Sync & Model Pre-Download Helper
DESCRIPTION:
Unified helper invoked by all 4 BadWords installation/repair paths:
  1. Rust installer (`installer/src/engine.rs`: install & repair)
  2. Python CLI setup (`setupfiles/setup.py`: install & repair)
  3. In-app updater (`setupfiles/updater.py`)
  4. Runtime self-heal (`src/startup/self_heal.py`)

Handles:
  - Consistent macOS < 14.4 PySide6 version pinning (`PySide6<6.10`)
  - Consistent Windows VC++ >= 14.40.33810.0 version checking
  - Decision 2A legacy package & orphaned model cleanup
  - Decision 3A + 1A default large-v3 + dual ONNX aligner + Silero VAD pre-download
    with atomic `.part` -> rename, free space check, progress emission, and soft warnings.
"""

import argparse
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.request


MIN_VCPP_VERSION = (14, 40, 33810, 0)

MLX_LARGE_V3_REPO = "mlx-community/whisper-large-v3-mlx"
FW_LARGE_V3_REPO = "Systran/faster-whisper-large-v3"
WCPP_HF_REPO = "ggerganov/whisper.cpp"
WCPP_LARGE_V3_FILE = "ggml-large-v3.bin"

SILERO_VAD_URLS = (
    "https://raw.githubusercontent.com/SYSTRAN/faster-whisper/master/faster_whisper/assets/silero_vad_v6.onnx",
    "https://huggingface.co/Systran/faster-whisper-small/resolve/main/silero_vad_v6.onnx",
)

ALIGNER_TARGETS = (
    {
        "dir_name": "wav2vec2-base-960h-ONNX",
        "repo_id": "onnx-community/wav2vec2-base-960h-ONNX",
        "approx_bytes": 96_000_000,
        "required_files": (
            "onnx/model_quantized.onnx",
            "vocab.json",
            "tokenizer_config.json",
            "preprocessor_config.json",
            "config.json",
        ),
    },
    {
        "dir_name": "mms-300m-1130-forced-aligner-ONNX",
        "repo_id": "onnx-community/mms-300m-1130-forced-aligner-ONNX",
        "approx_bytes": 320_000_000,
        "required_files": (
            "onnx/model_quantized.onnx",
            "vocab.json",
            "tokenizer_config.json",
            "preprocessor_config.json",
            "config.json",
        ),
    },
)


def _configure_stdio_utf8():
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _sp_hidden_kwargs():
    if os.name == "nt" or sys.platform == "win32":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        return {
            "startupinfo": si,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            "stdin": subprocess.DEVNULL,
        }
    return {}


def _build_ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _disable_hf_win_symlinks():
    if os.name == "nt":
        try:
            import huggingface_hub.file_download as _hf_fd
            _hf_fd.are_symlinks_supported = lambda *a, **kw: False
            if hasattr(_hf_fd, "_are_symlinks_supported_in_dir"):
                _hf_fd._are_symlinks_supported_in_dir.clear()
        except Exception:
            pass


def parse_semver_tuple(ver_str):
    if not ver_str:
        return (0, 0, 0)
    clean = str(ver_str).strip().lstrip("vV")
    m = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?", clean)
    if not m:
        return (0, 0, 0)
    return (
        int(m.group(1)),
        int(m.group(2) or 0),
        int(m.group(3) or 0),
    )


def is_legacy_pre_420(prev_ver):
    """True only when a valid previous version strictly < 4.2.0 was detected."""
    if not prev_ver or not str(prev_ver).strip():
        return False
    parsed = parse_semver_tuple(prev_ver)
    return parsed > (0, 0, 0) and parsed < (4, 2, 0)


def parse_version_tuple(raw):
    if isinstance(raw, tuple):
        parts = [int(x) for x in raw]
    else:
        nums = re.findall(r"\d+", str(raw or ""))
        parts = [int(x) for x in nums[:4]]
    if not parts:
        return None
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def is_macos_below_14_4(sys_plat=None, darwin_release=None, mac_ver=None):
    """
    True on macOS < 14.4 (Darwin kernel < 23.4), where PySide6 >= 6.10 / 6.12 fails
    due to QtWidgets minos 15.0 or QtCore _os_sync_wait_on_address (macOS 14.4+).
    """
    plat = sys.platform if sys_plat is None else str(sys_plat)
    if plat != "darwin":
        return False

    if mac_ver is None and darwin_release is None:
        try:
            mac_ver = platform.mac_ver()[0]
        except Exception:
            mac_ver = ""
        try:
            darwin_release = platform.release()
        except Exception:
            darwin_release = ""

    if mac_ver:
        nums = [int(x) for x in re.findall(r"\d+", str(mac_ver))[:3]]
        if nums:
            maj = nums[0]
            min_ = nums[1] if len(nums) > 1 else 0
            return (maj, min_) < (14, 4)

    if darwin_release:
        nums = [int(x) for x in re.findall(r"\d+", str(darwin_release))[:3]]
        if nums:
            maj = nums[0]
            min_ = nums[1] if len(nums) > 1 else 0
            return (maj, min_) < (23, 4)

    return False


def pyside6_requirement_for_host(sys_plat=None, darwin_release=None, mac_ver=None):
    """
    Returns 'PySide6<6.10' (6.9.3: all Mach-O binaries built with minos 12.0.0 and zero
    _os_sync_wait_on_address) on macOS < 14.4, otherwise 'PySide6'.
    """
    if is_macos_below_14_4(sys_plat=sys_plat, darwin_release=darwin_release, mac_ver=mac_ver):
        return "PySide6<6.10"
    return "PySide6"


def get_windows_file_version_quad(path):
    """Reads PE VS_FIXEDFILEINFO version quad (a, b, c, d) via Win32 version.dll."""
    if os.name != "nt" or not path or not os.path.isfile(path):
        return None
    try:
        import ctypes
        from ctypes import wintypes

        ver_dll = ctypes.windll.version
        dummy = wintypes.DWORD(0)
        size = ver_dll.GetFileVersionInfoSizeW(ctypes.c_wchar_p(path), ctypes.byref(dummy))
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver_dll.GetFileVersionInfoW(ctypes.c_wchar_p(path), 0, size, buf):
            return None

        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        ptr = ctypes.c_void_p()
        length = wintypes.UINT(0)
        if not ver_dll.VerQueryValueW(buf, ctypes.c_wchar_p("\\"), ctypes.byref(ptr), ctypes.byref(length)):
            return None
        if not ptr.value or length.value < ctypes.sizeof(VS_FIXEDFILEINFO):
            return None
        info = ctypes.cast(ptr, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
        return (
            (info.dwFileVersionMS >> 16) & 0xFFFF,
            info.dwFileVersionMS & 0xFFFF,
            (info.dwFileVersionLS >> 16) & 0xFFFF,
            info.dwFileVersionLS & 0xFFFF,
        )
    except Exception:
        return None


def is_vc_runtime_version_ok(ver_quad):
    parsed = parse_version_tuple(ver_quad) if ver_quad is not None else None
    if parsed is None:
        return False
    return parsed >= MIN_VCPP_VERSION


def is_windows_vcpp_ready(system32_dir=None):
    if os.name != "nt" and system32_dir is None:
        return True
    sys32 = system32_dir or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    vcrt = os.path.join(sys32, "vcruntime140.dll")
    msvcp = os.path.join(sys32, "msvcp140.dll")
    if not (os.path.isfile(vcrt) and os.path.isfile(msvcp)):
        return False
    ver = get_windows_file_version_quad(msvcp)
    return is_vc_runtime_version_ok(ver)


def probe_pyside6_widgets_import(venv_py):
    """Runs real `import PySide6.QtCore, PySide6.QtWidgets` in target venv."""
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        r = subprocess.run(
            [venv_py, "-c", "import PySide6.QtCore, PySide6.QtWidgets"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=25,
            **_sp_hidden_kwargs(),
        )
        return r.returncode == 0, (r.stderr or r.stdout or "").strip()
    except Exception as exc:
        return False, str(exc)


def is_macos_pyside_symbol_error(err_text):
    low = str(err_text or "").lower()
    return (
        "symbol not found" in low
        or "_os_sync_wait_on_address" in low
        or "built for macos" in low
        or "which is newer than running os" in low
    )


def _is_git_repo(install_dir):
    abs_dir = os.path.abspath(install_dir)
    return (
        os.path.exists(os.path.join(abs_dir, ".git"))
        or os.path.exists(os.path.join(os.path.dirname(abs_dir), ".git"))
    )


def cleanup_obsolete_asr_artifacts(
    install_dir,
    tier,
    prev_version="",
    allow_git_for_test=False,
    fw_verified=False,
):
    """
    Decision 2A (updated for S2B Option 1):
      - Orphaned faster-whisper caches (`models--Systran--faster-whisper-*`,
        `models--mobiuslabsgmbh--*`):
          * AppleSilicon: ALWAYS clean (uses MLX).
          * VulkanGpu: clean ONLY ONCE when migrating from < 4.2.0
            (never on 4.2.x updates, preserving lazy cpu_fw fallback models!).
          * StandardCpu & NvidiaCuda: NEVER delete faster-whisper models.
      - Legacy q5_0 / q5_1 GGML files (`ggml-*-q5_*.bin`): ALWAYS clean (replaced in S2B).
      - Legacy `bin/whisper_cpp/` and `models/whisper_cpp/` on non-VulkanGpu tiers:
        clean only on AppleSilicon/NvidiaCuda, or on StandardCpu once `fw_verified=True`.
      - Never touches `.bws`, `settings.json`, `user.json`, `saves/`, `temp/`.
    """
    if not install_dir or not os.path.isdir(install_dir):
        return {"cleaned": False, "reason": "missing_dir", "removed": []}
    if not allow_git_for_test and _is_git_repo(install_dir):
        return {"cleaned": False, "reason": "git_repo", "removed": []}

    removed = []
    models_dir = os.path.join(install_dir, "models")
    bin_dir = os.path.join(install_dir, "bin")

    # 1. Legacy q5_0 / q5_1 GGML weights
    wcpp_models_dir = os.path.join(models_dir, "whisper_cpp")
    if os.path.isdir(wcpp_models_dir):
        try:
            for fname in os.listdir(wcpp_models_dir):
                low = fname.lower()
                if low.endswith(".bin") and ("-q5_0" in low or "-q5_1" in low):
                    fp = os.path.join(wcpp_models_dir, fname)
                    if os.path.isfile(fp):
                        os.remove(fp)
                        removed.append(fp)
        except Exception:
            pass

    # 2. Orphaned faster-whisper caches per Decision 2A
    should_clean_fw_models = False
    vulkan_marker = os.path.join(models_dir, ".bw_v42_vulkan_migrated")
    if tier == "AppleSilicon":
        should_clean_fw_models = True
    elif tier == "VulkanGpu":
        if is_legacy_pre_420(prev_version) and not os.path.isfile(vulkan_marker):
            should_clean_fw_models = True

    if should_clean_fw_models and os.path.isdir(models_dir):
        try:
            for entry in os.listdir(models_dir):
                if entry.startswith("models--Systran--faster-whisper-") or entry.startswith("models--mobiuslabsgmbh--"):
                    ep = os.path.join(models_dir, entry)
                    if os.path.isdir(ep) and not os.path.islink(ep):
                        shutil.rmtree(ep, ignore_errors=True)
                        removed.append(ep)
        except Exception:
            pass

    if tier == "VulkanGpu" and os.path.isdir(models_dir):
        try:
            if not os.path.isfile(vulkan_marker):
                with open(vulkan_marker, "w", encoding="utf-8") as mf:
                    mf.write("1\n")
        except Exception:
            pass

    # 3. Stale whisper_cpp runtime/models on tiers that do not use Vulkan
    if tier != "VulkanGpu" and (tier in ("AppleSilicon", "NvidiaCuda") or fw_verified):
        wcpp_bin_dir = os.path.join(bin_dir, "whisper_cpp")
        if os.path.isdir(wcpp_bin_dir) and not os.path.islink(wcpp_bin_dir):
            shutil.rmtree(wcpp_bin_dir, ignore_errors=True)
            removed.append(wcpp_bin_dir)
        if os.path.isdir(wcpp_models_dir) and not os.path.islink(wcpp_models_dir):
            shutil.rmtree(wcpp_models_dir, ignore_errors=True)
            removed.append(wcpp_models_dir)

    return {"cleaned": True, "reason": "ok", "removed": removed}


def pip_sync_asr_environment(venv_py, tier, prev_version="", log_fn=None):
    """
    Synchronizes venv packages according to S2B/S6A 4-tier policy and Decision 2A:
      - Uninstalls legacy torch/torchaudio everywhere.
      - Uninstalls nvidia-* on non-NVIDIA tiers.
      - Uninstalls faster-whisper/ctranslate2/av ONLY on AppleSilicon (keeps on VulkanGpu!).
      - Ensures core ASR v2 packages + tier packages + valid PySide6 (with macOS <14.4 pin).
    """
    log = log_fn or (lambda msg: print(msg, flush=True))
    if not venv_py or not os.path.isfile(venv_py):
        return {"ok": False, "error": "venv python not found"}

    def _run_pip(args):
        return subprocess.run(
            [venv_py, "-m", "pip", "--no-cache-dir"] + list(args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_sp_hidden_kwargs(),
        )

    # 1. Remove legacy PyTorch
    if _run_pip(["show", "torch"]).returncode == 0:
        log("[SYNC] Uninstalling legacy PyTorch...")
        _run_pip(["uninstall", "-y", "torch", "torchaudio"])

    # 2. Decision 2A removals
    to_remove = []
    if tier != "NvidiaCuda":
        to_remove.extend([
            "nvidia-cublas-cu12",
            "nvidia-cudnn-cu12",
            "nvidia-cuda-nvrtc-cu12",
            "nvidia-cuda-runtime-cu12",
        ])
    if tier == "AppleSilicon":
        to_remove.extend(["faster-whisper", "ctranslate2", "av"])

    if to_remove:
        log(f"[SYNC] Cleaning obsolete packages for {tier}: {', '.join(to_remove)}")
        _run_pip(["uninstall", "-y"] + to_remove)

    # 3. Core ASR v2 packages + tier packages
    upgrade_pkgs = [
        "onnxruntime",
        "numpy",
        "anyascii",
        "num2words",
        "pypdf",
        "certifi",
        "huggingface_hub",
    ]
    if tier != "AppleSilicon":
        upgrade_pkgs.extend(["faster-whisper", "av<19"])
    if tier == "NvidiaCuda":
        upgrade_pkgs.extend(["nvidia-cublas-cu12", "nvidia-cudnn-cu12"])

    log(f"[SYNC] Ensuring ASR v2 packages for {tier}...")
    res = _run_pip(["install", "--upgrade"] + upgrade_pkgs)
    pip_ok = (res.returncode == 0)
    if not pip_ok:
        log(f"[WARN] pip install returned {res.returncode}: {(res.stderr or '').strip()[-300:]}")

    # 4. Apple Silicon MLX
    if tier == "AppleSilicon":
        r1 = _run_pip(["install", "--upgrade", "--no-deps", "mlx-whisper"])
        r2 = _run_pip([
            "install", "--upgrade", "mlx", "numba", "scipy", "tiktoken",
            "more-itertools", "tqdm", "huggingface_hub",
        ])
        if r1.returncode != 0 or r2.returncode != 0:
            pip_ok = False
            log("[WARN] Apple Silicon MLX installation failed.")

    # 5. Verify PySide6 with real QtWidgets import & macOS < 14.4 pin/downgrade
    pyside_spec = pyside6_requirement_for_host()
    qt_ok, qt_err = probe_pyside6_widgets_import(venv_py)
    if not qt_ok:
        log(f"[SYNC] PySide6 probe failed ({qt_err[:160]}); installing {pyside_spec}...")
        if sys.platform == "darwin" and is_macos_pyside_symbol_error(qt_err):
            pyside_spec = "PySide6<6.10"
            _run_pip(["uninstall", "-y", "PySide6", "PySide6-Essentials", "PySide6-Addons", "shiboken6"])
        r_qt = _run_pip(["install", "--upgrade", "--force-reinstall", pyside_spec])
        qt_ok, qt_err = probe_pyside6_widgets_import(venv_py)
        if not qt_ok and sys.platform == "darwin" and is_macos_pyside_symbol_error(qt_err):
            log("[SYNC] Retrying fallback PySide6<6.9 for older macOS...")
            _run_pip(["uninstall", "-y", "PySide6", "PySide6-Essentials", "PySide6-Addons", "shiboken6"])
            r_qt = _run_pip(["install", "--upgrade", "--force-reinstall", "PySide6<6.9"])
            qt_ok, qt_err = probe_pyside6_widgets_import(venv_py)
        if r_qt.returncode != 0 or not qt_ok:
            pip_ok = False

    # 6. Verify faster-whisper / nvidia CUDA real imports
    fw_ok = True
    if tier != "AppleSilicon":
        r_fw = subprocess.run(
            [venv_py, "-c", "import faster_whisper, ctranslate2, av; assert int(av.__version__.split('.')[0]) < 19"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, **_sp_hidden_kwargs()
        )
        fw_ok = (r_fw.returncode == 0)
        if not fw_ok:
            pip_ok = False
        if tier == "NvidiaCuda":
            r_nv = subprocess.run(
                [venv_py, "-c", "import nvidia.cublas, nvidia.cudnn"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, **_sp_hidden_kwargs()
            )
            if r_nv.returncode != 0:
                log("[SYNC] Retrying NVIDIA CUDA runtime packages...")
                _run_pip(["install", "--upgrade", "--force-reinstall", "nvidia-cublas-cu12", "nvidia-cudnn-cu12"])
                r_nv2 = subprocess.run(
                    [venv_py, "-c", "import nvidia.cublas, nvidia.cudnn"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, **_sp_hidden_kwargs()
                )
                if r_nv2.returncode != 0:
                    pip_ok = False

    return {"ok": bool(pip_ok and qt_ok), "qt_ok": qt_ok, "fw_ok": fw_ok}


def _check_silero_cached(models_dir):
    cand = os.path.join(models_dir, "aligners", "silero_vad_v6.onnx")
    if os.path.isfile(cand) and os.path.getsize(cand) > 100_000:
        return True
    # Check only the target install_dir's own venv, never the host/installer Python environment.
    install_dir = os.path.dirname(os.path.abspath(models_dir))
    target_candidates = [
        os.path.join(install_dir, "venv", "Lib", "site-packages", "faster_whisper", "assets", "silero_vad_v6.onnx"),
    ]
    import glob
    target_candidates.extend(
        glob.glob(os.path.join(install_dir, "venv", "lib", "python*", "site-packages", "faster_whisper", "assets", "silero_vad_v6.onnx"))
    )
    for fw_asset in target_candidates:
        if os.path.isfile(fw_asset) and os.path.getsize(fw_asset) > 100_000:
            return True
    return False


def _check_aligner_cached(models_dir, dir_name, required_files):
    base = os.path.join(models_dir, "aligners", dir_name)
    if not os.path.isdir(base):
        return False
    for rel in required_files:
        fp = os.path.join(base, rel.replace("/", os.sep))
        if not os.path.isfile(fp):
            return False
        if rel.endswith(".onnx") and os.path.getsize(fp) < 1_000_000:
            return False
    return True


def _check_large_v3_cached(models_dir, tier):
    if tier == "VulkanGpu":
        fp = os.path.join(models_dir, "whisper_cpp", WCPP_LARGE_V3_FILE)
        return os.path.isfile(fp) and os.path.getsize(fp) > 1_000_000_000
    folder = (
        "models--" + MLX_LARGE_V3_REPO.replace("/", "--")
        if tier == "AppleSilicon"
        else "models--" + FW_LARGE_V3_REPO.replace("/", "--")
    )
    snaps = os.path.join(models_dir, folder, "snapshots")
    if not os.path.isdir(snaps):
        return False
    for rev in os.listdir(snaps):
        rd = os.path.join(snaps, rev)
        if not os.path.isdir(rd):
            continue
        files = set(os.listdir(rd))
        if tier == "AppleSilicon":
            if "config.json" in files and any(f.endswith((".safetensors", ".npz")) for f in files):
                return True
        else:
            mb = os.path.join(rd, "model.bin")
            cj = os.path.join(rd, "config.json")
            if os.path.isfile(mb) and os.path.getsize(mb) > 0 and os.path.isfile(cj):
                return True
    return False


def estimate_missing_model_bytes(models_dir, tier):
    """Returns approximate missing bytes for default large-v3 + dual ONNX aligners + Silero VAD."""
    needed = 0
    if not _check_silero_cached(models_dir):
        needed += 1_500_000
    for spec in ALIGNER_TARGETS:
        if not _check_aligner_cached(models_dir, spec["dir_name"], spec["required_files"]):
            needed += spec["approx_bytes"]
    if not _check_large_v3_cached(models_dir, tier):
        needed += 3_150_000_000
    return needed


def _download_file_atomic(url, dest_path, ctx, progress_cb=None, cancel_check=None, min_size=1, timeout=60):
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    part_path = dest_path + ".part"
    replaced = False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BadWords/4.2"})
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            total = 0
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except Exception:
                total = 0
            dl = 0
            last_pct = -5
            with open(part_path, "wb") as out_f:
                while True:
                    if cancel_check and cancel_check():
                        raise InterruptedError("Skipped by user")
                    blk = resp.read(512 * 1024)
                    if not blk:
                        break
                    out_f.write(blk)
                    dl += len(blk)
                    if total > 0 and progress_cb:
                        pct = min(99, int((dl * 100) / total))
                        if pct >= last_pct + 2:
                            last_pct = pct
                            progress_cb(pct, dl, total)
        if os.path.isfile(part_path) and os.path.getsize(part_path) >= min_size:
            os.replace(part_path, dest_path)
            replaced = True
            if progress_cb:
                progress_cb(100, os.path.getsize(dest_path), os.path.getsize(dest_path))
            return True
        return False
    finally:
        if not replaced:
            try:
                if os.path.exists(part_path):
                    os.remove(part_path)
            except Exception:
                pass


def _has_hf_connectivity(ctx, timeout=6):
    for url in ("https://huggingface.co", "https://huggingface.co/Systran/faster-whisper-large-v3/resolve/main/config.json"):
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "BadWords/4.2"})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                if resp.getcode() < 500:
                    return True
        except Exception:
            continue
    return False


def _snapshot_download_with_progress(
    repo_id,
    models_dir,
    allow_patterns=None,
    approx_bytes=3_100_000_000,
    progress_cb=None,
    cancel_check=None,
):
    from huggingface_hub import snapshot_download

    _disable_hf_win_symlinks()
    os.environ["HF_HOME"] = models_dir
    os.environ["XDG_CACHE_HOME"] = models_dir
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["TQDM_DISABLE"] = "1"
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"

    try:
        from huggingface_hub.utils import disable_progress_bars as _hf_dpb
        _hf_dpb()
    except Exception:
        pass

    repo_cache = os.path.join(models_dir, "models--" + repo_id.replace("/", "--"))
    stop_evt = threading.Event()

    def _dir_bytes():
        total = 0
        if not os.path.isdir(repo_cache):
            return 0
        try:
            for root, _dirs, files in os.walk(repo_cache):
                for fn in files:
                    try:
                        total += os.path.getsize(os.path.join(root, fn))
                    except OSError:
                        pass
        except Exception:
            pass
        return total

    def _watch():
        while not stop_evt.wait(0.5):
            if cancel_check and cancel_check():
                break
            cur = _dir_bytes()
            if approx_bytes > 0 and progress_cb:
                pct = min(98, int((cur * 100) / approx_bytes))
                progress_cb(pct, cur, approx_bytes)

    watcher = threading.Thread(target=_watch, daemon=True)
    watcher.start()
    try:
        kw = {"cache_dir": models_dir}
        if allow_patterns:
            kw["allow_patterns"] = allow_patterns
        snapshot_download(repo_id, **kw)
        if progress_cb:
            progress_cb(100, approx_bytes, approx_bytes)
        return True
    finally:
        stop_evt.set()
        watcher.join(timeout=1.0)


def predownload_asr_models(
    install_dir,
    tier,
    skip_models=False,
    progress_cb=None,
    cancel_check=None,
    free_bytes_override=None,
):
    """
    Decision 3A + 1A:
      Pre-downloads default `large-v3` model in the hardware-matched format +
      both ONNX aligners (wav2vec2-base-960h + mms-300m-1130) + silero_vad_v6.onnx.
      Uses atomic `.part` -> rename, checks disk space and network softly (never fails setup).
    """
    if skip_models:
        return {"ok": True, "skipped": True, "soft_warning": False, "reason": "user_skipped"}

    models_dir = os.path.join(install_dir, "models")
    os.makedirs(models_dir, exist_ok=True)

    needed_bytes = estimate_missing_model_bytes(models_dir, tier)
    if needed_bytes == 0:
        if progress_cb:
            progress_cb(100, 100, "Models ready", "All default AI models already cached")
        return {"ok": True, "skipped": False, "soft_warning": False, "reason": "already_cached"}

    # Check free disk space with 512 MB safety headroom
    headroom = 512 * 1024 * 1024
    try:
        free_bytes = (
            int(free_bytes_override)
            if free_bytes_override is not None
            else shutil.disk_usage(models_dir).free
        )
    except Exception:
        free_bytes = None

    if free_bytes is not None and free_bytes < (needed_bytes + headroom):
        need_gb = (needed_bytes + headroom) / (1024 ** 3)
        avail_gb = free_bytes / (1024 ** 3)
        msg = (
            f"Low disk space for AI model pre-download ({avail_gb:.1f} GB free, "
            f"{need_gb:.1f} GB recommended). Continuing installation; models will download when needed."
        )
        return {"ok": False, "skipped": False, "soft_warning": True, "reason": "low_disk_space", "message": msg}

    ctx = _build_ssl_context()
    if not _has_hf_connectivity(ctx):
        msg = "No internet connection to Hugging Face for AI model pre-download. Continuing installation."
        return {"ok": False, "skipped": False, "soft_warning": True, "reason": "offline", "message": msg}

    def _emit(overall, sub, stage, detail):
        if progress_cb:
            progress_cb(int(overall), int(sub), stage, detail)

    try:
        # 1. Silero VAD v6 (0-5%)
        if not _check_silero_cached(models_dir):
            if cancel_check and cancel_check():
                return {"ok": True, "skipped": True, "soft_warning": False, "reason": "cancelled"}
            _emit(2, 0, "Downloading AI models...", "Downloading Silero VAD v6 (~1.3 MB)")
            vad_dest = os.path.join(models_dir, "aligners", "silero_vad_v6.onnx")
            vad_ok = False
            for url in SILERO_VAD_URLS:
                try:
                    vad_ok = _download_file_atomic(url, vad_dest, ctx, min_size=500_000, timeout=25)
                    if vad_ok:
                        break
                except InterruptedError:
                    return {"ok": True, "skipped": True, "soft_warning": False, "reason": "cancelled"}
                except Exception:
                    continue
            if not vad_ok:
                return {"ok": False, "skipped": False, "soft_warning": True, "reason": "silero_failed", "message": "Could not pre-download Silero VAD; continuing."}

        # 2. Both ONNX aligners (5-30%)
        aligner_ranges = [(5, 13), (13, 30)]
        for idx, spec in enumerate(ALIGNER_TARGETS):
            if _check_aligner_cached(models_dir, spec["dir_name"], spec["required_files"]):
                continue
            if cancel_check and cancel_check():
                return {"ok": True, "skipped": True, "soft_warning": False, "reason": "cancelled"}
            s_pct, e_pct = aligner_ranges[idx]
            target_dir = os.path.join(models_dir, "aligners", spec["dir_name"])
            os.makedirs(target_dir, exist_ok=True)
            _emit(s_pct, 0, "Downloading AI models...", f"Downloading {spec['dir_name']}")
            total_files = len(spec["required_files"])
            for f_idx, rel in enumerate(spec["required_files"]):
                if cancel_check and cancel_check():
                    return {"ok": True, "skipped": True, "soft_warning": False, "reason": "cancelled"}
                dest_fp = os.path.join(target_dir, rel.replace("/", os.sep))
                if os.path.isfile(dest_fp) and (not rel.endswith(".onnx") or os.path.getsize(dest_fp) >= 1_000_000):
                    continue
                url = f"https://huggingface.co/{spec['repo_id']}/resolve/main/{rel}"

                def _cb(sub_p, dl_b, tot_b, _s=s_pct, _e=e_pct, _fi=f_idx, _tf=total_files, _dn=spec["dir_name"]):
                    frac = (_fi + (sub_p / 100.0)) / max(1, _tf)
                    ov = _s + int((_e - _s) * frac)
                    _emit(ov, int(frac * 100), "Downloading AI models...", f"Downloading {_dn} ({int(frac * 100)}%)")

                ok_f = _download_file_atomic(
                    url,
                    dest_fp,
                    ctx,
                    progress_cb=_cb,
                    cancel_check=cancel_check,
                    min_size=1_000_000 if rel.endswith(".onnx") else 1,
                    timeout=60,
                )
                if not ok_f:
                    return {
                        "ok": False,
                        "skipped": False,
                        "soft_warning": True,
                        "reason": "aligner_failed",
                        "message": f"Could not pre-download {spec['dir_name']}; continuing.",
                    }

        # 3. Default large-v3 Whisper model (30-100%)
        if not _check_large_v3_cached(models_dir, tier):
            if cancel_check and cancel_check():
                return {"ok": True, "skipped": True, "soft_warning": False, "reason": "cancelled"}
            if tier == "VulkanGpu":
                dest_ggml = os.path.join(models_dir, "whisper_cpp", WCPP_LARGE_V3_FILE)
                url = f"https://huggingface.co/{WCPP_HF_REPO}/resolve/main/{WCPP_LARGE_V3_FILE}"
                _emit(30, 0, "Downloading AI models...", "Downloading large-v3 Vulkan model (3.1 GB)")

                def _ggml_cb(sub_p, dl_b, tot_b):
                    ov = 30 + int(0.70 * sub_p)
                    mb_d = dl_b / (1024 * 1024)
                    mb_t = tot_b / (1024 * 1024) if tot_b else 3100.0
                    _emit(ov, sub_p, "Downloading AI models...", f"Downloading large-v3 ({mb_d:.0f}/{mb_t:.0f} MB)")

                ok_m = _download_file_atomic(
                    url,
                    dest_ggml,
                    ctx,
                    progress_cb=_ggml_cb,
                    cancel_check=cancel_check,
                    min_size=1_000_000_000,
                    timeout=120,
                )
                if not ok_m:
                    return {"ok": False, "skipped": False, "soft_warning": True, "reason": "model_failed", "message": "Could not pre-download large-v3 Vulkan model; continuing."}
            elif tier == "AppleSilicon":
                _emit(30, 0, "Downloading AI models...", "Downloading large-v3 MLX model (~3.1 GB)")

                def _mlx_cb(sub_p, dl_b, tot_b):
                    ov = 30 + int(0.70 * sub_p)
                    _emit(ov, sub_p, "Downloading AI models...", f"Downloading large-v3 MLX ({sub_p}%)")

                _snapshot_download_with_progress(
                    MLX_LARGE_V3_REPO,
                    models_dir,
                    approx_bytes=3_100_000_000,
                    progress_cb=_mlx_cb,
                    cancel_check=cancel_check,
                )
            else:
                _emit(30, 0, "Downloading AI models...", "Downloading large-v3 model (~3.1 GB)")

                def _fw_cb(sub_p, dl_b, tot_b):
                    ov = 30 + int(0.70 * sub_p)
                    _emit(ov, sub_p, "Downloading AI models...", f"Downloading large-v3 ({sub_p}%)")

                _snapshot_download_with_progress(
                    FW_LARGE_V3_REPO,
                    models_dir,
                    allow_patterns=[
                        "config.json",
                        "preprocessor_config.json",
                        "model.bin",
                        "tokenizer.json",
                        "vocabulary.*",
                    ],
                    approx_bytes=3_100_000_000,
                    progress_cb=_fw_cb,
                    cancel_check=cancel_check,
                )

        _emit(100, 100, "AI models ready", "Default large-v3 model and ONNX aligners ready")
        return {"ok": True, "skipped": False, "soft_warning": False, "reason": "downloaded"}

    except InterruptedError:
        return {"ok": True, "skipped": True, "soft_warning": False, "reason": "cancelled"}
    except Exception as exc:
        return {
            "ok": False,
            "skipped": False,
            "soft_warning": True,
            "reason": "download_error",
            "message": f"AI model pre-download warning: {exc}. Models will download on first analysis.",
        }


def main():
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(description="BadWords ASR v2 Environment Sync & Model Pre-download")
    parser.add_argument("--install-dir", required=True)
    parser.add_argument("--tier", required=True, choices=["NvidiaCuda", "VulkanGpu", "AppleSilicon", "StandardCpu"])
    parser.add_argument("--prev-version", default="")
    parser.add_argument("--mode", default="all", choices=["sync", "predownload", "all"])
    parser.add_argument("--skip-models", action="store_true")
    parser.add_argument("--skip-pip", action="store_true")
    args = parser.parse_args()

    install_dir = os.path.abspath(args.install_dir)
    if os.name == "nt":
        venv_py = os.path.join(install_dir, "venv", "Scripts", "python.exe")
    else:
        venv_py = os.path.join(install_dir, "venv", "bin", "python3")
        if not os.path.isfile(venv_py):
            venv_py = os.path.join(install_dir, "venv", "bin", "python")

    fw_verified = False
    if args.mode in ("sync", "all"):
        if not args.skip_pip and os.path.isfile(venv_py):
            sync_res = pip_sync_asr_environment(venv_py, args.tier, prev_version=args.prev_version)
            fw_verified = bool(sync_res.get("fw_ok", False))
        elif args.tier != "AppleSilicon":
            try:
                import importlib.util
                fw_verified = importlib.util.find_spec("faster_whisper") is not None
            except Exception:
                fw_verified = False
        clean_res = cleanup_obsolete_asr_artifacts(
            install_dir,
            args.tier,
            prev_version=args.prev_version,
            fw_verified=fw_verified,
        )
        if clean_res.get("removed"):
            print(f"[SYNC] Cleaned {len(clean_res['removed'])} obsolete ASR v1/beta artifacts.", flush=True)

    if args.mode in ("predownload", "all"):
        def _emit_line(ov, sub, stage, detail):
            print(f"BW_DL_PROGRESS: {ov}|{sub}|{stage}|{detail}", flush=True)

        res = predownload_asr_models(
            install_dir,
            args.tier,
            skip_models=args.skip_models,
            progress_cb=_emit_line,
        )
        if res.get("soft_warning"):
            print(f"[WARN] {res.get('message', 'Model pre-download skipped.')}", flush=True)
        elif res.get("skipped"):
            print("[INFO] Model pre-download skipped by user.", flush=True)
        else:
            print("[OK] Default large-v3 model and ONNX aligners ready.", flush=True)

    sys.exit(0)


if __name__ == "__main__":
    main()
