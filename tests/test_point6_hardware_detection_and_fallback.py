#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression & live empirical tests for Point 6 Cementing:
Unified ASR v2 Hardware Detection & Safe CPU Fallback
  - Isolated venv Python resolution under BadWords.exe / BadWords / Resolve (no WindowsApps stub)
  - Live real host probes (CPU topology, RAM, NVIDIA driver, Vulkan ctypes, ONNX Runtime)
  - NVIDIA driver < 525 rejection, explicit timeouts, zero macOS nvidia-smi spawns, cuBLAS + cuDNN check
  - Non-NVIDIA zero-CUDA guarantee (Decision 1A)
  - Apple Silicon MLX GPU vs MLX CPU fallback, Rosetta 2 consistency, Intel Mac, Compute Type guard (Decision 4A)
  - Pre-launch & runtime GPU -> CPU fallback RAM guard (Decision 5A) and localized status (Decision 2A)
  - Windows VC++ / ONNX warning banner & active AI hardware status row in real SettingsDialog (Decisions 2A/3A/4A)
"""

import ast
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import osdoc
from engine import asr_v2, hardware, wcpp_backend
from engine.audio_engine import AudioEngine
from engine.transcription import LowMemoryError
from startup import self_heal


class TestPoint6HardwareDetectionAndFallback(unittest.TestCase):
    def setUp(self):
        hardware.reset_hardware_caches()
        self.doc = osdoc.OSDoctor()
        self.engine = AudioEngine(self.doc, None)

    def tearDown(self):
        hardware.reset_hardware_caches()

    # ── 1. Isolated venv Python resolution (BadWords.exe / Resolve / WindowsApps safety) ──

    def test_01_resolve_isolated_python_never_returns_launcher_or_windowsapps_stub(self):
        # Live host check
        live_py = hardware.resolve_isolated_python_executable(install_dir=self.doc.install_dir)
        self.assertTrue(live_py and os.path.isfile(live_py), f"Expected real python executable, got: {live_py!r}")
        self.assertFalse(hardware._is_windows_store_python_stub(live_py))

        # Simulated standalone Windows BadWords.exe with private venv and NO system Python (or WindowsApps stub)
        with tempfile.TemporaryDirectory() as tmp:
            fake_launcher = os.path.join(tmp, "BadWords.exe")
            venv_scripts = os.path.join(tmp, "venv", "Scripts")
            os.makedirs(venv_scripts, exist_ok=True)
            fake_venv_py = os.path.join(venv_scripts, "python.exe")
            open(fake_launcher, "wb").close()
            open(fake_venv_py, "wb").close()

            with patch.object(sys, "platform", "win32"), \
                 patch.object(os, "name", "nt"), \
                 patch.object(sys, "executable", fake_launcher), \
                 patch.object(sys, "prefix", tmp), \
                 patch("shutil.which", return_value=r"C:\Users\Editor\AppData\Local\Microsoft\WindowsApps\python3.exe"):
                resolved = hardware.resolve_isolated_python_executable(install_dir=tmp, prefer_console=True)
                self.assertEqual(os.path.abspath(resolved), os.path.abspath(fake_venv_py))

        # Verify WindowsApps stub is rejected even when no venv exists
        self.assertTrue(
            hardware._is_windows_store_python_stub(r"C:\Users\Editor\AppData\Local\Microsoft\WindowsApps\python.exe")
        )
        self.assertFalse(
            hardware._is_usable_python_binary(r"C:\Users\Editor\AppData\Local\Microsoft\WindowsApps\python.exe")
        )

    # ── 2. Real LIVE hardware probes on this machine ──

    def test_02_live_hardware_probes_cpu_ram_nvidia_vulkan_onnx(self):
        topo = self.doc.get_cpu_topology()
        self.assertGreaterEqual(topo["physical_cores"], 1)
        self.assertGreaterEqual(topo["logical_cores"], topo["physical_cores"])

        total_ram = hardware.get_system_ram_gb()
        avail_ram = hardware.get_available_ram_gb()
        self.assertGreater(total_ram, 0.5)
        self.assertIsNotNone(avail_ram)
        self.assertGreater(avail_ram, 0.0)

        # Live NVIDIA probe (must complete cleanly without raising, whether NVIDIA is present or not)
        nv_info = hardware.probe_nvidia_driver_info(force=True, timeout_s=5.0)
        self.assertIn("present", nv_info)
        self.assertIn("cuda_12_ok", nv_info)

        # Live Vulkan probe (must complete cleanly out-of-process using resolved isolated Python)
        vk_info = wcpp_backend.probe_vulkan_gpu_info(force=True, timeout_s=5.0)
        self.assertIn("available", vk_info)
        self.assertIn("reason", vk_info)

        # Live ONNX Runtime health probe
        ort_st = asr_v2.get_onnxruntime_health_status(force=True)
        self.assertIn("ok", ort_st)
        self.assertIn("is_vcpp_issue", ort_st)

        # Live full hardware decision
        dec = self.engine.resolve_hardware_decision("Auto")
        self.assertIn(dec["backend"], ("cuda_fw", "wcpp_vulkan", "mlx", "cpu_fw", "wcpp_cpu", "mlx_cpu"))
        self.assertIn(dec["device_mode"], ("GPU", "CPU"))
        self.assertTrue(dec["reason_code"])

    # ── 3. NVIDIA driver timeout, macOS zero-spawn, cuBLAS + cuDNN probe, zero-CUDA on non-NVIDIA ──

    def test_03_nvidia_driver_timeout_macos_zero_spawn_and_cudnn_probe(self):
        # macOS must NEVER spawn nvidia-smi
        with patch.object(self.doc, "is_mac", True), \
             patch("subprocess.run", side_effect=AssertionError("Must NOT call nvidia-smi on macOS")):
            self.assertFalse(self.doc.has_nvidia_support())
            nv_mac = hardware.probe_nvidia_driver_info(is_mac=True)
            self.assertFalse(nv_mac["present"])

        # Explicit timeout passed to nvidia-smi
        seen_timeouts = []

        def _fake_nvsmi(cmd, **kw):
            seen_timeouts.append(kw.get("timeout"))
            m = MagicMock()
            m.returncode = 0
            m.stdout = "551.86, NVIDIA GeForce RTX 4070, 8.9\n"
            m.stderr = ""
            return m

        nv_ok = hardware.probe_nvidia_driver_info(force=True, timeout_s=5.0, runner=_fake_nvsmi, is_mac=False)
        self.assertTrue(nv_ok["present"])
        self.assertTrue(nv_ok["cuda_12_ok"])
        self.assertEqual(nv_ok["driver_major"], 551)
        self.assertEqual(nv_ok["gpu_name"], "NVIDIA GeForce RTX 4070")
        self.assertEqual(nv_ok["compute_cap"], "8.9")
        self.assertTrue(all(t is not None and t > 0 for t in seen_timeouts))

        # CUDNN_MISSING is caught cleanly by probe_cuda_runtime / is_cuda_functional
        mock_cudnn_fail = MagicMock()
        mock_cudnn_fail.returncode = 5
        mock_cudnn_fail.stdout = "CUDNN_MISSING: Library cudnn_ops64_9.dll is not found\n"
        mock_cudnn_fail.stderr = ""
        with patch.object(self.doc, "is_mac", False), \
             patch("platform.system", return_value="Linux"), \
             patch("subprocess.run", return_value=mock_cudnn_fail):
            usable, reason = self.engine.is_cuda_functional()
            self.assertFalse(usable)
            self.assertIn("CUDNN_MISSING", reason)

        # Old NVIDIA driver (< 525) returns structured reason_code='nvidia_driver_too_old'
        mock_old = MagicMock()
        mock_old.returncode = 0
        mock_old.stdout = "474.82, NVIDIA GeForce GTX 770, 3.0\n"
        mock_old.stderr = ""
        with patch.object(self.doc, "is_mac", False), \
             patch("subprocess.run", return_value=mock_old), \
             patch("engine.wcpp_backend.find_whisper_server_binary", return_value=None), \
             patch.object(self.engine, "_has_faster_whisper", return_value=True):
            dec = self.engine.resolve_hardware_decision("GPU")
            self.assertEqual(dec["backend"], "cpu_fw")
            self.assertEqual(dec["device_mode"], "CPU")
            self.assertEqual(dec["reason_code"], "nvidia_driver_too_old")
            self.assertEqual(dec["driver_version"], "474.82")
            self.assertTrue(dec["fallback_occurred"])

    # ── 4. Apple Silicon MLX CPU, Rosetta 2, Intel Mac & Compute Type guard (Decision 4A) ──

    def test_04_apple_silicon_mlx_cpu_rosetta_and_compute_type_validation(self):
        # Native Apple Silicon (arm64) with ONLY MLX installed (no faster-whisper, no whisper-server)
        with patch.object(self.doc, "is_mac", True), \
             patch("engine.hardware.detect_apple_silicon_host", return_value={
                 "is_mac": True, "is_apple_silicon": True, "is_native_arm64": True,
                 "is_rosetta": False, "chip_name": "Apple M3 Pro",
             }), \
             patch.object(self.engine, "mlx_available", return_value=True), \
             patch.object(self.engine, "_has_faster_whisper", return_value=False), \
             patch("engine.wcpp_backend.find_whisper_server_binary", return_value=None):
            dec_auto = self.engine.resolve_hardware_decision("Auto")
            self.assertEqual((dec_auto["backend"], dec_auto["device_mode"]), ("mlx", "GPU"))
            self.assertEqual(dec_auto["reason_code"], "mlx_active")
            self.assertFalse(dec_auto["compute_type_applicable"])

            dec_cpu = self.engine.resolve_hardware_decision("CPU")
            self.assertEqual((dec_cpu["backend"], dec_cpu["device_mode"]), ("mlx_cpu", "CPU"))
            self.assertEqual(dec_cpu["reason_code"], "mlx_cpu_active")
            self.assertFalse(dec_cpu["compute_type_applicable"])

            # MLX CPU reuses MLX cache folder (never downloads 3.1 GB faster-whisper model!)
            self.assertEqual(
                self.engine.model_cache_folder("large-v3", backend="mlx_cpu"),
                self.engine.model_cache_folder("large-v3", use_mlx=True, backend="mlx"),
            )

            # verify_hardware_compute skips CTranslate2 probe on MLX (never falsely rejects Settings save!)
            with patch("subprocess.run", side_effect=AssertionError("Must NOT run ctranslate2 probe on MLX")):
                self.assertTrue(self.engine.verify_hardware_compute("Auto", "float16"))

        # Permanent asr_v2_runner module compiles cleanly and switches MLX to CPU device for mlx_cpu
        from engine import asr_v2_runner
        from pathlib import Path
        runner_src = Path(asr_v2_runner.__file__).read_text(encoding="utf-8")
        ast.parse(runner_src)
        self.assertIn("mx.set_default_device(mx.cpu)", runner_src)
        mlx_cpu_cfg = asr_v2_runner.build_runner_config(
            backend="mlx_cpu",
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
            initial_prompt_str="",
            hotwords_str="",
            optimal_cpu_threads=4,
            model_cpu_threads=4,
            worker_cnt=1,
            is_mac=True,
            mlx_repo="mlx-community/whisper-large-v3-mlx",
        )
        self.assertEqual(mlx_cpu_cfg["backend"], "mlx_cpu")
        self.assertFalse(mlx_cpu_cfg["is_gpu_mode"])
        self.assertFalse(mlx_cpu_cfg["use_async_align"])

        # Runtime MLX GPU crash falls back to mlx_cpu when faster_whisper and whisper-server are absent
        calls = []
        orig_run = self.engine.run_whisper

        def _fake_mlx_retry(*args, **kwargs):
            calls.append(kwargs.get("backend_override"))
            if kwargs.get("backend_override") == "mlx_cpu":
                return "/tmp/recovered_mlx_cpu.json"
            return orig_run(*args, **kwargs)

        proc_fail = MagicMock()
        proc_fail.stdout.readline.side_effect = [""]
        proc_fail.returncode = 1
        proc_fail.poll.return_value = 1

        statuses = []
        with patch("engine.transcription.subprocess.Popen", return_value=proc_fail), \
             patch.object(self.engine, "_has_faster_whisper", return_value=False), \
             patch("engine.wcpp_backend.find_whisper_server_binary", return_value=None), \
             patch.object(self.engine, "mlx_available", return_value=True), \
             patch.object(self.engine, "_get_available_ram_gb", return_value=8.0), \
             patch.object(self.engine, "run_whisper", side_effect=_fake_mlx_retry):
            res = self.engine.run_whisper(
                "/tmp/in.wav", "large-v3", "en", True, "GPU", "int8",
                backend_override="mlx",
                status_callback=statuses.append,
            )
        self.assertEqual(res, "/tmp/recovered_mlx_cpu.json")
        self.assertEqual(calls, ["mlx", "mlx_cpu"])
        self.assertTrue(any(statuses), "Expected localized GPU->CPU fallback status callback")

        # Rosetta 2 (x86_64 on Apple Silicon): self_heal must NOT treat it as native arm64
        with patch.object(sys, "platform", "darwin"), \
             patch("platform.machine", return_value="x86_64"):
            self.assertFalse(self_heal._is_native_apple_silicon())

        with patch.object(self.doc, "is_mac", True), \
             patch("engine.hardware.detect_apple_silicon_host", return_value={
                 "is_mac": True, "is_apple_silicon": True, "is_native_arm64": False,
                 "is_rosetta": True, "chip_name": "Apple M2",
             }), \
             patch.object(self.engine, "mlx_available", return_value=False), \
             patch.object(self.engine, "_has_faster_whisper", return_value=True):
            dec_ros = self.engine.resolve_hardware_decision("Auto")
            self.assertEqual(dec_ros["backend"], "cpu_fw")
            self.assertEqual(dec_ros["reason_code"], "rosetta_cpu")

    # ── 5. Pre-launch CUDA->CPU fallback RAM guard (Decision 5A) & status notice (Decision 2A) ──

    def test_05_prelaunch_cuda_fallback_enforces_ram_guard_and_emits_status_decision_2a_5a(self):
        # 8 GB PC with only 1.6 GB free RAM: CUDA pre-launch failure MUST raise LowMemoryError (< 2.2 GB)
        with patch.object(self.engine, "is_cuda_functional", return_value=(False, "CUBLAS_MISSING")), \
             patch.object(self.engine, "_has_faster_whisper", return_value=True), \
             patch.object(self.engine, "_get_available_ram_gb", return_value=1.6):
            with self.assertRaises(LowMemoryError):
                self.engine.run_whisper(
                    "/tmp/in.wav", "large-v3", "pl", True, "GPU", "int8_float16",
                    backend_override="cuda_fw",
                )

        # With sufficient RAM (8.0 GB), pre-launch CUDA fallback notifies status_callback and switches to cpu_fw
        statuses = []
        calls = []
        orig_run = self.engine.run_whisper

        def _cap_fallback(*args, **kwargs):
            calls.append(kwargs.get("backend_override"))
            if kwargs.get("backend_override") == "cpu_fw":
                return "/tmp/cpu_ok.json"
            return orig_run(*args, **kwargs)

        with patch.object(self.engine, "is_cuda_functional", return_value=(False, "CUBLAS_MISSING")), \
             patch.object(self.engine, "_has_faster_whisper", return_value=True), \
             patch.object(self.engine, "_get_available_ram_gb", return_value=8.0), \
             patch.object(self.engine, "run_whisper", side_effect=_cap_fallback):
            out = self.engine.run_whisper(
                "/tmp/in.wav", "large-v3", "pl", True, "GPU", "int8_float16",
                backend_override="cuda_fw",
                status_callback=statuses.append,
            )
        self.assertEqual(out, "/tmp/cpu_ok.json")
        self.assertEqual(calls, ["cuda_fw", "cpu_fw"])
        self.assertTrue(statuses, "Expected fallback status message on pre-launch CUDA->CPU switch")

    # ── 6. Fast Vulkan adapter check when Windows registry omits qwMemorySize ──

    def test_06_vulkan_registry_missing_vram_falls_back_to_runtime_probe(self):
        class _FakeRegKey:
            def __init__(self, entries):
                self._entries = entries

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class _FakeWinreg:
            HKEY_LOCAL_MACHINE = 1

            def __init__(self, adapters):
                self._adapters = adapters

            def OpenKey(self, root, sub):
                if "4d36e968" in sub:
                    return _FakeRegKey(self._adapters)
                return _FakeRegKey(self._adapters[int(sub)])

            def QueryInfoKey(self, key):
                return (len(key._entries), 0, 0)

            def EnumKey(self, key, idx):
                return str(idx)

            def QueryValueEx(self, key, name):
                if name in key._entries:
                    return (key._entries[name], 1)
                raise OSError("missing value")

        # Discrete AMD RX 6700 XT with missing qwMemorySize -> MUST call runtime probe_fn
        probe_calls = []
        fake_mod_discrete = _FakeWinreg([{"DriverDesc": "AMD Radeon RX 6700 XT"}])
        with patch.object(sys, "platform", "win32"), \
             patch.object(os, "name", "nt"), \
             patch("os.path.isfile", return_value=True), \
             patch.dict(sys.modules, {"winreg": fake_mod_discrete}):
            ok = hardware.has_vulkan_adapter_fast(
                probe_fn=lambda force=False: (probe_calls.append(force), {"available": True})[1]
            )
            self.assertTrue(ok)
            self.assertEqual(len(probe_calls), 1)

        # Intel UHD 630 iGPU with missing qwMemorySize -> MUST return False with ZERO probe calls
        probe_calls.clear()
        fake_mod_igpu = _FakeWinreg([{"DriverDesc": "Intel(R) UHD Graphics 630"}])
        with patch.object(sys, "platform", "win32"), \
             patch.object(os, "name", "nt"), \
             patch("os.path.isfile", return_value=True), \
             patch.dict(sys.modules, {"winreg": fake_mod_igpu}):
            ok = hardware.has_vulkan_adapter_fast(
                probe_fn=lambda force=False: (probe_calls.append(force), {"available": True})[1]
            )
            self.assertFalse(ok)
            self.assertEqual(len(probe_calls), 0)

    # ── 7. Real SettingsDialog UI: hardware status row, VC++ banner & Compute Type dimming ──

    def test_07_settings_ai_engine_hw_status_vcpp_banner_and_compute_dimming(self):
        from PySide6.QtWidgets import QApplication
        from gui.dialogs.settings_dialog import SettingsDialog

        app = QApplication.instance() or QApplication([])

        def _make_mock_engine(lang_code, decision):
            eng = MagicMock()
            eng.os_doc = self.doc
            eng.load_preferences.return_value = {
                "gui_lang": lang_code,
                "device": "auto",
                "model": "large-v3",
                "ai_compute_type": "Auto",
            }
            eng.get_cached_hardware_decision.return_value = dict(decision)
            eng.get_cached_transcription_backend.return_value = (decision["backend"], decision["device_mode"])
            eng.resolve_hardware_decision.return_value = dict(decision)
            eng.resolve_transcription_backend.return_value = (decision["backend"], decision["device_mode"])
            eng.check_model_exists.return_value = True
            eng.mlx_available.return_value = (decision["backend"] in ("mlx", "mlx_cpu"))
            eng._has_faster_whisper.return_value = (decision["backend"] in ("cuda_fw", "cpu_fw"))
            return eng

        # Case A: Old NVIDIA driver + outdated VC++ -> shows amber driver status, CPU banner, AND VC++ banner
        dec_old_nv = {
            "backend": "cpu_fw",
            "device_mode": "CPU",
            "requested_device": "auto",
            "fallback_occurred": True,
            "reason_code": "nvidia_driver_too_old",
            "gpu_name": "NVIDIA GeForce GTX 770",
            "driver_version": "474.82",
            "vram_gb": 0.0,
            "compute_type_applicable": True,
        }
        with patch("engine.hardware.check_windows_vcpp_status", return_value={
            "ok": False, "missing_dlls": [], "msvcp_ver": (14, 29, 0, 0), "reason": "msvcp140.dll 14.29 < 14.40"
        }):
            dlg = SettingsDialog(_make_mock_engine("en", dec_old_nv))
            try:
                dlg._ensure_all_pages_built()
                app.processEvents()
                self.assertFalse(dlg._hw_status_wrap.isHidden())
                self.assertIn("474.82", dlg._lbl_hw_status_text.text())
                self.assertFalse(dlg._cpu_warning_wrap.isHidden())
                self.assertFalse(dlg._vcpp_warning_wrap.isHidden())
                self.assertTrue(dlg.dropdown_compute.isEnabled())
            finally:
                dlg._initial_state = dlg._get_current_state_dict()
                dlg.close()
                dlg.deleteLater()
                app.processEvents()

        # Case B: Apple Silicon MLX -> green MLX status, CPU banner hidden, VC++ banner hidden, Compute Type dimmed/disabled
        dec_mlx = {
            "backend": "mlx",
            "device_mode": "GPU",
            "requested_device": "auto",
            "fallback_occurred": False,
            "reason_code": "mlx_active",
            "gpu_name": "Apple M3 Pro",
            "driver_version": "",
            "vram_gb": 0.0,
            "compute_type_applicable": False,
        }
        with patch("engine.hardware.check_windows_vcpp_status", return_value={
            "ok": True, "missing_dlls": [], "msvcp_ver": None, "reason": ""
        }):
            dlg2 = SettingsDialog(_make_mock_engine("en", dec_mlx))
            try:
                dlg2._ensure_all_pages_built()
                app.processEvents()
                self.assertFalse(dlg2._hw_status_wrap.isHidden())
                self.assertIn("Apple M3 Pro", dlg2._lbl_hw_status_text.text())
                self.assertTrue(dlg2._cpu_warning_wrap.isHidden())
                self.assertTrue(dlg2._vcpp_warning_wrap.isHidden())
                self.assertFalse(dlg2.dropdown_compute.isEnabled())
            finally:
                dlg2._initial_state = dlg2._get_current_state_dict()
                dlg2.close()
                dlg2.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
