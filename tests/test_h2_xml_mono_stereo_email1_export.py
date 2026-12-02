#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Hotfix Session H2:
- HF-04: Clean XML Mono 1ch vs Stereo 2ch separation in File Mode (build_standalone_fcp7_xml)
         and DaVinci Resolve XML Assembly (get_audio_track_subtypes + apply_ops_cuts_to_timeline_xml).
- HF-05: OSDoctor.get_ffprobe_cmd(), ffmpeg -i fallback across all 4 probe sites,
         email1 .m4a + legacy .bws clips_info (duration=0.0) automatic healing, and 0-clip guards.
- HF-18: Full ExportDialog settings persistence in settings.json (Decision D7) across locales.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

import assembler
import config
from api.resolve_handler import ResolveHandler
from config.settings_defaults import DEFAULT_SETTINGS, DEFAULT_USER_DATA
from engine.audio_engine import AudioEngine
from gui.dialogs.export_dialog import ExportDialog
from gui.widgets.file_drop_zone import FileDropZone
from osdoc import OSDoctor


class TestH2XmlMonoStereoEmail1Export(unittest.TestCase):
    def setUp(self):
        self.doc = OSDoctor.__new__(OSDoctor)
        self.doc.is_win = (os.name == "nt")
        self.doc.is_linux = sys.platform.startswith("linux")
        self.doc.is_mac = (sys.platform == "darwin")
        self.doc.is_dev = True
        self.doc.bin_dir = str(SRC / "bin")
        self.doc.install_dir = str(SRC)
        self.doc.repo_root = str(ROOT)
        self.doc.app_data_dir = tempfile.gettempdir()
        self.doc.temp_dir = os.path.join(tempfile.gettempdir(), "bw_test_h2_tmp")
        self.doc._cached_ffmpeg_cmd = None
        self.doc._cached_ffprobe_cmd = None
        self.doc.get_subprocess_kwargs = lambda: {}

    # ── 1. HF-04 File Mode: Preserve=ON vs Preserve=OFF ───────────────────────
    def test_1_hf04_file_mode_mono_vs_stereo_schema_and_links(self):
        ops = [{"s": 0, "e": 48, "type": "normal"}]
        with tempfile.TemporaryDirectory() as td:
            # 1A. Video + 2ch Stereo audio, Preserve=ON, link_av_clips=True, link_all_tracks=True
            mono_av_xml = os.path.join(td, "mono_av.xml")
            clips_av = [{
                "path": os.path.join(td, "interview.mov"),
                "duration": 5.0,
                "offset": 0.0,
                "has_video": True,
                "audio_channels": 2,
                "audio_streams": [{"stream_index": 0, "channels": 2, "sample_rate": 48000}],
            }]
            ok, msg = assembler.build_standalone_fcp7_xml(
                clips_av, ops, mono_av_xml, fps=24.0,
                preserve_audio_tracks=True, link_av_clips=True, link_all_tracks=True,
            )
            self.assertTrue(ok, msg)
            root = ET.parse(mono_av_xml).getroot()

            # Single <audio> descriptor inside <file><media> reflecting physical 2ch source
            file_audio = root.findall(".//file/media/audio")
            self.assertEqual(len(file_audio), 1)
            self.assertEqual(file_audio[0].findtext("channelcount"), "2")

            # Sequence outputs: 2 separate 1-channel Mono groups & tracks
            groups = root.findall(".//sequence/media/audio/outputs/group")
            self.assertEqual(len(groups), 2)
            self.assertEqual([g.findtext("numchannels") for g in groups], ["1", "1"])

            a_tracks = root.findall(".//sequence/media/audio/track")
            self.assertEqual(len(a_tracks), 2)
            for idx, tr in enumerate(a_tracks, start=1):
                self.assertEqual(tr.get("premiereTrackType"), "Mono")
                ci = tr.find("clipitem")
                self.assertEqual(ci.get("premiereChannelType"), "mono")
                self.assertEqual(ci.findtext("sourcetrack/mediatype"), "audio")
                self.assertEqual(ci.findtext("sourcetrack/trackindex"), str(idx))
                # No stereo <groupindex> and NO cross-track audio link A1 <-> A2!
                for lnk in ci.findall("link"):
                    self.assertIsNone(lnk.find("groupindex"))
                    if lnk.findtext("mediatype") == "audio":
                        self.assertEqual(lnk.findtext("linkclipref"), ci.get("id"))

            # 1B. Video + 2ch Stereo audio, Preserve=OFF -> single 2.0 Stereo track (no sourcetrack)
            stereo_av_xml = os.path.join(td, "stereo_av.xml")
            ok_s, msg_s = assembler.build_standalone_fcp7_xml(
                clips_av, ops, stereo_av_xml, fps=24.0,
                preserve_audio_tracks=False, link_av_clips=True, link_all_tracks=False,
            )
            self.assertTrue(ok_s, msg_s)
            sroot = ET.parse(stereo_av_xml).getroot()
            self.assertEqual(sroot.findtext(".//sequence/media/audio/numOutputChannels"), "2")
            self.assertEqual(sroot.findtext(".//sequence/media/audio/outputs/group/numchannels"), "2")
            s_tracks = sroot.findall(".//sequence/media/audio/track")
            self.assertEqual(len(s_tracks), 1)
            self.assertEqual(s_tracks[0].get("premiereTrackType"), "Stereo")
            s_ci = s_tracks[0].find("clipitem")
            self.assertEqual(s_ci.get("premiereChannelType"), "stereo")
            self.assertIsNone(s_ci.find("sourcetrack"))

    # ── 2. HF-04 Resolve XML Assembly + Bridge GetTimelineTracks ──────────────
    def test_2_hf04_resolve_xml_mono_on_20_tracks_and_bridge_subtypes(self):
        rh = ResolveHandler.__new__(ResolveHandler)
        rh.os_doc = MagicMock()
        rh.backend = "bridge"
        rh.bridge_timeline_name = "MixedTL"
        rh.bridge_client = MagicMock()
        rh.bridge_client.call.return_value = {
            "ok": True,
            "audio_tracks": [
                {"index": 1, "name": "Audio 1", "subtype": "Stereo"},
                {"index": 2, "name": "Audio 2", "subtype": "Stereo"},
                {"index": 3, "name": "Audio 3", "subtype": "Mono"},
            ],
            "video_tracks": [{"index": 1, "name": "Video 1"}],
        }

        subtypes = rh.get_audio_track_subtypes("MixedTL")
        rh.bridge_client.call.assert_called_once()
        self.assertEqual(rh.bridge_client.call.call_args[0][0], "GetTimelineTracks")
        self.assertEqual(subtypes, {1: "stereo", 2: "stereo", 3: "mono"})

        # Mixed Resolve timeline matching 04_davinci_original_mono_tracks.png:
        # A1 (2.0): eng.wav (stereo), TESTOWY VOICEOVER.mov (stereo), eng.wav - Audio 1-L (1ch mono)
        # A2 (2.0): eng.wav - Audio 1-R (1ch mono, trackindex=2)
        src_xml = """<?xml version="1.0" encoding="UTF-8"?>
<xmeml version="5">
  <sequence id="seq-mixed">
    <name>MixedTL</name>
    <duration>240</duration>
    <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
    <media>
      <video>
        <track>
          <clipitem id="v-1">
            <name>TESTOWY VOICEOVER.mov</name><duration>60</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>60</start><end>120</end><in>0</in><out>60</out>
            <file id="file-mov">
              <name>TESTOWY VOICEOVER.mov</name>
              <pathurl>file:///tmp/TESTOWY%20VOICEOVER.mov</pathurl>
              <media>
                <video><samplecharacteristics><width>1920</width><height>1080</height></samplecharacteristics></video>
                <audio><channelcount>2</channelcount></audio>
              </media>
            </file>
          </clipitem>
        </track>
      </video>
      <audio>
        <track>
          <clipitem id="a1-stereo">
            <name>eng.wav</name><duration>60</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>0</start><end>60</end><in>0</in><out>60</out>
            <file id="file-eng">
              <name>eng.wav</name>
              <pathurl>file:///tmp/eng.wav</pathurl>
              <media><audio><channelcount>2</channelcount></audio></media>
            </file>
            <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
          </clipitem>
          <clipitem id="a1-mov">
            <name>TESTOWY VOICEOVER.mov</name><duration>60</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>60</start><end>120</end><in>0</in><out>60</out>
            <file id="file-mov"/>
            <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
          </clipitem>
          <clipitem id="a1-mono-l">
            <name>eng.wav - Audio 1-L</name><duration>120</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>120</start><end>240</end><in>0</in><out>120</out>
            <file id="file-eng"/>
            <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
          </clipitem>
        </track>
        <track>
          <clipitem id="a2-mono-r">
            <name>eng.wav - Audio 1-R</name><duration>120</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>120</start><end>240</end><in>0</in><out>120</out>
            <file id="file-eng"/>
            <sourcetrack><mediatype>audio</mediatype><trackindex>2</trackindex></sourcetrack>
          </clipitem>
        </track>
      </audio>
    </media>
  </sequence>
</xmeml>"""
        with tempfile.TemporaryDirectory() as td:
            in_p = os.path.join(td, "mixed_in.xml")
            out_p = os.path.join(td, "mixed_out.xml")
            Path(in_p).write_text(src_xml, encoding="utf-8")

            ops = [{"s": 0, "e": 240, "type": "keep"}]
            ok, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_p, ops, out_p, tl_start_frame=0,
                audio_track_subtypes={1: "stereo", 2: "stereo"},
                link_av_clips=True, link_all_tracks=False,
            )
            self.assertTrue(ok)
            out_root = ET.parse(out_p).getroot()
            a_tracks = out_root.findall(".//media/audio/track")
            self.assertEqual(len(a_tracks), 2)

            a1_cis = a_tracks[0].findall("clipitem")
            a2_cis = a_tracks[1].findall("clipitem")
            self.assertEqual(len(a1_cis), 3)
            self.assertEqual(len(a2_cis), 1)

            # True 2.0 Stereo clips on A1 must have <sourcetrack> stripped (no Left-only collapse)
            self.assertIsNone(a1_cis[0].find("sourcetrack"))  # eng.wav
            self.assertIsNone(a1_cis[1].find("sourcetrack"))  # TESTOWY VOICEOVER.mov

            # 1-channel Mono split clips on 2.0 tracks MUST preserve their <sourcetrack> & have no groupindex=1
            self.assertEqual(a1_cis[2].findtext("sourcetrack/trackindex"), "1")
            self.assertEqual(a2_cis[0].findtext("sourcetrack/trackindex"), "2")
            self.assertEqual(len(a1_cis[2].findall("link")), 0)
            self.assertEqual(len(a2_cis[0].findall("link")), 0)

            # Also verify generic unlinked A1(trackindex=1) + A2(trackindex=2) without '-L'/'-R' names
            # and without subtypes/groupindex are NOT falsely coupled into a stereo pair by Rule 3
            generic_xml = src_xml.replace("eng.wav - Audio 1-L", "eng.wav").replace("eng.wav - Audio 1-R", "eng.wav")
            in_gen = os.path.join(td, "gen_in.xml")
            out_gen = os.path.join(td, "gen_out.xml")
            Path(in_gen).write_text(generic_xml, encoding="utf-8")
            ok_g, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_gen, ops, out_gen, tl_start_frame=0,
                audio_track_subtypes=None,
                link_av_clips=True, link_all_tracks=False,
            )
            self.assertTrue(ok_g)
            gen_root = ET.parse(out_gen).getroot()
            gen_a1 = gen_root.findall(".//media/audio/track")[0].findall("clipitem")
            gen_a2 = gen_root.findall(".//media/audio/track")[1].findall("clipitem")
            self.assertEqual(gen_a1[2].findtext("sourcetrack/trackindex"), "1")
            self.assertEqual(gen_a2[0].findtext("sourcetrack/trackindex"), "2")
            self.assertEqual(len(gen_a1[2].findall("link")), 0)
            self.assertEqual(len(gen_a2[0].findall("link")), 0)

    # ── 3. HF-05 email1 simulation: missing ffprobe + .m4a + legacy .bws + 0-clip guard
    def test_3_hf05_email1_no_ffprobe_m4a_bws_healing_and_all_4_formats(self):
        ffmpeg_bin = self.doc.get_ffmpeg_cmd() or shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg binary required for .m4a roundtrip test")

        # 3A. OSDoctor.get_ffprobe_cmd() returns None when neither bin/ffprobe nor PATH ffprobe exists
        with tempfile.TemporaryDirectory() as empty_bin:
            doc_no_probe = OSDoctor.__new__(OSDoctor)
            doc_no_probe.is_win = self.doc.is_win
            doc_no_probe.is_linux = self.doc.is_linux
            doc_no_probe.is_mac = self.doc.is_mac
            doc_no_probe.bin_dir = empty_bin
            doc_no_probe._cached_ffprobe_cmd = None
            doc_no_probe._cached_ffmpeg_cmd = ffmpeg_bin
            with patch("osdoc.shutil.which", return_value=None), \
                 patch("osdoc.os.path.exists", side_effect=lambda p: p == ffmpeg_bin):
                self.assertIsNone(doc_no_probe.get_ffprobe_cmd())

        with tempfile.TemporaryDirectory() as td:
            m4a_path = os.path.join(td, "voice_email1.m4a")
            subprocess.run(
                [ffmpeg_bin, "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3.2",
                 "-ac", "2", "-ar", "48000", "-c:a", "aac", m4a_path],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
            )
            self.assertTrue(os.path.isfile(m4a_path))

            eng = AudioEngine.__new__(AudioEngine)
            eng.os_doc = self.doc
            eng.ffmpeg_cmd = ffmpeg_bin

            # Simulate zero ffprobe anywhere on the user's machine (Win11 Hervans install)
            with patch.object(self.doc, "get_ffprobe_cmd", return_value=None), \
                 patch("osdoc.get_ffprobe_cmd", return_value=None), \
                 patch("osdoc.get_ffmpeg_cmd", return_value=ffmpeg_bin):
                probed = eng.probe_media_files([m4a_path])
                self.assertEqual(len(probed), 1)
                self.assertGreater(probed[0]["duration"], 2.8)
                self.assertEqual(probed[0]["audio_channels"], 2)
                self.assertFalse(probed[0]["has_video"])

                fps_val = eng._get_file_fps(m4a_path)
                self.assertEqual(fps_val, 24.0)

                tc_res = assembler.get_media_start_timecode_info(m4a_path, 60.0)
                self.assertEqual(len(tc_res), 3)

                dz_dur = FileDropZone._probe_duration_sec.__get__(
                    MagicMock(_durations_sec_cache={}), FileDropZone
                )(m4a_path)
                self.assertGreater(dz_dur, 2.8)

                # Simulate loading Hervans's legacy .bws where clips_info[0]["duration"] == 0.0
                bws_path = os.path.join(td, "email1_legacy.bws")
                legacy_project = {
                    "version": "4.1.2",
                    "transcription_source": {
                        "source_type": "file",
                        "source_files": [m4a_path],
                    },
                    "words_data": [
                        {
                            "text": "hello",
                            "start": 0.2,
                            "end": 1.0,
                            "algo_status": "keep",
                            "meta_audio_duration": 3.2,
                            "clips_info": [{
                                "index": 0,
                                "path": m4a_path,
                                "duration": 0.0,
                                "offset": 0.0,
                                "has_video": False,
                                "fps": 24.0,
                                "width": 1920,
                                "height": 1080,
                                "audio_channels": 2,
                                "audio_streams": [],
                            }],
                        },
                        {"text": "world", "start": 1.2, "end": 2.9, "algo_status": "keep"},
                    ],
                }
                with zipfile.ZipFile(bws_path, "w") as zf:
                    zf.writestr("project.json", json.dumps(legacy_project))

                eng.load_preferences = lambda: {"audio_duration_s": 3.2}
                eng._reconstruct_segments = lambda w: [w]
                loaded_state, _, _ = eng.load_bws(bws_path)
                healed = eng.heal_clips_info(
                    loaded_state["words_data"][0]["clips_info"],
                    words_data=loaded_state["words_data"],
                    source_files=[m4a_path],
                    prefs={"audio_duration_s": 3.2},
                )
                self.assertGreater(healed[0]["duration"], 2.8)

                # Also verify fallback healing when the .m4a was moved/deleted on disk
                moved_clips = [{
                    "index": 0,
                    "path": os.path.join(td, "moved_away.m4a"),
                    "duration": 0.0,
                    "offset": 0.0,
                    "has_video": False,
                    "fps": 60.0,
                    "audio_channels": 2,
                }]
                healed_moved = eng.heal_clips_info(
                    moved_clips,
                    words_data=loaded_state["words_data"],
                    prefs={"audio_duration_s": 0.0},
                )
                self.assertAlmostEqual(healed_moved[0]["duration"], 3.2, places=2)

            # All 4 export formats must emit real clips (never empty 1-2 KB files!)
            ops = [{"s": 12, "e": 60, "type": "keep"}, {"s": 72, "e": 144, "type": "keep"}]
            out_xml = os.path.join(td, "out.xml")
            out_otio = os.path.join(td, "out.otio")
            out_fcpxml = os.path.join(td, "out.fcpxml")
            out_edl = os.path.join(td, "out.edl")

            ok1, _ = assembler.build_standalone_fcp7_xml(healed, ops, out_xml, fps=60.0, preserve_audio_tracks=True)
            ok2, _ = assembler.build_standalone_otio(healed, ops, out_otio, fps=60.0)
            ok3, _ = assembler.build_standalone_fcpxml(healed, ops, out_fcpxml, fps=60.0)
            ok4, _ = assembler.build_standalone_edl(healed, ops, out_edl, fps=60.0)

            self.assertTrue(all((ok1, ok2, ok3, ok4)))
            self.assertGreaterEqual(len(ET.parse(out_xml).findall(".//media/audio/track/clipitem")), 2)
            self.assertIn("voice_email1.m4a", Path(out_otio).read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(ET.parse(out_fcpxml).findall(".//spine/asset-clip")), 2)
            self.assertIn("FROM CLIP NAME: voice_email1.m4a", Path(out_edl).read_text(encoding="utf-8"))

            # 3B. Zero-clip guard: when kept_ops start past dur=0.0 (1 frame), all 4 return (False, ...)
            broken_clips = [{"path": m4a_path, "duration": 0.0, "offset": 0.0, "has_video": False, "audio_channels": 2}]
            late_ops = [{"s": 100, "e": 180, "type": "keep"}]
            for fn, p in (
                (assembler.build_standalone_fcp7_xml, os.path.join(td, "empty.xml")),
                (assembler.build_standalone_otio, os.path.join(td, "empty.otio")),
                (assembler.build_standalone_fcpxml, os.path.join(td, "empty.fcpxml")),
                (assembler.build_standalone_edl, os.path.join(td, "empty.edl")),
            ):
                ok_e, err_e = fn(broken_clips, late_ops, p, fps=60.0)
                self.assertFalse(ok_e)
                self.assertTrue(err_e)
                self.assertFalse(os.path.exists(p))

    # ── 4. HF-18 ExportDialog persistence roundtrip (Decision D7) ──────────────
    def test_4_hf18_export_dialog_persistence_roundtrip_and_reset(self):
        expected_keys = {
            "export_format",
            "export_fps",
            "export_resolution",
            "export_preserve_audio",
            "export_convert_nle_wav",
            "export_dest_dir",
        }
        self.assertTrue(expected_keys.issubset(set(DEFAULT_SETTINGS.keys())))
        self.assertTrue(expected_keys.isdisjoint(set(DEFAULT_USER_DATA.keys())))

        with tempfile.TemporaryDirectory() as td:
            dest_dir = os.path.join(td, "exports")
            os.makedirs(dest_dir, exist_ok=True)
            ogg_path = os.path.join(td, "voice.ogg")
            Path(ogg_path).write_bytes(b"OggS" + b"\x00" * 32)

            prefs_store = dict(DEFAULT_SETTINGS, gui_lang="en")

            class _MemEngine:
                os_doc = self.doc

                def load_preferences(self):
                    return dict(prefs_store)

                def save_preferences(self, d):
                    prefs_store.update(d)

            eng = _MemEngine()
            audio_clips = [{"path": ogg_path, "duration": 10.0, "has_video": False, "audio_channels": 2}]
            ops = [{"s": 0, "e": 48, "type": "normal"}]

            # Open in English, customize every control, export (mocking worker start)
            dlg1 = ExportDialog(None, eng, audio_clips, ops, words_data=[])
            dlg1.tgl_audio.setChecked(False)
            otio_label = next(lbl for fid, lbl in dlg1.format_items if fid == "otio")
            dlg1.combo_fmt.setText(otio_label)
            dlg1._on_format_changed(otio_label)
            dlg1.combo_fps.setText("60")
            vert_label = next(lbl for k, lbl in dlg1.res_items if k == "1080x1920")
            dlg1.combo_res.setText(vert_label)
            dlg1.tgl_convert_nle_wav.setChecked(False)
            dlg1.txt_dest_dir.setText(dest_dir)

            with patch("gui.dialogs.export_dialog._ExportWorker.start"):
                dlg1._on_execute_export()
            dlg1._export_worker = None
            dlg1.close()

            self.assertEqual(prefs_store["export_format"], "otio")
            self.assertEqual(prefs_store["export_fps"], 60.0)
            self.assertEqual(prefs_store["export_resolution"], "1080x1920")
            self.assertFalse(prefs_store["export_preserve_audio"])
            self.assertFalse(prefs_store["export_convert_nle_wav"])
            self.assertEqual(prefs_store["export_dest_dir"], dest_dir)

            # Re-open across all 11 supported locales: neutral resolution tokens must restore!
            all_langs = list(getattr(config, "TRANS", {}).keys()) or ["en", "pl", "de", "zh"]
            self.assertGreaterEqual(len(all_langs), 11)
            for lang in all_langs:
                prefs_store["gui_lang"] = lang
                dlg2 = ExportDialog(None, eng, audio_clips, ops, words_data=[])
                self.assertEqual(dlg2._get_selected_format_id(), "otio", lang)
                self.assertEqual(dlg2.combo_fps.text(), "60", lang)
                self.assertEqual(dlg2._get_selected_resolution_key(), "1080x1920", lang)
                self.assertFalse(dlg2._audio_pref, lang)
                self.assertFalse(dlg2.tgl_convert_nle_wav.isChecked(), lang)
                self.assertEqual(dlg2.txt_dest_dir.text(), dest_dir, lang)
                # Switching back to FCP7 XML restores preserved _audio_pref=False
                xml_label = next(lbl for fid, lbl in dlg2.format_items if fid == "fcp7_xml")
                dlg2.combo_fmt.setText(xml_label)
                dlg2._on_format_changed(xml_label)
                self.assertFalse(dlg2.tgl_audio.isChecked(), lang)
                dlg2.close()

            # Decision D7: video clips keep detected source FPS (30) while restoring saved preset resolution
            vid_path = os.path.join(td, "cam.mp4")
            Path(vid_path).write_bytes(b"\x00" * 32)
            vid_clips = [{
                "path": vid_path, "duration": 10.0, "has_video": True,
                "fps": 30.0, "width": 1920, "height": 1080, "audio_channels": 2,
            }]
            dlg_vid = ExportDialog(None, eng, vid_clips, ops, words_data=[])
            self.assertEqual(dlg_vid.combo_fps.text(), "30")
            self.assertEqual(dlg_vid._get_selected_resolution_key(), "1080x1920")
            dlg_vid.close()

            # Non-existent saved folder safely falls back to source file's directory
            shutil.rmtree(dest_dir)
            dlg_fb = ExportDialog(None, eng, audio_clips, ops, words_data=[])
            self.assertEqual(os.path.abspath(dlg_fb.txt_dest_dir.text()), os.path.abspath(td))
            dlg_fb.close()

            # Reset settings via SettingsDialog._restore_all_defaults() resets all export_* keys
            from gui.dialogs.settings_dialog import SettingsDialog
            from gui.dialogs.msgbox import CustomMsgBox
            from PySide6.QtWidgets import QDialog
            eng.resolve_handler = None
            sdlg = SettingsDialog(eng, parent=None)
            with patch.object(CustomMsgBox, "exec", return_value=QDialog.Accepted), \
                 patch.object(CustomMsgBox, "is_checkbox_checked", return_value=False):
                sdlg._restore_all_defaults()
            sdlg.close()
            for k in expected_keys:
                self.assertEqual(prefs_store[k], DEFAULT_SETTINGS[k])


if __name__ == "__main__":
    unittest.main()
