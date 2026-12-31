#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: main_window.py
ROLE: Core Module
DESCRIPTION:
Main application window managing the entire GUI composition.
"""

import platform
import os
import sys

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QDialog, QLabel, QPushButton, QWidget, QVBoxLayout, QHBoxLayout, QFrame, QStackedWidget, QRadioButton, QButtonGroup,
    QCheckBox
)
from PySide6.QtCore import (
    Qt, QTimer, Signal, QObject, QEvent, QVariantAnimation, QEasingCurve, QPropertyAnimation, QThread
)
from PySide6.QtGui import (
    QPixmap, QGuiApplication,
    QCursor, QFont, QKeySequence
)

import config

# --- INJECTED WIDGET IMPORTS ---
from gui.widgets.buttons import QPushButton, MarqueeRadioButton, ToggleSwitch, SidebarButton
from gui.widgets.labels import QLabel, IDETooltip
from gui.widgets.splitters import GripSplitter
# -------------------------------


# ==========================================
# QFRAMELESSWINDOW - NATIVE CSD LIBRARY
# ==========================================
# On Windows, use the battle-tested qframelesswindow library for proper
# Aero Snap, DWM shadows, resize, drag-detach, and snap layouts.
# Linux/macOS keep the existing manual code (it works fine there).
_HAS_QFRAMELESS = False
_BaseMainWindow = QMainWindow
_BaseDialog = QDialog



# ==========================================
# CONSTANTS
# ==========================================
RTL_CODES = {'ar', 'he', 'fa', 'ur', 'yi', 'ps', 'sd'}  # Right-To-Left Languages


# ==========================================
# HELPERS
# ==========================================

_QPushButton = QPushButton




_QRadioButton = QRadioButton

from .utils import _app_icon, _txt, get_layout_icon_path, apply_app_icon_everywhere, is_valid_qobj
from .components.dialogs import (
    TelemetryPopup, CrashReportConsentDialog, CustomMsgBox, UpdateNotifyDialog,
    SettingsDialog, GlobalAppFilter, SidebarDragZone, UpdateCheckThread
)
from .components.search_overlay import SearchOverlayWidget
from .components.mixins import FramelessWindowMixin, _HAS_QFRAMELESS, _BaseMainWindow
from .components.titlebar import CustomTitleBar
from .components.top_status_island import TopStatusIsland
from .controllers.editor_stats_controller import (
    EditorStatsController,
    LEGEND_OP_KEYS,
    LEGEND_CUT_KEYS,
    LEGEND_MEANINGS,
)
from .controllers.workspace_controller import (
    WorkspaceController,
    compute_sidebar_panel_width,
)
from .controllers.welcome_controller import (
    WelcomeController,
)
from .controllers.background_lifecycle_controller import (
    BackgroundLifecycleController,
    parse_proxy_height,
)
from engine.bws_project import (
    ProjectDirtyTracker,
    derive_project_display_name,
    sanitize_project_filename_stem,
)
from engine.project_library import ProjectLibrary
from handlers.analysis_worker import (
    AnalysisWorker,
    BackgroundProxyWorker,
    ClipsProbeWorker,
    ProjectImportWorker as _ProjectImportWorker,
    ResolveTimelineProxyWorker,
    SilenceDetectWorker,
)
from handlers.autosave_manager import AutoSaveManager
from handlers.undo_manager import UndoManager


def _ensure_lifecycle_ctrl(win) -> BackgroundLifecycleController:
    """Return a real BackgroundLifecycleController for win (safe even on MagicMock/SimpleNamespace stubs)."""
    ctrl = getattr(win, "lifecycle_ctrl", None)
    if not isinstance(ctrl, BackgroundLifecycleController):
        ctrl = BackgroundLifecycleController(win)
        try:
            win.lifecycle_ctrl = ctrl
        except Exception:
            pass
    return ctrl


class WorkspaceWarningOverlay(QFrame):
    def __init__(self, parent_stack, title, description, btn_accept_text, btn_reject_text=None, btn_cancel_text=None):
        super().__init__()
        self._stack = parent_stack
        from PySide6.QtCore import QEventLoop, Qt
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QFrame
        self._loop = QEventLoop()
        self._result = QDialog.Rejected
        self._has_cancel = bool(btn_cancel_text)
        self.setFocusPolicy(Qt.StrongFocus)

        import config
        self.setObjectName("WorkspaceWarningOverlay")
        self.setStyleSheet(f"QFrame#WorkspaceWarningOverlay {{ background-color: {config.BG_COLOR}; border: none; }}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(config.S(24), config.S(24), config.S(24), config.S(24))
        layout.setAlignment(Qt.AlignCenter)

        container = QFrame(self)
        container.setObjectName("WarningCard")
        container.setMinimumWidth(config.S(360))
        container.setMaximumWidth(config.S(560))
        container.setStyleSheet(
            f"QFrame#WarningCard {{"
            f" background-color: #202020;"
            f" border: 1px solid #333333;"
            f" border-radius: {config.S(10)}px;"
            f"}}"
        )
        self.container = container
        c_layout = QVBoxLayout(container)
        c_layout.setContentsMargins(config.S(26), config.S(26), config.S(26), config.S(26))
        c_layout.setSpacing(config.S(16))

        lbl_title = QLabel(title, container)
        lbl_title.setStyleSheet(f"font-size: {config.FS_PX(16)}px; font-weight: bold; color: #ffffff; background: transparent; border: none; font-family: '{config.UI_FONT_NAME}';")
        lbl_title.setWordWrap(True)
        lbl_title.setAlignment(Qt.AlignCenter)
        c_layout.addWidget(lbl_title)

        lbl_desc = QLabel(description, container)
        lbl_desc.setStyleSheet(f"font-size: {config.FS_PX(10)}px; color: #c8c8c8; background: transparent; border: none; font-family: '{config.UI_FONT_NAME}';")
        lbl_desc.setWordWrap(True)
        lbl_desc.setAlignment(Qt.AlignCenter)
        c_layout.addWidget(lbl_desc)

        c_layout.addSpacing(config.S(6))

        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(config.S(12))
        btn_layout.setAlignment(Qt.AlignCenter)

        self.btn_reject = None
        if btn_reject_text:
            btn_reject = QPushButton(btn_reject_text, container)
            btn_reject.setCursor(Qt.PointingHandCursor)
            btn_reject.setStyleSheet(f"""
                QPushButton {{
                    background-color: #363636;
                    color: #ffffff;
                    border: 1px solid #4d4d4d;
                    border-radius: {config.S(5)}px;
                    padding: {config.S(8)}px {config.S(16)}px;
                    font-size: {config.FS_PX(9.8)}px;
                    font-family: "{config.UI_FONT_NAME}";
                    font-weight: bold;
                }}
                QPushButton:hover {{ background-color: #464646; border-color: #666666; }}
                QPushButton:pressed {{ background-color: #2c2c2c; }}
            """)
            btn_reject.clicked.connect(self._on_reject)
            btn_layout.addWidget(btn_reject)
            self.btn_reject = btn_reject

        btn_accept = QPushButton(btn_accept_text, container)
        btn_accept.setCursor(Qt.PointingHandCursor)
        btn_accept.setStyleSheet(f"""
            QPushButton {{
                background-color: #23a559;
                color: #ffffff;
                border: none;
                border-radius: {config.S(5)}px;
                padding: {config.S(8)}px {config.S(18)}px;
                font-size: {config.FS_PX(9.8)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-weight: bold;
            }}
            QPushButton:hover {{ background-color: #26b361; }}
            QPushButton:pressed {{ background-color: #1e8e4c; }}
        """)
        btn_accept.clicked.connect(self._on_accept)
        btn_layout.addWidget(btn_accept)
        self.btn_accept = btn_accept

        c_layout.addLayout(btn_layout)

        self.btn_cancel = None
        if btn_cancel_text:
            btn_cancel = QPushButton(btn_cancel_text, container)
            btn_cancel.setCursor(Qt.PointingHandCursor)
            btn_cancel.setStyleSheet(f"""
                QPushButton {{
                    background-color: transparent;
                    color: #9e9e9e;
                    border: none;
                    text-decoration: underline;
                    padding: {config.S(4)}px {config.S(12)}px;
                    font-size: {config.FS_PX(9.5)}px;
                    font-family: "{config.UI_FONT_NAME}";
                }}
                QPushButton:hover {{ color: #ffffff; }}
                QPushButton:pressed {{ color: #7e7e7e; }}
            """)
            btn_cancel.clicked.connect(self._on_cancel)
            c_layout.addWidget(btn_cancel, alignment=Qt.AlignCenter)
            self.btn_cancel = btn_cancel

        layout.addWidget(container)

    def keyPressEvent(self, event):
        from PySide6.QtCore import Qt
        if event.key() == Qt.Key_Escape:
            if self._has_cancel:
                self._on_cancel()
            else:
                self._on_reject()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_accept(self):
        from PySide6.QtWidgets import QDialog
        self._result = QDialog.Accepted
        self._loop.quit()

    def _on_reject(self):
        from PySide6.QtWidgets import QDialog
        self._result = QDialog.Rejected
        self._loop.quit()

    def _on_cancel(self):
        self._result = -1  # custom code for Cancel
        self._loop.quit()

    def exec(self):
        stack = self._stack
        if stack is None:
            return self._result
        try:
            prev_idx = stack.currentIndex()
            idx = stack.addWidget(self)
            stack.setCurrentIndex(idx)
            self.setFocus()
            self._loop.exec()
        finally:
            try:
                if 0 <= prev_idx < stack.count():
                    stack.setCurrentIndex(prev_idx)
            except Exception:
                pass
            try:
                stack.removeWidget(self)
            except Exception:
                pass
            try:
                self.deleteLater()
            except Exception:
                pass
        return self._result


class BadWordsGUI(FramelessWindowMixin, _BaseMainWindow):
    """
    Stage 3 - QMainWindow implementing the "VS Code" unified workspace:
      - Opens maximized on the monitor under the cursor
      - NO top toolbar; left and right vertical activity bars instead
      - QStackedWidget as the central widget (3 pages)
        Page 0: Welcome / Config   (flat, borderless - default view)
        Page 1: Processing         (progress placeholder)
        Page 2: Editor             (editor placeholder)
      - Right dock starts hidden; revealed when analysis begins
      - CSD: frameless window with CustomTitleBar and native-feeling behaviour
    """

    def __init__(self, engine, resolve_handler, parent=None):
        super().__init__(parent)

        # ── CSD: remove native frame, enable translucency ──────────────────
        self.frameless_init(is_popup=False)

        self._is_closing         = False
        self.stats_ctrl          = EditorStatsController(self)
        self.workspace_ctrl      = WorkspaceController(self)
        self.welcome_ctrl        = WelcomeController(self)
        self.lifecycle_ctrl      = BackgroundLifecycleController(self)
        self._ref_worker         = None
        self._timeline_worker    = None
        self._track_worker       = None
        self._analysis_worker    = None
        self._proxy_worker       = None
        self._clips_probe_worker = None
        self._resolve_proxy_worker = None
        self._import_worker      = None
        self._silence_detect_worker = None
        self._assembly_thread    = None
        self._assembly_sigs      = None
        self._update_thread      = None
        self._analysis_launch_gen = 0
        self._retiring_workers   = []
        self.engine              = engine
        self.resolve_handler     = resolve_handler
        self.project_library     = ProjectLibrary(os.path.join(self.engine.os_doc.saves_dir, "projects"))
        self._pending_library_project_id = None
        self.autosave_manager    = AutoSaveManager(
            self.engine,
            self.engine.os_doc.get_autosave_dir(),
            project_library=self.project_library,
            get_max_projects_fn=self._get_project_library_max_projects,
        )
        self.project_dirty_tracker = ProjectDirtyTracker()
        
        # This callback is injected by AppController in main.py
        self.closeEvent_callback = None
        self._chapters = []
        self._current_chapter_idx = -1

        self.shared_tooltip = IDETooltip()
        self.shared_tooltip.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.shared_tooltip.setWindowFlag(Qt.WindowTransparentForInput, True)
        
        # Install global app filter to route all tooltips through IDETooltip and handle globals
        self._global_app_filter = GlobalAppFilter(self.shared_tooltip)
        QApplication.instance().installEventFilter(self._global_app_filter)
        
        # Declare panel containers early for Pyre inference
        self._sidebar_left: QFrame = None
        self._sidebar_right: QFrame = None
        self._panel_left: QFrame = None
        self._panel_right: QFrame = None

        # --- Language preference ---
        prefs     = engine.load_preferences() or {}
        self.lang = prefs.get("gui_lang", "en")
        if self.lang not in config.TRANS:
            self.lang = "en"

        # --- Window basics ---
        self.setWindowTitle(config.TRANS[self.lang].get("title", config.APP_NAME))
        self.setWindowIcon(_app_icon())
        from gui.views.welcome_view import is_embedded_in_resolve
        self.is_standalone = not is_embedded_in_resolve()

        self._init_workspace_ui(prefs, is_rebuild=False)

        # --- Maximize on the monitor the cursor is on ---
        self._maximize_on_active_screen(show=False)

        prefs_init = self.engine.load_preferences() or {}
        if prefs_init.get('always_on_top'):
            self._apply_always_on_top(True)

        # --- Serialized post-startup checks (telemetry -> crash recovery -> update check) ---
        self._schedule_startup_checks()

        # --- Populate timeline/track dropdowns asynchronously; skip redundant refresh ONLY if already connected ---
        rh_init = getattr(self, 'resolve_handler', None)
        self._startup_skip_resolve_refresh = bool(rh_init and rh_init.is_connected())
        self._populate_timeline_track_combos()
        self._startup_skip_resolve_refresh = False

        self._settings_dialog = None

    def _get_lifecycle_ctrl(self) -> BackgroundLifecycleController:
        return _ensure_lifecycle_ctrl(self)

    def _get_workspace_ctrl(self) -> WorkspaceController:
        ctrl = getattr(self, 'workspace_ctrl', None)
        if ctrl is None:
            ctrl = WorkspaceController(self)
            self.workspace_ctrl = ctrl
        return ctrl

    def _get_welcome_ctrl(self) -> WelcomeController:
        ctrl = getattr(self, 'welcome_ctrl', None)
        if ctrl is None:
            ctrl = WelcomeController(self)
            self.welcome_ctrl = ctrl
        return ctrl

    def _on_app_focus_changed(self, _old_w=None, _new_w=None):
        """Bound slot connected to QApplication.focusChanged so closeEvent cleanly disconnects it."""
        try:
            self._update_shortcut_enabled_states()
        except (RuntimeError, AttributeError):
            pass

    def _init_workspace_ui(self, prefs: dict, is_rebuild: bool = False):
        """Constructs or cleanly reconstructs visual chrome/panels/pages without touching engine or Resolve."""
        # Reset cached widget lists before building sidebars/panels so rebuilds leave zero stale C++ pointers
        self._panel_headers = []
        self.header_legend = None
        self.lbl_legend_title = None
        self.lbl_legend_hint = None
        self.div_legend = None
        self._legend_signature = None
        self.stats_ctrl.reset_pending_legend()
        if not (getattr(self, '_is_mac', False) and self.isFullScreen()):
            self.setMinimumSize(config.S(330), config.S(400))
        if hasattr(self, 'shared_tooltip') and self.shared_tooltip:
            self.shared_tooltip.refresh_scale()

        # --- Global QSS ---
        self.setStyleSheet(f"""
            * {{ outline: none; }}
            QMainWindow {{
                background-color: {config.BG_COLOR};
            }}
            QWidget {{
                background-color: {config.BG_COLOR};
                color: {config.FG_COLOR};
                font-family: "{config.UI_FONT_NAME}", "Ubuntu", sans-serif;
                font-size: {config.FS_PX(10)}px;
            }}
            {config.scrollbar_qss(8)}
        """)

        # ── CSD: root frame (wraps title bar + content) ──
        self.setCursor(Qt.ArrowCursor)
        self._root_frame = QFrame()
        self._root_frame.setObjectName("RootFrame")
        self._root_frame.setCursor(Qt.ArrowCursor)
        _is_mac_root = platform.system() == "Darwin"
        self._root_frame.setStyleSheet(f"""
            QFrame#RootFrame {{
                background-color: {config.BG_COLOR};
                border-radius: 0px;
            }}
        """)
        self._root_layout = QVBoxLayout(self._root_frame)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)

        # ── CSD: custom title bar ───────────────────────────────────────
        self._title_bar = CustomTitleBar(self, self.lang, parent=self._root_frame)
        if _HAS_QFRAMELESS and getattr(self, '_is_win', False) and hasattr(self, 'setTitleBar'):
            self.setTitleBar(self._title_bar)
        self._title_bar.chapter_dropdown.valueChanged.connect(self._switch_chapter)
        self._title_bar.projectExportRequested.connect(self._on_export_project)
        self._title_bar.projectImportRequested.connect(self._on_import_project)
        self._title_bar.transcriptExportTxtRequested.connect(self._on_export_transcript_txt)
        self._title_bar.transcriptExportTxtCleanRequested.connect(self._on_export_transcript_txt_clean)
        self._title_bar.transcriptCopyRequested.connect(self._on_copy_transcript_clipboard)
        self._title_bar.transcriptCopyCleanRequested.connect(self._on_copy_transcript_clipboard_clean)
        self._title_bar.transcriptHiddenWordsRequested.connect(self._on_open_hidden_words_dialog)
        self._title_bar.transcriptToggleHiddenMarkersRequested.connect(self._on_toggle_hidden_word_markers)
        self._root_layout.addWidget(self._title_bar)
        self.top_island = TopStatusIsland(parent_frame=self._root_frame, main_window=self)
        self.top_island.cancel_requested.connect(self._on_cancel_analysis)

        # On macOS: hide custom CSD title bar - native title bar handles close/min/max/fullscreen.
        if _is_mac_root:
            self._title_bar.setVisible(False)
            self._title_bar.setFixedHeight(0)
            if not is_rebuild or not hasattr(self, '_mac_menu_bar'):
                from PySide6.QtWidgets import QMenuBar
                self._mac_menu_bar = QMenuBar(self)

                self._mac_menu_project = self._mac_menu_bar.addMenu(self.txt("titlebar_project"))
                self._mac_action_export_proj = self._mac_menu_project.addAction(self.txt("titlebar_export_project"))
                self._mac_action_export_proj.triggered.connect(self._on_export_project)
                self._mac_action_import_proj = self._mac_menu_project.addAction(self.txt("titlebar_import_project"))
                self._mac_action_import_proj.triggered.connect(self._on_import_project)
                self._mac_menu_project.menuAction().setVisible(False)

                self._mac_menu_transcript = self._mac_menu_bar.addMenu(self.txt("titlebar_transcript"))
                self._mac_action_export_txt = self._mac_menu_transcript.addAction(self.txt("titlebar_export_txt"))
                self._mac_action_export_txt.triggered.connect(self._on_export_transcript_txt)
                self._mac_action_export_txt_clean = self._mac_menu_transcript.addAction(
                    self.txt("titlebar_export_txt_clean", "Export kept text as .txt")
                )
                self._mac_action_export_txt_clean.triggered.connect(self._on_export_transcript_txt_clean)
                self._mac_action_copy = self._mac_menu_transcript.addAction(self.txt("titlebar_copy_clipboard"))
                self._mac_action_copy.triggered.connect(self._on_copy_transcript_clipboard)
                self._mac_action_copy_clean = self._mac_menu_transcript.addAction(
                    self.txt("titlebar_copy_clipboard_clean", "Copy kept text")
                )
                self._mac_action_copy_clean.triggered.connect(self._on_copy_transcript_clipboard_clean)
                self._mac_menu_transcript.addSeparator()
                self._mac_action_hidden_words = self._mac_menu_transcript.addAction(
                    self.txt("titlebar_hidden_words", "Hidden words ({count})...").replace("{count}", "0")
                )
                self._mac_action_hidden_words.setEnabled(False)
                self._mac_action_hidden_words.triggered.connect(self._on_open_hidden_words_dialog)
                self._mac_action_toggle_hidden_markers = self._mac_menu_transcript.addAction(
                    self.txt("titlebar_show_hidden_markers", "Show hidden word markers")
                )
                self._mac_action_toggle_hidden_markers.setCheckable(True)
                self._mac_action_toggle_hidden_markers.setChecked(True)
                self._mac_action_toggle_hidden_markers.triggered.connect(self._on_toggle_hidden_word_markers)
                self._mac_menu_transcript.aboutToShow.connect(self._sync_transcript_menu_state)
                self._mac_menu_transcript.menuAction().setVisible(False)

                self._mac_menu_source = self._mac_menu_bar.addMenu(self.txt("menu_source", "Source"))
                self._mac_action_timeline = self._mac_menu_source.addAction(
                    self.txt("menu_timeline", "Timeline: {name}").format(name="-")
                )
                self._mac_action_timeline.setEnabled(False)
                self._mac_action_track = self._mac_menu_source.addAction(
                    self.txt("menu_track", "Track: {name}").format(name="-")
                )
                self._mac_action_track.setEnabled(False)
                self._mac_menu_source.menuAction().setVisible(False)

                self._mac_menu_edits = self._mac_menu_bar.addMenu(self.txt("titlebar_edit"))
                self._mac_menu_edits.menuAction().setVisible(False)

                self._mac_menu_bar.setNativeMenuBar(True)
                try:
                    if self.is_standalone:
                        from .utils import setup_macos_standalone_identity
                        setup_macos_standalone_identity(config.APP_NAME)
                except Exception:
                    pass

        # --- Build UI --- (sidebars + central workspace sit below title bar)
        self._build_sidebars(run_crash_check=not is_rebuild)
        self._build_central_workspace()

        self.search_overlay = SearchOverlayWidget(self.scroll_area, self)

        if not is_rebuild or not hasattr(self, 'undo_manager') or self.undo_manager is None:
            self.undo_manager = UndoManager(self, self.text_canvas)
            self._setup_hardcoded_shortcuts()
            QApplication.instance().installEventFilter(self)
            self._active_shortcuts = []
        else:
            self.undo_manager.canvas = self.text_canvas

        self._apply_dynamic_shortcuts()
        self._bind_prefs(manage_settings_dialog=False)

    def _update_mac_chapter_menu(self):
        if not getattr(self, '_is_mac', False) or not hasattr(self, '_mac_menu_edits'):
            return
            
        from PySide6.QtGui import QActionGroup
        if not hasattr(self, '_mac_menu_edits_group'):
            self._mac_menu_edits_group = QActionGroup(self)
            self._mac_menu_edits_group.setExclusive(True)
            
        for act in self._mac_menu_edits_group.actions():
            self._mac_menu_edits_group.removeAction(act)
        self._mac_menu_edits.clear()
        
        if hasattr(self, '_title_bar') and hasattr(self._title_bar, 'chapter_dropdown'):
            for chap in self._title_bar.chapter_dropdown.options_list:
                action = self._mac_menu_edits.addAction(chap)
                action.setCheckable(True)
                self._mac_menu_edits_group.addAction(action)
                if chap == self._title_bar.chapter_dropdown.currentText():
                    action.setChecked(True)
                action.triggered.connect(lambda checked, c=chap: self._switch_chapter(c))

    def _save_single_pref(self, key: str, value):
        prefs = self.engine.load_preferences() or {}
        prefs[key] = value
        self.engine.save_preferences(prefs)

    def _bind_prefs(self, manage_settings_dialog: bool = True):
        prefs = self.engine.load_preferences() or {}

        toggles = [
            ('ui_tgl_silence_cut', 'tgl_silence_cut'),
            ('ui_tgl_silence_mark', 'tgl_silence_mark'),
            ('ui_tgl_show_inaudible', 'tgl_show_inaudible'),
            ('ui_tgl_mark_inaudible', 'tgl_mark_inaudible'),
            ('ui_tgl_show_typos', 'tgl_show_typos'),
            ('ui_tgl_ripple_delete', 'tgl_ripple_delete'),
            ('auto_filler_enabled', 'tgl_auto_filler'),
        ]

        for key, attr_name in toggles:
            if hasattr(self, attr_name):
                toggle = getattr(self, attr_name)
                toggle.blockSignals(True)
                try:
                    if key in prefs:
                        toggle.setChecked(prefs[key], animated=False)
                finally:
                    toggle.blockSignals(False)
                toggle.toggled.connect(lambda v, k=key: self._save_single_pref(k, v))

        if hasattr(self, 'tgl_silence_cut') and hasattr(self, 'tgl_silence_mark'):
            if self.tgl_silence_cut.isChecked() and self.tgl_silence_mark.isChecked():
                self.tgl_silence_mark.blockSignals(True)
                try:
                    self.tgl_silence_mark.setChecked(False, animated=False)
                finally:
                    self.tgl_silence_mark.blockSignals(False)
        if hasattr(self, '_update_silence_container_state'):
            self._update_silence_container_state(animate=False)

        if hasattr(self, 'spin_thresh'):
            val = prefs.get('panel_silence_threshold_db', prefs.get('silence_threshold_db', -42.0))
            self.spin_thresh.blockSignals(True)
            try:
                self.spin_thresh.setText(f"{float(val):.1f}")
            finally:
                self.spin_thresh.blockSignals(False)
            self.spin_thresh.editingFinished.connect(
                lambda: (self._save_single_pref('panel_silence_threshold_db',
                    float(self.spin_thresh.text().replace(',', '.') or -42.0)),
                    self._trigger_silence_recompute())
            )

        if hasattr(self, 'spin_pad'):
            self.spin_pad.blockSignals(True)
            try:
                if 'ui_spin_pad' in prefs:
                    self.spin_pad.setText(str(prefs['ui_spin_pad']))
            finally:
                self.spin_pad.blockSignals(False)
            self.spin_pad.editingFinished.connect(
                lambda: self._save_single_pref('ui_spin_pad',
                    float(self.spin_pad.text().replace(',', '.') or 0.05))
            )

        if hasattr(self, 'spin_silence_min_dur'):
            base_min_dur = float(prefs.get('silence_min_dur', 0.2))
            val = max(base_min_dur, float(prefs.get('panel_silence_min_dur', base_min_dur)))
            self.spin_silence_min_dur.blockSignals(True)
            try:
                self.spin_silence_min_dur.setText(f"{float(val):.2f}")
            finally:
                self.spin_silence_min_dur.blockSignals(False)
            def _on_spin_min_dur_finished():
                b_min = float((self.engine.load_preferences() or {}).get('silence_min_dur', 0.2))
                try:
                    raw_v = float(self.spin_silence_min_dur.text().replace(',', '.') or b_min)
                except ValueError:
                    raw_v = b_min
                clamped_v = max(b_min, raw_v)
                self.spin_silence_min_dur.setText(f"{clamped_v:.2f}")
                self._save_single_pref('panel_silence_min_dur', clamped_v)
                if hasattr(self, 'slider_silence_min_dur'):
                    self.slider_silence_min_dur.setValue(int(round(clamped_v * 100.0)))
                self._refresh_cut_preview()
            self.spin_silence_min_dur.editingFinished.connect(_on_spin_min_dur_finished)

        # Restore pinned favorites without redundant preference writes
        self._restoring_favorites = True
        try:
            for fav_id in prefs.get('favorites', []):
                if fav_id in self._pin_buttons:
                    self._pin_buttons[fav_id].click()
        finally:
            self._restoring_favorites = False

        if manage_settings_dialog:
            self._settings_dialog = None

    def _get_settings_dialog(self):
        if not hasattr(self, '_settings_dialog') or self._settings_dialog is None:
            self._settings_dialog = SettingsDialog(self.engine, self)
            self._settings_dialog.finished.connect(self._on_settings_dialog_finished)
        else:
            self._settings_dialog._reload_preferences()
        is_top = bool(getattr(self, '_always_on_top_active', bool(self.windowFlags() & Qt.WindowStaysOnTopHint)))
        self._settings_dialog.set_always_on_top_state(is_top)
        return self._settings_dialog

    def _is_analysis_active_for_preload(self) -> bool:
        """True while AI analysis / Fast Silence is running or shutting down (pause idle preload)."""
        return _ensure_lifecycle_ctrl(self).is_analysis_active_for_preload()

    def _start_idle_settings_preload(self):
        return _ensure_lifecycle_ctrl(self).start_idle_settings_preload()

    def _preload_settings(self, incremental: bool = False):
        return _ensure_lifecycle_ctrl(self).preload_settings(incremental=incremental)

    def _on_settings_dialog_finished(self, _result=0):
        self._build_marker_radio_buttons()
        self._apply_dynamic_shortcuts()
        if hasattr(self, 'text_canvas') and self.text_canvas:
            self.text_canvas.update()
        ap = getattr(self, 'audio_preview', None)
        if ap is not None and hasattr(ap, 'refresh_resolve_proxy_banner'):
            try:
                ap.refresh_resolve_proxy_banner()
            except Exception:
                pass
        if getattr(self, '_pending_scale_rebuild', False):
            self._pending_scale_rebuild = False
            def _run_deferred_scale_rebuild():
                try:
                    self.rebuild_ui_for_scale()
                    self.raise_()
                    self.activateWindow()
                except RuntimeError:
                    pass
            QTimer.singleShot(120, _run_deferred_scale_rebuild)
            return
        self.activateWindow()
        self.setFocus()

    def update_silence_panel_ranges(self):
        """Refreshes the silence panel's minimum duration range to match current settings."""
        try:
            from gui.panels.silence_panel import update_silence_panel_min_dur_range
            update_silence_panel_min_dur_range(self)
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._enforce_native_always_on_top()
        self._sync_script_edit_height(animated=False)
        self._ensure_screen_scale_tracking()
        if not getattr(self, '_settings_preload_scheduled', False):
            self._settings_preload_scheduled = True
            tmr = getattr(self, '_settings_preload_timer', None)
            if tmr is None:
                tmr = QTimer(self)
                tmr.setSingleShot(True)
                tmr.timeout.connect(self._start_idle_settings_preload)
                self._settings_preload_timer = tmr
            tmr.start(1000)

    def _ensure_screen_scale_tracking(self):
        """Hooks windowHandle().screenChanged & logicalDotsPerInchChanged (debounced) for multi-DPI monitors."""
        if getattr(self, '_scale_screen_tracked', False):
            return
        handle = self.windowHandle() if hasattr(self, 'windowHandle') else None
        if not handle:
            return
        self._scale_screen_tracked = True
        if not hasattr(self, '_screen_scale_timer') or self._screen_scale_timer is None:
            self._screen_scale_timer = QTimer(self)
            self._screen_scale_timer.setSingleShot(True)
            self._screen_scale_timer.setInterval(120)
            self._screen_scale_timer.timeout.connect(self._on_screen_scale_settled)

        def _schedule(_=None):
            if hasattr(self, '_screen_scale_timer') and self._screen_scale_timer is not None:
                self._screen_scale_timer.start()

        handle.screenChanged.connect(lambda scr: (_schedule(scr), self._hook_screen_dpi_signal(scr)))
        self._hook_screen_dpi_signal(handle.screen() or self.screen())

    def _hook_screen_dpi_signal(self, scr):
        if scr is None:
            return
        hooked = getattr(self, '_hooked_dpi_screens', None)
        if hooked is None:
            hooked = set()
            self._hooked_dpi_screens = hooked
        sid = id(scr)
        if sid in hooked:
            return
        hooked.add(sid)
        try:
            scr.logicalDotsPerInchChanged.connect(
                lambda _dpi: self._screen_scale_timer.start() if hasattr(self, '_screen_scale_timer') and self._screen_scale_timer else None
            )
        except Exception:
            pass

    def _on_screen_scale_settled(self):
        """Re-evaluates OS/Qt scale ratio when window moves between displays with different DPI."""
        if getattr(self, '_rebuilding_scale', False):
            return
        scr = (self.windowHandle().screen() if self.windowHandle() else None) or self.screen()
        if scr is None:
            return
        prefs = self.engine.load_preferences() or {}
        mode = str(prefs.get('ui_scale_mode', config.UI_SCALE_MODE)).strip().lower()
        if mode not in ('auto', 'manual'):
            mode = 'auto'
        pct = prefs.get('ui_scale_pct', config.UI_SCALE_PERCENT)
        old_factor = config.SCALE_FACTOR
        old_os = config.OS_SCALE_PERCENT
        new_os = config.detect_os_scale_pct(scr)
        new_qt = config.get_qt_base_scale_pct(scr)
        target_pct = new_os if mode == 'auto' else max(config.UI_SCALE_MIN, min(config.UI_SCALE_MAX, int(pct)))
        new_factor = float(target_pct) / float(max(50, new_qt))

        if abs(new_factor - old_factor) < 0.01 and new_os == old_os:
            return

        config.apply_ui_scaling(mode=mode, pct=(None if mode == 'auto' else target_pct), screen=scr)
        app = QApplication.instance()
        if app is not None:
            app.setFont(config.make_font(config.UI_FONT_NAME, config.BASE_FONT_PT, weight=QFont.Weight.Normal))

        if abs(config.SCALE_FACTOR - old_factor) >= 0.01:
            self.rebuild_ui_for_scale()

        dlg = getattr(self, '_settings_dialog', None)
        if dlg is not None:
            try:
                if abs(config.SCALE_FACTOR - old_factor) >= 0.01 and hasattr(dlg, 'rebuild_ui_for_scale'):
                    dlg.rebuild_ui_for_scale()
                elif mode == 'auto' and hasattr(dlg, 'sync_auto_os_scale_display'):
                    dlg.sync_auto_os_scale_display(new_os)
            except RuntimeError:
                pass

    def rebuild_ui_for_scale(self):
        """
        Live-rebuilds all visual Qt widgets at the current SCALE_FACTOR WITHOUT restarting the
        process, interrupting background workers, or disconnecting DaVinci Resolve IPC.
        """
        if getattr(self, '_rebuilding_scale', False):
            return
        self._rebuilding_scale = True
        self.setUpdatesEnabled(False)
        try:
            prefs = self.engine.load_preferences() or {}
            new_lang = prefs.get("gui_lang", self.lang)
            if new_lang in config.TRANS:
                self.lang = new_lang
                self.setWindowTitle(config.TRANS[self.lang].get("title", config.APP_NAME))

            # 1. Capture state before tearing down old widgets
            page_idx = self._stack.currentIndex() if hasattr(self, '_stack') and self._stack else 0
            welcome_idx = self.welcome_page._current_idx if hasattr(self, 'welcome_page') else 0
            welcome_stage = getattr(self.welcome_page, '_view_stage', 'hub') if hasattr(self, 'welcome_page') else 'hub'
            source_type = getattr(self, 'current_source_type', 'resolve')

            combo_state = {}
            for cname in ('combo_tl_0', 'combo_tl_1', 'combo_tr_0', 'combo_tr_1'):
                c = getattr(self, cname, None)
                if c is not None:
                    combo_state[cname] = {
                        'options': list(getattr(c, 'options_list', [])),
                        'text': c.text() if hasattr(c, 'text') else (c.currentText() if hasattr(c, 'currentText') else ''),
                        'selected': set(getattr(c, 'selected_items', set())),
                    }

            drop0_files = self.drop_zone_0.get_files() if hasattr(self, 'drop_zone_0') and self.drop_zone_0 else []
            drop1_files = self.drop_zone_1.get_files() if hasattr(self, 'drop_zone_1') and self.drop_zone_1 else []
            drop0_streams = (
                self.drop_zone_0.get_audio_stream_selection()
                if hasattr(self, 'drop_zone_0') and self.drop_zone_0 and hasattr(self.drop_zone_0, 'get_audio_stream_selection')
                else {}
            )
            drop1_streams = (
                self.drop_zone_1.get_audio_stream_selection()
                if hasattr(self, 'drop_zone_1') and self.drop_zone_1 and hasattr(self.drop_zone_1, 'get_audio_stream_selection')
                else {}
            )
            for _dz_attr in ('drop_zone_0', 'drop_zone_1'):
                _dz_old = getattr(self, _dz_attr, None)
                if _dz_old is not None and hasattr(_dz_old, 'stop_probe_worker'):
                    try:
                        _dz_old.stop_probe_worker(wait_ms=200)
                    except Exception:
                        pass
            _to_old = getattr(self, 'w_track_options', None)
            if _to_old is not None and hasattr(_to_old, 'stop_track_worker'):
                try:
                    _to_old.stop_track_worker(wait_ms=0)
                except Exception:
                    pass
            welcome_script_txt = self.welcome_script_edit.toPlainText() if hasattr(self, 'welcome_script_edit') else ''
            editor_script_txt = self.text_script.toPlainText() if hasattr(self, 'text_script') else ''
            more_acc = self.tgl_more_accurate.isChecked() if hasattr(self, 'tgl_more_accurate') else False

            chapters = list(getattr(self, '_chapters', []) or [])
            cur_chap_idx = getattr(self, '_current_chapter_idx', -1)
            tb_chaps = list(self._title_bar.chapter_dropdown.options_list) if hasattr(self, '_title_bar') else []
            tb_chap_txt = self._title_bar.chapter_dropdown.currentText() if hasattr(self, '_title_bar') else ''
            tx_source = getattr(self, '_transcription_source', None)
            clips_layout = getattr(self, '_current_clips_layout', None)
            is_sbs_active = getattr(self, '_is_sbs_active', False)

            old_canvas = getattr(self, 'text_canvas', None)
            words_data = list(getattr(old_canvas, 'words_data', []) or []) if old_canvas else []
            for w in words_data:
                for k in ('_rect', '_ts_rect', '_calc_w', '_ts_calc_w'):
                    w.pop(k, None)
            sbs_mode = getattr(old_canvas, 'is_sbs_mode', False) if old_canvas else False
            sbs_rows = getattr(old_canvas, 'sbs_rows', None) if old_canvas else None
            sbs_hash = getattr(self, '_sbs_last_script_hash', None)
            import copy as _copy
            manual_edits = _copy.deepcopy(getattr(old_canvas, 'manual_edits', {}) or {}) if old_canvas else {}
            old_search = getattr(self, 'search_overlay', None)
            saved_search_query = old_search.search_input.text() if (old_search is not None and old_search.property("expanded")) else None

            scroll_ratio = 0.0
            if hasattr(self, 'scroll_area') and self.scroll_area:
                vbar = self.scroll_area.verticalScrollBar()
                if vbar and vbar.maximum() > 0:
                    scroll_ratio = float(vbar.value()) / float(vbar.maximum())

            active_left_id = None
            active_right_id = None
            for btn in self.findChildren(SidebarButton):
                if getattr(btn, 'is_active', False):
                    if btn.is_right_side:
                        active_right_id = btn.activity_id
                    else:
                        active_left_id = btn.activity_id

            active_marker_id = "bad"
            if hasattr(self, 'marker_btn_group') and self.marker_btn_group and self.marker_btn_group.checkedButton():
                active_marker_id = self.marker_btn_group.checkedButton().property("status_id") or "bad"

            ap_state = None
            if hasattr(self, 'audio_preview') and self.audio_preview:
                ap_state = self.audio_preview.export_state_for_rebuild()

            island_state = None
            if hasattr(self, 'top_island') and self.top_island:
                island_state = (
                    getattr(self.top_island, '_state', 'idle'),
                    getattr(self.top_island, '_title_text', ''),
                    getattr(self.top_island, '_percent_text', ''),
                )

            # 2. Tear down old unattached activity panels & central visual hierarchy cleanly (keep resolve_handler/engine untouched!)
            old_activities = dict(getattr(self, 'activities', {}) or {})
            self.activities = {}
            self.active_activity = None
            from PySide6.QtCore import QAbstractAnimation
            for act_w in old_activities.values():
                if act_w is None:
                    continue
                try:
                    for anim in act_w.findChildren(QAbstractAnimation):
                        try:
                            anim.stop()
                        except Exception:
                            pass
                    for tmr in act_w.findChildren(QTimer):
                        try:
                            tmr.stop()
                        except Exception:
                            pass
                    act_w.hide()
                    act_w.deleteLater()
                except RuntimeError:
                    pass

            st_tmr = getattr(self, '_status_timer', None)
            if st_tmr is not None and is_valid_qobj(st_tmr):
                try:
                    st_tmr.stop()
                except Exception:
                    pass
            if hasattr(self, 'top_island') and self.top_island is not None and is_valid_qobj(self.top_island) and hasattr(self.top_island, 'stop_and_cleanup'):
                try:
                    self.top_island.stop_and_cleanup()
                except Exception:
                    pass

            old_central = self.takeCentralWidget()
            if old_central is not None:
                try:
                    for anim in old_central.findChildren(QAbstractAnimation):
                        try:
                            anim.stop()
                        except Exception:
                            pass
                    for tmr in old_central.findChildren(QTimer):
                        try:
                            tmr.stop()
                        except Exception:
                            pass
                    if hasattr(self, 'top_island') and self.top_island is not None:
                        old_central.removeEventFilter(self.top_island)
                except Exception:
                    pass

            # 3. Rebuild workspace UI cleanly at new SCALE_FACTOR before hiding old central widget
            self._init_workspace_ui(prefs, is_rebuild=True)

            if old_central is not None:
                # Never call setParent(None) on old_central (contains QVideoWidget NSView) -
                # detaching it into a top-level window kicks macOS out of Fullscreen Space.
                old_central.hide()
                QTimer.singleShot(50, old_central.deleteLater)

            # 4. Restore dropdown caches, files, scripts, chapters, canvas & media without Resolve queries
            self.current_source_type = source_type
            if hasattr(self, 'welcome_page'):
                if hasattr(self.welcome_page, '_apply_source_mode'):
                    self.welcome_page._apply_source_mode(source_type, animated=False)
                self.welcome_page.switch_workspace_instant(welcome_idx)
                if welcome_stage == 'config' and hasattr(self.welcome_page, 'show_config'):
                    self.welcome_page.show_config(animated=False)
                elif hasattr(self.welcome_page, 'show_hub'):
                    self.welcome_page.show_hub(animated=False)
            for cname, st in combo_state.items():
                c = getattr(self, cname, None)
                if c is not None and st.get('options'):
                    c.options_list = list(st['options'])
                    if hasattr(c, 'selected_items'):
                        c.selected_items = set(st['selected'])
                    if hasattr(c, 'setText') and st.get('text'):
                        c.setText(st['text'])
            # INVARIANT (Point 11): Preserve FULL multi-file queue and audio stream selections across scale/lang rebuild.
            existing0 = [f for f in drop0_files if os.path.isfile(f)] if drop0_files else []
            if existing0 and hasattr(self, 'drop_zone_0') and self.drop_zone_0:
                self.drop_zone_0.set_files(existing0, emit=False, probe=True)
                if drop0_streams and hasattr(self.drop_zone_0, 'set_audio_stream_selection'):
                    self.drop_zone_0.set_audio_stream_selection(drop0_streams, emit=False)
            if drop1_files and hasattr(self, 'drop_zone_1') and self.drop_zone_1:
                existing1 = [f for f in drop1_files if os.path.isfile(f)]
                if existing1:
                    self.drop_zone_1.set_files(existing1, emit=False, probe=(not bool(existing0)))
                    merged_streams = drop1_streams or drop0_streams
                    if merged_streams and hasattr(self.drop_zone_1, 'set_audio_stream_selection'):
                        self.drop_zone_1.set_audio_stream_selection(merged_streams, emit=False)
            if hasattr(self, 'tgl_more_accurate'):
                self.tgl_more_accurate.setChecked(more_acc, animated=False)
            if welcome_script_txt and hasattr(self, 'welcome_script_edit'):
                self.welcome_script_edit.setPlainText(welcome_script_txt)
            if editor_script_txt and hasattr(self, 'text_script'):
                self.text_script.setPlainText(editor_script_txt)

            self._chapters = chapters
            self._current_chapter_idx = cur_chap_idx
            self._transcription_source = tx_source
            self._current_clips_layout = clips_layout
            self._is_sbs_active = is_sbs_active

            if tx_source and hasattr(self, '_title_bar'):
                tl_name = tx_source.get('timeline_name', '')
                tr_name = tx_source.get('tracks_summary', '')
                if tl_name or tr_name:
                    self._title_bar.set_source_info(tl_name, tr_name)
            if tb_chaps and hasattr(self, '_title_bar'):
                self._title_bar.chapter_dropdown.options_list = tb_chaps
                if tb_chap_txt:
                    self._title_bar.chapter_dropdown.setText(tb_chap_txt)
                self._title_bar.chapter_dropdown.setVisible(len(tb_chaps) > 1)

            if words_data and hasattr(self, 'text_canvas'):
                self.text_canvas.words_data = words_data
                # INVARIANT (Point 12A): Preserve manual_edits and active search query across scale/lang rebuild.
                self.text_canvas.manual_edits = manual_edits
                self._sbs_last_script_hash = sbs_hash
                if sbs_mode:
                    import algorithms as _alg
                    self.text_canvas.is_sbs_mode = True
                    if editor_script_txt.strip():
                        self.text_canvas.sbs_rows = _alg.build_side_by_side_alignment(editor_script_txt, words_data)
                    elif sbs_rows is not None:
                        self.text_canvas.sbs_rows = sbs_rows
                    for _w_name in (
                        'text_script', 'btn_import_script', 'btn_clear_script',
                        'btn_analyze_compare', 'btn_analyze_standalone', 'btn_side_by_side_compare',
                    ):
                        _w_obj = getattr(self, _w_name, None)
                        if _w_obj is not None:
                            _w_obj.hide()
                    if hasattr(self, 'sbs_active_card'):
                        self.sbs_active_card.show()
                    if hasattr(self, '_sbs_panel_spacer'):
                        self._sbs_panel_spacer.show()
                    if hasattr(self, 'btn_exit_sbs_text'):
                        self.btn_exit_sbs_text.show()
                self.text_canvas.invalidate_font_cache()
                self.text_canvas._calculate_layout()
                self.text_canvas.update()
            if saved_search_query is not None and getattr(self, 'search_overlay', None) is not None:
                self.search_overlay.open_search()
                if saved_search_query:
                    self.search_overlay.search_input.blockSignals(True)
                    try:
                        self.search_overlay.search_input.setText(saved_search_query)
                    finally:
                        self.search_overlay.search_input.blockSignals(False)
                    self.search_overlay.refresh_after_data_change()

            if hasattr(self, 'marker_btn_group') and self.marker_btn_group:
                for btn in self.marker_btn_group.buttons():
                    if btn.property("status_id") == active_marker_id:
                        btn.setChecked(True)
                        break

            if ap_state and hasattr(self, 'audio_preview'):
                self.audio_preview.restore_state_after_rebuild(ap_state)

            if words_data and not (ap_state and ap_state.get("waveform")):
                self._refresh_cut_preview()

            self.go_to_page(page_idx)

            if page_idx == 2:
                if active_left_id:
                    self._toggle_activity(active_left_id)
                if active_right_id:
                    self._toggle_activity(active_right_id)

            if scroll_ratio > 0.0 and hasattr(self, 'scroll_area') and self.scroll_area:
                vbar = self.scroll_area.verticalScrollBar()
                if vbar and vbar.maximum() > 0:
                    vbar.setValue(int(round(scroll_ratio * vbar.maximum())))

            if island_state and island_state[0] in ("working", "completed") and hasattr(self, 'top_island'):
                st_name, st_title, st_pct = island_state
                if st_name == "working":
                    try:
                        pct_int = int(str(st_pct).rstrip("%")) if st_pct else -1
                    except Exception:
                        pct_int = -1
                    self.top_island.show_progress(st_title, pct_int)
                else:
                    self.top_island.show()
                    self.top_island.set_completed(st_title)

            if hasattr(self, '_ensure_border_overlay'):
                self._ensure_border_overlay()
            self._sync_script_edit_height(animated=False)
            self._update_open_panel_widths()
        finally:
            self.setUpdatesEnabled(True)
            if self.layout():
                self.layout().activate()
            self.update()
            if self.isVisible():
                self.repaint()
            self._rebuilding_scale = False

    def moveEvent(self, event):
        super().moveEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'welcome_script_edit') and self.welcome_script_edit.isVisible():
            self._sync_script_edit_height(animated=False)
        self._update_open_panel_widths()
        if hasattr(self, 'audio_preview') and self.audio_preview and self.audio_preview.isVisible():
            if (
                not getattr(self.audio_preview, 'is_collapsed', False)
                and hasattr(self.audio_preview, '_apply_modularity_state')
                and (getattr(self.audio_preview, 'show_video', False) or getattr(self.audio_preview, 'show_timeline', False))
            ):
                target_h, vid_w = self.audio_preview._get_media_target_size()
                if (
                    self.audio_preview.video_preview_widget.height() != target_h
                    or self.audio_preview.video_preview_widget.width() != vid_w
                ):
                    self.audio_preview._apply_modularity_state()
            self.audio_preview.update_seek_margins()

    def _update_open_panel_widths(self):
        return self._get_workspace_ctrl().update_open_panel_widths()

    def animate_script_edit_height(self, target_h: int, duration: int = 260):
        return self._get_workspace_ctrl().animate_script_edit_height(target_h, duration)

    def _sync_script_edit_height(self, animated: bool = False, duration: int = 0):
        return self._get_workspace_ctrl().sync_script_edit_height(animated, duration)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self._enforce_native_always_on_top()

    def _enforce_native_always_on_top(self):
        return self._get_workspace_ctrl().enforce_native_always_on_top()

    def _apply_always_on_top(self, enable: bool):
        return self._get_workspace_ctrl().apply_always_on_top(enable)

    def set_panel_headers_visible(self, visible: bool) -> None:
        return self._get_workspace_ctrl().set_panel_headers_visible(visible)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_sidebars(self, run_crash_check: bool = True):
        return self._get_workspace_ctrl().build_sidebars(run_crash_check=run_crash_check)

        
    def _check_crash_recovery(self):
        return _ensure_lifecycle_ctrl(self).check_crash_recovery()

    def _build_central_workspace(self):
        return self._get_workspace_ctrl().build_central_workspace()

    def _toggle_activity(self, activity_id: str):
        return self._get_workspace_ctrl().toggle_activity(activity_id)

    def _save_sidebar_layout(self):
        return self._get_workspace_ctrl().save_sidebar_layout()

    def _restore_sidebar_layout(self):
        return self._get_workspace_ctrl().restore_sidebar_layout()

    def _build_activities(self):
        return self._get_workspace_ctrl().build_activities()

    def _is_input_widget(self, w=None):
        return self._get_workspace_ctrl().is_input_widget(w)

    def _update_shortcut_enabled_states(self):
        return self._get_workspace_ctrl().update_shortcut_enabled_states()

    def _get_configured_shortcuts_dict(self) -> dict:
        return self._get_workspace_ctrl().get_configured_shortcuts_dict()

    def _cancel_cursor_follow(self) -> None:
        return self._get_workspace_ctrl().cancel_cursor_follow()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        handled = self._get_workspace_ctrl().handle_event_filter(watched, event)
        if handled is not None:
            return handled
        return super().eventFilter(watched, event)


    # Removed deprecated _on_nav_script and _on_nav_analysis

    # ------------------------------------------------------------------
    # UI Logic Methods
    # ------------------------------------------------------------------

    def _jump_playhead(self, timestamp_s):
        if getattr(self, 'current_source_type', 'resolve') == 'file':
            return
        rh = getattr(self.engine, 'resolve_handler', None) if self.engine else None
        if not rh or not rh.is_connected(): return
        
        tl_name = None
        if getattr(self, '_current_chapter_idx', -1) >= 0 and self._chapters:
            tl_name = self._chapters[self._current_chapter_idx].get("tl_name")
        elif getattr(self, '_transcription_source', None):
            tl_name = self._transcription_source.get("timeline_name")
        
        rh.jump_to_seconds(timestamp_s, timeline_name=tl_name, async_exec=True)

    def _on_waveform_seek_requested(self, timestamp_s: float, sync_resolve: bool = False):
        """
        Handles playhead seek / scrubbing from the WaveformTimelineWidget.
        Synchronizes the local BadWords audio player.
        Only syncs DaVinci Resolve playhead if explicitly requested (e.g. Ctrl + Click).
        """
        # 1. Update local audio preview playback position
        if hasattr(self, 'audio_preview') and self.audio_preview:
            audio_pos_s = timestamp_s
            if getattr(self.audio_preview, 'clean_ops', None):
                audio_pos_s = self.audio_preview._original_to_audio_time(timestamp_s)
            self.audio_preview.set_position_ms(int(audio_pos_s * 1000))

        # 2. Update DaVinci Resolve playhead ONLY when explicitly requested via shortcut (Ctrl + Click)
        if sync_resolve:
            self._jump_playhead(timestamp_s)

    def _on_import_script(self):
        from PySide6.QtWidgets import QFileDialog
        from engine.script_reader import read_script_file

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.txt("dlg_import_script_title", "Import Script"),
            "",
            self.txt("dlg_import_script_filter", "Script Files (*.txt *.docx *.pdf);;All Files (*)"),
        )
        if not file_path:
            return

        res = read_script_file(file_path)
        if not res.ok:
            # INVARIANT (Point 9, Decision 4A): Never paste English error strings into text_script;
            # display a localized warning dialog and preserve existing script content unchanged.
            err_map = {
                "encrypted": self.txt(
                    "msg_script_import_encrypted",
                    "This file is password-protected or encrypted and cannot be imported. Save an unprotected copy and try again.",
                ),
                "empty_pdf": self.txt(
                    "msg_script_import_empty_pdf",
                    "This PDF contains no selectable text (it looks like a scanned image). Please export it with text or paste the script manually.",
                ),
                "empty_file": self.txt(
                    "msg_script_import_empty_file",
                    "The selected script file is empty.",
                ),
                "encoding_error": self.txt(
                    "msg_script_import_encoding",
                    "Could not decode text encoding in this file. Please save it as UTF-8 and try again.",
                ),
                "missing_pypdf": self.txt(
                    "msg_script_import_missing_pypdf",
                    "PDF import component (pypdf) is missing. Run Repair or paste the script text manually.",
                ),
            }
            msg = err_map.get(
                res.error_code,
                self.txt(
                    "msg_script_import_corrupt",
                    "Could not read the selected script file. Check that it is a valid .txt, .docx, or .pdf document.",
                ),
            )
            dlg = CustomMsgBox(self, self.txt("msg_warning"), msg, self.txt("btn_ok"))
            dlg.exec()
            return

        # INVARIANT (Point 9): Always use setPlainText() so bracketed script notes like <pause> or <B-roll>
        # are never misinterpreted or stripped as HTML tags.
        self.text_script.setPlainText(res.text)

    def _on_clear_script(self):
        self.text_script.clear()

    def _finalize_analysis_words(self, updated_words, pre_words=None, pre_manual=None):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).finalize_analysis_words(
            updated_words, pre_words=pre_words, pre_manual=pre_manual
        )

    def _on_analyze_compare(self):
        if getattr(self, '_analyze_thread', None) is not None and self._analyze_thread.isRunning():
            return
        if getattr(self, '_sbs_thread', None) is not None and self._sbs_thread.isRunning():
            return

        script_text = self.text_script.toPlainText().strip()
        if not script_text:
            dlg = CustomMsgBox(self, self.txt("msg_warning"), self.txt("msg_please_import_or_paste_a"), self.txt("btn_ok"))
            dlg.exec()
            return
            
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            dlg = CustomMsgBox(self, self.txt("msg_warning"), self.txt("msg_no_active_transcription_t"), self.txt("btn_ok"))
            dlg.exec()
            return
            
        self.editor_view_stack.setCurrentIndex(1)
        if hasattr(self, 'sbs_loading_bar'):
            self.sbs_loading_bar.set_value(-1)

        import copy
        import algorithms
        curr_script_hash = algorithms.compute_script_hash(script_text)
        pre_words = copy.deepcopy(self.text_canvas.words_data)
        pre_manual = copy.deepcopy(getattr(self.text_canvas, 'manual_edits', {}))
        work_words = copy.deepcopy(self.text_canvas.words_data)
            
        def _finish_analyze(updated_words, err_msg):
            self._analyze_thread = None
            if err_msg:
                self._show_transcript_view()
                dlg = CustomMsgBox(
                    self,
                    self.txt("msg_warning"),
                    self.txt("msg_script_compare_failed", "Script comparison could not finish. Your existing markings were kept safe."),
                    self.txt("btn_ok"),
                )
                dlg.exec()
                return
            self._sbs_last_script_hash = curr_script_hash
            self._finalize_analysis_words(updated_words, pre_words=pre_words, pre_manual=pre_manual)
            self._show_transcript_view()
            QTimer.singleShot(150, lambda: self.editor_view_stack.setCurrentIndex(0))
            
        from PySide6.QtCore import QThread, Signal as _Signal
        
        class _AnalyzeThread(QThread):
            finished_ok = _Signal(list, str)
            
            def __init__(self, engine, script_text, current_words):
                super().__init__()
                self.engine = engine
                self.script_text = script_text
                self.current_words = current_words
                
            def run(self):
                updated_words = self.engine.run_comparison_analysis(self.script_text, self.current_words)
                err_msg = str(getattr(self.engine, 'last_compare_error', '') or '')
                self.finished_ok.emit(list(updated_words), err_msg)
                
        self._analyze_thread = _AnalyzeThread(self.engine, script_text, work_words)
        self._analyze_thread.finished_ok.connect(_finish_analyze)
        self._analyze_thread.start()

    def _on_side_by_side_compare(self):
        if getattr(self, '_sbs_thread', None) is not None and self._sbs_thread.isRunning():
            return
        if getattr(self, '_analyze_thread', None) is not None and self._analyze_thread.isRunning():
            return

        if getattr(self, '_is_sbs_active', False):
            self._exit_side_by_side()
            return

        script_text = self.text_script.toPlainText().strip()
        if not script_text:
            dlg = CustomMsgBox(self, self.txt("msg_warning"), self.txt("msg_please_import_or_paste_a"), self.txt("btn_ok"))
            dlg.exec()
            return

        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            dlg = CustomMsgBox(self, self.txt("msg_warning"), self.txt("msg_no_active_transcription_t"), self.txt("btn_ok"))
            dlg.exec()
            return

        self._is_sbs_active = True

        self.text_script.hide()
        self.btn_import_script.hide()
        self.btn_clear_script.hide()
        self.btn_analyze_compare.hide()
        self.btn_analyze_standalone.hide()
        self.btn_side_by_side_compare.hide()

        if hasattr(self, 'sbs_active_card'):
            self.sbs_active_card.show()
        if hasattr(self, '_sbs_panel_spacer'):
            self._sbs_panel_spacer.show()
        self.btn_exit_sbs_text.show()

        for widget in self.findChildren(SidebarButton):
            if not widget.is_right_side and widget.is_active:
                widget.set_active(False)
        self._sbs_left_was_visible = self._panel_left.isVisible()
        self._sbs_left_sizes = self._main_h_splitter.sizes()
        self._panel_left.hide()

        self.editor_view_stack.setCurrentIndex(1)
        if hasattr(self, 'sbs_loading_bar'):
            self.sbs_loading_bar.set_value(-1)

        import algorithms
        curr_script_hash = algorithms.compute_script_hash(script_text)

        import copy
        pre_words = copy.deepcopy(self.text_canvas.words_data)
        pre_manual = copy.deepcopy(getattr(self.text_canvas, 'manual_edits', {}))

        def _finish_sbs(updated_words, err_msg):
            self._sbs_thread = None
            if err_msg:
                self._exit_side_by_side()
                self._show_transcript_view()
                dlg = CustomMsgBox(
                    self,
                    self.txt("msg_warning"),
                    self.txt("msg_script_compare_failed", "Script comparison could not finish. Your existing markings were kept safe."),
                    self.txt("btn_ok"),
                )
                dlg.exec()
                return
            self._sbs_last_script_hash = curr_script_hash
            self.text_canvas.is_sbs_mode = True
            # Route through _finalize_analysis_words so Undo snapshot, segment rebuild,
            # SBS row binding, waveform timeline, cut preview, and autosave all stay 100% consistent.
            self._finalize_analysis_words(updated_words, pre_words=pre_words, pre_manual=pre_manual)
            if hasattr(self, 'sbs_loading_bar'):
                self.sbs_loading_bar.set_value(100)
            QTimer.singleShot(150, lambda: self.editor_view_stack.setCurrentIndex(0))

        # Fast-path cache ONLY when script hash matches AND words_data carries valid script_word_idx mappings.
        if (
            getattr(self, '_sbs_last_script_hash', None) == curr_script_hash
            and algorithms.has_valid_script_mapping(self.text_canvas.words_data)
        ):
            self.text_canvas.is_sbs_mode = True
            self.text_canvas.sbs_rows = algorithms.build_side_by_side_alignment(script_text, self.text_canvas.words_data)
            self.text_canvas._calculate_layout()
            self.text_canvas.update()
            if hasattr(self, 'sbs_loading_bar'):
                self.sbs_loading_bar.set_value(100)
            QTimer.singleShot(150, lambda: self.editor_view_stack.setCurrentIndex(0))
        else:
            from PySide6.QtCore import QThread, Signal as _Signal
            
            class _SBSThread(QThread):
                finished_ok = _Signal(object, str)
                
                def __init__(self, engine, script_text, current_words):
                    super().__init__()
                    self.engine = engine
                    self.script_text = script_text
                    self.current_words = current_words
                    
                def run(self):
                    updated_words = self.engine.run_comparison_analysis(self.script_text, self.current_words)
                    err_msg = str(getattr(self.engine, 'last_compare_error', '') or '')
                    self.finished_ok.emit(list(updated_words), err_msg)

            self._sbs_thread = _SBSThread(self.engine, script_text, copy.deepcopy(self.text_canvas.words_data))
            self._sbs_thread.finished_ok.connect(_finish_sbs)
            self._sbs_thread.start()

    def _exit_side_by_side(self):
        self._is_sbs_active = False
        if hasattr(self, 'text_canvas') and self.text_canvas is not None:
            self.text_canvas.is_sbs_mode = False
            self.text_canvas._calculate_layout()
            self.text_canvas.update()
        
        if hasattr(self, 'sbs_active_card'):
            self.sbs_active_card.hide()
        if hasattr(self, '_sbs_panel_spacer'):
            self._sbs_panel_spacer.hide()
        if hasattr(self, 'btn_exit_sbs_text'):
            self.btn_exit_sbs_text.hide()

        for _w_name in (
            'text_script', 'btn_import_script', 'btn_clear_script',
            'btn_analyze_compare', 'btn_analyze_standalone', 'btn_side_by_side_compare',
        ):
            _w_obj = getattr(self, _w_name, None)
            if _w_obj is not None:
                _w_obj.show()

        # Restore left panel
        if getattr(self, '_sbs_left_was_visible', False) and hasattr(self, '_panel_left'):
            self._panel_left.show()
            if hasattr(self, '_sbs_left_sizes') and hasattr(self, '_main_h_splitter'):
                self._main_h_splitter.setSizes(self._sbs_left_sizes)

    def _on_cut_now_clicked(self, color_name):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).on_cut_now_clicked(color_name)

    def _offer_assemble_without(self, color_name, localized_color_name, tl_name):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).offer_assemble_without(
            color_name, localized_color_name, tl_name
        )

    def _on_analyze_standalone(self):
        if getattr(self, '_standalone_worker', None) is not None and self._standalone_worker.isRunning():
            return
        if getattr(self, '_analyze_thread', None) is not None and self._analyze_thread.isRunning():
            return
        if getattr(self, '_sbs_thread', None) is not None and self._sbs_thread.isRunning():
            return
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            dlg = CustomMsgBox(self, self.txt("msg_warning"), self.txt("msg_no_active_transcription_t"), self.txt("btn_ok"))
            dlg.exec()
            return

        if hasattr(self, 'editor_view_stack') and self.editor_view_stack is not None:
            self.editor_view_stack.setCurrentIndex(1)
        if hasattr(self, 'sbs_loading_bar') and self.sbs_loading_bar is not None:
            self.sbs_loading_bar.set_value(-1)

        prefs = self.engine.load_preferences() or {}
        show_inaudible = prefs.get('show_inaudible', True)

        import copy
        pre_words = [dict(w) if isinstance(w, dict) else w for w in self.text_canvas.words_data]
        pre_manual = copy.deepcopy(getattr(self.text_canvas, 'manual_edits', {}))
        work_words = [dict(w) if isinstance(w, dict) else w for w in self.text_canvas.words_data]

        class _StandaloneWorker(QThread):
            finished_ok = Signal(object)
            failed = Signal(str)

            def __init__(self, eng, w_list, show_inaud, parent=None):
                super().__init__(parent)
                self._eng = eng
                self._w_list = w_list
                self._show_inaud = show_inaud

            def run(self):
                try:
                    updated, _ = self._eng.run_standalone_analysis(self._w_list, self._show_inaud)
                    self.finished_ok.emit(updated)
                except Exception as exc:
                    self.failed.emit(str(exc))

        for _btn_attr in ('btn_analyze_standalone', 'btn_analyze_compare', 'btn_side_by_side_compare'):
            _btn = getattr(self, _btn_attr, None)
            if _btn is not None and is_valid_qobj(_btn):
                _btn.setEnabled(False)

        worker = _StandaloneWorker(self.engine, work_words, show_inaudible, parent=self)
        self._standalone_worker = worker

        def _cleanup_worker():
            for _btn_attr in ('btn_analyze_standalone', 'btn_analyze_compare', 'btn_side_by_side_compare'):
                _btn = getattr(self, _btn_attr, None)
                if _btn is not None and is_valid_qobj(_btn):
                    _btn.setEnabled(True)
            if getattr(self, '_standalone_worker', None) is worker:
                self._standalone_worker = None
            if is_valid_qobj(worker):
                worker.deleteLater()

        def _on_ok(updated_words):
            _cleanup_worker()
            if getattr(self, '_is_closing', False) or not is_valid_qobj(self):
                return
            try:
                self._finalize_analysis_words(updated_words, pre_words=pre_words, pre_manual=pre_manual)
            except Exception as exc:
                from osdoc import log_error
                log_error(f"[StandaloneWorker] Finalize failed: {exc}")
            finally:
                if not getattr(self, '_is_closing', False) and is_valid_qobj(self):
                    bar = getattr(self, 'sbs_loading_bar', None)
                    if bar is not None and is_valid_qobj(bar):
                        bar.set_value(100)

                    def _finish_view():
                        if getattr(self, '_is_closing', False) or not is_valid_qobj(self):
                            return
                        if hasattr(self, '_show_transcript_view'):
                            self._show_transcript_view()
                        evs = getattr(self, 'editor_view_stack', None)
                        if evs is not None and is_valid_qobj(evs):
                            evs.setCurrentIndex(0)

                    QTimer.singleShot(150, _finish_view)

        def _on_err(err_msg):
            _cleanup_worker()
            from osdoc import log_error
            log_error(f"[StandaloneWorker] Failed: {err_msg}")
            if hasattr(self, 'editor_view_stack') and is_valid_qobj(self.editor_view_stack):
                self.editor_view_stack.setCurrentIndex(0)
            if hasattr(self, '_show_transcript_view'):
                self._show_transcript_view()
            dlg = CustomMsgBox(
                self,
                self.txt("msg_warning"),
                self.txt("msg_standalone_analysis_failed", "Retake analysis could not finish. Your existing markings were kept safe."),
                self.txt("btn_ok"),
            )
            dlg.exec()

        worker.finished_ok.connect(_on_ok)
        worker.failed.connect(_on_err)
        worker.start()

    def _switch_chapter(self, chapter_name):
        if not self._chapters: return
        
        target_idx = -1
        for i, ch in enumerate(self._chapters):
            if ch.get("name") == chapter_name:
                target_idx = i
                break
                
        if target_idx == -1: return
        # Sync active chapter words before switching away so single-chapter edits are never lost.
        prev_idx = getattr(self, '_current_chapter_idx', -1)
        if 0 <= prev_idx < len(self._chapters) and hasattr(self, 'text_canvas') and self.text_canvas.words_data:
            self._chapters[prev_idx]['words'] = self._get_clean_words_data()
        self._current_chapter_idx = target_idx
        if getattr(self, 'undo_manager', None) is not None:
            self.undo_manager.clear()
        
        import copy
        ch = self._chapters[target_idx]
        ch_words = copy.deepcopy(ch.get("words", []))
        self.text_canvas.load_data(ch_words)
        
        tl_name = ch.get("tl_name", "")
        track_label = f"A1: {tl_name}" if tl_name else self.txt("lbl_a1_timeline_audio", "A1: Timeline Audio")
        if ch_words and ch_words[0].get("meta_audio_path") and hasattr(self, 'waveform_timeline') and self.waveform_timeline:
            self.waveform_timeline.load_from_audio(ch_words[0]["meta_audio_path"], track_name=track_label)
        elif hasattr(self, 'waveform_timeline') and self.waveform_timeline:
            self.waveform_timeline.set_track_info(track_label)
        
        # Sync DaVinci
        prefs = self.engine.load_preferences() or {}
        if prefs.get("sync_davinci_chapter", True):
            tl_name = ch.get("tl_name")
            if tl_name and self.resolve_handler:
                try:
                    self.resolve_handler.set_current_timeline(tl_name, async_exec=True)
                except Exception:
                    pass

    def _on_auto_filler_toggled(self, is_checked):
        prefs = self.engine.load_preferences() or {}
        if prefs.get('auto_filler_enabled') != bool(is_checked):
            prefs['auto_filler_enabled'] = bool(is_checked)
            self.engine.save_preferences(prefs)
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            return
        import algorithms
        fillers = prefs.get('filler_words', config.DEFAULT_BAD_WORDS)

        # Apply filler logic directly to the current state (touches ONLY filler words)
        if hasattr(algorithms, 'apply_auto_filler_logic'):
            updated_words = algorithms.apply_auto_filler_logic(self.text_canvas.words_data, fillers, is_checked)
            self.text_canvas.words_data = updated_words
            self.text_canvas.update()
            self._refresh_cut_preview()

    def _on_save_inline_fillers(self):
        raw_text = self.txt_fillers.toPlainText()
        new_fillers = [w.strip() for w in raw_text.split(',') if w.strip()]
        
        prefs = self.engine.load_preferences() or {}
        prefs['filler_words'] = new_fillers
        self.engine.save_preferences(prefs)
        
        # Provide visual feedback on the button
        self.btn_save_fillers.setText(self.txt("txt_saved"))
        from PySide6.QtCore import QTimer
        QTimer.singleShot(1500, lambda: self.btn_save_fillers.setText(self.txt("txt_save")))
        
        # Trigger real-time update if auto filler is currently active
        if hasattr(self, 'tgl_auto_filler') and self.tgl_auto_filler.isChecked() and hasattr(self, 'text_canvas') and self.text_canvas.words_data:
            import algorithms
            if hasattr(algorithms, 'apply_auto_filler_logic'):
                updated_words = algorithms.apply_auto_filler_logic(self.text_canvas.words_data, new_fillers, True)
                self.text_canvas.words_data = updated_words
                self.text_canvas.update()
                self._refresh_cut_preview()

    def _on_reset_inline_fillers(self):
        self.txt_fillers.setText(", ".join(config.DEFAULT_BAD_WORDS))
        self._on_save_inline_fillers()

    def _on_fillers_text_changed(self):
        # Auto-Resize: Document height + 1 line height
        doc_height = self.txt_fillers.document().size().height()
        from PySide6.QtGui import QFontMetrics
        line_height = QFontMetrics(self.txt_fillers.font()).lineSpacing()
        
        calc_height = int(doc_height + line_height + config.S(10))
        min_h = config.S(110)
        max_h = config.S(240)
        new_height = max(min_h, min(calc_height, max_h))
        self.txt_fillers.setFixedHeight(new_height)
        
        # Word count calculation
        raw_text = self.txt_fillers.toPlainText()
        words = [w.strip() for w in raw_text.split(',') if w.strip()]
        count = len(words)
        
        self.lbl_filler_count.setText(f"{count} / 150 {self.txt('lbl_words')}")
        
        if count > 150:
            self.lbl_filler_count.setStyleSheet(f"color: #ed4245; font-size: {config.FS_PX(9)}px; font-weight: bold;")
            self.btn_save_fillers.setEnabled(False)
        else:
            self.lbl_filler_count.setStyleSheet(f"color: #888888; font-size: {config.FS_PX(9)}px;")
            self.btn_save_fillers.setEnabled(True)

    def _get_clean_words_data(self):
        """Returns a deep-copy of words_data stripped of all PySide6 UI objects (keys starting with '_')."""
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            return []
            
        clean_data = []
        for w in self.text_canvas.words_data:
            # Keep native Python types and _is_hallucination flag; strip transient UI markers like _rect, _ts_rect, _display_text
            clean_w = {k: v for k, v in w.items() if not k.startswith('_') or k == '_is_hallucination'}
            clean_data.append(clean_w)
        return clean_data

    def _build_data_packet(self, *, fast_shallow: bool = False):
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            return None
        cur_ch_idx = getattr(self, '_current_chapter_idx', -1)
        chapters_src = getattr(self, '_chapters', []) or []
        if fast_shallow:
            # INVARIANT (Point 12B): Take fast C-level shallow copies on the GUI thread;
            # AudioEngine._optimize_words_floats() strips transient '_' UI keys on the background worker.
            clean_words = [w.copy() for w in self.text_canvas.words_data]
        else:
            clean_words = self._get_clean_words_data()
            if 0 <= cur_ch_idx < len(chapters_src):
                chapters_src[cur_ch_idx]['words'] = clean_words

        analysis_time = ""
        if hasattr(self, 'lbl_analysis_duration') and self.lbl_analysis_duration.isVisible():
            analysis_time = getattr(self, '_last_analysis_time_raw', None)
            if not analysis_time:
                import re
                time_match = re.search(r'\d+:\d+', self.lbl_analysis_duration.text())
                analysis_time = time_match.group(0) if time_match else self.lbl_analysis_duration.text()

        # Reuse clean_words for the active chapter instead of re-filtering 45k dicts a second time!
        chapters_out = []
        for idx, ch in enumerate(chapters_src):
            if idx == cur_ch_idx:
                chapters_out.append({**ch, "words": clean_words})
            elif fast_shallow:
                chapters_out.append({**ch, "words": [w.copy() for w in ch.get("words", [])]})
            else:
                chapters_out.append({
                    **ch,
                    "words": [
                        {k: v for k, v in w.items() if not k.startswith('_') or k == '_is_hallucination'}
                        for w in ch.get("words", [])
                    ],
                })

        return {
            "words_data": clean_words,
            "chapters": chapters_out,
            "current_chapter_idx": cur_ch_idx,
            "script_content": getattr(self, 'text_script', None).toPlainText() if hasattr(self, 'text_script') else "",
            "transcription_source": getattr(self, '_transcription_source', None),
            "auto_cut_colors": self._get_active_auto_cut_colors(),
            "sbs_cache": None,
            "analysis_time": analysis_time,
        }

    def mark_project_dirty(self, reason: str = "") -> None:
        tracker = getattr(self, "project_dirty_tracker", None)
        if tracker is not None:
            tracker.mark_dirty(reason)

    def mark_project_clean(self, saved_path=None) -> None:
        tracker = getattr(self, "project_dirty_tracker", None)
        if tracker is not None:
            tracker.mark_clean(saved_path)

    def has_unsaved_project_changes(self) -> bool:
        tracker = getattr(self, "project_dirty_tracker", None)
        if not tracker or not tracker.is_dirty:
            return False
        canvas = getattr(self, "text_canvas", None)
        return bool(canvas is not None and getattr(canvas, "words_data", None))

    def _get_project_library_max_projects(self) -> int:
        try:
            prefs = self.engine.load_preferences() or {}
            raw = prefs.get("project_library_max_projects", 20)
            if isinstance(raw, bool):
                return 20
            return max(0, int(raw))
        except Exception:
            return 20

    def open_library_project(self, project_id: str) -> bool:
        """Open a saved project from self.project_library, binding autosave to its existing slot."""
        lib = getattr(self, "project_library", None)
        if lib is None:
            return False
        entry = lib.get_project(project_id)
        if not entry:
            return False
        bws_path = entry.get("bws_path")
        if not bws_path or not os.path.isfile(bws_path):
            return False
        self._pending_library_project_id = entry["project_id"]
        self._on_import_project(override_path=bws_path)
        return True

    def _schedule_project_autosave(self, reason: str = "", *, immediate: bool = False) -> None:
        self.mark_project_dirty(reason)
        mgr = getattr(self, "autosave_manager", None)
        if mgr is not None and hasattr(mgr, "schedule"):
            try:
                mgr.schedule(self._build_autosave_payload, immediate=immediate)
            except TypeError:
                mgr.schedule(self._build_autosave_payload)

    def _resolve_active_audio_path(self, words=None):
        if words and isinstance(words[0], dict) and words[0].get("meta_audio_path"):
            return words[0].get("meta_audio_path")
        audio_path = getattr(self, '_current_audio_file', None)
        if not audio_path:
            ap = getattr(self, 'audio_preview', None)
            if ap is not None:
                audio_path = getattr(ap, 'original_audio_path', None)
        if not audio_path:
            eng = getattr(self, 'engine', None)
            if eng is not None:
                audio_path = getattr(eng, 'current_analysis_audio_path', None)
        return audio_path

    def _build_autosave_payload(self):
        packet = self._build_data_packet(fast_shallow=True)
        bws_extras = {
            "drt_path": getattr(self, '_extracted_drt_path', None),
            "xml_path": getattr(self, '_extracted_xml_path', None),
            "media_inventory": getattr(self, '_media_inventory', []),
            "assembly_recipe": getattr(self, '_assembly_recipe', None),
            # In autosave we skip exactly re-computing the fingerprint to avoid DaVinci lag, it will rely on timeline name during recovery
        }

        bws_extras["audio_path"] = self._resolve_active_audio_path(
            packet.get("words_data", []) if isinstance(packet, dict) else None
        )

        return packet, bws_extras

    def _on_export_project(self) -> bool:
        packet = self._build_data_packet()
        if not packet:
            return False
        from PySide6.QtWidgets import QFileDialog
        import os

        saves_dir = getattr(self.engine.os_doc, 'saves_dir', os.path.join(self.engine.os_doc.install_dir, "saves"))
        os.makedirs(saves_dir, exist_ok=True)

        # SMART TIMELINE / FILE NAMING
        snap = packet.get("transcription_source") or {}
        timeline_name = derive_project_display_name(packet, default="Project")
        safe_stem = sanitize_project_filename_stem(timeline_name, default="Project")
        default_filename = f"BadWords_{safe_stem}.bws"

        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            self.txt("btn_export_project"),
            os.path.join(saves_dir, default_filename),
            "BadWords Save (*.bws);;JSON Files (*.json)",
        )
        if not path:
            return False

        low_path = path.lower()
        if not low_path.endswith(".bws") and not low_path.endswith(".json"):
            if selected_filter and "json" in selected_filter.lower():
                path = f"{path}.json"
            else:
                path = f"{path}.bws"

        try:
            if path.lower().endswith('.json'):
                self.engine.save_project_state(path, packet)
            else:
                # Gather .bws specific data
                words = packet.get("words_data", [])
                audio_path = self._resolve_active_audio_path(words)

                is_file_mode = (
                    (snap.get("source_type") == "file")
                    or (getattr(self, 'current_source_type', 'resolve') == 'file')
                )

                drt_path = getattr(self, '_extracted_drt_path', None)
                if not is_file_mode and not drt_path and hasattr(self, 'engine') and hasattr(self, 'resolve_handler') and self.resolve_handler:
                    drt_path = self.engine.export_source_drt(timeline_name)
                    self._extracted_drt_path = drt_path

                # Re-compute fingerprint in case it changed since import/transcription
                timeline_fingerprint = None
                if not is_file_mode and hasattr(self, 'resolve_handler') and self.resolve_handler:
                    timeline_fingerprint = self.resolve_handler.compute_timeline_fingerprint(timeline_name)

                # If we don't have media inventory, build it now
                media_inventory = getattr(self, '_media_inventory', [])
                if not media_inventory:
                    source_files = snap.get("source_files")
                    if not source_files and not is_file_mode and hasattr(self, 'resolve_handler') and self.resolve_handler:
                        try:
                            t_name = snap.get("timeline_name", "")
                            t_indices = snap.get("track_indices", [])
                            source_files = self.resolve_handler.get_timeline_source_files(t_name, t_indices)
                            if source_files:
                                snap["source_files"] = source_files
                        except Exception as e:
                            from osdoc import log_error as _le
                            _le(f"_on_export_project: get_timeline_source_files failed: {e}")
                    if source_files:
                        media_inventory = self.engine.build_media_inventory(source_files)
                        self._media_inventory = media_inventory

                recipe = getattr(self, '_assembly_recipe', None)
                xml_path = getattr(self, '_extracted_xml_path', None)
                if not is_file_mode and getattr(self, 'resolve_handler', None) and self.resolve_handler.is_connected() and getattr(self, '_transcription_source', None):
                    tl_name = self._transcription_source.get("timeline_name")
                    if tl_name and (not xml_path or not os.path.exists(xml_path)):
                        try:
                            from engine.frame_math import sanitize_exchange_basename
                            from osdoc import get_resolve_exchange_temp_dir
                            temp_dir = get_resolve_exchange_temp_dir(self.engine.os_doc, self.resolve_handler)
                            safe_xml_stem = sanitize_exchange_basename(tl_name)
                            cand_xml = os.path.join(temp_dir, f"bws_source_{safe_xml_stem}.xml")
                            if self.resolve_handler.export_timeline_xml(tl_name, cand_xml):
                                xml_path = cand_xml
                                self._extracted_xml_path = xml_path
                                if hasattr(self.engine.os_doc, "register_active_temp_path"):
                                    try:
                                        self.engine.os_doc.register_active_temp_path(xml_path)
                                    except Exception:
                                        pass
                        except Exception as xe:
                            from osdoc import log_error as _le
                            _le(f"_on_export_project: xml fallback export failed: {xe}")

                self.engine.save_bws(
                    path, packet,
                    audio_path=audio_path,
                    drt_path=drt_path,
                    assembly_recipe=recipe,
                    timeline_fingerprint=timeline_fingerprint,
                    media_inventory=media_inventory,
                    xml_path=xml_path
                )

            self.mark_project_clean(path)
            self._show_temporary_status(self.txt("msg_transcript_exported"))
            return True
        except Exception as e:
            from osdoc import log_error as _le
            _le(f"_on_export_project error: {e}")
            CustomMsgBox(
                self,
                self.txt("lbl_error"),
                f"{self.txt('msg_save_project_failed', 'Failed to save project')}:\n{e}",
                self.txt("btn_ok"),
            ).exec()
            return False

    def _build_transcript_plaintext(self):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).build_transcript_plaintext()

    def _on_export_transcript_txt(self, exclude_cuts: bool = False):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).on_export_transcript_txt(
            exclude_cuts=exclude_cuts
        )

    def _on_export_transcript_txt_clean(self):
        return self._on_export_transcript_txt(exclude_cuts=True)

    def _on_copy_transcript_clipboard(self, exclude_cuts: bool = False):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).on_copy_transcript_clipboard(
            exclude_cuts=exclude_cuts
        )

    def _on_copy_transcript_clipboard_clean(self):
        return self._on_copy_transcript_clipboard(exclude_cuts=True)

    def _sync_transcript_menu_state(self):
        """Synchronizes hidden-words count and marker toggle state in the macOS native Transcript menu."""
        if not hasattr(self, '_mac_action_hidden_words'):
            return
        canvas = getattr(self, 'text_canvas', None)
        hidden_count = len(canvas.get_hidden_words()) if (canvas and hasattr(canvas, 'get_hidden_words')) else 0
        locked = (
            bool(canvas._is_word_edit_locked_streaming())
            if (canvas and hasattr(canvas, '_is_word_edit_locked_streaming'))
            else bool(getattr(self, '_is_live_transcribing', False))
        )
        tpl = self.txt("titlebar_hidden_words", "Hidden words ({count})...")
        self._mac_action_hidden_words.setText(tpl.replace("{count}", str(hidden_count)))
        self._mac_action_hidden_words.setEnabled((hidden_count > 0) and (not locked))
        if hasattr(self, '_mac_action_toggle_hidden_markers'):
            eng = getattr(self, 'engine', None)
            prefs = eng.load_preferences() if (eng and hasattr(eng, 'load_preferences')) else {}
            self._mac_action_toggle_hidden_markers.setText(
                self.txt("titlebar_show_hidden_markers", "Show hidden word markers")
            )
            self._mac_action_toggle_hidden_markers.setChecked(bool((prefs or {}).get('show_hidden_word_markers', True)))

    def _set_show_hidden_word_markers(self, enabled: bool):
        val = bool(enabled)
        eng = getattr(self, 'engine', None)
        if eng is not None and hasattr(eng, 'save_preferences'):
            eng.save_preferences({'show_hidden_word_markers': val})
        canvas = getattr(self, 'text_canvas', None)
        if canvas is not None:
            if hasattr(canvas, 'invalidate_font_cache'):
                canvas.invalidate_font_cache()
            canvas._calculate_layout()
            canvas.update()
        self._sync_transcript_menu_state()

    def _on_toggle_hidden_word_markers(self):
        eng = getattr(self, 'engine', None)
        prefs = eng.load_preferences() if (eng and hasattr(eng, 'load_preferences')) else {}
        cur = bool((prefs or {}).get('show_hidden_word_markers', True))
        self._set_show_hidden_word_markers(not cur)

    def _on_open_hidden_words_dialog(self):
        canvas = getattr(self, 'text_canvas', None)
        if canvas is None or not hasattr(canvas, 'get_hidden_words'):
            return
        if hasattr(canvas, '_is_word_edit_locked_streaming') and canvas._is_word_edit_locked_streaming():
            return
        from gui.dialogs.hidden_words_dialog import HiddenWordsDialog
        dlg = HiddenWordsDialog(self, parent=self)
        dlg.exec()
        self._sync_transcript_menu_state()

    def _show_temporary_status(self, msg, duration_ms=5000):
        return _ensure_lifecycle_ctrl(self).show_temporary_status(msg, duration_ms=duration_ms)

    def _on_import_project(self, override_path=None):
        return _ensure_lifecycle_ctrl(self).on_import_project(override_path=override_path)

    def _retire_background_worker(self, worker, cancel_worker: bool = True) -> None:
        return _ensure_lifecycle_ctrl(self).retire_background_worker(worker, cancel_worker=cancel_worker)

    def _delete_proxy_file_now(self, proxy_path: str):
        return _ensure_lifecycle_ctrl(self).delete_proxy_file_now(proxy_path)

    def _reset_session_media_state(
        self,
        clear_clips_info: bool = True,
        clear_bws_extras: bool = True,
        clear_undo: bool = True,
    ):
        return _ensure_lifecycle_ctrl(self).reset_session_media_state(
            clear_clips_info=clear_clips_info,
            clear_bws_extras=clear_bws_extras,
            clear_undo=clear_undo,
        )

    def _apply_imported_project(self, state: dict, meta: dict):
        return _ensure_lifecycle_ctrl(self).apply_imported_project(state, meta)

    def _refresh_canvas_view(self):
        if hasattr(self, 'text_canvas') and getattr(self.text_canvas, 'words_data', None):
            self.text_canvas._calculate_layout()
            self.text_canvas.update()

    def _rebuild_segments_and_refresh_editor(self):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).rebuild_segments_and_refresh_editor()

    def _calculate_visual_layer(self, word_obj: dict) -> str:
        return EditorStatsController.calculate_visual_layer_for(self, word_obj)

    def _on_inaudible_toggled(self, is_checked: bool):
        if hasattr(self, 'text_canvas') and getattr(self.text_canvas, 'words_data', None):
            self.text_canvas._calculate_layout()
            self.text_canvas.update()
            if hasattr(self, '_update_text_cut_preview'):
                self._update_text_cut_preview()

    def _on_mark_inaudible_toggled(self, is_checked: bool):
        """
        Reload for 'Mark inaudible fragments with brown'.
        Turning ON: clears overlay_suppressed so the brown overlay resurfaces on top (Decision 3B).
        manual_status is NEVER touched - base layer stays intact.
        """
        if not hasattr(self, 'text_canvas') or not getattr(self.text_canvas, 'words_data', None):
            return

        for word_obj in self.text_canvas.words_data:
            if not (word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible'):
                continue

            if is_checked:
                # Reload: allow the brown overlay to float back to the top
                word_obj['overlay_suppressed'] = False

            self._calculate_visual_layer(word_obj)

        self.text_canvas._calculate_layout()
        self.text_canvas.update()
        if hasattr(self, '_update_text_cut_preview'):
            self._update_text_cut_preview()

    def _on_typos_toggled(self, is_checked: bool):
        """
        Reload for 'Show detected typos'.
        Turning ON: clears overlay_suppressed so the green overlay resurfaces on top (Decision 3B).
        manual_status is NEVER touched - base layer stays intact.
        """
        if not hasattr(self, 'text_canvas') or not getattr(self.text_canvas, 'words_data', None):
            return

        for word_obj in self.text_canvas.words_data:
            if word_obj.get('algo_status') != 'typo':
                continue

            if is_checked:
                # Reload: allow the green overlay to float back to the top
                word_obj['overlay_suppressed'] = False

            self._calculate_visual_layer(word_obj)

        self.text_canvas._calculate_layout()
        self.text_canvas.update()
        if hasattr(self, '_update_text_cut_preview'):
            self._update_text_cut_preview()
    # ------------------------------------------------------------------
    # Timeline / Track combo population & synchronisation (WelcomeController)
    # ------------------------------------------------------------------

    def _refresh_davinci_connection(self):
        ctrl = getattr(self, 'welcome_ctrl', None) or WelcomeController(self)
        self.welcome_ctrl = ctrl
        return ctrl.refresh_davinci_connection()

    def _populate_timeline_track_combos(self, *_args, should_refresh: bool = None):
        ctrl = getattr(self, 'welcome_ctrl', None) or WelcomeController(self)
        self.welcome_ctrl = ctrl
        return ctrl.populate_timeline_track_combos(*_args, should_refresh=should_refresh)

    def _apply_audio_tracks_to_combo(self, tl_name, tracks, track_combo):
        ctrl = getattr(self, 'welcome_ctrl', None) or WelcomeController(self)
        self.welcome_ctrl = ctrl
        return ctrl.apply_audio_tracks_to_combo(tl_name, tracks, track_combo)

    def _on_timeline_selected(self, tl_name, track_combo, mirror_tl_combo=None):
        ctrl = getattr(self, 'welcome_ctrl', None) or WelcomeController(self)
        self.welcome_ctrl = ctrl
        return ctrl.on_timeline_selected(tl_name, track_combo, mirror_tl_combo=mirror_tl_combo)

    def _track_names_to_indices(self, tl_name, track_names, allow_resolve_rpc: bool = True):
        ctrl = getattr(self, 'welcome_ctrl', None) or WelcomeController(self)
        self.welcome_ctrl = ctrl
        return ctrl.track_names_to_indices(tl_name, track_names, allow_resolve_rpc=allow_resolve_rpc)

    def _on_fast_silence(self):
        ctrl = getattr(self, 'welcome_ctrl', None) or WelcomeController(self)
        self.welcome_ctrl = ctrl
        return ctrl.on_fast_silence()

    def _on_fs_finished(self, words_data, segments_data):
        ctrl = getattr(self, 'welcome_ctrl', None) or WelcomeController(self)
        self.welcome_ctrl = ctrl
        return ctrl.on_fs_finished(words_data, segments_data)

    def _toggle_favorite(self, target_id: str, source_toggle, label_text: str, pin_btn):
        """Proxy Favorites system - creates or destroys a mirrored ToggleSwitch in layout_favorites."""
        if not hasattr(self, 'layout_favorites') or not hasattr(self, '_favorite_proxies'):
            return

        if target_id in self._favorite_proxies:
            # --- REMOVE favorite ---
            entry = self._favorite_proxies.pop(target_id)
            if entry.get('src_conn') and source_toggle:
                try: source_toggle.toggled.disconnect(entry['src_conn'])
                except Exception: pass
            if entry.get('prx_conn') and entry.get('proxy'):
                try: entry['proxy'].toggled.disconnect(entry['prx_conn'])
                except Exception: pass
            proxy_row = entry['row_widget']
            self.layout_favorites.removeWidget(proxy_row)
            proxy_row.deleteLater()
            if hasattr(pin_btn, 'setChecked'):
                pin_btn.setChecked(False)
            else:
                pin_btn.setStyleSheet(f"QPushButton {{ background: transparent; border: none; color: #555555; font-size: {config.FS_PX(11)}px; padding: 0; }} QPushButton:hover {{ color: #aaaaaa; }}")
            # Persist removal
            prefs = self.engine.load_preferences() or {}
            favs = prefs.get('favorites', [])
            if target_id in favs: favs.remove(target_id)
            prefs['favorites'] = favs
            self.engine.save_preferences(prefs)
            # Hide label if no favorites left
            if hasattr(self, 'lbl_pinned_favorites'):
                self.lbl_pinned_favorites.setVisible(len(self._favorite_proxies) > 0)
            # Update layer2 size
            if hasattr(self, 'p_main'):
                self.p_main.resizeEvent(None)
        else:
            # --- Enforce max 10 favorites ---
            if len(self._favorite_proxies) >= 10:
                oldest_id = list(self._favorite_proxies.keys())[0]
                if oldest_id in self._pin_buttons:
                    self._pin_buttons[oldest_id].click()
                    
            # --- ADD favorite ---
            from PySide6.QtWidgets import QWidget as _QWidget
            row_widget = _QWidget()
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(config.S(6))
            
            prx_conn, src_conn = None, None
            proxy_toggle = None
            btn_cut_now_proxy = None
            proxy_icon_updater = None
            is_reserved_fav = False

            if target_id.startswith('cut_'):
                from PySide6.QtGui import QIcon
                from PySide6.QtCore import QSize, Qt
                
                color_name_lower = target_id[4:]
                is_reserved_fav = color_name_lower in ('chocolate', 'tan', 'green', 'blue')
                color_name_title = color_name_lower.capitalize()
                color_hex = "#FFFFFF"
                for c_n, c_h in config.RESOLVE_COLORS_HEX.items():
                    if c_n.lower() == color_name_lower:
                        color_hex = c_h
                        color_name_title = c_n
                        break
                        
                lbl_color = QLabel(self.txt("lbl_cut_color_fmt").format(hex=color_hex, color=label_text))
                row_layout.addWidget(lbl_color)
                row_layout.addStretch()

                # Cut Now Button (proxy)
                btn_cut_now_proxy = QPushButton()
                btn_cut_now_proxy.setFixedSize(config.S(24), config.S(24))
                btn_cut_now_proxy.setCursor(Qt.PointingHandCursor)
                btn_cut_now_proxy.setStyleSheet("background: transparent; border: none;")
                btn_cut_now_proxy.setIcon(QIcon(get_layout_icon_path("cut.png")))
                btn_cut_now_proxy.setIconSize(QSize(config.S(20), config.S(20)))
                btn_cut_now_proxy.setToolTip(self.txt("tooltip_cut_now"))
                btn_cut_now_proxy.clicked.connect(lambda _, c=color_name_title: self._on_cut_now_clicked(c))
                row_layout.addWidget(btn_cut_now_proxy)

                if source_toggle: # Has auto button
                    proxy_auto = QPushButton()
                    proxy_auto.setFixedSize(config.S(24), config.S(24))
                    proxy_auto.setCursor(Qt.PointingHandCursor)
                    proxy_auto.setStyleSheet("background: transparent; border: none;")
                    proxy_auto.setCheckable(True)
                    proxy_auto.setToolTip(self.txt("tooltip_auto_cut"))
                    proxy_auto.setChecked(source_toggle.isChecked())
                    
                    def _update_proxy_icon(checked, b=proxy_auto):
                        icon_name = "auto-marked.png" if checked else "auto-unmarked.png"
                        b.setIcon(QIcon(get_layout_icon_path(icon_name)))
                        b.setIconSize(QSize(config.S(20), config.S(20)))
                    
                    _update_proxy_icon(proxy_auto.isChecked())
                    proxy_icon_updater = _update_proxy_icon
                    proxy_auto.toggled.connect(lambda checked, b=proxy_auto, fn=_update_proxy_icon: (fn(checked, b), self._save_auto_cut_prefs()))
                    
                    row_layout.addWidget(proxy_auto)
                    
                    def prx_to_src(v, src=source_toggle, prx=proxy_auto):
                        if src.isChecked() != v: src.setChecked(v)
                    def src_to_prx(v, src=source_toggle, prx=proxy_auto):
                        if prx.isChecked() != v: prx.setChecked(v)

                    prx_conn = proxy_auto.toggled.connect(prx_to_src)
                    src_conn = source_toggle.toggled.connect(src_to_prx)
                    proxy_toggle = proxy_auto
                

                
            else:
                row_layout.addWidget(QLabel(label_text))
                row_layout.addStretch()

                proxy_toggle = ToggleSwitch()
                proxy_toggle.setChecked(source_toggle.isChecked(), animated=False)
                row_layout.addWidget(proxy_toggle)
                


                def prx_to_src(v, src=source_toggle, prx=proxy_toggle):
                    if src.isChecked() != v: src.setChecked(v)
                def src_to_prx(v, src=source_toggle, prx=proxy_toggle):
                    if prx.isChecked() != v: prx.setChecked(v)

                prx_conn = proxy_toggle.toggled.connect(prx_to_src)
                src_conn = source_toggle.toggled.connect(src_to_prx)

            if hasattr(pin_btn, 'setChecked'):
                pin_btn.setChecked(True)
            else:
                pin_btn.setStyleSheet(f"QPushButton {{ background: transparent; border: none; color: #f0b429; font-size: {config.FS_PX(11)}px; padding: 0; }} QPushButton:hover {{ color: #f5c842; }}")
            
            self.layout_favorites.addWidget(row_widget)

            self._favorite_proxies[target_id] = {
                'row_widget': row_widget,
                'proxy': proxy_toggle,
                'prx_conn': prx_conn,
                'src_conn': src_conn,
                'scissors_btn': btn_cut_now_proxy,
                'update_icon': proxy_icon_updater,
                'is_reserved': is_reserved_fav,
            }
            # Persist addition
            if not getattr(self, '_restoring_favorites', False):
                prefs = self.engine.load_preferences() or {}
                favs = prefs.get('favorites', [])
                if target_id not in favs:
                    favs.append(target_id)
                prefs['favorites'] = favs
                self.engine.save_preferences(prefs)
            self._update_assembly_file_mode()
            # Update layer2 size
            if hasattr(self, 'p_main'):
                self.p_main.resizeEvent(None)

    def _update_assembly_file_mode(self, is_file_mode=None):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).update_assembly_file_mode(is_file_mode)

    def _get_active_auto_cut_colors(self) -> list[str]:
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).get_active_auto_cut_colors()

    def _apply_project_auto_cut_colors(self, colors_list: list[str], refresh_preview: bool = True):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).apply_project_auto_cut_colors(
            colors_list, refresh_preview=refresh_preview
        )

    def _save_auto_cut_prefs(self):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).save_auto_cut_prefs()

    def _save_top_toggles_prefs(self):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).save_top_toggles_prefs()

    def _save_silence_toggles_prefs(self):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).save_silence_toggles_prefs()

    def _trigger_silence_recompute(self):
        return _ensure_lifecycle_ctrl(self).trigger_silence_recompute()

    def _run_silence_recompute(self):
        return _ensure_lifecycle_ctrl(self).run_silence_recompute()

    def _refresh_cut_preview(self, color_only: bool = False):
        ctrl = getattr(self, 'stats_ctrl', None) or EditorStatsController(self)
        try:
            return ctrl.refresh_cut_preview(color_only=color_only)
        except TypeError:
            return ctrl.refresh_cut_preview()

    def _update_silence_stats(self, surviving_ops, cut_ops, total_dur):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).update_silence_stats(
            surviving_ops, cut_ops, total_dur
        )

    # -- Colour legend (delegated to EditorStatsController, Point 10A) --
    _LEGEND_OP_KEYS = LEGEND_OP_KEYS
    _LEGEND_CUT_KEYS = LEGEND_CUT_KEYS
    _LEGEND_MEANINGS = LEGEND_MEANINGS

    def _legend_key(self, type_name, is_cut):
        from .controllers.editor_stats_controller import legend_key_for_op
        return legend_key_for_op(type_name, is_cut)

    def _normalize_color_aliases(self, name: str) -> set:
        from .controllers.editor_stats_controller import normalize_color_aliases
        return normalize_color_aliases(name)

    def is_color_cut(self, status: str) -> bool:
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).is_color_cut(status)

    def _update_text_cut_preview(self, surviving_ops=None, cut_ops=None, *, auto_cut_colors=None):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).update_text_cut_preview(
            surviving_ops, cut_ops, auto_cut_colors=auto_cut_colors
        )

    def _update_color_legend(self, surviving_ops, cut_ops):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).update_color_legend(
            surviving_ops, cut_ops
        )

    def _render_color_legend(self, stats):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).render_color_legend(stats)

    def _on_legend_remove_toggled(self, key, checked):
        return (getattr(self, 'stats_ctrl', None) or EditorStatsController(self)).on_legend_remove_toggled(key, checked)

    def _on_assemble(self):
        if getattr(self, '_is_live_transcribing', False):
            return
        if getattr(self, '_is_rendering_resolve_proxy', False):
            return
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data: return

        from PySide6.QtWidgets import QApplication

        prefs = self.engine.load_preferences() or {}
        
        # INJECT SOURCE SNAPSHOT & TRACK SELECTION
        src = getattr(self, '_transcription_source', None)
        if not src:
            saved_src = (prefs or {}).get('transcription_source')
            if saved_src:
                src = saved_src
                self._transcription_source = src
                
        if src:
            track_config = src.get('assembly_track_config')
            if not track_config:
                track_config = {'audio_mode': 'all', 'video_mode': 'all'}
                src['assembly_track_config'] = track_config
                prefs['transcription_source'] = src
                self.engine.save_preferences(prefs)
            prefs["source_snapshot"] = src

        # GATHER UI STATES
        if hasattr(self, 'tgl_silence_cut'): prefs['silence_cut'] = self.tgl_silence_cut.isChecked()
        if hasattr(self, 'tgl_silence_mark'): prefs['silence_mark'] = self.tgl_silence_mark.isChecked()
        if hasattr(self, 'spin_silence_min_dur'):
            try: prefs['panel_silence_min_dur'] = float(self.spin_silence_min_dur.text().replace(',', '.'))
            except Exception: pass
        if hasattr(self, 'spin_thresh'):
            try: prefs['panel_silence_threshold_db'] = float(self.spin_thresh.text().replace(',', '.'))
            except Exception: pass
        if hasattr(self, 'spin_silence_keep'):
            try: prefs['silence_keep'] = float(self.spin_silence_keep.text().replace(',', '.'))
            except Exception: pass
        if hasattr(self, 'spin_silence_cut_pct'):
            try: prefs['silence_cut_pct'] = float(self.spin_silence_cut_pct.text().replace(',', '.'))
            except Exception: pass
        if hasattr(self, 'spin_silence_min_clip'):
            try: prefs['silence_min_clip'] = float(self.spin_silence_min_clip.text().replace(',', '.'))
            except Exception: pass
        if hasattr(self, 'tgl_reviewer'): prefs['enable_reviewer'] = self.tgl_reviewer.isChecked()
        if hasattr(self, 'tgl_show_inaudible'): prefs['show_inaudible'] = self.tgl_show_inaudible.isChecked()
        if hasattr(self, 'tgl_show_typos'): prefs['show_typos'] = self.tgl_show_typos.isChecked()
        if hasattr(self, 'tgl_mark_inaudible'): prefs['mark_inaudible'] = self.tgl_mark_inaudible.isChecked()

        auto_cut = list(prefs.get('auto_cut_colors', []))
        if hasattr(self, 'color_cut_buttons'):
            for c_name, btn in self.color_cut_buttons.items():
                aliases = self._normalize_color_aliases(c_name)
                if btn.isChecked():
                    if not any(c.lower() in aliases for c in auto_cut):
                        auto_cut.append(c_name)
                else:
                    auto_cut = [c for c in auto_cut if c.lower() not in aliases]
        prefs['auto_cut_colors'] = auto_cut

        checked_btn = getattr(self, 'marker_btn_group', None) and self.marker_btn_group.checkedButton()
        if checked_btn:
            prefs['mark_tool'] = checked_btn.property("status_id")

        self.engine.save_preferences(prefs)

        # SANITIZE EXPORT DATA (prevents C++ QRect deepcopy memory leaks)
        export_data    = self._get_clean_words_data()
        show_typos     = prefs.get('show_typos', True)
        mark_inaudible = prefs.get('mark_inaudible', False)
        for w in export_data:
            if w.get('status') == 'typo' and not show_typos:
                if w.get('manual_status') != 'typo' or w.get('is_auto', False):
                    w['status'] = None
            if w.get('status') == 'inaudible' and not mark_inaudible:
                w['status'] = None

        # STANDALONE (FILE) MODE -> Launch ExportDialog
        is_file_source = False
        if src and src.get('source_type') == 'file':
            is_file_source = True
        elif getattr(self, 'current_source_type', 'resolve') == 'file':
            is_file_source = True

        if is_file_source:
            from gui.dialogs.export_dialog import ExportDialog
            clips_info = getattr(self.engine, 'current_clips_info', None)
            if not clips_info and export_data and isinstance(export_data[0], dict) and export_data[0].get('clips_info'):
                clips_info = export_data[0].get('clips_info')
            source_files = (src or {}).get('source_files') or ([(src or {})['source_file']] if (src or {}).get('source_file') else [])
            needs_heal = (not clips_info) or any(
                float(c.get("duration") or 0.0) <= 0.0
                for c in (clips_info or [])
                if isinstance(c, dict)
            )
            if needs_heal and hasattr(self.engine, 'heal_clips_info'):
                clips_info = self.engine.heal_clips_info(
                    clips_info,
                    words_data=export_data,
                    source_files=source_files,
                    prefs=prefs,
                )
                if clips_info:
                    self.engine.current_clips_info = clips_info
                    if export_data and isinstance(export_data[0], dict):
                        export_data[0]['clips_info'] = clips_info
            elif not clips_info and source_files:
                clips_info = self.engine.probe_media_files(source_files)
                if clips_info:
                    self.engine.current_clips_info = clips_info

            dlg = ExportDialog(self, self.engine, clips_info or [], ops=[], words_data=export_data)
            dlg.exec()
            return

        # UI PREP - infinite bar starts immediately so it animates during assembly
        self._panel_left.hide()
        # Stop any background Resolve 360p timeline proxy render BEFORE starting assembly
        # so Resolve is never busy on Deliver page or holding the Bridge lock during assembly!
        if getattr(self, "_resolve_proxy_worker", None) and self._resolve_proxy_worker.isRunning():
            try:
                self._resolve_proxy_worker.cancel()
                self._resolve_proxy_worker.wait(2500)
            except Exception:
                pass

        self._panel_right.hide()
        self.go_to_page(1)
        self.lbl_processing_status.setText(self.txt("txt_initializing_assembly"))
        if hasattr(self, 'btn_cancel_analysis'):
            self.btn_cancel_analysis.hide()
        self.bar_processing.set_value(-1)   # infinite sweep animation
        QApplication.processEvents()

        # ── WORKER SIGNALS ────────────────────────────────────────────────────
        from PySide6.QtCore import QThread, Signal as _Signal, QObject as _QObject

        class _AssemblySignals(_QObject):
            status   = _Signal(str)
            finished = _Signal(object)   # carries result tuple

        _sigs = _AssemblySignals()
        _sigs.status.connect(self.lbl_processing_status.setText)
        _sigs.finished.connect(self._on_assemble_done)

        # ── WORKER THREAD ─────────────────────────────────────────────────────
        class _AssemblyThread(QThread):
            def __init__(self, engine, export_data, prefs, sigs):
                super().__init__()
                self._engine = engine
                self._data   = export_data
                self._prefs  = prefs
                self._sigs   = sigs

            def run(self):
                try:
                    result = self._engine.assemble_timeline(
                        self._data,
                        self._prefs,
                        callback_status   = self._sigs.status.emit,
                        callback_progress = lambda v: None,  # bar stays infinite
                    )
                except Exception as _e:
                    import traceback as _tb
                    from osdoc import log_error as _le
                    _le(f"_AssemblyThread: {_e}\n{_tb.format_exc()}")
                    result = (False, None, None, None)
                self._sigs.finished.emit(result)

        self._assembly_thread = _AssemblyThread(self.engine, export_data, prefs, _sigs)
        self._assembly_sigs   = _sigs   # keep alive until finished signal fires
        self._assembly_prefs  = prefs
        
        # Delay thread start to ensure loading UI transition finishes before GIL is locked
        if getattr(self, '_assembly_start_timer', None) is not None:
            try:
                self._assembly_start_timer.stop()
            except Exception:
                pass
        self._assembly_start_timer = QTimer(self)
        self._assembly_start_timer.setSingleShot(True)

        def _start_assembly_worker():
            if getattr(self, '_is_closing', False):
                return
            th = getattr(self, '_assembly_thread', None)
            if th is not None:
                th.start()

        self._assembly_start_timer.timeout.connect(_start_assembly_worker)
        self._assembly_start_timer.start(150)

    def _on_assemble_done(self, result):
        """Called on main thread when assembly QThread finishes."""
        from PySide6.QtWidgets import QApplication

        self.bar_processing.set_value(100)

        success, warning, new_tl_name, clean_ops = (
            result if (isinstance(result, tuple) and len(result) == 4)
            else (False, None, None, None)
        )

        # Sync snapshot back (engine mutates prefs["source_snapshot"] in-place)
        prefs = getattr(self, '_assembly_prefs', {}) or {}
        updated_snapshot = prefs.get("source_snapshot")
        if updated_snapshot and hasattr(self, '_transcription_source'):
            new_filtered = updated_snapshot.get("filtered_tl_name")
            if new_filtered and self._transcription_source.get("filtered_tl_name") != new_filtered:
                self._transcription_source["filtered_tl_name"] = new_filtered
                try:
                    _p = self.engine.load_preferences() or {}
                    _p["transcription_source"] = self._transcription_source
                    self.engine.save_preferences(_p)
                except Exception:
                    pass

        if success:
            self.lbl_processing_status.setText(self.txt("txt_finishing"))
            QApplication.processEvents()
            self._on_assembly_success(new_tl_name, clean_ops)
        else:
            self._on_assembly_error(self.txt("msg_assembly_failed"))

        # RAM cleanup - MUST happen AFTER success/error handler so _assembly_prefs is available
        try:
            import gc
            self._assembly_thread = None
            self._assembly_sigs   = None
            self._assembly_prefs  = None
            gc.collect()
        except Exception:
            pass


    def _on_assembly_success(self, new_tl_name, clean_ops):
        if hasattr(self, 'go_to_page'): self.go_to_page(2)
        if getattr(self, 'resolve_handler', None) and new_tl_name:
            try:
                self.resolve_handler.set_current_timeline(new_tl_name)
            except Exception:
                pass
        
        # Audio preview mapping & real-time skip-cuts activation
        if hasattr(self, 'audio_preview'):
            self.audio_preview.load_assembled_audio()
        
        is_sbs = getattr(self.text_canvas, 'is_sbs_mode', False)
        if hasattr(self, '_panel_left') and not is_sbs: self._panel_left.show()
        if hasattr(self, '_panel_right'): self._panel_right.show()
        
        # --- CHAPTER REGISTRATION ---
        new_words = self._get_clean_words_data()
        prev_ch_idx = getattr(self, '_current_chapter_idx', -1)
        if 0 <= prev_ch_idx < len(self._chapters):
            self._chapters[prev_ch_idx]['words'] = [w.copy() for w in new_words]

        chapter_name = f"Edit {len(self._chapters)}"
        new_chapter = {
            "name": chapter_name,
            "tl_name": new_tl_name or "",
            "words": new_words
        }
        self._chapters.append(new_chapter)
        self._current_chapter_idx = len(self._chapters) - 1
        if new_words:
            self.mark_project_dirty("chapter_added")
        
        # Update dropdown
        self._title_bar.chapter_dropdown.options_list = [ch['name'] for ch in self._chapters]
        self._title_bar.chapter_dropdown.setText(chapter_name)
        self._title_bar.update_dropdown_placement()
        
        # Load the new state & refresh waveform cuts
        self.text_canvas.load_data(new_words)
        self._refresh_cut_preview()
        self._show_transcript_view()
        
        dlg = CustomMsgBox(self, self.txt("msg_success"), self.txt("msg_timeline_assembled_succes"), self.txt("btn_ok"))
        dlg.exec()

    def _on_assembly_error(self, err_msg):
        if hasattr(self, 'bar_processing') and self.bar_processing is not None:
            try:
                self.bar_processing.set_value(0)
            except Exception:
                pass
        if hasattr(self, 'go_to_page'):
            self.go_to_page(2)
        is_sbs = getattr(getattr(self, 'text_canvas', None), 'is_sbs_mode', False)
        if hasattr(self, '_panel_left') and self._panel_left is not None and not is_sbs:
            self._panel_left.show()
        if hasattr(self, '_panel_right') and self._panel_right is not None:
            self._panel_right.show()
        dlg = CustomMsgBox(self, self.txt("lbl_error"), err_msg, self.txt("btn_ok"))
        dlg.exec()

    def _build_welcome_screen(self) -> QWidget:
        """Page 0 of the main stack: Welcome / Config screen."""
        from gui.views import build_welcome_view
        view = build_welcome_view(self)
        if hasattr(view, 'preload'):
            sb_w = getattr(config, 'SIDEBAR_WIDTH', config.S(50))
            target_w = max(config.S(600), self.width() - 2 * sb_w)
            target_h = max(config.S(400), self.height() - config.S(36))
            view.preload(target_w, target_h)
        return view

    def _build_page_processing(self) -> QWidget:
        """Page 1 of the main stack: Processing / Progress screen."""
        from gui.views import build_processing_view
        return build_processing_view(self)

    def _update_processing_progress(self, val: int):
        if hasattr(self, 'bar_processing'):
            if val <= 0:
                self.bar_processing.set_value(-1)
            else:
                self.bar_processing.set_value(val)

    def _build_page_editor(self) -> QWidget:
        """Page 2 of the main stack: Interactive Transcript Editor screen."""
        from gui.views import build_editor_view
        return build_editor_view(self)

    def _show_transcript_view(self):
        if hasattr(self, 'editor_view_stack'):
            self.editor_view_stack.setCurrentIndex(0)

    def _create_info_icon(self, tooltip_key: str) -> QLabel:
        from gui.utils import create_info_icon
        return create_info_icon(
            tooltip_key,
            txt_fn=self.txt if hasattr(self, 'txt') else None,
            tooltip_widget=getattr(self, 'shared_tooltip', None),
            parent=self,
        )



    def _import_bws_timeline_fallback(self, target_name: str, tracks_str: str):
        """Imports bundled XML or DRT timeline during .bws load, preferring XML under Bridge/Free or XML assembly."""
        if not getattr(self, 'resolve_handler', None):
            return
        new_name = f"imported '{target_name}'"
        prefs = self.engine.load_preferences() or {}
        asm_method = str(prefs.get('timeline_assembly_method', '')).strip().lower()
        if asm_method == 'drt':
            force_xml = False
        elif asm_method == 'xml':
            force_xml = True
        else:
            force_xml = bool(prefs.get('force_xml_assembly', False))
        is_free_21_1 = bool(getattr(self.resolve_handler, 'is_free_21_1_or_newer', lambda: False)())
        prefer_xml = force_xml or is_free_21_1

        xml_p = getattr(self, '_extracted_xml_path', None)
        drt_p = getattr(self, '_extracted_drt_path', None)
        imp_ok = False
        actual_name = None

        if prefer_xml and xml_p and os.path.exists(xml_p):
            imp_ok = self.resolve_handler.import_timeline_xml(xml_p, new_name)
            actual_name = new_name
            if not imp_ok and drt_p and not is_free_21_1:
                imp_ok, actual_name = self.resolve_handler.import_timeline_drt(drt_p, new_name)
        elif drt_p and not is_free_21_1:
            imp_ok, actual_name = self.resolve_handler.import_timeline_drt(drt_p, new_name)
            if not imp_ok and xml_p and os.path.exists(xml_p):
                imp_ok = self.resolve_handler.import_timeline_xml(xml_p, new_name)
                actual_name = new_name
        elif xml_p and os.path.exists(xml_p):
            imp_ok = self.resolve_handler.import_timeline_xml(xml_p, new_name)
            actual_name = new_name

        if imp_ok:
            final_name = actual_name or new_name
            self._transcription_source["timeline_name"] = final_name
            if hasattr(self, '_title_bar'):
                self._title_bar.set_source_info(final_name, tracks_str)

    def _populate_editor(self, words_data, segments_data):
        import copy
        from gui.components.transcription_canvas import merge_manual_marks_into_words
        if hasattr(self, 'text_canvas') and getattr(self.text_canvas, '_is_streaming', False):
            streamed_words = getattr(self.text_canvas, 'words_data', None) or []
            if streamed_words:
                merge_manual_marks_into_words(
                    streamed_words,
                    words_data,
                    layer_fn=getattr(self, '_calculate_visual_layer', None),
                )
        _orig_label = self.txt("titlebar_original")
        self._chapters = [{
            "name": _orig_label,
            "tl_name": self._transcription_source.get("timeline_name", "") if getattr(self, '_transcription_source', None) else "",
            "words": copy.deepcopy(words_data)
        }]
        self._current_chapter_idx = 0
        
        # Reset UI Dropdown
        self._title_bar.chapter_dropdown.options_list = [_orig_label]
        self._title_bar.chapter_dropdown.setText(_orig_label)
        self._title_bar.update_dropdown_placement()
        
        if hasattr(self, 'text_canvas'):
            self.show_hidden_start = True
            self.text_canvas.finalize_streaming(words_data)
            self._show_transcript_view()

        if words_data and words_data[0].get("meta_audio_path") and hasattr(self, 'waveform_timeline') and self.waveform_timeline:
            tl_name = self._transcription_source.get("timeline_name", "") if getattr(self, '_transcription_source', None) else ""
            track_label = f"A1: {tl_name}" if tl_name else self.txt("lbl_a1_timeline_audio", "A1: Timeline Audio")
            self.waveform_timeline.load_from_audio(words_data[0]["meta_audio_path"], track_name=track_label)
            if hasattr(self, '_current_clips_layout') and self._current_clips_layout:
                self.waveform_timeline.set_clips_layout(self._current_clips_layout)
            self.waveform_timeline.set_words_data(words_data)
        mgr = getattr(self, "autosave_manager", None)
        if not getattr(self, "_skip_next_begin_new_project", False):
            if mgr is not None and hasattr(mgr, "begin_new_project"):
                mgr.begin_new_project()
        self._skip_next_begin_new_project = False
        autosave_reason = getattr(self, "_analysis_autosave_reason", None) or "analysis_finished"
        self._analysis_autosave_reason = None
        self._schedule_project_autosave(autosave_reason, immediate=True)

    def _on_more_accurate_toggled(self, checked: bool):
        ctrl = getattr(self, 'welcome_ctrl', None) or WelcomeController(self)
        self.welcome_ctrl = ctrl
        return ctrl.on_more_accurate_toggled(checked)

    def _on_start_analysis(self):
        # Defers worker launch via QTimer.singleShot(0, ...) in BackgroundLifecycleController.on_start_analysis()
        return _ensure_lifecycle_ctrl(self).on_start_analysis()

    def _start_async_clips_layout_and_proxy(self, is_file_source: bool, source_files: list, selected_tl_name: str, track_indices: list):
        return _ensure_lifecycle_ctrl(self).start_async_clips_layout_and_proxy(
            is_file_source, source_files, selected_tl_name, track_indices
        )

    def _detect_and_store_clips_layout(self, is_file_source: bool, source_files: list, selected_tl_name: str, track_indices: list):
        return _ensure_lifecycle_ctrl(self).detect_and_store_clips_layout(
            is_file_source, source_files, selected_tl_name, track_indices
        )

    @staticmethod
    def _parse_proxy_height(res_str: str) -> int:
        return parse_proxy_height(res_str)

    def _maybe_start_background_proxy(self, source_files: list, force_enable: bool = False):
        return _ensure_lifecycle_ctrl(self).maybe_start_background_proxy(source_files, force_enable=force_enable)

    def _on_proxy_progress(self, pct: int):
        return _ensure_lifecycle_ctrl(self).on_proxy_progress(pct)

    def _on_proxy_cancelled(self, is_resolve: bool = False):
        return _ensure_lifecycle_ctrl(self).on_proxy_cancelled(is_resolve=is_resolve)

    def _on_bg_proxy_failed(self, err_msg: str):
        return _ensure_lifecycle_ctrl(self).on_bg_proxy_failed(err_msg)

    def _cancel_active_proxy_render(self):
        return _ensure_lifecycle_ctrl(self).cancel_active_proxy_render()

    def _retry_last_proxy_render(self):
        return _ensure_lifecycle_ctrl(self).retry_last_proxy_render()

    def _enable_file_proxy_from_preview(self):
        return _ensure_lifecycle_ctrl(self).enable_file_proxy_from_preview()

    def _on_bg_proxy_ready(self, proxy_path: str):
        return _ensure_lifecycle_ctrl(self).on_bg_proxy_ready(proxy_path)

    def _set_resolve_proxy_assemble_lock(self, locked: bool):
        return _ensure_lifecycle_ctrl(self).set_resolve_proxy_assemble_lock(locked)

    def _open_resolve_proxy_settings(self):
        return _ensure_lifecycle_ctrl(self).open_resolve_proxy_settings()

    def _maybe_start_resolve_timeline_proxy(self, selected_tl_name: str = None):
        return _ensure_lifecycle_ctrl(self).maybe_start_resolve_timeline_proxy(selected_tl_name=selected_tl_name)

    def _on_resolve_proxy_ready(self, proxy_path: str):
        return _ensure_lifecycle_ctrl(self).on_resolve_proxy_ready(proxy_path)

    def _on_resolve_proxy_failed(self, err_msg: str):
        return _ensure_lifecycle_ctrl(self).on_resolve_proxy_failed(err_msg)

    def _set_live_transcription_lock(self, locked: bool):
        return _ensure_lifecycle_ctrl(self).set_live_transcription_lock(locked)

    def _stop_processing_hints(self):
        return _ensure_lifecycle_ctrl(self).stop_processing_hints()

    def _on_cancel_analysis(self):
        return _ensure_lifecycle_ctrl(self).on_cancel_analysis()

    def _prepare_editor_for_live_transcription(self, pct=0):
        return _ensure_lifecycle_ctrl(self).prepare_editor_for_live_transcription(pct=pct)

    def _on_analysis_chunk_ready(self, chunk_info):
        return _ensure_lifecycle_ctrl(self).on_analysis_chunk_ready(chunk_info)

    def _on_analysis_progress(self, val):
        return _ensure_lifecycle_ctrl(self).on_analysis_progress(val)

    def _on_analysis_status(self, msg):
        return _ensure_lifecycle_ctrl(self).on_analysis_status(msg)

    def _on_analysis_error(self, err):
        return _ensure_lifecycle_ctrl(self).on_analysis_error(err)

    def _on_analysis_finished(self, words_data, segments_data):
        return _ensure_lifecycle_ctrl(self).on_analysis_finished(words_data, segments_data)


    # ------------------------------------------------------------------
    # Positioning
    # ------------------------------------------------------------------

    def _maximize_on_active_screen(self, show: bool = True):
        return self._get_workspace_ctrl().maximize_on_active_screen(show=show)

    def show_initial_window(self):
        return self._get_workspace_ctrl().show_initial_window()

    # ------------------------------------------------------------------
    # Action handlers (stubs - logic added in later stages)
    # ------------------------------------------------------------------

    def _on_clear_transcript(self):
        return self._get_workspace_ctrl().on_clear_transcript()

    def _on_add_custom_marker(self):
        return self._get_workspace_ctrl().on_add_custom_marker()

    def _build_marker_radio_buttons(self):
        return self._get_workspace_ctrl().build_marker_radio_buttons()

    def _setup_hardcoded_shortcuts(self):
        return self._get_workspace_ctrl().setup_hardcoded_shortcuts()

    def _apply_dynamic_shortcuts(self):
        return self._get_workspace_ctrl().apply_dynamic_shortcuts()

    def scroll_to_word_in_transcript(self, word_obj):
        return self._get_workspace_ctrl().scroll_to_word_in_transcript(word_obj)

    def _on_settings(self, initial_section: str = None):
        return self._get_workspace_ctrl().on_settings(initial_section=initial_section)

    def _refresh_welcome_usage_badge(self):
        wp = getattr(self, 'welcome_page', None)
        if wp is not None and hasattr(wp, 'refresh_usage_badge'):
            try:
                wp.refresh_usage_badge()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Page navigation
    # ------------------------------------------------------------------

    def go_to_page(self, index: int):
        return self._get_workspace_ctrl().go_to_page(index)

    # ------------------------------------------------------------------
    # Telemetry
    # ------------------------------------------------------------------

    def _schedule_startup_checks(self):
        return _ensure_lifecycle_ctrl(self).schedule_startup_checks()

    def check_telemetry(self):
        return _ensure_lifecycle_ctrl(self).check_telemetry()

    def check_v4_migration_notice(self):
        return _ensure_lifecycle_ctrl(self).check_v4_migration_notice()

    def _open_update_dialog(self, latest_ver: str, gh_url: str, gl_url: str):
        return _ensure_lifecycle_ctrl(self).open_update_dialog(latest_ver, gh_url, gl_url)

    def _start_update_check(self):
        return _ensure_lifecycle_ctrl(self).start_update_check()

    def _do_silent_auto_update(self, latest_ver: str, gh_url: str, gl_url: str, release_notes: str = ""):
        return _ensure_lifecycle_ctrl(self).do_silent_auto_update(
            latest_ver, gh_url, gl_url, release_notes=release_notes
        )

    def _show_auto_update_done(self, latest_ver: str):
        return _ensure_lifecycle_ctrl(self).show_auto_update_done(latest_ver)

    def _show_update_dialog(self, latest_ver: str, gh_url: str, gl_url: str, release_notes: str = "", is_manual: bool = False):
        return _ensure_lifecycle_ctrl(self).show_update_dialog(
            latest_ver, gh_url, gl_url, release_notes=release_notes, is_manual=is_manual
        )

    # ------------------------------------------------------------------
    # Translation helper
    # ------------------------------------------------------------------

    def txt(self, key: str, default: str = None, **kwargs) -> str:
        return _txt(self.lang, key, default=default, **kwargs)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def closeEvent(self, event):
        return _ensure_lifecycle_ctrl(self).close_event(event)
