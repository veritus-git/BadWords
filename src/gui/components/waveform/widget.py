#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: waveform/widget.py
ROLE: WaveformTimelineWidget core state, data loading, zoom/pan & cut recalculation
"""

from __future__ import annotations

import bisect
import copy
import html
import math
import os
import sys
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
from .geometry import (
    RESOLVE_CLIP_COLORS,
    CUT_VOID_COLOR,
    get_segment_color,
    choose_ruler_step,
    compute_visual_gain,
    compute_waveform_columns,
    build_filled_timeline_segments,
    WaveformWorker,
)

from .painter import WaveformPainterMixin
from .boundaries import WaveformBoundariesMixin
from .interaction import WaveformInteractionMixin

class WaveformTimelineWidget(WaveformPainterMixin, WaveformBoundariesMixin, WaveformInteractionMixin, QWidget):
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
        self._cached_sil_segs: List[Dict[str, Any]] = []
        self._cached_sil_ends: List[float] = []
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

    def _retire_current_worker(self) -> None:
        """
        # INVARIANT (Point 14): Safely disconnect, interrupt, retain in _retiring_workers
        # until finished, and immediately re-check isRunning() (TOCTOU guard) so superseded
        # or cleared WaveformWorker threads never leak or crash on teardown.
        """
        if self._worker is None:
            return
        old_w = self._worker
        self._worker = None
        try:
            old_w.peaks_ready.disconnect()
        except Exception:
            pass
        try:
            old_w.error.disconnect()
        except Exception:
            pass
        try:
            if old_w.isRunning():
                old_w.requestInterruption()
                pool = getattr(self, "_retiring_workers", None)
                if not isinstance(pool, list):
                    pool = []
                    self._retiring_workers = pool
                if old_w not in pool:
                    pool.append(old_w)

                def _cleanup_wf_worker(thr=old_w):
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

                old_w.finished.connect(_cleanup_wf_worker)
                if not old_w.isRunning():
                    _cleanup_wf_worker()
            else:
                old_w.deleteLater()
        except Exception:
            pass

    def reset_view_for_new_session(self) -> None:
        """Resets waveform data, zoom, clip layout, lock timers, worker, and viewport cleanly when starting a new session."""
        self._retire_current_worker()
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
        self._cached_sil_segs = []
        self._cached_sil_ends = []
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
        if self._worker is not None:
            if self._worker.isRunning() and getattr(self._worker, "audio_path", None) == audio_path:
                return
            self._retire_current_worker()

        facade_mod = sys.modules.get("gui.components.waveform_timeline")
        worker_cls = getattr(facade_mod, "WaveformWorker", WaveformWorker) if facade_mod is not None else WaveformWorker
        self._worker = worker_cls(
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
            self._words_cache_gen += 1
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
        skip_anchor_wb = bool(color_only and not timings_changed)
        self._recalculate_cut_ranges(skip_anchor_writeback=skip_anchor_wb)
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

    def _recalculate_cut_ranges(self, skip_anchor_writeback: bool = False) -> None:
        """Extracts solid clip segments and cut ranges directly from engine calculation."""
        self._cut_ranges.clear()
        self._timeline_segments = []
        self._seg_ends = []
        self._cached_sil_segs = []
        self._cached_sil_ends = []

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
        # INVARIANT (Point 14): Overlay live Silence Panel widget values and pending debounced
        # prefs onto the working dict so dragging silence sliders recalculates cuts at 60 FPS
        # with ZERO synchronous disk I/O during drag.
        for _attr_name, _pref_key in (
            ('spin_silence_cut_pct', 'silence_cut_pct'),
            ('spin_silence_min_dur', 'panel_silence_min_dur'),
            ('spin_silence_min_clip', 'silence_min_clip'),
            ('spin_silence_keep', 'silence_keep'),
            ('spin_thresh', 'panel_silence_threshold_db'),
        ):
            _w = getattr(self.main_window, _attr_name, None)
            if _w is not None and hasattr(_w, 'text'):
                try:
                    prefs[_pref_key] = float(str(_w.text()).replace(',', '.').strip())
                except Exception:
                    pass
        _pending_sil = getattr(self.main_window, '_pending_silence_prefs', None)
        if isinstance(_pending_sil, dict) and _pending_sil:
            prefs.update(_pending_sil)
        default_auto_cut = getattr(config, 'DEFAULT_SETTINGS', {}).get('auto_cut_colors', ['Violet'])
        raw_auto_cut = prefs.get('auto_cut_colors', default_auto_cut)
        auto_cut = list(raw_auto_cut) if isinstance(raw_auto_cut, list) else []
        if hasattr(self.main_window, 'color_cut_buttons') and self.main_window.color_cut_buttons:
            norm_fn = getattr(self.main_window, '_normalize_color_aliases', None)
            for c_name, btn in self.main_window.color_cut_buttons.items():
                aliases = norm_fn(c_name) if callable(norm_fn) else {c_name.lower()}
                if btn.isChecked():
                    if not any(str(c).lower() in aliases for c in auto_cut):
                        auto_cut.append(c_name)
                else:
                    auto_cut = [c for c in auto_cut if str(c).lower() not in aliases]
        prefs['auto_cut_colors'] = auto_cut

        fps = 60.0
        if hasattr(self.main_window.engine, 'resolve_handler') and self.main_window.engine.resolve_handler:
            fps = getattr(self.main_window.engine.resolve_handler, 'fps', 60.0) or 60.0
        if total_dur > 0:
            prefs['audio_duration_s'] = float(total_dur)

        self._silence_mark_mode = bool(prefs.get('silence_mark', False) and not prefs.get('silence_cut', False))
        self._silence_active_mode = bool(prefs.get('silence_cut', False) or prefs.get('silence_mark', False))

        if skip_anchor_writeback:
            try:
                surviving_ops, cut_ops = self.main_window.engine.calculate_timeline_structure_with_cuts(
                    self._words_data, fps, prefs, update_anchors=False
                )
            except TypeError:
                surviving_ops, cut_ops = self.main_window.engine.calculate_timeline_structure_with_cuts(
                    self._words_data, fps, prefs
                )
        else:
            surviving_ops, cut_ops = self.main_window.engine.calculate_timeline_structure_with_cuts(
                self._words_data, fps, prefs
            )
        if hasattr(self.main_window, '_update_silence_stats'):
            self.main_window._update_silence_stats(surviving_ops, cut_ops, total_dur)
        if hasattr(self.main_window, '_update_color_legend'):
            self.main_window._update_color_legend(surviving_ops, cut_ops)
        if hasattr(self.main_window, '_update_text_cut_preview'):
            try:
                self.main_window._update_text_cut_preview(
                    surviving_ops, cut_ops, auto_cut_colors=prefs['auto_cut_colors']
                )
            except TypeError:
                self.main_window._update_text_cut_preview(surviving_ops, cut_ops)

        filled, cut_ranges = build_filled_timeline_segments(surviving_ops, cut_ops, total_dur, fps)
        self._cut_ranges.extend(cut_ranges)
        self._timeline_segments = filled
        self._seg_ends = [float(s["end_s"]) for s in filled]
        sil_segs = [
            s for s in filled
            if s.get("type") in ("silence_cut", "silence_mark")
            and float(s.get("end_s", 0.0)) > float(s.get("start_s", 0.0))
        ]
        self._cached_sil_segs = sil_segs
        self._cached_sil_ends = [float(s["end_s"]) for s in sil_segs]
        self._cuts_version += 1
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
        self._retire_current_worker()
        self._hide_bw_tooltip()
        self.clear_pending_locks()
        self._hover_handle = None
        self._hover_word_idx = None
        self._hover_suppressed_id = None
        self._hover_hidden_word_id = None
        self._active_drag = None
        self._snap_indicator = None
        self._padlock_hitboxes.clear()
        self._line_hitboxes.clear()
        self._word_span_hitboxes.clear()
        self._silence_span_hitboxes.clear()
        self._suppressed_span_hitboxes.clear()
        self._hidden_word_hitboxes.clear()
        self._peaks = None
        self._wf_unit_pixmap = None
        self._wf_unit_key = None
        self._bg_backdrop_pixmap = None
        self._bg_backdrop_key = None
        self._audio_path = None
        self._duration = 0.0
        self._playhead_time = 0.0
        self._words_data = None
        self._cached_words_ref = None
        self._cached_words_len = -1
        self._cached_words_gen = -1
        self._cached_real_words = []
        self._cached_word_groups = []
        self._cached_word_starts = []
        self._cut_ranges.clear()
        self._timeline_segments = []
        self._transcribed_until_s = None
        self._clips_layout = []
        self._zoom_level = 1.0
        self._view_start_time = 0.0
        self._seg_ends = []
        self._cached_sil_segs = []
        self._cached_sil_ends = []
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

