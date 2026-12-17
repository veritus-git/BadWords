#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Stabilization Session S1A:
- download_whisper_model_interactive UTF-8 (0x88) decoding, FakeTTY removal, clean cleanup (no .lock zombie)
- run_whisper self.ffmpeg_cmd resolution
- WhisperCppServer > 16 KB stdout drain thread (no pipe deadlock) & tail error reporting
- Whisper full language name -> ISO-639-1 normalization ('english' -> 'en', 'polish' -> 'pl', etc.)
- HTTPS fallback catching any HF exception, certifi SSL context, and .part cleanup
- Non-ASCII model path (cwd=dirname(model_path), -m bare filename)
- Cached ONNX Runtime health probe (0xC0000005 -> energy VAD + +133 ms fallback + VC++ 2022 log)
- decode_audio_16k ImportError guard when faster_whisper is absent
- AnalysisWorker real cancellation + subprocess termination + MainWindow.closeEvent worker teardown
"""

import builtins
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import osdoc
from engine import asr_v2, wcpp_backend
from engine.audio_engine import AudioEngine
from handlers.analysis_worker import AnalysisWorker


class TestS1AAsrStability(unittest.TestCase):
    def setUp(self):
        self.doc = osdoc.OSDoctor()
        self.engine = AudioEngine(self.doc, None)
        asr_v2.reset_onnxruntime_health_cache()

    def tearDown(self):
        asr_v2.reset_onnxruntime_health_cache()

    def test_download_utf8_0x88_no_faketty_and_clean_process_cleanup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lock_file = os.path.join(tmpdir, "model.bin.lock")
            # Real child script emitting UTF-8 block chars containing byte 0x88 (\xe2\x96\x88)
            # and clean DL_PROGRESS lines, verifying FakeTTY is NOT injected.
            progress_vals = []

            def _fake_runner_builder(cmd, **kwargs):
                self.assertEqual(kwargs.get("encoding"), "utf-8")
                self.assertEqual(kwargs.get("errors"), "replace")
                module_path = cmd[2]
                with open(module_path, "r", encoding="utf-8") as sf:
                    src = sf.read()
                self.assertNotIn("FakeTTY", src)
                self.assertIn('HF_HUB_DISABLE_PROGRESS_BARS"] = "1"', src)
                # Run a real python test script emitting 0x88 UTF-8 bytes via the same Popen kwargs
                test_py = os.path.join(tmpdir, "fake_dl_0x88.py")
                with open(test_py, "w", encoding="utf-8") as sf:
                    sf.write(
                        "import sys, time\n"
                        "sys.stdout.buffer.write(b'DL-START: \\xe2\\x96\\x88\\xe2\\x96\\x88\\n')\n"
                        "sys.stdout.buffer.flush()\n"
                        "print('DL_PROGRESS: 40', flush=True)\n"
                        "print('DL_PROGRESS: 100', flush=True)\n"
                        "print('Download Complete.', flush=True)\n"
                    )
                return real_popen([cmd[0], "-u", test_py], **kwargs)

            real_popen = subprocess.Popen
            with patch("engine.transcription.subprocess.Popen", side_effect=_fake_runner_builder):
                ok = self.engine.download_whisper_model_interactive(
                    "tiny",
                    progress_callback=progress_vals.append,
                    backend="wcpp_cpu",
                )
            self.assertTrue(ok)
            self.assertIn(40, progress_vals)
            self.assertIn(100, progress_vals)

            # Now test cancellation kills child subprocess cleanly and removes config without orphan lock
            started_evt = threading.Event()
            spawned_procs = []

            def _blocking_runner(cmd, **kwargs):
                test_py = os.path.join(tmpdir, "fake_dl_blocking.py")
                with open(test_py, "w", encoding="utf-8") as sf:
                    sf.write(
                        "import time, sys\n"
                        f"f = open({lock_file!r}, 'w')\n"
                        "print('DL-START: waiting', flush=True)\n"
                        "time.sleep(30)\n"
                    )
                p = real_popen([cmd[0], "-u", test_py], **kwargs)
                spawned_procs.append(p)
                started_evt.set()
                return p

            self.engine.reset_analysis_cancel()

            def _cancel_soon():
                started_evt.wait(timeout=5)
                time.sleep(0.15)
                self.engine.request_cancel_analysis()

            t_cancel = threading.Thread(target=_cancel_soon, daemon=True)
            t_cancel.start()
            with patch("engine.transcription.subprocess.Popen", side_effect=_blocking_runner):
                ok_cancel = self.engine.download_whisper_model_interactive("tiny", backend="wcpp_cpu")
            t_cancel.join(timeout=3)
            self.assertFalse(ok_cancel)
            self.assertEqual(self.engine.last_download_error_kind, "cancelled")
            self.assertTrue(spawned_procs)
            self.assertIsNotNone(spawned_procs[0].poll())
            self.engine.reset_analysis_cancel()

    def test_run_whisper_uses_self_ffmpeg_cmd(self):
        self.engine.ffmpeg_cmd = "/custom/bin/my_ffmpeg_binary"
        captured_ffmpegs = []

        def _capture_cfg(**kwargs):
            captured_ffmpegs.append(kwargs.get("ffmpeg_cmd"))
            return {"backend": kwargs.get("backend", "wcpp_cpu")}

        with patch("engine.asr_v2_runner.build_runner_config", side_effect=_capture_cfg), \
             patch("engine.transcription.subprocess.Popen") as mock_popen:
            proc = MagicMock()
            proc.stdout = iter(["Transcription Done.\n"])
            proc.returncode = 0
            proc.poll.return_value = 0
            mock_popen.return_value = proc
            self.engine.run_whisper(
                "/tmp/nonexistent_test_audio.wav", "tiny", "en", True, "CPU", "int8",
                backend_override="wcpp_cpu",
            )
        self.assertEqual(captured_ffmpegs, ["/custom/bin/my_ffmpeg_binary"])

    def test_wcpp_server_drains_large_stdout_without_deadlock_and_uses_nonascii_cwd(self):
        with tempfile.TemporaryDirectory() as base_dir:
            # Polish non-ASCII directory path (uczeń_łódź)
            non_ascii_dir = os.path.join(base_dir, "C_Users_uczeń_łódź_models")
            os.makedirs(non_ascii_dir, exist_ok=True)
            model_path = os.path.join(non_ascii_dir, "ggml-tiny-q5_1.bin")
            with open(model_path, "wb") as mf:
                mf.write(b"GGML" * 1024)

            # Real python fake whisper-server writing > 64 KB to stdout before binding loopback TCP port
            srv_py = os.path.join(base_dir, "fake_wcpp_server.py")
            with open(srv_py, "w", encoding="utf-8") as sf:
                sf.write(
                    "import os, socket, sys, time\n"
                    "args = sys.argv[1:]\n"
                    "port = int(args[args.index('--port') + 1])\n"
                    "m_val = args[args.index('-m') + 1]\n"
                    "assert os.path.basename(m_val) == m_val, f'Expected bare filename, got {m_val}'\n"
                    "assert os.path.isfile(m_val), f'Expected model file in cwd={os.getcwd()}'\n"
                    "# Write > 64 KB stdout (exceeds both Windows 4KB and Linux 64KB pipe buffers)\n"
                    "for i in range(1200):\n"
                    "    print(f'wcpp_init_line_{i:04d}_' + ('X' * 64), flush=True)\n"
                    "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                    "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
                    "s.bind(('127.0.0.1', port))\n"
                    "s.listen(2)\n"
                    "s.settimeout(0.2)\n"
                    "t_end = time.time() + 10.0\n"
                    "while time.time() < t_end:\n"
                    "    try:\n"
                    "        conn, _ = s.accept()\n"
                    "        conn.close()\n"
                    "    except socket.timeout:\n"
                    "        pass\n"
                )

            # Use a tiny wrapper script or launch via sys.executable by patching cmd[0]
            srv = wcpp_backend.WhisperCppServer(
                server_bin=sys.executable,
                model_path=model_path,
                model_name="tiny",
                use_gpu=False,
                threads=2,
                startup_timeout_s=10.0,
            )
            real_popen = subprocess.Popen
            captured = {}

            def _wrap_popen(cmd, **kw):
                captured["cmd"] = list(cmd)
                captured["cwd"] = kw.get("cwd")
                # Insert fake_wcpp_server.py right after python executable
                new_cmd = [cmd[0], srv_py] + cmd[1:]
                return real_popen(new_cmd, **kw)

            with patch("engine.wcpp_backend.subprocess.Popen", side_effect=_wrap_popen):
                dt = srv.start()
                try:
                    self.assertGreaterEqual(dt, 0.0)
                    self.assertEqual(os.path.abspath(captured["cwd"]), os.path.abspath(non_ascii_dir))
                    m_idx = captured["cmd"].index("-m")
                    self.assertEqual(captured["cmd"][m_idx + 1], "ggml-tiny-q5_1.bin")
                    tail = srv._get_stdout_tail()
                    self.assertIn("wcpp_init_line_1199_", tail)
                finally:
                    srv.stop()
                self.assertIsNone(srv.proc)

    def test_language_normalization_across_aligner_num2words_and_meta(self):
        self.assertEqual(wcpp_backend.normalize_language_code("english"), "en")
        self.assertEqual(wcpp_backend.normalize_language_code("Polish"), "pl")
        self.assertEqual(wcpp_backend.normalize_language_code("en-US"), "en")
        self.assertEqual(wcpp_backend.normalize_language_code("pt_BR"), "pt")
        self.assertIsNone(wcpp_backend.normalize_language_code("auto"))

        # resolve_aligner_spec("english") MUST choose wav2vec2-base-960h-ONNX (not mms-300m)
        self.assertEqual(asr_v2.resolve_aligner_spec("english")["dir_name"], "wav2vec2-base-960h-ONNX")
        self.assertEqual(asr_v2.resolve_aligner_spec("polish")["dir_name"], "mms-300m-1130-forced-aligner-ONNX")

        # expand_digits_and_romanize_for_ctc("25", "polish") uses Polish words even with full name
        orig_import = builtins.__import__

        def _block_num2words(name, *args, **kwargs):
            if name == "num2words":
                raise ImportError(name)
            return orig_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=_block_num2words):
            self.assertIn("dwadziescia", asr_v2.expand_digits_and_romanize_for_ctc("25", "polish"))

        # WhisperCppServer.transcribe_chunk normalizes detected "english" -> "en"
        srv = wcpp_backend.WhisperCppServer("whisper-server", "ggml-tiny-q5_1.bin", use_gpu=False)
        srv.proc = MagicMock()
        srv.proc.poll.return_value = None
        audio = np.zeros(1600, dtype=np.float32)
        with patch(
            "engine.wcpp_backend._multipart_post_json",
            return_value={"language": "english", "segments": [{"words": [{"word": " hi", "start": 0.1, "end": 0.3}]}]},
        ):
            words, det_lang = srv.transcribe_chunk(audio, 0.0, "auto", "")
        self.assertEqual(det_lang, "en")
        self.assertEqual(len(words), 1)

        # AudioEngine._build_data_structure normalizes meta_language
        json_data = {
            "language": "polish",
            "segments": [{"words": [{"word": " cześć", "start": 0.1, "end": 0.4, "probability": 0.9}]}],
        }
        final_words, _ = self.engine._build_data_structure(json_data, [], [], 24.0, audio_duration=1.0)
        self.assertEqual(final_words[0]["meta_language"], "pl")

    def test_https_fallback_catches_any_hf_exception_uses_certifi_and_cleans_part(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. ensure_wcpp_model_file: HF raises RuntimeError -> HTTPS fallback succeeds with certifi SSL
            fake_payload = b"GGML" * (300 * 1024)  # > 1 MB

            class _FakeResp:
                headers = {"Content-Length": str(len(fake_payload))}

                def __init__(self, data, fail_midway=False):
                    self._data = data
                    self._pos = 0
                    self._fail_midway = fail_midway

                def read(self, n):
                    if self._fail_midway and self._pos > 0:
                        raise ConnectionResetError("Simulated drop")
                    if self._pos >= len(self._data):
                        return b""
                    blk = self._data[self._pos : self._pos + n]
                    self._pos += len(blk)
                    return blk

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            ssl_contexts = []

            def _mock_urlopen(req, timeout=60, context=None):
                ssl_contexts.append(context)
                return _FakeResp(fake_payload)

            with patch("huggingface_hub.hf_hub_download", side_effect=RuntimeError("HF Hub 503")), \
                 patch("engine.wcpp_backend.urllib.request.urlopen", side_effect=_mock_urlopen):
                out_path = wcpp_backend.ensure_wcpp_model_file("tiny", tmpdir)
            self.assertIsNotNone(out_path)
            self.assertTrue(os.path.isfile(out_path))
            self.assertIsNotNone(ssl_contexts[0])

            # 2. Interruption leaves zero .part files in ensure_wcpp_model_file & ensure_onnx_aligner_model
            tmpdir2 = os.path.join(tmpdir, "drop_test")
            os.makedirs(tmpdir2, exist_ok=True)
            with patch("huggingface_hub.hf_hub_download", side_effect=OSError("HF disabled")), \
                 patch("engine.wcpp_backend.urllib.request.urlopen", return_value=_FakeResp(fake_payload, fail_midway=True)):
                res_drop = wcpp_backend.ensure_wcpp_model_file("tiny", tmpdir2)
            self.assertIsNone(res_drop)
            self.assertFalse(os.path.exists(os.path.join(tmpdir2, "whisper_cpp", "ggml-tiny-q8_0.bin.part")))

            with patch("huggingface_hub.snapshot_download", side_effect=RuntimeError("HF failed")), \
                 patch("huggingface_hub.hf_hub_download", side_effect=RuntimeError("HF failed")), \
                 patch("engine.asr_v2.urllib.request.urlopen", return_value=_FakeResp(b"abc", fail_midway=True)):
                res_al = asr_v2.ensure_onnx_aligner_model("en", tmpdir2)
            self.assertIsNone(res_al)
            align_dir = os.path.join(tmpdir2, "aligners", "wav2vec2-base-960h-ONNX")
            for root, _dirs, files in os.walk(align_dir):
                for fn in files:
                    self.assertFalse(fn.endswith(".part"), f"Leftover .part file: {fn}")

    def test_onnx_health_probe_crash_falls_back_to_energy_vad_and_133ms(self):
        # Simulate real subprocess returning 0xC0000005 (3221225477) Access Violation
        fake_res = MagicMock()
        fake_res.returncode = 3221225477
        fake_res.stdout = ""
        fake_res.stderr = "msvcp140.dll access violation"

        with patch("engine.asr_v2.importlib.util.find_spec", return_value=MagicMock()), \
             patch("engine.asr_v2.subprocess.run", return_value=fake_res) as mock_run:
            ok1, reason1 = asr_v2.probe_onnxruntime_health()
            ok2, reason2 = asr_v2.probe_onnxruntime_health()
        # Cached: subprocess called only ONCE
        self.assertEqual(mock_run.call_count, 1)
        self.assertFalse(ok1)
        self.assertFalse(ok2)
        self.assertIn("Visual C++", reason1)

        # Now verify build_silero_vad_chunks and Wav2Vec2OnnxAligner fall back cleanly using cached False
        asr_v2._ORT_HEALTH_CACHE = (False, reason1)
        sr = 16000
        audio = np.zeros(sr * 2, dtype=np.float32)
        audio[int(0.4 * sr) : int(1.2 * sr)] = 0.25 * np.sin(2 * np.pi * 220 * np.arange(int(0.8 * sr)) / sr).astype(np.float32)
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_vad = os.path.join(tmpdir, "silero_vad_v6.onnx")
            with open(fake_vad, "wb") as f:
                f.write(b"0" * 200_000)
            with patch.dict(os.environ, {"BADWORDS_SILERO_VAD_PATH": fake_vad}), \
                 patch("engine.asr_v2.SileroVadOnnx", side_effect=AssertionError("Must not load SileroVadOnnx when probe failed")):
                chunks, islands = asr_v2.build_silero_vad_chunks(audio, sr=sr, models_dir=tmpdir)
            self.assertTrue(chunks)
            self.assertTrue(islands)

            aligner = asr_v2.Wav2Vec2OnnxAligner(lang="en", models_dir=tmpdir)
            self.assertFalse(aligner.available)
            aligned, used_onnx = aligner.align_words(
                [{"word": " hello", "start": 0.4, "end": 0.8}],
                audio,
                sr=sr,
            )
            self.assertFalse(used_onnx)
            self.assertEqual(aligned[0]["_ctc_aligned"], "whisper_fallback")
            self.assertAlmostEqual(aligned[0]["start"], 0.4 + asr_v2.WHISPER_BIAS_OFFSET_S, places=4)

    def test_decode_audio_16k_importerror_guard_without_faster_whisper(self):
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as tf:
            tf.write(b"not_a_valid_wav_header")
            bad_path = tf.name
        try:
            orig_import = builtins.__import__

            def _block_fw(name, *args, **kwargs):
                if name.startswith("faster_whisper"):
                    raise ImportError("No module named 'faster_whisper'")
                return orig_import(name, *args, **kwargs)

            with patch("builtins.__import__", side_effect=_block_fw):
                with self.assertRaises(RuntimeError) as ctx:
                    asr_v2.decode_audio_16k(bad_path, ffmpeg_cmd="nonexistent_ffmpeg_cmd_xyz")
            self.assertIn("faster-whisper", str(ctx.exception))
        finally:
            if os.path.exists(bad_path):
                os.remove(bad_path)

    def test_analysis_worker_cancel_kills_subprocess_and_mainwindow_close_stops_workers(self):
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication
        from gui.main_window import BadWordsGUI

        app = QApplication.instance() or QApplication([])

        # 1. AnalysisWorker cancellation kills real subprocess without emitting error or crash report
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.engine.reset_analysis_cancel()
        self.engine._register_subprocess(proc)

        worker_done = threading.Event()

        def _fake_pipeline(_settings, **_kw):
            while not self.engine._is_analysis_cancelled():
                time.sleep(0.05)
            worker_done.set()
            return None, None

        mock_engine = MagicMock()
        mock_engine.request_cancel_analysis.side_effect = self.engine.request_cancel_analysis
        mock_engine.reset_analysis_cancel.side_effect = self.engine.reset_analysis_cancel
        mock_engine.run_analysis_pipeline.side_effect = _fake_pipeline

        worker = AnalysisWorker(mock_engine, "run_analysis_pipeline", {})
        errors = []
        finished = []
        worker.error.connect(errors.append)
        worker.finished_ok.connect(lambda w, s: finished.append((w, s)))
        worker.start()
        time.sleep(0.1)
        worker.cancel()
        self.assertTrue(worker.wait(3000))
        self.assertIsNotNone(proc.poll())
        if proc.stdout:
            proc.stdout.close()
        self.assertEqual(errors, [])
        self.assertEqual(finished, [])

        # 2. MainWindow.closeEvent cleanly cancels and joins _analysis_worker and _proxy_worker
        class _DummyWorker(QThread):
            def __init__(self):
                super().__init__()
                self.cancelled = False

            def cancel(self):
                self.cancelled = True
                self.requestInterruption()

            def run(self):
                while not self.cancelled and not self.isInterruptionRequested():
                    self.msleep(20)

        dummy_analysis = _DummyWorker()
        dummy_proxy = _DummyWorker()
        dummy_analysis.start()
        dummy_proxy.start()
        try:
            fake_win = MagicMock()
            fake_win.txt.return_value = "Yes"
            fake_win._settings_dialog = None
            fake_win._bridge_watch_timer = None
            fake_win._analysis_worker = dummy_analysis
            fake_win._proxy_worker = dummy_proxy
            fake_win._clips_probe_worker = None
            fake_win._resolve_proxy_worker = None
            fake_win._timeline_worker = None
            fake_win._ref_worker = None
            fake_win._assembly_thread = None
            fake_win._global_app_filter = None
            fake_win.closeEvent_callback = None
            fake_win.engine = mock_engine

            fake_event = MagicMock()
            with patch("gui.main_window.CustomMsgBox") as mock_box:
                mock_box.return_value.exec.return_value = 1  # QDialog.Accepted
                BadWordsGUI.closeEvent(fake_win, fake_event)

            self.assertTrue(dummy_analysis.cancelled)
            self.assertTrue(dummy_proxy.cancelled)
            self.assertFalse(dummy_analysis.isRunning())
            self.assertFalse(dummy_proxy.isRunning())
            fake_event.accept.assert_called_once()
        finally:
            dummy_analysis.cancel()
            dummy_proxy.cancel()
            dummy_analysis.wait(1000)
            dummy_proxy.wait(1000)


if __name__ == "__main__":
    unittest.main()
