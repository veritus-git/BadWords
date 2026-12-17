#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: silence_detector.py
ROLE: Core Engine
DESCRIPTION:
Dedicated, read-only audio analysis track exclusively for silence detection
(highpass 80 Hz -> 20 ms RMS envelope -> P10/P85 auto-threshold -> hysteresis
gate -> optional Silero VAD quiet-speech protection).

Never modifies raw source audio used by ASR v2 transcription or preview playback.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import wave
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from osdoc import log_error, log_info, log_warn

ANALYSIS_SAMPLE_RATE = 16000
DEFAULT_HOP_S = 0.020
DEFAULT_HIGHPASS_HZ = 80.0
DEFAULT_HYSTERESIS_DB = 3.5
DEFAULT_VAD_SPEECH_PROB = 0.45
# Silero VAD's 32 ms LSTM state already carries natural word-edge hangover, and
# postprocess_silence_ranges(pad_s) + tune_silence_ranges(silence_keep) pad both sides.
# Extra morphological dilation here would triple-pad short 0.30-0.45s real pauses.
DEFAULT_VAD_EDGE_GUARD_S = 0.000
# Stream in 60-second chunks (960,000 float32 samples = ~3.8 MB) so 5h+ files stay tiny in RAM.
_STREAM_CHUNK_SECONDS = 60


@dataclass
class SilenceProfile:
    """Compact per-file 20 ms acoustic profile cached in memory for instant slider updates."""

    audio_path: str
    file_size: int
    file_mtime: float
    duration_s: float
    hop_s: float
    rms_db: np.ndarray
    noise_floor_db: float
    speech_p85_db: float
    auto_threshold_db: float
    vad_probs: Optional[np.ndarray] = None
    vad_hop_s: float = 0.032


def parse_ffmpeg_silencedetect_stderr(stderr_text: str) -> List[Dict[str, float]]:
    """
    Parses FFmpeg `silencedetect` stderr safely.
    # INVARIANT: Must match signed and scientific-notation timestamps (e.g. `-0.00012` or `1.2e-05`)
    # in chronological order so a negative silence_start at t=0 never desynchronizes start/end pairs.
    """
    if not stderr_text:
        return []
    token_re = re.compile(
        r"(silence_start|silence_end):\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
    )
    ranges: List[Dict[str, float]] = []
    open_start: Optional[float] = None
    for kind, raw_val in token_re.findall(stderr_text):
        try:
            val = float(raw_val)
        except ValueError:
            continue
        if kind == "silence_start":
            open_start = max(0.0, val)
        elif kind == "silence_end":
            end_v = max(0.0, val)
            if open_start is not None:
                if end_v > open_start:
                    ranges.append({"s": open_start, "e": end_v})
                open_start = None
            elif end_v > 0.0:
                ranges.append({"s": 0.0, "e": end_v})
    if open_start is not None:
        ranges.append({"s": open_start, "e": 999999.0})
    return ranges


def _first_order_highpass_chunk(
    samples: np.ndarray,
    sr: int,
    cutoff_hz: float,
    state: Optional[Tuple[float, float]] = None,
) -> Tuple[np.ndarray, Tuple[float, float]]:
    """
    Lightweight pure-NumPy/Python fallback highpass filter (used only when FFmpeg pipe is unavailable).
    Processes a 1D float32 array with continuous state across streaming chunks.
    y[n] = alpha * (y[n-1] + x[n] - x[n-1])
    """
    if len(samples) == 0:
        return samples, state or (0.0, 0.0)
    rc = 1.0 / (2.0 * math.pi * max(1.0, float(cutoff_hz)))
    dt = 1.0 / float(sr)
    alpha = rc / (rc + dt)
    x_prev, y_prev = state if state is not None else (0.0, 0.0)

    # Vectorized block IIR via exact exponential impulse chunking (fast in NumPy, zero scipy dependency)
    # y[n] = alpha * y[n-1] + alpha * dx[n]
    x = np.asarray(samples, dtype=np.float64)
    dx = np.empty_like(x)
    dx[0] = x[0] - x_prev
    if len(x) > 1:
        dx[1:] = x[1:] - x[:-1]

    # Process in 4096-sample blocks using closed-form decay matrix/prefix trick (100% vectorized, ~15x faster than Python loop)
    out = np.empty_like(x)
    blk = 2048
    n = len(x)
    idx_arr = np.arange(blk, dtype=np.float64)
    pow_a = np.power(alpha, idx_arr)
    inv_pow_a = np.power(alpha, -idx_arr)

    y_carry = float(y_prev)
    pos = 0
    while pos < n:
        end = min(n, pos + blk)
        m = end - pos
        p = pow_a[:m]
        ip = inv_pow_a[:m]
        scaled = (alpha * dx[pos:end]) * ip
        csum = np.cumsum(scaled)
        # y[k] = alpha^(k+1)*y_carry + p[k]*csum[k]
        y_blk = (alpha * p) * y_carry + p * csum
        out[pos:end] = y_blk
        y_carry = float(y_blk[-1])
        pos = end

    return out.astype(np.float32), (float(x[-1]), y_carry)


def compute_auto_threshold_db(
    rms_db: np.ndarray,
    vad_probs: Optional[np.ndarray] = None,
    hop_s: float = DEFAULT_HOP_S,
    vad_hop_s: float = 0.032,
) -> Tuple[float, float, float]:
    """
    Computes (noise_floor_db, speech_p85_db, auto_threshold_db) from 20 ms highpassed RMS frames.
    # INVARIANT: Uses P10 (with P05 fast-speaker guard) vs P85 active speech without any
    # loudnorm/gain boosting, so room noise is never amplified into pauses. When Silero VAD
    # probabilities are present and momentary digital-gate dips pull P10 far below the true
    # median pause noise floor (non-speech P50 - P10 >= 4 dB), anchors on non-speech P50
    # capped safely below quiet speech (speech P25) so real room-noise pauses are not missed.
    """
    if rms_db is None or len(rms_db) == 0:
        return -60.0, -20.0, -42.0

    finite = np.clip(np.asarray(rms_db, dtype=np.float32), -85.0, 0.0)
    raw_p05 = float(np.percentile(finite, 5))
    raw_p10 = float(np.percentile(finite, 10))
    # Fast-paced speaker guard: if pauses occupy <10% of the recording, P10 can climb into soft speech
    if (raw_p10 - raw_p05) > 6.0 and raw_p05 > -72.0:
        noise_floor_db = raw_p05 + 1.5
    else:
        noise_floor_db = raw_p10

    active_floor = max(-74.0, noise_floor_db + 6.0)
    active = finite[finite > active_floor]
    if len(active) >= 8:
        speech_p85_db = float(np.percentile(active, 85))
    else:
        speech_p85_db = float(np.percentile(finite, 85))

    # Optional Silero VAD pause-median refinement: catches recordings where macOS/OBS/mic
    # noise suppression creates momentary -75 dB dips (dragging P10 down) while actual
    # non-speech room pauses sit 10-15 dB higher (e.g. -61 dB).
    vad_calibrated = False
    if vad_probs is not None and len(vad_probs) > 0 and len(finite) >= 40:
        rms_t = (np.arange(len(finite), dtype=np.float64) + 0.5) * float(hop_s)
        v_idx = np.clip(
            np.floor(rms_t / max(1e-4, float(vad_hop_s))).astype(np.int64),
            0,
            len(vad_probs) - 1,
        )
        vad_on_rms = vad_probs[v_idx]
        non_speech = finite[vad_on_rms < 0.15]
        speech_frames = finite[vad_on_rms >= 0.45]
        if len(non_speech) >= max(20, int(0.08 * len(finite))) and len(speech_frames) >= 20:
            vad_noise_p50 = float(np.percentile(non_speech, 50))
            if (vad_noise_p50 - noise_floor_db) >= 4.0 and vad_noise_p50 > -76.0:
                vad_speech_p85 = float(np.percentile(speech_frames, 85))
                vad_speech_p25 = float(np.percentile(speech_frames, 25))
                noise_floor_db = vad_noise_p50
                speech_p85_db = vad_speech_p85
                snr = max(0.0, vad_speech_p85 - vad_noise_p50)
                margin = max(2.5, min(9.0, snr * 0.25))
                cand = vad_noise_p50 + margin
                if vad_speech_p25 > vad_noise_p50 + 2.0:
                    cand = min(cand, vad_speech_p25 - 0.5)
                auto_thr = max(-78.0, min(-18.0, cand))
                vad_calibrated = True

    if not vad_calibrated:
        if raw_p10 <= -80.0 and raw_p05 <= -82.0:
            # True digital silence / hard OBS noise gate (~-85 dB floor):
            # Anchor relative to active speech level while staying above the -78 dB PCM floor
            # (matching the -80 dB UI slider limit so quiet mics are never clamped prematurely at -60 dB).
            if speech_p85_db <= -76.0:
                # Recording is essentially pure silence
                auto_thr = -78.0
            else:
                auto_thr = max(-78.0, min(-24.0, speech_p85_db - 26.0))
        else:
            snr = max(0.0, speech_p85_db - noise_floor_db)
            if snr < 8.0:
                # Either continuous speech with ~0% pauses or completely flat noise:
                # stay safely below active speech so continuous talking is never chopped.
                auto_thr = max(-78.0, min(-22.0, speech_p85_db - 15.0))
            else:
                margin = max(3.5, min(10.0, snr * 0.30))
                cand = noise_floor_db + margin
                speech_cap = speech_p85_db - 14.0
                if cand > speech_cap:
                    cand = noise_floor_db + snr * 0.38
                auto_thr = max(-78.0, min(-18.0, cand))

    return (
        round(float(noise_floor_db), 1),
        round(float(speech_p85_db), 1),
        round(float(auto_thr), 1),
    )


def _load_silero_vad_probs_streaming(
    chunks_16k: List[np.ndarray],
    models_dir: Optional[str],
    is_cancelled_cb: Optional[Callable[[], bool]] = None,
) -> Optional[np.ndarray]:
    """
    Runs Silero VAD v6 ONNX on already-decoded 16 kHz audio chunks ONLY if the local
    model is already cached on disk (never downloads or fails when offline).
    """
    if not models_dir or not chunks_16k:
        return None
    try:
        from engine.asr_v2 import SileroVadOnnx, ensure_silero_vad_onnx, probe_onnxruntime_health

        ok_ort, _ = probe_onnxruntime_health()
        if not ok_ort:
            return None
        vad_path = ensure_silero_vad_onnx(models_dir, download_if_missing=False)
        if not vad_path or not os.path.isfile(vad_path):
            return None

        vad = SileroVadOnnx(vad_path)
        num_samples = 512
        context_size = 64
        batch_sz = 4096
        h = np.zeros((1, 1, 128), dtype=np.float32)
        c = np.zeros((1, 1, 128), dtype=np.float32)
        prev_tail = np.zeros((context_size,), dtype=np.float32)
        remainder = np.zeros((0,), dtype=np.float32)
        out_parts: List[np.ndarray] = []

        for chunk in chunks_16k:
            if is_cancelled_cb and is_cancelled_cb():
                return None
            if len(remainder) > 0:
                buf = np.concatenate([remainder, chunk])
            else:
                buf = chunk
            n_full = len(buf) // num_samples
            if n_full == 0:
                remainder = buf
                continue
            full_len = n_full * num_samples
            remainder = buf[full_len:]
            work = buf[:full_len]

            for start_f in range(0, n_full, batch_sz):
                if is_cancelled_cb and is_cancelled_cb():
                    return None
                end_f = min(n_full, start_f + batch_sz)
                n_b = end_f - start_f
                frames_b = work[start_f * num_samples : end_f * num_samples].reshape(n_b, num_samples)
                ctx_b = np.empty((n_b, context_size), dtype=np.float32)
                ctx_b[0] = prev_tail
                if n_b > 1:
                    ctx_b[1:] = frames_b[:-1, -context_size:]
                prev_tail = frames_b[-1, -context_size:].copy()
                batch_in = np.concatenate([ctx_b, frames_b], axis=1).astype(np.float32, copy=False)
                out, h, c = vad.sess.run(None, {"input": batch_in, "h": h, "c": c})
                out_parts.append(np.asarray(out, dtype=np.float32).reshape(-1))

        if len(remainder) > 0:
            padded = np.zeros((num_samples,), dtype=np.float32)
            padded[: len(remainder)] = remainder
            batch_in = np.concatenate([prev_tail, padded]).reshape(1, context_size + num_samples)
            out, h, c = vad.sess.run(None, {"input": batch_in, "h": h, "c": c})
            out_parts.append(np.asarray(out, dtype=np.float32).reshape(-1))

        if not out_parts:
            return None
        return np.concatenate(out_parts, axis=0) if len(out_parts) > 1 else out_parts[0]
    except Exception as exc:
        log_warn(f"[SilenceDetector] Optional Silero VAD pass skipped: {exc}")
        return None


def _stream_audio_ffmpeg_highpass(
    audio_path: str,
    ffmpeg_cmd: str,
    sp_kwargs: dict,
    sr: int = ANALYSIS_SAMPLE_RATE,
    highpass_hz: float = DEFAULT_HIGHPASS_HZ,
    chunk_samples: int = ANALYSIS_SAMPLE_RATE * _STREAM_CHUNK_SECONDS,
    is_cancelled_cb: Optional[Callable[[], bool]] = None,
    register_proc_cb: Optional[Callable[[subprocess.Popen], None]] = None,
):
    """
    Yields float32 16 kHz mono highpassed chunks streamed from FFmpeg stdout.
    Uses a cascaded 4th-order (24 dB/oct) high-pass filter so 50/60 Hz desk/AC hum
    is strongly attenuated (~20 dB+) without affecting vocal formants.
    """
    fc = int(round(highpass_hz))
    af_chain = f"highpass=f={fc}:poles=2,highpass=f={fc}:poles=2"
    cmd = [
        ffmpeg_cmd, "-nostdin", "-v", "error",
        "-threads", "0",
        "-i", audio_path,
        "-vn",
        "-af", af_chain,
        "-ac", "1",
        "-ar", str(sr),
        "-f", "f32le",
        "pipe:1",
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **sp_kwargs,
    )
    if register_proc_cb:
        try:
            register_proc_cb(proc)
        except Exception:
            pass

    bytes_per_chunk = chunk_samples * 4
    leftover = b""
    cancelled = False
    try:
        assert proc.stdout is not None
        while True:
            if is_cancelled_cb and is_cancelled_cb():
                cancelled = True
                break
            raw = proc.stdout.read(bytes_per_chunk)
            if not raw:
                break
            data = leftover + raw
            usable = (len(data) // 4) * 4
            leftover = data[usable:]
            if usable > 0:
                arr = np.frombuffer(data[:usable], dtype=np.float32).copy()
                yield arr
        if cancelled:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait()
                except Exception:
                    pass
            return
        rc = proc.wait()
        if rc != 0:
            err_b = proc.stderr.read() if proc.stderr is not None else b""
            err_txt = err_b.decode("utf-8", errors="replace").strip()[-240:]
            raise RuntimeError(f"FFmpeg silence profile decode failed (rc={rc}): {err_txt}")
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait()
                except Exception:
                    pass


def _stream_wav_python_highpass(
    audio_path: str,
    sr_out: int = ANALYSIS_SAMPLE_RATE,
    highpass_hz: float = DEFAULT_HIGHPASS_HZ,
    chunk_seconds: int = _STREAM_CHUNK_SECONDS,
    is_cancelled_cb: Optional[Callable[[], bool]] = None,
):
    """Pure-Python PCM WAV fallback streamer with 80 Hz highpass (zero FFmpeg needed)."""
    with wave.open(audio_path, "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr_in = wf.getframerate()
        if sw != 2 or sr_in <= 0:
            raise ValueError(f"Unsupported WAV format for fallback: sw={sw}, sr={sr_in}")
        frames_per_chunk = max(sr_in, sr_in * chunk_seconds)
        hp_state = (0.0, 0.0)
        while True:
            if is_cancelled_cb and is_cancelled_cb():
                return
            raw = wf.readframes(frames_per_chunk)
            if not raw:
                break
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                n_frames = len(arr) // ch
                arr = arr[: n_frames * ch].reshape(n_frames, ch).mean(axis=1)
            if sr_in != sr_out and len(arr) > 1:
                if sr_in % sr_out == 0:
                    factor = sr_in // sr_out
                    n_out = len(arr) // factor
                    arr = arr[: n_out * factor].reshape(n_out, factor).mean(axis=1)
                else:
                    n_out = max(1, int(round(len(arr) * (sr_out / float(sr_in)))))
                    x_old = np.linspace(0.0, 1.0, len(arr), endpoint=False)
                    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
                    arr = np.interp(x_new, x_old, arr).astype(np.float32)
            filtered, hp_state = _first_order_highpass_chunk(arr, sr_out, highpass_hz, hp_state)
            yield filtered


def compute_silence_profile(
    audio_path: str,
    ffmpeg_cmd: Optional[str] = None,
    sp_kwargs: Optional[dict] = None,
    models_dir: Optional[str] = None,
    use_vad: bool = True,
    hop_s: float = DEFAULT_HOP_S,
    highpass_hz: float = DEFAULT_HIGHPASS_HZ,
    total_duration_hint: Optional[float] = None,
    is_cancelled_cb: Optional[Callable[[], bool]] = None,
    progress_callback: Optional[Callable[[int], None]] = None,
    register_proc_cb: Optional[Callable[[subprocess.Popen], None]] = None,
) -> Optional[SilenceProfile]:
    """
    Builds a compact 20 ms highpass-80Hz RMS (+ optional Silero VAD) profile for `audio_path`
    using bounded streaming memory. Never writes any temporary WAV to disk.
    """
    if not audio_path or not os.path.isfile(audio_path):
        return None

    try:
        st = os.stat(audio_path)
        f_size = int(st.st_size)
        f_mtime = float(st.st_mtime)
    except OSError:
        return None

    sr = ANALYSIS_SAMPLE_RATE
    hop_samples = max(1, int(round(sr * hop_s)))
    sp_kw = dict(sp_kwargs or {})

    # Prepare optional streaming Silero VAD session so we never keep full 5h PCM in RAM
    vad_sess = None
    vad_h = None
    vad_c = None
    vad_prev_tail = None
    vad_rem = np.zeros((0,), dtype=np.float32)
    vad_outputs: List[np.ndarray] = []
    if use_vad and models_dir:
        try:
            from engine.asr_v2 import SileroVadOnnx, ensure_silero_vad_onnx, probe_onnxruntime_health

            ok_ort, _ = probe_onnxruntime_health()
            if ok_ort:
                vad_path = ensure_silero_vad_onnx(models_dir, download_if_missing=False)
                if vad_path and os.path.isfile(vad_path):
                    vad_sess = SileroVadOnnx(vad_path).sess
                    vad_h = np.zeros((1, 1, 128), dtype=np.float32)
                    vad_c = np.zeros((1, 1, 128), dtype=np.float32)
                    vad_prev_tail = np.zeros((64,), dtype=np.float32)
        except Exception as exc:
            log_warn(f"[SilenceDetector] Silero VAD unavailable, using pure P10/P85+hysteresis: {exc}")
            vad_sess = None

    def _feed_vad(chunk_f32: np.ndarray):
        nonlocal vad_h, vad_c, vad_prev_tail, vad_rem
        if vad_sess is None or len(chunk_f32) == 0:
            return
        num_samples = 512
        ctx_sz = 64
        batch_sz = 4096
        buf = np.concatenate([vad_rem, chunk_f32]) if len(vad_rem) > 0 else chunk_f32
        n_full = len(buf) // num_samples
        if n_full == 0:
            vad_rem = buf
            return
        full_len = n_full * num_samples
        vad_rem = buf[full_len:]
        work = buf[:full_len]
        for s_f in range(0, n_full, batch_sz):
            if is_cancelled_cb and is_cancelled_cb():
                return
            e_f = min(n_full, s_f + batch_sz)
            n_b = e_f - s_f
            frames_b = work[s_f * num_samples : e_f * num_samples].reshape(n_b, num_samples)
            ctx_b = np.empty((n_b, ctx_sz), dtype=np.float32)
            ctx_b[0] = vad_prev_tail
            if n_b > 1:
                ctx_b[1:] = frames_b[:-1, -ctx_sz:]
            vad_prev_tail = frames_b[-1, -ctx_sz:].copy()
            batch_in = np.concatenate([ctx_b, frames_b], axis=1).astype(np.float32, copy=False)
            out, vad_h, vad_c = vad_sess.run(None, {"input": batch_in, "h": vad_h, "c": vad_c})
            vad_outputs.append(np.asarray(out, dtype=np.float32).reshape(-1))

    rms_parts: List[np.ndarray] = []
    rms_rem = np.zeros((0,), dtype=np.float32)
    total_samples = 0

    def _consume_chunk(chunk_f32: np.ndarray):
        nonlocal rms_rem, total_samples
        total_samples += len(chunk_f32)
        _feed_vad(chunk_f32)
        buf = np.concatenate([rms_rem, chunk_f32]) if len(rms_rem) > 0 else chunk_f32
        n_hops = len(buf) // hop_samples
        if n_hops > 0:
            usable = n_hops * hop_samples
            frames = buf[:usable].reshape(n_hops, hop_samples)
            rms = np.sqrt(np.mean(frames * frames, axis=1, dtype=np.float64) + 1e-12)
            db = (20.0 * np.log10(rms + 1e-9)).astype(np.float32)
            rms_parts.append(db)
            rms_rem = buf[usable:]
        else:
            rms_rem = buf
        if progress_callback and total_duration_hint and total_duration_hint > 0:
            pct = int(min(98, max(1, (total_samples / float(sr)) / float(total_duration_hint) * 98.0)))
            try:
                progress_callback(pct)
            except Exception:
                pass

    streamed_ok = False
    if ffmpeg_cmd:
        try:
            for ch_arr in _stream_audio_ffmpeg_highpass(
                audio_path,
                ffmpeg_cmd=ffmpeg_cmd,
                sp_kwargs=sp_kw,
                sr=sr,
                highpass_hz=highpass_hz,
                is_cancelled_cb=is_cancelled_cb,
                register_proc_cb=register_proc_cb,
            ):
                if is_cancelled_cb and is_cancelled_cb():
                    return None
                _consume_chunk(ch_arr)
            streamed_ok = total_samples > 0
        except Exception as exc:
            log_warn(f"[SilenceDetector] FFmpeg pipe failed, trying Python WAV fallback: {exc}")
            rms_parts.clear()
            vad_outputs.clear()
            rms_rem = np.zeros((0,), dtype=np.float32)
            vad_rem = np.zeros((0,), dtype=np.float32)
            total_samples = 0

    if not streamed_ok:
        if is_cancelled_cb and is_cancelled_cb():
            return None
        try:
            for ch_arr in _stream_wav_python_highpass(
                audio_path,
                sr_out=sr,
                highpass_hz=highpass_hz,
                is_cancelled_cb=is_cancelled_cb,
            ):
                if is_cancelled_cb and is_cancelled_cb():
                    return None
                _consume_chunk(ch_arr)
        except Exception as exc:
            log_error(f"[SilenceDetector] Fallback decode failed: {exc}")
            return None

    if is_cancelled_cb and is_cancelled_cb():
        return None

    if len(rms_rem) > 0:
        rms_tail = float(np.sqrt(np.mean(rms_rem.astype(np.float64) ** 2) + 1e-12))
        rms_parts.append(np.array([float(20.0 * np.log10(rms_tail + 1e-9))], dtype=np.float32))

    if vad_sess is not None and len(vad_rem) > 0:
        padded = np.zeros((512,), dtype=np.float32)
        padded[: len(vad_rem)] = vad_rem
        batch_in = np.concatenate([vad_prev_tail, padded]).reshape(1, 576).astype(np.float32, copy=False)
        try:
            out, vad_h, vad_c = vad_sess.run(None, {"input": batch_in, "h": vad_h, "c": vad_c})
            vad_outputs.append(np.asarray(out, dtype=np.float32).reshape(-1))
        except Exception:
            pass

    if not rms_parts or total_samples == 0:
        return None

    rms_db = np.concatenate(rms_parts, axis=0) if len(rms_parts) > 1 else rms_parts[0]
    duration_s = float(total_samples) / float(sr)
    if total_duration_hint and total_duration_hint > 0:
        # Keep true physical WAV duration if slightly higher precision
        if abs(duration_s - float(total_duration_hint)) < 0.25:
            duration_s = float(total_duration_hint)

    vad_probs = (
        (np.concatenate(vad_outputs, axis=0) if len(vad_outputs) > 1 else vad_outputs[0])
        if vad_outputs
        else None
    )
    noise_floor_db, speech_p85_db, auto_thr = compute_auto_threshold_db(
        rms_db,
        vad_probs=vad_probs,
        hop_s=hop_s,
        vad_hop_s=512.0 / float(sr),
    )

    if progress_callback:
        try:
            progress_callback(100)
        except Exception:
            pass

    log_info(
        f"[SilenceDetector] Profile ready: dur={duration_s:.2f}s, "
        f"noise_P10={noise_floor_db:.1f} dB, speech_P85={speech_p85_db:.1f} dB, "
        f"auto_thr={auto_thr:.1f} dB, vad={'on' if vad_probs is not None else 'off'}"
    )

    return SilenceProfile(
        audio_path=audio_path,
        file_size=f_size,
        file_mtime=f_mtime,
        duration_s=duration_s,
        hop_s=hop_s,
        rms_db=rms_db,
        noise_floor_db=noise_floor_db,
        speech_p85_db=speech_p85_db,
        auto_threshold_db=auto_thr,
        vad_probs=vad_probs,
        vad_hop_s=512.0 / float(sr),
    )


def detect_silence_from_profile(
    profile: SilenceProfile,
    threshold_db: Optional[float] = None,
    min_dur: float = 0.2,
    hysteresis_db: float = DEFAULT_HYSTERESIS_DB,
    use_vad_guard: bool = True,
    vad_speech_prob: float = DEFAULT_VAD_SPEECH_PROB,
    vad_edge_guard_s: float = DEFAULT_VAD_EDGE_GUARD_S,
) -> List[Dict[str, float]]:
    """
    Runs dual-threshold hysteresis silence detection (+ optional Silero VAD quiet-speech
    guard) on a precomputed `SilenceProfile`. Runs in a few milliseconds even on 3h+ audio.
    """
    if profile is None or profile.rms_db is None or len(profile.rms_db) == 0:
        return []

    rms = profile.rms_db
    n = len(rms)
    hop_s = float(profile.hop_s)
    dur_s = float(profile.duration_s)
    thr = float(profile.auto_threshold_db if threshold_db is None else threshold_db)
    min_d = max(0.01, float(min_dur))
    hyst = max(0.0, float(hysteresis_db))

    # Asymmetric hysteresis centered around `thr`:
    # - While in SPEECH: must drop below (thr - 2.0 dB) to enter SILENCE (protects soft s/f/t tails)
    # - While in SILENCE: must rise above (thr + 1.5 dB) to exit SILENCE (ignores tiny breath/room blips)
    enter_sil_db = thr - (hyst * 0.57)
    exit_sil_db = thr + (hyst * 0.43)

    # Optional Silero VAD speech mask mapped onto the 20 ms RMS frame grid
    vad_protected = None
    if use_vad_guard and profile.vad_probs is not None and len(profile.vad_probs) > 0:
        vad_p = profile.vad_probs
        # Map each 20 ms RMS frame center to nearest 32 ms VAD frame
        rms_t = (np.arange(n, dtype=np.float64) + 0.5) * hop_s
        vad_idx = np.clip(
            np.floor(rms_t / float(profile.vad_hop_s)).astype(np.int64),
            0,
            len(vad_p) - 1,
        )
        raw_speech = vad_p[vad_idx] >= float(vad_speech_prob)
        # Dilate speech mask slightly (~60 ms each side) to protect trailing consonant decay
        guard_frames = max(0, int(round(float(vad_edge_guard_s) / hop_s)))
        if guard_frames > 0 and np.any(raw_speech):
            kernel = np.ones(2 * guard_frames + 1, dtype=np.int32)
            vad_protected = np.convolve(raw_speech.astype(np.int32), kernel, mode="same") > 0
        else:
            vad_protected = raw_speech

    # Fast state-machine hysteresis scan
    below_enter = rms < enter_sil_db
    above_exit = rms > exit_sil_db
    # Ignore isolated 1-frame (20 ms) low-level mouth clicks/pops inside silence,
    # while immediately exiting silence on any loud onset (> exit + 12 dB) or >= 2 frames (40 ms).
    above_strong = rms > (exit_sil_db + 12.0)
    next_above_exit = np.zeros(n, dtype=np.bool_)
    if n > 1:
        next_above_exit[:-1] = above_exit[1:]
    valid_exit = above_exit & (above_strong | next_above_exit)

    # Initialize state at frame 0 using nominal threshold
    in_silence = bool(rms[0] < thr)
    if vad_protected is not None and vad_protected[0]:
        in_silence = False

    sil_mask = np.zeros(n, dtype=np.bool_)
    if vad_protected is None:
        for i in range(n):
            if in_silence:
                if valid_exit[i]:
                    in_silence = False
                else:
                    sil_mask[i] = True
            else:
                if below_enter[i]:
                    in_silence = True
                    sil_mask[i] = True
    else:
        for i in range(n):
            if vad_protected[i]:
                in_silence = False
                continue
            if in_silence:
                if valid_exit[i]:
                    in_silence = False
                else:
                    sil_mask[i] = True
            else:
                if below_enter[i]:
                    in_silence = True
                    sil_mask[i] = True

    # Extract contiguous True runs via NumPy diff (O(N), instantaneous)
    padded = np.empty(n + 2, dtype=np.int8)
    padded[0] = 0
    padded[1:-1] = sil_mask.view(np.int8)
    padded[-1] = 0
    diffs = np.diff(padded)
    starts_idx = np.flatnonzero(diffs == 1)
    ends_idx = np.flatnonzero(diffs == -1)

    ranges: List[Dict[str, float]] = []
    for si, ei in zip(starts_idx.tolist(), ends_idx.tolist()):
        s_t = max(0.0, si * hop_s)
        e_t = min(dur_s, ei * hop_s)
        if ei >= n:
            e_t = dur_s
        if (e_t - s_t) >= min_d:
            ranges.append({"s": round(s_t, 4), "e": round(e_t, 4)})
    return ranges


def postprocess_silence_ranges(
    raw_silences: List[Dict[str, float]],
    duration_s: Optional[float],
    pad_s: float = 0.05,
    bridge_gap_s: float = 0.15,
) -> List[Dict[str, float]]:
    """
    Canonical silence post-processing shared by Analysis, Fast Silence, and Editor slider:
      1. Clamp [0, duration_s] (guards against 999999.0 EOF markers)
      2. Bridge micro-gaps < 150 ms between adjacent silences
      3. Apply edge padding while leaving t=0 and t=EOF unpadded
    """
    if not raw_silences:
        return []
    clamped: List[Dict[str, float]] = []
    dur_ok = duration_s is not None and float(duration_s) > 0.0
    dur_val = float(duration_s) if dur_ok else 0.0
    for s in raw_silences:
        ss = max(0.0, float(s["s"]))
        ee = float(s["e"])
        if dur_ok:
            ee = min(ee, dur_val)
        if ee > ss:
            clamped.append({"s": ss, "e": ee})
    if not clamped:
        return []

    clamped.sort(key=lambda x: x["s"])
    bridged: List[Dict[str, float]] = [dict(clamped[0])]
    for nxt in clamped[1:]:
        if nxt["s"] - bridged[-1]["e"] < bridge_gap_s:
            bridged[-1]["e"] = max(bridged[-1]["e"], nxt["e"])
        else:
            bridged.append(dict(nxt))

    p = max(0.0, float(pad_s))
    padded: List[Dict[str, float]] = []
    for s in bridged:
        ns = s["s"] if s["s"] < 0.01 else s["s"] + p
        if dur_ok and (s["e"] >= dur_val or abs(s["e"] - dur_val) < 0.01):
            ne = s["e"]
        else:
            ne = s["e"] - p
        if ne > ns:
            padded.append({"s": ns, "e": ne})
    return padded
