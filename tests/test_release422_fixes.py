#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for BadWords 4.2.2:
  - #018: SUPPORT_WEBHOOK_URL migrated to frog02.frogvps.dev:41385 (zero active mikr.us URLs)
  - #017: ResolvePythonBridge DRT/XML import preserves timeline under PyRemoteObject wrapper inequality
  - #019: Video Preview primes exact playhead frame on LoadedMedia without clicking Play
  - Extra polish: Faster proxy polling + line-buffered FFmpeg + redesigned VideoLoadingWidget
                  + configurable file_mode_proxy_threshold in Settings & 11 locales
"""

import glob
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)


class _PyRemoteTimelineWrapper:
    """
    Simulates DaVinci Resolve's Python API PyRemoteObject behavior:
    every call to GetTimelineByIndex() returns a DISTINCT wrapper instance with default
    object identity equality (`wrapper_a != wrapper_b` is ALWAYS True!), while sharing
    the underlying Resolve timeline unique ID and state.
    """
    def __init__(self, state: dict):
        self._state = state

    def GetName(self):
        return self._state["name"]

    def SetName(self, new_name: str):
        self._state["name"] = new_name
        return True

    def GetUniqueId(self):
        return self._state["uid"]

    def GetTrackCount(self, track_type: str):
        return 1

    def GetItemListInTrack(self, track_type: str, idx: int):
        return list(self._state.get("items", []))

    def GetStartFrame(self):
        return 0


class _FakeClip:
    def __init__(self, name: str, clip_type: str = "Timeline"):
        self._name = name
        self._type = clip_type

    def GetName(self):
        return self._name

    def GetClipProperty(self, key=None):
        props = {"Type": self._type, "Clip Name": self._name}
        return props.get(key) if key else props


class _FakeFolder:
    def __init__(self, name: str):
        self._name = name
        self.subfolders = []
        self.clips = []

    def GetName(self):
        return self._name

    def GetSubFolderList(self):
        return list(self.subfolders)

    def GetClipList(self):
        return list(self.clips)


class TestRelease422Fixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gui.dialogs.update_dialog import UpdateCheckThread
        UpdateCheckThread._checked = True
        UpdateCheckThread._cached_result = None
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_01_vps_webhook_url_migrated_to_frogvps_dev(self):
        from config import app_constants

        self.assertEqual(app_constants.SUPPORT_WEBHOOK_URL, "http://frog02.frogvps.dev:41385/")

        # No active source/installer/setupfiles file may reference expiring mikr.us domains
        for folder in ("src", "installer", "setupfiles"):
            root = os.path.join(REPO_ROOT, folder)
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in ("target", "__pycache__", ".git")]
                for fn in filenames:
                    if fn == "release_notes.json":
                        continue
                    if not fn.endswith((".py", ".rs", ".lua", ".sh", ".ps1", ".toml", ".json")):
                        continue
                    fp = os.path.join(dirpath, fn)
                    with open(fp, "r", encoding="utf-8", errors="ignore") as f_src:
                        txt = f_src.read()
                    self.assertNotIn("mikr.us", txt.lower(), f"Expiring mikr.us reference left in {fp}")

    def test_02_python_bridge_import_preserves_timeline_under_pyremote_wrapper_inequality(self):
        """
        Regression test for #017 (Issue #21):
        Resolve's Python API returns distinct PyRemoteObject wrapper instances on every
        GetTimelineByIndex() call, so `t != imported` is ALWAYS True. ImportTimelineDrt
        and ImportTimelineXml MUST NOT delete the newly imported timeline, and MUST move
        the Timeline MediaPoolItem (not a same-named video clip) into the 'BadWords' bin.
        """
        from api.resolve_py_bridge import ResolvePythonBridge

        for ext, handler_name in ((".drt", "ImportTimelineDrt"), (".xml", "ImportTimelineXml")):
            timelines_store = [{"uid": "tl-src-1", "name": "Original", "items": []}]
            root_folder = _FakeFolder("Master")
            # Put a same-named Video clip before the Timeline clip to verify Type=="Timeline" preference
            video_clip_same_name = _FakeClip("Edited Cut", clip_type="Video")
            root_folder.clips.append(video_clip_same_name)

            class _FakeMediaPool:
                def __init__(self):
                    self.deleted_uids = []
                    self.moved = []

                def GetRootFolder(self):
                    return root_folder

                def SetCurrentFolder(self, _f):
                    return True

                def AddSubFolder(self, parent, name):
                    sf = _FakeFolder(name)
                    parent.subfolders.append(sf)
                    return sf

                def MoveClips(self, clips, folder):
                    for c in clips:
                        if c in root_folder.clips:
                            root_folder.clips.remove(c)
                        folder.clips.append(c)
                        self.moved.append((c, folder.GetName()))
                    return True

                def ImportTimelineFromFile(self, path, opts=None):
                    st = {"uid": f"tl-imported-{ext}", "name": "Edited Cut", "items": []}
                    timelines_store.append(st)
                    root_folder.clips.append(_FakeClip("Edited Cut", clip_type="Timeline"))
                    return _PyRemoteTimelineWrapper(st)

                def DeleteTimelines(self, tls):
                    for t in tls:
                        uid = t.GetUniqueId()
                        self.deleted_uids.append(uid)
                        timelines_store[:] = [s for s in timelines_store if s["uid"] != uid]
                    return True

            mp = _FakeMediaPool()

            class _FakeProject:
                def __init__(self):
                    self.current_uid = "tl-src-1"

                def GetMediaPool(self):
                    return mp

                def GetTimelineCount(self):
                    return len(timelines_store)

                def GetTimelineByIndex(self, idx):
                    # Always return a BRAND-NEW wrapper instance (PyRemoteObject semantics!)
                    return _PyRemoteTimelineWrapper(timelines_store[idx - 1])

                def GetCurrentTimeline(self):
                    for s in timelines_store:
                        if s["uid"] == self.current_uid:
                            return _PyRemoteTimelineWrapper(s)
                    return None

                def SetCurrentTimeline(self, tl):
                    self.current_uid = tl.GetUniqueId()
                    return True

            proj = _FakeProject()
            pm = MagicMock()
            pm.GetCurrentProject.return_value = proj
            res_app = MagicMock()
            res_app.GetProjectManager.return_value = pm

            with tempfile.TemporaryDirectory() as td:
                bridge = ResolvePythonBridge(resolve=res_app, fusion=None, install_dir=td)
                fn = bridge._handlers[handler_name]
                res, _ctrl = fn({"file_path": f"C:/tmp/out{ext}", "timeline_name": "Edited Cut"})

            self.assertTrue(res.get("ok"), f"{handler_name} failed: {res}")
            self.assertEqual(res.get("timeline_name"), "Edited Cut")
            # Freshly imported timeline MUST STILL EXIST and NEVER be deleted
            surviving_uids = [s["uid"] for s in timelines_store]
            self.assertIn(f"tl-imported-{ext}", surviving_uids)
            self.assertNotIn(f"tl-imported-{ext}", mp.deleted_uids)
            # BadWords bin MUST contain the Timeline clip (NOT the same-named Video clip)
            bw_folders = [f for f in root_folder.subfolders if f.GetName() == "BadWords"]
            self.assertEqual(len(bw_folders), 1)
            self.assertEqual(len(bw_folders[0].clips), 1)
            self.assertEqual(bw_folders[0].clips[0].GetClipProperty("Type"), "Timeline")
            self.assertIn(video_clip_same_name, root_folder.clips)

        # Also verify genuine stale duplicate IS deleted when 2 timelines share the same name
        st_stale = {"uid": "tl-stale-dup", "name": "DupTL", "items": []}
        st_keep = {"uid": "tl-keep-new", "name": "DupTL", "items": []}
        store_dup = [st_stale, st_keep]
        deleted_dup = []

        class _DupMP:
            def DeleteTimelines(self, tls):
                for t in tls:
                    deleted_dup.append(t.GetUniqueId())
                    store_dup[:] = [s for s in store_dup if s["uid"] != t.GetUniqueId()]
                return True

        class _DupProj:
            def GetTimelineCount(self):
                return len(store_dup)

            def GetTimelineByIndex(self, idx):
                return _PyRemoteTimelineWrapper(store_dup[idx - 1])

        ResolvePythonBridge._delete_uncolored_duplicate_timelines(
            _DupProj(), _DupMP(), _PyRemoteTimelineWrapper(st_keep), "DupTL"
        )
        self.assertEqual(deleted_dup, ["tl-stale-dup"])
        self.assertEqual([s["uid"] for s in store_dup], ["tl-keep-new"])

        # Even if GetUniqueId() returns empty string (e.g. restricted sandbox), oldest-first
        # ordering MUST delete the older index-1 duplicate and keep the newest imported timeline.
        st_old_no_uid = {"uid": "", "name": "NoUidTL", "tag": "old", "items": []}
        st_new_no_uid = {"uid": "", "name": "NoUidTL", "tag": "new", "items": []}
        store_no_uid = [st_old_no_uid, st_new_no_uid]

        class _NoUidMP:
            def DeleteTimelines(self, tls):
                for t in tls:
                    store_no_uid[:] = [s for s in store_no_uid if s is not t._state]
                return True

        class _NoUidProj:
            def GetTimelineCount(self):
                return len(store_no_uid)

            def GetTimelineByIndex(self, idx):
                return _PyRemoteTimelineWrapper(store_no_uid[idx - 1])

        ResolvePythonBridge._delete_uncolored_duplicate_timelines(
            _NoUidProj(), _NoUidMP(), _PyRemoteTimelineWrapper(st_new_no_uid), "NoUidTL"
        )
        self.assertEqual([s["tag"] for s in store_no_uid], ["new"])

    def test_03_video_preview_primes_exact_playhead_frame_without_clicking_play(self):
        """
        Regression test for #019:
        After finishing a proxy render (or loading video) while paused at e.g. 1.5s,
        AudioPreviewWidget preserves the playhead position (never resets to 0.0),
        silently transitions QMediaPlayer to PausedState on LoadedMedia, and paints
        a real non-null video frame on _VideoCanvasWidget without clicking Play.
        """
        from PySide6.QtMultimedia import QMediaPlayer
        from gui.components.audio_preview import AudioPreviewWidget

        with tempfile.TemporaryDirectory() as td:
            mp4 = os.path.join(td, "sample_proxy.mp4")
            ffmpeg_run = subprocess.run(
                [
                    "ffmpeg", "-y", "-nostdin",
                    "-f", "lavfi", "-i", "testsrc=duration=3:size=320x180:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    mp4,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if ffmpeg_run.returncode != 0 or not os.path.isfile(mp4):
                self.skipTest("ffmpeg unavailable for real MP4 frame priming test")

            ap = AudioPreviewWidget(None, None)
            try:
                ap.resize(640, 260)
                ap.show()
                ap.waveform_timeline._duration = 3.0
                # Simulate user having scrubbed playhead to 1.5s while proxy was rendering
                ap._start_pos_s = 1.5
                ap._clock_anchor_pos_s = 1.5
                ap.waveform_timeline.set_playhead_time(1.5)
                ap.video_preview_widget.show_loading(True, "Generating preview...")
                self.app.processEvents()

                ap.set_background_proxy_video(mp4)

                # Wait briefly for async Qt6 FFmpeg LoadedMedia -> silent pause -> first frame
                t0 = time.monotonic()
                while time.monotonic() - t0 < 2.5:
                    self.app.processEvents()
                    vw = ap.video_preview_widget.video_widget
                    if vw is not None and vw._frame_image is not None and not vw._frame_image.isNull():
                        break
                    time.sleep(0.02)

                # Playhead MUST stay at ~1.5s (not reset to 0.0)
                self.assertAlmostEqual(ap._start_pos_s, 1.5, delta=0.15)
                # Player MUST NOT be PlayingState (silent frame prime only)
                self.assertNotEqual(ap.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
                # Real video frame MUST be painted on _VideoCanvasWidget without clicking Play
                vw = ap.video_preview_widget.video_widget
                self.assertIsNotNone(vw)
                self.assertIsNotNone(vw._frame_image, "Video preview remained black before Play!")
                self.assertFalse(vw._frame_image.isNull())
                self.assertGreater(vw._frame_image.width(), 0)
            finally:
                ap.detach_player()
                ap.close()
                ap.deleteLater()
                self.app.processEvents()

    def test_04_file_mode_proxy_threshold_logic_settings_ui_and_render_v422_pngs(self):
        import config
        from gui.components.video_preview import VideoPreviewWidget
        from gui.dialogs.settings_dialog import SettingsDialog
        from PySide6.QtWidgets import QWidget, QVBoxLayout
        from osdoc import OSDoctor

        # Threshold helper truth table
        self.assertTrue(config.video_meets_proxy_threshold(480, "all"))
        self.assertTrue(config.video_meets_proxy_threshold(720, "all"))
        self.assertFalse(config.video_meets_proxy_threshold(720, "above_720p"))
        self.assertTrue(config.video_meets_proxy_threshold(1080, "above_720p"))
        self.assertFalse(config.video_meets_proxy_threshold(1080, "above_1080p"))
        self.assertTrue(config.video_meets_proxy_threshold(1440, "above_1080p"))
        self.assertTrue(config.video_meets_proxy_threshold(2160, "above_1080p"))
        self.assertFalse(config.video_meets_proxy_threshold(1440, "above_1440p"))
        self.assertTrue(config.video_meets_proxy_threshold(2160, "above_1440p"))

        art_dir = os.path.join(REPO_ROOT, "tests", "artifacts")
        os.makedirs(art_dir, exist_ok=True)

        # Render redesigned VideoLoadingWidget states for mandatory visual PNG inspection
        host = QWidget()
        host.setStyleSheet("background-color: #121212;")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(12, 12, 12, 12)
        vp = VideoPreviewWidget(host)
        vp.setFixedSize(360, 202)
        lay.addWidget(vp)
        host.adjustSize()
        host.show()

        vp.set_loading_progress(42, "Generating video preview...")
        self.app.processEvents()
        p_prog = os.path.join(art_dir, "v422_proxy_loading_42.png")
        self.assertTrue(host.grab().save(p_prog))

        vp.show_proxy_cancelled("Proxy render cancelled.", "Retry render")
        self.app.processEvents()
        p_canc = os.path.join(art_dir, "v422_proxy_cancelled_retry.png")
        self.assertTrue(host.grab().save(p_canc))

        host.close()
        host.deleteLater()

        # Verify SettingsDialog threshold dropdown + dimming + save state + PNG render
        with tempfile.TemporaryDirectory() as td:
            prefs = dict(config.DEFAULT_SETTINGS)
            prefs.update({
                "gui_lang": "en",
                "ui_scale_mode": "manual",
                "ui_scale_pct": 100,
                "settings_view_mode": "basic",
                "auto_check_updates": False,
                "file_mode_proxy_enabled": False,
                "file_mode_proxy_threshold": "above_1080p",
                "file_mode_proxy_resolution": "360p",
            })
            store = dict(prefs)

            od = OSDoctor()
            od.temp_dir = os.path.join(td, "temp")
            os.makedirs(od.temp_dir, exist_ok=True)
            od.saves_dir = os.path.join(td, "saves")
            os.makedirs(od.saves_dir, exist_ok=True)

            rh = MagicMock()
            rh.is_connected.return_value = False
            rh.is_bridge_connected.return_value = False
            rh.is_free_21_1_or_newer.return_value = False
            rh.get_resolve_edition_info.return_value = {"edition": "Studio", "is_21_1_or_newer": False}

            eng = MagicMock()
            eng.os_doc = od
            eng.resolve_handler = rh
            eng.ffmpeg_cmd = "ffmpeg"
            eng.models_dir = os.path.join(td, "models")
            eng.get_available_audio_tracks.return_value = ["Track 1"]
            eng.verify_hardware_compute.return_value = True
            eng.get_custom_markers.return_value = []
            eng.model_cache_folder.return_value = "models--Systran--faster-whisper-large-v3"
            eng.load_preferences.side_effect = lambda: dict(store)
            eng.save_preferences.side_effect = lambda d: store.update(d)

            dlg = SettingsDialog(eng)
            dlg.resize(860, 620)
            dlg._ensure_all_pages_built()

            self.assertTrue(hasattr(dlg, "dropdown_file_proxy_threshold"))
            self.assertFalse(dlg.dropdown_file_proxy_threshold.isEnabled())
            self.assertEqual(dlg.dropdown_file_proxy_threshold.text(), "Above 1080p (1440p / 4K+)")

            # Smooth continuous (i) info icon opacity across every frame (zero QGraphicsOpacityEffect, no snap at 0.9)
            info_thr = getattr(dlg._row_file_proxy_threshold, "_info_btn", None)
            self.assertIsNotNone(info_thr)
            self.assertIsNone(info_thr.graphicsEffect())
            self.assertAlmostEqual(info_thr._opacity, 0.35, places=2)
            for mid_op in (0.50, 0.72, 0.88, 0.95, 1.0):
                dlg._apply_file_proxy_options_opacity(mid_op)
                self.assertAlmostEqual(info_thr._opacity, mid_op, places=2)
                self.assertTrue(info_thr.isEnabled(), "Info icon must stay Qt-enabled so Fusion never double-darkens it")

            dlg.tgl_file_mode_proxy.setChecked(True, animated=False)
            dlg._update_file_proxy_options_availability(True, animated=False)
            self.assertTrue(dlg.dropdown_file_proxy_threshold.isEnabled())
            dlg.dropdown_file_proxy_threshold.setText("All videos")
            st = dlg._get_current_state_dict()
            self.assertEqual(st["file_mode_proxy_threshold"], "all")

            dlg.show()
            if hasattr(dlg, "nav_list") and dlg.nav_list.count() > 0:
                dlg.nav_list.setCurrentRow(0)
            self.app.processEvents()
            # Scroll General tab to show the Local Files Preview Proxy card clearly
            if hasattr(dlg, "_row_file_mode_proxy") and dlg._row_file_mode_proxy is not None:
                sa = dlg.stack.currentWidget()
                if hasattr(sa, "ensureWidgetVisible"):
                    sa.ensureWidgetVisible(dlg._row_file_proxy_res, 0, 80)
            self.app.processEvents()
            p_set = os.path.join(art_dir, "v422_settings_local_proxy_threshold.png")
            self.assertTrue(dlg.grab().save(p_set))

            dlg._initial_state = dlg._get_current_state_dict()
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
