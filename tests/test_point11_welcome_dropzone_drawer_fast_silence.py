#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Fast regression tests for Roadmap Cementing Point 11:
Welcome screen (source switching, local multi-file queue, Resolve Free 21.1+
track options drawer, Fast Silence, and no Whisper model selector on Welcome).
"""

import math
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QWidget

import config
from gui.components.track_options_drawer import TrackOptionsDrawer
from gui.controllers.welcome_controller import (
    WelcomeController,
    compute_track_linking_enabled,
    order_timelines_active_first,
    parse_fast_silence_params,
    parse_track_names_to_indices,
    validate_welcome_source,
)
from gui.views.welcome_view import SourceActionsBox, build_welcome_view
from gui.widgets.buttons import CustomDropdown, ToggleSwitch
from gui.widgets.file_drop_zone import FileDropZone

_APP = QApplication.instance() or QApplication([])


class _FakeEngine:
    def __init__(self, prefs=None, resolve_installed=False, resolve_connected=False):
        self._prefs = dict(prefs or {})
        self.os_doc = MagicMock()
        self.os_doc.get_resolve_installation_info.return_value = {
            "installed": resolve_installed,
            "edition": "Free" if resolve_installed else "None",
        }
        self.resolve_handler = MagicMock()
        self.resolve_handler.is_connected.return_value = resolve_connected
        self.resolve_handler.is_bridge_connected.return_value = False
        self.resolve_handler.get_current_project_name.return_value = "DemoProject" if resolve_connected else ""
        self.resolve_handler.get_resolve_edition_info.return_value = {
            "installed": resolve_installed,
            "edition": "Free" if resolve_installed else "None",
            "is_mas": False,
        }
        self.resolve_handler.is_mas_sandbox_active.return_value = False
        self.resolve_handler.is_free_21_1_or_newer.return_value = False
        self.resolve_handler._cached_timeline_tracks = {}
        self.resolve_handler._tracks_cache = {}
        self.resolve_handler.bridge_client = None

    def load_preferences(self):
        return dict(self._prefs)

    def save_preferences(self, updates):
        if isinstance(updates, dict):
            self._prefs.update(updates)

    def reset_analysis_cancel(self):
        pass


class _DummyWelcomeWin(QWidget):
    def __init__(self, engine, lang="en"):
        super().__init__()
        self.engine = engine
        self.lang = lang
        self._is_closing = False
        self._rebuilding_scale = False
        self._startup_skip_resolve_refresh = False
        self._refreshing_connection = False
        self._ref_worker = None
        self._timeline_worker = None
        self._track_worker = None
        self._retiring_workers = []
        self.welcome_ctrl = WelcomeController(self)
        self.populate_calls = []
        self.shared_tooltip = None

    def txt(self, key, default=None):
        trans = config.TRANS.get(self.lang) or config.TRANS.get("en") or {}
        if key in trans:
            return trans[key]
        en = config.TRANS.get("en") or {}
        return en.get(key, default if default is not None else key)

    def _create_info_icon(self, tip_key):
        lbl = QLabel("i")
        lbl.custom_tooltip_text = tip_key
        return lbl

    def _save_single_pref(self, key, value):
        self.engine.save_preferences({key: value})

    def _retire_background_worker(self, w):
        self._retiring_workers.append(w)
        try:
            w.requestInterruption()
        except Exception:
            pass

    def _on_settings(self):
        pass

    def _on_import_project(self):
        pass

    def _on_start_analysis(self):
        pass

    def _on_import_script(self):
        pass

    def _on_fast_silence(self):
        return self.welcome_ctrl.on_fast_silence()

    def _on_fs_finished(self, words_data, segments_data):
        return self.welcome_ctrl.on_fs_finished(words_data, segments_data)

    def _on_more_accurate_toggled(self, checked):
        return self.welcome_ctrl.on_more_accurate_toggled(checked)

    def _refresh_davinci_connection(self):
        return self.welcome_ctrl.refresh_davinci_connection()

    def _populate_timeline_track_combos(self, *_args, should_refresh=None):
        self.populate_calls.append(should_refresh)
        return self.welcome_ctrl.populate_timeline_track_combos(*_args, should_refresh=should_refresh)

    def _on_timeline_selected(self, tl_name, track_combo, mirror_tl_combo=None):
        return self.welcome_ctrl.on_timeline_selected(tl_name, track_combo, mirror_tl_combo=mirror_tl_combo)

    def _sync_script_edit_height(self, animated=False):
        pass


class TestPoint11PureHelpers(unittest.TestCase):
    def test_parse_fast_silence_params_commas_clamping_and_invalid(self):
        self.assertEqual(parse_fast_silence_params("-38,5", "0,25", "0,4"), (-38.5, 0.25, 0.4))
        self.assertEqual(parse_fast_silence_params("-150", "-5", "0.001"), (-90.0, 0.0, 0.05))
        self.assertEqual(parse_fast_silence_params("12", "9.9", "42.0"), (0.0, 2.0, 10.0))
        self.assertEqual(
            parse_fast_silence_params("nan", "inf", "-inf", -41.0, 0.12, 0.3),
            (-41.0, 0.12, 0.3),
        )
        self.assertEqual(
            parse_fast_silence_params("abc", "", None, -42.0, 0.1, 0.2),
            (-42.0, 0.1, 0.2),
        )

    def test_parse_track_names_to_indices(self):
        indices, unresolved = parse_track_names_to_indices(
            ["A1", "Audio 2", "A3: Mic", "Host", "MysteryTrack"],
            cached_audio_tracks=[(4, "Host"), (5, "Guest")],
        )
        self.assertEqual(indices, [1, 2, 3, 4])
        self.assertEqual(unresolved, ["MysteryTrack"])

    def test_order_timelines_active_first(self):
        self.assertEqual(
            order_timelines_active_first(["TL1", "TL2", "TL2", "TL3"], "TL3"),
            ["TL3", "TL1", "TL2"],
        )
        self.assertEqual(
            order_timelines_active_first(["TL1", "TL2"], "Missing"),
            ["TL1", "TL2"],
        )

    def test_validate_welcome_source(self):
        self.assertEqual(
            validate_welcome_source(True, [], False, "", [], "No TL"),
            (False, "msg_file_not_selected"),
        )
        self.assertEqual(
            validate_welcome_source(
                True, ["/nope.txt"], False, "", [], "No TL",
                is_supported_fn=FileDropZone.is_supported_file,
                is_file_fn=lambda _p: True,
            ),
            (False, "msg_unsupported_file_format"),
        )
        self.assertEqual(
            validate_welcome_source(
                True, ["/ok.wav"], False, "", [], "No TL",
                is_supported_fn=FileDropZone.is_supported_file,
                is_file_fn=lambda _p: True,
            ),
            (True, ""),
        )
        self.assertEqual(
            validate_welcome_source(False, [], False, "TL1", ["TL1"], "No TL"),
            (False, "msg_resolve_not_connected"),
        )
        self.assertEqual(
            validate_welcome_source(False, [], True, "Select...", ["TL1"], "No TL", "Select..."),
            (False, "msg_no_timelines_detected"),
        )
        self.assertEqual(
            validate_welcome_source(False, [], True, "TL1", ["TL1"], "No TL"),
            (True, ""),
        )

    def test_compute_track_linking_enabled(self):
        self.assertTrue(compute_track_linking_enabled(True, False, "drt", False))
        self.assertTrue(compute_track_linking_enabled(False, True, "drt", False))
        self.assertFalse(compute_track_linking_enabled(False, False, "drt", True))
        self.assertTrue(compute_track_linking_enabled(False, False, "xml", False))
        self.assertTrue(compute_track_linking_enabled(False, False, "", True))
        self.assertFalse(compute_track_linking_enabled(False, False, "", False))


class TestPoint11WelcomeView(unittest.TestCase):
    def setUp(self):
        self._orig_scale = config.UI_SCALE_PERCENT
        config.set_ui_scale(100)

    def tearDown(self):
        config.set_ui_scale(self._orig_scale)

    def test_welcome_no_model_selector_no_unicode_gear_and_file_isolation(self):
        eng = _FakeEngine(resolve_installed=False, resolve_connected=False)
        win = _DummyWelcomeWin(eng)
        with patch("gui.views.welcome_view.is_embedded_in_resolve", return_value=False):
            page = build_welcome_view(win)
        try:
            self.assertFalse(hasattr(win, "combo_model"), "Welcome must not have Whisper model selector")
            self.assertFalse(hasattr(win, "_combo_model"), "Welcome must not have Whisper model selector")
            self.assertEqual(page.btn_welcome_settings.text(), "")
            self.assertNotIn("\u2699", page.btn_welcome_settings.text())
            opt_file = win.txt("src_local_file")
            self.assertEqual(win.combo_source_0.options_list, [opt_file])
            self.assertEqual(win.current_source_type, "file")
            eng.resolve_handler.get_all_timelines.assert_not_called()
            # SourceActionsBox must not hold a permanent QGraphicsOpacityEffect at rest
            self.assertIsNone(win.source_actions_0.graphicsEffect())
            win.source_actions_0.set_state(True, False, animated=False)
            self.assertIsNone(win.source_actions_0.graphicsEffect())
        finally:
            page.deleteLater()
            win.deleteLater()

    def test_fast_silence_resolve_mode_not_clipped_across_scales(self):
        for scale in (0.75, 1.0, 1.5, 2.0):
            config.set_ui_scale(int(round(scale * 100)))
            eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
            win = _DummyWelcomeWin(eng)
            win.populate_calls.clear()
            with patch("gui.views.welcome_view.is_embedded_in_resolve", return_value=False), \
                 patch.object(win, "_populate_timeline_track_combos"):
                page = build_welcome_view(win)
            try:
                page.resize(int(1280 * scale), int(800 * scale))
                page.preload(int(1280 * scale), int(800 * scale))
                page._apply_source_mode("resolve", animated=False)
                page.switch_workspace_instant(1)
                _APP.processEvents()
                btn_bottom = win.btn_run_fs.mapTo(win.welcome_stack, win.btn_run_fs.rect().bottomLeft()).y()
                self.assertLessEqual(
                    btn_bottom,
                    win.welcome_stack.height(),
                    f"Run Detection clipped in welcome_stack at scale {scale}: {btn_bottom} > {win.welcome_stack.height()}",
                )
                self.assertLessEqual(
                    btn_bottom,
                    page.H_MAX_CONTENT,
                    f"Run Detection clipped in H_MAX_CONTENT at scale {scale}: {btn_bottom} > {page.H_MAX_CONTENT}",
                )
            finally:
                page.deleteLater()
                win.deleteLater()

    def test_stop_bridge_skips_redundant_refresh(self):
        eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
        eng.resolve_handler.is_bridge_connected.return_value = True
        win = _DummyWelcomeWin(eng)
        with patch("gui.views.welcome_view.is_embedded_in_resolve", return_value=False), \
             patch.object(win, "_populate_timeline_track_combos") as mock_pop:
            page = build_welcome_view(win)
            try:
                page.show()
                mock_pop.reset_mock()
                win.btn_stop_bridge_0.click()
                eng.resolve_handler.stop_bridge.assert_called_once()
                mock_pop.assert_called_once_with(should_refresh=False)
            finally:
                page.deleteLater()
                win.deleteLater()

    def test_file_mode_switch_collapses_expanded_track_options_drawer(self):
        eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
        win = _DummyWelcomeWin(eng)
        with patch("gui.views.welcome_view.is_embedded_in_resolve", return_value=False), \
             patch.object(win, "_populate_timeline_track_combos"):
            page = build_welcome_view(win)
        drawer = TrackOptionsDrawer(win, eng)
        drawer.is_expanded = True
        drawer.setFixedHeight(200)
        win.w_track_options = drawer
        try:
            page._apply_source_mode("file", animated=False)
            self.assertFalse(drawer.is_expanded)
            self.assertEqual(drawer.height(), 0)
        finally:
            drawer.deleteLater()
            page.deleteLater()
            win.deleteLater()


class TestPoint11FileDropZone(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.f1 = os.path.join(self._tmpdir.name, "a.wav")
        self.f2 = os.path.join(self._tmpdir.name, "b.mp4")
        self.f3 = os.path.join(self._tmpdir.name, "c.mp3")
        self.bad = os.path.join(self._tmpdir.name, "notes.txt")
        self.subdir = os.path.join(self._tmpdir.name, "folder")
        os.makedirs(self.subdir, exist_ok=True)
        for p in (self.f1, self.f2, self.f3, self.bad):
            Path(p).write_bytes(b"data")

    def tearDown(self):
        self._tmpdir.cleanup()

    def test_queue_ops_duplicate_no_shake_invalid_shakes(self):
        dz = FileDropZone(lang="en")
        try:
            with patch.object(dz, "_start_async_duration_probe"):
                dz.set_files([self.f1])
                self.assertEqual(len(dz.get_files()), 1)
                dz.add_files([self.f2, self.f3])
                self.assertEqual(dz.get_files(), [os.path.abspath(self.f1), os.path.abspath(self.f2), os.path.abspath(self.f3)])
                # Duplicate drop must NOT trigger error shake
                dz._shake_err_border = False
                dz.add_files([self.f1])
                self.assertFalse(getattr(dz, "_shake_err_border", False))
                # Mixed duplicate + invalid MUST trigger shake
                with patch.object(dz, "shake") as mock_shake:
                    dz.add_files([self.f1, self.bad])
                    mock_shake.assert_called_once()
                # Invalid file and directory MUST trigger shake
                with patch.object(dz, "shake") as mock_shake:
                    dz.add_files([self.bad])
                    mock_shake.assert_called_once()
                with patch.object(dz, "shake") as mock_shake:
                    dz.add_files([self.subdir])
                    mock_shake.assert_called_once()
                # Reorder, remove, clear
                dz.move_file(2, 0)
                self.assertEqual(dz.get_files()[0], os.path.abspath(self.f3))
                dz.remove_file(0)
                self.assertEqual(len(dz.get_files()), 2)
                dz.clear_files()
                self.assertEqual(dz.get_files(), [])
        finally:
            dz.stop_probe_worker(wait_ms=500)
            dz.deleteLater()

    def test_peer_sync_shares_cache_no_duplicate_probe_and_prunes_streams(self):
        dz0 = FileDropZone(lang="en")
        dz1 = FileDropZone(lang="en")
        dz0.link_peer(dz1)
        try:
            with patch.object(dz0, "_start_async_duration_probe") as p0, \
                 patch.object(dz1, "_start_async_duration_probe") as p1:
                dz0.set_files([self.f1, self.f2])
                p0.assert_called_once()
                p1.assert_not_called()
                self.assertEqual(dz1.get_files(), dz0.get_files())
                self.assertIs(dz0._durations_cache, dz1._durations_cache)
                self.assertIs(dz0._audio_streams_cache, dz1._audio_streams_cache)
                dz0.set_audio_stream_selection({os.path.abspath(self.f1): 1, os.path.abspath(self.f2): "all"})
                dz0._sync_peer_streams()
                self.assertEqual(dz1.get_audio_stream_selection(), {os.path.abspath(self.f1): 1, os.path.abspath(self.f2): "all"})
                dz0.remove_file(0)
                self.assertNotIn(os.path.abspath(self.f1), dz0._selected_audio_streams)
                self.assertNotIn(os.path.abspath(self.f1), dz1._selected_audio_streams)
                dz0.clear_files()
                self.assertEqual(dz0._selected_audio_streams, {})
                self.assertEqual(dz1._selected_audio_streams, {})
        finally:
            dz0.stop_probe_worker(wait_ms=500)
            dz1.stop_probe_worker(wait_ms=500)
            dz0.deleteLater()
            dz1.deleteLater()

    def test_stop_probe_worker_clean_and_survives_widget_delete_while_slow_probe_runs(self):
        dz = FileDropZone(lang="en")
        started = threading.Event()
        gate = threading.Event()
        finished = threading.Event()
        try:
            def _slow_probe(_fp):
                started.set()
                gate.wait(0.25)
                finished.set()
                return 1.5, []

            with patch.object(dz, "_probe_media_meta", side_effect=_slow_probe):
                dz._start_async_duration_probe([self.f1])
                worker = dz._dur_probe_worker
                self.assertIsNotNone(worker)
                self.assertIsNone(worker.parent(), "_DurationProbeWorker must be unparented (parent=None)")
                self.assertTrue(started.wait(1.0))
                # Short wait times out while probe is actively running; deleting widget must NOT SIGABRT.
                dz.stop_probe_worker(wait_ms=10)
                self.assertIsNone(dz._dur_probe_worker)
                dz.deleteLater()
                _APP.processEvents()
                gate.set()
                self.assertTrue(finished.wait(2.0))
                worker.wait(2000)
                _APP.processEvents()
        finally:
            gate.set()


class TestPoint11TrackOptionsDrawer(unittest.TestCase):
    def test_no_blocking_rpc_in_init_and_free_21_1_vs_studio_drt_tooltip(self):
        eng = _FakeEngine(
            prefs={"timeline_assembly_method": "drt"},
            resolve_installed=True,
            resolve_connected=True,
        )
        eng.resolve_handler.is_free_21_1_or_newer.return_value = False
        win = _DummyWelcomeWin(eng)
        win.current_source_type = "resolve"
        win._transcription_source = {"source_type": "resolve", "timeline_name": "TL1"}

        drawer = TrackOptionsDrawer(win, eng)
        try:
            # __init__ MUST NOT block with Resolve RPC
            eng.resolve_handler.get_timeline_tracks.assert_not_called()
            # Studio + DRT: toggles blocked, w_linking_box still mouse-enabled for tooltip
            self.assertTrue(drawer.tgl_link_av._blocked)
            self.assertTrue(drawer.tgl_link_all._blocked)
            self.assertFalse(drawer.w_linking_box.testAttribute(Qt.WA_TransparentForMouseEvents))
            self.assertTrue(bool(drawer.w_link_av.toolTip()))
            # Resolve Free 21.1+ overrides DRT preference and unlocks linking
            eng.resolve_handler.is_free_21_1_or_newer.return_value = True
            drawer.load_config()
            self.assertFalse(drawer.tgl_link_av._blocked)
            self.assertFalse(drawer.tgl_link_all._blocked)
        finally:
            drawer.deleteLater()
            win.deleteLater()

    def test_refresh_tracks_updates_expanded_height(self):
        eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
        win = _DummyWelcomeWin(eng)
        win.current_source_type = "resolve"
        win._transcription_source = {
            "source_type": "resolve",
            "timeline_name": "TL1",
            "assembly_track_config": {"audio_mode": "cust", "video_mode": "all"},
        }
        eng.resolve_handler._cached_timeline_tracks = {
            "TL1": ([(i, f"Audio {i}") for i in range(1, 5)], [(1, "Video 1")])
        }
        drawer = TrackOptionsDrawer(win, eng)
        try:
            drawer.resize(300, 0)
            drawer.is_expanded = True
            drawer.refresh_tracks(allow_rpc=False)
            h_4 = drawer.height()

            eng.resolve_handler._cached_timeline_tracks = {
                "TL1": ([(i, f"Audio {i}") for i in range(1, 13)], [(i, f"Video {i}") for i in range(1, 5)])
            }
            drawer.refresh_tracks(allow_rpc=False)
            h_12 = drawer.height()
            self.assertGreater(h_12, h_4)
            self.assertEqual(len(drawer.a_track_checkboxes), 12)
        finally:
            drawer.deleteLater()
            win.deleteLater()

    def test_async_track_fetch_supersedes_stale_timeline_and_notifies_p_main(self):
        eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
        win = _DummyWelcomeWin(eng)
        win.current_source_type = "resolve"
        win.p_main = MagicMock()
        win._transcription_source = {
            "source_type": "resolve",
            "timeline_name": "TL1",
            "assembly_track_config": {"audio_mode": "cust", "video_mode": "all"},
        }
        eng.resolve_handler._cached_timeline_tracks = {}
        tl1_started = threading.Event()
        tl1_release = threading.Event()
        tl2_done = threading.Event()

        def _fake_get_tracks(name):
            if name == "TL1":
                tl1_started.set()
                tl1_release.wait(0.5)
                res = ([(i, f"Audio {i}") for i in range(1, 3)], [(1, "Video 1")])
                eng.resolve_handler._cached_timeline_tracks["TL1"] = res
                return res
            res = ([(i, f"Audio {i}") for i in range(1, 8)], [(1, "Video 1")])
            eng.resolve_handler._cached_timeline_tracks["TL2"] = res
            tl2_done.set()
            return res

        eng.resolve_handler.get_timeline_tracks.side_effect = _fake_get_tracks
        drawer = TrackOptionsDrawer(win, eng)
        try:
            drawer.resize(300, 0)
            drawer.is_expanded = True
            drawer._start_async_tracks_fetch("TL1")
            w1 = drawer._track_fetch_worker
            self.assertIsNotNone(w1)
            self.assertIsNone(w1.parent())
            self.assertTrue(tl1_started.wait(1.0))

            # Switch timeline while TL1 is still in-flight
            win._transcription_source["timeline_name"] = "TL2"
            drawer._start_async_tracks_fetch("TL2")
            w2 = drawer._track_fetch_worker
            self.assertIsNot(w1, w2)
            self.assertTrue(tl2_done.wait(2.0))
            tl1_release.set()
            w2.wait(2000)
            w1.wait(2000)
            _APP.processEvents()

            self.assertEqual(len(drawer.a_track_checkboxes), 7)
            win.p_main.resizeEvent.assert_called()
        finally:
            tl1_release.set()
            drawer.stop_track_worker(wait_ms=1000)
            drawer.deleteLater()
            win.deleteLater()


class TestPoint11ControllerIntegration(unittest.TestCase):
    def test_unbound_file_mode_guard(self):
        class _Dummy:
            current_source_type = "file"
            engine = _FakeEngine()

        d = _Dummy()
        from gui.main_window import BadWordsGUI
        BadWordsGUI._populate_timeline_track_combos(d)
        self.assertFalse(hasattr(d, "_timeline_worker"))

    def test_timeline_selected_mirrors_via_block_signals(self):
        eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
        eng.resolve_handler._tracks_cache = {"TL2": ["A1", "A2"]}
        win = _DummyWelcomeWin(eng)
        win.combo_tl_0 = CustomDropdown(["TL1", "TL2"])
        win.combo_tl_0.setText("TL1")
        win.combo_tl_1 = CustomDropdown(["TL1", "TL2"])
        win.combo_tl_1.setText("TL1")
        win.combo_tr_0 = MagicMock()
        win.combo_tr_1 = MagicMock()
        external_hits = []
        win.combo_tl_1.valueChanged.connect(lambda v: external_hits.append(v))
        try:
            win._on_timeline_selected("TL2", win.combo_tr_0, win.combo_tl_1)
            self.assertEqual(win.combo_tl_1.text(), "TL2")
            self.assertEqual(external_hits, [])
            # External listener must STILL be connected after mirroring
            win.combo_tl_1.valueChanged.emit("TL1")
            self.assertEqual(external_hits, ["TL1"])
        finally:
            win.combo_tl_0.deleteLater()
            win.combo_tl_1.deleteLater()
            win.deleteLater()

    def test_timelines_ready_no_sync_get_audio_tracks_on_gui_thread(self):
        eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
        eng.resolve_handler.get_all_timelines.return_value = ["TL1", "TL2"]
        eng.resolve_handler.get_current_timeline_name.return_value = "TL1"
        eng.resolve_handler.get_audio_tracks.return_value = ["A1"]
        win = _DummyWelcomeWin(eng)
        win.current_source_type = "resolve"
        win.combo_tl_0 = CustomDropdown(["TL2"])
        win.combo_tl_0.setText("TL2")
        win.combo_tl_1 = CustomDropdown(["TL2"])
        win.combo_tl_1.setText("TL2")
        win.combo_tr_0 = MagicMock()
        win.combo_tr_1 = MagicMock()
        main_tid = threading.get_ident()
        call_threads = []
        def _tracked_tracks(name):
            call_threads.append((name, threading.get_ident()))
            return ["A1"]
        eng.resolve_handler.get_audio_tracks.side_effect = _tracked_tracks
        try:
            win._populate_timeline_track_combos(should_refresh=False)
            self.assertIsNotNone(win._timeline_worker)
            win._timeline_worker.wait(5000)
            _APP.processEvents()
            self.assertTrue(call_threads)
            for _name, tid in call_threads:
                self.assertNotEqual(tid, main_tid, "get_audio_tracks must NEVER run on GUI thread")
        finally:
            win.combo_tl_0.deleteLater()
            win.combo_tl_1.deleteLater()
            win.deleteLater()

    def test_fast_silence_clamps_persists_pad_and_syncs_editor_spinboxes(self):
        with tempfile.TemporaryDirectory() as td:
            wav = os.path.join(td, "clip.wav")
            Path(wav).write_bytes(b"RIFF")
            eng = _FakeEngine(prefs={"silence_auto_threshold": False})
            win = _DummyWelcomeWin(eng)
            win.current_source_type = "file"
            win.drop_zone_1 = FileDropZone(lang="en")
            with patch.object(win.drop_zone_1, "_start_async_duration_probe"):
                win.drop_zone_1.set_files([wav])
            win.input_fs_thresh = QLineEdit("-120,0")
            win.input_fs_pad = QLineEdit("5,5")
            win.input_fs_min_dur = QLineEdit("0,01")
            win.tgl_fs_auto_thresh = ToggleSwitch()
            win.tgl_fs_auto_thresh.setChecked(False, animated=False)
            win.tgl_fs_cut = ToggleSwitch()
            win.tgl_fs_cut.setChecked(True, animated=False)
            win.tgl_fs_mark = ToggleSwitch()
            win.tgl_fs_mark.setChecked(False, animated=False)
            win.spin_thresh = QLineEdit("-42.0")
            win.spin_pad = QLineEdit("0.1")
            win.spin_silence_min_dur = QLineEdit("0.2")
            win.tgl_silence_auto_thresh = ToggleSwitch()
            win.tgl_silence_cut = ToggleSwitch()
            win.tgl_silence_mark = ToggleSwitch()
            win.go_to_page = MagicMock()
            win._reset_session_media_state = MagicMock()
            win._start_async_clips_layout_and_proxy = MagicMock()
            win._on_analysis_finished = MagicMock()
            win._on_analysis_progress = MagicMock()
            win._on_analysis_status = MagicMock()
            win._on_analysis_error = MagicMock()
            win._update_silence_auto_thresh_ui = MagicMock()
            win._update_silence_container_state = MagicMock()
            win._toggle_activity = MagicMock()
            try:
                with patch("gui.main_window.AnalysisWorker") as mock_aw:
                    win._on_fast_silence()
                    _APP.processEvents()
                    QTimer.singleShot(0, lambda: None)
                    _APP.processEvents()
                    self.assertTrue(mock_aw.called)
                    saved_prefs = eng.load_preferences()
                    self.assertEqual(saved_prefs["silence_threshold_db"], -90.0)
                    self.assertEqual(saved_prefs["ui_spin_pad"], 2.0)
                    self.assertEqual(saved_prefs["silence_min_dur"], 0.05)

                cut_signals = []
                mark_signals = []
                win.tgl_silence_cut.toggled.connect(lambda v: cut_signals.append(v))
                win.tgl_silence_mark.toggled.connect(lambda v: mark_signals.append(v))
                win._on_fs_finished([{"text": "[FAST_SILENCE_TRACK]", "start": 0.0, "end": 1.0}], [])
                self.assertEqual(win.spin_thresh.text(), "-90.0")
                self.assertEqual(win.spin_pad.text(), "2.0")
                self.assertEqual(win.spin_silence_min_dur.text(), "0.05")
                self.assertFalse(win.tgl_silence_auto_thresh.isChecked())
                self.assertTrue(win.tgl_silence_cut.isChecked())
                self.assertEqual(cut_signals, [])
                self.assertEqual(mark_signals, [])
            finally:
                win.drop_zone_1.stop_probe_worker(wait_ms=500)
                win.drop_zone_1.deleteLater()
                win.deleteLater()

    def test_rebuild_ui_for_scale_preserves_full_multifile_queue_and_streams(self):
        from gui.main_window import BadWordsGUI
        with tempfile.TemporaryDirectory() as td:
            f1 = os.path.join(td, "1.wav")
            f2 = os.path.join(td, "2.mp4")
            f3 = os.path.join(td, "3.mp3")
            for p in (f1, f2, f3):
                Path(p).write_bytes(b"data")

            eng = _FakeEngine()
            win = _DummyWelcomeWin(eng)
            win.setUpdatesEnabled = MagicMock()
            win.setWindowTitle = MagicMock()
            win.takeCentralWidget = MagicMock(return_value=None)
            win.go_to_page = MagicMock()
            win._update_open_panel_widths = MagicMock()
            win._apply_rebuilt_state = MagicMock()
            win.drop_zone_0 = FileDropZone(lang="en")
            win.drop_zone_1 = FileDropZone(lang="en")
            win.drop_zone_0.link_peer(win.drop_zone_1)
            with patch.object(win.drop_zone_0, "_start_async_duration_probe"):
                win.drop_zone_0.set_files([f1, f2, f3])
                win.drop_zone_0.set_audio_stream_selection({os.path.abspath(f2): 1})
                win.drop_zone_0._sync_peer_streams()

            def _fake_rebuild(_prefs, is_rebuild=True):
                win.drop_zone_0 = FileDropZone(lang="en")
                win.drop_zone_1 = FileDropZone(lang="en")
                win.drop_zone_0.link_peer(win.drop_zone_1)
                win.drop_zone_0._start_async_duration_probe = MagicMock()
                win.drop_zone_1._start_async_duration_probe = MagicMock()

            win._init_workspace_ui = _fake_rebuild
            try:
                BadWordsGUI.rebuild_ui_for_scale(win)
                self.assertEqual(
                    win.drop_zone_0.get_files(),
                    [os.path.abspath(f1), os.path.abspath(f2), os.path.abspath(f3)],
                )
                self.assertEqual(
                    win.drop_zone_1.get_files(),
                    [os.path.abspath(f1), os.path.abspath(f2), os.path.abspath(f3)],
                )
                self.assertEqual(
                    win.drop_zone_0.get_audio_stream_selection(),
                    {os.path.abspath(f2): 1},
                )
            finally:
                win.drop_zone_0.stop_probe_worker(wait_ms=500)
                win.drop_zone_1.stop_probe_worker(wait_ms=500)
                win.drop_zone_0.deleteLater()
                win.drop_zone_1.deleteLater()
                win.deleteLater()

    def test_main_window_line_count_reduced(self):
        lines = (ROOT / "src" / "gui" / "main_window.py").read_text(encoding="utf-8").splitlines()
        self.assertLess(len(lines), 5500, f"main_window.py unexpectedly large: {len(lines)}")


if __name__ == "__main__":
    unittest.main()
