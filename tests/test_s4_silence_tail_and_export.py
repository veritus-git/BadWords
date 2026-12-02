#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Stabilization Session S4:
1. End-of-timeline handling: meta_audio_duration, 999999.0 clamping, WaveformTimelineWidget
   audio_duration_s propagation, audio_end_cap_s respect, and EOF trailing silence snap.
2. Silence-cut neighbor edge trimming: pulling auto-cut block start left to adjacent
   silence_cut boundary when only dead non-speech tail sits between them, while
   preserving [Word1.end .. sil.start], manual locks, manual silence overrides, and
   silence_mark mode.
3. ExportDialog non-blocking QThread export for .ogg -> .wav + try/finally recovery +
   #w_nle_conv scoped QSS + PNG capture.
4. Preserve original audio tracks (Stereo -> 2x Mono XML without exploded attributes,
   1-channel source <audio> tracks, no A1<->A2 <link> on audio-only clips, untouched
   2.0 Stereo when False) and probe_media_files() audio_streams topology.
"""

import copy
import json
import os
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch, MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtWidgets import QApplication
import osdoc
import assembler
from engine.audio_engine import AudioEngine
from gui.dialogs.export_dialog import ExportDialog
from gui.dialogs.msgbox import CustomMsgBox
from gui.components.waveform_timeline import WaveformTimelineWidget

_APP = QApplication.instance() or QApplication([])


class TestS4SilenceTailAndExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = osdoc.OSDoctor()
        cls.engine = AudioEngine(cls.doc, None)
        cls.artifacts_dir = ROOT / "tests" / "artifacts"
        cls.artifacts_dir.mkdir(parents=True, exist_ok=True)

    # ── 1. End-of-timeline duration, 999999.0 clamp, and trailing silence snap ──
    def test_1_meta_audio_duration_clamp_and_eof_tail_snap(self):
        # _build_data_structure saves meta_audio_duration and clamps 999999.0
        json_data = {
            "language": "en",
            "segments": [{
                "words": [
                    {"word": "Hello", "start": 0.5, "end": 1.0, "probability": 0.99},
                    {"word": "world", "start": 1.2, "end": 2.0, "probability": 0.99},
                ]
            }],
        }
        raw_silences = [{"s": 2.1, "e": 999999.0}]
        words, _ = self.engine._build_data_structure(
            json_data, raw_silences, filler_words=[], fps=24.0, audio_duration=5.0
        )
        self.assertEqual(words[0].get("meta_audio_duration"), 5.0)
        self.assertEqual(words[0]["meta_global_silence"][-1]["e"], 5.0)

        # Trailing silence ending slightly before EOF (within pad_s + keep_s ~ 0.15s) snaps to audio_end_f
        words_tail = [
            {
                "id": 0, "text": "Hello", "start": 0.5, "end": 2.0, "status": "normal",
                "meta_asr_version": 2,
                "meta_audio_duration": 5.0,
                "meta_global_silence": [{"s": 2.10, "e": 4.90}],
            }
        ]
        prefs = {
            "silence_cut": True,
            "silence_mark": False,
            "ui_spin_pad": 0.05,
            "silence_keep": 0.10,
            "panel_silence_min_dur": 0.20,
        }
        surviving, cuts = self.engine.calculate_timeline_structure_with_cuts(words_tail, 24.0, prefs)
        sil_cuts = [c for c in cuts if c["cut_type"] == "silence_cut"]
        self.assertEqual(len(sil_cuts), 1)
        self.assertEqual(sil_cuts[0]["e"], 120)  # 5.0 * 24 = 120 frames, zero untouchable tail!
        self.assertAlmostEqual(sil_cuts[0]["end_s"], 5.0, places=3)

        # audio_end_cap_s must still be respected even when meta_audio_duration is larger
        surv_cap, cuts_cap = self.engine.calculate_timeline_structure_with_cuts(
            copy.deepcopy(words_tail), 24.0, {**prefs, "audio_end_cap_s": 3.5}
        )
        for op in surv_cap + cuts_cap:
            self.assertLessEqual(op["e"], 84)  # 3.5 * 24 = 84 frames

        # Fast Silence track with trailing silence near EOF also snaps to audio_end_f
        fast_words = [{
            "id": 0, "text": "[FAST_SILENCE_TRACK]", "start": 0.0, "end": 5.0,
            "type": "word", "status": "normal",
            "meta_audio_duration": 5.0,
            "meta_global_silence": [{"s": 2.50, "e": 4.91}],
        }]
        _, fast_cuts = self.engine.calculate_timeline_structure_with_cuts(fast_words, 24.0, prefs)
        self.assertEqual(fast_cuts[-1]["e"], 120)

    def test_1b_waveform_timeline_passes_audio_duration_s(self):
        class _FakeMW:
            def __init__(self, engine):
                self.engine = engine

        mw = _FakeMW(self.engine)
        wf = WaveformTimelineWidget(main_window=mw)
        wf._duration = 6.0
        # Word ends at 2.0, trailing silence detected up to 5.92 (within 0.15s of 6.0)
        words = [{
            "id": 0, "text": "Intro", "start": 0.2, "end": 2.0, "status": "normal",
            "meta_asr_version": 2,
            "meta_global_silence": [{"s": 2.2, "e": 5.92}],
        }]
        with patch.object(self.engine, "load_preferences", return_value={
            "silence_cut": True, "silence_mark": False, "ui_spin_pad": 0.05,
            "silence_keep": 0.10, "panel_silence_min_dur": 0.20,
        }):
            wf.set_words_data(words)
        segs = wf._timeline_segments
        self.assertTrue(segs)
        self.assertEqual(segs[-1]["type"], "silence_cut")
        self.assertAlmostEqual(segs[-1]["end_s"], 6.0, places=2)

    # ── 2. Silence-cut neighbor edge trimming ──
    def test_2_silence_neighbor_edge_trimming_and_hard_guards(self):
        base_words = [
            {
                "id": 0, "text": "Good", "start": 0.50, "end": 1.50, "status": "normal",
                "meta_asr_version": 2,
                "meta_audio_duration": 4.00,
                "meta_global_silence": [{"s": 1.60, "e": 2.40}],
            },
            {
                "id": 1, "text": "Mistake", "start": 2.50, "end": 3.20, "status": "bad",
            },
            {
                "id": 2, "text": "Final", "start": 3.20, "end": 4.00, "status": "normal",
            },
        ]
        prefs_cut = {
            "silence_cut": True,
            "silence_mark": False,
            "silence_keep": 0.10,  # shrinks [1.60..2.40] -> [1.65..2.35]
            "panel_silence_min_dur": 0.20,
            "auto_cut_colors": ["bad"],
        }

        # Case A: silence_cut ON -> dead sliver [2.35..2.50] trimmed, red_cut starts at sil.end (2.35)
        # while [Word1.end .. sil.start] = [1.50..1.65] buffer is preserved!
        surv_a, cuts_a = self.engine.calculate_timeline_structure_with_cuts(
            copy.deepcopy(base_words), 24.0, prefs_cut
        )
        sil_cut = next(c for c in cuts_a if c["cut_type"] == "silence_cut")
        red_cut = next(c for c in cuts_a if c["cut_type"] == "red_cut")
        self.assertEqual(red_cut["s"], sil_cut["e"])
        self.assertAlmostEqual(red_cut["start_s"], sil_cut["end_s"], places=4)
        # No kept sliver between sil_cut and red_cut
        self.assertFalse(any(op["s"] >= sil_cut["e"] and op["e"] <= red_cut["s"] for op in surv_a))
        # Buffer after Word1 (1.50 .. 1.65) stays in surv_a[0]
        self.assertEqual(surv_a[0]["e"], sil_cut["s"])
        self.assertGreater(surv_a[0]["end_s"], 1.50)

        # Case B: silence_mark mode (silence_cut=False) -> NEVER pulls red_cut left
        prefs_mark = {**prefs_cut, "silence_cut": False, "silence_mark": True}
        surv_b, cuts_b = self.engine.calculate_timeline_structure_with_cuts(
            copy.deepcopy(base_words), 24.0, prefs_mark
        )
        red_b = next(c for c in cuts_b if c["cut_type"] == "red_cut")
        self.assertEqual(red_b["s"], 60)  # 2.50 * 24 = 60

        # Case C: manual_locked_start or manual_edited_start on Word2 -> NEVER moves Word2 start
        for flag in ("manual_locked_start", "manual_edited_start"):
            w_locked = copy.deepcopy(base_words)
            w_locked[1][flag] = True
            _, cuts_c = self.engine.calculate_timeline_structure_with_cuts(w_locked, 24.0, prefs_cut)
            red_c = next(c for c in cuts_c if c["cut_type"] == "red_cut")
            self.assertEqual(red_c["s"], 60, f"Flag {flag} must block pulling cut start left")

        # Case D: manually edited / locked silence block -> NEVER pulls across manual/locked silence
        w_sil_ov = copy.deepcopy(base_words)
        w_sil_ov[0]["meta_silence_overrides"] = [{
            "id": "sil_ov_1", "mode": "edited",
            "s": 1.65, "e": 2.35, "orig_s": 1.65, "orig_e": 2.35,
            "locked": True,
        }]
        surv_d, cuts_d = self.engine.calculate_timeline_structure_with_cuts(w_sil_ov, 24.0, prefs_cut)
        sil_cut_d = next(c for c in cuts_d if c["cut_type"] == "silence_cut")
        red_d = next(c for c in cuts_d if c["cut_type"] == "red_cut")
        self.assertEqual(red_d["s"], 60)
        self.assertTrue(any(op["s"] == sil_cut_d["e"] and op["e"] == 60 for op in surv_d))

        # Case E: spoken word overlapping (sil.end, Word2.start) -> NEVER consumes spoken word
        w_spoken = copy.deepcopy(base_words)
        w_spoken[0]["end"] = 2.42  # spoken audio extends past sil.end (~2.35)
        _, cuts_e = self.engine.calculate_timeline_structure_with_cuts(w_spoken, 24.0, prefs_cut)
        red_e = next(c for c in cuts_e if c["cut_type"] == "red_cut")
        self.assertEqual(red_e["s"], 60)

    # ── 3. ExportDialog non-blocking QThread .ogg -> .wav + PNG check ──
    def test_3_export_dialog_qthread_ogg_to_wav_and_error_recovery(self):
        sample_ogg = ROOT / ".dev_workspace" / "asr_samples" / "test_pl.ogg"
        if not sample_ogg.is_file():
            self.skipTest("test_pl.ogg sample not present locally")

        class _DummyEngine:
            def __init__(self, doc):
                self.os_doc = doc

            def load_preferences(self):
                return {"export_fps": 24.0, "gui_lang": "en"}

            def save_preferences(self, prefs):
                pass

        ops = [{"s": 0, "e": 48, "type": "normal"}]
        clips_info = [{"path": str(sample_ogg), "duration": 10.0, "has_video": False, "audio_channels": 2}]

        with tempfile.TemporaryDirectory() as td:
            dlg = ExportDialog(
                parent_gui=None,
                engine=_DummyEngine(self.doc),
                clips_info=clips_info,
                ops=ops,
                words_data=[],
            )
            dlg.txt_dest_dir.setText(td)
            dlg.txt_seq_name.setText("S4_Ogg_Export")
            dlg.show()
            _APP.processEvents()

            # Verify scoped #w_nle_conv CSS
            self.assertTrue(hasattr(dlg, "w_nle_conv"))
            self.assertEqual(dlg.w_nle_conv.objectName(), "w_nle_conv")
            self.assertIn("#w_nle_conv", dlg.w_nle_conv.styleSheet())

            # Save English UI PNG for mandatory visual inspection
            out_png = self.artifacts_dir / "s4_export_dialog_ogg_warning.png"
            dlg.grab().save(str(out_png))
            self.assertTrue(out_png.is_file() and out_png.stat().st_size > 1000)

            # Execute real .ogg -> .wav conversion + XML build via QThread
            with patch.object(CustomMsgBox, "exec", return_value=0):
                dlg._on_execute_export()
                self.assertIsNotNone(dlg._export_worker)
                self.assertFalse(dlg.btn_export.isEnabled())
                deadline = time.time() + 20.0
                while dlg.isVisible() and time.time() < deadline:
                    _APP.processEvents()
                    time.sleep(0.02)

            out_xml = Path(td) / "S4_Ogg_Export.xml"
            self.assertTrue(out_xml.is_file(), "XML file was not generated by QThread worker")
            xml_txt = out_xml.read_text(encoding="utf-8")
            self.assertIn(".wav", xml_txt)
            self.assertNotIn("test_pl.ogg", xml_txt)

            # Test error recovery path: failed conversion restores button and displays CustomMsgBox
            dlg2 = ExportDialog(
                parent_gui=None,
                engine=_DummyEngine(self.doc),
                clips_info=clips_info,
                ops=ops,
                words_data=[],
            )
            dlg2.txt_dest_dir.setText(td)
            dlg2.txt_seq_name.setText("S4_Ogg_Fail")
            shown_errors = []

            def _capture_err(self_box):
                from PySide6.QtWidgets import QLabel
                lbl = self_box.findChild(QLabel, "lbl_msg")
                shown_errors.append(lbl.text() if lbl else "err")
                return 0

            with patch.object(assembler, "convert_nle_incompatible_clips_to_wav",
                              return_value=(False, clips_info, "Simulated FFmpeg failure")), \
                 patch.object(CustomMsgBox, "exec", _capture_err):
                dlg2._on_execute_export()
                deadline = time.time() + 10.0
                while dlg2._export_worker is not None and time.time() < deadline:
                    _APP.processEvents()
                    time.sleep(0.02)

            self.assertTrue(dlg2.btn_export.isEnabled())
            self.assertEqual(dlg2.lbl_btn_export_text.text(), "Export")
            self.assertTrue(shown_errors)
            self.assertIn("Simulated FFmpeg failure", shown_errors[0])
            dlg2.close()

    # ── 4. probe_media_files audio_streams + Stereo vs 2x Mono XML ──
    def test_4_probe_media_streams_and_stereo_vs_mono_xml(self):
        # probe_media_files records multi-stream audio topology
        fake_probe = json.dumps({
            "format": {"duration": "12.5"},
            "streams": [
                {"index": 0, "codec_type": "video", "width": 1920, "height": 1080, "r_frame_rate": "24/1"},
                {"index": 1, "codec_type": "audio", "codec_name": "pcm_s24le", "channels": 1, "channel_layout": "mono", "sample_rate": "48000"},
                {"index": 2, "codec_type": "audio", "codec_name": "pcm_s24le", "channels": 1, "channel_layout": "mono", "sample_rate": "48000"},
            ],
        })
        with tempfile.TemporaryDirectory() as td:
            dummy_mov = os.path.join(td, "dual_mono.mov")
            Path(dummy_mov).write_bytes(b"fake")
            mock_res = MagicMock(returncode=0, stdout=fake_probe)
            with patch("engine.audio_engine.subprocess.run", return_value=mock_res):
                probed = self.engine.probe_media_files([dummy_mov])
            self.assertEqual(len(probed), 1)
            self.assertEqual(probed[0]["audio_channels"], 2)
            self.assertEqual(len(probed[0]["audio_streams"]), 2)
            self.assertEqual(probed[0]["audio_streams"][0]["channels"], 1)
            self.assertEqual(probed[0]["audio_streams"][1]["channels"], 1)

            ops = [{"s": 0, "e": 48, "type": "normal"}]
            audio_clip = [{
                "path": os.path.join(td, "stereo_voice.wav"),
                "duration": 5.0,
                "offset": 0.0,
                "has_video": False,
                "audio_channels": 2,
                "audio_streams": [{"stream_index": 0, "channels": 2, "sample_rate": 48000}],
            }]

            # 4A: preserve_audio_tracks=False -> 100% intact 2.0 Stereo XML
            stereo_xml = os.path.join(td, "stereo_20.xml")
            ok_s, _ = assembler.build_standalone_fcp7_xml(
                audio_clip, ops, stereo_xml, fps=24.0, preserve_audio_tracks=False,
                link_av_clips=True, link_all_tracks=False,
            )
            self.assertTrue(ok_s)
            sroot = ET.parse(stereo_xml).getroot()
            self.assertEqual(sroot.findtext(".//sequence/media/audio/numOutputChannels"), "2")
            self.assertEqual(sroot.findtext(".//sequence/media/audio/outputs/group/numchannels"), "2")
            s_tracks = sroot.findall(".//sequence/media/audio/track")
            self.assertEqual(len(s_tracks), 1)
            self.assertEqual(s_tracks[0].get("premiereTrackType"), "Stereo")
            self.assertIsNone(s_tracks[0].find("clipitem/sourcetrack"))
            self.assertEqual(sroot.findtext(".//file/media/audio/channelcount"), "2")

            # 4B: preserve_audio_tracks=True on audio-only stereo clip (default link_av_clips=True!)
            mono_xml = os.path.join(td, "mono_2x.xml")
            ok_m, _ = assembler.build_standalone_fcp7_xml(
                audio_clip, ops, mono_xml, fps=24.0, preserve_audio_tracks=True,
                link_av_clips=True, link_all_tracks=False,
            )
            self.assertTrue(ok_m)
            mroot = ET.parse(mono_xml).getroot()
            m_tracks = mroot.findall(".//sequence/media/audio/track")
            self.assertEqual(len(m_tracks), 2)
            for idx, tr in enumerate(m_tracks, start=1):
                self.assertEqual(tr.get("premiereTrackType"), "Mono")
                self.assertIsNone(tr.get("currentExplodedTrackIndex"))
                self.assertIsNone(tr.get("totalExplodedTrackCount"))
                ci = tr.find("clipitem")
                self.assertEqual(ci.get("premiereChannelType"), "mono")
                self.assertEqual(ci.findtext("sourcetrack/trackindex"), str(idx))
                # No A1 <-> A2 cross-links on audio-only clips!
                self.assertEqual(len(ci.findall("link")), 0)

            # <file><media> defines a single schema-compliant <audio> descriptor matching physical source channels
            file_audio_els = mroot.findall(".//file/media/audio")
            self.assertEqual(len(file_audio_els), 1)
            self.assertEqual(file_audio_els[0].findtext("channelcount"), "2")

            # 4C: video + stereo audio with preserve_audio_tracks=True still links A/V cleanly
            vid_xml = os.path.join(td, "video_mono_2x.xml")
            vid_clip = [{
                "path": dummy_mov,
                "duration": 5.0,
                "offset": 0.0,
                "has_video": True,
                "audio_channels": 2,
                "audio_streams": probed[0]["audio_streams"],
            }]
            ok_v, _ = assembler.build_standalone_fcp7_xml(
                vid_clip, ops, vid_xml, fps=24.0, preserve_audio_tracks=True,
                link_av_clips=True, link_all_tracks=False,
            )
            self.assertTrue(ok_v)
            vroot = ET.parse(vid_xml).getroot()
            v_ci = vroot.find(".//sequence/media/video/track/clipitem")
            self.assertGreaterEqual(len(v_ci.findall("link")), 2)


if __name__ == "__main__":
    unittest.main()
