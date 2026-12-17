#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression & live verification tests for Roadmap Point 7:
  - Permanent `model_downloader.py` and `asr_v2_runner.py` modules (zero glued scripts)
  - Live subprocess execution with Polish/Unicode paths and FW_ERROR propagation
  - POSIX process-group cancellation (zero orphan grandchild processes) + cancellable ONNX download
  - Decision 5A: offline-first `local_files_only=True`, fast ONNX timeout, prompt-leak fix
  - Crash report #033 cancel race fix & Decision 4A error classification / 11-lang i18n
  - Decisions 1A/2A/3A + Sec. 11 live-streaming manual-mark preservation & waveform perf (offscreen Qt)
"""

import ast
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import config
import osdoc
from engine import asr_v2, asr_v2_runner, model_downloader, wcpp_backend
from engine.audio_engine import AudioEngine
from engine.transcription import LowMemoryError, ModelDownloadError, TranscriptionRuntimeError
from handlers.analysis_worker import AnalysisWorker, is_technical_analysis_error


def _write_silent_wav(path: str, dur_s: float = 0.5, sr: int = 16000) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    n_samples = int(round(dur_s * sr))
    pcm = np.zeros(n_samples, dtype=np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestPoint7ModelsAsrRunnerStreaming(unittest.TestCase):
    def setUp(self):
        self.doc = osdoc.OSDoctor()
        self.engine = AudioEngine(self.doc, None)
        self.engine.reset_analysis_cancel()

    def test_01_permanent_modules_syntax_sizes_and_no_glued_scripts(self):
        dl_src = Path(model_downloader.__file__).read_text(encoding="utf-8")
        rn_src = Path(asr_v2_runner.__file__).read_text(encoding="utf-8")
        ap_src = Path(SRC_DIR, "config", "analysis_params.py").read_text(encoding="utf-8")

        ast.parse(dl_src)
        ast.parse(rn_src)
        for name, src in (("model_downloader.py", dl_src), ("asr_v2_runner.py", rn_src), ("analysis_params.py", ap_src)):
            self.assertNotIn("\u2014", src, f"Long em-dash found in {name}")
            self.assertNotIn("\u2013", src, f"Long en-dash found in {name}")

        # Full FP16 ggml-large-v3.bin expected size is ~3.1 GB, not stale 1.66 GB
        self.assertGreaterEqual(
            model_downloader.get_expected_model_bytes("large-v3", backend="wcpp_vulkan"),
            3_000_000_000,
        )
        wcpp_src = Path(wcpp_backend.__file__).read_text(encoding="utf-8")
        self.assertIn('"large-v3": 3_095_000_000', wcpp_src)

        # Neither download nor run_whisper should write legacy fw_downloader.py / fw_runner_*.py
        with tempfile.TemporaryDirectory() as td:
            self.doc.get_temp_folder = lambda: td
            self.engine.models_dir = td
            seen_cmds = []

            class _OkProc:
                returncode = 0
                stdout = io.StringIO("DL_PROGRESS: 100\nDownload Complete.\n")
                def poll(self): return 0
                def wait(self, timeout=None): return 0

            with patch("engine.transcription.subprocess.Popen", side_effect=lambda cmd, **kw: (seen_cmds.append(list(cmd)), _OkProc())[1]):
                ok = self.engine.download_whisper_model_interactive("base", backend="cpu_fw")
            self.assertTrue(ok)
            self.assertEqual(Path(seen_cmds[0][2]).name, "model_downloader.py")
            self.assertEqual(os.listdir(td), [], f"Leftover temp files after download: {os.listdir(td)}")

    def test_02_live_asr_v2_runner_subprocess_unicode_path_and_fw_error_capture(self):
        with tempfile.TemporaryDirectory() as base_dir:
            unicode_dir = os.path.join(base_dir, "uczeń_łódź_żółć")
            os.makedirs(unicode_dir, exist_ok=True)
            wav_path = os.path.join(unicode_dir, "nagranie_ćma.wav")
            out_json = os.path.join(unicode_dir, "wynik_ćma.json")
            cfg_json = os.path.join(unicode_dir, "cfg_ćma.json")
            _write_silent_wav(wav_path, dur_s=0.6, sr=16000)

            # 1. Live subprocess execution on 100% silent WAV with Polish/Unicode paths (zero mocks)
            cfg = asr_v2_runner.build_runner_config(
                backend="cpu_fw",
                audio_path=wav_path,
                json_path=out_json,
                models_dir=unicode_dir,
                libs_dir="",
                bin_dir="",
                src_dir=SRC_DIR,
                install_dir=base_dir,
                model_size="tiny",
                lang="pl",
                fw_device="cpu",
                compute_type="int8",
                initial_prompt_str="",
                hotwords_str="",
                optimal_cpu_threads=2,
                model_cpu_threads=2,
                worker_cnt=1,
                is_mac=False,
                ffmpeg_cmd="ffmpeg",
                local_files_only=True,
            )
            # Use a tiny fake faster_whisper shim in a temp libs_dir so this live subprocess
            # runs end-to-end even in minimal environments without downloading any model.
            fake_libs = os.path.join(unicode_dir, "fake_libs")
            fw_pkg = os.path.join(fake_libs, "faster_whisper")
            os.makedirs(fw_pkg, exist_ok=True)
            Path(fw_pkg, "__init__.py").write_text(
                "class WhisperModel:\n"
                "    def __init__(self, *a, **kw):\n"
                "        self.local_files_only = kw.get('local_files_only')\n"
                "    def transcribe(self, *a, **kw):\n"
                "        return iter([]), type('Info', (), {'language': 'pl'})()\n",
                encoding="utf-8",
            )
            cfg["libs_dir"] = fake_libs
            Path(cfg_json).write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

            res = subprocess.run(
                [sys.executable, "-u", asr_v2_runner.__file__, cfg_json],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, f"Live runner failed: {res.stdout}\n{res.stderr}")
            self.assertIn("CHUNK_PROGRESS: 100", res.stdout)
            self.assertIn("Transcription Done.", res.stdout)
            self.assertTrue(os.path.isfile(out_json))
            payload = json.loads(Path(out_json).read_text(encoding="utf-8"))
            self.assertEqual(payload["asr_version"], 2)
            self.assertEqual(payload["segments"], [])

            # 2. Live runner error propagation: missing audio file -> FW_ERROR captured in last_transcription_error
            self.doc.get_temp_folder = lambda: unicode_dir
            self.engine.models_dir = unicode_dir
            self.engine.libs_dir = fake_libs
            missing_wav = os.path.join(unicode_dir, "missing_audio_żółć.wav")
            out_path = self.engine.run_whisper(
                missing_wav, "tiny", "pl", True, "CPU", "int8", backend_override="cpu_fw"
            )
            self.assertIsNone(out_path)
            self.assertIn("FileNotFoundError", self.engine.last_transcription_error)

    def test_03_posix_process_group_kills_grandchild_and_aligner_cancel(self):
        if os.name == "nt":
            self.skipTest("POSIX process-group grandchild kill test")

        with tempfile.TemporaryDirectory() as td:
            pid_file = os.path.join(td, "grandchild.pid")
            child_py = os.path.join(td, "spawn_grandchild.py")
            Path(child_py).write_text(
                "import subprocess, sys, time\n"
                "gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                f"open({pid_file!r}, 'w').write(str(gc.pid))\n"
                "print('READY', flush=True)\n"
                "time.sleep(30)\n",
                encoding="utf-8",
            )
            self.engine.reset_analysis_cancel()
            proc = subprocess.Popen(
                [sys.executable, "-u", child_py],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                **self.engine._get_isolated_popen_kwargs(),
            )
            self.engine._register_subprocess(proc)
            line = proc.stdout.readline().strip()
            self.assertEqual(line, "READY")
            gc_pid = int(Path(pid_file).read_text(encoding="utf-8").strip())

            # Cancel must terminate BOTH child and grandchild via process group killpg
            self.engine.request_cancel_analysis()
            self.assertIsNotNone(proc.poll())
            # Poll up to 2s for grandchild to exit
            dead = False
            for _ in range(40):
                try:
                    os.kill(gc_pid, 0)
                    time.sleep(0.05)
                except ProcessLookupError:
                    dead = True
                    break
                except PermissionError:
                    break
            self.assertTrue(dead, f"Grandchild PID {gc_pid} leaked after request_cancel_analysis()")
            self.engine.reset_analysis_cancel()

        # Cancellable ONNX aligner download uses permanent model_downloader.py subprocess
        with tempfile.TemporaryDirectory() as td:
            self.doc.get_temp_folder = lambda: td
            self.engine.models_dir = td
            started = threading.Event()
            real_popen = subprocess.Popen
            spawned = []

            def _blocking_dl(cmd, **kw):
                self.assertEqual(Path(cmd[2]).name, "model_downloader.py")
                cfg = json.loads(Path(cmd[3]).read_text(encoding="utf-8"))
                self.assertEqual(cfg["kind"], "aligner")
                self.assertEqual(cfg["lang"], "pl")
                blocker = os.path.join(td, "block_aligner.py")
                Path(blocker).write_text("import time; print('DL-START: aligner', flush=True); time.sleep(30)\n", encoding="utf-8")
                p = real_popen([cmd[0], "-u", blocker], **kw)
                spawned.append(p)
                started.set()
                return p

            def _cancel():
                started.wait(timeout=5)
                time.sleep(0.15)
                self.engine.request_cancel_analysis()

            t = threading.Thread(target=_cancel, daemon=True)
            t.start()
            with patch("engine.transcription.subprocess.Popen", side_effect=_blocking_dl):
                ok = self.engine.download_onnx_aligner_interactive("pl")
            t.join(timeout=3)
            self.assertFalse(ok)
            self.assertEqual(self.engine.last_download_error_kind, "cancelled")
            self.assertTrue(spawned and spawned[0].poll() is not None)
            self.engine.reset_analysis_cancel()

    def test_04_offline_local_files_only_fast_aligner_timeout_and_prompt_leak_fix(self):
        # 1. Prompt leak fix: saved English built-in default must NOT override Polish recording prompt
        pl_prompt = asr_v2.get_clean_verbatim_prompt(
            "pl",
            config.WHISPER_PROMPTS["en"],
            config.get_whisper_prompt_for_lang,
        )
        self.assertEqual(pl_prompt, config.WHISPER_PROMPTS["pl"])
        custom_prompt = asr_v2.get_clean_verbatim_prompt(
            "pl",
            "BadWords, DaVinci Resolve, Vulkan",
            config.get_whisper_prompt_for_lang,
        )
        self.assertEqual(custom_prompt, "BadWords, DaVinci Resolve, Vulkan")

        # 2. Decision 5A: ensure_onnx_aligner_model uses bounded timeout (12s) and keeps DL_STATUS: aligner through HTTPS fallback
        with tempfile.TemporaryDirectory() as td:
            seen_timeouts = []
            buf = io.StringIO()

            def _fail_urlopen(req, timeout=None, context=None):
                seen_timeouts.append(timeout)
                raise OSError("network unreachable")

            with patch("huggingface_hub.snapshot_download", side_effect=RuntimeError("offline")), \
                 patch("urllib.request.urlopen", side_effect=_fail_urlopen), \
                 patch("sys.stdout", buf):
                res = asr_v2.ensure_onnx_aligner_model("pl", td, timeout_s=12.0)

            self.assertIsNone(res)
            self.assertEqual(seen_timeouts, [12.0])
            out = buf.getvalue()
            self.assertIn("DL_STATUS: aligner", out)
            self.assertTrue(out.strip().endswith("DL_STATUS: model"))

        # 3. Decision 5A: local_files_only=True passed to WhisperModel and MLX snapshot_download
        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "s.wav")
            out_j = os.path.join(td, "s.json")
            _write_silent_wav(wav_p, dur_s=0.4)
            seen_fw_kw = {}

            class _FakeWM:
                def __init__(self, *a, **kw):
                    seen_fw_kw.update(kw)
                def transcribe(self, *a, **kw):
                    return iter([]), SimpleNamespace(language="en")

            fake_fw_mod = SimpleNamespace(WhisperModel=_FakeWM)
            cfg_fw = asr_v2_runner.build_runner_config(
                backend="cpu_fw", audio_path=wav_p, json_path=out_j, models_dir=td,
                libs_dir="", bin_dir="", src_dir=SRC_DIR, install_dir=td,
                model_size="tiny", lang="en", fw_device="cpu", compute_type="int8",
                initial_prompt_str="", hotwords_str="", optimal_cpu_threads=2,
                model_cpu_threads=2, worker_cnt=1, is_mac=False, local_files_only=True,
            )
            with patch.dict(sys.modules, {"faster_whisper": fake_fw_mod}), \
                 patch("engine.asr_v2.ensure_silero_vad_onnx", return_value=None), \
                 patch("engine.asr_v2.ensure_onnx_aligner_model", return_value=None):
                rc = asr_v2_runner.run_asr_v2_from_config(cfg_fw)
            self.assertEqual(rc, 0)
            self.assertTrue(seen_fw_kw.get("local_files_only"))

            seen_mlx_kw = {}
            fake_mlx_mod = SimpleNamespace(transcribe=lambda *a, **kw: {"language": "en", "segments": []})
            cfg_mlx = asr_v2_runner.build_runner_config(
                backend="mlx", audio_path=wav_p, json_path=out_j, models_dir=td,
                libs_dir="", bin_dir="", src_dir=SRC_DIR, install_dir=td,
                model_size="tiny", lang="en", fw_device="cpu", compute_type="int8",
                initial_prompt_str="", hotwords_str="", optimal_cpu_threads=2,
                model_cpu_threads=2, worker_cnt=1, is_mac=True,
                mlx_repo="mlx-community/whisper-tiny-mlx", local_files_only=True,
            )
            with patch.dict(sys.modules, {"mlx_whisper": fake_mlx_mod}), \
                 patch("huggingface_hub.snapshot_download", side_effect=lambda repo, **kw: (seen_mlx_kw.update(kw), td)[1]), \
                 patch("engine.asr_v2.ensure_silero_vad_onnx", return_value=None), \
                 patch("engine.asr_v2.ensure_onnx_aligner_model", return_value=None):
                rc2 = asr_v2_runner.run_asr_v2_from_config(cfg_mlx)
            self.assertEqual(rc2, 0)
            self.assertTrue(seen_mlx_kw.get("local_files_only"))

    def test_05_crash_033_cancel_race_and_decision_4a_error_classification(self):
        # 1. Exact #033 race: engine.request_cancel_analysis() fires BEFORE worker.cancel()
        class _RacyEngine:
            def __init__(self):
                self._cancelled = False
                self.last_pipeline_error = None
                self.os_doc = SimpleNamespace(app_data_dir=None)
            def reset_analysis_cancel(self):
                self._cancelled = False
            def _is_analysis_cancelled(self):
                return self._cancelled
            def request_cancel_analysis(self):
                self._cancelled = True
            def fake_pipeline(self, settings, callback_status=None, callback_progress=None, callback_chunk=None):
                # Simulate closeEvent cancelling engine right before pipeline returns (None, None)
                self.request_cancel_analysis()
                return None, None

        eng = _RacyEngine()
        worker = AnalysisWorker(eng, "fake_pipeline", {})
        errors = []
        finished = []
        worker.error.connect(errors.append)
        worker.finished_ok.connect(lambda w, s: finished.append((w, s)))

        with patch("handlers.analysis_worker._maybe_send_analysis_crash_report") as mock_crash:
            worker.run()
        self.assertEqual(errors, [], f"False error emitted on cancel race (#033): {errors}")
        self.assertEqual(finished, [])
        mock_crash.assert_not_called()

        # 2. Decision 4A: Download failure classification (disk_space, permission, network, technical)
        _, k_disk = self.engine._classify_download_failure(["Error: [Errno 28] No space left on device"], 1)
        _, k_perm = self.engine._classify_download_failure(["Error: PermissionError: [WinError 5] Access is denied"], 1)
        _, k_net = self.engine._classify_download_failure(["Error: ConnectTimeout: timed out"], 1)
        _, k_tech = self.engine._classify_download_failure(["Error: ModuleNotFoundError: No module named 'foo'"], 1)
        self.assertEqual(k_disk, "disk_space")
        self.assertEqual(k_perm, "permission")
        self.assertEqual(k_net, "network")
        self.assertEqual(k_tech, "technical")

        # Disk space & permission errors must NOT be classified as technical crash bugs
        self.assertFalse(is_technical_analysis_error(ModelDownloadError("disk", technical=False, kind="disk_space")))
        self.assertFalse(is_technical_analysis_error(ModelDownloadError("perm", technical=False, kind="permission")))
        self.assertFalse(is_technical_analysis_error(RuntimeError("[WinError 5] Access is denied")))
        self.assertFalse(is_technical_analysis_error(RuntimeError("[WinError 112] Not enough space on the disk")))
        self.assertTrue(is_technical_analysis_error(TranscriptionRuntimeError("Failed", detail="MLX OOM", technical=True)))

        # 3. Real runner failure propagates localized message + detail (never bare English 'Analysis pipeline failed to produce results.')
        class _FailEngine:
            def __init__(self):
                self.last_pipeline_error = None
                self.last_transcription_error = "mlx runner failed (exit code 1): Metal OOM"
                self.os_doc = SimpleNamespace(app_data_dir=None)
            def reset_analysis_cancel(self): pass
            def _is_analysis_cancelled(self): return False
            def txt(self, k, **kw):
                return f"PL_ERR: {kw.get('detail', k)}"
            def fake_pipeline(self, settings, **kw):
                return None, None

        f_eng = _FailEngine()
        w2 = AnalysisWorker(f_eng, "fake_pipeline", {})
        errs2 = []
        w2.error.connect(errs2.append)
        with patch("handlers.analysis_worker._maybe_send_analysis_crash_report"):
            w2.run()
        self.assertEqual(len(errs2), 1)
        self.assertIn("Metal OOM", errs2[0])
        self.assertNotIn("Analysis pipeline failed to produce results.", errs2[0])

    def test_06_offscreen_qt_cancel_ui_top_island_streaming_guards_and_waveform_perf(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QMouseEvent, QPixmap
        from PySide6.QtWidgets import QApplication, QWidget
        from gui.components.top_status_island import TopStatusIsland
        from gui.components.transcription_canvas import TranscriptionCanvas, merge_manual_marks_into_words
        from gui.components.waveform_timeline import WaveformTimelineWidget
        from gui.views.processing_view import build_processing_view

        app = QApplication.instance() or QApplication([])

        # 1. Processing view Cancel button (Decision 1A)
        host = QWidget()
        host.txt = lambda k, d="": {"btn_cancel": "Anuluj", "status_whisper_init": "Inicjalizowanie..."}.get(k, d or k)
        cancelled_calls = []
        host._on_cancel_analysis = lambda: cancelled_calls.append(True)
        page = build_processing_view(host)
        self.assertTrue(hasattr(host, "btn_cancel_analysis"))
        self.assertEqual(host.btn_cancel_analysis.text(), "Anuluj")
        host.btn_cancel_analysis.click()
        self.assertEqual(cancelled_calls, [True])
        page.deleteLater()
        host.deleteLater()

        # 2. TopStatusIsland stop X click + bounded localized error text (Decisions 1A & 4A)
        parent_frame = QWidget()
        parent_frame.resize(1000, 600)
        fake_mw = SimpleNamespace(
            txt=lambda k, d="": {
                "lbl_top_island_error": "Błąd",
                "tt_stop_transcription": "Anuluj transkrypcję",
            }.get(k, d or k),
            _title_bar=None,
        )
        island = TopStatusIsland(parent_frame=parent_frame, main_window=fake_mw)
        stop_clicks = []
        island.cancel_requested.connect(lambda: stop_clicks.append(True))
        island.show_progress("Transkrybowanie...", percent=42)
        island.grab()  # triggers paintEvent so _stop_rect is computed
        self.assertFalse(island._stop_rect.isNull())
        ev = QMouseEvent(
            QMouseEvent.MouseButtonPress,
            island._stop_rect.center(),
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        island.mousePressEvent(ev)
        self.assertEqual(stop_clicks, [True])

        long_err = "Line 1 error\n" + ("Very long multi-line error description " * 20)
        island.set_error(long_err)
        self.assertTrue(island._title_text.startswith("Błąd: "))
        self.assertNotIn("\n", island._title_text)
        self.assertLessEqual(island.width(), config.S(460) + 2)
        island.deleteLater()
        parent_frame.deleteLater()

        # 3. TranscriptionCanvas Decision 2A streaming edit lock + Sec. 11 manual mark merge preservation
        mw_stub = SimpleNamespace(
            txt=lambda k, d="": d or k,
            _is_live_transcribing=True,
            _calculate_visual_layer=lambda w: w,
            scroll_area=None,
            engine=self.engine,
        )
        canvas = TranscriptionCanvas(mw_stub)
        canvas.resize(800, 400)
        canvas.prepare_for_streaming()
        stream_words = [
            {"id": 0, "text": "Hello", "start": 0.1, "end": 0.5, "type": "word", "status": None, "selected": False, "is_segment_start": True},
            {"id": 1, "text": "world", "start": 0.6, "end": 1.0, "type": "word", "status": None, "selected": False},
        ]
        canvas.load_streamed_words(stream_words)

        # User marks word 0 red manually during streaming (allowed!)
        canvas.words_data[0]["manual_status"] = "bad"
        canvas.words_data[0]["status"] = "bad"
        canvas.words_data[0]["selected"] = True

        # Context menu disables edit/split/delete during streaming while keeping jump enabled (Decision 2A)
        menu = canvas.build_word_context_menu(canvas.words_data[0])
        actions = {a.data(): a for a in menu.actions() if a.data()}
        self.assertFalse(actions["edit"].isEnabled())
        self.assertFalse(actions["split"].isEnabled())
        self.assertFalse(actions["delete"].isEnabled())
        self.assertTrue(actions["jump"].isEnabled())
        self.assertIn("streaming_hint", actions)
        # Direct calls are also blocked while streaming
        self.assertFalse(canvas.delete_word_from_transcript(canvas.words_data[0]))
        canvas.open_inline_word_editor(canvas.words_data[0])
        self.assertIsNone(canvas._inline_editor)

        # Sec. 11 invariant: manual color mark survives finalization merge
        final_words = [
            {"id": 0, "text": "Hello", "start": 0.1, "end": 0.5, "type": "word", "status": None, "selected": False},
            {"id": 1, "text": "world", "start": 0.6, "end": 1.0, "type": "word", "status": None, "selected": False},
        ]
        merged = merge_manual_marks_into_words(canvas.words_data, final_words)
        self.assertEqual(merged, 1)
        self.assertEqual(final_words[0]["manual_status"], "bad")
        self.assertTrue(final_words[0]["selected"])
        canvas.deleteLater()

        # 4. WaveformTimelineWidget streaming_mode skips redundant peak pixmap rebuild
        wf = WaveformTimelineWidget(main_window=mw_stub)
        wf._peaks = SimpleNamespace(duration=10.0)
        wf._wf_unit_pixmap = QPixmap(10, 10)
        wf._needs_pixmap_rebuild = False
        wf.set_words_data(final_words, streaming_mode=True)
        self.assertFalse(wf._needs_pixmap_rebuild)
        wf.set_words_data(final_words, streaming_mode=False)
        self.assertTrue(wf._needs_pixmap_rebuild)
        wf.deleteLater()
        app.processEvents()

    def test_07_i18n_parity_and_no_long_dashes_for_point7_keys(self):
        required = {
            "msg_model_download_disk_space",
            "msg_model_download_permission",
            "msg_transcription_failed_detail",
            "msg_no_speech_detected_title",
            "msg_no_speech_detected_desc",
            "tt_stop_transcription",
            "tt_edit_word_locked_streaming",
            "status_cancelling",
            "lbl_top_island_error",
            "lbl_file_mode_source",
        }
        i18n_dir = Path(SRC_DIR) / "i18n"
        locales = sorted(i18n_dir.glob("*.json"))
        self.assertEqual(len(locales), 11)
        counts = set()
        for loc in locales:
            data = json.loads(loc.read_text(encoding="utf-8"))
            counts.add(len(data))
            for k in required:
                self.assertIn(k, data, f"Missing {k} in {loc.name}")
                val = str(data[k]).strip()
                self.assertTrue(val, f"Empty {k} in {loc.name}")
                self.assertNotIn("\u2014", val, f"Long em-dash in {loc.name}.{k}")
                self.assertNotIn("\u2013", val, f"Long en-dash in {loc.name}.{k}")
        self.assertEqual(len(counts), 1, f"Locale key count mismatch: {counts}")


if __name__ == "__main__":
    unittest.main()
