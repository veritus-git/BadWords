#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: top_status_island.py
ROLE: GUI Component
DESCRIPTION:
Dynamic top island status widget displayed under the title bar.
Shapes 1:1 identically to AudioToggleTab (inverted trapezoid with curved bezier shoulders),
providing minimalist feedback during transcription with pure vector graphics (zero emojis).
"""

import re
from PySide6.QtWidgets import QWidget
from PySide6.QtCore import (
    Qt, QRectF, QPointF, QTimer, QVariantAnimation, QEasingCurve,
    Property, QEvent, Signal
)
from PySide6.QtGui import (
    QPainter, QColor, QFont, QPen, QBrush, QPainterPath, QFontMetrics
)
import config
from gui.vsync import get_refresh_interval_ms, subscribe_timer


class TopStatusIsland(QWidget):
    """
    A dynamic island widget attached to the bottom edge of the title bar.
    Shaped 1:1 like AudioToggleTab with smooth bezier shoulders, centered horizontally,
    with automatic width adjustment, animated slide-in/out, minimalist vector rendering,
    and an integrated vector stop (X) button while transcription is running.
    """

    cancel_requested = Signal()

    def __init__(self, parent_frame, main_window):
        super().__init__(parent_frame)
        self.main_window = main_window
        self.parent_frame = parent_frame

        self.setObjectName("TopStatusIsland")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet("background: transparent; border: none;")

        # State
        self._state = "idle"  # "idle", "working", "completed", "error"
        self._title_text = ""
        self._percent_text = ""
        self._stop_rect = QRectF()
        self._stop_hovered = False
        
        # Dimensions matching AudioToggleTab proportions
        self._c1 = float(config.S(12.0))
        self._c2 = float(config.S(15.0))
        self._c3 = float(config.S(25.0))
        self._island_height = float(config.S(24.0))

        self._current_width = float(config.S(190))
        self._target_width = float(config.S(190))
        self._pos_y = -self._island_height
        self._spinner_angle = 0

        # Cached fonts and metrics to prevent allocating QFont / querying FreeType on every frame
        self._f_lbl = config.make_font(config.UI_FONT_NAME, 8.5)
        self._f_bold = config.make_font(config.UI_FONT_NAME, 8.5, bold=True)
        self._fm_lbl = QFontMetrics(self._f_lbl)
        self._fm_bold = QFontMetrics(self._f_bold)

        # VSync-paced timer for vector spinner animation
        self._spinner_timer = QTimer(self)
        subscribe_timer(self._spinner_timer)
        self._spinner_timer.timeout.connect(self._on_spinner_tick)

        # Width morphing animation
        self._width_anim = QVariantAnimation(self)
        self._width_anim.setDuration(220)
        self._width_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._width_anim.valueChanged.connect(self._on_width_anim_step)

        # Y position slide animation
        self._pos_anim = QVariantAnimation(self)
        self._pos_anim.setDuration(300)
        self._pos_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._pos_anim.valueChanged.connect(self._on_pos_anim_step)
        self._pos_anim.finished.connect(self._on_pos_anim_finished)

        # Auto-dismiss timer for completion state
        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.slide_out)

        # Unified stop-button tooltip timer
        from gui.widgets.tooltip import TOOLTIP_DELAY_MS
        self._bw_tooltip_managed = True
        self._stop_tooltip_delay_ms = TOOLTIP_DELAY_MS
        self._stop_tooltip_timer = QTimer(self)
        self._stop_tooltip_timer.setSingleShot(True)
        self._stop_tooltip_timer.setInterval(TOOLTIP_DELAY_MS)
        self._stop_tooltip_timer.timeout.connect(self._show_stop_tooltip)

        # Parent event filter for window resize
        if parent_frame:
            parent_frame.installEventFilter(self)

        self.setFixedHeight(int(self._island_height))
        self.setFixedWidth(int(self._current_width))
        self.hide()

    def _get_titlebar_bottom_y(self) -> float:
        """Returns the bottom Y coordinate of the title bar."""
        tb = getattr(self.main_window, '_title_bar', None)
        if tb and tb.isVisible():
            return float(tb.y() + tb.height())
        return 0.0

    def _on_pos_anim_step(self, val):
        self._pos_y = float(val)
        self._reposition()

    def _on_width_anim_step(self, val):
        self._current_width = float(val)
        self.setFixedWidth(int(self._current_width))
        self._reposition()
        self.update()

    def _on_spinner_tick(self):
        if self._state == "working" and self.isVisible():
            iv = max(1, self._spinner_timer.interval())
            self._spinner_angle = (self._spinner_angle + 360.0 * (iv / 1000.0)) % 360.0
            self.update()

    def _ensure_z_order(self):
        """Ensures the island stays above content views but strictly behind/under the title bar."""
        if not self.isVisible():
            return
        self.raise_()
        tb = getattr(self.main_window, '_title_bar', None)
        if tb and tb.parent() == self.parent():
            tb.raise_()

    def _reposition(self):
        """Always centers horizontally inside the parent frame at the current Y."""
        if not self.parent_frame:
            return
        pw = float(self.parent_frame.width())
        x = (pw - self._current_width) / 2.0
        if self._state in ("working", "completed", "error") and self._pos_anim.state() != QVariantAnimation.Running:
            self._pos_y = self._get_titlebar_bottom_y()
        self.move(int(x), int(self._pos_y))

    def eventFilter(self, watched, event):
        if watched == self.parent_frame and event.type() == QEvent.Resize:
            self._reposition()
        return super().eventFilter(watched, event)

    def _calculate_target_width(self) -> float:
        """Calculates optimal tab width based on text, optional stop button, and shoulder curves."""
        icon_w = float(config.S(14.0))
        icon_gap = float(config.S(8.0))
        title_w = self._fm_lbl.horizontalAdvance(self._title_text) if self._title_text else 0
        pct_w = (float(config.S(8.0)) + self._fm_bold.horizontalAdvance(self._percent_text)) if self._percent_text else 0
        stop_w = (float(config.S(8.0)) + float(config.S(16.0))) if self._state == "working" else 0.0
        pad_x = float(config.S(18.0))

        content_w = icon_w + icon_gap + title_w + pct_w + stop_w + pad_x
        total_w = content_w + (self._c3 * 2.0)
        max_w = float(config.S(460))
        if self.parent_frame and self.parent_frame.width() > 0:
            max_w = min(max_w, max(float(config.S(220)), float(self.parent_frame.width()) - float(config.S(80))))
        return max(float(config.S(160)), min(max_w, total_w))

    def _show_stop_tooltip(self) -> None:
        if not self._stop_hovered or self._state != "working" or not self.isVisible():
            return
        try:
            from PySide6.QtGui import QCursor
            from gui.widgets.tooltip import resolve_tooltip_widget
            tip_widget = getattr(self.main_window, "shared_tooltip", None) or resolve_tooltip_widget(self)
            tip_text = (
                self.main_window.txt("tt_stop_transcription", "Cancel transcription")
                if hasattr(self.main_window, "txt")
                else "Cancel transcription"
            )
            if tip_widget is not None and tip_text:
                tip_widget.show_global(tip_text, QCursor.pos())
        except Exception:
            pass

    def _hide_stop_tooltip(self) -> None:
        try:
            if hasattr(self, "_stop_tooltip_timer") and self._stop_tooltip_timer is not None:
                self._stop_tooltip_timer.stop()
            from gui.widgets.tooltip import resolve_tooltip_widget
            tip_widget = getattr(self.main_window, "shared_tooltip", None) or resolve_tooltip_widget(self)
            if tip_widget is not None:
                tip_widget.hide()
        except Exception:
            pass

    def hideEvent(self, event):
        self._hide_stop_tooltip()
        super().hideEvent(event)

    def mouseMoveEvent(self, event):
        if self._state == "working" and not self._stop_rect.isNull():
            pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
            hit = self._stop_rect.adjusted(-3.0, -3.0, 3.0, 3.0).contains(pos)
            if hit != self._stop_hovered:
                self._stop_hovered = hit
                self.setCursor(Qt.PointingHandCursor if hit else Qt.ArrowCursor)
                if hit:
                    self._stop_tooltip_timer.start(self._stop_tooltip_delay_ms)
                else:
                    self._hide_stop_tooltip()
                self.update()
        else:
            if self._stop_hovered:
                self._stop_hovered = False
                self.setCursor(Qt.ArrowCursor)
                self._hide_stop_tooltip()
                self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._state == "working" and not self._stop_rect.isNull():
            pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
            if self._stop_rect.adjusted(-3.0, -3.0, 3.0, 3.0).contains(pos):
                self._stop_hovered = False
                self.setCursor(Qt.ArrowCursor)
                self._hide_stop_tooltip()
                self.cancel_requested.emit()
                event.accept()
                return
        super().mousePressEvent(event)

    def leaveEvent(self, event):
        if self._stop_hovered:
            self._stop_hovered = False
            self.setCursor(Qt.ArrowCursor)
            self._hide_stop_tooltip()
            self.update()
        super().leaveEvent(event)

    def _animate_to_target_width(self):
        new_target = self._calculate_target_width()
        if abs(new_target - self._target_width) > 2.0:
            self._target_width = new_target
            if self._width_anim.state() == QVariantAnimation.Running:
                self._width_anim.stop()
            self._width_anim.setStartValue(self._current_width)
            self._width_anim.setEndValue(self._target_width)
            self._width_anim.start()

    # --- Public Control API ---

    def show_progress(self, title: str, percent: int = -1):
        """Display the island with active spinning indicator and percentage."""
        if hasattr(self, "_dismiss_timer") and self._dismiss_timer is not None:
            self._dismiss_timer.stop()
        self._state = "working"
        cleaned_title = re.sub(r'[\s:\u2022\u2013\u2014-]*\d+%\s*$', '', str(title or "")).strip()
        self._title_text = cleaned_title
        self._percent_text = f"{percent}%" if percent >= 0 else ""

        if not self._spinner_timer.isActive():
            self._spinner_timer.start()

        # Set stable comfortable width (e.g. 215px) up front to avoid width morphing animation during transcription
        self._target_width = max(float(config.S(215)), self._calculate_target_width())
        self._current_width = self._target_width
        self.setFixedWidth(int(self._current_width))

        self.show()
        self._ensure_z_order()

        target_y = self._get_titlebar_bottom_y()
        if self._pos_anim.state() == QVariantAnimation.Running:
            self._pos_anim.stop()
        if self._pos_y < target_y:
            self._pos_anim.setStartValue(target_y - self._island_height)
            self._pos_anim.setEndValue(target_y)
            self._pos_anim.setEasingCurve(QEasingCurve.OutCubic)
            self._pos_anim.start()
        else:
            self._pos_y = target_y
            self._reposition()

        self.update()

    def update_percent(self, percent: int):
        """Minimalist progress update: updates the percentage badge without morphing width."""
        self._percent_text = f"{percent}%" if percent >= 0 else ""
        self._ensure_z_order()
        self.update()

    def update_chunk_info(self, c_idx: int = 0, tot: int = -1, pct: int = -1):
        """Compatibility method for chunk stream updates; minimalist: shows percent only."""
        self.update_percent(pct)

    def set_status(self, text: str):
        """Update the main title text, stripping any redundant trailing percentage."""
        cleaned = re.sub(r'[\s:\u2022\u2013\u2014-]*\d+%\s*$', '', str(text or "")).strip()
        self._title_text = cleaned
        self._ensure_z_order()
        new_w = max(float(config.S(215)), self._calculate_target_width())
        if abs(new_w - self._current_width) > 15.0:
            self._animate_to_target_width()
        else:
            self.update()

    def set_completed(self, message: str = ""):
        """Switch to completion state with green vector checkmark and auto-dismiss."""
        if hasattr(self, "_dismiss_timer") and self._dismiss_timer is not None:
            self._dismiss_timer.stop()
        self._state = "completed"
        self._stop_hovered = False
        self._stop_rect = QRectF()
        self._hide_stop_tooltip()
        self.setCursor(Qt.ArrowCursor)
        if self._spinner_timer.isActive():
            self._spinner_timer.stop()

        self._title_text = message if message else (
            self.main_window.txt("msg_transcription_complete") if hasattr(self.main_window, 'txt') else "Complete"
        )
        self._percent_text = ""
        new_w = max(float(config.S(215)), self._calculate_target_width())
        self._target_width = new_w
        self._current_width = new_w
        self.setFixedWidth(int(self._current_width))

        was_hidden = not self.isVisible()
        if was_hidden:
            self.show()
        self._ensure_z_order()

        target_y = self._get_titlebar_bottom_y()
        if self._pos_anim.state() == QVariantAnimation.Running:
            self._pos_anim.stop()
        if was_hidden and self._pos_y < target_y:
            start_y = target_y - self._island_height
            self._pos_y = start_y
            self._pos_anim.setStartValue(start_y)
            self._pos_anim.setEndValue(target_y)
            self._pos_anim.setEasingCurve(QEasingCurve.OutCubic)
            self._pos_anim.start()
            self._reposition()
        else:
            self._pos_y = target_y
            self._reposition()
        self.update()

        # Auto-slide out after 2.5 seconds
        self._dismiss_timer.start(2500)

    def set_error(self, err_msg: str):
        """Switch to error state with localized warning prefix and bounded single-line text."""
        if hasattr(self, "_dismiss_timer") and self._dismiss_timer is not None:
            self._dismiss_timer.stop()
        self._state = "error"
        self._stop_hovered = False
        self._stop_rect = QRectF()
        self._hide_stop_tooltip()
        self.setCursor(Qt.ArrowCursor)
        if self._spinner_timer.isActive():
            self._spinner_timer.stop()

        err_prefix = (
            self.main_window.txt("lbl_top_island_error", "Error")
            if hasattr(self.main_window, "txt")
            else "Error"
        )
        one_line = " ".join(str(err_msg or "").splitlines()).strip()
        if one_line:
            raw_title = f"{err_prefix}: {one_line}"
        else:
            raw_title = err_prefix
        max_text_w = int(config.S(320))
        self._title_text = self._fm_lbl.elidedText(raw_title, Qt.ElideRight, max_text_w)
        self._percent_text = ""
        new_w = max(float(config.S(215)), self._calculate_target_width())
        self._target_width = new_w
        self._current_width = new_w
        self.setFixedWidth(int(self._current_width))
        if self._pos_anim.state() == QVariantAnimation.Running:
            self._pos_anim.stop()
        if not self.isVisible():
            self.show()
        self._pos_y = self._get_titlebar_bottom_y()
        self._reposition()
        self._ensure_z_order()
        self.update()
        self._dismiss_timer.start(4000)

    def _on_pos_anim_finished(self):
        target_y = self._get_titlebar_bottom_y()
        if self._pos_y < target_y:
            self.hide()
            self._state = "idle"
            self._stop_hovered = False
            self._stop_rect = QRectF()
            self._hide_stop_tooltip()
            if self._spinner_timer.isActive():
                self._spinner_timer.stop()

    def slide_out(self):
        """Smoothly slide the island back up behind the title bar."""
        if hasattr(self, "_dismiss_timer") and self._dismiss_timer is not None:
            self._dismiss_timer.stop()
        if not self.isVisible() and self._state == "idle":
            return
        self._stop_hovered = False
        self._hide_stop_tooltip()
        self._ensure_z_order()
        target_y = self._get_titlebar_bottom_y() - self._island_height
        if self._pos_anim.state() == QVariantAnimation.Running:
            self._pos_anim.stop()
        self._pos_anim.setStartValue(self._pos_y)
        self._pos_anim.setEndValue(target_y)
        self._pos_anim.setEasingCurve(QEasingCurve.InCubic)
        self._pos_anim.start()

    def stop_and_cleanup(self) -> None:
        """Stops all timers/animations and removes event filters cleanly before teardown or scale rebuild."""
        for tmr_attr in ("_spinner_timer", "_dismiss_timer", "_stop_tooltip_timer"):
            tmr = getattr(self, tmr_attr, None)
            if tmr is not None:
                try:
                    tmr.stop()
                except Exception:
                    pass
        for anim_attr in ("_width_anim", "_pos_anim"):
            anim = getattr(self, anim_attr, None)
            if anim is not None:
                try:
                    anim.stop()
                except Exception:
                    pass
        self._hide_stop_tooltip()
        pf = getattr(self, "parent_frame", None)
        if pf is not None:
            try:
                from gui.utils import is_valid_qobj
                if is_valid_qobj(pf):
                    pf.removeEventFilter(self)
            except Exception:
                pass
        self._state = "idle"
        self._stop_hovered = False
        self._stop_rect = QRectF()

    # --- Vector Rendering (QPainter) ---
    # Shaped 1:1 like AudioToggleTab (inverted trapezoid with curved shoulders)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        w = float(self.width())
        h = float(self.height())
        c1 = self._c1
        c2 = self._c2
        c3 = self._c3

        # 1. Inverted Trapezoid Path with curved shoulders (1:1 mirror of AudioToggleTab)
        path = QPainterPath()
        # Top-left corner attached flush to title bar
        path.moveTo(0.0, 0.0)
        # Left shoulder curves down to bottom edge
        path.cubicTo(c1, 0.0, c2, h, c3, h)
        # Flat bottom edge
        path.lineTo(w - c3, h)
        # Right shoulder curves back up to top edge
        path.cubicTo(w - c2, h, w - c1, 0.0, w, 0.0)
        path.closeSubpath()

        # Fill background - slightly darker than the title bar (#191919) by just a couple shades
        bg_col = QColor("#161616")
        p.fillPath(path, QBrush(bg_col))

        # Border outline along shoulders and bottom edge
        if self._state == "completed":
            border_col = QColor("#23a559")
        elif self._state == "error":
            border_col = QColor("#e74c3c")
        else:
            border_col = QColor("#262626")
        border_path = QPainterPath()
        border_path.moveTo(0.5, 0.0)
        border_path.cubicTo(c1, 0.5, c2, h - 0.5, c3, h - 0.5)
        border_path.lineTo(w - c3, h - 0.5)
        border_path.cubicTo(w - c2, h - 0.5, w - c1, 0.5, w - 0.5, 0.0)
        p.setPen(QPen(border_col, 1.0))
        p.drawPath(border_path)

        # 2. Typography & Text metrics (pre-cached)
        f_lbl = self._f_lbl
        f_bold = self._f_bold
        fm_lbl = self._fm_lbl
        fm_bold = self._fm_bold

        icon_w = float(config.S(14.0))
        icon_gap = float(config.S(8.0))
        pct_w = (float(config.S(8.0)) + fm_bold.horizontalAdvance(self._percent_text)) if self._percent_text else 0
        stop_gap = float(config.S(8.0)) if self._state == "working" else 0.0
        stop_sz = float(config.S(15.0)) if self._state == "working" else 0.0

        # Center inside flat bottom area [c3, w - c3] and elide title if window is narrow
        flat_w = max(10.0, w - 2.0 * c3)
        avail_title_w = max(20.0, flat_w - (icon_w + icon_gap + pct_w + stop_gap + stop_sz + float(config.S(6.0))))
        display_title = (
            fm_lbl.elidedText(self._title_text, Qt.ElideRight, int(avail_title_w))
            if self._title_text
            else ""
        )
        title_w = fm_lbl.horizontalAdvance(display_title) if display_title else 0
        total_content_w = icon_w + icon_gap + title_w + pct_w + stop_gap + stop_sz
        start_x = c3 + max(0.0, (flat_w - total_content_w) / 2.0)

        # 3. Vector Status Indicator (Zero emojis)
        icon_cx = start_x + icon_w / 2.0
        icon_cy = h / 2.0
        icon_r = float(config.S(5.0))

        if self._state == "working":
            p.save()
            p.translate(icon_cx, icon_cy)
            p.rotate(self._spinner_angle)

            arc_rect = QRectF(-icon_r, -icon_r, icon_r * 2.0, icon_r * 2.0)
            spinner_pen = QPen(QColor("#23a559"), config.S(1.6), Qt.SolidLine, Qt.RoundCap)
            p.setPen(spinner_pen)
            p.drawArc(arc_rect, 0, 270 * 16)
            p.restore()

        elif self._state == "completed":
            check_pen = QPen(QColor("#2ecc71"), config.S(1.6), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            p.setPen(check_pen)
            check_path = QPainterPath()
            check_path.moveTo(icon_cx - config.S(4.0), icon_cy)
            check_path.lineTo(icon_cx - config.S(1.0), icon_cy + config.S(3.0))
            check_path.lineTo(icon_cx + config.S(4.5), icon_cy - config.S(3.0))
            p.drawPath(check_path)

        elif self._state == "error":
            err_pen = QPen(QColor("#e74c3c"), max(1.1, float(config.S(1.6))), Qt.SolidLine, Qt.RoundCap)
            p.setPen(err_pen)
            p.drawEllipse(QPointF(icon_cx, icon_cy), icon_r, icon_r)
            p.drawLine(QPointF(icon_cx, icon_cy - icon_r * 0.48), QPointF(icon_cx, icon_cy + icon_r * 0.12))
            p.drawPoint(QPointF(icon_cx, icon_cy + icon_r * 0.52))

        # 4. Text layout (minimalist: text + green % + optional vector stop X)
        cur_x = start_x + icon_w + icon_gap
        text_y = (h + fm_lbl.ascent() - fm_lbl.descent()) / 2.0

        if display_title:
            p.setFont(f_lbl)
            p.setPen(QColor("#a2a2a8"))
            p.drawText(QPointF(cur_x, text_y), display_title)
            cur_x += title_w

        if self._percent_text:
            cur_x += float(config.S(8))
            p.setFont(f_bold)
            p.setPen(QColor("#23a559"))
            p.drawText(QPointF(cur_x, text_y), self._percent_text)
            cur_x += fm_bold.horizontalAdvance(self._percent_text)

        if self._state == "working":
            cur_x += stop_gap
            stop_y = (h - stop_sz) / 2.0
            self._stop_rect = QRectF(cur_x, stop_y, stop_sz, stop_sz)
            if self._stop_hovered:
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(QColor("#3a2222")))
                p.drawEllipse(self._stop_rect)
            x_col = QColor("#e05c5c") if self._stop_hovered else QColor("#6e6e75")
            x_pen = QPen(x_col, max(1.1, float(config.S(1.3))), Qt.SolidLine, Qt.RoundCap)
            p.setPen(x_pen)
            cx_s = self._stop_rect.center().x()
            cy_s = self._stop_rect.center().y()
            d_s = float(config.S(3.2))
            p.drawLine(QPointF(cx_s - d_s, cy_s - d_s), QPointF(cx_s + d_s, cy_s + d_s))
            p.drawLine(QPointF(cx_s + d_s, cy_s - d_s), QPointF(cx_s - d_s, cy_s + d_s))
        else:
            self._stop_rect = QRectF()
