#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Fast regression tests covering:
  1. Welcome screen Multilingual UI layout, animated/instant Y-centering, script height sync,
     and symmetric #MultilingualInfoCard vertical padding.
  2. 11-locale i18n parity and zero long dashes for msg_multilingual_info & tt_multilingual_fallback.
  3. Multi-hour responsiveness & parity fixes (audio_engine, waveform geometry/painter/caches/bisect,
     canvas layout/resize/painter, editor_stats_controller).
  4. Multilingual B_zeros active_langs precision gate & MLX word lang tagging.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QImage, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QStackedWidget, QVBoxLayout, QWidget

import config
from engine.audio_engine import AudioEngine
from engine.language_id import (
    detect_b_zeros_window_switch,
    is_multilingual_backend_supported,
    transcribe_chunk_mlx_shared_encoder,
)
from engine.waveform import WaveformPeaks
from gui.components.transcription_canvas import TranscriptionCanvas
from gui.components.waveform_timeline import WaveformTimelineWidget
from gui.controllers.editor_stats_controller import EditorStatsController
from gui.views.welcome_view import build_welcome_view

_APP = QApplication.instance() or QApplication([])

ALL_LOCALES = ("en", "pl", "de", "es", "fr", "it", "nl", "pt", "ru", "uk", "zh")


class _StubEngine:
    def __init__(self, prefs=None, backend="cuda_fw"):
        self._prefs = dict(prefs or {})
        self._backend = backend
        self.os_doc = MagicMock()
        self.os_doc.get_resolve_installation_info.return_value = {"installed": False, "edition": "None"}
        self.os_doc.get_temp_folder.return_value = tempfile.gettempdir()
        self.resolve_handler = MagicMock()
        self.resolve_handler.is_connected.return_value = False
        self.resolve_handler.is_bridge_connected.return_value = False
        self.resolve_handler.get_resolve_edition_info.return_value = {"installed": False, "edition": "None"}
        self.resolve_handler.fps = 24.0
        self.load_pref_calls = 0

    def load_preferences(self):
        self.load_pref_calls += 1
        return dict(self._prefs)

    def save_preferences(self, d):
        self._prefs.update(d or {})

    def get_multilingual_support_status(self, raw_device=None):
        return (is_multilingual_backend_supported(self._backend), self._backend)

    def calculate_timeline_structure_with_cuts(self, words_data, fps, settings, *, update_anchors: bool = True):
        ae = AudioEngine.__new__(AudioEngine)
        ae.os_doc = self.os_doc
        ae.resolve_handler = self.resolve_handler
        return ae.calculate_timeline_structure_with_cuts(
            words_data, fps, settings, update_anchors=update_anchors
        )


class _StubWelcomeWin(QWidget):
    def __init__(self, engine, lang="en"):
        super().__init__()
        self.engine = engine
        self.lang = lang
        self.is_standalone = True
        self.current_source_type = "file"
        self.resolve_handler = engine.resolve_handler
        self._stack = QStackedWidget(self)
        self._stack.addWidget(QWidget())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._stack)

    def txt(self, key, default=None, **kwargs):
        t = config.TRANS.get(self.lang, {}).get(key)
        if t is None:
            t = config.TRANS["en"].get(key)
        if t is None:
            t = default if default is not None else key
        return t.format(**kwargs) if kwargs else t

    def _create_info_icon(self, key):
        lbl = QLabel("i")
        lbl.custom_tooltip_text = self.txt(key) if key else ""
        return lbl

    def _sync_script_edit_height(self, animated=False, duration=0):
        parent_ref = getattr(self, "slider_widget", None)
        w_row_acc = getattr(self, "w_row_acc", None)
        if w_row_acc is not None and w_row_acc.layout() is not None:
            w_row_acc.layout().activate()
        ref_w = getattr(self, "tgl_more_accurate", None) or w_row_acc
        ed = getattr(self, "welcome_script_edit", None)
        if not (parent_ref and ref_w and ed):
            return
        bottom_y = ref_w.mapTo(parent_ref, QPoint(0, ref_w.height())).y()
        top_y = ed.mapTo(parent_ref, QPoint(0, 0)).y()
        if top_y <= 0:
            top_y = config.S(22)
        target_h = bottom_y - top_y
        if target_h > config.S(50):
            ed.setFixedHeight(target_h)

    def _populate_timeline_track_combos(self):
        pass

    def _on_timeline_selected(self, *args):
        pass

    def _refresh_davinci_connection(self):
        pass

    def _on_more_accurate_toggled(self, *args):
        pass

    def _on_import_project(self):
        pass

    def _on_start_analysis(self):
        pass

    def _on_import_script(self):
        pass

    def _on_fast_silence(self):
        pass


class TestWelcomeMultilingualLayoutAndI18n(unittest.TestCase):
    def test_welcome_ml_instant_and_animated_centering_no_overlap_and_card_padding(self):
        for loc in ("en", "pl"):
            eng = _StubEngine(prefs={"gui_lang": loc, "lang": "", "ai_more_accurate": True})
            win = _StubWelcomeWin(eng, lang=loc)
            page = build_welcome_view(win)
            win._stack.addWidget(page)
            win._stack.setCurrentWidget(page)
            page.show_config(source_mode="file", animated=False)
            win.resize(config.S(1100), config.S(760))
            win.show()
            QCoreApplication.processEvents()

            y_norm = page.welcome_root.y()
            sa_bot_norm = win.source_area_0.mapTo(page.welcome_root, QPoint(0, win.source_area_0.height())).y()
            lang_top_norm = win._combo_lang.mapTo(page.welcome_root, QPoint(0, 0)).y()
            self.assertLessEqual(sa_bot_norm, lang_top_norm)

            # Instant expand
            win._combo_lang.blockSignals(True)
            win._combo_lang.setText(win._multilingual_lang_label)
            win._combo_lang.blockSignals(False)
            win._sync_multilingual_ui(animated=False)
            QCoreApplication.processEvents()

            y_ml = page.welcome_root.y()
            target_y = page._target_y(0)
            self.assertLess(y_ml, y_norm, f"Expected welcome_root to shift up in locale={loc}")
            self.assertLessEqual(abs(y_ml - target_y), 2)

            # Verify zero vertical overlap between SourceArea -> Language -> ML container -> More accurate
            sa_bot = win.source_area_0.mapTo(win.settings_container, QPoint(0, win.source_area_0.height())).y()
            lang_top = win._combo_lang.mapTo(win.settings_container, QPoint(0, 0)).y()
            lang_bot = win._combo_lang.mapTo(win.settings_container, QPoint(0, win._combo_lang.height())).y()
            ml_top = win._multilingual_fallback_container.mapTo(win.settings_container, QPoint(0, 0)).y()
            ml_bot = win._multilingual_fallback_container.mapTo(win.settings_container, QPoint(0, win._multilingual_fallback_container.height())).y()
            acc_top = win.w_row_acc.mapTo(win.settings_container, QPoint(0, 0)).y()

            self.assertLessEqual(sa_bot, lang_top, f"Source overlaps Language in {loc}")
            self.assertLessEqual(lang_bot, ml_top, f"Language overlaps ML container in {loc}")
            self.assertLessEqual(ml_bot, acc_top, f"ML container overlaps More accurate row in {loc}")

            # Symmetric padding, icon-free layout, 9.0pt font, and pure neutral charcoal palette inside #MultilingualInfoCard
            frame = win._w_multilingual_info_card.findChild(QFrame, "MultilingualInfoCard")
            self.assertIsNotNone(frame)
            frame_qss = frame.styleSheet().lower()
            self.assertIn("#202020", frame_qss)
            self.assertIn("#353535", frame_qss)
            self.assertNotIn("#1f2124", frame_qss)
            self.assertNotIn("#34373c", frame_qss)
            frame_labels = frame.findChildren(QLabel)
            self.assertEqual(len(frame_labels), 1, f"Expected icon-free single QLabel in {loc}, got {len(frame_labels)}")
            lbl = win._ml_info_lbl
            self.assertIs(frame_labels[0], lbl)
            self.assertEqual(lbl.font().pixelSize(), config.FS_PX(9.0))
            lbl_qss = lbl.styleSheet().lower()
            self.assertIn("#b8b8b8", lbl_qss)
            self.assertIn(f"font-size: {config.FS_PX(9.0)}px", lbl_qss)
            self.assertNotIn("#c2c7cc", lbl_qss)
            top_pad = lbl.geometry().top()
            bot_pad = frame.height() - lbl.geometry().bottom() - 1
            left_pad = lbl.geometry().left()
            right_pad = frame.width() - lbl.geometry().right() - 1
            self.assertLessEqual(abs(top_pad - bot_pad), 2, f"Asymmetric V padding in {loc}: top={top_pad}, bot={bot_pad}")
            self.assertLessEqual(abs(left_pad - right_pad), 2, f"Asymmetric H padding in {loc}: left={left_pad}, right={right_pad}")
            self.assertGreaterEqual(frame.height(), lbl.height() + 2 * config.S(10))

            # Script box bottom tracks More accurate toggle bottom
            acc_bot_s = win.tgl_more_accurate.mapTo(win.slider_widget, QPoint(0, win.tgl_more_accurate.height())).y()
            ed_bot_s = win.welcome_script_edit.mapTo(win.slider_widget, QPoint(0, win.welcome_script_edit.height())).y()
            self.assertLessEqual(abs(ed_bot_s - acc_bot_s), 2)

            # Animated collapse & re-expand drives both container height and welcome_root Y
            win._combo_lang.blockSignals(True)
            win._combo_lang.setText("English")
            win._combo_lang.blockSignals(False)
            win._sync_multilingual_ui(animated=True)
            anim = win._ml_fb_height_anim
            self.assertIsNotNone(anim)
            anim.setCurrentTime(anim.duration())
            QCoreApplication.processEvents()
            self.assertTrue(win._multilingual_fallback_container.isHidden())
            self.assertEqual(win._multilingual_fallback_container.height(), 0)
            self.assertLessEqual(abs(page.welcome_root.y() - y_norm), 2)

            win._combo_lang.blockSignals(True)
            win._combo_lang.setText(win._multilingual_lang_label)
            win._combo_lang.blockSignals(False)
            win._sync_multilingual_ui(animated=True)
            anim2 = win._ml_fb_height_anim
            anim2.setCurrentTime(anim2.duration() // 2)
            mid_y = page.welcome_root.y()
            mid_h = win._multilingual_fallback_container.height()
            self.assertGreater(mid_h, 0)
            self.assertLess(mid_y, y_norm)
            self.assertGreater(mid_y, y_ml)
            anim2.setCurrentTime(anim2.duration())
            QCoreApplication.processEvents()
            self.assertLessEqual(abs(page.welcome_root.y() - y_ml), 2)

            win.close()
            win.deleteLater()

    def test_all_11_i18n_key_parity_copy_and_no_long_dashes(self):
        i18n_dir = ROOT / "src" / "i18n"
        en_data = json.loads((i18n_dir / "en.json").read_text(encoding="utf-8"))
        en_keys = set(en_data.keys())
        for loc in ALL_LOCALES:
            p = i18n_dir / f"{loc}.json"
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(set(data.keys()), en_keys, f"Key mismatch in {loc}.json")
            for k in ("msg_multilingual_info", "tt_multilingual_fallback"):
                val = data[k]
                self.assertIsInstance(val, str)
                self.assertTrue(val.strip(), f"Empty {k} in {loc}.json")
                self.assertNotIn("\u2014", val, f"Em dash found in {loc}.{k}")
                self.assertNotIn("\u2013", val, f"En dash found in {loc}.{k}")
        self.assertIn("frequent language switches", en_data["msg_multilingual_info"].lower())
        self.assertNotIn("8-22", en_data["msg_multilingual_info"])


class TestLongRecordingPerfAndParity(unittest.TestCase):
    def test_compute_visual_gain_stride_accuracy_on_large_array(self):
        from gui.components.waveform.geometry import compute_visual_gain

        rng = np.random.default_rng(42)
        base = rng.normal(0.0, 0.04, size=200_000).astype(np.float32)
        p_max = np.abs(base)
        p_min = -p_max
        _ = compute_visual_gain(p_max[:256], p_min[:256])
        t0 = time.perf_counter()
        g_fast = compute_visual_gain(p_max, p_min)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        amp_all = np.maximum(np.abs(p_max), np.abs(p_min))
        p99 = float(np.percentile(amp_all, 99.0))
        g_exact = float(min(16.0, max(1.0, 0.55 / p99)))
        self.assertAlmostEqual(g_fast, g_exact, delta=0.25)
        self.assertLess(dt_ms, 25.0)

    def test_audio_engine_exact_frame_and_cut_parity(self):
        eng = AudioEngine.__new__(AudioEngine)
        eng.os_doc = MagicMock()
        eng.resolve_handler = MagicMock()
        words = [
            {
                "id": 0,
                "text": "hello",
                "start": 0.0,
                "end": 0.5,
                "status": "normal",
                "meta_asr_version": 2,
                "meta_audio_duration": 10.0,
                "meta_global_silence": [{"s": 1.2, "e": 2.4}, {"s": 5.0, "e": 6.2}],
            },
            {"id": 1, "text": "um", "start": 0.55, "end": 0.9, "status": "bad"},
            {"id": 2, "text": "world", "start": 2.5, "end": 3.2, "status": "normal"},
            {"id": 3, "text": "again", "start": 3.3, "end": 4.9, "status": "repeat"},
            {"id": 4, "text": "done", "start": 6.3, "end": 7.0, "status": "normal", "manual_locked_start": True},
        ]
        prefs = {
            "silence_cut": True,
            "silence_mark": False,
            "auto_cut_colors": ["Violet"],
            "panel_silence_min_dur": 0.2,
            "silence_cut_pct": 100.0,
            "silence_keep": 0.0,
            "silence_min_clip": 0.0,
            "audio_duration_s": 10.0,
        }
        fps = 24000.0 / 1001.0
        surv, cuts = eng.calculate_timeline_structure_with_cuts(words, fps, prefs)
        self.assertTrue(len(surv) >= 2)
        self.assertTrue(any(c["cut_type"] == "silence_cut" for c in cuts))
        self.assertTrue(any(c["cut_type"] == "red_cut" for c in cuts))
        for w in words:
            self.assertIn("anchor_start", w)
        # Word 4 has manual_locked_start -> exact start preserved
        self.assertAlmostEqual(words[4]["anchor_start"], 6.3, places=4)
        # Unedited ASR v2 words snap to exact frame grid
        self.assertAlmostEqual(words[2]["anchor_start"], round(2.5 * fps) / fps, places=6)

    def test_waveform_cache_gen_stability_bisect_and_tiled_hatch_smoke(self):
        eng = _StubEngine(prefs={"silence_cut": True, "auto_cut_colors": ["Violet"], "panel_silence_min_dur": 0.2})
        mw = QWidget()
        mw.engine = eng
        mw.stats_ctrl = EditorStatsController(mw)
        mw._update_text_cut_preview = lambda s=None, c=None, auto_cut_colors=None: mw.stats_ctrl.update_text_cut_preview(
            s, c, auto_cut_colors=auto_cut_colors
        )
        mw.color_cut_buttons = {}
        mw.text_canvas = MagicMock()

        wt = WaveformTimelineWidget(main_window=mw)
        wt.resize(900, 180)
        words = [
            {
                "id": 0,
                "text": "alpha",
                "start": 0.0,
                "end": 1.0,
                "status": "bad",
                "meta_asr_version": 2,
                "meta_audio_duration": 20.0,
                "meta_global_silence": [{"s": 2.0, "e": 3.0}, {"s": 6.0, "e": 7.5}, {"s": 14.0, "e": 15.0}],
            },
            {"id": 1, "text": "beta", "start": 3.2, "end": 5.5, "status": "normal"},
            {"id": 2, "text": "gamma", "start": 8.0, "end": 12.0, "status": "normal"},
        ]
        n_peaks = 20 * 100
        p_max = np.full(n_peaks, 0.4, dtype=np.float32)
        p_min = np.full(n_peaks, -0.4, dtype=np.float32)
        p_rms = np.full(n_peaks, 0.25, dtype=np.float32)
        peaks = WaveformPeaks(duration=20.0, points_per_second=100, peaks_max=p_max, peaks_min=p_min, peaks_rms=p_rms)
        wt.set_waveform_data(peaks, clip_name="test")
        wt.set_words_data(words)

        gen_after_load = wt._words_cache_gen
        # color_only=True with same list/len MUST NOT bump _words_cache_gen
        wt.set_words_data(words, color_only=True)
        self.assertEqual(wt._words_cache_gen, gen_after_load)
        # Silence recalc and zoom MUST NOT bump _words_cache_gen
        pref_calls_before = eng.load_pref_calls
        wt._recalculate_cut_ranges()
        self.assertEqual(eng.load_pref_calls - pref_calls_before, 1)
        self.assertEqual(wt._words_cache_gen, gen_after_load)
        wt.set_zoom(8.0, center_time=6.5)
        self.assertEqual(wt._words_cache_gen, gen_after_load)

        # Bisect silence handles matches only visible range
        handles = wt.get_silence_boundary_handles()
        self.assertTrue(any(abs(h["time"] - 6.0) < 0.1 for h in handles))
        self.assertFalse(any(abs(h["time"] - 14.0) < 0.1 for h in handles))

        # Smoke test tiled hatch brush path (zoom >= 5.0 -> hatch_alpha == 150)
        wt._needs_pixmap_rebuild = True
        wt._rebuild_waveform_pixmap()
        self.assertIsNotNone(wt._waveform_pixmap)
        self.assertTrue(bool(getattr(wt, "_hatch_brush_cache", {})))

        wt.deleteLater()
        mw.deleteLater()

    def test_canvas_layout_parity_and_resize_coalesce(self):
        eng = _StubEngine(prefs={"view_mode": "segmented", "editor_font_size": 12, "editor_line_height": 7})
        mw = QWidget()
        mw.engine = eng
        mw.show_hidden_start = False
        canvas = TranscriptionCanvas(main_window=mw)
        canvas.resize(640, 400)
        words = [
            {"id": i, "text": f"word{i}", "start": i * 0.4, "end": i * 0.4 + 0.35, "status": "bad" if i % 7 == 0 else "normal", "is_segment_start": (i % 10 == 0)}
            for i in range(40)
        ]
        canvas.load_data(words, refresh_preview=False)
        for w in words:
            self.assertIn("_rect", w)
            self.assertIn("_calc_w", w)
            self.assertIn("_display_text", w)
        # Render smoke test (cached dimmed QColors + hoisted toggles)
        img = QImage(640, 400, QImage.Format_ARGB32_Premultiplied)
        canvas.render(img)
        canvas.deleteLater()
        mw.deleteLater()

    def test_snapshot_undo_and_load_data_clear_stale_widths_after_font_change(self):
        import copy
        from handlers.undo_manager import UndoManager

        eng = _StubEngine(prefs={"view_mode": "segmented", "editor_font_size": 12, "editor_line_height": 7})
        mw = QWidget()
        mw.engine = eng
        mw.show_hidden_start = False
        canvas = TranscriptionCanvas(main_window=mw)
        canvas.resize(640, 400)
        mw.text_canvas = canvas
        mw.stats_ctrl = EditorStatsController(mw)
        mw._rebuild_segments_and_refresh_editor = mw.stats_ctrl.rebuild_segments_and_refresh_editor

        words_12 = [
            {"id": 0, "text": "internationalization", "start": 0.0, "end": 1.0, "status": "normal", "is_segment_start": True},
            {"id": 1, "text": "measurement", "start": 1.1, "end": 1.8, "status": "normal"},
        ]
        canvas.load_data(words_12, refresh_preview=False)
        w12_width = canvas.words_data[0]["_calc_w"]
        ts12_width = canvas.words_data[0]["_ts_calc_w"]

        undo_mgr = UndoManager(mw, canvas)
        snap_before = copy.deepcopy(canvas.words_data)
        self.assertEqual(snap_before[0]["_calc_w"], w12_width)
        undo_mgr.push({
            "type": "snapshot",
            "changes": True,
            "words_data": snap_before,
            "manual_edits": {},
        })

        # Simulate inline edit on current words
        canvas.words_data[0]["text"] = "editedword"
        canvas.recalculate_layout()

        # Change font from 12pt -> 22pt and invalidate font cache
        eng.save_preferences({"editor_font_size": 22})
        canvas.invalidate_font_cache()
        canvas.recalculate_layout()
        w22_width = canvas.words_data[0]["_calc_w"]
        self.assertGreater(w22_width, 0)

        # Measure expected 22pt width for original word text directly
        _, _, metrics_22, _, ts_metrics_22, _, _ = canvas._get_font_and_metrics()
        expected_22_w = metrics_22.horizontalAdvance("internationalization")
        expected_22_ts_w = ts_metrics_22.horizontalAdvance(canvas.words_data[0]["_ts_text"])
        self.assertGreater(expected_22_w, w12_width)
        self.assertGreater(expected_22_ts_w, ts12_width)

        # Snapshot Undo MUST strip stale 12pt widths so restored word measures at 22pt
        undo_mgr.undo()
        self.assertEqual(canvas.words_data[0]["text"], "internationalization")
        self.assertEqual(canvas.words_data[0]["_calc_w"], expected_22_w)
        self.assertNotEqual(canvas.words_data[0]["_calc_w"], w12_width)
        self.assertEqual(canvas.words_data[0]["_ts_calc_w"], expected_22_ts_w)

        # load_data() after font change / invalidate_font_cache() MUST also clear stale widths
        stale_incoming = copy.deepcopy(snap_before)
        eng.save_preferences({"editor_font_size": 12})
        canvas.invalidate_font_cache()
        # Inject artificially stale 22pt width into incoming words
        stale_incoming[0]["_calc_w"] = expected_22_w
        canvas.load_data(stale_incoming, refresh_preview=False)
        self.assertEqual(canvas.words_data[0]["_calc_w"], w12_width)

        canvas.deleteLater()
        mw.deleteLater()

    def test_asr_v1_negative_offset_and_update_anchors_false_parity(self):
        import copy

        eng = AudioEngine.__new__(AudioEngine)
        eng.os_doc = MagicMock()
        eng.resolve_handler = MagicMock()

        base_words = [
            {
                "id": 0,
                "text": "intro",
                "start": 0.02,
                "end": 1.2,
                "status": "normal",
                "meta_asr_version": 1,
                "meta_audio_duration": 8.0,
                "meta_global_silence": [{"s": 1.8, "e": 2.6}, {"s": 4.2, "e": 5.0}],
            },
            {"id": 1, "text": "overlap", "start": 0.5, "end": 3.0, "status": "normal"},
            {"id": 2, "text": "um", "start": 2.7, "end": 3.1, "status": "bad"},
            {"id": 3, "text": "next", "start": 3.2, "end": 4.0, "status": "normal"},
            {"id": 4, "text": "locked", "start": 5.2, "end": 6.0, "status": "bad", "manual_locked_start": True},
        ]
        fps = 24.0
        prefs = {
            "offset": -0.05,  # offset_f = -1 frame at 24fps
            "silence_cut": True,
            "silence_mark": False,
            "auto_cut_colors": ["Violet"],
            "panel_silence_min_dur": 0.2,
            "silence_cut_pct": 100.0,
            "silence_keep": 0.0,
            "silence_min_clip": 0.0,
            "audio_duration_s": 8.0,
        }

        words_true = copy.deepcopy(base_words)
        surv_true, cuts_true = eng.calculate_timeline_structure_with_cuts(
            words_true, fps, prefs, update_anchors=True
        )

        # Negative offset_s=-0.05 -> offset_f=-1: word 0 clamps to 0.0, word 1/2/3 shift -1 frame
        self.assertEqual(words_true[0]["anchor_start"], 0.0)
        self.assertAlmostEqual(words_true[1]["anchor_start"], (round(0.5 * fps) - 1) / fps, places=6)
        self.assertAlmostEqual(words_true[2]["anchor_start"], (round(2.7 * fps) - 1) / fps, places=6)
        self.assertAlmostEqual(words_true[3]["anchor_start"], (round(3.2 * fps) - 1) / fps, places=6)
        # Manual lock preserves exact start
        self.assertAlmostEqual(words_true[4]["anchor_start"], 5.2, places=4)

        # Because word 1 (chunk 0) ends at 3.0 > silence end 2.6, chunk 1 ('bad') MUST NOT
        # pull its left boundary back into silence (prev_spoken_end_s semantics preserved).
        bad_cuts = [c for c in cuts_true if c.get("source_type") == "bad"]
        self.assertTrue(len(bad_cuts) >= 1)
        expected_bad_start_f = int(round(2.7 * fps)) - 1
        self.assertEqual(bad_cuts[0]["s"], expected_bad_start_f)

        # update_anchors=False MUST match update_anchors=True bit-for-bit on surviving_ops & cut_ops
        # and leave existing anchor_start untouched (while still initializing missing ones).
        words_false = copy.deepcopy(words_true)
        sentinel = 12.3456
        words_false[1]["anchor_start"] = sentinel
        del words_false[3]["anchor_start"]
        surv_false, cuts_false = eng.calculate_timeline_structure_with_cuts(
            words_false, fps, prefs, update_anchors=False
        )
        self.assertEqual(surv_false, surv_true)
        self.assertEqual(cuts_false, cuts_true)
        self.assertEqual(words_false[1]["anchor_start"], sentinel)
        self.assertAlmostEqual(words_false[3]["anchor_start"], words_true[3]["anchor_start"], places=6)


class TestMultilingualPrecisionAndMlxParity(unittest.TestCase):
    def test_detect_b_zeros_active_langs_rejects_phantom_ja(self):
        # Phantom 'ja' at p2=0.29 when active_langs={'en', 'pl'} -> rejected
        self.assertEqual(
            detect_b_zeros_window_switch(
                [("en", 0.42), ("ja", 0.289), ("pl", 0.11)],
                "en",
                active_langs={"en", "pl"},
            ),
            ("en", 0.42, "chunk"),
        )
        # Active 'pl' at p2=0.29 -> rescued
        self.assertEqual(
            detect_b_zeros_window_switch(
                [("en", 0.42), ("pl", 0.29), ("de", 0.11)],
                "en",
                active_langs={"en", "pl"},
            ),
            ("pl", 0.29, "lid_sub"),
        )
        # Strong unseen 'de' at p1=0.65 (Rule A) -> still accepted!
        self.assertEqual(
            detect_b_zeros_window_switch(
                [("de", 0.65), ("en", 0.20), ("pl", 0.05)],
                "en",
                active_langs={"en", "pl"},
            ),
            ("de", 0.65, "lid"),
        )
        # Unseen language with very strong Rule B (p2=0.42 >= 2.0 * p3) -> accepted
        self.assertEqual(
            detect_b_zeros_window_switch(
                [("en", 0.43), ("de", 0.42), ("pl", 0.10)],
                "en",
                active_langs={"en", "pl"},
            ),
            ("de", 0.42, "lid_sub"),
        )

    def test_mlx_shared_encoder_tags_word_lang(self):
        fake_mlx = SimpleNamespace(
            transcribe=lambda *a, **kw: {
                "segments": [
                    {
                        "words": [
                            {"word": " hello", "start": 0.1, "end": 0.5, "probability": 0.99},
                            {"word": " world", "start": 0.5, "end": 0.9, "probability": 0.98},
                        ]
                    }
                ]
            }
        )
        fake_audio = np.zeros(16000, dtype=np.float32)
        fake_model = SimpleNamespace(
            detect_language=lambda mel: {"en": 0.92, "pl": 0.05},
            dims=SimpleNamespace(n_mels=80, n_vocab=51865),
        )
        fake_audio_mod = SimpleNamespace(
            log_mel_spectrogram=lambda a, n_mels=80: np.zeros((80, 100), dtype=np.float32),
            pad_or_trim=lambda arr, n, axis=-2: arr,
        )
        fake_load_mod = SimpleNamespace(load_model=lambda p: fake_model)
        with patch.dict(
            sys.modules,
            {
                "mlx_whisper": fake_mlx,
                "mlx_whisper.audio": fake_audio_mod,
                "mlx_whisper.load_models": fake_load_mod,
            },
        ):
            words_out, chosen_lang, conf, src = transcribe_chunk_mlx_shared_encoder(
                mlx_model_path="/fake/mlx",
                chunk_audio=fake_audio,
                offset_s=0.0,
                keep_s=0.0,
                keep_e=2.0,
                is_last=True,
                fallback_lang="pl",
                prev_confident_lang=None,
                prompt_for_lang_fn=lambda l: "",
            )
        self.assertEqual(chosen_lang, "en")
        self.assertEqual(src, "lid")
        self.assertEqual(len(words_out), 2)
        self.assertEqual([w["lang"] for w in words_out], ["en", "en"])


class TestScaleSegfaultStandaloneAndHardwareFixes(unittest.TestCase):
    def test_scale_rebuild_with_boost_volume_150_no_segfault_and_no_mapto_warning(self):
        from PySide6.QtCore import QEventLoop, QTimer, qInstallMessageHandler
        from gui.dialogs.update_dialog import UpdateCheckThread
        from gui.main_window import BadWordsGUI

        UpdateCheckThread._checked = True
        UpdateCheckThread._cached_result = ("4.0.1", "https://github.com", "https://gitlab.com", "")

        orig_mode = config.UI_SCALE_MODE
        orig_pct = config.UI_SCALE_PERCENT
        qt_warnings = []

        def _msg_handler(mode, ctx, msg):
            qt_warnings.append(str(msg))

        prev_handler = qInstallMessageHandler(_msg_handler)

        prefs = dict(config.DEFAULT_SETTINGS)
        prefs["gui_lang"] = "en"
        prefs["preview_audio_volume"] = 150
        prefs["auto_check_updates"] = False
        prefs["ui_scale_mode"] = "manual"
        prefs["ui_scale_pct"] = 100

        state = dict(prefs)
        engine = MagicMock()
        engine.load_preferences.side_effect = lambda: dict(state)
        engine.save_preferences.side_effect = lambda d: state.update(d or {})
        engine.get_available_models.return_value = []
        engine.get_multilingual_support_status.return_value = (True, "cuda_fw")
        engine.os_doc = MagicMock()
        engine.os_doc.get_temp_folder.return_value = tempfile.gettempdir()
        engine.os_doc.get_saves_folder.return_value = tempfile.gettempdir()
        engine.os_doc.get_resolve_installation_info.return_value = {"installed": False, "edition": "None"}

        rh = MagicMock()
        rh.is_connected.return_value = False
        rh.is_bridge_connected.return_value = False
        rh.get_all_timelines.return_value = []
        rh.get_resolve_edition_info.return_value = {"installed": False, "edition": "None"}
        rh.fps = 24.0
        engine.resolve_handler = rh

        orig_pop = BadWordsGUI._populate_timeline_track_combos
        orig_tel = BadWordsGUI.check_telemetry
        orig_upd = BadWordsGUI._start_update_check
        orig_pre = BadWordsGUI._preload_settings
        BadWordsGUI._populate_timeline_track_combos = lambda self, *a, **kw: None
        BadWordsGUI.check_telemetry = lambda self, *a, **kw: None
        BadWordsGUI._start_update_check = lambda self, *a, **kw: None
        BadWordsGUI._preload_settings = lambda self, *a, **kw: None

        def _pump_ms(ms: int) -> None:
            loop = QEventLoop()
            QTimer.singleShot(ms, loop.quit)
            loop.exec()
            QCoreApplication.processEvents()

        win = None
        try:
            config.apply_ui_scaling(mode="manual", pct=100)
            win = BadWordsGUI(engine, rh)
            win.show()
            win.resize(1100, 740)
            _pump_ms(40)

            # Ensure boost QAudioBufferOutput path is active at 150% volume when QtMultimedia supports it
            ap = getattr(win, "audio_preview", None)
            self.assertIsNotNone(ap)
            if ap.player is not None and ap._audio_buffer_output is not None and hasattr(ap.player, "audioBufferOutput"):
                self.assertIs(ap.player.audioBufferOutput(), ap._audio_buffer_output)

            qt_warnings.clear()

            # Rebuild 100% -> 125% -> 100% and wait >= 100ms after each so deleteLater() fires cleanly
            for pct in (125, 100):
                state["ui_scale_pct"] = pct
                config.apply_ui_scaling(mode="manual", pct=pct)
                win.rebuild_ui_for_scale()
                _pump_ms(120)

            mapto_warns = [w for w in qt_warnings if "mapTo" in w and "parent hierarchy" in w]
            self.assertEqual(mapto_warns, [], f"Unexpected mapTo warnings during scale rebuild: {mapto_warns}")
        finally:
            BadWordsGUI._populate_timeline_track_combos = orig_pop
            BadWordsGUI.check_telemetry = orig_tel
            BadWordsGUI._start_update_check = orig_upd
            BadWordsGUI._preload_settings = orig_pre
            if win is not None:
                try:
                    _APP.removeEventFilter(win)
                    if getattr(win, "_global_app_filter", None):
                        _APP.removeEventFilter(win._global_app_filter)
                except Exception:
                    pass
                try:
                    if getattr(win, "audio_preview", None) is not None:
                        win.audio_preview._teardown_audio_buffer_output()
                except Exception:
                    pass
                win.closeEvent = lambda e: e.accept()
                win.close()
                win.deleteLater()
                _pump_ms(60)
            config.apply_ui_scaling(mode=orig_mode, pct=orig_pct)
            qInstallMessageHandler(prev_handler)

    def test_standalone_subprocess_parity_and_temp_cleanup(self):
        import copy
        import algorithms

        runner_path = ROOT / "src" / "engine" / "standalone_analyze_runner.py"
        self.assertTrue(runner_path.is_file(), "standalone_analyze_runner.py must exist permanently")

        sample_words = [
            {"id": 0, "text": "Today", "start": 0.0, "end": 0.3, "status": "normal"},
            {"id": 1, "text": "we", "start": 0.32, "end": 0.45, "status": "normal"},
            {"id": 2, "text": "talk", "start": 0.47, "end": 0.7, "status": "normal"},
            {"id": 3, "text": "about", "start": 0.72, "end": 1.0, "status": "normal"},
            {"id": 4, "text": "Today", "start": 1.5, "end": 1.8, "status": "normal"},
            {"id": 5, "text": "we", "start": 1.82, "end": 1.95, "status": "normal"},
            {"id": 6, "text": "talk", "start": 1.97, "end": 2.2, "status": "normal"},
            {"id": 7, "text": "about", "start": 2.22, "end": 2.5, "status": "normal"},
            {"id": 8, "text": "editing", "start": 2.52, "end": 3.0, "status": "normal"},
        ]

        expected_words, expected_count = algorithms.analyze_repeats(copy.deepcopy(sample_words), show_inaudible=True)
        expected_words = algorithms.absorb_inaudible_into_repeats(expected_words)

        with tempfile.TemporaryDirectory() as tmpdir:
            eng = AudioEngine.__new__(AudioEngine)
            eng.os_doc = MagicMock()
            eng.os_doc.get_temp_folder.return_value = tmpdir
            eng.os_doc.get_subprocess_kwargs.return_value = {}
            eng._get_python_executable = lambda: sys.executable

            sub_words, sub_count = eng.run_standalone_in_subprocess(copy.deepcopy(sample_words), show_inaudible=True)
            self.assertEqual(sub_count, expected_count)
            self.assertEqual([w.get("status") for w in sub_words], [w.get("status") for w in expected_words])
            self.assertEqual([w.get("algo_status") for w in sub_words], [w.get("algo_status") for w in expected_words])
            leftovers = [f for f in os.listdir(tmpdir) if f.startswith("standalone_") and f.endswith(".json")]
            self.assertEqual(leftovers, [], f"Leftover temp JSON files: {leftovers}")

    def test_probe_nvidia_driver_info_no_unbound_local_error(self):
        from engine import hardware

        hardware.reset_hardware_caches()
        fake_res = SimpleNamespace(returncode=0, stdout="560.35.03, NVIDIA GeForce GTX 1080 Ti, 6.1\n", stderr="")

        # First call with force=True + custom runner
        info_forced = hardware.probe_nvidia_driver_info(force=True, runner=lambda *a, **kw: fake_res, is_mac=False)
        self.assertTrue(info_forced["present"])
        self.assertEqual(info_forced["driver_major"], 560)
        self.assertTrue(info_forced["cuda_12_ok"])

        # Cached path (force=False, runner=None, is_mac=None) MUST NOT raise UnboundLocalError
        with patch.object(hardware.sys, "platform", "linux"), \
             patch.object(hardware, "is_subprocess_mocked", return_value=False), \
             patch.object(hardware, "find_nvidia_smi", return_value="/usr/bin/nvidia-smi"), \
             patch.object(hardware.subprocess, "run", return_value=fake_res):
            hardware.reset_hardware_caches()
            info_cached_1 = hardware.probe_nvidia_driver_info(force=False)
            self.assertTrue(info_cached_1["present"])
            self.assertIsNotNone(hardware._NVIDIA_DRIVER_CACHE)
            self.assertEqual(hardware._NVIDIA_DRIVER_CACHE["driver_major"], 560)
            info_cached_2 = hardware.probe_nvidia_driver_info(force=False)
            self.assertEqual(info_cached_2["driver_major"], 560)
        hardware.reset_hardware_caches()

    def test_autosave_adaptive_large_project_timings(self):
        from handlers.autosave_manager import AutoSaveManager

        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = AutoSaveManager(MagicMock(), tmpdir)
            self.assertEqual(mgr._effective_timings(), (3000, 15000))
            mgr._last_word_count = 4500
            self.assertEqual(mgr._effective_timings(), (10000, 45000))
            # Custom test overrides remain respected
            mgr._DEBOUNCE_MS = 50
            mgr._MAX_WAIT_MS = 200
            self.assertEqual(mgr._effective_timings(), (50, 200))
            mgr.stop()


if __name__ == "__main__":
    unittest.main()
