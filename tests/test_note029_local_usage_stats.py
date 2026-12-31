#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for PO Note #029: purely local, read-only all-time usage stats.
Targets < 3s on RPi 5 (no full BadWordsGUI() boot).
"""

import copy
import json
import math
import os
import pathlib
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import config  # noqa: E402
from config.settings_defaults import DEFAULT_SETTINGS, DEFAULT_USER_DATA  # noqa: E402
from engine.usage_stats import (  # noqa: E402
    DEFAULT_LOCAL_USAGE_STATS,
    compute_run_usage,
    estimate_whisper_tokens,
    format_audio_duration,
    format_compact_count,
    format_count,
    get_usage_stats,
    normalize_usage_stats,
    record_analysis_usage,
    reset_usage_stats,
)
from osdoc import OSDoctor  # noqa: E402


EXPECTED_I18N_KEYS = (
    "header_local_usage_stats",
    "stats_label_audio",
    "stats_label_sessions",
    "stats_label_words",
    "stats_label_est_tokens",
    "stats_local_note",
    "btn_stats_reset",
    "msg_stats_reset_title",
    "msg_stats_reset_desc",
    "tt_stats_est_tokens",
    "welcome_usage_pill",
    "welcome_usage_pill_no_tokens",
    "tt_welcome_usage_pill",
)


class _TempOSDoc:
    """Minimal atomic temp-file os_doc matching OSDoctor's set_pref/user_data interface."""

    def __init__(self, tmp_dir: str, user_data=None):
        self.user_file = os.path.join(tmp_dir, "user.json")
        self.settings_file = os.path.join(tmp_dir, "settings.json")
        self.user_data = copy.deepcopy(DEFAULT_USER_DATA)
        if isinstance(user_data, dict):
            self.user_data.update(copy.deepcopy(user_data))
        self.settings = copy.deepcopy(DEFAULT_SETTINGS)
        self.is_win = False
        self.is_mac = False

    def get_resolve_edition_info(self):
        return {"edition": "Studio", "is_21_1_or_newer": False}

    def get_telemetry_pref(self, key):
        return self.user_data.get(key)

    def set_telemetry_pref(self, key, value):
        self.user_data[key] = copy.deepcopy(value)
        with open(self.user_file, "w", encoding="utf-8") as f:
            json.dump(self.user_data, f)

    def set_pref(self, key, value):
        if key in DEFAULT_USER_DATA:
            self.user_data[key] = copy.deepcopy(value)
            with open(self.user_file, "w", encoding="utf-8") as f:
                json.dump(self.user_data, f)
        else:
            self.settings[key] = copy.deepcopy(value)
            with open(self.settings_file, "w", encoding="utf-8") as f:
                json.dump(self.settings, f)


class TestUsageStatsPureHelpers(unittest.TestCase):
    def test_format_audio_duration_rounding_and_bounds(self):
        self.assertEqual(format_audio_duration(0), "0 min")
        self.assertEqual(format_audio_duration(1), "1 s")
        self.assertEqual(format_audio_duration(45), "45 s")
        self.assertEqual(format_audio_duration(59.8), "1 min")
        self.assertEqual(format_audio_duration(60), "1 min")
        self.assertEqual(format_audio_duration(3599.7), "1 h")
        self.assertEqual(format_audio_duration(5100), "1 h 25 min")
        self.assertEqual(format_audio_duration(360000), "100 h")
        self.assertEqual(format_audio_duration(3600000), "1 000 h")
        self.assertEqual(format_audio_duration(-12), "0 min")
        self.assertEqual(format_audio_duration(float("nan")), "0 min")
        self.assertEqual(format_audio_duration(float("inf")), "0 min")

    def test_format_count_and_compact_count(self):
        self.assertEqual(format_count(0), "0")
        self.assertEqual(format_count(950), "950")
        self.assertEqual(format_count(128450), "128 450")
        self.assertEqual(format_count(1234567), "1 234 567")
        self.assertEqual(format_count(-5), "0")

        self.assertEqual(format_compact_count(0), "0")
        self.assertEqual(format_compact_count(950), "950")
        self.assertEqual(format_compact_count(12000), "12k")
        self.assertEqual(format_compact_count(12400), "12.4k")
        self.assertEqual(format_compact_count(1200000), "1.2M")
        self.assertEqual(format_compact_count(2000000), "2M")
        self.assertEqual(format_compact_count(999990), "1M")

    def test_estimate_whisper_tokens_multilingual(self):
        self.assertEqual(estimate_whisper_tokens(""), 0)
        self.assertEqual(estimate_whisper_tokens("   \t\n "), 0)
        self.assertGreaterEqual(estimate_whisper_tokens("hello"), 1)
        en_tok = estimate_whisper_tokens("hello world")
        pl_tok = estimate_whisper_tokens("zażółć gęślą jaźń")
        ru_tok = estimate_whisper_tokens("привет мир")
        cjk_tok = estimate_whisper_tokens("你好世界")
        self.assertEqual(en_tok, 4)
        self.assertGreater(pl_tok, 4)
        self.assertGreater(ru_tok, 3)
        self.assertEqual(cjk_tok, 4)
        self.assertEqual(estimate_whisper_tokens("hello你好"), 4)

    def test_normalize_usage_stats_sanitizes_corrupt_values(self):
        self.assertEqual(normalize_usage_stats(None), DEFAULT_LOCAL_USAGE_STATS)
        self.assertEqual(normalize_usage_stats("bad"), DEFAULT_LOCAL_USAGE_STATS)
        cleaned = normalize_usage_stats({
            "audio_seconds": float("nan"),
            "sessions": -3,
            "words": True,
            "est_tokens": "oops",
        })
        self.assertEqual(cleaned, DEFAULT_LOCAL_USAGE_STATS)

        cleaned_inf = normalize_usage_stats({
            "audio_seconds": float("inf"),
            "sessions": 4.9,
            "words": "120",
            "est_tokens": 200,
        })
        self.assertEqual(cleaned_inf, {
            "audio_seconds": 0.0,
            "sessions": 4,
            "words": 120,
            "est_tokens": 200,
        })

        # Fresh copy returned every time
        a = normalize_usage_stats(None)
        a["sessions"] = 99
        self.assertEqual(DEFAULT_LOCAL_USAGE_STATS["sessions"], 0)

    def test_compute_run_usage_normal_and_fast_silence(self):
        self.assertIsNone(compute_run_usage([]))
        self.assertIsNone(compute_run_usage(None))
        self.assertIsNone(compute_run_usage([{"type": "silence", "text": "", "end": 0.0}]))

        # Normal ASR with meta_audio_duration and silence entries skipped
        words = [
            {"text": "Hello", "start": 0.0, "end": 0.4, "meta_audio_duration": 125.5},
            {"text": "", "type": "silence", "start": 0.4, "end": 1.2},
            {"text": "   ", "start": 1.2, "end": 1.5},
            {"text": "world", "start": 1.5, "end": 2.0},
        ]
        delta = compute_run_usage(words)
        self.assertEqual(delta["audio_seconds"], 125.5)
        self.assertEqual(delta["sessions"], 1)
        self.assertEqual(delta["words"], 2)
        self.assertEqual(delta["est_tokens"], 4)

        # Fallback to max end when meta_audio_duration absent
        no_meta = [
            {"text": "One", "start": 0.0, "end": 1.0},
            {"text": "Two", "start": 1.0, "end": 7.25},
        ]
        delta_fb = compute_run_usage(no_meta)
        self.assertEqual(delta_fb["audio_seconds"], 7.25)
        self.assertEqual(delta_fb["words"], 2)

        # Fast Silence via sentinel text
        fs_sentinel = [{"text": "[FAST_SILENCE_TRACK]", "end": 60.0}]
        delta_fs1 = compute_run_usage(fs_sentinel)
        self.assertEqual(delta_fs1, {"audio_seconds": 60.0, "sessions": 1, "words": 0, "est_tokens": 0})

        # Fast Silence via flag even after localized banner replaced sentinel text
        fs_localized = [{"text": "[Tryb wykrywania ciszy: przejrzyj cięcia]", "meta_audio_duration": 90.0}]
        delta_fs2 = compute_run_usage(fs_localized, is_fast_silence=True)
        self.assertEqual(delta_fs2, {"audio_seconds": 90.0, "sessions": 1, "words": 0, "est_tokens": 0})

        # Fast Silence via meta flag
        fs_meta = [{"text": "[Localized banner]", "meta_is_fast_silence": True, "end": 42.0}]
        delta_fs3 = compute_run_usage(fs_meta)
        self.assertEqual(delta_fs3, {"audio_seconds": 42.0, "sessions": 1, "words": 0, "est_tokens": 0})


class TestUsageStatsPersistenceAndIsolation(unittest.TestCase):
    def test_defaults_isolation(self):
        self.assertIn("local_usage_stats", DEFAULT_USER_DATA)
        self.assertNotIn("local_usage_stats", DEFAULT_SETTINGS)

    def test_record_accumulate_and_reset_persists_to_user_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            os_doc = _TempOSDoc(tmp)
            words = [{"text": "Hello", "end": 1.0, "meta_audio_duration": 600.0}, {"text": "world", "end": 2.0}]
            res1 = record_analysis_usage(os_doc, words)
            self.assertEqual(res1["sessions"], 1)
            self.assertEqual(res1["words"], 2)
            self.assertEqual(res1["audio_seconds"], 600.0)
            self.assertTrue(os.path.isfile(os_doc.user_file))
            self.assertFalse(os.path.isfile(os_doc.settings_file))

            res2 = record_analysis_usage(os_doc, [{"text": "[Localized banner]", "end": 120.0}], is_fast_silence=True)
            self.assertEqual(res2["sessions"], 2)
            self.assertEqual(res2["words"], 2)
            self.assertEqual(res2["audio_seconds"], 720.0)
            self.assertEqual(res2["est_tokens"], res1["est_tokens"])

            # DEFAULT_USER_DATA must never be mutated
            self.assertEqual(DEFAULT_USER_DATA["local_usage_stats"]["sessions"], 0)
            self.assertEqual(DEFAULT_USER_DATA["local_usage_stats"]["audio_seconds"], 0.0)

            reset_res = reset_usage_stats(os_doc)
            self.assertEqual(reset_res, DEFAULT_LOCAL_USAGE_STATS)
            self.assertEqual(get_usage_stats(os_doc), DEFAULT_LOCAL_USAGE_STATS)

            with open(os_doc.user_file, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["local_usage_stats"], DEFAULT_LOCAL_USAGE_STATS)

    def test_osdoc_load_user_data_deepcopy_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_path = os.path.join(tmp, "user.json")
            with open(user_path, "w", encoding="utf-8") as f:
                json.dump({"uuid": "abc", "telemetry_opt_in": False}, f)
            fake = SimpleNamespace(user_file=user_path)
            loaded = OSDoctor.load_user_data(fake)
            self.assertIn("local_usage_stats", loaded)
            loaded["local_usage_stats"]["sessions"] = 777
            loaded["local_usage_stats"]["words"] = 9999
            self.assertEqual(DEFAULT_USER_DATA["local_usage_stats"]["sessions"], 0)
            self.assertEqual(DEFAULT_USER_DATA["local_usage_stats"]["words"], 0)

    def test_record_analysis_usage_never_raises_on_broken_osdoc(self):
        broken = MagicMock()
        broken.user_data = {}
        broken.set_pref.side_effect = OSError("disk full")
        res = record_analysis_usage(broken, [{"text": "Hi", "end": 5.0}])
        self.assertIsNone(res)


class TestI18nParityNote029(unittest.TestCase):
    def test_all_11_languages_have_all_keys_clean_dashes_and_placeholders(self):
        i18n_dir = _REPO_ROOT / "src" / "i18n"
        langs = ["de", "en", "es", "fr", "it", "nl", "pl", "pt", "ru", "uk", "zh"]
        ph_re = re.compile(r"\{[a-z_]+\}")
        en_data = json.loads((i18n_dir / "en.json").read_text(encoding="utf-8"))
        for lang in langs:
            data = json.loads((i18n_dir / f"{lang}.json").read_text(encoding="utf-8"))
            for key in EXPECTED_I18N_KEYS:
                self.assertIn(key, data, f"Missing {lang}.{key}")
                val = data[key]
                self.assertIsInstance(val, str)
                self.assertTrue(val.strip(), f"Empty {lang}.{key}")
                self.assertNotIn("\u2014", val, f"Em dash in {lang}.{key}")
                self.assertNotIn("\u2013", val, f"En dash in {lang}.{key}")
                self.assertEqual(
                    sorted(ph_re.findall(val)),
                    sorted(ph_re.findall(en_data[key])),
                    f"Placeholder mismatch in {lang}.{key}",
                )


class TestNote029WidgetsAndHooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _make_engine(self, os_doc, lang="en"):
        eng = MagicMock()
        prefs = copy.deepcopy(DEFAULT_SETTINGS)
        prefs["gui_lang"] = lang
        eng.load_preferences.return_value = prefs
        eng.save_preferences = MagicMock()
        eng.current_lang = lang
        eng.os_doc = os_doc
        eng.resolve_handler = MagicMock()
        eng.resolve_handler.is_free_21_1_or_newer.return_value = False
        return eng

    def test_settings_about_card_refresh_and_reset_without_dirtying(self):
        from PySide6.QtWidgets import QDialog
        from gui.dialogs.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            os_doc = _TempOSDoc(tmp, user_data={
                "local_usage_stats": {
                    "audio_seconds": 51900.0,
                    "sessions": 42,
                    "words": 128450,
                    "est_tokens": 172300,
                }
            })
            mw = MagicMock()
            mw.shared_tooltip = None
            mw._refresh_welcome_usage_badge = MagicMock()

            dlg = SettingsDialog(self._make_engine(os_doc), parent=None)
            dlg._main_window = mw
            dlg.open_section("about")
            self.app.processEvents()

            self.assertEqual(dlg.lbl_stats_audio_val.text(), "14 h 25 min")
            self.assertEqual(dlg.lbl_stats_sessions_val.text(), "42")
            self.assertEqual(dlg.lbl_stats_words_val.text(), "128 450")
            self.assertEqual(dlg.lbl_stats_tokens_val.text(), "~172 300")
            self.assertTrue(dlg.btn_reset_usage_stats.isEnabled())

            # Live refresh reflects updated user_data
            os_doc.set_pref("local_usage_stats", {
                "audio_seconds": 3600.0,
                "sessions": 3,
                "words": 1000,
                "est_tokens": 1400,
            })
            dlg._refresh_usage_stats_ui()
            self.assertEqual(dlg.lbl_stats_audio_val.text(), "1 h")
            self.assertEqual(dlg.lbl_stats_sessions_val.text(), "3")
            self.assertTrue(dlg.btn_reset_usage_stats.isEnabled())

            # Snapshot initial state; reset stats must NOT dirty Settings
            dlg._initial_state = dlg._get_current_state_dict()
            with patch("gui.dialogs.settings_dialog.CustomMsgBox") as mock_box:
                mock_box.return_value.exec.return_value = QDialog.Accepted
                dlg._on_reset_usage_stats_clicked()

            self.assertEqual(dlg.lbl_stats_audio_val.text(), "0 min")
            self.assertEqual(dlg.lbl_stats_sessions_val.text(), "0")
            self.assertEqual(dlg.lbl_stats_words_val.text(), "0")
            self.assertEqual(dlg.lbl_stats_tokens_val.text(), "0")
            self.assertFalse(dlg.btn_reset_usage_stats.isEnabled())
            self.assertEqual(dlg._get_current_state_dict(), dlg._initial_state)
            mw._refresh_welcome_usage_badge.assert_called_once()

            dlg._initial_state = dlg._get_current_state_dict()
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()

    def test_welcome_footer_pill_states_and_non_overlap(self):
        from PySide6.QtWidgets import QWidget, QStackedWidget
        from gui.views.welcome_view import WelcomePageView

        with tempfile.TemporaryDirectory() as tmp:
            os_doc = _TempOSDoc(tmp)
            win = QWidget()
            win.lang = "en"
            win.engine = self._make_engine(os_doc)
            win.shared_tooltip = None
            win.txt = lambda k, default=None, **kw: (
                config.TRANS.get("en", {}).get(k, default or k).format(**kw)
                if kw else config.TRANS.get("en", {}).get(k, default or k)
            )
            win._on_settings = MagicMock()
            win.welcome_mode_switch = SimpleNamespace(on_change=None)
            win.welcome_stack = QStackedWidget()
            win.welcome_stack.addWidget(QWidget())
            win.welcome_stack.addWidget(QWidget())
            win.lbl_brand_title = QWidget()

            view = WelcomePageView(win)
            view.resize(1280, 720)
            view.show()
            self.app.processEvents()

            # Hidden at 0 sessions
            self.assertFalse(view.btn_welcome_stats.isVisible())

            # Visible with full format when sessions > 0 and est_tokens > 0
            os_doc.set_pref("local_usage_stats", {
                "audio_seconds": 51900.0,
                "sessions": 42,
                "words": 128450,
                "est_tokens": 172300,
            })
            view.refresh_usage_badge()
            self.app.processEvents()
            self.assertTrue(view.btn_welcome_stats.isVisible())
            self.assertIn("14 h 25 min", view.btn_welcome_stats.text())
            self.assertIn("42", view.btn_welcome_stats.text())
            self.assertIn("172.3k", view.btn_welcome_stats.text())
            self.assertGreaterEqual(
                view.btn_welcome_stats.geometry().left(),
                view.btn_welcome_settings.geometry().right() + config.S(16),
            )

            # Shorter format when est_tokens == 0 (e.g. Fast Silence only)
            os_doc.set_pref("local_usage_stats", {
                "audio_seconds": 3600.0,
                "sessions": 2,
                "words": 0,
                "est_tokens": 0,
            })
            view.refresh_usage_badge()
            self.assertTrue(view.btn_welcome_stats.isVisible())
            self.assertIn("1 h", view.btn_welcome_stats.text())
            self.assertNotIn("tokens", view.btn_welcome_stats.text())

            # Narrow width still never overlaps settings button
            view.resize(520, 480)
            self.app.processEvents()
            if view.btn_welcome_stats.isVisible():
                self.assertGreaterEqual(
                    view.btn_welcome_stats.geometry().left(),
                    view.btn_welcome_settings.geometry().right() + config.S(16),
                )

            # Very narrow width hides pill; widening restores it bottom-center
            view.resize(90, 480)
            self.app.processEvents()
            self.assertFalse(view.btn_welcome_stats.isVisible())

            view.resize(1280, 720)
            self.app.processEvents()
            self.assertTrue(view.btn_welcome_stats.isVisible())
            self.assertGreater(
                view.btn_welcome_stats.x(),
                view.btn_welcome_settings.x() + view.btn_welcome_settings.width(),
            )
            self.assertAlmostEqual(
                view.btn_welcome_stats.y() + view.btn_welcome_stats.height() / 2.0,
                view.btn_welcome_settings.y() + view.btn_welcome_settings.height() / 2.0,
                delta=2.0,
            )

            # Clicking pill opens Settings directly on 'about'
            view.btn_welcome_stats.click()
            win._on_settings.assert_called_once_with("about")

            view.close()
            view.deleteLater()
            win.deleteLater()
            self.app.processEvents()

    def test_welcome_footer_pill_real_startup_order(self):
        from PySide6.QtWidgets import QWidget, QStackedWidget
        from gui.views.welcome_view import WelcomePageView

        with tempfile.TemporaryDirectory() as tmp:
            os_doc = _TempOSDoc(tmp, user_data={
                "local_usage_stats": {
                    "audio_seconds": 51900.0,
                    "sessions": 42,
                    "words": 128450,
                    "est_tokens": 172300,
                }
            })
            win = QWidget()
            win.lang = "en"
            win.engine = self._make_engine(os_doc)
            win.shared_tooltip = None
            win.txt = lambda k, default=None, **kw: (
                config.TRANS.get("en", {}).get(k, default or k).format(**kw)
                if kw else config.TRANS.get("en", {}).get(k, default or k)
            )
            win._on_settings = MagicMock()
            win.welcome_mode_switch = SimpleNamespace(on_change=None)
            win.welcome_stack = QStackedWidget()
            win.welcome_stack.addWidget(QWidget())
            win.welcome_stack.addWidget(QWidget())
            win.lbl_brand_title = QWidget()

            # Real startup order: construct hidden -> resize -> show (no post-show refresh)
            view = WelcomePageView(win)
            view.resize(1280, 720)
            view.show()
            self.app.processEvents()

            self.assertTrue(view.btn_welcome_stats.isVisible())
            self.assertNotEqual((view.btn_welcome_stats.x(), view.btn_welcome_stats.y()), (0, 0))
            self.assertGreater(
                view.btn_welcome_stats.x(),
                view.btn_welcome_settings.x() + view.btn_welcome_settings.width(),
            )
            self.assertAlmostEqual(
                view.btn_welcome_stats.y() + view.btn_welcome_stats.height() / 2.0,
                view.btn_welcome_settings.y() + view.btn_welcome_settings.height() / 2.0,
                delta=2.0,
            )

            view.close()
            view.deleteLater()
            win.deleteLater()
            self.app.processEvents()

    def test_settings_reset_button_disabled_when_zero(self):
        from gui.dialogs.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            os_doc = _TempOSDoc(tmp)
            dlg = SettingsDialog(self._make_engine(os_doc), parent=None)
            dlg.open_section("about")
            self.app.processEvents()
            self.assertFalse(dlg.btn_reset_usage_stats.isEnabled())
            dlg._initial_state = dlg._get_current_state_dict()
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()

    def test_on_analysis_finished_consumes_fast_silence_flag(self):
        from gui.main_window import BadWordsGUI

        with tempfile.TemporaryDirectory() as tmp:
            os_doc = _TempOSDoc(tmp)
            stub = SimpleNamespace(
                lang="en",
                _is_closing=False,
                _next_analysis_is_fast_silence=True,
                engine=self._make_engine(os_doc),
                _set_live_transcription_lock=MagicMock(),
                go_to_page=MagicMock(),
                _update_silence_container_state=MagicMock(),
                _toggle_activity=MagicMock(),
                _title_bar=MagicMock(),
                current_source_type="file",
                drop_zone_0=SimpleNamespace(get_files=lambda: ["/tmp/a.wav"]),
                txt=lambda k, default=None: default or k,
                _apply_project_auto_cut_colors=MagicMock(),
                _user_modified_auto_cut_during_stream=False,
                _populate_editor=MagicMock(),
                _refresh_cut_preview=MagicMock(),
                _maybe_start_background_proxy=MagicMock(),
                _maybe_start_resolve_timeline_proxy=MagicMock(),
                _refresh_welcome_usage_badge=MagicMock(),
            )
            words = [{"text": "[Localized banner]", "end": 45.0, "meta_audio_duration": 45.0}]
            BadWordsGUI._on_analysis_finished(stub, words, [])
            self.assertFalse(stub._next_analysis_is_fast_silence)
            stats = get_usage_stats(os_doc)
            self.assertEqual(stats, {"audio_seconds": 45.0, "sessions": 1, "words": 0, "est_tokens": 0})
            stub._refresh_welcome_usage_badge.assert_called_once()


if __name__ == "__main__":
    unittest.main()
