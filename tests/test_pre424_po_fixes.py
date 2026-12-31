#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Focused regression tests for the pre-4.2.4 PO polish & bugfix batch (Fixes 1-8).
Designed to run fast offscreen (< 3s) without constructing full BadWordsGUI windows per test.
"""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QWidget,
)

import config  # noqa: E402
from engine.audio_engine import AudioEngine  # noqa: E402
from gui.components.canvas.inline_edit import CanvasInlineEditMixin  # noqa: E402
from gui.components.mixins import FramelessWindowMixin  # noqa: E402
from gui.components.titlebar import CustomTitleBar  # noqa: E402
from gui.components.track_options_drawer import TrackOptionsDrawer  # noqa: E402
from gui.components.transcription_canvas import TranscriptionCanvas  # noqa: E402
from gui.controllers.editor_stats_controller import (  # noqa: E402
    EditorStatsController,
    build_auto_cut_alias_set,
    build_safe_transcript_filename,
    build_transcript_plaintext,
    compute_text_cut_preview,
    normalize_color_aliases,
)
from gui.dialogs.hidden_words_dialog import HiddenWordsDialog  # noqa: E402
from gui.panels.main_workspace_panel import build_main_workspace_panel  # noqa: E402


class _FakeToggle:
    def __init__(self, checked: bool):
        self._checked = bool(checked)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool) -> None:
        self._checked = bool(val)


class _FakeEngine:
    def __init__(self, prefs=None):
        self._prefs = dict(prefs or {})
        self.resolve_handler = None
        self.os_doc = type("OSDoc", (), {"saves_dir": tempfile.gettempdir(), "install_dir": tempfile.gettempdir()})()

    def load_preferences(self):
        return dict(self._prefs)

    def save_preferences(self, updates):
        if isinstance(updates, dict):
            self._prefs.update(updates)

    def run_standalone_analysis(self, words_list, show_inaudible):
        out = []
        for w in words_list:
            d = dict(w)
            if d.get("text") == "Hello":
                d["algo_status"] = "repeat"
                d["status"] = "repeat"
            out.append(d)
        return out, {}


class _MiniWindow(QMainWindow):
    def __init__(self, prefs=None):
        super().__init__()
        self.lang = "en"
        self._prefs = dict(prefs or {"view_mode": "segmented", "auto_cut_colors": ["Violet"], "mouse_lmb_mode": "text"})
        self.engine = _FakeEngine(self._prefs)
        self.status_messages = []
        self.show_hidden_start = False
        self.tgl_mark_inaudible = _FakeToggle(True)
        self.tgl_show_typos = _FakeToggle(True)
        self.tgl_show_inaudible = _FakeToggle(True)
        self.tgl_auto_filler = _FakeToggle(True)
        self.color_cut_buttons = {}
        self.stats_ctrl = EditorStatsController(self)
        self.text_canvas = TranscriptionCanvas(self)
        self.text_canvas.resize(800, 400)
        self._transcription_source = {"source_type": "file", "timeline_name": "Ep 1"}

    def txt(self, key: str, default: str = "") -> str:
        val = config.get_trans(key, self.lang)
        if val and val != key:
            return val
        return default if default else key

    def _calculate_visual_layer(self, word_obj):
        return self.stats_ctrl.calculate_visual_layer(word_obj)

    def _show_temporary_status(self, msg, duration_ms=5000):
        self.status_messages.append(msg)

    def _rebuild_segments_and_refresh_editor(self):
        self.text_canvas.recalculate_layout()
        self.text_canvas.update()

    def _build_marker_radio_buttons(self):
        pass

    def _on_clear_transcript(self):
        pass

    def _on_add_custom_marker(self):
        pass

    def _create_info_icon(self, key):
        return QWidget()

    def _finalize_analysis_words(self, updated_words, pre_words=None, pre_manual=None):
        self.text_canvas.load_data(updated_words, refresh_preview=False)


class TestPre424PoFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _wait_until(self, pred, timeout_s=3.0):
        deadline = time.monotonic() + timeout_s
        while not pred() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        return bool(pred())

    # ------------------------------------------------------------------
    # Fix 1: Export / copy .txt excluding cut-colored words
    # ------------------------------------------------------------------
    def test_fix1_plaintext_exclude_cuts_and_signals(self):
        words = [
            {"id": 0, "text": "Hello", "start": 0.0, "end": 0.3, "status": "normal", "is_segment_start": True},
            {"id": 1, "text": "um", "start": 0.3, "end": 0.5, "status": "bad"},
            {"id": 2, "text": "world", "start": 0.5, "end": 0.8, "status": "normal"},
            {"id": 3, "text": "removed", "start": 0.8, "end": 1.1, "status": "bad", "is_segment_start": True},
            {"id": 4, "text": "assembled", "start": 1.1, "end": 1.4, "status": "normal", "is_assembled_cut": True},
            {"id": 5, "text": "Next", "start": 1.4, "end": 1.7, "status": "normal", "is_segment_start": True},
            {"id": 6, "text": "line", "start": 1.7, "end": 2.0, "status": "normal"},
        ]
        # Pure helper with exclude_cut_ids omits cut words & is_assembled_cut with no double spaces or blank lines
        clean_seg = build_transcript_plaintext(words, is_segmented=True, exclude_cut_ids={1, 3})
        self.assertEqual(clean_seg, "Hello world\nNext line")
        clean_cont = build_transcript_plaintext(words, is_segmented=False, exclude_cut_ids={1, 3})
        self.assertEqual(clean_cont, "Hello world Next line")

        # Filename helper backward compat + clean suffix
        self.assertEqual(build_safe_transcript_filename("Ep 1"), "BadWords_Ep 1_transcript.txt")
        self.assertEqual(build_safe_transcript_filename("Ep 1", clean=True), "BadWords_Ep 1_transcript_clean.txt")

        # Controller integration: all-cut shows warning and does NOT wipe clipboard
        mw = _MiniWindow({"view_mode": "segmented", "auto_cut_colors": ["Violet"]})
        mw.text_canvas.load_data([{"id": 0, "text": "um", "start": 0.0, "end": 0.3, "status": "bad"}])
        cb = QApplication.clipboard()
        cb.setText("KEEP_ME")
        mw.stats_ctrl.on_copy_transcript_clipboard(exclude_cuts=True)
        self.assertEqual(cb.text(), "KEEP_ME")
        self.assertTrue(len(mw.status_messages) >= 1)

        # Partial cut copies kept words only
        mw.text_canvas.load_data(words)
        mw.stats_ctrl.on_copy_transcript_clipboard(exclude_cuts=True)
        self.assertEqual(cb.text(), "Hello world\nNext line")

        # TitleBar exposes the new clean signals
        tb = CustomTitleBar(mw, "en")
        self.assertTrue(hasattr(tb, "transcriptExportTxtCleanRequested"))
        self.assertTrue(hasattr(tb, "transcriptCopyCleanRequested"))
        mw.close()

    # ------------------------------------------------------------------
    # Fix 2: RMB menu sharp charcoal style, right-clicked highlight, in-flow inline editor
    # ------------------------------------------------------------------
    def test_fix2_context_menu_style_and_inflow_inline_editor(self):
        mw = _MiniWindow()
        canvas = mw.text_canvas
        words = [
            {"id": 0, "text": "Hi", "start": 0.0, "end": 0.2, "status": "normal", "is_segment_start": True},
            {"id": 1, "text": "there", "start": 0.25, "end": 0.5, "status": "normal"},
            {"id": 2, "text": "friend", "start": 0.55, "end": 0.9, "status": "normal"},
        ]
        canvas.load_data(words)
        canvas.resize(1100, 260)
        canvas._calculate_layout()

        menu = canvas.build_word_context_menu(canvas.words_data[0])
        qss = menu.styleSheet()
        self.assertIn("background-color: #1e1e1e", qss)
        self.assertIn("border-radius: 0px", qss)
        self.assertIn("border: 1px solid #3c3c3c", qss)
        menu.close()

        # Verify _open_word_context_menu sets and clears _context_menu_word_id
        seen_during_exec = []
        orig_builder = canvas.build_word_context_menu

        def _wrapped_builder(word_obj):
            m = orig_builder(word_obj)

            def _fake_exec(_pos):
                seen_during_exec.append(getattr(canvas, "_context_menu_word_id", None))
                m.aboutToHide.emit()
                return None

            m.exec = _fake_exec
            return m

        with mock.patch.object(canvas, "build_word_context_menu", side_effect=_wrapped_builder):
            canvas._open_word_context_menu(canvas.words_data[1], QPoint(10, 10))
        self.assertEqual(seen_during_exec, [1])
        self.assertIsNone(getattr(canvas, "_context_menu_word_id", None))

        # Inline editor reserves space in-flow so longer typed text pushes neighbor right (zero overlap)
        w0 = canvas.words_data[0]
        w1 = canvas.words_data[1]
        orig_w1_left = w1["_rect"].left()
        ed = canvas.open_inline_word_editor(w0)
        self.assertIsNotNone(ed)
        box_qss = canvas._inline_container.styleSheet()
        ed_qss = ed.styleSheet()
        self.assertIn("background-color: #131313", box_qss)
        self.assertIn("border: 1px solid #2b2b2b", box_qss)
        self.assertNotIn("#2ecc71", box_qss)
        self.assertIn("selection-background-color: #3a3f44", ed_qss)
        self.assertNotIn("#2f614d", ed_qss)
        ed.setText("Supercalifragilisticexpialidocious")
        self.app.processEvents()
        self.assertGreater(w1["_rect"].left(), orig_w1_left)
        self.assertGreaterEqual(w1["_rect"].left(), canvas._inline_container.geometry().right() - 2)
        # Cancel via Escape clears reservation & keeps original text
        canvas._close_inline_editor(commit=False)
        self.assertIsNone(getattr(canvas, "_inline_edit_word_id", None))
        self.assertEqual(canvas.words_data[0]["text"], "Hi")

        # RMB context-menu highlight must draw with Qt.NoPen (borderless) and uniform soft translucent fill
        from PySide6.QtGui import QImage, QColor
        canvas._context_menu_word_id = w1["id"]
        ctx_r = w1["_rect"].adjusted(-config.S(3), -config.S(1), config.S(3), config.S(1))
        img_ctx = QImage(canvas.size(), QImage.Format_ARGB32)
        img_ctx.fill(QColor(config.BG_COLOR))
        canvas.render(img_ctx)
        # Compare border edge pixel with interior pixel away from glyphs (top row of highlight rect)
        top_edge_px = img_ctx.pixelColor(ctx_r.center().x(), ctx_r.top() + 1)
        corner_bg_px = img_ctx.pixelColor(max(0, ctx_r.left() - 6), max(0, ctx_r.top() - 6))
        self.assertGreater(top_edge_px.red(), corner_bg_px.red())
        # Verify painter source uses Qt.NoPen for _context_menu_word_id
        painter_src = (SRC_DIR / "gui" / "components" / "canvas" / "painter.py").read_text(encoding="utf-8")
        ctx_block = painter_src.split("elif ctx_menu_wid is not None", 1)[1][:400]
        self.assertIn("p.setPen(Qt.NoPen)", ctx_block)
        self.assertNotIn("QPen(QColor(255, 255, 255", ctx_block)
        canvas._context_menu_word_id = None

        # Editing an _audio_active word must NOT draw a white playback pill behind/around the pocket
        w0["_audio_active"] = True
        ed_act = canvas.open_inline_word_editor(w0)
        self.assertIsNotNone(ed_act)
        img_act = QImage(canvas.size(), QImage.Format_ARGB32)
        img_act.fill(QColor(config.BG_COLOR))
        canvas.render(img_act)
        # Check pixels just outside the inline editor box where the old white _audio_active pill used to peek out
        box_geo = canvas._inline_container.geometry()
        for px, py in (
            (max(0, box_geo.left() - 2), box_geo.center().y()),
            (min(img_act.width() - 1, box_geo.right() + 2), box_geo.center().y()),
            (box_geo.center().x(), max(0, box_geo.top() - 2)),
            (box_geo.center().x(), min(img_act.height() - 1, box_geo.bottom() + 2)),
        ):
            col = img_act.pixelColor(px, py)
            self.assertLess(col.red(), 120, f"White pill peeked at ({px},{py}): {col.name()}")
        canvas._close_inline_editor(commit=False)
        w0.pop("_audio_active", None)
        mw.close()

    # ------------------------------------------------------------------
    # Fix 3: Wrap long status hint (lbl_analysis_duration)
    # ------------------------------------------------------------------
    def test_fix3_analysis_duration_word_wrap(self):
        mw = _MiniWindow()
        panel = build_main_workspace_panel(mw)
        self.assertTrue(mw.lbl_analysis_duration.wordWrap())
        panel.close()
        mw.close()

    # ------------------------------------------------------------------
    # Fix 4: Standalone analysis ALWAYS uses background worker + progress stack page 1
    # ------------------------------------------------------------------
    def test_fix4_standalone_always_uses_worker_and_progress_bar(self):
        from gui.main_window import BadWordsGUI

        mw = _MiniWindow()
        mw.editor_view_stack = QStackedWidget()
        mw.editor_view_stack.addWidget(QWidget())
        mw.editor_view_stack.addWidget(QWidget())
        mw.btn_analyze_standalone = QPushButton("Analyze")
        mw.btn_analyze_compare = QPushButton("Compare")
        mw.btn_side_by_side_compare = QPushButton("SBS")
        seen_bar = []
        mw.sbs_loading_bar = type("Bar", (), {"set_value": lambda _s, v: seen_bar.append(v)})()
        mw.text_canvas.load_data([
            {"id": 0, "text": "Hello", "start": 0.0, "end": 0.3, "status": "normal"},
            {"id": 1, "text": "world", "start": 0.3, "end": 0.6, "status": "normal"},
        ])

        # Bind unbound method from BadWordsGUI
        BadWordsGUI._on_analyze_standalone(mw)
        # Must switch to progress view even for 2 words (< 3000) and spawn worker
        self.assertEqual(mw.editor_view_stack.currentIndex(), 1)
        self.assertEqual(seen_bar, [-1])
        self.assertIsNotNone(getattr(mw, "_standalone_worker", None))
        self.assertFalse(mw.btn_analyze_standalone.isEnabled())

        ok = self._wait_until(lambda: getattr(mw, "_standalone_worker", None) is None, timeout_s=3.0)
        self.assertTrue(ok)
        self.assertTrue(mw.btn_analyze_standalone.isEnabled())
        self.assertEqual(mw.text_canvas.words_data[0]["status"], "repeat")
        mw.close()

    # ------------------------------------------------------------------
    # Fix 5: Chocolate vs Brown alias separation
    # ------------------------------------------------------------------
    def test_fix5_chocolate_brown_alias_separation(self):
        self.assertEqual(normalize_color_aliases("Chocolate"), {"chocolate", "inaudible"})
        self.assertEqual(normalize_color_aliases("inaudible"), {"chocolate", "inaudible"})
        self.assertEqual(normalize_color_aliases("Brown"), {"brown"})
        self.assertFalse(normalize_color_aliases("Chocolate") & normalize_color_aliases("Brown"))

        mw = _MiniWindow({"auto_cut_colors": ["Chocolate"], "mark_inaudible": True, "show_typos": True})
        mw.color_cut_buttons = {
            "Chocolate": _FakeToggle(True),
            "Brown": _FakeToggle(False),
        }
        active_colors = mw.stats_ctrl.get_active_auto_cut_colors()
        self.assertIn("Chocolate", active_colors)
        self.assertNotIn("Brown", active_colors)

        words = [
            {"id": 0, "text": "Start", "start": 0.0, "end": 0.4, "status": "normal", "is_segment_start": True},
            {"id": 1, "text": "(...)", "start": 0.5, "end": 1.0, "type": "inaudible", "is_inaudible": True, "status": "inaudible"},
            {"id": 2, "text": "BrownClip", "start": 1.1, "end": 1.6, "status": "custom_Brown"},
            {"id": 3, "text": "End", "start": 1.7, "end": 2.1, "status": "normal"},
        ]
        preview = compute_text_cut_preview(
            words,
            auto_cut_set=build_auto_cut_alias_set(active_colors),
            mark_inaudible=True,
            show_typos=True,
        )
        self.assertEqual(preview.get(1), "cut")
        self.assertNotIn(2, preview)

        # Verify AudioEngine timeline cut calculation matches
        eng = AudioEngine.__new__(AudioEngine)
        eng.os_doc = None
        eng.resolve_handler = None
        _surv, cut_ops = eng.calculate_timeline_structure_with_cuts(
            [dict(w) for w in words],
            24.0,
            {"auto_cut_colors": ["Chocolate"], "mark_inaudible": True, "show_inaudible": True},
        )
        cut_sources = [op.get("source_type") for op in cut_ops]
        self.assertIn("inaudible", cut_sources)
        self.assertNotIn("custom_Brown", cut_sources)
        mw.close()

    # ------------------------------------------------------------------
    # Fix 6: HiddenWordsDialog frameless titlebar + safe Restore clicks
    # ------------------------------------------------------------------
    def test_fix6_hidden_words_dialog_frameless_and_restore(self):
        mw = _MiniWindow()
        canvas = mw.text_canvas
        words = [
            {"id": 0, "text": "One", "start": 0.0, "end": 0.3, "status": "normal", "is_segment_start": True},
            {"id": 1, "text": "Two", "start": 0.35, "end": 0.6, "status": "normal"},
            {"id": 2, "text": "Three", "start": 0.65, "end": 0.9, "status": "normal"},
            {"id": 3, "text": "Four", "start": 0.95, "end": 1.2, "status": "normal"},
        ]
        canvas.load_data(words)
        canvas.delete_word_from_transcript(canvas.words_data[1])
        canvas.delete_word_from_transcript(canvas.words_data[1])
        self.assertEqual(len(canvas.get_hidden_words()), 2)

        dlg = HiddenWordsDialog(mw, parent=mw)
        self.assertIsInstance(dlg, FramelessWindowMixin)
        self.assertTrue(hasattr(dlg, "_tb"))
        self.assertIsInstance(dlg._tb, CustomTitleBar)
        self.assertNotIn("\u2014", dlg.windowTitle())
        self.assertNotIn("\u2013", dlg.windowTitle())

        def _drive():
            # Rapid double click must not crash or restore twice
            _eid1, _bs1, br1 = dlg._row_buttons[0]
            br1.clicked.emit()
            br1.clicked.emit()
            self.app.processEvents()
            # Restore last remaining word -> auto-accepts cleanly
            if dlg._row_buttons:
                _eid2, _bs2, br2 = dlg._row_buttons[0]
                br2.clicked.emit()
                self.app.processEvents()

        QTimer.singleShot(20, _drive)
        res = dlg.exec()
        self.assertEqual(res, 1)
        self.assertEqual(len(canvas.get_hidden_words()), 0)

        # Also test Restore All
        canvas.delete_word_from_transcript(canvas.words_data[1])
        canvas.delete_word_from_transcript(canvas.words_data[1])
        dlg2 = HiddenWordsDialog(mw, parent=mw)
        QTimer.singleShot(20, lambda: dlg2.btn_restore_all.clicked.emit())
        self.assertEqual(dlg2.exec(), 1)
        self.assertEqual(len(canvas.get_hidden_words()), 0)
        mw.close()

    # ------------------------------------------------------------------
    # Fix 7: TrackOptionsDrawer smooth open/close animation from 0
    # ------------------------------------------------------------------
    def test_fix7_track_options_drawer_open_animates_from_zero(self):
        mw = _MiniWindow()
        drawer = TrackOptionsDrawer(mw, mw.engine)
        drawer.resize(280, 0)
        drawer.setFixedHeight(0)
        self.assertFalse(drawer.is_expanded)
        self.assertEqual(drawer.height(), 0)

        drawer.toggle_expand()
        self.assertTrue(drawer.is_expanded)
        self.assertTrue(getattr(drawer, "_is_animating", False))
        # Must start from 0, NOT jump to full height instantly
        self.assertEqual(drawer.height(), 0)
        ag = getattr(drawer, "_anim_group", None)
        self.assertIsNotNone(ag)
        drawer_anim = ag.animationAt(0)
        self.assertEqual(drawer_anim.startValue(), 0)
        self.assertGreater(drawer_anim.endValue(), 50)
        ag.stop()
        drawer.stop_track_worker(wait_ms=200)
        drawer.close()
        mw.close()

    # ------------------------------------------------------------------
    # Fix 8: Remove 'none' / Disabled from LMB selection mode
    # ------------------------------------------------------------------
    def test_fix8_lmb_mode_no_none_and_legacy_fallback(self):
        mw = _MiniWindow({"mouse_lmb_mode": "none"})
        lmb, rmb = mw.text_canvas.get_mouse_modes()
        self.assertEqual(lmb, "text")
        self.assertEqual(rmb, "none")

        # Verify source files no longer offer opt_mouse_none in combo_mouse_lmb
        app_tabs = (SRC_DIR / "gui" / "dialogs" / "settings_tabs" / "appearance_editor_tabs.py").read_text(encoding="utf-8")
        gen_tab = (SRC_DIR / "gui" / "dialogs" / "settings_tabs" / "general_tab.py").read_text(encoding="utf-8")
        state_mgr = (SRC_DIR / "gui" / "dialogs" / "settings_tabs" / "state_manager.py").read_text(encoding="utf-8")
        self.assertNotIn("opt_mouse_none", app_tabs)
        self.assertNotIn("opt_mouse_none", gen_tab)
        self.assertNotIn("opt_mouse_none", state_mgr)
        mw.close()

    # ------------------------------------------------------------------
    # Cross-cutting: 11-lang i18n parity & zero long dashes
    # ------------------------------------------------------------------
    def test_i18n_new_keys_all_11_locales_clean(self):
        files = sorted((SRC_DIR / "i18n").glob("*.json"))
        self.assertEqual(len(files), 11)
        loaded = {fp.stem: json.loads(fp.read_text(encoding="utf-8")) for fp in files}
        base_keys = set(loaded["en"].keys())
        required = {
            "titlebar_export_txt_clean",
            "titlebar_copy_clipboard_clean",
            "msg_transcript_clean_empty",
            "msg_standalone_analysis_failed",
        }
        self.assertTrue(required.issubset(base_keys))
        for lang, data in loaded.items():
            self.assertEqual(set(data.keys()), base_keys, f"Key mismatch in {lang}")
            for k in required:
                val = data[k]
                self.assertTrue(isinstance(val, str) and val.strip(), f"Empty {lang}.{k}")
                self.assertNotIn("\u2014", val, f"em-dash in {lang}.{k}")
                self.assertNotIn("\u2013", val, f"en-dash in {lang}.{k}")


if __name__ == "__main__":
    unittest.main()
