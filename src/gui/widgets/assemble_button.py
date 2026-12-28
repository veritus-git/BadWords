#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: assemble_button.py
ROLE: GUI Widget
DESCRIPTION:
Split Assemble/Export action button and drawer chevron arrow button.
"""

import sys
import os
from PySide6.QtCore import *
from PySide6.QtGui import *
from PySide6.QtWidgets import *
from PySide6.QtMultimedia import *
import config
from gui.vsync import get_refresh_interval_ms, subscribe_timer

from .buttons import QPushButton, _blend_hex

class AssembleArrowButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_open = False
        self.hovered = False
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet("background: transparent; border: none;")

    def set_open(self, open_state: bool):
        if self.is_open != open_state:
            self.is_open = open_state
            self.update()

    def enterEvent(self, event):
        if not self.isEnabled():
            p = self.parent()
            if hasattr(p, '_show_locked_tooltip'):
                p._show_locked_tooltip()
        else:
            self.hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hovered = False
        self.update()
        if not self.isEnabled():
            p = self.parent()
            if hasattr(p, '_hide_locked_tooltip'):
                p._hide_locked_tooltip()
        super().leaveEvent(event)

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QColor, QPen
        from PySide6.QtCore import Qt, QPointF

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        cx = w / 2.0
        cy = h / 2.0

        if not self.isEnabled():
            chevron_col = QColor("#555555")
        else:
            if self.hovered:
                p.fillRect(0, 0, int(w), int(h), QColor(255, 255, 255, 25))
            chevron_col = QColor("#ffffff") if self.hovered else QColor("#e0e0e0")

        pen_chevron = QPen(chevron_col, float(config.S(1.8)), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen_chevron)

        half_w = float(config.S(4.5))
        offset_y = float(config.S(2.0))

        if self.is_open:
            # Arrow pointing UP (▲)
            p.drawLine(QPointF(cx - half_w, cy + offset_y), QPointF(cx, cy - offset_y))
            p.drawLine(QPointF(cx, cy - offset_y), QPointF(cx + half_w, cy + offset_y))
        else:
            # Arrow pointing DOWN (▼)
            p.drawLine(QPointF(cx - half_w, cy - offset_y), QPointF(cx, cy + offset_y))
            p.drawLine(QPointF(cx, cy + offset_y), QPointF(cx + half_w, cy - offset_y))

class AssembleSplitButton(QFrame):
    assembleClicked = Signal()
    toggleDrawerClicked = Signal()

    def __init__(self, text, parent_gui, parent=None):
        super().__init__(parent)
        self.parent_gui = parent_gui
        self.is_open = False
        self._is_assemble_enabled = True
        self.setFixedHeight(config.S(35))

        from PySide6.QtWidgets import QHBoxLayout, QPushButton, QFrame
        from PySide6.QtCore import Qt, QVariantAnimation, QEasingCurve
        from PySide6.QtGui import QColor, QCursor

        self.setObjectName("AssembleSplitButtonFrame")
        self.update_style()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.btn_main = QPushButton()
        self.btn_main.setFixedHeight(config.S(33))
        self.btn_main.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_main.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                padding: 0px;
            }}
        """)
        self.btn_main.clicked.connect(self._on_main_click)

        btn_main_lay = QHBoxLayout(self.btn_main)
        btn_main_lay.setContentsMargins(config.S(8), 0, config.S(8), 0)
        btn_main_lay.setSpacing(config.S(8))
        btn_main_lay.addStretch(1)

        self.lbl_main_text = QLabel(text)
        self.lbl_main_text.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.lbl_main_text.setStyleSheet(f"""
            QLabel {{
                color: #ffffff;
                font-weight: bold;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(10)}px;
                background: transparent;
                border: none;
            }}
        """)
        btn_main_lay.addWidget(self.lbl_main_text)

        self.lbl_main_icon = QLabel()
        self.lbl_main_icon.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.lbl_main_icon.setStyleSheet("background: transparent; border: none;")
        self.lbl_main_icon.hide()
        btn_main_lay.addWidget(self.lbl_main_icon)
        btn_main_lay.addStretch(1)

        self.sep = QFrame()
        self.sep.setFixedWidth(config.S(1))
        self.sep.setFixedHeight(config.S(18))
        self.sep.setStyleSheet("background-color: rgba(255, 255, 255, 0.3); border: none;")

        self.btn_arrow = AssembleArrowButton(self)
        self.btn_arrow.setFixedSize(config.S(32), config.S(33))
        self.btn_arrow.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_arrow.clicked.connect(self._on_arrow_click)

        layout.addWidget(self.btn_main, 1)
        layout.addWidget(self.sep)
        layout.addWidget(self.btn_arrow)

        # Unlock color animation (fade from #2a2a2a to #11703c in 250ms)
        self._color_anim = QVariantAnimation(self)
        self._color_anim.setDuration(250)
        self._color_anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._color_anim.valueChanged.connect(self._on_anim_color)
        self._color_anim.finished.connect(self._on_anim_finished)

        # Event filters for delayed unified tooltip on hover when locked
        from gui.widgets.tooltip import TOOLTIP_DELAY_MS
        self._bw_tooltip_managed = True
        self.btn_main._bw_tooltip_managed = True
        self.btn_arrow._bw_tooltip_managed = True
        self._locked_tt_delay_ms = TOOLTIP_DELAY_MS
        self._locked_tt_active = False
        self._locked_tt_timer = QTimer(self)
        self._locked_tt_timer.setSingleShot(True)
        self._locked_tt_timer.timeout.connect(self._flush_locked_tooltip)
        self.installEventFilter(self)
        self.btn_main.installEventFilter(self)
        self.btn_arrow.installEventFilter(self)

    def _schedule_locked_tooltip(self):
        if getattr(self, '_is_assemble_enabled', True):
            return
        from gui.widgets.tooltip import _is_qt_valid, resolve_tooltip_widget
        tip = getattr(self.parent_gui, 'shared_tooltip', None)
        if not _is_qt_valid(tip):
            tip = resolve_tooltip_widget(self)
        if _is_qt_valid(tip) and tip.isVisible():
            if getattr(self, '_locked_tt_active', False):
                return
            self._locked_tt_timer.stop()
            self._flush_locked_tooltip()
        else:
            self._locked_tt_active = False
            self._locked_tt_timer.start(self._locked_tt_delay_ms)

    def _flush_locked_tooltip(self):
        if not getattr(self, '_is_assemble_enabled', True) and self.isVisible():
            from gui.widgets.tooltip import _is_qt_valid, resolve_tooltip_widget
            tip = getattr(self.parent_gui, 'shared_tooltip', None)
            if not _is_qt_valid(tip):
                tip = resolve_tooltip_widget(self)
            if _is_qt_valid(tip):
                tt_text = (
                    self.parent_gui.txt("tt_assembly_locked_transcription")
                    if hasattr(self.parent_gui, 'txt')
                    else "This option is locked until transcription is complete"
                )
                from PySide6.QtGui import QCursor
                tip.show_global(tt_text, QCursor.pos())
                self._locked_tt_active = True

    def _show_locked_tooltip(self):
        self._schedule_locked_tooltip()

    def _hide_locked_tooltip(self):
        self._locked_tt_active = False
        if hasattr(self, '_locked_tt_timer') and self._locked_tt_timer is not None:
            self._locked_tt_timer.stop()
        from gui.widgets.tooltip import _is_qt_valid, resolve_tooltip_widget
        tip = getattr(self.parent_gui, 'shared_tooltip', None)
        if not _is_qt_valid(tip):
            tip = resolve_tooltip_widget(self, create=False)
        if _is_qt_valid(tip):
            tip.hide()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if not getattr(self, '_is_assemble_enabled', True):
            if event.type() == QEvent.Enter:
                self._schedule_locked_tooltip()
            elif event.type() in (QEvent.Leave, QEvent.MouseButtonPress, QEvent.Hide, QEvent.Wheel):
                self._hide_locked_tooltip()
        return super().eventFilter(obj, event)

    def enterEvent(self, event):
        if not getattr(self, '_is_assemble_enabled', True):
            self._schedule_locked_tooltip()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hide_locked_tooltip()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._hide_locked_tooltip()
        super().hideEvent(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)

    def _on_main_click(self):
        if not self._is_assemble_enabled:
            self._show_locked_tooltip()
            return
        self.assembleClicked.emit()

    def _on_arrow_click(self):
        if not self._is_assemble_enabled:
            self._show_locked_tooltip()
            return
        self.set_open(not self.is_open)
        self.toggleDrawerClicked.emit()

    def set_open(self, is_open: bool):
        self.is_open = is_open
        self.btn_arrow.set_open(is_open)
        self.update_style()

    def update_style(self):
        r = config.S(4)
        if not getattr(self, '_is_assemble_enabled', True):
            self.setStyleSheet(f"""
                QFrame#AssembleSplitButtonFrame {{
                    background-color: #2a2a2a;
                    border-radius: {r}px;
                    border: 1px solid #222222;
                }}
            """)
            return

        if self.is_open:
            self.setStyleSheet(f"""
                QFrame#AssembleSplitButtonFrame {{
                    background-color: #11703c;
                    border-top-left-radius: {r}px;
                    border-top-right-radius: {r}px;
                    border-bottom-left-radius: 0px;
                    border-bottom-right-radius: 0px;
                    border: 1px solid #11703c;
                    border-bottom: none;
                }}
                QFrame#AssembleSplitButtonFrame:hover {{
                    background-color: #168f4d;
                }}
            """)
        else:
            self.setStyleSheet(f"""
                QFrame#AssembleSplitButtonFrame {{
                    background-color: #11703c;
                    border-radius: {r}px;
                    border: 1px solid #0a4d28;
                }}
                QFrame#AssembleSplitButtonFrame:hover {{
                    background-color: #168f4d;
                }}
            """)

    def _on_anim_color(self, color):
        r = config.S(4)
        self.setStyleSheet(f"""
            QFrame#AssembleSplitButtonFrame {{
                background-color: {color.name()};
                border-radius: {r}px;
                border: 1px solid {color.name()};
            }}
        """)

    def _on_anim_finished(self):
        if self._is_assemble_enabled:
            self.update_style()

    def set_export_mode(self, is_export: bool):
        """Switches the button between DaVinci Resolve Assemble (split button) and Standalone Export (single button)."""
        self._is_export_mode = bool(is_export)
        from gui.utils import get_export_pixmap
        if is_export:
            self.sep.hide()
            self.btn_arrow.hide()
            text = self.parent_gui.txt("btn_export", "Export") if hasattr(self.parent_gui, 'txt') else "Export"
            self.lbl_main_text.setText(text)
            enabled = getattr(self, '_is_assemble_enabled', True)
            self.lbl_main_icon.setPixmap(get_export_pixmap(config.S(11), "#ffffff" if enabled else "#555555"))
            self.lbl_main_icon.show()
        else:
            self.lbl_main_icon.hide()
            self.sep.show()
            self.btn_arrow.show()
            text = self.parent_gui.txt("btn_assemble", "Assemble") if hasattr(self.parent_gui, 'txt') else "Assemble"
            self.lbl_main_text.setText(text)

    def set_assemble_enabled(self, enabled: bool, custom_text: str = None):
        """Enable or disable the Assemble button with visual transition and dimming."""
        was_disabled = not getattr(self, '_is_assemble_enabled', True)
        self._is_assemble_enabled = enabled
        self.btn_main.setEnabled(enabled)
        self.btn_arrow.setEnabled(enabled)

        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor
        from gui.utils import get_export_pixmap

        if custom_text is not None:
            self.lbl_main_text.setText(custom_text)
            self.lbl_main_icon.hide()
        elif enabled:
            if getattr(self, '_is_export_mode', False):
                self.lbl_main_text.setText(self.parent_gui.txt("btn_export", "Export") if hasattr(self.parent_gui, 'txt') else "Export")
                self.lbl_main_icon.setPixmap(get_export_pixmap(config.S(11), "#ffffff"))
                self.lbl_main_icon.show()
            elif hasattr(self.parent_gui, 'txt'):
                self.lbl_main_icon.hide()
                self.lbl_main_text.setText(self.parent_gui.txt("btn_assemble"))
            else:
                self.lbl_main_icon.hide()
                self.lbl_main_text.setText("Assemble")
        else:
            if getattr(self, '_is_export_mode', False):
                self.lbl_main_icon.setPixmap(get_export_pixmap(config.S(11), "#555555"))

        r = config.S(4)
        if not enabled:
            self._color_anim.stop()
            self._hide_locked_tooltip()
            self.btn_main.setCursor(Qt.CursorShape.ForbiddenCursor)
            self.btn_arrow.setCursor(Qt.CursorShape.ForbiddenCursor)
            self.sep.setStyleSheet("background-color: #222222; border: none;")
            self.setStyleSheet(f"""
                QFrame#AssembleSplitButtonFrame {{
                    background-color: #2a2a2a;
                    border-radius: {r}px;
                    border: 1px solid #222222;
                }}
            """)
            self.lbl_main_text.setStyleSheet(f"""
                QLabel {{
                    color: #555555;
                    font-weight: bold;
                    font-family: "{config.UI_FONT_NAME}";
                    font-size: {config.FS_PX(10)}px;
                    background: transparent;
                    border: none;
                }}
            """)
            self.btn_arrow.update()
        else:
            self._hide_locked_tooltip()
            self.btn_main.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_arrow.setCursor(Qt.CursorShape.PointingHandCursor)
            self.sep.setStyleSheet("background-color: rgba(255, 255, 255, 0.3); border: none;")
            self.lbl_main_text.setStyleSheet(f"""
                QLabel {{
                    color: #ffffff;
                    font-weight: bold;
                    font-family: "{config.UI_FONT_NAME}";
                    font-size: {config.FS_PX(10)}px;
                    background: transparent;
                    border: none;
                }}
            """)
            self.btn_arrow.update()

            if was_disabled:
                # Trigger smooth fade-in animation from #2a2a2a to #11703c
                self._color_anim.stop()
                self._color_anim.setStartValue(QColor("#2a2a2a"))
                self._color_anim.setEndValue(QColor("#11703c"))
                self._color_anim.start()
            else:
                self.update_style()
