#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Tests for Session 4 (#026 Part 1):
- docs/guide/ & docs/technical/ structure, frontmatter, and link integrity
- Deterministic scripts/build_website_docs.py compilation to website/docs/index.html + WebP
- Search UI, anchors, lightbox, cache-busting, zero long dashes, and README.md link/copy checks
- .github/workflows/sync-docs.yml workflow triggers and outputs
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_website_docs  # noqa: E402


_MD_LINK_RE = re.compile(r'\[[^\]]*\]\(([^)]+)\)')
_HTML_SRC_HREF_RE = re.compile(r'(?:src|href)="([^"]+)"')


def _local_targets_from_markdown(text: str):
    targets = []
    for raw in _MD_LINK_RE.findall(text) + _HTML_SRC_HREF_RE.findall(text):
        t = raw.strip().split()[0]
        if not t or t.startswith(("#", "http://", "https://", "mailto:", "data:")):
            continue
        path_only = t.split("#", 1)[0].split("?", 1)[0]
        if path_only:
            targets.append(path_only)
    return targets


class TestDocsSyncBuilder(unittest.TestCase):
    def test_guide_and_technical_structure_and_no_long_dashes(self):
        guide_dir = REPO_ROOT / "docs" / "guide"
        tech_dir = REPO_ROOT / "docs" / "technical"
        self.assertTrue((guide_dir / "README.md").is_file())
        self.assertTrue((tech_dir / "README.md").is_file())
        self.assertTrue((tech_dir / "01-architecture-and-data-flow.md").is_file())

        chapters = build_website_docs.load_chapters(guide_dir)
        self.assertEqual(len(chapters), 12)
        self.assertEqual(chapters[0].slug, "quickstart")
        self.assertEqual(chapters[1].slug, "installation")
        self.assertEqual(chapters[-1].slug, "troubleshooting")

        for md_path in list(guide_dir.glob("*.md")) + list(tech_dir.glob("*.md")):
            content = md_path.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", content, f"Em dash found in {md_path}")
            self.assertNotIn("\u2013", content, f"En dash found in {md_path}")
            if md_path.parent == guide_dir and md_path.name != "README.md":
                self.assertFalse(
                    content.lstrip().startswith("---"),
                    f"Use invisible <!-- doc-meta: ... --> instead of YAML frontmatter in {md_path}",
                )
                self.assertIn("<!--\ndoc-meta:", content, f"Missing doc-meta comment in {md_path}")
                self.assertRegex(content, r"(?m)^# \d+\. ", f"Missing top H1 heading in {md_path}")
            for rel_target in _local_targets_from_markdown(content):
                resolved = (md_path.parent / rel_target).resolve()
                self.assertTrue(
                    resolved.exists(),
                    f"Broken relative link '{rel_target}' in {md_path} -> {resolved}",
                )

    def test_deterministic_build_and_transformations_in_temp_dir(self):
        tmp = Path(tempfile.mkdtemp(prefix="bw_docs_test_"))
        try:
            gdir = tmp / "guide"
            gdir.mkdir(parents=True)
            img_src = tmp / "sample_ui.png"
            Image.new("RGB", (640, 360), (22, 156, 86)).save(img_src)

            (gdir / "01-start.md").write_text(
                "---\n"
                "title: Start Here\n"
                "nav_title: 1. Start Here\n"
                "slug: start-here\n"
                "keywords: intro quickstart\n"
                "order: 1\n"
                "---\n\n"
                "Read [Next Step](02-next.md) or visit [Download](https://badwords.dev/download).\n\n"
                "> [!NOTE]\n"
                "> **Safe:** Nothing is overwritten.\n\n"
                "## Subheading Here\n\n"
                "- **1 - Red** for filler words\n"
                "- Press <kbd>Space</kbd>\n\n"
                "![Sample UI](../sample_ui.png)\n",
                encoding="utf-8",
            )
            (gdir / "02-next.md").write_text(
                "---\n"
                "title: Next Step\n"
                "nav_title: 2. Next Step\n"
                "slug: next-step\n"
                "keywords: table shortcuts\n"
                "order: 2\n"
                "---\n\n"
                "| Key | Action |\n"
                "| :--- | :--- |\n"
                "| `C` | Scrub |\n",
                encoding="utf-8",
            )

            out_html = tmp / "website" / "docs" / "index.html"
            out_img = tmp / "website" / "assets" / "img" / "docs"
            out_img.mkdir(parents=True)
            (out_img / "stale-orphan.webp").write_bytes(b"stale")

            res1 = build_website_docs.build_docs_html(
                guide_dir=gdir,
                out_html=out_html,
                out_img_dir=out_img,
                version_override="4.2.2",
            )
            html1 = out_html.read_text(encoding="utf-8")
            webp_path = out_img / "sample_ui.webp"
            self.assertTrue(webp_path.is_file())
            self.assertFalse((out_img / "stale-orphan.webp").exists())
            webp_bytes1 = webp_path.read_bytes()

            # Second run must be byte-for-byte deterministic
            res2 = build_website_docs.build_docs_html(
                guide_dir=gdir,
                out_html=out_html,
                out_img_dir=out_img,
                version_override="4.2.2",
            )
            self.assertEqual(res1["sections"], 2)
            self.assertEqual(res2["images"], 1)
            self.assertEqual(out_html.read_text(encoding="utf-8"), html1)
            self.assertEqual(webp_path.read_bytes(), webp_bytes1)

            self.assertIn('href="#next-step"', html1)
            self.assertIn('href="/download"', html1)
            self.assertIn('<div class="docs-callout">', html1)
            self.assertNotIn("[!NOTE]", html1)
            self.assertIn('<h3 id="start-here-subheading-here">Subheading Here</h3>', html1)
            self.assertIn('<span class="badge-red">1 - Red</span>', html1)
            self.assertIn('<span class="kbd">Space</span>', html1)
            self.assertIn('<table class="compare-table"', html1)
            self.assertIn('data-lightbox-src="/assets/img/docs/sample_ui.webp?v=', html1)
            self.assertIn('style="max-width:640px;"', html1)
            self.assertIn('All 2 sections - press / to search', html1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_generated_website_docs_matches_guide_and_preserves_ui_contracts(self):
        out_html = REPO_ROOT / "website" / "docs" / "index.html"
        self.assertTrue(out_html.is_file())
        html = out_html.read_text(encoding="utf-8")

        self.assertNotIn("\u2014", html)
        self.assertNotIn("\u2013", html)
        self.assertIn('id="docsSearchInput"', html)
        self.assertIn('id="docsSearchClear"', html)
        self.assertIn('id="docsSearchMeta"', html)
        self.assertIn('id="docsEmptyState"', html)
        self.assertIn('id="lightboxModal"', html)
        self.assertIn('All 12 sections - press / to search', html)
        self.assertIn('/assets/css/styles.css?v=', html)
        self.assertIn('/assets/js/main.js?v=', html)

        # Verify all 12 anchors in .docs-nav exist as section ids with data-keywords
        chapters = build_website_docs.load_chapters(REPO_ROOT / "docs" / "guide")
        for ch in chapters:
            self.assertIn(f'href="#{ch.slug}"', html)
            self.assertIn(f'<section id="{ch.slug}" data-keywords="', html)

        # PO Decision #7: 5 installer options + Developer D tip in docs, no terminal curl/iex in /docs
        self.assertIn("[1] Fresh Install / Update", html)
        self.assertIn("[5] Uninstall BadWords", html)
        self.assertIn("Developer tip", html)
        self.assertIn("badwords.dev/docs", html)
        self.assertNotIn("badwords.dev/raw/", html)
        self.assertNotIn("q5_0", html)

        # Verify every /assets/img/docs/*.webp referenced exists on disk
        for m in re.findall(r'/assets/img/docs/([a-zA-Z0-9._-]+\.webp)\?v=[0-9a-f]+', html):
            self.assertTrue((REPO_ROOT / "website" / "assets" / "img" / "docs" / m).is_file(), m)

    def test_readme_links_voice_and_fresh_facts(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("\u2014", readme)
        self.assertNotIn("\u2013", readme)
        self.assertNotIn("q5_0", readme)
        self.assertNotIn("3.2.4 broke", readme)
        self.assertNotIn("PyAV update", readme)
        self.assertNotIn('width="100%"', readme)
        self.assertNotIn("SEARCHABLE_DOCS", readme)
        self.assertNotIn("Automatically synced 1:1", readme)
        self.assertIn("This project started completely randomly", readme)
        self.assertIn("docs/guide/README.md", readme)
        self.assertIn("docs/technical/README.md", readme)
        self.assertIn("badwords.dev/docs", readme)
        self.assertIn("irm \"https://badwords.dev/raw/windows\" | iex", readme)

        # Solo-dev voice check in prose (strip URLs/code blocks)
        prose = re.sub(r"```.*?```", "", readme, flags=re.S)
        prose = re.sub(r"https?://\S+", "", prose)
        self.assertIsNone(re.search(r"\b(we|our|us)\b", prose, re.I), "Avoid we/our/us in README prose")

        # Every local file/image reference in README.md must exist
        for rel_target in _local_targets_from_markdown(readme):
            resolved = (REPO_ROOT / rel_target).resolve()
            self.assertTrue(resolved.exists(), f"Broken local target in README.md: {rel_target}")

    def test_sync_docs_workflow_present(self):
        wf_path = REPO_ROOT / ".github" / "workflows" / "sync-docs.yml"
        self.assertTrue(wf_path.is_file())
        wf = wf_path.read_text(encoding="utf-8")
        self.assertIn("docs/guide/**", wf)
        self.assertIn("scripts/build_website_docs.py", wf)
        self.assertIn("website/docs/index.html", wf)

    def test_check_flag_is_strictly_read_only(self):
        import subprocess

        tmp = Path(tempfile.mkdtemp(prefix="bw_docs_check_"))
        try:
            gdir = tmp / "guide"
            gdir.mkdir(parents=True)
            img_src = tmp / "shot.png"
            Image.new("RGB", (320, 180), (22, 156, 86)).save(img_src)
            (gdir / "01-start.md").write_text(
                "<!--\ndoc-meta:\n  title: Start\n  nav_title: 1. Start\n  slug: start\n  keywords: start\n  order: 1\n-->\n\n"
                "# 1. Start\n\nHello.\n\n![Shot](../shot.png)\n",
                encoding="utf-8",
            )
            out_html = tmp / "website" / "docs" / "index.html"
            out_img = tmp / "website" / "assets" / "img" / "docs"
            out_html.parent.mkdir(parents=True)
            stale_html = "<html>stale</html>"
            out_html.write_text(stale_html, encoding="utf-8")

            cmd = [
                sys.executable,
                str(SCRIPTS_DIR / "build_website_docs.py"),
                "--guide-dir", str(gdir),
                "--out", str(out_html),
                "--img-dir", str(out_img),
                "--version", "4.2.2",
                "--bump-cache", "testtok",
                "--check",
            ]
            p_stale = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual(p_stale.returncode, 1)
            # Must NOT mutate out_html or create out_img on disk in --check mode
            self.assertEqual(out_html.read_text(encoding="utf-8"), stale_html)
            self.assertFalse(out_img.exists())

            # Real build writes HTML + WebP, after which --check must pass cleanly
            p_build = subprocess.run(cmd[:-1], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual(p_build.returncode, 0, p_build.stderr)
            p_ok = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual(p_ok.returncode, 0, p_ok.stderr)

            # Adding an orphan WebP must fail --check without deleting the orphan
            orphan = out_img / "orphan.webp"
            orphan.write_bytes(b"orphan")
            p_orphan = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual(p_orphan.returncode, 1)
            self.assertTrue(orphan.is_file())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
