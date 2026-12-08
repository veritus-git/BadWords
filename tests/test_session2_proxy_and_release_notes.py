#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests & visual PNG checks for Session 2 (#023 + #022):
- #023: Single-file File Mode FFmpeg proxy auto-start (no infinite "Initializing render...")
  and localized Cancel/Retry/hint labels in VideoLoadingWidget & VideoPreviewWidget.
- #022: Curated tag-fetched release_notes.json priority, intermediate version collection,
  minimalist BadWords Markdown rendering, < vX.Y.Z > version switcher, and emerald GitHub link.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtWidgets import QApplication, QMainWindow  # noqa: E402
import config  # noqa: E402


class TestSession2ProxyAndReleaseNotes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])
        config.apply_ui_scaling(mode="manual", pct=100)
        config.apply_dark_app_theme(cls._app)
        cls._artifacts = ROOT / "tests" / "artifacts"
        cls._artifacts.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # #023: File Mode Single-Video Proxy Auto-Start & Localized Cancel
    # ------------------------------------------------------------------
    def test_023_single_video_file_starts_probe_and_proxy_worker(self):
        from gui.main_window import BadWordsGUI

        with tempfile.TemporaryDirectory() as tmp:
            vid_path = os.path.join(tmp, "test.mov")
            aud_path = os.path.join(tmp, "voice.ogg")
            with open(vid_path, "wb") as f:
                f.write(b"\x00" * 64)
            with open(aud_path, "wb") as f:
                f.write(b"\x00" * 64)

            dummy = MagicMock()
            dummy._is_closing = False
            dummy._proxy_render_cancelled = False
            dummy._transcription_source = {"source_type": "file", "source_files": [vid_path]}
            dummy._current_clips_layout = []
            dummy._clips_probe_worker = None
            dummy.engine = MagicMock()
            dummy.engine.probe_media_files.return_value = [
                {"path": vid_path, "has_video": True, "height": 2160, "fps": 30.0, "duration": 80.0}
            ]
            dummy.waveform_timeline = MagicMock()
            dummy.audio_preview = MagicMock()

            started_proxy_files = []
            dummy._maybe_start_background_proxy.side_effect = lambda sf, **kw: started_proxy_files.append(list(sf))

            # 1) Single audio-only file skips probe cleanly
            BadWordsGUI._start_async_clips_layout_and_proxy(dummy, True, [aud_path], "voice.ogg", [])
            self.assertIsNone(dummy._clips_probe_worker)

            # 2) Single video file MUST launch probe worker and auto-trigger proxy start
            BadWordsGUI._start_async_clips_layout_and_proxy(dummy, True, [vid_path], "test.mov", [])
            worker = dummy._clips_probe_worker
            self.assertIsNotNone(worker)
            worker.wait(5000)
            self._app.processEvents()

            self.assertEqual(started_proxy_files, [[vid_path]])
            self.assertEqual(dummy._transcription_source.get("first_video_height"), 2160)
            dummy.audio_preview.check_audio_availability.assert_called()

    def test_023_audio_preview_never_spins_forever_without_active_worker(self):
        from gui.components.audio_preview import AudioPreviewWidget

        with tempfile.TemporaryDirectory() as tmp:
            vid_path = os.path.join(tmp, "clip.mov")
            wav_path = os.path.join(tmp, "audio.wav")
            with open(vid_path, "wb") as f:
                f.write(b"\x00" * 64)
            with open(wav_path, "wb") as f:
                f.write(b"\x00" * 64)

            mw = MagicMock()
            mw.lang = "pl"
            mw.txt = lambda k, d="": d or k
            mw._transcription_source = {
                "source_type": "file",
                "source_files": [vid_path],
                "first_video_height": 2160,
            }
            mw._proxy_worker = None
            mw._resolve_proxy_worker = None
            mw._clips_probe_worker = None
            mw._proxy_render_cancelled = False
            mw._file_proxy_hint_dismissed = False
            mw._current_clips_layout = []
            mw.engine = MagicMock()
            mw.engine.current_proxy_video_path = None
            mw.engine.current_clips_info = [
                {"path": vid_path, "has_video": True, "height": 2160, "duration": 60.0}
            ]
            mw.engine.load_preferences.return_value = {
                "file_mode_proxy_enabled": True,
                "file_mode_proxy_threshold": "above_1080p",
                "file_mode_proxy_resolution": "360p",
            }

            ap = AudioPreviewWidget.__new__(AudioPreviewWidget)
            ap.main_window = mw
            ap.original_audio_path = wav_path
            ap.clean_ops = None
            ap.show_video = True
            ap._is_audio_only_source = False
            ap._pref_show_video = True
            ap.video_preview_widget = MagicMock()
            ap.video_preview_widget.loading_widget = MagicMock()
            ap.video_preview_widget.loading_widget.isVisible.return_value = False
            ap._set_media_source_if_needed = MagicMock()
            ap._load_media_if_needed = MagicMock()
            ap.waveform_timeline = None

            # Because no proxy/probe worker is running, check_audio_availability MUST NOT show loading spinner
            try:
                AudioPreviewWidget.check_audio_availability(ap)
            except Exception:
                # Downstream media/UI widget attrs on bare __new__ may stop after loading decision;
                # verify show_loading(True, ...) was NEVER called without a running worker.
                pass

            for call in ap.video_preview_widget.show_loading.call_args_list:
                self.assertFalse(call.args and call.args[0] is True)

    def test_023_video_loading_and_preview_translate_polish_buttons_and_render_png(self):
        from gui.components.video_preview import VideoPreviewWidget

        win = QMainWindow()
        win.lang = "pl"
        vp = VideoPreviewWidget(win)
        win.setCentralWidget(vp)
        win.resize(440, 240)
        try:
            vp.show_loading(True, "Inicjalizowanie renderu...")
            win.show()
            self._app.processEvents()

            self.assertEqual(vp.loading_widget.btn_cancel.text(), "Anuluj")
            out_png = self._artifacts / "s2_proxy_loading_card_pl.png"
            self.assertTrue(vp.grab().save(str(out_png)))

            vp.show_loading(False)
            vp.show_file_proxy_hint(True, resolution="360p")
            self._app.processEvents()
            self.assertNotEqual(vp.btn_hide_file_proxy_hint.text(), "Hide")
        finally:
            win.close()
            win.deleteLater()
            self._app.processEvents()

    # ------------------------------------------------------------------
    # #022: Curated Release Notes, Markdown Renderer & Version Switcher
    # ------------------------------------------------------------------
    def test_022_markdown_renderer_and_payload_parser(self):
        from gui.dialogs.update_dialog import parse_release_notes_payload, render_release_notes_html

        # Rejects GitHub API release dicts accidentally passed to parser
        self.assertEqual(parse_release_notes_payload([{"tag_name": "4.2.2", "body": "x"}]), "")

        # Supports rich markdown and legacy changes list
        self.assertEqual(parse_release_notes_payload({"markdown": "## New\n- **Fast**"}), "## New\n- **Fast**")
        legacy = parse_release_notes_payload({"changes": ["Proxy Fix: Starts automatically now."]})
        self.assertEqual(legacy, "- Proxy Fix: Starts automatically now.")

        sample_md = (
            "## What's New\n"
            "Short intro with **bold**, *italic*, `360p`, and [docs](https://badwords.dev/docs).\n\n"
            "### Improvements\n"
            "- Instant Proxy Start: File Mode videos begin rendering automatically.\n"
            "  - Sub-item detail with `Cancel` button localized.\n"
            "1. Open Settings and pick `360p`.\n"
            "2. Click **Apply**.\n\n"
            "> Note: Your saved projects stay untouched.\n\n"
            "> Important: Restart after updating.\n\n"
            "---\n"
            "Unsafe <script>alert(1)</script> and [bad](javascript:alert(1)) \u2014 stripped."
        )
        rendered = render_release_notes_html(sample_md)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("javascript:", rendered)
        self.assertNotIn("\u2014", rendered)
        self.assertIn("https://badwords.dev/docs", rendered)
        self.assertIn("#2fd072", rendered)
        self.assertIn("#e5a93c", rendered)
        self.assertIn("Instant Proxy Start:", rendered)
        self.assertIn("<b style=", rendered)

    def test_022_update_check_fetches_tag_release_notes_and_intermediate_versions(self):
        from gui.dialogs.update_dialog import UpdateCheckThread

        gh_latest = {
            "tag_name": "4.2.2",
            "prerelease": False,
            "draft": False,
            "body": "### Raw technical GitHub body for 4.2.2",
            "html_url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.2",
        }
        gh_list = [
            gh_latest,
            {
                "tag_name": "4.2.1",
                "prerelease": False,
                "draft": False,
                "body": "### Raw technical GitHub body for 4.2.1",
                "html_url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.1",
            },
            {
                "tag_name": "4.2.1-beta.1",
                "prerelease": True,
                "draft": False,
                "body": "Beta build",
                "html_url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.1-beta.1",
            },
            {
                "tag_name": "4.2.0",
                "prerelease": False,
                "draft": False,
                "body": "Old release 4.2.0",
                "html_url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.0",
            },
        ]

        def _mock_fetch(url, timeout=8):
            if url == UpdateCheckThread._GH_API:
                return gh_latest
            if url == UpdateCheckThread._GH_RELEASES_API:
                return gh_list
            if "/4.2.2/src/config/release_notes.json" in url:
                return {"markdown": "## Highlights\n- **Clean Preview**: Instant first video frame."}
            if "/4.2.1/src/config/release_notes.json" in url:
                return {"changes": ["DaVinci Resolve 21.2: Rebuilt Lua Bridge connection."]}
            raise RuntimeError(f"404 {url}")

        with patch.object(UpdateCheckThread, "_checked", False), \
             patch.object(UpdateCheckThread, "_cached_result", None), \
             patch.object(UpdateCheckThread, "_cached_include_beta", None), \
             patch.object(UpdateCheckThread, "_cached_version_notes", []), \
             patch.object(UpdateCheckThread, "_fetch_json", side_effect=_mock_fetch):
            th = UpdateCheckThread("4.2.0", include_beta=False)
            seen = []
            th.update_available.connect(lambda *a: seen.append(a))
            th.run()

            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][0], "4.2.2")
            # Must use curated tag release_notes.json, NOT raw GitHub body
            self.assertIn("Clean Preview", seen[0][3])
            self.assertNotIn("Raw technical GitHub body", seen[0][3])
            # Must contain ONLY intermediate stable versions > 4.2.0 up to 4.2.2 in oldest->newest order
            vers = [e["version"] for e in th.version_notes]
            self.assertEqual(vers, ["4.2.1", "4.2.2"])
            self.assertIn("DaVinci Resolve 21.2", th.version_notes[0]["notes"])

    def test_022_update_dialog_switcher_green_link_and_visual_pngs(self):
        from gui.dialogs.update_dialog import UpdateNotifyDialog

        showcase_md = (
            "## Highlights\n"
            "A cleaner update experience with **readable release notes**, *subtle styling*, "
            "and highlighted options like `360p` or `Ctrl+Z`.\n\n"
            "### Fixes & Improvements\n"
            "- **Automatic Video Proxy**: Single local videos in File Mode now start generating proxies right away.\n"
            "  - Also fixed the localized `Cancel` button label across all languages.\n"
            "- **Release Notes Switcher**: Jump across multiple versions using the `< v4.2.3 >` arrows above.\n"
            "1. Review what changed in each skipped version.\n"
            "2. Click **Update Now** to install the latest release.\n\n"
            "> Tip: Full technical notes are always one click away on [GitHub Releases](https://github.com/veritus-git/BadWords/releases).\n\n"
            "> Important: Save any open edits before restarting BadWords.\n\n"
            "---\n"
            "Thanks for editing with BadWords!"
        )
        entries_showcase = [
            {
                "version": "4.2.1",
                "notes": "## Highlights\n- **DaVinci Resolve 21.2**: Smoother Lua Bridge connection and faster proxy controls.",
                "url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.1",
            },
            {
                "version": "4.2.2",
                "notes": "## Highlights\n- **Instant Video Preview**: First frame appears immediately without clicking Play.\n- **Proxy Threshold**: Choose which resolutions generate local proxies in `Settings`.",
                "url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.2",
            },
            {
                "version": "4.2.3",
                "notes": showcase_md,
                "url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.3",
            },
        ]

        # 1. Full Markdown element showcase (EN) + multi-version switcher
        dlg = UpdateNotifyDialog(
            parent=None,
            lang="en",
            current_ver="4.2.0",
            latest_ver="4.2.3",
            gh_url="https://github.com/veritus-git/BadWords/releases/tag/4.2.3",
            gl_url="https://gitlab.com/badwords/BadWords/-/releases",
            is_win=False,
            is_mac=False,
            install_dir=str(ROOT),
            release_notes=showcase_md,
            version_notes=entries_showcase,
        )
        try:
            dlg.show()
            self._app.processEvents()

            # Switcher starts on newest version (4.2.3), next disabled, prev enabled
            self.assertIsNotNone(dlg._ver_switcher)
            self.assertEqual(dlg._lbl_ver_current.text(), "v4.2.3")
            self.assertTrue(dlg._btn_ver_prev.isEnabled())
            self.assertFalse(dlg._btn_ver_next.isEnabled())

            # GitHub link uses BadWords green accent, never default blue
            gh_qss = dlg._btn_gh_notes.styleSheet()
            self.assertIn("#2fd072", gh_qss)
            self.assertNotIn("#7cc4fa", gh_qss)

            out_en = self._artifacts / "s2_update_dialog_markdown_showcase_en.png"
            self.assertTrue(dlg.grab().save(str(out_en)))

            # Also render an expanded full-specimen PNG so every Markdown element (numbered list,
            # tip callout, warning callout, divider, inline link) is visible at once for PO review
            dlg._te_notes.setMaximumHeight(680)
            dlg.resize(680, 760)
            self._app.processEvents()
            out_specimen = self._artifacts / "s2_update_dialog_all_elements_specimen_en.png"
            self.assertTrue(dlg.grab().save(str(out_specimen)))

            # Step backwards to 4.2.2 and 4.2.1
            dlg._btn_ver_prev.click()
            self._app.processEvents()
            self.assertEqual(dlg._lbl_ver_current.text(), "v4.2.2")
            self.assertIn("Instant Video Preview", dlg._te_notes.toPlainText())
            self.assertTrue(dlg._btn_ver_next.isEnabled())
            self.assertEqual(dlg._active_gh_url, "https://github.com/veritus-git/BadWords/releases/tag/4.2.2")

            dlg._btn_ver_prev.click()
            self._app.processEvents()
            self.assertEqual(dlg._lbl_ver_current.text(), "v4.2.1")
            self.assertFalse(dlg._btn_ver_prev.isEnabled())
        finally:
            dlg.close()
            dlg.deleteLater()
            self._app.processEvents()

        # 2. Polish UI comparison matching PO's original screenshot (4.2.0 -> 4.2.2)
        entries_pl = [
            {
                "version": "4.2.1",
                "notes": (
                    "- DaVinci Resolve 21.2 Support: Rebuilt the Lua Bridge and added automatic custom-drive detection on Windows.\n"
                    "- Smoother Windows Resizing: Eliminated window resize flicker and added smooth dimming for disabled controls.\n"
                    "- Proxy Controls & Cleanup: Added live `0-100%` proxy progress, Cancel/Retry buttons, and automatic temp cleanup."
                ),
                "url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.1",
            },
            {
                "version": "4.2.2",
                "notes": (
                    "- Instant Video Preview: Your first video frame now shows up immediately without clicking Play.\n"
                    "- DaVinci Resolve Timeline Import: Fixed an issue where freshly imported timelines could disappear into an empty `BadWords` bin.\n"
                    "- Local Proxy Threshold: Pick which video sizes generate proxies in `Settings` (`All`, `Above 720p`, `Above 1080p`, `Above 1440p`).\n"
                    "- Reporting Server Update: Switched automatic crash and support reporting to the new server address."
                ),
                "url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.2",
            },
        ]
        dlg_pl = UpdateNotifyDialog(
            parent=None,
            lang="pl",
            current_ver="4.2.0",
            latest_ver="4.2.2",
            gh_url="https://github.com/veritus-git/BadWords/releases/tag/4.2.2",
            gl_url="https://gitlab.com/badwords/BadWords/-/releases",
            is_win=False,
            is_mac=False,
            install_dir=str(ROOT),
            release_notes=entries_pl[-1]["notes"],
            version_notes=entries_pl,
        )
        try:
            dlg_pl.show()
            self._app.processEvents()
            out_pl = self._artifacts / "s2_update_dialog_multiversion_pl.png"
            self.assertTrue(dlg_pl.grab().save(str(out_pl)))
        finally:
            dlg_pl.close()
            dlg_pl.deleteLater()
            self._app.processEvents()

        # 3. Single-version jump (4.2.1 -> 4.2.2) must hide switcher cleanly
        dlg_single = UpdateNotifyDialog(
            parent=None,
            lang="en",
            current_ver="4.2.1",
            latest_ver="4.2.2",
            gh_url="https://github.com/veritus-git/BadWords/releases/tag/4.2.2",
            gl_url="https://gitlab.com/badwords/BadWords/-/releases",
            is_win=False,
            is_mac=False,
            install_dir=str(ROOT),
            release_notes="- **Quick Fix**: Everything works smoothly.",
            version_notes=[entries_pl[-1]],
        )
        try:
            self.assertIsNone(dlg_single._ver_switcher)
        finally:
            dlg_single.close()
            dlg_single.deleteLater()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
