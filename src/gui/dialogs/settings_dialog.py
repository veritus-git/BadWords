#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: settings_dialog.py
ROLE: GUI Dialog
DESCRIPTION:
Modern card-based Settings window with 9 categories (modularized in settings_tabs/),
Brave-style ranked search, unified opacity dimming, and IDETooltip-only hover hints.
"""

import os
import sys

from PySide6.QtCore import (
    Qt, QPoint, QRect, QSize, QTimer, Signal, QObject, QVariantAnimation, QEasingCurve, QUrl, QEvent
)
from PySide6.QtGui import (
    QFont, QFontMetrics, QGuiApplication, QDesktopServices, QColor, QPixmap
)
from PySide6.QtWidgets import (
    QApplication, QDialog, QLabel, QPushButton, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QSizePolicy, QFrame, QScrollArea, QStackedWidget, QLineEdit,
    QButtonGroup, QTextEdit
)

import config
from gui.components.mixins import FramelessWindowMixin, _BaseMainWindow, _HAS_QFRAMELESS
from gui.components.titlebar import CustomTitleBar
from gui.widgets.buttons import (
    QPushButton, ToggleSwitch, ShortcutCaptureButton,
    MouseShortcutCaptureButton, CustomDropdown, SearchableDropdown,
    ReloadButton, CloseIconButton, SquareIconButton, CustomNumberInput,
    AssemblyModeSelector,
)
from gui.widgets.layouts import FlowLayout
from gui.widgets.sliders import JumpSlider
from gui.widgets.labels import QLabel
from gui.widgets.text_edits import WrappingPlaceholderTextEdit
from gui.widgets.delegates import MarqueeItemDelegate
from gui.utils import (
    _txt, _app_icon, _center_on_screen, get_svg_icon, create_info_icon,
    get_vector_pixmap, is_valid_qobj, safe_emit,
)
_is_valid_qobj = is_valid_qobj
from gui.vsync import track_window_screen

# Public facade exports kept on gui.dialogs.settings_dialog for 100% test/patch compatibility
from gui.dialogs.msgbox import CustomMsgBox
from gui.dialogs.update_dialog import UpdateCheckThread
from gui.dialogs.marker_dialog import MarkerDialog
from gui.dialogs.unsaved_changes_dialog import UnsavedChangesDialog
from gui.dialogs.overlay import MarkerDragZone, MarkerRowWidget
from gui.dialogs.settings_widgets import (
    SETTINGS_VIEWPORT_BG, SETTINGS_CARD_BG, SETTINGS_CARD_BORDER,
    SETTINGS_DIVIDER_COL, SETTINGS_INPUT_BG, SETTINGS_INPUT_BORDER,
    SVG_SHIELD, SVG_COFFEE, SVG_GRIP_DOTS, SVG_SEARCH_EMPTY, SVG_TRASH, SVG_CHEVRON_RIGHT,
    SVG_LOCAL_STATS,
    SettingsPageHeader, SettingsSectionLabel, SettingsRowWidget, SettingsCard,
    SettingsSearchBar, SearchResultCard, AttachmentThumbCard, SupportDropZone,
    ScreenshotPreviewDialog, save_clipboard_image_temp, scope_transparent,
    fold_accents, highlight_text_html, score_search_entry,
)
from gui.dialogs.settings_tabs import (
    _CACHED_FONT_FAMILIES,
    _MAX_SUPPORT_SCREENSHOTS,
    _get_system_font_families,
    _is_segmented_text,
    _is_continuous_text,
    _get_mouse_mode_from_text,
    _blend_hex,
    _IdeHoverTooltipFilter,
    GeneralTabMixin,
    AppearanceEditorTabsMixin,
    DaVinciTabMixin,
    ShortcutsMarkersTabsMixin,
    AIEngineTabMixin,
    SupportAboutTabsMixin,
    SettingsStateMixin,
    SettingsSearchMixin,
)


class _CenteredPageHost(QWidget):
    """Centers settings page content up to max_width when widened/maximized without latching minimumWidth."""

    def __init__(self, content: QWidget, max_width: int, parent=None):
        super().__init__(parent)
        self._content = content
        self._max_width = max(1, int(max_width))
        scope_transparent(self, border_none=False)
        self.setMinimumWidth(0)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        content.setParent(self)
        content.setMinimumWidth(0)
        content.setMaximumWidth(self._max_width)
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._lay.addWidget(content)

    def _sync_margins(self):
        avail_w = self.width()
        side_pad = max(0, (avail_w - self._max_width) // 2)
        cur = self._lay.contentsMargins()
        if cur.left() != side_pad or cur.right() != side_pad:
            self._lay.setContentsMargins(side_pad, 0, side_pad, 0)

    def minimumSizeHint(self) -> QSize:
        # Horizontal scrollbars are disabled on settings tabs, so never force width > viewport.
        sh = super().minimumSizeHint()
        return QSize(0, sh.height())

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_margins()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_margins()


class SettingsDialog(
    GeneralTabMixin,
    AppearanceEditorTabsMixin,
    DaVinciTabMixin,
    ShortcutsMarkersTabsMixin,
    AIEngineTabMixin,
    SupportAboutTabsMixin,
    SettingsStateMixin,
    SettingsSearchMixin,
    FramelessWindowMixin,
    _BaseMainWindow,
):
    """Settings Window - 1:1 top-level QMainWindow matching BadWordsGUI framing & titlebar.
    All I/O goes through engine.load_preferences / engine.save_preferences
    which delegate to osdoc's smart router.
    """

    finished = Signal(int)

    # Category tab indices (9 tabs; index 9 on stack is Search Results)
    TAB_GENERAL = 0
    TAB_APPEARANCE = 1
    TAB_EDITOR = 2
    TAB_DAVINCI = 3
    TAB_SHORTCUTS = 4
    TAB_MARKERS = 5
    TAB_AI_ENGINE = 6
    TAB_SUPPORT = 7
    TAB_ABOUT = 8
    STACK_SEARCH_IDX = 9

    # Fallback defaults (for revert buttons)
    DEFAULTS = {
        'model':              'large-v3',
        'view_mode':          'segmented',
        'offset':             0.133,
        'pad':                0.0,
        'editor_font_family': config.UI_FONT_NAME,
        'editor_font_size':   12,
        'editor_line_height': 7,
        'theme':              'dark',
        'always_on_top':      False,
        'hidden_panels':      [],
    }

    def _active_lang(self) -> str:
        os_doc = getattr(self.engine, "os_doc", None)
        if os_doc is not None and isinstance(getattr(os_doc, "settings", None), dict):
            return str(os_doc.settings.get("gui_lang", "en") or "en")
        prefs = self.engine.load_preferences() or {}
        return str(prefs.get("gui_lang", "en") or "en")

    def txt(self, key: str, default: str = None, **kwargs) -> str:
        return _txt(self._active_lang(), key, default=default, **kwargs)

    def _en(self, key: str, default: str = None, **kwargs) -> str:
        return _txt("en", key, default=default, **kwargs)

    def _get_main_window(self):
        return getattr(self, '_main_window', None) or self.parent()

    def _sync_native_always_on_top(self):
        """Ensures Win32 WS_EX_TOPMOST matches _always_on_top_active on open/show."""
        enable = bool(getattr(self, '_always_on_top_active', False))
        if not self.testAttribute(Qt.WA_WState_Created):
            return
        os_doc = getattr(getattr(self, 'engine', None), 'os_doc', None)
        if not os_doc:
            return
        try:
            win_id = int(self.winId())
            if not win_id:
                return
            if getattr(os_doc, 'is_win', False) and hasattr(os_doc, 'is_window_topmost'):
                if os_doc.is_window_topmost(win_id) != enable:
                    os_doc.set_always_on_top(win_id, enable)
            elif enable:
                os_doc.set_always_on_top(win_id, True)
        except Exception:
            pass

    def set_always_on_top_state(self, enable: bool):
        enable = bool(enable)
        self._always_on_top_active = enable
        native_ok = False
        os_doc = getattr(getattr(self, 'engine', None), 'os_doc', None)
        if not self.isVisible() and bool(self.windowFlags() & Qt.WindowStaysOnTopHint) != enable:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, enable)
        try:
            if self.testAttribute(Qt.WA_WState_Created) and os_doc:
                win_id = int(self.winId())
                if win_id:
                    native_ok = bool(os_doc.set_always_on_top(win_id, enable))
        except Exception:
            native_ok = False
        if (not native_ok or not self.isVisible()):
            if bool(self.windowFlags() & Qt.WindowStaysOnTopHint) != enable:
                was_visible = self.isVisible()
                reopen_max = was_visible and self._is_effectively_maximized()
                self.setWindowFlag(Qt.WindowStaysOnTopHint, enable)
                if was_visible:
                    if reopen_max:
                        self.showMaximized()
                    else:
                        self.show()
                if self.testAttribute(Qt.WA_WState_Created) and os_doc:
                    try:
                        os_doc.set_always_on_top(int(self.winId()), enable)
                    except Exception:
                        pass

    def __init__(self, engine, parent=None):
        # Independent top-level window (same Python process) for Alt+Tab & maximize/minimize support
        # INVARIANT: Never set Qt.Tool or call winId() in __init__ (prevents hidden Win11 startup micro-window flashes).
        super().__init__(None)
        self._main_window = parent
        self.engine = engine
        self._reopen_maximized = False
        self.setWindowTitle(self.txt("tool_settings"))
        self.frameless_init(is_popup=False, use_linux_csd_shadow=False)
        self.setWindowIcon(_app_icon())
        self.setMinimumSize(config.S(640), config.S(460))

        # Inherit always on top from main window using authoritative _always_on_top_active
        is_top = bool(
            parent and getattr(
                parent,
                '_always_on_top_active',
                bool(parent.windowFlags() & Qt.WindowStaysOnTopHint),
            )
        )
        self.set_always_on_top_state(is_top)

        self._search_entries = []
        self._temp_clipboard_images = []
        self._inflight_support_attachments = set()
        self._pending_shortcuts = {}
        self.destroyed.connect(self._make_temp_image_destroy_cleanup())
        prefs = self.engine.load_preferences() or {}

        self._build_dialog_chrome(prefs)

        init_w = config.SETTINGS_WINDOW_W
        init_h = config.SETTINGS_WINDOW_H
        _center_on_screen(self, init_w, init_h, reference_window=self._main_window)
        self.init_normal_geometry(
            saved_w=init_w,
            saved_h=init_h,
            screen=self.screen() or QGuiApplication.primaryScreen(),
            ratio=0.70,
            min_w=config.S(640),
            min_h=config.S(460),
            apply_geometry=False,
            always_restore_default=True,
        )

    def _build_dialog_chrome(self, prefs: dict):
        """Constructs or rebuilds the Settings dialog stylesheet, chrome, sidebar, and pages."""
        if not (getattr(self, '_is_mac', False) and self.isFullScreen()):
            self.setMinimumSize(config.S(640), config.S(460))

        # ── Global stylesheet (Option 1: Darker Margins + Elevated Cards) ─
        self.setStyleSheet(f"""
            QMainWindow {{ background-color: {SETTINGS_VIEWPORT_BG}; }}
            #MainInnerFrame {{
                background-color: {SETTINGS_VIEWPORT_BG};
                border: none;
            }}
            QPushButton {{
                padding: {config.S(6)}px {config.S(16)}px;
                outline: none;
            }}
            QLabel {{
                color: {config.FG_COLOR};
                font-family: "{config.UI_FONT_NAME}", "Ubuntu", sans-serif;
                font-size: {config.FS_PX(10)}px;
                background: transparent;
            }}
            QListWidget {{
                background-color: {config.SIDEBAR_BG};
                border: none;
                border-right: 1px solid {config.SEPARATOR_COL};
                outline: none;
                padding: {config.S(4)}px 0;
            }}
            QListWidget::item {{
                color: #b4b4b4;
                font-family: "{config.UI_FONT_NAME}", "Ubuntu", sans-serif;
                font-size: {config.FS_PX(10)}px;
                height: {config.S(35)}px;
                padding: 0px {config.S(16)}px;
                border-radius: 0px;
            }}
            QListWidget::item:selected,
            QListWidget::item:selected:active,
            QListWidget::item:selected:!active {{
                background-color: #2f3335;
                color: #ffffff;
                border-left: 2px solid {config.BTN_BG};
            }}
            QListWidget::item:focus {{ border: none; outline: none; }}
            QListWidget::item:hover:!selected {{
                background-color: #2c2c2c;
                color: #f0f0f0;
            }}
            QStackedWidget {{
                background-color: {SETTINGS_VIEWPORT_BG};
            }}
            QLineEdit, QTextEdit, QDoubleSpinBox, QSpinBox, QComboBox {{
                background-color: {SETTINGS_INPUT_BG};
                color: {config.INPUT_FG};
                border: 1px solid {SETTINGS_INPUT_BORDER};
                padding: {config.S(4)}px {config.S(8)}px;
                border-radius: {config.S(4)}px;
                outline: none;
            }}
            QLineEdit:focus, QTextEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {{
                border: 1px solid {config.BTN_BG};
                outline: none;
            }}
            QCheckBox {{
                color: {config.FG_COLOR};
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(10)}px;
                spacing: {config.S(8)}px;
            }}
            QPushButton#btn_apply {{
                background-color: {config.BTN_BG};
                color: white;
                border: none;
                border-radius: {config.S(4)}px;
                font-weight: bold;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(10)}px;
                padding: 0 {config.S(18)}px;
            }}
            QPushButton#btn_apply:hover {{ background-color: {config.BTN_ACTIVE}; }}
            QPushButton#btn_apply:pressed {{ background-color: #125c2f; }}
            QPushButton#btn_apply[saved="true"] {{
                background-color: #1a7a3e;
                color: #ffffff;
            }}
            QPushButton#btn_secondary {{
                background-color: transparent;
                color: #d4d4d4;
                border: 1px solid #4a4a4a;
                border-radius: {config.S(4)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
                padding: 0 {config.S(12)}px;
            }}
            QPushButton#btn_secondary:hover {{ background-color: #2c2f30; border-color: #777777; color: #ffffff; }}
            QPushButton#btn_ghost_sm {{
                background-color: transparent;
                color: #a8a8a8;
                border: 1px solid #3f3f3f;
                border-radius: {config.S(4)}px;
                font-family: "{config.UI_FONT_NAME}", sans-serif;
                font-size: {config.FS_PX(9.2)}px;
                padding: {config.S(4)}px {config.S(12)}px;
                text-align: center;
            }}
            QPushButton#btn_ghost_sm:hover {{ background-color: #2a2d2e; color: #ffffff; border-color: #666666; }}
            QPushButton#btn_ghost_sm:pressed {{ background-color: #1a1a1a; color: #aaaaaa; border-color: #444444; }}
            QPushButton#btn_ghost_sm:disabled {{ background-color: transparent; color: #555555; border-color: #2d2d2d; }}
            {config.scrollbar_qss(8, bg=SETTINGS_VIEWPORT_BG)}
        """)

        # ─────────────────────────────────────────────────────────────────
        # Root layout: 1:1 central QFrame matching BadWordsGUI (no CSD shadow)
        # ─────────────────────────────────────────────────────────────────
        self.inner_frame = QFrame(self)
        self.inner_frame.setObjectName("MainInnerFrame")
        self._root_frame = self.inner_frame
        self.setCentralWidget(self.inner_frame)

        outer_layout = QVBoxLayout(self.inner_frame)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        self._tb = CustomTitleBar(self, prefs.get("gui_lang", "en"), parent=self.inner_frame)
        self._title_bar = self._tb
        if _HAS_QFRAMELESS and getattr(self, '_is_win', False) and hasattr(self, 'setTitleBar'):
            self.setTitleBar(self._tb)
        self._tb.set_title(self.txt("tool_settings"))
        if getattr(self, '_is_mac', False):
            self._tb.setVisible(False)
            self._tb.setFixedHeight(0)
        outer_layout.addWidget(self._tb)

        root = QHBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        outer_layout.addLayout(root)

        # ── LEFT: Search bar + Category list ─────────────────────────────
        self.left_panel = QWidget()
        left_panel = self.left_panel
        left_panel.setObjectName("SettingsLeftPanel")
        left_panel.setFixedWidth(config.S(212))
        left_panel.setStyleSheet(f"""
            QWidget#SettingsLeftPanel {{
                background-color: {config.SIDEBAR_BG};
                border-right: 1px solid #353535;
            }}
            QListWidget {{
                border-right: none;
            }}
        """)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(config.S(10), config.S(10), config.S(10), config.S(10))
        left_layout.setSpacing(config.S(8))

        # Modern custom search bar (zero ugly system clear icon) + 180ms input debounce
        self._search_debounce_timer = QTimer(self)
        self._search_debounce_timer.setSingleShot(True)
        self._search_debounce_timer.setInterval(180)
        self._search_debounce_timer.timeout.connect(self._execute_pending_search)

        self.search_edit = SettingsSearchBar(self.txt("search_settings_placeholder"), parent=left_panel)
        self.search_edit.textChanged.connect(self._on_search_query_changed)
        self.search_edit.returnPressed.connect(self._execute_pending_search)
        left_layout.addWidget(self.search_edit)

        self.category_list = QListWidget()
        self.category_list.setFocusPolicy(Qt.NoFocus)
        self.category_list.setSpacing(0)
        self.category_list.setFont(config.make_font(config.UI_FONT_NAME, 10))
        self.category_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._marquee_delegate = MarqueeItemDelegate(self.category_list, padding=config.S(14), row_height=config.S(35))
        self.category_list.setItemDelegate(self._marquee_delegate)
        left_layout.addWidget(self.category_list, 1)

        root.addWidget(left_panel)

        # ── RIGHT: stacked pages + bottom bar ────────────────────────────
        right_layout = QVBoxLayout()
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        root.addLayout(right_layout, 1)

        self.stack = QStackedWidget()
        right_layout.addWidget(self.stack, 1)

        self.w_footer = QWidget()
        self.w_footer.setObjectName("SettingsFooterBar")
        self.w_footer.setStyleSheet("QWidget#SettingsFooterBar { background-color: #202020; }")
        l_footer = QVBoxLayout(self.w_footer)
        l_footer.setContentsMargins(0, 0, 0, 0)
        l_footer.setSpacing(0)

        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("background: #323232; max-height: 1px; border: none;")
        l_footer.addWidget(sep)

        btn_bar = QHBoxLayout()
        btn_bar.setContentsMargins(config.S(16), config.S(10), config.S(16), config.S(12))
        btn_bar.setSpacing(config.S(8))

        btn_bar.addStretch()

        self.btn_restore = QPushButton(self.txt("btn_restore_defaults"))
        self.btn_restore.setObjectName("btn_secondary")
        self.btn_restore.setMinimumWidth(config.S(90))
        self.btn_restore.setFixedHeight(config.S(30))
        self.btn_restore.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.btn_restore.setCursor(Qt.PointingHandCursor)
        self.btn_restore.clicked.connect(self._restore_all_defaults)
        btn_bar.addWidget(self.btn_restore)

        self.btn_close = QPushButton(self.txt("btn_close"))
        self.btn_close.setObjectName("btn_secondary")
        self.btn_close.setMinimumWidth(config.S(84))
        self.btn_close.setFixedHeight(config.S(30))
        self.btn_close.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.close)
        btn_bar.addWidget(self.btn_close)

        self.btn_apply = QPushButton(self.txt("btn_apply"))
        self.btn_apply.setObjectName("btn_apply")
        self.btn_apply.setMinimumWidth(config.S(84))
        self.btn_apply.setFixedHeight(config.S(30))
        self.btn_apply.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.btn_apply.setCursor(Qt.PointingHandCursor)
        self.btn_apply.clicked.connect(self._apply_settings)
        btn_bar.addWidget(self.btn_apply)

        l_footer.addLayout(btn_bar)
        right_layout.addWidget(self.w_footer)

        self._build_ui()

    def _schedule_live_ui_scale(self, mode: str, pct: int | None):
        """Schedules live UI rescale on next tick so active slider mouse handlers unwind cleanly."""
        QTimer.singleShot(
            0,
            lambda m=mode, p=pct: self._apply_live_ui_scale(m, p) if _is_valid_qobj(self) else None,
        )

    def _apply_live_ui_scale(self, mode: str, pct: int | None):
        """Applies new UI scaling factor immediately without restarting process or dropping Resolve IPC."""
        if getattr(self, '_rebuilding_scale', False):
            return
        main_win = self._get_main_window()
        scr = self.screen() or (main_win.screen() if main_win else None) or QGuiApplication.primaryScreen()
        config.apply_ui_scaling(mode=mode, pct=pct, screen=scr)

        app = QApplication.instance()
        if app is not None:
            app.setFont(
                config.make_font(
                    config.UI_FONT_NAME,
                    config.BASE_FONT_PT,
                    weight=QFont.Weight.Normal,
                )
            )

        if getattr(self, '_is_mac', False):
            was_fs = bool(self.isFullScreen())
            self.rebuild_ui_for_scale()
            if main_win is not None and hasattr(main_win, 'rebuild_ui_for_scale'):
                if was_fs:
                    # Defer off-Space MainWindow rebuild (which recreates native QVideoWidget)
                    # until Settings closes so macOS never switches Spaces away from Settings.
                    main_win._pending_scale_rebuild = True
                else:
                    main_win.rebuild_ui_for_scale()
            def _keep_mac_settings_focus():
                if not _is_valid_qobj(self):
                    return
                try:
                    if not self.isVisible():
                        return
                    self.raise_()
                    self.activateWindow()
                except RuntimeError:
                    pass
            QTimer.singleShot(0, _keep_mac_settings_focus)
            return

        if main_win is not None and hasattr(main_win, 'rebuild_ui_for_scale'):
            main_win.rebuild_ui_for_scale()

        self.rebuild_ui_for_scale()

    def sync_auto_os_scale_display(self, os_pct: int):
        """Refreshes the live Auto-mode scale indicator when moving across mixed-DPI screens."""
        if getattr(self, '_ui_scale_mode', 'auto') != 'auto':
            return
        self._updating_scale_slider = True
        try:
            if hasattr(self, 'slider_ui_scale') and self.slider_ui_scale is not None:
                self.slider_ui_scale.setValue(max(config.UI_SCALE_MIN, min(config.UI_SCALE_MAX, int(os_pct))))
            if hasattr(self, '_refresh_scale_label') and callable(self._refresh_scale_label):
                self._refresh_scale_label(int(os_pct), True)
        except RuntimeError:
            pass
        finally:
            self._updating_scale_slider = False

    def rebuild_ui_for_scale(self):
        """Cleanly rebuilds all Settings widgets/fonts at current SCALE_FACTOR preserving state & active tab."""
        if getattr(self, '_rebuilding_scale', False):
            return
        self._rebuilding_scale = True
        was_visible = self.isVisible()
        self.setUpdatesEnabled(False)
        try:
            saved_state = self._get_current_state_dict()
            saved_initial = dict(getattr(self, '_initial_state', {}) or {})
            saved_initial['ui_scale_mode'] = saved_state.get('ui_scale_mode', 'auto')
            saved_initial['ui_scale_pct'] = saved_state.get('ui_scale_pct', config.UI_SCALE_PERCENT)

            saved_tab = self.category_list.currentRow() if hasattr(self, 'category_list') else 0
            saved_search = self.search_edit.text() if hasattr(self, 'search_edit') else ''
            saved_basic = getattr(self, '_is_basic_mode', True)
            saved_support = {
                'email': self._safe_get('input_support_email', '', 'text'),
                'title': self._safe_get('input_support_title', '', 'text'),
                'body': self._safe_get('input_support_body', '', 'toPlainText'),
                'category': self._safe_get('combo_support_category', '', 'currentText'),
                'attachments': list(getattr(self, 'support_attachments', [])),
            }

            old_central = self.takeCentralWidget()

            # Clean up stale hover tooltip filters bound to old_central widgets before rebuilding chrome
            old_filters = list(getattr(self, "_ide_tooltip_filters", []) or [])
            self._ide_tooltip_filters = []
            seen_tt = getattr(self, "_ide_tt_bound_ids", None)
            if seen_tt is not None:
                seen_tt.clear()
            for flt in old_filters:
                try:
                    tmr = getattr(flt, "_timer", None)
                    if tmr is not None:
                        tmr.stop()
                except Exception:
                    pass
                try:
                    flt.deleteLater()
                except Exception:
                    pass

            build_prefs = dict(self.engine.load_preferences() or {})
            build_prefs['settings_view_mode'] = 'basic' if saved_basic else 'advanced'
            self._build_dialog_chrome(build_prefs)

            if old_central is not None:
                # Stop any running animations/timers inside old_central before deferred deletion
                try:
                    from PySide6.QtCore import QAbstractAnimation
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
                except Exception:
                    pass
                # Keep old_central hidden & parented until deleteLater() - never call setParent(None),
                # which converts a child widget into a top-level window on macOS Desktop Space.
                old_central.hide()
                old_central.deleteLater()

            if hasattr(self, 'category_list'):
                for i in range(self.category_list.count()):
                    self._ensure_page_built(i)

            self._restore_state_dict(saved_state)
            self._set_view_mode('basic' if saved_basic else 'advanced')

            if hasattr(self, 'category_list') and 0 <= saved_tab < self.category_list.count():
                self.category_list.setCurrentRow(saved_tab)
            if saved_search and hasattr(self, 'search_edit'):
                self.search_edit.setText(saved_search)
                self._execute_pending_search()

            try:
                if hasattr(self, 'input_support_email'):
                    self.input_support_email.setText(saved_support['email'])
                if hasattr(self, 'input_support_title'):
                    self.input_support_title.setText(saved_support['title'])
                if hasattr(self, 'input_support_body'):
                    self.input_support_body.setPlainText(saved_support['body'])
                if hasattr(self, 'combo_support_category') and saved_support['category']:
                    self.combo_support_category.setText(saved_support['category'])
                self.support_attachments = list(saved_support['attachments'])
                if hasattr(self, '_render_attachments_fn') and callable(self._render_attachments_fn):
                    self._render_attachments_fn()
            except Exception:
                pass

            self._initial_state = saved_initial
            self._default_normal_size = QSize(config.SETTINGS_WINDOW_W, config.SETTINGS_WINDOW_H)

            if not self._is_effectively_maximized():
                scr = self.screen() or QGuiApplication.primaryScreen()
                avail = scr.availableGeometry() if scr else QRect(0, 0, 1280, 800)
                new_w = max(config.S(640), min(config.SETTINGS_WINDOW_W, avail.width() - 16))
                new_h = max(config.S(460), min(config.SETTINGS_WINDOW_H, avail.height() - 16))
                cx, cy = self.geometry().center().x(), self.geometry().center().y()
                nx = max(avail.left(), min(cx - new_w // 2, avail.right() - new_w + 1))
                ny = max(avail.top(), min(cy - new_h // 2, avail.bottom() - new_h + 1))
                self.setGeometry(nx, ny, new_w, new_h)

            if hasattr(self, '_ensure_border_overlay'):
                self._ensure_border_overlay()
            self._update_responsive_layout()
        finally:
            self.setUpdatesEnabled(True)
            if self.layout():
                self.layout().activate()
            if was_visible:
                self.repaint()
            self._rebuilding_scale = False

    def _compute_ideal_sidebar_width(self) -> int:
        min_w = config.S(212)
        max_w = config.S(320)
        if not hasattr(self, 'category_list'):
            return min_w
        count = self.category_list.count()
        if count <= 0:
            return min_w
        cache_key = (count, config.SCALE_FACTOR, getattr(self, '_lang', ''))
        cached = getattr(self, '_ideal_sidebar_w_cache', None)
        if cached and cached[0] == cache_key:
            return cached[1]
        fm = QFontMetrics(self.category_list.font())
        longest = 0
        for i in range(count):
            it = self.category_list.item(i)
            if it is not None and not it.isHidden():
                longest = max(longest, fm.horizontalAdvance(it.text()))
        res = min_w if longest <= 0 else max(min_w, min(max_w, longest + config.S(64)))
        self._ideal_sidebar_w_cache = (cache_key, res)
        return res

    def _update_responsive_layout(self):
        if not hasattr(self, 'left_panel') or self.left_panel is None:
            return
        min_w = config.S(212)
        ideal_w = self._compute_ideal_sidebar_width()
        if self.isMaximized() or self.isFullScreen() or self.width() >= config.S(960):
            target_w = ideal_w
        elif self.width() <= config.SETTINGS_WINDOW_W:
            target_w = min_w
        else:
            span = max(1, config.S(960) - config.SETTINGS_WINDOW_W)
            t = min(1.0, max(0.0, (self.width() - config.SETTINGS_WINDOW_W) / float(span)))
            target_w = int(round(min_w + (ideal_w - min_w) * t))
        if self.left_panel.width() != target_w:
            self.left_panel.setFixedWidth(target_w)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_responsive_layout()

    def _get_info_icon(self, info_key):
        main_win = self._get_main_window()
        tip_widget = getattr(main_win, 'shared_tooltip', None) if main_win else None
        return create_info_icon(
            info_key,
            txt_fn=self.txt if hasattr(self, 'txt') else None,
            tooltip_widget=tip_widget,
            parent=self,
        )

    def _open_external_url(self, url: str):
        QDesktopServices.openUrl(QUrl(url))

    def _open_local_path(self, path: str):
        from engine.support_service import open_local_path_cross_platform
        os_doc = getattr(getattr(self, 'engine', None), 'os_doc', None)
        open_local_path_cross_platform(
            path,
            is_win=getattr(os_doc, 'is_win', None),
            is_mac=getattr(os_doc, 'is_mac', None),
            qt_open_fn=lambda p: bool(QDesktopServices.openUrl(QUrl.fromLocalFile(p))),
        )

    def open_section(self, section_id: str):
        """Navigates cleanly to a named section or tab and highlights it when applicable."""
        if hasattr(self, "search_edit") and self.search_edit.text().strip():
            self.search_edit.clear()
        self._ensure_all_pages_built()
        simple_tabs = {
            "general": self.TAB_GENERAL,
            "appearance": self.TAB_APPEARANCE,
            "editor": self.TAB_EDITOR,
            "davinci": self.TAB_DAVINCI,
            "ai_engine": self.TAB_AI_ENGINE,
        }
        if section_id in simple_tabs:
            tab_idx = simple_tabs[section_id]
            self.category_list.setCurrentRow(tab_idx)
            self.stack.setCurrentIndex(tab_idx)
            self.w_footer.show()
            return
        if section_id == "custom_markers":
            self.category_list.setCurrentRow(self.TAB_MARKERS)
            self.stack.setCurrentIndex(self.TAB_MARKERS)
            self.w_footer.show()
            if getattr(self, "markers_card", None) is not None:
                self._navigate_to_target(self.TAB_MARKERS, self.markers_card)
        elif section_id == "resolve_proxy":
            self.category_list.setCurrentRow(self.TAB_DAVINCI)
            self.stack.setCurrentIndex(self.TAB_DAVINCI)
            self.w_footer.show()
            target_w = getattr(self, "_row_resolve_proxy", None)
            if target_w is not None:
                self._navigate_to_target(self.TAB_DAVINCI, target_w)
        elif section_id == "file_proxy":
            self.category_list.setCurrentRow(self.TAB_GENERAL)
            self.stack.setCurrentIndex(self.TAB_GENERAL)
            self.w_footer.show()
            target_w = getattr(self, "_row_file_mode_proxy", None)
            if target_w is not None:
                self._navigate_to_target(self.TAB_GENERAL, target_w)
        elif section_id == "shortcuts":
            self._navigate_to_target(self.TAB_SHORTCUTS, getattr(self, "_sc_markers_card", None))
        elif section_id == "support":
            self.category_list.setCurrentRow(self.TAB_SUPPORT)
            self.stack.setCurrentIndex(self.TAB_SUPPORT)
            self.w_footer.hide()
        elif section_id == "about":
            self.category_list.setCurrentRow(self.TAB_ABOUT)
            self.stack.setCurrentIndex(self.TAB_ABOUT)
            self.w_footer.show()
            if hasattr(self, "_refresh_usage_stats_ui"):
                self._refresh_usage_stats_ui()

    def _set_view_mode(self, mode):
        prev_updates = self.updatesEnabled()
        if prev_updates:
            self.setUpdatesEnabled(False)
        try:
            self.engine.save_preferences({'settings_view_mode': mode})
            if hasattr(self, '_initial_state'):
                self._initial_state['settings_view_mode'] = mode
                for k, def_v in config.DEFAULT_SETTINGS.items():
                    if k not in self._initial_state:
                        self._initial_state[k] = def_v

            self._is_basic_mode = (mode == 'basic')

            if hasattr(self, 'btn_view_basic') and hasattr(self, 'btn_view_advanced'):
                if self._is_basic_mode:
                    self.btn_view_basic.setStyleSheet(self.active_btn_style)
                    self.btn_view_advanced.setStyleSheet(self.inactive_btn_style)
                else:
                    self.btn_view_basic.setStyleSheet(self.inactive_btn_style)
                    self.btn_view_advanced.setStyleSheet(self.active_btn_style)

            if hasattr(self, '_advanced_widgets'):
                for w in self._advanced_widgets:
                    if w:
                        w.setVisible(not self._is_basic_mode)
            self._update_responsive_layout()
        finally:
            self.setUpdatesEnabled(prev_updates)

    def setVisible(self, visible: bool):
        if visible and getattr(self, '_reopen_maximized', False):
            self._reopen_maximized = False
            self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowMaximized)
        super().setVisible(visible)

    def present(self):
        """Shows SettingsDialog cleanly, preserving maximized/fullscreen state across platforms."""
        if getattr(self, '_is_mac', False):
            main_is_fs = bool(self._main_window and getattr(self._main_window, 'isFullScreen', lambda: False)())
            is_top = bool(self.windowFlags() & Qt.WindowStaysOnTopHint)
            if main_is_fs and not is_top:
                self._reopen_maximized = False
                self.show()
                if not self.isFullScreen():
                    self.showFullScreen()
            else:
                if getattr(self, '_reopen_maximized', False) or self.isMaximized():
                    self._reopen_maximized = False
                    self.showMaximized()
                else:
                    if self.isFullScreen():
                        self.showNormal()
                    self.show()
                    if self.isMinimized():
                        self.showNormal()
            self.raise_()
            self.activateWindow()
            return

        if getattr(self, '_reopen_maximized', False) or self.isMaximized():
            self._reopen_maximized = False
            self.showMaximized()
        else:
            self.show()
            if self.isMinimized():
                self.showNormal()
        self.raise_()
        self.activateWindow()

    def _reset_hidden_maximized_state(self):
        """Clears cached Qt/Win32 maximized state while hidden so next maximized open recomputes clean client bounds."""
        if self.isVisible() or getattr(self, '_is_mac', False):
            return
        try:
            if self.windowState() & Qt.WindowMaximized:
                self.setWindowState(self.windowState() & ~Qt.WindowMaximized)
        except Exception:
            pass
        if getattr(self, '_is_win', False) and self.testAttribute(Qt.WA_WState_Created):
            try:
                from gui.components.mixins import _get_win32_apis
                user32, _, _ = _get_win32_apis()
                hwnd = int(self.winId())
                if hwnd:
                    GWL_STYLE = -16
                    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
                    if style & 0x01000000:  # WS_MAXIMIZE
                        user32.SetWindowLongW(hwnd, GWL_STYLE, style & ~0x01000000)
                    target_size = getattr(self, '_default_normal_size', None) or QSize(config.SETTINGS_WINDOW_W, config.SETTINGS_WINDOW_H)
                    w = max(config.S(640), int(target_size.width()))
                    h = max(config.S(460), int(target_size.height()))
                    scr = self.screen() or QApplication.primaryScreen()
                    if scr:
                        avail = scr.availableGeometry()
                        x = avail.x() + max(0, (avail.width() - w) // 2)
                        y = avail.y() + max(0, (avail.height() - h) // 2)
                    else:
                        x, y = 100, 100
                    user32.SetWindowPos(hwnd, None, x, y, w, h, 0x0004 | 0x0010 | 0x0020)
            except Exception:
                pass

    def _post_show_layout_sync(self):
        if not self.isVisible():
            return
        self._update_responsive_layout()
        self._update_border_overlay()
        self._update_grips()
        self._refresh_max_state()
        if getattr(self, '_is_win', False) and self.testAttribute(Qt.WA_WState_Created):
            try:
                hwnd = int(self.winId())
                if hwnd:
                    self._enforce_win_dwm_attributes(hwnd, include_extend=True)
            except Exception:
                pass

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_native_always_on_top()
        track_window_screen(self)
        self._ensure_screen_scale_tracking()
        # INVARIANT: Never build all 9 tabs synchronously inside showEvent; build only the active
        # tab immediately and build remaining tabs incrementally (1 per event-loop tick) so opening
        # Settings never freezes the GUI thread (>15 ms).
        if hasattr(self, '_ensure_page_built') and hasattr(self, 'category_list'):
            cur_row = max(0, int(self.category_list.currentRow()))
            self._ensure_page_built(cur_row)
        self._start_incremental_page_build()
        self._update_responsive_layout()
        self._refresh_max_state()
        tb = getattr(self, '_title_bar', getattr(self, '_tb', None))
        if tb:
            for btn_name in ('btn_close', 'btn_max', 'btn_min'):
                btn = getattr(tb, btn_name, None)
                if btn and hasattr(btn, 'reset_state'):
                    btn.reset_state()

        self._initial_state = self._get_current_state_dict()
        if hasattr(self, "_sync_multilingual_fallback_visibility"):
            try:
                self._sync_multilingual_fallback_visibility()
            except Exception:
                pass
        if hasattr(self, "_refresh_usage_stats_ui"):
            self._refresh_usage_stats_ui()
        if hasattr(self, "_refresh_project_library_usage"):
            self._refresh_project_library_usage()
        if getattr(self, '_ver_check_pending_on_show', False):
            self._ver_check_pending_on_show = False
            if hasattr(self, '_sync_ver_card_state') and hasattr(self, 'tgl_auto_check_updates'):
                self._sync_ver_card_state(bool(self.tgl_auto_check_updates.isChecked()))
        QTimer.singleShot(0, lambda: self._post_show_layout_sync() if _is_valid_qobj(self) else None)
        self.raise_()
        self.activateWindow()

    def _ensure_screen_scale_tracking(self):
        """Hooks windowHandle().screenChanged on SettingsDialog for multi-DPI screen transitions."""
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
            self._screen_scale_timer.timeout.connect(self._on_settings_screen_settled)

        def _schedule(_=None):
            if hasattr(self, '_screen_scale_timer') and self._screen_scale_timer is not None:
                self._screen_scale_timer.start()

        handle.screenChanged.connect(lambda _s: _schedule())

    def _on_settings_screen_settled(self):
        main_win = self._get_main_window()
        if main_win is not None and hasattr(main_win, '_on_screen_scale_settled'):
            main_win._on_screen_scale_settled()
            return
        scr = (self.windowHandle().screen() if self.windowHandle() else None) or self.screen()
        if scr is None:
            return
        mode = getattr(self, '_ui_scale_mode', 'auto')
        old_factor = config.SCALE_FACTOR
        old_os = config.OS_SCALE_PERCENT
        new_os = config.detect_os_scale_pct(scr)
        pct = self._safe_get('slider_ui_scale', new_os, 'value')
        config.apply_ui_scaling(mode=mode, pct=(None if mode == 'auto' else pct), screen=scr)
        if abs(config.SCALE_FACTOR - old_factor) >= 0.01:
            self.rebuild_ui_for_scale()
        elif mode == 'auto' and new_os != old_os:
            self.sync_auto_os_scale_display(new_os)

    def _build_ui(self):
        prev_updates = self.updatesEnabled()
        if prev_updates:
            self.setUpdatesEnabled(False)
        try:
            self._advanced_widgets = []
            self._search_entries = []
            self.category_list.clear()
            while self.stack.count() > 0:
                w = self.stack.widget(0)
                self.stack.removeWidget(w)
                w.deleteLater()

            prefs = self.engine.load_preferences() or {}
            view_mode = prefs.get('settings_view_mode', 'basic')
            self._is_basic_mode = (view_mode == 'basic')

            self.current_custom_markers = list(prefs.get('custom_markers', []))
            default_sc = dict(getattr(config, 'DEFAULT_SETTINGS', {}).get('shortcuts', {}))
            saved_sc = prefs.get('shortcuts', {}) or {}
            self._pending_shortcuts = {k: saved_sc.get(k, v) for k, v in default_sc.items()}
            for m in self.current_custom_markers:
                m_name = m.get('name', '')
                if m_name:
                    sk = f'custom_marker_{m_name}'
                    self._pending_shortcuts[sk] = saved_sc.get(sk, '')

            self.category_list.addItem(self.txt("tab_general"))         # 0
            self.category_list.addItem(self.txt("tab_appearance"))      # 1
            self.category_list.addItem(self.txt("tab_editor"))          # 2
            self.category_list.addItem(self.txt("tab_davinci"))         # 3
            self.category_list.addItem(self.txt("tab_shortcuts"))       # 4
            self.category_list.addItem(self.txt("tab_custom_markers"))  # 5
            self.category_list.addItem(self.txt("tab_ai_engine"))       # 6
            self.category_list.addItem(self.txt("tab_support"))         # 7
            self.category_list.addItem(self.txt("tab_about"))           # 8

            self.revert_funcs = []

            for _ in range(self.category_list.count()):
                scroll = QScrollArea()
                scroll.setObjectName("SettingsTabScroll")
                scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
                scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QFrame.NoFrame)
                scroll.setStyleSheet(f"QScrollArea#SettingsTabScroll {{ background-color: {SETTINGS_VIEWPORT_BG}; border: none; }}")
                if scroll.viewport():
                    scroll.viewport().setObjectName("SettingsScrollViewport")
                    scroll.viewport().setStyleSheet(f"#SettingsScrollViewport {{ background-color: {SETTINGS_VIEWPORT_BG}; }}")
                self.stack.addWidget(scroll)

            # Dedicated Search Results page at stack index STACK_SEARCH_IDX (9)
            self._search_scroll = QScrollArea()
            self._search_scroll.setObjectName("SettingsSearchScroll")
            self._search_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            self._search_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self._search_scroll.setWidgetResizable(True)
            self._search_scroll.setFrameShape(QFrame.NoFrame)
            self._search_scroll.setStyleSheet(f"QScrollArea#SettingsSearchScroll {{ background-color: {SETTINGS_VIEWPORT_BG}; border: none; }}")
            if self._search_scroll.viewport():
                self._search_scroll.viewport().setObjectName("SettingsSearchViewport")
                self._search_scroll.viewport().setStyleSheet(f"#SettingsSearchViewport {{ background-color: {SETTINGS_VIEWPORT_BG}; }}")

            self._search_results_container = QWidget()
            scope_transparent(self._search_results_container, border_none=False)
            self._search_results_layout = QVBoxLayout(self._search_results_container)
            self._search_results_layout.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
            self._search_results_layout.setSpacing(config.S(8))
            self._search_scroll.setWidget(_CenteredPageHost(self._search_results_container, config.S(660), parent=self._search_scroll))
            self.stack.addWidget(self._search_scroll)

            self._built_pages = set()

            def _ensure_page_built(idx):
                if idx not in self._built_pages and 0 <= idx < self.category_list.count():
                    self._build_page(idx)
                    self._built_pages.add(idx)

            self._ensure_page_built = _ensure_page_built

            def _ensure_all_pages_built():
                for i in range(self.category_list.count()):
                    self._ensure_page_built(i)

            self._ensure_all_pages_built = _ensure_all_pages_built

            # Lazy-load: build page 0 immediately so dialog opens without blocking,
            # then build remaining pages 1..N incrementally (one per tick) via QTimer.
            self._ensure_page_built(0)

            def _build_next_pending_page():
                if not hasattr(self, '_built_pages') or not hasattr(self, 'category_list'):
                    return
                total = self.category_list.count()
                for idx in range(1, total):
                    if idx not in self._built_pages:
                        self._ensure_page_built(idx)
                        break
                if len(self._built_pages) < total:
                    tmr = getattr(self, '_bg_build_timer', None)
                    if tmr is not None and self.isVisible():
                        tmr.start()

            def _start_incremental_page_build():
                total = self.category_list.count() if hasattr(self, 'category_list') else 0
                if len(getattr(self, '_built_pages', set())) >= total:
                    return
                tmr = getattr(self, '_bg_build_timer', None)
                if tmr is None:
                    tmr = QTimer(self)
                    tmr.setSingleShot(True)
                    tmr.setInterval(16)
                    tmr.timeout.connect(_build_next_pending_page)
                    self._bg_build_timer = tmr
                if not tmr.isActive():
                    tmr.start()

            self._start_incremental_page_build = _start_incremental_page_build

            if hasattr(self, '_advanced_widgets'):
                for w in self._advanced_widgets:
                    if w:
                        w.setVisible(not self._is_basic_mode)

            def _on_tab_changed(idx):
                if hasattr(self, 'search_edit') and self.search_edit.text().strip():
                    self.search_edit.clear()
                self._ensure_page_built(idx)
                self.stack.setCurrentIndex(idx)
                self._sync_footer_for_page(idx)
                if idx == self.TAB_ABOUT and hasattr(self, '_refresh_usage_stats_ui'):
                    self._refresh_usage_stats_ui()

            def _on_cat_clicked(item):
                if hasattr(self, 'search_edit') and self.search_edit.text().strip():
                    row = self.category_list.row(item)
                    self.search_edit.clear()
                    if 0 <= row < self.category_list.count():
                        self._ensure_page_built(row)
                        self.stack.setCurrentIndex(row)
                        self._sync_footer_for_page(row)
                        if row == self.TAB_ABOUT and hasattr(self, '_refresh_usage_stats_ui'):
                            self._refresh_usage_stats_ui()

            self.category_list.currentRowChanged.connect(_on_tab_changed)
            self.category_list.itemClicked.connect(_on_cat_clicked)

            self.category_list.setCurrentRow(0)
            self._initial_state = self._get_current_state_dict()
        finally:
            self.setUpdatesEnabled(prev_updates)

    def _add_card_row(
        self,
        card: SettingsCard,
        label_key: str,
        widget: QWidget,
        default_val,
        setter_func,
        info_key: str = None,
        is_advanced: bool = False,
        add_divider_above: bool = True,
        min_widget_w: int = None,
        max_widget_w: int = None,
        section_key: str = "",
        tab_key: str = "",
        options_keys: list[str] = None,
        options_static: list[str] = None,
        keywords_en: str = "",
        show_revert: bool = True,
    ) -> SettingsRowWidget:
        """
        Adds a uniform option row inside *card* with left label, consistent right-aligned
        control + optional (i) info icon immediately left of control + optional revert button,
        optional hairline divider above, and search registration.
        """
        divider = None
        if add_divider_above and card._lay.count() > 0:
            divider = card.add_divider()

        row_frame = SettingsRowWidget(card)
        hl = QHBoxLayout(row_frame)
        hl.setContentsMargins(config.S(16), config.S(11), config.S(14), config.S(11))
        hl.setSpacing(config.S(12))

        label_text = self.txt(label_key)
        lbl = QLabel(label_text, row_frame)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color: #e4e4e4; font-size: {config.FS_PX(10)}px; background: transparent; border: none;")
        row_frame._title_lbl = lbl
        hl.addWidget(lbl, 1)

        container = QWidget(row_frame)
        scope_transparent(container)
        ctrl_lay = QHBoxLayout(container)
        ctrl_lay.setContentsMargins(0, 0, 0, 0)
        has_toggle = (
            isinstance(widget, ToggleSwitch)
            or widget.findChild(ToggleSwitch) is not None
            or isinstance(widget, AssemblyModeSelector)
            or widget.findChild(AssemblyModeSelector) is not None
        )
        ctrl_lay.setSpacing(config.S(8) if has_toggle else config.S(6))
        ctrl_lay.setAlignment((Qt.AlignVCenter | Qt.AlignRight) if has_toggle else Qt.AlignVCenter)

        info_btn = None
        if info_key:
            info_btn = self._get_info_icon(info_key)
            ctrl_lay.addWidget(info_btn)

        if not has_toggle:
            if min_widget_w is None and max_widget_w is None:
                _w_min = config.S(120)
                _w_max = config.S(220)
            else:
                _w_min = min_widget_w if min_widget_w is not None else config.S(120)
                _w_max = max_widget_w if max_widget_w is not None else config.S(220)
            widget.setMinimumWidth(_w_min)
            widget.setMaximumWidth(_w_max)
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        else:
            widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        ctrl_lay.addWidget(widget, 0 if has_toggle else 1)

        btn_rev = None
        if show_revert:
            btn_rev = ReloadButton(size=28, parent=container)
            btn_rev.setToolTip(self.txt("tt_revert_to_default"))
            self._bind_ide_tooltip(btn_rev)
            btn_rev.clicked.connect(lambda _c=False, s=setter_func, d=default_val: s(d))
            ctrl_lay.addWidget(btn_rev)
            self.revert_funcs.append(lambda d=default_val, s=setter_func: s(d))

        if not has_toggle:
            # Keep every non-toggle control aligned to the same right column width at normal scales
            # while allowing graceful shrink down to _w_min on narrow/scaled viewports (zero overflow).
            _spacing = config.S(6)
            _extra_w = (info_btn.width() + _spacing if info_btn is not None else 0) + (btn_rev.width() + _spacing if btn_rev is not None else 0)
            container.setMinimumWidth(_w_min + _extra_w)
            container.setMaximumWidth(_w_max + _extra_w)
            container.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            hl.addWidget(container, 10)
        else:
            hl.addWidget(container, 0)
        card._lay.addWidget(row_frame)

        curr_page_idx = getattr(self, '_current_building_page_idx', 0)
        self._register_search_entry(
            page_idx=curr_page_idx,
            widget=row_frame,
            title_key=label_key,
            desc_key=info_key or "",
            section_key=section_key,
            tab_key=tab_key,
            is_advanced=is_advanced,
            options_keys=options_keys,
            options_static=options_static,
            keywords_en=keywords_en,
        )

        if is_advanced:
            self._advanced_widgets.append(row_frame)
            if divider is not None:
                self._advanced_widgets.append(divider)
            if getattr(self, '_is_basic_mode', True):
                row_frame.setVisible(False)
                if divider is not None:
                    divider.setVisible(False)

        row_frame._label_widget = lbl
        row_frame._ctrl_container = container
        row_frame._divider_widget = divider
        row_frame._revert_btn = btn_rev
        row_frame._info_btn = info_btn
        return row_frame

    def _apply_rows_dim_opacity(self, row_specs, val: float, bg_hex: str = SETTINGS_CARD_BG):
        """Unified opacity dimming helper (no QGraphicsOpacityEffect) for dependent Settings rows.

        Each item in *row_specs* is (row_attr, lbl_attr, ctrl_attr, mode) where mode is
        'block' (control uses set_opacity while remaining click-blocked via set_blocked) or
        'disable' (control toggles setEnabled plus set_opacity, e.g. CustomDropdown).
        """
        v = float(val)
        is_translucent = (v < 0.9)
        for spec in row_specs:
            row_attr, lbl_attr, ctrl_attr = spec[0], spec[1], spec[2]
            mode = spec[3] if len(spec) > 3 else 'block'
            row_w = getattr(self, row_attr, None) if row_attr else None
            if row_w is not None:
                ctrl_c = getattr(row_w, '_ctrl_container', row_w)
                if ctrl_c is not row_w and ctrl_c.testAttribute(Qt.WA_TransparentForMouseEvents) != is_translucent:
                    ctrl_c.setAttribute(Qt.WA_TransparentForMouseEvents, is_translucent)
                rev_btn = getattr(row_w, '_revert_btn', None)
                if rev_btn is not None:
                    if rev_btn.isEnabled() == is_translucent:
                        rev_btn.setEnabled(not is_translucent)
                    if hasattr(rev_btn, 'set_opacity'):
                        rev_btn.set_opacity(v)
                info_btn = getattr(row_w, '_info_btn', None)
                if info_btn is not None:
                    if hasattr(info_btn, 'set_opacity'):
                        info_btn.set_opacity(v)
                    elif hasattr(info_btn, 'set_dimmed'):
                        info_btn.set_dimmed(is_translucent)
                    else:
                        info_btn.setStyleSheet(
                            f"color: {_blend_hex('#8a8a8a', bg_hex, v)}; background: transparent; border: none;"
                        )
            lbl_w = getattr(self, lbl_attr, None) if lbl_attr else (
                getattr(row_w, '_label_widget', None) if row_w is not None else None
            )
            if lbl_w is not None:
                lbl_w.setStyleSheet(
                    f"font-size: {config.FS_PX(10)}px; color: {_blend_hex('#e4e4e4', bg_hex, v)}; "
                    f"background: transparent; border: none;"
                )
                if lbl_w.testAttribute(Qt.WA_TransparentForMouseEvents) != is_translucent:
                    lbl_w.setAttribute(Qt.WA_TransparentForMouseEvents, is_translucent)
            ctrl_w = getattr(self, ctrl_attr, None) if ctrl_attr else None
            if ctrl_w is not None:
                if mode == 'disable':
                    if ctrl_w.isEnabled() == is_translucent:
                        ctrl_w.setEnabled(not is_translucent)
                elif mode == 'transparent':
                    if ctrl_w.testAttribute(Qt.WA_TransparentForMouseEvents) != is_translucent:
                        ctrl_w.setAttribute(Qt.WA_TransparentForMouseEvents, is_translucent)
                if hasattr(ctrl_w, 'set_opacity'):
                    ctrl_w.set_opacity(v)

    def _bind_ide_tooltip(self, widget, text_getter=None, anchor=None):
        """Suppresses native OS QToolTip on *widget* and routes hover/ToolTip events to IDETooltip.

        # INVARIANT: BadWords uses IDETooltip only; never show native OS white QToolTip popups.
        """
        if widget is None:
            return None
        getter = text_getter if text_getter is not None else (lambda w=widget: w.toolTip() if _is_valid_qobj(w) else "")
        flt = _IdeHoverTooltipFilter(self, getter, anchor_widget=anchor)
        widget._bw_tooltip_managed = True
        widget.setAttribute(Qt.WA_AlwaysShowToolTips, True)
        widget.installEventFilter(flt)
        filters = getattr(self, "_ide_tooltip_filters", None)
        if filters is None:
            filters = []
            self._ide_tooltip_filters = filters
        filters.append(flt)
        seen = getattr(self, "_ide_tt_bound_ids", None)
        if seen is None:
            seen = set()
            self._ide_tt_bound_ids = seen
        seen.add(id(widget))
        return flt

    def _suppress_native_tooltips_under(self, root_widget):
        """Installs the IDETooltip filter on every descendant with a non-empty toolTip()."""
        if root_widget is None:
            return
        seen = getattr(self, "_ide_tt_bound_ids", None)
        if seen is None:
            seen = set()
            self._ide_tt_bound_ids = seen
        candidates = [root_widget] + list(root_widget.findChildren(QWidget))
        for w in candidates:
            wid = id(w)
            if wid in seen:
                continue
            try:
                if w.toolTip():
                    self._bind_ide_tooltip(w)
                    seen.add(wid)
            except RuntimeError:
                pass

    def _build_page(self, idx):
        if idx < 0 or idx >= self.category_list.count():
            return
        scroll = self.stack.widget(idx)
        prefs = self.engine.load_preferences() or {}

        mapping = {
            self.TAB_GENERAL: 'general',
            self.TAB_APPEARANCE: 'appearance',
            self.TAB_EDITOR: 'editor',
            self.TAB_DAVINCI: 'davinci',
            self.TAB_SHORTCUTS: 'shortcuts',
            self.TAB_MARKERS: 'custom_markers',
            self.TAB_AI_ENGINE: 'ai_engine',
            self.TAB_SUPPORT: 'support',
            self.TAB_ABOUT: 'about',
        }
        page_name = mapping.get(idx)
        if not page_name:
            return
        method = getattr(self, f"_build_page_{page_name}", None)
        if method:
            page_widget = method(prefs)
            if page_widget:
                self._suppress_native_tooltips_under(page_widget)
                max_content_w = config.S(660)
                scroll.setWidget(_CenteredPageHost(page_widget, max_content_w, parent=scroll))

    def _macos_close_native_window(self):
        """Closes the underlying Cocoa NSWindow natively so Fullscreen/Stage Manager never leaves a ghost or black Space."""
        if not getattr(self, '_is_mac', False):
            return
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return
        if QGuiApplication.instance() is not None and QGuiApplication.platformName().lower() != "cocoa":
            return
        if not self.testAttribute(Qt.WA_WState_Created):
            return
        try:
            import ctypes
            import ctypes.util
            objc_path = ctypes.util.find_library('objc')
            if not objc_path:
                return
            objc = ctypes.cdll.LoadLibrary(objc_path)
            objc.sel_registerName.restype = ctypes.c_void_p
            objc.sel_registerName.argtypes = [ctypes.c_char_p]

            win_id = int(self.winId())
            if not win_id:
                return
            view = ctypes.c_void_p(win_id)
            sel_window = objc.sel_registerName(b"window")
            msg_window = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
            nswindow = msg_window(view, sel_window) or view
            if not nswindow:
                return

            sel_set_rel = objc.sel_registerName(b"setReleasedWhenClosed:")
            msg_set_rel = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool))
            msg_set_rel(nswindow, sel_set_rel, False)

            sel_close = objc.sel_registerName(b"close")
            msg_close = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p))
            msg_close(nswindow, sel_close)
        except Exception:
            pass

    def _schedule_pending_audio_device_rebind(self):
        pend_dev = getattr(self, '_pending_audio_device_rebind', None)
        if pend_dev is None:
            return
        self._pending_audio_device_rebind = None
        mw = self._get_main_window()
        ap = getattr(mw, 'audio_preview', None) if mw is not None else None
        if ap is None:
            return
        def _apply_after_close(preview=ap, dev=pend_dev):
            if _is_valid_qobj(preview):
                try:
                    preview.apply_audio_output_device(dev, force_rebind=True)
                except Exception:
                    pass
        QTimer.singleShot(0, _apply_after_close)

    def _finish_close(self, result: int = 0):
        # INVARIANT: On macOS, SettingsDialog must close via native Cocoa [nsWindow close]
        # + deleteLater() (never hide() + setWindowState(), which leaves an empty gray ghost
        # or strands Cocoa on a black Fullscreen Space).
        self._stop_background_tasks()
        if getattr(self, '_is_mac', False):
            if getattr(self, '_mac_closed', False):
                return
            self._mac_closed = True
            mw = getattr(self, '_main_window', None)
            if mw is not None and getattr(mw, '_settings_dialog', None) is self:
                mw._settings_dialog = None
            self.finished.emit(result)
            self._macos_close_native_window()
            self.hide()
            self.deleteLater()
            self._schedule_pending_audio_device_rebind()
            if mw is not None:
                def _refocus_main(target=mw):
                    if not _is_valid_qobj(target):
                        return
                    try:
                        target.raise_()
                        target.activateWindow()
                    except RuntimeError:
                        pass
                QTimer.singleShot(60, _refocus_main)
            return

        was_max = bool(self._is_effectively_maximized())
        self._reopen_maximized = was_max
        if hasattr(self, '_dwm_cloak'):
            self._dwm_cloak(True)
        self.hide()
        if was_max:
            self._reset_hidden_maximized_state()
        self.finished.emit(result)
        self._schedule_pending_audio_device_rebind()

    def accept(self):
        self._finish_close(1)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if hasattr(self, 'search_edit') and self.search_edit.text().strip():
                self.search_edit.clear()
                return
            self.close()
            return
        super().keyPressEvent(event)

    def _make_temp_image_destroy_cleanup(self):
        """Returns a QObject.destroyed callback cleaning non-in-flight temp screenshots on real destruction."""
        temps = self._temp_clipboard_images
        inflight = self._inflight_support_attachments

        def _cleanup(_obj=None):
            if not temps:
                return
            remaining = [p for p in list(temps) if p not in inflight]
            if not remaining:
                return
            try:
                from engine.support_service import cleanup_temp_files
                cleanup_temp_files(remaining)
            except Exception:
                pass
            for p in remaining:
                while p in temps:
                    temps.remove(p)

        return _cleanup

    def _stop_background_tasks(self):
        tmr = getattr(self, '_bg_build_timer', None)
        if tmr is not None:
            try:
                tmr.stop()
            except Exception:
                pass
        for attr in ('_settings_ver_thread', '_ai_probe_thread'):
            thr = getattr(self, attr, None)
            if thr is not None:
                try:
                    if thr.isRunning():
                        thr.requestInterruption()
                        thr.wait(300)
                    if thr.isRunning():
                        # Detach from dialog so rapid Settings close while network/GPU probe
                        # is mid-flight never triggers Qt 'QThread: Destroyed while thread is still running'.
                        pool = getattr(SettingsDialog, '_detached_bg_threads', None)
                        if pool is None:
                            pool = []
                            SettingsDialog._detached_bg_threads = pool
                        thr.setParent(None)
                        pool.append(thr)
                        thr.finished.connect(lambda t=thr, p=pool: p.remove(t) if t in p else None)
                        setattr(self, attr, None)
                except RuntimeError:
                    pass

    def closeEvent(self, event):
        if getattr(self, '_mac_closed', False):
            self._stop_background_tasks()
            event.accept()
            return
        self.reject()
        if getattr(self, '_mac_closed', False) or not self.isVisible():
            self._stop_background_tasks()
            event.accept()
        else:
            event.ignore()

    def mousePressEvent(self, event):
        focused = QApplication.focusWidget()
        if focused and focused is not self:
            focused.clearFocus()
        super().mousePressEvent(event)
