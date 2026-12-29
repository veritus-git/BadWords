#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: waveform.py
ROLE: Audio Waveform & Peak Cache Engine
DESCRIPTION:
High-performance, vectorized audio waveform peak extraction and caching engine.
Generates lightweight min/max amplitude peaks from raw audio buffers or files
optimized for 60 FPS UI rendering with viewport culling.
"""

from __future__ import annotations

import os
import math
import time
import hashlib
import subprocess
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import numpy as np
from osdoc import log_info, log_error, get_subprocess_kwargs


@dataclass
class WaveformPeaks:
    """
    Compact container for precomputed waveform amplitude peaks.
    Memory footprint: ~480 KB for 10 minutes of audio at 100 points/sec.
    """
    peaks_min: np.ndarray      # Shape (N,), float32 in [-1.0, 0.0]
    peaks_max: np.ndarray      # Shape (N,), float32 in [0.0, 1.0]
    peaks_rms: np.ndarray      # Shape (N,), float32 in [0.0, 1.0]
    duration: float            # Total audio duration in seconds
    sample_rate: int = 16000   # Sampling rate of source audio
    points_per_second: int = 400  # Resolution density (points per second)

    @property
    def num_points(self) -> int:
        return len(self.peaks_min)

    def get_visible_peaks(
        self, t_start: float, t_end: float
    ) -> Tuple[np.ndarray, np.ndarray, int, int]:
        """
        Ultra-fast O(1) viewport culling. Returns slices of (min, max, start_idx, end_idx)
        corresponding to the visible time interval [t_start, t_end].
        """
        if self.num_points == 0 or t_end <= t_start or self.duration <= 0:
            empty = np.empty(0, dtype=np.float32)
            return empty, empty, 0, 0

        t_start = max(0.0, t_start)
        t_end = min(self.duration, max(t_start, t_end))

        idx_start = max(0, min(self.num_points, int(t_start * self.points_per_second)))
        idx_end = max(idx_start, min(self.num_points, int(np.ceil(t_end * self.points_per_second))))

        if idx_start >= idx_end and idx_start < self.num_points:
            idx_end = min(self.num_points, idx_start + 1)

        return (
            self.peaks_min[idx_start:idx_end],
            self.peaks_max[idx_start:idx_end],
            idx_start,
            idx_end,
        )

    def save(self, cache_path: str) -> None:
        """Persists peaks atomically to compressed NumPy format (.npz) via .tmp + os.replace."""
        import threading
        tmp_path = None
        try:
            cache_dir = os.path.dirname(cache_path)
            if cache_dir:
                os.makedirs(cache_dir, exist_ok=True)
            tmp_path = f"{cache_path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp_path, "wb") as f:
                np.savez_compressed(
                    f,
                    min=self.peaks_min.astype(np.float32),
                    max=self.peaks_max.astype(np.float32),
                    rms=self.peaks_rms.astype(np.float32),
                    duration=np.float32(self.duration),
                    sample_rate=np.int32(self.sample_rate),
                    pps=np.int32(self.points_per_second),
                )
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
            os.replace(tmp_path, cache_path)
            tmp_path = None
        except Exception as e:
            log_error(f"WaveformPeaks: failed to save cache '{cache_path}': {e}")
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    @classmethod
    def load(cls, cache_path: str) -> Optional[WaveformPeaks]:
        """Loads precomputed peaks from a compressed .npz cache file; self-heals corrupt files."""
        if not os.path.isfile(cache_path):
            return None
        try:
            with np.load(cache_path) as data:
                p_min = np.array(data["min"], copy=True)
                p_max = np.array(data["max"], copy=True)
                p_rms = np.array(data["rms"], copy=True) if "rms" in data else np.zeros_like(p_min)
                dur = float(data["duration"])
                sr = int(data["sample_rate"]) if "sample_rate" in data else 16000
                pps = int(data["pps"]) if "pps" in data else 100
                # INVARIANT (Point 14): Reject corrupt/NaN/Inf/non-positive/mismatched cache payloads.
                if (
                    not math.isfinite(dur)
                    or dur <= 0.0
                    or not math.isfinite(float(pps))
                    or pps <= 0
                    or p_min.ndim != 1
                    or p_min.size == 0
                    or p_min.shape != p_max.shape
                    or p_min.shape != p_rms.shape
                    or not np.all(np.isfinite(p_min))
                    or not np.all(np.isfinite(p_max))
                    or not np.all(np.isfinite(p_rms))
                ):
                    raise ValueError("Invalid or corrupt waveform peak arrays")
                return cls(
                    peaks_min=p_min,
                    peaks_max=p_max,
                    peaks_rms=p_rms,
                    duration=dur,
                    sample_rate=sr,
                    points_per_second=pps,
                )
        except Exception as e:
            log_error(f"WaveformPeaks: failed to load cache '{cache_path}': {e}")
            try:
                os.remove(cache_path)
            except Exception:
                pass
            return None


class WaveformExtractor:
    """
    Core vector processing engine to generate waveform peaks from raw buffers or media files.
    """

    @staticmethod
    def generate_peaks(
        audio_data: np.ndarray,
        sample_rate: int = 16000,
        points_per_second: int = 400,
    ) -> WaveformPeaks:
        """
        Vectorized amplitude peak extraction using NumPy.
        Executes in < 30ms for 10 minutes of audio.
        """
        if audio_data is None or len(audio_data) == 0:
            empty = np.empty(0, dtype=np.float32)
            return WaveformPeaks(empty, empty, empty, 0.0, sample_rate, points_per_second)

        # Ensure float32 in [-1.0, 1.0] and single channel mono
        if audio_data.ndim > 1:
            audio_data = np.mean(audio_data, axis=-1)

        if audio_data.dtype == np.int16:
            audio_data = audio_data.astype(np.float32) / 32768.0
        elif audio_data.dtype == np.int32:
            audio_data = audio_data.astype(np.float32) / 2147483648.0
        elif audio_data.dtype != np.float32:
            audio_data = audio_data.astype(np.float32)

        # Guard against NaNs / Infs and clip to valid audio range
        audio_data = np.nan_to_num(audio_data, nan=0.0, posinf=1.0, neginf=-1.0)
        np.clip(audio_data, -1.0, 1.0, out=audio_data)

        total_samples = len(audio_data)
        duration = total_samples / float(sample_rate) if sample_rate > 0 else 0.0

        chunk_size = max(1, sample_rate // points_per_second)
        n_chunks = total_samples // chunk_size

        if n_chunks == 0:
            # Very short audio snippet (< 1 chunk)
            p_min = np.array([float(np.min(audio_data))], dtype=np.float32)
            p_max = np.array([float(np.max(audio_data))], dtype=np.float32)
            p_rms = np.array([float(np.sqrt(np.mean(audio_data**2)))], dtype=np.float32)
            return WaveformPeaks(p_min, p_max, p_rms, duration, sample_rate, points_per_second)

        # Vectorized reshape for bulk chunk processing
        full_chunks_len = n_chunks * chunk_size
        trimmed = audio_data[:full_chunks_len].reshape(n_chunks, chunk_size)

        peaks_min = trimmed.min(axis=1).astype(np.float32)
        peaks_max = trimmed.max(axis=1).astype(np.float32)
        peaks_rms = np.sqrt(np.mean(trimmed**2, axis=1)).astype(np.float32)

        # Process trailing remainder samples if any
        remainder_len = total_samples - full_chunks_len
        if remainder_len > 0:
            rem = audio_data[full_chunks_len:]
            rem_min = np.float32(np.min(rem))
            rem_max = np.float32(np.max(rem))
            rem_rms = np.float32(np.sqrt(np.mean(rem**2)))
            peaks_min = np.append(peaks_min, rem_min)
            peaks_max = np.append(peaks_max, rem_max)
            peaks_rms = np.append(peaks_rms, rem_rms)

        return WaveformPeaks(
            peaks_min=peaks_min,
            peaks_max=peaks_max,
            peaks_rms=peaks_rms,
            duration=duration,
            sample_rate=sample_rate,
            points_per_second=points_per_second,
        )

    @classmethod
    def get_cache_file_path(cls, file_path: str, points_per_second: int, cache_dir: str) -> str:
        """Computes a unique, deterministic cache file path based on file metadata."""
        try:
            st = os.stat(file_path)
            sig = f"{os.path.abspath(file_path)}_{st.st_size}_{st.st_mtime_ns}_{points_per_second}"
        except Exception:
            sig = f"{os.path.abspath(file_path)}_{points_per_second}"

        file_hash = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:16]
        base_name = os.path.splitext(os.path.basename(file_path))[0]
        safe_name = "".join(c for c in base_name if c.isalnum() or c in ("-", "_"))[:32]
        return os.path.join(cache_dir, f"wf_{safe_name}_{file_hash}.npz")

    @staticmethod
    def _terminate_process(proc: Optional[subprocess.Popen]) -> None:
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    proc.kill()
                    proc.wait(timeout=2.0)
        except Exception:
            pass

    @classmethod
    def extract_from_file(
        cls,
        file_path: str,
        points_per_second: int = 400,
        cache_dir: Optional[str] = None,
        ffmpeg_cmd: str = "ffmpeg",
        is_cancelled_cb: Optional[Callable[[], bool]] = None,
    ) -> Optional[WaveformPeaks]:
        """
        Extracts waveform peaks from an audio/video file using bounded streaming chunks
        aligned to exact integer multiples of chunk_size so RAM stays flat on multi-hour
        recordings while peak values remain 100% identical to generate_peaks().
        """
        if not file_path or not os.path.isfile(file_path):
            log_error(f"WaveformExtractor: file not found '{file_path}'")
            return None

        if is_cancelled_cb and is_cancelled_cb():
            return None

        # 1. Check cache
        cache_file = None
        if cache_dir:
            cache_file = cls.get_cache_file_path(file_path, points_per_second, cache_dir)
            if os.path.isfile(cache_file):
                cached = WaveformPeaks.load(cache_file)
                if cached is not None and cached.num_points > 0:
                    return cached

        file_size = 0
        try:
            file_size = os.path.getsize(file_path)
        except OSError:
            file_size = 0

        # INVARIANT (Point 14): Stream audio in bounded ~60s chunks aligned to chunk_size
        # and poll is_cancelled_cb() every chunk so multi-hour WAV/video files never spike RAM
        # and obsolete WaveformWorker jobs abort immediately without writing partial .npz files.
        def _chunk_to_peaks(samples: np.ndarray, chunk_size: int) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
            n_samples = len(samples)
            if n_samples == 0:
                empty = np.empty(0, dtype=np.float32)
                return empty, empty, empty
            # Match generate_peaks() sanitization exactly
            if samples.dtype != np.float32:
                samples = samples.astype(np.float32)
            samples = np.nan_to_num(samples, nan=0.0, posinf=1.0, neginf=-1.0)
            np.clip(samples, -1.0, 1.0, out=samples)
            n_chunks = n_samples // chunk_size
            if n_chunks == 0:
                return (
                    np.array([float(np.min(samples))], dtype=np.float32),
                    np.array([float(np.max(samples))], dtype=np.float32),
                    np.array([float(np.sqrt(np.mean(samples ** 2)))], dtype=np.float32),
                )
            full_len = n_chunks * chunk_size
            trimmed = samples[:full_len].reshape(n_chunks, chunk_size)
            c_min = trimmed.min(axis=1).astype(np.float32)
            c_max = trimmed.max(axis=1).astype(np.float32)
            c_rms = np.sqrt(np.mean(trimmed ** 2, axis=1)).astype(np.float32)
            if n_samples > full_len:
                rem = samples[full_len:]
                c_min = np.append(c_min, np.float32(np.min(rem)))
                c_max = np.append(c_max, np.float32(np.max(rem)))
                c_rms = np.append(c_rms, np.float32(np.sqrt(np.mean(rem ** 2))))
            return c_min, c_max, c_rms

        peaks: Optional[WaveformPeaks] = None
        cancelled = False

        # Fast path: streaming 16-bit PCM WAV reading via built-in wave module (<3.8 GiB)
        if file_path.lower().endswith(".wav") and file_size < 3_800_000_000:
            try:
                import wave
                with wave.open(file_path, "rb") as wf:
                    if wf.getsampwidth() == 2 and wf.getcomptype() == "NONE":
                        sr = wf.getframerate()
                        n_ch = wf.getnchannels()
                        if sr > 0 and n_ch >= 1:
                            chunk_size = max(1, sr // points_per_second)
                            frames_per_read = max(chunk_size, ((60 * sr) // chunk_size) * chunk_size)
                            min_parts = []
                            max_parts = []
                            rms_parts = []
                            total_frames = 0
                            while True:
                                if is_cancelled_cb and is_cancelled_cb():
                                    cancelled = True
                                    break
                                raw_bytes = wf.readframes(frames_per_read)
                                if not raw_bytes:
                                    break
                                raw_i16 = np.frombuffer(raw_bytes, dtype=np.int16)
                                if raw_i16.size == 0:
                                    break
                                if n_ch > 1:
                                    usable = (raw_i16.size // n_ch) * n_ch
                                    if usable == 0:
                                        break
                                    samples = (raw_i16[:usable].astype(np.float32) / 32768.0).reshape(-1, n_ch).mean(axis=-1)
                                else:
                                    samples = raw_i16.astype(np.float32) / 32768.0
                                total_frames += len(samples)
                                c_min, c_max, c_rms = _chunk_to_peaks(samples, chunk_size)
                                if c_min.size > 0:
                                    min_parts.append(c_min)
                                    max_parts.append(c_max)
                                    rms_parts.append(c_rms)
                            if cancelled:
                                return None
                            if total_frames > 0 and min_parts:
                                peaks = WaveformPeaks(
                                    peaks_min=np.concatenate(min_parts),
                                    peaks_max=np.concatenate(max_parts),
                                    peaks_rms=np.concatenate(rms_parts),
                                    duration=total_frames / float(sr),
                                    sample_rate=sr,
                                    points_per_second=points_per_second,
                                )
            except Exception:
                peaks = None

        if cancelled or (is_cancelled_cb and is_cancelled_cb()):
            return None

        # Fallback path: universal streaming FFmpeg pipe extraction (16kHz s16le mono)
        if peaks is None:
            sr = 16000
            chunk_size = max(1, sr // points_per_second)
            # ~4s aligned block (~128 KB s16le) keeps cancellation & timeout polling responsive
            # while remaining an exact integer multiple of chunk_size for bit-exact peak parity.
            samples_per_block = max(chunk_size, ((4 * sr) // chunk_size) * chunk_size)
            bytes_per_sample = 2
            aligned_unit_bytes = chunk_size * bytes_per_sample
            block_bytes = samples_per_block * bytes_per_sample
            cmd = [
                ffmpeg_cmd,
                "-nostdin",
                "-v", "error",
                "-y",
                "-i", file_path,
                "-vn",
                "-f", "s16le",
                "-ac", "1",
                "-ar", str(sr),
                "pipe:1",
            ]
            ff_timeout = max(60, int((file_size / (1024.0 * 1024.0)) * 0.15) + 60)
            start_t = time.monotonic()
            proc = None
            min_parts = []
            max_parts = []
            rms_parts = []
            total_samples = 0
            pending = bytearray()
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    **get_subprocess_kwargs(),
                )
                assert proc.stdout is not None
                while True:
                    if is_cancelled_cb and is_cancelled_cb():
                        cancelled = True
                        break
                    if (time.monotonic() - start_t) > ff_timeout:
                        raise TimeoutError(f"FFmpeg waveform extraction timed out after {ff_timeout}s")
                    read_req = max(aligned_unit_bytes, block_bytes - len(pending))
                    raw = proc.stdout.read(read_req)
                    if not raw:
                        break
                    pending.extend(raw)
                    aligned_len = (len(pending) // aligned_unit_bytes) * aligned_unit_bytes
                    if aligned_len >= aligned_unit_bytes:
                        # Process aligned chunks immediately so pending stays bounded
                        if aligned_len >= block_bytes or len(pending) >= block_bytes:
                            proc_bytes = bytes(pending[:aligned_len])
                            del pending[:aligned_len]
                            samples = np.frombuffer(proc_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                            total_samples += len(samples)
                            c_min, c_max, c_rms = _chunk_to_peaks(samples, chunk_size)
                            if c_min.size > 0:
                                min_parts.append(c_min)
                                max_parts.append(c_max)
                                rms_parts.append(c_rms)

                if cancelled:
                    cls._terminate_process(proc)
                    return None

                # Drain any remaining trailing bytes (aligned or final remainder < chunk_size)
                rem_even = (len(pending) // bytes_per_sample) * bytes_per_sample
                if rem_even > 0:
                    proc_bytes = bytes(pending[:rem_even])
                    pending.clear()
                    samples = np.frombuffer(proc_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                    total_samples += len(samples)
                    c_min, c_max, c_rms = _chunk_to_peaks(samples, chunk_size)
                    if c_min.size > 0:
                        min_parts.append(c_min)
                        max_parts.append(c_max)
                        rms_parts.append(c_rms)

                remaining_timeout = max(5.0, ff_timeout - (time.monotonic() - start_t))
                rc = proc.wait(timeout=remaining_timeout)
                if rc != 0:
                    raise subprocess.CalledProcessError(rc, cmd)
                if total_samples > 0 and min_parts:
                    peaks = WaveformPeaks(
                        peaks_min=np.concatenate(min_parts),
                        peaks_max=np.concatenate(max_parts),
                        peaks_rms=np.concatenate(rms_parts),
                        duration=total_samples / float(sr),
                        sample_rate=sr,
                        points_per_second=points_per_second,
                    )
            except Exception as e:
                cls._terminate_process(proc)
                log_error(f"WaveformExtractor: FFmpeg pipe decode failed for '{file_path}': {e}")
                return None
            finally:
                if proc is not None and proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except Exception:
                        pass

        if peaks is None or peaks.num_points == 0:
            log_error(f"WaveformExtractor: decoded zero audio samples from '{file_path}'")
            return None

        if is_cancelled_cb and is_cancelled_cb():
            return None

        # 4. Save atomically to cache
        if cache_file:
            peaks.save(cache_file)

        return peaks
