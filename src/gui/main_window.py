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

from .utils import _app_icon, _txt, get_layout_icon_path, apply_app_icon_everywhere
from .components.dialogs import (
    TelemetryPopup, CrashReportConsentDialog, CustomMsgBox, UpdateNotifyDialog,
    SettingsDialog, GlobalAppFilter, SidebarDragZone, UpdateCheckThread
)
from .components.search_overlay import SearchOverlayWidget
from .components.mixins import FramelessWindowMixin, _HAS_QFRAMELESS, _BaseMainWindow
from .components.titlebar import CustomTitleBar
from .components.top_status_island import TopStatusIsland
from handlers.analysis_worker import AnalysisWorker
from handlers.autosave_manager import AutoSaveManager
from handlers.undo_manager import UndoManager

class _ProjectImportWorker(QThread):
    status_updated = Signal(str)
    finished_success = Signal(dict, dict)
    finished_error = Signal(str)

    def __init__(self, engine, file_path):
        super().__init__()
        self.engine = engine
        self.file_path = file_path

    def run(self):
        try:
            self.status_updated.emit("Loading project...")
            bws_extras = None

            # Detect whether file is a zip archive / directory or legacy JSON
            import zipfile
            is_zip = False
            try:
                is_zip = os.path.isfile(self.file_path) and zipfile.is_zipfile(self.file_path)
            except Exception:
                pass

            if is_zip or os.path.isdir(self.file_path) or self.file_path.endswith('.bws'):
                state, _, bws_extras = self.engine.load_bws(self.file_path)
            else:
                state, _ = self.engine.load_project_state(self.file_path)

            # Heal legacy/damaged clips_info (e.g. duration=0.0 or missing) off the GUI thread
            try:
                imp_words = state.get('words_data', []) or []
                imp_src = state.get('transcription_source') or (state.get('settings') or {}).get('transcription_source') or {}
                imp_clips = imp_words[0].get('clips_info') if (imp_words and isinstance(imp_words[0], dict)) else None
                imp_files = imp_src.get('source_files') or ([imp_src['source_file']] if imp_src.get('source_file') else [])
                needs_heal = (
                    (not imp_clips and imp_src.get('source_type') == 'file' and bool(imp_files))
                    or any(float(c.get("duration") or 0.0) <= 0.0 for c in (imp_clips or []) if isinstance(c, dict))
                )
                if needs_heal and hasattr(self.engine, 'heal_clips_info'):
                    imp_prefs = self.engine.load_preferences() if hasattr(self.engine, 'load_preferences') else {}
                    healed_clips = self.engine.heal_clips_info(
                        imp_clips,
                        words_data=imp_words,
                        source_files=imp_files,
                        prefs=imp_prefs,
                    )
                    if healed_clips and imp_words and isinstance(imp_words[0], dict):
                        imp_words[0]['clips_info'] = healed_clips
            except Exception:
                pass

            missing_media = []
            if bws_extras and bws_extras.get("media_inventory"):
                self.status_updated.emit("Checking media...")
                missing_media, _ = self.engine.verify_media_inventory(bws_extras["media_inventory"])

            if bws_extras and bws_extras.get("assembly_recipe") and bws_extras.get("audio_path"):
                self.status_updated.emit("Preparing audio...")
                temp_dir = self.engine.os_doc.get_temp_folder()
                out_path = os.path.join(temp_dir, f"bws_assembled_{int(time.time())}.flac")
                self.engine.execute_assembly_recipe(bws_extras["assembly_recipe"], bws_extras["audio_path"], out_path)

            target_name = (state.get('transcription_source') or (state.get('settings') or {}).get('transcription_source') or {}).get("timeline_name", "")

            # Safe off-main-thread timeline matching to prevent UI freezes
            found_tl = None
            is_exact = False
            exists_by_name = False
            rh = getattr(self.engine, 'resolve_handler', None)
            if bws_extras and bws_extras.get("timeline_fingerprint") and rh and rh.is_connected():
                self.status_updated.emit("Matching timeline...")
                try:
                    found_tl, is_exact = rh.find_timeline_by_fingerprint(
                        bws_extras["timeline_fingerprint"], preferred_name=target_name
                    )
                    if not (found_tl and is_exact) and target_name:
                        exists_by_name = rh.timeline_exists(target_name)
                except Exception as _fe:
                    from osdoc import log_error as _le
                    _le(f"_ProjectImportWorker: fingerprint matching error: {_fe}")

            meta = {
                "bws_extras": bws_extras,
                "missing_media": missing_media,
                "target_name": target_name,
                "found_tl": found_tl,
                "is_exact": is_exact,
                "exists_by_name": exists_by_name,
            }
            self.finished_success.emit(state, meta)
        except Exception as e:
            self.finished_error.emit(str(e))


class WorkspaceWarningOverlay(QFrame):
    def __init__(self, parent_stack, title, description, btn_accept_text, btn_reject_text=None, btn_cancel_text=None):
        super().__init__()
        self._stack = parent_stack
        from PySide6.QtCore import QEventLoop, Qt
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QFrame
        self._loop = QEventLoop()
        self._result = QDialog.Rejected
        
        import config
        self.setStyleSheet(f"background-color: {config.BG_COLOR};")
        
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        
        container = QFrame()
        container.setFixedWidth(config.S(600))
        c_layout = QVBoxLayout(container)
        c_layout.setSpacing(config.S(20))
        
        lbl_title = QLabel(title)
        lbl_title.setStyleSheet(f"font-size: {config.FS_PX(18)}px; font-weight: bold; color: white; background: transparent; font-family: '{config.UI_FONT_NAME}';")
        lbl_title.setAlignment(Qt.AlignCenter)
        c_layout.addWidget(lbl_title)
        
        lbl_desc = QLabel(description)
        lbl_desc.setStyleSheet(f"font-size: {config.FS_PX(10.5)}px; color: #cccccc; background: transparent; line-height: 1.5; font-family: '{config.UI_FONT_NAME}';")
        lbl_desc.setWordWrap(True)
        lbl_desc.setAlignment(Qt.AlignCenter)
        c_layout.addWidget(lbl_desc)
        
        c_layout.addSpacing(config.S(10))
        
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(config.S(15))
        btn_layout.setAlignment(Qt.AlignCenter)
        
        if btn_reject_text:
            btn_reject = QPushButton(btn_reject_text)
            btn_reject.setCursor(Qt.PointingHandCursor)
            btn_reject.setStyleSheet(f"""
                QPushButton {{
                    background-color: #404040;
                    color: white;
                    border: 1px solid #555555;
                    border-radius: {config.S(4)}px;
                    padding: {config.S(8)}px {config.S(16)}px;
                    font-size: {config.FS_PX(10)}px;
                    font-family: "{config.UI_FONT_NAME}";
                    font-weight: bold;
                }}
                QPushButton:hover {{ background-color: #505050; border-color: #666666; }}
                QPushButton:pressed {{ background-color: #303030; }}
            """)
            btn_reject.clicked.connect(self._on_reject)
            btn_layout.addWidget(btn_reject)
            
        btn_accept = QPushButton(btn_accept_text)
        btn_accept.setCursor(Qt.PointingHandCursor)
        btn_accept.setStyleSheet(f"""
            QPushButton {{
                background-color: #23a559;
                color: white;
                border: none;
                border-radius: {config.S(4)}px;
                padding: {config.S(8)}px {config.S(16)}px;
                font-size: {config.FS_PX(10)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-weight: bold;
            }}
            QPushButton:hover {{ background-color: #26b361; }}
            QPushButton:pressed {{ background-color: #1e8e4c; }}
        """)
        btn_accept.clicked.connect(self._on_accept)
        btn_layout.addWidget(btn_accept)
        
        c_layout.addLayout(btn_layout)
        
        if btn_cancel_text:
            btn_cancel = QPushButton(btn_cancel_text)
            btn_cancel.setCursor(Qt.PointingHandCursor)
            btn_cancel.setStyleSheet(f"""
                QPushButton {{
                    background-color: transparent;
                    color: #a0a0a0;
                    border: none;
                    text-decoration: underline;
                    padding: {config.S(8)}px {config.S(16)}px;
                    font-size: {config.FS_PX(10)}px;
                    font-family: "{config.UI_FONT_NAME}";
                }}
                QPushButton:hover {{ color: white; }}
                QPushButton:pressed {{ color: #808080; }}
            """)
            btn_cancel.clicked.connect(self._on_cancel)
            c_layout.addWidget(btn_cancel, alignment=Qt.AlignCenter)
            
        layout.addWidget(container)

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
        prev_idx = self._stack.currentIndex()
        idx = self._stack.addWidget(self)
        self._stack.setCurrentIndex(idx)
        self._loop.exec()
        self._stack.setCurrentIndex(prev_idx)
        self._stack.removeWidget(self)
        self.deleteLater()
        return self._result

def compute_sidebar_panel_width(
    win_w: int,
    win_h: int,
    screen_aspect: float,
    content_min_w: int = 0,
) -> int:
    """
    Computes responsive sidebar panel width from window size, display aspect ratio,
    scaled design baseline, and central workspace protection.
    # INVARIANT: Narrower display/window aspect ratios (16:10, 3:2, half-screen) narrow
    # side panels instead of widening them, and two open panels never starve center canvas.
    """
    w = max(640, int(win_w or 1280))
    h = max(480, int(win_h or 720))
    win_aspect = float(w) / float(h)
    scr_aspect = float(screen_aspect or 1.778)
    eff_aspect = min(scr_aspect, win_aspect) if win_aspect < scr_aspect else scr_aspect

    # Proportional base (280px at 1920px wide), bounded by scaled tokens
    base_raw = int(round(w * (280.0 / 1920.0)))
    base_w = max(config.S(210), min(config.S(340), base_raw))

    if eff_aspect < 1.68:
        # Narrower monitors (16:10 = 1.60, 3:2 = 1.50, 4:3 = 1.33, half-screen split)
        aspect_mult = max(0.76, min(0.96, eff_aspect / (16.0 / 9.0)))
    elif eff_aspect > 1.95:
        # Ultrawide displays (21:9+): modest breathing room without bloating sidebars
        aspect_mult = min(1.10, 1.0 + (eff_aspect - (16.0 / 9.0)) * 0.10)
    else:
        aspect_mult = 1.0

    desired = int(round(base_w * aspect_mult))
    min_cw = max(config.S(200), int(content_min_w or config.S(260)))
    # Preserve at least 42% width for the central workspace when both panels are open
    max_panel_w = max(config.S(180), int(w * 0.29))
    return max(min(min_cw, max_panel_w), min(max_panel_w, max(desired, min(min_cw, max_panel_w))))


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
        self._ref_worker         = None
        self._timeline_worker    = None
        self._track_worker       = None
        self.engine              = engine
        self.resolve_handler     = resolve_handler
        self.autosave_manager    = AutoSaveManager(self.engine, self.engine.os_doc.get_autosave_dir())
        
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

        # --- Telemetry check fires 500 ms after first paint ---
        QTimer.singleShot(500, self.check_telemetry)

        # --- Auto-update check fires 1500 ms after first paint (after telemetry) ---
        QTimer.singleShot(1500, self._start_update_check)

        # --- Populate timeline/track dropdowns asynchronously; skip redundant refresh ONLY if already connected ---
        rh_init = getattr(self, 'resolve_handler', None)
        self._startup_skip_resolve_refresh = bool(rh_init and rh_init.is_connected())
        self._populate_timeline_track_combos()
        self._startup_skip_resolve_refresh = False

        self._settings_dialog = None

    def _init_workspace_ui(self, prefs: dict, is_rebuild: bool = False):
        """Constructs or cleanly reconstructs visual chrome/panels/pages without touching engine or Resolve."""
        # Reset cached widget lists before building sidebars/panels so rebuilds leave zero stale C++ pointers
        self._panel_headers = []
        self.header_legend = None
        self.lbl_legend_title = None
        self.lbl_legend_hint = None
        self.div_legend = None
        self._legend_signature = None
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
        self._title_bar.transcriptCopyRequested.connect(self._on_copy_transcript_clipboard)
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
                self._mac_action_copy = self._mac_menu_transcript.addAction(self.txt("titlebar_copy_clipboard"))
                self._mac_action_copy.triggered.connect(self._on_copy_transcript_clipboard)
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
        if getattr(self, '_is_closing', False) or getattr(self, '_is_live_transcribing', False):
            return True
        aw = getattr(self, '_analysis_worker', None)
        if aw is not None:
            try:
                if aw.isRunning():
                    return True
            except Exception:
                pass
        st = getattr(self, '_stack', None)
        if st is not None:
            try:
                if st.currentIndex() == 1:
                    return True
            except Exception:
                pass
        return False

    def _start_idle_settings_preload(self):
        """Quietly constructs and preloads SettingsDialog ~1s after MainWindow shows (never during BootSplash/analysis)."""
        if getattr(self, '_is_closing', False):
            return
        if getattr(self, '_settings_dialog', None) is not None:
            return
        if self._is_analysis_active_for_preload():
            tmr = getattr(self, '_settings_preload_timer', None)
            if tmr is None:
                tmr = QTimer(self)
                tmr.setSingleShot(True)
                tmr.timeout.connect(self._start_idle_settings_preload)
                self._settings_preload_timer = tmr
            tmr.start(1500)
            return
        self._preload_settings(incremental=True)

    def _preload_settings(self, incremental: bool = False):
        try:
            if not hasattr(self, '_settings_dialog') or self._settings_dialog is None:
                self._settings_dialog = SettingsDialog(self.engine, self)
                self._settings_dialog.finished.connect(self._on_settings_dialog_finished)
            dlg = self._settings_dialog
            if dlg is None:
                return
            if not incremental:
                # Synchronous RAM pre-build path (zero winId/show/DWM side effects)
                for i in range(dlg.category_list.count()):
                    dlg._ensure_page_built(i)
                return

            # Incremental background RAM pre-build: 1 page per tick, paused if analysis starts or user opens Settings
            self._settings_preload_next_idx = 1

            def _build_next_preload_page():
                if getattr(self, '_is_closing', False):
                    return
                d = getattr(self, '_settings_dialog', None)
                if d is None or not hasattr(d, 'category_list') or not hasattr(d, '_ensure_page_built'):
                    return
                if d.isVisible():
                    return
                if self._is_analysis_active_for_preload():
                    stmr = getattr(self, '_settings_preload_step_timer', None)
                    if stmr is not None:
                        stmr.start(1000)
                    return
                total = d.category_list.count()
                idx = getattr(self, '_settings_preload_next_idx', 1)
                while idx < total and idx in getattr(d, '_built_pages', set()):
                    idx += 1
                if idx < total:
                    d._ensure_page_built(idx)
                    self._settings_preload_next_idx = idx + 1
                    stmr = getattr(self, '_settings_preload_step_timer', None)
                    if stmr is not None and self._settings_preload_next_idx < total:
                        stmr.start(35)

            stmr = getattr(self, '_settings_preload_step_timer', None)
            if stmr is None:
                stmr = QTimer(self)
                stmr.setSingleShot(True)
                stmr.timeout.connect(_build_next_preload_page)
                self._settings_preload_step_timer = stmr
            stmr.start(35)
        except Exception:
            pass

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
            for cname, st in combo_state.items():
                c = getattr(self, cname, None)
                if c is not None and st.get('options'):
                    c.options_list = list(st['options'])
                    if hasattr(c, 'selected_items'):
                        c.selected_items = set(st['selected'])
                    if hasattr(c, 'setText') and st.get('text'):
                        c.setText(st['text'])
            if drop0_files and hasattr(self, 'drop_zone_0'):
                for fpath in drop0_files:
                    if os.path.exists(fpath):
                        self.drop_zone_0.set_file(fpath)
                        break
            if drop1_files and hasattr(self, 'drop_zone_1'):
                for fpath in drop1_files:
                    if os.path.exists(fpath):
                        self.drop_zone_1.set_file(fpath)
                        break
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

            if hasattr(self, 'marker_btn_group') and self.marker_btn_group:
                for btn in self.marker_btn_group.buttons():
                    if btn.property("status_id") == active_marker_id:
                        btn.setChecked(True)
                        break

            if ap_state and hasattr(self, 'audio_preview'):
                self.audio_preview.restore_state_after_rebuild(ap_state)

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
        """Keeps open sidebar panel widths proportional to aspect ratio and never starves central canvas."""
        if not hasattr(self, '_main_h_splitter') or self._main_h_splitter is None:
            return
        left_open = getattr(self, '_panel_left', None) is not None and self._panel_left.isVisible()
        right_open = getattr(self, '_panel_right', None) is not None and self._panel_right.isVisible()
        if not left_open and not right_open:
            return
        sizes = self._main_h_splitter.sizes()
        if len(sizes) != 3:
            return
        orig_sizes = list(sizes)
        win_w = max(640, self.width())
        win_h = max(480, self.height())
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen:
            sg = screen.geometry()
            scr_aspect = float(sg.width()) / float(sg.height()) if sg.height() > 0 else (16.0 / 9.0)
        else:
            scr_aspect = float(win_w) / float(win_h)
        min_center = max(config.S(300), int(win_w * 0.42))
        avail_for_sides = max(0, win_w - min_center)
        if left_open and right_open:
            max_each = avail_for_sides // 2
            sizes[0] = min(sizes[0], max_each) if sizes[0] > 0 else compute_sidebar_panel_width(win_w, win_h, scr_aspect)
            sizes[2] = min(sizes[2], max_each) if sizes[2] > 0 else compute_sidebar_panel_width(win_w, win_h, scr_aspect)
            sizes[1] = max(min_center, win_w - sizes[0] - sizes[2])
        elif left_open and sizes[0] > avail_for_sides:
            sizes[0] = avail_for_sides
            sizes[1] = max(min_center, win_w - sizes[0])
        elif right_open and sizes[2] > avail_for_sides:
            sizes[2] = avail_for_sides
            sizes[1] = max(min_center, win_w - sizes[2])
        if sizes != orig_sizes:
            self._main_h_splitter.setSizes(sizes)

    def animate_script_edit_height(self, target_h: int, duration: int = 260):
        if not hasattr(self, 'welcome_script_edit'):
            return
        if getattr(self, '_script_h_anim', None) and self._script_h_anim.state() == QVariantAnimation.Running:
            self._script_h_anim.stop()

        start_h = self.welcome_script_edit.height()
        if start_h == target_h or duration <= 0:
            self.welcome_script_edit.setFixedHeight(target_h)
            return

        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(start_h)
        anim.setEndValue(target_h)
        anim.setEasingCurve(QEasingCurve.InOutCubic)
        anim.valueChanged.connect(lambda h: self.welcome_script_edit.setFixedHeight(int(h)))
        def _on_finish():
            self.welcome_script_edit.setFixedHeight(target_h)
        anim.finished.connect(_on_finish)
        self._script_h_anim = anim
        anim.start()

    def _sync_script_edit_height(self, animated: bool = False, duration: int = 0):
        if not hasattr(self, 'welcome_script_edit'):
            return
        try:
            from PySide6.QtCore import QPoint
            parent_ref = getattr(self, 'slider_widget', None)
            ref_widget = getattr(self, 'tgl_more_accurate', None) or getattr(self, 'w_row_acc', None)
            target_h = 0
            if ref_widget and parent_ref and self.welcome_script_edit.parentWidget():
                bottom_pt = ref_widget.mapTo(parent_ref, QPoint(0, ref_widget.height()))
                top_y = self.welcome_script_edit.mapTo(parent_ref, QPoint(0, 0)).y()
                if top_y <= 0:
                    top_y = config.S(18) + config.S(4)
                calc_h = bottom_pt.y() - top_y
                if calc_h > config.S(50):
                    target_h = calc_h

            if not target_h:
                is_standalone = getattr(self, 'is_standalone', True)
                target_h = config.S(333) if is_standalone else config.S(267)

            if target_h > config.S(50):
                if animated and duration > 0:
                    self.animate_script_edit_height(target_h, duration)
                elif self.welcome_script_edit.height() != target_h:
                    self.welcome_script_edit.setFixedHeight(target_h)
        except Exception as e:
            from osdoc import log_error
            log_error(f"_sync_script_edit_height error: {e}")

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self._enforce_native_always_on_top()

    def _enforce_native_always_on_top(self):
        try:
            enable = bool(getattr(self, '_always_on_top_active', False))
            if self.isVisible() and self.testAttribute(Qt.WA_WState_Created):
                os_doc = getattr(getattr(self, 'engine', None), 'os_doc', None)
                if os_doc:
                    win_id = int(self.winId())
                    if getattr(os_doc, 'is_win', False) and hasattr(os_doc, 'is_window_topmost'):
                        if os_doc.is_window_topmost(win_id) != enable:
                            os_doc.set_always_on_top(win_id, enable)
                    elif enable:
                        os_doc.set_always_on_top(win_id, True)
        except Exception:
            pass

    def _apply_always_on_top(self, enable: bool):
        enable = bool(enable)
        self._always_on_top_active = enable
        native_ok = False
        try:
            win_id = int(self.winId()) if self.testAttribute(Qt.WA_WState_Created) else 0
            if win_id and hasattr(self, 'engine') and hasattr(self.engine, 'os_doc'):
                native_ok = bool(self.engine.os_doc.set_always_on_top(win_id, enable))
        except Exception:
            native_ok = False

        if not native_ok or not self.isVisible():
            self.setWindowFlag(Qt.WindowStaysOnTopHint, enable)
            if self.isVisible():
                if self.isMaximized():
                    self.showMaximized()
                elif self.isFullScreen():
                    self.showFullScreen()
                else:
                    self.show()
                if self.testAttribute(Qt.WA_WState_Created) and hasattr(self, 'engine') and hasattr(self.engine, 'os_doc'):
                    try:
                        self.engine.os_doc.set_always_on_top(int(self.winId()), enable)
                    except Exception:
                        pass

        dlg = getattr(self, '_settings_dialog', None)
        if dlg is not None and hasattr(dlg, 'set_always_on_top_state'):
            dlg.set_always_on_top_state(self._always_on_top_active)

    def set_panel_headers_visible(self, visible: bool) -> None:
        """Show or hide all sidebar panel headers (titles, descriptions, dividers)."""
        if not hasattr(self, 'prefs') or not isinstance(self.prefs, dict):
            self.prefs = {}
        self.prefs['show_panel_headers'] = bool(visible)
        alive_headers = []
        for h in getattr(self, '_panel_headers', []):
            if not h:
                continue
            try:
                h.setVisible(bool(visible))
                alive_headers.append(h)
            except RuntimeError:
                pass
        self._panel_headers = alive_headers
        has_items = getattr(self, '_legend_has_items', False)
        for w_name, cond in (
            ('header_legend', bool(visible)),
            ('lbl_legend_title', bool(visible)),
            ('lbl_legend_hint', bool(visible) and has_items),
            ('div_legend', bool(visible) and has_items),
        ):
            w = getattr(self, w_name, None)
            if w is not None:
                try:
                    w.setVisible(cond)
                except RuntimeError:
                    setattr(self, w_name, None)


    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_sidebars(self, run_crash_check: bool = True):
        """
        Left and right vertical activity frames overlaying the main window.
        """
        self._sidebar_left = QFrame(self)
        self._sidebar_left.setFixedWidth(config.SIDEBAR_WIDTH)
        self._sidebar_left.setStyleSheet(f"QFrame {{ background-color: {config.SIDEBAR_BG}; border: none; }}")
        left_layout = QVBoxLayout(self._sidebar_left)
        left_layout.setContentsMargins(0, config.S(6), 0, config.S(6))
        left_layout.setSpacing(config.S(6))
        left_layout.setAlignment(Qt.AlignHCenter)
        
        self._drag_zone_left = SidebarDragZone(self._sidebar_left)
        drag_layout_left = self._drag_zone_left.layout()
        drag_layout_left.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        left_layout.addWidget(self._drag_zone_left)
        
        self.btn_nav_script = SidebarButton("\U0001f4dd", self.txt("tool_script_analysis"), "script_analysis", tooltip_widget=self.shared_tooltip)
        self.btn_nav_script.clicked.connect(lambda: self._toggle_activity("script_analysis"))
        drag_layout_left.addWidget(self.btn_nav_script, 0, Qt.AlignHCenter)
        
        self.btn_nav_silence = SidebarButton("\U0001f507", self.txt("tool_silence"), "silence", tooltip_widget=self.shared_tooltip)
        self.btn_nav_silence.clicked.connect(lambda: self._toggle_activity("silence"))
        drag_layout_left.addWidget(self.btn_nav_silence, 0, Qt.AlignHCenter)

        self.btn_nav_fillers = SidebarButton("\U0001f4ac", self.txt("tool_filler_words"), "fillers", tooltip_widget=self.shared_tooltip)
        self.btn_nav_fillers.clicked.connect(lambda: self._toggle_activity("fillers"))
        drag_layout_left.addWidget(self.btn_nav_fillers, 0, Qt.AlignHCenter)
        
        self.btn_nav_settings = SidebarButton("\u2699", self.txt("tool_settings"), "settings", tooltip_widget=self.shared_tooltip, is_draggable=False)
        self.btn_nav_settings.clicked.connect(lambda: self._on_settings())
        left_layout.addWidget(self.btn_nav_settings, 0, Qt.AlignHCenter)
        
        self._sidebar_left.hide()

        self._sidebar_right = QFrame(self)
        self._sidebar_right.setFixedWidth(config.SIDEBAR_WIDTH)
        self._sidebar_right.setStyleSheet(f"QFrame {{ background-color: {config.SIDEBAR_BG}; border: none; }}")
        right_layout = QVBoxLayout(self._sidebar_right)
        right_layout.setContentsMargins(0, config.S(6), 0, config.S(6))
        right_layout.setSpacing(config.S(6))
        right_layout.setAlignment(Qt.AlignHCenter)
        
        self._drag_zone_right = SidebarDragZone(self._sidebar_right)
        drag_layout_right = self._drag_zone_right.layout()
        drag_layout_right.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        right_layout.addWidget(self._drag_zone_right)
        
        self.btn_nav_main = SidebarButton("\U0001f6e0\ufe0f", self.txt("tool_main_panel"), "main_panel", tooltip_widget=self.shared_tooltip, is_right_side=True)
        self.btn_nav_main.clicked.connect(lambda: self._toggle_activity("main_panel"))
        drag_layout_right.addWidget(self.btn_nav_main, 0, Qt.AlignHCenter)
        
        self.btn_nav_assembly = SidebarButton("\u2699\ufe0f", self.txt("tool_assembly"), "assembly", tooltip_widget=self.shared_tooltip, is_right_side=True)
        self.btn_nav_assembly.clicked.connect(lambda: self._toggle_activity("assembly"))
        drag_layout_right.addWidget(self.btn_nav_assembly, 0, Qt.AlignHCenter)

        self.btn_nav_colors = SidebarButton("\U0001f3a8", self.txt("tool_colors"), "colors", tooltip_widget=self.shared_tooltip, is_right_side=True)
        self.btn_nav_colors.clicked.connect(lambda: self._toggle_activity("colors"))
        drag_layout_right.addWidget(self.btn_nav_colors, 0, Qt.AlignHCenter)

        self._sidebar_right.hide()
        self._restore_sidebar_layout()
        
        if run_crash_check:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(1000, self._check_crash_recovery)

        
    def _check_crash_recovery(self):
        import os, json
        from PySide6.QtWidgets import QDialog
        
        flag_path = os.path.join(self.engine.os_doc.get_autosave_dir(), '.clean_exit')
        meta_path = os.path.join(self.engine.os_doc.get_autosave_dir(), 'recovery_meta.json')
        save_path = os.path.join(self.engine.os_doc.get_autosave_dir(), 'recovery.bws')
        
        crashed = False
        if not os.path.exists(flag_path) and os.path.exists(meta_path) and os.path.exists(save_path):
            crashed = True
            
        if crashed:
            try:
                with open(meta_path, 'r') as f:
                    meta = json.load(f)
                
                proj_name = meta.get('project_name', 'Unknown')
                timestamp = meta.get('timestamp', 'Unknown time')
                
                msg_text = self.txt('msg_crash_desc').format(project=proj_name, time=timestamp)
                msg_box = WorkspaceWarningOverlay(
                    self._stack,
                    self.txt('msg_crash_title'),
                    msg_text,
                    self.txt('btn_restore'),
                    btn_cancel_text=self.txt('btn_discard')
                )
                if msg_box.exec() == QDialog.Accepted:
                    # Restore project
                    self._on_import_project(override_path=save_path)
            except Exception as e:
                from osdoc import log_error
                log_error(f"Failed to check crash recovery: {e}")
                
        # Now that we've checked, remove the flag if it exists, so next exit must be clean to rewrite it
        try:
            if os.path.exists(flag_path):
                os.remove(flag_path)
        except Exception:
            pass

    def _build_central_workspace(self):
        """
        Main container incorporating sidebars, panels, and central stack using QHBoxLayout.
        """
        main_container = QWidget()
        main_container.setObjectName("MainContainer")
        main_container.setAttribute(Qt.WA_StyledBackground, True)
        main_container.setStyleSheet(f"#MainContainer {{ background-color: {config.BG_COLOR}; }}")
        main_layout = QHBoxLayout(main_container)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Build Panels
        self._panel_left = QFrame()
        self._panel_left.setMinimumWidth(config.S(150))
        self._panel_left.setObjectName("leftPanel")
        self._panel_left.setStyleSheet(f"QFrame#leftPanel {{ background-color: {config.BG_COLOR}; }} QFrame#ActivityPanel {{ background-color: #212121; border-radius: {config.S(6)}px; }}")
        QVBoxLayout(self._panel_left).setContentsMargins(0, 0, 0, 0)
        self._panel_left.hide()

        self._stack = QStackedWidget()
        self._stack.setObjectName("stack")
        self._stack.setStyleSheet(f"QStackedWidget#stack {{ background-color: {config.BG_COLOR}; }}")
        self._stack.addWidget(self._build_welcome_screen())   # index 0
        self._stack.addWidget(self._build_page_processing())  # index 1
        self._stack.addWidget(self._build_page_editor())      # index 2
        self._stack.setCurrentIndex(0)

        self._panel_right = QFrame()
        self._panel_right.setMinimumWidth(config.S(150))
        self._panel_right.setObjectName("rightPanel")
        self._panel_right.setStyleSheet(f"QFrame#rightPanel {{ background-color: {config.BG_COLOR}; }} QFrame#ActivityPanel {{ background-color: #212121; border-radius: {config.S(6)}px; }}")
        QVBoxLayout(self._panel_right).setContentsMargins(0, 0, 0, 0)
        self._panel_right.hide()
        
        self.activities = {}
        self.active_activity = None
        self._build_activities()
        
        if hasattr(self, 'welcome_script_edit') and hasattr(self, 'text_script'):
            def sync_scripts(source, target):
                if source.toPlainText() != target.toPlainText():
                    target.setPlainText(source.toPlainText())
            
            self.welcome_script_edit.textChanged.connect(lambda: sync_scripts(self.welcome_script_edit, self.text_script))
            self.text_script.textChanged.connect(lambda: sync_scripts(self.text_script, self.welcome_script_edit))
            if self.text_script.toPlainText():
                self.welcome_script_edit.setPlainText(self.text_script.toPlainText())


        # Splitter layout for panels and stack
        self._main_h_splitter = GripSplitter(Qt.Horizontal)
        self._main_h_splitter.setChildrenCollapsible(False)
        self._main_h_splitter.addWidget(self._panel_left)
        self._main_h_splitter.addWidget(self._stack)
        self._main_h_splitter.addWidget(self._panel_right)
        self._main_h_splitter.setStretchFactor(0, 0)
        self._main_h_splitter.setStretchFactor(1, 1)
        self._main_h_splitter.setStretchFactor(2, 0)

        self._main_h_splitter.setHandleWidth(config.S(6))
        self._main_h_splitter.setStyleSheet("QSplitter { border: none; background: transparent; }")

        # Add everything to main layout in exact order
        main_layout.addWidget(self._sidebar_left)
        main_layout.addWidget(self._main_h_splitter)
        main_layout.addWidget(self._sidebar_right)

        # ── CSD: add content area under the title bar in the root frame ───────
        self._root_layout.addWidget(main_container, 1)

        # ── Full-width Bottom Media Preview & Playback Dock ──────────────────
        from gui.components.audio_preview import AudioPreviewWidget
        self.audio_preview = AudioPreviewWidget(self._root_frame, self)
        self.waveform_timeline = getattr(self.audio_preview, 'waveform_timeline', None)
        self._root_layout.addWidget(self.audio_preview, 0)
        self._main_h_splitter.splitterMoved.connect(lambda *_: self.audio_preview.update_seek_margins())

        self.setCentralWidget(self._root_frame)
        self.go_to_page(0)


    def _toggle_activity(self, activity_id: str):
        target_btn = None
        target_splitter = None
        
        for widget in self.findChildren(SidebarButton):
            if widget.activity_id == activity_id:
                target_btn = widget
                target_splitter = self._panel_right if widget.is_right_side else self._panel_left
                break
                    
        if not target_btn or not target_splitter:
            return  # Activity button not found in sidebars

        assert target_btn is not None
        assert target_splitter is not None

        activity_widget = self.activities[activity_id]
        sidebar = self._sidebar_left if not target_btn.is_right_side else self._sidebar_right
        
        is_already_active = target_btn.is_active
        
        if is_already_active:
            target_splitter.hide()
            target_btn.set_active(False)
            current_page = self._stack.currentWidget()
            if current_page and hasattr(current_page, 'resizeEvent'):
                current_page.resizeEvent(None)
            if hasattr(self, 'audio_preview') and self.audio_preview:
                self.audio_preview.update_seek_margins()
                QTimer.singleShot(0, self.audio_preview.update_seek_margins)
        else:
            for widget in self.findChildren(SidebarButton):
                if widget.is_right_side == target_btn.is_right_side:
                    widget.set_active(False)
                    
            target_btn.set_active(True)
            layout = target_splitter.layout()
            
            # Clear existing items safely
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().hide()
                    item.widget().setParent(None)
                    
            layout.addWidget(activity_widget)
            activity_widget.show()
            
            was_hidden = not target_splitter.isVisible()
            target_splitter.show()
            if was_hidden:
                sizes = self._main_h_splitter.sizes()
                win_w = max(640, self.width())
                win_h = max(480, self.height())

                screen = self.screen() or QGuiApplication.primaryScreen()
                if screen:
                    s_geo = screen.geometry()
                    screen_aspect = float(s_geo.width()) / float(s_geo.height()) if s_geo.height() > 0 else (16.0 / 9.0)
                else:
                    screen_aspect = float(win_w) / float(win_h)

                min_content_w = config.S(250)
                try:
                    content_w = getattr(activity_widget, '_content_widget', activity_widget)
                    if content_w and content_w.layout():
                        min_content_w = max(min_content_w, content_w.layout().minimumSize().width())
                except Exception:
                    pass

                target_w = compute_sidebar_panel_width(
                    win_w=win_w,
                    win_h=win_h,
                    screen_aspect=screen_aspect,
                    content_min_w=min_content_w,
                )

                if target_splitter == self._panel_left:
                    diff = target_w - sizes[0]
                    sizes[0] = target_w
                    sizes[1] = max(0, sizes[1] - diff)
                elif target_splitter == self._panel_right:
                    diff = target_w - sizes[2]
                    sizes[2] = target_w
                    sizes[1] = max(0, sizes[1] - diff)
                self._main_h_splitter.setSizes(sizes)
                self._update_open_panel_widths()
                current_page = self._stack.currentWidget()
                if current_page and hasattr(current_page, 'resizeEvent'):
                    current_page.resizeEvent(None)
            if hasattr(self, 'audio_preview') and self.audio_preview:
                self.audio_preview.update_seek_margins()
                QTimer.singleShot(0, self.audio_preview.update_seek_margins)

    def _save_sidebar_layout(self):
        prefs = self.engine.load_preferences() or {}

        left_order = []
        for i in range(self._drag_zone_left.layout().count()):
            w = self._drag_zone_left.layout().itemAt(i).widget()
            if isinstance(w, SidebarButton): left_order.append(w.activity_id)

        right_order = []
        for i in range(self._drag_zone_right.layout().count()):
            w = self._drag_zone_right.layout().itemAt(i).widget()
            if isinstance(w, SidebarButton): right_order.append(w.activity_id)

        prefs['sidebar_left'] = left_order
        prefs['sidebar_right'] = right_order
        self.engine.save_preferences(prefs)

    def _restore_sidebar_layout(self):
        prefs = self.engine.load_preferences() or {}
        left_saved = prefs.get('sidebar_left', [])
        right_saved = prefs.get('sidebar_right', [])

        if not left_saved and not right_saved: return

        # Zmapuj i wyczyść obecne przyciski
        btns_map = {}
        for dz in [self._drag_zone_left, self._drag_zone_right]:
            layout = dz.layout()
            for i in reversed(range(layout.count())):
                w = layout.itemAt(i).widget()
                if isinstance(w, SidebarButton):
                    btns_map[w.activity_id] = w
                    layout.removeWidget(w)

        # Odtwórz poprawną kolejność dla lewej strony
        for act_id in left_saved:
            if act_id in btns_map:
                btn = btns_map.pop(act_id)
                btn.is_right_side = False
                self._drag_zone_left.layout().addWidget(btn, 0, Qt.AlignHCenter)

        # Odtwórz poprawną kolejność dla prawej strony (Colors na samym dole)
        if 'colors' in right_saved and 'assembly' in right_saved:
            if right_saved.index('colors') < right_saved.index('assembly'):
                right_saved.remove('colors')
                right_saved.append('colors')

        for act_id in right_saved:
            if act_id in btns_map:
                btn = btns_map.pop(act_id)
                btn.is_right_side = True
                self._drag_zone_right.layout().addWidget(btn, 0, Qt.AlignHCenter)

        # Resztki: przyciski prawe lądują na prawo, lewe na lewo
        for btn in btns_map.values():
            if getattr(btn, 'is_right_side', False):
                self._drag_zone_right.layout().addWidget(btn, 0, Qt.AlignHCenter)
            else:
                btn.is_right_side = False
                self._drag_zone_left.layout().addWidget(btn, 0, Qt.AlignHCenter)

    def _build_activities(self):
        from gui.panels import (
            build_script_panel, build_silence_panel, build_fillers_panel,
            build_main_workspace_panel, build_assembly_panel, build_colors_panel
        )
        self._favorite_proxies = {}
        self._pin_buttons = {}

        self.activities["script_analysis"] = build_script_panel(self)
        self.activities["silence"] = build_silence_panel(self)
        self.activities["fillers"] = build_fillers_panel(self)
        self.activities["main_panel"] = build_main_workspace_panel(self)
        self.activities["colors"] = build_colors_panel(self)
        self.activities["assembly"] = build_assembly_panel(self)

        self.btn_analyze_standalone.installEventFilter(self)
        self.btn_clear_transcript.installEventFilter(self)

        # Signal Connections
        self.btn_import_script.clicked.connect(self._on_import_script)
        self.btn_clear_script.clicked.connect(self._on_clear_script)
        self.btn_analyze_compare.clicked.connect(self._on_analyze_compare)
        self.btn_side_by_side_compare.clicked.connect(self._on_side_by_side_compare)
        self.btn_analyze_standalone.clicked.connect(self._on_analyze_standalone)
        self.tgl_auto_filler.toggled.connect(self._on_auto_filler_toggled)
        self.btn_assemble.assembleClicked.connect(self._on_assemble)
        
    def _is_input_widget(self, w=None):
        if w is None:
            from PySide6.QtWidgets import QApplication
            w = QApplication.focusWidget()
        if w is None:
            return False
        from PySide6.QtWidgets import QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox
        if isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)):
            return True
        cur = w
        while cur is not None:
            if cur.objectName() in ('InlineWordEditBox', 'InlineWordEdit', 'SearchContainer'):
                return True
            meta = cur.metaObject()
            while meta:
                cname = meta.className()
                if any(k in cname for k in ('Edit', 'Input', 'Spin', 'Text', 'Search')):
                    return True
                meta = meta.superClass()
            if cur is self:
                break
            cur = cur.parentWidget()
        return False

    def _update_shortcut_enabled_states(self):
        from PySide6.QtWidgets import QApplication
        active_win = QApplication.activeWindow()
        focus_w = QApplication.focusWidget()
        settings_dlg = getattr(self, '_settings_dialog', None)
        in_settings = bool(
            settings_dlg is not None and (
                (hasattr(settings_dlg, 'isVisible') and settings_dlg.isVisible() and active_win is settings_dlg)
                or (focus_w is not None and (focus_w is settings_dlg or settings_dlg.isAncestorOf(focus_w)))
            )
        )
        canvas = getattr(self, 'text_canvas', None)
        in_inline = bool(
            canvas is not None and (
                getattr(canvas, '_inline_editor', None) is not None
                or getattr(canvas, '_inline_container', None) is not None
            )
        )
        in_other_win = bool(
            (active_win is not None and active_win is not self)
            or (focus_w is not None and focus_w.window() is not self)
        )
        active = self.isActiveWindow() and active_win is self
        in_input = self._is_input_widget(focus_w)
        enable_shortcuts = active and not in_input and not in_settings and not in_inline and not in_other_win

        is_editor_page = bool(hasattr(self, '_stack') and self._stack.currentIndex() == 2)
        if not enable_shortcuts or not is_editor_page:
            self._cancel_cursor_follow()
        editor_only = getattr(self, '_editor_only_shortcuts', ())
        for sc in getattr(self, '_active_shortcuts', []):
            try:
                sc.setEnabled(enable_shortcuts and (is_editor_page or sc not in editor_only))
            except RuntimeError:
                pass

        for attr in ('sc_undo', 'sc_redo', 'sc_redo_y', 'sc_redo_shift_z', 'sc_export'):
            sc = getattr(self, attr, None)
            if sc is not None:
                try:
                    sc.setEnabled(enable_shortcuts)
                except RuntimeError:
                    pass

    def _get_configured_shortcuts_dict(self) -> dict:
        os_doc = getattr(getattr(self, 'engine', None), 'os_doc', None)
        settings_dict = getattr(os_doc, 'settings', None) if os_doc is not None else None
        if isinstance(settings_dict, dict) and isinstance(settings_dict.get('shortcuts'), dict):
            return settings_dict.get('shortcuts', {})
        if getattr(self, 'engine', None) is not None:
            try:
                prefs = self.engine.load_preferences() or {}
                if isinstance(prefs.get('shortcuts'), dict):
                    return prefs.get('shortcuts', {})
            except Exception:
                pass
        return {}

    def _cancel_cursor_follow(self) -> None:
        if getattr(self, '_cursor_follow_active_key', None) is not None:
            self._cursor_follow_active_key = None
        wt = getattr(self, 'waveform_timeline', None)
        if wt is not None and getattr(wt, '_cursor_follow_active', False):
            try:
                wt.end_cursor_follow()
            except Exception:
                pass

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        etype = event.type()
        if etype == QEvent.Type.WindowDeactivate:
            self._cancel_cursor_follow()
        elif etype == QEvent.Type.KeyRelease:
            held_key = getattr(self, '_cursor_follow_active_key', None)
            if held_key is not None:
                if hasattr(event, 'isAutoRepeat') and event.isAutoRepeat():
                    return True
                try:
                    kval = int(event.key())
                    if kval == held_key or kval in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
                        if kval == held_key:
                            self._cancel_cursor_follow()
                            return True
                        # If a modifier-based combo (e.g. Shift+C) lost its modifier, end follow too
                        scs = self._get_configured_shortcuts_dict()
                        c_seq = str(scs.get('timeline_playhead_to_cursor', 'C') or '').strip()
                        if '+' in c_seq:
                            self._cancel_cursor_follow()
                except Exception:
                    self._cancel_cursor_follow()
        elif etype == QEvent.Type.KeyPress:
            if not self.isActiveWindow() or QApplication.activeWindow() is not self:
                return super().eventFilter(watched, event)
            if self._is_input_widget():
                return super().eventFilter(watched, event)
            canvas = getattr(self, 'text_canvas', None)
            if canvas is not None and (
                getattr(canvas, '_inline_editor', None) is not None
                or getattr(canvas, '_inline_container', None) is not None
            ):
                return super().eventFilter(watched, event)
            try:
                scs = self._get_configured_shortcuts_dict()
                key_val = event.key()
                mods = event.modifiers()
                mod_val = mods.value if hasattr(mods, 'value') else int(mods)
                kp_mask = Qt.KeypadModifier.value if hasattr(Qt.KeypadModifier, 'value') else int(Qt.KeypadModifier)
                combo = key_val | (mod_val & ~kp_mask)
                seq_str = QKeySequence(combo).toString()

                # HF-07: Dynamic tap / hold Playhead-to-Cursor shortcut (default 'C')
                is_editor_page = bool(hasattr(self, '_stack') and self._stack.currentIndex() == 2)
                c_key = str(scs.get('timeline_playhead_to_cursor', 'C') or '').strip()
                if is_editor_page and c_key and seq_str and seq_str.lower() == c_key.lower():
                    wt = getattr(self, 'waveform_timeline', None)
                    if wt is not None and wt.isVisible() and getattr(wt, '_duration', 0.0) > 0:
                        if hasattr(event, 'isAutoRepeat') and event.isAutoRepeat():
                            return True
                        if getattr(self, '_cursor_follow_active_key', None) is None:
                            self._cursor_follow_active_key = int(key_val)
                            wt.begin_cursor_follow()
                        return True

                if hasattr(self, 'audio_preview') and getattr(self.audio_preview, 'is_preview_active', lambda: False)():
                    play_key = scs.get('play_stop', 'Space')
                    back_key = scs.get('skip_backward', 'Left')
                    fwd_key  = scs.get('skip_forward', 'Right')

                    if play_key and seq_str == play_key:
                        self.audio_preview.toggle_play()
                        return True
                    elif back_key and seq_str == back_key:
                        self.audio_preview.skip_backward()
                        return True
                    elif fwd_key and seq_str == fwd_key:
                        self.audio_preview.skip_forward()
                        return True
            except Exception:
                pass

        elif etype == QEvent.Type.Enter:
            if watched == getattr(self, 'btn_analyze_standalone', None):
                self.shared_tooltip.show_at(watched, self.txt("tooltip_standalone"), is_right_side=False)
            elif watched == getattr(self, 'btn_clear_transcript', None):
                self.shared_tooltip.show_at(watched, self.txt("tooltip_clear_all_markings"), is_right_side=True)
        elif etype == QEvent.Type.Leave:
            if watched in (getattr(self, 'btn_analyze_standalone', None), getattr(self, 'btn_clear_transcript', None)):
                self.shared_tooltip.hide()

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
        """Updates visual layers while leaving inaudible tokens untouched, pushes Undo snapshot, and refreshes UI."""
        for w in (updated_words or []):
            if isinstance(w, dict) and not (w.get('is_inaudible') or w.get('type') == 'inaudible'):
                self._calculate_visual_layer(w)
        if pre_words and hasattr(self, 'undo_manager') and self.undo_manager:
            self.undo_manager.push({
                "type": "snapshot",
                "changes": True,
                "words_data": pre_words,
                "manual_edits": pre_manual or {},
            })
        self.text_canvas.load_data(updated_words)
        if hasattr(self, '_rebuild_segments_and_refresh_editor'):
            self._rebuild_segments_and_refresh_editor()
        elif hasattr(self, '_refresh_cut_preview'):
            self._refresh_cut_preview()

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
        # Always fetch the currently active timeline from DaVinci before cutting
        rh = getattr(self.engine, 'resolve_handler', None)
        if rh:
            rh.get_current_timeline_name()
                
        localized_color_name = self.txt(f"resolve_color_{color_name.lower()}")
        title = self.txt("msg_cut_color_title").format(color=localized_color_name)
        desc = self.txt("msg_cut_color_desc")
        
        box = CustomMsgBox(self, title, desc, self.txt("btn_cut_new_timeline"), self.txt("btn_cut_current_timeline"), self.txt("btn_cancel"))
        ret = box.exec()
        if ret == 2: return
        new_timeline = (ret == 1)
        res = self.engine.api_delete_clips_by_color(color_name, new_timeline) or {}

        # Always report the outcome: a silent 0-clip cut looked like "delete does nothing"
        tl_name = res.get("timeline_name", "")
        if not res.get("ok"):
            msg_title = self.txt("msg_warning")
            msg = self.txt("msg_cut_result_failed").format(error=res.get("error") or "?")
        elif res.get("deleted", 0) == 0:
            if self._offer_assemble_without(color_name, localized_color_name, tl_name):
                return
            msg_title = self.txt("msg_warning")
            msg = self.txt("msg_cut_result_none").format(
                color=localized_color_name, tl=tl_name,
                assemble=self.txt("btn_assemble"), original=self.txt("titlebar_original"))
        else:
            msg_title = self.txt("msg_success")
            msg = self.txt("msg_cut_result_deleted").format(count=res["deleted"], color=localized_color_name, tl=tl_name)
        CustomMsgBox(self, msg_title, msg, self.txt("btn_ok")).exec()

    def _offer_assemble_without(self, color_name, localized_color_name, tl_name):
        """Nothing of this colour exists in Resolve yet (colours only reach Resolve via
        Assemble, the step people miss). If BadWords has parts of that colour marked, offer
        to assemble a new timeline without them in one step. Returns True if offered."""
        if getattr(self, '_is_live_transcribing', False):
            return False
        canvas = getattr(self, 'text_canvas', None)
        if not canvas or not canvas.words_data:
            return False
        is_silence = color_name.lower() == "tan"
        auto_btn = getattr(self, 'color_cut_buttons', {}).get(color_name)
        if not is_silence and auto_btn is None:
            return False

        # Count what an assembly would remove for this colour alone
        probe = dict(self.engine.load_preferences() or {})
        probe['auto_cut_colors'] = [] if is_silence else [color_name]
        probe['silence_cut'] = is_silence
        probe['silence_mark'] = False
        rh = getattr(self.engine, 'resolve_handler', None)
        fps = getattr(rh, 'fps', None) or 24.0
        try:
            _, cut_ops = self.engine.calculate_timeline_structure_with_cuts(
                [dict(w) for w in canvas.words_data], fps, probe)
        except Exception:
            return False
        if not cut_ops:
            return False

        if is_silence:
            note = self.txt("msg_cut_offer_note_silence").format(setting=self.txt("lbl_detect_and_cut_silence"))
        else:
            note = self.txt("msg_cut_offer_note_auto").format(color=localized_color_name)
        msg = self.txt("msg_cut_offer_assemble").format(
            color=localized_color_name, tl=tl_name, assemble=self.txt("btn_assemble"),
            count=len(cut_ops), note=note)
        box = CustomMsgBox(self, self.txt("msg_warning"), msg,
                           self.txt("btn_cut_assemble_without").format(color=localized_color_name),
                           self.txt("btn_cancel"))
        if box.exec() == 1:
            if is_silence:
                self.tgl_silence_cut.setChecked(True)
            else:
                auto_btn.setChecked(True)
            self._on_assemble()
        return True

    def _on_analyze_standalone(self):
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            dlg = CustomMsgBox(self, self.txt("msg_warning"), self.txt("msg_no_active_transcription_t"), self.txt("btn_ok"))
            dlg.exec()
            return
        if getattr(self, '_standalone_worker', None) is not None and self._standalone_worker.isRunning():
            return

        prefs = self.engine.load_preferences() or {}
        show_inaudible = prefs.get('show_inaudible', True)

        import copy
        pre_words = copy.deepcopy(self.text_canvas.words_data)
        pre_manual = copy.deepcopy(getattr(self.text_canvas, 'manual_edits', {}))
        work_words = copy.deepcopy(self.text_canvas.words_data)

        # Short/medium clips finish in a few milliseconds synchronously; offload multi-hour
        # transcripts (> 3,000 tokens) to a background QThread so GUI never blocks > 15 ms.
        if len(work_words) <= 3000:
            updated_words, _ = self.engine.run_standalone_analysis(work_words, show_inaudible)
            self._finalize_analysis_words(updated_words, pre_words=pre_words, pre_manual=pre_manual)
            return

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

        if hasattr(self, 'btn_analyze_standalone') and self.btn_analyze_standalone is not None:
            self.btn_analyze_standalone.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)

        worker = _StandaloneWorker(self.engine, work_words, show_inaudible, parent=self)
        self._standalone_worker = worker

        def _cleanup_worker():
            QApplication.restoreOverrideCursor()
            if hasattr(self, 'btn_analyze_standalone') and self.btn_analyze_standalone is not None:
                self.btn_analyze_standalone.setEnabled(True)
            self._standalone_worker = None
            worker.deleteLater()

        def _on_ok(updated_words):
            _cleanup_worker()
            self._finalize_analysis_words(updated_words, pre_words=pre_words, pre_manual=pre_manual)

        def _on_err(err_msg):
            _cleanup_worker()
            from osdoc import log_error
            log_error(f"[StandaloneWorker] Failed: {err_msg}")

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

    def _build_data_packet(self):
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data: return None
        clean_words = self._get_clean_words_data()
        if getattr(self, '_current_chapter_idx', -1) >= 0 and getattr(self, '_chapters', []):
            self._chapters[self._current_chapter_idx]['words'] = clean_words
            
        analysis_time = ""
        if hasattr(self, 'lbl_analysis_duration') and self.lbl_analysis_duration.isVisible():
            analysis_time = getattr(self, '_last_analysis_time_raw', None)
            if not analysis_time:
                import re
                time_match = re.search(r'\d+:\d+', self.lbl_analysis_duration.text())
                analysis_time = time_match.group(0) if time_match else self.lbl_analysis_duration.text()
                
        return {
            "words_data":     clean_words,
            "chapters":       [
                {**ch, "words": [{k: v for k, v in w.items() if not k.startswith('_') or k == '_is_hallucination'} for w in ch.get("words", [])]}
                for ch in getattr(self, '_chapters', [])
            ],
            "current_chapter_idx": getattr(self, '_current_chapter_idx', -1),
            "script_content": getattr(self, 'text_script', None).toPlainText() if hasattr(self, 'text_script') else "",
            "transcription_source": getattr(self, '_transcription_source', None),
            "auto_cut_colors": self._get_active_auto_cut_colors(),
            "sbs_cache":      None,
            "analysis_time":  analysis_time
        }

    def _build_autosave_payload(self):
        packet = self._build_data_packet()
        bws_extras = {
            "drt_path": getattr(self, '_extracted_drt_path', None),
            "media_inventory": getattr(self, '_media_inventory', []),
            "assembly_recipe": getattr(self, '_assembly_recipe', None),
            # In autosave we skip exactly re-computing the fingerprint to avoid DaVinci lag, it will rely on timeline name during recovery
        }
        
        # Audio path is already embedded or resolved by save_worker, but we can also set it if known:
        audio_path = None
        if hasattr(self, '_current_audio_file'):
            audio_path = self._current_audio_file
        bws_extras["audio_path"] = audio_path
            
        return packet, bws_extras

    def _on_export_project(self):
        packet = self._build_data_packet()
        if not packet: return
        from PySide6.QtWidgets import QFileDialog
        import os
        
        saves_dir = getattr(self.engine.os_doc, 'saves_dir', os.path.join(self.engine.os_doc.install_dir, "saves"))
        os.makedirs(saves_dir, exist_ok=True)
        
        # SMART TIMELINE NAMING
        timeline_name = "Project"
        snap = packet.get("transcription_source") or {}
        if snap.get("timeline_name"):
            timeline_name = snap["timeline_name"]
            
        safe_name = "".join([c for c in timeline_name if c.isalpha() or c.isdigit() or c in ' -_']).rstrip()
        default_filename = f"BadWords_{safe_name}.bws"
        
        path, _ = QFileDialog.getSaveFileName(self, self.txt("btn_export_project"), os.path.join(saves_dir, default_filename), "BadWords Save (*.bws);;JSON Files (*.json)")
        if not path: return

        if path.endswith('.json'):
            self.engine.save_project_state(path, packet)
        else:
            # Gather .bws specific data
            audio_path = None
            words = packet.get("words_data", [])
            if words and words[0].get("meta_audio_path"):
                audio_path = words[0].get("meta_audio_path")
                
            is_file_mode = (
                (snap.get("source_type") == "file")
                or (getattr(self, 'current_source_type', 'resolve') == 'file')
            )

            drt_path = getattr(self, '_extracted_drt_path', None)
            if not is_file_mode and not drt_path and hasattr(self, 'engine') and hasattr(self, 'resolve_handler') and self.resolve_handler:
                # Try to export DRT from DaVinci Resolve right now if we don't have one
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
            created_temp_xml = False
            if not is_file_mode and getattr(self, 'resolve_handler', None) and self.resolve_handler.is_connected() and getattr(self, '_transcription_source', None):
                tl_name = self._transcription_source.get("timeline_name")
                if tl_name and (not xml_path or not os.path.exists(xml_path)):
                    try:
                        from osdoc import get_resolve_exchange_temp_dir
                        temp_dir = get_resolve_exchange_temp_dir(self.engine.os_doc, self.resolve_handler)
                        safe_name = "".join(c for c in tl_name if c.isalnum() or c in '_- ')
                        cand_xml = os.path.join(temp_dir, f"bws_source_{safe_name.replace(' ', '_')}.xml")
                        if self.resolve_handler.export_timeline_xml(tl_name, cand_xml):
                            xml_path = cand_xml
                            created_temp_xml = True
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
            if created_temp_xml and xml_path and os.path.exists(xml_path):
                try: os.remove(xml_path)
                except Exception: pass
            
        self._show_temporary_status(self.txt("msg_transcript_exported"))

    def _build_transcript_plaintext(self):
        """Build a plain-text representation of the current transcript.
        Segmented view → one line per segment.
        Continuous view → one long paragraph.
        Returns str or None if no data."""
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            return None

        prefs = self.engine.load_preferences() or {}
        view_mode = prefs.get('view_mode', 'segmented')
        is_segmented = (view_mode == 'segmented')

        lines = []
        current_line_words = []

        for w in self.text_canvas.words_data:
            # Skip silence tokens and inaudible markers
            if w.get('type') in ('silence', 'inaudible'):
                continue
            if w.get('is_inaudible'):
                continue
            # Skip hidden start words
            if w.get('is_hidden_start') and not getattr(self, 'show_hidden_start', False):
                continue

            if is_segmented and w.get('is_segment_start') and current_line_words:
                lines.append(' '.join(current_line_words))
                current_line_words = []

            text = w.get('text', '').strip()
            if text:
                current_line_words.append(text)

        if current_line_words:
            lines.append(' '.join(current_line_words))

        if is_segmented:
            return '\n'.join(lines)
        else:
            return ' '.join(lines)

    def _on_export_transcript_txt(self):
        """Export the transcript as a plain .txt file."""
        text = self._build_transcript_plaintext()
        if not text:
            return

        from PySide6.QtWidgets import QFileDialog
        import os

        saves_dir = getattr(self.engine.os_doc, 'saves_dir', os.path.join(self.engine.os_doc.install_dir, "saves"))
        os.makedirs(saves_dir, exist_ok=True)

        # Build default filename from source info
        timeline_name = "Transcript"
        snap = getattr(self, '_transcription_source', None)
        if snap and snap.get('timeline_name'):
            timeline_name = snap['timeline_name']
        safe_name = "".join([c for c in timeline_name if c.isalpha() or c.isdigit() or c in ' -_']).rstrip()
        default_filename = f"BadWords_{safe_name}_transcript.txt"

        path, _ = QFileDialog.getSaveFileName(
            self, self.txt("titlebar_export_txt"),
            os.path.join(saves_dir, default_filename),
            "Text Files (*.txt)"
        )
        if not path:
            return

        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)

        # Brief notification
        self._show_temporary_status(self.txt("msg_transcript_exported"))

    def _on_copy_transcript_clipboard(self):
        """Copy the transcript as plain text to the system clipboard."""
        text = self._build_transcript_plaintext()
        if not text:
            return

        clipboard = QApplication.clipboard()
        clipboard.setText(text)

        # Brief notification
        self._show_temporary_status(self.txt("msg_transcript_copied"))

    def _show_temporary_status(self, msg, duration_ms=5000):
        """Shows a temporary message on lbl_analysis_duration, restoring previous text after timeout."""
        if not hasattr(self, 'lbl_analysis_duration'):
            return
            
        self.lbl_analysis_duration.setText(msg)
        self.lbl_analysis_duration.setVisible(True)
        
        def _restore():
            if not hasattr(self, 'lbl_analysis_duration'): return
            raw_time = getattr(self, '_last_analysis_time_raw', None)
            if raw_time:
                if len(raw_time) > 0 and raw_time[0].isdigit():
                    self.lbl_analysis_duration.setText(self.txt("txt_analyzed_in").replace("{time}", raw_time))
                else:
                    self.lbl_analysis_duration.setText(raw_time)
                self.lbl_analysis_duration.setVisible(True)
            else:
                self.lbl_analysis_duration.setVisible(False)
                
        from PySide6.QtCore import QTimer
        if not hasattr(self, '_status_timer') or self._status_timer is None:
            self._status_timer = QTimer(self)
            self._status_timer.setSingleShot(True)
        else:
            self._status_timer.stop()
            try:
                self._status_timer.timeout.disconnect()
            except Exception:
                pass
        self._status_timer.timeout.connect(_restore)
        self._status_timer.start(duration_ms)

    def _on_import_project(self, override_path=None):
        try:
            from PySide6.QtWidgets import QFileDialog, QDialog
            from PySide6.QtCore import QThread, Signal
            import os, time
            
            path = override_path
            if not path:
                saves_dir = getattr(self.engine.os_doc, 'saves_dir', os.path.join(self.engine.os_doc.install_dir, "saves"))
                os.makedirs(saves_dir, exist_ok=True)
                
                path, _ = QFileDialog.getOpenFileName(
                    self, 
                    self.txt("btn_import_project"), 
                    saves_dir, 
                    "BadWords Save (*.bws);;JSON Files (*.json)"
                )
                
            if not path: return

            self._pre_import_stack_idx = self._stack.currentIndex() if hasattr(self, '_stack') else 0

            # Switch to processing page with indeterminate liquid progress bar (-1)
            import_txt = self.txt("status_importing_project") if hasattr(self, 'txt') else "Loading project..."
            if hasattr(self, 'lbl_processing_status'):
                self.lbl_processing_status.setText(import_txt)
            if hasattr(self, 'lbl_first_run_hint'):
                self.lbl_first_run_hint.hide()
            if hasattr(self, 'btn_cancel_analysis'):
                self.btn_cancel_analysis.hide()
            if hasattr(self, 'bar_processing'):
                self.bar_processing.set_value(-1)
            if hasattr(self, 'go_to_page'):
                self.go_to_page(1)
            from PySide6.QtWidgets import QApplication
            QApplication.processEvents()

            self._import_worker = _ProjectImportWorker(self.engine, path)
            def _on_import_status(s):
                if hasattr(self, 'lbl_processing_status'):
                    self.lbl_processing_status.setText(s)
                self._show_temporary_status(s)
            self._import_worker.status_updated.connect(_on_import_status)

            def _on_import_err(err):
                if hasattr(self, 'bar_processing'):
                    self.bar_processing.set_value(0)
                if hasattr(self, 'go_to_page'):
                    self.go_to_page(getattr(self, '_pre_import_stack_idx', 0))
                self._show_temporary_status(f"Import error: {err}")
                dlg = CustomMsgBox(self, self.txt("lbl_error"), f"{self.txt('msg_load_project_failed')}:\n{err}", self.txt("btn_ok"))
                dlg.exec()
            self._import_worker.finished_error.connect(_on_import_err)
            self._import_worker.finished_success.connect(self._apply_imported_project)
            self._import_worker.start()

        except Exception as e:
            from osdoc import log_error as _le
            _le(f"_on_import_project initialization error: {e}")

    def _retire_background_worker(self, worker) -> None:
        """Cancels a background QThread without blocking the GUI thread on .wait()."""
        if worker is None:
            return
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for sig_name in (
                "ready", "proxy_ready", "proxy_failed", "progress", "status",
                "chunk_ready", "finished_ok", "error", "done", "data_ready",
                "finished_success", "finished_error", "status_updated",
            ):
                sig = getattr(worker, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect()
                    except Exception:
                        pass
        try:
            if hasattr(worker, "cancel"):
                worker.cancel()
            worker.requestInterruption()
        except Exception:
            pass
        try:
            if worker.isRunning():
                pool = getattr(self, "_retiring_workers", None)
                if not isinstance(pool, list):
                    pool = []
                    self._retiring_workers = pool
                pool.append(worker)

                def _cleanup(w=worker):
                    try:
                        p = getattr(self, "_retiring_workers", None)
                        if isinstance(p, list) and w in p:
                            p.remove(w)
                    except Exception:
                        pass
                    try:
                        w.deleteLater()
                    except Exception:
                        pass

                worker.finished.connect(_cleanup)
        except Exception:
            pass

    def _delete_proxy_file_now(self, proxy_path: str):
        """Immediately detaches player (if holding file), unregisters tracking, and deletes proxy_path."""
        if not proxy_path:
            return
        ap = getattr(self, 'audio_preview', None) or getattr(self, 'media_preview_bar', None)
        if ap is not None and hasattr(ap, 'release_media_for_file'):
            ap.release_media_for_file(proxy_path)
        proxies_set = getattr(self, '_session_generated_proxies', None)
        if isinstance(proxies_set, set):
            proxies_set.discard(os.path.abspath(proxy_path))
        os_doc = getattr(getattr(self, 'engine', None), 'os_doc', None)
        if os_doc is not None:
            if hasattr(os_doc, 'unregister_proxy_temp_path'):
                os_doc.unregister_proxy_temp_path(proxy_path)
            elif hasattr(os_doc, 'unregister_active_temp_path'):
                os_doc.unregister_active_temp_path(proxy_path)
        try:
            if os.path.isfile(proxy_path):
                os.remove(proxy_path)
        except Exception:
            pass

    def _reset_session_media_state(
        self,
        clear_clips_info: bool = True,
        clear_bws_extras: bool = True,
        clear_undo: bool = True,
    ):
        """Stops leftover media/proxy workers and clears stale session state across project switches."""
        self._set_resolve_proxy_assemble_lock(False)
        self._proxy_render_cancelled = False
        self._file_proxy_hint_dismissed = False
        self._last_proxy_retry_ctx = None
        for _w_attr in ('_resolve_proxy_worker', '_proxy_worker', '_clips_probe_worker'):
            _w = getattr(self, _w_attr, None)
            if _w is not None:
                self._retire_background_worker(_w)
                setattr(self, _w_attr, None)

        old_proxy = getattr(getattr(self, 'engine', None), 'current_proxy_video_path', None)
        if clear_clips_info and old_proxy:
            proxies_set = getattr(self, '_session_generated_proxies', None) or set()
            if os.path.abspath(old_proxy) in proxies_set:
                self._delete_proxy_file_now(old_proxy)

        if hasattr(self, 'engine') and self.engine is not None:
            self.engine.current_proxy_video_path = None
            self.engine.current_analysis_audio_path = None
            self.engine.last_audio_path = None
            if hasattr(self.engine, 'clear_silence_profile_cache'):
                self.engine.clear_silence_profile_cache()
            if clear_clips_info:
                self.engine.current_clips_info = None

        self._current_clips_layout = []
        if clear_bws_extras:
            self._assembly_recipe = None
            self._media_inventory = None
            self._extracted_drt_path = None
            self._extracted_xml_path = None

        ap = getattr(self, 'audio_preview', None)
        if ap is not None:
            try:
                if getattr(ap, 'player', None) is not None:
                    from PySide6.QtCore import QUrl
                    ap.player.stop()
                    ap.player.setSource(QUrl())
            except Exception:
                pass
            ap.original_audio_path = None
            ap._source_audio_path = None
            ap._source_video_path = None
            ap.clean_ops = None
            ap_wf = getattr(ap, 'waveform_timeline', None)
            if ap_wf is not None and hasattr(ap_wf, 'reset_view_for_new_session'):
                ap_wf.reset_view_for_new_session()

        wf = getattr(self, 'waveform_timeline', None)
        if wf is not None and wf is not getattr(ap, 'waveform_timeline', None) and hasattr(wf, 'reset_view_for_new_session'):
            wf.reset_view_for_new_session()

        if clear_undo and getattr(self, 'undo_manager', None) is not None:
            self.undo_manager.clear()

        if getattr(self, '_is_sbs_active', False):
            self._exit_side_by_side()
        self._sbs_last_script_hash = None

    def _apply_imported_project(self, state: dict, meta: dict):
        try:
            if hasattr(self, 'bar_processing'):
                self.bar_processing.set_value(0)
            if hasattr(self, '_import_worker') and self._import_worker:
                try:
                    self._import_worker.wait(1000)
                except Exception:
                    pass
                self._import_worker = None

            from PySide6.QtWidgets import QDialog
            bws_extras = meta.get("bws_extras")
            missing_media = meta.get("missing_media", [])
            target_name = meta.get("target_name", "")

            # Safe timeline matching (pre-computed in background worker to eliminate UI freezing)
            found_tl = meta.get("found_tl")
            is_exact = meta.get("is_exact", False)
            exists_by_name = meta.get("exists_by_name", False)

            # Fallback check only if not already determined by worker
            if found_tl is None and not exists_by_name and bws_extras and bws_extras.get("timeline_fingerprint") and getattr(self, 'resolve_handler', None) and self.resolve_handler.is_connected():
                try:
                    found_tl, is_exact = self.resolve_handler.find_timeline_by_fingerprint(bws_extras["timeline_fingerprint"], preferred_name=target_name)
                    if not (found_tl and is_exact) and target_name:
                        exists_by_name = self.resolve_handler.timeline_exists(target_name)
                except Exception as _fe:
                    from osdoc import log_error as _le
                    _le(f"fingerprint matching fallback error: {_fe}")

            from_main_window = getattr(self, '_pre_import_stack_idx', 0) != 2

            prev_source = getattr(self, '_transcription_source', None)
            prev_source_type = getattr(self, 'current_source_type', 'resolve')
            prev_recipe = getattr(self, '_assembly_recipe', None)
            prev_inventory = getattr(self, '_media_inventory', None)
            prev_drt = getattr(self, '_extracted_drt_path', None)
            prev_xml = getattr(self, '_extracted_xml_path', None)

            def _restore_prev_on_cancel():
                self._transcription_source = prev_source
                self.current_source_type = prev_source_type
                self._assembly_recipe = prev_recipe
                self._media_inventory = prev_inventory
                self._extracted_drt_path = prev_drt
                self._extracted_xml_path = prev_xml
                self.go_to_page(getattr(self, '_pre_import_stack_idx', 0))
                if hasattr(self, '_panel_left'): self._panel_left.hide()
                if hasattr(self, '_panel_right'): self._panel_right.hide()

            # --- Restore Source Snapshot ---
            imported_snapshot = state.get('transcription_source')
            if not imported_snapshot and 'settings' in state:
                imported_snapshot = (state.get('settings') or {}).get('transcription_source')

            if imported_snapshot:
                self._transcription_source = imported_snapshot
                snap_st = imported_snapshot.get('source_type')
                if snap_st in ('file', 'resolve'):
                    self.current_source_type = snap_st
                elif imported_snapshot.get('source_file') or imported_snapshot.get('source_files'):
                    self.current_source_type = 'file'
                else:
                    self.current_source_type = 'resolve'
                track_names = imported_snapshot.get('track_names', [])
                all_tl_tracks = imported_snapshot.get('all_tracks', True)
                tracks_str = self.txt('txt_all') if (not track_names or all_tl_tracks) else ', '.join(sorted(track_names))
            else:
                self._transcription_source = None
                self.current_source_type = 'resolve'
                tracks_str = self.txt('txt_all')

            # --- BWS EXTRA HANDLING (validate BEFORE wiping active session) ---
            if bws_extras:
                self._assembly_recipe = bws_extras.get("assembly_recipe")
                self._media_inventory = bws_extras.get("media_inventory")
                self._extracted_drt_path = bws_extras.get("drt_path")
                self._extracted_xml_path = bws_extras.get("xml_path")

                # Check media inventory
                if missing_media:
                    files_str = ""
                    for m in missing_media[:5]:
                        files_str += f"- {m.get('basename', 'Unknown')}\n"
                    if len(missing_media) > 5:
                        files_str += f"... [+ {len(missing_media)-5}]\n"

                    msg_text = self.txt("bws_media_missing_desc").replace("{files}", files_str.strip())

                    msg_box = WorkspaceWarningOverlay(
                        self._stack,
                        self.txt("bws_media_missing_title"),
                        msg_text,
                        self.txt("bws_btn_continue"),
                        btn_cancel_text=self.txt("btn_cancel")
                    )
                    res = msg_box.exec()
                    if res != QDialog.Accepted:
                        _restore_prev_on_cancel()
                        return

                # Check timeline fingerprint
                if bws_extras.get("timeline_fingerprint") and getattr(self, 'resolve_handler', None) and self.resolve_handler.is_connected():
                    if found_tl and is_exact:
                        if target_name and target_name != found_tl and self._transcription_source is not None:
                            self._transcription_source["timeline_name"] = found_tl
                            if hasattr(self, '_title_bar'):
                                self._title_bar.set_source_info(found_tl, tracks_str)
                    else:
                        cand_import_path = self._extracted_drt_path or getattr(self, '_extracted_xml_path', None)
                        if exists_by_name:
                            msg_box = WorkspaceWarningOverlay(
                                self._stack,
                                self.txt("bws_timeline_changed_title"),
                                self.txt("bws_timeline_changed_desc").format(tl=target_name),
                                self.txt("bws_btn_continue"),
                                btn_reject_text=self.txt("bws_btn_import_drt") if cand_import_path else None,
                                btn_cancel_text=self.txt("btn_cancel")
                            )
                            res = msg_box.exec()
                            if res == -1:  # Cancel
                                _restore_prev_on_cancel()
                                return
                            if res != QDialog.Accepted and cand_import_path:
                                self._import_bws_timeline_fallback(target_name, tracks_str)
                        else:
                            if cand_import_path:
                                msg_box = WorkspaceWarningOverlay(
                                    self._stack,
                                    self.txt("bws_missing_timeline_title"),
                                    self.txt("bws_missing_timeline_desc").format(tl=target_name),
                                    self.txt("bws_btn_import_drt"),
                                    btn_cancel_text=self.txt("btn_cancel")
                                )
                                res = msg_box.exec()
                                if res == -1:
                                    _restore_prev_on_cancel()
                                    return
                                if res == QDialog.Accepted:
                                    self._import_bws_timeline_fallback(target_name, tracks_str)

            # Committed to loading the imported project: isolate from previous session media/workers/undo
            self._reset_session_media_state(
                clear_clips_info=True,
                clear_bws_extras=not bool(bws_extras),
                clear_undo=True,
            )

            # Decision 3A: Restore project-level auto_cut_colors (legacy .bws without key -> [])
            imported_auto_cut = state.get("auto_cut_colors")
            if not isinstance(imported_auto_cut, list):
                imported_auto_cut = []
            self._apply_project_auto_cut_colors(imported_auto_cut, refresh_preview=False)

            # --- Restore Analysis Time ---
            analysis_time = state.get('analysis_time', "")
            if analysis_time and hasattr(self, 'lbl_analysis_duration'):
                import re
                time_match = re.search(r'\d+:\d+', analysis_time)
                if time_match:
                    raw_time = time_match.group(0)
                else:
                    raw_time = analysis_time
                self._last_analysis_time_raw = raw_time

                if len(raw_time) > 0 and raw_time[0].isdigit():
                    self.lbl_analysis_duration.setText(self.txt("txt_analyzed_in").replace("{time}", raw_time))
                else:
                    self.lbl_analysis_duration.setText(raw_time)
                self.lbl_analysis_duration.setVisible(True)
            elif hasattr(self, 'lbl_analysis_duration'):
                self.lbl_analysis_duration.setVisible(False)

            # Restore imported clips_info / clips_layout (healing damaged duration<=0.0 entries)
            words = state.get('words_data', []) or []
            if words and isinstance(words[0], dict) and hasattr(self, 'engine') and self.engine is not None:
                imp_clips = words[0].get('clips_info')
                snap_src = self._transcription_source or {}
                snap_files = snap_src.get('source_files') or ([snap_src['source_file']] if snap_src.get('source_file') else [])
                needs_heal = (
                    (not imp_clips and getattr(self, 'current_source_type', 'resolve') == 'file' and bool(snap_files))
                    or any(float(c.get("duration") or 0.0) <= 0.0 for c in (imp_clips or []) if isinstance(c, dict))
                )
                if needs_heal and hasattr(self.engine, 'heal_clips_info'):
                    try:
                        imp_prefs = self.engine.load_preferences() if hasattr(self.engine, 'load_preferences') else {}
                        imp_clips = self.engine.heal_clips_info(
                            imp_clips,
                            words_data=words,
                            source_files=snap_files,
                            prefs=imp_prefs,
                        )
                        if imp_clips:
                            words[0]['clips_info'] = imp_clips
                    except Exception:
                        pass
                if imp_clips:
                    import copy
                    self.engine.current_clips_info = copy.deepcopy(imp_clips)
                    if len(imp_clips) > 1:
                        cur_t = 0.0
                        layout = []
                        for c in imp_clips:
                            dur = float(c.get("duration", 0.0))
                            name = c.get("name") or os.path.basename(c.get("path", ""))
                            layout.append({
                                "name": name,
                                "start": cur_t,
                                "end": cur_t + dur,
                                "start_s": cur_t,
                                "end_s": cur_t + dur,
                            })
                            cur_t += dur
                        self._current_clips_layout = layout
                imp_proxy = words[0].get('proxy_video_path')
                if imp_proxy and os.path.isfile(imp_proxy):
                    self.engine.current_proxy_video_path = imp_proxy
                    
            # --- Restore SBS Cache ---
            sbs_cache = state.get('sbs_cache')
            if sbs_cache:
                self._sbs_last_script_hash = sbs_cache.get('hash')
                if hasattr(self, 'text_canvas'):
                    self.text_canvas.sbs_rows = sbs_cache.get('rows', [])
            else:
                self._sbs_last_script_hash = None
                if hasattr(self, 'text_canvas'):
                    self.text_canvas.sbs_rows = []

            # Restore Script
            if hasattr(self, 'text_script') and 'script_content' in state:
                self.text_script.setPlainText(state['script_content'] or '')
                if not sbs_cache and state.get('script_content') and state.get('words_data'):
                    import algorithms as _alg
                    if _alg.has_valid_script_mapping(state['words_data']):
                        self._sbs_last_script_hash = _alg.compute_script_hash(state['script_content'])

            # Load Words Data
            if hasattr(self, 'text_canvas'):
                # INVARIANT (Point 8): Keep leading filler/hallucination tokens visible after .bws import
                # (matching _on_analysis_finished) so word 0 never vanishes from transcript or .txt export.
                self.show_hidden_start = True
                self.text_canvas.load_data(state.get('words_data', []))
                self._show_transcript_view()
                
            # Restore Chapters
            saved_chapters = state.get('chapters', [])
            saved_current_idx = state.get('current_chapter_idx', -1)
            if saved_chapters:
                self._chapters = saved_chapters
                self._current_chapter_idx = saved_current_idx
            else:
                import copy
                self._chapters = [{
                    "name": self.txt("titlebar_original"),
                    "tl_name": self._transcription_source.get("timeline_name", "") if getattr(self, '_transcription_source', None) else "",
                    "words": copy.deepcopy(state.get('words_data', []))
                }]
                self._current_chapter_idx = 0
                
            # Update Dropdown UI
            if self._chapters and hasattr(self, '_title_bar') and hasattr(self._title_bar, 'chapter_dropdown'):
                self._title_bar.chapter_dropdown.options_list = [ch['name'] for ch in self._chapters]
                if 0 <= self._current_chapter_idx < len(self._chapters):
                    self._title_bar.chapter_dropdown.setText(self._chapters[self._current_chapter_idx]['name'])
                self._title_bar.update_dropdown_placement()
                
            if hasattr(self, 'audio_preview'):
                extracted_audio = (bws_extras.get("audio_path") if bws_extras else None)
                if not extracted_audio:
                    words = state.get('words_data', [])
                    if words and words[0].get('meta_audio_path'):
                        extracted_audio = words[0].get('meta_audio_path')

                if self.current_source_type == 'file':
                    imp_snap = getattr(self, '_transcription_source', None) or {}
                    imp_files = [
                        sf for sf in (imp_snap.get("source_files") or [])
                        if sf and os.path.isfile(sf)
                    ]
                    if imp_files and not getattr(self.engine, 'current_proxy_video_path', None):
                        self._maybe_start_background_proxy(imp_files)

                if extracted_audio and os.path.exists(extracted_audio):
                    self.audio_preview.original_audio_path = extracted_audio
                    if hasattr(self.audio_preview, 'waveform_timeline'):
                        self.audio_preview.waveform_timeline.load_from_audio(extracted_audio)
                        if getattr(self, '_current_clips_layout', None):
                            self.audio_preview.waveform_timeline.set_clips_layout(self._current_clips_layout)
                        self.audio_preview.waveform_timeline.set_words_data(state.get('words_data', []))
                    self.audio_preview.check_audio_availability()
                elif not from_main_window:
                    self.audio_preview.check_audio_availability()

            if not (
                hasattr(self, 'audio_preview')
                and hasattr(self.audio_preview, 'waveform_timeline')
                and (bws_extras.get("audio_path") if bws_extras else (state.get('words_data') and state['words_data'][0].get('meta_audio_path')))
            ):
                self._refresh_cut_preview()

            is_file_imp = (self.current_source_type == 'file')
            if hasattr(self, 'btn_assemble') and self.btn_assemble is not None:
                self.btn_assemble.set_export_mode(is_file_imp)
            if hasattr(self, '_update_assembly_file_mode'):
                self._update_assembly_file_mode(is_file_imp)

            # Rebuild title from snapshot using new title bar mode
            if getattr(self, '_transcription_source', None):
                snap = self._transcription_source
                tl_name = snap.get('timeline_name', '')
                track_names = snap.get('track_names', [])
                all_tl_tracks = snap.get('all_tracks', True)
                tracks_str = self.txt('txt_all') if (not track_names or all_tl_tracks) else ', '.join(sorted(track_names))
                if hasattr(self, '_title_bar'):
                    self._title_bar.activate_transcription_mode()
                    self._title_bar.set_source_info(tl_name, tracks_str)

            # --- SWITCH TO EDITOR CONTEXT AND OPEN PANELS IF NEEDED ---
            if from_main_window:
                
                if hasattr(self, 'go_to_page'):
                    self.go_to_page(2)
                
                # Open script panel and main panel
                if hasattr(self, 'btn_nav_script'):
                    if not getattr(self.btn_nav_script, 'is_active', False):
                        self._toggle_activity('script_analysis')
                if hasattr(self, 'btn_nav_main'):
                    if not getattr(self.btn_nav_main, 'is_active', False):
                        self._toggle_activity('main_panel')

        except Exception as e:
            from osdoc import log_error
            import traceback
            log_error(f"Failed to load project: {e}\n{traceback.format_exc()}")
            dlg = CustomMsgBox(self, self.txt("lbl_error"), f"{self.txt('msg_load_project_failed')}:\n{e}", self.txt("btn_ok"))
            dlg.exec()

    def _refresh_canvas_view(self):
        if hasattr(self, 'text_canvas') and getattr(self.text_canvas, 'words_data', None):
            self.text_canvas._calculate_layout()
            self.text_canvas.update()

    def _rebuild_segments_and_refresh_editor(self):
        """Re-indexes word IDs, updates segment bounds, and refreshes canvas, waveform, and autosave."""
        if not hasattr(self, 'text_canvas'):
            return
        words = getattr(self.text_canvas, 'words_data', None) or []
        segments_data = []
        current_seg = []

        for idx, w in enumerate(words):
            if not isinstance(w, dict):
                continue
            w['id'] = idx
            if w.get('is_segment_start') and current_seg:
                segments_data.append(current_seg)
                current_seg = []
            current_seg.append(w)
        if current_seg:
            segments_data.append(current_seg)

        for seg in segments_data:
            if not seg:
                continue
            real_toks = [x for x in seg if x.get('type') != 'silence']
            s0 = float(real_toks[0].get('start', 0.0)) if real_toks else float(seg[0].get('start', 0.0))
            e0 = float(real_toks[-1].get('end', s0)) if real_toks else float(seg[-1].get('end', s0))
            for x in seg:
                x['seg_start'] = s0
                x['seg_end'] = e0

        self.segments_data = segments_data
        ch_idx = getattr(self, '_current_chapter_idx', -1)
        chapters = getattr(self, '_chapters', None) or []
        if 0 <= ch_idx < len(chapters):
            chapters[ch_idx]['words'] = self._get_clean_words_data()

        # INVARIANT (Point 9, Decision 3A): Rebuild live Side-by-Side rows whenever
        # words_data topology changes (Undo/Redo snapshot, inline edit, split, delete, Compare)
        # so SBS view never paints stale detached word dictionaries.
        if getattr(self.text_canvas, 'is_sbs_mode', False):
            import algorithms as _alg
            _cur_script = self.text_script.toPlainText().strip() if hasattr(self, 'text_script') else ""
            if _cur_script:
                self.text_canvas.sbs_rows = _alg.build_side_by_side_alignment(_cur_script, words)

        if hasattr(self.text_canvas, 'recalculate_layout'):
            self.text_canvas.recalculate_layout()
        else:
            self.text_canvas._calculate_layout()
        self.text_canvas.update()

        if hasattr(self, 'waveform_timeline') and self.waveform_timeline:
            self.waveform_timeline.set_words_data(words)
        elif hasattr(self, '_refresh_cut_preview'):
            self._refresh_cut_preview()

        if getattr(self, 'autosave_manager', None) and hasattr(self, '_build_autosave_payload'):
            self.autosave_manager.schedule(self._build_autosave_payload)

    def _calculate_visual_layer(self, word_obj: dict) -> str:
        """
        Non-Destructive Two-Layer Engine.

        BASE LAYER  - what the word 'is' permanently:
            manual_status (if set by user) > hard auto (hallucination/is_bad) >
            algo repeat > normal

        OVERLAY LAYER - a transient algo highlight that floats on top:
            active only when the matching toggle is ON and the user hasn't
            manually painted over it (overlay_suppressed == False).

        Manual painting sets overlay_suppressed=True so the user color shows.
        Toggle reload sets overlay_suppressed=False so the overlay resurfaces
        WITHOUT touching manual_status.
        """
        # --- BASE LAYER ---
        # INVARIANT (Point 8, Decisions 3B & 4A):
        # Base priority: manual_status (including Eraser 'normal') > unsuppressed hallucination/is_bad >
        # unsuppressed auto-filler (when Auto-Fillers ON) > algo_status ('repeat' / 'bad') > 'normal'.
        base = word_obj.get('manual_status')  # None means 'not set by user'
        if base is None:
            auto_filler_on = (
                self.tgl_auto_filler.isChecked()
                if hasattr(self, 'tgl_auto_filler')
                else True
            )
            is_suppressed = bool(word_obj.get('overlay_suppressed', False))
            if (word_obj.get('_is_hallucination') or word_obj.get('is_bad')) and not is_suppressed:
                base = 'bad'
            elif word_obj.get('is_filler') and auto_filler_on and not is_suppressed:
                base = 'bad'
            elif word_obj.get('algo_status') == 'repeat':
                base = 'repeat'
            elif word_obj.get('algo_status') == 'bad':
                base = 'bad'
            else:
                base = 'normal'

        # --- OVERLAY LAYER (toggle-gated, suppressed after manual paint) ---
        # INVARIANT (Point 8, Decision 3B): Toggle reload (Mark inaudible / Show typos ON)
        # clears overlay_suppressed so brown/green resurfaces on top without modifying manual_status.
        overlay = None
        if not word_obj.get('overlay_suppressed', False):
            show_typos = hasattr(self, 'tgl_show_typos') and self.tgl_show_typos.isChecked()
            mark_inaud = hasattr(self, 'tgl_mark_inaudible') and self.tgl_mark_inaudible.isChecked()
            if show_typos and word_obj.get('algo_status') == 'typo':
                overlay = 'typo'
            elif mark_inaud and (word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible'):
                overlay = 'inaudible'

        final = overlay if overlay is not None else base
        word_obj['status'] = final
        word_obj['selected'] = final in ('bad', 'inaudible', 'typo', 'repeat')
        return final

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
    # Timeline / Track combo population & synchronisation
    # ------------------------------------------------------------------

    def _refresh_davinci_connection(self):
        """Attempts to reconnect to DaVinci Resolve asynchronously and update all badges/combos."""
        if getattr(self, '_is_closing', False):
            return
        from PySide6.QtCore import QThread

        if getattr(self, '_refreshing_connection', False):
            return
        if getattr(self, '_ref_worker', None) and self._ref_worker.isRunning():
            return
        self._refreshing_connection = True

        for btn in (getattr(self, 'btn_ref_source_0', None), getattr(self, 'btn_ref_source_1', None)):
            if btn: btn.setEnabled(False)

        class _RefWorker(QThread):
            def __init__(self, engine):
                super().__init__()
                self._engine = engine

            def run(self):
                if self.isInterruptionRequested():
                    return
                try:
                    rh = getattr(self._engine, 'resolve_handler', None)
                    if rh:
                        rh.refresh_context(silent=True)
                except Exception:
                    pass

        self._ref_worker = _RefWorker(self.engine)

        def _on_done():
            self._refreshing_connection = False
            if getattr(self, '_is_closing', False):
                return
            for btn in (getattr(self, 'btn_ref_source_0', None), getattr(self, 'btn_ref_source_1', None)):
                if btn: btn.setEnabled(True)
            self._populate_timeline_track_combos(should_refresh=False)
            if hasattr(self, 'header_source_0') and self.header_source_0:
                self.header_source_0.update_status()
            if hasattr(self, 'header_source_1') and self.header_source_1:
                self.header_source_1.update_status()
            if hasattr(self, 'badge_resolve_0') and self.badge_resolve_0:
                self.badge_resolve_0.update_status()
            if hasattr(self, 'badge_resolve_1') and self.badge_resolve_1:
                self.badge_resolve_1.update_status()
            rh = getattr(self.engine, 'resolve_handler', None)
            if rh and rh.is_connected() and getattr(self, 'current_source_type', 'file') == 'resolve':
                if hasattr(self, 'source_area_0'): self.source_area_0.set_mode("resolve")
                if hasattr(self, 'source_area_1'): self.source_area_1.set_mode("resolve")

        self._ref_worker.finished.connect(_on_done)
        self._ref_worker.start()

    def _populate_timeline_track_combos(self, *_args, should_refresh: bool = None):
        """
        Queries the Resolve API for all timelines in the current project and
        populates both timeline dropdowns (combo_tl_0 / combo_tl_1) asynchronously.
        Guarantees zero UI lag / freezing on Windows.
        """
        if getattr(self, '_is_closing', False):
            return
        skip_startup = bool(getattr(self, '_startup_skip_resolve_refresh', False))
        self._startup_skip_resolve_refresh = False
        if should_refresh is None:
            refresh_resolve = not skip_startup
        else:
            refresh_resolve = bool(should_refresh)
        if getattr(self, 'current_source_type', 'resolve') == 'file':
            return

        from PySide6.QtCore import QThread, Signal

        if getattr(self, '_timeline_worker', None) and self._timeline_worker.isRunning():
            return

        for btn in (getattr(self, 'btn_ref_tl0', None), getattr(self, 'btn_ref_tl1', None)):
            if btn: btn.setEnabled(False)

        class _TimelineWorker(QThread):
            data_ready = Signal(list, str, dict)

            def __init__(self, engine, should_refresh: bool = True):
                super().__init__()
                self._engine = engine
                self._should_refresh = bool(should_refresh)

            def run(self):
                try:
                    if self.isInterruptionRequested():
                        return
                    rh = getattr(self._engine, 'resolve_handler', None)
                    os_doc = getattr(self._engine, 'os_doc', None)
                    if not rh:
                        self.data_ready.emit([], "", {})
                        return

                    if os_doc and hasattr(os_doc, 'get_resolve_installation_info'):
                        if not os_doc.get_resolve_installation_info().get("installed", False):
                            self.data_ready.emit([], "", {})
                            return

                    # Always refresh Resolve context on explicit Refresh (re-scans Bridge mailbox & pings active Bridge)
                    # so starting BadWords Bridge after BadWords connects immediately on Refresh, while avoiding a
                    # redundant second ping milliseconds after InitThread or _RefWorker.
                    refreshed_now = False
                    if self._should_refresh or not getattr(rh, '_initial_connect_done', False):
                        rh.refresh_context(silent=True)
                        refreshed_now = True

                    if self.isInterruptionRequested():
                        return

                    if not rh.is_connected():
                        self.data_ready.emit([], "", {})
                        return

                    if getattr(rh, 'backend', None) == 'bridge' and (refreshed_now or not self._should_refresh):
                        tls = list(getattr(rh, 'bridge_timelines', None) or [])
                        cur_tl = str(getattr(rh, 'bridge_timeline_name', '') or "")
                    else:
                        tls = rh.get_all_timelines() or []
                        cur_tl = rh.get_current_timeline_name() or ""
                    tracks_map = {}
                    if tls and not self.isInterruptionRequested():
                        init_tl = cur_tl if (cur_tl and cur_tl in tls) else tls[0]
                        tracks_map[init_tl] = rh.get_audio_tracks(init_tl) or []

                    if not self.isInterruptionRequested():
                        self.data_ready.emit(tls, cur_tl, tracks_map)
                except Exception:
                    if not self.isInterruptionRequested():
                        self.data_ready.emit([], "", {})

        self._timeline_worker = _TimelineWorker(self.engine, should_refresh=refresh_resolve)

        def _on_timelines_ready(timelines, current_tl_name, tracks_map):
            if getattr(self, '_is_closing', False):
                return
            try:
                no_tl_label = self.txt("msg_no_timelines_detected")

                if not timelines:
                    for combo in (self.combo_tl_0, self.combo_tl_1):
                        combo.options_list = [no_tl_label]
                        combo.setText(no_tl_label)
                    for track_combo in (self.combo_tr_0, self.combo_tr_1):
                        track_combo.options_list = []
                        track_combo.selected_items = set()
                        track_combo.setText(self.txt("msg_no_audio_tracks_detected"))
                    if hasattr(self, 'header_source_0') and self.header_source_0:
                        self.header_source_0.update_status()
                    if hasattr(self, 'header_source_1') and self.header_source_1:
                        self.header_source_1.update_status()
                    if hasattr(self, 'badge_resolve_0') and self.badge_resolve_0:
                        self.badge_resolve_0.update_status()
                    if hasattr(self, 'badge_resolve_1') and self.badge_resolve_1:
                        self.badge_resolve_1.update_status()
                    return

                # Order timelines so that currently active timeline in DaVinci is FIRST
                if current_tl_name and current_tl_name in timelines:
                    ordered_timelines = [current_tl_name] + [t for t in timelines if t != current_tl_name]
                else:
                    ordered_timelines = list(timelines)

                # Populate timeline dropdowns, preserving existing selection if valid
                for combo in (self.combo_tl_0, self.combo_tl_1):
                    current_sel = combo.text() if hasattr(combo, 'text') else ""
                    combo.options_list = list(ordered_timelines)
                    if current_sel and current_sel in ordered_timelines:
                        display = current_sel
                    else:
                        display = ordered_timelines[0]
                    combo.setText(display)

                # Populate track dropdowns for the chosen timeline
                init_tl = self.combo_tl_0.text() if (hasattr(self, 'combo_tl_0') and self.combo_tl_0.text() in ordered_timelines) else ordered_timelines[0]
                init_tracks = tracks_map.get(init_tl)
                if init_tracks is None:
                    rh = getattr(self.engine, 'resolve_handler', None)
                    init_tracks = rh.get_audio_tracks(init_tl) if rh else []
                self._apply_audio_tracks_to_combo(init_tl, init_tracks, self.combo_tr_0)
                self._apply_audio_tracks_to_combo(init_tl, init_tracks, self.combo_tr_1)

                if hasattr(self, 'header_source_0') and self.header_source_0:
                    self.header_source_0.update_status()
                if hasattr(self, 'header_source_1') and self.header_source_1:
                    self.header_source_1.update_status()
                if hasattr(self, 'badge_resolve_0') and self.badge_resolve_0:
                    self.badge_resolve_0.update_status()
                if hasattr(self, 'badge_resolve_1') and self.badge_resolve_1:
                    self.badge_resolve_1.update_status()
                rh = getattr(self.engine, 'resolve_handler', None)
                if rh and rh.is_connected() and getattr(self, 'current_source_type', 'file') == 'resolve':
                    if hasattr(self, 'source_area_0'): self.source_area_0.set_mode("resolve")
                    if hasattr(self, 'source_area_1'): self.source_area_1.set_mode("resolve")

            except Exception as e:
                from osdoc import log_error
                log_error(f"_populate_timeline_track_combos ready error: {e}")

        def _on_worker_finished():
            if getattr(self, '_is_closing', False):
                return
            for btn in (getattr(self, 'btn_ref_tl0', None), getattr(self, 'btn_ref_tl1', None)):
                if btn: btn.setEnabled(True)

        self._timeline_worker.data_ready.connect(_on_timelines_ready)
        self._timeline_worker.finished.connect(_on_worker_finished)
        self._timeline_worker.start()

    def _apply_audio_tracks_to_combo(self, tl_name, tracks, track_combo):
        no_track_label = self.txt("msg_no_audio_tracks_detected")
        if not tracks:
            track_combo.options_list = []
            track_combo.selected_items = set()
            track_combo.setText(no_track_label)
        else:
            track_combo.options_list = list(tracks)
            track_combo.selected_items = set(tracks)
            track_combo.setText(self.txt("txt_all_tracks"))

    def _on_timeline_selected(self, tl_name, track_combo, mirror_tl_combo=None):
        """
        Updates *track_combo* with audio tracks for *tl_name* asynchronously, and optionally
        mirrors the selection to *mirror_tl_combo*.
        """
        if getattr(self, '_is_closing', False):
            return
        try:
            if tl_name == self.txt("msg_no_timelines_detected"):
                return

            rh = self.engine.resolve_handler
            # Check tracks cache first for instant update
            cached_tracks = getattr(rh, '_tracks_cache', {}).get(tl_name)
            other_track_combo = self.combo_tr_1 if track_combo is getattr(self, 'combo_tr_0', None) else getattr(self, 'combo_tr_0', None)

            if cached_tracks:
                self._apply_audio_tracks_to_combo(tl_name, cached_tracks, track_combo)
                if other_track_combo:
                    self._apply_audio_tracks_to_combo(tl_name, cached_tracks, other_track_combo)
            else:
                from PySide6.QtCore import QThread, Signal
                prev_tw = getattr(self, '_track_worker', None)
                if prev_tw is not None:
                    self._retire_background_worker(prev_tw)
                    self._track_worker = None

                class _TrackWorker(QThread):
                    done = Signal(str, list)
                    def __init__(self, handler, name):
                        super().__init__()
                        self.h = handler
                        self.name = name
                    def run(self):
                        if self.isInterruptionRequested():
                            return
                        try:
                            res = self.h.get_audio_tracks(self.name) or []
                            if not self.isInterruptionRequested():
                                self.done.emit(self.name, res)
                        except Exception:
                            if not self.isInterruptionRequested():
                                self.done.emit(self.name, [])

                self._track_worker = _TrackWorker(rh, tl_name)
                def _on_track_done(name, tr):
                    if getattr(self, '_is_closing', False):
                        return
                    self._apply_audio_tracks_to_combo(name, tr, track_combo)
                    if other_track_combo:
                        self._apply_audio_tracks_to_combo(name, tr, other_track_combo)
                self._track_worker.done.connect(_on_track_done)
                self._track_worker.start()

            # Mirror the timeline selection to the other page's dropdown
            if mirror_tl_combo is not None:
                if tl_name in mirror_tl_combo.options_list and mirror_tl_combo.text() != tl_name:
                    try:
                        mirror_tl_combo.valueChanged.disconnect()
                    except Exception:
                        pass
                    mirror_tl_combo.setText(tl_name)
                    if mirror_tl_combo is self.combo_tl_1:
                        mirror_tl_combo.valueChanged.connect(
                            lambda t: self._on_timeline_selected(t, self.combo_tr_1, self.combo_tl_0)
                        )
                    else:
                        mirror_tl_combo.valueChanged.connect(
                            lambda t: self._on_timeline_selected(t, self.combo_tr_0, self.combo_tl_1)
                        )

        except Exception as e:
            from osdoc import log_error
            log_error(f"_on_timeline_selected error: {e}")

    def _track_names_to_indices(self, tl_name, track_names, allow_resolve_rpc: bool = True):
        """Converts track name labels (e.g. {'A1', 'A3', 'Audio 2', 'A2: Voice'}) to 1-based integer indices."""
        if not track_names:
            return []
        try:
            import re
            indices = []
            unresolved = []
            for name in track_names:
                # 1. Direct regex match on track numbers: A1, A2, A3, Audio 2, etc.
                m = re.search(r'(?:A|Audio\s*)(\d+)', str(name), re.IGNORECASE)
                if m:
                    indices.append(int(m.group(1)))
                else:
                    unresolved.append(name)

            if unresolved:
                rh = getattr(self.engine, 'resolve_handler', None)
                a_tracks = []
                if rh is not None:
                    cached = getattr(rh, '_cached_timeline_tracks', None)
                    if isinstance(cached, dict) and tl_name in cached:
                        a_tracks = cached[tl_name][0] or []
                    elif allow_resolve_rpc:
                        a_tracks, _ = rh.get_timeline_tracks(tl_name)
                for name in unresolved:
                    matched = False
                    for idx, tname in a_tracks:
                        if name in (tname, f"A{idx}", f"Audio {idx}"):
                            indices.append(idx)
                            matched = True
                            break
                    if not matched:
                        m_any = re.search(r'\d+', str(name))
                        if m_any:
                            indices.append(int(m_any.group(0)))
            return sorted(list(set(indices)))
        except Exception as e:
            from osdoc import log_error
            log_error(f"_track_names_to_indices error: {e}")
            return []

    def _on_fast_silence(self):
        """Fast Silence Cut: runs FFmpeg pipeline then opens the Editor (Page 2) with silence cuts."""
        # ── Source validation (strictly BEFORE go_to_page(1) so error never traps user on spinner) ──
        is_file_source = getattr(self, 'current_source_type', 'resolve') == 'file'
        source_file_path = None
        source_files = []
        selected_tl_name = ""
        if is_file_source:
            if hasattr(self, 'drop_zone_1'):
                source_files = self.drop_zone_1.get_files()
                source_file_path = self.drop_zone_1.get_file()
            if not source_files:
                if hasattr(self, 'drop_zone_1'):
                    self.drop_zone_1.shake()
                dlg = CustomMsgBox(self, "BadWords", self.txt("msg_file_not_selected"), self.txt("btn_ok"))
                dlg.exec()
                return
            from gui.widgets.file_drop_zone import FileDropZone
            for sf in source_files:
                if not os.path.isfile(sf) or not FileDropZone.is_supported_file(sf):
                    if hasattr(self, 'drop_zone_1'):
                        self.drop_zone_1.shake()
                    dlg = CustomMsgBox(self, "BadWords", self.txt("msg_unsupported_file_format"), self.txt("btn_ok"))
                    dlg.exec()
                    return
        else:
            rh = getattr(self.engine, 'resolve_handler', None)
            if not rh or not rh.is_connected():
                dlg = CustomMsgBox(self, "BadWords", self.txt("msg_resolve_not_connected"), self.txt("btn_ok"))
                dlg.exec()
                return
            selected_tl = getattr(self, 'combo_tl_1', None)
            selected_tl_name = selected_tl.text() if selected_tl else ""
            no_tl = self.txt("msg_no_timelines_detected")
            select_txt = self.txt("txt_select", "Select...")
            valid_tls = getattr(selected_tl, 'options_list', []) if selected_tl else []
            if not selected_tl_name or selected_tl_name in (no_tl, select_txt, "Select...") or (valid_tls and selected_tl_name not in valid_tls):
                dlg = CustomMsgBox(self, "BadWords", self.txt("msg_no_timelines_detected"), self.txt("btn_ok"))
                dlg.exec()
                return

        # ── Read from line edits ──────────────────────────────────────────────
        try:
            thresh_val = float(self.input_fs_thresh.text().replace(',', '.'))
        except (ValueError, AttributeError):
            thresh_val = -42.0  # fallback
            
        try:
            pad_val = float(self.input_fs_pad.text().replace(',', '.'))
        except (ValueError, AttributeError):
            pad_val = 0.05  # fallback

        try:
            min_dur_val = float(self.input_fs_min_dur.text().replace(',', '.'))
            min_dur_val = max(0.05, min_dur_val)  # safety clamp
        except (ValueError, AttributeError):
            min_dur_val = 0.2  # fallback

        # ── Switch to Processing Page and paint IMMEDIATELY (HF-13) ───────────
        self._pre_analysis_panels_state = (
            getattr(self, '_panel_left', None) is not None and self._panel_left.isVisible(),
            getattr(self, '_panel_right', None) is not None and self._panel_right.isVisible()
        )
        if hasattr(self, '_panel_left'): self._panel_left.hide()
        if hasattr(self, '_panel_right'): self._panel_right.hide()
        for btn in self.findChildren(SidebarButton):
            btn.set_active(False)

        self.go_to_page(1)
        if hasattr(self, 'bar_processing'):
            self.bar_processing.set_value(-1)
        if hasattr(self, 'lbl_processing_status'):
            self.lbl_processing_status.setText(self.txt("txt_initializing_fast_silence"))
        if hasattr(self, 'btn_cancel_analysis'):
            self.btn_cancel_analysis.setText(self.txt("btn_cancel", "Cancel"))
            self.btn_cancel_analysis.show()
        self.repaint()

        def _launch_fast_silence_async():
            if getattr(self, '_is_closing', False):
                return
            # Persist updated silence params so post-transcript path uses same values
            _p = self.engine.load_preferences() or {}
            fs_auto_on = (
                bool(self.tgl_fs_auto_thresh.isChecked())
                if hasattr(self, 'tgl_fs_auto_thresh')
                else bool(_p.get('silence_auto_threshold', True))
            )
            _p['silence_auto_threshold'] = fs_auto_on
            _p['silence_threshold_db'] = thresh_val
            _p['silence_min_dur']      = min_dur_val
            self.engine.save_preferences(_p)

            # Clean up previous session media/workers/waveform/undo state like _on_start_analysis
            self._reset_session_media_state(clear_clips_info=True, clear_bws_extras=True, clear_undo=True)

            selected_tracks_combo = getattr(self, 'combo_tr_1', None)
            selected_track_names = list(selected_tracks_combo.selected_items) if selected_tracks_combo else []
            track_indices = [] if is_file_source else self._track_names_to_indices(
                selected_tl_name, selected_track_names, allow_resolve_rpc=False
            )

            curr_tl_name = selected_tl_name
            if not curr_tl_name and not is_file_source:
                rh = getattr(self.engine, 'resolve_handler', None)
                if rh:
                    curr_tl_name = rh.get_current_timeline_name()

            self._transcription_source = {
                "source_type": "file" if is_file_source else "resolve",
                "source_file": source_file_path,
                "source_files": source_files if is_file_source else None,
                "timeline_name": curr_tl_name,
                "track_indices": track_indices,
                "track_names": selected_track_names,
                "assembly_track_config": {'audio_mode': 'all', 'video_mode': 'all'},
            }

            audio_stream_sel = (
                self.drop_zone_1.get_audio_stream_selection()
                if is_file_source and hasattr(self, 'drop_zone_1') and hasattr(self.drop_zone_1, 'get_audio_stream_selection')
                else {}
            )

            settings = {
                'threshold_db':    thresh_val,
                'padding_s':       pad_val,
                'silence_min_dur': min_dur_val,
                'silence_auto_threshold': fs_auto_on,
                'silence_vad_guard': bool(_p.get('silence_vad_guard', True)),
                'timeline_name':   selected_tl_name or None,
                'track_indices':   track_indices or None,
                '_unresolved_track_names': selected_track_names if (not is_file_source and selected_track_names and not track_indices) else None,
                'source_file':     source_file_path,
                'source_files':    source_files if is_file_source else None,
                'audio_stream_selection': audio_stream_sel if is_file_source else None,
            }
            self._fs_settings = settings

            from PySide6.QtCore import QThread as _QThread
            reset_fn = getattr(self.engine, 'reset_analysis_cancel', None)
            if callable(reset_fn):
                reset_fn()
            self._analysis_worker = AnalysisWorker(self.engine, 'run_fast_silence_pipeline', settings)
            self._analysis_worker.progress.connect(self._on_analysis_progress)
            self._analysis_worker.status.connect(self._on_analysis_status)
            self._analysis_worker.finished_ok.connect(self._on_fs_finished)
            self._analysis_worker.error.connect(self._on_analysis_error)
            self._analysis_worker.start(_QThread.Priority.LowPriority)

            self._start_async_clips_layout_and_proxy(
                is_file_source, list(source_files or []), selected_tl_name, list(track_indices or [])
            )

        QTimer.singleShot(0, _launch_fast_silence_async)

    def _on_fs_finished(self, words_data, segments_data):
        """Called when run_fast_silence_pipeline completes."""
        if getattr(self, '_is_closing', False):
            return
        from gui.dialogs.msgbox import CustomMsgBox
        from gui.widgets.buttons import SidebarButton

        if not words_data:
            dlg = CustomMsgBox(self, self.txt("msg_fast_silence"), self.txt("msg_no_silence_segments_detec"), self.txt("btn_ok"))
            dlg.exec()
            self.go_to_page(0)
            if hasattr(self, 'welcome_stack'):
                self.welcome_stack.setCurrentIndex(1)
            return

        # Open editor (Page 2) with silence data, visual waveform ribbon and review notice
        info_text = self.txt("msg_silence_detection_mode_active") if hasattr(self, 'txt') else "[Silence Detection Mode: Review & Adjust Cuts]"
        if words_data and len(words_data) > 0 and words_data[0].get('text') == '[FAST_SILENCE_TRACK]':
            words_data[0]['text'] = info_text

        # Synchronize initial silence cut / mark toggles
        fs_cut = getattr(self, 'tgl_fs_cut', None)
        fs_mark = getattr(self, 'tgl_fs_mark', None)
        if hasattr(self, 'tgl_silence_cut') and fs_cut:
            self.tgl_silence_cut.setChecked(fs_cut.isChecked(), animated=False)
        if hasattr(self, 'tgl_silence_mark') and fs_mark:
            self.tgl_silence_mark.setChecked(fs_mark.isChecked(), animated=False)
        if hasattr(self, '_update_silence_container_state'):
            self._update_silence_container_state(animate=False)

        self._on_analysis_finished(words_data, segments_data)

        # Ensure silence activity panel is active on sidebar
        for widget in self.findChildren(SidebarButton):
            if getattr(widget, 'activity_id', None) == 'silence':
                if not widget.is_active:
                    self._toggle_activity('silence')
                break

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
        """Hides Resolve-only Scissors buttons and reserved Resolve colors in File Mode."""
        if is_file_mode is None:
            src = getattr(self, '_transcription_source', None) or {}
            if src.get('source_type') in ('file', 'resolve'):
                is_file = (src.get('source_type') == 'file')
            else:
                is_file = (getattr(self, 'current_source_type', 'resolve') == 'file')
        else:
            is_file = bool(is_file_mode)

        for btn in getattr(self, '_assembly_scissors_buttons', []):
            if btn is not None:
                try:
                    btn.setVisible(not is_file)
                except RuntimeError:
                    pass

        div_res = getattr(self, '_assembly_reserved_divider', None)
        if div_res is not None:
            try:
                div_res.setVisible(not is_file)
            except RuntimeError:
                pass

        for rw in getattr(self, '_assembly_reserved_rows', []):
            if rw is not None:
                try:
                    rw.setVisible(not is_file)
                except RuntimeError:
                    pass

        any_visible_fav = False
        for entry in (getattr(self, '_favorite_proxies', {}) or {}).values():
            sc_btn = entry.get('scissors_btn')
            if sc_btn is not None:
                try:
                    sc_btn.setVisible(not is_file)
                except RuntimeError:
                    pass
            row_w = entry.get('row_widget')
            vis = not (is_file and entry.get('is_reserved'))
            if row_w is not None:
                try:
                    row_w.setVisible(vis)
                except RuntimeError:
                    pass
            if vis:
                any_visible_fav = True

        if hasattr(self, 'lbl_pinned_favorites') and self.lbl_pinned_favorites is not None:
            try:
                self.lbl_pinned_favorites.setVisible(any_visible_fav)
            except RuntimeError:
                pass

        if hasattr(self, '_p_assembly') and self._p_assembly is not None:
            try:
                self._p_assembly.adjust_spacings()
            except Exception:
                pass


    def _get_active_auto_cut_colors(self) -> list[str]:
        """Returns the active project's auto_cut_colors synchronized with Assembly cut toggles."""
        prefs = self.engine.load_preferences() or {}
        raw = prefs.get('auto_cut_colors', getattr(config, 'DEFAULT_SETTINGS', {}).get('auto_cut_colors', ['Violet']))
        auto_cut = list(raw) if isinstance(raw, list) else []
        if hasattr(self, 'color_cut_buttons') and self.color_cut_buttons:
            for c_name, btn in self.color_cut_buttons.items():
                aliases = self._normalize_color_aliases(c_name)
                if btn.isChecked():
                    if not any(str(c).lower() in aliases for c in auto_cut):
                        auto_cut.append(c_name)
                else:
                    auto_cut = [c for c in auto_cut if str(c).lower() not in aliases]
        return auto_cut

    def _apply_project_auto_cut_colors(self, colors_list: list[str], refresh_preview: bool = True):
        """Sets active project auto_cut_colors across prefs, Assembly toggles, color legend, and timeline preview."""
        norm_list = list(colors_list) if isinstance(colors_list, list) else []
        prefs = self.engine.load_preferences() or {}
        prefs['auto_cut_colors'] = list(norm_list)
        self.engine.save_preferences(prefs)

        if hasattr(self, 'color_cut_buttons') and self.color_cut_buttons:
            for c_name, btn in self.color_cut_buttons.items():
                aliases = self._normalize_color_aliases(c_name)
                should_check = any(str(c).lower() in aliases for c in norm_list)
                if btn.isChecked() != should_check:
                    btn.blockSignals(True)
                    try:
                        btn.setChecked(should_check)
                        if hasattr(btn, '_update_auto_icon') and callable(btn._update_auto_icon):
                            btn._update_auto_icon(should_check, btn)
                    finally:
                        btn.blockSignals(False)

        self._legend_signature = None
        if refresh_preview:
            self._refresh_cut_preview()

    def _save_auto_cut_prefs(self):
        if getattr(self, '_is_live_transcribing', False):
            self._user_modified_auto_cut_during_stream = True
        prefs = self.engine.load_preferences() or {}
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
        self.engine.save_preferences(prefs)
        self._refresh_cut_preview()

    def _save_top_toggles_prefs(self):
        prefs = self.engine.load_preferences() or {}
        if hasattr(self, 'tgl_show_inaudible'): prefs['show_inaudible'] = self.tgl_show_inaudible.isChecked()
        if hasattr(self, 'tgl_show_typos'): prefs['show_typos'] = self.tgl_show_typos.isChecked()
        if hasattr(self, 'tgl_mark_inaudible'): prefs['mark_inaudible'] = self.tgl_mark_inaudible.isChecked()
        self.engine.save_preferences(prefs)
        if hasattr(self, 'audio_preview') and hasattr(self.audio_preview, 'waveform_timeline'):
            canvas = getattr(self, 'text_canvas', None)
            words = canvas.words_data if canvas else []
            self.audio_preview.waveform_timeline.set_words_data(words)

    def _save_silence_toggles_prefs(self):
        prefs = self.engine.load_preferences() or {}
        if hasattr(self, 'tgl_silence_cut'):
            v_cut = self.tgl_silence_cut.isChecked()
            prefs['silence_cut'] = v_cut
            prefs['ui_tgl_silence_cut'] = v_cut
        if hasattr(self, 'tgl_silence_mark'):
            v_mark = self.tgl_silence_mark.isChecked()
            prefs['silence_mark'] = v_mark
            prefs['ui_tgl_silence_mark'] = v_mark
        self.engine.save_preferences(prefs)
        self._refresh_cut_preview()

    def _trigger_silence_recompute(self):
        """Debounced trigger for FFmpeg silence detection when threshold changes."""
        if not hasattr(self, '_silence_debounce_timer'):
            self._silence_debounce_timer = QTimer(self)
            self._silence_debounce_timer.setSingleShot(True)
            self._silence_debounce_timer.timeout.connect(self._run_silence_recompute)
        self._silence_debounce_timer.start(350)

    def _run_silence_recompute(self):
        """Asynchronously runs FFmpeg silence detection on active audio with current threshold and baseline min_dur."""
        canvas = getattr(self, 'text_canvas', None)
        if not canvas or not canvas.words_data:
            return

        active_wav = None
        if canvas.words_data and len(canvas.words_data) > 0:
            active_wav = canvas.words_data[0].get("meta_audio_path")
        if not active_wav or not os.path.isfile(active_wav):
            active_wav = getattr(self.engine, 'current_analysis_audio_path', None) or getattr(self.engine, 'last_audio_path', None)
        if (not active_wav or not os.path.isfile(active_wav)) and hasattr(self, 'audio_preview'):
            active_wav = getattr(self.audio_preview, 'original_audio_path', None)

        if not active_wav or not os.path.isfile(active_wav):
            self._refresh_cut_preview()
            return

        prefs = self.engine.load_preferences() or {}
        thresh_val = float(prefs.get('panel_silence_threshold_db', prefs.get('silence_threshold_db', -42.0)))
        min_dur_val = float(prefs.get('silence_min_dur', 0.2))
        pad_s = float(prefs.get('ui_spin_pad', 0.05))
        auto_thresh = (
            bool(self.tgl_silence_auto_thresh.isChecked())
            if hasattr(self, 'tgl_silence_auto_thresh')
            else bool(prefs.get('silence_auto_threshold', True))
        )
        use_vad = bool(prefs.get('silence_vad_guard', True))

        prev_worker = getattr(self, '_silence_detect_worker', None)
        if prev_worker is not None and prev_worker.isRunning():
            try:
                prev_worker.cancel()
                prev_worker.wait(50)
            except Exception:
                pass

        from PySide6.QtCore import QThread, Signal as _Signal

        class _SilenceDetectWorker(QThread):
            detected = _Signal(list, dict)

            def __init__(self, engine, wav, thresh, min_dur, pad, auto_on, vad_on):
                super().__init__()
                self.engine = engine
                self.wav = wav
                self.thresh = thresh
                self.min_dur = min_dur
                self.pad = pad
                self.auto_on = auto_on
                self.vad_on = vad_on
                self._is_cancelled = False

            def cancel(self):
                self._is_cancelled = True

            def run(self):
                try:
                    if self._is_cancelled:
                        return
                    from engine.silence_detector import postprocess_silence_ranges
                    dur = self.engine._get_audio_duration(self.wav)
                    raw_silences, sil_meta = self.engine.detect_silence_v2(
                        self.wav,
                        threshold_db=self.thresh,
                        min_dur=self.min_dur,
                        auto_threshold=self.auto_on,
                        use_vad_guard=self.vad_on,
                        total_duration_hint=dur,
                        is_cancelled_cb=lambda: self._is_cancelled,
                    )
                    if self._is_cancelled:
                        return
                    padded = postprocess_silence_ranges(
                        raw_silences,
                        duration_s=dur,
                        pad_s=self.pad,
                    )
                    if not self._is_cancelled:
                        self.detected.emit(padded, sil_meta or {})
                except Exception as e:
                    if not self._is_cancelled:
                        from osdoc import log_error
                        log_error(f"_SilenceDetectWorker error: {e}")
                        self.detected.emit([], {})

        def _on_detected(new_silences, sil_meta):
            if canvas and canvas.words_data and isinstance(canvas.words_data[0], dict):
                canvas.words_data[0]['meta_global_silence'] = new_silences
                if isinstance(sil_meta, dict):
                    if sil_meta.get('auto_threshold_db') is not None:
                        canvas.words_data[0]['meta_silence_auto_threshold_db'] = sil_meta.get('auto_threshold_db')
                    if sil_meta.get('noise_floor_db') is not None:
                        canvas.words_data[0]['meta_silence_noise_floor_db'] = sil_meta.get('noise_floor_db')
                    if sil_meta.get('speech_p85_db') is not None:
                        canvas.words_data[0]['meta_silence_speech_p85_db'] = sil_meta.get('speech_p85_db')
                    canvas.words_data[0]['meta_silence_threshold_used_db'] = sil_meta.get('threshold_used_db')
                    canvas.words_data[0]['meta_silence_auto_mode'] = bool(auto_thresh)
                    if auto_thresh and hasattr(self, '_update_silence_auto_thresh_ui'):
                        self._update_silence_auto_thresh_ui(True, computed_db=sil_meta.get('auto_threshold_db'))
            self._refresh_cut_preview()

        worker = _SilenceDetectWorker(self.engine, active_wav, thresh_val, min_dur_val, pad_s, auto_thresh, use_vad)
        worker.detected.connect(_on_detected)
        self._silence_detect_worker = worker
        worker.start()

    def _refresh_cut_preview(self):
        """Recompute the waveform cut preview (and the silence readout) from current prefs."""
        if hasattr(self, 'audio_preview') and hasattr(self.audio_preview, 'waveform_timeline'):
            canvas = getattr(self, 'text_canvas', None)
            words = canvas.words_data if canvas else []
            self.audio_preview.waveform_timeline.set_words_data(words)

    def _update_silence_stats(self, surviving_ops, cut_ops, total_dur):
        """Show how many pauses the current silence settings cut or mark, and how much time."""
        lbl = getattr(self, 'lbl_silence_stats', None)
        if lbl is None:
            return
        cut = self.tgl_silence_cut.isChecked() if hasattr(self, 'tgl_silence_cut') else False
        mark = self.tgl_silence_mark.isChecked() if hasattr(self, 'tgl_silence_mark') else False
        if cut:
            spans = [(op['start_s'], op['end_s']) for op in cut_ops if op.get('cut_type') == 'silence_cut']
            key = "lbl_silence_stats_cut"
        elif mark:
            spans = [(op['start_s'], op['end_s']) for op in surviving_ops if op.get('type') == 'silence_mark']
            key = "lbl_silence_stats_mark"
        else:
            return
        secs = sum(max(0.0, e - s) for s, e in spans)
        pct = int(round(100.0 * secs / total_dur)) if total_dur > 0 else 0
        lbl.setText(self.txt(key).format(
            count=len(spans), removed=f"{int(secs // 60)}:{int(secs % 60):02d}", pct=pct))
        lbl.update()

    # ── Colour legend ───────────────────────────────────────────────────────
    _LEGEND_OP_KEYS = {"bad": "Violet", "repeat": "Navy", "typo": "Olive",
                       "inaudible": "Chocolate", "silence_mark": "Tan"}
    _LEGEND_CUT_KEYS = {"red_cut": "Violet", "blue_cut": "Navy", "green_cut": "Olive",
                        "inaudible_cut": "Chocolate", "silence_cut": "Tan"}
    _LEGEND_MEANINGS = {"Violet": "legend_meaning_bad", "Navy": "legend_meaning_repeat",
                        "Olive": "legend_meaning_typo", "Tan": "legend_meaning_silence",
                        "Chocolate": "legend_meaning_inaudible"}

    def _legend_key(self, type_name, is_cut):
        """Map an op type (kept) or cut_type (removed) to its Resolve colour name."""
        t = str(type_name or "")
        table = self._LEGEND_CUT_KEYS if is_cut else self._LEGEND_OP_KEYS
        if t in table:
            return table[t]
        if is_cut and t.endswith("_cut"):
            t = t[:-4]
        if t.startswith("custom_"):
            c = t.split("_", 1)[1].lower()
            for name in config.RESOLVE_COLORS_HEX:
                if name.lower() == c:
                    return name
        return None

    def _normalize_color_aliases(self, name: str) -> set:
        s = str(name or '').lower().strip()
        if s in ("violet", "red", "bad"):
            return {"violet", "red", "bad"}
        if s in ("navy", "blue", "repeat"):
            return {"navy", "blue", "repeat"}
        if s in ("olive", "green", "typo"):
            return {"olive", "green", "typo"}
        if s in ("chocolate", "inaudible", "brown"):
            return {"chocolate", "inaudible", "brown"}
        if s in ("tan", "silence_mark", "silence"):
            return {"tan", "silence_mark", "silence"}
        if s.startswith("custom_"):
            c = s.split("_", 1)[1].lower()
            return {s, c}
        return {s}

    def is_color_cut(self, status: str) -> bool:
        if not status or status == 'normal':
            return False
        prefs = self.engine.load_preferences() or {}
        raw_auto_cut = prefs.get('auto_cut_colors', [])
        auto_cut_colors = [c.lower() for c in raw_auto_cut] if isinstance(raw_auto_cut, list) else []
        auto_cut_set = set()
        for c in auto_cut_colors:
            auto_cut_set.update(self._normalize_color_aliases(c))
        aliases = self._normalize_color_aliases(status)
        return bool(aliases & auto_cut_set and 'normal' not in aliases and 'silence' not in aliases)

    def _update_text_cut_preview(self, surviving_ops=None, cut_ops=None):
        """Show in the text view what the next Assemble removes: words in cut categories
        (bad, repeat, typo, inaudible, custom colors) are struck through and dimmed.
        Silence cuts (pauses) NEVER strike through spoken words, and words whose colors
        are NOT selected for cutting are NEVER struck through or dimmed!"""
        canvas = getattr(self, 'text_canvas', None)
        if canvas is None or not hasattr(canvas, 'set_cut_preview'):
            return

        prefs = self.engine.load_preferences() or {}
        raw_auto_cut = prefs.get('auto_cut_colors', [])
        auto_cut_colors = [c.lower() for c in raw_auto_cut] if isinstance(raw_auto_cut, list) else []

        auto_cut_set = set()
        for c in auto_cut_colors:
            auto_cut_set.update(self._normalize_color_aliases(c))

        mark_inaudible = hasattr(self, 'tgl_mark_inaudible') and self.tgl_mark_inaudible.isChecked() if hasattr(self, 'tgl_mark_inaudible') else False
        show_typos = hasattr(self, 'tgl_show_typos') and self.tgl_show_typos.isChecked() if hasattr(self, 'tgl_show_typos') else True

        preview = {}
        for w in canvas.words_data or []:
            if w.get('type') == 'silence' or 'id' not in w:
                continue

            if w.get('is_assembled_cut'):
                preview[w['id']] = 'cut'
                continue

            # Determine effective status
            is_inaudible_token = bool(w.get('is_inaudible') or w.get('type') == 'inaudible' or w.get('text') == '(...)')
            status = w.get('status')
            if not status:
                status = 'inaudible' if is_inaudible_token else 'normal'
            elif status == 'inaudible' and not mark_inaudible and (w.get('manual_status') != 'inaudible' or w.get('is_auto', False)):
                if ('chocolate' in auto_cut_set or 'inaudible' in auto_cut_set or 'brown' in auto_cut_set):
                    status = 'inaudible'
                else:
                    status = 'normal'
            elif status == 'typo' and not show_typos and (w.get('manual_status') != 'typo' or w.get('is_auto', False)):
                status = 'normal'

            aliases = self._normalize_color_aliases(status)

            if is_inaudible_token and ('chocolate' in auto_cut_set or 'inaudible' in auto_cut_set or 'brown' in auto_cut_set):
                preview[w['id']] = 'cut'
                continue

            if aliases & auto_cut_set and 'normal' not in aliases and 'silence' not in aliases:
                preview[w['id']] = 'cut'
                continue

        # Propagate cut status to all tokens in any consecutive inaudible run (ensures visible first (...) is struck through)
        inaud_run = []
        for w in canvas.words_data or []:
            if w.get('is_inaudible') or w.get('type') == 'inaudible' or w.get('text') == '(...)':
                inaud_run.append(w)
            else:
                if inaud_run:
                    if any(preview.get(m['id']) == 'cut' for m in inaud_run) or ('chocolate' in auto_cut_set or 'inaudible' in auto_cut_set or 'brown' in auto_cut_set):
                        for m in inaud_run:
                            preview[m['id']] = 'cut'
                    inaud_run = []
        if inaud_run:
            if any(preview.get(m['id']) == 'cut' for m in inaud_run) or ('chocolate' in auto_cut_set or 'inaudible' in auto_cut_set or 'brown' in auto_cut_set):
                for m in inaud_run:
                    preview[m['id']] = 'cut'

        canvas.set_cut_preview(preview)

    def _update_color_legend(self, surviving_ops, cut_ops):
        """Summarise which colours the next Assemble keeps (as coloured clips) or leaves out.
        Fed by the waveform preview, which runs the same cut calculation as Assemble."""
        if not hasattr(self, 'legend_layout'):
            return
        stats = {}
        for ops, is_cut, field in ((surviving_ops, False, 'type'), (cut_ops, True, 'cut_type')):
            for op in ops:
                key = self._legend_key(op.get(field), is_cut)
                if not key:
                    continue
                st = stats.setdefault(key, [0, 0.0, 0, 0.0])
                i = 2 if is_cut else 0
                st[i] += 1
                st[i + 1] += max(0.0, float(op.get('end_s', 0.0)) - float(op.get('start_s', 0.0)))
        sig = tuple(sorted((k, v[0], round(v[1], 1), v[2], round(v[3], 1)) for k, v in stats.items()))
        if sig == getattr(self, '_legend_signature', None):
            return
        self._legend_signature = sig
        # Deferred: this can run inside a toggle handler of a row we are about to rebuild
        QTimer.singleShot(0, lambda s=stats: self._render_color_legend(s))

    def _render_color_legend(self, stats):
        import html
        lay = getattr(self, 'legend_layout', None)
        if lay is None:
            return
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        matching_keys = [k for k in config.RESOLVE_COLORS_HEX if k in stats]
        has_items = bool(matching_keys)
        self._legend_has_items = has_items

        show_headers = getattr(self, 'prefs', {}).get('show_panel_headers', True)
        if hasattr(self, 'header_legend') and self.header_legend:
            self.header_legend.setVisible(show_headers)
        if hasattr(self, 'lbl_legend_title') and self.lbl_legend_title:
            self.lbl_legend_title.setVisible(show_headers)
        if hasattr(self, 'lbl_legend_hint') and self.lbl_legend_hint:
            self.lbl_legend_hint.setVisible(has_items and show_headers)
        if hasattr(self, 'div_legend') and self.div_legend:
            self.div_legend.setVisible(has_items and show_headers)

        if not has_items:
            empty = QLabel(self.txt("legend_empty"))
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: #808080; font-size: {config.FS_PX(9)}px;")
            lay.addWidget(empty)
            return

        markers = {}
        for cm in (self.engine.load_preferences() or {}).get('custom_markers', []) or []:
            if cm.get('name') and cm.get('color'):
                markers.setdefault(cm['color'].lower(), []).append(cm['name'])
        cut_buttons = getattr(self, 'color_cut_buttons', {})

        def _dur(s):
            return f"{int(s // 60)}:{int(s % 60):02d}"

        # Ensure silence color (Tan) is ALWAYS rendered at the very bottom
        keys_to_render = [k for k in config.RESOLVE_COLORS_HEX if k in stats and k != "Tan"]
        if "Tan" in stats:
            keys_to_render.append("Tan")

        for key in keys_to_render:
            hex_col = config.RESOLVE_COLORS_HEX[key]
            kept_n, kept_s, cut_n, cut_s = stats[key]
            name = self.txt(f"resolve_color_{key.lower()}")
            if key in self._LEGEND_MEANINGS:
                meaning = self.txt(self._LEGEND_MEANINGS[key])
            else:
                meaning = ", ".join(markers.get(key.lower(), [])) or self.txt("legend_meaning_custom")
            parts = []
            if kept_n:
                parts.append(self.txt("legend_kept").format(count=kept_n, dur=_dur(kept_s)))
            if cut_n:
                parts.append(self.txt("legend_removed").format(count=cut_n, dur=_dur(cut_s)))
            if name.lower() != key.lower():
                parts.append(self.txt("legend_resolve_name").format(color=key))

            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(config.S(8))
            swatch = QLabel()
            swatch.setFixedSize(config.S(12), config.S(12))
            swatch.setStyleSheet(f"background: {hex_col}; border-radius: {config.S(2)}px;")
            h.addWidget(swatch, 0, Qt.AlignTop)
            text = QLabel(f"<b>{html.escape(name)}</b> · {html.escape(meaning)}"
                          f"<br><span style='color:#808080'>{html.escape(' · '.join(parts))}</span>")
            text.setWordWrap(True)
            h.addWidget(text, 1)

            if key == "Tan":
                lbl_managed = QLabel(self.txt("legend_silence_managed", "(managed in Silence panel)"))
                lbl_managed.setStyleSheet(f"color: #777777; font-size: {config.FS_PX(8.5)}px; font-style: italic;")
                lbl_managed.setToolTip(self.txt("tt_legend_silence_managed", "Silence cutting is configured in the Silence panel."))
                h.addWidget(lbl_managed, 0, Qt.AlignTop)
            else:
                prefs = self.engine.load_preferences() or {}
                default_cut = getattr(config, 'DEFAULT_SETTINGS', {}).get('auto_cut_colors', ['Violet'])
                raw_auto = prefs.get('auto_cut_colors', default_cut)
                auto_cut_list = [str(c).lower() for c in raw_auto] if isinstance(raw_auto, list) else []
                is_checked = (key.lower() in auto_cut_list)
                if key in cut_buttons:
                    is_checked = cut_buttons[key].isChecked()
                elif key == "Violet" and ("red" in auto_cut_list or "bad" in auto_cut_list): is_checked = True
                elif key == "Navy" and ("blue" in auto_cut_list or "repeat" in auto_cut_list): is_checked = True
                elif key == "Olive" and ("green" in auto_cut_list or "typo" in auto_cut_list): is_checked = True
                elif key == "Chocolate" and ("brown" in auto_cut_list or "inaudible" in auto_cut_list): is_checked = True

                cb = QCheckBox(self.txt("legend_remove"))
                cb.setChecked(is_checked)
                cb.setToolTip(self.txt("tt_legend_remove"))
                cb.toggled.connect(lambda c, k=key: self._on_legend_remove_toggled(k, c))
                h.addWidget(cb, 0, Qt.AlignTop)
            lay.addWidget(row)

    def _on_legend_remove_toggled(self, key, checked):
        """Legend checkbox = the colour's auto-cut (A) button."""
        prefs = self.engine.load_preferences() or {}
        raw_auto_cut = list(prefs.get('auto_cut_colors', []))

        # Normalize key and aliases
        aliases = self._normalize_color_aliases(key)

        if checked:
            if not any(c.lower() in aliases for c in raw_auto_cut):
                raw_auto_cut.append(key)
        else:
            raw_auto_cut = [c for c in raw_auto_cut if c.lower() not in aliases]

        prefs['auto_cut_colors'] = raw_auto_cut
        self.engine.save_preferences(prefs)

        btn = getattr(self, 'color_cut_buttons', {}).get(key)
        if btn is not None and btn.isChecked() != checked:
            btn.setChecked(checked)

        self._refresh_cut_preview()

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
        from PySide6.QtCore import QTimer
        QTimer.singleShot(150, lambda: self._assembly_thread.start())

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
                
        chapter_name = f"Edit {len(self._chapters)}"
        new_chapter = {
            "name": chapter_name,
            "tl_name": new_tl_name or "",
            "words": new_words
        }
        self._chapters.append(new_chapter)
        self._current_chapter_idx = len(self._chapters) - 1
        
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

    def _on_more_accurate_toggled(self, checked: bool):
        self.engine.save_preferences({"ai_more_accurate": checked})
        if not hasattr(self, 'script_container'):
            return

        if checked:
            self._sync_script_edit_height(animated=False)
            self.script_container.setVisible(True)

        has_btn = hasattr(self, 'btn_import_wrapper')
        if has_btn:
            self.btn_import_wrapper.setMaximumWidth(16777215)
            btn_full_w = self.btn_import_wrapper.sizeHint().width()
            start_btn_w = self.btn_import_wrapper.width() if self.btn_import_wrapper.isVisible() else 0
            end_btn_w = btn_full_w if checked else 0
            if checked:
                self.btn_import_wrapper.setMaximumWidth(start_btn_w)
                self.btn_import_wrapper.setVisible(True)

        if getattr(self, '_script_anim', None) and self._script_anim.state() == QVariantAnimation.Running:
            self._script_anim.stop()

        self._script_anim = QVariantAnimation(self)
        self._script_anim.setDuration(440)
        self._script_anim.setStartValue(0.0)
        self._script_anim.setEndValue(1.0)
        self._script_anim.setEasingCurve(QEasingCurve.InOutCubic)
        
        start_w = self.script_container.width()
        pad = config.S(10)
        end_w = (config.S(16) + config.S(325) + pad) if checked else 0
        w_settings = config.S(325) + 2 * pad
        
        def _on_step(v):
            cur_script_w = int(start_w + (end_w - start_w) * v)
            self.script_container.setFixedWidth(cur_script_w)
            if hasattr(self, 'slider_widget'):
                self.slider_widget.setFixedWidth(w_settings + cur_script_w)
            if has_btn:
                self.btn_import_wrapper.setMaximumWidth(int(start_btn_w + (end_btn_w - start_btn_w) * v))
                
        def _on_finish():
            self.script_container.setFixedWidth(end_w)
            if hasattr(self, 'slider_widget'):
                self.slider_widget.setFixedWidth(w_settings + end_w)
            if checked:
                self._sync_script_edit_height(animated=False)
            else:
                self.script_container.setVisible(False)
            if has_btn:
                if not checked:
                    self.btn_import_wrapper.setVisible(False)
                self.btn_import_wrapper.setMaximumWidth(16777215)
                
        self._script_anim.valueChanged.connect(_on_step)
        self._script_anim.finished.connect(_on_finish)
        self._script_anim.start()

    def _on_start_analysis(self):
        # ── Language validation ─────────────────────────────────────────────────
        raw_lang_txt = self._combo_lang.text() if hasattr(self, '_combo_lang') else ''
        _lang_is_valid = raw_lang_txt.strip() and raw_lang_txt in set(config.SUPPORTED_LANGUAGES.values())

        if not _lang_is_valid:
            # Flash red border on the language dropdown
            if hasattr(self, '_combo_lang'):
                _err_ss = (
                    f"QPushButton {{"
                    f" background-color: #1e1e1e;"
                    f" color: #d4d4d4;"
                    f" text-align: left;"
                    f" padding: 0px {config.S(8)}px;"
                    f" border: 1px solid #ed4245;"
                    f" border-radius: {config.S(3)}px;"
                    f" min-height: {config.S(20)}px;"
                    f" max-height: {config.S(30)}px;"
                    f" height: {config.S(30)}px;"
                    f" font-family: '{config.UI_FONT_NAME}', sans-serif;"
                    f" font-size: {config.FS_PX(9.5)}px;"
                    f"}}"
                    f"QPushButton:hover {{ border-color: #ed4245; }}"
                )
                self._combo_lang.setStyleSheet(_err_ss)
                
                # Add a little shake animation
                from PySide6.QtCore import QPropertyAnimation as _QPA, QPoint as _QP
                if not hasattr(self._combo_lang, '_orig_pos') or self._combo_lang._orig_pos is None:
                    self._combo_lang._orig_pos = self._combo_lang.pos()
                pos = self._combo_lang._orig_pos
                delta = config.S(6)
                anim = _QPA(self._combo_lang, b"pos", self)
                anim.setDuration(300)
                anim.setKeyValueAt(0, pos)
                anim.setKeyValueAt(0.2, pos + _QP(delta, 0))
                anim.setKeyValueAt(0.4, pos - _QP(delta, 0))
                anim.setKeyValueAt(0.6, pos + _QP(delta, 0))
                anim.setKeyValueAt(0.8, pos - _QP(delta, 0))
                anim.setKeyValueAt(1, pos)
                def _on_lang_shake_done():
                    if hasattr(self._combo_lang, '_orig_pos') and self._combo_lang._orig_pos is not None:
                        self._combo_lang.move(self._combo_lang._orig_pos)
                        self._combo_lang._orig_pos = None
                anim.finished.connect(_on_lang_shake_done)
                anim.start()
                self._lang_shake_anim = anim # keep ref
                
                from PySide6.QtCore import QTimer as _QT
                _QT.singleShot(1250, lambda: self._combo_lang._update_text_alignment(self._combo_lang.text()))
            return  # Do NOT start analysis

        # ── Script / Scenario validation ────────────────────────────────────────
        _script_is_required = hasattr(self, 'tgl_more_accurate') and self.tgl_more_accurate.isChecked()
        _script_text = self.welcome_script_edit.toPlainText().strip() if hasattr(self, 'welcome_script_edit') else ''
        if _script_is_required and not _script_text:
            if hasattr(self, 'welcome_script_edit'):
                _orig_script_ss = f'''
                    QTextEdit {{
                        background-color: #1e1e1e; color: #d4d4d4; 
                        border: 1px solid #3a3a3a; border-radius: {config.S(3)}px; 
                        padding: {config.S(4)}px; outline: none; font-family: {config.UI_FONT_NAME};
                    }}
                    QTextEdit:focus {{ border: 1px solid #1a7a3e; }}
                '''
                _err_script_ss = f'''
                    QTextEdit {{
                        background-color: #1e1e1e; color: #d4d4d4; 
                        border: 1px solid #ed4245; border-radius: {config.S(3)}px; 
                        padding: {config.S(4)}px; outline: none; font-family: {config.UI_FONT_NAME};
                    }}
                    QTextEdit:focus {{ border: 1px solid #ed4245; }}
                '''
                self.welcome_script_edit.setStyleSheet(_err_script_ss)
                
                target_widget = self.script_content_widget if hasattr(self, 'script_content_widget') else self.welcome_script_edit
                parent_widget = self.script_container if hasattr(self, 'script_container') else self
                
                from PySide6.QtCore import QPropertyAnimation as _QPA, QPoint as _QP
                if not hasattr(target_widget, '_orig_pos') or target_widget._orig_pos is None:
                    target_widget._orig_pos = target_widget.pos()
                pos = target_widget._orig_pos
                delta = config.S(6)
                anim = _QPA(target_widget, b"pos", parent_widget)
                anim.setDuration(300)
                anim.setKeyValueAt(0, pos)
                anim.setKeyValueAt(0.2, pos + _QP(delta, 0))
                anim.setKeyValueAt(0.4, pos - _QP(delta, 0))
                anim.setKeyValueAt(0.6, pos + _QP(delta, 0))
                anim.setKeyValueAt(0.8, pos - _QP(delta, 0))
                anim.setKeyValueAt(1, pos)
                def _on_script_shake_done():
                    if hasattr(target_widget, '_orig_pos') and target_widget._orig_pos is not None:
                        target_widget.move(target_widget._orig_pos)
                        target_widget._orig_pos = None
                anim.finished.connect(_on_script_shake_done)
                anim.start()
                self._script_shake_anim = anim # keep ref
                
                from PySide6.QtCore import QTimer as _QT
                _QT.singleShot(1250, lambda: self.welcome_script_edit.setStyleSheet(_orig_script_ss))
            return  # Do NOT start analysis

        # ── Source validation ─────────────────────────────────────────────────
        is_file_source = getattr(self, 'current_source_type', 'resolve') == 'file'
        source_file_path = None
        source_files = []
        if is_file_source:
            if hasattr(self, 'drop_zone_0'):
                source_files = self.drop_zone_0.get_files()
                source_file_path = self.drop_zone_0.get_file()
            if not source_files:
                if hasattr(self, 'drop_zone_0'):
                    self.drop_zone_0.shake()
                dlg = CustomMsgBox(self, "BadWords", self.txt("msg_file_not_selected"), self.txt("btn_ok"))
                dlg.exec()
                return
            from gui.widgets.file_drop_zone import FileDropZone
            for sf in source_files:
                if not os.path.isfile(sf) or not FileDropZone.is_supported_file(sf):
                    if hasattr(self, 'drop_zone_0'):
                        self.drop_zone_0.shake()
                    dlg = CustomMsgBox(self, "BadWords", self.txt("msg_unsupported_file_format"), self.txt("btn_ok"))
                    dlg.exec()
                    return
        else:
            rh = getattr(self.engine, 'resolve_handler', None)
            if not rh or not rh.is_connected():
                dlg = CustomMsgBox(self, "BadWords", self.txt("msg_resolve_not_connected"), self.txt("btn_ok"))
                dlg.exec()
                return
            selected_tl = getattr(self, 'combo_tl_0', None)
            selected_tl_name = selected_tl.text() if selected_tl else ""
            no_tl = self.txt("msg_no_timelines_detected")
            select_txt = self.txt("txt_select", "Select...")
            valid_tls = getattr(selected_tl, 'options_list', []) if selected_tl else []
            if not selected_tl_name or selected_tl_name in (no_tl, select_txt, "Select...") or (valid_tls and selected_tl_name not in valid_tls):
                dlg = CustomMsgBox(self, "BadWords", self.txt("msg_no_timelines_detected"), self.txt("btn_ok"))
                dlg.exec()
                return

        # 1. Hide side panels (saving pre-analysis state) and paint Page 1 IMMEDIATELY (HF-13)
        self._pre_analysis_panels_state = (
            getattr(self, '_panel_left', None) is not None and self._panel_left.isVisible(),
            getattr(self, '_panel_right', None) is not None and self._panel_right.isVisible()
        )
        if hasattr(self, '_panel_left'): self._panel_left.hide()
        if hasattr(self, '_panel_right'): self._panel_right.hide()
        
        # Un-toggle the sidebar buttons so they don't look active
        for btn in self.findChildren(SidebarButton):
            btn.set_active(False)

        # 2. Switch stack to index 1 (Processing page with full-screen progress bar and hints)
        self.go_to_page(1)
        
        # Reset progress bar UI immediately before ANY heavy work
        if hasattr(self, 'bar_processing'):
            self.bar_processing.set_value(-1)
        if hasattr(self, 'lbl_processing_status'):
            self.lbl_processing_status.setText(self.txt("status_whisper_init", "Initializing transcription..."))
        if hasattr(self, 'btn_cancel_analysis'):
            self.btn_cancel_analysis.setText(self.txt("btn_cancel", "Cancel"))
            self.btn_cancel_analysis.show()

        # ── First-run hint: fast filesystem-only check (ZERO subprocess / CUDA probe on GUI thread!) ──
        _prefs_hint = self.engine.load_preferences() or {}
        raw_model_for_check = str(_prefs_hint.get('model') or 'large-v3')
        model_key = raw_model_for_check.split()[0].lower()
        if "turbo" in raw_model_for_check.lower():
            model_key = 'large-v3-turbo'
        elif model_key == 'large':
            model_key = 'large-v3'

        _candidate_folders = {
            self.engine.model_cache_folder(model_key, False, backend="cuda_fw"),
            self.engine.model_cache_folder(model_key, False, backend="wcpp_cpu"),
            self.engine.model_cache_folder(model_key, True, backend="mlx"),
        }
        _is_first_model_run = not any(
            os.path.exists(os.path.join(self.engine.models_dir, fld, ".badwords_initialized"))
            for fld in _candidate_folders
            if fld
        )

        # Stop any existing hint timer / animations
        if hasattr(self, '_hint_timer') and self._hint_timer is not None:
            self._hint_timer.stop()
            self._hint_timer = None
        for _aref in ('_hint_anim_out', '_hint_anim_in'):
            _a = getattr(self, _aref, None)
            if _a is not None:
                try: _a.stop()
                except Exception: pass
            setattr(self, _aref, None)

        if hasattr(self, 'lbl_first_run_hint'):
            import random as _random
            if _is_first_model_run:
                _hint_keys = [
                    'first_run_hint_1', 'first_run_hint_2', 'first_run_hint_3',
                    'first_run_hint_4', 'first_run_hint_5', 'first_run_hint_6',
                    'first_run_hint_7', 'first_run_hint_8', 'first_run_hint_9',
                    'first_run_hint_10',
                ]
            else:
                _hint_keys = [
                    'analysis_hint_1', 'analysis_hint_2', 'analysis_hint_3',
                    'analysis_hint_4', 'analysis_hint_5', 'analysis_hint_6',
                    'analysis_hint_7', 'analysis_hint_8', 'analysis_hint_9',
                    'analysis_hint_10',
                ]

            _shuffled = _hint_keys[:]
            _random.shuffle(_shuffled)
            self._hint_cycle_idx = 0
            self._hint_cycle_keys = _shuffled

            def _fade_to_next_hint():
                if not hasattr(self, 'lbl_first_run_hint'): return
                if not hasattr(self, '_hint_opacity'): return

                def _do_swap():
                    try:
                        key = self._hint_cycle_keys[
                            self._hint_cycle_idx % len(self._hint_cycle_keys)
                        ]
                        self.lbl_first_run_hint.setText(self.txt(key))
                        self._hint_cycle_idx += 1
                    except Exception: pass
                    # Fade in
                    anim_in = QPropertyAnimation(self._hint_opacity, b"opacity")
                    anim_in.setDuration(600)
                    anim_in.setStartValue(0.0)
                    anim_in.setEndValue(1.0)
                    anim_in.setEasingCurve(QEasingCurve.OutQuad)
                    anim_in.start()
                    self._hint_anim_in = anim_in

                anim_out = QPropertyAnimation(self._hint_opacity, b"opacity")
                anim_out.setDuration(500)
                anim_out.setStartValue(1.0)
                anim_out.setEndValue(0.0)
                anim_out.setEasingCurve(QEasingCurve.InQuad)
                anim_out.finished.connect(_do_swap)
                anim_out.start()
                self._hint_anim_out = anim_out

            # Show first hint immediately
            first_key = _shuffled[0]
            self.lbl_first_run_hint.setText(self.txt(first_key))
            self._hint_cycle_idx = 1
            self.lbl_first_run_hint.show()
            anim_first_in = QPropertyAnimation(self._hint_opacity, b"opacity")
            anim_first_in.setDuration(700)
            anim_first_in.setStartValue(0.0)
            anim_first_in.setEndValue(1.0)
            anim_first_in.setEasingCurve(QEasingCurve.OutQuad)
            anim_first_in.start()
            self._hint_anim_in = anim_first_in

            self._hint_timer = QTimer(self)
            self._hint_timer.timeout.connect(_fade_to_next_hint)
            self._hint_timer.start(10500)

        # Paint the Processing page + indeterminate progress bar IMMEDIATELY before session reset/worker launch
        self.repaint()

        def _launch_analysis_async():
            if getattr(self, '_is_closing', False):
                return
            import time
            self._transcription_start_time = time.time()

            # Reset previous session media/workers/undo state off the initial button click frame
            self._reset_session_media_state(clear_clips_info=True, clear_bws_extras=True, clear_undo=True)
            if is_file_source:
                selected_tl_name_local = ""
                selected_track_names_local = []
                self._transcription_source = {
                    "source_type":   "file",
                    "source_files":  list(source_files or []),
                    "timeline_name": os.path.basename(source_files[0]) if source_files else "File",
                    "track_names":   [],
                    "track_indices": [],
                    "all_tracks":    True,
                }
            else:
                selected_tl_local = getattr(self, 'combo_tl_0', None)
                selected_tl_name_local = selected_tl_local.text() if selected_tl_local else ""
                no_tl_local = self.txt("msg_no_timelines_detected")
                if selected_tl_name_local == no_tl_local:
                    selected_tl_name_local = ""
                selected_tracks_combo_local = getattr(self, 'combo_tr_0', None)
                selected_track_names_local = list(selected_tracks_combo_local.selected_items) if selected_tracks_combo_local else []
                self._transcription_source = {
                    "source_type":   "resolve",
                    "timeline_name": selected_tl_name_local,
                }

            raw_lang = self._combo_lang.text() if hasattr(self, '_combo_lang') else 'Auto'
            lang_code = "auto"
            if raw_lang != "Auto":
                for code, name in config.SUPPORTED_LANGUAGES.items():
                    if name.lower() == raw_lang.lower():
                        lang_code = code
                        break

            _current_prefs = self.engine.load_preferences() or {}
            raw_model = str(_current_prefs.get('model') or 'large-v3')
            if "turbo" in raw_model.lower():
                model = 'large-v3-turbo'
            elif "large" in raw_model.lower():
                model = 'large-v3'
            else:
                model = raw_model.split()[0].lower()

            _device_val = _current_prefs.get('device', 'auto').upper()
            if _device_val == 'AUTO':
                _device_val = 'Auto'

            _auto_fillers_on = (
                self.tgl_auto_filler.isChecked()
                if hasattr(self, 'tgl_auto_filler')
                else bool(_current_prefs.get('auto_filler_enabled', True))
            )
            _active_fillers = (
                list(_current_prefs.get('filler_words', config.DEFAULT_BAD_WORDS))
                if _auto_fillers_on
                else []
            )
            # INVARIANT (Point 9, Decision 6A): Only send expected_script into ASR v2 hotwords
            # and post-transcription auto-compare when the Welcome script toggle is ON;
            # keep hidden text intact in the editor script panel for optional manual Compare later.
            _use_welcome_script = bool(hasattr(self, 'tgl_more_accurate') and self.tgl_more_accurate.isChecked())
            _expected_script_txt = (
                self.text_script.toPlainText()
                if (_use_welcome_script and hasattr(self, 'text_script'))
                else ""
            )

            # INVARIANT: Never block the GUI thread with synchronous Resolve Bridge RPCs when Analyze starts.
            track_indices = [] if is_file_source else self._track_names_to_indices(
                selected_tl_name_local, selected_track_names_local, allow_resolve_rpc=False
            )
            audio_stream_sel = (
                self.drop_zone_0.get_audio_stream_selection()
                if is_file_source and hasattr(self, 'drop_zone_0') and hasattr(self.drop_zone_0, 'get_audio_stream_selection')
                else {}
            )
            settings = {
                "lang": lang_code,
                "model": model,
                "model_manually_selected": bool(_current_prefs.get("model_manually_selected", False)),
                "device": _device_val,
                "filler_words": _active_fillers,
                "timeline_name": selected_tl_name_local or None,
                "track_indices": track_indices or None,
                "_unresolved_track_names": selected_track_names_local if (not is_file_source and selected_track_names_local and not track_indices) else None,
                "expected_script": _expected_script_txt,
                "source_file": source_file_path,
                "source_files": source_files if is_file_source else None,
                "audio_stream_selection": audio_stream_sel if is_file_source else None,
            }

            # Start AnalysisWorker immediately so progress updates begin without waiting for media probes
            reset_fn = getattr(self.engine, 'reset_analysis_cancel', None)
            if callable(reset_fn):
                reset_fn()
            self._analysis_worker = AnalysisWorker(self.engine, 'run_analysis_pipeline', settings)
            self._analysis_worker.progress.connect(self._on_analysis_progress)
            self._analysis_worker.status.connect(self._on_analysis_status)
            self._analysis_worker.chunk_ready.connect(self._on_analysis_chunk_ready)
            self._analysis_worker.finished_ok.connect(self._on_analysis_finished)
            self._analysis_worker.error.connect(self._on_analysis_error)
            self._analysis_worker.start(QThread.Priority.LowPriority)

            # Probe multi-clip layout / proxy strictly off the GUI thread so Analyze never freezes UI
            self._start_async_clips_layout_and_proxy(
                is_file_source, list(source_files or []), selected_tl_name_local, list(track_indices or [])
            )

        QTimer.singleShot(0, _launch_analysis_async)

    def _start_async_clips_layout_and_proxy(self, is_file_source: bool, source_files: list, selected_tl_name: str, track_indices: list):
        """Runs media ffprobe / Resolve clip-layout discovery & File Mode proxy auto-start on a background QThread (never blocks GUI)."""
        self._current_clips_layout = []
        video_exts = (".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm")
        if is_file_source:
            if not source_files:
                return
            # INVARIANT (#023): Single local video files MUST still run async probe +
            # _maybe_start_background_proxy so File Mode FFmpeg proxy starts automatically
            # instead of leaving VideoPreview stuck on "Initializing render...".
            if len(source_files) == 1:
                only_ext = os.path.splitext(str(source_files[0] or ""))[1].lower()
                if only_ext not in video_exts:
                    return

        from PySide6.QtCore import QThread, Signal as _Signal

        class _ClipsProbeWorker(QThread):
            ready = _Signal(list, object)

            def __init__(self, engine, is_file, sfiles, tl_name, t_indices):
                super().__init__()
                self._engine = engine
                self._is_file = is_file
                self._sfiles = sfiles
                self._tl_name = tl_name
                self._t_indices = t_indices

            def run(self):
                layout = []
                clips_info = None
                try:
                    if self._is_file and self._sfiles:
                        clips_info = self._engine.probe_media_files(self._sfiles)
                        self._engine.current_clips_info = clips_info
                        if len(self._sfiles) > 1:
                            cur_t = 0.0
                            for c in (clips_info or []):
                                dur = float(c.get("duration", 0.0))
                                name = c.get("name") or os.path.basename(c.get("path", ""))
                                layout.append({
                                    "name": name,
                                    "start": cur_t,
                                    "end": cur_t + dur,
                                    "start_s": cur_t,
                                    "end_s": cur_t + dur,
                                })
                                cur_t += dur
                    elif not self._is_file and getattr(self._engine, 'resolve_handler', None):
                        layout = self._engine.resolve_handler.get_timeline_clips_layout(self._tl_name, self._t_indices) or []
                except Exception as e:
                    from osdoc import log_warn
                    log_warn(f"_ClipsProbeWorker: {e}")
                self.ready.emit(layout, clips_info)

        worker = _ClipsProbeWorker(self.engine, is_file_source, source_files, selected_tl_name, track_indices)

        def _on_probe_ready(layout, clips_info):
            if getattr(self, '_is_closing', False):
                return
            if worker is not getattr(self, '_clips_probe_worker', None):
                return
            self._current_clips_layout = layout or []
            wf_tl = getattr(self, 'waveform_timeline', None) or getattr(getattr(self, 'audio_preview', None), 'waveform_timeline', None)
            if wf_tl:
                wf_tl.set_clips_layout(self._current_clips_layout)
            if is_file_source and source_files:
                snap = getattr(self, '_transcription_source', None)
                if isinstance(snap, dict) and clips_info:
                    for ci in clips_info:
                        if isinstance(ci, dict) and ci.get("has_video") and ci.get("height"):
                            snap["first_video_height"] = int(ci.get("height") or 0)
                            break
                if not getattr(self, '_proxy_render_cancelled', False):
                    self._maybe_start_background_proxy(source_files)
                ap = getattr(self, 'audio_preview', None) or getattr(self, 'media_preview_bar', None)
                if ap and hasattr(ap, 'check_audio_availability'):
                    ap.check_audio_availability()

        worker.ready.connect(_on_probe_ready)
        self._clips_probe_worker = worker
        worker.start()

    def _detect_and_store_clips_layout(self, is_file_source: bool, source_files: list, selected_tl_name: str, track_indices: list):
        """Extracts and stores clip boundaries for multi-clip visual layout on the timeline ribbon."""
        layout = []
        try:
            if is_file_source and source_files and len(source_files) > 1:
                clips_info = getattr(self.engine, "current_clips_info", None)
                if not clips_info:
                    clips_info = self.engine.probe_media_files(source_files)
                    self.engine.current_clips_info = clips_info
                cur_t = 0.0
                for c in (clips_info or []):
                    dur = float(c.get("duration", 0.0))
                    name = c.get("name") or os.path.basename(c.get("path", ""))
                    layout.append({
                        "name": name,
                        "start": cur_t,
                        "end": cur_t + dur,
                        "start_s": cur_t,
                        "end_s": cur_t + dur,
                    })
                    cur_t += dur
            elif not is_file_source and hasattr(self.engine, 'resolve_handler') and self.engine.resolve_handler:
                layout = self.engine.resolve_handler.get_timeline_clips_layout(selected_tl_name, track_indices)
        except Exception as e:
            from osdoc import log_warn
            log_warn(f"_detect_and_store_clips_layout: {e}")

        self._current_clips_layout = layout
        wf_tl = getattr(self, 'waveform_timeline', None) or getattr(getattr(self, 'audio_preview', None), 'waveform_timeline', None)
        if wf_tl:
            wf_tl.set_clips_layout(layout)

    @staticmethod
    def _parse_proxy_height(res_str: str) -> int:
        r = str(res_str or "360p").strip().lower()
        return {"360p": 360, "480p": 480, "720p": 720, "1080p": 1080}.get(r, 360)

    def _maybe_start_background_proxy(self, source_files: list, force_enable: bool = False):
        if not source_files:
            return
        video_exts = (".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm")
        video_files = [sf for sf in source_files if sf and os.path.isfile(sf) and os.path.splitext(sf)[1].lower() in video_exts]
        if not video_files:
            return

        clips_info = getattr(self.engine, "current_clips_info", None) or []
        prefs = self.engine.load_preferences() if hasattr(self.engine, 'load_preferences') else {}
        file_proxy_enabled = bool(prefs.get("file_mode_proxy_enabled", config.DEFAULT_SETTINGS["file_mode_proxy_enabled"])) or bool(force_enable)
        file_proxy_threshold = str(prefs.get("file_mode_proxy_threshold", config.DEFAULT_SETTINGS["file_mode_proxy_threshold"]) or "above_1080p").lower()
        file_proxy_res = str(prefs.get("file_mode_proxy_resolution", config.DEFAULT_SETTINGS["file_mode_proxy_resolution"]) or "360p").lower()
        target_height = self._parse_proxy_height(file_proxy_res)

        is_multi_video = len(video_files) > 1
        first_vid_height = 0
        for ci in clips_info:
            if isinstance(ci, dict) and ci.get("has_video"):
                try:
                    first_vid_height = int(ci.get("height") or 0)
                except Exception:
                    first_vid_height = 0
                break
        if first_vid_height <= 0:
            snap = getattr(self, "_transcription_source", None) or {}
            try:
                first_vid_height = int(snap.get("first_video_height") or 0)
            except Exception:
                first_vid_height = 0
        meets_threshold = bool(
            len(video_files) == 1
            and (bool(force_enable) or config.video_meets_proxy_threshold(first_vid_height, file_proxy_threshold))
        )

        if not is_multi_video:
            if not meets_threshold or not file_proxy_enabled:
                return

        allow_single = bool(meets_threshold)
        existing_w = getattr(self, "_proxy_worker", None)
        if (
            existing_w is not None
            and existing_w.isRunning()
            and not getattr(existing_w, "_is_cancelled", False)
            and list(getattr(existing_w, "source_files", None) or []) == list(source_files)
            and int(getattr(existing_w, "target_height", 0) or 0) == int(target_height)
            and bool(getattr(existing_w, "allow_single_clip", False)) == bool(allow_single)
        ):
            return
        self._proxy_render_cancelled = False
        self._last_proxy_retry_ctx = {
            "kind": "file",
            "source_files": list(source_files),
            "target_height": target_height,
            "allow_single_clip": allow_single,
        }

        old_proxy = getattr(self.engine, "current_proxy_video_path", None)
        if old_proxy:
            self.engine.current_proxy_video_path = None
            self._delete_proxy_file_now(old_proxy)

        temp_dir = self.engine.os_doc.get_temp_folder()
        os.makedirs(temp_dir, exist_ok=True)
        import time
        proxy_path = os.path.join(temp_dir, f"bw_proxy_{os.getpid()}_{int(time.time() * 1000)}.mp4")
        if not hasattr(self, "_session_generated_proxies") or self._session_generated_proxies is None:
            self._session_generated_proxies = set()
        self._session_generated_proxies.add(os.path.abspath(proxy_path))
        if hasattr(self.engine.os_doc, "register_proxy_temp_path"):
            self.engine.os_doc.register_proxy_temp_path(proxy_path)
        elif hasattr(self.engine.os_doc, "register_active_temp_path"):
            self.engine.os_doc.register_active_temp_path(proxy_path)

        if hasattr(self, "_proxy_worker") and self._proxy_worker is not None:
            self._retire_background_worker(self._proxy_worker)
            self._proxy_worker = None

        ap = getattr(self, "audio_preview", None) or getattr(self, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_loading(True, self.txt("msg_proxy_initializing", "Initializing render..."))

        from handlers.analysis_worker import BackgroundProxyWorker
        fps = clips_info[0].get("fps", 30.0) if clips_info else 30.0
        self._proxy_worker = BackgroundProxyWorker(
            self.engine,
            clips_info,
            proxy_path,
            target_fps=fps,
            source_files=list(source_files),
            target_height=target_height,
            allow_single_clip=allow_single,
        )
        self._proxy_worker.progress.connect(self._on_proxy_progress)
        self._proxy_worker.proxy_ready.connect(self._on_bg_proxy_ready)
        self._proxy_worker.proxy_failed.connect(self._on_bg_proxy_failed)
        self._proxy_worker.proxy_cancelled.connect(lambda: self._on_proxy_cancelled(is_resolve=False))
        self._proxy_worker.start(QThread.Priority.LowPriority)

    def _on_proxy_progress(self, pct: int):
        ap = getattr(self, "audio_preview", None) or getattr(self, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.set_loading_progress(pct)

    def _on_proxy_cancelled(self, is_resolve: bool = False):
        if is_resolve:
            self._set_resolve_proxy_assemble_lock(False)
        self._proxy_render_cancelled = True
        old_proxy = getattr(getattr(self, "engine", None), "current_proxy_video_path", None)
        if old_proxy:
            self.engine.current_proxy_video_path = None
            self._delete_proxy_file_now(old_proxy)
        ap = getattr(self, "audio_preview", None) or getattr(self, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_proxy_cancelled(
                self.txt("msg_proxy_cancelled", "Proxy render cancelled."),
                self.txt("btn_retry_proxy_render", "Retry render"),
            )

    def _on_bg_proxy_failed(self, err_msg: str):
        from osdoc import log_warn
        log_warn(f"Background file proxy failed: {err_msg}")
        ap = getattr(self, "audio_preview", None) or getattr(self, "media_preview_bar", None)
        if ap and hasattr(ap, "check_audio_availability"):
            ap.check_audio_availability()

    def _cancel_active_proxy_render(self):
        self._proxy_render_cancelled = True
        w_bg = getattr(self, "_proxy_worker", None)
        if w_bg is not None and w_bg.isRunning():
            w_bg.cancel()
        w_res = getattr(self, "_resolve_proxy_worker", None)
        if w_res is not None and w_res.isRunning():
            w_res.cancel()
            self._set_resolve_proxy_assemble_lock(False)
        ap = getattr(self, "audio_preview", None) or getattr(self, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_proxy_cancelled(
                self.txt("msg_proxy_cancelled", "Proxy render cancelled."),
                self.txt("btn_retry_proxy_render", "Retry render"),
            )

    def _retry_last_proxy_render(self):
        self._proxy_render_cancelled = False
        ctx = getattr(self, "_last_proxy_retry_ctx", None) or {}
        if ctx.get("kind") == "resolve":
            self._maybe_start_resolve_timeline_proxy(ctx.get("timeline_name"))
            return
        if ctx.get("kind") == "file" and ctx.get("source_files"):
            self._maybe_start_background_proxy(ctx["source_files"], force_enable=bool(ctx.get("allow_single_clip")))
            return
        snap = getattr(self, "_transcription_source", None) or {}
        if snap.get("source_type") == "resolve":
            self._maybe_start_resolve_timeline_proxy(snap.get("timeline_name"))
        elif snap.get("source_files"):
            self._maybe_start_background_proxy(snap["source_files"], force_enable=True)

    def _enable_file_proxy_from_preview(self):
        """Decision 1A: User clicked Enable proxy (360p) on the >1080p hint bar."""
        self._file_proxy_hint_dismissed = True
        try:
            prefs = self.engine.load_preferences() if hasattr(self.engine, "load_preferences") else {}
            prefs["file_mode_proxy_enabled"] = True
            if hasattr(self.engine, "save_preferences"):
                self.engine.save_preferences(prefs)
            dlg = getattr(self, "_settings_dialog", None)
            if dlg is not None and hasattr(dlg, "tgl_file_mode_proxy"):
                dlg.tgl_file_mode_proxy.setChecked(True, animated=False)
                if hasattr(dlg, "_update_file_proxy_options_availability"):
                    dlg._update_file_proxy_options_availability(True, animated=False)
        except Exception:
            pass
        ap = getattr(self, "audio_preview", None) or getattr(self, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_file_proxy_hint(False)
        snap = getattr(self, "_transcription_source", None) or {}
        sfiles = list(snap.get("source_files") or [])
        if sfiles:
            self._maybe_start_background_proxy(sfiles, force_enable=True)

    def _on_bg_proxy_ready(self, proxy_path: str):
        snap = getattr(self, "_transcription_source", None) or {}
        if snap.get("source_type") != "file":
            self._delete_proxy_file_now(proxy_path)
            return
        if getattr(self, "_proxy_render_cancelled", False):
            self._delete_proxy_file_now(proxy_path)
            return
        prev = getattr(self.engine, "current_proxy_video_path", None)
        if prev and os.path.abspath(prev) != os.path.abspath(proxy_path):
            self._delete_proxy_file_now(prev)
        self.engine.current_proxy_video_path = proxy_path
        if not hasattr(self, "_session_generated_proxies") or self._session_generated_proxies is None:
            self._session_generated_proxies = set()
        self._session_generated_proxies.add(os.path.abspath(proxy_path))
        if hasattr(self.engine.os_doc, "register_proxy_temp_path"):
            self.engine.os_doc.register_proxy_temp_path(proxy_path)
        elif hasattr(self.engine.os_doc, "register_active_temp_path"):
            self.engine.os_doc.register_active_temp_path(proxy_path)
        ap = getattr(self, "audio_preview", None) or getattr(self, "media_preview_bar", None)
        if ap:
            ap.set_background_proxy_video(proxy_path)

    def _set_resolve_proxy_assemble_lock(self, locked: bool):
        """Decision 2A: Lock Assemble button while DaVinci Resolve renders timeline proxy so Deliver never clashes with XML/DRT import."""
        self._is_rendering_resolve_proxy = bool(locked)
        if not hasattr(self, 'btn_assemble') or self.btn_assemble is None:
            return
        if getattr(self, '_is_live_transcribing', False):
            return
        if locked:
            self.btn_assemble.set_assemble_enabled(
                False,
                self.txt("status_waiting_resolve_proxy", "Rendering video proxy...")
            )
            self.btn_assemble.setToolTip(
                self.txt(
                    "tt_assemble_locked_proxy",
                    "Assembly is paused while DaVinci Resolve finishes rendering the timeline video preview proxy."
                )
            )
        else:
            self.btn_assemble.set_assemble_enabled(True)
            self.btn_assemble.setToolTip("")

    def _open_resolve_proxy_settings(self):
        """Opens Settings directly to DaVinci Resolve -> Timeline Video Preview Proxy controls."""
        dlg = self._get_settings_dialog()
        if hasattr(dlg, "open_section"):
            dlg.open_section("resolve_proxy")
        if hasattr(dlg, "present"):
            dlg.present()
        else:
            dlg.show()
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()

    def _maybe_start_resolve_timeline_proxy(self, selected_tl_name: str = None):
        """Starts background timeline video proxy render in DaVinci Resolve if enabled and timeline has complex cuts/titles."""
        snap_type = (getattr(self, "_transcription_source", None) or {}).get("source_type")
        is_file_source = (snap_type == "file") if snap_type else (getattr(self, "current_source_type", "resolve") == "file")
        if is_file_source:
            return
        # Never compete with GPU/CPU transcription; wait until transcription completes cleanly.
        analyze_t = getattr(self, "analyze_thread", None)
        if getattr(self, "_is_live_transcribing", False) or (analyze_t is not None and analyze_t.isRunning()):
            return
        prefs = self.engine.load_preferences() if hasattr(self.engine, 'load_preferences') else {}
        if not prefs.get("resolve_render_timeline_proxy", config.DEFAULT_SETTINGS["resolve_render_timeline_proxy"]):
            ap = getattr(self, "audio_preview", None)
            if ap and hasattr(ap, "refresh_resolve_proxy_banner"):
                ap.refresh_resolve_proxy_banner()
            return

        if not hasattr(self.engine, 'resolve_handler') or not self.engine.resolve_handler:
            return

        tl_name = selected_tl_name or (self._transcription_source.get("timeline_name") if hasattr(self, "_transcription_source") and self._transcription_source else None)
        if not tl_name and hasattr(self, 'combo_tl_0') and self.combo_tl_0:
            tl_name = self.combo_tl_0.text()

        # Check if timeline has complex video (cuts, trims, multiple tracks, titles)
        try:
            from osdoc import log_info
            is_complex = self.engine.resolve_handler.has_complex_timeline_video(tl_name)
            log_info(f"_maybe_start_resolve_timeline_proxy: tl_name='{tl_name}', is_complex={is_complex}")
            if not is_complex:
                return
        except Exception as e:
            from osdoc import log_warn
            log_warn(f"has_complex_timeline_video error: {e}")
            return

        import time
        from osdoc import get_resolve_exchange_temp_dir
        temp_dir = get_resolve_exchange_temp_dir(self.engine.os_doc, getattr(self.engine, 'resolve_handler', None))
        os.makedirs(temp_dir, exist_ok=True)
        unique_id = f"BW_tl_proxy_{os.getpid()}_{int(time.time())}"

        if hasattr(self, "_resolve_proxy_worker") and self._resolve_proxy_worker and self._resolve_proxy_worker.isRunning():
            try:
                self._resolve_proxy_worker.cancel()
                self._resolve_proxy_worker.wait(300)
            except Exception:
                pass

        self._proxy_render_cancelled = False
        self._last_proxy_retry_ctx = {"kind": "resolve", "timeline_name": tl_name}
        old_proxy = getattr(self.engine, "current_proxy_video_path", None)
        if old_proxy:
            self.engine.current_proxy_video_path = None
            self._delete_proxy_file_now(old_proxy)

        ap = getattr(self, "audio_preview", None)
        if ap and hasattr(ap, 'video_preview_widget'):
            msg = self.txt("msg_proxy_initializing", "Initializing render...")
            ap.video_preview_widget.show_loading(True, msg)

        self._set_resolve_proxy_assemble_lock(True)

        from handlers.analysis_worker import ResolveTimelineProxyWorker
        self._resolve_proxy_worker = ResolveTimelineProxyWorker(self.engine, tl_name, temp_dir, unique_id)
        self._resolve_proxy_worker.progress.connect(self._on_proxy_progress)
        self._resolve_proxy_worker.proxy_ready.connect(self._on_resolve_proxy_ready)
        self._resolve_proxy_worker.proxy_failed.connect(self._on_resolve_proxy_failed)
        self._resolve_proxy_worker.proxy_cancelled.connect(lambda: self._on_proxy_cancelled(is_resolve=True))
        self._resolve_proxy_worker.finished.connect(lambda: self._set_resolve_proxy_assemble_lock(False))
        self._resolve_proxy_worker.start()

    def _on_resolve_proxy_ready(self, proxy_path: str):
        self._set_resolve_proxy_assemble_lock(False)
        snap = getattr(self, "_transcription_source", None) or {}
        if snap.get("source_type") == "file" or getattr(self, "_proxy_render_cancelled", False):
            self._delete_proxy_file_now(proxy_path)
            return
        prev = getattr(self.engine, "current_proxy_video_path", None)
        if prev and os.path.abspath(prev) != os.path.abspath(proxy_path):
            self._delete_proxy_file_now(prev)
        self.engine.current_proxy_video_path = proxy_path
        if not hasattr(self, "_session_generated_proxies") or self._session_generated_proxies is None:
            self._session_generated_proxies = set()
        self._session_generated_proxies.add(os.path.abspath(proxy_path))
        if hasattr(self.engine.os_doc, "register_proxy_temp_path"):
            self.engine.os_doc.register_proxy_temp_path(proxy_path)
        elif hasattr(self.engine.os_doc, "register_active_temp_path"):
            self.engine.os_doc.register_active_temp_path(proxy_path)
        ap = getattr(self, "audio_preview", None) or getattr(self, "media_preview_bar", None)
        if ap:
            ap.set_background_proxy_video(proxy_path)

    def _on_resolve_proxy_failed(self, err_msg: str):
        self._set_resolve_proxy_assemble_lock(False)
        from osdoc import log_warn
        log_warn(f"Resolve timeline proxy failed: {err_msg}")
        ap = getattr(self, "audio_preview", None)
        if ap and hasattr(ap, 'video_preview_widget'):
            ap.video_preview_widget.show_loading(False)
            ap.video_preview_widget.show_placeholder(True, self.txt("lbl_davinci_timeline", "DaVinci Resolve Timeline"))

    def _set_live_transcription_lock(self, locked: bool):
        """Locks all actions that require a complete transcript while keeping marking mode and options functional."""
        self._is_live_transcribing = locked

        # 1. Assemble Button (with custom locked text when locked, and smooth fade-in unlock)
        if hasattr(self, 'btn_assemble'):
            if locked:
                self.btn_assemble.set_assemble_enabled(False, self.txt("status_transcribing"))
            else:
                self.btn_assemble.set_assemble_enabled(True)

        # 2. Titlebar Menus: Export/Import Project and Chapters locked; Export txt / copy kept enabled
        if hasattr(self, '_title_bar') and self._title_bar:
            if hasattr(self._title_bar, 'btn_menu_project'):
                self._title_bar.btn_menu_project.setEnabled(not locked)
            if hasattr(self._title_bar, 'btn_menu_edit'):
                self._title_bar.btn_menu_edit.setEnabled(not locked)

        # 3. Left Script Panel: Re-analysis, import, and clearing locked during stream
        if hasattr(self, 'btn_analyze_standalone'):
            self.btn_analyze_standalone.setEnabled(not locked)
        if hasattr(self, 'btn_analyze_compare'):
            if locked:
                self.btn_analyze_compare.setEnabled(False)
            else:
                has_text = bool(getattr(self, 'text_script', None) and self.text_script.toPlainText().strip())
                self.btn_analyze_compare.setEnabled(has_text)
        if hasattr(self, 'btn_side_by_side_compare'):
            if locked:
                self.btn_side_by_side_compare.setEnabled(False)
            else:
                has_text = bool(getattr(self, 'text_script', None) and self.text_script.toPlainText().strip())
                self.btn_side_by_side_compare.setEnabled(has_text)
        if hasattr(self, 'btn_import_script'):
            self.btn_import_script.setEnabled(not locked)
        if hasattr(self, 'btn_clear_script'):
            self.btn_clear_script.setEnabled(not locked)
        if hasattr(self, 'btn_clear_transcript'):
            self.btn_clear_transcript.setEnabled(not locked)
        if hasattr(self, 'text_script'):
            self.text_script.setReadOnly(locked)

    def _stop_processing_hints(self):
        """Stops Page 1 rotating hint timers and animations cleanly."""
        if hasattr(self, '_hint_timer') and self._hint_timer is not None:
            try:
                self._hint_timer.stop()
            except Exception:
                pass
            self._hint_timer = None
        for _aref in ('_hint_anim_out', '_hint_anim_in'):
            _a = getattr(self, _aref, None)
            if _a is not None:
                try:
                    _a.stop()
                except Exception:
                    pass
            setattr(self, _aref, None)
        if hasattr(self, 'lbl_first_run_hint'):
            self.lbl_first_run_hint.hide()
            if hasattr(self, '_hint_opacity'):
                self._hint_opacity.setOpacity(0.0)

    def _on_cancel_analysis(self):
        """
        Point 7 (Decision 1A): Cleanly cancels active model download, audio extraction,
        or live transcription from Page 1 Cancel button or TopStatusIsland stop icon
        and returns cleanly to the Welcome screen.
        """
        if getattr(self, '_is_closing', False):
            return
        self._stop_processing_hints()

        # INVARIANT (#033): Cancel AnalysisWorker BEFORE cancelling engine subprocesses
        # so the worker thread never observes EOF before seeing _is_cancelled == True.
        aw = getattr(self, '_analysis_worker', None)
        if aw is not None:
            self._retire_background_worker(aw)
            self._analysis_worker = None
        if hasattr(self, 'engine') and self.engine is not None:
            cancel_eng = getattr(self.engine, 'request_cancel_analysis', None)
            if callable(cancel_eng):
                try:
                    cancel_eng()
                except Exception:
                    pass

        self._set_live_transcription_lock(False)
        self._user_modified_auto_cut_during_stream = False

        if hasattr(self, 'top_island') and self.top_island is not None:
            self.top_island.slide_out()

        wf_tl = getattr(self, 'waveform_timeline', None) or getattr(getattr(self, 'audio_preview', None), 'waveform_timeline', None)
        slider = getattr(self, 'slider_seek', None) or getattr(getattr(self, 'audio_preview', None), 'slider_seek', None)
        if wf_tl:
            wf_tl.set_transcription_progress(None)
        if slider:
            slider.set_transcription_progress(None)

        if hasattr(self, 'text_canvas') and self.text_canvas is not None:
            try:
                self.text_canvas.load_data([])
            except Exception:
                pass

        self._reset_session_media_state(clear_clips_info=True, clear_bws_extras=True, clear_undo=True)
        if hasattr(self, '_title_bar') and self._title_bar is not None and hasattr(self._title_bar, 'deactivate_transcription_mode'):
            try:
                self._title_bar.deactivate_transcription_mode()
            except Exception:
                pass

        self.go_to_page(0)
        if hasattr(self, '_pre_analysis_panels_state'):
            l_vis, r_vis = self._pre_analysis_panels_state
            if hasattr(self, '_panel_left') and l_vis:
                self._panel_left.show()
            if hasattr(self, '_panel_right') and r_vis:
                self._panel_right.show()

    def _prepare_editor_for_live_transcription(self, pct=0):
        # Switch to Page 2 (Editor View) immediately when initialization completes!
        if self._stack.currentIndex() != 2:
            self._stop_processing_hints()

            # Switch stack to index 2 (Editor page)
            self.go_to_page(2)

            # Prepare canvas for streaming tokens
            if hasattr(self, 'text_canvas'):
                self.text_canvas.prepare_for_streaming()

            # Open left scenario panel and right main panel
            if not (hasattr(self, '_panel_left') and self._panel_left.isVisible()):
                self._toggle_activity("script_analysis")
            if not (hasattr(self, '_panel_right') and self._panel_right.isVisible()):
                self._toggle_activity("main_panel")

            # Apply default Red auto-cut once at stream start; respect any user change during stream
            self._user_modified_auto_cut_during_stream = False
            default_auto_cut = list(getattr(config, 'DEFAULT_SETTINGS', {}).get('auto_cut_colors', ['Violet']))
            self._apply_project_auto_cut_colors(default_auto_cut, refresh_preview=False)

            # Activate transcription mode on title bar (File Mode vs DaVinci Resolve)
            is_file_source = getattr(self, 'current_source_type', 'resolve') == 'file'
            if is_file_source:
                file_paths = getattr(self.drop_zone_0, 'get_files', lambda: [])() if hasattr(self, 'drop_zone_0') else []
                selected_tl_name = os.path.basename(file_paths[0]) if file_paths else "File"
                if len(file_paths) > 1:
                    selected_tl_name = f"{selected_tl_name} (+{len(file_paths) - 1})"
                tracks_str = self.txt("lbl_file_mode_source", "File Mode")
            else:
                selected_tl = getattr(self, 'combo_tl_0', None)
                selected_tl_name = selected_tl.text() if selected_tl else ""
                selected_tracks_combo = getattr(self, 'combo_tr_0', None)
                if not selected_tracks_combo:
                    tracks_str = self.txt("txt_all")
                else:
                    tracks = list(selected_tracks_combo.selected_items)
                    if not tracks or (len(tracks) == len(selected_tracks_combo.options_list)):
                        tracks_str = self.txt("txt_all")
                    else:
                        tracks_str = ", ".join(sorted(tracks))
            self._title_bar.activate_transcription_mode()
            self._title_bar.set_source_info(selected_tl_name, tracks_str)

            # Lock actions requiring complete transcript during live streaming
            self._set_live_transcription_lock(True)

            # Ensure timeline preview ribbon is visible and loaded from the start
            active_wav = getattr(self.engine, 'current_analysis_audio_path', None) or getattr(self.engine, 'last_audio_path', None)
            if active_wav and os.path.exists(active_wav):
                if hasattr(self, 'audio_preview') and self.audio_preview:
                    self.audio_preview.show()
                    self.audio_preview.content_widget.show()
                    self.audio_preview.controls_widget.show()
                    self.audio_preview.slider_seek.show()
                    self.audio_preview._apply_modularity_state()
                    if hasattr(self.audio_preview, 'waveform_timeline'):
                        self.audio_preview.waveform_timeline.load_from_audio(
                            active_wav,
                            clip_name=f"A1: {selected_tl_name or 'Timeline Audio'}"
                        )
                        if hasattr(self, '_current_clips_layout') and self._current_clips_layout:
                            self.audio_preview.waveform_timeline.set_clips_layout(self._current_clips_layout)

            # Launch Top Dynamic Island with initial status
            if hasattr(self, 'top_island'):
                self.top_island.show_progress(self.txt("status_transcribing", "Transcribing..."), percent=pct)

    def _on_analysis_chunk_ready(self, chunk_info):
        if getattr(self, '_is_closing', False):
            return
        if isinstance(chunk_info, dict) and chunk_info.get("reset_stream"):
            # GPU -> CPU runtime retry restarted from chunk 0: reset live canvas & progress cleanly
            if hasattr(self, 'text_canvas') and getattr(self.text_canvas, '_is_streaming', False):
                self.text_canvas.prepare_for_streaming()
            wf_tl = getattr(self, 'waveform_timeline', None) or getattr(getattr(self, 'audio_preview', None), 'waveform_timeline', None)
            slider = getattr(self, 'slider_seek', None) or getattr(getattr(self, 'audio_preview', None), 'slider_seek', None)
            if wf_tl:
                wf_tl.set_words_data([], streaming_mode=True)
                wf_tl.set_transcription_progress(0.0)
            if slider:
                slider.set_transcription_progress(0.0)
            if hasattr(self, 'top_island'):
                self.top_island.update_percent(-1)
            return

        pct = chunk_info.get("percent", -1)
        words = chunk_info.get("words", [])
        chunk_audio = chunk_info.get("audio_path")

        if pct >= 0 and self._stack.currentIndex() == 1:
            self._update_processing_progress(pct)

        # Ensure editor view is active only when actual words arrive
        if words and self._stack.currentIndex() != 2:
            self._prepare_editor_for_live_transcription(pct=pct)

        # Update top island percent
        if hasattr(self, 'top_island'):
            self.top_island.update_percent(pct)

        # Update words without scrolling viewport
        if hasattr(self, 'text_canvas') and words:
            self.text_canvas.load_streamed_words(words)

        # Update waveform timeline live as chunks arrive (skip redundant full peak pixmap rebuilds)
        wf_tl = getattr(self, 'waveform_timeline', None)
        if not wf_tl and hasattr(self, 'audio_preview') and hasattr(self.audio_preview, 'waveform_timeline'):
            wf_tl = self.audio_preview.waveform_timeline
        if wf_tl:
            if chunk_audio and not getattr(wf_tl, '_audio_path', None):
                wf_tl.load_from_audio(chunk_audio)
            if hasattr(self, '_current_clips_layout') and self._current_clips_layout and not wf_tl._clips_layout:
                wf_tl.set_clips_layout(self._current_clips_layout)
            live_words = (
                self.text_canvas.words_data
                if (hasattr(self, 'text_canvas') and self.text_canvas.words_data)
                else words
            )
            if live_words:
                wf_tl.set_words_data(live_words, streaming_mode=True)

            end_s = float(chunk_info.get("end", 0.0))
            dur = getattr(wf_tl, '_duration', 0.0)
            cur_trans_t = end_s
            if cur_trans_t <= 0.0 and pct > 0 and dur > 0:
                cur_trans_t = (pct / 100.0) * dur

            if cur_trans_t > 0.0:
                wf_tl.set_transcription_progress(cur_trans_t)
                slider = getattr(self, 'slider_seek', None) or getattr(getattr(self, 'audio_preview', None), 'slider_seek', None)
                if slider and dur > 0:
                    slider.set_transcription_progress(min(1.0, cur_trans_t / dur))

    def _on_analysis_progress(self, val):
        self._update_processing_progress(val)
        if hasattr(self, 'top_island') and getattr(self.top_island, '_state', '') == 'working':
            self.top_island.update_percent(val)

        if getattr(self, '_is_live_transcribing', False) and val >= 0:
            wf_tl = getattr(self, 'waveform_timeline', None) or getattr(getattr(self, 'audio_preview', None), 'waveform_timeline', None)
            slider = getattr(self, 'slider_seek', None) or getattr(getattr(self, 'audio_preview', None), 'slider_seek', None)
            ratio = val / 100.0
            if slider:
                slider.set_transcription_progress(ratio)
            if wf_tl and getattr(wf_tl, '_duration', 0.0) > 0:
                trans_t = ratio * wf_tl._duration
                curr_t = getattr(wf_tl, '_transcribed_until_s', None)
                if curr_t is None or trans_t > curr_t:
                    wf_tl.set_transcription_progress(trans_t)

    def _on_analysis_status(self, msg):
        if hasattr(self, 'lbl_processing_status'):
            self.lbl_processing_status.setText(msg)
        if hasattr(self, 'top_island') and getattr(self.top_island, '_state', '') == 'working':
            self.top_island.set_status(msg)

    def _on_analysis_error(self, err):
        if getattr(self, '_is_closing', False):
            return
        wf_tl = getattr(self, 'waveform_timeline', None) or getattr(getattr(self, 'audio_preview', None), 'waveform_timeline', None)
        slider = getattr(self, 'slider_seek', None) or getattr(getattr(self, 'audio_preview', None), 'slider_seek', None)
        if wf_tl:
            wf_tl.set_transcription_progress(None)
        if slider:
            slider.set_transcription_progress(None)
        # Stop hint rotation on Page 1
        if hasattr(self, '_hint_timer') and self._hint_timer is not None:
            try: self._hint_timer.stop()
            except Exception: pass
            self._hint_timer = None
        for _aref in ('_hint_anim_out', '_hint_anim_in'):
            _a = getattr(self, _aref, None)
            if _a is not None:
                try: _a.stop()
                except Exception: pass
            setattr(self, _aref, None)
        if hasattr(self, 'lbl_first_run_hint'):
            self.lbl_first_run_hint.hide()

        if hasattr(self, 'top_island'):
            self.top_island.set_error(str(err))
        self._set_live_transcription_lock(False)
        if hasattr(self, 'lbl_processing_status'):
            self.lbl_processing_status.setText(
                self.txt("status_error_prefix", "Error: {err}").replace("{err}", str(err))
            )

        from osdoc import log_error
        from gui.dialogs.msgbox import CustomMsgBox
        log_error(f"_on_analysis_error: {err}")

        # Restore Page 0 on error
        self.go_to_page(0)
        if hasattr(self, '_pre_analysis_panels_state'):
            l_vis, r_vis = self._pre_analysis_panels_state
            if hasattr(self, '_panel_left') and l_vis: self._panel_left.show()
            if hasattr(self, '_panel_right') and r_vis: self._panel_right.show()

        dlg = CustomMsgBox(self, self.txt("msg_analysis_failed", "Analysis Failed"), str(err), self.txt("btn_ok", "OK"))
        dlg.exec()

    def _on_analysis_finished(self, words_data, segments_data):
        if getattr(self, '_is_closing', False):
            return
        # Stop hint rotation
        if hasattr(self, '_hint_timer') and self._hint_timer is not None:
            try: self._hint_timer.stop()
            except Exception: pass
            self._hint_timer = None
        for _aref in ('_hint_anim_out', '_hint_anim_in'):
            _a = getattr(self, _aref, None)
            if _a is not None:
                try: _a.stop()
                except Exception: pass
            setattr(self, _aref, None)
        if hasattr(self, 'lbl_first_run_hint'):
            self.lbl_first_run_hint.hide()
            if hasattr(self, '_hint_opacity'):
                self._hint_opacity.setOpacity(0.0)

        if not words_data:
            self._set_live_transcription_lock(False)
            wf_tl = getattr(self, 'waveform_timeline', None) or getattr(getattr(self, 'audio_preview', None), 'waveform_timeline', None)
            slider = getattr(self, 'slider_seek', None) or getattr(getattr(self, 'audio_preview', None), 'slider_seek', None)
            if wf_tl:
                wf_tl.set_transcription_progress(None)
            if slider:
                slider.set_transcription_progress(None)
            if hasattr(self, 'top_island'):
                self.top_island.slide_out()
            if hasattr(self, 'btn_assemble'):
                self.btn_assemble.set_assemble_enabled(True)
            # Point 7 (Decision 3A): Clear localized "No speech detected" dialog instead of
            # contradictory "Analysis failed / Transcription process has finished".
            dlg = CustomMsgBox(
                self,
                self.txt("msg_no_speech_detected_title", "No speech detected"),
                self.txt(
                    "msg_no_speech_detected_desc",
                    "No spoken words were detected in this audio. Check that the selected audio track contains speech and is not muted, or use Fast Silence mode to cut pauses only.",
                ),
                self.txt("btn_ok", "OK"),
            )
            dlg.exec()
            # Reset UI to Page 0 and restore previous panel state
            self.go_to_page(0)
            if hasattr(self, '_pre_analysis_panels_state'):
                l_vis, r_vis = self._pre_analysis_panels_state
                if hasattr(self, '_panel_left') and l_vis: self._panel_left.show()
                if hasattr(self, '_panel_right') and r_vis: self._panel_right.show()
            return
            
        self.go_to_page(2)

        # Sync Silence Panel Auto-threshold toggle & computed P10/P85 readout with finished pipeline metadata
        if words_data and isinstance(words_data[0], dict) and hasattr(self, '_update_silence_auto_thresh_ui'):
            _meta_auto_mode = words_data[0].get('meta_silence_auto_mode')
            _meta_auto_db = words_data[0].get('meta_silence_auto_threshold_db')
            if _meta_auto_mode is None:
                _p_sil = self.engine.load_preferences() or {}
                _meta_auto_mode = bool(_p_sil.get('silence_auto_threshold', True))
            if hasattr(self, 'tgl_silence_auto_thresh'):
                self.tgl_silence_auto_thresh.blockSignals(True)
                self.tgl_silence_auto_thresh.setChecked(bool(_meta_auto_mode), animated=False)
                self.tgl_silence_auto_thresh.blockSignals(False)
            self._update_silence_auto_thresh_ui(bool(_meta_auto_mode), computed_db=_meta_auto_db)
        if hasattr(self, '_update_silence_container_state'):
            self._update_silence_container_state(animate=False)

        if hasattr(self, 'top_island'):
            self.top_island.set_completed(self.txt("msg_transcription_complete", "Transcription complete"))
            
        self._set_live_transcription_lock(False)
        
        if not (hasattr(self, '_panel_left') and self._panel_left.isVisible()):
            self._toggle_activity("script_analysis")
        if not (hasattr(self, '_panel_right') and self._panel_right.isVisible()):
            self._toggle_activity("main_panel")
        
        # Read selected timeline/tracks or files to format the new title
        is_file_source = getattr(self, 'current_source_type', 'resolve') == 'file'
        if is_file_source:
            file_paths = getattr(self.drop_zone_0, 'get_files', lambda: [])()
            selected_tl_name = os.path.basename(file_paths[0]) if file_paths else "File"
            if len(file_paths) > 1:
                selected_tl_name = f"{selected_tl_name} (+{len(file_paths)-1})"
            tracks_str = self.txt("lbl_file_mode_source", "File Mode")
        else:
            selected_tl = getattr(self, 'combo_tl_0', None)
            selected_tl_name = selected_tl.text() if selected_tl else ""
            selected_tracks_combo = getattr(self, 'combo_tr_0', None)
            
            if not selected_tracks_combo:
                tracks_str = self.txt("txt_all")
            else:
                tracks = list(selected_tracks_combo.selected_items)
                if not tracks or (len(tracks) == len(selected_tracks_combo.options_list)):
                    tracks_str = self.txt("txt_all")
                else:
                    tracks_str = ", ".join(sorted(tracks))

        # Activate the new title bar mode: [Project▾] [Transcript▾] [Edit▾] + centered source info
        self._title_bar.activate_transcription_mode()
        self._title_bar.set_source_info(selected_tl_name, tracks_str)
        
        # On macOS native title bar: update the OS window title and localized menu labels
        if platform.system() == "Darwin":
            base_title = config.TRANS[self.lang].get("title", config.APP_NAME)
            self.setWindowTitle(f"{base_title} - {selected_tl_name}" if selected_tl_name else base_title)
            if hasattr(self, '_mac_action_timeline'):
                self._mac_menu_project.menuAction().setVisible(True)
                self._mac_menu_transcript.menuAction().setVisible(True)
                self._mac_menu_source.menuAction().setVisible(True)
                self._mac_menu_edits.menuAction().setVisible(True)
                self._mac_action_timeline.setText(
                    self.txt("menu_timeline", "Timeline: {name}").format(name=selected_tl_name)
                )
                self._mac_action_track.setText(
                    self.txt("menu_track", "Track: {name}").format(name=tracks_str)
                )

        # ── CAPTURE SOURCE SNAPSHOT ──────────────────────────────────────────
        if is_file_source:
            file_paths = getattr(self.drop_zone_0, 'get_files', lambda: [])()
            prev_snap = getattr(self, '_transcription_source', None) or {}
            first_video_height = 0
            for ci in (getattr(self.engine, 'current_clips_info', None) or []):
                if isinstance(ci, dict) and ci.get("has_video") and ci.get("height"):
                    try:
                        first_video_height = int(ci.get("height") or 0)
                    except Exception:
                        first_video_height = 0
                    break
            if first_video_height <= 0:
                try:
                    first_video_height = int(prev_snap.get("first_video_height") or 0)
                except Exception:
                    first_video_height = 0
            self._transcription_source = {
                "source_type":    "file",
                "source_files":   file_paths,
                "timeline_name":  selected_tl_name,
                "track_names":    [],
                "track_indices":  [],
                "all_tracks":     True,
            }
            if first_video_height > 0:
                self._transcription_source["first_video_height"] = first_video_height
        else:
            all_tracks_available = list(selected_tracks_combo.options_list) if selected_tracks_combo else []
            selected_track_names = list(selected_tracks_combo.selected_items) if selected_tracks_combo else []
            track_indices = self._track_names_to_indices(selected_tl_name, selected_track_names)

            source_files = []
            try:
                if self.resolve_handler:
                    source_files = self.resolve_handler.get_timeline_source_files(selected_tl_name, track_indices)
            except Exception:
                pass

            self._transcription_source = {
                "source_type":    "resolve",
                "timeline_name":  selected_tl_name,
                "track_names":    selected_track_names,
                "track_indices":  track_indices,
                "all_tracks":     (not selected_track_names) or (len(selected_track_names) >= len(all_tracks_available)),
                "source_files":   source_files,
            }
        # Persist snapshot so it survives project export/import
        try:
            prefs = self.engine.load_preferences() or {}
            prefs["transcription_source"] = self._transcription_source
            self.engine.save_preferences(prefs)
        except Exception as _e:
            from osdoc import log_error as _log_error
            _log_error(f"Could not persist transcription_source: {_e}")

        # Decision 3A (E3): New analysis / Fast Silence projects default to Red (Violet) Remove ON,
        # while preserving any explicit auto-cut checkbox change made during live streaming.
        if not getattr(self, '_user_modified_auto_cut_during_stream', False):
            default_auto_cut = list(getattr(config, 'DEFAULT_SETTINGS', {}).get('auto_cut_colors', ['Violet']))
            self._apply_project_auto_cut_colors(default_auto_cut, refresh_preview=False)
        self._user_modified_auto_cut_during_stream = False

        self._populate_editor(words_data, segments_data)
        if not (words_data and isinstance(words_data[0], dict) and words_data[0].get("meta_audio_path")):
            self._refresh_cut_preview()
        
        if hasattr(self, 'w_track_options'):
            self.w_track_options.refresh_tracks()

        if is_file_source:
            snap_files = list((getattr(self, '_transcription_source', None) or {}).get("source_files") or [])
            has_ready_proxy = bool(
                getattr(self.engine, 'current_proxy_video_path', None)
                and os.path.isfile(self.engine.current_proxy_video_path)
            )
            if snap_files and not has_ready_proxy and not getattr(self, '_proxy_render_cancelled', False):
                self._maybe_start_background_proxy(snap_files)
        else:
            if hasattr(self.engine, 'resolve_handler') and self.engine.resolve_handler:
                snap = getattr(self, '_transcription_source', None)
                if isinstance(snap, dict) and snap.get("is_complex_video") is None:
                    try:
                        snap["is_complex_video"] = bool(
                            self.engine.resolve_handler.has_complex_timeline_video(selected_tl_name)
                        )
                    except Exception:
                        pass

        if hasattr(self, 'audio_preview'):
            self.audio_preview.check_audio_availability()

        # Clear live transcription progress boundary & unblock seek
        wf_tl = getattr(self, 'waveform_timeline', None) or getattr(getattr(self, 'audio_preview', None), 'waveform_timeline', None)
        slider = getattr(self, 'slider_seek', None) or getattr(getattr(self, 'audio_preview', None), 'slider_seek', None)
        if wf_tl:
            wf_tl.set_transcription_progress(None)
            if hasattr(self, '_current_clips_layout') and self._current_clips_layout:
                wf_tl.set_clips_layout(self._current_clips_layout)
            final_words_ref = (
                self.text_canvas.words_data
                if (hasattr(self, 'text_canvas') and self.text_canvas.words_data)
                else words_data
            )
            if final_words_ref:
                wf_tl.set_words_data(final_words_ref)
            wf_tl._needs_pixmap_rebuild = True
            wf_tl.update()
        if slider:
            slider.set_transcription_progress(None)
        
        # Load pre-calculated SBS cache if it exists (from initial transcript auto-compare)
        if getattr(self.engine, 'sbs_cache', None):
            self._sbs_last_script_hash = self.engine.sbs_cache.get('hash')
            if hasattr(self, 'text_canvas'):
                self.text_canvas.sbs_rows = self.engine.sbs_cache.get('rows', [])
            self.engine.sbs_cache = None
        
        if hasattr(self, '_transcription_start_time'):
            import time
            elapsed = int(time.time() - self._transcription_start_time)
            mins = elapsed // 60
            secs = elapsed % 60
            self._last_analysis_time_raw = f"{mins}:{secs:02d}"
            self.lbl_analysis_duration.setText(self.txt("txt_analyzed_in").replace("{time}", self._last_analysis_time_raw))
            self.lbl_analysis_duration.setVisible(True)
            if hasattr(self, 'p_main') and self.p_main:
                self.p_main.resizeEvent(None)

        # Check if DaVinci Resolve complex timeline video proxy should be generated in background
        self._maybe_start_resolve_timeline_proxy(selected_tl_name)


    # ------------------------------------------------------------------
    # Positioning
    # ------------------------------------------------------------------

    def _maximize_on_active_screen(self, show: bool = True):
        """
        Prepare 70% x 70% default normal geometry on the cursor's monitor,
        and maximize cleanly across Windows, Linux, and macOS.
        On macOS, first launch uses native desktop maximize (showMaximized(), no forced Fullscreen Space),
        and subsequent launches restore Fullscreen Space, Maximized, or saved custom window geometry.
        """
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        is_mac = (sys.platform == "darwin")
        default_ratio = 0.80 if is_mac else 0.70

        self.init_normal_geometry(
            saved_w=None,
            saved_h=None,
            screen=screen,
            ratio=default_ratio,
            min_w=config.S(640),
            min_h=config.S(460),
            apply_geometry=True,
            always_restore_default=False,
        )

        if is_mac:
            from PySide6.QtCore import QRect
            prefs = self.engine.load_preferences() or {}
            self._mac_saved_fullscreen = bool(prefs.get("mac_window_fullscreen", False))
            self._mac_saved_maximized = bool(prefs.get("mac_window_maximized", True))
            saved_geo = prefs.get("mac_window_geometry")
            if isinstance(saved_geo, (list, tuple)) and len(saved_geo) == 4:
                try:
                    gx, gy, gw, gh = [int(v) for v in saved_geo]
                    if gw >= config.S(640) and gh >= config.S(460):
                        cand = QRect(gx, gy, gw, gh)
                        target_scr = None
                        for s in QGuiApplication.screens():
                            if s.availableGeometry().intersects(cand):
                                target_scr = s
                                break
                        if target_scr is None:
                            target_scr = screen
                        if target_scr is not None:
                            sg = target_scr.availableGeometry()
                            w_clamped = min(gw, sg.width())
                            h_clamped = min(gh, sg.height())
                            x_clamped = max(sg.left(), min(gx, sg.left() + sg.width() - w_clamped))
                            y_clamped = max(sg.top(), min(gy, sg.top() + sg.height() - h_clamped))
                            clamped_rect = QRect(x_clamped, y_clamped, w_clamped, h_clamped)
                            self.setGeometry(clamped_rect)
                            self._default_normal_rect = clamped_rect
                            self._default_normal_size = clamped_rect.size()
                except Exception:
                    pass
            if show:
                self.show_initial_window()
        else:
            if show:
                self.showMaximized()

    def show_initial_window(self):
        """Shows the main window cleanly at startup (macOS: Fullscreen / desktop Maximized / saved rect; Win/Linux: Maximized)."""
        if sys.platform == "darwin":
            if getattr(self, "_mac_saved_fullscreen", False):
                self.show()
                QTimer.singleShot(50, self.showFullScreen)
            elif getattr(self, "_mac_saved_maximized", True):
                self.showMaximized()
            else:
                self.show()
        else:
            self.showMaximized()

    # ------------------------------------------------------------------
    # Action handlers (stubs - logic added in later stages)
    # ------------------------------------------------------------------

    def _on_clear_transcript(self):
        if not hasattr(self, 'text_canvas') or not self.text_canvas.words_data:
            return
            
        msg_box = CustomMsgBox(self, self.txt("msg_clear_title"), self.txt("msg_clear_desc"), self.txt("btn_yes"), self.txt("btn_no"))
        if msg_box.exec() == QDialog.Accepted:
            undo_action = {"type": "paint", "changes": {}}
            for w in self.text_canvas.words_data:
                if w.get('type') == 'silence':
                    continue
                has_inaud = bool(w.get('is_inaudible') or w.get('type') == 'inaudible')
                has_auto_base = bool(
                    w.get('is_filler') or w.get('_is_hallucination') or w.get('is_bad')
                )
                needs_suppress = (has_inaud or has_auto_base) and not w.get('overlay_suppressed', False)

                if (w.get('status') not in (None, 'normal') or w.get('manual_status') is not None or
                    w.get('algo_status') is not None or w.get('is_auto') or w.get('selected') or needs_suppress):

                    undo_action["changes"][w['id']] = {
                        'status': w.get('status'),
                        'manual_status': w.get('manual_status'),
                        'algo_status': w.get('algo_status'),
                        'is_auto': w.get('is_auto'),
                        'selected': w.get('selected'),
                        'overlay_suppressed': w.get('overlay_suppressed', False)
                    }
                    w['status'] = None
                    w['manual_status'] = None
                    w['algo_status'] = None
                    w['is_auto'] = False
                    w['selected'] = False
                    # INVARIANT (Point 8, Decision 4A): Clear All suppresses fillers, hallucinations,
                    # and inaudible overlays so every word genuinely clears to white (Undo-safe).
                    if has_inaud or has_auto_base:
                        w['overlay_suppressed'] = True

                    self._calculate_visual_layer(w)

            if hasattr(self, 'undo_manager') and undo_action["changes"]:
                self.undo_manager.push(undo_action)

            self.text_canvas.update()
            if hasattr(self, '_refresh_cut_preview'):
                self._refresh_cut_preview()
            elif hasattr(self, 'waveform_timeline') and self.waveform_timeline:
                self.waveform_timeline.set_words_data(self.text_canvas.words_data)

    def _on_add_custom_marker(self):
        dlg = self._get_settings_dialog()
        if hasattr(dlg, "open_section"):
            dlg.open_section("custom_markers")
        else:
            markers_label = dlg.txt("tab_custom_markers")
            for i in range(dlg.category_list.count()):
                if dlg.category_list.item(i).text() == markers_label:
                    dlg.stack.setCurrentIndex(i)
                    dlg.category_list.setCurrentRow(i)
                    break
        if hasattr(dlg, 'present'):
            dlg.present()
        else:
            dlg.show()
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()
        self._update_shortcut_enabled_states()

    def _build_marker_radio_buttons(self):
        # Clear layout
        while self.markers_layout.count():
            item = self.markers_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
                
        def style_rb(rb, color):
            ind_sz = config.S(15)
            ind_rad = max(2, ind_sz // 2)
            rb.setStyleSheet(f"""
                QRadioButton {{
                    color: {color};
                    font-size: {config.FS_PX(11)}px;
                    font-weight: bold;
                    background: transparent;
                    padding: {config.S(2)}px {config.S(5)}px;
                }}
                QRadioButton::indicator {{
                    width: {ind_sz}px; height: {ind_sz}px;
                    border-radius: {ind_rad}px;
                    border: 2px solid #555;
                    background: #1a1a1a;
                }}
                QRadioButton::indicator:checked {{
                    border: 2px solid #555;
                    background: qradialgradient(
                        cx:0.5, cy:0.5, radius:0.5,
                        fx:0.5, fy:0.5,
                        stop:0 {color},
                        stop:0.4 {color},
                        stop:0.5 #1a1a1a,
                        stop:1 #1a1a1a
                    );
                }}
            """)

        self.marker_btn_group = QButtonGroup(self)
        
        rb_red = MarqueeRadioButton(self.txt("rad_red_cut_filler"))
        rb_red.setProperty("status_id", "bad")
        style_rb(rb_red, config.WORD_BAD_BG)
        
        rb_blue = MarqueeRadioButton(self.txt("rad_blue_retake"))
        rb_blue.setProperty("status_id", "repeat")
        style_rb(rb_blue, config.WORD_REPEAT_BG)
        
        rb_green = MarqueeRadioButton(self.txt("rad_green_typo"))
        rb_green.setProperty("status_id", "typo")
        style_rb(rb_green, config.WORD_TYPO_BG)
        
        rb_eraser = MarqueeRadioButton(self.txt("rad_eraser_clear"))
        rb_eraser.setProperty("status_id", "eraser")
        ind_sz = config.S(15)
        ind_rad = max(2, ind_sz // 2)
        rb_eraser.setStyleSheet(f"""
            QRadioButton {{
                color: #aaaaaa; font-size: {config.FS_PX(11)}px; font-weight: bold;
                background: transparent;
                padding: {config.S(2)}px {config.S(5)}px;
            }}
            QRadioButton::indicator {{
                width: {ind_sz}px; height: {ind_sz}px;
                border-radius: {ind_rad}px;
                border: 2px solid #555;
                background: #1a1a1a;
            }}
            QRadioButton::indicator:checked {{
                border: 2px solid #555;
                background: qradialgradient(
                    cx:0.5, cy:0.5, radius:0.5,
                    fx:0.5, fy:0.5,
                    stop:0 #aaaaaa,
                    stop:0.4 #aaaaaa,
                    stop:0.5 #1a1a1a,
                    stop:1 #1a1a1a
                );
            }}
        """)
        
        for rb in (rb_red, rb_blue, rb_green):
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
            self.markers_layout.addWidget(rb)
            self.marker_btn_group.addButton(rb)
            
        custom_markers = self.engine.load_preferences().get('custom_markers', [])
        for cm in custom_markers:
            name, color = cm.get("name", ""), cm.get("color", "")
            if not name: continue
            # Translate the color name for display; keep English key in status_id
            translated_color = self.txt(f"resolve_color_{color.lower()}")
            # Format: TranslatedColor (Name)
            rb = MarqueeRadioButton(f"{translated_color} ({name})")
            rb.setProperty("status_id", f"custom_{color}")
            style_rb(rb, config.RESOLVE_COLORS_HEX.get(color, '#ffffff'))
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
            if color.lower() in ["green", "blue"]:
                rb.setEnabled(False)
                rb.setToolTip(self.txt("tooltip_disabled_davinci_colors"))
                style_rb(rb, '#666666')
            self.markers_layout.addWidget(rb)
            self.marker_btn_group.addButton(rb)

        rb_eraser.setCursor(Qt.CursorShape.PointingHandCursor)
        self.markers_layout.addWidget(rb_eraser)
        self.marker_btn_group.addButton(rb_eraser)
            
        self.rb_mark_bad       = rb_red
        self.rb_mark_repeat    = rb_blue
        self.rb_mark_typo      = rb_green
        self.rb_mark_inaudible = rb_eraser  # closest available; no dedicated inaudible radio
        rb_red.setChecked(True)

    def _setup_hardcoded_shortcuts(self):
        from PySide6.QtGui import QShortcut, QKeySequence
        
        # Export
        self.sc_export = QShortcut(QKeySequence.Save, self, context=Qt.ApplicationShortcut)
        self.sc_export.activated.connect(self._on_export_project)
        
        # Undo
        self.sc_undo = QShortcut(QKeySequence.Undo, self, context=Qt.ApplicationShortcut)
        self.sc_undo.activated.connect(self.undo_manager.undo)
        
        # Redo (OS Default)
        self.sc_redo = QShortcut(QKeySequence.Redo, self, context=Qt.ApplicationShortcut)
        self.sc_redo.activated.connect(self.undo_manager.redo)
        
        # Redo Explicit Overrides (ensures Ctrl+Y natively works on Linux even if OS wants Ctrl+Shift+Z)
        self.sc_redo_y = QShortcut(QKeySequence("Ctrl+Y"), self, context=Qt.ApplicationShortcut)
        self.sc_redo_y.activated.connect(self.undo_manager.redo)
        
        self.sc_redo_shift_z = QShortcut(QKeySequence("Ctrl+Shift+Z"), self, context=Qt.ApplicationShortcut)
        self.sc_redo_shift_z.activated.connect(self.undo_manager.redo)

        if getattr(self, '_is_mac', False):
            self.sc_mac_prefs = QShortcut(QKeySequence.Preferences, self, context=Qt.ApplicationShortcut)
            self.sc_mac_prefs.activated.connect(self._on_settings)
            self.sc_mac_min = QShortcut(QKeySequence("Ctrl+M"), self, context=Qt.ApplicationShortcut)
            self.sc_mac_min.activated.connect(self.showMinimized)

    def _apply_dynamic_shortcuts(self):
        """
        Build (or rebuilds) all dynamic QShortcuts from the saved preferences.
        Clears previously registered shortcuts first to avoid duplicates.
        'jump_to_word' and 'play_stop' are display-only and not registered.
        """
        from PySide6.QtGui import QShortcut, QKeySequence

        # Remove previously registered dynamic shortcuts
        for sc in getattr(self, '_active_shortcuts', []):
            try:
                sc.setEnabled(False)
                sc.setKey(QKeySequence())
                sc.setParent(None)
                sc.deleteLater()
            except RuntimeError:
                pass
        self._active_shortcuts = []
        self._editor_only_shortcuts = set()

        prefs = self.engine.load_preferences() or {}
        shortcuts = {**config.DEFAULT_SETTINGS.get('shortcuts', {}), **prefs.get('shortcuts', {})}

        # Keys that are informational only - never register as QShortcut
        DISPLAY_ONLY_KEYS = {'jump_to_word'}

        def _make(seq, slot, editor_only: bool = False):
            """Helper: register one QShortcut with ApplicationShortcut context."""
            if not seq or seq in ('', 'Ctrl+RMB'):
                return
            try:
                sc = QShortcut(QKeySequence(seq), self, context=Qt.ApplicationShortcut)
                sc.activated.connect(slot)
                self._active_shortcuts.append(sc)
                if editor_only:
                    self._editor_only_shortcuts.add(sc)
            except Exception:
                pass

        # search - open search overlay
        _make(shortcuts.get('search', 'Ctrl+F'), self.search_overlay.toggle_search)

        # open_settings - open settings dialog (default: Escape)
        # Note: Escape also closes search; handled by priority in event chain
        _make(shortcuts.get('open_settings', 'Escape'), self._on_settings)
        
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app and not getattr(self, '_focus_signal_connected', False):
            def _on_focus_changed(_old_w, _new_w):
                try:
                    self._update_shortcut_enabled_states()
                except (RuntimeError, AttributeError):
                    pass
            app.focusChanged.connect(_on_focus_changed)
            self._focus_signal_connected = True

        def safe_toggle_play():
            if self._is_input_widget():
                return
            if hasattr(self, 'audio_preview') and self.audio_preview.is_preview_active():
                self.audio_preview.toggle_play()

        def safe_shuttle_reverse():
            if self._is_input_widget():
                return
            if hasattr(self, 'audio_preview') and self.audio_preview.is_preview_active():
                self.audio_preview.shuttle_reverse()

        def safe_shuttle_stop():
            if self._is_input_widget():
                return
            if hasattr(self, 'audio_preview') and self.audio_preview.is_preview_active():
                self.audio_preview.shuttle_stop()

        def safe_shuttle_forward():
            if self._is_input_widget():
                return
            if hasattr(self, 'audio_preview') and self.audio_preview.is_preview_active():
                self.audio_preview.shuttle_forward()

        def safe_skip_backward():
            if self._is_input_widget():
                return
            if hasattr(self, 'audio_preview') and self.audio_preview.is_preview_active():
                self.audio_preview.skip_backward()

        def safe_skip_forward():
            if self._is_input_widget():
                return
            if hasattr(self, 'audio_preview') and self.audio_preview.is_preview_active():
                self.audio_preview.skip_forward()

        def _active_waveform():
            if self._is_input_widget():
                return None
            wt = getattr(self, 'waveform_timeline', None)
            if wt is not None and wt.isVisible() and getattr(wt, '_duration', 0.0) > 0:
                return wt
            return None

        def safe_timeline_zoom_in():
            wt = _active_waveform()
            if wt is not None:
                wt.zoom_in()

        def safe_timeline_zoom_out():
            wt = _active_waveform()
            if wt is not None:
                wt.zoom_out()

        def safe_timeline_zoom_fit():
            wt = _active_waveform()
            if wt is not None:
                wt.zoom_fit()

        def safe_timeline_prev_word():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_to_adjacent_word(-1)

        def safe_timeline_next_word():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_to_adjacent_word(1)

        def safe_timeline_home():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_to_start(sync_resolve=False)

        def safe_timeline_end():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_to_end(sync_resolve=False)

        def safe_timeline_playhead_to_cursor():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_playhead_to_cursor(sync_resolve=False)

        def safe_timeline_toggle_snap():
            if self._is_input_widget():
                return
            if not hasattr(self, '_stack') or self._stack.currentIndex() != 2:
                return
            ap = getattr(self, 'audio_preview', None)
            if ap is not None and hasattr(ap, 'btn_snap_magnet'):
                ap.btn_snap_magnet.setChecked(not ap.btn_snap_magnet.isChecked())
                ap.toggle_snap()
            else:
                wt = _active_waveform()
                if wt is not None:
                    wt.set_snap_enabled(not getattr(wt, '_snap_enabled', True))

        _make(shortcuts.get('play_stop', 'Space'), safe_toggle_play)
        _make(shortcuts.get('shuttle_reverse', 'J'), safe_shuttle_reverse)
        _make(shortcuts.get('shuttle_stop', 'K'), safe_shuttle_stop)
        _make(shortcuts.get('shuttle_forward', 'L'), safe_shuttle_forward)
        _make(shortcuts.get('skip_backward', 'Left'), safe_skip_backward)
        _make(shortcuts.get('skip_forward', 'Right'), safe_skip_forward)

        # Configurable DaVinci Resolve 1:1 Timeline Shortcuts
        sc_zoom_in = shortcuts.get('timeline_zoom_in', 'Ctrl+=')
        _make(sc_zoom_in, safe_timeline_zoom_in)
        if sc_zoom_in == 'Ctrl+=':
            _make('Ctrl++', safe_timeline_zoom_in)
        _make(shortcuts.get('timeline_zoom_out', 'Ctrl+-'), safe_timeline_zoom_out)
        _make(shortcuts.get('timeline_zoom_fit', 'Shift+Z'), safe_timeline_zoom_fit)
        # Note: timeline_playhead_to_cursor ('C') is handled dynamically in eventFilter for tap + hold-C
        _make(shortcuts.get('timeline_toggle_snap', 'N'), safe_timeline_toggle_snap, editor_only=True)
        _make(shortcuts.get('timeline_prev_word', ','), safe_timeline_prev_word)
        _make(shortcuts.get('timeline_next_word', '.'), safe_timeline_next_word)
        _make(shortcuts.get('timeline_go_start', 'Home'), safe_timeline_home)
        _make(shortcuts.get('timeline_go_end', 'End'), safe_timeline_end)

        # Marker shortcuts - click the corresponding radio button
        def _check_rb(rb):
            """Click (check) the given radio button if it exists."""
            def _do():
                if self._is_input_widget():
                    return
                try:
                    rb.setChecked(True)
                except RuntimeError:
                    pass
            return _do

        if hasattr(self, 'rb_mark_bad'):
            _make(shortcuts.get('mark_red', '1'),    _check_rb(self.rb_mark_bad))
        if hasattr(self, 'rb_mark_repeat'):
            _make(shortcuts.get('mark_blue', '2'),   _check_rb(self.rb_mark_repeat))
        if hasattr(self, 'rb_mark_typo'):
            _make(shortcuts.get('mark_green', '3'),  _check_rb(self.rb_mark_typo))
        if hasattr(self, 'rb_mark_inaudible'):
            _make(shortcuts.get('mark_eraser', '4'), _check_rb(self.rb_mark_inaudible))

        # Custom marker shortcuts - each registered key selects the matching radio button
        custom_markers = prefs.get('custom_markers', [])
        for cm in custom_markers:
            name  = cm.get('name', '')
            color = cm.get('color', '')
            if not name:
                continue
            s_key = f'custom_marker_{name}'
            seq   = shortcuts.get(s_key, '')
            if not seq:
                continue
            # Find the radio button with matching status_id
            target_status_id = f'custom_{color}'
            rb_target = None
            if hasattr(self, 'marker_btn_group'):
                for rb in self.marker_btn_group.buttons():
                    try:
                        if rb.property('status_id') == target_status_id \
                                and rb.text().endswith(f'({name})'):
                            rb_target = rb
                            break
                    except RuntimeError:
                        pass
            if rb_target is not None:
                _make(seq, _check_rb(rb_target))

        self._update_shortcut_enabled_states()


    def scroll_to_word_in_transcript(self, word_obj):
        """Locates word_obj in the transcript canvas, centers it vertically, and flashes an emerald halo."""
        canvas = getattr(self, 'text_canvas', None)
        if canvas is not None and hasattr(canvas, 'scroll_and_highlight_word'):
            return canvas.scroll_and_highlight_word(word_obj)
        return False

    def _on_settings(self):
        """Open independent Settings window cleanly (non-modal so Alt+Tab works freely)."""
        dlg = self._get_settings_dialog()
        if hasattr(dlg, 'present'):
            dlg.present()
        else:
            dlg.show()
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()
        self._update_shortcut_enabled_states()




    # ------------------------------------------------------------------
    # Page navigation
    # ------------------------------------------------------------------

    def go_to_page(self, index: int):
        """
        Switch the central QStackedWidget to *index*.
        """
        if index != 2:
            self._cancel_cursor_follow()
        self._stack.setCurrentIndex(index)
        if hasattr(self, 'top_island') and getattr(self.top_island, 'isVisible', lambda: False)():
            self.top_island._ensure_z_order()
        if index != 2:
            if hasattr(self, '_sidebar_left') and self._sidebar_left:
                self._sidebar_left.hide()
            if hasattr(self, '_sidebar_right') and self._sidebar_right:
                self._sidebar_right.hide()
            if hasattr(self, '_panel_left') and self._panel_left:
                self._panel_left.hide()
            if hasattr(self, '_panel_right') and self._panel_right:
                self._panel_right.hide()
            if hasattr(self, 'audio_preview') and self.audio_preview:
                self.audio_preview.hide()
            if hasattr(self, 'slider_seek') and self.slider_seek:
                self.slider_seek.hide()
            if hasattr(self, '_title_bar') and hasattr(self._title_bar, 'deactivate_transcription_mode'):
                self._title_bar.deactivate_transcription_mode()
            if getattr(self, '_is_mac', False):
                if hasattr(self, '_mac_menu_project'):
                    self._mac_menu_project.menuAction().setVisible(False)
                    self._mac_menu_transcript.menuAction().setVisible(False)
                    self._mac_menu_source.menuAction().setVisible(False)
                    self._mac_menu_edits.menuAction().setVisible(False)
        else:
            if hasattr(self, '_sidebar_left') and self._sidebar_left:
                self._sidebar_left.show()
            if hasattr(self, '_sidebar_right') and self._sidebar_right:
                self._sidebar_right.show()
            if hasattr(self, 'audio_preview') and self.audio_preview:
                self.audio_preview.check_audio_availability()
                self.audio_preview.update_seek_geometry()
            if hasattr(self, '_title_bar') and hasattr(self._title_bar, 'activate_transcription_mode'):
                if getattr(self, '_transcription_source', None):
                    self._title_bar.activate_transcription_mode()
            if hasattr(self, 'btn_assemble'):
                src = getattr(self, '_transcription_source', {}) or {}
                is_file = (src.get('source_type') == 'file') if src.get('source_type') else (getattr(self, 'current_source_type', 'resolve') == 'file')
                self.btn_assemble.set_export_mode(is_file)
                if hasattr(self, '_update_assembly_file_mode'):
                    self._update_assembly_file_mode(is_file)
            if getattr(self, '_is_mac', False):
                if hasattr(self, '_mac_menu_project'):
                    self._mac_menu_project.menuAction().setVisible(True)
                    self._mac_menu_transcript.menuAction().setVisible(True)
                    self._mac_menu_source.menuAction().setVisible(True)
                    self._mac_menu_edits.menuAction().setVisible(True)
        self._update_shortcut_enabled_states()

    # ------------------------------------------------------------------
    # Telemetry
    # ------------------------------------------------------------------

    def check_telemetry(self):
        """Show first-launch consent for new users or dedicated crash-report prompt for existing users."""
        opt_in = self.engine.os_doc.get_telemetry_pref("telemetry_opt_in")
        auto_crash = self.engine.os_doc.get_telemetry_pref("auto_crash_report")

        if opt_in is None:
            popup = TelemetryPopup(self.engine, parent=self)
            popup.exec()  # ApplicationModal - sets both telemetry and crash-report decisions
        else:
            if opt_in is True:
                self.engine.send_telemetry_ping("app_started")
            if auto_crash is None:
                dlg = CrashReportConsentDialog(self.engine, parent=self)
                dlg.exec()

        # Check if one-time milestone notice for 3.x -> 4.x migration is needed
        self.check_v4_migration_notice()

    def check_v4_migration_notice(self):
        """Show V4MigrationDialog once if upgrading from 3.x to 4.0.0 via legacy updater."""
        try:
            prefs = self.engine.load_preferences() or {}
            if prefs.get("v4_migration_notified", True):
                return

            dirs_to_check = [self.engine.os_doc.install_dir, os.path.dirname(self.engine.os_doc.install_dir)]
            for d in dirs_to_check:
                marker = os.path.join(d, ".v4_migration_notified")
                if os.path.isfile(marker):
                    self.engine.save_preferences({"v4_migration_notified": True})
                    return

            from gui.dialogs.v4_migration_dialog import V4MigrationDialog
            lang = prefs.get("gui_lang", "en")
            dlg = V4MigrationDialog(lang=lang, parent=self)
            dlg.exec()

            # Record that notice was shown and handled
            self.engine.save_preferences({"v4_migration_notified": True})
            for d in dirs_to_check:
                try:
                    with open(os.path.join(d, ".v4_migration_notified"), "w", encoding="utf-8") as f:
                        f.write("1\n")
                except Exception:
                    pass
        except Exception as e:
            from osdoc import log_error
            log_error(f"check_v4_migration_notice failed: {e}")

    def _open_update_dialog(self, latest_ver: str, gh_url: str, gl_url: str):
        """Open UpdateNotifyDialog manually (e.g. from settings version card)."""
        self._show_update_dialog(latest_ver, gh_url, gl_url)

    def _start_update_check(self):
        """Start background update-check thread.

        Always runs so the settings version card can display status.

        Behaviour based on prefs:
          auto_update_on_start=True  → silently download+apply update in background,
                                       then show a one-line restart notice.
                                       (NO os.execv, NO blocking, Resolve API intact)
          auto_check_updates=True    → show UpdateNotifyDialog popup.
          Both can be enabled simultaneously; auto-update fires first, popup is skipped.
        """
        try:
            prefs  = self.engine.load_preferences() or {}
            notify = bool(prefs.get('auto_check_updates', True))
            auto   = bool(prefs.get('auto_update_on_start', False))
            include_beta = bool(prefs.get('update_include_beta', False))

            if not notify:
                return

            self._update_thread = UpdateCheckThread(
                config.VERSION, include_beta=include_beta, parent=self
            )

            if auto:
                # Silent auto-update: no popup, no blocking, no os.execv
                self._update_thread.update_available.connect(self._do_silent_auto_update)
            else:
                self._update_thread.update_available.connect(self._show_update_dialog)

            self._update_thread.start()
        except Exception as e:
            from osdoc import log_error
            log_error(f"[UpdateCheck] Failed to start check thread: {e}")
            try:
                import traceback as _tb_upd
                from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                if is_technical_update_error(str(e)):
                    send_nonfatal_technical_report(
                        "Updater failure (startup check)",
                        str(e),
                        tb_text=_tb_upd.format_exc(),
                    )
            except Exception:
                pass

    def _do_silent_auto_update(self, latest_ver: str, gh_url: str, gl_url: str, release_notes: str = ""):
        """
        Run update script in a background daemon thread.
        No blocking on main thread → Resolve API connection stays alive.
        No os.execv → process is never replaced.
        On success: show a small non-modal notice asking user to restart.
        On failure: log only (no popup spam).
        """
        import os, sys, threading, subprocess, tempfile, urllib.request, ssl
        from osdoc import log_info, log_error
        from gui.utils import is_valid_qobj, safe_emit

        log_info(f"[AutoUpdate] Silent auto-update to {latest_ver} starting in background...")

        is_win      = self.engine.os_doc.is_win
        urls        = [UpdateNotifyDialog._UPDATE_SCRIPT, UpdateNotifyDialog._UPDATE_SCRIPT_GL]
        install_dir = getattr(self.engine.os_doc, 'install_dir', '')
        if hasattr(self.engine.os_doc, 'get_venv_python_path'):
            venv_py = self.engine.os_doc.get_venv_python_path()
        elif is_win:
            venv_py = os.path.join(install_dir, 'venv', 'Scripts', 'pythonw.exe')
            if not os.path.isfile(venv_py):
                venv_py = os.path.join(install_dir, 'venv', 'Scripts', 'python.exe')
        else:
            venv_py = os.path.join(install_dir, 'venv', 'bin', 'python3')
        if not os.path.isfile(venv_py):
            venv_py = sys.executable

        sp_kwargs = self.engine.os_doc.get_subprocess_kwargs() if hasattr(self.engine, 'os_doc') else {}
        if not sp_kwargs and is_win:
            sp_kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, 'STARTF_USESHOWWINDOW', 1)
            si.wShowWindow = getattr(subprocess, 'SW_HIDE', 0)
            sp_kwargs['startupinfo'] = si

        # Signal bridge - safe cross-thread UI callback
        class _Bridge(QObject):
            done = Signal(bool, str)
        _bridge = _Bridge(self)

        def _notify_done(success: bool, err: str) -> None:
            # INVARIANT (#032): Main window may close/destroy _bridge while silent update runs.
            if safe_emit(_bridge, _bridge.done, success, err):
                return
            if success:
                log_info(f"[AutoUpdate] Update to {latest_ver} applied silently (window closed).")
            else:
                log_error(f"[AutoUpdate] Silent update failed (window closed): {err}")

        def _on_done(success, err):
            if not is_valid_qobj(self) or getattr(self, "_is_closing", False):
                if success:
                    log_info(f"[AutoUpdate] Update to {latest_ver} applied silently (window closed).")
                else:
                    log_error(f"[AutoUpdate] Silent update failed (window closed): {err}")
                return
            if success:
                log_info(f"[AutoUpdate] Update to {latest_ver} applied silently. Restart to load new version.")
                # Store flag - settings card will show "restart to apply" when opened
                self._pending_update_ver = latest_ver
                self._show_auto_update_done(latest_ver)
            else:
                log_error(f"[AutoUpdate] Silent update failed: {err}")
                try:
                    from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                    if is_technical_update_error(err):
                        send_nonfatal_technical_report(
                            "Updater failure (silent)",
                            err,
                            extra_context={"target_version": latest_ver},
                        )
                except Exception:
                    pass

        _bridge.done.connect(_on_done)

        def _worker():
            tmp = None
            try:
                try:
                    import certifi
                    ctx = ssl.create_default_context(cafile=certifi.where())
                except Exception:
                    ctx = ssl.create_default_context()
                content = None
                for url in urls:
                    try:
                        with urllib.request.urlopen(url, timeout=20, context=ctx) as r:
                            content = r.read()
                        break
                    except Exception:
                        continue
                if not content:
                    _notify_done(False, "Could not download update script.")
                    return
                fd, tmp = tempfile.mkstemp(suffix='.py', prefix='bw_autoupd_')
                with os.fdopen(fd, 'wb') as fh:
                    fh.write(content)

                cmd = [venv_py, tmp]
                if install_dir:
                    cmd.extend(['--install-dir', install_dir])
                if latest_ver and str(latest_ver).strip():
                    cmd.extend(['--version', str(latest_ver).strip()])

                result = subprocess.run(
                    cmd, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    encoding='utf-8', errors='replace', timeout=600, **sp_kwargs
                )
                for line in (result.stdout or '').splitlines():
                    log_info(f'[AutoUpdate] {line}')
                _notify_done(result.returncode == 0,
                             f"Exit code {result.returncode}" if result.returncode != 0 else "")
            except subprocess.TimeoutExpired:
                _notify_done(False, "Timeout (>10 min)")
            except Exception as e:
                _notify_done(False, str(e))
            finally:
                if tmp:
                    try: os.remove(tmp)
                    except Exception: pass

        threading.Thread(target=_worker, daemon=True).start()

    def _show_auto_update_done(self, latest_ver: str):
        """Show a simple non-blocking message: update applied, please restart."""
        try:
            title = self.txt('update_notify_title')
            msg   = self.txt('update_notify_success')
            ok    = self.txt('btn_ok')
            CustomMsgBox(self, title, msg, ok).exec()
        except Exception as e:
            from osdoc import log_error
            log_error(f"[AutoUpdate] Could not show restart notice: {e}")

    def _show_update_dialog(self, latest_ver: str, gh_url: str, gl_url: str, release_notes: str = ""):
        """Show the UpdateNotifyDialog on the main (GUI) thread."""
        try:
            from gui.dialogs.update_dialog import is_prerelease_version
            is_win = self.engine.os_doc.is_win
            is_mac = getattr(self.engine.os_doc, 'is_mac', False)
            install_dir = self.engine.os_doc.install_dir
            is_pre = bool(getattr(getattr(self, '_update_thread', None), 'latest_is_prerelease', False)) or is_prerelease_version(latest_ver)
            ver_notes = list(getattr(getattr(self, '_update_thread', None), 'version_notes', None) or [])
            dlg = UpdateNotifyDialog(
                parent=self,
                lang=self.lang,
                current_ver=config.VERSION,
                latest_ver=latest_ver,
                gh_url=gh_url,
                gl_url=gl_url,
                is_win=is_win,
                is_mac=is_mac,
                install_dir=install_dir,
                release_notes=release_notes,
                is_prerelease=is_pre,
                version_notes=ver_notes or None,
            )
            dlg.exec()
        except Exception as e:
            from osdoc import log_error
            log_error(f"[UpdateCheck] Failed to show update dialog: {e}")

    # ------------------------------------------------------------------
    # Translation helper
    # ------------------------------------------------------------------

    def txt(self, key: str, default: str = None, **kwargs) -> str:
        return _txt(self.lang, key, default=default, **kwargs)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def closeEvent(self, event):
        # INVARIANT: If Settings is open with unsaved changes, prompt and block
        # closing BOTH Settings and MainWindow until the user resolves them.
        dlg = getattr(self, '_settings_dialog', None)
        if dlg is not None and dlg.isVisible() and hasattr(dlg, 'has_unsaved_changes') and dlg.has_unsaved_changes():
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()
            dlg.close()
            if dlg.isVisible():
                event.ignore()
                return

        msg_box = CustomMsgBox(self, self.txt('msg_quit_title'), self.txt('msg_quit_desc'), self.txt('btn_yes'), self.txt('btn_no'))
        if msg_box.exec() == QDialog.Accepted:
            self._is_closing = True
            # Persist macOS window fullscreen / maximized / normal geometry for next launch
            if sys.platform == "darwin" and hasattr(self, 'engine') and self.engine:
                try:
                    is_fs = bool(self.isFullScreen())
                    is_max = bool(self.isMaximized())
                    if not is_fs and not is_max:
                        scr = self.screen() or QGuiApplication.primaryScreen()
                        if scr is not None:
                            avail = scr.availableGeometry()
                            fg = self.frameGeometry()
                            if (
                                avail.height() > 0
                                and fg.height() >= avail.height() - 12
                                and fg.width() >= avail.width() - 240
                                and abs(fg.right() - avail.right()) <= 16
                            ):
                                is_max = True
                    save_payload = {
                        "mac_window_fullscreen": is_fs,
                        "mac_window_maximized": (not is_fs) and is_max,
                    }
                    if not is_fs and not is_max:
                        g = self.geometry()
                        if g.width() >= config.S(640) and g.height() >= config.S(460):
                            save_payload["mac_window_geometry"] = [g.x(), g.y(), g.width(), g.height()]
                    else:
                        ng = getattr(self, '_default_normal_rect', None) or self.normalGeometry()
                        if ng and ng.isValid() and ng.width() >= config.S(640) and ng.height() >= config.S(460):
                            save_payload["mac_window_geometry"] = [ng.x(), ng.y(), ng.width(), ng.height()]
                    self.engine.save_preferences(save_payload)
                except Exception:
                    pass

            for _tmr_attr in ('_bridge_watch_timer', '_settings_preload_timer', '_settings_preload_step_timer'):
                _tmr = getattr(self, _tmr_attr, None)
                if _tmr is not None:
                    try:
                        _tmr.stop()
                    except Exception:
                        pass

            # INVARIANT (#033): Mark AnalysisWorker cancelled/interrupted BEFORE terminating
            # engine subprocesses so AnalysisWorker never races on EOF and fires a false crash report.
            _aw_close = getattr(self, '_analysis_worker', None)
            if _aw_close is not None:
                try:
                    if hasattr(_aw_close, 'cancel'):
                        _aw_close.cancel()
                    _aw_close.requestInterruption()
                except Exception:
                    pass

            # Cancel any active engine subprocesses and Resolve Bridge polls next
            if hasattr(self, 'engine') and self.engine is not None:
                _cancel_eng = getattr(self.engine, 'request_cancel_analysis', None)
                if callable(_cancel_eng):
                    try:
                        _cancel_eng()
                    except Exception:
                        pass
                _rh_close = getattr(self.engine, 'resolve_handler', None)
                _bc_close = getattr(_rh_close, 'bridge_client', None) if _rh_close is not None else None
                if _bc_close is not None and hasattr(_bc_close, 'request_cancel'):
                    try:
                        _bc_close.request_cancel()
                    except Exception:
                        pass

            # Disconnect worker signals BEFORE joining so _RefWorker cannot spawn _TimelineWorker mid-shutdown
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                for _w_attr, _sig_names in (
                    ('_ref_worker', ('finished',)),
                    ('_timeline_worker', ('data_ready', 'finished')),
                    ('_track_worker', ('done', 'finished')),
                    ('_standalone_worker', ('done', 'finished')),
                    ('_analyze_thread', ('finished_ok', 'finished')),
                    ('_sbs_thread', ('finished_ok', 'finished')),
                ):
                    _w_obj = getattr(self, _w_attr, None)
                    if _w_obj is not None:
                        for _sn in _sig_names:
                            _sig_obj = getattr(_w_obj, _sn, None)
                            if _sig_obj is not None:
                                try:
                                    _sig_obj.disconnect()
                                except Exception:
                                    pass

            if getattr(self, 'engine', None) is not None and hasattr(self.engine, 'cancel_compare_subprocess'):
                try:
                    self.engine.cancel_compare_subprocess()
                except Exception:
                    pass

            # Cleanly cancel and join background QThreads so Qt never aborts on teardown (0xC0000409 / SIGABRT)
            # INVARIANT: _ref_worker must be joined BEFORE _timeline_worker.
            for _th_attr in (
                '_analysis_worker', '_proxy_worker', '_clips_probe_worker',
                '_resolve_proxy_worker', '_ref_worker', '_timeline_worker',
                '_track_worker', '_standalone_worker', '_analyze_thread', '_sbs_thread',
                '_import_worker', '_silence_detect_worker', '_assembly_thread',
            ):
                _th = getattr(self, _th_attr, None)
                if _th is not None:
                    try:
                        if _th.isRunning():
                            if hasattr(_th, 'cancel'):
                                _th.cancel()
                            _th.requestInterruption()
                            if not _th.wait(2000):
                                _th.terminate()
                                _th.wait(300)
                    except Exception:
                        pass
                    setattr(self, _th_attr, None)

            _ut = getattr(self, '_update_thread', None)
            if _ut is not None:
                try:
                    if _ut.isRunning():
                        _ut.requestInterruption()
                        if not _ut.wait(300):
                            pool = getattr(BadWordsGUI, '_detached_bg_threads', None)
                            if pool is None:
                                pool = []
                                BadWordsGUI._detached_bg_threads = pool
                            _ut.setParent(None)
                            pool.append(_ut)
                            _ut.finished.connect(lambda t=_ut, p=pool: p.remove(t) if t in p else None)
                except Exception:
                    pass
                self._update_thread = None

            for _rw in list(getattr(self, '_retiring_workers', []) or []):
                try:
                    if _rw is not None and _rw.isRunning():
                        if hasattr(_rw, 'cancel'):
                            _rw.cancel()
                        _rw.requestInterruption()
                        if not _rw.wait(800):
                            _rw.terminate()
                            _rw.wait(200)
                except Exception:
                    pass
            if hasattr(self, '_retiring_workers'):
                self._retiring_workers = []

            if getattr(self, '_settings_dialog', None) is not None:
                try:
                    if hasattr(self._settings_dialog, '_stop_background_tasks'):
                        self._settings_dialog._stop_background_tasks()
                    self._settings_dialog.hide()
                    self._settings_dialog.deleteLater()
                except Exception:
                    pass
                self._settings_dialog = None
            # Prevent crashes by unhooking global signals during teardown
            try:
                QApplication.instance().focusChanged.disconnect(self._on_app_focus_changed)
            except Exception:
                pass

            if hasattr(self, '_global_app_filter') and self._global_app_filter:
                QApplication.instance().removeEventFilter(self._global_app_filter)
                self._global_app_filter = None
            try:
                QApplication.instance().removeEventFilter(self)
            except Exception:
                pass

            # Detach QMediaPlayer before deleting session proxy files (Decision 2A: Windows file lock release)
            ap_close = getattr(self, 'audio_preview', None) or getattr(self, 'media_preview_bar', None)
            if ap_close is not None and hasattr(ap_close, 'detach_player'):
                ap_close.detach_player()
            for _p_path in list(getattr(self, '_session_generated_proxies', ()) or ()):
                self._delete_proxy_file_now(_p_path)
            cur_p = getattr(getattr(self, 'engine', None), 'current_proxy_video_path', None)
            if cur_p:
                self._delete_proxy_file_now(cur_p)

            # Write clean exit flag
            try:
                import os
                flag_path = os.path.join(self.engine.os_doc.get_autosave_dir(), '.clean_exit')
                with open(flag_path, 'w') as f:
                    f.write('ok')
            except Exception:
                pass
                
            if hasattr(self, '_dwm_cloak'):
                self._dwm_cloak(True)
            event.accept()
            if self.closeEvent_callback:
                self.closeEvent_callback()
        else:
            event.ignore()
