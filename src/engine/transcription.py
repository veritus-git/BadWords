#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: transcription.py
ROLE: Core Engine
DESCRIPTION:
Interface for external transcription models (e.g., Whisper).
"""

import os
import sys
import json
import time
import threading
import shutil
import subprocess
import urllib.request
import re
import traceback
import platform
import random
import difflib  # Essential for on-the-fly fuzzy matching

import config
import algorithms
from osdoc import log_info, log_warn, log_error


class ModelDownloadError(RuntimeError):
    """Raised when a Whisper model is missing locally and cannot be downloaded.
    Carries a user-facing message, so the pipeline lets it through to the GUI."""

    def __init__(self, message: str, technical: bool = False, detail: str = ""):
        super().__init__(message)
        self.technical = bool(technical)
        self.detail = str(detail or "")


_HF_WIN_NO_SYMLINK_SNIPPET = """
if sys.platform == 'win32':
    try:
        import huggingface_hub.file_download as _hf_fd
        _hf_fd.are_symlinks_supported = lambda *a, **kw: False
        if hasattr(_hf_fd, '_are_symlinks_supported_in_dir'):
            _hf_fd._are_symlinks_supported_in_dir.clear()
    except Exception:
        pass
"""


# Apple Silicon GPU engine (mlx-whisper): same Whisper weights as the faster-whisper models,
# converted for MLX. Keys match the model names used by run_whisper().
MLX_MODEL_REPOS = {
    "tiny":           "mlx-community/whisper-tiny-mlx",
    "base":           "mlx-community/whisper-base-mlx",
    "small":          "mlx-community/whisper-small-mlx",
    "medium":         "mlx-community/whisper-medium-mlx",
    "large-v3":       "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
}


def cluster_sound_islands(raw, max_dur=22.0, min_dur=8.0, min_gap=0.5):
    """Groups sound islands into 8-22 s clusters, splitting at the widest safe gaps.
    Same rules as the chunked faster-whisper runner (RAW_ISLANDS -> ISLANDS). Each cluster is
    transcribed separately, which re-applies the verbatim initial prompt across the recording
    (Whisper only applies it to the first 30 s window of a transcribe() call)."""
    clusters = []
    i = 0
    while i < len(raw):
        c_start = raw[i][0]
        J = []
        for j in range(i, len(raw)):
            if raw[j][1] - c_start > max_dur:
                break
            J.append(j)
        J = J or [i]
        if J[-1] == len(raw) - 1:
            best_j = J[-1]
        else:
            gap = lambda j: raw[j + 1][0] - raw[j][1]
            safe = [j for j in J if gap(j) >= min_gap]
            optimal = [j for j in safe if raw[j][1] - c_start >= min_dur]
            best_j = max(optimal or safe or J, key=gap)
        clusters.append((c_start, raw[best_j][1]))
        i = best_j + 1
    return clusters


class TranscriptionMixin:
    def _get_system_ram_gb(self):
        try:
            import psutil
            return psutil.virtual_memory().total / (1024**3)
        except ImportError:
            pass
        
        try:
            import platform, subprocess
            if platform.system() == "Darwin":
                res = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True)
                return int(res.stdout.strip()) / (1024**3)
            elif platform.system() == "Windows":
                # Prefer in-process Win32 API to avoid any console window flash
                try:
                    import ctypes
                    class MEMORYSTATUSEX(ctypes.Structure):
                        _fields_ = [
                            ("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                        ]
                    stat = MEMORYSTATUSEX()
                    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
                    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                        return int(stat.ullTotalPhys) / (1024**3)
                except Exception:
                    pass

                # Hidden subprocess fallback in case ctypes fails
                sp_kwargs = getattr(self.os_doc, 'get_subprocess_kwargs', lambda: {})() if hasattr(self, 'os_doc') else {}
                if not sp_kwargs and os.name == 'nt':
                    sp_kwargs = {
                        "creationflags": getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000),
                        "startupinfo": subprocess.STARTUPINFO()
                    }
                    sp_kwargs["startupinfo"].dwFlags |= getattr(subprocess, 'STARTF_USESHOWWINDOW', 1)
                    sp_kwargs["startupinfo"].wShowWindow = getattr(subprocess, 'SW_HIDE', 0)
                res = subprocess.run(["wmic", "computersystem", "get", "TotalPhysicalMemory"], capture_output=True, text=True, **sp_kwargs)
                lines = res.stdout.strip().split('\n')
                if len(lines) > 1:
                    return int(lines[1].strip()) / (1024**3)
            elif platform.system() == "Linux":
                with open('/proc/meminfo', 'r') as f:
                    for line in f:
                        if line.startswith('MemTotal:'):
                            return int(line.split()[1]) / (1024**2)
        except Exception:
            pass
        return 8.0 # fallback

    def _get_optimal_compute_type(self, device="cpu"):
        """
        3-LEVEL SMART COMPUTE DETECTION:
          CPU (any):         → int8   (safest, universal)
          GPU cc < 7.0:      → int8_float32  (Pascal/Maxwell: GTX 9xx/10xx)
          GPU cc >= 7.0:     → int8_float16  (Volta/Turing/Ampere+: RTX 2xxx+)

        NOTE: This is only called when ai_compute_type == 'Auto'.
        If the user explicitly sets float16 or float32, that value is used
        directly without calling this function.
        """
        if device != "cuda":
            return "int8"
        try:
            result = subprocess.run(
                ['nvidia-smi', '--query-gpu=compute_cap', '--format=csv,noheader'],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                **self.os_doc.get_subprocess_kwargs()
            )
            if result.returncode != 0:
                log_info(f"[ComputeDetect] nvidia-smi failed (exit code {result.returncode}); falling back to int8")
                return "int8"
            output = result.stdout.strip()
            if not output:
                return "int8_float32"  # fallback for GPU with unknown cap

            first_gpu_cap = output.split('\n')[0].strip()
            m = re.match(r'^(\d+)\.(\d+)$', first_gpu_cap)
            if m:
                major = int(m.group(1))
                if major >= 7:
                    return "int8_float16"   # RTX 2000+ (Volta/Turing/Ampere/Ada)
                else:
                    return "int8_float32"   # GTX 900/1000 (Maxwell/Pascal)
            return "int8_float32"
        except (FileNotFoundError, ValueError, Exception) as e:
            log_info(f"[ComputeDetect] nvidia-smi failed ({e}); falling back to int8")
            return "int8"

    def is_cuda_functional(self) -> tuple:
        """
        Validates whether CUDA runtime, driver, and ctranslate2 can actually initialize on GPU.
        Checks for driver incompatibility (e.g. driver < 525 for CUDA 12) or hardware errors.
        Returns: (usable: bool, reason: str)
        """
        if self.os_doc.is_mac:
            return False, "macOS does not support CUDA"

        python_exe = self._get_python_executable()
        env = os.environ.copy()
        if self.os_doc.is_win:
            cuda_bins = self.os_doc.setup_cuda_dll_paths()
            if cuda_bins:
                env["PATH"] = os.pathsep.join(cuda_bins) + os.pathsep + env.get("PATH", "")
        elif self.os_doc.is_linux:
            nvidia_base = os.path.join(self.libs_dir, "nvidia")
            if os.path.exists(nvidia_base):
                nvidia_libs_paths = []
                for root, dirs, files in os.walk(nvidia_base):
                    if 'lib' in dirs:
                        lib_path = os.path.abspath(os.path.join(root, 'lib'))
                        if lib_path not in nvidia_libs_paths:
                            nvidia_libs_paths.append(lib_path)
                if nvidia_libs_paths:
                    cur_ld = env.get("LD_LIBRARY_PATH", "")
                    env["LD_LIBRARY_PATH"] = ":".join(nvidia_libs_paths) + ((":" + cur_ld) if cur_ld else "")

        safe_libs_dir = self.os_doc.get_short_path(self.libs_dir) if (hasattr(self, 'os_doc') and hasattr(self, 'libs_dir') and self.libs_dir) else ""
        cuda_preinit = self._get_cuda_preinit_code("cuda")

        probe_script = f"""
import sys, os
libs_dir = {repr(safe_libs_dir)}
if libs_dir and os.path.exists(libs_dir) and libs_dir not in sys.path:
    sys.path.insert(0, libs_dir)

{cuda_preinit}

try:
    import ctranslate2
    cnt = ctranslate2.get_cuda_device_count()
    if cnt <= 0:
        print('NO_CUDA_DEVICES')
        sys.exit(2)
    types = ctranslate2.get_supported_compute_types('cuda')
    if not types:
        print('NO_COMPUTE_TYPES')
        sys.exit(3)
    if sys.platform.startswith('win'):
        import ctypes
        loaded = False
        for dll_name in ['cublas64_12.dll', 'cublas64_11.dll']:
            try:
                ctypes.CDLL(dll_name)
                loaded = True
                break
            except Exception:
                pass
        if not loaded:
            print('CUBLAS_MISSING: Library cublas64_12.dll or cublas64_11.dll is not found or cannot be loaded')
            sys.exit(4)
    elif sys.platform.startswith('linux'):
        import ctypes
        loaded = False
        for so_name in ['libcublas.so.12', 'libcublas.so.11', 'libcublas.so']:
            try:
                ctypes.CDLL(so_name)
                loaded = True
                break
            except Exception:
                pass
        if not loaded:
            print('CUBLAS_MISSING: Library libcublas.so.12 or libcublas.so.11 is not found or cannot be loaded')
            sys.exit(4)
    print('CUDA_OK')
    sys.exit(0)
except Exception as e:
    print(f'CUDA_INIT_ERROR: {{e}}')
    sys.exit(1)
"""

        try:
            kwargs = {}
            if hasattr(self.os_doc, 'get_subprocess_kwargs'):
                kwargs = self.os_doc.get_subprocess_kwargs()
            if not kwargs and os.name == 'nt':
                kwargs = {
                    "creationflags": getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000),
                    "startupinfo": subprocess.STARTUPINFO()
                }
                kwargs["startupinfo"].dwFlags |= getattr(subprocess, 'STARTF_USESHOWWINDOW', 1)
                kwargs["startupinfo"].wShowWindow = getattr(subprocess, 'SW_HIDE', 0)
            res = subprocess.run(
                [python_exe, "-c", probe_script],
                capture_output=True, text=True, timeout=10,
                env=env,
                **kwargs
            )
            out = res.stdout.strip()
            if res.returncode == 0 and "CUDA_OK" in out:
                return True, ""
            err_line = out if out else (res.stderr.strip() or f"exit code {res.returncode}")
            return False, err_line
        except Exception as exc:
            return False, str(exc)

    def verify_hardware_compute(self, device_pref: str, compute_pref: str) -> bool:
        """
        Stage 6A v2: Validates that the chosen compute type is actually supported
        by the hardware, using ctranslate2 directly (no model load needed).
        Returns True if supported or if compute_pref is 'auto' (skips validation).
        """
        if compute_pref.lower() == "auto":
            return True

        # Determine the real target device
        if device_pref.lower() in ("gpu", "auto") and self.os_doc.has_nvidia_support():
            target_device = "cuda"
        else:
            target_device = "cpu"

        probe_script = (
            f"import ctranslate2; "
            f"types = list(ctranslate2.get_supported_compute_types('{target_device}')); "
            f"print(types)"
        )

        try:
            python_exe = self.os_doc.get_venv_python_path()
            env = os.environ.copy()
            if target_device == "cuda" and self.os_doc.is_win:
                cuda_bins = self.os_doc.setup_cuda_dll_paths()
                if cuda_bins:
                    env["PATH"] = os.pathsep.join(cuda_bins) + os.pathsep + env.get("PATH", "")
            kwargs = {}
            if hasattr(self.os_doc, 'get_subprocess_kwargs'):
                kwargs = self.os_doc.get_subprocess_kwargs()
            if not kwargs and os.name == 'nt':
                kwargs = {
                    "creationflags": getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000),
                    "startupinfo": subprocess.STARTUPINFO()
                }
                kwargs["startupinfo"].dwFlags |= getattr(subprocess, 'STARTF_USESHOWWINDOW', 1)
                kwargs["startupinfo"].wShowWindow = getattr(subprocess, 'SW_HIDE', 0)
            result = subprocess.run(
                [python_exe, "-c", probe_script],
                capture_output=True, text=True, timeout=15,
                env=env,
                **kwargs,
            )
            log_info(f"[VerifyCompute] target={target_device} probe stdout: {result.stdout.strip()}")
            return compute_pref in result.stdout
        except Exception as exc:
            log_info(f"[VerifyCompute] Probe failed ({exc}); defaulting to supported=True")
            return True  # Don't block the user if the probe itself errors

    def _get_python_executable(self):
        return self.os_doc.get_venv_python_path()

    def download_whisper_model_interactive(self, model_name, progress_callback=None, status_callback=None, use_mlx=False):
        log_info(f"Starting interactive download for {'MLX' if use_mlx else 'Faster-Whisper'} model: {model_name}")
        if model_name == "large": model_name = "large-v3"
        safe_models_dir = self.os_doc.get_short_path(self.models_dir)
        safe_libs_dir = self.os_doc.get_short_path(self.libs_dir)
        if use_mlx:
            mlx_repo = MLX_MODEL_REPOS.get(model_name, MLX_MODEL_REPOS["large-v3"])
            dl_code = (f'from huggingface_hub import snapshot_download\n'
                       f'    print("Downloading {mlx_repo}...")\n'
                       f'    snapshot_download({mlx_repo!r}, cache_dir={safe_models_dir!r})')
        else:
            dl_code = (f'from faster_whisper import download_model\n'
                       f'    print("Downloading {model_name}...")\n'
                       f'    download_model("{model_name}", cache_dir={safe_models_dir!r})')

        script_content = f"""# -*- coding: utf-8 -*-
import sys
import os
import re
import traceback

if sys.platform == 'win32':
    try:
        if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("veritus.badwords.editor.v4")
    except Exception:
        pass

# Force tqdm to render progress bar even if not in terminal
class FakeTTY:
    def __init__(self, stream):
        self.stream = stream
    def __getattr__(self, attr):
        if self.stream is not None:
            return getattr(self.stream, attr)
        return lambda *args, **kwargs: None
    def isatty(self):
        return True
    def write(self, *args, **kwargs):
        if self.stream is not None:
            self.stream.write(*args, **kwargs)
            self.stream.flush()

if sys.stderr is not None:
    sys.stderr = FakeTTY(sys.stderr)
if sys.stdout is not None:
    sys.stdout = FakeTTY(sys.stdout)
os.environ["PYTHONUNBUFFERED"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUTF8"] = "1"
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "0"
os.environ["TQDM_DISABLE"] = "0"

# SUPPRESS HF WARNINGS
os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"  # Fix for Windows Non-Admin/Non-DevMode

# FORCE CACHE DIR (Inside python script)
os.environ["HF_HOME"] = {repr(safe_models_dir)}
os.environ["XDG_CACHE_HOME"] = {repr(safe_models_dir)}
os.environ["OMP_NUM_THREADS"] = "2"
os.environ["OMP_WAIT_POLICY"] = "PASSIVE"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
os.environ["MKL_NUM_THREADS"] = "2"
os.environ["NUMEXPR_NUM_THREADS"] = "2"
os.environ["VECLIB_MAXIMUM_THREADS"] = "2"
libs_dir = {repr(safe_libs_dir)}
if os.path.exists(libs_dir) and libs_dir not in sys.path:
    sys.path.insert(0, libs_dir)

{_HF_WIN_NO_SYMLINK_SNIPPET}

try:
    print("DL-START: Target dir " + {repr(safe_models_dir)})
    {dl_code}
    print("Download Complete.")
except Exception as e:
    print(f"Error: {{e}}")
    traceback.print_exc()
    sys.exit(1)
"""
        self.last_download_error = ""
        self.last_download_error_kind = None
        runner_path = os.path.join(self.os_doc.get_temp_folder(), "fw_downloader.py")
        with open(runner_path, "w", encoding="utf-8") as f:
            f.write(script_content)

        python_exec = self._get_python_executable()
        safe_python_exec = self.os_doc.get_short_path(python_exec)
        safe_runner_path = self.os_doc.get_short_path(runner_path)
        cmd = [safe_python_exec, safe_runner_path]
        env = os.environ.copy()
        env["HF_HOME"] = safe_models_dir
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["KMP_DUPLICATE_LIB_OK"] = "TRUE"
        env["OMP_WAIT_POLICY"] = "PASSIVE"
        
        try:
            # Disable tqdm in huggingface_hub so it doesn't pollute stdout with \r
            env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
            
            process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True,
                env=env, **self.os_doc.get_subprocess_kwargs()
            )
            
            if status_callback:
                status_callback(self.txt("status_downloading_model"))
            if progress_callback:
                progress_callback(-1)

            captured_lines = []
            for line in process.stdout:
                line_s = line.strip()
                if line_s:
                    log_info(f"[FW-DL] {line_s}")
                    captured_lines.append(line_s)
                    if status_callback and ("downloading" in line_s.lower() or "dl-start" in line_s.lower()):
                        status_callback(self.txt("status_downloading_model"))

            process.wait()
            if process.returncode == 0:
                log_info(f"Model {model_name} ready.")
                return True
            else:
                detail, kind = self._classify_download_failure(captured_lines, process.returncode)
                self.last_download_error = detail
                self.last_download_error_kind = kind
                log_error(f"Model download failed (return code {process.returncode}, kind={kind}): {detail}")
                return False
        except Exception as e:
            self.last_download_error = str(e)
            self.last_download_error_kind = "technical"
            log_error(f"Download execution failed: {e}")
            return False
        finally:
            if os.path.exists(runner_path):
                try: os.remove(runner_path)
                except Exception as e:
                    log_error(f"download_whisper_model_interactive: cleanup failed: {e}")

    @staticmethod
    def _classify_download_failure(captured_lines, return_code: int):
        """Distinguishes offline/firewall errors from local OS/permission/code bugs."""
        err_lines = [l for l in captured_lines if l.startswith("Error:") or "Error" in l or "Exception" in l]
        detail = err_lines[-1] if err_lines else (captured_lines[-1] if captured_lines else f"Exit code {return_code}")
        full_lower = "\n".join(captured_lines).lower()
        tech_markers = (
            "winerror 1314", "symlink", "privilege", "modulenotfounderror",
            "importerror", "syntaxerror", "typeerror", "attributeerror",
            "memoryerror", "no space left", "errno 28", "access is denied",
            "winerror 5", "permissionerror",
        )
        if any(m in full_lower for m in tech_markers):
            return detail, "technical"
        net_markers = (
            "connectionerror", "connecttimeout", "readtimeout", "timed out",
            "name resolution", "getaddrinfo", "nodename nor servname",
            "network is unreachable", "temporary failure in name resolution",
            "localentrynotfounderror", "offline", "max retries exceeded",
            "ssl", "certifi", "certificate", "proxy", "remote end closed",
            "httperror", "403", "429", "502", "503", "504",
        )
        if any(m in full_lower for m in net_markers):
            return detail, "network"
        return detail, "technical"

    def check_model_exists(self, model_name, use_mlx=False):
        folder_name = self.model_cache_folder(model_name, use_mlx)
        search_dirs = [self.models_dir]
        if not use_mlx:
            try:
                from engine.experimental_asr import get_extra_whisper_model_dirs
                search_dirs = get_extra_whisper_model_dirs(self.models_dir)
            except Exception:
                pass
        for base_dir in search_dirs:
            model_folder = os.path.join(base_dir, folder_name)
            snapshots_dir = os.path.join(model_folder, "snapshots")
            if not os.path.isdir(snapshots_dir):
                continue
            for rev in os.listdir(snapshots_dir):
                rev_dir = os.path.join(snapshots_dir, rev)
                if not os.path.isdir(rev_dir):
                    continue
                try:
                    files = set(os.listdir(rev_dir))
                except Exception:
                    continue
                if use_mlx:
                    has_cfg = "config.json" in files
                    has_weights = any(f.endswith((".safetensors", ".npz")) for f in files)
                    if has_cfg and has_weights:
                        return True
                else:
                    model_bin = os.path.join(rev_dir, "model.bin")
                    cfg_json = os.path.join(rev_dir, "config.json")
                    if os.path.isfile(model_bin) and os.path.getsize(model_bin) > 0 and os.path.isfile(cfg_json):
                        return True
        return False

    # ── Apple Silicon GPU engine (mlx-whisper) ───────────────────────────────

    def mlx_available(self) -> bool:
        """True on Apple Silicon (native, not Rosetta) when mlx + mlx-whisper are installed in libs."""
        if not self.os_doc.is_mac or platform.machine() != "arm64":
            return False
        try:
            import importlib.util
            if importlib.util.find_spec("mlx_whisper") is not None and importlib.util.find_spec("mlx") is not None:
                return True
        except Exception:
            pass
        return all(os.path.isdir(os.path.join(self.libs_dir, pkg)) for pkg in ("mlx", "mlx_whisper"))

    def use_mlx_for(self, device_mode) -> bool:
        """GPU on a Mac means the MLX engine (CUDA doesn't exist there). Falls back to CPU if missing."""
        return "GPU" in str(device_mode).upper() and self.mlx_available()

    def model_cache_folder(self, model_name, use_mlx=False) -> str:
        """Hugging Face cache folder name of a model inside models_dir."""
        if model_name == "large":
            model_name = "large-v3"
        if use_mlx:
            return "models--" + MLX_MODEL_REPOS.get(model_name, MLX_MODEL_REPOS["large-v3"]).replace("/", "--")
        if model_name in ("turbo", "large-v3-turbo"):
            return "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo"
        try:
            from faster_whisper.utils import _MODELS
            if model_name in _MODELS:
                return "models--" + _MODELS[model_name].replace("/", "--")
        except Exception:
            pass
        return f"models--Systran--faster-whisper-{model_name}"

    def _get_mlx_runner_code(self, audio_path, model, lang, initial_prompt_str, islands, json_output_path, prefs) -> str:
        """
        Runner script for the Apple Silicon GPU engine (mlx-whisper).
        Speaks the same protocol as the chunked faster-whisper runner ("[Chunked] Island",
        CHUNK_PROGRESS, CHUNK_STREAM, FW_ERROR, final JSON) so run_whisper() and the GUI don't
        change. Transcribes the same sound-island clusters with the same verbatim prompt.
        mlx-whisper decodes greedily: beam_size/patience/penalties don't apply.
        """
        repo = MLX_MODEL_REPOS.get(model, MLX_MODEL_REPOS["large-v3"])
        clusters = cluster_sound_islands(islands) if islands else None
        return f"""
import sys, os, json, time

os.environ["PATH"] = {repr(self.os_doc.bin_dir)} + os.pathsep + os.environ.get("PATH", "")  # mlx-whisper decodes audio with ffmpeg
os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HOME"] = {repr(self.models_dir)}
libs_dir = {repr(self.libs_dir)}
if os.path.exists(libs_dir) and libs_dir not in sys.path:
    sys.path.insert(0, libs_dir)

try:
    from huggingface_hub import snapshot_download
    import mlx_whisper
    from mlx_whisper.audio import load_audio, SAMPLE_RATE

    print("[Chunked] Loading MLX model {repo} on Apple GPU...", flush=True)
    model_path = snapshot_download({repr(repo)}, cache_dir={repr(self.models_dir)})
    audio = load_audio({repr(audio_path)})
    total_dur = audio.shape[0] / SAMPLE_RATE
    ISLANDS = {repr(clusters)} or [(0.0, total_dur)]
    total_chunks = len(ISLANDS)
    total_audio = sum(e - s for s, e in ISLANDS) or 1.0
    print(f"[Chunked] {{total_chunks}} islands to process.", flush=True)

    output_segments, done_audio = [], 0.0
    for idx, (start_t, end_t) in enumerate(ISLANDS):
        chunk = audio[int(start_t * SAMPLE_RATE):int(end_t * SAMPLE_RATE)]
        segs = []
        if chunk.shape[0] > 0:
            print(f"[Chunked] Island {{idx+1}}/{{total_chunks}}: {{start_t:.2f}}s—{{end_t:.2f}}s", flush=True)
            result = mlx_whisper.transcribe(
                chunk,
                path_or_hf_repo=model_path,
                language={repr(lang) if lang != "Auto" else "None"},
                initial_prompt={repr(initial_prompt_str)} or None,
                condition_on_previous_text={repr(prefs.get('ai_condition_on_prev', False))},
                temperature={repr(prefs.get('ai_temperature', 0.0))},
                no_speech_threshold={repr(prefs.get('ai_no_speech_threshold', 0.6))},
                logprob_threshold={repr(prefs.get('ai_logprob_threshold', -1.0))},
                compression_ratio_threshold={repr(prefs.get('ai_compression_ratio_threshold', 2.4))},
                word_timestamps=True,
                verbose=None,
            )
            for seg in result.get("segments", []):
                segs.append({{
                    "start": seg["start"] + start_t,
                    "end":   seg["end"] + start_t,
                    "text":  seg["text"],
                    "words": [{{"word": w["word"], "start": w["start"] + start_t, "end": w["end"] + start_t,
                                "probability": w.get("probability", 1.0)}} for w in seg.get("words", [])],
                }})
        output_segments.extend(segs)
        done_audio += end_t - start_t
        pct = int(done_audio / total_audio * 100)
        print(f"CHUNK_PROGRESS: {{pct}}", flush=True)
        payload = {{"idx": idx, "total": total_chunks, "start": start_t, "end": end_t, "segments": segs, "percent": pct}}
        print(f"CHUNK_STREAM: {{json.dumps(payload)}}", flush=True)

    with open({repr(json_output_path)}, "w", encoding="utf-8") as f:
        json.dump({{"segments": output_segments, "language": {repr(lang)}}}, f)
    print("Transcription Done.")
except Exception as e:
    print(f"FW_ERROR: {{e}}")
    import traceback; traceback.print_exc()
    sys.exit(1)
"""

    def _get_av_compat_code(self) -> str:
        """
        Standalone snippet injected into faster-whisper runner scripts.
        PyAV 19 removed the `metadata_errors` kwarg from av.open(), but faster-whisper
        (<= 1.2.1) still passes it in decode_audio(). Installers pin av<19; this shim keeps
        existing installs that already pulled av 19 working until they are updated.
        """
        return '''
# --- PyAV 19+ compatibility (faster-whisper passes removed `metadata_errors` kwarg) ---
try:
    import av as _av
    _av_open_orig = _av.open
    def _av_open_compat(*args, **kwargs):
        try:
            return _av_open_orig(*args, **kwargs)
        except TypeError:
            if "metadata_errors" not in kwargs:
                raise
            kwargs.pop("metadata_errors")
            return _av_open_orig(*args, **kwargs)
    _av.open = _av_open_compat
except Exception:
    pass
'''

    def _get_cuda_preinit_code(self, fw_device: str = "cuda") -> str:
        """
        Standalone pre-init script snippet injected into faster-whisper runner scripts.
        On Windows, discovers nvidia-cublas/cudnn/cuda_nvrtc bin folders, adds them via
        os.add_dll_directory, and prepends to PATH.
        CRITICAL: ONLY injected if fw_device == 'cuda'!
        In CPU mode, CUDA DLLs must NEVER be injected or loaded, preventing SEH 0xC0000005 crashes.
        """
        if fw_device != "cuda":
            return ""
        safe_libs_dir = self.os_doc.get_short_path(self.libs_dir) if (hasattr(self, 'os_doc') and hasattr(self, 'libs_dir') and self.libs_dir) else ""
        return f'''
# --- NVIDIA CUDA / cuBLAS / cuDNN Dynamic DLL Injection ---
import sys, os
if sys.platform.startswith("win"):
    _cuda_dirs = []
    _sp_candidates = [
        {repr(safe_libs_dir)},
        os.path.join(os.path.dirname(sys.executable), "Lib", "site-packages"),
        os.path.join(os.path.dirname(os.path.dirname(sys.executable)), "Lib", "site-packages"),
    ] + [p for p in sys.path if p]
    for _sp in _sp_candidates:
        if not _sp or not os.path.isdir(_sp):
            continue
        _nv = os.path.join(_sp, "nvidia")
        if os.path.isdir(_nv):
            for _sub in ["cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"]:
                _b = os.path.join(_nv, _sub, "bin")
                if os.path.isdir(_b) and _b not in _cuda_dirs:
                    _cuda_dirs.append(os.path.abspath(_b))
        _t_lib = os.path.join(_sp, "torch", "lib")
        if os.path.isdir(_t_lib) and _t_lib not in _cuda_dirs:
            _cuda_dirs.append(os.path.abspath(_t_lib))
        _b_cand = os.path.join(_sp, "bin")
        if os.path.isdir(_b_cand) and _b_cand not in _cuda_dirs:
            _cuda_dirs.append(os.path.abspath(_b_cand))
    if _cuda_dirs:
        os.environ["PATH"] = os.pathsep.join(_cuda_dirs) + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            for _d in _cuda_dirs:
                try:
                    os.add_dll_directory(_d)
                except Exception:
                    pass
elif sys.platform.startswith("linux"):
    _sp_candidates = [{repr(safe_libs_dir)}] + [p for p in sys.path if p]
    _so_dirs = []
    for _sp in _sp_candidates:
        if not _sp or not os.path.isdir(_sp):
            continue
        _nv = os.path.join(_sp, "nvidia")
        if os.path.isdir(_nv):
            for _root, _dirs, _files in os.walk(_nv):
                if "lib" in _dirs:
                    _p = os.path.abspath(os.path.join(_root, "lib"))
                    if _p not in _so_dirs:
                        _so_dirs.append(_p)
    if _so_dirs:
        _cur = os.environ.get("LD_LIBRARY_PATH", "")
        os.environ["LD_LIBRARY_PATH"] = ":".join(_so_dirs) + ((":" + _cur) if _cur else "")
'''

    def run_whisper(self, audio_path, model, lang, verbatim, device_mode, compute_type,
                    filler_words_list=None, initial_prompt=None, progress_callback=None,
                    islands=None, chunk_callback=None, exp_engine_id="og_legacy",
                    hotwords_str=""):
        """
        Modified v11.0: Uses stable-ts (stable_whisper) with faster-whisper backend.
        FIXED v11.2: Injects portable bin path to OS PATH for sub-dependencies.
        UPDATED v12.1: Replaced subprocess.run with Popen for real-time output streaming.
        STAGE 9: Enabled VAD filter (min_silence_duration_ms=400) + no_repeat_ngram_size=0 to kill hallucination loops.
        STAGE 6A: initial_prompt injected via repr() for safe quoting in generated script.
        UPDATED v13.0: initial_prompt is now per-language aware via config.get_whisper_prompt_for_lang().
        UPDATED v14.0: True In-Memory Chunking via islands list (NumPy slicing, zero disk I/O).
        """
        unique_name = os.path.splitext(os.path.basename(audio_path))[0]
        output_dir = self.os_doc.get_temp_folder()
        json_output_path = os.path.join(output_dir, unique_name + ".json")
        runner_script_path = os.path.join(output_dir, f"fw_runner_{unique_name}.py")

        if model == "large": model = "large-v3"
        effective_models_dir = self.models_dir
        try:
            from engine.experimental_asr import find_whisper_models_dir
            effective_models_dir = find_whisper_models_dir(
                self.model_cache_folder(model, False), self.models_dir
            )
        except Exception:
            pass

        safe_audio_path = self.os_doc.get_short_path(audio_path)
        safe_models_dir = self.os_doc.get_short_path(effective_models_dir)
        safe_libs_dir = self.os_doc.get_short_path(self.libs_dir)
        safe_bin_dir = self.os_doc.get_short_path(self.os_doc.bin_dir)
        safe_output_dir = self.os_doc.get_short_path(output_dir)
        safe_json_path = os.path.join(safe_output_dir, unique_name + ".json")

        # macOS never supports CUDA; force CPU on Darwin even if settings contain 'GPU'
        fw_device = "cuda" if "GPU" in device_mode and not self.os_doc.is_mac else "cpu"

        # Validate CUDA availability before launching runner to avoid crashes on incompatible drivers/GPUs
        if fw_device == "cuda":
            cuda_usable, cuda_reason = self.is_cuda_functional()
            if not cuda_usable:
                log_warn(f"[CUDA Fallback] CUDA runtime cannot initialize ({cuda_reason}). Automatically falling back to CPU mode.")
                if progress_callback:
                    try: progress_callback(-1)
                    except Exception: pass
                return self.run_whisper(
                    audio_path, model, lang, verbatim, "CPU", "int8",
                    filler_words_list=filler_words_list,
                    initial_prompt=initial_prompt,
                    progress_callback=progress_callback,
                    islands=islands,
                    chunk_callback=chunk_callback,
                    exp_engine_id=exp_engine_id,
                    hotwords_str=hotwords_str,
                )
        
        prefs = self.os_doc.get_all_prefs()

        initial_prompt_str = ""
        if verbatim:
            # Stage 6A: Use user's custom initial prompt if set, else fall back to DEFAULT_WHISPER_PROMPT
            base_prompt = initial_prompt if initial_prompt else config.DEFAULT_WHISPER_PROMPT
            initial_prompt_str = base_prompt

        kwargs_str = ""
        if prefs.get('ai_length_penalty', 1.0) != 1.0:
            kwargs_str += f", length_penalty={repr(prefs.get('ai_length_penalty', 1.0))}"
        if prefs.get('ai_repetition_penalty', 1.0) != 1.0:
            kwargs_str += f", repetition_penalty={repr(prefs.get('ai_repetition_penalty', 1.0))}"

        # Cross-platform CPU & GPU Threading Optimization:
        # Handles Apple Silicon P-cores vs E-cores (M1-M5), Intel Macs, Linux, and Windows.
        threading_info = self.os_doc.get_optimal_whisper_threading(device=fw_device)
        optimal_cpu_threads = threading_info["env_threads"]
        model_cpu_threads = threading_info["cpu_threads"]
        worker_cnt = threading_info["workers"]
        log_info(f"[WhisperThreading] {threading_info['reason']}")

        env = os.environ.copy()
        env["HF_HOME"] = safe_models_dir
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["KMP_DUPLICATE_LIB_OK"] = "TRUE"
        env["OMP_WAIT_POLICY"] = "PASSIVE"
        env["OMP_NUM_THREADS"] = str(optimal_cpu_threads)
        env["MKL_NUM_THREADS"] = str(optimal_cpu_threads)
        env["OPENBLAS_NUM_THREADS"] = str(optimal_cpu_threads)
        env["NUMEXPR_NUM_THREADS"] = str(optimal_cpu_threads)
        if self.os_doc.is_mac:
            env["VECLIB_MAXIMUM_THREADS"] = str(optimal_cpu_threads)
        
        if fw_device == "cuda":
            if self.os_doc.is_win:
                cuda_bins = self.os_doc.setup_cuda_dll_paths()
                if cuda_bins:
                    env["PATH"] = os.pathsep.join(cuda_bins) + os.pathsep + env.get("PATH", "")
            elif self.os_doc.is_linux:
                nvidia_libs_paths = []
                nvidia_base = os.path.join(safe_libs_dir, "nvidia")
                if os.path.exists(nvidia_base):
                    log_info(f"Scanning for NVIDIA libs in: {nvidia_base}")
                    for root, dirs, files in os.walk(nvidia_base):
                        if 'lib' in dirs:
                            lib_path = os.path.abspath(os.path.join(root, 'lib'))
                            if lib_path not in nvidia_libs_paths:
                                nvidia_libs_paths.append(lib_path)
                if nvidia_libs_paths:
                    current_ld = env.get("LD_LIBRARY_PATH", "")
                    new_ld_paths = ":".join(nvidia_libs_paths)
                    env["LD_LIBRARY_PATH"] = f"{new_ld_paths}:{current_ld}"

        # ── Chunked mode: in-memory NumPy slicing ────────────────────────────
        use_chunking = islands is not None and len(islands) > 1
        use_exp_runner = False
        try:
            from engine.experimental_asr import (
                is_experimental_engine,
                build_experimental_runner_script,
                get_wav2vec2_onnx_dirs,
            )
            use_exp_runner = is_experimental_engine(exp_engine_id)
        except Exception:
            use_exp_runner = False

        if self.use_mlx_for(device_mode):
            log_info(f"[MLX] Apple Silicon GPU engine: {MLX_MODEL_REPOS.get(model, MLX_MODEL_REPOS['large-v3'])}, "
                     f"{len(islands) if islands else 0} sound islands.")
            script_content = self._get_mlx_runner_code(audio_path, model, lang, initial_prompt_str,
                                                       islands, json_output_path, prefs)
        elif use_exp_runner:
            log_info(f"[ExpLab] Launching experimental engine runner: {exp_engine_id} (model={model}, device={fw_device}, compute={compute_type}).")
            src_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
            script_content = build_experimental_runner_script(
                engine_id=exp_engine_id,
                safe_audio_path=safe_audio_path,
                safe_json_path=safe_json_path,
                safe_models_dir=safe_models_dir,
                safe_libs_dir=safe_libs_dir,
                safe_bin_dir=safe_bin_dir,
                src_dir=src_root,
                model_size=model,
                lang=lang,
                fw_device=fw_device,
                compute_type=compute_type,
                initial_prompt_str=initial_prompt_str,
                hotwords_str=hotwords_str or "",
                optimal_cpu_threads=optimal_cpu_threads,
                model_cpu_threads=model_cpu_threads,
                worker_cnt=worker_cnt,
                is_mac=self.os_doc.is_mac,
                cuda_preinit_code=self._get_cuda_preinit_code(fw_device),
                av_compat_code=self._get_av_compat_code(),
                hf_win_snippet=_HF_WIN_NO_SYMLINK_SNIPPET,
                onnx_dirs=get_wav2vec2_onnx_dirs(self.models_dir),
            )
        elif use_chunking:
            log_info(f"[Chunked] {len(islands)} sound islands → in-memory NumPy slicing.")
            script_content = f"""# -*- coding: utf-8 -*-
import sys, os, json, time
import numpy as np

if sys.platform == 'win32':
    try:
        if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("veritus.badwords.editor.v4")
    except Exception:
        pass

os.environ["PATH"] = {repr(safe_bin_dir)} + os.pathsep + os.environ.get("PATH", "")
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUTF8"] = "1"
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
os.environ["OMP_WAIT_POLICY"] = "PASSIVE"
os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HOME"] = {repr(safe_models_dir)}
os.environ["OMP_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["MKL_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["OPENBLAS_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["NUMEXPR_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
{f'os.environ["VECLIB_MAXIMUM_THREADS"] = {repr(str(optimal_cpu_threads))}' if self.os_doc.is_mac else ""}
libs_dir = {repr(safe_libs_dir)}
if os.path.exists(libs_dir) and libs_dir not in sys.path:
    sys.path.insert(0, libs_dir)

{self._get_cuda_preinit_code(fw_device)}
{self._get_av_compat_code()}
{_HF_WIN_NO_SYMLINK_SNIPPET}

try:
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    
    RAW_ISLANDS = {repr(islands)}
    MAX_CLUSTER_DUR = 22.0
    MIN_CLUSTER_DUR = 8.0
    MIN_SAFE_GAP = 0.5
    ISLANDS = []
    
    if RAW_ISLANDS:
        i = 0
        while i < len(RAW_ISLANDS):
            c_start = RAW_ISLANDS[i][0]
            
            J = []
            for j in range(i, len(RAW_ISLANDS)):
                if RAW_ISLANDS[j][1] - c_start <= MAX_CLUSTER_DUR:
                    J.append(j)
                else:
                    break
                    
            if not J:
                J = [i]
                
            if J[-1] == len(RAW_ISLANDS) - 1:
                best_j = J[-1]
            else:
                optimal = []
                safe = []
                for j in J:
                    gap = RAW_ISLANDS[j+1][0] - RAW_ISLANDS[j][1]
                    dur = RAW_ISLANDS[j][1] - c_start
                    if gap >= MIN_SAFE_GAP:
                        safe.append(j)
                        if dur >= MIN_CLUSTER_DUR:
                            optimal.append(j)
                            
                if optimal:
                    best_j = max(optimal, key=lambda j: RAW_ISLANDS[j+1][0] - RAW_ISLANDS[j][1])
                elif safe:
                    best_j = max(safe, key=lambda j: RAW_ISLANDS[j+1][0] - RAW_ISLANDS[j][1])
                else:
                    best_j = max(J, key=lambda j: RAW_ISLANDS[j+1][0] - RAW_ISLANDS[j][1])
                    
            c_end = RAW_ISLANDS[best_j][1]
            ISLANDS.append((c_start, c_end))
            i = best_j + 1
        
    import concurrent.futures
    import multiprocessing
    
    model_size     = {repr(model)}
    target_device  = {repr(fw_device)}
    target_compute = {repr(compute_type)}
    
    # Optimal CPU / GPU workers & threads computed by OSDoctor
    workers = {worker_cnt}
    cpu_threads_val = {model_cpu_threads}

    print(f"[Chunked] Loading model {{model_size}} on {{target_device}} ({{target_compute}}) with {{workers}} workers ({{cpu_threads_val}} threads each)...")
    model = WhisperModel(
        model_size, device=target_device, compute_type=target_compute,
        cpu_threads=cpu_threads_val, num_workers=workers,
        download_root={repr(safe_models_dir)}
    )
    print("[Chunked] Model loaded. Decoding audio array...")
    audio_array  = decode_audio({repr(safe_audio_path)}, sampling_rate=16000)
    total_chunks = len(ISLANDS)
    print(f"[Chunked] {{total_chunks}} islands to process.")
    print("[Chunked] Initializing transcription threads...", flush=True)
    
    results_dict = {{}}
    completed = 0
    import threading
    progress_lock = threading.Lock()
    chunk_progress = {{i: 0.0 for i in range(total_chunks)}}
    total_audio_duration = sum(e - s for s, e in ISLANDS) if total_chunks > 0 else 1.0
    stream_seq = [0]
    is_sequential = (workers == 1 or target_device != "cpu")
    
    def process_chunk(idx, start_t, end_t):
        s_idx = int(start_t * 16000)
        e_idx = int(end_t   * 16000)
        chunk_audio = audio_array[s_idx:e_idx]
        if len(chunk_audio) == 0:
            return idx, []
            
        print(f"[Chunked] Island {{idx+1}}/{{total_chunks}}: {{start_t:.2f}}s—{{end_t:.2f}}s")
        segments_gen, info = model.transcribe(
            chunk_audio,
            beam_size={repr(prefs.get('ai_beam_size', 1))},
            patience={repr(prefs.get('ai_patience', 1.0))},
            language={repr(lang) if lang != 'Auto' else 'None'},
            initial_prompt={repr(initial_prompt_str)},
            condition_on_previous_text={repr(prefs.get('ai_condition_on_prev', False))},
            vad_filter={repr(prefs.get('ai_vad_filter', False))},
            temperature={repr(prefs.get('ai_temperature', 0.0))},
            no_speech_threshold={repr(prefs.get('ai_no_speech_threshold', 0.6))},
            log_prob_threshold={repr(prefs.get('ai_logprob_threshold', -1.0))},
            compression_ratio_threshold={repr(prefs.get('ai_compression_ratio_threshold', 2.4))},
            no_repeat_ngram_size={repr(prefs.get('ai_no_repeat_ngram_size', 0))},
            word_timestamps=True{kwargs_str}
        )
        
        segs = []
        for seg in segments_gen:
            with progress_lock:
                chunk_progress[idx] = seg.end
                current_total = sum(chunk_progress.values())
                percent = int((current_total / total_audio_duration) * 100)
                print(f"CHUNK_PROGRESS: {{percent}}", flush=True)

            seg_obj = {{
                "start": seg.start + start_t,
                "end":   seg.end   + start_t,
                "text":  seg.text,
                "words": []
            }}
            if seg.words:
                for w in seg.words:
                    seg_obj["words"].append({{
                        "word":        w.word,
                        "start":       w.start + start_t,
                        "end":         w.end   + start_t,
                        "probability": getattr(w, 'probability', 1.0)
                    }})
            segs.append(seg_obj)

            if is_sequential:
                s_idx = stream_seq[0]
                stream_seq[0] += 1
                chunk_payload = {{
                    "idx": s_idx,
                    "total": -1,
                    "start": seg_obj["start"],
                    "end":   seg_obj["end"],
                    "segments": [seg_obj],
                    "percent": percent
                }}
                print(f"CHUNK_STREAM: {{json.dumps(chunk_payload)}}", flush=True)
        
        with progress_lock:
            chunk_progress[idx] = end_t - start_t
            current_total = sum(chunk_progress.values())
            percent = int((current_total / total_audio_duration) * 100)
            print(f"CHUNK_PROGRESS: {{percent}}", flush=True)
            
        return idx, segs

    # GPU processes sequentially (fastest due to zero threading overhead, yields 0:35)
    # CPU processes in parallel (scales with cores, yields 3:27 or better)
    if is_sequential:
        for i, (s, e) in enumerate(ISLANDS):
            c_idx, c_segs = process_chunk(i, s, e)
            results_dict[c_idx] = c_segs
            completed += 1
            print(f"CHUNK_PROGRESS: {{int((completed)/total_chunks*100)}}", flush=True)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {{executor.submit(process_chunk, i, s, e): i for i, (s, e) in enumerate(ISLANDS)}}
            ready_chunks = {{}}
            next_to_stream = 0
            for future in concurrent.futures.as_completed(futures):
                c_idx, c_segs = future.result()
                results_dict[c_idx] = c_segs
                ready_chunks[c_idx] = c_segs
                completed += 1
                pct = int((completed)/total_chunks*100)
                print(f"CHUNK_PROGRESS: {{pct}}", flush=True)
                while next_to_stream in ready_chunks:
                    st_s, st_e = ISLANDS[next_to_stream]
                    chunk_payload = {{
                        "idx": next_to_stream,
                        "total": total_chunks,
                        "start": st_s,
                        "end": st_e,
                        "segments": ready_chunks[next_to_stream],
                        "percent": pct
                    }}
                    print(f"CHUNK_STREAM: {{json.dumps(chunk_payload)}}", flush=True)
                    next_to_stream += 1

    # Assemble in order
    output_segments = []
    for i in range(total_chunks):
        if i in results_dict and results_dict[i]:
            output_segments.extend(results_dict[i])

    final_data = {{"segments": output_segments, "language": {repr(lang)}}}
    with open({repr(safe_json_path)}, "w", encoding="utf-8") as f:
        json.dump(final_data, f)
    print("Transcription Done.")
except Exception as e:
    print(f"FW_ERROR: {{e}}")
    import traceback; traceback.print_exc()
    sys.exit(1)
"""
        else:
            # ── Original single-file runner (unchanged) ──────────────────────
            script_content = f"""# -*- coding: utf-8 -*-
import sys
import os
import json
import time

if sys.platform == 'win32':
    try:
        if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("veritus.badwords.editor.v4")
    except Exception:
        pass

# FIXED v11.2: Force include portable bin in PATH for stable-ts subprocess calls
os.environ["PATH"] = {repr(safe_bin_dir)} + os.pathsep + os.environ.get("PATH", "")
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUTF8"] = "1"
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
os.environ["OMP_WAIT_POLICY"] = "PASSIVE"

os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HOME"] = {repr(safe_models_dir)}
os.environ["OMP_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["MKL_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["OPENBLAS_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["NUMEXPR_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
{f'os.environ["VECLIB_MAXIMUM_THREADS"] = {repr(str(optimal_cpu_threads))}' if self.os_doc.is_mac else ""}

libs_dir = {repr(safe_libs_dir)}
if os.path.exists(libs_dir) and libs_dir not in sys.path:
    sys.path.insert(0, libs_dir)

{self._get_cuda_preinit_code(fw_device)}
{self._get_av_compat_code()}
{_HF_WIN_NO_SYMLINK_SNIPPET}

try:
    # --- FASTER-WHISPER NATIVE INTEGRATION ---
    from faster_whisper import WhisperModel
    
    model_size = {repr(model)}
    target_device = {repr(fw_device)}
    target_compute = {repr(compute_type)}
    cpu_threads_cnt = {model_cpu_threads}
    num_workers_cnt = {worker_cnt}
    
    print(f"Loading Faster-Whisper: {{model_size}} on {{target_device}} ({{target_compute}}) with {{cpu_threads_cnt}} CPU threads ({{num_workers_cnt}} workers)...")
    
    model = WhisperModel(
        model_size, 
        device=target_device, 
        compute_type=target_compute, 
        cpu_threads=cpu_threads_cnt,
        num_workers=num_workers_cnt,
        download_root={repr(safe_models_dir)}
    )

    print("Model Loaded Successfully. Starting STABLE Transcription...")
    
    # Parameters for strict VERBATIM output (STAGE 9: Unchain for phrasal retakes)
    segments_gen, info = model.transcribe(
        {repr(safe_audio_path)}, 
        beam_size={repr(prefs.get('ai_beam_size', 1))},
        patience={repr(prefs.get('ai_patience', 1.0))},
        language={repr(lang) if lang != "Auto" else "None"},
        initial_prompt={repr(initial_prompt_str)},
        condition_on_previous_text={repr(prefs.get('ai_condition_on_prev', False))},
        vad_filter={repr(prefs.get('ai_vad_filter', False))},
        temperature={repr(prefs.get('ai_temperature', 0.0))},
        no_speech_threshold={repr(prefs.get('ai_no_speech_threshold', 0.6))},
        log_prob_threshold={repr(prefs.get('ai_logprob_threshold', -1.0))},
        compression_ratio_threshold={repr(prefs.get('ai_compression_ratio_threshold', 2.4))},
        no_repeat_ngram_size={repr(prefs.get('ai_no_repeat_ngram_size', 0))},
        word_timestamps=True{kwargs_str}
    )
    
    output_segments = []
    total_duration = info.duration
    
    # Iterate over faster-whisper segments generator
    for segment in segments_gen:
        # Calculate percentage based on segment end and total duration
        progress_percent = int((segment.end / total_duration) * 100) if total_duration > 0 else 0
        print(f"CHUNK_PROGRESS: {{progress_percent}}", flush=True)
        
        seg_obj = {{
            "start": segment.start,
            "end": segment.end,
            "text": segment.text,
            "words": []
        }}
        
        if segment.words:
            for w in segment.words:
                seg_obj["words"].append({{
                    "word": w.word,
                    "start": w.start,
                    "end": w.end,
                    "probability": getattr(w, 'probability', 1.0)
                }})
        
        output_segments.append(seg_obj)
        chunk_payload = {{
            "idx": len(output_segments) - 1,
            "total": -1,
            "start": segment.start,
            "end": segment.end,
            "segments": [seg_obj],
            "percent": progress_percent
        }}
        print(f"CHUNK_STREAM: {{json.dumps(chunk_payload)}}", flush=True)
        print(f"Segment processed: {{segment.start:.2f}}s")

    final_data = {{
        "segments": output_segments,
        "language": getattr(info, 'language', {repr(lang)})
    }}
    
    with open({repr(safe_json_path)}, "w", encoding="utf-8") as f:
        json.dump(final_data, f)
        
    print("Transcription Done.")

except Exception as e:
    print(f"FW_ERROR: {{e}}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
"""
        with open(runner_script_path, "w", encoding="utf-8") as f:
            f.write(script_content)

        python_exec = self._get_python_executable()
        safe_python_exec = self.os_doc.get_short_path(python_exec)
        safe_runner_path = self.os_doc.get_short_path(runner_script_path)
        cmd = [safe_python_exec, "-u", safe_runner_path]
        env["PYTHONUNBUFFERED"] = "1"
        
        log_info(f"Running Whisper Runner ({'MLX, Apple GPU' if self.use_mlx_for(device_mode) else 'Faster-Whisper'}). Script: {runner_script_path}")
        
        try:
            whisper_start = time.time()
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1,
                universal_newlines=True,
                env=env,
                **self.os_doc.get_subprocess_kwargs()
            )
            
            segments_count = 0
            # Lines that are filtered from [RUNNER] log but still parsed for progress signals
            spam_markers = [
                "Transcribe:", "Adjustment:", "Segment processed:",
                "CHUNK_PROGRESS:", "CHUNK_STREAM:", "[Chunked]",
                "Transcribing with faster-whisper",
                "Detected language:", "Detected Language:",
            ]
            for line in iter(process.stdout.readline, ''):
                if line.startswith("CHUNK_STREAM:"):
                    try:
                        raw_json = line[len("CHUNK_STREAM:"):].strip()
                        chunk_data = json.loads(raw_json)
                        if chunk_callback:
                            chunk_callback(chunk_data)
                    except Exception as e:
                        log_error(f"Failed parsing CHUNK_STREAM: {e}")
                    continue

                if any(marker in line for marker in spam_markers):
                    # Standard stable-ts % (only parse if not in chunked mode to prevent bouncing)
                    if not use_chunking:
                        match = re.search(r'Transcribe:\s*(\d+)%', line)
                        if match and progress_callback:
                            progress_callback(int(match.group(1)))
                    # Chunked mode % — checked unconditionally inside the filtered block
                    chunk_match = re.search(r'CHUNK_PROGRESS:\s*(\d+)', line)
                    if chunk_match and progress_callback:
                        progress_callback(int(chunk_match.group(1)))
                    if "Segment processed:" in line or "[Chunked] Island " in line:
                        segments_count += 1
                else:
                    line_stripped = line.strip()
                    if line_stripped:
                        log_info(f"[RUNNER] {line_stripped}")
            
            process.wait()
            whisper_sec = int(time.time() - whisper_start)
            w_mins = whisper_sec // 60
            w_secs = whisper_sec % 60
            log_info(f"[RUNNER] Transcription complete in {w_mins}:{w_secs:02d} min. Total chunks/segments processed: {segments_count}")
            
            if process.returncode != 0:
                log_error(f"Subprocess Failed. Return Code: {process.returncode}")
                if fw_device == "cuda":
                    log_warn("[CUDA Fallback] GPU runner process failed. Retrying transcription automatically in CPU mode...")
                    if progress_callback:
                        try: progress_callback(-1)
                        except Exception: pass
                    return self.run_whisper(
                        audio_path, model, lang, verbatim, "CPU", "int8",
                        filler_words_list=filler_words_list,
                        initial_prompt=initial_prompt,
                        progress_callback=progress_callback,
                        islands=islands,
                        chunk_callback=chunk_callback,
                    )
                return None
                
            json_target = safe_json_path if os.path.exists(safe_json_path) else json_output_path
            if os.path.exists(json_target):
                return json_target
            else:
                log_error("JSON output missing after execution.")
                return None
                
        except Exception as e:
            log_error(f"Exception in run_whisper: {e}")
            if fw_device == "cuda":
                log_warn("[CUDA Fallback] Exception during GPU execution. Retrying automatically in CPU mode...")
                if progress_callback:
                    try: progress_callback(-1)
                    except Exception: pass
                return self.run_whisper(
                    audio_path, model, lang, verbatim, "CPU", "int8",
                    filler_words_list=filler_words_list,
                    initial_prompt=initial_prompt,
                    progress_callback=progress_callback,
                    islands=islands,
                    chunk_callback=chunk_callback,
                )
            return None
        finally:
            for p in (runner_script_path, safe_runner_path):
                if p and os.path.exists(p):
                    try: os.remove(p)
                    except Exception as e:
                        log_error(f"run_whisper: runner script cleanup failed: {e}")

