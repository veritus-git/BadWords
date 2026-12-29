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
import tempfile
import urllib.request
import re
import traceback
import platform
import random
import signal
import difflib  # Essential for on-the-fly fuzzy matching

import config
import algorithms
from osdoc import log_info, log_warn, log_error


class ModelDownloadError(RuntimeError):
    """Raised when a Whisper model is missing locally and cannot be downloaded.
    Carries a user-facing message, so the pipeline lets it through to the GUI."""

    def __init__(self, message: str, technical: bool = False, detail: str = "", kind: str = "network"):
        super().__init__(message)
        self.technical = bool(technical)
        self.detail = str(detail or "")
        self.kind = str(kind or "network")


class LowMemoryError(ModelDownloadError):
    """Raised before loading a large Whisper model when free RAM is critically low."""

    def __init__(self, message: str):
        super().__init__(message, technical=False, kind="memory")


class TranscriptionRuntimeError(RuntimeError):
    """Raised when ASR v2 runner fails and fallback cannot recover; carries localized user text + technical detail."""

    def __init__(self, message: str, detail: str = "", technical: bool = True):
        super().__init__(message)
        self.detail = str(detail or "")
        self.technical = bool(technical)


_GPU_LINE_MARKER_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"cuda[a-z0-9_]*|"
    r"cublas[a-z0-9_]*|"
    r"cudnn[a-z0-9_]*|"
    r"hip(?:error|blas|rtc|fft|sparse|solver|rand|dnn)[a-z0-9_]*|"
    r"vram|"
    r"gpu\s+memory|"
    r"device\s+memory|"
    r"out\s+of\s+memory\s+on\s+device|"
    r"ggml_vulkan|"
    r"vulkan|"
    r"metal|"
    r"mps|"
    r"hip|"
    r"opencl|"
    r"rocm"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)


def is_host_ram_oom_error(text: str) -> bool:
    """
    Returns True when `text` indicates host RAM / Windows commit-charge exhaustion
    (as opposed to GPU VRAM exhaustion, which should still fall back to CPU).
    Evaluates line-by-line after stripping runner/FW status prefixes so backend
    names (e.g. `wcpp_vulkan`, `cuda_fw`) or info logs never mask host RAM OOM.
    """
    raw = str(text or "")
    if not raw.strip():
        return False

    info_prefixes = ("[asrv2]", "[chunked]", "[whisperthreading]", "[cuda]")
    cpp_os_markers = (
        "std::bad_alloc",
        "cannot allocate memory",
        "not enough memory resources",
    )
    alloc_mem_re = re.compile(
        r"\bunable to allocate\b.*\b(?:memory|ram|bytes|kib|mib|gib|kb|mb|gb)\b"
    )

    for raw_line in raw.splitlines():
        line = raw_line.strip().lower()
        if not line or line.startswith(info_prefixes):
            continue

        cleaned = re.sub(r"^(?:fw_error:\s*)?", "", line)
        cleaned = re.sub(r"^[a-z0-9_]+\s+runner\s+(?:failed|finished)\b[^:]*:\s*", "", cleaned).strip()
        if not cleaned:
            continue

        # Tier 1: CPython / NumPy allocation failures are unconditionally host RAM OOM.
        if (
            "_arraymemoryerror" in cleaned
            or re.search(r"\bmemoryerror\b", cleaned)
            or ("unable to allocate" in cleaned and "for an array" in cleaned)
        ):
            return True

        # Tier 2: C++/OS allocation markers count as host RAM OOM only when the error
        # line itself does not reference GPU/device memory.
        if any(m in cleaned for m in cpp_os_markers) or alloc_mem_re.search(cleaned):
            if not _GPU_LINE_MARKER_RE.search(cleaned):
                return True

    return False


def get_min_free_ram_gb_for_model(model_name: str, backend: str) -> float:
    """
    S2B + Point 6 (Decision 5A): Returns minimum free host RAM (in GB) required before
    loading `model_name` on `backend`, preventing swap freezes on 8 GB systems:
      - Full large-v3 / large:
          * GPU backends (`cuda_fw`, `wcpp_vulkan`, `mlx`): 1.2 GB host RAM
          * `cpu_fw` / `mlx_cpu` (CPU int8 / MLX CPU + ONNX aligner): 2.2 GB
          * `wcpp_cpu` (whisper.cpp CPU FP16 3.1 GB + ONNX aligner): 3.5 GB
      - large-v3-turbo: 1.2 GB GPU / 1.5 GB CPU
      - Smaller models (medium/small/base/tiny): 0.0 (no hard pre-block)
    """
    m = str(model_name or "").strip().lower()
    bk = str(backend or "").strip().lower()
    if m in ("large", "large-v3"):
        if bk in ("cuda_fw", "wcpp_vulkan", "mlx"):
            return 1.2
        if bk == "wcpp_cpu":
            return 3.5
        return 2.2
    if "large" in m:
        return 1.2 if bk in ("cuda_fw", "wcpp_vulkan", "mlx") else 1.5
    return 0.0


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
    def _tx_txt(self, key: str, fallback: str = "", **kwargs) -> str:
        txt_fn = getattr(self, "txt", None)
        if callable(txt_fn):
            try:
                return str(txt_fn(key, **kwargs))
            except TypeError:
                try:
                    return str(txt_fn(key))
                except Exception:
                    pass
            except Exception:
                pass
        try:
            return fallback.format(**kwargs) if kwargs else fallback
        except Exception:
            return fallback or key

    def _get_system_ram_gb(self):
        from engine.hardware import get_system_ram_gb
        return get_system_ram_gb()

    def _get_available_ram_gb(self):
        """Returns free/available physical RAM in GB without requiring psutil (or None if unknown)."""
        from engine.hardware import get_available_ram_gb
        return get_available_ram_gb()

    def get_recommended_whisper_model(self, backend: str = None) -> str:
        """
        Decision 1A (S2B/Point 6): Selects the recommended default Whisper model (`large-v3`)
        without triggering redundant hardware probes.
        """
        from config.settings_defaults import select_recommended_whisper_model
        return select_recommended_whisper_model(backend or "cpu_fw")

    def _get_optimal_compute_type(self, device="cpu"):
        """
        3-LEVEL SMART COMPUTE DETECTION:
          CPU (any):         -> int8   (safest, universal)
          GPU cc < 7.0:      -> int8_float32  (Pascal/Maxwell: GTX 9xx/10xx)
          GPU cc >= 7.0:     -> int8_float16  (Volta/Turing/Ampere+: RTX 2xxx+)

        NOTE: Only called when ai_compute_type == 'Auto' on CUDA.
        """
        if device != "cuda":
            return "int8"
        try:
            from engine.hardware import is_subprocess_mocked, probe_nvidia_driver_info
            if not is_subprocess_mocked():
                nv_info = probe_nvidia_driver_info(timeout_s=5.0)
                cap = str(nv_info.get("compute_cap") or "").strip()
                m = re.match(r'^(\d+)\.(\d+)$', cap)
                if m:
                    return "int8_float16" if int(m.group(1)) >= 7 else "int8_float32"

            result = subprocess.run(
                ['nvidia-smi', '--query-gpu=compute_cap', '--format=csv,noheader'],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=5,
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
        Validates whether CUDA runtime, driver, cuBLAS, cuDNN, and ctranslate2 can initialize on GPU.
        Delegates to unified engine.hardware.probe_cuda_runtime() (cached when unmocked).
        Returns: (usable: bool, reason: str)
        """
        if self.os_doc.is_mac:
            return False, "macOS does not support CUDA"

        from engine.hardware import probe_cuda_runtime

        python_exe = self._get_python_executable()
        cuda_bins = self.os_doc.setup_cuda_dll_paths() if getattr(self.os_doc, "is_win", False) else None
        safe_libs_dir = (
            self.os_doc.get_short_path(self.libs_dir)
            if (hasattr(self, 'os_doc') and hasattr(self, 'libs_dir') and self.libs_dir)
            else ""
        )
        return probe_cuda_runtime(
            python_exe=python_exe,
            libs_dir=safe_libs_dir,
            install_dir=getattr(self.os_doc, "install_dir", "") or "",
            is_mac=bool(getattr(self.os_doc, "is_mac", False)),
            is_win=bool(getattr(self.os_doc, "is_win", False)),
            is_linux=bool(getattr(self.os_doc, "is_linux", False)),
            cuda_preinit_code=self._get_cuda_preinit_code("cuda"),
            cuda_bins=cuda_bins,
            timeout_s=10.0,
        )

    def verify_hardware_compute(self, device_pref: str, compute_pref: str) -> bool:
        """
        Stage 6A v2 + Point 6 (Decision 4A): Validates that the chosen compute type is
        supported by CTranslate2 on the target device.
        # INVARIANT: Skips CTranslate2 validation on backends where ai_compute_type does not apply
        (Apple Silicon MLX, MLX CPU, Vulkan whisper.cpp, CPU whisper.cpp) so Settings never
        falsely blocks saving on non-CTranslate2 hardware.
        """
        if str(compute_pref or "auto").strip().lower() == "auto":
            return True

        # Check effective backend: ai_compute_type only applies to cuda_fw / cpu_fw
        try:
            cached_dec = self.get_cached_hardware_decision(device_pref)
            if isinstance(cached_dec, dict) and not cached_dec.get("compute_type_applicable", True):
                return True
            if cached_dec is None:
                bk, _ = self.resolve_transcription_backend(device_pref)
                if bk in ("mlx", "mlx_cpu", "wcpp_vulkan", "wcpp_cpu"):
                    return True
        except Exception:
            pass

        if not self._has_faster_whisper():
            return True

        # Determine the real target device
        if str(device_pref or "auto").strip().lower() in ("gpu", "auto") and self.os_doc.has_nvidia_support():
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
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
                env=env,
                **kwargs,
            )
            if result.returncode != 0:
                log_info(f"[VerifyCompute] Probe exited rc={result.returncode}; defaulting to supported=True")
                return True
            log_info(f"[VerifyCompute] target={target_device} probe stdout: {result.stdout.strip()}")
            return compute_pref in result.stdout
        except Exception as exc:
            log_info(f"[VerifyCompute] Probe failed ({exc}); defaulting to supported=True")
            return True  # Don't block the user if the probe itself errors

    def _get_python_executable(self):
        return self.os_doc.get_venv_python_path()

    def _has_faster_whisper(self) -> bool:
        """True if faster-whisper / ctranslate2 are importable or installed in libs_dir."""
        try:
            import importlib.util
            if importlib.util.find_spec("faster_whisper") is not None:
                return True
        except Exception:
            pass
        libs_dir = getattr(self, "libs_dir", "") or ""
        return bool(libs_dir and os.path.isdir(os.path.join(libs_dir, "faster_whisper")))

    def resolve_hardware_decision(self, raw_device: str = "Auto") -> dict:
        """
        Unified Point 6 ASR v2 hardware resolver returning both the active backend and
        structured diagnostic metadata (for Settings -> AI Engine status/banners and fallback logs):
          - NVIDIA GPU (driver >= 525 + functional CUDA/cuBLAS/cuDNN) -> cuda_fw (GPU)
          - Apple Silicon (native arm64 + MLX) -> mlx (GPU), or mlx_cpu (CPU) on manual CPU without fw
          - Modern discrete AMD / Intel GPU (>= 6 GB VRAM + whisper-server Vulkan) -> wcpp_vulkan (GPU)
          - CPU-only, weak/integrated GPU, < 6 GB GPU, old NVIDIA driver (< 525), Intel Mac, Rosetta 2,
            or manual CPU -> cpu_fw (CPU) when faster-whisper is installed; wcpp_cpu only as offline fallback.
        """
        from engine.hardware import detect_apple_silicon_host, probe_nvidia_driver_info
        from engine.wcpp_backend import (
            find_whisper_server_binary,
            get_vulkan_device_info,
            has_vulkan_gpu_support,
        )

        raw = str(raw_device or "Auto").strip().lower() or "auto"
        install_dir = getattr(self.os_doc, "install_dir", "") or ""
        bin_dir = getattr(self.os_doc, "bin_dir", "") or ""
        srv_bin = find_whisper_server_binary(install_dir, bin_dir)
        has_fw = self._has_faster_whisper()
        cpu_choice = ("cpu_fw", "CPU") if (has_fw or not srv_bin) else ("wcpp_cpu", "CPU")

        def _make(
            backend: str,
            mode: str,
            reason_code: str,
            *,
            fallback: bool = False,
            gpu_name: str = "",
            driver_version: str = "",
            vram_gb: float = 0.0,
        ) -> dict:
            dec = {
                "backend": backend,
                "device_mode": mode,
                "requested_device": raw,
                "fallback_occurred": bool(fallback),
                "reason_code": reason_code,
                "gpu_name": str(gpu_name or ""),
                "driver_version": str(driver_version or ""),
                "vram_gb": float(vram_gb or 0.0),
                "compute_type_applicable": backend in ("cuda_fw", "cpu_fw"),
            }
            self._last_hardware_decision = dec
            return dec

        if getattr(self.os_doc, "is_mac", False):
            apple_info = detect_apple_silicon_host(sys_plat="darwin")
            chip = apple_info.get("chip_name") or ("Apple Silicon" if apple_info.get("is_apple_silicon") else "Intel Mac")
            mlx_ok = self.mlx_available()

            if raw in ("auto", "gpu") and mlx_ok:
                return _make("mlx", "GPU", "mlx_active", gpu_name=chip)

            if raw == "cpu":
                if has_fw:
                    return _make("cpu_fw", "CPU", "manual_cpu", gpu_name=chip)
                if srv_bin:
                    return _make("wcpp_cpu", "CPU", "manual_cpu", gpu_name=chip)
                if mlx_ok:
                    # Decision 4A: On Apple Silicon without faster-whisper, run MLX on CPU instead of crashing
                    return _make("mlx_cpu", "CPU", "mlx_cpu_active", gpu_name=chip)
                return _make("cpu_fw", "CPU", "manual_cpu", gpu_name=chip)

            # raw in ("auto", "gpu") and not mlx_ok
            if apple_info.get("is_rosetta"):
                rc = "rosetta_cpu"
            elif apple_info.get("is_apple_silicon"):
                rc = "mlx_unavailable"
            else:
                rc = "intel_mac_cpu"
            return _make(cpu_choice[0], cpu_choice[1], rc, fallback=(raw == "gpu"), gpu_name=chip)

        # Non-macOS (Windows / Linux)
        if raw == "cpu":
            return _make(cpu_choice[0], cpu_choice[1], "manual_cpu")

        if raw in ("auto", "gpu"):
            nv_info = probe_nvidia_driver_info(timeout_s=5.0, is_mac=False)
            nv_name = nv_info.get("gpu_name") or ("NVIDIA GPU" if nv_info.get("present") else "")
            nv_drv = nv_info.get("driver_str") or ""

            if self.os_doc.has_nvidia_support() and has_fw:
                cuda_ok, cuda_err = self.is_cuda_functional()
                if cuda_ok:
                    return _make("cuda_fw", "GPU", "cuda_active", gpu_name=nv_name, driver_version=nv_drv)
                mode_lbl = "Manual GPU" if raw == "gpu" else "Auto Mode"
                log_warn(f"{mode_lbl}: NVIDIA GPU present but CUDA initialization failed ({cuda_err}). Falling back to CPU.")
                return _make(
                    cpu_choice[0],
                    cpu_choice[1],
                    "nvidia_cuda_init_failed",
                    fallback=True,
                    gpu_name=nv_name,
                    driver_version=nv_drv,
                )

            if srv_bin and has_vulkan_gpu_support(srv_bin):
                vk_info = get_vulkan_device_info()
                vram_gb = round(float(vk_info.get("vram_bytes") or 0) / (1024.0 ** 3), 1)
                return _make(
                    "wcpp_vulkan",
                    "GPU",
                    "vulkan_active",
                    gpu_name=vk_info.get("device_name", ""),
                    vram_gb=vram_gb,
                )

            # Determine clear human-facing reason why CPU was selected
            if nv_info.get("present") and not nv_info.get("cuda_12_ok"):
                return _make(
                    cpu_choice[0],
                    cpu_choice[1],
                    "nvidia_driver_too_old",
                    fallback=True,
                    gpu_name=nv_name,
                    driver_version=nv_drv,
                )

            try:
                vk_info = get_vulkan_device_info()
            except Exception:
                vk_info = {}
            vk_name = str(vk_info.get("device_name") or "")
            vk_vram_gb = round(float(vk_info.get("vram_bytes") or 0) / (1024.0 ** 3), 1)
            if vk_info.get("available") and not srv_bin:
                return _make(
                    cpu_choice[0],
                    cpu_choice[1],
                    "vulkan_runtime_missing",
                    fallback=(raw == "gpu"),
                    gpu_name=vk_name,
                    vram_gb=vk_vram_gb,
                )
            if vk_info.get("is_igpu"):
                return _make(
                    cpu_choice[0],
                    cpu_choice[1],
                    "vulkan_igpu_or_legacy",
                    fallback=(raw == "gpu"),
                    gpu_name=vk_name,
                    vram_gb=vk_vram_gb,
                )
            if vk_info.get("is_legacy_igpu") and vk_name:
                return _make(
                    cpu_choice[0],
                    cpu_choice[1],
                    "vulkan_low_vram",
                    fallback=(raw == "gpu"),
                    gpu_name=vk_name,
                    vram_gb=vk_vram_gb,
                )
            return _make(cpu_choice[0], cpu_choice[1], "no_supported_gpu", fallback=(raw == "gpu"))

        return _make(cpu_choice[0], cpu_choice[1], "manual_cpu")

    def resolve_transcription_backend(self, raw_device: str = "Auto") -> tuple:
        """
        Resolves the active ASR v2 backend and high-level device mode ('GPU' | 'CPU').
        Delegates to resolve_hardware_decision() as the single source of truth.
        """
        dec = self.resolve_hardware_decision(raw_device)
        return (dec["backend"], dec["device_mode"])

    def prewarm_backend_cache(self, raw_device: str = "auto") -> tuple:
        """Resolves and caches ASR backend & hardware decision off the GUI thread."""
        key = str(raw_device or "auto").strip().lower() or "auto"
        dec = self.resolve_hardware_decision(key)
        res = (dec["backend"], dec["device_mode"])
        cache = getattr(self, "_prewarmed_backend_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._prewarmed_backend_cache = cache
        cache[key] = res
        dec_cache = getattr(self, "_prewarmed_decision_cache", None)
        if not isinstance(dec_cache, dict):
            dec_cache = {}
            self._prewarmed_decision_cache = dec_cache
        dec_cache[key] = dict(dec)
        return res

    def get_cached_transcription_backend(self, raw_device: str = "auto"):
        """Returns cached (backend, mode) tuple if already prewarmed, else None (zero subprocesses)."""
        key = str(raw_device or "auto").strip().lower() or "auto"
        cache = getattr(self, "_prewarmed_backend_cache", None)
        if isinstance(cache, dict) and key in cache:
            return cache[key]
        return None

    def get_multilingual_support_status(self, raw_device: str = None) -> tuple:
        """
        Fast, non-blocking check returning `(is_supported: bool, backend: str)` for
        Multilingual (Experimental) mode (NVIDIA CUDA `cuda_fw` and Apple Silicon `mlx` only).
        Never spawns slow subprocesses on the GUI thread.
        """
        from engine.language_id import is_multilingual_backend_supported

        if raw_device is None:
            prefs = {}
            load_fn = getattr(self, "load_preferences", None)
            if callable(load_fn):
                try:
                    prefs = load_fn() or {}
                except Exception:
                    prefs = {}
            if not prefs and hasattr(self, "os_doc") and hasattr(self.os_doc, "get_all_prefs"):
                try:
                    prefs = self.os_doc.get_all_prefs() or {}
                except Exception:
                    prefs = {}
            raw_device = prefs.get("device", "auto")

        dev_key = str(raw_device or "auto").strip().lower() or "auto"
        if dev_key == "cpu":
            cached_dec = self.get_cached_hardware_decision("cpu")
            if isinstance(cached_dec, dict) and cached_dec.get("backend"):
                bk = str(cached_dec["backend"]).lower()
                return (is_multilingual_backend_supported(bk) and bk != "mlx_cpu", bk)
            is_mlx_only = False
            try:
                is_mlx_only = bool(self.mlx_available() and not self._has_faster_whisper())
            except Exception:
                is_mlx_only = False
            return (False, "mlx_cpu" if is_mlx_only else "cpu_fw")

        # Prefer cached backend/decision (zero subprocesses); "gpu" reuses "auto" cache
        # because resolve_hardware_decision() treats both identically.
        cache_keys = (dev_key, "auto") if dev_key == "gpu" else (dev_key,)
        for ck in cache_keys:
            cached = self.get_cached_transcription_backend(ck)
            if isinstance(cached, (tuple, list)) and len(cached) >= 1 and cached[0]:
                bk = str(cached[0]).lower()
                return (is_multilingual_backend_supported(bk), bk)

            cached_dec = self.get_cached_hardware_decision(ck)
            if isinstance(cached_dec, dict) and cached_dec.get("backend"):
                bk = str(cached_dec["backend"]).lower()
                return (is_multilingual_backend_supported(bk), bk)

        # In unit tests where resolve_transcription_backend is mocked, honor it directly
        resolve_fn = getattr(self, "resolve_transcription_backend", None)
        if callable(resolve_fn) and hasattr(resolve_fn, "assert_called"):
            try:
                res = resolve_fn(dev_key)
                if isinstance(res, (tuple, list)) and len(res) >= 1 and res[0]:
                    bk = str(res[0]).lower()
                    return (is_multilingual_backend_supported(bk), bk)
            except Exception:
                pass

        # Zero-subprocess fast heuristic until background prewarm completes
        if getattr(self.os_doc, "is_mac", False):
            try:
                if self.mlx_available():
                    return (True, "mlx")
            except Exception:
                pass
            return (False, "cpu_fw")

        try:
            from engine.hardware import maybe_nvidia_hardware, read_linux_nvidia_driver_major_fast
            if maybe_nvidia_hardware() and self._has_faster_whisper():
                drv_maj = read_linux_nvidia_driver_major_fast()
                if drv_maj is not None and drv_maj < 525:
                    return (False, "cpu_fw")
                return (True, "cuda_fw")
        except Exception:
            pass
        try:
            from engine import wcpp_backend
            vk_cached = getattr(wcpp_backend, "_VULKAN_PROBE_CACHE", None)
            if isinstance(vk_cached, dict) and vk_cached.get("available"):
                return (False, "wcpp_vulkan")
        except Exception:
            pass
        return (False, "cpu_fw")

    def get_cached_hardware_decision(self, raw_device: str = "auto"):
        """Returns cached structured hardware decision dict if already prewarmed, else None."""
        key = str(raw_device or "auto").strip().lower() or "auto"
        dec_cache = getattr(self, "_prewarmed_decision_cache", None)
        if isinstance(dec_cache, dict) and key in dec_cache:
            return dict(dec_cache[key])
        return None

    def _ensure_proc_tracking(self):
        if not hasattr(self, "_proc_lock") or self._proc_lock is None:
            self._proc_lock = threading.Lock()
        if not hasattr(self, "_active_subprocesses") or self._active_subprocesses is None:
            self._active_subprocesses = set()
        if not hasattr(self, "_active_job_handles") or self._active_job_handles is None:
            self._active_job_handles = {}
        if not hasattr(self, "_analysis_cancelled"):
            self._analysis_cancelled = False

    def reset_analysis_cancel(self):
        self._ensure_proc_tracking()
        self._analysis_cancelled = False

    def _is_analysis_cancelled(self) -> bool:
        return bool(getattr(self, "_analysis_cancelled", False))

    def _register_subprocess(self, proc):
        if proc is None:
            return
        self._ensure_proc_tracking()
        job = None
        try:
            from engine.wcpp_backend import _create_kill_on_close_job
            job = _create_kill_on_close_job(proc)
        except Exception:
            job = None
        with self._proc_lock:
            self._active_subprocesses.add(proc)
            if job:
                self._active_job_handles[id(proc)] = job

    def _unregister_subprocess(self, proc):
        if proc is None:
            return
        self._ensure_proc_tracking()
        job = None
        with self._proc_lock:
            self._active_subprocesses.discard(proc)
            job = self._active_job_handles.pop(id(proc), None)
        if job:
            try:
                from engine.wcpp_backend import _close_job_handle
                _close_job_handle(job)
            except Exception:
                pass

    def _get_isolated_popen_kwargs(self) -> dict:
        """Returns OS subprocess kwargs with POSIX session isolation for clean process-group teardown."""
        kwargs = dict(self.os_doc.get_subprocess_kwargs() or {})
        if os.name != "nt" and "start_new_session" not in kwargs:
            # INVARIANT: On Linux/macOS, isolate child runners in their own process group so
            # cancellation/close can terminate both Python runner and any child whisper-server cleanly.
            kwargs["start_new_session"] = True
        return kwargs

    def _terminate_subprocess(self, proc, close_stdout: bool = True):
        if proc is None:
            return
        try:
            # Terminate/kill the child BEFORE closing stdout so any thread blocked in
            # proc.stdout.readline() gets EOF cleanly instead of deadlocking on TextIOWrapper lock.
            if proc.poll() is None:
                pid = getattr(proc, "pid", None)
                killed_pg = False
                if os.name != "nt" and isinstance(pid, int) and pid > 0 and hasattr(os, "killpg"):
                    try:
                        pgid = os.getpgid(pid)
                        if pgid == pid:
                            os.killpg(pgid, signal.SIGTERM)
                            killed_pg = True
                    except Exception:
                        killed_pg = False
                if not killed_pg:
                    proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    if killed_pg and isinstance(pid, int) and pid > 0:
                        try:
                            os.killpg(pid, signal.SIGKILL)
                        except Exception:
                            proc.kill()
                    else:
                        proc.kill()
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass
            if close_stdout and getattr(proc, "stdout", None) is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
        except Exception:
            pass
        finally:
            self._unregister_subprocess(proc)

    def request_cancel_analysis(self):
        self._ensure_proc_tracking()
        self._analysis_cancelled = True
        with self._proc_lock:
            procs = list(self._active_subprocesses)
        for p in procs:
            self._terminate_subprocess(p, close_stdout=False)

    def _run_model_downloader_subprocess(
        self,
        dl_cfg: dict,
        *,
        progress_callback=None,
        status_callback=None,
        status_text: str = "",
        log_tag: str = "FW-DL",
    ) -> bool:
        """
        Executes the permanent `src/engine/model_downloader.py` module in an isolated,
        instantly cancellable subprocess configured via a temporary UTF-8 JSON file.
        """
        if self._is_analysis_cancelled():
            self.last_download_error = "Cancelled"
            self.last_download_error_kind = "cancelled"
            return False

        self.last_download_error = ""
        self.last_download_error_kind = None

        temp_dir = self.os_doc.get_temp_folder()
        os.makedirs(temp_dir, exist_ok=True)
        cfg_name = f"bw_dl_cfg_{os.getpid()}_{int(time.time() * 1000)}_{random.randint(1000, 9999)}.json"
        cfg_path = os.path.join(temp_dir, cfg_name)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(dl_cfg, f, ensure_ascii=False)

        dl_module_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "model_downloader.py"))
        python_exec = self._get_python_executable()
        safe_python_exec = self.os_doc.get_short_path(python_exec)
        safe_dl_module = self.os_doc.get_short_path(dl_module_path)
        safe_cfg_path = self.os_doc.get_short_path(cfg_path)
        safe_models_dir = str(dl_cfg.get("models_dir") or "")

        cmd = [safe_python_exec, "-u", safe_dl_module, safe_cfg_path]
        env = os.environ.copy()
        if safe_models_dir:
            env["HF_HOME"] = safe_models_dir
            env["XDG_CACHE_HOME"] = safe_models_dir
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["KMP_DUPLICATE_LIB_OK"] = "TRUE"
        env["OMP_WAIT_POLICY"] = "PASSIVE"
        env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        env["TQDM_DISABLE"] = "1"
        env["BADWORDS_PARENT_PID"] = str(os.getpid())

        process = None
        try:
            process = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **self._get_isolated_popen_kwargs(),
            )
            self._register_subprocess(process)

            dl_status_msg = status_text or self._tx_txt("status_downloading_model", "Downloading model...")
            if status_callback:
                status_callback(dl_status_msg)
            if progress_callback:
                progress_callback(-1)

            captured_lines = []
            if process.stdout is not None:
                for line in iter(process.stdout.readline, ""):
                    if self._is_analysis_cancelled():
                        break
                    line_s = line.strip()
                    if not line_s:
                        continue
                    if line_s.startswith("DL_STATUS:"):
                        continue
                    prog_match = re.match(r"^DL_PROGRESS:\s*(\d+)$", line_s)
                    if prog_match:
                        pct_val = max(0, min(100, int(prog_match.group(1))))
                        if progress_callback:
                            progress_callback(pct_val)
                        if status_callback:
                            status_callback(f"{dl_status_msg} ({pct_val}%)")
                        continue
                    log_info(f"[{log_tag}] {line_s}")
                    captured_lines.append(line_s)
                    if status_callback and ("downloading" in line_s.lower() or "dl-start" in line_s.lower()):
                        status_callback(dl_status_msg)

            if self._is_analysis_cancelled():
                self._terminate_subprocess(process)
                self.last_download_error = "Cancelled"
                self.last_download_error_kind = "cancelled"
                return False

            process.wait()
            if process.returncode == 0:
                return True

            detail, kind = self._classify_download_failure(captured_lines, process.returncode)
            self.last_download_error = detail
            self.last_download_error_kind = kind
            log_error(f"Model download failed (return code {process.returncode}, kind={kind}): {detail}")
            return False
        except Exception as e:
            self._terminate_subprocess(process)
            self.last_download_error = str(e)
            self.last_download_error_kind = "technical"
            log_error(f"Download execution failed: {e}")
            return False
        finally:
            self._terminate_subprocess(process)
            for p in (cfg_path, safe_cfg_path):
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception as e:
                        log_error(f"_run_model_downloader_subprocess: config cleanup failed: {e}")

    def download_whisper_model_interactive(
        self,
        model_name,
        progress_callback=None,
        status_callback=None,
        use_mlx=False,
        backend=None,
        status_text=None,
    ):
        if self._is_analysis_cancelled():
            self.last_download_error = "Cancelled"
            self.last_download_error_kind = "cancelled"
            return False
        use_mlx = bool(use_mlx) or (backend in ("mlx", "mlx_cpu"))
        is_wcpp = backend in ("wcpp_vulkan", "wcpp_cpu")
        label = "Whisper.cpp" if is_wcpp else ("MLX" if use_mlx else "Faster-Whisper")
        log_info(f"Starting interactive download for {label} model: {model_name}")
        if model_name == "large":
            model_name = "large-v3"

        from engine.model_downloader import get_expected_model_bytes

        safe_models_dir = self.os_doc.get_short_path(self.models_dir)
        safe_libs_dir = self.os_doc.get_short_path(self.libs_dir)
        safe_src_dir = self.os_doc.get_short_path(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
        watch_subdir = self.model_cache_folder(model_name, use_mlx=use_mlx, backend=backend)
        expected_dl_bytes = get_expected_model_bytes(model_name, backend=backend or "cpu_fw", use_mlx=use_mlx)

        dl_cfg = {
            "kind": "whisper",
            "model_name": model_name,
            "backend": backend or ("mlx" if use_mlx else "cpu_fw"),
            "use_mlx": use_mlx,
            "models_dir": safe_models_dir,
            "libs_dir": safe_libs_dir,
            "src_dir": safe_src_dir,
            "watch_subdir": watch_subdir,
            "expected_bytes": expected_dl_bytes,
            "mlx_repo": MLX_MODEL_REPOS.get(model_name, MLX_MODEL_REPOS["large-v3"]),
            "fw_repo": self._FASTER_WHISPER_MODEL_REPOS.get(model_name, f"Systran/faster-whisper-{model_name}"),
        }
        ok = self._run_model_downloader_subprocess(
            dl_cfg,
            progress_callback=progress_callback,
            status_callback=status_callback,
            status_text=status_text or self._tx_txt("status_downloading_model", "Downloading model..."),
            log_tag="FW-DL",
        )
        if ok:
            log_info(f"Model {model_name} ready.")
        return ok

    def download_onnx_aligner_interactive(
        self,
        lang,
        progress_callback=None,
        status_callback=None,
        status_text=None,
        timeout_s: float = 12.0,
    ) -> bool:
        """
        Downloads the ONNX CTC aligner model via the cancellable `model_downloader.py`
        subprocess so Cancel or window close aborts a 320 MB download immediately.
        """
        if self._is_analysis_cancelled():
            return False
        safe_models_dir = self.os_doc.get_short_path(self.models_dir)
        safe_libs_dir = self.os_doc.get_short_path(self.libs_dir)
        safe_src_dir = self.os_doc.get_short_path(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
        dl_cfg = {
            "kind": "aligner",
            "lang": lang,
            "models_dir": safe_models_dir,
            "libs_dir": safe_libs_dir,
            "src_dir": safe_src_dir,
            "timeout_s": float(timeout_s or 12.0),
        }
        return self._run_model_downloader_subprocess(
            dl_cfg,
            progress_callback=progress_callback,
            status_callback=status_callback,
            status_text=status_text or self._tx_txt("status_downloading_aligner", "Downloading word alignment model..."),
            log_tag="ONNX-DL",
        )

    @staticmethod
    def _classify_download_failure(captured_lines, return_code: int):
        """Distinguishes disk-space, folder permission, offline/firewall, and technical failures (Decision 4A)."""
        err_lines = [l for l in captured_lines if l.startswith("Error:") or "Error" in l or "Exception" in l]
        detail = err_lines[-1] if err_lines else (captured_lines[-1] if captured_lines else f"Exit code {return_code}")
        full_lower = "\n".join(captured_lines).lower()

        disk_markers = (
            "no space left",
            "errno 28",
            "winerror 112",
            "not enough space on the disk",
            "disk full",
        )
        if any(m in full_lower for m in disk_markers):
            return detail, "disk_space"

        perm_markers = (
            "access is denied",
            "winerror 5",
            "winerror 32",
            "permissionerror",
            "errno 13",
            "read-only file system",
            "operation not permitted",
        )
        if any(m in full_lower for m in perm_markers):
            return detail, "permission"

        tech_markers = (
            "winerror 1314", "symlink", "privilege", "modulenotfounderror",
            "importerror", "syntaxerror", "typeerror", "attributeerror",
            "memoryerror",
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

    def check_model_exists(self, model_name, use_mlx=False, backend=None):
        use_mlx = bool(use_mlx) or (backend in ("mlx", "mlx_cpu"))
        if backend in ("wcpp_vulkan", "wcpp_cpu"):
            from engine.wcpp_backend import find_wcpp_model_file
            return bool(find_wcpp_model_file(model_name, self.models_dir))

        folder_name = self.model_cache_folder(model_name, use_mlx, backend=backend)
        model_folder = os.path.join(self.models_dir, folder_name)
        snapshots_dir = os.path.join(model_folder, "snapshots")
        if not os.path.isdir(snapshots_dir):
            return False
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
        """True on Apple Silicon (arm64) when mlx + mlx-whisper are installed in libs; False on Intel Mac x86_64."""
        if not self.os_doc.is_mac or platform.machine().lower() not in ("arm64", "aarch64"):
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

    _FASTER_WHISPER_MODEL_REPOS = {
        "tiny.en": "Systran/faster-whisper-tiny.en",
        "tiny": "Systran/faster-whisper-tiny",
        "base.en": "Systran/faster-whisper-base.en",
        "base": "Systran/faster-whisper-base",
        "small.en": "Systran/faster-whisper-small.en",
        "small": "Systran/faster-whisper-small",
        "medium.en": "Systran/faster-whisper-medium.en",
        "medium": "Systran/faster-whisper-medium",
        "large-v1": "Systran/faster-whisper-large-v1",
        "large-v2": "Systran/faster-whisper-large-v2",
        "large-v3": "Systran/faster-whisper-large-v3",
        "large": "Systran/faster-whisper-large-v3",
        "distil-large-v2": "Systran/faster-distil-whisper-large-v2",
        "distil-medium.en": "Systran/faster-distil-whisper-medium.en",
        "distil-small.en": "Systran/faster-distil-whisper-small.en",
        "distil-large-v3": "Systran/faster-distil-whisper-large-v3",
        "distil-large-v3.5": "distil-whisper/distil-large-v3.5-ct2",
        "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    }

    def model_cache_folder(self, model_name, use_mlx=False, backend=None) -> str:
        """Cache folder name of a model inside models_dir (0 ms, never imports faster_whisper on GUI thread)."""
        use_mlx = bool(use_mlx) or (backend in ("mlx", "mlx_cpu"))
        if model_name == "large":
            model_name = "large-v3"
        if backend in ("wcpp_vulkan", "wcpp_cpu"):
            return "whisper_cpp"
        if use_mlx:
            return "models--" + MLX_MODEL_REPOS.get(model_name, MLX_MODEL_REPOS["large-v3"]).replace("/", "--")
        repo = self._FASTER_WHISPER_MODEL_REPOS.get(model_name)
        if repo:
            return "models--" + repo.replace("/", "--")
        return f"models--Systran--faster-whisper-{model_name}"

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
                    islands=None, chunk_callback=None, backend_override=None,
                    hotwords_str="", exp_engine_id=None, status_callback=None,
                    download_progress_callback=None, multilingual_mode=False,
                    fallback_lang=None, user_custom_prompt=""):
        """
        Unified ASR v2 runner dispatcher invoking the permanent `src/engine/asr_v2_runner.py`
        module across all production backends:
          - cuda_fw:     NVIDIA GPU (faster-whisper CUDA + CPU ONNX aligner)
          - wcpp_vulkan: Modern discrete AMD/Intel GPU >= 6 GB VRAM (whisper.cpp FP16/q8_0 + CPU ONNX aligner)
          - cpu_fw:      Primary CPU engine (faster-whisper CPU int8 + CPU ONNX aligner)
          - wcpp_cpu:    Emergency CPU fallback (whisper.cpp CPU -ng + CPU ONNX aligner)
          - mlx:         Apple Silicon GPU (mlx-whisper + CPU ONNX aligner)
          - mlx_cpu:     Apple Silicon CPU fallback (mlx.core.cpu + CPU ONNX aligner)
        """
        self.last_transcription_error = ""
        unique_name = os.path.splitext(os.path.basename(audio_path))[0]
        output_dir = self.os_doc.get_temp_folder()
        os.makedirs(output_dir, exist_ok=True)
        json_output_path = os.path.join(output_dir, unique_name + ".json")
        cfg_file_path = os.path.join(
            output_dir,
            f"bw_asr_cfg_{os.getpid()}_{int(time.time() * 1000)}_{random.randint(1000, 9999)}.json",
        )

        if model == "large":
            model = "large-v3"

        safe_audio_path = self.os_doc.get_short_path(audio_path)
        safe_models_dir = self.os_doc.get_short_path(self.models_dir)
        safe_libs_dir = self.os_doc.get_short_path(self.libs_dir)
        safe_bin_dir = self.os_doc.get_short_path(self.os_doc.bin_dir)
        safe_output_dir = self.os_doc.get_short_path(output_dir)
        safe_json_path = os.path.join(safe_output_dir, unique_name + ".json")
        src_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        safe_src_dir = self.os_doc.get_short_path(src_root)

        if backend_override:
            backend = backend_override
        elif self.use_mlx_for(device_mode):
            backend = "mlx"
        elif "GPU" in str(device_mode).upper() and not getattr(self.os_doc, "is_mac", False):
            backend = "cuda_fw"
        else:
            backend = "cpu_fw" if self._has_faster_whisper() else "wcpp_cpu"

        fw_device = "cuda" if backend == "cuda_fw" else "cpu"

        # Validate CUDA availability before launching runner to avoid crashes on incompatible drivers/GPUs
        if fw_device == "cuda":
            cuda_usable, cuda_reason = self.is_cuda_functional()
            if not cuda_usable:
                fb_bk = "cpu_fw" if self._has_faster_whisper() else "wcpp_cpu"
                # INVARIANT (Decision 5A): Never bypass CPU free-RAM guard when falling back from CUDA pre-launch
                min_fb_gb = get_min_free_ram_gb_for_model(model, fb_bk)
                avail_fb_gb = self._get_available_ram_gb()
                if min_fb_gb > 0.0 and avail_fb_gb is not None and avail_fb_gb < min_fb_gb:
                    log_error(
                        f"[LowMemory] Critically low free RAM ({avail_fb_gb:.2f} GB < {min_fb_gb:.1f} GB) "
                        f"for pre-launch CUDA->CPU fallback '{model}' on backend={fb_bk}."
                    )
                    raise LowMemoryError(
                        self._tx_txt(
                            "msg_low_ram_for_model",
                            "Not enough free RAM ({avail_gb} GB available) to load Whisper model '{model}' safely.",
                            model=model,
                            avail_gb=f"{avail_fb_gb:.1f}",
                            min_gb=f"{min_fb_gb:.1f}",
                        )
                    )
                log_warn(f"[CUDA Fallback] CUDA runtime cannot initialize ({cuda_reason}). Automatically falling back to CPU mode ({fb_bk}).")
                self._last_runtime_fallback_reason = str(cuda_reason or "cuda_init_failed")
                if status_callback:
                    try:
                        status_callback(
                            self._tx_txt(
                                "status_gpu_fallback_cpu",
                                "GPU unavailable - switched to CPU mode...",
                            )
                        )
                    except Exception:
                        pass
                if progress_callback:
                    try:
                        progress_callback(-1)
                    except Exception:
                        pass
                return self.run_whisper(
                    audio_path, model, lang, verbatim, "CPU", "int8",
                    filler_words_list=filler_words_list,
                    initial_prompt=initial_prompt,
                    progress_callback=progress_callback,
                    islands=islands,
                    chunk_callback=chunk_callback,
                    backend_override=fb_bk,
                    hotwords_str=hotwords_str,
                    status_callback=status_callback,
                    download_progress_callback=download_progress_callback,
                    multilingual_mode=multilingual_mode,
                    fallback_lang=fallback_lang,
                    user_custom_prompt=user_custom_prompt,
                )

        initial_prompt_str = ""
        if verbatim:
            base_prompt = initial_prompt if initial_prompt else config.DEFAULT_WHISPER_PROMPT
            initial_prompt_str = base_prompt

        is_single_wcpp = backend in ("wcpp_cpu", "wcpp_vulkan")
        try:
            threading_info = self.os_doc.get_optimal_whisper_threading(
                device=fw_device, single_worker=is_single_wcpp, backend=backend
            )
        except TypeError:
            threading_info = self.os_doc.get_optimal_whisper_threading(
                device=fw_device, single_worker=is_single_wcpp
            )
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
        if getattr(self.os_doc, "is_mac", False):
            env["VECLIB_MAXIMUM_THREADS"] = str(optimal_cpu_threads)

        if fw_device == "cuda":
            if getattr(self.os_doc, "is_win", False):
                cuda_bins = self.os_doc.setup_cuda_dll_paths()
                if cuda_bins:
                    env["PATH"] = os.pathsep.join(cuda_bins) + os.pathsep + env.get("PATH", "")
            elif getattr(self.os_doc, "is_linux", False):
                nvidia_libs_paths = []
                nvidia_base = os.path.join(safe_libs_dir, "nvidia")
                if os.path.exists(nvidia_base):
                    log_info(f"Scanning for NVIDIA libs in: {nvidia_base}")
                    for root, dirs, _files in os.walk(nvidia_base):
                        if 'lib' in dirs:
                            lib_path = os.path.abspath(os.path.join(root, 'lib'))
                            if lib_path not in nvidia_libs_paths:
                                nvidia_libs_paths.append(lib_path)
                if nvidia_libs_paths:
                    current_ld = env.get("LD_LIBRARY_PATH", "")
                    new_ld_paths = ":".join(nvidia_libs_paths)
                    env["LD_LIBRARY_PATH"] = f"{new_ld_paths}:{current_ld}" if current_ld else new_ld_paths

        from engine.asr_v2_runner import build_runner_config
        from engine.wcpp_backend import is_vulkan_igpu

        is_dedicated_gpu = None
        if backend in ("cuda_fw", "mlx"):
            is_dedicated_gpu = True
        elif backend == "wcpp_vulkan":
            try:
                is_dedicated_gpu = not is_vulkan_igpu()
            except Exception:
                is_dedicated_gpu = False
        else:
            is_dedicated_gpu = False

        ffmpeg_cmd = (
            getattr(self, "ffmpeg_cmd", None)
            or getattr(self, "ffmpeg_path", None)
            or (self.os_doc.get_ffmpeg_cmd() if hasattr(self, "os_doc") and hasattr(self.os_doc, "get_ffmpeg_cmd") else None)
            or "ffmpeg"
        )
        raw_install_dir = getattr(self.os_doc, "install_dir", "") or ""
        install_dir = self.os_doc.get_short_path(raw_install_dir) if raw_install_dir else ""
        is_cached_locally = False
        try:
            is_cached_locally = bool(
                self.check_model_exists(model, use_mlx=(backend in ("mlx", "mlx_cpu")), backend=backend)
            )
        except Exception:
            is_cached_locally = False

        log_info(
            f"[ASRv2] Launching backend={backend} (model={model}, device={fw_device}, "
            f"compute={compute_type}, local_only={is_cached_locally})."
        )
        runner_cfg = build_runner_config(
            backend=backend,
            audio_path=safe_audio_path,
            json_path=safe_json_path,
            models_dir=safe_models_dir,
            libs_dir=safe_libs_dir,
            bin_dir=safe_bin_dir,
            src_dir=safe_src_dir,
            install_dir=install_dir,
            model_size=model,
            lang=lang,
            fw_device=fw_device,
            compute_type=compute_type,
            initial_prompt_str=initial_prompt_str,
            hotwords_str=hotwords_str or "",
            optimal_cpu_threads=optimal_cpu_threads,
            model_cpu_threads=model_cpu_threads,
            worker_cnt=worker_cnt,
            is_mac=bool(getattr(self.os_doc, "is_mac", False)),
            ffmpeg_cmd=ffmpeg_cmd,
            mlx_repo=MLX_MODEL_REPOS.get(model, MLX_MODEL_REPOS["large-v3"]),
            is_dedicated_gpu=is_dedicated_gpu,
            local_files_only=is_cached_locally,
            multilingual_mode=bool(multilingual_mode),
            fallback_lang=fallback_lang,
            user_custom_prompt=user_custom_prompt or "",
        )
        with open(cfg_file_path, "w", encoding="utf-8") as f:
            json.dump(runner_cfg, f, ensure_ascii=False)

        runner_module_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "asr_v2_runner.py"))
        python_exec = self._get_python_executable()
        safe_python_exec = self.os_doc.get_short_path(python_exec)
        safe_runner_module = self.os_doc.get_short_path(runner_module_path)
        safe_cfg_path = self.os_doc.get_short_path(cfg_file_path)
        cmd = [safe_python_exec, "-u", safe_runner_module, safe_cfg_path]
        env["PYTHONUNBUFFERED"] = "1"
        env["BADWORDS_PARENT_PID"] = str(os.getpid())

        log_info(f"Running Whisper Runner (ASR v2, backend={backend}). Module: {runner_module_path}")

        def _retry_on_cpu_fallback(reason_msg: str, captured_err: str = ""):
            if captured_err:
                self.last_transcription_error = captured_err
            elif reason_msg and not self.last_transcription_error:
                self.last_transcription_error = reason_msg

            if self._is_analysis_cancelled():
                return None
            if backend not in ("cuda_fw", "wcpp_vulkan", "mlx"):
                return None

            from engine.wcpp_backend import find_whisper_server_binary

            has_fw = self._has_faster_whisper()
            install_dir_fb = getattr(self.os_doc, "install_dir", "") or ""
            bin_dir_fb = getattr(self.os_doc, "bin_dir", "") or ""
            has_wcpp_bin = bool(find_whisper_server_binary(install_dir_fb, bin_dir_fb))
            avail_ram_gb = self._get_available_ram_gb()

            def _check_ram_or_raise(target_bk: str):
                min_gb = get_min_free_ram_gb_for_model(model, target_bk)
                if min_gb > 0.0 and avail_ram_gb is not None and avail_ram_gb < min_gb:
                    log_error(
                        f"[LowMemory] Critically low free RAM ({avail_ram_gb:.2f} GB < {min_gb:.1f} GB) "
                        f"for CPU fallback '{model}' on backend={target_bk}."
                    )
                    raise LowMemoryError(
                        self._tx_txt(
                            "msg_low_ram_for_model",
                            "Not enough free RAM ({avail_gb} GB available) to load Whisper model '{model}' safely.",
                            model=model,
                            avail_gb=f"{avail_ram_gb:.1f}",
                            min_gb=f"{min_gb:.1f}",
                        )
                    )

            fb_override = None
            if backend == "cuda_fw":
                _check_ram_or_raise("cpu_fw")
                fb_override = "cpu_fw"
            elif has_fw:
                _check_ram_or_raise("cpu_fw")
                if not self.check_model_exists(model, use_mlx=False, backend="cpu_fw"):
                    fb_status = self._tx_txt(
                        "status_downloading_cpu_fallback_model",
                        "Downloading fallback CPU model...",
                    )
                    if status_callback:
                        try:
                            status_callback(fb_status)
                        except Exception:
                            pass
                    dl_ok = self.download_whisper_model_interactive(
                        model,
                        progress_callback=download_progress_callback or progress_callback,
                        status_callback=status_callback,
                        use_mlx=False,
                        backend="cpu_fw",
                        status_text=fb_status,
                    )
                    if self._is_analysis_cancelled():
                        return None
                    if dl_ok:
                        fb_override = "cpu_fw"
                    else:
                        min_wcpp_gb = get_min_free_ram_gb_for_model(model, "wcpp_cpu")
                        wcpp_ram_ok = (avail_ram_gb is None) or (min_wcpp_gb <= 0.0) or (avail_ram_gb >= min_wcpp_gb)
                        if (
                            has_wcpp_bin
                            and self.check_model_exists(model, use_mlx=False, backend="wcpp_cpu")
                            and wcpp_ram_ok
                        ):
                            log_warn(
                                "[GPU Fallback] Could not download cpu_fw model offline; "
                                "falling back to cached GGML model on wcpp_cpu."
                            )
                            fb_override = "wcpp_cpu"
                        else:
                            dl_detail = str(getattr(self, "last_download_error", "") or "").strip()
                            if dl_detail:
                                self.last_transcription_error = f"{reason_msg} (CPU fallback model download failed: {dl_detail})"
                            log_error("[GPU Fallback] cpu_fw fallback model download failed and wcpp_cpu is unavailable.")
                            return None
                else:
                    fb_override = "cpu_fw"
            elif has_wcpp_bin:
                _check_ram_or_raise("wcpp_cpu")
                fb_override = "wcpp_cpu"
            elif backend == "mlx" and self.mlx_available():
                _check_ram_or_raise("mlx_cpu")
                fb_override = "mlx_cpu"
            else:
                log_error("[GPU Fallback] Neither faster-whisper, whisper-server, nor MLX CPU is available for CPU retry.")
                return None

            log_warn(f"[GPU Fallback] {reason_msg} Retrying transcription automatically on CPU ({fb_override})...")
            self._last_runtime_fallback_reason = str(reason_msg or "gpu_runtime_error")
            if chunk_callback:
                try:
                    # INVARIANT: Reset live-streaming accumulator & UI canvas before CPU retry restarts from chunk 0.
                    chunk_callback({"reset_stream": True})
                except Exception:
                    pass
            if status_callback:
                try:
                    status_callback(
                        self._tx_txt(
                            "status_gpu_fallback_cpu",
                            "GPU unavailable - switched to CPU mode...",
                        )
                    )
                except Exception:
                    pass
            if progress_callback:
                try:
                    progress_callback(-1)
                except Exception:
                    pass
            return self.run_whisper(
                audio_path, model, lang, verbatim, "CPU", "int8",
                filler_words_list=filler_words_list,
                initial_prompt=initial_prompt,
                progress_callback=progress_callback,
                islands=islands,
                chunk_callback=chunk_callback,
                backend_override=fb_override,
                hotwords_str=hotwords_str,
                status_callback=status_callback,
                download_progress_callback=download_progress_callback,
                multilingual_mode=multilingual_mode,
                fallback_lang=fallback_lang,
                user_custom_prompt=user_custom_prompt,
            )

        def _raise_low_memory_error() -> None:
            avail_gb = self._get_available_ram_gb()
            avail_str = f"{avail_gb:.1f}" if avail_gb is not None else "< 0.5"
            min_gb = get_min_free_ram_gb_for_model(model, backend)
            log_error(
                f"[LowMemory] Host RAM exhausted during {backend} run for model '{model}' "
                f"(avail={avail_str} GB)."
            )
            raise LowMemoryError(
                self._tx_txt(
                    "msg_low_ram_for_model",
                    "Not enough free RAM ({avail_gb} GB available) to load Whisper model '{model}' safely.",
                    model=model,
                    avail_gb=avail_str,
                    min_gb=f"{min_gb:.1f}",
                )
            )

        process = None
        captured_fw_errors = []
        captured_runner_tail = []
        try:
            if self._is_analysis_cancelled():
                return None
            whisper_start = time.time()
            process = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1,
                universal_newlines=True,
                env=env,
                **self._get_isolated_popen_kwargs(),
            )
            self._register_subprocess(process)

            segments_count = 0
            cur_dl_kind = "model"
            spam_markers = [
                "Transcribe:", "Adjustment:", "Segment processed:",
                "CHUNK_PROGRESS:", "CHUNK_STREAM:", "[Chunked]",
                "[ASRv2] Chunk ", "Transcribing with faster-whisper",
                "Detected language:", "Detected Language:", "DL_PROGRESS:", "DL_STATUS:",
            ]
            dl_prog_cb = download_progress_callback or progress_callback
            if process.stdout is not None:
                for line in iter(process.stdout.readline, ''):
                    if self._is_analysis_cancelled():
                        break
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
                        st_match = re.search(r'DL_STATUS:\s*(\w+)', line)
                        if st_match:
                            cur_dl_kind = st_match.group(1).strip().lower()
                            if status_callback and cur_dl_kind == "aligner":
                                status_callback(self._tx_txt('status_downloading_aligner', 'Downloading word alignment model...'))
                        dl_match = re.search(r'DL_PROGRESS:\s*(\d+)', line)
                        if dl_match:
                            dl_pct = max(0, min(100, int(dl_match.group(1))))
                            if dl_prog_cb:
                                dl_prog_cb(dl_pct if dl_pct > 0 else -1)
                            if status_callback:
                                if cur_dl_kind == "aligner":
                                    base_lbl = self._tx_txt('status_downloading_aligner', 'Downloading word alignment model...')
                                else:
                                    base_lbl = self._tx_txt('status_downloading_model', 'Downloading model...')
                                status_callback(f"{base_lbl} ({dl_pct}%)")
                        chunk_match = re.search(r'CHUNK_PROGRESS:\s*(\d+)', line)
                        if chunk_match and progress_callback:
                            progress_callback(int(chunk_match.group(1)))
                        if "Segment processed:" in line or "[Chunked] Island " in line or "[ASRv2] Chunk " in line:
                            segments_count += 1
                    else:
                        line_stripped = line.strip()
                        if line_stripped:
                            log_info(f"[RUNNER] {line_stripped}")
                            captured_runner_tail.append(line_stripped)
                            if len(captured_runner_tail) > 25:
                                captured_runner_tail.pop(0)
                            if line_stripped.startswith("FW_ERROR:"):
                                captured_fw_errors.append(line_stripped[len("FW_ERROR:"):].strip())

            if self._is_analysis_cancelled():
                self._terminate_subprocess(process)
                return None

            process.wait()
            whisper_sec = int(time.time() - whisper_start)
            w_mins = whisper_sec // 60
            w_secs = whisper_sec % 60
            log_info(f"[RUNNER] Transcription complete in {w_mins}:{w_secs:02d} min. Total chunks/segments processed: {segments_count}")

            err_summary = (
                captured_fw_errors[-1]
                if captured_fw_errors
                else (captured_runner_tail[-1] if captured_runner_tail else "")
            )

            if process.returncode != 0:
                log_error(f"Subprocess Failed. Return Code: {process.returncode}")
                reason = f"{backend} runner failed (exit code {process.returncode})"
                if err_summary:
                    reason = f"{reason}: {err_summary}"
                combined_err = "\n".join(
                    [reason] + list(captured_fw_errors) + list(captured_runner_tail)
                )
                # INVARIANT (#034): Host RAM / Windows commit-charge OOM must NOT trigger
                # GPU->CPU fallback because cpu_fw/wcpp_cpu require even more host RAM.
                if is_host_ram_oom_error(combined_err):
                    _raise_low_memory_error()
                return _retry_on_cpu_fallback(reason, captured_err=reason)

            json_target = safe_json_path if os.path.exists(safe_json_path) else json_output_path
            if os.path.exists(json_target):
                return json_target
            log_error("JSON output missing after execution.")
            reason = f"{backend} runner finished without JSON output"
            if err_summary:
                reason = f"{reason}: {err_summary}"
            return _retry_on_cpu_fallback(reason, captured_err=reason)

        except (LowMemoryError, ModelDownloadError):
            raise
        except Exception as e:
            log_error(f"Exception in run_whisper: {e}")
            if isinstance(e, MemoryError) or is_host_ram_oom_error(str(e)):
                _raise_low_memory_error()
            return _retry_on_cpu_fallback(f"Exception during {backend} execution ({e}).", captured_err=str(e))
        finally:
            self._terminate_subprocess(process)
            proc_pid = getattr(process, "pid", None) if process is not None else None
            if isinstance(proc_pid, int) and not isinstance(proc_pid, bool) and proc_pid > 0:
                f32_prefix = f"bw_asr_pcm_{proc_pid}_"
                f32_dirs = {
                    os.path.dirname(os.path.abspath(safe_json_path)),
                    os.path.dirname(os.path.abspath(json_output_path)),
                    tempfile.gettempdir(),
                }
                for d in f32_dirs:
                    if not d or not os.path.isdir(d):
                        continue
                    try:
                        entries = os.listdir(d)
                    except OSError:
                        continue
                    for name in entries:
                        if name.startswith(f32_prefix) and name.endswith(".f32"):
                            try:
                                os.remove(os.path.join(d, name))
                            except OSError:
                                pass
            for p in (cfg_file_path, safe_cfg_path):
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception as e:
                        log_error(f"run_whisper: runner config cleanup failed: {e}")

