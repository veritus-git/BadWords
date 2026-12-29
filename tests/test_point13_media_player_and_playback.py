#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Roadmap Point 13 fast regression tests:
- Pure `gui.components.player.timeline_clock` math, cut-skip, clean_ops, karaoke, SMPTE, MM:SS
- `gui.components.player.audio_routing` soft limiter, Linux `pactl` parser/caps/OS-guard
- `AudioPreviewWidget` skip-cut mute safety, hotplug isolation, boost re-routing, rate-aware seek settle
- `restore_state_after_rebuild()` 150% clamp & `_boost_rate` sync
- Thread-safe `_FetchAudioWorker` snapshotting, `words_data[0]`-only metadata, stale `_fetch_gen` guard
- Real FFmpeg File Mode `prepare_preview_audio()` recovery on a tiny 0.5s synthetic WAV
- `ResolveHandler._frames_to_tc()` fractional FPS parity with `AudioPreviewWidget._format_timecode()`
- Dock layout states & symmetric Play centering across 75%, 100%, and 150% UI scales
"""

from __future__ import annotations

import math
import os
import struct
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtMultimedia import QAudioFormat, QMediaPlayer
from PySide6.QtWidgets import QApplication, QWidget

import config
from api.resolve_handler import ResolveHandler
from engine.audio_engine import AudioEngine
import gui.components.audio_preview as ap_mod
from gui.components.audio_preview import AudioPreviewWidget
from gui.components.player import (
    MAX_VOLUME_PCT,
    apply_boost_soft_limiter,
    audio_to_original_time,
    build_cut_cache,
    build_highlight_index,
    compute_seek_slider_value,
    decode_pcm_to_float32,
    encode_float32_to_pcm,
    final_to_raw_time,
    find_cut_for_skip,
    find_highlight_word_index,
    find_linux_sink_input_ids,
    format_mmss,
    format_smpte_timecode,
    original_to_audio_time,
    raw_to_final_time,
    set_linux_sink_input_volume,
)
from osdoc import OSDoctor


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_synthetic_wav(path: str, duration_s: float = 0.5, sample_rate: int = 16000) -> str:
    n_frames = max(1, int(round(duration_s * sample_rate)))
    buf = bytearray()
    for i in range(n_frames):
        val = int(12000 * math.sin(2.0 * math.pi * 440.0 * (i / float(sample_rate))))
        buf.extend(struct.pack("<h", val))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(buf))
    return path


def _make_fake_main_window(prefs: dict | None = None):
    store = dict(config.DEFAULT_SETTINGS)
    if prefs:
        store.update(prefs)
    eng = MagicMock()
    eng.load_preferences.side_effect = lambda: dict(store)
    eng.save_preferences.side_effect = lambda upd: store.update(upd) or True
    eng.calculate_timeline_structure_with_cuts.return_value = ([], [])
    eng.current_analysis_audio_path = None
    eng.current_proxy_video_path = None
    eng.current_clips_info = []
    eng.resolve_handler = None
    rh = MagicMock()
    rh.fps = 24.0
    rh.is_connected = False
    rh.get_timeline_start_frame.return_value = 86400
    mw = SimpleNamespace(
        engine=eng,
        resolve_handler=rh,
        text_canvas=SimpleNamespace(words_data=[], update=MagicMock(), width=lambda: 800),
        scroll_area=None,
        slider_seek=None,
        shared_tooltip=None,
        _stack=None,
        _transcription_source={},
        _current_clips_layout=[],
        _pref_store=store,
        height=lambda: 800,
        width=lambda: 1280,
        txt=lambda k, d="": d or k,
    )
    return mw, store


class TestPoint13TimelineClock(unittest.TestCase):
    def test_cut_cache_roundtrip_and_skip_lookup(self):
        raw_dur = 20.0
        # Edge cut at 0.0, overlapping cuts, contiguous cuts (within 0.03s), trailing cut
        segments = [
            {"is_cut": True, "start_s": 0.0, "end_s": 2.0},
            {"is_cut": True, "start_s": 5.0, "end_s": 7.0},
            {"is_cut": True, "start_s": 6.5, "end_s": 8.0},
            {"is_cut": True, "start_s": 8.02, "end_s": 9.0},
            {"is_cut": True, "start_s": 18.0, "end_s": 20.0},
        ]
        cache = build_cut_cache(segments, None, raw_dur)
        # Merged intervals: [0,2], [5,9], [18,20] -> removed 8.0s -> final 12.0s
        self.assertEqual(len(cache.cut_intervals), 3)
        self.assertAlmostEqual(cache.final_duration, 12.0, places=5)

        # Kept region roundtrips exactly
        for raw_kept in (2.5, 4.9, 9.5, 13.0, 17.5):
            ft = raw_to_final_time(cache, raw_kept, raw_dur)
            rt = final_to_raw_time(cache, ft, raw_dur)
            self.assertAlmostEqual(rt, raw_kept, places=5)

        # Cut start at 0.0 skips zero-width kept span
        self.assertAlmostEqual(final_to_raw_time(cache, 0.0, raw_dur), 2.0, places=5)
        self.assertEqual(compute_seek_slider_value(cache, 0.0, raw_dur), 0)
        self.assertEqual(compute_seek_slider_value(cache, 18.0, raw_dur), 1000)
        self.assertEqual(compute_seek_slider_value(cache, 20.0, raw_dur), 1000)

        # Skip lookup hits inside cuts and misses kept spans
        self.assertEqual(find_cut_for_skip(cache, 0.5), (0.0, 2.0))
        self.assertEqual(find_cut_for_skip(cache, 5.0), (5.0, 9.0))
        self.assertIsNone(find_cut_for_skip(cache, 3.0))
        self.assertIsNone(find_cut_for_skip(cache, 15.0))

    def test_clean_ops_mapping_and_mmss(self):
        ops = [{"s": 0, "e": 48}, {"s": 96, "e": 144}]
        self.assertAlmostEqual(audio_to_original_time(ops, 1.0, fps=24.0), 1.0, places=5)
        self.assertAlmostEqual(audio_to_original_time(ops, 2.5, fps=24.0), 4.5, places=5)
        self.assertAlmostEqual(original_to_audio_time(ops, 4.5, fps=24.0), 2.5, places=5)
        self.assertEqual(format_mmss(0), "0:00")
        self.assertEqual(format_mmss(65), "1:05")
        self.assertEqual(format_mmss(3661), "1:01:01")

    def test_highlight_index_asr_v2_legacy_and_locks(self):
        words_v2 = [
            {"word": "Hello", "start": 1.0, "meta_asr_version": 2},
            {"type": "silence", "start": 1.5, "end": 2.0},
            {"word": "(...)", "start": 2.0, "is_inaudible": True},
            {"word": "(...)", "start": 2.4, "is_inaudible": True},
            {"word": "world", "start": 3.0, "anchor_start": 2.95},
            {"word": "locked", "start": 4.0, "anchor_start": 4.5, "manual_locked_start": True},
        ]
        eff, idxs = build_highlight_index(words_v2, default_legacy_offset=0.133)
        self.assertEqual(idxs, [0, 2, 4, 5])
        self.assertEqual(eff, [1.0, 2.0, 2.95, 4.0])
        self.assertEqual(find_highlight_word_index(eff, idxs, 0.5), -1)
        self.assertEqual(find_highlight_word_index(eff, idxs, 1.0), 0)
        self.assertEqual(find_highlight_word_index(eff, idxs, 2.5), 2)
        self.assertEqual(find_highlight_word_index(eff, idxs, 4.0), 5)

        words_leg = [{"word": "Hi", "start": 1.0}]
        eff_l, idxs_l = build_highlight_index(words_leg, default_legacy_offset=0.133)
        self.assertAlmostEqual(eff_l[0], 1.133, places=4)
        self.assertEqual(idxs_l, [0])

    def test_smpte_and_resolve_handler_fractional_fps_parity(self):
        rh = ResolveHandler.__new__(ResolveHandler)
        for fps, start_f in (
            (23.976, 86400),
            (24.0, 86400),
            (29.97, 108000),
            (30.0, 108000),
            (59.94, 216000),
            (60.0, 216000),
        ):
            rh.fps = fps
            for sec in (0.0, 12.345, 3600.5, 7265.2):
                expected_frame = start_f + int(round(sec * fps))
                self.assertEqual(
                    rh._frames_to_tc(expected_frame),
                    format_smpte_timecode(sec, fps=fps, start_frame=start_f),
                    f"Mismatch at fps={fps} sec={sec}",
                )


class TestPoint13AudioRoutingAndPactl(unittest.TestCase):
    def test_soft_limiter_and_pcm_roundtrip(self):
        # Linear below 0.75 at 100%
        x = np.array([[0.1], [0.5], [-0.5], [0.95]], dtype=np.float32)
        y100 = apply_boost_soft_limiter(x, 100)
        np.testing.assert_allclose(y100[:3], x[:3], atol=1e-6)
        # Soft-knee compressed above 0.75, never clips past +-1.0 even at 150%
        y150 = apply_boost_soft_limiter(x, 150)
        self.assertTrue(np.all(np.abs(y150) < 1.0))
        self.assertGreater(float(y150[3, 0]), 0.90)

        pcm = encode_float32_to_pcm(np.array([[0.25], [-0.25]], dtype=np.float32), QAudioFormat.SampleFormat.Int16)
        dec = decode_pcm_to_float32(pcm, QAudioFormat.SampleFormat.Int16, 1)
        self.assertIsNotNone(dec)
        np.testing.assert_allclose(dec, np.array([[0.25], [-0.25]], dtype=np.float32), atol=1e-3)

    def test_pactl_parser_pid_preference_and_os_guard(self):
        sample = """
Sink Input #11
\tProperties:
\t\tapplication.name = "Firefox"
\t\tapplication.process.id = "9999"

Sink Input #22
\tProperties:
\t\tapplication.name = "BadWordsApp"
\t\tapplication.process.id = "5555"

Sink Input #33
\tProperties:
\t\tapplication.name = "OtherApp"
\t\tapplication.process.id = "4242"
"""
        # Exact PID wins over application.name match
        self.assertEqual(find_linux_sink_input_ids(sample, pid=4242, app_name="BadWordsApp"), ["33"])
        # Fallback to application.name when no PID match exists
        self.assertEqual(find_linux_sink_input_ids(sample, pid=7777, app_name="BadWordsApp"), ["22"])

        with patch("sys.platform", "darwin"), patch("subprocess.check_output") as mock_co:
            self.assertFalse(set_linux_sink_input_volume(80, pid=4242))
            mock_co.assert_not_called()

        with patch("sys.platform", "win32"), patch("subprocess.check_output") as mock_co:
            self.assertFalse(set_linux_sink_input_volume(80, pid=4242))
            mock_co.assert_not_called()

        with patch("sys.platform", "linux"), \
             patch("gui.components.player.audio_routing._get_pactl_bin", return_value="/usr/bin/pactl"), \
             patch("subprocess.check_output", return_value=sample) as mock_co, \
             patch("subprocess.call", return_value=0) as mock_call:
            self.assertTrue(set_linux_sink_input_volume(150, pid=4242))
            self.assertEqual(mock_co.call_args.kwargs["env"]["LC_ALL"], "C")
            # Strictly capped at 100%
            self.assertEqual(mock_call.call_args.args[0], ["/usr/bin/pactl", "set-sink-input-volume", "33", "100%"])
            self.assertEqual(mock_call.call_args.kwargs["env"]["LC_ALL"], "C")


class TestPoint13AudioPreviewWidget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()
        config.init_ui_scaling(cls.app, scale_pct=100, scale_mode="manual")

    def _make_ap(self, prefs: dict | None = None):
        mw, store = _make_fake_main_window(prefs)
        ap = AudioPreviewWidget(None, mw)
        ap.player = MagicMock()
        ap.player.playbackState.return_value = QMediaPlayer.PlayingState
        ap.player.playbackRate.return_value = 1.0
        ap.player.position.return_value = 0
        ap.player.mediaStatus.return_value = QMediaPlayer.LoadedMedia
        ap.audio_output = MagicMock()
        ap.audio_output.isMuted.return_value = False
        ap.audio_output.device.return_value = MagicMock(isNull=lambda: False, id=lambda: b"dev1")
        mw.audio_preview = ap
        return ap, mw, store

    def test_skip_cut_mute_safety_and_hotplug_isolation(self):
        ap, mw, _ = self._make_ap({"preview_skip_cuts": True})
        try:
            mw.text_canvas.words_data = [{"word": "a", "start": 0.0, "end": 10.0}]
            ap.waveform_timeline._duration = 10.0
            ap.waveform_timeline._timeline_segments = [
                {"is_cut": True, "start_s": 1.0, "end_s": 2.0},
                {"is_cut": True, "start_s": 3.0, "end_s": 4.0},
            ]
            ap.skip_cuts = True
            ap._boost_volume_pct = 100
            ap._audio_buffer_output = None

            # Trigger skip cut while user is unmuted
            ap._clock_sync_active = True
            ap._clock_anchor_pos_s = 1.2
            ap._vis_t = 1.2
            ap._vis_wall_t = time.monotonic()
            ap._seek_settling = False
            ap.player.position.return_value = 1200

            ap.sync_playback()
            self.assertTrue(ap._skip_cut_muted_by_us)
            self.assertFalse(ap._pre_skip_muted_state)
            ap.audio_output.setMuted.assert_called_with(True)
            self.assertTrue(ap._skip_unmute_timer.isActive())

            # Pause immediately restores user's unmuted state
            ap._pause_playback_now()
            self.assertFalse(ap._skip_cut_muted_by_us)
            self.assertFalse(ap._skip_unmute_timer.isActive())
            ap.audio_output.setMuted.assert_called_with(False)

            # Respect manually muted user: pause restores True!
            ap.audio_output.setMuted.reset_mock()
            ap.audio_output.isMuted.return_value = True
            ap._skip_cut_muted_by_us = False
            ap._clock_sync_active = True
            ap._clock_anchor_pos_s = 3.2
            ap._vis_t = 3.2
            ap._vis_wall_t = time.monotonic()
            ap._seek_settling = False
            ap.player.position.return_value = 3200
            ap.sync_playback()
            self.assertTrue(ap._pre_skip_muted_state)
            ap._stop_at_timeline_end(10.0)
            ap.audio_output.setMuted.assert_called_with(True)

            # Hotplug during skip-cut mute window when user was unmuted never mutes new device!
            ap.audio_output.isMuted.return_value = False
            ap._skip_cut_muted_by_us = True
            ap._pre_skip_muted_state = False
            ap._skip_unmute_timer.start(35)
            ap.slider_vol.setValue(135)
            new_dev = MagicMock(isNull=lambda: False, id=lambda: b"dev_usb")
            new_out = MagicMock(device=lambda: new_dev)
            with patch("gui.components.audio_preview.resolve_audio_output_device", return_value=new_dev), \
                 patch("gui.components.audio_preview.QAudioOutput", return_value=new_out), \
                 patch.object(ap, "_apply_volume_routing") as mock_route:
                ok = ap.apply_audio_output_device("dev_usb", force_rebind=True)
                self.assertTrue(ok)
                new_out.setMuted.assert_called_with(False)
                mock_route.assert_called_with(135)
                self.assertFalse(ap._skip_unmute_timer.isActive())
        finally:
            ap.close()
            ap.deleteLater()

    def test_rate_aware_post_seek_settle_and_rebuild_clamp(self):
        ap, _, _ = self._make_ap()
        try:
            ap.waveform_timeline._duration = 30.0
            ap._clock_sync_active = True
            for rate in (2.0, 3.0):
                ap.player.playbackRate.return_value = rate
                ap.set_position_ms(10000)
                self.assertTrue(ap._seek_settling)
                # Stale pre-seek tick behind target - 150ms MUST be rejected
                ap._on_player_position_changed(9800)
                self.assertTrue(ap._seek_settling)
                # Forward tick at +220ms MUST settle immediately at 2.0x and 3.0x
                ap._on_player_position_changed(10220)
                self.assertFalse(ap._seek_settling)

            # Rebuild clamps volume to MAX_VOLUME_PCT (150) and restores _boost_rate
            ap.restore_state_after_rebuild({"volume": 200, "rate": 2.0, "speed_text": "1.0x"})
            self.assertEqual(ap.slider_vol.value(), MAX_VOLUME_PCT)
            self.assertEqual(ap._boost_volume_pct, 150)
            self.assertAlmostEqual(ap._boost_rate, 2.0, places=4)
        finally:
            ap.close()
            ap.deleteLater()

    def test_fetch_audio_worker_snapshot_metadata_and_file_mode_recovery(self):
        ap, mw, _ = self._make_ap()
        tmp = tempfile.TemporaryDirectory()
        try:
            src_wav = _write_synthetic_wav(os.path.join(tmp.name, "tiny_src.wav"), duration_s=0.5)
            words = [
                {"word": "one", "start": 0.0, "end": 0.2},
                {"word": "two", "start": 0.2, "end": 0.4},
            ]
            mw.text_canvas.words_data = words
            mw._transcription_source = {"source_type": "file", "source_files": [src_wav]}

            # Real FFmpeg recovery in File Mode without Resolve connection
            osdoc = OSDoctor()
            real_eng = AudioEngine(osdoc, MagicMock(is_connected=lambda: False))
            recovered = real_eng.prepare_preview_audio({"source_type": "file", "source_files": [src_wav]})
            self.assertIsNotNone(recovered)
            self.assertTrue(os.path.isfile(recovered))
            self.assertGreater(os.path.getsize(recovered), 1000)

            # Negative guard (Point 13 P1): Explicit Resolve Mode with disconnected Resolve
            # MUST return None instead of recovering uncut raw source media!
            resolve_recovered = real_eng.prepare_preview_audio({"source_type": "resolve", "source_files": [src_wav]})
            self.assertIsNone(resolve_recovered)

            # Legacy save without source_type still allows local fallback when disconnected
            legacy_recovered = real_eng.prepare_preview_audio({"source_files": [src_wav]})
            self.assertIsNotNone(legacy_recovered)

            # _snapshot_fetch_settings captures on GUI thread
            snap = ap._snapshot_fetch_settings()
            self.assertEqual(snap["source_type"], "file")
            self.assertEqual(snap["source_files"], [src_wav])

            # Test stale _fetch_gen ignored and valid completion writes ONLY words_data[0]
            captured_slot = {}

            class FakeWorker:
                def __init__(self, engine, settings):
                    self.engine = engine
                    self.settings = settings
                    self.finished = SimpleNamespace(connect=lambda cb: captured_slot.setdefault("cb", cb))
                def start(self):
                    pass
                def isRunning(self):
                    return False

            with patch("gui.components.audio_preview._FetchAudioWorker", FakeWorker), \
                 patch.object(ap, "check_audio_availability") as mock_check:
                ap._on_fetch_missing_audio()
                old_cb = captured_slot["cb"]
                # Simulate rebuild/close bumping generation
                ap._fetch_gen += 1
                old_cb(recovered)
                mock_check.assert_not_called()
                self.assertNotIn("meta_audio_path", words[0])

                # Fresh fetch completes normally and writes ONLY words[0]
                captured_slot.clear()
                ap._fetching_audio = False
                ap._on_fetch_missing_audio()
                captured_slot["cb"](recovered)
                self.assertEqual(words[0]["meta_audio_path"], recovered)
                self.assertNotIn("meta_audio_path", words[1])
                self.assertEqual(mw.engine.current_analysis_audio_path, recovered)
                mock_check.assert_called_once()
        finally:
            ap.close()
            ap.deleteLater()
            tmp.cleanup()

    def test_dock_layout_states_and_symmetric_centering(self):
        parent = QWidget()
        parent.resize(1280, 720)
        ap, mw, _ = self._make_ap({"show_video_preview": True, "show_timeline_preview": True})
        ap.setParent(parent)
        tmp = tempfile.TemporaryDirectory()
        try:
            tiny_wav = _write_synthetic_wav(os.path.join(tmp.name, "dock.wav"), duration_s=0.3)
            # Missing audio UI calls update_tab_position()
            with patch.object(ap, "update_tab_position") as mock_tab:
                ap._show_missing_audio_ui(is_loading=False, failed=False)
                mock_tab.assert_called()

            # Audio-only auto-hide preserves _pref_show_video = True
            mw.text_canvas.words_data = [{"word": "hi", "start": 0.0, "end": 0.3, "meta_audio_path": tiny_wav}]
            mw._transcription_source = {"source_type": "file", "source_files": [tiny_wav]}
            ap.show_video = True
            ap._pref_show_video = True
            with patch.object(ap.waveform_timeline, "load_from_audio"):
                ap.check_audio_availability()
            self.assertFalse(ap.show_video)
            self.assertTrue(ap._pref_show_video)

            # Expanded state & symmetric Play centering across 75%, 100%, 150% scales
            ap.show_video = True
            ap.show_timeline = True
            ap.is_collapsed = False
            ap._apply_modularity_state()
            ap.show()
            for pct in (75, 100, 150):
                config.init_ui_scaling(self.app, scale_pct=pct, scale_mode="manual")
                ap.resize(1280, ap.sizeHint().height())
                ap._balance_controls_sides()
                self.app.processEvents()
                if ap.btn_play.isVisible():
                    center_x = ap.btn_play.mapTo(ap.controls_widget, ap.btn_play.rect().center()).x()
                    self.assertLessEqual(abs(center_x - ap.controls_widget.width() // 2), max(40, int(ap.controls_widget.width() * 0.08)))
        finally:
            config.init_ui_scaling(self.app, scale_pct=100, scale_mode="manual")
            ap.close()
            ap.deleteLater()
            parent.close()
            parent.deleteLater()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
