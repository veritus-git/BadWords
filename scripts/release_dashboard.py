#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Reusable interactive localhost pre-release review dashboard for BadWords.

Serves:
  - /                    Interactive review dashboard (release notes, sliders, approvals)
  - /preview/            Full local static preview of website/
  - /api/state           Normalized review data JSON
  - /api/decision        POST endpoint receiving PO decision + edits + notes
  - /diff-assets/<id>    Registered before/after local image assets

Exit codes:
  0 = Approved (fast_approve or save_edits_and_approve)
  2 = Revision requested (request_changes)
  1 = Error / interrupted before decision
"""

from __future__ import annotations

import argparse
import datetime
import http.server
import json
import mimetypes
import os
import re
import signal
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


REPO_ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_ASSETS_DIR = Path(__file__).resolve().parent / "release_dashboard"
DEFAULT_OUTPUT_PATH = REPO_ROOT / ".dev_workspace" / "release_review_decision.json"
DEFAULT_WEBSITE_DIR = REPO_ROOT / "website"

VALID_ACTIONS = ("fast_approve", "save_edits_and_approve", "request_changes")

_WEBSITE_PASSTHROUGH_PREFIXES = (
    "/assets/",
    "/features",
    "/compare",
    "/davinci-resolve",
    "/docs",
    "/changelog",
    "/download",
    "/privacy",
    "/favicon.ico",
    "/site.webmanifest",
    "/robots.txt",
    "/sitemap.xml",
)


def sanitize_ascii_dashes(text: str) -> str:
    return str(text or "").replace("\u2014", "-").replace("\u2013", "-")


def _read_app_version(repo_root: Path) -> str:
    app_const = repo_root / "src" / "config" / "app_constants.py"
    if not app_const.is_file():
        return "0.0.0"
    txt = app_const.read_text(encoding="utf-8")
    m = re.search(r'^_DEFAULT_VERSION\s*=\s*"([^"]+)"', txt, re.M)
    return m.group(1).lstrip("vV").strip() if m else "0.0.0"


def _extract_top_changelog_section(changelog_path: Path) -> str:
    if not changelog_path.is_file():
        return ""
    lines = changelog_path.read_text(encoding="utf-8").splitlines()
    start_idx = None
    for idx, line in enumerate(lines):
        if line.startswith("## ["):
            start_idx = idx
            break
    if start_idx is None:
        return ""
    out = [lines[start_idx]]
    for line in lines[start_idx + 1 :]:
        if line.startswith("## ["):
            break
        out.append(line)
    return "\n".join(out).strip()


def _extract_website_summary(website_dir: Path) -> str:
    idx_path = website_dir / "index.html"
    if not idx_path.is_file():
        return ""
    html = idx_path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"<span\s+data-bw-release-summary>(.*?)</span>", html, re.S)
    if not m:
        return ""
    return re.sub(r"\s+", " ", m.group(1)).strip()


def _find_latest_devlog(repo_root: Path) -> Tuple[str, str]:
    devlogs_dir = repo_root / "devlogs"
    if not devlogs_dir.is_dir():
        return "", ""
    posts = sorted(devlogs_dir.glob("*/post.md"), key=lambda p: p.parent.name, reverse=True)
    if not posts:
        return "", ""
    rel = str(posts[0].relative_to(repo_root)).replace("\\", "/")
    return rel, posts[0].read_text(encoding="utf-8")


def build_default_review_data(
    repo_root: Path = REPO_ROOT,
    website_dir: Optional[Path] = None,
    diff_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Builds baseline release review data directly from repository files."""
    wdir = (website_dir or (repo_root / "website")).resolve()
    version = _read_app_version(repo_root)
    today = datetime.date.today().isoformat()

    rn_path = repo_root / "src" / "config" / "release_notes.json"
    rn_raw = rn_path.read_text(encoding="utf-8") if rn_path.is_file() else ""
    if rn_raw:
        try:
            parsed_rn = json.loads(rn_raw)
            if isinstance(parsed_rn, dict) and isinstance(parsed_rn.get("markdown"), str):
                app_notes_content = parsed_rn["markdown"].strip()
            else:
                app_notes_content = rn_raw.strip()
        except Exception:
            app_notes_content = rn_raw.strip()
    else:
        app_notes_content = ""

    changelog_top = _extract_top_changelog_section(repo_root / "CHANGELOG.md")
    website_summary = _extract_website_summary(wdir)
    devlog_rel, devlog_txt = _find_latest_devlog(repo_root)

    channels: List[Dict[str, Any]] = [
        {
            "id": "github_release",
            "label": "GitHub Release",
            "description": "Public GitHub Release description published alongside installers.",
            "target_file": f"GitHub Release v{version}",
            "format": "markdown",
            "render_preview": True,
            "content": changelog_top or app_notes_content,
        },
        {
            "id": "app_release_notes",
            "label": "Okno aktualizacji w aplikacji (release_notes.json)",
            "description": "Displayed inside BadWords UpdateNotifyDialog when users check for updates.",
            "target_file": "src/config/release_notes.json",
            "format": "json" if app_notes_content.lstrip().startswith("{") else "markdown",
            "render_preview": True,
            "content": app_notes_content,
        },
        {
            "id": "changelog_md",
            "label": "CHANGELOG.md",
            "description": "Keep-a-Changelog entry at the top of CHANGELOG.md.",
            "target_file": "CHANGELOG.md",
            "format": "markdown",
            "render_preview": True,
            "content": changelog_top,
        },
        {
            "id": "website_news",
            "label": "Strona WWW (sekcja nowości / podsumowanie)",
            "description": "Release summary synced to website/index.html and website/changelog/.",
            "target_file": "website/index.html",
            "format": "text",
            "render_preview": False,
            "content": website_summary,
        },
    ]

    if devlog_txt:
        channels.append(
            {
                "id": "reddit_devlog",
                "label": "Szkic Reddit (r/BadWordsApp)",
                "description": "Optional Reddit post draft stored in devlogs/.",
                "target_file": devlog_rel,
                "format": "markdown",
                "render_preview": True,
                "optional": True,
                "content": devlog_txt,
            }
        )

    sections: List[Dict[str, Any]] = []
    candidate_diff = diff_dir or (repo_root / ".dev_workspace" / "website_redesign_diff")
    if candidate_diff.is_dir():
        try:
            import capture_website_sections

            sections = capture_website_sections.pair_diff_directory(candidate_diff, preview_prefix="/preview")
        except Exception:
            sections = []

    return {
        "version": version,
        "release_date": today,
        "title": f"Panel przedwydaniowy BadWords v{version}",
        "summary": "",
        "website_dir": str(wdir),
        "preview_path": "/preview/",
        "channels": channels,
        "sections": sections,
        "extra_cards": [],
    }


def _resolve_asset_path(raw_path: str, base_dir: Path, repo_root: Path) -> Optional[Path]:
    if not raw_path:
        return None
    p = Path(raw_path)
    if p.is_absolute():
        return p if p.is_file() else None
    cand1 = (base_dir / p).resolve()
    if cand1.is_file():
        return cand1
    cand2 = (repo_root / p).resolve()
    if cand2.is_file():
        return cand2
    return None


def load_review_data(
    input_path: Optional[Path],
    repo_root: Path = REPO_ROOT,
    website_dir: Optional[Path] = None,
    diff_dir: Optional[Path] = None,
) -> Tuple[Dict[str, Any], Dict[str, Path]]:
    """
    Loads release review input JSON (or repository defaults), normalizes every block,
    and returns `(normalized_state, asset_registry)`.
    """
    base_dir = input_path.resolve().parent if input_path else repo_root
    if input_path:
        raw_data = json.loads(Path(input_path).read_text(encoding="utf-8"))
        if not isinstance(raw_data, dict):
            raise ValueError("Review input JSON root must be an object.")
    else:
        raw_data = build_default_review_data(repo_root=repo_root, website_dir=website_dir, diff_dir=diff_dir)

    resolved_website = website_dir
    if resolved_website is None:
        raw_web = str(raw_data.get("website_dir") or "").strip()
        if raw_web:
            cand = Path(raw_web)
            resolved_website = cand if cand.is_absolute() else (repo_root / cand)
        else:
            resolved_website = repo_root / "website"
    resolved_website = Path(resolved_website).resolve()

    version = sanitize_ascii_dashes(str(raw_data.get("version") or _read_app_version(repo_root)).lstrip("vV").strip())
    release_date = sanitize_ascii_dashes(str(raw_data.get("release_date") or datetime.date.today().isoformat()))

    asset_registry: Dict[str, Path] = {}

    def register_asset(token_hint: str, raw_img: str) -> str:
        resolved = _resolve_asset_path(raw_img, base_dir, repo_root)
        if resolved is None:
            return ""
        safe_hint = re.sub(r"[^a-zA-Z0-9._-]+", "_", token_hint).strip("_") or "asset"
        ext = resolved.suffix.lower() or ".png"
        token = f"{safe_hint}{ext}"
        n = 1
        while token in asset_registry and asset_registry[token] != resolved:
            n += 1
            token = f"{safe_hint}_{n}{ext}"
        asset_registry[token] = resolved
        return f"/diff-assets/{token}"

    norm_channels: List[Dict[str, Any]] = []
    for idx, raw_ch in enumerate(raw_data.get("channels") or []):
        if not isinstance(raw_ch, dict):
            continue
        cid = str(raw_ch.get("id") or f"channel_{idx + 1}").strip()
        norm_channels.append(
            {
                "id": cid,
                "label": sanitize_ascii_dashes(str(raw_ch.get("label") or cid)),
                "description": sanitize_ascii_dashes(str(raw_ch.get("description") or "")),
                "target_file": sanitize_ascii_dashes(str(raw_ch.get("target_file") or "")),
                "format": str(raw_ch.get("format") or "markdown").lower(),
                "render_preview": bool(raw_ch.get("render_preview", True)),
                "optional": bool(raw_ch.get("optional", False)),
                "ok": bool(raw_ch.get("ok", False)),
                "notes": sanitize_ascii_dashes(str(raw_ch.get("notes") or "")),
                "content": sanitize_ascii_dashes(str(raw_ch.get("content") or "")),
            }
        )

    raw_sections = raw_data.get("sections")
    if raw_sections is None and diff_dir is not None and diff_dir.is_dir():
        try:
            import capture_website_sections

            raw_sections = capture_website_sections.pair_diff_directory(diff_dir, preview_prefix="/preview")
        except Exception:
            raw_sections = []

    norm_sections: List[Dict[str, Any]] = []
    for idx, raw_sec in enumerate(raw_sections or []):
        if not isinstance(raw_sec, dict):
            continue
        sid = str(raw_sec.get("id") or f"section_{idx + 1}").strip()
        before_raw = str(raw_sec.get("before_image") or "").strip()
        after_raw = str(raw_sec.get("after_image") or "").strip()
        before_url = register_asset(f"{sid}_before", before_raw) if before_raw else ""
        after_url = register_asset(f"{sid}_after", after_raw) if after_raw else ""

        page_url = str(raw_sec.get("page_url") or "").strip()
        if page_url and page_url.startswith("/") and not page_url.startswith("/preview"):
            page_url = "/preview" + ("" if page_url == "/" else page_url)
            if page_url == "/preview":
                page_url = "/preview/"

        norm_sections.append(
            {
                "id": sid,
                "title": sanitize_ascii_dashes(str(raw_sec.get("title") or sid)),
                "description": sanitize_ascii_dashes(str(raw_sec.get("description") or "")),
                "page_url": page_url,
                "before_image": before_raw,
                "after_image": after_raw,
                "before_url": before_url,
                "after_url": after_url,
                "before_label": sanitize_ascii_dashes(str(raw_sec.get("before_label") or "Before")),
                "after_label": sanitize_ascii_dashes(str(raw_sec.get("after_label") or "After")),
                "initial_split": int(raw_sec.get("initial_split", 50)),
                "ok": bool(raw_sec.get("ok", False)),
                "notes": sanitize_ascii_dashes(str(raw_sec.get("notes") or "")),
            }
        )

    norm_extras: List[Dict[str, Any]] = []
    for idx, raw_ex in enumerate(raw_data.get("extra_cards") or []):
        if not isinstance(raw_ex, dict):
            continue
        eid = str(raw_ex.get("id") or f"extra_{idx + 1}").strip()
        img_raw = str(raw_ex.get("image") or "").strip()
        img_url = register_asset(f"{eid}_media", img_raw) if img_raw else ""
        norm_extras.append(
            {
                "id": eid,
                "title": sanitize_ascii_dashes(str(raw_ex.get("title") or eid)),
                "kind": str(raw_ex.get("kind") or "note"),
                "description": sanitize_ascii_dashes(str(raw_ex.get("description") or "")),
                "content": sanitize_ascii_dashes(str(raw_ex.get("content") or "")),
                "editable": bool(raw_ex.get("editable", False)),
                "items": [sanitize_ascii_dashes(str(x)) for x in (raw_ex.get("items") or [])],
                "links": raw_ex.get("links") or [],
                "image_url": img_url,
                "ok": bool(raw_ex.get("ok", False)),
                "notes": sanitize_ascii_dashes(str(raw_ex.get("notes") or "")),
            }
        )

    state = {
        "version": version,
        "release_date": release_date,
        "title": sanitize_ascii_dashes(str(raw_data.get("title") or f"Panel przedwydaniowy BadWords v{version}")),
        "summary": sanitize_ascii_dashes(str(raw_data.get("summary") or "")),
        "website_dir": str(resolved_website),
        "preview_path": "/preview/",
        "channels": norm_channels,
        "sections": norm_sections,
        "extra_cards": norm_extras,
    }
    return state, asset_registry


def resolve_website_file(website_dir: Path, rel_path: str) -> Optional[Path]:
    """Safely resolves clean URLs inside `website_dir` without allowing path traversal."""
    root = website_dir.resolve()
    clean = urllib.parse.unquote(rel_path.split("?", 1)[0].split("#", 1)[0]).lstrip("/")
    candidates = []
    if not clean:
        candidates.append(root / "index.html")
    else:
        candidates.append((root / clean).resolve())
        candidates.append((root / clean / "index.html").resolve())
        if not clean.endswith(".html"):
            candidates.append((root / f"{clean}.html").resolve())

    for cand in candidates:
        try:
            cand.relative_to(root)
        except ValueError:
            continue
        if cand.is_file():
            return cand
    return None


_HTML_ROOT_ATTR_RE = re.compile(
    r'(\b(?:href|src|action|poster)=["\'])/(?!/)([^"\']*)',
    re.IGNORECASE,
)


def rewrite_preview_html(html_text: str, prefix: str = "/preview") -> str:
    """Rewrites root-relative asset and navigation links in HTML so `/preview/` works standalone."""
    clean_prefix = prefix.rstrip("/")

    def _repl(match: re.Match) -> str:
        head = match.group(1)
        rest = match.group(2)
        if rest == "preview" or rest.startswith("preview/"):
            return f"{head}/{rest}"
        if not rest:
            return f"{head}{clean_prefix}/"
        return f"{head}{clean_prefix}/{rest}"

    return _HTML_ROOT_ATTR_RE.sub(_repl, html_text)


def rewrite_preview_js(js_text: str, prefix: str = "/preview") -> str:
    """Rewrites known root-relative route strings in website JS under `/preview/`."""
    clean_prefix = prefix.rstrip("/")
    for route in ("/download/", "/features", "/davinci-resolve", "/compare", "/docs", "/changelog", "/privacy"):
        js_text = js_text.replace(f"'{route}", f"'{clean_prefix}{route}")
        js_text = js_text.replace(f'"{route}', f'"{clean_prefix}{route}')
    return js_text


def build_decision_payload(review_state: Dict[str, Any], submission: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """Validates a PO decision submission and constructs the structured output JSON + exit code."""
    if not isinstance(submission, dict):
        raise ValueError("Submission payload must be a JSON object.")
    action = str(submission.get("action") or "").strip()
    if action not in VALID_ACTIONS:
        raise ValueError(f"Unsupported action {action!r}; expected one of {VALID_ACTIONS}.")

    approved = action in ("fast_approve", "save_edits_and_approve")
    use_edited = action == "save_edits_and_approve"
    exit_code = 0 if approved else 2

    sub_channels = submission.get("channels") or {}
    sub_sections = submission.get("sections") or {}
    sub_extras = submission.get("extra_cards") or {}

    channels_out: Dict[str, Any] = {}
    ch_ok = 0
    ch_mod = 0
    for ch in review_state.get("channels") or []:
        cid = ch["id"]
        orig = str(ch.get("content") or "")
        entry = sub_channels.get(cid) or {}
        edited = str(entry.get("edited_content") if "edited_content" in entry else orig)
        modified = edited != orig
        is_ok = bool(entry.get("ok", False))
        if is_ok:
            ch_ok += 1
        if modified:
            ch_mod += 1
        final_txt = edited if use_edited else orig
        channels_out[cid] = {
            "label": ch.get("label", cid),
            "target_file": ch.get("target_file", ""),
            "ok": is_ok,
            "modified": modified,
            "original_content": orig,
            "edited_content": edited,
            "final_content": final_txt,
            "notes": sanitize_ascii_dashes(str(entry.get("notes") or "")),
        }

    sections_out: Dict[str, Any] = {}
    sec_ok = 0
    for sec in review_state.get("sections") or []:
        sid = sec["id"]
        entry = sub_sections.get(sid) or {}
        is_ok = bool(entry.get("ok", False))
        if is_ok:
            sec_ok += 1
        sections_out[sid] = {
            "title": sec.get("title", sid),
            "ok": is_ok,
            "notes": sanitize_ascii_dashes(str(entry.get("notes") or "")),
        }

    extras_out: Dict[str, Any] = {}
    ex_ok = 0
    for ex in review_state.get("extra_cards") or []:
        eid = ex["id"]
        orig = str(ex.get("content") or "")
        entry = sub_extras.get(eid) or {}
        edited = str(entry.get("edited_content") if "edited_content" in entry else orig)
        is_ok = bool(entry.get("ok", False))
        if is_ok:
            ex_ok += 1
        extras_out[eid] = {
            "title": ex.get("title", eid),
            "ok": is_ok,
            "modified": bool(ex.get("editable")) and edited != orig,
            "original_content": orig,
            "edited_content": edited,
            "final_content": edited if (use_edited and ex.get("editable")) else orig,
            "notes": sanitize_ascii_dashes(str(entry.get("notes") or "")),
        }

    decision = {
        "version": review_state.get("version", ""),
        "decided_at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "action": action,
        "approved": approved,
        "use_edited_texts": use_edited,
        "exit_code": exit_code,
        "general_notes": sanitize_ascii_dashes(str(submission.get("general_notes") or "")),
        "summary": {
            "channels_total": len(review_state.get("channels") or []),
            "channels_ok": ch_ok,
            "channels_modified": ch_mod,
            "sections_total": len(review_state.get("sections") or []),
            "sections_ok": sec_ok,
            "extra_cards_total": len(review_state.get("extra_cards") or []),
            "extra_cards_ok": ex_ok,
        },
        "channels": channels_out,
        "sections": sections_out,
        "extra_cards": extras_out,
    }
    return decision, exit_code


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


class ReleaseReviewServer:
    """Thread-safe localhost HTTP server for the BadWords pre-release PO review dashboard."""

    def __init__(
        self,
        review_state: Dict[str, Any],
        asset_registry: Dict[str, Path],
        output_path: Path,
        port: int = 8765,
        strict_port: bool = False,
        assets_dir: Path = DASHBOARD_ASSETS_DIR,
    ):
        self.review_state = review_state
        self.asset_registry = asset_registry
        self.output_path = Path(output_path).resolve()
        self.website_dir = Path(review_state["website_dir"]).resolve()
        self.assets_dir = Path(assets_dir).resolve()

        self._decision_event = threading.Event()
        self._lock = threading.Lock()
        self.decision_payload: Optional[Dict[str, Any]] = None
        self.exit_code: int = 1

        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_bytes(self, code: int, content_type: str, data: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
                raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self._send_bytes(code, "application/json; charset=utf-8", raw)

            def _serve_file(self, file_path: Path, rewrite_mode: str = "") -> None:
                ext = file_path.suffix.lower()
                mime, _ = mimetypes.guess_type(str(file_path))
                if ext == ".html":
                    ctype = "text/html; charset=utf-8"
                elif ext == ".css":
                    ctype = "text/css; charset=utf-8"
                elif ext == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif ext == ".webp":
                    ctype = "image/webp"
                elif ext == ".svg":
                    ctype = "image/svg+xml"
                else:
                    ctype = mime or "application/octet-stream"

                if rewrite_mode == "html" and ext == ".html":
                    txt = rewrite_preview_html(file_path.read_text(encoding="utf-8", errors="replace"))
                    self._send_bytes(200, ctype, txt.encode("utf-8"))
                    return
                if rewrite_mode == "js" and ext == ".js":
                    txt = rewrite_preview_js(file_path.read_text(encoding="utf-8", errors="replace"))
                    self._send_bytes(200, ctype, txt.encode("utf-8"))
                    return
                self._send_bytes(200, ctype, file_path.read_bytes())

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                req_path = parsed.path

                if req_path == "/" or req_path == "/index.html":
                    idx = parent.assets_dir / "index.html"
                    self._serve_file(idx)
                    return

                if req_path.startswith("/dashboard-assets/"):
                    rel = req_path[len("/dashboard-assets/") :].lstrip("/")
                    cand = (parent.assets_dir / rel).resolve()
                    try:
                        cand.relative_to(parent.assets_dir)
                    except ValueError:
                        self.send_error(403)
                        return
                    if not cand.is_file():
                        self.send_error(404)
                        return
                    self._serve_file(cand)
                    return

                if req_path == "/api/state":
                    self._send_json(200, parent.review_state)
                    return

                if req_path.startswith("/diff-assets/"):
                    token = urllib.parse.unquote(req_path[len("/diff-assets/") :])
                    img_path = parent.asset_registry.get(token)
                    if img_path is None or not img_path.is_file():
                        self.send_error(404)
                        return
                    self._serve_file(img_path)
                    return

                if req_path == "/preview":
                    self.send_response(302)
                    self.send_header("Location", "/preview/")
                    self.end_headers()
                    return

                if req_path.startswith("/preview/"):
                    rel = req_path[len("/preview/") :]
                    target = resolve_website_file(parent.website_dir, rel)
                    if target is None:
                        self.send_error(404, f"Preview file not found: {rel}")
                        return
                    rmode = "html" if target.suffix.lower() == ".html" else ("js" if target.suffix.lower() == ".js" else "")
                    self._serve_file(target, rewrite_mode=rmode)
                    return

                if any(req_path == p or req_path.startswith(p) for p in _WEBSITE_PASSTHROUGH_PREFIXES):
                    target = resolve_website_file(parent.website_dir, req_path)
                    if target is not None:
                        self._serve_file(target)
                        return

                self.send_error(404)

            def do_POST(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path != "/api/decision":
                    self.send_error(404)
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "Invalid Content-Length"})
                    return
                raw_body = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    submission = json.loads(raw_body.decode("utf-8"))
                    decision, code = build_decision_payload(parent.review_state, submission)
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return

                with parent._lock:
                    if parent.decision_payload is None:
                        _atomic_write_json(parent.output_path, decision)
                        parent.decision_payload = decision
                        parent.exit_code = code
                    else:
                        decision = parent.decision_payload
                        code = parent.exit_code

                self._send_json(
                    200,
                    {
                        "ok": True,
                        "exit_code": code,
                        "output_path": str(parent.output_path),
                        "decision": decision,
                    },
                )
                parent._decision_event.set()

        self.httpd = self._bind_http_server(port, strict_port, _Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @staticmethod
    def _bind_http_server(
        port: int,
        strict_port: bool,
        handler_cls: type,
    ) -> http.server.ThreadingHTTPServer:
        try:
            return http.server.ThreadingHTTPServer(("127.0.0.1", int(port)), handler_cls)
        except OSError:
            if strict_port or int(port) == 0:
                raise
            return http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    @property
    def preview_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/preview/"

    def start(self) -> None:
        self._thread.start()

    def wait_for_decision(self, timeout: Optional[float] = None) -> Tuple[Optional[Dict[str, Any]], int]:
        signaled = self._decision_event.wait(timeout=timeout)
        if not signaled:
            return None, 1
        # Allow HTTP response flush to complete before tearing down server socket
        time_grace = 0.15
        import time

        time.sleep(time_grace)
        return self.decision_payload, self.exit_code

    def shutdown(self) -> None:
        try:
            self.httpd.shutdown()
        except Exception:
            pass
        try:
            self.httpd.server_close()
        except Exception:
            pass

    def __enter__(self) -> "ReleaseReviewServer":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.shutdown()


def run_dashboard(
    input_path: Optional[Path] = None,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    website_dir: Optional[Path] = None,
    diff_dir: Optional[Path] = None,
    port: int = 8765,
    strict_port: bool = False,
    open_browser: bool = False,
    timeout: Optional[float] = None,
) -> int:
    review_state, asset_registry = load_review_data(
        input_path=input_path,
        repo_root=REPO_ROOT,
        website_dir=website_dir,
        diff_dir=diff_dir,
    )
    with ReleaseReviewServer(
        review_state=review_state,
        asset_registry=asset_registry,
        output_path=output_path,
        port=port,
        strict_port=strict_port,
    ) as srv:
        print("=" * 68, flush=True)
        print(f"BadWords Pre-Release Dashboard v{review_state['version']}", flush=True)
        print(f"  Dashboard URL : {srv.url}", flush=True)
        print(f"  Website URL   : {srv.preview_url}", flush=True)
        print(f"  Decision JSON : {srv.output_path}", flush=True)
        print(
            f"  Items         : {len(review_state['channels'])} channel(s), "
            f"{len(review_state['sections'])} section diff(s), "
            f"{len(review_state['extra_cards'])} extra card(s)",
            flush=True,
        )
        print("Waiting in background for PO decision in browser...", flush=True)
        print("=" * 68, flush=True)

        if open_browser:
            try:
                webbrowser.open(srv.url)
            except Exception:
                pass

        try:
            decision, code = srv.wait_for_decision(timeout=timeout)
        except KeyboardInterrupt:
            print("\nInterrupted while waiting for PO decision.", file=sys.stderr, flush=True)
            return 130

        if decision is None:
            print("\nTimed out waiting for PO decision.", file=sys.stderr, flush=True)
            return 1

        print(
            f"Decision received: action={decision['action']} approved={decision['approved']} "
            f"use_edited_texts={decision['use_edited_texts']} exit_code={code}",
            flush=True,
        )
        return code


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive localhost pre-release review dashboard for BadWords.")
    parser.add_argument("--input", default="", help="Path to JSON input file describing release channels and diffs")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT_PATH),
        help="Path where structured decision JSON will be saved",
    )
    parser.add_argument("--website-dir", default="", help="Override path to website/ directory for /preview/")
    parser.add_argument("--diff-dir", default="", help="Optional directory containing *_before.png / *_after.png pairs")
    parser.add_argument("--port", type=int, default=8765, help="Localhost port (0 for random free port)")
    parser.add_argument("--strict-port", action="store_true", help="Fail if --port is unavailable instead of auto-picking")
    parser.add_argument("--open", action="store_true", help="Open dashboard URL in default browser")
    parser.add_argument("--timeout", type=float, default=0.0, help="Optional timeout in seconds (0 = wait indefinitely)")
    args = parser.parse_args()

    in_path = Path(args.input).resolve() if args.input else None
    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = (REPO_ROOT / out_path).resolve()

    wdir = None
    if args.website_dir:
        cand = Path(args.website_dir)
        wdir = (cand if cand.is_absolute() else (REPO_ROOT / cand)).resolve()

    ddir = None
    if args.diff_dir:
        cand = Path(args.diff_dir)
        ddir = (cand if cand.is_absolute() else (REPO_ROOT / cand)).resolve()

    def _sigterm_handler(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, _sigterm_handler)

    code = run_dashboard(
        input_path=in_path,
        output_path=out_path,
        website_dir=wdir,
        diff_dir=ddir,
        port=args.port,
        strict_port=args.strict_port,
        open_browser=args.open,
        timeout=args.timeout if args.timeout > 0 else None,
    )
    sys.exit(code)


if __name__ == "__main__":
    main()
