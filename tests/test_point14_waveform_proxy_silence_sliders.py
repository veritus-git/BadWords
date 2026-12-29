#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: test_point14_waveform_proxy_silence_sliders.py
ROLE: Point 14 Regression Test Suite (Fast, < 3s target)
DESCRIPTION:
Verifies:
1. Streaming low-RAM cancellable WaveformExtractor parity (WAV + FFmpeg pipe),
   remainder/short-audio edge cases, cancellation cleanup, and hardened .npz cache.
2. Centralized engine.proxy_presets dimensions, encoder probing (-pix_fmt yuv420p),
   Resolve codec ranking (Linux Free QuickTime before APV, audio rejection),
   AudioEngine HW->CPU libx264 runtime fallback, live 1s FFmpeg proxy + cancel,
   and mux_audio_into_proxy (-nostdin, stdin=DEVNULL, target_height, cancel).
3. Decoupled gui.components.waveform subpackage & waveform_timeline facade compat,
   monkeypatch WaveformWorker compat, safe worker retirement, full clear() reset,
   sub-pixel drag jitter guard, word/silence overrides + Undo/Redo, multi-clip,
   and Alt/Shift/Ctrl wheel controls.
4. Disk-free 60 FPS SilencePanel live dragging (0 disk writes on 20 rapid moves),
   live _recalculate_cut_ranges() overlay, sliderReleased flush, Reset immediate
   update, #030 opacity invariant, and SilenceDetectWorker transient error safety.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

from engine.audio_engine import AudioEngine
from engine.proxy_presets import (
    CPU_LIBX264_PROXY_ARGS,
    is_audio_render_format_or_codec,
    is_hardware_encoder_args,
    parse_proxy_height,
    probe_fast_video_encoder_args,
    proxy_bbox_for_height,
    rank_resolve_proxy_candidate_entries,
    rank_resolve_proxy_candidates,
    resolve_proxy_dimensions,
    user_proxy_codec_tokens,
)
from api.resolve_py_bridge import ResolvePythonBridge, _is_audio_format_or_codec as bridge_is_audio
from engine.waveform import WaveformExtractor, WaveformPeaks
import gui.components.waveform_timeline as wf_facade
from gui.components.waveform import (
    build_filled_timeline_segments,
    choose_ruler_step,
    compute_visual_gain,
    compute_waveform_columns,
)
from gui.panels.silence_panel import build_silence_panel
from gui.controllers.background_lifecycle_controller import BackgroundLifecycleController
from handlers.analysis_worker import SilenceDetectWorker


_APP = QApplication.instance() or QApplication([])


def _write_synthetic_wav(path: str, samples_i16: np.ndarray, sr: int = 16000, channels: int = 1) -> str:
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples_i16.astype(np.int16).tobytes())
    return path


def _make_stub_main_window(engine=None, words_data=None):
    prefs = {
        "silence_cut": True,
        "silence_mark": False,
        "silence_auto_threshold": True,
        "silence_cut_pct": 100.0,
        "silence_min_dur": 0.20,
        "panel_silence_min_dur": 0.20,
        "silence_min_clip": 0.0,
        "silence_keep": 0.10,
        "panel_silence_threshold_db": -42.0,
    }
    if engine is None:
        engine = MagicMock()
        engine.ffmpeg_cmd = shutil.which("ffmpeg") or "ffmpeg"
        engine.load_preferences.return_value = dict(prefs)
        engine.save_preferences.return_value = None
        engine.calculate_timeline_structure_with_cuts.return_value = ([], [])
        engine.os_doc = SimpleNamespace(get_temp_folder=lambda: tempfile.gettempdir())

    saved_calls = []

    def _save_single_pref(k, v):
        saved_calls.append((k, v))
        prefs[k] = v

    win = SimpleNamespace(
        engine=engine,
        txt=lambda key, default="": default or key,
        _create_info_icon=lambda _k: __import__("PySide6.QtWidgets", fromlist=["QWidget"]).QWidget(),
        _save_single_pref=_save_single_pref,
        _saved_single_calls=saved_calls,
        _refresh_cut_preview=MagicMock(),
        _trigger_silence_recompute=MagicMock(),
        _update_silence_stats=MagicMock(),
        _update_color_legend=MagicMock(),
        _update_text_cut_preview=MagicMock(),
        _save_silence_toggles_prefs=MagicMock(),
        _is_live_transcribing=False,
        undo_manager=SimpleNamespace(push=MagicMock(), clear=MagicMock()),
        text_canvas=SimpleNamespace(
            words_data=words_data if words_data is not None else [],
            update=MagicMock(),
            rebuild_from_words=MagicMock(),
        ),
    )
    return win, prefs


class TestPoint14WaveformStreamingAndCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bw_pt14_wf_")
        self.ffmpeg = shutil.which("ffmpeg")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_streaming_wav_matches_generate_peaks_including_remainder_and_short(self):
        sr = 16000
        # 1.015s with non-aligned trailing samples (chunk_size=40 at pps=400)
        n = sr + 257
        t = np.arange(n, dtype=np.float32) / float(sr)
        sig = (0.65 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
        i16 = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
        wav_path = _write_synthetic_wav(os.path.join(self.tmp, "parity.wav"), i16, sr=sr)

        expected = WaveformExtractor.generate_peaks(i16, sample_rate=sr, points_per_second=400)
        actual = WaveformExtractor.extract_from_file(wav_path, points_per_second=400, cache_dir=self.tmp)

        self.assertIsNotNone(actual)
        self.assertEqual(actual.num_points, expected.num_points)
        np.testing.assert_allclose(actual.peaks_min, expected.peaks_min, atol=1e-6)
        np.testing.assert_allclose(actual.peaks_max, expected.peaks_max, atol=1e-6)
        np.testing.assert_allclose(actual.peaks_rms, expected.peaks_rms, atol=1e-6)

        # Very short audio (< 1 chunk_size samples)
        short_i16 = np.array([0, 12000, -8000, 4000, -2000], dtype=np.int16)
        short_wav = _write_synthetic_wav(os.path.join(self.tmp, "short.wav"), short_i16, sr=sr)
        short_exp = WaveformExtractor.generate_peaks(short_i16, sample_rate=sr, points_per_second=400)
        short_act = WaveformExtractor.extract_from_file(short_wav, points_per_second=400)
        self.assertIsNotNone(short_act)
        self.assertEqual(short_act.num_points, 1)
        np.testing.assert_allclose(short_act.peaks_max, short_exp.peaks_max, atol=1e-6)
        np.testing.assert_allclose(short_act.peaks_min, short_exp.peaks_min, atol=1e-6)

    def test_streaming_ffmpeg_pipe_parity_and_cancel(self):
        if not self.ffmpeg:
            self.skipTest("ffmpeg not installed")
        sr = 16000
        t = np.arange(sr // 2, dtype=np.float32) / float(sr)
        i16 = (np.sin(2.0 * np.pi * 440.0 * t) * 18000.0).astype(np.int16)
        wav_path = _write_synthetic_wav(os.path.join(self.tmp, "src.wav"), i16, sr=sr)
        flac_path = os.path.join(self.tmp, "src.flac")
        subprocess.run(
            [self.ffmpeg, "-y", "-nostdin", "-v", "error", "-i", wav_path, flac_path],
            stdin=subprocess.DEVNULL,
            check=True,
        )

        # Decode via FFmpeg pipe path (FLAC skips wave fast path)
        peaks = WaveformExtractor.extract_from_file(
            flac_path, points_per_second=400, cache_dir=self.tmp, ffmpeg_cmd=self.ffmpeg
        )
        self.assertIsNotNone(peaks)
        self.assertGreater(peaks.num_points, 150)
        self.assertTrue(np.all(np.isfinite(peaks.peaks_max)))

        # Cancellation aborts before writing .npz
        cancel_cache = os.path.join(self.tmp, "cancel_cache")
        os.makedirs(cancel_cache, exist_ok=True)
        res_wav = WaveformExtractor.extract_from_file(
            wav_path, points_per_second=400, cache_dir=cancel_cache, is_cancelled_cb=lambda: True
        )
        res_flac = WaveformExtractor.extract_from_file(
            flac_path, points_per_second=400, cache_dir=cancel_cache, ffmpeg_cmd=self.ffmpeg,
            is_cancelled_cb=lambda: True,
        )
        self.assertIsNone(res_wav)
        self.assertIsNone(res_flac)
        self.assertEqual(os.listdir(cancel_cache), [])

    def test_corrupt_nan_bad_pps_and_mismatched_npz_self_heal(self):
        cases = [
            ("nan.npz", dict(min=np.array([np.nan], np.float32), max=np.array([0.1], np.float32), rms=np.array([0.1], np.float32), duration=np.float32(1.0), sample_rate=np.int32(16000), pps=np.int32(400))),
            ("bad_pps.npz", dict(min=np.array([-0.1], np.float32), max=np.array([0.1], np.float32), rms=np.array([0.05], np.float32), duration=np.float32(1.0), sample_rate=np.int32(16000), pps=np.int32(0))),
            ("bad_dur.npz", dict(min=np.array([-0.1], np.float32), max=np.array([0.1], np.float32), rms=np.array([0.05], np.float32), duration=np.float32(-1.0), sample_rate=np.int32(16000), pps=np.int32(400))),
            ("mismatch.npz", dict(min=np.array([-0.1, -0.2], np.float32), max=np.array([0.1], np.float32), rms=np.array([0.05, 0.1], np.float32), duration=np.float32(1.0), sample_rate=np.int32(16000), pps=np.int32(400))),
            ("rms_mismatch.npz", dict(min=np.array([-0.1, -0.2], np.float32), max=np.array([0.1, 0.2], np.float32), rms=np.array([0.05], np.float32), duration=np.float32(1.0), sample_rate=np.int32(16000), pps=np.int32(400))),
            ("ndim2.npz", dict(min=np.array([[-0.1]], np.float32), max=np.array([[0.1]], np.float32), rms=np.array([[0.05]], np.float32), duration=np.float32(1.0), sample_rate=np.int32(16000), pps=np.int32(400))),
        ]
        for fname, payload in cases:
            p = os.path.join(self.tmp, fname)
            np.savez_compressed(p, **payload)
            loaded = WaveformPeaks.load(p)
            self.assertIsNone(loaded, f"Expected None for corrupt cache {fname}")
            self.assertFalse(os.path.exists(p), f"Corrupt cache {fname} should have been removed")


class TestPoint14ProxyPresetsAndHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bw_pt14_px_")
        self.ffmpeg = shutil.which("ffmpeg")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_engine(self):
        eng = AudioEngine.__new__(AudioEngine)
        eng.ffmpeg_cmd = self.ffmpeg or "ffmpeg"
        eng.os_doc = SimpleNamespace(get_subprocess_kwargs=lambda: {})
        eng.txt = lambda k, default="": default or k
        eng._cached_video_encoder_args = None
        return eng

    def test_proxy_dimensions_and_resolve_codec_ranking(self):
        self.assertEqual(resolve_proxy_dimensions("360p"), (640, 360))
        self.assertEqual(resolve_proxy_dimensions("720p"), (1280, 720))
        self.assertEqual(resolve_proxy_dimensions("unknown"), (640, 360))
        self.assertEqual(parse_proxy_height("1080p"), 1080)
        self.assertEqual(proxy_bbox_for_height(480), (854, 480))
        self.assertTrue(is_audio_render_format_or_codec("WAV", "lpcm"))
        self.assertFalse(is_audio_render_format_or_codec("MP4", "H264"))
        self.assertEqual(user_proxy_codec_tokens("dnxhr_lb")[0], "dnxhr_lb")

        # Linux Free QuickTime: DNxHR LB / MJPEG must rank before APV and uncompressed
        fmt_codecs = [
            ("QuickTime", "mov", {
                "APV 422-10": "apvyuv422",
                "Uncompressed RGB": "uncompressed_rgb",
                "Motion JPEG": "mjpeg",
                "DNxHR LB": "dnxhr_lb",
            }),
        ]
        ranked_auto = rank_resolve_proxy_candidates(fmt_codecs, "auto")
        self.assertEqual(ranked_auto[0][1], "dnxhr_lb")
        self.assertTrue(any(c[1] == "mjpeg" for c in ranked_auto[:6]))
        first_apv = next(i for i, c in enumerate(ranked_auto) if "apv" in c[1].lower())
        first_dnx = next(i for i, c in enumerate(ranked_auto) if c[1] == "dnxhr_lb")
        self.assertLess(first_dnx, first_apv)

        # User preference puts MJPEG first
        ranked_mjpeg = rank_resolve_proxy_candidates(fmt_codecs, "mjpeg")
        self.assertEqual(ranked_mjpeg[0][1], "mjpeg")

    def test_probe_encoder_always_includes_yuv420p_and_timeout(self):
        captured = []

        def _fake_run(cmd, **kw):
            captured.append((cmd, kw))
            return SimpleNamespace(returncode=1)

        with patch("engine.proxy_presets.subprocess.run", side_effect=_fake_run):
            enc = probe_fast_video_encoder_args("ffmpeg", timeout_s=5.0, platform_name="Linux")
        self.assertIn("-pix_fmt", enc)
        self.assertIn("yuv420p", enc)
        self.assertFalse(is_hardware_encoder_args(enc))
        self.assertTrue(all("-nostdin" in c for c, _ in captured))
        self.assertTrue(all(kw.get("stdin") is subprocess.DEVNULL for _, kw in captured))
        self.assertTrue(all(kw.get("timeout") == 5.0 for _, kw in captured))

    def test_hw_to_cpu_fallback_and_yuv420p_injection(self):
        eng = self._make_engine()
        # Simulate HW encoder cached WITHOUT -pix_fmt (tests both injection and fallback)
        eng._cached_video_encoder_args = ["-c:v", "h264_nvenc", "-preset", "p1"]
        clips = [{"path": os.path.join(self.tmp, "clip.mp4"), "has_video": True, "duration": 1.0}]
        out_mp4 = os.path.join(self.tmp, "out_proxy.mp4")

        cmds_seen = []

        class _FakeProc:
            def __init__(self, rc, part_path):
                self._rc = rc
                self.stdout = iter(["out_time_us=1000000\n"])
                if rc == 0:
                    with open(part_path, "wb") as f:
                        f.write(b"fake_mp4_bytes")

            def poll(self):
                return self._rc

            def wait(self, timeout=None):
                return self._rc

        def _fake_popen(cmd, **kw):
            cmds_seen.append(cmd)
            part_path = cmd[-1]
            rc = 1 if "h264_nvenc" in cmd else 0
            return _FakeProc(rc, part_path)

        with patch("engine.audio_engine.subprocess.Popen", side_effect=_fake_popen):
            ok = eng.generate_preview_proxy(clips, out_mp4, allow_single_clip=True)

        self.assertTrue(ok)
        self.assertEqual(len(cmds_seen), 2)
        self.assertIn("-pix_fmt", cmds_seen[0])
        self.assertIn("yuv420p", cmds_seen[0])
        self.assertIn("h264_nvenc", cmds_seen[0])
        self.assertIn("libx264", cmds_seen[1])
        self.assertEqual(eng._cached_video_encoder_args, CPU_LIBX264_PROXY_ARGS)

    def test_live_ffmpeg_1s_proxy_and_mux_flags_and_cancel(self):
        if not self.ffmpeg:
            self.skipTest("ffmpeg not installed")
        eng = self._make_engine()
        src_vid = os.path.join(self.tmp, "tiny.mp4")
        src_wav = os.path.join(self.tmp, "tiny.wav")
        subprocess.run(
            [
                self.ffmpeg, "-y", "-nostdin", "-v", "error",
                "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=0.6",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=0.6",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "64k",
                src_vid,
            ],
            stdin=subprocess.DEVNULL,
            check=True,
        )
        t = np.arange(8000, dtype=np.float32) / 16000.0
        _write_synthetic_wav(src_wav, (np.sin(2.0 * np.pi * 440.0 * t) * 16000.0).astype(np.int16))

        out_proxy = os.path.join(self.tmp, "proxy_live.mp4")
        eng._cached_video_encoder_args = list(CPU_LIBX264_PROXY_ARGS)
        ok = eng.generate_preview_proxy(
            [{"path": src_vid, "has_video": True, "duration": 0.6}],
            out_proxy,
            target_fps=24.0,
            target_height=360,
            allow_single_clip=True,
        )
        self.assertTrue(ok)
        self.assertTrue(os.path.isfile(out_proxy) and os.path.getsize(out_proxy) > 0)

        # Cancel path leaves no output file
        out_cancel = os.path.join(self.tmp, "proxy_cancel.mp4")
        ok_c = eng.generate_preview_proxy(
            [{"path": src_vid, "has_video": True, "duration": 0.6}],
            out_cancel,
            allow_single_clip=True,
            is_cancelled_cb=lambda: True,
        )
        self.assertFalse(ok_c)
        self.assertFalse(os.path.exists(out_cancel))

        # mux_audio_into_proxy passes -nostdin, stdin=DEVNULL, target_height scale on MOV transcode
        mov_path = os.path.join(self.tmp, "resolve_raw.mov")
        with open(mov_path, "wb") as f:
            f.write(b"raw")
        seen_cmds = []

        def _fake_mux_run(cmd, **kw):
            seen_cmds.append((cmd, kw))
            tmp_out = cmd[-1]
            with open(tmp_out, "wb") as out_f:
                out_f.write(b"muxed")
            return SimpleNamespace(returncode=0, stderr="")

        with patch("engine.audio_engine.subprocess.run", side_effect=_fake_mux_run):
            res = eng.mux_audio_into_proxy(mov_path, src_wav, target_height=720)
        self.assertIsNotNone(res)
        self.assertIn("-nostdin", seen_cmds[0][0])
        self.assertIs(seen_cmds[0][1].get("stdin"), subprocess.DEVNULL)
        self.assertIn("scale=-2:720:flags=fast_bilinear", seen_cmds[0][0])

        # Cancel before running returns None cleanly
        self.assertIsNone(eng.mux_audio_into_proxy(res, src_wav, is_cancelled_cb=lambda: True))


class TestPoint14WaveformWidgetAndSilenceSliders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bw_pt14_ui_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_pure_geometry_helpers_and_facade_monkeypatch_compat(self):
        self.assertEqual(choose_ruler_step(200.0, 78.0), (0.5, 5))
        self.assertEqual(choose_ruler_step(10.0, 78.0), (10.0, 5))
        # Quiet audio boosted, loud stays 1.0
        self.assertGreater(compute_visual_gain(np.array([0.05]), np.array([-0.05])), 1.5)
        self.assertEqual(compute_visual_gain(np.array([0.8]), np.array([-0.8])), 1.0)

        peaks = WaveformExtractor.generate_peaks(np.linspace(-0.5, 0.5, 16000, dtype=np.float32), 16000, 400)
        vmax, vmin = compute_waveform_columns(peaks, 0.0, 1.0, 120)
        self.assertEqual(vmax.shape, (120,))
        self.assertEqual(vmin.shape, (120,))

        filled, cuts = build_filled_timeline_segments(
            [{"start_s": 0.0, "end_s": 1.0, "type": "normal"}],
            [{"start_s": 1.0, "end_s": 2.0, "cut_type": "silence_cut", "source_type": "silence"}],
            3.0,
            30.0,
        )
        self.assertEqual(len(cuts), 1)
        self.assertEqual(len(filled), 3)
        self.assertAlmostEqual(filled[-1]["end_s"], 3.0)

        # Monkeypatching gui.components.waveform_timeline.WaveformWorker must take effect!
        wav_path = _write_synthetic_wav(
            os.path.join(self.tmp, "dummy.wav"),
            np.zeros(4000, dtype=np.int16),
        )
        win, _ = _make_stub_main_window()
        widget = wf_facade.WaveformTimelineWidget(main_window=win)
        widget.resize(640, 160)
        started = []

        class _MockWorker:
            def __init__(self, **kw):
                self.audio_path = kw["audio_path"]
                self.peaks_ready = MagicMock()
                self.error = MagicMock()
                self.finished = MagicMock()
                self._running = True
                self.interrupted = False
                self.deleted = False
                self.finish_cbs = []
                self.finished.connect.side_effect = self.finish_cbs.append

            def isRunning(self):
                return self._running

            def requestInterruption(self):
                self.interrupted = True

            def deleteLater(self):
                self.deleted = True

            def start(self):
                started.append(self.audio_path)

        with patch("gui.components.waveform_timeline.WaveformWorker", _MockWorker):
            widget.load_from_audio(wav_path)
            self.assertEqual(started, [wav_path])
            old_w = widget._worker
            wav_path2 = _write_synthetic_wav(
                os.path.join(self.tmp, "dummy2.wav"),
                np.zeros(4000, dtype=np.int16),
            )
            widget.load_from_audio(wav_path2)
            self.assertEqual(started, [wav_path, wav_path2])
            self.assertTrue(old_w.interrupted)
            self.assertIn(old_w, getattr(widget, "_retiring_workers", []))
            # Simulate finished signal firing -> removed & deleteLater called
            old_w._running = False
            for cb in list(old_w.finish_cbs):
                cb()
            self.assertNotIn(old_w, getattr(widget, "_retiring_workers", []))
            self.assertTrue(old_w.deleted)

            # TOCTOU race: worker stops during requestInterruption() before finished.connect()
            old_w2 = widget._worker
            old_w2.requestInterruption = lambda: setattr(old_w2, "_running", False)
            wav_path3 = _write_synthetic_wav(
                os.path.join(self.tmp, "dummy3.wav"),
                np.zeros(4000, dtype=np.int16),
            )
            widget.load_from_audio(wav_path3)
            self.assertNotIn(old_w2, getattr(widget, "_retiring_workers", []))
            self.assertTrue(old_w2.deleted)

    def test_clear_reset_subpixel_guard_overrides_multiclip_and_wheel(self):
        words = [
            {"meta_global_silence": [[1.0, 2.0]], "meta_silence_overrides": []},
            {"word": "hello", "start": 0.2, "end": 0.9, "orig_start": 0.2, "orig_end": 0.9, "status": "ok"},
            {"word": "world", "start": 2.1, "end": 2.8, "orig_start": 2.1, "orig_end": 2.8, "status": "ok"},
        ]
        win, _ = _make_stub_main_window(words_data=words)
        widget = wf_facade.WaveformTimelineWidget(main_window=win)
        widget.resize(640, 160)
        peaks = WaveformExtractor.generate_peaks(np.zeros(16000 * 4, dtype=np.float32), 16000, 400)
        widget.set_waveform_data(peaks)
        widget.set_words_data(words)
        widget.set_clips_layout([{"name": "A", "start_s": 0.0, "end_s": 2.0}, {"name": "B", "start_s": 2.0, "end_s": 4.0}])
        self.assertEqual(len(widget._clips_layout), 2)

        # Sub-pixel (< 1px) drag jitter MUST NOT mutate timestamps or create meta_silence_overrides
        widget._active_drag = {
            "handle": {"id": "sil_0_s", "is_silence": True, "edge": "start", "time": 1.0, "seg": {"start_s": 1.0, "end_s": 2.0}},
            "press_x": 100.0,
            "moved": False,
            "pre_silence": [],
        }
        ev_jitter = QMouseEvent(
            QMouseEvent.MouseMove,
            QPointF(100.4, 80.0),
            QPointF(100.4, 80.0),
            Qt.NoButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        with patch.object(widget, "_apply_handle_time") as mock_apply:
            widget.mouseMoveEvent(ev_jitter)
            mock_apply.assert_not_called()
        self.assertEqual(words[0]["meta_silence_overrides"], [])

        # Silence override CRUD: add manual, suppress, restore
        ov = widget.add_manual_silence_at(3.2, default_dur=0.3)
        self.assertIsNotNone(ov)
        self.assertEqual(len(words[0]["meta_silence_overrides"]), 1)
        sup_ok = widget.suppress_silence_segment({"start_s": 1.0, "end_s": 2.0, "is_cut": True, "type": "silence_cut"})
        self.assertTrue(sup_ok)
        sup_id = next(o["id"] for o in words[0]["meta_silence_overrides"] if o.get("mode") == "suppressed")
        self.assertTrue(widget.restore_suppressed_silence(sup_id))

        # Alt + Wheel zooms in, Shift + Wheel adjusts track height, Ctrl + Wheel pans
        z0 = widget._zoom_level
        wheel_alt = QWheelEvent(
            QPointF(320, 80), QPointF(320, 80), QPointF(0, 0).toPoint(), QPointF(120, 0).toPoint(),
            Qt.NoButton, Qt.AltModifier, Qt.NoScrollPhase, False,
        )
        widget.wheelEvent(wheel_alt)
        self.assertGreater(widget._zoom_level, z0)

        h0 = widget._track_clip_height
        wheel_shift = QWheelEvent(
            QPointF(320, 80), QPointF(320, 80), QPointF(0, 0).toPoint(), QPointF(0, -120).toPoint(),
            Qt.NoButton, Qt.ShiftModifier, Qt.NoScrollPhase, False,
        )
        widget.wheelEvent(wheel_shift)
        self.assertLess(widget._track_clip_height, h0)

        # Ctrl + Wheel pans viewport when zoomed in
        t0 = widget._view_start_time
        wheel_ctrl = QWheelEvent(
            QPointF(320, 80), QPointF(320, 80), QPointF(0, 0).toPoint(), QPointF(0, -120).toPoint(),
            Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False,
        )
        widget.wheelEvent(wheel_ctrl)
        self.assertGreater(widget._view_start_time, t0)

        # Full clear() resets all caches & hitboxes
        widget._silence_span_hitboxes.append((None, {}))
        widget._suppressed_span_hitboxes.append((None, {}))
        widget._hidden_word_hitboxes.append((None, {}))
        widget._hover_suppressed_id = "s1"
        widget._hover_hidden_word_id = "h1"
        widget.clear()
        self.assertEqual(widget._timeline_segments, [])
        self.assertEqual(widget._silence_span_hitboxes, [])
        self.assertEqual(widget._suppressed_span_hitboxes, [])
        self.assertEqual(widget._hidden_word_hitboxes, [])
        self.assertIsNone(widget._hover_suppressed_id)
        self.assertIsNone(widget._hover_hidden_word_id)
        self.assertIsNone(widget._cached_words_ref)
        self.assertEqual(widget._cached_words_len, -1)

    def test_silence_panel_disk_free_drag_live_overlay_opacity_and_worker_error(self):
        words = [{"meta_global_silence": [[1.0, 2.0]]}]
        win, prefs = _make_stub_main_window(words_data=words)
        captured_prefs = {}

        def _calc_cuts(_wd, _fps, p):
            captured_prefs.clear()
            captured_prefs.update(p)
            return ([], [])

        win.engine.calculate_timeline_structure_with_cuts.side_effect = _calc_cuts
        panel = build_silence_panel(win)
        self.assertIsNotNone(panel)

        # 20 rapid slider moves must perform ZERO disk writes
        win._saved_single_calls.clear()
        win.engine.save_preferences.reset_mock()
        for val in range(50, 70):
            win.slider_silence_cut_pct.setValue(val)
        self.assertEqual(len(win._saved_single_calls), 0)
        self.assertEqual(win.engine.save_preferences.call_count, 0)
        self.assertEqual(win._pending_silence_prefs.get("silence_cut_pct"), 69.0)

        # Live _recalculate_cut_ranges() reflects live slider value immediately with 0 disk writes
        wf = wf_facade.WaveformTimelineWidget(main_window=win)
        wf.set_words_data(words)
        self.assertEqual(captured_prefs.get("silence_cut_pct"), 69.0)

        # sliderReleased flushes pending prefs ONCE to disk
        win.slider_silence_cut_pct.sliderReleased.emit()
        self.assertEqual(win.engine.save_preferences.call_count, 1)
        self.assertEqual(win._pending_silence_prefs, {})

        # Reset button persists immediately
        win._rst_silence_min_dur.click()
        self.assertTrue(any(k == "panel_silence_min_dur" for k, _ in win._saved_single_calls))

        # #030 opacity invariant: auto_thresh ON dims ONLY thresh row to 0.35 without double-dimming
        win.tgl_silence_auto_thresh.setChecked(True)
        win._silence_params_opacity_effect.setOpacity(0.35)
        win._sync_thresh_row_opacity()
        self.assertAlmostEqual(
            win._silence_params_opacity_effect.opacity() * win._thresh_row_opacity,
            0.35,
            places=2,
        )

        # SilenceDetectWorker transient error emits {"error": ...} and preserves existing silences
        wav_path = _write_synthetic_wav(os.path.join(self.tmp, "err.wav"), np.zeros(8000, dtype=np.int16))
        win.engine._get_audio_duration.side_effect = RuntimeError("transient io fail")
        emitted = []
        w = SilenceDetectWorker(win.engine, wav_path, -42.0, 0.2, 0.05, False, True)
        w.detected.connect(lambda sils, meta: emitted.append((sils, meta)))
        w.run()
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0][0], [])
        self.assertIn("error", emitted[0][1])

        # Controller preserves existing meta_global_silence when sil_meta contains "error"
        words[0]["meta_audio_path"] = wav_path
        words[0]["meta_global_silence"] = [[1.2, 2.4]]
        ctrl = BackgroundLifecycleController(win)
        fake_sig = MagicMock()
        slots = []
        fake_sig.connect.side_effect = slots.append

        class _FakeSilWorker:
            def __init__(self, *a, **kw):
                self.detected = fake_sig

            def start(self):
                pass

            def isRunning(self):
                return False

            def deleteLater(self):
                pass

        with patch("gui.controllers.background_lifecycle_controller.SilenceDetectWorker", _FakeSilWorker):
            ctrl.run_silence_recompute()
        self.assertEqual(len(slots), 1)
        slots[0]([], {"error": "transient io fail"})
        self.assertEqual(words[0]["meta_global_silence"], [[1.2, 2.4]])

    def test_resolve_py_bridge_codec_and_audio_parity_with_proxy_presets(self):
        # Verify audio-only format/codec rejection parity
        audio_cases = [
            ("WAV", "lpcm"),
            ("MP4", "H264"),
            ("Audio Only", "aac"),
            ("QuickTime", "DNxHR LB"),
            ("flac", ""),
            ("MOV", "mjpeg"),
        ]
        for fmt_v, cod_v in audio_cases:
            self.assertEqual(
                bridge_is_audio(fmt_v, cod_v),
                is_audio_render_format_or_codec(fmt_v, cod_v),
                f"Parity mismatch for ({fmt_v}, {cod_v})",
            )

        # Verify ranking parity across Windows/macOS/Linux-Free codec matrix
        codec_tables = {
            "mp4": {"H.264": "H264", "H.265": "HEVC"},
            "mov": {
                "APV 422-10": "apvyuv422",
                "Uncompressed RGB": "uncompressed_rgb",
                "Avid DNxHR LB": "dnxhr_lb",
                "Apple ProRes 422 Proxy": "prores422proxy",
                "Motion JPEG": "mjpeg",
                "CineForm": "cfhd",
            },
        }
        fake_proj = MagicMock()
        fake_proj.GetRenderPresetList.return_value = ["Custom Export"]
        fake_proj.LoadRenderPreset.return_value = True
        fake_proj.GetRenderFormats.return_value = {"MP4": "mp4", "QuickTime": "mov"}
        fake_proj.GetRenderCodecs.side_effect = lambda f: codec_tables.get(str(f).lower(), {})

        expected_entries = [
            (("MP4", "mp4"), codec_tables["mp4"]),
            (("QuickTime", "mov"), codec_tables["mov"]),
        ]
        for pref in ("auto", "h264", "dnxhr_lb", "mjpeg"):
            b_cands = ResolvePythonBridge._collect_video_proxy_candidates(fake_proj, pref)
            p_cands = rank_resolve_proxy_candidate_entries(expected_entries, pref)
            self.assertEqual(b_cands, p_cands, f"Candidate ranking mismatch for pref={pref}")

    def test_generate_preview_proxy_mid_clip_cancel_terminates_before_wait(self):
        eng = AudioEngine.__new__(AudioEngine)
        eng.ffmpeg_cmd = "ffmpeg"
        eng.os_doc = SimpleNamespace(get_subprocess_kwargs=lambda: {})
        eng.txt = lambda k, default="": default or k
        eng._cached_video_encoder_args = list(CPU_LIBX264_PROXY_ARGS)

        tmp_dir = tempfile.mkdtemp(prefix="bw_pt14_cxl_")
        try:
            out_mp4 = os.path.join(tmp_dir, "out.mp4")
            clips = [{"path": os.path.join(tmp_dir, "clip.mp4"), "has_video": True, "duration": 10.0}]
            events = []
            cancel_flag = [False]

            class _FakeCancelProc:
                def __init__(self):
                    self.terminated = False
                    self._iter = self._lines()
                    self.stdout = self

                def _lines(self):
                    yield "out_time_us=100000\n"
                    cancel_flag[0] = True
                    yield "out_time_us=200000\n"

                def readline(self):
                    return next(self._iter, "")

                def close(self):
                    events.append("close_stdout")

                def poll(self):
                    return 0 if self.terminated else None

                def terminate(self):
                    events.append("terminate")
                    self.terminated = True

                def kill(self):
                    events.append("kill")
                    self.terminated = True

                def wait(self, timeout=None):
                    events.append("wait")
                    if not self.terminated:
                        raise AssertionError("proc.wait() MUST NOT be called before proc.terminate() on cancel!")
                    return -15

            fake_proc = _FakeCancelProc()
            with patch("engine.audio_engine.subprocess.Popen", return_value=fake_proc):
                ok = eng.generate_preview_proxy(
                    clips,
                    out_mp4,
                    allow_single_clip=True,
                    is_cancelled_cb=lambda: cancel_flag[0],
                )
            self.assertFalse(ok)
            self.assertIn("terminate", events)
            self.assertLess(events.index("terminate"), events.index("wait"))
            self.assertFalse(os.path.exists(out_mp4))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_silence_panel_rebuild_preserves_dragged_value_and_teardown_is_safe(self):
        import shiboken6
        win, prefs = _make_stub_main_window()

        # Make engine.save_preferences mutate the backing prefs dict like real AudioEngine
        def _save_prefs(new_p):
            prefs.clear()
            prefs.update(new_p)
            win.engine.load_preferences.return_value = dict(prefs)

        win.engine.save_preferences.side_effect = _save_prefs

        panel1 = build_silence_panel(win)
        old_save_tmr = win._silence_pref_save_timer
        old_prev_tmr = win._silence_preview_timer

        # Drag slider without releasing -> value sits in _pending_silence_prefs & timer active
        win.slider_silence_cut_pct.setValue(37)
        self.assertEqual(win._pending_silence_prefs.get("silence_cut_pct"), 37.0)
        self.assertTrue(old_save_tmr.isActive())

        # Rebuild panel (simulates DPI/scale change): must flush 37.0 BEFORE load_preferences()
        panel2 = build_silence_panel(win)
        self.assertIsNotNone(panel2)
        self.assertFalse(old_save_tmr.isActive())
        self.assertFalse(old_prev_tmr.isActive())
        self.assertEqual(win.slider_silence_cut_pct.value(), 37)
        self.assertEqual(prefs.get("silence_cut_pct"), 37.0)

        # Delete panel C++ objects and invoke flush helpers -> zero RuntimeError
        shiboken6.delete(panel1)
        shiboken6.delete(panel2)
        win._pending_silence_prefs["silence_cut_pct"] = 42.0
        win._silence_preview_dirty = True
        win._flush_pending_silence_prefs()
        win._flush_silence_preview()
        self.assertEqual(prefs.get("silence_cut_pct"), 42.0)

    def test_waveform_clear_retires_active_worker(self):
        win, _ = _make_stub_main_window()
        widget = wf_facade.WaveformTimelineWidget(main_window=win)
        running_w = MagicMock()
        running_w.isRunning.return_value = True
        finish_cbs = []
        running_w.finished.connect.side_effect = finish_cbs.append
        widget._worker = running_w

        widget.clear()
        self.assertIsNone(widget._worker)
        running_w.requestInterruption.assert_called_once()
        self.assertIn(running_w, widget._retiring_workers)
        running_w.isRunning.return_value = False
        for cb in list(finish_cbs):
            cb()
        self.assertNotIn(running_w, widget._retiring_workers)
        running_w.deleteLater.assert_called_once()


if __name__ == "__main__":
    unittest.main()
