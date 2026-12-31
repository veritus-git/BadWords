#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Fast regression suite for ROADMAP_CEMENTING.md Point 16:
DaVinci Resolve connectivity, Free 21.1+ Lua Bridge, Resolve discovery/deployment,
async jump queue FIFO/coalescing/shutdown, and standalone no-Resolve isolation.
"""

import base64
import builtins
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _make_fake_os_doc(
    install_dir: str,
    installed: bool = False,
    edition: str = "Unknown",
    version: str = "",
    is_21_1: bool = False,
    proc_running: bool = False,
):
    doc = MagicMock()
    doc.install_dir = install_dir
    doc.is_dev = True
    doc.get_resolve_installation_info.return_value = {
        "installed": installed,
        "edition": edition,
        "version": version,
        "version_tuple": (21, 1, 0) if is_21_1 else (0, 0, 0),
        "is_21_1_or_newer": is_21_1,
    }
    doc.is_process_running.return_value = proc_running
    doc.cleanup_stale_bridge_processes.return_value = None
    doc.get_resolve_api_path.return_value = ""
    return doc


def _utf8_to_lua_u_e0(text: str) -> str:
    """Mirror BadWords Bridge.lua escaping of raw UTF-8 bytes >= 128 as \\uE0xx."""
    out = []
    for b in text.encode("utf-8"):
        if b >= 128:
            out.append(f"\\u{0xE000 + b:04x}")
        else:
            out.append(chr(b))
    return "".join(out)


class TestPoint16ArchitectureAndFacade(unittest.TestCase):
    def test_subpackage_layout_and_no_long_dashes(self):
        facade_path = SRC_DIR / "api" / "resolve_handler.py"
        pkg_dir = SRC_DIR / "api" / "resolve"
        self.assertTrue(facade_path.is_file())
        facade_lines = facade_path.read_text(encoding="utf-8").splitlines()
        self.assertLess(len(facade_lines), 200)

        for name in ("__init__.py", "transport.py", "rendering.py", "timeline_ops.py", "assembly_ops.py"):
            p = pkg_dir / name
            self.assertTrue(p.is_file(), f"Missing {p}")
            txt = p.read_text(encoding="utf-8")
            self.assertNotIn("\u2013", txt, f"En-dash in {p}")
            self.assertNotIn("\u2014", txt, f"Em-dash in {p}")

        facade_txt = facade_path.read_text(encoding="utf-8")
        self.assertNotIn("\u2013", facade_txt)
        self.assertNotIn("\u2014", facade_txt)

    def test_facade_monkeypatch_and_new_compat(self):
        from api.resolve_handler import ResolveHandler
        from api.resolve import _resolve_time_mod

        rh = ResolveHandler.__new__(ResolveHandler)
        self.assertEqual(ResolveHandler.PROXY_POLL_INTERVAL_SECONDS, 0.25)
        self.assertEqual(rh.PROXY_POLL_INTERVAL_SECONDS, 0.25)
        self.assertEqual(rh._resolve_proxy_dimensions("480p"), (854, 480))

        slept = []
        clock = {"t": 1234.0}
        with patch("api.resolve_handler.time.sleep", side_effect=lambda s: slept.append(s)), \
             patch("api.resolve_handler.time.time", side_effect=lambda: clock["t"]):
            self.assertEqual(_resolve_time_mod().time(), 1234.0)
            rh._sleep_interruptible(0.25)
        self.assertTrue(slept)
        self.assertAlmostEqual(sum(slept), 0.25, places=3)

        # Ensure probe result cache stays bound to ResolveHandler._fusionscript_probe_result
        prev = ResolveHandler._fusionscript_probe_result
        try:
            ResolveHandler._fusionscript_probe_result = True
            self.assertTrue(rh._probe_resolve_script_import("/nonexistent/api"))
            ResolveHandler._fusionscript_probe_result = False
            self.assertFalse(rh._probe_resolve_script_import("/nonexistent/api"))
        finally:
            ResolveHandler._fusionscript_probe_result = prev

    def test_count_source_audio_streams_unmocked_ffprobe_and_ffmpeg_fallback(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        os_doc = MagicMock()
        os_doc.get_subprocess_kwargs.return_value = {}
        os_doc.get_ffprobe_cmd.return_value = "ffprobe"
        os_doc.get_ffmpeg_cmd.return_value = "ffmpeg"
        rh.os_doc = os_doc

        with tempfile.NamedTemporaryFile(suffix=".mkv", delete=False) as tf:
            media_path = tf.name
        try:
            # 1. ffprobe path returns 2 audio streams
            ffprobe_res = SimpleNamespace(returncode=0, stdout="0\n1\n", stderr="")
            with patch("api.resolve.timeline_ops.subprocess.run", return_value=ffprobe_res) as mock_run:
                self.assertEqual(rh._count_source_audio_streams(media_path), 2)
                mock_run.assert_called_once()

            # 2. ffprobe fails -> ffmpeg stderr fallback detects 2 audio streams
            rh._source_audio_stream_count_cache = {}
            os_doc.get_ffprobe_cmd.return_value = ""
            ffmpeg_stderr = (
                "  Stream #0:0(und): Video: h264, yuv420p, 1920x1080, 30 fps\n"
                "  Stream #0:1(eng): Audio: aac, 48000 Hz, stereo, fltp, 160 kb/s\n"
                "  Stream #0:2(eng): Audio: aac, 48000 Hz, stereo, fltp, 160 kb/s\n"
            )
            ffmpeg_res = SimpleNamespace(returncode=1, stdout="", stderr=ffmpeg_stderr)
            with patch("api.resolve.timeline_ops.subprocess.run", return_value=ffmpeg_res) as mock_run2:
                self.assertEqual(rh._count_source_audio_streams(media_path), 2)
                mock_run2.assert_called_once()
        finally:
            try:
                os.unlink(media_path)
            except OSError:
                pass


class TestPoint16StandaloneAndEditionMatrix(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="bw_p16_")
        self._had_builtin_resolve = hasattr(builtins, "resolve")
        self._prev_builtin_resolve = getattr(builtins, "resolve", None)
        if self._had_builtin_resolve:
            delattr(builtins, "resolve")

    def tearDown(self):
        if self._had_builtin_resolve:
            builtins.resolve = self._prev_builtin_resolve
        elif hasattr(builtins, "resolve"):
            delattr(builtins, "resolve")
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_standalone_no_resolve_zero_probes_zero_bridge_calls(self):
        from api.resolve_handler import ResolveHandler

        doc = _make_fake_os_doc(self._tmp, installed=False, proc_running=False)
        with patch.object(ResolveHandler, "_probe_resolve_script_import") as mock_probe, \
             patch.object(ResolveHandler, "_load_resolve_script_module") as mock_load, \
             patch("api.resolve_bridge.ResolveBridgeClient.is_bridge_alive") as mock_alive:
            rh = ResolveHandler(doc)
            try:
                self.assertIsNone(rh.backend)
                self.assertFalse(rh.is_connected())
                self.assertFalse(rh.is_bridge_connected())
                mock_probe.assert_not_called()
                mock_load.assert_not_called()
                mock_alive.assert_not_called()
                req_file = rh.bridge_client.mailbox_dir / "request.lua"
                self.assertFalse(req_file.exists())

                # Safe empty values for read methods
                self.assertEqual(rh.get_current_project_name(), "")
                self.assertEqual(rh.get_current_timeline_name(), "")
                self.assertEqual(rh.get_all_timelines(), [])
                self.assertEqual(rh.get_audio_tracks("Missing"), [])
                self.assertEqual(rh.get_timeline_tracks("Missing"), ([], []))
                self.assertFalse(rh.open_page("edit"))
                self.assertEqual(rh.get_timeline_source_files("Missing"), [])
                self.assertEqual(rh.get_timeline_start_frame(), 0)
            finally:
                rh.shutdown(timeout_secs=0.5)

    def test_embedded_priority_and_disconnect_clears_stale_state(self):
        from api.resolve_handler import ResolveHandler

        fake_tl = MagicMock()
        fake_tl.GetName.return_value = "MainTL"
        fake_tl.GetSetting.return_value = "25"
        fake_proj = MagicMock()
        fake_proj.GetName.return_value = "EmbeddedProj"
        fake_proj.GetMediaPool.return_value = MagicMock()
        fake_proj.GetCurrentTimeline.return_value = fake_tl
        fake_pm = MagicMock()
        fake_pm.GetCurrentProject.return_value = fake_proj
        fake_resolve = MagicMock()
        fake_resolve.GetProjectManager.return_value = fake_pm
        fake_resolve.GetProductName.return_value = "DaVinci Resolve"
        fake_resolve.GetVersion.return_value = [21, 1, 0]

        builtins.resolve = fake_resolve
        doc = _make_fake_os_doc(self._tmp, installed=False, proc_running=False)
        rh = ResolveHandler(doc)
        try:
            # Must connect natively even though get_resolve_installation_info()["installed"] is False
            self.assertEqual(rh.backend, "native")
            self.assertTrue(rh.is_connected())
            self.assertEqual(rh.get_current_project_name(), "EmbeddedProj")
            self.assertEqual(rh.bridge_version, "21.1.0")
            rh._drt_probe_cached = True

            # Simulate Resolve closing: remove embedded global AND cached object raises IPC error
            delattr(builtins, "resolve")
            fake_resolve.GetProjectManager.side_effect = RuntimeError("Resolve closed")
            rh.refresh_context(silent=True)
            self.assertIsNone(rh.backend)
            self.assertFalse(rh.is_connected())
            self.assertIsNone(rh.resolve)
            self.assertIsNone(rh.project)
            self.assertIsNone(rh.timeline)
            self.assertEqual(rh.bridge_project_name, "")
            self.assertEqual(rh.bridge_timeline_name, "")
            self.assertEqual(rh.bridge_product_name, "")
            self.assertEqual(rh.bridge_version, "")
            self.assertIsNone(rh._drt_probe_cached)
        finally:
            rh.shutdown(timeout_secs=0.5)

    def test_free_21_1_vs_studio_matrix(self):
        from api.resolve_handler import ResolveHandler

        # --- Free 21.1+ ---
        doc_free = _make_fake_os_doc(
            self._tmp, installed=True, edition="Free", version="21.1.0", is_21_1=True, proc_running=True
        )
        with patch.object(ResolveHandler, "_load_resolve_script_module") as mock_load, \
             patch("api.resolve_bridge.ResolveBridgeClient.is_bridge_alive", return_value=True), \
             patch("api.resolve_bridge.ResolveBridgeClient.call") as mock_call:
            mock_call.return_value = {
                "ok": True,
                "project": "FreeProj",
                "current_timeline": "TL1",
                "product_name": "DaVinci Resolve",
                "version": "21.1.0",
                "fps": 24.0,
                "start_frame": 86400,
                "timelines": ["TL1"],
            }
            rh_free = ResolveHandler(doc_free)
            try:
                mock_load.assert_not_called()
                self.assertEqual(rh_free.backend, "bridge")
                self.assertTrue(rh_free.is_bridge_connected())
                self.assertTrue(rh_free.is_free_21_1_or_newer())
                self.assertFalse(rh_free.can_use_drt())
                self.assertEqual(rh_free.export_timeline_drt("TL1", os.path.join(self._tmp, "out.drt")), (False, 0))
            finally:
                rh_free.shutdown(timeout_secs=0.5)

        # --- Studio ---
        fake_proj = MagicMock()
        fake_proj.GetName.return_value = "StudioProj"
        fake_proj.GetMediaPool.return_value = MagicMock()
        fake_proj.GetCurrentTimeline.return_value = None
        fake_pm = MagicMock()
        fake_pm.GetCurrentProject.return_value = fake_proj
        fake_studio_resolve = MagicMock()
        fake_studio_resolve.GetProjectManager.return_value = fake_pm
        fake_studio_resolve.GetProductName.return_value = "DaVinci Resolve Studio"
        fake_studio_resolve.GetVersion.return_value = [21, 1, 0]
        fake_bmd = MagicMock()
        fake_bmd.scriptapp.return_value = fake_studio_resolve

        doc_studio = _make_fake_os_doc(
            self._tmp, installed=True, edition="Studio", version="21.1.0", is_21_1=True, proc_running=True
        )
        rh_studio = ResolveHandler.__new__(ResolveHandler)
        rh_studio.os_doc = doc_studio
        rh_studio.resolve = None
        rh_studio.bmd = fake_bmd
        rh_studio.backend = None
        rh_studio.bridge_client = MagicMock()
        rh_studio._shutdown_event = threading.Event()
        rh_studio._connect(silent=True)
        self.assertEqual(rh_studio.backend, "native")
        self.assertTrue(rh_studio.is_connected())
        self.assertFalse(rh_studio.is_free_21_1_or_newer())


class TestPoint16BridgeIPCAndParity(unittest.TestCase):
    def setUp(self):
        self._tmp = Path(tempfile.mkdtemp(prefix="bw_p16_br_"))

    def tearDown(self):
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _make_client_with_prefs(self):
        inst = self._tmp / "app"
        inst.mkdir(parents=True, exist_ok=True)
        profile_dir = self._tmp / "home" / ".local" / "share" / "DaVinciResolve" / "Fusion" / "Profiles" / "Default"
        profile_dir.mkdir(parents=True, exist_ok=True)
        prefs_path = profile_dir / "Fusion.prefs"
        prefs_path.write_text('{\n\tGlobal = {\n\t\tBadWordsBridge = {\n\t\t\tStatus = "Online",\n\t\t},\n\t},\n}\n', encoding="utf-8")
        from api.resolve_bridge import ResolveBridgeClient
        client = ResolveBridgeClient(install_dir=inst)
        return client, prefs_path

    def test_prefs_roundtrip_with_polish_utf8_and_ansi_fallback(self):
        client, prefs_path = self._make_client_with_prefs()
        polish_text = "za\u017c\u00f3\u0142\u0107 g\u0119\u015bl\u0105 ja\u017a\u0144"

        def _fake_resolve_server():
            deadline = time.time() + 2.0
            while time.time() < deadline:
                if client.request_file.is_file():
                    req_txt = client.request_file.read_text(encoding="utf-8")
                    m = re.search(r'id = "([^"]+)"', req_txt)
                    if m:
                        rid = m.group(1)
                        resp_json = json.dumps({"ok": True, "project": polish_text}, ensure_ascii=False)
                        safe = _utf8_to_lua_u_e0(resp_json)
                        b64 = base64.b64encode(safe.encode("ascii")).decode("ascii")
                        prefs_path.write_text(
                            f'{{\n\tGlobal = {{\n\t\tBadWordsBridge = {{\n'
                            f'\t\t\tAck = "{rid}",\n'
                            f'\t\t\tResponse = "{rid}:{b64}",\n'
                            f'\t\t}},\n\t}},\n}}\n',
                            encoding="utf-8",
                        )
                        return
                time.sleep(0.01)

        with patch.object(client, "find_fusion_prefs_path", return_value=prefs_path):
            t = threading.Thread(target=_fake_resolve_server, daemon=True)
            t.start()
            res = client.call("GetTimelineInfo", timeout_secs=2.0)
            t.join(timeout=1.0)
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("project"), polish_text)

        # Also test Windows locale ANSI fallback on non-UTF-8 raw bytes
        cp1252_payload = "".join(f"\\u{0xE000 + b:04x}" for b in "caf\xe9".encode("cp1252"))
        with patch.object(sys, "platform", "win32"), \
             patch("locale.getpreferredencoding", return_value="cp1252"):
            self.assertEqual(client._decode_response_string(cp1252_payload), "caf\xe9")

    def test_fast_file_response_roundtrip_and_tmp_cleanup(self):
        client, prefs_path = self._make_client_with_prefs()

        def _fake_file_server():
            deadline = time.time() + 2.0
            while time.time() < deadline:
                if client.request_file.is_file():
                    req_txt = client.request_file.read_text(encoding="utf-8")
                    m = re.search(r'id = "([^"]+)"', req_txt)
                    if m:
                        rid = m.group(1)
                        (client.mailbox_dir / f"ack_{rid}.txt").write_text(rid, encoding="utf-8")
                        (client.mailbox_dir / f"response_{rid}.json").write_text(
                            json.dumps({"ok": True, "message": "Pong"}), encoding="utf-8"
                        )
                        return
                time.sleep(0.01)

        with patch.object(client, "find_fusion_prefs_path", return_value=prefs_path):
            t = threading.Thread(target=_fake_file_server, daemon=True)
            t.start()
            res = client.call("Ping", timeout_secs=2.0)
            t.join(timeout=1.0)
        self.assertEqual(res, {"ok": True, "message": "Pong"})

        # Verify request.tmp is unlinked on replace failure
        with patch.object(client, "find_fusion_prefs_path", return_value=prefs_path), \
             patch.object(Path, "replace", side_effect=OSError("disk locked")):
            with self.assertRaises(IOError):
                client.call("Ping", timeout_secs=0.5)
        self.assertFalse(client.request_tmp.exists())

    def test_multichunk_request_roundtrip_and_escaped_pref_extraction(self):
        from api.resolve_bridge import ResolveBridgeClient
        from api.resolve_py_bridge import parse_request_lua

        big_note = "Za\u017c\u00f3\u0142\u0107 " * 5500  # > 58 KB UTF-8
        payload = {"func": "ReapplyClipColors", "timeline_name": "TL", "note": big_note}
        body_json = json.dumps(payload, ensure_ascii=False)
        self.assertGreater(len(body_json.encode("utf-8")), 58000)

        lua_req = ResolveBridgeClient._encode_request("999001", body_json)
        self.assertIn("table.concat", lua_req)
        parsed = parse_request_lua(lua_req)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["id"], "999001")
        self.assertEqual(json.loads(parsed["body"]), payload)

        # Escape-aware _extract_pref_value ignores outside keys and preserves escaped quotes/backslashes
        prefs = (
            'Global = {\n'
            '  OtherTool = { Response = "wrong:123" },\n'
            '  BadWordsBridge = {\n'
            '    MailboxDir = "C:\\\\Users\\\\Test\\\\bridge",\n'
            '    Note = "hello \\"world\\" ok",\n'
            '  },\n'
            '  Another = { Note = "outside" },\n'
            '}\n'
        )
        self.assertEqual(
            ResolveBridgeClient._extract_pref_value(prefs, "MailboxDir"),
            r"C:\\Users\\Test\\bridge",
        )
        self.assertEqual(
            ResolveBridgeClient._extract_pref_value(prefs, "Note"),
            r'hello \"world\" ok',
        )
        self.assertIsNone(ResolveBridgeClient._extract_pref_value(prefs, "Response"))

    def test_dev_git_checkout_mailbox_isolation(self):
        from api.resolve_bridge import ResolveBridgeClient

        # Fake git repo: <tmp>/repo/.git and <tmp>/repo/src
        repo = self._tmp / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "src").mkdir(parents=True)
        with patch.object(ResolveBridgeClient, "get_fusion_support_dirs", return_value=[]):
            mb = ResolveBridgeClient._get_mailbox_dir(install_dir=repo / "src")
        self.assertFalse((repo / "src" / "bridge").exists())
        self.assertEqual(mb, repo / ".dev_workspace" / "bridge")

        # Non-git install: <tmp>/installed/src still uses <tmp>/installed/src/bridge
        installed = self._tmp / "installed"
        (installed / "src").mkdir(parents=True)
        with patch.object(ResolveBridgeClient, "get_fusion_support_dirs", return_value=[]):
            mb2 = ResolveBridgeClient._get_mailbox_dir(install_dir=installed / "src")
        self.assertEqual(mb2, installed / "src" / "bridge")

    def test_lua_and_py_bridge_29_handler_parity_and_unicode_decoder(self):
        lua_src = (REPO_ROOT / "setupfiles" / "BadWords Bridge.lua").read_text(encoding="utf-8")
        py_src = (SRC_DIR / "api" / "resolve_py_bridge.py").read_text(encoding="utf-8")

        lua_handlers = re.findall(r"handlers\.([A-Za-z0-9_]+)\s*=\s*function", lua_src)
        m = re.search(r"self\._handlers.*?=\s*\{(.*?)\n\s*\}", py_src, re.S)
        self.assertIsNotNone(m)
        py_handlers = re.findall(r'"([^"]+)"\s*:', m.group(1))
        self.assertEqual(len(lua_handlers), 29)
        self.assertEqual(set(lua_handlers), set(py_handlers))

        # Check BMP UTF-8 decoder branches and strict hex validation exist in Lua source
        self.assertIn('hex:match("^[0-9a-fA-F]+$")', lua_src)
        self.assertIn("cp and cp >= 0", lua_src)
        self.assertIn("cp < 0x80", lua_src)
        self.assertIn("cp < 0x800", lua_src)
        self.assertIn("0xC0 + floor(cp / 0x40)", lua_src)
        self.assertIn("0xE0 + floor(cp / 0x1000)", lua_src)

        # Verify exact math against UTF-8 encoding for ASCII, 2-byte Polish, and 3-byte BMP
        for ch in ("A", "\u0142", "\u00f3", "\u0119", "\u017c", "\u0144", "\u20ac", "\u4e2d"):
            cp = ord(ch)
            if cp < 0x80:
                encoded = bytes([cp])
            elif cp < 0x800:
                encoded = bytes([0xC0 + (cp // 0x40), 0x80 + (cp % 0x40)])
            else:
                encoded = bytes([0xE0 + (cp // 0x1000), 0x80 + ((cp // 0x40) % 0x40), 0x80 + (cp % 0x40)])
            self.assertEqual(encoded, ch.encode("utf-8"))

        # Optional live syntax check if lua/luac is available in PATH
        luac = shutil.which("luac")
        if luac:
            res = subprocess.run([luac, "-p", str(REPO_ROOT / "setupfiles" / "BadWords Bridge.lua")], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)


class TestPoint16AsyncQueueAndShutdown(unittest.TestCase):
    def test_fifo_coalescing_task_done_and_idempotent_shutdown(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.bridge_client = MagicMock()
        rh._shutdown_event = threading.Event()
        import queue
        rh._async_queue = queue.Queue()

        gate = threading.Event()
        executed = []

        def fake_jump(seconds, timeline_name=None):
            if not gate.is_set():
                gate.wait(timeout=2.0)
            executed.append(("jump", seconds))

        def fake_set_tl(name):
            executed.append(("set_timeline", name))
            return True

        rh._do_jump_to_seconds = fake_jump
        rh._do_set_current_timeline = fake_set_tl
        rh._async_thread = threading.Thread(target=rh._async_worker, daemon=True)
        rh._async_thread.start()

        # Enqueue a burst: jump(1), jump(2), set_timeline("TL_B"), jump(5), jump(9)
        rh.jump_to_seconds(1.0, async_exec=True)
        rh.jump_to_seconds(2.0, async_exec=True)
        rh.set_current_timeline("TL_B", async_exec=True)
        rh.jump_to_seconds(5.0, async_exec=True)
        rh.jump_to_seconds(9.0, async_exec=True)
        time.sleep(0.05)  # let worker pick up & coalesce first jump burst before gate opens
        gate.set()

        # Must finish without leaked unfinished task counts
        done_evt = threading.Event()
        def _join():
            rh._async_queue.join()
            done_evt.set()
        jt = threading.Thread(target=_join, daemon=True)
        jt.start()
        self.assertTrue(done_evt.wait(timeout=2.0), "async_queue.join() hung (leaked task_done)")
        self.assertEqual(executed, [("jump", 2.0), ("set_timeline", "TL_B"), ("jump", 9.0)])

        # Shutdown cleanly and idempotently
        t0 = time.monotonic()
        rh.shutdown(timeout_secs=0.5)
        rh.shutdown(timeout_secs=0.5)
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertFalse(rh._async_thread.is_alive())
        rh.bridge_client.request_cancel.assert_called()

        # Post-shutdown async enqueues must be ignored
        rh.jump_to_seconds(99.0, async_exec=True)
        self.assertFalse(rh.set_current_timeline("TL_AFTER", async_exec=True))
        self.assertTrue(rh._async_queue.empty())

    def test_background_lifecycle_close_event_calls_shutdown(self):
        from PySide6.QtWidgets import QDialog
        from gui.controllers.background_lifecycle_controller import BackgroundLifecycleController

        fake_box = MagicMock()
        fake_box.exec.return_value = QDialog.Accepted

        rh = MagicMock()
        win = SimpleNamespace(
            _is_closing=False,
            txt=lambda k, *a: k,
            engine=SimpleNamespace(resolve_handler=rh),
        )
        ctrl = BackgroundLifecycleController(win)
        ev = MagicMock()
        with patch("gui.dialogs.msgbox.CustomMsgBox", return_value=fake_box):
            ctrl.close_event(ev)
        rh.shutdown.assert_called_once_with(timeout_secs=0.5)

        # Fallback to bridge_client.request_cancel when mock lacks shutdown
        bc = MagicMock()
        rh_legacy = SimpleNamespace(bridge_client=bc)
        win2 = SimpleNamespace(
            _is_closing=False,
            txt=lambda k, *a: k,
            engine=SimpleNamespace(resolve_handler=rh_legacy),
        )
        ctrl2 = BackgroundLifecycleController(win2)
        with patch("gui.dialogs.msgbox.CustomMsgBox", return_value=fake_box):
            ctrl2.close_event(MagicMock())
        bc.request_cancel.assert_called_once()


class TestPoint16LinuxDiscoveryAndDevGuard(unittest.TestCase):
    def test_linux_home_resolve_discovery_and_utility_dirs(self):
        import osdoc

        doc = osdoc.OSDoctor.__new__(osdoc.OSDoctor)
        doc.is_win = False
        doc.is_mac = False
        doc.is_linux = True
        doc.home_dir = "/home/tester"
        doc._resolve_installation_info = None
        doc.get_subprocess_kwargs = lambda: {}

        def fake_isfile(p):
            return p.replace("\\", "/") == "/home/resolve/bin/resolve"

        def fake_isdir(p):
            return p.replace("\\", "/") in ("/home/resolve", "/home/resolve/Developer/Scripting")

        def fake_exists(p):
            return p.replace("\\", "/") in (
                "/home/resolve/Developer/Scripting/Modules",
                "/home/resolve/libs/Fusion/fusionscript.so",
            )

        with patch("os.path.isfile", side_effect=fake_isfile), \
             patch("os.path.isdir", side_effect=fake_isdir), \
             patch("os.path.exists", side_effect=fake_exists), \
             patch("shutil.which", return_value=None), \
             patch("subprocess.run", side_effect=OSError("skip")), \
             patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RESOLVE_SCRIPT_LIB", None)
            os.environ.pop("RESOLVE_SCRIPT_API", None)
            info = doc.get_resolve_installation_info()
            self.assertTrue(info["installed"])
            api_p = doc.get_resolve_api_path()
            self.assertEqual(api_p.replace("\\", "/"), "/home/resolve/Developer/Scripting/Modules")
            util_dirs = [d.replace("\\", "/") for d in doc.get_resolve_script_utility_dirs()]
            self.assertIn("/home/resolve/libs/Fusion/Scripts/Utility", util_dirs)
            self.assertIn("/home/resolve/Fusion/Scripts/Utility", util_dirs)

        # When /home/resolve does not exist, utility dirs must NOT include /home/resolve/*
        with patch("os.path.isdir", return_value=False):
            util_dirs_default = [d.replace("\\", "/") for d in doc.get_resolve_script_utility_dirs()]
            self.assertFalse(any(d.startswith("/home/resolve") for d in util_dirs_default))

    def test_dev_mode_sync_resolve_scripts_never_writes(self):
        import osdoc

        doc = osdoc.OSDoctor.__new__(osdoc.OSDoctor)
        doc.is_dev = True
        doc._dev_sync_logged = False
        with patch.dict(os.environ, {"BADWORDS_DEV_SYNC_RESOLVE": "0"}, clear=False), \
             patch.object(doc, "get_resolve_installation_info") as mock_info, \
             patch.object(doc, "get_resolve_script_utility_dirs") as mock_dirs:
            doc.sync_resolve_scripts(force=True)
            mock_info.assert_not_called()
            mock_dirs.assert_not_called()


if __name__ == "__main__":
    unittest.main()
