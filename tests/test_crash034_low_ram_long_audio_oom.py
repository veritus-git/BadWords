#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Crash #034 (low host RAM / Windows commit-charge OOM on long audio):
1. Streamed compute_speech_rms_p85 & _energy_vad_timestamps (numerical parity + bounded memory)
2. decode_audio_16k memmap streaming (16kHz WAV, 48kHz stereo WAV, FFmpeg, ENOSPC fallback,
   MemoryError never swallowed) + close_audio_memmap deterministic cleanup
3. asr_v2_runner.py temp .f32 cleanup on success and exception + clean FW_ERROR formatting
4. hardware._win32_memory_status & get_available_ram_gb Windows commit-limit clamping (with/without psutil)
5. transcription.is_host_ram_oom_error & run_whisper host RAM OOM vs GPU VRAM OOM routing
6. analysis_worker.is_technical_analysis_error filtering for MemoryError / _ArrayMemoryError
"""

import ctypes
import glob
import io
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import tracemalloc
import types
import unittest
import wave
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from engine import asr_v2, asr_v2_runner, hardware
from engine.audio_engine import AudioEngine
from engine.transcription import LowMemoryError, is_host_ram_oom_error
from handlers.analysis_worker import is_technical_analysis_error


def _write_pcm16_wav(path: str, samples_i16: np.ndarray, sr: int = 16000, channels: int = 1) -> None:
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(np.asarray(samples_i16, dtype=np.int16).tobytes())


class TestCrash034LowRamLongAudioOOM(unittest.TestCase):
    def test_01_streamed_rms_p85_and_energy_vad_parity_and_bounded_alloc(self):
        sr = 16000
        rng = np.random.default_rng(34)
        # 3.0s synthetic speech bursts + silence
        audio = np.zeros(sr * 3, dtype=np.float32)
        t = np.arange(sr // 2, dtype=np.float32) / float(sr)
        burst = (0.18 * np.sin(2.0 * np.pi * 220.0 * t) + 0.02 * rng.standard_normal(len(t))).astype(np.float32)
        audio[int(0.3 * sr) : int(0.8 * sr)] = burst
        audio[int(1.6 * sr) : int(2.1 * sr)] = burst * 0.6

        # Reference unchunked compute_speech_rms_p85
        hop = max(1, int(sr * 0.020))
        n_frames = len(audio) // hop
        frames = audio[: n_frames * hop].reshape(n_frames, hop)
        rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
        rms_db = 20.0 * np.log10(rms + 1e-9)
        active = rms_db[rms_db > -65.0]
        ref_p85 = float(np.percentile(active, 85))

        got_p85 = asr_v2.compute_speech_rms_p85(audio, sr=sr)
        self.assertAlmostEqual(got_p85, ref_p85, delta=1e-4)

        # Reference unchunked _energy_vad_timestamps
        win = 512
        n_f = len(audio) // win
        fr = audio[: n_f * win].reshape(n_f, win)
        vad_rms_db = 20.0 * np.log10(np.sqrt(np.mean(fr * fr, axis=1) + 1e-12) + 1e-9)
        thr = asr_v2.adaptive_vad_rms_threshold(ref_p85)
        probs = np.where(vad_rms_db > thr, 0.85, 0.02).astype(np.float32)
        ref_ts = asr_v2._speech_timestamps_from_probs(probs, len(audio), sr=sr)

        got_ts = asr_v2._energy_vad_timestamps(audio, sr=sr)
        self.assertEqual(len(got_ts), len(ref_ts))
        for (gs, ge), (rs, re_) in zip(got_ts, ref_ts):
            self.assertAlmostEqual(gs, rs, places=4)
            self.assertAlmostEqual(ge, re_, places=4)

        # Edge cases: None, short, pure silence
        self.assertEqual(asr_v2.compute_speech_rms_p85(None, sr=sr), -20.0)
        self.assertEqual(asr_v2.compute_speech_rms_p85(np.zeros(400, dtype=np.float32), sr=sr), -20.0)
        tiny = np.full(1700, 0.05, dtype=np.float32)
        self.assertLess(asr_v2.compute_speech_rms_p85(tiny, sr=16000), -20.0)
        self.assertEqual(asr_v2._energy_vad_timestamps(np.zeros(sr, dtype=np.float32), sr=sr), [])
        self.assertEqual(asr_v2._energy_vad_timestamps(np.full(1024, 0.1, dtype=np.float32), sr=sr), [(0.0, 1024 / float(sr))])

        # Verify bounded chunking on a 32 MiB float32 array via tracemalloc (peak << 32 MiB)
        big_32m = np.zeros(8_000_000, dtype=np.float32)
        big_32m[:32768] = 0.08
        tracemalloc.start()
        try:
            tracemalloc.reset_peak()
            p85_ram = asr_v2.compute_speech_rms_p85(big_32m, sr=sr)
            _, peak_rms = tracemalloc.get_traced_memory()
            tracemalloc.reset_peak()
            ts_ram = asr_v2._energy_vad_timestamps(big_32m, sr=sr)
            _, peak_vad = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertGreater(p85_ram, -35.0)
        self.assertTrue(len(ts_ram) >= 1)
        self.assertLess(peak_rms, 12 * 1024 * 1024)
        self.assertLess(peak_vad, 16 * 1024 * 1024)

        # Verify bounded chunking on a multi-chunk (~20 MiB) float32 memmap input
        big_n = 5_242_880  # 20 MiB float32 (~5.46 min @ 16kHz), well above chunk size 4096*512
        with tempfile.TemporaryDirectory() as td:
            mm_path = os.path.join(td, "big.f32")
            mm_w = np.memmap(mm_path, dtype=np.float32, mode="w+", shape=(big_n,))
            mm_w[:32768] = 0.08
            mm_w.flush()
            asr_v2.close_audio_memmap(mm_w)
            mm_r = np.memmap(mm_path, dtype=np.float32, mode="r", shape=(big_n,))
            try:
                p85_big = asr_v2.compute_speech_rms_p85(mm_r, sr=sr)
                ts_big = asr_v2._energy_vad_timestamps(mm_r, sr=sr)
                self.assertGreater(p85_big, -35.0)
                self.assertTrue(len(ts_big) >= 1)
            finally:
                asr_v2.close_audio_memmap(mm_r, mm_path)

    def test_02_decode_audio_16k_memmap_and_memoryerror_handling(self):
        with tempfile.TemporaryDirectory() as td:
            # 2a. 16kHz mono WAV -> memmap matches in-RAM decode & close_audio_memmap removes file
            wav16 = os.path.join(td, "test16.wav")
            t16 = np.arange(16000, dtype=np.float32) / 16000.0
            i16 = np.clip(np.round(0.4 * np.sin(2.0 * np.pi * 440.0 * t16) * 32768.0), -32768, 32767).astype(np.int16)
            _write_pcm16_wav(wav16, i16, sr=16000, channels=1)

            ref_16 = asr_v2.decode_audio_16k(wav16, ffmpeg_cmd="nonexistent_ffmpeg_xyz")
            mm16_path = os.path.join(td, "out16.f32")
            mm_16 = asr_v2.decode_audio_16k(wav16, ffmpeg_cmd="nonexistent_ffmpeg_xyz", memmap_path=mm16_path)
            self.assertIsInstance(mm_16, np.memmap)
            self.assertEqual(mm_16.dtype, np.float32)
            self.assertFalse(mm_16.flags.writeable)
            self.assertTrue(np.allclose(mm_16, ref_16, atol=1e-6))
            asr_v2.close_audio_memmap(mm_16, mm16_path)
            self.assertFalse(os.path.exists(mm16_path))

            # 2b. 48kHz stereo WAV -> memmap matches in-RAM decode even when FFmpeg is missing
            wav48 = os.path.join(td, "test48_stereo.wav")
            t48 = np.arange(48000, dtype=np.float32) / 48000.0
            ch_l = np.round(0.3 * np.sin(2.0 * np.pi * 300.0 * t48) * 32768.0).astype(np.int16)
            ch_r = np.round(0.2 * np.sin(2.0 * np.pi * 600.0 * t48) * 32768.0).astype(np.int16)
            stereo = np.column_stack([ch_l, ch_r]).reshape(-1)
            _write_pcm16_wav(wav48, stereo, sr=48000, channels=2)

            ref_48 = asr_v2.decode_audio_16k(wav48, ffmpeg_cmd="nonexistent_ffmpeg_xyz")
            mm48_path = os.path.join(td, "out48.f32")
            mm_48 = asr_v2.decode_audio_16k(wav48, ffmpeg_cmd="nonexistent_ffmpeg_xyz", memmap_path=mm48_path)
            self.assertIsInstance(mm_48, np.memmap)
            self.assertEqual(len(mm_48), len(ref_48))
            self.assertTrue(np.allclose(mm_48, ref_48, atol=1e-6))
            asr_v2.close_audio_memmap(mm_48, mm48_path)
            self.assertFalse(os.path.exists(mm48_path))

            # 2c. FFmpeg path with memmap_path
            fake_media = os.path.join(td, "clip.mp4")
            with open(fake_media, "wb") as f:
                f.write(b"fake_media")
            mm_ff_path = os.path.join(td, "out_ff.f32")
            expected_ff = np.array([0.1, -0.2, 0.3, -0.4], dtype=np.float32)

            def _fake_ff_run(cmd, **kw):
                out_file = cmd[-1]
                with open(out_file, "wb") as mf:
                    mf.write(expected_ff.tobytes())
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            with patch("engine.asr_v2.subprocess.run", side_effect=_fake_ff_run):
                mm_ff = asr_v2.decode_audio_16k(fake_media, ffmpeg_cmd="ffmpeg", memmap_path=mm_ff_path)
            self.assertIsInstance(mm_ff, np.memmap)
            self.assertTrue(np.allclose(mm_ff, expected_ff, atol=1e-6))
            asr_v2.close_audio_memmap(mm_ff, mm_ff_path)
            self.assertFalse(os.path.exists(mm_ff_path))

            # 2c-bis. FFmpeg read-only / error opening output memmap failure -> falls back to pipe:1 cleanly
            mm_ro_path = os.path.join(td, "ro_ff.f32")
            pipe_calls = []

            def _fake_ff_ro(cmd, **kw):
                pipe_calls.append(cmd[-1])
                if cmd[-1] == mm_ro_path:
                    return SimpleNamespace(returncode=1, stdout=b"", stderr=b"Error opening output file: Read-only file system")
                return SimpleNamespace(returncode=0, stdout=expected_ff.tobytes(), stderr=b"")

            with patch("engine.asr_v2.subprocess.run", side_effect=_fake_ff_ro):
                arr_pipe_fb = asr_v2.decode_audio_16k(fake_media, ffmpeg_cmd="ffmpeg", memmap_path=mm_ro_path)
            self.assertEqual(pipe_calls, [mm_ro_path, "pipe:1"])
            self.assertNotIsInstance(arr_pipe_fb, np.memmap)
            self.assertTrue(np.allclose(arr_pipe_fb, expected_ff, atol=1e-6))

            # 2d. Low disk space fallback (< 512 MiB) -> falls back to in-RAM cleanly
            low_disk = SimpleNamespace(total=1024 ** 3, used=900 * 1024 ** 2, free=128 * 1024 ** 2)
            mm_low_path = os.path.join(td, "low_disk.f32")
            with patch("engine.asr_v2.shutil.disk_usage", return_value=low_disk):
                ram_arr = asr_v2.decode_audio_16k(wav16, ffmpeg_cmd="nonexistent_ffmpeg_xyz", memmap_path=mm_low_path)
            self.assertNotIsInstance(ram_arr, np.memmap)
            self.assertFalse(os.path.exists(mm_low_path))
            self.assertTrue(np.allclose(ram_arr, ref_16, atol=1e-6))

            # 2e. MemoryError during decode MUST propagate and NOT fall into faster_whisper.audio.decode_audio
            with patch("engine.asr_v2.np.empty", side_effect=MemoryError("host ram full")), \
                 patch.dict(sys.modules, {"faster_whisper": MagicMock(), "faster_whisper.audio": MagicMock(decode_audio=MagicMock(side_effect=AssertionError("must not call Path 4 on MemoryError")))}):
                with self.assertRaises(MemoryError):
                    asr_v2.decode_audio_16k(wav16, ffmpeg_cmd="nonexistent_ffmpeg_xyz")

    def test_03_asr_v2_runner_memmap_cleanup_and_fw_error_format(self):
        with tempfile.TemporaryDirectory() as td:
            wav16 = os.path.join(td, "sample.wav")
            _write_pcm16_wav(wav16, np.zeros(16000, dtype=np.int16), sr=16000, channels=1)
            json_out = os.path.join(td, "out.json")

            cfg = asr_v2_runner.build_runner_config(
                backend="cpu_fw",
                audio_path=wav16,
                json_path=json_out,
                models_dir=td,
                libs_dir="",
                bin_dir="",
                src_dir=SRC_DIR,
                install_dir="",
                model_size="tiny",
                lang="en",
                fw_device="cpu",
                compute_type="int8",
                initial_prompt_str="",
                hotwords_str="",
                optimal_cpu_threads=2,
                model_cpu_threads=2,
                worker_cnt=1,
                is_mac=False,
            )

            # 3a. Normal run: creates .f32 memmap in json_dir and cleans it up in finally
            fake_fw = types.ModuleType("faster_whisper")
            fake_fw.WhisperModel = MagicMock()
            seen_memmap = []
            orig_decode = asr_v2.decode_audio_16k

            def _spy_decode(path, ffmpeg_cmd=None, memmap_path=None):
                seen_memmap.append(memmap_path)
                return orig_decode(path, ffmpeg_cmd=ffmpeg_cmd, memmap_path=memmap_path)

            with patch.dict(sys.modules, {"faster_whisper": fake_fw}), \
                 patch("engine.asr_v2.decode_audio_16k", side_effect=_spy_decode), \
                 patch("engine.asr_v2.build_silero_vad_chunks", return_value=([], [])), \
                 patch("engine.asr_v2.ensure_onnx_aligner_model", return_value=None), \
                 patch("engine.asr_v2.Wav2Vec2OnnxAligner") as mock_aligner, \
                 patch("engine.asr_v2_runner.atexit.register") as mock_reg, \
                 patch("engine.asr_v2_runner.atexit.unregister") as mock_unreg:
                mock_aligner.return_value.available = False
                rc = asr_v2_runner.run_asr_v2_from_config(cfg)

            self.assertEqual(rc, 0)
            reg_stop = [
                c.args[0]
                for c in mock_reg.call_args_list
                if c.args and getattr(c.args[0], "__name__", "") == "_stop_active_server"
            ]
            unreg_stop = [
                c.args[0]
                for c in mock_unreg.call_args_list
                if c.args and getattr(c.args[0], "__name__", "") == "_stop_active_server"
            ]
            self.assertEqual(len(reg_stop), 1)
            self.assertEqual(len(unreg_stop), 1)
            self.assertIs(reg_stop[0], unreg_stop[0])
            self.assertEqual(len(seen_memmap), 1)
            self.assertTrue(seen_memmap[0].endswith(".f32"))
            self.assertEqual(glob.glob(os.path.join(td, "*.f32")), [])
            self.assertTrue(os.path.isfile(json_out))

            # 3b. Empty MemoryError() exception -> clean "FW_ERROR: MemoryError" (no trailing ": ") & .f32 cleaned up
            buf = io.StringIO()
            with patch("engine.asr_v2.decode_audio_16k", side_effect=MemoryError()), \
                 redirect_stdout(buf):
                rc_oom = asr_v2_runner.run_asr_v2_from_config(cfg)

            self.assertEqual(rc_oom, 1)
            out_lines = [ln.strip() for ln in buf.getvalue().splitlines() if ln.startswith("FW_ERROR:")]
            self.assertEqual(out_lines, ["FW_ERROR: MemoryError"])
            self.assertEqual(glob.glob(os.path.join(td, "*.f32")), [])

    def test_04_hardware_win32_commit_limit_and_psutil_clamping(self):
        gib = 1024 ** 3
        mib = 1024 ** 2

        def _make_fake_windll(avail_phys, total_page, avail_page, total_phys=16 * gib):
            def _global_mem(ptr):
                st = ctypes.cast(ptr, ctypes.POINTER(hardware._MEMORYSTATUSEX)).contents
                st.ullTotalPhys = total_phys
                st.ullAvailPhys = avail_phys
                st.ullTotalPageFile = total_page
                st.ullAvailPageFile = avail_page
                return 1

            return SimpleNamespace(kernel32=SimpleNamespace(GlobalMemoryStatusEx=_global_mem))

        # 4a. Commit limit exhausted (128 MiB) even with 8 GiB physical RAM -> reports 128 MiB
        fake_w_low_commit = _make_fake_windll(8 * gib, 16 * gib, 128 * mib)
        with patch.object(ctypes, "windll", fake_w_low_commit, create=True):
            tot, avail = hardware._win32_memory_status()
        self.assertEqual(tot, 16 * gib)
        self.assertEqual(avail, 128 * mib)

        # 4b. ullTotalPageFile == 0 ignores ullAvailPageFile == 0 and keeps ullAvailPhys
        fake_w_no_pf = _make_fake_windll(6 * gib, 0, 0)
        with patch.object(ctypes, "windll", fake_w_no_pf, create=True):
            _, avail_no_pf = hardware._win32_memory_status()
        self.assertEqual(avail_no_pf, 6 * gib)

        # 4c. On Windows, even when psutil reports 8.0 GiB physical available, get_available_ram_gb()
        # clamps to min(psutil, win32_commit_limit)
        fake_psutil = types.ModuleType("psutil")
        fake_psutil.virtual_memory = lambda: SimpleNamespace(available=8 * gib)
        with patch("engine.hardware.platform.system", return_value="Windows"), \
             patch.object(ctypes, "windll", fake_w_low_commit, create=True), \
             patch.dict(sys.modules, {"psutil": fake_psutil}):
            avail_gb = hardware.get_available_ram_gb()
        self.assertIsNotNone(avail_gb)
        self.assertAlmostEqual(avail_gb, 128.0 / 1024.0, places=4)

    def test_05_transcription_host_ram_oom_vs_gpu_vram_oom(self):
        # Host RAM OOM cases (must all return True, even with wcpp_vulkan/cuda_fw/Metal context)
        self.assertTrue(is_host_ram_oom_error("wcpp_vulkan runner failed (exit code 1): MemoryError"))
        self.assertTrue(is_host_ram_oom_error("wcpp_vulkan runner failed (exit code 1): std::bad_alloc"))
        self.assertTrue(
            is_host_ram_oom_error(
                "mlx runner failed (exit code 1): MemoryError\n[ASRv2] Apple Metal backend initialized"
            )
        )
        self.assertTrue(
            is_host_ram_oom_error(
                "cuda_fw runner failed (exit code 1): _ArrayMemoryError: Unable to allocate 226. MiB for an array with shape (59292267,) and data type float32"
            )
        )
        self.assertTrue(is_host_ram_oom_error("cpu_fw runner failed (exit code 1): MemoryError"))

        # GPU VRAM OOM cases (must all return False so GPU->CPU fallback stays active)
        self.assertFalse(
            is_host_ram_oom_error("cuda_fw runner failed (exit code 1): RuntimeError: CUDA error: std::bad_alloc")
        )
        self.assertFalse(
            is_host_ram_oom_error("cuda_fw runner failed (exit code 1): RuntimeError: CUDA error: unable to allocate 2.00 GiB")
        )
        self.assertFalse(
            is_host_ram_oom_error("cuda_fw runner failed (exit code 1): RuntimeError: CUDA failed with error out of memory")
        )
        self.assertFalse(
            is_host_ram_oom_error("wcpp_vulkan runner failed (exit code 1): ggml_vulkan: out of device memory")
        )
        self.assertFalse(
            is_host_ram_oom_error("wcpp_vulkan runner failed (exit code 1): ggml_vulkan: unable to allocate device buffer")
        )
        self.assertFalse(is_host_ram_oom_error("RuntimeError: CUDA out of memory. Tried to allocate 2.00 GiB"))

        with tempfile.TemporaryDirectory() as td:
            wav = os.path.join(td, "in.wav")
            _write_pcm16_wav(wav, np.zeros(1600, dtype=np.int16))

            eng = AudioEngine.__new__(AudioEngine)
            eng.os_doc = MagicMock()
            eng.os_doc.is_mac = False
            eng.os_doc.is_win = False
            eng.os_doc.is_linux = True
            eng.os_doc.bin_dir = td
            eng.os_doc.install_dir = td
            eng.os_doc.get_temp_folder.return_value = td
            eng.os_doc.get_short_path.side_effect = lambda p: p
            eng.os_doc.get_subprocess_kwargs.return_value = {}
            eng.os_doc.get_optimal_whisper_threading.return_value = {
                "env_threads": 2,
                "cpu_threads": 2,
                "workers": 1,
                "reason": "test",
            }
            eng.models_dir = td
            eng.libs_dir = td
            eng.ffmpeg_cmd = "ffmpeg"
            eng._get_python_executable = lambda: sys.executable
            eng._has_faster_whisper = lambda: True
            eng.check_model_exists = lambda *a, **kw: True
            eng.is_cuda_functional = lambda: (True, "ok")
            eng._get_available_ram_gb = lambda: 0.4

            class _FakeProc:
                def __init__(self, lines, rc):
                    self.stdout = io.StringIO("\n".join(lines) + "\n")
                    self.returncode = rc
                    self.pid = 99999

                def poll(self):
                    return self.returncode

                def wait(self, timeout=None):
                    return self.returncode

            # 5a. cuda_fw host _ArrayMemoryError -> raises LowMemoryError immediately, NEVER calls cpu_fw
            called_backends = []
            orig_run = eng.run_whisper

            def _spy_run(*args, **kwargs):
                called_backends.append(kwargs.get("backend_override"))
                return orig_run(*args, **kwargs)

            oom_lines = [
                "FW_ERROR: _ArrayMemoryError: Unable to allocate 226. MiB for an array with shape (59292267,) and data type float32"
            ]
            with patch("engine.transcription.subprocess.Popen", return_value=_FakeProc(oom_lines, 1)), \
                 patch.object(eng, "run_whisper", side_effect=_spy_run):
                with self.assertRaises(LowMemoryError):
                    eng.run_whisper(wav, "large-v3", "en", False, "GPU", "int8", backend_override="cuda_fw")
            self.assertEqual(called_backends, ["cuda_fw"])

            # 5b. cuda_fw GPU VRAM OOM -> STILL triggers cpu_fw fallback!
            called_backends.clear()
            eng._get_available_ram_gb = lambda: 6.0

            def _popen_vram(*args, **kwargs):
                if len(called_backends) == 1:
                    return _FakeProc(["FW_ERROR: RuntimeError: CUDA failed with error out of memory"], 1)
                # Second call (cpu_fw) succeeds with empty json
                with open(os.path.join(td, "in.json"), "w", encoding="utf-8") as jf:
                    jf.write('{"segments": []}')
                return _FakeProc(["Transcription Done."], 0)

            with patch("engine.transcription.subprocess.Popen", side_effect=_popen_vram), \
                 patch.object(eng, "run_whisper", side_effect=_spy_run):
                res = eng.run_whisper(wav, "large-v3", "en", False, "GPU", "int8", backend_override="cuda_fw")
            self.assertEqual(called_backends, ["cuda_fw", "cpu_fw"])
            self.assertTrue(str(res).endswith("in.json"))
            os.remove(os.path.join(td, "in.json"))

            # 5c. cpu_fw bare MemoryError -> raises LowMemoryError (not None)
            with patch("engine.transcription.subprocess.Popen", return_value=_FakeProc(["FW_ERROR: MemoryError"], 1)):
                with self.assertRaises(LowMemoryError):
                    eng.run_whisper(wav, "large-v3", "en", False, "CPU", "int8", backend_override="cpu_fw")

            # 5d. wcpp_vulkan host MemoryError -> raises LowMemoryError WITHOUT falling back to CPU
            called_backends.clear()
            with patch("engine.transcription.subprocess.Popen", return_value=_FakeProc(["FW_ERROR: MemoryError"], 1)), \
                 patch.object(eng, "run_whisper", side_effect=_spy_run):
                with self.assertRaises(LowMemoryError):
                    eng.run_whisper(wav, "large-v3", "en", False, "GPU", "fp16", backend_override="wcpp_vulkan")
            self.assertEqual(called_backends, ["wcpp_vulkan"])

    def test_06_analysis_worker_filters_host_ram_oom_from_crash_reports(self):
        self.assertFalse(is_technical_analysis_error(LowMemoryError("low ram")))
        self.assertFalse(is_technical_analysis_error(MemoryError()))
        self.assertFalse(
            is_technical_analysis_error(
                RuntimeError("_ArrayMemoryError: Unable to allocate 226. MiB for an array")
            )
        )
        self.assertFalse(
            is_technical_analysis_error(RuntimeError("Unable to allocate 226. MiB for an array"))
        )
        self.assertTrue(is_technical_analysis_error(RuntimeError("Unable to allocate port 8080")))
        self.assertTrue(is_technical_analysis_error(RuntimeError("CUDA error: unable to allocate 2.0 GiB")))
        self.assertTrue(is_technical_analysis_error(KeyError("missing_key")))
        self.assertTrue(is_technical_analysis_error(RuntimeError("unexpected internal bug")))

    def test_07_token_boundary_gpu_markers_and_run_whisper_routing(self):
        # Substrings inside normal English words must NOT suppress host RAM OOM classification
        false_positive_words = (
            "timestamps",
            "samples",
            "dumps",
            "ownership",
            "chip",
            "relationship",
            "metallic",
            "barracuda",
            "hippo",
        )
        for word in false_positive_words:
            with self.subTest(word=word):
                self.assertTrue(
                    is_host_ram_oom_error(f"cuda_fw runner failed (exit code 1): Cannot allocate memory while building {word}")
                )
                self.assertTrue(
                    is_host_ram_oom_error(f"std::bad_alloc during buffer {word} transfer")
                )

        # Real GPU/device markers (standalone, underscore/dot/colon delimited, or API-prefixed) MUST return False
        real_gpu_markers = (
            "mps",
            "mps:0",
            "torch.mps",
            "torch_mps",
            "mps_graph",
            "hip",
            "ggml_hip",
            "hipErrorOutOfMemory",
            "hipblas",
            "ggml_metal",
            "apple metal",
            "cudaErrorMemoryAllocation",
            "cudamalloc",
            "cublasCreate",
            "cudnn",
            "ggml_vulkan",
            "opencl",
            "rocm",
            "vram",
            "gpu memory",
            "device memory",
            "out of memory on device",
        )
        for marker in real_gpu_markers:
            with self.subTest(marker=marker):
                self.assertFalse(
                    is_host_ram_oom_error(f"RuntimeError: Cannot allocate memory ({marker})")
                )

        with tempfile.TemporaryDirectory() as td:
            wav = os.path.join(td, "in.wav")
            _write_pcm16_wav(wav, np.zeros(1600, dtype=np.int16))

            eng = AudioEngine.__new__(AudioEngine)
            eng.os_doc = MagicMock()
            eng.os_doc.is_mac = False
            eng.os_doc.is_win = False
            eng.os_doc.is_linux = True
            eng.os_doc.bin_dir = td
            eng.os_doc.install_dir = td
            eng.os_doc.get_temp_folder.return_value = td
            eng.os_doc.get_short_path.side_effect = lambda p: p
            eng.os_doc.get_subprocess_kwargs.return_value = {}
            eng.os_doc.get_optimal_whisper_threading.return_value = {
                "env_threads": 2,
                "cpu_threads": 2,
                "workers": 1,
                "reason": "test",
            }
            eng.models_dir = td
            eng.libs_dir = td
            eng.ffmpeg_cmd = "ffmpeg"
            eng._get_python_executable = lambda: sys.executable
            eng._has_faster_whisper = lambda: True
            eng.check_model_exists = lambda *a, **kw: True
            eng.is_cuda_functional = lambda: (True, "ok")
            eng._get_available_ram_gb = lambda: 0.4

            class _FakeProc:
                def __init__(self, lines, rc, pid=98765):
                    self.stdout = io.StringIO("\n".join(lines) + "\n")
                    self.returncode = rc
                    self.pid = pid

                def poll(self):
                    return self.returncode

                def wait(self, timeout=None):
                    return self.returncode

            called_backends = []
            orig_run = eng.run_whisper

            def _spy_run(*args, **kwargs):
                called_backends.append(kwargs.get("backend_override"))
                return orig_run(*args, **kwargs)

            for err_line in (
                "FW_ERROR: Cannot allocate memory while building timestamps",
                "FW_ERROR: std::bad_alloc during buffer ownership transfer",
            ):
                called_backends.clear()
                with patch("engine.transcription.subprocess.Popen", return_value=_FakeProc([err_line], 1)), \
                     patch.object(eng, "run_whisper", side_effect=_spy_run):
                    with self.assertRaises(LowMemoryError):
                        eng.run_whisper(wav, "large-v3", "en", False, "GPU", "int8", backend_override="cuda_fw")
                self.assertEqual(called_backends, ["cuda_fw"])

    def test_08_run_whisper_finally_cleans_orphan_f32_for_subprocess_pid(self):
        with tempfile.TemporaryDirectory() as td:
            wav = os.path.join(td, "in.wav")
            _write_pcm16_wav(wav, np.zeros(1600, dtype=np.int16))
            orphan_pid = 54321
            other_pid = 54322
            orphan_f32 = os.path.join(td, f"bw_asr_pcm_{orphan_pid}_123456.f32")
            other_f32 = os.path.join(td, f"bw_asr_pcm_{other_pid}_123456.f32")
            for p in (orphan_f32, other_f32):
                with open(p, "wb") as f:
                    f.write(b"\x00" * 16)

            eng = AudioEngine.__new__(AudioEngine)
            eng.os_doc = MagicMock()
            eng.os_doc.is_mac = False
            eng.os_doc.is_win = False
            eng.os_doc.is_linux = True
            eng.os_doc.bin_dir = td
            eng.os_doc.install_dir = td
            eng.os_doc.get_temp_folder.return_value = td
            eng.os_doc.get_short_path.side_effect = lambda p: p
            eng.os_doc.get_subprocess_kwargs.return_value = {}
            eng.os_doc.get_optimal_whisper_threading.return_value = {
                "env_threads": 2,
                "cpu_threads": 2,
                "workers": 1,
                "reason": "test",
            }
            eng.models_dir = td
            eng.libs_dir = td
            eng.ffmpeg_cmd = "ffmpeg"
            eng._get_python_executable = lambda: sys.executable
            eng._has_faster_whisper = lambda: True
            eng.check_model_exists = lambda *a, **kw: True
            eng.is_cuda_functional = lambda: (True, "ok")
            eng._get_available_ram_gb = lambda: 6.0

            class _FakeKilledProc:
                def __init__(self):
                    self.stdout = io.StringIO("")
                    self.returncode = -9
                    self.pid = orphan_pid

                def poll(self):
                    return self.returncode

                def wait(self, timeout=None):
                    return self.returncode

            with patch("engine.transcription.subprocess.Popen", return_value=_FakeKilledProc()):
                eng.run_whisper(wav, "tiny", "en", False, "CPU", "int8", backend_override="cpu_fw")

            self.assertFalse(os.path.exists(orphan_f32))
            self.assertTrue(os.path.exists(other_f32))

    def test_09_runner_registers_cleanup_before_decode_and_handles_sigterm(self):
        with tempfile.TemporaryDirectory() as td:
            wav16 = os.path.join(td, "sample.wav")
            _write_pcm16_wav(wav16, np.zeros(16000, dtype=np.int16), sr=16000, channels=1)
            json_out = os.path.join(td, "out.json")
            cfg = asr_v2_runner.build_runner_config(
                backend="cpu_fw",
                audio_path=wav16,
                json_path=json_out,
                models_dir=td,
                libs_dir="",
                bin_dir="",
                src_dir=SRC_DIR,
                install_dir="",
                model_size="tiny",
                lang="en",
                fw_device="cpu",
                compute_type="int8",
                initial_prompt_str="",
                hotwords_str="",
                optimal_cpu_threads=2,
                model_cpu_threads=2,
                worker_cnt=1,
                is_mac=False,
            )

            # 9a. Ordering check + simulated SIGTERM mid-decode cleans partial .f32 & restores handlers
            events = []
            installed_handlers = {}
            orig_term = signal.getsignal(signal.SIGTERM)
            orig_int = signal.getsignal(signal.SIGINT)
            orig_signal = signal.signal

            def _spy_atexit_reg(fn):
                events.append("atexit.register")

            def _spy_signal(sig, handler):
                if sig in (signal.SIGTERM, signal.SIGINT):
                    events.append(f"signal:{sig.name}")
                    installed_handlers[sig] = handler
                return orig_signal(sig, handler)

            def _mid_decode_sigterm(path, ffmpeg_cmd=None, memmap_path=None):
                events.append("decode_audio_16k")
                with open(memmap_path, "wb") as f:
                    f.write(b"\x00" * 1024)
                # Invoke the registered SIGTERM handler directly (raises SystemExit(1))
                installed_handlers[signal.SIGTERM](signal.SIGTERM, None)

            with patch("engine.asr_v2_runner.atexit.register", side_effect=_spy_atexit_reg), \
                 patch("engine.asr_v2_runner.atexit.unregister"), \
                 patch("engine.asr_v2_runner.signal.signal", side_effect=_spy_signal), \
                 patch("engine.asr_v2.decode_audio_16k", side_effect=_mid_decode_sigterm):
                with self.assertRaises(SystemExit) as ctx:
                    asr_v2_runner.run_asr_v2_from_config(cfg)

            self.assertEqual(ctx.exception.code, 1)
            self.assertLess(events.index("atexit.register"), events.index("decode_audio_16k"))
            self.assertLess(events.index("signal:SIGTERM"), events.index("decode_audio_16k"))
            self.assertLess(events.index("signal:SIGINT"), events.index("decode_audio_16k"))
            self.assertEqual(glob.glob(os.path.join(td, "*.f32")), [])
            self.assertEqual(signal.getsignal(signal.SIGTERM), orig_term)
            self.assertEqual(signal.getsignal(signal.SIGINT), orig_int)

            # 9b. Real OS SIGTERM in a short-lived subprocess mid-decode removes partial .f32
            if os.name != "nt":
                sub_code = (
                    "import os, sys, threading, types\n"
                    f"sys.path.insert(0, {SRC_DIR!r})\n"
                    "import numpy as np\n"
                    "from engine import asr_v2_runner\n"
                    "stub = types.ModuleType('engine.asr_v2')\n"
                    "def _stub_decode(path, ffmpeg_cmd=None, memmap_path=None):\n"
                    "    with open(memmap_path, 'wb') as f: f.write(b'\\x00' * 4096)\n"
                    "    print('READY:' + memmap_path, flush=True)\n"
                    "    threading.Event().wait(5.0)\n"
                    "    return np.zeros(0, dtype=np.float32)\n"
                    "stub.decode_audio_16k = _stub_decode\n"
                    "stub.close_audio_memmap = lambda arr, mp=None: (mp and os.path.exists(mp) and os.remove(mp))\n"
                    "for _n in ('build_silero_vad_chunks','compute_speech_rms_p85','Wav2Vec2OnnxAligner',"
                    "'ensure_onnx_aligner_model','apply_whisper_bias_compensation','find_uncovered_vad_gaps',"
                    "'detect_hallucination_loop_spans','filter_phantom_and_unintelligible_segment',"
                    "'dedup_phantom_echo_words','normalize_language_code'):\n"
                    "    setattr(stub, _n, lambda *a, **k: None)\n"
                    "sys.modules['engine.asr_v2'] = stub\n"
                    f"cfg = {cfg!r}\n"
                    "sys.exit(asr_v2_runner.run_asr_v2_from_config(cfg))\n"
                )
                proc = subprocess.Popen(
                    [sys.executable, "-u", "-c", sub_code],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                try:
                    ready_line = ""
                    for ln in iter(proc.stdout.readline, ""):
                        if ln.startswith("READY:"):
                            ready_line = ln.strip()
                            break
                    self.assertTrue(ready_line.startswith("READY:"), f"unexpected output: {ready_line!r}")
                    mm_file = ready_line[len("READY:"):]
                    self.assertTrue(os.path.isfile(mm_file))
                    os.kill(proc.pid, signal.SIGTERM)
                    rc = proc.wait(timeout=3)
                    self.assertEqual(rc, 1)
                    self.assertFalse(os.path.exists(mm_file))
                    self.assertEqual(glob.glob(os.path.join(td, "*.f32")), [])
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=2)
                    if proc.stdout is not None:
                        proc.stdout.close()
                    if proc.stderr is not None:
                        proc.stderr.close()

    def test_10_dynamic_memmap_disk_threshold_and_baseexception_cleanup(self):
        mib = 1024 ** 2
        gib = 1024 ** 3

        with tempfile.TemporaryDirectory() as td:
            # 10a. Helper formula checks
            wav_path = os.path.join(td, "long.wav")
            mp4_path = os.path.join(td, "video.mp4")
            three_hours_frames = 3 * 3600 * 16000
            expected_3h_f32 = three_hours_frames * 4  # ~659.2 MiB
            req_3h = asr_v2._estimate_memmap_required_free_bytes(
                wav_path, 100 * mib, wave_meta=(1, 2, 16000, three_hours_frames)
            )
            self.assertEqual(req_3h, expected_3h_f32 + 256 * mib)  # ~915.2 MiB
            self.assertEqual(
                asr_v2._estimate_memmap_required_free_bytes(
                    wav_path, 10 * mib, wave_meta=(1, 2, 16000, 16000)
                ),
                512 * mib,
            )
            self.assertEqual(
                asr_v2._estimate_memmap_required_free_bytes(wav_path, 3_900_000_000),
                (3_900_000_000 // 3) + 256 * mib,
            )
            self.assertEqual(
                asr_v2._estimate_memmap_required_free_bytes(mp4_path, 4 * gib),
                512 * mib,
            )

            # 10b. 3-hour WAV header on 700 MiB free disk -> skips memmap upfront (no .f32 created)
            wav16 = os.path.join(td, "three_hour.wav")
            _write_pcm16_wav(wav16, np.zeros(1600, dtype=np.int16), sr=16000, channels=1)
            mm_p = os.path.join(td, "three_hour.f32")
            sample_pcm = np.zeros(1600, dtype=np.int16).tobytes()

            class _Fake3hWave:
                def __init__(self, *a, **k):
                    self._done = False
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False
                def getnchannels(self):
                    return 1
                def getsampwidth(self):
                    return 2
                def getframerate(self):
                    return 16000
                def getnframes(self):
                    return three_hours_frames
                def readframes(self, _n):
                    if self._done:
                        return b""
                    self._done = True
                    return sample_pcm

            fake_empty_arr = np.zeros(1600, dtype=np.float32)
            with patch("engine.asr_v2.wave.open", side_effect=_Fake3hWave), \
                 patch("engine.asr_v2.shutil.disk_usage", return_value=SimpleNamespace(free=700 * mib)), \
                 patch("engine.asr_v2.np.empty", return_value=fake_empty_arr):
                out_700 = asr_v2.decode_audio_16k(wav16, ffmpeg_cmd="nonexistent_ffmpeg_xyz", memmap_path=mm_p)
            self.assertNotIsInstance(out_700, np.memmap)
            self.assertFalse(os.path.exists(mm_p))

            # 10c. Same 3-hour WAV on 1.5 GiB free disk -> uses memmap
            with patch("engine.asr_v2.wave.open", side_effect=_Fake3hWave), \
                 patch("engine.asr_v2.shutil.disk_usage", return_value=SimpleNamespace(free=int(1.5 * gib))):
                out_1500 = asr_v2.decode_audio_16k(wav16, ffmpeg_cmd="nonexistent_ffmpeg_xyz", memmap_path=mm_p)
            self.assertIsInstance(out_1500, np.memmap)
            asr_v2.close_audio_memmap(out_1500, mm_p)

            # 10d. Huge >= 3.8 GiB WAV on 1 GiB free disk -> skips memmap (calls FFmpeg pipe:1)
            huge_wav = os.path.join(td, "huge.wav")
            with open(huge_wav, "wb") as f:
                f.write(b"fake")
            ff_targets = []
            expected_ff = np.array([0.1, -0.2, 0.3, -0.4], dtype=np.float32)
            real_getsize = os.path.getsize

            def _spy_ff(cmd, **kw):
                ff_targets.append(cmd[-1])
                if cmd[-1] == "pipe:1":
                    return SimpleNamespace(returncode=0, stdout=expected_ff.tobytes(), stderr=b"")
                with open(cmd[-1], "wb") as mf:
                    mf.write(expected_ff.tobytes())
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            def _fake_getsize_huge(p):
                if os.path.abspath(p) == os.path.abspath(huge_wav):
                    return 3_900_000_000
                return real_getsize(p)

            with patch("engine.asr_v2.os.path.getsize", side_effect=_fake_getsize_huge), \
                 patch("engine.asr_v2.shutil.disk_usage", return_value=SimpleNamespace(free=1 * gib)), \
                 patch("engine.asr_v2.subprocess.run", side_effect=_spy_ff):
                out_huge = asr_v2.decode_audio_16k(huge_wav, ffmpeg_cmd="ffmpeg", memmap_path=mm_p)
            self.assertEqual(ff_targets, ["pipe:1"])
            self.assertNotIsInstance(out_huge, np.memmap)

            # 10e. 4 GiB .mp4 on 1 GiB free disk -> uses memmap (floor 512 MiB)
            big_mp4 = os.path.join(td, "movie.mp4")
            with open(big_mp4, "wb") as f:
                f.write(b"fake")
            ff_targets.clear()

            def _fake_getsize_mp4(p):
                if os.path.abspath(p) == os.path.abspath(big_mp4):
                    return 4 * gib
                return real_getsize(p)

            with patch("engine.asr_v2.os.path.getsize", side_effect=_fake_getsize_mp4), \
                 patch("engine.asr_v2.shutil.disk_usage", return_value=SimpleNamespace(free=1 * gib)), \
                 patch("engine.asr_v2.subprocess.run", side_effect=_spy_ff):
                out_mp4 = asr_v2.decode_audio_16k(big_mp4, ffmpeg_cmd="ffmpeg", memmap_path=mm_p)
            self.assertEqual(ff_targets, [mm_p])
            self.assertIsInstance(out_mp4, np.memmap)
            asr_v2.close_audio_memmap(out_mp4, mm_p)

            # 10f. KeyboardInterrupt / SystemExit inside all 3 memmap paths cleans up partial .f32 & re-raises
            for exc_cls in (KeyboardInterrupt, SystemExit):
                # Path 1: 16kHz WAV
                def _abort_open(*a, **k):
                    with open(mm_p, "wb") as pf:
                        pf.write(b"\x00" * 16)
                    raise exc_cls(1)

                with patch("engine.asr_v2.np.frombuffer", side_effect=_abort_open):
                    with self.assertRaises(exc_cls):
                        asr_v2.decode_audio_16k(wav16, ffmpeg_cmd="nonexistent_ffmpeg_xyz", memmap_path=mm_p)
                self.assertFalse(os.path.exists(mm_p))

                # Path 2: FFmpeg
                def _abort_ff(cmd, **kw):
                    with open(cmd[-1], "wb") as pf:
                        pf.write(b"\x00" * 16)
                    raise exc_cls(1)

                with patch("engine.asr_v2.subprocess.run", side_effect=_abort_ff):
                    with self.assertRaises(exc_cls):
                        asr_v2.decode_audio_16k(big_mp4, ffmpeg_cmd="ffmpeg", memmap_path=mm_p)
                self.assertFalse(os.path.exists(mm_p))

                # Path 3: 48kHz resample WAV
                wav48 = os.path.join(td, "r48.wav")
                _write_pcm16_wav(wav48, np.zeros(4800, dtype=np.int16), sr=48000, channels=1)
                with patch("engine.asr_v2._resample_wave_chunk", side_effect=_abort_open):
                    with self.assertRaises(exc_cls):
                        asr_v2.decode_audio_16k(wav48, ffmpeg_cmd="nonexistent_ffmpeg_xyz", memmap_path=mm_p)
                self.assertFalse(os.path.exists(mm_p))


if __name__ == "__main__":
    unittest.main()
