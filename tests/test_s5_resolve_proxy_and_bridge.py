#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Stabilization Session S5:
- DaVinci Resolve 360p Proxy rendering (real video preset from GetRenderPresetList,
  SetCurrentRenderMode(1) + ExportVideo=True before codec, GetCurrentRenderFormatAndCodec
  audio rejection, SetRenderSettings result checking, Native Studio runtime codec retry,
  and Decision 6A DeleteRenderJob(job_id) instead of DeleteAllRenderJobs)
- Lua Bridge stability on macOS & Windows (#008, #009, #013)
- export_source_drt Bridge & Free 21.1+ safety (#013)
- File Mode isolation in _on_export_project
- SettingsDialog get_resolve_installation_info fix
- TrackOptionsDrawer Free 21.1+ linking unlock
"""

import base64
import json
import os
import re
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

from PySide6.QtWidgets import QApplication  # noqa: E402

_APP = QApplication.instance() or QApplication([])


def _lua_extract_request_id_and_body(lua_text: str):
    m_id = re.search(r'id\s*=\s*"([^"]+)"', lua_text)
    m_body = re.search(r'body\s*=\s*\[(=*)\[(.*?)\]\1\]', lua_text, re.DOTALL)
    if not m_id or not m_body:
        return None, None
    return m_id.group(1), json.loads(m_body.group(2))


def _lua_escape_non_ascii(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if o >= 128:
            for b in ch.encode("utf-8"):
                out.append(f"\\u{0xE000 + b:04x}")
        else:
            out.append(ch)
    return "".join(out)


class TestS5ResolveProxyAndBridge(unittest.TestCase):
    def test_1_proxy_preset_selection_render_order_and_audio_rejection(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "native"
        rh.resolve = MagicMock()
        rh.timeline = MagicMock()
        rh.timeline.GetName.return_value = "TL1"
        rh._resolve_target_timeline = MagicMock(return_value=rh.timeline)

        call_log = []
        proj = MagicMock()
        proj.GetRenderPresetList.return_value = [
            "Audio Only",
            "Final Cut Pro XML",
            "AAF",
            "ProRes 422",
            "Custom Export",
        ]

        def fake_load_preset(name):
            call_log.append(("LoadRenderPreset", name))
            return True

        def fake_set_mode(mode):
            call_log.append(("SetCurrentRenderMode", mode))
            return True

        def fake_set_settings(d):
            call_log.append(("SetRenderSettings", dict(d)))
            # Reject scaled 640x360 on first attempt to verify fallback to unscaled
            if d.get("FormatWidth") == 640:
                return False
            return True

        active_fc = {"format": "wav", "codec": "lpcm"}

        def fake_set_fc(fmt, cid):
            call_log.append(("SetCurrentRenderFormatAndCodec", fmt, cid))
            if cid == "BAD_AUDIO":
                active_fc["format"] = "wav"
                active_fc["codec"] = "lpcm"
            else:
                active_fc["format"] = fmt
                active_fc["codec"] = cid
            return True

        proj.LoadRenderPreset.side_effect = fake_load_preset
        proj.SetCurrentRenderMode.side_effect = fake_set_mode
        proj.SetRenderSettings.side_effect = fake_set_settings
        proj.GetRenderFormats.return_value = {"MP4": "mp4", "Audio": "wav"}
        proj.GetRenderCodecs.side_effect = lambda fmt: (
            {"H.264 BadAudio": "BAD_AUDIO", "H.264 Good": "H264"}
            if fmt in ("mp4", "MP4")
            else {"Linear PCM": "lpcm"}
        )
        proj.SetCurrentRenderFormatAndCodec.side_effect = fake_set_fc
        proj.GetCurrentRenderFormatAndCodec.side_effect = lambda: dict(active_fc)
        proj.AddRenderJob.return_value = "job-proxy-1"
        proj.StartRendering.return_value = True
        proj.IsRenderingInProgress.return_value = False
        proj.GetRenderJobStatus.return_value = {"JobStatus": "Complete", "CompletionPercentage": 100}
        rh.project = proj

        with tempfile.TemporaryDirectory() as td:
            out_mp4 = os.path.join(td, "uid_s5.mp4")
            with open(out_mp4, "wb") as f:
                f.write(b"\x00" * 1024)

            res = rh.render_timeline_video_proxy("TL1", td, "uid_s5")
            self.assertEqual(res, out_mp4)

        # Must pick "Custom Export" (never "Custom" or "Audio Only")
        proj.LoadRenderPreset.assert_called_once_with("Custom Export")
        # Decision 6A: DeleteAllRenderJobs must NEVER be called
        proj.DeleteAllRenderJobs.assert_not_called()
        proj.DeleteRenderJob.assert_called_with("job-proxy-1")

        # Verify ordering: LoadRenderPreset -> SetCurrentRenderMode(1) -> SetRenderSettings(ExportVideo=True, ExportAudio=False) -> SetCurrentRenderFormatAndCodec
        idx_preset = next(i for i, e in enumerate(call_log) if e[0] == "LoadRenderPreset")
        idx_mode = next(i for i, e in enumerate(call_log) if e[0] == "SetCurrentRenderMode" and e[1] == 1)
        idx_rs_init = next(
            i for i, e in enumerate(call_log)
            if e[0] == "SetRenderSettings" and e[1].get("ExportVideo") is True and e[1].get("ExportAudio") is False
        )
        idx_fc = next(i for i, e in enumerate(call_log) if e[0] == "SetCurrentRenderFormatAndCodec")
        self.assertLess(idx_preset, idx_mode)
        self.assertLess(idx_mode, idx_rs_init)
        self.assertLess(idx_rs_init, idx_fc)

        # First candidate returned wav/lpcm from GetCurrentRenderFormatAndCodec and was rejected without AddRenderJob
        # Only the valid H264 unscaled job should have been added
        self.assertEqual(proj.AddRenderJob.call_count, 1)
        self.assertEqual(active_fc["codec"], "H264")

    def test_2_native_studio_codec_runtime_retry_parity_and_render_audio_6a(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "native"
        rh.resolve = MagicMock()
        rh.timeline = MagicMock()
        rh.timeline.GetName.return_value = "TL1"
        rh.timeline.GetStartFrame.return_value = 0
        rh.timeline.GetEndFrame.return_value = 240
        rh._resolve_target_timeline = MagicMock(return_value=rh.timeline)

        proj = MagicMock()
        proj.GetRenderPresetList.return_value = ["YouTube 1080p", "Audio Only"]
        proj.GetRenderFormats.return_value = {"MP4": "mp4", "QuickTime": "mov"}
        proj.GetRenderCodecs.side_effect = lambda fmt: (
            {"H.264": "H264"} if fmt in ("mp4", "MP4") else {"DNxHR LB": "DNxHR_LB"}
        )

        chosen = []
        job_seq = ["job-fail-1", "job-ok-2"]

        def fake_set_fc(fmt, cid):
            chosen.append((fmt, cid))
            return True

        proj.SetCurrentRenderFormatAndCodec.side_effect = fake_set_fc
        proj.GetCurrentRenderFormatAndCodec.side_effect = lambda: (
            {"format": chosen[-1][0], "codec": chosen[-1][1]} if chosen else {}
        )
        proj.SetRenderSettings.return_value = True
        proj.AddRenderJob.side_effect = lambda: job_seq.pop(0)
        proj.StartRendering.return_value = True
        proj.IsRenderingInProgress.return_value = False
        # First started job fails at runtime (e.g. H264 failure), second codec succeeds
        proj.GetRenderJobStatus.side_effect = lambda jid: (
            {"JobStatus": "Failed"} if jid == "job-fail-1" else {"JobStatus": "Complete"}
        )
        rh.project = proj

        with tempfile.TemporaryDirectory() as td:
            # Put only .mov output so mp4 attempt 1 fails with Failed, and mov DNxHR_LB succeeds
            out_mov = os.path.join(td, "uid_retry.mov")
            with open(out_mov, "wb") as f:
                f.write(b"\x00" * 512)

            got = rh.render_timeline_video_proxy("TL1", td, "uid_retry")
            self.assertEqual(got, out_mov)
            proj.DeleteAllRenderJobs.assert_not_called()
            deleted_ids = [c.args[0] for c in proj.DeleteRenderJob.call_args_list]
            self.assertIn("job-fail-1", deleted_ids)
            self.assertIn("job-ok-2", deleted_ids)

            # Verify render_audio also obeys Decision 6A (never calls DeleteAllRenderJobs)
            proj.reset_mock()
            proj.AddRenderJob.side_effect = None
            proj.AddRenderJob.return_value = "job-aud-1"
            proj.GetRenderJobStatus.side_effect = None
            proj.GetRenderJobStatus.return_value = {"JobStatus": "Complete"}
            rh.render_audio("aud_uid", td, timeline_name="TL1")
            proj.DeleteAllRenderJobs.assert_not_called()
            proj.DeleteRenderJob.assert_called_with("job-aud-1")

    def test_3_lua_bridge_hardening_static_contracts(self):
        lua_path = ROOT / "setupfiles" / "BadWords Bridge.lua"
        lua_src = lua_path.read_text(encoding="utf-8")

        self.assertNotIn("DeleteAllRenderJobs", lua_src)
        self.assertNotIn('LoadRenderPreset("Custom")', lua_src)
        self.assertIn("GetRenderPresetList", lua_src)
        self.assertIn("ExportVideo = true", lua_src)
        self.assertIn("GetCurrentRenderFormatAndCodec", lua_src)
        self.assertIn("DeleteRenderJob(job_id)", lua_src)
        self.assertIn("math.randomseed", lua_src)
        self.assertIn("return fu:SavePrefs()", lua_src)
        self.assertIn("if ok and saved ~= false then return true end", lua_src)
        self.assertIn("bmd.wait(0.02)", lua_src)
        # Ensure request.lua removal only happens inside the valid-table branch
        m = re.search(
            r'for attempt = 1, 3 do.*?end\s+(?:if was_consumed then\s+bmd\.wait\([^)]+\)\s+else)?if ok and type\(req\) == "table" and type\(req\.id\) == "string" then\s+.*?os\.remove\(active_req_file\)',
            lua_src,
            re.DOTALL,
        )
        self.assertIsNotNone(m, "request.lua must only be removed after successful loadfile()+pcall() table read")

    def test_4_resolve_bridge_prefs_scoping_roundtrip_and_single_retry(self):
        from api.resolve_bridge import ResolveBridgeClient

        # 4a. _extract_pref_value must only read inside BadWordsBridge = { ... }
        prefs_sample = """
        {
            Global = {
                OtherPlugin = {
                    Ack = "WRONG_ACK",
                    Response = "WRONG_RESP",
                },
                BadWordsBridge = {
                    Ack = "111",
                    Nested = { Note = "braces { } inside string" },
                    Response = "111:e30=",
                },
                UnrelatedAfter = {
                    Ack = "WRONG_AFTER",
                    Response = "WRONG_AFTER_RESP",
                },
            },
        }
        """
        self.assertEqual(ResolveBridgeClient._extract_pref_value(prefs_sample, "Ack"), "111")
        self.assertEqual(ResolveBridgeClient._extract_pref_value(prefs_sample, "Response"), "111:e30=")

        prefs_no_bridge = """
        {
            Global = {
                OtherPlugin = { Ack = "999", Response = "999:e30=" },
            },
        }
        """
        self.assertIsNone(ResolveBridgeClient._extract_pref_value(prefs_no_bridge, "Ack"))
        self.assertIsNone(ResolveBridgeClient._extract_pref_value(prefs_no_bridge, "Response"))

        # 4b. Real file-based roundtrip: request.lua <-> Fusion.prefs with UTF-8 Polish text + single clean retry
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            install_dir = td_path / "app"
            mailbox = install_dir / "bridge"
            mailbox.mkdir(parents=True)
            (mailbox / "bridge_status.json").write_text('{"status":"online"}', encoding="utf-8")

            prefs_file = td_path / "Fusion.prefs"
            prefs_file.write_text('{ Global = { BadWordsBridge = { Status = "Online" } } }\n', encoding="utf-8")

            client = ResolveBridgeClient(install_dir=install_dir)
            client.mailbox_dir = mailbox
            client.request_file = mailbox / "request.lua"
            client.request_tmp = mailbox / "request.tmp"
            client.find_fusion_prefs_path = lambda home_dir=None: prefs_file

            seen_ids = []
            stop_flag = threading.Event()

            def fake_lua_bridge_with_drop():
                # Attempt 1: simulate request.lua lost without Ack (e.g. transient SavePrefs/loadfile failure)
                # Attempt 2: read retry request.lua, write Ack + Response with Polish chars
                while not stop_flag.is_set():
                    if client.request_file.is_file():
                        txt = client.request_file.read_text(encoding="utf-8")
                        req_id, body = _lua_extract_request_id_and_body(txt)
                        if req_id and req_id not in seen_ids:
                            seen_ids.append(req_id)
                            client.request_file.unlink()
                            if len(seen_ids) == 1:
                                # Drop attempt 1 silently without Ack
                                continue
                            # Attempt 2: write Ack then Response
                            resp_payload = json.dumps({
                                "ok": True,
                                "project": "Projekt Zażółć",
                                "timelines": ["Oś 1"],
                                "func": body.get("func"),
                            }, ensure_ascii=False)
                            safe_resp = _lua_escape_non_ascii(resp_payload)
                            b64_resp = base64.b64encode(safe_resp.encode("ascii")).decode("ascii")
                            prefs_content = (
                                "{\n  Global = {\n    BadWordsBridge = {\n"
                                f'      Ack = "{req_id}",\n'
                                f'      Response = "{req_id}:{b64_resp}",\n'
                                "    },\n  },\n}\n"
                            )
                            prefs_file.write_text(prefs_content, encoding="utf-8")
                            return
                    time.sleep(0.015)

            t = threading.Thread(target=fake_lua_bridge_with_drop, daemon=True)
            t.start()
            try:
                resp = client.call("GetTimelineInfo", timeout_secs=3.0)
            finally:
                stop_flag.set()
                t.join(timeout=2.0)

            self.assertEqual(len(seen_ids), 2, "Should perform exactly one clean retry when request.lua disappears without Ack")
            self.assertTrue(resp.get("ok"))
            self.assertEqual(resp.get("project"), "Projekt Zażółć")
            self.assertEqual(resp.get("timelines"), ["Oś 1"])

            # 4c. Verify it retries only ONCE (does not loop infinitely if both attempts drop)
            seen_ids2 = []
            stop_flag2 = threading.Event()

            def fake_drop_all():
                while not stop_flag2.is_set():
                    if client.request_file.is_file():
                        txt = client.request_file.read_text(encoding="utf-8")
                        req_id, _ = _lua_extract_request_id_and_body(txt)
                        if req_id:
                            seen_ids2.append(req_id)
                            client.request_file.unlink()
                    time.sleep(0.01)

            t2 = threading.Thread(target=fake_drop_all, daemon=True)
            t2.start()
            try:
                with self.assertRaises(TimeoutError):
                    client.call("Ping", timeout_secs=0.45)
            finally:
                stop_flag2.set()
                t2.join(timeout=2.0)

            self.assertEqual(len(seen_ids2), 2, "Must retry at most once before raising TimeoutError")

    def test_5_timeline_worker_reuses_refresh_context_bridge_cache(self):
        from gui.main_window import BadWordsGUI

        rh = MagicMock()
        rh.backend = "bridge"
        rh._initial_connect_done = True
        rh.is_connected.return_value = True

        def fake_refresh(silent=True):
            rh.bridge_timelines = ["Timeline A", "Timeline B"]
            rh.bridge_timeline_name = "Timeline B"

        rh.refresh_context.side_effect = fake_refresh
        rh.get_audio_tracks.return_value = ["Audio 1"]

        os_doc = MagicMock()
        os_doc.get_resolve_installation_info.return_value = {"installed": True}
        engine = MagicMock()
        engine.resolve_handler = rh
        engine.os_doc = os_doc

        win = BadWordsGUI.__new__(BadWordsGUI)
        win.engine = engine
        win.current_source_type = "resolve"
        win._startup_skip_resolve_refresh = False
        win._timeline_worker = None
        win.btn_ref_tl0 = MagicMock()
        win.btn_ref_tl1 = MagicMock()
        win.combo_tl_0 = MagicMock()
        win.combo_tl_1 = MagicMock()
        win.combo_tr_0 = MagicMock()
        win.combo_tr_1 = MagicMock()
        win.txt = lambda k: k

        from PySide6.QtCore import QThread

        emitted = []
        orig_start = QThread.start

        def _start_and_connect(th, *a, **kw):
            if hasattr(th, "data_ready"):
                th.data_ready.connect(lambda tls, cur, tmap: emitted.append((tls, cur, tmap)))
            return orig_start(th, *a, **kw)

        with patch.object(QThread, "start", _start_and_connect):
            win._populate_timeline_track_combos()
        worker = win._timeline_worker
        worker.wait(5000)
        deadline = time.monotonic() + 0.2
        while not emitted and time.monotonic() < deadline:
            _APP.processEvents()
            if not emitted:
                time.sleep(0.005)
        _APP.processEvents()

        rh.refresh_context.assert_called_once()
        rh.get_all_timelines.assert_not_called()
        rh.get_current_timeline_name.assert_not_called()
        rh.get_audio_tracks.assert_called_once_with("Timeline B")
        self.assertEqual(emitted[0][0], ["Timeline A", "Timeline B"])
        self.assertEqual(emitted[0][1], "Timeline B")

    def test_6_export_source_drt_bridge_and_file_mode_export_isolation(self):
        from engine.audio_engine import AudioEngine
        from gui.main_window import BadWordsGUI

        with tempfile.TemporaryDirectory() as td:
            eng = AudioEngine.__new__(AudioEngine)
            eng.os_doc = MagicMock()
            eng.os_doc.get_temp_folder.return_value = td

            # 6a. Free 21.1+ in Bridge mode with project=None must return None without NoneType.GetTimelineCount
            rh_free = MagicMock()
            rh_free.backend = "bridge"
            rh_free.project = None
            rh_free.is_free_21_1_or_newer.return_value = True
            rh_free.is_connected.return_value = True
            eng.resolve_handler = rh_free
            self.assertIsNone(eng.export_source_drt("Timeline 1"))
            rh_free.export_timeline_drt.assert_not_called()

            # 6b. Studio / Free < 21.1 in Bridge mode with project=None uses export_timeline_drt safely
            rh_bridge_ok = MagicMock()
            rh_bridge_ok.backend = "bridge"
            rh_bridge_ok.project = None
            rh_bridge_ok.is_free_21_1_or_newer.return_value = False
            rh_bridge_ok.is_connected.return_value = True

            def fake_export_drt(tl_name, out_p):
                with open(out_p, "wb") as f:
                    f.write(b"DRT_DATA")
                return True, 0

            rh_bridge_ok.export_timeline_drt.side_effect = fake_export_drt
            eng.resolve_handler = rh_bridge_ok
            got_drt = eng.export_source_drt("Timeline 1")
            self.assertIsNotNone(got_drt)
            self.assertTrue(os.path.isfile(got_drt))

            # 6c. Native mode with project=None returns None cleanly
            rh_none_proj = MagicMock()
            rh_none_proj.backend = "native"
            rh_none_proj.project = None
            rh_none_proj.is_free_21_1_or_newer.return_value = False
            rh_none_proj.is_connected.return_value = True
            eng.resolve_handler = rh_none_proj
            self.assertIsNone(eng.export_source_drt("Timeline 1"))

            # 6d. _on_export_project in File Mode must NOT query Resolve even if Resolve is connected
            win = BadWordsGUI.__new__(BadWordsGUI)
            win.current_source_type = "file"
            win._extracted_drt_path = None
            win._extracted_xml_path = None
            win._media_inventory = []
            win._assembly_recipe = None
            win._transcription_source = {"source_type": "file", "timeline_name": "clip.mp4", "source_files": []}
            win.resolve_handler = MagicMock()
            win.resolve_handler.is_connected.return_value = True
            win.engine = MagicMock()
            win.engine.os_doc = MagicMock()
            win.engine.os_doc.saves_dir = td
            win.engine.os_doc.install_dir = td
            win._build_data_packet = lambda: {
                "transcription_source": {"source_type": "file", "timeline_name": "clip.mp4", "source_files": []},
                "words_data": [{"meta_audio_path": ""}],
            }
            win.txt = lambda k: k
            win._show_temporary_status = MagicMock()

            out_bws = os.path.join(td, "file_mode.bws")
            with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(out_bws, "BadWords Save (*.bws)")):
                win._on_export_project()

            win.engine.export_source_drt.assert_not_called()
            win.resolve_handler.compute_timeline_fingerprint.assert_not_called()
            win.resolve_handler.get_timeline_source_files.assert_not_called()
            win.resolve_handler.export_timeline_xml.assert_not_called()
            win.engine.save_bws.assert_called_once()

    def test_7_settings_dialog_install_info_and_track_drawer_free_21_1(self):
        from gui.components.track_options_drawer import TrackOptionsDrawer
        from gui.dialogs.settings_dialog import SettingsDialog

        # 7a. SettingsDialog uses os_doc.get_resolve_installation_info (no dead get_resolve_edition_info)
        sd_parts = [SRC / "gui" / "dialogs" / "settings_dialog.py"]
        tabs_dir = SRC / "gui" / "dialogs" / "settings_tabs"
        if tabs_dir.is_dir():
            sd_parts.extend(sorted(tabs_dir.glob("*.py")))
        src_settings = "\n".join(p.read_text(encoding="utf-8") for p in sd_parts)
        self.assertNotIn("os_doc.get_resolve_edition_info", src_settings)
        self.assertIn("os_doc.get_resolve_installation_info", src_settings)

        # Verify fallback DRT lock in SettingsDialog works via os_doc.get_resolve_installation_info when rh is None
        fake_os_doc = MagicMock()
        fake_os_doc.get_resolve_installation_info.return_value = {
            "installed": True,
            "edition": "Free",
            "version": "21.1.0",
            "is_21_1_or_newer": True,
        }
        fake_engine = MagicMock()
        fake_engine.resolve_handler = None
        fake_engine.os_doc = fake_os_doc
        import config
        prefs_s5 = dict(config.DEFAULT_SETTINGS)
        prefs_s5["gui_lang"] = "en"
        prefs_s5["force_xml_assembly"] = False
        fake_engine.load_preferences.return_value = prefs_s5

        from PySide6.QtCore import QThread

        dlg = SettingsDialog(fake_engine)
        try:
            dlg._ensure_page_built(dlg.TAB_DAVINCI)
            fake_os_doc.get_resolve_installation_info.assert_called()
            self.assertTrue(getattr(dlg.w_assembly_selector, "_is_drt_disabled", False))
            self.assertFalse(dlg.w_assembly_selector.btn_drt.isEnabled())
        finally:
            for th in dlg.findChildren(QThread):
                if th.isRunning():
                    th.wait(2000)
            dlg._compute_unsaved_diff = lambda: ({}, {})
            dlg.close()
            _APP.processEvents()

        # 7b. TrackOptionsDrawer must NOT block XML linking on Free 21.1+ even if config had "drt"
        rh = MagicMock()
        rh.is_free_21_1_or_newer.return_value = True
        rh.get_timeline_tracks.return_value = ([(1, "Audio 1")], [(1, "Video 1")])
        eng_drawer = MagicMock()
        eng_drawer.resolve_handler = rh
        eng_drawer.load_preferences.return_value = {
            "timeline_assembly_method": "drt",
            "force_xml_assembly": False,
            "link_av_clips": True,
            "link_all_cut_tracks": False,
        }
        from PySide6.QtWidgets import QWidget

        parent_gui = MagicMock()
        parent_gui.txt = lambda k: k
        parent_gui._create_info_icon = lambda _k: QWidget()
        parent_gui._transcription_source = {"source_type": "resolve", "timeline_name": "TL1"}
        parent_gui.current_source_type = "resolve"

        drawer = TrackOptionsDrawer(parent_gui, eng_drawer)
        try:
            self.assertFalse(drawer.tgl_link_av._blocked)
            self.assertFalse(drawer.tgl_link_all._blocked)
        finally:
            drawer.deleteLater()


if __name__ == "__main__":
    unittest.main()
