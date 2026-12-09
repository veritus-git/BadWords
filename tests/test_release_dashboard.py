#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Tests for Session 6 (#024 Part 1):
- Reusable interactive localhost pre-release review dashboard (scripts/release_dashboard.py)
- Static template assets (scripts/release_dashboard/{index.html,styles.css,app.js})
- Website preview server (/preview/ + HTML/JS rewriting + traversal safety)
- All 3 decision actions (fast_approve, save_edits_and_approve, request_changes) & exit codes (0 / 2)
- Section before/after pairing & asset serving (scripts/capture_website_sections.py)
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import capture_website_sections  # noqa: E402
import release_dashboard  # noqa: E402


def _make_sample_png(path: Path, color: tuple[int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 180), color).save(path, format="PNG")
    return path


def _http_get(url: str) -> tuple[int, str, bytes]:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.headers.get("Content-Type", ""), resp.read()


def _http_post_json(url: str, payload: dict) -> tuple[int, dict]:
    raw = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class TestReleaseDashboard(unittest.TestCase):
    def _build_fixture(self, tmp: Path) -> tuple[Path, Path, Path]:
        website_dir = tmp / "website"
        (website_dir / "assets" / "css").mkdir(parents=True)
        (website_dir / "assets" / "js").mkdir(parents=True)
        (website_dir / "features").mkdir(parents=True)
        (website_dir / "index.html").write_text(
            '<!DOCTYPE html><html><head><link rel="stylesheet" href="/assets/css/styles.css?v=1">'
            '</head><body><a href="/features">Features</a><span data-bw-release-summary>Test summary.</span>'
            '<script src="/assets/js/main.js"></script></body></html>',
            encoding="utf-8",
        )
        (website_dir / "features" / "index.html").write_text(
            '<!DOCTYPE html><html><body><a href="/">Home</a><h1>Features</h1></body></html>',
            encoding="utf-8",
        )
        (website_dir / "assets" / "css" / "styles.css").write_text(
            "body { background: #0d0e10; }",
            encoding="utf-8",
        )
        (website_dir / "assets" / "js" / "main.js").write_text(
            "const target = '/download/windows';",
            encoding="utf-8",
        )

        diff_dir = tmp / "diff"
        before_png = _make_sample_png(diff_dir / "hero_before.png", (30, 30, 34))
        after_png = _make_sample_png(diff_dir / "hero_after.png", (22, 143, 77))

        input_json = tmp / "review_input.json"
        input_json.write_text(
            json.dumps(
                {
                    "version": "4.2.3",
                    "release_date": "2026-12-09",
                    "summary": "Reviewing v4.2.3 release channels and hero diff.",
                    "website_dir": str(website_dir),
                    "channels": [
                        {
                            "id": "github_release",
                            "label": "GitHub Release",
                            "target_file": "GitHub Release v4.2.3",
                            "format": "markdown",
                            "render_preview": True,
                            "content": "## Highlights\n- **Faster proxy** with `360p` default.",
                        },
                        {
                            "id": "app_release_notes",
                            "label": "In-App Update Dialog",
                            "target_file": "src/config/release_notes.json",
                            "format": "json",
                            "render_preview": True,
                            "content": json.dumps({"markdown": "- Fixed single-video proxy auto-start."}),
                        },
                        {
                            "id": "changelog_md",
                            "label": "CHANGELOG.md",
                            "target_file": "CHANGELOG.md",
                            "format": "markdown",
                            "content": "## [4.2.3] - 2026-12-09\n### Fixed\n- Proxy auto-start.",
                        },
                        {
                            "id": "website_news",
                            "label": "Website Summary",
                            "target_file": "website/index.html",
                            "format": "text",
                            "render_preview": False,
                            "content": "Fixed single-video proxy auto-start and Markdown release notes.",
                        },
                    ],
                    "sections": [
                        {
                            "id": "hero",
                            "title": "Hero Section",
                            "description": "Updated release pill and screenshot.",
                            "page_url": "/",
                            "before_image": str(before_png),
                            "after_image": str(after_png),
                            "initial_split": 50,
                        }
                    ],
                    "extra_cards": [
                        {
                            "id": "sanity_check",
                            "title": "Extra Checklist",
                            "kind": "checklist",
                            "editable": True,
                            "content": "All 11 locales verified.",
                            "items": ["11 locales synced", "No long dashes"],
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        output_json = tmp / "decision.json"
        return input_json, output_json, website_dir

    def test_static_files_have_no_long_dashes(self):
        files = [
            SCRIPTS_DIR / "release_dashboard.py",
            SCRIPTS_DIR / "capture_website_sections.py",
            SCRIPTS_DIR / "release_dashboard" / "index.html",
            SCRIPTS_DIR / "release_dashboard" / "styles.css",
            SCRIPTS_DIR / "release_dashboard" / "app.js",
        ]
        for fp in files:
            self.assertTrue(fp.is_file(), f"Missing {fp}")
            txt = fp.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", txt, f"Em dash found in {fp}")
            self.assertNotIn("\u2013", txt, f"En dash found in {fp}")

    def test_dashboard_serving_preview_and_all_decision_actions(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            input_json, output_json, _ = self._build_fixture(tmp)

            # 1. Serve dashboard + /preview/ + assets + fast_approve
            state, assets = release_dashboard.load_review_data(input_json, repo_root=REPO_ROOT)
            with release_dashboard.ReleaseReviewServer(
                state, assets, output_path=output_json, port=0
            ) as srv:
                code, ctype, body = _http_get(srv.url)
                self.assertEqual(code, 200)
                self.assertIn("text/html", ctype)
                html = body.decode("utf-8")
                self.assertIn("Szybkie zatwierdzenie całości", html)
                self.assertIn("Zapisz moje ręczne poprawki i zatwierdź", html)
                self.assertIn("Wyślij uwagi do poprawy", html)
                self.assertIn("/preview/", html)

                code, ctype, css_bytes = _http_get(srv.url + "dashboard-assets/styles.css")
                self.assertEqual(code, 200)
                self.assertIn("text/css", ctype)
                self.assertIn(b"#0d0e10", css_bytes)

                code, ctype, js_bytes = _http_get(srv.url + "dashboard-assets/app.js")
                self.assertEqual(code, 200)
                self.assertIn("javascript", ctype)
                self.assertIn(b"ba-handle", js_bytes)

                code, _, api_raw = _http_get(srv.url + "api/state")
                self.assertEqual(code, 200)
                api_state = json.loads(api_raw.decode("utf-8"))
                self.assertEqual(api_state["version"], "4.2.3")
                self.assertEqual(len(api_state["channels"]), 4)
                self.assertEqual(len(api_state["sections"]), 1)
                self.assertEqual(len(api_state["extra_cards"]), 1)

                before_url = api_state["sections"][0]["before_url"]
                after_url = api_state["sections"][0]["after_url"]
                self.assertTrue(before_url.startswith("/diff-assets/"))
                self.assertTrue(after_url.startswith("/diff-assets/"))
                c1, t1, b1 = _http_get(srv.url.rstrip("/") + before_url)
                self.assertEqual(c1, 200)
                self.assertIn("image/png", t1)
                self.assertTrue(b1.startswith(b"\x89PNG"))

                # /preview/ root, subpage, CSS, JS rewriting, and traversal block
                pc, _, pbody = _http_get(srv.preview_url)
                self.assertEqual(pc, 200)
                phtml = pbody.decode("utf-8")
                self.assertIn('href="/preview/assets/css/styles.css?v=1"', phtml)
                self.assertIn('href="/preview/features"', phtml)
                self.assertIn('src="/preview/assets/js/main.js"', phtml)

                sc, _, sbody = _http_get(srv.url + "preview/features")
                self.assertEqual(sc, 200)
                self.assertIn('href="/preview/"', sbody.decode("utf-8"))

                jc, _, jbody = _http_get(srv.url + "preview/assets/js/main.js")
                self.assertEqual(jc, 200)
                self.assertIn("/preview/download/windows", jbody.decode("utf-8"))

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    _http_get(srv.url + "preview/../../etc/passwd")
                self.assertEqual(ctx.exception.code, 404)

                # Invalid action returns 400
                bad_code, bad_resp = _http_post_json(srv.url + "api/decision", {"action": "nope"})
                self.assertEqual(bad_code, 400)
                self.assertFalse(bad_resp["ok"])

                # Fast approve keeps original_content even if edited_content differs
                ok_code, ok_resp = _http_post_json(
                    srv.url + "api/decision",
                    {
                        "action": "fast_approve",
                        "general_notes": "",
                        "channels": {
                            "github_release": {
                                "ok": True,
                                "edited_content": "SHOULD NOT APPLY ON FAST APPROVE",
                                "notes": "",
                            }
                        },
                        "sections": {"hero": {"ok": True, "notes": ""}},
                    },
                )
                self.assertEqual(ok_code, 200)
                self.assertTrue(ok_resp["ok"])
                decision, exit_code = srv.wait_for_decision(timeout=3.0)
                self.assertEqual(exit_code, 0)
                self.assertIsNotNone(decision)
                self.assertTrue(decision["approved"])
                self.assertFalse(decision["use_edited_texts"])
                self.assertEqual(
                    decision["channels"]["github_release"]["final_content"],
                    decision["channels"]["github_release"]["original_content"],
                )
                saved = json.loads(output_json.read_text(encoding="utf-8"))
                self.assertEqual(saved["action"], "fast_approve")

            # 2. Save manual edits & approve -> exit code 0, final_content == edited_content
            out_edits = tmp / "decision_edits.json"
            with release_dashboard.ReleaseReviewServer(state, assets, output_path=out_edits, port=0) as srv:
                res_code, _ = _http_post_json(
                    srv.url + "api/decision",
                    {
                        "action": "save_edits_and_approve",
                        "general_notes": "Ship after applying my tweak.",
                        "channels": {
                            "website_news": {
                                "ok": True,
                                "edited_content": "PO custom website copy for v4.2.3.",
                                "notes": "Updated phrasing manually.",
                            }
                        },
                        "sections": {"hero": {"ok": True, "notes": "Looks sharp."}},
                        "extra_cards": {
                            "sanity_check": {
                                "ok": True,
                                "edited_content": "11 locales + Windows verified.",
                                "notes": "",
                            }
                        },
                    },
                )
                self.assertEqual(res_code, 200)
                decision, exit_code = srv.wait_for_decision(timeout=3.0)
                self.assertEqual(exit_code, 0)
                self.assertTrue(decision["approved"])
                self.assertTrue(decision["use_edited_texts"])
                self.assertEqual(
                    decision["channels"]["website_news"]["final_content"],
                    "PO custom website copy for v4.2.3.",
                )
                self.assertTrue(decision["channels"]["website_news"]["modified"])
                self.assertEqual(
                    decision["extra_cards"]["sanity_check"]["final_content"],
                    "11 locales + Windows verified.",
                )

            # 3. Request changes -> exit code 2, approved=False, notes preserved
            out_rev = tmp / "decision_rev.json"
            with release_dashboard.ReleaseReviewServer(state, assets, output_path=out_rev, port=0) as srv:
                res_code, _ = _http_post_json(
                    srv.url + "api/decision",
                    {
                        "action": "request_changes",
                        "general_notes": "Please tighten changelog wording.",
                        "channels": {
                            "changelog_md": {
                                "ok": False,
                                "edited_content": "Suggested wording",
                                "notes": "Shorten bullet 1",
                            }
                        },
                        "sections": {"hero": {"ok": False, "notes": "Crop closer on waveform"}},
                    },
                )
                self.assertEqual(res_code, 200)
                decision, exit_code = srv.wait_for_decision(timeout=3.0)
                self.assertEqual(exit_code, 2)
                self.assertFalse(decision["approved"])
                self.assertEqual(decision["general_notes"], "Please tighten changelog wording.")
                self.assertEqual(decision["sections"]["hero"]["notes"], "Crop closer on waveform")
                self.assertEqual(decision["channels"]["changelog_md"]["notes"], "Shorten bullet 1")

    def test_cli_subprocess_exit_codes_0_and_2(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            input_json, output_json, _ = self._build_fixture(tmp)

            for action, expected_rc in (("fast_approve", 0), ("request_changes", 2)):
                out_file = tmp / f"cli_{action}.json"
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-u",
                        str(SCRIPTS_DIR / "release_dashboard.py"),
                        "--input",
                        str(input_json),
                        "--output",
                        str(out_file),
                        "--port",
                        "0",
                        "--timeout",
                        "15",
                    ],
                    cwd=str(REPO_ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                try:
                    dash_url = ""
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        if "Dashboard URL :" in line:
                            dash_url = line.split("Dashboard URL :", 1)[1].strip()
                            break
                    self.assertTrue(dash_url.startswith("http://127.0.0.1:"), f"Missing URL: {dash_url!r}")
                    code, resp = _http_post_json(dash_url + "api/decision", {"action": action})
                    self.assertEqual(code, 200)
                    self.assertTrue(resp["ok"])
                    rc = proc.wait(timeout=10)
                    self.assertEqual(rc, expected_rc)
                    self.assertTrue(out_file.is_file())
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)
                    if proc.stdout:
                        proc.stdout.close()
                    if proc.stderr:
                        proc.stderr.close()

    def test_pair_diff_directory_and_auto_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            _make_sample_png(tmp / "home_hero_before.png", (20, 20, 20))
            _make_sample_png(tmp / "home_hero_after.png", (22, 143, 77))
            sub_b = tmp / "before"
            sub_a = tmp / "after"
            _make_sample_png(sub_b / "pricing_card.png", (10, 10, 10))
            _make_sample_png(sub_a / "pricing_card.png", (40, 80, 60))

            paired = capture_website_sections.pair_diff_directory(tmp)
            ids = {s["id"]: s for s in paired}
            self.assertIn("home_hero", ids)
            self.assertIn("pricing_card", ids)
            self.assertEqual(ids["home_hero"]["page_url"], "/preview/")

        # Repo auto-defaults load cleanly
        default_state, _ = release_dashboard.load_review_data(None, repo_root=REPO_ROOT)
        self.assertTrue(default_state["version"])
        channel_ids = {c["id"] for c in default_state["channels"]}
        self.assertIn("github_release", channel_ids)
        self.assertIn("app_release_notes", channel_ids)
        self.assertIn("changelog_md", channel_ids)
        self.assertIn("website_news", channel_ids)


if __name__ == "__main__":
    unittest.main()
