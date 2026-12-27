#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: sliders.py
ROLE: GUI Widget
DESCRIPTION:
Custom slider widgets for configuration settings.
"""

from PySide6.QtCore import *
from PySide6.QtGui import *
from PySide6.QtWidgets import *
from PySide6.QtMultimedia import *

# Aliases for original standard classes we override
_QPushButton = QPushButton
_QLabel = QLabel
_QRadioButton = QRadioButton

class JumpSlider(QSlider):
    """
    Sleek, borderless jump slider drawn with pure anti-aliased vector geometry.
    Has zero extra background height, does not push elements apart, and renders
    the handle as an unclipped, perfectly smooth circular dot that gently expands on hover.
    """
    def __init__(self, orientation=Qt.Horizontal, parent=None, snap_step: int = 1):
        super().__init__(orientation, parent)
        import config
        self.config = config
        self.setFixedHeight(config.S(20))
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setStyleSheet("background: transparent; border: none; margin: 0px; padding: 0px;")
        self._hovered = False
        self._dragging = False
        self._opacity = 1.0
        self._has_explicit_opacity = False
        self._transcription_ratio = None
        self._center_mark_ratio = None
        self._snap_step = max(1, int(snap_step))

    def set_opacity(self, val: float) -> None:
        self._has_explicit_opacity = True
        self._opacity = max(0.0, min(1.0, float(val)))
        self.update()

    def sizeHint(self):
        return QSize(self.config.S(150), self.config.S(20))

    def minimumSizeHint(self):
        return QSize(self.config.S(90), self.config.S(18))

    def _value_from_x(self, pos_x: float) -> int:
        w = max(1, self.width())
        ratio = max(0.0, min(1.0, pos_x / float(w)))
        if self._transcription_ratio is not None:
            ratio = min(ratio, self._transcription_ratio)
        raw_val = self.minimum() + ((self.maximum() - self.minimum()) * ratio)
        step = getattr(self, "_snap_step", 1)
        if step > 1:
            snapped = int(round((raw_val - self.minimum()) / float(step))) * step + self.minimum()
            return max(self.minimum(), min(self.maximum(), snapped))
        return max(self.minimum(), min(self.maximum(), int(round(raw_val))))

    def set_transcription_progress(self, ratio: float = None):
        """Sets transcription progress ratio (0.0 to 1.0) or None to clear."""
        self._transcription_ratio = max(0.0, min(1.0, float(ratio))) if ratio is not None else None
        self.update()

    def set_center_mark_ratio(self, ratio: float = None):
        """Sets an optional subtle reference tick mark along the slider groove (e.g. 0.5 for 100%)."""
        self._center_mark_ratio = max(0.0, min(1.0, float(ratio))) if ratio is not None else None
        self.update()

    def enterEvent(self, ev):
        if self.isEnabled():
            self._hovered = True
            self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hovered = False
        self.update()
        super().leaveEvent(ev)

    def sliderChange(self, change):
        super().sliderChange(change)
        self.update()

    def mousePressEvent(self, ev):
        from PySide6.QtCore import Qt
        if not self.isEnabled():
            return
        if ev.button() == Qt.LeftButton:
            self._dragging = True
            pos_x = ev.position().x() if hasattr(ev, 'position') else ev.x()
            val = self._value_from_x(pos_x)
            self.setValue(val)
            self.sliderPressed.emit()
            self.sliderMoved.emit(val)
            self.update()
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        from PySide6.QtCore import Qt
        if not self.isEnabled():
            return
        if ev.buttons() & Qt.LeftButton:
            pos_x = ev.position().x() if hasattr(ev, 'position') else ev.x()
            val = self._value_from_x(pos_x)
            self.setValue(val)
            self.sliderMoved.emit(val)
            self.update()
            ev.accept()
            return
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        from PySide6.QtCore import Qt
        if not self.isEnabled():
            self._dragging = False
            return
        if ev.button() == Qt.LeftButton:
            self._dragging = False
            self.sliderReleased.emit()
            self.update()
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def _paint_slider(self, painter: QPainter):
        w = float(self.width())
        h = float(self.height())
        cy = h / 2.0
        scale = float(getattr(self.config, "SCALE_FACTOR", 1.0))
        line_h = max(3.0, 4.0 * scale)
        radius = line_h / 2.0

        # Progress ratio
        rng = self.maximum() - self.minimum()
        ratio = (self.value() - self.minimum()) / float(rng) if rng > 0 else 0.0
        ratio = max(0.0, min(1.0, ratio))

        # 1. Background unplayed track (solid opaque dark grey)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#383838"))
        painter.drawRoundedRect(QRectF(0.0, cy - line_h / 2.0, w, line_h), radius, radius)

        # 2. Played progress track (accent green #1ed760)
        played_w = w * ratio
        if played_w > 0:
            painter.setBrush(QColor("#1ed760"))
            painter.drawRoundedRect(QRectF(0.0, cy - line_h / 2.0, played_w, line_h), radius, radius)

        # 2.2. Optional subtle center reference notch (e.g. 100% on 0-200% volume slider)
        if self._center_mark_ratio is not None:
            mark_x = max(1.0, min(w - 1.0, w * self._center_mark_ratio))
            mark_h = line_h + max(4.0, 5.0 * scale)
            painter.setPen(QPen(QColor(255, 255, 255, 95), max(1.1, 1.3 * scale), Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(mark_x, cy - mark_h / 2.0), QPointF(mark_x, cy + mark_h / 2.0))
            painter.setPen(Qt.NoPen)

        # 2.5. Transcription boundary tick mark (kreseczka showing transcription extent)
        if self._transcription_ratio is not None:
            tick_x = max(0.0, min(w, w * self._transcription_ratio))
            tick_h = line_h + max(4.0, 6.0 * scale)
            painter.setPen(QPen(QColor("#dddddd"), max(1.5, 2.0 * scale), Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(tick_x, cy - tick_h / 2.0), QPointF(tick_x, cy + tick_h / 2.0))

        # 3. Smooth white circle dot scaled cleanly without clipping
        base_r = (6.8 if (self._hovered or self._dragging) else 5.2) * scale
        r = min(base_r, max(2.5, (h - 1.5) / 2.0))
        dot_x = max(r, min(w - r, played_w))
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(dot_x, cy), r, r)

    def paintEvent(self, ev):
        eff_op = float(getattr(self, "_opacity", 1.0))
        if not self.isEnabled() and not getattr(self, "_has_explicit_opacity", False) and eff_op > 0.99:
            eff_op = 0.35
        if eff_op >= 0.99:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            self._paint_slider(painter)
            return

        # INVARIANT (#030): Composite full-opacity slider into a DPR-aware transparent
        # QPixmap before applying eff_op so the white handle dot never bleeds the track.
        dpr = max(1.0, float(self.devicePixelRatioF()))
        pm_w = max(1, int(round(self.width() * dpr)))
        pm_h = max(1, int(round(self.height() * dpr)))
        pm = QPixmap(pm_w, pm_h)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)

        p_buf = QPainter(pm)
        p_buf.setRenderHint(QPainter.Antialiasing, True)
        self._paint_slider(p_buf)
        p_buf.end()

        painter = QPainter(self)
        painter.setOpacity(eff_op)
        painter.drawPixmap(0, 0, pm)


class SlimAudioSeekBar(JumpSlider):
    """
    Backward-compatible subclass for the audio preview seekbar.
    """
    def __init__(self, orientation=Qt.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self.setRange(0, 1000)
        self.setValue(0)
        self.setFixedHeight(self.config.S(14))



