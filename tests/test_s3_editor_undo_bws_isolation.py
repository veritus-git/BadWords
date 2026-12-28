#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Stabilization Session S3:
1. Analyze (Compare) & Analyze (Standalone) visual layers, repeat re-runs, Eraser & manual colors.
2. Shortcut isolation (InlineWordEditBox, script box, search, Settings, non-editor N) & Undo/Redo stacks.
3. Backward compatibility with 4.1.x .bws files & words_data[0] contracts.
4. Session isolation on .bws import, Fast Silence validation/cleanup, and waveform reset.
"""

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

import algorithms
import config
from engine.audio_engine import AudioEngine
from gui.main_window import BadWordsGUI
from gui.components.waveform_timeline import WaveformTimelineWidget
from osdoc import OSDoctor


class TestS3EditorUndoBwsIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        config.apply_dark_app_theme(cls.app)

    def _make_fake_engine(self, source_mode="resolve"):
        tmp_dir = Path(tempfile.mkdtemp(prefix="bw_s3_"))
        prefs = dict(config.DEFAULT_SETTINGS)
        prefs.update({
            "gui_lang": "en",
            "ui_scale_mode": "manual",
            "ui_scale_pct": 100,
            "model": "large-v3",
            "device": "CPU",
            "auto_filler_enabled": True,
            "filler_words": ["um", "uh"],
            "show_inaudible": True,
            "show_typos": True,
            "silence_cut": True,
            "silence_mark": False,
            "auto_cut_colors": ["red", "blue"],
            "source_mode": source_mode,
            "offset": 0.133,
            "custom_markers": [],
            "favorites": [],
        })
        store = dict(prefs)

        rh = MagicMock()
        rh.is_connected.return_value = (source_mode == "resolve")
        rh.is_bridge_connected.return_value = False
        rh.is_free_21_1_or_newer.return_value = False
        rh.get_resolve_edition_info.return_value = {"edition": "Free", "is_21_1_or_newer": False}
        rh.get_project_name.return_value = "Test Project"
        rh.get_current_project_name.return_value = "Test Project"
        rh.project.GetName.return_value = "Test Project"
        rh.fps = 24.0
        rh.get_all_timelines.return_value = ["Timeline 1"]
        rh.get_current_timeline_name.return_value = "Timeline 1"
        rh.get_timeline_tracks.return_value = ["A1"]
        rh.get_timeline_clips_layout.return_value = []

        engine = MagicMock()
        engine.os_doc = OSDoctor()
        engine.resolve_handler = rh
        engine.ffmpeg_cmd = "ffmpeg"
        engine.models_dir = str(tmp_dir / "models")
        engine.current_proxy_video_path = None
        engine.current_analysis_audio_path = None
        engine.last_audio_path = None
        engine.current_clips_info = None
        engine.get_available_audio_tracks.return_value = ["Track 1"]
        engine.verify_hardware_compute.return_value = True
        engine.get_custom_markers.return_value = []
        engine.load_preferences.side_effect = lambda: dict(store)

        def _save_prefs(new_p):
            if isinstance(new_p, dict):
                store.update(new_p)
            return True

        engine.save_preferences.side_effect = _save_prefs
        engine.run_standalone_analysis.side_effect = lambda words, show_inaud=True: (
            algorithms.analyze_repeats(words, show_inaudible=show_inaud)
        )
        engine.run_comparison_analysis.side_effect = lambda script, words: list(
            algorithms.compare_script_to_transcript(script, words)
        )
        engine.calculate_timeline_structure.side_effect = AudioEngine.calculate_timeline_structure.__get__(engine, AudioEngine)
        engine.calculate_timeline_structure_with_cuts.side_effect = AudioEngine.calculate_timeline_structure_with_cuts.__get__(engine, AudioEngine)
        return engine, tmp_dir

    def _create_win(self, source_mode="resolve"):
        engine, tmp_dir = self._make_fake_engine(source_mode=source_mode)
        with patch.object(BadWordsGUI, "check_telemetry", lambda self: None), \
             patch.object(BadWordsGUI, "_start_update_check", lambda self: None), \
             patch.object(BadWordsGUI, "_check_crash_recovery", lambda self: None):
            win = BadWordsGUI(engine, engine.resolve_handler)
        return win, tmp_dir

    def _cleanup_win(self, win):
        if getattr(win, "autosave_manager", None) is not None and hasattr(win.autosave_manager, "discard_autosave"):
            win.autosave_manager.discard_autosave()
        if getattr(win, "_settings_dialog", None) is not None:
            try:
                win._settings_dialog.close()
                win._settings_dialog.deleteLater()
            except Exception:
                pass
            win._settings_dialog = None
        if hasattr(win, "text_canvas") and win.text_canvas is not None:
            win.text_canvas.words_data = []
        win.closeEvent = lambda e: e.accept()
        win.close()
        win.deleteLater()
        self.app.processEvents()

    # ------------------------------------------------------------------
    # 1. Analyze (Compare) & Analyze (Standalone)
    # ------------------------------------------------------------------
    def test_1_compare_preserves_red_blue_green_brown_and_clears_suppressed(self):
        win, _ = self._create_win()
        try:
            win.tgl_show_typos.setChecked(True)
            win.tgl_mark_inaudible.setChecked(True)
            words = [
                {"id": 0, "text": "Wait", "start": 0.1, "end": 0.3, "status": None, "manual_status": None, "overlay_suppressed": True},
                {"id": 1, "text": "this", "start": 0.4, "end": 0.6, "status": None, "manual_status": None, "overlay_suppressed": True},
                {"id": 2, "text": "is", "start": 0.7, "end": 0.9, "status": None, "manual_status": None},
                {"id": 3, "text": "Wait", "start": 1.0, "end": 1.2, "status": None, "manual_status": None},
                {"id": 4, "text": "this", "start": 1.3, "end": 1.5, "status": None, "manual_status": None},
                {"id": 5, "text": "is", "start": 1.6, "end": 1.8, "status": None, "manual_status": None},
                {"id": 6, "text": "helo", "start": 1.9, "end": 2.2, "status": None, "manual_status": None, "overlay_suppressed": True},
                {"id": 7, "text": "world", "start": 2.3, "end": 2.6, "status": None, "manual_status": None},
                {"id": 8, "text": "(...)", "start": 2.7, "end": 3.0, "type": "inaudible", "is_inaudible": True, "status": "inaudible", "selected": True},
                {"id": 9, "text": "garbage", "start": 3.1, "end": 3.4, "status": None, "manual_status": None},
                {"id": 10, "text": "extra", "start": 3.5, "end": 3.8, "status": None, "manual_status": None},
            ]
            res = algorithms.compare_script_to_transcript("Wait this is hello world", copy.deepcopy(words))
            win._finalize_analysis_words(list(res), pre_words=copy.deepcopy(words), pre_manual={})

            out = win.text_canvas.words_data
            # No word had stale overlay_suppressed=True after Compare
            self.assertFalse(any(w.get("overlay_suppressed") for w in out if not w.get("is_inaudible")))
            # Red ('bad') for extra unmatched words at end must survive _calculate_visual_layer
            self.assertEqual(out[9]["algo_status"], "bad")
            self.assertEqual(out[9]["status"], "bad")
            self.assertTrue(out[9]["selected"])
            # Blue ('repeat') from _phase_f_retake_detection must carry algo_status='repeat' and survive
            self.assertEqual(out[0]["algo_status"], "repeat")
            self.assertEqual(out[0]["status"], "repeat")
            # Green ('typo') for 'helo' vs 'hello' must survive even though overlay_suppressed had been True
            self.assertEqual(out[6]["algo_status"], "typo")
            self.assertEqual(out[6]["status"], "typo")
            # Brown [inaudible] untouched
            self.assertEqual(out[8]["status"], "inaudible")
            self.assertTrue(out[8]["is_inaudible"])
        finally:
            self._cleanup_win(win)

    def test_1b_standalone_reruns_remark_eraser_normal_and_respect_manual_colors(self):
        win, _ = self._create_win()
        try:
            words = [
                {"id": 0, "text": "Hello", "start": 0.1, "end": 0.3, "status": None, "manual_status": None},
                {"id": 1, "text": "world", "start": 0.4, "end": 0.6, "status": None, "manual_status": None},
                {"id": 2, "text": "Hello", "start": 0.8, "end": 1.0, "status": None, "manual_status": None},
                {"id": 3, "text": "world", "start": 1.1, "end": 1.3, "status": None, "manual_status": None},
                {"id": 4, "text": "(...)", "start": 1.4, "end": 1.7, "type": "inaudible", "is_inaudible": True, "status": "inaudible", "selected": True},
            ]
            win.tgl_mark_inaudible.setChecked(True)
            win.text_canvas.load_data(words)

            def _run_standalone_and_wait():
                import time as _time
                win._on_analyze_standalone()
                deadline = _time.monotonic() + 5.0
                while getattr(win, "_standalone_worker", None) is not None and _time.monotonic() < deadline:
                    QApplication.processEvents()
                    _time.sleep(0.01)
                QApplication.processEvents()

            # 1st Standalone run
            _run_standalone_and_wait()
            self.assertEqual(win.text_canvas.words_data[0]["status"], "repeat")
            self.assertEqual(win.text_canvas.words_data[0]["algo_status"], "repeat")

            # Use Gumka (Marker 4 -> manual_status='normal') on word 0, manual red on word 1, custom marker on word 2
            win.rb_mark_inaudible.setChecked(True)
            win.text_canvas._apply_marker_to_words([win.text_canvas.words_data[0]])
            self.assertEqual(win.text_canvas.words_data[0]["manual_status"], "normal")
            self.assertEqual(win.text_canvas.words_data[0]["status"], "normal")

            win.text_canvas.words_data[1]["manual_status"] = "bad"
            win._calculate_visual_layer(win.text_canvas.words_data[1])
            win.text_canvas.words_data[2]["manual_status"] = "custom_pink"
            win._calculate_visual_layer(win.text_canvas.words_data[2])

            # 2nd Standalone run: re-marks word 0 (post-Eraser 'normal'), preserves manual colors & brown [inaudible]
            _run_standalone_and_wait()
            out = win.text_canvas.words_data
            self.assertEqual(out[0]["status"], "repeat")
            self.assertEqual(out[0]["algo_status"], "repeat")
            self.assertIsNone(out[0]["manual_status"])
            self.assertEqual(out[1]["status"], "bad")
            self.assertEqual(out[1]["manual_status"], "bad")
            self.assertEqual(out[2]["status"], "custom_pink")
            self.assertEqual(out[2]["manual_status"], "custom_pink")
            self.assertEqual(out[4]["status"], "inaudible")

            # Ctrl+Z rolls back 2nd Standalone, and 3rd Standalone still works cleanly
            win.undo_manager.undo()
            self.assertEqual(win.text_canvas.words_data[0]["status"], "normal")
            _run_standalone_and_wait()
            self.assertEqual(win.text_canvas.words_data[0]["status"], "repeat")

            # If text changed so word 3 is no longer a repeat, Smart Reset clears old algo_status='repeat'
            win.text_canvas.words_data[2]["text"] = "Goodbye"
            win.text_canvas.words_data[2]["manual_status"] = None
            win.text_canvas.words_data[0]["text"] = "Alpha"
            _run_standalone_and_wait()
            self.assertIsNone(win.text_canvas.words_data[3].get("algo_status"))
        finally:
            self._cleanup_win(win)

    # ------------------------------------------------------------------
    # 2. Shortcut isolation & Undo/Redo
    # ------------------------------------------------------------------
    def test_2_shortcut_isolation_and_undo_stack_clearing(self):
        win, _ = self._create_win()
        try:
            win.resize(1100, 720)
            win.show()
            QApplication.setActiveWindow(win)
            self.app.processEvents()

            words = [
                {"id": 0, "text": "One", "start": 0.2, "end": 0.5, "anchor_start": 0.2, "status": None, "meta_asr_version": 2},
                {"id": 1, "text": "Two", "start": 0.7, "end": 1.0, "anchor_start": 0.7, "status": None},
            ]
            win.text_canvas.load_data(copy.deepcopy(words))
            win.go_to_page(0)
            self.app.processEvents()

            # Outside editor page: N (timeline_toggle_snap) must be disabled
            snap_scs = [sc for sc in win._active_shortcuts if sc in getattr(win, "_editor_only_shortcuts", set())]
            self.assertTrue(len(snap_scs) >= 1)
            for sc in snap_scs:
                self.assertFalse(sc.isEnabled())

            # Switch to editor page (page 2): shortcuts enabled
            win.go_to_page(2)
            win.text_canvas.setFocus()
            self.app.processEvents()
            win._update_shortcut_enabled_states()
            self.assertTrue(win.sc_undo.isEnabled())
            self.assertTrue(win.sc_redo.isEnabled())
            self.assertTrue(win.sc_redo_y.isEnabled())
            self.assertTrue(win.sc_redo_shift_z.isEnabled())
            self.assertTrue(win.sc_export.isEnabled())
            for sc in snap_scs:
                self.assertTrue(sc.isEnabled())

            # Focus in script box (must be visible to accept Qt focus) disables all global shortcuts
            if not win._panel_left.isVisible():
                win._toggle_activity("script_analysis")
            win.text_script.setFocus()
            self.app.processEvents()
            win._update_shortcut_enabled_states()
            self.assertFalse(win.sc_undo.isEnabled())
            self.assertFalse(win.sc_export.isEnabled())

            # Focus in welcome_script_edit on Welcome page also disables global shortcuts
            win.go_to_page(0)
            win.tgl_more_accurate.setChecked(True)
            win.script_container.show()
            win.welcome_script_edit.show()
            win.welcome_script_edit.setFocus()
            self.app.processEvents()
            win._update_shortcut_enabled_states()
            self.assertFalse(win.sc_undo.isEnabled())
            self.assertFalse(win.sc_export.isEnabled())

            # Return to editor page & test search overlay input
            win.go_to_page(2)
            win.search_overlay.show()
            win.search_overlay.toggle_search()
            win.search_overlay.search_input.setFocus()
            self.app.processEvents()
            win._update_shortcut_enabled_states()
            self.assertFalse(win.sc_undo.isEnabled())
            self.assertFalse(win.sc_redo_y.isEnabled())
            win.search_overlay.toggle_search()

            # Focus in InlineWordEditBox disables all global shortcuts
            win.text_canvas.resize(800, 300)
            win.text_canvas._calculate_layout()
            ed = win.text_canvas.open_inline_word_editor(win.text_canvas.words_data[0])
            self.assertIsNotNone(ed)
            self.app.processEvents()
            self.assertFalse(win.sc_undo.isEnabled())
            self.assertFalse(win.sc_redo.isEnabled())
            self.assertFalse(win.sc_export.isEnabled())
            win.text_canvas._close_inline_editor(commit=False)
            self.app.processEvents()

            # Opening Settings dialog disables all global shortcuts
            win._on_settings()
            self.app.processEvents()
            win._update_shortcut_enabled_states()
            self.assertFalse(win.sc_undo.isEnabled())
            self.assertFalse(win.sc_export.isEnabled())
            win._settings_dialog.close()
            self.app.processEvents()

            # waveform_timeline.keyPressEvent must not hijack hardcoded keys
            wt = win.waveform_timeline
            wt._duration = 10.0
            wt._zoom_level = 2.0
            ev_plus = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Plus, Qt.NoModifier)
            wt.keyPressEvent(ev_plus)
            self.assertAlmostEqual(wt._zoom_level, 2.0, places=3)

            # Chapter switch clears undo_manager stacks
            win._chapters = [
                {"name": "Original", "tl_name": "TL1", "words": copy.deepcopy(words)},
                {"name": "Edit 1", "tl_name": "TL2", "words": copy.deepcopy(words)},
            ]
            win._current_chapter_idx = 0
            win.undo_manager.push({"type": "paint", "changes": {0: {"status": None, "manual_status": None, "algo_status": None, "is_auto": False, "selected": False, "overlay_suppressed": False}}})
            self.assertEqual(len(win.undo_manager.undo_stack), 1)
            win._switch_chapter("Edit 1")
            self.assertEqual(len(win.undo_manager.undo_stack), 0)
            self.assertEqual(len(win.undo_manager.redo_stack), 0)
        finally:
            self._cleanup_win(win)

    def test_2b_waveform_drag_left_onto_prev_word_undoes_both_words(self):
        win, _ = self._create_win()
        try:
            words = [
                {"id": 0, "text": "First", "start": 1.0, "end": 1.4, "anchor_start": 1.0, "status": None, "meta_asr_version": 2},
                {"id": 1, "text": "Second", "start": 1.6, "end": 2.0, "anchor_start": 1.6, "status": None},
            ]
            win.text_canvas.load_data(words)
            wt = win.waveform_timeline
            wt.resize(800, 180)
            wt._duration = 4.0
            wt.set_show_word_bounds(True)
            wt.set_words_data(win.text_canvas.words_data)

            # Gap = 200ms > 45ms: drag word 1 start left across prev_word (1.4) down to 1.2
            ok = wt.drag_boundary_to_time("1:start", 1.2)
            self.assertTrue(ok)
            self.assertAlmostEqual(win.text_canvas.words_data[1]["start"], 1.2, places=3)
            self.assertAlmostEqual(win.text_canvas.words_data[0]["end"], 1.2, places=3)

            # Ctrl+Z must restore BOTH word 1 start AND prev_word (word 0) end
            win.undo_manager.undo()
            self.assertAlmostEqual(win.text_canvas.words_data[1]["start"], 1.6, places=3)
            self.assertAlmostEqual(win.text_canvas.words_data[0]["end"], 1.4, places=3)
            self.assertFalse(win.text_canvas.words_data[0].get("manual_edited_end", False))
        finally:
            self._cleanup_win(win)

    # ------------------------------------------------------------------
    # 3. Backward compatibility with 4.1.x .bws & words_data[0]
    # ------------------------------------------------------------------
    def test_3_word0_delete_split_legacy_reset_and_hallucination_clean(self):
        win, _ = self._create_win()
        try:
            legacy_words = [
                {
                    "id": 0,
                    "text": "alpha",
                    "start": 1.00,
                    "end": 1.25,
                    "orig_start": 1.00,
                    "orig_end": 1.25,
                    "manual_edited_start": True,
                    "manual_edited_end": True,
                    "meta_audio_path": "/tmp/a.wav",
                    "meta_language": "en",
                    "clips_info": [{"path": "/tmp/c1.mp4", "duration": 2.0}],
                    "proxy_video_path": "/tmp/proxy.mp4",
                    "status": None,
                },
                {"id": 1, "text": "beta", "start": 1.30, "end": 1.60, "status": None},
                {"id": 2, "text": "gamma", "start": 1.70, "end": 2.00, "status": None, "_is_hallucination": True, "_rect": "transient"},
            ]

            # A. Split Word 0: preserves clips_info, proxy_video_path, meta_*, and copies manual_edited/orig bounds
            win.text_canvas.load_data(copy.deepcopy(legacy_words))
            self.assertTrue(win.text_canvas.apply_word_edit_or_split(win.text_canvas.words_data[0], "al pha"))
            w0_after_split = win.text_canvas.words_data[0]
            w1_after_split = win.text_canvas.words_data[1]
            self.assertEqual(w0_after_split.get("clips_info"), legacy_words[0]["clips_info"])
            self.assertEqual(w0_after_split.get("proxy_video_path"), "/tmp/proxy.mp4")
            self.assertEqual(w0_after_split.get("meta_audio_path"), "/tmp/a.wav")
            self.assertTrue(w0_after_split.get("manual_edited_start"))
            self.assertEqual(w0_after_split.get("orig_start"), 1.00)
            self.assertTrue(w1_after_split.get("manual_edited_end"))
            self.assertEqual(w1_after_split.get("orig_end"), 1.25)

            # B. Delete Word 0: preserves clips_info, proxy_video_path, meta_*, and sets manual_edited_start=True
            win.text_canvas.load_data(copy.deepcopy(legacy_words))
            self.assertTrue(win.text_canvas.delete_word_from_transcript(win.text_canvas.words_data[0]))
            new_w0 = win.text_canvas.words_data[0]
            self.assertEqual(new_w0["text"], "beta")
            self.assertEqual(new_w0.get("clips_info"), legacy_words[0]["clips_info"])
            self.assertEqual(new_w0.get("proxy_video_path"), "/tmp/proxy.mp4")
            self.assertEqual(new_w0.get("meta_audio_path"), "/tmp/a.wav")
            self.assertTrue(new_w0.get("manual_edited_start"))

            # C. _get_clean_words_data & _build_data_packet keep _is_hallucination while stripping _rect
            cleaned = win._get_clean_words_data()
            halluc_w = [w for w in cleaned if w.get("text") == "gamma"][0]
            self.assertTrue(halluc_w.get("_is_hallucination"))
            self.assertNotIn("_rect", halluc_w)

            # D. Leading silence with meta_asr_version=2 on words_data[0] gives 0.0 offset
            wt = win.waveform_timeline
            wt.resize(800, 180)
            wt._duration = 4.0
            wt.set_show_word_bounds(True)
            sil_head_v2 = [
                {"id": 0, "type": "silence", "text": "[silence]", "start": 0.0, "end": 0.5, "meta_asr_version": 2},
                {"id": 1, "text": "hi", "start": 0.5, "end": 0.9},
            ]
            wt.set_words_data(sil_head_v2)
            self.assertEqual(wt._cached_default_offset, 0.0)
            _, _, d_off = wt._get_indexed_word_handles_cache()
            self.assertEqual(d_off, 0.0)

            # E. reset_boundary_to_original on 4.1.x .bws (does not clamp raw orig_start to shifted +133ms min_t)
            bws_41x = [
                {"id": 0, "text": "one", "start": 1.30, "end": 1.38},
                {"id": 1, "text": "two", "start": 1.40, "end": 1.70},
            ]
            wt.set_words_data(bws_41x)
            self.assertAlmostEqual(wt._cached_default_offset, 0.133, places=3)
            self.assertTrue(wt.drag_boundary_to_time("1:start", 1.60))
            self.assertAlmostEqual(bws_41x[1]["start"], 1.60, places=3)
            self.assertTrue(wt.reset_boundary_handle("1:start"))
            self.assertAlmostEqual(bws_41x[1]["start"], 1.40, places=3)
            self.assertAlmostEqual(bws_41x[1]["anchor_start"], bws_41x[1]["orig_anchor_start"], places=3)
            self.assertGreater(bws_41x[1]["anchor_start"], 1.50)
            self.assertFalse(bws_41x[1].get("manual_edited_start", False))
        finally:
            self._cleanup_win(win)

    # ------------------------------------------------------------------
    # 4. Session isolation (.bws import, Fast Silence, waveform reset)
    # ------------------------------------------------------------------
    def test_4_session_isolation_on_bws_import_fast_silence_and_waveform_reset(self):
        win, _ = self._create_win(source_mode="file")
        try:
            # Populate stale session A state (File mode multi-clip + running proxy worker + zoom/locks)
            mock_proxy_w = MagicMock()
            mock_proxy_w.isRunning.return_value = True
            win._proxy_worker = mock_proxy_w
            win.engine.current_clips_info = [{"path": "/tmp/old.mp4", "duration": 3.0}]
            win.engine.current_proxy_video_path = "/tmp/old_proxy.mp4"
            win.engine.current_analysis_audio_path = "/tmp/old.wav"
            win.engine.last_audio_path = "/tmp/old.wav"
            win._current_clips_layout = [{"name": "old.mp4", "start": 0.0, "end": 3.0, "start_s": 0.0, "end_s": 3.0}]
            win.current_source_type = "file"
            win.undo_manager.push({"type": "paint", "changes": {0: {"status": None, "manual_status": None, "algo_status": None, "is_auto": False, "selected": False, "overlay_suppressed": False}}})

            wt = win.waveform_timeline
            wt.set_clips_layout(win._current_clips_layout)
            wt._prev_zoom_state = (3.5, 1.0)
            wt._pending_lock_edges[(1, "start")] = ({"id": 1}, "start")
            wt._auto_lock_timer.start(2500)

            # A. reset_view_for_new_session clears layout, prev_zoom, pending locks & lock timer
            wt.reset_view_for_new_session()
            self.assertEqual(wt._clips_layout, [])
            self.assertIsNone(wt._prev_zoom_state)
            self.assertEqual(wt._pending_lock_edges, {})
            self.assertFalse(wt._auto_lock_timer.isActive())

            # Restore stale state to verify _apply_imported_project wipes everything cleanly
            win._proxy_worker = mock_proxy_w
            win.engine.current_clips_info = [{"path": "/tmp/old.mp4", "duration": 3.0}]
            win.engine.current_proxy_video_path = "/tmp/old_proxy.mp4"
            win.engine.last_audio_path = "/tmp/old.wav"
            win._current_clips_layout = [{"name": "old.mp4", "start": 0.0, "end": 3.0, "start_s": 0.0, "end_s": 3.0}]
            wt.set_clips_layout(win._current_clips_layout)
            win.undo_manager.push({"type": "paint", "changes": {0: {"status": None, "manual_status": None, "algo_status": None, "is_auto": False, "selected": False, "overlay_suppressed": False}}})

            # B. Import a Resolve .bws project
            imported_state = {
                "words_data": [{"id": 0, "text": "hello", "start": 0.1, "end": 0.4, "meta_asr_version": 2}],
                "transcription_source": {"source_type": "resolve", "timeline_name": "Timeline 1", "all_tracks": True},
                "script_content": "",
            }
            win._pre_import_stack_idx = 0
            win._apply_imported_project(imported_state, {"bws_extras": None, "missing_media": [], "target_name": "Timeline 1"})

            mock_proxy_w.cancel.assert_called_once()
            self.assertIsNone(win.engine.current_clips_info)
            self.assertIsNone(win.engine.current_proxy_video_path)
            self.assertIsNone(win.engine.last_audio_path)
            self.assertEqual(win.current_source_type, "resolve")
            self.assertEqual(wt._clips_layout, [])
            self.assertEqual(len(win.undo_manager.undo_stack), 0)

            # C. Fast Silence validation with invalid timeline ("Select...") must stay on Page 0 (never trap on Page 1)
            win.go_to_page(0)
            win.current_source_type = "resolve"
            win.combo_tl_1.options_list = ["Timeline 1"]
            win.combo_tl_1.setText("Select...")
            with patch("gui.main_window.CustomMsgBox") as mock_msg:
                mock_msg.return_value.exec.return_value = 0
                win._on_fast_silence()
            self.assertEqual(win._stack.currentIndex(), 0)
            mock_msg.assert_called_once()
        finally:
            self._cleanup_win(win)


if __name__ == "__main__":
    unittest.main()
