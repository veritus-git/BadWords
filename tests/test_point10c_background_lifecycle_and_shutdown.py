#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: test_point10c_background_lifecycle_and_shutdown.py
ROLE: Regression Tests (Cementing Point 10C)
DESCRIPTION:
Fast unit and offscreen Qt tests for gui.controllers.background_lifecycle_controller,
AnalysisWorker / ProjectImportWorker / BackgroundProxyWorker / ResolveTimelineProxyWorker,
TopStatusIsland lifecycle & scaled painting, AutoSaveManager.stop(), serialized startup
checks, resolve proxy busy guards, stale silence recompute suppression, and safe
cross-platform closeEvent shutdown.
"""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QThread, QTimer
from PySide6.QtGui import QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget

import config
import gui.controllers as controllers_pkg
from gui.components.top_status_island import TopStatusIsland
from gui.controllers.background_lifecycle_controller import (
    BackgroundLifecycleController,
    compute_clips_layout,
    is_analysis_busy,
    parse_proxy_height,
    plan_startup_checks,
    resolve_language_code,
    resolve_model_key,
    sanitize_status_island_title,
)
from gui.main_window import BadWordsGUI, _ProjectImportWorker
from handlers.analysis_worker import (
    AnalysisWorker,
    BackgroundProxyWorker,
    ClipsProbeWorker,
    ProjectImportWorker,
    ResolveTimelineProxyWorker,
    SilenceDetectWorker,
)
from handlers.autosave_manager import AutoSaveManager


def _get_app():
    return QApplication.instance() or QApplication([])


class TestPoint10CPureHelpers(unittest.TestCase):
    def test_pure_helpers(self):
        # parse_proxy_height
        self.assertEqual(parse_proxy_height("360p"), 360)
        self.assertEqual(parse_proxy_height("480P"), 480)
        self.assertEqual(parse_proxy_height("720p"), 720)
        self.assertEqual(parse_proxy_height("1080p"), 1080)
        self.assertEqual(parse_proxy_height("unknown"), 360)
        self.assertEqual(parse_proxy_height(""), 360)

        # compute_clips_layout
        self.assertEqual(compute_clips_layout([]), [])
        self.assertEqual(compute_clips_layout([{"path": "/a/one.mp4", "duration": 5.0}]), [])
        layout = compute_clips_layout([
            {"path": "/a/clip1.mp4", "duration": 4.5},
            {"name": "Custom2", "path": "/a/clip2.mp4", "duration": 3.0},
        ])
        self.assertEqual(len(layout), 2)
        self.assertEqual(layout[0]["name"], "clip1.mp4")
        self.assertAlmostEqual(layout[0]["start"], 0.0)
        self.assertAlmostEqual(layout[0]["end"], 4.5)
        self.assertEqual(layout[1]["name"], "Custom2")
        self.assertAlmostEqual(layout[1]["start_s"], 4.5)
        self.assertAlmostEqual(layout[1]["end_s"], 7.5)

        # resolve_model_key
        self.assertEqual(resolve_model_key(""), "large-v3")
        self.assertEqual(resolve_model_key("large-v3"), "large-v3")
        self.assertEqual(resolve_model_key("Large (best)"), "large-v3")
        self.assertEqual(resolve_model_key("large-v3-turbo (fast)"), "large-v3-turbo")
        self.assertEqual(resolve_model_key("medium (balanced)"), "medium")

        # resolve_language_code
        langs = {"en": "English", "pl": "Polski", "de": "Deutsch"}
        self.assertEqual(resolve_language_code("Auto", langs), "auto")
        self.assertEqual(resolve_language_code("", langs), "auto")
        self.assertEqual(resolve_language_code("Polski", langs), "pl")
        self.assertEqual(resolve_language_code("DE", langs), "de")
        self.assertEqual(resolve_language_code("Unknown", langs), "auto")

        # is_analysis_busy
        self.assertFalse(is_analysis_busy(False, False, False))
        self.assertTrue(is_analysis_busy(True, False, False))
        self.assertTrue(is_analysis_busy(False, True, False))
        self.assertTrue(is_analysis_busy(False, False, True))

        # sanitize_status_island_title (including unicode dash escapes)
        self.assertEqual(sanitize_status_island_title("Transcribing... 45%"), "Transcribing...")
        self.assertEqual(sanitize_status_island_title("Working \u2022 99% "), "Working")
        self.assertEqual(sanitize_status_island_title("Working \u2013 12%"), "Working")
        self.assertEqual(sanitize_status_island_title("Working \u2014 100%"), "Working")
        self.assertEqual(sanitize_status_island_title("Preparing audio"), "Preparing audio")

        # plan_startup_checks
        self.assertEqual(
            plan_startup_checks(None, None, False, True, True),
            ["telemetry_popup", "v4_migration_notice", "crash_recovery", "update_check"],
        )
        self.assertEqual(
            plan_startup_checks(True, None, True, False, True),
            ["telemetry_ping", "crash_consent_dialog", "update_check"],
        )
        self.assertEqual(
            plan_startup_checks(False, True, True, False, False),
            [],
        )


class TestPoint10CWorkers(unittest.TestCase):
    def setUp(self):
        self.app = _get_app()

    def test_project_import_worker_assembly_recipe_time_fix_and_cancel(self):
        with tempfile.TemporaryDirectory() as td:
            src_audio = os.path.join(td, "audio.flac")
            with open(src_audio, "wb") as f:
                f.write(b"fLaC\x00")
            bws_path = os.path.join(td, "proj.bws")
            with open(bws_path, "wb") as f:
                f.write(b"PK\x03\x04")

            engine = MagicMock()
            engine.os_doc.get_temp_folder.return_value = td
            engine.load_bws.return_value = (
                {
                    "words_data": [{"id": 0, "text": "Hi", "start": 0.0, "end": 0.2}],
                    "transcription_source": {"source_type": "file", "timeline_name": "ClipA"},
                },
                {},
                {
                    "assembly_recipe": [{"start": 0.0, "end": 1.0}],
                    "audio_path": src_audio,
                    "media_inventory": [],
                },
            )
            recipe_outputs = []
            engine.execute_assembly_recipe.side_effect = lambda rec, inp, outp: recipe_outputs.append(outp)

            # 1) Happy path verifies `time` module is imported and bws_assembled_<ts>.flac works
            w = ProjectImportWorker(engine, bws_path)
            ok_results = []
            err_results = []
            w.finished_success.connect(lambda st, mt: ok_results.append((st, mt)))
            w.finished_error.connect(err_results.append)
            w.start()
            self.assertTrue(w.wait(3000))
            self.app.processEvents()
            self.assertEqual(err_results, [])
            self.assertEqual(len(ok_results), 1)
            self.assertEqual(len(recipe_outputs), 1)
            self.assertTrue(os.path.basename(recipe_outputs[0]).startswith("bws_assembled_"))
            self.assertTrue(recipe_outputs[0].endswith(".flac"))

            # 2) Cancel aborts cleanly before emitting finished_success/error
            gate = threading.Event()

            def _slow_load(_p):
                gate.wait(1.0)
                return ({"words_data": []}, {}, {"assembly_recipe": [{"a": 1}], "audio_path": src_audio})

            engine.load_bws.side_effect = _slow_load
            w2 = ProjectImportWorker(engine, bws_path)
            ok2 = []
            err2 = []
            w2.finished_success.connect(lambda st, mt: ok2.append((st, mt)))
            w2.finished_error.connect(err2.append)
            w2.start()
            time.sleep(0.03)
            w2.cancel()
            gate.set()
            self.assertTrue(w2.wait(3000))
            self.app.processEvents()
            self.assertEqual(ok2, [])
            self.assertEqual(err2, [])

    def test_proxy_workers_cancel_interruption_and_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            # BackgroundProxyWorker cancel + partial cleanup
            out_bg = os.path.join(td, "bg_proxy.mp4")
            with open(out_bg, "wb") as f:
                f.write(b"partial")

            eng = MagicMock()
            eng.os_doc = MagicMock()
            started = threading.Event()

            def _fake_gen(_clips, _out, is_cancelled_cb=None, **_kw):
                started.set()
                deadline = time.time() + 1.0
                while time.time() < deadline:
                    if is_cancelled_cb and is_cancelled_cb():
                        return False
                    time.sleep(0.01)
                return True

            eng.generate_preview_proxy.side_effect = _fake_gen
            w_bg = BackgroundProxyWorker(eng, [{"fps": 30.0}], out_bg)
            cancelled_bg = []
            w_bg.proxy_cancelled.connect(lambda: cancelled_bg.append(True))
            w_bg.start()
            self.assertTrue(started.wait(1.5))
            w_bg.cancel()
            self.assertTrue(w_bg.isInterruptionRequested())
            self.assertTrue(w_bg.wait(3000))
            self.app.processEvents()
            self.assertEqual(cancelled_bg, [True])
            self.assertFalse(os.path.exists(out_bg))

            # ResolveTimelineProxyWorker cancel + partial cleanup
            uid = "BW_tl_proxy_test"
            cand = os.path.join(td, f"{uid}.mp4")
            with open(cand, "wb") as f:
                f.write(b"partial")

            rh = MagicMock()
            res_started = threading.Event()

            def _fake_render(_tl, _ep, _uid, is_cancelled_cb=None, **_kw):
                with open(cand, "wb") as f:
                    f.write(b"partial2")
                res_started.set()
                deadline = time.time() + 1.0
                while time.time() < deadline:
                    if is_cancelled_cb and is_cancelled_cb():
                        return None
                    time.sleep(0.01)
                return cand

            rh.render_timeline_video_proxy.side_effect = _fake_render
            eng.resolve_handler = rh
            eng.load_preferences.return_value = {}

            w_res = ResolveTimelineProxyWorker(eng, "TL1", td, uid)
            cancelled_res = []
            w_res.proxy_cancelled.connect(lambda: cancelled_res.append(True))
            w_res.start()
            self.assertTrue(res_started.wait(1.5))
            w_res.cancel()
            self.assertTrue(w_res.isInterruptionRequested())
            self.assertTrue(w_res.wait(3000))
            self.app.processEvents()
            self.assertEqual(cancelled_res, [True])
            self.assertFalse(os.path.exists(cand))

    def test_analysis_worker_stream_cancel_reanalyze_error_and_empty_recovery(self):
        # 1) Start -> stream chunk -> cancel -> re-analyze cycle
        cancelled_flag = {"v": False}
        call_count = {"n": 0}
        chunk_sent = threading.Event()

        def _fake_pipeline(_settings, callback_chunk=None, callback_progress=None, callback_status=None):
            call_count["n"] += 1
            if call_count["n"] == 1:
                if callback_status:
                    callback_status("Transcribing...")
                if callback_progress:
                    callback_progress(25)
                if callback_chunk:
                    callback_chunk({"percent": 25, "words": [{"id": 0, "text": "Hi", "start": 0.0, "end": 0.2}]})
                chunk_sent.set()
                deadline = time.time() + 1.5
                while time.time() < deadline and not cancelled_flag["v"]:
                    time.sleep(0.01)
                return None, None
            return [{"id": 0, "text": "Done", "start": 0.0, "end": 0.3}], []

        eng = MagicMock()
        eng.reset_analysis_cancel.side_effect = lambda: cancelled_flag.__setitem__("v", False)
        eng.request_cancel_analysis.side_effect = lambda: cancelled_flag.__setitem__("v", True)
        eng._is_analysis_cancelled.side_effect = lambda: cancelled_flag["v"]
        eng.run_analysis_pipeline.side_effect = _fake_pipeline

        w1 = AnalysisWorker(eng, "run_analysis_pipeline", {})
        chunks = []
        errs = []
        w1.chunk_ready.connect(chunks.append)
        w1.error.connect(errs.append)
        w1.start()
        self.assertTrue(chunk_sent.wait(2.0))
        self.app.processEvents()
        w1.cancel()
        self.assertTrue(w1.wait(3000))
        self.app.processEvents()
        self.assertEqual(len(chunks), 1)
        self.assertEqual(errs, [])

        # Re-analyze immediately after cancel must NOT stay stuck cancelled
        w2 = AnalysisWorker(eng, "run_analysis_pipeline", {})
        ok2 = []
        w2.finished_ok.connect(lambda wd, sd: ok2.append((wd, sd)))
        w2.start()
        self.assertTrue(w2.wait(3000))
        self.app.processEvents()
        self.assertEqual(len(ok2), 1)
        self.assertEqual(ok2[0][0][0]["text"], "Done")

        # 2) Mid-stream error recovery via BackgroundLifecycleController
        win = MagicMock()
        win._is_closing = False
        win._is_rendering_resolve_proxy = False
        win._pre_analysis_panels_state = (True, False)
        win._analysis_worker = MagicMock()
        stale_proxy = MagicMock()
        stale_proxy.isRunning.return_value = False
        win._proxy_worker = stale_proxy
        win._resolve_proxy_worker = None
        win._clips_probe_worker = None
        win.text_canvas = MagicMock()
        win.text_canvas._is_streaming = True
        win._title_bar = MagicMock()
        win.top_island = MagicMock()
        win.lbl_processing_status = MagicMock()
        win.lbl_first_run_hint = MagicMock()
        win.txt = lambda k, d="", **_kw: d or k

        ctrl = BackgroundLifecycleController(win)
        with patch("gui.main_window.CustomMsgBox") as mock_msg, patch("osdoc.log_error"):
            mock_msg.return_value.exec.return_value = 0
            ctrl.on_analysis_error("CUDA OOM")

        self.assertIsNone(win._analysis_worker)
        self.assertIsNone(win._proxy_worker)
        stale_proxy.requestInterruption.assert_called_once()
        win.text_canvas.load_data.assert_called_once_with([])
        win._title_bar.deactivate_transcription_mode.assert_called_once()
        win.top_island.set_error.assert_called_once_with("CUDA OOM")
        self.assertFalse(win._is_live_transcribing)
        win.go_to_page.assert_called_with(0)
        win._panel_left.show.assert_called_once()
        mock_msg.assert_called_once()

        # 3) Empty-words "No speech detected" recovery
        win2 = MagicMock()
        win2._is_closing = False
        win2._is_rendering_resolve_proxy = False
        win2._pre_analysis_panels_state = (False, True)
        win2._analysis_worker = MagicMock()
        win2._proxy_worker = None
        win2._resolve_proxy_worker = None
        win2._clips_probe_worker = None
        win2.text_canvas = MagicMock()
        win2.text_canvas._is_streaming = True
        win2._title_bar = MagicMock()
        win2.top_island = MagicMock()
        win2.btn_assemble = MagicMock()
        win2.txt = lambda k, d="", **_kw: d or k

        ctrl2 = BackgroundLifecycleController(win2)
        with patch("gui.main_window.CustomMsgBox") as mock_msg2:
            mock_msg2.return_value.exec.return_value = 0
            ctrl2.on_analysis_finished([], [])

        self.assertIsNone(win2._analysis_worker)
        win2.text_canvas.load_data.assert_called_once_with([])
        win2._title_bar.deactivate_transcription_mode.assert_called_once()
        win2.top_island.slide_out.assert_called_once()
        win2.btn_assemble.set_assemble_enabled.assert_called_with(True)
        win2.go_to_page.assert_called_with(0)
        win2._panel_right.show.assert_called_once()
        mock_msg2.assert_called_once()


class TestPoint10CTopStatusIslandAndWidgets(unittest.TestCase):
    def setUp(self):
        self.app = _get_app()

    def test_top_status_island_lifecycle_cancel_cleanup_and_scaled_paint(self):
        host = QWidget()
        host.resize(800, 300)
        host.show()
        mw = SimpleNamespace(
            _title_bar=None,
            shared_tooltip=None,
            txt=lambda k, d="": d or k,
        )
        island = TopStatusIsland(host, mw)

        # slide_out while idle & hidden returns cleanly without starting animation
        island.slide_out()
        self.assertFalse(island.isVisible())

        # set_completed from hidden state MUST show the island!
        island.set_completed("Done!")
        self.assertTrue(island.isVisible())
        self.assertEqual(island._state, "completed")
        self.assertTrue(island._dismiss_timer.isActive())

        # show_progress MUST stop pending _dismiss_timer so previous completion cannot dismiss new work
        island.show_progress("Transcribing... 15%", 15)
        self.assertFalse(island._dismiss_timer.isActive())
        self.assertEqual(island._state, "working")
        self.assertEqual(island._title_text, "Transcribing...")
        self.assertEqual(island._percent_text, "15%")

        # Scaled paint across 75%, 100%, 150%, 200% with fresh TopStatusIsland per scale (P2-4)
        orig_pct = config.UI_SCALE_PERCENT
        try:
            for pct in (75, 100, 150, 200):
                config.apply_ui_scaling(mode="manual", pct=pct)
                scaled_island = TopStatusIsland(host, mw)
                for st_mode in ("working", "completed", "error"):
                    if st_mode == "error":
                        scaled_island.set_error("Network timeout")
                    elif st_mode == "completed":
                        scaled_island.set_completed("Finished")
                    else:
                        scaled_island.show_progress("Working", 50)
                    img = QImage(max(1, scaled_island.width()), max(1, scaled_island.height()), QImage.Format_ARGB32)
                    img.fill(0)
                    scaled_island.render(img)
                    if st_mode == "working":
                        self.assertFalse(scaled_island._stop_rect.isNull())
                scaled_island.stop_and_cleanup()
                scaled_island.deleteLater()
        finally:
            config.apply_ui_scaling(mode="manual", pct=orig_pct)

        # Stop X click emits cancel_requested
        island.show_progress("Working", 50)
        img = QImage(max(1, island.width()), max(1, island.height()), QImage.Format_ARGB32)
        island.render(img)
        cancelled_clicks = []
        island.cancel_requested.connect(lambda: cancelled_clicks.append(True))
        c = island._stop_rect.center()
        ev = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            c,
            c,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        island.mousePressEvent(ev)
        self.assertEqual(cancelled_clicks, [True])

        # set_error shows even from hidden state
        island.hide()
        island._state = "idle"
        island.set_error("Boom")
        self.assertTrue(island.isVisible())
        self.assertEqual(island._state, "error")
        self.assertTrue(island._dismiss_timer.isActive())

        # stop_and_cleanup halts all timers/anims & resets state
        island.stop_and_cleanup()
        self.assertFalse(island._spinner_timer.isActive())
        self.assertFalse(island._dismiss_timer.isActive())
        self.assertFalse(island._stop_tooltip_timer.isActive())
        self.assertEqual(island._state, "idle")
        host.deleteLater()

    def test_temporary_status_destroyed_widget_and_closing_safety(self):
        import shiboken6

        lbl = QLabel()
        win = SimpleNamespace(
            _is_closing=False,
            lbl_analysis_duration=lbl,
            _last_analysis_time_raw="0:12",
            txt=lambda k, d="": "Analyzed in {time}" if k == "txt_analyzed_in" else (d or k),
        )
        BadWordsGUI._show_temporary_status(win, "Saved!", duration_ms=10)
        self.assertEqual(lbl.text(), "Saved!")
        self.assertTrue(lbl.isVisible())

        # Delete underlying C++ QLabel before timer fires -> must NOT raise RuntimeError!
        shiboken6.delete(lbl)
        deadline = time.perf_counter() + 0.3
        while time.perf_counter() < deadline:
            self.app.processEvents()
            time.sleep(0.01)

        # Also guard when _is_closing=True
        lbl2 = QLabel()
        win2 = SimpleNamespace(_is_closing=True, lbl_analysis_duration=lbl2)
        BadWordsGUI._show_temporary_status(win2, "Ignored", duration_ms=50)
        self.assertEqual(lbl2.text(), "")
        lbl2.deleteLater()


class TestPoint10CStartupProxySilenceAndShutdown(unittest.TestCase):
    def setUp(self):
        self.app = _get_app()

    def test_serialized_startup_checks_and_closing_abort(self):
        order = []
        win = SimpleNamespace(
            _is_closing=False,
            check_telemetry=lambda: order.append("telemetry"),
            _check_crash_recovery=lambda: order.append("crash"),
            _start_update_check=lambda: order.append("update"),
        )
        ctrl = BackgroundLifecycleController(win)
        ctrl.schedule_startup_checks()

        # Verify managed timers exist and shorten intervals for < 100ms deterministic test
        self.assertIsNotNone(win._startup_telemetry_timer)
        self.assertIsNotNone(win._startup_crash_timer)
        self.assertIsNotNone(win._startup_update_timer)
        self.assertEqual(order, [])

        # Simulate firing in sequence cleanly without overlapping
        win._startup_telemetry_timer.stop()
        win._startup_telemetry_timer.timeout.emit()
        self.assertEqual(order, ["telemetry"])
        self.assertTrue(win._startup_crash_timer.isActive())
        self.assertFalse(win._startup_update_timer.isActive())

        win._startup_crash_timer.stop()
        win._startup_crash_timer.timeout.emit()
        self.assertEqual(order, ["telemetry", "crash"])
        self.assertTrue(win._startup_update_timer.isActive())

        win._startup_update_timer.stop()
        win._startup_update_timer.timeout.emit()
        self.assertEqual(order, ["telemetry", "crash", "update"])

        # _is_closing=True aborts remaining chain
        order2 = []
        win2 = SimpleNamespace(
            _is_closing=False,
            check_telemetry=lambda: (order2.append("telemetry"), setattr(win2, "_is_closing", True)),
            _check_crash_recovery=lambda: order2.append("crash"),
            _start_update_check=lambda: order2.append("update"),
        )
        ctrl2 = BackgroundLifecycleController(win2)
        ctrl2.schedule_startup_checks()
        win2._startup_telemetry_timer.stop()
        win2._startup_telemetry_timer.timeout.emit()
        self.assertEqual(order2, ["telemetry"])
        self.assertFalse(win2._startup_crash_timer.isActive())

    def test_resolve_proxy_blocks_when_analysis_worker_running_and_stale_silence_ignored(self):
        # 1) _maybe_start_resolve_timeline_proxy must abort if _analysis_worker is running
        running_aw = MagicMock()
        running_aw.isRunning.return_value = True
        win = SimpleNamespace(
            _is_closing=False,
            _transcription_source={"source_type": "resolve", "timeline_name": "TL1"},
            _is_live_transcribing=False,
            _analysis_worker=running_aw,
            analyze_thread=None,
            engine=MagicMock(),
        )
        BadWordsGUI._maybe_start_resolve_timeline_proxy(win, "TL1")
        win.engine.resolve_handler.has_complex_timeline_video.assert_not_called()

        # 2) AudioPreviewWidget.refresh_resolve_proxy_banner also respects _analysis_worker
        from gui.components.audio_preview import AudioPreviewWidget
        ap = AudioPreviewWidget.__new__(AudioPreviewWidget)
        ap.main_window = SimpleNamespace(
            _transcription_source={"source_type": "resolve", "timeline_name": "TL1"},
            engine=MagicMock(),
            _is_live_transcribing=False,
            _analysis_worker=running_aw,
            analyze_thread=None,
            _resolve_proxy_worker=None,
            _maybe_start_resolve_timeline_proxy=MagicMock(),
            txt=lambda k, d="": d or k,
        )
        ap.main_window.engine.current_proxy_video_path = None
        ap.main_window.engine.load_preferences.return_value = {"resolve_render_timeline_proxy": True}
        ap.video_preview_widget = MagicMock()
        ap.video_preview_widget.loading_widget.isVisible.return_value = False
        ap.video_preview_widget.video_widget = None
        ap.refresh_resolve_proxy_banner()
        ap.main_window._maybe_start_resolve_timeline_proxy.assert_not_called()

        # 3) _run_silence_recompute ignores stale worker emissions after a newer drag starts
        with tempfile.TemporaryDirectory() as td:
            wav_path = os.path.join(td, "speech.wav")
            with open(wav_path, "wb") as f:
                f.write(b"RIFF\x00\x00\x00\x00WAVEfmt ")

            gate1 = threading.Event()
            entered1 = threading.Event()
            eng = MagicMock()
            eng.load_preferences.return_value = {"panel_silence_threshold_db": -40.0, "silence_min_dur": 0.2}
            eng._get_audio_duration.return_value = 5.0
            call_n = {"n": 0}
            call_lock = threading.Lock()

            def _fake_detect(*_a, **_kw):
                with call_lock:
                    call_n["n"] += 1
                    idx = call_n["n"]
                if idx == 1:
                    entered1.set()
                    gate1.wait(1.0)
                    return [{"s": 0.0, "e": 1.0}], {"threshold_used_db": -40.0}
                return [{"s": 2.0, "e": 3.0}], {"threshold_used_db": -35.0}

            eng.detect_silence_v2.side_effect = _fake_detect

            canvas = SimpleNamespace(words_data=[{"id": 0, "text": "Hi", "meta_audio_path": wav_path, "meta_global_silence": []}])
            w_sil = SimpleNamespace(
                _is_closing=False,
                text_canvas=canvas,
                engine=eng,
                _retiring_workers=[],
                _refresh_cut_preview=MagicMock(),
            )
            ctrl = BackgroundLifecycleController(w_sil)
            ctrl.run_silence_recompute()
            first_w = w_sil._silence_detect_worker
            self.assertTrue(entered1.wait(1.5))
            # Start newer recompute before first finishes
            ctrl.run_silence_recompute()
            second_w = w_sil._silence_detect_worker
            self.assertIsNot(first_w, second_w)
            self.assertTrue(second_w.wait(3000))
            gate1.set()
            first_w.wait(3000)
            self.app.processEvents()
            # Even if first_w emitted late, only second_w's ranges remain!
            self.assertEqual(canvas.words_data[0]["meta_silence_threshold_used_db"], -35.0)

    def test_full_close_event_order_waveform_autosave_proxy_and_clean_exit(self):
        with tempfile.TemporaryDirectory() as td:
            proxy_file = os.path.join(td, "session_proxy.mp4")
            with open(proxy_file, "wb") as f:
                f.write(b"proxy")

            events = []

            class _TrackedThread(QThread):
                def __init__(self, name, wait_list=None):
                    super().__init__()
                    self._name = name
                    self._wait_list = wait_list
                    self._stop_ev = threading.Event()

                def cancel(self):
                    events.append(f"cancel:{self._name}")
                    self._stop_ev.set()

                def requestInterruption(self):
                    self._stop_ev.set()
                    super().requestInterruption()

                def wait(self, msecs=-1):
                    if self._wait_list is not None:
                        self._wait_list.append(self._name)
                    return super().wait(msecs)

                def run(self):
                    self._stop_ev.wait(1.0)

            join_order = []
            aw = _TrackedThread("_analysis_worker", join_order)
            ref_w = _TrackedThread("_ref_worker", join_order)
            tl_w = _TrackedThread("_timeline_worker", join_order)
            wf_w = _TrackedThread("wf_worker", join_order)
            wf_ret = _TrackedThread("wf_retiring", join_order)
            for t in (aw, ref_w, tl_w, wf_w, wf_ret):
                t.start()

            eng = MagicMock()
            eng.os_doc.get_autosave_dir.return_value = td
            eng.current_proxy_video_path = proxy_file
            eng.request_cancel_analysis.side_effect = lambda: events.append("engine_cancel")

            autosave = AutoSaveManager(eng, td)
            autosave._timer.start(5000)

            host = QWidget()
            island = TopStatusIsland(host, SimpleNamespace(_title_bar=None, txt=lambda k, d="": d or k))
            island.show_progress("Working", 50)

            asm_timer = QTimer()
            asm_timer.setSingleShot(True)
            asm_timer.start(5000)

            scale_timer = QTimer()
            scale_timer.setSingleShot(True)
            scale_timer.start(5000)

            lang_anim = MagicMock()
            script_anim = MagicMock()
            action_tt_timer = QTimer()
            action_tt_timer.setSingleShot(True)
            action_tt_timer.start(5000)

            ap = MagicMock()
            ap.detach_player.side_effect = lambda: events.append("detach_player")
            wf_tl = SimpleNamespace(_worker=wf_w, _retiring_workers=[wf_ret], _hide_bw_tooltip=lambda: None)
            ap.waveform_timeline = wf_tl

            fake_win = SimpleNamespace(
                _is_closing=False,
                _analysis_launch_gen=0,
                _settings_dialog=None,
                _analysis_worker=aw,
                _ref_worker=ref_w,
                _timeline_worker=tl_w,
                _assembly_start_timer=asm_timer,
                _screen_scale_timer=scale_timer,
                _lang_shake_anim=lang_anim,
                _script_shake_anim=script_anim,
                workspace_ctrl=SimpleNamespace(_action_tt_timer=action_tt_timer),
                _retiring_workers=[],
                _session_generated_proxies={os.path.abspath(proxy_file)},
                autosave_manager=autosave,
                top_island=island,
                audio_preview=ap,
                waveform_timeline=wf_tl,
                engine=eng,
                closeEvent_callback=lambda: events.append("close_cb"),
                txt=lambda k, d="": d or k,
                _on_app_focus_changed=lambda *a: None,
            )

            def _track_delete(p):
                events.append("delete_proxy")

            fake_ev = MagicMock()
            with (
                patch("gui.main_window.CustomMsgBox") as mock_msg,
                patch.object(BackgroundLifecycleController, "delete_proxy_file_now", side_effect=_track_delete),
            ):
                mock_msg.return_value.exec.return_value = QDialog.Accepted
                BadWordsGUI.closeEvent(fake_win, fake_ev)

            fake_ev.accept.assert_called_once()
            self.assertTrue(fake_win._is_closing)
            # #033: _analysis_worker cancelled BEFORE engine subprocess cancel
            self.assertLess(events.index("cancel:_analysis_worker"), events.index("engine_cancel"))
            # _ref_worker joined BEFORE _timeline_worker
            self.assertLess(join_order.index("_ref_worker"), join_order.index("_timeline_worker"))
            # waveform workers joined & retiring cleared
            self.assertFalse(wf_w.isRunning())
            self.assertFalse(wf_ret.isRunning())
            self.assertEqual(wf_tl._retiring_workers, [])
            # timers & anims & autosave & top_island stopped
            self.assertFalse(asm_timer.isActive())
            self.assertFalse(scale_timer.isActive())
            self.assertFalse(action_tt_timer.isActive())
            lang_anim.stop.assert_called_once()
            script_anim.stop.assert_called_once()
            self.assertFalse(autosave._timer.isActive())
            self.assertEqual(island._state, "idle")
            # detach_player BEFORE proxy deletion
            self.assertLess(events.index("detach_player"), events.index("delete_proxy"))
            # .clean_exit written & closeEvent_callback fired
            self.assertTrue(os.path.isfile(os.path.join(td, ".clean_exit")))
            self.assertIn("close_cb", events)
            host.deleteLater()

    def test_p1_2_queued_signals_after_cancel_ignored(self):
        """P1-2: Already-queued chunk_ready/error/finished_ok posted before cancel must never hijack Page 0."""
        queued_gate = threading.Event()
        emit_done = threading.Event()

        class _QueuedFakeWorker(AnalysisWorker):
            def run(self):
                # Emit queued signals cross-thread right before main thread processes cancel
                self.chunk_ready.emit({"percent": 30, "words": [{"id": 0, "text": "late", "start": 0.0, "end": 0.2}]})
                self.finished_ok.emit([{"id": 0, "text": "late", "start": 0.0, "end": 0.2}], [])
                self.error.emit("late error")
                emit_done.set()
                queued_gate.wait(1.0)

        page_history = [0]
        fake_island = MagicMock()
        win = SimpleNamespace(
            _is_closing=False,
            _is_live_transcribing=False,
            _is_rendering_resolve_proxy=False,
            _analysis_worker=None,
            _retiring_workers=[],
            _pre_analysis_panels_state=(False, False),
            current_source_type="file",
            drop_zone_0=MagicMock(),
            _combo_lang=MagicMock(),
            tgl_more_accurate=MagicMock(),
            top_island=fake_island,
            text_canvas=MagicMock(),
            _title_bar=MagicMock(),
            _stack=MagicMock(),
            go_to_page=MagicMock(side_effect=lambda idx: page_history.append(idx)),
            txt=lambda k, d="", **_kw: d or k,
            engine=MagicMock(),
            _track_names_to_indices=MagicMock(return_value=[]),
            _start_async_clips_layout_and_proxy=MagicMock(),
            _update_processing_progress=MagicMock(),
            _on_analysis_progress=MagicMock(),
            _on_analysis_status=MagicMock(),
        )
        win.drop_zone_0.get_files.return_value = [__file__]
        win.drop_zone_0.get_file.return_value = __file__
        win._combo_lang.text.return_value = "English"
        win.tgl_more_accurate.isChecked.return_value = False
        win._stack.currentIndex.side_effect = lambda: page_history[-1]
        win.engine.models_dir = os.path.dirname(__file__)
        win.engine.model_cache_folder.return_value = "nonexistent"
        win.engine.load_preferences.return_value = {"model": "large-v3"}

        ctrl = BackgroundLifecycleController(win)
        win._retire_background_worker = ctrl.retire_background_worker
        win._set_live_transcription_lock = ctrl.set_live_transcription_lock
        win._stop_processing_hints = ctrl.stop_processing_hints
        win._reset_session_media_state = ctrl.reset_session_media_state
        win._on_analysis_chunk_ready = ctrl.on_analysis_chunk_ready
        win._on_analysis_finished = ctrl.on_analysis_finished
        win._on_analysis_error = ctrl.on_analysis_error

        with (
            patch("gui.widgets.file_drop_zone.FileDropZone.is_supported_file", return_value=True),
            patch("gui.main_window.AnalysisWorker", _QueuedFakeWorker),
        ):
            ctrl.on_start_analysis()
            # Fire singleShot(0) to start worker without pumping queued cross-thread signals yet
            deadline = time.perf_counter() + 1.0
            while win._analysis_worker is None and time.perf_counter() < deadline:
                self.app.processEvents()
            aw = win._analysis_worker
            self.assertIsNotNone(aw)
            self.assertTrue(emit_done.wait(2.0))
            # Cancel BEFORE queued signals are dispatched
            ctrl.on_cancel_analysis()
            queued_gate.set()
            aw.wait(2000)
            # Now flush the queued cross-thread emissions
            self.app.processEvents()
            self.app.processEvents()

        self.assertEqual(page_history[-1], 0)
        self.assertFalse(win._is_live_transcribing)
        fake_island.show_progress.assert_not_called()
        fake_island.set_completed.assert_not_called()
        fake_island.set_error.assert_not_called()

    def test_p1_3_retired_resolve_proxy_cannot_unlock_active_assemble(self):
        """P1-3: Retired rw1 finishing while rw2 is active must not unlock Assemble, and retire disconnects finished."""
        with tempfile.TemporaryDirectory() as td:
            entered1 = threading.Event()
            gate1 = threading.Event()
            gate2 = threading.Event()
            call_idx = {"n": 0}
            call_lock = threading.Lock()

            def _fake_render(_tl, _ep, _uid, is_cancelled_cb=None, **_kw):
                with call_lock:
                    call_idx["n"] += 1
                    idx = call_idx["n"]
                if idx == 1:
                    entered1.set()
                    gate1.wait(1.5)
                else:
                    gate2.wait(1.5)
                return None

            eng = MagicMock()
            eng.os_doc.get_temp_folder.return_value = td
            eng.load_preferences.return_value = {"resolve_render_timeline_proxy": True}
            eng.resolve_handler.has_complex_timeline_video.return_value = True
            eng.resolve_handler.render_timeline_video_proxy.side_effect = _fake_render
            eng.current_proxy_video_path = None

            win = SimpleNamespace(
                _is_closing=False,
                _transcription_source={"source_type": "resolve", "timeline_name": "TL1"},
                _is_live_transcribing=False,
                _is_rendering_resolve_proxy=False,
                _analysis_worker=None,
                analyze_thread=None,
                _resolve_proxy_worker=None,
                _retiring_workers=[],
                engine=eng,
                btn_assemble=MagicMock(),
                audio_preview=MagicMock(),
                txt=lambda k, d="", **_kw: d or k,
            )
            ctrl = BackgroundLifecycleController(win)
            ctrl.maybe_start_resolve_timeline_proxy("TL1")
            rw1 = win._resolve_proxy_worker
            self.assertIsNotNone(rw1)
            self.assertTrue(win._is_rendering_resolve_proxy)
            self.assertTrue(entered1.wait(1.5))

            # Start rw2 while rw1 is still running; rw1 is retired (including disconnecting 'finished')
            ctrl.maybe_start_resolve_timeline_proxy("TL1")
            rw2 = win._resolve_proxy_worker
            self.assertIsNot(rw1, rw2)
            self.assertTrue(win._is_rendering_resolve_proxy)

            # Let rw1 finish while rw2 is still running -> Assemble MUST remain locked!
            gate1.set()
            self.assertTrue(rw1.wait(2000))
            self.app.processEvents()
            self.assertTrue(win._is_rendering_resolve_proxy)

            # Now let rw2 finish -> Assemble unlocks cleanly
            gate2.set()
            self.assertTrue(rw2.wait(2000))
            self.app.processEvents()
            self.assertFalse(win._is_rendering_resolve_proxy)

    def test_p2_3_autosave_manager_stop_joins_active_worker_thread(self):
        """P2-3: AutoSaveManager.stop() deterministically joins an active _save_worker thread."""
        with tempfile.TemporaryDirectory() as td:
            entered = threading.Event()
            release = threading.Event()
            finished_cleanly = {"done": False}

            def _slow_save_bws(*_a, **_kw):
                entered.set()
                release.wait(1.0)
                finished_cleanly["done"] = True

            eng = MagicMock()
            eng.save_bws.side_effect = _slow_save_bws
            eng._get_resolve_project_name.return_value = "Proj"

            mgr = AutoSaveManager(eng, td)
            mgr._pending_packet_fn = lambda: ({"words_data": [], "transcription_source": {"timeline_name": "T"}}, {})
            mgr._do_save()
            self.assertTrue(entered.wait(1.5))
            t_ref = mgr._worker_thread
            self.assertIsNotNone(t_ref)
            self.assertTrue(t_ref.is_alive())

            def _release_soon():
                time.sleep(0.05)
                release.set()

            threading.Thread(target=_release_soon, daemon=True).start()
            mgr.stop(wait_timeout_s=1.5)
            self.assertFalse(t_ref.is_alive())
            self.assertTrue(finished_cleanly["done"])


class TestPoint10CHygiene(unittest.TestCase):
    def test_main_window_line_count_exports_and_no_long_dashes(self):
        mw_path = SRC / "gui" / "main_window.py"
        lines = mw_path.read_text(encoding="utf-8").splitlines()
        self.assertLess(len(lines), 4000, f"main_window.py too large: {len(lines)} lines")
        self.assertIsNotNone(_ProjectImportWorker)
        self.assertTrue(hasattr(controllers_pkg, "BackgroundLifecycleController"))

        files_to_check = [
            SRC / "gui" / "controllers" / "background_lifecycle_controller.py",
            SRC / "gui" / "controllers" / "__init__.py",
            SRC / "gui" / "main_window.py",
            SRC / "gui" / "components" / "top_status_island.py",
            SRC / "handlers" / "analysis_worker.py",
            SRC / "handlers" / "autosave_manager.py",
            SRC / "gui" / "controllers" / "workspace_controller.py",
            Path(__file__),
        ]
        for fpath in files_to_check:
            txt = fpath.read_text(encoding="utf-8")
            self.assertNotIn("\u2013", txt, f"Literal en-dash found in {fpath}")
            self.assertNotIn("\u2014", txt, f"Literal em-dash found in {fpath}")


if __name__ == "__main__":
    unittest.main()
