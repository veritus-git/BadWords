#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: marker_dialog.py
ROLE: GUI Dialog
DESCRIPTION:
Dialog for creating and editing custom timeline markers.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit, QWidget, QFrame
)

import config
from gui.components.mixins import FramelessWindowMixin, _BaseDialog, _HAS_QFRAMELESS
from gui.components.titlebar import CustomTitleBar
from gui.widgets.buttons import CustomDropdown, ShortcutCaptureButton, CloseIconButton
from gui.utils import _txt, _center_on_screen


class MarkerDialog(FramelessWindowMixin, _BaseDialog):
    """
    Custom frameless dialog for adding or editing a custom marker (including optional shortcut).
    Usage:
        dlg = MarkerDialog(parent, lang, title_key, prefill_name='', prefill_color='Blue', prefill_shortcut='')
        if dlg.exec() == QDialog.Accepted:
            name, color, shortcut = dlg.result_name, dlg.result_color, dlg.result_shortcut
    """
    def __init__(self, parent, lang: str, title_key: str,
                 prefill_name: str = '', prefill_color: str = '', prefill_shortcut: str = ''):
        super().__init__(parent)
        self._lang = lang
        self.result_name = ''
        self.result_color = ''
        self.result_shortcut = str(prefill_shortcut or '')

        self.frameless_init(is_popup=True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setWindowModality(Qt.ApplicationModal)

        self.setStyleSheet(f"""
            QDialog {{ background-color: {config.BG_COLOR}; }}
            #MainInnerFrame {{ background-color: {config.BG_COLOR}; border: 1px solid #2e2e2e; border-radius: 0px; }}
            QLabel {{ color: {config.FG_COLOR}; font-family: "{config.UI_FONT_NAME}"; }}
            QLabel#lbl_title {{ font-size: {config.FS_PX(13)}px; font-weight: bold; color: #ffffff; }}
            QLineEdit {{
                background-color: #1e1e1e;
                color: #d4d4d4;
                border: 1px solid #3a3a3a;
                border-radius: {config.S(3)}px;
                padding: {config.S(5)}px {config.S(8)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(10)}px;
            }}
            QLineEdit:focus {{ border-color: {config.BTN_BG}; }}
            QPushButton#btn_marker_cancel, QPushButton#btn_ok {{
                background-color: {config.BTN_GHOST_BG};
                color: {config.BTN_FG};
                padding: {config.S(6)}px {config.S(16)}px;
                border-radius: {config.S(4)}px;
                min-width: {config.S(80)}px;
                font-weight: bold;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(10)}px;
            }}
            QPushButton#btn_marker_cancel:hover {{ background-color: {config.BTN_GHOST_ACTIVE}; }}
            QPushButton#btn_ok {{ background-color: {config.BTN_BG}; }}
            QPushButton#btn_ok:hover {{ background-color: {config.BTN_ACTIVE}; }}
        """)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        self.inner_frame = QFrame(self)
        self.inner_frame.setObjectName("MainInnerFrame")
        main_layout.addWidget(self.inner_frame)

        root_layout = QVBoxLayout(self.inner_frame)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._tb = CustomTitleBar(self, lang, parent=self.inner_frame)
        if _HAS_QFRAMELESS and getattr(self, '_is_win', False) and hasattr(self, 'setTitleBar'):
            self.setTitleBar(self._tb)
        self._tb.btn_min.hide()
        self._tb.btn_max.hide()
        title_text = _txt(lang, title_key)
        self._tb.set_title(title_text)
        root_layout.addWidget(self._tb)

        content = QWidget(self.inner_frame)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(config.S(20), config.S(20), config.S(20), config.S(20))
        content_layout.setSpacing(config.S(14))
        root_layout.addWidget(content)

        lbl_title = QLabel(title_text, content)
        lbl_title.setObjectName("lbl_title")
        content_layout.addWidget(lbl_title)

        # Name row
        name_row = QHBoxLayout()
        name_lbl = QLabel(_txt(lang, "lbl_marker_name"), content)
        name_lbl.setFixedWidth(config.S(100))
        self._name_edit = QLineEdit(content)
        self._name_edit.setFixedHeight(config.S(30))
        self._name_edit.setText(prefill_name)
        self._name_edit.setPlaceholderText(_txt(lang, "placeholder_marker_name"))
        name_row.addWidget(name_lbl)
        name_row.addWidget(self._name_edit)
        content_layout.addLayout(name_row)

        # Color row
        color_row = QHBoxLayout()
        color_lbl = QLabel(_txt(lang, "lbl_marker_color"), content)
        color_lbl.setFixedWidth(config.S(100))
        _blocked_raw = getattr(config, 'RESOLVE_COLORS_BLOCKED', {"Olive", "Violet", "Chocolate", "Navy", "Tan", "Green", "Blue"})
        _blocked = {b.lower() for b in _blocked_raw}
        self._color_key_map: dict[str, str] = {}
        translated_options: list[str] = []
        for c in config.RESOLVE_COLORS:
            if c.lower() in _blocked:
                continue
            t = _txt(lang, f"resolve_color_{c.lower()}")
            self._color_key_map[t] = c
            translated_options.append(t)
        self._color_combo = CustomDropdown(translated_options)
        self._color_combo.setFixedHeight(config.S(30))
        # INVARIANT (Point 12A): Never display a blocked or unmapped prefill_color that causes Apply to fail silently.
        if prefill_color and prefill_color in config.RESOLVE_COLORS and prefill_color.lower() not in _blocked:
            prefill_t = _txt(lang, f"resolve_color_{prefill_color.lower()}")
            self._color_combo.setText(prefill_t)
        else:
            self._color_combo.setText(_txt(lang, "txt_select"))
        color_row.addWidget(color_lbl)
        color_row.addWidget(self._color_combo)
        content_layout.addLayout(color_row)

        # Shortcut row (optional direct assignment)
        sc_row = QHBoxLayout()
        sc_lbl = QLabel(_txt(lang, "lbl_marker_shortcut_optional"), content)
        sc_lbl.setFixedWidth(config.S(115))
        sc_lbl.setWordWrap(True)
        name_lbl.setFixedWidth(config.S(115))
        color_lbl.setFixedWidth(config.S(115))

        none_lbl = _txt(lang, "shortcut_none")
        self._shortcut_btn = ShortcutCaptureButton(
            self.result_shortcut,
            display_only=False,
            parent=content,
            none_label=none_lbl if none_lbl != "shortcut_none" else None,
        )
        self._shortcut_btn.setFixedHeight(config.S(30))
        btn_clr_sc = CloseIconButton(size=30, parent=content)
        btn_clr_sc.setFixedSize(config.S(30), config.S(30))
        btn_clr_sc.setToolTip(_txt(lang, "tt_clear_shortcut"))
        btn_clr_sc.clicked.connect(lambda _c=False: self._shortcut_btn.set_sequence(""))

        sc_ctrl_lay = QHBoxLayout()
        sc_ctrl_lay.setContentsMargins(0, 0, 0, 0)
        sc_ctrl_lay.setSpacing(config.S(6))
        sc_ctrl_lay.addWidget(self._shortcut_btn, 1)
        sc_ctrl_lay.addWidget(btn_clr_sc, 0)

        sc_row.addWidget(sc_lbl)
        sc_row.addLayout(sc_ctrl_lay, 1)
        content_layout.addLayout(sc_row)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton(_txt(lang, "btn_close"), content)
        btn_cancel.setObjectName("btn_marker_cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton(_txt(lang, "btn_apply"), content)
        btn_ok.setObjectName("btn_ok")
        btn_ok.clicked.connect(self._on_ok)
        btn_row.addWidget(btn_cancel)
        btn_row.addSpacing(config.S(8))
        btn_row.addWidget(btn_ok)
        content_layout.addLayout(btn_row)

        self.adjustSize()
        self.setFixedWidth(config.S(420))
        self.adjustSize()
        _center_on_screen(self, self.width(), self.height(), reference_window=self.parentWidget())

    def _on_ok(self):
        name = self._name_edit.text().strip()
        translated = self._color_combo.currentText()
        color_key = self._color_key_map.get(translated, "")
        if not name:
            self._name_edit.setFocus()
            return
        if not color_key:
            self._color_combo.setFocus()
            return
        self.result_name = name
        self.result_color = color_key
        self.result_shortcut = self._shortcut_btn.get_sequence()
        self.accept()

    def keyPressEvent(self, event):
        if getattr(self, "_shortcut_btn", None) and getattr(self._shortcut_btn, "capturing", False):
            return
        if event.key() == Qt.Key_Return or event.key() == Qt.Key_Enter:
            self._on_ok()
        elif event.key() == Qt.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(event)
