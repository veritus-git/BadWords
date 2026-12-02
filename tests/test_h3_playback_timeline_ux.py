#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Regression tests for Pre-Release 4.2.0 Hotfix Session H3 (HF-06 .. HF-11)."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtMultimedia import QAudioFormat, QMediaPlayer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QMainWindow, QVBoxLayout, QWidget


def _ensure_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


def _make_mock_mw(prefs=None):
    import config
    from engine.audio_engine import AudioEngine

    pref_store = dict(config.DEFAULT_SETTINGS)
    if prefs:
        pref_store.update(prefs)

    eng = MagicMock()
    eng.load_preferences.side_effect = lambda: dict(pref_store)
    eng.save_preferences.side_effect = lambda upd: pref_store.update(upd) or True
    eng.resolve_handler = MagicMock()
    eng.resolve_handler.fps = 24.0
    eng.resolve_handler.get_timeline_start_frame.return_value = 86400
    eng.current_analysis_audio_path = None
    eng.last_audio_path = None
    eng.current_proxy_video_path = None
    eng.os_doc = MagicMock()
    eng.os_doc.settings = pref_store
    eng.os_doc.get_temp_folder.return_value = tempfile.gettempdir()
    eng.tune_silence_ranges = AudioEngine.tune_silence_ranges.__get__(eng)
    eng._apply_silence_overrides = AudioEngine._apply_silence_overrides.__get__(eng)
    eng.calculate_timeline_structure_with_cuts = AudioEngine.calculate_timeline_structure_with_cuts.__get__(eng)

    mw = QWidget()
    mw.engine = eng
    mw.resolve_handler = eng.resolve_handler
    mw.slider_seek = None
    mw.scroll_area = None
    mw.text_canvas = MagicMock()
    mw.text_canvas.words_data = []
    mw.text_canvas._inline_editor = None
    mw.text_canvas._inline_container = None
    mw._pref_store = pref_store
    mw.txt = lambda k, d="": (config.get_trans(k, "en") if config.get_trans(k, "en") != k else (d or k))
    return mw


class TestH3PlaybackTimelineUX(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()
        import config
        config.init_ui_scaling(cls.app, scale_pct=100, scale_mode="manual")
        cls.artifacts_dir = ROOT / "tests" / "artifacts"
        cls.artifacts_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    # HF-06: PreciseTimer, Adaptive PLL, Warm Skip Cuts, StartFrame Cache
    # ------------------------------------------------------------------ #
    def test_hf06_adaptive_pll_warm_skip_cuts_and_start_frame_cache(self):
        from api.resolve_handler import ResolveHandler
        from gui.components.audio_preview import AudioPreviewWidget

        # 1. ResolveHandler.get_timeline_start_frame() must cache per timeline and invalidate on refresh/switch
        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "native"
        rh.bridge_start_frame = 0
        rh.project = MagicMock()
        tl1 = MagicMock()
        tl1.GetStartFrame.return_value = 86400
        tl1.GetName.return_value = "TL1"
        tl2 = MagicMock()
        tl2.GetStartFrame.return_value = 108000
        tl2.GetName.return_value = "TL2"
        rh.timeline = tl1
        rh._cached_start_frame = None
        rh._cached_start_frame_tl_id = None
        rh._tracks_cache = {}
        rh._connect = MagicMock()

        self.assertEqual(rh.get_timeline_start_frame(), 86400)
        self.assertEqual(rh.get_timeline_start_frame(), 86400)
        self.assertEqual(rh.get_timeline_start_frame(), 86400)
        self.assertEqual(tl1.GetStartFrame.call_count, 1)  # Cached across 144 Hz ticks!

        rh.refresh_context(silent=True)
        self.assertIsNone(rh._cached_start_frame)
        self.assertEqual(rh.get_timeline_start_frame(), 86400)
        self.assertEqual(tl1.GetStartFrame.call_count, 2)

        rh.project.GetCurrentTimeline.return_value = tl2
        rh._do_set_current_timeline("TL2")
        self.assertEqual(rh.get_timeline_start_frame(), 108000)
        self.assertEqual(tl2.GetStartFrame.call_count, 1)

        # 2. AudioPreviewWidget: PreciseTimer + Adaptive PLL + warm Skip cuts
        mw = _make_mock_mw({"auto_cut_colors": ["bad"]})
        mw.text_canvas.words_data = [
            {"id": 0, "text": "hello", "start": 0.0, "end": 1.0, "status": "normal", "meta_asr_version": 2},
            {"id": 1, "text": "um", "start": 1.0, "end": 3.0, "status": "bad", "manual_status": "bad"},
            {"id": 2, "text": "world", "start": 3.0, "end": 6.0, "status": "normal"},
        ]
        ap = AudioPreviewWidget(mw, mw)
        try:
            self.assertEqual(ap.update_timer.timerType(), Qt.PreciseTimer)

            fake_state = {"val": QMediaPlayer.PlaybackState.PlayingState}
            fake_status = {"val": QMediaPlayer.MediaStatus.LoadedMedia}
            fake_pos = {"val": 500}
            ap.player = MagicMock()
            ap.player.playbackState.side_effect = lambda: fake_state["val"]
            ap.player.mediaStatus.side_effect = lambda: fake_status["val"]
            ap.player.position.side_effect = lambda: fake_pos["val"]
            ap.player.playbackRate.return_value = 1.0
            ap.waveform_timeline._duration = 6.0
            ap.waveform_timeline.set_words_data(mw.text_canvas.words_data)

            ap._start_pos_s = 0.5
            ap._start_playback_now()
            self.assertAlmostEqual(ap._pos_tick_interval_s, 0.055, places=4)

            # Tick 1 (still single tick -> conservative lead)
            fake_pos["val"] = 620
            ap._last_pos_tick_wall_t = 0.0
            ap._on_player_position_changed(620)
            self.assertEqual(ap._pos_tick_count, 1)

            # Simulate 140ms WASAPI/PipeWire hardware tick interval on tick 2 & 3
            ap._last_pos_tick_wall_t = time.monotonic() - 0.140
            fake_pos["val"] = 760
            ap._on_player_position_changed(760)
            self.assertEqual(ap._pos_tick_count, 2)
            self.assertGreater(ap._pos_tick_interval_s, 0.08)

            ap._last_pos_tick_wall_t = time.monotonic() - 0.140
            fake_pos["val"] = 900
            ap._on_player_position_changed(900)
            self.assertGreaterEqual(ap._pos_tick_count, 3)

            # With adapted PLL, 110ms after tick 3 playhead interpolates smoothly past 60ms without freezing!
            ap._vis_wall_t = time.monotonic() - 0.110
            ap._clock_anchor_wall_t = ap._vis_wall_t
            t_smooth = ap._get_audio_t()
            self.assertGreater(t_smooth, 0.900 + 0.095)

            # Micro-backstep guard: if visual is 10ms ahead of arriving hardware tick, don't snap backwards
            ap._vis_t = 1.020
            ap._vis_wall_t = time.monotonic()
            fake_pos["val"] = 1010
            ap._on_player_position_changed(1010)
            self.assertGreaterEqual(ap._vis_t, 1.020)

            # Warm Skip cuts: jump over [1.0, 3.0] -> ceil(3.0*1000)+2 = 3002, no priming freeze,
            # transient BufferingMedia ignored during 0.35s settle, and 250ms cooldown prevents double skip
            ap.skip_cuts = True
            ap._seek_settling = False
            ap._vis_t = 1.05
            ap._vis_wall_t = time.monotonic()
            ap._clock_anchor_pos_s = 1.05
            ap._clock_anchor_wall_t = time.monotonic()
            fake_pos["val"] = 1050
            ap.sync_playback()

            ap.player.setPosition.assert_called_with(3002)
            self.assertFalse(ap._clock_priming)
            self.assertTrue(ap._seek_settling)
            # Simulate transient BufferingMedia right after Skip cuts jump
            fake_status["val"] = QMediaPlayer.MediaStatus.BufferingMedia
            ap._on_media_status_changed(QMediaPlayer.MediaStatus.BufferingMedia)
            self.assertFalse(ap._clock_priming)
            ap._vis_wall_t = time.monotonic() - 0.040
            self.assertGreater(ap._get_audio_t(), 3.002 + 0.025)

            # 250ms per-cut cooldown blocks immediate re-trigger on same cut
            ap.player.setPosition.reset_mock()
            ap._seek_settling = False
            ap._clock_anchor_pos_s = 1.05
            ap._vis_t = 1.05
            ap._vis_wall_t = time.monotonic()
            fake_pos["val"] = 1050
            ap.sync_playback()
            ap.player.setPosition.assert_not_called()
        finally:
            ap.close()
            ap.deleteLater()
            mw.close()
            mw.deleteLater()
            self.app.processEvents()

    # ------------------------------------------------------------------ #
    # HF-07 & HF-08: Hold-C Cursor Follow + Keep Centered Default & Persist
    # ------------------------------------------------------------------ #
    def test_hf07_shortcut_c_migration_and_hold_follow_with_autorepeat_and_input_guards(self):
        from config.settings_defaults import DEFAULT_SETTINGS
        from osdoc import OSDoctor
        from gui.components.audio_preview import AudioPreviewWidget

        self.assertEqual(DEFAULT_SETTINGS["shortcuts"]["timeline_playhead_to_cursor"], "C")
        self.assertIs(DEFAULT_SETTINGS["preview_keep_centered"], True)

        # D4 one-time migration test on existing settings.json
        with tempfile.TemporaryDirectory() as td:
            sf = os.path.join(td, "settings.json")
            uf = os.path.join(td, "user.json")
            with open(sf, "w", encoding="utf-8") as f:
                json.dump({
                    "settings_version": "4.2.0",
                    "shortcuts": {"timeline_playhead_to_cursor": "", "mark_red": "1"},
                }, f)
            doc = OSDoctor.__new__(OSDoctor)
            doc.settings_file = sf
            doc.user_file = uf
            doc.is_legacy_updater_migration = lambda: False
            loaded = doc.load_settings()
            self.assertEqual(loaded["shortcuts"]["timeline_playhead_to_cursor"], "C")
            self.assertIs(loaded["preview_keep_centered"], True)

            # User later clears 'C' explicitly -> must stay "" on subsequent loads
            loaded["shortcuts"]["timeline_playhead_to_cursor"] = ""
            with open(sf, "w", encoding="utf-8") as f:
                json.dump(loaded, f)
            loaded2 = doc.load_settings()
            self.assertEqual(loaded2["shortcuts"]["timeline_playhead_to_cursor"], "")

            # If 'C' was already bound to another shortcut, D4 must NOT overwrite it
            with open(sf, "w", encoding="utf-8") as f:
                json.dump({
                    "settings_version": "4.2.0",
                    "shortcuts": {"timeline_playhead_to_cursor": "", "mark_red": "C"},
                }, f)
            loaded3 = doc.load_settings()
            self.assertEqual(loaded3["shortcuts"]["timeline_playhead_to_cursor"], "")

        # Hold-C cursor follow + isAutoRepeat + Keep centered suspension + input guard
        from gui.main_window import BadWordsGUI

        mw = _make_mock_mw()
        ap = AudioPreviewWidget(mw, mw)
        try:
            wt = ap.waveform_timeline
            wt.resize(800, 180)
            wt._duration = 10.0
            wt.set_zoom(4.0, center_time=5.0)
            wt.scroll_to_time(3.0)
            wt.show()
            ap.show()
            mw.show()
            self.app.processEvents()

            seeks = []
            wt.seek_requested.connect(lambda t, s: seeks.append(t))

            # Build minimal BadWordsGUI subclass host using real eventFilter / _cancel_cursor_follow
            class _FakeGuiHost(BadWordsGUI):
                def __init__(self):
                    QMainWindow.__init__(self)

                def closeEvent(self, ev):
                    ev.accept()

            host = _FakeGuiHost()
            host.engine = mw.engine
            host.waveform_timeline = wt
            host.audio_preview = ap
            host.text_canvas = mw.text_canvas
            host._stack = MagicMock()
            host._stack.currentIndex.return_value = 2
            host._is_input_widget = lambda w=None: isinstance(QApplication.focusWidget(), QLineEdit)
            host.isActiveWindow = lambda: True
            host._cursor_follow_active_key = None

            clip_r = wt._get_clip_rect()
            wt._hover_x = clip_r.x() + clip_r.width() * 0.25

            with patch.object(QApplication, "activeWindow", return_value=host):
                # 1. Press 'C' -> begins cursor follow & jumps playhead
                kp = QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.NoModifier, "c", False)
                self.assertTrue(host.eventFilter(wt, kp))
                self.assertTrue(wt._cursor_follow_active)
                self.assertEqual(len(seeks), 1)

                # 2. OS auto-repeat KeyRelease + KeyPress MUST NOT cancel hold-C!
                kr_rep = QKeyEvent(QEvent.KeyRelease, Qt.Key_C, Qt.NoModifier, "c", True)
                kp_rep = QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.NoModifier, "c", True)
                self.assertTrue(host.eventFilter(wt, kr_rep))
                self.assertTrue(host.eventFilter(wt, kp_rep))
                self.assertTrue(wt._cursor_follow_active)

                # 3. Moving mouse while holding C near right edge (>92%) must NOT trigger Keep centered Page Scroll!
                saved_view = wt._view_start_time
                wt._cursor_follow_last_seek_mono = time.monotonic() - 0.050
                mv = QMouseEvent(
                    QEvent.MouseMove,
                    QPointF(clip_r.x() + clip_r.width() * 0.96, clip_r.center().y()),
                    QPointF(clip_r.x() + clip_r.width() * 0.96, clip_r.center().y()),
                    Qt.NoButton, Qt.NoButton, Qt.NoModifier,
                )
                wt.mouseMoveEvent(mv)
                self.assertAlmostEqual(wt._view_start_time, saved_view, places=4)
                self.assertEqual(len(seeks), 2)

                # 4. Rapid mouse move within 16ms is throttled, then committed on real KeyRelease
                mv2 = QMouseEvent(
                    QEvent.MouseMove,
                    QPointF(clip_r.x() + clip_r.width() * 0.50, clip_r.center().y()),
                    QPointF(clip_r.x() + clip_r.width() * 0.50, clip_r.center().y()),
                    Qt.NoButton, Qt.NoButton, Qt.NoModifier,
                )
                wt.mouseMoveEvent(mv2)
                self.assertEqual(len(seeks), 2)  # Throttled!
                kr_real = QKeyEvent(QEvent.KeyRelease, Qt.Key_C, Qt.NoModifier, "c", False)
                self.assertTrue(host.eventFilter(wt, kr_real))
                self.assertFalse(wt._cursor_follow_active)
                self.assertEqual(len(seeks), 3)  # Pending move flushed on release!

                # 5. WindowDeactivate cancels active hold-C cleanly
                host.eventFilter(wt, kp)
                self.assertTrue(wt._cursor_follow_active)
                host.eventFilter(host, QEvent(QEvent.WindowDeactivate))
                self.assertFalse(wt._cursor_follow_active)

                # 6. Input widget focus blocks 'C'
                edit = QLineEdit(host)
                edit.show()
                edit.setFocus()
                self.app.processEvents()
                with patch.object(QApplication, "focusWidget", return_value=edit):
                    self.assertFalse(host.eventFilter(edit, kp))
                    self.assertFalse(wt._cursor_follow_active)
            host.close()
        finally:
            ap.close()
            ap.deleteLater()
            mw.close()
            mw.deleteLater()
            self.app.processEvents()

    def test_hf08_keep_centered_default_and_persistence(self):
        from gui.components.audio_preview import AudioPreviewWidget

        mw = _make_mock_mw()
        ap1 = AudioPreviewWidget(mw, mw)
        try:
            self.assertTrue(ap1.tgl_centered.isChecked())
            ap1.tgl_centered.setChecked(False, animated=False)
            self.assertIs(mw._pref_store["preview_keep_centered"], False)

            state = ap1.export_state_for_rebuild()
            self.assertIs(state["centered"], False)
        finally:
            ap1.close()

        # New AudioPreviewWidget reads persisted False from settings
        ap2 = AudioPreviewWidget(mw, mw)
        try:
            self.assertFalse(ap2.tgl_centered.isChecked())
            ap2.restore_state_after_rebuild({"centered": True, "volume": 135})
            self.assertTrue(ap2.tgl_centered.isChecked())
            self.assertEqual(ap2.slider_vol.value(), 135)
        finally:
            ap2.close()
            mw.close()

    # ------------------------------------------------------------------ #
    # HF-09: 0-200% Volume Slider, Routing, Soft Limiter & Sync
    # ------------------------------------------------------------------ #
    def test_hf09_volume_slider_boost_routing_and_live_sync(self):
        import config
        from gui.components.audio_preview import AudioPreviewWidget

        mw = _make_mock_mw()
        ap = AudioPreviewWidget(mw, mw)
        try:
            self.assertEqual(ap.slider_vol.minimum(), 0)
            self.assertEqual(ap.slider_vol.maximum(), 150)
            self.assertEqual(ap.slider_vol.value(), 100)
            self.assertLessEqual(ap.slider_vol.width(), config.S(76))
            self.assertAlmostEqual(ap.slider_vol._center_mark_ratio, 100.0 / 150.0, places=3)

            # Tooltip uses IDETooltip (zero native QToolTip)
            self.assertEqual(ap.slider_vol.toolTip(), "")
            mw.show()
            ap.show()
            ap.controls_widget.show()
            self.app.processEvents()
            ap._vol_hovered = True
            ap.slider_vol.setValue(135)
            ap._flush_volume_pref()
            self.assertEqual(mw._pref_store["preview_audio_volume"], 135)
            tip = ap._get_vol_tooltip()
            self.assertIsNotNone(tip)
            self.assertEqual(tip.text(), "135%")

            # Routing: <= 100 uses native QAudioOutput; > 100 mutes QAudioOutput & enables QAudioBufferOutput
            ap.slider_vol.setValue(80)
            if ap.audio_output is not None:
                self.assertAlmostEqual(ap.audio_output.volume(), 0.80, places=2)
            if ap.player is not None and hasattr(ap.player, "audioBufferOutput"):
                self.assertIsNone(ap.player.audioBufferOutput())

            ap.slider_vol.setValue(175)
            if ap.audio_output is not None:
                self.assertAlmostEqual(ap.audio_output.volume(), 0.0, places=3)
            if ap.player is not None and hasattr(ap.player, "audioBufferOutput"):
                self.assertIs(ap.player.audioBufferOutput(), ap._audio_buffer_output)
            # Linux pactl cap check: never pass > 100% to pactl
            ap._force_system_volume(175)
            self.assertEqual(ap._pending_pactl_vol, 100)

            # Live QAudioBufferOutput -> QAudioSink boost & sync check across 1.0x and 1.5x
            if ap.player is not None and ap._audio_buffer_output is not None:
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                    wav_path = tf.name
                try:
                    sr = 44100
                    t = np.arange(sr * 3) / float(sr)
                    samples = (12000 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.int16)
                    with wave.open(wav_path, "wb") as wf:
                        wf.setnchannels(2)
                        wf.setsampwidth(2)
                        wf.setframerate(sr)
                        wf.writeframes(np.column_stack([samples, samples]).tobytes())

                    ap.waveform_timeline._duration = 3.0
                    ap.player.setSource(QUrl.fromLocalFile(wav_path))
                    ap.slider_vol.setValue(175)
                    ap.change_speed("1.5x")
                    ap._start_playback_now()

                    deadline = time.monotonic() + 0.9
                    while time.monotonic() < deadline:
                        self.app.processEvents()
                        time.sleep(0.01)

                    if ap._audio_sink is not None:
                        # Hardware buffer <= 50ms
                        sink_fmt = ap._sink_format
                        bytes_per_sec = sink_fmt.sampleRate() * sink_fmt.channelCount() * sink_fmt.bytesPerSample()
                        buf_ms = (ap._audio_sink.bufferSize() / float(bytes_per_sec)) * 1000.0
                        self.assertLessEqual(buf_ms, 55.0)
                        # Verify audio played via sink stays synced with player position (no backlog pile-up)
                        q_ms = (len(ap._boost_pcm_queue) / float(bytes_per_sec)) * 1000.0
                        self.assertLessEqual(q_ms, 125.0)

                    # Pause / seek immediately resets sink & queue
                    ap._pause_playback_now()
                    self.assertEqual(len(ap._boost_pcm_queue), 0)
                finally:
                    ap.player.stop()
                    ap.player.setSource(QUrl())
                    try:
                        os.remove(wav_path)
                    except OSError:
                        pass
        finally:
            ap.close()
            ap.deleteLater()
            mw.close()
            mw.deleteLater()
            self.app.processEvents()

    # ------------------------------------------------------------------ #
    # HF-10: Bottom Dock Layout Order + Centering PNGs (75%-200% + 1280px)
    # ------------------------------------------------------------------ #
    def test_hf10_dock_order_and_visual_centering_pngs(self):
        import config
        from gui.components.audio_preview import AudioPreviewWidget

        words = [
            {"id": 0, "text": "Testing", "start": 0.0, "end": 1.2, "status": "normal", "meta_asr_version": 2},
            {"id": 1, "text": "bottom", "start": 1.2, "end": 2.4, "status": "normal"},
            {"id": 2, "text": "dock", "start": 2.4, "end": 3.8, "status": "bad", "manual_status": "bad"},
        ]

        specs = [
            (75, 1600, "h3_dock_75.png"),
            (100, 1600, "h3_dock_100.png"),
            (150, 1600, "h3_dock_150.png"),
            (200, 1920, "h3_dock_200.png"),
            (100, 1280, "h3_dock_1280px.png"),
        ]

        try:
            for pct, win_w, fname in specs:
                config.init_ui_scaling(self.app, scale_pct=pct, scale_mode="manual")
                host = QWidget()
                host.setStyleSheet(f"background-color: {config.BG_COLOR};")
                host.resize(win_w, config.S(360))
                h_lay = QVBoxLayout(host)
                h_lay.setContentsMargins(0, 0, 0, 0)
                h_lay.addStretch(1)

                mw = _make_mock_mw()
                mw.text_canvas.words_data = words
                mw.height = lambda: max(900, config.S(760))

                ap = AudioPreviewWidget(host, mw)
                h_lay.addWidget(ap)
                ap.show()
                ap.content_widget.show()
                ap.controls_widget.show()
                ap.waveform_timeline._duration = 4.5
                ap.waveform_timeline.set_words_data(words)
                ap._apply_modularity_state()
                ap._refresh_seek_time_labels(0.0)
                host.show()
                self.app.processEvents()
                ap._balance_controls_sides()
                self.app.processEvents()

                # Verify exact HF-10 order inside _right_controls_layout:
                # stretch -> zoom_pill -> view_pill -> cb_speed -> lbl_vol_icon -> slider_vol
                r_lay = ap._right_controls_layout
                ordered_widgets = [r_lay.itemAt(i).widget() for i in range(r_lay.count()) if r_lay.itemAt(i).widget() is not None]
                self.assertGreaterEqual(len(ordered_widgets), 5)
                self.assertTrue(ordered_widgets[0].isAncestorOf(ap.btn_zoom_fit))
                self.assertTrue(ordered_widgets[1].isAncestorOf(ap.btn_toggle_video))
                self.assertTrue(ordered_widgets[1].isAncestorOf(ap.btn_toggle_timeline))
                self.assertIs(ordered_widgets[2], ap.cb_speed)
                self.assertIs(ordered_widgets[3], ap.lbl_vol_icon)
                self.assertIs(ordered_widgets[4], ap.slider_vol)

                # Verify Play button centered <= 2.5px
                ctrl_center_x = ap.controls_widget.width() / 2.0
                play_pt = ap.btn_play.mapTo(ap.controls_widget, ap.btn_play.rect().center())
                self.assertLessEqual(
                    abs(play_pt.x() - ctrl_center_x),
                    2.5,
                    f"Play button off-center at {pct}% / {win_w}px: play_x={play_pt.x()}, center={ctrl_center_x}",
                )

                out_png = self.artifacts_dir / fname
                host.grab().save(str(out_png))
                self.assertTrue(out_png.is_file())
                ap.close()
                ap.deleteLater()
                host.close()
                host.deleteLater()
                mw.close()
                mw.deleteLater()
                self.app.processEvents()
        finally:
            config.init_ui_scaling(self.app, scale_pct=100, scale_mode="manual")

    # ------------------------------------------------------------------ #
    # HF-11: Merge Multi-Part (...) Blocks on Waveform + Karaoke Highlight
    # ------------------------------------------------------------------ #
    def test_hf11_merge_multipart_inaudible_view_drag_undo_reset_and_karaoke(self):
        from gui.components.audio_preview import AudioPreviewWidget
        from handlers.undo_manager import UndoManager

        words = [
            {"id": 0, "text": "start", "start": 0.20, "end": 0.90, "status": "normal",
             "meta_asr_version": 2, "meta_global_silence": [{"s": 1.80, "e": 2.40}]},
            {"id": 1, "text": "(...)", "start": 0.90, "end": 1.35, "type": "inaudible", "is_inaudible": True, "status": "inaudible"},
            {"id": 2, "text": "(...)", "start": 1.35, "end": 1.80, "type": "inaudible", "is_inaudible": True, "status": "inaudible"},
            {"id": 3, "text": "(...)", "start": 2.40, "end": 2.90, "type": "inaudible", "is_inaudible": True, "status": "inaudible"},
            {"id": 4, "text": "end", "start": 2.90, "end": 3.60, "status": "normal"},
        ]

        mw = _make_mock_mw({"silence_cut": True, "silence_min_dur": 0.4})
        mw.text_canvas.words_data = words
        mw.undo_manager = UndoManager(mw, mw.text_canvas)
        ap = AudioPreviewWidget(mw, mw)
        mw.waveform_timeline = ap.waveform_timeline
        try:
            wt = ap.waveform_timeline
            wt.resize(900, 180)
            wt._duration = 4.0
            wt.set_show_word_bounds(True)
            wt.set_words_data(words)

            # 1. words_data MUST NOT be mutated (still 5 items), while view cache collapses [1,2,3] into ONE (...)!
            self.assertEqual(len(words), 5)
            view_words, disp_starts, _ = wt._get_indexed_word_handles_cache()
            self.assertEqual(len(view_words), 3)  # start, (...), end
            self.assertEqual(len(disp_starts), 3)

            handles = wt.get_word_boundary_handles()
            inaud_handles = [h for h in handles if h.get("label") == "(...)"]
            self.assertEqual(len(inaud_handles), 1)
            self.assertEqual(inaud_handles[0]["id"], "1:start")
            self.assertIs(inaud_handles[0]["primary_word"], words[1])

            # Independent silence block inside [1.80, 2.40] stays independently accessible!
            sil_handles = wt.get_silence_boundary_handles()
            self.assertTrue(any(1.75 <= h["time"] <= 2.45 for h in sil_handles))

            # 2. jump_to_adjacent_word (,) / (.) skips hidden sub-parts words[2], words[3]
            wt.set_playhead_time(0.25)
            wt.jump_to_adjacent_word(1)
            self.assertAlmostEqual(wt._playhead_time, 0.90, delta=0.025)
            wt.jump_to_adjacent_word(1)
            self.assertAlmostEqual(wt._playhead_time, 2.90, delta=0.025)

            # 3. Karaoke highlight keeps words[1] active across hidden sub-parts (e.g. at t=1.55s and t=2.60s)
            ap._update_highlight_at_time(1.55)
            self.assertEqual(ap.current_word_idx, 1)
            self.assertTrue(words[1].get("_audio_active"))
            ap._update_highlight_at_time(2.60)
            self.assertEqual(ap.current_word_idx, 1)
            self.assertTrue(words[1].get("_audio_active"))

            # 4. Drag LEFT edge of (...) right past words[1].end -> pushes words[1].end & words[2].start monotonically!
            self.assertTrue(wt.drag_boundary_to_time("1:start", 1.50))
            self.assertAlmostEqual(words[1]["start"], 1.50, places=3)
            self.assertGreaterEqual(words[1]["end"], 1.52)
            self.assertGreaterEqual(words[2]["start"], words[1]["end"])
            self.assertGreaterEqual(words[2]["end"], words[2]["start"] + 0.015)

            # 5. Undo restores ALL sub-parts back to original timestamps!
            self.assertGreaterEqual(len(mw.undo_manager.undo_stack), 1)
            mw.undo_manager.undo()
            self.assertAlmostEqual(words[1]["start"], 0.90, places=3)
            self.assertAlmostEqual(words[1]["end"], 1.35, places=3)
            self.assertAlmostEqual(words[2]["start"], 1.35, places=3)

            # 6. Drag RIGHT edge of (...) ('2:start' = 'end') left past words[3].start -> compresses monotonically, then Reset restores all!
            self.assertTrue(wt.drag_boundary_to_time("2:start", 1.60))
            self.assertAlmostEqual(words[4]["start"], 1.60, places=3)
            self.assertLessEqual(words[3]["end"], 1.60)
            self.assertLessEqual(words[3]["start"], words[3]["end"] - 0.015)
            self.assertLessEqual(words[2]["end"], words[3]["start"])

            self.assertTrue(wt.reset_boundary_handle("2:start"))
            self.assertAlmostEqual(words[4]["start"], 2.90, places=3)
            self.assertAlmostEqual(words[3]["start"], 2.40, places=3)
            self.assertAlmostEqual(words[3]["end"], 2.90, places=3)
            self.assertAlmostEqual(words[2]["end"], 1.80, places=3)
        finally:
            ap.close()
            ap.deleteLater()
            mw.close()
            mw.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
