#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Point 8 Cementing Regression Tests:
- Tempo-aware hallucination cleaning (ASR v2) & user Gumka/color override immunity (Decision 4A)
- Smart sentence chunking (closing quotes/brackets, CJK, ellipsis exclusion) & empty/all-filler safety
- Standalone repeat/stutter detection: earlier-only marking (Decision 1A), Eraser re-mark on re-run
  (Decision 2A), multilingual stop words, pause & sentence-end guards, Polish diacritics (Decision 6A)
- Auto-filler isolation & persistence across filters/Standalone/inline text edits (Decision 5A)
- Two-layer overlay reload (Decision 3B) + immediate cut-preview refresh + Clear All (Decision 4A)
- Protection of locked/edited words, [inaudible] preservation, words_data[0] metadata & .bws import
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

from PySide6.QtWidgets import QApplication, QDialog

import algorithms
import config
from engine.audio_engine import AudioEngine
from gui.main_window import BadWordsGUI
from osdoc import OSDoctor


class TestPoint8RepeatsFillersLocks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        config.apply_dark_app_theme(cls.app)
        cls.doc = OSDoctor()
        cls.real_engine = AudioEngine(cls.doc, None)

    def _make_win(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="bw_p8_"))
        store = dict(config.DEFAULT_SETTINGS)
        store.update({
            "gui_lang": "en",
            "ui_scale_mode": "manual",
            "ui_scale_pct": 100,
            "auto_filler_enabled": True,
            "filler_words": ["um", "uh", "yyy"],
            "show_inaudible": True,
            "mark_inaudible": True,
            "show_typos": True,
            "auto_cut_colors": ["Violet"],
            "source_mode": "file",
            "custom_markers": [],
            "favorites": [],
        })

        rh = MagicMock()
        rh.is_connected.return_value = False
        rh.is_bridge_connected.return_value = False
        rh.is_free_21_1_or_newer.return_value = False
        rh.get_resolve_edition_info.return_value = {"edition": "Free", "is_21_1_or_newer": False}
        rh.fps = 24.0

        engine = MagicMock()
        engine.os_doc = self.doc
        engine.resolve_handler = rh
        engine.ffmpeg_cmd = "ffmpeg"
        engine.models_dir = str(tmp_dir / "models")
        engine.current_proxy_video_path = None
        engine.current_analysis_audio_path = None
        engine.last_audio_path = None
        engine.current_clips_info = None
        engine.get_available_audio_tracks.return_value = []
        engine.verify_hardware_compute.return_value = True
        engine.get_custom_markers.return_value = []
        engine.load_preferences.side_effect = lambda: dict(store)

        def _save_prefs(new_p):
            if isinstance(new_p, dict):
                store.update(new_p)
            return True

        engine.save_preferences.side_effect = _save_prefs
        engine.run_standalone_analysis.side_effect = (
            lambda words, show_inaud=True: self.real_engine.run_standalone_analysis(words, show_inaudible=show_inaud)
        )
        engine.calculate_timeline_structure.side_effect = AudioEngine.calculate_timeline_structure.__get__(engine, AudioEngine)
        engine.calculate_timeline_structure_with_cuts.side_effect = AudioEngine.calculate_timeline_structure_with_cuts.__get__(engine, AudioEngine)

        with patch.object(BadWordsGUI, "check_telemetry", lambda self: None), \
             patch.object(BadWordsGUI, "_start_update_check", lambda self: None), \
             patch.object(BadWordsGUI, "_check_crash_recovery", lambda self: None):
            win = BadWordsGUI(engine, rh)
        return win, store

    def _cleanup_win(self, win):
        if getattr(win, "autosave_manager", None) is not None and hasattr(win.autosave_manager, "discard_autosave"):
            win.autosave_manager.discard_autosave()
        if hasattr(win, "text_canvas") and win.text_canvas is not None:
            win.text_canvas.words_data = []
        win.closeEvent = lambda e: e.accept()
        win.close()
        win.deleteLater()
        self.app.processEvents()

    # ------------------------------------------------------------------
    # 1. Decision 1A & 6A: Standalone repeats, stutters, multilingual, pauses
    # ------------------------------------------------------------------
    def test_1a_standalone_marks_only_earlier_takes_and_stutters(self):
        # Polish phrase retake: keep the final keeper take white
        words = [
            {"id": 0, "text": "Dzisiaj", "start": 0.1, "end": 0.4, "status": None},
            {"id": 1, "text": "pokażę", "start": 0.5, "end": 0.8, "status": None},
            {"id": 2, "text": "wam", "start": 0.9, "end": 1.1, "status": None},
            {"id": 3, "text": "dzisiaj", "start": 1.5, "end": 1.8, "status": None},
            {"id": 4, "text": "pokażę", "start": 1.9, "end": 2.2, "status": None},
            {"id": 5, "text": "wam", "start": 2.3, "end": 2.5, "status": None},
            {"id": 6, "text": "jak", "start": 2.6, "end": 2.8, "status": None},
            {"id": 7, "text": "to", "start": 2.9, "end": 3.0, "status": None},
            {"id": 8, "text": "działa.", "start": 3.1, "end": 3.5, "status": None},
        ]
        _, count = algorithms.analyze_repeats(words)
        self.assertEqual(count, 3)
        self.assertEqual([w["status"] for w in words[:3]], ["repeat", "repeat", "repeat"])
        self.assertTrue(all(w["status"] is None for w in words[3:]))
        self.assertTrue(all(w["selected"] for w in words[:3]))

        # Triple retake: take 1 and take 2 marked blue, take 3 stays white
        triple = [
            {"id": 0, "text": "Test", "start": 0.1, "end": 0.3, "status": None},
            {"id": 1, "text": "audio", "start": 0.4, "end": 0.6, "status": None},
            {"id": 2, "text": "Test", "start": 0.8, "end": 1.0, "status": None},
            {"id": 3, "text": "audio", "start": 1.1, "end": 1.3, "status": None},
            {"id": 4, "text": "Test", "start": 1.5, "end": 1.7, "status": None},
            {"id": 5, "text": "audio", "start": 1.8, "end": 2.0, "status": None},
            {"id": 6, "text": "ready.", "start": 2.1, "end": 2.4, "status": None},
        ]
        algorithms.analyze_repeats(triple)
        self.assertEqual([w["status"] for w in triple[:4]], ["repeat"] * 4)
        self.assertEqual([w["status"] for w in triple[4:]], [None, None, None])

        # Direct 1-word stutter ("chcę to to zrobić" / "to to to")
        stutter = [
            {"id": 0, "text": "Chcę", "start": 0.1, "end": 0.3, "status": None},
            {"id": 1, "text": "to", "start": 0.4, "end": 0.5, "status": None},
            {"id": 2, "text": "to", "start": 0.6, "end": 0.7, "status": None},
            {"id": 3, "text": "zrobić.", "start": 0.8, "end": 1.1, "status": None},
        ]
        algorithms.analyze_repeats(stutter)
        self.assertIsNone(stutter[0]["status"])
        self.assertEqual(stutter[1]["status"], "repeat")
        self.assertIsNone(stutter[2]["status"])
        self.assertIsNone(stutter[3]["status"])

    def test_6a_multilingual_stopwords_pauses_sentence_ends_and_polish_cutoffs(self):
        # Polish stop-word sentence must NOT trigger false-positive blue highlights
        pl_stops = [
            {"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25, "status": None}
            for i, tok in enumerate(["To", "nie", "jest", "trudne,", "bo", "to", "nie", "jest", "żaden", "problem."])
        ]
        _, cnt_pl = algorithms.analyze_repeats(pl_stops)
        self.assertEqual(cnt_pl, 0)

        # English stop-word 2-gram ("in the box in the car") must NOT false-positive
        en_stops = [
            {"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.2, "status": None}
            for i, tok in enumerate(["in", "the", "box", "in", "the", "car"])
        ]
        _, cnt_en = algorithms.analyze_repeats(en_stops)
        self.assertEqual(cnt_en, 0)

        # Sentence end + 5s silence pause between identical words ("...dzięki." [5s] "Dzięki za uwagę!")
        paused = [
            {"id": 0, "text": "wszystko,", "start": 0.1, "end": 0.5, "status": None},
            {"id": 1, "text": "dzięki.", "start": 0.6, "end": 0.9, "status": None},
            {"id": 2, "text": "[SILENCE]", "type": "silence", "start": 0.9, "end": 5.9, "status": "silence"},
            {"id": 3, "text": "Dzięki", "start": 6.0, "end": 6.4, "status": None},
            {"id": 4, "text": "za", "start": 6.5, "end": 6.7, "status": None},
            {"id": 5, "text": "uwagę!", "start": 6.8, "end": 7.2, "status": None},
        ]
        _, cnt_pause = algorithms.analyze_repeats(paused)
        self.assertEqual(cnt_pause, 0)

        # Polish diacritics & Unicode ellipsis / dash cutoffs
        cutoffs = [
            {"id": 0, "text": "s...", "start": 0.1, "end": 0.3, "status": None},
            {"id": 1, "text": "świat", "start": 0.4, "end": 0.7, "status": None},
            {"id": 2, "text": "z\u2026", "start": 0.9, "end": 1.1, "status": None},
            {"id": 3, "text": "źródło", "start": 1.2, "end": 1.6, "status": None},
            {"id": 4, "text": "archit\u2013", "start": 1.8, "end": 2.0, "status": None},
            {"id": 5, "text": "architektura", "start": 2.1, "end": 2.6, "status": None},
        ]
        algorithms.analyze_repeats(cutoffs)
        self.assertEqual(cutoffs[0]["status"], "repeat")
        self.assertIsNone(cutoffs[1]["status"])
        self.assertEqual(cutoffs[2]["status"], "repeat")
        self.assertIsNone(cutoffs[3]["status"])
        self.assertEqual(cutoffs[4]["status"], "repeat")
        self.assertIsNone(cutoffs[5]["status"])

        # Empty list safety
        res_empty, cnt_empty = algorithms.analyze_repeats([])
        self.assertEqual(res_empty, [])
        self.assertEqual(cnt_empty, 0)

    # ------------------------------------------------------------------
    # 2. Decision 4A: Hallucinations are AUTO, Eraser/Custom survive Standalone
    # ------------------------------------------------------------------
    def test_4a_hallucinations_respect_eraser_and_manual_colors(self):
        raw_loop = [
            {"word": "tak", "start": i * 0.12, "end": i * 0.12 + 0.10}
            for i in range(6)
        ] + [
            {"word": "zaczynamy", "start": 1.0, "end": 1.4},
            {"word": "film.", "start": 1.5, "end": 1.9},
        ]
        chunked = self.real_engine._chunk_raw_words(raw_loop, ["yyy"], {}, quick=False, safe_sanitizer=True)
        halluc = chunked[0]
        self.assertTrue(halluc.get("_is_hallucination"))
        self.assertEqual(halluc.get("status"), "bad")
        self.assertEqual(halluc.get("algo_status"), "bad")
        self.assertFalse(halluc.get("is_filler"))
        self.assertIsNone(halluc.get("manual_status"))

        # User erases hallucination with Gumka -> Standalone must NOT revert it to red
        halluc["manual_status"] = "normal"
        halluc["status"] = "normal"
        halluc["overlay_suppressed"] = True
        halluc["selected"] = False
        after_sa, _ = self.real_engine.run_standalone_analysis(chunked)
        self.assertEqual(after_sa[0]["manual_status"], "normal")
        self.assertEqual(after_sa[0]["status"], "normal")

        # User paints hallucination custom_pink -> Standalone keeps custom_pink
        after_sa[0]["manual_status"] = "custom_pink"
        after_sa[0]["status"] = "custom_pink"
        after_sa2, _ = self.real_engine.run_standalone_analysis(after_sa)
        self.assertEqual(after_sa2[0]["manual_status"], "custom_pink")
        self.assertEqual(after_sa2[0]["status"], "custom_pink")

    # ------------------------------------------------------------------
    # 3. Decision 5A: Auto-fillers never wipe repeats/typos/inaudible & sync flags
    # ------------------------------------------------------------------
    def test_5a_auto_fillers_preserve_other_auto_marks_and_sync_list_edits(self):
        win, _ = self._make_win()
        try:
            words = [
                {"id": 0, "text": "\u201eyyy\u201d", "start": 0.1, "end": 0.3, "status": "bad", "algo_status": "bad", "is_auto": True, "is_filler": True, "selected": True, "manual_status": None},
                {"id": 1, "text": "znaczy,", "start": 0.4, "end": 0.7, "status": None, "algo_status": None, "is_auto": False, "is_filler": False, "selected": False, "manual_status": None},
                {"id": 2, "text": "powtórka", "start": 0.8, "end": 1.1, "status": "repeat", "algo_status": "repeat", "is_auto": True, "is_filler": False, "selected": True, "manual_status": None},
                {"id": 3, "text": "literowka", "start": 1.2, "end": 1.5, "status": "typo", "algo_status": "typo", "is_auto": True, "is_filler": False, "selected": True, "manual_status": None},
                {"id": 4, "text": "(...)", "start": 1.6, "end": 2.4, "type": "inaudible", "is_inaudible": True, "status": "inaudible", "algo_status": "inaudible", "is_auto": True, "selected": True, "manual_status": None},
                {"id": 5, "text": "um\u2026", "start": 2.5, "end": 2.7, "status": "normal", "algo_status": None, "is_auto": False, "is_filler": True, "selected": False, "manual_status": "normal"},
                {"id": 6, "text": "extra", "start": 2.8, "end": 3.0, "status": "bad", "algo_status": "bad", "is_auto": True, "is_filler": False, "selected": True, "manual_status": None},
            ]
            win.text_canvas.load_data(words)

            # Toggle Auto-Fillers OFF: ONLY word 0 clears; repeat/typo/inaudible/compare-bad/Eraser survive!
            win.tgl_auto_filler.setChecked(False)
            self.app.processEvents()
            out = win.text_canvas.words_data
            self.assertIsNone(out[0]["status"])
            self.assertEqual(out[2]["status"], "repeat")
            self.assertEqual(out[3]["status"], "typo")
            self.assertEqual(out[4]["status"], "inaudible")
            self.assertEqual(out[5]["status"], "normal")
            self.assertFalse(out[5]["selected"])
            self.assertEqual(out[6]["status"], "bad")

            # Toggle Auto-Fillers ON, then add "znaczy" & remove "yyy"
            win.tgl_auto_filler.setChecked(True)
            self.app.processEvents()
            self.assertEqual(out[0]["status"], "bad")

            algorithms.apply_auto_filler_logic(out, ["znaczy", "um"], True)
            # "znaczy" is now tagged is_filler=True and survives _calculate_visual_layer
            self.assertTrue(out[1]["is_filler"])
            self.assertEqual(win._calculate_visual_layer(out[1]), "bad")
            # "yyy" was removed -> is_filler=False and does NOT turn red again in _calculate_visual_layer
            self.assertFalse(out[0]["is_filler"])
            self.assertEqual(win._calculate_visual_layer(out[0]), "normal")
            # Unrelated auto marks survived untouched
            self.assertEqual(out[2]["status"], "repeat")
            self.assertEqual(out[3]["status"], "typo")
            self.assertEqual(out[4]["status"], "inaudible")
            self.assertEqual(out[5]["manual_status"], "normal")
            self.assertEqual(out[6]["status"], "bad")

            # Inline edit of a filler word ("znaczy," -> "dom"): removes red auto-filler automatically (5A)
            self.assertTrue(win.text_canvas.apply_word_edit_or_split(out[1], "dom"))
            edited = win.text_canvas.words_data[1]
            self.assertEqual(edited["text"], "dom")
            self.assertFalse(edited["is_filler"])
            self.assertEqual(edited["status"], "normal")
            self.assertFalse(edited["selected"])
        finally:
            self._cleanup_win(win)

    # ------------------------------------------------------------------
    # 4. Decision 3B (overlay reload) + Decision 4A (Clear All) + cut preview refresh
    # ------------------------------------------------------------------
    def test_3b_overlay_reload_and_4a_clear_all_with_undo(self):
        win, _ = self._make_win()
        try:
            words = [
                {"id": 0, "text": "yyy", "start": 0.1, "end": 0.3, "status": "bad", "algo_status": "bad", "is_auto": True, "is_filler": True, "selected": True, "manual_status": None},
                {"id": 1, "text": "tak [x6]", "start": 0.4, "end": 0.9, "status": "bad", "algo_status": "bad", "is_auto": True, "_is_hallucination": True, "selected": True, "manual_status": None},
                {"id": 2, "text": "(...)", "start": 1.0, "end": 1.8, "type": "inaudible", "is_inaudible": True, "status": "bad", "manual_status": "bad", "algo_status": "inaudible", "overlay_suppressed": True, "selected": True},
                {"id": 3, "text": "helo", "start": 1.9, "end": 2.2, "status": "bad", "manual_status": "bad", "algo_status": "typo", "overlay_suppressed": True, "selected": True},
            ]
            win.tgl_mark_inaudible.setChecked(False)
            win.tgl_show_typos.setChecked(False)
            win.text_canvas.load_data(words)

            # Decision 3B: Toggling Mark inaudible ON resurfaces brown overlay without touching manual_status='bad'
            win.tgl_mark_inaudible.setChecked(True)
            win._on_mark_inaudible_toggled(True)
            self.assertEqual(words[2]["status"], "inaudible")
            self.assertEqual(words[2]["manual_status"], "bad")
            # Cut preview was refreshed immediately: Violet (Red) no longer strikes through brown (...)
            self.assertNotIn(2, win.text_canvas._cut_preview)

            # Turning Mark inaudible back OFF reveals manual_status='bad' underneath again
            win.tgl_mark_inaudible.setChecked(False)
            win._on_mark_inaudible_toggled(False)
            self.assertEqual(words[2]["status"], "bad")
            self.assertEqual(win.text_canvas._cut_preview.get(2), "cut")

            # Decision 4A: Clear All truly clears fillers, hallucinations, manual colors, and (...) to white
            with patch("gui.main_window.CustomMsgBox") as mock_msg:
                mock_msg.return_value.exec.return_value = QDialog.Accepted
                win._on_clear_transcript()

            self.assertEqual(words[0]["status"], "normal")
            self.assertEqual(words[1]["status"], "normal")
            self.assertEqual(words[2]["status"], "normal")
            self.assertEqual(words[3]["status"], "normal")
            self.assertEqual(win.text_canvas._cut_preview, {})

            # Undo restores all cleared highlights cleanly
            win.undo_manager.undo()
            self.assertEqual(words[0]["status"], "bad")
            self.assertEqual(words[1]["status"], "bad")
            self.assertEqual(words[2]["status"], "bad")
            self.assertEqual(words[3]["status"], "bad")
        finally:
            self._cleanup_win(win)

    # ------------------------------------------------------------------
    # 5. Smart Chunking punctuation, word locks, .bws hidden-start & propagate IDs
    # ------------------------------------------------------------------
    def test_chunking_punctuation_locks_bws_visibility_and_propagate_ids(self):
        # Smart chunking: breaks after closing quote/bracket & CJK, does NOT break on '...'
        raw = [
            {"word": "One", "start": 0.0, "end": 0.2},
            {"word": "two", "start": 0.2, "end": 0.4},
            {"word": "three", "start": 0.4, "end": 0.6},
            {"word": "four", "start": 0.6, "end": 0.8},
            {"word": "five", "start": 0.8, "end": 1.0},
            {"word": "six", "start": 1.0, "end": 1.2},
            {"word": "Log...", "start": 1.2, "end": 1.4},
            {"word": "koniec.\u201d", "start": 1.4, "end": 1.7},
            {"word": "Next", "start": 1.8, "end": 2.0},
        ]
        chunked = self.real_engine._chunk_raw_words(raw, [], {"chunk_min_words": 7, "chunk_max_words": 15, "chunk_lookahead": 3})
        # Should NOT break after "Log..." (word 6), SHOULD break after 'koniec.”' (word 7)
        self.assertFalse(chunked[7]["is_segment_start"])
        self.assertTrue(chunked[8]["is_segment_start"])

        # _sanitize_numbers protects locked, manual_edited_end, manual_status, and words_data[0] metadata
        locked_nums = [
            {"id": 0, "text": "0", "start": 0.1, "end": 0.3, "manual_edited_end": True, "meta_asr_version": 2},
            {"id": 1, "text": ".5", "start": 0.3, "end": 0.5},
            {"id": 2, "text": "1", "start": 0.6, "end": 0.8, "manual_status": "custom_pink"},
            {"id": 3, "text": ".5", "start": 0.8, "end": 1.0},
        ]
        eng = algorithms.CompareEngine("0.5 1.5", copy.deepcopy(locked_nums))
        self.assertEqual(len(eng.words_data), 4)
        self.assertEqual(eng.words_data[0].get("meta_asr_version"), 2)

        # propagate_status_change handles out-of-range explicit IDs as well as standard index
        non_seq = [
            {"id": 500, "text": "alpha", "status": None, "manual_status": None},
            {"id": 501, "text": "(...)", "is_inaudible": True, "status": "inaudible", "manual_status": None},
            {"id": 502, "text": "(...)", "is_inaudible": True, "status": "inaudible", "manual_status": None},
        ]
        ups = algorithms.propagate_status_change(non_seq, 501, "bad")
        self.assertEqual(ups, [(501, "bad"), (502, "bad")])

        # .bws import keeps leading is_hidden_start filler visible in canvas & plaintext export
        win, _ = self._make_win()
        try:
            bws_words = [
                {"id": 0, "text": "Yyy", "start": 0.1, "end": 0.3, "status": "bad", "is_filler": True, "is_hidden_start": True, "meta_asr_version": 2},
                {"id": 1, "text": "cześć", "start": 0.4, "end": 0.8, "status": None},
                {"id": 2, "text": "wszystkim", "start": 0.9, "end": 1.3, "status": None},
            ]
            win._apply_imported_project(
                {"words_data": copy.deepcopy(bws_words), "transcription_source": {"source_type": "file"}, "script_content": ""},
                {"bws_extras": None, "missing_media": [], "target_name": ""},
            )
            self.assertTrue(getattr(win, "show_hidden_start", False))
            vis = win.text_canvas._get_visible_words()
            self.assertEqual([w["text"] for w in vis], ["Yyy", "cześć", "wszystkim"])

            # Deleting word 1 marks prev word 0 with manual_edited_end & manual_time_edited
            self.assertTrue(win.text_canvas.delete_word_from_transcript(win.text_canvas.words_data[1]))
            self.assertTrue(win.text_canvas.words_data[0].get("manual_edited_end"))
            self.assertTrue(win.text_canvas.words_data[0].get("manual_time_edited"))
        finally:
            self._cleanup_win(win)


if __name__ == "__main__":
    unittest.main()
