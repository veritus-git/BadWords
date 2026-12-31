#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression & live empirical tests for Cementing Point 5:
  - Cross-platform FFmpeg/FFprobe discovery (Windows _test_executable, macOS Homebrew dirs, self_heal)
  - Real FFmpeg audio extraction on spaces/Unicode/apostrophe paths, multi-stream MKV (Decision 3A),
    silent video-only clips & mixed B-roll queue silence padding (Decision 4A), and progress/cancel
  - Dedicated P10/P85 silence track (highpass 80 Hz + auto-threshold + hysteresis + Silero VAD guard)
    without modifying raw source WAV for ASR v2 or playback
  - Negative/scientific FFmpeg silencedetect timestamp parsing
  - DaVinci Resolve Direct Audio (Bridge Lua + Native) parity: speed/FX/disabled/multi-stream fallback (Decision 6A)
  - Real PySide6 offscreen widget verification (FileDropZone multi-stream selector & Silence panel Auto-threshold)
"""

import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest.mock import MagicMock, patch

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)


def _write_pcm16_wav(path: str, samples: np.ndarray, sr: int = 48000, channels: int = 1) -> None:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _make_speech_and_pause_signal(
    sr: int = 16000,
    speech_amp: float = 0.25,
    noise_amp: float = 0.002,
    hum_50hz_amp: float = 0.0,
    seed: int = 42,
) -> np.ndarray:
    """
    Creates a 6.0 s signal:
      [0.0 - 1.2s]: room noise (+ optional 50 Hz hum)
      [1.2 - 2.6s]: speech-like multi-harmonic signal (300-2200 Hz) + noise
      [2.6 - 4.0s]: room noise (+ optional 50 Hz hum)
      [4.0 - 5.2s]: speech-like signal with soft trailing decay + noise
      [5.2 - 6.0s]: room noise (+ optional 50 Hz hum)
    """
    rng = np.random.default_rng(seed)
    n = int(sr * 6.0)
    t = np.arange(n, dtype=np.float64) / float(sr)
    sig = rng.normal(0.0, noise_amp, size=n)
    if hum_50hz_amp > 0.0:
        sig += hum_50hz_amp * np.sin(2.0 * math.pi * 50.0 * t)

    def _add_speech(t0: float, t1: float, amp: float, fade_tail: bool = False):
        i0, i1 = int(t0 * sr), int(t1 * sr)
        ts = t[i0:i1]
        env = np.ones(i1 - i0, dtype=np.float64)
        if fade_tail:
            tail_n = int(0.25 * sr)
            if tail_n < len(env):
                env[-tail_n:] = np.linspace(1.0, 0.12, tail_n)
        wave_s = (
            0.55 * np.sin(2.0 * math.pi * 320.0 * ts)
            + 0.30 * np.sin(2.0 * math.pi * 880.0 * ts)
            + 0.15 * np.sin(2.0 * math.pi * 1950.0 * ts)
        )
        sig[i0:i1] += amp * env * wave_s

    _add_speech(1.2, 2.6, speech_amp, fade_tail=False)
    _add_speech(4.0, 5.2, speech_amp, fade_tail=True)
    return sig.astype(np.float32)


class _DummyOSDoc:
    def __init__(self, temp_dir: str, ffmpeg_cmd: str):
        self.is_win = (os.name == "nt")
        self.is_mac = (sys.platform == "darwin")
        self.is_linux = (not self.is_win and not self.is_mac)
        self.os_type = "Windows" if self.is_win else ("Darwin" if self.is_mac else "Linux")
        self.install_dir = temp_dir
        self.app_data_dir = temp_dir
        self.bin_dir = os.path.join(temp_dir, "bin")
        self.is_dev = True
        self.repo_root = REPO_ROOT
        self._temp_dir = temp_dir
        self._ffmpeg_cmd = ffmpeg_cmd
        self._prefs = {
            "silence_auto_threshold": True,
            "silence_vad_guard": True,
            "silence_threshold_db": -42.0,
            "silence_min_dur": 0.2,
            "ui_spin_pad": 0.05,
        }

    def get_ffmpeg_cmd(self):
        return self._ffmpeg_cmd

    def get_ffprobe_cmd(self):
        return shutil.which("ffprobe")

    def get_ffmpeg_missing_i18n_key(self):
        if self.is_win:
            return "err_ffmpeg_missing_win"
        if self.is_mac:
            return "err_ffmpeg_missing_mac"
        return "err_ffmpeg_missing_linux"

    def get_temp_folder(self):
        return self._temp_dir

    def get_subprocess_kwargs(self):
        return {}

    def get_all_prefs(self):
        return dict(self._prefs)

    def register_active_temp_path(self, _p):
        pass


class TestPoint5FFmpegAndSilence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bw_p5_test_")
        self.ffmpeg = shutil.which("ffmpeg")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # 1. FFmpeg Discovery (Windows verification + macOS Homebrew dirs + self_heal)
    def test_01_osdoc_ffmpeg_discovery_macos_homebrew_and_windows_verify(self):
        import osdoc

        doc = osdoc.OSDoctor.__new__(osdoc.OSDoctor)
        doc.is_win = False
        doc.is_mac = True
        doc.is_linux = False
        doc.os_type = "Darwin"
        doc.bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(doc.bin_dir, exist_ok=True)
        broken_port = os.path.join(doc.bin_dir, "ffmpeg")
        with open(broken_port, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(broken_port, 0o755)

        fake_brew_dir = os.path.join(self.tmp, "opt_homebrew_bin")
        os.makedirs(fake_brew_dir, exist_ok=True)
        fake_brew_ff = os.path.join(fake_brew_dir, "ffmpeg")
        with open(fake_brew_ff, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho 'ffmpeg version 7.1'\nexit 0\n")
        os.chmod(fake_brew_ff, 0o755)

        with patch.object(osdoc, "_get_extra_unix_bin_dirs", return_value=[fake_brew_dir]), \
             patch.object(doc, "_test_executable", side_effect=lambda p: p == fake_brew_ff), \
             patch("osdoc.shutil.which", return_value=None):
            found = doc.get_ffmpeg_cmd()
        self.assertEqual(found, fake_brew_ff)
        self.assertEqual(doc.get_ffmpeg_missing_i18n_key(), "err_ffmpeg_missing_mac")

        # Windows MUST also verify portable ffmpeg.exe via _test_executable (never trust blindly!)
        doc_w = osdoc.OSDoctor.__new__(osdoc.OSDoctor)
        doc_w.is_win = True
        doc_w.is_mac = False
        doc_w.is_linux = False
        doc_w.os_type = "Windows"
        doc_w.bin_dir = os.path.join(self.tmp, "win_bin")
        os.makedirs(doc_w.bin_dir, exist_ok=True)
        bad_win_ff = os.path.join(doc_w.bin_dir, "ffmpeg.exe")
        with open(bad_win_ff, "wb") as f:
            f.write(b"")  # 0-byte corrupted exe

        with patch.object(doc_w, "_test_executable", side_effect=lambda p: p == "C:\\Tools\\ffmpeg.exe") as mock_test, \
             patch("osdoc.shutil.which", return_value="C:\\Tools\\ffmpeg.exe"):
            res_w = doc_w.get_ffmpeg_cmd()
        self.assertEqual(res_w, "C:\\Tools\\ffmpeg.exe")
        self.assertGreaterEqual(mock_test.call_count, 2)
        self.assertEqual(doc_w.get_ffmpeg_missing_i18n_key(), "err_ffmpeg_missing_win")

    # 2. Signed & scientific timestamp parser for FFmpeg silencedetect
    def test_02_silencedetect_stderr_parser_handles_negative_start_and_scientific(self):
        from engine.silence_detector import parse_ffmpeg_silencedetect_stderr

        stderr = (
            "[silencedetect @ 0x1] silence_start: -0.000125\n"
            "[silencedetect @ 0x1] silence_end: 1.25 | silence_duration: 1.250125\n"
            "[silencedetect @ 0x1] silence_start: 3.5e+00\n"
            "[silencedetect @ 0x1] silence_end: 4.8 | silence_duration: 1.3\n"
            "[silencedetect @ 0x1] silence_start: 7.2\n"
        )
        ranges = parse_ffmpeg_silencedetect_stderr(stderr)
        self.assertEqual(len(ranges), 3)
        self.assertAlmostEqual(ranges[0]["s"], 0.0, places=4)
        self.assertAlmostEqual(ranges[0]["e"], 1.25, places=4)
        self.assertAlmostEqual(ranges[1]["s"], 3.5, places=4)
        self.assertAlmostEqual(ranges[1]["e"], 4.8, places=4)
        self.assertAlmostEqual(ranges[2]["s"], 7.2, places=4)
        self.assertAlmostEqual(ranges[2]["e"], 999999.0, places=1)

    # 3. Dedicated P10/P85 silence detector across 4 real-world acoustic environments + 50 Hz hum + VAD guard
    def test_03_silence_p10_p85_calibration_hum_rejection_and_vad_guard(self):
        from engine.silence_detector import (
            compute_silence_profile,
            detect_silence_from_profile,
            SilenceProfile,
        )

        # (a) Quiet XLR mic (-28 dB speech, -62 dB floor) + 50 Hz desk hum (-24 dB hum that would break unfiltered -42 dB!)
        xlr_wav = os.path.join(self.tmp, "xlr_hum.wav")
        _write_pcm16_wav(
            xlr_wav,
            _make_speech_and_pause_signal(sr=16000, speech_amp=0.06, noise_amp=0.0008, hum_50hz_amp=0.08),
            sr=16000,
        )
        prof_xlr = compute_silence_profile(xlr_wav, ffmpeg_cmd=self.ffmpeg, use_vad=False)
        self.assertIsNotNone(prof_xlr)
        # 80 Hz 4th-order highpass strongly attenuates 50 Hz hum, keeping auto_threshold safely below speech and above noise
        self.assertLess(prof_xlr.auto_threshold_db, prof_xlr.speech_p85_db - 6.0)
        self.assertGreater(prof_xlr.auto_threshold_db, prof_xlr.noise_floor_db + 2.5)
        sil_xlr = detect_silence_from_profile(prof_xlr, threshold_db=None, min_dur=0.4, use_vad_guard=False)
        # Should detect the 3 pauses: [0-1.2], [2.6-4.0], [5.2-6.0] without cutting speech [1.2-2.6] or [4.0-5.2]
        self.assertGreaterEqual(len(sil_xlr), 3, f"Expected >=3 pauses for XLR+hum, got {sil_xlr}")
        for s in sil_xlr:
            # Must not eat center of speech [1.5..2.3] or [4.3..4.9]
            self.assertFalse(s["s"] < 1.8 and s["e"] > 2.0, f"Cut through speech 1: {s}")
            self.assertFalse(s["s"] < 4.4 and s["e"] > 4.7, f"Cut through speech 2: {s}")

        # (b) Noisy room / PC fan (-14 dB speech, -36 dB noise floor -> fixed -42 dB would detect 0 pauses!)
        noisy_wav = os.path.join(self.tmp, "noisy_room.wav")
        _write_pcm16_wav(
            noisy_wav,
            _make_speech_and_pause_signal(sr=16000, speech_amp=0.35, noise_amp=0.016, hum_50hz_amp=0.0),
            sr=16000,
        )
        prof_noisy = compute_silence_profile(noisy_wav, ffmpeg_cmd=self.ffmpeg, use_vad=False)
        self.assertIsNotNone(prof_noisy)
        self.assertGreater(prof_noisy.auto_threshold_db, -36.0)
        sil_noisy = detect_silence_from_profile(prof_noisy, threshold_db=None, min_dur=0.4, use_vad_guard=False)
        self.assertGreaterEqual(len(sil_noisy), 3, f"Expected >=3 pauses in noisy room, got {sil_noisy}")

        # (c) Loud USB mic with digital OBS noise gate (0.0 in pauses, -16 dB speech)
        gated_wav = os.path.join(self.tmp, "obs_gated.wav")
        _write_pcm16_wav(
            gated_wav,
            _make_speech_and_pause_signal(sr=16000, speech_amp=0.28, noise_amp=0.0, hum_50hz_amp=0.0),
            sr=16000,
        )
        prof_gated = compute_silence_profile(gated_wav, ffmpeg_cmd=self.ffmpeg, use_vad=False)
        self.assertIsNotNone(prof_gated)
        self.assertLessEqual(prof_gated.auto_threshold_db, -24.0)
        sil_gated = detect_silence_from_profile(prof_gated, threshold_db=None, min_dur=0.4, use_vad_guard=False)
        self.assertGreaterEqual(len(sil_gated), 3)

        # (d) Silero VAD quiet-speech guard: protects a soft whisper window even when RMS is below threshold
        rms_arr = np.full(150, -55.0, dtype=np.float32)  # 3.0s at 20ms hop, all quiet
        vad_arr = np.zeros(94, dtype=np.float32)          # 3.0s at 32ms hop
        vad_arr[31:63] = 0.85                             # strong human speech from ~1.0s to ~2.0s
        syn_prof = SilenceProfile(
            audio_path="syn.wav", file_size=100, file_mtime=0.0,
            duration_s=3.0, hop_s=0.020, rms_db=rms_arr,
            noise_floor_db=-55.0, speech_p85_db=-20.0, auto_threshold_db=-42.0,
            vad_probs=vad_arr, vad_hop_s=0.032,
        )
        sil_no_vad = detect_silence_from_profile(syn_prof, threshold_db=-42.0, min_dur=0.2, use_vad_guard=False)
        sil_with_vad = detect_silence_from_profile(syn_prof, threshold_db=-42.0, min_dur=0.2, use_vad_guard=True)
        self.assertEqual(len(sil_no_vad), 1)
        self.assertGreaterEqual(len(sil_with_vad), 2)
        # Protected speech region [1.0..2.0] must NOT be covered by silence
        for r in sil_with_vad:
            self.assertFalse(r["s"] < 1.3 and r["e"] > 1.7, f"VAD failed to protect quiet speech: {r}")

        # (e) Isolated 1-frame (20 ms) low-level lip-smack click inside dead air must NOT split a pause,
        #     and a real 0.30s pause between two VAD-active words must NOT be erased by VAD edge over-dilation.
        rms_click = np.full(100, -18.0, dtype=np.float32)  # 2.0s speech
        rms_click[25:48] = -62.5                            # 0.46s dead-air pause [0.50..0.96]
        rms_click[36] = -45.5                               # single 20 ms lip-smack click at 0.72s
        vad_click = np.full(63, 0.90, dtype=np.float32)
        vad_click[16:30] = 0.04                             # silence in VAD [0.51..0.96]
        prof_click = SilenceProfile(
            audio_path="click.wav", file_size=100, file_mtime=0.0,
            duration_s=2.0, hop_s=0.020, rms_db=rms_click,
            noise_floor_db=-62.5, speech_p85_db=-18.0, auto_threshold_db=-52.5,
            vad_probs=vad_click, vad_hop_s=0.032,
        )
        sil_click = detect_silence_from_profile(prof_click, threshold_db=None, min_dur=0.20, use_vad_guard=True)
        self.assertEqual(len(sil_click), 1, f"Single 20ms click or VAD over-dilation broke dead-air pause: {sil_click}")
        self.assertGreaterEqual(sil_click[0]["e"] - sil_click[0]["s"], 0.35)

        # (f) Regression guard: silence_detector must import the real `probe_onnxruntime_health` helper from asr_v2
        from engine import asr_v2 as _asr_v2
        self.assertTrue(callable(getattr(_asr_v2, "probe_onnxruntime_health", None)))
        with open(os.path.join(SRC_DIR, "engine", "silence_detector.py"), encoding="utf-8") as _f:
            sd_src = _f.read()
        self.assertNotIn("is_onnxruntime_usable", sd_src)
        self.assertIn("probe_onnxruntime_health", sd_src)

        # (g) Decision 2A: ultra-quiet mic (-43 dB speech, -75 dB floor) must NOT be clamped at -60 dB
        from engine.silence_detector import compute_auto_threshold_db
        quiet_rms = np.concatenate([
            np.full(100, -75.0, dtype=np.float32),
            np.full(100, -43.0, dtype=np.float32),
        ])
        q_p10, q_p85, q_thr = compute_auto_threshold_db(quiet_rms)
        self.assertLess(q_thr, -62.0, f"Quiet mic auto_threshold should drop below -62 dB, got {q_thr}")
        self.assertGreater(q_thr, q_p10 + 3.0)
        self.assertLess(q_thr, q_p85 - 14.0)

        # (g2) Silero VAD pause-median refinement: momentary -75 dB gate dips must NOT drag
        #      auto_threshold below actual -61.5 dB room-noise pauses.
        mixed_rms = np.concatenate([
            np.full(30, -75.5, dtype=np.float32),   # brief digital-gate dips (P10 = -75.5)
            np.full(70, -61.5, dtype=np.float32),   # real room-noise pauses (non-speech P50 = -61.5)
            np.full(40, -56.0, dtype=np.float32),   # quiet speech
            np.full(60, -39.0, dtype=np.float32),   # normal speech
        ])
        mixed_vad = np.concatenate([
            np.full(63, 0.03, dtype=np.float32),    # non-speech (first 2.0s)
            np.full(63, 0.90, dtype=np.float32),    # speech (last 2.0s)
        ])
        v_noise, v_speech, v_thr = compute_auto_threshold_db(mixed_rms, vad_probs=mixed_vad, hop_s=0.020, vad_hop_s=0.032)
        self.assertGreaterEqual(v_thr, -60.0, f"VAD pause-median should lift threshold above -61.5 dB room noise, got {v_thr}")
        self.assertLessEqual(v_thr, -56.0, f"VAD pause-median must stay safely below quiet speech (-56 dB), got {v_thr}")

        # (h) Decision 3A: _refine_pause_border_edges_waveform trims >= 140ms dead silence glued to word edges
        sr = 16000
        t_ax = np.arange(int(sr * 2.5), dtype=np.float32) / sr
        audio_3a = np.zeros_like(t_ax)
        # Word 1 voiced at [0.60..0.90], Word 2 voiced at [1.40..1.70]
        audio_3a[int(0.60 * sr):int(0.90 * sr)] = 0.08 * np.sin(2.0 * np.pi * 240.0 * t_ax[int(0.60 * sr):int(0.90 * sr)])
        audio_3a[int(1.40 * sr):int(1.70 * sr)] = 0.08 * np.sin(2.0 * np.pi * 280.0 * t_ax[int(1.40 * sr):int(1.70 * sr)])
        stretched_words = [
            {"text": "BIOS,", "start": 0.10, "end": 0.90},   # 0.50s dead silence glued to start
            {"text": "twoim", "start": 1.40, "end": 2.10},   # 0.40s dead silence glued to end
        ]
        refined = _asr_v2._refine_pause_border_edges_waveform(stretched_words, audio_3a, sr=sr)
        self.assertGreaterEqual(refined[0]["start"], 0.55, f"Leading dead silence not trimmed: {refined[0]}")
        self.assertLessEqual(refined[0]["start"], 0.62)
        self.assertLessEqual(refined[1]["end"], 1.76, f"Trailing dead silence not trimmed: {refined[1]}")
        self.assertGreaterEqual(refined[1]["end"], 1.68)

    # 4. Live FFmpeg test: multi-stream MKV (Track 1 = 440Hz, Track 2 = 1200Hz), Unicode/spaces/apostrophe paths,
    #    video-only silent file error (Decision 4A), and mixed queue silent B-roll padding!
    def test_04_live_ffmpeg_multistream_unicode_paths_and_silent_clips(self):
        if not self.ffmpeg:
            self.skipTest("ffmpeg not installed on host")
        from engine.audio_engine import AudioEngine, PipelineUserError

        fancy_dir = os.path.join(self.tmp, "Katalog O'Connora - śćżółć")
        os.makedirs(fancy_dir, exist_ok=True)

        # Build a real 2-audio-stream MKV: Stream 0 = loud 440 Hz tone (game), Stream 1 = silence+880 Hz (mic)
        mkv_2stream = os.path.join(fancy_dir, "obs nagranie ść.mkv")
        subprocess.run(
            [
                self.ffmpeg, "-y", "-nostdin",
                "-f", "lavfi", "-i", "color=c=black:s=160x90:r=24:d=2.0",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=2.0",
                "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
                "-metadata:s:a:0", "title=Game",
                "-metadata:s:a:1", "title=Mic",
                "-c:v", "mpeg4", "-c:a", "pcm_s16le",
                mkv_2stream,
            ],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )

        # Build a real silent video-only MP4 (no audio stream)
        silent_mp4 = os.path.join(fancy_dir, "niemy ekran ść.mp4")
        subprocess.run(
            [
                self.ffmpeg, "-y", "-nostdin",
                "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=24:d=1.5",
                "-an", "-c:v", "mpeg4",
                silent_mp4,
            ],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )

        os_doc = _DummyOSDoc(self.tmp, self.ffmpeg)
        eng = AudioEngine(os_doc, MagicMock())

        # Probe 2-stream MKV
        clips_2 = eng.probe_media_files([mkv_2stream])
        self.assertEqual(len(clips_2), 1)
        self.assertTrue(clips_2[0]["has_audio"])
        self.assertEqual(len(clips_2[0]["audio_streams"]), 2)
        self.assertEqual(clips_2[0]["audio_streams"][0]["title"], "Game")
        self.assertEqual(clips_2[0]["audio_streams"][1]["title"], "Mic")

        # Extract Stream 0 (loud 440 Hz) vs Stream 1 (silent Mic) -> verify RMS differs dramatically!
        out_s0 = os.path.join(self.tmp, "out_s0.wav")
        out_s1 = os.path.join(self.tmp, "out_s1.wav")
        out_mix = os.path.join(self.tmp, "out_mix.wav")
        pct_events = []
        self.assertTrue(
            eng.extract_and_concat_source_audio(
                clips_2, out_s0, progress_callback=pct_events.append,
                audio_stream_selection={os.path.abspath(mkv_2stream): 0},
            )
        )
        self.assertTrue(
            eng.extract_and_concat_source_audio(
                clips_2, out_s1,
                audio_stream_selection={os.path.abspath(mkv_2stream): 1},
            )
        )
        self.assertTrue(
            eng.extract_and_concat_source_audio(
                clips_2, out_mix,
                audio_stream_selection={os.path.abspath(mkv_2stream): "all"},
            )
        )

        def _wav_rms(p):
            with wave.open(p, "rb") as wf:
                data = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
                return float(np.sqrt(np.mean(data * data)))

        self.assertGreater(_wav_rms(out_s0), 0.05)
        self.assertLess(_wav_rms(out_s1), 0.001)
        self.assertGreater(_wav_rms(out_mix), 0.04)

        # Decision 4A: video-only silent file alone -> clean PipelineUserError with err_no_audio_track
        clips_silent = eng.probe_media_files([silent_mp4])
        self.assertEqual(len(clips_silent), 1)
        self.assertFalse(clips_silent[0]["has_audio"])
        eng.last_pipeline_error = None
        out_fail = os.path.join(self.tmp, "out_fail.wav")
        ok_sil = eng.extract_and_concat_source_audio(clips_silent, out_fail)
        self.assertFalse(ok_sil)
        self.assertIsNotNone(eng.last_pipeline_error)
        self.assertIsInstance(eng.last_pipeline_error[0], PipelineUserError)

        # Decision 4A: mixed queue (audio MKV + silent B-roll MP4) -> succeeds and preserves combined duration (~3.5s)
        clips_mixed = eng.probe_media_files([mkv_2stream, silent_mp4])
        out_mixed = os.path.join(self.tmp, "out_mixed.wav")
        self.assertTrue(eng.extract_and_concat_source_audio(clips_mixed, out_mixed))
        dur_mixed = eng._get_audio_duration(out_mixed)
        self.assertAlmostEqual(dur_mixed, 3.5, delta=0.25)

        # Live Fast Silence end-to-end on real WAV with P10/P85 auto-threshold (no _norm.wav created!)
        real_wav = os.path.join(fancy_dir, "real_speech_ść.wav")
        _write_pcm16_wav(
            real_wav,
            _make_speech_and_pause_signal(sr=48000, speech_amp=0.25, noise_amp=0.003, hum_50hz_amp=0.05),
            sr=48000,
        )
        words_data, _ = eng.run_fast_silence_pipeline({
            "source_files": [real_wav],
            "silence_auto_threshold": True,
            "silence_vad_guard": False,
            "silence_min_dur": 0.3,
            "padding_s": 0.05,
        })
        self.assertIsNotNone(words_data)
        meta = words_data[0]
        self.assertAlmostEqual(meta["meta_audio_duration"], 6.0, delta=0.1)
        self.assertIsNotNone(meta.get("meta_silence_auto_threshold_db"))
        self.assertTrue(meta.get("meta_silence_auto_mode"))
        self.assertGreaterEqual(len(meta.get("meta_global_silence") or []), 3)
        # Verify NO _norm.wav was written to disk
        norm_files = [fn for fn in os.listdir(self.tmp) if "_norm" in fn]
        self.assertEqual(norm_files, [])

    # 5. DaVinci Resolve Direct Audio parity (Decision 6A: Bridge Lua + Native speed/FX/disabled/multi-stream)
    def test_05_resolve_direct_audio_bridge_and_native_guards(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "bridge"
        rh.fps = 29.97
        rh.bridge_start_frame = 0
        rh.os_doc = None
        rh.project = None
        rh.bridge_client = MagicMock()

        dummy_file = os.path.join(self.tmp, "single.wav")
        _write_pcm16_wav(dummy_file, np.zeros(4800, dtype=np.float32), sr=48000)

        # (a) Bridge reports requires_render (e.g. Clip Speed 150% on Free 21.1+) -> must return None
        rh.bridge_client.call.return_value = {
            "ok": True, "requires_render": True, "render_reason": "clip_speed",
            "clips": [{"track_type": "audio", "file_path": dummy_file, "start_frame": 0, "duration": 24, "left_offset": 0, "clip_speed": 150.0}],
            "fps": 29.97, "tl_start_frame": 0,
        }
        self.assertIsNone(rh.get_direct_audio_info("TL1"))

        # (b) Bridge clip_enabled=False even without requires_render -> must return None
        rh.bridge_client.call.return_value = {
            "ok": True, "requires_render": False,
            "clips": [{"track_type": "audio", "file_path": dummy_file, "start_frame": 0, "duration": 24, "left_offset": 0, "clip_enabled": False}],
            "fps": 29.97, "tl_start_frame": 0,
        }
        self.assertIsNone(rh.get_direct_audio_info("TL1"))

        # (c) Multi-stream source container (>=2 audio streams, e.g. OBS Game + Mic) -> must return None
        rh.bridge_client.call.return_value = {
            "ok": True, "requires_render": False,
            "clips": [{"track_type": "audio", "file_path": dummy_file, "start_frame": 0, "duration": 24, "left_offset": 0, "clip_enabled": True, "clip_speed": 100.0}],
            "fps": 29.97, "tl_start_frame": 0,
        }
        with patch.object(rh, "_count_source_audio_streams", return_value=2):
            self.assertIsNone(rh.get_direct_audio_info("TL1", track_indices=[2]))

        # (d) Single-stream clean clip -> succeeds with exact NTSC 30000/1001 fps!
        with patch.object(rh, "_count_source_audio_streams", return_value=1):
            info = rh.get_direct_audio_info("TL1", track_indices=[1])
        self.assertIsNotNone(info)
        self.assertAlmostEqual(info["fps"], 30000.0 / 1001.0, places=6)

        # (e) Verify Lua bridge source includes GetClipEnabled / Clip Speed / Audio FX checks
        lua_path = os.path.join(REPO_ROOT, "setupfiles", "BadWords Bridge.lua")
        with open(lua_path, "r", encoding="utf-8") as f:
            lua_src = f.read()
        self.assertIn("GetClipEnabled", lua_src)
        self.assertIn("Clip Speed", lua_src)
        self.assertIn("Audio FX", lua_src)
        self.assertIn("requires_render", lua_src)

    # 6. Real PySide6 offscreen GUI check: FileDropZone multi-stream & silent badges + SilencePanel Auto-threshold
    def test_06_gui_file_drop_zone_multistream_and_silence_panel_auto_toggle(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QWidget
        from gui.widgets.file_drop_zone import FileDropZone
        from gui.panels.silence_panel import build_silence_panel
        from gui.utils import _txt

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        # FileDropZone multi-stream single file & silent badge
        fz = FileDropZone(lang="en")
        f_multi = os.path.join(self.tmp, "obs_2tr.mkv")
        f_silent = os.path.join(self.tmp, "silent.mp4")
        open(f_multi, "wb").close()
        open(f_silent, "wb").close()

        fz._durations_sec_cache[f_multi] = 12.0
        fz._durations_cache[f_multi] = "00:12"
        fz._audio_streams_cache[f_multi] = [
            {"stream_index": 0, "channels": 2, "title": "Game"},
            {"stream_index": 1, "channels": 1, "title": "Mic"},
        ]
        fz._durations_sec_cache[f_silent] = 5.0
        fz._durations_cache[f_silent] = "00:05"
        fz._audio_streams_cache[f_silent] = []

        fz.set_files([f_multi])
        self.assertFalse(fz.audio_track_row.isHidden())
        self.assertEqual(len(fz.combo_audio_track.options_list), 3)  # Track 1, Track 2, All tracks
        # Switch to Track 2 (Mic)
        fz._on_single_audio_track_changed(fz.combo_audio_track.options_list[1])
        self.assertEqual(fz.get_audio_stream_selection()[os.path.abspath(f_multi)], 1)

        # Silent file shows amber No audio badge and hides track selector
        fz.set_files([f_silent])
        self.assertTrue(fz.audio_track_row.isHidden())
        self.assertIn("No audio", fz.lbl_file_info.text())

        # Silence panel Auto-threshold toggle dims manual threshold slider when ON (default) and enables when OFF
        class _FakeWin(QWidget):
            def __init__(self):
                super().__init__()
                self.lang = "en"
                self.engine = MagicMock()
                self.engine.load_preferences.return_value = {
                    "silence_auto_threshold": True,
                    "panel_silence_threshold_db": -42.0,
                    "silence_min_dur": 0.2,
                }
                self.saved = {}
                self.recomputed = 0

            def txt(self, key, default=None):
                return _txt("en", key, default or key)

            def _create_info_icon(self, _key):
                return QWidget()

            def _save_single_pref(self, k, v):
                self.saved[k] = v

            def _trigger_silence_recompute(self):
                self.recomputed += 1

            def _refresh_cut_preview(self):
                pass

        fw = _FakeWin()
        panel = build_silence_panel(fw)
        self.assertIsNotNone(panel)
        self.assertTrue(fw.tgl_silence_auto_thresh.isChecked())
        self.assertFalse(fw.slider_thresh.isEnabled())
        self.assertFalse(fw.spin_thresh.isEnabled())

        # Display computed P10/P85 auto threshold while disabled
        fw._update_silence_auto_thresh_ui(True, computed_db=-48.5)
        self.assertEqual(fw.spin_thresh.text(), "-48.5")

        # Turn Auto-threshold OFF -> enables manual slider/input and triggers recompute
        fw.tgl_silence_auto_thresh.setChecked(False)
        self.assertTrue(fw.slider_thresh.isEnabled())
        self.assertTrue(fw.spin_thresh.isEnabled())
        self.assertEqual(fw.saved.get("silence_auto_threshold"), False)
        self.assertGreaterEqual(fw.recomputed, 1)

        # Decision 1A: WaveformTimelineWidget purely visual auto-gain on quiet audio (loud stays 1.0x)
        from gui.components.waveform_timeline import WaveformTimelineWidget
        from engine.waveform import WaveformPeaks
        wt = WaveformTimelineWidget(parent=None, main_window=None)
        wt.resize(400, 120)
        quiet_peaks = WaveformPeaks(
            peaks_max=np.full(400, 0.04, dtype=np.float32),
            peaks_min=np.full(400, -0.04, dtype=np.float32),
            peaks_rms=np.full(400, 0.025, dtype=np.float32),
            duration=2.0,
            points_per_second=200,
        )
        wt._audio_path = "quiet.wav"
        wt._on_peaks_ready(quiet_peaks, "quiet.wav")
        wt.grab()
        self.assertGreater(getattr(wt, "_wf_visual_gain", 1.0), 4.0)

        loud_peaks = WaveformPeaks(
            peaks_max=np.full(400, 0.70, dtype=np.float32),
            peaks_min=np.full(400, -0.70, dtype=np.float32),
            peaks_rms=np.full(400, 0.45, dtype=np.float32),
            duration=2.0,
            points_per_second=200,
        )
        wt._audio_path = "loud.wav"
        wt._on_peaks_ready(loud_peaks, "loud.wav")
        wt.grab()
        self.assertAlmostEqual(getattr(wt, "_wf_visual_gain", 0.0), 1.0, places=3)
        wt.close()

        fz.close()
        panel.close()
        fw.close()


if __name__ == "__main__":
    unittest.main()
