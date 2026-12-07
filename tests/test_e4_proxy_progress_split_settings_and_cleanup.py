#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

import glob
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)


class TestStageE4ProxyProgressSplitSettingsAndCleanup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gui.dialogs.update_dialog import UpdateCheckThread
        UpdateCheckThread._checked = True
        UpdateCheckThread._cached_result = None
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _make_mock_engine(tmp_dir: str, extra_prefs: dict = None):
        import config
        from osdoc import OSDoctor

        prefs = dict(config.DEFAULT_SETTINGS)
        prefs.update({
            "gui_lang": "en",
            "ui_scale_mode": "manual",
            "ui_scale_pct": 100,
            "settings_view_mode": "basic",
            "auto_check_updates": False,
            "resolve_render_timeline_proxy": False,
            "resolve_proxy_resolution": "360p",
            "resolve_proxy_codec": "auto",
            "file_mode_proxy_enabled": False,
            "file_mode_proxy_resolution": "360p",
        })
        if extra_prefs:
            prefs.update(extra_prefs)
        store = dict(prefs)

        rh = MagicMock()
        rh.is_connected.return_value = False
        rh.is_bridge_connected.return_value = False
        rh.is_free_21_1_or_newer.return_value = False
        rh.get_resolve_edition_info.return_value = {"edition": "Studio", "is_21_1_or_newer": False}
        rh.fps = 24.0
        rh.get_all_timelines.return_value = ["Timeline 1"]
        rh.get_current_timeline_name.return_value = "Timeline 1"
        rh.get_timeline_tracks.return_value = ["A1"]

        od = OSDoctor()
        od.temp_dir = os.path.join(tmp_dir, "temp")
        os.makedirs(od.temp_dir, exist_ok=True)
        od.saves_dir = os.path.join(tmp_dir, "saves")
        os.makedirs(od.saves_dir, exist_ok=True)

        engine = MagicMock()
        engine.os_doc = od
        engine.resolve_handler = rh
        engine.ffmpeg_cmd = "ffmpeg"
        engine.models_dir = os.path.join(tmp_dir, "models")
        engine.current_proxy_video_path = None
        engine.current_analysis_audio_path = None
        engine.last_audio_path = None
        engine.current_clips_info = None
        engine.get_available_audio_tracks.return_value = ["Track 1"]
        engine.verify_hardware_compute.return_value = True
        engine.get_custom_markers.return_value = []
        engine.model_cache_folder.return_value = "models--Systran--faster-whisper-large-v3"
        engine.load_preferences.side_effect = lambda: dict(store)

        def _save(patch_dict):
            if isinstance(patch_dict, dict):
                store.update(patch_dict)
        engine.save_preferences.side_effect = _save
        return engine, store

    def test_01_defaults_360p_and_split_file_proxy_settings(self):
        import config
        from api.resolve_handler import ResolveHandler

        self.assertFalse(config.DEFAULT_SETTINGS["resolve_render_timeline_proxy"])
        self.assertEqual(config.DEFAULT_SETTINGS["resolve_proxy_resolution"], "360p")
        self.assertEqual(config.DEFAULT_SETTINGS["resolve_proxy_codec"], "auto")
        self.assertFalse(config.DEFAULT_SETTINGS["file_mode_proxy_enabled"])
        self.assertEqual(config.DEFAULT_SETTINGS["file_mode_proxy_resolution"], "360p")
        self.assertEqual(ResolveHandler._resolve_proxy_dimensions("360p"), (640, 360))
        self.assertGreaterEqual(ResolveHandler.PROXY_POLL_INTERVAL_SECONDS, 0.65)

    def test_02_multiclip_monotonic_progress_and_cancel_cleanup(self):
        from engine.audio_engine import AudioEngine

        with tempfile.TemporaryDirectory() as td:
            c1 = os.path.join(td, "clip1.mp4")
            c2 = os.path.join(td, "clip2.mp4")
            for p in (c1, c2):
                with open(p, "wb") as f:
                    f.write(b"fake")

            os_doc = MagicMock()
            os_doc.get_subprocess_kwargs.return_value = {}
            eng = AudioEngine(os_doc, MagicMock())
            eng.ffmpeg_cmd = "ffmpeg"
            eng._cached_video_encoder_args = ["-c:v", "libx264"]

            clips_info = [
                {"path": c1, "has_video": True, "duration": 10.0, "width": 1920, "height": 1080},
                {"path": c2, "has_video": True, "duration": 10.0, "width": 1920, "height": 1080},
            ]
            out_mp4 = os.path.join(td, "bw_proxy_out.mp4")

            # Fake Popen driving `-progress pipe:1` across two 10s clips -> monotonic 0..100%
            def _fake_popen(cmd, **kwargs):
                out_file = cmd[-1]
                with open(out_file, "wb") as f:
                    f.write(b"part_data")
                proc = MagicMock()
                proc.stdout = [
                    "out_time_us=2500000\n",
                    "out_time_us=5000000\n",
                    "out_time_us=10000000\n",
                    "progress=end\n",
                ]
                proc.poll.return_value = 0
                proc.wait.return_value = 0
                return proc

            def _fake_run(cmd, **kwargs):
                with open(cmd[-1], "wb") as f:
                    f.write(b"final_concat_proxy")
                r = MagicMock()
                r.returncode = 0
                r.stderr = ""
                return r

            reported = []
            with patch("engine.audio_engine.subprocess.Popen", side_effect=_fake_popen), \
                 patch("engine.audio_engine.subprocess.run", side_effect=_fake_run):
                ok = eng.generate_preview_proxy(
                    clips_info,
                    out_mp4,
                    target_height=360,
                    progress_callback=reported.append,
                )

            self.assertTrue(ok)
            self.assertTrue(os.path.isfile(out_mp4))
            self.assertGreaterEqual(len(reported), 5)
            # Strictly monotonic, never resets between clips, ends at 100
            self.assertEqual(reported, sorted(reported))
            self.assertEqual(reported[-1], 100)
            self.assertTrue(any(1 <= p <= 50 for p in reported))
            self.assertTrue(any(51 <= p <= 99 for p in reported))

            # Single <=1080p clip skipped unless allow_single_clip=True
            single_skip = eng.generate_preview_proxy(clips_info[:1], out_mp4, allow_single_clip=False)
            self.assertFalse(single_skip)

            # Single >1080p clip when allow_single_clip=True succeeds
            single_4k = os.path.join(td, "single_4k_proxy.mp4")
            reported_4k = []
            with patch("engine.audio_engine.subprocess.Popen", side_effect=_fake_popen):
                ok_4k = eng.generate_preview_proxy(
                    [{"path": c1, "has_video": True, "duration": 10.0, "width": 3840, "height": 2160}],
                    single_4k,
                    target_height=360,
                    allow_single_clip=True,
                    progress_callback=reported_4k.append,
                )
            self.assertTrue(ok_4k)
            self.assertTrue(os.path.isfile(single_4k))
            self.assertEqual(reported_4k[-1], 100)

            # Cancel mid-render terminates FFmpeg and deletes partial output
            cancelled_mp4 = os.path.join(td, "cancelled_proxy.mp4")
            with open(cancelled_mp4, "wb") as f:
                f.write(b"stale")
            cancel_flag = {"hit": False}

            def _cancel_popen(cmd, **kwargs):
                out_file = cmd[-1]
                with open(out_file, "wb") as f:
                    f.write(b"partial")
                proc = MagicMock()
                def _lines():
                    yield "out_time_us=2000000\n"
                    cancel_flag["hit"] = True
                    yield "out_time_us=4000000\n"
                proc.stdout = _lines()
                proc.poll.return_value = None
                proc.wait.return_value = -15
                return proc

            with patch("engine.audio_engine.subprocess.Popen", side_effect=_cancel_popen):
                ok_cancel = eng.generate_preview_proxy(
                    clips_info,
                    cancelled_mp4,
                    is_cancelled_cb=lambda: cancel_flag["hit"],
                )
            self.assertFalse(ok_cancel)
            self.assertFalse(os.path.exists(cancelled_mp4))

    def test_03_video_preview_states_cancel_retry_and_4k_hint_bar(self):
        from PySide6.QtCore import Qt
        from gui.components.video_preview import VideoPreviewWidget

        vp = VideoPreviewWidget()
        vp.resize(420, 236)

        # WA_TransparentForMouseEvents must NOT block clicks on Cancel/Retry
        self.assertFalse(vp.loading_widget.testAttribute(Qt.WA_TransparentForMouseEvents))

        vp.show_loading(True)
        self.app.processEvents()
        self.assertFalse(vp.loading_widget.isHidden())
        self.assertTrue(vp.loading_widget.progress_bar.isHidden())
        self.assertFalse(vp.loading_widget.btn_cancel.isHidden())

        vp.set_loading_progress(42)
        self.app.processEvents()
        self.assertFalse(vp.loading_widget.progress_bar.isHidden())
        self.assertEqual(vp.loading_widget.progress_bar.value(), 42)
        self.assertEqual(vp.loading_widget.lbl_pct.text(), "42%")

        # Cancel keeps preview visible (not hidden) and shows Retry render button
        cancelled_clicks = []
        retry_clicks = []
        vp.proxy_cancel_requested.connect(lambda: cancelled_clicks.append(True))
        vp.proxy_retry_requested.connect(lambda: retry_clicks.append(True))

        vp.loading_widget.btn_cancel.click()
        self.assertEqual(cancelled_clicks, [True])

        vp.show_proxy_cancelled("Proxy render cancelled.", "Retry render")
        self.app.processEvents()
        self.assertTrue(vp.is_cancelled_state())
        self.assertFalse(vp.loading_widget.isHidden())
        self.assertFalse(vp.loading_widget.btn_retry.isHidden())
        self.assertTrue(vp.video_widget is None or vp.video_widget.isHidden())

        vp.loading_widget.btn_retry.click()
        self.assertEqual(retry_clicks, [True])

        # Decision 1A >1080p hint bar
        enabled_clicks = []
        dismissed_clicks = []
        vp.enable_file_proxy_requested.connect(lambda: enabled_clicks.append(True))
        vp.file_proxy_hint_dismissed.connect(lambda: dismissed_clicks.append(True))
        vp.show_loading(False)
        vp.show_placeholder(False)
        vp.show_file_proxy_hint(True, resolution="360p")
        self.app.processEvents()
        self.assertFalse(vp.file_proxy_hint_bar.isHidden())
        self.assertIn("360p", vp.btn_enable_file_proxy.text())
        vp.btn_enable_file_proxy.click()
        self.assertEqual(enabled_clicks, [True])
        vp.btn_hide_file_proxy_hint.click()
        self.assertEqual(dismissed_clicks, [True])
        self.assertTrue(vp.file_proxy_hint_bar.isHidden())

        vp.deleteLater()
        self.app.processEvents()

    def test_04_resolve_proxy_poll_interval_and_delete_specific_job_only(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "bridge"
        rh.project = None

        polls = []
        sleeps = []

        def _fake_sleep(secs):
            sleeps.append(secs)

        def _fake_call(method, payload=None, timeout_secs=5.0):
            if method == "StartVideoProxyRender":
                return {"ok": True, "job_id": "job_99", "format": "mp4", "codec": "H264", "desc": "MP4"}
            if method == "PollVideoProxyRender":
                polls.append(payload)
                if len(polls) < 2:
                    return {"ok": True, "state": "rendering", "progress": 50, "in_progress": True}
                return {"ok": True, "state": "complete", "progress": 100, "file_path": "/tmp/fake_proxy.mp4"}
            return {"ok": True}

        rh.bridge_client = MagicMock()
        rh.bridge_client.call.side_effect = _fake_call
        with patch("api.resolve_handler.time.sleep", side_effect=_fake_sleep):
            out = rh.render_timeline_video_proxy("Timeline 1", "/tmp", "uid1", progress_callback=lambda _p: None)

        self.assertEqual(out, "/tmp/fake_proxy.mp4")
        # Each 0.70s sleep should total >= 0.65s per poll
        self.assertGreaterEqual(sum(sleeps), 1.3)

        # Native cancel deletes only job_id via DeleteRenderJob, never DeleteAllRenderJobs
        rh.backend = "native"
        rh.resolve = None
        rh.timeline = MagicMock()
        rh.project = MagicMock()
        rh.project.GetRenderFormats.return_value = {"MP4": "mp4"}
        rh.project.GetRenderCodecs.return_value = {"H.264": "H264"}
        rh.project.GetRenderJobList.return_value = [{"JobId": "p1"}]
        rh.project.SetCurrentRenderMode.return_value = True
        rh.project.SetCurrentRenderFormatAndCodec.return_value = True
        rh.project.SetRenderSettings.return_value = True
        rh.project.AddRenderJob.return_value = "p1"
        rh.project.StartRendering.return_value = True
        rh.project.GetRenderJobStatus.return_value = {"JobStatus": "Rendering", "CompletionPercentage": 25}
        rh.project.IsRenderingInProgress.return_value = True
        rh._verify_non_audio_render_format = lambda: True
        rh._resolve_target_timeline = MagicMock(return_value=rh.timeline)

        with tempfile.TemporaryDirectory() as td:
            partial = os.path.join(td, "bw_uid.mp4")
            with open(partial, "wb") as f:
                f.write(b"partial")
            checks = {"n": 0}
            def _cancel_after_first():
                checks["n"] += 1
                return checks["n"] >= 2
            res = rh.render_timeline_video_proxy("TL", td, "bw_uid", is_cancelled_cb=_cancel_after_first)
            self.assertIsNone(res)
            self.assertFalse(os.path.exists(partial))
            rh.project.StopRendering.assert_called()
            rh.project.DeleteRenderJob.assert_called_with("p1")
            rh.project.DeleteAllRenderJobs.assert_not_called()

    def test_05_session_proxy_cleanup_protects_other_live_instance_and_sweeps_mas_dir(self):
        from config.runtime_data import SessionTempManager

        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as mas_td:
            mgr = SessionTempManager(td)

            # Proxy owned by THIS closing session
            own_proxy = os.path.join(td, f"bw_proxy_{os.getpid()}_1.mp4")
            with open(own_proxy, "wb") as f:
                f.write(b"own_proxy")
            mgr.register_proxy_path(own_proxy)

            # Proxy owned by another LIVE PID (must remain untouched!)
            other_pid = os.getpid()
            # Use parent PID (guaranteed alive on POSIX & differs from our synthetic child if different)
            sibling_pid = os.getppid() if os.getppid() != os.getpid() else 1
            other_proxy = os.path.join(td, "bw_proxy_sibling.mp4")
            with open(other_proxy, "wb") as f:
                f.write(b"other_proxy")
            sibling_lock = os.path.join(td, f".bw_session_{sibling_pid}.json")
            with open(sibling_lock, "w", encoding="utf-8") as f:
                json.dump({"pid": sibling_pid, "protected_paths": [other_proxy]}, f)

            # MAS exchange dir with an own proxy + a stale file > 24h old
            mas_own_proxy = os.path.join(mas_td, "mas_tl_proxy.mp4")
            with open(mas_own_proxy, "wb") as f:
                f.write(b"mas_proxy")
            mgr.register_proxy_path(mas_own_proxy)

            mas_stale = os.path.join(mas_td, "old_mas_audio.wav")
            with open(mas_stale, "wb") as f:
                f.write(b"stale")
            old_ts = time.time() - (26 * 3600)
            os.utime(mas_stale, (old_ts, old_ts))

            # Mid-session cleanup keeps both own and sibling proxies alive
            mgr.cleanup(max_age_seconds=86400, close_session=False, extra_dirs=[mas_td])
            self.assertTrue(os.path.exists(own_proxy))
            self.assertTrue(os.path.exists(mas_own_proxy))
            self.assertTrue(os.path.exists(other_proxy))
            self.assertFalse(os.path.exists(mas_stale))

            # Close session immediately deletes own proxies (even brand new) & MAS proxy while protecting sibling PID
            mgr.cleanup(max_age_seconds=86400, close_session=True, extra_dirs=[mas_td])
            self.assertFalse(os.path.exists(own_proxy))
            self.assertFalse(os.path.exists(mas_own_proxy))
            self.assertTrue(os.path.exists(other_proxy))

    def test_06_split_proxy_settings_dialog_and_opacity(self):
        from gui.dialogs.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as td:
            eng, _store = self._make_mock_engine(td)
            dlg = SettingsDialog(eng)
            dlg._ensure_all_pages_built()

            self.assertTrue(hasattr(dlg, "tgl_file_mode_proxy"))
            self.assertTrue(hasattr(dlg, "dropdown_file_proxy_res"))
            self.assertFalse(dlg.tgl_file_mode_proxy.isChecked())
            self.assertEqual(dlg.dropdown_file_proxy_res.text(), "360p (640x360)")
            self.assertFalse(dlg.dropdown_file_proxy_res.isEnabled())
            self.assertLess(dlg._curr_file_proxy_opts_op, 0.5)

            dlg.tgl_file_mode_proxy.setChecked(True, animated=False)
            dlg._update_file_proxy_options_availability(True, animated=False)
            self.assertTrue(dlg.dropdown_file_proxy_res.isEnabled())
            self.assertGreater(dlg._curr_file_proxy_opts_op, 0.9)

            st = dlg._get_current_state_dict()
            self.assertTrue(st["file_mode_proxy_enabled"])
            self.assertEqual(st["file_mode_proxy_resolution"], "360p")

            dlg._initial_state = dlg._get_current_state_dict()
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()

    def test_07_i18n_11_locales_parity_and_no_long_dash_and_render_e4_pngs(self):
        files = sorted(glob.glob(os.path.join(REPO_ROOT, "src", "i18n", "*.json")))
        self.assertEqual(len(files), 11)
        with open(os.path.join(REPO_ROOT, "src", "i18n", "en.json"), encoding="utf-8") as f_en:
            en = json.load(f_en)
        e4_keys = [
            "msg_proxy_initializing", "msg_proxy_cancelled", "btn_retry_proxy_render",
            "msg_file_proxy_4k_hint", "btn_enable_file_proxy_res", "btn_hide",
            "sec_local_proxy", "lbl_file_mode_proxy_enabled", "tt_file_mode_proxy_enabled",
            "lbl_file_mode_proxy_resolution", "tt_file_mode_proxy_resolution",
            "tt_resolve_render_timeline_proxy", "tt_resolve_proxy_resolution",
        ]
        for fp in files:
            with open(fp, encoding="utf-8") as f_loc:
                d = json.load(f_loc)
            self.assertEqual(set(d.keys()), set(en.keys()), f"Key parity mismatch in {fp}")
            for k in e4_keys:
                val = str(d.get(k, ""))
                self.assertTrue(val.strip(), f"Empty {k} in {fp}")
                self.assertNotIn("\u2014", val)
                self.assertNotIn("\u2013", val)

        # Render the 4 English UI PNGs into tests/artifacts/ for visual inspection
        art_dir = os.path.join(REPO_ROOT, "tests", "artifacts")
        os.makedirs(art_dir, exist_ok=True)

        from PySide6.QtWidgets import QWidget, QVBoxLayout
        from gui.components.video_preview import VideoPreviewWidget
        from gui.dialogs.settings_dialog import SettingsDialog

        host = QWidget()
        host.setStyleSheet("background-color: #121212;")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(12, 12, 12, 12)
        vp = VideoPreviewWidget(host)
        vp.setFixedSize(360, 202)
        lay.addWidget(vp)
        host.adjustSize()
        host.show()

        # 1) Rendering proxy 42% with Cancel
        vp.set_loading_progress(42, "Generating video preview...")
        self.app.processEvents()
        host.grab().save(os.path.join(art_dir, "e4_video_preview_progress_42.png"))

        # 2) Cancelled state with Retry button
        vp.show_proxy_cancelled("Proxy render cancelled.", "Retry render")
        self.app.processEvents()
        host.grab().save(os.path.join(art_dir, "e4_video_preview_cancelled_retry.png"))

        # 3) File Mode >1080p hint bar
        vp.show_loading(False)
        vp.show_placeholder(False)
        vp.show_file_proxy_hint(True, resolution="360p")
        self.app.processEvents()
        host.grab().save(os.path.join(art_dir, "e4_video_preview_4k_hint_bar.png"))

        host.close()
        host.deleteLater()

        # 4) Settings Dialog search "proxy" showing split DaVinci Resolve vs Local Files proxy sections
        with tempfile.TemporaryDirectory() as td_dlg:
            eng, _store = self._make_mock_engine(td_dlg)
            dlg = SettingsDialog(eng)
            dlg.resize(860, 620)
            dlg._ensure_all_pages_built()
            dlg.show()
            if hasattr(dlg, "search_edit"):
                dlg.search_edit.setText("proxy")
            if hasattr(dlg, "_on_search_query_changed"):
                dlg._on_search_query_changed("proxy")
            if hasattr(dlg, "_execute_pending_search"):
                dlg._execute_pending_search()
            self.app.processEvents()
            dlg.grab().save(os.path.join(art_dir, "e4_settings_split_proxy.png"))
            dlg._initial_state = dlg._get_current_state_dict()
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
