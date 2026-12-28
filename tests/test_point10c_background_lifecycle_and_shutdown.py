#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: test_point10c_background_lifecycle_and_shutdown.py
ROLE: Regression Tests (Cementing Point 10C)
DESCRIPTION:
Fast unit and offscreen Qt tests for BackgroundLifecycleController, hardened
background workers (AnalysisWorker, BackgroundProxyWorker, ResolveTimelineProxyWorker,
ProjectImportWorker, ClipsProbeWorker, SilenceDetectWorker), AutoSaveManager.stop(),
TopStatusIsland lifecycle & scaled painting, serialized startup checks,
and safe cross-platform closeEvent shutdown.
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

from PySide6.QtCore import QEvent, QPointF, Qt, QThread, QTimer, QVariantAnimation, Signal, Signal
from PySide6.QtGui import QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLabel, QWidget

import config
import gui.controllers as ctrl_pkg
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
from gui.main_window import BadWordsGUI
from handlers.analysis_worker import (
    AnalysisWorker,
    BackgroundProxyWorker,
    ProjectImportWorker,
    ResolveTimelineProxyWorker,
)
from handlers.autosave_manager import AutoSaveManager

_APP = QApplication.instance() or QApplication([])


def _pump_events(ms: int = 30) -> None:
    deadline = time.monotonic() + (ms / 1000.0)
    while time.monotonic() < deadline:
        _APP.processEvents()
        time.sleep(0.005)
    _APP.processEvents()


class TestPoint10CPureHelpers(unittest.TestCase):
    def test_pure_helpers(self):
        self.assertEqual(parse_proxy_height("360p"), 360)
        self.assertEqual(parse_proxy_height(" 720P "), 720)
        self.assertEqual(parse_proxy_height("1080p"), 1080)
        self.assertEqual(parse_proxy_height("unknown"), 360)

        self.assertEqual(compute_clips_layout([]), [])
        single = compute_clips_layout([{"name": "only.mp4", "duration": 5.0}])
        self.assertEqual(len(single), 1)
        self.assertEqual(single[0]["start"], 0.0)
        self.assertEqual(single[0]["end"], 5.0)
        layout = compute_clips_layout([
            {"path": "/tmp/a.mp4", "duration": 2.5},
            {"name": "second", "path": "/tmp/b.mp4", "duration": 3.0},
        ])
        self.assertEqual(len(layout), 2)
        self.assertEqual(layout[0]["name"], "a.mp4")
        self.assertAlmostEqual(layout[0]["start"], 0.0)
        self.assertAlmostEqual(layout[0]["end"], 2.5)
        self.assertEqual(layout[1]["name"], "second")
        self.assertAlmostEqual(layout[1]["start_s"], 2.5)
        self.assertAlmostEqual(layout[1]["end_s"], 5.5)

        self.assertEqual(resolve_model_key("Large v3 (Recommended)"), "large-v3")
        self.assertEqual(resolve_model_key("Large v3 Turbo (Faster)"), "large-v3-turbo")
        self.assertEqual(resolve_model_key("medium (EN)"), "medium")
        self.assertEqual(resolve_model_key(""), "large-v3")

        langs = {"en": "English", "pl": "Polish"}
        self.assertEqual(resolve_language_code("Auto", langs), "auto")
        self.assertEqual(resolve_language_code("Polish", langs), "pl")
        self.assertEqual(resolve_language_code("Unknown", langs), "auto")

        self.assertFalse(is_analysis_busy(False, False, False))
        self.assertTrue(is_analysis_busy(True, False, False))
        self.assertTrue(is_analysis_busy(False, True, False))
        self.assertTrue(is_analysis_busy(False, False, True))

        self.assertEqual(sanitize_status_island_title("Transcribing... \u2022 45%"), "Transcribing...")
        self.assertEqual(sanitize_status_island_title("Loading \u2013 12%"), "Loading")
        self.assertEqual(sanitize_status_island_title("Done - 100% "), "Done")

        self.assertEqual(
            plan_startup_checks(None, None, False, True, True),
            ["telemetry_popup", "v4_migration_notice", "crash_recovery", "update_check"],
        )
        self.assertEqual(
            plan_startup_checks(True, None, True, False, True),
            ["telemetry_ping", "crash_report_consent", "update_check"],
        )
        self.assertEqual(
            plan_startup_checks(False, True, True, False, False),
            [],
        )


class TestPoint10CWorkers(unittest.TestCase):
    def test_project_import_worker_assembly_recipe_uses_time_and_cancel_aborts(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_dir = Path(tmp) / "temp"
            temp_dir.mkdir(parents=True, exist_ok=True)
            bws_file = Path(tmp) / "proj.bws"
            bws_file.write_bytes(b"stub")
            audio_src = Path(tmp) / "src.wav"
            audio_src.write_bytes(b"RIFF")

            mock_engine = MagicMock()
            mock_engine.os_doc.get_temp_folder.return_value = str(temp_dir)
            mock_engine.load_bws.return_value = (
                {"words_data": [], "transcription_source": {"timeline_name": "TL1"}},
                {},
                {
                    "assembly_recipe": [{"start": 0.0, "end": 1.0}],
                    "audio_path": str(audio_src),
                },
            )
            mock_engine.resolve_handler = None

            worker = ProjectImportWorker(mock_engine, str(bws_file))
            results = []
            errors = []
            worker.finished_success.connect(lambda st, mt: results.append((st, mt)))
            worker.finished_error.connect(lambda err: errors.append(err))
            worker.start()
            self.assertTrue(worker.wait(3000))
            _pump_events(20)
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 1)
            mock_engine.execute_assembly_recipe.assert_called_once()
            out_path = mock_engine.execute_assembly_recipe.call_args[0][2]
            self.assertIn("bws_assembled_", out_path)
            self.assertTrue(out_path.endswith(".flac"))

            # Verify cancel() aborts before emitting finished_success
            cancelled_results = []
            cancelled_errors = []
            gate = threading.Event()

            def _slow_load(_p):
                gate.wait(1.0)
                return ({"words_data": []}, {}, {"assembly_recipe": [1], "audio_path": str(audio_src)})

            mock_engine.load_bws.side_effect = _slow_load
            worker2 = ProjectImportWorker(mock_engine, str(bws_file))
            worker2.finished_success.connect(lambda st, mt: cancelled_results.append((st, mt)))
            worker2.finished_error.connect(lambda err: cancelled_errors.append(err))
            worker2.start()
            time.sleep(0.03)
            worker2.cancel()
            gate.set()
            self.assertTrue(worker2.wait(3000))
            _pump_events(20)
            self.assertEqual(cancelled_results, [])
            self.assertEqual(cancelled_errors, [])

    def test_proxy_workers_cancel_request_interruption_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. BackgroundProxyWorker
            bg_out = Path(tmp) / "bg_partial.mp4"
            bg_out.write_bytes(b"partial")
            eng = MagicMock()
            eng.os_doc = MagicMock()

            def _gen_proxy(clips, out_mp4, **kwargs):
                is_c = kwargs["is_cancelled_cb"]
                for _ in range(50):
                    if is_c():
                        return False
                    time.sleep(0.01)
                return True

            eng.generate_preview_proxy.side_effect = _gen_proxy
            bg_w = BackgroundProxyWorker(eng, [{"duration": 1.0}], str(bg_out))
            cancelled_bg = []
            bg_w.proxy_cancelled.connect(lambda: cancelled_bg.append(True))
            bg_w.start()
            time.sleep(0.03)
            bg_w.cancel()
            self.assertTrue(bg_w.isInterruptionRequested())
            self.assertTrue(bg_w.wait(3000))
            _pump_events(20)
            self.assertEqual(cancelled_bg, [True])
            self.assertFalse(bg_out.exists())

            # 2. ResolveTimelineProxyWorker
            res_partial = Path(tmp) / "res_uid.mp4"
            res_partial.write_bytes(b"partial")

            def _render_tl(*args, **kwargs):
                is_c = kwargs["is_cancelled_cb"]
                for _ in range(50):
                    if is_c():
                        return ""
                    time.sleep(0.01)
                return str(res_partial)

            eng.resolve_handler.render_timeline_video_proxy.side_effect = _render_tl
            res_w = ResolveTimelineProxyWorker(eng, "TL1", tmp, "res_uid")
            cancelled_res = []
            res_w.proxy_cancelled.connect(lambda: cancelled_res.append(True))
            res_w.start()
            time.sleep(0.03)
            res_w.cancel()
            self.assertTrue(res_w.isInterruptionRequested())
            self.assertTrue(res_w.wait(3000))
            _pump_events(20)
            self.assertEqual(cancelled_res, [True])
            self.assertFalse(res_partial.exists())

    def test_analysis_worker_cancel_reanalyze_error_and_empty_recovery(self):
        # 1. Start -> stream chunk -> cancel -> re-analyze cycle
        class _FakeEngine:
            def __init__(self):
                self._cancelled = False
                self.last_pipeline_error = None
                self.os_doc = MagicMock()
                self.calls = 0

            def request_cancel_analysis(self):
                self._cancelled = True

            def reset_analysis_cancel(self):
                self._cancelled = False

            def _is_analysis_cancelled(self):
                return self._cancelled

            def run_analysis_pipeline(self, settings, callback_status=None, callback_progress=None, callback_chunk=None):
                self.calls += 1
                if self.calls == 1:
                    callback_chunk({"percent": 25, "words": [{"text": "hello", "start": 0.0, "end": 0.4}]})
                    for _ in range(60):
                        if self._cancelled:
                            return (None, None)
                        time.sleep(0.01)
                    return (None, None)
                callback_progress(100)
                return ([{"text": "world", "start": 0.0, "end": 0.5}], [])

        eng = _FakeEngine()
        w1 = AnalysisWorker(eng, "run_analysis_pipeline", {})
        chunks = []
        errs1 = []
        fin1 = []
        w1.chunk_ready.connect(chunks.append)
        w1.error.connect(errs1.append)
        w1.finished_ok.connect(lambda wd, sd: fin1.append(wd))
        w1.start()
        deadline = time.monotonic() + 2.0
        while not chunks and time.monotonic() < deadline:
            _pump_events(10)
        self.assertEqual(len(chunks), 1)
        w1.cancel()
        self.assertTrue(w1.wait(3000))
        _pump_events(20)
        self.assertEqual(errs1, [])
        self.assertEqual(fin1, [])

        # Re-analyze on a fresh worker resets cancel flag properly
        w2 = AnalysisWorker(eng, "run_analysis_pipeline", {})
        fin2 = []
        w2.finished_ok.connect(lambda wd, sd: fin2.append(wd))
        w2.start()
        self.assertTrue(w2.wait(3000))
        _pump_events(20)
        self.assertEqual(len(fin2), 1)
        self.assertEqual(fin2[0][0]["text"], "world")

        # 2. Mid-stream error recovery via BackgroundLifecycleController
        stub = SimpleNamespace(
            _is_closing=False,
            _analysis_worker=MagicMock(),
            _proxy_worker=MagicMock(),
            _resolve_proxy_worker=None,
            _clips_probe_worker=None,
            _retiring_workers=[],
            _pre_analysis_panels_state=(True, False),
            _panel_left=MagicMock(),
            _panel_right=MagicMock(),
            _title_bar=MagicMock(),
            text_canvas=SimpleNamespace(_is_streaming=True, load_data=MagicMock()),
            waveform_timeline=MagicMock(),
            slider_seek=MagicMock(),
            top_island=MagicMock(),
            lbl_processing_status=MagicMock(),
            btn_assemble=MagicMock(),
            btn_analyze_standalone=MagicMock(),
            btn_analyze_compare=MagicMock(),
            btn_side_by_side_compare=MagicMock(),
            btn_import_script=MagicMock(),
            btn_clear_script=MagicMock(),
            btn_clear_transcript=MagicMock(),
            text_script=SimpleNamespace(toPlainText=lambda: "", setReadOnly=MagicMock()),
            go_to_page=MagicMock(),
            txt=lambda k, default=None: default or k,
        )
        ctrl = BackgroundLifecycleController(stub)
        with patch("gui.main_window.CustomMsgBox") as mock_box:
            ctrl.on_analysis_error("Boom failure")
            mock_box.assert_called_once()
        self.assertIsNone(stub._analysis_worker)
        self.assertIsNone(stub._proxy_worker)
        stub.text_canvas.load_data.assert_called_with([])
        stub._title_bar.deactivate_transcription_mode.assert_called_once()
        stub.top_island.set_error.assert_called_once_with("Boom failure")
        stub.go_to_page.assert_called_once_with(0)
        stub._panel_left.show.assert_called_once()
        stub._panel_right.show.assert_not_called()

        # 3. Empty words "No speech detected" recovery
        stub2 = SimpleNamespace(
            _is_closing=False,
            _analysis_worker=MagicMock(),
            _proxy_worker=None,
            _resolve_proxy_worker=None,
            _clips_probe_worker=None,
            _retiring_workers=[],
            _pre_analysis_panels_state=(False, True),
            _panel_left=MagicMock(),
            _panel_right=MagicMock(),
            _title_bar=MagicMock(),
            text_canvas=SimpleNamespace(_is_streaming=True, load_data=MagicMock()),
            waveform_timeline=MagicMock(),
            slider_seek=MagicMock(),
            top_island=MagicMock(),
            btn_assemble=MagicMock(),
            go_to_page=MagicMock(),
            txt=lambda k, default=None: default or k,
        )
        ctrl2 = BackgroundLifecycleController(stub2)
        with patch("gui.main_window.CustomMsgBox") as mock_box:
            ctrl2.on_analysis_finished([], [])
            mock_box.assert_called_once()
        self.assertIsNone(stub2._analysis_worker)
        stub2.text_canvas.load_data.assert_called_with([])
        stub2._title_bar.deactivate_transcription_mode.assert_called_once()
        stub2.top_island.slide_out.assert_called_once()
        stub2.go_to_page.assert_called_once_with(0)
        stub2._panel_right.show.assert_called_once()


class TestPoint10CTopStatusIslandAndStatus(unittest.TestCase):
    def test_top_status_island_lifecycle_and_scaled_paint(self):
        host = QWidget()
        host.resize(640, 240)
        host.show()
        tb = QFrame(host)
        tb.setGeometry(0, 0, 640, 32)
        tb.show()
        win_stub = SimpleNamespace(
            _title_bar=tb,
            txt=lambda k, default=None: default or k,
        )
        island = TopStatusIsland(host, win_stub)
        try:
            # 1. Hidden -> set_completed shows island, animates from target_y - height -> target_y, & resets dismiss timer on show_progress
            self.assertFalse(island.isVisible())
            island.set_completed("Done")
            self.assertTrue(island.isVisible())
            self.assertEqual(island._pos_anim.state(), QVariantAnimation.State.Running)
            self.assertAlmostEqual(float(island._pos_anim.startValue()), 32.0 - island._island_height, places=1)
            self.assertAlmostEqual(float(island._pos_anim.endValue()), 32.0, places=1)
            self.assertTrue(island._dismiss_timer.isActive())

            island.show_progress("Transcribing... 40%", 40)
            self.assertFalse(island._dismiss_timer.isActive())
            self.assertEqual(island._state, "working")
            self.assertEqual(island._title_text, "Transcribing...")
            self.assertEqual(island._percent_text, "40%")

            # 2. Real config.apply_ui_scaling at 75/100/150/200%: reconstruct, grab(), and verify scaled growth
            orig_mode = getattr(config, "UI_SCALE_MODE", "auto")
            orig_pct = int(getattr(config, "UI_SCALE_PCT", 100) or 100)
            heights = {}
            stop_widths = {}
            try:
                for pct in (75, 100, 150, 200):
                    config.apply_ui_scaling(mode="manual", pct=pct)
                    scaled_island = TopStatusIsland(host, win_stub)
                    try:
                        scaled_island.show_progress("Transcribing... 40%", 40)
                        pix = scaled_island.grab()
                        self.assertFalse(pix.isNull())
                        self.assertFalse(scaled_island._stop_rect.isNull())
                        heights[pct] = scaled_island.height()
                        stop_widths[pct] = scaled_island._stop_rect.width()
                    finally:
                        scaled_island.stop_and_cleanup()
                        scaled_island.close()
                self.assertGreater(heights[150], heights[100])
                self.assertGreater(heights[200], heights[150])
                self.assertGreater(stop_widths[200], stop_widths[100])
            finally:
                config.apply_ui_scaling(mode=orig_mode, pct=orig_pct)

            clicks = []
            island.grab()
            self.assertFalse(island._stop_rect.isNull())
            island.cancel_requested.connect(lambda: clicks.append(True))
            center = island._stop_rect.center()
            ev = QMouseEvent(
                QEvent.MouseButtonPress,
                QPointF(center),
                QPointF(center),
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
            island.mousePressEvent(ev)
            self.assertEqual(clicks, [True])

            # 3. Hidden -> set_error shows island cleanly and scales error icon paint
            island.hide()
            island._state = "idle"
            island.slide_out()  # no-op when hidden & idle
            self.assertNotEqual(island._pos_anim.state(), QVariantAnimation.State.Running)

            island.set_error("Network\nfailed")
            self.assertTrue(island.isVisible())
            self.assertEqual(island._state, "error")
            self.assertTrue(island._dismiss_timer.isActive())
            err_img = QImage(320, 48, QImage.Format_ARGB32)
            island.render(err_img)

            # 4. stop_and_cleanup halts all timers/animations and removes event filter
            island.stop_and_cleanup()
            self.assertEqual(island._state, "idle")
            self.assertFalse(island._spinner_timer.isActive())
            self.assertFalse(island._dismiss_timer.isActive())
        finally:
            island.close()
            host.close()

    def test_temporary_status_survives_deleted_label_and_closing(self):
        host = QWidget()
        lbl = QLabel(host)
        stub = SimpleNamespace(
            _is_closing=False,
            lbl_analysis_duration=lbl,
            _last_analysis_time_raw="0:12",
            txt=lambda k, default=None: "Analyzed in {time}" if k == "txt_analyzed_in" else (default or k),
        )
        ctrl = BackgroundLifecycleController(stub)
        ctrl.show_temporary_status("Saving...", duration_ms=10)
        self.assertEqual(lbl.text(), "Saving...")
        lbl.deleteLater()
        _pump_events(30)  # timer fires after widget is deleted -> must not raise RuntimeError
        host.close()


class TestPoint10CStartupProxySilenceAndShutdown(unittest.TestCase):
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
        self.assertTrue(win._startup_telemetry_timer.isActive())
        self.assertFalse(win._startup_crash_timer.isActive())
        self.assertFalse(win._startup_update_timer.isActive())

        # Invoke sequentially through timer signals with 0 overlap
        win._startup_telemetry_timer.timeout.emit()
        self.assertEqual(order, ["telemetry"])
        self.assertTrue(win._startup_crash_timer.isActive())
        self.assertFalse(win._startup_update_timer.isActive())

        win._startup_crash_timer.timeout.emit()
        self.assertEqual(order, ["telemetry", "crash"])
        self.assertTrue(win._startup_update_timer.isActive())

        win._startup_update_timer.timeout.emit()
        self.assertEqual(order, ["telemetry", "crash", "update"])

        # Closing aborts subsequent steps
        win._is_closing = True
        order.clear()
        win._startup_telemetry_timer.timeout.emit()
        self.assertEqual(order, [])

    def test_resolve_proxy_blocks_on_analysis_worker_and_stale_silence_ignored(self):
        # 1. _maybe_start_resolve_timeline_proxy must block when _analysis_worker is running
        running_aw = MagicMock()
        running_aw.isRunning.return_value = True
        win_proxy = MagicMock(spec=BadWordsGUI)
        win_proxy._is_closing = False
        win_proxy._is_live_transcribing = False
        win_proxy._analysis_worker = running_aw
        win_proxy.analyze_thread = None
        win_proxy._transcription_source = {"source_type": "resolve", "timeline_name": "TL1"}
        win_proxy.engine = MagicMock()
        BadWordsGUI._maybe_start_resolve_timeline_proxy(win_proxy)
        win_proxy.engine.load_preferences.assert_not_called()

        # 2. _run_silence_recompute ignores stale worker emission
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "a.wav"
            wav.write_bytes(b"RIFF")
            words = [{"text": "hi", "meta_audio_path": str(wav)}]
            eng = MagicMock()
            eng.load_preferences.return_value = {"silence_auto_threshold": False}
            eng._get_audio_duration.return_value = 5.0
            gate = threading.Event()
            call_count = {"n": 0}

            def _detect(*args, **kwargs):
                call_count["n"] += 1
                idx = call_count["n"]
                if idx == 1:
                    gate.wait(0.8)
                    return ([{"s": 0.0, "e": 1.0}], {"threshold_used_db": -40.0})
                return ([{"s": 2.0, "e": 3.0}], {"threshold_used_db": -42.0})

            eng.detect_silence_v2.side_effect = _detect
            win_sil = SimpleNamespace(
                _is_closing=False,
                engine=eng,
                text_canvas=SimpleNamespace(words_data=words),
                _retiring_workers=[],
                _refresh_cut_preview=MagicMock(),
            )
            ctrl_sil = BackgroundLifecycleController(win_sil)
            ctrl_sil.run_silence_recompute()
            w1 = win_sil._silence_detect_worker
            time.sleep(0.02)
            ctrl_sil.run_silence_recompute()
            w2 = win_sil._silence_detect_worker
            self.assertIsNot(w1, w2)
            gate.set()
            w2.wait(3000)
            w1.wait(3000)
            _pump_events(30)
            # Only newer worker w2's silences remain (padded around 2.0..3.0, not 0.0..1.0)
            sil = words[0]["meta_global_silence"]
            self.assertEqual(len(sil), 1)
            self.assertGreater(sil[0]["s"], 1.5)

    def test_close_event_full_teardown_order_and_clean_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            autosave_dir = Path(tmp) / "autosave"
            autosave_dir.mkdir(parents=True, exist_ok=True)
            proxy_file = Path(tmp) / "session_proxy.mp4"
            proxy_file.write_bytes(b"mp4")

            events = []

            class _TrackedWorker(QThread):
                def __init__(self, tag):
                    super().__init__()
                    self.tag = tag
                    self.ev = threading.Event()

                def cancel(self):
                    events.append(f"cancel:{self.tag}")
                    self.ev.set()

                def wait(self, msecs=-1):
                    events.append(f"wait:{self.tag}")
                    return super().wait(msecs)

                def run(self):
                    while not self.ev.is_set() and not self.isInterruptionRequested():
                        self.msleep(10)

            aw = _TrackedWorker("aw")
            ref_w = _TrackedWorker("ref")
            tl_w = _TrackedWorker("tl")
            wf_w = _TrackedWorker("wf")
            ret_w = _TrackedWorker("ret")
            for w in (aw, ref_w, tl_w, wf_w, ret_w):
                w.start()

            asm_timer = QTimer()
            asm_timer.setSingleShot(True)
            asm_timer.start(5000)

            mock_engine = MagicMock()
            mock_engine.os_doc.get_autosave_dir.return_value = str(autosave_dir)
            mock_engine.current_proxy_video_path = str(proxy_file)
            mock_engine.request_cancel_analysis.side_effect = lambda: events.append("cancel:engine")

            def _detach():
                events.append("detach_player")
                self.assertTrue(proxy_file.exists(), "Proxy deleted before QMediaPlayer detached!")

            wf_tl = SimpleNamespace(_worker=wf_w, _retiring_workers=[ret_w])
            ap = SimpleNamespace(
                update_timer=MagicMock(),
                _teardown_boost_sink=lambda: events.append("teardown_boost"),
                waveform_timeline=wf_tl,
                detach_player=_detach,
                release_media_for_file=MagicMock(),
            )
            autosave_mgr = MagicMock()
            autosave_mgr.stop.side_effect = lambda: events.append("autosave_stop")
            top_island = MagicMock()
            top_island.stop_and_cleanup.side_effect = lambda: events.append("top_island_cleanup")

            win = MagicMock()
            win._is_closing = False
            win._settings_dialog = None
            win._analysis_worker = aw
            win._proxy_worker = None
            win._clips_probe_worker = None
            win._resolve_proxy_worker = None
            win._ref_worker = ref_w
            win._timeline_worker = tl_w
            win._track_worker = None
            win._standalone_worker = None
            win._analyze_thread = None
            win._sbs_thread = None
            win._import_worker = None
            win._silence_detect_worker = None
            win._assembly_thread = None
            win._assembly_sigs = None
            win._update_thread = None
            win._retiring_workers = []
            win._assembly_start_timer = asm_timer
            win._global_app_filter = None
            win._session_generated_proxies = {str(proxy_file.resolve())}
            win.audio_preview = ap
            win.waveform_timeline = wf_tl
            win.autosave_manager = autosave_mgr
            win.top_island = top_island
            win.engine = mock_engine
            win.closeEvent_callback = lambda: events.append("cb")
            win.txt.return_value = "Yes"

            ev = MagicMock()
            with patch("gui.main_window.CustomMsgBox") as mock_box:
                mock_box.return_value.exec.return_value = QDialog.Accepted
                BadWordsGUI.closeEvent(win, ev)

            ev.accept.assert_called_once()
            self.assertFalse(asm_timer.isActive())
            self.assertFalse(proxy_file.exists())
            self.assertTrue((autosave_dir / ".clean_exit").is_file())
            self.assertLess(events.index("cancel:aw"), events.index("cancel:engine"))
            self.assertLess(events.index("wait:ref"), events.index("wait:tl"))
            self.assertIn("autosave_stop", events)
            self.assertIn("top_island_cleanup", events)
            self.assertIn("teardown_boost", events)
            self.assertIn("wait:wf", events)
            self.assertIn("wait:ret", events)
            self.assertIn("detach_player", events)
            self.assertIn("cb", events)

    def test_retired_resolve_proxy_finished_keeps_newer_lock_and_no_duplicate_retire(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = MagicMock()
            eng.load_preferences.return_value = {"resolve_render_timeline_proxy": True}
            eng.current_proxy_video_path = None
            eng.resolve_handler.has_complex_timeline_video.return_value = True
            eng.os_doc.get_temp_folder.return_value = tmp

            class _FakeResWorker(QThread):
                progress = Signal(int)
                proxy_ready = Signal(str)
                proxy_failed = Signal(str)
                proxy_cancelled = Signal()

                def __init__(self, *_a, **_kw):
                    super().__init__()
                    self.ev = threading.Event()
                    self.cancelled = False

                def cancel(self):
                    self.cancelled = True

                def release(self):
                    self.ev.set()

                def run(self):
                    self.ev.wait(0.8)

            btn_assemble = MagicMock()
            win = SimpleNamespace(
                _is_closing=False,
                _is_live_transcribing=False,
                _is_rendering_resolve_proxy=False,
                _analysis_worker=None,
                analyze_thread=None,
                _resolve_proxy_worker=None,
                _retiring_workers=[],
                _transcription_source={"source_type": "resolve", "timeline_name": "TL1"},
                engine=eng,
                btn_assemble=btn_assemble,
                audio_preview=None,
                txt=lambda k, default=None: default or k,
            )
            ctrl = BackgroundLifecycleController(win)
            with patch("gui.main_window.ResolveTimelineProxyWorker", _FakeResWorker):
                ctrl.maybe_start_resolve_timeline_proxy("TL1")
                w1 = win._resolve_proxy_worker
                self.assertTrue(win._is_rendering_resolve_proxy)

                # Calling retire twice on running w1 must NOT duplicate w1 in _retiring_workers
                ctrl.retire_background_worker(w1)
                ctrl.retire_background_worker(w1)
                self.assertTrue(w1.cancelled)
                self.assertEqual(win._retiring_workers.count(w1), 1)
                win._resolve_proxy_worker = None

                # Start newer w2 while w1 finishes -> w1.finished MUST NOT unlock btn_assemble
                ctrl.maybe_start_resolve_timeline_proxy("TL1")
                w2 = win._resolve_proxy_worker
                self.assertIsNot(w1, w2)
                w1.release()
                self.assertTrue(w1.wait(2000))
                _pump_events(20)
                self.assertTrue(win._is_rendering_resolve_proxy)

                # Finishing w2 unlocks cleanly
                w2.release()
                self.assertTrue(w2.wait(2000))
                _pump_events(20)
                self.assertFalse(win._is_rendering_resolve_proxy)

    def test_autosave_manager_stop_prevents_toctou_save_and_timer_restart(self):
        from handlers.autosave_manager import AutoSaveManager

        with tempfile.TemporaryDirectory() as tmp:
            eng = MagicMock()
            saved = []
            eng.save_bws.side_effect = lambda *a, **kw: saved.append(True)
            mgr = AutoSaveManager(eng, tmp)
            mgr._pending_packet_fn = lambda: ({"words_data": [], "transcription_source": {}}, {})
            mgr._resave_pending = True

            # Hold _save_lock to simulate thread spawned right before stop()
            mgr._save_lock.acquire()
            mgr._worker_running = True
            t = threading.Thread(
                target=mgr._save_worker,
                args=({"words_data": [], "transcription_source": {}}, {}),
                daemon=True,
            )
            mgr._save_thread = t
            t.start()
            time.sleep(0.02)

            # Release lock concurrently as stop() executes
            def _release_soon():
                time.sleep(0.03)
                mgr._save_lock.release()

            threading.Thread(target=_release_soon, daemon=True).start()
            mgr.stop(wait_timeout_s=1.0)
            _pump_events(30)

            self.assertEqual(saved, [], "Stopped AutoSaveManager must not call save_bws after lock release")
            self.assertFalse(mgr._timer.isActive(), "Stopped AutoSaveManager must not restart timer in finally:")

            # Post-stop schedule() must be a no-op
            mgr.schedule(lambda: ({"words_data": [], "transcription_source": {}}, {}))
            self.assertIsNone(mgr._pending_packet_fn)
            self.assertFalse(mgr._timer.isActive())

    def test_single_ref_workers_unwinding_do_not_sigabrt_on_completion_or_error(self):
        # Prove parentless AnalysisWorker & ProjectImportWorker keep alive in _retiring_workers
        # if run() is still unwinding when completion/error slots run on GUI thread.
        win = SimpleNamespace(
            _is_closing=False,
            _analysis_worker=None,
            _import_worker=None,
            _proxy_worker=None,
            _resolve_proxy_worker=None,
            _clips_probe_worker=None,
            _retiring_workers=[],
            _pre_analysis_panels_state=(False, False),
            _title_bar=MagicMock(),
            text_canvas=SimpleNamespace(_is_streaming=False, load_data=MagicMock()),
            waveform_timeline=None,
            slider_seek=None,
            audio_preview=None,
            top_island=MagicMock(),
            lbl_processing_status=MagicMock(),
            bar_processing=MagicMock(),
            btn_assemble=MagicMock(),
            go_to_page=MagicMock(),
            txt=lambda k, default=None: default or k,
        )
        ctrl = BackgroundLifecycleController(win)
        unwind_evt = threading.Event()

        class _UnwindingAnalysis(QThread):
            error = Signal(str)

            def run(self):
                self.error.emit("late error")
                unwind_evt.wait(0.8)

        w_aw = _UnwindingAnalysis()
        win._analysis_worker = w_aw
        w_aw.error.connect(ctrl.on_analysis_error)
        with patch("gui.main_window.CustomMsgBox"):
            w_aw.start()
            deadline = time.monotonic() + 1.5
            while win._analysis_worker is not None and time.monotonic() < deadline:
                _pump_events(10)
            self.assertIsNone(win._analysis_worker)
            self.assertIn(w_aw, win._retiring_workers)
            del w_aw  # drop caller local ref while thread still unwinding!
            unwind_evt.set()
            _pump_events(60)
            self.assertEqual(win._retiring_workers, [])

        # Same for ProjectImportWorker error path
        unwind_imp = threading.Event()

        class _UnwindingImport(QThread):
            finished_error = Signal(str)

            def run(self):
                self.finished_error.emit("bad bws")
                unwind_imp.wait(0.8)

        w_imp = _UnwindingImport()
        win._import_worker = w_imp
        w_imp.finished_error.connect(lambda err, w=w_imp: ctrl.release_completed_worker("_import_worker", expected_worker=w))
        w_imp.start()
        deadline = time.monotonic() + 1.5
        while win._import_worker is not None and time.monotonic() < deadline:
            _pump_events(10)
        self.assertIsNone(win._import_worker)
        self.assertIn(w_imp, win._retiring_workers)
        del w_imp
        unwind_imp.set()
        _pump_events(60)
        self.assertEqual(win._retiring_workers, [])

    def test_startup_chain_survives_telemetry_and_crash_exceptions(self):
        calls = []

        def _bad_tel():
            calls.append("tel")
            raise RuntimeError("telemetry boom")

        def _bad_crash():
            calls.append("crash")
            raise RuntimeError("crash check boom")

        win = SimpleNamespace(
            _is_closing=False,
            check_telemetry=_bad_tel,
            _check_crash_recovery=_bad_crash,
            _start_update_check=lambda: calls.append("update"),
        )
        ctrl = BackgroundLifecycleController(win)
        ctrl.schedule_startup_checks()
        with patch("osdoc.log_error"):
            win._startup_telemetry_timer.timeout.emit()
            self.assertTrue(win._startup_crash_timer.isActive())
            win._startup_crash_timer.timeout.emit()
            self.assertTrue(win._startup_update_timer.isActive())
            win._startup_update_timer.timeout.emit()
        self.assertEqual(calls, ["tel", "crash", "update"])

        # check_telemetry still invokes check_v4_migration_notice when telemetry prefs raise
        v4_calls = []
        bad_eng = MagicMock()
        bad_eng.os_doc.get_telemetry_pref.side_effect = RuntimeError("pref fail")
        win2 = SimpleNamespace(
            _is_closing=False,
            engine=bad_eng,
            check_v4_migration_notice=lambda: v4_calls.append(True),
        )
        with patch("osdoc.log_error"):
            BackgroundLifecycleController(win2).check_telemetry()
        self.assertEqual(v4_calls, [True])

    def test_welcome_fast_silence_cancel_concurrent_and_empty_recovery(self):
        from gui.controllers.welcome_controller import WelcomeController

        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "test.wav"
            wav.write_bytes(b"RIFF")

            # 1. Concurrent on_fast_silence while _analysis_worker is running returns early
            running_aw = MagicMock()
            running_aw.isRunning.return_value = True
            win_busy = SimpleNamespace(
                _is_closing=False,
                _analysis_worker=running_aw,
                go_to_page=MagicMock(),
            )
            WelcomeController(win_busy).on_fast_silence()
            win_busy.go_to_page.assert_not_called()

            # 2. Cancel before singleShot(0) fires launches 0 workers
            eng = MagicMock()
            eng.load_preferences.return_value = {}
            win_fs = SimpleNamespace(
                _is_closing=False,
                _analysis_worker=None,
                _analysis_launch_gen=0,
                current_source_type="file",
                drop_zone_1=SimpleNamespace(get_files=lambda: [str(wav)], get_file=lambda: str(wav)),
                input_fs_thresh=SimpleNamespace(text=lambda: "-42"),
                input_fs_pad=SimpleNamespace(text=lambda: "0.1"),
                input_fs_min_dur=SimpleNamespace(text=lambda: "0.2"),
                engine=eng,
                go_to_page=MagicMock(),
                repaint=MagicMock(),
                findChildren=lambda *_a: [],
                txt=lambda k, default=None: default or k,
                _retire_background_worker=MagicMock(),
                _stop_processing_hints=MagicMock(),
                _panel_left=MagicMock(),
                _panel_right=MagicMock(),
                btn_cancel_analysis=MagicMock(),
                bar_processing=MagicMock(),
                welcome_stack=MagicMock(),
            )
            wc = WelcomeController(win_fs)
            with patch("gui.main_window.AnalysisWorker") as mock_aw:
                wc.on_fast_silence()
                win_fs._analysis_launch_gen += 1  # simulate cancel before singleShot(0)
                _pump_events(25)
                mock_aw.assert_not_called()

            # 3. Empty on_fs_finished retires stale workers & restores panels
            stale_pw = MagicMock()
            win_fs._proxy_worker = stale_pw
            win_fs._pre_analysis_panels_state = (True, False)
            with patch("gui.main_window.CustomMsgBox"):
                wc.on_fs_finished([], [])
            win_fs._retire_background_worker.assert_called_once_with(stale_pw)
            self.assertIsNone(win_fs._proxy_worker)
            win_fs._panel_left.show.assert_called_once()
            win_fs.welcome_stack.setCurrentIndex.assert_called_once_with(1)

    def test_close_event_stops_audio_preview_fetch_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev_stop = threading.Event()

            class _FetchThread(QThread):
                def __init__(self):
                    super().__init__()
                    self.waited = False

                def wait(self, msecs=-1):
                    self.waited = True
                    return super().wait(msecs)

                def run(self):
                    while not ev_stop.is_set() and not self.isInterruptionRequested():
                        self.msleep(10)

            ft = _FetchThread()
            ft.start()
            eng = MagicMock()
            eng.os_doc.get_autosave_dir.return_value = tmp
            eng.current_proxy_video_path = None
            ap = SimpleNamespace(
                update_timer=MagicMock(),
                _teardown_boost_sink=MagicMock(),
                _fetch_thread=ft,
                waveform_timeline=None,
                detach_player=MagicMock(),
            )
            win = MagicMock()
            win._is_closing = False
            win._settings_dialog = None
            win._analysis_worker = None
            win._proxy_worker = None
            win._clips_probe_worker = None
            win._resolve_proxy_worker = None
            win._ref_worker = None
            win._timeline_worker = None
            win._track_worker = None
            win._standalone_worker = None
            win._analyze_thread = None
            win._sbs_thread = None
            win._import_worker = None
            win._silence_detect_worker = None
            win._assembly_thread = None
            win._assembly_sigs = None
            win._update_thread = None
            win._retiring_workers = []
            win._global_app_filter = None
            win._session_generated_proxies = set()
            win.audio_preview = ap
            win.waveform_timeline = None
            win.engine = eng
            win.closeEvent_callback = None
            win.txt.return_value = "Yes"

            ev = MagicMock()
            with patch("gui.main_window.CustomMsgBox") as mock_box:
                mock_box.return_value.exec.return_value = QDialog.Accepted
                BadWordsGUI.closeEvent(win, ev)

            self.assertTrue(ft.waited)
            self.assertFalse(ft.isRunning())
            self.assertIsNone(ap._fetch_thread)


class TestPoint10CHygieneAndStructure(unittest.TestCase):
    def test_main_window_line_count_exports_and_no_long_dashes(self):
        mw_lines = (SRC / "gui" / "main_window.py").read_text(encoding="utf-8").splitlines()
        self.assertLess(len(mw_lines), 4000, f"main_window.py still too large: {len(mw_lines)} lines")

        for sym in (
            "BackgroundLifecycleController",
            "compute_clips_layout",
            "is_analysis_busy",
            "parse_proxy_height",
            "plan_startup_checks",
            "resolve_language_code",
            "resolve_model_key",
            "sanitize_status_island_title",
        ):
            self.assertTrue(hasattr(ctrl_pkg, sym), f"Missing export in gui.controllers: {sym}")
            self.assertIn(sym, ctrl_pkg.__all__)

        checked_files = [
            SRC / "handlers" / "analysis_worker.py",
            SRC / "handlers" / "autosave_manager.py",
            SRC / "gui" / "components" / "top_status_island.py",
            SRC / "gui" / "controllers" / "__init__.py",
            SRC / "gui" / "controllers" / "background_lifecycle_controller.py",
            SRC / "gui" / "controllers" / "workspace_controller.py",
            SRC / "gui" / "components" / "audio_preview.py",
            SRC / "gui" / "main_window.py",
            Path(__file__),
        ]
        for path in checked_files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("\u2013", text, f"Literal en-dash found in {path}")
            self.assertNotIn("\u2014", text, f"Literal em-dash found in {path}")


if __name__ == "__main__":
    unittest.main()
