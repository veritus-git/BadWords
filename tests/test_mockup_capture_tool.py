#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Tests for scripts/capture_ui.py and .agents/skills/reddit-devlog/scripts/capture_ui.py (#021):
- Real .bws project loading (demo.bws locally, plus synthetic .bws roundtrip in CI)
- Optional video frame discovery (ignoring *.placeholder) & 16:9 dark-studio fallback frame
- Arbitrary dimensions (--width, --height), states (side_by_side, export_dialog, playhead, zoom, select-words)
- Isolated element capture (--element, --pad, --crop)
- RAW vs Reddit output modes (verifying RGBA alpha channel & smooth soft outer shadow fade)
"""

import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from PySide6.QtGui import QImage, QPixmap, QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import capture_ui  # noqa: E402
import config  # noqa: E402


def _make_synthetic_bws(target_bws: str) -> None:
    """Builds a valid v2 .bws ZIP archive with real audio/source.flac, script, markers, and .ogg metadata."""
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = os.path.join(tmp, "tone.wav")
        sr = 16000
        dur_s = 6.0
        n_frames = int(sr * dur_s)
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            samples = bytearray()
            for i in range(n_frames):
                t = i / sr
                amp = 0.01 if (1.6 <= t <= 2.4) else 0.45
                val = int(amp * 32767.0 * math.sin(2.0 * math.pi * 220.0 * t))
                samples.extend(struct.pack("<h", val))
            wf.writeframes(bytes(samples))

        flac_path = os.path.join(tmp, "source.flac")
        ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
        subprocess.run(
            [ffmpeg_bin, "-nostdin", "-v", "error", "-y", "-i", wav_path, flac_path],
            stdin=subprocess.DEVNULL,
            check=True,
            timeout=20,
        )

        words_data = [
            {
                "id": 0,
                "text": "Today",
                "start": 0.1,
                "end": 0.5,
                "status": "normal",
                "is_segment_start": True,
                "meta_lang": "en",
                "meta_asr_version": 2,
                "meta_audio_duration": dur_s,
                "clips_info": [
                    {
                        "index": 0,
                        "path": "/tmp/nonexistent_ci_sample/sample_voice.ogg",
                        "duration": dur_s,
                        "offset": 0.0,
                        "has_video": False,
                        "fps": 24.0,
                        "width": 1920,
                        "height": 1080,
                    }
                ],
            },
            {"id": 1, "text": "we", "start": 0.55, "end": 0.85, "status": "normal"},
            {"id": 2, "text": "um", "start": 0.9, "end": 1.4, "status": "bad", "selected": True, "is_auto": True, "algo_status": "bad"},
            {"id": 3, "text": "[SILENCE]", "type": "silence", "status": "silence", "start": 1.6, "end": 2.4, "selected": False},
            {"id": 4, "text": "test", "start": 2.6, "end": 3.0, "status": "repeat", "selected": True, "is_auto": True, "algo_status": "repeat"},
            {"id": 5, "text": "test", "start": 3.2, "end": 3.7, "status": "normal", "is_segment_start": True},
            {"id": 6, "text": "rough", "start": 3.75, "end": 4.2, "status": "normal"},
            {"id": 7, "text": "cut.", "start": 4.25, "end": 4.8, "status": "normal"},
        ]

        project_state = {
            "version": config.VERSION,
            "words_data": words_data,
            "script_content": "Today we test rough cut.",
            "auto_cut_colors": ["Violet"],
            "analysis_time": "0:03",
            "transcription_source": {
                "source_type": "file",
                "source_files": ["/tmp/nonexistent_ci_sample/sample_voice.ogg"],
                "timeline_name": "sample_voice.ogg",
                "track_names": [],
                "all_tracks": True,
            },
            "chapters": [{"name": "Original", "tl_name": "sample_voice.ogg", "words": words_data}],
            "current_chapter_idx": 0,
        }
        manifest = {"bws_version": 2, "timeline_name": "sample_voice.ogg", "media_inventory": []}

        with zipfile.ZipFile(target_bws, "w") as zf:
            zf.writestr("project.json", json.dumps(project_state).encode("utf-8"))
            zf.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
            zf.write(flac_path, "audio/source.flac", compress_type=zipfile.ZIP_STORED)


class TestMockupCaptureTool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])
        config.apply_ui_scaling(mode="manual", pct=100)
        config.apply_dark_app_theme(cls._app)

    def test_list_catalog_and_wrapper_parity(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = capture_ui.main(["--list"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("waveform_timeline", out)
        self.assertIn("side_by_side", out)
        self.assertIn("export_dialog", out)
        self.assertIn("--mode raw | reddit", out)

        wrapper_path = ROOT / ".agents" / "skills" / "reddit-devlog" / "scripts" / "capture_ui.py"
        self.assertTrue(wrapper_path.is_file())
        proc = subprocess.run(
            [sys.executable, str(wrapper_path), "--list"],
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("BadWords UI Mockup & Capture Generator", proc.stdout)

    def test_video_frame_discovery_ignores_placeholder_and_generates_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Empty .placeholder must be ignored
            ph = os.path.join(tmp, "demo_frame.png.placeholder")
            open(ph, "wb").close()
            self.assertIsNone(capture_ui.discover_video_frame_path(mockup_dir=tmp))

            # Explicit or local demo_frame.png is discovered when non-empty
            real_frame = os.path.join(tmp, "demo_frame.png")
            fb = capture_ui.generate_studio_fallback_frame(640, 360)
            self.assertEqual((fb.width(), fb.height()), (640, 360))
            self.assertTrue(fb.save(real_frame, "PNG"))
            self.assertEqual(capture_ui.discover_video_frame_path(mockup_dir=tmp), real_frame)

            # Fallback image should be dark-studio toned (not solid single color)
            c_center = QColor(fb.pixel(320, 180))
            c_corner = QColor(fb.pixel(10, 10))
            self.assertLess(c_corner.red(), 60)
            self.assertNotEqual(fb.pixel(320, 180), fb.pixel(460, 120))
            self.assertGreaterEqual(c_center.alpha(), 255)

        # Ensure PO's local placeholder file (if present) stays untouched & empty
        po_ph = ROOT / ".dev_workspace" / "mockup_assets" / "demo_frame.png.placeholder"
        if po_ph.exists():
            self.assertEqual(po_ph.stat().st_size, 0)

    def test_reddit_mode_alpha_and_soft_shadow_vs_raw(self):
        pix = QPixmap(160, 90)
        pix.fill(QColor("#1a1c20"))

        raw_img = capture_ui.apply_output_mode(pix, mode="raw")
        self.assertEqual((raw_img.width(), raw_img.height()), (160, 90))
        self.assertEqual(QColor.fromRgba(raw_img.pixel(0, 0)).alpha(), 255)
        self.assertEqual(QColor.fromRgba(raw_img.pixel(80, 45)).alpha(), 255)

        pad = 24
        reddit_img = capture_ui.apply_output_mode(pix, mode="reddit", radius=10, shadow_pad=pad)
        self.assertEqual((reddit_img.width(), reddit_img.height()), (160 + 2 * pad, 90 + 2 * pad))
        self.assertTrue(reddit_img.hasAlphaChannel())

        # Outer corners must be transparent
        self.assertEqual(QColor.fromRgba(reddit_img.pixel(0, 0)).alpha(), 0)
        self.assertEqual(QColor.fromRgba(reddit_img.pixel(reddit_img.width() - 1, reddit_img.height() - 1)).alpha(), 0)

        # Just outside the UI edge (soft shadow halo) must have partial alpha fading outward
        a_near = QColor.fromRgba(reddit_img.pixel(pad + 80, pad + 90 + 3)).alpha()
        a_mid = QColor.fromRgba(reddit_img.pixel(pad + 80, pad + 90 + 12)).alpha()
        self.assertGreater(a_near, 0)
        self.assertLess(a_near, 255)
        self.assertGreater(a_near, a_mid)

        # Center of UI screenshot stays 100% opaque
        self.assertEqual(QColor.fromRgba(reddit_img.pixel(pad + 80, pad + 45)).alpha(), 255)

    def test_bws_editor_custom_size_element_crop_sbs_and_export_ogg(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Always use a fast 6s synthetic .bws for the multi-capture checks so
            # this module stays fast (<10s on RPi 5) instead of decoding 107s demo.bws 9 times.
            bws_path = os.path.join(tmp, "ci_sample.bws")
            _make_synthetic_bws(bws_path)

            out_editor = os.path.join(tmp, "editor_1440x900_raw.png")
            out_wt = os.path.join(tmp, "waveform_reddit.png")
            out_sbs = os.path.join(tmp, "sbs_raw.png")
            out_exp = os.path.join(tmp, "export_ogg_raw.png")
            out_crop = os.path.join(tmp, "manual_crop.png")

            # 1) Full editor at default Full HD (1920x1080) RAW with playhead, zoom, and word selection
            rc = capture_ui.main([
                "--view", "editor",
                "--bws", bws_path,
                "--left-panel", "script_analysis",
                "--right-panel", "main_panel",
                "--playhead", "3.2",
                "--zoom", "2.5",
                "--select-words", "1-4",
                "--word-bounds",
                "--mode", "raw",
                "--out", out_editor,
            ])
            self.assertEqual(rc, 0)
            img_ed = QImage(out_editor)
            self.assertFalse(img_ed.isNull())
            self.assertEqual((img_ed.width(), img_ed.height()), (1920, 1080))

            # 1b) --inspect lists visible widgets, attr paths, and objectNames cleanly
            #     (also verifies real demo.bws loading once when present locally)
            demo_bws = ROOT / ".dev_workspace" / "mockup_assets" / "demo.bws"
            inspect_bws = str(demo_bws) if demo_bws.is_file() else bws_path
            buf_ins = io.StringIO()
            with redirect_stdout(buf_ins):
                rc_ins = capture_ui.main([
                    "--view", "editor",
                    "--bws", inspect_bws,
                    "--inspect",
                ])
            self.assertEqual(rc_ins, 0)
            self.assertIn("Visible Widgets on BadWordsGUI (1920x1080)", buf_ins.getvalue())
            self.assertIn("audio_preview", buf_ins.getvalue())

            # 1c) Arbitrary activity panel (panel_colors) & objectName#index (DockPillGroup#1)
            out_colors = os.path.join(tmp, "panel_colors_reddit.png")
            out_pill = os.path.join(tmp, "zoom_pill_reddit.png")
            self.assertEqual(
                capture_ui.main([
                    "--view", "editor", "--bws", bws_path,
                    "--width", "1280", "--height", "720", "--scale", "100",
                    "--element", "panel_colors", "--mode", "reddit", "--out", out_colors,
                ]),
                0,
            )
            self.assertFalse(QImage(out_colors).isNull())
            self.assertEqual(
                capture_ui.main([
                    "--view", "editor", "--bws", bws_path,
                    "--width", "1280", "--height", "720", "--scale", "100",
                    "--element", "DockPillGroup#1", "--pad", "6", "--mode", "reddit", "--out", out_pill,
                ]),
                0,
            )
            self.assertFalse(QImage(out_pill).isNull())

            # 2) Isolated waveform_timeline in reddit mode (transparent alpha + soft shadow)
            rc = capture_ui.main([
                "--view", "editor",
                "--bws", bws_path,
                "--width", "1440",
                "--height", "900",
                "--scale", "100",
                "--element", "waveform_timeline",
                "--playhead", "2.0",
                "--zoom", "3.0",
                "--mode", "reddit",
                "--shadow-pad", "20",
                "--out", out_wt,
            ])
            self.assertEqual(rc, 0)
            img_wt = QImage(out_wt)
            self.assertFalse(img_wt.isNull())
            self.assertLess(img_wt.height(), 500)
            self.assertGreater(img_wt.width(), 600)
            self.assertEqual(QColor.fromRgba(img_wt.pixel(0, 0)).alpha(), 0)
            self.assertGreater(QColor.fromRgba(img_wt.pixel(img_wt.width() // 2, img_wt.height() - 12)).alpha(), 0)

            # 3) Side-by-Side view from .bws script_content
            rc = capture_ui.main([
                "--view", "side_by_side",
                "--bws", bws_path,
                "--width", "1280",
                "--height", "800",
                "--mode", "raw",
                "--out", out_sbs,
            ])
            self.assertEqual(rc, 0)
            img_sbs = QImage(out_sbs)
            self.assertEqual((img_sbs.width(), img_sbs.height()), (1280, 800))

            # 4) ExportDialog with .ogg metadata shows real nle_notice_banner
            rc = capture_ui.main([
                "--view", "export_dialog",
                "--bws", bws_path,
                "--element", "nle_notice",
                "--mode", "raw",
                "--out", out_exp,
            ])
            self.assertEqual(rc, 0)
            img_exp = QImage(out_exp)
            self.assertFalse(img_exp.isNull())
            self.assertGreater(img_exp.width(), 300)
            self.assertLess(img_exp.height(), 160)

            # 5) Manual --crop x,y,w,h
            rc = capture_ui.main([
                "--view", "welcome",
                "--mock",
                "--width", "1200",
                "--height", "800",
                "--crop", "40,40,320,180",
                "--mode", "raw",
                "--out", out_crop,
            ])
            self.assertEqual(rc, 0)
            img_crop = QImage(out_crop)
            self.assertEqual((img_crop.width(), img_crop.height()), (320, 180))

            # 6) --mode reddit defaults to 2K (2560x1440), hides VideoPreview when no demo_frame exists,
            #    and supports --favorites + --marker red + --box-select
            out_2k_reddit = os.path.join(tmp, "editor_2k_reddit.png")
            rc = capture_ui.main([
                "--view", "editor",
                "--bws", bws_path,
                "--marker", "red",
                "--favorites", "cut_violet,show_typos",
                "--box-select", "1-4",
                "--mode", "reddit",
                "--shadow-pad", "16",
                "--out", out_2k_reddit,
            ])
            self.assertEqual(rc, 0)
            img_2k = QImage(out_2k_reddit)
            self.assertEqual((img_2k.width(), img_2k.height()), (2560 + 32, 1440 + 32))


if __name__ == "__main__":
    unittest.main()
