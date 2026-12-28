#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: labels.py
ROLE: GUI Widget
DESCRIPTION:
Custom text label widgets.
"""

from PySide6.QtCore import *
from PySide6.QtGui import *
from PySide6.QtWidgets import *
from PySide6.QtMultimedia import *
import config
from gui.vsync import get_refresh_interval_ms, subscribe_timer

# Aliases for original standard classes we override
_QPushButton = QPushButton
_QLabel = QLabel
_QRadioButton = QRadioButton

class QLabel(_QLabel):
    """Patched QLabel - shows a smooth marquee on hover whenever its text is wider
    than the label's display area (single-line labels only; wordWrap ignored)."""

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
        self.setMouseTracking(True)

    def _get_text_color(self):
        if hasattr(self, '_custom_color') and self._custom_color:
            c = QColor(self._custom_color)
            if c.isValid() and c.lightness() >= 45:
                return c
        ss = self.styleSheet() or ""
        if 'color:' in ss:
            import re
            m = re.search(r'(?:^|[;{])\s*color:\s*([^;!}]+)', ss)
            if m:
                c = QColor(m.group(1).strip())
                if c.isValid() and c.lightness() >= 45:
                    return c
        pal_c = self.palette().windowText().color()
        if pal_c.isValid() and pal_c.lightness() >= 60:
            return pal_c
        return QColor(getattr(config, "FG_COLOR", "#d9d9d9"))

    def _mq_get_text(self):
        t = super().text()
        # Strip HTML tags for advance measurement
        import re as _re
        return _re.sub(r'<[^>]+>', '', t)

    def _mq_active(self):
        """Only run marquee for single-line, non-wrapping labels with enough text."""
        if self.wordWrap():
            return False
        t = self._mq_get_text()
        return bool(t) and len(t.strip()) > 3

    def enterEvent(self, event):
        super().enterEvent(event)
        if not self._mq_active():
            return
        self._mq_hovered = True
        try:
            fm = self.fontMetrics()
            avail = self.contentsRect().width()
            if fm.horizontalAdvance(self._mq_get_text()) > avail:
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
        fm = self.fontMetrics()
        avail = self.contentsRect().width()
        text = self._mq_get_text()
        max_scroll = float(max(0, fm.horizontalAdvance(text) - avail))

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

        painter = QPainter(self)
        painter.setRenderHint(QPainter.TextAntialiasing)
        cr = self.contentsRect()
        painter.setClipRect(cr)

        if self._mq_alpha < 1.0:
            painter.setOpacity(max(0.0, min(1.0, self._mq_alpha)))

        raw_text = super().text()
        text_color = self._get_text_color()
        if "<" in raw_text and ">" in raw_text:
            from PySide6.QtGui import QTextDocument
            doc = QTextDocument()
            doc.setDefaultFont(self.font())
            doc.setHtml(f"<div style='color: {text_color.name()};'>{raw_text}</div>")
            doc.setDocumentMargin(0)
            
            y_pos = cr.top() + (cr.height() - doc.size().height()) / 2
            painter.translate(cr.left() - int(self._mq_pos), y_pos)
            doc.drawContents(painter)
        else:
            painter.setPen(text_color)
            painter.setFont(self.font())
            text = self._mq_get_text()
            draw_rect = QRect(cr.left() - int(self._mq_pos), cr.top(), 9999, cr.height())
            painter.drawText(draw_rect, Qt.AlignLeft | Qt.AlignVCenter, text)

from gui.widgets.tooltip import IDETooltip  # noqa: E402,F401

class MarqueeLabel(QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._full_text = text
        self._mq_timer = QTimer(self)
        subscribe_timer(self._mq_timer)
        self._mq_timer.timeout.connect(self._scroll_step)
        self._mq_pos = 0.0
        self._hovered = False
        self.setMouseTracking(True)
        self.setStyleSheet(f"color: #d4d4d4; font-size: {config.FS_PX(9.5)}px;")

    def setText(self, text):
        self._full_text = text
        self._mq_pos = 0.0
        super().setText(text)
        self.update()

    def text(self):
        return self._full_text

    def enterEvent(self, event):
        self._hovered = True
        if self._is_truncated():
            self._mq_timer.setInterval(get_refresh_interval_ms())
            self._mq_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._mq_timer.stop()
        self._mq_pos = 0.0
        self.update()
        super().leaveEvent(event)

    def _is_truncated(self):
        fm = self.fontMetrics()
        return fm.horizontalAdvance(self._full_text) > self.width()

    def _scroll_step(self):
        fm = self.fontMetrics()
        txt_w = fm.horizontalAdvance(self._full_text)
        iv = max(1, self._mq_timer.interval())
        step = 48.0 * (iv / 1000.0)
        self._mq_pos += step
        if self._mq_pos > txt_w + 20:
            self._mq_pos = -self.width()
        self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QColor
        from PySide6.QtCore import Qt

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fm = self.fontMetrics()

        if self._hovered and self._is_truncated() and self._mq_timer.isActive():
            p.setPen(QColor("#ffffff"))
            p.drawText(int(-self._mq_pos), fm.ascent() + (self.height() - fm.height()) // 2, self._full_text)
        else:
            elided = fm.elidedText(self._full_text, Qt.ElideRight, max(1, self.width()))
            p.setPen(QColor("#d4d4d4"))
            p.drawText(0, fm.ascent() + (self.height() - fm.height()) // 2, elided)
