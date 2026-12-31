#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: test_point10b_workspace_sidebars_shortcuts.py
ROLE: Regression Tests (Cementing Point 10B)
DESCRIPTION:
Fast unit and offscreen Qt tests for gui.controllers.workspace_controller and
Point 10B decoupling (sidebars, page switching, marker buttons, shortcuts,
InlineWordEditBox/SearchOverlay/GlobalAppFilter isolation, always-on-top,
maximize clamping, and clean focusChanged teardown).
"""

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QCursor, QKeyEvent, QKeySequence, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLineEdit,
    QTextEdit,
    QWidget,
)

import config
from gui.controllers.workspace_controller import (
    WorkspaceController,
    clamp_window_rect_to_screen,
    classify_marker_entries,
    compute_sidebar_layout_order,
    compute_sidebar_panel_width,
    normalize_shortcut_sequence,
)
from gui.dialogs.overlay import GlobalAppFilter
from gui.main_window import (
    BadWordsGUI,
    compute_sidebar_panel_width as mw_compute_sidebar_panel_width,
)
from gui.widgets.buttons import SidebarButton


def _get_app():
    return QApplication.instance() or QApplication([])


def _is_emoji_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or cp in (0xFE0F, 0x200D)
    )


class _FakeOsDoc:
    def __init__(self, tmpdir: str, prefs: dict):
        self.tmpdir = tmpdir
        self.settings = prefs
        self.is_win = True
        self._topmost = False
        self.set_topmost_calls = []

    def get_autosave_dir(self):
        return self.tmpdir

    def get_temp_folder(self):
        return self.tmpdir

    def get_telemetry_pref(self, _key):
        return True

    def is_window_topmost(self, _win_id):
        return self._topmost

    def set_always_on_top(self, win_id, enable):
        self.set_topmost_calls.append((win_id, bool(enable)))
        self._topmost = bool(enable)
        return True

    def get_resolve_installation_info(self):
        return {"installed": False, "path": None}

    def __getattr__(self, name):
        if name.startswith("is_"):
            return False
        return MagicMock(return_value=None)


class _FakeEngine:
    def __init__(self, tmpdir: str, prefs: dict):
        self.prefs = copy.deepcopy(prefs)
        self.os_doc = _FakeOsDoc(tmpdir, self.prefs)
        self.resolve_handler = None
        self.save_calls = 0

    def load_preferences(self):
        return copy.deepcopy(self.prefs)

    def save_preferences(self, new_prefs):
        self.save_calls += 1
        if isinstance(new_prefs, dict):
            self.prefs.update(copy.deepcopy(new_prefs))
            self.os_doc.settings = self.prefs
        return True

    def get_default_fillers(self):
        return []

    def get_system_hardware_info(self):
        return {"gpu": "cpu", "vram_gb": 0, "has_cuda": False}

    def calculate_timeline_structure_with_cuts(self, *_args, **_kwargs):
        return [], []


class TestPoint10BPureHelpers(unittest.TestCase):
    """Qt-free unit tests for workspace_controller pure helpers."""

    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()
        config.init_ui_scaling(cls.app, scale_pct=100, scale_mode="manual")

    def test_reexport_identity(self):
        self.assertIs(mw_compute_sidebar_panel_width, compute_sidebar_panel_width)

    def test_compute_sidebar_panel_width_aspects(self):
        w_16_9 = compute_sidebar_panel_width(1920, 1080, 16.0 / 9.0, content_min_w=240)
        w_16_10 = compute_sidebar_panel_width(1920, 1200, 16.0 / 10.0, content_min_w=240)
        w_ultra = compute_sidebar_panel_width(2560, 1080, 21.0 / 9.0, content_min_w=240)
        w_narrow = compute_sidebar_panel_width(900, 900, 1.0, content_min_w=400)
        self.assertLess(w_16_10, w_16_9)
        self.assertGreaterEqual(w_ultra, w_16_9)
        self.assertLessEqual(w_narrow, int(900 * 0.29))

    def test_compute_sidebar_layout_order_defensive_and_non_mutating(self):
        avail = ["script_analysis", "silence", "fillers", "main_panel", "assembly", "colors"]
        default_right = ["main_panel", "assembly", "colors"]

        left_saved = ["silence", "unknown_x", "silence", "colors"]
        right_saved = ["colors", "assembly", "main_panel", "main_panel", 123]
        left_copy = list(left_saved)
        right_copy = list(right_saved)

        left_out, right_out = compute_sidebar_layout_order(left_saved, right_saved, avail, default_right)
        # Never mutate inputs
        self.assertEqual(left_saved, left_copy)
        self.assertEqual(right_saved, right_copy)
        # Duplicates & unknowns dropped, unassigned placed on default side
        self.assertEqual(left_out, ["silence", "colors", "script_analysis", "fillers"])
        self.assertEqual(right_out, ["assembly", "main_panel"])

        # When both colors and assembly are on the right, colors MUST be after assembly
        left_o2, right_o2 = compute_sidebar_layout_order(
            ["script_analysis"], ["colors", "main_panel", "assembly"], avail, default_right
        )
        self.assertIn("colors", right_o2)
        self.assertIn("assembly", right_o2)
        self.assertGreater(right_o2.index("colors"), right_o2.index("assembly"))
        self.assertEqual(left_o2, ["script_analysis", "silence", "fillers"])

        # Corrupt non-list inputs
        left_o3, right_o3 = compute_sidebar_layout_order("bad", 42, avail, default_right)
        self.assertEqual(left_o3, ["script_analysis", "silence", "fillers"])
        self.assertEqual(right_o3, ["main_panel", "assembly", "colors"])

        left_o4, right_o4 = compute_sidebar_layout_order(None, None, avail, default_right)
        self.assertEqual(left_o4, ["script_analysis", "silence", "fillers"])
        self.assertEqual(right_o4, ["main_panel", "assembly", "colors"])

    def test_normalize_shortcut_sequence(self):
        self.assertEqual(normalize_shortcut_sequence("Space"), normalize_shortcut_sequence("  space "))
        self.assertEqual(normalize_shortcut_sequence("C"), normalize_shortcut_sequence("c"))
        self.assertEqual(normalize_shortcut_sequence("Ctrl+="), normalize_shortcut_sequence("ctrl+="))
        self.assertEqual(normalize_shortcut_sequence(None), "")

    def test_classify_marker_entries(self):
        self.assertEqual(classify_marker_entries(None), [])
        self.assertEqual(classify_marker_entries("not-a-list"), [])
        entries = classify_marker_entries([
            {"name": "Hook", "color": "Pink"},
            {"name": "   ", "color": "Yellow"},
            {"name": "", "color": "Cyan"},
            "bad-item",
            {"name": "B-Roll", "color": "Green"},
            {"name": "Keep", "color": "blue"},
        ])
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0], {"name": "Hook", "color": "Pink", "status_id": "custom_Pink", "is_davinci_disabled": False})
        self.assertTrue(entries[1]["is_davinci_disabled"])
        self.assertTrue(entries[2]["is_davinci_disabled"])

    def test_clamp_window_rect_to_screen(self):
        screens = [(0, 0, 1920, 1080)]
        # Intersecting screen but overflowing right/bottom
        self.assertEqual(
            clamp_window_rect_to_screen((1500, 700, 800, 600), screens, screens[0], 640, 460),
            (1120, 480, 800, 600),
        )
        # Disconnected secondary monitor -> falls back to primary screen
        self.assertEqual(
            clamp_window_rect_to_screen((3000, 200, 1000, 700), screens, screens[0], 640, 460),
            (920, 200, 1000, 700),
        )
        # Oversized window clamped to screen dimensions
        self.assertEqual(
            clamp_window_rect_to_screen((-100, -50, 2500, 1400), screens, screens[0], 640, 460),
            (0, 0, 1920, 1080),
        )
        # Below minimum size -> None
        self.assertIsNone(clamp_window_rect_to_screen((10, 10, 300, 200), screens, screens[0], 640, 460))
        self.assertIsNone(clamp_window_rect_to_screen("invalid", screens, screens[0], 640, 460))


class TestPoint10BWorkspaceWindow(unittest.TestCase):
    """Comprehensive offscreen Qt tests sharing a single BadWordsGUI instance."""

    @classmethod
    def setUpClass(cls):
        cls.app = _get_app()
        config.init_ui_scaling(cls.app, scale_pct=100, scale_mode="manual")
        cls._tmpdir_obj = tempfile.TemporaryDirectory()
        cls.tmpdir = cls._tmpdir_obj.name
        cls.initial_prefs = {
            **copy.deepcopy(config.DEFAULT_SETTINGS),
            "gui_lang": "en",
            "custom_markers": [
                {"name": "Hook", "color": "Pink"},
                {"name": "BlockedGreen", "color": "Green"},
                {"name": "BlockedBlue", "color": "Blue"},
            ],
            "shortcuts": {
                **copy.deepcopy(config.DEFAULT_SETTINGS.get("shortcuts", {})),
                "custom_marker_Hook": "Ctrl+Alt+H",
                "custom_marker_BlockedGreen": "Ctrl+Alt+G",
                "custom_marker_BlockedBlue": "Ctrl+Alt+B",
            },
        }
        cls.engine = _FakeEngine(cls.tmpdir, cls.initial_prefs)
        cls.resolve_handler = MagicMock()
        cls.resolve_handler.is_connected.return_value = False
        cls.resolve_handler.get_timelines.return_value = []
        cls.resolve_handler.get_current_timeline_name.return_value = ""
        cls.resolve_handler.fps = 24.0

        cls._patchers = [
            patch.object(BadWordsGUI, "check_telemetry", lambda self: None),
            patch.object(BadWordsGUI, "_start_update_check", lambda self: None),
            patch.object(BadWordsGUI, "_populate_timeline_track_combos", lambda self, *a, **kw: None),
            patch.object(BadWordsGUI, "_check_crash_recovery", lambda self: None),
            patch.object(BadWordsGUI, "_start_idle_settings_preload", lambda self: None),
        ]
        for p in cls._patchers:
            p.start()

        cls.win = BadWordsGUI(cls.engine, cls.resolve_handler)
        cls.win.resize(1280, 800)
        cls.win.show()
        QApplication.setActiveWindow(cls.win)
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        win = getattr(cls, "win", None)
        if win is not None:
            if not getattr(win, "_is_closing", False):
                if hasattr(win, "mark_project_clean"):
                    win.mark_project_clean()
                with patch("gui.main_window.CustomMsgBox") as mock_msg:
                    mock_msg.return_value.exec.return_value = QDialog.Accepted
                    win.close()
                cls.app.processEvents()
            # Verify closeEvent cleanly disconnected focusChanged (zero leaked connections)
            with patch.object(win, "_update_shortcut_enabled_states") as mock_upd:
                cls.app.focusChanged.emit(None, None)
                assert mock_upd.call_count == 0, "focusChanged remained connected after closeEvent!"
        for p in getattr(cls, "_patchers", []):
            p.stop()
        if hasattr(cls, "_tmpdir_obj"):
            cls._tmpdir_obj.cleanup()

    def setUp(self):
        # Reset engine prefs to baseline and rebuild clean state
        self.engine.prefs = copy.deepcopy(self.initial_prefs)
        self.engine.os_doc.settings = self.engine.prefs
        self.win.go_to_page(2)
        self.win.text_canvas.setFocus()
        self.app.processEvents()

    # 1. Architectural line count guard
    def test_main_window_line_count_guard(self):
        mw_path = ROOT / "src" / "gui" / "main_window.py"
        line_count = len(mw_path.read_text(encoding="utf-8").splitlines())
        self.assertLess(line_count, 6100, f"main_window.py has {line_count} lines (must be < 6100)")

    # 2. Zero emojis in SidebarButton fallback labels & sidebar save/restore/toggle
    def test_sidebars_no_emojis_layout_persistence_and_toggle(self):
        wc_src = (ROOT / "src" / "gui" / "controllers" / "workspace_controller.py").read_text(encoding="utf-8")
        self.assertFalse(any(_is_emoji_char(ch) for ch in wc_src), "workspace_controller.py contains emoji characters")

        for btn_attr in (
            "btn_nav_script", "btn_nav_silence", "btn_nav_fillers", "btn_nav_settings",
            "btn_nav_main", "btn_nav_assembly", "btn_nav_colors",
        ):
            btn = getattr(self.win, btn_attr)
            self.assertIsInstance(btn, SidebarButton)
            self.assertFalse(any(_is_emoji_char(ch) for ch in btn.text()))

        # Unknown activity ID must safely no-op
        prev_active = self.win.active_activity
        self.win._toggle_activity("nonexistent_activity_xyz")
        self.assertEqual(self.win.active_activity, prev_active)

        # Open, switch, close left panel
        self.win._toggle_activity("script_analysis")
        self.assertTrue(self.win._panel_left.isVisible())
        self.assertEqual(self.win.active_activity, "script_analysis")
        self.win._toggle_activity("silence")
        self.assertTrue(self.win._panel_left.isVisible())
        self.assertEqual(self.win.active_activity, "silence")
        self.win._toggle_activity("silence")
        self.assertFalse(self.win._panel_left.isVisible())
        self.assertIsNone(self.win.active_activity)

        # Reorder & persist via save/restore
        self.win._drag_zone_left.layout().removeWidget(self.win.btn_nav_silence)
        self.win._drag_zone_left.layout().insertWidget(0, self.win.btn_nav_silence, 0, Qt.AlignHCenter)
        self.win._save_sidebar_layout()
        self.assertEqual(self.engine.prefs["sidebar_left"][0], "silence")

        # Restore with colors placed before assembly -> enforces colors after assembly
        self.engine.prefs["sidebar_right"] = ["colors", "main_panel", "assembly"]
        self.win._restore_sidebar_layout()
        right_ids = [
            self.win._drag_zone_right.layout().itemAt(i).widget().activity_id
            for i in range(self.win._drag_zone_right.layout().count())
            if isinstance(self.win._drag_zone_right.layout().itemAt(i).widget(), SidebarButton)
        ]
        self.assertGreater(right_ids.index("colors"), right_ids.index("assembly"))

        # _update_open_panel_widths shrinks oversized panels to protect central canvas
        self.win._toggle_activity("script_analysis")
        self.win._toggle_activity("main_panel")
        self.win._main_h_splitter.setSizes([600, 80, 600])
        self.win._update_open_panel_widths()
        sizes = self.win._main_h_splitter.sizes()
        self.assertGreater(sizes[1], 80)
        self.assertLess(sizes[0], 600)
        self.assertLess(sizes[2], 600)
        if self.win.width() >= 1100:
            self.assertGreaterEqual(sizes[1], int(self.win.width() * 0.40))
        self.win._toggle_activity("script_analysis")
        self.win._toggle_activity("main_panel")

        # set_panel_headers_visible survives destroyed C++ widget
        ghost = QWidget()
        ghost.deleteLater()
        self.app.processEvents()
        self.win._panel_headers = list(getattr(self.win, "_panel_headers", [])) + [ghost]
        self.win.set_panel_headers_visible(False)
        self.assertFalse(self.win.prefs["show_panel_headers"])
        self.win.set_panel_headers_visible(True)
        self.assertTrue(self.win.prefs["show_panel_headers"])

    # 3. Page switching & shortcut gating (all editor-only + undo/redo/export disabled on Page 0/1)
    def test_page_switching_gates_all_editor_shortcuts(self):
        self.win._apply_dynamic_shortcuts()
        editor_only = self.win._editor_only_shortcuts
        self.assertGreaterEqual(len(editor_only), 15)

        for page_idx in (0, 1):
            self.win.go_to_page(page_idx)
            self.app.processEvents()
            self.assertFalse(self.win._sidebar_left.isVisible())
            self.assertFalse(self.win._sidebar_right.isVisible())
            self.assertFalse(self.win.audio_preview.isVisible())

            for sc in editor_only:
                self.assertFalse(sc.isEnabled(), f"Editor shortcut {sc.key().toString()} enabled on page {page_idx}")
            for attr in ("sc_undo", "sc_redo", "sc_redo_y", "sc_redo_shift_z", "sc_export"):
                self.assertFalse(getattr(self.win, attr).isEnabled(), f"{attr} enabled on page {page_idx}")

            # Non-editor open_settings shortcut stays enabled (Qt formats Escape as "Esc")
            non_editor = [sc for sc in self.win._active_shortcuts if sc not in editor_only]
            self.assertTrue(any(sc.key().toString() in ("Esc", "Escape") and sc.isEnabled() for sc in non_editor))

        # Back on Editor page (2): enabled
        self.win.go_to_page(2)
        self.win.text_canvas.setFocus()
        self.app.processEvents()
        self.win._update_shortcut_enabled_states()
        self.assertTrue(self.win._sidebar_left.isVisible())
        self.assertTrue(self.win._sidebar_right.isVisible())
        for sc in editor_only:
            self.assertTrue(sc.isEnabled(), f"Editor shortcut {sc.key().toString()} disabled on page 2")
        for attr in ("sc_undo", "sc_redo", "sc_redo_y", "sc_redo_shift_z", "sc_export"):
            self.assertTrue(getattr(self.win, attr).isEnabled())

    # 4. Shortcut isolation across inputs, InlineWordEditBox, SearchOverlay, GlobalAppFilter, Settings
    def test_shortcut_isolation_and_global_app_filter(self):
        self.win._apply_dynamic_shortcuts()
        self.win.text_canvas.load_data([
            {"id": 0, "text": "Alpha", "start": 0.1, "end": 0.5, "anchor_start": 0.1, "status": None, "meta_asr_version": 2},
            {"id": 1, "text": "Beta", "start": 0.6, "end": 1.0, "anchor_start": 0.6, "status": None},
        ])
        self.win.text_canvas.resize(800, 300)
        self.win.text_canvas._calculate_layout()
        self.app.processEvents()

        # BtnOpenSearch (collapsed) must NOT false-positive _is_input_widget
        btn_open = self.win.search_overlay.btn_open_search
        self.assertFalse(self.win._is_input_widget(btn_open))

        # Focus in text_script disables global shortcuts
        self.win._toggle_activity("script_analysis")
        self.win.text_script.setFocus()
        self.app.processEvents()
        self.win._update_shortcut_enabled_states()
        self.assertFalse(self.win.sc_undo.isEnabled())
        self.assertFalse(self.win.sc_export.isEnabled())
        self.win._toggle_activity("script_analysis")

        # Focus in welcome_script_edit disables global shortcuts
        self.win.go_to_page(0)
        self.win.tgl_more_accurate.setChecked(True)
        self.win.script_container.show()
        self.win.welcome_script_edit.show()
        self.win.welcome_script_edit.setFocus()
        self.app.processEvents()
        self.win._update_shortcut_enabled_states()
        self.assertFalse(self.win.sc_undo.isEnabled())
        self.assertFalse(self.win.sc_export.isEnabled())
        self.win.go_to_page(2)
        self.win.text_canvas.setFocus()
        self.app.processEvents()

        # SettingsDialog open disables shortcuts
        fake_settings = QWidget()
        fake_settings.setWindowTitle("FakeSettings")
        fake_settings.show()
        prev_dlg = getattr(self.win, "_settings_dialog", None)
        self.win._settings_dialog = fake_settings
        with patch.object(QApplication, "activeWindow", return_value=fake_settings):
            self.win._update_shortcut_enabled_states()
            self.assertFalse(self.win.sc_undo.isEnabled())
            self.assertFalse(self.win.sc_export.isEnabled())
        self.win._settings_dialog = prev_dlg
        fake_settings.close()
        fake_settings.deleteLater()
        self.app.processEvents()

        # SearchOverlay: Escape closes search FIRST instead of opening Settings
        with patch.object(self.win, "_on_settings") as mock_settings:
            self.win.activateWindow()
            QApplication.setActiveWindow(self.win)
            self.win.search_overlay.show()
            self.win.search_overlay.open_search()
            self.assertTrue(self.win.search_overlay.property("expanded"))
            self.win.search_overlay.search_input.setFocus()
            self.app.processEvents()
            self.assertTrue(self.win.search_overlay.search_input.hasFocus())
            self.assertFalse(self.win.sc_undo.isEnabled())

            # GlobalAppFilter must NOT clearFocus on Enter inside SearchInput
            ev_enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Return, Qt.NoModifier)
            self.win._global_app_filter.eventFilter(self.win.search_overlay.search_input, ev_enter)
            self.assertTrue(self.win.search_overlay.search_input.hasFocus())

            # Escape via SearchOverlay input closes search without calling _on_settings
            ev_esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Escape, Qt.NoModifier)
            self.assertTrue(self.win.search_overlay.eventFilter(self.win.search_overlay.search_input, ev_esc))
            self.assertFalse(self.win.search_overlay.property("expanded"))
            mock_settings.assert_not_called()
            self.assertTrue(self.win.sc_undo.isEnabled())

        # Closing search when focus is on BtnOpenSearch also restores shortcuts
        self.win.search_overlay.open_search()
        self.win.search_overlay.btn_open_search.setFocus()
        self.win.search_overlay.close_search()
        self.app.processEvents()
        self.assertTrue(self.win.sc_undo.isEnabled())

        # SearchOverlay open_settings shortcut priority when expanded
        with patch.object(self.win, "_on_settings") as mock_settings:
            self.win.search_overlay.open_search()
            esc_sc = [
                sc for sc in self.win._active_shortcuts
                if sc not in self.win._editor_only_shortcuts and sc.key().toString() in ("Esc", "Escape")
            ][0]
            esc_sc.activated.emit()
            self.assertFalse(self.win.search_overlay.property("expanded"))
            mock_settings.assert_not_called()

        # InlineWordEditBox isolation + GlobalAppFilter clicking X cancel button
        ed = self.win.text_canvas.open_inline_word_editor(self.win.text_canvas.words_data[0])
        self.assertIsNotNone(ed)
        self.app.processEvents()
        self.assertFalse(self.win.sc_undo.isEnabled())
        box = self.win.text_canvas._inline_container
        cancel_btn = box.findChild(QWidget, "InlineWordCancelBtn")
        self.assertIsNotNone(cancel_btn)
        self.assertTrue(self.win._is_input_widget(cancel_btn))

        # GlobalAppFilter must NOT clearFocus when clicking X inside InlineWordEditBox
        btn_center_global = cancel_btn.mapToGlobal(QPoint(cancel_btn.width() // 2, cancel_btn.height() // 2))
        with patch.object(QCursor, "pos", return_value=btn_center_global):
            ev_click = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                btn_center_global,
                btn_center_global,
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
            self.win._global_app_filter.eventFilter(cancel_btn, ev_click)
        self.assertTrue(ed.hasFocus())

        # GlobalAppFilter must NOT clearFocus on Enter inside InlineWordEdit
        ev_enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Return, Qt.NoModifier)
        self.win._global_app_filter.eventFilter(ed, ev_enter)
        self.assertTrue(ed.hasFocus())

        self.win.text_canvas._close_inline_editor(commit=False)
        self.app.processEvents()
        self.assertTrue(self.win.sc_undo.isEnabled())

        # GlobalAppFilter must NOT clearFocus on Enter inside multiline QTextEdit
        te = QTextEdit(self.win)
        te.show()
        te.setFocus()
        self.app.processEvents()
        self.win._global_app_filter.eventFilter(te, QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Return, Qt.NoModifier))
        self.assertTrue(te.hasFocus())
        te.deleteLater()

        # GlobalAppFilter _do_show guards hidden/destroyed widgets
        gf = GlobalAppFilter(MagicMock())
        hidden_w = QWidget()
        gf.current_text = "tip"
        gf.active_widget = hidden_w
        gf._do_show()
        gf.shared_tooltip.show_global.assert_not_called()
        hidden_w.deleteLater()

    # 5. EventFilter safety: hold-C, Space auto-repeat, Page 0/1 non-interception
    def test_event_filter_autorepeat_and_page_gating(self):
        wt = self.win.waveform_timeline
        ap = self.win.audio_preview
        wt._duration = 10.0
        with patch.object(wt, "isVisible", return_value=True), \
             patch.object(wt, "begin_cursor_follow") as mock_begin, \
             patch.object(wt, "end_cursor_follow") as mock_end, \
             patch.object(ap, "is_preview_active", return_value=True), \
             patch.object(ap, "toggle_play") as mock_toggle, \
             patch.object(ap, "skip_backward") as mock_back, \
             patch.object(ap, "skip_forward") as mock_fwd, \
             patch.object(QApplication, "activeWindow", return_value=self.win):
            # Space auto-repeat blocked on Editor page
            kp_space = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Space, Qt.NoModifier, " ", False)
            kp_space_rep = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Space, Qt.NoModifier, " ", True)
            self.assertTrue(self.win.eventFilter(wt, kp_space))
            self.assertTrue(self.win.eventFilter(wt, kp_space_rep))
            self.assertEqual(mock_toggle.call_count, 1)

            # Hold-C & WindowDeactivate cancel
            kp_c = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_C, Qt.NoModifier, "c", False)
            kp_c_rep = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_C, Qt.NoModifier, "c", True)
            self.assertTrue(self.win.eventFilter(wt, kp_c))
            self.assertTrue(self.win.eventFilter(wt, kp_c_rep))
            self.assertEqual(mock_begin.call_count, 1)
            wt._cursor_follow_active = True
            self.win.eventFilter(self.win, QEvent(QEvent.Type.WindowDeactivate))
            mock_end.assert_called_once()
            wt._cursor_follow_active = False

            # Page 0: Space/Left/Right NOT intercepted
            self.win.go_to_page(0)
            self.win.eventFilter(wt, kp_space)
            self.win.eventFilter(wt, QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Left, Qt.NoModifier))
            self.win.eventFilter(wt, QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Right, Qt.NoModifier))
            self.assertEqual(mock_toggle.call_count, 1)
            mock_back.assert_not_called()
            mock_fwd.assert_not_called()

    # 6. Marker radio buttons: preserve selection, fallback, disabled Green/Blue + shortcut guard, Clear All invariant
    def test_markers_preserve_disabled_shortcut_and_clear_transcript(self):
        self.win._build_marker_radio_buttons()
        self.win._apply_dynamic_shortcuts()

        # Find Hook (Pink, enabled) and BlockedGreen (disabled)
        rb_hook = None
        rb_green = None
        for rb in self.win.marker_btn_group.buttons():
            if rb.text().endswith("(Hook)"):
                rb_hook = rb
            elif rb.text().endswith("(BlockedGreen)"):
                rb_green = rb
        self.assertIsNotNone(rb_hook)
        self.assertIsNotNone(rb_green)
        self.assertTrue(rb_hook.isEnabled())
        self.assertFalse(rb_green.isEnabled())

        # Shortcut for disabled Green custom marker MUST NOT select it
        rb_hook.setChecked(True)
        for sc in self.win._active_shortcuts:
            if sc.key().toString() == "Ctrl+Alt+G":
                sc.activated.emit()
        self.assertTrue(rb_hook.isChecked())
        self.assertFalse(rb_green.isChecked())

        # Rebuild preserves selected custom marker
        self.win._build_marker_radio_buttons()
        checked = self.win.marker_btn_group.checkedButton()
        self.assertIsNotNone(checked)
        self.assertTrue(checked.text().endswith("(Hook)"))

        # Removing selected custom marker falls back cleanly to rb_mark_bad
        self.engine.prefs["custom_markers"] = []
        self.win._build_marker_radio_buttons()
        self.assertTrue(self.win.rb_mark_bad.isChecked())

        # Clear Transcript preserves Point 8 Decision 4A overlay_suppressed invariant
        self.win.text_canvas.words_data = [
            {"id": 0, "text": "um", "is_filler": True, "status": "bad", "selected": True, "overlay_suppressed": False},
            {"id": 1, "text": "(...)", "is_inaudible": True, "status": "inaudible", "selected": True, "overlay_suppressed": False},
        ]
        with patch("gui.dialogs.msgbox.CustomMsgBox") as mock_msg:
            mock_msg.return_value.exec.return_value = QDialog.Accepted
            self.win._on_clear_transcript()
        for w in self.win.text_canvas.words_data:
            self.assertTrue(w["overlay_suppressed"])
            self.assertEqual(w["status"], "normal")
            self.assertFalse(w["selected"])

    # 7. Always-on-top and macOS maximize geometry clamping
    def test_always_on_top_and_mac_maximize(self):
        self.win._apply_always_on_top(True)
        self.assertTrue(self.win._always_on_top_active)
        self.win._enforce_native_always_on_top()
        self.win._apply_always_on_top(False)
        self.assertFalse(self.win._always_on_top_active)

        self.engine.prefs["mac_window_fullscreen"] = False
        self.engine.prefs["mac_window_maximized"] = False
        self.engine.prefs["mac_window_geometry"] = [5000, 5000, 900, 650]
        with patch("gui.controllers.workspace_controller.sys.platform", "darwin"):
            self.win._maximize_on_active_screen(show=False)
        scr = QApplication.primaryScreen().availableGeometry()
        self.assertTrue(scr.contains(self.win.geometry()))


if __name__ == "__main__":
    unittest.main()
