#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Tests for Stage 3 (interactive waveform boundaries & padlocks) and Stage 4 (inline word edit, split, (...) expand, RMB context menu)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import Qt, QPoint, QRect  # noqa: E402
from PySide6.QtGui import QMouseEvent, QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMainWindow  # noqa: E402

import algorithms  # noqa: E402
from engine.audio_engine import AudioEngine  # noqa: E402
from engine.waveform import WaveformPeaks  # noqa: E402
from gui.components.transcription_canvas import TranscriptionCanvas  # noqa: E402
from gui.components.waveform_timeline import WaveformTimelineWidget  # noqa: E402
from gui.utils import get_vector_pixmap  # noqa: E402
from handlers.undo_manager import UndoManager  # noqa: E402
from osdoc import OSDoctor  # noqa: E402


class _FakeMainWindow(QMainWindow):
    """Lightweight MainWindow harness for canvas + waveform + undo integration tests."""

    def __init__(self, prefs=None):
        super().__init__()
        self.engine = AudioEngine(OSDoctor(), None)
        self._prefs = prefs or {
            "view_mode": "segmented",
            "lang": "en",
            "mouse_lmb_mode": "text",
            "mouse_rmb_mode": "box",
            "silence_cut": True,
            "silence_mark": False,
            "show_inaudible": True,
            "mark_inaudible": False,
            "show_typos": True,
            "auto_cut_colors": ["violet"],
            "offset": 0.0,
            "show_word_bounds": True,
            "shortcuts": {"jump_to_word": "opt_ctrl_rmb"},
        }
        self.engine.load_preferences = lambda: dict(self._prefs)
        self.resize(980, 520)

        self.segments_data = []
        self._chapters = []
        self._current_chapter_idx = 0
        self._is_live_transcribing = False
        self.show_hidden_start = True

        self.waveform_timeline = WaveformTimelineWidget(parent=self, main_window=self)
        self.text_canvas = TranscriptionCanvas(main_window=self, parent=self)
        self.undo_manager = UndoManager(self, self.text_canvas)

        class _DummyBtn:
            def __init__(self, sid):
                self._sid = sid

            def property(self, name):
                return self._sid if name == "status_id" else None

        class _DummyGroup:
            def __init__(self):
                self._btn = _DummyBtn("bad")

            def checkedButton(self):
                return self._btn

        class _DummyToggle:
            def __init__(self, val=True):
                self._val = val

            def isChecked(self):
                return self._val

        self.marker_btn_group = _DummyGroup()
        self.tgl_silence_cut = _DummyToggle(True)
        self.tgl_silence_mark = _DummyToggle(False)
        self.tgl_show_inaudible = _DummyToggle(True)
        self.tgl_mark_inaudible = _DummyToggle(False)
        self.tgl_show_typos = _DummyToggle(True)
        self.color_cut_buttons = {"Violet": _DummyToggle(True)}

        self.autosave_scheduled = 0

        class _DummyAutosave:
            def __init__(self, outer):
                self._outer = outer

            def schedule(self, _fn):
                self._outer.autosave_scheduled += 1

        self.autosave_manager = _DummyAutosave(self)
        self.jump_calls = []

    def txt(self, key, default=""):
        mapping = {
            "ctx_edit_word": "Edit word",
            "ctx_expand_inaudible": "Transcribe (...)",
            "ctx_split_word": "Split word (add space)",
            "ctx_jump_to_waveform": "Jump to waveform",
            "ctx_delete_word": "Hide from text (keeps audio)",
            "ctx_section_text_correction": "TEXT CORRECTION (AUDIO UNCHANGED)",
            "ctx_show_in_transcript": "Show '{word}' in transcript",
            "ctx_lock_boundary": "Lock boundary",
            "ctx_unlock_boundary": "Unlock boundary",
            "ctx_reset_word_timing": "Reset boundary to BadWords default",
            "ctx_zoom_fit": "Zoom to fit (Shift+Z)",
            "ph_inline_word_edit": "Type word(s)...",
            "tt_word_bound_drag": "Drag horizontally to adjust word boundary (hold Alt to disable snap, RMB for options)",
            "tt_word_bound_locked": "Locked boundary (click padlock to unlock; RMB for options)",
            "tt_word_bound_grace": "Auto-locking in 3s (click padlock to lock now)",
            "tt_word_end_drag": "End of '{word}' ({time}) - Drag to adjust (hold Alt to disable snap)",
            "msg_keep_centered": "Keep centered",
        }
        return mapping.get(key, default or key)

    def _calculate_visual_layer(self, word_obj: dict) -> str:
        base = word_obj.get("manual_status")
        if base is None:
            if word_obj.get("_is_hallucination") or word_obj.get("is_bad"):
                base = "bad"
            elif word_obj.get("algo_status") == "repeat":
                base = "repeat"
            else:
                base = "normal"
        overlay = None
        if not word_obj.get("overlay_suppressed", False):
            if word_obj.get("algo_status") == "typo":
                overlay = "typo"
            elif word_obj.get("is_inaudible") or word_obj.get("type") == "inaudible":
                overlay = "inaudible"
        final = overlay if overlay is not None else base
        word_obj["status"] = final
        word_obj["selected"] = final in ("bad", "inaudible", "typo", "repeat")
        return final

    def is_color_cut(self, status):
        return status in ("bad", "violet")

    def _jump_playhead(self, ts):
        self.jump_calls.append(ts)

    def _build_autosave_payload(self):
        return {"words_data": self.text_canvas.words_data}, {}

    def _get_clean_words_data(self):
        return [{k: v for k, v in w.items() if not k.startswith("_")} for w in self.text_canvas.words_data]

    def _rebuild_segments_and_refresh_editor(self):
        words = self.text_canvas.words_data or []
        segs = []
        cur = []
        for i, w in enumerate(words):
            w["id"] = i
            if w.get("is_segment_start") and cur:
                segs.append(cur)
                cur = []
            cur.append(w)
        if cur:
            segs.append(cur)
        self.segments_data = segs
        self.text_canvas.recalculate_layout()
        self.text_canvas.update()
        self.waveform_timeline.set_words_data(words)


class TestWaveformAndWordEditing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_sample_words(self):
        return [
            {
                "id": 0, "text": "Hello", "word": "Hello",
                "start": 1.000, "end": 1.400, "anchor_start": 1.000,
                "type": "word", "status": "normal", "algo_status": "normal",
                "is_segment_start": True, "seg_start": 1.0, "seg_end": 4.2,
                "meta_asr_version": 2,
            },
            {
                "id": 1, "text": "badwords", "word": "badwords",
                "start": 1.400, "end": 2.100, "anchor_start": 1.400,
                "type": "word", "status": "normal", "algo_status": "normal",
                "is_segment_start": False, "seg_start": 1.0, "seg_end": 4.2,
            },
            {
                "id": 2, "text": "(...)", "word": "",
                "start": 2.900, "end": 3.200, "anchor_start": 2.900,
                "type": "inaudible", "is_inaudible": True, "status": "inaudible", "algo_status": "inaudible",
                "is_segment_start": False, "seg_start": 1.0, "seg_end": 4.2,
            },
            {
                "id": 3, "text": "(...)", "word": "",
                "start": 3.200, "end": 3.600, "anchor_start": 3.200,
                "type": "inaudible", "is_inaudible": True, "status": "inaudible", "algo_status": "inaudible",
                "is_segment_start": False, "seg_start": 1.0, "seg_end": 4.2,
            },
            {
                "id": 4, "text": "cut!", "word": "cut!",
                "start": 3.600, "end": 4.200, "anchor_start": 3.600,
                "type": "word", "status": "normal", "algo_status": "normal",
                "is_segment_start": False, "seg_start": 1.0, "seg_end": 4.2,
            },
        ]

    def _make_peaks_with_valley(self, dur=6.0, pps=400, valley_s=1.72):
        n = int(dur * pps)
        rms = np.full(n, 0.55, dtype=np.float32)
        env = np.full(n, 0.65, dtype=np.float32)
        # Put a strong consonant/inter-word valley at valley_s between 1.40 and 2.10
        vi = int(valley_s * pps)
        rms[max(0, vi - 10) : min(n, vi + 10)] = 0.03
        env[max(0, vi - 10) : min(n, vi + 10)] = 0.04
        return WaveformPeaks(peaks_min=-env, peaks_max=env, peaks_rms=rms, duration=dur, points_per_second=pps)

    def test_vector_padlock_icons_render(self):
        pm_closed = get_vector_pixmap("lock_closed", size=14, color="#f5b041")
        pm_open = get_vector_pixmap("lock_open", size=14, color="#f5b041")
        self.assertFalse(pm_closed.isNull())
        self.assertFalse(pm_open.isNull())

    def test_boundary_drag_clamping_auto_lock_and_unlock(self):
        mw = _FakeMainWindow()
        words = self._make_sample_words()
        peaks = self._make_peaks_with_valley()
        mw.waveform_timeline.resize(900, 140)
        mw.waveform_timeline.set_waveform_data(peaks, clip_name="Boundary Test")
        mw.text_canvas.words_data = words
        mw._rebuild_segments_and_refresh_editor()
        mw.waveform_timeline.set_zoom(2.0, center_time=2.5)

        handles = mw.waveform_timeline.get_word_boundary_handles()
        seam = next(h for h in handles if h["id"] == "1:start")
        self.assertEqual(seam["kind"], "seam")

        # Try dragging far left past min_t (words[0].start + 20 ms = 1.020)
        mw.waveform_timeline.drag_boundary_to_time("1:start", 0.50)
        self.assertAlmostEqual(words[0]["end"], 1.020, places=4)
        self.assertAlmostEqual(words[1]["start"], 1.020, places=4)
        self.assertAlmostEqual(words[1]["anchor_start"], 1.020, places=4)

        # 1A: NO automatic 3s lock - boundary is marked manually edited and stays freely draggable!
        self.assertTrue(words[1].get("manual_time_edited"))
        self.assertFalse(words[1].get("manual_locked_start", False))
        self.assertFalse(mw.waveform_timeline._auto_lock_timer.isActive())
        edited_h = next(h for h in mw.waveform_timeline.get_word_boundary_handles() if h["id"] == "1:start")
        self.assertTrue(edited_h["is_edited"])
        self.assertFalse(edited_h["is_locked"])
        self.assertFalse(edited_h["is_grace"])

        # Explicit optional lock via RMB -> Lock boundary
        self.assertTrue(mw.waveform_timeline.toggle_lock_handle("1:start"))
        self.assertTrue(words[1].get("manual_locked_start"))
        self.assertTrue(words[0].get("manual_locked_end"))
        locked_h = next(h for h in mw.waveform_timeline.get_word_boundary_handles() if h["id"] == "1:start")
        self.assertTrue(locked_h["is_locked"])

        # Hard-lock protection: manually locked boundary CANNOT be moved by user until unlocked!
        self.assertFalse(mw.waveform_timeline.drag_boundary_to_time("1:start", 1.80))
        self.assertAlmostEqual(words[1]["start"], 1.020, places=4)

        # 1A WYSIWYG: Zero separate trailing/pause 'end' handles exist
        all_handles = mw.waveform_timeline.get_word_boundary_handles()
        self.assertFalse(any(h["kind"] == "end" for h in all_handles))

        # Click padlock on 1:start to unlock it (keeps manual_time_edited=True since timestamp was shifted!)
        self.assertTrue(mw.waveform_timeline.click_padlock("1:start"))
        self.assertFalse(words[1].get("manual_locked_start", False))
        self.assertFalse(words[0].get("manual_locked_end", False))
        self.assertTrue(words[1].get("manual_time_edited"))

        # Now unlocked -> can drag freely again!
        self.assertTrue(mw.waveform_timeline.drag_boundary_to_time("1:start", 1.350))
        self.assertAlmostEqual(words[1]["start"], 1.350, places=4)
        mw.undo_manager.undo()
        self.assertAlmostEqual(words[1]["start"], 1.020, places=4)

        # Undo unlock restores locked state cleanly
        mw.undo_manager.undo()
        self.assertTrue(words[1].get("manual_locked_start"))

    def test_lock_immunity_across_silence_cuts_algorithms_and_bws_roundtrip(self):
        eng = AudioEngine(OSDoctor(), None)
        words = [
            {
                "id": 0, "text": "one", "start": 1.000, "end": 1.500, "anchor_start": 1.000,
                "status": "normal", "algo_status": "normal",
                "manual_locked_start": True, "manual_time_edited": True, "meta_asr_version": 1,
                "_raw_silence": [{"s": 0.90, "e": 1.35}],
            },
            {
                "id": 1, "text": "two", "start": 1.500, "end": 2.000, "anchor_start": 1.500,
                "status": "bad", "algo_status": "bad",
                "manual_locked_start": True, "manual_time_edited": True,
            },
        ]
        prefs = {
            "silence_cut": True, "silence_mark": False,
            "panel_silence_min_dur": 0.10, "silence_min_dur": 0.10,
            "auto_cut_colors": ["violet"], "offset": 0.133,
        }
        surv, cuts = eng.calculate_timeline_structure_with_cuts(words, 24.0, prefs)
        # Locked word must keep exact start (1.000 / 1.500), ignoring +133ms offset and carving out silence
        self.assertAlmostEqual(words[0]["anchor_start"], 1.000, places=4)
        self.assertAlmostEqual(words[1]["anchor_start"], 1.500, places=4)
        for c in cuts:
            if c["cut_type"] == "silence_cut":
                self.assertLessEqual(c["end_s"], 1.05)

        # Algorithms digit-sanitize + CompareEngine must never absorb or merge locked/text-edited words
        comp = algorithms.CompareEngine(
            "2026 test",
            [
                {"text": "20", "start": 0.0, "end": 0.3, "manual_locked_end": True, "status": "normal", "algo_status": "normal"},
                {"text": "26", "start": 0.3, "end": 0.6, "manual_locked_start": True, "status": "normal", "algo_status": "normal"},
            ],
        )
        comp._sanitize_numbers()
        self.assertEqual(len(comp.words_data), 2)

        out = algorithms.compare_script_to_transcript(
            "bad words test",
            [{"text": "badwords", "start": 0.0, "end": 0.4, "manual_text_edited": True}, {"text": "test", "start": 0.4, "end": 0.8}],
        )
        self.assertTrue(out[0].get("manual_text_edited"))
        self.assertEqual(out[0]["text"], "badwords")

        # .bws / save_project_state 4-decimal roundtrip
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "roundtrip.json")
            eng.save_project_state(p, {"words_data": [
                {"id": 0, "text": "exact", "start": 1.2346, "end": 1.7891, "anchor_start": 1.2346, "manual_locked_start": True, "manual_text_edited": True}
            ]})
            loaded, _ = eng.load_project_state(p)
            lw = loaded["words_data"][0]
            self.assertAlmostEqual(lw["start"], 1.2346, places=4)
            self.assertTrue(lw["manual_locked_start"])
            self.assertTrue(lw["manual_text_edited"])

    def test_inline_word_edit_rms_split_inaudible_expand_and_snapshot_undo(self):
        mw = _FakeMainWindow()
        words = self._make_sample_words()
        # RMS valley is placed at 1.72s inside 'badwords' [1.40, 2.10]
        peaks = self._make_peaks_with_valley(dur=6.0, pps=400, valley_s=1.72)
        mw.waveform_timeline.set_waveform_data(peaks, clip_name="RMS Split")
        mw.text_canvas.words_data = words
        mw._rebuild_segments_and_refresh_editor()

        # 1. Split 'badwords' into 'bad words' via apply_word_edit_or_split -> snaps boundary near 1.72s RMS valley
        ok = mw.text_canvas.apply_word_edit_or_split(words[1], "bad words")
        self.assertTrue(ok)
        self.assertEqual([w["text"] for w in mw.text_canvas.words_data[:3]], ["Hello", "bad", "words"])
        self.assertLess(abs(mw.text_canvas.words_data[1]["end"] - 1.72), 0.04)
        self.assertAlmostEqual(mw.text_canvas.words_data[1]["end"], mw.text_canvas.words_data[2]["start"], places=4)
        self.assertNotIn("meta_asr_version", mw.text_canvas.words_data[1])
        self.assertIn("meta_asr_version", mw.text_canvas.words_data[0])

        # 2. Expand consecutive (...) inaudible run into two normal words ("uh oh")
        inaud_word = next(w for w in mw.text_canvas.words_data if w.get("is_inaudible"))
        self.assertTrue(mw.text_canvas.apply_word_edit_or_split(inaud_word, "uh oh"))
        texts = [w["text"] for w in mw.text_canvas.words_data]
        self.assertEqual(texts, ["Hello", "bad", "words", "uh", "oh", "cut!"])
        self.assertFalse(any(w.get("is_inaudible") for w in mw.text_canvas.words_data))

        # 3. 2A: LMB double-click must NOT open inline editor (prevents accidental eraser/marker flashes)
        mw.setCentralWidget(mw.text_canvas)
        mw.show()
        QApplication.processEvents()
        target_w = mw.text_canvas.words_data[0]
        rect0 = target_w["_rect"]
        click_pt = rect0.center()
        QTest.mouseClick(mw.text_canvas, Qt.LeftButton, Qt.NoModifier, click_pt)
        self.assertEqual(target_w.get("manual_status"), "bad")
        dbl = QMouseEvent(
            QMouseEvent.Type.MouseButtonDblClick,
            click_pt, click_pt, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier,
        )
        mw.text_canvas.mouseDoubleClickEvent(dbl)
        self.assertIsNone(mw.text_canvas._inline_editor)

        # Inline editor opened cleanly with X cancel button; scales with transcript font size AND never leaks clicks underneath
        mw._prefs["editor_font_size"] = 20
        mw.text_canvas.invalidate_font_cache()
        mw.text_canvas._calculate_layout()
        # Ensure neighboring words behind the X button have no manual status
        for w in mw.text_canvas.words_data[1:]:
            w["manual_status"] = None
        mw.text_canvas.open_inline_word_editor(target_w, split_mode=False)
        self.assertIsNotNone(mw.text_canvas._inline_editor)
        self.assertIsNotNone(mw.text_canvas._inline_container)
        self.assertTrue(mw.text_canvas._inline_editor.isVisible())
        box_h_large = mw.text_canvas._inline_container.height()
        self.assertIn("font-size:", mw.text_canvas._inline_editor.styleSheet())
        self.assertGreaterEqual(box_h_large, target_w["_rect"].height())
        mw.text_canvas._inline_editor.setText("SHOULD_NOT_SAVE")
        btn_x = mw.text_canvas._inline_container.findChild(object, "InlineWordCancelBtn")
        self.assertIsNotNone(btn_x)
        # Simulate real mouse press + release on X (and verify word behind X is NOT painted!)
        x_center = btn_x.rect().center()
        QTest.mousePress(btn_x, Qt.LeftButton, Qt.NoModifier, x_center)
        QTest.mouseRelease(btn_x, Qt.LeftButton, Qt.NoModifier, x_center)
        QApplication.processEvents()
        self.assertIsNone(mw.text_canvas._inline_editor)
        self.assertEqual(target_w["text"], "Hello")
        for w in mw.text_canvas.words_data[1:]:
            self.assertIsNone(w.get("manual_status"))
        # Restore default transcript font size
        mw._prefs["editor_font_size"] = 12
        mw.text_canvas.invalidate_font_cache()
        mw.text_canvas._calculate_layout()

        # Escape also cancels inline edit cleanly
        mw.text_canvas.open_inline_word_editor(target_w, split_mode=False)
        esc = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key_Escape, Qt.NoModifier)
        mw.text_canvas._inline_editor.keyPressEvent(esc)
        self.assertIsNone(mw.text_canvas._inline_editor)

        # Undo paint + undo (...) expansion snapshot restores original (...) run cleanly
        mw.undo_manager.undo()
        mw.undo_manager.undo()
        self.assertTrue(any(w.get("is_inaudible") for w in mw.text_canvas.words_data))
        mw.undo_manager.redo()
        self.assertFalse(any(w.get("is_inaudible") for w in mw.text_canvas.words_data))

    def test_rmb_context_menu_delete_3b_and_render_artifact(self):
        mw = _FakeMainWindow()
        words = self._make_sample_words()
        peaks = self._make_peaks_with_valley()
        mw.waveform_timeline.resize(900, 140)
        mw.waveform_timeline.set_waveform_data(peaks, clip_name="Stage4 Demo")
        mw.text_canvas.resize(900, 180)
        mw.text_canvas.words_data = words
        mw._rebuild_segments_and_refresh_editor()

        # Verify Variant A RMB context menu actions (text correction section + Jump to waveform)
        target_w = mw.text_canvas.words_data[1]
        menu = mw.text_canvas.build_word_context_menu(target_w)
        labels = [a.text() for a in menu.actions() if not a.isSeparator() and a.text()]
        self.assertEqual(
            labels,
            ["Edit word", "Split word (add space)", "Hide from text (keeps audio)", "Jump to waveform"],
        )

        inaud_menu = mw.text_canvas.build_word_context_menu(mw.text_canvas.words_data[2])
        inaud_edit = next(a for a in inaud_menu.actions() if a.data() == "edit")
        self.assertEqual(inaud_edit.text(), "Transcribe (...)")

        # Trigger "Jump to waveform" and verify seek + zoom
        jump_act = next(a for a in inaud_menu.actions() if a.data() == "jump")
        jump_act.trigger()
        QApplication.processEvents()
        self.assertTrue(len(mw.jump_calls) >= 1)

        # 2A: Pure RMB press opens context menu immediately and NEVER starts marquee/paint selection
        opened_menus = []
        mw.text_canvas._open_word_context_menu = lambda w, gp: opened_menus.append(w["id"])
        pt = target_w["_rect"].center()
        QTest.mousePress(mw.text_canvas, Qt.RightButton, Qt.NoModifier, pt)
        QTest.mouseRelease(mw.text_canvas, Qt.RightButton, Qt.NoModifier, pt + QPoint(24, 10))
        self.assertEqual(opened_menus, [target_w["id"]])
        self.assertIsNone(target_w.get("manual_status"))

        # 3B: Delete middle word ('badwords' [1.40, 2.10]) extends prev word ('Hello') end to 2.10
        self.assertTrue(mw.text_canvas.delete_word_from_transcript(mw.text_canvas.words_data[1]))
        self.assertEqual([w["text"] for w in mw.text_canvas.words_data[:2]], ["Hello", "(...)"])
        self.assertAlmostEqual(mw.text_canvas.words_data[0]["end"], 2.100, places=4)

        # 3B: Delete first word ('Hello' [1.00, 2.10]) extends next word start backward to 1.00 & preserves meta_asr_version
        self.assertTrue(mw.text_canvas.delete_word_from_transcript(mw.text_canvas.words_data[0]))
        self.assertAlmostEqual(mw.text_canvas.words_data[0]["start"], 1.000, places=4)
        self.assertEqual(mw.text_canvas.words_data[0].get("meta_asr_version"), 2)
        self.assertTrue(mw.text_canvas.words_data[0].get("is_segment_start"))

        # Undo restores both deletions cleanly
        mw.undo_manager.undo()
        mw.undo_manager.undo()
        self.assertEqual(mw.text_canvas.words_data[1]["text"], "badwords")
        self.assertAlmostEqual(mw.text_canvas.words_data[0]["end"], 1.400, places=4)

        # Render Stage 4 visual artifact at larger transcript font (18pt) to verify proportional inline editor sizing
        mw._prefs["editor_font_size"] = 18
        mw.text_canvas.invalidate_font_cache()
        mw.text_canvas.apply_word_edit_or_split(mw.text_canvas.words_data[1], "bad words")
        mw.setCentralWidget(mw.text_canvas)
        mw.show()
        QApplication.processEvents()
        inaud_tok = next(w for w in mw.text_canvas.words_data if w.get("is_inaudible"))
        mw.text_canvas.open_inline_word_editor(inaud_tok, split_mode=False)
        mw.text_canvas._inline_editor.setText("uh oh")
        QApplication.processEvents()
        os.makedirs(ROOT / "tests" / "artifacts", exist_ok=True)
        out_png = ROOT / "tests" / "artifacts" / "stage4_word_editing.png"
        mw.text_canvas.grab().save(str(out_png))
        self.assertTrue(out_png.exists())

    def test_nle_timeline_davinci_controls_2b_alignment_hard_lock_and_dock_redesign(self):
        from PySide6.QtGui import QWheelEvent
        from gui.components.audio_preview import AudioPreviewWidget

        mw = _FakeMainWindow()
        mw.resize(1280, 820)
        mw._prefs["auto_cut_colors"] = []  # Keep 'bad' visible as violet/red clip to verify 2B alignment
        mw.color_cut_buttons = {}
        words = self._make_sample_words()
        # Add real acoustic silence gap between words[1] and words[2] to confirm locking never wipes real silence
        words[0]["meta_global_silence"] = [{"s": 2.20, "e": 2.80}]
        words[1]["status"] = "bad"
        words[1]["manual_status"] = "bad"
        peaks = self._make_peaks_with_valley(dur=6.0, pps=400, valley_s=1.72)

        dock = AudioPreviewWidget(mw, mw)
        dock.show_video = False
        dock.show_timeline = True
        dock.resize(1040, 310)
        dock._apply_modularity_state()
        wt = dock.waveform_timeline
        mw.waveform_timeline = wt
        wt.set_waveform_data(peaks, clip_name="NLE Timeline Demo")
        mw.text_canvas.resize(960, 220)
        mw.text_canvas.words_data = words
        mw._rebuild_segments_and_refresh_editor()
        wt.set_zoom(2.4, center_time=2.2)
        wt.set_playhead_time(2.50)

        try:
            # 4A: Playback tick must NOT hijack/auto-scroll viewport when Keep Centered is OFF
            wt.scroll_to_time(0.2)
            saved_view_start = wt._view_start_time
            wt.set_playhead_time(5.2)
            self.assertAlmostEqual(wt._view_start_time, saved_view_start, places=4)

            # DaVinci 1:1 Wheel: Alt+Wheel zooms (including Qt6 Linux quirk where Alt swaps dy->dx!)
            wt.scroll_to_time(0.5)
            z0 = wt._zoom_level
            clip_center = wt._get_clip_rect().center()
            ev_zoom = QWheelEvent(
                clip_center, clip_center, QPoint(0, 0), QPoint(120, 0),
                Qt.NoButton, Qt.AltModifier, Qt.NoScrollPhase, False,
            )
            wt.wheelEvent(ev_zoom)
            self.assertGreater(wt._zoom_level, z0)

            # Shift+Z toggles Fit (1.0x) and restores previous zoom when pressed again
            zoom_before_fit = wt._zoom_level
            wt.zoom_fit()
            self.assertAlmostEqual(wt._zoom_level, 1.0, places=3)
            wt.zoom_fit()
            self.assertAlmostEqual(wt._zoom_level, zoom_before_fit, places=2)

            v0 = wt._view_start_time
            ev_pan = QWheelEvent(
                clip_center, clip_center, QPoint(0, 0), QPoint(0, -120),
                Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False,
            )
            wt.wheelEvent(ev_pan)
            self.assertNotEqual(wt._view_start_time, v0)

            # Shift+Scroll zooms clip vertical height symmetrically around the workspace center
            import config
            from PySide6.QtCore import QPointF
            dock._on_dock_height_dragged(70)
            dock.resize(1040, dock.sizeHint().height())
            QApplication.processEvents()
            work_r = wt._get_work_rect()
            clip_before = wt._get_clip_rect()
            self.assertAlmostEqual(clip_before.center().y(), work_r.center().y(), places=1)
            ev_vzoom = QWheelEvent(
                clip_center, clip_center, QPoint(0, 0), QPoint(0, 120),
                Qt.NoButton, Qt.ShiftModifier, Qt.NoScrollPhase, False,
            )
            wt.wheelEvent(ev_vzoom)
            clip_after = wt._get_clip_rect()
            self.assertGreater(clip_after.height(), clip_before.height())
            self.assertAlmostEqual(clip_after.center().y(), work_r.center().y(), places=1)
            self.assertLess(clip_after.top(), clip_before.top())
            self.assertGreater(clip_after.bottom(), clip_before.bottom())
            wt._track_clip_height = config.S(112)
            dock._reset_dock_height()
            dock.resize(1040, 310)
            QApplication.processEvents()

            # DaVinci Page Scroll + Auto-enable Keep Centered when starting playback with playhead off-screen
            mw.audio_preview = dock
            dock.tgl_centered.setChecked(False, animated=False)
            wt.set_zoom(4.0, center_time=1.0)
            wt.scroll_to_time(0.0)
            wt.set_playhead_time(2.4)  # off-screen while Keep centered is OFF
            self.assertAlmostEqual(wt._view_start_time, 0.0, places=3)
            wt.ensure_playhead_visible_on_play()
            self.assertTrue(dock.tgl_centered.isChecked())
            # Playhead lands ~15% from left edge
            vis_d = wt.visible_duration()
            self.assertAlmostEqual(wt._playhead_time - wt._view_start_time, vis_d * 0.15, places=1)
            # While moving within the page (< 92%), viewport stays rock-steady (Page Scroll)
            page_start = wt._view_start_time
            wt.set_playhead_time(page_start + vis_d * 0.60)
            self.assertAlmostEqual(wt._view_start_time, page_start, places=3)
            # Crossing > 92% flips page cleanly so playhead is back near ~15% from left
            wt.set_playhead_time(page_start + vis_d * 0.95)
            self.assertGreater(wt._view_start_time, page_start + vis_d * 0.5)
            # 2A Resilient Keep Centered: zooming & paused panning NEVER turn off the Keep centered switch!
            wt.zoom_in()
            self.assertTrue(dock.tgl_centered.isChecked())
            self.assertFalse(dock._timeline_follow_paused)
            # Simulate active playback + panning away so playhead leaves viewport -> pauses follow WITHOUT unchecking switch
            orig_is_playing = dock.is_playing
            dock.is_playing = lambda: True
            try:
                wt.set_zoom(4.0, center_time=1.0)
                wt.set_playhead_time(1.0)
                wt.scroll_to_time(4.0)
                wt._on_user_manual_viewport_nav()
                self.assertTrue(dock.tgl_centered.isChecked())
                self.assertTrue(dock._timeline_follow_paused)
                # While follow is paused, playback ticks do NOT hijack the viewport!
                saved_v = wt._view_start_time
                wt.set_playhead_time(1.1)
                self.assertAlmostEqual(wt._view_start_time, saved_v, places=3)
                # Panning back over playhead OR resuming follow restores auto-follow seamlessly
                wt.scroll_to_time(0.5)
                wt._on_user_manual_viewport_nav()
                self.assertFalse(dock._timeline_follow_paused)
            finally:
                dock.is_playing = orig_is_playing
            dock.tgl_centered.setChecked(False, animated=False)

            # Home / End jump helpers update playhead & emit seek immediately
            seeks = []
            wt.seek_requested.connect(lambda t, s: seeks.append(t))
            wt.jump_to_end()
            self.assertAlmostEqual(wt._playhead_time, wt._duration, places=3)
            self.assertAlmostEqual(seeks[-1], wt._duration, places=3)
            wt.jump_to_start()
            self.assertAlmostEqual(wt._playhead_time, 0.0, places=3)
            self.assertAlmostEqual(seeks[-1], 0.0, places=3)

            # Spotify-style 3.2.4 center layout: icon-only Play (no circle) + seekbar & final-duration clocks underneath in controls_widget
            self.assertFalse(dock.btn_play.is_circle)
            self.assertTrue(dock.controls_widget.isAncestorOf(dock.slider_seek))
            self.assertTrue(dock.controls_widget.isAncestorOf(dock.lbl_time_curr))
            self.assertTrue(dock.controls_widget.isAncestorOf(dock.lbl_time_total))
            self.assertFalse(hasattr(dock, "seek_row"))

            # Resize handle matches GripHandle: hovering never turns green, pressing/dragging triggers animation
            from PySide6.QtGui import QEnterEvent
            dock.show()
            QApplication.processEvents()
            ev_enter = QEnterEvent(QPointF(50, 3), QPointF(50, 3), QPointF(50, 3))
            dock.resize_handle.enterEvent(ev_enter)
            self.assertEqual(dock.resize_handle._anim_val, 0.0)
            ev_press = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress, QPointF(50, 3), QPointF(50, 3),
                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier,
            )
            dock.resize_handle.mousePressEvent(ev_press)
            self.assertEqual(dock.resize_handle._anim.endValue(), 1.0)
            ev_rel = QMouseEvent(
                QMouseEvent.Type.MouseButtonRelease, QPointF(50, 3), QPointF(50, 3),
                Qt.LeftButton, Qt.NoButton, Qt.NoModifier,
            )
            dock.resize_handle.mouseReleaseEvent(ev_rel)

            # Final duration clock reflects total MINUS actual cut fragments (6.0s - 0.5s kept-padded silence = 5.5s)
            dock._refresh_seek_time_labels(0.0)
            self.assertAlmostEqual(dock.get_final_duration(), 5.5, places=1)
            self.assertEqual(dock.lbl_time_total.text(), dock._format_mmss(dock.get_final_duration()))
            self.assertEqual(dock.lbl_time_curr.text(), "0:00")
            # At end of raw timeline (6.0s), SMPTE shows 6.0s offset while final curr matches final total
            dock._refresh_seek_time_labels(6.0)
            self.assertEqual(dock.lbl_time_curr.text(), dock.lbl_time_total.text())
            # Adding another cut (mark words[1] bad in auto_cut_colors) shrinks final duration live!
            mw._prefs["auto_cut_colors"] = ["bad"]
            wt._recalculate_cut_ranges()
            QApplication.processEvents()
            self.assertAlmostEqual(dock.get_final_duration(), 4.5, places=1)
            self.assertEqual(dock.lbl_time_total.text(), dock._format_mmss(dock.get_final_duration()))
            # Final-time seekbar mapping: while traversing a cut section (1.60s -> 2.60s), dot holds steady at the cut point!
            v_cut_a = dock._compute_seek_slider_value(1.60)
            v_cut_b = dock._compute_seek_slider_value(2.60)
            self.assertEqual(v_cut_a, v_cut_b)
            # Round-trip kept time after cut (4.0s raw -> final -> raw == 4.0s)
            self.assertAlmostEqual(dock._final_to_raw_time(dock._raw_to_final_time(4.0)), 4.0, places=3)
            mw._prefs["auto_cut_colors"] = []
            wt._recalculate_cut_ranges()

            # DaVinci Playhead-to-Cursor helper jumps straight to hovered X (default 'C' in Settings)
            from config.settings_defaults import DEFAULT_SETTINGS
            self.assertEqual(DEFAULT_SETTINGS["shortcuts"]["timeline_playhead_to_cursor"], "C")
            self.assertEqual(DEFAULT_SETTINGS["shortcuts"]["shuttle_reverse"], "J")
            self.assertEqual(DEFAULT_SETTINGS["shortcuts"]["shuttle_stop"], "K")
            self.assertEqual(DEFAULT_SETTINGS["shortcuts"]["shuttle_forward"], "L")
            wt.set_zoom(1.8, center_time=2.2)
            wt.scroll_to_time(0.7)
            clip_r = wt._get_clip_rect()
            wt._hover_x = clip_r.x() + clip_r.width() * 0.5
            expected_t = wt._view_start_time + wt.visible_duration() * 0.5
            self.assertTrue(wt.jump_playhead_to_cursor())
            self.assertAlmostEqual(wt._playhead_time, expected_t, places=2)

            # 3A: J / K / L shuttle controls (speed ladder & safe reverse step)
            dock.cb_speed.setCurrentText("1.0x")
            dock.set_position_ms(3000)
            dock.shuttle_reverse()
            self.assertAlmostEqual(dock._start_pos_s, 1.5, places=1)
            dock.cb_speed.setCurrentText("2.0x")
            dock.shuttle_stop()
            self.assertEqual(dock.cb_speed.currentText(), "1.0x")

            # Audio-only auto-hide video without overwriting saved show_video_preview preference
            import tempfile, wave
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tmp_wav = tf.name
            try:
                with wave.open(tmp_wav, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(8000)
                    wf.writeframes(b"\x00\x00" * 8000)
                mw._prefs["show_video_preview"] = True
                dock._pref_show_video = True
                dock.show_video = True
                dock.btn_toggle_video.setChecked(True)
                mw._transcription_source = {"source_type": "file", "source_files": [tmp_wav]}
                words[0]["meta_audio_path"] = tmp_wav
                dock.check_audio_availability()
                self.assertFalse(dock.show_video)
                self.assertFalse(dock.btn_toggle_video.isChecked())
                self.assertTrue(dock._pref_show_video)
                self.assertTrue(mw._prefs.get("show_video_preview", True))
            finally:
                if getattr(wt, "_worker", None) is not None and wt._worker.isRunning():
                    wt._worker.requestInterruption()
                    wt._worker.wait(1500)
                if getattr(dock, "player", None) is not None:
                    from PySide6.QtCore import QUrl
                    dock.player.stop()
                    dock.player.setSource(QUrl())
                try:
                    os.remove(tmp_wav)
                except OSError:
                    pass
                # Restore synthetic peaks & zoom for the visual checks below
                wt.set_waveform_data(peaks, clip_name="NLE Timeline Demo")
                mw._rebuild_segments_and_refresh_editor()
                wt.set_zoom(2.2, center_time=2.0)
                wt.set_playhead_time(2.50)

            # 2B exact alignment + Karaoke Sync: move word 1 ('bad', violet) to sub-frame 1.5317s ->
            # BOTH violet segment AND karaoke active word switch at EXACT 1.5317s (zero legacy -133ms lag)!
            self.assertTrue(wt.drag_boundary_to_time("1:start", 1.5317))
            self.assertAlmostEqual(words[1].get("orig_start"), 1.400, places=4)
            dock._update_highlight_at_time(1.48)
            self.assertEqual(dock.current_word_idx, 0)
            dock._update_highlight_at_time(1.54)
            self.assertEqual(dock.current_word_idx, 1)
            # Explicitly lock 1:start (1A manual RMB lock) to verify padlock & hard-lock protection
            self.assertTrue(wt.toggle_lock_handle("1:start"))

            # Locked word MUST NOT wipe out the real 2.20-2.80s silence cut!
            sil_cuts = [s for s in wt._timeline_segments if s.get("is_cut") and s.get("type") == "silence_cut"]
            self.assertTrue(len(sil_cuts) >= 1)
            bad_segs = [s for s in wt._timeline_segments if s.get("type") == "bad" and not s.get("is_cut")]
            self.assertTrue(len(bad_segs) >= 1)
            self.assertAlmostEqual(bad_segs[0]["start_s"], 1.5317, places=4)

            # Hard lock blocks subsequent drags until unlocked
            self.assertFalse(wt.drag_boundary_to_time("1:start", 1.75))

            # Snap toggle (N) disables magnetic snap when OFF
            wt.set_playhead_time(1.600)
            handles = wt.get_word_boundary_handles()
            seam = next(h for h in handles if h["id"] == "1:start")
            snapped_t, snap_info = wt._snap_boundary_time(seam, 1.608, wt.visible_duration(), wt._get_clip_rect().width(), bypass_snap=False)
            self.assertAlmostEqual(snapped_t, 1.600, places=4)
            self.assertEqual(snap_info[1], "playhead")
            wt.set_snap_enabled(False)
            unsnapped_t, no_snap = wt._snap_boundary_time(seam, 1.608, wt.visible_duration(), wt._get_clip_rect().width(), bypass_snap=False)
            self.assertAlmostEqual(unsnapped_t, 1.608, places=4)
            self.assertIsNone(no_snap)
            wt.set_snap_enabled(True)

            # Vertical resize handle grows dock workspace height WITHOUT stretching clip, keeping clip centered
            h_before = wt.height()
            clip_h_fixed = wt._track_clip_height
            dock._on_dock_height_dragged(70)
            self.assertGreater(wt.height(), h_before)
            self.assertEqual(wt._track_clip_height, clip_h_fixed)
            self.assertLessEqual(wt._get_clip_rect().height(), clip_h_fixed + 1.0)
            self.assertAlmostEqual(wt._get_clip_rect().center().y(), wt._get_work_rect().center().y(), places=1)

            # Render tall expanded dock PNG first so we can inspect vertical centering & subtle background grid lines
            dock.resize(1040, dock.sizeHint().height())
            dock.show()
            QApplication.processEvents()
            wt._hover_word_idx = 0
            wt._hover_x = wt._get_clip_rect().x() + wt._get_clip_rect().width() * 0.44
            wt.grab()
            self.assertTrue(len(wt._padlock_hitboxes) >= 1)
            padlock_rect, _ph = wt._padlock_hitboxes[0]
            self.assertLessEqual(padlock_rect.bottom(), wt._get_clip_rect().top() + 4.0)

            os.makedirs(ROOT / "tests" / "artifacts", exist_ok=True)
            png_tall = ROOT / "tests" / "artifacts" / "nle_dock_tall_centered.png"
            dock.grab().save(str(png_tall))
            self.assertTrue(png_tall.exists())

            # Reset dock back to standard height and capture standard dock PNG
            dock._reset_dock_height()
            dock.resize(1040, dock.sizeHint().height())
            QApplication.processEvents()
            png_dock = ROOT / "tests" / "artifacts" / "nle_dock_redesign.png"
            dock.grab().save(str(png_dock))
            self.assertTrue(png_dock.exists())

            # Waveform RMB context menu includes "Show in transcript", Lock/Unlock, Reset to BadWords default, Zoom to fit
            menu = wt.build_boundary_context_menu(handle=seam, word_obj=words[1])
            act_data = [a.data() for a in menu.actions() if not a.isSeparator()]
            self.assertEqual(act_data, ["show_in_transcript", "toggle_lock", "reset_timing", "zoom_fit"])
            next(a for a in menu.actions() if a.data() == "show_in_transcript").trigger()
            self.assertEqual(mw.text_canvas._located_word_id, words[1]["id"])

            # Reset boundary restores exact original 1.400s and unlocks; Ctrl+Z undoes reset
            self.assertTrue(wt.reset_boundary_handle("1:start"))
            self.assertAlmostEqual(words[1]["start"], 1.400, places=4)
            self.assertFalse(words[1].get("manual_locked_start", False))
            mw.undo_manager.undo()
            self.assertAlmostEqual(words[1]["start"], 1.5317, places=4)
            self.assertTrue(words[1].get("manual_locked_start", False))
        finally:
            dock.close()
            mw.close()
            QApplication.processEvents()

    def test_silence_overrides_cut_and_mark_modes(self):
        """
        End-to-end verification of:
        1) 1A cut edges always draggable even with Word cuts OFF,
        2) 2A silence edge drag auto-protected against global silence slider changes + optional padlock,
        3) Suppress single silence (with subtle dashed cue & RMB restore) + RMB Add manual silence block,
        4) Full parity between Detect & Cut Silence and Detect & Mark Silence + Undo/Redo + PNG render.
        """
        import json
        from engine.audio_engine import AudioEngine
        from osdoc import OSDoctor
        from gui.components.audio_preview import AudioPreviewWidget
        from gui.components.waveform_timeline import WaveformPeaks
        from handlers.undo_manager import UndoManager
        from PySide6.QtWidgets import QMainWindow

        # --- Interactive 1A/2A Silence Overrides, Cut vs Mark parity, Undo/Redo, PNG ---
        with open(ROOT / "src" / "i18n" / "en.json", "r", encoding="utf-8") as _ef:
            _en_i18n = json.load(_ef)

        class _SilMW(QMainWindow):
            def __init__(self):
                super().__init__()
                self.engine = AudioEngine(OSDoctor(), None)
                self._prefs = {
                    "silence_cut": True,
                    "silence_mark": False,
                    "silence_keep": 0.0,
                    "panel_silence_min_dur": 0.2,
                    "show_word_bounds": False,  # 1A: test with Word cuts OFF first!
                    "timeline_snap": True,
                    "show_video_preview": False,
                }
                self.engine.load_preferences = lambda: dict(self._prefs)
                self.engine.save_preferences = lambda p: self._prefs.update(p)
                self.text_canvas = type("C", (), {"words_data": [], "update": lambda _s: None})()
                self.undo_manager = UndoManager(self, self.text_canvas)

            def txt(self, key, default=""):
                return _en_i18n.get(key) or default or key

            def _refresh_cut_preview(self):
                if hasattr(self, "audio_preview"):
                    self.audio_preview.waveform_timeline.set_words_data(self.text_canvas.words_data)

        mw = _SilMW()
        dock = AudioPreviewWidget(mw, main_window=mw)
        mw.audio_preview = dock
        wt = dock.waveform_timeline
        try:
            words = [
                {
                    "id": 1, "text": "hello", "start": 0.20, "end": 0.90, "status": "normal",
                    "meta_asr_version": 2,
                    "meta_global_silence": [
                        {"s": 2.20, "e": 2.80},
                        {"s": 4.20, "e": 4.90},
                    ],
                },
                {"id": 2, "text": "world", "start": 0.95, "end": 1.40, "status": "normal"},
                {"id": 3, "text": "mistake", "start": 1.45, "end": 2.10, "status": "bad"},
                {"id": 4, "text": "next", "start": 2.85, "end": 4.10, "status": "normal"},
                {"id": 5, "text": "end", "start": 4.95, "end": 5.80, "status": "normal"},
            ]
            mw.text_canvas.words_data = words
            n_pts = 600
            peaks = WaveformPeaks(
                peaks_max=np.full(n_pts, 0.5, dtype=np.float32),
                peaks_min=np.full(n_pts, -0.5, dtype=np.float32),
                peaks_rms=np.full(n_pts, 0.25, dtype=np.float32),
                duration=6.0,
                sample_rate=48000,
                points_per_second=100,
            )
            dock.resize(1040, dock.sizeHint().height())
            wt.set_waveform_data(peaks, clip_name="Silence Editing Demo")
            wt.set_show_word_bounds(False)  # 1A: Word cuts OFF!
            wt.set_words_data(words)

            # 1A: Even with Word cuts OFF, outer color-cut borders (word 2->3 and 3->4) AND silence edges are exposed!
            word_h_off = wt.get_word_boundary_handles()
            word_ids_off = [h["id"] for h in word_h_off]
            self.assertNotIn("1:start", word_ids_off)  # normal -> normal hidden when Word cuts OFF
            self.assertIn("2:start", word_ids_off)     # normal -> bad outer cut edge active!
            self.assertIn("3:start", word_ids_off)     # bad -> normal outer cut edge active!

            sil_h = wt.get_silence_boundary_handles()
            self.assertEqual(len(sil_h), 4)  # 2 silence blocks * (start + end)

            # 2A: Drag left edge of first silence block (2.20 -> 2.05) -> becomes slider-protected 'edited' override
            first_start_id = sil_h[0]["id"]
            self.assertTrue(wt.drag_boundary_to_time(first_start_id, 2.05))
            ovs = words[0].get("meta_silence_overrides", [])
            self.assertEqual(len(ovs), 1)
            self.assertEqual(ovs[0]["mode"], "edited")
            self.assertAlmostEqual(ovs[0]["s"], 2.05, places=4)

            # Simulate global slider change (keep_pause=0.20s + new threshold detection shifting auto silences):
            # Edited silence 1 MUST stay at exact 2.05-2.80s, while untouched silence 2 updates with the slider!
            mw._prefs["silence_keep"] = 0.20
            words[0]["meta_global_silence"] = [
                {"s": 2.25, "e": 2.75},
                {"s": 4.10, "e": 5.00},
            ]
            wt.set_words_data(words)
            sil_segs = [s for s in wt._timeline_segments if s.get("type") == "silence_cut"]
            self.assertEqual(len(sil_segs), 2)
            self.assertAlmostEqual(sil_segs[0]["start_s"], 2.05, places=4)
            self.assertAlmostEqual(sil_segs[0]["end_s"], 2.80, places=4)
            # Untouched silence 2 shrunk by 0.20s keep_pause -> ~4.20 to ~4.90
            self.assertAlmostEqual(sil_segs[1]["start_s"], 4.20, delta=0.03)
            self.assertAlmostEqual(sil_segs[1]["end_s"], 4.90, delta=0.03)

            # Reset keep_pause back to 0.0 and verify RMB menu + Suppress ("Keep this audio") + Restore
            mw._prefs["silence_keep"] = 0.0
            wt.set_words_data(words)
            sil_segs = [s for s in wt._timeline_segments if s.get("type") == "silence_cut"]
            menu_sil = wt.build_boundary_context_menu(silence_seg=sil_segs[1])
            sil_actions = [a.data() for a in menu_sil.actions() if not a.isSeparator()]
            self.assertEqual(sil_actions, ["toggle_silence_lock", "suppress_silence", "zoom_fit"])

            # Suppress silence 2 -> turns back into normal kept audio with suppressed override
            self.assertTrue(wt.suppress_silence_segment(sil_segs[1]))
            sil_segs_after_sup = [s for s in wt._timeline_segments if s.get("type") == "silence_cut"]
            self.assertEqual(len(sil_segs_after_sup), 1)
            sup_ovs = [o for o in words[0]["meta_silence_overrides"] if o["mode"] == "suppressed"]
            self.assertEqual(len(sup_ovs), 1)

            # RMB on suppressed span offers "Restore automatic silence"
            menu_sup = wt.build_boundary_context_menu(suppressed_ov=sup_ovs[0])
            sup_actions = [a.data() for a in menu_sup.actions() if not a.isSeparator()]
            self.assertEqual(sup_actions, ["restore_suppressed_silence", "zoom_fit"])

            # RMB on normal green clip at 0.55s offers "Add silence block here"
            menu_green = wt.build_boundary_context_menu(click_time_s=0.55)
            green_actions = [a.data() for a in menu_green.actions() if not a.isSeparator()]
            self.assertIn("add_manual_silence", green_actions)

            # Add manual silence block at 0.55s and explicitly lock it -> shows padlock & blocks drags
            man_ov = wt.add_manual_silence_at(0.55, default_dur=0.30)
            self.assertIsNotNone(man_ov)
            self.assertEqual(man_ov["mode"], "manual")
            man_segs = [s for s in wt._timeline_segments if s.get("silence_override_id") == man_ov["id"]]
            self.assertEqual(len(man_segs), 1)
            self.assertTrue(wt.toggle_lock_silence_segment(man_segs[0]))
            man_handles = [h for h in wt.get_silence_boundary_handles() if h.get("override_id") == man_ov["id"]]
            self.assertTrue(len(man_handles) == 2 and all(h["is_locked"] for h in man_handles))
            self.assertFalse(wt.drag_boundary_to_time(man_handles[0]["id"], 0.30))

            # Render visual verification PNG showing:
            # - Locked manual silence block at ~0.40-0.70s (gold padlock above waveform!)
            # - Amber edited silence block at 2.05-2.80s (slider-protected, unlocked)
            # - Suppressed silence dashed cue at 4.10-5.00s (kept green audio)
            dock.show()
            QApplication.processEvents()
            wt.grab()
            self.assertTrue(len(wt._padlock_hitboxes) >= 1)
            self.assertTrue(len(wt._suppressed_span_hitboxes) >= 1)
            png_sil = ROOT / "tests" / "artifacts" / "silence_editing_overrides.png"
            dock.grab().save(str(png_sil))
            self.assertTrue(png_sil.exists())

            # Detect & Mark Silence parity: switching from Cut to Mark keeps all edited/manual/suppressed overrides!
            mw._prefs["silence_cut"] = False
            mw._prefs["silence_mark"] = True
            wt.set_words_data(words)
            mark_segs = [s for s in wt._timeline_segments if s.get("type") == "silence_mark" and not s.get("is_cut")]
            self.assertEqual(len(mark_segs), 2)  # manual block + edited block (suppressed stays green!)
            self.assertAlmostEqual(mark_segs[1]["start_s"], 2.05, places=4)
            menu_mark = wt.build_boundary_context_menu(silence_seg=mark_segs[1])
            self.assertIn("suppress_silence", [a.data() for a in menu_mark.actions()])

            # Switching BOTH auto toggles OFF keeps explicitly hand-added manual silence cut active!
            mw._prefs["silence_cut"] = False
            mw._prefs["silence_mark"] = False
            wt.set_words_data(words)
            only_man = [s for s in wt._timeline_segments if s.get("type") == "silence_cut"]
            self.assertEqual(len(only_man), 1)
            self.assertEqual(only_man[0].get("silence_override_id"), man_ov["id"])

            # Restore Cut mode, click padlock to unlock manual silence, restore suppressed silence, Undo/Redo!
            mw._prefs["silence_cut"] = True
            wt.set_words_data(words)
            self.assertTrue(wt.click_padlock(man_handles[0]["id"]))
            self.assertFalse(any(o.get("locked") for o in words[0]["meta_silence_overrides"] if o["id"] == man_ov["id"]))

            self.assertTrue(wt.restore_suppressed_silence(sup_ovs[0]["id"]))
            self.assertEqual(len([s for s in wt._timeline_segments if s.get("type") == "silence_cut"]), 3)
            # Ctrl+Z undoes restore -> back to 2 silence cuts
            mw.undo_manager.undo()
            self.assertEqual(len([s for s in wt._timeline_segments if s.get("type") == "silence_cut"]), 2)
        finally:
            dock.close()
            mw.close()
            QApplication.processEvents()

    def test_pre_4_2_0_fixes_zoom_preserve_fillers_cut_edges_and_green_color(self):
        """
        Regression suite for the 6 pre-4.2.0 fixes:
        1) _on_start_analysis never calls resolve_transcription_backend synchronously on GUI thread,
        2) Zoom & viewport stay intact on same-session load_from_audio / _on_peaks_ready,
        3) Auto-filler markings survive streaming -> 100% merge_manual_marks_into_words + _calculate_visual_layer,
        4) set_words_data immediately seeds duration and shows word boundaries / cuts with zero clicks,
        5) With Word cuts OFF, hidden inaudible/typo inside solid green produces ZERO phantom handles,
        6) Green marker timeline color matches config.WORD_TYPO_BG (#27ae60) and contrasts clearly with normal green.
        """
        import inspect
        import json
        import config
        from engine.audio_engine import AudioEngine
        from osdoc import OSDoctor
        from gui.main_window import BadWordsGUI
        from gui.components.audio_preview import AudioPreviewWidget
        from gui.components.transcription_canvas import merge_manual_marks_into_words
        from gui.components.waveform_timeline import WaveformPeaks, RESOLVE_CLIP_COLORS
        from PySide6.QtWidgets import QMainWindow

        # Fix #1: _on_start_analysis must NEVER block GUI thread with resolve_transcription_backend
        from gui.controllers.background_lifecycle_controller import BackgroundLifecycleController
        start_src = inspect.getsource(BackgroundLifecycleController.on_start_analysis)
        self.assertNotIn("resolve_transcription_backend", inspect.getsource(BadWordsGUI._on_start_analysis))
        self.assertNotIn("resolve_transcription_backend", start_src)
        self.assertIn("QTimer.singleShot(0", start_src)

        # Fix #6: Green marker timeline color matches transcript WORD_TYPO_BG (#27ae60)
        self.assertEqual(RESOLVE_CLIP_COLORS["typo"].name().lower(), config.WORD_TYPO_BG.lower())
        self.assertEqual(RESOLVE_CLIP_COLORS["green"].name().lower(), config.WORD_TYPO_BG.lower())
        self.assertNotEqual(RESOLVE_CLIP_COLORS["typo"].name().lower(), RESOLVE_CLIP_COLORS["normal"].name().lower())

        # Fix #3: Auto-filler survives streaming -> 100% merge_manual_marks_into_words + _calculate_visual_layer
        eng = AudioEngine(OSDoctor(), None)
        raw = [
            {"word": "hello", "start": 0.2, "end": 0.6},
            {"word": "yyy", "start": 0.7, "end": 1.0},
            {"word": "world", "start": 1.1, "end": 1.6},
        ]
        streamed = eng._chunk_raw_words(raw, ["yyy"], {}, quick=True, safe_sanitizer=True)
        final_w = eng._chunk_raw_words(raw, ["yyy"], {}, quick=False, safe_sanitizer=True)
        self.assertEqual(streamed[1]["status"], "bad")
        self.assertTrue(streamed[1]["is_filler"])
        self.assertTrue(streamed[1]["is_auto"])

        # Simulate BadWordsGUI._calculate_visual_layer with auto-filler toggle ON
        dummy_mw = type("MW", (), {
            "tgl_auto_filler": type("T", (), {"isChecked": lambda _s: True})(),
            "tgl_show_typos": type("T", (), {"isChecked": lambda _s: True})(),
            "tgl_mark_inaudible": type("T", (), {"isChecked": lambda _s: False})(),
        })()
        layer_fn = lambda w: BadWordsGUI._calculate_visual_layer(dummy_mw, w)
        merge_manual_marks_into_words(streamed, final_w, layer_fn=layer_fn)
        self.assertEqual(final_w[1]["status"], "bad")
        self.assertTrue(final_w[1]["selected"])
        # Also verify explicit layer_fn call preserves filler when auto-filler is ON!
        layer_fn(final_w[1])
        self.assertEqual(final_w[1]["status"], "bad")
        self.assertTrue(final_w[1]["selected"])

        # Fixes #2, #4, #5, #6 visual verification
        with open(ROOT / "src" / "i18n" / "en.json", "r", encoding="utf-8") as _ef:
            _en_i18n = json.load(_ef)

        class _Pre42MW(QMainWindow):
            def __init__(self):
                super().__init__()
                self.engine = AudioEngine(OSDoctor(), None)
                self._prefs = {
                    "silence_cut": True,
                    "silence_mark": False,
                    "silence_keep": 0.0,
                    "panel_silence_min_dur": 0.2,
                    "mark_inaudible": False,  # inaudible renders solid green!
                    "show_typos": True,
                    "show_word_bounds": False,
                    "show_video_preview": False,
                }
                self.engine.load_preferences = lambda: dict(self._prefs)
                self.engine.save_preferences = lambda p: self._prefs.update(p)
                self.text_canvas = type("C", (), {"words_data": [], "update": lambda _s: None})()

            def txt(self, key, default=""):
                return _en_i18n.get(key) or default or key

        mw = _Pre42MW()
        dock = AudioPreviewWidget(mw, main_window=mw)
        wt = dock.waveform_timeline
        try:
            words = [
                {"id": 0, "text": "intro", "start": 0.20, "end": 0.90, "status": "normal",
                 "meta_asr_version": 2, "meta_global_silence": [{"s": 4.20, "e": 4.80}]},
                # Hidden inaudible inside solid green -> MUST NOT create phantom draggable edge when Word cuts OFF!
                {"id": 1, "text": "(...)", "start": 0.95, "end": 1.60, "type": "inaudible",
                 "is_inaudible": True, "status": "inaudible", "is_auto": True},
                {"id": 2, "text": "normal2", "start": 1.65, "end": 2.20, "status": "normal"},
                # Visible GREEN marker block (typo) -> crisp #27ae60 contrast + real draggable outer edges!
                {"id": 3, "text": "greenmark", "start": 2.25, "end": 3.00, "status": "typo", "manual_status": "typo"},
                # Visible RED marker block (bad) -> real draggable outer edges!
                {"id": 4, "text": "redmark", "start": 3.05, "end": 3.70, "status": "bad", "manual_status": "bad"},
                {"id": 5, "text": "outro", "start": 3.75, "end": 5.80, "status": "normal"},
            ]
            mw.text_canvas.words_data = words
            dock.resize(1040, dock.sizeHint().height())

            # Fix #4: Even BEFORE waveform peaks arrive (_duration == 0), set_words_data seeds duration & cuts immediately!
            wt.set_show_word_bounds(True)
            wt.set_words_data(words)
            self.assertGreater(wt._duration, 5.0)
            self.assertTrue(len(wt.get_word_boundary_handles()) >= 5)

            # Fix #2: Zoom in, then simulate _on_peaks_ready for same session -> zoom & viewport MUST stay intact!
            peaks = WaveformPeaks(
                peaks_max=np.full(600, 0.5, dtype=np.float32),
                peaks_min=np.full(600, -0.5, dtype=np.float32),
                peaks_rms=np.full(600, 0.25, dtype=np.float32),
                duration=6.0,
                sample_rate=48000,
                points_per_second=100,
            )
            wt._audio_path = "/tmp/same_session.wav"
            wt.set_zoom(3.0, center_time=3.0)
            saved_zoom = wt._zoom_level
            saved_start = wt._view_start_time
            wt._on_peaks_ready(peaks, "/tmp/same_session.wav")
            self.assertAlmostEqual(wt._zoom_level, saved_zoom, places=3)
            self.assertAlmostEqual(wt._view_start_time, saved_start, places=3)

            # Fix #5: With Word cuts OFF, hidden inaudible (idx=1 -> 0.95s, idx=2 -> 1.65s) has ZERO phantom handles!
            wt.zoom_fit()
            wt.set_show_word_bounds(False)
            off_handles = wt.get_word_boundary_handles()
            off_ids = {h["id"] for h in off_handles}
            self.assertNotIn("1:start", off_ids)  # hidden inaudible start -> NO phantom edge in solid green!
            self.assertNotIn("2:start", off_ids)  # hidden inaudible end   -> NO phantom edge in solid green!
            self.assertIn("3:start", off_ids)     # real GREEN block left edge!
            self.assertIn("4:start", off_ids)     # real GREEN <-> RED edge!
            self.assertIn("5:start", off_ids)     # real RED block right edge!

            # Render PNG to visually verify #27ae60 green marker contrast vs #2f614d normal green clip!
            dock.show()
            QApplication.processEvents()
            png_out = ROOT / "tests" / "artifacts" / "pre_4_2_0_green_marker_and_cuts.png"
            dock.grab().save(str(png_out))
            self.assertTrue(png_out.exists())
        finally:
            dock.close()
            mw.close()
            QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
