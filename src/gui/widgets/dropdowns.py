#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: dropdowns.py
ROLE: GUI Widget
DESCRIPTION:
Screen-clamped dropdown popup widgets with facade QFrame lookup for test compatibility.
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
from .inputs import CustomCheckBox
from ..utils import is_valid_qobj

def _popup_scrollbar_css():
    return config.scrollbar_qss(6)

def _resolve_qframe():
    """Resolves QFrame through gui.widgets.buttons so existing test patches keep working."""
    return getattr(sys.modules.get("gui.widgets.buttons"), "QFrame", QFrame)


def _position_popup_on_screen(anchor, popup, popup_w: int, popup_h: int, mode: str = "overlap", gap: int = 2) -> QPoint:
    """Computes a screen-clamped top-left global QPoint for a dropdown popup.

    # INVARIANT: Dropdown popups must resolve the monitor under the anchor widget
    # (multi-monitor safe), flip above the anchor when overflowing the bottom edge,
    # and stay clamped within availableGeometry() with a 4px margin on all edges.
    """
    anchor_tl = anchor.mapToGlobal(QPoint(0, 0))
    anchor_w = int(anchor.width())
    anchor_h = int(anchor.height())
    pw = max(1, int(popup_w))
    ph = max(1, int(popup_h))

    if mode == "below":
        x = anchor_tl.x()
        y = anchor_tl.y() + anchor_h + gap
    elif mode == "centered_below":
        x = anchor_tl.x() + (anchor_w - pw) // 2
        y = anchor_tl.y() + anchor_h + gap
    else:  # "overlap"
        x = anchor_tl.x()
        y = anchor_tl.y()

    screen = None
    try:
        screen = QGuiApplication.screenAt(anchor_tl)
    except Exception:
        screen = None
    if screen is None and hasattr(anchor, "screen"):
        try:
            screen = anchor.screen()
        except Exception:
            screen = None
    if screen is None:
        try:
            screen = QGuiApplication.primaryScreen()
        except Exception:
            screen = None

    if screen is not None:
        avail = screen.availableGeometry()
        if y + ph > avail.bottom() - 4:
            if mode == "overlap":
                y = anchor_tl.y() - (ph - anchor_h)
            else:
                y = anchor_tl.y() - ph - gap
        max_x = max(avail.left() + 4, avail.right() - pw - 4)
        max_y = max(avail.top() + 4, avail.bottom() - ph - 4)
        x = max(avail.left() + 4, min(x, max_x))
        y = max(avail.top() + 4, min(y, max_y))

    return QPoint(int(x), int(y))


class CustomDropdown(QPushButton):
    valueChanged = Signal(str)
    def __init__(self, options_list, parent=None, options_getter=None):
        super().__init__(parent=parent)
        self.options_list = list(options_list)
        self.options_getter = options_getter
        self.max_visible_items = 5
        self._opacity = 1.0
        self._last_align_text = ""
        self._last_style_key = None
        self.setCursor(Qt.PointingHandCursor)
        self.setText(self.txt("txt_select"))

    def setText(self, text):
        self._full_text = str(text)
        super().setText(text)
        self._update_text_alignment(text)

    def set_opacity(self, val: float) -> None:
        """Smoothly blends dropdown surface, text, and border colors without QGraphicsOpacityEffect."""
        self._opacity = max(0.0, min(1.0, float(val)))
        self._apply_dropdown_style(getattr(self, "_last_align_text", self.text()))
        is_dim = self._opacity < 0.9 or not self.isEnabled()
        target_cursor = Qt.ArrowCursor if is_dim else Qt.PointingHandCursor
        if self.cursor().shape() != target_cursor:
            self.setCursor(target_cursor)
        self.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            is_dim = getattr(self, "_opacity", 1.0) < 0.9 or not self.isEnabled()
            target_cursor = Qt.ArrowCursor if is_dim else Qt.PointingHandCursor
            if self.cursor().shape() != target_cursor:
                self.setCursor(target_cursor)

    def paintEvent(self, event):
        painter = QStylePainter(self)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        op = float(getattr(self, "_opacity", 1.0))
        if op < 0.99:
            # Colors are already interpolated via _blend_hex; keep enabled paint state
            # during transition so Fusion doesn't snap/etch disabled text across 0.9.
            opt.state |= QStyle.State_Enabled
            opt.state &= ~(QStyle.State_MouseOver | QStyle.State_HasFocus | QStyle.State_Sunken)
        pad_x = config.S(10) if bool(self.property("large_input")) else config.S(8)
        pad_right = self.property("pad_right")
        pad_r = int(pad_right) if pad_right is not None else pad_x
        avail = self.width() - pad_x - pad_r - config.S(4)
        if avail > config.S(20) and opt.text:
            fm = opt.fontMetrics
            opt.text = fm.elidedText(opt.text, Qt.ElideRight, avail)
        painter.drawControl(QStyle.CE_PushButton, opt)

    def _update_text_alignment(self, text):
        self._last_align_text = text
        self._apply_dropdown_style(text)

    def _apply_dropdown_style(self, text, bg_blend: str = "#222222"):
        rtl_names = [config.SUPPORTED_LANGUAGES.get(code, code) for code in getattr(config, 'RTL_LANGUAGES', set())]
        is_rtl = str(text) in rtl_names or any("\u0590" <= c <= "\u08ff" or "\ufb1d" <= c <= "\ufeff" for c in str(text))
        align_str = "right" if is_rtl else "left"
        is_large = bool(self.property("large_input"))
        fs = config.FS_PX(10.5) if is_large else config.FS_PX(9.5)
        pad_x = config.S(10) if is_large else config.S(8)
        pad_right = self.property("pad_right")
        pad_r = int(pad_right) if pad_right is not None else pad_x
        rad = config.S(4) if is_large else config.S(3)
        h = (config.S(38) if is_large else config.S(30)) - 2
        op = max(0.0, min(1.0, float(getattr(self, "_opacity", 1.0))))
        bg_c = _blend_hex("#1e1e1e", bg_blend, op)
        fg_c = _blend_hex("#d4d4d4", bg_blend, op)
        bd_c = _blend_hex("#3a3a3a", bg_blend, op)
        eff_dis_op = op if op < 0.99 else 0.35
        dis_bg = _blend_hex("#1e1e1e", bg_blend, eff_dis_op)
        dis_fg = _blend_hex("#d4d4d4", bg_blend, eff_dis_op)
        dis_bd = _blend_hex("#3a3a3a", bg_blend, eff_dis_op)
        hover_bd = config.BTN_BG if op >= 0.9 else bd_c
        style_key = (align_str, is_large, pad_r, fs, rad, h, bg_c, fg_c, bd_c, dis_bg, dis_fg, dis_bd, hover_bd)
        if style_key == getattr(self, "_last_style_key", None):
            return
        self._last_style_key = style_key
        self.setStyleSheet(f"""
            QPushButton {{
                background-color: {bg_c};
                color: {fg_c};
                text-align: {align_str};
                padding: 0px {pad_r}px 0px {pad_x}px;
                border: 1px solid {bd_c};
                border-radius: {rad}px;
                min-height: {h}px;
                max-height: {h}px;
                height: {h}px;
                font-family: "{config.UI_FONT_NAME}", sans-serif;
                font-size: {fs}px;
            }}
            QPushButton:hover {{ border-color: {hover_bd}; }}
            QPushButton:disabled {{
                background-color: {dis_bg};
                color: {dis_fg};
                border-color: {dis_bd};
            }}
        """)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            popup = getattr(self, "_active_popup", None)
            if popup is not None and is_valid_qobj(popup):
                popup.close()
                return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        if (
            event.button() != Qt.LeftButton
            or not self.isEnabled()
            or getattr(self, "_opacity", 1.0) < 0.9
        ):
            event.ignore()
            return
        super().mousePressEvent(event)

        _QF = _resolve_qframe()
        popup = _QF(None, Qt.Popup | Qt.FramelessWindowHint)
        popup.setAttribute(Qt.WA_DeleteOnClose)
        self._active_popup = popup

        def _on_popup_closed():
            if not is_valid_qobj(self):
                return
            self._active_popup = None
            try:
                self.setDown(False)
                self.clearFocus()
                self.setAttribute(Qt.WA_UnderMouse, False)
                self.style().unpolish(self)
                self.style().polish(self)
                self.update()
            except RuntimeError:
                pass

        popup.destroyed.connect(lambda *_: _on_popup_closed())
        orig_hide = popup.hideEvent
        def _popup_hide(ev):
            _on_popup_closed()
            if orig_hide:
                orig_hide(ev)
        popup.hideEvent = _popup_hide
        popup.setStyleSheet(f"""
            QFrame {{
                background-color: #1e1e1e;
                border: 1px solid #2e2e2e;
                border-radius: 0px;
                padding: 0px;
                margin: 0px;
            }}
        """)
        
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        
        btn_h = self.height()
        btn_w = self.width()

        rtl_names = [config.SUPPORTED_LANGUAGES.get(code, code) for code in getattr(config, 'RTL_LANGUAGES', set())]
        is_rtl_hdr = str(self.text()) in rtl_names or any("\u0590" <= c <= "\u08ff" or "\ufb1d" <= c <= "\ufeff" for c in str(self.text()))
        hdr_align = "right" if is_rtl_hdr else "left"
        fake_header = QPushButton(self.text())
        fake_header.setFixedHeight(btn_h)
        fake_header.setCursor(Qt.PointingHandCursor)
        fake_header.setStyleSheet(f"""
            QPushButton {{
                background-color: #1e1e1e;
                color: #d4d4d4;
                text-align: {hdr_align};
                padding: {config.S(4)}px {config.S(8)}px;
                border: none;
                border-bottom: 1px solid #3a3a3a;
                border-radius: 0px;
                min-height: {config.S(20)}px;
                font-family: "{config.UI_FONT_NAME}", sans-serif;
                font-size: {config.FS_PX(9.5)}px;
            }}
            QPushButton:hover {{ border-color: {config.BTN_BG}; background-color: #2a2d2e; }}
        """)
        fake_header.clicked.connect(popup.close)
        layout.addWidget(fake_header)

        list_widget = QListWidget()
        list_widget.setFrameShape(QFrame.Shape.NoFrame)
        from gui.widgets.delegates import MarqueeItemDelegate
        list_widget.setItemDelegate(MarqueeItemDelegate(list_widget, padding=config.S(8), row_height=config.S(26)))
        items = self.options_getter() if (hasattr(self, 'options_getter') and callable(self.options_getter)) else self.options_list
        list_widget.addItems(items)
        rtl_names = [config.SUPPORTED_LANGUAGES.get(code, code) for code in getattr(config, 'RTL_LANGUAGES', set())]
        for i in range(list_widget.count()):
            item = list_widget.item(i)
            if item.text() in rtl_names:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        list_widget.setStyleSheet(f"""
            QListWidget {{
                border: none;
                padding: 0px;
                margin: 0px;
                outline: none;
                background: transparent;
                color: #d4d4d4;
                font-family: "{config.UI_FONT_NAME}", sans-serif;
                font-size: {config.FS_PX(9.5)}px;
            }}
            QListWidget::item {{
                padding: 0px {config.S(8)}px;
                min-height: {config.S(26)}px;
                height: {config.S(26)}px;
                border: none;
            }}
            QListWidget::item:selected {{ background-color: #333333; color: #ffffff; }}
            QListWidget::item:focus {{ border: none; outline: none; }}
            QListWidget::item:hover {{ background-color: #333333; color: #ffffff; }}
            {_popup_scrollbar_css()}
        """)
        list_widget.itemClicked.connect(lambda item: self._on_item_clicked(item, popup))
        list_widget.installEventFilter(self)
        popup.installEventFilter(self)
        layout.addWidget(list_widget)
        
        row_h = config.S(26)
        display_count = min(self.max_visible_items, list_widget.count())
        list_height = display_count * row_h
        list_widget.setFixedHeight(list_height)
        
        total_h = list_height + btn_h + 2
        popup.setFixedHeight(total_h)
        popup.setFixedWidth(btn_w)

        popup_pos = _position_popup_on_screen(self, popup, btn_w, total_h, mode="overlap")
        popup.setGeometry(popup_pos.x(), popup_pos.y(), btn_w, total_h)
        popup.show()
        popup.move(popup_pos)

    def setValue(self, text):
        self.setText(text)
        self.valueChanged.emit(text)

    def _on_item_clicked(self, item, popup):
        self.setValue(item.text())
        popup.close()

    def currentText(self):
        return self.text()

class TitleDropdown(CustomDropdown):
    def __init__(self, options_list, parent=None):
        super().__init__(options_list, parent)
        self.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                color: #aaaaaa;
                text-align: left;
                border: none;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9)}px;
                padding: {config.S(2)}px {config.S(20)}px {config.S(2)}px {config.S(8)}px;
            }}
            QPushButton:hover {{ color: #ffffff; }}
            QPushButton:pressed {{ background: transparent; color: #ffffff; }}
        """)

    def setText(self, text):
        if text is None:
            text = ""
        clean_text = str(text).replace("  ▾", "").strip()
        super().setText(clean_text)
        if getattr(self.window(), '_update_mac_chapter_menu', None):
            self.window()._update_mac_chapter_menu()

    def currentText(self):
        return super().currentText().replace("  ▾", "").strip()

    def paintEvent(self, event):
        super().paintEvent(event)
        from ..utils import get_vector_pixmap
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        sz = config.S(10)
        col = "#ffffff" if self.underMouse() else "#aaaaaa"
        dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 2.0
        pix = get_vector_pixmap("chevron_down", size=sz, color=col, dpr=dpr)
        if not pix.isNull():
            x = self.width() - sz - config.S(6)
            y = (self.height() - sz) // 2 + config.S(1)
            p.drawPixmap(x, y, pix)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.isEnabled():
            event.ignore()
            return
        _QF = _resolve_qframe()
        popup = _QF(self, Qt.Popup | Qt.FramelessWindowHint)
        popup.setAttribute(Qt.WA_DeleteOnClose)
        popup.setStyleSheet(f"""
            QFrame {{
                background-color: #1a1a1a;
                border: 1px solid #2e2e2e;
                border-radius: 0px;
                padding: 0px;
                margin: 0px;
            }}
        """)
        
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        
        list_widget = QListWidget()
        list_widget.setFrameShape(QFrame.Shape.NoFrame)
        list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        from gui.widgets.delegates import MarqueeItemDelegate
        list_widget.setItemDelegate(MarqueeItemDelegate(list_widget, padding=config.S(8), row_height=config.S(26)))
        list_widget.addItems(self.options_list)
        list_widget.setStyleSheet(f"""
            QListWidget {{
                border: none;
                padding: 0px;
                margin: 0px;
                outline: none;
                background: transparent;
                color: #b0b0b0;
                font-size: {config.FS_PX(9)}px;
            }}
            QListWidget::item {{
                height: {config.S(26)}px;
                padding: 0px {config.S(8)}px;
                border: none;
            }}
            QListWidget::item:selected {{
                background-color: #171717;
                color: #1ed760;
                font-weight: bold;
            }}
            QListWidget::item:focus {{
                border: none;
                outline: none;
            }}
            QListWidget::item:hover {{
                background-color: #222222;
                color: #ffffff;
            }}
            QListWidget::item:selected:hover {{
                background-color: #171717;
                color: #1ed760;
            }}
            {_popup_scrollbar_css()}
        """)
        
        cur = self.currentText()
        for row in range(list_widget.count()):
            if list_widget.item(row).text() == cur:
                list_widget.setCurrentRow(row)
                break

        list_widget.itemClicked.connect(lambda item: self._on_item_clicked(item, popup))
        layout.addWidget(list_widget)
        
        row_h = config.S(26)
        display_count = list_widget.count()
        list_height = display_count * row_h
        list_widget.setFixedHeight(list_height)
        popup_h = list_height + 2
        popup_w = self.width()
        popup.setFixedHeight(popup_h)
        popup.setFixedWidth(popup_w)
        popup_pos = _position_popup_on_screen(self, popup, popup_w, popup_h, mode="below", gap=2)
        popup.move(popup_pos)
        popup.show()

class SpeedDropdown(QPushButton):
    currentTextChanged = Signal(str)
    valueChanged = Signal(str)

    def __init__(self, options_list=None, parent=None):
        super().__init__(parent=parent)
        self.options_list = list(options_list) if options_list else []
        self._current_text = ""
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                color: #b0b0b0;
                font-weight: 600;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9)}px;
                padding: {config.S(4)}px;
                text-align: center;
            }}
            QPushButton:hover {{
                color: #1ed760;
            }}
        """)

    def addItems(self, items):
        self.options_list.extend(items)
        if items and not self._current_text:
            self.setCurrentText(items[0])

    def setCurrentText(self, text):
        self._current_text = text
        self.setText(text)
        self.currentTextChanged.emit(text)
        self.valueChanged.emit(text)

    def currentText(self):
        return self._current_text if self._current_text else self.text()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.isEnabled() or not self.options_list:
            event.ignore()
            return
        _QF = _resolve_qframe()
        popup = _QF(self, Qt.Popup | Qt.FramelessWindowHint)
        popup.setAttribute(Qt.WA_DeleteOnClose)
        popup.setStyleSheet(f"""
            QFrame {{
                background-color: #1a1a1a;
                border: 1px solid #2e2e2e;
                border-radius: 0px;
                padding: 0px;
                margin: 0px;
            }}
        """)
        
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        
        list_widget = QListWidget()
        list_widget.setFrameShape(QFrame.Shape.NoFrame)
        list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_widget.addItems(self.options_list)
        list_widget.setStyleSheet(f"""
            QListWidget {{
                border: none;
                padding: 0px;
                margin: 0px;
                outline: none;
                background: transparent;
                color: #b0b0b0;
                font-size: {config.FS_PX(9)}px;
            }}
            QListWidget::item {{
                height: {config.S(26)}px;
                padding: 0px {config.S(8)}px;
                border: none;
                text-align: center;
            }}
            QListWidget::item:selected {{
                background-color: #171717;
                color: #1ed760;
                font-weight: bold;
            }}
            QListWidget::item:focus {{
                border: none;
                outline: none;
            }}
            QListWidget::item:hover {{
                background-color: #222222;
                color: #ffffff;
            }}
            QListWidget::item:selected:hover {{
                background-color: #171717;
                color: #1ed760;
            }}
        """)
        
        cur = self.currentText()
        for row in range(list_widget.count()):
            if list_widget.item(row).text() == cur:
                list_widget.setCurrentRow(row)
                break

        def _on_item_clicked(item):
            self.setCurrentText(item.text())
            popup.close()

        list_widget.itemClicked.connect(_on_item_clicked)
        layout.addWidget(list_widget)
        
        row_h = config.S(26)
        display_count = list_widget.count()
        list_height = display_count * row_h
        list_widget.setFixedHeight(list_height)
        popup_w = max(self.width(), config.S(64))
        popup_h = list_height + 2
        popup.setFixedHeight(popup_h)

        popup_pos = _position_popup_on_screen(self, popup, popup_w, popup_h, mode="centered_below", gap=2)
        popup.setGeometry(popup_pos.x(), popup_pos.y(), popup_w, popup_h)
        popup.show()

class MultiSelectDropdown(QPushButton):
    valueChanged = Signal(list)
    def __init__(self, options_list, parent=None):
        super().__init__(parent=parent)
        self._options_source = options_list
        if callable(options_list):
            self.options_list = []
        else:
            self.options_list = list(options_list)
        self.selected_items = set(self.options_list)
        self._popup = None
        self.setCursor(Qt.PointingHandCursor)
        self.setText(self.txt("txt_all_tracks") if self.options_list else self.txt("msg_no_audio_tracks_detected"))
        self.update_style()

    def update_style(self):
        is_large = bool(self.property("large_input"))
        fs = config.FS_PX(10.5) if is_large else config.FS_PX(9.5)
        pad_x = config.S(10) if is_large else config.S(8)
        rad = config.S(4) if is_large else config.S(3)
        h = (config.S(38) if is_large else config.S(30)) - 2
        self.setStyleSheet(f"""
            QPushButton {{
                background-color: #1e1e1e; color: #d4d4d4; text-align: left;
                padding: 0px {pad_x}px; border: 1px solid #3a3a3a;
                border-radius: {rad}px;
                min-height: {h}px; max-height: {h}px; height: {h}px;
                font-family: "{config.UI_FONT_NAME}"; font-size: {fs}px;
            }}
            QPushButton:hover {{ border-color: {config.BTN_BG}; }}
        """)

    def mousePressEvent(self, event):
        if not self.isEnabled() or event.button() != Qt.LeftButton:
            event.ignore()
            return
        super().mousePressEvent(event)
        self.show_popup()

    def keyPressEvent(self, event):
        if not self.isEnabled():
            event.ignore()
            return
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.show_popup()
            return
        super().keyPressEvent(event)

    def show_popup(self):
        if callable(self._options_source) and not self.options_list:
            self.options_list = list(self._options_source())

        try:
            from shiboken6 import isValid
            if getattr(self, '_popup', None) is not None and isValid(self._popup) and self._popup.isVisible():
                self._popup.close()
                self._popup = None
                return
        except Exception:
            self._popup = None

        _QF = _resolve_qframe()
        self._popup = _QF(None, Qt.Popup | Qt.FramelessWindowHint)
        self._popup.setAttribute(Qt.WA_DeleteOnClose)

        def _on_popup_closed():
            if not is_valid_qobj(self):
                return
            setattr(self, '_popup', None)
            try:
                self.setDown(False)
                self.clearFocus()
                self.setAttribute(Qt.WA_UnderMouse, False)
                self.style().unpolish(self)
                self.style().polish(self)
                self.update()
            except Exception:
                pass

        self._popup.destroyed.connect(lambda *_: _on_popup_closed())
        orig_hide = self._popup.hideEvent
        def _popup_hide(ev):
            _on_popup_closed()
            if orig_hide:
                orig_hide(ev)
        self._popup.hideEvent = _popup_hide
        self._popup.setStyleSheet("QFrame { background-color: #1e1e1e; border: 1px solid #2e2e2e; border-radius: 0px; padding: 0px; margin: 0px; }")

        layout = QVBoxLayout(self._popup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        list_widget = QListWidget()
        list_widget.setFrameShape(QFrame.Shape.NoFrame)
        list_widget.setStyleSheet(f"""
            QListWidget {{
                background-color: transparent; border: none; padding: 0px; margin: 0px; outline: none;
            }}
            QListWidget::item {{
                background: transparent; border: none; padding: 0px; margin: 0px; outline: none;
            }}
            QListWidget::item:hover {{
                background-color: #2a2d2e;
            }}
            QListWidget::item:selected {{
                background-color: #2a2d2e;
            }}
            {_popup_scrollbar_css()}
        """)

        class CustomCheckItemWidget(CustomCheckBox):
            def __init__(self, text, checked=False, parent=None):
                super().__init__(text, checked=checked, parent=parent)
                self.layout().setContentsMargins(config.S(8), 0, config.S(8), 0)

            def mousePressEvent(self, event):
                event.ignore()

        if not self.selected_items and self.options_list:
            self.selected_items = set(self.options_list)

        from PySide6.QtCore import QSize
        items_to_show = self.options_list if self.options_list else [self.txt("msg_no_audio_tracks_detected")]
        is_empty = not self.options_list

        for opt in items_to_show:
            item = QListWidgetItem(list_widget)
            item.setSizeHint(QSize(0, config.S(28)))
            if is_empty:
                lbl = QLabel(opt)
                lbl.setStyleSheet(f"color: #777; font-style: italic; padding: 0px {config.S(8)}px; font-size: {config.FS_PX(9)}px;")
                list_widget.setItemWidget(item, lbl)
            else:
                widget = CustomCheckItemWidget(opt, opt in self.selected_items)
                list_widget.setItemWidget(item, widget)

        layout.addWidget(list_widget)
        
        if not is_empty:
            def _on_item_clicked(it):
                w = list_widget.itemWidget(it)
                if w and hasattr(w, 'toggle'):
                    w.toggle()
                    self._on_toggled(w.opt_text, w.isChecked())
            list_widget.itemClicked.connect(_on_item_clicked)

        display_count = min(5, len(items_to_show))
        list_height = display_count * config.S(28)
        list_widget.setFixedHeight(list_height)
        popup_h = list_height + 2
        popup_w = self.width()
        self._popup.setFixedHeight(popup_h)

        popup_pos = _position_popup_on_screen(self, self._popup, popup_w, popup_h, mode="below", gap=0)
        self._popup.setGeometry(popup_pos.x(), popup_pos.y(), popup_w, popup_h)
        self._popup.show()
        self._popup.move(popup_pos)

    def _on_toggled(self, text, checked):
        if checked: self.selected_items.add(text)
        else: self.selected_items.discard(text)

        if not self.selected_items or len(self.selected_items) == len(self.options_list):
            self.setText(self.txt("txt_all_tracks"))
        else:
            self.setText(", ".join(sorted(self.selected_items)))
        self.valueChanged.emit(list(self.selected_items))

class SearchableDropdown(QPushButton):
    valueChanged = Signal(str)
    def __init__(self, options_list, parent=None):
        super().__init__(parent=parent)
        self._options_source = options_list
        if callable(options_list):
            self.options_list = []
        else:
            self.options_list = list(options_list)
        self._disabled_items = {}
        self._active_disabled_tip = None
        self._last_disabled_tip_text = ""
        self.setCursor(Qt.PointingHandCursor)
        self.setText(self.txt("txt_select"))

    def set_disabled_items(self, disabled_map=None):
        """Marks specific option labels as disabled with an IDETooltip hover explanation."""
        self._disabled_items = dict(disabled_map or {})

    @staticmethod
    def _is_item_enabled(item) -> bool:
        return item is not None and bool(item.flags() & Qt.ItemIsEnabled)

    def _hide_disabled_tooltip(self):
        self._last_disabled_tip_text = ""
        tip = getattr(self, "_active_disabled_tip", None)
        self._active_disabled_tip = None
        if tip is not None and is_valid_qobj(tip):
            try:
                tip.hide()
            except Exception:
                pass

    def _show_disabled_tooltip_for_item(self, item):
        if item is None:
            self._hide_disabled_tooltip()
            return
        tt_text = str(self._disabled_items.get(item.text()) or "").strip()
        if not tt_text:
            self._hide_disabled_tooltip()
            return
        if (
            tt_text == self._last_disabled_tip_text
            and is_valid_qobj(self._active_disabled_tip)
            and self._active_disabled_tip.isVisible()
        ):
            return
        from gui.widgets.tooltip import resolve_tooltip_widget
        tip = resolve_tooltip_widget(self, create=True)
        if tip is None:
            return
        try:
            lw = self.list_widget
            vp = lw.viewport()
            item_rect = lw.visualItemRect(item)
            global_tl = vp.mapToGlobal(item_rect.topLeft())
            global_tr = vp.mapToGlobal(item_rect.topRight())
            tip.prepare_content(tt_text, screen_pos=global_tl)
            gap = config.S(6)
            margin = config.S(10)
            tw, th = tip.width(), tip.height()
            x = global_tr.x() + gap
            y = global_tl.y() + (item_rect.height() - th) // 2
            scr = QGuiApplication.screenAt(global_tl) or QGuiApplication.primaryScreen()
            if scr is not None:
                avail = scr.availableGeometry()
                if x + tw > avail.right() - margin:
                    alt_x = global_tl.x() - tw - gap
                    x = alt_x if alt_x >= avail.left() + margin else (avail.right() - tw - margin + 1)
                x = max(avail.left() + margin, min(x, avail.right() - tw - margin + 1))
                y = max(avail.top() + margin, min(y, avail.bottom() - th - margin + 1))
            tip.move(int(x), int(y))
            tip.show()
            tip.raise_()
            self._active_disabled_tip = tip
            self._last_disabled_tip_text = tt_text
        except Exception:
            self._hide_disabled_tooltip()

    def setText(self, text):
        super().setText(text)
        self._update_text_alignment(text)

    def _update_text_alignment(self, text):
        rtl_names = [config.SUPPORTED_LANGUAGES.get(code, code) for code in getattr(config, 'RTL_LANGUAGES', set())]
        is_rtl = str(text) in rtl_names or any("\u0590" <= c <= "\u08ff" or "\ufb1d" <= c <= "\ufeff" for c in str(text))
        align_str = "right" if is_rtl else "left"
        is_large = bool(self.property("large_input"))
        fs = config.FS_PX(10.5) if is_large else config.FS_PX(9.5)
        pad_x = config.S(10) if is_large else config.S(8)
        rad = config.S(4) if is_large else config.S(3)
        h = (config.S(38) if is_large else config.S(30)) - 2
        self.setStyleSheet(f"""
            QPushButton {{
                background-color: #1e1e1e;
                color: #d4d4d4;
                text-align: {align_str};
                padding: 0px {pad_x}px;
                border: 1px solid #3a3a3a;
                border-radius: {rad}px;
                min-height: {h}px;
                max-height: {h}px;
                height: {h}px;
                font-family: "{config.UI_FONT_NAME}", sans-serif;
                font-size: {fs}px;
            }}
            QPushButton:hover {{ border-color: {config.BTN_BG}; }}
        """)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.isEnabled():
            event.ignore()
            return
        super().mousePressEvent(event)
        
        if callable(self._options_source) and not self.options_list:
            self.options_list = list(self._options_source())

        _QF = _resolve_qframe()
        self.popup = _QF(None, Qt.Popup | Qt.FramelessWindowHint)
        self.popup.setAttribute(Qt.WA_DeleteOnClose)

        def _on_popup_closed():
            if not is_valid_qobj(self):
                return
            self._hide_disabled_tooltip()
            try:
                self.setDown(False)
                self.clearFocus()
                self.setAttribute(Qt.WA_UnderMouse, False)
                self.style().unpolish(self)
                self.style().polish(self)
                self.update()
            except RuntimeError:
                pass

        self.popup.destroyed.connect(lambda *_: _on_popup_closed())
        orig_hide = self.popup.hideEvent
        def _popup_hide(ev):
            _on_popup_closed()
            if orig_hide:
                orig_hide(ev)
        self.popup.hideEvent = _popup_hide
        self.popup.setStyleSheet(f"""
            QFrame {{
                background-color: #1e1e1e;
                border: 1px solid #2e2e2e;
                border-radius: 0px;
                padding: 0px;
                margin: 0px;
            }}
        """)
        
        layout = QVBoxLayout(self.popup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        
        self.list_widget = QListWidget()
        self.list_widget.setFrameShape(QFrame.Shape.NoFrame)
        from gui.widgets.delegates import MarqueeItemDelegate
        self.list_widget.setItemDelegate(MarqueeItemDelegate(self.list_widget, padding=config.S(8), row_height=config.S(26)))
        self.list_widget.addItems(self.options_list)
        
        rtl_names = [config.SUPPORTED_LANGUAGES.get(code, code) for code in getattr(config, 'RTL_LANGUAGES', set())]
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item.text() in rtl_names:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if item.text() in self._disabled_items:
                item.setFlags(item.flags() & ~(Qt.ItemIsEnabled | Qt.ItemIsSelectable))
                item.setForeground(QColor("#666666"))
        self.list_widget.setStyleSheet(f"""
            QListWidget {{
                border: none;
                padding: 0px;
                margin: 0px;
                outline: none;
                background: transparent;
                color: #d4d4d4;
                font-family: "{config.UI_FONT_NAME}", sans-serif;
                font-size: {config.FS_PX(9.5)}px;
            }}
            QListWidget::item {{
                padding: 0px {config.S(8)}px;
                min-height: {config.S(26)}px;
                height: {config.S(26)}px;
                border: none;
            }}
            QListWidget::item:selected {{ background-color: #333333; color: #ffffff; }}
            QListWidget::item:focus {{ border: none; outline: none; }}
            QListWidget::item:hover {{ background-color: #333333; color: #ffffff; }}
            QListWidget::item:disabled {{ color: #666666; background-color: transparent; }}
            {_popup_scrollbar_css()}
        """)
        self.list_widget.viewport().setMouseTracking(True)
        self.list_widget.viewport().installEventFilter(self)
        self.popup.installEventFilter(self)
        self.list_widget.itemClicked.connect(lambda item: self._on_item_clicked(item, self.popup))
        
        self.line_edit = QLineEdit()
        self.line_edit.setPlaceholderText(self.txt("ph_search"))
        self.line_edit.setFixedHeight(self.height())
        self.line_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.line_edit.setStyleSheet(f"""
            QLineEdit {{
                border: none;
                border-bottom: 1px solid #3a3a3a;
                padding: {config.S(6)}px {config.S(8)}px;
                color: #d4d4d4;
                background: transparent;
                outline: none;
                font-family: "{config.UI_FONT_NAME}", sans-serif;
                font-size: {config.FS_PX(9.5)}px;
            }}
            QLineEdit:focus {{
                border-bottom: 1px solid #555555;
            }}
        """)
        self.line_edit.textChanged.connect(self._on_text_changed)
        self.line_edit.installEventFilter(self)
        self._filter_timer = QTimer(self.popup)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(160)
        self._filter_timer.timeout.connect(self._apply_filter)
        layout.addWidget(self.line_edit)
        
        layout.addWidget(self.list_widget)
        
        self._update_height(self.list_widget.count(), False)
        
        self.line_edit.setFocus()

        popup_pos = _position_popup_on_screen(
            self, self.popup, self.width(), self.popup.height(), mode="overlap"
        )
        self.popup.setGeometry(popup_pos.x(), popup_pos.y(), self.width(), self.popup.height())
        self.popup.show()
        self.popup.move(popup_pos)

    def _on_text_changed(self, text):
        if hasattr(self, '_filter_timer') and self._filter_timer is not None:
            if not text.strip():
                self._filter_timer.stop()
                self._apply_filter()
                return
            self._filter_timer.start()
            return
        self._apply_filter()

    def _apply_filter(self):
        if not hasattr(self, 'list_widget') or not hasattr(self, 'line_edit'):
            return
        text = self.line_edit.text()
        search_str = text.lower()
        visible_count = 0
        first_visible = None

        self.list_widget.setUpdatesEnabled(False)
        try:
            for i in range(self.list_widget.count()):
                item = self.list_widget.item(i)
                if search_str in item.text().lower():
                    item.setHidden(False)
                    visible_count += 1
                    if not first_visible and self._is_item_enabled(item):
                        first_visible = item
                else:
                    item.setHidden(True)

            if first_visible:
                self.list_widget.setCurrentItem(first_visible)
            else:
                self.list_widget.setCurrentItem(None)
        finally:
            self.list_widget.setUpdatesEnabled(True)

        self._update_height(visible_count, is_searching=bool(text.strip()))

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent, Qt
        lw = getattr(self, "list_widget", None)
        popup = getattr(self, "popup", None)
        if lw is not None and is_valid_qobj(lw):
            try:
                vp = lw.viewport()
            except RuntimeError:
                vp = None
            if obj is vp:
                etype = event.type()
                if etype == QEvent.MouseMove:
                    pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
                    item = lw.itemAt(pos)
                    if item is not None and not self._is_item_enabled(item):
                        self._show_disabled_tooltip_for_item(item)
                    else:
                        self._hide_disabled_tooltip()
                elif etype in (QEvent.Leave, QEvent.Hide):
                    self._hide_disabled_tooltip()
        if obj is popup and event.type() == QEvent.Hide:
            self._hide_disabled_tooltip()
        if obj == getattr(self, "line_edit", None) and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                if popup is not None and is_valid_qobj(popup):
                    popup.close()
                return True
            if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Enter, Qt.Key_Return):
                if hasattr(self, '_filter_timer') and self._filter_timer.isActive():
                    self._filter_timer.stop()
                    self._apply_filter()
            if event.key() == Qt.Key_Up:
                self._move_selection(-1)
                return True
            elif event.key() == Qt.Key_Down:
                self._move_selection(1)
                return True
            elif event.key() in (Qt.Key_Enter, Qt.Key_Return):
                self._select_current_visible(self.popup)
                return True
        return super().eventFilter(obj, event)

    def _move_selection(self, step):
        visible_items = [
            self.list_widget.item(i)
            for i in range(self.list_widget.count())
            if not self.list_widget.item(i).isHidden() and self._is_item_enabled(self.list_widget.item(i))
        ]
        if not visible_items:
            return
        
        current = self.list_widget.currentItem()
        if current in visible_items:
            idx = visible_items.index(current)
            new_idx = max(0, min(len(visible_items) - 1, idx + step))
            self.list_widget.setCurrentItem(visible_items[new_idx])
        else:
            self.list_widget.setCurrentItem(visible_items[0])

    def _select_current_visible(self, popup):
        current = self.list_widget.currentItem()
        if current and not current.isHidden() and self._is_item_enabled(current):
            self.setText(current.text())
            self.valueChanged.emit(current.text())
            popup.close()
            return
        self._select_first_visible(popup)

    def _update_height(self, visible_count, is_searching):
        row_h = config.S(26)
        
        if is_searching:
            display_count = max(1, min(5, visible_count))
        else:
            display_count = min(5, self.list_widget.count())

        if display_count < 5:
            self.list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        else:
            self.list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            
        list_height = display_count * row_h
        self.list_widget.setFixedHeight(list_height)
        
        total_popup_height = self.height() + list_height
        self.popup.setFixedSize(self.width(), total_popup_height)
        if self.popup.isVisible():
            popup_pos = _position_popup_on_screen(
                self, self.popup, self.width(), total_popup_height, mode="overlap"
            )
            self.popup.move(popup_pos)

    def _select_first_visible(self, popup):
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if not item.isHidden() and self._is_item_enabled(item):
                self.setText(item.text())
                self.valueChanged.emit(item.text())
                popup.close()
                return
        popup.close()

    def setValue(self, text):
        self.setText(text)
        self.valueChanged.emit(text)

    def _on_item_clicked(self, item, popup):
        if not self._is_item_enabled(item):
            return
        self.setValue(item.text())
        popup.close()

    def currentText(self):
        return self.text()
