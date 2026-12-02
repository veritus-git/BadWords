#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Stabilization Session S1B:
- Physical CPU core detection without psutil (Linux sysfs, Win32 API, macOS sysctl, safe fallback)
  and full effective thread pool (e.g. -t 4 on 4c/4t i5-6500) for single-worker whisper-server
- No double encoder (-nlp when language is known, Auto mode locks language after first speech chunk)
- Legacy iGPU blacklist (Intel HD 400-630, old GCN) + cached Vulkan probe + iGPU no ThreadPoolExecutor
- Runner-level retry wcpp_vulkan / mlx -> wcpp_cpu + use_dtw_flag on mid-inference fallback
- Zero nvidia-smi calls in audio_engine when backend != cuda_fw
- Decision 1A default model policy (large-v3 vs large-v3-turbo) + low free RAM pre-check
- 100% silence handling in build_silero_vad_chunks, batched SileroVadOnnx.speech_probs,
  and O(N) incremental streaming chunker in audio_engine
"""

import builtins
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import osdoc
from config.settings_defaults import select_recommended_whisper_model
from engine import asr_v2, wcpp_backend
from engine.audio_engine import AudioEngine
from engine.transcription import LowMemoryError
from handlers.analysis_worker import is_technical_analysis_error


class TestS1BPerfFallbackAndExtremes(unittest.TestCase):
    def setUp(self):
        self.doc = osdoc.OSDoctor()
        self.engine = AudioEngine(self.doc, None)
        wcpp_backend.reset_vulkan_probe_cache()
        asr_v2.reset_onnxruntime_health_cache()

    def tearDown(self):
        wcpp_backend.reset_vulkan_probe_cache()
        asr_v2.reset_onnxruntime_health_cache()

    # ── 1. CPU topology without psutil + single-worker whisper-server threads ──

    def test_cpu_topology_linux_4c4t_without_psutil_gives_4_threads_for_wcpp(self):
        with tempfile.TemporaryDirectory() as sys_cpu:
            for idx in range(4):
                topo_dir = os.path.join(sys_cpu, f"cpu{idx}", "topology")
                os.makedirs(topo_dir, exist_ok=True)
                with open(os.path.join(topo_dir, "core_id"), "w", encoding="utf-8") as f:
                    f.write(str(idx))
                with open(os.path.join(topo_dir, "physical_package_id"), "w", encoding="utf-8") as f:
                    f.write("0")

            self.assertEqual(osdoc.OSDoctor._detect_physical_cores_linux(sys_cpu), 4)

            orig_import = builtins.__import__

            def _no_psutil(name, *args, **kwargs):
                if name == "psutil":
                    raise ImportError("psutil not installed")
                return orig_import(name, *args, **kwargs)

            with patch("builtins.__import__", side_effect=_no_psutil), \
                 patch.object(self.doc, "is_mac", False), \
                 patch.object(self.doc, "is_win", False), \
                 patch.object(self.doc, "is_linux", True), \
                 patch("multiprocessing.cpu_count", return_value=4), \
                 patch.object(osdoc.OSDoctor, "_detect_physical_cores_linux", return_value=4):
                topo = self.doc.get_cpu_topology()
                self.assertEqual(topo["physical_cores"], 4)
                self.assertEqual(topo["logical_cores"], 4)

                th_wcpp = self.doc.get_optimal_whisper_threading(device="cpu", single_worker=True)
                self.assertEqual(th_wcpp["workers"], 1)
                self.assertEqual(th_wcpp["cpu_threads"], 4)
                self.assertEqual(th_wcpp["env_threads"], "4")

                # Even if native probe returned 0 without psutil, fallback must NOT blindly halve 4 -> 2
                with patch.object(osdoc.OSDoctor, "_detect_physical_cores_linux", return_value=0):
                    topo_fb = self.doc.get_cpu_topology()
                    self.assertEqual(topo_fb["physical_cores"], 4)

    def test_run_whisper_passes_full_threads_to_wcpp_on_4c4t(self):
        captured = {}

        def _cap_script(**kwargs):
            captured.update(kwargs)
            return "print('ok')"

        with patch.object(self.doc, "get_cpu_topology", return_value={
            "logical_cores": 4, "physical_cores": 4, "p_cores": 4, "e_cores": 0,
            "is_apple_silicon": False, "is_rosetta": False, "chip_name": "Intel i5-6500",
        }), \
             patch.object(self.doc, "is_mac", False), \
             patch("engine.asr_v2.build_asr_v2_runner_script", side_effect=_cap_script), \
             patch("engine.transcription.subprocess.Popen") as mock_popen:
            proc = MagicMock()
            proc.stdout.readline.side_effect = ["Transcription Done.\n", ""]
            proc.returncode = 0
            proc.poll.return_value = 0
            mock_popen.return_value = proc
            self.engine.run_whisper(
                "/tmp/in.wav", "large-v3-turbo", "pl", True, "CPU", "int8",
                backend_override="wcpp_cpu",
            )
        self.assertEqual(captured["model_cpu_threads"], 4)
        self.assertEqual(captured["worker_cnt"], 1)

    # ── 2. -nlp flag & no double encoder in Auto mode ──────────────────────────

    def test_wcpp_server_uses_nlp_when_lang_known_and_auto_locks_lang(self):
        # Known language -> -l pl and -nlp on CLI + no_language_probabilities=true in request
        srv = wcpp_backend.WhisperCppServer(
            "whisper-server", "ggml-large-v3-turbo-q5_0.bin", use_gpu=False, threads=4, lang="polish"
        )
        captured_cmds = []
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        mock_proc.stdout = None
        with patch("subprocess.Popen", side_effect=lambda cmd, **kw: (captured_cmds.append(cmd), mock_proc)[1]), \
             patch("socket.create_connection", return_value=MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None)):
            srv.start()
            try:
                self.assertIn("-nlp", captured_cmds[0])
                self.assertIn("-l", captured_cmds[0])
                self.assertEqual(captured_cmds[0][captured_cmds[0].index("-l") + 1], "pl")

                sent_fields = []

                def _fake_post(url, fields, *args, **kwargs):
                    sent_fields.append(dict(fields))
                    return {"language": "polish", "segments": []}

                with patch("engine.wcpp_backend._multipart_post_json", side_effect=_fake_post):
                    srv.transcribe_chunk(np.zeros(1600, dtype=np.float32), 0.0, "pl", "")
                self.assertEqual(sent_fields[0]["language"], "pl")
                self.assertEqual(sent_fields[0]["no_language_probabilities"], "true")
            finally:
                srv.stop()

        # Auto mode -> no -nlp at server startup, and runner locks effective_lang after chunk 0
        srv_auto = wcpp_backend.WhisperCppServer(
            "whisper-server", "ggml-large-v3-turbo-q5_0.bin", use_gpu=False, threads=4, lang=None
        )
        self.assertFalse(srv_auto.no_language_probabilities)

        runner_src = asr_v2.build_asr_v2_runner_script(
            backend="wcpp_cpu",
            safe_audio_path="/tmp/in.wav",
            safe_json_path="/tmp/out.json",
            safe_models_dir="/tmp/models",
            safe_libs_dir="/tmp/libs",
            safe_bin_dir="/tmp/bin",
            src_dir="/tmp/src",
            install_dir="/tmp/inst",
            model_size="large-v3-turbo",
            lang=None,
            fw_device="cpu",
            compute_type="int8",
            initial_prompt_str="",
            hotwords_str="",
            optimal_cpu_threads=4,
            model_cpu_threads=4,
            worker_cnt=1,
            is_mac=False,
            cuda_preinit_code="",
            av_compat_code="",
            hf_win_snippet="",
        )
        self.assertIn("effective_lang", runner_src)
        self.assertIn("no_language_probabilities=bool(lang_arg)", runner_src)

    # ── 3. Legacy iGPU blacklist, cached probe, Vulkan/MLX->CPU retry, no nvidia-smi ──

    def test_legacy_igpu_blacklist_and_cached_probe(self):
        for bad in (
            "Intel(R) HD Graphics 530",
            "Intel(R) HD Graphics 400",
            "Intel(R) HD Graphics 630",
            "Intel(R) UHD Graphics 620",
            "Intel(R) Iris(R) Xe Graphics",
            "Intel(R) Arc(TM) Graphics",
            "AMD Radeon(TM) R5 Graphics",
            "AMD Radeon HD 7850 Series",
            "AMD Radeon Vega 8",
            "AMD Radeon RX Vega 11",
            "AMD Radeon 780M Graphics",
            "llvmpipe (LLVM 15.0.7, 256 bits)",
        ):
            self.assertTrue(wcpp_backend.is_legacy_vulkan_igpu(bad), f"Expected blacklisted: {bad}")

        for good in (
            "AMD Radeon RX 6700 XT",
            "AMD Radeon RX 6600",
            "Intel(R) Arc(TM) A770 Graphics",
            "Intel(R) Arc(TM) B580 Graphics",
            "AMD Radeon PRO W6800",
        ):
            self.assertFalse(wcpp_backend.is_legacy_vulkan_igpu(good), f"Unexpectedly blacklisted: {good}")

        # Intel HD 530 -> cached probe returns available=False -> resolve_transcription_backend prefers cpu_fw
        with tempfile.TemporaryDirectory() as bdir:
            srv_bin = os.path.join(bdir, "whisper-server.exe" if os.name == "nt" else "whisper-server")
            vk_lib = os.path.join(bdir, "ggml-vulkan.dll" if os.name == "nt" else "libggml-vulkan.so")
            open(srv_bin, "wb").close()
            open(vk_lib, "wb").close()

            with patch("engine.wcpp_backend.platform.system", return_value="Linux"), \
                 patch("engine.wcpp_backend.os.path.isfile", side_effect=lambda p: p in (srv_bin, vk_lib, "/usr/lib/x86_64-linux-gnu/libvulkan.so.1") or os.path.exists(p)), \
                 patch("engine.wcpp_backend.os.path.isdir", return_value=True), \
                 patch("engine.wcpp_backend.os.listdir", return_value=["intel_icd.x86_64.json"]), \
                 patch("engine.wcpp_backend._run_vulkan_ctypes_probe", return_value=(True, [(1, "Intel(R) HD Graphics 530", 0)], "ok")) as mock_probe:
                ok1 = wcpp_backend.has_vulkan_gpu_support(srv_bin)
                ok2 = wcpp_backend.has_vulkan_gpu_support(srv_bin)
                self.assertFalse(ok1)
                self.assertFalse(ok2)
                self.assertEqual(mock_probe.call_count, 1)  # Cached!

                with patch.object(self.doc, "is_mac", False), \
                     patch.object(self.doc, "has_nvidia_support", return_value=False), \
                     patch.object(self.engine, "_has_faster_whisper", return_value=True), \
                     patch("engine.wcpp_backend.find_whisper_server_binary", return_value=srv_bin):
                    self.assertEqual(self.engine.resolve_transcription_backend("Auto"), ("cpu_fw", "CPU"))
                with patch.object(self.doc, "is_mac", False), \
                     patch.object(self.doc, "has_nvidia_support", return_value=False), \
                     patch.object(self.engine, "_has_faster_whisper", return_value=False), \
                     patch("engine.wcpp_backend.find_whisper_server_binary", return_value=srv_bin):
                    self.assertEqual(self.engine.resolve_transcription_backend("Auto"), ("wcpp_cpu", "CPU"))

    def test_igpu_disables_async_align_pool_and_mid_inference_fallback_keeps_use_dtw(self):
        # Integrated Vulkan GPU (is_dedicated_gpu=False) must NOT create ThreadPoolExecutor
        igpu_script = asr_v2.build_asr_v2_runner_script(
            backend="wcpp_vulkan",
            safe_audio_path="/tmp/in.wav",
            safe_json_path="/tmp/out.json",
            safe_models_dir="/tmp/models",
            safe_libs_dir="/tmp/libs",
            safe_bin_dir="/tmp/bin",
            src_dir="/tmp/src",
            install_dir="/tmp/inst",
            model_size="large-v3",
            lang="en",
            fw_device="cpu",
            compute_type="int8",
            initial_prompt_str="",
            hotwords_str="",
            optimal_cpu_threads=4,
            model_cpu_threads=4,
            worker_cnt=1,
            is_mac=False,
            cuda_preinit_code="",
            av_compat_code="",
            hf_win_snippet="",
            is_dedicated_gpu=False,
        )
        self.assertIn("use_async_align = False", igpu_script)
        # Mid-inference Vulkan -> CPU fallback must forward use_dtw=use_dtw_flag
        self.assertIn("use_dtw=use_dtw_flag", igpu_script)
        self.assertNotIn("use_dtw=False", igpu_script)

        # Dedicated GPU enables async ONNX pool
        dgpu_script = asr_v2.build_asr_v2_runner_script(
            backend="wcpp_vulkan",
            safe_audio_path="/tmp/in.wav",
            safe_json_path="/tmp/out.json",
            safe_models_dir="/tmp/models",
            safe_libs_dir="/tmp/libs",
            safe_bin_dir="/tmp/bin",
            src_dir="/tmp/src",
            install_dir="/tmp/inst",
            model_size="large-v3",
            lang="en",
            fw_device="cpu",
            compute_type="int8",
            initial_prompt_str="",
            hotwords_str="",
            optimal_cpu_threads=4,
            model_cpu_threads=4,
            worker_cnt=1,
            is_mac=False,
            cuda_preinit_code="",
            av_compat_code="",
            hf_win_snippet="",
            is_dedicated_gpu=True,
        )
        self.assertIn("use_async_align = True", dgpu_script)

    def test_runner_retry_wcpp_vulkan_and_mlx_to_cpu_fallback(self):
        # S2B: prefers cpu_fw when faster-whisper is installed; falls back to wcpp_cpu when missing
        for gpu_backend in ("wcpp_vulkan", "mlx"):
            calls = []
            orig_run = self.engine.run_whisper

            def _fake_run(*args, **kwargs):
                calls.append(kwargs.get("backend_override"))
                if kwargs.get("backend_override") == "cpu_fw":
                    return "/tmp/recovered_cpu_fw.json"
                return orig_run(*args, **kwargs)

            proc = MagicMock()
            proc.stdout.readline.side_effect = [""]
            proc.returncode = 1
            proc.poll.return_value = 1

            with patch("engine.transcription.subprocess.Popen", return_value=proc), \
                 patch.object(self.engine, "_has_faster_whisper", return_value=True), \
                 patch.object(self.engine, "_get_available_ram_gb", return_value=8.0), \
                 patch.object(self.engine, "check_model_exists", return_value=True), \
                 patch.object(self.engine, "run_whisper", side_effect=_fake_run):
                res = self.engine.run_whisper(
                    "/tmp/in.wav", "large-v3", "en", True, "GPU", "int8",
                    backend_override=gpu_backend,
                )
            self.assertEqual(res, "/tmp/recovered_cpu_fw.json")
            self.assertEqual(calls, [gpu_backend, "cpu_fw"])

    def test_no_nvidia_smi_when_backend_is_wcpp_vulkan(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = os.path.join(tmpdir, "dummy.wav")
            with open(wav_path, "wb") as wf:
                wf.write(b"RIFF" + b"\x00" * 64)
            json_out = os.path.join(tmpdir, "out.json")
            with open(json_out, "w", encoding="utf-8") as jf:
                json.dump({"segments": [], "language": "en", "asr_version": 2}, jf)

            def _fake_extract(_clips, out_wav, callback_status=None):
                with open(out_wav, "wb") as ow:
                    ow.write(b"RIFF" + b"\x00" * 64)
                return True

            with patch.object(self.engine, "resolve_transcription_backend", return_value=("wcpp_vulkan", "GPU")), \
                 patch.object(self.engine, "_get_optimal_compute_type", side_effect=AssertionError("Must NOT call nvidia-smi for wcpp_vulkan")), \
                 patch.object(self.engine, "_get_system_ram_gb", return_value=16.0), \
                 patch.object(self.engine, "_get_available_ram_gb", return_value=8.0), \
                 patch.object(self.engine, "probe_media_files", return_value=[{"path": wav_path, "fps": 24.0}]), \
                 patch.object(self.engine, "extract_and_concat_source_audio", side_effect=_fake_extract), \
                 patch.object(self.engine, "normalize_audio", return_value=wav_path), \
                 patch.object(self.engine, "check_model_exists", return_value=True), \
                 patch("engine.asr_v2.ensure_silero_vad_onnx", return_value=None), \
                 patch("engine.asr_v2.is_aligner_cached", return_value=True), \
                 patch.object(self.engine, "detect_silence", return_value=[]), \
                 patch.object(self.engine, "_get_audio_duration", return_value=5.0), \
                 patch.object(self.engine, "_compute_sound_islands", return_value=[]), \
                 patch.object(self.engine, "run_whisper", return_value=json_out):
                res = self.engine.run_analysis_pipeline({
                    "source_file": wav_path,
                    "lang": "en",
                    "model": "large-v3",
                    "device": "Auto",
                })
            self.assertEqual(res, ([], []))

    # ── 4. Decision 1A model policy & low free RAM guard ──────────────────────

    def test_decision_1a_model_policy_and_low_ram_guard(self):
        # S2B updated Decision 1A: large-v3 is default across EVERY backend and RAM tier
        self.assertEqual(select_recommended_whisper_model("cuda_fw", total_ram_gb=16.0), "large-v3")
        self.assertEqual(select_recommended_whisper_model("mlx", total_ram_gb=16.0), "large-v3")
        self.assertEqual(select_recommended_whisper_model("wcpp_vulkan", total_ram_gb=16.0, is_legacy_igpu=False), "large-v3")
        self.assertEqual(select_recommended_whisper_model("wcpp_cpu", total_ram_gb=32.0), "large-v3")
        self.assertEqual(select_recommended_whisper_model("cpu_fw", total_ram_gb=32.0), "large-v3")
        self.assertEqual(select_recommended_whisper_model("wcpp_vulkan", total_ram_gb=16.0, is_legacy_igpu=True), "large-v3")
        self.assertEqual(select_recommended_whisper_model("cuda_fw", total_ram_gb=8.0), "large-v3")
        self.assertEqual(select_recommended_whisper_model("mlx", total_ram_gb=8.0), "large-v3")

        # Pipeline honors model_manually_selected=False on cpu_fw -> large-v3,
        # and raises LowMemoryError on critically low free RAM (< 2.2 GB on cpu_fw / < 3.5 GB on wcpp_cpu)
        seen_models = []
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = os.path.join(tmpdir, "dummy.wav")
            with open(wav_path, "wb") as wf:
                wf.write(b"RIFF" + b"\x00" * 64)
            json_out = os.path.join(tmpdir, "out.json")
            with open(json_out, "w", encoding="utf-8") as jf:
                json.dump({"segments": [], "language": "en", "asr_version": 2}, jf)

            def _fake_extract(_clips, out_wav, callback_status=None):
                with open(out_wav, "wb") as ow:
                    ow.write(b"RIFF" + b"\x00" * 64)
                return True

            with patch.object(self.engine, "resolve_transcription_backend", return_value=("cpu_fw", "CPU")), \
                 patch.object(self.engine, "_get_system_ram_gb", return_value=16.0), \
                 patch.object(self.engine, "_get_available_ram_gb", return_value=6.0), \
                 patch.object(self.engine, "probe_media_files", return_value=[{"path": wav_path, "fps": 24.0}]), \
                 patch.object(self.engine, "extract_and_concat_source_audio", side_effect=_fake_extract), \
                 patch.object(self.engine, "normalize_audio", return_value=wav_path), \
                 patch.object(self.engine, "check_model_exists", side_effect=lambda m, *a, **kw: (seen_models.append(m), True)[1]), \
                 patch("engine.asr_v2.ensure_silero_vad_onnx", return_value=None), \
                 patch("engine.asr_v2.is_aligner_cached", return_value=True), \
                 patch.object(self.engine, "detect_silence", return_value=[]), \
                 patch.object(self.engine, "_get_audio_duration", return_value=5.0), \
                 patch.object(self.engine, "_compute_sound_islands", return_value=[]), \
                 patch.object(self.engine, "run_whisper", return_value=json_out):
                self.engine.run_analysis_pipeline({
                    "source_file": wav_path,
                    "lang": "en",
                    "model": "large-v3",
                    "model_manually_selected": False,
                    "device": "Auto",
                })
            self.assertEqual(seen_models, ["large-v3"])

            # Low free RAM -> LowMemoryError (non-technical, user-readable)
            with patch.object(self.engine, "resolve_transcription_backend", return_value=("wcpp_cpu", "CPU")), \
                 patch.object(self.engine, "_get_system_ram_gb", return_value=8.0), \
                 patch.object(self.engine, "_get_available_ram_gb", return_value=0.7):
                with self.assertRaises(LowMemoryError) as ctx:
                    self.engine.run_analysis_pipeline({
                        "source_file": wav_path,
                        "lang": "en",
                        "model": "large-v3",
                        "model_manually_selected": False,
                        "device": "Auto",
                    })
                self.assertIn("0.7", str(ctx.exception))
                self.assertFalse(is_technical_analysis_error(ctx.exception, str(ctx.exception)))

    # ── 5. 100% silence, batched Silero VAD, and O(N) streaming chunker ───────

    def test_100_percent_silence_returns_empty_chunks_without_single_hour_chunk(self):
        sr = 16000
        # 1 hour of digital silence (simulated cleanly without allocating 1GB if using light array: 600s = 10 min)
        silent_10m = np.zeros(600 * sr, dtype=np.float32)
        with patch("engine.asr_v2.ensure_silero_vad_onnx", return_value=None):
            chunks, islands = asr_v2.build_silero_vad_chunks(silent_10m, sr=sr, models_dir="")
        self.assertEqual(chunks, [])
        self.assertEqual(islands, [])

        # Also when Silero VAD runs cleanly and detects 0 speech -> returns [], []
        fake_vad = MagicMock()
        fake_vad.speech_probs.return_value = np.zeros(1000, dtype=np.float32)
        with patch("engine.asr_v2.ensure_silero_vad_onnx", return_value="/tmp/fake_silero.onnx"), \
             patch("engine.asr_v2.probe_onnxruntime_health", return_value=(True, "ORT_OK")), \
             patch("engine.asr_v2.SileroVadOnnx", return_value=fake_vad):
            chunks2, islands2 = asr_v2.build_silero_vad_chunks(silent_10m, sr=sr, models_dir="")
        self.assertEqual(chunks2, [])
        self.assertEqual(islands2, [])

    def test_silero_vad_speech_probs_processes_in_bounded_batches(self):
        vad = asr_v2.SileroVadOnnx.__new__(asr_v2.SileroVadOnnx)
        seen_batch_shapes = []
        seen_inputs = []

        class _FakeSess:
            def run(self, _out, feed):
                inp = feed["input"]
                seen_batch_shapes.append(inp.shape)
                seen_inputs.append(inp.copy())
                probs = np.mean(np.abs(inp[:, 64:]), axis=1, keepdims=True).astype(np.float32)
                return probs, feed["h"], feed["c"]

        vad.sess = _FakeSess()

        # 12000 frames (~6.1M samples, non-multiple of 512) with batch_sz=4096 -> 3 bounded batches
        rng = np.random.default_rng(42)
        audio = rng.normal(0.0, 0.1, size=(12000 * 512 + 123,)).astype(np.float32)
        out = vad.speech_probs(audio, batch_sz=4096)

        self.assertEqual(len(out), 12001)
        self.assertEqual(seen_batch_shapes, [(4096, 576), (4096, 576), (3809, 576)])
        # Verify cross-batch context continuity: batch[1][0, :64] == batch[0][-1, -64:]
        np.testing.assert_allclose(seen_inputs[1][0, :64], seen_inputs[0][-1, -64:])
        np.testing.assert_allclose(seen_inputs[2][0, :64], seen_inputs[1][-1, -64:])

    def test_incremental_streaming_chunker_is_linear_not_quadratic(self):
        prefs = {"chunk_max_words": 10, "chunk_lookahead": 2, "chunk_min_words": 5}
        fillers = ["um", "uh"]
        all_raw = []
        for i in range(600):
            txt = f" word{i}." if (i % 7 == 6) else (" um" if i % 19 == 0 else f" word{i}")
            all_raw.append({"word": txt, "start": i * 0.2, "end": i * 0.2 + 0.18})

        # Full baseline
        expected = self.engine._chunk_raw_words(all_raw, fillers, prefs, quick=False, safe_sanitizer=True)

        # Incremental 10-word chunks
        committed = []
        tail_raw = []
        max_buf_seen = 0
        for s in range(0, len(all_raw), 10):
            batch = all_raw[s : s + 10]
            buf = tail_raw + batch
            max_buf_seen = max(max_buf_seen, len(buf))
            c_part, t_objs, tail_raw = self.engine._chunk_raw_words_incremental(
                buf, fillers, prefs, start_word_id=len(committed), safe_sanitizer=True
            )
            committed.extend(c_part)
        final_inc = committed + t_objs

        # Buffer per chunk stays bounded (< 35 words) instead of growing to 600 (O(N^2))
        self.assertLess(max_buf_seen, 35)
        self.assertEqual(len(final_inc), len(expected))
        self.assertEqual([w["text"] for w in final_inc], [w["text"] for w in expected])
        self.assertEqual([w["id"] for w in final_inc], [w["id"] for w in expected])
        self.assertEqual([w["is_segment_start"] for w in final_inc], [w["is_segment_start"] for w in expected])

    def test_win32_physical_core_detection_and_settings_dialog_1a_display(self):
        # 1. Win32 GetLogicalProcessorInformationEx buffer parsing (4 physical cores)
        import ctypes
        from ctypes import wintypes

        # Build a synthetic buffer of 4 RelationProcessorCore (rel=0, size=48) records
        raw_rec = bytearray()
        for _ in range(4):
            raw_rec.extend((0).to_bytes(4, "little"))   # Relationship = 0
            raw_rec.extend((48).to_bytes(4, "little"))  # Size = 48
            raw_rec.extend(b"\x00" * 40)

        def _fake_glpi(rel, buf_ptr, len_ptr):
            sz_obj = ctypes.cast(len_ptr, ctypes.POINTER(wintypes.DWORD))
            if buf_ptr is None:
                sz_obj[0] = len(raw_rec)
                return 0
            ctypes.memmove(buf_ptr, bytes(raw_rec), len(raw_rec))
            sz_obj[0] = len(raw_rec)
            return 1

        fake_k32 = MagicMock()
        fake_k32.GetLogicalProcessorInformationEx.side_effect = _fake_glpi
        fake_windll = MagicMock()
        fake_windll.kernel32 = fake_k32
        with patch.object(ctypes, "windll", fake_windll, create=True):
            self.assertEqual(osdoc.OSDoctor._detect_physical_cores_win32(), 4)

        # 2. SettingsDialog shows hardware-recommended model when model_manually_selected=False
        from PySide6.QtWidgets import QApplication
        import config
        from gui.dialogs.settings_dialog import SettingsDialog

        app = QApplication.instance() or QApplication([])
        mock_eng = MagicMock()
        mock_eng.get_recommended_whisper_model.return_value = "large-v3-turbo"
        mock_eng.load_preferences.return_value = dict(
            config.DEFAULT_SETTINGS, gui_lang="en", model="large-v3", model_manually_selected=False,
            auto_check_updates=False,
        )
        dlg = SettingsDialog(mock_eng)
        try:
            dlg._ensure_page_built(SettingsDialog.TAB_AI_ENGINE)
            self.assertEqual(dlg.dropdown_model.property("model_key"), "large-v3-turbo")
            self.assertFalse(dlg._model_manually_selected)
            self.assertFalse(dlg.has_unsaved_changes())
        finally:
            dlg.close()
            QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
