#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: support_service.py
ROLE: Core Engine Support Diagnostics Service (Point 22)
DESCRIPTION:
Decoupled in-memory support report packager (sanitized system info, logs,
configs, and screenshot attachments with safe Discord ZIP size cap),
webhook submission helper, cross-platform local path opener, and temp
screenshot cleanup helper. Zero Qt imports.
"""

import io
import os
import platform
import subprocess
import sys
import zipfile
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from startup.crash_report import (
    _MAX_LOG_BYTES,
    find_log_files,
    post_support_report,
    sanitize_crash_text,
)

# INVARIANT (Point 22): Support reports MUST scrub usernames, home dirs, private
# media paths, emails, and webhook URLs from logs, configs, and system info via
# startup.crash_report.sanitize_crash_text, enforce a safe ZIP/attachment size cap
# (<= 7.5 MB total for Discord webhook safety), and POST via
# startup.crash_report.post_support_report using stdlib urllib.request.

MAX_SUPPORT_ZIP_BYTES = 7_500_000
_ZIP_SAFETY_MARGIN = 4096


def collect_system_info_text(
    cat_tag: str,
    version: str,
    ui_scale_pct: int = 100,
    ui_scale_mode: str = "auto",
    resolve_info: Optional[Dict[str, Any]] = None,
    src_dir: Optional[str] = None,
) -> str:
    """Collect and sanitize a concise runtime system summary for support ZIPs."""
    os_sum = f"{platform.system()} {platform.release()} ({platform.machine()})".strip()
    res = resolve_info if isinstance(resolve_info, dict) else {}
    resolve_line = f"Resolve: {res.get('edition', 'Unknown')} {res.get('version', '')}".strip()
    lines = [
        f"Category: {cat_tag}",
        f"AppVersion: {version}",
        f"OS: {os_sum}",
        f"Python: {sys.version.split()[0]}",
        f"UI Scale: {ui_scale_pct}% ({ui_scale_mode})",
        resolve_line,
    ]
    return sanitize_crash_text("\n".join(lines), src_dir=src_dir)


def _read_tail_sanitized(file_path: str, max_bytes: int, src_dir: Optional[str]) -> Optional[bytes]:
    try:
        sz = os.path.getsize(file_path)
        with open(file_path, "rb") as lf:
            if sz > max_bytes:
                lf.seek(sz - max_bytes)
            raw_text = lf.read().decode("utf-8", errors="replace")
        return sanitize_crash_text(raw_text, src_dir=src_dir).encode("utf-8", errors="replace")
    except Exception:
        return None


def _unique_arc_name(name: str, seen: set) -> str:
    if name not in seen:
        seen.add(name)
        return name
    stem, ext = os.path.splitext(name)
    idx = 2
    while f"{stem}_{idx}{ext}" in seen:
        idx += 1
    unique = f"{stem}_{idx}{ext}"
    seen.add(unique)
    return unique


def _add_attachment_if_fits(
    buf: io.BytesIO,
    zf: zipfile.ZipFile,
    arc_name: str,
    raw_bytes: bytes,
    max_zip_bytes: int,
    allow_compressed_check: bool = False,
) -> bool:
    """Write attachment bytes only if the resulting archive stays within max_zip_bytes."""
    if not raw_bytes:
        return False
    remaining = max_zip_bytes - buf.tell() - _ZIP_SAFETY_MARGIN
    if remaining <= 0:
        return False
    if len(raw_bytes) <= remaining:
        zf.writestr(arc_name, raw_bytes)
        return True
    if not allow_compressed_check:
        return False
    # Probe deflated size in memory when raw text/bitmap exceeds remaining budget.
    probe = io.BytesIO()
    with zipfile.ZipFile(probe, "w", zipfile.ZIP_DEFLATED) as pz:
        pz.writestr(arc_name, raw_bytes)
    if probe.tell() <= remaining:
        zf.writestr(arc_name, raw_bytes)
        return True
    return False


def build_support_zip_bytes(
    cat_tag: str,
    os_doc: Any = None,
    attachments: Optional[Iterable[str]] = None,
    version: str = "Unknown",
    ui_scale_pct: int = 100,
    ui_scale_mode: str = "auto",
    image_resizer: Optional[Callable[[str], Optional[bytes]]] = None,
    max_zip_bytes: int = MAX_SUPPORT_ZIP_BYTES,
) -> bytes:
    """Package sanitized system info, logs, configs, and screenshots into an in-memory ZIP."""
    inst_dir = getattr(os_doc, "install_dir", "") if os_doc is not None else ""
    src_dir = inst_dir or None
    app_data_dir = getattr(os_doc, "data_dir", None) if os_doc is not None else None
    if not app_data_dir and os_doc is not None:
        settings_f = getattr(os_doc, "settings_file", "")
        if settings_f:
            app_data_dir = os.path.dirname(settings_f)

    res_info: Dict[str, Any] = {}
    if os_doc is not None and callable(getattr(os_doc, "get_resolve_installation_info", None)):
        try:
            maybe_info = os_doc.get_resolve_installation_info()
            if isinstance(maybe_info, dict):
                res_info = maybe_info
        except Exception:
            res_info = {}

    buf = io.BytesIO()
    seen_names = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        # 1. Sanitized system metadata
        sys_txt = collect_system_info_text(
            cat_tag=cat_tag,
            version=version,
            ui_scale_pct=ui_scale_pct,
            ui_scale_mode=ui_scale_mode,
            resolve_info=res_info,
            src_dir=src_dir,
        )
        zf.writestr(_unique_arc_name("system_info.txt", seen_names), sys_txt.encode("utf-8", errors="replace"))

        # 2. Mandatory sanitized diagnostic log(s), tail 256 KB
        log_candidates: List[str] = []
        primary_log = getattr(os_doc, "log_file", "") if os_doc is not None else ""
        if primary_log and os.path.isfile(primary_log):
            log_candidates.append(os.path.abspath(primary_log))
        else:
            try:
                for p in find_log_files(src_dir=src_dir, app_data_dir=app_data_dir):
                    ap = os.path.abspath(p)
                    if ap not in log_candidates:
                        log_candidates.append(ap)
            except Exception:
                pass

        for log_path in log_candidates:
            clean_log_bytes = _read_tail_sanitized(log_path, _MAX_LOG_BYTES, src_dir)
            if clean_log_bytes is not None:
                arc_name = _unique_arc_name(os.path.basename(log_path), seen_names)
                _add_attachment_if_fits(
                    buf, zf, arc_name, clean_log_bytes, max_zip_bytes, allow_compressed_check=True
                )

        # 3. Mandatory sanitized configuration files
        cfg_specs = []
        if os_doc is not None:
            u_file = getattr(os_doc, "user_file", os.path.join(inst_dir, "user.json") if inst_dir else "")
            s_file = getattr(os_doc, "settings_file", os.path.join(inst_dir, "settings.json") if inst_dir else "")
            p_file = getattr(os_doc, "legacy_pref_file", os.path.join(inst_dir, "pref.json") if inst_dir else "")
            cfg_specs = [("user.json", u_file), ("settings.json", s_file), ("pref.json", p_file)]

        for cfg_name, cfg_path in cfg_specs:
            if cfg_path and os.path.isfile(cfg_path):
                try:
                    with open(cfg_path, "r", encoding="utf-8", errors="replace") as cf:
                        clean_cfg = sanitize_crash_text(cf.read(), src_dir=src_dir)
                    raw_cfg = clean_cfg.encode("utf-8", errors="replace")
                    _add_attachment_if_fits(
                        buf,
                        zf,
                        _unique_arc_name(cfg_name, seen_names),
                        raw_cfg,
                        max_zip_bytes,
                        allow_compressed_check=True,
                    )
                except Exception:
                    pass

        # 4. Screenshot attachments (in-memory resize callback when provided)
        for idx, path in enumerate(attachments or []):
            if not path or not os.path.isfile(path):
                continue
            data: Optional[bytes] = None
            ext = os.path.splitext(path)[1] or ".bin"
            if image_resizer is not None:
                try:
                    resized = image_resizer(path)
                    if resized:
                        data = bytes(resized)
                        ext = ".jpg"
                except Exception:
                    data = None
            if data is None:
                try:
                    with open(path, "rb") as af:
                        data = af.read()
                except Exception:
                    continue
            arc_name = _unique_arc_name(f"screenshot_{idx + 1}{ext}", seen_names)
            _add_attachment_if_fits(
                buf, zf, arc_name, data, max_zip_bytes, allow_compressed_check=False
            )

    return buf.getvalue()


def submit_support_report(
    webhook_url: str,
    version: str,
    cat_tag: str,
    raw_title: str,
    body: str,
    email: str = "",
    os_doc: Any = None,
    attachments: Optional[Iterable[str]] = None,
    ui_scale_pct: int = 100,
    ui_scale_mode: str = "auto",
    image_resizer: Optional[Callable[[str], Optional[bytes]]] = None,
    timeout: int = 30,
    post_fn: Optional[Callable[..., Tuple[bool, str]]] = None,
) -> Tuple[bool, str]:
    """Build sanitized support diagnostics ZIP in memory and POST it to webhook_url."""
    tagged_title = f"[{cat_tag}] {raw_title}"
    if not webhook_url:
        try:
            from osdoc import log_info
            log_info("Webhook URL not defined in config, skipping actual HTTP POST.")
        except Exception:
            pass
        return True, ""

    zip_bytes = build_support_zip_bytes(
        cat_tag=cat_tag,
        os_doc=os_doc,
        attachments=attachments,
        version=version,
        ui_scale_pct=ui_scale_pct,
        ui_scale_mode=ui_scale_mode,
        image_resizer=image_resizer,
    )
    sender = post_fn or post_support_report
    return sender(
        webhook_url,
        version=version,
        title=tagged_title,
        body=body,
        email=email,
        zip_bytes=zip_bytes,
        timeout=timeout,
    )


def open_local_path_cross_platform(
    path: str,
    is_win: Optional[bool] = None,
    is_mac: Optional[bool] = None,
    qt_open_fn: Optional[Callable[[str], bool]] = None,
) -> bool:
    """
    Open a local file or folder cleanly across Windows, macOS, and Linux.
    Falls back to the parent directory when the file does not exist yet (e.g. fresh debug log).
    Never raises.
    """
    if not path:
        return False
    target = os.fspath(path)
    if not os.path.exists(target):
        parent = os.path.dirname(target)
        if parent and os.path.isdir(parent):
            target = parent
        else:
            return False

    if qt_open_fn is not None:
        try:
            if qt_open_fn(target):
                return True
        except Exception:
            pass

    win_flag = (sys.platform == "win32" or os.name == "nt") if is_win is None else bool(is_win)
    mac_flag = (sys.platform == "darwin") if is_mac is None else bool(is_mac)

    try:
        if win_flag:
            os.startfile(target)  # type: ignore[attr-defined]
            return True
        if mac_flag:
            subprocess.Popen(
                ["open", target],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        subprocess.Popen(
            ["xdg-open", target],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception:
        return False


def cleanup_temp_files(paths: Iterable[str]) -> int:
    """Safely delete temporary files (e.g. pasted clipboard screenshots) and return count removed."""
    removed = 0
    for path in list(paths or []):
        if not path:
            continue
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        except Exception:
            pass
    return removed
