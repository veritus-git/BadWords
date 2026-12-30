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
    _build_fw_transcription_options,
    build_intra_chunk_switch_spans,
    detect_b_zeros_window_switch,
    group_chunk_vad_probe_windows,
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
            hotwords_str="", filter_fn=None, **_kwargs,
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
            self.assertEqual(
                win._multilingual_fallback_container.maximumHeight(),
                win._multilingual_fallback_container.minimumHeight(),
            )
            self.assertGreater(win._multilingual_fallback_container.height(), config.S(80))
            self.assertEqual(eng.load_preferences().get("lang"), "multilingual")

            # Verify honest trade-off text is rendered inside info card without clipping
            labels = win._w_multilingual_info_card.findChildren(QLabel)
            self.assertTrue(any("frequent language switches" in lbl.text().lower() for lbl in labels))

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
        self.assertGreaterEqual(len(ref_keys), 874)


class TestBZerosIntraChunkSwitchSplit(unittest.TestCase):
    def test_group_chunk_vad_probe_windows(self):
        # Fewer than 2 valid windows -> []
        self.assertEqual(
            group_chunk_vad_probe_windows([(0.0, 4.0)], pad_s=0.0, pad_e=10.0, max_valid_enc_frames=500),
            [],
        )
        # Empty / degenerate -> []
        self.assertEqual(
            group_chunk_vad_probe_windows([], pad_s=0.0, pad_e=10.0, max_valid_enc_frames=500),
            [],
        )
        # Groups < 0.35s pauses up to 5.5s, merges < 1.4s orphan into neighbor up to 6.8s,
        # and computes exact 50 Hz encoder frame indices.
        vad = [
            (10.0, 12.0),   # local 0.0-2.0
            (12.2, 13.5),   # gap 0.2s -> grouped to 0.0-3.5
            (14.5, 15.2),   # tiny 0.7s orphan (gap 1.0s left) -> merges left to 0.0-5.2
            (16.5, 19.0),   # local 6.5-9.0
            (19.2, 21.5),   # gap 0.2s -> grouped to 6.5-11.5 (dur 5.0 <= 5.5)
        ]
        wins = group_chunk_vad_probe_windows(
            vad, pad_s=10.0, pad_e=22.0, max_valid_enc_frames=580
        )
        self.assertEqual(len(wins), 2)
        la0, lb0, fa0, fb0 = wins[0]
        la1, lb1, fa1, fb1 = wins[1]
        self.assertAlmostEqual(la0, 0.0, places=3)
        self.assertAlmostEqual(lb0, 5.2, places=3)
        self.assertEqual((fa0, fb0), (0, 260))
        self.assertAlmostEqual(la1, 6.5, places=3)
        self.assertAlmostEqual(lb1, 11.5, places=3)
        self.assertEqual((fa1, fb1), (325, 575))

        # Respects max_valid_enc_frames clamp and rejects < 40 frame windows
        wins_clamped = group_chunk_vad_probe_windows(
            [(0.0, 3.0), (4.0, 6.5)], pad_s=0.0, pad_e=10.0, max_valid_enc_frames=220
        )
        self.assertEqual(wins_clamped, [])

    def test_detect_b_zeros_window_switch_rules(self):
        # Rule A: strong Top-1 switch (l1 != chunk_lang, p1 >= 0.55, margin >= 0.18)
        self.assertEqual(
            detect_b_zeros_window_switch([("<|en|>", 0.72), ("<|pl|>", 0.18), ("<|de|>", 0.05)], "pl"),
            ("en", 0.72, "lid"),
        )
        # Rule B: context-leakage rescued Top-2
        # (l1 == chunk_lang, p1 <= 0.48, l2 != chunk_lang, p2 >= 0.24, p2 >= 1.5*p3)
        self.assertEqual(
            detect_b_zeros_window_switch([("pl", 0.44), ("en", 0.30), ("de", 0.12)], "pl"),
            ("en", 0.30, "lid_sub"),
        )
        # Reject weak/noisy ja/nn spikes
        self.assertEqual(
            detect_b_zeros_window_switch([("ja", 0.39), ("pl", 0.30), ("nn", 0.15)], "pl"),
            ("pl", 0.0, "chunk"),
        )
        self.assertEqual(
            detect_b_zeros_window_switch([("pl", 0.45), ("nn", 0.26), ("ja", 0.20)], "pl"),
            ("pl", 0.45, "chunk"),
        )
        # Reject Rule A when margin < 0.18
        self.assertEqual(
            detect_b_zeros_window_switch([("en", 0.56), ("pl", 0.40)], "pl"),
            ("pl", 0.0, "chunk"),
        )
        # Reject Rule B when p1 > 0.48
        self.assertEqual(
            detect_b_zeros_window_switch([("pl", 0.52), ("en", 0.30), ("de", 0.05)], "pl"),
            ("pl", 0.52, "chunk"),
        )

    def test_build_intra_chunk_switch_spans_seam_pad_and_shards(self):
        # Monolingual -> []
        self.assertEqual(
            build_intra_chunk_switch_spans(
                [(0.0, 4.0, "pl", 0.9, "chunk"), (5.0, 9.0, "pl", 0.85, "chunk")],
                pad_s=10.0, pad_e=20.0, keep_s=10.25, keep_e=19.75, chunk_lang="pl",
            ),
            [],
        )
        # Tiny < 1.8s edge foreign shard is absorbed -> []
        self.assertEqual(
            build_intra_chunk_switch_spans(
                [(0.0, 1.2, "en", 0.7, "lid"), (2.0, 6.0, "pl", 0.9, "chunk"), (6.5, 10.0, "pl", 0.9, "chunk")],
                pad_s=0.0, pad_e=10.0, keep_s=0.0, keep_e=10.0, chunk_lang="pl",
            ),
            [],
        )
        # Tiny < 1.8s flanked foreign shard is absorbed -> []
        self.assertEqual(
            build_intra_chunk_switch_spans(
                [(0.0, 4.0, "pl", 0.9, "chunk"), (4.5, 5.8, "de", 0.7, "lid"), (6.2, 10.0, "pl", 0.9, "chunk")],
                pad_s=0.0, pad_e=10.0, keep_s=0.0, keep_e=10.0, chunk_lang="pl",
            ),
            [],
        )
        # Genuine PL -> EN -> PL switch with exact 0.25s seam padding
        spans = build_intra_chunk_switch_spans(
            [
                (0.0, 4.0, "pl", 0.92, "chunk"),
                (4.2, 7.6, "pl", 0.88, "chunk"),
                (8.4, 12.0, "en", 0.81, "lid"),
                (13.0, 17.0, "pl", 0.90, "chunk"),
            ],
            pad_s=10.0, pad_e=28.0, keep_s=10.25, keep_e=27.75, chunk_lang="pl",
            seam_pad_s=0.25, min_sub_speech_s=1.8,
        )
        self.assertEqual(len(spans), 3)
        self.assertEqual([s[4] for s in spans], ["pl", "en", "pl"])
        # Boundary 0/1: pad_s + 0.5*(7.6 + 8.4) = 18.0
        # Boundary 1/2: pad_s + 0.5*(12.0 + 13.0) = 22.5
        self.assertAlmostEqual(spans[0][2], 10.25, places=3)
        self.assertAlmostEqual(spans[0][3], 18.0, places=3)
        self.assertAlmostEqual(spans[0][0], 10.0, places=3)
        self.assertAlmostEqual(spans[0][1], 18.25, places=3)

        self.assertAlmostEqual(spans[1][2], 18.0, places=3)
        self.assertAlmostEqual(spans[1][3], 22.5, places=3)
        self.assertAlmostEqual(spans[1][0], 17.75, places=3)
        self.assertAlmostEqual(spans[1][1], 22.75, places=3)

        self.assertAlmostEqual(spans[2][2], 22.5, places=3)
        self.assertAlmostEqual(spans[2][3], 27.75, places=3)
        self.assertAlmostEqual(spans[2][0], 22.25, places=3)
        self.assertAlmostEqual(spans[2][1], 28.0, places=3)

    def test_build_fw_transcription_options_resolves_suppressed_tokens(self):
        fake_tok = object()
        with patch("faster_whisper.transcribe.get_suppressed_tokens", return_value=[1, 2, 99]) as mock_gst:
            opts = _build_fw_transcription_options("Prompt", hotwords_str="", tokenizer=fake_tok)
        mock_gst.assert_called_once_with(fake_tok, [-1])
        self.assertEqual(opts.suppress_tokens, [1, 2, 99])

        # Without tokenizer falls back to [-1]
        opts_none = _build_fw_transcription_options("Prompt", hotwords_str="", tokenizer=None)
        self.assertEqual(opts_none.suppress_tokens, [-1])

    def test_transcribe_chunk_fw_b_zeros_no_split_vs_split(self):
        class _FakeStorageView:
            def __init__(self, arr, dev="cpu"):
                self._arr = np.array(arr, copy=True)
                self.device = dev
                self.shape = self._arr.shape

            def to_device(self, dev_enum):
                name = "cuda" if str(dev_enum).endswith("cuda") else "cpu"
                return _FakeStorageView(self._arr, dev=name)

            def __array__(self, dtype=None):
                return np.asarray(self._arr, dtype=dtype) if dtype is not None else self._arr

        class _FakeDevice:
            cpu = "Device.cpu"
            cuda = "Device.cuda"

        fake_ct2 = SimpleNamespace(
            Device=_FakeDevice,
            StorageView=SimpleNamespace(from_array=lambda arr: _FakeStorageView(arr, dev="cpu")),
        )

        class _FakeTokenizer:
            def __init__(self, _hf, _is_ml, task="transcribe", language=None):
                self.language = language

        def _make_fw(batch_probs):
            state = {"encode_calls": 0, "det_shapes": [], "gen_langs": [], "feat_chunk_lengths": []}

            class _Inner:
                is_multilingual = True

                def detect_language(self, enc_out):
                    state["det_shapes"].append(enc_out.shape)
                    if len(enc_out.shape) == 3 and enc_out.shape[0] > 1:
                        return batch_probs
                    return [[("<|pl|>", 0.85), ("<|en|>", 0.10)]]

            class _FakeFE:
                nb_max_frames = 3000

                def __call__(self, audio, chunk_length=None):
                    state["feat_chunk_lengths"].append(chunk_length)
                    frames = max(100, int(len(audio) / 160))
                    return np.zeros((80, frames), dtype=np.float32)

            class _FW:
                def __init__(self):
                    self.model = _Inner()
                    self.hf_tokenizer = object()
                    self.feature_extractor = _FakeFE()

                def encode(self, seg_feats):
                    state["encode_calls"] += 1
                    return _FakeStorageView(np.zeros((1, 1500, 16), dtype=np.float32), dev="cpu")

                def generate_segments(self, features, tok, opts, log_progress=False, encoder_output=None):
                    state["gen_langs"].append(tok.language)
                    # Return one word near the middle of the slice
                    dur = features.shape[-1] / 100.0
                    mid = 0.5 * dur
                    txt = {"pl": " Czesc", "en": " Hello"}.get(tok.language, " Word")
                    return [SimpleNamespace(words=[
                        SimpleNamespace(word=txt, start=max(0.0, mid - 0.2), end=mid + 0.2, probability=0.95)
                    ])]

            fw = _FW()
            return fw, state

        audio = np.zeros(18 * 16000, dtype=np.float32)
        vad = [(0.5, 5.0), (6.0, 10.0), (11.0, 16.0)]

        # 1. No switch -> encode() called ONCE, 1 sub-span emitted, chunk_length=30 used
        mono_probs = [
            [("pl", 0.90), ("en", 0.05)],
            [("pl", 0.88), ("en", 0.06)],
            [("pl", 0.91), ("en", 0.04)],
        ]
        fw_mono, st_mono = _make_fw(mono_probs)
        spans_mono = []
        with (
            patch.dict(sys.modules, {"ctranslate2": fake_ct2}),
            patch("faster_whisper.tokenizer.Tokenizer", _FakeTokenizer),
            patch("faster_whisper.transcribe.get_suppressed_tokens", return_value=[-1]),
        ):
            words_m, lang_m, _conf_m, src_m = transcribe_chunk_fw_shared_encoder(
                fw_mono,
                audio,
                offset_s=0.0,
                keep_s=0.0,
                keep_e=18.0,
                is_last=True,
                fallback_lang="en",
                prev_confident_lang=None,
                prompt_for_lang_fn=lambda l: "",
                vad_intervals=vad,
                pad_s=0.0,
                pad_e=18.0,
                sub_spans_out=spans_mono,
            )
        self.assertEqual(st_mono["encode_calls"], 1)
        self.assertEqual(st_mono["feat_chunk_lengths"], [30])
        self.assertEqual(lang_m, "pl")
        self.assertEqual(src_m, "lid")
        self.assertEqual(len(spans_mono), 1)
        self.assertEqual([w["lang"] for w in words_m], ["pl"])

        # 2. Intra-chunk switch PL -> EN -> PL -> B_zeros splits with 0.25s seam padding
        split_probs = [
            [("pl", 0.92), ("en", 0.03)],
            [("en", 0.78), ("pl", 0.14), ("de", 0.03)],
            [("pl", 0.91), ("en", 0.04)],
        ]
        fw_sp, st_sp = _make_fw(split_probs)
        spans_sp = []
        with (
            patch.dict(sys.modules, {"ctranslate2": fake_ct2}),
            patch("faster_whisper.tokenizer.Tokenizer", _FakeTokenizer),
            patch("faster_whisper.transcribe.get_suppressed_tokens", return_value=[-1]),
        ):
            words_s, lang_s, _conf_s, src_s = transcribe_chunk_fw_shared_encoder(
                fw_sp,
                audio,
                offset_s=0.0,
                keep_s=0.0,
                keep_e=18.0,
                is_last=True,
                fallback_lang="en",
                prev_confident_lang=None,
                prompt_for_lang_fn=lambda l: "",
                vad_intervals=vad,
                pad_s=0.0,
                pad_e=18.0,
                sub_spans_out=spans_sp,
            )
        self.assertEqual(src_s, "lid_split")
        self.assertEqual(lang_s, "pl")
        self.assertEqual(st_sp["gen_langs"], ["pl", "en", "pl"])
        self.assertEqual([sp["lang"] for sp in spans_sp], ["pl", "en", "pl"])
        self.assertEqual([w["lang"] for w in words_s], ["pl", "en", "pl"])
        self.assertEqual([w["word"].strip() for w in words_s], ["Czesc", "Hello", "Czesc"])
        # Batch detect_language saw all 3 probe windows in a single call
        self.assertIn((3, 1500, 16), st_sp["det_shapes"])

    def test_runner_aligns_mixed_intra_chunk_spans_with_respective_aligners(self):
        align_events = []

        class _FakeAligner:
            def __init__(self, lang=None, models_dir="", preroll_s=0.025):
                self.lang = lang
                self.is_mms_fa = (lang != "en")
                self.available = True

            def align_words(self, words, audio_16k, sr=16000, lang=None):
                align_events.append((self.is_mms_fa, lang, [w["word"].strip() for w in words]))
                return words, True

        def _fake_split_shared_enc(
            fw_model, chunk_audio, offset_s, keep_s, keep_e, is_last,
            fallback_lang, prev_confident_lang, prompt_for_lang_fn,
            hotwords_str="", filter_fn=None, vad_intervals=None,
            pad_s=None, pad_e=None, sub_spans_out=None, active_langs=None,
        ):
            sub_spans_out.extend([
                {"start": 0.0, "end": 8.0, "lang": "pl", "confidence": 0.92, "source": "chunk"},
                {"start": 8.0, "end": 12.0, "lang": "en", "confidence": 0.81, "source": "lid"},
                {"start": 12.0, "end": 20.0, "lang": "pl", "confidence": 0.90, "source": "chunk"},
            ])
            return (
                [
                    {"word": " Czesc", "start": 1.0, "end": 2.0, "probability": 0.95, "lang": "pl"},
                    {"word": " settings", "start": 9.0, "end": 10.0, "probability": 0.94, "lang": "en"},
                    {"word": " check", "start": 10.1, "end": 10.8, "probability": 0.94, "lang": "en"},
                    {"word": " dobrze", "start": 14.0, "end": 15.0, "probability": 0.95, "lang": "pl"},
                ],
                "pl",
                0.88,
                "lid_split",
            )

        class _FakeWhisperModel:
            def __init__(self, *args, **kwargs):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            json_out = os.path.join(tmp, "out.json")
            audio_path = os.path.join(tmp, "mix.wav")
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
                fallback_lang="pl",
            )
            fake_audio = np.zeros(20 * 16000, dtype=np.float32)
            chunks = [(0.0, 20.0, 0.0, 20.0)]
            vad = [(0.5, 7.5), (8.5, 11.5), (12.5, 19.5)]
            fake_fw_mod = SimpleNamespace(WhisperModel=_FakeWhisperModel)

            with (
                patch("engine.asr_v2.decode_audio_16k", return_value=fake_audio),
                patch("engine.asr_v2.build_silero_vad_chunks", return_value=(chunks, vad)),
                patch("engine.asr_v2.ensure_onnx_aligner_model", return_value=tmp),
                patch("engine.asr_v2.Wav2Vec2OnnxAligner", _FakeAligner),
                patch("engine.language_id.transcribe_chunk_fw_shared_encoder", side_effect=_fake_split_shared_enc),
                patch.dict(sys.modules, {"faster_whisper": fake_fw_mod}),
            ):
                rc = run_asr_v2_from_config(cfg)

            self.assertEqual(rc, 0)
            # pl runs -> mms_fa (is_mms_fa=True), en run -> wav2vec2 (is_mms_fa=False)
            self.assertEqual(
                align_events,
                [
                    (True, "pl", ["Czesc"]),
                    (False, "en", ["settings", "check"]),
                    (True, "pl", ["dobrze"]),
                ],
            )
            data = json.loads(Path(json_out).read_text(encoding="utf-8"))
            self.assertEqual(data["asr_align_method"], "hybrid_multilingual_onnx_int8")
            self.assertEqual([m["lang"] for m in data["detected_languages"]], ["pl", "en", "pl"])
            words = data["segments"][0]["words"]
            self.assertEqual([w["lang"] for w in words], ["pl", "en", "en", "pl"])


if __name__ == "__main__":
    unittest.main()
