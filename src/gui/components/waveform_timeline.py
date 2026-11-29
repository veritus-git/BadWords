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

import os
from typing import Optional, List, Dict, Any, Tuple

import numpy as np
from PySide6.QtCore import Qt, QRectF, QPointF, QLineF, Signal, QThread, QTimer, QSize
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
from PySide6.QtWidgets import QWidget, QSizePolicy, QToolTip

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
    "typo": QColor("#356844"),         # DaVinci Olive (Typo)
    "green": QColor("#356844"),
    "olive": QColor("#356844"),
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
    DaVinci Resolve / Fairlight styled timeline waveform preview ribbon.
    Pre-renders the waveform and cut regions to QPixmap for zero-latency 60 FPS playhead movement.
    """
    seek_requested = Signal(float, bool)  # Emits (target_timestamp_s, sync_resolve)
    scrub_started = Signal()
    scrub_finished = Signal()
    word_timing_changed = Signal()

    _MIN_WORD_DUR_S = 0.020
    _COUPLED_GAP_S = 0.045
    _AUTO_LOCK_MS = 3000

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
        self._hover_x: Optional[float] = None
        self._worker: Optional[WaveformWorker] = None

        # Zoom & Viewport Pan State
        self._zoom_level: float = 1.0  # 1.0 = Fit all, up to 120.0 = deep zoom
        self._view_start_time: float = 0.0

        # Cuts & Marking Ranges for Visual Design System (Solid vs Hatched)
        self._words_data: Optional[List[Dict[str, Any]]] = None
        self._cut_ranges: List[Tuple[float, float, str]] = []  # (start_s, end_s, type)
        self._timeline_segments: List[Dict[str, Any]] = []
        self._show_word_bounds: bool = True
        if main_window and hasattr(main_window, "engine") and main_window.engine:
            try:
                _p = main_window.engine.load_preferences() or {}
                self._show_word_bounds = bool(_p.get("show_word_bounds", _p.get("exp_show_word_bounds", True)))
            except Exception:
                pass

        # Live transcription boundary (seconds)
        self._transcribed_until_s: Optional[float] = None

        # Multi-clip layout table (list of {start_s, end_s, name, track})
        self._clips_layout: List[Dict[str, Any]] = []

        # Interactive word boundary handles & 3.0s auto-lock grace timer
        self._hover_handle: Optional[Dict[str, Any]] = None
        self._active_drag: Optional[Dict[str, Any]] = None
        self._pending_lock_edges: Dict[Tuple[int, str], Tuple[Dict[str, Any], str]] = {}
        self._padlock_hitboxes: List[Tuple[QRectF, Dict[str, Any]]] = []
        self._line_hitboxes: List[Tuple[float, Dict[str, Any]]] = []
        self._auto_lock_timer = QTimer(self)
        self._auto_lock_timer.setSingleShot(True)
        self._auto_lock_timer.setInterval(self._AUTO_LOCK_MS)
        self._auto_lock_timer.timeout.connect(self._commit_pending_locks)

        # Pre-rendered cache
        self._waveform_pixmap: Optional[QPixmap] = None
        self._needs_pixmap_rebuild: bool = True

        # Horizontal ScrollBar for panning when zoomed in
        from PySide6.QtWidgets import QScrollBar, QPushButton, QHBoxLayout
        self.scrollbar = QScrollBar(Qt.Horizontal, self)
        self.scrollbar.setObjectName("TimelineScrollBar")
        self.scrollbar.setStyleSheet(f"""
            QScrollBar:horizontal {{
                height: {config.S(7)}px;
                background: #141414;
                margin: 0px;
                border: none;
                border-radius: {config.S(3)}px;
            }}
            QScrollBar::handle:horizontal {{
                background: #2f2f2f;
                min-width: {config.S(24)}px;
                border-radius: {config.S(3)}px;
            }}
            QScrollBar::handle:horizontal:hover {{
                background: #444444;
            }}
            QScrollBar::handle:horizontal:pressed {{
                background: #2ecc71;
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
        self.scrollbar.setRange(0, 1000)
        self.scrollbar.setValue(0)
        self.scrollbar.hide()
        self.scrollbar.valueChanged.connect(self._on_scrollbar_changed)

        # Zoom Controls Widget ([-] [Fit] [+]) at top-right corner of track lane
        self.zoom_ctrl_widget = QWidget(self)
        self.zoom_ctrl_widget.setObjectName("ZoomCtrlWidget")
        zoom_layout = QHBoxLayout(self.zoom_ctrl_widget)
        zoom_layout.setContentsMargins(0, 0, 0, 0)
        zoom_layout.setSpacing(config.S(3))

        btn_style = f"""
            QPushButton {{
                background-color: rgba(22, 22, 22, 0.85);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: {config.S(3)}px;
                color: #b0b0b0;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(8)}px;
                font-weight: bold;
                padding: 0px {config.S(5)}px;
            }}
            QPushButton:hover {{
                background-color: rgba(45, 45, 45, 0.95);
                border-color: rgba(46, 204, 113, 0.7);
                color: #ffffff;
            }}
            QPushButton:pressed {{
                background-color: rgba(46, 204, 113, 0.25);
            }}
        """
        self.btn_zoom_out = QPushButton("", self.zoom_ctrl_widget)
        self.btn_zoom_out.setIcon(get_vector_icon("minus", size=10, color="#b0b0b0"))
        self.btn_zoom_out.setIconSize(QSize(config.S(10), config.S(10)))
        self.btn_zoom_out.setToolTip(self.main_window.txt("tt_zoom_out", "Zoom Out") if self.main_window else "Zoom Out")
        self.btn_zoom_out.setStyleSheet(btn_style)
        self.btn_zoom_out.clicked.connect(self.zoom_out)
        self.btn_zoom_out.setFixedSize(config.S(22), config.S(18))

        fit_txt = self.main_window.txt("btn_zoom_fit", "Fit") if (self.main_window and hasattr(self.main_window, "txt")) else "Fit"
        self.btn_zoom_fit = QPushButton(fit_txt, self.zoom_ctrl_widget)
        self.btn_zoom_fit.setToolTip(self.main_window.txt("tt_zoom_fit", "Fit Timeline") if self.main_window else "Fit Timeline")
        self.btn_zoom_fit.setStyleSheet(btn_style)
        self.btn_zoom_fit.clicked.connect(self.zoom_fit)
        fit_font = config.make_font(config.UI_FONT_NAME, 8, bold=True)
        fit_w = max(config.S(28), QFontMetrics(fit_font).horizontalAdvance(fit_txt) + config.S(12))
        self.btn_zoom_fit.setFixedSize(fit_w, config.S(18))

        self.btn_zoom_in = QPushButton("", self.zoom_ctrl_widget)
        self.btn_zoom_in.setIcon(get_vector_icon("plus", size=10, color="#b0b0b0"))
        self.btn_zoom_in.setIconSize(QSize(config.S(10), config.S(10)))
        self.btn_zoom_in.setToolTip(self.main_window.txt("tt_zoom_in", "Zoom In (or Ctrl + Wheel)") if self.main_window else "Zoom In")
        self.btn_zoom_in.setStyleSheet(btn_style)
        self.btn_zoom_in.clicked.connect(self.zoom_in)
        self.btn_zoom_in.setFixedSize(config.S(22), config.S(18))

        zoom_layout.addWidget(self.btn_zoom_out)
        zoom_layout.addWidget(self.btn_zoom_fit)
        zoom_layout.addWidget(self.btn_zoom_in)

        # Widget styling & sizing
        self.setObjectName("WaveformTimelineWidget")
        self.setMinimumHeight(config.S(105))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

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

    def load_from_audio(
        self,
        audio_path: str,
        clip_name: Optional[str] = None,
        duration: Optional[float] = None,
        track_name: Optional[str] = None,
    ) -> None:
        """
        Loads waveform from audio file in background without blocking the UI.
        If the file has already been loaded, avoids duplicate processing.
        """
        if not audio_path or not os.path.isfile(audio_path):
            return

        effective_name = clip_name or track_name
        if effective_name:
            self._clip_name = effective_name
        if duration and duration > 0:
            self._duration = duration
        self._transcribed_until_s = None

        if self._audio_path == audio_path and self._peaks is not None and self._peaks.num_points > 0:
            return  # Already loaded

        self._audio_path = audio_path

        # Determine temp cache folder
        cache_dir = None
        if self.main_window and hasattr(self.main_window, "engine") and hasattr(self.main_window.engine, "os_doc"):
            cache_dir = self.main_window.engine.os_doc.get_temp_folder()

        ffmpeg_cmd = "ffmpeg"
        if self.main_window and hasattr(self.main_window, "engine"):
            ffmpeg_cmd = getattr(self.main_window.engine, "ffmpeg_cmd", "ffmpeg")

        # Safely detach any previous background worker without killing thread
        if self._worker is not None and self._worker.isRunning():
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

    def set_words_data(self, words_data: Optional[List[Dict[str, Any]]]) -> None:
        """
        Passes transcript words to calculate visual cut ranges (Solid vs Hatched).
        """
        if words_data is not self._words_data:
            self.clear_pending_locks()
        self._words_data = words_data or []
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.update()

    def set_show_word_bounds(self, enabled: bool) -> None:
        """Toggles drawing live word cut anchors and labels on zoomed waveform."""
        enabled = bool(enabled)
        if self._show_word_bounds != enabled:
            self._show_word_bounds = enabled
            self.update()

    def _recalculate_cut_ranges(self) -> None:
        """Extracts solid clip segments and cut ranges directly from engine calculation."""
        self._cut_ranges.clear()
        self._timeline_segments = []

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
        for op in surviving_ops:
            s_s = max(0.0, float(op.get('start_s', 0.0)))
            e_s = float(op.get('end_s', 0.0))
            if total_dur > 0:
                e_s = min(total_dur, e_s)
            if e_s <= s_s:
                continue
            op_type = (op.get('type') or 'normal').lower()
            col = get_segment_color(op_type)
            raw_segments.append({
                "start_s": s_s,
                "end_s": e_s,
                "type": op_type,
                "source_type": op_type,
                "is_cut": False,
                "color": col,
            })

        for op in cut_ops:
            s_s = max(0.0, float(op.get('start_s', 0.0)))
            e_s = float(op.get('end_s', 0.0))
            if total_dur > 0:
                e_s = min(total_dur, e_s)
            if e_s <= s_s:
                continue
            cut_type = str(op.get('cut_type', 'silence_cut')).lower()
            source_type = str(op.get('source_type') or cut_type.replace('_cut', '')).lower()
            col = get_segment_color(source_type)
            raw_segments.append({
                "start_s": s_s,
                "end_s": e_s,
                "type": cut_type,
                "source_type": source_type,
                "is_cut": True,
                "color": col,
            })
            self._cut_ranges.append((s_s, e_s, cut_type))

        raw_segments.sort(key=lambda s: s["start_s"])

        # Fill any gaps with 'normal' clips so the entire timeline has a solid continuous base
        cur_pos = 0.0
        filled = []
        for seg in raw_segments:
            if seg["start_s"] > cur_pos + 0.001:
                filled.append({
                    "start_s": cur_pos,
                    "end_s": seg["start_s"],
                    "type": "normal",
                    "is_cut": False,
                    "color": RESOLVE_CLIP_COLORS["normal"],
                })
            filled.append(seg)
            cur_pos = max(cur_pos, seg["end_s"])

        if total_dur > cur_pos + 0.001:
            filled.append({
                "start_s": cur_pos,
                "end_s": total_dur,
                "type": "normal",
                "is_cut": False,
                "color": RESOLVE_CLIP_COLORS["normal"],
            })

        self._timeline_segments = filled

    def set_playhead_time(self, seconds: float) -> None:
        """
        Updates the playhead position in seconds and requests an ultra-fast repaint.
        Called on playback tick (60 FPS) without rebuilding the waveform pixmap!
        """
        seconds = max(0.0, seconds)
        if self._duration > 0:
            seconds = min(self._duration, seconds)
        is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
        if is_transcribing and self._transcribed_until_s is not None:
            seconds = min(self._transcribed_until_s, seconds)

        if abs(self._playhead_time - seconds) > 0.001:
            self._playhead_time = seconds

            # Auto-scroll if keep centered is checked or playhead leaves viewport during playback
            if self._duration > 0 and self._zoom_level > 1.01:
                vis_dur = self.visible_duration()
                t0 = self._view_start_time
                t1 = t0 + vis_dur

                keep_centered = False
                if self.main_window and hasattr(self.main_window, 'audio_preview') and self.main_window.audio_preview:
                    keep_centered = getattr(self.main_window.audio_preview.tgl_centered, 'isChecked', lambda: False)()

                if keep_centered:
                    if seconds < t0 + vis_dur * 0.2 or seconds > t0 + vis_dur * 0.8:
                        self.scroll_to_time(seconds - vis_dur * 0.5)
                else:
                    if seconds > t1 or seconds < t0:
                        self.scroll_to_time(seconds - vis_dur * 0.1)

            self.update()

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
        self.clear_pending_locks()
        self._hover_handle = None
        self._active_drag = None
        self._padlock_hitboxes.clear()
        self._line_hitboxes.clear()
        self._peaks = None
        self._audio_path = None
        self._duration = 0.0
        self._playhead_time = 0.0
        self._words_data = None
        self._cut_ranges.clear()
        self._transcribed_until_s = None
        self._clips_layout = []
        self._zoom_level = 1.0
        self._view_start_time = 0.0
        self._sync_scrollbar()
        self._needs_pixmap_rebuild = True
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
        Sets zoom level and maintains relative cursor position in viewport.
        Allows zooming in so deeply that individual peaks/nodes can be seen (down to 0.2s visible).
        """
        if self._duration <= 0:
            self._zoom_level = 1.0
            self._view_start_time = 0.0
            self._sync_scrollbar()
            self._needs_pixmap_rebuild = True
            self.update()
            return

        max_zoom = max(1.0, self._duration / 0.2)
        new_zoom = max(1.0, min(max_zoom, zoom))

        old_vis_dur = self.visible_duration()
        new_vis_dur = max(0.2, self._duration / new_zoom)

        if center_time is None:
            center_time = self._playhead_time

        ratio = (center_time - self._view_start_time) / max(0.001, old_vis_dur)
        ratio = max(0.0, min(1.0, ratio))
        self._view_start_time = center_time - ratio * new_vis_dur

        max_start = max(0.0, self._duration - new_vis_dur)
        self._view_start_time = max(0.0, min(max_start, self._view_start_time))
        self._zoom_level = new_zoom

        self._sync_scrollbar()
        self._needs_pixmap_rebuild = True
        self.update()

    def zoom_in(self) -> None:
        self.set_zoom(self._zoom_level * 1.5, center_time=self._playhead_time)

    def zoom_out(self) -> None:
        self.set_zoom(self._zoom_level / 1.5, center_time=self._playhead_time)

    def zoom_fit(self) -> None:
        self.set_zoom(1.0, center_time=0.0)

    def scroll_to_time(self, t: float) -> None:
        vis_dur = self.visible_duration()
        max_start = max(0.0, self._duration - vis_dur)
        self._view_start_time = max(0.0, min(max_start, t))
        self._sync_scrollbar()
        self._needs_pixmap_rebuild = True
        self.update()

    def _sync_scrollbar(self) -> None:
        if not hasattr(self, 'scrollbar'):
            return
        vis_dur = self.visible_duration()
        max_start = max(0.0, self._duration - vis_dur)
        if max_start <= 0.001 or self._zoom_level <= 1.01:
            self.scrollbar.setEnabled(False)
            self.scrollbar.blockSignals(True)
            self.scrollbar.setRange(0, 0)
            self.scrollbar.setPageStep(1000)
            self.scrollbar.setValue(0)
            self.scrollbar.blockSignals(False)
            self.scrollbar.hide()
        else:
            self.scrollbar.setEnabled(True)
            self.scrollbar.show()
            page_ratio = min(1.0, vis_dur / max(0.001, self._duration))
            page_step = max(1, int(page_ratio * 1000))
            max_scroll = max(0, 1000 - page_step)
            self.scrollbar.blockSignals(True)
            self.scrollbar.setRange(0, max_scroll)
            self.scrollbar.setPageStep(page_step)
            val = int((self._view_start_time / max_start) * max_scroll) if max_start > 0 else 0
            self.scrollbar.setValue(max(0, min(max_scroll, val)))
            self.scrollbar.blockSignals(False)

    def _on_scrollbar_changed(self, value: int) -> None:
        vis_dur = self.visible_duration()
        max_start = max(0.0, self._duration - vis_dur)
        max_scroll = self.scrollbar.maximum()
        if max_start > 0 and max_scroll > 0:
            pct = max(0.0, min(1.0, value / float(max_scroll)))
            self._view_start_time = pct * max_start
            self._needs_pixmap_rebuild = True
            self.update()

    # -------------------------------------------------------------------------
    # Worker callbacks
    # -------------------------------------------------------------------------

    def _on_peaks_ready(self, peaks: WaveformPeaks, audio_path: str) -> None:
        if self._audio_path == audio_path:
            self._peaks = peaks
            self._duration = peaks.duration
            self._recalculate_cut_ranges()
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

    def _get_clip_rect(self) -> QRectF:
        """Calculates the Fairlight clip ribbon rectangle inside the widget taking ~70% of widget height."""
        m_x = float(config.S(8))
        h = float(self.height())
        sb_h = float(config.S(7)) if (hasattr(self, 'scrollbar') and self.scrollbar.isVisible()) else 0.0

        usable_h = max(20.0, h - sb_h)
        # Bounded to 70% of available height with balanced top/bottom margin
        clip_h = round(usable_h * 0.70)
        clip_y = round((usable_h - clip_h) / 2.0)

        available_w = max(10.0, float(self.width()) - 2.0 * m_x)
        return QRectF(m_x, clip_y, available_w, clip_h)

    def _rebuild_waveform_pixmap(self) -> None:
        """
        Pre-renders the Fairlight clip background, waveform geometry, cut hatching,
        and bottom clip badge into a QPixmap.
        Executes only on resize or data changes, keeping paintEvent < 0.2ms!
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

        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()
        radius = float(config.S(4))

        # 1. Dark timeline track lane background
        bg_container = QRectF(0, 0, w, h)
        painter.fillRect(bg_container, QColor("#151515"))

        # Subtle timeline track boundary separator lines top and bottom
        track_pen = QPen(QColor("#242424"), 1.0)
        painter.setPen(track_pen)
        painter.drawLine(QPointF(0, ry - float(config.S(3))), QPointF(w, ry - float(config.S(3))))
        painter.drawLine(QPointF(0, ry + rh + float(config.S(3))), QPointF(w, ry + rh + float(config.S(3))))

        # 2. Fairlight Audio Clip Ribbon
        clip_path = QPainterPath()
        clip_path.addRoundedRect(clip_rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        vis_dur = self.visible_duration()
        t_start = self._view_start_time
        t_end = t_start + vis_dur

        # 3. Draw Solid Timeline Segments (DaVinci Resolve Style Solid Colors)
        segments = self._timeline_segments
        if not segments:
            # Default normal Fairlight clip
            painter.fillRect(clip_rect, RESOLVE_CLIP_COLORS["normal"])
        else:
            for seg in segments:
                if seg["end_s"] <= t_start or seg["start_s"] >= t_end:
                    continue
                s0 = max(t_start, seg["start_s"])
                s1 = min(t_end, seg["end_s"])
                x0 = rx + ((s0 - t_start) / vis_dur) * rw
                x1 = rx + ((s1 - t_start) / vis_dur) * rw
                seg_w = max(1.0, x1 - x0)
                seg_rect = QRectF(x0, ry, seg_w, rh)

                if seg["is_cut"]:
                    # Cut elements: clean, matte disabled charcoal grey (matches DaVinci Resolve disabled clips)
                    painter.fillRect(seg_rect, QColor(36, 38, 42))
                    # Subtle dark seam borders
                    painter.setPen(QPen(QColor(24, 25, 28), 1.0))
                    painter.drawLine(QPointF(x0, ry), QPointF(x1, ry))
                    painter.drawLine(QPointF(x0, ry + rh), QPointF(x1, ry + rh))
                else:
                    # Base clip color
                    painter.fillRect(seg_rect, seg["color"])
                    # Subtle top highlight
                    painter.setPen(QPen(seg["color"].lighter(112), 1.0))
                    painter.drawLine(QPointF(x0, ry), QPointF(x1, ry))
                    # Subtle bottom shadow
                    painter.setPen(QPen(seg["color"].darker(118), 1.0))
                    painter.drawLine(QPointF(x0, ry + rh), QPointF(x1, ry + rh))

        # 4. Subtle horizontal audio midline (0dB baseline)
        mid_y = ry + rh / 2.0
        # Scaled to 0.60 for natural breathing room above and below waveform
        half_h = (rh / 2.0) * 0.60

        midline_pen = QPen(QColor(22, 54, 38, 140), 1.0, Qt.SolidLine)
        painter.setPen(midline_pen)
        painter.drawLine(QPointF(rx, mid_y), QPointF(rx + rw, mid_y))

        # 5. Draw Waveform Silhouette (Continuous, interpolated silhouette matching DaVinci Resolve)
        if self._peaks is not None and self._peaks.num_points > 0 and self._duration > 0:
            num_cols = max(1, int(rw))
            pts_per_sec = float(self._peaks.points_per_second)
            total_pts = self._peaks.num_points
            peaks_max = self._peaks.peaks_max
            peaks_min = self._peaks.peaks_min

            def scale_amp(v: float) -> float:
                if abs(v) < 1e-4:
                    return 0.0
                return float(np.sign(v) * (abs(v) ** 0.65))

            top_pts = []
            bot_pts = []

            dt_per_pixel = vis_dur / float(num_cols)
            is_zoomed_in = (dt_per_pixel * pts_per_sec) < 1.5

            for col in range(num_cols):
                t_mid = t_start + (col + 0.5) * dt_per_pixel
                x_val = rx + col + 0.5

                if is_zoomed_in:
                    # Continuous linear interpolation between peak samples eliminates blocky steps
                    exact_idx = t_mid * pts_per_sec
                    idx0 = max(0, min(total_pts - 1, int(exact_idx)))
                    idx1 = min(total_pts - 1, idx0 + 1)
                    frac = exact_idx - idx0

                    v_max = (1.0 - frac) * float(peaks_max[idx0]) + frac * float(peaks_max[idx1])
                    v_min = (1.0 - frac) * float(peaks_min[idx0]) + frac * float(peaks_min[idx1])
                else:
                    t0 = t_start + col * dt_per_pixel
                    t1 = t0 + dt_per_pixel
                    p_min, p_max, _, _ = self._peaks.get_visible_peaks(t0, t1)
                    if len(p_max) > 0:
                        v_max = float(np.max(p_max))
                        v_min = float(np.min(p_min))
                    else:
                        v_max = 0.0
                        v_min = 0.0

                if abs(v_max) < 0.002 and abs(v_min) < 0.002:
                    s_max = 0.003
                    s_min = -0.003
                else:
                    s_max = scale_amp(v_max)
                    s_min = scale_amp(v_min)

                y_top = mid_y - (s_max * half_h)
                y_bot = mid_y - (s_min * half_h)

                if y_bot - y_top < 1.0:
                    y_top = mid_y - 0.5
                    y_bot = mid_y + 0.5

                top_pts.append(QPointF(x_val, y_top))
                bot_pts.append(QPointF(x_val, y_bot))

            if top_pts:
                wf_poly = QPolygonF()
                for pt in top_pts:
                    wf_poly.append(pt)
                for pt in reversed(bot_pts):
                    wf_poly.append(pt)

                # Solid filled continuous silhouette in crisp off-white / pale mint (#f0fcf6)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor("#f0fcf6")))
                painter.drawPolygon(wf_poly)

                # Clean razor center trace across silence/quiet portions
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

            for seg in segments:
                if not seg["is_cut"]:
                    continue
                if seg["end_s"] <= t_start or seg["start_s"] >= t_end:
                    continue
                s0 = max(t_start, seg["start_s"])
                s1 = min(t_end, seg["end_s"])
                x0 = rx + ((s0 - t_start) / vis_dur) * rw
                x1 = rx + ((s1 - t_start) / vis_dur) * rw
                seg_w = max(1.0, x1 - x0)
                seg_rect = QRectF(x0, ry, seg_w, rh)

                painter.save()
                painter.setClipRect(seg_rect)

                # 1. Mute the white waveform over the cut segment into dark slate grey (#50545c)
                painter.fillRect(seg_rect, QColor(36, 38, 42, 190))

                # 2. Progressive Zoom-Based Anti-Moiré Hatching:
                # Fully invisible when zoomed out, smoothly transitions to subtle lines on zoom
                if hatch_alpha > 5:
                    hatch_pen = QPen(QColor(68, 72, 80, hatch_alpha), 1.0, Qt.SolidLine, Qt.FlatCap)
                    painter.setPen(hatch_pen)
                    step = float(config.S(10.0))

                    start_diag = x0 - rh
                    end_diag = x1 + rh
                    cur_x = start_diag - (start_diag % step)
                    while cur_x < end_diag:
                        painter.drawLine(QPointF(cur_x, ry + rh), QPointF(cur_x + rh, ry))
                        cur_x += step

                # 3. Clean divider seams at cut start/end in #36383e
                painter.setPen(QPen(QColor(48, 50, 56, 220), 1.0))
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
            clip_label = self._clip_name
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
        sb_h = config.S(7)
        m_x = config.S(8)
        if hasattr(self, 'scrollbar'):
            self.scrollbar.setGeometry(
                m_x,
                self.height() - sb_h - config.S(3),
                max(10, self.width() - 2 * m_x),
                sb_h,
            )
            self._sync_scrollbar()
        if hasattr(self, 'zoom_ctrl_widget'):
            ctrl_w = config.S(80)
            ctrl_h = config.S(18)
            self.zoom_ctrl_widget.setGeometry(
                self.width() - ctrl_w - config.S(12),
                config.S(2),
                ctrl_w,
                ctrl_h,
            )
        self._needs_pixmap_rebuild = True

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if abs(delta) < 1:
            delta = event.angleDelta().x()
        if delta == 0 or self._duration <= 0:
            return

        clip_rect = self._get_clip_rect()
        pos_x = event.position().x()

        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            # Zoom centered at cursor position
            rx = clip_rect.x()
            rw = clip_rect.width()
            vis_dur = self.visible_duration()
            cursor_ratio = max(0.0, min(1.0, (pos_x - rx) / max(1.0, rw)))
            t_cursor = self._view_start_time + cursor_ratio * vis_dur

            factor = 1.3 if delta > 0 else (1.0 / 1.3)
            self.set_zoom(self._zoom_level * factor, center_time=t_cursor)
        else:
            # Horizontal Pan
            vis_dur = self.visible_duration()
            pan_s = (vis_dur * 0.15) * (-1 if delta > 0 else 1)
            self.scroll_to_time(self._view_start_time + pan_s)

    def paintEvent(self, event) -> None:
        if self._needs_pixmap_rebuild or self._waveform_pixmap is None:
            self._rebuild_waveform_pixmap()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        # 1. Blit pre-rendered waveform pixmap (ultra-fast, ~0.05ms)
        if self._waveform_pixmap is not None:
            painter.drawPixmap(0, 0, self._waveform_pixmap)

        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()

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
                    # Inactive greyout wash over untranscribed territory
                    painter.fillRect(QRectF(untrans_left, ry, untrans_w, rh), QColor(22, 22, 26, 215))

                # Sleek, subtle solid boundary line at the live transcription front
                if rx <= prog_x <= rx + rw:
                    pen_trans = QPen(QColor(65, 65, 75, 230), float(config.S(1.5)), Qt.SolidLine)
                    painter.setPen(pen_trans)
                    painter.drawLine(QPointF(prog_x, ry), QPointF(prog_x, ry + rh))

        # 1.6 Live Interactive Word Boundaries + Padlocks (Zoomed View)
        self._paint_word_boundaries(painter, clip_rect)

        # 2. Draw DaVinci Resolve Style Playhead (downward pentagon chevron head + vertical hairline)
        if self._duration > 0:
            vis_dur = self.visible_duration()
            t_start = self._view_start_time
            t_end = t_start + vis_dur

            if t_start <= self._playhead_time <= t_end:
                pct = (self._playhead_time - t_start) / vis_dur
                playhead_x = rx + (pct * rw)

                # Playhead geometry (DaVinci Resolve vector shape)
                hw = float(config.S(5.5))        # Half width of top bar
                stem_h = float(config.S(5.0))    # Height of vertical side edges
                head_h = float(config.S(12.0))   # Total height to downward tip

                head_poly = QPolygonF([
                    QPointF(playhead_x - hw, ry),
                    QPointF(playhead_x + hw, ry),
                    QPointF(playhead_x + hw, ry + stem_h),
                    QPointF(playhead_x, ry + head_h),
                    QPointF(playhead_x - hw, ry + stem_h),
                ])

                # Vertical hairline extending from tip down to bottom of clip
                line_pen = QPen(QColor("#ff3824"), config.S(1.5))
                painter.setPen(line_pen)
                painter.drawLine(QPointF(playhead_x, ry + head_h), QPointF(playhead_x, ry + rh))

                # Draw solid Resolve playhead head
                painter.setPen(QPen(QColor("#a82315"), config.S(0.8)))
                painter.setBrush(QBrush(QColor("#ff3824")))
                painter.drawPolygon(head_poly)

            # Optional scrubbing or active boundary drag time tooltip
            if self._active_drag is not None or self._is_scrubbing or self._hover_x is not None:
                if self._active_drag is not None:
                    hover_t = float(self._active_drag["handle"].get("time", self._playhead_time))
                    hm, hs = divmod(int(hover_t), 60)
                    hms3 = int(round((hover_t - int(hover_t)) * 1000.0)) % 1000
                    tc_str = f"{hm:02d}:{hs:02d}.{hms3:03d}"
                    tip_border = QColor("#5ce192")
                else:
                    hover_t = self._playhead_time if self._is_scrubbing else (
                        max(0.0, min(self._duration, t_start + ((self._hover_x - rx) / rw) * vis_dur))
                        if self._hover_x is not None else self._playhead_time
                    )
                    hm, hs = divmod(int(hover_t), 60)
                    hms = int((hover_t - int(hover_t)) * 100)
                    tc_str = f"{hm:02d}:{hs:02d}.{hms:02d}"
                    tip_border = QColor("#ff3b30")

                tc_font = config.make_font("JetBrains Mono", 7.5)
                if not tc_font.exactMatch():
                    tc_font = config.make_font("Consolas", 7.5)
                painter.setFont(tc_font)
                fm = painter.fontMetrics()
                box_w = fm.horizontalAdvance(tc_str) + config.S(8)
                box_h = fm.height() + config.S(2)

                tip_pct = (hover_t - t_start) / vis_dur
                tip_center_x = rx + (tip_pct * rw)
                tip_x = max(rx, min(rx + rw - box_w, tip_center_x - box_w / 2.0))
                tip_y = max(ry + 2, ry + rh - box_h - float(config.S(4)))
                tip_rect = QRectF(tip_x, tip_y, box_w, box_h)

                tip_path = QPainterPath()
                tip_path.addRoundedRect(tip_rect, config.S(3), config.S(3))
                painter.fillPath(tip_path, QColor(0, 0, 0, 215))
                painter.setPen(QPen(tip_border, 1.0))
                painter.drawPath(tip_path)

                painter.setPen(QColor("#ffffff"))
                painter.drawText(tip_rect, Qt.AlignCenter, tc_str)

    # -------------------------------------------------------------------------
    # Interactive Word Boundaries & Padlock Locking API
    # -------------------------------------------------------------------------

    _TIMING_UNDO_KEYS = (
        "start", "end", "anchor_start", "seg_start", "seg_end",
        "manual_locked_start", "manual_locked_end", "manual_time_edited",
    )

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

    def _capture_timing_undo(self, targets: List[Tuple[Dict[str, Any], str]]) -> Dict[Any, Dict[str, Any]]:
        snap: Dict[Any, Dict[str, Any]] = {}
        for tw, _ in targets:
            wid = tw.get("id")
            if wid is None or wid in snap:
                continue
            snap[wid] = {k: tw.get(k) for k in self._TIMING_UNDO_KEYS if k in tw}
        return snap

    def _push_timing_undo(self, pre_snap: Dict[Any, Dict[str, Any]]) -> None:
        if not pre_snap:
            return
        if self.main_window and hasattr(self.main_window, "undo_manager") and self.main_window.undo_manager:
            self.main_window.undo_manager.push({
                "type": "timing",
                "changes": pre_snap,
            })

    def _collect_word_handles(self, vis_dur: float, t_start: float, t_end: float, rx: float, rw: float) -> List[Dict[str, Any]]:
        """Builds interactive word start, coupled-seam, and pause/trailing end handles."""
        if not self._show_word_bounds or not self._words_data or self._duration <= 0 or vis_dur > 28.0:
            return []

        real_words = [
            w for w in self._words_data
            if isinstance(w, dict)
            and w.get("type") != "silence"
            and (str(w.get("text", "")).strip() or float(w.get("end", 0.0)) > float(w.get("start", 0.0)))
        ]
        if not real_words:
            return []

        prefs_live: Dict[str, Any] = {}
        if self.main_window and hasattr(self.main_window, "engine") and self.main_window.engine:
            try:
                prefs_live = self.main_window.engine.load_preferences() or {}
            except Exception:
                prefs_live = {}
        default_off = float(prefs_live.get("offset", 0.133))
        if real_words[0].get("meta_asr_version") == 2:
            default_off = 0.0

        handles: List[Dict[str, Any]] = []
        n_words = len(real_words)

        for idx, w in enumerate(real_words):
            prev_w = real_words[idx - 1] if idx > 0 else None
            next_w = real_words[idx + 1] if idx + 1 < n_words else None

            raw_s = float(w.get("start", 0.0))
            raw_e = float(w.get("end", raw_s + 0.05))
            is_exact_s = bool(w.get("manual_locked_start") or w.get("manual_time_edited"))
            disp_s = raw_s if is_exact_s else float(w.get("anchor_start", raw_s + default_off))

            is_coupled = (
                prev_w is not None
                and float(prev_w.get("start", 0.0)) <= raw_s
                and abs(raw_s - float(prev_w.get("end", 0.0))) <= self._COUPLED_GAP_S
            )

            if is_coupled and prev_w is not None:
                min_t = float(prev_w.get("start", 0.0)) + self._MIN_WORD_DUR_S
                max_t = raw_e - self._MIN_WORD_DUR_S
                if max_t < min_t:
                    mid = 0.5 * (min_t + max_t)
                    min_t = max_t = mid
                targets: List[Tuple[Dict[str, Any], str]] = [(prev_w, "end"), (w, "start")]
                is_locked = bool(w.get("manual_locked_start") or prev_w.get("manual_locked_end"))
                is_grace = (
                    (id(w), "start") in self._pending_lock_edges
                    or (id(prev_w), "end") in self._pending_lock_edges
                )
                kind = "seam"
            else:
                min_t = float(prev_w.get("end", 0.0)) if prev_w is not None else 0.0
                max_t = raw_e - self._MIN_WORD_DUR_S
                if max_t < min_t:
                    min_t = max_t = min(raw_s, raw_e)
                targets = [(w, "start")]
                is_locked = bool(w.get("manual_locked_start"))
                is_grace = (id(w), "start") in self._pending_lock_edges
                kind = "start"

            x_s = rx + ((disp_s - t_start) / vis_dur) * rw
            next_start_s = float(next_w.get("anchor_start", float(next_w.get("start", raw_e)) + default_off)) if next_w else raw_e
            handles.append({
                "id": f"{idx}:start",
                "idx": idx,
                "kind": kind,
                "time": disp_s,
                "x": x_s,
                "min_t": min_t,
                "max_t": max_t,
                "targets": targets,
                "is_locked": is_locked,
                "is_grace": is_grace,
                "label": str(w.get("text", "")).strip(),
                "next_anchor_s": next_start_s if next_w is not None else None,
            })

            has_end_handle = (
                next_w is None
                or abs(float(next_w.get("start", 0.0)) - raw_e) > self._COUPLED_GAP_S
            )
            if has_end_handle:
                end_min = raw_s + self._MIN_WORD_DUR_S
                end_cap = self._duration if self._duration > 0 else (raw_e + 30.0)
                end_max = float(next_w.get("start", end_cap)) if next_w is not None else end_cap
                if end_max < end_min:
                    end_min = end_max = max(raw_s, raw_e)
                x_e = rx + ((raw_e - t_start) / vis_dur) * rw
                handles.append({
                    "id": f"{idx}:end",
                    "idx": idx,
                    "kind": "end",
                    "time": raw_e,
                    "x": x_e,
                    "min_t": end_min,
                    "max_t": end_max,
                    "targets": [(w, "end")],
                    "is_locked": bool(w.get("manual_locked_end")),
                    "is_grace": (id(w), "end") in self._pending_lock_edges,
                    "label": "",
                    "next_anchor_s": None,
                })

        return handles

    def _apply_handle_time(self, handle: Dict[str, Any], target_time_s: float, arm_grace: bool = True) -> float:
        """Applies clamped boundary edit to target word(s) and refreshes timeline cuts."""
        clamped = round(max(float(handle["min_t"]), min(float(handle["max_t"]), float(target_time_s))), 4)
        for target_w, edge in handle["targets"]:
            if edge == "start":
                target_w["start"] = clamped
                target_w["anchor_start"] = clamped
                if arm_grace and not target_w.get("manual_locked_start"):
                    self._pending_lock_edges[(id(target_w), "start")] = (target_w, "start")
            else:
                target_w["end"] = clamped
                if arm_grace and not target_w.get("manual_locked_end"):
                    self._pending_lock_edges[(id(target_w), "end")] = (target_w, "end")
            target_w["manual_time_edited"] = True

        handle["time"] = clamped
        if arm_grace and self._pending_lock_edges:
            self._auto_lock_timer.start()

        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self.word_timing_changed.emit()
        self.update()
        return clamped

    def _toggle_padlock_handle(self, handle: Dict[str, Any]) -> None:
        """Unlocks a locked boundary or immediately locks a grace-period boundary."""
        pre_snap = self._capture_timing_undo(handle["targets"])
        is_grace = bool(handle.get("is_grace"))
        is_locked = bool(handle.get("is_locked"))

        if is_grace and not is_locked:
            # Lock immediately instead of waiting remaining 3s grace
            for target_w, edge in handle["targets"]:
                self._pending_lock_edges.pop((id(target_w), edge), None)
                if edge == "start":
                    target_w["manual_locked_start"] = True
                else:
                    target_w["manual_locked_end"] = True
                target_w["manual_time_edited"] = True
            if not self._pending_lock_edges:
                self._auto_lock_timer.stop()
        elif is_locked:
            # Explicit unlock releases lock & removes manual_time_edited if no locked edge remains
            for target_w, edge in handle["targets"]:
                self._pending_lock_edges.pop((id(target_w), edge), None)
                if edge == "start":
                    target_w["manual_locked_start"] = False
                else:
                    target_w["manual_locked_end"] = False
                if not target_w.get("manual_locked_start") and not target_w.get("manual_locked_end"):
                    target_w["manual_time_edited"] = False
            if not self._pending_lock_edges:
                self._auto_lock_timer.stop()

        self._push_timing_undo(pre_snap)
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self._schedule_autosave()
        self.update()

    def get_word_boundary_handles(self) -> List[Dict[str, Any]]:
        """Returns active interactive word boundary handles for the visible timeline viewport."""
        clip_rect = self._get_clip_rect()
        rw = max(1.0, clip_rect.width())
        vis_dur = self.visible_duration()
        t_start = self._view_start_time
        t_end = t_start + vis_dur
        return self._collect_word_handles(vis_dur, t_start, t_end, clip_rect.x(), rw)

    def drag_boundary_to_time(self, handle_id: str, target_time_s: float) -> bool:
        """Moves a word boundary handle to target_time_s (clamped >= 20ms) and arms 3s auto-lock."""
        handles = self.get_word_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None:
            return False
        pre_snap = self._capture_timing_undo(match["targets"])
        new_t = self._apply_handle_time(match, target_time_s, arm_grace=True)
        if pre_snap:
            self._push_timing_undo(pre_snap)
        self._schedule_autosave()
        return abs(new_t - float(match["min_t"])) >= -1e-6

    def click_padlock(self, handle_id: str) -> bool:
        """Toggles lock state on a boundary handle's padlock."""
        handles = self.get_word_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None or (not match.get("is_locked") and not match.get("is_grace")):
            return False
        self._toggle_padlock_handle(match)
        return True

    def _boundary_tooltip(self, handle: Dict[str, Any], is_padlock: bool = False) -> str:
        mw = self.main_window
        if handle.get("is_locked"):
            return (
                mw.txt("tt_word_bound_locked", "Locked boundary (click padlock to unlock)")
                if (mw and hasattr(mw, "txt"))
                else "Locked boundary (click padlock to unlock)"
            )
        if handle.get("is_grace"):
            return (
                mw.txt("tt_word_bound_grace", "Auto-locking in 3s (click padlock to lock now)")
                if (mw and hasattr(mw, "txt"))
                else "Auto-locking in 3s (click padlock to lock now)"
            )
        return (
            mw.txt("tt_word_bound_drag", "Drag horizontally to adjust word boundary")
            if (mw and hasattr(mw, "txt"))
            else "Drag horizontally to adjust word boundary"
        )

    def _paint_word_boundaries(self, painter: QPainter, clip_rect: QRectF) -> None:
        """Draws cool pearl-white word bounds, emerald hover/drag states, and amber padlocks."""
        self._padlock_hitboxes.clear()
        self._line_hitboxes.clear()

        if self._duration <= 0 or not self._show_word_bounds or not self._words_data:
            return

        vis_dur = self.visible_duration()
        if vis_dur > 28.0:
            return

        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()
        t_start = self._view_start_time
        t_end = t_start + vis_dur

        handles = self._collect_word_handles(vis_dur, t_start, t_end, rx, rw)
        if not handles:
            return

        painter.save()
        painter.setClipRect(clip_rect)

        w_font = config.make_font(config.UI_FONT_NAME, 7.5, bold=True)
        painter.setFont(w_font)
        w_fm = painter.fontMetrics()
        pill_h = float(w_fm.height() + config.S(2))
        last_label_right_x = -1e9

        active_id = self._active_drag["handle"]["id"] if self._active_drag else None
        hover_id = self._hover_handle["handle"]["id"] if self._hover_handle else None
        hover_kind = self._hover_handle.get("kind") if self._hover_handle else None

        badge_sz = float(config.S(14))
        last_badge_x = -1e9
        badge_row = 0

        for h in handles:
            hx = float(h["x"])
            if hx < rx - float(config.S(24)) or hx > rx + rw + float(config.S(24)):
                continue

            is_dragging = (active_id == h["id"])
            is_hovered_line = (hover_id == h["id"] and hover_kind == "line")
            is_hovered_lock = (hover_id == h["id"] and hover_kind == "padlock")
            is_locked = bool(h["is_locked"])
            is_grace = bool(h["is_grace"])
            is_end = (h["kind"] == "end")

            if rx - 2.0 <= hx <= rx + rw + 2.0:
                self._line_hitboxes.append((hx, h))

            # Color harmony: pearl white default, emerald active/hover, warm amber locked/grace
            if is_dragging or is_hovered_line:
                line_col = QColor(92, 225, 146, 245)      # BadWords Emerald #5ce192
                line_w = max(1.8, float(config.S(1.8)))
                line_style = Qt.SolidLine
                pill_text_col = QColor("#e9fff2")
                pill_border_col = QColor("#5ce192")
            elif is_locked or is_grace:
                line_col = QColor(245, 176, 65, 225)      # Warm Amber #f5b041
                line_w = max(1.3, float(config.S(1.35)))
                line_style = Qt.DashLine if is_end else Qt.SolidLine
                pill_text_col = QColor("#ffe3a8")
                pill_border_col = QColor(245, 176, 65, 165)
            elif is_end:
                line_col = QColor(200, 215, 228, 130)     # Soft Cool Silver (trailing/pause ends)
                line_w = max(1.0, float(config.S(1.0)))
                line_style = Qt.DashLine
                pill_text_col = QColor(232, 240, 246, 220)
                pill_border_col = None
            else:
                line_col = QColor(232, 240, 246, 175)     # Cool Pearl White #e8f0f6
                line_w = max(1.0, float(config.S(1.1)))
                line_style = Qt.SolidLine
                pill_text_col = QColor(232, 240, 246, 235)
                pill_border_col = None

            if not (rx <= hx <= rx + rw):
                continue

            if is_dragging or is_hovered_line:
                painter.fillRect(QRectF(hx - 2.5, ry, 5.0, rh), QColor(92, 225, 146, 38))

            painter.setPen(QPen(line_col, line_w, line_style))
            painter.drawLine(QPointF(hx, ry), QPointF(hx, ry + rh))

            # Word label pill at top-right of start/seam lines
            lbl_txt = h.get("label", "")
            if lbl_txt and hx >= last_label_right_x + float(config.S(3)):
                next_x = rx + rw
                if h.get("next_anchor_s") is not None:
                    next_x = rx + ((float(h["next_anchor_s"]) - t_start) / vis_dur) * rw
                avail_w = min(float(config.S(95)), next_x - hx - float(config.S(3)))
                if avail_w >= float(config.S(20)):
                    elided = w_fm.elidedText(lbl_txt, Qt.ElideRight, int(avail_w - config.S(4)))
                    tw = float(w_fm.horizontalAdvance(elided) + config.S(6))
                    pill_rect = QRectF(hx + 1.5, ry + 2.0, tw, pill_h)
                    painter.fillRect(pill_rect, QColor(14, 16, 20, 195))
                    if pill_border_col is not None:
                        painter.setPen(QPen(pill_border_col, 1.0))
                        painter.drawRect(pill_rect)
                    painter.setPen(pill_text_col)
                    painter.drawText(pill_rect, Qt.AlignCenter, elided)
                    last_label_right_x = hx + 1.5 + tw

            # Clickable padlock badge for locked or 3s grace-period boundaries
            if is_locked or is_grace:
                if abs(hx - last_badge_x) < badge_sz + float(config.S(3)):
                    badge_row = 1 - badge_row
                else:
                    badge_row = 0
                last_badge_x = hx

                bx = max(rx + 2.0, min(rx + rw - badge_sz - 2.0, hx - badge_sz / 2.0))
                by = ry + pill_h + float(config.S(4)) + badge_row * (badge_sz + float(config.S(2)))
                if by + badge_sz <= ry + rh - 2.0:
                    badge_rect = QRectF(bx, by, badge_sz, badge_sz)
                    badge_path = QPainterPath()
                    badge_path.addRoundedRect(badge_rect, config.S(3), config.S(3))
                    painter.fillPath(badge_path, QColor(14, 16, 20, 232))
                    b_col = QColor("#5ce192") if is_hovered_lock else QColor("#f5b041")
                    painter.setPen(QPen(b_col, 1.1 if is_hovered_lock else 0.9))
                    painter.drawPath(badge_path)

                    icon_name = "lock_open" if (is_grace and not is_locked) else "lock_closed"
                    ico_px = max(8, int(round(config.S(10))))
                    pm = get_vector_pixmap(icon_name, size=ico_px, color=b_col.name())
                    ix = bx + (badge_sz - ico_px) / 2.0
                    iy = by + (badge_sz - ico_px) / 2.0
                    painter.drawPixmap(QPointF(ix, iy), pm)

                    hit_pad = float(config.S(2))
                    self._padlock_hitboxes.append((
                        badge_rect.adjusted(-hit_pad, -hit_pad, hit_pad, hit_pad),
                        h,
                    ))

        painter.restore()

    def _hit_test_boundary(self, pos: QPointF) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Returns ('padlock'|'line', handle) if cursor hits a padlock badge or boundary line."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None

        for rect, handle in self._padlock_hitboxes:
            if rect.contains(pos):
                return ("padlock", handle)

        # Keep playhead chevron draggable when cursor is directly on top of the head
        if self._duration > 0:
            vis_dur = self.visible_duration()
            t_start = self._view_start_time
            if t_start <= self._playhead_time <= t_start + vis_dur:
                playhead_x = clip_rect.x() + ((self._playhead_time - t_start) / vis_dur) * clip_rect.width()
                if pos.y() <= clip_rect.y() + float(config.S(16)) and abs(pos.x() - playhead_x) <= float(config.S(7)):
                    return None

        best_dist = float(config.S(6))
        best_handle: Optional[Dict[str, Any]] = None
        for hx, handle in self._line_hitboxes:
            dist = abs(pos.x() - hx)
            if dist <= best_dist:
                best_dist = dist
                best_handle = handle
        if best_handle is not None:
            return ("line", best_handle)
        return None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            clip_rect = self._get_clip_rect()
            if clip_rect.contains(event.position()) and self._duration > 0:
                is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
                if not is_transcribing:
                    hit = self._hit_test_boundary(event.position())
                    if hit is not None:
                        kind, handle = hit
                        if kind == "padlock":
                            self._toggle_padlock_handle(handle)
                            event.accept()
                            return
                        if kind == "line":
                            pre_snap = self._capture_timing_undo(handle["targets"])
                            self._active_drag = {
                                "handle": handle,
                                "pre_undo": pre_snap,
                                "moved": False,
                                "press_x": event.position().x(),
                            }
                            self.setCursor(Qt.SplitHCursor)
                            event.accept()
                            return

                self._is_scrubbing = True
                self.scrub_started.emit()
                is_jump = bool(event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))
                self._update_from_mouse_x(event.position().x(), sync_resolve=is_jump)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        pos_x = pos.x()
        clip_rect = self._get_clip_rect()

        if self._active_drag is not None and self._duration > 0:
            rw = max(1.0, clip_rect.width())
            vis_dur = self.visible_duration()
            target_t = self._view_start_time + ((pos_x - clip_rect.x()) / rw) * vis_dur
            if abs(pos_x - self._active_drag["press_x"]) >= 1.0:
                self._active_drag["moved"] = True
            self._apply_handle_time(self._active_drag["handle"], target_t, arm_grace=True)
            self._hover_x = pos_x
            self.setCursor(Qt.SplitHCursor)
            return

        if self._is_scrubbing and self._duration > 0:
            self._hover_x = pos_x
            self._update_from_mouse_x(pos_x, sync_resolve=False)
            return

        if clip_rect.contains(pos):
            self._hover_x = pos_x
            is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
            hit = None if is_transcribing else self._hit_test_boundary(pos)
            if hit is not None:
                hkind, handle = hit
                self._hover_handle = {"kind": hkind, "handle": handle}
                self.setCursor(Qt.PointingHandCursor if hkind == "padlock" else Qt.SplitHCursor)
                QToolTip.showText(event.globalPosition().toPoint(), self._boundary_tooltip(handle, hkind == "padlock"), self)
            else:
                if self._hover_handle is not None:
                    self._hover_handle = None
                    QToolTip.hideText()
                self.setCursor(Qt.PointingHandCursor)
            self.update()
        else:
            changed = (self._hover_x is not None) or (self._hover_handle is not None)
            self._hover_x = None
            if self._hover_handle is not None:
                self._hover_handle = None
                QToolTip.hideText()
            self.setCursor(Qt.PointingHandCursor)
            if changed:
                self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._active_drag is not None:
            drag = self._active_drag
            self._active_drag = None
            if drag.get("moved"):
                self._push_timing_undo(drag.get("pre_undo") or {})
                if self._pending_lock_edges:
                    self._auto_lock_timer.start()
                self._schedule_autosave()
            hit = self._hit_test_boundary(event.position())
            self.setCursor(Qt.SplitHCursor if (hit and hit[0] == "line") else Qt.PointingHandCursor)
            self.update()
            event.accept()
            return

        if event.button() == Qt.LeftButton and self._is_scrubbing:
            self._is_scrubbing = False
            self.scrub_finished.emit()
            if self._duration > 0:
                is_jump = bool(event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))
                self._update_from_mouse_x(event.position().x(), sync_resolve=is_jump)
            clip_rect = self._get_clip_rect()
            if not clip_rect.contains(event.position()):
                self._hover_x = None
            self.update()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        if not self._is_scrubbing and self._active_drag is None:
            changed = (self._hover_x is not None) or (self._hover_handle is not None)
            self._hover_x = None
            self._hover_handle = None
            self.setCursor(Qt.PointingHandCursor)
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

        # Local immediate seek (60 FPS playback / video frame update)
        self.seek_requested.emit(target_t, sync_resolve)

        # DaVinci Resolve seek: ONLY when explicit shortcut (Ctrl + click) was triggered!
        if sync_resolve and self.main_window and hasattr(self.main_window, "_jump_playhead"):
            self.main_window._jump_playhead(target_t)

