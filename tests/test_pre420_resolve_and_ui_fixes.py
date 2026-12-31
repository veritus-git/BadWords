#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression & visual verification tests for the 6 pre-4.2.0 Resolve & UI fixes:
1. Home/End waveform timeline jump accepts sync_resolve without TypeError.
2. Settings -> Editor & Canvas (Advanced) dims Line Chunking & Timestamps on Continuous Flow.
3. DaVinci Resolve DRT vs XML selector honors DRT even when link_av_clips=True.
4. Audio-only stereo WAV preserves Stereo (L+R + groupindex) in both Resolve XML & Standalone FCP7 XML.
5. Bridge dynamic mailbox re-discovery + non-blocking Start/Poll/Cancel proxy render (zero deadlock).
6. Resolve 360p proxy Linux-Free codec fallback + pure-Qt opaque VideoPreviewWidget (zero window hole).
"""

import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QColor
from PySide6.QtWidgets import QApplication


_APP = QApplication.instance() or QApplication([])


class TestPre420ResolveAndUIFixes(unittest.TestCase):
    def setUp(self):
        self.artifacts_dir = ROOT / "tests" / "artifacts"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

    # ── 1. Home / End timeline jump ───────────────────────────────────────────
    def test_1_waveform_home_end_accepts_sync_resolve(self):
        from gui.components.waveform_timeline import WaveformTimelineWidget

        wt = WaveformTimelineWidget()
        wt._duration = 120.0
        wt._playhead_time = 55.0

        emitted = []
        wt.seek_requested.connect(lambda t, sr: emitted.append((t, sr)))

        wt.jump_to_start(sync_resolve=False)
        self.assertAlmostEqual(wt._playhead_time, 0.0)
        self.assertEqual(emitted[-1], (0.0, False))

        wt.jump_to_end(sync_resolve=False)
        self.assertAlmostEqual(wt._playhead_time, 120.0)
        self.assertEqual(emitted[-1], (120.0, False))

        wt.jump_to_start(sync_resolve=True)
        self.assertEqual(emitted[-1], (0.0, True))

        wt.jump_to_end()
        self.assertEqual(emitted[-1], (120.0, False))
        wt.deleteLater()

    # ── 2. Settings Editor & Canvas Continuous Flow dimming + PNG ─────────────
    def test_2_settings_editor_continuous_flow_dims_chunking(self):
        from gui.dialogs.settings_dialog import SettingsDialog
        import config

        mock_engine = MagicMock()
        base_prefs = dict(config.DEFAULT_SETTINGS)
        base_prefs.update({
            "settings_view_mode": "advanced",
            "view_mode": "segmented",
            "gui_lang": "en",
        })
        mock_engine.load_preferences.return_value = dict(base_prefs)
        mock_engine.resolve_handler = None
        mock_engine.os_doc = MagicMock()
        mock_engine.os_doc.get_resolve_edition_info.return_value = {"installed": False}
        mock_engine.os_doc.get_temp_folder.return_value = tempfile.gettempdir()

        dlg = SettingsDialog(mock_engine, parent=None)
        dlg.resize(960, 680)
        dlg.category_list.setCurrentRow(dlg.TAB_EDITOR)
        _APP.processEvents()

        # Verify Segmented Blocks initially active (opacity == 1.0)
        self.assertAlmostEqual(dlg._curr_chunking_op, 1.0, places=2)
        self.assertFalse(dlg.spin_chunk_max._blocked)
        self.assertFalse(dlg.tgl_timestamp_precise._blocked)
        self.assertFalse(dlg._row_chunk_max._ctrl_container.testAttribute(Qt.WA_TransparentForMouseEvents))

        page_ed = dlg.stack.widget(dlg.TAB_EDITOR)
        page_ed.grab().save(str(self.artifacts_dir / "settings_editor_segmented_enabled.png"))

        # Switch to Continuous Flow -> all 4 chunking/timestamp rows smoothly dim to 0.35 & block clicks
        dlg.combo_view.setValue(dlg.txt("opt_continuous_flow"))
        dlg._update_chunking_availability(False, animated=False)
        _APP.processEvents()

        self.assertAlmostEqual(dlg._curr_chunking_op, 0.35, places=2)
        self.assertTrue(dlg.spin_chunk_max._blocked)
        self.assertTrue(dlg.spin_chunk_look._blocked)
        self.assertTrue(dlg.spin_chunk_min._blocked)
        self.assertTrue(dlg.tgl_timestamp_precise._blocked)
        self.assertTrue(dlg._row_chunk_max._ctrl_container.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(dlg._row_timestamp_precise._ctrl_container.testAttribute(Qt.WA_TransparentForMouseEvents))

        page_ed.grab().save(str(self.artifacts_dir / "settings_editor_continuous_dimmed.png"))
        dlg.hide()
        dlg.deleteLater()

    # ── 3. DRT vs XML selector honors DRT even with link_av_clips=True ────────
    def test_3_drt_selector_not_overridden_by_default_link_av_clips(self):
        from engine.audio_engine import AudioEngine
        import assembler

        eng = AudioEngine.__new__(AudioEngine)
        eng.os_doc = MagicMock()
        eng.os_doc.get_temp_folder.return_value = tempfile.gettempdir()
        eng.os_doc.get_all_prefs.return_value = {
            "force_xml_assembly": False,
            "timeline_assembly_method": "drt",
            "link_av_clips": True,        # default True - must NOT override DRT!
            "link_all_cut_tracks": False,
            "xml_preserve_track_order": False,
        }
        eng.resolve_handler = MagicMock()
        eng.resolve_handler.backend = "bridge"
        eng.resolve_handler.fps = 24.0
        eng.resolve_handler.is_connected.return_value = True
        eng.resolve_handler.is_free_21_1_or_newer.return_value = False
        eng.resolve_handler.can_use_drt.return_value = True
        eng.resolve_handler.get_current_timeline_name.return_value = "Timeline 1"
        eng.resolve_handler.get_next_assembled_name.return_value = "Timeline 1 - BadWords 1"
        eng.resolve_handler.get_all_timelines.return_value = ["Timeline 1"]
        eng.resolve_handler.get_timeline_tracks.return_value = ([1], [1])
        eng.resolve_handler.get_next_badwords_edit_index.return_value = ("Timeline 1", 1)
        eng.resolve_handler.reapply_clip_colors.return_value = None
        eng.txt = lambda k, *a, **kw: k
        eng.calculate_timeline_structure = MagicMock(return_value=[{"s": 0, "e": 48, "type": "keep"}])

        with patch.object(assembler, "assemble_via_drt", return_value=(True, {}, "Timeline 1 - BadWords 1")) as mock_drt:
            res = eng.assemble_timeline(
                words_data=[{"text": "hello", "start": 0.0, "end": 2.0, "algo_status": "keep"}],
                settings={
                    "link_av_clips": True,
                    "link_all_cut_tracks": False,
                    "source_snapshot": {"source_type": "resolve", "timeline_name": "Timeline 1", "track_indices": [1]},
                },
            )
            ok = res[0] if isinstance(res, tuple) else bool(res)
            self.assertTrue(ok, res)
            mock_drt.assert_called_once()
            eng.resolve_handler.export_timeline_xml.assert_not_called()

    # ── 4A. Resolve XML Assembly preserves Stereo WAV pair & logical track filter
    def test_4a_resolve_xml_assembly_preserves_stereo_wav(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.os_doc = MagicMock()

        src_xml = """<?xml version="1.0" encoding="UTF-8"?>
<xmeml version="5">
  <sequence id="seq-1">
    <name>WAV Stereo TL</name>
    <duration>240</duration>
    <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
    <media>
      <video><track/></video>
      <audio>
        <numOutputChannels>2</numOutputChannels>
        <track>
          <clipitem id="clipitem-a1">
            <name>voice.wav</name>
            <duration>240</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>0</start><end>240</end><in>0</in><out>240</out>
            <file id="file-wav">
              <name>voice.wav</name>
              <pathurl>file://localhost/tmp/voice.wav</pathurl>
              <media><audio><channelcount>2</channelcount></audio></media>
            </file>
            <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
            <link><linkclipref>clipitem-a1</linkclipref><mediatype>audio</mediatype><trackindex>1</trackindex><clipindex>1</clipindex><groupindex>1</groupindex></link>
            <link><linkclipref>clipitem-a2</linkclipref><mediatype>audio</mediatype><trackindex>2</trackindex><clipindex>1</clipindex><groupindex>1</groupindex></link>
          </clipitem>
          <outputchannelindex>1</outputchannelindex>
        </track>
        <track>
          <clipitem id="clipitem-a2">
            <name>voice.wav</name>
            <duration>240</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>0</start><end>240</end><in>0</in><out>240</out>
            <file id="file-wav"/>
            <sourcetrack><mediatype>audio</mediatype><trackindex>2</trackindex></sourcetrack>
            <link><linkclipref>clipitem-a1</linkclipref><mediatype>audio</mediatype><trackindex>1</trackindex><clipindex>1</clipindex><groupindex>1</groupindex></link>
            <link><linkclipref>clipitem-a2</linkclipref><mediatype>audio</mediatype><trackindex>2</trackindex><clipindex>1</clipindex><groupindex>1</groupindex></link>
          </clipitem>
          <outputchannelindex>2</outputchannelindex>
        </track>
        <track>
          <clipitem id="clipitem-a3-mono">
            <name>room.wav</name>
            <duration>240</duration>
            <rate><timebase>24</timebase><ntsc>FALSE</ntsc></rate>
            <start>0</start><end>240</end><in>0</in><out>240</out>
            <file id="file-mono">
              <name>room.wav</name>
              <pathurl>file://localhost/tmp/room.wav</pathurl>
              <media><audio><channelcount>1</channelcount></audio></media>
            </file>
            <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
          </clipitem>
          <outputchannelindex>1</outputchannelindex>
        </track>
      </audio>
    </media>
  </sequence>
</xmeml>"""

        with tempfile.TemporaryDirectory() as td:
            in_p = os.path.join(td, "in.xml")
            out_p = os.path.join(td, "out.xml")
            with open(in_p, "w", encoding="utf-8") as f:
                f.write(src_xml)

            ops = [{"s": 0, "e": 96, "type": "keep"}, {"s": 120, "e": 240, "type": "keep"}]
            # Select logical track A1 only, with link_av_clips=False -> MUST STILL KEEP STEREO L+R & groupindex=1!
            ok, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_p, ops, out_p,
                audio_only_mode=True,
                tl_start_frame=0,
                audio_track_filter=[1],
                preserve_track_order=False,
                link_av_clips=False,
                link_all_tracks=False,
            )
            self.assertTrue(ok)
            tree = ET.parse(out_p)
            audio_tracks = tree.findall(".//media/audio/track")
            # Logical A1 stereo pair = 2 tracks (L + R); A2 mono was filtered out!
            self.assertEqual(len(audio_tracks), 2)
            t1_cis = audio_tracks[0].findall("clipitem")
            t2_cis = audio_tracks[1].findall("clipitem")
            self.assertEqual(len(t1_cis), 2)
            self.assertEqual(len(t2_cis), 2)
            # Verify channel indices and stereo pair groupindex=1 links preserved
            for ci_l, ci_r in zip(t1_cis, t2_cis):
                self.assertEqual(ci_l.findtext("sourcetrack/trackindex"), "1")
                self.assertEqual(ci_r.findtext("sourcetrack/trackindex"), "2")
                l_links = ci_l.findall("link")
                self.assertEqual(len(l_links), 2)
                self.assertTrue(all(lnk.findtext("groupindex") == "1" for lnk in l_links))
                refs = {lnk.findtext("linkclipref") for lnk in l_links}
                self.assertEqual(refs, {ci_l.get("id"), ci_r.get("id")})

    # ── 4B. Standalone FCP7 XML preserves Stereo WAV vs Mono WAV vs Separated ─
    def test_4b_standalone_fcp7_xml_wav_stereo_and_mono(self):
        import assembler

        ops = [{"s": 0, "e": 48, "type": "keep"}]
        with tempfile.TemporaryDirectory() as td:
            # Stereo WAV, preserve_audio_tracks=False -> single true 2.0 Stereo track (no <sourcetrack> Left-only pin)
            stereo_xml = os.path.join(td, "stereo.xml")
            ok, _ = assembler.build_standalone_fcp7_xml(
                [{"path": "/tmp/test_stereo.wav", "name": "test_stereo.wav", "duration": 5.0,
                  "timeline_offset": 0.0, "has_video": False, "audio_channels": 2}],
                ops, stereo_xml, fps=24.0, preserve_audio_tracks=False,
                link_av_clips=False, link_all_tracks=False,
            )
            self.assertTrue(ok)
            root = ET.parse(stereo_xml).getroot()
            self.assertEqual(root.findtext(".//media/audio/numOutputChannels"), "2")
            self.assertEqual(root.findtext(".//media/audio/outputs/group/numchannels"), "2")
            tracks = root.findall(".//media/audio/track")
            self.assertEqual(len(tracks), 1)
            self.assertEqual(tracks[0].get("premiereTrackType"), "Stereo")
            self.assertEqual(tracks[0].findtext("outputchannelindex"), "1")
            ci1 = tracks[0].find("clipitem")
            self.assertEqual(ci1.get("premiereChannelType"), "stereo")
            self.assertIsNone(ci1.find("sourcetrack"))

            # Mono WAV, preserve_audio_tracks=False -> 1 centered mono track
            mono_xml = os.path.join(td, "mono.xml")
            ok, _ = assembler.build_standalone_fcp7_xml(
                [{"path": "/tmp/test_mono.wav", "name": "test_mono.wav", "duration": 5.0,
                  "timeline_offset": 0.0, "has_video": False, "audio_channels": 1}],
                ops, mono_xml, fps=24.0, preserve_audio_tracks=False,
            )
            self.assertTrue(ok)
            mroot = ET.parse(mono_xml).getroot()
            self.assertEqual(mroot.findtext(".//media/audio/numOutputChannels"), "1")
            self.assertEqual(len(mroot.findall(".//media/audio/track")), 1)
            self.assertEqual(mroot.findtext(".//media/audio/track/clipitem/sourcetrack/trackindex"), "1")

            # Stereo WAV, preserve_audio_tracks=True -> 2 discrete unlinked mono tracks (no groupindex)
            sep_xml = os.path.join(td, "sep.xml")
            ok, _ = assembler.build_standalone_fcp7_xml(
                [{"path": "/tmp/test_stereo.wav", "name": "test_stereo.wav", "duration": 5.0,
                  "timeline_offset": 0.0, "has_video": False, "audio_channels": 2}],
                ops, sep_xml, fps=24.0, preserve_audio_tracks=True,
                link_av_clips=False, link_all_tracks=False,
            )
            self.assertTrue(ok)
            sroot = ET.parse(sep_xml).getroot()
            stracks = sroot.findall(".//media/audio/track")
            self.assertEqual(len(stracks), 2)
            self.assertEqual(len(stracks[0].findall("clipitem/link")), 0)

    # ── 5 & 6A. Bridge dynamic mailbox refresh + non-blocking proxy render + Linux Free codecs
    def test_5_bridge_dynamic_mailbox_and_nonblocking_proxy(self):
        from api.resolve_bridge import ResolveBridgeClient
        from api.resolve_handler import ResolveHandler

        with tempfile.TemporaryDirectory() as td:
            inst = Path(td) / "app" / "src"
            (inst / "bridge").mkdir(parents=True)
            parent_bridge = Path(td) / "app" / "bridge"
            parent_bridge.mkdir(parents=True)

            # Isolate unit test from any real host Resolve / fallback bridge_status.json on the dev machine
            with patch.object(ResolveBridgeClient, "get_fusion_support_dirs", return_value=[]), \
                 patch.object(ResolveBridgeClient, "_get_fallback_mailbox_dir", return_value=inst / "bridge_fallback"), \
                 patch("api.resolve_bridge.discover_sibling_installed_dir", return_value=""):
                client = ResolveBridgeClient(install_dir=inst)
                # Initially picks inst / "bridge" since both exist and no bridge_status.json exists yet
                self.assertEqual(client.mailbox_dir, inst / "bridge")

                # Now simulate BadWords Bridge.lua starting AFTER BadWords and writing bridge_status.json in parent_bridge
                (parent_bridge / "bridge_status.json").write_text('{"status":"online"}', encoding="utf-8")
                refreshed = client.refresh_mailbox_dir()
                self.assertEqual(refreshed, parent_bridge)
                self.assertEqual(client.request_file, parent_bridge / "request.lua")

        # Non-blocking Start/Poll/Cancel proxy over Bridge (no deadlock on cancel!)
        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "bridge"
        calls = []

        def fake_call(func, args=None, timeout_secs=30.0):
            calls.append(func)
            if func == "StartVideoProxyRender":
                return {"ok": True, "job_id": "job-42"}
            if func == "PollVideoProxyRender":
                return {"ok": True, "state": "rendering", "in_progress": True, "progress": 25}
            if func == "CancelVideoProxyRender":
                return {"ok": True}
            return {"ok": False}

        rh.bridge_client = MagicMock()
        rh.bridge_client.call.side_effect = fake_call

        cancel_flag = [False]
        def is_cancelled():
            if len(calls) >= 2:
                cancel_flag[0] = True
            return cancel_flag[0]

        res = rh.render_timeline_video_proxy("TL1", "/tmp", "uid1", is_cancelled_cb=is_cancelled)
        self.assertIsNone(res)
        self.assertIn("StartVideoProxyRender", calls)
        self.assertIn("CancelVideoProxyRender", calls)

        # Native Linux-Free codec selection (QuickTime + DNxHR_LB, NO mp4/H264!)
        rh_nat = ResolveHandler.__new__(ResolveHandler)
        rh_nat.backend = "native"
        rh_nat.resolve = MagicMock()
        rh_nat.timeline = MagicMock()
        rh_nat.timeline.GetName.return_value = "TL1"
        proj = MagicMock()
        proj.GetRenderPresetList.return_value = ["Audio Only", "H.264 Master", "Final Cut Pro XML"]
        proj.GetRenderFormats.return_value = {"QuickTime": "mov", "AVI": "avi"}
        proj.GetRenderCodecs.side_effect = lambda fmt: {"DNxHR LB": "DNxHR_LB"} if fmt in ("mov", "QuickTime") else {}
        proj.SetCurrentRenderFormatAndCodec.return_value = True
        proj.GetCurrentRenderFormatAndCodec.return_value = {"format": "mov", "codec": "DNxHR_LB"}
        proj.AddRenderJob.return_value = "job-99"
        proj.StartRendering.return_value = True
        proj.IsRenderingInProgress.return_value = False
        proj.GetRenderJobStatus.return_value = {"JobStatus": "Complete"}
        rh_nat.project = proj
        rh_nat._resolve_target_timeline = MagicMock(return_value=rh_nat.timeline)

        with tempfile.TemporaryDirectory() as td:
            out_mov = os.path.join(td, "uid_free.mov")
            with open(out_mov, "wb") as f:
                f.write(b"\x00" * 1024)
            got = rh_nat.render_timeline_video_proxy("TL1", td, "uid_free")
            self.assertEqual(got, out_mov)
            proj.LoadRenderPreset.assert_called_with("H.264 Master")
            proj.SetCurrentRenderMode.assert_called_with(1)
            proj.SetCurrentRenderFormatAndCodec.assert_called_with("mov", "DNxHR_LB")
            proj.DeleteAllRenderJobs.assert_not_called()
            proj.DeleteRenderJob.assert_called_with("job-99")
            render_calls = [c[0][0] for c in proj.SetRenderSettings.call_args_list]
            scaled_calls = [c for c in render_calls if "FormatWidth" in c]
            self.assertTrue(scaled_calls)
            rs_args = scaled_calls[-1]
            self.assertEqual(rs_args.get("FormatWidth"), 640)
            self.assertEqual(rs_args.get("FormatHeight"), 360)

    # ── 6B. VideoPreviewWidget pure-Qt opaque paint (zero transparent window hole)
    def test_6_video_preview_opaque_no_native_surface_hole(self):
        from gui.components.video_preview import VideoPreviewWidget, _VideoCanvasWidget

        w = VideoPreviewWidget()
        w.resize(320, 180)
        w.show_placeholder(False)
        _APP.processEvents()

        self.assertIsInstance(w.video_widget, _VideoCanvasWidget)
        self.assertIsNotNone(w.video_sink)
        # Crucial invariant: NEVER a native OS child window (prevents transparent punch-through!)
        self.assertFalse(w.video_widget.testAttribute(Qt.WA_NativeWindow))
        self.assertTrue(w.video_widget.testAttribute(Qt.WA_OpaquePaintEvent))

        # Feed a synthetic 16:9 test frame directly and render to PNG
        frame_img = QImage(320, 180, QImage.Format_RGB32)
        frame_img.fill(QColor("#1c3d2e"))
        w.video_widget._frame_image = frame_img
        w.video_widget.update()
        _APP.processEvents()

        pix = w.grab()
        out_png = self.artifacts_dir / "video_preview_opaque.png"
        pix.save(str(out_png))
        img = pix.toImage()
        # Center pixel must be opaque frame color, corner pixel opaque backdrop (alpha == 255)
        self.assertEqual(img.pixelColor(160, 90).alpha(), 255)
        self.assertEqual(img.pixelColor(8, 8).alpha(), 255)

        # Also test cleared/empty state before first frame arrives -> still 100% opaque #0c0c0c!
        w.clear_frame()
        _APP.processEvents()
        pix_empty = w.grab()
        self.assertEqual(pix_empty.toImage().pixelColor(160, 90).alpha(), 255)
        w.deleteLater()

    # ── 7. Single-track Resolve Stereo XML + APVYUV422_10 cross-format fallback ─
    def test_7_resolve_single_track_stereo_and_apv_codec_fallback(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.os_doc = MagicMock()

        src_xml = """<?xml version="1.0" encoding="UTF-8"?>
<xmeml version="5">
  <sequence id="seq-1">
    <name>Complex TL</name>
    <duration>240</duration>
    <rate><timebase>60</timebase><ntsc>FALSE</ntsc></rate>
    <media>
      <video>
        <track>
          <clipitem id="vid-1">
            <name>clip.mov</name><duration>120</duration>
            <rate><timebase>60</timebase><ntsc>FALSE</ntsc></rate>
            <start>120</start><end>240</end><in>0</in><out>120</out>
            <file id="file-mov">
              <name>clip.mov</name>
              <pathurl>file:///tmp/clip.mov</pathurl>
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
          <clipitem id="aud-wav">
            <name>eng.wav</name><duration>120</duration>
            <rate><timebase>60</timebase><ntsc>FALSE</ntsc></rate>
            <start>0</start><end>120</end><in>0</in><out>120</out>
            <file id="file-wav">
              <name>eng.wav</name>
              <pathurl>file:///tmp/eng.wav</pathurl>
              <media><audio><channelcount>2</channelcount></audio></media>
            </file>
            <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
          </clipitem>
          <clipitem id="aud-mov">
            <name>clip.mov</name><duration>120</duration>
            <rate><timebase>60</timebase><ntsc>FALSE</ntsc></rate>
            <start>120</start><end>240</end><in>0</in><out>120</out>
            <file id="file-mov"/>
            <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
          </clipitem>
        </track>
      </audio>
    </media>
  </sequence>
</xmeml>"""
        with tempfile.TemporaryDirectory() as td:
            in_p = os.path.join(td, "in.xml")
            out_stereo = os.path.join(td, "out_stereo.xml")
            out_mono = os.path.join(td, "out_mono.xml")
            with open(in_p, "w", encoding="utf-8") as f:
                f.write(src_xml)

            ops = [{"s": 0, "e": 240, "type": "keep"}]
            ok_s, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_p, ops, out_stereo, tl_start_frame=0, audio_track_subtypes={1: "stereo"}
            )
            self.assertTrue(ok_s)
            root_s = ET.parse(out_stereo).getroot()
            for ci in root_s.findall(".//media/audio/track/clipitem"):
                self.assertIsNone(ci.find("sourcetrack"), "Stereo Resolve track must strip Left-only sourcetrack pin")

            ok_m, _ = rh.apply_ops_cuts_to_timeline_xml(
                in_p, ops, out_mono, tl_start_frame=0, audio_track_subtypes={1: "mono"}
            )
            self.assertTrue(ok_m)
            root_m = ET.parse(out_mono).getroot()
            for ci in root_m.findall(".//media/audio/track/clipitem"):
                self.assertEqual(ci.findtext("sourcetrack/trackindex"), "1")

        # Cross-format codec selection skips mp4 APVYUV422_10 and falls through to QuickTime DNxHR_LB
        rh_nat = ResolveHandler.__new__(ResolveHandler)
        rh_nat.backend = "native"
        rh_nat.resolve = MagicMock()
        rh_nat.timeline = MagicMock()
        rh_nat.timeline.GetName.return_value = "TL1"
        proj = MagicMock()
        proj.GetRenderFormats.return_value = {"MP4": "mp4", "QuickTime": "mov"}
        proj.GetRenderCodecs.side_effect = lambda fmt: (
            {"APV 422 10-bit": "APVYUV422_10"} if fmt in ("mp4", "MP4")
            else {"DNxHR LB": "DNxHR_LB"}
        )
        chosen_fmt = [None]
        def fake_set_fmt(fmt, cid):
            chosen_fmt[0] = (fmt, cid)
            return True
        proj.SetCurrentRenderFormatAndCodec.side_effect = fake_set_fmt
        proj.AddRenderJob.return_value = "job-ok"
        proj.StartRendering.side_effect = lambda *args: chosen_fmt[0] == ("mov", "DNxHR_LB")
        proj.IsRenderingInProgress.return_value = False
        proj.GetRenderJobStatus.return_value = {"JobStatus": "Complete"}
        rh_nat.project = proj
        rh_nat._resolve_target_timeline = MagicMock(return_value=rh_nat.timeline)

        with tempfile.TemporaryDirectory() as td:
            out_mov = os.path.join(td, "uid_apv.mov")
            with open(out_mov, "wb") as f:
                f.write(b"\x00" * 512)
            got = rh_nat.render_timeline_video_proxy("TL1", td, "uid_apv")
            self.assertEqual(got, out_mov)
            self.assertEqual(chosen_fmt[0], ("mov", "DNxHR_LB"))

    # ── 8. Strict File Mode isolation & explicit timeline lookup ─────────────
    def test_8_file_mode_isolation_and_strict_timeline_lookup(self):
        from api.resolve_handler import ResolveHandler
        from gui.components.audio_preview import AudioPreviewWidget

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.project = MagicMock()
        cur_tl = MagicMock()
        cur_tl.GetName.return_value = "complex"
        rh.project.GetCurrentTimeline.return_value = cur_tl
        rh.project.GetTimelineCount.return_value = 1
        rh.project.GetTimelineByIndex.return_value = cur_tl

        # Requesting a non-existent timeline name must return None, never fall back onto 'complex'
        self.assertIsNone(rh._resolve_target_timeline("eng.wav"))
        self.assertIs(rh._resolve_target_timeline(None), cur_tl)
        self.assertIs(rh._resolve_target_timeline("complex"), cur_tl)

        # File Mode AudioPreviewPanel must NEVER query ResolveBridge/handler or pick stray temp mp4 files
        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "sample.wav")
            stray_mp4 = os.path.join(td, "unrelated_resolve_proxy.mp4")
            with open(wav_p, "wb") as f:
                f.write(b"RIFF" + b"\x00" * 64)
            with open(stray_mp4, "wb") as f:
                f.write(b"\x00" * (2 * 1024 * 1024))

            mock_rh = MagicMock()
            mock_mw = MagicMock()
            mock_mw.resolve_handler = mock_rh
            mock_mw.engine = MagicMock()
            mock_mw.engine.current_proxy_video_path = None
            mock_mw.engine.current_analysis_audio_path = wav_p
            mock_mw._current_clips_layout = []
            mock_mw._transcription_source = {
                "source_type": "file",
                "source_files": [wav_p],
                "timeline_name": "sample.wav",
            }
            mock_mw.text_canvas = MagicMock()
            mock_mw.text_canvas.words_data = [{"start": 0.0, "end": 1.0, "word": "hi", "meta_audio_path": wav_p}]

            panel = AudioPreviewWidget.__new__(AudioPreviewWidget)
            panel.main_window = mock_mw
            panel.lbl_status = MagicMock()
            panel.controls_widget = MagicMock()
            panel.slider_seek = MagicMock()
            panel.content_widget = MagicMock()
            panel.is_collapsed = False
            panel.hide = MagicMock()
            panel.show = MagicMock()
            panel._apply_modularity_state = MagicMock()
            panel.video_preview_widget = MagicMock()
            panel.waveform_timeline = MagicMock()
            panel.player = MagicMock()
            panel.clean_ops = None
            panel.show_video = False
            panel._source_audio_path = None
            panel.original_audio_path = None
            panel._refresh_seek_time_labels = MagicMock()

            panel.check_audio_availability()
            mock_rh.get_timeline_source_files.assert_not_called()
            mock_rh.has_complex_timeline_video.assert_not_called()
            self.assertEqual(panel._source_audio_path, wav_p)
            panel.waveform_timeline.load_from_audio.assert_called_once()

    # ── 9. Standalone FCPXML 1.8, OTIO BWF timecode & .ogg NLE export warning + WAV ─
    def test_9_standalone_fcpxml_otio_and_ogg_export_dialog(self):
        import json
        import assembler
        from gui.dialogs.export_dialog import ExportDialog

        sample_ogg = ROOT / ".dev_workspace" / "asr_samples" / "test_pl.ogg"
        sample_wav = ROOT / ".dev_workspace" / "asr_samples" / "eng.wav"
        ops = [{"s": 0, "e": 60, "type": "keep"}, {"s": 120, "e": 240, "type": "keep"}]

        with tempfile.TemporaryDirectory() as td:
            # FCPXML 1.8 without duplicate <media-rep>
            fcpxml_p = os.path.join(td, "out.fcpxml")
            ok_fcpx, _ = assembler.build_standalone_fcpxml(
                [{"path": "/tmp/voice.wav", "duration": 10.0, "has_video": False, "audio_channels": 2}],
                ops, fcpxml_p, fps=60.0, timeline_name="CleanFCPXML"
            )
            self.assertTrue(ok_fcpx)
            fcp_root = ET.parse(fcpxml_p).getroot()
            self.assertEqual(fcp_root.get("version"), "1.8")
            self.assertEqual(len(fcp_root.findall(".//resources/asset/media-rep")), 0)

            # OTIO with BWF timecode if sample eng.wav exists locally
            if sample_wav.is_file():
                otio_p = os.path.join(td, "out_bwf.otio")
                ok_otio, _ = assembler.build_standalone_otio(
                    [{"path": str(sample_wav), "duration": 20.0, "has_video": False, "audio_channels": 2}],
                    ops, otio_p, fps=60.0, timeline_name="OTIO_BWF"
                )
                self.assertTrue(ok_otio)
                otio_doc = json.loads(Path(otio_p).read_text(encoding="utf-8"))
                clip0 = otio_doc["tracks"]["children"][0]["children"][0]
                self.assertEqual(clip0["source_range"]["start_time"]["value"], 216000.0)
                self.assertEqual(clip0["media_reference"]["available_range"]["start_time"]["value"], 216000.0)

            # Real .ogg conversion + ExportDialog warning banner visual screenshot inspection
            if sample_ogg.is_file():
                ffmpeg_bin = "ffmpeg"
                bundled_ff = ROOT / "src" / "bin" / "ffmpeg"
                if bundled_ff.is_file():
                    ffmpeg_bin = str(bundled_ff)
                conv_ok, conv_clips, conv_err = assembler.convert_nle_incompatible_clips_to_wav(
                    [{"path": str(sample_ogg), "duration": 10.0, "has_video": False, "audio_channels": 2}],
                    td, ffmpeg_bin=ffmpeg_bin, media_folder_name="OggSeq"
                )
                self.assertTrue(conv_ok, f"FFmpeg OGG->WAV failed: {conv_err}")
                self.assertTrue(conv_clips[0]["path"].endswith(".wav"))
                self.assertTrue(os.path.isfile(conv_clips[0]["path"]))

                class _DummyEngine:
                    def load_preferences(self):
                        return {"export_fps": 24.0, "gui_lang": "en"}

                dlg = ExportDialog(
                    parent_gui=None,
                    engine=_DummyEngine(),
                    clips_info=[{"path": str(sample_ogg), "duration": 79.0, "has_video": False, "audio_channels": 2}],
                    ops=ops,
                    words_data=[],
                )
                dlg.show()
                _APP.processEvents()
                self.assertTrue(dlg._has_nle_incompat_audio)
                self.assertTrue(hasattr(dlg, "nle_notice_banner"))
                self.assertTrue(dlg.nle_notice_banner.isVisible())
                self.assertTrue(dlg.tgl_convert_nle_wav.isChecked())
                out_png = self.artifacts_dir / "export_dialog_ogg_warning.png"
                dlg.grab().save(str(out_png))
                self.assertTrue(out_png.is_file() and out_png.stat().st_size > 1000)
                dlg.close()

    # ── 10. Shift+Scroll 180Hz vertical track height perf + Bridge sync self-heal ─
    def test_10_shift_scroll_perf_and_bridge_sync_self_heal(self):
        import time
        import numpy as np
        from gui.components.waveform_timeline import WaveformTimelineWidget, WaveformPeaks
        from api.resolve_bridge import ResolveBridgeClient
        from osdoc import OSDoctor

        # 10A. Shift+Scroll vertical zoom: zero synchronous save_preferences during scroll + <5ms per rebuild
        save_calls = []
        mock_engine = MagicMock()
        mock_engine.load_preferences.return_value = {}
        mock_engine.save_preferences.side_effect = lambda d: save_calls.append(dict(d))
        mock_mw = MagicMock()
        mock_mw.engine = mock_engine
        mock_mw._is_live_transcribing = False
        mock_mw.txt.side_effect = lambda k, d="": d or k

        w = WaveformTimelineWidget(main_window=mock_mw)
        w._clip_name = "eng.wav"
        w.resize(1800, 260)
        n = 48000
        w._peaks = WaveformPeaks(
            peaks_max=np.random.uniform(0.05, 0.9, n).astype(np.float32),
            peaks_min=-np.random.uniform(0.05, 0.9, n).astype(np.float32),
            peaks_rms=np.random.uniform(0.02, 0.5, n).astype(np.float32),
            duration=480.0,
            points_per_second=100.0,
        )
        w._duration = 480.0
        w._rebuild_waveform_pixmap()

        t0 = time.perf_counter()
        for i in range(25):
            w.adjust_track_height(10.0 if (i % 2 == 0) else -6.0)
            w._rebuild_waveform_pixmap()
        avg_ms = (time.perf_counter() - t0) / 25.0 * 1000.0
        self.assertLess(avg_ms, 5.0, f"Shift+Scroll rebuild too slow ({avg_ms:.2f}ms/frame)")
        self.assertEqual(save_calls, [], "Shift+Scroll must debounce save_preferences, never fsync per wheel tick!")
        w._flush_track_height_pref()
        self.assertEqual(len(save_calls), 1)
        self.assertIn("timeline_track_height", save_calls[0])

        w.show()
        _APP.processEvents()
        out_png = self.artifacts_dir / "waveform_vertical_stretch.png"
        w.grab().save(str(out_png))
        self.assertTrue(out_png.is_file() and out_png.stat().st_size > 1000)
        w.deleteLater()

        # 10B. sync_resolve_scripts repairs newer BadWords Bridge.lua if raw placeholder leaked into file
        with tempfile.TemporaryDirectory() as td:
            util_dir = Path(td) / "Utility"
            util_dir.mkdir(parents=True, exist_ok=True)
            lua_dest = util_dir / "BadWords Bridge.lua"
            # Write raw unsubstituted template with a future mtime
            raw_tmpl = (ROOT / "setupfiles" / "BadWords Bridge.lua").read_text(encoding="utf-8")
            self.assertIn("__BADWORDS_INSTALL_DIR__", raw_tmpl)
            lua_dest.write_text(raw_tmpl, encoding="utf-8")

            doc = OSDoctor.__new__(OSDoctor)
            doc.is_dev = False
            doc.is_win = False
            doc.is_linux = True
            doc.is_mac = False
            doc.install_dir = str(Path(td) / "app" / "src")
            Path(doc.install_dir).mkdir(parents=True, exist_ok=True)
            doc.get_resolve_edition_info = MagicMock(return_value={"edition": "Free", "version": "21.0"})
            doc.get_resolve_installation_info = MagicMock(return_value={"installed": True, "edition": "Free", "version": "21.0"})
            doc.get_resolve_script_utility_dirs = MagicMock(return_value=[str(util_dir)])
            doc._find_setupfile = lambda name: str(ROOT / "setupfiles" / name)
            doc.generate_davinci_wrapper_content = lambda: ""

            doc.sync_resolve_scripts(force=False)
            healed = lua_dest.read_text(encoding="utf-8")
            self.assertNotIn("__BADWORDS_INSTALL_DIR__", healed)
            self.assertIn(doc.install_dir.replace("\\", "/"), healed.replace("\\", "/"))

            # 10C. ResolveBridgeClient discovers Fusion/Scripts/Utility/bridge on Linux/Windows too
            util_bridge = util_dir / "bridge"
            util_bridge.mkdir(parents=True, exist_ok=True)
            (util_bridge / "bridge_status.json").write_text('{"status":"online"}', encoding="utf-8")
            with patch.object(
                ResolveBridgeClient,
                "get_fusion_support_dirs",
                return_value=[Path(td)],
            ):
                # Path(td)/Fusion/Scripts/Utility/bridge -> create matching subdir
                fus_bridge = Path(td) / "Fusion" / "Scripts" / "Utility" / "bridge"
                fus_bridge.mkdir(parents=True, exist_ok=True)
                (fus_bridge / "bridge_status.json").write_text('{"status":"online"}', encoding="utf-8")
                client = ResolveBridgeClient(install_dir=Path(td) / "empty_app")
                self.assertEqual(client.mailbox_dir, fus_bridge)


if __name__ == "__main__":
    unittest.main()
