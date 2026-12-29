#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Note #032 (GitHub Issue #23):
- Progress-based stall watchdog in ResolveHandler.render_audio (Native + Bridge, >600s OK, >=300s stall aborts)
- User cancellation via is_cancelled_cb in Native + Bridge render_audio
- Output-file byte growth keeping Native render_audio alive when CompletionPercentage is missing/unchanged
- AudioEngine stalled-render user error using localized err_resolve_render_stalled
- Multi-file Direct Audio inspection (Native + Bridge) and real FFmpeg multi-file _extract_audio_direct
- Long-recording safety: proxy >600s, split audio merge (-nostdin, stdin=DEVNULL, -ac 1, dynamic timeout),
  >=3.8 GiB WAV safety in _get_audio_duration, decode_audio_16k, and WaveformExtractor.extract
- 11-locale i18n parity for err_resolve_render_stalled and zero long dashes
"""

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _wav_rms_window(wav_path: str, start_s: float, end_s: float) -> float:
    with wave.open(wav_path, "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if nch > 1:
        arr = arr.reshape(-1, nch).mean(axis=1)
    i0 = max(0, min(len(arr), int(round(start_s * sr))))
    i1 = max(i0 + 1, min(len(arr), int(round(end_s * sr))))
    seg = arr[i0:i1]
    return float(np.sqrt(np.mean(seg * seg)))


def _make_native_rh(timeline=None, project=None, fps=24.0):
    from api.resolve_handler import ResolveHandler

    rh = ResolveHandler.__new__(ResolveHandler)
    rh.backend = "native"
    rh.os_doc = None
    rh.resolve = None
    rh.fps = fps
    rh.timeline = timeline or MagicMock()
    rh.project = project or MagicMock()
    rh._resolve_target_timeline = MagicMock(return_value=rh.timeline)
    return rh


class TestNote032ResolveLongRenderAndMultiFileDirect(unittest.TestCase):
    def test_01_native_render_audio_progressing_over_600s_and_byte_growth(self):
        with tempfile.TemporaryDirectory() as td:
            out_wav = os.path.join(td, "long_ok.wav")
            Path(out_wav).write_bytes(b"RIFF....WAVEdata")

            tl = MagicMock()
            tl.GetName.return_value = "LongTL"
            tl.GetStartFrame.return_value = 0
            tl.GetEndFrame.return_value = 1000

            proj = MagicMock()
            proj.SetRenderSettings.return_value = True
            proj.AddRenderJob.return_value = "job-long-1"
            proj.StartRendering.return_value = True
            proj.IsRenderingInProgress.return_value = True

            # 1a. Progressing render lasting 900s (> old 600s cap) succeeds
            now = {"t": 1000.0}
            statuses = [
                {"JobStatus": "Rendering", "CompletionPercentage": 15},
                {"JobStatus": "Rendering", "CompletionPercentage": 40},
                {"JobStatus": "Rendering", "CompletionPercentage": 64},
                {"JobStatus": "Rendering", "CompletionPercentage": 88},
                {"JobStatus": "Complete", "CompletionPercentage": 100},
            ]
            idx = {"i": 0}
            pcts = []

            def fake_status(_pid):
                st = statuses[min(idx["i"], len(statuses) - 1)]
                idx["i"] += 1
                now["t"] += 225.0  # 4 * 225s = 900s total, each step < 300s inactivity
                return st

            proj.GetRenderJobStatus.side_effect = fake_status
            rh = _make_native_rh(timeline=tl, project=proj)

            with patch("api.resolve_handler.time.time", side_effect=lambda: now["t"]), \
                 patch("api.resolve_handler.time.sleep", return_value=None):
                res = rh.render_audio(
                    "long_ok", td, timeline_name="LongTL", progress_callback=pcts.append
                )

            self.assertEqual(res, out_wav)
            self.assertIsNone(rh.last_render_audio_error)
            self.assertEqual(pcts, [15, 40, 64, 88, 100])
            proj.DeleteRenderJob.assert_called_once_with("job-long-1")
            proj.DeleteAllRenderJobs.assert_not_called()

            # 1b. Byte growth keeps render alive past 600s even without CompletionPercentage
            proj.reset_mock()
            now_b = {"t": 5000.0}
            tick = {"n": 0}
            byte_wav = os.path.join(td, "byte_grow.wav")
            Path(byte_wav).write_bytes(b"RIFF" + b"\x00" * 100)

            def fake_status_bytes(_pid):
                tick["n"] += 1
                now_b["t"] += 200.0
                if tick["n"] <= 4:
                    # Append bytes on every poll -> 4 * 200s = 800s elapsed (>600s) without stall
                    with open(byte_wav, "ab") as f:
                        f.write(b"\x01" * 1024)
                    return {"JobStatus": "Rendering"}
                return {"JobStatus": "Complete"}

            proj.GetRenderJobStatus.side_effect = fake_status_bytes
            with patch("api.resolve_handler.time.time", side_effect=lambda: now_b["t"]), \
                 patch("api.resolve_handler.time.sleep", return_value=None):
                res_b = rh.render_audio("byte_grow", td, timeline_name="LongTL")

            self.assertEqual(res_b, byte_wav)
            self.assertIsNone(rh.last_render_audio_error)
            proj.DeleteRenderJob.assert_called_once_with("job-long-1")
            proj.DeleteAllRenderJobs.assert_not_called()

    def test_02_render_audio_stall_and_cancellation_native_and_bridge(self):
        with tempfile.TemporaryDirectory() as td:
            # 2a. Native 300s inactivity stall -> StopRendering + DeleteRenderJob(pid) + "stalled"
            tl = MagicMock()
            tl.GetName.return_value = "TL1"
            tl.GetStartFrame.return_value = 0
            tl.GetEndFrame.return_value = 500
            proj = MagicMock()
            proj.SetRenderSettings.return_value = True
            proj.AddRenderJob.return_value = "job-stall-1"
            proj.StartRendering.return_value = True
            proj.IsRenderingInProgress.return_value = True

            now = {"t": 1000.0}

            def fake_stall_status(_pid):
                now["t"] += 160.0
                return {"JobStatus": "Rendering", "CompletionPercentage": 20}

            proj.GetRenderJobStatus.side_effect = fake_stall_status
            rh = _make_native_rh(timeline=tl, project=proj)

            with patch("api.resolve_handler.time.time", side_effect=lambda: now["t"]), \
                 patch("api.resolve_handler.time.sleep", return_value=None):
                res = rh.render_audio("stall_uid", td, timeline_name="TL1")

            self.assertIsNone(res)
            self.assertEqual(rh.last_render_audio_error, "stalled")
            proj.StopRendering.assert_called_once()
            proj.DeleteRenderJob.assert_called_once_with("job-stall-1")
            proj.DeleteAllRenderJobs.assert_not_called()

            # 2b. Native user cancellation -> StopRendering + DeleteRenderJob(pid) + "cancelled"
            proj.reset_mock()
            proj.GetRenderJobStatus.side_effect = None
            proj.GetRenderJobStatus.return_value = {"JobStatus": "Rendering", "CompletionPercentage": 10}
            cancel_flag = {"c": False}

            def is_cancelled_after_poll():
                val = cancel_flag["c"]
                cancel_flag["c"] = True
                return val

            with patch("api.resolve_handler.time.sleep", return_value=None):
                res_nat_cancel = rh.render_audio(
                    "cancel_uid", td, timeline_name="TL1", is_cancelled_cb=is_cancelled_after_poll
                )

            self.assertIsNone(res_nat_cancel)
            self.assertEqual(rh.last_render_audio_error, "cancelled")
            proj.StopRendering.assert_called_once()
            proj.DeleteRenderJob.assert_called_once_with("job-stall-1")

            # 2c. Bridge user cancellation -> CancelAudioRender + "cancelled"
            from api.resolve_handler import ResolveHandler

            rh_b = ResolveHandler.__new__(ResolveHandler)
            rh_b.backend = "bridge"
            rh_b.os_doc = None
            rh_b.bridge_client = MagicMock()
            cancel_calls = []

            def fake_bridge_call(fn_name, args=None, timeout_secs=10.0):
                if fn_name == "StartAudioRender":
                    return {"ok": True, "job_id": "br-cancel-1"}
                if fn_name == "CancelAudioRender":
                    cancel_calls.append(args)
                    return {"ok": True}
                return {"ok": True, "state": "rendering", "in_progress": True, "progress": 5}

            rh_b.bridge_client.call.side_effect = fake_bridge_call
            with patch("api.resolve_handler.time.sleep", return_value=None):
                res_b_cancel = rh_b.render_audio("br_uid", td, is_cancelled_cb=lambda: True)

            self.assertIsNone(res_b_cancel)
            self.assertEqual(rh_b.last_render_audio_error, "cancelled")

            # Also verify cancellation mid-poll calls CancelAudioRender
            checks = {"n": 0}

            def cancel_on_second_check():
                checks["n"] += 1
                return checks["n"] >= 2

            with patch("api.resolve_handler.time.sleep", return_value=None):
                res_b_cancel2 = rh_b.render_audio("br_uid", td, is_cancelled_cb=cancel_on_second_check)

            self.assertIsNone(res_b_cancel2)
            self.assertEqual(rh_b.last_render_audio_error, "cancelled")
            self.assertEqual(cancel_calls, [{"job_id": "br-cancel-1"}])

    def test_03_audio_engine_stalled_render_sets_stalled_user_error(self):
        from engine.audio_engine import AudioEngine, PipelineUserError

        for mode in ("fast_silence", "transcribe_audio"):
            with tempfile.TemporaryDirectory() as td:
                engine = AudioEngine.__new__(AudioEngine)
                engine.os_doc = MagicMock()
                engine.os_doc.get_all_prefs.return_value = {}
                engine.os_doc.is_win = False
                engine.os_doc.is_mac = False
                engine.resolve_handler = MagicMock()
                engine.resolve_handler.timeline = MagicMock()
                engine.resolve_handler.timeline.GetName.return_value = "TL1"
                engine.resolve_handler.fps = 24.0
                engine.resolve_handler.get_direct_audio_info.return_value = None
                engine.resolve_handler.get_selected_tracks_end_seconds.return_value = None
                engine.resolve_handler.render_audio.return_value = None
                engine.resolve_handler.last_render_audio_error = "stalled"
                engine.last_pipeline_error = None
                engine._is_analysis_cancelled = lambda: False
                engine._resolve_working_ffmpeg = lambda: "ffmpeg"
                engine.resolve_transcription_backend = lambda _d: ("cpu_fw", "CPU")
                engine.get_recommended_whisper_model = lambda _b: "tiny"
                engine._get_system_ram_gb = lambda: 16.0
                engine._get_available_ram_gb = lambda: 8.0
                engine.txt = lambda k, default="": f"LOC:{k}"

                progress_vals = []
                settings = {"timeline_name": "TL1"}
                with patch("osdoc.get_resolve_exchange_temp_dir", return_value=td):
                    if mode == "fast_silence":
                        out = engine.run_fast_silence_pipeline(
                            settings, callback_progress=progress_vals.append
                        )
                        self.assertEqual(out, (None, None))
                    else:
                        out = engine.run_analysis_pipeline(
                            settings, callback_progress=progress_vals.append
                        )
                        self.assertEqual(out, (None, None))

                self.assertIsNotNone(engine.last_pipeline_error)
                exc_obj, _ = engine.last_pipeline_error
                self.assertIsInstance(exc_obj, PipelineUserError)
                self.assertEqual(str(exc_obj), "LOC:err_resolve_render_stalled")
                kw = engine.resolve_handler.render_audio.call_args.kwargs
                self.assertTrue(callable(kw.get("progress_callback")))
                self.assertIs(kw.get("is_cancelled_cb"), engine._is_analysis_cancelled)
                progress_vals.clear()
                kw["progress_callback"](50)
                self.assertEqual(progress_vals, [25 if mode == "fast_silence" else 32])

    def test_04_get_direct_audio_info_multifile_and_guards_native_and_bridge(self):
        from api.resolve_handler import ResolveHandler

        with tempfile.TemporaryDirectory() as td:
            f1 = os.path.join(td, "cam1.wav")
            f2 = os.path.join(td, "cam2.wav")
            Path(f1).write_bytes(b"RIFF1")
            Path(f2).write_bytes(b"RIFF2")

            # --- Bridge path ---
            rh_b = ResolveHandler.__new__(ResolveHandler)
            rh_b.backend = "bridge"
            rh_b.fps = 29.97
            rh_b.bridge_start_frame = 0
            rh_b.os_doc = None
            rh_b.project = None
            rh_b.bridge_client = MagicMock()

            with patch.object(rh_b, "_count_source_audio_streams", return_value=1):
                # 4a. 2 non-overlapping files + stereo duplicate on same f1 -> multi_source
                rh_b.bridge_client.call.return_value = {
                    "ok": True,
                    "fps": 29.97,
                    "tl_start_frame": 86400,
                    "clips": [
                        {"track_type": "audio", "start_frame": 86430, "rel_start_frame": 30, "duration": 60, "left_offset": 0, "file_path": f1, "clip_enabled": True, "clip_speed": 100.0},
                        {"track_type": "audio", "start_frame": 86430, "rel_start_frame": 30, "duration": 60, "left_offset": 0, "file_path": f1, "clip_enabled": True, "clip_speed": 100.0},
                        {"track_type": "audio", "start_frame": 86520, "rel_start_frame": 120, "duration": 90, "left_offset": 15, "file_path": f2, "clip_enabled": True, "clip_speed": 100.0},
                    ],
                }
                info_b = rh_b.get_direct_audio_info("TL1")
                self.assertIsNotNone(info_b)
                self.assertEqual(info_b["mode"], "multi_source")
                self.assertEqual(info_b["source_files"], [f1, f2])
                self.assertEqual(info_b["source_file"], f1)
                self.assertAlmostEqual(info_b["fps"], 30000.0 / 1001.0, places=6)
                self.assertEqual(len(info_b["clips"]), 2)
                self.assertAlmostEqual(info_b["clips"][0]["tl_start_s"], 30.0 / (30000.0 / 1001.0), places=5)
                self.assertAlmostEqual(info_b["clips"][1]["tl_start_s"], 120.0 / (30000.0 / 1001.0), places=5)

                # 4b. Simultaneous clips from 2 DIFFERENT files -> NOT deduplicated -> overlap -> None
                rh_b.bridge_client.call.return_value = {
                    "ok": True,
                    "fps": 29.97,
                    "tl_start_frame": 0,
                    "clips": [
                        {"track_type": "audio", "start_frame": 0, "duration": 60, "left_offset": 0, "file_path": f1},
                        {"track_type": "audio", "start_frame": 0, "duration": 60, "left_offset": 0, "file_path": f2},
                    ],
                }
                self.assertIsNone(rh_b.get_direct_audio_info("TL1"))

                # 4c. Compound clip (audio clip with empty file_path) -> None
                rh_b.bridge_client.call.return_value = {
                    "ok": True,
                    "fps": 24.0,
                    "tl_start_frame": 0,
                    "clips": [
                        {"track_type": "audio", "start_frame": 0, "duration": 48, "left_offset": 0, "file_path": f1},
                        {"track_type": "audio", "start_frame": 48, "duration": 48, "left_offset": 0, "file_path": ""},
                    ],
                }
                self.assertIsNone(rh_b.get_direct_audio_info("TL1"))

                # 4d. Speed / FX / disabled on 2nd file -> None
                for bad_clip in (
                    {"track_type": "audio", "start_frame": 60, "duration": 30, "left_offset": 0, "file_path": f2, "clip_speed": 125.0},
                    {"track_type": "audio", "start_frame": 60, "duration": 30, "left_offset": 0, "file_path": f2, "audio_fx": "EQ"},
                    {"track_type": "audio", "start_frame": 60, "duration": 30, "left_offset": 0, "file_path": f2, "clip_enabled": False},
                ):
                    rh_b.bridge_client.call.return_value = {
                        "ok": True,
                        "fps": 24.0,
                        "tl_start_frame": 0,
                        "clips": [
                            {"track_type": "audio", "start_frame": 0, "duration": 48, "left_offset": 0, "file_path": f1},
                            bad_clip,
                        ],
                    }
                    self.assertIsNone(rh_b.get_direct_audio_info("TL1"))

                # 4e. >32 source files cap -> None
                many_clips = []
                for k in range(33):
                    fk = os.path.join(td, f"src_{k}.wav")
                    Path(fk).write_bytes(b"RIFF")
                    many_clips.append({"track_type": "audio", "start_frame": k * 24, "duration": 24, "left_offset": 0, "file_path": fk})
                rh_b.bridge_client.call.return_value = {"ok": True, "fps": 24.0, "tl_start_frame": 0, "clips": many_clips}
                self.assertIsNone(rh_b.get_direct_audio_info("TL1"))

            # 4f. Decision 6A multi-stream on 2nd file -> None (Bridge)
            rh_b.bridge_client.call.return_value = {
                "ok": True,
                "fps": 24.0,
                "tl_start_frame": 0,
                "clips": [
                    {"track_type": "audio", "start_frame": 0, "duration": 24, "left_offset": 0, "file_path": f1},
                    {"track_type": "audio", "start_frame": 24, "duration": 24, "left_offset": 0, "file_path": f2},
                ],
            }
            with patch.object(rh_b, "_count_source_audio_streams", side_effect=lambda p: 2 if p == f2 else 1):
                self.assertIsNone(rh_b.get_direct_audio_info("TL1"))

            # --- Native path ---
            def _make_item(start_f, dur_f, left_f, fp, speed="100.00", fx="", enabled=True):
                pi = MagicMock()
                pi.GetClipProperty.side_effect = lambda k: fp if k == "File Path" else ""
                it = MagicMock()
                it.GetStart.return_value = start_f
                it.GetDuration.return_value = dur_f
                it.GetLeftOffset.return_value = left_f
                it.GetMediaPoolItem.return_value = pi
                it.GetClipEnabled.return_value = enabled
                it.GetProperty.side_effect = lambda k: speed if k == "Clip Speed" else (fx if k == "Audio FX" else "")
                return it

            tl_n = MagicMock()
            tl_n.GetSetting.return_value = "29.97"
            tl_n.GetTrackCount.return_value = 2
            tl_n.GetStartFrame.return_value = 86400
            tl_n.GetIsTrackEnabled.return_value = True
            tl_n.GetItemListInTrack.side_effect = lambda _t, tr: (
                [_make_item(86430, 60, 0, f1), _make_item(86520, 90, 15, f2)]
                if tr == 1
                else [_make_item(86430, 60, 0, f1)]  # stereo duplicate of f1 on A2
            )

            rh_n = _make_native_rh(timeline=tl_n)
            with patch.object(rh_n, "_count_source_audio_streams", return_value=1):
                info_n = rh_n.get_direct_audio_info("TL1")
            self.assertIsNotNone(info_n)
            self.assertEqual(info_n["mode"], "multi_source")
            self.assertEqual(info_n["source_files"], [f1, f2])
            self.assertAlmostEqual(info_n["fps"], 30000.0 / 1001.0, places=6)
            self.assertEqual(len(info_n["clips"]), 2)

            # Native simultaneous clips from DIFFERENT files on A1 & A2 -> NOT deduplicated -> overlap -> None
            tl_n.GetItemListInTrack.side_effect = lambda _t, tr: (
                [_make_item(86400, 60, 0, f1)] if tr == 1 else [_make_item(86400, 60, 0, f2)]
            )
            with patch.object(rh_n, "_count_source_audio_streams", return_value=1):
                self.assertIsNone(rh_n.get_direct_audio_info("TL1"))

            # Native Decision 6A multi-stream on 2nd file -> None
            tl_n.GetItemListInTrack.side_effect = lambda _t, tr: (
                [_make_item(86400, 60, 0, f1), _make_item(86460, 60, 0, f2)] if tr == 1 else []
            )
            with patch.object(rh_n, "_count_source_audio_streams", side_effect=lambda p: 2 if p == f2 else 1):
                self.assertIsNone(rh_n.get_direct_audio_info("TL1"))

    def test_05_real_ffmpeg_multifile_extract_audio_direct_roundtrip(self):
        import osdoc
        from engine.audio_engine import AudioEngine

        doc = osdoc.OSDoctor()
        ffmpeg_bin = doc.get_ffmpeg_cmd() or shutil.which("ffmpeg")
        self.assertTrue(ffmpeg_bin, "Real ffmpeg binary required")

        engine = object.__new__(AudioEngine)
        engine.os_doc = doc
        engine.ffmpeg_cmd = ffmpeg_bin
        engine.txt = lambda k, *a, **kw: k

        with tempfile.TemporaryDirectory() as td:
            src1 = os.path.join(td, "src1_44k_st.wav")
            src2 = os.path.join(td, "src2_48k_mono.wav")
            out_wav = os.path.join(td, "out_multi.wav")

            subprocess.run(
                [
                    ffmpeg_bin, "-y", "-nostdin",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=0.8:sample_rate=44100",
                    "-ac", "2", src1,
                ],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True,
            )
            subprocess.run(
                [
                    ffmpeg_bin, "-y", "-nostdin",
                    "-f", "lavfi", "-i", "sine=frequency=880:duration=0.8:sample_rate=48000",
                    "-ac", "1", src2,
                ],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True,
            )

            # 0.25s offset + 0.60s clip1 + 0.50s gap + 0.60s clip2 = 1.95s
            ok = engine._extract_audio_direct(
                {
                    "mode": "multi_source",
                    "source_file": src1,
                    "source_files": [src1, src2],
                    "clips": [
                        {"src_in_s": 0.10, "duration_s": 0.60, "tl_start_s": 0.25, "file_path": src1},
                        {"src_in_s": 0.10, "duration_s": 0.60, "tl_start_s": 1.35, "file_path": src2},
                    ],
                },
                out_wav,
            )
            self.assertTrue(ok)
            with wave.open(out_wav, "rb") as wf:
                self.assertEqual(wf.getframerate(), 48000)
                self.assertEqual(wf.getnchannels(), 1)
                dur = wf.getnframes() / float(wf.getframerate())
            self.assertAlmostEqual(dur, 1.95, delta=0.05)

            # Silence in leading offset and middle gap; strong signal in both clips
            self.assertLess(_wav_rms_window(out_wav, 0.02, 0.20), 10.0)
            self.assertGreater(_wav_rms_window(out_wav, 0.30, 0.80), 1000.0)
            self.assertLess(_wav_rms_window(out_wav, 0.90, 1.30), 10.0)
            self.assertGreater(_wav_rms_window(out_wav, 1.40, 1.90), 1000.0)

    def test_06_proxy_render_over_600s_and_stall_switch_native_and_bridge(self):
        from api.resolve_handler import ResolveHandler

        with tempfile.TemporaryDirectory() as td:
            out_mp4 = os.path.join(td, "px_uid.mp4")
            Path(out_mp4).write_bytes(b"MP4DATA" * 64)

            # 6a. Bridge proxy >600s (750s) succeeds while progress advances
            rh_b = ResolveHandler.__new__(ResolveHandler)
            rh_b.backend = "bridge"
            rh_b.os_doc = None
            rh_b.bridge_client = MagicMock()
            now_b = {"t": 1000.0}
            # Advance 25s per poll (<30s stall threshold) across 30 polls = 750s (>600s)
            idx_b2 = {"i": 0}

            def fake_bridge_px_gradual(fn_name, args=None, timeout_secs=10.0):
                if fn_name == "StartVideoProxyRender":
                    return {"ok": True, "job_id": "px-1", "format": "mp4", "codec": "H264", "desc": "H.264"}
                if fn_name == "PollVideoProxyRender":
                    idx_b2["i"] += 1
                    now_b["t"] += 25.0
                    if idx_b2["i"] <= 30:
                        return {"ok": True, "state": "rendering", "in_progress": True, "progress": idx_b2["i"] * 3}
                    return {"ok": True, "state": "complete", "progress": 100, "file_path": out_mp4}
                return {"ok": True}

            rh_b.bridge_client.call.side_effect = fake_bridge_px_gradual
            with patch("api.resolve_handler.time.time", side_effect=lambda: now_b["t"]), \
                 patch("api.resolve_handler.time.sleep", return_value=None):
                got_b = rh_b.render_timeline_video_proxy("TL1", td, "px_uid")
            self.assertEqual(got_b, out_mp4)

            # 6b. Native proxy >600s (750s) succeeds, and 30s stall switches codec
            tl_n = MagicMock()
            tl_n.GetName.return_value = "TL1"
            proj = MagicMock()
            proj.GetRenderPresetList.return_value = ["YouTube 1080p"]
            proj.GetRenderFormats.return_value = {"MP4": "mp4", "QuickTime": "mov"}
            proj.GetRenderCodecs.side_effect = lambda fmt: {"H.264": "H264"} if fmt in ("mp4", "MP4") else {"DNxHR LB": "DNxHR_LB"}
            chosen = []
            proj.SetCurrentRenderFormatAndCodec.side_effect = lambda f, c: (chosen.append((f, c)), True)[1]
            proj.GetCurrentRenderFormatAndCodec.side_effect = lambda: {"format": chosen[-1][0], "codec": chosen[-1][1]} if chosen else {}
            proj.SetRenderSettings.return_value = True
            proj.AddRenderJob.return_value = "px-nat-1"
            proj.StartRendering.return_value = True
            proj.IsRenderingInProgress.return_value = True

            now_n = {"t": 2000.0}
            n_poll = {"i": 0}

            def fake_nat_status(_pid):
                n_poll["i"] += 1
                now_n["t"] += 25.0
                if n_poll["i"] <= 30:
                    return {"JobStatus": "Rendering", "CompletionPercentage": n_poll["i"] * 3}
                return {"JobStatus": "Complete", "CompletionPercentage": 100}

            proj.GetRenderJobStatus.side_effect = fake_nat_status
            rh_n = _make_native_rh(timeline=tl_n, project=proj)

            with patch("api.resolve_handler.time.time", side_effect=lambda: now_n["t"]), \
                 patch("api.resolve_handler.time.sleep", return_value=None):
                got_n = rh_n.render_timeline_video_proxy("TL1", td, "px_uid")
            self.assertEqual(got_n, out_mp4)

            # 30s stall on first codec cancels & retries second codec
            out_mov = os.path.join(td, "px_uid2.mov")
            Path(out_mov).write_bytes(b"MOVDATA" * 64)
            chosen.clear()
            proj.reset_mock()
            job_ids = ["px-stall", "px-ok"]
            proj.AddRenderJob.side_effect = lambda: job_ids.pop(0)
            now_s = {"t": 3000.0}

            def fake_stall_then_ok(pid):
                if pid == "px-stall":
                    now_s["t"] += 16.0
                    return {"JobStatus": "Rendering", "CompletionPercentage": 12}
                return {"JobStatus": "Complete", "CompletionPercentage": 100}

            proj.GetRenderJobStatus.side_effect = fake_stall_then_ok
            with patch("api.resolve_handler.time.time", side_effect=lambda: now_s["t"]), \
                 patch("api.resolve_handler.time.sleep", return_value=None):
                got_s = rh_n.render_timeline_video_proxy("TL1", td, "px_uid2")
            self.assertEqual(got_s, out_mov)
            proj.StopRendering.assert_called()

    def test_07_split_audio_merge_and_oversized_wav_safety(self):
        from api.resolve_handler import ResolveHandler
        from engine.audio_extraction import AudioExtractionMixin
        from engine.asr_v2 import decode_audio_16k
        from engine.waveform import WaveformExtractor

        with tempfile.TemporaryDirectory() as td:
            # 7a. _resolve_rendered_audio_output: -nostdin, stdin=DEVNULL, -ac 1, dynamic timeout >= 180
            p_l = os.path.join(td, "split_uid_A01_L.wav")
            p_r = os.path.join(td, "split_uid_A01_R.wav")
            out_m = os.path.join(td, "split_uid.wav")
            Path(p_l).write_bytes(b"L" * 2048)
            Path(p_r).write_bytes(b"R" * 2048)

            rh = ResolveHandler.__new__(ResolveHandler)
            rh.os_doc = MagicMock()
            rh.os_doc.get_ffmpeg_cmd.return_value = "ffmpeg"
            rh.os_doc.get_subprocess_kwargs.return_value = {}

            captured = {}

            def fake_run(cmd, **kw):
                captured["cmd"] = cmd
                captured["kw"] = kw
                Path(out_m).write_bytes(b"RIFF....WAVE")
                return SimpleNamespace(returncode=0)

            with patch("subprocess.run", side_effect=fake_run):
                merged = rh._resolve_rendered_audio_output(td, "split_uid")

            self.assertEqual(merged, out_m)
            self.assertIn("-nostdin", captured["cmd"])
            self.assertEqual(captured["kw"].get("stdin"), subprocess.DEVNULL)
            ac_idx = captured["cmd"].index("-ac")
            self.assertEqual(captured["cmd"][ac_idx + 1], "1")
            self.assertGreaterEqual(captured["kw"].get("timeout", 0), 180)

            # 7b. _get_audio_duration skips wave.open() on >=3.8 GiB and falls back to ffprobe
            big_wav = os.path.join(td, "huge.wav")
            Path(big_wav).write_bytes(b"RF64")
            dummy_ext = AudioExtractionMixin()
            dummy_ext.ffmpeg_cmd = "ffmpeg"
            dummy_ext.os_doc = MagicMock()
            dummy_ext.os_doc.is_win = False
            dummy_ext.os_doc.get_ffprobe_cmd.return_value = big_wav  # existing path check passes
            dummy_ext.os_doc.get_subprocess_kwargs.return_value = {}

            with patch("os.path.getsize", return_value=4_100_000_000), \
                 patch("wave.open", side_effect=AssertionError("wave.open must be skipped >= 3.8 GiB")), \
                 patch("engine.audio_extraction.subprocess.run", return_value=SimpleNamespace(stdout="25200.5\n", stderr="")) as mock_probe:
                dur_big = dummy_ext._get_audio_duration(big_wav)

            self.assertAlmostEqual(dur_big, 25200.5, places=3)
            self.assertTrue(mock_probe.called)

            # 7c. decode_audio_16k skips wave.open() on >=3.8 GiB and uses FFmpeg pipe
            pcm_bytes = np.array([0.25, -0.25], dtype=np.float32).tobytes()
            with patch("os.path.getsize", return_value=4_100_000_000), \
                 patch("wave.open", side_effect=AssertionError("wave.open must be skipped >= 3.8 GiB")), \
                 patch("engine.asr_v2.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=pcm_bytes, stderr=b"")) as mock_dec:
                arr = decode_audio_16k(big_wav, ffmpeg_cmd="ffmpeg")
            self.assertEqual(len(arr), 2)
            self.assertTrue(mock_dec.called)

            # 7d. WaveformExtractor.extract_from_file skips wave.open() on >=3.8 GiB & scales timeout
            import io
            pcm16 = np.zeros(1600, dtype=np.int16).tobytes()
            wait_timeouts = []

            class _FakeWFProc:
                def __init__(self, *args, **kwargs):
                    self.stdout = io.BytesIO(pcm16)
                    self.returncode = 0

                def poll(self):
                    return self.returncode

                def wait(self, timeout=None):
                    wait_timeouts.append(timeout)
                    return self.returncode

            with patch("os.path.getsize", return_value=4_000_000_000), \
                 patch("wave.open", side_effect=AssertionError("wave.open must be skipped >= 3.8 GiB")), \
                 patch("engine.waveform.subprocess.Popen", side_effect=_FakeWFProc) as mock_wf:
                peaks = WaveformExtractor.extract_from_file(big_wav, ffmpeg_cmd="ffmpeg")
            self.assertIsNotNone(peaks)
            self.assertTrue(mock_wf.called)
            self.assertTrue(wait_timeouts and wait_timeouts[0] > 60)

    def test_08_i18n_err_resolve_render_stalled_parity_and_no_long_dashes(self):
        i18n_dir = ROOT / "src" / "i18n"
        locale_files = sorted(glob.glob(str(i18n_dir / "*.json")))
        self.assertEqual(len(locale_files), 11)

        en_data = json.loads((i18n_dir / "en.json").read_text(encoding="utf-8"))
        en_keys = set(en_data.keys())
        self.assertIn("err_resolve_render_stalled", en_keys)

        for lf in locale_files:
            data = json.loads(Path(lf).read_text(encoding="utf-8"))
            self.assertEqual(set(data.keys()), en_keys, f"Key mismatch in {lf}")
            val = data.get("err_resolve_render_stalled", "")
            self.assertIsInstance(val, str)
            self.assertTrue(val.strip(), f"Empty err_resolve_render_stalled in {lf}")
            self.assertNotIn("\u2014", val, f"Em-dash in {lf}")
            self.assertNotIn("\u2013", val, f"En-dash in {lf}")
            self.assertNotIn("5 minutes", val.lower(), f"Hardcoded 5 minutes in {lf}")

    def test_09_finite_loop_guards_and_mid_render_exception_cleanup(self):
        from api.resolve_handler import ResolveHandler

        with tempfile.TemporaryDirectory() as td:
            # 9a. Bridge render_audio() with repeated {} / None poll_res -> cancels after 5 polls
            rh_b = ResolveHandler.__new__(ResolveHandler)
            rh_b.backend = "bridge"
            rh_b.os_doc = None
            rh_b.bridge_client = MagicMock()
            cancel_audio_calls = []
            poll_seq = [{}, None, {}, None, {}]

            def fake_aud_empty(fn_name, args=None, timeout_secs=10.0):
                if fn_name == "StartAudioRender":
                    return {"ok": True, "job_id": "aud-empty"}
                if fn_name == "PollAudioRender":
                    return poll_seq.pop(0) if poll_seq else {}
                if fn_name == "CancelAudioRender":
                    cancel_audio_calls.append(args)
                    return {"ok": True}
                return {"ok": True}

            rh_b.bridge_client.call.side_effect = fake_aud_empty
            with patch("api.resolve_handler.time.sleep", return_value=None):
                res_empty = rh_b.render_audio("uid_empty", td)
            self.assertIsNone(res_empty)
            self.assertEqual(rh_b.last_render_audio_error, "failed")
            self.assertEqual(cancel_audio_calls, [{"job_id": "aud-empty"}])

            # 9b. Bridge render_audio() with state="rendering", in_progress=False -> aborts after 3 ticks
            cancel_audio_calls.clear()
            poll_ticks = {"n": 0}

            def fake_aud_inprog_false(fn_name, args=None, timeout_secs=10.0):
                if fn_name == "StartAudioRender":
                    return {"ok": True, "job_id": "aud-hang"}
                if fn_name == "PollAudioRender":
                    poll_ticks["n"] += 1
                    return {"ok": True, "state": "rendering", "in_progress": False, "progress": 33}
                if fn_name == "CancelAudioRender":
                    cancel_audio_calls.append(args)
                    return {"ok": True}
                return {"ok": True}

            rh_b.bridge_client.call.side_effect = fake_aud_inprog_false
            with patch("api.resolve_handler.time.sleep", return_value=None):
                res_hang = rh_b.render_audio("uid_hang", td)
            self.assertIsNone(res_hang)
            self.assertEqual(rh_b.last_render_audio_error, "failed")
            self.assertEqual(poll_ticks["n"], 3)
            self.assertEqual(cancel_audio_calls, [{"job_id": "aud-hang"}])

            # 9c. Bridge render_timeline_video_proxy() finite termination across 5 scenarios
            out_mp4 = os.path.join(td, "px_rec.mp4")
            Path(out_mp4).write_bytes(b"MP4DATA" * 64)

            scenarios = [
                ("empty_polls", lambda _n, _now: None),
                ("queued_idle", lambda _n, now: (now.__setitem__("t", now["t"] + 4.5), {"ok": True, "state": "queued", "in_progress": False})[1]),
                ("rendering_not_in_prog", lambda _n, _now: {"ok": True, "state": "rendering", "in_progress": False, "progress": 10}),
                ("cancelled_state", lambda _n, _now: {"ok": True, "state": "cancelled", "in_progress": False}),
                ("complete_no_path", lambda _n, _now: {"ok": True, "state": "complete", "progress": 100, "file_path": ""}),
            ]
            for s_name, s_fn in scenarios:
                now_px = {"t": 1000.0}
                attempt_no = {"a": 0}
                poll_cnt = {"n": 0}

                def fake_px_scenario(fn_name, args=None, timeout_secs=10.0, _s_fn=s_fn, _now=now_px, _att=attempt_no, _pc=poll_cnt):
                    if fn_name == "StartVideoProxyRender":
                        _att["a"] += 1
                        _pc["n"] = 0
                        return {"ok": True, "job_id": f"px-{_att['a']}", "format": "mp4" if _att["a"] == 1 else "mov", "codec": f"C{_att['a']}", "desc": f"D{_att['a']}"}
                    if fn_name == "PollVideoProxyRender":
                        _pc["n"] += 1
                        self.assertLessEqual(_pc["n"], 10, f"Bridge proxy scenario {s_name} looped too long")
                        if _att["a"] == 1:
                            return _s_fn(_pc["n"], _now)
                        return {"ok": True, "state": "complete", "progress": 100, "file_path": out_mp4}
                    return {"ok": True}

                rh_b.bridge_client.call.side_effect = fake_px_scenario
                with patch("api.resolve_handler.time.time", side_effect=lambda _now=now_px: _now["t"]), \
                     patch("api.resolve_handler.time.sleep", return_value=None):
                    got = rh_b.render_timeline_video_proxy("TL1", td, "px_rec")
                self.assertEqual(got, out_mp4, f"Scenario {s_name} should retry next codec and succeed")

            # 9d. Native render_timeline_video_proxy() finite termination on Rendering+in_prog=False and Queued+in_prog=False
            out_mov = os.path.join(td, "px_nat_rec.mov")
            Path(out_mov).write_bytes(b"MOVDATA" * 64)

            for nat_case in ("rendering_stopped", "queued_idle"):
                tl_n = MagicMock()
                tl_n.GetName.return_value = "TL1"
                proj = MagicMock()
                proj.GetRenderPresetList.return_value = ["YouTube 1080p"]
                proj.GetRenderFormats.return_value = {"MP4": "mp4", "QuickTime": "mov"}
                proj.GetRenderCodecs.side_effect = lambda fmt: {"H.264": "H264"} if fmt in ("mp4", "MP4") else {"DNxHR LB": "DNxHR_LB"}
                chosen = []
                proj.SetCurrentRenderFormatAndCodec.side_effect = lambda f, c: (chosen.append((f, c)), True)[1]
                proj.GetCurrentRenderFormatAndCodec.side_effect = lambda: {"format": chosen[-1][0], "codec": chosen[-1][1]} if chosen else {}
                proj.SetRenderSettings.return_value = True
                job_seq = ["nat-bad", "nat-ok"]
                proj.AddRenderJob.side_effect = lambda: job_seq.pop(0)
                proj.StartRendering.return_value = True
                proj.IsRenderingInProgress.return_value = False
                now_nat = {"t": 2000.0}
                nat_ticks = {"n": 0}

                def fake_nat_px(pid, _case=nat_case, _now=now_nat, _nt=nat_ticks):
                    if pid == "nat-bad":
                        _nt["n"] += 1
                        self.assertLessEqual(_nt["n"], 10, f"Native proxy case {_case} looped too long")
                        if _case == "rendering_stopped":
                            return {"JobStatus": "Rendering", "CompletionPercentage": 40}
                        _now["t"] += 4.5
                        return {"JobStatus": "Queued", "CompletionPercentage": 0}
                    return {"JobStatus": "Complete", "CompletionPercentage": 100}

                proj.GetRenderJobStatus.side_effect = fake_nat_px
                rh_n = _make_native_rh(timeline=tl_n, project=proj)
                with patch("api.resolve_handler.time.time", side_effect=lambda _now=now_nat: _now["t"]), \
                     patch("api.resolve_handler.time.sleep", return_value=None):
                    got_n = rh_n.render_timeline_video_proxy("TL1", td, "px_nat_rec")
                self.assertEqual(got_n, out_mov)
                if nat_case == "rendering_stopped":
                    proj.StopRendering.assert_called()

            # 9e. Native render_audio() mid-render exception calls StopRendering() before DeleteRenderJob(pid)
            tl_e = MagicMock()
            tl_e.GetName.return_value = "TL1"
            tl_e.GetStartFrame.return_value = 0
            tl_e.GetEndFrame.return_value = 240
            proj_e = MagicMock()
            proj_e.SetRenderSettings.return_value = True
            proj_e.AddRenderJob.return_value = "job-exc-1"
            proj_e.StartRendering.return_value = True
            call_order = []
            proj_e.IsRenderingInProgress.side_effect = RuntimeError("IPC boom")
            proj_e.StopRendering.side_effect = lambda: call_order.append("stop")
            proj_e.DeleteRenderJob.side_effect = lambda jid: call_order.append(("delete", jid))
            rh_e = _make_native_rh(timeline=tl_e, project=proj_e)

            res_exc = rh_e.render_audio("uid_exc", td, timeline_name="TL1")
            self.assertIsNone(res_exc)
            self.assertEqual(rh_e.last_render_audio_error, "failed")
            self.assertEqual(call_order, ["stop", ("delete", "job-exc-1")])


if __name__ == "__main__":
    unittest.main()
