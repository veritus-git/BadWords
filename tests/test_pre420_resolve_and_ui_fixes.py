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
            # Stereo WAV, preserve_audio_tracks=False -> canonical FCP7 Stereo Pair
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
            self.assertEqual(len(tracks), 2)
            self.assertEqual(tracks[0].findtext("outputchannelindex"), "1")
            self.assertEqual(tracks[1].findtext("outputchannelindex"), "2")
            ci1 = tracks[0].find("clipitem")
            ci2 = tracks[1].find("clipitem")
            self.assertEqual(ci1.findtext("sourcetrack/trackindex"), "1")
            self.assertEqual(ci2.findtext("sourcetrack/trackindex"), "2")
            links1 = ci1.findall("link")
            self.assertEqual(len(links1), 2)
            self.assertTrue(all(l.findtext("groupindex") == "1" for l in links1))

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
        proj.GetRenderFormats.return_value = {"QuickTime": "mov", "AVI": "avi"}
        proj.GetRenderCodecs.side_effect = lambda fmt: {"DNxHR LB": "DNxHR_LB"} if fmt in ("mov", "QuickTime") else {}
        proj.SetCurrentRenderFormatAndCodec.return_value = True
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
            proj.LoadRenderPreset.assert_called_with("Custom")
            proj.SetCurrentRenderMode.assert_called_with(1)
            proj.SetCurrentRenderFormatAndCodec.assert_called_with("mov", "DNxHR_LB")
            rs_args = proj.SetRenderSettings.call_args_list[0][0][0]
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


if __name__ == "__main__":
    unittest.main()
