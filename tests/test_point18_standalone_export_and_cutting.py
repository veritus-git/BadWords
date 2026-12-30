#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Point 18 regression tests: Standalone NLE Export (FCP7 XML / OTIO / FCPXML 1.8 / EDL),
_path_to_fileurl cross-platform encoding, single-source-of-truth cut plan & frame math,
direct FFmpeg cutting (lossless + frame-accurate mixed media), ExportDialog, and 11-lang i18n.
"""

import glob
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

import assembler
import config
from engine import standalone_export
from engine.frame_math import _drop_frame_params, frames_to_timecode, get_exact_fps
import osdoc

from PySide6.QtWidgets import QApplication, QDialog, QWidget
from gui.dialogs.export_dialog import ExportDialog
from gui.dialogs.msgbox import CustomMsgBox

_APP = QApplication.instance() or QApplication(sys.argv)


def _ff_probe_json(ffprobe_bin: str, path: str) -> dict:
    res = subprocess.run(
        [ffprobe_bin, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate,sample_rate,channels,codec_name", "-of", "json", path],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", timeout=10,
    )
    if res.returncode != 0:
        raise AssertionError(f"ffprobe failed for {path}: {res.stderr}")
    return json.loads(res.stdout)


class TestPoint18StandaloneExportAndCutting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifacts_dir = ROOT / "tests" / "artifacts"
        cls.artifacts_dir.mkdir(parents=True, exist_ok=True)
        cls.tmpdir = tempfile.mkdtemp(prefix="bw_p18_test_")
        cls.ffmpeg_bin = osdoc.get_ffmpeg_cmd() or shutil.which("ffmpeg")
        cls.ffprobe_bin = osdoc.get_ffprobe_cmd() or shutil.which("ffprobe")

        cls.clip_av_24 = os.path.join(cls.tmpdir, "cam_a_24fps.mp4")
        cls.clip_silent_30 = os.path.join(cls.tmpdir, "broll_silent_30fps.mp4")
        cls.clip_wav = os.path.join(cls.tmpdir, "voice_mono.wav")
        cls.clip_ogg = os.path.join(cls.tmpdir, "music_stereo.ogg")

        if cls.ffmpeg_bin:
            # Tiny 1.6s 320x240 @ 24fps video+audio
            subprocess.run(
                [
                    cls.ffmpeg_bin, "-nostdin", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=1.6",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1.6:sample_rate=48000",
                    "-shortest", "-c:v", "mpeg4", "-q:v", "5", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "96k", "-ac", "2", cls.clip_av_24,
                ],
                stdin=subprocess.DEVNULL, check=True,
            )
            # Tiny 1.5s 480x270 @ 30fps silent video-only B-roll
            subprocess.run(
                [
                    cls.ffmpeg_bin, "-nostdin", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=green:s=480x270:r=30:d=1.5",
                    "-an", "-c:v", "mpeg4", "-q:v", "5", "-pix_fmt", "yuv420p",
                    cls.clip_silent_30,
                ],
                stdin=subprocess.DEVNULL, check=True,
            )
            # Tiny 1.5s mono 44.1kHz WAV
            subprocess.run(
                [
                    cls.ffmpeg_bin, "-nostdin", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=660:duration=1.5:sample_rate=44100",
                    "-ac", "1", "-c:a", "pcm_s16le", cls.clip_wav,
                ],
                stdin=subprocess.DEVNULL, check=True,
            )
            # Tiny 1.5s stereo OGG (fallback to wav copy check if libvorbis missing)
            ogg_res = subprocess.run(
                [
                    cls.ffmpeg_bin, "-nostdin", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=330:duration=1.5:sample_rate=48000",
                    "-ac", "2", cls.clip_ogg,
                ],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if ogg_res.returncode != 0:
                cls.clip_ogg = ""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)
        config.apply_ui_scaling(mode="manual", pct=100)

    def test_1_reexports_and_cut_plan_ntsc_parity_and_proxy_guard(self):
        expected_symbols = [
            "NLE_INCOMPATIBLE_AUDIO_EXTS",
            "find_nle_incompatible_audio_clips",
            "convert_nle_incompatible_clips_to_wav",
            "assemble_via_seamless_cut",
            "assemble_direct_media",
            "prepare_standalone_clips",
            "build_standalone_cut_plan",
            "_path_to_fileurl",
            "_get_exact_fps",
            "_get_fps_params",
            "_get_fcpxml_fps_params",
            "_format_timecode_edl",
            "parse_ffmpeg_probe_stderr",
            "get_media_start_timecode_info",
            "_MEDIA_TC_CACHE",
            "build_standalone_fcp7_xml",
            "build_standalone_otio",
            "build_standalone_fcpxml",
            "build_standalone_edl",
        ]
        for sym in expected_symbols:
            self.assertTrue(hasattr(assembler, sym), f"Missing re-export assembler.{sym}")
            self.assertIs(getattr(assembler, sym), getattr(standalone_export, sym))

        # Proxy path exclusion invariant: original_path MUST win over preview proxy path
        orig = "/media/masters/camera_raw.mov"
        proxy = "/tmp/.dev_workspace/temp/preview_360p.mp4"
        clips = [{
            "path": proxy,
            "original_path": orig,
            "offset": 0.0,
            "duration": 10.0,
            "has_video": True,
            "audio_channels": 2,
        }]
        ops = [
            {"s": 0, "e": 48, "type": "normal"},
            {"s": 48, "e": 72, "type": "silence_cut"},
            {"s": 72, "e": 120, "type": "normal"},
        ]

        # Exact NTSC rational parity across all 4 exporters
        for raw_fps in (23.976, 23.98, 29.97, 47.952, 59.94, 119.88):
            plan = assembler.build_standalone_cut_plan(clips, ops, raw_fps, resolve_timecode=False)
            self.assertEqual(plan["fps"], get_exact_fps(raw_fps))
            self.assertEqual(plan["clips"][0]["path"], orig)
            self.assertEqual(plan["total_dest_frames"], 96)
            self.assertEqual(len(plan["segments"]), 2)
            self.assertEqual((plan["segments"][0]["ci_start"], plan["segments"][0]["ci_end"]), (0, 48))
            self.assertEqual((plan["segments"][1]["ci_start"], plan["segments"][1]["ci_end"]), (48, 96))

            with tempfile.TemporaryDirectory() as td:
                p_xml = os.path.join(td, "t.xml")
                p_otio = os.path.join(td, "t.otio")
                p_fcpx = os.path.join(td, "t.fcpxml")
                p_edl = os.path.join(td, "t.edl")
                with patch.object(standalone_export, "get_media_start_timecode_info", return_value=(0, "00:00:00:00", 0.0)):
                    self.assertTrue(assembler.build_standalone_fcp7_xml(clips, ops, p_xml, fps=raw_fps)[0])
                    self.assertTrue(assembler.build_standalone_otio(clips, ops, p_otio, fps=raw_fps)[0])
                    self.assertTrue(assembler.build_standalone_fcpxml(clips, ops, p_fcpx, fps=raw_fps)[0])
                    self.assertTrue(assembler.build_standalone_edl(clips, ops, p_edl, fps=raw_fps)[0])

                xml_txt = Path(p_xml).read_text(encoding="utf-8")
                otio_txt = Path(p_otio).read_text(encoding="utf-8")
                fcpx_txt = Path(p_fcpx).read_text(encoding="utf-8")
                for txt in (xml_txt, otio_txt, fcpx_txt):
                    self.assertIn("camera_raw.mov", txt)
                    self.assertNotIn("preview_360p.mp4", txt)

                xroot = ET.fromstring(xml_txt)
                self.assertEqual(xroot.findtext("sequence/duration"), "96")
                self.assertEqual(xroot.findtext("sequence/rate/ntsc"), "TRUE")
                odoc = json.loads(otio_txt)
                v_ch = odoc["tracks"]["children"][0]["children"]
                self.assertEqual([c["source_range"]["duration"]["value"] for c in v_ch], [48.0, 48.0])
                froot = ET.fromstring(fcpx_txt)
                self.assertIn("1001/", froot.find("resources/format").get("frameDuration"))

        # parse_ffmpeg_probe_stderr normalizes fractional FPS
        parsed = assembler.parse_ffmpeg_probe_stderr("Stream #0:0: Video: h264, 1920x1080, 23.98 fps, 23.98 tbr")
        self.assertAlmostEqual(parsed["fps"], 24000.0 / 1001.0, places=6)
        parsed_47 = assembler.parse_ffmpeg_probe_stderr("Stream #0:0: Video: h264, 1280x720, 47.952 fps")
        self.assertAlmostEqual(parsed_47["fps"], 48000.0 / 1001.0, places=6)

    def test_2_path_to_fileurl_cross_platform(self):
        # Windows local drive path
        win_url = assembler._path_to_fileurl(r"C:\Users\Szymon\Klip #1 (test).mp4")
        self.assertEqual(win_url, "file://localhost/C:/Users/Szymon/Klip%20%231%20%28test%29.mp4")

        # Windows UNC path (must NOT emit file://localhost//nas/...)
        unc_url = assembler._path_to_fileurl(r"\\nas\media\użytkownik 1.mov")
        self.assertTrue(unc_url.startswith("file://nas/media/"))
        self.assertNotIn("localhost", unc_url)
        self.assertIn("%201.mov", unc_url)
        self.assertIn("%C5%BC", unc_url)  # UTF-8 'ż'

        # POSIX path with reserved chars and Unicode (Polish + CJK)
        posix_url = assembler._path_to_fileurl("/media/proj/Klip #1?a=b&c=d:测试.mp4")
        self.assertTrue(posix_url.startswith("file://localhost/media/proj/Klip%20%231%3Fa%3Db%26c%3Dd%3A"))
        self.assertIn("%E6%B5%8B%E8%AF%95.mp4", posix_url)

    def test_3_fcp7_xml_mixed_obs_12ch_silent_broll_dims_and_df(self):
        clips = [
            {
                "path": "/media/obs_4ch.mkv",
                "offset": 0.0,
                "duration": 2.0,
                "has_video": True,
                "has_audio": True,
                "audio_channels": 4,
                "width": 1280,
                "height": 720,
            },
            {
                "path": "/media/mono_mic.wav",
                "offset": 2.0,
                "duration": 2.0,
                "has_video": False,
                "has_audio": True,
                "audio_channels": 1,
                "audio_streams": [{"channels": 1, "sample_rate": 44100}],
            },
            {
                "path": "/media/silent_broll.mp4",
                "offset": 4.0,
                "duration": 2.0,
                "has_video": True,
                "has_audio": False,
                "audio_channels": 0,
                "width": 3840,
                "height": 2160,
            },
        ]
        ops = [{"s": 0, "e": 180, "type": "normal"}]

        def _fake_tc(path, fps):
            if path.endswith("obs_4ch.mkv"):
                return (107892, "01:00:00;00", 3600.0)
            return (0, "00:00:00:00", 0.0)

        with tempfile.TemporaryDirectory() as td:
            out_xml = os.path.join(td, "mixed.xml")
            with patch.object(standalone_export, "get_media_start_timecode_info", side_effect=_fake_tc):
                ok, msg = assembler.build_standalone_fcp7_xml(
                    clips, ops, out_xml, fps=29.97, width=1920, height=1080, preserve_audio_tracks=True
                )
            self.assertTrue(ok, msg)
            root = ET.parse(out_xml).getroot()
            self.assertEqual(root.findtext("sequence/media/video/format/samplecharacteristics/width"), "1920")
            self.assertEqual(root.findtext("sequence/media/video/format/samplecharacteristics/height"), "1080")

            a_tracks = root.findall("sequence/media/audio/track")
            self.assertEqual(len(a_tracks), 4)
            # Mono clip MUST appear ONLY on A1, NEVER duplicated onto A2/A3/A4!
            for idx, tr in enumerate(a_tracks, start=1):
                names = [ci.findtext("name") for ci in tr.findall("clipitem")]
                self.assertIn("obs_4ch.mkv", names)
                self.assertNotIn("silent_broll.mp4", names)
                if idx == 1:
                    self.assertIn("mono_mic.wav", names)
                else:
                    self.assertNotIn("mono_mic.wav", names)

            # Check per-file dimensions, sample rate, silent video-only no <audio>, and DF displayformat
            files_by_name = {}
            for fe in root.findall(".//file"):
                nm = fe.findtext("name")
                if nm:
                    files_by_name[nm] = fe
            self.assertEqual(files_by_name["obs_4ch.mkv"].findtext("media/video/samplecharacteristics/width"), "1280")
            self.assertEqual(files_by_name["obs_4ch.mkv"].findtext("timecode/displayformat"), "DF")
            self.assertEqual(files_by_name["mono_mic.wav"].findtext("media/audio/samplecharacteristics/samplerate"), "44100")
            self.assertEqual(files_by_name["silent_broll.mp4"].findtext("media/video/samplecharacteristics/width"), "3840")
            self.assertIsNone(files_by_name["silent_broll.mp4"].find("media/audio"))

            # 12-channel OBS (> 8 tracks cap raised to 32)
            obs12 = [{"path": "/media/obs12.mkv", "offset": 0.0, "duration": 2.0, "has_video": True, "audio_channels": 12}]
            out12 = os.path.join(td, "obs12.xml")
            with patch.object(standalone_export, "get_media_start_timecode_info", return_value=(0, "00:00:00:00", 0.0)):
                ok12, _ = assembler.build_standalone_fcp7_xml(obs12, [{"s": 0, "e": 48}], out12, fps=24.0, preserve_audio_tracks=True)
            self.assertTrue(ok12)
            root12 = ET.parse(out12).getroot()
            self.assertEqual(len(root12.findall("sequence/media/audio/track")), 12)

    def test_4_otio_fallback_and_mocked_library_path_with_silent_broll_gap(self):
        clips = [
            {"path": "/media/a.mp4", "offset": 0.0, "duration": 2.0, "has_video": True, "has_audio": True, "audio_channels": 2},
            {"path": "/media/broll.mp4", "offset": 2.0, "duration": 2.0, "has_video": True, "has_audio": False, "audio_channels": 0},
            {"path": "/media/c.wav", "offset": 4.0, "duration": 2.0, "has_video": False, "has_audio": True, "audio_channels": 2},
        ]
        ops = [{"s": 0, "e": 144, "type": "normal"}]

        with tempfile.TemporaryDirectory() as td:
            # Pure-Python JSON fallback
            out_json = os.path.join(td, "fb.otio")
            with patch.object(standalone_export, "get_media_start_timecode_info", side_effect=lambda p, f: (86400, "01:00:00:00", 3600.0) if p.endswith("c.wav") else (0, "00:00:00:00", 0.0)), \
                 patch.dict(sys.modules, {"opentimelineio": None}):
                ok, msg = assembler.build_standalone_otio(clips, ops, out_json, fps=24.0)
            self.assertTrue(ok, msg)
            doc = json.loads(Path(out_json).read_text(encoding="utf-8"))
            a1 = next(t for t in doc["tracks"]["children"] if t["name"] == "A1")
            schemas = [ch["OTIO_SCHEMA"] for ch in a1["children"]]
            self.assertEqual(schemas, ["Clip.1", "Gap.1", "Clip.1"])
            self.assertEqual(a1["children"][1]["source_range"]["duration"]["value"], 48.0)
            self.assertEqual(a1["children"][2]["source_range"]["start_time"]["value"], 86400.0)
            self.assertEqual(a1["children"][2]["media_reference"]["target_url"], "/media/c.wav")

            # Mocked opentimelineio package path (proves zero NameError on tracks_children!)
            written = {}

            class _FakeObj:
                def __init__(self, **kw):
                    self.__dict__.update(kw)

            class _FakeTrack(list):
                def __init__(self, name="", kind=""):
                    super().__init__()
                    self.name = name
                    self.kind = kind

            class _FakeTL:
                def __init__(self, name="", global_start_time=None):
                    self.name = name
                    self.global_start_time = global_start_time
                    self.tracks = []

            fake_otio = types.ModuleType("opentimelineio")
            fake_otio.opentime = types.SimpleNamespace(RationalTime=lambda v, r: (v, r), TimeRange=lambda start_time, duration: (start_time, duration))
            fake_otio.schema = types.SimpleNamespace(
                Timeline=_FakeTL,
                Track=_FakeTrack,
                TrackKind=types.SimpleNamespace(Video="Video", Audio="Audio"),
                Clip=_FakeObj,
                Gap=_FakeObj,
                ExternalReference=_FakeObj,
            )
            fake_otio.adapters = types.SimpleNamespace(write_to_file=lambda tl, path: written.update({"tl": tl, "path": path}))

            out_lib = os.path.join(td, "lib.otio")
            with patch.object(standalone_export, "get_media_start_timecode_info", return_value=(0, "00:00:00:00", 0.0)), \
                 patch.dict(sys.modules, {"opentimelineio": fake_otio}):
                ok_l, msg_l = assembler.build_standalone_otio(clips, ops, out_lib, fps=24.0)
            self.assertTrue(ok_l, msg_l)
            self.assertEqual(written["path"], out_lib)
            self.assertEqual(len(written["tl"].tracks), 2)

    def test_5_fcpxml_rational_rates_dedup_silent_and_spine_gap(self):
        # Verify ALL NTSC rational rates
        expected_tags = [
            (23.976, "2398", "1001/24000s"),
            (23.98,  "2398", "1001/24000s"),
            (29.97,  "2997", "1001/30000s"),
            (47.952, "4795", "1001/48000s"),
            (59.94,  "5994", "1001/60000s"),
            (119.88, "11988", "1001/120000s"),
        ]
        for fps_in, tag, fd in expected_tags:
            nm, fdur, fn = assembler._get_fcpxml_fps_params(fps_in, 1080)
            self.assertEqual(nm, f"FFVideoFormat1080p{tag}")
            self.assertEqual(fdur, fd)
            self.assertEqual(fn(0), "0s")

        # Duplicate source path deduplication + silent video-only + gap in spine
        clips = [
            {"path": "/media/dup.mp4", "offset": 0.0, "duration": 2.0, "has_video": True, "has_audio": True, "audio_channels": 2, "audio_streams": [{"sample_rate": 44100}]},
            {"path": "/media/dup.mp4", "offset": 2.0, "duration": 2.0, "has_video": True, "has_audio": True, "audio_channels": 2, "audio_streams": [{"sample_rate": 44100}]},
            {"path": "/media/silent.mp4", "offset": 6.0, "duration": 2.0, "has_video": True, "has_audio": False, "audio_channels": 0},
        ]
        ops = [{"s": 0, "e": 192, "type": "normal"}]  # gap at 96..144 (2s)
        with tempfile.TemporaryDirectory() as td:
            out_fcpx = os.path.join(td, "test.fcpxml")
            with patch.object(standalone_export, "get_media_start_timecode_info", return_value=(0, "00:00:00:00", 0.0)):
                ok, msg = assembler.build_standalone_fcpxml(clips, ops, out_fcpx, fps=24.0)
            self.assertTrue(ok, msg)
            root = ET.parse(out_fcpx).getroot()
            self.assertEqual(root.get("version"), "1.8")
            assets = root.findall("resources/asset")
            self.assertEqual(len(assets), 2, "Duplicate source path must emit only 1 <asset>")
            by_name = {a.get("name"): a for a in assets}
            self.assertEqual(by_name["dup.mp4"].get("audioRate"), "44100")
            self.assertEqual(by_name["silent.mp4"].get("hasAudio"), "0")
            self.assertIsNone(by_name["silent.mp4"].get("audioSources"))

            spine_children = list(root.find("library/event/project/sequence/spine"))
            self.assertIn("gap", [el.tag for el in spine_children])
            silent_clips = [el for el in spine_children if el.get("name") == "silent.mp4"]
            self.assertEqual(len(silent_clips), 1)
            self.assertIsNone(silent_clips[0].get("audioRole"))

            seq = root.find("library/event/project/sequence")
            self.assertEqual(seq.get("tcStart"), "0s")
            self.assertEqual(seq.get("tcFormat"), "NDF")

            # Trailing gap when kept_ops extend past the last clip's rel_end (216 > 192 -> 24f tail gap)
            out_fcpx_tail = os.path.join(td, "test_tail.fcpxml")
            ops_tail = [{"s": 0, "e": 216, "type": "normal"}]
            with patch.object(standalone_export, "get_media_start_timecode_info", return_value=(0, "00:00:00:00", 0.0)):
                ok_t, msg_t = assembler.build_standalone_fcpxml(clips, ops_tail, out_fcpx_tail, fps=24.0)
            self.assertTrue(ok_t, msg_t)
            root_t = ET.parse(out_fcpx_tail).getroot()
            spine_t = list(root_t.find("library/event/project/sequence/spine"))
            self.assertEqual(spine_t[-1].tag, "gap")
            self.assertEqual(spine_t[-1].get("offset"), "192/24s")
            self.assertEqual(spine_t[-1].get("duration"), "24/24s")

    def test_6_edl_df_sync_track_codes_and_title_sanitize(self):
        # 29.97 DF crossing minute boundary (frame 1798 -> 00:01:00;00, NOT invalid :00/:01!)
        clips = [
            {"path": "/media/cam.mp4", "offset": 0.0, "duration": 65.0, "has_video": True, "has_audio": False, "audio_channels": 0},
            {"path": "/media/vo.wav", "offset": 65.0, "duration": 5.0, "has_video": False, "has_audio": True, "audio_channels": 1},
        ]
        ops = [{"s": 1790, "e": 1810, "type": "normal"}, {"s": 1950, "e": 2000, "type": "normal"}]
        with tempfile.TemporaryDirectory() as td:
            out_df = os.path.join(td, "df.edl")
            with patch.object(standalone_export, "get_media_start_timecode_info", return_value=(0, "00:00:00;00", 0.0)):
                ok, _ = assembler.build_standalone_edl(clips, ops, out_df, fps=29.97, timeline_name="Line1\r\nLine2")
            self.assertTrue(ok)
            txt = Path(out_df).read_text(encoding="utf-8")
            self.assertIn("TITLE: Line1 Line2\n", txt)
            self.assertIn("FCM: DROP FRAME", txt)
            self.assertIn(" V     C ", txt)
            self.assertIn(";", txt)
            # Every event timecode in DF EDL must use ';'
            for line in txt.splitlines():
                if line.startswith("001") or line.startswith("002"):
                    tcs = [tok for tok in line.split() if len(tok) == 11 and tok[2] == ":"]
                    self.assertEqual(len(tcs), 4, line)
                    for tc in tcs:
                        self.assertEqual(tc[8], ";", f"Expected DF ';' in {tc}")

            # 59.94 DF + mixed audio BL black generator
            clips_mix = [
                {"path": "/media/a.mp4", "offset": 0.0, "duration": 1.0, "has_video": True, "has_audio": True, "audio_channels": 2},
                {"path": "/media/b.wav", "offset": 1.0, "duration": 1.0, "has_video": False, "has_audio": True, "audio_channels": 2},
            ]
            out_59 = os.path.join(td, "df59.edl")
            with patch.object(standalone_export, "get_media_start_timecode_info", return_value=(0, "00:00:00;00", 0.0)):
                self.assertTrue(assembler.build_standalone_edl(clips_mix, [{"s": 0, "e": 120}], out_59, fps=59.94)[0])
            txt59 = Path(out_59).read_text(encoding="utf-8")
            self.assertIn("FCM: DROP FRAME", txt59)
            self.assertIn(" BL       V     C        00:00:00;00 ", txt59)

            # 23.976 / 24 / 25 / 30 NDF
            for ndf_fps in (23.976, 24.0, 25.0, 30.0):
                out_ndf = os.path.join(td, f"ndf_{ndf_fps}.edl")
                with patch.object(standalone_export, "get_media_start_timecode_info", return_value=(0, "00:00:00:00", 0.0)):
                    self.assertTrue(assembler.build_standalone_edl(clips_mix, [{"s": 0, "e": 48}], out_ndf, fps=ndf_fps)[0])
                t = Path(out_ndf).read_text(encoding="utf-8")
                self.assertIn("FCM: NON-DROP FRAME", t)
                self.assertNotIn(";", t)

    def test_7_real_ffmpeg_seamless_and_direct_media_and_cancel(self):
        if not self.ffmpeg_bin or not self.ffprobe_bin:
            self.skipTest("ffmpeg/ffprobe required")

        work = os.path.join(self.tmpdir, "ff_work")
        os.makedirs(work, exist_ok=True)

        # 7A: assemble_via_seamless_cut skips silence_cut ops and leaves zero temp dirs
        out_seamless = os.path.join(work, "seamless.mp4")
        ops_s = [
            {"s": 0, "e": 12, "type": "normal"},
            {"s": 12, "e": 24, "type": "silence_cut"},
            {"s": 24, "e": 36, "type": "normal"},
        ]
        statuses = []
        ok_s, res_s = assembler.assemble_via_seamless_cut(
            self.clip_av_24, ops_s, out_seamless, fps=24.0,
            temp_dir=work, callback_status=statuses.append, ffmpeg_cmd=self.ffmpeg_bin
        )
        self.assertTrue(ok_s, res_s)
        self.assertTrue(os.path.isfile(out_seamless) and os.path.getsize(out_seamless) > 0)
        self.assertTrue(all("Wycinanie" not in s for s in statuses))
        self.assertEqual([d for d in os.listdir(work) if d.startswith("bw_cut_")], [])

        # 7B: assemble_direct_media mixed FPS + mixed resolution + silent B-roll + audio-only WAV
        mixed_clips = [
            {"path": self.clip_av_24, "offset": 0.0, "duration": 1.0, "has_video": True, "has_audio": True, "audio_channels": 2, "fps": 24.0, "width": 320, "height": 240},
            {"path": self.clip_silent_30, "offset": 1.0, "duration": 1.0, "has_video": True, "has_audio": False, "audio_channels": 0, "fps": 30.0, "width": 480, "height": 270},
            {"path": self.clip_wav, "offset": 2.0, "duration": 1.0, "has_video": False, "has_audio": True, "audio_channels": 1},
        ]
        out_direct = os.path.join(work, "direct_mixed.mp4")
        progress_vals = []
        ok_d, res_d = assembler.assemble_direct_media(
            mixed_clips, [{"s": 0, "e": 72, "type": "normal"}], out_direct,
            fps=29.97, width=640, height=360, temp_dir=work,
            callback_progress=progress_vals.append, ffmpeg_cmd=self.ffmpeg_bin,
        )
        self.assertTrue(ok_d, res_d)
        probe = _ff_probe_json(self.ffprobe_bin, out_direct)
        dur = float(probe["format"]["duration"])
        # 72 frames @ 29.97 = ~2.402s
        self.assertAlmostEqual(dur, 72.0 / (30000.0 / 1001.0), delta=0.15)
        v_streams = [s for s in probe["streams"] if s["codec_type"] == "video"]
        a_streams = [s for s in probe["streams"] if s["codec_type"] == "audio"]
        self.assertEqual(len(v_streams), 1)
        self.assertEqual(len(a_streams), 1)
        self.assertEqual((v_streams[0]["width"], v_streams[0]["height"]), (640, 360))
        self.assertEqual(progress_vals[-1], 100)
        self.assertEqual([d for d in os.listdir(work) if d.startswith("bw_cut_")], [])

        # 7C: assemble_direct_media audio-only multi-clip (.ogg + .wav) -> 48kHz 24-bit PCM WAV
        if self.clip_ogg and os.path.isfile(self.clip_ogg):
            a_clips = [
                {"path": self.clip_ogg, "offset": 0.0, "duration": 0.8, "has_video": False, "has_audio": True, "audio_channels": 2},
                {"path": self.clip_wav, "offset": 0.8, "duration": 0.8, "has_video": False, "has_audio": True, "audio_channels": 1},
            ]
            out_wav = os.path.join(work, "direct_audio.wav")
            ok_a, res_a = assembler.assemble_direct_media(
                a_clips, [{"s": 0, "e": 38, "type": "normal"}], out_wav,
                fps=24.0, temp_dir=work, ffmpeg_cmd=self.ffmpeg_bin,
            )
            self.assertTrue(ok_a, res_a)
            ap = _ff_probe_json(self.ffprobe_bin, out_wav)
            self.assertAlmostEqual(float(ap["format"]["duration"]), 38.0 / 24.0, delta=0.15)
            self.assertEqual(ap["streams"][0]["sample_rate"], "48000")
            self.assertEqual(ap["streams"][0]["codec_name"], "pcm_s24le")

        # 7D: Cancellation via cancel_cb cleans up partial output and temp dir
        out_cancel = os.path.join(work, "cancelled.mp4")
        ok_c, msg_c = assembler.assemble_direct_media(
            mixed_clips, [{"s": 0, "e": 72, "type": "normal"}], out_cancel,
            fps=24.0, width=320, height=180, temp_dir=work,
            ffmpeg_cmd=self.ffmpeg_bin, cancel_cb=lambda: True,
        )
        self.assertFalse(ok_c)
        self.assertEqual(msg_c, "Cancelled")
        self.assertFalse(os.path.exists(out_cancel))
        self.assertEqual([d for d in os.listdir(work) if d.startswith("bw_cut_")], [])

    def test_8_export_dialog_ui_i18n_and_png_artifacts(self):
        # 11-locale i18n parity (879 keys, ASCII dashes only, 5 new keys present)
        req_keys = {
            "fmt_direct_video",
            "fmt_direct_audio",
            "hint_fmt_direct_media",
            "msg_export_invalid_dir",
            "msg_export_cancelled",
        }
        i18n_files = sorted(glob.glob(str(SRC / "i18n" / "*.json")))
        self.assertEqual(len(i18n_files), 11)
        with open(SRC / "i18n" / "en.json", encoding="utf-8") as f:
            en_keys = set(json.load(f).keys())
        self.assertTrue(req_keys.issubset(en_keys))
        self.assertGreaterEqual(len(en_keys), 879)
        for fp in i18n_files:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
            self.assertEqual(set(d.keys()), en_keys, fp)
            for k in req_keys:
                self.assertTrue(str(d[k]).strip(), f"Empty {k} in {fp}")
                self.assertNotIn("\u2014", d[k])
                self.assertNotIn("\u2013", d[k])

        prefs = {"gui_lang": "en", "export_format": "direct_media", "export_resolution": "original"}

        class _MemEngine:
            os_doc = osdoc

            def load_preferences(self):
                return dict(prefs)

            def save_preferences(self, d):
                prefs.update(d)

        eng = _MemEngine()
        vid_clips = [{"path": self.clip_av_24, "duration": 1.6, "has_video": True, "has_audio": True, "fps": 23.98, "width": 320, "height": 240, "audio_channels": 2}]
        ops = [{"s": 0, "e": 24, "type": "normal"}]

        # Direct media persistence + 23.98 -> 23.976 normalization + no native tooltip leak
        dlg = ExportDialog(None, eng, vid_clips, ops, words_data=[])
        self.assertEqual(len(dlg.format_items), 5)
        self.assertEqual(dlg.format_items[4][0], "direct_media")
        self.assertEqual(dlg._get_selected_format_id(), "direct_media")
        self.assertEqual(dlg.combo_fps.text(), "23.976")
        self.assertEqual(dlg.info_fmt.toolTip(), "")
        self.assertTrue(getattr(dlg.info_fmt, "custom_tooltip_text", ""))

        # Filename sanitization + invalid folder error (must NOT silently write into ~)
        dlg.txt_seq_name.setText("Episode 1: Intro / Test *?")
        blocker_file = os.path.join(self.tmpdir, "not_a_dir")
        Path(blocker_file).write_text("x", encoding="utf-8")
        dlg.txt_dest_dir.setText(os.path.join(blocker_file, "sub"))
        shown_err = []
        with patch.object(CustomMsgBox, "exec", side_effect=lambda *a, **kw: shown_err.append(True) or 0):
            dlg._on_execute_export()
        self.assertTrue(shown_err, "Invalid output dir must show error popup")

        # Valid folder sanitizes filename and passes display seq_name separately
        dlg.txt_dest_dir.setText(self.tmpdir)
        with patch("gui.dialogs.export_dialog._ExportWorker.start"):
            dlg._on_execute_export()
            self.assertIsNotNone(dlg._export_worker)
            self.assertEqual(os.path.basename(dlg._export_worker.out_path), "Episode 1_ Intro _ Test _.mp4")
            self.assertEqual(dlg._export_worker.seq_name, "Episode 1: Intro / Test *?")
            self.assertFalse(dlg._export_worker.convert_nle)
        dlg._export_worker = None
        dlg.close()

        # PNG 1: English XML dialog at 150% scale (verifies no scrollbar!)
        prefs["gui_lang"] = "en"
        prefs["export_format"] = "fcp7_xml"
        config.apply_ui_scaling(mode="manual", pct=150)
        dlg_en = ExportDialog(None, eng, vid_clips, ops, words_data=[])
        dlg_en.show()
        _APP.processEvents()
        scroll = dlg_en.findChild(QWidget, "ExportScroll")
        self.assertIsNotNone(scroll)
        self.assertFalse(scroll.verticalScrollBar().isVisible())
        png_en = self.artifacts_dir / "p18_export_dialog_xml_en.png"
        self.assertTrue(dlg_en.grab().save(str(png_en)))
        dlg_en.close()

        # PNG 2: Polish Direct Audio Cut with .ogg notice showing dimmed w_nle_conv & combo_res
        config.apply_ui_scaling(mode="manual", pct=100)
        prefs["gui_lang"] = "pl"
        prefs["export_format"] = "direct_media"
        ogg_clip = [{"path": self.clip_ogg or "/tmp/voice.ogg", "duration": 1.5, "has_video": False, "has_audio": True, "audio_channels": 2}]
        dlg_pl = ExportDialog(None, eng, ogg_clip, ops, words_data=[])
        dlg_pl.show()
        _APP.processEvents()
        self.assertFalse(dlg_pl.combo_res.isEnabled())
        self.assertFalse(dlg_pl.w_nle_conv.isEnabled())
        self.assertFalse(dlg_pl.tgl_audio.isEnabled())
        self.assertAlmostEqual(dlg_pl.tgl_audio._opacity, 0.35, places=2)
        self.assertAlmostEqual(dlg_pl.tgl_convert_nle_wav._opacity, 0.35, places=2)
        png_pl = self.artifacts_dir / "p18_export_dialog_direct_pl.png"
        self.assertTrue(dlg_pl.grab().save(str(png_pl)))
        # Switching to fcp7_xml restores both toggle opacities to 1.0
        xml_label = next(fname for fid, fname in dlg_pl.format_items if fid == "fcp7_xml")
        dlg_pl.combo_fmt.setText(xml_label)
        dlg_pl._on_format_changed(xml_label)
        self.assertAlmostEqual(dlg_pl.tgl_audio._opacity, 1.0, places=2)
        self.assertAlmostEqual(dlg_pl.tgl_convert_nle_wav._opacity, 1.0, places=2)
        dlg_pl.close()


if __name__ == "__main__":
    unittest.main()
