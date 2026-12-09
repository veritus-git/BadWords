#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Tests for Session 8 (#024 part 2b + Crash #031):
- Crash #031: PreferencesMixin.txt(key, default=None, **kwargs) positional fallback & en fallback
- scripts/sync_website_release.py:
  - Parses both new concise Markdown release_notes.json and legacy changes list
  - Updates website/index.html (#whats-new list, summary, date, data-bw-version, data-bw-tpl)
  - Prepends structured card in website/changelog/index.html
  - Lossless WebP screenshot conversion (pixel-diff skip) and ?v= cache-buster bumping
  - Hard-blocks prerelease (-beta, -rc) versions
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = REPO_ROOT / "scripts"
for p in (str(SRC_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

import sync_website_release  # noqa: E402
from engine.preferences import PreferencesMixin  # noqa: E402


class _DummyEngine(PreferencesMixin):
    def __init__(self, lang: str = "en"):
        self.os_doc = MagicMock()
        self.os_doc.settings = {"gui_lang": lang}

    def load_preferences(self):
        return {"gui_lang": "en"}


class TestWebsiteReleaseSyncAndCrash031(unittest.TestCase):
    def test_crash_031_preferences_mixin_txt_accepts_positional_default_and_kwargs(self):
        eng_en = _DummyEngine("en")
        # Exact call pattern from audio_engine.py:1390 that caused TypeError in #031
        msg = eng_en.txt(
            "err_resolve_render_failed",
            "DaVinci Resolve could not render audio from the timeline.",
        )
        self.assertIn("DaVinci Resolve", msg)
        self.assertNotEqual(msg, "err_resolve_render_failed")

        # Unknown key falls back to positional default instead of raw key
        fallback = eng_en.txt("nonexistent_key_xyz", "Clean fallback message")
        self.assertEqual(fallback, "Clean fallback message")

        # Missing key in non-English locale still supports kwargs formatting
        eng_pl = _DummyEngine("pl")
        formatted = eng_pl.txt("nonexistent_fmt_{n}", "Item {n}", n=3)
        self.assertEqual(formatted, "Item 3")
        pl_render = eng_pl.txt("err_resolve_render_failed", "fallback")
        self.assertIn("DaVinci Resolve", pl_render)

    def test_sync_website_release_updates_whats_new_markdown_and_changelog(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            wdir = tmp / "website"
            (wdir / "changelog").mkdir(parents=True)
            (wdir / "download" / "windows").mkdir(parents=True)
            (wdir / "assets" / "img").mkdir(parents=True)

            (wdir / "index.html").write_text(
                '<!DOCTYPE html><html><head>'
                '<link rel="stylesheet" href="/assets/css/styles.css?v=old1">'
                '<script type="application/ld+json">{"softwareVersion":"4.2.2"}</script>'
                '</head><body>'
                '<span data-bw-version="4.2.2" data-bw-tpl="v{ver} - MIT Open Source">v4.2.2 - MIT Open Source</span>'
                '<h2 data-bw-version="4.2.2" data-bw-tpl="Latest Release: v{ver}">Latest Release: v4.2.2</h2>'
                '<span class="mono-meta">Released <span data-bw-release-date>07.12.2026</span></span>'
                '<p><span data-bw-release-summary>Old summary.</span></p>'
                '<ul class="release-list" data-bw-release-list>'
                '<li><span class="bullet-dot"></span><span>Old bullet.</span></li>'
                '</ul>'
                '<img src="/assets/img/hero-workspace.webp?v=old1" />'
                '<p>Stored locally in <code class="kbd">user.json</code>.</p>'
                '<script src="/assets/js/main.js?v=old1"></script>'
                '</body></html>',
                encoding="utf-8",
            )
            (wdir / "changelog" / "index.html").write_text(
                '<!DOCTYPE html><html><head><title>Changelog v4.2.2</title></head><body>'
                '<div id="changelogList" class="mx-auto">'
                '<article class="card card-lg card-accent" data-release-major="4" data-release-version="4.2.2">'
                '<h2>v4.2.2 - Old</h2></article>'
                '</div><footer><span>BadWords v4.2.2 - MIT Open Source</span></footer></body></html>',
                encoding="utf-8",
            )
            (wdir / "download" / "windows" / "index.html").write_text(
                '<span data-bw-size="windows">v4.2.2 - 10.6 MB</span>',
                encoding="utf-8",
            )
            (wdir / "sitemap.xml").write_text(
                "<urlset><url><lastmod>2026-12-07</lastmod></url></urlset>",
                encoding="utf-8",
            )

            rn_file = tmp / "release_notes.json"
            rn_file.write_text(
                json.dumps(
                    {
                        "headline": "File Mode Proxy, Markdown Notes & Resolve Crash Fix",
                        "summary": "Automatic proxy start for single local videos, formatted Markdown update notes, and a Resolve render crash fix.",
                        "markdown": (
                            "## Highlights\n"
                            "- **Single-Video Proxy Auto-Start:** Single local videos now start generating proxies automatically based on your `Settings` threshold.\n"
                            "- **Markdown Release Notes & Version Switcher:** Browse skipped updates with `< v4.2.3 >` and read clean formatted notes.\n"
                            "- **DaVinci Resolve Render Crash Fix:** Cancelled or failed Resolve audio renders now show a clear message instead of crashing.\n"
                            "- **Fresh Guide & Website:** Updated the user guide and website with clearer workflows and 2K screenshots.\n"
                        ),
                        "changes": [
                            "Single-Video Proxy Auto-Start: Fallback item.",
                        ],
                    }
                ),
                encoding="utf-8",
            )

            res = sync_website_release.sync_all(
                "4.2.3",
                "2026-12-09",
                fetch_sizes=False,
                bump_cache="20261209b",
                website_dir=str(wdir),
                release_notes_path=str(rn_file),
            )
            self.assertEqual(res["version"], "4.2.3")
            self.assertTrue(res["changelog_added"])

            idx_html = (wdir / "index.html").read_text(encoding="utf-8")
            self.assertIn('data-bw-version="4.2.3"', idx_html)
            self.assertIn("Latest Release: v4.2.3", idx_html)
            self.assertIn("v4.2.3 - MIT Open Source", idx_html)
            self.assertIn("<span data-bw-release-date>09.12.2026</span>", idx_html)
            self.assertIn("Automatic proxy start for single local videos", idx_html)
            self.assertIn("<strong>Single-Video Proxy Auto-Start:</strong>", idx_html)
            self.assertIn('<code class="kbd">Settings</code>', idx_html)
            self.assertIn("<strong>DaVinci Resolve Render Crash Fix:</strong>", idx_html)
            self.assertNotIn("Old bullet.", idx_html)
            self.assertIn("styles.css?v=20261209b", idx_html)
            self.assertIn("main.js?v=20261209b", idx_html)
            self.assertIn('<code class="kbd">user.json</code>', idx_html)
            self.assertNotIn("user.js?v=", idx_html)

            cl_html = (wdir / "changelog" / "index.html").read_text(encoding="utf-8")
            self.assertIn('data-release-version="4.2.3"', cl_html)
            self.assertIn("v4.2.3 - File Mode Proxy, Markdown Notes &amp; Resolve Crash Fix", cl_html)
            self.assertIn("<strong>Single-Video Proxy Auto-Start:</strong>", cl_html)
            self.assertIn('class="card card-lg" data-release-major="4" data-release-version="4.2.2"', cl_html)

            sm_xml = (wdir / "sitemap.xml").read_text(encoding="utf-8")
            self.assertIn("<lastmod>2026-12-09</lastmod>", sm_xml)

    def test_sync_website_release_supports_legacy_changes_list_and_blocks_prerelease(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rn_file = tmp / "legacy.json"
            rn_file.write_text(
                json.dumps(
                    {
                        "changes": [
                            "Fast Proxy Progress: Smoother progress updates.",
                            "Bridge Import Fix: Keeps imported timelines intact.",
                        ]
                    }
                ),
                encoding="utf-8",
            )
            payload = sync_website_release.read_release_payload(str(rn_file))
            self.assertEqual(len(payload["items"]), 2)
            self.assertEqual(payload["items"][0]["title"], "Fast Proxy Progress")
            self.assertIn("Fast Proxy Progress, Bridge Import Fix.", payload["summary"])

        with self.assertRaises(ValueError):
            sync_website_release.sync_all("4.2.3-rc.1", "2026-12-09", fetch_sizes=False, bump_cache="")

    def test_lossless_webp_conversion_and_image_cache_busting(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            wdir = tmp / "website"
            img_dir = wdir / "assets" / "img"
            img_dir.mkdir(parents=True)
            html_path = wdir / "index.html"
            html_path.write_text(
                '<img src="/assets/img/hero-workspace.webp?v=old" />'
                '<img src="/assets/img/settings-dialog.webp" />',
                encoding="utf-8",
            )

            png1 = tmp / "hero.png"
            png2 = tmp / "settings.png"
            Image.new("RGB", (64, 36), (22, 143, 77)).save(png1, "PNG")
            Image.new("RGBA", (64, 36), (20, 22, 24, 255)).save(png2, "PNG")

            webp1 = img_dir / "hero-workspace.webp"
            webp2 = img_dir / "settings-dialog.webp"

            # First write returns True; second identical image skips write (returns False)
            self.assertTrue(sync_website_release.convert_png_to_lossless_webp(png1, webp1))
            self.assertFalse(sync_website_release.convert_png_to_lossless_webp(png1, webp1))
            self.assertTrue(sync_website_release.convert_png_to_lossless_webp(png2, webp2))
            with Image.open(webp2) as im:
                self.assertEqual(im.mode, "RGB")

            # Changing pixels triggers rewrite
            Image.new("RGB", (64, 36), (40, 180, 90)).save(png1, "PNG")
            self.assertTrue(sync_website_release.convert_png_to_lossless_webp(png1, webp1))

            hits = sync_website_release.bump_image_cache_tokens(
                str(wdir), ["hero-workspace.webp"], "20261209c"
            )
            self.assertEqual(hits, 1)
            out_html = html_path.read_text(encoding="utf-8")
            self.assertIn('/assets/img/hero-workspace.webp?v=20261209c', out_html)
            self.assertIn('/assets/img/settings-dialog.webp"', out_html)


if __name__ == "__main__":
    unittest.main()
