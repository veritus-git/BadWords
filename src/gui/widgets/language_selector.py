#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: language_selector.py
ROLE: GUI Widget
DESCRIPTION:
Widget for selecting application and transcription language.
"""

from PySide6.QtCore import *
from PySide6.QtGui import *
from PySide6.QtWidgets import *
from PySide6.QtMultimedia import *
import config

# Aliases for original standard classes we override
_QPushButton = QPushButton
_QLabel = QLabel
_QRadioButton = QRadioButton

class _LangPickerDialog(QDialog):
    """
    Lightweight language-selection popup (replaces the Tkinter ScrollableMenu).
    Shows all UI languages sorteed alphabetically; emits the selected code.
    Rebuilt as a proper PySide6 dialog - a full ScrollableMenu Port is Stage 2+.
    """
    lang_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setFixedWidth(config.S(180))

        self.setStyleSheet(f"""
            QDialog {{
                background-color: {config.MENU_BG};
                border: 1px solid #2e2e2e;
                border-radius: 0px;
            }}
            QListWidget {{
                background-color: {config.MENU_BG};
                color: {config.MENU_FG};
                font-family: {config.UI_FONT_NAME};
                font-size: {config.FS_PX(10)}px;
                border: none;
                outline: none;
            }}
            QListWidget::item {{
                padding: {config.S(5)}px {config.S(8)}px;
            }}
            QListWidget::item:focus {{ border: none; outline: none; }}
            QListWidget::item:hover, QListWidget::item:selected {{
                background-color: #4a4e56;
                color: #ffffff;
            }}
            {config.scrollbar_qss(8, bg=config.MENU_BG)}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SingleSelection)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self._list)

        # Populate sorted language list
        entries = sorted(
            [(data.get("name", code.upper()), code) for code, data in config.TRANS.items()],
            key=lambda x: x[0]
        )
        for name, code in entries:
            item = QListWidgetItem(f"  {name}")
            item.setData(Qt.UserRole, code)
            self._list.addItem(item)

        visible_rows = min(len(entries), 6)
        row_h = config.S(28)
        self.setFixedHeight(visible_rows * row_h + config.S(4))

        self._list.itemClicked.connect(self._on_item_clicked)

    def showEvent(self, event):
        super().showEvent(event)
        try:
            pos = self.pos()
            screen = QGuiApplication.screenAt(pos) or (self.screen() if hasattr(self, "screen") else None) or QGuiApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                w = self.width()
                h = self.height()
                x = max(avail.left() + 4, min(pos.x(), max(avail.left() + 4, avail.right() - w - 4)))
                y = max(avail.top() + 4, min(pos.y(), max(avail.top() + 4, avail.bottom() - h - 4)))
                if x != pos.x() or y != pos.y():
                    self.move(x, y)
        except Exception:
            pass

    def _on_item_clicked(self, item: QListWidgetItem):
        code = item.data(Qt.UserRole)
        self.lang_selected.emit(code)
        self.close()

