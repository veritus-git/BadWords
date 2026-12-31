#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for 4.2.1 Stage E2:
  1. Timeline gap / leading offset desync (#012): Bridge + Native tl_start_s and real FFmpeg WAV roundtrip
  2. shiboken6 deleted C++ object guards (#022 SettingsDialog timers, #024 FileDropZone worker)
  3. FFmpeg diagnostic logging, non-crash user error, and SelfHeal fixes (#023, #030)
  4. Aligner % progress, Whisper base 0->100% progress, and deferred macOS audio device rebind (#009)
"""

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from PySide6.QtCore import QCoreApplication, QThread, QTimer
from PySide6.QtWidgets import QApplication
import shiboken6

import config
import osdoc
from api.resolve_handler import ResolveHandler
from engine.audio_engine import AudioEngine, PipelineUserError
from engine import asr_v2
from handlers.analysis_worker import is_technical_analysis_error
from startup import EXIT_FATAL_REPORTED, env_guard, fatal_dialog, self_heal


def _get_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wav_rms_window(wav_path: str, start_s: float, end_s: float) -> float:
    with wave.open(wav_path, "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        total = wf.getnframes()
        f0 = max(0, min(total, int(round(start_s * sr))))
        f1 = max(f0, min(total, int(round(end_s * sr))))
        wf.setpos(f0)
        raw = wf.readframes(f1 - f0)
    if not raw or sw != 2:
        return 0.0
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    if nch > 1:
        samples = samples[::nch]
    if not samples:
        return 0.0
    sq = sum(float(s) * float(s) for s in samples) / float(len(samples))
    return sq ** 0.5


class TestE2TimelineGapsAndCrashes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()

    def test_01_resolve_handler_tl_start_s_bridge_and_native(self):
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            media_path = tf.name
        try:
            # Bridge path: timeline starts at frame 86400 @ 24 fps
            rh = object.__new__(ResolveHandler)
            rh.backend = "bridge"
            rh.fps = 24.0
            rh.bridge_start_frame = 86400
            rh.project = None
            rh.bridge_client = MagicMock()
            rh.bridge_client.call.return_value = {
                "ok": True,
                "start_frame": 86400,
                "tl_start_frame": 86400,
                "fps": 24.0,
                "clips": [
                    {
                        "track_index": 1,
                        "track_type": "audio",
                        "name": "c1",
                        "start_frame": 86412,  # +0.5s
                        "rel_start_frame": 12,
                        "end_frame": 86436,
                        "duration": 24,  # 1.0s
                        "left_offset": 0,
                        "file_path": media_path,
                    },
                    {
                        "track_index": 1,
                        "track_type": "audio",
                        "name": "c2",
                        "start_frame": 86496,  # +4.0s (2.5s gap after c1)
                        "rel_start_frame": 96,
                        "end_frame": 86520,
                        "duration": 24,  # 1.0s
                        "left_offset": 24,
                        "file_path": media_path,
                    },
                ],
            }
            info_b = rh.get_direct_audio_info("TL1", [1])
            self.assertIsNotNone(info_b)
            self.assertEqual(info_b["mode"], "single_source_multicopy")
            self.assertAlmostEqual(info_b["clips"][0]["tl_start_s"], 0.5, places=4)
            self.assertAlmostEqual(info_b["clips"][1]["tl_start_s"], 4.0, places=4)

            # Native path: mock timeline + items
            class _FakePoolItem:
                def GetClipProperty(self, k):
                    return media_path if k == "File Path" else ""

            class _FakeItem:
                def __init__(self, start_f, dur_f, left_f):
                    self._s = start_f
                    self._d = dur_f
                    self._l = left_f

                def GetProperty(self, k):
                    return "100.00" if k == "Clip Speed" else ""

                def GetMediaPoolItem(self):
                    return _FakePoolItem()

                def GetStart(self):
                    return self._s

                def GetDuration(self):
                    return self._d

                def GetLeftOffset(self):
                    return self._l

            fake_tl = MagicMock()
            fake_tl.GetSetting.return_value = "24.0"
            fake_tl.GetTrackCount.return_value = 1
            fake_tl.GetStartFrame.return_value = 86400
            fake_tl.GetItemListInTrack.return_value = [
                _FakeItem(86412, 24, 0),
                _FakeItem(86496, 24, 24),
            ]
            rh_nat = object.__new__(ResolveHandler)
            rh_nat.backend = "native"
            rh_nat.fps = 24.0
            rh_nat.project = MagicMock()
            rh_nat._resolve_target_timeline = MagicMock(return_value=fake_tl)
            info_n = rh_nat.get_direct_audio_info("TL1", [1])
            self.assertIsNotNone(info_n)
            self.assertAlmostEqual(info_n["clips"][0]["tl_start_s"], 0.5, places=4)
            self.assertAlmostEqual(info_n["clips"][1]["tl_start_s"], 4.0, places=4)
        finally:
            if os.path.exists(media_path):
                os.remove(media_path)

    def test_02_real_ffmpeg_direct_audio_gaps_and_offset(self):
        doc = osdoc.OSDoctor()
        ffmpeg_bin = doc.get_ffmpeg_cmd() or shutil.which("ffmpeg")
        self.assertTrue(ffmpeg_bin, "Real ffmpeg binary required for E2 WAV roundtrip test")

        engine = object.__new__(AudioEngine)
        engine.os_doc = doc
        engine.ffmpeg_cmd = ffmpeg_bin
        engine.txt = lambda k, *a, **kw: k

        with tempfile.TemporaryDirectory() as tmp:
            src_media = os.path.join(tmp, "src_tone.wav")
            out_gapped = os.path.join(tmp, "out_gapped.wav")
            out_offset_single = os.path.join(tmp, "out_single_offset.wav")
            out_fast_single = os.path.join(tmp, "out_single_fast.wav")

            # Generate 4.0s 440Hz stereo source WAV
            subprocess.run(
                [
                    ffmpeg_bin, "-y", "-nostdin",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=4.0:sample_rate=44100",
                    "-ac", "2", src_media,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=True,
            )

            # Case A: 0.5s leading silence + 1.0s clip1 + 2.5s gap + 1.0s clip2 = 5.0s total
            ok = engine._extract_audio_direct(
                {
                    "mode": "single_source_multicopy",
                    "source_file": src_media,
                    "clips": [
                        {"src_in_s": 0.2, "duration_s": 1.0, "tl_start_s": 0.5, "file_path": src_media},
                        {"src_in_s": 1.5, "duration_s": 1.0, "tl_start_s": 4.0, "file_path": src_media},
                    ],
                },
                out_gapped,
            )
            self.assertTrue(ok)
            with wave.open(out_gapped, "rb") as wf:
                self.assertEqual(wf.getframerate(), 48000)
                self.assertEqual(wf.getnchannels(), 1)
                dur = wf.getnframes() / float(wf.getframerate())
            self.assertAlmostEqual(dur, 5.0, delta=0.05)
            # Silence in [0.0, 0.4] and [1.6, 3.9]; tone in [0.6, 1.4] and [4.1, 4.9]
            self.assertLess(_wav_rms_window(out_gapped, 0.05, 0.40), 10.0)
            self.assertGreater(_wav_rms_window(out_gapped, 0.60, 1.40), 1000.0)
            self.assertLess(_wav_rms_window(out_gapped, 1.65, 3.85), 10.0)
            self.assertGreater(_wav_rms_window(out_gapped, 4.10, 4.90), 1000.0)

            # Case B: single clip shifted to tl_start_s = 1.25s -> 2.25s WAV with leading silence
            ok_off = engine._extract_audio_direct(
                {
                    "mode": "single_uncut",
                    "source_file": src_media,
                    "clips": [
                        {"src_in_s": 0.0, "duration_s": 1.0, "tl_start_s": 1.25, "file_path": src_media},
                    ],
                },
                out_offset_single,
            )
            self.assertTrue(ok_off)
            with wave.open(out_offset_single, "rb") as wf:
                dur_off = wf.getnframes() / float(wf.getframerate())
            self.assertAlmostEqual(dur_off, 2.25, delta=0.05)
            self.assertLess(_wav_rms_window(out_offset_single, 0.05, 1.15), 10.0)
            self.assertGreater(_wav_rms_window(out_offset_single, 1.35, 2.15), 1000.0)

            # Case C: single clip at tl_start_s == 0.0 uses fast direct trim without filter_complex
            with patch("subprocess.Popen", wraps=subprocess.Popen) as spy_popen:
                ok_fast = engine._extract_audio_direct(
                    {
                        "mode": "single_uncut",
                        "source_file": src_media,
                        "clips": [
                            {"src_in_s": 0.5, "duration_s": 1.0, "tl_start_s": 0.0, "file_path": src_media},
                        ],
                    },
                    out_fast_single,
                )
            self.assertTrue(ok_fast)
            called_cmd = spy_popen.call_args[0][0]
            self.assertNotIn("-filter_complex", called_cmd)
            self.assertIn("-ss", called_cmd)

    def test_03_settings_dialog_deleted_timers_safe_on_close(self):
        from gui.dialogs.settings_dialog import SettingsDialog, _is_valid_qobj

        mock_engine = MagicMock()
        mock_engine.load_preferences.return_value = dict(config.DEFAULT_SETTINGS)
        mock_engine.os_doc = SimpleNamespace(
            is_mac=False,
            is_win=False,
            is_linux=True,
            is_dev=True,
            install_dir=REPO_ROOT,
            app_data_dir=REPO_ROOT,
            get_temp_folder=lambda: tempfile.gettempdir(),
            get_resolve_installation_info=lambda: {"installed": False},
        )
        mock_engine.check_model_exists.return_value = False
        mock_engine.model_cache_folder.return_value = "models--Systran--faster-whisper-large-v3"

        scheduled = []
        orig_singleshot = QTimer.singleShot

        def _capture_shot(ms, fn):
            scheduled.append((ms, fn))

        dlg = SettingsDialog(mock_engine)
        dlg._ensure_page_built(dlg.TAB_SUPPORT)
        lbl = dlg.lbl_support_status
        self.assertTrue(_is_valid_qobj(lbl))

        # Capture the 4500ms support hide lambda and 1400ms copy lambda, then close/delete dlg + lbl
        with patch.object(QTimer, "singleShot", side_effect=_capture_shot):
            QTimer.singleShot(
                4500,
                lambda l=lbl: l.hide() if (_is_valid_qobj(l) and not l.property("is_err")) else None,
            )
        dlg._stop_background_tasks()
        for thr_attr in ("_settings_ver_thread", "_ai_probe_thread"):
            thr = getattr(dlg, thr_attr, None)
            if thr is not None and shiboken6.isValid(thr) and thr.isRunning():
                thr.wait(2000)
        shiboken6.delete(dlg)
        self.assertFalse(_is_valid_qobj(lbl))

        # Firing captured callbacks after deletion must NOT raise RuntimeError (#022)
        for _ms, fn in scheduled:
            fn()
        self.assertIsNotNone(orig_singleshot)

    def test_04_file_drop_zone_deleted_duration_worker_safe(self):
        from gui.widgets.file_drop_zone import FileDropZone

        zone = FileDropZone()
        stale_worker = QThread()
        zone._dur_probe_worker = stale_worker
        shiboken6.delete(stale_worker)
        self.assertFalse(shiboken6.isValid(stale_worker))

        with patch.object(FileDropZone, "_probe_duration_sec", return_value=1.0):
            # Must NOT raise RuntimeError: Internal C++ object (_DurationProbeWorker) already deleted (#024)
            zone._start_async_duration_probe([os.path.abspath(__file__)], single_sz_str="1 KB")
            new_w = zone._dur_probe_worker
            self.assertIsNotNone(new_w)
            new_w.wait(2000)
            QCoreApplication.processEvents()
        self.assertIsNone(zone._dur_probe_worker)
        zone.deleteLater()
        QCoreApplication.processEvents()

    def test_05_osdoc_ffmpeg_error_logging_and_non_crash_pipeline(self):
        doc = osdoc.OSDoctor()
        with tempfile.TemporaryDirectory() as tmp:
            if os.name == "nt":
                bad_bin = os.path.join(tmp, "ffmpeg.cmd")
                with open(bad_bin, "w", encoding="utf-8", newline="\r\n") as f:
                    f.write("@echo off\n1>&2 echo libx264.so.164: cannot open shared object file\nexit /b 127\n")
            else:
                bad_bin = os.path.join(tmp, "ffmpeg")
                with open(bad_bin, "w", encoding="utf-8") as f:
                    f.write("#!/bin/sh\necho 'libx264.so.164: cannot open shared object file' >&2\nexit 127\n")
                os.chmod(bad_bin, 0o755)

            with patch.object(osdoc, "log_error") as mock_log:
                ok = doc._test_executable(bad_bin)
            self.assertFalse(ok)
            logged = " ".join(str(c.args[0]) for c in mock_log.call_args_list)
            self.assertIn("rc=127", logged)
            self.assertIn("libx264.so.164", logged)

        # Pipeline must raise PipelineUserError (non-technical) instead of generic crash (#023)
        fake_doc = MagicMock()
        fake_doc.get_ffmpeg_cmd.return_value = None
        fake_doc.get_temp_folder.return_value = tempfile.gettempdir()
        engine = object.__new__(AudioEngine)
        engine.os_doc = fake_doc
        engine.resolve_handler = MagicMock()
        engine.ffmpeg_cmd = "ffmpeg"
        engine.last_pipeline_error = None
        engine._is_analysis_cancelled = lambda: False
        engine.txt = lambda k, default=None, **kw: default or k

        w, s = engine.run_fast_silence_pipeline({"source_files": ["demo.mp4"]})
        self.assertIsNone(w)
        self.assertIsNone(s)
        self.assertIsNotNone(engine.last_pipeline_error)
        err_obj = engine.last_pipeline_error[0]
        self.assertIsInstance(err_obj, PipelineUserError)
        self.assertFalse(is_technical_analysis_error(err_obj, str(err_obj)))

    def test_06_self_heal_python_exe_ensurepip_vcpp_and_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            scripts = os.path.join(tmp, "venv", "Scripts")
            os.makedirs(scripts, exist_ok=True)
            py_con = os.path.join(scripts, "python.exe")
            py_w = os.path.join(scripts, "pythonw.exe")
            bw_exe = os.path.join(scripts, "BadWords.exe")
            for p in (py_con, py_w, bw_exe):
                open(p, "wb").close()

            self.assertEqual(self_heal.prefer_console_python(py_w), py_con)
            self.assertEqual(self_heal.prefer_console_python(bw_exe), py_con)
            cmd = self_heal.build_repair_command(py_w, ["numpy"])
            self.assertEqual(cmd[0], py_con)

            # ensurepip fallback when -m pip reports No module named pip.__main__
            calls = []

            def _fake_pip_repair(cmd_arg, title, label, log_path):
                calls.append(list(cmd_arg))
                if len(calls) == 1:
                    return 1, f"{py_con}: No module named pip.__main__"
                return 0, "Successfully installed numpy"

            with patch.dict(os.environ, {"_BW_AUTO_HEAL_ATTEMPTED": "0", "BADWORDS_FORCE_INSTALLED": "1", "BADWORDS_DEV": ""}), \
                 patch.object(self_heal, "_is_dev_mode", return_value=False), \
                 patch.object(self_heal, "missing_packages", side_effect=[["numpy"], []]), \
                 patch.object(self_heal, "nvidia_driver_major", return_value=None), \
                 patch.object(self_heal, "ask_choice", return_value=0), \
                 patch.object(self_heal, "find_venv_python", return_value=py_w), \
                 patch.object(self_heal, "has_internet", return_value=True), \
                 patch.object(self_heal, "_run_pip_repair", side_effect=_fake_pip_repair), \
                 patch.object(self_heal, "_repair_pip_with_ensurepip", return_value=True) as spy_ens, \
                 patch.object(self_heal, "is_in_resolve_process", return_value=True), \
                 patch.object(self_heal, "show_message"):
                with self.assertRaises(SystemExit) as cm:
                    self_heal.ensure_components(SRC_DIR)
                self.assertEqual(cm.exception.code, EXIT_FATAL_REPORTED)
                spy_ens.assert_called_once()
                self.assertEqual(spy_ens.call_args[0][0], py_con)
                self.assertEqual(len(calls), 2)

            # VC++ check: missing vcruntime140_1.dll and outdated msvcp140.dll < 14.40
            sys32 = os.path.join(tmp, "System32")
            os.makedirs(sys32, exist_ok=True)
            open(os.path.join(sys32, "vcruntime140.dll"), "wb").close()
            open(os.path.join(sys32, "msvcp140.dll"), "wb").close()
            st_missing = self_heal.check_windows_vcpp_status(system32_dir=sys32, version_reader=lambda _p: (14, 42, 0, 0))
            self.assertFalse(st_missing["ok"])
            self.assertIn("vcruntime140_1.dll", st_missing["missing_dlls"])

            open(os.path.join(sys32, "vcruntime140_1.dll"), "wb").close()
            st_old = self_heal.check_windows_vcpp_status(system32_dir=sys32, version_reader=lambda _p: (14, 28, 29914, 0))
            self.assertFalse(st_old["ok"])
            self.assertIn("14.28.29914.0", st_old["reason"])

            st_ok = self_heal.check_windows_vcpp_status(system32_dir=sys32, version_reader=lambda _p: (14, 42, 34433, 0))
            self.assertTrue(st_ok["ok"])

            # fatal_dialog on Windows QtWidgets DLL error + old VC++ must NOT auto-send crash report
            with patch.object(sys, "platform", "win32"), \
                 patch.object(self_heal, "check_windows_vcpp_status", return_value=st_old), \
                 patch.object(fatal_dialog, "send_report_async") as spy_send, \
                 patch.object(fatal_dialog, "show_message") as spy_msg:
                fatal_dialog.show_fatal(
                    "qt",
                    error_text="DLL load failed while importing QtWidgets: module not found.",
                    src_dir=SRC_DIR,
                    allow_report=True,
                )
                spy_send.assert_not_called()
                self.assertIn("14.28.29914.0", spy_msg.call_args[0][1])

            # Linux portable ffmpeg broken check in self_heal
            app_root = os.path.join(tmp, "bw_app")
            src_sub = os.path.join(app_root, "src")
            bin_sub = os.path.join(app_root, "bin")
            os.makedirs(src_sub, exist_ok=True)
            os.makedirs(bin_sub, exist_ok=True)
            port_ff = os.path.join(bin_sub, "ffmpeg")
            with open(port_ff, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nexit 127\n")
            os.chmod(port_ff, 0o755)
            with patch.object(sys, "platform", "linux"):
                res_ff = self_heal.check_ffmpeg_health(
                    src_sub,
                    which_fn=lambda _name: None,
                    runner=lambda *_a, **_kw: SimpleNamespace(returncode=127, stderr="missing libfoo.so"),
                )
            self.assertFalse(res_ff["ok"])
            self.assertTrue(res_ff["portable_broken"])
            self.assertIn("missing libfoo.so", res_ff["reason"])

    def test_07_fa_aligner_progress_and_whisper_base_100pct(self):
        # 1. Aligner snapshot_download tqdm_class progress -> 0..100%
        with tempfile.TemporaryDirectory() as tmp:
            pcts = []
            statuses = []

            def _fake_snap(**kwargs):
                tqdm_cls = kwargs.get("tqdm_class")
                target = kwargs["local_dir"]
                os.makedirs(os.path.join(target, "onnx"), exist_ok=True)
                for rel in kwargs["allow_patterns"]:
                    p = os.path.join(target, rel.replace("/", os.sep))
                    with open(p, "wb") as f:
                        f.write(b"\x00" * (2_000_000 if rel.endswith(".onnx") else 64))
                if tqdm_cls is not None:
                    bar = tqdm_cls(total=96_000_000, unit="B")
                    bar.update(24_000_000)
                    bar.update(48_000_000)
                    bar.update(24_000_000)
                    bar.close()
                return target

            with patch("huggingface_hub.snapshot_download", side_effect=_fake_snap):
                out_dir = asr_v2.ensure_onnx_aligner_model(
                    "pl",
                    tmp,
                    status_callback=statuses.append,
                    progress_callback=pcts.append,
                )
            self.assertTrue(out_dir)
            self.assertTrue(any(0 < p < 100 for p in pcts), f"Expected intermediate % in {pcts}")
            self.assertEqual(pcts[-1], 100)

        # 2. Whisper base MLX (e.g., 60 MB total < 148 MB) must reach 99% -> 100%, never stuck at 40%
        from engine.transcription import TranscriptionMixin
        from engine.hf_progress import make_silent_tqdm_class
        from engine.model_downloader import get_expected_model_bytes
        import json as _json

        with tempfile.TemporaryDirectory() as tmp:
            fake_engine = object.__new__(TranscriptionMixin)
            fake_engine.models_dir = tmp
            fake_engine.libs_dir = ""
            fake_engine.os_doc = SimpleNamespace(
                get_short_path=lambda p: p,
                get_temp_folder=lambda: tmp,
                get_subprocess_kwargs=lambda: {},
            )
            fake_engine._get_python_executable = lambda: sys.executable
            fake_engine._register_subprocess = lambda _p: None
            fake_engine._is_analysis_cancelled = lambda: False
            fake_engine.txt = lambda k, **kw: k

            captured_cfg = {}

            class _FakeProc:
                def __init__(self, cmd):
                    import io
                    captured_cfg["module"] = cmd[2]
                    with open(cmd[3], "r", encoding="utf-8") as f:
                        captured_cfg["cfg"] = _json.load(f)
                    self.stdout = io.StringIO("DL_PROGRESS: 50\nDL_PROGRESS: 99\nDL_PROGRESS: 100\n")
                    self.returncode = 0

                def wait(self):
                    return 0

            with patch("subprocess.Popen", side_effect=lambda cmd, **_kw: _FakeProc(cmd)):
                pct_seen = []
                ok = fake_engine.download_whisper_model_interactive(
                    "base",
                    progress_callback=pct_seen.append,
                    use_mlx=True,
                    backend="mlx",
                )
            self.assertTrue(ok)
            self.assertEqual(pct_seen[-1], 100)
            self.assertTrue(captured_cfg["module"].endswith("model_downloader.py"))
            self.assertEqual(captured_cfg["cfg"]["expected_bytes"], get_expected_model_bytes("base", backend="mlx", use_mlx=True))

            # Verify shared SilentTqdm with 60 MB total reaches 99% (never stuck at 40%)
            printed = []
            dl_state = {"last_pct": -1, "tqdm_active": False}
            def _emit(p):
                if p > dl_state["last_pct"]:
                    dl_state["last_pct"] = p
                    printed.append(p)
            tqdm_cls = make_silent_tqdm_class(
                dl_state,
                _emit,
                expected_bytes=float(captured_cfg["cfg"]["expected_bytes"]),
                main_threshold=10_000_000.0,
                min_byte_total=1024 * 1024.0,
            )
            bar = tqdm_cls(total=60_000_000, unit="B")
            bar.update(30_000_000)
            bar.update(30_000_000)
            self.assertIn(99, printed, f"Whisper base must reach 99% instead of sticking at 40%: {printed}")

    def test_08_settings_audio_device_deferred_and_no_sync_coreaudio_scan(self):
        from gui.dialogs.settings_dialog import SettingsDialog
        import gui.components.audio_preview as ap_mod

        ap_mod.invalidate_audio_outputs_cache()
        mock_ap = MagicMock()
        mock_ap.apply_audio_output_device = MagicMock(return_value=True)

        fake_mw = MagicMock()
        fake_mw.audio_preview = mock_ap
        fake_mw.text_canvas = MagicMock()
        fake_mw._settings_dialog = None

        mock_engine = MagicMock()
        prefs = dict(config.DEFAULT_SETTINGS)
        mock_engine.load_preferences.return_value = prefs
        mock_engine.os_doc = SimpleNamespace(
            is_mac=False,
            is_win=False,
            is_linux=True,
            is_dev=True,
            install_dir=REPO_ROOT,
            app_data_dir=REPO_ROOT,
            get_temp_folder=lambda: tempfile.gettempdir(),
            get_resolve_installation_info=lambda: {"installed": False},
        )
        mock_engine.check_model_exists.return_value = False
        mock_engine.model_cache_folder.return_value = "models--Systran--faster-whisper-large-v3"

        with patch.object(ap_mod.QMediaDevices, "audioOutputs", side_effect=AssertionError("Must not scan CoreAudio on GUI open/reload!")):
            dlg = SettingsDialog(mock_engine, parent=None)
            dlg._main_window = fake_mw
            dlg._ensure_page_built(0)
            dlg._reload_preferences()

            # Simulate changing audio_output_device and saving
            dlg._audio_device_id_by_label["USB DAC"] = "usb-dac-1"
            dlg._audio_device_label_by_id["usb-dac-1"] = "USB DAC"
            dlg.dropdown_audio_device.setText("USB DAC")
            dlg.dropdown_audio_device.setProperty("audio_device_id", "usb-dac-1")
            dlg._defer_audio_rebind_until_close = True
            dlg._apply_settings()
            # Not yet applied synchronously during _apply_settings
            mock_ap.apply_audio_output_device.assert_not_called()

            dlg._finish_close(0)
            # Runs on next event loop tick after close
            from PySide6.QtTest import QTest
            QTest.qWait(25)
            mock_ap.apply_audio_output_device.assert_called_once_with("usb-dac-1", force_rebind=True)

            # Reopen Settings again - still zero synchronous audioOutputs() scan
            dlg._reload_preferences()

        dlg._stop_background_tasks()
        for thr_attr in ("_settings_ver_thread", "_ai_probe_thread"):
            thr = getattr(dlg, thr_attr, None)
            if thr is not None and shiboken6.isValid(thr) and thr.isRunning():
                thr.wait(2000)
        shiboken6.delete(dlg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
