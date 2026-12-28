#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: buttons.py
ROLE: GUI Widget
DESCRIPTION:
Custom button widgets tailored for the application interface.
"""

from PySide6.QtCore import *
from PySide6.QtGui import *
from PySide6.QtWidgets import *
from PySide6.QtMultimedia import *
import config
from gui.vsync import get_refresh_interval_ms, subscribe_timer
import os

def _blend_hex(fg_hex: str, bg_hex: str, factor: float) -> str:
    """Linearly blends *fg_hex* toward *bg_hex* by *factor* in [0.0, 1.0]."""
    t = max(0.0, min(1.0, float(factor)))
    fg = fg_hex.lstrip("#")
    bg = bg_hex.lstrip("#")
    r = int(round(int(fg[0:2], 16) * t + int(bg[0:2], 16) * (1.0 - t)))
    g = int(round(int(fg[2:4], 16) * t + int(bg[2:4], 16) * (1.0 - t)))
    b = int(round(int(fg[4:6], 16) * t + int(bg[4:6], 16) * (1.0 - t)))
    return f"#{r:02x}{g:02x}{b:02x}"


# Aliases for original standard classes we override
_QPushButton = QPushButton
_QLabel = QLabel
_QRadioButton = QRadioButton

class QPushButton(_QPushButton):
    """Patched QPushButton to support smooth marquee (scroll) effect on hover when text is squeezed."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._mq_timer = QTimer(self)
        self._mq_timer.timeout.connect(self._mq_scroll)
        subscribe_timer(self._mq_timer)
        self._mq_pos = 0.0
        self._mq_alpha = 1.0
        self._mq_hovered = False
        self._mq_is_squeezed = False
        self._mq_state = "START_DELAY"
        self._mq_ticks = 0

    def setText(self, str_text):
        self.setProperty("_mq_original_text", str_text)
        self._mq_pos = 0.0
        self._mq_alpha = 1.0
        super().setText(str_text)

    def text(self):
        orig = self.property("_mq_original_text")
        if orig is not None:
            return orig
        return super().text()

    def _mq_text_area_width(self):
        """Returns the pixel width actually available for text rendering,
        derived from the widget's contentsRect (excludes QSS padding/margins)."""
        w = self.contentsRect().width()
        if not self.icon().isNull():
            w = max(0, w - self.iconSize().width() - 4)
        return w

    def enterEvent(self, event):
        super().enterEvent(event)
        orig = self.property("_mq_original_text")
        if orig is None:
            orig = super().text()
            self.setProperty("_mq_original_text", orig)

        self._mq_hovered = True
        try:
            if not orig or len(orig.strip()) <= 1:
                self._mq_is_squeezed = False
                return
            fm = self.fontMetrics()
            avail = self._mq_text_area_width()
            if avail > 0 and fm.horizontalAdvance(orig) > avail:
                self._mq_is_squeezed = True
                self._mq_pos = 0.0
                self._mq_alpha = 1.0
                self._mq_state = "START_DELAY"
                self._mq_ticks = 0
                self._mq_timer.start()
            else:
                self._mq_is_squeezed = False
        except Exception:
            pass

    def leaveEvent(self, event):
        self._mq_hovered = False
        self._mq_is_squeezed = False
        self._mq_timer.stop()
        self._mq_pos = 0.0
        self._mq_alpha = 1.0
        self.update()
        super().leaveEvent(event)

    def _mq_scroll(self):
        orig = self.property("_mq_original_text")
        if not orig: return
        fm = self.fontMetrics()
        clip_w = self._mq_text_area_width()
        max_scroll = float(max(0, fm.horizontalAdvance(orig) - clip_w))

        iv = max(1, self._mq_timer.interval())
        delay_threshold = int(round(640 / iv))
        scroll_step = 31.25 * (iv / 1000.0)
        fade_step = 0.05 * (iv / 16.0)

        if self._mq_state == "START_DELAY":
            self._mq_ticks += 1
            if self._mq_ticks > delay_threshold:
                self._mq_state = "SCROLL"
                self._mq_ticks = 0
        elif self._mq_state == "SCROLL":
            self._mq_pos += scroll_step
            if self._mq_pos >= max_scroll:
                self._mq_pos = max_scroll
                self._mq_state = "END_DELAY"
                self._mq_ticks = 0
        elif self._mq_state == "END_DELAY":
            self._mq_ticks += 1
            if self._mq_ticks > delay_threshold:
                self._mq_state = "FADEOUT"
                self._mq_ticks = 0
        elif self._mq_state == "FADEOUT":
            self._mq_alpha -= fade_step
            if self._mq_alpha <= 0.0:
                self._mq_alpha = 0.0
                self._mq_pos = 0.0
                self._mq_state = "FADEIN"
        elif self._mq_state == "FADEIN":
            self._mq_alpha += fade_step
            if self._mq_alpha >= 1.0:
                self._mq_alpha = 1.0
                self._mq_state = "START_DELAY"
                self._mq_ticks = 0
        self.update()

    def paintEvent(self, event):
        if not self._mq_hovered or not self._mq_is_squeezed:
            super().paintEvent(event)
            return

        from PySide6.QtWidgets import QStyleOptionButton, QStyle
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        orig = self.property("_mq_original_text") or super().text() or ""
        opt.text = ""  # Hide native text to draw our own
        painter = QPainter(self)
        painter.setRenderHint(QPainter.TextAntialiasing)
        self.style().drawControl(QStyle.CE_PushButton, opt, painter, self)

        cr = self.contentsRect()
        if not self.icon().isNull():
            icon_w = self.iconSize().width()
            cr.setLeft(cr.left() + icon_w + 4)
        painter.setClipRect(cr)

        color = opt.palette.buttonText().color()
        ss = self.styleSheet() or ""
        if "color:" in ss:
            import re
            m = re.search(r'(?:^|[;{])\s*color:\s*([^;!}]+)', ss)
            if m:
                qc = QColor(m.group(1).strip())
                if qc.isValid():
                    color = qc
        if color.name() == "#000000" or color.lightness() < 40:
            color = QColor(config.FG_COLOR)

        if self._mq_alpha < 1.0:
            color.setAlphaF(max(0.0, min(1.0, self._mq_alpha)))
        painter.setPen(color)
        painter.setFont(self.font())
        draw_rect = QRect(cr.left() - int(self._mq_pos), cr.top(), 9999, cr.height())
        painter.drawText(draw_rect, Qt.AlignLeft | Qt.AlignVCenter, orig)

class MarqueeRadioButton(_QRadioButton):
    """QRadioButton with smooth marquee (scroll) effect on hover when text is truncated.
    Uses QStyle.SE_RadioButtonContents to get the exact text rect Qt uses internally."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._mq_timer = QTimer(self)
        self._mq_timer.timeout.connect(self._mq_scroll)
        subscribe_timer(self._mq_timer)
        self._mq_pos = 0.0
        self._mq_alpha = 1.0
        self._mq_hovered = False
        self._mq_is_squeezed = False
        self._mq_state = "START_DELAY"
        self._mq_ticks = 0
        self._mq_original_text = None

    def setText(self, txt):
        self._mq_original_text = txt
        self._mq_pos = 0.0
        self._mq_alpha = 1.0
        super().setText(txt)

    def text(self):
        if self._mq_original_text is not None:
            return self._mq_original_text
        return super().text()

    def _mq_text_rect(self):
        """Returns the exact QRect where Qt would render the radio button text.
        Uses the style's SE_RadioButtonContents sub-element - 100% accurate,
        no magic offset constants, works with any style/DPI/font."""
        from PySide6.QtWidgets import QStyleOptionButton, QStyle
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        return self.style().subElementRect(QStyle.SE_RadioButtonContents, opt, self)

    def enterEvent(self, event):
        super().enterEvent(event)
        orig = self._mq_original_text
        if orig is None:
            orig = super().text()
            self._mq_original_text = orig

        self._mq_hovered = True
        try:
            if not orig or len(orig.strip()) <= 3:
                self._mq_is_squeezed = False
                return
            fm = self.fontMetrics()
            if fm.horizontalAdvance(orig) > self._mq_text_rect().width():
                self._mq_is_squeezed = True
                self._mq_pos = 0.0
                self._mq_alpha = 1.0
                self._mq_state = "START_DELAY"
                self._mq_ticks = 0
                self._mq_timer.start()
            else:
                self._mq_is_squeezed = False
        except Exception:
            pass

    def leaveEvent(self, event):
        self._mq_hovered = False
        self._mq_is_squeezed = False
        self._mq_timer.stop()
        self._mq_pos = 0.0
        self._mq_alpha = 1.0
        self.update()
        super().leaveEvent(event)

    def _mq_scroll(self):
        orig = self._mq_original_text
        if not orig:
            return
        fm = self.fontMetrics()
        tr = self._mq_text_rect()
        max_scroll = float(max(0, fm.horizontalAdvance(orig) - tr.width()))

        iv = max(1, self._mq_timer.interval())
        delay_threshold = int(round(640 / iv))
        scroll_step = 31.25 * (iv / 1000.0)
        fade_step = 0.05 * (iv / 16.0)

        if self._mq_state == "START_DELAY":
            self._mq_ticks += 1
            if self._mq_ticks > delay_threshold:
                self._mq_state = "SCROLL"
                self._mq_ticks = 0
        elif self._mq_state == "SCROLL":
            self._mq_pos += scroll_step
            if self._mq_pos >= max_scroll:
                self._mq_pos = max_scroll
                self._mq_state = "END_DELAY"
                self._mq_ticks = 0
        elif self._mq_state == "END_DELAY":
            self._mq_ticks += 1
            if self._mq_ticks > delay_threshold:
                self._mq_state = "FADEOUT"
                self._mq_ticks = 0
        elif self._mq_state == "FADEOUT":
            self._mq_alpha -= fade_step
            if self._mq_alpha <= 0.0:
                self._mq_alpha = 0.0
                self._mq_pos = 0.0
                self._mq_state = "FADEIN"
        elif self._mq_state == "FADEIN":
            self._mq_alpha += fade_step
            if self._mq_alpha >= 1.0:
                self._mq_alpha = 1.0
                self._mq_state = "START_DELAY"
                self._mq_ticks = 0
        self.update()

    def paintEvent(self, event):
        if not self._mq_hovered or not self._mq_is_squeezed:
            super().paintEvent(event)
            return

        from PySide6.QtWidgets import QStyleOptionButton, QStyle
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        painter = QPainter(self)
        self.style().drawControl(QStyle.CE_RadioButton, opt, painter, self)

        tr = self._mq_text_rect()
        painter.setClipRect(tr)

        color = opt.palette.buttonText().color()
        if color.name() == "#000000" or color.lightness() < 40:
            color = QColor(config.FG_COLOR)
        if self._mq_alpha < 1.0:
            color.setAlphaF(max(0.0, min(1.0, self._mq_alpha)))
        painter.setPen(color)
        painter.setFont(self.font())
        draw_rect = QRect(tr.left() - int(self._mq_pos), tr.top(), 9999, tr.height())
        painter.drawText(draw_rect, Qt.AlignLeft | Qt.AlignVCenter, self._mq_original_text or "")

class ReloadButton(QPushButton):
    """Button displaying reload.svg with hover effect (reload-hover.svg), perfectly centered."""
    def __init__(self, size: int = 30, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self._btn_size = config.S(size)
        # 10% smaller icon inside the same button size
        self._icon_size = max(config.S(10), int(self._btn_size * 0.44))
        self.setFixedSize(self._btn_size, self._btn_size)
        
        from ..utils import get_layout_icon_path
        self._icon_normal = QIcon(get_layout_icon_path("reload.svg"))
        self._icon_hover = QIcon(get_layout_icon_path("reload-hover.svg"))
        
        self.setIcon(self._icon_normal)
        self.setIconSize(QSize(self._icon_size, self._icon_size))
        self._opacity = 1.0
        self._has_explicit_opacity = False
        self._reload_style_applied = False
        self._apply_reload_style(1.0)

    def _apply_reload_style(self, opacity: float = 1.0, bg_blend: str = "#222222") -> None:
        if getattr(self, "_reload_style_applied", False):
            return
        self._reload_style_applied = True
        self.setStyleSheet(f"""
            QPushButton, QPushButton:disabled {{
                background-color: transparent;
                border: 1px solid #444444;
                border-radius: {config.S(3)}px;
                padding: 0px;
            }}
            QPushButton:hover {{
                background-color: #2a2d2e;
                border-color: #666666;
            }}
            QPushButton:pressed {{
                background-color: #1a1a1a;
                border-color: #333333;
            }}
        """)

    def set_opacity(self, val: float) -> None:
        self._has_explicit_opacity = True
        self._opacity = max(0.0, min(1.0, float(val)))
        self.update()

    def paintEvent(self, event):
        eff_op = float(getattr(self, "_opacity", 1.0))
        if not self.isEnabled() and not getattr(self, "_has_explicit_opacity", False) and eff_op > 0.99:
            eff_op = 0.35
        if eff_op < 0.99:
            from PySide6.QtGui import QPainter, QPixmap
            from PySide6.QtWidgets import QStyleOptionButton, QStyle
            dpr = max(1.0, float(self.devicePixelRatioF()))
            pm_w = max(1, int(round(self.width() * dpr)))
            pm_h = max(1, int(round(self.height() * dpr)))
            pm = QPixmap(pm_w, pm_h)
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)

            p_buf = QPainter(pm)
            opt = QStyleOptionButton()
            self.initStyleOption(opt)
            opt.state |= QStyle.State_Enabled
            opt.state &= ~(QStyle.State_MouseOver | QStyle.State_Sunken)
            self.style().drawControl(QStyle.CE_PushButton, opt, p_buf, self)
            p_buf.end()

            p = QPainter(self)
            p.setOpacity(eff_op)
            p.drawPixmap(0, 0, pm)
            p.end()
            return
        if not self.isEnabled() and getattr(self, "_has_explicit_opacity", False):
            # INVARIANT (#030): When parent container dims this disabled button via
            # QGraphicsOpacityEffect, render with normal icon brightness so the icon
            # is dimmed once instead of Qt QIcon.Disabled double-dimming it.
            from PySide6.QtGui import QPainter
            from PySide6.QtWidgets import QStyleOptionButton, QStyle
            p = QPainter(self)
            opt = QStyleOptionButton()
            self.initStyleOption(opt)
            opt.state |= QStyle.State_Enabled
            opt.state &= ~(QStyle.State_MouseOver | QStyle.State_Sunken)
            self.style().drawControl(QStyle.CE_PushButton, opt, p, self)
            p.end()
            return
        super().paintEvent(event)

    def enterEvent(self, event):
        if self.isEnabled():
            self.setIcon(self._icon_hover)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.setIcon(self._icon_normal)
        super().leaveEvent(event)

class StarFavoriteButton(QPushButton):
    """Button displaying star icons (star-empty, star-checked, star-hover) with NO border box."""
    def __init__(self, size: int = 18, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self._btn_size = config.S(size)
        self._icon_size = max(config.S(10), int(self._btn_size * 0.65))
        self.setFixedSize(self._btn_size, self._btn_size)
        
        from ..utils import get_layout_icon_path
        self._icon_empty = QIcon(get_layout_icon_path("star-empty.svg"))
        self._icon_hover = QIcon(get_layout_icon_path("star-hover.svg"))
        self._icon_checked = QIcon(get_layout_icon_path("star-checked.svg"))
        
        self.setIconSize(QSize(self._icon_size, self._icon_size))
        self.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                border: none;
                padding: 0px;
            }
            QPushButton:hover {
                background-color: transparent;
                border: none;
            }
            QPushButton:pressed {
                background-color: transparent;
                border: none;
            }
        """)
        self.toggled.connect(self._update_icon)
        self._update_icon()

    def _update_icon(self):
        if self.isChecked():
            self.setIcon(self._icon_checked)
        else:
            self.setIcon(self._icon_empty)

    def enterEvent(self, event):
        if not self.isChecked():
            self.setIcon(self._icon_hover)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._update_icon()
        super().leaveEvent(event)

class CloseIconButton(QPushButton):
    """Button displaying x.svg with hover effect (x-hover.svg) and standard border."""
    def __init__(self, size: int = 30, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self._btn_size = config.S(size)
        self._icon_size = max(config.S(9), int(self._btn_size * 0.42))
        self.setFixedSize(self._btn_size, self._btn_size)
        
        from ..utils import get_layout_icon_path
        self._icon_normal = QIcon(get_layout_icon_path("x.svg"))
        self._icon_hover = QIcon(get_layout_icon_path("x-hover.svg"))
        
        self.setIcon(self._icon_normal)
        self.setIconSize(QSize(self._icon_size, self._icon_size))
        self._opacity = 1.0
        self._has_explicit_opacity = False
        self._reload_style_applied = False
        self._apply_reload_style(1.0)

    def _apply_reload_style(self, opacity: float = 1.0, bg_blend: str = "#222222") -> None:
        if getattr(self, "_reload_style_applied", False):
            return
        self._reload_style_applied = True
        self.setStyleSheet(f"""
            QPushButton, QPushButton:disabled {{
                background-color: transparent;
                border: 1px solid #444444;
                border-radius: {config.S(3)}px;
                padding: 0px;
            }}
            QPushButton:hover {{
                background-color: #2a2d2e;
                border-color: #666666;
            }}
            QPushButton:pressed {{
                background-color: #1a1a1a;
                border-color: #333333;
            }}
        """)

    def set_opacity(self, val: float) -> None:
        self._has_explicit_opacity = True
        self._opacity = max(0.0, min(1.0, float(val)))
        self.update()

    def paintEvent(self, event):
        eff_op = float(getattr(self, "_opacity", 1.0))
        if not self.isEnabled() and not getattr(self, "_has_explicit_opacity", False) and eff_op > 0.99:
            eff_op = 0.35
        if eff_op < 0.99:
            from PySide6.QtGui import QPainter, QPixmap
            from PySide6.QtWidgets import QStyleOptionButton, QStyle
            dpr = max(1.0, float(self.devicePixelRatioF()))
            pm_w = max(1, int(round(self.width() * dpr)))
            pm_h = max(1, int(round(self.height() * dpr)))
            pm = QPixmap(pm_w, pm_h)
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)

            p_buf = QPainter(pm)
            opt = QStyleOptionButton()
            self.initStyleOption(opt)
            opt.state |= QStyle.State_Enabled
            opt.state &= ~(QStyle.State_MouseOver | QStyle.State_Sunken)
            self.style().drawControl(QStyle.CE_PushButton, opt, p_buf, self)
            p_buf.end()

            p = QPainter(self)
            p.setOpacity(eff_op)
            p.drawPixmap(0, 0, pm)
            p.end()
            return
        super().paintEvent(event)

    def enterEvent(self, event):
        if self.isEnabled():
            self.setIcon(self._icon_hover)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.setIcon(self._icon_normal)
        super().leaveEvent(event)

class SquareIconButton(QPushButton):
    """
    App icon button in Settings General tab.
    Maintains a 1:1 aspect ratio on any resolution, filling available space,
    with no green border and larger icon size.
    """
    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.icon_name = name
        self.setProperty("icon_name", name)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        
        import os
        from gui.utils import get_icon_path
        icon_path = get_icon_path(name)
        if icon_path and os.path.exists(icon_path):
            self.setIcon(QIcon(icon_path))
            
        self.setStyleSheet(f"""
            QPushButton {{ 
                background-color: transparent; 
                border: none; 
                border-radius: {config.S(6)}px; 
                padding: {config.S(2)}px; 
            }}
            QPushButton:hover {{ 
                background-color: #262626; 
                border: none; 
            }}
            QPushButton:checked {{ 
                background-color: #383838; 
                border: none; 
            }}
            QPushButton:checked:hover {{ 
                background-color: #424242; 
                border: none; 
            }}
        """)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.width()
        if w > 20:
            if self.height() != w:
                self.setFixedHeight(w)
            icon_s = max(16, w - config.S(12))
            self.setIconSize(QSize(icon_s, icon_s))

class AnimatedPlayerButton(QPushButton):
    def __init__(self, icon_name, button_size=32, icon_size=24, is_circle=False, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QSize, QPropertyAnimation
        
        self.is_circle = is_circle
        self.base_icon_size = icon_size
        self._hovered = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(button_size, button_size)
        self.setIconSize(QSize(icon_size, icon_size))
        
        self._anim = QPropertyAnimation(self, b"iconSize")
        self._anim.setDuration(100)
        
        self.update_icon(icon_name)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        if getattr(self, 'is_circle', False):
            from PySide6.QtGui import QPainter, QColor
            from PySide6.QtCore import Qt
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            
            # Draw circle with 1px inset for clean antialiasing
            if self.isDown():
                bg = QColor("#cccccc")
            elif getattr(self, '_hovered', False):
                bg = QColor("#e0e0e0")
            else:
                bg = QColor("#ffffff")
            painter.setBrush(bg)
            painter.setPen(Qt.NoPen)
            r = self.rect().adjusted(1, 1, -1, -1)
            painter.drawEllipse(r)
            
            # Draw icon centered
            icon = self.icon()
            if not icon.isNull():
                sz = self.iconSize()
                pix = icon.pixmap(sz)
                x = (self.width() - sz.width()) // 2
                y = (self.height() - sz.height()) // 2
                painter.drawPixmap(x, y, pix)
            return
        super().paintEvent(event)

    def update_icon(self, icon_name):
        from PySide6.QtGui import QIcon, QPixmap
        from PySide6.QtCore import Qt
        from ..utils import get_layout_icon_path, get_vector_pixmap, _VECTOR_SVGS

        if icon_name in _VECTOR_SVGS:
            pm_norm = get_vector_pixmap(icon_name, size=self.base_icon_size, color="#e6e6e6", dpr=2.0)
            pm_hover = get_vector_pixmap(icon_name, size=self.base_icon_size, color="#ffffff", dpr=2.0)
            ic = QIcon()
            if not pm_norm.isNull():
                ic.addPixmap(pm_norm, QIcon.Normal)
            if not pm_hover.isNull():
                ic.addPixmap(pm_hover, QIcon.Active)
            self.setIcon(ic)
            return

        path = get_layout_icon_path(icon_name)
        pix = QPixmap(path)
        if not pix.isNull():
            pix = pix.scaled(self.base_icon_size * 2, self.base_icon_size * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.setIcon(QIcon(pix))
        else:
            self.setIcon(QIcon(path))

    def mousePressEvent(self, e):
        from PySide6.QtCore import QSize
        self._anim.stop()
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setStartValue(self.iconSize())
        self._anim.setEndValue(QSize(int(self.base_icon_size * 0.75), int(self.base_icon_size * 0.75)))
        self._anim.start()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        from PySide6.QtCore import QSize
        self._anim.stop()
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setStartValue(self.iconSize())
        self._anim.setEndValue(QSize(self.base_icon_size, self.base_icon_size))
        self._anim.start()
        super().mouseReleaseEvent(e)

class AudioToggleTab(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_collapsed = False
        self.hovered = False
        self.setFixedHeight(config.S(16))
        self.setFixedWidth(config.S(130))
        from PySide6.QtCore import Qt
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet("background: transparent; border: none;")

    def set_collapsed(self, collapsed: bool):
        if self.is_collapsed != collapsed:
            self.is_collapsed = collapsed
            self.update()

    def enterEvent(self, event):
        self.hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QColor, QPen, QPainterPath, QBrush
        from PySide6.QtCore import Qt, QPointF
        
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        
        w = float(self.width())
        h = float(self.height())
        
        c1 = float(config.S(12.0))
        c2 = float(config.S(15.0))
        c3 = float(config.S(25.0))
        
        # Smooth trapezoid path with sloped, curved sides
        path = QPainterPath()
        path.moveTo(0.0, h)
        path.cubicTo(c1, h, c2, 0.0, c3, 0.0)
        path.lineTo(w - c3, 0.0)
        path.cubicTo(w - c2, 0.0, w - c1, h, w, h)
        path.closeSubpath()
        
        # Fill matches the player background (#191919) seamlessly! Hover gives subtle highlight.
        bg_col = QColor("#262626") if self.hovered else QColor("#191919")
        border_col = QColor("#444444") if self.hovered else QColor("#2a2a2a")
        
        p.fillPath(path, QBrush(bg_col))
        
        # Top & side border outline (if collapsed, close bottom edge for floating tab look)
        border_path = QPainterPath()
        border_path.moveTo(0.5, h)
        border_path.cubicTo(c1, h - 0.5, c2, 0.5, c3, 0.5)
        border_path.lineTo(w - c3, 0.5)
        border_path.cubicTo(w - c2, 0.5, w - c1, h - 0.5, w - 0.5, h)
        if self.is_collapsed:
            border_path.lineTo(0.5, h)
        
        p.setPen(QPen(border_col, 1.0))
        p.drawPath(border_path)
        
        cx = w / 2.0
        cy = h / 2.0
        
        chevron_col = QColor("#ffffff") if self.hovered else QColor("#999999")
        pen_chevron = QPen(chevron_col, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen_chevron)
        
        half_w = float(config.S(5.0))
        offset_y = float(config.S(2.5))
        
        if self.is_collapsed:
            # Arrow pointing UP (▲)
            p.drawLine(QPointF(cx - half_w, cy + offset_y - 0.5), QPointF(cx, cy - offset_y - 0.5))
            p.drawLine(QPointF(cx, cy - offset_y - 0.5), QPointF(cx + half_w, cy + offset_y - 0.5))
        else:
            # Arrow pointing DOWN (▼)
            p.drawLine(QPointF(cx - half_w, cy - offset_y + 0.5), QPointF(cx, cy + offset_y + 0.5))
            p.drawLine(QPointF(cx, cy + offset_y + 0.5), QPointF(cx + half_w, cy - offset_y + 0.5))

class SidebarButton(QPushButton):
    """
    Static sidebar item with a fixed 40x40 size and VS Code style static tooltip.
    Now draggable to allow panel repositioning.
    """
    def __init__(self, icon_text: str, label_text: str, activity_id: str, tooltip_widget=None, is_right_side: bool = False, is_draggable: bool = True, parent=None):
        super().__init__()
        if parent:
            self.setParent(parent)
        
        self.activity_id = activity_id
        
        image_name = ""
        if activity_id == "script_analysis":
            image_name = "script.png"
        elif activity_id == "silence":
            image_name = "silence.png"
        elif activity_id == "fillers":
            image_name = "fillers.png"
        elif activity_id == "main_panel":
            image_name = "main.png"
        elif activity_id == "assembly":
            image_name = "assembly.png"
        elif activity_id == "colors":
            image_name = "palette-icon.png"
        elif activity_id == "settings":
            image_name = "settings.png"
            
        from ..utils import get_layout_icon_path
        icon_path = get_layout_icon_path(image_name) if image_name else ""
        
        if icon_path and os.path.exists(icon_path):
            self.setIcon(QIcon(icon_path))
            self.setIconSize(QSize(config.S(24), config.S(24)))
        else:
            self.setText(icon_text)
        self.setFixedSize(config.S(40), config.S(40))
        self.setCursor(Qt.PointingHandCursor)
        self.custom_tooltip_text = label_text
        self.is_right_side = is_right_side
        self.is_draggable = is_draggable
        self.tooltip_widget = tooltip_widget
        self._bw_tooltip_managed = True
        self.drag_start_pos = None

        from gui.widgets.tooltip import TOOLTIP_DELAY_MS
        self._tooltip_delay_ms = TOOLTIP_DELAY_MS
        self.tooltip_timer = QTimer(self)
        self.tooltip_timer.setSingleShot(True)
        self.tooltip_timer.timeout.connect(self._show_tooltip)
        
        self.is_active = False
        self.set_active(False)

    def set_active(self, is_active: bool):
        self.is_active = is_active
        if is_active:
            border_css = "border-left" if self.is_right_side else "border-right"
            self.setStyleSheet(f"""
                QPushButton {{
                    color: white; 
                    font-size: {config.FS_PX(16)}px; 
                    background-color: #333333; 
                    border-radius: {config.S(4)}px;
                    border: none;
                    {border_css}: {config.S(2)}px solid {config.BTN_BG};
                }}
            """)
        else:
            self.setStyleSheet(f"""
                QPushButton {{
                    color: white; 
                    font-size: {config.FS_PX(16)}px; 
                    background: transparent; 
                    border-radius: {config.S(4)}px;
                    border: none;
                }}
                QPushButton:hover {{
                    background-color: {config.BTN_GHOST_BG};
                }}
            """)

    def _hide_tooltip(self):
        self.tooltip_timer.stop()
        from gui.widgets.tooltip import _is_qt_valid, resolve_tooltip_widget
        tip = self.tooltip_widget if _is_qt_valid(self.tooltip_widget) else resolve_tooltip_widget(self, create=False)
        if _is_qt_valid(tip):
            tip.hide()

    def enterEvent(self, event):
        from gui.widgets.tooltip import _is_qt_valid
        if _is_qt_valid(self.tooltip_widget) and self.tooltip_widget.isVisible():
            self.tooltip_timer.stop()
            self._show_tooltip()
        else:
            self.tooltip_timer.start(self._tooltip_delay_ms)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hide_tooltip()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._hide_tooltip()
        super().hideEvent(event)

    def wheelEvent(self, event):
        self._hide_tooltip()
        super().wheelEvent(event)

    def _show_tooltip(self):
        if not self.isVisible():
            return
        from gui.widgets.tooltip import _is_qt_valid, resolve_tooltip_widget
        tip = self.tooltip_widget if _is_qt_valid(self.tooltip_widget) else resolve_tooltip_widget(self)
        if _is_qt_valid(tip) and self.custom_tooltip_text:
            tip.show_at(self, self.custom_tooltip_text, self.is_right_side)

    def mousePressEvent(self, event):
        self._hide_tooltip()
        if event.button() == Qt.LeftButton:
            self.drag_start_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not self.is_draggable: return
        if not (event.buttons() & Qt.LeftButton):
            return
        if not self.drag_start_pos:
            return
        if (event.position().toPoint() - self.drag_start_pos).manhattanLength() < QGuiApplication.styleHints().startDragDistance():
            return
            
        drag = QDrag(self)
        mime = QMimeData()
        mime.setText(self.activity_id)
        drag.setMimeData(mime)
        
        self._drag_was_active = self.is_active
        
        was_active = self.is_active
        if was_active:
            self.set_active(False)  # Temporarily remove active CSS (green border)
            self.style().polish(self) # Force CSS update
        
        btn_pixmap = self.grab() # Take the perfect 40x40 photo without border
        
        if was_active:
            self.set_active(True) # Restore state
            self.style().polish(self)
        
        if self.is_active:
            panel_widget = self.window().activities.get(self.activity_id)
            if panel_widget:
                panel_pixmap = panel_widget.grab()
                scaled_panel = panel_pixmap.scaledToWidth(160, Qt.SmoothTransformation)
                composite = QPixmap(scaled_panel.size())
                composite.fill(Qt.transparent)
                p = QPainter(composite)
                p.setOpacity(0.6)
                p.drawPixmap(0, 0, scaled_panel)
                p.setOpacity(1.0)
                p.drawPixmap(0, 0, btn_pixmap)
                p.end()
                drag.setPixmap(composite)
                drag.setHotSpot(event.position().toPoint())
            else:
                drag.setPixmap(btn_pixmap)
                drag.setHotSpot(event.position().toPoint())
        else:
            # Snapshot the button for the drag icon
            drag.setPixmap(btn_pixmap)
            drag.setHotSpot(event.position().toPoint())
        
        # Execute drag
        if self._drag_was_active and self.window() and hasattr(self.window(), "_toggle_activity"):
            self.window()._toggle_activity(self.activity_id)
            
        self.hide()
        drag.exec(Qt.MoveAction)
        self.show()

# Re-export split widget modules for 100% backward import compatibility
from .inputs import (  # noqa: E402,F401
    CustomNumberInput,
    ToggleSwitch,
    ShortcutCaptureButton,
    MouseShortcutCaptureButton,
    CustomCheckBox,
    TrackSquareCheckbox,
    AssemblyModeSelector,
)
from .dropdowns import (  # noqa: E402,F401
    _popup_scrollbar_css,
    _position_popup_on_screen,
    CustomDropdown,
    TitleDropdown,
    SpeedDropdown,
    MultiSelectDropdown,
    SearchableDropdown,
)
from .assemble_button import (  # noqa: E402,F401
    AssembleArrowButton,
    AssembleSplitButton,
)
