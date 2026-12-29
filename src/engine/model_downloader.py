#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: model_downloader.py
ROLE: Core Engine (Permanent AI Model Downloader CLI)
DESCRIPTION:
Standalone, cancellable subprocess module for downloading Whisper models
(faster-whisper CTranslate2, MLX, whisper.cpp GGML), ONNX CTC aligners, and
Silero VAD v6 with clean UTF-8 pure-ASCII progress signals (`DL_STATUS:` /
`DL_PROGRESS:`) and zero dynamically generated script strings.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from typing import Any, Dict, Optional


EXPECTED_WCPP_BYTES: Dict[str, int] = {
    "tiny": 45_000_000,
    "tiny.en": 45_000_000,
    "base": 85_000_000,
    "base.en": 85_000_000,
    "small": 265_000_000,
    "small.en": 265_000_000,
    "medium": 825_000_000,
    "medium.en": 825_000_000,
    "large-v1": 3_095_000_000,
    "large-v2": 3_095_000_000,
    "large-v3": 3_095_000_000,
    "large": 3_095_000_000,
    "large-v3-turbo": 875_000_000,
    "turbo": 875_000_000,
    "distil-large-v3": 850_000_000,
    "distil-large-v2": 850_000_000,
    "distil-medium.en": 450_000_000,
    "distil-small.en": 200_000_000,
}

EXPECTED_MLX_BYTES: Dict[str, int] = {
    "tiny": 45_000_000,
    "tiny.en": 45_000_000,
    "base": 80_000_000,
    "base.en": 80_000_000,
    "small": 260_000_000,
    "small.en": 260_000_000,
    "medium": 800_000_000,
    "medium.en": 800_000_000,
    "large-v1": 1_650_000_000,
    "large-v2": 1_650_000_000,
    "large-v3": 1_750_000_000,
    "large": 1_750_000_000,
    "large-v3-turbo": 900_000_000,
    "turbo": 900_000_000,
    "distil-large-v3": 850_000_000,
    "distil-large-v2": 850_000_000,
    "distil-medium.en": 450_000_000,
    "distil-small.en": 200_000_000,
}

EXPECTED_FW_BYTES: Dict[str, int] = {
    "tiny": 78_000_000,
    "tiny.en": 78_000_000,
    "base": 148_000_000,
    "base.en": 148_000_000,
    "small": 490_000_000,
    "small.en": 490_000_000,
    "medium": 1_540_000_000,
    "medium.en": 1_540_000_000,
    "large-v1": 3_090_000_000,
    "large-v2": 3_090_000_000,
    "large-v3": 3_090_000_000,
    "large": 3_090_000_000,
    "large-v3-turbo": 1_620_000_000,
    "turbo": 1_620_000_000,
    "distil-large-v3": 1_510_000_000,
    "distil-large-v2": 1_510_000_000,
    "distil-medium.en": 790_000_000,
    "distil-small.en": 335_000_000,
}


def get_expected_model_bytes(model_name: str, backend: str = "cpu_fw", use_mlx: bool = False) -> int:
    """Returns approximate download size in bytes for byte-watcher fallback pacing."""
    m = str(model_name or "large-v3").strip().lower()
    if m == "large":
        m = "large-v3"
    bk = str(backend or "").strip().lower()
    if bk in ("wcpp_vulkan", "wcpp_cpu"):
        return int(EXPECTED_WCPP_BYTES.get(m, 1_500_000_000))
    if use_mlx or bk in ("mlx", "mlx_cpu"):
        return int(EXPECTED_MLX_BYTES.get(m, 1_500_000_000))
    return int(EXPECTED_FW_BYTES.get(m, 1_500_000_000))


def disable_windows_hf_symlinks() -> None:
    """Disables HuggingFace symlink creation on non-admin Windows systems."""
    if sys.platform != "win32":
        return
    try:
        import huggingface_hub.file_download as _hf_fd
        _hf_fd.are_symlinks_supported = lambda *a, **kw: False
        if hasattr(_hf_fd, "_are_symlinks_supported_in_dir"):
            _hf_fd._are_symlinks_supported_in_dir.clear()
    except Exception:
        pass


def configure_downloader_env(cfg: Dict[str, Any]) -> None:
    """Sets UTF-8 stdio, cache paths, thread caps, and import paths safely."""
    if sys.platform == "win32":
        try:
            if sys.stdout and hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            if sys.stderr and hasattr(sys.stderr, "reconfigure"):
                sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("veritus.badwords.editor.v4")
        except Exception:
            pass

    models_dir = str(cfg.get("models_dir") or "")
    libs_dir = str(cfg.get("libs_dir") or "")
    src_dir = str(cfg.get("src_dir") or "")

    os.environ["PYTHONUNBUFFERED"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PYTHONUTF8"] = "1"
    os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
    # INVARIANT: Keep native tty/unicode tqdm rendering disabled; emit pure-ASCII DL_PROGRESS lines instead.
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["TQDM_DISABLE"] = "1"
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    if models_dir:
        os.environ["HF_HOME"] = models_dir
        os.environ["XDG_CACHE_HOME"] = models_dir
    os.environ["OMP_NUM_THREADS"] = "2"
    os.environ["OMP_WAIT_POLICY"] = "PASSIVE"
    os.environ["OPENBLAS_NUM_THREADS"] = "2"
    os.environ["MKL_NUM_THREADS"] = "2"
    os.environ["NUMEXPR_NUM_THREADS"] = "2"
    os.environ["VECLIB_MAXIMUM_THREADS"] = "2"

    if libs_dir and os.path.exists(libs_dir) and libs_dir not in sys.path:
        sys.path.insert(0, libs_dir)
    if src_dir and os.path.exists(src_dir) and src_dir not in sys.path:
        sys.path.insert(0, src_dir)


def _start_parent_watchdog() -> None:
    """Exits cleanly if the parent BadWords process dies unexpectedly."""
    ppid_raw = os.environ.get("BADWORDS_PARENT_PID", "").strip()
    if not ppid_raw.isdigit():
        return
    ppid = int(ppid_raw)
    if ppid <= 1:
        return

    def _watch(parent_pid: int) -> None:
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes
                k32 = ctypes.windll.kernel32
                k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                k32.OpenProcess.restype = wintypes.HANDLE
                k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                k32.WaitForSingleObject.restype = wintypes.DWORD
                k32.CloseHandle.argtypes = [wintypes.HANDLE]
                k32.CloseHandle.restype = wintypes.BOOL
                h_parent = k32.OpenProcess(0x00100000, False, parent_pid)
                if h_parent:
                    try:
                        if k32.WaitForSingleObject(h_parent, 0xFFFFFFFF) == 0:
                            os._exit(1)
                    finally:
                        k32.CloseHandle(h_parent)
                    return
            except Exception:
                pass
        while True:
            time.sleep(1.0)
            if os.name != "nt" and os.getppid() != parent_pid:
                os._exit(1)

    t = threading.Thread(target=_watch, args=(ppid,), name="bw-dl-parent-watchdog", daemon=True)
    t.start()


def _start_byte_watcher(
    dl_state: Dict[str, Any],
    emit_fn,
    models_dir: str,
    watch_subdir: str,
    expected_bytes: float,
) -> Optional[threading.Thread]:
    """Starts a fallback byte-growth watcher using POSIX st_blocks to avoid sparse-file 99% jumps."""
    if expected_bytes <= 0 or not models_dir:
        return None
    watch_root = os.path.join(models_dir, watch_subdir) if watch_subdir else models_dir
    shared_blobs = os.path.join(models_dir, "blobs")

    def _loop() -> None:
        base_sz = None
        while not dl_state["stop"]:
            time.sleep(0.5)
            if dl_state["stop"] or dl_state["tqdm_active"]:
                continue
            try:
                total_sz = 0
                for scan_dir in (watch_root, shared_blobs):
                    if not os.path.isdir(scan_dir):
                        continue
                    for root_d, dirs, files in os.walk(scan_dir):
                        dirs[:] = [d for d in dirs if d != "xet"]
                        for fn in files:
                            if fn.endswith((".lock", ".json", ".txt")):
                                continue
                            fp = os.path.join(root_d, fn)
                            try:
                                if os.path.islink(fp):
                                    continue
                                st = os.stat(fp)
                                blocks = getattr(st, "st_blocks", None)
                                if blocks is not None:
                                    sz = min(st.st_size, int(blocks) * 512)
                                else:
                                    sz = st.st_size if st.st_size < expected_bytes * 0.98 else 0
                                total_sz += sz
                            except Exception:
                                pass
                if base_sz is None:
                    base_sz = total_sz
                delta_sz = max(0, total_sz - base_sz)
                if delta_sz > 0:
                    emit_fn(min(99, int((delta_sz * 100.0) / expected_bytes)))
            except Exception:
                pass

    t = threading.Thread(target=_loop, name="bw-dl-byte-watcher", daemon=True)
    t.start()
    return t


def run_download_from_config(cfg: Dict[str, Any]) -> int:
    """Executes the configured model/aligner/VAD download and returns exit code (0=ok, 1=error)."""
    configure_downloader_env(cfg)
    disable_windows_hf_symlinks()
    _start_parent_watchdog()

    kind = str(cfg.get("kind") or "whisper").strip().lower()
    models_dir = str(cfg.get("models_dir") or "")

    dl_state: Dict[str, Any] = {
        "last_pct": -1,
        "tqdm_active": False,
        "stop": False,
        "file_bars": {},
        "transfer_bars": {},
        "lock": threading.Lock(),
    }

    def _emit_pct(pct: int) -> None:
        p = max(0, min(100, int(pct)))
        if p > dl_state["last_pct"]:
            dl_state["last_pct"] = p
            print(f"DL_PROGRESS: {p}", flush=True)

    try:
        if kind == "aligner":
            from engine.asr_v2 import ensure_onnx_aligner_model
            lang = cfg.get("lang")
            timeout_s = float(cfg.get("timeout_s") or 12.0)
            print("DL-START: Target dir " + models_dir, flush=True)
            res_dir = ensure_onnx_aligner_model(lang, models_dir, timeout_s=timeout_s)
            if not res_dir:
                raise RuntimeError(f"Failed to download ONNX aligner model for lang={lang!r}")
            _emit_pct(100)
            print("Download Complete.", flush=True)
            return 0

        if kind == "silero_vad":
            from engine.asr_v2 import ensure_silero_vad_onnx
            print("DL-START: Target dir " + models_dir, flush=True)
            res_path = ensure_silero_vad_onnx(models_dir, download_if_missing=True)
            if not res_path:
                raise RuntimeError("Failed to download Silero VAD ONNX model")
            _emit_pct(100)
            print("Download Complete.", flush=True)
            return 0

        if kind == "lid":
            from engine.language_id import ensure_lid_model
            timeout_s = float(cfg.get("timeout_s") or 15.0)
            print("DL-START: Target dir " + models_dir, flush=True)
            res_dir = ensure_lid_model(models_dir, timeout_s=timeout_s)
            if not res_dir:
                raise RuntimeError("Failed to download language detection ONNX model")
            _emit_pct(100)
            print("Download Complete.", flush=True)
            return 0

        # Default: Whisper model download across cuda_fw / cpu_fw / wcpp_vulkan / wcpp_cpu / mlx / mlx_cpu
        from engine.hf_progress import make_silent_tqdm_class

        model_name = str(cfg.get("model_name") or "large-v3")
        backend = str(cfg.get("backend") or "cpu_fw")
        use_mlx = bool(cfg.get("use_mlx", False)) or (backend in ("mlx", "mlx_cpu"))
        is_wcpp = backend in ("wcpp_vulkan", "wcpp_cpu")
        watch_subdir = str(cfg.get("watch_subdir") or "")
        expected_bytes = float(
            cfg.get("expected_bytes") or get_expected_model_bytes(model_name, backend=backend, use_mlx=use_mlx)
        )

        _SilentTqdm = make_silent_tqdm_class(
            dl_state,
            _emit_pct,
            expected_bytes=expected_bytes,
            main_threshold=10_000_000.0,
            min_byte_total=1024 * 1024.0,
        )
        _start_byte_watcher(dl_state, _emit_pct, models_dir, watch_subdir, expected_bytes)

        print("DL-START: Target dir " + models_dir, flush=True)
        if is_wcpp:
            from engine.wcpp_backend import ensure_wcpp_model_file
            print(f"Downloading ggml {model_name}...", flush=True)
            res_path = ensure_wcpp_model_file(model_name, models_dir)
            if not res_path:
                raise RuntimeError("Failed to download GGML model file")
        elif use_mlx:
            from huggingface_hub import snapshot_download
            mlx_repo = str(cfg.get("mlx_repo") or "mlx-community/whisper-large-v3-mlx")
            print(f"Downloading {mlx_repo}...", flush=True)
            snapshot_download(mlx_repo, cache_dir=models_dir, tqdm_class=_SilentTqdm)
        else:
            from huggingface_hub import snapshot_download
            fw_repo = str(cfg.get("fw_repo") or f"Systran/faster-whisper-{model_name}")
            print(f"Downloading {model_name}...", flush=True)
            try:
                snapshot_download(
                    fw_repo,
                    cache_dir=models_dir,
                    allow_patterns=[
                        "config.json",
                        "preprocessor_config.json",
                        "model.bin",
                        "tokenizer.json",
                        "vocabulary.*",
                    ],
                    tqdm_class=_SilentTqdm,
                )
            except Exception:
                from faster_whisper import download_model
                download_model(model_name, cache_dir=models_dir)

        dl_state["stop"] = True
        _emit_pct(100)
        print("Download Complete.", flush=True)
        return 0
    except Exception as exc:
        dl_state["stop"] = True
        print(f"Error: {exc}", flush=True)
        traceback.print_exc()
        return 1
    finally:
        dl_state["stop"] = True


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("Error: Missing download config JSON path", flush=True)
        return 2
    cfg_path = args[0]
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception as exc:
        print(f"Error: Failed to read download config: {exc}", flush=True)
        return 2
    return run_download_from_config(cfg)


if __name__ == "__main__":
    sys.exit(main())
