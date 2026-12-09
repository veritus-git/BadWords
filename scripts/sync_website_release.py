#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Syncs website/ static HTML, #whats-new release card, changelog, download binary sizes,
UI screenshots (RAW -> lossless WebP via scripts/capture_ui.py), and sitemap.xml
with release metadata from src/config/app_constants.py and src/config/release_notes.json
(and optionally GitHub Releases API for live binary sizes).
"""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
WEBSITE_DIR = os.path.join(REPO_ROOT, "website")
APP_CONSTANTS = os.path.join(REPO_ROOT, "src", "config", "app_constants.py")
RELEASE_NOTES = os.path.join(REPO_ROOT, "src", "config", "release_notes.json")
CHANGELOG_MD = os.path.join(REPO_ROOT, "CHANGELOG.md")
CAPTURE_SCRIPT = os.path.join(REPO_ROOT, "scripts", "capture_ui.py")
GITHUB_API_LATEST = "https://api.github.com/repos/veritus-git/BadWords/releases/latest"

# Curated RAW 2K website screenshots generated from .dev_workspace/mockup_assets/demo.bws
WEBSITE_SCREENSHOT_SPECS: List[Tuple[str, List[str]]] = [
    (
        "hero-workspace.webp",
        [
            "--view", "editor", "--res", "1440p", "--scale", "145", "--dock-height", "380",
            "--left-panel", "script_analysis", "--right-panel", "main_panel",
            "--playhead", "18.4", "--zoom", "4.2", "--scroll-top", "--mode", "raw",
        ],
    ),
    (
        "transcript-canvas.webp",
        [
            "--view", "editor", "--res", "1440p", "--scale", "145", "--dock-height", "360",
            "--left-panel", "silence", "--right-panel", "main_panel",
            "--playhead", "18.2", "--zoom", "4.2", "--scroll-top", "--mode", "raw",
        ],
    ),
    (
        "waveform-timeline.webp",
        [
            "--view", "editor", "--res", "1440p", "--scale", "145", "--dock-height", "360",
            "--element", "audio_preview",
            "--playhead", "18.2", "--zoom", "4.2", "--word-bounds", "--mode", "raw",
        ],
    ),
    (
        "script-sbs.webp",
        ["--view", "side_by_side", "--res", "1440p", "--scroll-top", "--mode", "raw"],
    ),
    (
        "welcome-screen.webp",
        ["--view", "welcome", "--source-mode", "file", "--res", "1440p", "--mode", "raw"],
    ),
    (
        "welcome-resolve-bridge.webp",
        ["--view", "welcome", "--source-mode", "resolve", "--resolve-connected", "--res", "1440p", "--mode", "raw"],
    ),
    (
        "fast-silence.webp",
        ["--view", "welcome", "--fast-silence", "--res", "1440p", "--mode", "raw"],
    ),
    (
        "assembly-panel.webp",
        ["--view", "editor", "--res", "1440p", "--right-panel", "assembly", "--element", "panel_assembly", "--mode", "raw"],
    ),
    (
        "settings-dialog.webp",
        ["--view", "settings_general", "--res", "1440p", "--mode", "raw"],
    ),
    (
        "settings-davinci.webp",
        ["--view", "settings_davinci", "--res", "1440p", "--mode", "raw"],
    ),
    (
        "export-ogg-dialog.webp",
        ["--view", "export_dialog", "--res", "1440p", "--mode", "raw"],
    ),
]


def sanitize_ascii_dashes(text: str) -> str:
    return str(text or "").replace("\u2014", "-").replace("\u2013", "-")


def read_app_version() -> str:
    with open(APP_CONSTANTS, "r", encoding="utf-8") as fh:
        txt = fh.read()
    m = re.search(r'^_DEFAULT_VERSION\s*=\s*"([^"]+)"', txt, re.M)
    if not m:
        raise RuntimeError("Could not locate _DEFAULT_VERSION in src/config/app_constants.py")
    return m.group(1).lstrip("vV").strip()


def escape_html(s: str) -> str:
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _strip_inline_md(text: str) -> str:
    s = sanitize_ascii_dashes(text).strip()
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r"\1", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"\1", s)
    s = re.sub(r"`([^`\n]+)`", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def _inline_md_to_html(text: str, use_kbd_code: bool = True) -> str:
    """Renders safe inline HTML (stripping raw HTML, turning `code` into <code class="kbd">)."""
    raw = sanitize_ascii_dashes(text).strip()
    if not raw:
        return ""
    tokens: List[str] = []

    def _stash(frag: str) -> str:
        idx = len(tokens)
        tokens.append(frag)
        return f"\x00WTOK{idx}\x00"

    def _repl_code(m: re.Match) -> str:
        code_txt = escape_html(m.group(1).strip())
        if not code_txt:
            return ""
        if use_kbd_code:
            return _stash(f'<code class="kbd">{code_txt}</code>')
        return _stash(code_txt)

    raw = re.sub(r"`([^`\n]+)`", _repl_code, raw)
    raw = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: m.group(1).strip(), raw)
    escaped = escape_html(raw)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"<em>\1</em>", escaped)
    for idx, frag in enumerate(tokens):
        escaped = escaped.replace(f"\x00WTOK{idx}\x00", frag)
    return escaped


def _split_item_title_body(raw_item: str) -> Dict[str, str]:
    """
    Splits a bullet item into {'title': ..., 'body': ..., 'raw': ...}.
    Supports both '**Title:** body' / '**Title**: body' and 'Title: body'.
    """
    cleaned = sanitize_ascii_dashes(raw_item).strip()
    if not cleaned:
        return {"title": "", "body": "", "raw": ""}

    # Match **Title:** rest or **Title**: rest
    m_bold = re.match(r"^\*\*([^*\n:]+?)(?::)?\*\*\s*:?\s+(.+)$", cleaned)
    if m_bold:
        title = _strip_inline_md(m_bold.group(1)).rstrip(":")
        body = m_bold.group(2).strip()
        return {"title": title, "body": body, "raw": _strip_inline_md(cleaned)}

    # Match plain "Title: rest" lead
    m_plain = re.match(r"^([A-Za-z0-9][A-Za-z0-9 /+().&,'#_-]{2,72}):\s+(.+)$", cleaned)
    if m_plain and not m_plain.group(1).lower().startswith(("http", "https")):
        title = m_plain.group(1).strip()
        body = m_plain.group(2).strip()
        return {"title": title, "body": body, "raw": _strip_inline_md(cleaned)}

    return {"title": "", "body": cleaned, "raw": _strip_inline_md(cleaned)}


def _format_item_html(item: Dict[str, str], use_kbd_code: bool = True) -> str:
    title = item.get("title", "").strip()
    body = item.get("body", "").strip()
    if title and body:
        return f"<strong>{escape_html(title)}:</strong> {_inline_md_to_html(body, use_kbd_code=use_kbd_code)}"
    if body:
        return _inline_md_to_html(body, use_kbd_code=use_kbd_code)
    return escape_html(item.get("raw", ""))


def _parse_markdown_release(md_text: str) -> Tuple[str, str, List[Dict[str, str]]]:
    """
    Extracts (headline, prose_summary, bullet_items) from concise release Markdown.
    """
    clean = sanitize_ascii_dashes(md_text).strip()
    if not clean:
        return "", "", []

    headline = ""
    prose_parts: List[str] = []
    items: List[Dict[str, str]] = []

    for line in clean.splitlines():
        s = line.strip()
        if not s or re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            continue
        m_hdr = re.match(r"^#{1,3}\s+(.+)$", s)
        if m_hdr:
            hdr_txt = _strip_inline_md(m_hdr.group(1))
            if not headline and hdr_txt.lower() not in (
                "what's new", "whats new", "highlights", "changes", "fixes",
                "improvements", "fixes & improvements", "release notes",
            ):
                headline = hdr_txt
            continue
        if s.startswith(">"):
            continue
        m_bullet = re.match(r"^[-*•]\s+(.+)$", s) or re.match(r"^\d+\.\s+(.+)$", s)
        if m_bullet:
            # Skip indented sub-bullets if we want top-level highlights, or flatten cleanly
            if line.startswith(("  ", "\t")) and items:
                continue
            parsed_item = _split_item_title_body(m_bullet.group(1))
            if parsed_item["raw"]:
                items.append(parsed_item)
            continue
        if not items:
            prose_parts.append(_strip_inline_md(s))

    prose_summary = " ".join(p for p in prose_parts if p).strip()
    return headline, prose_summary, items


def make_short_summary(items_or_strings: Sequence[Any], max_len: int = 185) -> str:
    if not items_or_strings:
        return "stability, performance, and workflow improvements."

    # Normalize into dicts
    norm_items: List[Dict[str, str]] = []
    for entry in items_or_strings:
        if isinstance(entry, dict):
            norm_items.append(entry)
        else:
            norm_items.append(_split_item_title_body(str(entry)))

    # If multiple items have crisp titles, combine them cleanly when concise
    titles = [it["title"] for it in norm_items if it.get("title")]
    if len(titles) >= 2:
        joined = ", ".join(titles[:3])
        if len(titles) >= 4:
            joined = f"{', '.join(titles[:3])}, and {titles[3]}"
        cand = f"{joined}."
        if len(cand) <= max_len:
            return cand

    first = norm_items[0].get("raw") or norm_items[0].get("body") or ""
    first = first.strip()
    for sep in (";", "."):
        if sep in first:
            cand = first.split(sep, 1)[0].strip()
            if 24 <= len(cand) <= max_len:
                return cand + "."
    if len(first) <= max_len:
        return first if first.endswith(".") else first + "."
    trimmed = first[: max_len - 3].rsplit(" ", 1)[0].rstrip(",;:")
    return trimmed + "..."


def read_release_payload(release_notes_path: str = RELEASE_NOTES) -> Dict[str, Any]:
    """
    Loads release_notes.json and normalizes both the new Markdown format (`markdown` / `body`)
    and the legacy `changes` / `notes` string list.
    """
    if not release_notes_path or not os.path.isfile(release_notes_path):
        return {"headline": "", "summary": "", "items": []}

    with open(release_notes_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    if not isinstance(data, dict):
        return {"headline": "", "summary": "", "items": []}

    headline = sanitize_ascii_dashes(str(data.get("headline") or data.get("title") or "")).strip()
    explicit_summary = sanitize_ascii_dashes(str(data.get("summary") or "")).strip()

    md_raw = ""
    for key in ("markdown", "body"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            md_raw = val.strip()
            break

    items: List[Dict[str, str]] = []
    prose_summary = ""
    if md_raw:
        md_headline, prose_summary, items = _parse_markdown_release(md_raw)
        if not headline and md_headline:
            headline = md_headline

    if not items:
        raw_changes = data.get("changes") or data.get("notes") or []
        if isinstance(raw_changes, list):
            for c in raw_changes:
                parsed_item = _split_item_title_body(str(c))
                if parsed_item["raw"]:
                    items.append(parsed_item)

    summary = explicit_summary or prose_summary or make_short_summary(items)
    if summary and not summary.endswith((".", "!", "?")):
        summary += "."

    return {
        "headline": headline,
        "summary": summary,
        "items": items,
    }


def read_release_notes(release_notes_path: str = RELEASE_NOTES) -> List[str]:
    payload = read_release_payload(release_notes_path)
    return [it["raw"] for it in payload["items"] if it.get("raw")]


def is_prerelease_version(version: str) -> bool:
    """Returns True for any prerelease/beta tag (e.g. 4.2.0-beta, v4.2.0-rc.1, any tag with '-')."""
    clean = str(version or "").strip().lstrip("vV")
    return "-" in clean


def fetch_github_release(tag: str = "") -> dict:
    url = (
        f"https://api.github.com/repos/veritus-git/BadWords/releases/tags/{tag}"
        if tag
        else GITHUB_API_LATEST
    )
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "BadWords-Website-Sync",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {}


def extract_asset_sizes_mb(release_json: dict) -> dict:
    sizes = {}
    for asset in release_json.get("assets") or []:
        name = asset.get("name", "")
        size_b = asset.get("size", 0)
        if size_b > 0:
            sizes[name] = f"{size_b / (1024 * 1024):.1f} MB"
    return sizes


def update_changelog_html(
    version: str,
    iso_date: str,
    items: Sequence[Any],
    *,
    website_dir: str = WEBSITE_DIR,
    headline: str = "",
) -> bool:
    path = os.path.join(website_dir, "changelog", "index.html")
    if not os.path.isfile(path):
        return False
    with open(path, "r", encoding="utf-8") as fh:
        html = fh.read()
    major = version.split(".")[0] if version else "4"

    marker = '<div id="changelogList" class="mx-auto"'
    idx = html.find(marker)
    if idx == -1:
        raise RuntimeError("Could not find #changelogList in changelog/index.html")
    insert_at = html.find(">", idx) + 1
    list_section = html[insert_at:]

    # Skip injection if this exact version already has an article card inside #changelogList
    if (
        f'data-release-version="{version}"' in list_section
        or f">v{version} " in list_section
        or f">v{version}-" in list_section
    ):
        return False

    # Downgrade previous top card accent to standard card
    html = html.replace('class="card card-lg card-accent"', 'class="card card-lg"')

    norm_items: List[Dict[str, str]] = []
    for entry in list(items)[:5]:
        if isinstance(entry, dict):
            norm_items.append(entry)
        else:
            norm_items.append(_split_item_title_body(str(entry)))
    if not norm_items:
        norm_items = [{"title": "", "body": "Maintenance, stability, and quality improvements.", "raw": "Maintenance, stability, and quality improvements."}]

    bullets_html = "\n".join(
        f'            <li><span class="bullet-dot"></span><span>{_format_item_html(it, use_kbd_code=False)}</span></li>'
        for it in norm_items
    )
    card_title = sanitize_ascii_dashes(headline).strip() or "Release Update"
    new_card = (
        f'        <article class="card card-lg card-accent" data-release-major="{major}" data-release-version="{version}">\n'
        f'          <div class="flex flex-wrap items-center justify-between gap-2">\n'
        f'            <h2 class="h3-card" style="font-size:1.35rem;">v{version} - {escape_html(card_title)}</h2>\n'
        f'            <span class="mono-meta text-emerald">{iso_date}</span>\n'
        f'          </div>\n'
        f'          <ul class="bullet-list">\n'
        f'{bullets_html}\n'
        f'          </ul>\n'
        f'        </article>\n\n'
    )

    html = html[:insert_at] + "\n" + new_card + html[insert_at:]
    html = sanitize_ascii_dashes(html)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return True


def parse_changelog_md(changelog_md_path: str = CHANGELOG_MD) -> List[Dict[str, Any]]:
    """
    Parses Keep-a-Changelog sections (`## [X.Y.Z] - YYYY-MM-DD` or `## [1.0.0] - [1.0.2] - ...`)
    including `### Added / Changed / Fixed / Removed` groups and nested sub-bullets.
    """
    if not changelog_md_path or not os.path.isfile(changelog_md_path):
        return []
    with open(changelog_md_path, "r", encoding="utf-8") as fh:
        lines = fh.read().splitlines()

    entries: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    cur_group: Optional[Dict[str, Any]] = None

    def _ensure_group(title: str) -> Dict[str, Any]:
        nonlocal cur_group
        assert cur is not None
        for grp in cur["groups"]:
            if grp["title"] == title:
                cur_group = grp
                return grp
        grp = {"title": title, "items": []}
        cur["groups"].append(grp)
        cur_group = grp
        return grp

    for raw in lines:
        line = sanitize_ascii_dashes(raw).rstrip()
        s = line.strip()
        m_ver = re.match(r"^##\s+\[([^\]]+)\](?:\s*-\s*\[([^\]]+)\])?\s*-\s*(.+)$", s)
        if m_ver:
            if cur is not None:
                entries.append(cur)
            v1 = m_ver.group(1).strip().lstrip("vV")
            v2 = (m_ver.group(2) or "").strip().lstrip("vV")
            date_str = m_ver.group(3).strip()
            label = f"v{v1} - v{v2}" if v2 else f"v{v1}"
            major = v1.split(".")[0] if v1 and v1[0].isdigit() else "4"
            cur = {"version": v1, "label": label, "date": date_str, "major": major, "groups": []}
            cur_group = None
            continue
        if cur is None or not s:
            continue
        m_grp = re.match(r"^###\s+(.+)$", s)
        if m_grp:
            _ensure_group(m_grp.group(1).strip())
            continue
        m_li = re.match(r"^(\s*)[-*]\s+(.+)$", line)
        if m_li:
            grp = cur_group or _ensure_group("")
            indent = len(m_li.group(1).replace("\t", "  "))
            txt = m_li.group(2).strip()
            if indent >= 2 and grp["items"]:
                grp["items"][-1]["subitems"].append(txt)
            else:
                grp["items"].append({"text": txt, "subitems": []})

    if cur is not None:
        entries.append(cur)
    return entries


def sync_full_changelog_html(
    *,
    changelog_md_path: str = CHANGELOG_MD,
    website_dir: str = WEBSITE_DIR,
) -> bool:
    """Rebuilds `#changelogList` inside website/changelog/index.html 1:1 from CHANGELOG.md."""
    cl_html_path = os.path.join(website_dir, "changelog", "index.html")
    if not os.path.isfile(cl_html_path) or not os.path.isfile(changelog_md_path):
        return False
    entries = parse_changelog_md(changelog_md_path)
    if not entries:
        return False

    with open(cl_html_path, "r", encoding="utf-8") as fh:
        html = fh.read()

    marker = '<div id="changelogList"'
    start_idx = html.find(marker)
    if start_idx == -1:
        return False
    open_end = html.find(">", start_idx) + 1
    # Find matching closing </div> before </section>
    sec_end = html.find("</section>", open_end)
    if sec_end == -1:
        return False
    inner_end = html.rfind("</div>", open_end, sec_end)
    # Walk back one </div> for .container
    container_close = html.rfind("</div>", open_end, inner_end)
    if container_close == -1:
        return False

    cards_html: List[str] = []
    for idx, entry in enumerate(entries):
        accent = " card-accent" if idx == 0 else ""
        ver = entry["version"]
        major = entry["major"]
        blocks: List[str] = []
        for grp in entry["groups"]:
            if grp["title"]:
                blocks.append(
                    f'          <p class="eyebrow" style="margin-top:1rem;">{escape_html(grp["title"])}</p>'
                )
            lis: List[str] = []
            for item in grp["items"]:
                parsed_it = _split_item_title_body(item["text"])
                main_html = _format_item_html(parsed_it, use_kbd_code=True)
                sub_html = ""
                if item["subitems"]:
                    sub_lis = "\n".join(
                        f'                <li><span class="bullet-dot-muted"></span><span>{_inline_md_to_html(sub, use_kbd_code=True)}</span></li>'
                        for sub in item["subitems"]
                    )
                    sub_html = f'\n              <ul class="bullet-list" style="margin-top:0.45rem;">\n{sub_lis}\n              </ul>'
                lis.append(
                    f'            <li><span class="bullet-dot"></span><div><span>{main_html}</span>{sub_html}</div></li>'
                )
            blocks.append('          <ul class="bullet-list">\n' + "\n".join(lis) + "\n          </ul>")

        cards_html.append(
            f'        <article class="card card-lg{accent}" data-release-major="{escape_html(major)}" data-release-version="{escape_html(ver)}">\n'
            f'          <div class="flex flex-wrap items-center justify-between gap-2">\n'
            f'            <h2 class="h3-card" style="font-size:1.32rem;">{escape_html(entry["label"])}</h2>\n'
            f'            <span class="mono-meta text-emerald">{escape_html(entry["date"])}</span>\n'
            f'          </div>\n'
            + "\n".join(blocks)
            + "\n        </article>"
        )

    new_inner = "\n" + "\n\n".join(cards_html) + "\n        "
    updated = html[:open_end] + new_inner + html[container_close:]
    updated = sanitize_ascii_dashes(updated)
    if updated == html:
        return False
    with open(cl_html_path, "w", encoding="utf-8") as fh:
        fh.write(updated)
    return True


def _sync_release_list_html(html: str, items: List[Dict[str, str]]) -> str:
    """Updates `<ul ... data-bw-release-list>...</ul>` inside website/index.html."""
    if not items:
        return html
    li_blocks = []
    for it in items[:5]:
        li_blocks.append(
            "                <li>\n"
            "                  <span class=\"bullet-dot\"></span>\n"
            f"                  <span>{_format_item_html(it, use_kbd_code=True)}</span>\n"
            "                </li>"
        )
    replacement_inner = "\n" + "\n".join(li_blocks) + "\n              "
    return re.sub(
        r'(<ul\b[^>]*\bdata-bw-release-list\b[^>]*>)(.*?)(</ul>)',
        lambda m: f"{m.group(1)}{replacement_inner}{m.group(3)}",
        html,
        count=1,
        flags=re.S,
    )


def _sync_data_bw_version_tags(html: str, version: str) -> str:
    """Keeps data-bw-version and optional data-bw-tpl inner text synced."""
    html = re.sub(r'data-bw-version="[^"]*"', f'data-bw-version="{version}"', html)

    def _repl_tpl(m: re.Match) -> str:
        open_tag, tpl, close_tag = m.group(1), m.group(2), m.group(4)
        rendered = escape_html(tpl.replace("{ver}", version))
        return f"{open_tag}{rendered}{close_tag}"

    return re.sub(
        r'(<[^>]*\bdata-bw-version="[^"]*"[^>]*\bdata-bw-tpl="([^"]*)"[^>]*>)(.*?)(</[a-zA-Z0-9]+>)',
        _repl_tpl,
        html,
        flags=re.S,
    )


def convert_png_to_lossless_webp(png_path: Path, webp_path: Path) -> bool:
    """
    Converts PNG to lossless WebP (RGB when fully opaque, RGBA when transparent).
    Writes `webp_path` only when missing or decoded pixels differ. Returns True if written.
    """
    from PIL import Image

    with Image.open(png_path) as src:
        rgba = src.convert("RGBA")
        extrema = rgba.getextrema()
        has_alpha = extrema[3][0] < 255
        normalized = rgba if has_alpha else rgba.convert("RGB")
        new_mode = normalized.mode
        new_size = normalized.size
        new_bytes = normalized.tobytes()

        changed = True
        if webp_path.is_file():
            try:
                with Image.open(webp_path) as cur:
                    cur_norm = cur.convert(new_mode)
                    if cur_norm.size == new_size and cur_norm.tobytes() == new_bytes:
                        changed = False
            except Exception:
                changed = True

        if not changed:
            return False

        webp_path.parent.mkdir(parents=True, exist_ok=True)
        normalized.save(webp_path, "WEBP", lossless=True, quality=100, method=6)
        return True


def refresh_website_screenshots(
    *,
    website_dir: str = WEBSITE_DIR,
    capture_script: str = CAPTURE_SCRIPT,
    specs: Optional[Sequence[Tuple[str, List[str]]]] = None,
    force: bool = False,
) -> List[str]:
    """
    Generates all curated website RAW 2K screenshots via scripts/capture_ui.py,
    converts them to lossless WebP inside `website/assets/img/`, and returns
    the list of updated `.webp` filenames.
    """
    img_dir = Path(website_dir) / "assets" / "img"
    img_dir.mkdir(parents=True, exist_ok=True)
    target_specs = list(specs or WEBSITE_SCREENSHOT_SPECS)
    updated_files: List[str] = []

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["BADWORDS_DEV"] = "1"
    env["_BW_AUTO_HEAL_ATTEMPTED"] = "1"
    env["PYTHONPATH"] = os.path.join(REPO_ROOT, "src")

    with tempfile.TemporaryDirectory(prefix="bw_web_shots_") as tmpdir:
        for webp_name, extra_args in target_specs:
            tmp_png = Path(tmpdir) / f"{Path(webp_name).stem}.png"
            cmd = [sys.executable, capture_script, *extra_args, "--out", str(tmp_png)]
            proc = subprocess.run(cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True)
            if proc.returncode != 0 or not tmp_png.is_file():
                raise RuntimeError(
                    f"capture_ui.py failed for {webp_name} (rc={proc.returncode}): {proc.stderr or proc.stdout}"
                )
            dest_webp = img_dir / webp_name
            if force and dest_webp.is_file():
                dest_webp.unlink()
            if convert_png_to_lossless_webp(tmp_png, dest_webp):
                updated_files.append(webp_name)

    return updated_files


def bump_image_cache_tokens(website_dir: str, filenames: Sequence[str], token: str) -> int:
    """Updates `?v=<token>` on references to `filenames` inside website/**/*.html."""
    if not filenames or not token:
        return 0
    total_hits = 0
    escaped_names = [re.escape(name) for name in filenames]
    pattern = re.compile(rf'(/assets/img/(?:{"|".join(escaped_names)}))(\?v=[^"\'\s&<>]+)?')
    for path in sorted(glob.glob(os.path.join(website_dir, "**", "*.html"), recursive=True)):
        with open(path, "r", encoding="utf-8") as fh:
            html = fh.read()
        updated, count = pattern.subn(rf"\1?v={token}", html)
        if count:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(updated)
            total_hits += count
    return total_hits


def sync_all(
    version: str,
    iso_date: str,
    fetch_sizes: bool,
    bump_cache: str,
    *,
    website_dir: str = WEBSITE_DIR,
    release_notes_path: str = RELEASE_NOTES,
    refresh_screenshots: bool = False,
    force_screenshots: bool = False,
    changelog_title: str = "",
) -> Dict[str, Any]:
    if is_prerelease_version(version):
        raise ValueError(
            f"Hard block: refusing to overwrite production website with prerelease version '{version}'."
        )

    payload = read_release_payload(release_notes_path)
    items = payload["items"]
    summary_text = payload["summary"]
    headline = changelog_title or payload["headline"]

    dot_date = datetime.date.fromisoformat(iso_date).strftime("%d.%m.%Y")
    rel_json = fetch_github_release(f"v{version}") if fetch_sizes else {}
    if fetch_sizes and not rel_json:
        rel_json = fetch_github_release(version)
    if fetch_sizes and not rel_json:
        rel_json = fetch_github_release()
    if rel_json and rel_json.get("prerelease"):
        raise ValueError(
            f"Hard block: GitHub release '{rel_json.get('tag_name', version)}' has prerelease=true; refusing to overwrite production website."
        )
    sizes = extract_asset_sizes_mb(rel_json)

    # Refresh curated RAW -> lossless WebP screenshots first if requested
    updated_images: List[str] = []
    if refresh_screenshots or force_screenshots:
        updated_images = refresh_website_screenshots(
            website_dir=website_dir,
            force=force_screenshots,
        )

    cache_token = str(bump_cache or "").strip()
    if updated_images and not cache_token:
        cache_token = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M")

    # 1. Update HTML version strings, dates, #whats-new summary & list, binary sizes, and cache-busters
    _ver_core_re = re.compile(
        r"(?:(?<=v)|(?<![A-Za-z0-9_.]))4\.\d+\.\d+(?:-[0-9A-Za-z]+(?:\.[0-9A-Za-z]+)*)?(?![A-Za-z0-9_]|\.\d)"
    )
    _svg_path_re = re.compile(r'(\sd="[^"]*")')

    class _VerRe:
        """INVARIANT: version rewrite skips SVG path data (d="...") and consumes pre-release suffixes."""
        @staticmethod
        def sub(repl, text):
            parts = _svg_path_re.split(text)
            for i in range(0, len(parts), 2):
                parts[i] = _ver_core_re.sub(repl, parts[i])
            return "".join(parts)

    old_ver_re = _VerRe
    for path in sorted(glob.glob(os.path.join(website_dir, "**", "*.html"), recursive=True)):
        rel = os.path.relpath(path, website_dir)
        with open(path, "r", encoding="utf-8") as fh:
            html = fh.read()

        if rel == os.path.join("changelog", "index.html"):
            # Only update header/footer/meta references on changelog, keep historical cards intact
            head, sep, tail = html.partition('<div id="changelogList"')
            head = old_ver_re.sub(version, head)
            if sep:
                footer_idx = tail.find("<footer")
                if footer_idx != -1:
                    tail = tail[:footer_idx] + old_ver_re.sub(version, tail[footer_idx:])
                html = head + sep + tail
            else:
                html = head
        else:
            html = old_ver_re.sub(version, html)

        html = _sync_data_bw_version_tags(html, version)

        # Update Current Release date, summary, and bullet list on index.html
        if rel == "index.html":
            html = re.sub(
                r'(data-bw-release-date>)\d{2}\.\d{2}\.\d{4}(</span>)',
                rf"\g<1>{dot_date}\g<2>",
                html,
            )
            if summary_text:
                short_summary = escape_html(summary_text)
                html = re.sub(
                    r'(<span data-bw-release-summary>)(.*?)(</span>)',
                    rf"\g<1>{short_summary}\g<3>",
                    html,
                    flags=re.S,
                )
            if items:
                html = _sync_release_list_html(html, items)

        # Update download asset sizes when available from GitHub Release
        asset_targets = {
            "badwords-setup-windows.exe": ("windows", ""),
            "badwords-setup-macos": ("mac", " Universal"),
            "badwords-setup-linux": ("linux", " x64"),
        }
        for asset_name, (os_key, suffix) in asset_targets.items():
            if asset_name in sizes:
                html = re.sub(
                    rf'(data-bw-size="{os_key}"[^>]*>)[^<]*(</span>)',
                    rf"\g<1>v{version} - {sizes[asset_name]}{suffix}\g<2>",
                    html,
                )

        if bump_cache:
            # INVARIANT: match only /assets/*.css and /assets/*.js ending at a quote or ?v= (never .json).
            html = re.sub(
                r'((?:/assets/|assets/)[^"\'\s?]+?\.(?:css|js))(\?v=[^"\'\s&<>]+)?(?=["\'])',
                rf"\1?v={bump_cache}",
                html,
            )

        html = sanitize_ascii_dashes(html)
        assert "\u2014" not in html and "\u2013" not in html, f"Long dash in {rel}"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html)

    img_bumps = 0
    if updated_images and cache_token:
        img_bumps = bump_image_cache_tokens(website_dir, updated_images, cache_token)

    # 2. Keep website/changelog/index.html synced with CHANGELOG.md (or prepend new card)
    changelog_md_path = os.path.join(REPO_ROOT, "CHANGELOG.md")
    cl_entries = parse_changelog_md(changelog_md_path) if os.path.isfile(changelog_md_path) else []
    if any(e["version"] == version for e in cl_entries) and website_dir == WEBSITE_DIR:
        added_cl = sync_full_changelog_html(changelog_md_path=changelog_md_path, website_dir=website_dir)
    else:
        added_cl = update_changelog_html(
            version,
            iso_date,
            items,
            website_dir=website_dir,
            headline=headline,
        )

    # 3. Update sitemap.xml lastmod dates
    sm_path = os.path.join(website_dir, "sitemap.xml")
    if os.path.isfile(sm_path):
        with open(sm_path, "r", encoding="utf-8") as fh:
            sm = fh.read()
        sm = re.sub(r"<lastmod>\d{4}-\d{2}-\d{2}</lastmod>", f"<lastmod>{iso_date}</lastmod>", sm)
        with open(sm_path, "w", encoding="utf-8") as fh:
            fh.write(sm)

    print(
        f"Synced website to v{version} ({iso_date}) | changelog_added={added_cl} "
        f"| sizes={sizes or 'unchanged'} | images_updated={len(updated_images)} (refs_bumped={img_bumps})"
    )
    return {
        "version": version,
        "iso_date": iso_date,
        "changelog_added": added_cl,
        "sizes": sizes,
        "images_updated": updated_images,
        "image_refs_bumped": img_bumps,
    }


def main():
    parser = argparse.ArgumentParser(description="Sync BadWords website with release metadata and UI screenshots.")
    parser.add_argument("--version", default="", help="Override version (defaults to src/config/app_constants.py)")
    parser.add_argument("--date", default=datetime.date.today().isoformat(), help="Release ISO date YYYY-MM-DD")
    parser.add_argument("--fetch-sizes", action="store_true", help="Fetch installer binary sizes from GitHub API")
    parser.add_argument("--no-fetch-sizes", action="store_true", help="Do not query GitHub API for binary sizes")
    parser.add_argument("--bump-cache", default="", help="Optional CSS/JS/image ?v= cache token")
    parser.add_argument("--no-bump-cache", action="store_true", help="Disable CSS/JS ?v= cache token bump")
    parser.add_argument("--website-dir", default="", help="Override website/ directory")
    parser.add_argument("--release-notes", default="", help="Override path to release_notes.json")
    parser.add_argument("--changelog-title", default="", help="Optional title suffix for changelog/index.html card")
    parser.add_argument(
        "--refresh-screenshots",
        action="store_true",
        help="Re-render curated RAW 2K UI screenshots via scripts/capture_ui.py -> lossless WebP and bump ?v= on changed images",
    )
    parser.add_argument(
        "--force-screenshots",
        action="store_true",
        help="Force overwrite all curated website WebP screenshots and bump ?v= tokens",
    )
    args = parser.parse_args()

    ver = args.version.lstrip("vV").strip() if args.version else read_app_version()
    if is_prerelease_version(ver):
        print(
            f"[BLOCKED] Refusing to sync production website with prerelease version '{ver}'.",
            file=sys.stderr,
        )
        sys.exit(2)

    fetch_sizes = bool(args.fetch_sizes and not args.no_fetch_sizes)
    bump_cache = "" if args.no_bump_cache else args.bump_cache
    website_dir = os.path.abspath(args.website_dir) if args.website_dir else WEBSITE_DIR
    rn_path = os.path.abspath(args.release_notes) if args.release_notes else RELEASE_NOTES

    try:
        sync_all(
            ver,
            args.date,
            fetch_sizes,
            bump_cache,
            website_dir=website_dir,
            release_notes_path=rn_path,
            refresh_screenshots=args.refresh_screenshots,
            force_screenshots=args.force_screenshots,
            changelog_title=args.changelog_title,
        )
    except ValueError as exc:
        print(f"[BLOCKED] {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
