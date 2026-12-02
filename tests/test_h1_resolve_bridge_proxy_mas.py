#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Hotfix Session H1:
- HF-02: Bridge Ack (`fu:SavePrefs()` returns `nil`, single write, Ack before request.lua removal,
  macOS `fallback_request_file`, `retry_grace >= 1.2s`, original+retried `req_id` acceptance,
  `cancel_event` fast abort, `Fusion.prefs` path refresh, `welcome_view` `_refreshing_connection`)
- HF-02 / Crash #017: `_is_closing` guards, `_RefWorker` -> `_populate_timeline_track_combos(should_refresh=False)`
  (no double refresh), `_TrackWorker` stored & retired via `_retire_background_worker`,
  `closeEvent()` signal disconnect + `_ref_worker` before `_timeline_worker` + full QThread join + Settings stop
- HF-03: 360p Proxy (`ReplaceExistingFilesInPlace` removed from `render_settings` in Native & Bridge,
  pre-existing target proxy file removed from Python before render, S5 guards + Decision 6A preserved)
- HF-01: Mac App Store Resolve support (no artificial non-MAS dir creation, deploy without deletion
  in MAS containers, `Global.BadWordsBridge.MailboxDir` discovery, MAS exchange temp routing)
"""

import base64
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
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QThread, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

_APP = QApplication.instance() or QApplication([])


def _lua_extract_request_id_and_body(lua_text: str):
    m_id = re.search(r'id\s*=\s*"([^"]+)"', lua_text)
    m_body = re.search(r'body\s*=\s*\[(=*)\[(.*?)\]\1\]', lua_text, re.DOTALL)
    if not m_id or not m_body:
        return None, None
    return m_id.group(1), json.loads(m_body.group(2))


class TestH1ResolveBridgeProxyMas(unittest.TestCase):
    def test_1_lua_bridge_nil_saveprefs_ack_order_and_macos_fallback(self):
        lua_path = ROOT / "setupfiles" / "BadWords Bridge.lua"
        lua_src = lua_path.read_text(encoding="utf-8")

        # fu:SavePrefs() returns nil in DaVinci Resolve -> must accept nil (`saved ~= false`)
        self.assertNotIn("if ok and saved then", lua_src)
        self.assertNotIn("if ok_s and saved_s then", lua_src)
        self.assertIn("if ok and saved ~= false then return true end", lua_src)
        self.assertIn("if ok_s and saved_s ~= false then break end", lua_src)

        # macOS fallback_request_file must use Library/Application Support, not .local/share
        self.assertIn('elseif platform == "OSX" then', lua_src)
        self.assertIn("/Library/Application Support/BadWords/bridge/request.lua", lua_src)

        # Startup SavePrefs publishes Global.BadWordsBridge.MailboxDir
        self.assertIn('fu:SetPrefs("Global.BadWordsBridge.MailboxDir", mailbox_dir)', lua_src)

        # bridge_ack(req.id[, req_dir]) must be sent BEFORE os.remove(active_req_file)
        m_ack_order = re.search(
            r'last_request_id = req\.id.*?bridge_ack\(req\.id(?:\s*,\s*req_dir)?\).*?os\.remove\(active_req_file\)',
            lua_src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_ack_order, "bridge_ack(req.id) must precede os.remove(active_req_file)")

        # If Lua CLI is installed locally, simulate fu:SavePrefs() returning nil directly in Lua
        lua_bin = shutil.which("lua") or shutil.which("luajit")
        if lua_bin:
            harness = r'''
            local save_calls = 0
            local prefs = {}
            local fu = {
                SetPrefs = function(_, k, v) prefs[k] = v end,
                SavePrefs = function(_) save_calls = save_calls + 1; return nil end,
            }
            local bmd = { wait = function(_) end }
            local function bridge_ack(id)
                for _ = 1, 3 do
                    local ok, saved = pcall(function()
                        fu:SetPrefs("Global.BadWordsBridge.Ack", id)
                        return fu:SavePrefs()
                    end)
                    if ok and saved ~= false then return true end
                    bmd.wait(0.03)
                end
                return false
            end
            local ok = bridge_ack("12345")
            assert(ok == true, "bridge_ack must return true when SavePrefs returns nil")
            assert(save_calls == 1, "SavePrefs must run exactly ONCE on nil return, got " .. tostring(save_calls))
            assert(prefs["Global.BadWordsBridge.Ack"] == "12345")
            '''
            res = subprocess.run(
                [lua_bin, "-e", harness],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            self.assertEqual(res.returncode, 0, f"Lua nil SavePrefs simulation failed: {res.stderr}")

    def test_2_bridge_client_accepts_original_req_id_cancel_event_and_prefs_refresh(self):
        from api.resolve_bridge import ResolveBridgeClient

        # 2a. Accepts response for ORIGINAL req_id even after single clean retry wrote a second req_id
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            install_dir = td_path / "app"
            mailbox = install_dir / "bridge"
            mailbox.mkdir(parents=True)
            (mailbox / "bridge_status.json").write_text('{"status":"online"}', encoding="utf-8")

            prefs_a = td_path / "ProfileA" / "Fusion.prefs"
            prefs_b = td_path / "ProfileB" / "Fusion.prefs"
            prefs_a.parent.mkdir(parents=True)
            prefs_b.parent.mkdir(parents=True)
            prefs_a.write_text('{ Global = { BadWordsBridge = { Status = "Online" } } }\n', encoding="utf-8")

            client = ResolveBridgeClient(install_dir=install_dir)
            client.mailbox_dir = mailbox
            client.request_file = mailbox / "request.lua"
            client.request_tmp = mailbox / "request.tmp"

            active_prefs = [prefs_a]
            client.find_fusion_prefs_path = lambda home_dir=None: active_prefs[0]

            seen_ids = []
            stop_flag = threading.Event()

            def slow_lua_switches_profile():
                while not stop_flag.is_set():
                    if client.request_file.is_file():
                        txt = client.request_file.read_text(encoding="utf-8")
                        rid, _ = _lua_extract_request_id_and_body(txt)
                        if rid and rid not in seen_ids:
                            seen_ids.append(rid)
                            client.request_file.unlink()
                            if len(seen_ids) == 2:
                                # Simulate profile switch / original req_id finishing after retry!
                                prefs_a.unlink(missing_ok=True)
                                active_prefs[0] = prefs_b
                                orig_id = seen_ids[0]
                                payload = base64.b64encode(
                                    json.dumps({"ok": True, "project": "FromOrigId"}).encode("utf-8")
                                ).decode("ascii")
                                prefs_b.write_text(
                                    "{\n  Global = {\n    BadWordsBridge = {\n"
                                    f'      Ack = "{orig_id}",\n'
                                    f'      Response = "{orig_id}:{payload}",\n'
                                    "    },\n  },\n}\n",
                                    encoding="utf-8",
                                )
                                return
                    time.sleep(0.015)

            t = threading.Thread(target=slow_lua_switches_profile, daemon=True)
            t.start()
            try:
                resp = client.call("GetTimelineInfo", timeout_secs=1.8)
            finally:
                stop_flag.set()
                t.join(timeout=2.0)

            self.assertEqual(len(seen_ids), 2)
            self.assertTrue(resp.get("ok"))
            self.assertEqual(resp.get("project"), "FromOrigId")

            # 2b. cancel_event aborts call() immediately without waiting out timeout
            cancel_ev = threading.Event()
            threading.Timer(0.08, cancel_ev.set).start()
            t0 = time.monotonic()
            with self.assertRaises(RuntimeError):
                client.call("GetTimelineInfo", timeout_secs=10.0, cancel_event=cancel_ev)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.8, f"cancel_event should abort immediately, took {elapsed:.2f}s")

            # 2c. welcome_view uses _refreshing_connection (never stale _is_refreshing_resolve)
            welcome_src = (SRC / "gui" / "views" / "welcome_view.py").read_text(encoding="utf-8")
            self.assertNotIn("_is_refreshing_resolve", welcome_src)
            self.assertIn("_refreshing_connection", welcome_src)

    def test_3_crash_017_no_double_refresh_track_worker_retained_and_safe_close(self):
        from gui.main_window import BadWordsGUI

        rh = MagicMock()
        rh.backend = "bridge"
        rh._initial_connect_done = True
        rh.is_connected.return_value = True
        rh.bridge_client = MagicMock()

        def fake_refresh(silent=True):
            rh.bridge_timelines = ["TL1", "TL2"]
            rh.bridge_timeline_name = "TL1"

        rh.refresh_context.side_effect = fake_refresh
        rh.get_audio_tracks.return_value = ["Audio 1"]

        os_doc = MagicMock()
        os_doc.get_resolve_installation_info.return_value = {"installed": True}
        os_doc.get_autosave_dir.return_value = tempfile.gettempdir()
        engine = MagicMock()
        engine.resolve_handler = rh
        engine.os_doc = os_doc

        win = BadWordsGUI.__new__(BadWordsGUI)
        win._is_closing = False
        win._refreshing_connection = False
        win._ref_worker = None
        win._timeline_worker = None
        win._track_worker = None
        win._startup_skip_resolve_refresh = False
        win._retiring_workers = []
        win.engine = engine
        win.current_source_type = "resolve"
        win.btn_ref_source_0 = MagicMock()
        win.btn_ref_source_1 = MagicMock()
        win.btn_ref_tl0 = MagicMock()
        win.btn_ref_tl1 = MagicMock()
        win.header_source_0 = MagicMock()
        win.header_source_1 = MagicMock()
        win.badge_resolve_0 = MagicMock()
        win.badge_resolve_1 = MagicMock()
        win.source_area_0 = MagicMock()
        win.source_area_1 = MagicMock()
        win.combo_tl_0 = MagicMock()
        win.combo_tl_1 = MagicMock()
        win.combo_tr_0 = MagicMock()
        win.combo_tr_1 = MagicMock()
        win.txt = lambda k: k

        # 3a. _refresh_davinci_connection -> _RefWorker._on_done -> _populate_timeline_track_combos(should_refresh=False)
        #     must call rh.refresh_context ONCE total, never twice!
        win._refresh_davinci_connection()
        self.assertIsNotNone(win._ref_worker)
        win._ref_worker.wait(5000)
        _APP.processEvents()
        if win._timeline_worker is not None:
            win._timeline_worker.wait(5000)
            _APP.processEvents()

        self.assertEqual(rh.refresh_context.call_count, 1, "_RefWorker + _TimelineWorker must NOT double-refresh")
        rh.get_all_timelines.assert_not_called()

        # 3b. _on_timeline_selected stores _track_worker on self and retires previous safely
        rh._tracks_cache = {}
        gate = threading.Event()

        def slow_tracks(name):
            gate.wait(0.25)
            return [f"{name} A1"]

        rh.get_audio_tracks.side_effect = slow_tracks
        win._on_timeline_selected("TL1", win.combo_tr_0)
        first_tw = win._track_worker
        self.assertIsNotNone(first_tw)
        win._on_timeline_selected("TL2", win.combo_tr_0)
        second_tw = win._track_worker
        self.assertIsNot(first_tw, second_tw)
        self.assertIn(first_tw, win._retiring_workers)
        gate.set()
        second_tw.wait(5000)
        first_tw.wait(5000)
        _APP.processEvents()

        # 3c. closeEvent cancels Bridge, joins _ref_worker before _timeline_worker + _track_worker + _analyze/_sbs/_import,
        #     and stops _settings_dialog background tasks
        class _DummySleepWorker(QThread):
            done = Signal(str, list)
            data_ready = Signal(list, str, dict)

            def __init__(self):
                super().__init__()
                self.ev = threading.Event()

            def cancel(self):
                self.ev.set()

            def run(self):
                self.ev.wait(1.0)

        join_order = []

        class _TrackedRef(_DummySleepWorker):
            def wait(self, msecs=-1):
                join_order.append("_ref_worker")
                return super().wait(msecs)

        class _TrackedTl(_DummySleepWorker):
            def wait(self, msecs=-1):
                join_order.append("_timeline_worker")
                return super().wait(msecs)

        win._ref_worker = _TrackedRef()
        win._timeline_worker = _TrackedTl()
        win._track_worker = _DummySleepWorker()
        win._analyze_thread = _DummySleepWorker()
        win._sbs_thread = _DummySleepWorker()
        win._import_worker = _DummySleepWorker()
        for w in (win._ref_worker, win._timeline_worker, win._track_worker, win._analyze_thread, win._sbs_thread, win._import_worker):
            w.start()

        settings_dlg = MagicMock()
        settings_dlg.isVisible.return_value = False
        win._settings_dialog = settings_dlg
        win.closeEvent_callback = None

        fake_ev = MagicMock()
        with patch("gui.main_window.CustomMsgBox") as mock_msg:
            mock_msg.return_value.exec.return_value = QDialog.Accepted
            win.closeEvent(fake_ev)

        fake_ev.accept.assert_called_once()
        self.assertTrue(win._is_closing)
        rh.bridge_client.request_cancel.assert_called_once()
        settings_dlg._stop_background_tasks.assert_called_once()
        self.assertEqual(join_order, ["_ref_worker", "_timeline_worker"])
        for attr in ("_ref_worker", "_timeline_worker", "_track_worker", "_analyze_thread", "_sbs_thread", "_import_worker"):
            self.assertIsNone(getattr(win, attr))

        # Guards prevent starting new workers while _is_closing is True
        win._refresh_davinci_connection()
        win._populate_timeline_track_combos()
        win._on_timeline_selected("TL1", win.combo_tr_0)
        self.assertIsNone(win._ref_worker)
        self.assertIsNone(win._timeline_worker)
        self.assertIsNone(win._track_worker)

    def test_4_proxy_360p_omits_replace_existing_and_cleans_stale_file(self):
        from api.resolve_handler import ResolveHandler
        from handlers.analysis_worker import ResolveTimelineProxyWorker

        # 4a. Static check: ReplaceExistingFilesInPlace must NOT appear in resolve_handler or Bridge.lua
        rh_src = (SRC / "api" / "resolve_handler.py").read_text(encoding="utf-8")
        lua_src = (ROOT / "setupfiles" / "BadWords Bridge.lua").read_text(encoding="utf-8")
        self.assertNotIn("ReplaceExistingFilesInPlace", rh_src)
        self.assertNotIn("ReplaceExistingFilesInPlace", lua_src)

        # 4b. Native SetRenderSettings mock rejects ReplaceExistingFilesInPlace if ever sent;
        #     ResolveTimelineProxyWorker deletes stale target file beforehand and succeeds
        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "native"
        rh.resolve = MagicMock()
        rh.timeline = MagicMock()
        rh.timeline.GetName.return_value = "TL1"
        rh._resolve_target_timeline = MagicMock(return_value=rh.timeline)

        proj = MagicMock()
        proj.GetRenderPresetList.return_value = ["Audio Only", "H.264 Master"]
        proj.GetRenderFormats.return_value = {"MP4": "mp4"}
        proj.GetRenderCodecs.return_value = {"H.264": "H264"}
        proj.SetCurrentRenderFormatAndCodec.return_value = True
        proj.GetCurrentRenderFormatAndCodec.return_value = {"format": "mp4", "codec": "H264"}
        proj.AddRenderJob.return_value = "job-h1"
        proj.IsRenderingInProgress.return_value = False
        proj.GetRenderJobStatus.return_value = {"JobStatus": "Complete", "CompletionPercentage": 100}

        with tempfile.TemporaryDirectory() as td:
            stale_mp4 = os.path.join(td, "uid_h1.mp4")
            with open(stale_mp4, "wb") as f:
                f.write(b"OLD_STALE_DATA")

            def strict_set_settings(d):
                if "ReplaceExistingFilesInPlace" in d:
                    return False
                return True

            def fake_start(*_args):
                with open(stale_mp4, "wb") as f:
                    f.write(b"FRESH_360P_PROXY")
                return True

            proj.SetRenderSettings.side_effect = strict_set_settings
            proj.StartRendering.side_effect = fake_start
            rh.project = proj

            eng = MagicMock()
            eng.resolve_handler = rh
            eng.current_analysis_audio_path = None
            eng.last_audio_path = None

            worker = ResolveTimelineProxyWorker(eng, "TL1", td, "uid_h1")
            ready_paths = []
            worker.proxy_ready.connect(ready_paths.append)
            worker.run()

            self.assertEqual(ready_paths, [stale_mp4])
            self.assertEqual(Path(stale_mp4).read_bytes(), b"FRESH_360P_PROXY")
            proj.DeleteAllRenderJobs.assert_not_called()
            proj.DeleteRenderJob.assert_called_with("job-h1")

    def test_5_mac_app_store_resolve_scripts_mailbox_and_exchange_temp(self):
        from api.resolve_bridge import ResolveBridgeClient
        from osdoc import OSDoctor, get_resolve_exchange_temp_dir

        with tempfile.TemporaryDirectory() as td:
            fake_home = os.path.join(td, "home")
            mas_container = os.path.join(
                fake_home, "Library", "Containers", "com.blackmagic-design.DaVinciResolveLite"
            )
            mas_resolve = os.path.join(
                mas_container, "Data", "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve"
            )
            mas_profile = os.path.join(mas_resolve, "Fusion", "Profiles", "Default")
            mas_util = os.path.join(mas_resolve, "Fusion", "Scripts", "Utility")
            os.makedirs(mas_profile, exist_ok=True)

            install_dir = os.path.join(td, "BadWords")
            os.makedirs(install_dir, exist_ok=True)

            doc = OSDoctor.__new__(OSDoctor)
            doc.is_dev = False
            doc.is_mac = True
            doc.is_win = False
            doc.is_linux = False
            doc.home_dir = fake_home
            doc.install_dir = install_dir
            doc.app_data_dir = install_dir
            doc.temp_dir = os.path.join(install_dir, "temp")
            doc.resources_dir = ""

            # 5a. MAS-only Mac: must NOT include or create artificial non-MAS ~/Library/Application Support/Blackmagic Design/...
            std_non_mas = os.path.join(
                fake_home, "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve"
            )
            with patch("os.path.isdir", side_effect=lambda p: os.path.exists(p) and not str(p).startswith("/Library/Application Support/Blackmagic Design")):
                util_dirs = doc.get_resolve_script_utility_dirs()
            self.assertEqual(util_dirs, [mas_util])
            self.assertFalse(os.path.exists(std_non_mas))

            # 5b. sync_resolve_scripts deploys BOTH BadWords Bridge.lua and BadWords.py into MAS container
            #     (even if edition == "Studio" inside MAS container) and never creates artificial non-MAS dir
            doc.get_resolve_installation_info = lambda: {
                "installed": True,
                "edition": "Studio",
                "version": "21.1.0",
                "is_21_1_or_newer": True,
                "is_mas": True,
            }
            doc.get_resolve_script_utility_dirs = lambda: [mas_util]
            doc._find_setupfile = lambda fn: str(ROOT / "setupfiles" / fn)
            doc.sync_resolve_scripts()

            self.assertTrue(os.path.isfile(os.path.join(mas_util, "BadWords Bridge.lua")))
            self.assertTrue(os.path.isfile(os.path.join(mas_util, "BadWords.py")))
            self.assertTrue(os.path.isdir(os.path.join(mas_util, "bridge")))
            self.assertFalse(os.path.exists(std_non_mas))

            # 5c. Published Global.BadWordsBridge.MailboxDir in MAS Fusion.prefs is picked over install_dir/bridge
            mas_bridge_dir = os.path.join(mas_util, "bridge")
            prefs_file = Path(mas_profile) / "Fusion.prefs"
            prefs_file.write_text(
                "{\n  Global = {\n    BadWordsBridge = {\n"
                '      Status = "Online",\n'
                f'      MailboxDir = "{mas_bridge_dir}",\n'
                "    },\n  },\n}\n",
                encoding="utf-8",
            )
            with patch.object(sys, "platform", "darwin"), patch("pathlib.Path.home", return_value=Path(fake_home)):
                client = ResolveBridgeClient(install_dir=install_dir)
                self.assertEqual(os.path.abspath(str(client.mailbox_dir)), os.path.abspath(mas_bridge_dir))
                self.assertTrue(client.is_mas_bridge_active())

                fake_rh = MagicMock()
                fake_rh.bridge_client = client
                exch_temp = get_resolve_exchange_temp_dir(doc, fake_rh)
                expected_mas_temp = os.path.join(
                    mas_container, "Data", "Library", "Application Support", "BadWords", "temp"
                )
                self.assertEqual(os.path.abspath(exch_temp), os.path.abspath(expected_mas_temp))
                self.assertTrue(os.path.isdir(exch_temp))

    def test_6_is_process_running_detects_linux_gui_thread_and_ignores_systemd_resolve(self):
        from osdoc import OSDoctor

        doc = OSDoctor.__new__(OSDoctor)
        doc.is_win = False

        fake_systemd = MagicMock()
        fake_systemd.info = {"name": "systemd-resolve", "exe": "/usr/lib/systemd/systemd-resolved", "cmdline": ["/usr/lib/systemd/systemd-resolved"]}
        fake_resolve = MagicMock()
        fake_resolve.info = {"name": "GUI Thread", "exe": "/opt/resolve/bin/resolve", "cmdline": ["/opt/resolve/bin/resolve"]}

        with patch("psutil.process_iter", return_value=[fake_systemd]):
            self.assertFalse(doc.is_process_running(["Resolve", "resolve", "fuscript"]))

        with patch("psutil.process_iter", return_value=[fake_systemd, fake_resolve]):
            self.assertTrue(doc.is_process_running(["Resolve", "resolve", "fuscript"]))

    def test_7_macos_tcc_guard_no_containers_touch_when_standard_and_single_script_dir(self):
        from config.runtime_data import get_macos_app_store_resolve_dirs
        from osdoc import OSDoctor

        with tempfile.TemporaryDirectory() as td:
            fake_home = os.path.join(td, "home")
            std_resolve = os.path.join(
                fake_home, "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve"
            )
            os.makedirs(std_resolve, exist_ok=True)
            # Even if an old MAS container directory exists on disk, Standard-only must NOT touch Containers
            old_mas = os.path.join(fake_home, "Library", "Containers", "com.blackmagic-design.DaVinciResolveLite")
            os.makedirs(old_mas, exist_ok=True)

            self.assertEqual(get_macos_app_store_resolve_dirs(home_dir=fake_home), [])

            doc = OSDoctor.__new__(OSDoctor)
            doc.is_dev = False
            doc.is_mac = True
            doc.is_win = False
            doc.is_linux = False
            doc.home_dir = fake_home
            doc.install_dir = os.path.join(td, "BadWords")
            doc.resources_dir = ""

            util_dirs = doc.get_resolve_script_utility_dirs()
            expected_std_util = os.path.join(std_resolve, "Fusion", "Scripts", "Utility")
            self.assertEqual(util_dirs, [expected_std_util])

    def test_8_render_audio_split_merge_and_proxy_split_setrendersettings_fallback(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "native"
        rh.resolve = MagicMock()
        rh.timeline = MagicMock()
        rh.timeline.GetName.return_value = "TL1"
        rh._resolve_target_timeline = MagicMock(return_value=rh.timeline)
        rh.os_doc = None

        # 8a. _resolve_rendered_audio_output returns None when 0 files exist (never lies with missing path)
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(rh._resolve_rendered_audio_output(td, "missing_uid", os.path.join(td, "missing_uid.wav")))

            # Single split file fallback returns the real file
            split_single = os.path.join(td, "one_uid_A01.wav")
            Path(split_single).write_bytes(b"RIFF1234WAVE")
            self.assertEqual(rh._resolve_rendered_audio_output(td, "one_uid", os.path.join(td, "one_uid.wav")), split_single)

        # 8b. Proxy succeeds when combined SetRenderSettings dict returns False, falling back to individual keys
        proj = MagicMock()
        proj.GetRenderPresetList.return_value = ["Custom Export", "Audio Only"]
        proj.GetRenderFormats.return_value = {"QuickTime": "mov"}
        proj.GetRenderCodecs.return_value = {"DNxHR LB": "DNxHRLB"}
        proj.SetCurrentRenderFormatAndCodec.return_value = True
        proj.GetCurrentRenderFormatAndCodec.return_value = {"format": "mov", "codec": "DNxHRLB"}
        proj.AddRenderJob.return_value = "job-split"
        proj.IsRenderingInProgress.return_value = False
        proj.GetRenderJobStatus.return_value = {"JobStatus": "Complete"}

        def picky_set_settings(d):
            # Simulate Resolve returning False on multi-key dict, True on small individual dicts
            if len(d) >= 4:
                return False
            return True

        with tempfile.TemporaryDirectory() as td:
            out_mov = os.path.join(td, "uid_split.mov")
            proj.SetRenderSettings.side_effect = picky_set_settings
            proj.StartRendering.side_effect = lambda *_a: (Path(out_mov).write_bytes(b"MOVDATA"), True)[1]
            rh.project = proj

            got = rh.render_timeline_video_proxy("TL1", td, "uid_split")
            self.assertEqual(got, out_mov)


if __name__ == "__main__":
    unittest.main()
