#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: test_hidden_words_restore.py
ROLE: Fast Regression Test Suite (Option 1 + Variant A)
DESCRIPTION:
Verifies non-destructive hidden word storage (meta_hidden_words), un-stitching and
Word 0 head_meta transfer, Undo/Redo for hide/restore/restore-all, streaming locks,
.bws save/load persistence, downstream engine cleanliness, Variant A RMB context menu,
Option 1 transcript micro-markers (LTR/RTL/SBS), waveform bottom dashed cues + RMB
restore, HiddenWordsDialog, TitleBar transcript menu, 11-lang i18n parity, and
zero long dashes across all modified files.
"""

import json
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

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QPushButton, QScrollArea, QWidgetAction  # noqa: E402

import config  # noqa: E402
from engine.audio_engine import AudioEngine  # noqa: E402
from engine.waveform import WaveformPeaks  # noqa: E402
from gui.components.canvas.helpers import group_hidden_words_by_seam  # noqa: E402
from gui.components.titlebar import CustomTitleBar  # noqa: E402
from gui.components.transcription_canvas import TranscriptionCanvas  # noqa: E402
from gui.components.waveform_timeline import WaveformTimelineWidget  # noqa: E402
from gui.controllers.editor_stats_controller import EditorStatsController, rebuild_word_segments  # noqa: E402
from gui.dialogs.hidden_words_dialog import HiddenWordsDialog  # noqa: E402
from handlers.undo_manager import UndoManager  # noqa: E402
from osdoc import OSDoctor  # noqa: E402


class _MiniMainWindow(QMainWindow):
    def __init__(self, prefs=None):
        super().__init__()
        self.engine = AudioEngine(OSDoctor(), None)
        self._prefs = dict(prefs or {
            "view_mode": "segmented",
            "lang": "en",
            "mouse_lmb_mode": "text",
            "silence_cut": False,
            "silence_mark": False,
            "show_inaudible": True,
            "mark_inaudible": False,
            "show_typos": True,
            "auto_cut_colors": ["Violet"],
            "offset": 0.0,
            "show_word_bounds": True,
            "show_hidden_word_markers": True,
            "shortcuts": {"jump_to_word": "opt_ctrl_rmb"},
        })
        self.engine.load_preferences = lambda: dict(self._prefs)

        def _save_prefs(d):
            self._prefs.update(d or {})

        self.engine.save_preferences = _save_prefs
        self.lang = "en"
        self.segments_data = []
        self._chapters = []
        self._current_chapter_idx = 0
        self._is_live_transcribing = False
        self.show_hidden_start = False
        self.temp_statuses = []
        self.sync_menu_calls = 0
        self.jump_calls = []

        self.scroll_area = QScrollArea(self)
        self.text_canvas = TranscriptionCanvas(main_window=self, parent=self.scroll_area)
        self.scroll_area.setWidget(self.text_canvas)
        self.text_canvas.resize(760, 240)
        self.waveform_timeline = WaveformTimelineWidget(parent=self, main_window=self)
        self.waveform_timeline.resize(760, 140)
        self.undo_manager = UndoManager(self, self.text_canvas)
        self.stats_ctrl = EditorStatsController(self)

        class _Btn:
            def __init__(self, sid):
                self._sid = sid

            def property(self, name):
                return self._sid if name == "status_id" else None

        class _Grp:
            def checkedButton(self):
                return _Btn("bad")

        class _Tgl:
            def __init__(self, v=True):
                self._v = v

            def isChecked(self):
                return self._v

        self.marker_btn_group = _Grp()
        self.tgl_show_inaudible = _Tgl(True)
        self.tgl_mark_inaudible = _Tgl(False)
        self.tgl_show_typos = _Tgl(True)
        self.tgl_silence_cut = _Tgl(False)
        self.tgl_silence_mark = _Tgl(False)
        self.color_cut_buttons = {"Violet": _Tgl(True)}
        self.autosave_scheduled = 0

        class _Autosave:
            def __init__(self, outer):
                self._outer = outer

            def schedule(self, _fn):
                self._outer.autosave_scheduled += 1

        self.autosave_manager = _Autosave(self)

    def txt(self, key, default=""):
        val = config.get_trans(key, self.lang)
        return val if (val and val != key) else default

    def _calculate_visual_layer(self, word_obj: dict) -> str:
        base = word_obj.get("manual_status")
        if base is None:
            if word_obj.get("_is_hallucination") or word_obj.get("is_bad"):
                base = "bad"
            elif word_obj.get("algo_status") == "repeat":
                base = "repeat"
            else:
                base = "normal"
        word_obj["status"] = base
        word_obj["selected"] = base in ("bad", "repeat", "typo", "inaudible")
        return base

    def _get_clean_words_data(self):
        return [{k: v for k, v in w.items() if not str(k).startswith("_")} for w in self.text_canvas.words_data]

    def _build_autosave_payload(self):
        return {"words_data": self._get_clean_words_data()}, {}

    def _rebuild_segments_and_refresh_editor(self):
        words = self.text_canvas.words_data or []
        self.segments_data = rebuild_word_segments(words)
        self.text_canvas.recalculate_layout()
        self.text_canvas.update()
        self.waveform_timeline.set_words_data(words)

    def _show_temporary_status(self, msg, duration_ms=4000):
        self.temp_statuses.append((msg, duration_ms))

    def _sync_transcript_menu_state(self):
        self.sync_menu_calls += 1

    def _set_show_hidden_word_markers(self, enabled: bool):
        self._prefs["show_hidden_word_markers"] = bool(enabled)
        self.text_canvas.invalidate_font_cache()
        self.text_canvas._calculate_layout()
        self.text_canvas.update()
        self._sync_transcript_menu_state()

    def _jump_playhead(self, ts):
        self.jump_calls.append(ts)


def _sample_words():
    return [
        {
            "id": 0, "text": "One", "word": "One",
            "start": 1.0, "end": 1.4, "anchor_start": 1.0,
            "type": "word", "status": "normal", "algo_status": "normal",
            "is_segment_start": True, "seg_start": 1.0, "seg_end": 4.0,
            "meta_asr_version": 2, "clips_info": [{"name": "clip1"}], "proxy_video_path": "/tmp/p.mp4",
        },
        {
            "id": 1, "text": "two", "word": "two",
            "start": 1.4, "end": 2.0, "anchor_start": 1.4,
            "type": "word", "status": "normal", "algo_status": "normal",
            "is_segment_start": False, "seg_start": 1.0, "seg_end": 4.0,
        },
        {
            "id": 2, "text": "three", "word": "three",
            "start": 2.0, "end": 2.6, "anchor_start": 2.0,
            "type": "word", "status": "normal", "algo_status": "normal",
            "is_segment_start": False, "seg_start": 1.0, "seg_end": 4.0,
        },
        {
            "id": 3, "text": "four", "word": "four",
            "start": 2.6, "end": 3.2, "anchor_start": 2.6,
            "type": "word", "status": "normal", "algo_status": "normal",
            "is_segment_start": False, "seg_start": 1.0, "seg_end": 4.0,
        },
        {
            "id": 4, "text": "five", "word": "five",
            "start": 3.2, "end": 4.0, "anchor_start": 3.2,
            "type": "word", "status": "normal", "algo_status": "normal",
            "is_segment_start": True, "seg_start": 3.2, "seg_end": 4.0,
        },
    ]


class TestHiddenWordsRestore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_mw(self, prefs=None):
        mw = _MiniMainWindow(prefs=prefs)
        mw.text_canvas.words_data = _sample_words()
        mw._rebuild_segments_and_refresh_editor()
        return mw

    def test_hide_and_restore_single_adjacent_and_word0_head_meta(self):
        mw = self._make_mw()
        canvas = mw.text_canvas

        # Hide middle word "two" -> prev "One" stitched to 2.0
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "three", "four", "five"])
        self.assertAlmostEqual(canvas.words_data[0]["end"], 2.0, places=4)
        self.assertTrue(canvas.words_data[0].get("manual_edited_end"))
        self.assertTrue(mw.temp_statuses)
        hidden = canvas.get_hidden_words()
        self.assertEqual(len(hidden), 1)
        self.assertEqual(hidden[0]["text"], "two")
        # Archived word must not carry head-level metadata or transient _* keys (except _is_hallucination)
        arch_w = hidden[0]["words"][0]
        self.assertNotIn("meta_asr_version", arch_w)
        self.assertNotIn("clips_info", arch_w)
        self.assertNotIn("_rect", arch_w)

        # Hide adjacent word "three" -> prev "One" stitched to 2.6
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "four", "five"])
        self.assertAlmostEqual(canvas.words_data[0]["end"], 2.6, places=4)
        self.assertEqual(len(canvas.get_hidden_words()), 2)

        # Hide Word 0 "One" -> head_meta (including meta_hidden_words!) transfers to "four"
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[0]))
        self.assertEqual([w["text"] for w in canvas.words_data], ["four", "five"])
        head = canvas.words_data[0]
        self.assertEqual(head.get("meta_asr_version"), 2)
        self.assertEqual(head.get("clips_info"), [{"name": "clip1"}])
        self.assertEqual(head.get("proxy_video_path"), "/tmp/p.mp4")
        self.assertTrue(head.get("is_segment_start"))
        self.assertEqual(len(canvas.get_hidden_words()), 3)
        self.assertAlmostEqual(head["start"], 1.0, places=4)

        # Restore all in ONE Undo snapshot -> exact original words, bounds, and head_meta ownership!
        undo_depth_before = len(mw.undo_manager.undo_stack)
        restored = canvas.restore_all_hidden_words()
        self.assertEqual(restored, 3)
        self.assertEqual(len(mw.undo_manager.undo_stack), undo_depth_before + 1)
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "two", "three", "four", "five"])
        self.assertEqual(canvas.get_hidden_words(), [])
        self.assertNotIn("meta_hidden_words", canvas.words_data[0])
        self.assertAlmostEqual(canvas.words_data[0]["end"], 1.4, places=4)
        self.assertAlmostEqual(canvas.words_data[1]["start"], 1.4, places=4)
        self.assertAlmostEqual(canvas.words_data[3]["start"], 2.6, places=4)
        self.assertFalse(canvas.words_data[0].get("manual_edited_end", False))
        self.assertFalse(canvas.words_data[3].get("manual_edited_start", False))
        self.assertEqual(canvas.words_data[0].get("meta_asr_version"), 2)
        self.assertNotIn("meta_asr_version", canvas.words_data[3])
        self.assertTrue(canvas.words_data[0].get("is_segment_start"))
        self.assertFalse(canvas.words_data[3].get("is_segment_start"))

        # Single Ctrl+Z undoes Restore All cleanly!
        mw.undo_manager.undo()
        self.assertEqual([w["text"] for w in canvas.words_data], ["four", "five"])
        self.assertEqual(len(canvas.get_hidden_words()), 3)

        # Redo brings all 5 words back
        mw.undo_manager.redo()
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "two", "three", "four", "five"])

    def test_single_restore_undo_streaming_lock_and_hallucination_preserved(self):
        mw = self._make_mw()
        canvas = mw.text_canvas
        canvas.words_data[2]["_is_hallucination"] = True
        canvas.words_data[2]["is_bad"] = True

        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[2]))
        entry_id = canvas.get_hidden_words()[0]["id"]
        self.assertTrue(canvas.get_hidden_words()[0]["words"][0].get("_is_hallucination"))

        # Streaming lock blocks both hide and restore
        mw._is_live_transcribing = True
        self.assertFalse(canvas.delete_word_from_transcript(canvas.words_data[1]))
        self.assertFalse(canvas.restore_hidden_word(entry_id))
        self.assertEqual(canvas.restore_all_hidden_words(), 0)
        mw._is_live_transcribing = False

        # Restore single word and undo/redo it
        self.assertTrue(canvas.restore_hidden_word(entry_id))
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "two", "three", "four", "five"])
        self.assertTrue(canvas.words_data[2].get("_is_hallucination"))
        self.assertEqual(canvas.get_hidden_words(), [])

        mw.undo_manager.undo()
        self.assertEqual(len(canvas.get_hidden_words()), 1)
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "two", "four", "five"])

        mw.undo_manager.redo()
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "two", "three", "four", "five"])

    def test_bws_roundtrip_and_downstream_cleanliness(self):
        mw = self._make_mw()
        canvas = mw.text_canvas
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))

        # Downstream plaintext and timeline structure completely ignore hidden word "two"
        txt_out = mw.stats_ctrl.build_transcript_plaintext()
        self.assertNotIn("two", txt_out)
        self.assertIn("One", txt_out)
        self.assertIn("three", txt_out)

        surv, _cuts = mw.engine.calculate_timeline_structure_with_cuts(
            canvas.words_data, 24.0, mw._prefs
        )
        self.assertTrue(all(w.get("text") != "two" for w in surv))

        # .bws save/load persistence roundtrip keeps meta_hidden_words intact
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "hidden_test.bws")
            clean = mw._get_clean_words_data()
            mw.engine.save_project_state(p, {"words_data": clean})
            loaded, _ = mw.engine.load_project_state(p)
            lw = loaded["words_data"]
            self.assertEqual(len(lw[0].get("meta_hidden_words", [])), 1)
            self.assertEqual(lw[0]["meta_hidden_words"][0]["text"], "two")

            # Restore works even after fresh load from disk
            canvas.load_data(lw)
            eid = canvas.get_hidden_words()[0]["id"]
            self.assertTrue(canvas.restore_hidden_word(eid))
            self.assertIn("two", [w["text"] for w in canvas.words_data])

    def test_variant_a_word_context_menu_structure(self):
        mw = self._make_mw()
        menu = mw.text_canvas.build_word_context_menu(mw.text_canvas.words_data[1])
        actions = menu.actions()

        # First action is non-clickable QWidgetAction section header
        self.assertIsInstance(actions[0], QWidgetAction)
        self.assertFalse(actions[0].isEnabled())
        hdr = actions[0].defaultWidget()
        self.assertIsInstance(hdr, QLabel)
        self.assertIn("TEXT CORRECTION", hdr.text().upper())

        data_order = [a.data() for a in actions if a.data()]
        self.assertEqual(data_order, ["edit", "split", "delete", "jump"])
        del_act = next(a for a in actions if a.data() == "delete")
        self.assertEqual(del_act.text(), "Hide from text (keeps audio)")
        self.assertFalse(del_act.icon().isNull())

    def test_option1_seam_grouping_ltr_rtl_sbs_markers_and_drag_isolation(self):
        mw = self._make_mw()
        canvas = mw.text_canvas

        # Group two adjacent hidden words into ONE seam marker
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        groups = group_hidden_words_by_seam(canvas._cached_visible_words, canvas.get_hidden_words())
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["entries"]), 2)
        self.assertEqual(len(canvas._hidden_marker_hitboxes), 1)
        # Never inject fake words into _cached_visible_words!
        self.assertEqual([w["text"] for w in canvas._cached_visible_words], ["One", "four", "five"])

        # Hover marker -> updates _hovered_hidden_marker_idx & cursor
        marker = canvas._hidden_marker_hitboxes[0]
        m_pt = marker["rect"].center()
        ev_move = QMouseEvent(
            QMouseEvent.Type.MouseMove,
            QPointF(m_pt), QPointF(m_pt), Qt.NoButton, Qt.NoButton, Qt.NoModifier,
        )
        canvas.mouseMoveEvent(ev_move)
        self.assertEqual(canvas._hovered_hidden_marker_idx, 0)
        self.assertEqual(canvas.cursor().shape(), Qt.PointingHandCursor)

        # Build marker menu -> offers Restore all here (2) + individual + Hide markers in text
        m_menu = canvas.build_hidden_marker_menu(marker)
        m_data = [a.data() for a in m_menu.actions() if a.data()]
        self.assertEqual(m_data[0], "restore_seam_all")
        self.assertEqual(m_data[-1], "hide_markers")
        self.assertEqual(sum(1 for d in m_data if isinstance(d, tuple) and d[0] == "restore"), 2)

        # Leave resets hover cleanly
        canvas._clear_hidden_marker_hover()
        self.assertEqual(canvas._hovered_hidden_marker_idx, -1)

        # LMB text drag across marker completely ignores marker and marks only real words
        w0_pt = canvas.words_data[0]["_rect"].center()
        w1_pt = canvas.words_data[1]["_rect"].center()
        QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, w0_pt)
        ev_drag = QMouseEvent(
            QMouseEvent.Type.MouseMove,
            QPointF(w1_pt), QPointF(w1_pt), Qt.NoButton, Qt.LeftButton, Qt.NoModifier,
        )
        canvas.mouseMoveEvent(ev_drag)
        QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, w1_pt)
        self.assertEqual(canvas.words_data[0].get("manual_status"), "bad")
        self.assertEqual(canvas.words_data[1].get("manual_status"), "bad")
        self.assertEqual(len(canvas.get_hidden_words()), 2)

        # Toggle markers OFF hides hitboxes without deleting hidden words
        mw._set_show_hidden_word_markers(False)
        self.assertEqual(len(canvas._hidden_marker_hitboxes), 0)
        self.assertEqual(len(canvas.get_hidden_words()), 2)
        mw._set_show_hidden_word_markers(True)
        self.assertEqual(len(canvas._hidden_marker_hitboxes), 1)

        # RTL layout keeps marker cleanly inside canvas bounds
        mw._prefs["lang"] = "ar"
        canvas.invalidate_font_cache()
        canvas._calculate_layout()
        self.assertEqual(len(canvas._hidden_marker_hitboxes), 1)
        rtl_cx = canvas._hidden_marker_hitboxes[0]["cx"]
        self.assertTrue(0 <= rtl_cx <= canvas.width())

        # SBS layout keeps marker cleanly inside right transcript column
        mw._prefs["lang"] = "en"
        canvas.invalidate_font_cache()
        canvas.is_sbs_mode = True
        canvas.sbs_rows = [{
            "script_text": "One four five",
            "transcript_tokens": [
                {"original_word": w, "start": w["start"], "end": w["end"], "text": w["text"]}
                for w in canvas.words_data
            ],
        }]
        canvas._calculate_layout()
        self.assertEqual(len(canvas._hidden_marker_hitboxes), 1)
        self.assertGreaterEqual(canvas._hidden_marker_hitboxes[0]["cx"], canvas.width() // 2)

    def test_waveform_bottom_dashed_cue_and_rmb_restore(self):
        mw = self._make_mw()
        peaks = WaveformPeaks(
            peaks_min=np.full(1000, -0.5, dtype=np.float32),
            peaks_max=np.full(1000, 0.5, dtype=np.float32),
            peaks_rms=np.full(1000, 0.4, dtype=np.float32),
            duration=5.0,
            points_per_second=200,
        )
        wt = mw.waveform_timeline
        wt.set_waveform_data(peaks, clip_name="Hidden Cue Test")
        self.assertTrue(mw.text_canvas.delete_word_from_transcript(mw.text_canvas.words_data[1]))
        wt.set_words_data(mw.text_canvas.words_data)
        wt.resize(760, 140)
        # Force a paint pass to populate _hidden_word_hitboxes
        _pm = wt.grab()
        self.assertEqual(len(wt._hidden_word_hitboxes), 1)
        hid_rect, hid_entry = wt._hidden_word_hitboxes[0]
        # Positioned along bottom edge of clip ribbon
        clip_r = wt._get_clip_rect()
        self.assertGreaterEqual(hid_rect.bottom(), clip_r.bottom() - 4.0)

        # RMB context menu over hidden entry offers Restore action
        menu = wt.build_boundary_context_menu(hidden_entry=hid_entry)
        rest_act = next(a for a in menu.actions() if a.data() == "restore_hidden_word")
        self.assertTrue(rest_act.isEnabled())
        rest_act.trigger()
        self.assertEqual(mw.text_canvas.get_hidden_words(), [])
        self.assertIn("two", [w["text"] for w in mw.text_canvas.words_data])

    def test_hidden_words_dialog_and_titlebar_transcript_menu(self):
        mw = self._make_mw()
        tb = CustomTitleBar(mw, "en", parent=mw)
        mw.setMenuWidget(tb)
        canvas = mw.text_canvas

        # Count == 0 -> menu item disabled
        cnt0, show0, locked0 = tb._get_transcript_hidden_state()
        self.assertEqual((cnt0, show0, locked0), (0, True, False))

        # Hide two words
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[2]))
        cnt2, show2, locked2 = tb._get_transcript_hidden_state()
        self.assertEqual((cnt2, show2, locked2), (2, True, False))

        # Open dialog, verify rows, Show, Restore single, and Restore all
        dlg = HiddenWordsDialog(mw, parent=mw)
        self.assertEqual(len(dlg._row_buttons), 2)
        first_id, btn_show, btn_rest = dlg._row_buttons[0]
        btn_show.click()
        self.assertIsNotNone(canvas._located_word_id)
        btn_rest.click()
        self.app.processEvents()
        self.assertEqual(len(canvas.get_hidden_words()), 1)
        self.assertEqual(len(dlg._row_buttons), 1)
        dlg.btn_restore_all.click()
        self.app.processEvents()
        self.assertEqual(len(canvas.get_hidden_words()), 0)
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "two", "three", "four", "five"])

    def test_i18n_parity_and_zero_long_dashes(self):
        i18n_dir = SRC_DIR / "i18n"
        files = sorted(i18n_dir.glob("*.json"))
        self.assertEqual(len(files), 11)
        loaded = {fp.stem: json.loads(fp.read_text(encoding="utf-8")) for fp in files}
        base_keys = set(loaded["en"].keys())
        new_keys = {
            "ctx_delete_word", "ctx_section_text_correction", "tt_hide_word_from_text",
            "msg_word_hidden_from_text", "msg_hidden_words_restored_all",
            "tt_hidden_marker_single", "tt_hidden_marker_multi", "tt_waveform_hidden_word",
            "ctx_hidden_header", "ctx_restore_word", "ctx_restore_word_ts",
            "ctx_restore_all_here", "ctx_hide_hidden_markers",
            "titlebar_hidden_words", "titlebar_show_hidden_markers",
            "dlg_hidden_words_title", "dlg_hidden_words_subtitle", "dlg_hidden_words_empty",
            "btn_show_hidden_word", "btn_restore_hidden_word", "btn_restore_all_hidden",
            "btn_close_dialog",
        }
        self.assertTrue(new_keys.issubset(base_keys))
        for lang, data in loaded.items():
            self.assertEqual(set(data.keys()), base_keys, f"i18n key mismatch in {lang}")
            for k in new_keys:
                self.assertNotIn("\u2014", data[k], f"em-dash in {lang}.{k}")
                self.assertNotIn("\u2013", data[k], f"en-dash in {lang}.{k}")
        for rel in (
            "src/gui/components/canvas/__init__.py",
            "src/gui/components/canvas/helpers.py",
            "src/gui/components/canvas/inline_edit.py",
            "src/gui/components/canvas/layout.py",
            "src/gui/components/canvas/painter.py",
            "src/gui/components/canvas/interaction.py",
            "src/gui/components/transcription_canvas.py",
            "src/gui/components/waveform_timeline.py",
            "src/gui/controllers/editor_stats_controller.py",
            "src/gui/dialogs/__init__.py",
            "src/gui/main_window.py",
            "src/gui/utils.py",
            "src/gui/dialogs/hidden_words_dialog.py",
            "src/gui/components/titlebar.py",
            "src/config/settings_defaults.py",
            "tests/test_hidden_words_restore.py",
            "tests/test_waveform_word_editing.py",
        ):
            content = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("\u2014", content, f"em-dash in {rel}")
            self.assertNotIn("\u2013", content, f"en-dash in {rel}")

        # Verify proper native diacritics in DE, ES, FR, PT, and PL
        self.assertIn("unverändert", loaded["de"]["msg_word_hidden_from_text"])
        self.assertIn("drücken", loaded["de"]["msg_word_hidden_from_text"])
        self.assertIn("Wörter", loaded["de"]["dlg_hidden_words_title"] + " " + loaded["de"]["dlg_hidden_words_subtitle"])
        self.assertIn("Schließen", loaded["de"]["btn_close_dialog"])
        self.assertIn("alucinación", loaded["es"]["tt_hide_word_from_text"])
        self.assertIn("oída", loaded["es"]["tt_hide_word_from_text"])
        self.assertIn("transcripción", loaded["es"]["dlg_hidden_words_title"])
        self.assertIn("aquí", loaded["es"]["ctx_restore_all_here"])
        self.assertIn("vidéo", loaded["fr"]["tt_hide_word_from_text"])
        self.assertIn("inchangé", loaded["fr"]["msg_word_hidden_from_text"])
        self.assertIn("repère", loaded["fr"]["msg_word_hidden_from_text"])
        self.assertIn("masqués", loaded["fr"]["titlebar_hidden_words"])
        self.assertIn("mantém", loaded["pt"]["ctx_delete_word"])
        self.assertIn("alucinação", loaded["pt"]["tt_hide_word_from_text"])
        self.assertIn("transcrição", loaded["pt"]["dlg_hidden_words_title"])
        self.assertIn("áudio", loaded["pt"]["msg_word_hidden_from_text"])
        self.assertEqual(
            loaded["pl"]["msg_word_hidden_from_text"],
            "Ukryto tylko w tekście (audio bez zmian) - kliknij znacznik lub naciśnij Ctrl+Z, aby przywrócić",
        )
        self.assertEqual(
            loaded["pl"]["msg_hidden_words_restored_all"],
            "Przywrócono ukryte słowa do transkryptu ({count})",
        )
        self.assertEqual(loaded["pl"]["dlg_hidden_words_title"], "Ukryte w transkrypcie")

        # Thin facade invariant on transcription_canvas.py
        tc_lines = len((ROOT / "src/gui/components/transcription_canvas.py").read_text(encoding="utf-8").splitlines())
        self.assertLess(tc_lines, 400)

    def test_repro1_word0_out_of_order_forward_and_reverse_restore(self):
        # Forward restore: hide One, hide two, restore One FIRST, restore two SECOND
        mw = self._make_mw()
        canvas = mw.text_canvas
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[0]))  # hide One
        h1_id = canvas.get_hidden_words()[0]["id"]
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[0]))  # hide two
        h2_id = next(e["id"] for e in canvas.get_hidden_words() if e["text"] == "two")
        # H2 must store TRUE un-stitched start=1.4 (not absorbed 1.0)
        h2_entry = next(e for e in canvas.get_hidden_words() if e["id"] == h2_id)
        self.assertAlmostEqual(h2_entry["start"], 1.4, places=4)
        self.assertAlmostEqual(h2_entry["end"], 2.0, places=4)

        # Restore H1 (One) FIRST
        self.assertTrue(canvas.restore_hidden_word(h1_id))
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "three", "four", "five"])
        for w in canvas.words_data:
            self.assertLessEqual(w["start"], w["end"], f"negative duration on {w}")
        self.assertAlmostEqual(canvas.words_data[0]["start"], 1.0, places=4)
        # Canonical left-owner invariant: One absorbs interior hidden word two (1.4-2.0) while three reverts to 2.0
        self.assertAlmostEqual(canvas.words_data[0]["end"], 2.0, places=4)
        self.assertAlmostEqual(canvas.words_data[1]["start"], 2.0, places=4)
        self.assertFalse(canvas.words_data[1].get("manual_edited_start", False))
        self.assertTrue(canvas.words_data[0].get("is_segment_start"))
        self.assertFalse(canvas.words_data[1].get("is_segment_start"))

        # Restore H2 (two) SECOND
        self.assertTrue(canvas.restore_hidden_word(h2_id))
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "two", "three", "four", "five"])
        self.assertAlmostEqual(canvas.words_data[0]["start"], 1.0, places=4)
        self.assertAlmostEqual(canvas.words_data[0]["end"], 1.4, places=4)
        self.assertAlmostEqual(canvas.words_data[1]["start"], 1.4, places=4)
        self.assertAlmostEqual(canvas.words_data[1]["end"], 2.0, places=4)
        self.assertAlmostEqual(canvas.words_data[2]["start"], 2.0, places=4)
        self.assertAlmostEqual(canvas.words_data[2]["end"], 2.6, places=4)
        self.assertFalse(canvas.words_data[2].get("manual_edited_start", False))
        self.assertNotIn("orig_start", canvas.words_data[2])
        self.assertFalse(canvas.words_data[2].get("manual_time_edited", False))
        self.assertFalse(canvas.words_data[0].get("manual_edited_end", False))
        self.assertNotIn("orig_end", canvas.words_data[0])
        self.assertFalse(canvas.words_data[0].get("manual_time_edited", False))
        self.assertEqual(canvas.get_hidden_words(), [])

        # Reverse restore of Word 0: hide One, hide two, restore two FIRST, restore One SECOND
        mw2 = self._make_mw()
        c2 = mw2.text_canvas
        self.assertTrue(c2.delete_word_from_transcript(c2.words_data[0]))  # hide One
        r1_id = c2.get_hidden_words()[0]["id"]
        self.assertTrue(c2.delete_word_from_transcript(c2.words_data[0]))  # hide two
        r2_id = next(e["id"] for e in c2.get_hidden_words() if e["text"] == "two")

        self.assertTrue(c2.restore_hidden_word(r2_id))
        self.assertEqual([w["text"] for w in c2.words_data], ["two", "three", "four", "five"])
        for w in c2.words_data:
            self.assertLessEqual(w["start"], w["end"], f"negative duration on {w}")
        self.assertAlmostEqual(c2.words_data[0]["start"], 1.0, places=4)
        self.assertAlmostEqual(c2.words_data[1]["start"], 2.0, places=4)
        self.assertTrue(c2.words_data[0].get("is_segment_start"))
        self.assertFalse(c2.words_data[1].get("is_segment_start"))

        self.assertTrue(c2.restore_hidden_word(r1_id))
        self.assertEqual([w["text"] for w in c2.words_data], ["One", "two", "three", "four", "five"])
        self.assertAlmostEqual(c2.words_data[1]["start"], 1.4, places=4)
        self.assertFalse(c2.words_data[1].get("manual_edited_start", False))
        self.assertNotIn("orig_start", c2.words_data[1])
        self.assertFalse(c2.words_data[1].get("manual_time_edited", False))
        self.assertTrue(c2.words_data[0].get("is_segment_start"))
        self.assertFalse(c2.words_data[1].get("is_segment_start"))

    def test_repro2_middle_out_of_order_restore_and_no_stale_manual_flags(self):
        # Hide three, hide two, restore three FIRST, restore two SECOND
        mw = self._make_mw()
        canvas = mw.text_canvas
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[2]))  # hide three
        h1_id = canvas.get_hidden_words()[0]["id"]
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))  # hide two
        h2_id = next(e["id"] for e in canvas.get_hidden_words() if e["text"] == "two")
        h2_entry = next(e for e in canvas.get_hidden_words() if e["id"] == h2_id)
        self.assertAlmostEqual(h2_entry["start"], 1.4, places=4)
        self.assertAlmostEqual(h2_entry["end"], 2.0, places=4)

        self.assertTrue(canvas.restore_hidden_word(h1_id))
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "three", "four", "five"])
        for w in canvas.words_data:
            self.assertLessEqual(w["start"], w["end"], f"negative duration on {w}")
        # One shrinks to 2.0 (still covering hidden two 1.4-2.0 cleanly, no overlap with three 2.0-2.6)
        self.assertAlmostEqual(canvas.words_data[0]["end"], 2.0, places=4)
        self.assertAlmostEqual(canvas.words_data[1]["start"], 2.0, places=4)

        self.assertTrue(canvas.restore_hidden_word(h2_id))
        self.assertEqual([w["text"] for w in canvas.words_data], ["One", "two", "three", "four", "five"])
        self.assertAlmostEqual(canvas.words_data[0]["start"], 1.0, places=4)
        self.assertAlmostEqual(canvas.words_data[0]["end"], 1.4, places=4)
        self.assertAlmostEqual(canvas.words_data[1]["start"], 1.4, places=4)
        self.assertAlmostEqual(canvas.words_data[1]["end"], 2.0, places=4)
        self.assertAlmostEqual(canvas.words_data[2]["start"], 2.0, places=4)
        self.assertAlmostEqual(canvas.words_data[2]["end"], 2.6, places=4)
        self.assertFalse(canvas.words_data[0].get("manual_edited_end", False))
        self.assertNotIn("orig_end", canvas.words_data[0])
        self.assertFalse(canvas.words_data[0].get("manual_time_edited", False))
        self.assertFalse(canvas.words_data[1].get("manual_edited_end", False))
        self.assertNotIn("orig_end", canvas.words_data[1])
        self.assertEqual(canvas.get_hidden_words(), [])

    def test_neighbor_had_is_segment_start_preserved_on_restore(self):
        # Case A: middle word four (seg=True) hidden before five (also seg=True)
        mw = self._make_mw()
        canvas = mw.text_canvas
        canvas.words_data[3]["is_segment_start"] = True
        canvas.words_data[4]["is_segment_start"] = True
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[3]))
        hid = canvas.get_hidden_words()[0]["id"]
        self.assertTrue(canvas.get_hidden_words()[0].get("neighbor_had_is_segment_start"))
        self.assertTrue(canvas.restore_hidden_word(hid))
        self.assertTrue(canvas.words_data[3].get("is_segment_start"))
        self.assertTrue(canvas.words_data[4].get("is_segment_start"))

        # Case B: Word 0 One (seg=True) hidden before two (also seg=True)
        mw2 = self._make_mw()
        c2 = mw2.text_canvas
        c2.words_data[0]["is_segment_start"] = True
        c2.words_data[1]["is_segment_start"] = True
        self.assertTrue(c2.delete_word_from_transcript(c2.words_data[0]))
        hid2 = c2.get_hidden_words()[0]["id"]
        self.assertTrue(c2.get_hidden_words()[0].get("neighbor_had_is_segment_start"))
        self.assertTrue(c2.restore_hidden_word(hid2))
        self.assertTrue(c2.words_data[0].get("is_segment_start"))
        self.assertTrue(c2.words_data[1].get("is_segment_start"))

    def test_marker_breathing_gap_and_non_overlapping_hitbox(self):
        mw = self._make_mw()
        canvas = mw.text_canvas
        w0_right_before = canvas.words_data[0]["_rect"].right()
        w2_left_before = canvas.words_data[1]["_rect"].left()
        base_gap = w2_left_before - w0_right_before

        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))  # hide two
        self.assertEqual(len(canvas._hidden_marker_hitboxes), 1)
        marker = canvas._hidden_marker_hitboxes[0]
        r_one = canvas.words_data[0]["_rect"]
        r_three = canvas.words_data[1]["_rect"]
        seam_gap = r_three.left() - r_one.right()
        self.assertGreaterEqual(seam_gap, base_gap + config.S(6))
        # Marker hitbox strictly inside gap and never overlaps edges of One or three
        self.assertGreater(marker["rect"].left(), r_one.right())
        self.assertLess(marker["rect"].right(), r_three.left())
        self.assertEqual(canvas._hit_hidden_marker_idx(QPoint(r_one.right(), r_one.center().y())), -1)
        self.assertEqual(canvas._hit_hidden_marker_idx(QPoint(r_three.left(), r_three.center().y())), -1)
        self.assertEqual(canvas._hit_hidden_marker_idx(marker["rect"].center()), 0)

    def test_waveform_rmb_restore_disabled_when_canvas_streaming(self):
        mw = self._make_mw()
        peaks = WaveformPeaks(
            peaks_min=np.full(1000, -0.5, dtype=np.float32),
            peaks_max=np.full(1000, 0.5, dtype=np.float32),
            peaks_rms=np.full(1000, 0.4, dtype=np.float32),
            duration=5.0,
            points_per_second=200,
        )
        wt = mw.waveform_timeline
        wt.set_waveform_data(peaks, clip_name="Streaming Lock Test")
        self.assertTrue(mw.text_canvas.delete_word_from_transcript(mw.text_canvas.words_data[1]))
        hidden_entry = mw.text_canvas.get_hidden_words()[0]

        mw._is_live_transcribing = False
        mw.text_canvas._is_streaming = True
        menu = wt.build_boundary_context_menu(hidden_entry=hidden_entry)
        rest_act = next(a for a in menu.actions() if a.data() == "restore_hidden_word")
        self.assertFalse(rest_act.isEnabled())
        mw.text_canvas._is_streaming = False

    def test_repro_a_hide_two_then_one_seam_grouping_and_restore(self):
        # Repro A: hide two -> hide One -> seam groups BOTH before three -> restore two -> restore One
        mw = self._make_mw()
        canvas = mw.text_canvas
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))  # hide two
        two_id = next(e["id"] for e in canvas.get_hidden_words() if e["text"] == "two")
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[0]))  # hide One
        one_id = next(e["id"] for e in canvas.get_hidden_words() if e["text"] == "One")

        # Archived One must carry its clean un-stitched span (1.0, 1.4), NOT (1.0, 2.0)
        one_entry = next(e for e in canvas.get_hidden_words() if e["id"] == one_id)
        self.assertAlmostEqual(one_entry["start"], 1.0, places=4)
        self.assertAlmostEqual(one_entry["end"], 1.4, places=4)
        self.assertNotIn("hidden_stitch_orig_end", one_entry["words"][0])

        # Seam grouping uses three's natural un-stitched start (2.0), so BOTH group before three
        groups = group_hidden_words_by_seam(canvas._cached_visible_words, canvas.get_hidden_words())
        self.assertEqual(
            [
                (
                    g["prev_word"]["text"] if g["prev_word"] else None,
                    g["next_word"]["text"] if g["next_word"] else None,
                    [e["text"] for e in g["entries"]],
                )
                for g in groups
            ],
            [(None, "three", ["One", "two"])],
        )

        # Restore two first: two takes leading stitch (1.0-2.0), three un-stitches cleanly back to 2.0
        self.assertTrue(canvas.restore_hidden_word(two_id))
        self.assertEqual(
            [(w["text"], round(w["start"], 4), round(w["end"], 4)) for w in canvas.words_data],
            [("two", 1.0, 2.0), ("three", 2.0, 2.6), ("four", 2.6, 3.2), ("five", 3.2, 4.0)],
        )
        self.assertFalse(canvas.words_data[1].get("manual_edited_start", False))

        # Restore One second: exact original spans and chronological order
        self.assertTrue(canvas.restore_hidden_word(one_id))
        self.assertEqual(
            [(w["text"], round(w["start"], 4), round(w["end"], 4)) for w in canvas.words_data],
            [("One", 1.0, 1.4), ("two", 1.4, 2.0), ("three", 2.0, 2.6), ("four", 2.6, 3.2), ("five", 3.2, 4.0)],
        )
        self.assertTrue(canvas.words_data[0].get("is_segment_start"))
        self.assertFalse(canvas.words_data[1].get("is_segment_start"))
        self.assertFalse(canvas.words_data[2].get("is_segment_start"))
        self.assertEqual(canvas.get_hidden_words(), [])

    def test_repro_b_tail_out_of_order_restore_no_overlap(self):
        # Repro B: hide five -> hide four -> restore five -> restore four
        mw = self._make_mw()
        canvas = mw.text_canvas
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[4]))  # hide five
        five_id = next(e["id"] for e in canvas.get_hidden_words() if e["text"] == "five")
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[3]))  # hide four
        four_id = next(e["id"] for e in canvas.get_hidden_words() if e["text"] == "four")

        four_entry = next(e for e in canvas.get_hidden_words() if e["id"] == four_id)
        self.assertAlmostEqual(four_entry["start"], 2.6, places=4)
        self.assertAlmostEqual(four_entry["end"], 3.2, places=4)

        self.assertTrue(canvas.restore_hidden_word(five_id))
        self.assertEqual(
            [(w["text"], round(w["start"], 4), round(w["end"], 4)) for w in canvas.words_data],
            [("One", 1.0, 1.4), ("two", 1.4, 2.0), ("three", 2.0, 3.2), ("five", 3.2, 4.0)],
        )

        self.assertTrue(canvas.restore_hidden_word(four_id))
        self.assertEqual(
            [(w["text"], round(w["start"], 4), round(w["end"], 4)) for w in canvas.words_data],
            [("One", 1.0, 1.4), ("two", 1.4, 2.0), ("three", 2.0, 2.6), ("four", 2.6, 3.2), ("five", 3.2, 4.0)],
        )
        self.assertFalse(canvas.words_data[2].get("manual_edited_end", False))
        self.assertEqual(canvas.get_hidden_words(), [])

    def test_repro_c_manual_neighbor_edit_preserved_on_restore(self):
        # Repro C (P1 #3): hide two -> manually edit One.end=2.2 -> restore two -> One.end stays 2.2
        mw = self._make_mw()
        canvas = mw.text_canvas
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        two_id = canvas.get_hidden_words()[0]["id"]
        canvas.words_data[0]["end"] = 2.2
        canvas.words_data[0]["manual_edited_end"] = True

        self.assertTrue(canvas.restore_hidden_word(two_id))
        self.assertAlmostEqual(canvas.words_data[0]["end"], 2.2, places=4)
        self.assertTrue(canvas.words_data[0].get("manual_edited_end"))
        self.assertNotIn("hidden_stitch_orig_end", canvas.words_data[0])

    def test_tooltip_html_escape_and_titlebar_popup_width(self):
        # HTML escape for special tags in canvas marker tooltips
        mw = self._make_mw()
        canvas = mw.text_canvas
        canvas.words_data[1]["text"] = "<music>"
        canvas.words_data[1]["word"] = "<music>"
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        tip_txt = canvas._format_hidden_marker_tooltip(canvas._hidden_marker_hitboxes[0])
        self.assertIn("&lt;music&gt;", tip_txt)
        self.assertNotIn("<music>", tip_txt)

        # TitleBar transcript popup width stays deterministic and compact (< 400px)
        tb = CustomTitleBar(mw, "en", parent=mw)
        mw.setMenuWidget(tb)
        tb._show_transcript_menu()
        self.app.processEvents()
        popups = [w for w in tb.children() if w.__class__.__name__ == "QFrame" and w.isVisible()]
        self.assertTrue(popups)
        for pop in popups:
            self.assertLess(pop.width(), 400)
            pop.close()

    def _assert_hide_restore_permutations(self, mw, n, hide_seq, segs=None, check_archived_segs=None):
        import itertools

        def _make(count, seg_flags):
            out = []
            for i in range(count):
                s = round(1.0 + i * 0.6, 4)
                e = round(s + 0.6, 4)
                w = {
                    "id": i, "text": f"W{i}", "word": f"W{i}",
                    "start": s, "end": e, "anchor_start": s,
                    "type": "word", "status": "normal", "algo_status": "normal",
                    "is_segment_start": (seg_flags[i] if seg_flags else (i == 0)),
                    "seg_start": 1.0, "seg_end": round(1.0 + count * 0.6, 4),
                }
                if i == 0:
                    w["meta_asr_version"] = 2
                out.append(w)
            return out

        def _snap(ws):
            return [
                (
                    w["text"],
                    round(w["start"], 4),
                    round(w["end"], 4),
                    round(w.get("anchor_start", w["start"]), 4),
                    bool(w.get("is_segment_start", False)),
                    bool(w.get("manual_edited_start", False)),
                    bool(w.get("manual_edited_end", False)),
                    bool(w.get("manual_time_edited", False)),
                    "orig_start" in w,
                    "orig_end" in w,
                    "orig_anchor_start" in w,
                    any(k.startswith("hidden_stitch_") for k in w),
                )
                for w in ws
            ]

        canvas = mw.text_canvas
        expected = _snap(_make(n, segs))
        target_names = [f"W{i}" for i in hide_seq]
        for perm in itertools.permutations(target_names):
            canvas.words_data = _make(n, segs)
            mw._rebuild_segments_and_refresh_editor()
            for name in target_names:
                wobj = next(w for w in canvas.words_data if w["text"] == name)
                self.assertTrue(canvas.delete_word_from_transcript(wobj))
                for w in canvas.words_data:
                    self.assertLessEqual(w["start"], w["end"] + 1e-6)
            if check_archived_segs:
                hidden_map = {e["text"]: bool(e.get("was_seg_start", False)) for e in canvas.get_hidden_words()}
                for nm, exp_seg in check_archived_segs.items():
                    self.assertEqual(hidden_map[nm], exp_seg, f"archived was_seg_start mismatch for {nm}")
            for rname in perm:
                ent = next(e for e in canvas.get_hidden_words() if e["text"] == rname)
                self.assertTrue(canvas.restore_hidden_word(ent["id"]))
                for w in canvas.words_data:
                    self.assertLessEqual(w["start"], w["end"] + 1e-6)
            self.assertEqual(_snap(canvas.words_data), expected, f"hide={hide_seq} perm={perm}")
            self.assertEqual(canvas.get_hidden_words(), [])
            self.assertEqual(canvas.words_data[0].get("meta_asr_version"), 2)

    def test_word0_reverse_and_forward_all_permutations(self):
        mw = self._make_mw()
        # Round 3 P1 #1 repro: W2, W1, W0 hide -> all 6 restore permutations
        self._assert_hide_restore_permutations(mw, 6, [2, 1, 0])
        # Word 0 forward, Middle forward, Middle reverse -> all 6 restore permutations each
        self._assert_hide_restore_permutations(mw, 6, [0, 1, 2])
        self._assert_hide_restore_permutations(mw, 6, [1, 2, 3])
        self._assert_hide_restore_permutations(mw, 6, [3, 2, 1])

    def test_middle_seg_breaks_and_4word_consecutive_permutations(self):
        mw = self._make_mw()
        # Round 3 P2 #1 repro: inherited is_segment_start must not leak onto W2 when hiding W1, W2, W3
        self._assert_hide_restore_permutations(
            mw,
            5,
            [1, 2, 3],
            segs=[True, True, False, True, True],
            check_archived_segs={"W1": True, "W2": False, "W3": True},
        )
        # Also cover W1=T, W2=F, W3=F, W4=F so inherited flag clears cleanly across 3 hops
        self._assert_hide_restore_permutations(
            mw,
            5,
            [1, 2, 3],
            segs=[True, True, False, False, False],
            check_archived_segs={"W1": True, "W2": False, "W3": False},
        )
        # 4-word consecutive hides (all 24 restore permutations each)
        self._assert_hide_restore_permutations(mw, 6, [3, 2, 1, 0])
        self._assert_hide_restore_permutations(mw, 6, [0, 1, 2, 3])


    def test_context_menu_icons_present_and_vectors_valid(self):
        from gui.utils import get_vector_icon

        for icon_name in ("edit_pencil", "split_word", "waveform_bars", "eye_off", "restore"):
            ico = get_vector_icon(icon_name, size=14, color="#9aa4b2")
            self.assertFalse(ico.isNull(), f"Icon '{icon_name}' should not be null")
            pm = ico.pixmap(14, 14)
            self.assertFalse(pm.isNull(), f"Pixmap for '{icon_name}' should not be null")

        mw = self._make_mw()
        canvas = mw.text_canvas
        word_menu = canvas.build_word_context_menu(canvas.words_data[1])
        word_actions = [a for a in word_menu.actions() if not a.isSeparator() and not isinstance(a, QWidgetAction)]
        self.assertGreaterEqual(len(word_actions), 4)
        for act in word_actions:
            self.assertFalse(act.icon().isNull(), f"Word menu action '{act.text()}' missing icon")

        # Streaming locked hint also gets lock_closed icon
        mw._is_live_transcribing = True
        locked_menu = canvas.build_word_context_menu(canvas.words_data[1])
        locked_actions = [a for a in locked_menu.actions() if not a.isSeparator() and not isinstance(a, QWidgetAction)]
        for act in locked_actions:
            self.assertFalse(act.icon().isNull(), f"Locked menu action '{act.text()}' missing icon")
        mw._is_live_transcribing = False

        # Marker menu actions (single and multi-entry)
        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        marker = canvas._hidden_marker_hitboxes[0]
        m_menu = canvas.build_hidden_marker_menu(marker)
        m_actions = [a for a in m_menu.actions() if not a.isSeparator() and not isinstance(a, QWidgetAction)]
        self.assertGreaterEqual(len(m_actions), 2)
        for act in m_actions:
            self.assertFalse(act.icon().isNull(), f"Marker menu action '{act.text()}' missing icon")

        self.assertTrue(canvas.delete_word_from_transcript(canvas.words_data[1]))
        marker_multi = canvas._hidden_marker_hitboxes[0]
        mm_menu = canvas.build_hidden_marker_menu(marker_multi)
        mm_actions = [a for a in mm_menu.actions() if not a.isSeparator() and not isinstance(a, QWidgetAction)]
        self.assertGreaterEqual(len(mm_actions), 4)
        for act in mm_actions:
            self.assertFalse(act.icon().isNull(), f"Multi-marker menu action '{act.text()}' missing icon")


if __name__ == "__main__":
    unittest.main()
