#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: geometry.py
ROLE: Waveform Timeline Constants, Worker & Pure Math/Layout Helpers
DESCRIPTION:
Pure geometry, ruler tick selection, auto visual gain, vectorized column
peak reduction, timeline gap-filling helpers, DaVinci Resolve segment color
palette, and the cancellable background WaveformWorker QThread.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

import config
from engine.waveform import WaveformExtractor, WaveformPeaks
from osdoc import log_error


# DaVinci Resolve solid timeline clip colors (matching DaVinci Edit / Fairlight page)
RESOLVE_CLIP_COLORS: Dict[str, QColor] = {
    "normal": QColor("#2f614d"),       # DaVinci Fairlight Green
    "bad": QColor("#8c3450"),          # DaVinci Violet / Pink (Errors / Bad Takes)
    "red": QColor("#8c3450"),
    "violet": QColor("#8c3450"),
    "repeat": QColor("#2b5278"),       # DaVinci Navy / Blue (Retakes)
    "blue": QColor("#2b5278"),
    "navy": QColor("#2b5278"),
    "typo": QColor(getattr(config, "WORD_TYPO_BG", "#27ae60")),   # Matches transcript Green marker highlight (#27ae60)
    "green": QColor(getattr(config, "WORD_TYPO_BG", "#27ae60")),
    "olive": QColor(getattr(config, "WORD_TYPO_BG", "#27ae60")),
    "silence_mark": QColor("#8a7154"), # DaVinci Tan (Silence marked)
    "tan": QColor("#8a7154"),
    "silence": QColor("#8a7154"),
    "inaudible": QColor("#5e3518"),    # DaVinci Chocolate (Inaudible)
    "chocolate": QColor("#5e3518"),
}
CUT_VOID_COLOR = QColor("#0e0e0e")

_RULER_CANDIDATES: Tuple[float, ...] = (
    0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0
)
_RULER_FIVE_DIV_STEPS = frozenset((0.5, 1.0, 5.0, 10.0, 30.0, 60.0))


def get_segment_color(op_type: str) -> QColor:
    """Resolves timeline segment color for standard and custom marker types."""
    s = str(op_type).lower().strip()
    if s in RESOLVE_CLIP_COLORS:
        return RESOLVE_CLIP_COLORS[s]
    if s.startswith("custom_"):
        cname = s.split("_", 1)[1]
        hex_c = getattr(config, "RESOLVE_COLORS_HEX", {}).get(cname.capitalize()) or getattr(config, "RESOLVE_COLORS_HEX", {}).get(cname)
        if hex_c:
            return QColor(hex_c)
    hex_c = getattr(config, "RESOLVE_COLORS_HEX", {}).get(s.capitalize())
    if hex_c:
        return QColor(hex_c)
    return RESOLVE_CLIP_COLORS["normal"]


def choose_ruler_step(px_per_sec: float, min_major_px: float) -> Tuple[float, int]:
    """Selects clean NLE ruler major tick step (seconds) and minor subdivision count."""
    major_step = _RULER_CANDIDATES[-1]
    if px_per_sec > 0.0:
        for cand in _RULER_CANDIDATES:
            if cand * px_per_sec >= min_major_px:
                major_step = cand
                break
    minor_divs = 5 if major_step in _RULER_FIVE_DIV_STEPS else 4
    return major_step, minor_divs


def compute_visual_gain(peaks_max: np.ndarray, peaks_min: np.ndarray) -> float:
    """
    Purely visual auto-gain for quiet recordings (zero audio modification):
    Normal/loud recordings (p99 >= 0.35) stay at 1.0x; quiet mics scale up to 16x
    so speech peaks remain clearly legible while silence stays flat.
    """
    p_max = np.asarray(peaks_max, dtype=np.float32)
    p_min = np.asarray(peaks_min, dtype=np.float32)
    if p_max.size == 0 or p_min.size == 0:
        return 1.0
    n_pts = min(p_max.size, p_min.size)
    if n_pts > 65536:
        step = max(1, n_pts // 65536)
        p_max = p_max[:n_pts:step]
        p_min = p_min[:n_pts:step]
    amp_all = np.maximum(np.abs(p_max), np.abs(p_min))
    p99_amp = float(np.percentile(amp_all, 99.0)) if amp_all.size > 0 else 1.0
    if 1e-4 < p99_amp < 0.35:
        return float(min(16.0, max(1.0, 0.55 / p99_amp)))
    return 1.0


def compute_waveform_columns(
    peaks: WaveformPeaks,
    t_start: float,
    t_end: float,
    num_cols: int,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Vectorized per-pixel-column (v_max, v_min) reduction for the visible interval
    [t_start, t_end]. Interpolates smoothly when zoomed below 1.5 peaks/pixel and
    uses np.maximum.reduceat / np.minimum.reduceat when zoomed out.
    """
    cols_n = max(1, int(num_cols))
    vis_dur = max(1e-6, float(t_end) - float(t_start))
    total_pts = int(getattr(peaks, "num_points", 0) or 0)
    if total_pts <= 0:
        zeros = np.zeros(cols_n, dtype=np.float32)
        return zeros, zeros

    pts_per_sec = float(peaks.points_per_second)
    peaks_max = np.asarray(peaks.peaks_max, dtype=np.float32)
    peaks_min = np.asarray(peaks.peaks_min, dtype=np.float32)

    dt_per_pixel = vis_dur / float(cols_n)
    cols = np.arange(cols_n, dtype=np.float64)

    if (dt_per_pixel * pts_per_sec) < 1.5:
        exact_idx = np.clip((t_start + (cols + 0.5) * dt_per_pixel) * pts_per_sec, 0.0, float(total_pts - 1))
        idx0 = np.floor(exact_idx).astype(np.int64)
        idx1 = np.minimum(total_pts - 1, idx0 + 1)
        frac = (exact_idx - idx0).astype(np.float32)
        v_max = (1.0 - frac) * peaks_max[idx0] + frac * peaks_max[idx1]
        v_min = (1.0 - frac) * peaks_min[idx0] + frac * peaks_min[idx1]
    else:
        edges = np.linspace(t_start * pts_per_sec, t_end * pts_per_sec, cols_n + 1)
        starts = np.clip(np.floor(edges[:-1]).astype(np.int64), 0, total_pts - 1)
        ends = np.clip(np.ceil(edges[1:]).astype(np.int64), starts + 1, total_pts)
        if cols_n > 1 and np.all(starts[1:] > starts[:-1]):
            v_max = np.maximum.reduceat(peaks_max, starts)
            v_min = np.minimum.reduceat(peaks_min, starts)
            if ends[-1] < total_pts and ends[-1] > starts[-1]:
                v_max[-1] = float(np.max(peaks_max[starts[-1]:ends[-1]]))
                v_min[-1] = float(np.min(peaks_min[starts[-1]:ends[-1]]))
        else:
            exact_idx = np.clip((t_start + (cols + 0.5) * dt_per_pixel) * pts_per_sec, 0.0, float(total_pts - 1)).astype(np.int64)
            v_max = peaks_max[exact_idx]
            v_min = peaks_min[exact_idx]

    return v_max.astype(np.float32, copy=False), v_min.astype(np.float32, copy=False)


def build_filled_timeline_segments(
    surviving_ops: List[Dict[str, Any]],
    cut_ops: List[Dict[str, Any]],
    total_dur: float,
    fps: float,
) -> Tuple[List[Dict[str, Any]], List[Tuple[float, float, str]]]:
    """
    Merges surviving and cut engine operations into a continuous list of solid
    timeline segments (filling gaps with 'normal') plus extracted cut range tuples.
    """
    raw_segments: List[Dict[str, Any]] = []
    cut_ranges: List[Tuple[float, float, str]] = []
    _append_raw = raw_segments.append
    _append_cut_r = cut_ranges.append
    _res_colors = RESOLVE_CLIP_COLORS
    _get_seg_col = get_segment_color
    _has_dur = total_dur > 0

    for op in (surviving_ops or ()):
        s_s = op["start_s"]
        if s_s < 0.0:
            s_s = 0.0
        e_s = op["end_s"]
        if _has_dur and e_s > total_dur:
            e_s = total_dur
        if e_s <= s_s:
            continue
        raw_t = op["type"] if "type" in op else "normal"
        op_type = (raw_t.lower() if raw_t else "normal") if not (raw_t and raw_t.islower()) else raw_t
        col = _res_colors.get(op_type)
        if col is None:
            col = _get_seg_col(op_type)
        seg_dict: Dict[str, Any] = {
            "start_s": s_s,
            "end_s": e_s,
            "type": op_type,
            "source_type": op_type,
            "is_cut": False,
            "color": col,
        }
        if op_type == "silence_mark":
            seg_dict["silence_override_id"] = op.get("silence_override_id")
            seg_dict["silence_override_mode"] = op.get("silence_override_mode")
            seg_dict["silence_locked"] = bool(op.get("silence_locked", False))
        _append_raw(seg_dict)

    for op in (cut_ops or ()):
        s_s = op["start_s"]
        if s_s < 0.0:
            s_s = 0.0
        e_s = op["end_s"]
        if _has_dur and e_s > total_dur:
            e_s = total_dur
        if e_s <= s_s:
            continue
        raw_ct = op["cut_type"] if "cut_type" in op else "silence_cut"
        cut_type = raw_ct if raw_ct.islower() else raw_ct.lower()
        raw_st = op["source_type"] if "source_type" in op and op["source_type"] else cut_type.replace("_cut", "")
        source_type = raw_st if raw_st.islower() else raw_st.lower()
        col = _res_colors.get(source_type)
        if col is None:
            col = _get_seg_col(source_type)
        seg_dict = {
            "start_s": s_s,
            "end_s": e_s,
            "type": cut_type,
            "source_type": source_type,
            "is_cut": True,
            "color": col,
        }
        if cut_type == "silence_cut":
            seg_dict["silence_override_id"] = op.get("silence_override_id")
            seg_dict["silence_override_mode"] = op.get("silence_override_mode")
            seg_dict["silence_locked"] = bool(op.get("silence_locked", False))
        _append_raw(seg_dict)
        _append_cut_r((s_s, e_s, cut_type))

    raw_segments.sort(key=lambda s: s["start_s"])

    # Fill any gaps with 'normal' clips so the entire timeline has a solid continuous base
    cur_pos = 0.0
    filled: List[Dict[str, Any]] = []
    _append_filled = filled.append
    _norm_col = _res_colors["normal"]
    for seg in raw_segments:
        ss = seg["start_s"]
        if ss > cur_pos + 0.001:
            _append_filled({
                "start_s": cur_pos,
                "end_s": ss,
                "type": "normal",
                "is_cut": False,
                "color": _norm_col,
            })
        _append_filled(seg)
        se = seg["end_s"]
        if se > cur_pos:
            cur_pos = se

    subframe_tol = max(0.001, 0.55 / max(1.0, float(fps)))
    if total_dur > cur_pos + subframe_tol:
        filled.append({
            "start_s": cur_pos,
            "end_s": total_dur,
            "type": "normal",
            "is_cut": False,
            "color": _norm_col,
        })
    elif total_dur > cur_pos and filled:
        filled[-1]["end_s"] = total_dur

    return filled, cut_ranges


class WaveformWorker(QThread):
    """Background worker thread to extract waveform peaks without freezing the Qt UI."""
    peaks_ready = Signal(object, str)  # WaveformPeaks, audio_path
    error = Signal(str)

    def __init__(
        self,
        audio_path: str,
        points_per_second: int = 400,
        cache_dir: Optional[str] = None,
        ffmpeg_cmd: str = "ffmpeg",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.audio_path = audio_path
        self.points_per_second = points_per_second
        self.cache_dir = cache_dir
        self.ffmpeg_cmd = ffmpeg_cmd

    def run(self):
        try:
            if self.isInterruptionRequested():
                return
            # INVARIANT (Point 14): Pass isInterruptionRequested so obsolete extractions
            # abort mid-stream without decoding the full recording or saving partial cache.
            peaks = WaveformExtractor.extract_from_file(
                self.audio_path,
                points_per_second=self.points_per_second,
                cache_dir=self.cache_dir,
                ffmpeg_cmd=self.ffmpeg_cmd,
                is_cancelled_cb=self.isInterruptionRequested,
            )
            if self.isInterruptionRequested():
                return
            if peaks is not None and peaks.num_points > 0:
                self.peaks_ready.emit(peaks, self.audio_path)
            else:
                self.error.emit(f"Failed to generate waveform for {self.audio_path}")
        except Exception as e:
            if not self.isInterruptionRequested():
                log_error(f"WaveformWorker error: {e}")
                self.error.emit(str(e))
