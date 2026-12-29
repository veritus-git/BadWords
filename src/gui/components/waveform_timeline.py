#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: waveform_timeline.py
ROLE: GUI Component
DESCRIPTION:
Interactive waveform timeline preview ribbon widget with real-time playhead.
Inspired by DaVinci Resolve / Fairlight interface aesthetics.
Features pre-rendered QPixmap waveform caching for stable 60 FPS scrubbing,
cut range hatching (solid vs hatched), High-DPI scaling, and bidirectional playhead synchronization.
"""

from __future__ import annotations

import bisect
import copy
import html
import math
import os
import time
from typing import Optional, List, Dict, Any, Tuple

import numpy as np
from PySide6.QtCore import Qt, QRectF, QPointF, QPoint, QLineF, Signal, QThread, QTimer, QSize
from PySide6.QtGui import (
    QPainter,
    QColor,
    QPen,
    QBrush,
    QPainterPath,
    QPixmap,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget, QSizePolicy, QMenu

import config
from engine.waveform import WaveformPeaks, WaveformExtractor
from gui.utils import get_vector_icon, get_vector_pixmap
from osdoc import log_info, log_error


# DaVinci Resolve solid timeline clip colors (matching DaVinci Edit / Fairlight page)
RESOLVE_CLIP_COLORS = {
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
            peaks = WaveformExtractor.extract_from_file(
                self.audio_path,
                points_per_second=self.points_per_second,
                cache_dir=self.cache_dir,
                ffmpeg_cmd=self.ffmpeg_cmd,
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


class WaveformTimelineWidget(QWidget):
    """
    DaVinci Resolve / Fairlight styled NLE waveform timeline ribbon.
    Features a top time ruler + padlock lane above the waveform, vectorized NumPy
    QPixmap waveform rendering for 60-144 FPS zooming/panning, zero-lag word
    boundary dragging with magnetic snapping, BadWords custom tooltips, and
    bidirectional transcript jump/highlight synchronization.
    """
    seek_requested = Signal(float, bool)  # Emits (target_timestamp_s, sync_resolve)
    scrub_started = Signal()
    scrub_finished = Signal()
    word_timing_changed = Signal()
    segments_changed = Signal()
    show_in_transcript_requested = Signal(object)  # Emits target word dict

    _MIN_WORD_DUR_S = 0.020
    _COUPLED_GAP_S = 0.045
    _AUTO_LOCK_MS = 3000
    _SCROLL_RES = 100000

    def __init__(self, parent: Optional[QWidget] = None, main_window: Optional[QWidget] = None):
        super().__init__(parent)
        self.main_window = main_window

        # State
        self._peaks: Optional[WaveformPeaks] = None
        self._audio_path: Optional[str] = None
        self._clip_name: str = (
            main_window.txt("lbl_a1_timeline_audio", "A1: Timeline Audio")
            if (main_window and hasattr(main_window, "txt"))
            else "A1: Timeline Audio"
        )
        self._duration: float = 0.0
        self._playhead_time: float = 0.0
        self._is_scrubbing: bool = False
        self._is_panning: bool = False
        self._pan_start_x: float = 0.0
        self._pan_start_view_t: float = 0.0
        self._hover_x: Optional[float] = None
        self._hover_pos: Optional[QPointF] = None
        self._cursor_follow_active: bool = False
        self._cursor_follow_last_seek_mono: float = 0.0
        self._cursor_follow_pending_x: Optional[float] = None
        self._cursor_follow_throttle_timer = QTimer(self)
        self._cursor_follow_throttle_timer.setSingleShot(True)
        self._cursor_follow_throttle_timer.setInterval(16)
        self._cursor_follow_throttle_timer.timeout.connect(self._flush_cursor_follow_seek)
        self._worker: Optional[WaveformWorker] = None

        # Zoom & Viewport Pan State
        self._zoom_level: float = 1.0  # 1.0 = Fit all, up to 0.2s visible
        self._view_start_time: float = 0.0
        self._prev_zoom_state: Optional[Tuple[float, float]] = None
        self._cached_default_offset: float = 0.0
        self._track_clip_height: int = config.S(112)

        # Cuts & Marking Ranges for Visual Design System (Solid vs Hatched)
        self._words_data: Optional[List[Dict[str, Any]]] = None
        self._cut_ranges: List[Tuple[float, float, str]] = []  # (start_s, end_s, type)
        self._timeline_segments: List[Dict[str, Any]] = []
        self._seg_ends: List[float] = []
        self._cuts_version: int = 0
        self._word_timings_version: int = 0
        self._words_cache_gen: int = 0
        self._cached_words_ref: Any = None
        self._cached_words_len: int = -1
        self._cached_words_gen: int = -1
        self._cached_real_words: List[Dict[str, Any]] = []
        self._cached_word_groups: List[List[Dict[str, Any]]] = []
        self._cached_word_starts: List[float] = []
        self._cached_default_off: float = 0.0
        self._show_word_bounds: bool = True
        self._snap_enabled: bool = True
        if main_window and hasattr(main_window, "engine") and main_window.engine:
            try:
                _p = main_window.engine.load_preferences() or {}
                self._show_word_bounds = bool(_p.get("show_word_bounds", _p.get("exp_show_word_bounds", True)))
                self._snap_enabled = bool(_p.get("timeline_snap_enabled", True))
                self._cached_default_offset = float(_p.get("offset", 0.133))
                saved_th = int(_p.get("timeline_track_height", 0) or 0)
                if saved_th >= 54:
                    self._track_clip_height = config.S(saved_th)
            except Exception:
                pass

        # Live transcription boundary (seconds)
        self._transcribed_until_s: Optional[float] = None

        # Multi-clip layout table (list of {start_s, end_s, name, track})
        self._clips_layout: List[Dict[str, Any]] = []

        # Interactive word & silence boundary handles, hover spans, snapping & lock hitboxes
        self._hover_handle: Optional[Dict[str, Any]] = None
        self._hover_word_idx: Optional[int] = None
        self._hover_suppressed_id: Optional[str] = None
        self._hover_hidden_word_id: Optional[str] = None
        self._active_drag: Optional[Dict[str, Any]] = None
        self._snap_indicator: Optional[Tuple[float, str]] = None
        self._pending_lock_edges: Dict[Tuple[int, str], Tuple[Dict[str, Any], str]] = {}
        self._padlock_hitboxes: List[Tuple[QRectF, Dict[str, Any]]] = []
        self._line_hitboxes: List[Tuple[float, Dict[str, Any]]] = []
        self._word_span_hitboxes: List[Tuple[QRectF, int, Dict[str, Any]]] = []
        self._silence_span_hitboxes: List[Tuple[QRectF, Dict[str, Any]]] = []
        self._suppressed_span_hitboxes: List[Tuple[QRectF, Dict[str, Any]]] = []
        self._hidden_word_hitboxes: List[Tuple[QRectF, Dict[str, Any]]] = []
        self._silence_mark_mode: bool = False
        self._silence_active_mode: bool = False
        self._auto_lock_timer = QTimer(self)
        self._auto_lock_timer.setSingleShot(True)
        self._auto_lock_timer.setInterval(self._AUTO_LOCK_MS)
        self._auto_lock_timer.timeout.connect(self._commit_pending_locks)

        # BadWords custom tooltip state (never uses native system QToolTip)
        from gui.widgets.tooltip import TOOLTIP_DELAY_MS
        self._bw_tooltip_managed = True
        self._local_tooltip = None
        self._tooltip_pending_text: str = ""
        self._tooltip_pending_pos: Optional[QPoint] = None
        self._tooltip_active_key: Optional[str] = None
        self._tooltip_timer = QTimer(self)
        self._tooltip_timer.setSingleShot(True)
        self._tooltip_timer.setInterval(TOOLTIP_DELAY_MS)
        self._tooltip_timer.timeout.connect(self._flush_bw_tooltip)

        # Pre-rendered cache
        self._waveform_pixmap: Optional[QPixmap] = None
        self._needs_pixmap_rebuild: bool = True
        self._bg_backdrop_pixmap: Optional[QPixmap] = None
        self._bg_backdrop_key: Optional[tuple] = None
        self._wf_unit_pixmap: Optional[QPixmap] = None
        self._wf_unit_key: Optional[tuple] = None

        self._track_clip_height_f: float = float(self._track_clip_height)
        self._save_height_timer = QTimer(self)
        self._save_height_timer.setSingleShot(True)
        self._save_height_timer.setInterval(350)
        self._save_height_timer.timeout.connect(self._flush_track_height_pref)

        # High-precision Horizontal ScrollBar for silky panning when zoomed in
        from PySide6.QtWidgets import QScrollBar, QPushButton, QHBoxLayout
        self.scrollbar = QScrollBar(Qt.Horizontal, self)
        self.scrollbar.setObjectName("TimelineScrollBar")
        self.scrollbar.setStyleSheet(f"""
            QScrollBar:horizontal {{
                height: {config.S(8)}px;
                background: #141414;
                margin: 0px;
                border: none;
                border-radius: {config.S(4)}px;
            }}
            QScrollBar::handle:horizontal {{
                background: #363636;
                min-width: {config.S(28)}px;
                border-radius: {config.S(4)}px;
            }}
            QScrollBar::handle:horizontal:hover {{
                background: #4e4e4e;
            }}
            QScrollBar::handle:horizontal:pressed {{
                background: #23a559;
            }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
                width: 0px;
                height: 0px;
                background: transparent;
            }}
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
                background: transparent;
            }}
        """)
        self.scrollbar.setRange(0, self._SCROLL_RES)
        self.scrollbar.setValue(0)
        self.scrollbar.hide()
        self.scrollbar.valueChanged.connect(self._on_scrollbar_changed)
        self.scrollbar.actionTriggered.connect(self._on_user_manual_viewport_nav)

        # Widget styling & sizing
        self.setObjectName("WaveformTimelineWidget")
        self.setMinimumHeight(config.S(138))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.ArrowCursor)

    # -------------------------------------------------------------------------
    # BadWords Custom Tooltip Helpers (IDETooltip - Zero System QToolTip)
    # -------------------------------------------------------------------------

    def _get_bw_tooltip(self):
        mw = self.main_window
        tip = getattr(mw, "shared_tooltip", None) if mw is not None else None
        if tip is not None:
            return tip
        from gui.widgets.tooltip import resolve_tooltip_widget
        return resolve_tooltip_widget(self)

    def _schedule_bw_tooltip(self, key: str, text: str, global_pos: QPoint) -> None:
        if not text:
            self._hide_bw_tooltip()
            return
        self._tooltip_pending_text = text
        self._tooltip_pending_pos = QPoint(global_pos)
        tip = self._get_bw_tooltip()
        if tip is not None and tip.isVisible() and self._tooltip_active_key == key:
            tip.show_global(text, global_pos)
            return
        if tip is not None and tip.isVisible():
            self._tooltip_active_key = key
            tip.show_global(text, global_pos)
            return
        self._tooltip_active_key = key
        self._tooltip_timer.start()

    def _flush_bw_tooltip(self) -> None:
        if not self._tooltip_pending_text or self._tooltip_pending_pos is None:
            return
        if self._active_drag is not None or self._is_scrubbing or self._is_panning:
            return
        tip = self._get_bw_tooltip()
        if tip is not None:
            tip.show_global(self._tooltip_pending_text, self._tooltip_pending_pos)

    def _hide_bw_tooltip(self) -> None:
        self._tooltip_timer.stop()
        self._tooltip_pending_text = ""
        self._tooltip_pending_pos = None
        self._tooltip_active_key = None
        tip = self._get_bw_tooltip()
        if tip is not None and tip.isVisible():
            tip.hide()

    def _on_user_manual_viewport_nav(self, *_args) -> None:
        """
        2A Resilient Catch-Playhead:
        - NEVER turns off the Keep centered switch automatically.
        - Zooming or scrolling while paused leaves follow completely intact.
        - Panning the timeline away during active playback temporarily pauses Page Scroll
          ONLY once the playhead leaves the visible viewport (never hijacking your view),
          and panning back over the playhead resumes follow automatically.
        """
        mw = self.main_window
        ap = getattr(mw, "audio_preview", None) if mw is not None else None
        if ap is None:
            return
        tgl = getattr(ap, "tgl_centered", None)
        if tgl is None or not getattr(tgl, "isChecked", lambda: False)():
            return
        is_playing = bool(getattr(ap, "is_playing", lambda: False)())
        if not is_playing:
            return
        vis_dur = self.visible_duration()
        t0 = self._view_start_time
        t1 = t0 + vis_dur
        if self._playhead_time < t0 or self._playhead_time > t1:
            if hasattr(ap, "pause_timeline_follow"):
                ap.pause_timeline_follow()
            else:
                ap._timeline_follow_paused = True
        else:
            ap._timeline_follow_paused = False

    # -------------------------------------------------------------------------
    # Public API
    # -------------------------------------------------------------------------

    def set_waveform_data(
        self,
        peaks: Optional[WaveformPeaks],
        clip_name: Optional[str] = None,
        audio_path: Optional[str] = None,
    ) -> None:
        """Sets pre-computed waveform peak data and refreshes the display."""
        self._peaks = peaks
        self._wf_unit_pixmap = None
        self._wf_unit_key = None
        if audio_path is not None:
            self._audio_path = audio_path
        if clip_name:
            self._clip_name = clip_name
        if peaks is not None:
            self._duration = peaks.duration
        self._zoom_level = 1.0
        self._view_start_time = 0.0
        self._sync_scrollbar()
        self._needs_pixmap_rebuild = True
        self._cuts_version += 1
        self._word_timings_version += 1
        self._words_cache_gen += 1
        self.segments_changed.emit()
        self.update()

    def set_transcription_progress(self, seconds: Optional[float]) -> None:
        """
        Sets the live transcription progress boundary in seconds.
        Everything to the right is greyed out as inactive until transcribed.
        Pass None to remove the boundary (transcription finished).
        """
        self._transcribed_until_s = max(0.0, float(seconds)) if seconds is not None else None
        self.update()

    def set_clips_layout(self, clips: Optional[List[Dict[str, Any]]]) -> None:
        """
        Sets multi-clip layout table (list of {start_s, end_s, name, track})
        for standalone files or Resolve timeline tracks.
        """
        self._clips_layout = clips or []
        self._needs_pixmap_rebuild = True
        self.update()

    def reset_view_for_new_session(self) -> None:
        """Resets waveform data, zoom, clip layout, lock timers, worker, and viewport cleanly when starting a new session."""
        if self._worker is not None:
            w = self._worker
            self._worker = None
            try:
                w.peaks_ready.disconnect()
            except Exception:
                pass
            try:
                w.error.disconnect()
            except Exception:
                pass
            try:
                if w.isRunning():
                    w.requestInterruption()
                    pool = getattr(self, "_retiring_workers", None)
                    if not isinstance(pool, list):
                        pool = []
                        self._retiring_workers = pool
                    pool.append(w)

                    def _cleanup_wf_worker(thr=w):
                        try:
                            p = getattr(self, "_retiring_workers", None)
                            if isinstance(p, list) and thr in p:
                                p.remove(thr)
                        except Exception:
                            pass
                        try:
                            thr.deleteLater()
                        except Exception:
                            pass

                    w.finished.connect(_cleanup_wf_worker)
            except Exception:
                pass
        if hasattr(self, "_auto_lock_timer") and self._auto_lock_timer is not None:
            self._auto_lock_timer.stop()
        if hasattr(self, "_tooltip_timer") and self._tooltip_timer is not None:
            self._tooltip_timer.stop()
        if hasattr(self, "_save_height_timer") and self._save_height_timer is not None:
            self._save_height_timer.stop()
        self._pending_lock_edges.clear()
        self._active_drag = None
        self._hover_handle = None
        self._hover_word_idx = None
        self._hover_suppressed_id = None
        self._hover_hidden_word_id = None
        self._snap_indicator = None
        self._is_scrubbing = False
        self._is_panning = False
        self._cursor_follow_active = False
        self._cursor_follow_pending_x = None
        if hasattr(self, "_cursor_follow_throttle_timer") and self._cursor_follow_throttle_timer is not None:
            self._cursor_follow_throttle_timer.stop()
        self._padlock_hitboxes.clear()
        self._line_hitboxes.clear()
        self._word_span_hitboxes.clear()
        self._silence_span_hitboxes.clear()
        self._suppressed_span_hitboxes.clear()
        self._hidden_word_hitboxes.clear()
        self._clips_layout = []
        self._prev_zoom_state = None
        self._audio_path = None
        self._peaks = None
        self._wf_unit_pixmap = None
        self._wf_unit_key = None
        self._bg_backdrop_pixmap = None
        self._bg_backdrop_key = None
        self._words_data = []
        self._cached_words_ref = None
        self._cached_words_len = -1
        self._cached_words_gen = -1
        self._cached_real_words = []
        self._cached_word_groups = []
        self._cached_word_starts = []
        self._cut_ranges.clear()
        self._timeline_segments = []
        self._seg_ends = []
        self._duration = 0.0
        self._zoom_level = 1.0
        self._view_start_time = 0.0
        self._playhead_time = 0.0
        self._transcribed_until_s = None
        self._sync_scrollbar()
        self._needs_pixmap_rebuild = True
        self._cuts_version += 1
        self._word_timings_version += 1
        self._words_cache_gen += 1
        self.update()

    def load_from_audio(
        self,
        audio_path: str,
        clip_name: Optional[str] = None,
        duration: Optional[float] = None,
        track_name: Optional[str] = None,
    ) -> None:
        """
        Loads waveform from audio file in background without blocking the UI.
        If the file has already been loaded, avoids duplicate processing and preserves user zoom.
        """
        if not audio_path or not os.path.isfile(audio_path):
            return

        effective_name = clip_name or track_name
        if effective_name:
            self._clip_name = effective_name
        if duration and duration > 0:
            self._duration = duration
        is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
        if not is_transcribing:
            self._transcribed_until_s = None

        if self._audio_path == audio_path and self._peaks is not None and self._peaks.num_points > 0:
            self._needs_pixmap_rebuild = True
            self.update()
            return  # Already loaded - keep current zoom and viewport intact!

        self._audio_path = audio_path

        # Determine temp cache folder
        cache_dir = None
        if self.main_window and hasattr(self.main_window, "engine") and hasattr(self.main_window.engine, "os_doc"):
            cache_dir = self.main_window.engine.os_doc.get_temp_folder()

        ffmpeg_cmd = "ffmpeg"
        if self.main_window and hasattr(self.main_window, "engine"):
            ffmpeg_cmd = getattr(self.main_window.engine, "ffmpeg_cmd", "ffmpeg")

        # Do not launch a duplicate WaveformWorker when one is already computing this exact audio
        if self._worker is not None and self._worker.isRunning():
            if getattr(self._worker, "audio_path", None) == audio_path:
                return
            try:
                self._worker.peaks_ready.disconnect()
            except Exception:
                pass
            try:
                self._worker.error.disconnect()
            except Exception:
                pass
            self._worker.requestInterruption()

        self._worker = WaveformWorker(
            audio_path=audio_path,
            points_per_second=400,
            cache_dir=cache_dir,
            ffmpeg_cmd=ffmpeg_cmd,
            parent=self,
        )
        self._worker.peaks_ready.connect(self._on_peaks_ready)
        self._worker.error.connect(self._on_peaks_error)
        self._worker.start()

    def set_words_data(
        self,
        words_data: Optional[List[Dict[str, Any]]],
        *,
        streaming_mode: bool = False,
        color_only: bool = False,
    ) -> None:
        """
        Passes transcript words to calculate visual cut ranges (Solid vs Hatched)
        and refreshes cached alignment offset so paintEvent never reads disk.
        When `streaming_mode=True` and waveform peaks are already cached, skips full
        waveform-peak pixmap rebuilds so 300-600 streaming chunks stay lightweight.
        When `color_only=True` and the words list identity/length did not change,
        keeps `_word_timings_version` stable so audio karaoke highlight index isn't rebuilt.
        """
        prev_words = self._words_data
        new_words = words_data or []
        timings_changed = (
            not color_only
            or prev_words is not new_words
            or len(prev_words or []) != len(new_words)
        )
        if words_data is not self._words_data:
            self.clear_pending_locks()
        self._words_data = new_words
        if timings_changed:
            self._word_timings_version += 1
        if self._duration <= 0.0 and self._words_data:
            try:
                max_end = max(
                    (float(w.get("end", 0.0)) for w in self._words_data if isinstance(w, dict)),
                    default=0.0,
                )
                meta_dur = float(self._words_data[0].get("meta_audio_duration", 0.0) or 0.0) if isinstance(self._words_data[0], dict) else 0.0
                cand_dur = max(max_end, meta_dur)
                if cand_dur > 0.0:
                    self._duration = cand_dur
            except Exception:
                pass
        head_asr_ver = (
            self._words_data[0].get("meta_asr_version")
            if (self._words_data and isinstance(self._words_data[0], dict))
            else None
        )
        if head_asr_ver is None and self._words_data:
            for _w0 in self._words_data:
                if isinstance(_w0, dict) and _w0.get("type") != "silence":
                    head_asr_ver = _w0.get("meta_asr_version")
                    break
        if head_asr_ver == 2:
            self._cached_default_offset = 0.0
        elif self.main_window and hasattr(self.main_window, "engine") and self.main_window.engine:
            try:
                _p = self.main_window.engine.load_preferences() or {}
                self._cached_default_offset = float(_p.get("offset", 0.133))
            except Exception:
                self._cached_default_offset = 0.0
        self._recalculate_cut_ranges()
        if not (streaming_mode and self._peaks is not None and self._wf_unit_pixmap is not None):
            self._needs_pixmap_rebuild = True
        self.update()

    def set_show_word_bounds(self, enabled: bool) -> None:
        """Toggles drawing live word cut anchors and labels on zoomed waveform."""
        enabled = bool(enabled)
        if self._show_word_bounds != enabled:
            self._show_word_bounds = enabled
            self.update()

    def set_snap_enabled(self, enabled: bool) -> None:
        """Toggles magnetic boundary snapping (DaVinci Resolve N shortcut)."""
        enabled = bool(enabled)
        if self._snap_enabled != enabled:
            self._snap_enabled = enabled
            if not enabled:
                self._snap_indicator = None
            self.update()

    def jump_playhead_to_cursor(self, sync_resolve: bool = False) -> bool:
        """Jumps the playhead directly to the timestamp under the mouse cursor (DaVinci / C shortcut)."""
        if self._duration <= 0:
            return False
        clip_rect = self._get_clip_rect()
        rw = clip_rect.width()
        if rw <= 0:
            return False

        pos_x = self._hover_x
        if pos_x is None:
            from PySide6.QtGui import QCursor
            local_pt = self.mapFromGlobal(QCursor.pos())
            if self.rect().contains(local_pt):
                pos_x = float(local_pt.x())
        if pos_x is None:
            return False

        self._update_from_mouse_x(float(pos_x), sync_resolve=sync_resolve)
        return True

    def begin_cursor_follow(self) -> bool:
        """Starts hold-C continuous cursor-following playhead mode (pauses Keep centered page-scroll)."""
        if self._duration <= 0:
            return False
        self._cursor_follow_active = True
        self._cursor_follow_pending_x = None
        self._cursor_follow_last_seek_mono = time.monotonic()
        return self.jump_playhead_to_cursor(sync_resolve=False)

    def end_cursor_follow(self) -> None:
        """Ends hold-C cursor-following playhead mode and flushes any pending throttled seek."""
        if not getattr(self, "_cursor_follow_active", False):
            return
        if hasattr(self, "_cursor_follow_throttle_timer") and self._cursor_follow_throttle_timer is not None:
            self._cursor_follow_throttle_timer.stop()
        pending_x = self._cursor_follow_pending_x
        self._cursor_follow_pending_x = None
        self._cursor_follow_active = False
        if pending_x is not None and self._duration > 0:
            self._update_from_mouse_x(float(pending_x), sync_resolve=False)

    def _flush_cursor_follow_seek(self) -> None:
        if not getattr(self, "_cursor_follow_active", False):
            self._cursor_follow_pending_x = None
            return
        pending_x = self._cursor_follow_pending_x
        if pending_x is not None and self._duration > 0:
            self._cursor_follow_pending_x = None
            self._cursor_follow_last_seek_mono = time.monotonic()
            self._update_from_mouse_x(float(pending_x), sync_resolve=False)

    def _apply_cursor_follow_x(self, mouse_x: float) -> None:
        """Updates visual playhead immediately and throttles player seek_requested to ~16ms."""
        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        rw = clip_rect.width()
        if rw <= 0 or self._duration <= 0:
            return
        vis_dur = self.visible_duration()
        pct = max(0.0, min(1.0, (mouse_x - rx) / rw))
        target_t = max(0.0, min(self._duration, self._view_start_time + (pct * vis_dur)))
        is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
        if is_transcribing and self._transcribed_until_s is not None:
            target_t = min(self._transcribed_until_s, target_t)
        self._playhead_time = target_t
        self.update()

        now_mono = time.monotonic()
        if now_mono - float(getattr(self, "_cursor_follow_last_seek_mono", 0.0)) >= 0.016:
            self._cursor_follow_pending_x = None
            if hasattr(self, "_cursor_follow_throttle_timer") and self._cursor_follow_throttle_timer.isActive():
                self._cursor_follow_throttle_timer.stop()
            self._cursor_follow_last_seek_mono = now_mono
            self.seek_requested.emit(target_t, False)
        else:
            self._cursor_follow_pending_x = float(mouse_x)
            if hasattr(self, "_cursor_follow_throttle_timer") and not self._cursor_follow_throttle_timer.isActive():
                self._cursor_follow_throttle_timer.start()

    def _recalculate_cut_ranges(self) -> None:
        """Extracts solid clip segments and cut ranges directly from engine calculation."""
        self._cut_ranges.clear()
        self._timeline_segments = []
        self._seg_ends = []

        total_dur = self._duration if self._duration > 0 else 0.0

        if not self._words_data or not self.main_window or not hasattr(self.main_window, "engine"):
            if total_dur > 0:
                self._timeline_segments = [{
                    "start_s": 0.0,
                    "end_s": total_dur,
                    "type": "normal",
                    "is_cut": False,
                    "color": RESOLVE_CLIP_COLORS["normal"],
                }]
                self._seg_ends = [total_dur]
            if self.main_window:
                if hasattr(self.main_window, '_update_silence_stats'):
                    self.main_window._update_silence_stats([], [], 0.0)
                if hasattr(self.main_window, '_update_color_legend'):
                    self.main_window._update_color_legend([], [])
                if hasattr(self.main_window, '_update_text_cut_preview'):
                    self.main_window._update_text_cut_preview([], [])
            self._cuts_version += 1
            self._words_cache_gen += 1
            self.segments_changed.emit()
            return

        prefs = self.main_window.engine.load_preferences() or {}
        if hasattr(self.main_window, 'tgl_silence_cut'):
            prefs['silence_cut'] = self.main_window.tgl_silence_cut.isChecked()
        if hasattr(self.main_window, 'tgl_silence_mark'):
            prefs['silence_mark'] = self.main_window.tgl_silence_mark.isChecked()
        if hasattr(self.main_window, 'tgl_show_inaudible'):
            prefs['show_inaudible'] = self.main_window.tgl_show_inaudible.isChecked()
        if hasattr(self.main_window, 'tgl_mark_inaudible'):
            prefs['mark_inaudible'] = self.main_window.tgl_mark_inaudible.isChecked()
        if hasattr(self.main_window, 'tgl_show_typos'):
            prefs['show_typos'] = self.main_window.tgl_show_typos.isChecked()
        if hasattr(self.main_window, '_get_active_auto_cut_colors'):
            prefs['auto_cut_colors'] = self.main_window._get_active_auto_cut_colors()
        else:
            auto_cut = list(prefs.get('auto_cut_colors', []))
            if hasattr(self.main_window, 'color_cut_buttons'):
                for c_name, btn in self.main_window.color_cut_buttons.items():
                    aliases = self.main_window._normalize_color_aliases(c_name) if hasattr(self.main_window, '_normalize_color_aliases') else {c_name.lower()}
                    if btn.isChecked():
                        if not any(c.lower() in aliases for c in auto_cut):
                            auto_cut.append(c_name)
                    else:
                        auto_cut = [c for c in auto_cut if c.lower() not in aliases]
            prefs['auto_cut_colors'] = auto_cut

        fps = 60.0
        if hasattr(self.main_window.engine, 'resolve_handler') and self.main_window.engine.resolve_handler:
            fps = getattr(self.main_window.engine.resolve_handler, 'fps', 60.0) or 60.0
        if total_dur > 0:
            prefs['audio_duration_s'] = float(total_dur)

        self._silence_mark_mode = bool(prefs.get('silence_mark', False) and not prefs.get('silence_cut', False))
        self._silence_active_mode = bool(prefs.get('silence_cut', False) or prefs.get('silence_mark', False))

        surviving_ops, cut_ops = self.main_window.engine.calculate_timeline_structure_with_cuts(
            self._words_data, fps, prefs
        )
        if hasattr(self.main_window, '_update_silence_stats'):
            self.main_window._update_silence_stats(surviving_ops, cut_ops, total_dur)
        if hasattr(self.main_window, '_update_color_legend'):
            self.main_window._update_color_legend(surviving_ops, cut_ops)
        if hasattr(self.main_window, '_update_text_cut_preview'):
            self.main_window._update_text_cut_preview(surviving_ops, cut_ops)

        raw_segments = []
        _append_raw = raw_segments.append
        _append_cut_r = self._cut_ranges.append
        _res_colors = RESOLVE_CLIP_COLORS
        _get_seg_col = get_segment_color
        _has_dur = total_dur > 0
        for op in surviving_ops:
            s_s = op['start_s']
            if s_s < 0.0:
                s_s = 0.0
            e_s = op['end_s']
            if _has_dur and e_s > total_dur:
                e_s = total_dur
            if e_s <= s_s:
                continue
            raw_t = op['type'] if 'type' in op else 'normal'
            op_type = (raw_t.lower() if raw_t else 'normal') if not (raw_t and raw_t.islower()) else raw_t
            col = _res_colors.get(op_type)
            if col is None:
                col = _get_seg_col(op_type)
            seg_dict = {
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

        for op in cut_ops:
            s_s = op['start_s']
            if s_s < 0.0:
                s_s = 0.0
            e_s = op['end_s']
            if _has_dur and e_s > total_dur:
                e_s = total_dur
            if e_s <= s_s:
                continue
            raw_ct = op['cut_type'] if 'cut_type' in op else 'silence_cut'
            cut_type = raw_ct if raw_ct.islower() else raw_ct.lower()
            raw_st = op['source_type'] if 'source_type' in op and op['source_type'] else cut_type.replace('_cut', '')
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
        filled = []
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
                "color": RESOLVE_CLIP_COLORS["normal"],
            })
        elif total_dur > cur_pos and filled:
            filled[-1]["end_s"] = total_dur

        self._timeline_segments = filled
        self._seg_ends = [float(s["end_s"]) for s in filled]
        self._cuts_version += 1
        self._words_cache_gen += 1
        self.segments_changed.emit()

    def set_playhead_time(self, seconds: float) -> None:
        """
        Updates the playhead position in seconds and requests an ultra-fast repaint.
        Called on playback tick (60-144 FPS) without rebuilding the waveform pixmap!
        INVARIANT (4A): Never hijack/auto-scroll viewport when Keep Centered is OFF.
        """
        seconds = max(0.0, seconds)
        if self._duration > 0:
            seconds = min(self._duration, seconds)
        is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
        if is_transcribing and self._transcribed_until_s is not None:
            seconds = min(self._transcribed_until_s, seconds)

        if abs(self._playhead_time - seconds) > 0.0005:
            self._playhead_time = seconds

            # Auto-scroll ONLY when Keep Centered is explicitly enabled and user isn't interacting
            if (
                self._duration > 0
                and self._zoom_level > 1.01
                and not self._is_scrubbing
                and not self._is_panning
                and self._active_drag is None
                and not getattr(self, "_cursor_follow_active", False)
            ):
                keep_centered = False
                follow_paused = False
                if self.main_window and hasattr(self.main_window, 'audio_preview') and self.main_window.audio_preview:
                    ap = self.main_window.audio_preview
                    keep_centered = bool(getattr(ap.tgl_centered, 'isChecked', lambda: False)())
                    follow_paused = bool(getattr(ap, '_timeline_follow_paused', False))

                if keep_centered and not follow_paused:
                    # DaVinci Resolve "Page Scroll": waveform stays rock-steady while playhead travels
                    # left-to-right, then flips cleanly so playhead resumes at ~15% from left edge.
                    vis_dur = self.visible_duration()
                    t0 = self._view_start_time
                    if seconds < t0 or seconds > t0 + vis_dur * 0.92:
                        self.scroll_to_time(seconds - vis_dur * 0.15)

            self.update()

    def ensure_playhead_visible_on_play(self) -> None:
        """
        When playback starts while the playhead is outside the current zoomed viewport,
        auto-enables Keep Centered (Page Scroll) and flips viewport so playhead sits at ~15% from left.
        """
        if self._duration <= 0 or self._zoom_level <= 1.01:
            return
        vis_dur = self.visible_duration()
        t0 = self._view_start_time
        t1 = t0 + vis_dur
        if self._playhead_time < t0 or self._playhead_time > t1:
            mw = self.main_window
            ap = getattr(mw, "audio_preview", None) if mw is not None else None
            if ap is not None and hasattr(ap, "resume_follow"):
                ap.resume_follow()
            tgl = getattr(ap, "tgl_centered", None) if ap is not None else None
            if tgl is not None and not getattr(tgl, "isChecked", lambda: False)():
                try:
                    tgl.setChecked(True)
                except Exception:
                    pass
            self.scroll_to_time(self._playhead_time - vis_dur * 0.15)

    def adjust_track_height(self, delta_px: float) -> None:
        """DaVinci Resolve Shift+Scroll vertical track height zoom inside the timeline workspace."""
        ruler = self._get_ruler_rect()
        sb_h = float(config.S(14)) if (hasattr(self, 'scrollbar') and self.scrollbar.isVisible()) else float(config.S(6))
        avail_h = float(max(config.S(54), int(self.height() - (ruler.bottom() + config.S(4)) - sb_h)))
        min_h = float(config.S(54))
        cur_f = float(getattr(self, "_track_clip_height_f", float(self._track_clip_height)))
        new_f = max(min_h, min(avail_h, cur_f + float(delta_px)))
        self._track_clip_height_f = new_f
        new_h = int(round(new_f))
        if new_h != self._track_clip_height:
            self._track_clip_height = new_h
            self._needs_pixmap_rebuild = True
            self.update()
            self._save_height_timer.start()

    def _flush_track_height_pref(self) -> None:
        """Persists vertical track height lazily in scale-independent base units after Shift+Scroll gestures finish."""
        if self.main_window and hasattr(self.main_window, "engine") and self.main_window.engine:
            try:
                scale = max(0.25, float(getattr(config, "SCALE_FACTOR", 1.0) or 1.0))
                base_th = max(54, int(round(float(self._track_clip_height) / scale)))
                self.main_window.engine.save_preferences({"timeline_track_height": base_th})
            except Exception:
                pass

    def set_clip_info(self, clip_name: str, duration: Optional[float] = None) -> None:
        """Updates clip label or duration badge."""
        self._clip_name = clip_name
        if duration is not None and duration > 0:
            self._duration = duration
        self._needs_pixmap_rebuild = True
        self.update()

    # Alias for backward compatibility
    set_track_info = set_clip_info

    def clear(self) -> None:
        """Resets waveform data and playhead state."""
        self._hide_bw_tooltip()
        self.clear_pending_locks()
        self._hover_handle = None
        self._hover_word_idx = None
        self._active_drag = None
        self._snap_indicator = None
        self._padlock_hitboxes.clear()
        self._line_hitboxes.clear()
        self._word_span_hitboxes.clear()
        self._peaks = None
        self._wf_unit_pixmap = None
        self._wf_unit_key = None
        self._bg_backdrop_pixmap = None
        self._bg_backdrop_key = None
        self._audio_path = None
        self._duration = 0.0
        self._playhead_time = 0.0
        self._words_data = None
        self._cut_ranges.clear()
        self._transcribed_until_s = None
        self._clips_layout = []
        self._zoom_level = 1.0
        self._view_start_time = 0.0
        self._seg_ends = []
        self._sync_scrollbar()
        self._needs_pixmap_rebuild = True
        self._cuts_version += 1
        self._word_timings_version += 1
        self._words_cache_gen += 1
        self.segments_changed.emit()
        self.update()

    # -------------------------------------------------------------------------
    # Zoom & Viewport Pan API
    # -------------------------------------------------------------------------

    def visible_duration(self) -> float:
        """Returns the time duration currently visible in the timeline viewport."""
        if self._duration <= 0.0:
            return 1.0
        return max(0.2, self._duration / max(1.0, self._zoom_level))

    def set_zoom(self, zoom: float, center_time: Optional[float] = None) -> None:
        """
        Sets zoom level and maintains relative anchor position in viewport.
        Allows zooming in deeply (down to 0.2s visible).
        """
        if self._duration <= 0:
            self._zoom_level = 1.0
            self._view_start_time = 0.0
            self._sync_scrollbar()
            self._needs_pixmap_rebuild = True
            self.update()
            return

        max_zoom = max(1.0, self._duration / 0.2)
        new_zoom = max(1.0, min(max_zoom, float(zoom)))

        old_vis_dur = self.visible_duration()
        new_vis_dur = max(0.2, self._duration / new_zoom)

        if center_time is None:
            # Prefer centering around playhead if visible, else viewport center
            if self._view_start_time <= self._playhead_time <= self._view_start_time + old_vis_dur:
                center_time = self._playhead_time
            else:
                center_time = self._view_start_time + old_vis_dur * 0.5

        ratio = (center_time - self._view_start_time) / max(0.001, old_vis_dur)
        ratio = max(0.0, min(1.0, ratio))
        self._view_start_time = center_time - ratio * new_vis_dur

        max_start = max(0.0, self._duration - new_vis_dur)
        self._view_start_time = max(0.0, min(max_start, self._view_start_time))
        self._zoom_level = new_zoom

        self._sync_scrollbar()
        self._needs_pixmap_rebuild = True
        self._cuts_version += 1
        self._words_cache_gen += 1
        self.update()

    def zoom_in(self) -> None:
        self.set_zoom(self._zoom_level * 1.45)

    def zoom_out(self) -> None:
        self.set_zoom(self._zoom_level / 1.45)

    def zoom_fit(self) -> None:
        """DaVinci Resolve Shift+Z: toggles between Fit Timeline (1.0x) and previous zoomed view."""
        if self._zoom_level > 1.05:
            self._prev_zoom_state = (self._zoom_level, self._view_start_time)
            self.set_zoom(1.0, center_time=0.0)
        elif self._prev_zoom_state is not None and self._prev_zoom_state[0] > 1.05:
            prev_z, prev_start = self._prev_zoom_state
            self._prev_zoom_state = None
            self.set_zoom(prev_z)
            self.scroll_to_time(prev_start)
        else:
            self.set_zoom(1.0, center_time=0.0)

    def jump_to_start(self, sync_resolve: bool = False) -> None:
        """Jumps playhead cleanly to 0.0s and always repaints immediately (Home key)."""
        if self._duration <= 0:
            return
        self._playhead_time = 0.0
        self.scroll_to_time(0.0)
        self.update()
        self.seek_requested.emit(0.0, bool(sync_resolve))

    def jump_to_end(self, sync_resolve: bool = False) -> None:
        """Jumps playhead cleanly to end of timeline and always repaints immediately (End key)."""
        if self._duration <= 0:
            return
        self._playhead_time = self._duration
        self.scroll_to_time(max(0.0, self._duration - self.visible_duration()))
        self.update()
        self.seek_requested.emit(self._duration, bool(sync_resolve))

    def scroll_to_time(self, t: float) -> None:
        vis_dur = self.visible_duration()
        max_start = max(0.0, self._duration - vis_dur)
        new_start = max(0.0, min(max_start, float(t)))
        if abs(new_start - self._view_start_time) > 1e-6:
            self._view_start_time = new_start
            self._sync_scrollbar()
            self._needs_pixmap_rebuild = True
            self.update()

    def jump_to_adjacent_word(self, direction: int) -> bool:
        """Moves playhead to the previous (-1) or next (+1) visible transcript word start (skips merged (...) sub-parts)."""
        if not self._words_data or self._duration <= 0:
            return False
        _, disp_starts, _ = self._get_indexed_word_handles_cache()
        starts = sorted(set(disp_starts))
        if not starts:
            return False
        cur = self._playhead_time
        target = None
        if direction < 0:
            for s in reversed(starts):
                if s < cur - 0.015:
                    target = s
                    break
            if target is None:
                target = starts[0]
        else:
            for s in starts:
                if s > cur + 0.015:
                    target = s
                    break
            if target is None:
                target = starts[-1]

        target = max(0.0, min(self._duration, target))
        self._playhead_time = target
        vis_dur = self.visible_duration()
        if target < self._view_start_time or target > self._view_start_time + vis_dur:
            self.scroll_to_time(target - vis_dur * 0.35)
        else:
            self.update()
        self.seek_requested.emit(target, False)
        return True

    def _sync_scrollbar(self) -> None:
        if not hasattr(self, 'scrollbar'):
            return
        vis_dur = self.visible_duration()
        max_start = max(0.0, self._duration - vis_dur)
        if max_start <= 0.001 or self._zoom_level <= 1.01:
            self.scrollbar.setEnabled(False)
            self.scrollbar.blockSignals(True)
            self.scrollbar.setRange(0, 0)
            self.scrollbar.setPageStep(self._SCROLL_RES)
            self.scrollbar.setValue(0)
            self.scrollbar.blockSignals(False)
            self.scrollbar.hide()
        else:
            self.scrollbar.setEnabled(True)
            self.scrollbar.show()
            page_ratio = min(1.0, vis_dur / max(0.001, self._duration))
            page_step = max(10, int(round(page_ratio * self._SCROLL_RES)))
            max_scroll = max(1, self._SCROLL_RES - page_step)
            self.scrollbar.blockSignals(True)
            self.scrollbar.setRange(0, max_scroll)
            self.scrollbar.setPageStep(page_step)
            val = int(round((self._view_start_time / max_start) * max_scroll)) if max_start > 0 else 0
            self.scrollbar.setValue(max(0, min(max_scroll, val)))
            self.scrollbar.blockSignals(False)

    def _on_scrollbar_changed(self, value: int) -> None:
        vis_dur = self.visible_duration()
        max_start = max(0.0, self._duration - vis_dur)
        max_scroll = self.scrollbar.maximum()
        if max_start > 0 and max_scroll > 0:
            pct = max(0.0, min(1.0, value / float(max_scroll)))
            self._view_start_time = pct * max_start
            self._on_user_manual_viewport_nav()
            self._needs_pixmap_rebuild = True
            self.update()

    # -------------------------------------------------------------------------
    # Worker callbacks
    # -------------------------------------------------------------------------

    def _on_peaks_ready(self, peaks: WaveformPeaks, audio_path: str) -> None:
        if self._audio_path == audio_path:
            prev_dur = self._duration
            preserve_view = bool(
                (self._zoom_level > 1.01 or self._view_start_time > 0.0)
                and (prev_dur <= 0.0 or abs(peaks.duration - prev_dur) <= 1.5)
            )
            self._peaks = peaks
            self._wf_unit_pixmap = None
            self._wf_unit_key = None
            self._duration = peaks.duration
            self._recalculate_cut_ranges()
            if preserve_view and self._duration > 0:
                vis_dur = self.visible_duration()
                max_start = max(0.0, self._duration - vis_dur)
                self._view_start_time = max(0.0, min(max_start, self._view_start_time))
            else:
                self._zoom_level = 1.0
                self._view_start_time = 0.0
            self._sync_scrollbar()
            self._needs_pixmap_rebuild = True
            self.update()

    def _on_peaks_error(self, err_msg: str) -> None:
        log_info(f"WaveformTimelineWidget: peak extraction notice: {err_msg}")
        self._needs_pixmap_rebuild = True
        self.update()

    # -------------------------------------------------------------------------
    # Pre-rendered Waveform Cache (QPixmap)
    # -------------------------------------------------------------------------

    def _get_ruler_rect(self) -> QRectF:
        """Top Time Ruler + dedicated Padlock Lane sitting cleanly above the waveform workspace."""
        m_x = float(config.S(8))
        ruler_h = float(config.S(36))
        available_w = max(10.0, float(self.width()) - 2.0 * m_x)
        return QRectF(m_x, float(config.S(2)), available_w, ruler_h)

    def _get_work_rect(self) -> QRectF:
        """Full timeline workspace area between the bottom of the time ruler and the horizontal scrollbar."""
        m_x = float(config.S(8))
        h = float(self.height())
        ruler = self._get_ruler_rect()
        work_top = ruler.bottom() + float(config.S(4))
        sb_h = float(config.S(14)) if (hasattr(self, "scrollbar") and self.scrollbar.isVisible()) else float(config.S(6))
        avail_h = max(float(config.S(44)), h - work_top - sb_h)
        available_w = max(10.0, float(self.width()) - 2.0 * m_x)
        return QRectF(m_x, work_top, available_w, avail_h)

    def _get_clip_rect(self) -> QRectF:
        """
        Calculates the vertically centered Fairlight audio clip ribbon inside the workspace.
        Expanded/shrunk symmetrically around the vertical center via Shift+Scroll.
        """
        work_rect = self._get_work_rect()
        desired_h = float(max(config.S(54), getattr(self, "_track_clip_height", config.S(112))))
        clip_h = min(work_rect.height(), desired_h)
        clip_y = work_rect.top() + (work_rect.height() - clip_h) / 2.0
        return QRectF(work_rect.x(), clip_y, work_rect.width(), clip_h)

    def _paint_time_ruler(
        self,
        painter: QPainter,
        ruler_rect: QRectF,
        vis_dur: float,
        t_start: float,
        work_rect: Optional[QRectF] = None,
    ) -> None:
        """Renders crisp NLE time ruler ticks/labels AND subtle vertical background grid lines across the timeline."""
        rx = ruler_rect.x()
        ry = ruler_rect.y()
        rw = ruler_rect.width()
        rh = ruler_rect.height()

        # Neutral dark charcoal ruler strip matching BadWords palette (#151515 / #2a2a2a)
        painter.fillRect(QRectF(0.0, 0.0, float(self.width()), ruler_rect.bottom() + 1.0), QColor("#151515"))
        painter.setPen(QPen(QColor("#2a2a2a"), 1.0))
        painter.drawLine(QPointF(0.0, ruler_rect.bottom() + 1.0), QPointF(float(self.width()), ruler_rect.bottom() + 1.0))

        if self._duration <= 0 or vis_dur <= 0 or rw <= 20:
            return

        # Choose clean NLE major tick interval based on pixels per second
        px_per_sec = rw / vis_dur
        min_major_px = float(config.S(78))
        candidates = (0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0)
        major_step = candidates[-1]
        for cand in candidates:
            if cand * px_per_sec >= min_major_px:
                major_step = cand
                break

        minor_divs = 5 if major_step in (0.5, 1.0, 5.0, 10.0, 30.0, 60.0) else 4
        minor_step = major_step / float(minor_divs)

        ctrl_right_guard = rx + rw - float(config.S(4))

        ruler_font = config.make_font("JetBrains Mono", 7.2)
        if not ruler_font.exactMatch():
            ruler_font = config.make_font("Consolas", 7.2)
        painter.setFont(ruler_font)
        fm = painter.fontMetrics()

        first_minor = math.floor(t_start / minor_step) * minor_step
        t_end = t_start + vis_dur
        n_ticks = int(math.ceil((t_end - first_minor) / minor_step)) + 2
        n_ticks = min(n_ticks, 600)

        minor_pen = QPen(QColor("#2e2e2e"), 1.0)
        major_pen = QPen(QColor("#4e4e4e"), 1.0)
        bg_major_pen = QPen(QColor(255, 255, 255, 14), 1.0)
        grid_top = ruler_rect.bottom() + 2.0
        grid_bot = work_rect.bottom() if work_rect is not None else float(self.height()) - float(config.S(6))
        label_col = QColor("#8e8e8e")
        last_lbl_right = -1e9

        for k in range(n_ticks):
            tick_t = first_minor + k * minor_step
            if tick_t < t_start - 1e-6 or tick_t > t_end + 1e-6:
                continue
            tx = rx + ((tick_t - t_start) / vis_dur) * rw
            if tx < rx or tx > rx + rw:
                continue
            ratio_major = tick_t / major_step
            is_major = abs(ratio_major - round(ratio_major)) < 1e-3

            if is_major:
                # Subtle background grid line spanning the timeline workspace on major ticks only (clean, uncrowded)
                if grid_bot > grid_top:
                    painter.setPen(bg_major_pen)
                    painter.drawLine(QPointF(tx, grid_top), QPointF(tx, grid_bot))
                painter.setPen(major_pen)
                painter.drawLine(QPointF(tx, ry + rh - float(config.S(8))), QPointF(tx, ry + rh))
                if tx + float(config.S(34)) < ctrl_right_guard and tx >= last_lbl_right + float(config.S(6)):
                    t_pos = max(0.0, tick_t)
                    mm = int(t_pos // 60)
                    ss = t_pos - mm * 60.0
                    if major_step < 1.0:
                        lbl = f"{mm:02d}:{ss:04.1f}" if major_step >= 0.1 else f"{mm:02d}:{ss:05.2f}"
                    else:
                        lbl = f"{mm:02d}:{int(round(ss)) % 60:02d}"
                        if int(round(ss)) >= 60:
                            lbl = f"{mm + 1:02d}:00"
                    tw = float(fm.horizontalAdvance(lbl))
                    painter.setPen(label_col)
                    painter.drawText(QPointF(tx + float(config.S(3)), ry + float(config.S(10))), lbl)
                    last_lbl_right = tx + float(config.S(3)) + tw
            else:
                painter.setPen(minor_pen)
                painter.drawLine(QPointF(tx, ry + rh - float(config.S(4))), QPointF(tx, ry + rh))

    def _rebuild_waveform_pixmap(self) -> None:
        """
        Pre-renders the Time Ruler, background grid, Fairlight clip background, vectorized NumPy waveform
        silhouette, cut hatching, and bottom clip badge into a QPixmap.
        Caches horizontal backdrop & unit-height waveform silhouette separately so vertical Shift+Scroll
        executes in <1ms without re-running NumPy reduction or QPolygonF construction.
        """
        w = max(1, self.width())
        h = max(1, self.height())
        dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 1.0

        pixmap = QPixmap(int(w * dpr), int(h * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        ruler_rect = self._get_ruler_rect()
        work_rect = self._get_work_rect()
        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()
        radius = float(config.S(4))

        vis_dur = self.visible_duration()
        t_start = self._view_start_time
        t_end = t_start + vis_dur

        # 1. Neutral dark charcoal timeline track well + Top Time Ruler + Background Grid (cached horizontally)
        bg_key = (
            w,
            h,
            round(float(dpr), 3),
            round(float(self._duration), 6),
            round(float(t_start), 6),
            round(float(vis_dur), 6),
            int(hasattr(self, "scrollbar") and self.scrollbar.isVisible()),
        )
        if self._bg_backdrop_pixmap is None or self._bg_backdrop_key != bg_key:
            bg_pm = QPixmap(int(w * dpr), int(h * dpr))
            bg_pm.setDevicePixelRatio(dpr)
            bg_pm.fill(Qt.transparent)
            bg_p = QPainter(bg_pm)
            bg_p.setRenderHint(QPainter.Antialiasing, True)
            bg_p.setRenderHint(QPainter.TextAntialiasing, True)
            bg_p.fillRect(QRectF(0, 0, w, h), QColor("#181818"))
            self._paint_time_ruler(bg_p, ruler_rect, vis_dur, t_start, work_rect=work_rect)
            bg_p.end()
            self._bg_backdrop_pixmap = bg_pm
            self._bg_backdrop_key = bg_key
        painter.drawPixmap(0, 0, self._bg_backdrop_pixmap)

        # 2. Fairlight Audio Clip Ribbon
        clip_path = QPainterPath()
        clip_path.addRoundedRect(clip_rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        # 3. Draw Solid Timeline Segments (DaVinci Resolve Style Solid Colors, O(log S + vis) with pixel-LOD coalescing)
        segments = self._timeline_segments
        seg_ends = getattr(self, "_seg_ends", None)
        norm_col = RESOLVE_CLIP_COLORS["normal"]
        if not segments:
            painter.fillRect(clip_rect, norm_col)
            vis_start_idx = 0
        else:
            if seg_ends is None or len(seg_ends) != len(segments):
                seg_ends = [float(s["end_s"]) for s in segments]
                self._seg_ends = seg_ends
            vis_start_idx = bisect.bisect_right(seg_ends, t_start)

            cut_base_col = QColor(36, 38, 42)
            cut_bevel_col = QColor(24, 25, 28)
            norm_rgb = norm_col.rgb()
            cut_base_rgb = cut_base_col.rgb()
            scale_x = rw / vis_dur
            n_segs = len(segments)

            # INVARIANT (Point 12B): Paint continuous normal base fill ONCE, then coalesce overlapping
            # / sub-pixel spans by pixel column so zoomed-out 5h timelines emit <= ~width draw calls
            # instead of 17,500+ alternating fillRect/drawLine/setPen calls (448ms -> <20ms).
            painter.fillRect(clip_rect, norm_col)

            # Cache lighter/darker bevel pens per RGB once
            pen_cache = getattr(self, "_seg_bevel_pen_cache", None)
            if pen_cache is None:
                pen_cache = {}
                self._seg_bevel_pen_cache = pen_cache

            # Draw non-normal spans with column-bucketed deduplication when zoomed out
            is_dense = (n_segs - vis_start_idx) > int(rw * 1.5)
            # First quick upper-bound check using bisect on right edge
            if is_dense:
                vis_end_idx = bisect.bisect_right(seg_ends, t_end)
                is_dense = (vis_end_idx - vis_start_idx) > int(rw * 1.5)

            if is_dense:
                # Track drawn spans per (is_cut, rgb): collapse adjacent sub-pixel touches into at most ~rw rects
                col_buckets = {}
                for idx_s in range(vis_start_idx, n_segs):
                    seg = segments[idx_s]
                    seg_s = seg["start_s"]
                    if seg_s >= t_end:
                        break
                    seg_e = seg["end_s"]
                    if seg_e <= t_start:
                        continue
                    is_cut = seg["is_cut"]
                    if is_cut:
                        key_rgb = cut_base_rgb
                        cur_col = cut_base_col
                    else:
                        cur_col = seg["color"]
                        key_rgb = cur_col.rgb()
                        if key_rgb == norm_rgb:
                            continue
                    s0 = t_start if seg_s < t_start else seg_s
                    s1 = t_end if seg_e > t_end else seg_e
                    px0 = int((s0 - t_start) * scale_x)
                    px1 = int((s1 - t_start) * scale_x)
                    if px1 < px0:
                        px1 = px0
                    b_info = col_buckets.get(key_rgb)
                    if b_info is None:
                        col_buckets[key_rgb] = [is_cut, cur_col, [[px0, px1]]]
                    else:
                        spans = b_info[2]
                        last_sp = spans[-1]
                        if px0 <= last_sp[1] + 1:
                            if px1 > last_sp[1]:
                                last_sp[1] = px1
                        else:
                            spans.append([px0, px1])

                # Draw non-cut accent colors first, cut slate base last so cut regions always stay muted
                ordered_keys = sorted(col_buckets.keys(), key=lambda k: 1 if col_buckets[k][0] else 0)
                for key_rgb in ordered_keys:
                    is_cut, cur_col, spans = col_buckets[key_rgb]
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(cur_col)
                    for px0, px1 in spans:
                        painter.drawRect(QRectF(rx + px0, ry, max(1.0, float(px1 - px0 + 1)), rh))
                # Single crisp top/bottom bevel pass across clip_rect for zoomed-out timeline
                norm_pens = pen_cache.get(norm_rgb)
                if norm_pens is None:
                    norm_pens = (QPen(norm_col.lighter(112), 1.0), QPen(norm_col.darker(118), 1.0))
                    pen_cache[norm_rgb] = norm_pens
                painter.setPen(norm_pens[0])
                painter.drawLine(QPointF(rx, ry), QPointF(rx + rw, ry))
                painter.setPen(norm_pens[1])
                painter.drawLine(QPointF(rx, ry + rh), QPointF(rx + rw, ry + rh))
            else:
                run_is_cut = False
                run_rgb = None
                run_x0 = 0.0
                run_x1 = 0.0
                run_col = None

                def _flush_solid_run():
                    if run_rgb is None:
                        return
                    rw_span = max(1.0, run_x1 - run_x0)
                    painter.fillRect(QRectF(run_x0, ry, rw_span, rh), run_col)
                    if run_is_cut:
                        painter.setPen(QPen(cut_bevel_col, 1.0))
                        painter.drawLine(QPointF(run_x0, ry), QPointF(run_x1, ry))
                        painter.drawLine(QPointF(run_x0, ry + rh), QPointF(run_x1, ry + rh))
                    else:
                        pens = pen_cache.get(run_rgb)
                        if pens is None:
                            pens = (QPen(run_col.lighter(112), 1.0), QPen(run_col.darker(118), 1.0))
                            pen_cache[run_rgb] = pens
                        painter.setPen(pens[0])
                        painter.drawLine(QPointF(run_x0, ry), QPointF(run_x1, ry))
                        painter.setPen(pens[1])
                        painter.drawLine(QPointF(run_x0, ry + rh), QPointF(run_x1, ry + rh))

                for idx_s in range(vis_start_idx, n_segs):
                    seg = segments[idx_s]
                    seg_s = seg["start_s"]
                    if seg_s >= t_end:
                        break
                    seg_e = seg["end_s"]
                    if seg_e <= t_start:
                        continue
                    is_cut = seg["is_cut"]
                    if is_cut:
                        cur_rgb = cut_base_rgb
                        cur_col = cut_base_col
                    else:
                        cur_col = seg["color"]
                        cur_rgb = cur_col.rgb()
                        if cur_rgb == norm_rgb:
                            _flush_solid_run()
                            run_rgb = None
                            continue
                    s0 = t_start if seg_s < t_start else seg_s
                    s1 = t_end if seg_e > t_end else seg_e
                    x0 = rx + (s0 - t_start) * scale_x
                    x1 = rx + (s1 - t_start) * scale_x
                    if run_rgb == cur_rgb and run_is_cut == is_cut and x0 <= run_x1 + 0.5:
                        if x1 > run_x1:
                            run_x1 = x1
                    else:
                        _flush_solid_run()
                        run_is_cut = is_cut
                        run_rgb = cur_rgb
                        run_x0 = x0
                        run_x1 = x1
                        run_col = cur_col
                _flush_solid_run()

        # 4. Subtle horizontal audio midline (0dB baseline)
        mid_y = ry + rh / 2.0
        midline_pen = QPen(QColor(22, 54, 38, 140), 1.0, Qt.SolidLine)
        painter.setPen(midline_pen)
        painter.drawLine(QPointF(rx, mid_y), QPointF(rx + rw, mid_y))

        # 5. Cached Vectorized NumPy Waveform Silhouette (rebuilt ONLY on horizontal pan/zoom or width/peaks change)
        if self._peaks is not None and self._peaks.num_points > 0 and self._duration > 0:
            wf_ref_h = max(256, int(work_rect.height()))
            wf_key = (
                id(self._peaks),
                int(self._peaks.num_points),
                int(round(rw)),
                wf_ref_h,
                round(float(dpr), 3),
                round(float(t_start), 6),
                round(float(vis_dur), 6),
            )
            if self._wf_unit_pixmap is None or self._wf_unit_key != wf_key:
                num_cols = max(1, int(rw))
                pts_per_sec = float(self._peaks.points_per_second)
                total_pts = int(self._peaks.num_points)
                peaks_max = np.asarray(self._peaks.peaks_max, dtype=np.float32)
                peaks_min = np.asarray(self._peaks.peaks_min, dtype=np.float32)

                dt_per_pixel = vis_dur / float(num_cols)
                cols = np.arange(num_cols, dtype=np.float64)
                x_vals = cols + 0.5

                if (dt_per_pixel * pts_per_sec) < 1.5:
                    exact_idx = np.clip((t_start + (cols + 0.5) * dt_per_pixel) * pts_per_sec, 0.0, float(total_pts - 1))
                    idx0 = np.floor(exact_idx).astype(np.int64)
                    idx1 = np.minimum(total_pts - 1, idx0 + 1)
                    frac = (exact_idx - idx0).astype(np.float32)
                    v_max = (1.0 - frac) * peaks_max[idx0] + frac * peaks_max[idx1]
                    v_min = (1.0 - frac) * peaks_min[idx0] + frac * peaks_min[idx1]
                else:
                    edges = np.linspace(t_start * pts_per_sec, t_end * pts_per_sec, num_cols + 1)
                    starts = np.clip(np.floor(edges[:-1]).astype(np.int64), 0, total_pts - 1)
                    ends = np.clip(np.ceil(edges[1:]).astype(np.int64), starts + 1, total_pts)
                    if num_cols > 1 and np.all(starts[1:] > starts[:-1]):
                        v_max = np.maximum.reduceat(peaks_max, starts)
                        v_min = np.minimum.reduceat(peaks_min, starts)
                        if ends[-1] < total_pts and ends[-1] > starts[-1]:
                            v_max[-1] = float(np.max(peaks_max[starts[-1]:ends[-1]]))
                            v_min[-1] = float(np.min(peaks_min[starts[-1]:ends[-1]]))
                    else:
                        exact_idx = np.clip((t_start + (cols + 0.5) * dt_per_pixel) * pts_per_sec, 0.0, float(total_pts - 1)).astype(np.int64)
                        v_max = peaks_max[exact_idx]
                        v_min = peaks_min[exact_idx]

                # Purely visual auto-gain for quiet recordings (zero audio modification):
                # Normal/loud recordings (p99 >= 0.35) stay at 1.0x; quiet mics scale up to 16x
                # so speech peaks are clearly readable on the timeline while silence stays flat.
                peaks_id = id(self._peaks)
                if getattr(self, "_wf_visual_gain_peaks_id", None) != peaks_id:
                    amp_all = np.maximum(np.abs(peaks_max), np.abs(peaks_min))
                    p99_amp = float(np.percentile(amp_all, 99.0)) if amp_all.size > 0 else 1.0
                    if 1e-4 < p99_amp < 0.35:
                        self._wf_visual_gain = float(min(16.0, max(1.0, 0.55 / p99_amp)))
                    else:
                        self._wf_visual_gain = 1.0
                    self._wf_visual_gain_peaks_id = peaks_id
                vis_gain = float(getattr(self, "_wf_visual_gain", 1.0))

                if vis_gain > 1.001:
                    v_max_vis = np.clip(v_max * vis_gain, -1.0, 1.0)
                    v_min_vis = np.clip(v_min * vis_gain, -1.0, 1.0)
                    quiet_floor = 0.004
                else:
                    v_max_vis = v_max
                    v_min_vis = v_min
                    quiet_floor = 0.002

                abs_max = np.abs(v_max_vis)
                abs_min = np.abs(v_min_vis)
                quiet = (abs_max < quiet_floor) & (abs_min < quiet_floor)
                s_max = np.where(abs_max < 1e-4, 0.0, np.sign(v_max_vis) * np.power(np.maximum(abs_max, 1e-8), 0.65))
                s_min = np.where(abs_min < 1e-4, 0.0, np.sign(v_min_vis) * np.power(np.maximum(abs_min, 1e-8), 0.65))
                s_max = np.where(quiet, 0.003, s_max)
                s_min = np.where(quiet, -0.003, s_min)

                ref_mid_y = float(wf_ref_h) / 2.0
                ref_half_h = (float(wf_ref_h) / 2.0) * 0.64
                y_top = ref_mid_y - (s_max * ref_half_h)
                y_bot = ref_mid_y - (s_min * ref_half_h)
                thin = (y_bot - y_top) < 1.0
                y_top = np.where(thin, ref_mid_y - 0.5, y_top)
                y_bot = np.where(thin, ref_mid_y + 0.5, y_bot)

                x_list = x_vals.tolist()
                yt_list = y_top.tolist()
                yb_list = y_bot.tolist()

                wf_poly = QPolygonF()
                wf_poly.reserve(num_cols * 2)
                for xv, ytv in zip(x_list, yt_list):
                    wf_poly.append(QPointF(xv, ytv))
                for idx_r in range(num_cols - 1, -1, -1):
                    wf_poly.append(QPointF(x_list[idx_r], yb_list[idx_r]))

                wf_pm = QPixmap(int(max(1.0, rw) * dpr), int(wf_ref_h * dpr))
                wf_pm.setDevicePixelRatio(dpr)
                wf_pm.fill(Qt.transparent)
                wp = QPainter(wf_pm)
                wp.setRenderHint(QPainter.Antialiasing, True)
                wp.setPen(Qt.NoPen)
                wp.setBrush(QBrush(QColor("#f0fcf6")))
                wp.drawPolygon(wf_poly)
                wp.end()

                self._wf_unit_pixmap = wf_pm
                self._wf_unit_key = wf_key

            painter.drawPixmap(
                QRectF(rx, ry, rw, rh),
                self._wf_unit_pixmap,
                QRectF(0.0, 0.0, max(1.0, rw) * dpr, float(wf_ref_h) * dpr),
            )
            painter.setPen(QPen(QColor("#f0fcf6"), 1.0))
            painter.drawLine(QPointF(rx, mid_y), QPointF(rx + rw, mid_y))

            # Clean cut overlay: mute waveform to dark slate and apply zoom-dependent progressive hatching
            # Zoom-based smooth Anti-Moiré Level-Of-Detail:
            # - Fully zoomed out (zoom < 1.8): hatching alpha = 0 (100% invisible, perfectly clean matte grey)
            # - Zoom 1.8 to 5.0: hatching alpha smoothly fades in proportionally
            # - Zoom >= 5.0: hatching reaches steady subtle alpha (150 out of 255)
            zoom = float(getattr(self, "_zoom_level", 1.0))
            fade_factor = max(0.0, min(1.0, (zoom - 1.8) / (5.0 - 1.8)))
            hatch_alpha = int(fade_factor * 150)

            n_segs = len(segments)
            mute_col = QColor(36, 38, 42, 190)
            seam_pen = QPen(QColor(48, 50, 56, 220), 1.0)
            if hatch_alpha <= 5:
                # INVARIANT (Point 12B): Zoomed-out fast path merges adjacent/sub-pixel cut spans
                # and eliminates per-segment save/setClipRect/restore (408ms -> <20ms on 5h recordings).
                merged_x0 = None
                merged_x1 = 0.0
                seam_xs = []
                for idx_s in range(vis_start_idx, n_segs):
                    seg = segments[idx_s]
                    seg_s = seg["start_s"]
                    if seg_s >= t_end:
                        break
                    if not seg["is_cut"]:
                        continue
                    seg_e = seg["end_s"]
                    if seg_e <= t_start:
                        continue
                    s0 = t_start if seg_s < t_start else seg_s
                    s1 = t_end if seg_e > t_end else seg_e
                    x0 = rx + ((s0 - t_start) / vis_dur) * rw
                    x1 = rx + ((s1 - t_start) / vis_dur) * rw
                    if (x1 - x0) >= 2.0:
                        seam_xs.append(x0)
                        seam_xs.append(x1)
                    if merged_x0 is None:
                        merged_x0 = x0
                        merged_x1 = x1
                    elif x0 <= merged_x1 + 0.5:
                        if x1 > merged_x1:
                            merged_x1 = x1
                    else:
                        painter.fillRect(QRectF(merged_x0, ry, max(1.0, merged_x1 - merged_x0), rh), mute_col)
                        merged_x0 = x0
                        merged_x1 = x1
                if merged_x0 is not None:
                    painter.fillRect(QRectF(merged_x0, ry, max(1.0, merged_x1 - merged_x0), rh), mute_col)
                if seam_xs:
                    painter.setPen(seam_pen)
                    for sx in seam_xs:
                        painter.drawLine(QPointF(sx, ry), QPointF(sx, ry + rh))
            else:
                hatch_pen = QPen(QColor(68, 72, 80, hatch_alpha), 1.0, Qt.SolidLine, Qt.FlatCap)
                step = float(config.S(10.0))
                for idx_s in range(vis_start_idx, n_segs):
                    seg = segments[idx_s]
                    seg_s = seg["start_s"]
                    if seg_s >= t_end:
                        break
                    if not seg["is_cut"]:
                        continue
                    seg_e = seg["end_s"]
                    if seg_e <= t_start:
                        continue
                    s0 = t_start if seg_s < t_start else seg_s
                    s1 = t_end if seg_e > t_end else seg_e
                    x0 = rx + ((s0 - t_start) / vis_dur) * rw
                    x1 = rx + ((s1 - t_start) / vis_dur) * rw
                    seg_w = max(1.0, x1 - x0)
                    seg_rect = QRectF(x0, ry, seg_w, rh)

                    painter.save()
                    painter.setClipRect(seg_rect)

                    # 1. Mute the white waveform over the cut segment into dark slate grey (#50545c)
                    painter.fillRect(seg_rect, mute_col)

                    # 2. Progressive Zoom-Based Anti-Moiré Hatching:
                    painter.setPen(hatch_pen)
                    start_diag = x0 - rh
                    end_diag = x1 + rh
                    cur_x = start_diag - (start_diag % step)
                    while cur_x < end_diag:
                        painter.drawLine(QPointF(cur_x, ry + rh), QPointF(cur_x + rh, ry))
                        cur_x += step

                    # 3. Clean divider seams at cut start/end in #36383e
                    painter.setPen(seam_pen)
                    painter.drawLine(QPointF(x0, ry), QPointF(x0, ry + rh))
                    painter.drawLine(QPointF(x1, ry), QPointF(x1, ry + rh))
                    painter.restore()

            painter.restore()
        else:
            # Subtle waiting text
            painter.setPen(QColor("#4e735b"))
            placeholder_font = config.make_font(config.UI_FONT_NAME, 9, italic=True)
            painter.setFont(placeholder_font)
            txt = self.main_window.txt("lbl_timeline_ready", "A1: Ready for timeline audio") if self.main_window and hasattr(self.main_window, "txt") else "A1: Ready for timeline audio"
            painter.drawText(clip_rect, Qt.AlignCenter, txt)
            painter.restore()

        # Ribbon outer border
        border_pen = QPen(QColor("#245437"), 1.0)
        painter.setPen(border_pen)
        painter.drawPath(clip_path)

        # 6. Multi-Clip Boundaries, Gaps, Rounded Corner Fillets, and Clip Labels
        badge_font = config.make_font(config.UI_FONT_NAME, 8)
        painter.setFont(badge_font)

        if self._clips_layout and len(self._clips_layout) > 0:
            corner_r = float(config.S(3.0))
            bg_notch_col = QColor("#141418")

            for i, clip in enumerate(self._clips_layout):
                c_start = float(clip.get("start_s", clip.get("start", 0.0)))
                c_end = float(clip.get("end_s", clip.get("end", self._duration)))
                c_name = clip.get("name", f"Clip {i+1}")
                if c_end <= t_start or c_start >= t_end:
                    continue

                cx0 = rx + ((max(t_start, c_start) - t_start) / vis_dur) * rw
                cx1 = rx + ((min(t_end, c_end) - t_start) / vis_dur) * rw
                cw = max(2.0, cx1 - cx0)

                # Vertical boundary seam line between clips (visible gap / divider)
                seam_pen = QPen(bg_notch_col, float(config.S(1.8)))
                painter.setPen(seam_pen)
                if c_start > max(0.005, t_start) and cx0 < rx + rw:
                    painter.drawLine(QPointF(cx0, ry), QPointF(cx0, ry + rh))
                if c_end < min(self._duration - 0.005, t_end) and cx1 > rx:
                    painter.drawLine(QPointF(cx1, ry), QPointF(cx1, ry + rh))

                # Delicate rounded corners (fillets) at clip intersections (matching DaVinci Resolve)
                if c_start > max(0.005, t_start) and cx0 < rx + rw:
                    # Top-left fillet of this clip
                    p_tl = QPainterPath()
                    p_tl.moveTo(cx0 + corner_r, ry)
                    p_tl.lineTo(cx0, ry)
                    p_tl.lineTo(cx0, ry + corner_r)
                    p_tl.arcTo(QRectF(cx0, ry, 2 * corner_r, 2 * corner_r), 180, -90)
                    painter.fillPath(p_tl, bg_notch_col)

                    # Bottom-left fillet of this clip
                    p_bl = QPainterPath()
                    p_bl.moveTo(cx0 + corner_r, ry + rh)
                    p_bl.lineTo(cx0, ry + rh)
                    p_bl.lineTo(cx0, ry + rh - corner_r)
                    p_bl.arcTo(QRectF(cx0, ry + rh - 2 * corner_r, 2 * corner_r, 2 * corner_r), 180, 90)
                    painter.fillPath(p_bl, bg_notch_col)

                if c_end < min(self._duration - 0.005, t_end) and cx1 > rx:
                    # Top-right fillet of this clip
                    p_tr = QPainterPath()
                    p_tr.moveTo(cx1 - corner_r, ry)
                    p_tr.lineTo(cx1, ry)
                    p_tr.lineTo(cx1, ry + corner_r)
                    p_tr.arcTo(QRectF(cx1 - 2 * corner_r, ry, 2 * corner_r, 2 * corner_r), 0, 90)
                    painter.fillPath(p_tr, bg_notch_col)

                    # Bottom-right fillet of this clip
                    p_br = QPainterPath()
                    p_br.moveTo(cx1 - corner_r, ry + rh)
                    p_br.lineTo(cx1, ry + rh)
                    p_br.lineTo(cx1, ry + rh - corner_r)
                    p_br.arcTo(QRectF(cx1 - 2 * corner_r, ry + rh - 2 * corner_r, 2 * corner_r, 2 * corner_r), 0, -90)
                    painter.fillPath(p_br, bg_notch_col)

                # Check for overlap with next clip (minimum 50ms overlap to ignore float precision jitter)
                if i < len(self._clips_layout) - 1:
                    next_c = self._clips_layout[i + 1]
                    next_start = float(next_c.get("start_s", next_c.get("start", 0.0)))
                    if next_start < (c_end - 0.05):
                        # Overlap crossing!
                        ox0 = rx + ((max(t_start, next_start) - t_start) / vis_dur) * rw
                        ox1 = rx + ((min(t_end, c_end) - t_start) / vis_dur) * rw
                        ow = max(1.0, ox1 - ox0)
                        if ow > 0:
                            o_rect = QRectF(ox0, ry, ow, rh)
                            painter.fillRect(o_rect, QBrush(QColor(255, 255, 255, 30), Qt.CrossPattern))
                            painter.setPen(QPen(QColor(255, 255, 255, 130), 1.0, Qt.DotLine))
                            painter.drawLine(QPointF(ox0, ry), QPointF(ox0, ry + rh))
                            painter.drawLine(QPointF(ox1, ry), QPointF(ox1, ry + rh))

                # Draw clip title badge with text eliding to avoid overflow
                if c_name and cw > config.S(30):
                    fm = painter.fontMetrics()
                    avail_tw = cw - float(config.S(12))
                    if avail_tw > float(config.S(15)):
                        elided_name = fm.elidedText(c_name, Qt.ElideRight, int(avail_tw))
                        painter.setPen(QColor(245, 245, 245, 220))
                        painter.drawText(QPointF(cx0 + float(config.S(6)), ry + rh - float(config.S(6))), elided_name)
        else:
            clip_label = str(self._clip_name) if self._clip_name else ""
            if clip_label:
                painter.setPen(QColor(245, 245, 245, 230))
                painter.drawText(QPointF(rx + float(config.S(8)), ry + rh - float(config.S(6))), clip_label)

        painter.end()

        self._waveform_pixmap = pixmap
        self._needs_pixmap_rebuild = False

    # -------------------------------------------------------------------------
    # Qt Event Handlers
    # -------------------------------------------------------------------------

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        sb_h = config.S(8)
        m_x = config.S(8)
        if hasattr(self, 'scrollbar'):
            self.scrollbar.setGeometry(
                m_x,
                self.height() - sb_h - config.S(2),
                max(10, self.width() - 2 * m_x),
                sb_h,
            )
            self._sync_scrollbar()
        self._needs_pixmap_rebuild = True

    def wheelEvent(self, event) -> None:
        """
        DaVinci Resolve Official Reference Manual Wheel Controls (2A):
        - Alt + Wheel (macOS Option + Wheel): Horizontal Zoom centered on cursor
          (NOTE: Qt6 swaps vertical wheel into angleDelta().x() when Alt is held on Linux/macOS,
          so we ALWAYS read wheel_delta = dy if dy != 0 else dx!)
        - Shift + Wheel: Vertical Track / Clip Height Zoom inside the timeline workspace
        - Ctrl + Wheel / plain Wheel / horizontal trackpad: Horizontal Pan left/right
        """
        dy = event.angleDelta().y()
        dx = event.angleDelta().x()
        wheel_delta = dy if dy != 0 else dx
        if wheel_delta == 0 or self._duration <= 0:
            return

        self._hide_bw_tooltip()
        mods = event.modifiers()

        # 1. Shift + Wheel -> Vertical Audio Track Height Zoom (DaVinci Resolve 1:1)
        if (mods & Qt.ShiftModifier) and not (mods & Qt.ControlModifier):
            steps = wheel_delta / 120.0
            self.adjust_track_height(steps * float(config.S(16)))
            event.accept()
            return

        # 2. Alt + Wheel -> Horizontal Zoom centered at cursor (DaVinci Resolve 1:1; NEVER breaks Keep centered!)
        if mods & Qt.AltModifier:
            clip_rect = self._get_clip_rect()
            pos_x = event.position().x()
            rx = clip_rect.x()
            rw = clip_rect.width()
            vis_dur = self.visible_duration()
            cursor_ratio = max(0.0, min(1.0, (pos_x - rx) / max(1.0, rw)))
            t_cursor = self._view_start_time + cursor_ratio * vis_dur

            steps = wheel_delta / 120.0
            factor = 1.28 ** steps
            self.set_zoom(self._zoom_level * factor, center_time=t_cursor)
            event.accept()
            return

        # 3. Ctrl + Wheel / plain Wheel / horizontal trackpad -> Horizontal Pan (2A)
        pan_delta = dx if (dx != 0 and abs(dx) >= abs(dy)) else dy
        if pan_delta == 0:
            return
        vis_dur = self.visible_duration()
        if self._zoom_level > 1.01:
            steps = pan_delta / 120.0
            pan_s = -(steps * vis_dur * 0.14)
            self.scroll_to_time(self._view_start_time + pan_s)
            self._on_user_manual_viewport_nav()
        event.accept()

    def keyPressEvent(self, event) -> None:
        # Timeline shortcuts are handled solely by configurable Settings QShortcuts
        # in BadWordsGUI so user remappings never collide with hardcoded keys.
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        if self._needs_pixmap_rebuild or self._waveform_pixmap is None:
            self._rebuild_waveform_pixmap()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        # 1. Blit pre-rendered ruler + waveform pixmap (ultra-fast, ~0.05ms)
        if self._waveform_pixmap is not None:
            painter.drawPixmap(0, 0, self._waveform_pixmap)

        ruler_rect = self._get_ruler_rect()
        work_rect = self._get_work_rect()
        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()
        work_bot = work_rect.bottom()

        # 1.5 Live Transcription Greyout Overlay (active ONLY while transcription is in progress)
        is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
        if is_transcribing and self._duration > 0 and self._transcribed_until_s is not None and self._transcribed_until_s < self._duration:
            vis_dur = self.visible_duration()
            t_start = self._view_start_time
            t_end = t_start + vis_dur
            prog_t = self._transcribed_until_s

            if prog_t < t_end:
                prog_x = rx + ((prog_t - t_start) / vis_dur) * rw
                untrans_left = max(rx, prog_x)
                untrans_w = (rx + rw) - untrans_left
                if untrans_w > 0:
                    painter.fillRect(QRectF(untrans_left, ry, untrans_w, rh), QColor(22, 22, 26, 215))

                if rx <= prog_x <= rx + rw:
                    pen_trans = QPen(QColor(65, 65, 75, 230), float(config.S(1.5)), Qt.SolidLine)
                    painter.setPen(pen_trans)
                    painter.drawLine(QPointF(prog_x, ry), QPointF(prog_x, ry + rh))

        # 1.6 Live Interactive Word Boundaries + Hover Span + ABOVE-Waveform SVG Padlocks
        self._paint_word_boundaries(painter, clip_rect, ruler_rect)

        # 1.7 Magnetic Snap Guide Glow during active boundary drag
        if self._active_drag is not None and self._snap_indicator is not None and self._duration > 0:
            snap_t, _snap_kind = self._snap_indicator
            vis_dur = self.visible_duration()
            t_start = self._view_start_time
            if t_start <= snap_t <= t_start + vis_dur:
                sx = rx + ((snap_t - t_start) / vis_dur) * rw
                painter.setPen(QPen(QColor(82, 230, 255, 210), float(config.S(1.4)), Qt.DotLine))
                painter.drawLine(QPointF(sx, ruler_rect.bottom()), QPointF(sx, work_bot))

        # 2. Draw DaVinci Resolve Style Playhead (head anchored cleanly in Top Ruler above clip)
        if self._duration > 0:
            vis_dur = self.visible_duration()
            t_start = self._view_start_time
            t_end = t_start + vis_dur

            if t_start <= self._playhead_time <= t_end:
                pct = (self._playhead_time - t_start) / vis_dur
                playhead_x = rx + (pct * rw)

                hw = float(config.S(6.0))
                stem_h = float(config.S(6.0))
                head_h = float(config.S(12.0))
                head_top = ruler_rect.bottom() - head_h + float(config.S(2.0))

                head_poly = QPolygonF([
                    QPointF(playhead_x - hw, head_top),
                    QPointF(playhead_x + hw, head_top),
                    QPointF(playhead_x + hw, head_top + stem_h),
                    QPointF(playhead_x, head_top + head_h),
                    QPointF(playhead_x - hw, head_top + stem_h),
                ])

                # Vertical hairline extending from ruler chevron down across workspace & centered clip
                line_pen = QPen(QColor("#ff3824"), config.S(1.5))
                painter.setPen(line_pen)
                painter.drawLine(QPointF(playhead_x, head_top + head_h), QPointF(playhead_x, work_bot))

                painter.setPen(QPen(QColor("#a82315"), config.S(0.8)))
                painter.setBrush(QBrush(QColor("#ff3824")))
                painter.drawPolygon(head_poly)

            # Live scrubbing / boundary drag / hover timecode readout pill
            if self._active_drag is not None or self._is_scrubbing or self._hover_x is not None:
                if self._active_drag is not None:
                    hover_t = float(self._active_drag["handle"].get("time", self._playhead_time))
                    hm, hs = divmod(int(hover_t), 60)
                    hms3 = int(round((hover_t - int(hover_t)) * 1000.0)) % 1000
                    snap_suffix = ""
                    if self._snap_indicator is not None:
                        snap_map = {
                            "playhead": "SNAP",
                            "orig": "ORIG",
                            "cut": "SNAP",
                            "valley": "SNAP",
                        }
                        snap_suffix = f"  [{snap_map.get(self._snap_indicator[1], 'SNAP')}]"
                    tc_str = f"{hm:02d}:{hs:02d}.{hms3:03d}{snap_suffix}"
                    tip_border = QColor("#52c8ff") if self._snap_indicator else QColor("#23a559")
                    tip_bg = QColor(20, 20, 20, 238)
                    tip_fg = QColor("#f0f0f0")
                else:
                    hover_t = self._playhead_time if self._is_scrubbing else (
                        max(0.0, min(self._duration, t_start + ((self._hover_x - rx) / rw) * vis_dur))
                        if self._hover_x is not None else self._playhead_time
                    )
                    hm, hs = divmod(int(hover_t), 60)
                    hms = int((hover_t - int(hover_t)) * 100)
                    tc_str = f"{hm:02d}:{hs:02d}.{hms:02d}"
                    tip_border = QColor(255, 255, 255, 52) if self._is_scrubbing else QColor(255, 255, 255, 36)
                    tip_bg = QColor(22, 22, 22, 234)
                    tip_fg = QColor("#e6e6e6")

                tc_font = config.make_font("JetBrains Mono", 7.6)
                if not tc_font.exactMatch():
                    tc_font = config.make_font("Consolas", 7.6)
                painter.setFont(tc_font)
                fm = painter.fontMetrics()
                box_w = fm.horizontalAdvance(tc_str) + config.S(12)
                box_h = fm.height() + config.S(4)

                tip_pct = (hover_t - t_start) / vis_dur
                tip_center_x = rx + (tip_pct * rw)
                tip_x = max(rx + 2, min(rx + rw - box_w - 2, tip_center_x - box_w / 2.0))
                tip_y = max(ry + 2, ry + rh - box_h - float(config.S(5)))
                tip_rect = QRectF(tip_x, tip_y, box_w, box_h)

                tip_path = QPainterPath()
                tip_path.addRoundedRect(tip_rect, config.S(4), config.S(4))
                painter.fillPath(tip_path, tip_bg)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(tip_border, 1.0))
                painter.drawPath(tip_path)

                painter.setPen(tip_fg)
                painter.drawText(tip_rect, Qt.AlignCenter, tc_str)

    # -------------------------------------------------------------------------
    # Interactive Word Boundaries, Magnetic Snapping, Reset & Padlocks
    # -------------------------------------------------------------------------

    _TIMING_UNDO_KEYS = (
        "start", "end", "anchor_start", "seg_start", "seg_end",
        "orig_start", "orig_end", "orig_anchor_start",
        "manual_locked_start", "manual_locked_end",
        "manual_edited_start", "manual_edited_end",
        "manual_time_edited",
    )

    @staticmethod
    def _is_word_edge_edited(w: Dict[str, Any], edge: str) -> bool:
        """Checks whether a specific boundary edge ('start' or 'end') was manually moved or locked."""
        if edge == "start":
            if w.get("manual_locked_start"):
                return True
            if "manual_edited_start" in w:
                return bool(w.get("manual_edited_start"))
            if "orig_start" in w:
                return abs(float(w.get("start", 0.0)) - float(w["orig_start"])) > 1e-4
            return bool(w.get("manual_time_edited")) and ("orig_end" not in w)
        if w.get("manual_locked_end"):
            return True
        if "manual_edited_end" in w:
            return bool(w.get("manual_edited_end"))
        if "orig_end" in w:
            return abs(float(w.get("end", 0.0)) - float(w["orig_end"])) > 1e-4
        return bool(w.get("manual_time_edited")) and ("orig_start" not in w)

    def clear_pending_locks(self) -> None:
        """Cancels any pending 3.0s auto-lock grace entries without locking them."""
        self._auto_lock_timer.stop()
        self._pending_lock_edges.clear()
        self.update()

    def commit_pending_locks(self) -> None:
        """Immediately commits all pending grace-period boundaries to locked state."""
        self._commit_pending_locks()

    def _schedule_autosave(self) -> None:
        mw = self.main_window
        if mw and getattr(mw, "autosave_manager", None) and hasattr(mw, "_build_autosave_payload"):
            mw.autosave_manager.schedule(mw._build_autosave_payload)

    def _commit_pending_locks(self) -> None:
        """Auto-lock callback triggered 3.0s after boundary adjustment or by clicking open padlock."""
        self._auto_lock_timer.stop()
        if not self._pending_lock_edges:
            return
        pending_items = list(self._pending_lock_edges.values())
        self._pending_lock_edges.clear()
        for target_w, edge in pending_items:
            if edge == "start":
                target_w["manual_locked_start"] = True
            else:
                target_w["manual_locked_end"] = True
            target_w["manual_time_edited"] = True
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        self._schedule_autosave()
        self.update()

    def _capture_timing_undo(
        self,
        targets: List[Tuple[Dict[str, Any], str]],
        extra_words: Optional[List[Optional[Dict[str, Any]]]] = None,
    ) -> Dict[Any, Dict[str, Any]]:
        snap: Dict[Any, Dict[str, Any]] = {}
        for tw, _ in targets:
            wid = tw.get("id")
            if wid is None or wid in snap:
                continue
            snap[wid] = {k: tw.get(k) for k in self._TIMING_UNDO_KEYS if k in tw}
        for ew in (extra_words or ()):
            if not isinstance(ew, dict):
                continue
            wid = ew.get("id")
            if wid is None or wid in snap:
                continue
            snap[wid] = {k: ew.get(k) for k in self._TIMING_UNDO_KEYS if k in ew}
        return snap

    def _push_timing_undo(self, pre_snap: Dict[Any, Dict[str, Any]]) -> None:
        if not pre_snap:
            return
        if self.main_window and hasattr(self.main_window, "undo_manager") and self.main_window.undo_manager:
            self.main_window.undo_manager.push({
                "type": "timing",
                "changes": pre_snap,
            })

    def _ensure_original_timestamps(self, target_w: Dict[str, Any], edge: str) -> None:
        """Records the original BadWords ASR timestamp once before the first manual move."""
        if edge == "start":
            if "orig_start" not in target_w:
                target_w["orig_start"] = round(float(target_w.get("start", 0.0)), 4)
            if "orig_anchor_start" not in target_w:
                default_off = self._cached_default_offset
                target_w["orig_anchor_start"] = round(
                    float(target_w.get("anchor_start", float(target_w.get("start", 0.0)) + default_off)),
                    4,
                )
        else:
            if "orig_end" not in target_w:
                target_w["orig_end"] = round(float(target_w.get("end", float(target_w.get("start", 0.0)) + 0.05)), 4)

    @staticmethod
    def _is_inaudible_word(w: Any) -> bool:
        return isinstance(w, dict) and bool(w.get("is_inaudible") or w.get("type") == "inaudible")

    @staticmethod
    def _handle_extra_undo_words(handle: Dict[str, Any]) -> List[Dict[str, Any]]:
        extra: List[Dict[str, Any]] = []
        if isinstance(handle.get("prev_word"), dict):
            extra.append(handle["prev_word"])
        for key in ("inaudible_group", "prev_inaudible_group"):
            grp = handle.get(key)
            if isinstance(grp, list):
                extra.extend(w for w in grp if isinstance(w, dict))
        return extra

    def _handle_can_reset(self, handle: Dict[str, Any]) -> bool:
        """Returns True if any target edge (or merged (...) sub-part) has a recorded original timestamp or lock."""
        for tw, edge in handle.get("targets", []):
            if edge == "start":
                if "orig_start" in tw and abs(float(tw.get("start", 0.0)) - float(tw["orig_start"])) > 1e-4:
                    return True
                if tw.get("manual_locked_start"):
                    return True
            else:
                if "orig_end" in tw and abs(float(tw.get("end", 0.0)) - float(tw["orig_end"])) > 1e-4:
                    return True
                if tw.get("manual_locked_end"):
                    return True

        is_end_h = (handle.get("kind") == "end")
        grp = handle.get("inaudible_group")
        if isinstance(grp, list) and len(grp) > 1:
            for j, gw in enumerate(grp):
                if j > 0:
                    if "orig_start" in gw and abs(float(gw.get("start", 0.0)) - float(gw["orig_start"])) > 1e-4:
                        return True
                    if gw.get("manual_locked_start"):
                        return True
                if is_end_h or j < len(grp) - 1:
                    if "orig_end" in gw and abs(float(gw.get("end", 0.0)) - float(gw["orig_end"])) > 1e-4:
                        return True
                    if gw.get("manual_locked_end"):
                        return True

        pgrp = handle.get("prev_inaudible_group")
        if isinstance(pgrp, list) and len(pgrp) > 1:
            for j, gw in enumerate(pgrp):
                if j > 0:
                    if "orig_start" in gw and abs(float(gw.get("start", 0.0)) - float(gw["orig_start"])) > 1e-4:
                        return True
                if "orig_end" in gw and abs(float(gw.get("end", 0.0)) - float(gw["orig_end"])) > 1e-4:
                    return True
        return bool(handle.get("is_locked") or handle.get("is_edited"))

    def _snap_boundary_time(
        self,
        handle: Dict[str, Any],
        raw_t: float,
        vis_dur: float,
        rw: float,
        bypass_snap: bool = False,
    ) -> Tuple[float, Optional[Tuple[float, str]]]:
        """Applies subtle magnetic snapping (playhead, original timestamp, cut edges, quiet RMS valleys)."""
        min_t = float(handle["min_t"])
        max_t = float(handle["max_t"])
        clamped_raw = max(min_t, min(max_t, float(raw_t)))
        if bypass_snap or not self._snap_enabled or rw <= 10 or vis_dur <= 0:
            return clamped_raw, None

        snap_tol_s = (float(config.S(7.5)) / max(1.0, rw)) * vis_dur
        candidates: List[Tuple[float, float, str]] = []  # (dist, time_s, kind)

        # 1. Playhead snap
        if min_t <= self._playhead_time <= max_t:
            d = abs(clamped_raw - self._playhead_time)
            if d <= snap_tol_s:
                candidates.append((d * 0.85, self._playhead_time, "playhead"))

        # 2. Original BadWords ASR timestamp snap
        for tw, edge in handle.get("targets", []):
            orig_k = "orig_anchor_start" if (edge == "start" and "orig_anchor_start" in tw) else ("orig_start" if edge == "start" else "orig_end")
            if orig_k in tw:
                ot = float(tw[orig_k])
                if min_t <= ot <= max_t:
                    d = abs(clamped_raw - ot)
                    if d <= snap_tol_s:
                        candidates.append((d * 0.80, ot, "orig"))

        # 3. Cut segment edges (skip self when dragging a silence edge)
        self_sil = handle.get("silence_seg")
        for seg in self._timeline_segments:
            if seg is self_sil or not seg.get("is_cut"):
                continue
            for edge_t in (float(seg.get("start_s", -1.0)), float(seg.get("end_s", -1.0))):
                if min_t <= edge_t <= max_t:
                    d = abs(clamped_raw - edge_t)
                    if d <= snap_tol_s:
                        candidates.append((d, edge_t, "cut"))

        # 4. Quiet RMS valley snap (snaps cleanly to silent pause dips near cursor)
        peaks = self._peaks
        if peaks is not None and getattr(peaks, "peaks_rms", None) is not None:
            rms = peaks.peaks_rms
            pps = float(getattr(peaks, "points_per_second", 0) or 0)
            if pps > 0 and len(rms) > 4:
                win_s = min(0.055, snap_tol_s * 1.15)
                lo_t = max(min_t, clamped_raw - win_s)
                hi_t = min(max_t, clamped_raw + win_s)
                i0 = max(0, int(lo_t * pps))
                i1 = min(len(rms) - 1, int(hi_t * pps))
                if i1 > i0 + 1:
                    seg_rms = rms[i0 : i1 + 1]
                    min_rel = int(np.argmin(seg_rms))
                    min_val = float(seg_rms[min_rel])
                    med_val = float(np.median(seg_rms))
                    if med_val > 0.015 and min_val < med_val * 0.45:
                        vt = (i0 + min_rel) / pps
                        if min_t <= vt <= max_t:
                            d = abs(clamped_raw - vt)
                            if d <= snap_tol_s:
                                candidates.append((d * 1.15, vt, "valley"))

        if not candidates:
            return clamped_raw, None
        candidates.sort(key=lambda item: item[0])
        _, best_t, best_kind = candidates[0]
        return best_t, (best_t, best_kind)

    # -------------------------------------------------------------------------
    # Interactive Silence Overrides (2A: Auto-protected from sliders + Optional Lock)
    # -------------------------------------------------------------------------

    _MIN_SILENCE_DUR_S = 0.03

    def _get_silence_overrides(self) -> List[Dict[str, Any]]:
        if not self._words_data or not isinstance(self._words_data[0], dict):
            return []
        ov = self._words_data[0].get("meta_silence_overrides")
        return ov if isinstance(ov, list) else []

    def _set_silence_overrides(self, new_list: List[Dict[str, Any]]) -> None:
        if not self._words_data or not isinstance(self._words_data[0], dict):
            return
        if new_list:
            self._words_data[0]["meta_silence_overrides"] = new_list
        else:
            self._words_data[0].pop("meta_silence_overrides", None)

    def _push_silence_undo(self, pre_overrides: List[Dict[str, Any]]) -> None:
        if self.main_window and hasattr(self.main_window, "undo_manager") and self.main_window.undo_manager:
            self.main_window.undo_manager.push({
                "type": "silence_overrides",
                "overrides": copy.deepcopy(pre_overrides),
                "changes": True,
            })

    def _commit_silence_override_change(self, pre_overrides: List[Dict[str, Any]]) -> None:
        self._push_silence_undo(pre_overrides)
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self._schedule_autosave()
        self.update()

    def _ensure_silence_override_for_segment(self, seg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not self._words_data or not isinstance(self._words_data[0], dict):
            return None
        overrides = list(self._get_silence_overrides())
        ov_id = seg.get("silence_override_id")
        if ov_id:
            for item in overrides:
                if isinstance(item, dict) and item.get("id") == ov_id:
                    return item
        s_val = round(max(0.0, float(seg.get("start_s", 0.0))), 4)
        e_val = round(max(s_val + self._MIN_SILENCE_DUR_S, float(seg.get("end_s", s_val + 0.1))), 4)
        new_ov = {
            "id": f"sil_{int(time.time() * 1000)}_{len(overrides)}",
            "mode": "edited",
            "s": s_val,
            "e": e_val,
            "orig_s": s_val,
            "orig_e": e_val,
            "locked": False,
        }
        overrides.append(new_ov)
        self._set_silence_overrides(overrides)
        seg["silence_override_id"] = new_ov["id"]
        seg["silence_override_mode"] = new_ov["mode"]
        return new_ov

    def suppress_silence_segment(self, seg: Dict[str, Any]) -> bool:
        """Disables a single auto/edited silence block (turning it back into kept audio), or removes a manual block."""
        if not seg or not self._words_data:
            return False
        pre = copy.deepcopy(self._get_silence_overrides())
        ov_id = seg.get("silence_override_id")
        overrides = list(self._get_silence_overrides())
        if ov_id:
            for i, item in enumerate(overrides):
                if isinstance(item, dict) and item.get("id") == ov_id:
                    if item.get("mode") == "manual":
                        overrides.pop(i)
                    else:
                        item["mode"] = "suppressed"
                        item["locked"] = False
                    self._set_silence_overrides(overrides)
                    self._commit_silence_override_change(pre)
                    return True
        s_val = round(max(0.0, float(seg.get("start_s", 0.0))), 4)
        e_val = round(max(s_val + 0.02, float(seg.get("end_s", s_val + 0.1))), 4)
        overrides.append({
            "id": f"sil_{int(time.time() * 1000)}_{len(overrides)}",
            "mode": "suppressed",
            "s": s_val,
            "e": e_val,
            "orig_s": s_val,
            "orig_e": e_val,
            "locked": False,
        })
        self._set_silence_overrides(overrides)
        self._commit_silence_override_change(pre)
        return True

    def restore_suppressed_silence(self, override_id: str) -> bool:
        """Restores a previously suppressed auto silence block so global silence sliders apply to it again."""
        if not override_id or not self._words_data:
            return False
        pre = copy.deepcopy(self._get_silence_overrides())
        overrides = [ov for ov in self._get_silence_overrides() if not (isinstance(ov, dict) and ov.get("id") == override_id)]
        if len(overrides) == len(pre):
            return False
        self._set_silence_overrides(overrides)
        self._commit_silence_override_change(pre)
        return True

    def reset_silence_override(self, override_id: str) -> bool:
        """Resets an edited silence block back to automatic detection, or deletes a hand-added manual silence block."""
        return self.restore_suppressed_silence(override_id)

    def toggle_lock_silence_segment(self, seg: Dict[str, Any]) -> bool:
        """Explicitly locks or unlocks a silence block against accidental mouse drags (2A optional padlock)."""
        if not seg or not self._words_data:
            return False
        pre = copy.deepcopy(self._get_silence_overrides())
        ov = self._ensure_silence_override_for_segment(seg)
        if ov is None:
            return False
        ov["locked"] = not bool(ov.get("locked", False))
        self._commit_silence_override_change(pre)
        return True

    def add_manual_silence_at(self, center_t: float, default_dur: float = 0.30) -> Optional[Dict[str, Any]]:
        """Adds a new manually resizable silence block centered around center_t (clamped against adjacent silence blocks)."""
        if not self._words_data or not isinstance(self._words_data[0], dict) or self._duration <= 0:
            return None
        center_t = max(0.0, min(float(self._duration), float(center_t)))

        # Find nearest existing active silence bounds so we never overlap another silence block
        left_limit = 0.0
        right_limit = float(self._duration)
        for seg in self._timeline_segments:
            if seg.get("type") not in ("silence_cut", "silence_mark"):
                continue
            ss, se = float(seg["start_s"]), float(seg["end_s"])
            if ss <= center_t <= se:
                return None  # Already inside a silence block
            if se <= center_t:
                left_limit = max(left_limit, se + 0.02)
            elif ss >= center_t:
                right_limit = min(right_limit, ss - 0.02)

        avail = right_limit - left_limit
        if avail < 0.06:
            return None

        half = min(float(default_dur) * 0.5, avail * 0.45)
        s_val = max(left_limit, center_t - half)
        e_val = min(right_limit, s_val + 2.0 * half)
        if e_val - s_val < 0.05:
            s_val = max(left_limit, right_limit - min(float(default_dur), avail))
            e_val = right_limit

        pre = copy.deepcopy(self._get_silence_overrides())
        overrides = list(self._get_silence_overrides())
        new_ov = {
            "id": f"sil_man_{int(time.time() * 1000)}_{len(overrides)}",
            "mode": "manual",
            "s": round(s_val, 4),
            "e": round(e_val, 4),
            "orig_s": round(s_val, 4),
            "orig_e": round(e_val, 4),
            "locked": False,
        }
        overrides.append(new_ov)
        self._set_silence_overrides(overrides)
        self._commit_silence_override_change(pre)
        return new_ov

    def _collect_silence_handles(self, vis_dur: float, t_start: float, t_end: float, rx: float, rw: float) -> List[Dict[str, Any]]:
        """
        1A/2A Interactive Silence Cut & Mark Edges:
        Always active (even when Word cuts is OFF) so the user can trim any silence block's
        left or right edge directly on the waveform in both Cut and Mark modes.
        """
        if not self._words_data or self._duration <= 0 or vis_dur > 120.0:
            return []

        sil_segs = [
            seg for seg in self._timeline_segments
            if seg.get("type") in ("silence_cut", "silence_mark")
            and float(seg.get("end_s", 0.0)) > float(seg.get("start_s", 0.0))
        ]
        if not sil_segs:
            return []

        handles: List[Dict[str, Any]] = []
        n_sil = len(sil_segs)
        for idx, seg in enumerate(sil_segs):
            ss = float(seg["start_s"])
            se = float(seg["end_s"])
            if se < t_start - vis_dur * 0.1 or ss > t_end + vis_dur * 0.1:
                continue

            x_s = rx + ((ss - t_start) / vis_dur) * rw
            x_e = rx + ((se - t_start) / vis_dur) * rw
            ov_id = seg.get("silence_override_id")
            ov_mode = seg.get("silence_override_mode")
            is_locked = bool(seg.get("silence_locked", False))
            is_edited = bool(ov_mode in ("edited", "manual"))
            if (x_e - x_s) < float(config.S(4)) and not is_edited and not is_locked:
                continue

            prev_end = float(sil_segs[idx - 1]["end_s"]) + 0.02 if idx > 0 else 0.0
            next_start = float(sil_segs[idx + 1]["start_s"]) - 0.02 if idx + 1 < n_sil else float(self._duration)
            prev_end = max(0.0, min(prev_end, ss))
            next_start = min(float(self._duration), max(next_start, se))

            key_id = str(ov_id or f"auto_{idx}_{round(ss, 3)}")
            handles.append({
                "id": f"sil:{key_id}:start",
                "idx": -1000 - idx,
                "kind": "silence_start",
                "is_silence": True,
                "time": ss,
                "other_time": se,
                "x": x_s,
                "seg_x0": x_s,
                "seg_x1": x_e,
                "min_t": prev_end,
                "max_t": max(prev_end, se - self._MIN_SILENCE_DUR_S),
                "targets": [],
                "silence_seg": seg,
                "override_id": ov_id,
                "override_mode": ov_mode,
                "is_locked": is_locked,
                "is_edited": is_edited,
                "is_grace": False,
                "label": "",
            })
            handles.append({
                "id": f"sil:{key_id}:end",
                "idx": -1000 - idx,
                "kind": "silence_end",
                "is_silence": True,
                "time": se,
                "other_time": ss,
                "x": x_e,
                "seg_x0": x_s,
                "seg_x1": x_e,
                "min_t": min(next_start, ss + self._MIN_SILENCE_DUR_S),
                "max_t": next_start,
                "targets": [],
                "silence_seg": seg,
                "override_id": ov_id,
                "override_mode": ov_mode,
                "is_locked": is_locked,
                "is_edited": is_edited,
                "is_grace": False,
                "label": "",
            })

        return handles

    def get_silence_boundary_handles(self) -> List[Dict[str, Any]]:
        """Returns active interactive silence boundary handles for the visible timeline viewport."""
        clip_rect = self._get_clip_rect()
        rw = max(1.0, clip_rect.width())
        vis_dur = self.visible_duration()
        t_start = self._view_start_time
        t_end = t_start + vis_dur
        return self._collect_silence_handles(vis_dur, t_start, t_end, clip_rect.x(), rw)

    def _get_indexed_word_handles_cache(self) -> Tuple[List[Dict[str, Any]], List[float], float]:
        """Returns cached (view_words, sorted_disp_starts, default_off), merging consecutive (...) in view layer only."""
        words = self._words_data or []
        if (
            self._cached_words_ref is words
            and self._cached_words_len == len(words)
            and self._cached_words_gen == self._words_cache_gen
        ):
            return self._cached_real_words, self._cached_word_starts, self._cached_default_off

        raw_real = [
            w for w in words
            if isinstance(w, dict)
            and w.get("type") != "silence"
            and (str(w.get("text", "")).strip() or float(w.get("end", 0.0)) > float(w.get("start", 0.0)))
        ]
        if not raw_real:
            self._cached_words_ref = words
            self._cached_words_len = len(words)
            self._cached_words_gen = self._words_cache_gen
            self._cached_real_words = []
            self._cached_word_groups = []
            self._cached_word_starts = []
            self._cached_default_off = 0.0
            return [], [], 0.0

        # HF-11: Collapse consecutive is_inaudible entries exclusively in the view layer (never mutate words_data!)
        groups: List[List[Dict[str, Any]]] = []
        for w in raw_real:
            if self._is_inaudible_word(w) and groups and self._is_inaudible_word(groups[-1][0]):
                groups[-1].append(w)
            else:
                groups.append([w])
        real_words = [g[0] for g in groups]

        head_asr_ver = words[0].get("meta_asr_version") if (words and isinstance(words[0], dict)) else None
        has_v2 = bool(
            head_asr_ver == 2
            or (head_asr_ver is None and raw_real[0].get("meta_asr_version") == 2)
        )
        default_off = 0.0 if has_v2 else self._cached_default_offset
        disp_starts: List[float] = []
        for w in real_words:
            raw_s = float(w.get("start", 0.0))
            start_edited = self._is_word_edge_edited(w, "start")
            disp_s = raw_s if start_edited else float(w.get("anchor_start", raw_s + default_off))
            disp_starts.append(disp_s)

        self._cached_words_ref = words
        self._cached_words_len = len(words)
        self._cached_words_gen = self._words_cache_gen
        self._cached_real_words = real_words
        self._cached_word_groups = groups
        self._cached_word_starts = disp_starts
        self._cached_default_off = default_off
        return real_words, disp_starts, default_off

    def _collect_word_handles(self, vis_dur: float, t_start: float, t_end: float, rx: float, rw: float) -> List[Dict[str, Any]]:
        """
        1A WYSIWYG Cut & Word Boundaries:
        - Uses binary search on cached word timestamps to inspect ONLY words overlapping [t_start, t_end].
        - Merges consecutive is_inaudible entries into a single (...) view block without mutating words_data.
        - When Word cuts is ON (vis_dur <= 28s): shows visible word start boundaries + word pills.
        - When Word cuts is OFF (vis_dur <= 120s): exposes ONLY outer color-cut transition
          edges within the visible window so real cut boundaries are always trimmable at 60-144 FPS.
        """
        cut_edges_only = not self._show_word_bounds
        if not self._words_data or self._duration <= 0:
            return []
        if cut_edges_only and vis_dur > 120.0:
            return []
        if not cut_edges_only and vis_dur > 28.0:
            return []

        real_words, disp_starts, default_off = self._get_indexed_word_handles_cache()
        groups = getattr(self, "_cached_word_groups", None)
        if not groups or len(groups) != len(real_words):
            groups = [[w] for w in real_words]
        n_words = len(real_words)
        if n_words == 0:
            return []

        active_drag_id = self._active_drag["handle"]["id"] if self._active_drag else None
        active_drag_idx = self._active_drag["handle"].get("idx") if self._active_drag else None

        # When Word cuts is OFF, collect ONLY cut edges overlapping the visible window [t_start, t_end]
        visible_word_cut_edges: List[float] = []
        if cut_edges_only:
            seg_lo = t_start - 0.5
            seg_hi = t_end + 0.5
            for seg in self._timeline_segments:
                ss = float(seg.get("start_s", -1.0))
                se = float(seg.get("end_s", -1.0))
                if ss > seg_hi:
                    break
                if se < seg_lo:
                    continue
                st = str(seg.get("type") or "normal").lower()
                if st in ("normal", "silence_cut", "silence_mark"):
                    continue
                visible_word_cut_edges.append(ss)
                visible_word_cut_edges.append(se)
            if not visible_word_cut_edges and not active_drag_id:
                return []
            visible_word_cut_edges.sort()

        # Binary search visible word range [lo, hi) with a small buffer for spanning words
        lo = max(0, bisect.bisect_left(disp_starts, t_start - 0.5) - 1)
        hi = min(n_words, bisect.bisect_right(disp_starts, t_end + 0.5) + 1)

        candidate_indices = list(range(lo, hi))
        if (
            active_drag_idx is not None
            and isinstance(active_drag_idx, int)
            and 0 <= active_drag_idx < n_words
            and not (lo <= active_drag_idx < hi)
        ):
            candidate_indices.append(active_drag_idx)

        handles: List[Dict[str, Any]] = []
        win_pad = 0.05

        for idx in candidate_indices:
            group = groups[idx]
            w = group[0]
            last_in_group = group[-1]
            prev_group = groups[idx - 1] if idx > 0 else None
            prev_w = prev_group[-1] if prev_group else None
            next_group = groups[idx + 1] if idx + 1 < n_words else None
            next_w = next_group[0] if next_group else None

            raw_s = float(w.get("start", 0.0))
            raw_e = float(last_in_group.get("end", raw_s + 0.05))
            start_edited = self._is_word_edge_edited(w, "start")
            disp_s = raw_s if start_edited else float(w.get("anchor_start", raw_s + default_off))

            if next_w is not None:
                nxt_exact = self._is_word_edge_edited(next_w, "start")
                next_start_s = float(next_w.get("start", raw_e)) if nxt_exact else float(
                    next_w.get("anchor_start", float(next_w.get("start", raw_e)) + default_off)
                )
            else:
                next_start_s = self._duration if self._duration > 0 else max(raw_e, disp_s + 0.1)

            handle_id = f"{idx}:start"
            end_handle_id = f"{idx}:end"
            if max(disp_s, next_start_s) < t_start - win_pad or disp_s > t_end + win_pad:
                if active_drag_id not in (handle_id, end_handle_id):
                    continue

            if cut_edges_only:
                is_cut_edge = (active_drag_id == handle_id)
                if not is_cut_edge and visible_word_cut_edges:
                    pos = bisect.bisect_left(visible_word_cut_edges, disp_s)
                    if (pos < len(visible_word_cut_edges) and abs(visible_word_cut_edges[pos] - disp_s) <= 0.025) or (
                        pos > 0 and abs(visible_word_cut_edges[pos - 1] - disp_s) <= 0.025
                    ):
                        is_cut_edge = True
                if not is_cut_edge:
                    continue
            else:
                w_status = str(w.get("status") or "normal").lower()
                prev_status = str(prev_w.get("status") or "normal").lower() if prev_w is not None else "normal"
                is_cut_edge = bool(prev_w is not None and w_status != prev_status)

            if prev_group is not None:
                prev_first = prev_group[0]
                prev_exact = self._is_word_edge_edited(prev_first, "start")
                prev_start_s = float(prev_first.get("start", 0.0)) if prev_exact else float(
                    prev_first.get("anchor_start", float(prev_first.get("start", 0.0)) + default_off)
                )
                k_prev = len(prev_group)
                if k_prev == 1:
                    min_t = prev_start_s + self._MIN_WORD_DUR_S
                else:
                    span_prev = max(0.0, disp_s - prev_start_s)
                    part_floor_prev = (
                        self._MIN_WORD_DUR_S
                        if (span_prev >= k_prev * self._MIN_WORD_DUR_S + 0.005)
                        else max(0.002, span_prev / (k_prev + 1.0))
                    )
                    min_t = prev_start_s + k_prev * part_floor_prev
                    for pw in prev_group:
                        if pw.get("manual_locked_end"):
                            min_t = max(min_t, float(pw.get("end", min_t)))
                        if pw is not prev_first and pw.get("manual_locked_start"):
                            min_t = max(min_t, float(pw.get("start", min_t)) + part_floor_prev)
            else:
                min_t = 0.0

            k_cur = len(group)
            if k_cur == 1:
                max_t = next_start_s - self._MIN_WORD_DUR_S
            else:
                span_cur = max(0.0, next_start_s - min_t)
                part_floor_cur = (
                    self._MIN_WORD_DUR_S
                    if (span_cur >= k_cur * self._MIN_WORD_DUR_S + 0.005)
                    else max(0.002, span_cur / (k_cur + 1.0))
                )
                max_t = next_start_s - k_cur * part_floor_cur
                for gw in group:
                    if gw is not w and gw.get("manual_locked_start"):
                        max_t = min(max_t, float(gw.get("start", max_t)) - part_floor_cur)
                    if gw.get("manual_locked_end"):
                        max_t = min(max_t, float(gw.get("end", max_t)) - part_floor_cur)

            if max_t < min_t:
                mid = 0.5 * (min_t + max_t)
                min_t = max_t = max(0.0, mid)

            is_coupled = (
                prev_w is not None
                and abs(raw_s - float(prev_w.get("end", 0.0))) <= self._COUPLED_GAP_S
            )
            targets: List[Tuple[Dict[str, Any], str]] = (
                [(prev_w, "end"), (w, "start")] if (is_coupled and prev_w is not None) else [(w, "start")]
            )
            is_locked = bool(w.get("manual_locked_start") or (is_coupled and prev_w is not None and prev_w.get("manual_locked_end")))
            is_edited = bool(
                start_edited
                or (is_coupled and prev_w is not None and self._is_word_edge_edited(prev_w, "end"))
                or (k_cur > 1 and any(self._is_word_edge_edited(gw, "start") or self._is_word_edge_edited(gw, "end") for gw in group[:-1] if gw is not w))
            )
            kind = "seam" if is_coupled else "start"

            x_s = rx + ((disp_s - t_start) / vis_dur) * rw
            x_span_end = rx + ((max(disp_s, next_start_s) - t_start) / vis_dur) * rw
            is_inaud_block = self._is_inaudible_word(w)
            lbl = "" if cut_edges_only else ("(...)" if is_inaud_block else (str(w.get("text", "")).strip() or "(...)"))
            inaud_grp_ref = group if k_cur > 1 else None
            prev_inaud_ref = prev_group if (prev_group and len(prev_group) > 1) else None
            handles.append({
                "id": handle_id,
                "idx": idx,
                "kind": kind,
                "is_silence": False,
                "is_cut_edge": is_cut_edge,
                "cut_edges_only": cut_edges_only,
                "time": disp_s,
                "word_start": disp_s,
                "word_end": max(disp_s, next_start_s),
                "x": x_s,
                "word_x0": x_s,
                "word_x1": x_span_end,
                "min_t": min_t,
                "max_t": max_t,
                "targets": targets,
                "prev_word": prev_w,
                "primary_word": w,
                "inaudible_group": inaud_grp_ref,
                "prev_inaudible_group": prev_inaud_ref,
                "is_locked": is_locked,
                "is_edited": is_edited,
                "is_grace": False,
                "label": lbl,
                "next_anchor_s": next_start_s if next_w is not None else None,
            })

            # For trailing or uncoupled multi-part (...) blocks, expose explicit right-edge handle
            if (not cut_edges_only) and k_cur > 1 and (
                next_w is None or (next_start_s - raw_e > self._COUPLED_GAP_S)
            ):
                has_sil_at_end = any(
                    seg.get("type") in ("silence_cut", "silence_mark")
                    and abs(float(seg.get("start_s", -999.0)) - raw_e) <= self._COUPLED_GAP_S
                    for seg in self._timeline_segments
                )
                if not has_sil_at_end and (t_start - win_pad <= raw_e <= t_end + win_pad or active_drag_id == end_handle_id):
                    part_floor_end = (
                        self._MIN_WORD_DUR_S
                        if (max(0.0, raw_e - disp_s) >= k_cur * self._MIN_WORD_DUR_S + 0.005)
                        else max(0.002, max(0.0, raw_e - disp_s) / (k_cur + 1.0))
                    )
                    end_min_t = disp_s + k_cur * part_floor_end
                    for gw in group:
                        if gw is not last_in_group and gw.get("manual_locked_end"):
                            end_min_t = max(end_min_t, float(gw.get("end", end_min_t)) + part_floor_end)
                        if gw.get("manual_locked_start"):
                            end_min_t = max(end_min_t, float(gw.get("start", end_min_t)) + part_floor_end)
                    end_max_t = next_start_s
                    if end_max_t < end_min_t:
                        end_min_t = end_max_t = max(0.0, 0.5 * (end_min_t + end_max_t))
                    x_e = rx + ((raw_e - t_start) / vis_dur) * rw
                    handles.append({
                        "id": end_handle_id,
                        "idx": idx,
                        "kind": "end",
                        "is_silence": False,
                        "is_cut_edge": False,
                        "cut_edges_only": False,
                        "time": raw_e,
                        "word_start": disp_s,
                        "word_end": raw_e,
                        "x": x_e,
                        "word_x0": x_s,
                        "word_x1": x_e,
                        "min_t": end_min_t,
                        "max_t": end_max_t,
                        "targets": [(last_in_group, "end")],
                        "prev_word": prev_w,
                        "primary_word": last_in_group,
                        "inaudible_group": group,
                        "prev_inaudible_group": group,
                        "is_locked": bool(last_in_group.get("manual_locked_end")),
                        "is_edited": bool(self._is_word_edge_edited(last_in_group, "end")),
                        "is_grace": False,
                        "label": "",
                        "owner_label": "(...)",
                        "next_anchor_s": None,
                    })

        return handles

    def _apply_handle_time(
        self,
        handle: Dict[str, Any],
        target_time_s: float,
        arm_grace: bool = False,
        defer_recalc: bool = False,
    ) -> float:
        """
        Applies clamped boundary edit for either a word boundary or a silence cut/mark edge.
        2A: Silence edits automatically become slider-protected overrides (edited/manual),
        remaining freely draggable until explicitly locked via RMB -> Lock.
        """
        clamped = round(max(float(handle["min_t"]), min(float(handle["max_t"]), float(target_time_s))), 4)

        if handle.get("is_silence"):
            ov = handle.get("_active_override")
            if ov is None:
                ov = self._ensure_silence_override_for_segment(handle["silence_seg"])
                handle["_active_override"] = ov
            if ov is not None:
                if handle["kind"] == "silence_start":
                    ov["s"] = clamped
                    handle["silence_seg"]["start_s"] = clamped
                else:
                    ov["e"] = clamped
                    handle["silence_seg"]["end_s"] = clamped
                handle["override_id"] = ov["id"]
                handle["override_mode"] = ov["mode"]
            handle["time"] = clamped
            handle["is_edited"] = True
            if not defer_recalc:
                self._recalculate_cut_ranges()
                self._needs_pixmap_rebuild = True
                if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
                    self.main_window.text_canvas.update()
                self.word_timing_changed.emit()
            self.update()
            return clamped

        for target_w, edge in handle["targets"]:
            self._ensure_original_timestamps(target_w, edge)
            if edge == "start":
                target_w["start"] = clamped
                target_w["anchor_start"] = clamped
                target_w["manual_edited_start"] = True
                # Keep own end cleanly >= new start + min_dur so dragging right never jams
                if float(target_w.get("end", clamped)) < clamped + self._MIN_WORD_DUR_S:
                    self._ensure_original_timestamps(target_w, "end")
                    target_w["end"] = round(min(float(handle["max_t"]) + self._MIN_WORD_DUR_S, clamped + self._MIN_WORD_DUR_S), 4)
                    target_w["manual_edited_end"] = True
            else:
                target_w["end"] = clamped
                target_w["manual_edited_end"] = True
            target_w["manual_time_edited"] = True

        # HF-11: Monotonic forward push through merged (...) group when left edge moves right
        inaud_grp = handle.get("inaudible_group")
        if handle.get("kind") != "end" and isinstance(inaud_grp, list) and len(inaud_grp) > 1:
            k_g = len(inaud_grp)
            last_end_g = float(inaud_grp[-1].get("end", clamped))
            part_floor = min(self._MIN_WORD_DUR_S, max(0.002, (float(handle.get("word_end", last_end_g)) - clamped) / max(1, k_g)))
            cursor = clamped
            for j, gw in enumerate(inaud_grp):
                if j > 0 and float(gw.get("start", 0.0)) < cursor:
                    self._ensure_original_timestamps(gw, "start")
                    gw["start"] = round(cursor, 4)
                    gw["anchor_start"] = round(cursor, 4)
                    gw["manual_edited_start"] = True
                    gw["manual_time_edited"] = True
                cur_s = float(gw.get("start", cursor))
                min_e = cur_s + part_floor
                if float(gw.get("end", 0.0)) < min_e:
                    self._ensure_original_timestamps(gw, "end")
                    gw["end"] = round(min_e, 4)
                    gw["manual_edited_end"] = True
                    gw["manual_time_edited"] = True
                cursor = float(gw.get("end", min_e))

        # HF-11: Monotonic backward compression through preceding (...) group when right edge moves left
        prev_grp = handle.get("prev_inaudible_group")
        if isinstance(prev_grp, list) and len(prev_grp) > 1:
            k_p = len(prev_grp)
            first_s_p = float(prev_grp[0].get("start", 0.0))
            part_floor_p = min(self._MIN_WORD_DUR_S, max(0.002, (clamped - first_s_p) / max(1, k_p)))
            cursor = clamped
            for j in range(k_p - 1, -1, -1):
                pw = prev_grp[j]
                if float(pw.get("end", 0.0)) > cursor:
                    self._ensure_original_timestamps(pw, "end")
                    pw["end"] = round(cursor, 4)
                    pw["manual_edited_end"] = True
                    pw["manual_time_edited"] = True
                cur_e = float(pw.get("end", cursor))
                max_s = cur_e - part_floor_p
                if j > 0 and float(pw.get("start", 0.0)) > max_s:
                    self._ensure_original_timestamps(pw, "start")
                    pw["start"] = round(max_s, 4)
                    pw["anchor_start"] = round(max_s, 4)
                    pw["manual_edited_start"] = True
                    pw["manual_time_edited"] = True
                cursor = float(pw.get("start", max_s))
        else:
            # Ensure previous word's end never exceeds this word's moved start
            prev_w = handle.get("prev_word")
            if prev_w is not None and float(prev_w.get("end", 0.0)) > clamped:
                self._ensure_original_timestamps(prev_w, "end")
                prev_w["end"] = clamped
                prev_w["manual_edited_end"] = True
                prev_w["manual_time_edited"] = True

        handle["time"] = clamped
        handle["is_edited"] = True
        self._word_timings_version += 1
        self._words_cache_gen += 1

        if not defer_recalc:
            self._recalculate_cut_ranges()
            self._needs_pixmap_rebuild = True
            if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
                self.main_window.text_canvas.update()
            self.word_timing_changed.emit()

        self.update()
        return clamped

    def _finalize_drag_timing(self) -> None:
        """Commits heavy cut recalculation + pixmap rebuild once on mouse release after smooth drag."""
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self.word_timing_changed.emit()
        self._schedule_autosave()
        self.update()

    def _toggle_padlock_handle(self, handle: Dict[str, Any]) -> None:
        """Explicitly locks (RMB -> Lock boundary) or unlocks (padlock click / RMB -> Unlock) a word or silence boundary."""
        if handle.get("is_silence"):
            self.toggle_lock_silence_segment(handle["silence_seg"])
            return

        pre_snap = self._capture_timing_undo(handle["targets"], extra_words=self._handle_extra_undo_words(handle))
        is_locked = bool(handle.get("is_locked"))

        if not is_locked:
            for target_w, edge in handle["targets"]:
                self._ensure_original_timestamps(target_w, edge)
                if edge == "start":
                    target_w["manual_locked_start"] = True
                else:
                    target_w["manual_locked_end"] = True
                target_w["manual_time_edited"] = True
        else:
            for target_w, edge in handle["targets"]:
                if edge == "start":
                    target_w["manual_locked_start"] = False
                    s_shifted = "orig_start" in target_w and abs(float(target_w.get("start", 0.0)) - float(target_w["orig_start"])) > 1e-4
                    target_w["manual_edited_start"] = bool(s_shifted)
                else:
                    target_w["manual_locked_end"] = False
                    e_shifted = "orig_end" in target_w and abs(float(target_w.get("end", 0.0)) - float(target_w["orig_end"])) > 1e-4
                    target_w["manual_edited_end"] = bool(e_shifted)
                target_w["manual_time_edited"] = bool(
                    self._is_word_edge_edited(target_w, "start") or self._is_word_edge_edited(target_w, "end")
                )

        self._push_timing_undo(pre_snap)
        self._word_timings_version += 1
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self._schedule_autosave()
        self.update()

    def _reset_word_edge_raw(self, target_w: Dict[str, Any], edge: str) -> bool:
        changed = False
        self._pending_lock_edges.pop((id(target_w), edge), None)
        if edge == "start":
            if "orig_start" in target_w:
                # Do NOT clamp raw orig_start against shifted (+133ms) display min_t/max_t on 4.1.x .bws
                restored = round(max(0.0, float(target_w["orig_start"])), 4)
                if abs(float(target_w.get("start", 0.0)) - restored) > 1e-5:
                    changed = True
                target_w["start"] = restored
                orig_anc = float(target_w.get("orig_anchor_start", restored))
                target_w["anchor_start"] = round(max(0.0, orig_anc), 4)
            if target_w.get("manual_edited_start"):
                changed = True
            target_w.pop("manual_edited_start", None)
            if target_w.get("manual_locked_start"):
                target_w["manual_locked_start"] = False
                changed = True
        else:
            if "orig_end" in target_w:
                restored = round(max(0.0, float(target_w["orig_end"])), 4)
                if abs(float(target_w.get("end", 0.0)) - restored) > 1e-5:
                    changed = True
                target_w["end"] = restored
            if target_w.get("manual_edited_end"):
                changed = True
            target_w.pop("manual_edited_end", None)
            if target_w.get("manual_locked_end"):
                target_w["manual_locked_end"] = False
                changed = True
        target_w["manual_time_edited"] = bool(
            self._is_word_edge_edited(target_w, "start") or self._is_word_edge_edited(target_w, "end")
        )
        return changed

    def reset_boundary_to_original(self, handle: Dict[str, Any]) -> bool:
        """Resets a manually moved/locked word boundary (and any merged (...) sub-parts) back to BadWords ASR timestamps."""
        targets = handle.get("targets") or []
        if not targets:
            return False
        pre_snap = self._capture_timing_undo(targets, extra_words=self._handle_extra_undo_words(handle))
        changed = False

        for target_w, edge in targets:
            if self._reset_word_edge_raw(target_w, edge):
                changed = True

        # Reset internal sub-parts of merged (...) groups affected by this boundary
        is_end_h = (handle.get("kind") == "end")
        grp = handle.get("inaudible_group")
        if isinstance(grp, list) and len(grp) > 1:
            for j, gw in enumerate(grp):
                if j > 0 and not gw.get("manual_locked_start"):
                    if self._reset_word_edge_raw(gw, "start"):
                        changed = True
                can_reset_end = is_end_h or (j < len(grp) - 1) or (
                    "orig_end" in gw and float(gw.get("end", 0.0)) > float(gw["orig_end"]) + 1e-4
                )
                if can_reset_end and not gw.get("manual_locked_end"):
                    if self._reset_word_edge_raw(gw, "end"):
                        changed = True

        pgrp = handle.get("prev_inaudible_group")
        if isinstance(pgrp, list) and len(pgrp) > 1 and not is_end_h:
            for j, gw in enumerate(pgrp):
                if j > 0 and not gw.get("manual_locked_start"):
                    if self._reset_word_edge_raw(gw, "start"):
                        changed = True
                if not gw.get("manual_locked_end"):
                    if self._reset_word_edge_raw(gw, "end"):
                        changed = True

        if not self._pending_lock_edges:
            self._auto_lock_timer.stop()

        if not changed:
            return False

        self._push_timing_undo(pre_snap)
        self._word_timings_version += 1
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self._schedule_autosave()
        self.update()
        return True

    def reset_boundary_handle(self, handle_id: str) -> bool:
        """Public helper to reset a word or silence boundary handle by ID back to BadWords default."""
        handles = self.get_word_boundary_handles() + self.get_silence_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None:
            return False
        if match.get("is_silence"):
            ov_id = match.get("override_id")
            return self.reset_silence_override(ov_id) if ov_id else False
        return self.reset_boundary_to_original(match)

    def get_word_boundary_handles(self) -> List[Dict[str, Any]]:
        """Returns active interactive word boundary handles for the visible timeline viewport."""
        clip_rect = self._get_clip_rect()
        rw = max(1.0, clip_rect.width())
        vis_dur = self.visible_duration()
        t_start = self._view_start_time
        t_end = t_start + vis_dur
        return self._collect_word_handles(vis_dur, t_start, t_end, clip_rect.x(), rw)

    def drag_boundary_to_time(self, handle_id: str, target_time_s: float) -> bool:
        """Moves an UNLOCKED word or silence boundary handle to target_time_s. Refuses manually locked handles."""
        handles = self.get_word_boundary_handles() + self.get_silence_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None or match.get("is_locked"):
            return False
        if match.get("is_silence"):
            pre_sil = copy.deepcopy(self._get_silence_overrides())
            new_t = self._apply_handle_time(match, target_time_s, arm_grace=False, defer_recalc=False)
            self._push_silence_undo(pre_sil)
            self._schedule_autosave()
            return abs(new_t - float(match["min_t"])) >= -1e-6
        pre_snap = self._capture_timing_undo(match["targets"], extra_words=self._handle_extra_undo_words(match))
        new_t = self._apply_handle_time(match, target_time_s, arm_grace=False, defer_recalc=False)
        if pre_snap:
            self._push_timing_undo(pre_snap)
        self._schedule_autosave()
        return abs(new_t - float(match["min_t"])) >= -1e-6

    def toggle_lock_handle(self, handle_id: str) -> bool:
        """Explicitly locks or unlocks a word or silence boundary (1A/2A optional manual lock via RMB)."""
        handles = self.get_word_boundary_handles() + self.get_silence_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None:
            return False
        self._toggle_padlock_handle(match)
        return True

    def click_padlock(self, handle_id: str) -> bool:
        """Unlocks a manually locked word or silence boundary by clicking its padlock above the waveform."""
        handles = self.get_word_boundary_handles() + self.get_silence_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None or not match.get("is_locked"):
            return False
        self._toggle_padlock_handle(match)
        return True

    def _boundary_tooltip(self, handle: Dict[str, Any], is_padlock: bool = False) -> str:
        mw = self.main_window
        txt_fn = getattr(mw, "txt", lambda _k, d="": d)
        if handle.get("is_silence"):
            if is_padlock or handle.get("is_locked"):
                return txt_fn("tt_silence_bound_locked", "Locked silence cut (click padlock to unlock; protected from sliders)")
            if handle.get("is_edited"):
                return txt_fn(
                    "tt_silence_bound_edited",
                    "Manual silence boundary (protected from sliders - drag to adjust, RMB to lock or reset)",
                )
            return txt_fn(
                "tt_silence_bound_drag",
                "Drag horizontally to adjust silence cut (automatically protected from sliders; RMB for options)",
            )

        is_end = (handle.get("kind") == "end")
        owner = handle.get("owner_label") or handle.get("label") or ""
        t_val = float(handle.get("time", 0.0))
        mm, ss = divmod(int(t_val), 60)
        ms3 = int(round((t_val - int(t_val)) * 1000.0)) % 1000
        t_str = f"{mm:02d}:{ss:02d}.{ms3:03d}"

        if is_padlock or handle.get("is_locked"):
            return txt_fn("tt_word_bound_locked", "Locked boundary (click padlock to unlock; RMB for options)")

        if is_end and owner:
            from gui.utils import localize_shortcut_text
            base = txt_fn("tt_word_end_drag", "End of '{word}' ({time}) - Drag to adjust (hold Alt to disable snap)")
            return localize_shortcut_text(base.replace("{word}", owner).replace("{time}", t_str))

        from gui.utils import localize_shortcut_text
        if handle.get("is_edited"):
            return localize_shortcut_text(txt_fn(
                "tt_word_bound_edited",
                "Manually adjusted boundary - Drag to adjust (hold Alt to disable snap, RMB to lock or reset)",
            ))
        return localize_shortcut_text(txt_fn("tt_word_bound_drag", "Drag horizontally to adjust word boundary (hold Alt to disable snap, RMB for options)"))

    def _paint_word_boundaries(self, painter: QPainter, clip_rect: QRectF, ruler_rect: QRectF) -> None:
        """
        Draws 1A cut boundaries (always active for silence edges & outer color-cut edges;
        all word boundaries & labels when Word cuts is ON), 2A protected amber silence edges,
        subtle dashed cues for suppressed silences, and crisp SVG padlocks ABOVE the waveform.
        """
        self._padlock_hitboxes.clear()
        self._line_hitboxes.clear()
        self._word_span_hitboxes.clear()
        self._silence_span_hitboxes.clear()
        self._suppressed_span_hitboxes.clear()
        self._hidden_word_hitboxes.clear()

        if self._duration <= 0 or not self._words_data:
            return

        vis_dur = self.visible_duration()
        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()
        t_start = self._view_start_time
        t_end = t_start + vis_dur

        word_handles = self._collect_word_handles(vis_dur, t_start, t_end, rx, rw)
        sil_handles = self._collect_silence_handles(vis_dur, t_start, t_end, rx, rw)

        # Register active silence block hitboxes for RMB context menu
        for seg in self._timeline_segments:
            ss, se = float(seg["start_s"]), float(seg["end_s"])
            if ss > t_end:
                break
            if se < t_start:
                continue
            if seg.get("type") not in ("silence_cut", "silence_mark"):
                continue
            sx0 = max(rx, rx + ((ss - t_start) / vis_dur) * rw)
            sx1 = min(rx + rw, rx + ((se - t_start) / vis_dur) * rw)
            if sx1 > sx0:
                self._silence_span_hitboxes.append((QRectF(sx0, ry, max(float(config.S(6)), sx1 - sx0), rh), seg))

        # Collect suppressed silence overlays (when global silence cut or mark mode is ON)
        suppressed_ovs = [
            ov for ov in self._get_silence_overrides()
            if isinstance(ov, dict) and ov.get("mode") == "suppressed"
        ] if self._silence_active_mode else []

        active_id = self._active_drag["handle"]["id"] if self._active_drag else None
        active_word_idx = self._active_drag["handle"].get("idx") if self._active_drag else None
        hover_id = self._hover_handle["handle"]["id"] if self._hover_handle else None
        hover_kind = self._hover_handle.get("kind") if self._hover_handle else None
        hover_word_idx = self._hover_word_idx
        if self._hover_handle is not None and not self._hover_handle["handle"].get("is_silence"):
            hover_word_idx = self._hover_handle["handle"].get("idx")
        if active_word_idx is not None and active_word_idx >= 0:
            hover_word_idx = active_word_idx

        # Register visible word-span hitboxes for hover reveal (1A) and RMB "Show in transcript"
        if self._show_word_bounds:
            for h in word_handles:
                if h["kind"] == "end":
                    continue
                wx0 = max(rx, float(h["word_x0"]))
                wx1 = min(rx + rw, float(h["word_x1"]))
                if wx1 > rx and wx0 < rx + rw:
                    span_rect = QRectF(wx0, ry, max(float(config.S(6)), wx1 - wx0), rh)
                    self._word_span_hitboxes.append((span_rect, int(h["idx"]), h["primary_word"]))

        # --- Pass A: Inside Clip Ribbon (word-span highlight, suppressed cues, lines, pills) ---
        painter.save()
        painter.setClipRect(clip_rect)

        # 1A: Subtle word-span highlight + top bracket for hovered / dragged word (when Word cuts is ON)
        if self._show_word_bounds and hover_word_idx is not None and hover_word_idx >= 0:
            for h in word_handles:
                if h["kind"] != "end" and int(h["idx"]) == int(hover_word_idx):
                    sx0 = max(rx, float(h["word_x0"]))
                    sx1 = min(rx + rw, float(h["word_x1"]))
                    if sx1 > sx0 + 1.0:
                        painter.fillRect(QRectF(sx0, ry, sx1 - sx0, rh), QColor(92, 225, 146, 22))
                        painter.setPen(QPen(QColor(92, 225, 146, 170), float(config.S(2.0))))
                        painter.drawLine(QPointF(sx0, ry + 1.0), QPointF(sx1, ry + 1.0))
                    break

        # Suppressed ("Don't cut / don't mark") silence subtle dashed cue on top edge of kept green clip
        for ov in suppressed_ovs:
            os_s = float(ov.get("orig_s", ov.get("s", 0.0)))
            oe_s = float(ov.get("orig_e", ov.get("e", 0.0)))
            if oe_s <= os_s or oe_s < t_start or os_s > t_end:
                continue
            sx0 = max(rx, rx + ((os_s - t_start) / vis_dur) * rw)
            sx1 = min(rx + rw, rx + ((oe_s - t_start) / vis_dur) * rw)
            if sx1 <= sx0 + 1.0:
                continue
            is_hov_sup = (self._hover_suppressed_id == ov.get("id"))
            sup_rect = QRectF(sx0, ry, max(float(config.S(8)), sx1 - sx0), rh)
            self._suppressed_span_hitboxes.append((sup_rect, ov))
            if is_hov_sup:
                painter.fillRect(QRectF(sx0, ry, sx1 - sx0, rh), QColor(245, 176, 65, 20))
            dash_col = QColor(245, 176, 65, 225 if is_hov_sup else 145)
            dash_pen = QPen(dash_col, max(1.4, float(config.S(1.5))), Qt.DashLine)
            painter.setPen(dash_pen)
            y_top = ry + float(config.S(2.0))
            painter.drawLine(QPointF(sx0, y_top), QPointF(sx1, y_top))
            tick_h = float(config.S(5.0))
            painter.setPen(QPen(dash_col, max(1.2, float(config.S(1.2))), Qt.SolidLine))
            painter.drawLine(QPointF(sx0, ry + 1.0), QPointF(sx0, ry + 1.0 + tick_h))
            painter.drawLine(QPointF(sx1, ry + 1.0), QPointF(sx1, ry + 1.0 + tick_h))

        # Hidden-from-text word dashed cue on BOTTOM edge of clip ribbon (never overlaps amber top silence cues)
        hidden_entries = []
        if self._words_data and isinstance(self._words_data[0], dict):
            raw_hidden = self._words_data[0].get("meta_hidden_words")
            if isinstance(raw_hidden, list):
                hidden_entries = [h for h in raw_hidden if isinstance(h, dict)]
        for he in hidden_entries:
            hs_s = float(he.get("start", 0.0))
            he_s = float(he.get("end", hs_s))
            if he_s < hs_s:
                he_s = hs_s
            if he_s < t_start or hs_s > t_end:
                continue
            hx0 = max(rx, rx + ((hs_s - t_start) / vis_dur) * rw)
            hx1 = min(rx + rw, rx + ((he_s - t_start) / vis_dur) * rw)
            if hx1 - hx0 < float(config.S(6.0)):
                mid_hx = 0.5 * (hx0 + hx1)
                hx0 = max(rx, mid_hx - float(config.S(4.0)))
                hx1 = min(rx + rw, mid_hx + float(config.S(4.0)))
            if hx1 <= hx0 + 1.0:
                continue
            is_hov_hid = (self._hover_hidden_word_id == he.get("id"))
            hid_rect = QRectF(hx0, ry + rh - float(config.S(18.0)), max(float(config.S(8.0)), hx1 - hx0), float(config.S(18.0)))
            self._hidden_word_hitboxes.append((hid_rect, he))
            if is_hov_hid:
                painter.fillRect(QRectF(hx0, ry, hx1 - hx0, rh), QColor(92, 225, 146, 22))
            dash_col = QColor(92, 225, 146, 225) if is_hov_hid else QColor(154, 164, 178, 135)
            dash_pen = QPen(dash_col, max(1.4, float(config.S(1.5))), Qt.DashLine)
            painter.setPen(dash_pen)
            y_bot = ry + rh - float(config.S(2.0))
            painter.drawLine(QPointF(hx0, y_bot), QPointF(hx1, y_bot))
            tick_h = float(config.S(5.0))
            painter.setPen(QPen(dash_col, max(1.2, float(config.S(1.2))), Qt.SolidLine))
            painter.drawLine(QPointF(hx0, y_bot), QPointF(hx0, y_bot - tick_h))
            painter.drawLine(QPointF(hx1, y_bot), QPointF(hx1, y_bot - tick_h))

        # Live silence drag preview band (buttery 144 FPS feedback before mouse-release pixmap rebuild)
        if self._active_drag is not None and self._active_drag["handle"].get("is_silence"):
            dh = self._active_drag["handle"]
            seg = dh["silence_seg"]
            ds0 = float(seg.get("start_s", 0.0))
            ds1 = float(seg.get("end_s", 0.0))
            dx0 = max(rx, rx + ((ds0 - t_start) / vis_dur) * rw)
            dx1 = min(rx + rw, rx + ((ds1 - t_start) / vis_dur) * rw)
            if dx1 > dx0:
                painter.fillRect(QRectF(dx0, ry, dx1 - dx0, rh), QColor(92, 225, 146, 26))

        w_font = config.make_font(config.UI_FONT_NAME, 7.5, bold=True)
        painter.setFont(w_font)
        w_fm = painter.fontMetrics()
        pill_h = float(w_fm.height() + config.S(3))
        last_label_right_x = -1e9

        padlock_queue: List[Tuple[float, Dict[str, Any], bool, bool, bool]] = []

        # Paint word boundaries (all words when Word cuts ON; outer color-cut edges only when OFF)
        for h in word_handles:
            hx = float(h["x"])
            if hx < rx - float(config.S(28)) or hx > rx + rw + float(config.S(28)):
                continue

            is_dragging = (active_id == h["id"])
            is_hovered_line = (hover_id == h["id"] and hover_kind == "line")
            is_hovered_lock = (hover_id == h["id"] and hover_kind == "padlock")
            is_locked = bool(h["is_locked"])
            is_edited = bool(h.get("is_edited"))
            cut_only = bool(h.get("cut_edges_only"))

            if rx - 2.0 <= hx <= rx + rw + 2.0:
                self._line_hitboxes.append((hx, h))

            # When Word cuts is OFF, keep untouched color-cut borders visually clean until hovered/edited/locked
            if cut_only and not (is_dragging or is_hovered_line or is_hovered_lock or is_locked or is_edited):
                continue

            if (is_dragging or is_hovered_line) and not is_locked:
                line_col = QColor(92, 225, 146, 245)
                line_w = max(2.0, float(config.S(2.0)))
                pill_text_col = QColor("#e9fff2")
                pill_border_col = QColor("#5ce192")
            elif is_locked or is_edited:
                line_col = QColor(245, 176, 65, 245 if is_locked else 205)
                line_w = max(1.4, float(config.S(1.45 if is_locked else 1.3)))
                pill_text_col = QColor("#ffe3a8")
                pill_border_col = QColor(245, 176, 65, 175 if is_locked else 130)
            else:
                line_col = QColor(232, 240, 246, 175)
                line_w = max(1.0, float(config.S(1.1)))
                pill_text_col = QColor(232, 240, 246, 235)
                pill_border_col = None

            if not (rx <= hx <= rx + rw):
                continue

            if is_dragging or is_hovered_line:
                painter.fillRect(QRectF(hx - float(config.S(3)), ry, float(config.S(6)), rh), QColor(92, 225, 146, 42))

            painter.setPen(QPen(line_col, line_w, Qt.SolidLine))
            painter.drawLine(QPointF(hx, ry), QPointF(hx, ry + rh))

            if is_dragging or is_hovered_line:
                tab_w = float(config.S(7))
                tab_h = float(config.S(5))
                tab_rect = QRectF(hx - tab_w / 2.0, ry + 1.0, tab_w, tab_h)
                painter.fillRect(tab_rect, line_col)

            lbl_txt = h.get("label", "")
            if lbl_txt and hx >= last_label_right_x + float(config.S(3)):
                next_x = rx + rw
                if h.get("next_anchor_s") is not None:
                    next_x = rx + ((float(h["next_anchor_s"]) - t_start) / vis_dur) * rw
                avail_w = min(float(config.S(105)), next_x - hx - float(config.S(3)))
                if avail_w >= float(config.S(20)):
                    elided = w_fm.elidedText(lbl_txt, Qt.ElideRight, int(avail_w - config.S(4)))
                    tw = float(w_fm.horizontalAdvance(elided) + config.S(6))
                    pill_rect = QRectF(hx + 2.0, ry + float(config.S(3)), tw, pill_h)
                    painter.fillRect(pill_rect, QColor(14, 16, 20, 200))
                    if pill_border_col is not None:
                        painter.setPen(QPen(pill_border_col, 1.0))
                        painter.drawRect(pill_rect)
                    painter.setPen(pill_text_col)
                    painter.drawText(pill_rect, Qt.AlignCenter, elided)
                    last_label_right_x = hx + 2.0 + tw

            if is_locked:
                padlock_queue.append((hx, h, True, False, is_hovered_lock))

        # Paint silence cut & silence mark edge handles (always active; amber if protected/edited/manual)
        queued_sil_padlocks = set()
        for sh in sil_handles:
            hx = float(sh["x"])
            if rx - 2.0 <= hx <= rx + rw + 2.0:
                self._line_hitboxes.append((hx, sh))

            is_dragging = (active_id == sh["id"])
            is_hovered_line = (hover_id == sh["id"] and hover_kind == "line")
            is_hovered_lock = (hover_id == sh["id"] and hover_kind == "padlock")
            is_locked = bool(sh["is_locked"])
            is_edited = bool(sh.get("is_edited"))

            if is_locked and sh["kind"] == "silence_start":
                pad_key = sh.get("override_id") or sh["id"]
                if pad_key not in queued_sil_padlocks:
                    queued_sil_padlocks.add(pad_key)
                    mid_x = 0.5 * (float(sh["seg_x0"]) + float(sh["seg_x1"]))
                    if rx <= mid_x <= rx + rw:
                        padlock_queue.append((mid_x, sh, True, False, is_hovered_lock))

            if not (is_dragging or is_hovered_line or is_hovered_lock or is_locked or is_edited):
                continue
            if not (rx <= hx <= rx + rw):
                continue

            if (is_dragging or is_hovered_line) and not is_locked:
                line_col = QColor(92, 225, 146, 245)
                line_w = max(2.0, float(config.S(2.0)))
            else:
                line_col = QColor(245, 176, 65, 240 if is_locked else 195)
                line_w = max(1.4, float(config.S(1.45 if is_locked else 1.25)))

            if is_dragging or is_hovered_line:
                painter.fillRect(QRectF(hx - float(config.S(3)), ry, float(config.S(6)), rh), QColor(92, 225, 146, 42))

            painter.setPen(QPen(line_col, line_w, Qt.SolidLine))
            painter.drawLine(QPointF(hx, ry), QPointF(hx, ry + rh))

            if is_dragging or is_hovered_line:
                tab_w = float(config.S(7))
                tab_h = float(config.S(5))
                painter.fillRect(QRectF(hx - tab_w / 2.0, ry + 1.0, tab_w, tab_h), line_col)

        painter.restore()

        # --- Pass B: ABOVE-Waveform Large Crisp Vector SVG Padlocks (inside Top Ruler Lane) ---
        if padlock_queue:
            padlock_queue.sort(key=lambda item: item[0])
            dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 2.0
            dpr = max(2.0, float(dpr or 2.0))
            badge_sz = float(config.S(20))
            ico_px = max(12, int(round(config.S(14))))
            ctrl_left_guard = rx + rw - float(config.S(2))
            by = ruler_rect.bottom() - badge_sz - float(config.S(2))

            placed_right = -1e9
            for hx, h, is_locked, is_grace, is_hovered_lock in padlock_queue:
                bx = max(rx + 1.0, min(ctrl_left_guard - badge_sz - 1.0, hx - badge_sz / 2.0))
                if bx < placed_right + float(config.S(2)):
                    bx = min(ctrl_left_guard - badge_sz - 1.0, placed_right + float(config.S(2)))
                if bx + badge_sz > ctrl_left_guard:
                    continue
                placed_right = bx + badge_sz

                badge_rect = QRectF(bx, by, badge_sz, badge_sz)
                b_col = QColor("#5ce192") if is_hovered_lock else QColor("#f5b041")

                stem_col = QColor(b_col)
                stem_col.setAlpha(235 if is_hovered_lock else 145)
                painter.setPen(QPen(stem_col, max(1.1, float(config.S(1.1)))))
                painter.drawLine(QPointF(hx, badge_rect.bottom()), QPointF(hx, clip_rect.top()))

                badge_path = QPainterPath()
                badge_path.addRoundedRect(badge_rect, config.S(5), config.S(5))
                bg_fill = QColor(24, 34, 28, 245) if is_hovered_lock else QColor(24, 21, 16, 242)
                painter.fillPath(badge_path, bg_fill)
                painter.setPen(QPen(b_col, 1.35 if is_hovered_lock else 1.15))
                painter.drawPath(badge_path)

                icon_name = "lock_open" if (is_grace and not is_locked) else "lock_closed"
                pm = get_vector_pixmap(icon_name, size=ico_px, color=b_col.name(), dpr=dpr)
                ix = bx + (badge_sz - ico_px) / 2.0
                iy = by + (badge_sz - ico_px) / 2.0
                painter.drawPixmap(QPointF(ix, iy), pm)

                hit_pad = float(config.S(3))
                self._padlock_hitboxes.append((
                    badge_rect.adjusted(-hit_pad, -hit_pad, hit_pad, hit_pad),
                    h,
                ))

    def _hit_word_span_at(self, pos: QPointF) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Returns (word_idx, word_dict) if cursor is over a visible word span or close to its trailing end."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None
        pad = float(config.S(12))
        for rect, w_idx, w_obj in self._word_span_hitboxes:
            if rect.adjusted(-2.0, 0.0, pad, 0.0).contains(pos):
                return (w_idx, w_obj)
        return None

    def _hit_silence_span_at(self, pos: QPointF) -> Optional[Dict[str, Any]]:
        """Returns active silence segment dict if cursor is inside a silence_cut or silence_mark block."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None
        for rect, seg in self._silence_span_hitboxes:
            if rect.contains(pos):
                return seg
        return None

    def _hit_suppressed_span_at(self, pos: QPointF) -> Optional[Dict[str, Any]]:
        """Returns suppressed silence override dict if cursor is over a kept-audio suppressed silence span."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None
        for rect, ov in self._suppressed_span_hitboxes:
            if rect.adjusted(-2.0, -4.0, 2.0, 0.0).contains(pos):
                return ov
        return None

    def _hit_hidden_word_at(self, pos: QPointF) -> Optional[Dict[str, Any]]:
        """Returns hidden-word entry dict if cursor is over a bottom-edge hidden-word dashed cue."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None
        for rect, entry in self._hidden_word_hitboxes:
            if rect.adjusted(-2.0, -4.0, 2.0, 2.0).contains(pos):
                return entry
        return None

    def _hit_test_boundary(self, pos: QPointF) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Returns ('padlock'|'line', handle) if cursor hits an ABOVE-waveform padlock or a clip boundary line."""
        # 1. Check ABOVE-waveform padlock badges first (inside Top Ruler lane!)
        for rect, handle in self._padlock_hitboxes:
            if rect.contains(pos):
                return ("padlock", handle)

        # 2. Check boundary lines inside the clip ribbon with generous 10px targeting
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None

        best_dist = float(config.S(10))
        best_handle: Optional[Dict[str, Any]] = None
        for hx, handle in self._line_hitboxes:
            dist = abs(pos.x() - hx)
            if dist <= best_dist:
                best_dist = dist
                best_handle = handle
        if best_handle is not None:
            return ("line", best_handle)
        return None

    def _show_word_in_transcript(self, word_obj: Optional[Dict[str, Any]]) -> None:
        """Scrolls the transcript view directly to word_obj and flashes a visual highlight."""
        if not word_obj:
            return
        self.show_in_transcript_requested.emit(word_obj)
        mw = self.main_window
        if mw is not None and hasattr(mw, "scroll_to_word_in_transcript"):
            mw.scroll_to_word_in_transcript(word_obj)
        elif mw is not None and hasattr(mw, "text_canvas") and hasattr(mw.text_canvas, "scroll_and_highlight_word"):
            mw.text_canvas.scroll_and_highlight_word(word_obj)

    def build_boundary_context_menu(
        self,
        handle: Optional[Dict[str, Any]] = None,
        word_obj: Optional[Dict[str, Any]] = None,
        silence_seg: Optional[Dict[str, Any]] = None,
        suppressed_ov: Optional[Dict[str, Any]] = None,
        click_time_s: Optional[float] = None,
        hidden_entry: Optional[Dict[str, Any]] = None,
    ) -> QMenu:
        """Builds dark BadWords context menu for waveform silence blocks, boundary lines, padlocks, and word spans."""
        menu = QMenu(self)
        menu.setObjectName("WaveformBoundaryMenu")
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: #1e1e1e;
                color: #e6e6e6;
                border: 1px solid #323232;
                border-radius: {config.S(6)}px;
                padding: {config.S(4)}px;
            }}
            QMenu::item {{
                padding: {config.S(6)}px {config.S(14)}px;
                border-radius: {config.S(4)}px;
            }}
            QMenu::item:selected {{
                background-color: #273b2f;
                color: #ffffff;
            }}
            QMenu::item:disabled {{
                color: #666666;
            }}
            QMenu::separator {{
                height: 1px;
                background: #2c2c2c;
                margin: {config.S(4)}px {config.S(6)}px;
            }}
        """)

        mw = self.main_window
        txt_fn = getattr(mw, "txt", lambda _k, d="": d)

        # Resolve silence target from either direct silence handle or clicked silence block
        if handle is not None and handle.get("is_silence"):
            silence_seg = handle.get("silence_seg") or silence_seg
        target_word = word_obj or (handle.get("primary_word") if (handle and not handle.get("is_silence")) else None)

        # Case 1: Active silence block (cut or mark)
        if silence_seg is not None:
            ov_id = silence_seg.get("silence_override_id")
            ov_mode = silence_seg.get("silence_override_mode")
            is_locked = bool(silence_seg.get("silence_locked", False))

            lock_lbl = (
                txt_fn("ctx_unlock_silence", "Unlock silence block")
                if is_locked
                else txt_fn("ctx_lock_silence", "Lock silence block")
            )
            act_slock = menu.addAction(lock_lbl)
            act_slock.setData("toggle_silence_lock")
            act_slock.triggered.connect(lambda _=False, s=silence_seg: self.toggle_lock_silence_segment(s))

            if ov_mode == "manual" and ov_id:
                act_rm = menu.addAction(txt_fn("ctx_remove_manual_silence", "Remove manual silence block"))
                act_rm.setData("remove_manual_silence")
                act_rm.triggered.connect(lambda _=False, oid=ov_id: self.reset_silence_override(oid))
            else:
                sup_key = "ctx_unmark_silence" if self._silence_mark_mode else "ctx_keep_silence_audio"
                sup_def = "Don't mark this silence" if self._silence_mark_mode else "Keep this audio (don't cut silence)"
                act_sup = menu.addAction(txt_fn(sup_key, sup_def))
                act_sup.setData("suppress_silence")
                act_sup.triggered.connect(lambda _=False, s=silence_seg: self.suppress_silence_segment(s))

                if ov_mode == "edited" and ov_id:
                    act_sreset = menu.addAction(txt_fn("ctx_reset_silence_auto", "Reset to automatic silence"))
                    act_sreset.setData("reset_silence_override")
                    act_sreset.triggered.connect(lambda _=False, oid=ov_id: self.reset_silence_override(oid))

        # Case 2: Suppressed silence region (kept green audio with dashed cue)
        elif suppressed_ov is not None:
            ov_id = suppressed_ov.get("id")
            if ov_id:
                act_rest = menu.addAction(txt_fn("ctx_restore_silence_auto", "Restore automatic silence"))
                act_rest.setData("restore_suppressed_silence")
                act_rest.triggered.connect(lambda _=False, oid=ov_id: self.restore_suppressed_silence(oid))

        # Case 2.5: Hidden-from-text word dashed cue on bottom edge
        if hidden_entry is not None and hidden_entry.get("id"):
            if menu.actions():
                menu.addSeparator()
            canvas = getattr(mw, "text_canvas", None) if mw is not None else None
            canvas_locked = bool(
                canvas is not None
                and hasattr(canvas, "_is_word_edit_locked_streaming")
                and canvas._is_word_edit_locked_streaming()
            )
            is_transcribing = bool(
                (mw and getattr(mw, "_is_live_transcribing", False))
                or canvas_locked
            )
            h_txt = str(hidden_entry.get("text", "")).strip() or "(...)"
            if len(h_txt) > 22:
                h_txt = h_txt[:21] + "..."
            rest_tpl = txt_fn("ctx_restore_word", 'Restore "{word}" to transcript')
            rest_lbl = rest_tpl.replace("{word}", h_txt) if "{word}" in rest_tpl else f"{rest_tpl}: {h_txt}"
            act_rh = menu.addAction(
                get_vector_icon("restore", size=max(12, config.S(14)), color="#5ce192"),
                rest_lbl,
            )
            act_rh.setData("restore_hidden_word")
            act_rh.setEnabled(not is_transcribing)

            def _restore_hidden(_=False, eid=hidden_entry.get("id")):
                mw_in = self.main_window
                if mw_in is not None and hasattr(mw_in, "text_canvas") and hasattr(mw_in.text_canvas, "restore_hidden_word"):
                    mw_in.text_canvas.restore_hidden_word(eid)

            act_rh.triggered.connect(_restore_hidden)

        # Case 3: Word span / word boundary actions
        if target_word is not None and silence_seg is None:
            if menu.actions():
                menu.addSeparator()
            word_txt = str(target_word.get("text", "")).strip() or "(...)"
            if len(word_txt) > 22:
                word_txt = word_txt[:21] + "..."
            show_tpl = txt_fn("ctx_show_in_transcript", "Show '{word}' in transcript")
            show_lbl = show_tpl.replace("{word}", word_txt) if "{word}" in show_tpl else f"{show_tpl}: {word_txt}"
            act_show = menu.addAction(show_lbl)
            act_show.setData("show_in_transcript")
            act_show.triggered.connect(lambda _=False, w=target_word: self._show_word_in_transcript(w))

        if handle is not None and not handle.get("is_silence"):
            if menu.actions():
                menu.addSeparator()
            is_locked = bool(handle.get("is_locked"))
            lock_lbl = (
                txt_fn("ctx_unlock_boundary", "Unlock boundary")
                if is_locked
                else txt_fn("ctx_lock_boundary", "Lock boundary")
            )
            act_lock = menu.addAction(lock_lbl)
            act_lock.setData("toggle_lock")
            act_lock.triggered.connect(lambda _=False, h=handle: self._toggle_padlock_handle(h))

            can_reset = self._handle_can_reset(handle)
            act_reset = menu.addAction(txt_fn("ctx_reset_word_timing", "Reset boundary to BadWords default"))
            act_reset.setData("reset_timing")
            act_reset.setEnabled(can_reset)
            act_reset.triggered.connect(lambda _=False, h=handle: self.reset_boundary_to_original(h))

        # Case 4: Add manual silence block on any non-silence area
        if silence_seg is None and suppressed_ov is None and click_time_s is not None and self._words_data:
            if menu.actions():
                menu.addSeparator()
            act_add_sil = menu.addAction(txt_fn("ctx_add_silence_here", "Add silence block here"))
            act_add_sil.setData("add_manual_silence")
            act_add_sil.triggered.connect(lambda _=False, ct=click_time_s: self.add_manual_silence_at(ct))

        if menu.actions():
            menu.addSeparator()
        act_fit = menu.addAction(txt_fn("ctx_zoom_fit", "Zoom to fit (Shift+Z)"))
        act_fit.setData("zoom_fit")
        act_fit.triggered.connect(self.zoom_fit)
        return menu

    def mousePressEvent(self, event) -> None:
        self._hide_bw_tooltip()
        pos = event.position()

        # Middle Mouse Button -> smooth 1:1 horizontal pan anywhere
        if event.button() == Qt.MiddleButton and self._duration > 0 and self._zoom_level > 1.01:
            self._is_panning = True
            self._pan_start_x = pos.x()
            self._pan_start_view_t = self._view_start_time
            self._on_user_manual_viewport_nav()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return

        # Right Mouse Button -> Context menu for silence block / suppressed silence / boundary / word / add silence
        if event.button() == Qt.RightButton and self._duration > 0:
            is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
            if not is_transcribing:
                hit = self._hit_test_boundary(pos)
                handle = hit[1] if hit is not None else None
                silence_seg = handle.get("silence_seg") if (handle and handle.get("is_silence")) else self._hit_silence_span_at(pos)
                suppressed_ov = None if silence_seg is not None else self._hit_suppressed_span_at(pos)
                hidden_entry = self._hit_hidden_word_at(pos)
                span = self._hit_word_span_at(pos)
                word_obj = (
                    handle.get("primary_word")
                    if (handle is not None and not handle.get("is_silence"))
                    else (span[1] if span is not None else None)
                )
                clip_rect = self._get_clip_rect()
                click_t = None
                if clip_rect.contains(pos) and clip_rect.width() > 0:
                    vis_dur = self.visible_duration()
                    click_t = max(0.0, min(self._duration, self._view_start_time + ((pos.x() - clip_rect.x()) / clip_rect.width()) * vis_dur))
                menu = self.build_boundary_context_menu(
                    handle=handle,
                    word_obj=word_obj,
                    silence_seg=silence_seg,
                    suppressed_ov=suppressed_ov,
                    click_time_s=click_t,
                    hidden_entry=hidden_entry,
                )
                g_pos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                menu.exec(g_pos)
                event.accept()
                return

        if event.button() == Qt.LeftButton and self._duration > 0:
            ruler_rect = self._get_ruler_rect()
            clip_rect = self._get_clip_rect()
            is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))

            # 1. Check ABOVE-waveform padlock click first (inside ruler lane)
            if not is_transcribing:
                hit = self._hit_test_boundary(pos)
                if hit is not None:
                    kind, handle = hit
                    if kind == "padlock":
                        self._toggle_padlock_handle(handle)
                        event.accept()
                        return
                    if kind == "line":
                        # Hard-lock protection: locked boundaries CANNOT be moved by anyone until explicitly unlocked
                        if handle.get("is_locked"):
                            event.accept()
                            return
                        self._auto_lock_timer.stop()
                        if handle.get("is_silence"):
                            pre_sil = copy.deepcopy(self._get_silence_overrides())
                            self._active_drag = {
                                "handle": handle,
                                "pre_silence": pre_sil,
                                "moved": False,
                                "press_x": pos.x(),
                            }
                        else:
                            pre_snap = self._capture_timing_undo(handle["targets"], extra_words=self._handle_extra_undo_words(handle))
                            self._active_drag = {
                                "handle": handle,
                                "pre_undo": pre_snap,
                                "moved": False,
                                "press_x": pos.x(),
                            }
                        self._snap_indicator = None
                        self.setCursor(Qt.SplitHCursor)
                        event.accept()
                        return

            # 2. Clicking anywhere in Top Ruler OR workspace/clip ribbon scrubs/jumps playhead smoothly
            work_rect = self._get_work_rect()
            if ruler_rect.contains(pos) or work_rect.contains(pos) or clip_rect.contains(pos):
                self._is_scrubbing = True
                self.scrub_started.emit()
                is_jump = bool(event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))
                self._update_from_mouse_x(pos.x(), sync_resolve=is_jump)
                event.accept()
                return

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        pos_x = pos.x()
        self._hover_pos = pos
        ruler_rect = self._get_ruler_rect()
        work_rect = self._get_work_rect()
        clip_rect = self._get_clip_rect()

        # 1. Active MMB smooth 1:1 pan
        if self._is_panning and self._duration > 0:
            rw = max(1.0, clip_rect.width())
            vis_dur = self.visible_duration()
            dt = -((pos_x - self._pan_start_x) / rw) * vis_dur
            self.scroll_to_time(self._pan_start_view_t + dt)
            self._on_user_manual_viewport_nav()
            self.setCursor(Qt.ClosedHandCursor)
            return

        # 2. Active boundary drag (zero-lag 60-144 FPS + magnetic snapping; hold Alt to bypass snap)
        if self._active_drag is not None and self._duration > 0:
            rw = max(1.0, clip_rect.width())
            vis_dur = self.visible_duration()
            raw_t = self._view_start_time + ((pos_x - clip_rect.x()) / rw) * vis_dur
            if abs(pos_x - self._active_drag["press_x"]) >= 1.0:
                self._active_drag["moved"] = True
            bypass_snap = bool(event.modifiers() & (Qt.AltModifier | Qt.ShiftModifier))
            snapped_t, snap_info = self._snap_boundary_time(
                self._active_drag["handle"], raw_t, vis_dur, rw, bypass_snap=bypass_snap
            )
            self._snap_indicator = snap_info
            self._apply_handle_time(
                self._active_drag["handle"],
                snapped_t,
                arm_grace=True,
                defer_recalc=True,
            )
            self._hover_x = pos_x
            self.setCursor(Qt.SplitHCursor)
            return

        # 3. Active playhead scrubbing
        if self._is_scrubbing and self._duration > 0:
            self._hover_x = pos_x
            self._update_from_mouse_x(pos_x, sync_resolve=False)
            return

        # 3.5. Active hold-C cursor following (smooth 60-144 FPS visual + 16ms throttled seek)
        if getattr(self, "_cursor_follow_active", False) and self._duration > 0:
            in_tl = ruler_rect.contains(pos) or work_rect.contains(pos) or clip_rect.contains(pos)
            if in_tl:
                self._hover_x = pos_x
                self._apply_cursor_follow_x(pos_x)
                self.setCursor(Qt.PointingHandCursor if ruler_rect.contains(pos) else Qt.ArrowCursor)
                return

        # 4. Hover inspection (padlocks in ruler, boundary lines & 1A word/suppressed spans in clip, background scrub line)
        in_interactive = ruler_rect.contains(pos) or work_rect.contains(pos) or clip_rect.contains(pos)
        if in_interactive:
            self._hover_x = pos_x if (clip_rect.contains(pos) or work_rect.contains(pos) or ruler_rect.contains(pos)) else None
            is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
            old_word_idx = self._hover_word_idx
            old_sup_id = self._hover_suppressed_id
            old_hid_id = self._hover_hidden_word_id
            span = None if is_transcribing else self._hit_word_span_at(pos)
            self._hover_word_idx = span[0] if span is not None else None
            sup_ov = None if is_transcribing else self._hit_suppressed_span_at(pos)
            self._hover_suppressed_id = sup_ov.get("id") if sup_ov is not None else None
            hid_ov = None if is_transcribing else self._hit_hidden_word_at(pos)
            self._hover_hidden_word_id = hid_ov.get("id") if hid_ov is not None else None

            hit = None if is_transcribing else self._hit_test_boundary(pos)
            if hit is not None:
                hkind, handle = hit
                self._hover_handle = {"kind": hkind, "handle": handle}
                if not handle.get("is_silence"):
                    self._hover_word_idx = int(handle.get("idx", self._hover_word_idx or 0))
                if hkind == "padlock":
                    self.setCursor(Qt.PointingHandCursor)
                elif handle.get("is_locked"):
                    self.setCursor(Qt.ArrowCursor)
                else:
                    self.setCursor(Qt.SplitHCursor)
                g_pt = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                tip_key = f"{hkind}:{handle['id']}:{handle.get('is_locked')}:{handle.get('is_edited')}"
                self._schedule_bw_tooltip(tip_key, self._boundary_tooltip(handle, hkind == "padlock"), g_pt)
            elif hid_ov is not None:
                self._hover_handle = None
                self.setCursor(Qt.PointingHandCursor)
                g_pt = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                mw = self.main_window
                txt_fn = getattr(mw, "txt", lambda _k, d="": d)
                h_txt = str(hid_ov.get("text", "")).strip() or "(...)"
                if len(h_txt) > 36:
                    h_txt = h_txt[:35] + "..."
                tpl = txt_fn(
                    "tt_waveform_hidden_word",
                    'Hidden from text (audio unchanged): "{text}" - right-click to restore',
                )
                self._schedule_bw_tooltip(
                    f"hid:{hid_ov.get('id')}",
                    tpl.replace("{text}", html.escape(h_txt)),
                    g_pt,
                )
            elif sup_ov is not None:
                self._hover_handle = None
                self.setCursor(Qt.ArrowCursor)
                g_pt = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                mw = self.main_window
                txt_fn = getattr(mw, "txt", lambda _k, d="": d)
                self._schedule_bw_tooltip(
                    f"sup:{sup_ov.get('id')}",
                    txt_fn("tt_silence_suppressed", "Kept audio (silence disabled) - right-click to restore automatic silence"),
                    g_pt,
                )
            else:
                if self._hover_handle is not None or old_sup_id is not None or old_hid_id is not None:
                    self._hover_handle = None
                    self._hide_bw_tooltip()
                elif old_word_idx != self._hover_word_idx:
                    self._hide_bw_tooltip()
                self.setCursor(Qt.PointingHandCursor if ruler_rect.contains(pos) else Qt.ArrowCursor)
            self.update()
        else:
            changed = (
                (self._hover_x is not None)
                or (self._hover_handle is not None)
                or (self._hover_word_idx is not None)
                or (self._hover_suppressed_id is not None)
                or (self._hover_hidden_word_id is not None)
            )
            self._hover_x = None
            self._hover_word_idx = None
            self._hover_suppressed_id = None
            self._hover_hidden_word_id = None
            if self._hover_handle is not None:
                self._hover_handle = None
            self._hide_bw_tooltip()
            self.setCursor(Qt.ArrowCursor)
            if changed:
                self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MiddleButton and self._is_panning:
            self._is_panning = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
            return

        if event.button() == Qt.LeftButton and self._active_drag is not None:
            drag = self._active_drag
            self._active_drag = None
            self._snap_indicator = None
            if drag.get("moved"):
                if drag["handle"].get("is_silence"):
                    self._push_silence_undo(drag.get("pre_silence") or [])
                else:
                    self._push_timing_undo(drag.get("pre_undo") or {})
                self._finalize_drag_timing()
            else:
                self.update()
            hit = self._hit_test_boundary(event.position())
            self.setCursor(
                Qt.SplitHCursor if (hit and hit[0] == "line" and not hit[1].get("is_locked")) else Qt.ArrowCursor
            )
            event.accept()
            return

        if event.button() == Qt.LeftButton and self._is_scrubbing:
            self._is_scrubbing = False
            self.scrub_finished.emit()
            if self._duration > 0:
                is_jump = bool(event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))
                self._update_from_mouse_x(event.position().x(), sync_resolve=is_jump)
            clip_rect = self._get_clip_rect()
            ruler_rect = self._get_ruler_rect()
            if not (clip_rect.contains(event.position()) or ruler_rect.contains(event.position())):
                self._hover_x = None
            self.update()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hide_bw_tooltip()
        if not self._is_scrubbing and self._active_drag is None and not self._is_panning:
            changed = (
                (self._hover_x is not None)
                or (self._hover_handle is not None)
                or (self._hover_word_idx is not None)
                or (self._hover_suppressed_id is not None)
                or (self._hover_hidden_word_id is not None)
            )
            self._hover_x = None
            self._hover_pos = None
            self._hover_handle = None
            self._hover_word_idx = None
            self._hover_suppressed_id = None
            self._hover_hidden_word_id = None
            self.setCursor(Qt.ArrowCursor)
            if changed:
                self.update()

    def _update_from_mouse_x(self, mouse_x: float, sync_resolve: bool = False) -> None:
        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        rw = clip_rect.width()
        if rw <= 0 or self._duration <= 0:
            return

        vis_dur = self.visible_duration()
        pct = max(0.0, min(1.0, (mouse_x - rx) / rw))
        target_t = self._view_start_time + (pct * vis_dur)
        target_t = max(0.0, min(self._duration, target_t))

        is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
        if is_transcribing and self._transcribed_until_s is not None:
            target_t = min(self._transcribed_until_s, target_t)
        self._playhead_time = target_t
        self.update()

        # Local immediate seek (60-144 FPS playback / video frame update)
        self.seek_requested.emit(target_t, sync_resolve)

        # DaVinci Resolve seek: ONLY when explicit shortcut (Ctrl + click) was triggered!
        if sync_resolve and self.main_window and hasattr(self.main_window, "_jump_playhead"):
            self.main_window._jump_playhead(target_t)

