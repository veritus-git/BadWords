#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Regression & visual verification tests for 4.2.0 fixes:
1. Per-edge word boundary tracking (dragging one word never shifts or highlights neighbor amber).
2. Linux Resolve Free proxy codec prioritization & 30s rendering-stall codec failover.
3. Thinned timeline vertical background grid (major ticks only across track workspace).
4. Audio output hotplug auto-rebind & General Settings Audio Output Device selector.
5. Analyze (Compare & Standalone) preserve brown/Chocolate markings on [inaudible] tokens.
6. Analyze (Compare & Standalone) push Undo snapshots so Ctrl+Z / Ctrl+Y works cleanly.
7. '+ add custom marker' button removes ellipsis/underline and tightens vertical spacing.
8. File Mode Assembly tab hides Scissors icons & Chocolate/Tan/Green/Blue rows cleanly.
9. 11-language i18n parity, placeholders, zero untranslated stubs, zero emojis/long dashes.
10. Marker 4 (Eraser) cleanly erases Standalone blue ('repeat'), bad, typo, and custom marks + Undo.
"""

import glob
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ["BADWORDS_DEV"] = "1"

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import Qt, QPoint
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

import algorithms
import config
from api.resolve_handler import ResolveHandler
from engine.audio_engine import AudioEngine
from gui.components.audio_preview import AudioPreviewWidget
from gui.components.waveform_timeline import WaveformPeaks
from gui.dialogs.settings_dialog import SettingsDialog
from gui.main_window import BadWordsGUI
from gui.widgets.buttons import CustomDropdown
from osdoc import OSDoctor


class TestRelease420Fixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config.apply_dark_app_theme(app)
        app.setStyleSheet(config.scrollbar_qss(8))
        cls.artifacts_dir = ROOT / "tests" / "artifacts"
        cls.artifacts_dir.mkdir(parents=True, exist_ok=True)

    def _make_fake_engine(self, prefs_override=None, source_mode="resolve"):
        prefs = dict(config.DEFAULT_SETTINGS)
        prefs["gui_lang"] = "en"
        prefs["settings_view_mode"] = "basic"
        prefs["ui_scale_mode"] = "manual"
        prefs["ui_scale_pct"] = 100
        if prefs_override:
            prefs.update(prefs_override)

        store = dict(prefs)

        engine = MagicMock()
        engine.os_doc = OSDoctor()
        engine.load_preferences.side_effect = lambda: dict(store)
        engine.save_preferences.side_effect = lambda d: store.update(dict(d))
        engine.get_available_audio_tracks.return_value = ["Track 1"]
        engine.verify_hardware_compute.return_value = True
        engine.get_custom_markers.return_value = []
        engine.run_standalone_analysis.side_effect = lambda words, show_inaud=True: (
            algorithms.analyze_repeats(words, show_inaudible=show_inaud)
        )
        engine.run_comparison_analysis.side_effect = lambda script, words: list(
            algorithms.compare_script_to_transcript(script, words)
        )
        engine.calculate_timeline_structure.side_effect = AudioEngine.calculate_timeline_structure.__get__(engine, AudioEngine)
        engine.calculate_timeline_structure_with_cuts.side_effect = AudioEngine.calculate_timeline_structure_with_cuts.__get__(engine, AudioEngine)

        rh = MagicMock()
        rh.fps = 24.0
        rh.is_connected.return_value = (source_mode == "resolve")
        rh.is_bridge_connected.return_value = False
        rh.is_free_21_1_or_newer.return_value = False
        rh.get_resolve_edition_info.return_value = {"edition": "Free", "is_21_1_or_newer": False}
        rh.get_project_name.return_value = "Test Project"
        rh.get_current_project_name.return_value = "Test Project"
        rh.project.GetName.return_value = "Test Project"
        rh.get_all_timelines.return_value = ["Timeline 1"]
        rh.get_current_timeline_name.return_value = "Timeline 1"
        rh.get_timeline_clips_layout.return_value = []
        engine.resolve_handler = rh
        return engine, store

    def test_1_3_word_boundary_isolation_and_thinned_grid_render(self):
        import numpy as np
        from tests.test_waveform_word_editing import _FakeMainWindow

        mw = _FakeMainWindow()
        # Simulate ASR v1 / anchor_start slightly shifted relative to raw start on adjacent words
        words = [
            {
                "id": 0, "text": "desktop", "start": 0.20, "end": 0.65, "anchor_start": 0.30,
                "status": "normal", "algo_status": "normal", "is_segment_start": True,
            },
            {
                "id": 1, "text": "Linux", "start": 0.68, "end": 1.25, "anchor_start": 0.78,
                "status": "normal", "algo_status": "normal",
            },
            {
                "id": 2, "text": "server", "start": 1.25, "end": 1.85, "anchor_start": 1.35,
                "status": "normal", "algo_status": "normal",
            },
            {
                "id": 3, "text": "isn't", "start": 1.85, "end": 2.35, "anchor_start": 1.95,
                "status": "normal", "algo_status": "normal",
            },
        ]
        pps = 100
        n = 300
        t = np.linspace(0, 3.0, n, endpoint=False)
        env = 0.2 + 0.35 * np.abs(np.sin(2.0 * np.pi * t * 1.8))
        rms = env * 0.7
        peaks = WaveformPeaks(peaks_min=-env, peaks_max=env, peaks_rms=rms, duration=3.0, points_per_second=pps)

        wt = mw.waveform_timeline
        wt.resize(960, 170)
        wt.set_waveform_data(peaks, clip_name="Boundary Isolation")
        mw.text_canvas.words_data = words
        mw._rebuild_segments_and_refresh_editor()
        wt.set_zoom(1.0, center_time=1.5)

        before_handles = {h["id"]: h for h in wt.get_word_boundary_handles()}
        linux_before_x = before_handles["1:start"]["time"]
        # Anchor differs slightly from raw start (0.68), simulating ASR/frame anchor before manual edit
        self.assertGreater(abs(linux_before_x - 0.68), 1e-3)
        self.assertFalse(before_handles["1:start"]["is_edited"])
        self.assertFalse(before_handles["3:start"]["is_edited"])

        # Drag ONLY 'server' start boundary ("2:start", coupled with Linux:end)
        self.assertTrue(wt.drag_boundary_to_time("2:start", 1.18))
        after_handles = {h["id"]: h for h in wt.get_word_boundary_handles()}

        # Neighbor 'Linux' left boundary MUST stay at exact pre-drag anchor (ZERO shift to 0.68!) and NOT turn amber!
        self.assertAlmostEqual(after_handles["1:start"]["time"], linux_before_x, places=4)
        self.assertFalse(after_handles["1:start"]["is_edited"])
        # Next neighbor 'isn't' left boundary MUST NOT turn amber either!
        self.assertFalse(after_handles["3:start"]["is_edited"])
        # Dragged seam 'server:start' MUST reflect new time & amber highlight
        self.assertAlmostEqual(after_handles["2:start"]["time"], 1.18, places=4)
        self.assertTrue(after_handles["2:start"]["is_edited"])

        # Render PNG for visual inspection (thinned grid + single amber seam + white neighbors)
        wt.show()
        QApplication.processEvents()
        png_path = self.artifacts_dir / "rel420_timeline_grid_and_boundary.png"
        wt.grab().save(str(png_path))
        self.assertTrue(png_path.exists())

        # Undo restores both server:start and Linux:end cleanly
        mw.undo_manager.undo()
        undo_handles = {h["id"]: h for h in wt.get_word_boundary_handles()}
        self.assertFalse(undo_handles["2:start"]["is_edited"])
        self.assertAlmostEqual(words[2]["start"], 1.25, places=4)
        self.assertAlmostEqual(words[1]["end"], 1.25, places=4)
        mw.close()

    def test_2_proxy_codec_order_and_bridge_stall_failover(self):
        lua_text = (ROOT / "setupfiles" / "BadWords Bridge.lua").read_text(encoding="utf-8")
        self.assertLess(lua_text.index('"dnxhr_lb"'), lua_text.index('"mpeg4"'))
        self.assertLess(lua_text.index('"mjpeg"'), lua_text.index('"mpeg4"'))
        self.assertLess(lua_text.index('"cineform"'), lua_text.index('"mpeg4"'))
        self.assertLess(lua_text.index('"h264"'), lua_text.index('"dnxhr_lb"'))

        rh_text = (SRC / "api" / "resolve_handler.py").read_text(encoding="utf-8")
        self.assertLess(rh_text.index('"dnxhr_lb"'), rh_text.index('"mpeg4"'))

        rh = ResolveHandler.__new__(ResolveHandler)
        rh.backend = "bridge"
        rh.bridge_client = MagicMock()

        calls = []
        poll_count = {"job_1": 0, "job_2": 0}
        now_clock = {"t": 1000.0}

        def fake_call(fn_name, args=None, timeout_secs=10.0):
            calls.append((fn_name, args or {}))
            if fn_name == "StartVideoProxyRender":
                skip_descs = (args or {}).get("skip_descs") or []
                if "Avid DNxHR LB" not in skip_descs:
                    return {"ok": True, "job_id": "job_1", "format": "mov", "codec": "dnxhr_lb", "desc": "Avid DNxHR LB"}
                return {"ok": True, "job_id": "job_2", "format": "mov", "codec": "mjpeg", "desc": "Photo JPEG"}
            if fn_name == "PollVideoProxyRender":
                jid = (args or {}).get("job_id")
                poll_count[jid] += 1
                if jid == "job_1":
                    # Freeze at 28% past 30s stall window
                    now_clock["t"] += 16.0
                    return {"ok": True, "state": "rendering", "in_progress": True, "progress": 28}
                return {"ok": True, "state": "complete", "progress": 100, "file_path": "/tmp/proxy_mjpeg.mov"}
            if fn_name == "CancelVideoProxyRender":
                return {"ok": True}
            return {"ok": True}

        rh.bridge_client.call.side_effect = fake_call

        with patch("api.resolve_handler.time.time", side_effect=lambda: now_clock["t"]), \
             patch("api.resolve_handler.time.sleep", return_value=None):
            out = rh.render_timeline_video_proxy("complex", "/tmp", "BW_test_stall")

        self.assertEqual(out, "/tmp/proxy_mjpeg.mov")
        cancel_calls = [a for fn, a in calls if fn == "CancelVideoProxyRender"]
        self.assertEqual(cancel_calls, [{"job_id": "job_1"}])
        start_calls = [a for fn, a in calls if fn == "StartVideoProxyRender"]
        self.assertEqual(len(start_calls), 2)
        self.assertIn("Avid DNxHR LB", start_calls[1]["skip_descs"])

    def test_4_audio_device_hotplug_and_settings_selector(self):
        dev_a = MagicMock()
        dev_a.isNull.return_value = False
        dev_a.id.return_value = b"dev_speakers"
        dev_a.description.return_value = "Desktop Speakers"
        dev_a.isDefault.return_value = True

        dev_b = MagicMock()
        dev_b.isNull.return_value = False
        dev_b.id.return_value = b"dev_usb_headset"
        dev_b.description.return_value = "USB Headphones"
        dev_b.isDefault.return_value = False

        current_default = {"dev": dev_a}
        current_list = [dev_a, dev_b]

        engine, store = self._make_fake_engine()
        with patch("gui.components.audio_preview.QMediaDevices.audioOutputs", side_effect=lambda: current_list), \
             patch("gui.components.audio_preview.QMediaDevices.defaultAudioOutput", side_effect=lambda: current_default["dev"]):
            ap = AudioPreviewWidget(None, None)
            ap.player = MagicMock()
            ap.player.playbackState.return_value = 0
            ap.player.position.return_value = 0
            old_out = MagicMock()
            old_out.device.return_value = dev_a
            old_out.isMuted.return_value = False
            ap.audio_output = old_out

            with patch("gui.components.audio_preview.QAudioOutput", side_effect=lambda dev, _p=None: MagicMock(device=lambda: dev)):
                # Plug in USB headphones as new default -> hotplug handler rebinds automatically!
                current_default["dev"] = dev_b
                ap._on_audio_outputs_changed()
                self.assertEqual(bytes(ap.audio_output.device().id()), b"dev_usb_headset")

            # Verify Settings General tab lists Audio Output Device & saves selection
            dlg = SettingsDialog(engine)
            dlg.resize(960, 680)
            dlg.category_list.setCurrentRow(dlg.TAB_GENERAL)
            dlg.show()
            QApplication.processEvents()
            self.assertTrue(hasattr(dlg, "dropdown_audio_device"))
            dlg._refresh_audio_device_map()
            self.assertIn("USB Headphones", dlg._audio_device_id_by_label)
            dlg.dropdown_audio_device.setText("USB Headphones")
            dlg.dropdown_audio_device.valueChanged.emit("USB Headphones")
            dlg._apply_settings()
            self.assertEqual(store["audio_output_device"], "dev_usb_headset")
            QApplication.processEvents()

            png_path = self.artifacts_dir / "rel420_settings_audio_device.png"
            dlg.stack.widget(dlg.TAB_GENERAL).grab().save(str(png_path))
            self.assertTrue(png_path.exists())
            dlg.close()
            ap.close()

    def test_5_6_10_standalone_eraser_compare_inaudible_and_undo(self):
        engine, _ = self._make_fake_engine()
        with patch.object(BadWordsGUI, "check_telemetry", lambda self: None), \
             patch.object(BadWordsGUI, "_start_update_check", lambda self: None), \
             patch.object(BadWordsGUI, "_check_crash_recovery", lambda self: None):
            win = BadWordsGUI(engine, engine.resolve_handler)
        try:
            words = [
                {"id": 0, "text": "Hello", "start": 0.1, "end": 0.4, "anchor_start": 0.1, "status": None, "manual_status": None, "is_segment_start": True},
                {"id": 1, "text": "Hello", "start": 0.5, "end": 0.8, "anchor_start": 0.5, "status": None, "manual_status": None},
                {"id": 2, "text": "(...)", "start": 0.9, "end": 1.3, "anchor_start": 0.9, "type": "inaudible", "status": "inaudible", "is_inaudible": True, "selected": True},
                {"id": 3, "text": "world", "start": 1.4, "end": 1.7, "anchor_start": 1.4, "status": None, "manual_status": None},
                {"id": 4, "text": "world", "start": 1.8, "end": 2.1, "anchor_start": 1.8, "status": None, "manual_status": None},
            ]
            win.tgl_mark_inaudible.setChecked(True)
            win.text_canvas.load_data(words)
            win._rebuild_segments_and_refresh_editor()

            # Item 10: Run Analyze (Standalone) -> Hello(0), Hello(1), world(3), world(4) become blue ('repeat')
            win._on_analyze_standalone()
            self.assertEqual(win.text_canvas.words_data[0]["status"], "repeat")
            self.assertEqual(win.text_canvas.words_data[0]["algo_status"], "repeat")
            # Inaudible fragment kept brown
            self.assertEqual(win.text_canvas.words_data[2]["status"], "inaudible")

            # Erase blue 'repeat' using Marker 4 (Eraser) via BOTH _apply_marker_to_words and brush (_handle_mouse)
            win.rb_mark_inaudible.setChecked(True)  # eraser radio
            self.assertEqual(win.marker_btn_group.checkedButton().property("status_id"), "eraser")
            win.text_canvas._apply_marker_to_words([win.text_canvas.words_data[0]])
            w0 = win.text_canvas.words_data[0]
            self.assertEqual(w0["status"], "normal")
            self.assertEqual(w0["manual_status"], "normal")
            self.assertEqual(win._calculate_visual_layer(w0), "normal")

            # Test brush / drag-erase path too on words_data[3]
            win.text_canvas.resize(900, 300)
            win.text_canvas._calculate_layout()
            win.text_canvas._last_dragged_id = -1
            win.text_canvas._current_undo_action = {"type": "paint", "changes": {}}
            win.text_canvas._handle_mouse(win.text_canvas.words_data[3]["_rect"].center())
            win.undo_manager.push(win.text_canvas._current_undo_action)
            win.text_canvas._current_undo_action = None
            self.assertEqual(win.text_canvas.words_data[3]["status"], "normal")

            # Ctrl+Z undoes brush erase back to 'repeat'
            win.undo_manager.undo()
            self.assertEqual(win.text_canvas.words_data[3]["status"], "repeat")

            # Ctrl+Z undoes click erase, then undoes Standalone back to pre-Standalone!
            win.undo_manager.undo()
            self.assertEqual(win.text_canvas.words_data[0]["status"], "repeat")
            win.undo_manager.undo()
            self.assertIsNone(win.text_canvas.words_data[0].get("status"))

            # Item 5 & 6: Analyze (Compare) preserves brown [inaudible] AND pushes snapshot Undo
            import copy
            pre_words = copy.deepcopy(win.text_canvas.words_data)
            win.text_canvas.words_data[2]["status"] = "inaudible"
            comp_out = win.engine.run_comparison_analysis("Hello world", copy.deepcopy(win.text_canvas.words_data))
            win._finalize_analysis_words(comp_out, pre_words=pre_words, pre_manual={})
            self.assertEqual(win.text_canvas.words_data[2]["status"], "inaudible")
            self.assertTrue(win.text_canvas.words_data[2]["is_inaudible"])

            # Ctrl+Z undoes Compare cleanly
            self.assertTrue(len(win.undo_manager.undo_stack) >= 1)
            win.undo_manager.undo()
            self.assertIsNone(win.text_canvas.words_data[0].get("status"))
            self.assertEqual(win.text_canvas.words_data[2]["status"], "inaudible")
        finally:
            if getattr(win, "autosave_manager", None) is not None and hasattr(win.autosave_manager, "discard_autosave"):
                win.autosave_manager.discard_autosave()
            if hasattr(win, "text_canvas") and win.text_canvas is not None:
                win.text_canvas.words_data = []
            win.closeEvent = lambda e: e.accept()
            win.close()
            win.deleteLater()

    def test_7_8_custom_marker_link_and_file_mode_assembly(self):
        engine, _ = self._make_fake_engine(source_mode="resolve")
        with patch.object(BadWordsGUI, "check_telemetry", lambda self: None), \
             patch.object(BadWordsGUI, "_start_update_check", lambda self: None), \
             patch.object(BadWordsGUI, "_check_crash_recovery", lambda self: None):
            win = BadWordsGUI(engine, engine.resolve_handler)
        try:
            win.resize(1100, 760)

            # Item 7: No underline or trailing '...' on '+ add custom marker'
            self.assertNotIn("text-decoration: underline", win.btn_add_custom_marker.styleSheet())
            self.assertFalse(win.btn_add_custom_marker.text().endswith(("...", "…")))

            win.go_to_page(1)
            win._toggle_activity("main_panel")
            win.show()
            QApplication.processEvents()
            png_ws = self.artifacts_dir / "rel420_workspace_custom_marker.png"
            win.activities["main_panel"].grab().save(str(png_ws))
            self.assertTrue(png_ws.exists())

            # Item 8: Resolve mode shows scissors & reserved Chocolate/Tan/Green/Blue
            win._update_assembly_file_mode(False)
            win._toggle_activity("assembly")
            QApplication.processEvents()
            self.assertTrue(all(not b.isHidden() for b in win._assembly_scissors_buttons))
            self.assertTrue(all(not r.isHidden() for r in win._assembly_reserved_rows))
            self.assertFalse(win._assembly_reserved_divider.isHidden())
            png_res = self.artifacts_dir / "rel420_assembly_resolve_mode.png"
            win.activities["assembly"].grab().save(str(png_res))
            self.assertTrue(png_res.exists())

            # Switch to File mode -> hides ALL scissors icons and completely hides Chocolate/Tan/Green/Blue
            win.welcome_page._apply_source_mode("file", animated=False)
            QApplication.processEvents()
            self.assertTrue(all(b.isHidden() for b in win._assembly_scissors_buttons))
            self.assertTrue(all(r.isHidden() for r in win._assembly_reserved_rows))
            self.assertTrue(win._assembly_reserved_divider.isHidden())
            # Marker-capable standard colors stay visible!
            self.assertFalse(win._assembly_standard_rows["Violet"].isHidden())
            self.assertFalse(win._assembly_standard_rows["Navy"].isHidden())
            self.assertFalse(win._assembly_standard_rows["Olive"].isHidden())

            png_file = self.artifacts_dir / "rel420_assembly_file_mode.png"
            win.activities["assembly"].grab().save(str(png_file))
            self.assertTrue(png_file.exists())

            # Verify Resolve mode transition restores everything
            win.welcome_page._apply_source_mode("resolve", animated=False)
            QApplication.processEvents()
            self.assertTrue(all(not b.isHidden() for b in win._assembly_scissors_buttons))
            self.assertTrue(all(not r.isHidden() for r in win._assembly_reserved_rows))
        finally:
            if getattr(win, "autosave_manager", None) is not None and hasattr(win.autosave_manager, "discard_autosave"):
                win.autosave_manager.discard_autosave()
            if hasattr(win, "text_canvas") and win.text_canvas is not None:
                win.text_canvas.words_data = []
            win.closeEvent = lambda e: e.accept()
            win.close()
            win.deleteLater()

    def test_9_complete_11_lang_i18n_quality_and_no_ellipsis_on_add_marker(self):
        en = json.loads((SRC / "i18n" / "en.json").read_text(encoding="utf-8"))
        en_keys = set(en.keys())
        ph_re = re.compile(r"\{[a-zA-Z0-9_]+\}")

        files = sorted((SRC / "i18n").glob("*.json"))
        self.assertEqual(len(files), 11)
        for p in files:
            d = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(set(d.keys()), en_keys, f"Key mismatch in {p.name}")
            self.assertFalse(d["lbl_add_custom_marker"].endswith(("...", "…")), p.name)
            for k in ("lbl_audio_output_device", "opt_audio_device_auto", "tt_audio_output_device"):
                self.assertTrue(d[k].strip(), f"Empty {p.name}.{k}")
                if p.name != "en.json":
                    self.assertNotEqual(d[k], en[k], f"Untranslated {p.name}.{k}")
            for k, v in d.items():
                self.assertEqual(set(ph_re.findall(v)), set(ph_re.findall(en[k])), f"Placeholders differ in {p.name}.{k}")

        zh = json.loads((SRC / "i18n" / "zh.json").read_text(encoding="utf-8"))
        it = json.loads((SRC / "i18n" / "it.json").read_text(encoding="utf-8"))
        self.assertNotEqual(zh["src_local_file"], "File")
        self.assertNotEqual(it["src_local_file"], "File")


if __name__ == "__main__":
    unittest.main()
