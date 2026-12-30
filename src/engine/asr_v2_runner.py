#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: asr_v2_runner.py
ROLE: Core Engine (Permanent ASR v2 Subprocess Runner)
DESCRIPTION:
Unified permanent subprocess runner for ASR v2 across all production backends:
  - cuda_fw:     NVIDIA GPU via faster-whisper CUDA + async CPU ONNX aligner
  - cpu_fw:      CPU primary via faster-whisper CPU int8 + synchronous CPU ONNX aligner
  - wcpp_vulkan: Discrete AMD/Intel GPU >= 6 GB VRAM via whisper-server Vulkan + ONNX aligner
  - wcpp_cpu:    Emergency CPU fallback via whisper-server -ng + synchronous ONNX aligner
  - mlx:         Apple Silicon GPU via mlx-whisper + async CPU ONNX aligner
  - mlx_cpu:     Apple Silicon CPU fallback via mlx.core.cpu + synchronous ONNX aligner

Replaces the legacy dynamically-glued `fw_runner_*.py` string generator with a
syntax-checked, JSON-configured module supporting offline-first local cache loading,
Unicode/non-ASCII paths, parent-death watchdogs, and structured error reporting.
"""

from __future__ import annotations

import atexit
import importlib.util
import json
import os
import signal
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple


def build_runner_config(
    *,
    backend: str,
    audio_path: str,
    json_path: str,
    models_dir: str,
    libs_dir: str,
    bin_dir: str,
    src_dir: str,
    install_dir: str,
    model_size: str,
    lang: Optional[str],
    fw_device: str,
    compute_type: str,
    initial_prompt_str: str,
    hotwords_str: str,
    optimal_cpu_threads: int,
    model_cpu_threads: int,
    worker_cnt: int,
    is_mac: bool,
    ffmpeg_cmd: str = "ffmpeg",
    mlx_repo: str = "",
    is_dedicated_gpu: Optional[bool] = None,
    local_files_only: bool = False,
    multilingual_mode: bool = False,
    fallback_lang: Optional[str] = None,
    user_custom_prompt: str = "",
) -> Dict[str, Any]:
    """Builds a JSON-serializable configuration dict for `asr_v2_runner.py`."""
    is_gpu_backend = backend in ("cuda_fw", "wcpp_vulkan", "mlx")
    if is_dedicated_gpu is None:
        if backend in ("cuda_fw", "mlx"):
            use_async_align = True
        elif backend == "wcpp_vulkan":
            try:
                from engine.wcpp_backend import is_vulkan_igpu
                use_async_align = not is_vulkan_igpu()
            except Exception:
                use_async_align = False
        else:
            use_async_align = False
    else:
        use_async_align = bool(is_dedicated_gpu) and is_gpu_backend

    raw_lang = lang if (lang and str(lang).lower() not in ("auto", "none")) else None

    return {
        "backend": str(backend),
        "audio_path": str(audio_path),
        "json_path": str(json_path),
        "models_dir": str(models_dir),
        "libs_dir": str(libs_dir),
        "bin_dir": str(bin_dir),
        "src_dir": str(src_dir),
        "install_dir": str(install_dir),
        "model_size": str(model_size),
        "lang": raw_lang,
        "fw_device": str(fw_device),
        "compute_type": str(compute_type),
        "initial_prompt_str": str(initial_prompt_str or ""),
        "hotwords_str": str(hotwords_str or ""),
        "optimal_cpu_threads": int(optimal_cpu_threads),
        "model_cpu_threads": int(model_cpu_threads),
        "worker_cnt": int(worker_cnt),
        "is_mac": bool(is_mac),
        "ffmpeg_cmd": str(ffmpeg_cmd or "ffmpeg"),
        "mlx_repo": str(mlx_repo or ""),
        "is_gpu_mode": bool(is_gpu_backend),
        "use_async_align": bool(use_async_align),
        "local_files_only": bool(local_files_only),
        "multilingual_mode": bool(multilingual_mode),
        "fallback_lang": str(fallback_lang or ""),
        "user_custom_prompt": str(user_custom_prompt or ""),
    }


def apply_cuda_dll_preinit(libs_dir: str, fw_device: str) -> None:
    """
    Dynamically discovers NVIDIA cuBLAS/cuDNN/NVRTC/runtime libraries ONLY when
    `fw_device == 'cuda'`.
    # INVARIANT: In CPU mode, CUDA DLLs must NEVER be injected or loaded,
    preventing SEH 0xC0000005 crashes on non-NVIDIA or broken-driver PCs.
    """
    if fw_device != "cuda":
        return

    if sys.platform.startswith("win"):
        cuda_dirs: List[str] = []
        sp_candidates = [
            libs_dir,
            os.path.join(os.path.dirname(sys.executable), "Lib", "site-packages"),
            os.path.join(os.path.dirname(os.path.dirname(sys.executable)), "Lib", "site-packages"),
        ] + [p for p in sys.path if p]
        for sp in sp_candidates:
            if not sp or not os.path.isdir(sp):
                continue
            nv_dir = os.path.join(sp, "nvidia")
            if os.path.isdir(nv_dir):
                for sub in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
                    b = os.path.join(nv_dir, sub, "bin")
                    if os.path.isdir(b):
                        ab = os.path.abspath(b)
                        if ab not in cuda_dirs:
                            cuda_dirs.append(ab)
            t_lib = os.path.join(sp, "torch", "lib")
            if os.path.isdir(t_lib):
                at = os.path.abspath(t_lib)
                if at not in cuda_dirs:
                    cuda_dirs.append(at)
            b_cand = os.path.join(sp, "bin")
            if os.path.isdir(b_cand):
                ac = os.path.abspath(b_cand)
                if ac not in cuda_dirs:
                    cuda_dirs.append(ac)
        if cuda_dirs:
            os.environ["PATH"] = os.pathsep.join(cuda_dirs) + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                for d in cuda_dirs:
                    try:
                        os.add_dll_directory(d)
                    except Exception:
                        pass
    elif sys.platform.startswith("linux"):
        sp_candidates = [libs_dir] + [p for p in sys.path if p]
        so_dirs: List[str] = []
        for sp in sp_candidates:
            if not sp or not os.path.isdir(sp):
                continue
            nv_dir = os.path.join(sp, "nvidia")
            if os.path.isdir(nv_dir):
                for root_d, dirs, _files in os.walk(nv_dir):
                    if "lib" in dirs:
                        p = os.path.abspath(os.path.join(root_d, "lib"))
                        if p not in so_dirs:
                            so_dirs.append(p)
        if so_dirs:
            cur = os.environ.get("LD_LIBRARY_PATH", "")
            os.environ["LD_LIBRARY_PATH"] = ":".join(so_dirs) + ((":" + cur) if cur else "")


def apply_pyav19_compat() -> None:
    """
    PyAV 19 removed `metadata_errors` kwarg from `av.open()`, while faster-whisper <= 1.2.1
    still passes it in `decode_audio()` (GitHub Issue #7).
    """
    try:
        import av as _av
        _av_open_orig = _av.open
        if getattr(_av_open_orig, "_bw_compat_wrapped", False):
            return

        def _av_open_compat(*args, **kwargs):
            try:
                return _av_open_orig(*args, **kwargs)
            except TypeError:
                if "metadata_errors" not in kwargs:
                    raise
                kwargs.pop("metadata_errors")
                return _av_open_orig(*args, **kwargs)

        _av_open_compat._bw_compat_wrapped = True
        _av.open = _av_open_compat
    except Exception:
        pass


def disable_windows_hf_symlinks() -> None:
    """Disables HuggingFace symlink creation on Windows non-admin accounts."""
    if sys.platform != "win32":
        return
    try:
        import huggingface_hub.file_download as _hf_fd
        _hf_fd.are_symlinks_supported = lambda *a, **kw: False
        if hasattr(_hf_fd, "_are_symlinks_supported_in_dir"):
            _hf_fd._are_symlinks_supported_in_dir.clear()
    except Exception:
        pass


def configure_runner_env(cfg: Dict[str, Any]) -> None:
    """Configures UTF-8 stdio, thread caps, PATH, sys.path, and compatibility shims."""
    if sys.platform == "win32":
        try:
            if sys.stdout and hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            if sys.stderr and hasattr(sys.stderr, "reconfigure"):
                sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    bin_dir = str(cfg.get("bin_dir") or "")
    models_dir = str(cfg.get("models_dir") or "")
    libs_dir = str(cfg.get("libs_dir") or "")
    src_dir = str(cfg.get("src_dir") or "")
    opt_threads = str(cfg.get("optimal_cpu_threads", 4))
    is_mac = bool(cfg.get("is_mac", False))

    if bin_dir:
        os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PYTHONUTF8"] = "1"
    os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
    os.environ["OMP_WAIT_POLICY"] = "PASSIVE"
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    if models_dir:
        os.environ["HF_HOME"] = models_dir
    os.environ["OMP_NUM_THREADS"] = opt_threads
    os.environ["MKL_NUM_THREADS"] = opt_threads
    os.environ["OPENBLAS_NUM_THREADS"] = opt_threads
    os.environ["NUMEXPR_NUM_THREADS"] = opt_threads
    if is_mac:
        os.environ["VECLIB_MAXIMUM_THREADS"] = opt_threads

    if libs_dir and os.path.exists(libs_dir) and libs_dir not in sys.path:
        sys.path.insert(0, libs_dir)
    if src_dir and os.path.exists(src_dir) and src_dir not in sys.path:
        sys.path.insert(0, src_dir)

    apply_cuda_dll_preinit(libs_dir, str(cfg.get("fw_device") or "cpu"))
    apply_pyav19_compat()
    disable_windows_hf_symlinks()


def _start_parent_watchdog(stop_cb) -> None:
    """Terminates the runner and any active whisper-server if parent BadWords exits."""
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
                        rc_w = k32.WaitForSingleObject(h_parent, 0xFFFFFFFF)
                        if rc_w == 0:
                            stop_cb()
                            os._exit(1)
                    finally:
                        k32.CloseHandle(h_parent)
                    return
            except Exception:
                pass
        while True:
            time.sleep(1.0)
            if os.name != "nt" and os.getppid() != parent_pid:
                stop_cb()
                os._exit(1)

    t = threading.Thread(target=_watch, args=(ppid,), name="bw-parent-watchdog", daemon=True)
    t.start()


def run_asr_v2_from_config(cfg: Dict[str, Any]) -> int:
    """Runs the unified ASR v2 transcription + ONNX alignment pipeline from `cfg`."""
    configure_runner_env(cfg)

    audio_state: Dict[str, Any] = {"arr": None, "mm_path": None}
    stop_cb = None
    prev_sig_handlers: Dict[int, Any] = {}

    def _cleanup_memmap() -> None:
        arr = audio_state.get("arr")
        mm_p = audio_state.get("mm_path")
        audio_state["arr"] = None
        if arr is not None or mm_p:
            try:
                from engine.asr_v2 import close_audio_memmap
                close_audio_memmap(arr, mm_p)
            except Exception:
                if mm_p and os.path.exists(mm_p):
                    try:
                        os.remove(mm_p)
                    except OSError:
                        pass

    try:
        import numpy as np
        from engine.asr_v2 import (
            decode_audio_16k,
            build_silero_vad_chunks,
            compute_speech_rms_p85,
            Wav2Vec2OnnxAligner,
            ensure_onnx_aligner_model,
            apply_whisper_bias_compensation,
            find_uncovered_vad_gaps,
            detect_hallucination_loop_spans,
            filter_phantom_and_unintelligible_segment,
            dedup_phantom_echo_words,
            normalize_language_code,
        )

        backend = str(cfg.get("backend") or "cpu_fw")
        model_size = str(cfg.get("model_size") or "large-v3")
        target_device = str(cfg.get("fw_device") or "cpu")
        target_compute = str(cfg.get("compute_type") or "int8")
        raw_lang = cfg.get("lang")
        lang_arg = normalize_language_code(raw_lang) if raw_lang else None
        initial_prompt_str = str(cfg.get("initial_prompt_str") or "")
        hotwords_str = str(cfg.get("hotwords_str") or "")
        models_dir = str(cfg.get("models_dir") or "")
        install_dir = str(cfg.get("install_dir") or "")
        bin_dir = str(cfg.get("bin_dir") or "")
        ffmpeg_cmd = str(cfg.get("ffmpeg_cmd") or "ffmpeg")
        mlx_repo = str(cfg.get("mlx_repo") or "")
        audio_path = str(cfg.get("audio_path") or "")
        json_path = str(cfg.get("json_path") or "")
        model_cpu_threads = int(cfg.get("model_cpu_threads", 4))
        worker_cnt = int(cfg.get("worker_cnt", 1))
        is_gpu_mode = bool(cfg.get("is_gpu_mode", backend in ("cuda_fw", "wcpp_vulkan", "mlx")))
        use_async_align = bool(cfg.get("use_async_align", False))
        local_files_only = bool(cfg.get("local_files_only", False))
        multilingual_mode = bool(cfg.get("multilingual_mode", False))
        fallback_lang = normalize_language_code(cfg.get("fallback_lang")) or "en"
        user_custom_prompt = str(cfg.get("user_custom_prompt") or "")

        mm_base_dir = os.path.dirname(os.path.abspath(json_path)) if json_path else tempfile.gettempdir()
        if not mm_base_dir:
            mm_base_dir = tempfile.gettempdir()
        try:
            os.makedirs(mm_base_dir, exist_ok=True)
        except OSError:
            mm_base_dir = tempfile.gettempdir()
        pcm_memmap_path = os.path.join(
            mm_base_dir,
            f"bw_asr_pcm_{os.getpid()}_{int(time.time() * 1000)}.f32",
        )
        audio_state["mm_path"] = pcm_memmap_path

        srv_state: Dict[str, Any] = {
            "srv": None,
            "backend": backend,
            "is_gpu": is_gpu_mode,
            "use_async_align": use_async_align,
        }

        def _stop_active_server() -> None:
            s = srv_state.get("srv")
            if s is not None:
                srv_state["srv"] = None
                try:
                    s.stop()
                except Exception:
                    pass
            _cleanup_memmap()

        # INVARIANT (#034): Cleanup callback, signal handlers, and parent watchdog MUST be
        # registered before decode_audio_16k() so cancelling mid-decode cleans up
        # multi-hundred-MB .f32 memmap files.
        atexit.register(_stop_active_server)
        stop_cb = _stop_active_server

        def _on_term_signal(_signum, _frame) -> None:
            _stop_active_server()
            raise SystemExit(1)

        for sig_name in ("SIGTERM", "SIGINT"):
            sig_val = getattr(signal, sig_name, None)
            if sig_val is not None:
                try:
                    prev_sig_handlers[sig_val] = signal.signal(sig_val, _on_term_signal)
                except Exception:
                    pass

        _start_parent_watchdog(_stop_active_server)

        t_start_all = time.perf_counter()
        print("[ASRv2] Decoding raw 16kHz audio...", flush=True)
        audio_array = decode_audio_16k(
            audio_path,
            ffmpeg_cmd=ffmpeg_cmd,
            memmap_path=pcm_memmap_path,
        )
        audio_state["arr"] = audio_array
        total_dur = max(0.1, len(audio_array) / 16000.0)
        speech_p85_db = compute_speech_rms_p85(audio_array, sr=16000)
        chunks, vad_intervals = build_silero_vad_chunks(
            audio_array, sr=16000, min_dur=8.0, max_dur=22.0, models_dir=models_dir
        )

        # Standard 8-22s Silero VAD chunks are preserved unchanged for BOTH single-language
        # and Multilingual (shared-encoder) modes.
        chunk_lang_meta: List[Dict[str, Any]] = []
        aligner_cache: Dict[str, Wav2Vec2OnnxAligner] = {}
        used_aligner_families = set()
        mlx_holder: Dict[str, Any] = {}
        total_chunks = len(chunks)
        if multilingual_mode:
            if backend not in ("cuda_fw", "mlx", "cpu_fw", "mlx_cpu"):
                raise RuntimeError(
                    f"Multilingual shared-encoder mode is not supported on backend={backend!r} "
                    "(requires NVIDIA CUDA or Apple Silicon MLX)."
                )
            print(
                f"[ASRv2] Built {total_chunks} Silero VAD chunk(s) for shared-encoder Multilingual mode "
                f"(fallback={fallback_lang}, speech_p85={speech_p85_db:.1f} dB).",
                flush=True,
            )
        else:
            print(
                f"[ASRv2] Built {total_chunks} Silero VAD chunk(s), {len(vad_intervals)} island(s) "
                f"(speech_p85={speech_p85_db:.1f} dB).",
                flush=True,
            )

        # Preload ONNX aligner(s) once into CPU RAM
        preloaded_aligner = None
        if multilingual_mode:
            # Preload fallback aligner immediately; secondary family (en vs mms_fa) lazy-loads if needed
            fb_fam = "en" if fallback_lang == "en" else "mms_fa"
            ensure_onnx_aligner_model(fallback_lang, models_dir, timeout_s=12.0)
            al_obj = Wav2Vec2OnnxAligner(lang=fallback_lang, models_dir=models_dir, preroll_s=0.025)
            aligner_cache[fb_fam] = al_obj
            print(
                f"[ASRv2] Preloaded ONNX aligner family={fb_fam} (fallback_lang={fallback_lang}, available={al_obj.available}).",
                flush=True,
            )
        elif lang_arg:
            ensure_onnx_aligner_model(lang_arg, models_dir, timeout_s=12.0)
            preloaded_aligner = Wav2Vec2OnnxAligner(lang=lang_arg, models_dir=models_dir, preroll_s=0.025)
            print(
                f"[ASRv2] Preloaded ONNX aligner (lang={lang_arg}, available={preloaded_aligner.available}).",
                flush=True,
            )

        fw_model = None
        mlx_model_path = None
        wcpp_model_path = None
        wcpp_bin = None
        use_dtw_flag = False

        t_load_start = time.perf_counter()
        if backend in ("cuda_fw", "cpu_fw"):
            from faster_whisper import WhisperModel
            print(
                f"[ASRv2] Loading Faster-Whisper {model_size} on {target_device} ({target_compute}, local_only={local_files_only})...",
                flush=True,
            )
            # INVARIANT (Decision 5A): Prefer local_files_only=True when model is already cached
            # so offline / firewalled starts perform zero HuggingFace network calls.
            try:
                fw_model = WhisperModel(
                    model_size,
                    device=target_device,
                    compute_type=target_compute,
                    cpu_threads=model_cpu_threads,
                    num_workers=worker_cnt,
                    download_root=models_dir,
                    local_files_only=local_files_only,
                )
            except Exception as local_err:
                if local_files_only:
                    print(
                        f"[ASRv2] Local-only load for {model_size} failed ({local_err}); retrying online lookup...",
                        flush=True,
                    )
                    fw_model = WhisperModel(
                        model_size,
                        device=target_device,
                        compute_type=target_compute,
                        cpu_threads=model_cpu_threads,
                        num_workers=worker_cnt,
                        download_root=models_dir,
                        local_files_only=False,
                    )
                else:
                    raise
        elif backend in ("mlx", "mlx_cpu"):
            from huggingface_hub import snapshot_download
            import mlx_whisper  # noqa: F401
            if backend == "mlx_cpu":
                import mlx.core as mx
                mx.set_default_device(mx.cpu)
                print(f"[ASRv2] Loading Apple Silicon MLX model {mlx_repo} on CPU...", flush=True)
            else:
                print(f"[ASRv2] Loading Apple Silicon MLX model {mlx_repo}...", flush=True)
            # INVARIANT (Decision 5A): Prefer local_files_only=True when cached so Apple Silicon
            # works 100% offline with zero HuggingFace network calls or progress-bar noise.
            if local_files_only:
                try:
                    mlx_model_path = snapshot_download(
                        mlx_repo, cache_dir=models_dir, local_files_only=True
                    )
                except Exception as local_mlx_err:
                    print(
                        f"[ASRv2] Local-only MLX lookup failed ({local_mlx_err}); retrying online lookup...",
                        flush=True,
                    )
                    mlx_model_path = snapshot_download(mlx_repo, cache_dir=models_dir)
            else:
                mlx_model_path = snapshot_download(mlx_repo, cache_dir=models_dir)
        elif backend in ("wcpp_vulkan", "wcpp_cpu"):
            from engine.wcpp_backend import (
                find_whisper_server_binary,
                ensure_wcpp_model_file,
                WhisperCppServer,
            )
            wcpp_bin = find_whisper_server_binary(install_dir=install_dir, bin_dir=bin_dir)
            if not wcpp_bin:
                raise RuntimeError("whisper-server binary not found in bin/whisper_cpp")
            wcpp_model_path = ensure_wcpp_model_file(model_size, models_dir)
            if not wcpp_model_path:
                raise RuntimeError(f"whisper.cpp model file missing for {model_size}")
            use_vk = backend == "wcpp_vulkan"
            use_dtw_flag = preloaded_aligner is not None and not preloaded_aligner.available
            srv_lang = lang_arg
            srv_no_lang_probs = bool(lang_arg)
            wcpp_srv = WhisperCppServer(
                server_bin=wcpp_bin,
                model_path=wcpp_model_path,
                model_name=model_size,
                use_gpu=use_vk,
                threads=model_cpu_threads,
                use_dtw=use_dtw_flag,
                lang=srv_lang,
                no_language_probabilities=srv_no_lang_probs,
            )
            try:
                load_dt = wcpp_srv.start()
                srv_state["srv"] = wcpp_srv
                print(
                    f"[ASRv2] whisper-server ({'Vulkan' if use_vk else 'CPU'}) ready in {load_dt:.2f}s.",
                    flush=True,
                )
            except Exception as vk_err:
                if use_vk:
                    wcpp_srv.stop()
                    if importlib.util.find_spec("faster_whisper") is not None:
                        print(
                            f"[ASRv2] Vulkan whisper-server failed ({vk_err}); handing off to parent cpu_fw fallback...",
                            flush=True,
                        )
                        raise
                    print(
                        f"[ASRv2] Vulkan whisper-server failed ({vk_err}); falling back to whisper.cpp CPU (-ng)...",
                        flush=True,
                    )
                    wcpp_srv = WhisperCppServer(
                        server_bin=wcpp_bin,
                        model_path=wcpp_model_path,
                        model_name=model_size,
                        use_gpu=False,
                        threads=model_cpu_threads,
                        use_dtw=use_dtw_flag,
                        lang=srv_lang,
                        no_language_probabilities=srv_no_lang_probs,
                    )
                    wcpp_srv.start()
                    srv_state["srv"] = wcpp_srv
                    srv_state["backend"] = "wcpp_cpu"
                    srv_state["is_gpu"] = False
                    srv_state["use_async_align"] = False
                else:
                    raise

        t_load_s = max(0.0, time.perf_counter() - t_load_start)
        timing_acc = {"infer": 0.0, "align": 0.0}

        def _run_slice_raw(
            s_t: float,
            e_t: float,
            keep_s: float,
            keep_e: float,
            is_last: bool,
            cur_lang: Optional[str],
            prompt_s: str,
            hot_s: str,
        ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
            s_idx = max(0, int(round(s_t * 16000)))
            e_idx = min(len(audio_array), int(round(e_t * 16000)))
            chunk_audio = np.array(audio_array[s_idx:e_idx], dtype=np.float32, copy=True)
            if len(chunk_audio) < 400:
                return [], cur_lang

            cur_backend = srv_state["backend"]
            if cur_backend in ("cuda_fw", "cpu_fw"):
                tx_kwargs: Dict[str, Any] = dict(
                    beam_size=1,
                    patience=1.0,
                    language=cur_lang,
                    initial_prompt=prompt_s or None,
                    condition_on_previous_text=False,
                    vad_filter=False,
                    temperature=0.0,
                    no_speech_threshold=0.70,
                    log_prob_threshold=-0.85,
                    compression_ratio_threshold=2.6,
                    no_repeat_ngram_size=0,
                    word_timestamps=True,
                )
                if hot_s:
                    tx_kwargs["hotwords"] = hot_s
                segs_gen, info = fw_model.transcribe(chunk_audio, **tx_kwargs)
                det_l = getattr(info, "language", None) or cur_lang
                det_l = normalize_language_code(det_l) or det_l
                words_out: List[Dict[str, Any]] = []
                for seg in segs_gen:
                    if not seg.words:
                        continue
                    seg_kept = []
                    for w in seg.words:
                        ws = float(w.start) + s_t
                        we = max(ws + 0.04, float(w.end) + s_t)
                        mid = 0.5 * (ws + we)
                        if (keep_s <= mid < keep_e) or (is_last and mid >= keep_s):
                            seg_kept.append({
                                "word": w.word,
                                "start": round(ws, 4),
                                "end": round(we, 4),
                                "probability": float(getattr(w, "probability", 1.0)),
                            })
                    seg_kept = filter_phantom_and_unintelligible_segment(seg_kept)
                    if seg_kept:
                        words_out.extend(seg_kept)
                return words_out, det_l

            if cur_backend in ("mlx", "mlx_cpu"):
                import mlx_whisper
                combined_prompt = (
                    f"{hot_s}... {prompt_s}" if (hot_s and prompt_s) else (hot_s or prompt_s or None)
                )
                res = mlx_whisper.transcribe(
                    chunk_audio,
                    path_or_hf_repo=mlx_model_path,
                    language=cur_lang,
                    initial_prompt=combined_prompt,
                    condition_on_previous_text=False,
                    temperature=0.0,
                    no_speech_threshold=0.70,
                    logprob_threshold=-0.85,
                    compression_ratio_threshold=2.6,
                    word_timestamps=True,
                    verbose=None,
                )
                det_l = res.get("language") or cur_lang
                det_l = normalize_language_code(det_l) or det_l
                words_out = []
                for seg in res.get("segments", []):
                    raw_w = seg.get("words") or []
                    seg_kept = []
                    for w in raw_w:
                        ws = float(w.get("start", 0.0)) + s_t
                        we = max(ws + 0.04, float(w.get("end", ws)) + s_t)
                        mid = 0.5 * (ws + we)
                        if (keep_s <= mid < keep_e) or (is_last and mid >= keep_s):
                            seg_kept.append({
                                "word": w.get("word", ""),
                                "start": round(ws, 4),
                                "end": round(we, 4),
                                "probability": float(w.get("probability", 1.0)),
                            })
                    seg_kept = filter_phantom_and_unintelligible_segment(seg_kept)
                    if seg_kept:
                        words_out.extend(seg_kept)
                return words_out, det_l

            # whisper.cpp (Vulkan or CPU -ng)
            combined_prompt = f"{hot_s}... {prompt_s}" if (hot_s and prompt_s) else (hot_s or prompt_s or "")
            try:
                raw_words, det_l = srv_state["srv"].transcribe_chunk(
                    chunk_audio,
                    offset_s=s_t,
                    lang=cur_lang,
                    prompt_str=combined_prompt,
                    filter_fn=filter_phantom_and_unintelligible_segment,
                )
            except Exception as srv_err:
                if cur_backend == "wcpp_vulkan":
                    print(
                        f"[ASRv2] whisper-server Vulkan inference failed ({srv_err}); retrying on CPU (-ng)...",
                        flush=True,
                    )
                    from engine.wcpp_backend import WhisperCppServer
                    srv_state["srv"].stop()
                    wcpp_cpu_srv = WhisperCppServer(
                        server_bin=wcpp_bin,
                        model_path=wcpp_model_path,
                        model_name=model_size,
                        use_gpu=False,
                        threads=model_cpu_threads,
                        use_dtw=use_dtw_flag,
                        lang=lang_arg,
                        no_language_probabilities=bool(lang_arg),
                    )
                    wcpp_cpu_srv.start()
                    srv_state["srv"] = wcpp_cpu_srv
                    srv_state["backend"] = "wcpp_cpu"
                    srv_state["is_gpu"] = False
                    srv_state["use_async_align"] = False
                    raw_words, det_l = wcpp_cpu_srv.transcribe_chunk(
                        chunk_audio,
                        offset_s=s_t,
                        lang=cur_lang,
                        prompt_str=combined_prompt,
                        filter_fn=filter_phantom_and_unintelligible_segment,
                    )
                else:
                    raise
            kept = []
            for w in raw_words:
                mid = 0.5 * (w["start"] + w["end"])
                if (keep_s <= mid < keep_e) or (is_last and mid >= keep_s):
                    kept.append(w)
            det_l = normalize_language_code(det_l) or det_l
            return kept, det_l

        def _run_slice(s_t, e_t, keep_s, keep_e, is_last, cur_lang, prompt_s, hot_s):
            t0 = time.perf_counter()
            try:
                return _run_slice_raw(s_t, e_t, keep_s, keep_e, is_last, cur_lang, prompt_s, hot_s)
            finally:
                timing_acc["infer"] += max(0.0, time.perf_counter() - t0)

        detected_lang = fallback_lang if multilingual_mode else (lang_arg or "en")
        lang_word_counts: Dict[str, int] = {}
        align_state: Dict[str, Any] = {
            "aligner": preloaded_aligner,
            "used_onnx": bool(preloaded_aligner and preloaded_aligner.available),
            "last_word_end": 0.0,
            "all_words": [],
            "stream_seq": 0,
        }

        def _align_and_emit_chunk(chunk_words, det_lang_for_chunk, keep_e_for_pct) -> None:
            if not chunk_words:
                return
            words_sorted = sorted(chunk_words, key=lambda x: (x["start"], x["end"]))
            if multilingual_mode:
                # Group consecutive words by their exact tagged language so mixed
                # intra-chunk spans align 'en' with wav2vec2 and non-'en' with mms_fa.
                lang_runs: List[Tuple[str, List[Dict[str, Any]]]] = []
                for w in words_sorted:
                    wl = normalize_language_code(w.get("lang")) or det_lang_for_chunk
                    if wl.lower() in ("auto", "none", "multilingual"):
                        wl = det_lang_for_chunk
                    if lang_runs and lang_runs[-1][0] == wl:
                        lang_runs[-1][1].append(w)
                    else:
                        lang_runs.append((wl, [w]))

                words_proc: List[Dict[str, Any]] = []
                for run_lang, run_words in lang_runs:
                    fam = "en" if run_lang == "en" else "mms_fa"
                    cur_aligner = aligner_cache.get(fam)
                    if cur_aligner is None:
                        ensure_onnx_aligner_model(run_lang, models_dir, timeout_s=12.0)
                        cur_aligner = Wav2Vec2OnnxAligner(
                            lang=run_lang, models_dir=models_dir, preroll_s=0.025
                        )
                        aligner_cache[fam] = cur_aligner
                    t_al0 = time.perf_counter()
                    run_aligned, used_onnx = cur_aligner.align_words(
                        run_words, audio_array, sr=16000, lang=run_lang
                    )
                    timing_acc["align"] += max(0.0, time.perf_counter() - t_al0)
                    if used_onnx:
                        align_state["used_onnx"] = True
                        used_aligner_families.add(fam)
                    else:
                        run_aligned = apply_whisper_bias_compensation(run_aligned, total_dur=total_dur)
                    for aw in run_aligned:
                        aw["lang"] = run_lang
                    words_proc.extend(run_aligned)
            else:
                words_proc = words_sorted
                if align_state["aligner"] is None:
                    ensure_onnx_aligner_model(det_lang_for_chunk, models_dir, timeout_s=12.0)
                    align_state["aligner"] = Wav2Vec2OnnxAligner(
                        lang=det_lang_for_chunk, models_dir=models_dir, preroll_s=0.025
                    )
                cur_aligner = align_state["aligner"]
                t_al0 = time.perf_counter()
                words_proc, used_onnx = cur_aligner.align_words(
                    words_proc, audio_array, sr=16000, lang=det_lang_for_chunk
                )
                timing_acc["align"] += max(0.0, time.perf_counter() - t_al0)
                if used_onnx:
                    align_state["used_onnx"] = True
                else:
                    words_proc = apply_whisper_bias_compensation(words_proc, total_dur=total_dur)

            words_proc = dedup_phantom_echo_words(words_proc)

            prev_end = align_state["last_word_end"]
            for w in words_proc:
                if multilingual_mode and not w.get("lang"):
                    w["lang"] = det_lang_for_chunk
                if w["start"] < prev_end:
                    w["start"] = round(prev_end, 4)
                if w["end"] <= w["start"]:
                    w["end"] = round(w["start"] + 0.03, 4)
                prev_end = w["end"]

            if words_proc:
                if multilingual_mode:
                    for w in words_proc:
                        wl = w.get("lang") or det_lang_for_chunk
                        lang_word_counts[wl] = lang_word_counts.get(wl, 0) + 1
                align_state["last_word_end"] = prev_end
                align_state["all_words"].extend(words_proc)

                pct = min(98, int((min(total_dur, keep_e_for_pct) / total_dur) * 98))
                print(f"CHUNK_PROGRESS: {pct}", flush=True)
                seg_obj = {
                    "start": words_proc[0]["start"],
                    "end": words_proc[-1]["end"],
                    "text": "".join(x["word"] for x in words_proc),
                    "words": words_proc,
                }
                chunk_payload = {
                    "idx": align_state["stream_seq"],
                    "total": total_chunks,
                    "start": seg_obj["start"],
                    "end": seg_obj["end"],
                    "segments": [seg_obj],
                    "percent": pct,
                }
                align_state["stream_seq"] += 1
                print(f"CHUNK_STREAM: {json.dumps(chunk_payload)}", flush=True)

        recovered_gaps_total = 0
        effective_lang = lang_arg
        prev_confident_lang: Optional[str] = None
        seen_active_langs = {fallback_lang} if multilingual_mode else set()
        if multilingual_mode:
            import config as _bw_cfg
            from engine.asr_v2 import get_clean_verbatim_prompt
            from engine.language_id import (
                transcribe_chunk_fw_shared_encoder,
                transcribe_chunk_mlx_shared_encoder,
            )

            def _prompt_for_lang(lang_code: str) -> str:
                return get_clean_verbatim_prompt(
                    lang_code, user_custom_prompt, _bw_cfg.get_whisper_prompt_for_lang
                )

        try:
            align_pool = ThreadPoolExecutor(max_workers=1) if srv_state["use_async_align"] else None
            pending_futures = []
            try:
                for c_idx, (pad_s, pad_e, keep_s, keep_e) in enumerate(chunks):
                    is_last = c_idx == total_chunks - 1
                    chunk_sub_spans: List[Dict[str, Any]] = []
                    if multilingual_mode:
                        s_idx = max(0, int(round(pad_s * 16000)))
                        e_idx = min(len(audio_array), int(round(pad_e * 16000)))
                        chunk_audio = np.array(audio_array[s_idx:e_idx], dtype=np.float32, copy=True)
                        cur_backend = srv_state["backend"]
                        t_inf0 = time.perf_counter()
                        try:
                            if cur_backend in ("cuda_fw", "cpu_fw"):
                                chunk_words, chunk_lang, chunk_conf, chunk_src = transcribe_chunk_fw_shared_encoder(
                                    fw_model,
                                    chunk_audio,
                                    offset_s=pad_s,
                                    keep_s=keep_s,
                                    keep_e=keep_e,
                                    is_last=is_last,
                                    fallback_lang=fallback_lang,
                                    prev_confident_lang=prev_confident_lang,
                                    prompt_for_lang_fn=_prompt_for_lang,
                                    hotwords_str=hotwords_str,
                                    filter_fn=filter_phantom_and_unintelligible_segment,
                                    vad_intervals=vad_intervals,
                                    pad_s=pad_s,
                                    pad_e=pad_e,
                                    sub_spans_out=chunk_sub_spans,
                                    active_langs=seen_active_langs,
                                )
                            elif cur_backend in ("mlx", "mlx_cpu"):
                                chunk_words, chunk_lang, chunk_conf, chunk_src = transcribe_chunk_mlx_shared_encoder(
                                    mlx_model_path,
                                    chunk_audio,
                                    offset_s=pad_s,
                                    keep_s=keep_s,
                                    keep_e=keep_e,
                                    is_last=is_last,
                                    fallback_lang=fallback_lang,
                                    prev_confident_lang=prev_confident_lang,
                                    prompt_for_lang_fn=_prompt_for_lang,
                                    hotwords_str=hotwords_str,
                                    filter_fn=filter_phantom_and_unintelligible_segment,
                                    mlx_holder=mlx_holder,
                                )
                            else:
                                raise RuntimeError(
                                    f"Multilingual shared-encoder mode is not supported on backend={cur_backend!r}"
                                )
                        finally:
                            timing_acc["infer"] += max(0.0, time.perf_counter() - t_inf0)

                        chunk_lang = normalize_language_code(chunk_lang) or fallback_lang
                        if chunk_lang.lower() in ("auto", "none", "multilingual"):
                            chunk_lang = fallback_lang
                        if len(chunk_sub_spans) >= 2:
                            for sp in chunk_sub_spans:
                                sp_l = normalize_language_code(sp.get("lang")) or fallback_lang
                                if sp_l.lower() in ("auto", "none", "multilingual"):
                                    sp_l = fallback_lang
                                sp["lang"] = sp_l
                                if sp.get("source") == "lid" and float(sp.get("confidence", 0.0)) >= 0.70:
                                    seen_active_langs.add(sp_l)
                            chunk_lang_meta.extend(chunk_sub_spans)
                            prev_confident_lang = chunk_sub_spans[-1]["lang"]
                            sp_desc = ", ".join(
                                f"{sp['lang']}({sp['start']:.1f}-{sp['end']:.1f})"
                                for sp in chunk_sub_spans
                            )
                            print(
                                f"[ASRv2] Chunk {c_idx + 1}/{total_chunks} (lid_split [{sp_desc}]): "
                                f"{pad_s:.2f}s-{pad_e:.2f}s",
                                flush=True,
                            )
                        else:
                            if chunk_src == "lid":
                                prev_confident_lang = chunk_lang
                                if float(chunk_conf) >= 0.70:
                                    seen_active_langs.add(chunk_lang)
                            chunk_lang_meta.append({
                                "start": round(keep_s, 3),
                                "end": round(keep_e, 3),
                                "lang": chunk_lang,
                                "confidence": round(float(chunk_conf), 3),
                                "source": chunk_src,
                            })
                            print(
                                f"[ASRv2] Chunk {c_idx + 1}/{total_chunks} (lang={chunk_lang}, "
                                f"conf={chunk_conf:.2f}, src={chunk_src}): {pad_s:.2f}s-{pad_e:.2f}s",
                                flush=True,
                            )
                        chunk_prompt = _prompt_for_lang(chunk_lang)
                    else:
                        print(f"[ASRv2] Chunk {c_idx + 1}/{total_chunks}: {pad_s:.2f}s-{pad_e:.2f}s", flush=True)
                        chunk_words, det_l = _run_slice(
                            pad_s, pad_e, keep_s, keep_e, is_last,
                            effective_lang, initial_prompt_str, hotwords_str
                        )
                        if effective_lang is None and det_l and (chunk_words or c_idx == 0):
                            norm_det = normalize_language_code(det_l) or det_l
                            detected_lang = norm_det
                            if chunk_words:
                                effective_lang = norm_det
                            if align_state["aligner"] is None:
                                ensure_onnx_aligner_model(detected_lang, models_dir, timeout_s=12.0)
                                align_state["aligner"] = Wav2Vec2OnnxAligner(
                                    lang=detected_lang, models_dir=models_dir, preroll_s=0.025
                                )
                                align_state["used_onnx"] = bool(align_state["aligner"].available)

                    rec_lang = chunk_lang if multilingual_mode else detected_lang
                    rec_prompt_vad = chunk_prompt if multilingual_mode else initial_prompt_str

                    def _lang_for_span(t_s: float, t_e: float) -> str:
                        if not multilingual_mode or len(chunk_sub_spans) < 2:
                            return rec_lang
                        mid_t = 0.5 * (t_s + t_e)
                        for sp in chunk_sub_spans:
                            if float(sp["start"]) <= mid_t <= float(sp["end"]):
                                return str(sp["lang"])
                        closest = min(
                            chunk_sub_spans,
                            key=lambda sp: abs(0.5 * (float(sp["start"]) + float(sp["end"])) - mid_t),
                        )
                        return str(closest["lang"])

                    # 1. LoopGuard BEFORE alignment
                    pre_loop_spans = detect_hallucination_loop_spans(chunk_words)
                    if pre_loop_spans:
                        loop_time_ranges = []
                        bad_idxs = set()
                        for la, lb in pre_loop_spans:
                            for k in range(la, lb):
                                bad_idxs.add(k)
                            loop_time_ranges.append((
                                float(chunk_words[la]["start"]),
                                float(chunk_words[lb - 1]["end"]),
                            ))
                        chunk_words = [w for idx_w, w in enumerate(chunk_words) if idx_w not in bad_idxs]

                        for ls, le in loop_time_ranges:
                            if (le - ls) >= 1.2:
                                span_lang = _lang_for_span(ls, le)
                                rec_pad_s = max(keep_s, ls - 0.25)
                                rec_pad_e = min(keep_e, le + 0.25)
                                rec_w, _ = _run_slice(
                                    rec_pad_s, rec_pad_e, ls - 0.10, le + 0.10, False,
                                    span_lang, "", ""
                                )
                                if rec_w and not detect_hallucination_loop_spans(rec_w):
                                    if multilingual_mode:
                                        for rw in rec_w:
                                            rw["lang"] = span_lang
                                    chunk_words.extend(rec_w)
                                    chunk_words.sort(key=lambda x: (x["start"], x["end"]))
                                    recovered_gaps_total += 1

                    # 2. Adaptive VAD Coverage Guard
                    uncovered_gaps, _ = find_uncovered_vad_gaps(
                        chunk_words, vad_intervals, keep_s, keep_e, audio_array,
                        sr=16000, min_gap_s=2.0, speech_p85_db=speech_p85_db
                    )
                    if uncovered_gaps:
                        chunk_vad_dur = sum(
                            max(0.0, min(keep_e, ve) - max(keep_s, vs)) for vs, ve in vad_intervals
                        )
                        uncov_dur = sum(ge - gs for gs, ge in uncovered_gaps)
                        if chunk_vad_dur >= 4.0 and uncov_dur >= 0.70 * chunk_vad_dur:
                            chunk_words = []
                            uncovered_gaps, _ = find_uncovered_vad_gaps(
                                [], vad_intervals, keep_s, keep_e, audio_array,
                                sr=16000, min_gap_s=2.0, speech_p85_db=speech_p85_db
                            )

                        for gs, ge in uncovered_gaps:
                            span_lang = _lang_for_span(gs, ge)
                            span_prompt = _prompt_for_lang(span_lang) if multilingual_mode else rec_prompt_vad
                            rec_pad_s = max(keep_s, gs - 0.15)
                            rec_pad_e = min(keep_e, ge + 0.15)
                            rec_words, _ = _run_slice(
                                rec_pad_s, rec_pad_e, gs - 0.05, ge + 0.05, False,
                                span_lang, span_prompt, hotwords_str
                            )
                            rec_loops = detect_hallucination_loop_spans(rec_words)
                            rec_cov = (
                                sum(max(0.0, float(w["end"]) - float(w["start"])) for w in rec_words)
                                if not rec_loops
                                else 0.0
                            )
                            if not rec_words or rec_loops or rec_cov < 0.25 * (ge - gs):
                                rec_words_fb, _ = _run_slice(
                                    rec_pad_s, rec_pad_e, gs - 0.05, ge + 0.05, False,
                                    span_lang, "", ""
                                )
                                if rec_words_fb and not detect_hallucination_loop_spans(rec_words_fb):
                                    rec_words = rec_words_fb
                                else:
                                    rec_words = []
                            if rec_words:
                                if multilingual_mode:
                                    for rw in rec_words:
                                        rw["lang"] = span_lang
                                chunk_words = [
                                    w for w in chunk_words
                                    if not (gs <= 0.5 * (float(w["start"]) + float(w["end"])) <= ge)
                                ]
                                chunk_words.extend(rec_words)
                                recovered_gaps_total += 1

                    if multilingual_mode:
                        for w in chunk_words:
                            if not w.get("lang"):
                                w["lang"] = rec_lang

                    if align_pool is not None and srv_state["use_async_align"]:
                        pending_futures.append(
                            align_pool.submit(_align_and_emit_chunk, chunk_words, rec_lang, keep_e)
                        )
                    else:
                        # INVARIANT: Drain any in-flight async alignment futures before switching
                        # to synchronous alignment (e.g. after wcpp_vulkan -> wcpp_cpu fallback)
                        # so shared align_state and word ordering never race.
                        if pending_futures:
                            for fut in pending_futures:
                                fut.result()
                            pending_futures.clear()
                        _align_and_emit_chunk(chunk_words, rec_lang, keep_e)

                for fut in pending_futures:
                    fut.result()
            finally:
                if align_pool is not None:
                    align_pool.shutdown(wait=True)
        finally:
            _stop_active_server()

        all_words = align_state["all_words"]
        if multilingual_mode:
            dominant_lang = (
                max(lang_word_counts.items(), key=lambda kv: kv[1])[0]
                if lang_word_counts
                else fallback_lang
            )
            detected_lang = dominant_lang
            if "en" in used_aligner_families and "mms_fa" in used_aligner_families:
                al_spec = "hybrid_multilingual_onnx_int8"
            elif "mms_fa" in used_aligner_families:
                al_spec = "mms_fa_onnx_int8"
            elif "en" in used_aligner_families:
                al_spec = "wav2vec2_onnx_int8"
            else:
                al_spec = "whisper_fallback_133ms"
        elif align_state["used_onnx"]:
            al_spec = (
                "mms_fa_onnx_int8"
                if (align_state["aligner"] and align_state["aligner"].is_mms_fa)
                else "wav2vec2_onnx_int8"
            )
        else:
            al_spec = "whisper_fallback_133ms"

        output_segments = []
        if all_words:
            output_segments.append({
                "start": all_words[0]["start"],
                "end": all_words[-1]["end"],
                "text": "".join(x["word"] for x in all_words),
                "words": all_words,
            })

        final_data: Dict[str, Any] = {
            "segments": output_segments,
            "language": detected_lang,
            "asr_version": 2,
            "asr_backend": srv_state["backend"],
            "asr_align_method": al_spec,
            "asr_vad_recovered_gaps": recovered_gaps_total,
        }
        if multilingual_mode:
            final_data["language_mode"] = "multilingual"
            final_data["fallback_language"] = fallback_lang
            final_data["detected_languages"] = chunk_lang_meta
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(final_data, f)
        print(
            f"[ASRv2] Finished ({srv_state['backend']}, {al_spec}, recovered={recovered_gaps_total}) "
            f"in {time.perf_counter() - t_start_all:.2f}s "
            f"(load={t_load_s:.1f}s, infer={timing_acc['infer']:.1f}s, align={timing_acc['align']:.1f}s).",
            flush=True,
        )
        print("CHUNK_PROGRESS: 100", flush=True)
        print("Transcription Done.", flush=True)
        return 0
    except Exception as exc:
        exc_msg = str(exc).strip()
        fw_err = f"{type(exc).__name__}: {exc_msg}" if exc_msg else type(exc).__name__
        print(f"FW_ERROR: {fw_err}", flush=True)
        traceback.print_exc()
        return 1
    finally:
        for sig_val, prev_h in prev_sig_handlers.items():
            try:
                signal.signal(sig_val, prev_h)
            except Exception:
                pass
        if stop_cb is not None:
            try:
                atexit.unregister(stop_cb)
            except Exception:
                pass
        audio_array = None
        _cleanup_memmap()


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("FW_ERROR: Missing ASR v2 runner config JSON path", flush=True)
        return 2
    cfg_path = args[0]
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception as exc:
        print(f"FW_ERROR: Failed to read runner config: {exc}", flush=True)
        return 2
    return run_asr_v2_from_config(cfg)


if __name__ == "__main__":
    sys.exit(main())
