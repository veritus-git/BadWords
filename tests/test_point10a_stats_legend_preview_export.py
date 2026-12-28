#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: test_point10a_stats_legend_preview_export.py
ROLE: Regression Tests (Cementing Point 10A)
DESCRIPTION:
Fast unit and offscreen Qt tests for gui.controllers.editor_stats_controller and
the decoupled Point 10A flows (stats, legend, single-pass cut preview, visual layer,
assembly color/toggle sync, file mode, cut-now, and plain-text export/copy).
"""

import copy
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import Qt, QVariantAnimation
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import config
from gui.components.waveform_timeline import WaveformTimelineWidget
from gui.controllers.editor_stats_controller import (
    EditorStatsController,
    build_auto_cut_alias_set,
    build_safe_transcript_filename,
    build_transcript_plaintext,
    calculate_visual_layer_pure,
    compute_legend_stats,
    compute_silence_stats,
    compute_text_cut_preview,
    format_duration_short,
    is_status_auto_cut,
    legend_key_for_op,
    normalize_color_aliases,
    rebuild_word_segments,
)
from gui.main_window import BadWordsGUI
from gui.panels.assembly_panel import build_assembly_panel
from gui.panels.colors_panel import build_colors_panel
from gui.widgets.buttons import ToggleSwitch
from handlers.undo_manager import UndoManager


def _get_app():
    return QApplication.instance() or QApplication([])


class _FakeEngine:
    def __init__(self, prefs=None, saves_dir=None):
        self.prefs = dict(prefs or {})
        self.load_calls = 0
        self.save_calls = 0
        self.os_doc = types.SimpleNamespace(
            saves_dir=saves_dir or tempfile.gettempdir(),
            install_dir=saves_dir or tempfile.gettempdir(),
        )
        self.resolve_handler = None
        self.cut_ops_override = []
        self.surviving_ops_override = []

    def load_preferences(self):
        self.load_calls += 1
        return copy.deepcopy(self.prefs)

    def save_preferences(self, prefs):
        self.save_calls += 1
        self.prefs = copy.deepcopy(prefs)

    def calculate_timeline_structure_with_cuts(self, words, fps, prefs):
        return list(self.surviving_ops_override), list(self.cut_ops_override)


class _DummyCanvas:
    def __init__(self, words=None):
        self.words_data = list(words or [])
        self.manual_edits = {}
        self.is_sbs_mode = False
        self.cut_preview = {}
        self.load_calls = []
        self.layout_calls = 0
        self.update_calls = 0

    def load_data(self, words_data, *, refresh_preview=True):
        self.load_calls.append((len(words_data or []), refresh_preview))
        self.words_data = list(words_data or [])

    def set_cut_preview(self, preview):
        self.cut_preview = dict(preview or {})

    def recalculate_layout(self):
        self.layout_calls += 1

    def _calculate_layout(self):
        self.layout_calls += 1

    def update(self):
        self.update_calls += 1


class _HostWindow(QWidget):
    """Lightweight Qt host simulating BadWordsGUI attributes for Point 10A tests."""

    def __init__(self, prefs=None, words=None, saves_dir=None):
        super().__init__()
        self.engine = _FakeEngine(prefs=prefs, saves_dir=saves_dir)
        self.lang = "en"
        self.prefs = dict(prefs or {})
        self._is_closing = False
        self._is_live_transcribing = False
        self._user_modified_auto_cut_during_stream = False
        self._legend_signature = None
        self._pin_buttons = {}
        self._favorite_proxies = {}
        self._chapters = []
        self._current_chapter_idx = -1
        self._transcription_source = {"source_type": "resolve", "timeline_name": "Demo TL"}
        self.current_source_type = "resolve"
        self.show_hidden_start = False
        self.temporary_statuses = []

        self.text_canvas = _DummyCanvas(words or [])
        self.undo_manager = UndoManager(self, self.text_canvas)

        self.tgl_auto_filler = ToggleSwitch()
        self.tgl_auto_filler.setChecked(True, animated=False)
        self.tgl_silence_cut = ToggleSwitch()
        self.tgl_silence_cut.setChecked(False, animated=False)
        self.tgl_silence_mark = ToggleSwitch()
        self.tgl_silence_mark.setChecked(False, animated=False)

        self.lbl_silence_stats = QLabel("")
        self.stats_ctrl = EditorStatsController(self)

        self._refresh_preview_calls = 0
        self._spy_refresh_preview = False

        # Stub handlers required by panel builders
        self.layout_favorites = QVBoxLayout()
        self.lbl_pinned_favorites = QLabel("Pinned")
        self.p_main = None
        self._on_inaudible_toggled = lambda c: None
        self._on_mark_inaudible_toggled = lambda c: None
        self._on_typos_toggled = lambda c: None

        self._colors_panel = build_colors_panel(self)
        self._assembly_panel = build_assembly_panel(self)

    def txt(self, key, default=None):
        table = config.TRANS.get("en", {})
        if key in table:
            return table[key]
        return default if default is not None else key

    def _show_temporary_status(self, msg, duration_ms=5000):
        self.temporary_statuses.append(msg)

    def _get_clean_words_data(self):
        return [dict(w) for w in self.text_canvas.words_data]

    def _build_autosave_payload(self):
        return {}

    def _toggle_favorite(self, *args, **kwargs):
        pass

    def _calculate_visual_layer(self, word_obj):
        return self.stats_ctrl.calculate_visual_layer(word_obj)

    def _finalize_analysis_words(self, updated_words, pre_words=None, pre_manual=None):
        return self.stats_ctrl.finalize_analysis_words(
            updated_words, pre_words=pre_words, pre_manual=pre_manual
        )

    def _rebuild_segments_and_refresh_editor(self):
        return self.stats_ctrl.rebuild_segments_and_refresh_editor()

    def _update_assembly_file_mode(self, is_file_mode=None):
        return self.stats_ctrl.update_assembly_file_mode(is_file_mode)

    def _get_active_auto_cut_colors(self):
        return self.stats_ctrl.get_active_auto_cut_colors()

    def _apply_project_auto_cut_colors(self, colors_list, refresh_preview=True):
        return self.stats_ctrl.apply_project_auto_cut_colors(colors_list, refresh_preview=refresh_preview)

    def _save_auto_cut_prefs(self):
        return self.stats_ctrl.save_auto_cut_prefs()

    def _save_top_toggles_prefs(self):
        return self.stats_ctrl.save_top_toggles_prefs()

    def _save_silence_toggles_prefs(self):
        return self.stats_ctrl.save_silence_toggles_prefs()

    def _refresh_cut_preview(self):
        self._refresh_preview_calls += 1
        if self._spy_refresh_preview:
            return
        return self.stats_ctrl.refresh_cut_preview()

    def _update_silence_stats(self, surviving_ops, cut_ops, total_dur):
        return self.stats_ctrl.update_silence_stats(surviving_ops, cut_ops, total_dur)

    def _normalize_color_aliases(self, name):
        return normalize_color_aliases(name)

    def _update_text_cut_preview(self, surviving_ops=None, cut_ops=None):
        return self.stats_ctrl.update_text_cut_preview(surviving_ops, cut_ops)

    def _update_color_legend(self, surviving_ops, cut_ops):
        return self.stats_ctrl.update_color_legend(surviving_ops, cut_ops)

    def _render_color_legend(self, stats):
        return self.stats_ctrl.render_color_legend(stats)

    def _on_legend_remove_toggled(self, key, checked):
        return self.stats_ctrl.on_legend_remove_toggled(key, checked)

    def _on_cut_now_clicked(self, color_name):
        return self.stats_ctrl.on_cut_now_clicked(color_name)

    def _build_transcript_plaintext(self):
        return self.stats_ctrl.build_transcript_plaintext()

    def _on_export_transcript_txt(self):
        return self.stats_ctrl.on_export_transcript_txt()

    def _on_copy_transcript_clipboard(self):
        return self.stats_ctrl.on_copy_transcript_clipboard()


class TestPoint10APureHelpers(unittest.TestCase):
    def test_format_duration_short(self):
        self.assertEqual(format_duration_short(-3.2), "0:00")
        self.assertEqual(format_duration_short(5.9), "0:05")
        self.assertEqual(format_duration_short(754.0), "12:34")
        self.assertEqual(format_duration_short(3912.7), "1:05:12")
        self.assertEqual(format_duration_short(13500.0), "3:45:00")

    def test_color_aliases_and_legend_key(self):
        self.assertEqual(normalize_color_aliases("red"), {"violet", "red", "bad"})
        self.assertEqual(normalize_color_aliases("Chocolate"), {"chocolate", "inaudible"})
        self.assertEqual(normalize_color_aliases("Brown"), {"brown"})
        self.assertEqual(normalize_color_aliases("custom_pink"), {"custom_pink", "pink"})
        self.assertEqual(legend_key_for_op("bad", False), "Violet")
        self.assertEqual(legend_key_for_op("silence_cut", True), "Tan")
        self.assertEqual(legend_key_for_op("custom_pink_cut", True), "Pink")
        self.assertIsNone(legend_key_for_op("normal", False))

        auto_set = build_auto_cut_alias_set(["Violet", "Pink"])
        self.assertTrue(is_status_auto_cut("bad", auto_set))
        self.assertTrue(is_status_auto_cut("custom_pink", auto_set))
        self.assertFalse(is_status_auto_cut("normal", auto_set))
        self.assertFalse(is_status_auto_cut("silence", auto_set))
        self.assertFalse(is_status_auto_cut("typo", auto_set))

    def test_calculate_visual_layer_and_unbound_compat(self):
        # Manual Eraser ('normal') beats auto-filler and hallucination
        w_manual = {"is_filler": True, "_is_hallucination": True, "manual_status": "normal"}
        self.assertEqual(calculate_visual_layer_pure(w_manual, auto_filler_on=True), "normal")
        self.assertFalse(w_manual["selected"])

        # Unsuppressed auto-filler turns bad when toggle ON, normal when OFF
        w_filler = {"is_filler": True, "manual_status": None, "overlay_suppressed": False}
        self.assertEqual(calculate_visual_layer_pure(w_filler, auto_filler_on=True), "bad")
        self.assertTrue(w_filler["selected"])
        self.assertEqual(calculate_visual_layer_pure(w_filler, auto_filler_on=False), "normal")

        # Typo overlay floats over manual_status when not suppressed
        w_typo = {"algo_status": "typo", "manual_status": "normal", "overlay_suppressed": False}
        self.assertEqual(calculate_visual_layer_pure(w_typo, show_typos=True), "typo")
        self.assertEqual(calculate_visual_layer_pure(w_typo, show_typos=False), "normal")

        # Unbound BadWordsGUI._calculate_visual_layer(SimpleNamespace, word) compatibility
        dummy_mw = types.SimpleNamespace(
            tgl_auto_filler=types.SimpleNamespace(isChecked=lambda: True),
            tgl_show_typos=types.SimpleNamespace(isChecked=lambda: False),
            tgl_mark_inaudible=types.SimpleNamespace(isChecked=lambda: True),
        )
        w_inaud = {"type": "inaudible", "manual_status": None, "overlay_suppressed": False}
        self.assertEqual(BadWordsGUI._calculate_visual_layer(dummy_mw, w_inaud), "inaudible")

    def test_compute_silence_and_legend_stats(self):
        surv = [
            {"type": "bad", "start_s": 0.0, "end_s": 1.5},
            {"type": "silence_mark", "start_s": 2.0, "end_s": 4.0},
            {"type": "normal", "start_s": 4.0, "end_s": 10.0},
        ]
        cuts = [
            {"cut_type": "red_cut", "start_s": 10.0, "end_s": 12.0},
            {"cut_type": "silence_cut", "start_s": 12.0, "end_s": 15.0},
        ]
        self.assertIsNone(compute_silence_stats(surv, cuts, 20.0, cut_enabled=False, mark_enabled=False))
        self.assertEqual(
            compute_silence_stats(surv, cuts, 20.0, cut_enabled=True, mark_enabled=False),
            ("lbl_silence_stats_cut", 1, 3.0, 15),
        )
        self.assertEqual(
            compute_silence_stats(surv, cuts, 20.0, cut_enabled=False, mark_enabled=True),
            ("lbl_silence_stats_mark", 1, 2.0, 10),
        )
        stats, sig = compute_legend_stats(surv, cuts)
        self.assertEqual(stats["Violet"], [1, 1.5, 1, 2.0])
        self.assertEqual(stats["Tan"], [1, 2.0, 1, 3.0])
        self.assertEqual(sig, (("Tan", 1, 2.0, 1, 3.0), ("Violet", 1, 1.5, 1, 2.0)))

    def test_compute_text_cut_preview_edge_cases_and_40k_perf(self):
        words = [
            {"id": 0, "text": "hello", "status": "normal"},
            {"id": 1, "text": "uh", "status": "bad"},
            {"id": 2, "text": "pause", "type": "silence", "status": "silence"},
            {"id": 3, "text": "(...)", "is_inaudible": True, "status": "normal"},
            {"id": 4, "text": "(...)", "is_inaudible": True, "status": "bad"},
            {"id": 5, "text": "(...)", "is_inaudible": True, "status": "normal"},
            {"id": 6, "text": "typo_auto", "status": "typo", "is_auto": True},
            {"id": 7, "text": "typo_manual", "status": "typo", "manual_status": "typo"},
            {"id": 8, "text": "precut", "status": "normal", "is_assembled_cut": True},
        ]
        auto_set = build_auto_cut_alias_set(["Violet", "Olive"])
        preview = compute_text_cut_preview(words, auto_cut_set=auto_set, mark_inaudible=False, show_typos=False)
        self.assertNotIn(0, preview)
        self.assertEqual(preview.get(1), "cut")
        self.assertNotIn(2, preview)
        # Consecutive inaudible run propagates cut status to siblings 3 and 5
        self.assertEqual(preview.get(3), "cut")
        self.assertEqual(preview.get(4), "cut")
        self.assertEqual(preview.get(5), "cut")
        # show_typos=False hides auto typo, keeps manual typo
        self.assertNotIn(6, preview)
        self.assertEqual(preview.get(7), "cut")
        # is_assembled_cut always cut
        self.assertEqual(preview.get(8), "cut")

        # Chocolate auto-cut marks inaudible even when mark_inaudible=False
        inaud_only = [{"id": 0, "text": "(...)", "type": "inaudible", "status": "normal"}]
        p_choc = compute_text_cut_preview(
            inaud_only, auto_cut_set=build_auto_cut_alias_set(["Chocolate"]), mark_inaudible=False, show_typos=True
        )
        self.assertEqual(p_choc.get(0), "cut")

        # 40,000-word (~4h recording) single-pass performance benchmark
        big_words = [
            {"id": i, "text": "word" if i % 10 else "(...)", "status": "bad" if i % 7 == 0 else "normal"}
            for i in range(40000)
        ]
        t0 = time.perf_counter()
        big_preview = compute_text_cut_preview(
            big_words, auto_cut_set=build_auto_cut_alias_set(["Violet"]), mark_inaudible=False, show_typos=True
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertGreater(len(big_preview), 5000)
        self.assertLess(elapsed_ms, 250.0, f"40k cut preview took {elapsed_ms:.1f}ms (target <250ms)")

    def test_transcript_plaintext_and_safe_filename(self):
        words = [
            {"text": "Hello", "is_segment_start": True},
            {"text": "world", "is_segment_start": False},
            {"text": "", "type": "silence"},
            {"text": "(...)", "type": "inaudible"},
            {"text": "hidden", "is_hidden_start": True},
            {"text": "Second", "is_segment_start": True},
            {"text": "line", "is_segment_start": False},
        ]
        self.assertIsNone(build_transcript_plaintext([], is_segmented=True))
        self.assertEqual(
            build_transcript_plaintext(words, is_segmented=True, show_hidden_start=False),
            "Hello world\nSecond line",
        )
        self.assertEqual(
            build_transcript_plaintext(words, is_segmented=False, show_hidden_start=True),
            "Hello world hidden Second line",
        )
        self.assertEqual(
            build_safe_transcript_filename("Odcinek 1: Zażółć gęślą! ..."),
            "BadWords_Odcinek 1 Zażółć gęślą_transcript.txt",
        )
        self.assertEqual(
            build_safe_transcript_filename("!!!...///"),
            "BadWords_Transcript_transcript.txt",
        )

    def test_rebuild_word_segments(self):
        words = [
            {"text": "a", "start": 0.0, "end": 0.5, "type": "silence"},
            {"text": "hello", "start": 1.0, "end": 1.4, "is_segment_start": True},
            {"text": "world", "start": 1.4, "end": 2.0},
        ]
        segs = rebuild_word_segments(words)
        self.assertEqual(len(segs), 2)
        self.assertEqual([w["id"] for w in words], [0, 1, 2])
        self.assertEqual(words[0]["seg_start"], 0.0)
        self.assertEqual(words[1]["seg_start"], 1.0)
        self.assertEqual(words[2]["seg_end"], 2.0)


class TestPoint10AControllerQt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()

    def test_legend_toggle_single_save_single_refresh_and_proxy_sync(self):
        win = _HostWindow(prefs={"auto_cut_colors": []})
        # Wire a pinned favorite proxy for Violet
        proxy_btn = QPushButton()
        proxy_btn.setCheckable(True)
        proxy_btn.setChecked(False)
        proxy_icon_calls = []
        proxy_save_calls = []
        proxy_btn.toggled.connect(lambda c: proxy_save_calls.append(c))
        win._favorite_proxies["cut_violet"] = {
            "row_widget": QWidget(),
            "proxy": proxy_btn,
            "scissors_btn": QPushButton(),
            "update_icon": lambda c, b: proxy_icon_calls.append(c),
            "is_reserved": False,
        }
        win._is_live_transcribing = True
        win._spy_refresh_preview = True

        win._on_legend_remove_toggled("Violet", True)

        self.assertEqual(win.engine.save_calls, 1)
        self.assertEqual(win._refresh_preview_calls, 1)
        self.assertTrue(win.color_cut_buttons["Violet"].isChecked())
        self.assertTrue(proxy_btn.isChecked())
        self.assertEqual(proxy_icon_calls, [True])
        self.assertEqual(proxy_save_calls, [])
        self.assertTrue(win._user_modified_auto_cut_during_stream)
        win.deleteLater()

    def test_legend_coalesces_and_survives_deleted_layout(self):
        win = _HostWindow(prefs={"auto_cut_colors": ["Violet"]})
        render_calls = []
        orig_render = win.stats_ctrl.render_color_legend
        win.stats_ctrl.render_color_legend = lambda s: (render_calls.append(s), orig_render(s))

        win._update_color_legend([{"type": "bad", "start_s": 0.0, "end_s": 1.0}], [])
        win._update_color_legend([{"type": "bad", "start_s": 0.0, "end_s": 2.0}], [])
        win._update_color_legend([{"type": "repeat", "start_s": 0.0, "end_s": 3.0}], [])
        self.app.processEvents()
        self.assertEqual(len(render_calls), 1)
        self.assertIn("Navy", render_calls[0])

        # Verify Tan always renders last with managed label (no Remove checkbox)
        win._render_color_legend({
            "Tan": [2, 3.0, 0, 0.0],
            "Violet": [1, 1.0, 0, 0.0],
        })
        self.assertEqual(win.legend_layout.count(), 2)
        last_row = win.legend_layout.itemAt(1).widget()
        last_labels = " ".join(lbl.text() for lbl in last_row.findChildren(QLabel))
        self.assertIn("Tan", last_labels)
        self.assertEqual(len(last_row.findChildren(QCheckBox)), 0)

        # Deleting legend_layout before deferred timer fires must NOT raise RuntimeError
        win._update_color_legend([{"type": "typo", "start_s": 0.0, "end_s": 4.0}], [])
        win._colors_panel.deleteLater()
        self.app.processEvents()
        win.deleteLater()

    def test_silence_stats_clears_stale_when_inactive_and_preserves_during_fade(self):
        win = _HostWindow()
        win.tgl_silence_cut.setChecked(True, animated=False)
        win._update_silence_stats([], [{"cut_type": "silence_cut", "start_s": 0.0, "end_s": 2.0}], 10.0)
        self.assertTrue(win.lbl_silence_stats.text())

        # Inactive without fade animation -> clears immediately
        win.tgl_silence_cut.setChecked(False, animated=False)
        win._update_silence_stats([], [], 10.0)
        self.assertEqual(win.lbl_silence_stats.text(), "")

        # Inactive while fade-out animation is running -> leaves text intact for smooth fade
        win.lbl_silence_stats.setText("2 pauses")
        eff = QGraphicsOpacityEffect(win.lbl_silence_stats)
        eff.setOpacity(0.8)
        anim = QVariantAnimation(win.lbl_silence_stats)
        anim.setDuration(200)
        anim.setStartValue(0.8)
        anim.setEndValue(0.0)
        win._silence_stats_opacity_effect = eff
        win._silence_stats_fade_anim = anim
        anim.start()
        try:
            win._update_silence_stats([], [], 10.0)
            self.assertEqual(win.lbl_silence_stats.text(), "2 pauses")
        finally:
            anim.stop()
        win.deleteLater()

    def test_waveform_empty_words_clears_stale_stats_and_legend(self):
        win = _HostWindow()
        wt = WaveformTimelineWidget(parent=win, main_window=win)
        win.tgl_silence_cut.setChecked(True, animated=False)
        win.lbl_silence_stats.setText("Stale 5 pauses")
        win._legend_signature = ("Violet", 1, 1.0, 0, 0.0)
        win.text_canvas.cut_preview = {0: "cut"}

        wt._words_data = []
        wt._recalculate_cut_ranges()
        self.app.processEvents()

        self.assertEqual(win.lbl_silence_stats.text(), "")
        self.assertEqual(win.text_canvas.cut_preview, {})
        self.assertFalse(win._legend_has_items)
        wt.deleteLater()
        win.deleteLater()

    def test_finalize_analysis_words_single_rebuild_and_undo(self):
        orig = [{"id": 0, "text": "hello", "start": 0.0, "end": 0.5, "status": "normal", "is_segment_start": True}]
        upd = [{"id": 0, "text": "hello", "start": 0.0, "end": 0.5, "algo_status": "bad", "is_segment_start": True}]
        win = _HostWindow(words=copy.deepcopy(orig))
        win._finalize_analysis_words(upd, pre_words=copy.deepcopy(orig), pre_manual={})

        self.assertEqual(win.text_canvas.load_calls, [(1, False)])
        self.assertEqual(win.text_canvas.layout_calls, 1)
        self.assertEqual(win.text_canvas.words_data[0]["status"], "bad")
        self.assertEqual(len(win.undo_manager.undo_stack), 1)

        win.undo_manager.undo()
        self.assertEqual(win.text_canvas.words_data[0]["status"], "normal")
        win.deleteLater()

    def test_assembly_file_mode_toggles_resolve_only_widgets(self):
        win = _HostWindow()
        win._update_assembly_file_mode(True)
        for btn in win._assembly_scissors_buttons:
            self.assertTrue(btn.isHidden())
        self.assertTrue(win._assembly_reserved_divider.isHidden())
        for rw in win._assembly_reserved_rows:
            self.assertTrue(rw.isHidden())

        win._update_assembly_file_mode(False)
        for btn in win._assembly_scissors_buttons:
            self.assertFalse(btn.isHidden())
        self.assertFalse(win._assembly_reserved_divider.isHidden())
        for rw in win._assembly_reserved_rows:
            self.assertFalse(rw.isHidden())
        win.deleteLater()

    def test_export_txt_oserror_and_clipboard_copy(self):
        words = [
            {"id": 0, "text": "Alpha", "is_segment_start": True},
            {"id": 1, "text": "beta", "is_segment_start": False},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            win = _HostWindow(prefs={"view_mode": "segmented"}, words=words, saves_dir=tmpdir)
            bad_path = os.path.join(tmpdir, "missing_dir", "out.txt")
            msg_execs = []
            with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(bad_path, "Text Files (*.txt)")):
                with patch("gui.components.dialogs.CustomMsgBox") as mock_box:
                    mock_box.return_value.exec.side_effect = lambda: msg_execs.append(1) or 1
                    win._on_export_transcript_txt()
            self.assertEqual(len(msg_execs), 1)

            win._on_copy_transcript_clipboard()
            self.assertEqual(self.app.clipboard().text(), "Alpha beta")
            self.assertTrue(win.temporary_statuses)
            win.deleteLater()

    def test_main_window_line_count_reduced(self):
        mw_lines = len((SRC / "gui" / "main_window.py").read_text(encoding="utf-8").splitlines())
        ctrl_lines = len(
            (SRC / "gui" / "controllers" / "editor_stats_controller.py").read_text(encoding="utf-8").splitlines()
        )
        self.assertLess(mw_lines, 7100, f"Expected main_window.py to shrink below 7100 lines, got {mw_lines}")
        self.assertGreater(ctrl_lines, 400)


if __name__ == "__main__":
    unittest.main()
