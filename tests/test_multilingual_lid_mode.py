#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Fast regression tests for Note #028 v2: Shared-Encoder Multilingual (Experimental) mode
using the already-loaded Whisper model's encoder output (0 MB extra download, 100% offline),
NVIDIA CUDA + Apple Silicon MLX backend gating, disabled dropdown item + IDETooltip UX,
Welcome honest explanation card, conditional Settings -> AI Engine Fallback row visibility,
hidden .bws metadata persistence, and 11-language i18n parity.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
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

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication, QLabel, QStackedWidget, QVBoxLayout, QWidget

import config
from engine.asr_v2_runner import build_runner_config, run_asr_v2_from_config
from engine.audio_engine import AudioEngine, PipelineUserError
from engine.language_id import (
    MULTILINGUAL_LANG_TOKEN,
    MULTILINGUAL_SUPPORTED_BACKENDS,
    is_multilingual_backend_supported,
    resolve_default_fallback_language,
    select_chunk_language_from_probs,
    transcribe_chunk_fw_shared_encoder,
    transcribe_chunk_mlx_shared_encoder,
)
from gui.controllers.background_lifecycle_controller import (
    BackgroundLifecycleController,
    resolve_language_code,
)
from gui.views.welcome_view import build_welcome_view

_APP = QApplication.instance() or QApplication([])


class _FakePrefsEngine:
    def __init__(self, prefs=None, models_dir="", backend="cuda_fw", device_mode="GPU"):
        self._prefs = dict(prefs or {})
        self.models_dir = models_dir
        self.libs_dir = ""
        self._backend = backend
        self._device_mode = device_mode
        self.os_doc = MagicMock()
        self.os_doc.is_dev = True
        self.os_doc.is_win = False
        self.os_doc.is_mac = (backend == "mlx")
        self.os_doc.is_linux = (backend != "mlx")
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

    def get_multilingual_support_status(self, raw_device=None):
        dev = str(raw_device if raw_device is not None else self._prefs.get("device", "auto")).strip().lower()
        if dev == "cpu":
            return (False, "cpu_fw")
        return (is_multilingual_backend_supported(self._backend), self._backend)

    def get_cached_hardware_decision(self, *args, **kwargs):
        return {
            "backend": self._backend,
            "device_mode": self._device_mode,
            "reason_code": "cuda_active" if self._backend == "cuda_fw" else "no_supported_gpu",
            "compute_type_applicable": self._backend in ("cuda_fw", "cpu_fw"),
        }

    def get_cached_transcription_backend(self, *args, **kwargs):
        return (self._backend, self._device_mode)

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


class TestMultilingualLanguageIdCore(unittest.TestCase):
    def test_backend_support_allows_only_cuda_fw_and_mlx(self):
        self.assertEqual(set(MULTILINGUAL_SUPPORTED_BACKENDS), {"cuda_fw", "mlx"})
        self.assertTrue(is_multilingual_backend_supported("cuda_fw"))
        self.assertTrue(is_multilingual_backend_supported("CUDA_FW"))
        self.assertTrue(is_multilingual_backend_supported("mlx"))
        self.assertTrue(is_multilingual_backend_supported("MLX"))
        for unsupported in ("wcpp_vulkan", "wcpp_cpu", "cpu_fw", "mlx_cpu", "", None, "auto"):
            self.assertFalse(is_multilingual_backend_supported(unsupported), f"Expected unsupported: {unsupported}")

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
        self.assertEqual(
            resolve_default_fallback_language({
                "gui_lang": "fr",
                "multilingual_fallback_lang": "xx_invalid",
                "multilingual_fallback_manual": True,
            }),
            "fr",
        )
        self.assertEqual(resolve_default_fallback_language({}), "en")

    def test_select_chunk_language_from_probs_gating(self):
        # High absolute confidence + margin -> lid
        self.assertEqual(
            select_chunk_language_from_probs([("<|pl|>", 0.88), ("<|cs|>", 0.08)], fallback_lang="en"),
            ("pl", 0.88, "lid"),
        )
        # Relative ratio >= 2.5 at p1 >= 0.38 -> lid
        self.assertEqual(
            select_chunk_language_from_probs([("de", 0.42), ("nl", 0.14)], fallback_lang="en"),
            ("de", 0.42, "lid"),
        )
        # Moderate confidence matching previous confident chunk -> context
        self.assertEqual(
            select_chunk_language_from_probs([("pl", 0.31), ("en", 0.25)], fallback_lang="de", prev_confident_lang="pl"),
            ("pl", 0.31, "context"),
        )
        # Low confidence without matching context -> fallback
        self.assertEqual(
            select_chunk_language_from_probs([("ja", 0.22), ("ko", 0.19)], fallback_lang="de", prev_confident_lang="pl"),
            ("de", 0.22, "fallback"),
        )
        # Filters out unknown/non-Whisper tokens cleanly
        self.assertEqual(
            select_chunk_language_from_probs([("<|zz_invalid|>", 0.99), ("<|fr|>", 0.72), ("<|en|>", 0.10)], fallback_lang="de"),
            ("fr", 0.72, "lid"),
        )
        # Empty probabilities -> fallback
        self.assertEqual(
            select_chunk_language_from_probs([], fallback_lang="es"),
            ("es", 0.0, "fallback"),
        )

    def test_transcribe_chunk_fw_shared_encoder_encodes_once_and_reuses_output(self):
        encode_calls = []
        detect_calls = []
        gen_calls = []
        tok_calls = []
        sentinel_enc = object()

        class _FakeInnerModel:
            is_multilingual = True

            def detect_language(self, enc_out):
                detect_calls.append(enc_out)
                return [[("<|pl|>", 0.94), ("<|en|>", 0.04)]]

        class _FakeFWModel:
            def __init__(self):
                self.model = _FakeInnerModel()
                self.hf_tokenizer = object()
                self.feature_extractor = MagicMock(return_value=np.zeros((80, 1200), dtype=np.float32))
                self.feature_extractor.nb_max_frames = 3000

            def encode(self, seg_feats):
                encode_calls.append(seg_feats.shape)
                return sentinel_enc

            def generate_segments(self, features, tok, opts, log_progress=False, encoder_output=None):
                gen_calls.append({
                    "features_shape": features.shape,
                    "tok": tok,
                    "opts": opts,
                    "encoder_output": encoder_output,
                    "log_progress": log_progress,
                })
                return [
                    SimpleNamespace(words=[
                        SimpleNamespace(word="Przed", start=0.1, end=0.4, probability=0.9),
                        SimpleNamespace(word=" Czesc", start=1.2, end=1.8, probability=0.96),
                        SimpleNamespace(word=" Po", start=4.9, end=5.4, probability=0.9),
                    ])
                ]

        class _FakeTokenizer:
            def __init__(self, hf_tok, is_ml, task="transcribe", language=None):
                tok_calls.append({"is_ml": is_ml, "task": task, "language": language})

        fw = _FakeFWModel()
        audio = np.zeros(5 * 16000, dtype=np.float32)
        with patch("faster_whisper.tokenizer.Tokenizer", _FakeTokenizer):
            words, lang, conf, src = transcribe_chunk_fw_shared_encoder(
                fw,
                audio,
                offset_s=10.0,
                keep_s=10.5,
                keep_e=14.5,
                is_last=False,
                fallback_lang="en",
                prev_confident_lang=None,
                prompt_for_lang_fn=lambda l: f"Prompt for {l}",
                hotwords_str="BadWords",
            )

        # Single encoder pass, exact same object reused in detect_language and generate_segments
        self.assertEqual(len(encode_calls), 1)
        self.assertEqual(encode_calls[0], (80, 3000))
        self.assertEqual(len(detect_calls), 1)
        self.assertIs(detect_calls[0], sentinel_enc)
        self.assertEqual(len(gen_calls), 1)
        self.assertIs(gen_calls[0]["encoder_output"], sentinel_enc)
        self.assertEqual(gen_calls[0]["features_shape"], (80, 1200))
        self.assertEqual(tok_calls[0]["language"], "pl")
        self.assertIsNotNone(tok_calls[0]["language"])
        self.assertEqual(gen_calls[0]["opts"].initial_prompt, "Prompt for pl")
        self.assertEqual(gen_calls[0]["opts"].hotwords, "BadWords")
        self.assertEqual(lang, "pl")
        self.assertAlmostEqual(conf, 0.94, places=3)
        self.assertEqual(src, "lid")
        # Midpoint filter keeps only [10.5, 14.5)
        self.assertEqual([w["word"].strip() for w in words], ["Czesc"])

    def test_transcribe_chunk_mlx_shared_encoder_uses_axis_minus_2_and_num_languages_100(self):
        pad_calls = []
        tok_calls = []
        transcribe_calls = []

        class _FakeMel:
            def __init__(self):
                self.cast_dtype = None

            def astype(self, dt):
                self.cast_dtype = dt
                return self

        fake_mel = _FakeMel()

        class _FakeMlxModel:
            is_multilingual = True
            dtype = "float16"
            dims = SimpleNamespace(n_mels=80, n_vocab=51866)

        def _fake_log_mel(audio, n_mels=80):
            return fake_mel

        def _fake_pad_or_trim(arr, length, axis=-1):
            pad_calls.append({"length": length, "axis": axis})
            return arr

        def _fake_get_tokenizer(multilingual, num_languages=99, task="transcribe"):
            tok_calls.append({"multilingual": multilingual, "num_languages": num_languages, "task": task})
            return object()

        def _fake_mlx_detect(model, mel, tok):
            return "<|pl|>", {"pl": 0.91, "en": 0.05}

        def _fake_mlx_transcribe(chunk_audio, **kwargs):
            transcribe_calls.append(dict(kwargs))
            return {
                "segments": [
                    {"words": [{"word": " Czesc", "start": 0.3, "end": 0.8, "probability": 0.95}]}
                ]
            }

        fake_mlx_root = SimpleNamespace(transcribe=_fake_mlx_transcribe)
        fake_mlx_audio = SimpleNamespace(log_mel_spectrogram=_fake_log_mel, pad_or_trim=_fake_pad_or_trim)
        fake_mlx_dec = SimpleNamespace(detect_language=_fake_mlx_detect)
        fake_mlx_load = SimpleNamespace(load_model=lambda p: _FakeMlxModel())
        fake_mlx_tok = SimpleNamespace(get_tokenizer=_fake_get_tokenizer)

        audio = np.zeros(3 * 16000, dtype=np.float32)
        with patch.dict(sys.modules, {
            "mlx_whisper": fake_mlx_root,
            "mlx_whisper.audio": fake_mlx_audio,
            "mlx_whisper.decoding": fake_mlx_dec,
            "mlx_whisper.load_models": fake_mlx_load,
            "mlx_whisper.tokenizer": fake_mlx_tok,
        }):
            words, lang, conf, src = transcribe_chunk_mlx_shared_encoder(
                "/fake/mlx",
                audio,
                offset_s=0.0,
                keep_s=0.0,
                keep_e=3.0,
                is_last=True,
                fallback_lang="en",
                prev_confident_lang=None,
                prompt_for_lang_fn=lambda l: f"P:{l}",
                mlx_holder={},
            )

        self.assertEqual(pad_calls, [{"length": 3000, "axis": -2}])
        self.assertEqual(fake_mel.cast_dtype, "float16")
        self.assertEqual(tok_calls[0]["num_languages"], 100)
        self.assertEqual(lang, "pl")
        self.assertAlmostEqual(conf, 0.91, places=3)
        self.assertEqual(src, "lid")
        self.assertEqual(transcribe_calls[0]["language"], "pl")
        self.assertEqual(transcribe_calls[0]["initial_prompt"], "P:pl")
        self.assertEqual([w["word"].strip() for w in words], ["Czesc"])

    def test_get_multilingual_support_status_gpu_reuses_auto_cache(self):
        fake_os_doc = MagicMock()
        fake_os_doc.is_mac = False
        fake_os_doc.is_linux = True
        fake_os_doc.is_win = False
        fake_os_doc.install_dir = str(ROOT)
        fake_os_doc.app_data_dir = str(ROOT)
        fake_os_doc.get_all_prefs.return_value = {"device": "gpu"}

        # 1. Prewarmed Vulkan "auto" cache -> raw_device="gpu" returns (False, "wcpp_vulkan")
        eng_vk = AudioEngine(fake_os_doc, MagicMock())
        eng_vk._prewarmed_backend_cache = {"auto": ("wcpp_vulkan", "GPU")}
        eng_vk._prewarmed_decision_cache = {"auto": {"backend": "wcpp_vulkan", "device_mode": "GPU"}}
        self.assertEqual(eng_vk.get_multilingual_support_status(raw_device="gpu"), (False, "wcpp_vulkan"))

        # 2. Prewarmed broken-CUDA NVIDIA "auto" cache -> raw_device="gpu" returns (False, "cpu_fw")
        eng_nv_bad = AudioEngine(fake_os_doc, MagicMock())
        eng_nv_bad._prewarmed_backend_cache = {"auto": ("cpu_fw", "CPU")}
        eng_nv_bad._prewarmed_decision_cache = {
            "auto": {"backend": "cpu_fw", "device_mode": "CPU", "reason_code": "nvidia_cuda_init_failed"}
        }
        self.assertEqual(eng_nv_bad.get_multilingual_support_status(raw_device="gpu"), (False, "cpu_fw"))

        # 3. Cold cache (no NVIDIA, populated _VULKAN_PROBE_CACHE) -> (False, "wcpp_vulkan")
        eng_cold_vk = AudioEngine(fake_os_doc, MagicMock())
        with (
            patch("engine.hardware.maybe_nvidia_hardware", return_value=False),
            patch("engine.wcpp_backend._VULKAN_PROBE_CACHE", {"available": True, "device_name": "RX 7800 XT"}),
        ):
            self.assertEqual(eng_cold_vk.get_multilingual_support_status(raw_device="gpu"), (False, "wcpp_vulkan"))


class TestMultilingualRunnerAndGuards(unittest.TestCase):
    def test_runner_multilingual_shared_encoder_loopguard_and_aligner_cache(self):
        events = []
        gen_calls = []

        class _FakeAligner:
            def __init__(self, lang=None, models_dir="", preroll_s=0.025):
                self.lang = lang
                self.is_mms_fa = (lang != "en")
                self.available = True

            def align_words(self, words, audio_16k, sr=16000, lang=None):
                events.append(f"align:{self.lang}:{lang}")
                return words, True

        chunk_counter = {"n": 0}

        def _fake_shared_enc(
            fw_model, chunk_audio, offset_s, keep_s, keep_e, is_last,
            fallback_lang, prev_confident_lang, prompt_for_lang_fn,
            hotwords_str="", filter_fn=None,
        ):
            idx = chunk_counter["n"]
            chunk_counter["n"] += 1
            if idx == 0:
                # Chunk 1 -> EN with hallucination loop (>= 8 rapid identical words spanning >= 1.2s)
                p = prompt_for_lang_fn("en")
                gen_calls.append({"kind": "shared", "lang": "en", "prompt": p})
                words = [
                    {"word": "um", "start": round(offset_s + i * 0.2, 3), "end": round(offset_s + i * 0.2 + 0.15, 3), "probability": 0.9}
                    for i in range(8)
                ]
                return words, "en", 0.95, "lid"
            # Chunk 2 -> PL confident
            p = prompt_for_lang_fn("pl")
            gen_calls.append({"kind": "shared", "lang": "pl", "prompt": p, "prev": prev_confident_lang})
            return [{"word": "Czesc", "start": offset_s + 0.2, "end": offset_s + 0.7, "probability": 0.96}], "pl", 0.92, "lid"

        class _FakeWhisperModel:
            def __init__(self, *args, **kwargs):
                events.append("whisper_load")

            def transcribe(self, chunk_audio, **kwargs):
                # Used only by LoopGuard recovery retry
                gen_calls.append({"kind": "retry", "lang": kwargs.get("language"), "prompt": kwargs.get("initial_prompt") or ""})
                return [
                    SimpleNamespace(words=[SimpleNamespace(word="Hello", start=0.1, end=0.5, probability=0.95)])
                ], SimpleNamespace(language=kwargs.get("language"))

        with tempfile.TemporaryDirectory() as tmp:
            json_out = os.path.join(tmp, "out.json")
            audio_path = os.path.join(tmp, "fake.wav")
            Path(audio_path).write_bytes(b"")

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
                user_custom_prompt="MyCustomPrompt",
            )
            fake_audio = np.zeros(24 * 16000, dtype=np.float32)
            standard_chunks = [
                (0.0, 12.0, 0.0, 12.0),
                (12.0, 24.0, 12.0, 24.0),
            ]
            fake_vad = [(0.1, 10.0), (13.0, 22.0)]
            fake_fw_mod = SimpleNamespace(WhisperModel=_FakeWhisperModel)

            with (
                patch("engine.asr_v2.decode_audio_16k", return_value=fake_audio),
                patch("engine.asr_v2.build_silero_vad_chunks", return_value=(standard_chunks, fake_vad)),
                patch("engine.asr_v2.ensure_onnx_aligner_model", return_value=tmp),
                patch("engine.asr_v2.Wav2Vec2OnnxAligner", _FakeAligner),
                patch("engine.language_id.transcribe_chunk_fw_shared_encoder", side_effect=_fake_shared_enc),
                patch.dict(sys.modules, {"faster_whisper": fake_fw_mod}),
            ):
                rc = run_asr_v2_from_config(cfg)

            self.assertEqual(rc, 0)
            self.assertEqual(gen_calls[0]["kind"], "shared")
            self.assertEqual(gen_calls[0]["lang"], "en")
            self.assertEqual(gen_calls[0]["prompt"], "MyCustomPrompt")
            # LoopGuard recovery MUST pass explicit chunk_lang and empty prompt ""
            self.assertEqual(gen_calls[1]["kind"], "retry")
            self.assertEqual(gen_calls[1]["lang"], "en")
            self.assertEqual(gen_calls[1]["prompt"], "")
            # Chunk 2 sees prev_confident_lang='en'
            self.assertEqual(gen_calls[2]["kind"], "shared")
            self.assertEqual(gen_calls[2]["lang"], "pl")
            self.assertEqual(gen_calls[2]["prev"], "en")
            # Per-family aligners received explicit per-chunk lang override
            self.assertEqual(events, ["whisper_load", "align:en:en", "align:de:pl"])

            data = json.loads(Path(json_out).read_text(encoding="utf-8"))
            self.assertEqual(data["language_mode"], "multilingual")
            self.assertEqual(data["fallback_language"], "de")
            self.assertEqual(data["asr_align_method"], "hybrid_multilingual_onnx_int8")
            self.assertEqual(len(data["detected_languages"]), 2)
            self.assertEqual([m["lang"] for m in data["detected_languages"]], ["en", "pl"])
            words = data["segments"][0]["words"]
            self.assertEqual([w["lang"] for w in words], ["en", "pl"])

    def test_audio_engine_blocks_unsupported_backends_for_multilingual(self):
        for unsupported_bk, dev_mode in (("wcpp_vulkan", "GPU"), ("cpu_fw", "CPU"), ("wcpp_cpu", "CPU"), ("mlx_cpu", "CPU")):
            with tempfile.TemporaryDirectory() as tmp:
                fake_os_doc = MagicMock()
                fake_os_doc.is_dev = True
                fake_os_doc.install_dir = tmp
                fake_os_doc.app_data_dir = tmp
                fake_os_doc.get_ffmpeg_cmd.return_value = "ffmpeg"
                fake_os_doc.get_temp_folder.return_value = tmp
                fake_os_doc.get_all_prefs.return_value = {"gui_lang": "en", "model": "large-v3"}

                eng = AudioEngine(fake_os_doc, MagicMock())
                eng.models_dir = tmp
                eng.resolve_transcription_backend = MagicMock(return_value=(unsupported_bk, dev_mode))
                eng.run_whisper = MagicMock()

                with self.assertRaises(PipelineUserError, msg=f"Backend {unsupported_bk} should raise PipelineUserError"):
                    eng.run_analysis_pipeline({
                        "lang": MULTILINGUAL_LANG_TOKEN,
                        "fallback_lang": "pl",
                        "device": "Auto",
                        "source_file": os.path.join(tmp, "dummy.wav"),
                    })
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

            eng = AudioEngine(fake_os_doc, MagicMock())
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
                        {"start": 0.0, "end": 10.0, "lang": "en", "confidence": 0.94, "source": "lid"},
                        {"start": 10.0, "end": 20.0, "lang": "pl", "confidence": 0.91, "source": "lid"},
                    ],
                },
                {
                    "id": 1,
                    "text": "Czesc",
                    "start": 10.1,
                    "end": 10.6,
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
    def test_welcome_enabled_on_cuda_and_mlx_shows_info_card_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _FakePrefsEngine(prefs={"gui_lang": "en", "lang": ""}, models_dir=tmp, backend="cuda_fw", device_mode="GPU")
            win = _FakeWelcomeWin(eng, lang="en")
            build_welcome_view(win)

            self.assertEqual(win._combo_lang.options_list[0], "Multilingual (Experimental)")
            self.assertEqual(win._combo_lang._disabled_items, {})
            self.assertTrue(win._multilingual_fallback_container.isHidden())

            # Selecting Multilingual expands fallback + honest explanation card (always visible)
            win._combo_lang.setValue(win._multilingual_lang_label)
            self.assertFalse(win._multilingual_fallback_container.isHidden())
            self.assertFalse(win._w_multilingual_info_card.isHidden())
            self.assertEqual(win._multilingual_fallback_container.maximumHeight(), 16777215)
            self.assertEqual(eng.load_preferences().get("lang"), "multilingual")

            # Verify honest trade-off text is rendered inside info card without clipping
            labels = win._w_multilingual_info_card.findChildren(QLabel)
            self.assertTrue(any("8-22" in lbl.text() for lbl in labels))

            # P1 #1 regression: full wrapped height in BOTH EN and PL locales
            for loc in ("en", "pl"):
                eng_loc = _FakePrefsEngine(prefs={"gui_lang": loc, "lang": "multilingual"}, models_dir=tmp, backend="cuda_fw", device_mode="GPU")
                win_loc = _FakeWelcomeWin(eng_loc, lang=loc)
                build_welcome_view(win_loc)
                win_loc.resize(config.S(900), config.S(680))
                win_loc.show()
                QCoreApplication.processEvents()
                win_loc._sync_multilingual_ui(animated=False)
                QCoreApplication.processEvents()
                lbl = win_loc._ml_info_lbl
                needed = lbl.heightForWidth(lbl.width())
                self.assertGreaterEqual(
                    lbl.height(),
                    needed,
                    f"Multilingual info card clipped in locale={loc}: height={lbl.height()} < heightForWidth({lbl.width()})={needed}",
                )
                win_loc.close()
                win_loc.deleteLater()

            # Verify resolve_language_code helper
            self.assertEqual(
                resolve_language_code(win._multilingual_lang_label, config.SUPPORTED_LANGUAGES, win._multilingual_lang_label),
                "multilingual",
            )

            # Start validation forwards lang='multilingual' + fallback_lang='en'
            sample_wav = os.path.join(tmp, "clip.wav")
            Path(sample_wav).write_bytes(b"RIFF")
            win.drop_zone_0.get_files = MagicMock(return_value=[sample_wav])
            win.drop_zone_0.get_file = MagicMock(return_value=sample_wav)
            win._track_names_to_indices = MagicMock(return_value=[])
            win._stack.addWidget(QWidget())
            win.go_to_page = MagicMock(side_effect=win._stack.setCurrentIndex)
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

            ctrl = BackgroundLifecycleController(win)
            with (
                patch("gui.controllers.background_lifecycle_controller.AnalysisWorker", _CaptureWorker),
                patch("gui.controllers.background_lifecycle_controller.QTimer.singleShot", side_effect=lambda ms, fn: fn()),
                patch.object(ctrl, "start_async_clips_layout_and_proxy"),
            ):
                ctrl.on_start_analysis()
            self.assertEqual(captured_settings.get("lang"), "multilingual")
            self.assertEqual(captured_settings.get("fallback_lang"), "en")

    def test_welcome_disables_multilingual_on_vulkan_and_cpu_with_tooltip_and_resets_saved(self):
        for bk, mode, expected_tt_key in (
            ("wcpp_vulkan", "GPU", "tt_multilingual_unavailable_vulkan"),
            ("cpu_fw", "CPU", "tt_multilingual_unavailable_cpu"),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                eng = _FakePrefsEngine(
                    prefs={"gui_lang": "en", "lang": "multilingual"},
                    models_dir=tmp,
                    backend=bk,
                    device_mode=mode,
                )
                win = _FakeWelcomeWin(eng, lang="en")
                build_welcome_view(win)

                ml_lbl = win._multilingual_lang_label
                # Saved 'multilingual' MUST reset to placeholder when backend is unsupported
                self.assertEqual(win._combo_lang.text(), win.txt("lbl_choose_recording_language"))
                self.assertTrue(win._multilingual_fallback_container.isHidden())
                self.assertIn(ml_lbl, win._combo_lang._disabled_items)
                self.assertEqual(win._combo_lang._disabled_items[ml_lbl], win.txt(expected_tt_key))

                # Open popup and verify item flags, click rejection, and keyboard skip
                from PySide6.QtGui import QMouseEvent
                from PySide6.QtCore import QPointF
                ev = QMouseEvent(
                    QEvent.MouseButtonPress,
                    QPointF(5, 5),
                    Qt.LeftButton,
                    Qt.LeftButton,
                    Qt.NoModifier,
                )
                win._combo_lang.mousePressEvent(ev)
                try:
                    lw = win._combo_lang.list_widget
                    item0 = lw.item(0)
                    self.assertEqual(item0.text(), ml_lbl)
                    self.assertFalse(bool(item0.flags() & Qt.ItemIsEnabled))
                    self.assertFalse(bool(item0.flags() & Qt.ItemIsSelectable))

                    # Click on disabled item must NOT select it
                    win._combo_lang._on_item_clicked(item0, win._combo_lang.popup)
                    self.assertNotEqual(win._combo_lang.text(), ml_lbl)

                    # Keyboard filter & selection MUST skip disabled item 0
                    win._combo_lang.line_edit.setText("")
                    win._combo_lang._apply_filter()
                    cur = lw.currentItem()
                    self.assertIsNotNone(cur)
                    self.assertNotEqual(cur.text(), ml_lbl)
                    win._combo_lang._move_selection(-1)
                    self.assertNotEqual(lw.currentItem().text(), ml_lbl)
                finally:
                    if hasattr(win._combo_lang, "popup") and win._combo_lang.popup is not None:
                        win._combo_lang.popup.close()

                # Also verify on_start_analysis blocks unsupported backend
                ctrl = BackgroundLifecycleController(win)
                win._combo_lang.setText(ml_lbl)
                win.go_to_page = MagicMock()
                with patch("gui.dialogs.msgbox.CustomMsgBox") as mock_msg:
                    ctrl.on_start_analysis()
                    mock_msg.assert_called_once()
                win.go_to_page.assert_not_called()

    def test_settings_fallback_visibility_two_way_sync_and_manual_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _FakePrefsEngine(
                prefs={
                    "gui_lang": "en",
                    "lang": "en",
                    "multilingual_fallback_manual": False,
                    "multilingual_fallback_lang": "",
                },
                models_dir=tmp,
                backend="cuda_fw",
                device_mode="GPU",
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

                    # Single language -> Fallback row AND its top divider MUST be hidden
                    self.assertTrue(dlg._multilingual_fallback_row.isHidden())
                    self.assertTrue(dlg._multilingual_fallback_divider.isHidden())
                    self.assertTrue(getattr(dlg._multilingual_fallback_row, "_is_conditionally_hidden", False))

                    # Enable Multilingual on Welcome -> Settings row + divider become visible
                    eng.save_preferences({"lang": "multilingual"})
                    dlg._sync_multilingual_fallback_visibility()
                    self.assertFalse(dlg._multilingual_fallback_row.isHidden())
                    self.assertFalse(dlg._multilingual_fallback_divider.isHidden())
                    self.assertFalse(getattr(dlg._multilingual_fallback_row, "_is_conditionally_hidden", True))

                    # Switching Device live to CPU hides row + divider immediately
                    dlg.dropdown_device.setValue("CPU")
                    self.assertTrue(dlg._multilingual_fallback_row.isHidden())
                    self.assertTrue(dlg._multilingual_fallback_divider.isHidden())

                    # Switching back to Auto restores visibility
                    dlg.dropdown_device.setValue("Auto")
                    self.assertFalse(dlg._multilingual_fallback_row.isHidden())
                    self.assertFalse(dlg._multilingual_fallback_divider.isHidden())

                    # P2 #1 regression: _restore_state_dict(_get_current_state_dict()) (no 'lang' key)
                    # MUST keep Fallback row + divider visible when persisted prefs['lang'] == 'multilingual'
                    cur_state = dlg._get_current_state_dict()
                    self.assertNotIn("lang", cur_state)
                    dlg._restore_state_dict(cur_state)
                    self.assertFalse(dlg._multilingual_fallback_row.isHidden())
                    self.assertFalse(dlg._multilingual_fallback_divider.isHidden())

                    # Two-way sync + P1 #4 unsaved manual fallback vs gui_lang switch
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), "English")
                    self.assertFalse(dlg._multilingual_fallback_manual)

                    dlg.dropdown_lang.setValue(config.SUPPORTED_LANGS["pl"])
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), "Polski")
                    self.assertFalse(dlg._multilingual_fallback_manual)

                    dlg.dropdown_multilingual_fallback.setValue("Deutsch")
                    self.assertTrue(dlg._multilingual_fallback_manual)
                    dlg.dropdown_lang.setValue(config.SUPPORTED_LANGS["fr"])
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), "Deutsch")
                    self.assertEqual(dlg.dropdown_multilingual_fallback.property("fallback_lang_code"), "de")

                    dlg._apply_settings()
                    self.assertTrue(eng.load_preferences()["multilingual_fallback_manual"])
                    self.assertEqual(eng.load_preferences()["multilingual_fallback_lang"], "de")

                    # Unsaved revert follows gui_lang again when switching to a different GUI language
                    dlg._multilingual_fallback_manual = False
                    dlg.dropdown_multilingual_fallback.setProperty("fallback_lang_code", "")
                    dlg.dropdown_lang.setValue(config.SUPPORTED_LANGS["es"])
                    self.assertEqual(dlg.dropdown_multilingual_fallback.text(), config.SUPPORTED_LANGUAGES["es"])
                    dlg._apply_settings()
                    self.assertFalse(eng.load_preferences()["multilingual_fallback_manual"])
                    self.assertEqual(win._combo_fallback_lang.text(), config.SUPPORTED_LANGUAGES["es"])
                finally:
                    dlg._finish_close(0)
                    dlg.deleteLater()
                    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_11_lang_i18n_parity_for_multilingual_keys(self):
        required_keys = {
            "opt_lang_multilingual",
            "lbl_multilingual_fallback",
            "tt_multilingual_fallback",
            "msg_multilingual_info",
            "tt_multilingual_unavailable_vulkan",
            "tt_multilingual_unavailable_cpu",
            "msg_multilingual_unsupported_backend",
        }
        removed_keys = {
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
            for rk in removed_keys:
                self.assertNotIn(rk, data, f"Obsolete key {rk} still in {fp.name}")
            for k in required_keys:
                val = data.get(k, "")
                self.assertTrue(isinstance(val, str) and val.strip(), f"Empty {fp.name}.{k}")
                self.assertNotIn("\u2014", val, f"Em dash in {fp.name}.{k}")
                self.assertNotIn("\u2013", val, f"En dash in {fp.name}.{k}")
        self.assertEqual(len(ref_keys), 874)


if __name__ == "__main__":
    unittest.main()
