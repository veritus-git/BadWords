#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: test_point12a_transcript_canvas_search_undo.py
ROLE: Fast Regression Test Suite (Point 12A)
DESCRIPTION:
Covers pure canvas helpers, live Qt TranscriptionCanvas layout/RTL/SBS/streaming/empty-fill,
mouse/keyboard selection modes, inline editing/splitting/deletion/locks, SearchOverlayWidget,
UndoManager full roundtrip, MarkerDialog blocked-color/focus safety, and structural invariants.
"""

import os
import sys
import time
import unittest
from unittest.mock import patch
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QScrollArea, QWidget

import config
from gui.components.canvas.helpers import (
    collect_inaudible_run_indices,
    compute_split_timestamps,
    detect_rtl_mode,
    filter_visible_words,
    find_search_matches,
    format_segment_timestamp,
    merge_manual_marks_into_words,
    merge_strikethrough_runs,
    resolve_word_list_index,
)
from gui.components.search_overlay import SearchOverlayWidget
from gui.components.transcription_canvas import TranscriptionCanvas, _InlineWordEdit
from gui.dialogs.marker_dialog import MarkerDialog
from gui.dialogs.overlay import GlobalAppFilter
from handlers.undo_manager import UndoManager

_APP = QApplication.instance() or QApplication([])


class _StubBtn:
    def __init__(self, status_id="bad"):
        self._status_id = status_id

    def property(self, name):
        return self._status_id if name == "status_id" else None


class _StubMarkerGroup:
    def __init__(self, status_id="bad"):
        self._btn = _StubBtn(status_id)

    def checkedButton(self):
        return self._btn


class _StubEngine:
    def __init__(self, prefs=None):
        self._prefs = prefs if prefs is not None else {}

    def load_preferences(self):
        return dict(self._prefs)


class _StubWaveform:
    def __init__(self, peaks=None):
        self.clear_pending_locks_calls = 0
        self.set_words_data_calls = 0
        self.last_words = None
        self._peaks = peaks
        self.playhead_time = None

    def clear_pending_locks(self):
        self.clear_pending_locks_calls += 1

    def set_words_data(self, words):
        self.set_words_data_calls += 1
        self.last_words = list(words)

    def set_playhead_time(self, t):
        self.playhead_time = t


class _StubAutosave:
    def __init__(self):
        self.calls = 0

    def schedule(self, _fn):
        self.calls += 1


class _StubMainWindow(QWidget):
    def __init__(self, prefs=None, marker_status="bad"):
        super().__init__()
        self.resize(900, 500)
        self._prefs = {
            "view_mode": "segmented",
            "timestamp_precise": False,
            "mouse_lmb_mode": "text",
            "editor_font_family": config.UI_FONT_NAME,
            "editor_font_size": 12,
            "editor_line_height": 7,
            "filler_words": ["um", "uh"],
            "auto_filler_enabled": True,
            "shortcuts": {"jump_to_word": "opt_ctrl_lmb"},
        }
        if prefs:
            self._prefs.update(prefs)
        self.engine = _StubEngine(self._prefs)
        self.marker_btn_group = _StubMarkerGroup(marker_status)
        self.waveform_timeline = _StubWaveform()
        self.autosave_manager = _StubAutosave()
        self.show_hidden_start = False
        self._is_live_transcribing = False
        self._current_chapter_idx = 0
        self.refresh_preview_calls = 0
        self.shortcut_sync_calls = 0
        self.jumped_times = []

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.resize(820, 420)
        self.text_canvas = TranscriptionCanvas(self, self.scroll_area)
        self.text_canvas.resize(800, 400)
        self.scroll_area.setWidget(self.text_canvas)
        self.undo_manager = UndoManager(self, self.text_canvas)
        self.search_overlay = SearchOverlayWidget(self.scroll_area, self)

    def txt(self, key, default=""):
        if default:
            return default
        return config.TRANS.get("en", {}).get(key, key)

    def _calculate_visual_layer(self, w):
        if w.get("manual_status") == "normal":
            w["status"] = "normal"
            w["selected"] = False
        elif w.get("manual_status") is not None:
            w["status"] = w["manual_status"]
            w["selected"] = True
        elif w.get("algo_status") in ("bad", "repeat", "typo", "inaudible"):
            w["status"] = w["algo_status"]
            w["selected"] = True
        else:
            w["status"] = None
            w["selected"] = False

    def is_color_cut(self, status):
        return status in ("bad", "repeat", "cut")

    def _refresh_cut_preview(self):
        self.refresh_preview_calls += 1
        preview = {}
        for w in self.text_canvas.words_data or []:
            if isinstance(w, dict) and w.get("type") != "silence" and self.is_color_cut(w.get("status")):
                if "id" in w:
                    preview[w["id"]] = "cut"
        self.text_canvas.set_cut_preview(preview)
        self.waveform_timeline.set_words_data(self.text_canvas.words_data)

    def _rebuild_segments_and_refresh_editor(self):
        self.text_canvas.recalculate_layout()
        self._refresh_cut_preview()
        self.text_canvas.update()

    def _update_shortcut_enabled_states(self):
        self.shortcut_sync_calls += 1

    def _build_autosave_payload(self):
        return {"ok": True}

    def _jump_playhead(self, t):
        self.jumped_times.append(t)


def _mouse_ev(etype, pos, btn=Qt.LeftButton, buttons=Qt.LeftButton, mods=Qt.NoModifier):
    pt = QPointF(pos)
    return QMouseEvent(etype, pt, pt, pt, btn, buttons, mods)


def _sample_words():
    return [
        {"id": 10, "text": "Hello", "start": 0.0, "end": 0.4, "is_segment_start": True, "meta_asr_version": 2},
        {"id": 15, "text": "[pause]", "type": "silence", "start": 0.4, "end": 0.8},
        {"id": 20, "text": "world,", "start": 0.8, "end": 1.2},
        {"id": 30, "text": "um", "start": 1.2, "end": 1.5, "is_filler": True, "algo_status": "bad", "status": "bad", "is_auto": True, "selected": True},
        {"id": 40, "text": "testing", "start": 1.5, "end": 2.1},
        {"id": 50, "text": "alpha", "start": 2.1, "end": 2.5},
        {"id": 60, "text": "alpha", "start": 2.5, "end": 2.9},
        {"id": 70, "text": "end.", "start": 2.9, "end": 3.4},
    ]


class TestPoint12ACanvasHelpers(unittest.TestCase):
    def test_format_timestamp_and_rtl(self):
        self.assertEqual(format_segment_timestamp(65.4, precise=False), "[01:05]")
        self.assertEqual(format_segment_timestamp(65.432, precise=True), "[01:05.432]")
        self.assertEqual(format_segment_timestamp(-5.0, precise=False), "[00:00]")
        self.assertTrue(detect_rtl_mode({"lang": "Arabic"}, []))
        self.assertTrue(detect_rtl_mode({"lang": "Auto"}, [{"meta_language": "he"}]))
        self.assertFalse(detect_rtl_mode({"lang": "Auto"}, [{"meta_language": "en"}]))

    def test_filter_visible_words_dedup_and_hidden_start(self):
        words = [
            {"id": 0, "text": "intro", "is_hidden_start": True, "is_segment_start": True},
            {"id": 1, "text": "start", "start": 1.0},
            {"id": 2, "text": "[gap]", "type": "silence"},
            {"id": 3, "text": "...", "is_inaudible": True},
            {"id": 4, "text": "...", "is_inaudible": True},
            {"id": 5, "text": "after"},
        ]
        vis = filter_visible_words(words, show_hidden_start=False, show_inaudible=True)
        self.assertEqual([w["id"] for w in vis], [1, 3, 5])
        self.assertTrue(vis[0].get("is_segment_start"))
        vis_no_inaud = filter_visible_words(words, show_hidden_start=True, show_inaudible=False)
        self.assertEqual([w["id"] for w in vis_no_inaud], [0, 1, 5])

    def test_merge_strikethrough_runs_ltr_rtl_and_color_isolation(self):
        # LTR adjacent merge
        ltr = merge_strikethrough_runs(
            [
                {"mid_y": 20, "left": 10, "right": 50, "color": "#8a8a8a"},
                {"mid_y": 21, "left": 56, "right": 100, "color": "#8a8a8a"},
                {"mid_y": 20, "left": 106, "right": 140, "color": "#222222"},
                {"mid_y": 20, "left": 146, "right": 190, "color": "#8a8a8a"},
            ],
            y_tol=3,
            max_gap=45,
        )
        self.assertEqual(len(ltr), 3)
        self.assertEqual((ltr[0]["start_x"], ltr[0]["end_x"]), (10, 100))
        self.assertEqual((ltr[1]["start_x"], ltr[1]["end_x"], ltr[1]["color"]), (106, 140, "#222222"))
        self.assertEqual((ltr[2]["start_x"], ltr[2]["end_x"]), (146, 190))

        # RTL right-to-left adjacent merge
        rtl = merge_strikethrough_runs(
            [
                {"mid_y": 30, "left": 250, "right": 300, "color": "#8a8a8a"},
                {"mid_y": 30, "left": 190, "right": 244, "color": "#8a8a8a"},
                {"mid_y": 30, "left": 120, "right": 182, "color": "#8a8a8a"},
            ],
            y_tol=3,
            max_gap=45,
        )
        self.assertEqual(len(rtl), 1)
        self.assertEqual((rtl[0]["start_x"], rtl[0]["end_x"]), (120, 300))

    def test_merge_strikethrough_runs_break_sentinel_ltr_and_rtl(self):
        # LTR: gap is only 15px (<= max_gap=45), sentinel MUST split into 2 runs
        for sep in (None, {"break": True}):
            ltr_split = merge_strikethrough_runs(
                [
                    {"mid_y": 20, "left": 10, "right": 50, "color": "#8a8a8a"},
                    sep,
                    {"mid_y": 20, "left": 65, "right": 120, "color": "#8a8a8a"},
                ],
                y_tol=3,
                max_gap=45,
            )
            self.assertEqual(len(ltr_split), 2)
            self.assertEqual((ltr_split[0]["start_x"], ltr_split[0]["end_x"]), (10, 50))
            self.assertEqual((ltr_split[1]["start_x"], ltr_split[1]["end_x"]), (65, 120))

            # RTL: gap is only 15px (<= max_gap=45), sentinel MUST split into 2 runs
            rtl_split = merge_strikethrough_runs(
                [
                    {"mid_y": 30, "left": 150, "right": 200, "color": "#8a8a8a"},
                    sep,
                    {"mid_y": 30, "left": 90, "right": 135, "color": "#8a8a8a"},
                ],
                y_tol=3,
                max_gap=45,
            )
            self.assertEqual(len(rtl_split), 2)
            self.assertEqual((rtl_split[0]["start_x"], rtl_split[0]["end_x"]), (150, 200))
            self.assertEqual((rtl_split[1]["start_x"], rtl_split[1]["end_x"]), (90, 135))

    def test_compute_split_timestamps_rms_valley_and_fallback(self):
        # Char fallback without RMS
        fb = compute_split_timestamps(["a", "abcd"], 1.0, 2.0)
        self.assertEqual(len(fb), 2)
        self.assertAlmostEqual(fb[0][0], 1.0, places=3)
        self.assertAlmostEqual(fb[1][1], 2.0, places=3)
        self.assertLess(fb[0][1] - fb[0][0], fb[1][1] - fb[1][0])

        # RMS valley snapping (100 pps over 2.0s; valley at 1.44s)
        rms = [0.8] * 200
        rms[144] = 0.01
        snapped = compute_split_timestamps(["hello", "world"], 1.0, 2.0, rms_arr=rms, pps=100.0)
        self.assertAlmostEqual(snapped[0][1], 1.44, places=2)
        self.assertEqual(snapped[0][1], snapped[1][0])

    def test_find_search_matches_and_indexing_helpers(self):
        words = [
            {"id": 100, "text": "Hello,"},
            {"id": 105, "text": "[gap]", "type": "silence"},
            {"id": 110, "text": "world!"},
            {"id": 120, "text": "Hidden", "_hidden": True},
            {"id": 130, "text": "hello"},
            {"id": 140, "text": "wor..."},
        ]
        m = find_search_matches(words, "hello wor")
        self.assertEqual(m, [[0, 2], [4, 5]])
        self.assertEqual(words[0]["_search_clean"], "hello")
        self.assertEqual(words[0]["_search_raw"], "hello,")
        # Special-char fallback
        self.assertEqual(find_search_matches(words, "..."), [[5]])

        # Non-contiguous ID resolution & inaudible run collection
        inaud_words = [
            {"id": 500, "text": "a"},
            {"id": 510, "text": "...", "is_inaudible": True},
            {"id": 511, "text": "[pause]", "type": "silence"},
            {"id": 520, "text": "...", "type": "inaudible"},
            {"id": 530, "text": "b"},
        ]
        idx = resolve_word_list_index(inaud_words, {"id": 510, "text": "..."})
        self.assertEqual(idx, 1)
        self.assertEqual(collect_inaudible_run_indices(inaud_words, idx), [1, 2, 3])
        self.assertEqual(collect_inaudible_run_indices(inaud_words, 0), [0])


class TestPoint12ALiveCanvasSearchUndo(unittest.TestCase):
    def setUp(self):
        self._old_scale = config.SCALE_FACTOR
        config.SCALE_FACTOR = 1.0

    def tearDown(self):
        config.SCALE_FACTOR = self._old_scale

    def test_empty_canvas_fills_opaque_background_and_rtl_sbs_layouts(self):
        mw = _StubMainWindow()
        canvas = mw.text_canvas
        canvas.load_data([])
        pix = canvas.grab()
        img = pix.toImage()
        expected = QColor(config.BG_COLOR)
        self.assertEqual(img.pixelColor(10, 10).rgb(), expected.rgb())
        self.assertEqual(img.pixelColor(canvas.width() // 2, canvas.height() // 2).rgb(), expected.rgb())

        # Continuous vs segmented vs RTL layout
        words = _sample_words()
        canvas.load_data(words)
        self.assertIn("_ts_rect", canvas._cached_visible_words[0])
        mw._prefs["view_mode"] = "continuous"
        canvas.invalidate_font_cache()
        canvas._calculate_layout()
        self.assertNotIn("_ts_rect", canvas._cached_visible_words[0])

        mw._prefs["view_mode"] = "segmented"
        mw._prefs["lang"] = "Arabic"
        canvas.invalidate_font_cache()
        canvas._calculate_layout()
        vis = canvas._cached_visible_words
        self.assertGreater(vis[0]["_rect"].left(), vis[1]["_rect"].left())
        # RTL strikethrough painting executes cleanly
        canvas.set_cut_preview({10: "cut", 20: "cut", 30: "cut"})
        self.assertFalse(canvas.grab().isNull())

        # Side-by-Side layout
        mw._prefs["lang"] = "Auto"
        canvas.is_sbs_mode = True
        canvas.sbs_rows = [
            {
                "script_text": "Hello world [CUE]",
                "script_kind": "ok",
                "transcript_tokens": [{"start": 0.0, "original_word": words[0]}, {"start": 0.8, "original_word": words[2]}],
            }
        ]
        canvas.invalidate_font_cache()
        canvas._calculate_layout()
        self.assertTrue(any(w.get("is_script_word") for w in canvas._cached_visible_words))
        self.assertFalse(canvas.grab().isNull())
        mw.close()

    def test_strikethrough_does_not_cross_short_kept_word_ltr_and_rtl(self):
        bg_rgb = QColor(config.BG_COLOR).rgb()
        strike_rgbs = {QColor("#8a8a8a").rgb(), QColor("#5a5a5a").rgb()}

        cases = [
            ("LTR", "Auto", ["Wait", "i", "second"]),
            ("RTL", "Arabic", ["\u0635\u062f\u064a\u0642\u064a", "\u0627", "\u0623\u0647\u0644\u0627"]),
        ]
        for label, lang, tokens in cases:
            with self.subTest(direction=label):
                mw = _StubMainWindow(prefs={"lang": lang, "view_mode": "continuous", "editor_font_size": 6})
                canvas = mw.text_canvas
                canvas.resize(800, 200)
                words = [
                    {"id": 1, "text": tokens[0], "start": 0.0, "end": 0.4},
                    {"id": 2, "text": tokens[1], "start": 0.4, "end": 0.6},
                    {"id": 3, "text": tokens[2], "start": 0.6, "end": 1.0},
                ]
                canvas.load_data(words)
                canvas.set_cut_preview({1: "cut", 3: "cut"})
                img = canvas.grab().toImage()

                r0, r1, r2 = words[0]["_rect"], words[1]["_rect"], words[2]["_rect"]
                mid_y = int(r1.center().y()) + 1
                if label == "LTR":
                    gap_left_x = (r0.right() + r1.left()) // 2
                    gap_right_x = (r1.right() + r2.left()) // 2
                    outer_gap = r2.left() - r0.right()
                else:
                    gap_left_x = (r2.right() + r1.left()) // 2
                    gap_right_x = (r1.right() + r0.left()) // 2
                    outer_gap = r0.left() - r2.right()

                self.assertLessEqual(outer_gap, config.S(45), f"{label} outer gap should exercise merge_strikethrough_runs")
                for gx in (gap_left_x, gap_right_x):
                    for sy in (mid_y - 1, mid_y, mid_y + 1):
                        px = img.pixelColor(gx, sy).rgb()
                        self.assertNotIn(px, strike_rgbs, f"{label} strikethrough bled into gap at ({gx}, {sy})")
                        self.assertEqual(px, bg_rgb, f"{label} gap pixel at ({gx}, {sy}) did not match BG_COLOR")
                mw.close()

    def test_streaming_scaled_margins_parity_at_200_percent(self):
        config.SCALE_FACTOR = 2.0
        mw = _StubMainWindow()
        canvas = mw.text_canvas
        canvas.resize(1200, 600)
        canvas.prepare_for_streaming()
        stream_words = [
            {"id": 0, "text": "One", "start": 0.0, "end": 0.3, "is_segment_start": True, "manual_status": "bad", "status": "bad", "overlay_suppressed": True},
            {"id": 1, "text": "Two", "start": 0.3, "end": 0.6},
        ]
        canvas.load_streamed_words(stream_words)
        stream_ts_x = canvas.words_data[0]["_ts_rect"].x()
        stream_ts_y = canvas.words_data[0]["_ts_rect"].y()
        self.assertEqual(stream_ts_x, config.S(20))
        self.assertEqual(stream_ts_y, config.S(20))
        canvas.finalize_streaming()
        self.assertEqual(canvas.words_data[0]["_ts_rect"].x(), stream_ts_x)
        self.assertEqual(canvas.words_data[0]["_ts_rect"].y(), stream_ts_y)

        # Manual mark preserved on merge_manual_marks_into_words
        final_words = [
            {"id": 0, "text": "One", "start": 0.0, "end": 0.3, "status": None, "manual_status": None},
            {"id": 1, "text": "Two", "start": 0.3, "end": 0.6, "status": None},
        ]
        self.assertEqual(merge_manual_marks_into_words(stream_words, final_words), 1)
        self.assertEqual(final_words[0]["manual_status"], "bad")
        mw.close()

    def test_selection_modes_rmb_dblclick_escape_and_offscreen_ctrl_jump(self):
        mw = _StubMainWindow(marker_status="bad")
        canvas = mw.text_canvas
        words = _sample_words()
        canvas.load_data(words)

        # 1. Text drag across silence token with non-contiguous IDs skips silence and pushes 1 Undo
        w0 = words[0]
        w2 = words[2]
        canvas.mousePressEvent(_mouse_ev(QEvent.MouseButtonPress, w0["_rect"].center()))
        canvas.mouseMoveEvent(_mouse_ev(QEvent.MouseEvent.MouseMove if hasattr(QEvent, "MouseEvent") else QEvent.MouseMove, w2["_rect"].center(), Qt.NoButton, Qt.LeftButton))
        canvas.mouseReleaseEvent(_mouse_ev(QEvent.MouseButtonRelease, w2["_rect"].center()))
        self.assertEqual(len(mw.undo_manager.undo_stack), 1)
        self.assertIsNone(words[1].get("manual_status"))
        self.assertEqual(words[0].get("manual_status"), "bad")
        self.assertEqual(words[2].get("manual_status"), "bad")

        # 2. Escape cancels active text drag without pushing undo
        canvas.mousePressEvent(_mouse_ev(QEvent.MouseButtonPress, words[4]["_rect"].center()))
        self.assertTrue(canvas._is_text_selecting)
        canvas.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertFalse(canvas._is_text_selecting)
        self.assertEqual(len(mw.undo_manager.undo_stack), 1)

        # 3. Box selection marquee drag + Escape cancel + single click
        mw._prefs["mouse_lmb_mode"] = "box"
        canvas.mousePressEvent(_mouse_ev(QEvent.MouseButtonPress, words[4]["_rect"].center()))
        canvas.mouseMoveEvent(_mouse_ev(QEvent.MouseMove, words[5]["_rect"].center(), Qt.NoButton, Qt.LeftButton))
        self.assertTrue(canvas._is_box_selecting)
        canvas.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertFalse(canvas._is_box_selecting)
        self.assertEqual(len(mw.undo_manager.undo_stack), 1)

        canvas.mousePressEvent(_mouse_ev(QEvent.MouseButtonPress, words[4]["_rect"].center()))
        canvas.mouseReleaseEvent(_mouse_ev(QEvent.MouseButtonRelease, words[4]["_rect"].center()))
        self.assertEqual(words[4].get("manual_status"), "bad")
        self.assertEqual(len(mw.undo_manager.undo_stack), 2)

        # 4. Brush mode single Undo step
        mw._prefs["mouse_lmb_mode"] = "brush"
        canvas.mousePressEvent(_mouse_ev(QEvent.MouseButtonPress, words[5]["_rect"].center()))
        canvas.mouseMoveEvent(_mouse_ev(QEvent.MouseMove, words[6]["_rect"].center(), Qt.NoButton, Qt.LeftButton))
        canvas.mouseReleaseEvent(_mouse_ev(QEvent.MouseButtonRelease, words[6]["_rect"].center()))
        self.assertEqual(words[5].get("manual_status"), "bad")
        self.assertEqual(words[6].get("manual_status"), "bad")
        self.assertEqual(len(mw.undo_manager.undo_stack), 3)

        # 5. LMB double-click does NOT open inline editor
        canvas.mouseDoubleClickEvent(_mouse_ev(QEvent.MouseButtonDblClick, words[0]["_rect"].center()))
        self.assertIsNone(canvas._inline_editor)

        # 6. Pure RMB calls context menu directly without starting selection
        menu_opened = []
        canvas._open_word_context_menu = lambda w, gp: menu_opened.append(w["id"])
        canvas.mousePressEvent(_mouse_ev(QEvent.MouseButtonPress, words[0]["_rect"].center(), Qt.RightButton, Qt.RightButton))
        self.assertEqual(menu_opened, [10])
        self.assertFalse(canvas._is_text_selecting)
        self.assertFalse(canvas._is_box_selecting)

        # 7. Offscreen Ctrl+Click jump_to_word uses event.modifiers()
        canvas.mousePressEvent(_mouse_ev(QEvent.MouseButtonPress, words[4]["_rect"].center(), Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier))
        _APP.processEvents()
        self.assertEqual(len(mw.jumped_times), 1)
        self.assertAlmostEqual(mw.jumped_times[0], 1.5, places=2)
        mw.close()

    def test_inline_edit_clamp_cancel_streaming_lock_split_and_delete(self):
        for scale in (0.75, 1.0, 1.5, 2.0):
            config.SCALE_FACTOR = scale
            mw = _StubMainWindow()
            canvas = mw.text_canvas
            canvas.resize(500, 160)
            words = [{"id": 0, "text": "BottomWord", "start": 0.0, "end": 0.5}]
            canvas.load_data(words)
            # Push word rect down to very bottom edge of canvas
            words[0]["_rect"].moveBottom(canvas.height() - 2)
            ed = canvas.open_inline_word_editor(words[0])
            self.assertIsInstance(ed, _InlineWordEdit)
            self.assertLessEqual(canvas._inline_container.geometry().bottom(), canvas.height())
            canvas._close_inline_editor(commit=False)
            mw.close()

        config.SCALE_FACTOR = 1.0
        mw = _StubMainWindow()
        canvas = mw.text_canvas
        words = _sample_words()
        canvas.load_data(words)

        # Escape cancel with GlobalAppFilter installed
        class _DummyTip:
            def hide(self):
                pass
        gfilter = GlobalAppFilter(_DummyTip())
        _APP.installEventFilter(gfilter)
        try:
            ed = canvas.open_inline_word_editor(words[0])
            ed.setText("Changed")
            ed.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
            self.assertIsNone(canvas._inline_editor)
            self.assertEqual(words[0]["text"], "Hello")
            self.assertGreater(canvas._suppress_canvas_mouse_until, time.monotonic() - 0.05)
        finally:
            _APP.removeEventFilter(gfilter)

        # Streaming lock blocks open, apply, and delete
        mw._is_live_transcribing = True
        self.assertIsNone(canvas.open_inline_word_editor(words[0]))
        self.assertFalse(canvas.apply_word_edit_or_split(words[0], "Nope"))
        self.assertFalse(canvas.delete_word_from_transcript(words[0]))
        mw._is_live_transcribing = False

        # Filler re-evaluation on inline edit ('um' -> 'dom')
        filler_w = words[3]
        self.assertTrue(filler_w["is_filler"])
        self.assertTrue(canvas.apply_word_edit_or_split(filler_w, "dom"))
        self.assertFalse(filler_w["is_filler"])
        self.assertNotEqual(filler_w.get("status"), "bad")

        # Split Word 0 preserves meta_*
        self.assertTrue(canvas.apply_word_edit_or_split(words[0], "Hel lo"))
        self.assertEqual(canvas.words_data[0]["text"], "Hel")
        self.assertEqual(canvas.words_data[1]["text"], "lo")
        self.assertEqual(canvas.words_data[0].get("meta_asr_version"), 2)

        # Delete Word 0 preserves meta_* and stitches start backward
        old_next_start = canvas.words_data[1]["start"]
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[0]))
        self.assertEqual(canvas.words_data[0]["text"], "lo")
        self.assertEqual(canvas.words_data[0].get("meta_asr_version"), 2)
        self.assertTrue(canvas.words_data[0].get("manual_edited_start"))
        self.assertLessEqual(canvas.words_data[0]["start"], old_next_start)
        mw.close()

    def test_search_overlay_debounce_focus_enter_and_undo_roundtrip(self):
        mw = _StubMainWindow()
        canvas = mw.text_canvas
        so = mw.search_overlay
        words = _sample_words()
        canvas.load_data(words)

        # No idle QGraphicsOpacityEffect
        self.assertIsNone(so.graphicsEffect())
        self.assertEqual(len(so.findChildren(QGraphicsOpacityEffect)), 0)

        # Immediate focus + shortcut sync on open_search()
        prev_sync = mw.shortcut_sync_calls
        so.open_search()
        self.assertTrue(so.property("expanded"))
        self.assertGreater(mw.shortcut_sync_calls, prev_sync)

        # Rapid open/close/open keeps scroll_area visible
        so.close_search()
        so.open_search()
        self.assertTrue(so.property("expanded"))
        self.assertFalse(so.scroll_area.isHidden())

        # Enter flush on pending debounce lands on 1/2 (NOT 2/2!), second Enter -> 2/2
        so.search_input.setText("alpha")
        self.assertTrue(so.search_timer.isActive())
        so._on_enter_pressed()
        self.assertFalse(so.search_timer.isActive())
        self.assertEqual(len(so.matches), 2)
        self.assertEqual(so.current_index, 0)
        self.assertEqual(so.counter_label.text(), "1/2")
        so._on_enter_pressed()
        self.assertEqual(so.current_index, 1)
        self.assertEqual(so.counter_label.text(), "2/2")

        # Bounds safety after deleting words & refresh_after_data_change
        canvas.words_data = canvas.words_data[:2]
        so._apply_active_highlight()  # must not raise IndexError
        so.refresh_after_data_change()
        self.assertEqual(len(so.matches), 0)

        # Reload words and verify full Undo/Redo roundtrip
        canvas.load_data(_sample_words())
        um = mw.undo_manager
        um.clear()

        # Paint Undo/Redo triggers _refresh_cut_preview
        prev_ref = mw.refresh_preview_calls
        w0 = canvas.words_data[0]
        um.push({"type": "paint", "changes": {w0["id"]: {"status": None, "manual_status": None, "overlay_suppressed": False}}})
        w0["manual_status"] = "bad"
        w0["status"] = "bad"
        um.undo()
        self.assertIsNone(w0["manual_status"])
        self.assertGreater(mw.refresh_preview_calls, prev_ref)
        um.redo()
        self.assertEqual(w0["manual_status"], "bad")

        # Timing Undo/Redo triggers _refresh_cut_preview
        prev_ref = mw.refresh_preview_calls
        um.push({"type": "timing", "changes": {w0["id"]: {"start": 0.0, "end": 0.4}}})
        w0["end"] = 0.6
        um.undo()
        self.assertAlmostEqual(w0["end"], 0.4, places=3)
        self.assertGreater(mw.refresh_preview_calls, prev_ref)
        um.redo()
        self.assertAlmostEqual(w0["end"], 0.6, places=3)

        # Snapshot Undo closes open inline editor, clears _located_word_id, refreshes search
        so.search_input.setText("alpha")
        so._perform_search()
        self.assertEqual(len(so.matches), 2)
        canvas._located_word_id = 50
        canvas.open_inline_word_editor(w0)
        self.assertIsNotNone(canvas._inline_editor)
        snap_before = [dict(x) for x in canvas.words_data if x.get("id") != 60]
        um.push({"type": "snapshot", "changes": True, "words_data": snap_before, "manual_edits": {}})
        um.undo()
        self.assertIsNone(canvas._inline_editor)
        self.assertIsNone(canvas._located_word_id)
        self.assertEqual(len(so.matches), 1)

        # Silence overrides Undo/Redo
        um.push({"type": "silence_overrides", "overrides": [{"s": 1.0, "e": 2.0}], "changes": True})
        um.undo()
        self.assertEqual(canvas.words_data[0].get("meta_silence_overrides"), [{"s": 1.0, "e": 2.0}])
        um.redo()
        self.assertNotIn("meta_silence_overrides", canvas.words_data[0])

        # max_size = 50 cap & clear()
        um.clear()
        for i in range(60):
            um.push({"type": "paint", "changes": {10: {"status": None}}})
        self.assertEqual(len(um.undo_stack), 50)
        um.clear()
        self.assertEqual(len(um.undo_stack), 0)

        # Escape closes search and restores focus to canvas
        so.open_search()
        so.eventFilter(so.search_input, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertFalse(so.property("expanded"))
        mw.close()

    def test_search_overlay_shift_enter_pending_and_non_dict_safety(self):
        mw = _StubMainWindow()
        canvas = mw.text_canvas
        so = mw.search_overlay
        words = ["non_dict_entry", None] + _sample_words()
        canvas.words_data = words
        so.open_search()

        # Shift+Enter during pending debounce lands symmetrically on 1/2 (index 0)
        with patch("gui.components.search_overlay.QGuiApplication.keyboardModifiers", return_value=Qt.ShiftModifier):
            so.search_input.setText("alpha")
            self.assertTrue(so.search_timer.isActive())
            so._on_enter_pressed()
            self.assertFalse(so.search_timer.isActive())
            self.assertEqual(len(so.matches), 2)
            self.assertEqual(so.current_index, 0)
            self.assertEqual(so.counter_label.text(), "1/2")
            # Second Shift+Enter (no longer pending) wraps to prev match (2/2)
            so._on_enter_pressed()
            self.assertEqual(so.current_index, 1)
            self.assertEqual(so.counter_label.text(), "2/2")

        # Non-dict elements in words_data must not crash refresh or close
        so.refresh_after_data_change()
        so.close_search()
        self.assertFalse(so.property("expanded"))
        mw.close()

    def test_marker_dialog_blocked_prefill_and_empty_focus(self):
        parent = QWidget()
        dlg = MarkerDialog(parent, "en", "btn_add_marker", prefill_name="", prefill_color="Green")
        # Blocked color "Green" falls back to txt_select instead of unmapped "Green"
        expected_select = config.TRANS["en"]["txt_select"]
        self.assertEqual(dlg._color_combo.currentText(), expected_select)
        # Empty name refuses accept and keeps dialog open
        dlg._on_ok()
        self.assertEqual(dlg.result_name, "")
        self.assertEqual(dlg.result(), 0)
        dlg.close()
        parent.close()

    def test_structural_guards_facade_size_headers_and_no_long_dashes(self):
        facade = _SRC / "gui" / "components" / "transcription_canvas.py"
        facade_lines = facade.read_text(encoding="utf-8").splitlines()
        self.assertLess(len(facade_lines), 400)

        canvas_dir = _SRC / "gui" / "components" / "canvas"
        expected_files = [
            "__init__.py",
            "helpers.py",
            "layout.py",
            "painter.py",
            "inline_edit.py",
            "interaction.py",
        ]
        for fname in expected_files:
            fpath = canvas_dir / fname
            self.assertTrue(fpath.is_file(), f"Missing {fpath}")
            txt = fpath.read_text(encoding="utf-8")
            self.assertIn("#Copyright (c) 2026 Szymon Wolarz", txt)
            self.assertNotIn("\u2014", txt)
            self.assertNotIn("\u2013", txt)

        for mod in (
            facade,
            _SRC / "handlers" / "undo_manager.py",
            _SRC / "gui" / "components" / "search_overlay.py",
            _SRC / "gui" / "dialogs" / "marker_dialog.py",
        ):
            txt = mod.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", txt, f"Found em-dash in {mod}")
            self.assertNotIn("\u2013", txt, f"Found en-dash in {mod}")


if __name__ == "__main__":
    unittest.main()
