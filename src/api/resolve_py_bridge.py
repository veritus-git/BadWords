#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: resolve_py_bridge.py
ROLE: Pure-Stdlib Python Bridge Server Inside DaVinci Resolve
DESCRIPTION:
Runs inside DaVinci Resolve's host Python script environment (Workspace -> Scripts
-> BadWords) across any host Python minor version (3.8 - 3.15+) without importing
third-party packages or BadWords's venv site-packages.

Conforms 1:1 to the file-mailbox + Fusion.prefs protocol consumed by
`ResolveBridgeClient` (`src/api/resolve_bridge.py`), covering:
- DaVinci Resolve Studio with External Scripting = None (or Python ABI mismatch)
- DaVinci Resolve Free < 21.1 (where Python Scripts menu entries are still supported)
"""

import base64
import json
import os
import platform
import random
import re
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# 1. Pure-Python Request Chunk Decoder (no Lua runtime required)
# ---------------------------------------------------------------------------

def _unescape_lua_short_string(raw: str) -> str:
    """Unescapes a standard Lua double/single-quoted string literal payload."""
    out: List[str] = []
    i = 0
    n = len(raw)
    esc_map = {
        "a": "\a",
        "b": "\b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "v": "\v",
        "\\": "\\",
        '"': '"',
        "'": "'",
    }
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in esc_map:
                out.append(esc_map[nxt])
                i += 2
                continue
            if nxt == "\n":
                out.append("\n")
                i += 2
                continue
            if nxt == "x" and i + 3 < n:
                try:
                    out.append(chr(int(raw[i + 2:i + 4], 16)))
                    i += 4
                    continue
                except ValueError:
                    pass
            if nxt.isdigit():
                j = i + 1
                while j < n and j < i + 4 and raw[j].isdigit():
                    j += 1
                try:
                    out.append(chr(int(raw[i + 1:j])))
                    i = j
                    continue
                except ValueError:
                    pass
        out.append(ch)
        i += 1
    return "".join(out)


def _skip_lua_ws(text: str, pos: int) -> int:
    n = len(text)
    while pos < n and text[pos] in (" ", "\t", "\r", "\n"):
        pos += 1
    return pos


def _read_lua_short_string(text: str, pos: int) -> Tuple[Optional[str], int]:
    if pos >= len(text) or text[pos] not in ('"', "'"):
        return None, pos
    quote = text[pos]
    i = pos + 1
    n = len(text)
    escaped = False
    while i < n:
        ch = text[i]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == quote:
            return _unescape_lua_short_string(text[pos + 1:i]), i + 1
        i += 1
    return None, pos


def _read_lua_long_string(text: str, pos: int) -> Tuple[Optional[str], int]:
    """Reads Lua long bracket literal `[=...=[...]=...=]` including optional leading newline strip."""
    n = len(text)
    if pos >= n or text[pos] != "[":
        return None, pos
    j = pos + 1
    while j < n and text[j] == "=":
        j += 1
    if j >= n or text[j] != "[":
        return None, pos
    eq_len = j - (pos + 1)
    close_seq = "]" + ("=" * eq_len) + "]"
    content_start = j + 1
    # Lua strips a single newline immediately after opening `[=...=[`
    if content_start < n:
        if text[content_start] == "\n":
            content_start += 1
        elif text[content_start:content_start + 2] == "\r\n":
            content_start += 2
    end_idx = text.find(close_seq, content_start)
    if end_idx == -1:
        return None, pos
    return text[content_start:end_idx], end_idx + len(close_seq)


def _read_lua_concat_expr(text: str, pos: int) -> Tuple[Optional[str], int]:
    """Reads one string or concatenated string expression (`"\\n" .. [=[...]=]`)."""
    parts: List[str] = []
    cur = _skip_lua_ws(text, pos)
    n = len(text)
    while cur < n:
        if text[cur] in ('"', "'"):
            s_val, nxt = _read_lua_short_string(text, cur)
            if s_val is None:
                return None, pos
            parts.append(s_val)
            cur = _skip_lua_ws(text, nxt)
        elif text[cur] == "[":
            l_val, nxt = _read_lua_long_string(text, cur)
            if l_val is None:
                return None, pos
            parts.append(l_val)
            cur = _skip_lua_ws(text, nxt)
        else:
            break
        if cur + 1 < n and text[cur:cur + 2] == "..":
            cur = _skip_lua_ws(text, cur + 2)
            continue
        break
    if not parts:
        return None, pos
    return "".join(parts), cur


def parse_request_lua(text: str) -> Optional[Dict[str, Any]]:
    """
    Safely parses a `request.lua` mailbox payload generated by `ResolveBridgeClient._encode_request`
    or a Bridge consumed marker without running a Lua interpreter.
    Returns None if malformed or truncated.
    """
    if not text or not isinstance(text, str):
        return None

    m_id = re.search(r'\breturn\s*\{.*?\bid\s*=\s*(["\'])', text, re.DOTALL)
    if not m_id:
        m_id = re.search(r'\bid\s*=\s*(["\'])', text)
    if not m_id:
        return None
    req_id, id_end = _read_lua_short_string(text, m_id.start(1))
    if not req_id:
        return None

    m_body = re.search(r'\bbody\s*=\s*', text[id_end:])
    if not m_body:
        if re.search(r'\bconsumed\s*=\s*true\b', text[id_end:]):
            return {"id": req_id, "consumed": True}
        return None
    pos = _skip_lua_ws(text, id_end + m_body.end())
    if pos >= len(text):
        return None

    if text[pos:].startswith("table.concat"):
        brace_open = text.find("{", pos)
        if brace_open == -1:
            return None
        cur = _skip_lua_ws(text, brace_open + 1)
        chunks: List[str] = []
        n = len(text)
        while cur < n:
            if text[cur] == "}":
                return {"id": req_id, "body": "".join(chunks)}
            elem, nxt = _read_lua_concat_expr(text, cur)
            if elem is None:
                return None
            chunks.append(elem)
            cur = _skip_lua_ws(text, nxt)
            if cur < n and text[cur] == ",":
                cur = _skip_lua_ws(text, cur + 1)
            elif cur < n and text[cur] == "}":
                return {"id": req_id, "body": "".join(chunks)}
            else:
                return None
        return None

    body_val, _ = _read_lua_concat_expr(text, pos)
    if body_val is None:
        return None
    return {"id": req_id, "body": body_val}


# ---------------------------------------------------------------------------
# 2. Platform, Mailbox Discovery & Atomic File / Fusion Prefs IPC
# ---------------------------------------------------------------------------

def _detect_platform_label() -> str:
    if sys.platform.startswith("win") or os.name == "nt":
        return "Windows"
    if sys.platform == "darwin" or platform.system() == "Darwin":
        return "OSX"
    return "Linux"


def _normalize_path(p: str, plat: str) -> str:
    if not p:
        return p
    if plat == "Windows":
        p = os.path.normpath(p.replace("/", "\\"))
        return p
    p = re.sub(r"/+", "/", p)
    if len(p) > 1:
        p = p.rstrip("/")
    return p


def get_all_mailbox_dirs(
    install_dir: Optional[str] = None,
    script_dir: Optional[str] = None,
) -> Tuple[List[str], bool]:
    """Discovers candidate mailbox dirs matching `ResolveBridgeClient._get_mailbox_dir`."""
    plat = _detect_platform_label()
    dirs: List[str] = []
    seen = set()

    def _add(d: Optional[str]) -> None:
        if not d:
            return
        norm = _normalize_path(d, plat)
        key = norm.lower() if plat == "Windows" else norm
        if key not in seen:
            seen.add(key)
            dirs.append(norm)

    env_home = os.environ.get("HOME") or os.path.expanduser("~")
    is_mas_sandbox = (plat == "OSX") and (
        (script_dir and "/Library/Containers/" in script_dir)
        or ("/Library/Containers/" in env_home)
    )

    if is_mas_sandbox:
        if script_dir:
            _add(os.path.join(script_dir, "bridge"))
        _add(os.path.join(env_home, "Library", "Application Support", "BadWords", "bridge"))

    if install_dir:
        _add(os.path.join(install_dir, "bridge"))
        _add(os.path.join(os.path.dirname(install_dir), "bridge"))
        if os.path.basename(install_dir) == "src":
            _add(os.path.join(os.path.dirname(install_dir), "bridge"))

    if script_dir:
        _add(os.path.join(script_dir, "bridge"))

    if plat == "Windows":
        local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        if local_app:
            _add(os.path.join(local_app, "BadWords", "bridge"))
        _add(r"C:\ProgramData\BadWords\bridge")
    elif plat == "OSX":
        _add(os.path.join(env_home, "Library", "Application Support", "BadWords", "bridge"))
    else:
        xdg = os.environ.get("XDG_DATA_HOME") or os.path.join(env_home, ".local", "share")
        _add(os.path.join(xdg, "BadWords", "bridge"))

    return dirs, is_mas_sandbox


def _write_atomic_text(dir_path: str, filename: str, text_content: str) -> bool:
    if not dir_path:
        return False
    tmp_path = os.path.join(dir_path, f"{filename}.tmp")
    dst_path = os.path.join(dir_path, filename)
    try:
        os.makedirs(dir_path, exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(text_content)
            f.flush()
        os.replace(tmp_path, dst_path)
        return True
    except Exception:
        try:
            if os.path.isfile(dst_path):
                os.remove(dst_path)
            if os.path.isfile(tmp_path):
                os.replace(tmp_path, dst_path)
                return True
        except Exception:
            pass
        try:
            with open(dst_path, "w", encoding="utf-8") as f:
                f.write(text_content)
                f.flush()
            return True
        except Exception:
            return False


def _flush_fusion_prefs(fu: Any) -> bool:
    if fu is None:
        return False
    save_fn = getattr(fu, "SavePrefs", None)
    if callable(save_fn):
        try:
            saved = save_fn()
            if saved is not False:
                return True
        except Exception:
            return False
    set_data_fn = getattr(fu, "SetData", None)
    if callable(set_data_fn):
        try:
            set_data_fn("BadWordsBridge.Flush", f"{int(time.time())}_{int(time.monotonic() * 1000)}")
            return True
        except Exception:
            return False
    return True


def _bridge_ack(req_id: str, req_dir: str, fu: Any) -> bool:
    file_ok = _write_atomic_text(req_dir, f"ack_{req_id}.txt", str(req_id))
    if fu is not None:
        try:
            fu.SetPrefs("Global.BadWordsBridge.Ack", str(req_id))
            if not file_ok:
                _flush_fusion_prefs(fu)
                return True
        except Exception:
            pass
    return file_ok


def _bridge_respond(req_id: str, result_obj: Dict[str, Any], req_dir: str, fu: Any) -> bool:
    try:
        json_str = json.dumps(result_obj, ensure_ascii=False, separators=(",", ":"))
    except Exception as exc:
        json_str = json.dumps({"error": f"JSON serialization error: {exc}"}, ensure_ascii=False)
    b64 = base64.b64encode(json_str.encode("utf-8", errors="replace")).decode("ascii")
    resp_str = f"{req_id}:{b64}"

    file_ok = _write_atomic_text(req_dir, f"response_{req_id}.json", resp_str)
    if file_ok:
        return True

    if fu is not None:
        try:
            fu.SetPrefs("Global.BadWordsBridge.Ack", str(req_id))
            fu.SetPrefs("Global.BadWordsBridge.Response", resp_str)
            _flush_fusion_prefs(fu)
            return True
        except Exception:
            pass
    return False


def _consume_request_file(req_path: str, req_id: str) -> None:
    for _ in range(3):
        try:
            if os.path.exists(req_path):
                os.remove(req_path)
            if not os.path.exists(req_path):
                return
        except Exception:
            time.sleep(0.015)
    if os.path.exists(req_path):
        try:
            with open(req_path, "w", encoding="utf-8") as f:
                f.write(f'return {{ id = "{req_id}", consumed = true }}\n')
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 3. Resolve API Coercion & Shared Helpers
# ---------------------------------------------------------------------------

def _as_list(val: Any) -> List[Any]:
    if val is None:
        return []
    if isinstance(val, (list, tuple)):
        return list(val)
    if isinstance(val, dict):
        def _sort_key(k: Any) -> Tuple[int, str]:
            try:
                return (0, f"{int(k):012d}")
            except Exception:
                return (1, str(k))
        return [val[k] for k in sorted(val.keys(), key=_sort_key)]
    try:
        return list(val)
    except Exception:
        return []


def _as_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or isinstance(val, bool):
            return default
        return int(float(val))
    except Exception:
        return default


def _as_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or isinstance(val, bool):
            return default
        return float(val)
    except Exception:
        return default


def _as_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    try:
        return str(val)
    except Exception:
        return default


def _is_truthy(val: Any) -> bool:
    return val is True or val == 1


def _is_audio_format_or_codec(fmt_val: Any, codec_val: Any) -> bool:
    f = str(fmt_val or "").lower()
    c = str(codec_val or "").lower()
    if "audio" in f or "audio" in c:
        return True
    audio_tokens = ("wav", "mp3", "aac", "flac", "aiff", "m4a", "ogg", "lpcm", "pcm")
    return f in audio_tokens or c in audio_tokens


def _dict_get_ci(tbl: Any, *keys: str, default: Any = None) -> Any:
    if not isinstance(tbl, dict):
        return default
    for k in keys:
        if k in tbl:
            return tbl[k]
    low_map = {str(k).lower(): v for k, v in tbl.items()}
    for k in keys:
        if k.lower() in low_map:
            return low_map[k.lower()]
    return default


# ---------------------------------------------------------------------------
# 4. Resolve Python Bridge Server & RPC Handlers (29 RPCs)
# ---------------------------------------------------------------------------

class ResolvePythonBridge:
    """
    Pure-stdlib RPC server implementing every BadWords Bridge handler over
    DaVinci Resolve's native Python API objects (`resolve`, `fusion`, `bmd`).
    """

    def __init__(
        self,
        resolve: Any = None,
        fusion: Any = None,
        bmd: Any = None,
        install_dir: Optional[str] = None,
        script_dir: Optional[str] = None,
    ):
        self.res_app = resolve
        self.fu = fusion
        self.bmd = bmd
        if self.fu is None and self.res_app is not None:
            try:
                fu_fn = getattr(self.res_app, "Fusion", None)
                if callable(fu_fn):
                    self.fu = fu_fn()
            except Exception:
                pass
        if self.res_app is None and self.fu is not None:
            try:
                gr_fn = getattr(self.fu, "GetResolve", None)
                if callable(gr_fn):
                    self.res_app = gr_fn()
            except Exception:
                pass
        if self.res_app is None and self.bmd is not None:
            try:
                sa_fn = getattr(self.bmd, "scriptapp", None)
                if callable(sa_fn):
                    self.res_app = sa_fn("Resolve")
            except Exception:
                pass

        self.platform = _detect_platform_label()
        self.install_dir = install_dir
        self.all_mailbox_dirs, self.is_mas_sandbox = get_all_mailbox_dirs(
            install_dir=install_dir,
            script_dir=script_dir,
        )
        self.mailbox_dir = self.all_mailbox_dirs[0] if self.all_mailbox_dirs else _normalize_path(
            os.path.join(os.path.expanduser("~"), ".local", "share", "BadWords", "bridge"),
            self.platform,
        )
        try:
            os.makedirs(self.mailbox_dir, exist_ok=True)
        except Exception:
            if self.all_mailbox_dirs:
                for cand in self.all_mailbox_dirs[1:]:
                    try:
                        os.makedirs(cand, exist_ok=True)
                        self.mailbox_dir = cand
                        break
                    except Exception:
                        pass

        self.instance_id = f"py_{int(time.monotonic() * 1000)}_{random.randint(100000, 999999)}"
        self.stop_token = f"stop_{self.instance_id}"
        self.probe_token = f"probe_{self.instance_id}"
        self.stop_snapshot = self.stop_token
        self.last_probe_acked = ""
        self.last_request_id = ""
        self.startup_superseded = False
        self._active_audio_jobs: Dict[str, Dict[str, Any]] = {}

        self._handlers: Dict[str, Callable[[Dict[str, Any]], Tuple[Dict[str, Any], Optional[Dict[str, Any]]]]] = {
            "Ping": self._h_ping,
            "GetTimelineInfo": self._h_get_timeline_info,
            "GetAudioTracks": self._h_get_audio_tracks,
            "GetTimelineTracks": self._h_get_timeline_tracks,
            "GetDirectAudioInfo": self._h_get_direct_audio_info,
            "StartAudioRender": self._h_start_audio_render,
            "PollAudioRender": self._h_poll_audio_render,
            "CancelAudioRender": self._h_cancel_audio_render,
            "RenderAudio": self._h_render_audio,
            "CheckComplexVideo": self._h_check_complex_video,
            "StartVideoProxyRender": self._h_start_video_proxy_render,
            "PollVideoProxyRender": self._h_poll_video_proxy_render,
            "CancelVideoProxyRender": self._h_cancel_video_proxy_render,
            "RenderVideoProxy": self._h_render_video_proxy,
            "ExportTimelineDrt": self._h_export_timeline_drt,
            "ExportTimelineXml": self._h_export_timeline_xml,
            "CreateNestedTimeline": self._h_create_nested_timeline,
            "AssembleNestedTimeline": self._h_assemble_nested_timeline,
            "ImportTimelineDrt": self._h_import_timeline_drt,
            "ImportTimelineXml": self._h_import_timeline_xml,
            "ImportTimeline": self._h_import_timeline,
            "SetCurrentTimeline": self._h_set_current_timeline,
            "JumpToSeconds": self._h_jump_to_seconds,
            "ReapplyClipColors": self._h_reapply_clip_colors,
            "OpenPage": self._h_open_page,
            "DeleteTimelineByName": self._h_delete_timeline_by_name,
            "DeleteClipsByColor": self._h_delete_clips_by_color,
            "GetTimelineStructure": self._h_get_timeline_structure,
            "Exit": self._h_exit,
        }

    # -- Helper lookups on Resolve objects --

    def _get_project(self) -> Tuple[Any, Optional[str]]:
        if self.res_app is None:
            return None, "Resolve API object not available"
        try:
            pm = self.res_app.GetProjectManager()
            if pm is None:
                return None, "GetProjectManager failed"
            proj = pm.GetCurrentProject()
            if proj is None:
                return None, "No project open in DaVinci Resolve"
            return proj, None
        except Exception as exc:
            return None, f"Failed to access current project: {exc}"

    @staticmethod
    def _find_timeline_by_name(proj: Any, timeline_name: Optional[str]) -> Any:
        # INVARIANT: Read-only handlers must use _find_timeline_by_name() without calling SetCurrentTimeline().
        if proj is None:
            return None
        cur = proj.GetCurrentTimeline()
        if not timeline_name:
            return cur
        if cur is not None and _as_str(cur.GetName()) == timeline_name:
            return cur
        count = _as_int(proj.GetTimelineCount(), 0)
        for i in range(1, count + 1):
            tl = proj.GetTimelineByIndex(i)
            if tl is not None and _as_str(tl.GetName()) == timeline_name:
                return tl
        return None

    @staticmethod
    def _timeline_unique_id(tl: Any) -> str:
        if tl is None:
            return ""
        try:
            fn = getattr(tl, "GetUniqueId", None)
            if callable(fn):
                uid = fn()
                if uid:
                    return str(uid)
        except Exception:
            pass
        return ""

    @classmethod
    def _is_same_timeline(cls, a: Any, b: Any) -> bool:
        """
        Compares two Resolve Timeline handles safely across PyRemoteObject wrappers.
        # INVARIANT: Resolve Python API returns distinct PyRemoteObject wrapper instances on every
        # GetTimelineByIndex() call without custom __eq__; never rely on `a != b` alone.
        """
        if a is None or b is None:
            return False
        if a is b:
            return True
        uid_a = cls._timeline_unique_id(a)
        uid_b = cls._timeline_unique_id(b)
        if uid_a and uid_b:
            return uid_a == uid_b
        return False

    @classmethod
    def _delete_uncolored_duplicate_timelines(cls, proj: Any, mp: Any, keep_tl: Any, target_name: str) -> None:
        """
        Deletes stale uncolored duplicate timelines sharing `target_name` while guaranteeing
        `keep_tl` (and at least one matching timeline overall) is NEVER deleted.
        """
        if not target_name or proj is None or mp is None:
            return
        try:
            total_tls = _as_int(proj.GetTimelineCount(), 0)
            matching: List[Any] = []
            for i in range(1, total_tls + 1):
                t = proj.GetTimelineByIndex(i)
                if t is not None and _as_str(t.GetName()) == target_name:
                    matching.append(t)
            if len(matching) <= 1:
                return
            remaining = len(matching)
            keep_uid = cls._timeline_unique_id(keep_tl)
            # Iterate oldest-first (1..N) so even if GetUniqueId() were ever unavailable,
            # stale duplicates are removed first and the newest imported timeline survives.
            for t in matching:
                if remaining <= 1:
                    break
                if keep_tl is not None and (cls._is_same_timeline(t, keep_tl) or (keep_uid and cls._timeline_unique_id(t) == keep_uid)):
                    continue
                if not cls._timeline_has_colored_clips(t):
                    mp.DeleteTimelines([t])
                    remaining -= 1
        except Exception:
            pass

    @classmethod
    def _resolve_and_activate_timeline(cls, proj: Any, timeline_name: Optional[str]) -> Any:
        if proj is None:
            return None
        cur = proj.GetCurrentTimeline()
        if not timeline_name:
            return cur
        if cur is not None and _as_str(cur.GetName()) == timeline_name:
            return cur
        tl = cls._find_timeline_by_name(proj, timeline_name)
        if tl is not None and not cls._is_same_timeline(tl, cur):
            try:
                proj.SetCurrentTimeline(tl)
            except Exception:
                pass
        return tl

    @staticmethod
    def _set_audio_track_enabled(tl: Any, idx: int, enabled: bool) -> bool:
        for meth in ("SetTrackEnable", "SetTrackEnabled"):
            fn = getattr(tl, meth, None)
            if callable(fn):
                try:
                    fn("audio", idx, enabled)
                    return True
                except Exception:
                    pass
        return False

    @staticmethod
    def _get_audio_track_enabled(tl: Any, idx: int) -> bool:
        for meth in ("GetTrackEnable", "GetIsTrackEnabled"):
            fn = getattr(tl, meth, None)
            if callable(fn):
                try:
                    return bool(fn("audio", idx))
                except Exception:
                    pass
        return True

    def _restore_audio_render_state(
        self,
        proj: Any,
        current_tl: Any,
        job_id: Optional[str],
        muted_tracks: List[int],
    ) -> None:
        if proj is not None:
            if job_id:
                try:
                    proj.DeleteRenderJob(job_id)
                except Exception:
                    pass
            try:
                proj.SetRenderSettings({"SelectAllFrames": 1})
            except Exception:
                pass
        if self.res_app is not None:
            try:
                self.res_app.OpenPage("edit")
            except Exception:
                pass
        if current_tl is not None and muted_tracks:
            for mi in muted_tracks:
                self._set_audio_track_enabled(current_tl, mi, True)

    @staticmethod
    def _find_rendered_audio_file(export_path: str, unique_id: str) -> Tuple[str, bool]:
        expected_wav = os.path.join(export_path, f"{unique_id}.wav")
        if os.path.isfile(expected_wav):
            return expected_wav, False
        for suffix in (".mov", ".mp4", ".m4a", "_A01.wav", "_01.wav"):
            cand = os.path.join(export_path, f"{unique_id}{suffix}")
            if os.path.isfile(cand):
                return cand, False
        return expected_wav, True

    def _queue_and_start_audio_render(self, proj: Any, req: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        export_path = _as_str(req.get("export_path"), "")
        unique_id = _as_str(req.get("unique_id"), "badwords_render")
        tl_name = req.get("timeline_name")
        track_indices = _as_list(req.get("track_indices"))
        end_frame_override = req.get("end_frame_override")

        current_tl = self._resolve_and_activate_timeline(proj, tl_name)
        if current_tl is None:
            return None, "Timeline not found"

        try:
            self.res_app.OpenPage("edit")
        except Exception:
            pass

        muted_tracks: List[int] = []
        if track_indices:
            a_count = _as_int(current_tl.GetTrackCount("audio"), 0)
            selected_set = {_as_int(x, -1) for x in track_indices}
            if len(selected_set) < a_count:
                for i in range(1, a_count + 1):
                    if i not in selected_set and self._get_audio_track_enabled(current_tl, i):
                        self._set_audio_track_enabled(current_tl, i, False)
                        muted_tracks.append(i)

        try:
            self.res_app.OpenPage("deliver")
        except Exception:
            pass
        try:
            proj.LoadRenderPreset("Audio Only")
        except Exception:
            pass
        try:
            proj.SetCurrentRenderMode(1)
        except Exception:
            pass

        try:
            cur_fc = proj.GetCurrentRenderFormatAndCodec()
            cf = str(_dict_get_ci(cur_fc, "format", default="")).lower()
            if cf not in ("wav", "wave"):
                fmts = proj.GetRenderFormats() or {}
                if isinstance(fmts, dict):
                    for k, v in fmts.items():
                        if str(v).lower() == "wav" or str(k).lower() == "wave":
                            codecs = proj.GetRenderCodecs(v) or proj.GetRenderCodecs(k) or {}
                            chosen_c = None
                            if isinstance(codecs, dict):
                                for cid in codecs.values():
                                    if "pcm" in str(cid).lower():
                                        chosen_c = cid
                                        break
                                if not chosen_c and codecs:
                                    chosen_c = next(iter(codecs.values()))
                            if chosen_c:
                                proj.SetCurrentRenderFormatAndCodec(v, chosen_c)
                            break
        except Exception:
            pass

        tl_start_frame = _as_int(current_tl.GetStartFrame(), 0)
        core_settings: Dict[str, Any] = {
            "TargetDir": export_path,
            "CustomName": unique_id,
            "ExportAudio": True,
            "ExportVideo": False,
        }
        ef_val = _as_int(end_frame_override, 0)
        if ef_val > 0:
            core_settings["SelectAllFrames"] = False
            core_settings["MarkIn"] = tl_start_frame
            core_settings["MarkOut"] = tl_start_frame + ef_val
        else:
            core_settings["SelectAllFrames"] = True

        ok_rs = False
        try:
            ok_rs = bool(proj.SetRenderSettings(core_settings) is not False)
        except Exception:
            ok_rs = False
        if not ok_rs:
            for partial in (
                {"TargetDir": export_path, "CustomName": unique_id},
                {"ExportVideo": False, "ExportAudio": True},
                (
                    {"SelectAllFrames": 0, "MarkIn": core_settings["MarkIn"], "MarkOut": core_settings["MarkOut"]}
                    if core_settings.get("SelectAllFrames") is False
                    else {"SelectAllFrames": 1}
                ),
            ):
                try:
                    proj.SetRenderSettings(partial)
                except Exception:
                    pass
        try:
            proj.SetRenderSettings({"AudioCodec": "wav", "AudioBitDepth": 16, "AudioSampleRate": 48000})
        except Exception:
            pass

        job_id = proj.AddRenderJob()
        if not job_id:
            self._restore_audio_render_state(proj, current_tl, None, muted_tracks)
            return None, "Failed to add render job"

        started = False
        for attempt_fn in (lambda: proj.StartRendering(job_id), lambda: proj.StartRendering()):
            try:
                res_s = attempt_fn()
                if res_s is True or res_s == 1 or res_s is None:
                    started = True
                    break
            except Exception:
                pass
        if not started:
            self._restore_audio_render_state(proj, current_tl, _as_str(job_id), muted_tracks)
            return None, "Failed to start audio render"

        return {
            "job_id": job_id,
            "export_path": export_path,
            "unique_id": unique_id,
            "timeline": current_tl,
            "muted_tracks": muted_tracks,
        }, None

    # -- Video proxy helpers --

    @staticmethod
    def _load_video_render_preset(proj: Any) -> Optional[str]:
        try:
            presets_raw = proj.GetRenderPresetList()
        except Exception:
            return None
        names: List[str] = []
        items = list(presets_raw.values()) if isinstance(presets_raw, dict) else _as_list(presets_raw)
        for item in items:
            pname = None
            if isinstance(item, str):
                pname = item
            elif isinstance(item, dict):
                pname = item.get("Name") or item.get("name") or item.get("PresetName")
            if isinstance(pname, str) and pname:
                names.append(pname)

        def _is_non_video(n: str) -> bool:
            low = n.lower()
            return any(tok in low for tok in ("audio", "xml", "aaf", "wav", "mp3", "aac", "flac"))

        chosen = None
        for target in ("custom export", "h.264 master", "h.265 master", "prores"):
            for pname in names:
                if pname.lower() == target:
                    chosen = pname
                    break
            if chosen:
                break
        if not chosen:
            for pname in names:
                if not _is_non_video(pname) and "prores" in pname.lower():
                    chosen = pname
                    break
        if not chosen:
            for pname in names:
                if not _is_non_video(pname):
                    chosen = pname
                    break
        if chosen:
            try:
                proj.LoadRenderPreset(chosen)
            except Exception:
                pass
        return chosen

    @classmethod
    def _collect_video_proxy_candidates(cls, proj: Any, preferred_codec_choice: str) -> List[Dict[str, str]]:
        cls._load_video_render_preset(proj)
        try:
            proj.SetCurrentRenderMode(1)
        except Exception:
            pass
        try:
            proj.SetRenderSettings({"ExportVideo": True, "ExportAudio": False})
        except Exception:
            pass

        fmts: Dict[str, Any] = {}
        try:
            raw_f = proj.GetRenderFormats()
            if isinstance(raw_f, dict):
                fmts = raw_f
        except Exception:
            fmts = {}

        ordered_fmts: List[Tuple[str, str]] = []
        seen_fmt = set()

        def _push_fmt(name: Any, ext: Any) -> None:
            ns, es = str(name or ""), str(ext or "")
            key = f"{ns}|{es}"
            if key not in seen_fmt:
                seen_fmt.add(key)
                ordered_fmts.append((ns, es))

        for want_ext in ("mp4", "mov", "avi", "mkv"):
            for k, v in fmts.items():
                ks, vs = str(k).lower(), str(v).lower()
                if vs == want_ext or ks == want_ext or (want_ext == "mov" and "quicktime" in ks):
                    _push_fmt(k, v)

        skip_exts = {"wav", "mp3", "aac", "flac", "aiff", "m4a", "ogg", "dpx", "exr", "tif", "tiff", "png", "jpg", "jpeg"}
        for k, v in fmts.items():
            ks, vs = str(k).lower(), str(v).lower()
            if "audio" not in ks and vs not in skip_exts:
                _push_fmt(k, v)

        fmt_entries: List[Tuple[Tuple[str, str], Dict[str, Any]]] = []
        for fname, fext in ordered_fmts:
            codecs = None
            for arg in (fext, fname):
                try:
                    c_tbl = proj.GetRenderCodecs(arg)
                    if isinstance(c_tbl, dict) and c_tbl:
                        codecs = c_tbl
                        break
                except Exception:
                    pass
            if codecs:
                fmt_entries.append(((fname, fext), codecs))

        def _is_excluded(desc: Any, cid: Any) -> bool:
            dl, cl = str(desc).lower(), str(cid).lower()
            return (
                "uncompressed" in dl
                or "uncompressed" in cl
                or "apvyuv" in dl
                or "apvyuv" in cl
                or cl.startswith("apv")
                or "apv " in dl
            )

        candidates: List[Dict[str, str]] = []
        seen_cand = set()

        def _push_cand(fe: Tuple[str, str], desc: Any, cid: Any) -> None:
            fname, fext = fe
            for f_arg in (fext, fname):
                if f_arg:
                    for c_arg in (str(cid), str(desc)):
                        if c_arg:
                            key = f"{f_arg}::{c_arg}"
                            if key not in seen_cand:
                                seen_cand.add(key)
                                candidates.append({
                                    "fmt_arg": str(f_arg),
                                    "codec_id": c_arg,
                                    "ext": fext,
                                    "desc": str(desc),
                                })

        pref_codec = str(preferred_codec_choice or "auto").lower()
        user_pat_map = {
            "h264": [r"h264", r"h\.264", r"avc"],
            "h265": [r"h265", r"hevc"],
            "dnxhr_lb": [r"dnxhr_lb", r"dnxhr lb", r"dnxhrlb", r"dnxhr"],
            "prores_proxy": [r"prores422proxy", r"proxy", r"prores422lt", r"prores"],
            "mjpeg": [r"mjpeg", r"photojpeg", r"jpeg"],
            "cineform": [r"cineform", r"cfhd"],
        }
        if pref_codec and pref_codec != "auto":
            user_pats = user_pat_map.get(pref_codec, [re.escape(pref_codec)])
            for pat in user_pats:
                rx = re.compile(pat)
                for fe, codecs in fmt_entries:
                    for desc, cid in codecs.items():
                        if not _is_excluded(desc, cid):
                            if rx.search(str(cid).lower()) or rx.search(str(desc).lower()):
                                _push_cand(fe, desc, cid)

        preferred_patterns = [
            r"h264", r"h\.264", r"avc",
            r"dnxhr_lb", r"dnxhr lb",
            r"mjpeg", r"photojpeg", r"jpeg",
            r"prores422proxy", r"prores.*proxy", r"prores422lt",
            r"cineform", r"cfhd",
            r"dnxhr_sq", r"dnxhr sq", r"dnxhr", r"dnxhd",
            r"gv_hq", r"grass",
            r"vp9", r"av1", r"h265", r"hevc",
            r"mpeg4", r"mp4v",
        ]
        for pat in preferred_patterns:
            rx = re.compile(pat)
            for fe, codecs in fmt_entries:
                for desc, cid in codecs.items():
                    if not _is_excluded(desc, cid):
                        if rx.search(str(cid).lower()) or rx.search(str(desc).lower()):
                            _push_cand(fe, desc, cid)

        for fe, codecs in fmt_entries:
            for desc, cid in codecs.items():
                if not _is_excluded(desc, cid):
                    _push_cand(fe, desc, cid)

        for fe, codecs in fmt_entries:
            for desc, cid in codecs.items():
                _push_cand(fe, desc, cid)

        return candidates

    @staticmethod
    def _find_rendered_proxy_file(export_path: str, unique_id: str) -> Optional[str]:
        for ext in (".mp4", ".mov", ".avi", ".mkv", ".mxf"):
            cand = os.path.join(export_path, f"{unique_id}{ext}")
            if os.path.isfile(cand):
                return cand
        return None

    def _queue_and_start_video_proxy_render(self, proj: Any, req: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        export_path = _as_str(req.get("export_path"), "")
        if self.platform != "Windows":
            export_path = export_path.replace("\\", "/")
        unique_id = _as_str(req.get("unique_id"), "BW_timeline_preview")
        tl_name = req.get("timeline_name")
        proxy_w = _as_int(req.get("proxy_width"), 640)
        proxy_h = _as_int(req.get("proxy_height"), 360)
        if proxy_w < 320 or proxy_h < 180:
            proxy_w, proxy_h = 640, 360
        proxy_codec_pref = _as_str(req.get("proxy_codec"), "auto")

        current_tl = self._resolve_and_activate_timeline(proj, tl_name)
        if current_tl is None:
            return None, "Timeline not found"

        try:
            self.res_app.OpenPage("deliver")
        except Exception:
            pass

        candidates = self._collect_video_proxy_candidates(proj, proxy_codec_pref)
        if not candidates:
            try:
                self.res_app.OpenPage("edit")
            except Exception:
                pass
            return None, "No compatible video render format/codec found"

        skip_pairs = {str(x) for x in _as_list(req.get("skip_pairs"))}
        skip_descs = {str(x) for x in _as_list(req.get("skip_descs"))}
        last_err = "Failed to start video render"
        attempts = 0
        succeeded_desc = set()

        for cand in candidates:
            pair_key = f"{cand['fmt_arg']}::{cand['codec_id']}"
            desc_key = cand["desc"]
            ext_desc_key = f"{cand['ext'] or cand['fmt_arg']}::{desc_key}"
            if pair_key in skip_pairs or desc_key in skip_descs or ext_desc_key in succeeded_desc:
                continue
            try:
                proj.SetCurrentRenderMode(1)
                proj.SetRenderSettings({"ExportVideo": True, "ExportAudio": False})
                ok_set = proj.SetCurrentRenderFormatAndCodec(cand["fmt_arg"], cand["codec_id"])
            except Exception:
                ok_set = False
            if not _is_truthy(ok_set):
                continue

            try:
                cur_fc = proj.GetCurrentRenderFormatAndCodec()
                if isinstance(cur_fc, dict) and _is_audio_format_or_codec(
                    _dict_get_ci(cur_fc, "format", default=""),
                    _dict_get_ci(cur_fc, "codec", default=""),
                ):
                    continue
            except Exception:
                pass

            attempts += 1
            succeeded_desc.add(ext_desc_key)
            for use_scaled in (True, False):
                r_settings = {
                    "TargetDir": export_path,
                    "CustomName": unique_id,
                    "ExportAudio": False,
                    "ExportVideo": True,
                    "SelectAllFrames": True,
                }
                ok_rs = False
                try:
                    ok_rs = bool(proj.SetRenderSettings(r_settings) is not False)
                except Exception:
                    ok_rs = False
                if not ok_rs:
                    try:
                        ok_rs = bool(proj.SetRenderSettings({"TargetDir": export_path, "CustomName": unique_id}) is not False)
                        proj.SetRenderSettings({"SelectAllFrames": 1})
                        proj.SetRenderSettings({"ExportVideo": True})
                        proj.SetRenderSettings({"ExportAudio": False})
                    except Exception:
                        ok_rs = False

                scale_ok = True
                if use_scaled and ok_rs:
                    try:
                        if proj.SetRenderSettings({"FormatWidth": proxy_w, "FormatHeight": proxy_h}) is False:
                            scale_ok = False
                    except Exception:
                        scale_ok = False

                if not ok_rs:
                    last_err = f"SetRenderSettings rejected video proxy settings (format={cand['fmt_arg']}, codec={cand['codec_id']})"
                elif not scale_ok:
                    last_err = f"SetRenderSettings rejected {proxy_w}x{proxy_h} scaling (format={cand['fmt_arg']}, codec={cand['codec_id']})"
                else:
                    still_audio = False
                    try:
                        cur_fc2 = proj.GetCurrentRenderFormatAndCodec()
                        if isinstance(cur_fc2, dict):
                            still_audio = _is_audio_format_or_codec(
                                _dict_get_ci(cur_fc2, "format", default=""),
                                _dict_get_ci(cur_fc2, "codec", default=""),
                            )
                    except Exception:
                        pass
                    if still_audio:
                        last_err = "Resolve reverted render format to audio before AddRenderJob"
                    else:
                        job_id = proj.AddRenderJob()
                        if job_id:
                            started = False
                            for fn in (lambda: proj.StartRendering(job_id), lambda: proj.StartRendering()):
                                try:
                                    if _is_truthy(fn()):
                                        started = True
                                        break
                                except Exception:
                                    pass
                            if started:
                                return {
                                    "job_id": job_id,
                                    "export_path": export_path,
                                    "unique_id": unique_id,
                                    "format": cand["fmt_arg"],
                                    "codec": cand["codec_id"],
                                    "desc": desc_key,
                                    "ext": cand["ext"],
                                }, None
                            try:
                                proj.DeleteRenderJob(job_id)
                            except Exception:
                                pass
                            last_err = f"Resolve refused to start video render (format={cand['fmt_arg']}, codec={cand['codec_id']})"
                        else:
                            last_err = f"Failed to add video render job (format={cand['fmt_arg']}, codec={cand['codec_id']})"

            if attempts >= 12:
                break

        try:
            self.res_app.OpenPage("edit")
        except Exception:
            pass
        return None, last_err

    # -- Timeline lookup / cleanup helpers --

    @staticmethod
    def _find_tl_mediapool_item(folder: Any, name: str, timeline_only: bool = True) -> Any:
        if folder is None:
            return None
        for clip in _as_list(folder.GetClipList()):
            try:
                if _as_str(clip.GetName()) == name:
                    if not timeline_only:
                        return clip
                    props = clip.GetClipProperty() or {}
                    if isinstance(props, dict) and props.get("Type") == "Timeline":
                        return clip
            except Exception:
                pass
        for sf in _as_list(folder.GetSubFolderList()):
            found = ResolvePythonBridge._find_tl_mediapool_item(sf, name, timeline_only=timeline_only)
            if found is not None:
                return found
        return None

    @staticmethod
    def _timeline_has_colored_clips(tl: Any) -> bool:
        for tt in ("video", "audio"):
            tc = _as_int(tl.GetTrackCount(tt), 0)
            for tr in range(1, tc + 1):
                for it in _as_list(tl.GetItemListInTrack(tt, tr)):
                    try:
                        c = it.GetClipColor()
                        if c and str(c) not in ("", "None", "null"):
                            return True
                    except Exception:
                        pass
        return False

    # -- RPC Handlers --

    def _h_ping(self, _req: Dict[str, Any]):
        return {"ok": True, "message": "Pong", "platform": self.platform, "backend": "python"}, None

    def _h_get_timeline_info(self, _req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        proj_name = _as_str(proj.GetName(), "")
        tl_count = _as_int(proj.GetTimelineCount(), 0)
        timelines: List[str] = []
        for i in range(1, tl_count + 1):
            tl = proj.GetTimelineByIndex(i)
            if tl is not None:
                timelines.append(_as_str(tl.GetName(), f"Timeline {i}"))

        current_tl = proj.GetCurrentTimeline()
        current_tl_name = ""
        fps = 24.0
        start_frame = 0
        if current_tl is not None:
            current_tl_name = _as_str(current_tl.GetName(), "")
            fps = _as_float(current_tl.GetSetting("timelineFrameRate"), 24.0) or 24.0
            start_frame = _as_int(current_tl.GetStartFrame(), 0)
        else:
            try:
                fps = _as_float(proj.GetSetting("timelineFrameRate"), 24.0) or 24.0
            except Exception:
                pass

        prod_name = ""
        ver_str = ""
        try:
            prod_name = _as_str(self.res_app.GetProductName(), "")
        except Exception:
            pass
        try:
            ver_str = _as_str(self.res_app.GetVersionString(), "")
        except Exception:
            ver_str = ""
        if not ver_str:
            try:
                v = self.res_app.GetVersion()
                if isinstance(v, (list, tuple)):
                    ver_str = ".".join(str(x) for x in v[:3])
                elif v:
                    ver_str = _as_str(v, "")
            except Exception:
                pass

        return {
            "ok": True,
            "project": proj_name,
            "current_timeline": current_tl_name,
            "timelines": timelines,
            "fps": fps,
            "start_frame": start_frame,
            "product_name": prod_name,
            "version": ver_str,
        }, None

    def _h_get_audio_tracks(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl = self._find_timeline_by_name(proj, req.get("timeline_name"))
        if tl is None:
            return {"error": "Timeline not found"}, None
        track_count = _as_int(tl.GetTrackCount("audio"), 0)
        tracks = [
            {"index": i, "name": _as_str(tl.GetTrackName("audio", i), f"Audio {i}")}
            for i in range(1, track_count + 1)
        ]
        return {"ok": True, "tracks": tracks}, None

    def _h_get_timeline_tracks(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl = self._find_timeline_by_name(proj, req.get("timeline_name"))
        if tl is None:
            return {"error": "Timeline not found"}, None

        a_count = _as_int(tl.GetTrackCount("audio"), 0)
        a_tracks: List[Dict[str, Any]] = []
        for i in range(1, a_count + 1):
            t_name = _as_str(tl.GetTrackName("audio", i), f"Audio {i}")
            st = ""
            try:
                st = _as_str(tl.GetTrackSubType("audio", i), "")
            except Exception:
                pass
            a_tracks.append({"index": i, "name": t_name, "subtype": st})

        v_count = _as_int(tl.GetTrackCount("video"), 0)
        v_tracks = [
            {"index": i, "name": _as_str(tl.GetTrackName("video", i), f"Video {i}")}
            for i in range(1, v_count + 1)
        ]
        return {"ok": True, "audio_tracks": a_tracks, "video_tracks": v_tracks}, None

    def _h_get_direct_audio_info(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl = self._find_timeline_by_name(proj, req.get("timeline_name"))
        if tl is None:
            return {"error": "Timeline not found"}, None

        raw_indices = _as_list(req.get("track_indices"))
        if raw_indices:
            track_indices = [_as_int(i, 1) for i in raw_indices]
        else:
            total_tracks = _as_int(tl.GetTrackCount("audio"), 0)
            track_indices = list(range(1, total_tracks + 1))

        tl_start_f = _as_int(tl.GetStartFrame(), 0)
        tl_fps = _as_float(tl.GetSetting("timelineFrameRate"), 0.0)
        clips: List[Dict[str, Any]] = []
        requires_render = False
        render_reason = ""

        for tr_idx in track_indices:
            track_enabled = True
            try:
                if hasattr(tl, "GetIsTrackEnabled") and tl.GetIsTrackEnabled("audio", tr_idx) is False:
                    track_enabled = False
            except Exception:
                pass
            if not track_enabled:
                if raw_indices:
                    requires_render = True
                    render_reason = "track_disabled"
                continue
            for item in _as_list(tl.GetItemListInTrack("audio", tr_idx)):
                clip_enabled = True
                try:
                    if hasattr(item, "GetClipEnabled") and item.GetClipEnabled() is False:
                        clip_enabled = False
                        requires_render = True
                        render_reason = "clip_disabled"
                except Exception:
                    pass
                clip_speed = 100.0
                try:
                    sp = _as_str(item.GetProperty("Clip Speed"), "").replace("%", "").strip()
                    if sp:
                        clip_speed = float(sp)
                        if abs(clip_speed - 100.0) > 0.5:
                            requires_render = True
                            render_reason = "clip_speed"
                except Exception:
                    pass
                audio_fx = ""
                try:
                    audio_fx = _as_str(item.GetProperty("Audio FX"), "").strip()
                    if audio_fx not in ("", "0", "None", "false", "nil"):
                        requires_render = True
                        render_reason = "audio_fx"
                except Exception:
                    pass

                clip_name = _as_str(item.GetName(), "")
                start_f = _as_int(item.GetStart(), 0)
                dur_f = _as_int(item.GetDuration(), 0)
                end_f = (start_f + dur_f) if (item.GetStart() is not None and item.GetDuration() is not None) else _as_int(item.GetEnd(), 0)
                rel_start_f = max(0, start_f - tl_start_f)
                left_offset = 0
                try:
                    left_offset = _as_int(item.GetLeftOffset(), 0)
                except Exception:
                    pass
                file_path = ""
                try:
                    mp_item = item.GetMediaPoolItem()
                    if mp_item is not None:
                        file_path = _as_str(mp_item.GetClipProperty("File Path"), "")
                except Exception:
                    pass
                clips.append({
                    "track_index": tr_idx,
                    "track_type": "audio",
                    "name": clip_name,
                    "start_frame": start_f,
                    "rel_start_frame": rel_start_f,
                    "end_frame": end_f,
                    "duration": dur_f,
                    "left_offset": left_offset,
                    "file_path": file_path,
                    "clip_enabled": clip_enabled,
                    "clip_speed": clip_speed,
                    "audio_fx": audio_fx,
                })

        v_count = _as_int(tl.GetTrackCount("video"), 0)
        for v_idx in range(1, v_count + 1):
            for item in _as_list(tl.GetItemListInTrack("video", v_idx)):
                try:
                    mp_item = item.GetMediaPoolItem()
                    if mp_item is None:
                        continue
                    fp = _as_str(mp_item.GetClipProperty("File Path"), "")
                    if fp:
                        v_start = _as_int(item.GetStart(), 0)
                        clips.append({
                            "track_index": v_idx,
                            "track_type": "video",
                            "name": _as_str(item.GetName(), ""),
                            "start_frame": v_start,
                            "rel_start_frame": max(0, v_start - tl_start_f),
                            "end_frame": _as_int(item.GetEnd(), 0),
                            "duration": _as_int(item.GetDuration(), 0),
                            "file_path": fp,
                        })
                except Exception:
                    pass

        return {
            "ok": True,
            "clips": clips,
            "start_frame": tl_start_f,
            "tl_start_frame": tl_start_f,
            "fps": tl_fps,
            "requires_render": requires_render,
            "render_reason": render_reason,
        }, None

    def _h_start_audio_render(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        info, r_err = self._queue_and_start_audio_render(proj, req or {})
        if not info:
            return {"error": r_err or "Failed to start audio render"}, None
        job_key = str(info["job_id"])
        self._active_audio_jobs[job_key] = {
            "tl": info["timeline"],
            "muted_tracks": info["muted_tracks"],
            "export_path": info["export_path"],
            "unique_id": info["unique_id"],
        }
        return {
            "ok": True,
            "job_id": info["job_id"],
            "export_path": info["export_path"],
            "unique_id": info["unique_id"],
        }, None

    def _h_poll_audio_render(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        job_id = req.get("job_id")
        ctx = self._active_audio_jobs.get(str(job_id)) if job_id else None
        export_path = (ctx and ctx["export_path"]) or _as_str(req.get("export_path"), "")
        unique_id = (ctx and ctx["unique_id"]) or _as_str(req.get("unique_id"), "badwords_render")
        current_tl = (ctx and ctx["tl"]) or proj.GetCurrentTimeline()
        muted_tracks = (ctx and ctx["muted_tracks"]) or []

        status = None
        if job_id:
            try:
                status = proj.GetRenderJobStatus(job_id)
            except Exception:
                pass
        in_prog = False
        try:
            in_prog = _is_truthy(proj.IsRenderingInProgress())
        except Exception:
            pass

        s_job = ""
        pct = 0.0
        if isinstance(status, dict):
            s_job = _as_str(_dict_get_ci(status, "JobStatus", "Status", default=""), "")
            pct = _as_float(_dict_get_ci(status, "CompletionPercentage", default=0), 0.0)

        if s_job in ("Complete", "Completed"):
            self._restore_audio_render_state(proj, current_tl, _as_str(job_id), muted_tracks)
            if job_id:
                self._active_audio_jobs.pop(str(job_id), None)
            fpath, verify_dir = self._find_rendered_audio_file(export_path, unique_id)
            return {
                "ok": True,
                "state": "complete",
                "progress": 100,
                "file_path": fpath,
                "verify_in_dir": verify_dir,
            }, None
        if s_job in ("Cancelled", "Failed"):
            self._restore_audio_render_state(proj, current_tl, _as_str(job_id), muted_tracks)
            if job_id:
                self._active_audio_jobs.pop(str(job_id), None)
            return {"ok": False, "state": "failed", "error": f"Render job {s_job}"}, None
        if not status and not in_prog:
            self._restore_audio_render_state(proj, current_tl, _as_str(job_id), muted_tracks)
            if job_id:
                self._active_audio_jobs.pop(str(job_id), None)
            fpath, verify_dir = self._find_rendered_audio_file(export_path, unique_id)
            if not verify_dir:
                return {"ok": True, "state": "complete", "progress": 100, "file_path": fpath, "verify_in_dir": False}, None
            return {"ok": False, "state": "failed", "error": "Audio render job disappeared before completing"}, None

        return {
            "ok": True,
            "state": "rendering" if in_prog else (s_job.lower() if s_job else "ready"),
            "job_status": s_job,
            "in_progress": in_prog,
            "progress": pct,
        }, None

    def _h_cancel_audio_render(self, req: Dict[str, Any]):
        if self.res_app is None:
            return {"ok": True}, None
        proj = None
        try:
            pm = self.res_app.GetProjectManager()
            proj = pm.GetCurrentProject() if pm else None
        except Exception:
            proj = None
        job_id = req.get("job_id")
        ctx = self._active_audio_jobs.get(str(job_id)) if job_id else None
        current_tl = (ctx and ctx["tl"]) or (proj.GetCurrentTimeline() if proj else None)
        muted_tracks = (ctx and ctx["muted_tracks"]) or []
        if proj is not None:
            try:
                proj.StopRendering()
            except Exception:
                pass
        self._restore_audio_render_state(proj, current_tl, _as_str(job_id), muted_tracks)
        if job_id:
            self._active_audio_jobs.pop(str(job_id), None)
        return {"ok": True}, None

    def _h_render_audio(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        info, r_err = self._queue_and_start_audio_render(proj, req or {})
        if not info:
            return {"error": r_err or "Failed to start audio render"}, None

        job_id = info["job_id"]
        render_error = None
        while True:
            time.sleep(0.25)
            status = proj.GetRenderJobStatus(job_id)
            if isinstance(status, dict):
                s_job = _as_str(_dict_get_ci(status, "JobStatus", "Status", default=""), "")
                if s_job in ("Complete", "Completed"):
                    break
                if s_job in ("Cancelled", "Failed"):
                    render_error = f"Render job {s_job}"
                    break
            else:
                break

        self._restore_audio_render_state(proj, info["timeline"], _as_str(job_id), info["muted_tracks"])
        if render_error:
            return {"error": render_error}, None
        fpath, verify_dir = self._find_rendered_audio_file(info["export_path"], info["unique_id"])
        out: Dict[str, Any] = {"ok": True, "file_path": fpath}
        if verify_dir:
            out["verify_in_dir"] = True
        return out, None

    def _h_check_complex_video(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"ok": False, "error": err}, None
        tl = self._find_timeline_by_name(proj, req.get("timeline_name"))
        if tl is None:
            return {"ok": False, "error": "Timeline not found"}, None

        v_count = _as_int(tl.GetTrackCount("video"), 0)
        if v_count > 1:
            for i in range(2, v_count + 1):
                if _as_list(tl.GetItemListInTrack("video", i)):
                    return {"ok": True, "is_complex": True, "reason": "Multiple active video tracks"}, None

        prev_end = None
        for it in _as_list(tl.GetItemListInTrack("video", 1)):
            s_f = _as_int(it.GetStart(), 0)
            dur_f = _as_int(it.GetDuration(), 0)
            left_off = 0
            try:
                left_off = _as_int(it.GetLeftOffset(), 0)
            except Exception:
                pass
            if left_off > 0:
                return {"ok": True, "is_complex": True, "reason": "Trimmed in-point"}, None
            if prev_end is not None and s_f != prev_end:
                return {"ok": True, "is_complex": True, "reason": "Gaps or cuts between video items"}, None
            prev_end = s_f + dur_f
            if it.GetMediaPoolItem() is None:
                return {"ok": True, "is_complex": True, "reason": "Fusion title or generator"}, None

        return {"ok": True, "is_complex": False}, None

    def _h_start_video_proxy_render(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        info, r_err = self._queue_and_start_video_proxy_render(proj, req or {})
        if not info:
            return {"error": r_err or "Failed to start video proxy render"}, None
        info["ok"] = True
        return info, None

    def _h_poll_video_proxy_render(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        job_id = req.get("job_id")
        export_path = _as_str(req.get("export_path"), "")
        if self.platform != "Windows":
            export_path = export_path.replace("\\", "/")
        unique_id = _as_str(req.get("unique_id"), "BW_timeline_preview")

        status = None
        if job_id:
            try:
                status = proj.GetRenderJobStatus(job_id)
            except Exception:
                pass
        in_prog = False
        try:
            in_prog = _is_truthy(proj.IsRenderingInProgress())
        except Exception:
            pass

        s_job = ""
        pct = 0.0
        if isinstance(status, dict):
            s_job = _as_str(_dict_get_ci(status, "JobStatus", "Status", default=""), "")
            pct = _as_float(_dict_get_ci(status, "CompletionPercentage", default=0), 0.0)

        if s_job in ("Complete", "Completed"):
            if job_id:
                try:
                    proj.DeleteRenderJob(job_id)
                except Exception:
                    pass
            try:
                proj.SetRenderSettings({"SelectAllFrames": True})
            except Exception:
                pass
            try:
                self.res_app.OpenPage("edit")
            except Exception:
                pass
            fpath = self._find_rendered_proxy_file(export_path, unique_id)
            if fpath:
                return {"ok": True, "state": "complete", "progress": 100, "file_path": fpath}, None
            return {"ok": False, "state": "failed", "error": "Rendered proxy file not found after completion"}, None

        if s_job in ("Cancelled", "Failed"):
            if job_id:
                try:
                    proj.DeleteRenderJob(job_id)
                except Exception:
                    pass
            try:
                proj.SetRenderSettings({"SelectAllFrames": True})
            except Exception:
                pass
            try:
                self.res_app.OpenPage("edit")
            except Exception:
                pass
            return {"ok": False, "state": "failed", "error": f"Render job {s_job}"}, None

        if not status and not in_prog:
            fpath = self._find_rendered_proxy_file(export_path, unique_id)
            try:
                self.res_app.OpenPage("edit")
            except Exception:
                pass
            if fpath:
                return {"ok": True, "state": "complete", "progress": 100, "file_path": fpath}, None
            return {"ok": False, "state": "failed", "error": "Render job disappeared before completing"}, None

        return {
            "ok": True,
            "state": "rendering" if in_prog else (s_job.lower() if s_job else "ready"),
            "job_status": s_job,
            "in_progress": in_prog,
            "progress": pct,
        }, None

    def _h_cancel_video_proxy_render(self, req: Dict[str, Any]):
        if self.res_app is None:
            return {"ok": True}, None
        try:
            pm = self.res_app.GetProjectManager()
            proj = pm.GetCurrentProject() if pm else None
        except Exception:
            proj = None
        if proj is not None:
            try:
                proj.StopRendering()
            except Exception:
                pass
            job_id = req.get("job_id")
            if job_id:
                try:
                    proj.DeleteRenderJob(job_id)
                except Exception:
                    pass
            try:
                proj.SetRenderSettings({"SelectAllFrames": True})
            except Exception:
                pass
        try:
            self.res_app.OpenPage("edit")
        except Exception:
            pass
        return {"ok": True}, None

    def _h_render_video_proxy(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        info, r_err = self._queue_and_start_video_proxy_render(proj, req or {})
        if not info:
            return {"error": r_err or "Failed to start video proxy render"}, None

        job_id = info["job_id"]
        render_error = None
        ready_idle_ticks = 0
        last_pct = -1.0
        stall_ticks = 0
        for _ in range(2400):
            time.sleep(0.25)
            status = proj.GetRenderJobStatus(job_id)
            in_prog = False
            try:
                in_prog = _is_truthy(proj.IsRenderingInProgress())
            except Exception:
                pass
            if isinstance(status, dict):
                s_job = _as_str(_dict_get_ci(status, "JobStatus", "Status", default=""), "")
                pct = _as_float(_dict_get_ci(status, "CompletionPercentage", default=0), 0.0)
                if pct > last_pct:
                    last_pct = pct
                    stall_ticks = 0
                else:
                    stall_ticks += 1
                if s_job in ("Complete", "Completed"):
                    break
                if s_job in ("Cancelled", "Failed"):
                    render_error = f"Render job {s_job}"
                    break
                if s_job in ("Ready", "") and not in_prog:
                    ready_idle_ticks += 1
                    if ready_idle_ticks >= 32:
                        render_error = f"Render job stayed Ready without starting (format={info['format']}, codec={info['codec']})"
                        break
                else:
                    ready_idle_ticks = 0
                    if in_prog and last_pct < 100 and stall_ticks >= 120:
                        try:
                            proj.StopRendering()
                        except Exception:
                            pass
                        render_error = f"Render job stalled at {int(last_pct)}% (format={info['format']}, codec={info['codec']})"
                        break
            else:
                break

        try:
            proj.DeleteRenderJob(job_id)
        except Exception:
            pass
        try:
            proj.SetRenderSettings({"SelectAllFrames": True})
        except Exception:
            pass
        try:
            self.res_app.OpenPage("edit")
        except Exception:
            pass

        if render_error:
            return {"error": render_error}, None
        fpath = self._find_rendered_proxy_file(info["export_path"], info["unique_id"])
        if fpath:
            return {"ok": True, "file_path": fpath}, None
        return {"error": "Rendered proxy file not found"}, None

    def _h_export_timeline_drt(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl = self._find_timeline_by_name(proj, req.get("timeline_name"))
        if tl is None:
            return {"error": "Timeline not found"}, None
        out_path = _as_str(req.get("output_path"), "").replace("\\", "/")
        if not out_path:
            return {"error": "output_path missing"}, None
        export_type = getattr(self.res_app, "EXPORT_DRT", 1)
        export_subtype = getattr(self.res_app, "EXPORT_NONE", 0)
        ok = _is_truthy(tl.Export(out_path, export_type, export_subtype))
        start_f = _as_int(tl.GetStartFrame(), 0)
        return {"ok": ok, "start_frame": start_f}, None

    def _h_export_timeline_xml(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl = self._find_timeline_by_name(proj, req.get("timeline_name"))
        if tl is None:
            return {"error": "Timeline not found"}, None
        out_path = _as_str(req.get("output_path"), "").replace("\\", "/")
        if not out_path:
            return {"error": "output_path missing"}, None
        export_type = getattr(self.res_app, "EXPORT_FCP_7_XML", 3)
        export_subtype = getattr(self.res_app, "EXPORT_NONE", 0)
        ok = _is_truthy(tl.Export(out_path, export_type, export_subtype))
        return {"ok": ok}, None

    def _h_create_nested_timeline(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        mp = proj.GetMediaPool()
        if mp is None:
            return {"error": "MediaPool not available"}, None
        src_name = _as_str(req.get("source_timeline_name"), "")
        new_name = _as_str(req.get("new_timeline_name"), "")
        if not src_name:
            return {"error": "source_timeline_name missing"}, None
        if not new_name:
            return {"error": "new_timeline_name missing"}, None

        src_tl = self._resolve_and_activate_timeline(proj, src_name)
        if src_tl is None:
            return {"error": f"Source timeline '{src_name}' not found"}, None

        root = mp.GetRootFolder()
        src_item = self._find_tl_mediapool_item(root, src_name, timeline_only=True)
        if src_item is None:
            src_item = self._find_tl_mediapool_item(root, src_name, timeline_only=False)
        if src_item is None:
            return {"error": f"MediaPoolItem for timeline '{src_name}' not found in Media Pool"}, None

        new_tl = mp.CreateEmptyTimeline(new_name)
        if new_tl is None:
            return {"error": f"CreateEmptyTimeline failed for '{new_name}'"}, None
        proj.SetCurrentTimeline(new_tl)
        mp.AppendToTimeline([src_item])
        return {
            "ok": True,
            "timeline_name": new_name,
            "video_tracks": _as_int(new_tl.GetTrackCount("video"), 0),
            "audio_tracks": _as_int(new_tl.GetTrackCount("audio"), 0),
        }, None

    def _h_assemble_nested_timeline(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        mp = proj.GetMediaPool()
        if mp is None:
            return {"error": "MediaPool not available"}, None
        src_name = _as_str(req.get("source_timeline_name"), "")
        new_name = _as_str(req.get("new_timeline_name"), "")
        ops = _as_list(req.get("ops"))
        if not src_name:
            return {"error": "source_timeline_name missing"}, None
        if not new_name:
            return {"error": "new_timeline_name missing"}, None
        if not ops:
            return {"error": "ops array is empty"}, None

        root = mp.GetRootFolder()
        src_item = self._find_tl_mediapool_item(root, src_name, timeline_only=True)
        if src_item is None:
            for c in _as_list(root.GetClipList()):
                if _as_str(c.GetName()) == src_name:
                    src_item = c
                    break
        if src_item is None:
            return {"error": f"MediaPoolItem for timeline '{src_name}' not found in Media Pool"}, None

        new_tl = mp.CreateEmptyTimeline(new_name)
        if new_tl is None:
            return {"error": f"CreateEmptyTimeline failed for '{new_name}'"}, None
        proj.SetCurrentTimeline(new_tl)

        clip_infos = []
        for op in ops:
            if not isinstance(op, dict):
                continue
            sf = int(op.get("s") if op.get("s") is not None else (op.get("startFrame") or 0))
            ef = int(op.get("e") if op.get("e") is not None else (op.get("endFrame") or 0))
            if ef > sf:
                clip_infos.append({"mediaPoolItem": src_item, "startFrame": sf, "endFrame": ef})

        if not clip_infos:
            return {"error": "No valid clip segments to append"}, None
        mp.AppendToTimeline(clip_infos)
        return {"ok": True, "timeline_name": new_name, "appended_count": len(clip_infos)}, None

    def _do_import_timeline_file(self, file_path: Optional[str], timeline_name: Optional[str]) -> Dict[str, Any]:
        proj, err = self._get_project()
        if err:
            return {"error": err}
        mp = proj.GetMediaPool()
        if mp is None:
            return {"error": "MediaPool not available"}
        if not file_path:
            return {"error": "file_path missing"}
        fp = _as_str(file_path, "").replace("\\", "/")

        try:
            rf = mp.GetRootFolder()
            if rf is not None:
                mp.SetCurrentFolder(rf)
        except Exception:
            pass

        if timeline_name:
            try:
                total_tls = _as_int(proj.GetTimelineCount(), 0)
                for i in range(total_tls, 0, -1):
                    t = proj.GetTimelineByIndex(i)
                    if t is not None and _as_str(t.GetName()) == timeline_name and not self._timeline_has_colored_clips(t):
                        mp.DeleteTimelines([t])
            except Exception:
                pass

        is_drt = fp.lower().endswith(".drt")
        initial_count = _as_int(proj.GetTimelineCount(), 0)
        imported = None

        if is_drt:
            try:
                imported = mp.ImportTimelineFromFile(fp)
            except Exception:
                imported = None
        else:
            attempts = []
            if timeline_name:
                attempts.append({"timelineName": timeline_name, "importSourceClips": True})
                attempts.append({"timelineName": timeline_name, "importSourceClips": False})
                attempts.append({"timelineName": timeline_name})
            for opts in attempts:
                try:
                    res = mp.ImportTimelineFromFile(fp, opts)
                    if res is not None:
                        imported = res
                        break
                except Exception:
                    pass
            if imported is None and _as_int(proj.GetTimelineCount(), 0) == initial_count:
                try:
                    imported = mp.ImportTimelineFromFile(fp)
                except Exception:
                    imported = None

        if imported is None:
            count = _as_int(proj.GetTimelineCount(), 0)
            if count > initial_count:
                imported = proj.GetTimelineByIndex(count)

        imported_name = ""
        if imported is not None:
            try:
                imported_name = _as_str(imported.GetName(), "")
            except Exception:
                pass
            if timeline_name and imported_name != timeline_name:
                try:
                    imported.SetName(timeline_name)
                    imported_name = _as_str(imported.GetName(), timeline_name)
                except Exception:
                    pass
            try:
                proj.SetCurrentTimeline(imported)
            except Exception:
                pass

            self._delete_uncolored_duplicate_timelines(proj, mp, imported, imported_name)

            try:
                root = mp.GetRootFolder()
                if root is not None:
                    bw_folder = None
                    for f in _as_list(root.GetSubFolderList()):
                        if _as_str(f.GetName()) == "BadWords":
                            bw_folder = f
                            break
                    if bw_folder is None:
                        bw_folder = mp.AddSubFolder(root, "BadWords")
                    if bw_folder is not None:
                        target_clip = None
                        fallback_clip = None
                        for c in _as_list(root.GetClipList()):
                            if _as_str(c.GetName()) == imported_name:
                                try:
                                    props = c.GetClipProperty() or {}
                                    if isinstance(props, dict) and props.get("Type") == "Timeline":
                                        target_clip = c
                                        break
                                except Exception:
                                    pass
                                if fallback_clip is None:
                                    fallback_clip = c
                        move_clip = target_clip if target_clip is not None else fallback_clip
                        if move_clip is not None:
                            mp.MoveClips([move_clip], bw_folder)
            except Exception:
                pass

        return {"ok": imported is not None, "timeline_name": imported_name}

    def _h_import_timeline_drt(self, req: Dict[str, Any]):
        p = req.get("drt_path") or req.get("file_path") or req.get("xml_path")
        return self._do_import_timeline_file(p, req.get("timeline_name")), None

    def _h_import_timeline_xml(self, req: Dict[str, Any]):
        p = req.get("xml_path") or req.get("file_path") or req.get("drt_path")
        return self._do_import_timeline_file(p, req.get("timeline_name")), None

    def _h_import_timeline(self, req: Dict[str, Any]):
        p = req.get("file_path") or req.get("drt_path") or req.get("xml_path")
        return self._do_import_timeline_file(p, req.get("timeline_name")), None

    def _h_set_current_timeline(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl_name = req.get("timeline_name")
        if not tl_name:
            return {"error": "Timeline name required"}, None
        cur = proj.GetCurrentTimeline()
        if cur is not None and _as_str(cur.GetName()) == tl_name:
            return {
                "ok": True,
                "timeline_name": tl_name,
                "start_frame": _as_int(cur.GetStartFrame(), 0),
                "fps": _as_float(cur.GetSetting("timelineFrameRate"), 24.0) or 24.0,
            }, None
        tl = self._find_timeline_by_name(proj, tl_name)
        if tl is None:
            return {"error": f"Timeline not found: {tl_name}"}, None
        try:
            proj.SetCurrentTimeline(tl)
        except Exception as exc:
            return {"error": f"SetCurrentTimeline failed: {exc}"}, None
        return {
            "ok": True,
            "timeline_name": tl_name,
            "start_frame": _as_int(tl.GetStartFrame(), 0),
            "fps": _as_float(tl.GetSetting("timelineFrameRate"), 24.0) or 24.0,
        }, None

    def _h_jump_to_seconds(self, req: Dict[str, Any]):
        if self.res_app is None:
            return {"error": "Resolve API object not available"}, None
        try:
            self.res_app.OpenPage("edit")
        except Exception:
            pass
        secs = _as_float(req.get("seconds"), 0.0)
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl = self._resolve_and_activate_timeline(proj, req.get("timeline_name"))
        if tl is None:
            return {"error": "No timeline active"}, None

        fps = _as_float(req.get("fps"), 0.0)
        if fps <= 0:
            fps = _as_float(tl.GetSetting("timelineFrameRate"), 0.0) or _as_float(proj.GetSetting("timelineFrameRate"), 24.0) or 24.0
        # INVARIANT (Point 17): Snap fractional NTSC rates to exact rationals before secs * fps.
        if abs(fps - 24000.0 / 1001.0) <= 0.015:
            fps = 24000.0 / 1001.0
        elif abs(fps - 30000.0 / 1001.0) <= 0.015:
            fps = 30000.0 / 1001.0
        elif abs(fps - 48000.0 / 1001.0) <= 0.015:
            fps = 48000.0 / 1001.0
        elif abs(fps - 60000.0 / 1001.0) <= 0.015:
            fps = 60000.0 / 1001.0
        elif abs(fps - 120000.0 / 1001.0) <= 0.020:
            fps = 120000.0 / 1001.0
        start_f = _as_int(tl.GetStartFrame(), 0)
        target_f = start_f + int(secs * fps + 0.5)
        fps_int = max(1, int(fps + 0.5))
        f = target_f % fps_int
        total_sec = target_f // fps_int
        s = total_sec % 60
        total_m = total_sec // 60
        m = total_m % 60
        h = total_m // 60
        tc = f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"
        set_ok = False
        try:
            res = tl.SetCurrentTimecode(tc)
            set_ok = bool(res is not False)
        except Exception:
            set_ok = False
        return {"ok": set_ok, "timecode": tc, "target_frame": target_f}, None

    def _h_reapply_clip_colors(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl = self._find_timeline_by_name(proj, req.get("timeline_name"))
        if tl is None:
            return {"error": "No timeline active"}, None
        try:
            proj.SetCurrentTimeline(tl)
        except Exception:
            pass

        schedule = _as_list(req.get("color_schedule"))
        sched: Dict[int, str] = {}
        for item in schedule:
            if not isinstance(item, dict):
                continue
            sf = item.get("start_frame")
            col = item.get("color")
            if sf is not None and col and str(col) not in ("", "null"):
                col_s = str(col)
                sched[_as_int(sf, 0)] = col_s[:1].upper() + col_s[1:].lower()
        if not sched:
            return {"ok": True, "applied": 0}, None

        tl_start = _as_int(tl.GetStartFrame(), 0)
        all_starts: List[int] = []
        min_clip_start: Optional[int] = None
        for tt in ("video", "audio"):
            for tr in range(1, _as_int(tl.GetTrackCount(tt), 0) + 1):
                for clip in _as_list(tl.GetItemListInTrack(tt, tr)):
                    s = _as_int(clip.GetStart(), -1)
                    if s >= 0:
                        all_starts.append(s)
                        if min_clip_start is None or s < min_clip_start:
                            min_clip_start = s

        offsets = [tl_start]
        if min_clip_start is not None and min_clip_start != tl_start:
            offsets.append(min_clip_start)
        if 0 not in offsets:
            offsets.append(0)

        # INVARIANT (Point 17): Select ONE winning base_off by maximizing exact
        # (delta == 0) hits (preferring tl_start on tie), and narrow fuzzy tolerance
        # to (0, -1, 1) so 2-frame normal clips adjacent to colored clips stay unpainted.
        best_off = offsets[0]
        best_hits = -1
        for off in offsets:
            hits = sum(1 for s in all_starts if (s - off) in sched)
            if hits > best_hits:
                best_hits = hits
                best_off = off

        def _get_color(item_start: int) -> Optional[str]:
            rel = item_start - best_off
            for delta in (0, -1, 1):
                c = sched.get(rel + delta)
                if c:
                    return c
            return None

        applied_count = 0
        for tt in ("video", "audio"):
            for tr in range(1, _as_int(tl.GetTrackCount(tt), 0) + 1):
                for clip in _as_list(tl.GetItemListInTrack(tt, tr)):
                    s = clip.GetStart()
                    if s is not None:
                        col = _get_color(_as_int(s, 0))
                        if col:
                            try:
                                if clip.SetClipColor(col) is not False:
                                    applied_count += 1
                            except Exception:
                                pass

        tl_name = req.get("timeline_name")
        if tl_name:
            try:
                mp = proj.GetMediaPool()
                if mp is not None:
                    self._delete_uncolored_duplicate_timelines(proj, mp, tl, _as_str(tl_name, ""))
            except Exception:
                pass

        return {"ok": True, "applied": applied_count}, None

    def _h_open_page(self, req: Dict[str, Any]):
        if self.res_app is None:
            return {"error": "Resolve API object not available"}, None
        p = _as_str(req.get("page_name"), "edit") or "edit"
        try:
            ok = bool(self.res_app.OpenPage(p) is not False)
        except Exception:
            ok = False
        return {"ok": ok}, None

    def _h_delete_timeline_by_name(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        mp = proj.GetMediaPool()
        if mp is None:
            return {"error": "MediaPool not available"}, None
        name = _as_str(req.get("timeline_name"), "")
        if not name:
            return {"error": "timeline_name missing"}, None
        for i in range(_as_int(proj.GetTimelineCount(), 0), 0, -1):
            t = proj.GetTimelineByIndex(i)
            if t is not None and _as_str(t.GetName()) == name:
                try:
                    ok = bool(mp.DeleteTimelines([t]) is not False)
                except Exception:
                    ok = False
                return {"ok": ok}, None
        return {"error": "Timeline not found"}, None

    def _h_delete_clips_by_color(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        color_name = _as_str(req.get("color_name"), "")
        if not color_name:
            return {"error": "color_name missing"}, None
        new_timeline = bool(req.get("new_timeline") is True)
        target_tl = proj.GetCurrentTimeline()
        if target_tl is None:
            return {"error": "No active timeline"}, None

        def _collect(tl_obj: Any) -> List[Any]:
            found: List[Any] = []
            for tt in ("video", "audio"):
                tc = _as_int(tl_obj.GetTrackCount(tt), 0)
                for idx in range(1, tc + 1):
                    track_color = ""
                    try:
                        track_color = _as_str(tl_obj.GetTrackColor(tt, idx), "")
                    except Exception:
                        pass
                    if not track_color:
                        track_color = "Blue" if tt == "video" else "Green"
                    for item in _as_list(tl_obj.GetItemListInTrack(tt, idx)):
                        c = ""
                        try:
                            c = _as_str(item.GetClipColor(), "")
                        except Exception:
                            pass
                        actual_color = c or track_color
                        if actual_color and actual_color.lower() == color_name.lower():
                            found.append(item)
            return found

        if not _collect(target_tl):
            return {"ok": True, "deleted": 0, "timeline_name": _as_str(target_tl.GetName(), "")}, None

        if new_timeline:
            base_name = _as_str(target_tl.GetName(), "Timeline")
            new_name = f"{base_name} - Cut {color_name}"
            dup_tl = None
            try:
                dup_tl = target_tl.DuplicateTimeline(new_name)
            except Exception:
                dup_tl = None
            if dup_tl is None:
                try:
                    dup_tl = target_tl.DuplicateTimeline()
                    if dup_tl is not None:
                        dup_tl.SetName(new_name)
                except Exception:
                    dup_tl = None
            if dup_tl is not None:
                target_tl = dup_tl
                try:
                    proj.SetCurrentTimeline(target_tl)
                except Exception:
                    pass

        clips_to_delete = _collect(target_tl)
        if not clips_to_delete:
            return {"ok": True, "deleted": 0, "timeline_name": _as_str(target_tl.GetName(), "")}, None

        del_ok = False
        for ripple in (True, False):
            try:
                if _is_truthy(target_tl.DeleteClips(clips_to_delete, ripple)):
                    del_ok = True
                    break
            except Exception:
                pass
        if not del_ok:
            return {
                "ok": False,
                "deleted": 0,
                "timeline_name": _as_str(target_tl.GetName(), ""),
                "error": "DaVinci Resolve refused to delete the clips",
            }, None
        return {"ok": True, "deleted": len(clips_to_delete), "timeline_name": _as_str(target_tl.GetName(), "")}, None

    def _h_get_timeline_structure(self, req: Dict[str, Any]):
        proj, err = self._get_project()
        if err:
            return {"error": err}, None
        tl = self._find_timeline_by_name(proj, req.get("timeline_name"))
        if tl is None:
            return {"error": "Timeline not found"}, None

        fps = _as_float(tl.GetSetting("timelineFrameRate"), 24.0) or 24.0
        tl_start_frame = _as_int(tl.GetStartFrame(), 0)
        tracks: List[Dict[str, Any]] = []
        for tt in ("video", "audio"):
            tc = _as_int(tl.GetTrackCount(tt), 0)
            for idx in range(1, tc + 1):
                track_clips: List[Dict[str, Any]] = []
                for item in _as_list(tl.GetItemListInTrack(tt, idx)):
                    s = _as_int(item.GetStart(), 0) - tl_start_frame
                    d = _as_int(item.GetDuration(), 0)
                    lo = 0
                    try:
                        lo = _as_int(item.GetLeftOffset(), 0)
                    except Exception:
                        pass
                    cname = _as_str(item.GetName(), "")
                    if not cname:
                        try:
                            mpi = item.GetMediaPoolItem()
                            if mpi is not None:
                                cname = _as_str(mpi.GetName(), "")
                                if not cname:
                                    cname = _as_str(mpi.GetClipProperty("Clip Name"), "")
                                if not cname:
                                    cname = _as_str(mpi.GetClipProperty("File Name"), "")
                        except Exception:
                            pass
                    track_clips.append({"start": s, "duration": d, "left_offset": lo, "name": cname})
                if track_clips:
                    tracks.append({"type": tt, "index": idx, "clips": track_clips})
        return {"ok": True, "fps": fps, "start_frame": tl_start_frame, "tracks": tracks}, None

    def _h_exit(self, _req: Dict[str, Any]):
        return {"ok": True, "message": "Bridge shutting down"}, {"quit": True}

    # -- Handshake & Main Polling Loop --

    def publish_online(self) -> bool:
        """Claims Global.BadWordsBridge.* ownership and writes bridge_status.json."""
        if self.fu is not None:
            try:
                self.fu.SetPrefs("Global.BadWordsBridge.Stop", self.stop_token)
                self.fu.SetPrefs("Global.BadWordsBridge.Probe", self.probe_token)
                self.fu.SetPrefs("Global.BadWordsBridge.ProbeAck", "")
            except Exception:
                pass

            probe_seen = False
            for _ in range(12):
                time.sleep(0.05)
                try:
                    ack_val = self.fu.GetPrefs("Global.BadWordsBridge.ProbeAck")
                    if ack_val == self.probe_token:
                        probe_seen = True
                except Exception:
                    pass
                try:
                    cur_st = self.fu.GetPrefs("Global.BadWordsBridge.Stop")
                    if isinstance(cur_st, str) and cur_st and cur_st != self.stop_token:
                        self.startup_superseded = True
                        break
                except Exception:
                    pass
                if probe_seen:
                    break
            if probe_seen and not self.startup_superseded:
                time.sleep(0.25)

            if not self.startup_superseded:
                for _ in range(3):
                    try:
                        self.fu.SetPrefs("Global.BadWordsBridge.Owner", self.instance_id)
                        self.fu.SetPrefs("Global.BadWordsBridge.Instance", self.instance_id)
                        self.fu.SetPrefs("Global.BadWordsBridge.Status", "Online")
                        self.fu.SetPrefs("Global.BadWordsBridge.MailboxDir", self.mailbox_dir)
                        if _flush_fusion_prefs(self.fu):
                            break
                    except Exception:
                        pass
                    time.sleep(0.03)

                try:
                    ss_val = self.fu.GetPrefs("Global.BadWordsBridge.Stop")
                    if isinstance(ss_val, str) and ss_val:
                        self.stop_snapshot = ss_val
                except Exception:
                    pass

        if not self.startup_superseded:
            payload = json.dumps(
                {"status": "online", "instance": self.instance_id, "backend": "python"},
                separators=(",", ":"),
            )
            _write_atomic_text(self.mailbox_dir, "bridge_status.json", payload)

        return not self.startup_superseded

    def _is_instance_superseded(self) -> Tuple[bool, bool]:
        """Returns (superseded_by_newer_instance, resolve_host_dead)."""
        if self.fu is None:
            if self.res_app is None:
                return False, True
            try:
                self.res_app.GetProjectManager()
                return False, False
            except Exception:
                return False, True

        try:
            cur_stop = self.fu.GetPrefs("Global.BadWordsBridge.Stop")
        except Exception:
            return False, True

        try:
            cur_owner = self.fu.GetPrefs("Global.BadWordsBridge.Owner")
        except Exception:
            cur_owner = None
        try:
            cur_probe = self.fu.GetPrefs("Global.BadWordsBridge.Probe")
        except Exception:
            cur_probe = None

        if isinstance(cur_probe, str) and cur_probe and cur_probe not in (self.probe_token, self.last_probe_acked):
            self.last_probe_acked = cur_probe
            try:
                self.fu.SetPrefs("Global.BadWordsBridge.ProbeAck", cur_probe)
            except Exception:
                pass

        if isinstance(cur_stop, str) and cur_stop and cur_stop != self.stop_snapshot:
            return True, False
        if isinstance(cur_owner, str) and cur_owner and cur_owner != self.instance_id:
            return True, False
        return False, False

    def dispatch_request_body(self, body_json: str) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        try:
            data = json.loads(body_json)
        except Exception:
            return {"error": "Invalid request JSON"}, None
        if not isinstance(data, dict) or not data.get("func"):
            return {"error": "Invalid request JSON"}, None
        func_name = str(data["func"])
        handler = self._handlers.get(func_name)
        if handler is None:
            return {"error": f"Unknown function: {func_name}"}, None
        try:
            res, ctrl = handler(data)
            return (res if res is not None else {"ok": True}), ctrl
        except Exception as exc:
            return {"error": str(exc)}, None

    def cleanup_offline(self) -> None:
        status_path = os.path.join(self.mailbox_dir, "bridge_status.json")
        if os.path.isfile(status_path):
            try:
                with open(status_path, "r", encoding="utf-8") as f:
                    raw = f.read()
                data = json.loads(raw) if raw else {}
                if isinstance(data, dict) and data.get("instance") == self.instance_id:
                    os.remove(status_path)
            except Exception:
                pass
        if self.fu is not None and not self.startup_superseded:
            try:
                cur_owner = self.fu.GetPrefs("Global.BadWordsBridge.Owner")
                if not cur_owner or cur_owner == self.instance_id:
                    self.fu.SetPrefs("Global.BadWordsBridge.Status", "Offline")
            except Exception:
                pass

    def serve(
        self,
        child_proc: Any = None,
        stop_event: Any = None,
        poll_interval: float = 0.025,
    ) -> None:
        """Runs the blocking mailbox poll loop until superseded, Exit RPC, Resolve dies, or child exits."""
        launch_ts = time.time()
        instance_check_ticks = 0
        dead_fu_checks = 0
        quit_server = self.startup_superseded

        try:
            while not quit_server:
                if stop_event is not None and getattr(stop_event, "is_set", lambda: False)():
                    break

                time.sleep(poll_interval)

                if child_proc is not None:
                    rc = child_proc.poll()
                    if rc is not None:
                        lived = time.time() - launch_ts
                        if lived >= 2.5 or rc != 0:
                            print("[BadWords] BadWords window closed; stopping Python Bridge.")
                            break
                        print(
                            "[BadWords] Detached from launcher (existing app window activated); "
                            "keeping Python Bridge online until stopped or Resolve closes."
                        )
                        child_proc = None

                instance_check_ticks += 1
                if instance_check_ticks >= 20:
                    instance_check_ticks = 0
                    superseded, fu_dead = self._is_instance_superseded()
                    if superseded:
                        print("[BadWords] Superseded by newer Bridge instance, exiting cleanly.")
                        break
                    if fu_dead:
                        dead_fu_checks += 1
                        if dead_fu_checks >= 4:
                            print("[BadWords] Fusion/Resolve disconnected, exiting orphaned Python Bridge cleanly.")
                            break
                    else:
                        dead_fu_checks = 0

                active_req_file = None
                for d in self.all_mailbox_dirs:
                    cand = os.path.join(d, "request.lua")
                    if os.path.isfile(cand):
                        active_req_file = cand
                        break
                if active_req_file is None:
                    continue

                superseded_now, fu_dead_now = self._is_instance_superseded()
                if superseded_now:
                    print("[BadWords] Superseded by newer Bridge instance before request read, exiting cleanly.")
                    break
                if fu_dead_now:
                    dead_fu_checks += 1
                    if dead_fu_checks >= 4:
                        print("[BadWords] Fusion/Resolve unreachable on request, exiting orphaned Python Bridge.")
                        break
                    time.sleep(0.05)
                    continue
                dead_fu_checks = 0

                parsed = None
                for attempt in range(3):
                    try:
                        with open(active_req_file, "r", encoding="utf-8", errors="replace") as rf:
                            parsed = parse_request_lua(rf.read())
                    except Exception:
                        parsed = None
                    if parsed is not None:
                        break
                    if attempt < 2:
                        time.sleep(0.02)

                if parsed is None:
                    continue
                if parsed.get("consumed") is True:
                    time.sleep(0.1)
                    continue

                req_id = str(parsed["id"])
                req_dir = os.path.dirname(active_req_file) or self.mailbox_dir
                if req_id == self.last_request_id:
                    _consume_request_file(active_req_file, req_id)
                    continue

                prev_last_id = self.last_request_id
                self.last_request_id = req_id
                if not _bridge_ack(req_id, req_dir, self.fu):
                    self.last_request_id = prev_last_id
                    time.sleep(0.05)
                    continue

                time.sleep(0.01)
                _consume_request_file(active_req_file, req_id)
                result, ctrl = self.dispatch_request_body(parsed["body"])
                _bridge_respond(req_id, result, req_dir, self.fu)
                if ctrl and ctrl.get("quit"):
                    quit_server = True
        finally:
            self.cleanup_offline()


def serve_resolve_python_bridge(
    resolve: Any = None,
    fusion: Any = None,
    bmd: Any = None,
    install_dir: Optional[str] = None,
    script_dir: Optional[str] = None,
    launch_callback: Optional[Callable[[], Any]] = None,
    child_proc: Any = None,
) -> bool:
    """
    Entry point called by `BadWords.py` inside DaVinci Resolve.
    Publishes bridge online status, spawns the isolated desktop BadWords process
    (if `launch_callback` is provided), and runs the pure-stdlib RPC loop.
    """
    bridge = ResolvePythonBridge(
        resolve=resolve,
        fusion=fusion,
        bmd=bmd,
        install_dir=install_dir,
        script_dir=script_dir,
    )
    print("=======================================================")
    print("[BadWords] Starting BadWords Python Bridge (pure-stdlib)...")
    print(f"[BadWords] Mailbox directory: {bridge.mailbox_dir}")
    print(f"[BadWords] Platform: {bridge.platform}")

    ok_online = bridge.publish_online()
    if child_proc is None and callable(launch_callback):
        try:
            child_proc = launch_callback()
        except Exception as exc:
            print(f"[BadWords] Failed to launch BadWords desktop process: {exc}")
            bridge.cleanup_offline()
            return False

    if not ok_online:
        print("[BadWords] Python Bridge superseded during startup; desktop process handles session.")
        return True

    print("[BadWords] Python Bridge ready. Serving DaVinci Resolve API to BadWords app...")
    print("=======================================================")
    bridge.serve(child_proc=child_proc)
    print("[BadWords] Python Bridge exited cleanly.")
    return True
