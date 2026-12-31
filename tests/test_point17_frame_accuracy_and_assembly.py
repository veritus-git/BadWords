#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Point 17 regression suite: Frame Accuracy & DaVinci Resolve XML/DRT Timeline Assembly.
Runs in < 3s without launching BadWordsGUI() or using long sleeps.
"""

import json
import math
import os
import re
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import assembler
from api.resolve.assembly_ops import ResolveAssemblyOpsMixin
from api.resolve.timeline_ops import ResolveTimelineOpsMixin
from api.resolve.transport import ResolveTransportMixin
from api.resolve_py_bridge import ResolvePythonBridge
from engine.audio_engine import AudioEngine
from engine.frame_math import (
    RESOLVE_OP_COLOR_MAP,
    frame_to_seconds,
    frames_to_timecode,
    get_exact_fps,
    get_fcp7_rate_params,
    get_fcp7_rate_strings,
    op_resolve_color,
    sanitize_exchange_basename,
    seconds_to_frame,
    timecode_to_frames,
)


class _DummyResolveHandler(ResolveTransportMixin, ResolveAssemblyOpsMixin, ResolveTimelineOpsMixin):
    def __init__(self, fps=24.0, backend="native", project=None, timeline=None, resolve=None, media_pool=None, bridge_client=None):
        self.fps = fps
        self.backend = backend
        self.project = project
        self.timeline = timeline
        self.resolve = resolve
        self.media_pool = media_pool
        self.bridge_client = bridge_client
        self.bridge_start_frame = 0
        self.bridge_timelines = []
        self.bridge_timeline_name = ""
        self.bridge_project_name = "TestProj" if backend == "bridge" else ""
        self.bridge_product_name = ""
        self.bridge_version = ""
        self._cached_start_frame = None
        self._cached_start_frame_tl_id = None
        self._drt_probe_cached = None
        self._tracks_cache = {}
        self.os_doc = None


class _FakeClipItem:
    def __init__(self, start, duration=10, color="", name="clip"):
        self._start = start
        self._duration = duration
        self._color = color
        self._name = name
        self.set_color_calls = []

    def GetStart(self):
        return self._start

    def GetDuration(self):
        return self._duration

    def GetClipColor(self):
        return self._color

    def SetClipColor(self, color):
        self._color = color
        self.set_color_calls.append(color)
        return True

    def GetName(self):
        return self._name


class _FakeTimeline:
    def __init__(self, name, start_frame=86400, fps=23.976, video_tracks=None, audio_tracks=None):
        self._name = name
        self._start_frame = start_frame
        self._fps = fps
        self._video_tracks = video_tracks or []
        self._audio_tracks = audio_tracks or []

    def GetName(self):
        return self._name

    def SetName(self, name):
        self._name = name
        return True

    def GetStartFrame(self):
        return self._start_frame

    def GetSetting(self, key):
        if key == "timelineFrameRate":
            return str(self._fps)
        return ""

    def GetTrackCount(self, track_type):
        return len(self._video_tracks if track_type == "video" else self._audio_tracks)

    def GetItemListInTrack(self, track_type, idx):
        tracks = self._video_tracks if track_type == "video" else self._audio_tracks
        if 1 <= idx <= len(tracks):
            return tracks[idx - 1]
        return []

    def SetCurrentTimecode(self, tc):
        self._last_tc = tc
        return True


class _FakeProject:
    def __init__(self, timelines):
        self._timelines = list(timelines)
        self._current = timelines[0] if timelines else None

    def GetName(self):
        return "TestProj"

    def GetTimelineCount(self):
        return len(self._timelines)

    def GetTimelineByIndex(self, idx):
        if 1 <= idx <= len(self._timelines):
            return self._timelines[idx - 1]
        return None

    def GetCurrentTimeline(self):
        return self._current

    def SetCurrentTimeline(self, tl):
        self._current = tl
        return True

    def GetMediaPool(self):
        return None


def _make_audio_engine(os_doc=None, rh=None):
    eng = AudioEngine.__new__(AudioEngine)
    eng.os_doc = os_doc or MagicMock()
    eng.resolve_handler = rh or MagicMock()
    eng.ffmpeg_cmd = "ffmpeg"
    eng.txt = lambda key, *a, **kw: key
    return eng


def _make_minimal_fcp7_xml(
    video_items_xml="",
    audio_items_xml="",
    audio_section_attrs="",
    seq_duration=300,
    timebase=24,
    ntsc="TRUE",
    file_channels=2,
    media_path="file://localhost/tmp/test_media.mov",
):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<xmeml version="5">
  <sequence id="seq-1">
    <name>Orig</name>
    <duration>{seq_duration}</duration>
    <rate><timebase>{timebase}</timebase><ntsc>{ntsc}</ntsc></rate>
    <media>
      <video>
        <format><samplecharacteristics><width>1920</width><height>1080</height></samplecharacteristics></format>
        <track>{video_items_xml}</track>
      </video>
      <audio {audio_section_attrs}>
        <numOutputChannels>{file_channels}</numOutputChannels>
        <format><samplecharacteristics><depth>16</depth><samplerate>48000</samplerate></samplecharacteristics></format>
        <track>{audio_items_xml}</track>
      </audio>
    </media>
  </sequence>
</xmeml>'''


class TestFrameMath(unittest.TestCase):
    def test_exact_fps_ntsc_and_integers(self):
        self.assertAlmostEqual(get_exact_fps(23.976), 24000.0 / 1001.0, places=9)
        self.assertAlmostEqual(get_exact_fps(23.98), 24000.0 / 1001.0, places=9)
        self.assertAlmostEqual(get_exact_fps(23.965), 24000.0 / 1001.0, places=9)
        self.assertAlmostEqual(get_exact_fps(23.99), 24000.0 / 1001.0, places=9)
        self.assertAlmostEqual(get_exact_fps(29.97), 30000.0 / 1001.0, places=9)
        self.assertAlmostEqual(get_exact_fps(47.952), 48000.0 / 1001.0, places=9)
        self.assertAlmostEqual(get_exact_fps(59.94), 60000.0 / 1001.0, places=9)
        self.assertAlmostEqual(get_exact_fps(119.88), 120000.0 / 1001.0, places=9)
        for intact in (24.0, 25.0, 30.0, 48.0, 50.0, 60.0, 120.0):
            self.assertEqual(get_exact_fps(intact), intact)
        for bad in (0, -24, None, "bad", float("nan"), float("inf")):
            self.assertEqual(get_exact_fps(bad), 24.0)

    def test_fcp7_rate_params_never_invalid_timebase(self):
        self.assertEqual(get_fcp7_rate_params(23.976), (24, True))
        self.assertEqual(get_fcp7_rate_params(23.98), (24, True))
        self.assertEqual(get_fcp7_rate_params(29.97), (30, True))
        self.assertEqual(get_fcp7_rate_params(47.952), (48, True))
        self.assertEqual(get_fcp7_rate_params(59.94), (60, True))
        self.assertEqual(get_fcp7_rate_params(119.88), (120, True))
        self.assertEqual(get_fcp7_rate_strings(23.976), (24, "TRUE"))
        for rate, expected_tb in ((24, 24), (25, 25), (30, 30), (48, 48), (50, 50), (60, 60), (120, 120)):
            self.assertEqual(get_fcp7_rate_params(rate), (expected_tb, False))
            self.assertEqual(get_fcp7_rate_strings(rate), (expected_tb, "FALSE"))
        rh = _DummyResolveHandler()
        for ntsc_rate in (23.976, 29.97, 47.952, 59.94, 119.88):
            tb, is_ntsc = rh._get_fps_params(ntsc_rate)
            self.assertNotIn(tb, (23, 29, 47, 59, 119))
            self.assertTrue(is_ntsc)

    def test_timecode_ndf_df_and_rollover_safety(self):
        self.assertEqual(timecode_to_frames("01:00:00:00", 23.976), 86400)
        self.assertEqual(timecode_to_frames("01:00:00;00", 29.97), 107892)
        self.assertEqual(timecode_to_frames("01:00:00;00", 59.94), 215784)
        self.assertEqual(frames_to_timecode(86400, 23.976), "01:00:00:00")
        self.assertEqual(frames_to_timecode(107892, 29.97, drop_frame=True), "01:00:00;00")
        self.assertEqual(frames_to_timecode(215784, 59.94, drop_frame=True), "01:00:00;00")
        self.assertEqual(frames_to_timecode(1799, 29.97, drop_frame=True), "00:00:59;29")
        self.assertEqual(frames_to_timecode(1800, 29.97, drop_frame=True), "00:01:00;02")
        self.assertEqual(frames_to_timecode(3599, 59.94, drop_frame=True), "00:00:59;59")
        self.assertEqual(frames_to_timecode(3600, 59.94, drop_frame=True), "00:01:00;04")
        for f in range(0, 200):
            tc = frames_to_timecode(f, 23.976)
            ff = int(tc.split(":")[-1])
            self.assertLess(ff, 24)
        # Roundtrip seconds/frame uses exact NTSC rational
        f10h = seconds_to_frame(36000.0, 23.976)
        self.assertAlmostEqual(frame_to_seconds(f10h, 23.976), 36000.0, delta=0.05)

    def test_sanitize_exchange_basename_and_colors(self):
        self.assertEqual(sanitize_exchange_basename("My_Timeline"), "My_Timeline")
        s_pl1 = sanitize_exchange_basename("Odcinek żółć")
        s_pl2 = sanitize_exchange_basename("Odcinek zolc")
        s_cjk1 = sanitize_exchange_basename("日本語タイムライン")
        s_cjk2 = sanitize_exchange_basename("한국어타임라인")
        for s in (s_pl1, s_pl2, s_cjk1, s_cjk2):
            self.assertRegex(s, r"^[A-Za-z0-9_-]+$")
            self.assertLessEqual(len(s), 80)
        self.assertNotEqual(s_pl1, s_pl2)
        self.assertNotEqual(s_cjk1, s_cjk2)
        self.assertEqual(op_resolve_color({"type": "bad"}), RESOLVE_OP_COLOR_MAP["bad"])
        self.assertEqual(op_resolve_color({"type": "custom_pink"}), "Pink")
        self.assertIsNone(op_resolve_color({"type": "normal"}))
        self.assertEqual(assembler._op_color({"type": "custom_teal"}), "Teal")


class TestMediaTimecodeInfo(unittest.TestCase):
    def test_bwf_rollover_ndf_df_and_ffmpeg_fallback(self):
        assembler._MEDIA_TC_CACHE.clear()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            # 1) BWF time_reference very close to next second -> must NOT produce :24
            bwf_json = json.dumps({
                "format": {"tags": {"time_reference": str(int(48000 * 0.995))}},
                "streams": [{"codec_type": "audio", "sample_rate": "48000"}],
            })
            fake_proc = MagicMock(returncode=0, stdout=bwf_json, stderr="")
            with patch("engine.standalone_export._resolve_ffprobe_cmd", return_value="ffprobe"), \
                 patch("engine.standalone_export.subprocess.run", return_value=fake_proc):
                frames, tc_str, _sec = assembler.get_media_start_timecode_info(tmp_path, 23.976)
            self.assertEqual(frames, 24)
            self.assertEqual(tc_str, "00:00:01:00")
            self.assertNotIn(":24", tc_str)

            # 2) NDF 01:00:00:00 @ 23.976 -> 86400
            assembler._MEDIA_TC_CACHE.clear()
            ndf_json = json.dumps({"format": {"tags": {"timecode": "01:00:00:00"}}, "streams": []})
            fake_proc.stdout = ndf_json
            with patch("engine.standalone_export._resolve_ffprobe_cmd", return_value="ffprobe"), \
                 patch("engine.standalone_export.subprocess.run", return_value=fake_proc):
                frames, tc_str, _sec = assembler.get_media_start_timecode_info(tmp_path, 23.976)
            self.assertEqual(frames, 86400)
            self.assertEqual(tc_str, "01:00:00:00")

            # 3) DF 01:00:00;00 @ 29.97 -> 107892
            assembler._MEDIA_TC_CACHE.clear()
            df_json = json.dumps({"format": {"tags": {"timecode": "01:00:00;00"}}, "streams": []})
            fake_proc.stdout = df_json
            with patch("engine.standalone_export._resolve_ffprobe_cmd", return_value="ffprobe"), \
                 patch("engine.standalone_export.subprocess.run", return_value=fake_proc):
                frames, tc_str, _sec = assembler.get_media_start_timecode_info(tmp_path, 29.97)
            self.assertEqual(frames, 107892)
            self.assertEqual(tc_str, "01:00:00;00")

            # 4) ffmpeg fallback with DF tag
            assembler._MEDIA_TC_CACHE.clear()
            ff_proc = MagicMock(returncode=0, stdout="", stderr="Duration: 00:01:00.00, start: 0.0\n  timecode: 01:00:00;00\n")
            with patch("engine.standalone_export._resolve_ffprobe_cmd", return_value=None), \
                 patch("engine.standalone_export._resolve_ffmpeg_cmd", return_value="ffmpeg"), \
                 patch("engine.standalone_export.subprocess.run", return_value=ff_proc):
                frames, tc_str, _sec = assembler.get_media_start_timecode_info(tmp_path, 29.97)
            self.assertEqual(frames, 107892)
            self.assertEqual(tc_str, "01:00:00;00")
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


class TestAudioEnginePoint17(unittest.TestCase):
    def test_asr_v2_vs_legacy_offset_and_string_version(self):
        eng = _make_audio_engine()
        words_v2_int = [
            {"word": "hi", "start": 0.0, "end": 0.5, "status": "normal", "meta_asr_version": 2, "meta_audio_duration": 2.0},
            {"word": "bad", "start": 1.0, "end": 1.5, "status": "bad"},
        ]
        words_v2_str = [dict(words_v2_int[0], meta_asr_version="2"), dict(words_v2_int[1])]
        words_legacy = [
            {"word": "hi", "start": 0.0, "end": 0.5, "status": "normal", "meta_audio_duration": 2.0},
            {"word": "bad", "start": 1.0, "end": 1.5, "status": "bad"},
        ]
        ops_int, _ = eng.calculate_timeline_structure_with_cuts(words_v2_int, 30.0, {})
        ops_str, _ = eng.calculate_timeline_structure_with_cuts(words_v2_str, 30.0, {})
        ops_leg, _ = eng.calculate_timeline_structure_with_cuts(words_legacy, 30.0, {"offset": 0.133})
        self.assertEqual(ops_int[0]["e"], 30)  # 1.0s * 30 = 30 (0.0s offset)
        self.assertEqual(ops_str[0]["e"], 30)
        self.assertEqual(ops_leg[0]["e"], 34)  # 30 + round(0.133*30)=4

    def test_tune_silence_ranges_10h_fractional_fps(self):
        eng = _make_audio_engine()
        r_approx = eng.tune_silence_ranges(
            [(10000, 10200), (10210, 10400)],
            {"silence_min_clip": 1.0, "silence_keep": 0.1, "silence_cut_pct": 100.0},
            23.976,
            900000,
        )
        r_exact = eng.tune_silence_ranges(
            [(10000, 10200), (10210, 10400)],
            {"silence_min_clip": 1.0, "silence_keep": 0.1, "silence_cut_pct": 100.0},
            24000.0 / 1001.0,
            900000,
        )
        self.assertEqual(r_approx, r_exact)
        # Verify 10h drift difference between naive 23.976 and exact 24000/1001 is eliminated
        end_f = seconds_to_frame(36000.0, 23.976)
        self.assertEqual(end_f, seconds_to_frame(36000.0, 24000.0 / 1001.0))

    def test_overrides_meta_dur_s4_neighbor_and_cap_clamp(self):
        eng = _make_audio_engine()
        # meta_silence_overrides + meta_audio_duration clamping legacy 999999.0 + S4 silence-neighbor trim
        words = [
            {
                "word": "a", "start": 0.0, "end": 1.0, "status": "normal",
                "meta_asr_version": 2,
                "meta_audio_duration": 6.0,
                "meta_global_silence": [
                    {"s": 1.0, "e": 2.0},
                    {"s": 3.5, "e": 4.2},
                    {"s": 5.0, "e": 999999.0},
                ],
                "meta_silence_overrides": [
                    {"id": "ov1", "mode": "suppressed", "s": 3.5, "e": 4.2, "orig_s": 3.5, "orig_e": 4.2},
                    {"id": "ov2", "mode": "manual", "s": 4.4, "e": 4.8, "orig_s": 4.4, "orig_e": 4.8},
                    {"id": "ov3", "mode": "edited", "s": 1.1, "e": 1.9, "orig_s": 1.0, "orig_e": 2.0},
                ],
            },
            {"word": "b", "start": 2.3, "end": 3.0, "status": "bad"},
            {"word": "c", "start": 4.2, "end": 5.0, "status": "normal"},
        ]
        ops, cuts = eng.calculate_timeline_structure_with_cuts(
            words, 24.0, {"silence_cut": True, "silence_keep": 0.0, "auto_cut_colors": ["red"]}
        )
        self.assertTrue(all(op["e"] <= 144 for op in ops))
        self.assertTrue(any(c.get("silence_override_id") == "ov2" for c in cuts))
        self.assertFalse(any(c.get("silence_override_id") == "ov1" for c in cuts))

        # S4 unlocked silence neighbor edge trim
        words_s4 = [
            {
                "word": "hello", "start": 0.0, "end": 1.0, "status": "normal",
                "meta_asr_version": 2,
                "meta_audio_duration": 4.0,
                "meta_global_silence": [{"s": 1.0, "e": 2.0}],
            },
            {"word": "oops", "start": 2.25, "end": 3.0, "status": "bad"},
            {"word": "world", "start": 3.0, "end": 4.0, "status": "normal"},
        ]
        _ops_s4, cuts_s4 = eng.calculate_timeline_structure_with_cuts(
            words_s4, 24.0, {"silence_cut": True, "silence_keep": 0.0, "auto_cut_colors": ["red"]}
        )
        red_cut = next(c for c in cuts_s4 if c.get("cut_type") == "red_cut")
        self.assertEqual(red_cut["s"], 48)  # pulled left from 54 (2.25s) to sil.end 48 (2.0s)

        # audio_end_cap_s hard clamp: no op exceeds cap_f or has s >= e
        words_cap = [
            {"word": "w1", "start": 0.0, "end": 1.0, "status": "normal", "meta_asr_version": 2, "meta_audio_duration": 10.0},
            {"word": "w2", "start": 2.0, "end": 2.5, "status": "bad"},
            {"word": "w3", "start": 4.0, "end": 4.5, "status": "normal"},
        ]
        ops_cap, _ = eng.calculate_timeline_structure_with_cuts(
            words_cap, 24.0, {"audio_end_cap_s": 2.0}
        )
        cap_f = 48
        self.assertTrue(len(ops_cap) >= 1)
        for op in ops_cap:
            self.assertLess(op["s"], op["e"])
            self.assertLessEqual(op["e"], cap_f)

    def test_audio_end_cap_same_frame_adjacent_chunk_not_aborted(self):
        # P1 #1: 0.00-0.01s bad + 0.01-9.50s normal at 24fps with audio_end_cap_s=8.0
        # must skip the zero-frame chunk via continue instead of returning [].
        eng = _make_audio_engine()
        words = [
            {"word": "tiny", "start": 0.0, "end": 0.01, "status": "bad", "meta_asr_version": 2, "meta_audio_duration": 9.5},
            {"word": "main", "start": 0.01, "end": 9.5, "status": "normal"},
        ]
        ops, _ = eng.calculate_timeline_structure_with_cuts(
            words, 24.0, {"audio_end_cap_s": 8.0}
        )
        self.assertTrue(len(ops) >= 1)
        self.assertEqual((ops[0]["s"], ops[0]["e"], ops[0]["type"]), (0, 192, "normal"))


class TestDRTRoundtrip(unittest.TestCase):
    def test_drt_zip_roundtrip_escaped_name_ieee754_fps_and_packing(self):
        with tempfile.TemporaryDirectory() as tmp:
            drt_path = os.path.join(tmp, "source.drt")
            unpack_dir = os.path.join(tmp, "unpacked")
            out_drt = os.path.join(tmp, "out.drt")

            target_name = "Odcinek A & B <1> żółć"
            target_uuid = "11111111-2222-3333-4444-555555555555"
            other_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            mfr_hex = struct.pack("<d", 24000.0 / 1001.0).hex().upper()

            target_seq_xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<Sm2Sequence DbId="seq-target">
  <VideoTrackVec>
    <Element>
      <Sm2TiTrack DbId="vt1">
        <Items>
          <Element>
            <Sm2TiVideoClip DbId="orig-vc-1">
              <Start>86400</Start>
              <Duration>1000</Duration>
              <In>100</In>
              <MediaFrameRate>{mfr_hex}</MediaFrameRate>
            </Sm2TiVideoClip>
          </Element>
        </Items>
      </Sm2TiTrack>
    </Element>
    <Element>
      <Sm2TiTrack DbId="vt2">
        <Items/>
      </Sm2TiTrack>
    </Element>
  </VideoTrackVec>
  <AudioTrackVec>
    <Element>
      <Sm2TiTrack DbId="at1">
        <Items>
          <Element>
            <Sm2TiAudioClip DbId="orig-ac-1">
              <Start>86400</Start>
              <Duration>1000</Duration>
              <In>100</In>
              <MediaFrameRate>{mfr_hex}</MediaFrameRate>
            </Sm2TiAudioClip>
          </Element>
        </Items>
      </Sm2TiTrack>
    </Element>
    <Element>
      <Sm2TiTrack DbId="at2">
        <Items/>
      </Sm2TiTrack>
    </Element>
  </AudioTrackVec>
</Sm2Sequence>'''

            # Include another larger SeqContainer so fallback by size would pick the wrong file
            other_seq_xml = "<Sm2Sequence DbId='seq-other'>" + (" " * 4000) + "</Sm2Sequence>"
            seqref_hex = ("SeqRef:" + target_uuid).encode("utf-16-be").hex().upper()
            mp_folder_xml = (
                f'<MpFolder><Sm2Timeline><Name>Odcinek A &amp; B &lt;1&gt; żółć</Name>'
                f'<Blob>{seqref_hex}</Blob></Sm2Timeline></MpFolder>'
            )

            with zipfile.ZipFile(drt_path, "w") as z:
                z.writestr("proj/MpFolder.xml", mp_folder_xml)
                z.writestr(f"proj/SeqContainer/{target_uuid}.xml", target_seq_xml)
                z.writestr(f"proj/SeqContainer/{other_uuid}.xml", other_seq_xml)

            tl_dir = assembler.unpack_drt(drt_path, unpack_dir)
            found = assembler.find_seq_container_xml(tl_dir, target_name)
            self.assertTrue(found.endswith(f"{target_uuid}.xml"))

            ops = [
                {"s": 0, "e": 120, "type": "normal"},
                {"s": 120, "e": 240, "type": "silence_cut"},
                {"s": 240, "e": 400, "type": "bad"},
                {"s": 601, "e": 900, "type": "custom_pink"},
            ]
            ok, color_sched = assembler.apply_ops_to_seq_container(
                found, ops, base_offset=86400, fps=23.976, preserve_track_order=False
            )
            self.assertTrue(ok)
            self.assertEqual(color_sched[0], None)
            self.assertEqual(color_sched[120], "Violet")
            self.assertEqual(color_sched[280], "Pink")

            assembler.repack_drt(unpack_dir, out_drt)
            with zipfile.ZipFile(out_drt, "r") as z:
                patched = ET.fromstring(z.read(f"proj/SeqContainer/{target_uuid}.xml"))

            v_tracks = patched.findall("VideoTrackVec/Element")
            a_tracks = patched.findall("AudioTrackVec/Element")
            self.assertEqual(len(v_tracks), 1)
            self.assertEqual(len(a_tracks), 1)

            v_clips = patched.findall(".//Sm2TiVideoClip")
            self.assertEqual(len(v_clips), 3)
            self.assertEqual([int(c.findtext("Start")) for c in v_clips], [86400, 86520, 86680])
            self.assertEqual([int(c.findtext("Duration")) for c in v_clips], [120, 160, 299])
            self.assertEqual([int(c.findtext("In")) for c in v_clips], [100, 340, 701])
            db_ids = [c.get("DbId") for c in v_clips]
            self.assertEqual(len(set(db_ids)), 3)


class TestFCP7XmlPoint17(unittest.TestCase):
    def test_0based_gap_past_tl_start_and_absolute_tc(self):
        rh = _DummyResolveHandler(fps=23.976)
        with tempfile.TemporaryDirectory() as tmp:
            # 0-based XML with leading gap past tl_start_frame=86400 (max_abs_end <= seq_duration)
            v_xml = '''
            <clipitem id="v1">
              <name>Zażółć gęślą jaźń</name>
              <start>90000</start><end>90200</end><in>0</in><out>200</out>
              <file id="f1"><name>a.mov</name><pathurl>file://localhost/tmp/a.mov</pathurl>
                <media><audio><channelcount>2</channelcount></audio></media>
              </file>
            </clipitem>'''
            in_gap = os.path.join(tmp, "gap.xml")
            out_gap = os.path.join(tmp, "gap_out.xml")
            with open(in_gap, "w", encoding="utf-8") as f:
                f.write(_make_minimal_fcp7_xml(video_items_xml=v_xml, seq_duration=100000))
            ok, sched = rh.apply_ops_cuts_to_timeline_xml(
                in_gap, [{"s": 90000, "e": 90100, "type": "custom_pink"}], out_gap, tl_start_frame=86400
            )
            self.assertTrue(ok)
            self.assertEqual(sched[0], "Pink")
            root = ET.parse(out_gap).getroot()
            ci = root.find(".//video/track/clipitem")
            self.assertEqual(int(ci.findtext("start")), 0)
            self.assertEqual(int(ci.findtext("end")), 100)
            self.assertEqual(ci.findtext("name"), "Zażółć gęślą jaźń")

            # Absolute TC XML (min_abs_start == tl_start_frame)
            v_abs = '''
            <clipitem id="v1"><name>abs</name><start>86400</start><end>86600</end><in>0</in><out>200</out>
              <file id="f1"><name>a.mov</name><pathurl>file://localhost/tmp/a.mov</pathurl></file>
            </clipitem>'''
            in_abs = os.path.join(tmp, "abs.xml")
            out_abs = os.path.join(tmp, "abs_out.xml")
            with open(in_abs, "w", encoding="utf-8") as f:
                f.write(_make_minimal_fcp7_xml(video_items_xml=v_abs, seq_duration=200))
            ok2, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_abs, [{"s": 0, "e": 100, "type": "normal"}], out_abs, tl_start_frame=86400
            )
            self.assertTrue(ok2)
            ci2 = ET.parse(out_abs).getroot().find(".//video/track/clipitem")
            self.assertEqual(int(ci2.findtext("start")), 86400)
            self.assertEqual(int(ci2.findtext("end")), 86500)

    def test_transitions_minus_one_retimed_stereo_mono_and_generator(self):
        rh = _DummyResolveHandler(fps=30.0)
        with tempfile.TemporaryDirectory() as tmp:
            v_xml = '''
            <clipitem id="v1"><name>c1</name><start>0</start><end>-1</end><in>10</in><out>120</out>
              <file id="f1"><name>c.mov</name><pathurl>file://localhost/tmp/c.mov</pathurl></file>
            </clipitem>
            <transitionitem><start>90</start><end>110</end><alignment>center</alignment></transitionitem>
            <clipitem id="v2"><name>c2</name><start>-1</start><end>-1</end><in>0</in><out>120</out>
              <file id="f1"/>
            </clipitem>
            <transitionitem><start>190</start><end>210</end><alignment>center</alignment></transitionitem>
            <clipitem id="v3"><name>c3</name><start>-1</start><end>300</end><in>0</in><out>110</out>
              <file id="f1"/>
            </clipitem>
            <clipitem id="v4"><name>retimed</name><start>300</start><end>400</end><in>0</in><out>200</out>
              <file id="f1"/>
            </clipitem>
            <generatoritem id="g1"><name>Title</name><start>400</start><end>450</end><in>0</in><out>50</out></generatoritem>
            '''
            a_xml = '''
            <clipitem id="a1"><name>stereo</name><start>0</start><end>100</end><in>0</in><out>100</out>
              <file id="f2"><name>st.wav</name><pathurl>file://localhost/tmp/st.wav</pathurl>
                <media><audio><channelcount>2</channelcount></audio></media>
              </file>
              <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
            </clipitem>
            <clipitem id="a2"><name>voice-L</name><start>100</start><end>200</end><in>0</in><out>100</out>
              <file id="f3"><name>m.wav</name><pathurl>file://localhost/tmp/m.wav</pathurl>
                <media><audio><channelcount>1</channelcount></audio></media>
              </file>
              <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
            </clipitem>
            '''
            in_p = os.path.join(tmp, "tr.xml")
            out_p = os.path.join(tmp, "tr_out.xml")
            with open(in_p, "w", encoding="utf-8") as f:
                f.write(_make_minimal_fcp7_xml(video_items_xml=v_xml, audio_items_xml=a_xml, seq_duration=450))
            ok, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_p,
                [
                    {"s": 0, "e": 300, "type": "normal"},
                    {"s": 320, "e": 370, "type": "normal"},
                    {"s": 400, "e": 440, "type": "normal"},
                ],
                out_p,
                tl_start_frame=0,
                audio_track_subtypes={1: "stereo"},
            )
            self.assertTrue(ok)
            root = ET.parse(out_p).getroot()
            # Stale transitions stripped
            self.assertEqual(len(root.findall(".//transitionitem")), 0)
            v_items = list(root.find(".//video/track"))
            self.assertEqual(len(v_items), 5)
            # v1: 0..100, in=10, out=110
            self.assertEqual((int(v_items[0].findtext("start")), int(v_items[0].findtext("end"))), (0, 100))
            self.assertEqual((int(v_items[0].findtext("in")), int(v_items[0].findtext("out"))), (10, 110))
            # v2 (both -1): 100..200, in shifted by (100-90)=10 -> in=10, out=110
            self.assertEqual((int(v_items[1].findtext("start")), int(v_items[1].findtext("end"))), (100, 200))
            self.assertEqual((int(v_items[1].findtext("in")), int(v_items[1].findtext("out"))), (10, 110))
            # v3: 200..300, in anchored 110 - 100 = 10, out=110
            self.assertEqual((int(v_items[2].findtext("start")), int(v_items[2].findtext("end"))), (200, 300))
            self.assertEqual((int(v_items[2].findtext("in")), int(v_items[2].findtext("out"))), (10, 110))
            # v4 (2x retimed: src 200 / dur 100 = 2.0): offset 20 -> in 40, seg 50 -> out 140
            self.assertEqual((int(v_items[3].findtext("in")), int(v_items[3].findtext("out"))), (40, 140))
            # generator preserved
            self.assertEqual(v_items[4].tag, "generatoritem")
            # Stereo clip has <sourcetrack> removed; 1ch Mono keeps it
            a_items = list(root.find(".//audio/track"))
            self.assertIsNone(a_items[0].find("sourcetrack"))
            self.assertIsNotNone(a_items[1].find("sourcetrack"))

    def test_non_adjacent_transition_isolation_and_retimed_slowmo_bounds(self):
        # P1 #2: Orphan -1 clip between unrelated transitions must NOT steal non-adjacent transition.
        # P1 #3: Retimed 0.5x slow-mo clips adjacent to <transitionitem> keep non-negative <in>
        # and exact 0.5x speed ratio across cuts.
        rh = _DummyResolveHandler(fps=30.0)
        with tempfile.TemporaryDirectory() as tmp:
            v_iso_xml = '''
            <transitionitem><start>10</start><end>30</end><alignment>center</alignment></transitionitem>
            <clipitem id="v_buf1"><name>buf1</name><start>20</start><end>100</end><in>0</in><out>80</out>
              <file id="f1"><name>c.mov</name><pathurl>file://localhost/tmp/c.mov</pathurl></file>
            </clipitem>
            <clipitem id="v_orphan"><name>orphan</name><start>-1</start><end>200</end><in>10</in><out>60</out>
              <file id="f1"/>
            </clipitem>
            <clipitem id="v_buf2"><name>buf2</name><start>200</start><end>260</end><in>0</in><out>60</out>
              <file id="f1"/>
            </clipitem>
            <transitionitem><start>250</start><end>270</end><alignment>center</alignment></transitionitem>
            '''
            in_iso = os.path.join(tmp, "iso.xml")
            out_iso = os.path.join(tmp, "iso_out.xml")
            with open(in_iso, "w", encoding="utf-8") as f:
                f.write(_make_minimal_fcp7_xml(video_items_xml=v_iso_xml, seq_duration=300))
            ok_iso, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_iso, [{"s": 0, "e": 300, "type": "normal"}], out_iso, tl_start_frame=0
            )
            self.assertTrue(ok_iso)
            iso_items = list(ET.parse(out_iso).getroot().find(".//video/track"))
            orphan = next(el for el in iso_items if el.findtext("name") == "orphan")
            # Falls back to own out - in = 50 -> start=150, end=200 (not transition at 20!)
            self.assertEqual((int(orphan.findtext("start")), int(orphan.findtext("end"))), (150, 200))
            self.assertEqual((int(orphan.findtext("in")), int(orphan.findtext("out"))), (10, 60))

            v_slow_xml = '''
            <clipitem id="s_pre"><name>slow_pre</name><start>0</start><end>-1</end><in>0</in><out>55</out>
              <file id="f1"><name>s.mov</name><pathurl>file://localhost/tmp/s.mov</pathurl></file>
            </clipitem>
            <transitionitem><start>90</start><end>110</end><alignment>center</alignment></transitionitem>
            <clipitem id="s_post"><name>slow_post</name><start>-1</start><end>300</end><in>0</in><out>105</out>
              <file id="f1"/>
            </clipitem>
            '''
            in_slow = os.path.join(tmp, "slow.xml")
            out_slow = os.path.join(tmp, "slow_out.xml")
            with open(in_slow, "w", encoding="utf-8") as f:
                f.write(_make_minimal_fcp7_xml(video_items_xml=v_slow_xml, seq_duration=300))
            ok_slow, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_slow, [{"s": 0, "e": 300, "type": "normal"}], out_slow, tl_start_frame=0
            )
            self.assertTrue(ok_slow)
            slow_items = list(ET.parse(out_slow).getroot().find(".//video/track"))
            s_pre = slow_items[0]
            s_post = slow_items[1]
            # slow_pre: 0..100, in=0, out=50 (0.5x)
            self.assertEqual((int(s_pre.findtext("start")), int(s_pre.findtext("end"))), (0, 100))
            self.assertEqual((int(s_pre.findtext("in")), int(s_pre.findtext("out"))), (0, 50))
            # slow_post: 100..300, in=5, out=105 (strictly >= 0, exact 0.5x)
            self.assertEqual((int(s_post.findtext("start")), int(s_post.findtext("end"))), (100, 300))
            self.assertEqual((int(s_post.findtext("in")), int(s_post.findtext("out"))), (5, 105))

            # Cut inside slow_post (140..240 -> 100 timeline frames -> 50 source frames at 0.5x)
            out_slow_cut = os.path.join(tmp, "slow_cut_out.xml")
            ok_sc, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_slow, [{"s": 140, "e": 240, "type": "normal"}], out_slow_cut, tl_start_frame=0
            )
            self.assertTrue(ok_sc)
            sc_post = list(ET.parse(out_slow_cut).getroot().find(".//video/track"))[0]
            self.assertEqual((int(sc_post.findtext("start")), int(sc_post.findtext("end"))), (0, 100))
            self.assertEqual((int(sc_post.findtext("in")), int(sc_post.findtext("out"))), (25, 75))


class TestReapplyClipColorsParity(unittest.TestCase):
    def test_native_and_pybridge_no_2frame_bleed_and_winning_offset(self):
        # Clips at 86400 (normal), 86402 (Violet), 86411 (1-frame shifted Navy at sched 10)
        c_norm = _FakeClipItem(86400, duration=2)
        c_vio = _FakeClipItem(86402, duration=8)
        c_navy = _FakeClipItem(86411, duration=10)
        tl = _FakeTimeline("Edit 1", start_frame=86400, video_tracks=[[c_norm, c_vio, c_navy]])
        proj = _FakeProject([tl])
        rh = _DummyResolveHandler(fps=23.976, backend="native", project=proj, timeline=tl)
        sched = {0: None, 2: "Violet", 10: "Navy"}
        rh.reapply_clip_colors("Edit 1", sched)
        self.assertEqual(c_norm.GetClipColor(), "")
        self.assertEqual(c_vio.GetClipColor(), "Violet")
        self.assertEqual(c_navy.GetClipColor(), "Navy")

        # Tie prefers tl_start; clear 0-based shift wins when 0-based has more exact hits
        c_b1 = _FakeClipItem(0, duration=2)
        c_b2 = _FakeClipItem(2, duration=8)
        c_b3 = _FakeClipItem(11, duration=10)
        tl_b = _FakeTimeline("Edit 1", start_frame=86400, video_tracks=[[c_b1, c_b2, c_b3]])
        proj_b = _FakeProject([tl_b])
        br = ResolvePythonBridge.__new__(ResolvePythonBridge)
        br.res_app = MagicMock()
        br._get_project = lambda: (proj_b, None)
        br._find_timeline_by_name = lambda p, n: tl_b
        br._delete_uncolored_duplicate_timelines = lambda *a: None
        res, err = br._h_reapply_clip_colors({
            "timeline_name": "Edit 1",
            "color_schedule": [{"start_frame": 2, "color": "violet"}, {"start_frame": 10, "color": "navy"}],
        })
        self.assertIsNone(err)
        self.assertTrue(res["ok"])
        self.assertEqual(c_b1.GetClipColor(), "")
        self.assertEqual(c_b2.GetClipColor(), "Violet")
        self.assertEqual(c_b3.GetClipColor(), "Navy")

    def test_lua_51_contract_and_rpc_parity(self):
        lua_path = os.path.join(REPO_ROOT, "setupfiles", "BadWords Bridge.lua")
        with open(lua_path, "r", encoding="utf-8") as f:
            lua_src = f.read()
        lua_handlers = set(re.findall(r"^handlers\.([A-Za-z0-9_]+)\s*=\s*function", lua_src, re.M))
        py_bridge = ResolvePythonBridge.__new__(ResolvePythonBridge)
        # Extract handler dict keys from source to avoid spawning mailbox threads
        py_src_path = os.path.join(SRC_DIR, "api", "resolve_py_bridge.py")
        with open(py_src_path, "r", encoding="utf-8") as f:
            py_src = f.read()
        m_block = re.search(r"self\._handlers\s*(?::[^=]+)?=\s*\{(.*?)\}", py_src, re.S)
        self.assertIsNotNone(m_block)
        py_handlers = set(re.findall(r'"([A-Za-z0-9_]+)"\s*:', m_block.group(1)))
        self.assertEqual(len(lua_handlers), 29)
        self.assertEqual(lua_handlers, py_handlers)
        # Strict Lua 5.1: no Lua 5.3 bitwise operators outside comments/strings
        self.assertIsNone(re.search(r"\b\d+\s*(?:<<|>>)\s*\d+\b", lua_src))
        self.assertIn("for _, delta in ipairs({0, -1, 1}) do", lua_src)
        self.assertIn("local best_off = candidate_offsets[1]", lua_src)
        self.assertIn("24000.0 / 1001.0", lua_src)


class TestAssembleTimelineOrchestration(unittest.TestCase):
    def test_free_21_1_skips_drt_and_bridge_actual_name_propagated(self):
        with tempfile.TemporaryDirectory() as tmp:
            os_doc = MagicMock()
            os_doc.get_all_prefs.return_value = {"timeline_assembly_method": "drt"}
            os_doc.get_temp_folder.return_value = tmp
            os_doc.get_resolve_exchange_temp_dir.return_value = tmp

            rh = MagicMock()
            rh.backend = "bridge"
            rh.project = None
            rh.resolve = None
            rh.fps = 23.976
            rh.is_connected.return_value = True
            rh.is_free_21_1_or_newer.return_value = True
            rh.get_timeline_tracks.return_value = ([(1, "A1")], [(1, "V1")])
            rh.get_timeline_fps.return_value = 24000.0 / 1001.0
            rh.get_timeline_start_frame.return_value = 86400
            rh.get_next_badwords_edit_index.return_value = ("Odcinek żółć", 1)
            rh.get_audio_track_subtypes.return_value = {1: "stereo"}
            rh.export_timeline_xml.return_value = True
            rh.apply_ops_cuts_to_timeline_xml.return_value = (True, {0: "Violet"})
            rh.import_timeline_xml.return_value = True
            rh._last_imported_timeline_name = "Odcinek żółć BadWords Edit 1 (2)"

            eng = _make_audio_engine(os_doc=os_doc, rh=rh)
            words = [{"word": "hi", "start": 0.0, "end": 1.0, "status": "bad", "meta_asr_version": 2, "meta_audio_duration": 1.0}]
            with patch("assembler.assemble_via_drt") as mock_drt, \
                 patch("osdoc.get_resolve_exchange_temp_dir", return_value=tmp):
                ok, warn, out_name, _ops = eng.assemble_timeline(words, {"original_timeline_name": "Odcinek żółć"})
            self.assertTrue(ok)
            self.assertIsNone(warn)
            mock_drt.assert_not_called()
            rh.get_timeline_fps.assert_called_with("Odcinek żółć")
            rh.get_timeline_start_frame.assert_called_with("Odcinek żółć")
            self.assertEqual(out_name, "Odcinek żółć BadWords Edit 1 (2)")
            rh.reapply_clip_colors.assert_called_with("Odcinek żółć BadWords Edit 1 (2)", {0: "Violet"})
            rh.set_current_timeline.assert_called_with("Odcinek żółć BadWords Edit 1 (2)")
            # Verify ASCII temp XML path was used
            src_xml_arg = rh.export_timeline_xml.call_args[0][1]
            self.assertRegex(os.path.basename(src_xml_arg), r"^[A-Za-z0-9_.-]+$")

    def test_studio_explicit_drt_honored_and_empty_ops_fails_fast(self):
        with tempfile.TemporaryDirectory() as tmp:
            os_doc = MagicMock()
            os_doc.get_all_prefs.return_value = {"timeline_assembly_method": "drt"}
            rh = MagicMock()
            rh.backend = "native"
            rh.project = None
            rh.resolve = None
            rh.fps = 24.0
            rh.is_connected.return_value = True
            rh.is_free_21_1_or_newer.return_value = False
            rh.can_use_drt.return_value = True
            rh.get_timeline_tracks.return_value = ([(1, "A1")], [(1, "V1")])
            rh.get_timeline_fps.return_value = 24.0
            rh.get_next_badwords_edit_index.return_value = ("Show", 1)

            eng = _make_audio_engine(os_doc=os_doc, rh=rh)
            words = [{"word": "hi", "start": 0.0, "end": 1.0, "status": "normal", "meta_asr_version": 2, "meta_audio_duration": 1.0}]
            with patch("assembler.assemble_via_drt", return_value=(True, {0: "Violet"}, "Show BadWords Edit 1")) as mock_drt, \
                 patch("osdoc.get_resolve_exchange_temp_dir", return_value=tmp):
                ok, _w, out_name, _ops = eng.assemble_timeline(words, {"original_timeline_name": "Show", "link_av_clips": True})
            self.assertTrue(ok)
            self.assertEqual(out_name, "Show BadWords Edit 1")
            mock_drt.assert_called_once()

            # Empty clean_ops fails fast without calling export/DRT
            with patch("assembler.assemble_via_drt") as mock_drt2, \
                 patch.object(eng, "calculate_timeline_structure", return_value=[]):
                ok_empty, warn_empty, out_empty, _ = eng.assemble_timeline(words, {"original_timeline_name": "Show"})
            self.assertFalse(ok_empty)
            self.assertEqual(warn_empty, "empty_ops")
            self.assertIsNone(out_empty)
            mock_drt2.assert_not_called()


if __name__ == "__main__":
    unittest.main()
