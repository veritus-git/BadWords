#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: audio_routing.py
ROLE: Audio DSP, Software Boost Limiter & Linux PulseAudio/PipeWire Volume Routing
DESCRIPTION:
Provides WSOLA pitch-preserving time-stretch, PCM conversion, soft-knee boost limiter
(0-150%), and safe LC_ALL=C PID-matched Linux pactl sink-input volume updates.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import List, Optional

import numpy as np
from PySide6.QtMultimedia import QAudioFormat

MAX_VOLUME_PCT = 150

_PACTL_BIN: Optional[str] = None
_PACTL_BIN_CHECKED: bool = False


class _WsolaTimeStretch:
    """Lightweight numpy WSOLA pitch-preserving time-stretcher for 101-150% boost at non-1.0x speeds."""

    def __init__(self, channels: int, sample_rate: int):
        self.channels = max(1, int(channels))
        self.sample_rate = max(8000, int(sample_rate))
        self.hop_out = max(128, int(round(self.sample_rate * 0.016)))
        self.win_len = self.hop_out * 2
        self.fade_in = np.linspace(0.0, 1.0, self.hop_out, dtype=np.float32)[:, None]
        self.fade_out = 1.0 - self.fade_in
        self.in_buf = np.zeros((0, self.channels), dtype=np.float32)
        self.in_cursor = 0.0
        self.tail = np.zeros((self.hop_out, self.channels), dtype=np.float32)
        self.have_tail = False

    def reset(self) -> None:
        self.in_buf = np.zeros((0, self.channels), dtype=np.float32)
        self.in_cursor = 0.0
        self.tail[:] = 0.0
        self.have_tail = False

    def process(self, frames: np.ndarray, rate: float) -> np.ndarray:
        if frames.shape[0] == 0 or abs(rate - 1.0) < 0.01:
            return frames
        self.in_buf = np.concatenate([self.in_buf, frames], axis=0) if self.in_buf.shape[0] else frames.copy()
        hop_in = self.hop_out * max(0.25, min(4.0, float(rate)))
        search = max(32, self.hop_out // 3)
        out_chunks: List[np.ndarray] = []
        n_avail = self.in_buf.shape[0]
        while self.in_cursor + self.win_len + search < n_avail:
            pos = int(round(self.in_cursor))
            if self.have_tail:
                lo = max(0, pos - search // 2)
                hi = min(n_avail - self.win_len, pos + search // 2)
                best_pos = pos
                if hi > lo:
                    ref = self.tail[:, 0]
                    best_score = -1e18
                    for cand in range(lo, hi + 1, 2):
                        seg = self.in_buf[cand:cand + self.hop_out, 0]
                        score = float(np.dot(ref, seg))
                        if score > best_score:
                            best_score = score
                            best_pos = cand
                seg_head = self.in_buf[best_pos:best_pos + self.hop_out]
                out_chunks.append(self.tail * self.fade_out + seg_head * self.fade_in)
                self.tail = self.in_buf[best_pos + self.hop_out:best_pos + self.win_len].copy()
            else:
                out_chunks.append(self.in_buf[pos:pos + self.hop_out].copy())
                self.tail = self.in_buf[pos + self.hop_out:pos + self.win_len].copy()
                self.have_tail = True
            self.in_cursor += hop_in
        drop = max(0, int(self.in_cursor) - search)
        if drop > 0:
            self.in_buf = self.in_buf[drop:]
            self.in_cursor -= drop
        return np.concatenate(out_chunks, axis=0) if out_chunks else np.zeros((0, self.channels), dtype=np.float32)


def decode_pcm_to_float32(
    raw: bytes,
    sample_fmt: QAudioFormat.SampleFormat,
    channels: int,
) -> Optional[np.ndarray]:
    """Decodes interleaved PCM bytes into float32 (frames, channels) in [-1.0, 1.0]."""
    if not raw or channels <= 0:
        return None
    if sample_fmt == QAudioFormat.SampleFormat.Int16:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sample_fmt == QAudioFormat.SampleFormat.Float:
        arr = np.frombuffer(raw, dtype=np.float32).copy()
    elif sample_fmt == QAudioFormat.SampleFormat.Int32:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sample_fmt == QAudioFormat.SampleFormat.UInt8:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        return None
    n_frames = arr.size // channels
    if n_frames <= 0:
        return None
    return arr[: n_frames * channels].reshape(n_frames, channels)


def encode_float32_to_pcm(frames: np.ndarray, sample_fmt: QAudioFormat.SampleFormat) -> bytes:
    """Encodes float32 (frames, channels) back into clamped interleaved PCM bytes."""
    if frames.shape[0] == 0:
        return b""
    if sample_fmt == QAudioFormat.SampleFormat.Float:
        return np.clip(frames, -1.0, 1.0).astype(np.float32).tobytes()
    if sample_fmt == QAudioFormat.SampleFormat.Int32:
        return (np.clip(frames, -1.0, 1.0) * 2147483647.0).astype(np.int32).tobytes()
    if sample_fmt == QAudioFormat.SampleFormat.UInt8:
        return (np.clip(frames, -1.0, 1.0) * 127.0 + 128.0).astype(np.uint8).tobytes()
    return (np.clip(frames, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def apply_boost_soft_limiter(frames: np.ndarray, volume_pct: float) -> np.ndarray:
    """
    Applies software gain (>100% up to MAX_VOLUME_PCT) with a smooth-knee soft limiter:
    100% linear below 0.75 amplitude, smooth tanh compression above 0.75.
    """
    pct = max(0.0, min(float(MAX_VOLUME_PCT), float(volume_pct)))
    gain = max(1.0, pct / 100.0)
    y = frames.astype(np.float32, copy=True) * gain
    abs_y = np.abs(y)
    over = abs_y > 0.75
    if np.any(over):
        y[over] = np.sign(y[over]) * (0.75 + 0.249 * np.tanh((abs_y[over] - 0.75) / 0.25))
    return y


def _get_pactl_bin() -> Optional[str]:
    global _PACTL_BIN, _PACTL_BIN_CHECKED
    if not _PACTL_BIN_CHECKED:
        _PACTL_BIN = shutil.which("pactl")
        _PACTL_BIN_CHECKED = True
    return _PACTL_BIN


def find_linux_sink_input_ids(
    pactl_output: str,
    pid: int,
    app_name: str = "BadWordsApp",
    script_name: str = "",
) -> List[str]:
    """
    Parses English (LC_ALL=C) `pactl list sink-inputs` output into Sink Input #<id> blocks.
    Prefers exact `application.process.id = "{pid}"` matches; falls back to `application.name`
    or `script_name` ONLY when no PID match exists.
    """
    if not pactl_output:
        return []
    pid_str = str(int(pid)) if pid is not None and str(pid).isdigit() else str(pid or "").strip()
    pid_matches: List[str] = []
    fallback_matches: List[str] = []

    current_id: Optional[str] = None
    block_lines: List[str] = []

    def _flush_block(sink_id: Optional[str], lines: List[str]) -> None:
        if not sink_id:
            return
        matched_pid = False
        matched_fallback = False
        for ln in lines:
            m_pid = re.search(r'application\.process\.id\s*=\s*"([^"]+)"', ln)
            if m_pid and pid_str and m_pid.group(1).strip() == pid_str:
                matched_pid = True
                break
            if app_name:
                m_app = re.search(r'application\.name\s*=\s*"([^"]+)"', ln)
                if m_app and m_app.group(1).strip() == app_name:
                    matched_fallback = True
            if script_name and script_name in ln:
                matched_fallback = True
        if matched_pid:
            if sink_id not in pid_matches:
                pid_matches.append(sink_id)
        elif matched_fallback:
            if sink_id not in fallback_matches:
                fallback_matches.append(sink_id)

    for line in pactl_output.splitlines():
        m_hdr = re.match(r"^\s*Sink Input\s+#(\d+)\b", line)
        if m_hdr:
            _flush_block(current_id, block_lines)
            current_id = m_hdr.group(1)
            block_lines = []
        elif current_id is not None:
            block_lines.append(line)
    _flush_block(current_id, block_lines)

    return pid_matches if pid_matches else fallback_matches


def set_linux_sink_input_volume(
    target_v: int,
    pid: int,
    script_name: str = "",
    app_name: str = "BadWordsApp",
) -> bool:
    """
    Sets PulseAudio/PipeWire sink-input volume on Linux only, clamped strictly to 0..100%
    so >100% software boost is never double-amplified by the OS mixer.
    """
    # INVARIANT (Point 13): Strictly never invoke pactl on macOS or Windows.
    if not sys.platform.startswith("linux"):
        return False
    pactl_bin = _get_pactl_bin()
    if not pactl_bin:
        return False
    clamped = max(0, min(100, int(target_v)))
    env = {**os.environ, "LC_ALL": "C"}
    try:
        out = subprocess.check_output(
            [pactl_bin, "list", "sink-inputs"],
            env=env,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        sink_ids = find_linux_sink_input_ids(
            out,
            pid=pid,
            app_name=app_name,
            script_name=script_name,
        )
        for sink_id in sink_ids:
            subprocess.call(
                [pactl_bin, "set-sink-input-volume", sink_id, f"{clamped}%"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
        return bool(sink_ids)
    except Exception:
        return False
