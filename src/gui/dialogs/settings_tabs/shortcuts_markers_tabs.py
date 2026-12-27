#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: shortcuts_markers_tabs.py
ROLE: GUI Dialog Tab Mixin
DESCRIPTION:
Shortcuts and Custom Markers tab builders, conflict detection, and marker CRUD.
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
from gui.dialogs.msgbox import CustomMsgBox as _DefaultCustomMsgBox
from gui.dialogs.update_dialog import UpdateCheckThread as _DefaultUpdateCheckThread
from gui.dialogs.marker_dialog import MarkerDialog as _DefaultMarkerDialog
from gui.dialogs.unsaved_changes_dialog import UnsavedChangesDialog as _DefaultUnsavedChangesDialog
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

_is_valid_qobj = is_valid_qobj
_MAX_SUPPORT_SCREENSHOTS = 5


def _dialog_facade(name: str, fallback):
    """Resolves patchable dialog classes through gui.dialogs.settings_dialog for test parity."""
    mod = sys.modules.get("gui.dialogs.settings_dialog")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return fallback
from gui.dialogs.settings_tabs import (
    _blend_hex, _get_system_font_families, _is_segmented_text,
    _is_continuous_text, _get_mouse_mode_from_text, _IdeHoverTooltipFilter,
)


class ShortcutsMarkersTabsMixin:

    def _build_page_shortcuts(self, prefs):
        self._current_building_page_idx = self.TAB_SHORTCUTS
        page_shorts = QWidget()
        scope_transparent(page_shorts, border_none=False)
        l_shorts = QVBoxLayout(page_shorts)
        l_shorts.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        l_shorts.setSpacing(config.S(12))

        l_shorts.addWidget(SettingsPageHeader(self.txt("tab_shortcuts"), self.txt("hdr_shortcuts_sub"), parent=page_shorts))

        default_shortcuts = getattr(config, 'DEFAULT_SETTINGS', {}).get('shortcuts', {})
        self.shortcut_inputs = {}
        self.custom_marker_shortcut_inputs = {}

        # Card 1: Marker Shortcuts (Red, Blue, Green, Eraser + dynamic Custom Markers)
        l_shorts.addWidget(SettingsSectionLabel(self.txt("sec_sc_markers"), page_shorts))
        self._sc_markers_card = SettingsCard(parent=page_shorts)

        # Card 2: Playback & Navigation
        l_shorts.addWidget(SettingsSectionLabel(self.txt("sec_sc_navigation"), page_shorts))
        card_nav = SettingsCard(parent=page_shorts)

        MARKER_KEYS = ['mark_red', 'mark_blue', 'mark_green', 'mark_eraser']
        NAV_KEYS = [
            'play_stop',
            'shuttle_reverse',
            'shuttle_stop',
            'shuttle_forward',
            'skip_backward',
            'skip_forward',
            'jump_to_word',
            'search',
            'open_settings',
        ]
        TIMELINE_KEYS = [
            'timeline_zoom_in',
            'timeline_zoom_out',
            'timeline_zoom_fit',
            'timeline_playhead_to_cursor',
            'timeline_toggle_snap',
            'timeline_prev_word',
            'timeline_next_word',
            'timeline_go_start',
            'timeline_go_end',
        ]

        none_lbl = self.txt("shortcut_none")

        def _make_shortcut_row(card: SettingsCard, key: str, label_key: str, default_val: str, info_key: str = None, add_divider: bool = True, sec_key: str = ""):
            cur_val = self._pending_shortcuts.get(key, default_val)
            if key == 'jump_to_word':
                opts_keys = ['opt_ctrl_lmb', 'opt_ctrl_rmb', 'opt_alt_lmb', 'opt_alt_rmb', 'opt_shift_lmb', 'opt_shift_rmb']
                key_map = {k: self.txt(k) for k in opts_keys}
                widget = MouseShortcutCaptureButton(str(cur_val), key_map, display_only=False, none_label=none_lbl)
            else:
                widget = ShortcutCaptureButton(str(cur_val), display_only=False, none_label=none_lbl)

            widget.sequence_changed.connect(lambda seq, k=key: self._sync_shortcut_value(k, seq, source="shortcuts"))

            # Combine [CaptureButton, Clear X, Revert] cleanly
            holder = QWidget()
            scope_transparent(holder)
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(config.S(4))

            is_mouse_key = (key == 'jump_to_word')
            btn_w = config.S(225) if is_mouse_key else config.S(165)
            widget.set_uniform_width(btn_w)
            hl.addWidget(widget)

            btn_clear = CloseIconButton(size=28, parent=holder)
            btn_clear.setToolTip(self.txt("tt_clear_shortcut"))
            self._bind_ide_tooltip(btn_clear)
            btn_clear.clicked.connect(lambda _c=False, k=key: self._sync_shortcut_value(k, "", source=""))
            hl.addWidget(btn_clear)

            row_w = self._add_card_row(
                card, label_key, holder, default_val,
                lambda d_val, k=key: self._sync_shortcut_value(k, d_val, source=""),
                info_key=info_key, add_divider_above=add_divider,
                min_widget_w=btn_w + config.S(34),
                max_widget_w=btn_w + config.S(34),
                section_key=sec_key, tab_key="tab_shortcuts",
                options_static=[str(cur_val)],
                keywords_en=f"shortcut hotkey keybind {key.replace('_', ' ')}",
            )
            self.shortcut_inputs[key] = widget
            return row_w

        for i, key in enumerate(MARKER_KEYS):
            if key not in default_shortcuts:
                continue
            _make_shortcut_row(
                self._sc_markers_card, key, f"shortcut_{key}",
                default_shortcuts.get(key, ""), add_divider=(i > 0), sec_key="sec_sc_markers",
            )

        self._sc_custom_marker_rows = []
        l_shorts.insertWidget(2, self._sc_markers_card)

        for i, key in enumerate(NAV_KEYS):
            if key not in default_shortcuts:
                continue
            _make_shortcut_row(
                card_nav, key, f"shortcut_{key}",
                default_shortcuts.get(key, "opt_ctrl_lmb" if key == "jump_to_word" else ""),
                info_key="tt_jump_to_word_info" if key == "jump_to_word" else None,
                add_divider=(i > 0), sec_key="sec_sc_navigation",
            )

        l_shorts.addWidget(card_nav)

        # Card 3: Timeline (DaVinci Resolve 1:1 Controls)
        l_shorts.addWidget(SettingsSectionLabel(self.txt("sec_sc_timeline", "Timeline"), page_shorts))
        card_tl = SettingsCard(parent=page_shorts)
        for i, key in enumerate(TIMELINE_KEYS):
            if key not in default_shortcuts:
                continue
            _make_shortcut_row(
                card_tl, key, f"shortcut_{key}",
                default_shortcuts.get(key, ""),
                add_divider=(i > 0), sec_key="sec_sc_timeline",
            )
        l_shorts.addWidget(card_tl)
        l_shorts.addStretch(1)

        self._refresh_custom_marker_shortcuts()
        self._check_shortcut_conflicts()
        return page_shorts

    def _build_page_custom_markers(self, prefs):
        self._current_building_page_idx = self.TAB_MARKERS
        page_markers = QWidget()
        scope_transparent(page_markers, border_none=False)
        l_m = QVBoxLayout(page_markers)
        l_m.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        l_m.setSpacing(config.S(12))

        l_m.addWidget(SettingsPageHeader(self.txt("tab_custom_markers"), self.txt("hdr_custom_markers_sub"), parent=page_markers))

        self.markers_card = SettingsCard(parent=page_markers)
        if not hasattr(self, 'current_custom_markers'):
            self.current_custom_markers = list(prefs.get('custom_markers', []))

        self._markers_scroll = QScrollArea(self.markers_card)
        self._markers_scroll.setWidgetResizable(True)
        self._markers_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._markers_scroll.setFrameShape(QFrame.NoFrame)
        self._markers_scroll.setStyleSheet(f"""
            QScrollArea {{
                background: transparent;
                border: none;
            }}
            QWidget#markers_inner {{
                background: transparent;
                border: none;
            }}
            {config.scrollbar_qss(6, bg=SETTINGS_CARD_BG)}
        """)
        self._markers_inner = MarkerDragZone()
        self._markers_inner.setObjectName("markers_inner")
        self._markers_layout = self._markers_inner.layout()
        self._markers_layout.setContentsMargins(config.S(6), config.S(4), config.S(6), config.S(4))
        self._markers_layout.setSpacing(0)
        self._markers_scroll.setWidget(self._markers_inner)
        self.markers_card._lay.addWidget(self._markers_scroll)

        self.markers_card.add_divider()

        footer_wrap = QWidget(self.markers_card)
        scope_transparent(footer_wrap)
        fw_lay = QHBoxLayout(footer_wrap)
        fw_lay.setContentsMargins(config.S(14), config.S(10), config.S(14), config.S(10))
        fw_lay.setSpacing(config.S(8))

        btn_add_m = QPushButton("+ " + self.txt("btn_add_marker"), footer_wrap)
        btn_add_m.setObjectName("btn_apply")
        btn_add_m.setFixedHeight(config.S(28))
        btn_add_m.setCursor(Qt.PointingHandCursor)
        btn_add_m.clicked.connect(self._on_add_marker)
        fw_lay.addWidget(btn_add_m)

        fw_lay.addStretch()

        btn_export_m = QPushButton(self.txt("btn_export_markers"), footer_wrap)
        btn_export_m.setObjectName("btn_ghost_sm")
        btn_export_m.setFixedHeight(config.S(28))
        btn_export_m.setCursor(Qt.PointingHandCursor)
        btn_export_m.clicked.connect(self._on_export_markers)
        fw_lay.addWidget(btn_export_m)

        btn_import_m = QPushButton(self.txt("btn_import_markers"), footer_wrap)
        btn_import_m.setObjectName("btn_ghost_sm")
        btn_import_m.setFixedHeight(config.S(28))
        btn_import_m.setCursor(Qt.PointingHandCursor)
        btn_import_m.clicked.connect(self._on_import_markers)
        fw_lay.addWidget(btn_import_m)

        self.markers_card._lay.addWidget(footer_wrap)
        l_m.addWidget(self.markers_card)

        self._refresh_markers_list()

        self._register_search_entry(
            self.TAB_MARKERS, self.markers_card,
            title_key="tab_custom_markers", desc_key="hdr_custom_markers_sub",
            tab_key="tab_custom_markers",
            keywords_en="custom markers davinci color tag export import add marker",
        )

        # Compact bottom note + shortcut link bar
        card_m_info = SettingsCard(parent=page_markers)
        jump_wrap = QWidget(card_m_info)
        scope_transparent(jump_wrap)
        jw_lay = QHBoxLayout(jump_wrap)
        jw_lay.setContentsMargins(config.S(16), config.S(10), config.S(14), config.S(10))
        jw_lay.setSpacing(config.S(12))

        lbl_usage = QLabel(self.txt("desc_custom_markers_usage"), jump_wrap)
        lbl_usage.setWordWrap(True)
        lbl_usage.setStyleSheet(f"color: #969696; font-size: {config.FS_PX(9)}px; background: transparent; border: none;")
        jw_lay.addWidget(lbl_usage, 1)

        btn_sc_jump = QPushButton(self.txt("btn_manage_marker_shortcuts"), jump_wrap)
        btn_sc_jump.setObjectName("btn_ghost_sm")
        btn_sc_jump.setIcon(get_svg_icon(SVG_CHEVRON_RIGHT, size=12))
        btn_sc_jump.setIconSize(QSize(config.S(12), config.S(12)))
        btn_sc_jump.setFixedHeight(config.S(28))
        btn_sc_jump.setCursor(Qt.PointingHandCursor)
        btn_sc_jump.clicked.connect(lambda: self.open_section("shortcuts"))
        jw_lay.addWidget(btn_sc_jump, 0)
        card_m_info._lay.addWidget(jump_wrap)

        l_m.addWidget(card_m_info)

        self._register_search_entry(
            self.TAB_MARKERS, card_m_info,
            title_key="btn_manage_marker_shortcuts", desc_key="desc_custom_markers_usage",
            tab_key="tab_custom_markers",
            keywords_en="marker shortcut hotkey keybind file mode davinci resolve",
        )

        l_m.addStretch(1)
        return page_markers

    def _check_shortcut_conflicts(self):
        """Scan all capturable shortcuts across built-in and Shortcuts custom marker rows."""
        all_inputs = {}
        all_inputs.update(getattr(self, 'shortcut_inputs', {}))
        all_inputs.update(getattr(self, 'custom_marker_shortcut_inputs', {}))

        seq_to_keys = {}
        for k, w in all_inputs.items():
            if getattr(w, 'display_only', False):
                continue
            seq = w.get_sequence()
            if seq:
                seq_to_keys.setdefault(seq, []).append(k)

        for k, w in all_inputs.items():
            if getattr(w, 'display_only', False):
                continue
            seq = w.get_sequence()
            is_conflict = bool(seq and len(seq_to_keys.get(seq, [])) > 1)
            w.set_conflict(is_conflict)

    def _sync_shortcut_value(self, key: str, seq: str, source: str = ""):
        """Synchronizes a shortcut sequence across _pending_shortcuts and the Shortcuts tab."""
        seq = str(seq or "")
        self._pending_shortcuts[key] = seq

        if source != "shortcuts":
            sc_w = getattr(self, 'shortcut_inputs', {}).get(key) or getattr(self, 'custom_marker_shortcut_inputs', {}).get(key)
            if sc_w is not None:
                try:
                    sc_w.set_sequence(seq)
                except RuntimeError:
                    pass

        self._check_shortcut_conflicts()

    def _refresh_markers_list(self):
        """Rebuild minimalist flush marker rows with vector color swatches, muted color labels, and clean hover controls."""
        if not hasattr(self, '_markers_layout') or self._markers_layout is None:
            return
        layout = self._markers_layout
        while layout.count() > 0:
            item = layout.takeAt(0)
            w = item.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if hasattr(self, '_markers_inner') and self._markers_inner:
            for child in self._markers_inner.findChildren(MarkerRowWidget):
                child.hide()
                child.setParent(None)
                child.deleteLater()

        row_h = config.S(46)
        count = len(self.current_custom_markers or [])
        if hasattr(self, '_markers_scroll') and self._markers_scroll is not None:
            if count == 0:
                self._markers_scroll.setFixedHeight(config.S(68))
            else:
                target_h = min(config.S(310), count * row_h + config.S(8))
                self._markers_scroll.setFixedHeight(target_h)

        if not self.current_custom_markers:
            empty_box = QWidget(self._markers_inner)
            scope_transparent(empty_box)
            el = QVBoxLayout(empty_box)
            el.setContentsMargins(config.S(16), config.S(18), config.S(16), config.S(18))
            el.setSpacing(0)
            lbl_empty = QLabel(self.txt("empty_custom_markers"), empty_box)
            lbl_empty.setWordWrap(True)
            lbl_empty.setAlignment(Qt.AlignCenter)
            lbl_empty.setStyleSheet(f"color: #7d7d7d; font-size: {config.FS_PX(9.2)}px; background: transparent;")
            el.addWidget(lbl_empty)
            layout.addWidget(empty_box)
            if hasattr(self, '_refresh_custom_marker_shortcuts'):
                self._refresh_custom_marker_shortcuts()
            return

        total = len(self.current_custom_markers)
        for idx, m in enumerate(self.current_custom_markers):
            name = m.get('name', '?')
            color = m.get('color', '')
            hex_col = config.RESOLVE_COLORS_HEX.get(color, '#FFFFFF')
            is_builtin = color.lower() in ["green", "blue"]
            is_last = (idx == total - 1)
            row_border = "border-bottom: none;" if is_last else f"border-bottom: 1px solid {SETTINGS_DIVIDER_COL};"

            row_ss = f"""
                QWidget#marker_row {{
                    background-color: transparent;
                    {row_border}
                    border-radius: {config.S(6) if is_last else 0}px;
                }}
                QWidget#marker_row:hover {{
                    background-color: #2b2b2b;
                    border-radius: {config.S(6)}px;
                }}
                QLabel {{
                    color: {config.FG_COLOR};
                    font-family: "{config.UI_FONT_NAME}";
                    font-size: {config.FS_PX(10)}px;
                    background: transparent;
                }}
            """

            row_widget = MarkerRowWidget(m, idx)
            row_widget.setObjectName("marker_row")
            row_widget.setFixedHeight(row_h)
            row_widget.setStyleSheet(row_ss)
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(config.S(12), config.S(4), config.S(10), config.S(4))
            row_layout.setSpacing(config.S(10))

            # Subtle drag grip
            lbl_grip = QLabel(row_widget)
            lbl_grip.setFixedSize(config.S(12), config.S(18))
            lbl_grip.setPixmap(get_svg_icon(SVG_GRIP_DOTS, size=12).pixmap(config.S(12), config.S(18)))
            lbl_grip.setStyleSheet("background: transparent; border: none;")
            lbl_grip.setCursor(Qt.OpenHandCursor)
            row_layout.addWidget(lbl_grip)

            # Crisp vector circle swatch (no Unicode dot, no chunky gray box)
            swatch = QFrame(row_widget)
            sw_sz = config.S(11)
            swatch.setFixedSize(sw_sz, sw_sz)
            sw_fill = "#5e5e5e" if is_builtin else hex_col
            swatch.setStyleSheet(
                f"QFrame {{ background-color: {sw_fill}; border: 1px solid rgba(255, 255, 255, 0.16); "
                f"border-radius: {sw_sz // 2}px; }}"
            )
            row_layout.addWidget(swatch)

            # Clean primary label + calm hue-tinted color name (no boxy gray badge)
            lbl_name = QLabel(f"{name}", row_widget)
            name_col = "#7a7a7a" if is_builtin else "#efefef"
            lbl_name.setStyleSheet(
                f"color: {name_col}; font-weight: 600; font-size: {config.FS_PX(10)}px; background: transparent; border: none;"
            )
            row_layout.addWidget(lbl_name, 1)

            color_txt = self.txt(f'resolve_color_{color.lower()}')
            color_tint = "#6e6e6e" if is_builtin else _blend_hex("#8d8d8d", hex_col, 0.42)
            lbl_color = QLabel(color_txt, row_widget)
            lbl_color.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lbl_color.setStyleSheet(
                f"color: {color_tint}; font-size: {config.FS_PX(9.2)}px; "
                f"background: transparent; border: none; padding-right: {config.S(6)}px;"
            )
            row_layout.addWidget(lbl_color)

            # Quiet borderless-until-hover actions
            btn_edit = QPushButton(self.txt("btn_edit_marker"), row_widget)
            btn_edit.setObjectName("btn_edit")
            btn_edit.setCursor(Qt.PointingHandCursor)
            btn_edit.setFixedHeight(config.S(26))
            btn_edit.setStyleSheet(f"""
                QPushButton#btn_edit {{
                    background-color: transparent;
                    color: #9e9e9e;
                    border: 1px solid transparent;
                    border-radius: {config.S(5)}px;
                    padding: 0px {config.S(10)}px;
                    font-size: {config.FS_PX(9)}px;
                }}
                QPushButton#btn_edit:hover {{
                    background-color: #343434;
                    border-color: #454545;
                    color: #ffffff;
                }}
                QPushButton#btn_edit:disabled {{
                    color: #555555;
                }}
            """)
            btn_edit.clicked.connect(lambda _c=False, i=idx: self._on_edit_marker(i))
            if is_builtin:
                btn_edit.setEnabled(False)
                btn_edit.setToolTip(self.txt("tooltip_disabled_davinci_colors"))
                self._bind_ide_tooltip(btn_edit)
            row_layout.addWidget(btn_edit)

            btn_del = QPushButton(row_widget)
            btn_del.setObjectName("btn_del_marker")
            btn_del.setIcon(get_svg_icon(SVG_TRASH, size=14))
            btn_del.setIconSize(QSize(config.S(14), config.S(14)))
            btn_del.setCursor(Qt.PointingHandCursor)
            btn_del.setFixedSize(config.S(26), config.S(26))
            btn_del.setStyleSheet(f"""
                QPushButton#btn_del_marker {{
                    background-color: transparent;
                    border: 1px solid transparent;
                    border-radius: {config.S(5)}px;
                    padding: 0px;
                }}
                QPushButton#btn_del_marker:hover {{
                    background-color: #7a2020;
                    border-color: #ed4245;
                }}
            """)
            btn_del.clicked.connect(lambda _c=False, i=idx: self._on_remove_marker_inline(i))
            row_layout.addWidget(btn_del)

            layout.addWidget(row_widget)

        if hasattr(self, '_refresh_custom_marker_shortcuts'):
            self._refresh_custom_marker_shortcuts()
        self._check_shortcut_conflicts()

    def _on_markers_reordered(self, source_idx, target_idx):
        if not self.current_custom_markers:
            return
        target_idx = max(0, min(target_idx, len(self.current_custom_markers) - 1))
        if source_idx == target_idx:
            return
        m = self.current_custom_markers.pop(source_idx)
        self.current_custom_markers.insert(target_idx, m)
        self._refresh_markers_list()
        self._save_markers_and_refresh_main()

    def _save_markers_and_refresh_main(self):
        """
        Persist custom_markers (and any custom marker shortcuts assigned via MarkerDialog)
        immediately, sync _initial_state so closing Settings never triggers false Unsaved Changes,
        and rebuild the main window's marker sidebar and dynamic shortcuts.
        """
        prefs = self.engine.load_preferences() or {}
        prefs['custom_markers'] = list(self.current_custom_markers)

        sc_prefs = dict(prefs.get('shortcuts', {}) or {})
        valid_marker_keys = {f"custom_marker_{m.get('name', '')}" for m in self.current_custom_markers if m.get('name')}
        for k in list(sc_prefs.keys()):
            if k.startswith('custom_marker_') and k not in valid_marker_keys:
                sc_prefs.pop(k, None)
        for mk in valid_marker_keys:
            if mk in self._pending_shortcuts:
                sc_prefs[mk] = self._pending_shortcuts[mk]
        prefs['shortcuts'] = sc_prefs
        self.engine.save_preferences(prefs)

        if hasattr(self, '_initial_state') and isinstance(self._initial_state, dict):
            self._initial_state['custom_markers'] = [dict(m) for m in self.current_custom_markers]
            init_sc = dict(self._initial_state.get('shortcuts', {}) or {})
            for k in list(init_sc.keys()):
                if k.startswith('custom_marker_') and k not in valid_marker_keys:
                    init_sc.pop(k, None)
            for mk in valid_marker_keys:
                if mk in self._pending_shortcuts:
                    init_sc[mk] = self._pending_shortcuts[mk]
            self._initial_state['shortcuts'] = init_sc

        main_win = self._get_main_window()
        if not (main_win and hasattr(main_win, '_build_marker_radio_buttons')):
            w = self
            main_win = None
            while w is not None:
                try:
                    if hasattr(w, '_build_marker_radio_buttons') and hasattr(w, '_apply_dynamic_shortcuts'):
                        main_win = w
                        break
                    w = w.parent()
                except RuntimeError:
                    break

        if main_win is not None:
            try:
                main_win._build_marker_radio_buttons()
            except Exception:
                pass
            try:
                main_win._apply_dynamic_shortcuts()
            except Exception:
                pass

    def _on_add_marker(self):
        lang = (self.engine.load_preferences() or {}).get('gui_lang', 'en')
        dlg = _dialog_facade('MarkerDialog', _DefaultMarkerDialog)(self, lang, "btn_add_marker")
        if dlg.exec() == QDialog.Accepted and dlg.result_name:
            self.current_custom_markers.append({
                "name": dlg.result_name,
                "color": dlg.result_color,
            })
            self._pending_shortcuts[f"custom_marker_{dlg.result_name}"] = getattr(dlg, 'result_shortcut', '') or ''
            self._refresh_markers_list()
            self._save_markers_and_refresh_main()

    def _on_edit_marker(self, idx: int):
        if not (0 <= idx < len(self.current_custom_markers)):
            return
        m = self.current_custom_markers[idx]
        old_name = m.get('name', '')
        old_sk = f"custom_marker_{old_name}" if old_name else ""
        prefill_sc = self._pending_shortcuts.get(old_sk, '') if old_sk else ''
        lang = (self.engine.load_preferences() or {}).get('gui_lang', 'en')
        dlg = _dialog_facade('MarkerDialog', _DefaultMarkerDialog)(
            self, lang, "btn_edit_marker",
            prefill_name=old_name, prefill_color=m.get('color', ''), prefill_shortcut=prefill_sc
        )
        if dlg.exec() == QDialog.Accepted and dlg.result_name:
            if old_name and dlg.result_name != old_name:
                self._pending_shortcuts.pop(old_sk, None)
            self._pending_shortcuts[f"custom_marker_{dlg.result_name}"] = getattr(dlg, 'result_shortcut', '') or ''
            self.current_custom_markers[idx] = {
                "name": dlg.result_name,
                "color": dlg.result_color,
            }
            self._refresh_markers_list()
            self._save_markers_and_refresh_main()

    def _on_remove_marker_inline(self, idx: int):
        if 0 <= idx < len(self.current_custom_markers):
            removed = self.current_custom_markers.pop(idx)
            r_name = removed.get('name', '')
            if r_name:
                self._pending_shortcuts.pop(f"custom_marker_{r_name}", None)
            self._refresh_markers_list()
            self._save_markers_and_refresh_main()

    def _on_export_markers(self):
        from PySide6.QtWidgets import QFileDialog
        import json

        if not self.current_custom_markers:
            lang = (self.engine.load_preferences() or {}).get('gui_lang', 'en')
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, _txt(lang, 'btn_export_markers'), _txt(lang, 'msg_no_markers_to_export'), _txt(lang, 'btn_ok')).exec()
            return

        path, _ = QFileDialog.getSaveFileName(self, self.txt('btn_export_markers'), os.path.expanduser('~/badwords_markers.json'), 'JSON Files (*.json)')
        if not path:
            return
        data = {'version': 1, 'app': 'BadWords', 'custom_markers': list(self.current_custom_markers)}
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            lang = (self.engine.load_preferences() or {}).get('gui_lang', 'en')
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, self.txt('lbl_error'), str(e), _txt(lang, 'btn_ok')).exec()

    def _on_import_markers(self):
        from PySide6.QtWidgets import QFileDialog
        import json

        path, _ = QFileDialog.getOpenFileName(self, self.txt('btn_import_markers'), '', 'JSON Files (*.json)')
        if not path:
            return
        lang = (self.engine.load_preferences() or {}).get('gui_lang', 'en')
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, self.txt('lbl_error'), str(e), _txt(lang, 'btn_ok')).exec()
            return

        if isinstance(data, list):
            imported = data
        elif isinstance(data, dict):
            imported = data.get('custom_markers', [])
        else:
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, self.txt('lbl_error'), _txt(lang, 'msg_import_invalid_format'), _txt(lang, 'btn_ok')).exec()
            return

        blocked_colors = {c.lower() for c in getattr(config, 'RESOLVE_COLORS_BLOCKED', {"Olive", "Violet", "Chocolate", "Navy", "Tan", "Green", "Blue"})}
        valid = []
        for entry in imported:
            if isinstance(entry, dict) and entry.get('name', '').strip():
                c_name = entry.get('color', 'Orange').strip()
                if c_name.lower() in blocked_colors:
                    continue
                valid.append({'name': entry['name'].strip(), 'color': c_name})

        if not valid:
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, self.txt('lbl_error'), _txt(lang, 'msg_import_no_valid_markers'), _txt(lang, 'btn_ok')).exec()
            return

        self.current_custom_markers = valid
        for m in valid:
            self._pending_shortcuts.setdefault(f"custom_marker_{m['name']}", "")
        self._refresh_markers_list()
        self._save_markers_and_refresh_main()

    def _refresh_custom_marker_shortcuts(self):
        """Rebuilds dynamic custom-marker shortcut rows inside the Shortcuts Marker card."""
        card = getattr(self, '_sc_markers_card', None)
        if card is None:
            return

        for row_w, div_w in getattr(self, '_sc_custom_marker_rows', []):
            for w in (div_w, row_w):
                if w is not None:
                    card._lay.removeWidget(w)
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
        self._sc_custom_marker_rows = []
        self.custom_marker_shortcut_inputs = {}

        # Remove old custom marker shortcut search entries before re-adding
        self._search_entries = [e for e in self._search_entries if not e.get("_is_dyn_marker_sc")]

        none_lbl = self.txt("shortcut_none")
        markers = getattr(self, 'current_custom_markers', [])

        for m in markers:
            name = m.get('name', '')
            if not name:
                continue
            s_key = f'custom_marker_{name}'
            fmt = self.txt('shortcut_custom_marker_fmt')
            label_text = fmt.format(name=name) if fmt != 'shortcut_custom_marker_fmt' else f'Switch to "{name}" Marker'
            en_fmt = self._en('shortcut_custom_marker_fmt')
            en_text = en_fmt.format(name=name) if en_fmt != 'shortcut_custom_marker_fmt' else f'Switch to "{name}" Marker'

            cur_seq = self._pending_shortcuts.get(s_key, '')
            widget = ShortcutCaptureButton(str(cur_seq), display_only=False, none_label=none_lbl)
            widget.sequence_changed.connect(lambda seq, k=s_key: self._sync_shortcut_value(k, seq, source="shortcuts"))

            div_w = card.add_divider()
            row_frame = SettingsRowWidget(card)
            hl = QHBoxLayout(row_frame)
            hl.setContentsMargins(config.S(16), config.S(11), config.S(14), config.S(11))
            hl.setSpacing(config.S(12))

            lbl = QLabel(label_text, row_frame)
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color: #e4e4e4; font-size: {config.FS_PX(10)}px; background: transparent; border: none;")
            hl.addWidget(lbl, 1)

            holder = QWidget(row_frame)
            scope_transparent(holder)
            c_lay = QHBoxLayout(holder)
            c_lay.setContentsMargins(0, 0, 0, 0)
            c_lay.setSpacing(config.S(4))

            widget.set_uniform_width(config.S(165))
            c_lay.addWidget(widget)

            btn_clear = CloseIconButton(size=28, parent=holder)
            btn_clear.setToolTip(self.txt("tt_clear_shortcut"))
            self._bind_ide_tooltip(btn_clear)
            btn_clear.clicked.connect(lambda _c=False, k=s_key: self._sync_shortcut_value(k, "", source=""))
            c_lay.addWidget(btn_clear)

            btn_rev = ReloadButton(size=28, parent=holder)
            btn_rev.setToolTip(self.txt("tt_revert_to_default"))
            self._bind_ide_tooltip(btn_rev)
            btn_rev.clicked.connect(lambda _c=False, k=s_key: self._sync_shortcut_value(k, "", source=""))
            c_lay.addWidget(btn_rev)

            hl.addWidget(holder, 0)
            card._lay.addWidget(row_frame)

            self.custom_marker_shortcut_inputs[s_key] = widget
            self._sc_custom_marker_rows.append((row_frame, div_w))

            self._search_entries.append({
                "page_idx": self.TAB_SHORTCUTS,
                "widget": row_frame,
                "is_advanced": False,
                "title_loc": label_text,
                "title_en": en_text,
                "desc_loc": "",
                "desc_en": "",
                "category_loc": f"{self.txt('tab_shortcuts')} › {self.txt('sec_sc_markers')}",
                "category_en": "Shortcuts › Marker Shortcuts",
                "options_loc": [str(cur_seq)],
                "options_en": [str(cur_seq)],
                "keywords_en": f"shortcut marker hotkey {name}",
                "_is_dyn_marker_sc": True,
            })

        self._check_shortcut_conflicts()
