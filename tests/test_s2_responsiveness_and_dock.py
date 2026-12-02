#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests and micro-benchmarks for Stabilization Session S2:
- Fast startup (conditional nvidia-smi, Resolve process guard before Bridge ping,
  defaultAudioOutput in auto mode + cached device list, dirty-checked prefs save,
  lazy SettingsDialog, cached ffmpeg cmd, no missing 'Monospace' family).
- 60-144 FPS responsiveness (< 2 ms _collect_word_handles on 4500 words, LRU SVG cache,
  cached cut intervals, binary-search highlight, skipped hidden video toImage,
  FLAC preview cache + concurrency lock, atomic .npz + self-heal, single WaveformWorker).
- Bottom playback dock centering & scaling (75%, 100%, 150%, 200%, 1280px PNG artifacts,
  Video/Timeline buttons on right side, scale-independent heights, scoped CSS, macOS Cmd/Option).
- Soft Keep centered on transcript (no per-tick hammering, no double-scroll, wheel pause, soft resume).
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")


def _ensure_qapp():
    from PySide6.QtWidgets import QApplication
    import config
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    config.apply_dark_app_theme(app)
    return app


def _make_words(n: int = 4500):
    words = [{"id": 0, "text": "Start", "start": 0.0, "end": 0.25, "status": "normal", "meta_asr_version": 2}]
    t = 0.30
    for i in range(1, n):
        st = "bad" if (i % 40 == 5) else ("repeat" if (i % 55 == 12) else "normal")
        words.append({
            "id": i,
            "text": f"word{i}",
            "start": round(t, 4),
            "end": round(t + 0.22, 4),
            "status": st,
        })
        t += 0.28
    return words


def _make_mock_engine(tmp_dir: str, words=None):
    import config
    engine = MagicMock()
    prefs = dict(config.DEFAULT_SETTINGS)
    prefs.update({
        "gui_lang": "en",
        "show_video_preview": True,
        "show_timeline_preview": True,
        "show_word_bounds": True,
        "timeline_snap_enabled": True,
        "preview_skip_cuts": False,
        "ui_scale_mode": "manual",
        "ui_scale_pct": 100,
    })
    engine.load_preferences.return_value = prefs
    engine.save_preferences.side_effect = lambda d: prefs.update(d or {})
    engine.ffmpeg_cmd = "ffmpeg"

    os_doc = MagicMock()
    os_doc.get_temp_folder.return_value = tmp_dir
    os_doc.get_resolve_installation_info.return_value = {"installed": False, "edition": "Unknown"}
    os_doc.is_process_running.return_value = False
    os_doc.settings = dict(prefs)
    os_doc.user_data = dict(config.DEFAULT_USER_DATA)
    engine.os_doc = os_doc

    rh = MagicMock()
    rh.is_connected.return_value = False
    rh.fps = 24.0
    rh.get_timeline_start_frame.return_value = 86400
    engine.resolve_handler = rh

    def _calc_cuts(words_list, *_a, **_kw):
        cuts = []
        for w in (words_list or []):
            if isinstance(w, dict) and w.get("status") in ("bad", "repeat", "typo"):
                cuts.append({
                    "start_s": float(w["start"]),
                    "end_s": float(w["end"]),
                    "cut_type": "red_cut" if w.get("status") == "bad" else "blue_cut",
                    "type": w.get("status"),
                })
        return [], cuts

    engine.calculate_timeline_structure_with_cuts.side_effect = _calc_cuts
    return engine


class TestS2ResponsivenessAndDock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()
        cls.artifacts_dir = os.path.join(ROOT_DIR, "tests", "artifacts")
        os.makedirs(cls.artifacts_dir, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. Startup optimizations
    # ------------------------------------------------------------------
    def test_01_self_heal_skips_nvidia_smi_when_healthy(self):
        from startup import self_heal
        with patch.object(self_heal, "missing_packages", side_effect=[[], []]):
            with patch("importlib.util.find_spec", return_value=MagicMock()):
                with patch.object(self_heal, "_find_whisper_server", return_value="/tmp/whisper-server"):
                    with patch.object(self_heal, "nvidia_driver_major") as mock_nvsmi:
                        self_heal.ensure_components(SRC_DIR)
                        mock_nvsmi.assert_not_called()

    def test_02_resolve_handler_skips_bridge_ping_when_resolve_not_running(self):
        from api.resolve_handler import ResolveHandler
        mock_doc = MagicMock()
        mock_doc.install_dir = SRC_DIR
        mock_doc.get_resolve_installation_info.return_value = {"installed": True, "edition": "Free", "is_21_1_or_newer": True}
        mock_doc.is_process_running.return_value = False

        with patch("api.resolve_bridge.ResolveBridgeClient.is_bridge_alive") as mock_alive:
            rh = ResolveHandler(mock_doc)
            mock_alive.assert_not_called()
            self.assertIsNone(rh.backend)

    def test_03_audio_devices_auto_mode_and_cache(self):
        from gui.components import audio_preview as ap_mod
        ap_mod.invalidate_audio_outputs_cache()
        fake_dev = MagicMock()
        fake_dev.isNull.return_value = False
        fake_dev.id.return_value = b"dev-auto"
        fake_dev.description.return_value = "Default Speakers"
        fake_dev.isDefault.return_value = True

        with patch.object(ap_mod.QMediaDevices, "defaultAudioOutput", return_value=fake_dev) as mock_def:
            with patch.object(ap_mod.QMediaDevices, "audioOutputs", return_value=[fake_dev]) as mock_list:
                dev = ap_mod.resolve_audio_output_device("auto")
                self.assertIs(dev, fake_dev)
                mock_def.assert_called_once()
                mock_list.assert_not_called()

                outs1 = ap_mod.get_available_audio_outputs()
                outs2 = ap_mod.get_available_audio_outputs()
                self.assertEqual(len(outs1), 1)
                self.assertEqual(outs1, outs2)
                mock_list.assert_called_once()

                ap_mod.invalidate_audio_outputs_cache()
                ap_mod.get_available_audio_outputs()
                self.assertEqual(mock_list.call_count, 2)

    def test_04_osdoc_dirty_check_ffmpeg_cache_and_no_monospace(self):
        import osdoc
        import config
        with tempfile.TemporaryDirectory() as td:
            doc = osdoc.OSDoctor.__new__(osdoc.OSDoctor)
            doc.settings_file = os.path.join(td, "settings.json")
            doc.user_file = os.path.join(td, "user.json")
            doc.settings = dict(config.DEFAULT_SETTINGS)
            doc.user_data = dict(config.DEFAULT_USER_DATA)
            osdoc.atomic_write_json(doc.settings_file, doc.settings)
            osdoc.atomic_write_json(doc.user_file, doc.user_data)
            doc._last_saved_settings_snapshot = doc._prefs_snapshot(doc.settings)
            doc._last_saved_user_snapshot = doc._prefs_snapshot(doc.user_data)

            with patch("osdoc.atomic_write_json") as mock_write:
                doc.save_all_prefs({"gui_lang": doc.settings["gui_lang"]})
                mock_write.assert_not_called()

                doc.save_all_prefs({"gui_lang": "pl"})
                self.assertEqual(mock_write.call_count, 1)

            # FFmpeg cache
            doc.bin_dir = os.path.join(td, "bin")
            doc.is_win = False
            doc.is_linux = True
            doc.is_mac = False
            with patch("shutil.which", return_value="/usr/bin/ffmpeg"):
                with patch.object(doc, "_test_executable", return_value=True) as mock_probe:
                    c1 = doc.get_ffmpeg_cmd()
                    c2 = doc.get_ffmpeg_cmd()
                    self.assertEqual(c1, "/usr/bin/ffmpeg")
                    self.assertEqual(c2, "/usr/bin/ffmpeg")
                    mock_probe.assert_called_once()

        # Verify no raw 'font-family: monospace' remains in S2 target files
        for rel in ("gui/widgets/buttons.py", "gui/dialogs/settings_dialog.py", "startup/native_dialogs.py"):
            txt = Path(SRC_DIR, rel).read_text(encoding="utf-8")
            self.assertNotIn("font-family: monospace", txt.lower())

    def test_05_mainwindow_init_no_settings_preload_and_max_one_write(self):
        from gui.main_window import BadWordsGUI
        from engine.audio_engine import AudioEngine
        import osdoc

        with tempfile.TemporaryDirectory() as td:
            doc = osdoc.OSDoctor.__new__(osdoc.OSDoctor)
            doc.install_dir = SRC_DIR
            doc.app_data_dir = td
            doc.saves_dir = td
            doc.bin_dir = os.path.join(td, "bin")
            doc.is_win = sys.platform == "win32"
            doc.is_linux = sys.platform.startswith("linux")
            doc.is_mac = sys.platform == "darwin"
            doc.is_dev = True
            doc.settings_file = os.path.join(td, "settings.json")
            doc.user_file = os.path.join(td, "user.json")
            doc.settings = doc.load_settings() if hasattr(doc, "load_settings") else {}
            doc.user_data = doc.load_user_data() if hasattr(doc, "load_user_data") else {}
            doc.get_temp_folder = lambda: td
            doc.get_saves_folder = lambda: td
            doc.get_autosave_dir = lambda: os.path.join(td, "autosave")
            doc.get_resolve_installation_info = lambda: {"installed": False, "edition": "Unknown"}
            doc.is_process_running = lambda _names: False
            doc.get_ffmpeg_cmd = lambda: "ffmpeg"

            eng = AudioEngine.__new__(AudioEngine)
            eng.os_doc = doc
            eng.resolve_handler = MagicMock()
            eng.resolve_handler.is_connected.return_value = False
            eng.resolve_handler.fps = 24.0
            eng.ffmpeg_cmd = "ffmpeg"
            eng._live_pref_overrides = {}

            write_count = 0
            orig_save = doc.save_all_prefs

            def _counting_save(d):
                nonlocal write_count
                before_s = getattr(doc, "_last_saved_settings_snapshot", None)
                before_u = getattr(doc, "_last_saved_user_snapshot", None)
                orig_save(d)
                after_s = getattr(doc, "_last_saved_settings_snapshot", None)
                after_u = getattr(doc, "_last_saved_user_snapshot", None)
                if after_s != before_s or after_u != before_u:
                    write_count += 1

            doc.save_all_prefs = _counting_save

            with patch.object(BadWordsGUI, "check_telemetry", lambda *a, **kw: None):
                with patch.object(BadWordsGUI, "_start_update_check", lambda *a, **kw: None):
                    win = BadWordsGUI(eng, eng.resolve_handler)
                    try:
                        self.assertIsNone(win._settings_dialog)
                        self.assertLessEqual(write_count, 1)
                    finally:
                        if getattr(win, "_timeline_worker", None) is not None and win._timeline_worker.isRunning():
                            win._timeline_worker.wait(1000)
                        win.hide()
                        win.deleteLater()
                        self.app.processEvents()

    # ------------------------------------------------------------------
    # 2. 60-144 FPS & background disk
    # ------------------------------------------------------------------
    def test_06_waveform_collect_word_handles_benchmark_4500_words(self):
        from gui.components.waveform_timeline import WaveformTimelineWidget
        with tempfile.TemporaryDirectory() as td:
            eng = _make_mock_engine(td)
            mw = MagicMock()
            mw.engine = eng
            mw.txt.side_effect = lambda k, d="": d or k

            wt = WaveformTimelineWidget(main_window=mw)
            wt.resize(1200, 180)
            words = _make_words(4500)
            wt._duration = words[-1]["end"] + 1.0
            wt.set_words_data(words)

            # Warm cache once
            wt._zoom_level = wt._duration / 12.0
            wt._view_start_time = 400.0
            wt.set_show_word_bounds(True)
            _ = wt.get_word_boundary_handles()

            t0 = time.perf_counter()
            for _ in range(30):
                handles_on = wt.get_word_boundary_handles()
            dt_on_ms = (time.perf_counter() - t0) * 1000.0 / 30.0
            self.assertGreater(len(handles_on), 0)
            self.assertLess(dt_on_ms, 2.0, f"Word cuts ON took {dt_on_ms:.3f} ms (>= 2.0 ms)")

            wt.set_show_word_bounds(False)
            wt._zoom_level = wt._duration / 45.0
            _ = wt.get_word_boundary_handles()

            t1 = time.perf_counter()
            for _ in range(30):
                handles_off = wt.get_word_boundary_handles()
            dt_off_ms = (time.perf_counter() - t1) * 1000.0 / 30.0
            self.assertGreater(len(handles_off), 0)
            self.assertLess(dt_off_ms, 2.0, f"Word cuts OFF took {dt_off_ms:.3f} ms (>= 2.0 ms)")
            wt.deleteLater()

    def test_07_svg_cache_and_hidden_video_and_single_worker(self):
        from gui.utils import get_vector_pixmap, _SVG_PIXMAP_CACHE
        from gui.components.video_preview import _VideoCanvasWidget
        from gui.components.waveform_timeline import WaveformTimelineWidget

        _SVG_PIXMAP_CACHE.clear()
        pm1 = get_vector_pixmap("lock_closed", size=22, color="#f5b041", dpr=2.0)
        self.assertFalse(pm1.isNull())

        t0 = time.perf_counter()
        for _ in range(200):
            pm2 = get_vector_pixmap("lock_closed", size=22, color="#f5b041", dpr=2.0)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 200.0
        self.assertLess(avg_ms, 0.05, f"Cached get_vector_pixmap took {avg_ms:.4f} ms")
        self.assertEqual(pm2.size(), pm1.size())

        vc = _VideoCanvasWidget()
        vc.hide()
        fake_frame = MagicMock()
        fake_frame.isValid.return_value = True
        vc._on_frame_changed(fake_frame)
        fake_frame.toImage.assert_not_called()
        vc.deleteLater()

        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "audio.wav")
            with open(wav_p, "wb") as f:
                f.write(b"RIFF\x24\x00\x00\x00WAVEfmt ")
            wt = WaveformTimelineWidget()
            running_worker = MagicMock()
            running_worker.isRunning.return_value = True
            running_worker.audio_path = wav_p
            wt._worker = running_worker
            with patch("gui.components.waveform_timeline.WaveformWorker") as mock_wcls:
                wt.load_from_audio(wav_p)
                mock_wcls.assert_not_called()
                running_worker.requestInterruption.assert_not_called()
            wt.deleteLater()

    def test_08_flac_preview_cache_and_atomic_npz_self_heal(self):
        from engine.preferences import PreferencesMixin
        from engine.waveform import WaveformPeaks
        import numpy as np

        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "source.wav")
            with open(wav_p, "wb") as f:
                f.write(b"RIFF1234WAVE")
            out_bws = os.path.join(td, "recovery.bws")

            class _FakeEngine(PreferencesMixin):
                def _get_resolve_project_name(self):
                    return "Proj"

                def _optimize_words_floats(self, words):
                    return [w.copy() for w in (words or [])]

                def _convert_wav_to_flac(self, src_wav, dst_flac):
                    with open(dst_flac, "wb") as f:
                        f.write(b"fLaCmockdata")
                    return True

            eng = _FakeEngine()
            pkt = {"words_data": [{"id": 0, "text": "hi", "start": 0.0, "end": 0.5}], "chapters": []}
            with patch.object(eng, "_convert_wav_to_flac", wraps=eng._convert_wav_to_flac) as spy_flac:
                eng.save_bws(out_bws, pkt, audio_path=wav_p)
                eng.save_bws(out_bws, pkt, audio_path=wav_p)
                self.assertEqual(spy_flac.call_count, 1)

            # Atomic .npz save & corrupt self-heal
            npz_p = os.path.join(td, "sub", "peaks.npz")
            peaks = WaveformPeaks(
                peaks_min=np.array([-0.5, -0.2], dtype=np.float32),
                peaks_max=np.array([0.5, 0.2], dtype=np.float32),
                peaks_rms=np.array([0.3, 0.1], dtype=np.float32),
                duration=2.0,
                sample_rate=16000,
                points_per_second=100,
            )
            peaks.save(npz_p)
            self.assertTrue(os.path.isfile(npz_p))
            loaded = WaveformPeaks.load(npz_p)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.num_points, 2)

            # Corrupt .npz is automatically deleted and returns None
            with open(npz_p, "wb") as f:
                f.write(b"NOT_A_ZIP_TRUNCATED")
            healed = WaveformPeaks.load(npz_p)
            self.assertIsNone(healed)
            self.assertFalse(os.path.exists(npz_p))

    # ------------------------------------------------------------------
    # 3. Bottom dock layout, centering, scaling, CSS, macOS Cmd/Option
    # ------------------------------------------------------------------
    def test_09_dock_layout_centering_scaling_and_render_pngs(self):
        import config
        from gui.components.audio_preview import AudioPreviewWidget
        from gui.components.waveform_timeline import WaveformTimelineWidget
        from gui.utils import localize_shortcut_text
        from gui.panels.assembly_panel import build_assembly_panel

        with tempfile.TemporaryDirectory() as td:
            eng = _make_mock_engine(td)
            # Test macOS Cmd / Option formatting
            with patch("sys.platform", "darwin"):
                self.assertEqual(localize_shortcut_text("Zoom In (Alt + Wheel / Ctrl + =)"), "Zoom In (Option + Wheel / Cmd + =)")
                self.assertEqual(localize_shortcut_text("Ctrl+Shift+Z"), "Cmd+Shift+Z")

            # Test assembly_panel CSS scoping (zero bare container CSS)
            from PySide6.QtWidgets import QWidget, QVBoxLayout
            mw_asm = MagicMock()
            mw_asm.engine = eng
            mw_asm.txt.side_effect = lambda k, d="": k
            mw_asm.color_cut_buttons = {}
            mw_asm._pin_buttons = {}
            mw_asm._create_panel_header.return_value = (QWidget(), QWidget(), QWidget(), QWidget())
            panel_frame = build_assembly_panel(mw_asm)
            for row in getattr(mw_asm, "_assembly_reserved_rows", []):
                ss = row.styleSheet()
                self.assertIn("#AssemblyColorRow_", ss)
            panel_frame.deleteLater()

            # Test dock layout & symmetry across scales + 1280px width and save PNGs
            words = _make_words(80)
            specs = [
                ("s2_dock_75pct.png", 75, 1280),
                ("s2_dock_100pct.png", 100, 1440),
                ("s2_dock_150pct.png", 150, 1600),
                ("s2_dock_200pct.png", 200, 1920),
                ("s2_dock_1280px.png", 100, 1280),
            ]
            orig_mode = config.UI_SCALE_MODE
            orig_pct = config.UI_SCALE_PERCENT
            try:
                for fname, pct, win_w in specs:
                    config.init_ui_scaling(self.app, scale_pct=pct, scale_mode="manual")
                    host = QWidget()
                    host.setStyleSheet(f"background-color: {config.BG_COLOR};")
                    host.resize(win_w, config.S(360))
                    h_lay = QVBoxLayout(host)
                    h_lay.setContentsMargins(0, 0, 0, 0)
                    h_lay.addStretch(1)

                    mw = MagicMock()
                    mw.engine = eng
                    mw.resolve_handler = eng.resolve_handler
                    mw.slider_seek = None
                    def _en_txt(k, d="", **_kw):
                        v = config.get_trans(k, "en")
                        return v if (v and v != k) else (d or k)
                    mw.txt.side_effect = _en_txt
                    mw._stack.currentIndex.return_value = 2
                    mw.text_canvas = MagicMock()
                    mw.text_canvas.words_data = words
                    mw.scroll_area = None
                    mw.height.return_value = max(900, config.S(760))

                    ap = AudioPreviewWidget(host, mw)
                    h_lay.addWidget(ap)
                    ap.show()
                    ap.content_widget.show()
                    ap.controls_widget.show()
                    ap.waveform_timeline._duration = words[-1]["end"] + 1.0
                    ap.waveform_timeline.set_words_data(words)
                    ap._apply_modularity_state()
                    ap._refresh_seek_time_labels(0.0)
                    host.show()
                    self.app.processEvents()
                    ap._balance_controls_sides()
                    self.app.processEvents()

                    # Video and Timeline buttons must be inside right controls widget
                    self.assertTrue(ap._right_controls_widget.isAncestorOf(ap.btn_toggle_video))
                    self.assertTrue(ap._right_controls_widget.isAncestorOf(ap.btn_toggle_timeline))
                    self.assertFalse(ap._left_controls_widget.isAncestorOf(ap.btn_toggle_video))

                    # Verify symmetry of Play button inside controls_widget
                    ctrl_center_x = ap.controls_widget.width() / 2.0
                    play_pt = ap.btn_play.mapTo(ap.controls_widget, ap.btn_play.rect().center())
                    self.assertLessEqual(
                        abs(play_pt.x() - ctrl_center_x),
                        2.5,
                        f"Play button off-center at {pct}% / {win_w}px: play_x={play_pt.x()}, center={ctrl_center_x}",
                    )

                    out_png = os.path.join(self.artifacts_dir, fname)
                    host.grab().save(out_png)
                    self.assertTrue(os.path.isfile(out_png))
                    host.close()
                    host.deleteLater()

                # Verify scale-independent saving of timeline_dock_height and timeline_track_height
                config.init_ui_scaling(self.app, scale_pct=200, scale_mode="manual")
                mw2 = MagicMock()
                mw2.engine = eng
                mw2.resolve_handler = eng.resolve_handler
                mw2.slider_seek = None
                mw2.txt.side_effect = lambda k, d="": d or k
                mw2.scroll_area = None
                mw2.height.return_value = 1000
                host2 = QWidget()
                ap2 = AudioPreviewWidget(host2, mw2)
                ap2._custom_media_height = config.S(240)  # 480px physical @ 200%
                ap2._save_dock_height()
                self.assertEqual(eng.load_preferences()["timeline_dock_height"], 240)

                ap2.waveform_timeline._track_clip_height = config.S(100)  # 200px physical @ 200%
                ap2.waveform_timeline._flush_track_height_pref()
                self.assertEqual(eng.load_preferences()["timeline_track_height"], 100)
                host2.deleteLater()
            finally:
                config.init_ui_scaling(self.app, scale_pct=orig_pct, scale_mode=orig_mode)

    # ------------------------------------------------------------------
    # 4. Soft Keep centered on transcript + highlight perf
    # ------------------------------------------------------------------
    def test_10_soft_keep_centered_and_binary_highlight(self):
        from PySide6.QtCore import QRect, QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QScrollArea, QWidget
        from gui.components.audio_preview import AudioPreviewWidget

        with tempfile.TemporaryDirectory() as td:
            eng = _make_mock_engine(td)
            sa = QScrollArea()
            sa.resize(600, 300)
            canvas = QWidget()
            canvas.resize(580, 4000)
            words = _make_words(4500)
            for i, w in enumerate(words):
                y = 20 + i * 24
                w["_rect"] = QRect(20, y, 60, 20)
            canvas.words_data = words
            sa.setWidget(canvas)
            sa.show()

            mw = MagicMock()
            mw.engine = eng
            mw.resolve_handler = eng.resolve_handler
            mw.slider_seek = None
            mw.txt.side_effect = lambda k, d="": d or k
            mw.text_canvas = canvas
            mw.scroll_area = sa

            ap = AudioPreviewWidget(None, mw)
            ap.tgl_centered.setChecked(True, animated=False)
            ap.waveform_timeline._duration = words[-1]["end"] + 1.0
            vbar = sa.verticalScrollBar()

            # 1. Binary search highlight + centering on word change
            ap._update_highlight_at_time(words[50]["start"] + 0.01)
            self.assertEqual(ap.current_word_idx, 50)
            centered_val = vbar.value()
            self.assertGreater(centered_val, 0)

            # 2. Same word on next 16 ms tick MUST NOT re-center or fight manual scroll
            vbar.setValue(centered_val + 40)
            ap._update_highlight_at_time(words[50]["start"] + 0.02)
            self.assertEqual(vbar.value(), centered_val + 40)

            # 3. Wheel scroll pauses transcript follow immediately even if word is still visible
            we = QWheelEvent(
                QPointF(100, 100),
                QPointF(100, 100),
                QPoint(0, -120),
                QPoint(0, -120),
                sys.modules["PySide6.QtCore"].Qt.NoButton,
                sys.modules["PySide6.QtCore"].Qt.NoModifier,
                sys.modules["PySide6.QtCore"].Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            ap.eventFilter(sa.viewport(), we)
            self.assertTrue(ap._transcript_follow_paused)

            # Advancing to next word while paused MUST NOT yank scroll back!
            vbar.setValue(centered_val + 90)
            ap._update_highlight_at_time(words[51]["start"] + 0.01)
            self.assertEqual(ap.current_word_idx, 51)
            self.assertEqual(vbar.value(), centered_val + 90)

            # 4. When user scrolled far away and playback enters safe zone of current viewport, follow softly resumes
            vbar.setValue(words[120]["_rect"].center().y() - sa.viewport().height() // 2)
            ap._on_manual_transcript_scroll()
            self.assertTrue(ap._transcript_follow_paused)
            self.assertTrue(ap._transcript_left_view)

            ap._update_highlight_at_time(words[120]["start"] + 0.01)
            self.assertFalse(ap._transcript_follow_paused)

            # 5. Explicit word click / seek resumes follow cleanly
            vbar.setValue(0)
            ap._on_manual_transcript_scroll()
            self.assertTrue(ap._transcript_follow_paused)
            ap.set_position_ms(int(words[200]["start"] * 1000), force_word_idx=200)
            self.assertFalse(ap._transcript_follow_paused)

            ap.close()
            ap.deleteLater()
            sa.close()
            sa.deleteLater()


if __name__ == "__main__":
    unittest.main()
