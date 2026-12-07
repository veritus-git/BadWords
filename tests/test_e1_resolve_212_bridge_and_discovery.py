#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Release 4.2.1 Stage E1:
- DaVinci Resolve 21.1.2 / 21.2 Lua Bridge compatibility (auto-subs patterns):
  - Chunked request.lua encoding <= 58000 UTF-8 bytes via table.concat({...})
  - Safe Lua reading without loadfile (fu:OpenFile + ReadLine + load)
  - Safe Lua writing without io / fu:SavePrefs (fu:OpenFile + WriteLine and SetPrefs + SetData fallback)
  - Stop / Owner / Probe / ProbeAck handshake (zero SavePrefs in idle loop, zero bridge_instance.txt, slash normalization)
- Custom Windows Resolve installation directory detection (Issue #21: D:\\davinciresolve\\)
  - Process path via Win32 OpenProcess + QueryFullProcessImageNameW
  - Registry (Uninstall InstallLocation/DisplayIcon, Blackmagic Design, App Paths)
  - Studio vs Free detection (fraunhofer_aac.dll) & RESOLVE_SCRIPT_LIB
- fusionscript probe & SystemError handling (#029) + resolve_wrapper_template.py ABI message
- Async RenderAudio over Bridge (StartAudioRender / PollAudioRender / CancelAudioRender, #023 occ 2)
"""

import base64
import ctypes
import json
import os
import re
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _eval_encoded_lua_request(lua_text: str):
    """Evaluates the generated request.lua structure (single-line or table.concat) in Python."""
    m_id = re.search(r'id\s*=\s*"([^"]+)"', lua_text)
    assert m_id, f"Missing id in request.lua: {lua_text[:200]}"
    req_id = m_id.group(1)

    if "table.concat({" not in lua_text:
        m_body = re.search(r'body\s*=\s*\[(=*)\[(.*?)\]\1\]', lua_text, re.DOTALL)
        assert m_body, "Missing single-line long bracket body"
        return req_id, m_body.group(2)

    m_block = re.search(r'body\s*=\s*table\.concat\(\{(.*?)\}\)', lua_text, re.DOTALL)
    assert m_block, "Missing table.concat block"
    parts = []
    for raw_line in m_block.group(1).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.endswith(","):
            line = line[:-1].strip()
        prefix = ""
        while True:
            if line.startswith('"\\n" .. '):
                prefix += "\n"
                line = line[len('"\\n" .. '):].strip()
            elif line.startswith('"\\r" .. '):
                prefix += "\r"
                line = line[len('"\\r" .. '):].strip()
            else:
                break
        m_lit = re.match(r'^\[(=*)\[(.*)\]\1\]$', line, re.DOTALL)
        assert m_lit, f"Invalid Lua long literal line: {line[:120]}"
        # Verify no premature closing delimiter exists inside literal
        eq = m_lit.group(1)
        inner = m_lit.group(2)
        assert f"]{eq}]" not in inner, f"Premature close token ]{eq}] inside chunk"
        assert not inner.endswith(f"]{eq}"), f"Boundary close hazard ]{eq} at end of chunk"
        parts.append(prefix + inner)
    return req_id, "".join(parts)


class TestE1Resolve212BridgeAndDiscovery(unittest.TestCase):
    def test_1_chunked_request_encoding_utf8_and_boundaries(self):
        from api.resolve_bridge import ResolveBridgeClient

        # Build > 65 KB JSON with multi-byte UTF-8 (Polish, Cyrillic, emoji), newlines, and ]==] tokens
        unit_text = "Zażółć gęślą jaźń Кириллица 🎬 ]=] ]==] \n\r "
        long_payload = {
            "func": "ImportLarge",
            "clips": [f"{i}:{unit_text}" for i in range(2500)],
        }
        body_json = json.dumps(long_payload, ensure_ascii=False)
        self.assertGreater(len(body_json.encode("utf-8")), 130_000)

        lua_code = ResolveBridgeClient._encode_request("998877", body_json)
        self.assertIn("table.concat({", lua_code)

        # Every single line MUST stay strictly below Resolve File:ReadLine() 65535-byte limit
        for line in lua_code.splitlines():
            self.assertLessEqual(
                len(line.encode("utf-8")),
                59_000,
                f"Line exceeded safe ReadLine limit: {len(line.encode('utf-8'))} bytes",
            )

        rid, reconstructed = _eval_encoded_lua_request(lua_code)
        self.assertEqual(rid, "998877")
        self.assertEqual(reconstructed, body_json)
        parsed = json.loads(reconstructed)
        self.assertEqual(parsed["func"], "ImportLarge")
        self.assertEqual(len(parsed["clips"]), 2500)

        # Edge case: chunk boundary ending with ] or ]=
        edge_json = json.dumps({"func": "Edge", "data": "A" * 57980 + "]=" + "B" * 2000})
        edge_lua = ResolveBridgeClient._encode_request("112233", edge_json)
        e_rid, e_reconstructed = _eval_encoded_lua_request(edge_lua)
        self.assertEqual(e_rid, "112233")
        self.assertEqual(e_reconstructed, edge_json)

    def test_2_lua_bridge_212_static_contracts_and_handshake(self):
        lua_src = (ROOT / "setupfiles" / "BadWords Bridge.lua").read_text(encoding="utf-8")

        # No long dashes anywhere in Lua source
        self.assertNotIn("\u2014", lua_src)
        self.assertNotIn("\u2013", lua_src)

        # 21.1.2+ safe request reader (loadfile optional -> fu:OpenFile + ReadLine + load)
        self.assertIn("rawget(_G, \"loadfile\")", lua_src)
        self.assertIn("FILE_MODE_READ", lua_src)
        self.assertIn("file:ReadLine()", lua_src)
        self.assertIn('type(line) ~= "string"', lua_src)
        self.assertIn("has_line_endings", lua_src)
        self.assertIn("ld(source, \"@\" .. path)", lua_src)
        self.assertIn("consumed = true", lua_src)
        self.assertIn("for _ = 1, 12 do", lua_src)

        # 21.1.2+ safe response writer (io -> fu:SavePrefs -> fu:OpenFile + WriteLine -> SetData flush)
        self.assertIn("local function bridge_write(", lua_src)
        self.assertIn("FILE_MODE_WRITE", lua_src)
        self.assertIn("f:WriteLine(", lua_src)
        self.assertIn('fu:SetData("BadWordsBridge.Flush"', lua_src)

        # Handshake Stop / Owner / Probe / ProbeAck (no bridge_instance.txt, Windows slash normalization)
        self.assertNotIn("bridge_instance.txt", lua_src)
        self.assertIn("normalize_path", lua_src)
        self.assertIn("Global.BadWordsBridge.Stop", lua_src)
        self.assertIn("Global.BadWordsBridge.Owner", lua_src)
        self.assertIn("Global.BadWordsBridge.Probe", lua_src)
        self.assertIn("Global.BadWordsBridge.ProbeAck", lua_src)
        self.assertIn("instance_check_ticks >= 20", lua_src)

        # ZERO SavePrefs inside the main idle server loop
        loop_idx = lua_src.index("while not quitServer do")
        idle_loop_src = lua_src[loop_idx:]
        self.assertNotIn("SavePrefs", idle_loop_src)

        # Async audio render handlers + Decision 6A DeleteRenderJob (never DeleteAllRenderJobs)
        for fn in ("StartAudioRender", "PollAudioRender", "CancelAudioRender"):
            self.assertIn(f"handlers.{fn}", lua_src)
        self.assertIn("DeleteRenderJob(job_id)", lua_src)
        self.assertNotIn("DeleteAllRenderJobs", lua_src)

    def test_3_bridge_client_reads_openfile_writeline_and_setdata_prefs(self):
        from api.resolve_bridge import ResolveBridgeClient

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            mb = td_p / "bridge"
            mb.mkdir(parents=True)
            (mb / "bridge_status.json").write_text('{"status":"online"}', encoding="utf-8")
            prefs_file = td_p / "Fusion.prefs"
            prefs_file.write_text('{ Global = { BadWordsBridge = { Status = "Online" } } }\n', encoding="utf-8")

            client = ResolveBridgeClient(install_dir=td_p)
            client.mailbox_dir = mb
            client.request_file = mb / "request.lua"
            client.request_tmp = mb / "request.tmp"
            client.find_fusion_prefs_path = lambda home_dir=None: prefs_file

            # 3a. Resolve 21.1.2+ responder using fu:OpenFile + WriteLine (trailing newline, no io/SavePrefs)
            def _openfile_responder():
                deadline = time.time() + 3.0
                while time.time() < deadline:
                    if client.request_file.is_file():
                        rid, _ = _eval_encoded_lua_request(client.request_file.read_text(encoding="utf-8"))
                        (mb / f"ack_{rid}.txt").write_text(f"{rid}\n", encoding="utf-8")
                        (mb / f"response_{rid}.json").write_text(
                            '{"ok":true,"project":"Resolve 21.2 OpenFile"}\n',
                            encoding="utf-8",
                        )
                        try:
                            client.request_file.unlink()
                        except Exception:
                            pass
                        return
                    time.sleep(0.01)

            t1 = threading.Thread(target=_openfile_responder, daemon=True)
            t1.start()
            res1 = client.call("GetTimelineInfo", timeout_secs=2.0)
            t1.join(timeout=2.0)
            self.assertEqual(res1.get("project"), "Resolve 21.2 OpenFile")

            # 3b. Fallback SetPrefs + SetData flush updating Fusion.prefs
            def _prefs_flush_responder():
                deadline = time.time() + 3.0
                while time.time() < deadline:
                    if client.request_file.is_file():
                        rid, _ = _eval_encoded_lua_request(client.request_file.read_text(encoding="utf-8"))
                        payload = base64.b64encode(b'{"ok":true,"project":"FlushPrefs"}').decode("ascii")
                        prefs_file.write_text(
                            '{\n  Global = {\n    BadWordsBridge = {\n'
                            f'      Ack = "{rid}",\n'
                            f'      Response = "{rid}:{payload}",\n'
                            '    },\n  },\n}\n',
                            encoding="utf-8",
                        )
                        try:
                            client.request_file.unlink()
                        except Exception:
                            pass
                        return
                    time.sleep(0.01)

            t2 = threading.Thread(target=_prefs_flush_responder, daemon=True)
            t2.start()
            res2 = client.call("GetTimelineInfo", timeout_secs=2.0)
            t2.join(timeout=2.0)
            self.assertEqual(res2.get("project"), "FlushPrefs")

            # 3c. Fixed reply files (bridge_ack.txt / bridge_reply.json)
            def _fixed_reply_responder():
                deadline = time.time() + 3.0
                while time.time() < deadline:
                    if client.request_file.is_file():
                        rid, _ = _eval_encoded_lua_request(client.request_file.read_text(encoding="utf-8"))
                        (mb / "bridge_ack.txt").write_text(f"{rid}\n", encoding="utf-8")
                        (mb / "bridge_reply.json").write_text(
                            json.dumps({"id": rid, "ok": True, "message": "Pong"}) + "\n",
                            encoding="utf-8",
                        )
                        try:
                            client.request_file.unlink()
                        except Exception:
                            pass
                        return
                    time.sleep(0.01)

            t3 = threading.Thread(target=_fixed_reply_responder, daemon=True)
            t3.start()
            res3 = client.call("Ping", timeout_secs=2.0)
            t3.join(timeout=2.0)
            self.assertTrue(res3.get("ok"))
            self.assertEqual(res3.get("message"), "Pong")

    def test_4_windows_custom_resolve_dir_discovery_studio_and_api_lib(self):
        from osdoc import OSDoctor

        with tempfile.TemporaryDirectory() as td:
            custom_dir = os.path.join(td, "D_drive", "davinciresolve")
            os.makedirs(os.path.join(custom_dir, "Developer", "Scripting", "Modules"), exist_ok=True)
            resolve_exe = os.path.join(custom_dir, "Resolve.exe")
            fusionscript_dll = os.path.join(custom_dir, "fusionscript.dll")
            aac_dll = os.path.join(custom_dir, "fraunhofer_aac.dll")
            Path(resolve_exe).write_bytes(b"MZ")
            Path(fusionscript_dll).write_bytes(b"MZ")
            Path(aac_dll).write_bytes(b"MZ")

            doc = OSDoctor.__new__(OSDoctor)
            doc.is_win = True
            doc.is_mac = False
            doc.is_linux = False
            doc.install_dir = os.path.join(td, "BadWords")
            doc.is_dev = False

            # 4a. Clean registry value helper handles DisplayIcon ",0" and quoted paths
            self.assertEqual(
                doc._clean_windows_resolve_dir(f'"{resolve_exe}",0'),
                custom_dir,
            )
            self.assertEqual(
                doc._clean_windows_resolve_dir(f'"{custom_dir}\\"'),
                custom_dir,
            )

            # 4b. Registry detection via fake winreg (Uninstall DisplayIcon / Blackmagic Design / App Paths)
            fake_tree = {
                (1, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"): (
                    ["{RESOLVE-GUID}"], {}
                ),
                (1, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{RESOLVE-GUID}"): (
                    [],
                    {
                        "DisplayName": "DaVinci Resolve",
                        "DisplayVersion": "21.2.0",
                        "DisplayIcon": f'"{resolve_exe}",0',
                    },
                ),
            }

            class _FakeWinreg:
                HKEY_LOCAL_MACHINE = 1
                HKEY_CURRENT_USER = 2

                @staticmethod
                def OpenKey(hkey, subkey):
                    if isinstance(hkey, tuple):
                        full = hkey[1] + "\\" + subkey
                        root = hkey[0]
                    else:
                        full = subkey
                        root = hkey
                    if (root, full) not in fake_tree:
                        raise OSError("not found")
                    return (root, full)

                @staticmethod
                def CloseKey(_k):
                    pass

                @staticmethod
                def QueryInfoKey(key):
                    subs, _vals = fake_tree[key]
                    return (len(subs), 0, 0)

                @staticmethod
                def EnumKey(key, idx):
                    return fake_tree[key][0][idx]

                @staticmethod
                def QueryValueEx(key, name):
                    vals = fake_tree[key][1]
                    if name not in vals:
                        raise OSError("missing value")
                    return (vals[name], 1)

            with patch.dict(sys.modules, {"winreg": _FakeWinreg}), \
                 patch.object(doc, "_detect_windows_resolve_dir_from_process", return_value=""):
                detected = doc._get_windows_resolve_install_dir()
                self.assertEqual(detected, custom_dir)

                # Studio MUST be detected via fraunhofer_aac.dll even if Uninstall DisplayName lacks "Studio"!
                info = doc.get_resolve_installation_info()
                self.assertTrue(info["installed"])
                self.assertEqual(info["edition"], "Studio")
                self.assertEqual(info["version"], "21.2.0")
                self.assertTrue(info["is_21_1_or_newer"])

                # get_resolve_api_path MUST set RESOLVE_SCRIPT_LIB to custom_dir\fusionscript.dll
                with patch.dict(os.environ, {}, clear=True):
                    api_path = doc.get_resolve_api_path()
                    self.assertEqual(os.environ.get("RESOLVE_SCRIPT_LIB"), fusionscript_dll)
                    self.assertEqual(
                        api_path,
                        os.path.join(custom_dir, "Developer", "Scripting", "Modules"),
                    )

            # 4c. Without fraunhofer_aac.dll -> detected as Free
            os.remove(aac_dll)
            doc._resolve_installation_info = None
            with patch.dict(sys.modules, {"winreg": _FakeWinreg}), \
                 patch.object(doc, "_detect_windows_resolve_dir_from_process", return_value=""):
                info_free = doc.get_resolve_installation_info()
                self.assertTrue(info_free["installed"])
                self.assertEqual(info_free["edition"], "Free")

            # 4d. Process detection via Win32 OpenProcess + QueryFullProcessImageNameW
            fake_k32 = MagicMock()
            fake_k32.CreateToolhelp32Snapshot.return_value = 100
            fake_k32.Process32FirstW.return_value = 1
            fake_k32.Process32NextW.return_value = 0
            fake_k32.OpenProcess.return_value = 200
            fake_k32.QueryFullProcessImageNameW.return_value = 1

            def _fill_proc_struct(_snap, ptr):
                from ctypes import wintypes as _wt
                # Populate szExeFile & th32ProcessID via ctypes cast matching osdoc.PROCESSENTRY32W
                class _PE(ctypes.Structure):
                    _fields_ = [
                        ("dwSize", _wt.DWORD),
                        ("cntUsage", _wt.DWORD),
                        ("th32ProcessID", _wt.DWORD),
                        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                        ("th32ModuleID", _wt.DWORD),
                        ("cntThreads", _wt.DWORD),
                        ("th32ParentProcessID", _wt.DWORD),
                        ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", _wt.DWORD),
                        ("szExeFile", ctypes.c_wchar * 260),
                    ]
                pe = ctypes.cast(ptr, ctypes.POINTER(_PE)).contents
                pe.th32ProcessID = 4242
                pe.szExeFile = "Resolve.exe"
                return 1

            def _fill_image_name(_h, _flags, buf, _sz_ptr):
                buf.value = resolve_exe
                return 1

            fake_k32.Process32FirstW.side_effect = _fill_proc_struct
            fake_k32.QueryFullProcessImageNameW.side_effect = _fill_image_name
            fake_windll = types.SimpleNamespace(kernel32=fake_k32)
            with patch.object(ctypes, "windll", fake_windll, create=True):
                proc_dir = doc._detect_windows_resolve_dir_from_process()
                self.assertEqual(proc_dir, custom_dir)

    def test_5_fusionscript_probe_from_badwords_exe_systemerror_and_wrapper(self):
        from api.resolve_handler import ResolveHandler

        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td) / "BadWords"
            scripts_dir = app_dir / "venv" / "Scripts"
            scripts_dir.mkdir(parents=True)
            badwords_exe = app_dir / "BadWords.exe"
            venv_py = scripts_dir / "python.exe"
            venv_pyw = scripts_dir / "pythonw.exe"
            badwords_exe.write_bytes(b"MZ")
            venv_py.write_bytes(b"MZ")
            venv_pyw.write_bytes(b"MZ")

            os_doc = MagicMock()
            os_doc.install_dir = str(app_dir)
            os_doc.get_venv_python_path.return_value = str(venv_py)
            os_doc.get_resolve_installation_info.return_value = {"installed": True, "edition": "Studio"}
            os_doc.get_resolve_api_path.return_value = str(app_dir / "ResolveModules")

            rh = ResolveHandler.__new__(ResolveHandler)
            rh.os_doc = os_doc
            rh.bmd = None

            # 5a. Even if sys.executable is BadWords.exe (or get_venv_python_path returned pythonw.exe),
            #     _resolve_probe_python_exe MUST find venv/Scripts/python.exe and run the probe!
            os_doc.get_venv_python_path.return_value = str(venv_pyw)
            with patch.object(sys, "executable", str(badwords_exe)):
                resolved = rh._resolve_probe_python_exe()
                self.assertEqual(resolved, str(venv_py))

                prev_cache = ResolveHandler._fusionscript_probe_result
                ResolveHandler._fusionscript_probe_result = None
                try:
                    with patch("subprocess.run") as mock_run:
                        mock_run.return_value = MagicMock(returncode=1)
                        ok = rh._probe_resolve_script_import(str(app_dir))
                        self.assertFalse(ok)
                        mock_run.assert_called_once()
                        self.assertEqual(mock_run.call_args[0][0][0], str(venv_py))
                finally:
                    ResolveHandler._fusionscript_probe_result = prev_cache

            # 5b. _load_resolve_script_module MUST catch SystemError (#029) and NOT crash
            ResolveHandler._fusionscript_probe_result = True
            try:
                fake_mod = types.ModuleType("DaVinciResolveScript")
                mod_dir = app_dir / "ResolveModules"
                mod_dir.mkdir(parents=True)
                (mod_dir / "DaVinciResolveScript.py").write_text(
                    'raise SystemError("initialization of fusionscript failed without raising an exception")\n',
                    encoding="utf-8",
                )
                sys_path_before = list(sys.path)
                sys.modules.pop("DaVinciResolveScript", None)
                try:
                    rh._load_resolve_script_module(silent=False)
                    self.assertIsNone(rh.bmd)
                finally:
                    sys.modules.pop("DaVinciResolveScript", None)
                    sys.path[:] = sys_path_before
            finally:
                ResolveHandler._fusionscript_probe_result = None

        # 5c. resolve_wrapper_template.py ABI mismatch message must not falsely claim Lua Bridge auto-started
        tmpl = (ROOT / "setupfiles" / "resolve_wrapper_template.py").read_text(encoding="utf-8")
        self.assertNotIn("Launching BadWords standalone process with Lua Bridge", tmpl)
        self.assertIn("External scripting using: Local", tmpl)
        self.assertIn("BadWords Bridge", tmpl)

    def test_6_async_render_audio_bridge_long_timeline_and_fallback(self):
        from api.resolve_handler import ResolveHandler

        with tempfile.TemporaryDirectory() as td:
            wav_path = os.path.join(td, "long_uid.wav")
            Path(wav_path).write_bytes(b"RIFF....WAVE")

            rh = ResolveHandler.__new__(ResolveHandler)
            rh.backend = "bridge"
            rh.os_doc = None
            rh.bridge_client = MagicMock()

            now = {"t": 1000.0}
            poll_seq = [
                {"ok": True, "state": "rendering", "in_progress": True, "progress": 10},
                {"ok": True, "state": "rendering", "in_progress": True, "progress": 45},
                {"ok": True, "state": "rendering", "in_progress": True, "progress": 80},
                {"ok": True, "state": "complete", "progress": 100, "file_path": wav_path},
            ]
            poll_idx = {"i": 0}
            cb_values = []

            def fake_call(fn_name, args=None, timeout_secs=10.0):
                if fn_name == "StartAudioRender":
                    return {"ok": True, "job_id": "aud-job-7h"}
                if fn_name == "PollAudioRender":
                    res = poll_seq[poll_idx["i"]]
                    poll_idx["i"] += 1
                    # Simulate 150s between percentage advances -> 450s total (> old 300s fixed timeout!)
                    now["t"] += 150.0
                    return res
                return {"ok": True}

            rh.bridge_client.call.side_effect = fake_call
            with patch("api.resolve_handler.time.time", side_effect=lambda: now["t"]), \
                 patch("api.resolve_handler.time.sleep", return_value=None):
                out = rh.render_audio(
                    "long_uid", td, timeline_name="7h Timeline",
                    progress_callback=cb_values.append,
                )

            self.assertEqual(out, wav_path)
            self.assertEqual(cb_values, [10, 45, 80, 100])

            # 6b. Inactivity stall >= 300s cancels cleanly via CancelAudioRender
            now_stall = {"t": 2000.0}
            cancel_calls = []

            def fake_call_stall(fn_name, args=None, timeout_secs=10.0):
                if fn_name == "StartAudioRender":
                    return {"ok": True, "job_id": "aud-stall"}
                if fn_name == "PollAudioRender":
                    now_stall["t"] += 160.0
                    return {"ok": True, "state": "rendering", "in_progress": True, "progress": 15}
                if fn_name == "CancelAudioRender":
                    cancel_calls.append(args)
                    return {"ok": True}
                return {"ok": True}

            rh.bridge_client.call.side_effect = fake_call_stall
            with patch("api.resolve_handler.time.time", side_effect=lambda: now_stall["t"]), \
                 patch("api.resolve_handler.time.sleep", return_value=None):
                out_stall = rh.render_audio("long_uid", td)

            self.assertIsNone(out_stall)
            self.assertEqual(cancel_calls, [{"job_id": "aud-stall"}])

            # 6c. Backwards compatibility fallback to legacy RenderAudio on Unknown function
            def fake_call_legacy(fn_name, args=None, timeout_secs=10.0):
                if fn_name == "StartAudioRender":
                    return {"error": "Unknown function: StartAudioRender"}
                if fn_name == "RenderAudio":
                    return {"ok": True, "file_path": wav_path}
                return {"ok": True}

            rh.bridge_client.call.side_effect = fake_call_legacy
            out_legacy = rh.render_audio("long_uid", td)
            self.assertEqual(out_legacy, wav_path)


if __name__ == "__main__":
    unittest.main()
