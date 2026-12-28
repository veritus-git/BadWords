#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: update_dialog.py
ROLE: GUI Dialog & Background Worker
DESCRIPTION:
Update checker worker thread and notification dialog for new releases.
"""

import html as _html
import os
import re as _re
import sys
import threading
import subprocess
import tempfile
from PySide6.QtCore import Qt, QThread, QSize, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QWidget, QScrollArea, QTextBrowser
)

import config
from gui.components.mixins import FramelessWindowMixin, _BaseDialog, _HAS_QFRAMELESS
from gui.components.titlebar import CustomTitleBar
from gui.utils import _txt, _center_on_screen, fit_dialog_to_screen, get_vector_pixmap, is_valid_qobj, safe_emit


def is_prerelease_version(ver: str) -> bool:
    """Returns True when a version/tag has a pre-release suffix (-beta, -alpha, -rc, -pre, -dev)."""
    clean = str(ver or "").strip().lstrip("vV")
    if "-" not in clean:
        return False
    suffix = clean.split("-", 1)[1].strip().lower()
    if not suffix:
        return False
    return (
        suffix.startswith(("beta", "alpha", "rc", "pre", "dev"))
        or "beta" in suffix
        or "alpha" in suffix
        or "rc" in suffix
    )


def _format_release_notes_text(raw_text: str) -> str:
    txt = str(raw_text or "").replace("\u2014", "-").replace("\u2013", "-").strip()
    return txt


def parse_release_notes_payload(data) -> str:
    """Extracts concise Markdown release notes from a release_notes.json payload.
    Supports rich `markdown` / `body` fields as well as legacy `changes` / `notes` string lists.
    Rejects non-string lists (e.g. GitHub API release dicts) so callers never misparse API responses.
    """
    if isinstance(data, dict):
        for key in ("markdown", "body"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return _format_release_notes_text(val)
        items = data.get("changes") or data.get("notes") or []
    elif isinstance(data, list):
        items = data
    else:
        return ""

    if not isinstance(items, list) or not items:
        return ""
    if any(isinstance(it, (dict, list)) for it in items):
        return ""

    lines = []
    for it in items:
        s = _format_release_notes_text(str(it))
        if not s:
            continue
        if s.startswith("•"):
            lines.append(f"- {s.lstrip('•').strip()}")
        elif s.startswith(("-", "*", "#")) or _re.match(r"^\d+\.\s+", s):
            lines.append(s)
        else:
            lines.append(f"- {s}")
    return "\n".join(lines)


def _render_inline_md(text: str, auto_bold_lead: bool = False) -> str:
    """Converts inline Markdown (`code`, **bold**, *italic*, [label](url)) into safe BadWords HTML."""
    raw = _format_release_notes_text(text)
    if not raw:
        return ""

    # Legacy release_notes.json entries often use "Short Title: explanation..." without **bold**.
    if auto_bold_lead and "**" not in raw:
        m_lead = _re.match(r"^([A-Za-z0-9][A-Za-z0-9 /+().&,'-]{2,64}):\s+(.+)$", raw)
        if m_lead:
            lead_txt = m_lead.group(1).strip()
            rest_txt = m_lead.group(2).strip()
            if not lead_txt.lower().startswith(("http", "https")):
                raw = f"**{lead_txt}:** {rest_txt}"

    tokens: list[str] = []

    def _stash(html_fragment: str) -> str:
        idx = len(tokens)
        tokens.append(html_fragment)
        return f"\x00MDTOK{idx}\x00"

    # 1. Inline code pills (`...`)
    def _repl_code(m):
        raw_code = m.group(1).strip()
        if not raw_code:
            return ""
        code_txt = _html.escape(raw_code)
        # Keep short option/shortcut pills unbroken on one line so `Above 720p` never splits mid-pill
        if len(raw_code) <= 24:
            code_txt = code_txt.replace(" ", "&nbsp;")
        return _stash(
            '<span style="background-color:#1c2420; color:#7de3a6; '
            "font-family:'JetBrains Mono','Consolas','Courier New',monospace; "
            f'font-size:9pt;">&nbsp;{code_txt}&nbsp;</span>'
        )

    raw = _re.sub(r"`([^`\n]+)`", _repl_code, raw)

    # 2. Markdown links [label](https://...)
    def _repl_link(m):
        lbl = _html.escape(m.group(1).strip())
        href = m.group(2).strip()
        if not _re.match(r"^(https?://|mailto:)", href, _re.IGNORECASE):
            return lbl
        safe_href = _html.escape(href, quote=True)
        return _stash(
            f'<a href="{safe_href}" style="color:#2fd072; text-decoration:underline;">{lbl}</a>'
        )

    raw = _re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", _repl_link, raw)

    # 3. Escape remaining raw HTML before applying emphasis tags
    escaped = _html.escape(raw)

    # 4. Bold (**text**) and italic (*text*)
    escaped = _re.sub(
        r"\*\*(.+?)\*\*",
        r'<b style="color:#f4f6f7; font-weight:600;">\1</b>',
        escaped,
    )
    escaped = _re.sub(
        r"(?<!\*)\*([^*\n]+?)\*(?!\*)",
        r'<i style="color:#bac1c7;">\1</i>',
        escaped,
    )

    for idx, frag in enumerate(tokens):
        escaped = escaped.replace(f"\x00MDTOK{idx}\x00", frag)
    return escaped


def render_release_notes_html(markdown_text: str) -> str:
    """Renders concise English Markdown into minimalist BadWords dark-theme HTML for QTextBrowser.
    Supports headings (#/##/###), paragraphs, bold, italic, inline code pills, bullet/sub-bullet
    lists, numbered lists, callout quotes (>), horizontal dividers (---), and green links.
    """
    clean = _format_release_notes_text(markdown_text)
    if not clean:
        return ""

    lines = clean.splitlines()
    blocks: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Horizontal divider (--- or ***)
        if _re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            blocks.append(
                '<table width="100%" cellspacing="0" cellpadding="0" style="margin:6px 0 8px 0;">'
                '<tr><td height="1" style="background-color:#262626; font-size:1px;">&nbsp;</td></tr>'
                '</table>'
            )
            i += 1
            continue

        # Headings (#, ##, ###)
        m_hdr = _re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if m_hdr:
            level = len(m_hdr.group(1))
            title_html = _render_inline_md(m_hdr.group(2).strip())
            top_m = "2px" if not blocks else "10px"
            if level == 1:
                blocks.append(
                    f'<p style="margin:{top_m} 0 5px 0; color:#f5f7f8; font-size:11.5pt; '
                    f'font-weight:700;">{title_html}</p>'
                )
            elif level == 2:
                blocks.append(
                    f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:{top_m} 0 6px 0;">'
                    f'<tr><td style="color:#f2f4f5; font-size:10.6pt; font-weight:700; padding-bottom:3px;">'
                    f'{title_html}</td></tr>'
                    '<tr><td height="1" style="background-color:#232825; font-size:1px;">&nbsp;</td></tr>'
                    '</table>'
                )
            else:
                blocks.append(
                    f'<p style="margin:{top_m} 0 4px 0; color:#e6eaec; font-size:10pt; '
                    f'font-weight:700;">{title_html}</p>'
                )
            i += 1
            continue

        # Blockquote / Callout (> ...)
        if stripped.startswith(">"):
            quote_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_part = lines[i].strip()[1:].strip()
                if q_part:
                    quote_lines.append(q_part)
                i += 1
            if quote_lines:
                joined = " ".join(quote_lines)
                is_warn = bool(_re.match(r"^(warning|important|caution|breaking)\b", joined, _re.IGNORECASE))
                bar_col = "#e5a93c" if is_warn else "#23a559"
                bg_col = "#201a0e" if is_warn else "#161d19"
                txt_col = "#edd8ae" if is_warn else "#cfe3d7"
                q_html = "<br/>".join(_render_inline_md(ql) for ql in quote_lines)
                blocks.append(
                    '<table width="100%" cellspacing="0" cellpadding="0" style="margin:5px 0 8px 0;">'
                    f'<tr><td width="3" style="background-color:{bar_col};"></td>'
                    f'<td style="background-color:{bg_col}; color:{txt_col}; '
                    f'padding:6px 10px; line-height:142%;">{q_html}</td></tr></table>'
                )
            continue

        # Unordered bullet list (- / * / •)
        if _re.match(r"^(\s*)[-*•]\s+(.+)$", line):
            rows = []
            while i < n:
                m_li = _re.match(r"^(\s*)[-*•]\s+(.+)$", lines[i])
                if not m_li:
                    break
                indent = len(m_li.group(1).replace("\t", "  "))
                item_raw = m_li.group(2).strip()
                i += 1
                # Collect wrapped continuation lines belonging to this bullet
                while i < n:
                    nxt = lines[i]
                    nxt_s = nxt.strip()
                    if (
                        not nxt_s
                        or _re.match(r"^(\s*)[-*•]\s+", nxt)
                        or _re.match(r"^\s*\d+\.\s+", nxt)
                        or nxt_s.startswith(("#", ">", "---", "***"))
                    ):
                        break
                    if nxt.startswith("  ") or nxt.startswith("\t"):
                        item_raw += " " + nxt_s
                        i += 1
                    else:
                        break
                is_sub = indent >= 2
                pad_l = 16 if is_sub else 0
                dot_html = (
                    '<span style="color:#65736b; font-weight:700;">-</span>'
                    if is_sub
                    else '<span style="color:#2fd072; font-weight:700;">&#8226;</span>'
                )
                item_html = _render_inline_md(item_raw, auto_bold_lead=not is_sub)
                rows.append(
                    f'<tr><td width="{12 + pad_l}" valign="top" '
                    f'style="padding:1px 4px 5px {pad_l}px;">{dot_html}</td>'
                    f'<td valign="top" style="padding:0 0 5px 0; color:#cfd4d9; '
                    f'line-height:142%;">{item_html}</td></tr>'
                )
            blocks.append(
                '<table width="100%" cellspacing="0" cellpadding="0" style="margin:2px 0 6px 0;">'
                + "".join(rows)
                + "</table>"
            )
            continue

        # Ordered numbered list (1. / 2. ...)
        if _re.match(r"^\s*\d+\.\s+(.+)$", line):
            rows = []
            while i < n:
                m_ol = _re.match(r"^\s*(\d+)\.\s+(.+)$", lines[i])
                if not m_ol:
                    break
                num = m_ol.group(1)
                item_html = _render_inline_md(m_ol.group(2).strip(), auto_bold_lead=True)
                rows.append(
                    f'<tr><td width="20" valign="top" style="padding:0 4px 5px 0; '
                    f'color:#36d27a; font-weight:600;">{num}.</td>'
                    f'<td valign="top" style="padding:0 0 5px 0; color:#cfd4d9; '
                    f'line-height:142%;">{item_html}</td></tr>'
                )
                i += 1
            blocks.append(
                '<table width="100%" cellspacing="0" cellpadding="0" style="margin:2px 0 6px 0;">'
                + "".join(rows)
                + "</table>"
            )
            continue

        # Regular paragraph
        para_lines = [stripped]
        i += 1
        while i < n:
            nxt = lines[i]
            nxt_s = nxt.strip()
            if (
                not nxt_s
                or _re.match(r"^(\s*)[-*•]\s+", nxt)
                or _re.match(r"^\s*\d+\.\s+", nxt)
                or nxt_s.startswith(("#", ">"))
                or _re.match(r"^(-{3,}|\*{3,}|_{3,})$", nxt_s)
            ):
                break
            para_lines.append(nxt_s)
            i += 1
        p_html = _render_inline_md(" ".join(para_lines))
        blocks.append(
            f'<p style="margin:0 0 7px 0; color:#cfd4d9; line-height:144%;">{p_html}</p>'
        )

    body = "".join(blocks)
    return (
        f'<div style="font-family:\'{config.UI_FONT_NAME}\',sans-serif; '
        f'font-size:{config.FS_PX(9.7)}px; color:#cfd4d9;">{body}</div>'
    )


def load_curated_release_notes(
    raw_fallback: str = "",
    target_version: str = "",
    current_version: str = "",
) -> str:
    """Returns remote release notes first; only falls back to local release_notes.json when
    no remote notes were provided and target_version matches current_version (never stale notes
    from an older local install for a newer target release).
    """
    remote_clean = _format_release_notes_text(raw_fallback)
    if remote_clean:
        return remote_clean

    tgt_clean = str(target_version or "").strip().lstrip("vV")
    cur_clean = str(current_version or "").strip().lstrip("vV")
    if tgt_clean and cur_clean and tgt_clean != cur_clean:
        return ""

    import json
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cand_paths = [
        os.path.join(base_dir, "config", "release_notes.json"),
        os.path.join(base_dir, "src", "config", "release_notes.json"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config", "release_notes.json"),
    ]
    for p in cand_paths:
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                parsed = parse_release_notes_payload(data)
                if parsed:
                    return parsed
            except Exception:
                pass
    return ""


def run_inline_updater_script(
    install_dir: str,
    target_ver: str,
    is_win: bool,
    urls: list[str],
    os_doc=None,
) -> tuple[bool, str]:
    """Downloads and executes updater.py in a temporary file, returning (success, error_message)."""
    from osdoc import log_info
    tmp_script = None
    try:
        import urllib.request
        import ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()

        script_content = None
        for url in (urls or ()):
            try:
                with urllib.request.urlopen(url, timeout=20, context=ctx) as resp:
                    script_content = resp.read()
                break
            except Exception:
                continue

        if not script_content:
            return (False, "Could not download update script from GitHub or GitLab.")

        fd, tmp_script = tempfile.mkstemp(suffix='.py', prefix='bw_update_')
        with os.fdopen(fd, 'wb') as f:
            f.write(script_content)

        venv_py = None
        if os_doc is not None and callable(getattr(os_doc, 'get_venv_python_path', None)):
            try:
                venv_py = os_doc.get_venv_python_path()
            except Exception:
                venv_py = None
        if not venv_py:
            if is_win:
                venv_py = os.path.join(install_dir, 'venv', 'Scripts', 'pythonw.exe')
                if not os.path.isfile(venv_py):
                    venv_py = os.path.join(install_dir, 'venv', 'Scripts', 'python.exe')
            else:
                venv_py = os.path.join(install_dir, 'venv', 'bin', 'python3')
        if not venv_py or not os.path.isfile(venv_py):
            venv_py = sys.executable

        sp_kwargs = {}
        if os_doc is not None and callable(getattr(os_doc, 'get_subprocess_kwargs', None)):
            try:
                raw_kw = os_doc.get_subprocess_kwargs()
                if isinstance(raw_kw, dict):
                    sp_kwargs = dict(raw_kw)
            except Exception:
                sp_kwargs = {}
        if not sp_kwargs and is_win:
            sp_kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, 'STARTF_USESHOWWINDOW', 1)
            si.wShowWindow = getattr(subprocess, 'SW_HIDE', 0)
            sp_kwargs['startupinfo'] = si

        cmd = [venv_py, tmp_script, '--install-dir', install_dir]
        if target_ver and str(target_ver).strip():
            cmd.extend(['--version', str(target_ver).strip()])

        result = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding='utf-8',
            errors='replace',
            timeout=600,
            **sp_kwargs,
        )

        for line in (result.stdout or '').splitlines():
            log_info(f'[Updater] {line}')

        if result.returncode == 0:
            return (True, "")
        return (False, f"Exit code {result.returncode}")

    except subprocess.TimeoutExpired:
        return (False, "Timeout (>10 min) - update may still be running.")
    except Exception as e:
        return (False, str(e))
    finally:
        if tmp_script and os.path.exists(tmp_script):
            try:
                os.remove(tmp_script)
            except Exception:
                pass


class UpdateCheckThread(QThread):
    """
    Stdlib-only background worker that checks GitHub (with GitLab fallback)
    for a newer release of BadWords, respecting Decision 5A (Beta / Pre-release channel).

    Signals
    -------
    update_available(str, str, str, str)
        Emitted when a newer version is detected.
        Args: (latest_version, github_release_url, gitlab_release_url, release_notes)
    """
    update_available = Signal(str, str, str, str)

    _cached_result: tuple | None = None
    _cached_include_beta: bool | None = None
    _cached_is_prerelease: bool = False
    _cached_version_notes: list = []
    _checked: bool = False
    _lock = None

    _GH_API          = "https://api.github.com/repos/veritus-git/BadWords/releases/latest"
    _GH_RELEASES_API = "https://api.github.com/repos/veritus-git/BadWords/releases"
    _GL_API          = "https://gitlab.com/api/v4/projects/78101072/releases"
    _GH_PAGE         = "https://github.com/veritus-git/BadWords/releases/latest"
    _GL_PAGE         = "https://gitlab.com/badwords/BadWords/-/releases"

    def __init__(self, current_version: str, include_beta: bool = False, parent=None):
        super().__init__(parent)
        self._current = current_version
        self._include_beta = bool(include_beta)
        self.latest_is_prerelease = False
        self.version_notes: list = []

    @staticmethod
    def _parse_version(tag: str):
        # INVARIANT: pre-release suffixes sort strictly BELOW final release and
        # maintain numeric prerelease order: 4.1.2 < 4.2.0-beta < 4.2.0-beta.2 < 4.2.0.
        import re
        clean = str(tag or "").strip().lstrip("vV")
        if not clean:
            return (0, 0, 0, 0, ())
        m = re.match(r'^(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-_.+]?([A-Za-z0-9._-]+))?$', clean)
        if not m:
            return (0, 0, 0, 0, ())
        nums = (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))
        pre_raw = (m.group(4) or "").strip()
        if not pre_raw:
            return nums + (1, ())
        stage_rank = {
            "dev": "0dev",
            "a": "1alpha",
            "alpha": "1alpha",
            "b": "2beta",
            "beta": "2beta",
            "pre": "3pre",
            "rc": "4rc",
        }
        tokens = []
        for tok in re.findall(r"\d+|[a-z]+", pre_raw.lower()):
            if tok.isdigit():
                tokens.append((0, int(tok), ""))
            else:
                tokens.append((1, 0, stage_rank.get(tok, f"5{tok}")))
        return nums + (0, tuple(tokens))

    @staticmethod
    def _fetch_json(url: str, timeout: int = 8):
        import urllib.request, json, ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()
        req = urllib.request.Request(url, headers={"User-Agent": "BadWords-UpdateCheck/1.0"})
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return json.loads(resp.read().decode('utf-8'))

    def _fetch_remote_release_notes_json(self, tag: str) -> str:
        """Fetches concise English release_notes.json for a specific repository tag
        (GitHub Raw primary, GitLab Raw fallback). Returns empty string if unavailable.
        """
        if not tag:
            return ""
        clean = str(tag).strip().lstrip("vV")
        seen_tags = []
        for cand_tag in (str(tag).strip(), clean, f"v{clean}"):
            if cand_tag and cand_tag not in seen_tags:
                seen_tags.append(cand_tag)
        for cand_tag in seen_tags:
            for url in (
                f"https://raw.githubusercontent.com/veritus-git/BadWords/{cand_tag}/src/config/release_notes.json",
                f"https://gitlab.com/badwords/BadWords/-/raw/{cand_tag}/src/config/release_notes.json",
            ):
                try:
                    data = self._fetch_json(url, timeout=4)
                    parsed = parse_release_notes_payload(data)
                    if parsed:
                        return parsed
                except Exception:
                    continue
        return ""

    def _collect_version_notes(
        self,
        raw_releases: list,
        current_tuple: tuple,
        latest_tag: str,
        latest_body: str,
        latest_url: str,
        target_is_prerelease: bool,
        effective_include_beta: bool,
    ) -> list:
        """Builds an ordered oldest->newest list of release entries strictly newer than
        current_tuple up to latest_tag, prioritizing each tag's repository release_notes.json
        over the raw GitHub/GitLab release body.
        """
        latest_tuple = self._parse_version(latest_tag)
        by_ver: dict[str, dict] = {}
        for rel in (raw_releases or []):
            if not isinstance(rel, dict) or rel.get("draft", False):
                continue
            t = str(rel.get("tag_name") or "").strip()
            if not t:
                continue
            is_pre = bool(rel.get("prerelease", False)) or bool(rel.get("is_prerelease", False)) or is_prerelease_version(t)
            if not effective_include_beta and is_pre:
                continue
            vt = self._parse_version(t)
            if not (current_tuple < vt <= latest_tuple):
                continue
            ver_clean = t.lstrip("vV")
            if ver_clean in by_ver:
                continue
            rel_url = str(rel.get("html_url") or "").strip() or (
                f"https://github.com/veritus-git/BadWords/releases/tag/{t}"
            )
            by_ver[ver_clean] = {
                "version": ver_clean,
                "tag": t,
                "body": str(rel.get("body") or rel.get("description") or "").strip(),
                "url": rel_url,
                "is_prerelease": is_pre,
                "_vt": vt,
            }

        latest_clean = str(latest_tag).lstrip("vV")
        if latest_clean and latest_clean not in by_ver:
            by_ver[latest_clean] = {
                "version": latest_clean,
                "tag": latest_tag,
                "body": str(latest_body or "").strip(),
                "url": latest_url or f"https://github.com/veritus-git/BadWords/releases/tag/{latest_tag}",
                "is_prerelease": bool(target_is_prerelease),
                "_vt": latest_tuple,
            }

        ordered = sorted(by_ver.values(), key=lambda x: x["_vt"])[-8:]
        entries = []
        for item in ordered:
            # INVARIANT (#022): Prefer the tag's curated release_notes.json over raw GitHub release body.
            curated = self._fetch_remote_release_notes_json(item["tag"])
            notes_txt = curated or _format_release_notes_text(item["body"])
            entries.append({
                "version": item["version"],
                "tag": item["tag"],
                "notes": notes_txt,
                "url": item["url"],
                "is_prerelease": item["is_prerelease"],
            })
        return entries

    def _pick_best_candidate(self, candidates: list):
        """Returns best release dict by _parse_version descending."""
        valid = [c for c in candidates if c.get("tag_name")]
        if not valid:
            return None
        return max(valid, key=lambda c: self._parse_version(c["tag_name"]))

    def run(self):
        from osdoc import log_info, log_error

        if UpdateCheckThread._lock is None:
            UpdateCheckThread._lock = threading.Lock()

        current_tuple = self._parse_version(self._current)
        effective_include_beta = bool(self._include_beta) or is_prerelease_version(self._current)

        def _cache_matches():
            return (
                UpdateCheckThread._checked
                and (
                    UpdateCheckThread._cached_include_beta is None
                    or UpdateCheckThread._cached_include_beta == effective_include_beta
                )
            )

        if _cache_matches():
            cached = UpdateCheckThread._cached_result
            if cached:
                latest_display, gh_page, gl_page, release_notes = cached
                self.latest_is_prerelease = (
                    bool(UpdateCheckThread._cached_is_prerelease)
                    or is_prerelease_version(latest_display)
                )
                self.version_notes = list(UpdateCheckThread._cached_version_notes or [])
                if self._parse_version(latest_display) > current_tuple:
                    log_info(f"[UpdateCheck] (cached) New version available: {latest_display}")
                    safe_emit(self, self.update_available, latest_display, gh_page, gl_page, release_notes)
                else:
                    log_info(f"[UpdateCheck] (cached) Already up-to-date ({self._current}).")
            else:
                log_info("[UpdateCheck] (cached) No version info available.")
            return

        with UpdateCheckThread._lock:
            if _cache_matches():
                cached = UpdateCheckThread._cached_result
                if cached:
                    latest_display, gh_page, gl_page, release_notes = cached
                    self.latest_is_prerelease = (
                        bool(UpdateCheckThread._cached_is_prerelease)
                        or is_prerelease_version(latest_display)
                    )
                    self.version_notes = list(UpdateCheckThread._cached_version_notes or [])
                    if self._parse_version(latest_display) > current_tuple:
                        log_info(f"[UpdateCheck] (cached/lock) New version available: {latest_display}")
                        safe_emit(self, self.update_available, latest_display, gh_page, gl_page, release_notes)
                    else:
                        log_info(f"[UpdateCheck] (cached/lock) Already up-to-date ({self._current}).")
                return

            latest_tag = None
            release_notes = ""
            gh_page = self._GH_PAGE
            target_is_prerelease = False
            collected_releases: list = []

            if effective_include_beta:
                try:
                    data = self._fetch_json(self._GH_RELEASES_API)
                    raw_list = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
                    cands = []
                    for rel in raw_list:
                        if not isinstance(rel, dict) or rel.get("draft", False):
                            continue
                        t = str(rel.get("tag_name") or "").strip()
                        if not t:
                            continue
                        is_pre = bool(rel.get("prerelease", False)) or is_prerelease_version(t)
                        cands.append({
                            "tag_name": t,
                            "body": str(rel.get("body") or "").strip(),
                            "html_url": str(rel.get("html_url") or "").strip(),
                            "is_prerelease": is_pre,
                        })
                    collected_releases = list(cands)
                    best = self._pick_best_candidate(cands)
                    if best:
                        latest_tag = best["tag_name"]
                        release_notes = best["body"]
                        target_is_prerelease = best["is_prerelease"]
                        gh_page = best["html_url"] or (
                            f"https://github.com/veritus-git/BadWords/releases/tag/{latest_tag}"
                            if target_is_prerelease else self._GH_PAGE
                        )
                        log_info(f"[UpdateCheck] GitHub beta/all latest tag: {latest_tag!r} (pre={target_is_prerelease})")
                except Exception as e:
                    log_error(f"[UpdateCheck] GitHub releases API failed: {e}")

                if not latest_tag:
                    try:
                        data = self._fetch_json(self._GL_API)
                        raw_list = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
                        cands = []
                        for rel in raw_list:
                            if not isinstance(rel, dict):
                                continue
                            t = str(rel.get("tag_name") or "").strip()
                            if not t:
                                continue
                            cands.append({
                                "tag_name": t,
                                "body": str(rel.get("description") or "").strip(),
                                "is_prerelease": is_prerelease_version(t),
                            })
                        collected_releases = list(cands)
                        best = self._pick_best_candidate(cands)
                        if best:
                            latest_tag = best["tag_name"]
                            release_notes = best["body"]
                            target_is_prerelease = best["is_prerelease"]
                            gh_page = (
                                f"https://github.com/veritus-git/BadWords/releases/tag/{latest_tag}"
                                if target_is_prerelease else self._GH_PAGE
                            )
                            log_info(f"[UpdateCheck] GitLab beta/all latest tag: {latest_tag!r}")
                    except Exception as e:
                        log_error(f"[UpdateCheck] GitLab API failed: {e}")
            else:
                try:
                    data = self._fetch_json(self._GH_API)
                    if isinstance(data, dict) and not data.get("draft", False) and not data.get("prerelease", False):
                        cand_tag = str(data.get("tag_name") or "").strip()
                        if cand_tag and not is_prerelease_version(cand_tag):
                            latest_tag = cand_tag
                            release_notes = str(data.get("body") or "").strip()
                            gh_page = str(data.get("html_url") or "").strip() or self._GH_PAGE
                            target_is_prerelease = False
                            log_info(f"[UpdateCheck] GitHub stable latest tag: {latest_tag!r}")
                except Exception as e:
                    log_error(f"[UpdateCheck] GitHub API failed: {e}")

                if not latest_tag:
                    try:
                        data = self._fetch_json(self._GL_API)
                        raw_list = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
                        stable_cands = []
                        for rel in raw_list:
                            if not isinstance(rel, dict):
                                continue
                            t = str(rel.get("tag_name") or "").strip()
                            if t and not is_prerelease_version(t):
                                stable_cands.append({
                                    "tag_name": t,
                                    "body": str(rel.get("description") or "").strip(),
                                    "is_prerelease": False,
                                })
                        collected_releases = list(stable_cands)
                        best = self._pick_best_candidate(stable_cands)
                        if best:
                            latest_tag = best["tag_name"]
                            release_notes = best["body"]
                            target_is_prerelease = False
                            log_info(f"[UpdateCheck] GitLab stable latest tag: {latest_tag!r}")
                    except Exception as e:
                        log_error(f"[UpdateCheck] GitLab API failed: {e}")

            UpdateCheckThread._checked = True
            UpdateCheckThread._cached_include_beta = effective_include_beta

            if not latest_tag:
                log_error("[UpdateCheck] Could not retrieve latest version from any source.")
                UpdateCheckThread._cached_result = None
                UpdateCheckThread._cached_is_prerelease = False
                UpdateCheckThread._cached_version_notes = []
                return

            latest_tuple   = self._parse_version(latest_tag)
            latest_display = latest_tag.lstrip('vV')

            if latest_tuple > current_tuple:
                # For stable users jumping across >= 2 versions, fetch the releases list so
                # intermediate release notes can be browsed with the < version > switcher (#022).
                if not collected_releases:
                    try:
                        data = self._fetch_json(self._GH_RELEASES_API)
                        if isinstance(data, list):
                            collected_releases = data
                    except Exception:
                        pass

                version_entries = self._collect_version_notes(
                    raw_releases=collected_releases,
                    current_tuple=current_tuple,
                    latest_tag=latest_tag,
                    latest_body=release_notes,
                    latest_url=gh_page,
                    target_is_prerelease=target_is_prerelease,
                    effective_include_beta=effective_include_beta,
                )
                latest_entry_notes = version_entries[-1]["notes"] if version_entries else release_notes
                popup_notes = load_curated_release_notes(
                    latest_entry_notes or release_notes,
                    target_version=latest_display,
                    current_version=self._current,
                )
                self.latest_is_prerelease = bool(target_is_prerelease)
                self.version_notes = list(version_entries)
                UpdateCheckThread._cached_is_prerelease = bool(target_is_prerelease)
                UpdateCheckThread._cached_version_notes = list(version_entries)
                UpdateCheckThread._cached_result = (latest_display, gh_page, self._GL_PAGE, popup_notes)
                log_info(
                    f"[UpdateCheck] New version available: {latest_display} "
                    f"(current: {self._current}, pre={target_is_prerelease}, entries={len(version_entries)})"
                )
                safe_emit(self, self.update_available, latest_display, gh_page, self._GL_PAGE, popup_notes)
            else:
                log_info(f"[UpdateCheck] Already up-to-date ({self._current}).")
                self.latest_is_prerelease = False
                self.version_notes = []
                UpdateCheckThread._cached_is_prerelease = False
                UpdateCheckThread._cached_version_notes = []
                UpdateCheckThread._cached_result = None


class UpdateNotifyDialog(FramelessWindowMixin, _BaseDialog):
    """Custom frameless update-notification dialog."""
    _UPDATE_SCRIPT    = 'https://raw.githubusercontent.com/veritus-git/BadWords/main/setupfiles/updater.py'
    _UPDATE_SCRIPT_GL = 'https://gitlab.com/badwords/BadWords/-/raw/main/setupfiles/updater.py'

    _update_done = Signal(bool, str)

    def __init__(self, parent, lang: str, current_ver: str, latest_ver: str,
                 gh_url: str, gl_url: str, is_win: bool, is_mac: bool,
                 install_dir: str, release_notes: str = "", is_prerelease: bool | None = None,
                 version_notes: list | None = None):
        super().__init__(parent)
        self._lang        = lang
        self._engine      = getattr(parent, 'engine', None)
        self._current_ver = str(current_ver or "")
        self._latest_ver  = str(latest_ver or "")
        self._is_mac      = is_mac
        self._is_win      = is_win
        self._gh_url      = gh_url or f"https://github.com/veritus-git/BadWords/releases/tag/{self._latest_ver}"
        self._active_gh_url = self._gh_url
        self._gl_url      = gl_url
        self._install_dir = install_dir
        self._is_prerelease = (
            bool(is_prerelease)
            if is_prerelease is not None
            else is_prerelease_version(self._latest_ver)
        ) or is_prerelease_version(self._latest_ver)
        self._release_notes = load_curated_release_notes(
            release_notes,
            target_version=self._latest_ver,
            current_version=self._current_ver,
        )
        self._version_entries = self._prepare_version_entries(version_notes)
        self._active_ver_idx = max(0, len(self._version_entries) - 1)
        if self._version_entries and not self._release_notes:
            self._release_notes = self._version_entries[self._active_ver_idx]["notes"]
        release_notes = self._release_notes
        self._local_tooltip = None
        self._btn_tooltips = {}

        self._update_done.connect(self._on_update_done)

        self.frameless_init(is_popup=True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        self.setStyleSheet(f"""
            QDialog {{ background-color: {config.BG_COLOR}; }}
            #MainInnerFrame {{
                background-color: {config.BG_COLOR};
                border: 1px solid #2e2e2e;
                border-radius: 0px;
            }}
            QLabel {{ color: {config.FG_COLOR}; background: transparent; font-family: "{config.UI_FONT_NAME}"; }}
            QLabel#lbl_title  {{ font-size: {config.FS_PX(15)}px; font-weight: bold; }}
            QLabel#lbl_sub    {{ font-size: {config.FS_PX(10)}px; color: #999; }}
            QLabel#lbl_status {{ font-size: {config.FS_PX(10)}px; color: #888; font-style: italic; }}
            #ver_frame {{
                background-color: #101010;
                border: 1px solid #1e1e1e;
                border-radius: {config.S(8)}px;
            }}
            QPushButton {{
                background-color: {config.BTN_GHOST_BG};
                color: {config.BTN_FG};
                padding: {config.S(7)}px {config.S(20)}px;
                border-radius: {config.S(5)}px;
                min-width: {config.S(90)}px;
                font-weight: bold;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(10)}px;
            }}
            QPushButton:hover    {{ background-color: {config.BTN_GHOST_ACTIVE}; }}
            QPushButton:disabled {{ color: #444; background-color: #181818; }}
            QPushButton#btn_primary           {{ background-color: {config.BTN_BG}; }}
            QPushButton#btn_primary:hover     {{ background-color: {config.BTN_ACTIVE}; }}
            QPushButton#btn_primary:disabled  {{ background-color: #1a2e1a; color: #3a5a3a; }}
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.inner_frame = QFrame(self)
        self.inner_frame.setObjectName("MainInnerFrame")
        outer.addWidget(self.inner_frame)

        root = QVBoxLayout(self.inner_frame)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._tb = CustomTitleBar(self, lang, parent=self.inner_frame)
        if _HAS_QFRAMELESS and getattr(self, '_is_win', False) and hasattr(self, 'setTitleBar'):
            self.setTitleBar(self._tb)
        self._tb.btn_min.hide()
        self._tb.btn_max.hide()
        root.addWidget(self._tb)

        body_wrap = QWidget(self.inner_frame)
        body_wrap.setObjectName("UpdateBodyWrap")
        body = QVBoxLayout(body_wrap)
        body.setContentsMargins(config.S(28), config.S(20), config.S(28), config.S(24))
        body.setSpacing(config.S(12))

        scroll = QScrollArea(self.inner_frame)
        scroll.setObjectName("UpdateScroll")
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # INVARIANT: Scope scroll/wrapper rules by #ObjectName so child button QSS is never wiped transparent.
        scroll.setStyleSheet(
            "QScrollArea#UpdateScroll, QWidget#UpdateBodyWrap {"
            " background: transparent; border: none; }"
        )
        scroll.setWidget(body_wrap)
        root.addWidget(scroll, 1)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(config.S(10))

        lbl_title = QLabel(_txt(lang, 'update_notify_title'))
        lbl_title.setObjectName("lbl_title")
        title_row.addWidget(lbl_title)

        if self._is_prerelease:
            self._lbl_beta_badge = QLabel("BETA")
            self._lbl_beta_badge.setObjectName("lbl_beta_badge")
            self._lbl_beta_badge.setAlignment(Qt.AlignCenter)
            self._lbl_beta_badge.setStyleSheet(
                f"background-color: #3a2a0a; color: #fbbf24; border: 1px solid #f59e0b;"
                f" border-radius: {config.S(4)}px; padding: {config.S(2)}px {config.S(8)}px;"
                f" font-size: {config.FS_PX(8.5)}px; font-weight: bold; letter-spacing: 0.8px;"
            )
            title_row.addWidget(self._lbl_beta_badge, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        body.addLayout(title_row)

        lbl_sub = QLabel(
            _txt(lang, 'update_notify_beta_sub', default=_txt(lang, 'update_notify_sub'))
            if self._is_prerelease
            else _txt(lang, 'update_notify_sub')
        )
        lbl_sub.setObjectName("lbl_sub")
        lbl_sub.setWordWrap(True)
        body.addWidget(lbl_sub)

        if self._is_prerelease:
            self._beta_warn_card = QFrame()
            self._beta_warn_card.setObjectName("beta_warn_card")
            self._beta_warn_card.setStyleSheet(f"""
                QFrame#beta_warn_card {{
                    background-color: #241b09;
                    border: 1px solid #784f12;
                    border-radius: {config.S(6)}px;
                }}
            """)
            bw_lay = QHBoxLayout(self._beta_warn_card)
            bw_lay.setContentsMargins(config.S(12), config.S(9), config.S(12), config.S(9))
            bw_lay.setSpacing(config.S(9))
            bw_icon = QLabel()
            bw_icon.setPixmap(get_vector_pixmap("warning", size=config.S(16), color="#f5b041"))
            bw_icon.setFixedSize(config.S(18), config.S(18))
            bw_icon.setAlignment(Qt.AlignCenter)
            bw_icon.setStyleSheet("background: transparent; border: none;")
            bw_lay.addWidget(bw_icon, 0, Qt.AlignTop)
            self._lbl_beta_warn = QLabel(
                _txt(
                    lang,
                    'update_beta_warning',
                    default="Beta pre-release intended for testing. It may contain bugs - back up important projects before updating.",
                )
            )
            self._lbl_beta_warn.setWordWrap(True)
            self._lbl_beta_warn.setStyleSheet(
                f"color: #f3d19e; font-size: {config.FS_PX(9.3)}px; background: transparent; border: none;"
            )
            bw_lay.addWidget(self._lbl_beta_warn, 1)
            body.addWidget(self._beta_warn_card)

        body.addSpacing(config.S(6))

        ver_frame = QFrame()
        ver_frame.setObjectName("ver_frame")
        ver_layout = QHBoxLayout(ver_frame)
        ver_layout.setContentsMargins(config.S(24), config.S(16), config.S(24), config.S(16))
        ver_layout.setSpacing(0)

        def _ver_col(label_txt, ver_txt, ver_color):
            col = QVBoxLayout()
            col.setSpacing(config.S(4))
            col.setAlignment(Qt.AlignCenter)
            lbl = QLabel(label_txt)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet(f"color: #777; font-size: {config.FS_PX(9)}px; letter-spacing: 1px;")
            val = QLabel(ver_txt)
            val.setAlignment(Qt.AlignCenter)
            val.setStyleSheet(f"color: {ver_color}; font-size: {config.FS_PX(22)}px; font-weight: bold;")
            col.addWidget(lbl)
            col.addWidget(val)
            return col

        body.addWidget(ver_frame)
        ver_layout.addStretch(1)
        ver_layout.addLayout(_ver_col(
            _txt(lang, 'update_notify_lbl_current'), current_ver, "#777"
        ))

        lbl_arrow = QLabel()
        lbl_arrow.setPixmap(get_vector_pixmap("arrow_right", size=config.S(22), color="#666666"))
        lbl_arrow.setFixedWidth(config.S(84))
        lbl_arrow.setStyleSheet("background: transparent; border: none;")
        lbl_arrow.setAlignment(Qt.AlignCenter)
        ver_layout.addWidget(lbl_arrow)

        ver_layout.addLayout(_ver_col(
            _txt(lang, 'update_notify_lbl_latest'),
            latest_ver,
            "#f5b041" if self._is_prerelease else "#39ff7a",
        ))
        ver_layout.addStretch(1)

        _gh_link_qss = (
            f"QPushButton#btn_gh_notes {{ background: transparent; border: none; padding: 0px;"
            f" min-width: 0px; color: #2fd072; font-size: {config.FS_PX(9)}px; font-weight: 500;"
            f" text-decoration: underline; }}"
            f" QPushButton#btn_gh_notes:hover {{ color: #5ce696; background: transparent; }}"
        )

        if self._version_entries or release_notes:
            notes_card = QFrame()
            notes_card.setObjectName("notes_card")
            notes_card.setStyleSheet(f"""
                QFrame#notes_card {{
                    background-color: #121212;
                    border: 1px solid #222222;
                    border-radius: {config.S(6)}px;
                }}
            """)
            notes_layout = QVBoxLayout(notes_card)
            notes_layout.setContentsMargins(config.S(14), config.S(10), config.S(14), config.S(10))
            notes_layout.setSpacing(config.S(7))

            hdr_row = QHBoxLayout()
            hdr_row.setContentsMargins(0, 0, 0, 0)
            hdr_row.setSpacing(config.S(8))
            lbl_hdr = QLabel(_txt(lang, 'update_notify_notes_title', default="Release Notes / Update Message:"))
            lbl_hdr.setStyleSheet(f"color: #8a8f94; font-size: {config.FS_PX(9)}px; font-weight: bold; background: transparent; border: none;")
            hdr_row.addWidget(lbl_hdr)

            # Minimalist < v4.2.2 > switcher shown only when skipping >= 2 versions (#022)
            self._ver_switcher = None
            self._btn_ver_prev = None
            self._btn_ver_next = None
            self._lbl_ver_current = None
            if len(self._version_entries) >= 2:
                self._ver_switcher = QFrame()
                self._ver_switcher.setObjectName("ver_switcher")
                self._ver_switcher.setStyleSheet(
                    f"QFrame#ver_switcher {{ background-color: #181a19; border: 1px solid #262927;"
                    f" border-radius: {config.S(4)}px; }}"
                )
                sw_lay = QHBoxLayout(self._ver_switcher)
                sw_lay.setContentsMargins(config.S(2), config.S(1), config.S(2), config.S(1))
                sw_lay.setSpacing(config.S(2))

                _nav_btn_qss = (
                    f"QPushButton {{ background: transparent; border: none; padding: 0px; min-width: 0px;"
                    f" border-radius: {config.S(3)}px; }}"
                    f" QPushButton:hover {{ background-color: #252927; }}"
                    f" QPushButton:disabled {{ background: transparent; }}"
                )
                btn_sz = max(18, config.S(20))
                ico_sz = max(10, config.S(11))

                self._btn_ver_prev = QPushButton()
                self._btn_ver_prev.setObjectName("btn_ver_prev")
                self._btn_ver_prev.setFixedSize(btn_sz, btn_sz)
                self._btn_ver_prev.setIconSize(QSize(ico_sz, ico_sz))
                self._btn_ver_prev.setCursor(Qt.PointingHandCursor)
                self._btn_ver_prev.setStyleSheet(_nav_btn_qss)
                self._btn_ver_prev.clicked.connect(lambda: self._step_version_notes(-1))
                self._btn_ver_prev.installEventFilter(self)
                sw_lay.addWidget(self._btn_ver_prev)

                self._lbl_ver_current = QLabel()
                self._lbl_ver_current.setObjectName("lbl_ver_current")
                self._lbl_ver_current.setAlignment(Qt.AlignCenter)
                self._lbl_ver_current.setStyleSheet(
                    f"color: #e4e7ea; font-size: {config.FS_PX(8.8)}px; font-weight: 600;"
                    f" padding: 0px {config.S(4)}px; background: transparent; border: none;"
                )
                sw_lay.addWidget(self._lbl_ver_current)

                self._btn_ver_next = QPushButton()
                self._btn_ver_next.setObjectName("btn_ver_next")
                self._btn_ver_next.setFixedSize(btn_sz, btn_sz)
                self._btn_ver_next.setIconSize(QSize(ico_sz, ico_sz))
                self._btn_ver_next.setCursor(Qt.PointingHandCursor)
                self._btn_ver_next.setStyleSheet(_nav_btn_qss)
                self._btn_ver_next.clicked.connect(lambda: self._step_version_notes(1))
                self._btn_ver_next.installEventFilter(self)
                sw_lay.addWidget(self._btn_ver_next)

                hdr_row.addWidget(self._ver_switcher, 0, Qt.AlignVCenter)

            hdr_row.addStretch(1)
            if self._gh_url:
                self._btn_gh_notes = QPushButton(_txt(lang, 'update_view_release_notes_gh', default="View release notes on GitHub"))
                self._btn_gh_notes.setObjectName("btn_gh_notes")
                self._btn_gh_notes.setCursor(Qt.PointingHandCursor)
                self._btn_gh_notes.setStyleSheet(_gh_link_qss)
                self._btn_gh_notes.clicked.connect(lambda: self._open_url(self._active_gh_url or self._gh_url))
                hdr_row.addWidget(self._btn_gh_notes)
            notes_layout.addLayout(hdr_row)

            self._te_notes = QTextBrowser()
            self._te_notes.setObjectName("te_release_notes")
            self._te_notes.setReadOnly(True)
            self._te_notes.setOpenExternalLinks(True)
            self._te_notes.setFrameShape(QFrame.NoFrame)
            self._te_notes.document().setDocumentMargin(2)
            self._te_notes.setMinimumHeight(config.S(76))
            self._te_notes.setMaximumHeight(config.S(260))
            self._te_notes.setStyleSheet(f"""
                QTextBrowser#te_release_notes {{
                    background-color: transparent;
                    color: #cfd4d9;
                    border: none;
                    selection-background-color: #23a559;
                    selection-color: #ffffff;
                }}
                QTextBrowser#te_release_notes QScrollBar:vertical {{
                    background: transparent;
                    width: {max(6, config.S(7))}px;
                    margin: 2px 0px;
                }}
                QTextBrowser#te_release_notes QScrollBar::handle:vertical {{
                    background: #2b2f2d;
                    min-height: {config.S(24)}px;
                    border-radius: {max(2, config.S(3))}px;
                }}
                QTextBrowser#te_release_notes QScrollBar::handle:vertical:hover {{
                    background: #3d4440;
                }}
                QTextBrowser#te_release_notes QScrollBar::add-line:vertical,
                QTextBrowser#te_release_notes QScrollBar::sub-line:vertical,
                QTextBrowser#te_release_notes QScrollBar::add-page:vertical,
                QTextBrowser#te_release_notes QScrollBar::sub-page:vertical {{
                    background: transparent;
                    height: 0px;
                }}
            """)
            notes_layout.addWidget(self._te_notes)
            body.addWidget(notes_card)
            self._refresh_active_version_view()
        elif self._gh_url:
            link_row = QHBoxLayout()
            link_row.setContentsMargins(0, 0, 0, 0)
            self._btn_gh_notes = QPushButton(_txt(lang, 'update_view_release_notes_gh', default="View release notes on GitHub"))
            self._btn_gh_notes.setObjectName("btn_gh_notes")
            self._btn_gh_notes.setCursor(Qt.PointingHandCursor)
            self._btn_gh_notes.setStyleSheet(
                f"QPushButton#btn_gh_notes {{ background: transparent; border: none; padding: 0px;"
                f" min-width: 0px; color: #2fd072; font-size: {config.FS_PX(9.5)}px; font-weight: 500;"
                f" text-decoration: underline; }}"
                f" QPushButton#btn_gh_notes:hover {{ color: #5ce696; background: transparent; }}"
            )
            self._btn_gh_notes.clicked.connect(lambda: self._open_url(self._active_gh_url or self._gh_url))
            link_row.addWidget(self._btn_gh_notes)
            link_row.addStretch(1)
            body.addLayout(link_row)

        self._lbl_status = QLabel("")
        self._lbl_status.setObjectName("lbl_status")
        self._lbl_status.setWordWrap(True)
        self._lbl_status.hide()
        body.addWidget(self._lbl_status)

        body.addSpacing(config.S(8))

        btn_row = QHBoxLayout()

        self._btn_cancel = QPushButton(_txt(lang, 'update_notify_btn_cancel'))
        self._btn_cancel.setCursor(Qt.PointingHandCursor)
        self._btn_cancel.clicked.connect(self.close)
        btn_row.addWidget(self._btn_cancel)

        btn_row.addStretch()

        self._btn_dismiss = QPushButton(_txt(lang, 'update_notify_btn_dismiss'))
        self._btn_dismiss.setCursor(Qt.PointingHandCursor)
        self._btn_dismiss.clicked.connect(self._on_dismiss)
        btn_row.addWidget(self._btn_dismiss)

        btn_row.addSpacing(config.S(8))

        self._btn_primary = QPushButton(_txt(lang, 'update_notify_btn_update'))
        self._btn_primary.setObjectName("btn_primary")
        self._btn_primary.setCursor(Qt.PointingHandCursor)
        self._btn_primary.clicked.connect(self._on_update_now)

        btn_row.addWidget(self._btn_primary)
        body.addLayout(btn_row)

        fit_dialog_to_screen(self, config.S(660), config.S(500), reference_window=self.parentWidget())

    def _prepare_version_entries(self, version_notes) -> list:
        """Normalizes per-version release note entries (oldest -> newest) for the switcher."""
        raw = list(version_notes) if isinstance(version_notes, (list, tuple)) else []
        if not raw:
            cached = UpdateCheckThread._cached_result
            cached_list = list(UpdateCheckThread._cached_version_notes or [])
            if (
                cached
                and cached_list
                and str(cached[0]).lstrip("vV") == self._latest_ver.lstrip("vV")
                and (not self._release_notes or _format_release_notes_text(cached[3]) == self._release_notes)
            ):
                raw = cached_list

        cur_t = UpdateCheckThread._parse_version(self._current_ver) if self._current_ver else (0, 0, 0, 0, ())
        lat_t = UpdateCheckThread._parse_version(self._latest_ver) if self._latest_ver else None

        entries = []
        seen = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            ver = str(item.get("version") or item.get("tag") or "").strip().lstrip("vV")
            notes = _format_release_notes_text(item.get("notes") or "")
            if not ver or not notes or ver in seen:
                continue
            vt = UpdateCheckThread._parse_version(ver)
            if self._current_ver and vt <= cur_t:
                continue
            if lat_t is not None and vt > lat_t:
                continue
            seen.add(ver)
            entries.append({
                "version": ver,
                "tag": str(item.get("tag") or ver),
                "notes": notes,
                "url": str(item.get("url") or f"https://github.com/veritus-git/BadWords/releases/tag/{ver}"),
                "is_prerelease": bool(item.get("is_prerelease", False)) or is_prerelease_version(ver),
                "_vt": vt,
            })

        entries.sort(key=lambda e: e["_vt"])
        cleaned = [
            {k: v for k, v in e.items() if k != "_vt"}
            for e in entries
        ]

        if not cleaned and self._release_notes:
            cleaned = [{
                "version": self._latest_ver.lstrip("vV") or "latest",
                "tag": self._latest_ver,
                "notes": self._release_notes,
                "url": self._gh_url,
                "is_prerelease": self._is_prerelease,
            }]
        return cleaned

    def _step_version_notes(self, delta: int) -> None:
        if not self._version_entries:
            return
        nxt = max(0, min(len(self._version_entries) - 1, self._active_ver_idx + int(delta)))
        if nxt != self._active_ver_idx:
            self._active_ver_idx = nxt
            self._refresh_active_version_view()

    def _refresh_active_version_view(self) -> None:
        if not hasattr(self, "_te_notes") or self._te_notes is None:
            return
        if self._version_entries:
            entry = self._version_entries[self._active_ver_idx]
            md_text = entry.get("notes") or self._release_notes
            self._active_gh_url = entry.get("url") or self._gh_url
            ver_label = entry.get("version") or self._latest_ver
        else:
            md_text = self._release_notes
            self._active_gh_url = self._gh_url
            ver_label = self._latest_ver

        self._te_notes.setHtml(render_release_notes_html(md_text))

        if self._ver_switcher is not None and self._lbl_ver_current is not None:
            self._lbl_ver_current.setText(f"v{ver_label}")
            can_prev = self._active_ver_idx > 0
            can_next = self._active_ver_idx < (len(self._version_entries) - 1)
            ico_sz = max(10, config.S(11))

            self._btn_ver_prev.setEnabled(can_prev)
            self._btn_ver_prev.setIcon(QIcon(get_vector_pixmap(
                "chevron_left", size=ico_sz, color="#cfd4d9" if can_prev else "#454a47"
            )))
            self._btn_ver_next.setEnabled(can_next)
            self._btn_ver_next.setIcon(QIcon(get_vector_pixmap(
                "chevron_right", size=ico_sz, color="#cfd4d9" if can_next else "#454a47"
            )))

            self._btn_tooltips = {}
            if can_prev:
                prev_v = self._version_entries[self._active_ver_idx - 1]["version"]
                self._btn_tooltips[self._btn_ver_prev] = f"v{prev_v}"
                self._btn_ver_prev._bw_tooltip_managed = True
            if can_next:
                next_v = self._version_entries[self._active_ver_idx + 1]["version"]
                self._btn_tooltips[self._btn_ver_next] = f"v{next_v}"
                self._btn_ver_next._bw_tooltip_managed = True

    def _get_tooltip(self):
        from gui.widgets.tooltip import resolve_tooltip_widget
        mw = self.parentWidget()
        tip = getattr(mw, "shared_tooltip", None) if mw is not None else None
        return tip if tip is not None else resolve_tooltip_widget(self)

    def _ensure_ver_tooltip_timer(self):
        from PySide6.QtCore import QTimer
        from gui.widgets.tooltip import TOOLTIP_DELAY_MS
        t = getattr(self, "_ver_tt_timer", None)
        if t is None:
            t = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(TOOLTIP_DELAY_MS)
            t.timeout.connect(self._flush_ver_tooltip)
            self._ver_tt_timer = t
            self._ver_tt_target = None
        return t

    def _flush_ver_tooltip(self):
        obj = getattr(self, "_ver_tt_target", None)
        if obj is None or not obj.isVisible() or not obj.isEnabled():
            return
        txt = self._btn_tooltips.get(obj)
        if txt:
            self._get_tooltip().show_at(obj, txt)

    def _hide_ver_tooltip(self):
        t = getattr(self, "_ver_tt_timer", None)
        if t is not None:
            t.stop()
        self._ver_tt_target = None
        tip = self._get_tooltip()
        if tip is not None:
            tip.hide()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        from gui.widgets.tooltip import TOOLTIP_DELAY_MS
        if obj in (getattr(self, "_btn_ver_prev", None), getattr(self, "_btn_ver_next", None)):
            if event.type() == QEvent.Enter and obj.isEnabled():
                txt = self._btn_tooltips.get(obj)
                if txt:
                    self._ver_tt_target = obj
                    tip = self._get_tooltip()
                    if tip is not None and tip.isVisible():
                        self._ensure_ver_tooltip_timer().stop()
                        tip.show_at(obj, txt)
                    else:
                        self._ensure_ver_tooltip_timer().start(TOOLTIP_DELAY_MS)
            elif event.type() in (QEvent.Leave, QEvent.MouseButtonPress, QEvent.Hide, QEvent.Wheel):
                self._hide_ver_tooltip()
        return super().eventFilter(obj, event)

    def _on_update_now(self):
        self._btn_primary.setEnabled(False)
        self._btn_primary.setText(_txt(self._lang, 'update_notify_updating'))
        self._btn_dismiss.setEnabled(False)
        self._lbl_status.setText(_txt(self._lang, 'update_notify_wait'))
        self._lbl_status.setStyleSheet(f"color: #888; font-style: italic; font-size: {config.FS_PX(10)}px;")
        self._lbl_status.show()
        fit_dialog_to_screen(self, config.S(660), config.S(500), reference_window=self.parentWidget())

        url_primary  = self._UPDATE_SCRIPT
        url_fallback = self._UPDATE_SCRIPT_GL
        install_dir  = self._install_dir
        is_win       = self._is_win
        latest_ver   = self._latest_ver
        current_ver  = self._current_ver

        def _notify_done(success: bool, err: str) -> None:
            # INVARIANT (#032): Never read widget state or raise from a worker
            # thread if the WA_DeleteOnClose dialog was already destroyed.
            if safe_emit(self, self._update_done, success, err):
                return
            from osdoc import log_info, log_error
            if success:
                log_info("[UpdateCheck] Auto-update completed successfully (dialog closed).")
            else:
                log_error(f"[UpdateCheck] Auto-update failed (dialog closed): {err}")
                try:
                    from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                    if is_technical_update_error(err):
                        send_nonfatal_technical_report(
                            "Updater failure (dialog)",
                            err,
                            extra_context={"target_version": latest_ver, "current_version": current_ver},
                        )
                except Exception:
                    pass

        def _worker():
            os_doc = getattr(self._engine, 'os_doc', None) if self._engine is not None else None
            success, err = run_inline_updater_script(
                install_dir=install_dir,
                target_ver=latest_ver,
                is_win=is_win,
                urls=[url_primary, url_fallback],
                os_doc=os_doc,
            )
            _notify_done(success, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_done(self, success: bool, error_msg: str):
        from osdoc import log_info, log_error
        if not is_valid_qobj(self):
            if success:
                log_info("[UpdateCheck] Auto-update completed successfully (dialog closed).")
            else:
                log_error(f"[UpdateCheck] Auto-update failed (dialog closed): {error_msg}")
            return
        if success:
            log_info("[UpdateCheck] Auto-update completed successfully.")
            self._lbl_status.setText(_txt(self._lang, 'update_notify_success'))
            self._lbl_status.setStyleSheet(f"color: #39ff7a; font-size: {config.FS_PX(10)}px; font-style: normal;")
            self._btn_primary.hide()
            self._btn_dismiss.setText(_txt(self._lang, 'btn_close'))
            try:
                self._btn_dismiss.clicked.disconnect()
            except (RuntimeError, TypeError):
                pass
            self._btn_dismiss.clicked.connect(self.accept)
            self._btn_dismiss.setEnabled(True)
        else:
            log_error(f"[UpdateCheck] Auto-update failed: {error_msg}")
            try:
                from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                if is_technical_update_error(error_msg):
                    send_nonfatal_technical_report(
                        "Updater failure (dialog)",
                        error_msg,
                        extra_context={"target_version": self._latest_ver, "current_version": self._current_ver},
                    )
            except Exception:
                pass
            self._lbl_status.setText(_txt(self._lang, 'update_notify_failed'))
            self._lbl_status.setStyleSheet(f"color: #ed4245; font-size: {config.FS_PX(10)}px; font-style: normal;")
            self._btn_primary.setText(_txt(self._lang, 'update_notify_win_btn'))
            try:
                self._btn_primary.clicked.disconnect()
            except (RuntimeError, TypeError):
                pass
            self._btn_primary.clicked.connect(lambda: self._open_url(self._gh_url))
            self._btn_primary.setEnabled(True)
            self._btn_dismiss.setEnabled(True)
        fit_dialog_to_screen(self, config.S(660), config.S(500), reference_window=self.parentWidget())

    def _on_dismiss(self):
        self.reject()

    def closeEvent(self, event):
        tip = getattr(self.parentWidget(), "shared_tooltip", None) or getattr(self, "_local_tooltip", None)
        if tip is not None:
            try:
                tip.hide()
            except Exception:
                pass
        if hasattr(self, '_dwm_cloak'):
            self._dwm_cloak(True)
        event.accept()

    @staticmethod
    def _open_url(url: str):
        import webbrowser
        webbrowser.open(url)
