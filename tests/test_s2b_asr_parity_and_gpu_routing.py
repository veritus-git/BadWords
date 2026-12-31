#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Stabilization Session S2B:
1. Unified GPU/iGPU + >= 6 GB VRAM classification across wcpp_backend, setup.py, self_heal, updater
   (name traps: RX Vega 10/11, Radeon 780M, Intel(R) Arc(TM) Graphics Core Ultra iGPU, 4 GB cards,
   unknown VRAM -> StandardCpu; RX 6600 8GB, RX 6700 XT 12GB, Arc A770 16GB -> VulkanGpu;
   Linux vulkaninfo --summary + memoryHeaps parsing; 4-tier updater/self_heal with zero nvidia-*)
2. Backend routing (`cpu_fw` preferred on CPU/iGPU/manual CPU, `wcpp_cpu` only emergency fallback),
   single-worker `cpu_fw` threading across 4c/4t, 6c/12t, 8c/16t + Intel Mac,
   and lazy `wcpp_vulkan` -> `cpu_fw` fallback (RAM check + localized status + offline `wcpp_cpu` fallback)
3. whisper.cpp FP16/q8_0 model map (zero q5_0/q5_1), 1:1 parity decoding flags (-nf, -nth 0.70,
   -lpt -0.85, -et 2.60), and cached `--help` probe for `-nfa` (GPU only) / `-sow`
4. Decision 1A default `large-v3` everywhere + per-backend `LowMemoryError` thresholds
   (1.2 GB GPU, 2.2 GB cpu_fw, 3.5 GB wcpp_cpu; LowMemoryError on cpu_fw never falls back to wcpp_cpu)
5. ONNX aligner `intra_op_num_threads` based on physical CPU cores + tempo-calibrated `LoopGuard`
   (5x rapid robotic loop <= 0.45 s/tok caught, slow 5x human retake with 1.5s pauses preserved,
   2x-4x retakes always preserved, >= 6x unconditional)
6. CPU-only warning banner in Settings -> AI Engine (SVG icon, zero emojis, ASCII `-`, visible on
   CPU/Auto-CPU and hidden on GPU) + 11-language i18n parity + PNG screenshots in tests/artifacts/
"""

import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import config
import osdoc
from config.settings_defaults import select_recommended_whisper_model
from engine import asr_v2, wcpp_backend
from engine.audio_engine import AudioEngine
from engine.transcription import LowMemoryError, get_min_free_ram_gb_for_model
from startup import self_heal


def _load_module_from_path(mod_name: str, path: str):
    spec = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestS2BAsrParityAndGpuRouting(unittest.TestCase):
    def setUp(self):
        self.doc = osdoc.OSDoctor()
        self.engine = AudioEngine(self.doc, None)
        wcpp_backend.reset_vulkan_probe_cache()
        wcpp_backend.reset_whisper_server_flags_cache()
        asr_v2.reset_onnxruntime_health_cache()

    def tearDown(self):
        wcpp_backend.reset_vulkan_probe_cache()
        wcpp_backend.reset_whisper_server_flags_cache()
        asr_v2.reset_onnxruntime_health_cache()

    # ── 1. Unified GPU / iGPU / VRAM >= 6 GB classification ──────────────────

    def test_01_shared_gpu_classification_table_and_vram_gate(self):
        gb = 1024 ** 3
        setup_mod = _load_module_from_path("bw_setup_s2b", os.path.join(ROOT_DIR, "setupfiles", "setup.py"))

        cases = [
            # (device_type, adapter_name, vram_bytes, expected_eligible)
            (1, "AMD Radeon RX Vega 11", 8 * gb, False),
            (None, "AMD Radeon RX Vega 11", 8 * gb, False),
            (None, "AMD Radeon RX Vega 10", 8 * gb, False),
            (None, "AMD Radeon Vega 8", 8 * gb, False),
            (None, "AMD Radeon(TM) Graphics", 8 * gb, False),
            (1, "AMD Radeon 780M Graphics", 8 * gb, False),
            (None, "AMD Radeon 780M", 8 * gb, False),
            (None, "AMD Radeon 890M", 8 * gb, False),
            (None, "Intel(R) Arc(TM) Graphics", 8 * gb, False),
            (None, "Intel(R) Iris(R) Xe Graphics", 8 * gb, False),
            (None, "Intel(R) HD Graphics 530", 8 * gb, False),
            (None, "Intel(R) UHD Graphics 630", 8 * gb, False),
            (None, "AMD Radeon HD 6850", 8 * gb, False),
            (None, "AMD Radeon R7 260X", 8 * gb, False),
            (4, "llvmpipe (LLVM 15.0.7, 256 bits)", 16 * gb, False),
            (None, "Microsoft Basic Render Driver", 16 * gb, False),
            # 4 GB discrete cards & unknown VRAM -> StandardCpu (False)
            (2, "AMD Radeon RX 6500 XT", 4 * gb, False),
            (2, "AMD Radeon RX 6400", 4 * gb, False),
            (2, "AMD Radeon RX 570", 4 * gb, False),
            (2, "Intel(R) Arc(TM) A310 Graphics", 4 * gb, False),
            (2, "AMD Radeon RX 6700 XT", None, False),
            (2, "AMD Radeon RX 6700 XT", 0, False),
            # Modern discrete GPUs with >= 6 GB VRAM -> VulkanGpu (True)
            (2, "AMD Radeon RX 6600", 8 * gb, True),
            (None, "AMD Radeon RX 6600", 8 * gb, True),
            (2, "AMD Radeon RX 6700 XT", 12 * gb, True),
            (None, "AMD Radeon RX 6700 XT", 12 * gb, True),
            (2, "Intel(R) Arc(TM) A770 Graphics", 16 * gb, True),
            (None, "Intel(R) Arc(TM) A770 Graphics", 16 * gb, True),
            (2, "Intel(R) Arc(TM) B580 Graphics", 12 * gb, True),
            (None, "AMD Radeon PRO W6800", 32 * gb, True),
        ]
        for dt, name, vram, expected in cases:
            got_wcpp = wcpp_backend.is_eligible_vulkan_gpu(dt, name, vram)
            got_setup = setup_mod._is_eligible_vulkan_gpu_cli(dt, name, vram)
            self.assertEqual(got_wcpp, expected, f"wcpp mismatch for ({dt}, {name!r}, {vram})")
            self.assertEqual(got_setup, expected, f"setup.py mismatch for ({dt}, {name!r}, {vram})")

    def test_02_linux_vulkaninfo_parsing_and_probe_vram_gate(self):
        gb = 1024 ** 3
        summary = (
            "GPU0:\n"
            "    deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU\n"
            "    deviceName = AMD Radeon(TM) Graphics (RADV RENOIR)\n"
            "GPU1:\n"
            "    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n"
            "    deviceName = AMD Radeon RX 6700 XT (RADV NAVI22)\n"
        )
        full = (
            "GPU0:\n"
            "    memoryHeaps[0]:\n"
            f"        size = {4 * gb} (0x100000000) (4.00 GiB)\n"
            "        flags: count = 1\n"
            "            MEMORY_HEAP_DEVICE_LOCAL_BIT\n"
            "GPU1:\n"
            "    memoryHeaps[0]:\n"
            f"        size = {12 * gb} (0x300000000) (12.00 GiB)\n"
            "        flags: count = 1\n"
            "            MEMORY_HEAP_DEVICE_LOCAL_BIT\n"
        )
        parsed = wcpp_backend.parse_vulkaninfo_summary(summary)
        vrams = wcpp_backend.parse_vulkaninfo_vram_bytes(full)
        self.assertEqual(parsed, [(1, "AMD Radeon(TM) Graphics (RADV RENOIR)"), (2, "AMD Radeon RX 6700 XT (RADV NAVI22)")])
        self.assertEqual(vrams, [4 * gb, 12 * gb])
        self.assertFalse(wcpp_backend.is_eligible_vulkan_gpu(parsed[0][0], parsed[0][1], vrams[0]))
        self.assertTrue(wcpp_backend.is_eligible_vulkan_gpu(parsed[1][0], parsed[1][1], vrams[1]))

        # Probe rejects discrete 4 GB card and accepts discrete 12 GB card
        with patch("engine.wcpp_backend.platform.system", return_value="Linux"), \
             patch("engine.wcpp_backend.os.path.isfile", return_value=True), \
             patch("engine.wcpp_backend.os.path.isdir", return_value=True), \
             patch("engine.wcpp_backend.os.listdir", return_value=["radeon_icd.x86_64.json"]):
            wcpp_backend.reset_vulkan_probe_cache()
            with patch("engine.wcpp_backend._run_vulkan_ctypes_probe", return_value=(True, [(2, "AMD Radeon RX 6500 XT", 4 * gb)], "ok")):
                info_4g = wcpp_backend.probe_vulkan_gpu_info(force=True)
                self.assertFalse(info_4g["available"])
                self.assertTrue(info_4g["is_legacy_igpu"])

            wcpp_backend.reset_vulkan_probe_cache()
            with patch("engine.wcpp_backend._run_vulkan_ctypes_probe", return_value=(True, [(2, "AMD Radeon RX 6700 XT", 12 * gb)], "ok")):
                info_12g = wcpp_backend.probe_vulkan_gpu_info(force=True)
                self.assertTrue(info_12g["available"])
                self.assertFalse(info_12g["is_igpu"])
                self.assertEqual(info_12g["vram_bytes"], 12 * gb)

    def test_03_self_heal_4tier_beta_upgrade_installs_fw_without_cuda_or_wcpp(self):
        # 4.2.0-beta tester on StandardCpu (Radeon Vega 8): old whisper-server exists on disk,
        # faster_whisper + av are missing -> self_heal MUST offer to install faster-whisper + av<19
        # WITHOUT nvidia-cublas/cudnn and WITHOUT downloading whisper-server!
        prompts = []

        def _fake_find_spec(name):
            if name in ("faster_whisper", "av"):
                return None
            return MagicMock()

        with patch.dict(os.environ, {"BADWORDS_FORCE_INSTALLED": "1", "BADWORDS_DEV": ""}, clear=False):
            os.environ.pop("_BW_AUTO_HEAL_ATTEMPTED", None)
            with patch.object(self_heal, "_is_apple_silicon", return_value=False), \
                 patch.object(self_heal, "missing_packages", side_effect=[[], []]), \
                 patch.object(self_heal, "_find_whisper_server", return_value="/opt/bw/bin/whisper_cpp/whisper-server"), \
                 patch.object(self_heal, "_has_vulkan_adapter", return_value=False), \
                 patch.object(self_heal, "nvidia_driver_major", return_value=None), \
                 patch("importlib.util.find_spec", side_effect=_fake_find_spec), \
                 patch.object(self_heal, "ask_choice", side_effect=lambda title, prompt, *a, **kw: (prompts.append(prompt), 1)[1]):
                self_heal.ensure_components(SRC_DIR)

        self.assertEqual(len(prompts), 1)
        self.assertIn("faster-whisper", prompts[0])
        self.assertIn("av<19", prompts[0])
        self.assertNotIn("NVIDIA CUDA", prompts[0])
        self.assertNotIn("whisper-server", prompts[0])

        # Verify build_repair_command never adds nvidia-* when driver_major is None
        cmd_cpu = self_heal.build_repair_command("/opt/bw/venv/bin/python", ["faster_whisper", "av"], driver_major=None)
        self.assertIn("faster-whisper", cmd_cpu)
        self.assertIn("av<19", cmd_cpu)
        self.assertFalse(any("nvidia" in arg or "torch" in arg for arg in cmd_cpu))

        # Verify size estimate for lightweight CPU stack + optional 3.1 GB model hint
        self.assertEqual(self_heal.estimate_repair_download_size(["faster_whisper", "av"]), "~60 MB")
        self.assertIn("3.1 GB", self_heal.estimate_repair_download_size(["faster_whisper", "av"], include_model_gb=3.1))

    # ── 2. Single-worker cpu_fw threading & lazy fallback ────────────────────

    def test_04_cpu_fw_single_worker_threading_4c_6c_8c_and_intel_mac(self):
        for phys, logical, expected_threads in [
            (4, 4, 3),    # i5-6500 (4c/4t) -> 1 worker x 3 threads (1 core free for GUI/Resolve)
            (6, 12, 5),   # 6c/12t -> 1 worker x 5 threads
            (8, 16, 7),   # 8c/16t -> 1 worker x 7 threads
            (2, 4, 2),    # 2c/4t (< 4 cores) -> 1 worker x 2 threads
        ]:
            topo = {
                "logical_cores": logical,
                "physical_cores": phys,
                "p_cores": phys,
                "e_cores": 0,
                "is_apple_silicon": False,
                "is_rosetta": False,
                "chip_name": f"TestCPU-{phys}c/{logical}t",
            }
            for is_mac in (False, True):
                with patch.object(self.doc, "is_mac", is_mac), \
                     patch.object(self.doc, "get_cpu_topology", return_value=topo):
                    info = self.doc.get_optimal_whisper_threading(device="cpu", backend="cpu_fw")
                    self.assertEqual(info["workers"], 1, f"workers failed for {phys}c is_mac={is_mac}")
                    self.assertEqual(info["cpu_threads"], expected_threads, f"threads failed for {phys}c is_mac={is_mac}")
                    self.assertEqual(info["env_threads"], str(expected_threads))

    def test_05_lazy_vulkan_to_cpu_fw_fallback_and_offline_wcpp_cpu_safety(self):
        # Case A: wcpp_vulkan fails -> cpu_fw model missing -> lazy download runs with localized status -> succeeds on cpu_fw
        statuses = []
        dl_calls = []
        run_calls = []
        orig_run = self.engine.run_whisper

        def _fake_run(*args, **kwargs):
            run_calls.append(kwargs.get("backend_override"))
            if kwargs.get("backend_override") == "cpu_fw":
                return "/tmp/ok_cpu_fw.json"
            return orig_run(*args, **kwargs)

        def _fake_dl(model_name, **kwargs):
            dl_calls.append((model_name, kwargs.get("backend"), kwargs.get("status_text")))
            return True

        proc_fail = MagicMock()
        proc_fail.stdout.readline.side_effect = [""]
        proc_fail.returncode = 1
        proc_fail.poll.return_value = 1

        with patch("engine.transcription.subprocess.Popen", return_value=proc_fail), \
             patch.object(self.engine, "_has_faster_whisper", return_value=True), \
             patch.object(self.engine, "_get_available_ram_gb", return_value=6.0), \
             patch.object(self.engine, "check_model_exists", return_value=False), \
             patch.object(self.engine, "download_whisper_model_interactive", side_effect=_fake_dl), \
             patch.object(self.engine, "run_whisper", side_effect=_fake_run):
            res = self.engine.run_whisper(
                "/tmp/in.wav", "large-v3", "pl", True, "GPU", "int8",
                backend_override="wcpp_vulkan",
                status_callback=statuses.append,
            )

        self.assertEqual(res, "/tmp/ok_cpu_fw.json")
        self.assertEqual(run_calls, ["wcpp_vulkan", "cpu_fw"])
        self.assertEqual(len(dl_calls), 1)
        self.assertEqual(dl_calls[0][1], "cpu_fw")
        self.assertTrue(statuses and len(statuses[0]) > 5)

        # Case B: Offline fallback (lazy cpu_fw download fails) -> cached GGML + >= 3.5 GB RAM -> safe wcpp_cpu fallback
        run_calls_b = []

        def _fake_run_b(*args, **kwargs):
            run_calls_b.append(kwargs.get("backend_override"))
            if kwargs.get("backend_override") == "wcpp_cpu":
                return "/tmp/ok_wcpp_cpu_offline.json"
            return orig_run(*args, **kwargs)

        def _fake_exists(model_name, use_mlx=False, backend=None):
            return backend == "wcpp_cpu"

        with patch("engine.transcription.subprocess.Popen", return_value=proc_fail), \
             patch("engine.wcpp_backend.find_whisper_server_binary", return_value="/bin/whisper-server"), \
             patch.object(self.engine, "_has_faster_whisper", return_value=True), \
             patch.object(self.engine, "_get_available_ram_gb", return_value=4.5), \
             patch.object(self.engine, "check_model_exists", side_effect=_fake_exists), \
             patch.object(self.engine, "download_whisper_model_interactive", return_value=False), \
             patch.object(self.engine, "run_whisper", side_effect=_fake_run_b):
            res_b = self.engine.run_whisper(
                "/tmp/in.wav", "large-v3", "pl", True, "GPU", "int8",
                backend_override="wcpp_vulkan",
            )
        self.assertEqual(res_b, "/tmp/ok_wcpp_cpu_offline.json")
        self.assertEqual(run_calls_b, ["wcpp_vulkan", "wcpp_cpu"])

        # Case C: Low free RAM (1.7 GB < 2.2 GB on cpu_fw) -> raises LowMemoryError, NEVER falls back to heavier wcpp_cpu!
        with patch("engine.transcription.subprocess.Popen", return_value=proc_fail), \
             patch("engine.wcpp_backend.find_whisper_server_binary", return_value="/bin/whisper-server"), \
             patch.object(self.engine, "_has_faster_whisper", return_value=True), \
             patch.object(self.engine, "_get_available_ram_gb", return_value=1.7):
            with self.assertRaises(LowMemoryError):
                self.engine.run_whisper(
                    "/tmp/in.wav", "large-v3", "pl", True, "GPU", "int8",
                    backend_override="wcpp_vulkan",
                )

    # ── 3. whisper.cpp FP16/q8_0 models, parity flags & --help probe ─────────

    def test_06_wcpp_models_no_q5_and_help_probe_nfa_sow_with_parity_flags(self):
        # Verify verified HF file table (no q5_0/q5_1 anywhere)
        self.assertEqual(wcpp_backend.get_wcpp_model_filename("large-v3"), "ggml-large-v3.bin")
        self.assertEqual(wcpp_backend.get_wcpp_model_filename("large"), "ggml-large-v3.bin")
        self.assertEqual(wcpp_backend.get_wcpp_model_filename("large-v3-turbo"), "ggml-large-v3-turbo-q8_0.bin")
        self.assertEqual(wcpp_backend.get_wcpp_model_filename("medium"), "ggml-medium-q8_0.bin")
        self.assertEqual(wcpp_backend.get_wcpp_model_filename("small"), "ggml-small-q8_0.bin")
        self.assertEqual(wcpp_backend.get_wcpp_model_filename("base"), "ggml-base-q8_0.bin")
        self.assertEqual(wcpp_backend.get_wcpp_model_filename("tiny"), "ggml-tiny-q8_0.bin")
        for fn in wcpp_backend.WCPP_MODEL_FILES.values():
            self.assertNotIn("q5_0", fn)
            self.assertNotIn("q5_1", fn)
            self.assertNotEqual(fn, "ggml-large-v3-q8_0.bin")

        # Real executable probe test: binary supporting ONLY -nfa (not -sow)
        with tempfile.TemporaryDirectory() as tmpdir:
            if os.name == "nt":
                fake_bin_nfa_only = os.path.join(tmpdir, "fake_wcpp_nfa_only.cmd")
                with open(fake_bin_nfa_only, "w", encoding="utf-8", newline="\r\n") as f:
                    f.write("@echo off\necho   -nfa, --no-flash-attn  disable flash attention\n")
            else:
                fake_bin_nfa_only = os.path.join(tmpdir, "fake_wcpp_nfa_only")
                with open(fake_bin_nfa_only, "w", encoding="utf-8") as f:
                    f.write("#!/bin/sh\necho '  -nfa, --no-flash-attn  disable flash attention'\n")
                os.chmod(fake_bin_nfa_only, 0o755)

            flags = wcpp_backend.probe_whisper_server_flags(fake_bin_nfa_only)
            self.assertIn("-nfa", flags)
            self.assertNotIn("-sow", flags)

            # GPU server adds -nfa, skips unsupported -sow, keeps ALL 1:1 parity flags!
            srv_gpu = wcpp_backend.WhisperCppServer(
                fake_bin_nfa_only, os.path.join(tmpdir, "ggml-large-v3.bin"), use_gpu=True, threads=4, lang="pl"
            )
            captured_cmds = []
            mock_proc = MagicMock()
            mock_proc.poll.return_value = None
            mock_proc.stdout = None
            with patch("subprocess.Popen", side_effect=lambda cmd, **kw: (captured_cmds.append(cmd), mock_proc)[1]), \
                 patch("socket.create_connection", return_value=MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None)):
                srv_gpu.start()
                srv_gpu.stop()

            cmd_gpu = captured_cmds[0]
            for parity_flag in ("-bs", "1", "-bo", "-nf", "-nth", "0.70", "-lpt", "-0.85", "-et", "2.60", "-nfa"):
                self.assertIn(parity_flag, cmd_gpu)
            self.assertNotIn("-sow", cmd_gpu)
            self.assertNotIn("-ng", cmd_gpu)

            # CPU server (use_gpu=False) must NOT pass -nfa, must pass -ng
            srv_cpu = wcpp_backend.WhisperCppServer(
                fake_bin_nfa_only, os.path.join(tmpdir, "ggml-large-v3.bin"), use_gpu=False, threads=4, lang="pl"
            )
            with patch("subprocess.Popen", side_effect=lambda cmd, **kw: (captured_cmds.append(cmd), mock_proc)[1]), \
                 patch("socket.create_connection", return_value=MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None)):
                srv_cpu.start()
                srv_cpu.stop()
            cmd_cpu = captured_cmds[1]
            self.assertIn("-ng", cmd_cpu)
            self.assertNotIn("-nfa", cmd_cpu)

    # ── 4. Default large-v3 everywhere & per-backend LowMemoryError ──────────

    def test_07_default_large_v3_and_per_backend_low_memory_thresholds(self):
        for bk in ("cuda_fw", "mlx", "wcpp_vulkan", "cpu_fw", "wcpp_cpu"):
            self.assertEqual(select_recommended_whisper_model(bk, total_ram_gb=8.0, is_legacy_igpu=True), "large-v3")

        self.assertEqual(get_min_free_ram_gb_for_model("large-v3", "cuda_fw"), 1.2)
        self.assertEqual(get_min_free_ram_gb_for_model("large-v3", "wcpp_vulkan"), 1.2)
        self.assertEqual(get_min_free_ram_gb_for_model("large-v3", "mlx"), 1.2)
        self.assertEqual(get_min_free_ram_gb_for_model("large-v3", "cpu_fw"), 2.2)
        self.assertEqual(get_min_free_ram_gb_for_model("large-v3", "wcpp_cpu"), 3.5)
        self.assertEqual(get_min_free_ram_gb_for_model("small", "cpu_fw"), 0.0)

        # 8 GB laptop with Chrome + Resolve open (~1.7 GB free) gets LowMemoryError on cpu_fw large-v3
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = os.path.join(tmpdir, "dummy.wav")
            with open(wav_path, "wb") as wf:
                wf.write(b"RIFF" + b"\x00" * 64)
            with patch.object(self.engine, "resolve_transcription_backend", return_value=("cpu_fw", "CPU")), \
                 patch.object(self.engine, "_get_system_ram_gb", return_value=8.0), \
                 patch.object(self.engine, "_get_available_ram_gb", return_value=1.7):
                with self.assertRaises(LowMemoryError) as ctx:
                    self.engine.run_analysis_pipeline({
                        "source_file": wav_path,
                        "lang": "pl",
                        "model": "large-v3",
                        "model_manually_selected": False,
                        "device": "Auto",
                    })
                self.assertIn("1.7", str(ctx.exception))
                self.assertIn("Settings", str(ctx.exception))

    # ── 5. ONNX physical-core threads & tempo-calibrated LoopGuard ───────────

    def test_08_onnx_aligner_uses_physical_cores_not_smt_logical_cores(self):
        # Ryzen 3500U: 4 physical cores, 8 logical threads -> intra_op_num_threads MUST be 4 (not 6!)
        with patch("engine.asr_v2.os.cpu_count", return_value=8), \
             patch("platform.system", return_value="Linux"), \
             patch.object(osdoc.OSDoctor, "_detect_physical_cores_linux", return_value=4):
            self.assertEqual(asr_v2._detect_physical_cpu_cores(), 4)
            self.assertEqual(max(1, min(6, asr_v2._detect_physical_cpu_cores())), 4)

        # 8 physical cores / 16 logical threads -> capped at 6
        with patch("engine.asr_v2.os.cpu_count", return_value=16), \
             patch("platform.system", return_value="Linux"), \
             patch.object(osdoc.OSDoctor, "_detect_physical_cores_linux", return_value=8):
            self.assertEqual(asr_v2._detect_physical_cpu_cores(), 8)
            self.assertEqual(max(1, min(6, asr_v2._detect_physical_cpu_cores())), 6)

    def test_09_loop_guard_tempo_calibrated_5x_and_hard_6x(self):
        # 1. Robotic "Dzisiaj pok" x5 within ~2.0 s (avg_tok_s = 0.20 <= 0.45) -> CAUGHT & COLLAPSED!
        robotic_5x = []
        t = 0.0
        for _ in range(5):
            robotic_5x.append({"word": " Dzisiaj", "start": round(t, 3), "end": round(t + 0.18, 3)})
            robotic_5x.append({"word": " pok", "start": round(t + 0.19, 3), "end": round(t + 0.38, 3)})
            t += 0.40
        self.assertEqual(asr_v2.detect_hallucination_loop_spans(robotic_5x), [(0, 10)])
        san_robotic = asr_v2.sanitize_hallucinations_safe(robotic_5x, quick=False)
        self.assertEqual(len(san_robotic), 1)
        self.assertIn("[x5]", san_robotic[0]["word"])

        # 2. Slow human 5x retake with 1.5 s pauses between takes (avg_tok_s ~ 0.90 > 0.45) -> PRESERVED!
        human_5x = []
        t = 0.0
        for _ in range(5):
            human_5x.append({"word": " Dzisiaj", "start": round(t, 3), "end": round(t + 0.30, 3)})
            human_5x.append({"word": " pok", "start": round(t + 0.31, 3), "end": round(t + 0.60, 3)})
            t += 2.10  # 0.60s phrase + 1.50s pause
        self.assertEqual(asr_v2.detect_hallucination_loop_spans(human_5x), [])
        san_human = asr_v2.sanitize_hallucinations_safe(human_5x, quick=False)
        self.assertEqual(len(san_human), 10)

        # 3. Natural 2x-4x retakes (even fast) -> ALWAYS PRESERVED!
        for k in (2, 3, 4):
            retake_k = []
            t = 0.0
            for _ in range(k):
                retake_k.append({"word": " Kiedy", "start": round(t, 3), "end": round(t + 0.15, 3)})
                retake_k.append({"word": " klikniesz", "start": round(t + 0.16, 3), "end": round(t + 0.35, 3)})
                t += 0.36
            self.assertEqual(asr_v2.detect_hallucination_loop_spans(retake_k), [], f"False loop on {k}x retake")
            self.assertEqual(len(asr_v2.sanitize_hallucinations_safe(retake_k, quick=False)), k * 2)

        # 4. 6x consecutive multi-word repeats -> UNCONDITIONALLY CAUGHT even if slow
        slow_6x = []
        t = 0.0
        for _ in range(6):
            slow_6x.append({"word": " Dzisiaj", "start": round(t, 3), "end": round(t + 0.40, 3)})
            slow_6x.append({"word": " pok", "start": round(t + 0.41, 3), "end": round(t + 0.80, 3)})
            t += 2.30
        self.assertEqual(asr_v2.detect_hallucination_loop_spans(slow_6x), [(0, 12)])
        san_6x = asr_v2.sanitize_hallucinations_safe(slow_6x, quick=False)
        self.assertEqual(len(san_6x), 1)
        self.assertIn("[x6]", san_6x[0]["word"])

    # ── 6. Settings CPU-only warning banner, 11-lang i18n & PNG captures ─────

    def test_10_settings_cpu_warning_banner_11_locales_and_png_screenshots(self):
        # Verify 11-language parity, ASCII '-' only, non-empty new keys
        i18n_dir = os.path.join(SRC_DIR, "i18n")
        locales = sorted(f for f in os.listdir(i18n_dir) if f.endswith(".json"))
        self.assertEqual(len(locales), 11)
        base_keys = None
        for fn in locales:
            with open(os.path.join(i18n_dir, fn), "r", encoding="utf-8") as f:
                data = json.load(f)
            if base_keys is None:
                base_keys = set(data.keys())
            else:
                self.assertEqual(set(data.keys()), base_keys, f"Key mismatch in {fn}")
            for key in ("banner_ai_cpu_only_warning", "status_downloading_cpu_fallback_model"):
                val = data.get(key, "")
                self.assertTrue(isinstance(val, str) and len(val.strip()) > 5, f"Missing {key} in {fn}")
                self.assertNotIn("\u2013", val, f"En-dash in {fn}:{key}")
                self.assertNotIn("\u2014", val, f"Em-dash in {fn}:{key}")

        # Render Settings -> AI Engine (CPU-only warning visible vs GPU clean hidden)
        from PySide6.QtWidgets import QApplication
        from gui.dialogs.settings_dialog import SettingsDialog

        app = QApplication.instance() or QApplication([])
        artifacts_dir = os.path.join(ROOT_DIR, "tests", "artifacts")
        os.makedirs(artifacts_dir, exist_ok=True)

        # Variant 1: Auto resolves to CPU (cpu_fw) -> warning banner visible
        mock_eng_cpu = MagicMock()
        mock_eng_cpu.get_recommended_whisper_model.return_value = "large-v3"
        mock_eng_cpu.resolve_transcription_backend.return_value = ("cpu_fw", "CPU")
        mock_eng_cpu.load_preferences.return_value = dict(
            config.DEFAULT_SETTINGS, gui_lang="en", model="large-v3", device="auto",
            auto_check_updates=False,
        )
        dlg_cpu = SettingsDialog(mock_eng_cpu)
        try:
            dlg_cpu.category_list.setCurrentRow(SettingsDialog.TAB_AI_ENGINE)
            dlg_cpu.resize(960, 660)
            dlg_cpu.show()
            app.processEvents()
            self.assertFalse(dlg_cpu._cpu_warning_wrap.isHidden())
            p_cpu = os.path.join(artifacts_dir, "s2b_settings_ai_cpu_warning.png")
            self.assertTrue(dlg_cpu.grab().save(p_cpu))
        finally:
            dlg_cpu.close()
            app.processEvents()

        # Variant 2: Auto resolves to GPU (cuda_fw) -> warning banner hidden; switching to CPU shows it
        mock_eng_gpu = MagicMock()
        mock_eng_gpu.get_recommended_whisper_model.return_value = "large-v3"
        mock_eng_gpu.resolve_transcription_backend.return_value = ("cuda_fw", "GPU")
        mock_eng_gpu.load_preferences.return_value = dict(
            config.DEFAULT_SETTINGS, gui_lang="en", model="large-v3", device="auto",
            auto_check_updates=False,
        )
        dlg_gpu = SettingsDialog(mock_eng_gpu)
        try:
            dlg_gpu.category_list.setCurrentRow(SettingsDialog.TAB_AI_ENGINE)
            dlg_gpu.resize(960, 660)
            dlg_gpu.show()
            app.processEvents()
            self.assertTrue(dlg_gpu._cpu_warning_wrap.isHidden())
            p_gpu = os.path.join(artifacts_dir, "s2b_settings_ai_gpu_clean.png")
            self.assertTrue(dlg_gpu.grab().save(p_gpu))

            # Switching Device dropdown to CPU shows banner live!
            dlg_gpu.dropdown_device.setValue("CPU")
            app.processEvents()
            self.assertFalse(dlg_gpu._cpu_warning_wrap.isHidden())
            # Revert before close() so SettingsDialog doesn't open a modal unsaved-changes prompt
            dlg_gpu.dropdown_device.setValue("Auto")
            app.processEvents()
        finally:
            dlg_gpu._initial_state = dlg_gpu._get_current_state_dict()
            dlg_gpu.close()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
