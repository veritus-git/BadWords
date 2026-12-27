#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: inputs.py
ROLE: GUI Widget
DESCRIPTION:
Input, toggle, shortcut capture, checkbox, and assembly mode selector widgets.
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

class CustomNumberInput(QWidget):
    """
    Sleek, unified number input replacing standard QSpinBox and QDoubleSpinBox.
    - Exactly config.INPUT_HEIGHT (30px)
    - Clean typography (Ubuntu Sans)
    - Dark theme (#1e1e1e, border #3a3a3a, focus green border)
    - Left-aligned text
    - Supports int and float (with decimals/step)
    - Supports keyboard typing, mouse wheel scrolling, and Up/Down keys
    - No ugly native stepper arrows!
    """
    valueChanged = Signal(object)

    def __init__(self, val=0, min_val=0, max_val=100, step=1, decimals=0, suffix="", prefix="", parent=None):
        super().__init__(parent)
        self._decimals = decimals
        self._is_float = decimals > 0 or isinstance(val, float) or isinstance(step, float)
        self._step = float(step) if self._is_float else int(step)
        self._min_val = float(min_val) if self._is_float else int(min_val)
        self._max_val = float(max_val) if self._is_float else int(max_val)
        self._suffix = suffix
        self._prefix = prefix
        
        parsed_val = float(val) if self._is_float else int(val)
        self._val = max(self._min_val, min(self._max_val, parsed_val))
        
        self.setFixedHeight(config.INPUT_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        
        self._edit = QLineEdit(self._format_display(self._val), self)
        self._edit.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._edit.setFixedHeight(config.INPUT_HEIGHT)
        self._opacity = 1.0
        self._blocked = False
        self._apply_edit_style(1.0)
        self._edit.editingFinished.connect(self._on_editing_finished)
        layout.addWidget(self._edit)

    def _apply_edit_style(self, opacity: float, bg_blend: str = "#222222") -> None:
        op = max(0.0, min(1.0, float(opacity)))
        bg_c = _blend_hex("#1e1e1e", bg_blend, op)
        fg_c = _blend_hex("#d4d4d4", bg_blend, op)
        bd_c = _blend_hex("#3a3a3a", bg_blend, op)
        self._edit.setStyleSheet(f"""
            QLineEdit {{
                background-color: {bg_c};
                color: {fg_c};
                border: 1px solid {bd_c};
                border-radius: {config.S(3)}px;
                padding: 0px {config.S(8)}px;
                font-family: "{config.UI_FONT_NAME}", sans-serif;
                font-size: {config.FS_PX(9.5)}px;
            }}
            QLineEdit:focus {{
                border-color: {config.BTN_BG};
            }}
        """)

    def set_opacity(self, val: float) -> None:
        self._opacity = max(0.0, min(1.0, float(val)))
        self._apply_edit_style(self._opacity)

    def set_blocked(self, blocked: bool) -> None:
        self._blocked = bool(blocked)
        self._edit.setEnabled(not self._blocked)
        self._edit.setReadOnly(self._blocked)
        if self._blocked and self._edit.hasFocus():
            self._edit.clearFocus()

    def _format_display(self, v) -> str:
        if self._is_float:
            dec = self._decimals if self._decimals > 0 else 2
            formatted = f"{float(v):.{dec}f}"
        else:
            formatted = str(int(round(v)))
        return f"{self._prefix}{formatted}{self._suffix}"

    def _parse_input(self, text: str):
        cleaned = text.strip()
        if self._prefix and cleaned.startswith(self._prefix):
            cleaned = cleaned[len(self._prefix):].strip()
        if self._suffix and cleaned.endswith(self._suffix):
            cleaned = cleaned[:-len(self._suffix)].strip()
        try:
            return float(cleaned) if self._is_float else int(round(float(cleaned)))
        except ValueError:
            return self._val

    def _on_editing_finished(self):
        val = self._parse_input(self._edit.text())
        val = max(self._min_val, min(self._max_val, val))
        self.setValue(val)

    def value(self):
        return float(self._val) if self._is_float else int(round(self._val))

    def setValue(self, v):
        parsed = float(v) if self._is_float else int(round(float(v)))
        v = max(self._min_val, min(self._max_val, parsed))
        changed = (abs(self._val - v) > 1e-6 if self._is_float else self._val != v)
        self._val = v
        formatted = self._format_display(v)
        if self._edit.text() != formatted:
            self._edit.setText(formatted)
        if changed:
            self.valueChanged.emit(self.value())

    def setRange(self, min_v, max_v):
        self._min_val = float(min_v) if self._is_float else int(min_v)
        self._max_val = float(max_v) if self._is_float else int(max_v)
        self.setValue(self._val)

    def setSingleStep(self, step):
        self._step = float(step) if self._is_float else int(step)

    def setDecimals(self, decimals: int):
        self._decimals = decimals
        if decimals > 0:
            self._is_float = True
        self.setValue(self._val)

    def setSuffix(self, suffix: str):
        self._suffix = suffix
        self._edit.setText(self._format_display(self._val))

    def setPrefix(self, prefix: str):
        self._prefix = prefix
        self._edit.setText(self._format_display(self._val))

    def wheelEvent(self, event):
        if getattr(self, "_blocked", False):
            event.ignore()
            return
        delta = event.angleDelta().y()
        if delta > 0:
            self.setValue(self._val + self._step)
        elif delta < 0:
            self.setValue(self._val - self._step)
        event.accept()

    def keyPressEvent(self, event):
        if getattr(self, "_blocked", False):
            event.ignore()
            return
        if event.key() == Qt.Key_Up:
            self.setValue(self._val + self._step)
            event.accept()
        elif event.key() == Qt.Key_Down:
            self.setValue(self._val - self._step)
            event.accept()
        else:
            super().keyPressEvent(event)

class ToggleSwitch(QWidget):
    """
    iOS-style animated toggle switch inheriting from QWidget.
    """
    toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(config.S(36), config.S(20))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._is_checked = False

        # Internal animation states
        self._thumb_x = float(config.S(2))
        self._bg_color = QColor("#555555")
        self._opacity = 1.0
        self._blocked = False
        
        # Animators
        self._anim_group = QPropertyAnimation(self, b"thumb_x", self)
        self._anim_group.setDuration(180)
        self._anim_group.setEasingCurve(QEasingCurve.InOutQuad)
        
        self._color_anim = QPropertyAnimation(self, b"bg_color", self)
        self._color_anim.setDuration(180)
        self._color_anim.setEasingCurve(QEasingCurve.InOutQuad)

    @Property(float)
    def thumb_x(self):
        return self._thumb_x

    @thumb_x.setter
    def thumb_x(self, value):
        self._thumb_x = value
        self.update()
        
    @Property(QColor)
    def bg_color(self):
        return self._bg_color

    @bg_color.setter
    def bg_color(self, value):
        self._bg_color = value
        self.update()

    def isChecked(self) -> bool:
        return self._is_checked

    def setChecked(self, checked: bool, animated: bool = True):
        if self._is_checked == checked:
            return
        self._is_checked = checked

        if animated:
            self._update_animation()
        else:
            self._bg_color = QColor("#1ed760") if checked else QColor("#555555")
            thumb_size = config.S(16)
            self._thumb_x = float(self.width() - thumb_size - config.S(2)) if checked else float(config.S(2))
            self.update()
        
        self.toggled.emit(self._is_checked)

    def set_blocked(self, blocked: bool):
        self._blocked = bool(blocked)
        self.setCursor(Qt.ArrowCursor if blocked else Qt.PointingHandCursor)
        self.update()

    def mousePressEvent(self, event):
        if not self.isEnabled() or getattr(self, "_blocked", False):
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if not self.isEnabled() or getattr(self, "_blocked", False):
            return
        if event.button() == Qt.LeftButton:
            self._is_checked = not self._is_checked
            self._update_animation()
            self.toggled.emit(self._is_checked)
        super().mouseReleaseEvent(event)

    def _update_animation(self):
        self._anim_group.stop()
        self._color_anim.stop()
        
        thumb_size = config.S(16)
        end_x = float(self.width() - thumb_size - config.S(2)) if self._is_checked else float(config.S(2))
        end_color = QColor("#1ed760") if self._is_checked else QColor("#555555")
        
        self._anim_group.setDuration(180)
        self._anim_group.setEasingCurve(QEasingCurve.InOutQuad)
        self._anim_group.setStartValue(self._thumb_x)
        self._anim_group.setEndValue(float(end_x))
        
        self._color_anim.setDuration(180)
        self._color_anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._color_anim.setStartValue(self._bg_color)
        self._color_anim.setEndValue(end_color)
        
        self._anim_group.start()
        self._color_anim.start()

    def set_opacity(self, opacity: float):
        self._opacity = max(0.0, min(1.0, float(opacity)))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        eff_op = getattr(self, "_opacity", 1.0)
        p.setOpacity(eff_op)
        
        # Draw background capsule
        p.setPen(Qt.NoPen)
        p.setBrush(self._bg_color)
        rect = QRect(0, 0, self.width(), self.height())
        p.drawRoundedRect(rect, config.S(10), config.S(10))
        
        # Draw white thumb
        p.setBrush(QColor("white"))
        thumb_size = config.S(16)
        thumb_rect = QRect(int(self._thumb_x), config.S(2), thumb_size, thumb_size)
        p.drawEllipse(thumb_rect)

class ShortcutCaptureButton(QPushButton):
    """
    Key-capture widget that visually matches standard inputs.
    - Idle:      dark background (#1e1e1e), subtle border (#3a3a3a)
    - Listening: same background, green border (#23a559), text = "..."
    - Conflict:  red border (#ed4245) while another button has the same sequence
    - Uses native keyPressEvent to reliably capture single keys and combos.
    - Focus loss reverts to previous sequence without clearing.
    """
    sequence_changed = Signal(str)

    _BASE_SS = """
        QPushButton {{
            background-color: #1e1e1e;
            color: #d4d4d4;
            border: 1px solid {border};
            border-radius: {radius}px;
            padding: 0px {pad_x}px;
            min-height: {h}px;
            max-height: {h}px;
            text-align: center;
            font-family: "{mono_font}", sans-serif;
            font-size: {font_size}px;
        }}
        QPushButton:hover {{
            background-color: #252525;
        }}
    """

    def __init__(self, current_sequence, display_only=False, parent=None, none_label=None, compact=False):
        super().__init__(parent)
        self.current_seq = current_sequence or ""
        self.capturing = False
        self.display_only = display_only
        self._conflict = False
        self._none_label = none_label
        self._compact = bool(compact)

        self.setCursor(Qt.PointingHandCursor if not display_only else Qt.ArrowCursor)
        self.setSizePolicy(QSizePolicy.Expanding if not self._compact else QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._custom_fixed_w = None
        if self._compact:
            self.setFixedWidth(config.S(92))
        else:
            self.setMaximumWidth(config.S(260))
            self.setMinimumWidth(config.S(60))
        self.setFixedHeight(config.S(26) if self._compact else config.INPUT_HEIGHT)
        self._apply_style()
        self._update_label()

        if not display_only:
            self.clicked.connect(self.start_capture)

    def set_uniform_width(self, w: int):
        self._custom_fixed_w = int(w)
        self.setMinimumWidth(self._custom_fixed_w)
        self.setMaximumWidth(self._custom_fixed_w)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        if self._compact:
            return QSize(config.S(92), config.S(26))
        if getattr(self, '_custom_fixed_w', None):
            return QSize(self._custom_fixed_w, config.INPUT_HEIGHT)
        return QSize(config.S(260), config.INPUT_HEIGHT)

    def _apply_style(self):
        if self._conflict:
            border = "#ed4245"
        elif self.capturing:
            border = "#23a559"
        else:
            border = "#3a3a3a"
        pad_x = config.S(6) if self._compact else config.S(8)
        h = config.S(26) if self._compact else config.INPUT_HEIGHT
        self.setStyleSheet(self._BASE_SS.format(
            border=border,
            radius=config.S(3),
            pad_x=pad_x,
            h=h - 2,
            mono_font=config.get_mono_font_name(),
            font_size=config.FS_PX(8.8 if self._compact else 9.5)
        ))
        if self._compact:
            self.setFixedWidth(config.S(92))
        elif getattr(self, '_custom_fixed_w', None):
            self.setMinimumWidth(self._custom_fixed_w)
            self.setMaximumWidth(self._custom_fixed_w)
        else:
            self.setMaximumWidth(config.S(260))
            self.setMinimumWidth(config.S(60))
        self.setFixedHeight(h)

    def _resolved_none_label(self) -> str:
        if self._none_label:
            return self._none_label
        try:
            t = self.txt("shortcut_none")
            if t and t != "shortcut_none":
                return t
        except Exception:
            pass
        return "(none)"

    def _update_label(self):
        from ..utils import localize_shortcut_text
        if self.display_only:
            self.setText(localize_shortcut_text(self.current_seq) if self.current_seq else "-")
        else:
            if self.capturing:
                self.setText("...")
            else:
                self.setText(localize_shortcut_text(self.current_seq) if self.current_seq else self._resolved_none_label())

    def start_capture(self):
        if self.display_only:
            return
        self.capturing = True
        self._conflict = False
        self._apply_style()
        self._update_label()
        self.setFocus()

    def keyPressEvent(self, event):
        if not self.capturing:
            super().keyPressEvent(event)
            return

        key = event.key()
        # INVARIANT: Pressing Escape while listening cancels shortcut capture cleanly
        # without overwriting the current sequence or emitting sequence_changed.
        if key == Qt.Key_Escape:
            self.capturing = False
            self._apply_style()
            self._update_label()
            self.clearFocus()
            return

        # Ignore modifiers if pressed alone
        if key in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_unknown):
            return

        from PySide6.QtGui import QKeySequence
        # Qt6-safe way to get the combination of modifiers and key
        combo = event.keyCombination()
        seq = QKeySequence(combo).toString(QKeySequence.PortableText)
        
        self.current_seq = seq
        self.capturing = False
        self._apply_style()
        self._update_label()
        self.clearFocus()
        self.sequence_changed.emit(seq)

    def focusOutEvent(self, event):
        if self.capturing:
            # Revert to old sequence on cancel
            self.capturing = False
            self._apply_style()
            self._update_label()
        super().focusOutEvent(event)

    def get_sequence(self) -> str:
        return self.current_seq

    def set_sequence(self, seq: str):
        self.current_seq = seq or ""
        self._update_label()

    def set_conflict(self, conflict: bool):
        if self._conflict != conflict:
            self._conflict = conflict
            if not self.capturing:
                self._apply_style()

class MouseShortcutCaptureButton(ShortcutCaptureButton):
    def __init__(self, current_sequence, key_map, display_only=False, parent=None, none_label=None, compact=False):
        self.key_map = key_map
        super().__init__(current_sequence, display_only, parent, none_label=none_label, compact=compact)

    def _update_label(self):
        from ..utils import localize_shortcut_text
        if self.display_only:
            raw = self.key_map.get(self.current_seq, self.current_seq) if self.current_seq else "-"
            self.setText(localize_shortcut_text(raw) if self.current_seq else "-")
        else:
            if self.capturing:
                self.setText("...")
            else:
                raw = self.key_map.get(self.current_seq, self.current_seq) if self.current_seq else ""
                self.setText(localize_shortcut_text(raw) if self.current_seq else self._resolved_none_label())

    def mousePressEvent(self, event):
        from PySide6.QtCore import Qt
        if not self.capturing:
            super().mousePressEvent(event)
            return

        mods = event.modifiers()
        btn = event.button()

        mod_str = None
        if mods & Qt.KeyboardModifier.ControlModifier:
            mod_str = "opt_ctrl"
        elif mods & Qt.KeyboardModifier.AltModifier:
            mod_str = "opt_alt"
        elif mods & Qt.KeyboardModifier.ShiftModifier:
            mod_str = "opt_shift"

        btn_str = None
        if btn == Qt.LeftButton:
            btn_str = "lmb"
        elif btn == Qt.RightButton:
            btn_str = "rmb"

        if mod_str and btn_str:
            seq = f"{mod_str}_{btn_str}"
            if seq in self.key_map:
                self.current_seq = seq
                self.capturing = False
                self._apply_style()
                self._update_label()
                self.clearFocus()
                self.sequence_changed.emit(seq)

    def keyPressEvent(self, event):
        from PySide6.QtCore import Qt
        if not self.capturing:
            super().keyPressEvent(event)
            return
            
        if event.key() == Qt.Key_Escape:
            self.capturing = False
            self._apply_style()
            self._update_label()
            self.clearFocus()

class CustomCheckBox(QWidget):
    toggled = Signal(bool)
    def __init__(self, text: str, checked: bool = False, parent=None):
        super().__init__(parent)
        self.is_checked = checked
        self.opt_text = text
        self.setCursor(Qt.PointingHandCursor)
        
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(config.S(8))
        
        self.tick_box = QLabel()
        self.tick_box.setFixedSize(config.S(14), config.S(14))
        self.tick_box.setAlignment(Qt.AlignCenter)
        
        self.lbl = QLabel(text)
        self.lbl.setStyleSheet(f"border: none; outline: none; color: #d4d4d4; font-size: {config.FS_PX(9.5)}px; background: transparent;")
        
        lay.addWidget(self.tick_box)
        lay.addWidget(self.lbl)
        lay.addStretch()
        self.update_ui()

    def update_ui(self):
        from ..utils import get_vector_pixmap
        if self.is_checked:
            self.tick_box.setText("")
            sz = max(8, config.S(10))
            dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 2.0
            self.tick_box.setPixmap(get_vector_pixmap("check", size=sz, color="#1a7a3e", dpr=dpr))
            self.tick_box.setStyleSheet(f"background: #111; border: 1px solid #1a7a3e; border-radius: {config.S(2)}px;")
        else:
            self.tick_box.clear()
            self.tick_box.setText("")
            self.tick_box.setStyleSheet(f"background: #111; border: 1px solid #333; border-radius: {config.S(2)}px;")

    def setChecked(self, checked: bool):
        if self.is_checked != checked:
            self.is_checked = checked
            self.update_ui()
            self.toggled.emit(self.is_checked)

    def isChecked(self) -> bool:
        return self.is_checked

    def toggle(self):
        self.setChecked(not self.is_checked)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle()
        super().mousePressEvent(event)

class TrackSquareCheckbox(QWidget):
    toggled = Signal(bool)

    def __init__(self, text="", is_checked=True, font_size=None, parent=None):
        super().__init__(parent)
        self.is_checked = bool(is_checked)
        self.text_label = str(text)
        self.setCursor(Qt.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(config.S(4), config.S(2), config.S(4), config.S(2))
        lay.setSpacing(config.S(8))

        self.box = QLabel()
        self.box.setFixedSize(config.S(15), config.S(15))
        self.box.setAlignment(Qt.AlignCenter)
        self.box.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._font_size = font_size if font_size is not None else config.FS_PX(9.5)
        self._dim_opacity = 1.0
        self._dim_bg_hex = "#151515"

        self.lbl = QLabel(self.text_label)
        self.lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        lay.addWidget(self.box)
        lay.addWidget(self.lbl)
        lay.addStretch()

        self.update_ui()

    @staticmethod
    def _blend_hex(fg_hex: str, bg_hex: str, factor: float) -> str:
        t = max(0.0, min(1.0, float(factor)))
        fg = QColor(fg_hex)
        bg = QColor(bg_hex)
        r = int(round(bg.red() + (fg.red() - bg.red()) * t))
        g = int(round(bg.green() + (fg.green() - bg.green()) * t))
        b = int(round(bg.blue() + (fg.blue() - bg.blue()) * t))
        return f"#{r:02x}{g:02x}{b:02x}"

    def set_dim_opacity(self, opacity: float, bg_hex: str = "#151515"):
        """Smoothly dims checkbox and text via direct color interpolation (zero nested QGraphicsEffect)."""
        self._dim_opacity = max(0.0, min(1.0, float(opacity)))
        self._dim_bg_hex = bg_hex
        self.update_ui()

    def update_ui(self):
        t = self._dim_opacity
        bg = self._dim_bg_hex
        lbl_col = self._blend_hex("#d4d4d4", bg, t)
        self.lbl.setStyleSheet(
            f"color: {lbl_col}; font-size: {self._font_size}px; "
            f"font-family: '{config.UI_FONT_NAME}', sans-serif; background: transparent; border: none;"
        )
        box_bg = self._blend_hex("#111111", bg, t)
        from ..utils import get_vector_pixmap
        if self.is_checked:
            accent = self._blend_hex("#1a7a3e", bg, t)
            self.box.setText("")
            sz = max(8, config.S(10))
            dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 2.0
            self.box.setPixmap(get_vector_pixmap("check", size=sz, color=accent, dpr=dpr))
            self.box.setStyleSheet(f"""
                background-color: {box_bg};
                border: 1px solid {accent};
                border-radius: {config.S(2)}px;
            """)
        else:
            border = self._blend_hex("#3a3a3a", bg, t)
            self.box.clear()
            self.box.setText("")
            self.box.setStyleSheet(f"""
                background-color: {box_bg};
                border: 1px solid {border};
                border-radius: {config.S(2)}px;
            """)

    def setText(self, text: str):
        self.text_label = str(text)
        self.lbl.setText(self.text_label)
        self.lbl.adjustSize()
        sh = self.lbl.sizeHint()
        self.lbl.setMinimumWidth(sh.width())
        self.setMinimumHeight(max(config.S(22), sh.height() + config.S(4)))
        self.setMinimumWidth(config.S(28) + sh.width())
        self.updateGeometry()
        self.adjustSize()

    def text(self) -> str:
        return self.text_label

    def setChecked(self, checked: bool):
        checked = bool(checked)
        if self.is_checked == checked:
            return
        self.is_checked = checked
        self.update_ui()

    def isChecked(self) -> bool:
        return self.is_checked

    def mousePressEvent(self, event):
        self.is_checked = not self.is_checked
        self.update_ui()
        self.toggled.emit(self.is_checked)
        super().mousePressEvent(event)

class AssemblyModeSelector(QWidget):
    """
    Two-segment block selector for DaVinci Resolve timeline assembly method:
    [ XML ] vs [ DRT ].
    Fully compatible with ToggleSwitch interface (isChecked, setChecked, toggled).
    """
    toggled = Signal(bool)       # True if XML, False if DRT
    mode_changed = Signal(str)   # "xml" or "drt"

    def __init__(self, current_mode="xml", is_drt_disabled=False, parent=None):
        super().__init__(parent)
        self._is_drt_disabled = bool(is_drt_disabled)
        self._mode = "xml" if (self._is_drt_disabled or str(current_mode).lower() == "xml") else "drt"

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(config.S(6))

        self.btn_xml = QPushButton("XML", self)
        self.btn_xml.setCursor(Qt.PointingHandCursor)
        self.btn_xml.setFixedHeight(config.S(28))
        self.btn_xml.setFixedWidth(config.S(75))

        self.btn_drt = QPushButton("DRT", self)
        self.btn_drt.setFixedHeight(config.S(28))
        self.btn_drt.setFixedWidth(config.S(75))

        if self._is_drt_disabled:
            self.btn_drt.setEnabled(False)
            self.btn_drt.setCursor(Qt.ForbiddenCursor)
        else:
            self.btn_drt.setCursor(Qt.PointingHandCursor)

        self.btn_xml.clicked.connect(lambda: self.set_mode("xml"))
        self.btn_drt.clicked.connect(lambda: self.set_mode("drt"))

        layout.addWidget(self.btn_xml)
        layout.addWidget(self.btn_drt)
        layout.addStretch()

        self._refresh_styles()

    def set_drt_disabled(self, disabled: bool, tooltip: str = ""):
        self._is_drt_disabled = bool(disabled)
        if self._is_drt_disabled:
            self.btn_drt.setEnabled(False)
            self.btn_drt.setCursor(Qt.ForbiddenCursor)
            if tooltip:
                self.btn_drt.setToolTip(tooltip)
            if self._mode == "drt":
                self.set_mode("xml")
        else:
            self.btn_drt.setEnabled(True)
            self.btn_drt.setCursor(Qt.PointingHandCursor)
            self.btn_drt.setToolTip(tooltip)
        self._refresh_styles()

    def set_mode(self, mode: str):
        mode_str = "xml" if str(mode).lower() == "xml" else "drt"
        if self._is_drt_disabled and mode_str == "drt":
            return
        if mode_str != self._mode:
            self._mode = mode_str
            self._refresh_styles()
            self.mode_changed.emit(self._mode)
            self.toggled.emit(self._mode == "xml")

    def get_mode(self) -> str:
        return self._mode

    def mode(self) -> str:
        return self._mode

    def isChecked(self) -> bool:
        """Compatibility with ToggleSwitch (True == XML)."""
        return self._mode == "xml"

    def setChecked(self, checked: bool, animated: bool = False):
        """Compatibility with ToggleSwitch."""
        self.set_mode("xml" if checked else "drt")

    def _refresh_styles(self):
        active_qss = f"""
            QPushButton {{
                background-color: {config.BTN_BG};
                color: #ffffff;
                border: 1px solid #125c2f;
                border-radius: {config.S(4)}px;
                font-weight: bold;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
            }}
            QPushButton:hover {{
                background-color: {config.BTN_ACTIVE};
            }}
        """
        inactive_qss = f"""
            QPushButton {{
                background-color: #1e1e1e;
                color: #888888;
                border: 1px solid #333333;
                border-radius: {config.S(4)}px;
                font-weight: normal;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
            }}
            QPushButton:hover {{
                background-color: #2a2d2e;
                color: #ffffff;
                border-color: #555555;
            }}
        """
        disabled_qss = f"""
            QPushButton {{
                background-color: #151515;
                color: #444444;
                border: 1px solid #222222;
                border-radius: {config.S(4)}px;
                font-weight: normal;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
            }}
        """
        if self._mode == "xml":
            self.btn_xml.setStyleSheet(active_qss)
            self.btn_drt.setStyleSheet(disabled_qss if self._is_drt_disabled else inactive_qss)
        else:
            self.btn_xml.setStyleSheet(inactive_qss)
            self.btn_drt.setStyleSheet(active_qss)
