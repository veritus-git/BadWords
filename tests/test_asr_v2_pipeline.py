#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Empirical unit & regression tests for BadWords ASR v2 production pipeline:
- 4-backend routing (NVIDIA CUDA, whisper.cpp Vulkan, whisper.cpp CPU, Apple MLX)
- Adaptive Waveform Zero-Energy Edge Walker (pause borders vs mid-sentence immunity)
- Internal-Silence Valley Guard (>= 180 ms valley inside stolen span)
- Acoustic-Pause CTC Window Split (>= 250 ms dead-silence valley between words)
- Adaptive VADGuard (-45 dB quiet speech gap recovery)
- LoopGuard, phantom echo dedup, multilingual hallucination filtering, hotwords v2
- Romanization + digit expansion fallbacks (including Polish l-stroke)
- whisper.cpp BPE gluing, zero-width timestamp guard, and zero -mc 0
- MLX runner parity (temperature=0.0, logprob_threshold=-0.85, prepended hotwords)
- +133 ms offline fallback & ASR v2 0 ms timeline cuts with zero legacy Silence snap
"""

import builtins
import copy
import os
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import numpy as np

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import osdoc
from engine.audio_engine import AudioEngine
from engine.asr_v2 import (
    WHISPER_BIAS_OFFSET_S,
    _apply_internal_silence_guard,
    _refine_pause_border_edges_waveform,
    adaptive_vad_rms_threshold,
    apply_whisper_bias_compensation,
    compute_speech_rms_p85,
    dedup_phantom_echo_words,
    detect_hallucination_loop_spans,
    expand_digits_and_romanize_for_ctc,
    extract_hotwords_v2,
    filter_phantom_and_unintelligible_segment,
    find_uncovered_vad_gaps,
    romanize_for_ctc,
    sanitize_hallucinations_safe,
    Wav2Vec2OnnxAligner,
)
from engine.asr_v2_runner import build_runner_config
from engine.wcpp_backend import parse_wcpp_verbose_words, WhisperCppServer


def _tone(dur_s: float, sr: int = 16000, db: float = -18.0, freq: float = 220.0) -> np.ndarray:
    t = np.arange(int(round(dur_s * sr)), dtype=np.float32) / float(sr)
    amp = float(10.0 ** (db / 20.0)) * np.sqrt(2.0)
    return (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)


class TestAsrV2Pipeline(unittest.TestCase):
    def setUp(self):
        self.doc = osdoc.OSDoctor()
        self.engine = AudioEngine(self.doc, None)

    def test_adaptive_waveform_edge_walker_pause_only(self):
        sr = 16000
        audio = np.zeros(int(3.2 * sr), dtype=np.float32)
        # Word 1 burst occupies [1.00, 1.44]; mock CTC clipped slightly late/early at [1.05, 1.38]
        audio[int(1.00 * sr):int(1.44 * sr)] = _tone(0.44, sr=sr, db=-16.0)
        # Word 2 + Word 3 continuous speech in [2.10, 2.75] (gap 0.02s < 0.12s between them)
        audio[int(2.10 * sr):int(2.75 * sr)] = _tone(0.65, sr=sr, db=-16.0)

        words = [
            {"word": " alpha", "start": 1.05, "end": 1.38},
            {"word": " beta", "start": 2.12, "end": 2.40},
            {"word": " gamma", "start": 2.41, "end": 2.72},
        ]
        refined = _refine_pause_border_edges_waveform(words, audio, sr=sr)
        # Pause-bordering word 1 walks outward to capture leading/trailing acoustic energy
        self.assertLess(refined[0]["start"], 1.04)
        self.assertGreater(refined[0]["end"], 1.39)
        # Internal continuous boundary (beta.end / gamma.start) stays untouched (0.0 ms shift)
        self.assertAlmostEqual(refined[1]["end"], 2.40, places=4)
        self.assertAlmostEqual(refined[2]["start"], 2.41, places=4)

    def test_internal_silence_valley_guard_fixes_stolen_vowel(self):
        # Grid: 10ms frames, dt=0.01, half_win=0.005, win_s=0.0
        n_frames = 150
        dt = 0.01
        half_win = 0.005
        is_active = np.zeros(n_frames, dtype=bool)
        # Voiced island A [0.10..0.48], dead silence [0.48..0.78] (300ms >= 180ms), voiced island B [0.78..1.20]
        is_active[10:48] = True
        is_active[78:120] = True

        spans = [
            {"w_idx": 0, "ctc_s": 0.10, "ctc_e": 0.40},
            {"w_idx": 1, "ctc_s": 0.40, "ctc_e": 1.15},  # Stole end of prev word across 300ms pause
        ]
        _apply_internal_silence_guard(spans, is_active, win_s=0.0, dt=dt, half_win=half_win, min_internal_sil_s=0.18)
        self.assertGreater(spans[0]["ctc_e"], 0.45)
        self.assertGreaterEqual(spans[1]["ctc_s"], 0.74)

    def test_acoustic_pause_ctc_window_split(self):
        # Construct dummy inactive instance of Wav2Vec2OnnxAligner without disk model
        aligner = Wav2Vec2OnnxAligner.__new__(Wav2Vec2OnnxAligner)
        n_frames = 300
        dt = 0.01
        half_win = 0.005
        is_active = np.ones(n_frames, dtype=bool)
        # Real 340ms dead-silence pause at [1.18..1.52] despite continuous Whisper timestamps
        is_active[118:152] = False

        words = [
            {"word": " First", "start": 0.40, "end": 0.80},
            {"word": " done.", "start": 0.81, "end": 1.48},
            {"word": " Next", "start": 1.49, "end": 1.85},  # Whisper gap = 10ms (< 250ms)
        ]
        groups = aligner._split_ctc_groups(words, is_active, win_s=0.0, dt=dt, half_win=half_win)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0][0], [0, 1])
        self.assertEqual(groups[1][0], [2])
        self.assertGreater(groups[1][1], 1.25)
        self.assertLess(groups[1][1], 1.45)

    def test_adaptive_vad_guard_quiet_speech_recovery(self):
        sr = 16000
        # 5 seconds total: 0..1s silence, 1..4s quiet -45 dB speech, 4..5s silence
        audio = np.zeros(5 * sr, dtype=np.float32)
        audio[int(1.0 * sr):int(4.0 * sr)] = _tone(3.0, sr=sr, db=-45.0)
        p85 = compute_speech_rms_p85(audio, sr=sr)
        thr = adaptive_vad_rms_threshold(p85)
        self.assertLess(thr, -48.0)

        # Whisper covered only 0.5s out of 5s -> gap [1.0, 4.0] must be uncovered and recovered
        words = [{"word": "hi", "start": 0.2, "end": 0.4}]
        vad_intervals = [(1.0, 4.0)]
        gaps, loop_spans = find_uncovered_vad_gaps(words, vad_intervals, 0.0, 5.0, audio, sr=sr, min_gap_s=2.0, speech_p85_db=p85)
        self.assertEqual(loop_spans, [])
        self.assertTrue(any(g0 <= 1.2 and g1 >= 3.8 for g0, g1 in gaps), f"Expected quiet speech gap, got {gaps}")

    def test_loop_guard_phantom_filter_and_echo_dedup(self):
        # Genuine 2x retake is kept; 5x loop is compressed to single instance
        retake = [{"word": " we", "start": 0.1, "end": 0.2}, {"word": " we", "start": 0.25, "end": 0.4}, {"word": " go", "start": 0.45, "end": 0.6}]
        self.assertEqual(detect_hallucination_loop_spans(retake), [])

        loop = [{"word": " yeah", "start": i * 0.2, "end": i * 0.2 + 0.15} for i in range(6)]
        sanitized = sanitize_hallucinations_safe(loop, quick=False)
        self.assertLess(len(sanitized), len(loop))
        self.assertTrue(any(w.get("_is_hallucination") for w in sanitized))

        # Back-to-back duplicate echo (len >= 3, gap <= 45ms, uncertain prob) deduplicated
        echoes = [
            {"word": " hello", "start": 1.00, "end": 1.15, "probability": 0.4},
            {"word": " hello", "start": 1.17, "end": 1.32, "probability": 0.9},
        ]
        deduped = dedup_phantom_echo_words(echoes)
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]["end"], 1.32)

        # Multilingual phantom hallucination phrases
        self.assertEqual(
            filter_phantom_and_unintelligible_segment([
                {"word": " Thanks", "start": 0.0, "end": 0.3},
                {"word": " for", "start": 0.3, "end": 0.5},
                {"word": " watching.", "start": 0.5, "end": 1.0},
            ]),
            [],
        )
        self.assertEqual(
            filter_phantom_and_unintelligible_segment([{"word": " [music]", "start": 0.0, "end": 1.0}]),
            [],
        )

    def test_extract_hotwords_v2_and_romanize_fallbacks(self):
        hw = extract_hotwords_v2("This uses DaVinci Resolve with CUDA, ONNX, and C++ at 192.168.1.10 or silero-vad.")
        self.assertIn("DaVinci", hw)
        self.assertIn("CUDA", hw)
        self.assertIn("ONNX", hw)
        self.assertIn("silero-vad", hw)
        self.assertNotIn("This", hw)

        # Force fallback path without optional anyascii/num2words modules
        orig_import = builtins.__import__
        def _block_optional(name, *args, **kwargs):
            if name in ("anyascii", "num2words"):
                raise ImportError(name)
            return orig_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=_block_optional):
            self.assertEqual(romanize_for_ctc("Łódź").lower(), "lodz")
            self.assertIn("twenty three", expand_digits_and_romanize_for_ctc("123", "en"))
            pl_num = expand_digits_and_romanize_for_ctc("25", "pl")
            self.assertIn("dwadziescia", pl_num)

    def test_wcpp_bpe_gluing_zero_width_guard_and_server_flags(self):
        verbose = {
            "segments": [
                {
                    "start": 1.0,
                    "end": 2.0,
                    "text": " Hello, world",
                    "words": [
                        {"word": " Hel", "start": 1.00, "end": 1.15, "probability": 0.9},
                        {"word": "lo", "start": 1.15, "end": 1.15, "probability": 0.9},   # zero-width end==start
                        {"word": ",", "start": 1.30, "end": 1.25, "probability": 0.8},    # inverted end<start
                        {"word": " world", "start": 1.40, "end": 1.80, "probability": 0.95},
                    ],
                }
            ]
        }
        words = parse_wcpp_verbose_words(verbose, offset_s=10.0)
        self.assertEqual([w["word"] for w in words], [" Hello,", " world"])
        self.assertAlmostEqual(words[0]["start"], 11.0, places=3)
        self.assertGreater(words[0]["end"], words[0]["start"])
        self.assertAlmostEqual(words[1]["start"], 11.4, places=3)

        # Ensure WhisperCppServer adds -ng on CPU mode, omits -dtw when disabled, and never passes -mc 0
        srv = WhisperCppServer("whisper-server", "ggml-large-v3-q5_0.bin", use_gpu=False, threads=4, use_dtw=False)
        captured_cmds = []
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        mock_proc.stdout = None
        mock_proc.stderr = None

        with patch("subprocess.Popen", side_effect=lambda cmd, **kw: (captured_cmds.append(cmd), mock_proc)[1]):
            with patch("socket.create_connection", return_value=MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None)):
                srv.start()
                srv.stop()

        self.assertTrue(captured_cmds)
        cmd = captured_cmds[0]
        self.assertIn("-ng", cmd)
        self.assertNotIn("-mc", cmd)
        self.assertNotIn("-dtw", cmd)

    def test_mlx_and_vulkan_runner_scripts_and_backend_routing(self):
        from pathlib import Path
        runner_src = Path(SRC_DIR, "engine", "asr_v2_runner.py").read_text(encoding="utf-8")
        compile(runner_src, "asr_v2_runner.py", "exec")
        self.assertIn("temperature=0.0", runner_src)
        self.assertIn("logprob_threshold=-0.85", runner_src)
        self.assertIn("combined_prompt", runner_src)
        self.assertIn("use_gpu=False", runner_src)
        self.assertIn("wcpp_cpu", runner_src)

        mlx_cfg = build_runner_config(
            backend="mlx",
            audio_path="/tmp/in.wav",
            json_path="/tmp/out.json",
            models_dir="/tmp/models",
            libs_dir="/tmp/libs",
            bin_dir="/tmp/bin",
            src_dir="/tmp/src",
            install_dir="/tmp/inst",
            model_size="large-v3",
            lang="en",
            fw_device="cpu",
            compute_type="int8",
            initial_prompt_str="Umm, uh...",
            hotwords_str="DaVinci, ONNX",
            optimal_cpu_threads=4,
            model_cpu_threads=4,
            worker_cnt=1,
            is_mac=True,
            mlx_repo="mlx-community/whisper-large-v3-mlx",
        )
        self.assertEqual(mlx_cfg["backend"], "mlx")
        self.assertTrue(mlx_cfg["is_gpu_mode"])
        self.assertTrue(mlx_cfg["use_async_align"])

        vk_cfg = build_runner_config(
            backend="wcpp_vulkan",
            audio_path="/tmp/in.wav",
            json_path="/tmp/out.json",
            models_dir="/tmp/models",
            libs_dir="/tmp/libs",
            bin_dir="/tmp/bin",
            src_dir="/tmp/src",
            install_dir="/tmp/inst",
            model_size="large-v3",
            lang="pl",
            fw_device="cpu",
            compute_type="int8",
            initial_prompt_str="Eee, yyy...",
            hotwords_str="",
            optimal_cpu_threads=4,
            model_cpu_threads=4,
            worker_cnt=1,
            is_mac=False,
        )
        self.assertEqual(vk_cfg["backend"], "wcpp_vulkan")
        self.assertTrue(vk_cfg["is_gpu_mode"])

        # Routing checks
        with patch("engine.wcpp_backend.find_whisper_server_binary", return_value="/bin/whisper-server"):
            with patch.object(self.doc, "is_mac", False):
                with patch.object(self.doc, "has_nvidia_support", return_value=True):
                    with patch.object(self.engine, "_has_faster_whisper", return_value=True):
                        with patch.object(self.engine, "is_cuda_functional", return_value=(True, "")):
                            self.assertEqual(self.engine.resolve_transcription_backend("Auto"), ("cuda_fw", "GPU"))
                with patch.object(self.doc, "has_nvidia_support", return_value=False):
                    with patch("engine.wcpp_backend.has_vulkan_gpu_support", return_value=True):
                        self.assertEqual(self.engine.resolve_transcription_backend("Auto"), ("wcpp_vulkan", "GPU"))
                    with patch("engine.wcpp_backend.has_vulkan_gpu_support", return_value=False):
                        with patch.object(self.engine, "_has_faster_whisper", return_value=True):
                            self.assertEqual(self.engine.resolve_transcription_backend("Auto"), ("cpu_fw", "CPU"))
                        with patch.object(self.engine, "_has_faster_whisper", return_value=False):
                            self.assertEqual(self.engine.resolve_transcription_backend("Auto"), ("wcpp_cpu", "CPU"))
            with patch.object(self.doc, "is_mac", True):
                with patch.object(self.engine, "mlx_available", return_value=True):
                    self.assertEqual(self.engine.resolve_transcription_backend("Auto"), ("mlx", "GPU"))

    def test_offline_bias_fallback_and_zero_silence_snap_cuts(self):
        words_raw = [
            {"word": " hello", "start": 1.0, "end": 1.4},
            {"word": " world", "start": 2.9, "end": 3.0},
        ]
        fb = apply_whisper_bias_compensation(words_raw, total_dur=3.05)
        self.assertAlmostEqual(fb[0]["start"], 1.0 + WHISPER_BIAS_OFFSET_S, places=4)
        self.assertLessEqual(fb[1]["end"], 3.05)

        # ASR v2 transcript: meta_asr_version=2 forces offset=0.0 even if settings['offset']=0.133,
        # and does NOT snap cut boundary across a silence gap
        v2_words = [
            {"id": 1, "word": "one", "start": 1.00, "end": 1.50, "status": "normal", "meta_asr_version": 2,
             "meta_global_silence": [{"s": 0.0, "e": 0.80}]},
            {"id": 2, "word": "two", "start": 1.50, "end": 2.00, "status": "bad"},
        ]
        ops, cuts = self.engine.calculate_timeline_structure_with_cuts(
            copy.deepcopy(v2_words), 25.0, {"offset": 0.133, "snap_max": 0.25, "silence_cut": False, "auto_cut_colors": ["bad"]}
        )
        # Cut occurs cleanly at 1.50s -> frame round(1.50 * 25) = 38 (NOT offset by 0.133s -> 41, NOT snapped)
        self.assertEqual(ops[0]["e"], int(round(1.50 * 25.0)))
        self.assertEqual(cuts[0]["s"], int(round(1.50 * 25.0)))

        # Legacy transcript without meta_asr_version preserves offset=0.133 compatibility
        legacy_words = [
            {"id": 1, "word": "one", "start": 1.00, "end": 1.50, "status": "normal"},
            {"id": 2, "word": "two", "start": 1.50, "end": 2.00, "status": "bad"},
        ]
        ops_leg, _ = self.engine.calculate_timeline_structure_with_cuts(
            copy.deepcopy(legacy_words), 25.0, {"offset": 0.133, "silence_cut": False, "auto_cut_colors": ["bad"]}
        )
        self.assertEqual(ops_leg[0]["e"], int(round(1.50 * 25.0)) + int(round(0.133 * 25.0)))

    def test_generated_runner_scripts_have_no_undefined_symbols(self):
        import ast, builtins, symtable
        from pathlib import Path

        runner_path = Path(SRC_DIR) / "engine" / "asr_v2_runner.py"
        code = runner_path.read_text(encoding="utf-8")
        ast.parse(code)
        st = symtable.symtable(code, str(runner_path), "exec")
        mod_syms = {
            s.get_name()
            for s in st.get_symbols()
            if s.is_assigned() or s.is_imported() or s.is_namespace()
        } | set(dir(builtins))
        undefined = []

        def _walk(tbl, scope="<module>"):
            for sym in tbl.get_symbols():
                if sym.is_referenced() and not (sym.is_local() or sym.is_parameter() or sym.is_imported() or sym.is_free()):
                    if sym.get_name() not in mod_syms:
                        undefined.append((scope, sym.get_name()))
            for ch in tbl.get_children():
                _walk(ch, ch.get_name())

        _walk(st)
        self.assertEqual(undefined, [], f"Undefined runner symbols in asr_v2_runner.py: {undefined}")

        for bk in ("cuda_fw", "cpu_fw", "wcpp_vulkan", "wcpp_cpu", "mlx", "mlx_cpu"):
            cfg = build_runner_config(
                backend=bk,
                model_size="large-v3",
                fw_device="cuda" if bk == "cuda_fw" else "cpu",
                compute_type="int8_float32" if bk == "cuda_fw" else "int8",
                lang="en",
                initial_prompt_str="Umm, uh...",
                hotwords_str="",
                audio_path="/tmp/test.wav",
                json_path="/tmp/test.json",
                models_dir="/tmp/models",
                bin_dir="/tmp/bin",
                libs_dir="/tmp/libs",
                src_dir="/tmp/src",
                ffmpeg_cmd="ffmpeg",
                optimal_cpu_threads=4,
                model_cpu_threads=4,
                worker_cnt=1,
                is_mac=(bk in ("mlx", "mlx_cpu")),
                install_dir="/tmp/BadWords",
            )
            self.assertEqual(cfg["backend"], bk)


if __name__ == "__main__":
    unittest.main()
