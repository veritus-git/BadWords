#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Fast regression tests for Note #028: Multilingual (Experimental) mode with
lightweight pre-Whisper ONNX spoken language identification (LID), expandable
Fallback Language UI (Welcome + Settings two-way sync), offline stop guard,
hidden project persistence, and 11-language i18n parity.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import warnings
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

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QLabel, QStackedWidget, QVBoxLayout, QWidget

import config
from engine.asr_v2_runner import build_runner_config, run_asr_v2_from_config
from engine.audio_engine import AudioEngine
from engine.language_id import (
    LID_MODEL_SPEC,
    MULTILINGUAL_LANG_TOKEN,
    build_multilingual_vad_chunks,
    compute_whisper_log_mel_30s,
    is_lid_model_cached,
    resolve_default_fallback_language,
)
from engine.transcription import ModelDownloadError
from gui.controllers.background_lifecycle_controller import (
    BackgroundLifecycleController,
    resolve_language_code,
)
from gui.views.welcome_view import build_welcome_view

_APP = QApplication.instance() or QApplication([])


class _MockLidByInterval:
    """Deterministic fake LID detector keyed by audio amplitude marker or call sequence."""

    def __init__(self, responses):
        self._responses = list(responses)
        self._idx = 0

    def detect_language(self, audio_16k, sr=16000, fallback_lang="en"):
        if self._idx < len(self._responses):
            resp = self._responses[self._idx]
            self._idx += 1
            return resp
        return fallback_lang, 0.0, 0.0, []


class _FakePrefsEngine:
    def __init__(self, prefs=None, models_dir=""):
        self._prefs = dict(prefs or {})
        self.models_dir = models_dir
        self.libs_dir = ""
        self.os_doc = MagicMock()
        self.os_doc.is_dev = True
        self.os_doc.is_win = False
        self.os_doc.is_mac = False
        self.os_doc.is_linux = True
        self.os_doc.install_dir = str(ROOT)
        self.os_doc.log_file = ""
        self.os_doc.user_data = {}
        self.os_doc.settings = dict(self._prefs)
        self.os_doc.get_all_prefs.side_effect = lambda: dict(self._prefs)
        self.os_doc.save_all_prefs.side_effect = self._save
        self.os_doc.get_resolve_installation_info.return_value = {
            "installed": False,
            "edition": "None",
        }
        self.resolve_handler = MagicMock()
        self.resolve_handler.is_connected.return_value = False
        self.resolve_handler.is_bridge_connected.return_value = False
        self.resolve_handler.get_resolve_edition_info.return_value = {
            "installed": False,
            "edition": "None",
        }

    def _save(self, d):
        self._prefs.update(d or {})
        self.os_doc.settings = dict(self._prefs)

    def load_preferences(self):
        return dict(self._prefs)

    def save_preferences(self, d):
        self._save(d)

    def check_model_exists(self, *args, **kwargs):
        return False

    def get_cached_hardware_decision(self, *args, **kwargs):
        return {
            "backend": "cpu_fw",
            "device_mode": "CPU",
            "reason_code": "no_supported_gpu",
            "compute_type_applicable": True,
        }

    def get_cached_transcription_backend(self, *args, **kwargs):
        return ("cpu_fw", "CPU")

    def get_recommended_whisper_model(self, *args, **kwargs):
        return "large-v3"

    def model_cache_folder(self, model_name, use_mlx=False, backend=None):
        return f"models--Systran--faster-whisper-{model_name}"


class _FakeWelcomeWin(QWidget):
    def __init__(self, engine, lang="en"):
        super().__init__()
        self.engine = engine
        self.lang = lang
        self.is_standalone = True
        self.current_source_type = "file"
        self.resolve_handler = engine.resolve_handler
        self._stack = QStackedWidget(self)
        self._stack.addWidget(QWidget())
        self._stack.setCurrentIndex(0)
        lay = QVBoxLayout(self)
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


def _make_dummy_lid_cache(models_dir: str) -> str:
    base = os.path.join(models_dir, "aligners", LID_MODEL_SPEC["dir_name"])
    os.makedirs(os.path.join(base, "onnx"), exist_ok=True)
    for rel in LID_MODEL_SPEC["required_files"]:
        fp = os.path.join(base, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        if rel.endswith(".onnx"):
            with open(fp, "wb") as f:
                f.seek(5_100_000)
                f.write(b"\x00")
        else:
            with open(fp, "w", encoding="utf-8") as f:
                f.write("{}")
    return base


class TestMultilingualLanguageIdCore(unittest.TestCase):
    def test_resolve_default_fallback_language_rules(self):
        self.assertEqual(
            resolve_default_fallback_language({"gui_lang": "pl", "multilingual_fallback_manual": False}),
            "pl",
        )
        self.assertEqual(
            resolve_default_fallback_language({
                "gui_lang": "pl",
                "multilingual_fallback_lang": "de",
                "multilingual_fallback_manual": False,
            }),
            "pl",
        )
        self.assertEqual(
            resolve_default_fallback_language({
                "gui_lang": "pl",
                "multilingual_fallback_lang": "de",
                "multilingual_fallback_manual": True,
            }),
            "de",
        )
        # Unknown fallback code with manual=True safely falls back to gui_lang
        self.assertEqual(
            resolve_default_fallback_language({
                "gui_lang": "fr",
                "multilingual_fallback_lang": "xx_invalid",
                "multilingual_fallback_manual": True,
            }),
            "fr",
        )
        # Missing gui_lang defaults to 'en'
        self.assertEqual(resolve_default_fallback_language({}), "en")

    def test_compute_whisper_log_mel_30s_shape_dtype_finite_no_warnings(self):
        t = np.linspace(0.0, 2.0, 32000, endpoint=False, dtype=np.float32)
        sine = (0.2 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            feats = compute_whisper_log_mel_30s(sine)
            feats_empty = compute_whisper_log_mel_30s(np.zeros((0,), dtype=np.float32))
        self.assertEqual(feats.shape, (1, 80, 3000))
        self.assertEqual(feats.dtype, np.float32)
        self.assertTrue(np.isfinite(feats).all())
        self.assertEqual(feats_empty.shape, (1, 80, 3000))
        self.assertTrue(np.isfinite(feats_empty).all())
        runtime_warns = [w for w in caught if issubclass(w.category, RuntimeWarning)]
        self.assertEqual(runtime_warns, [], f"Unexpected RuntimeWarnings: {runtime_warns}")

    def test_chunking_splits_strictly_on_language_switch(self):
        audio = np.zeros(45 * 16000, dtype=np.float32)
        intervals = [(0.5, 5.0), (5.6, 10.0), (11.0, 15.5)]
        lid = _MockLidByInterval([
            ("en", 0.92, 0.04, [("en", 0.92), ("de", 0.04), ("nl", 0.02)]),
            ("pl", 0.89, 0.05, [("pl", 0.89), ("cs", 0.05), ("en", 0.03)]),
            ("en", 0.95, 0.02, [("en", 0.95), ("fr", 0.02), ("de", 0.01)]),
        ])
        chunks, meta = build_multilingual_vad_chunks(
            audio, intervals, lid, fallback_lang="de", sr=16000, min_dur=8.0, max_dur=22.0
        )
        self.assertEqual(len(chunks), 3)
        self.assertEqual([c[4] for c in chunks], ["en", "pl", "en"])
        self.assertEqual([m["lang"] for m in meta], ["en", "pl", "en"])
        self.assertTrue(all(m["source"] == "lid" for m in meta))
        self.assertTrue(all(c[4] not in (None, "auto", "") for c in chunks))

    def test_chunking_merges_consecutive_same_language(self):
        audio = np.zeros(30 * 16000, dtype=np.float32)
        intervals = [(0.5, 4.0), (4.6, 8.5), (9.2, 13.0), (13.6, 17.0)]
        lid = _MockLidByInterval([
            ("pl", 0.91, 0.03, [("pl", 0.91)]),
            ("pl", 0.88, 0.05, [("pl", 0.88)]),
            ("pl", 0.94, 0.02, [("pl", 0.94)]),
            ("pl", 0.90, 0.04, [("pl", 0.90)]),
        ])
        chunks, meta = build_multilingual_vad_chunks(
            audio, intervals, lid, fallback_lang="en", sr=16000, min_dur=8.0, max_dur=22.0
        )
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0][4], "pl")
        self.assertEqual(meta[0]["lang"], "pl")

    def test_short_uncertain_murmur_inherits_context_or_fallback(self):
        audio = np.zeros(30 * 16000, dtype=np.float32)
        # EN (0.5-3.0) -> short murmur (3.6-4.1) -> EN (4.8-7.5)
        intervals_ctx = [(0.5, 3.0), (3.6, 4.1), (4.8, 7.5)]
        lid_ctx = _MockLidByInterval([
            ("en", 0.93, 0.03, [("en", 0.93)]),
            ("ja", 0.30, 0.25, [("ja", 0.30), ("ko", 0.25), ("en", 0.15)]),
            ("en", 0.91, 0.04, [("en", 0.91)]),
        ])
        chunks_ctx, _ = build_multilingual_vad_chunks(
            audio, intervals_ctx, lid_ctx, fallback_lang="de", sr=16000
        )
        self.assertEqual(len(chunks_ctx), 1)
        self.assertEqual(chunks_ctx[0][4], "en")

        # Isolated uncertain murmur with low confidence falls back to fallback_lang='de'
        intervals_fb = [(1.0, 1.5)]
        lid_fb = _MockLidByInterval([
            ("ja", 0.25, 0.22, [("ja", 0.25), ("ko", 0.22)]),
        ])
        chunks_fb, meta_fb = build_multilingual_vad_chunks(
            audio, intervals_fb, lid_fb, fallback_lang="de", sr=16000
        )
        self.assertEqual(len(chunks_fb), 1)
        self.assertEqual(chunks_fb[0][4], "de")
        self.assertEqual(chunks_fb[0][6], "fallback")
        self.assertEqual(meta_fb[0]["source"], "fallback")


class TestMultilingualRunnerAndOfflineGuard(unittest.TestCase):
    def test_runner_multilingual_uses_explicit_lang_aligners_and_closes_lid_early(self):
        events = []

        class _FakeLid:
            def __init__(self, models_dir="", explicit_dir=None):
                self.available = True
                self._n = 0
                events.append("lid_init")

            def detect_language(self, audio_16k, sr=16000, fallback_lang="en"):
                self._n += 1
                if self._n == 1:
                    return ("en", 0.95, 0.02, [("en", 0.95)])
                return ("pl", 0.92, 0.03, [("pl", 0.92)])

            def close(self):
                events.append("lid_close")

        aligner_instances = []

        class _FakeAligner:
            def __init__(self, lang=None, models_dir="", preroll_s=0.025):
                self.lang = lang
                self.is_mms_fa = (lang != "en")
                self.available = True
                aligner_instances.append(self)

            def align_words(self, words, audio_16k, sr=16000, lang=None):
                events.append(f"align:{self.lang}:{lang}")
                return words, True

        whisper_calls = []

        class _FakeWhisperModel:
            def __init__(self, *args, **kwargs):
                events.append("whisper_load")

            def transcribe(self, chunk_audio, **kwargs):
                whisper_calls.append(dict(kwargs))
                lang = kwargs.get("language")
                seg = SimpleNamespace(
                    words=[
                        SimpleNamespace(
                            word="Hello" if lang == "en" else "Czesc",
                            start=0.2,
                            end=0.8,
                            probability=0.95,
                        )
                    ]
                )
                return [seg], SimpleNamespace(language=lang)

        with tempfile.TemporaryDirectory() as tmp:
            json_out = os.path.join(tmp, "out.json")
            audio_path = os.path.join(tmp, "fake.wav")
            open(audio_path, "wb").close()

            cfg = build_runner_config(
                backend="cpu_fw",
                audio_path=audio_path,
                json_path=json_out,
                models_dir=tmp,
                libs_dir="",
                bin_dir="",
                src_dir=str(SRC),
                install_dir=str(ROOT),
                model_size="large-v3",
                lang=None,
                fw_device="cpu",
                compute_type="int8",
                initial_prompt_str="",
                hotwords_str="",
                optimal_cpu_threads=2,
                model_cpu_threads=2,
                worker_cnt=1,
                is_mac=False,
                local_files_only=True,
                multilingual_mode=True,
                fallback_lang="de",
                user_custom_prompt="",
            )
            self.assertTrue(cfg["multilingual_mode"])
            self.assertEqual(cfg["fallback_lang"], "de")

            fake_audio = np.zeros(12 * 16000, dtype=np.float32)
            fake_vad = [(0.1, 4.0), (5.0, 9.0)]

            fake_lid_mod = SimpleNamespace(
                WhisperTinyOnnxLid=_FakeLid,
                build_multilingual_vad_chunks=build_multilingual_vad_chunks,
            )
            fake_fw_mod = SimpleNamespace(WhisperModel=_FakeWhisperModel)

            with (
                patch("engine.asr_v2.decode_audio_16k", return_value=fake_audio),
                patch("engine.asr_v2.build_silero_vad_chunks", return_value=([(0.0, 12.0, 0.0, 12.0)], fake_vad)),
                patch("engine.asr_v2.ensure_onnx_aligner_model", return_value=tmp),
                patch("engine.asr_v2.Wav2Vec2OnnxAligner", _FakeAligner),
                patch.dict(sys.modules, {
                    "engine.language_id": fake_lid_mod,
                    "faster_whisper": fake_fw_mod,
                }),
            ):
                rc = run_asr_v2_from_config(cfg)

            self.assertEqual(rc, 0)
            # LID MUST close BEFORE Whisper loads
            self.assertLess(events.index("lid_close"), events.index("whisper_load"))
            self.assertEqual(len(whisper_calls), 2)
            langs_used = [c["language"] for c in whisper_calls]
            self.assertEqual(langs_used, ["en", "pl"])
            self.assertTrue(all(l not in (None, "auto", "") for l in langs_used))
            # Prompts should be per-language (non-empty and distinct between EN and PL)
            prompts = [c.get("initial_prompt") for c in whisper_calls]
            self.assertTrue(all(prompts))
            self.assertNotEqual(prompts[0], prompts[1])

            data = json.loads(Path(json_out).read_text(encoding="utf-8"))
            self.assertEqual(data["language_mode"], "multilingual")
            self.assertEqual(data["fallback_language"], "de")
            self.assertEqual(data["asr_align_method"], "hybrid_multilingual_onnx_int8")
            self.assertEqual(len(data["detected_languages"]), 2)
            words = data["segments"][0]["words"]
            self.assertEqual([w["lang"] for w in words], ["en", "pl"])

    def test_offline_missing_lid_model_raises_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_os_doc = MagicMock()
            fake_os_doc.is_dev = True
            fake_os_doc.install_dir = tmp
            fake_os_doc.app_data_dir = tmp
            fake_os_doc.get_ffmpeg_cmd.return_value = "ffmpeg"
            fake_os_doc.get_temp_folder.return_value = tmp
            fake_os_doc.get_all_prefs.return_value = {
                "gui_lang": "en",
                "model": "large-v3",
                "device": "cpu",
                "multilingual_fallback_lang": "pl",
                "multilingual_fallback_manual": True,
            }

            eng = AudioEngine(fake_os_doc, MagicMock())
            eng.models_dir = tmp
            eng.resolve_transcription_backend = MagicMock(return_value=("cpu_fw", "CPU"))
            eng._get_available_ram_gb = MagicMock(return_value=16.0)
            eng._resolve_working_ffmpeg = MagicMock(return_value="ffmpeg")
            eng.check_model_exists = MagicMock(return_value=True)
            eng.download_lid_model_interactive = MagicMock(return_value=False)
            eng.run_whisper = MagicMock()

            wav_p = os.path.join(tmp, "dummy.wav")
            with open(wav_p, "wb") as f:
                f.write(b"RIFF")

            with (
                patch.object(eng, "probe_media_files", return_value=[{"path": wav_p, "duration": 2.0, "fps": 24.0, "has_audio": True}]),
                patch.object(eng, "extract_and_concat_source_audio", side_effect=lambda c, out, **kw: Path(out).write_bytes(b"RIFF") and True),
                patch("engine.asr_v2.ensure_silero_vad_onnx", return_value=None),
            ):
                with self.assertRaises(ModelDownloadError):
                    eng.run_analysis_pipeline({
                        "lang": MULTILINGUAL_LANG_TOKEN,
                        "fallback_lang": "pl",
                        "device": "CPU",
                        "source_file": wav_p,
                    })

            eng.download_lid_model_interactive.assert_called_once()
            eng.run_whisper.assert_not_called()

    def test_bws_roundtrip_preserves_hidden_multilingual_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_os_doc = MagicMock()
            fake_os_doc.is_dev = True
            fake_os_doc.install_dir = tmp
            fake_os_doc.app_data_dir = tmp
            fake_os_doc.get_ffmpeg_cmd.return_value = "ffmpeg"
            fake_os_doc.get_temp_folder.return_value = tmp
            fake_os_doc.get_all_prefs.return_value = {"gui_lang": "en"}

            fake_rh = MagicMock()
            eng = AudioEngine(fake_os_doc, fake_rh)
            eng._get_resolve_project_name = lambda: "TestProject"
            words = [
                {
                    "id": 0,
                    "text": "Hello",
                    "start": 0.1,
                    "end": 0.5,
                    "type": "word",
                    "status": None,
                    "lang": "en",
                    "is_segment_start": True,
                    "meta_language": "en",
                    "meta_language_mode": "multilingual",
                    "meta_fallback_language": "pl",
                    "meta_detected_languages": [
                        {"start": 0.0, "end": 5.0, "lang": "en", "confidence": 0.94, "source": "lid"},
                        {"start": 5.0, "end": 10.0, "lang": "pl", "confidence": 0.91, "source": "lid"},
                    ],
                },
                {
                    "id": 1,
                    "text": "Czesc",
                    "start": 5.1,
                    "end": 5.6,
                    "type": "word",
                    "status": None,
                    "lang": "pl",
                    "is_segment_start": False,
                },
            ]
            bws_path = os.path.join(tmp, "ml_test.bws")
            self.assertTrue(eng.save_bws(bws_path, {"words_data": words, "chapters": []}))
            loaded_state, _segs, _extras = eng.load_bws(bws_path)
            lw = loaded_state["words_data"]
            self.assertEqual(lw[0]["meta_language_mode"], "multilingual")
            self.assertEqual(lw[0]["meta_fallback_language"], "pl")
            self.assertEqual(len(lw[0]["meta_detected_languages"]), 2)
            self.assertEqual([w["lang"] for w in lw], ["en", "pl"])


class TestMultilingualUIAndI18n(unittest.TestCase):
    def test_welcome_multilingual_option_expand_notice_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng_en = _FakePrefsEngine(prefs={"gui_lang": "en", "lang": ""}, models_dir=tmp)
            win = _FakeWelcomeWin(eng_en, lang="en")
            build_welcome_view(win)

            self.assertEqual(win._combo_lang.options_list[0], "Multilingual (Experimental)")
            self.assertTrue(win._multilingual_fallback_container.isHidden())

            # Select Multilingual while LID uncached -> expands & shows notice
            win._combo_lang.setValue(win._multilingual_lang_label)
            self.assertFalse(win._multilingual_fallback_container.isHidden())
            self.assertFalse(win._w_lid_dl_notice.isHidden())
            self.assertEqual(eng_en.load_preferences().get("lang"), "multilingual")

            # Cache LID -> notice hides automatically on sync, expanded maxHeight is QWIDGETSIZE_MAX
            _make_dummy_lid_cache(tmp)
            self.assertTrue(is_lid_model_cached(tmp))
            win._sync_multilingual_ui(animated=False)
            self.assertFalse(win._multilingual_fallback_container.isHidden())
            self.assertTrue(win._w_lid_dl_notice.isHidden())
            self.assertEqual(win._multilingual_fallback_container.maximumHeight(), 16777215)

            # Test PL index 0 label
            eng_pl = _FakePrefsEngine(prefs={"gui_lang": "pl", "lang": "multilingual"}, models_dir=tmp)
            win_pl = _FakeWelcomeWin(eng_pl, lang="pl")
            build_welcome_view(win_pl)
            self.assertEqual(win_pl._combo_lang.options_list[0], config.TRANS["pl"]["opt_lang_multilingual"])
            self.assertFalse(win_pl._multilingual_fallback_container.isHidden())
            self.assertEqual(win_pl._combo_fallback_lang.text(), "Polski")

            # Resolve language code helper
            self.assertEqual(
                resolve_language_code(win_pl._multilingual_lang_label, config.SUPPORTED_LANGUAGES, win_pl._multilingual_lang_label),
                "multilingual",
            )
            self.assertEqual(
                resolve_language_code("multilingual", config.SUPPORTED_LANGUAGES),
                "multilingual",
            )

            # Start validation blocks invalid fallback language
            ctrl = BackgroundLifecycleController(win_pl)
            win_pl._combo_fallback_lang.setText("InvalidLangXYZ")
            win_pl.go_to_page = MagicMock(side_effect=win_pl._stack.setCurrentIndex)
            with patch("gui.controllers.background_lifecycle_controller.QTimer.singleShot") as mock_ss:
                ctrl.on_start_analysis()
            self.assertEqual(win_pl._stack.currentIndex(), 0)
            win_pl.go_to_page.assert_not_called()

            # Valid fallback + valid file passes validation and forwards lang='multilingual' + fallback_lang='pl'
            win_pl._combo_fallback_lang.setText("Polski")
            sample_wav = os.path.join(tmp, "clip.wav")
            Path(sample_wav).write_bytes(b"RIFF")
            win_pl.drop_zone_0.get_files = MagicMock(return_value=[sample_wav])
            win_pl.drop_zone_0.get_file = MagicMock(return_value=sample_wav)
            win_pl._track_names_to_indices = MagicMock(return_value=[])
            win_pl._stack.addWidget(QWidget())  # page 1
            captured_settings = {}

            class _CaptureWorker:
                def __init__(self, _eng, _fn, settings):
                    captured_settings.update(settings)
                    self.progress = MagicMock()
                    self.status = MagicMock()
                    self.chunk_ready = MagicMock()
                    self.finished_ok = MagicMock()
                    self.error = MagicMock()

                def start(self, *args):
                    pass

            with (
                patch("gui.controllers.background_lifecycle_controller.AnalysisWorker", _CaptureWorker),
                patch("gui.controllers.background_lifecycle_controller.QTimer.singleShot", side_effect=lambda ms, fn: fn()),
                patch.object(ctrl, "start_async_clips_layout_and_proxy"),
            ):
                ctrl.on_start_analysis()
            self.assertEqual(captured_settings.get("lang"), "multilingual")
            self.assertEqual(captured_settings.get("fallback_lang"), "pl")

    def test_settings_welcome_two_way_fallback_sync_and_gui_lang_follow(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _FakePrefsEngine(
                prefs={"gui_lang": "en", "lang": "multilingual", "multilingual_fallback_manual": False, "multilingual_fallback_lang": ""},
                models_dir=tmp,
            )
            win = _FakeWelcomeWin(eng, lang="en")
            build_welcome_view(win)
            self.assertEqual(win._combo_fallback_lang.text(), "English")

            # Simulate Settings AI Engine tab + General tab sync using real mixins on minimal dialog host
            from gui.dialogs.settings_dialog import SettingsDialog
            with (
                patch("gui.dialogs.settings_tabs.general_tab._dialog_facade") as mock_facade,
                patch("gui.dialogs.settings_dialog.SettingsDialog._get_main_window", return_value=win),
            ):
                mock_facade.return_value = MagicMock()
                dlg = SettingsDialog(eng, parent=win)
                try:
                    dlg._ensure_all_pages_built()
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), "English")
                    self.assertFalse(dlg._multilingual_fallback_manual)

                    # Changing gui_lang while manual=False updates fallback in Settings AND Welcome
                    dlg.dropdown_lang.setValue(config.SUPPORTED_LANGS["pl"])
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), "Polski")
                    self.assertEqual(win._combo_fallback_lang.text(), "Polski")
                    self.assertFalse(dlg._multilingual_fallback_manual)

                    # Manually picking German pins fallback even when gui_lang changes to French
                    dlg.dropdown_multilingual_fallback.setValue("Deutsch")
                    self.assertTrue(dlg._multilingual_fallback_manual)
                    dlg._apply_settings()
                    self.assertEqual(eng.load_preferences()["multilingual_fallback_lang"], "de")
                    self.assertTrue(eng.load_preferences()["multilingual_fallback_manual"])
                    self.assertEqual(win._combo_fallback_lang.text(), "Deutsch")

                    dlg.dropdown_lang.setValue(config.SUPPORTED_LANGS["fr"])
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), "Deutsch")
                    self.assertEqual(win._combo_fallback_lang.text(), "Deutsch")
                finally:
                    dlg.close()
                    dlg.deleteLater()
                    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_11_lang_i18n_parity_for_multilingual_keys(self):
        required_keys = {
            "opt_lang_multilingual",
            "lbl_multilingual_fallback",
            "tt_multilingual_fallback",
            "msg_lid_model_internet_notice",
            "status_downloading_lid",
            "msg_lid_download_failed",
        }
        i18n_dir = ROOT / "src" / "i18n"
        files = sorted(i18n_dir.glob("*.json"))
        self.assertEqual(len(files), 11)
        ref_keys = None
        for fp in files:
            data = json.loads(fp.read_text(encoding="utf-8"))
            if ref_keys is None:
                ref_keys = set(data.keys())
            else:
                self.assertEqual(set(data.keys()), ref_keys, f"Key mismatch in {fp.name}")
            for k in required_keys:
                val = data.get(k, "")
                self.assertTrue(isinstance(val, str) and val.strip(), f"Empty {fp.name}.{k}")
                self.assertNotIn("\u2014", val, f"Em dash in {fp.name}.{k}")
                self.assertNotIn("\u2013", val, f"En dash in {fp.name}.{k}")
        self.assertEqual(len(ref_keys), 873)


class TestRound1QARegressions(unittest.TestCase):
    def test_corroboration_demotes_singleton_outlier_flanking_6s_and_keeps_strong_bilingual_switch(self):
        # 1. Demote singleton short uncorroborated foreign outlier ('ko') flanked within <= 6.0s by 'pl'
        #    (total_voiced_s = 14.2s >= 12.0s so corroboration is active; total span 20.5s <= 22.0s -> 1 merged chunk)
        audio = np.zeros(30 * 16000, dtype=np.float32)
        intervals_demote = [(0.5, 6.5), (9.5, 11.2), (14.5, 21.0)]  # gaps: 3.0s and 3.3s (both <= 6.0s)
        lid_demote = _MockLidByInterval([
            ("pl", 0.94, 0.02, [("pl", 0.94)]),
            ("ko", 0.60, 0.15, [("ko", 0.60), ("pl", 0.15)]),  # 1.7s singleton < 3.5s and p1 < 0.85
            ("pl", 0.96, 0.01, [("pl", 0.96)]),
        ])
        chunks, meta = build_multilingual_vad_chunks(
            audio, intervals_demote, lid_demote, fallback_lang="en", sr=16000
        )
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0][4], "pl")
        self.assertEqual(meta[0]["lang"], "pl")

        # 2. Preserve genuine unmistakable standalone bilingual interjection (dur >= 2.0, p1 >= 0.85, margin >= 0.55)
        intervals_biling = [(0.5, 5.0), (6.0, 8.6), (9.5, 14.5)]
        lid_biling = _MockLidByInterval([
            ("pl", 0.95, 0.02, [("pl", 0.95)]),
            ("en", 0.93, 0.04, [("en", 0.93), ("de", 0.04)]),  # 2.6s, p1=0.93, margin=0.89
            ("pl", 0.96, 0.01, [("pl", 0.96)]),
        ])
        chunks_bi, _ = build_multilingual_vad_chunks(
            audio, intervals_biling, lid_biling, fallback_lang="de", sr=16000
        )
        self.assertEqual([c[4] for c in chunks_bi], ["pl", "en", "pl"])

        # 3. Verify LID_MODEL_SPEC upgraded to whisper-base
        self.assertEqual(LID_MODEL_SPEC["repo_id"], "onnx-community/whisper-base")
        self.assertEqual(LID_MODEL_SPEC["dir_name"], "whisper-base-lid-ONNX")

    def test_consecutive_uncertain_and_demoted_outlier_bridge_same_lang_anchors(self):
        # Reproduces consecutive low-conf (2.70s, p1=0.214) + demoted-outlier (1.36s, tr:0.834)
        # sitting between same-language 'pl' anchors where u[6].start - u[4].end = 6.39s (> 6.0s)
        # while actual inter-unit pauses are <= 3.0s (2.67s, 1.01s, 0.65s).
        audio = np.zeros(60 * 16000, dtype=np.float32)
        intervals = [
            (23.58, 33.99),  # u0: pl anchor (10.41s)
            (36.66, 39.36),  # u1: low-conf uncertain (2.70s, p1=0.214), gap=2.67s
            (40.38, 41.74),  # u2: demoted outlier (1.36s, tr:0.834), gap=1.02s (u2.start - u0.end = 6.39s!)
            (42.39, 51.46),  # u3: pl anchor (9.07s), gap=0.65s
        ]
        lid = _MockLidByInterval([
            ("pl", 0.998, 0.001, [("pl", 0.998), ("ru", 0.001)]),
            ("pt", 0.214, 0.168, [("pt", 0.214), ("es", 0.168)]),
            ("tr", 0.834, 0.028, [("tr", 0.834), ("el", 0.028)]),
            ("pl", 0.864, 0.104, [("pl", 0.864), ("cs", 0.104)]),
        ])
        chunks, meta = build_multilingual_vad_chunks(
            audio, intervals, lid, fallback_lang="de", sr=16000
        )
        self.assertTrue(chunks)
        self.assertTrue(all(c[4] == "pl" for c in chunks), f"Unexpected fallback/outlier: {meta}")
        self.assertTrue(all(m["source"] != "fallback" for m in meta), f"Unexpected fallback: {meta}")

        # Verify a genuine standalone bilingual switch (dur >= 2.0s, p1 >= 0.85, margin >= 0.55)
        # sitting next to the same uncertain units STILL switches cleanly!
        intervals_sw = [
            (0.5, 10.5),   # pl anchor (10.0s)
            (12.0, 14.5),  # low-conf uncertain (2.5s)
            (15.5, 18.2),  # strong genuine EN switch (2.7s, p1=0.92, margin=0.88)
            (19.5, 29.0),  # pl anchor (9.5s)
        ]
        lid_sw = _MockLidByInterval([
            ("pl", 0.99, 0.005, [("pl", 0.99)]),
            ("pt", 0.22, 0.18, [("pt", 0.22), ("es", 0.18)]),
            ("en", 0.92, 0.04, [("en", 0.92), ("de", 0.04)]),
            ("pl", 0.97, 0.01, [("pl", 0.97)]),
        ])
        chunks_sw, _ = build_multilingual_vad_chunks(
            audio, intervals_sw, lid_sw, fallback_lang="de", sr=16000
        )
        self.assertEqual([c[4] for c in chunks_sw], ["pl", "en", "pl"])

    def test_cached_mms_fa_aligner_uses_per_call_lang_override(self):
        from engine.asr_v2 import Wav2Vec2OnnxAligner

        al = Wav2Vec2OnnxAligner.__new__(Wav2Vec2OnnxAligner)
        al.lang_raw = "pl"
        al.lang_key = "pl"
        al.preroll_s = 0.025
        al.available = True
        al.vocab = {"<blank>": 0, "a": 1, "b": 2, "z": 3}
        al.blank_id = 0
        al.delim_tok = "|"
        al.delim_id = None
        al.do_normalize = False
        al.is_upper_vocab = False
        al.is_mms_fa = True

        fake_sess = MagicMock()
        fake_sess.run.return_value = [np.zeros((1, 40, 4), dtype=np.float32)]
        al.sess = fake_sess

        seen_langs = []

        def _fake_expand(txt, lang):
            seen_langs.append(lang)
            return "ab"

        words = [{"word": "42", "start": 0.1, "end": 0.7}]
        audio = np.zeros(16000, dtype=np.float32)
        with patch("engine.asr_v2.expand_digits_and_romanize_for_ctc", side_effect=_fake_expand):
            al.align_words(words, audio, sr=16000, lang="de")

        self.assertEqual(seen_langs, ["de"])

    def test_runner_loopguard_clears_prompt_and_drains_async_align_before_sync(self):
        import threading
        import time

        whisper_calls = []
        align_active = False
        overlap_detected = False

        class _FakeLid:
            def __init__(self, models_dir="", explicit_dir=None):
                self.available = True
                self._n = 0

            def detect_language(self, audio_16k, sr=16000, fallback_lang="en"):
                self._n += 1
                if self._n == 1:
                    return ("en", 0.95, 0.02, [("en", 0.95)])
                return ("pl", 0.95, 0.02, [("pl", 0.95)])

            def close(self):
                pass

        class _FakeAligner:
            def __init__(self, lang=None, models_dir="", preroll_s=0.025):
                self.lang = lang
                self.is_mms_fa = (lang != "en")
                self.available = True

            def align_words(self, words, audio_16k, sr=16000, lang=None):
                nonlocal align_active, overlap_detected
                if align_active:
                    overlap_detected = True
                align_active = True
                try:
                    time.sleep(0.05)
                finally:
                    align_active = False
                return words, True

        class _FakeSrv:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                return 0.01

            def stop(self):
                pass

            def transcribe_chunk(self, chunk_audio, offset_s=0.0, lang=None, prompt_str="", filter_fn=None):
                whisper_calls.append({"lang": lang, "prompt": prompt_str, "offset": offset_s})
                if len(whisper_calls) == 1:
                    # Trigger LoopGuard on chunk 1 (>= 8 identical rapid words spanning >= 1.2s)
                    words = [
                        {"word": "um", "start": round(offset_s + i * 0.2, 3), "end": round(offset_s + i * 0.2 + 0.15, 3), "probability": 0.9}
                        for i in range(8)
                    ]
                    return words, lang
                if len(whisper_calls) == 2:
                    # LoopGuard recovery retry -> return clean words
                    return [{"word": "Hello", "start": offset_s + 0.1, "end": offset_s + 0.6, "probability": 0.95}], lang
                # On chunk 2 trigger RuntimeError to force wcpp_vulkan -> wcpp_cpu (use_async_align -> False)
                if len(whisper_calls) == 3:
                    raise RuntimeError("simulated Vulkan failure")
                return [{"word": "Czesc", "start": offset_s + 0.1, "end": offset_s + 0.6, "probability": 0.95}], lang

        with tempfile.TemporaryDirectory() as tmp:
            json_out = os.path.join(tmp, "out.json")
            audio_path = os.path.join(tmp, "fake.wav")
            Path(audio_path).write_bytes(b"")
            cfg = build_runner_config(
                backend="wcpp_vulkan",
                audio_path=audio_path,
                json_path=json_out,
                models_dir=tmp,
                libs_dir="",
                bin_dir="",
                src_dir=str(SRC),
                install_dir=str(ROOT),
                model_size="large-v3",
                lang=None,
                fw_device="cpu",
                compute_type="int8",
                initial_prompt_str="",
                hotwords_str="",
                optimal_cpu_threads=2,
                model_cpu_threads=2,
                worker_cnt=1,
                is_mac=False,
                is_dedicated_gpu=True,
                local_files_only=True,
                multilingual_mode=True,
                fallback_lang="de",
                user_custom_prompt="MyCustomPrompt",
            )
            fake_audio = np.zeros(12 * 16000, dtype=np.float32)
            fake_vad = [(0.1, 4.0), (5.0, 9.0)]
            fake_lid_mod = SimpleNamespace(
                WhisperTinyOnnxLid=_FakeLid,
                build_multilingual_vad_chunks=build_multilingual_vad_chunks,
            )
            fake_wcpp_mod = SimpleNamespace(
                find_whisper_server_binary=lambda **kw: "/bin/fake",
                ensure_wcpp_model_file=lambda *a, **kw: "/tmp/fake.bin",
                WhisperCppServer=_FakeSrv,
                normalize_language_code=lambda x: x,
            )
            with (
                patch("engine.asr_v2.decode_audio_16k", return_value=fake_audio),
                patch("engine.asr_v2.build_silero_vad_chunks", return_value=([(0.0, 12.0, 0.0, 12.0)], fake_vad)),
                patch("engine.asr_v2.ensure_onnx_aligner_model", return_value=tmp),
                patch("engine.asr_v2.Wav2Vec2OnnxAligner", _FakeAligner),
                patch.dict(sys.modules, {
                    "engine.language_id": fake_lid_mod,
                    "engine.wcpp_backend": fake_wcpp_mod,
                }),
            ):
                rc = run_asr_v2_from_config(cfg)

            self.assertEqual(rc, 0)
            self.assertFalse(overlap_detected, "Async alignment overlapped with sync fallback alignment!")
            # Call 1 had custom prompt; Call 2 (LoopGuard recovery) MUST have empty prompt ""
            self.assertEqual(whisper_calls[0]["prompt"], "MyCustomPrompt")
            self.assertEqual(whisper_calls[1]["prompt"], "")
            self.assertEqual(whisper_calls[1]["lang"], "en")

    def test_settings_unsaved_manual_fallback_not_clobbered_and_unsaved_revert_follows_gui_lang(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _FakePrefsEngine(
                prefs={
                    "gui_lang": "en",
                    "lang": "multilingual",
                    "multilingual_fallback_manual": False,
                    "multilingual_fallback_lang": "",
                },
                models_dir=tmp,
            )
            win = _FakeWelcomeWin(eng, lang="en")
            build_welcome_view(win)

            from gui.dialogs.settings_dialog import SettingsDialog
            with (
                patch("gui.dialogs.settings_tabs.general_tab._dialog_facade") as mock_facade,
                patch("gui.dialogs.settings_tabs.state_manager._dialog_facade") as mock_state_facade,
                patch("gui.dialogs.settings_dialog.SettingsDialog._get_main_window", return_value=win),
            ):
                mock_facade.return_value = MagicMock()
                mock_state_facade.return_value = MagicMock()
                dlg = SettingsDialog(eng, parent=win)
                try:
                    dlg._ensure_all_pages_built()
                    # Unsaved manual selection in AI Engine MUST NOT be clobbered by gui_lang change
                    dlg.dropdown_multilingual_fallback.setValue("Deutsch")
                    self.assertTrue(dlg._multilingual_fallback_manual)
                    dlg.dropdown_lang.setValue(config.SUPPORTED_LANGS["pl"])
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), "Deutsch")
                    self.assertEqual(dlg.dropdown_multilingual_fallback.property("fallback_lang_code"), "de")

                    # Apply manual German so disk now has manual=True, lang=de
                    dlg._apply_settings()
                    self.assertTrue(eng.load_preferences()["multilingual_fallback_manual"])
                    self.assertEqual(eng.load_preferences()["multilingual_fallback_lang"], "de")

                    # Unsaved Revert sets _multilingual_fallback_manual=False; changing gui_lang MUST follow live flag
                    dlg._multilingual_fallback_manual = False
                    dlg.dropdown_multilingual_fallback.setProperty("fallback_lang_code", "")
                    dlg.dropdown_lang.setValue(config.SUPPORTED_LANGS["fr"])
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), config.SUPPORTED_LANGUAGES["fr"])
                    # Welcome stays synced to persisted disk until Apply commits the reverted flag
                    self.assertEqual(win._combo_fallback_lang.text(), "Deutsch")
                    dlg._apply_settings()
                    self.assertFalse(eng.load_preferences()["multilingual_fallback_manual"])
                    self.assertEqual(win._combo_fallback_lang.text(), config.SUPPORTED_LANGUAGES["fr"])
                finally:
                    dlg._finish_close(0)
                    dlg.deleteLater()
                    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
