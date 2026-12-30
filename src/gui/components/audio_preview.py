#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: audio_preview.py
ROLE: GUI Component (Orchestration Facade)
DESCRIPTION:
Unified Media Preview & Playback Dock for BadWords v4.x.
Integrates:
- Control Bar (Timecode, Playhead centering, Playback controls, Speed, Volume 0-150%, Collapse tab)
- Video Preview Widget (pure-Qt QVideoSink + QPainter 16:9 canvas for talking-head footage)
- Timeline Preview Widget (Fairlight green clip ribbon with waveform, hatched cuts, and playhead)
- Full modularity: toggle video preview, toggle timeline preview, compact audio-only bar, or collapse all.

Pure math, audio DSP / Linux pactl routing, and dock controls live in `gui.components.player`.
All legacy module-level symbols and Qt class bindings remain exported here for 100% compatibility.
"""

from __future__ import annotations

import math
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QPixmap
from PySide6.QtMultimedia import (
    QAudio,
    QAudioDevice,
    QAudioFormat,
    QAudioOutput,
    QMediaDevices,
    QMediaPlayer,
)
try:
    from PySide6.QtMultimedia import QAudioBufferOutput, QAudioSink
except ImportError:
    QAudioBufferOutput = None
    QAudioSink = None

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

import config
from gui.components.player import (
    MAX_VOLUME_PCT,
    PreviewToggleBtn,
    _DockResizeHandle,
    _WsolaTimeStretch,
    apply_boost_soft_limiter,
    audio_to_original_time,
    balance_controls_sides,
    build_audio_preview_stylesheet,
    build_cut_cache,
    build_dock_controls,
    build_highlight_index,
    compute_seek_slider_value,
    decode_pcm_to_float32,
    encode_float32_to_pcm,
    final_to_raw_time,
    find_cut_for_skip,
    find_highlight_word_index,
    format_mmss,
    format_smpte_timecode,
    original_to_audio_time,
    raw_to_final_time,
    set_linux_sink_input_volume,
)
from gui.components.video_preview import VideoPreviewWidget
from gui.components.waveform_timeline import WaveformTimelineWidget
from gui.widgets.buttons import AudioToggleTab
from osdoc import log_error

# Keep module-level audio output cache here so existing callers and test monkeypatches
# targeting `gui.components.audio_preview.QMediaDevices` / `_AUDIO_OUTPUTS_CACHE` keep working.
_AUDIO_OUTPUTS_CACHE: Optional[List[QAudioDevice]] = None
_AUDIO_OUTPUT_META_CACHE: Optional[List[tuple[str, str, bool]]] = None


def invalidate_audio_outputs_cache() -> None:
    """Clears the cached QMediaDevices audio output list (called on audioOutputsChanged)."""
    global _AUDIO_OUTPUTS_CACHE, _AUDIO_OUTPUT_META_CACHE
    _AUDIO_OUTPUTS_CACHE = None
    _AUDIO_OUTPUT_META_CACHE = None


def _get_cached_audio_output_devices(force_refresh: bool = False) -> List[QAudioDevice]:
    """Returns cached QAudioDevice list, enumerating QMediaDevices.audioOutputs() only once or on change."""
    global _AUDIO_OUTPUTS_CACHE, _AUDIO_OUTPUT_META_CACHE
    if _AUDIO_OUTPUTS_CACHE is None or force_refresh:
        try:
            devs = [
                dev for dev in QMediaDevices.audioOutputs()
                if dev is not None and not dev.isNull()
            ]
            _AUDIO_OUTPUTS_CACHE = devs
            meta: List[tuple[str, str, bool]] = []
            for dev in devs:
                try:
                    dev_id = bytes(dev.id()).decode("utf-8", errors="ignore")
                    desc = str(dev.description() or dev_id or "Audio Output").strip()
                    meta.append((dev_id, desc, bool(dev.isDefault())))
                except Exception:
                    pass
            _AUDIO_OUTPUT_META_CACHE = meta
        except Exception:
            _AUDIO_OUTPUTS_CACHE = []
            _AUDIO_OUTPUT_META_CACHE = []
    return _AUDIO_OUTPUTS_CACHE


def get_available_audio_outputs(force_refresh: bool = False) -> List[tuple[str, str, bool]]:
    """Returns [(device_id, description, is_default), ...] for active system audio output devices."""
    global _AUDIO_OUTPUT_META_CACHE
    if (not force_refresh) and _AUDIO_OUTPUTS_CACHE is not None and _AUDIO_OUTPUT_META_CACHE is not None:
        return list(_AUDIO_OUTPUT_META_CACHE)
    try:
        _get_cached_audio_output_devices(force_refresh=force_refresh)
        return list(_AUDIO_OUTPUT_META_CACHE or [])
    except Exception:
        pass
    return []


def resolve_audio_output_device(device_id: Optional[str]) -> Optional[QAudioDevice]:
    """Resolves a saved audio output device ID ('auto' -> defaultAudioOutput without scanning all devices)."""
    wanted = str(device_id or "auto").strip()
    try:
        if not wanted or wanted.lower() == "auto":
            default_dev = QMediaDevices.defaultAudioOutput()
            if default_dev is not None and not default_dev.isNull():
                return default_dev
            for dev in _get_cached_audio_output_devices():
                return dev
            return None

        for dev in _get_cached_audio_output_devices():
            cur_id = bytes(dev.id()).decode("utf-8", errors="ignore")
            if cur_id == wanted or str(dev.description() or "").strip() == wanted:
                return dev

        default_dev = QMediaDevices.defaultAudioOutput()
        if default_dev is not None and not default_dev.isNull():
            return default_dev
        for dev in _get_cached_audio_output_devices():
            return dev
    except Exception:
        pass
    return None


def _qt_object_valid(obj: Any) -> bool:
    """Safely checks shiboken6 validity for real QObjects while allowing MagicMocks in tests."""
    if obj is None:
        return False
    if not isinstance(obj, QObject):
        return True
    try:
        from shiboken6 import isValid as _is_valid
        return bool(_is_valid(obj))
    except Exception:
        return True


class _FetchAudioWorker(QThread):
    """Background worker recovering missing preview audio from pre-snapshotted settings."""
    finished = Signal(str)

    def __init__(self, engine: Any, settings: Dict[str, Any]):
        super().__init__()
        self._engine = engine
        self._settings = dict(settings or {})

    def run(self) -> None:
        try:
            if self.isInterruptionRequested() or self._engine is None:
                self.finished.emit("")
                return
            wav_path = self._engine.prepare_preview_audio(self._settings)
            if self.isInterruptionRequested():
                self.finished.emit("")
                return
            self.finished.emit(wav_path or "")
        except Exception as e:
            log_error(f"FetchAudioWorker error: {e}")
            self.finished.emit("")


class AudioPreviewWidget(QFrame):
    """
    Unified bottom media dock in BadWords v4.x.
    Houses the control bar, pure-Qt QVideoSink video monitor, and waveform preview ribbon.
    """

    def __init__(self, parent_widget: Optional[QWidget], main_window: Optional[QWidget]):
        super().__init__(parent_widget)
        self.main_window = main_window
        self.is_collapsed = False
        self._anim = None

        prefs = {}
        if self.main_window and hasattr(self.main_window, "engine"):
            prefs = self.main_window.engine.load_preferences() or {}
        self.show_timeline = bool(prefs.get("show_timeline_preview", True))
        self._pref_show_video = bool(prefs.get("show_video_preview", True))
        self.show_video = self._pref_show_video
        self._is_audio_only_source = False
        self._swapping_media_source = False
        self._pending_initial_frame_pos_ms: Optional[int] = None
        self._pending_play_seek_ms: Optional[int] = None
        try:
            saved_dh = int(prefs.get("timeline_dock_height", 0) or 0)
            self._custom_media_height = config.S(saved_dh) if saved_dh > 0 else 0
        except Exception:
            self._custom_media_height = 0

        if sys.platform.startswith("linux"):
            os.environ["PULSE_PROP_application.name"] = "BadWordsApp"
            os.environ["PULSE_PROP_media.role"] = "production"

        if self.main_window and hasattr(self.main_window, "scroll_area") and self.main_window.scroll_area:
            sa = self.main_window.scroll_area
            vbar = sa.verticalScrollBar()
            vbar.actionTriggered.connect(self._on_manual_transcript_scroll)
            vbar.sliderPressed.connect(self._on_manual_transcript_scroll)
            if sa.viewport() is not None:
                sa.viewport().installEventFilter(self)
            vbar.installEventFilter(self)

        self.setObjectName("AudioPreview")
        self.setStyleSheet(build_audio_preview_stylesheet())

        dock_layout = QVBoxLayout(self)
        dock_layout.setContentsMargins(0, 0, 0, 0)
        dock_layout.setSpacing(0)

        self.content_widget = QWidget()
        self.content_widget.setObjectName("AudioContent")
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(0)
        dock_layout.addWidget(self.content_widget)

        self.toggle_tab = AudioToggleTab(parent_widget)
        self.toggle_tab.setToolTip(self.main_window.txt("tooltip_toggle_audio_preview") if self.main_window else "Toggle Preview")
        self.toggle_tab.clicked.connect(self.toggle_collapse)

        if parent_widget:
            parent_widget.installEventFilter(self)
        if self.main_window and hasattr(self.main_window, "scroll_area") and self.main_window.scroll_area:
            self.main_window.scroll_area.installEventFilter(self)

        self.resize_handle = _DockResizeHandle(self.content_widget)
        self.resize_handle.setToolTip(
            self.main_window.txt("tt_resize_timeline_dock", "Drag up/down to resize timeline (double-click to reset)")
            if self.main_window else "Drag up/down to resize timeline (double-click to reset)"
        )
        self.resize_handle.height_dragged.connect(self._on_dock_height_dragged)
        self.resize_handle.drag_finished.connect(self._save_dock_height)
        self.resize_handle.reset_requested.connect(self._reset_dock_height)
        self.content_layout.addWidget(self.resize_handle)

        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("StatusLabel")
        self.lbl_status.setFixedHeight(config.S(60))
        self.lbl_status.setAlignment(Qt.AlignCenter)
        self.lbl_status.setOpenExternalLinks(False)
        self.lbl_status.setTextFormat(Qt.RichText)
        self.lbl_status.linkActivated.connect(self._on_fetch_missing_audio)
        self.lbl_status.hide()
        self.content_layout.addWidget(self.lbl_status)

        self.slider_seek = getattr(self.main_window, "slider_seek", None)
        self._seek_dragging = False
        if self.slider_seek:
            self.slider_seek.sliderPressed.connect(self._on_seek_pressed)
            self.slider_seek.sliderReleased.connect(self._on_seek_released)
            self.slider_seek.sliderMoved.connect(self._on_seek_moved)

        saved_vol = build_dock_controls(self, prefs)

        self.media_container = QWidget()
        self.media_container.setObjectName("MediaContainer")
        self.media_layout = QHBoxLayout(self.media_container)
        self.media_layout.setContentsMargins(config.S(12), config.S(4), config.S(12), config.S(8))
        self.media_layout.setSpacing(config.S(10))

        self.video_preview_widget = VideoPreviewWidget(self.media_container)
        self.video_preview_widget.open_proxy_settings_requested.connect(self._on_open_resolve_proxy_settings)
        self.video_preview_widget.proxy_cancel_requested.connect(self._on_proxy_cancel_requested)
        self.video_preview_widget.proxy_retry_requested.connect(self._on_proxy_retry_requested)
        self.video_preview_widget.enable_file_proxy_requested.connect(self._on_enable_file_proxy_requested)
        self.video_preview_widget.file_proxy_hint_dismissed.connect(self._on_file_proxy_hint_dismissed)
        self.media_layout.addWidget(self.video_preview_widget, 0)

        self.waveform_timeline = WaveformTimelineWidget(self.media_container, main_window)
        self.waveform_timeline.seek_requested.connect(self._on_waveform_seek_requested)
        self.waveform_timeline.segments_changed.connect(self._refresh_seek_time_labels)
        self.waveform_timeline.word_timing_changed.connect(self._on_word_timing_changed)
        self.btn_zoom_out.clicked.connect(self.waveform_timeline.zoom_out)
        self.btn_zoom_fit.clicked.connect(self.waveform_timeline.zoom_fit)
        self.btn_zoom_in.clicked.connect(self.waveform_timeline.zoom_in)
        self.media_layout.addWidget(self.waveform_timeline, 1)

        self.content_layout.addWidget(self.media_container)

        # Media player engine (defensively guarded for systems without GPU/Media Feature Pack)
        # INVARIANT: Create QAudioBufferOutput BEFORE QMediaPlayer on parent `self` so Qt's
        # creation-order deleteChildren() also destroys QAudioBufferOutput before QMediaPlayer.
        self._audio_buffer_output = None
        if QAudioBufferOutput is not None:
            try:
                self._audio_buffer_output = QAudioBufferOutput(self)
            except Exception:
                self._audio_buffer_output = None

        self.player = None
        self.audio_output = None
        self._media_devices = None
        self._selected_audio_device_id = str(prefs.get("audio_output_device", "auto") or "auto").strip() or "auto"
        try:
            self.player = QMediaPlayer(self)
            target_dev = resolve_audio_output_device(self._selected_audio_device_id)
            if isinstance(target_dev, QAudioDevice) and not target_dev.isNull():
                self.audio_output = QAudioOutput(target_dev, self)
            else:
                self.audio_output = QAudioOutput(self)
            self.player.setAudioOutput(self.audio_output)
            self.audio_output.setVolume(1.0)
            vsink = getattr(self.video_preview_widget, "video_sink", None)
            if vsink is not None and hasattr(self.player, "setVideoSink"):
                self.player.setVideoSink(vsink)
            else:
                vw = getattr(self.video_preview_widget, "video_widget", None)
                if vw is not None:
                    self.player.setVideoOutput(vw)
            try:
                self._media_devices = QMediaDevices(self)
                self._media_devices.audioOutputsChanged.connect(self._on_audio_outputs_changed)
            except Exception:
                self._media_devices = None
        except Exception as e:
            from osdoc import log_warn
            log_warn(f"AudioPreview could not initialize QMediaPlayer/QAudioOutput ({e}); playback preview disabled.")
            self.player = None
            self.audio_output = None
            self._teardown_audio_buffer_output()

        self._local_vol_tooltip = None
        self._vol_hovered = False
        self._vol_save_timer = QTimer(self)
        self._vol_save_timer.setSingleShot(True)
        self._vol_save_timer.setInterval(250)
        self._vol_save_timer.timeout.connect(self._flush_volume_pref)
        self._pactl_vol_timer = QTimer(self)
        self._pactl_vol_timer.setSingleShot(True)
        self._pactl_vol_timer.setInterval(200)
        self._pactl_vol_timer.timeout.connect(self._flush_system_volume)
        self._pending_pactl_vol = saved_vol

        # INVARIANT (Point 13): Single cancellable skip-cut de-click timer tracking prior mute state.
        self._skip_cut_muted_by_us = False
        self._pre_skip_muted_state = False
        self._skip_unmute_timer = QTimer(self)
        self._skip_unmute_timer.setSingleShot(True)
        self._skip_unmute_timer.setInterval(35)
        self._skip_unmute_timer.timeout.connect(self._restore_skip_cut_mute)

        # Software boost pipeline (>100% volume via QAudioBufferOutput + soft limiter -> QAudioSink)
        self._boost_volume_pct = int(saved_vol)
        self._boost_rate = 1.0
        self._audio_sink = None
        self._audio_sink_io = None
        self._sink_format = None
        self._boost_wsola = None
        self._boost_pcm_queue = bytearray()
        self._boost_drain_timer = QTimer(self)
        self._boost_drain_timer.setTimerType(Qt.PreciseTimer)
        self._boost_drain_timer.setInterval(8)
        self._boost_drain_timer.timeout.connect(self._drain_boost_sink)
        if self._audio_buffer_output is not None and self.player is not None:
            try:
                self._audio_buffer_output.audioBufferReceived.connect(self._on_boost_audio_buffer)
            except Exception:
                self._teardown_audio_buffer_output()
        elif self._audio_buffer_output is not None:
            self._teardown_audio_buffer_output()

        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_prev.clicked.connect(self.skip_backward)
        self.btn_next.clicked.connect(self.skip_forward)
        self.slider_vol.valueChanged.connect(self._on_volume_changed)
        self.cb_speed.currentTextChanged.connect(self.change_speed)
        self._on_volume_changed(saved_vol, save_pref=False)

        from gui.vsync import subscribe_timer
        self.update_timer = QTimer(self)
        self.update_timer.setTimerType(Qt.PreciseTimer)
        subscribe_timer(self.update_timer)
        self.update_timer.timeout.connect(self.sync_playback)

        if self.player is not None:
            self.player.playbackStateChanged.connect(self.on_state_changed)
            self.player.positionChanged.connect(self._on_player_position_changed)
            self.player.mediaStatusChanged.connect(self._on_media_status_changed)

        # Playback & cache state (exact attribute names preserved for Point 12B / tests)
        self.current_word_idx = -1
        self.last_jumped_ts = -1.0
        self.original_audio_path = None
        self._source_audio_path = None
        self._source_video_path = None
        self._at_timeline_end = False
        self.clean_ops = None
        self._clock_sync_active = False
        self._clock_priming = False
        self._clock_baseline_ms = -1
        self._clock_anchor_pos_s = 0.0
        self._clock_anchor_wall_t = 0.0
        self._vis_t = 0.0
        self._vis_wall_t = 0.0
        self._pos_tick_interval_s = 0.055
        self._pos_tick_count = 0
        self._last_pos_tick_wall_t = 0.0
        self._last_pos_tick_media_s = -1.0
        self._skip_cut_settle_until = 0.0
        self._skip_cut_cooldowns: Dict[Tuple[int, int], float] = {}
        self._last_player_pos_ms = -1
        self._seek_target_ms = -1
        self._seek_pending_until = 0.0
        self._seek_settling = False
        self._transcript_follow_paused = False
        self._transcript_left_view = False
        self._programmatic_scroll = False
        self._timeline_follow_paused = False
        self._fetch_gen = 0
        self._fetching_audio = False
        self._fetch_thread: Optional[_FetchAudioWorker] = None
        self._cut_cache_version = None
        self._cut_cache_obj = None
        self._cached_cut_intervals: List[Tuple[float, float]] = []
        self._cached_cut_starts: List[float] = []
        self._cached_cut_ends: List[float] = []
        self._cached_cut_prefix_dur: List[float] = [0.0]
        self._cached_kept_prefix_end: List[float] = []
        self._cached_final_duration: float = 0.0
        self._active_highlighted_word: Optional[Dict[str, Any]] = None
        self._highlight_cache_key = None
        self._cached_eff_starts: List[float] = []
        self._cached_word_indices: List[int] = []
        self._highlight_cache_gen: int = 0
        self._last_timecode_str: Optional[str] = None
        self._last_curr_mmss: Optional[str] = None
        self._last_tot_mmss: Optional[str] = None
        self._last_tot_raw_dur: Optional[float] = None
        self._last_seek_val: Optional[int] = None
        try:
            self._cached_legacy_offset = float(prefs.get("offset", 0.133))
        except Exception:
            self._cached_legacy_offset = 0.133

        self.hide()

    # -------------------------------------------------------------------------
    # Skip-cut mute & lifecycle safety helpers
    # -------------------------------------------------------------------------

    def _restore_skip_cut_mute(self) -> None:
        """Cancels pending skip-cut unmute timer and restores prior mute state safely."""
        # INVARIANT (Point 13): Always cancel the pending skip-cut timer and restore the
        # user's pre-skip mute state so rapid skips, pauses, stops, or hotplugs never lock mute.
        tmr = getattr(self, "_skip_unmute_timer", None)
        if tmr is not None:
            try:
                tmr.stop()
            except Exception:
                pass
        if getattr(self, "_skip_cut_muted_by_us", False):
            prev_muted = bool(getattr(self, "_pre_skip_muted_state", False))
            self._skip_cut_muted_by_us = False
            out = getattr(self, "audio_output", None)
            if out is not None and _qt_object_valid(out):
                try:
                    out.setMuted(prev_muted)
                except Exception:
                    pass

    def _stop_aux_timers_and_fetch(self) -> None:
        """Stops auxiliary timers, restores skip-cut mute, and invalidates/stops FetchAudioWorker."""
        for attr in ("_vol_save_timer", "_pactl_vol_timer", "_audio_hotplug_timer", "_skip_unmute_timer"):
            tmr = getattr(self, attr, None)
            if tmr is not None:
                try:
                    tmr.stop()
                except Exception:
                    pass
        self._restore_skip_cut_mute()
        self._fetch_gen = int(getattr(self, "_fetch_gen", 0)) + 1
        self._fetching_audio = False
        ft = getattr(self, "_fetch_thread", None)
        if ft is not None:
            still_running = False
            try:
                if ft.isRunning():
                    ft.requestInterruption()
                    ft.wait(500)
                    still_running = bool(ft.isRunning())
            except Exception:
                pass
            # INVARIANT (Point 13): Keep retiring QThread alive until finished so Qt never
            # destroys a running thread if FFmpeg/Resolve IPC exceeds the 500ms wait window.
            if still_running:
                retiring = list(getattr(self, "_retiring_fetch_threads", None) or [])
                if ft not in retiring:
                    retiring.append(ft)
                self._retiring_fetch_threads = retiring
                try:
                    ft.finished.connect(
                        lambda _=None, t=ft: self._retiring_fetch_threads.remove(t)
                        if hasattr(self, "_retiring_fetch_threads") and t in self._retiring_fetch_threads
                        else None
                    )
                except Exception:
                    pass
            self._fetch_thread = None

    # -------------------------------------------------------------------------
    # Modularity & Toggles
    # -------------------------------------------------------------------------

    def toggle_timeline_preview(self) -> None:
        self.show_timeline = self.btn_toggle_timeline.isChecked()
        self._apply_modularity_state()
        self._save_modularity_prefs()

    def toggle_video_preview(self) -> None:
        self.show_video = self.btn_toggle_video.isChecked()
        self._pref_show_video = self.show_video
        self._apply_modularity_state()
        self._save_modularity_prefs()

    def toggle_skip_cuts(self) -> None:
        self.skip_cuts = self.btn_skip_cuts.isChecked()
        if self.main_window and hasattr(self.main_window, "engine"):
            try:
                self.main_window.engine.save_preferences({"preview_skip_cuts": self.skip_cuts})
            except Exception:
                pass

    def toggle_word_bounds(self) -> None:
        self.show_word_bounds = self.btn_word_bounds.isChecked()
        if hasattr(self, "waveform_timeline") and self.waveform_timeline:
            self.waveform_timeline.set_show_word_bounds(self.show_word_bounds)
        if self.main_window and hasattr(self.main_window, "engine"):
            try:
                self.main_window.engine.save_preferences({"show_word_bounds": self.show_word_bounds})
            except Exception:
                pass

    def toggle_snap(self) -> None:
        self.snap_enabled = bool(self.btn_snap_magnet.isChecked())
        if hasattr(self, "waveform_timeline") and self.waveform_timeline:
            self.waveform_timeline.set_snap_enabled(self.snap_enabled)
        if self.main_window and hasattr(self.main_window, "engine"):
            try:
                self.main_window.engine.save_preferences({"timeline_snap_enabled": self.snap_enabled})
            except Exception:
                pass

    def _get_dock_height_bounds(self) -> tuple[int, int]:
        min_h = config.S(138)
        max_h = config.S(460)
        if self.main_window is not None:
            try:
                win_h = int(self.main_window.height() or 0)
                if win_h > 0:
                    max_h = max(min_h, min(max_h, int(win_h * 0.56)))
            except Exception:
                pass
        return min_h, max_h

    def _on_dock_height_dragged(self, delta_px: int) -> None:
        if not (self.show_timeline or self.show_video):
            return
        cur_h, _ = self._get_media_target_size()
        min_h, max_h = self._get_dock_height_bounds()
        self._custom_media_height = max(min_h, min(max_h, int(cur_h + delta_px)))
        self._apply_modularity_state()

    def _save_dock_height(self) -> None:
        if self._custom_media_height > 0 and self.main_window and hasattr(self.main_window, "engine"):
            try:
                scale = max(0.25, float(getattr(config, "SCALE_FACTOR", 1.0) or 1.0))
                base_dh = max(1, int(round(float(self._custom_media_height) / scale)))
                self.main_window.engine.save_preferences({"timeline_dock_height": base_dh})
            except Exception:
                pass

    def _reset_dock_height(self) -> None:
        self._custom_media_height = 0
        if self.main_window and hasattr(self.main_window, "engine"):
            try:
                self.main_window.engine.save_preferences({"timeline_dock_height": 0})
            except Exception:
                pass
        self._apply_modularity_state()

    def _save_modularity_prefs(self) -> None:
        if self.main_window and hasattr(self.main_window, "engine"):
            prefs = self.main_window.engine.load_preferences() or {}
            prefs["show_timeline_preview"] = self.show_timeline
            prefs["show_video_preview"] = bool(getattr(self, "_pref_show_video", self.show_video))
            self.main_window.engine.save_preferences(prefs)

    def _get_media_target_size(self) -> tuple[int, int]:
        min_h, max_h = self._get_dock_height_bounds()
        if getattr(self, "_custom_media_height", 0) > 0:
            target_h = max(min_h, min(max_h, int(self._custom_media_height)))
        else:
            target_h = config.S(230)
            if self.main_window is not None:
                try:
                    win_h = int(self.main_window.height() or 0)
                    if win_h > 0:
                        target_h = min(target_h, max(min_h, int(win_h * 0.28)))
                except Exception:
                    pass
        vid_w = int(target_h * 16.0 / 9.0)
        try:
            avail_w = int(self.width() or (self.main_window.width() if self.main_window else 0))
            if avail_w > 0 and self.show_timeline and self.show_video:
                max_vid_w = max(config.S(140), int(avail_w * 0.42))
                if vid_w > max_vid_w:
                    vid_w = max_vid_w
        except Exception:
            pass
        return target_h, vid_w

    def _apply_modularity_state(self) -> None:
        self.waveform_timeline.setVisible(self.show_timeline)
        self.video_preview_widget.setVisible(self.show_video)
        has_media = self.show_timeline or self.show_video
        self.media_container.setVisible(has_media)
        target_h, vid_w = self._get_media_target_size()
        self.video_preview_widget.setFixedHeight(target_h)
        self.video_preview_widget.setFixedWidth(vid_w)
        self.waveform_timeline.setFixedHeight(target_h)
        self.media_container.setFixedHeight(target_h + config.S(10) if has_media else 0)
        if not getattr(self, "is_collapsed", False):
            self.content_widget.setMaximumHeight(16777215)
            self.content_widget.setMinimumHeight(0)
            self.content_widget.adjustSize()
            self.adjustSize()
            self.updateGeometry()
        self.update_tab_position()

    def update_tab_position(self) -> None:
        if not hasattr(self, "toggle_tab") or not self.toggle_tab:
            return
        parent = self.parentWidget()
        if not parent or not self.isVisible():
            self.toggle_tab.hide()
            return
        tw = self.toggle_tab.width()
        th = self.toggle_tab.height()
        if hasattr(self, "btn_play") and self.btn_play.isVisible():
            center_pt = self.btn_play.mapTo(parent, self.btn_play.rect().center())
            target_x = center_pt.x() - (tw // 2)
        else:
            target_x = (parent.width() - tw) // 2
        self.toggle_tab.move(target_x, self.y() - th)
        if not self.toggle_tab.isVisible():
            self.toggle_tab.show()
        self.toggle_tab.raise_()
        self.update_seek_geometry()

    def update_seek_geometry(self) -> None:
        slider = getattr(self, "slider_seek", None)
        status_shown = hasattr(self, "lbl_status") and not self.lbl_status.isHidden()
        show_seek = (
            not self.isHidden()
            and not getattr(self, "is_collapsed", False)
            and not status_shown
        )
        stack = getattr(self.main_window, "_stack", None) if self.main_window else None
        if stack is not None and stack.currentIndex() != 2:
            show_seek = False
        if isinstance(slider, QWidget):
            slider.setVisible(show_seek)
        if hasattr(self, "lbl_time_curr") and self.lbl_time_curr is not None:
            self.lbl_time_curr.setVisible(show_seek)
        if hasattr(self, "lbl_time_total") and self.lbl_time_total is not None:
            self.lbl_time_total.setVisible(show_seek)

    def _balance_controls_sides(self) -> None:
        balance_controls_sides(
            getattr(self, "controls_widget", None),
            getattr(self, "_controls_layout", None),
            getattr(self, "_left_controls_widget", None),
            getattr(self, "_right_controls_widget", None),
            getattr(self, "_center_controls_widget", None),
            getattr(self, "_left_controls_layout", None),
            getattr(self, "_right_controls_layout", None),
            getattr(self, "lbl_centered", None),
        )

    def _get_vol_tooltip(self):
        mw = getattr(self, "main_window", None)
        tip = getattr(mw, "shared_tooltip", None) if mw is not None else None
        if tip is not None:
            return tip
        from gui.widgets.tooltip import resolve_tooltip_widget
        return resolve_tooltip_widget(self)

    def _show_vol_tooltip(self, val: int) -> None:
        sl = getattr(self, "slider_vol", None)
        if sl is None or not sl.isVisible():
            return
        tip = self._get_vol_tooltip()
        if tip is None:
            return
        rng = max(1, sl.maximum() - sl.minimum())
        ratio = max(0.0, min(1.0, (val - sl.minimum()) / float(rng)))
        hx = int(round(sl.width() * ratio))
        tip.show_global(f"{int(val)}%", sl.mapToGlobal(QPoint(hx, -config.S(16))))

    def _hide_vol_tooltip(self) -> None:
        tip = self._get_vol_tooltip()
        if tip is not None:
            try:
                tip.hide()
            except Exception:
                pass

    def eventFilter(self, watched, event):
        mw = getattr(self, "main_window", None)
        etype = event.type()
        if watched == getattr(self, "slider_vol", None):
            if etype in (QEvent.Enter, QEvent.HoverEnter, QEvent.MouseButtonPress):
                self._vol_hovered = True
                self._show_vol_tooltip(self.slider_vol.value())
            elif etype == QEvent.MouseMove and getattr(self.slider_vol, "_dragging", False):
                self._show_vol_tooltip(self.slider_vol.value())
            elif etype in (QEvent.Leave, QEvent.HoverLeave):
                self._vol_hovered = False
                if not getattr(self.slider_vol, "_dragging", False):
                    self._hide_vol_tooltip()
            elif etype == QEvent.MouseButtonRelease:
                if not self._vol_hovered:
                    self._hide_vol_tooltip()
        elif mw and etype == QEvent.Wheel:
            sa = getattr(mw, "scroll_area", None)
            if sa is not None and watched in (sa, sa.viewport(), sa.verticalScrollBar()):
                self._on_manual_transcript_scroll()
        elif watched == self.parentWidget() and etype == QEvent.Resize:
            self._balance_controls_sides()
            self.update_tab_position()
            self.update_seek_geometry()
        elif mw and watched == getattr(mw, "scroll_area", None) and etype == QEvent.Resize:
            self.update_seek_geometry()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._balance_controls_sides()
        self.update_tab_position()
        self.update_seek_geometry()

    def showEvent(self, event):
        super().showEvent(event)
        self._balance_controls_sides()
        self.update_tab_position()
        self.update_seek_geometry()

    def update_seek_margins(self) -> None:
        self._balance_controls_sides()
        self.update_tab_position()
        self.update_seek_geometry()

    def hideEvent(self, event):
        super().hideEvent(event)
        if hasattr(self, "toggle_tab") and self.toggle_tab:
            self.toggle_tab.hide()

    def export_state_for_rebuild(self) -> dict:
        """Captures media/playback/waveform state and cleanly halts player/timers prior to UI scale rebuild."""
        wt = getattr(self, "waveform_timeline", None)
        self._stop_aux_timers_and_fetch()
        self._teardown_boost_sink()
        player = getattr(self, "player", None)
        audio_out = getattr(self, "audio_output", None)
        pos_ms = 0
        was_playing = False
        rate = 1.0
        if player is not None:
            try:
                pos_ms = int(player.position())
                was_playing = (player.playbackState() == QMediaPlayer.PlayingState)
                rate = float(player.playbackRate() or 1.0)
                player.pause()
                player.stop()
                player.setSource(QUrl())
                if hasattr(player, "setAudioBufferOutput"):
                    player.setAudioBufferOutput(None)
                self._teardown_audio_buffer_output()
                if hasattr(player, "setVideoSink"):
                    player.setVideoSink(None)
                player.setVideoOutput(None)
                player.setAudioOutput(None)
                player.deleteLater()
            except Exception:
                pass
        else:
            self._teardown_audio_buffer_output()
        if audio_out is not None:
            try:
                audio_out.deleteLater()
            except Exception:
                pass
        if getattr(self, "update_timer", None) is not None:
            try:
                self.update_timer.stop()
            except Exception:
                pass
        for obj, flt in ((getattr(self, "slider_vol", None), self), (self.parentWidget(), self)):
            try:
                if obj is not None:
                    obj.removeEventFilter(flt)
            except Exception:
                pass
        try:
            if self.main_window and hasattr(self.main_window, "scroll_area") and self.main_window.scroll_area:
                sa = self.main_window.scroll_area
                sa.removeEventFilter(self)
                if sa.viewport() is not None:
                    sa.viewport().removeEventFilter(self)
                sa.verticalScrollBar().removeEventFilter(self)
        except Exception:
            pass
        if getattr(self, "toggle_tab", None) is not None:
            try:
                self.toggle_tab.hide()
            except Exception:
                pass
        a1_default = (
            self.main_window.txt("lbl_a1_timeline_audio", "A1: Timeline Audio")
            if self.main_window and hasattr(self.main_window, "txt")
            else "A1: Timeline Audio"
        )
        return {
            "is_collapsed": bool(getattr(self, "is_collapsed", False)),
            "skip_cuts": bool(getattr(self, "skip_cuts", False)),
            "show_timeline": bool(getattr(self, "show_timeline", True)),
            "show_video": bool(getattr(self, "show_video", True)),
            "_pref_show_video": bool(getattr(self, "_pref_show_video", True)),
            "_is_audio_only_source": bool(getattr(self, "_is_audio_only_source", False)),
            "original_audio_path": getattr(self, "original_audio_path", None),
            "_source_audio_path": getattr(self, "_source_audio_path", None),
            "_source_video_path": getattr(self, "_source_video_path", None),
            "clean_ops": getattr(self, "clean_ops", None),
            "pos_ms": pos_ms,
            "was_playing": was_playing,
            "rate": rate,
            "volume": self.slider_vol.value() if hasattr(self, "slider_vol") else 100,
            "speed_text": self.cb_speed.currentText() if hasattr(self, "cb_speed") else "1.0x",
            "centered": self.tgl_centered.isChecked() if hasattr(self, "tgl_centered") else True,
            "waveform": {
                "_peaks": getattr(wt, "_peaks", None) if wt else None,
                "_audio_path": getattr(wt, "_audio_path", None) if wt else None,
                "_clip_name": getattr(wt, "_clip_name", a1_default) if wt else a1_default,
                "_duration": float(getattr(wt, "_duration", 0.0) or 0.0) if wt else 0.0,
                "_playhead_time": float(getattr(wt, "_playhead_time", 0.0) or 0.0) if wt else 0.0,
                "_zoom_level": float(getattr(wt, "_zoom_level", 1.0) or 1.0) if wt else 1.0,
                "_view_start_time": float(getattr(wt, "_view_start_time", 0.0) or 0.0) if wt else 0.0,
                "_clips_layout": getattr(wt, "_clips_layout", None) if wt else None,
            },
        }

    def restore_state_after_rebuild(self, state: dict) -> None:
        """Restores media/playback/waveform cache without re-running FFmpeg extraction."""
        if not state:
            return
        self.original_audio_path = state.get("original_audio_path")
        self._source_audio_path = state.get("_source_audio_path")
        self._source_video_path = state.get("_source_video_path")
        self.clean_ops = state.get("clean_ops")
        self.show_timeline = bool(state.get("show_timeline", self.show_timeline))
        self.show_video = bool(state.get("show_video", self.show_video))
        self._pref_show_video = bool(state.get("_pref_show_video", self._pref_show_video))
        self._is_audio_only_source = bool(state.get("_is_audio_only_source", False))
        if hasattr(self, "btn_toggle_timeline"):
            self.btn_toggle_timeline.setChecked(self.show_timeline)
        if hasattr(self, "btn_toggle_video"):
            self.btn_toggle_video.setChecked(self.show_video)
        if hasattr(self, "btn_skip_cuts"):
            self.btn_skip_cuts.setChecked(bool(state.get("skip_cuts", False)))
        self.skip_cuts = bool(state.get("skip_cuts", False))
        if hasattr(self, "tgl_centered"):
            self.tgl_centered.blockSignals(True)
            self.tgl_centered.setChecked(bool(state.get("centered", True)), animated=False)
            self.tgl_centered.blockSignals(False)
        if hasattr(self, "slider_vol"):
            # INVARIANT (Point 13): Clamp restored volume to unified MAX_VOLUME_PCT (150).
            vol_val = max(0, min(MAX_VOLUME_PCT, int(state.get("volume", 100))))
            self.slider_vol.blockSignals(True)
            self.slider_vol.setValue(vol_val)
            self.slider_vol.blockSignals(False)
            self._on_volume_changed(vol_val, save_pref=False)
        restored_rate = float(state.get("rate", 1.0) or 1.0)
        if hasattr(self, "cb_speed"):
            self.cb_speed.setCurrentText(state.get("speed_text", "1.0x"))
        # INVARIANT (Point 13): Explicitly restore _boost_rate even if cb_speed text did not change.
        self._boost_rate = restored_rate

        wt = getattr(self, "waveform_timeline", None)
        wf_state = state.get("waveform") or {}
        if wt is not None and wf_state:
            wt._peaks = wf_state.get("_peaks")
            wt._audio_path = wf_state.get("_audio_path")
            a1_default = (
                self.main_window.txt("lbl_a1_timeline_audio", "A1: Timeline Audio")
                if self.main_window and hasattr(self.main_window, "txt")
                else "A1: Timeline Audio"
            )
            wt._clip_name = wf_state.get("_clip_name", a1_default)
            wt._duration = float(wf_state.get("_duration", 0.0) or 0.0)
            wt._playhead_time = float(wf_state.get("_playhead_time", 0.0) or 0.0)
            wt._zoom_level = float(wf_state.get("_zoom_level", 1.0) or 1.0)
            wt._view_start_time = float(wf_state.get("_view_start_time", 0.0) or 0.0)
            wt._clips_layout = wf_state.get("_clips_layout")
            if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
                wt.set_words_data(self.main_window.text_canvas.words_data)
            elif hasattr(wt, "_rebuild_waveform_pixmap"):
                wt._rebuild_waveform_pixmap()

        media_path = (
            self._source_video_path
            if (self._source_video_path and os.path.exists(self._source_video_path))
            else self._source_audio_path
        )
        if media_path and os.path.exists(media_path) and self.player is not None:
            pos_ms = int(state.get("pos_ms", 0) or 0)
            self._swapping_media_source = True
            try:
                self.player.setSource(QUrl.fromLocalFile(media_path))
            finally:
                self._swapping_media_source = False
            if pos_ms > 0:
                self.player.setPosition(pos_ms)
            self.player.setPlaybackRate(restored_rate)
            if state.get("was_playing"):
                self._pending_play_seek_ms = pos_ms if pos_ms > 0 else None
                self.player.play()
                self.update_timer.start()
            elif not getattr(self, "_is_audio_only_source", False):
                self._prime_video_frame_at(pos_ms)

        self.is_collapsed = bool(state.get("is_collapsed", False))
        if hasattr(self, "toggle_tab") and self.toggle_tab:
            self.toggle_tab.set_collapsed(self.is_collapsed)
        if self.is_collapsed and hasattr(self, "content_widget"):
            self.content_widget.hide()
        else:
            self._apply_modularity_state()
        self._refresh_seek_time_labels()

    def is_preview_active(self) -> bool:
        return self.isVisible() and not getattr(self, "is_collapsed", False)

    def _get_expanded_target_height(self) -> int:
        h = self.controls_widget.sizeHint().height() + self.resize_handle.height()
        if self.show_timeline or self.show_video:
            target_h, _ = self._get_media_target_size()
            h += target_h + config.S(14)
        return max(config.S(60), h)

    def toggle_collapse(self) -> None:
        if getattr(self, "_anim", None) and self._anim.state() == QPropertyAnimation.Running:
            self._anim.stop()
        target_collapsed = not self.is_collapsed
        self.is_collapsed = target_collapsed
        self.toggle_tab.set_collapsed(target_collapsed)
        target_h = self._get_expanded_target_height()

        if target_collapsed:
            if self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState:
                self.player.pause()
            self.update_timer.stop()
            self._clear_highlights()
            start_h = self.content_widget.height() or target_h
            self._anim = QPropertyAnimation(self.content_widget, b"maximumHeight")
            self._anim.setDuration(300)
            self._anim.setEasingCurve(QEasingCurve.InOutCubic)
            self._anim.setStartValue(start_h)
            self._anim.setEndValue(0)
            self._anim.valueChanged.connect(lambda _v: self.update_tab_position())

            def on_collapse_finished():
                if self.is_collapsed:
                    self.content_widget.hide()
                    self.content_widget.setMaximumHeight(16777215)
                self.update_tab_position()

            self._anim.finished.connect(on_collapse_finished)
            self._anim.start()
        else:
            self.content_widget.show()
            self.content_widget.setMaximumHeight(0)
            self.current_word_idx = -1
            self.sync_playback()
            self._anim = QPropertyAnimation(self.content_widget, b"maximumHeight")
            self._anim.setDuration(300)
            self._anim.setEasingCurve(QEasingCurve.InOutCubic)
            self._anim.setStartValue(0)
            self._anim.setEndValue(target_h)
            self._anim.valueChanged.connect(lambda _v: self.update_tab_position())

            def on_expand_finished():
                if not self.is_collapsed:
                    self.content_widget.setMaximumHeight(16777215)
                    self.content_widget.setMinimumHeight(0)
                self.update_tab_position()

            self._anim.finished.connect(on_expand_finished)
            self._anim.start()

    # -------------------------------------------------------------------------
    # Audio & Video Availability & Missing Audio Recovery
    # -------------------------------------------------------------------------

    def _show_missing_audio_ui(self, is_loading=False, failed=False):
        if is_loading:
            loading_txt = self.main_window.txt("msg_audio_preview_preparing") if self.main_window else "Preparing preview..."
            self.lbl_status.setText(f"<span style='color: #b0b0b0;'>{loading_txt}</span>")
        elif failed:
            failed_txt = self.main_window.txt("msg_audio_preview_failed") if self.main_window else "Failed to get audio. Click to retry."
            self.lbl_status.setText(f"<a href='fetch_audio' style='color: #e74c3c; text-decoration: none;'>{failed_txt}</a>")
        else:
            prefix = self.main_window.txt("msg_audio_preview_missing") if self.main_window else "Audio not found."
            link_txt = self.main_window.txt("msg_audio_preview_get_now") if self.main_window else "Get preview audio"
            self.lbl_status.setText(f"{prefix} <a href='fetch_audio' style='color: #1a7a45; text-decoration: underline;'>{link_txt}</a>")

        self.lbl_status.show()
        self.controls_widget.hide()
        if isinstance(self.slider_seek, QWidget):
            self.slider_seek.hide()
        self.media_container.hide()
        if getattr(self, "is_collapsed", False):
            self.content_widget.hide()
        else:
            self.content_widget.show()
        self.show()
        self.update_tab_position()

    def _snapshot_fetch_settings(self) -> Dict[str, Any]:
        """Snapshots all fetch parameters strictly on the GUI thread for FetchAudioWorker."""
        mw = self.main_window
        settings: Dict[str, Any] = {}
        snap = dict(getattr(mw, "_transcription_source", None) or {}) if mw is not None else {}

        tl_name = snap.get("timeline_name")
        if not tl_name and mw is not None and hasattr(mw, "combo_tl_0") and mw.combo_tl_0:
            try:
                tl_name = mw.combo_tl_0.text()
            except Exception:
                tl_name = None
        if tl_name:
            settings["timeline_name"] = tl_name

        track_indices = snap.get("track_indices")
        if not track_indices and mw is not None and hasattr(mw, "get_selected_track_indices"):
            try:
                track_indices = mw.get_selected_track_indices()
            except Exception:
                track_indices = None
        if track_indices:
            settings["track_indices"] = list(track_indices)

        source_files = list(snap.get("source_files") or [])
        if not source_files and mw is not None:
            canvas = getattr(mw, "text_canvas", None)
            words = getattr(canvas, "words_data", None) if canvas is not None else None
            if words and len(words) > 0 and isinstance(words[0], dict):
                audio_p = words[0].get("meta_audio_path")
                if audio_p:
                    source_files = [audio_p]
        if source_files:
            settings["source_files"] = source_files

        if snap.get("source_type"):
            settings["source_type"] = snap.get("source_type")
        if snap.get("audio_stream_selection") is not None:
            sel = snap.get("audio_stream_selection")
            settings["audio_stream_selection"] = dict(sel) if isinstance(sel, dict) else sel
        return settings

    def _on_fetch_missing_audio(self, url=None):
        if getattr(self, "_fetching_audio", False):
            return
        self._fetching_audio = True
        self._fetch_gen = int(getattr(self, "_fetch_gen", 0)) + 1
        gen = self._fetch_gen
        self._show_missing_audio_ui(is_loading=True)

        # INVARIANT (Point 13): Snapshot all GUI/word metadata on the main thread before starting QThread.
        settings = self._snapshot_fetch_settings()
        engine = getattr(self.main_window, "engine", None) if self.main_window is not None else None
        self._fetch_thread = _FetchAudioWorker(engine, settings)

        def _on_fetch_done(wav_path: str) -> None:
            if not _qt_object_valid(self) or gen != getattr(self, "_fetch_gen", 0):
                return
            self._fetching_audio = False
            self._fetch_thread = None
            if wav_path and os.path.exists(wav_path) and os.path.getsize(wav_path) > 0:
                canvas = getattr(self.main_window, "text_canvas", None)
                words = getattr(canvas, "words_data", None) if canvas is not None else None
                if words and len(words) > 0 and isinstance(words[0], dict):
                    # INVARIANT (Point 13): Write meta_audio_path ONLY on words_data[0] (never loop all words).
                    words[0]["meta_audio_path"] = wav_path
                eng = getattr(self.main_window, "engine", None) if self.main_window is not None else None
                if eng is not None:
                    eng.current_analysis_audio_path = wav_path
                self.check_audio_availability()
            else:
                self._show_missing_audio_ui(is_loading=False, failed=True)

        self._fetch_thread.finished.connect(_on_fetch_done)
        self._fetch_thread.start()

    def check_audio_availability(self) -> None:
        """Discovers audio & video media and configures the player and timeline ribbon."""
        canvas = getattr(self.main_window, "text_canvas", None)
        words = getattr(canvas, "words_data", None) if canvas else None
        audio_path = words[0].get("meta_audio_path") if (words and len(words) > 0) else None

        if not audio_path and self.main_window and hasattr(self.main_window, "engine"):
            audio_path = getattr(self.main_window.engine, "current_analysis_audio_path", None) or getattr(self.main_window.engine, "last_audio_path", None)

        if not audio_path or not os.path.exists(audio_path):
            if not words:
                self.hide()
                return
            self._show_missing_audio_ui(is_loading=getattr(self, "_fetching_audio", False))
            return

        self.lbl_status.hide()
        self.controls_widget.show()
        if isinstance(self.slider_seek, QWidget):
            self.slider_seek.show()
        self._apply_modularity_state()

        if getattr(self, "is_collapsed", False):
            self.content_widget.hide()
        else:
            self.content_widget.show()
        self.show()

        snap = getattr(self.main_window, "_transcription_source", None) or {}
        snap_type = snap.get("source_type")
        source_files = list(snap.get("source_files") or [])
        video_file = None

        proxy_path = words[0].get("proxy_video_path") if (words and len(words) > 0) else None
        if not proxy_path and self.main_window and hasattr(self.main_window, "engine"):
            proxy_path = getattr(self.main_window.engine, "current_proxy_video_path", None)

        if proxy_path and os.path.isfile(proxy_path):
            video_file = proxy_path

        if not video_file:
            for sf in source_files:
                if sf and os.path.isfile(sf):
                    if os.path.splitext(sf)[1].lower() in (".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm"):
                        video_file = sf
                        break

        if not video_file and snap_type == "resolve" and self.main_window and getattr(self.main_window, "resolve_handler", None):
            tl_name = snap.get("timeline_name")
            if tl_name:
                try:
                    resolved_files = self.main_window.resolve_handler.get_timeline_source_files(tl_name)
                    for sf in (resolved_files or []):
                        if sf and os.path.isfile(sf):
                            if os.path.splitext(sf)[1].lower() in (".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm"):
                                video_file = sf
                                source_files.append(sf)
                                break
                    if source_files:
                        snap["source_files"] = source_files
                        self.main_window._transcription_source = snap
                except Exception:
                    pass

        if snap_type == "file" or proxy_path:
            sf_list = list(snap.get("source_files") or [])
            if len(sf_list) == 1:
                clip_name = os.path.basename(sf_list[0])
            elif len(sf_list) > 1:
                clip_name = f"{os.path.basename(sf_list[0])} (+{len(sf_list)-1})"
            elif video_file:
                clip_name = os.path.basename(video_file)
            else:
                clip_name = os.path.basename(audio_path)
        else:
            fallback_a1 = (
                self.main_window.txt("lbl_a1_timeline_audio", "A1: Timeline Audio")
                if self.main_window and hasattr(self.main_window, "txt")
                else "A1: Timeline Audio"
            )
            clip_name = os.path.basename(video_file) if video_file else (
                f"A1: {snap.get('timeline_name')}" if snap.get("timeline_name") else (
                    fallback_a1 if snap.get("source_type") == "resolve" and not audio_path else os.path.basename(audio_path)
                )
            )

        num_video_clips = len([sf for sf in source_files if os.path.splitext(sf)[1].lower() in (".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm")])
        is_resolve = (snap.get("source_type") == "resolve")
        eng = getattr(self.main_window, "engine", None) if self.main_window else None
        clips_info = getattr(eng, "current_clips_info", None) or []
        first_vid_height = 0
        for ci in clips_info:
            if isinstance(ci, dict) and ci.get("has_video"):
                try:
                    first_vid_height = max(first_vid_height, int(ci.get("height") or 0))
                except Exception:
                    pass
                break
        if first_vid_height <= 0:
            try:
                first_vid_height = int(snap.get("first_video_height") or 0)
            except Exception:
                first_vid_height = 0

        _prefs_file = {}
        if eng and hasattr(eng, "load_preferences"):
            try:
                _prefs_file = eng.load_preferences() or {}
            except Exception:
                _prefs_file = {}
        file_proxy_on = bool(_prefs_file.get("file_mode_proxy_enabled", config.DEFAULT_SETTINGS["file_mode_proxy_enabled"]))
        file_proxy_threshold = str(_prefs_file.get("file_mode_proxy_threshold", config.DEFAULT_SETTINGS["file_mode_proxy_threshold"]) or "above_1080p").lower()
        file_proxy_res = str(_prefs_file.get("file_mode_proxy_resolution", config.DEFAULT_SETTINGS["file_mode_proxy_resolution"]) or "360p").lower()

        has_ready_proxy = bool(proxy_path and os.path.isfile(proxy_path))
        is_proxy_cancelled = bool(getattr(self.main_window, "_proxy_render_cancelled", False)) if self.main_window else False
        is_single_4k_file = (snap_type == "file" and num_video_clips == 1 and first_vid_height > 1080)
        single_matches_threshold = (
            snap_type == "file"
            and num_video_clips == 1
            and config.video_meets_proxy_threshold(first_vid_height, file_proxy_threshold)
        )
        has_bg_worker = bool(self.main_window and getattr(self.main_window, "_proxy_worker", None) and self.main_window._proxy_worker.isRunning())
        has_res_worker = bool(self.main_window and getattr(self.main_window, "_resolve_proxy_worker", None) and self.main_window._resolve_proxy_worker.isRunning())
        has_clips_probe_worker = bool(self.main_window and getattr(self.main_window, "_clips_probe_worker", None) and self.main_window._clips_probe_worker.isRunning())
        # INVARIANT (#023): Never display an active "Initializing render..." spinner
        # when no proxy or clip-probe worker is actually running.
        is_bg_proxy_pending = (
            not has_ready_proxy
            and (
                has_bg_worker
                or has_res_worker
                or (
                    has_clips_probe_worker
                    and ((num_video_clips > 1) or (single_matches_threshold and file_proxy_on))
                )
            )
        )
        clips_count = len(getattr(self.main_window, "_current_clips_layout", []) or [])
        is_complex_resolve = bool(snap.get("is_complex_video"))
        if is_resolve and snap.get("is_complex_video") is None and not has_ready_proxy:
            rh = getattr(self.main_window, "resolve_handler", None) or getattr(eng, "resolve_handler", None)
            _rh_conn = getattr(rh, "is_connected", False) if rh is not None else False
            if callable(_rh_conn):
                try:
                    _rh_conn = bool(_rh_conn())
                except Exception:
                    _rh_conn = False
            if rh and _rh_conn:
                try:
                    is_complex_resolve = bool(rh.has_complex_timeline_video(snap.get("timeline_name")))
                    snap["is_complex_video"] = is_complex_resolve
                except Exception:
                    pass
        _txt = self.main_window.txt if (self.main_window and hasattr(self.main_window, "txt")) else (lambda k, d="": d or k)
        _proxy_enabled_pref = bool(_prefs_file.get("resolve_render_timeline_proxy", config.DEFAULT_SETTINGS["resolve_render_timeline_proxy"]))

        if is_proxy_cancelled and not has_ready_proxy and not has_bg_worker and not has_res_worker:
            target_source = audio_path
            self.video_preview_widget.show_proxy_cancelled(
                _txt("msg_proxy_cancelled", "Proxy render cancelled."),
                _txt("btn_retry_proxy_render", "Retry render"),
            )
            is_audio_only_now = False
        elif is_resolve and (clips_count > 1 or is_complex_resolve) and not has_ready_proxy:
            # INVARIANT: Never play desynced raw source media when Resolve timeline has trimmed
            # head (left_offset > 0), multiple clips, or complex tracks before proxy is ready.
            target_source = audio_path
            if has_res_worker:
                self.video_preview_widget.show_loading(True, _txt("msg_proxy_initializing", "Initializing render..."))
            elif not _proxy_enabled_pref:
                self.video_preview_widget.show_loading(False)
                self.video_preview_widget.show_proxy_disabled_banner(
                    True,
                    _txt("msg_resolve_proxy_disabled_preview", "DaVinci Resolve video proxy preview is disabled to save resources."),
                    _txt("lnk_enable_resolve_proxy_settings", "Enable in Settings -> DaVinci Resolve"),
                )
            else:
                self.video_preview_widget.show_loading(False)
                self.video_preview_widget.show_placeholder(True, _txt("lbl_davinci_timeline", "DaVinci Resolve Timeline"))
            is_audio_only_now = False
        elif is_resolve and not video_file and not has_ready_proxy and not _proxy_enabled_pref:
            target_source = audio_path
            self.video_preview_widget.show_loading(False)
            self.video_preview_widget.show_proxy_disabled_banner(
                True,
                _txt("msg_resolve_proxy_disabled_preview", "DaVinci Resolve video proxy preview is disabled to save resources."),
                _txt("lnk_enable_resolve_proxy_settings", "Enable in Settings -> DaVinci Resolve"),
            )
            is_audio_only_now = False
        elif is_bg_proxy_pending:
            target_source = audio_path
            if not self.video_preview_widget.loading_widget.isVisible():
                self.video_preview_widget.show_loading(True, _txt("msg_proxy_initializing", "Initializing render..."))
            is_audio_only_now = False
        else:
            target_source = video_file if (video_file and self.clean_ops is None) else audio_path
            if video_file:
                self.video_preview_widget.show_loading(False)
                self.video_preview_widget.show_placeholder(False)
                hint_dismissed = bool(getattr(self.main_window, "_file_proxy_hint_dismissed", False)) if self.main_window else False
                if is_single_4k_file and not has_ready_proxy and not file_proxy_on and not hint_dismissed:
                    self.video_preview_widget.show_file_proxy_hint(True, resolution=file_proxy_res)
                else:
                    self.video_preview_widget.show_file_proxy_hint(False)
                is_audio_only_now = False
            else:
                self.video_preview_widget.show_loading(False)
                self.video_preview_widget.show_placeholder(True, _txt("lbl_audio_only", "Audio Only"))
                is_audio_only_now = True

        # Auto-hide 16:9 video monitor on Audio-Only projects without overwriting saved video preference
        if is_audio_only_now:
            self._is_audio_only_source = True
            if self.show_video:
                self.show_video = False
                if hasattr(self, "btn_toggle_video"):
                    self.btn_toggle_video.blockSignals(True)
                    self.btn_toggle_video.setChecked(False)
                    self.btn_toggle_video.blockSignals(False)
                self._apply_modularity_state()
        elif getattr(self, "_is_audio_only_source", False):
            self._is_audio_only_source = False
            want_video = bool(getattr(self, "_pref_show_video", True))
            if self.show_video != want_video:
                self.show_video = want_video
                if hasattr(self, "btn_toggle_video"):
                    self.btn_toggle_video.blockSignals(True)
                    self.btn_toggle_video.setChecked(want_video)
                    self.btn_toggle_video.blockSignals(False)
                self._apply_modularity_state()

        if self._source_audio_path != target_source:
            self._source_audio_path = target_source
            self.original_audio_path = target_source
            if self.player is not None:
                cur_pos_ms = max(0, int(round(float(getattr(self, "_start_pos_s", 0.0) or 0.0) * 1000.0)))
                self._swapping_media_source = True
                try:
                    self.player.setSource(QUrl.fromLocalFile(target_source))
                finally:
                    self._swapping_media_source = False
                if not is_audio_only_now:
                    self._prime_video_frame_at(cur_pos_ms)
            self.clean_ops = None
            self.current_word_idx = -1
            self.last_jumped_ts = -1.0

        self.waveform_timeline.load_from_audio(audio_path, clip_name=clip_name)
        if self.main_window and hasattr(self.main_window, "_current_clips_layout") and self.main_window._current_clips_layout:
            self.waveform_timeline.set_clips_layout(self.main_window._current_clips_layout)
        self.waveform_timeline.set_words_data(words)
        if eng and hasattr(eng, "load_preferences"):
            try:
                _p = eng.load_preferences() or {}
                self._cached_legacy_offset = float(_p.get("offset", 0.133))
            except Exception:
                pass
        self._refresh_seek_time_labels()

    def _on_open_resolve_proxy_settings(self) -> None:
        if self.main_window and hasattr(self.main_window, "_open_resolve_proxy_settings"):
            self.main_window._open_resolve_proxy_settings()

    def _on_proxy_cancel_requested(self) -> None:
        if self.main_window and hasattr(self.main_window, "_cancel_active_proxy_render"):
            self.main_window._cancel_active_proxy_render()

    def _on_proxy_retry_requested(self) -> None:
        if self.main_window and hasattr(self.main_window, "_retry_last_proxy_render"):
            self.main_window._retry_last_proxy_render()

    def _on_enable_file_proxy_requested(self) -> None:
        if self.main_window and hasattr(self.main_window, "_enable_file_proxy_from_preview"):
            self.main_window._enable_file_proxy_from_preview()

    def _on_file_proxy_hint_dismissed(self) -> None:
        if self.main_window is not None:
            self.main_window._file_proxy_hint_dismissed = True

    def release_media_for_file(self, target_path: str) -> None:
        if not target_path or self.player is None:
            return
        try:
            target_abs = os.path.abspath(target_path)
            cur_local = self.player.source().toLocalFile() if self.player.source().isValid() else ""
            cur_src = os.path.abspath(self._source_audio_path) if getattr(self, "_source_audio_path", None) else ""
            if (cur_local and os.path.abspath(cur_local) == target_abs) or (cur_src == target_abs):
                self._restore_skip_cut_mute()
                self.player.stop()
                self.player.setSource(QUrl())
                self._source_audio_path = None
                self.original_audio_path = None
        except Exception:
            pass

    def detach_player(self) -> None:
        self._fetch_gen = int(getattr(self, "_fetch_gen", 0)) + 1
        self._fetching_audio = False
        self._restore_skip_cut_mute()
        if self.player is None:
            return
        try:
            self.player.stop()
            self.player.setSource(QUrl())
        except Exception:
            pass
        self._source_audio_path = None
        self.original_audio_path = None

    def refresh_resolve_proxy_banner(self) -> None:
        if not self.main_window:
            return
        snap = getattr(self.main_window, "_transcription_source", None) or {}
        if snap.get("source_type") != "resolve":
            return
        eng = getattr(self.main_window, "engine", None)
        proxy_path = getattr(eng, "current_proxy_video_path", None) if eng else None
        if proxy_path and os.path.isfile(proxy_path):
            return
        if self.video_preview_widget.loading_widget.isVisible():
            return
        if self.video_preview_widget.video_widget is not None and self.video_preview_widget.video_widget.isVisible():
            return
        prefs = eng.load_preferences() if (eng and hasattr(eng, "load_preferences")) else {}
        proxy_on = bool(prefs.get("resolve_render_timeline_proxy", config.DEFAULT_SETTINGS["resolve_render_timeline_proxy"]))
        _txt = self.main_window.txt if hasattr(self.main_window, "txt") else (lambda k, d="": d or k)
        if not proxy_on:
            self.video_preview_widget.show_proxy_disabled_banner(
                True,
                _txt("msg_resolve_proxy_disabled_preview", "DaVinci Resolve video proxy preview is disabled to save resources."),
                _txt("lnk_enable_resolve_proxy_settings", "Enable in Settings -> DaVinci Resolve"),
            )
        else:
            self.video_preview_widget.show_proxy_disabled_banner(False)
            from gui.controllers.background_lifecycle_controller import is_analysis_busy
            aw = getattr(self.main_window, "_analysis_worker", None)
            aw_running = bool(aw is not None and getattr(aw, "isRunning", lambda: False)() is True)
            analyze_t = getattr(self.main_window, "analyze_thread", None)
            legacy_running = bool(analyze_t is not None and getattr(analyze_t, "isRunning", lambda: False)() is True)
            is_transcribing = is_analysis_busy(
                bool(getattr(self.main_window, "_is_live_transcribing", False) is True),
                aw_running,
                legacy_running,
            )
            has_proxy_worker = bool(
                getattr(self.main_window, "_resolve_proxy_worker", None)
                and getattr(self.main_window._resolve_proxy_worker, "isRunning", lambda: False)() is True
            )
            if not is_transcribing and not has_proxy_worker and hasattr(self.main_window, "_maybe_start_resolve_timeline_proxy"):
                self.main_window._maybe_start_resolve_timeline_proxy()

    def _prime_video_frame_at(self, pos_ms: int) -> None:
        if self.player is None:
            return
        self._pending_initial_frame_pos_ms = max(0, int(pos_ms))
        try:
            if self.player.mediaStatus() in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
                self._apply_pending_initial_frame()
        except Exception:
            pass

    def _apply_pending_initial_frame(self) -> None:
        if self.player is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            play_seek = getattr(self, "_pending_play_seek_ms", None)
            if play_seek is not None:
                self._pending_play_seek_ms = None
                try:
                    self.player.setPosition(max(0, int(play_seek)))
                except Exception:
                    pass
            self._pending_initial_frame_pos_ms = None
            return

        target_ms = getattr(self, "_pending_initial_frame_pos_ms", None)
        if target_ms is None:
            return
        self._pending_initial_frame_pos_ms = None
        target_ms = max(0, int(target_ms))
        dur = self.get_total_duration()
        if dur > 0:
            target_ms = min(target_ms, int(round(dur * 1000.0)))

        try:
            vw = getattr(getattr(self, "video_preview_widget", None), "video_widget", None)
            if vw is not None and hasattr(vw, "prime_next_frame"):
                vw.prime_next_frame()
            self._start_pos_s = target_ms / 1000.0
            self._clock_anchor_pos_s = self._start_pos_s
            self._vis_t = self._start_pos_s
            self._last_player_pos_ms = target_ms
            if target_ms > 0:
                self.player.setPosition(target_ms)
            # INVARIANT (#019): Transition StoppedState -> PausedState on LoadedMedia so Qt 6
            # decodes and paints the exact frame at the current playhead without playing audio.
            self.player.pause()
            if hasattr(self, "waveform_timeline") and self.waveform_timeline is not None:
                self.waveform_timeline.set_playhead_time(self._start_pos_s)
            self._refresh_seek_time_labels(self._start_pos_s)
        except Exception:
            pass

    def set_background_proxy_video(self, proxy_path: str):
        if not proxy_path or not os.path.isfile(proxy_path):
            return
        self.video_preview_widget.show_loading(False)
        self.video_preview_widget.show_placeholder(False)
        if getattr(self, "_is_audio_only_source", False):
            self._is_audio_only_source = False
            want_video = bool(getattr(self, "_pref_show_video", True))
            if self.show_video != want_video:
                self.show_video = want_video
                if hasattr(self, "btn_toggle_video"):
                    self.btn_toggle_video.blockSignals(True)
                    self.btn_toggle_video.setChecked(want_video)
                    self.btn_toggle_video.blockSignals(False)
                self._apply_modularity_state()
        if self.player is None:
            self._source_audio_path = proxy_path
            self.original_audio_path = proxy_path
            self.video_preview_widget.show_placeholder(True)
            return
        was_playing = (self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
        cur_t_s = max(0.0, float(self._get_audio_t() or 0.0))
        pos = max(int(round(cur_t_s * 1000.0)), int(self.player.position() or 0) if was_playing else 0)
        dur = self.get_total_duration()
        if dur > 0 and pos > int(round(dur * 1000)):
            pos = int(round(dur * 1000))
        self._source_audio_path = proxy_path
        self.original_audio_path = proxy_path
        self._swapping_media_source = True
        try:
            self.player.setSource(QUrl.fromLocalFile(proxy_path))
        finally:
            self._swapping_media_source = False
        if pos > 0:
            self.player.setPosition(pos)
        self._start_pos_s = pos / 1000.0
        self._clock_anchor_pos_s = self._start_pos_s
        self._clock_anchor_wall_t = time.monotonic()
        self._vis_t = self._start_pos_s
        self._vis_wall_t = self._clock_anchor_wall_t
        self._seek_target_ms = int(pos)
        self._seek_pending_until = time.monotonic() + 0.50
        self._seek_settling = True
        self._clock_baseline_ms = int(pos)
        self._last_player_pos_ms = int(pos)
        if was_playing and not (dur > 0 and pos >= int(round(dur * 1000))):
            self._pending_play_seek_ms = pos if pos > 0 else None
            self._clock_sync_active = True
            self._clock_priming = True
            self.player.play()
        else:
            self._prime_video_frame_at(pos)
            if hasattr(self, "waveform_timeline") and self.waveform_timeline is not None:
                self.waveform_timeline.set_playhead_time(self._start_pos_s)
            self._refresh_seek_time_labels(self._start_pos_s)

    def load_assembled_audio(self, assembled_audio_path: Optional[str] = None, clean_ops: Optional[List[Dict[str, Any]]] = None) -> None:
        self.clean_ops = None
        self.lbl_status.hide()
        self.controls_widget.show()
        if isinstance(self.slider_seek, QWidget):
            self.slider_seek.show()
        self._apply_modularity_state()
        if getattr(self, "is_collapsed", False):
            self.content_widget.hide()
        else:
            self.content_widget.show()
        self.skip_cuts = True
        if hasattr(self, "btn_skip_cuts"):
            self.btn_skip_cuts.setChecked(True)
        self._clear_highlights()
        self.show()

        words = []
        if self.main_window and hasattr(self.main_window, "text_canvas"):
            words = getattr(self.main_window.text_canvas, "words_data", []) or []
        if not words and hasattr(self, "waveform_timeline"):
            words = getattr(self.waveform_timeline, "_words_data", []) or []
        if words and hasattr(self, "waveform_timeline"):
            self.waveform_timeline.set_words_data(words)
        if self.main_window and hasattr(self.main_window, "engine") and self.main_window.engine:
            try:
                _p = self.main_window.engine.load_preferences() or {}
                self._cached_legacy_offset = float(_p.get("offset", 0.133))
            except Exception:
                pass
        self._refresh_seek_time_labels()

    # -------------------------------------------------------------------------
    # Playback Controls & Adaptive PLL Sync
    # -------------------------------------------------------------------------

    def set_position_ms(self, ms: int, force_word_idx: Optional[int] = None, is_skip_cut: bool = False) -> None:
        dur = self.get_total_duration()
        ms = max(0, min(int(round(dur * 1000)), int(ms))) if dur > 0 else max(0, int(ms))
        now_mono = time.monotonic()
        self._start_pos_s = ms / 1000.0
        self._real_start_time = time.time()
        self._clock_anchor_pos_s = self._start_pos_s
        self._clock_anchor_wall_t = now_mono
        self._vis_t = self._start_pos_s
        self._vis_wall_t = now_mono
        self._seek_target_ms = int(ms)
        self._clock_baseline_ms = int(ms)
        self._last_player_pos_ms = int(ms)
        self._pos_tick_count = 0
        self._last_pos_tick_wall_t = 0.0
        self._last_pos_tick_media_s = -1.0
        self._reset_boost_sink()

        is_playing = bool(self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState)
        if is_skip_cut:
            self._seek_pending_until = now_mono + 0.35
            self._skip_cut_settle_until = now_mono + 0.35
            self._seek_settling = True
            if is_playing:
                self._clock_sync_active = True
            self._clock_priming = False
        else:
            self._seek_pending_until = now_mono + 0.50
            self._skip_cut_settle_until = 0.0
            self._seek_settling = True
            if is_playing:
                self._clock_sync_active = True
                self._clock_priming = True

        if self.player is not None:
            self.player.setPosition(ms)
            if (
                not is_playing
                and not getattr(self, "_is_audio_only_source", False)
                and self.player.playbackState() == QMediaPlayer.StoppedState
                and self.player.source().isValid()
            ):
                self._prime_video_frame_at(ms)
        self._at_timeline_end = bool(dur > 0 and self._start_pos_s >= max(0.0, dur - 0.05))

        if force_word_idx is not None and force_word_idx >= 0:
            self.resume_follow()
            self._force_highlight_idx = force_word_idx
            self._force_highlight_until = time.time() + 0.3

        self.waveform_timeline.set_playhead_time(self._start_pos_s)
        self.sync_playback()

    def get_total_duration(self) -> float:
        if hasattr(self, "waveform_timeline") and getattr(self.waveform_timeline, "_duration", 0.0) > 0:
            return self.waveform_timeline._duration
        if self.clean_ops:
            fps = getattr(self.main_window.resolve_handler, "fps", 24.0) if self.main_window else 24.0
            total_f = sum(op["e"] - op["s"] for op in self.clean_ops)
            if total_f > 0:
                return total_f / fps
        canvas = getattr(self.main_window, "text_canvas", None)
        if canvas and getattr(canvas, "words_data", None):
            return float(canvas.words_data[-1].get("end", 0.0))
        if self.player is not None:
            dur = self.player.duration()
            if dur > 0:
                return dur / 1000.0
        return 0.0

    def _on_media_status_changed(self, status) -> None:
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            if getattr(self, "_pending_initial_frame_pos_ms", None) is not None or getattr(self, "_pending_play_seek_ms", None) is not None:
                self._apply_pending_initial_frame()
        if status == QMediaPlayer.BufferingMedia:
            if time.monotonic() < float(getattr(self, "_skip_cut_settle_until", 0.0) or 0.0):
                return
            self._clock_priming = True
            self._clock_anchor_wall_t = time.monotonic()
        elif status == QMediaPlayer.StalledMedia:
            self._clock_priming = True
            self._clock_anchor_wall_t = time.monotonic()

    def _on_player_position_changed(self, pos_ms: int) -> None:
        if not getattr(self, "_clock_sync_active", False):
            return
        if self.player is None or self.player.playbackState() != QMediaPlayer.PlayingState:
            return
        try:
            pos_ms = int(pos_ms)
        except Exception:
            return
        if pos_ms < 0:
            return

        now_mono = time.monotonic()
        seek_until = float(getattr(self, "_seek_pending_until", 0.0) or 0.0)
        seek_target = int(getattr(self, "_seek_target_ms", -1))
        in_skip_settle = bool(now_mono < float(getattr(self, "_skip_cut_settle_until", 0.0) or 0.0))
        rate = float(self.player.playbackRate() or 1.0)
        forward_tol_ms = max(150, int(round(200.0 * max(1.0, rate))))

        if getattr(self, "_seek_settling", False):
            # INVARIANT (Point 13): Keep backward stale-seek rejection strict (-150ms) while
            # scaling forward tolerance with playbackRate so 1.5x/2.0x/3.0x seeks settle promptly.
            if seek_target >= 0 and (pos_ms < seek_target - 150 or pos_ms > seek_target + forward_tol_ms):
                if now_mono < seek_until:
                    return
                self._seek_settling = False
                self._seek_pending_until = 0.0
                self._skip_cut_settle_until = 0.0
            else:
                if pos_ms == getattr(self, "_clock_baseline_ms", -1) and now_mono < seek_until:
                    self._clock_anchor_pos_s = pos_ms / 1000.0
                    self._clock_anchor_wall_t = now_mono
                    if not in_skip_settle:
                        self._vis_t = self._clock_anchor_pos_s
                        self._vis_wall_t = now_mono
                    self._last_player_pos_ms = pos_ms
                    return
                self._seek_settling = False
                self._seek_pending_until = 0.0
                self._skip_cut_settle_until = 0.0

        if getattr(self, "_clock_priming", False):
            baseline = int(getattr(self, "_clock_baseline_ms", -1))
            if baseline >= 0 and abs(pos_ms - baseline) < 5:
                return
            self._clock_priming = False

        pos_s = pos_ms / 1000.0
        last_tick_w = float(getattr(self, "_last_pos_tick_wall_t", 0.0) or 0.0)
        last_tick_m = float(getattr(self, "_last_pos_tick_media_s", -1.0))

        if last_tick_w > 0.0 and pos_s > last_tick_m + 0.004:
            dt_wall = now_mono - last_tick_w
            if 0.008 <= dt_wall <= 0.45:
                self._pos_tick_count = int(getattr(self, "_pos_tick_count", 0)) + 1
                prev_iv = float(getattr(self, "_pos_tick_interval_s", 0.055) or 0.055)
                if self._pos_tick_count == 2:
                    self._pos_tick_interval_s = max(0.055, min(0.25, 0.5 * prev_iv + 0.5 * dt_wall))
                elif self._pos_tick_count >= 3:
                    self._pos_tick_interval_s = max(0.045, min(0.25, 0.65 * prev_iv + 0.35 * dt_wall))
            self._last_pos_tick_wall_t = now_mono
            self._last_pos_tick_media_s = pos_s
        elif last_tick_w <= 0.0:
            self._pos_tick_count = 1
            self._pos_tick_interval_s = 0.055
            self._last_pos_tick_wall_t = now_mono
            self._last_pos_tick_media_s = pos_s

        cur_vis_wall = float(getattr(self, "_vis_wall_t", 0.0) or 0.0)
        cur_vis_base = float(getattr(self, "_vis_t", pos_s))
        cur_vis = (cur_vis_base + max(0.0, now_mono - cur_vis_wall) * rate) if cur_vis_wall > 0.0 else pos_s
        if 0.0 < (cur_vis - pos_s) <= 0.045 * rate:
            self._vis_t = cur_vis
        else:
            self._vis_t = pos_s
        self._vis_wall_t = now_mono
        self._clock_anchor_pos_s = pos_s
        self._clock_anchor_wall_t = now_mono
        self._last_player_pos_ms = pos_ms

    def _get_audio_t(self) -> float:
        # INVARIANT: During active playback, playhead & transcript highlighting stay anchored
        # to QMediaPlayer.position() (never open-loop wall-clock time ahead of buffered audio).
        if self.player is None:
            return getattr(self, "_start_pos_s", 0.0)
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            return getattr(self, "_start_pos_s", self.player.position() / 1000.0)
        if not getattr(self, "_clock_sync_active", False):
            return getattr(self, "_start_pos_s", 0.0) + (time.time() - getattr(self, "_real_start_time", 0.0)) * self.player.playbackRate()

        try:
            cur_ms = int(self.player.position())
        except Exception:
            cur_ms = -1
        if cur_ms >= 0 and cur_ms != getattr(self, "_last_player_pos_ms", -1):
            self._on_player_position_changed(cur_ms)

        if getattr(self, "_clock_priming", False):
            return float(getattr(self, "_clock_anchor_pos_s", 0.0))

        now_mono = time.monotonic()
        in_skip_settle = bool(now_mono < float(getattr(self, "_skip_cut_settle_until", 0.0) or 0.0))
        try:
            mstatus = self.player.mediaStatus()
            if mstatus == QMediaPlayer.StalledMedia or (mstatus == QMediaPlayer.BufferingMedia and not in_skip_settle):
                return float(getattr(self, "_clock_anchor_pos_s", 0.0))
        except Exception:
            pass

        rate = float(self.player.playbackRate() or 1.0)
        anchor_s = float(getattr(self, "_clock_anchor_pos_s", 0.0))
        tick_count = int(getattr(self, "_pos_tick_count", 0))
        if tick_count >= 2:
            tick_iv = float(getattr(self, "_pos_tick_interval_s", 0.055) or 0.055)
            adaptive_win = min(0.25, max(0.060, tick_iv * 1.35))
        else:
            adaptive_win = 0.060
        max_lead = max(0.045, adaptive_win * rate)

        vis_wall = float(getattr(self, "_vis_wall_t", 0.0) or 0.0)
        if vis_wall > 0.0:
            vis_raw = float(getattr(self, "_vis_t", anchor_s)) + max(0.0, now_mono - vis_wall) * rate
        else:
            vis_raw = anchor_s + max(0.0, now_mono - float(getattr(self, "_clock_anchor_wall_t", now_mono))) * rate
        return max(anchor_s, min(anchor_s + max_lead, vis_raw))

    def _on_audio_outputs_changed(self) -> None:
        if getattr(self, "_applying_audio_device", False):
            return
        invalidate_audio_outputs_cache()
        if sys.platform == "darwin":
            tmr = getattr(self, "_audio_hotplug_timer", None)
            if tmr is None:
                tmr = QTimer(self)
                tmr.setSingleShot(True)
                tmr.setInterval(180)
                tmr.timeout.connect(lambda: self.apply_audio_output_device(self._selected_audio_device_id, force_rebind=True))
                self._audio_hotplug_timer = tmr
            tmr.start()
            return
        self.apply_audio_output_device(self._selected_audio_device_id, force_rebind=True)

    def apply_audio_output_device(self, device_id: Optional[str] = None, force_rebind: bool = False) -> bool:
        if device_id is not None:
            self._selected_audio_device_id = str(device_id or "auto").strip() or "auto"
        if self.player is None or getattr(self, "_applying_audio_device", False):
            return False
        self._applying_audio_device = True
        try:
            if not _qt_object_valid(self) or not _qt_object_valid(self.player):
                return False

            target_dev = resolve_audio_output_device(self._selected_audio_device_id)
            if target_dev is None or target_dev.isNull():
                return False

            cur_out = getattr(self, "audio_output", None)
            cur_id = ""
            if cur_out is not None:
                try:
                    cur_dev = cur_out.device()
                    if cur_dev is not None and not cur_dev.isNull():
                        cur_id = bytes(cur_dev.id()).decode("utf-8", errors="ignore")
                except Exception:
                    pass
            target_id = bytes(target_dev.id()).decode("utf-8", errors="ignore")

            if (not force_rebind) and cur_out is not None and cur_id == target_id:
                return True

            was_playing = (self.player.playbackState() == QMediaPlayer.PlayingState)
            cur_pos_ms = int(self.player.position() or 0)
            vol_pct = int(self.slider_vol.value()) if hasattr(self, "slider_vol") and self.slider_vol else 100
            # INVARIANT (Point 13): Preserve the user's real mute state (not a transient skip-cut mute)
            # across audio device hotplug, then cancel the pending skip-cut timer and re-apply boost routing.
            was_muted = (
                bool(self._pre_skip_muted_state)
                if getattr(self, "_skip_cut_muted_by_us", False)
                else (bool(cur_out.isMuted()) if cur_out is not None else False)
            )
            self._restore_skip_cut_mute()

            self._teardown_boost_sink()
            try:
                new_out = QAudioOutput(target_dev, self)
                new_out.setVolume(0.0 if vol_pct > 100 else (vol_pct / 100.0))
                new_out.setMuted(was_muted)
                self.player.setAudioOutput(new_out)
                if cur_out is not None and cur_out is not new_out:
                    try:
                        cur_out.deleteLater()
                    except Exception:
                        pass
                self.audio_output = new_out
                self._apply_volume_routing(vol_pct)
                if was_playing:
                    if cur_pos_ms > 0:
                        self.player.setPosition(cur_pos_ms)
                    now_mono = time.monotonic()
                    self._clock_sync_active = True
                    self._clock_priming = True
                    self._clock_baseline_ms = int(cur_pos_ms)
                    self._last_player_pos_ms = int(cur_pos_ms)
                    self._clock_anchor_pos_s = cur_pos_ms / 1000.0
                    self._clock_anchor_wall_t = now_mono
                    self._vis_t = self._clock_anchor_pos_s
                    self._vis_wall_t = now_mono
                    self._pos_tick_count = 0
                    self._last_pos_tick_wall_t = 0.0
                    self._last_pos_tick_media_s = -1.0
                    self._seek_target_ms = int(cur_pos_ms)
                    self._seek_pending_until = now_mono + 0.50
                    self._skip_cut_settle_until = 0.0
                    self._seek_settling = True
                    self.player.play()
                return True
            except Exception as e:
                from osdoc import log_warn
                log_warn(f"apply_audio_output_device failed ({e}); keeping existing output.")
                if cur_out is not None:
                    try:
                        cur_out.setDevice(target_dev)
                        self._apply_volume_routing(vol_pct)
                        return True
                    except Exception:
                        pass
                return False
        finally:
            self._applying_audio_device = False

    def _start_playback_now(self) -> None:
        if self.player is None:
            return
        if self._selected_audio_device_id in ("", "auto"):
            target_dev = resolve_audio_output_device("auto")
            cur_out = getattr(self, "audio_output", None)
            cur_id = ""
            if cur_out is not None:
                try:
                    cdev = cur_out.device()
                    if cdev is not None and not cdev.isNull():
                        cur_id = bytes(cdev.id()).decode("utf-8", errors="ignore")
                except Exception:
                    pass
            target_id = bytes(target_dev.id()).decode("utf-8", errors="ignore") if (target_dev is not None and not target_dev.isNull()) else ""
            if target_id and target_id != cur_id:
                self.apply_audio_output_device("auto", force_rebind=True)
        dur = self.get_total_duration()
        pos_s = self.player.position() / 1000.0
        eff_s = max(pos_s, getattr(self, "_start_pos_s", 0.0))
        if getattr(self, "_at_timeline_end", False) or (dur > 0 and eff_s >= max(0.0, dur - 0.05)):
            self._at_timeline_end = False
            self.player.setPosition(0)
            self._start_pos_s = 0.0
            if hasattr(self, "waveform_timeline") and self.waveform_timeline:
                self.waveform_timeline.set_playhead_time(0.0)
            if self.slider_seek:
                self.slider_seek.setValue(0)
            self.lbl_timecode.setText(self._format_timecode(0.0))
            self._refresh_seek_time_labels(0.0)
        else:
            self._start_pos_s = eff_s
        self.resume_follow()
        if hasattr(self, "waveform_timeline") and self.waveform_timeline:
            self.waveform_timeline.ensure_playhead_visible_on_play()
        cur_pos_ms = int(self.player.position() or 0)
        now_mono = time.monotonic()
        self._reset_boost_sink()
        self._clock_sync_active = True
        self._clock_priming = True
        self._clock_baseline_ms = cur_pos_ms
        self._last_player_pos_ms = cur_pos_ms
        self._clock_anchor_pos_s = float(self._start_pos_s)
        self._clock_anchor_wall_t = now_mono
        self._vis_t = float(self._start_pos_s)
        self._vis_wall_t = now_mono
        self._pos_tick_interval_s = 0.055
        self._pos_tick_count = 0
        self._last_pos_tick_wall_t = 0.0
        self._last_pos_tick_media_s = -1.0
        self._skip_cut_settle_until = 0.0
        self._skip_cut_cooldowns.clear()
        self._seek_settling = False
        self._seek_pending_until = 0.0
        self._real_start_time = time.time()
        if hasattr(self, "slider_vol") and self.slider_vol is not None:
            self._apply_volume_routing(self.slider_vol.value())
        self.player.play()
        self.update_timer.start()

    def _pause_playback_now(self) -> None:
        if self.player is None:
            return
        self._restore_skip_cut_mute()
        cur_t = self._get_audio_t()
        dur = self.get_total_duration()
        if dur > 0:
            cur_t = min(dur, cur_t)
        self._start_pos_s = max(0.0, cur_t)
        self._clock_sync_active = False
        self._clock_priming = False
        self._seek_settling = False
        self._skip_cut_settle_until = 0.0
        self._reset_boost_sink()
        self._at_timeline_end = bool(dur > 0 and self._start_pos_s >= max(0.0, dur - 0.05))
        self.player.pause()

    def toggle_play(self) -> None:
        if self.player is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self._pause_playback_now()
        else:
            self._start_playback_now()

    def shuttle_stop(self) -> None:
        if self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState:
            self._pause_playback_now()
        if hasattr(self, "cb_speed") and self.cb_speed.currentText() != "1.0x":
            self.cb_speed.setCurrentText("1.0x")

    def shuttle_forward(self) -> None:
        if self.player is None:
            return
        ladder = ["1.0x", "1.5x", "2.0x", "3.0x"]
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            if hasattr(self, "cb_speed"):
                cur_txt = self.cb_speed.currentText()
                try:
                    cur_val = float(cur_txt.rstrip("x"))
                except Exception:
                    cur_val = 1.0
                if cur_val < 1.0 or cur_txt not in ladder:
                    self.cb_speed.setCurrentText("1.0x")
            self._start_playback_now()
            return
        if hasattr(self, "cb_speed"):
            try:
                cur_val = float(self.cb_speed.currentText().rstrip("x"))
            except Exception:
                cur_val = 1.0
            for step_txt in ladder:
                if float(step_txt.rstrip("x")) > cur_val + 0.01:
                    self.cb_speed.setCurrentText(step_txt)
                    return

    def shuttle_reverse(self) -> None:
        if self.player is None:
            return
        ladder = ["1.0x", "1.5x", "2.0x", "3.0x"]
        if self.player.playbackState() == QMediaPlayer.PlayingState and hasattr(self, "cb_speed"):
            try:
                cur_val = float(self.cb_speed.currentText().rstrip("x"))
            except Exception:
                cur_val = 1.0
            if cur_val > 1.01:
                prev_txt = "1.0x"
                for step_txt in ladder:
                    if float(step_txt.rstrip("x")) < cur_val - 0.01:
                        prev_txt = step_txt
                self.cb_speed.setCurrentText(prev_txt)
                return
        self.set_position_ms(int(max(0.0, self._get_audio_t() - 1.5) * 1000))

    def on_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        if state == QMediaPlayer.PlayingState:
            self.btn_play.update_icon("player_pause")
            self.update_timer.start()
            vol = self.slider_vol.value()
            self._apply_volume_routing(vol)
            self._force_system_volume(vol)
        else:
            self.btn_play.update_icon("player_play")
            self.update_timer.stop()
            self._reset_boost_sink()
            self._restore_skip_cut_mute()
            if state == QMediaPlayer.StoppedState:
                if getattr(self, "_swapping_media_source", False):
                    return
                self._at_timeline_end = False
                self._start_pos_s = 0.0
                self._clock_sync_active = False
                self._clock_priming = False
                self._seek_settling = False
                self._skip_cut_settle_until = 0.0
                self._clear_highlights()
                self.waveform_timeline.set_playhead_time(0.0)
                self._refresh_seek_time_labels(0.0)

    def skip_forward(self) -> None:
        self.resume_follow()
        target_t = self._get_audio_t() + 3.0
        dur = self.get_total_duration()
        if dur > 0:
            target_t = min(dur, target_t)
        self.set_position_ms(int(round(target_t * 1000)))

    def skip_backward(self) -> None:
        self.resume_follow()
        self.set_position_ms(int(max(0.0, self._get_audio_t() - 3.0) * 1000))

    def _apply_volume_routing(self, v: int) -> None:
        v = max(0, min(MAX_VOLUME_PCT, int(v)))
        self._boost_volume_pct = v
        use_boost = bool(v > 100 and self._audio_buffer_output is not None and QAudioSink is not None)
        if getattr(self, "audio_output", None) is not None:
            self.audio_output.setVolume(0.0 if use_boost else (v / 100.0))
        if self.player is not None and hasattr(self.player, "setAudioBufferOutput"):
            try:
                cur_abo = self.player.audioBufferOutput() if hasattr(self.player, "audioBufferOutput") else None
                if use_boost:
                    if cur_abo is not self._audio_buffer_output:
                        self.player.setAudioBufferOutput(self._audio_buffer_output)
                elif cur_abo is not None:
                    self.player.setAudioBufferOutput(None)
            except Exception:
                pass
        if not use_boost:
            self._teardown_boost_sink()

    def _flush_volume_pref(self) -> None:
        if self.main_window and hasattr(self.main_window, "engine") and self.main_window.engine:
            try:
                val = int(self.slider_vol.value()) if hasattr(self, "slider_vol") else 100
                self.main_window.engine.save_preferences({"preview_audio_volume": max(0, min(MAX_VOLUME_PCT, val))})
            except Exception:
                pass

    def _on_volume_changed(self, v: int, save_pref: bool = True) -> None:
        v = max(0, min(MAX_VOLUME_PCT, int(v)))
        self._apply_volume_routing(v)
        self._force_system_volume(v)
        if save_pref and hasattr(self, "_vol_save_timer"):
            self._vol_save_timer.start()
        if getattr(self, "_vol_hovered", False) or (hasattr(self, "slider_vol") and getattr(self.slider_vol, "_dragging", False)):
            self._show_vol_tooltip(v)
        from gui.utils import get_layout_icon_path
        path = get_layout_icon_path("volume-max.png" if v > 70 else ("volume-mid.png" if v >= 40 else "volume-min.png"))
        pixmap = QPixmap(path)
        if not pixmap.isNull():
            dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 1.0
            s = config.S(18)
            pixmap = pixmap.scaled(int(s * dpr), int(s * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pixmap.setDevicePixelRatio(dpr)
        self.lbl_vol_icon.setPixmap(pixmap)

    def change_speed(self, text: str) -> None:
        if not text.endswith("x") or self.player is None:
            return
        try:
            new_rate = float(text[:-1])
        except ValueError:
            return
        self._boost_rate = float(new_rate)
        if self._boost_wsola is not None:
            self._boost_wsola.reset()
        self._reset_boost_sink()
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            now_mono = time.monotonic()
            cur_t = self._get_audio_t()
            self._start_pos_s = cur_t
            self._real_start_time = time.time()
            self._clock_anchor_pos_s = cur_t
            self._clock_anchor_wall_t = now_mono
            self._vis_t = cur_t
            self._vis_wall_t = now_mono
        self.player.setPlaybackRate(new_rate)

    def is_playing(self) -> bool:
        return bool(self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState)

    # -------------------------------------------------------------------------
    # Transcript Follow & Seek Handlers
    # -------------------------------------------------------------------------

    def resume_follow(self) -> None:
        self._transcript_follow_paused = False
        self._transcript_left_view = False
        self._timeline_follow_paused = False

    def pause_timeline_follow(self) -> None:
        self._timeline_follow_paused = True

    def _is_current_word_visible_in_transcript(self) -> bool:
        idx = getattr(self, "current_word_idx", -1)
        canvas = getattr(self.main_window, "text_canvas", None)
        scroll_area = getattr(self.main_window, "scroll_area", None)
        if idx < 0 or not canvas or not scroll_area or not getattr(canvas, "words_data", None) or idx >= len(canvas.words_data):
            return False
        rect = canvas.words_data[idx].get("_rect")
        if rect is None:
            return False
        vbar = scroll_area.verticalScrollBar()
        vp_top = vbar.value()
        return (rect.bottom() >= vp_top) and (rect.top() <= vp_top + scroll_area.viewport().height())

    def _is_current_word_in_safe_zone(self) -> bool:
        idx = getattr(self, "current_word_idx", -1)
        canvas = getattr(self.main_window, "text_canvas", None)
        scroll_area = getattr(self.main_window, "scroll_area", None)
        if idx < 0 or not canvas or not scroll_area or not getattr(canvas, "words_data", None) or idx >= len(canvas.words_data):
            return False
        rect = canvas.words_data[idx].get("_rect")
        if rect is None:
            return False
        vp_h = scroll_area.viewport().height()
        if vp_h <= 0:
            return False
        vp_top = scroll_area.verticalScrollBar().value()
        vp_bot = vp_top + vp_h
        margin = vp_h * 0.18
        if rect.height() >= vp_h * 0.64:
            return (rect.bottom() >= vp_top) and (rect.top() <= vp_bot)
        return (rect.top() >= vp_top + margin) and (rect.bottom() <= vp_bot - margin)

    def _on_manual_transcript_scroll(self, *_args) -> None:
        if getattr(self, "_programmatic_scroll", False):
            return
        if not (getattr(self, "tgl_centered", None) and self.tgl_centered.isChecked()):
            return
        self._transcript_follow_paused = True
        if not self._is_current_word_visible_in_transcript():
            self._transcript_left_view = True
        elif getattr(self, "_transcript_left_view", False) and self._is_current_word_in_safe_zone():
            self._transcript_follow_paused = False
            self._transcript_left_view = False

    def _on_user_scroll(self, action: int) -> None:
        self._on_manual_transcript_scroll(action)

    def _on_tgl_centered_changed(self, state: bool) -> None:
        if self.main_window and hasattr(self.main_window, "engine") and self.main_window.engine:
            try:
                self.main_window.engine.save_preferences({"preview_keep_centered": bool(state)})
            except Exception:
                pass
        self.resume_follow()
        if state:
            self._center_current_word()
            wt = getattr(self, "waveform_timeline", None)
            if wt is not None and getattr(wt, "_zoom_level", 1.0) > 1.01 and getattr(wt, "_duration", 0.0) > 0:
                wt.scroll_to_time(max(0.0, getattr(wt, "_playhead_time", 0.0) - wt.visible_duration() * 0.15))

    def _center_current_word(self) -> None:
        if getattr(self, "_transcript_follow_paused", False) or getattr(self, "current_word_idx", -1) == -1:
            return
        canvas = getattr(self.main_window, "text_canvas", None)
        if not canvas or not getattr(canvas, "words_data", None):
            return
        words = canvas.words_data
        if 0 <= self.current_word_idx < len(words) and "_rect" in words[self.current_word_idx]:
            rect = words[self.current_word_idx]["_rect"]
            scroll_area = getattr(self.main_window, "scroll_area", None)
            if scroll_area:
                vbar = scroll_area.verticalScrollBar()
                new_val = max(vbar.minimum(), min(int(rect.center().y() - scroll_area.viewport().height() / 2), vbar.maximum()))
                if new_val != vbar.value():
                    self._programmatic_scroll = True
                    try:
                        vbar.setValue(new_val)
                    finally:
                        self._programmatic_scroll = False

    def _on_seek_pressed(self) -> None:
        self._seek_dragging = True
        self.resume_follow()
        if self.slider_seek:
            self._on_seek_moved(self.slider_seek.value(), sync_resolve=False)

    def _on_seek_released(self) -> None:
        from PySide6.QtGui import QGuiApplication
        self._seek_dragging = False
        is_jump = bool(QGuiApplication.queryKeyboardModifiers() & (Qt.ControlModifier | Qt.AltModifier))
        if self.slider_seek:
            self._on_seek_moved(self.slider_seek.value(), sync_resolve=is_jump)

    def _on_seek_moved(self, value: int, sync_resolve: bool = False) -> None:
        dur = self.get_total_duration()
        if dur <= 0:
            return
        pct = max(0.0, min(1.0, float(value) / 1000.0))
        final_dur = self.get_final_duration()
        if final_dur > 0.001:
            t = 0.0 if value <= 0 else (dur if value >= 1000 else self._final_to_raw_time(pct * final_dur))
        else:
            t = pct * dur
        audio_pos_s = self._original_to_audio_time(t) if self.clean_ops else t
        self.set_position_ms(int(audio_pos_s * 1000))
        if sync_resolve and self.main_window and hasattr(self.main_window, "_jump_playhead"):
            self.main_window._jump_playhead(t)
        self.lbl_timecode.setText(self._format_timecode(t))
        self._refresh_seek_time_labels(audio_pos_s)
        if hasattr(self, "waveform_timeline") and self.waveform_timeline:
            self.waveform_timeline.set_playhead_time(audio_pos_s)
        self._update_highlight_at_time(t)

    def _on_waveform_seek_requested(self, timestamp_s: float, sync_resolve: bool = False) -> None:
        wt = getattr(self, "waveform_timeline", None)
        if not (wt is not None and getattr(wt, "_cursor_follow_active", False)):
            self.resume_follow()
        dur = self.get_total_duration()
        if dur > 0:
            timestamp_s = max(0.0, min(dur, timestamp_s))
        audio_pos_s = self._original_to_audio_time(timestamp_s) if self.clean_ops else timestamp_s
        self.set_position_ms(int(round(audio_pos_s * 1000)))
        if sync_resolve and self.main_window and hasattr(self.main_window, "_jump_playhead"):
            self.main_window._jump_playhead(timestamp_s)

    def _on_word_timing_changed(self) -> None:
        self._highlight_cache_gen += 1
        self._highlight_cache_key = None
        cur_t = max(0.0, float(getattr(self, "_start_pos_s", 0.0)))
        wt = getattr(self, "waveform_timeline", None)
        if wt is not None and getattr(wt, "_duration", 0.0) > 0:
            cur_t = float(getattr(wt, "_playhead_time", cur_t))
        self._update_highlight_at_time(self._audio_to_original_time(cur_t) if self.clean_ops else cur_t)

    # -------------------------------------------------------------------------
    # Timeline Math Delegation (gui.components.player.timeline_clock)
    # -------------------------------------------------------------------------

    def _get_fps(self) -> float:
        return float(getattr(self.main_window.resolve_handler, "fps", 24.0)) if (self.main_window and getattr(self.main_window, "resolve_handler", None)) else 24.0

    def _format_timecode(self, seconds: float) -> str:
        fps = 24.0
        start_frame = 0
        rh = getattr(self.main_window, "resolve_handler", None) if self.main_window else None
        if rh:
            fps = float(rh.fps or 24.0)
            try:
                start_frame = int(rh.get_timeline_start_frame() or 0)
            except Exception:
                start_frame = 0
        return format_smpte_timecode(seconds, fps=fps, start_frame=start_frame)

    def _audio_to_original_time(self, audio_t: float) -> float:
        return audio_to_original_time(self.clean_ops, audio_t, fps=self._get_fps())

    def _original_to_audio_time(self, orig_t: float) -> float:
        return original_to_audio_time(self.clean_ops, orig_t, fps=self._get_fps())

    @staticmethod
    def _format_mmss(seconds: float) -> str:
        return format_mmss(seconds)

    def _ensure_cut_cache(self) -> None:
        wf_tl = getattr(self, "waveform_timeline", None)
        raw_dur = max(0.0, float(self.get_total_duration()))
        cuts_ver = getattr(wf_tl, "_cuts_version", 0) if wf_tl is not None else -1
        cache_key = (id(wf_tl) if wf_tl is not None else 0, cuts_ver, round(raw_dur, 4))
        if getattr(self, "_cut_cache_version", None) == cache_key and getattr(self, "_cut_cache_obj", None) is not None:
            return
        cache = build_cut_cache(
            getattr(wf_tl, "_timeline_segments", None) if wf_tl is not None else None,
            getattr(wf_tl, "_cut_ranges", None) if wf_tl is not None else None,
            raw_dur,
        )
        self._cut_cache_obj = cache
        self._cached_cut_intervals = cache.cut_intervals
        self._cached_cut_starts = cache.cut_starts
        self._cached_cut_ends = cache.cut_ends
        self._cached_cut_prefix_dur = cache.cut_prefix_dur
        self._cached_kept_prefix_end = cache.kept_prefix_end
        self._cached_final_duration = cache.final_duration
        self._cut_cache_version = cache_key

    def get_final_duration(self) -> float:
        self._ensure_cut_cache()
        return float(self._cached_final_duration)

    def _raw_to_final_time(self, raw_t: float) -> float:
        self._ensure_cut_cache()
        return raw_to_final_time(self._cut_cache_obj, raw_t, self.get_total_duration())

    def _final_to_raw_time(self, final_t: float) -> float:
        self._ensure_cut_cache()
        return final_to_raw_time(self._cut_cache_obj, final_t, self.get_total_duration())

    def _compute_seek_slider_value(self, raw_t: float) -> int:
        self._ensure_cut_cache()
        return compute_seek_slider_value(self._cut_cache_obj, raw_t, self.get_total_duration())

    def _refresh_seek_time_labels(self, raw_t: Optional[float] = None) -> None:
        lbl_curr = getattr(self, "lbl_time_curr", None)
        lbl_tot = getattr(self, "lbl_time_total", None)
        if lbl_curr is None and lbl_tot is None:
            return
        raw_dur = max(0.0, float(self.get_total_duration()))
        final_dur = self.get_final_duration()
        if raw_t is None:
            raw_t = max(0.0, float(getattr(self, "_start_pos_s", 0.0)))
            wt = getattr(self, "waveform_timeline", None)
            if wt is not None and getattr(wt, "_duration", 0.0) > 0:
                raw_t = float(getattr(wt, "_playhead_time", raw_t))
        final_cur = self._raw_to_final_time(raw_t)
        tot_txt = self._format_mmss(final_dur)
        cur_txt = self._format_mmss(final_cur)
        if lbl_curr is not None and cur_txt != getattr(self, "_last_curr_mmss", None):
            self._last_curr_mmss = cur_txt
            min_w = max(
                config.S(38),
                lbl_tot.fontMetrics().horizontalAdvance(tot_txt) + config.S(6) if lbl_tot else config.S(38),
                lbl_curr.fontMetrics().horizontalAdvance(cur_txt) + config.S(6),
            )
            if lbl_curr.width() != min_w:
                lbl_curr.setFixedWidth(min_w)
            lbl_curr.setText(cur_txt)
            if lbl_tot is not None and lbl_tot.width() != min_w:
                lbl_tot.setFixedWidth(min_w)
        if lbl_tot is not None and (
            tot_txt != getattr(self, "_last_tot_mmss", None)
            or round(raw_dur, 2) != getattr(self, "_last_tot_raw_dur", None)
        ):
            self._last_tot_mmss = tot_txt
            self._last_tot_raw_dur = round(raw_dur, 2)
            min_w = max(
                config.S(38),
                lbl_tot.fontMetrics().horizontalAdvance(tot_txt) + config.S(6),
                lbl_curr.fontMetrics().horizontalAdvance(cur_txt) + config.S(6) if lbl_curr else config.S(38),
            )
            if lbl_tot.width() != min_w:
                lbl_tot.setFixedWidth(min_w)
            if lbl_curr is not None and lbl_curr.width() != min_w:
                lbl_curr.setFixedWidth(min_w)
            lbl_tot.setText(tot_txt)
            tpl = (
                self.main_window.txt("tt_final_duration_clock", "Final duration after cuts: {final} (Original: {orig}, Removed: -{cut})")
                if (self.main_window and hasattr(self.main_window, "txt"))
                else "Final duration after cuts: {final} (Original: {orig}, Removed: -{cut})"
            )
            lbl_tot.setToolTip(
                tpl.replace("{final}", tot_txt)
                .replace("{orig}", self._format_mmss(raw_dur))
                .replace("{cut}", self._format_mmss(max(0.0, raw_dur - final_dur)))
            )
        if not getattr(self, "_seek_dragging", False) and self.slider_seek and raw_dur > 0:
            new_slider_val = self._compute_seek_slider_value(raw_t)
            if new_slider_val != self._last_seek_val:
                self._last_seek_val = new_slider_val
                self.slider_seek.setValue(new_slider_val)

    def get_cut_intervals(self) -> List[Tuple[float, float]]:
        self._ensure_cut_cache()
        return self._cached_cut_intervals

    def _stop_at_timeline_end(self, dur: float) -> None:
        dur = max(0.0, float(dur))
        # INVARIANT: Always pause and clamp playhead at timeline end; underlying raw media
        # (e.g., tail-trimmed DaVinci Resolve clips) must never keep playing past dur.
        self._restore_skip_cut_mute()
        if self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        if hasattr(self, "update_timer") and self.update_timer.isActive():
            self.update_timer.stop()
        self._start_pos_s = dur
        self._real_start_time = time.time()
        self._clock_sync_active = False
        self._clock_priming = False
        self._seek_settling = False
        self._skip_cut_settle_until = 0.0
        self._reset_boost_sink()
        self._at_timeline_end = True
        target_ms = int(round(dur * 1000))
        if self.player is not None and abs(self.player.position() - target_ms) > 20:
            self.player.setPosition(target_ms)
        self.lbl_timecode.setText(self._format_timecode(self._audio_to_original_time(dur) if self.clean_ops else dur))
        self._refresh_seek_time_labels(dur)
        if not getattr(self, "_seek_dragging", False) and self.slider_seek:
            self.slider_seek.setValue(1000 if dur > 0 else 0)
        if hasattr(self, "waveform_timeline") and self.waveform_timeline:
            self.waveform_timeline.set_playhead_time(dur)

    def sync_playback(self) -> None:
        if getattr(self, "is_collapsed", False):
            self._clear_highlights()
            return
        canvas = getattr(self.main_window, "text_canvas", None)
        if not canvas or not getattr(canvas, "words_data", None):
            return

        dur = self.get_total_duration()
        audio_t = max(0.0, self._get_audio_t())
        is_playing = (self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState)

        if dur > 0 and audio_t >= dur:
            if is_playing:
                self._stop_at_timeline_end(dur)
                return
            audio_t = dur

        now_mono = time.monotonic()
        skip_seek_active = bool(getattr(self, "_seek_settling", False) and now_mono < float(getattr(self, "_seek_pending_until", 0.0) or 0.0))
        if getattr(self, "skip_cuts", False) and is_playing and not skip_seek_active:
            self._ensure_cut_cache()
            found_cut = find_cut_for_skip(self._cut_cache_obj, audio_t)
            if found_cut is not None:
                c_start, c_end = found_cut
                if dur > 0 and c_end >= dur - 0.05:
                    self._stop_at_timeline_end(dur)
                    return
                cut_key = (int(round(c_start * 1000)), int(round(c_end * 1000)))
                if self._skip_cut_cooldowns.get(cut_key, 0.0) <= now_mono:
                    self._skip_cut_cooldowns[cut_key] = now_mono + 0.25
                    if len(self._skip_cut_cooldowns) > 32:
                        self._skip_cut_cooldowns = {k: v for k, v in self._skip_cut_cooldowns.items() if v > now_mono}
                    target_ms = int(math.ceil(c_end * 1000.0)) + 2
                    use_boost = bool(
                        getattr(self, "_boost_volume_pct", 100) > 100
                        and self._audio_buffer_output is not None
                        and QAudioSink is not None
                    )
                    if (not use_boost) and getattr(self, "audio_output", None) is not None:
                        # INVARIANT (Point 13): Capture user's prior mute state once per skip-cut mute
                        # window and use the single cancellable _skip_unmute_timer (never anonymous singleShot).
                        if not getattr(self, "_skip_cut_muted_by_us", False):
                            self._pre_skip_muted_state = bool(self.audio_output.isMuted())
                            self._skip_cut_muted_by_us = True
                        self.audio_output.setMuted(True)
                    self.set_position_ms(target_ms, is_skip_cut=True)
                    if not use_boost:
                        tmr = getattr(self, "_skip_unmute_timer", None)
                        if tmr is not None:
                            tmr.start(35)
                    return

        orig_t = self._audio_to_original_time(audio_t) if self.clean_ops else audio_t
        tc_str = self._format_timecode(orig_t)
        if tc_str != getattr(self, "_last_timecode_str", None):
            self._last_timecode_str = tc_str
            self.lbl_timecode.setText(tc_str)
        self._refresh_seek_time_labels(audio_t)

        if hasattr(self, "waveform_timeline") and self.waveform_timeline:
            self.waveform_timeline.set_playhead_time(audio_t)

        if time.time() < getattr(self, "_force_highlight_until", 0.0):
            found_idx = getattr(self, "_force_highlight_idx", -1)
            if found_idx != getattr(self, "current_word_idx", -1):
                old_w = getattr(self, "_active_highlighted_word", None)
                self._clear_highlights()
                self.current_word_idx = found_idx
                new_w = None
                if 0 <= found_idx < len(canvas.words_data):
                    new_w = canvas.words_data[found_idx]
                    new_w["_audio_active"] = True
                    self._active_highlighted_word = new_w
                self._repaint_highlight_words(canvas, old_w, new_w)
                if found_idx >= 0 and getattr(self, "tgl_centered", None) and self.tgl_centered.isChecked():
                    self._apply_soft_keep_centered_on_word_change()
        else:
            self._update_highlight_at_time(orig_t)

    def _apply_soft_keep_centered_on_word_change(self) -> None:
        wt = getattr(self, "waveform_timeline", None)
        if wt is not None and getattr(wt, "_cursor_follow_active", False):
            return
        if not (getattr(self, "tgl_centered", None) and self.tgl_centered.isChecked()):
            return
        if getattr(self, "current_word_idx", -1) < 0:
            return
        if getattr(self, "_transcript_follow_paused", False):
            if not self._is_current_word_visible_in_transcript():
                self._transcript_left_view = True
            elif getattr(self, "_transcript_left_view", False) and self._is_current_word_in_safe_zone():
                self._transcript_follow_paused = False
                self._transcript_left_view = False
                self._center_current_word()
        else:
            self._center_current_word()

    def _get_cached_highlight_index(self, words: List[Dict[str, Any]]) -> Tuple[List[float], List[int]]:
        wt = getattr(self, "waveform_timeline", None)
        timings_ver = getattr(wt, "_word_timings_version", getattr(wt, "_cuts_version", 0)) if wt is not None else 0
        key = (id(words), len(words), timings_ver, getattr(self, "_highlight_cache_gen", 0))
        if getattr(self, "_highlight_cache_key", None) == key:
            return self._cached_eff_starts, self._cached_word_indices
        eff_starts, word_indices = build_highlight_index(words, default_legacy_offset=float(getattr(self, "_cached_legacy_offset", 0.133)))
        self._highlight_cache_key = key
        self._cached_eff_starts = eff_starts
        self._cached_word_indices = word_indices
        return eff_starts, word_indices

    def _repaint_highlight_words(self, canvas, old_w, new_w) -> None:
        if canvas is None:
            return
        rects = [w.get("_rect") for w in (old_w, new_w) if isinstance(w, dict) and w.get("_rect") is not None]
        if not rects:
            if old_w is not None or new_w is not None:
                canvas.update()
            return
        w_total = canvas.width()
        for r in rects:
            canvas.update(QRect(0, max(0, r.top() - 8), w_total, r.height() + 16))

    def _update_highlight_at_time(self, orig_t: float) -> None:
        canvas = getattr(self.main_window, "text_canvas", None)
        words = getattr(canvas, "words_data", None) if canvas else None
        if not words:
            return
        eff_starts, word_indices = self._get_cached_highlight_index(words)
        if not eff_starts:
            return
        found_idx = find_highlight_word_index(eff_starts, word_indices, orig_t)
        if found_idx != getattr(self, "current_word_idx", -1):
            old_w = getattr(self, "_active_highlighted_word", None)
            self._clear_highlights()
            self.current_word_idx = found_idx
            new_w = None
            if found_idx >= 0:
                new_w = words[found_idx]
                new_w["_audio_active"] = True
                self._active_highlighted_word = new_w
            self._repaint_highlight_words(canvas, old_w, new_w)
            if found_idx >= 0:
                self._apply_soft_keep_centered_on_word_change()

    def _clear_highlights(self, force_full_scan: bool = False) -> None:
        canvas = getattr(self.main_window, "text_canvas", None)
        active_w = getattr(self, "_active_highlighted_word", None)
        if active_w is not None and not force_full_scan:
            active_w.pop("_audio_active", None)
            self._active_highlighted_word = None
            self._repaint_highlight_words(canvas, active_w, None)
            return
        self._active_highlighted_word = None
        if canvas and canvas.words_data and (force_full_scan or getattr(self, "current_word_idx", -1) >= 0):
            for w in canvas.words_data:
                w.pop("_audio_active", None)
            canvas.update()

    # -------------------------------------------------------------------------
    # Software Boost Sink (>100%..150%) & Linux pactl Volume Routing
    # -------------------------------------------------------------------------

    def _reset_boost_sink(self) -> None:
        if hasattr(self, "_boost_pcm_queue"):
            self._boost_pcm_queue.clear()
        if getattr(self, "_boost_wsola", None) is not None:
            self._boost_wsola.reset()
        sink = getattr(self, "_audio_sink", None)
        if sink is not None:
            try:
                sink.reset()
                self._audio_sink_io = None
            except Exception:
                self._teardown_boost_sink()

    def _teardown_audio_buffer_output(self) -> None:
        # INVARIANT: Always destroy QAudioBufferOutput synchronously BEFORE QMediaPlayer is deleted
        # (Qt 6 QtMultimedia UAF bug: setAudioBufferOutput(None) leaves QAudioBufferOutputPrivate::mediaPlayer dangling).
        abo = getattr(self, "_audio_buffer_output", None)
        self._audio_buffer_output = None
        player = getattr(self, "player", None)
        if player is not None:
            try:
                import shiboken6
                player_valid = bool(shiboken6.isValid(player))
            except Exception:
                player_valid = True
            if player_valid and hasattr(player, "setAudioBufferOutput"):
                try:
                    player.setAudioBufferOutput(None)
                except Exception:
                    pass
        if abo is None:
            return
        try:
            abo.audioBufferReceived.disconnect(self._on_boost_audio_buffer)
        except Exception:
            pass
        try:
            import shiboken6
            if shiboken6.isValid(abo):
                shiboken6.delete(abo)
        except Exception:
            try:
                abo.setParent(None)
                abo.deleteLater()
            except Exception:
                pass

    def _teardown_boost_sink(self) -> None:
        if hasattr(self, "_boost_drain_timer") and self._boost_drain_timer.isActive():
            self._boost_drain_timer.stop()
        if hasattr(self, "_boost_pcm_queue"):
            self._boost_pcm_queue.clear()
        self._boost_wsola = None
        sink = getattr(self, "_audio_sink", None)
        self._audio_sink = None
        self._audio_sink_io = None
        self._sink_format = None
        if sink is not None:
            try:
                sink.stop()
                sink.deleteLater()
            except Exception:
                pass

    def _ensure_boost_sink(self, fmt: QAudioFormat) -> bool:
        if QAudioSink is None or not fmt.isValid():
            return False
        cur_fmt = getattr(self, "_sink_format", None)
        if (
            self._audio_sink is not None
            and cur_fmt is not None
            and cur_fmt.sampleRate() == fmt.sampleRate()
            and cur_fmt.channelCount() == fmt.channelCount()
            and cur_fmt.sampleFormat() == fmt.sampleFormat()
        ):
            # INVARIANT: After _reset_boost_sink() (pause/seek/stop), QAudioSink enters StoppedState
            # and its QIODevice closes. Always restart it before writing so >100% Play is never silent!
            stopped_state = getattr(getattr(QAudio, "State", QAudio), "StoppedState", None)
            try:
                is_stopped = (stopped_state is not None and self._audio_sink.state() == stopped_state)
            except Exception:
                is_stopped = False
            io_open = bool(self._audio_sink_io is not None and getattr(self._audio_sink_io, "isOpen", lambda: True)())
            if not is_stopped and io_open:
                if hasattr(self, "_boost_drain_timer") and not self._boost_drain_timer.isActive():
                    self._boost_drain_timer.start()
                return True
            try:
                new_io = self._audio_sink.start()
                if new_io is not None:
                    self._audio_sink_io = new_io
                    if hasattr(self, "_boost_drain_timer") and not self._boost_drain_timer.isActive():
                        self._boost_drain_timer.start()
                    return True
            except Exception:
                pass
            self._teardown_boost_sink()

        self._teardown_boost_sink()
        dev = resolve_audio_output_device(self._selected_audio_device_id)
        if dev is None or dev.isNull():
            return False
        sink_fmt = QAudioFormat(fmt)
        if not dev.isFormatSupported(sink_fmt):
            sink_fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not dev.isFormatSupported(sink_fmt):
                sink_fmt = dev.nearestFormat(sink_fmt)
        try:
            sink = QAudioSink(dev, sink_fmt, self)
            sr = max(8000, int(sink_fmt.sampleRate() or 44100))
            ch = max(1, int(sink_fmt.channelCount() or 2))
            bps = max(1, int(sink_fmt.bytesPerSample() or 2))
            sink.setBufferSize(max(1024, int(sr * ch * bps * 0.045)))
            io_dev = sink.start()
            if io_dev is None:
                sink.deleteLater()
                return False
            self._audio_sink = sink
            self._audio_sink_io = io_dev
            self._sink_format = sink_fmt
            self._boost_wsola = _WsolaTimeStretch(ch, int(fmt.sampleRate() or sr))
            self._boost_drain_timer.start()
            return True
        except Exception:
            self._teardown_boost_sink()
            return False

    def _drain_boost_sink(self) -> None:
        sink = getattr(self, "_audio_sink", None)
        io_dev = getattr(self, "_audio_sink_io", None)
        q = getattr(self, "_boost_pcm_queue", None)
        if sink is None or io_dev is None or not q:
            return
        try:
            free = int(sink.bytesFree())
            if free > 0:
                n = min(free, len(q))
                written = int(io_dev.write(bytes(q[:n])))
                if written > 0:
                    del q[:written]
        except Exception:
            pass

    @staticmethod
    def _decode_pcm_to_float32(raw: bytes, sample_fmt: QAudioFormat.SampleFormat, channels: int) -> Optional[np.ndarray]:
        return decode_pcm_to_float32(raw, sample_fmt, channels)

    @staticmethod
    def _encode_float32_to_pcm(frames: np.ndarray, sample_fmt: QAudioFormat.SampleFormat) -> bytes:
        return encode_float32_to_pcm(frames, sample_fmt)

    def _on_boost_audio_buffer(self, buf) -> None:
        if getattr(self, "_boost_volume_pct", 100) <= 100 or self.player is None:
            return
        if self.player.playbackState() != QMediaPlayer.PlayingState and not getattr(self, "_clock_sync_active", False):
            return
        if getattr(self, "_seek_settling", False) and getattr(self, "_seek_target_ms", -1) >= 0:
            if time.monotonic() < float(getattr(self, "_seek_pending_until", 0.0) or 0.0):
                try:
                    st_us = int(buf.startTime())
                    if st_us >= 0 and abs((st_us / 1000.0) - self._seek_target_ms) > 250.0:
                        return
                except Exception:
                    pass
        try:
            fmt = buf.format()
            if not self._ensure_boost_sink(fmt):
                return
            sink_fmt = self._sink_format or fmt
            ch_in = max(1, int(fmt.channelCount() or 1))
            ch_out = max(1, int(sink_fmt.channelCount() or ch_in))
            arr = self._decode_pcm_to_float32(bytes(buf.data()), fmt.sampleFormat(), ch_in)
            if arr is None:
                return
            if ch_in != ch_out:
                if ch_in == 1 and ch_out >= 2:
                    arr = np.repeat(arr, ch_out, axis=1)
                elif ch_in > ch_out:
                    arr = arr[:, :ch_out]
                else:
                    arr = np.concatenate([arr, np.zeros((arr.shape[0], ch_out - ch_in), dtype=np.float32)], axis=1)

            rate = float(self.player.playbackRate() or getattr(self, "_boost_rate", 1.0) or 1.0)
            if self._boost_wsola is not None and abs(rate - 1.0) >= 0.01:
                arr = self._boost_wsola.process(arr, rate)
                if arr.shape[0] == 0:
                    return

            y = apply_boost_soft_limiter(arr, self._boost_volume_pct)
            pcm_bytes = self._encode_float32_to_pcm(y, sink_fmt.sampleFormat())
            if pcm_bytes:
                self._boost_pcm_queue.extend(pcm_bytes)
                sr = max(8000, int(sink_fmt.sampleRate() or 44100))
                bps = max(1, int(sink_fmt.bytesPerSample() or 2))
                frame_b = ch_out * bps
                max_q = max(frame_b, int(sr * 0.120) * frame_b)
                if len(self._boost_pcm_queue) > max_q:
                    excess = ((len(self._boost_pcm_queue) - max_q) // frame_b) * frame_b
                    if excess > 0:
                        del self._boost_pcm_queue[:excess]
                self._drain_boost_sink()
        except Exception:
            pass

    def closeEvent(self, event) -> None:
        try:
            self._hide_vol_tooltip()
            self._stop_aux_timers_and_fetch()
            if hasattr(self, "update_timer") and self.update_timer is not None:
                self.update_timer.stop()
            if getattr(self, "player", None) is not None:
                try:
                    if hasattr(self.player, "setAudioBufferOutput"):
                        self.player.setAudioBufferOutput(None)
                except Exception:
                    pass
                self.player.stop()
                self.player.setSource(QUrl())
            self._teardown_audio_buffer_output()
            self._teardown_boost_sink()
            wt = getattr(self, "waveform_timeline", None)
            if wt is not None:
                if hasattr(wt, "_hide_bw_tooltip"):
                    wt._hide_bw_tooltip()
                if getattr(wt, "_worker", None) is not None and wt._worker.isRunning():
                    wt._worker.requestInterruption()
                    wt._worker.wait(1500)
                for _rw in list(getattr(wt, "_retiring_workers", []) or []):
                    if _rw is not None and _rw.isRunning():
                        _rw.requestInterruption()
                        _rw.wait(500)
                if hasattr(wt, "_retiring_workers"):
                    wt._retiring_workers = []
        except Exception:
            pass
        super().closeEvent(event)

    def _force_system_volume(self, v: int) -> None:
        if not sys.platform.startswith("linux"):
            return
        self._pending_pactl_vol = max(0, min(100, int(v)))
        if hasattr(self, "_pactl_vol_timer"):
            self._pactl_vol_timer.start()

    def _flush_system_volume(self) -> None:
        if not sys.platform.startswith("linux"):
            return
        target_v = max(0, min(100, int(getattr(self, "_pending_pactl_vol", 100))))
        pid = os.getpid()
        script_name = os.path.basename(sys.argv[0]) if sys.argv else ""

        def _task() -> None:
            set_linux_sink_input_volume(
                target_v,
                pid=pid,
                script_name=script_name,
                app_name="BadWordsApp",
            )

        threading.Thread(target=_task, daemon=True).start()
