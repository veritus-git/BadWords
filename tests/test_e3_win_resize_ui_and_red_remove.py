#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Stage E3 Regression Tests:
- #001 / HF-12: Windows frameless resize flicker elimination (1px QRegion border mask,
  no full-client FillRect in WM_ERASEBKGND, WS_CLIPCHILDREN, CS_HREDRAW|CS_VREDRAW clear,
  SetWindowRgn(..., False), WM_EXITSIZEMOVE geometry capture, lean resizeEvent).
- #008: CustomDropdown.set_opacity() & :disabled styling + Settings dimmed dropdown rows.
- #015 / Decision 3A: Default Red (Violet) Remove checked in new projects, saved/restored
  in .bws project.json, and legacy <4.2.1 .bws without auto_cut_colors kept unchecked ([]).
- HF-13 (remainder), HF-14, HF-16, HF-17 polish invariants.
"""

import ast
import copy
import ctypes
from ctypes import wintypes
import inspect
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ["_BW_AUTO_HEAL_ATTEMPTED"] = "1"

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_SRC_DIR = os.path.join(_REPO_ROOT, "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from PySide6.QtCore import Qt, QEvent, QPoint, QPointF, QRect, QSize, QTimer
from PySide6.QtGui import QCloseEvent, QColor, QResizeEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QGraphicsOpacityEffect, QMainWindow

import config
from engine.audio_engine import AudioEngine
from gui.components.mixins import FramelessWindowMixin, _WindowBorderOverlay
from gui.components.titlebar import CustomTitleBar
from gui.components.waveform_timeline import WaveformTimelineWidget
from gui.dialogs.settings_dialog import SettingsDialog
from gui.widgets.buttons import CustomDropdown
from gui.utils import update_macos_bundle_icon
from osdoc import OSDoctor

_APP = QApplication.instance() or QApplication([])
config.apply_dark_app_theme(_APP)


def _make_mock_engine(tmp_dir: Path, extra_prefs: dict = None):
    prefs = dict(config.DEFAULT_SETTINGS)
    prefs.update({
        "gui_lang": "en",
        "ui_scale_mode": "manual",
        "ui_scale_pct": 100,
        "settings_view_mode": "basic",
        "model": "large-v3",
        "device": "CPU",
        "custom_markers": [],
        "favorites": [],
        "resolve_render_timeline_proxy": False,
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
    od.temp_dir = str(tmp_dir / "temp")
    os.makedirs(od.temp_dir, exist_ok=True)
    od.saves_dir = str(tmp_dir / "saves")
    os.makedirs(od.saves_dir, exist_ok=True)

    engine = MagicMock()
    engine.os_doc = od
    engine.resolve_handler = rh
    engine.ffmpeg_cmd = "ffmpeg"
    engine.models_dir = str(tmp_dir / "models")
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

    from engine.audio_engine import AudioEngine
    engine.calculate_timeline_structure_with_cuts.side_effect = (
        lambda wd, fps, p: AudioEngine.calculate_timeline_structure_with_cuts(engine, wd, fps, p)
    )
    return engine, store


class TestStageE3WinResizeDropdownRedRemove(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gui.dialogs.update_dialog import UpdateCheckThread
        UpdateCheckThread._checked = True
        UpdateCheckThread._cached_result = None

    def _make_main_win(self, tmp_dir: Path, extra_prefs: dict = None):
        import gui
        engine, store = _make_mock_engine(tmp_dir, extra_prefs=extra_prefs)
        with patch.object(gui.BadWordsGUI, "check_telemetry", lambda self: None), \
             patch.object(gui.BadWordsGUI, "_start_update_check", lambda self: None), \
             patch.object(gui.BadWordsGUI, "_check_crash_recovery", lambda self: None):
            win = gui.BadWordsGUI(engine, engine.resolve_handler)
        win.resize(1280, 760)
        _APP.processEvents()
        return win, engine, store

    def _cleanup_win(self, win):
        for attr in ("_settings_preload_timer", "_settings_preload_step_timer", "_bridge_watch_timer", "_hint_timer"):
            tmr = getattr(win, attr, None)
            if tmr is not None:
                try:
                    tmr.stop()
                except Exception:
                    pass
        if getattr(win, "autosave_manager", None) is not None and hasattr(win.autosave_manager, "discard_autosave"):
            win.autosave_manager.discard_autosave()
        if getattr(win, "_settings_dialog", None) is not None:
            try:
                win._settings_dialog.close()
                win._settings_dialog.deleteLater()
            except Exception:
                pass
            win._settings_dialog = None
        if hasattr(win, "text_canvas") and win.text_canvas is not None:
            win.text_canvas.words_data = []
        try:
            win.closeEvent = lambda e: e.accept()
            win.close()
            win.deleteLater()
        except Exception:
            pass
        _APP.processEvents()

    # ------------------------------------------------------------------
    # 1. #001 / HF-12: Windows resize flicker elimination
    # ------------------------------------------------------------------
    def test_01_win_resize_flicker_mask_erase_clipchildren_and_exitsizemove(self):
        class _WinHost(FramelessWindowMixin, QMainWindow):
            def __init__(self):
                super().__init__()
                self.frameless_init(is_popup=False)

        with patch("platform.system", return_value="Linux"):
            w = _WinHost()
            w.resize(800, 600)
            w.show()
            _APP.processEvents()

        # 1a. _WindowBorderOverlay mask covers ONLY the 1px outer perimeter (center is unmasked!)
        overlay = w._border_overlay
        self.assertIsNotNone(overlay)
        self.assertFalse(overlay.isHidden())
        mask = overlay.mask()
        self.assertFalse(mask.isEmpty())
        self.assertEqual(mask.boundingRect(), QRect(0, 0, 800, 600))
        self.assertTrue(mask.contains(QPoint(0, 0)))
        self.assertTrue(mask.contains(QPoint(799, 599)))
        self.assertFalse(mask.contains(QPoint(400, 300)), "Center must NOT be masked so resize won't invalidate children!")
        self.assertFalse(mask.contains(QPoint(10, 10)))

        # 1b. WM_ERASEBKGND returns (True, 1) without calling user32.FillRect
        w._is_win = True
        w._is_root = True
        fake_u32 = MagicMock()
        fake_u32.GetClassLongPtrW.return_value = 0x0003  # CS_HREDRAW | CS_VREDRAW
        fake_dwm = MagicMock()
        fake_dwm.DwmSetWindowAttribute.return_value = 0
        fake_dwm.DwmExtendFrameIntoClientArea.return_value = 0

        msg = wintypes.MSG()
        msg.hWnd = 12345
        msg.message = 0x0014  # WM_ERASEBKGND
        msg.wParam = 999
        msg.lParam = 0
        with patch("gui.components.mixins._get_win32_apis", return_value=(fake_u32, None, fake_dwm)):
            handled, res = w.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg))
        self.assertTrue(handled)
        self.assertEqual(res, 1)
        fake_u32.FillRect.assert_not_called()

        # 1c. SetWindowRgn uses bRedraw=False, CS_HREDRAW|CS_VREDRAW is cleared, WS_CLIPCHILDREN enforced
        with patch("gui.components.mixins._get_win32_apis", return_value=(fake_u32, MagicMock(), fake_dwm)):
            w._enforce_win_dwm_attributes(12345, include_extend=True)
            fake_u32.SetWindowRgn.assert_called_once_with(12345, None, False)
            w._apply_dark_class_brush(12345)
            fake_u32.SetClassLongPtrW.assert_any_call(12345, -26, 0)

        mixins_src = inspect.getsource(FramelessWindowMixin)
        self.assertIn("0x02000000", mixins_src)  # WS_CLIPCHILDREN

        # 1d. _record_normal_geometry() is NOT invoked per-pixel in resizeEvent on Windows,
        # and IS invoked on WM_EXITSIZEMOVE (0x0232)
        with patch.object(w, "_record_normal_geometry") as mock_rec:
            msg_enter = wintypes.MSG()
            msg_enter.hWnd = 12345
            msg_enter.message = 0x0231  # WM_ENTERSIZEMOVE
            with patch("gui.components.mixins._get_win32_apis", return_value=(fake_u32, None, fake_dwm)):
                w.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg_enter))
            self.assertTrue(w._in_win_sizemove)

            w.resizeEvent(QResizeEvent(QSize(820, 620), QSize(800, 600)))
            w.resizeEvent(QResizeEvent(QSize(840, 630), QSize(820, 620)))
            mock_rec.assert_not_called()

            msg_exit = wintypes.MSG()
            msg_exit.hWnd = 12345
            msg_exit.message = 0x0232  # WM_EXITSIZEMOVE
            with patch("gui.components.mixins._get_win32_apis", return_value=(fake_u32, None, fake_dwm)):
                w.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg_exit))
            self.assertFalse(w._in_win_sizemove)
            mock_rec.assert_called_once()

        # 1e. CustomTitleBar resizeEvent caches plain title/source info (no QTextDocument per pixel)
        tb = CustomTitleBar(w, "en", parent=w)
        tb.resize(900, 32)
        tb.activate_transcription_mode()
        tb.set_source_info("Timeline_A", "A1")
        with patch("PySide6.QtGui.QTextDocument", side_effect=AssertionError("Must not allocate QTextDocument on resize!")):
            tb.resizeEvent(QResizeEvent(QSize(920, 32), QSize(900, 32)))
            tb.resizeEvent(QResizeEvent(QSize(940, 32), QSize(920, 32)))

        w.close()
        w.deleteLater()

    # ------------------------------------------------------------------
    # 2. #008: CustomDropdown set_opacity & :disabled dimming + Settings PNG
    # ------------------------------------------------------------------
    def test_02_disabled_dropdown_dimming_and_settings_render(self):
        dd = CustomDropdown(["720p (1280x720)", "1080p (1920x1080)"])
        dd.setText("720p (1280x720)")
        self.assertIsNone(dd.graphicsEffect())

        dd.setEnabled(False)
        dd.set_opacity(0.35)
        self.assertIsNone(dd.graphicsEffect())
        self.assertEqual(dd.cursor().shape(), Qt.ArrowCursor)
        qss_dim = dd.styleSheet()
        self.assertIn("QPushButton:disabled", qss_dim)
        self.assertNotIn("color: #d4d4d4;", qss_dim.split("QPushButton:disabled")[0])
        self.assertIn("#606060", qss_dim)  # #d4d4d4 blended at 0.35 toward #222222

        # Opening popup while disabled is blocked
        with patch("gui.widgets.buttons.QFrame") as mock_frame:
            from PySide6.QtGui import QMouseEvent
            ev = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(10, 10), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            dd.mousePressEvent(ev)
            mock_frame.assert_not_called()

        dd.setEnabled(True)
        dd.set_opacity(1.0)
        self.assertEqual(dd.cursor().shape(), Qt.PointingHandCursor)
        self.assertIn("color: #d4d4d4;", dd.styleSheet().split("QPushButton:disabled")[0])
        dd.deleteLater()

        # Verify in real SettingsDialog DaVinci tab & capture PNG for visual review
        tmp_dir = Path(tempfile.mkdtemp(prefix="bw_e3_dd_"))
        engine, _ = _make_mock_engine(tmp_dir, extra_prefs={"resolve_render_timeline_proxy": False})
        dlg = SettingsDialog(engine, None)
        dlg._ensure_page_built(SettingsDialog.TAB_DAVINCI)
        dlg.category_list.setCurrentRow(SettingsDialog.TAB_DAVINCI)
        dlg.resize(920, 680)
        dlg.show()
        _APP.processEvents()

        self.assertFalse(dlg.dropdown_proxy_res.isEnabled())
        self.assertFalse(dlg.dropdown_proxy_codec.isEnabled())
        self.assertAlmostEqual(dlg.dropdown_proxy_res._opacity, 0.35, places=2)
        self.assertAlmostEqual(dlg.dropdown_proxy_codec._opacity, 0.35, places=2)
        self.assertIn("#606060", dlg.dropdown_proxy_res.styleSheet())
        self.assertIn("#606060", dlg.dropdown_proxy_codec.styleSheet())
        self.assertEqual(dlg.findChildren(QGraphicsOpacityEffect), [])

        art_dir = os.path.join(_REPO_ROOT, "tests", "artifacts")
        os.makedirs(art_dir, exist_ok=True)
        png_path = os.path.join(art_dir, "e3_settings_davinci_disabled_dropdowns.png")
        self.assertTrue(dlg.grab().save(png_path))

        # Toggling proxy ON restores opacity=1.0 and enabled=True
        dlg.tgl_resolve_render_timeline_proxy.setChecked(True, animated=False)
        if hasattr(dlg, "_proxy_opts_anim"):
            dlg._proxy_opts_anim.setCurrentTime(dlg._proxy_opts_anim.duration())
            dlg._proxy_opts_anim.stop()
            dlg._apply_proxy_options_opacity(1.0)
        _APP.processEvents()
        self.assertTrue(dlg.dropdown_proxy_res.isEnabled())
        self.assertTrue(dlg.dropdown_proxy_codec.isEnabled())
        self.assertAlmostEqual(dlg.dropdown_proxy_res._opacity, 1.0, places=2)

        dlg._initial_state = dlg._get_current_state_dict()
        dlg.close()
        dlg.deleteLater()

    # ------------------------------------------------------------------
    # 3. #015 / Decision 3A: Default Red (Violet) Remove + .bws persistence
    # ------------------------------------------------------------------
    def test_03_default_red_remove_bws_roundtrip_and_legacy_compat(self):
        # 3a. Default settings include Violet
        self.assertEqual(config.DEFAULT_SETTINGS.get("auto_cut_colors"), ["Violet"])

        tmp_dir = Path(tempfile.mkdtemp(prefix="bw_e3_red_"))
        # Simulate user previously turning off Violet in an older session, then running NEW analysis
        win, engine, store = self._make_main_win(tmp_dir, extra_prefs={"auto_cut_colors": []})
        try:
            words = [
                {"id": 0, "text": "Hello", "start": 0.1, "end": 0.5, "status": None, "meta_asr_version": 2},
                {"id": 1, "text": "uh", "start": 0.6, "end": 0.9, "status": "bad", "algo_status": "bad"},
                {"id": 2, "text": "world", "start": 1.0, "end": 1.4, "status": None},
            ]
            win._transcription_source = {"source_type": "file", "timeline_name": "clip.mp4", "source_files": ["clip.mp4"]}
            win._on_analysis_finished(copy.deepcopy(words), [])
            _APP.processEvents()

            # New project MUST start with ["Violet"], Assembly toggle ON, Legend Remove ON, and Red word cut!
            self.assertIn("Violet", store.get("auto_cut_colors", []))
            self.assertTrue(win.color_cut_buttons["Violet"].isChecked())
            self.assertTrue(win.is_color_cut("bad"))
            self.assertTrue(win.is_color_cut("Violet"))

            # Verify Colors panel legend checkbox for Red (Violet) is checked
            legend_cbs = []
            for i in range(win.legend_layout.count()):
                row_w = win.legend_layout.itemAt(i).widget()
                if row_w is not None:
                    legend_cbs.extend(row_w.findChildren(QCheckBox))
            self.assertTrue(len(legend_cbs) >= 1)
            self.assertTrue(legend_cbs[0].isChecked())

            # Capture English PNG of Colors panel + Editor with Red Remove checked
            if hasattr(win, "_panel_right") and not win._panel_right.isVisible():
                win._toggle_activity("main_panel")
            if hasattr(win, "btn_nav_colors"):
                win._toggle_activity("colors")
            _APP.processEvents()
            art_dir = os.path.join(_REPO_ROOT, "tests", "artifacts")
            os.makedirs(art_dir, exist_ok=True)
            png_colors = os.path.join(art_dir, "e3_colors_panel_red_remove_default.png")
            self.assertTrue(win.grab().save(png_colors))

            # User manually unchecks Red Remove -> packet captures []
            legend_cbs[0].setChecked(False)
            _APP.processEvents()
            self.assertFalse(win.color_cut_buttons["Violet"].isChecked())
            self.assertEqual(store.get("auto_cut_colors"), [])
            packet_unchecked = win._build_data_packet()
            self.assertEqual(packet_unchecked.get("auto_cut_colors"), [])

            # Fast Silence new project also resets to default ["Violet"]
            win._on_fs_finished(copy.deepcopy(words), [])
            _APP.processEvents()
            self.assertIn("Violet", store.get("auto_cut_colors", []))
            self.assertTrue(win.color_cut_buttons["Violet"].isChecked())

            # 3b. save_bws / load_bws roundtrip preserves explicit [] AND ["Violet", "Navy"]
            bws_eng = AudioEngine(engine.os_doc, None)
            bws_unchecked = str(tmp_dir / "unchecked.bws")
            bws_eng.save_bws(bws_unchecked, packet_unchecked)
            with zipfile.ZipFile(bws_unchecked, "r") as zf:
                pj = json.loads(zf.read("project.json").decode("utf-8"))
                self.assertEqual(pj.get("auto_cut_colors"), [])
            loaded_state, _, _ = bws_eng.load_bws(bws_unchecked)
            self.assertEqual(loaded_state.get("auto_cut_colors"), [])

            # Apply imported project with [] -> Red Remove becomes UNCHECKED
            win._apply_imported_project(loaded_state, {"bws_extras": None, "missing_media": [], "target_name": ""})
            _APP.processEvents()
            self.assertEqual(store.get("auto_cut_colors"), [])
            self.assertFalse(win.color_cut_buttons["Violet"].isChecked())
            self.assertFalse(win.is_color_cut("bad"))

            # Save & load with ["Violet", "Navy"] -> restores ["Violet", "Navy"]
            packet_checked = copy.deepcopy(packet_unchecked)
            packet_checked["auto_cut_colors"] = ["Violet", "Navy"]
            bws_checked = str(tmp_dir / "checked.bws")
            bws_eng.save_bws(bws_checked, packet_checked)
            loaded_checked, _, _ = bws_eng.load_bws(bws_checked)
            self.assertEqual(loaded_checked.get("auto_cut_colors"), ["Violet", "Navy"])
            win._apply_imported_project(loaded_checked, {"bws_extras": None, "missing_media": [], "target_name": ""})
            _APP.processEvents()
            self.assertTrue(win.color_cut_buttons["Violet"].isChecked())
            self.assertTrue(win.color_cut_buttons["Navy"].isChecked())

            # 3c. Legacy <4.2.1 .bws WITHOUT auto_cut_colors in project.json -> MUST load as [] (Red OFF!)
            bws_legacy = str(tmp_dir / "legacy_420.bws")
            legacy_pj = {
                "version": "4.2.0",
                "words_data": copy.deepcopy(words),
                "chapters": [{"name": "Original", "words": copy.deepcopy(words)}],
            }
            with zipfile.ZipFile(bws_legacy, "w") as zf:
                zf.writestr("project.json", json.dumps(legacy_pj))
            legacy_state, _, _ = bws_eng.load_bws(bws_legacy)
            self.assertEqual(legacy_state.get("auto_cut_colors"), [])
            win._apply_imported_project(legacy_state, {"bws_extras": None, "missing_media": [], "target_name": ""})
            _APP.processEvents()
            self.assertEqual(store.get("auto_cut_colors"), [])
            self.assertFalse(win.color_cut_buttons["Violet"].isChecked())
            self.assertFalse(win.is_color_cut("bad"))
        finally:
            self._cleanup_win(win)

    # ------------------------------------------------------------------
    # 4. HF-13, HF-14, HF-16, HF-17 polish
    # ------------------------------------------------------------------
    def test_04_hf13_instant_page1_and_nonblocking_waveform_retire(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="bw_e3_hf13_"))
        win, engine, _ = self._make_main_win(tmp_dir)
        try:
            # 4a. _on_start_analysis switches to Page 1 & calls repaint() BEFORE _reset_session_media_state
            win.current_source_type = "resolve"
            win.combo_tl_0.options_list = ["Timeline 1"]
            win.combo_tl_0.setText("Timeline 1")
            win._combo_lang.setText("English")
            engine.resolve_handler.is_connected.return_value = True

            call_order = []
            orig_go = win.go_to_page
            orig_repaint = win.repaint
            orig_reset = win._reset_session_media_state

            def _rec_go(idx):
                call_order.append(("go_to_page", idx))
                return orig_go(idx)

            def _rec_repaint():
                call_order.append(("repaint", win._stack.currentIndex()))
                return orig_repaint()

            def _rec_reset(**kw):
                call_order.append(("reset_session", win._stack.currentIndex()))
                return orig_reset(**kw)

            with patch.object(win, "go_to_page", side_effect=_rec_go), \
                 patch.object(win, "repaint", side_effect=_rec_repaint), \
                 patch.object(win, "_reset_session_media_state", side_effect=_rec_reset), \
                 patch("gui.main_window.AnalysisWorker") as mock_aw:
                mock_aw.return_value = MagicMock()
                win._on_start_analysis()
                # Before singleShot(0) runs, Page 1 + repaint already happened, reset has NOT run yet!
                self.assertEqual(call_order, [("go_to_page", 1), ("repaint", 1)])
                _APP.processEvents()
                self.assertIn(("reset_session", 1), call_order)

            # 4b. _on_fast_silence also paints Page 1 BEFORE save_preferences / _reset_session_media_state
            win.go_to_page(0)
            call_order.clear()
            win.combo_tl_1.options_list = ["Timeline 1"]
            win.combo_tl_1.setText("Timeline 1")
            with patch.object(win, "go_to_page", side_effect=_rec_go), \
                 patch.object(win, "repaint", side_effect=_rec_repaint), \
                 patch.object(win, "_reset_session_media_state", side_effect=_rec_reset), \
                 patch("gui.main_window.AnalysisWorker") as mock_aw:
                mock_aw.return_value = MagicMock()
                win._on_fast_silence()
                self.assertEqual(call_order, [("go_to_page", 1), ("repaint", 1)])
                _APP.processEvents()
                self.assertIn(("reset_session", 1), call_order)

            # 4c. WaveformTimelineWidget.reset_view_for_new_session retires running worker without .wait()
            wt = WaveformTimelineWidget()
            fake_worker = MagicMock()
            fake_worker.isRunning.return_value = True
            wt._worker = fake_worker
            wt.reset_view_for_new_session()
            fake_worker.requestInterruption.assert_called_once()
            fake_worker.wait.assert_not_called()
            self.assertIsNone(wt._worker)
            self.assertIn(fake_worker, wt._retiring_workers)
            wt.deleteLater()
        finally:
            self._cleanup_win(win)

    def test_05_hf14_idle_settings_preload_guards(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="bw_e3_hf14_"))
        win, engine, _ = self._make_main_win(tmp_dir)
        try:
            # Before showEvent: _settings_dialog is None and timer not scheduled
            self.assertIsNone(getattr(win, "_settings_dialog", None))
            self.assertFalse(getattr(win, "_settings_preload_scheduled", False))

            # showEvent schedules ~1s timer without creating winId on SettingsDialog
            win.show()
            _APP.processEvents()
            self.assertTrue(win._settings_preload_scheduled)
            self.assertIsNotNone(win._settings_preload_timer)

            # If AI analysis is active, _start_idle_settings_preload defers instead of building
            win._live_transcribing_prev = getattr(win, "_is_live_transcribing", False)
            win._is_live_transcribing = True
            win._start_idle_settings_preload()
            self.assertIsNone(getattr(win, "_settings_dialog", None))
            win._is_live_transcribing = False

            # When idle, _preload_settings(incremental=True) creates hidden dialog (zero show / winId / UpdateCheckThread / CoreAudio scan)
            with patch("gui.dialogs.settings_dialog.UpdateCheckThread") as mock_uct, \
                 patch("PySide6.QtMultimedia.QMediaDevices.audioOutputs", side_effect=AssertionError("Must not scan CoreAudio during preload!")):
                win._preload_settings(incremental=True)
                self.assertIsNotNone(win._settings_dialog)
                self.assertFalse(win._settings_dialog.isVisible())
                self.assertFalse(win._settings_dialog.testAttribute(Qt.WA_WState_Created))
                # Step through incremental preload ticks
                for _ in range(12):
                    QApplication.processEvents()
                    if len(getattr(win._settings_dialog, "_built_pages", set())) >= win._settings_dialog.category_list.count():
                        break
                    import time
                    time.sleep(0.04)
                mock_uct.assert_not_called()
        finally:
            self._cleanup_win(win)

    def test_06_hf16_macos_scale_and_nested_updates_and_hf17_icon_signing(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="bw_e3_hf16_"))
        # HF-16a: macOS non-fullscreen Settings rebuilds MainWindow immediately (never sets _pending_scale_rebuild)
        engine, _ = _make_mock_engine(tmp_dir)
        mock_mw = MagicMock()
        mock_mw.rebuild_ui_for_scale = MagicMock()
        mock_mw._pending_scale_rebuild = False

        dlg = SettingsDialog(engine, None)
        dlg._main_window = mock_mw
        dlg._is_mac = True
        dlg.isFullScreen = MagicMock(return_value=False)
        try:
            dlg._apply_live_ui_scale("manual", 115)
            mock_mw.rebuild_ui_for_scale.assert_called_once()
            self.assertFalse(mock_mw._pending_scale_rebuild)

            # HF-16b: Nested _build_ui / _set_view_mode inside rebuild_ui_for_scale must NOT re-enable updates early
            observed_updates_inside = []
            orig_set_vm = dlg._set_view_mode

            def _wrapped_set_vm(mode):
                observed_updates_inside.append(("before_vm", dlg.updatesEnabled()))
                orig_set_vm(mode)
                observed_updates_inside.append(("after_vm", dlg.updatesEnabled()))

            with patch.object(dlg, "_set_view_mode", side_effect=_wrapped_set_vm):
                dlg.rebuild_ui_for_scale()
            self.assertEqual(observed_updates_inside, [("before_vm", False), ("after_vm", False)])
            self.assertTrue(dlg.updatesEnabled())

            # HF-16c: BadWordsGUI.rebuild_ui_for_scale invokes layout().activate() & repaint()
            mw_src = inspect.getsource(__import__("gui.main_window", fromlist=["BadWordsGUI"]).BadWordsGUI.rebuild_ui_for_scale)
            self.assertIn("layout().activate()", mw_src)
            self.assertIn("self.repaint()", mw_src)
        finally:
            config.apply_ui_scaling(mode="auto", pct=None)
            dlg.close()
            dlg.deleteLater()

        # HF-17: Never overwrite Apple Developer ID; ad-hoc re-sign ONLY Signature=adhoc/unsigned; never killall Dock
        bundle = tmp_dir / "Applications" / "BadWords.app"
        res_dir = bundle / "Contents" / "Resources"
        res_dir.mkdir(parents=True, exist_ok=True)
        (res_dir / "icon.icns").write_bytes(b"OLD")
        src_icns = tmp_dir / "src_icon.icns"
        src_icns.write_bytes(b"NEW_ICNS_DATA")

        # Case A: Developer ID signed bundle -> MUST NOT run codesign --sign -
        cmds_dev_id = []
        def _fake_run_dev(cmd, **kw):
            cmds_dev_id.append(cmd)
            m = MagicMock()
            m.returncode = 0
            m.stdout = ""
            m.stderr = "Identifier=com.badwords.app\nAuthority=Developer ID Application: Szymon Wolarz (TEAMID)\n"
            return m

        with patch("gui.utils.platform.system", return_value="Darwin"), \
             patch("gui.utils.os.path.expanduser", return_value=str(tmp_dir)), \
             patch("gui.utils.os.path.isfile", side_effect=lambda p: str(p).endswith(".icns")), \
             patch("gui.utils._notify_macos_filesystem_changed") as mock_note, \
             patch("gui.utils.set_macos_runtime_icon") as mock_runtime, \
             patch("subprocess.run", side_effect=_fake_run_dev):
            # Point target_icns to real file
            with patch("builtins.next", return_value=str(src_icns)):
                update_macos_bundle_icon("white")
        mock_runtime.assert_not_called()  # Must ONLY run on Qt main thread
        mock_note.assert_called_once_with(str(bundle))
        self.assertEqual((res_dir / "icon.icns").read_bytes(), b"NEW_ICNS_DATA")
        self.assertFalse(any(c[0] == "codesign" and "--sign" in c for c in cmds_dev_id))
        self.assertFalse(any("killall" in c for c in cmds_dev_id))

        # Case B: Signature=adhoc bundle -> MUST re-sign ad-hoc with timeout <= 5
        cmds_adhoc = []
        def _fake_run_adhoc(cmd, **kw):
            cmds_adhoc.append((cmd, kw.get("timeout")))
            m = MagicMock()
            m.returncode = 0
            m.stdout = ""
            m.stderr = "Identifier=com.badwords.app\nSignature=adhoc\n"
            return m

        with patch("gui.utils.platform.system", return_value="Darwin"), \
             patch("gui.utils.os.path.expanduser", return_value=str(tmp_dir)), \
             patch("gui.utils._notify_macos_filesystem_changed"), \
             patch("gui.utils.set_macos_runtime_icon"), \
             patch("subprocess.run", side_effect=_fake_run_adhoc), \
             patch("builtins.next", return_value=str(src_icns)):
            update_macos_bundle_icon("white")
        self.assertTrue(any(c[0] == "codesign" and "--sign" in c and "-" in c and (t is not None and t <= 5) for c, t in cmds_adhoc))
        self.assertIn("app_icon", config.RESTART_REQUIRED_KEYS)


if __name__ == "__main__":
    unittest.main()
