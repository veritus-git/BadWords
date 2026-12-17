#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: startup/self_heal.py
ROLE: Consent-Based Component Repair
DESCRIPTION:
Verifies core BadWords components and, only with explicit user consent,
repairs missing packages strictly inside BadWords' own venv (never touching
system Python or killing a host DaVinci Resolve process).
"""

import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import urllib.request

from startup import EXIT_FATAL_REPORTED
from startup.crash_report import primary_log_hint
from startup.env_guard import (
    FASTER_WHISPER_REQUIRED,
    HARD_REQUIRED,
    NVIDIA_REQUIRED,
    PIP_NAMES,
    SOFT_REQUIRED,
    find_venv_python,
    is_macos_below_14_4,
    missing_packages,
    pyside6_pip_spec,
)
from startup.fatal_dialog import show_fatal
from startup.i18n_lite import t
from startup.native_dialogs import ask_choice, show_message
from startup.runtime_mode import is_in_resolve_process


def _hidden_sp_kwargs():
    if sys.platform == "win32" or os.name == "nt":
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
    """Build TLS context backed by certifi when installed (macOS/frozen-safe)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _maybe_nvidia_hardware():
    """Zero-subprocess check for NVIDIA driver indicator on Windows/Linux."""
    if sys.platform == "darwin":
        return False
    if sys.platform == "win32" or os.name == "nt":
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        return os.path.isfile(os.path.join(sys32, "nvcuda.dll")) or os.path.isfile(
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"
        )
    return (
        os.path.exists("/dev/nvidia0")
        or os.path.exists("/proc/driver/nvidia")
        or os.path.exists("/usr/lib/wsl/lib/libcuda.so.1")
    )


def nvidia_driver_major():
    """Return installed NVIDIA driver major version, or None if unavailable/macOS."""
    if sys.platform == "darwin":
        return None
    nvsmi = shutil.which("nvidia-smi")
    if not nvsmi and (sys.platform == "win32" or os.name == "nt"):
        for cand in (
            os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"),
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ):
            if os.path.isfile(cand):
                nvsmi = cand
                break
    if nvsmi:
        try:
            res = subprocess.run(
                [nvsmi, "--query-gpu=driver_version", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                **_hidden_sp_kwargs()
            )
            if res.returncode == 0 and res.stdout:
                first_line = res.stdout.strip().splitlines()[0].strip()
                m = re.search(r"(\d+)(?:\.\d+)?", first_line)
                if m:
                    return int(m.group(1))
        except Exception:
            pass
    if os.name != "nt" and os.path.isfile("/proc/driver/nvidia/version"):
        try:
            with open("/proc/driver/nvidia/version", "r", encoding="utf-8", errors="ignore") as vf:
                m = re.search(r"Kernel Module\s+(\d+)\.", vf.read())
                if m:
                    return int(m.group(1))
        except Exception:
            pass
    return None


def prefer_console_python(venv_py):
    """On Windows, prefer venv\\Scripts\\python.exe over pythonw.exe/BadWords.exe for pip/ensurepip."""
    if not venv_py:
        return venv_py
    base = os.path.basename(str(venv_py)).lower()
    if (sys.platform == "win32" or os.name == "nt") or base in ("pythonw.exe", "badwords.exe"):
        parent = os.path.dirname(str(venv_py))
        cand_same = os.path.join(parent, "python.exe")
        if os.path.isfile(cand_same):
            return cand_same
        cand_scripts = os.path.join(parent, "Scripts", "python.exe")
        if os.path.isfile(cand_scripts):
            return cand_scripts
    return venv_py


def _repair_pip_with_ensurepip(py_exe, log_path):
    """Attempt to bootstrap pip inside the private venv when pip.__main__ is missing."""
    if not py_exe:
        return False
    cmd = [py_exe, "-m", "ensurepip", "--upgrade"]
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            **_hidden_sp_kwargs()
        )
        out = res.stdout or ""
        _append_log(log_path, "\n[SelfHeal ensurepip]\n" + out + "\n")
        return int(res.returncode) == 0
    except Exception as exc:
        _append_log(log_path, "\n[SelfHeal ensurepip ERROR] " + str(exc) + "\n")
        return False


def _read_pe_version_quad(path):
    """Stdlib-only Win32 version.dll PE version reader."""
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

        class _VSFixedFileInfo(ctypes.Structure):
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
        if not ptr.value or length.value < ctypes.sizeof(_VSFixedFileInfo):
            return None
        info = ctypes.cast(ptr, ctypes.POINTER(_VSFixedFileInfo)).contents
        return (
            (info.dwFileVersionMS >> 16) & 0xFFFF,
            info.dwFileVersionMS & 0xFFFF,
            (info.dwFileVersionLS >> 16) & 0xFFFF,
            info.dwFileVersionLS & 0xFFFF,
        )
    except Exception:
        return None


_MIN_VCPP_QUAD = (14, 40, 33810, 0)
VC_REDIST_X64_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"


def is_qtwidgets_dll_load_error(err_text):
    low = str(err_text or "").lower()
    return ("dll load failed" in low or "error loading" in low) and (
        "qtwidgets" in low or "pyside6" in low or "shiboken6" in low
    )


def check_windows_vcpp_status(system32_dir=None, version_reader=None):
    """Check presence of VC++ 2015-2022 runtime DLLs and msvcp140.dll >= 14.40."""
    if os.name != "nt" and system32_dir is None:
        return {"ok": True, "missing_dlls": [], "msvcp_ver": None, "reason": ""}

    sys32 = system32_dir or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    required = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll")
    missing_dlls = [dll for dll in required if not os.path.isfile(os.path.join(sys32, dll))]
    msvcp_path = os.path.join(sys32, "msvcp140.dll")
    reader = version_reader or _read_pe_version_quad
    ver = reader(msvcp_path) if os.path.isfile(msvcp_path) else None

    if missing_dlls:
        return {
            "ok": False,
            "missing_dlls": missing_dlls,
            "msvcp_ver": ver,
            "reason": "missing " + ", ".join(missing_dlls),
        }

    if ver is not None and tuple(ver[:4]) < _MIN_VCPP_QUAD:
        ver_str = ".".join(str(x) for x in ver[:4])
        return {
            "ok": False,
            "missing_dlls": [],
            "msvcp_ver": ver,
            "reason": "msvcp140.dll {0} < 14.40.33810.0".format(ver_str),
        }

    return {"ok": True, "missing_dlls": [], "msvcp_ver": ver, "reason": ""}


def check_ffmpeg_health(src_dir, which_fn=None, runner=None):
    """Check whether bundled bin/ffmpeg(.exe) fails -version with no working system/Homebrew fallback."""
    is_win = (sys.platform == "win32" or os.name == "nt")
    exe_name = "ffmpeg.exe" if is_win else "ffmpeg"

    abs_src = os.path.abspath(src_dir)
    base_dir = os.path.dirname(abs_src) if os.path.isdir(os.path.join(os.path.dirname(abs_src), "bin")) else abs_src
    portable_ffmpeg = os.path.join(base_dir, "bin", exe_name)
    if not os.path.isfile(portable_ffmpeg):
        return {"ok": True, "portable_broken": False, "portable_path": portable_ffmpeg, "reason": ""}

    run_fn = runner or subprocess.run
    find_which = which_fn or shutil.which

    def _probe(path):
        try:
            sp_kw = {}
            if is_win and hasattr(subprocess, "STARTUPINFO"):
                si = subprocess.STARTUPINFO()
                si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
                si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
                sp_kw = {
                    "startupinfo": si,
                    "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                }
            r = run_fn(
                [path, "-version"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                **sp_kw,
            )
            if int(getattr(r, "returncode", 1)) == 0:
                return True, ""
            lines = [ln.strip() for ln in (getattr(r, "stderr", "") or "").splitlines() if ln.strip()]
            tail = " | ".join(lines[-2:])[-220:] if lines else "exit code {0}".format(getattr(r, "returncode", 1))
            return False, tail
        except Exception as exc:
            return False, "{0}: {1}".format(type(exc).__name__, exc)

    if not is_win and not os.access(portable_ffmpeg, os.X_OK):
        try:
            os.chmod(portable_ffmpeg, 0o755)
        except Exception:
            pass

    ok_port, err_port = _probe(portable_ffmpeg)
    if ok_port:
        return {"ok": True, "portable_broken": False, "portable_path": portable_ffmpeg, "reason": ""}

    fallback_cands = []
    if not is_win:
        fallback_cands.append(os.path.expanduser("~/.local/bin/ffmpeg"))
        if sys.platform == "darwin":
            fallback_cands.extend(["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/local/bin/ffmpeg"])
    which_ff = find_which("ffmpeg")
    if which_ff:
        fallback_cands.append(which_ff)

    for cand in fallback_cands:
        if cand and os.path.isfile(cand) and os.path.abspath(cand) != os.path.abspath(portable_ffmpeg):
            ok_alt, _ = _probe(cand)
            if ok_alt:
                return {"ok": True, "portable_broken": False, "portable_path": portable_ffmpeg, "reason": ""}

    log_path = primary_log_hint(abs_src)
    _append_log(
        log_path,
        "\n[SelfHeal FFmpeg] Portable binary failed: {0} ({1}); no system ffmpeg fallback.\n".format(
            portable_ffmpeg, err_port
        ),
    )
    return {
        "ok": False,
        "portable_broken": True,
        "portable_path": portable_ffmpeg,
        "reason": err_port,
    }


def build_repair_command(venv_py, missing, driver_major=None):
    """Build pip command targeting only BadWords' venv. Never touches system Python."""
    venv_py = prefer_console_python(venv_py)
    if not venv_py:
        return None
    pkgs = []
    for name in missing:
        if name == "PySide6":
            pip_name = pyside6_pip_spec()
        else:
            pip_name = PIP_NAMES.get(name, name)
        if pip_name not in pkgs:
            pkgs.append(pip_name)
    if (
        driver_major is not None
        and driver_major >= 525
        and sys.platform != "darwin"
        and ("faster_whisper" in missing or "nvidia.cublas" in missing or "nvidia.cudnn" in missing)
    ):
        for nv_pkg in ("nvidia-cublas-cu12", "nvidia-cudnn-cu12"):
            if nv_pkg not in pkgs:
                pkgs.append(nv_pkg)
    if not pkgs:
        return None
    return [venv_py, "-m", "pip", "install", "--upgrade", "--disable-pip-version-check"] + pkgs


_PKG_SIZE_MB = {
    "PySide6": 160.0,
    "numpy": 18.0,
    "onnxruntime": 15.0,
    "faster_whisper": 40.0,
    "ctranslate2": 38.0,
    "av": 20.0,
    "huggingface_hub": 1.5,
    "pypdf": 1.0,
    "certifi": 0.5,
    "anyascii": 0.4,
    "num2words": 0.6,
}


def estimate_repair_download_size(
    all_missing,
    wcpp_missing=False,
    include_cuda=False,
    include_model_gb=0.0,
):
    """Return a realistic download size estimate for missing BadWords components."""
    total_mb = sum(_PKG_SIZE_MB.get(name, 2.0) for name in (all_missing or ()))
    if wcpp_missing:
        total_mb += 22.0
    if total_mb < 5.0:
        base = "< 5 MB"
    else:
        rounded = int(max(5, round(total_mb / 5.0) * 5))
        base = f"~{rounded} MB"
    extras = []
    if include_cuda:
        extras.append("~1200 MB (NVIDIA CUDA)")
    if include_model_gb and float(include_model_gb) > 0.0:
        extras.append(f"~{float(include_model_gb):.1f} GB (large-v3)")
    if extras:
        if total_mb >= 5.0:
            return f"{base} + " + " + ".join(extras)
        return " + ".join(extras)
    return base


def has_internet(timeout=5):
    """Quick connectivity check to PyPI before attempting pip repair."""
    ctx = _build_ssl_context()
    try:
        req = urllib.request.Request("https://pypi.org/simple/pip/", method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.getcode() < 500
    except Exception:
        try:
            req = urllib.request.Request("https://pypi.org/simple/pip/")
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                return resp.getcode() < 500
        except Exception:
            return False


def _is_dev_mode(src_dir):
    try:
        import osdoc
        return bool(osdoc.detect_dev_mode(src_dir)[0])
    except Exception:
        if os.environ.get("BADWORDS_FORCE_INSTALLED") == "1":
            return False
        if os.environ.get("BADWORDS_DEV") == "1":
            return True
        abs_src = os.path.abspath(src_dir)
        return (
            os.path.exists(os.path.join(abs_src, ".git"))
            or os.path.exists(os.path.join(os.path.dirname(abs_src), ".git"))
        )


def _append_log(log_path, text):
    try:
        log_dir = os.path.dirname(log_path)
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        with open(log_path, "a", encoding="utf-8", errors="replace") as f:
            f.write(text)
    except Exception:
        pass


def build_dark_progress_dialog(title, label):
    """Build a dark-themed indeterminate progress dialog for component repair."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout
    from startup.native_dialogs import _apply_dark_titlebar_if_win, _find_window_icon, _startup_scale_helpers
    _S, _FS_PX = _startup_scale_helpers()

    dlg = QDialog()
    dlg.setWindowTitle(str(title))
    dlg.setWindowModality(Qt.ApplicationModal)
    dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowCloseButtonHint)
    dlg.setMinimumWidth(_S(440))
    dlg.setStyleSheet(
        f"""
        QDialog {{ background-color: #161616; color: #e6e6e6; }}
        QLabel#HealTitle {{ color: #ffffff; font-size: {_FS_PX(12)}px; font-weight: 700; }}
        QLabel#HealLabel {{ color: #d0d0d0; font-size: {_FS_PX(10)}px; }}
        QProgressBar {{
            background-color: #242424;
            border: 1px solid #343434;
            border-radius: {_S(6)}px;
            height: {_S(12)}px;
        }}
        QProgressBar::chunk {{
            background-color: #1f7a4c;
            border-radius: {_S(5)}px;
        }}
        """
    )
    _apply_dark_titlebar_if_win(dlg)
    win_icon = _find_window_icon()
    if win_icon is not None:
        dlg.setWindowIcon(win_icon)

    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(_S(22), _S(20), _S(22), _S(22))
    layout.setSpacing(_S(12))

    lbl_title = QLabel(str(title), dlg)
    lbl_title.setObjectName("HealTitle")
    layout.addWidget(lbl_title)

    lbl_desc = QLabel(str(label), dlg)
    lbl_desc.setObjectName("HealLabel")
    lbl_desc.setWordWrap(True)
    layout.addWidget(lbl_desc)

    try:
        from gui.widgets.progress_bar import LiquidProgressBar
        bar = LiquidProgressBar(dlg)
        bar.set_value(-1)
    except Exception:
        bar = QProgressBar(dlg)
        bar.setTextVisible(False)
        bar.setRange(0, 0)
    layout.addWidget(bar)

    dlg.adjustSize()
    return dlg


def _run_pip_with_qt_progress(cmd, title, label, log_path):
    from PySide6.QtCore import QThread, Signal
    from PySide6.QtWidgets import QApplication
    from startup.native_dialogs import _ensure_qt_app

    _ensure_qt_app(QApplication)

    class _RepairWorker(QThread):
        finished_signal = Signal(int, str)

        def run(self):
            try:
                res = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    **_hidden_sp_kwargs()
                )
                self.finished_signal.emit(int(res.returncode), res.stdout or "")
            except Exception as exc:
                self.finished_signal.emit(1, str(exc))

    dlg = build_dark_progress_dialog(title, label)
    outcome = {"code": 1, "out": ""}
    worker = _RepairWorker()

    def _on_done(code, out):
        outcome["code"] = code
        outcome["out"] = out
        dlg.accept()

    worker.finished_signal.connect(_on_done)
    worker.start()
    dlg.exec()
    worker.wait()

    if outcome["out"]:
        _append_log(log_path, "\n[SelfHeal]\n" + outcome["out"] + "\n")
    return outcome["code"], outcome["out"]


def _run_pip_repair(cmd, title, label, log_path):
    try:
        import PySide6.QtWidgets  # noqa: F401
        return _run_pip_with_qt_progress(cmd, title, label, log_path)
    except Exception:
        pass

    show_message(title, label, error=False)
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_hidden_sp_kwargs()
        )
        out = res.stdout or ""
        if out:
            _append_log(log_path, "\n[SelfHeal]\n" + out + "\n")
        return int(res.returncode), out
    except Exception as exc:
        err = str(exc)
        _append_log(log_path, "\n[SelfHeal ERROR] " + err + "\n")
        return 1, err


def _relaunch_in_venv(venv_py, src_dir):
    new_env = os.environ.copy()
    new_env["_BW_AUTO_HEAL_ATTEMPTED"] = "1"
    main_py = os.path.join(os.path.abspath(src_dir), "main.py")
    args = [main_py] + list(sys.argv[1:])

    if sys.platform == "win32" or os.name == "nt":
        pyw = os.path.join(os.path.dirname(venv_py), "pythonw.exe")
        target_py = pyw if os.path.isfile(pyw) else venv_py
        subprocess.Popen([target_py] + args, env=new_env, **_hidden_sp_kwargs())
        sys.exit(0)
    else:
        os.execve(venv_py, [venv_py] + args, new_env)


def _find_whisper_server(src_dir):
    exe_name = "whisper-server.exe" if (sys.platform == "win32" or os.name == "nt") else "whisper-server"
    abs_src = os.path.abspath(src_dir)
    for root in (
        os.path.join(abs_src, "bin", "whisper_cpp"),
        os.path.join(os.path.dirname(abs_src), "bin", "whisper_cpp"),
    ):
        cand = os.path.join(root, exe_name)
        if os.path.isfile(cand):
            return cand
        if os.path.isdir(root):
            try:
                for entry in os.listdir(root):
                    sub = os.path.join(root, entry, exe_name)
                    if os.path.isfile(sub):
                        return sub
            except Exception:
                pass
    return shutil.which(exe_name)


def _is_apple_silicon():
    if sys.platform != "darwin":
        return False
    mach = (platform.machine() or "").strip().lower()
    if mach in ("arm64", "aarch64"):
        return True
    try:
        r = subprocess.run(
            ["sysctl", "-n", "sysctl.proc_translated"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2,
        )
        if r.returncode == 0 and r.stdout.strip() == "1":
            return True
    except Exception:
        pass
    try:
        r2 = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2,
        )
        if r2.returncode == 0 and "apple" in (r2.stdout or "").lower():
            return True
    except Exception:
        pass
    return False


def _has_vulkan_adapter():
    """
    Decision 4A (S2B): True ONLY for modern dedicated AMD/Intel Vulkan GPUs (>= 6 GB VRAM).
    Uses zero-subprocess OS inspection first (Windows winreg 64-bit HardwareInformation.qwMemorySize,
    Linux /sys/class/drm vendor + mem_info_vram_total) so startup stays instant and never spawns
    subprocesses on NVIDIA or CPU-only systems. Delegates to wcpp_backend.is_eligible_vulkan_gpu()
    for 1:1 parity with runtime and Rust installer.
    """
    if sys.platform == "darwin":
        return False
    try:
        from engine.wcpp_backend import (
            MIN_VULKAN_VRAM_BYTES,
            is_eligible_vulkan_gpu,
            probe_vulkan_gpu_info,
        )
    except Exception:
        return False

    if sys.platform == "win32" or os.name == "nt":
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        if not os.path.isfile(os.path.join(sys32, "vulkan-1.dll")):
            return False
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
            ) as key:
                num = winreg.QueryInfoKey(key)[0]
                for i in range(num):
                    try:
                        sub_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sub_name) as sk:
                            desc, _ = winreg.QueryValueEx(sk, "DriverDesc")
                            vram_bytes = None
                            try:
                                raw_qw, _ = winreg.QueryValueEx(sk, "HardwareInformation.qwMemorySize")
                                if isinstance(raw_qw, int):
                                    vram_bytes = int(raw_qw)
                                elif isinstance(raw_qw, (bytes, bytearray)) and len(raw_qw) >= 8:
                                    vram_bytes = int.from_bytes(raw_qw[:8], "little", signed=False)
                            except OSError:
                                vram_bytes = None
                            if is_eligible_vulkan_gpu(None, str(desc), vram_bytes):
                                return True
                    except OSError:
                        continue
            return False
        except Exception:
            info = probe_vulkan_gpu_info(force=False)
            return bool(info.get("available", False))

    # Linux zero-subprocess fast pre-check: if no AMD (0x1002) or Intel (0x8086) DRM card exists,
    # skip Vulkan ctypes/vulkaninfo subprocesses completely.
    has_vk_lib = any(
        os.path.isfile(p)
        for p in (
            "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
            "/usr/lib/libvulkan.so.1",
            "/usr/lib64/libvulkan.so.1",
            "/lib/x86_64-linux-gnu/libvulkan.so.1",
        )
    )
    if not has_vk_lib or not os.path.isdir("/sys/class/drm"):
        return False

    has_candidate_drm = False
    try:
        for card in os.listdir("/sys/class/drm"):
            if not re.match(r"^card\d+$", card):
                continue
            dev_dir = os.path.join("/sys/class/drm", card, "device")
            vfile = os.path.join(dev_dir, "vendor")
            if not os.path.isfile(vfile):
                continue
            with open(vfile, "r", encoding="utf-8", errors="ignore") as vf:
                vendor = vf.read().strip().lower()
            if vendor not in ("0x1002", "0x8086"):
                continue
            # If sysfs reports VRAM explicitly and it is < 6 GB, this card cannot qualify
            mem_known = False
            mem_ok = False
            for mf in ("mem_info_vram_total", "lmem_total_bytes"):
                mp = os.path.join(dev_dir, mf)
                if os.path.isfile(mp):
                    with open(mp, "r", encoding="utf-8", errors="ignore") as f:
                        raw = f.read().strip()
                        if raw.isdigit():
                            mem_known = True
                            mem_ok = int(raw) >= MIN_VULKAN_VRAM_BYTES
                            break
            if (not mem_known) or mem_ok:
                has_candidate_drm = True
                break
    except Exception:
        return False

    if not has_candidate_drm:
        return False

    info = probe_vulkan_gpu_info(force=False)
    return bool(info.get("available", False))


def ensure_whisper_server_binary(src_dir):
    """Downloads prebuilt whisper-server from lemonade-sdk/whisper.cpp-rocm into bin/whisper_cpp/."""
    abs_src = os.path.abspath(src_dir)
    base_dir = os.path.dirname(abs_src) if os.path.isdir(os.path.join(os.path.dirname(abs_src), "bin")) else abs_src
    wcpp_dir = os.path.join(base_dir, "bin", "whisper_cpp")
    use_vulkan = _has_vulkan_adapter()
    if sys.platform == "win32" or os.name == "nt":
        suffix = "windows-vulkan-x64.zip" if use_vulkan else "windows-cpu-x64.zip"
        fallback = f"https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-{suffix}"
        is_zip = True
        exe_name = "whisper-server.exe"
    elif sys.platform == "darwin":
        if not _is_apple_silicon():
            # Intel Mac (x86_64) uses CPU faster-whisper; never download arm64 whisper-server binary.
            return False
        suffix = "darwin-metal-arm64.tar.gz"
        fallback = f"https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-{suffix}"
        is_zip = False
        exe_name = "whisper-server"
    else:
        suffix = "linux-vulkan-x86_64.tar.gz" if use_vulkan else "linux-cpu-x86_64.tar.gz"
        fallback = f"https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-{suffix}"
        is_zip = False
        exe_name = "whisper-server"

    url = fallback
    ssl_ctx = _build_ssl_context()
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/lemonade-sdk/whisper.cpp-rocm/releases/latest",
            headers={"User-Agent": "badwords-self-heal"},
        )
        with urllib.request.urlopen(req, timeout=6, context=ssl_ctx) as resp:
            import json
            rel = json.loads(resp.read().decode("utf-8"))
            for asset in rel.get("assets") or []:
                dl = str(asset.get("browser_download_url", ""))
                if dl.endswith(suffix):
                    url = dl
                    break
    except Exception:
        pass

    import tempfile, zipfile, tarfile
    with tempfile.TemporaryDirectory() as tmp:
        arc = os.path.join(tmp, "wcpp.zip" if is_zip else "wcpp.tar.gz")
        req_dl = urllib.request.Request(url, headers={"User-Agent": "badwords-self-heal"})
        with urllib.request.urlopen(req_dl, timeout=60, context=ssl_ctx) as resp:
            with open(arc, "wb") as out_f:
                shutil.copyfileobj(resp, out_f)
        ext = os.path.join(tmp, "ext")
        os.makedirs(ext, exist_ok=True)
        if is_zip:
            with zipfile.ZipFile(arc, "r") as zf:
                zf.extractall(ext)
        else:
            with tarfile.open(arc, "r:gz") as tf:
                tf.extractall(ext)
        src_folder = None
        for root, _dirs, files in os.walk(ext):
            if exe_name in files:
                src_folder = root
                break
        if src_folder:
            os.makedirs(wcpp_dir, exist_ok=True)
            for fname in os.listdir(src_folder):
                sp = os.path.join(src_folder, fname)
                if not os.path.isfile(sp):
                    continue
                if fname == exe_name or fname.endswith((".dll", ".dylib")) or ".so" in fname:
                    dp = os.path.join(wcpp_dir, fname)
                    shutil.copy2(sp, dp)
                    if os.name != "nt":
                        os.chmod(dp, 0o755)
    return bool(_find_whisper_server(abs_src))


def _run_wcpp_download_with_progress(abs_src, title, label, log_path):
    """Download whisper-server with dark progress dialog when PySide6 is usable."""
    try:
        import PySide6.QtWidgets  # noqa: F401
        from PySide6.QtCore import QThread, Signal
        from PySide6.QtWidgets import QApplication
        from startup.native_dialogs import _ensure_qt_app

        _ensure_qt_app(QApplication)

        class _WcppWorker(QThread):
            finished_signal = Signal(bool, str)

            def run(self):
                try:
                    ok = bool(ensure_whisper_server_binary(abs_src))
                    self.finished_signal.emit(ok, "")
                except Exception as exc:
                    self.finished_signal.emit(False, str(exc))

        dlg = build_dark_progress_dialog(title, label)
        outcome = {"ok": False, "err": ""}
        worker = _WcppWorker()

        def _on_done(ok, err):
            outcome["ok"] = bool(ok)
            outcome["err"] = err or ""
            dlg.accept()

        worker.finished_signal.connect(_on_done)
        worker.start()
        dlg.exec()
        worker.wait()
        if outcome["err"]:
            _append_log(log_path, "\n[SelfHeal whisper-server] " + outcome["err"] + "\n")
        return bool(outcome["ok"]), outcome["err"]
    except Exception:
        try:
            ok = bool(ensure_whisper_server_binary(abs_src))
            return ok, ""
        except Exception as exc:
            err = str(exc)
            _append_log(log_path, "\n[SelfHeal whisper-server] " + err + "\n")
            return False, err


def ensure_components(src_dir):
    """Check core packages and repair missing ones only with explicit user consent."""
    import importlib.util

    abs_src = os.path.abspath(src_dir)
    hard_missing = missing_packages(HARD_REQUIRED)
    soft_missing = missing_packages(SOFT_REQUIRED)
    if (
        (sys.platform == "win32" or os.name == "nt")
        and "PySide6" not in hard_missing
        and not _is_dev_mode(abs_src)
        and os.environ.get("_BW_SKIP_QT_PROBE") != "1"
    ):
        try:
            import PySide6.QtWidgets  # noqa: F401
        except Exception as _qt_err:
            if is_qtwidgets_dll_load_error(str(_qt_err)):
                vcpp_st = check_windows_vcpp_status()
                if not vcpp_st.get("ok"):
                    show_fatal(
                        "vcpp",
                        error_text=vcpp_st.get("reason", str(_qt_err)),
                        src_dir=abs_src,
                        allow_report=False,
                    )
                    sys.exit(EXIT_FATAL_REPORTED)
                hard_missing.append("PySide6")
    has_wcpp = bool(_find_whisper_server(abs_src))
    is_apple_si = _is_apple_silicon()

    # S2B 4-tier policy: faster-whisper + av<19 are required on NvidiaCuda, VulkanGpu,
    # AND StandardCpu (regardless of any legacy whisper-server binary on disk).
    # Skipped ONLY on Apple Silicon (MLX).
    fw_missing = (
        []
        if is_apple_si
        else [pkg for pkg in FASTER_WHISPER_REQUIRED if importlib.util.find_spec(pkg) is None]
    )

    nv_missing = []
    if _maybe_nvidia_hardware():
        for nv_mod in ("nvidia.cublas", "nvidia.cudnn"):
            try:
                if importlib.util.find_spec(nv_mod) is None:
                    nv_missing.append(nv_mod)
            except Exception:
                nv_missing.append(nv_mod)

    # Fast path: skip GPU driver probing (nvidia-smi) before BootSplash when all required
    # Python packages are present and either whisper-server exists or machine is not VulkanGpu.
    if not hard_missing and not soft_missing and not fw_missing and not nv_missing:
        _fast_done = False
        if sys.platform == "darwin" or has_wcpp:
            _fast_done = True
        elif not _has_vulkan_adapter():
            _fast_done = True
        if _fast_done:
            if not _is_dev_mode(abs_src) and sys.platform != "win32" and os.name != "nt":
                ff_health = check_ffmpeg_health(abs_src)
                if not ff_health.get("ok") and ff_health.get("portable_broken"):
                    show_message(
                        t("heal_title", src_dir=abs_src),
                        t(
                            "heal_ffmpeg_broken",
                            src_dir=abs_src,
                            path=ff_health.get("portable_path", ""),
                            reason=ff_health.get("reason", "unknown error"),
                        ),
                        error=True,
                    )
            return

    for pkg in fw_missing:
        if pkg not in soft_missing:
            soft_missing.append(pkg)

    needs_gpu_eval = bool(
        sys.platform != "darwin"
        and ("faster_whisper" in soft_missing or bool(nv_missing) or not has_wcpp)
    )
    drv_major = nvidia_driver_major() if needs_gpu_eval else None
    has_nvidia_cuda = bool(drv_major is not None and drv_major >= 525 and sys.platform != "darwin")
    if has_nvidia_cuda:
        for nv_mod in nv_missing:
            if nv_mod not in soft_missing:
                soft_missing.append(nv_mod)

    # Download whisper-server ONLY on modern dedicated VulkanGpu (>= 6 GB VRAM), NEVER on StandardCpu!
    wcpp_missing = (
        (not has_nvidia_cuda)
        and (sys.platform != "darwin")
        and (not has_wcpp)
        and _has_vulkan_adapter()
    )
    all_missing = hard_missing + soft_missing

    if not all_missing and not wcpp_missing:
        return

    if _is_dev_mode(abs_src):
        if not hard_missing:
            missing_desc = list(soft_missing) + (["whisper-server"] if wcpp_missing else [])
            sys.stderr.write(
                "[BadWords DEV] Optional runtime packages missing ({0}); skipping self-heal.\n".format(
                    ", ".join(missing_desc)
                )
            )
            sys.stderr.flush()
            return
        show_fatal(
            "env_missing",
            error_text="Missing required packages: " + ", ".join(hard_missing),
            src_dir=abs_src,
            allow_report=False,
        )
        sys.exit(EXIT_FATAL_REPORTED)

    if os.environ.get("_BW_AUTO_HEAL_ATTEMPTED") == "1":
        if hard_missing:
            show_fatal(
                "heal_failed",
                error_text="Missing packages after repair attempt: " + ", ".join(hard_missing),
                src_dir=abs_src,
            )
            sys.exit(EXIT_FATAL_REPORTED)
        return

    title = t("heal_title", src_dir=abs_src)
    pkg_labels = [PIP_NAMES.get(m, m) for m in all_missing]
    if wcpp_missing:
        pkg_labels.append("whisper-server")
    pkg_list = ", ".join(pkg_labels)
    include_cuda = bool(
        "faster_whisper" in all_missing
        and has_nvidia_cuda
    )
    size_hint = estimate_repair_download_size(
        all_missing,
        wcpp_missing=wcpp_missing,
        include_cuda=include_cuda,
    )

    prompt = t("heal_prompt", src_dir=abs_src, packages=pkg_list, size=size_hint)
    btn_repair = t("heal_btn_repair", src_dir=abs_src)
    btn_skip = t("heal_btn_skip", src_dir=abs_src)
    btn_close = t("heal_btn_close", src_dir=abs_src)

    if hard_missing:
        buttons = [btn_repair, btn_close]
        win_map = t("startup_win_button_map", src_dir=abs_src, yes=btn_repair, no=btn_close, cancel="")
        choice = ask_choice(
            title, prompt, buttons, default=0, error=False, win_button_map_text=win_map, src_dir=abs_src
        )
        if choice != 0:
            sys.exit(EXIT_FATAL_REPORTED)
    else:
        buttons = [btn_repair, btn_skip, btn_close]
        win_map = t(
            "startup_win_button_map",
            src_dir=abs_src,
            yes=btn_repair,
            no=btn_skip,
            cancel=", Cancel = {0}".format(btn_close),
        )
        choice = ask_choice(
            title, prompt, buttons, default=0, error=False, win_button_map_text=win_map, src_dir=abs_src
        )
        if choice == 1:
            return
        if choice != 0:
            sys.exit(EXIT_FATAL_REPORTED)

    venv_py = prefer_console_python(find_venv_python(abs_src))
    if not venv_py:
        show_fatal(
            "env_missing",
            error_text="Private BadWords virtual environment was not found.",
            src_dir=abs_src,
        )
        sys.exit(EXIT_FATAL_REPORTED)

    if not has_internet():
        show_message(title, t("heal_offline", src_dir=abs_src), error=True)
        if hard_missing:
            sys.exit(EXIT_FATAL_REPORTED)
        return

    log_path = primary_log_hint(abs_src)
    if "PySide6" in all_missing and sys.platform == "darwin" and is_macos_below_14_4():
        try:
            subprocess.run(
                [venv_py, "-m", "pip", "uninstall", "-y", "PySide6", "PySide6-Essentials", "PySide6-Addons", "shiboken6"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", **_hidden_sp_kwargs()
            )
        except Exception:
            pass

    cmd = build_repair_command(venv_py, all_missing, driver_major=drv_major) if all_missing else None
    if cmd:
        progress_label = t("heal_progress", src_dir=abs_src)
        code, out = _run_pip_repair(cmd, title, progress_label, log_path)
        if code != 0 and ("pip.__main__" in (out or "").lower() or "no module named pip" in (out or "").lower()):
            if _repair_pip_with_ensurepip(cmd[0], log_path):
                code, out = _run_pip_repair(cmd, title, progress_label, log_path)
        if code != 0:
            tail = "\n".join((out or "").strip().splitlines()[-8:])
            show_fatal("heal_failed", error_text=tail or "pip exited with code {0}".format(code), src_dir=abs_src)
            sys.exit(EXIT_FATAL_REPORTED)

    if wcpp_missing:
        wcpp_label = "Downloading whisper-server Vulkan runtime..."
        wcpp_ok, wcpp_err = _run_wcpp_download_with_progress(abs_src, title, wcpp_label, log_path)
        if not wcpp_ok:
            warn_msg = "Could not download whisper-server Vulkan runtime. Continuing in CPU mode."
            if wcpp_err:
                warn_msg = warn_msg + "\n\n" + wcpp_err
            show_message(title, warn_msg, error=True)
            if not cmd:
                # Never restart in a loop when only external whisper-server download failed
                return

    if not cmd:
        return

    if is_in_resolve_process():
        show_message(title, t("heal_done_resolve", src_dir=abs_src), error=False)
        sys.exit(EXIT_FATAL_REPORTED)

    _relaunch_in_venv(venv_py, abs_src)
