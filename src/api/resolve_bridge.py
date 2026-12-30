#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: resolve_bridge.py
ROLE: IPC Mailbox Client for DaVinci Resolve
DESCRIPTION:
File-mailbox bridge to the BadWords Lua server running inside DaVinci Resolve.
Enables 'External' Scripting for DaVinci Resolve Free (including 21.1+ where Python
and external scripting are blocked).

Protocol:
- BadWords -> Resolve: Atomically writes `request.lua` containing `{ id = "...", body = "..." }`
  into the shared mailbox directory. The Lua loop in Resolve detects it with `bmd.fileexists()`
  and reads it with `loadfile()`.
- Resolve -> BadWords: The Lua script writes `Global.BadWordsBridge.Response = "<id>:<base64>"`
  via `fusion:SetPrefs()` and saves it to disk with `fusion:SavePrefs()`. BadWords polls
  `Fusion.prefs` to retrieve and decode the response.
"""

import os
import sys
import time
import json
import base64
import threading
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, Union

from config.runtime_data import (
    discover_sibling_installed_dir,
    extract_mas_container_data_dir,
    get_macos_app_store_resolve_dirs,
    get_mas_exchange_temp_dir,
)

# Logger fallbacks
try:
    from osdoc import log_error, log_info, log_warn
except ImportError:
    def log_error(m): print(f"[ERR] [Bridge] {m}")
    def log_info(m): print(f"[INFO] [Bridge] {m}")
    def log_warn(m): print(f"[WARN] [Bridge] {m}")


class ResolveBridgeClient:
    """Client for file-based IPC mailbox bridge to DaVinci Resolve Lua runner."""

    def __init__(self, install_dir: Optional[Union[str, Path]] = None):
        self._lock = threading.RLock()
        self._cancel_event = threading.Event()
        self._counter = 0
        self.install_dir = Path(install_dir) if install_dir else self._discover_install_dir()
        prefs_mb = self.get_active_bridge_mailbox_dir()
        self.mailbox_dir = self._get_mailbox_dir(self.install_dir, prefs_mailbox_dir=prefs_mb)
        try:
            self.mailbox_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            log_warn(f"Failed to create bridge mailbox dir at {self.mailbox_dir}: {e}")
            self.mailbox_dir = self._get_fallback_mailbox_dir()
            self.mailbox_dir.mkdir(parents=True, exist_ok=True)

        self.request_file = self.mailbox_dir / "request.lua"
        self.request_tmp = self.mailbox_dir / "request.tmp"

    def request_cancel(self) -> None:
        """Signals any in-flight Bridge call to abort immediately (used during app shutdown)."""
        self._cancel_event.set()

    def reset_cancel(self) -> None:
        """Clears the shutdown cancellation signal."""
        self._cancel_event.clear()

    @staticmethod
    def _discover_install_dir() -> Optional[Path]:
        """Discovers the BadWords installation root directory."""
        try:
            import config
            if hasattr(config, "INSTALL_DIR") and config.INSTALL_DIR:
                p = Path(config.INSTALL_DIR)
                if p.is_dir():
                    return p
        except Exception:
            pass

        try:
            cur = Path(__file__).resolve()
            for parent in cur.parents:
                if (parent / "main.py").is_file():
                    return parent
        except Exception:
            pass

        try:
            cwd = Path.cwd()
            if (cwd / "main.py").is_file():
                return cwd
        except Exception:
            pass

        return None

    @staticmethod
    def _extract_mas_container_data_dir(path_val: Optional[Union[str, Path]]) -> Optional[str]:
        """Extracts `.../Library/Containers/<bundle-id>/Data` if path_val lies inside a MAS sandbox container."""
        return extract_mas_container_data_dir(str(path_val) if path_val else None)

    def get_active_bridge_mailbox_dir(self, home_dir: Optional[Union[str, Path]] = None) -> Optional[Path]:
        """Reads published `Global.BadWordsBridge.MailboxDir` from active Fusion.prefs if valid."""
        try:
            prefs_path = self.find_fusion_prefs_path(home_dir=home_dir)
            if not prefs_path or not prefs_path.is_file():
                return None
            content = self._read_file_shared(prefs_path)
            if not content:
                return None
            raw_mb = self._extract_pref_value(content, "MailboxDir")
            if not raw_mb:
                return None
            mb_str = raw_mb.replace("\\\\", "\\").strip()
            if not mb_str or mb_str.startswith("__"):
                return None
            mb_path = Path(mb_str)
            if mb_path.is_dir():
                return mb_path
            # For MAS containers, allow creating `<container>/.../bridge` when container Data dir exists
            mas_data = self._extract_mas_container_data_dir(mb_path)
            if mas_data and os.path.isdir(mas_data):
                return mb_path
        except Exception:
            pass
        return None

    def is_mas_bridge_active(self) -> bool:
        """Returns True when active Bridge mailbox or Fusion.prefs resides in a Mac App Store sandbox container."""
        if self._extract_mas_container_data_dir(self.mailbox_dir):
            return True
        try:
            prefs_path = self.find_fusion_prefs_path()
            if prefs_path and self._extract_mas_container_data_dir(prefs_path):
                return True
        except Exception:
            pass
        return False

    def get_active_mas_temp_dir(self) -> Optional[str]:
        """
        Returns the writable exchange temp directory inside an active Mac App Store container:
            `.../Data/Library/Application Support/BadWords/temp`
        or None if MAS sandbox is not active.
        """
        mas_temp = get_mas_exchange_temp_dir(str(self.mailbox_dir) if self.mailbox_dir else None)
        if mas_temp:
            return mas_temp
        try:
            prefs_path = self.find_fusion_prefs_path()
            return get_mas_exchange_temp_dir(str(prefs_path) if prefs_path else None)
        except Exception:
            return None

    @classmethod
    def _get_mailbox_dir(
        cls,
        install_dir: Optional[Union[str, Path]] = None,
        prefs_mailbox_dir: Optional[Union[str, Path]] = None,
    ) -> Path:
        """Determines the mailbox directory, prioritizing Fusion.prefs MailboxDir and MAS containers before install_dir/bridge."""
        if prefs_mailbox_dir:
            pmb = Path(prefs_mailbox_dir)
            if pmb.is_dir() or cls._extract_mas_container_data_dir(pmb):
                return pmb

        candidates = []
        mas_candidates = []
        if sys.platform == "darwin":
            for mas_resolve in get_macos_app_store_resolve_dirs():
                mas_p = Path(mas_resolve)
                mas_candidates.append(mas_p / "Fusion" / "Scripts" / "Utility" / "bridge")
                # Container Data/Library/Application Support/BadWords/bridge
                mas_candidates.append(mas_p.parent.parent / "BadWords" / "bridge")

        std_mac_resolve = Path.home() / "Library" / "Application Support" / "Blackmagic Design" / "DaVinci Resolve"
        mas_only_mac = (sys.platform == "darwin" and bool(mas_candidates) and not std_mac_resolve.is_dir())
        if mas_only_mac:
            candidates.extend(mas_candidates)

        base_str = str(install_dir) if install_dir else ""
        if install_dir:
            p = Path(install_dir)
            # INVARIANT (Point 16): Never create src/bridge/ inside a DEV git checkout;
            # route DEV src/ install_dir to <repo>/.dev_workspace/bridge.
            if p.name == "src" and (p.parent / ".git").exists():
                candidates.append(p.parent / ".dev_workspace" / "bridge")
            else:
                candidates.append(p / "bridge")
                if p.name == "src":
                    candidates.append(p.parent / "bridge")

        sibling_dir = discover_sibling_installed_dir(base_str)
        if sibling_dir:
            sp = Path(sibling_dir)
            candidates.append(sp / "src" / "bridge")
            candidates.append(sp / "bridge")

        for support_dir in cls.get_fusion_support_dirs():
            if support_dir:
                candidates.append(support_dir / "Fusion" / "Scripts" / "Utility" / "bridge")

        if sys.platform == "darwin" and not mas_only_mac:
            candidates.extend(mas_candidates)

        candidates.append(cls._get_fallback_mailbox_dir())

        # 1. Prioritize any candidate directory that currently has bridge_status.json (active Bridge)
        for c in candidates:
            if (c / "bridge_status.json").is_file():
                return c

        # 2. Prioritize existing directory
        for c in candidates:
            if c.is_dir():
                return c

        # 3. Create target in install_dir / MAS container or fallback
        target = candidates[0] if candidates else cls._get_fallback_mailbox_dir()
        try:
            target.mkdir(parents=True, exist_ok=True)
            return target
        except Exception:
            return cls._get_fallback_mailbox_dir()

    @staticmethod
    def _get_fallback_mailbox_dir() -> Path:
        """Determines the fallback cross-platform mailbox directory in user data."""
        if sys.platform == "win32":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
            return Path(base) / "BadWords" / "bridge"
        elif sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "BadWords" / "bridge"
        else:
            xdg = os.environ.get("XDG_DATA_HOME")
            base = Path(xdg) if xdg else Path.home() / ".local" / "share"
            return base / "BadWords" / "bridge"

    @staticmethod
    def get_fusion_support_dir() -> Optional[Path]:
        """Returns the primary per-user Resolve support directory containing Fusion/Profiles and Fusion/Scripts."""
        dirs = ResolveBridgeClient.get_fusion_support_dirs()
        for d in dirs:
            if d.is_dir():
                return d
        return dirs[0] if dirs else None

    @staticmethod
    def get_fusion_support_dirs(home_dir: Optional[Union[str, Path]] = None) -> list:
        """Returns all candidate per-user Resolve support directories (standard + Mac App Store containers)."""
        home = Path(home_dir) if home_dir else Path.home()
        dirs = []
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            if appdata:
                dirs.append(Path(appdata) / "Blackmagic Design" / "DaVinci Resolve" / "Support")
        elif sys.platform == "darwin":
            dirs.append(home / "Library" / "Application Support" / "Blackmagic Design" / "DaVinci Resolve")
            for mas_dir in get_macos_app_store_resolve_dirs(str(home)):
                dirs.append(Path(mas_dir))
        else:
            dirs.append(home / ".local" / "share" / "DaVinciResolve")
        return dirs

    def find_fusion_prefs_path(self, home_dir: Optional[Union[str, Path]] = None) -> Optional[Path]:
        """Locates Fusion.prefs across standard and Mac App Store container profiles (picks the most recently modified)."""
        best_path: Optional[Path] = None
        best_mtime: float = -1.0

        for support_dir in self.get_fusion_support_dirs(home_dir=home_dir):
            if not support_dir or not support_dir.is_dir():
                continue
            profiles_dir = support_dir / "Fusion" / "Profiles"
            if not profiles_dir.is_dir():
                continue
            try:
                for entry in profiles_dir.iterdir():
                    if entry.is_dir():
                        prefs_file = entry / "Fusion.prefs"
                        if prefs_file.is_file():
                            mtime = prefs_file.stat().st_mtime
                            if mtime > best_mtime:
                                best_mtime = mtime
                                best_path = prefs_file
            except Exception as e:
                log_error(f"Error scanning Fusion profiles in {support_dir}: {e}")

        return best_path

    def _next_request_id(self) -> str:
        with self._lock:
            self._counter = (self._counter + 1) % 1000
            now_ms = int(time.time() * 1000)
            return f"{now_ms * 1000 + self._counter}"

    @staticmethod
    def _split_utf8_chunks(text: str, max_chunk_bytes: int = 58000) -> list:
        """Splits text into chunks whose UTF-8 byte length is <= max_chunk_bytes without splitting multi-byte chars."""
        if not text:
            return [""]
        limit = max(64, int(max_chunk_bytes))
        raw = text.encode("utf-8")
        if len(raw) <= limit:
            return [text]
        chunks = []
        n = len(raw)
        idx = 0
        while idx < n:
            end = min(idx + limit, n)
            if end < n:
                # Back up to a valid UTF-8 character boundary (skip continuation bytes 10xxxxxx)
                while end > idx and (raw[end] & 0xC0) == 0x80:
                    end -= 1
                if end == idx:
                    # Single character larger than limit (impossible for limit >= 4, safety guard)
                    end = min(idx + 1, n)
                    while end < n and (raw[end] & 0xC0) == 0x80:
                        end += 1
            chunks.append(raw[idx:end].decode("utf-8"))
            idx = end
        return chunks

    @classmethod
    def _encode_request(cls, req_id: str, body_json: str, max_chunk_bytes: int = 58000) -> str:
        """
        Encodes request as a Lua chunk.
        For payloads <= 58000 UTF-8 bytes, emits a single-line return table.
        For larger payloads, splits UTF-8 safely into chunks <= 58000 bytes joined via table.concat({...})
        so DaVinci Resolve 21.1.2+ File:ReadLine() (65535-byte line cap) never truncates requests.
        """
        def _pick_eq(parts) -> str:
            level = 1
            while True:
                eq = "=" * level
                close_seq = f"]{eq}]"
                tail_prefix = f"]{eq}"
                if close_seq not in body_json and not any(
                    p.endswith(tail_prefix) for p in parts
                ):
                    return eq
                level += 1

        def _lua_long_literal(chunk_str: str, eq: str) -> str:
            # Lua strips a single leading \n immediately after [=[; preserve leading \r/\n explicitly
            prefix = ""
            rest = chunk_str
            while rest.startswith(("\n", "\r")):
                if rest.startswith("\n"):
                    prefix += '"\\n" .. '
                    rest = rest[1:]
                else:
                    prefix += '"\\r" .. '
                    rest = rest[1:]
            return f"{prefix}[{eq}[{rest}]{eq}]"

        raw_len = len(body_json.encode("utf-8"))
        if raw_len <= max_chunk_bytes and not body_json.startswith(("\n", "\r")):
            eq = _pick_eq([body_json])
            return f'return {{ id = "{req_id}", body = [{eq}[{body_json}]{eq}] }}\n'

        chunks = cls._split_utf8_chunks(body_json, max_chunk_bytes=max_chunk_bytes)
        eq = _pick_eq(chunks)
        lines = [
            "return {",
            f'  id = "{req_id}",',
            "  body = table.concat({",
        ]
        for ch in chunks:
            lines.append(f"    {_lua_long_literal(ch, eq)},")
        lines.append("  })")
        lines.append("}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _extract_badwords_bridge_block(text: str) -> str:
        """
        Extracts the contents of the `BadWordsBridge = { ... }` table from Fusion.prefs
        so Ack/Response lookups cannot match unrelated Fusion preference keys.
        """
        if not text:
            return ""
        n = len(text)
        best_block = ""
        idx = 0
        while idx < n:
            pos = text.find("BadWordsBridge", idx)
            if pos == -1:
                break
            # Check left boundary (either bare key or quoted ["BadWordsBridge"])
            left_ok = (pos == 0) or (not (text[pos - 1].isalnum() or text[pos - 1] == "_"))
            if not left_ok:
                idx = pos + 14
                continue

            cur = pos + 14
            # Skip optional closing quote/bracket if ["BadWordsBridge"]
            while cur < n and text[cur] in ('"', "'", "]"):
                cur += 1
            while cur < n and text[cur].isspace():
                cur += 1
            if cur >= n or text[cur] != "=":
                idx = pos + 14
                continue
            cur += 1
            while cur < n and text[cur].isspace():
                cur += 1
            if cur >= n or text[cur] != "{":
                idx = pos + 14
                continue

            # Parse balanced braces while respecting Lua string literals
            depth = 0
            in_str = None
            escaped = False
            start_brace = cur
            while cur < n:
                ch = text[cur]
                if in_str is not None:
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == in_str:
                        in_str = None
                else:
                    if ch in ('"', "'"):
                        in_str = ch
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            best_block = text[start_brace + 1:cur]
                            break
                cur += 1
            idx = cur + 1
        return best_block

    @classmethod
    def _extract_pref_value(cls, text: str, key: str) -> Optional[str]:
        """Extracts the value of `key = "..."` assignments from the BadWordsBridge table in Fusion.prefs."""
        block = cls._extract_badwords_bridge_block(text)
        if not block:
            return None

        needle = f'{key} = "'
        result = None
        offset = 0
        text_len = len(block)
        needle_len = len(needle)

        while offset < text_len:
            pos = block.find(needle, offset)
            if pos == -1:
                break
            # Boundary check: preceding character must not be alphanumeric or underscore
            if pos > 0 and (block[pos - 1].isalnum() or block[pos - 1] == '_'):
                offset = pos + needle_len
                continue

            start = pos + needle_len
            cur = start
            escaped = False
            end = -1
            while cur < text_len:
                ch = block[cur]
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    end = cur
                    break
                cur += 1
            if end != -1:
                result = block[start:end]
                offset = end + 1
            else:
                break

        return result

    @staticmethod
    def _decode_response_string(payload_str: str) -> str:
        """
        Decodes response string:
        Maps any \\uE0xx markers back to raw bytes (ANSI/UTF-8 bytes preserved in pure ASCII).
        """
        chars = []
        i = 0
        n = len(payload_str)
        raw_bytes = bytearray()
        has_bytes = False

        def _flush_raw_bytes(buf: bytearray) -> str:
            try:
                return buf.decode("utf-8")
            except UnicodeDecodeError:
                pass
            if sys.platform == "win32":
                import locale
                encodings = []
                try:
                    pref = locale.getpreferredencoding(False)
                    if pref:
                        encodings.append(pref)
                except Exception:
                    pass
                encodings.extend(["cp1250", "latin-1"])
                for enc in encodings:
                    try:
                        return buf.decode(enc)
                    except (UnicodeDecodeError, LookupError):
                        continue
            return buf.decode("latin-1", errors="replace")

        while i < n:
            chunk = payload_str[i:i + 6]
            if len(chunk) == 6 and chunk[:4].lower() == "\\ue0":
                try:
                    b = int(chunk[2:6], 16) - 0xE000
                    if 0 <= b <= 255:
                        raw_bytes.append(b)
                        has_bytes = True
                        i += 6
                        continue
                except ValueError:
                    pass
            if has_bytes:
                chars.append(_flush_raw_bytes(raw_bytes))
                raw_bytes.clear()
                has_bytes = False

            chars.append(payload_str[i])
            i += 1

        if has_bytes:
            chars.append(_flush_raw_bytes(raw_bytes))

        return "".join(chars)

    def refresh_mailbox_dir(self) -> Path:
        """
        Re-scans candidate mailbox directories and published Fusion.prefs MailboxDir
        so a BadWords Bridge started AFTER the desktop app is discovered immediately.
        """
        prefs_mb = self.get_active_bridge_mailbox_dir()
        new_dir = self._get_mailbox_dir(self.install_dir, prefs_mailbox_dir=prefs_mb)
        with self._lock:
            if new_dir != self.mailbox_dir:
                try:
                    new_dir.mkdir(parents=True, exist_ok=True)
                    self.mailbox_dir = new_dir
                    self.request_file = self.mailbox_dir / "request.lua"
                    self.request_tmp = self.mailbox_dir / "request.tmp"
                    log_info(f"Switched bridge mailbox dir to: {self.mailbox_dir}")
                except Exception as e:
                    log_warn(f"Failed to switch bridge mailbox dir to {new_dir}: {e}")
            return self.mailbox_dir

    def is_bridge_alive(self, timeout_secs: float = 1.5) -> bool:
        """Quick check if DaVinci Resolve BadWords Bridge is alive and responding."""
        if self._cancel_event.is_set():
            return False
        try:
            self.refresh_mailbox_dir()
            res = self.call("Ping", timeout_secs=timeout_secs)
            return bool(res and (res.get("message") == "Pong" or res.get("ok")))
        except Exception:
            return False

    def has_recent_bridge_status(self, max_age_secs: float = 600.0) -> bool:
        """Returns True if Fusion.prefs or bridge_status.json indicates Bridge may already be online."""
        try:
            if (self.mailbox_dir / "bridge_status.json").is_file():
                return True
            prefs_path = self.find_fusion_prefs_path()
            if prefs_path and prefs_path.is_file():
                if (time.time() - prefs_path.stat().st_mtime) <= max_age_secs:
                    content = self._read_file_shared(prefs_path)
                    if content and self._extract_pref_value(content, "Status") == "Online":
                        return True
        except Exception:
            pass
        return False

    @staticmethod
    def _read_file_shared(path: Path) -> str:
        """
        Reads a file safely with full sharing permissions (read, write, delete)
        on Windows to prevent ERROR_SHARING_VIOLATION or ERROR_ACCESS_DENIED
        when DaVinci Resolve writes or replaces Fusion.prefs simultaneously.
        """
        path_str = str(path)
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                GENERIC_READ = 0x80000000
                FILE_SHARE_READ = 1
                FILE_SHARE_WRITE = 2
                FILE_SHARE_DELETE = 4
                OPEN_EXISTING = 3
                FILE_ATTRIBUTE_NORMAL = 0x80
                INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

                k32 = ctypes.windll.kernel32
                k32.CreateFileW.argtypes = [
                    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
                ]
                k32.CreateFileW.restype = wintypes.HANDLE
                k32.GetFileSize.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
                k32.GetFileSize.restype = wintypes.DWORD
                k32.ReadFile.argtypes = [
                    wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
                ]
                k32.ReadFile.restype = wintypes.BOOL
                k32.CloseHandle.argtypes = [wintypes.HANDLE]
                k32.CloseHandle.restype = wintypes.BOOL

                handle = k32.CreateFileW(
                    path_str,
                    GENERIC_READ,
                    FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                    None,
                    OPEN_EXISTING,
                    FILE_ATTRIBUTE_NORMAL,
                    None
                )
                if handle and handle != INVALID_HANDLE_VALUE:
                    try:
                        size = k32.GetFileSize(handle, None)
                        if size > 0 and size != 0xFFFFFFFF:
                            buf = ctypes.create_string_buffer(size)
                            bytes_read = wintypes.DWORD(0)
                            if k32.ReadFile(handle, buf, size, ctypes.byref(bytes_read), None):
                                return buf.raw[:bytes_read.value].decode("utf-8", errors="replace")
                        return ""
                    finally:
                        k32.CloseHandle(handle)
            except Exception:
                pass

        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()

    def call(
        self,
        func_name: str,
        args: Optional[Dict[str, Any]] = None,
        timeout_secs: float = 30.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """
        Sends a request to the BadWords Lua bridge inside DaVinci Resolve and waits for response.
        
        Args:
            func_name: The API function name in Lua handlers (e.g. 'GetTimelineInfo', 'RenderAudio').
            args: Dictionary of arguments for the function.
            timeout_secs: Maximum wait time in seconds before raising TimeoutError.
            cancel_event: Optional external threading.Event to abort polling immediately.
            
        Returns:
            Decoded dictionary response.
        """
        def _is_cancelled() -> bool:
            return self._cancel_event.is_set() or (cancel_event is not None and cancel_event.is_set())

        if _is_cancelled():
            raise RuntimeError(f"Bridge request '{func_name}' cancelled.")

        prefs_path = self.find_fusion_prefs_path()
        if not prefs_path and not (self.mailbox_dir / "bridge_status.json").is_file():
            raise RuntimeError("Could not find DaVinci Resolve Fusion.prefs profile.")

        req_id = self._next_request_id()
        valid_req_ids = [req_id]
        payload = {"func": func_name}
        if args:
            payload.update(args)
        body_json = json.dumps(payload, ensure_ascii=False)
        lua_content = self._encode_request(req_id, body_json)

        def _write_request_atomic(content_str: str):
            try:
                with open(self.request_tmp, "w", encoding="utf-8") as f:
                    f.write(content_str)
                self.request_tmp.replace(self.request_file)
            except Exception as e:
                try:
                    if self.request_tmp.exists():
                        self.request_tmp.unlink()
                except Exception:
                    pass
                raise IOError(f"Failed to write mailbox request: {e}")

        with self._lock:
            try:
                # 1. Atomically write request.lua
                _write_request_atomic(lua_content)

                # 2. Poll fast file-response channel (when Lua io is available) + Fusion.prefs
                deadline = time.time() + timeout_secs
                poll_interval = 0.035
                acked = False
                retried = False
                req_missing_since: Optional[float] = None
                if timeout_secs >= 1.5:
                    retry_grace = min(2.5, max(1.4, timeout_secs * 0.35))
                else:
                    retry_grace = min(1.4, max(0.20, timeout_secs * 0.45))
                poll_tick = 0

                def _decode_payload_text(raw_txt: str, rid: str) -> Optional[Dict[str, Any]]:
                    txt = (raw_txt or "").strip()
                    if not txt:
                        return None
                    if txt.startswith(f"{rid}:"):
                        b64_part = txt[len(rid) + 1:].strip()
                        decoded_bytes = base64.b64decode(b64_part)
                        json_str = decoded_bytes.decode("utf-8", errors="replace")
                        json_str = self._decode_response_string(json_str)
                        return json.loads(json_str)
                    decoded_str = self._decode_response_string(txt)
                    return json.loads(decoded_str)

                def _try_read_file_response() -> Optional[Dict[str, Any]]:
                    for rid in valid_req_ids:
                        resp_path = self.mailbox_dir / f"response_{rid}.json"
                        if resp_path.is_file():
                            try:
                                raw_txt = self._read_file_shared(resp_path)
                                parsed = _decode_payload_text(raw_txt, rid)
                                if parsed is not None:
                                    try:
                                        resp_path.unlink()
                                    except Exception:
                                        pass
                                    return parsed
                            except Exception:
                                pass
                    # Support optional fixed reply files written via fu:OpenFile if present
                    for fixed_name in ("reply.json", "bridge_reply.json", "bridge_response.json"):
                        fixed_path = self.mailbox_dir / fixed_name
                        if fixed_path.is_file():
                            try:
                                raw_txt = self._read_file_shared(fixed_path).strip()
                                if not raw_txt:
                                    continue
                                for rid in valid_req_ids:
                                    if raw_txt.startswith(f"{rid}:"):
                                        parsed = _decode_payload_text(raw_txt, rid)
                                        if parsed is not None:
                                            return parsed
                                parsed = json.loads(self._decode_response_string(raw_txt))
                                if isinstance(parsed, dict) and str(parsed.get("id") or parsed.get("req_id") or "") in valid_req_ids:
                                    return parsed
                            except Exception:
                                pass
                    return None

                def _has_file_ack() -> bool:
                    for rid in valid_req_ids:
                        ack_path = self.mailbox_dir / f"ack_{rid}.txt"
                        if ack_path.is_file():
                            return True
                    for fixed_ack in ("ack.txt", "bridge_ack.txt"):
                        ap = self.mailbox_dir / fixed_ack
                        if ap.is_file():
                            try:
                                val = self._read_file_shared(ap).strip()
                                if val in valid_req_ids:
                                    return True
                            except Exception:
                                pass
                    return False

                while time.time() < deadline:
                    if _is_cancelled():
                        raise RuntimeError(f"Bridge request '{func_name}' cancelled.")
                    if cancel_event is not None:
                        if cancel_event.wait(poll_interval) or self._cancel_event.is_set():
                            raise RuntimeError(f"Bridge request '{func_name}' cancelled.")
                    elif self._cancel_event.wait(poll_interval):
                        raise RuntimeError(f"Bridge request '{func_name}' cancelled.")

                    # Fast file-response check (instant <5ms on Resolve versions where Lua io works)
                    file_resp = _try_read_file_response()
                    if file_resp is not None:
                        return file_resp
                    if not acked and _has_file_ack():
                        acked = True
                        req_missing_since = None
                        deadline = max(deadline, time.time() + max(timeout_secs, 6.0))

                    poll_tick += 1
                    if not prefs_path or not prefs_path.is_file() or (poll_tick % 10 == 0):
                        fresh_prefs = self.find_fusion_prefs_path()
                        if fresh_prefs is not None:
                            prefs_path = fresh_prefs

                    content = ""
                    try:
                        if prefs_path and prefs_path.is_file():
                            content = self._read_file_shared(prefs_path)
                    except Exception:
                        content = ""

                    if content:
                        # Check for Response first (accepting either original or retried req_id)
                        resp_val = self._extract_pref_value(content, "Response")
                        if resp_val:
                            matched_rid = next((rid for rid in valid_req_ids if resp_val.startswith(f"{rid}:")), None)
                            if matched_rid is not None:
                                b64_part = resp_val[len(matched_rid) + 1:]
                                try:
                                    decoded_bytes = base64.b64decode(b64_part)
                                    json_str = decoded_bytes.decode("utf-8", errors="replace")
                                    json_str = self._decode_response_string(json_str)
                                    return json.loads(json_str)
                                except Exception as e:
                                    raise ValueError(f"Failed to parse bridge response: {e}")

                        # Check for Ack (accepting either original or retried req_id)
                        if not acked:
                            ack_val = self._extract_pref_value(content, "Ack")
                            if ack_val in valid_req_ids:
                                acked = True
                                req_missing_since = None
                                deadline = max(deadline, time.time() + max(timeout_secs, 6.0))

                    # Single clean retry if request.lua vanished without receiving Ack
                    if not acked and not retried:
                        if self.request_file.exists():
                            req_missing_since = None
                        else:
                            now = time.time()
                            if req_missing_since is None:
                                req_missing_since = now
                            elif (now - req_missing_since) >= retry_grace:
                                retried = True
                                req_missing_since = None
                                req_id = self._next_request_id()
                                valid_req_ids.append(req_id)
                                lua_content = self._encode_request(req_id, body_json)
                                _write_request_atomic(lua_content)
                                deadline = max(deadline, time.time() + max(timeout_secs, 1.0))
                                log_warn(
                                    f"Bridge request '{func_name}' disappeared without Ack; "
                                    f"performing single clean retry (id={req_id})."
                                )

                # Timeout expired
                if acked:
                    raise TimeoutError(f"Request '{func_name}' (id: {req_id}) was acknowledged by Resolve, but timed out after {timeout_secs}s.")
                else:
                    raise TimeoutError(
                        f"DaVinci Resolve did not acknowledge request '{func_name}'. "
                        f"Ensure DaVinci Resolve is running and 'Workspace -> Scripts -> BadWords Bridge' has been launched."
                    )
            finally:
                # Always remove request.lua and any per-request ack/response temp files
                for _p in [self.request_file, self.request_tmp]:
                    try:
                        if _p.exists():
                            _p.unlink()
                    except Exception:
                        pass
                for _rid in valid_req_ids:
                    for _fn in (f"ack_{_rid}.txt", f"ack_{_rid}.txt.tmp", f"response_{_rid}.json", f"response_{_rid}.json.tmp"):
                        try:
                            _fp = self.mailbox_dir / _fn
                            if _fp.exists():
                                _fp.unlink()
                        except Exception:
                            pass
