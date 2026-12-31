#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: welcome_view.py
ROLE: GUI View
DESCRIPTION:
Welcome screen with smooth Y-axis vertical centering of both workspaces,
hardware-accelerated sequential fade transition, rock-solid horizontal centering,
and adaptive support for both Standalone (file import / DaVinci switch) and
Embedded DaVinci Resolve modes.
Adheres strictly to the BadWords design system: dark aesthetics, zero emojis,
vector SVG icons, and embedded Ubuntu font consistency across all platforms.
"""

import math
import os
import sys
from PySide6.QtCore import Qt, QSize, QEasingCurve, QVariantAnimation, QPropertyAnimation, QRectF, QTimer, QCoreApplication, QEvent, QThread, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QStackedWidget,
    QLineEdit, QTextEdit, QSizePolicy, QGraphicsOpacityEffect, QFrame, QScrollArea,
    QFileDialog, QDialog,
)
from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QLinearGradient, QFontMetrics, QTextDocument
from PySide6.QtSvg import QSvgRenderer

import config
from gui.utils import get_play_icon, get_layout_icon_path
from gui.views.welcome_hub import (
    HUB_BG,
    ProjectRenameDialog,
    WelcomeHubWidget,
    _SVG_ARROW_LEFT,
    _svg_icon,
)
from gui.widgets.buttons import CustomDropdown, SearchableDropdown, MultiSelectDropdown, ToggleSwitch, ReloadButton
from gui.widgets.file_drop_zone import FileDropZone


from startup.runtime_mode import is_embedded_in_resolve  # noqa: E402, F401


def _is_valid_qobj(obj) -> bool:
    """Return True if a PySide6/Qt wrapper still backs a live C++ QObject."""
    if obj is None:
        return False
    try:
        from shiboken6 import isValid
        return bool(isValid(obj))
    except Exception:
        return True


def force_sync_geometry(w: QWidget):
    """
    Recursively ensures all child layouts and widget geometries are polished,
    activated, and processed immediately. Prevents layout lag, dirty-state caching,
    and visual jumping when grabbing pixmaps or displaying hidden stacked pages.
    """
    if not w:
        return
    w.ensurePolished()
    for child in w.findChildren(QWidget):
        child.ensurePolished()
        if child.layout():
            child.layout().activate()
        child.updateGeometry()
    if w.layout():
        w.layout().activate()
    w.updateGeometry()
    QCoreApplication.sendPostedEvents(w, QEvent.LayoutRequest)



class _WorkspaceFadeCanvas(QWidget):
    """
    Renders a hardware-accelerated sequential Fade Out -> Fade In transition.
    Renders on a solid background matching config.BG_COLOR to completely eliminate
    double alpha-blending, brightness flashes, and color glitches.
    Phase 1 (0.0 -> 0.45): Pure fade OUT of outgoing workspace (1.0 -> 0.0).
    Phase 2 (0.45 -> 0.55): Clean darkness buffer with zero overlapping controls.
    Phase 3 (0.55 -> 1.0): Pure fade IN of incoming workspace (0.0 -> 1.0).
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.pix_from = None
        self.pix_to = None
        self.progress = 0.0
        self.hide()

    def set_transition(self, pix_from: QPixmap, pix_to: QPixmap):
        self.pix_from = pix_from
        self.pix_to = pix_to
        self.progress = 0.0
        self.show()
        self.raise_()

    def set_progress(self, p: float):
        self.progress = p
        self.update()

    def finish(self):
        self.pix_from = None
        self.pix_to = None
        self.progress = 0.0
        self.hide()

    def paintEvent(self, event):
        if not self.pix_from and not self.pix_to:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        painter.fillRect(self.rect(), QColor(config.BG_COLOR))

        p = self.progress
        w = self.width()

        if self.pix_from and p < 0.65:
            alpha_from = max(0.0, min(1.0, (0.65 - p) / 0.65))
            painter.setOpacity(alpha_from)
            dpr_from = self.pix_from.devicePixelRatio() if hasattr(self.pix_from, 'devicePixelRatio') and self.pix_from.devicePixelRatio() > 0 else 1.0
            log_w_from = self.pix_from.width() / dpr_from
            x_from = int(round((w - log_w_from) / 2.0))
            painter.drawPixmap(x_from, 0, self.pix_from)

        if self.pix_to and p > 0.35:
            alpha_to = max(0.0, min(1.0, (p - 0.35) / 0.65))
            painter.setOpacity(alpha_to)
            dpr_to = self.pix_to.devicePixelRatio() if hasattr(self.pix_to, 'devicePixelRatio') and self.pix_to.devicePixelRatio() > 0 else 1.0
            log_w_to = self.pix_to.width() / dpr_to
            x_to = int(round((w - log_w_to) / 2.0))
            painter.drawPixmap(x_to, 0, self.pix_to)

        painter.end()


class WelcomeBrandingWidget(QWidget):
    """
    Renders the authentic vector 'BadWords' branding logo in Helvetica Neue
    consistently across all platforms from badwords-welcome-branding.svg.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("welcome_title")
        svg_path = get_layout_icon_path("badwords-welcome-branding.svg")
        self.renderer = QSvgRenderer(svg_path, self)
        s = self.renderer.defaultSize()
        self.aspect = float(s.width()) / float(max(1, s.height())) if not s.isEmpty() else 6.046
        target_h = config.S(36)
        target_w = int(target_h * self.aspect)
        self.setFixedSize(target_w, target_h)

    def sizeHint(self) -> QSize:
        h = config.S(36)
        return QSize(int(h * self.aspect), h)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.renderer.isValid():
            self.renderer.render(p, self.rect())


class AnimatedUnderlineGlowModeSwitch(QWidget):
    """
    Mode switcher with continuous gray baseline, active green segment,
    upward soft flame gradient, and smooth cubic bezier animation.
    Aligned flush with inputs below.
    """
    def __init__(self, tab1_text: str, tab2_text: str, parent=None):
        super().__init__(parent)
        self.active_idx = 0
        self._anim_pos = 0.0
        self.on_change = None
        self._anim = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.btn1 = QPushButton(tab1_text)
        self.btn2 = QPushButton(tab2_text)
        for btn in (self.btn1, self.btn2):
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(config.S(30))

        self.btn1.clicked.connect(lambda: self.set_index(0, trigger_callback=True))
        self.btn2.clicked.connect(lambda: self.set_index(1, trigger_callback=True))

        lay.addWidget(self.btn1, 1)
        lay.addWidget(self.btn2, 1)
        self.update_styles()

    def set_index(self, idx: int, trigger_callback: bool = False):
        if self.active_idx == idx and not trigger_callback:
            return
        self.active_idx = idx
        self.update_styles()

        if trigger_callback and self.on_change:
            self.on_change(idx)

    def animate_indicator(self, idx: int, duration: int = 400):
        target_pos = float(idx)
        if self._anim is not None:
            self._anim.stop()

        if duration <= 0:
            self._anim_pos = target_pos
            self.update()
            return

        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(self._anim_pos)
        anim.setEndValue(target_pos)
        anim.setEasingCurve(QEasingCurve.InOutCubic)

        def _on_val(v):
            self._anim_pos = v
            self.update()

        anim.valueChanged.connect(_on_val)
        self._anim = anim
        anim.start()

    def update_styles(self):
        self.btn1.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                color: {"#ffffff" if self.active_idx == 0 else "#777777"};
                font-family: "{config.UI_FONT_NAME}";
                font-weight: {"bold" if self.active_idx == 0 else "normal"};
                font-size: {config.FS_PX(9.5)}px;
                padding-bottom: {config.S(4)}px;
            }}
            QPushButton:hover {{
                color: {"#ffffff" if self.active_idx == 0 else "#bbbbbb"};
            }}
        """)
        self.btn2.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                color: {"#ffffff" if self.active_idx == 1 else "#777777"};
                font-family: "{config.UI_FONT_NAME}";
                font-weight: {"bold" if self.active_idx == 1 else "normal"};
                font-size: {config.FS_PX(9.5)}px;
                padding-bottom: {config.S(4)}px;
            }}
            QPushButton:hover {{
                color: {"#ffffff" if self.active_idx == 1 else "#bbbbbb"};
            }}
        """)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = float(self.width())
        h = float(self.height())
        half_w = w / 2.0

        p.setPen(QPen(QColor("#333333"), 1.0))
        p.drawLine(0, int(h - 1), int(w), int(h - 1))

        cur_left = self._anim_pos * half_w
        active_rect = QRectF(cur_left, 0, half_w, h - 1)

        grad = QLinearGradient(0, h, 0, 0)
        grad.setColorAt(0.0, QColor(26, 122, 62, 75))
        grad.setColorAt(0.45, QColor(26, 122, 62, 20))
        grad.setColorAt(1.0, QColor(26, 122, 62, 0))
        p.fillRect(active_rect, grad)

        p.setPen(QPen(QColor("#1a7a3e"), 2.0))
        p.drawLine(int(active_rect.left()), int(h - 1), int(active_rect.right()), int(h - 1))


class _StatusDotWidget(QWidget):
    """Paints a soft anti-aliased status circle (green for connected, red for disconnected)."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._connected = False
        self.setFixedSize(config.S(8), config.S(8))

    def set_connected(self, conn: bool):
        self._connected = conn
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor("#38c172") if self._connected else QColor("#e05555")
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawEllipse(0, 0, config.S(8), config.S(8))
        p.end()


class SourceHeaderWidget(QWidget):
    """
    Header label above the Source dropdown:
    - Left: 'Source' / 'Źródło' + Info icon ⓘ (always visible, describes input & connection)
    - Right: Soft status dot + 'Connected: ProjectName' (or 'Disconnected')
      Only shown when DaVinci Resolve is selected.
    """
    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.setFixedHeight(config.S(18))
        self.setStyleSheet("background: transparent;")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(config.S(4))

        self.lbl_title = QLabel(win.txt("src_source") if hasattr(win, 'txt') else "Source")
        self.lbl_title.setFixedHeight(config.S(18))
        self.lbl_title.setStyleSheet(
            f"color: #9e9e9e; font-size: {config.FS_PX(9.5)}px; font-weight: 500;"
            f" font-family: '{config.UI_FONT_NAME}'; background: transparent; padding: 0;"
        )
        lay.addWidget(self.lbl_title)

        # Info icon moved right next to Source text, matching Model info icon
        self.info_icon = self.win._create_info_icon("") if hasattr(self.win, '_create_info_icon') else QLabel()
        lay.addWidget(self.info_icon)
        lay.addStretch()

        self.status_container = QWidget()
        self.status_container.setFixedHeight(config.S(18))
        self.status_container.setStyleSheet("background: transparent;")
        stat_lay = QHBoxLayout(self.status_container)
        stat_lay.setContentsMargins(0, 0, 0, 0)
        stat_lay.setSpacing(config.S(4))

        self.dot = _StatusDotWidget()
        stat_lay.addWidget(self.dot)

        self.lbl_status = QLabel()
        self.lbl_status.setStyleSheet(
            f"font-size: {config.FS_PX(8.0)}px; font-family: '{config.UI_FONT_NAME}';"
            f" background: transparent; padding: 0;"
        )
        stat_lay.addWidget(self.lbl_status)
        lay.addWidget(self.status_container)

        self._full_status_text = ""
        self._full_project_name = ""

        if getattr(win, 'current_source_type', 'file') == "resolve":
            self.status_container.show()
        else:
            self.status_container.hide()
        self.update_status()

    def _update_status_elision(self):
        if not hasattr(self, '_full_status_text') or not self._full_status_text:
            return
        w = self.width() if self.width() > 0 else config.S(380)
        left_w = self.lbl_title.sizeHint().width() + self.info_icon.sizeHint().width() + config.S(24)
        dot_w = config.S(16)
        avail_w = max(config.S(100), w - left_w - dot_w)
        fm = self.lbl_status.fontMetrics()
        elided = fm.elidedText(self._full_status_text, Qt.ElideRight, avail_w)
        self.lbl_status.setText(elided)
        self.status_container.setMaximumWidth(avail_w + dot_w)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_status_elision()

    def set_source_mode(self, mode: str, animated: bool = False, duration: int = 310):
        self.update_status(animated=False)
        if mode == "resolve":
            if animated and self.isVisible():
                self._animate_status_container(True, duration)
            else:
                self.status_container.show()
        else:
            if animated and self.isVisible() and self.status_container.isVisible():
                self._animate_status_container(False, duration)
            else:
                self.status_container.hide()

    def _animate_status_container(self, show: bool, duration: int = 310):
        if not _is_valid_qobj(self) or not _is_valid_qobj(self.status_container):
            return
        if getattr(self, '_status_fade_anim', None) and _is_valid_qobj(self._status_fade_anim) and self._status_fade_anim.state() == QPropertyAnimation.Running:
            self._status_fade_anim.stop()
        eff = QGraphicsOpacityEffect(self.status_container)
        self.status_container.setGraphicsEffect(eff)
        if show:
            self.status_container.show()
            eff.setOpacity(0.0)
            anim = QPropertyAnimation(eff, b"opacity", self.status_container)
            anim.setDuration(duration)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.InOutCubic)
            def _clean_in():
                if _is_valid_qobj(self) and _is_valid_qobj(self.status_container):
                    self.status_container.setGraphicsEffect(None)
            anim.finished.connect(_clean_in)
            self._status_fade_anim = anim
            anim.start()
        else:
            eff.setOpacity(1.0)
            anim = QPropertyAnimation(eff, b"opacity", self.status_container)
            anim.setDuration(duration)
            anim.setStartValue(1.0)
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.InOutCubic)
            def _clean_out():
                if _is_valid_qobj(self) and _is_valid_qobj(self.status_container):
                    self.status_container.hide()
                    self.status_container.setGraphicsEffect(None)
            anim.finished.connect(_clean_out)
            self._status_fade_anim = anim
            anim.start()

    def update_status(self, animated: bool = True):
        rh = getattr(self.win.engine, 'resolve_handler', None) if hasattr(self.win, 'engine') else None
        is_conn = rh.is_connected() if rh else False
        project_name = rh.get_current_project_name() if rh else ""
        is_bridge = rh.is_bridge_connected() if rh else False

        old_status = getattr(self, '_full_status_text', '')

        self.dot.set_connected(is_conn)
        if is_conn:
            disp_project = project_name or (self.win.txt("lbl_active") if hasattr(self.win, 'txt') else "Active")
            if is_bridge:
                txt_tpl = self.win.txt("status_resolve_bridge_connected") if hasattr(self.win, 'txt') else "Connected (Bridge): {project}"
            else:
                txt_tpl = self.win.txt("status_resolve_connected") if hasattr(self.win, 'txt') else "Connected: {project}"
            full_status = txt_tpl.replace("{project}", disp_project)
            self._full_status_text = full_status
            self._full_project_name = disp_project
            self._update_status_elision()
            self.lbl_status.setStyleSheet(
                f"color: #70c080; font-size: {config.FS_PX(8.0)}px; font-family: '{config.UI_FONT_NAME}';"
                f" background: transparent; padding: 0;"
            )
            tt_tpl = self.win.txt("status_resolve_tooltip") if hasattr(self.win, 'txt') else "Connected to DaVinci Resolve project: {project}"
            tt_text = tt_tpl.replace("{project}", disp_project)
            self.setToolTip(tt_text)
            self.lbl_status.setToolTip(tt_text)
        else:
            self._full_status_text = self.win.txt("status_resolve_not_connected") if hasattr(self.win, 'txt') else "No connection"
            self._full_project_name = ""
            self._update_status_elision()
            self.lbl_status.setStyleSheet(
                f"color: #e05555; font-size: {config.FS_PX(8.0)}px; font-family: '{config.UI_FONT_NAME}';"
                f" background: transparent; padding: 0;"
            )
            self.setToolTip("")
            self.lbl_status.setToolTip("")

        page_anim = getattr(getattr(self.win, 'welcome_page', None), '_is_animating', False)
        if (animated and old_status and old_status != self._full_status_text 
                and self.status_container.isVisible() and not page_anim):
            eff = QGraphicsOpacityEffect(self.status_container)
            self.status_container.setGraphicsEffect(eff)
            anim = QPropertyAnimation(eff, b"opacity", self.status_container)
            anim.setDuration(220)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.InOutCubic)
            def _clean():
                if _is_valid_qobj(self) and _is_valid_qobj(self.status_container):
                    self.status_container.setGraphicsEffect(None)
            anim.finished.connect(_clean)
            self._status_anim = anim
            anim.start()

        is_installed = False
        is_studio = False
        if rh:
            ed_info = rh.get_resolve_edition_info() if hasattr(rh, 'get_resolve_edition_info') else {}
            is_installed = bool(ed_info.get("installed", False))
            if is_installed:
                if ed_info.get("edition") == "Studio":
                    is_studio = True
                elif ed_info.get("edition") != "Free":
                    if hasattr(rh, 'os_doc') and rh.os_doc:
                        util_dirs = rh.os_doc.get_resolve_script_utility_dirs()
                        has_py = any(os.path.isfile(os.path.join(d, "BadWords.py")) for d in util_dirs if os.path.isdir(d))
                        has_lua = any(os.path.isfile(os.path.join(d, "BadWords Bridge.lua")) for d in util_dirs if os.path.isdir(d))
                        if has_py and not has_lua:
                            is_studio = True

        if not is_installed:
            tip_key = "tt_source_info_not_installed"
        elif is_studio:
            tip_key = "tt_source_info_studio"
        else:
            tip_key = "tt_source_info_free"

        is_mas_active = bool(
            (rh and hasattr(rh, 'is_mas_sandbox_active') and rh.is_mas_sandbox_active() is True)
            or (is_installed and bool(ed_info.get("is_mas", False)))
        )
        tip = self.win.txt(tip_key) if hasattr(self.win, 'txt') else ""
        if is_mas_active and hasattr(self.win, 'txt'):
            mas_note = self.win.txt("tt_source_info_mas_note")
            if mas_note and mas_note != "tt_source_info_mas_note":
                tip = f"{tip} {mas_note}".strip() if tip else mas_note
        if hasattr(self, 'info_icon') and self.info_icon:
            from gui.widgets.tooltip import set_tooltip_spec
            from gui.widgets.tooltip_specs import build_combined_source_info_spec
            self.info_icon.show()
            self.info_icon.custom_tooltip_text = tip or ""
            _txt_fn = self.win.txt if hasattr(self.win, 'txt') else (lambda k: "")
            _base_key = tip_key
            _incl_mas = is_mas_active
            set_tooltip_spec(
                self.info_icon,
                lambda bk=_base_key, tf=_txt_fn, im=_incl_mas: build_combined_source_info_spec(
                    bk, tf, include_mas_note=im
                ),
            )

        # Update stop bridge buttons visibility
        is_resolve_mode = (getattr(self.win, 'current_source_type', 'file') == 'resolve')
        for box in (getattr(self.win, 'source_actions_0', None), getattr(self.win, 'source_actions_1', None)):
            if box:
                box.set_state(is_resolve_mode, is_bridge, animated=False)


class DavinciSourceBox(QWidget):
    """
    Groups DaVinci Resolve timeline selector and track selector with consistent 14px gap.
    """
    def __init__(self, vbox_tl: QVBoxLayout, vbox_tr: QVBoxLayout, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(vbox_tl)
        lay.addSpacing(config.S(14))
        lay.addLayout(vbox_tr)
        self.setFixedHeight(config.S(118))


class _SourceFadeCanvas(QWidget):
    """
    Renders a hardware-accelerated sequential Fade Out -> Fade In transition.
    Renders on a solid background matching config.BG_COLOR to completely eliminate
    double alpha-blending, brightness flashes, and color glitches, matching
    _WorkspaceFadeCanvas 1:1.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.pix_from = None
        self.pix_to = None
        self.progress = 0.0
        self.hide()

    def set_transition(self, pix_from: QPixmap, pix_to: QPixmap):
        self.pix_from = pix_from
        self.pix_to = pix_to
        self.progress = 0.0
        self.show()
        self.raise_()
        self.update()

    def set_progress(self, p: float):
        self.progress = p
        self.update()

    def finish(self):
        self.pix_from = None
        self.pix_to = None
        self.progress = 0.0
        self.hide()

    def paintEvent(self, event):
        if not self.pix_from and not self.pix_to:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        painter.fillRect(self.rect(), QColor(config.BG_COLOR))

        p = self.progress
        w = self.width()

        if self.pix_from and p < 0.65:
            alpha_from = max(0.0, min(1.0, (0.65 - p) / 0.65))
            painter.setOpacity(alpha_from)
            dpr_from = self.pix_from.devicePixelRatio() if hasattr(self.pix_from, 'devicePixelRatio') and self.pix_from.devicePixelRatio() > 0 else 1.0
            log_w_from = self.pix_from.width() / dpr_from
            x_from = 0 if abs(log_w_from - w) < 2 else int(round((w - log_w_from) / 2.0))
            painter.drawPixmap(x_from, 0, self.pix_from)

        if self.pix_to and p > 0.35:
            alpha_to = max(0.0, min(1.0, (p - 0.35) / 0.65))
            painter.setOpacity(alpha_to)
            dpr_to = self.pix_to.devicePixelRatio() if hasattr(self.pix_to, 'devicePixelRatio') and self.pix_to.devicePixelRatio() > 0 else 1.0
            log_w_to = self.pix_to.width() / dpr_to
            x_to = 0 if abs(log_w_to - w) < 2 else int(round((w - log_w_to) / 2.0))
            painter.drawPixmap(x_to, 0, self.pix_to)

        painter.end()


class SourceActionsBox(QWidget):
    """
    Holds DaVinci Resolve action buttons (reconnect and optional stop-bridge).
    Smoothly animates its width and opacity when switching between File mode (0px width)
    and Resolve mode (target width), preventing any abrupt snapping or jumping of the
    adjacent source dropdown combo.
    """
    def __init__(self, btn_stop_bridge: QWidget, btn_ref_source: QWidget, parent=None):
        super().__init__(parent)
        self.btn_stop_bridge = btn_stop_bridge
        self.btn_ref_source = btn_ref_source
        self.setStyleSheet("background: transparent;")
        self.setFixedHeight(config.S(30))

        lay = QHBoxLayout(self)
        lay.setContentsMargins(config.S(4), 0, 0, 0)
        lay.setSpacing(config.S(4))
        if self.btn_stop_bridge:
            lay.addWidget(self.btn_stop_bridge)
        if self.btn_ref_source:
            lay.addWidget(self.btn_ref_source)

        # Do not hold a permanent QGraphicsOpacityEffect at rest (1.0); allocate only during animation.
        self._opacity_eff = None
        self._anim = None

    def calc_target_width(self, is_resolve: bool, is_bridge: bool) -> int:
        if not is_resolve:
            return 0
        w_ref = config.S(30)
        w_stop = max(self.btn_stop_bridge.sizeHint().width(), config.S(85)) if (is_bridge and self.btn_stop_bridge) else 0
        spacing = config.S(4) if (is_bridge and self.btn_stop_bridge) else 0
        left_margin = config.S(4)
        return left_margin + w_stop + spacing + w_ref

    def set_state(self, is_resolve: bool, is_bridge: bool, animated: bool = True, duration: int = 310):
        if not _is_valid_qobj(self):
            return
        if self._anim and _is_valid_qobj(self._anim) and self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()

        target_w = self.calc_target_width(is_resolve, is_bridge)

        if self.btn_stop_bridge:
            self.btn_stop_bridge.setVisible(is_resolve and is_bridge)
        if self.btn_ref_source:
            self.btn_ref_source.setVisible(is_resolve)

        parent = self.parentWidget()
        if not animated or not parent or not parent.isVisible():
            self.setFixedWidth(target_w)
            self.setGraphicsEffect(None)
            self._opacity_eff = None
            if parent is not None:
                self.setVisible(is_resolve)
            if parent and parent.layout():
                parent.layout().activate()
            return

        start_w = self.width() if self.isVisible() else 0
        cur_eff = self._opacity_eff if (self._opacity_eff is not None and _is_valid_qobj(self._opacity_eff)) else None
        start_op = cur_eff.opacity() if (self.isVisible() and cur_eff is not None) else (1.0 if self.isVisible() else 0.0)
        end_op = 1.0 if is_resolve else 0.0

        if start_w == target_w and start_op == end_op:
            if is_resolve and self.graphicsEffect() is not None:
                self.setGraphicsEffect(None)
                self._opacity_eff = None
            return

        eff = QGraphicsOpacityEffect(self)
        eff.setOpacity(start_op)
        self.setGraphicsEffect(eff)
        self._opacity_eff = eff
        self.show()

        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.InOutCubic)

        def _step(v: float):
            if not _is_valid_qobj(self):
                return
            cur_w = int(round(start_w + (target_w - start_w) * v))
            self.setFixedWidth(cur_w)
            if self._opacity_eff is not None and _is_valid_qobj(self._opacity_eff):
                self._opacity_eff.setOpacity(start_op + (end_op - start_op) * v)
            if self.parentWidget() and self.parentWidget().layout():
                self.parentWidget().layout().activate()

        def _done():
            if not _is_valid_qobj(self):
                return
            self.setFixedWidth(target_w)
            # INVARIANT (Point 11): Clear QGraphicsOpacityEffect when settled to avoid raster artifacts at rest.
            self.setGraphicsEffect(None)
            self._opacity_eff = None
            if not is_resolve:
                self.hide()
            if self.parentWidget() and self.parentWidget().layout():
                self.parentWidget().layout().activate()

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        self._anim = anim
        anim.start()


class SourceAreaWidget(QWidget):
    """
    Container for source inputs (File Drop Zone vs DaVinci Resolve controls).
    Both states maintain an identical 14px gap below the Source dropdown and
    an identical 118px widget height (total 132px).
    Transitions between File and DaVinci Resolve use the exact same fade effect
    as workspace switching (350ms InOutCubic fade out -> fade in on solid background).
    """
    def __init__(self, drop_zone: QWidget, davinci_box: QWidget, initial_mode: str = "file", parent=None):
        super().__init__(parent)
        self.drop_zone = drop_zone
        self.davinci_box = davinci_box
        self._current_mode = None
        self._is_animating = False
        self._anim = None

        self.H_GAP = config.S(14)
        self.H_BOX = config.S(118)
        self.TOTAL_H = self.H_GAP + self.H_BOX  # 132px

        self.drop_zone.setFixedHeight(self.H_BOX)

        # File container: spacer (14px) + drop_zone (118px)
        self.file_container = QWidget(self)
        self.file_container.setStyleSheet("background: transparent;")
        l_file = QVBoxLayout(self.file_container)
        l_file.setContentsMargins(0, 0, 0, 0)
        l_file.setSpacing(0)
        self.file_spacer = QWidget(self.file_container)
        self.file_spacer.setFixedHeight(self.H_GAP)
        self.file_spacer.setStyleSheet("background: transparent;")
        l_file.addWidget(self.file_spacer)
        l_file.addWidget(self.drop_zone)

        # Resolve container: spacer (14px) + davinci_box (118px)
        self.resolve_container = QWidget(self)
        self.resolve_container.setStyleSheet("background: transparent;")
        l_res = QVBoxLayout(self.resolve_container)
        l_res.setContentsMargins(0, 0, 0, 0)
        l_res.setSpacing(0)
        self.resolve_spacer = QWidget(self.resolve_container)
        self.resolve_spacer.setFixedHeight(self.H_GAP)
        self.resolve_spacer.setStyleSheet("background: transparent;")
        l_res.addWidget(self.resolve_spacer)
        l_res.addWidget(self.davinci_box)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.file_container)
        lay.addWidget(self.resolve_container)

        self.fade_canvas = _SourceFadeCanvas(self)

        self.setFixedHeight(self.TOTAL_H)
        self.set_mode(initial_mode, animated=False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.width()
        h = self.height()
        if hasattr(self, 'fade_canvas'):
            self.fade_canvas.setGeometry(0, 0, w, h)
        if hasattr(self, 'file_container'):
            self.file_container.setFixedWidth(w)
        if hasattr(self, 'resolve_container'):
            self.resolve_container.setFixedWidth(w)

    def set_mode(self, mode: str, animated: bool = False, duration: int = 310):
        if self._current_mode == mode and not self._is_animating:
            return

        if self._anim and self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()
            self.fade_canvas.finish()

        w = self.width()
        if w <= 0 and self.parentWidget():
            w = self.parentWidget().width()
        if w <= 0:
            w = config.S(380)

        if not animated or not self.isVisible() or self.width() <= 0:
            self._current_mode = mode
            if mode == "file":
                self.resolve_container.hide()
                self.file_container.show()
                self.file_container.raise_()
            else:
                self.file_container.hide()
                self.resolve_container.show()
                self.resolve_container.raise_()
            self.setFixedHeight(self.TOTAL_H)
            force_sync_geometry(self)
            return

        # Snapshot current visual state
        pix_from = self.grab()

        # Switch visibility to target mode and capture pix_to
        self._current_mode = mode
        if mode == "file":
            self.resolve_container.hide()
            self.file_container.show()
            self.file_container.raise_()
        else:
            self.file_container.hide()
            self.resolve_container.show()
            self.resolve_container.raise_()

        self.setFixedHeight(self.TOTAL_H)
        self.file_container.resize(w, self.TOTAL_H)
        self.resolve_container.resize(w, self.TOTAL_H)
        force_sync_geometry(self)
        pix_to = self.grab()

        self.fade_canvas.setGeometry(0, 0, w, self.TOTAL_H)
        self.fade_canvas.set_transition(pix_from, pix_to)

        self._is_animating = True
        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.InOutCubic)

        def _step(v: float):
            if not _is_valid_qobj(self):
                return
            self.fade_canvas.set_progress(v)

        def _done():
            if not _is_valid_qobj(self):
                return
            self.fade_canvas.finish()
            if mode == "file":
                self.resolve_container.hide()
                self.file_container.show()
                self.file_container.raise_()
            else:
                self.file_container.hide()
                self.resolve_container.show()
                self.resolve_container.raise_()
            force_sync_geometry(self)
            self._is_animating = False

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        self._anim = anim
        anim.start()


class SilenceOptionsAreaWidget(QWidget):
    """
    Container for Silence Detection source-specific options:
    - In Resolve mode: cut silence and mark clips toggles (resolve_group)
    - In File mode: info row explaining why options are hidden (hidden_info)
    Fades between them with a dedicated _SourceFadeCanvas when switching mode.
    Maintains full width at all times so that child widgets and switches
    do not contract into the center during transitions.
    """
    def __init__(self, resolve_group: QWidget, hidden_info: QWidget, initial_mode: str = "file", parent=None):
        super().__init__(parent)
        self.resolve_group = resolve_group
        self.hidden_info = hidden_info
        self._current_mode = None
        self._is_animating = False
        self._anim = None

        self.setStyleSheet("background: transparent;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.resolve_group)
        lay.addWidget(self.hidden_info)

        self.fade_canvas = _SourceFadeCanvas(self)
        self.set_mode(initial_mode, animated=False)

    def _calc_target_height(self, mode: str) -> int:
        if mode == "file":
            return config.S(24)
        return self.resolve_group.sizeHint().height() if hasattr(self, 'resolve_group') else config.S(58)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'fade_canvas'):
            self.fade_canvas.setGeometry(0, 0, self.width(), self.height())

    def set_mode(self, mode: str, animated: bool = True, duration: int = 310):
        if self._current_mode == mode and not self._is_animating:
            return

        if self._anim and self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()
            self.fade_canvas.finish()

        target_h = self._calc_target_height(mode)

        if not animated or not self.isVisible() or self.width() <= 0:
            self._current_mode = mode
            if mode == "file":
                self.resolve_group.hide()
                self.hidden_info.show()
            else:
                self.hidden_info.hide()
                self.resolve_group.show()
            self.setFixedHeight(target_h)
            force_sync_geometry(self)
            return

        h_from = self.height() if self.height() > 0 else self._calc_target_height(self._current_mode)
        pix_from = self.grab()

        self._current_mode = mode
        if mode == "file":
            self.resolve_group.hide()
            self.hidden_info.show()
        else:
            self.hidden_info.hide()
            self.resolve_group.show()

        self.setFixedHeight(target_h)
        force_sync_geometry(self)
        pix_to = self.grab()
        h_to = target_h

        # Start animation from initial height so widgets below do not jump
        self.setFixedHeight(h_from)
        if self.parentWidget() and self.parentWidget().layout():
            self.parentWidget().layout().activate()

        max_h = max(h_from, h_to)
        w = self.width()
        self.fade_canvas.setGeometry(0, 0, w, max_h)
        self.fade_canvas.set_transition(pix_from, pix_to)

        self._is_animating = True
        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.InOutCubic)

        def _step(v: float):
            if not _is_valid_qobj(self):
                return
            cur_h = int(round(h_from + (h_to - h_from) * v))
            self.setFixedHeight(cur_h)
            self.fade_canvas.setGeometry(0, 0, self.width(), max(cur_h, max_h))
            self.fade_canvas.set_progress(v)
            if self.parentWidget() and self.parentWidget().layout():
                self.parentWidget().layout().activate()

        def _done():
            if not _is_valid_qobj(self):
                return
            self.fade_canvas.finish()
            if mode == "file":
                self.resolve_group.hide()
                self.hidden_info.show()
            else:
                self.hidden_info.hide()
                self.resolve_group.show()
            self.setFixedHeight(h_to)
            if self.parentWidget() and self.parentWidget().layout():
                self.parentWidget().layout().activate()
            self._is_animating = False

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        self._anim = anim
        anim.start()


def update_source_combo_style(combo, mode: str = "file"):
    """Styles the source dropdown: standard rounded corners on all 4 sides."""
    r = config.S(4)
    h = config.S(30) - 2
    pad_x = config.S(8)
    combo.setStyleSheet(f"""
        QPushButton {{
            background-color: #1e1e1e;
            color: #d4d4d4;
            text-align: left;
            padding: 0px {pad_x}px;
            border: 1px solid #3a3a3a;
            border-radius: {r}px;
            min-height: {h}px;
            max-height: {h}px;
            height: {h}px;
            font-family: "{config.UI_FONT_NAME}", sans-serif;
            font-size: {config.FS_PX(9.5)}px;
        }}
        QPushButton:hover {{ border-color: {config.BTN_BG}; }}
    """)



class WelcomePageView(QWidget):
    """
    Welcome / Configuration screen (Page 0 of the main stack).
    Manages smooth Y-axis vertical centering of both workspaces,
    zero-jitter horizontal positioning during scenario expansion,
    and glitch-free sequential fade transitions.
    """
    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.setObjectName("page_welcome")
        self.setStyleSheet(f"QWidget#page_welcome {{ background-color: {config.BG_COLOR}; }}")
        self.setCursor(Qt.ArrowCursor)
        self._current_idx = 0
        self._view_stage = "hub"
        self._is_animating = False
        self._y_anim = None

        self.H_HEADER = config.S(110)
        # INVARIANT (Point 11): Allocate enough height so Fast Silence Resolve mode never clips Run Detection.
        self.H_MAX_CONTENT = config.S(548)

        from PySide6.QtWidgets import QScrollArea
        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidgetResizable(False)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._sb_w = max(6, config.S(8))
        self._sb_rad = max(3, self._sb_w // 2)

        self._scroll_canvas = QWidget()
        self._scroll.setWidget(self._scroll_canvas)

        # ── 0. Minimalist Welcome Hub (Stage 1 default landing view) ──────────
        self.welcome_hub = WelcomeHubWidget(
            win,
            self._scroll_canvas,
            branding_widget=WelcomeBrandingWidget(),
        )

        self.welcome_root = QWidget(self._scroll_canvas)
        self.welcome_root.setObjectName("welcome_root")
        self.welcome_root.setCursor(Qt.ArrowCursor)
        self.welcome_root.setStyleSheet("QWidget#welcome_root { background: transparent; }")

        self.root_layout = QVBoxLayout(self.welcome_root)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.root_layout.setSpacing(0)
        self.root_layout.setAlignment(Qt.AlignTop)

        # ── 1. Branding Logo (BadWords) ───────────────────────────────────────
        win.welcome_title = WelcomeBrandingWidget(self.welcome_root)
        h_title = QHBoxLayout()
        h_title.setContentsMargins(0, 0, 0, 0)
        h_title.setSpacing(0)
        h_title.addStretch()
        h_title.addWidget(win.welcome_title)
        h_title.addStretch()
        self.root_layout.addLayout(h_title)
        self.root_layout.addSpacing(config.S(24))

        # ── 2. Mode Switcher (Transcript | Silence Detection) ─────────────────
        win.welcome_mode_switch = AnimatedUnderlineGlowModeSwitch(
            win.txt("titlebar_transcript"),
            win.txt("msg_standalone_silence"),
            self.welcome_root
        )
        win.welcome_mode_switch.setFixedWidth(config.S(325))
        h_mode = QHBoxLayout()
        h_mode.setContentsMargins(0, 0, 0, 0)
        h_mode.setSpacing(0)
        h_mode.addStretch()
        h_mode.addWidget(win.welcome_mode_switch)
        h_mode.addStretch()
        self.root_layout.addLayout(h_mode)
        self.root_layout.addSpacing(config.S(20))

        # ── 3. Workspace Stack Area ───────────────────────────────────────────
        self.workspace_container = QWidget(self.welcome_root)
        self.workspace_container.setFixedHeight(self.H_MAX_CONTENT)
        self.workspace_container.setCursor(Qt.ArrowCursor)
        self.workspace_container.setStyleSheet("background: transparent;")

        ws_layout = QVBoxLayout(self.workspace_container)
        ws_layout.setContentsMargins(0, 0, 0, 0)
        ws_layout.setSpacing(0)

        win.welcome_stack = QStackedWidget(self.workspace_container)
        win.welcome_stack.setStyleSheet("background: transparent;")
        win.welcome_stack.setFixedHeight(self.H_MAX_CONTENT)
        ws_layout.addWidget(win.welcome_stack)

        self.fade_canvas = _WorkspaceFadeCanvas(self.workspace_container)
        self.fade_canvas.setGeometry(0, 0, self.width(), self.H_MAX_CONTENT)

        self.root_layout.addWidget(self.workspace_container)

        # ── 4. Floating Back Button (Config stage only, top-left) ─────────────
        self.btn_welcome_back = QPushButton(
            self._txt_safe("btn_back_to_projects", "Back"),
            self,
        )
        self.btn_welcome_back.setObjectName("btn_welcome_back")
        self.btn_welcome_back.setIcon(_svg_icon(_SVG_ARROW_LEFT, size=config.S(13), color="#c8c8c8"))
        self.btn_welcome_back.setIconSize(QSize(config.S(13), config.S(13)))
        self.btn_welcome_back.setCursor(Qt.PointingHandCursor)
        self.btn_welcome_back.setFocusPolicy(Qt.NoFocus)
        self.btn_welcome_back.setFixedHeight(config.S(30))
        self.btn_welcome_back.setStyleSheet(
            f"QPushButton#btn_welcome_back {{"
            f"  background-color: #1b1b1b; color: #d0d0d0;"
            f"  border: 1px solid #303030; border-radius: {config.S(6)}px;"
            f"  padding: 0px {config.S(12)}px 0px {config.S(10)}px;"
            f"  font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(8.9)}px; font-weight: bold;"
            f"}}"
            f"QPushButton#btn_welcome_back:hover {{"
            f"  background-color: #242b26; border-color: #2f6b47; color: #ffffff;"
            f"}}"
            f"QPushButton#btn_welcome_back:pressed {{ background-color: #1e2420; }}"
        )
        self.btn_welcome_back.clicked.connect(lambda: self.show_hub(animated=False))
        self.btn_welcome_back.hide()

        # ── 5. Floating Settings Button in bottom-left corner ─────────────────
        from gui.widgets.buttons import SidebarButton
        self.btn_welcome_settings = SidebarButton(
            "",
            win.txt("tool_settings"),
            "settings",
            tooltip_widget=getattr(win, "shared_tooltip", None),
            is_draggable=False,
            parent=self
        )
        self.btn_welcome_settings.setFixedSize(config.S(40), config.S(40))
        self.btn_welcome_settings.setCursor(Qt.PointingHandCursor)
        self.btn_welcome_settings.clicked.connect(lambda: win._on_settings())
        self.btn_welcome_settings.show()

        # ── 5. Subtle Local Usage Stats Pill (bottom-center, hidden at 0 sessions) ─
        self._has_usage_stats = False
        self._full_stats_pill_text = ""
        self.btn_welcome_stats = QPushButton("", self)
        self.btn_welcome_stats.setObjectName("btn_welcome_stats")
        self.btn_welcome_stats.setFlat(True)
        self.btn_welcome_stats.setCursor(Qt.PointingHandCursor)
        self.btn_welcome_stats.setFocusPolicy(Qt.NoFocus)
        self.btn_welcome_stats.setFixedHeight(config.S(26))
        self.btn_welcome_stats.setStyleSheet(
            f"QPushButton#btn_welcome_stats {{"
            f"  background: transparent; border: none; color: #6e6e6e;"
            f"  font-family: '{config.UI_FONT_NAME}';"
            f"  font-size: {config.FS_PX(8.5)}px;"
            f"  padding: 0px {config.S(8)}px;"
            f"}}"
            f"QPushButton#btn_welcome_stats:hover {{ color: #b0b0b0; }}"
            f"QPushButton#btn_welcome_stats:pressed {{ color: #d0d0d0; }}"
        )
        self.btn_welcome_stats.clicked.connect(self._on_stats_pill_clicked)
        self.btn_welcome_stats._bw_tooltip_managed = True
        self.btn_welcome_stats.installEventFilter(self)
        self._stats_tt_timer = QTimer(self)
        self._stats_tt_timer.setSingleShot(True)
        self._stats_tt_timer.timeout.connect(self._show_stats_tooltip)
        self.btn_welcome_stats.hide()
        self.refresh_usage_badge()

        win.welcome_mode_switch.on_change = self.switch_workspace_animated

        orig_set_current_index = win.welcome_stack.setCurrentIndex
        def _on_stack_set_index(idx: int):
            orig_set_current_index(idx)
            if self._current_idx != idx and not self._is_animating:
                self.switch_workspace_instant(idx)
        win.welcome_stack.setCurrentIndex = _on_stack_set_index
        self._apply_stage_backdrop()

    def _apply_stage_backdrop(self):
        bg = HUB_BG if self._view_stage == "hub" else config.BG_COLOR
        self.setStyleSheet(f"QWidget#page_welcome {{ background-color: {bg}; }}")
        if hasattr(self, '_scroll') and _is_valid_qobj(self._scroll):
            self._scroll.setStyleSheet(
                f"QScrollArea {{ background-color: {bg}; border: none; }}"
                f"QScrollBar:vertical {{ background: transparent; width: {self._sb_w}px; margin: 4px 2px; border: none; }}"
                f"QScrollBar::handle:vertical {{ background: #4a4a4a; border-radius: {self._sb_rad}px; min-height: {config.S(32)}px; }}"
                f"QScrollBar::handle:vertical:hover {{ background: #686868; }}"
                f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
                f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}"
            )
        if hasattr(self, '_scroll_canvas') and _is_valid_qobj(self._scroll_canvas):
            self._scroll_canvas.setStyleSheet(f"background-color: {bg};")

    def _sync_hub_layout(self):
        if not hasattr(self, 'welcome_hub') or not _is_valid_qobj(self.welcome_hub):
            return
        w = max(1, self.width())
        h = max(1, self.height())
        max_hub_w = config.S(940 + 48)
        hub_w = min(w, max_hub_w)
        if w > config.S(560):
            hub_w = max(config.S(520), hub_w)
        self.welcome_hub.setFixedWidth(hub_w)
        if self.welcome_hub.layout() is not None:
            self.welcome_hub.layout().invalidate()
            self.welcome_hub.layout().activate()
        hub_h = (
            self.welcome_hub.compute_hub_height()
            if hasattr(self.welcome_hub, 'compute_hub_height')
            else max(self.welcome_hub.sizeHint().height(), config.S(460))
        )
        self.welcome_hub.setFixedHeight(hub_h)
        force_sync_geometry(self.welcome_hub)
        if hasattr(self.welcome_hub, 'refresh_elisions'):
            self.welcome_hub.refresh_elisions()
        bottom_clear = config.S(78)
        top_y = max(config.S(28), (h - bottom_clear - hub_h) // 2)
        hub_x = max(0, (w - hub_w) // 2)
        self.welcome_hub.move(hub_x, top_y)
        if self._view_stage == "hub" and hasattr(self, '_scroll_canvas') and _is_valid_qobj(self._scroll_canvas):
            canvas_h = max(h, top_y + hub_h + bottom_clear)
            self._scroll_canvas.setFixedSize(w, canvas_h)

    def _apply_stage_visibility(self):
        is_hub = (self._view_stage == "hub")
        self._apply_stage_backdrop()
        if hasattr(self, 'welcome_hub') and _is_valid_qobj(self.welcome_hub):
            self.welcome_hub.setVisible(is_hub)
        if hasattr(self, 'welcome_root') and _is_valid_qobj(self.welcome_root):
            self.welcome_root.setVisible(not is_hub)
        if hasattr(self, 'btn_welcome_back') and _is_valid_qobj(self.btn_welcome_back):
            self.btn_welcome_back.setVisible(not is_hub)
            if not is_hub:
                self.btn_welcome_back.move(config.S(20), config.S(16))
                self.btn_welcome_back.raise_()
        if is_hub:
            self._sync_hub_layout()
        else:
            self.sync_layout_and_scroll(self._current_idx, move_root=not self._is_animating)
        self._layout_footer_widgets()

    def refresh_hub_resolve_status(self):
        if hasattr(self, 'welcome_hub') and _is_valid_qobj(self.welcome_hub):
            self.welcome_hub.refresh_resolve_status()

    def refresh_hub(self):
        if not hasattr(self, 'welcome_hub') or not _is_valid_qobj(self.welcome_hub):
            return
        lib = getattr(self.win, "project_library", None)
        projects = []
        most_recent = None
        if lib is not None:
            try:
                projects = lib.list_projects(pinned_first=True) or []
            except Exception:
                projects = []
            if hasattr(lib, "get_most_recent_project"):
                try:
                    most_recent = lib.get_most_recent_project()
                except Exception:
                    most_recent = None
        self.welcome_hub.refresh(projects=projects, most_recent=most_recent)
        self.welcome_hub.refresh_resolve_status()
        if self._view_stage == "hub":
            self._sync_hub_layout()

    def show_hub(self, animated: bool = False):
        self._view_stage = "hub"
        self.refresh_hub()
        self._apply_stage_visibility()
        if hasattr(self, '_scroll') and _is_valid_qobj(self._scroll):
            self._scroll.verticalScrollBar().setValue(0)

    def show_config(self, source_mode: str = None, workspace_idx: int = None, animated: bool = False):
        self._view_stage = "config"
        if source_mode in ("resolve", "file"):
            self._apply_source_mode(source_mode, animated=False)
        if workspace_idx is not None:
            self.switch_workspace_instant(int(workspace_idx))
        self._apply_stage_visibility()
        if hasattr(self, '_scroll') and _is_valid_qobj(self._scroll):
            self._scroll.verticalScrollBar().setValue(0)
        if source_mode == "resolve":
            rh = getattr(getattr(self.win, "engine", None), "resolve_handler", None)
            if rh is not None:
                try:
                    is_conn = bool(rh.is_connected())
                except Exception:
                    is_conn = False
                c_tl = getattr(self.win, "combo_tl_0", None)
                opts = list(getattr(c_tl, "options_list", []) or []) if c_tl is not None else []
                no_tl = self.win.txt("msg_no_timelines_detected") if hasattr(self.win, "txt") else ""
                if is_conn and (not opts or opts == [no_tl]) and hasattr(self.win, "_populate_timeline_track_combos"):
                    try:
                        self.win._populate_timeline_track_combos(should_refresh=False)
                    except TypeError:
                        self.win._populate_timeline_track_combos()

    def _sync_content_height(self, min_ws_h: int = 0):
        """Ensure H_MAX_CONTENT fits the tallest stacked workspace page across all DPI scales."""
        needed = max(config.S(548), int(min_ws_h))
        stack = getattr(self.win, 'welcome_stack', None)
        if stack is not None and _is_valid_qobj(stack):
            for i in range(stack.count()):
                w_page = stack.widget(i)
                if w_page is not None and w_page.layout() is not None:
                    w_page.layout().activate()
                    sh_h = w_page.layout().sizeHint().height()
                    if sh_h > 0:
                        needed = max(needed, sh_h + config.S(16))
        self.H_MAX_CONTENT = needed
        if hasattr(self, 'workspace_container') and _is_valid_qobj(self.workspace_container):
            self.workspace_container.setFixedHeight(self.H_MAX_CONTENT)
        if stack is not None and _is_valid_qobj(stack):
            stack.setFixedHeight(self.H_MAX_CONTENT)
        if hasattr(self, 'fade_canvas') and _is_valid_qobj(self.fade_canvas):
            self.fade_canvas.setGeometry(0, 0, self.width(), self.H_MAX_CONTENT)

    def _compute_vis_height(self, idx: int, source_type: str = None, ws_height_override: int = None) -> int:
        vis_h = self.get_visual_height(idx, source_type)
        if ws_height_override is not None:
            if ws_height_override > 0:
                vis_h = max(vis_h, self.H_HEADER + int(ws_height_override))
            return vis_h
        active_w = None
        if hasattr(self.win, 'welcome_stack') and self.win.welcome_stack:
            active_w = self.win.welcome_stack.widget(idx)
        if active_w is not None and active_w.layout():
            ws_needed_h = active_w.layout().sizeHint().height()
            if ws_needed_h > 0:
                vis_h = max(vis_h, self.H_HEADER + ws_needed_h)
        return vis_h

    def sync_layout_and_scroll(self, idx: int = None, extra_content_h: int = 0, *, move_root: bool = True):
        """Synchronizes H_MAX_CONTENT, welcome_root height, and _scroll_canvas height with breathing room."""
        target_idx = self._current_idx if idx is None else int(idx)
        w = max(1, self.width())
        h = max(1, self.height())
        min_ws_h = 0
        if extra_content_h > 0:
            stack = getattr(self.win, 'welcome_stack', None)
            active_w = stack.widget(target_idx) if (stack is not None and _is_valid_qobj(stack)) else None
            base_sh = active_w.layout().sizeHint().height() if (active_w is not None and active_w.layout() is not None) else 0
            min_ws_h = base_sh + int(extra_content_h) + config.S(16)
        self._sync_content_height(min_ws_h=min_ws_h)
        root_h = self.H_HEADER + self.H_MAX_CONTENT
        ws_override = None
        if extra_content_h > 0:
            ws_override = max(0, min_ws_h - config.S(16))
        vis_h = self._compute_vis_height(target_idx, ws_height_override=ws_override)
        cur_y = self._target_y(target_idx, ws_height_override=ws_override)
        canvas_h = max(h, cur_y + vis_h + config.S(64))
        if hasattr(self, '_scroll_canvas') and _is_valid_qobj(self._scroll_canvas):
            self._scroll_canvas.setFixedSize(w, canvas_h)
        if _is_valid_qobj(self.welcome_root):
            self.welcome_root.setFixedWidth(w)
            self.welcome_root.setFixedHeight(root_h)
        stack = getattr(self.win, 'welcome_stack', None)
        if stack is not None and _is_valid_qobj(stack):
            stack.setFixedSize(w, self.H_MAX_CONTENT)
            for i in range(stack.count()):
                widget = stack.widget(i)
                if widget is not None:
                    widget.resize(w, self.H_MAX_CONTENT)
                    if widget.layout() is not None:
                        widget.layout().activate()
        if move_root and not self._is_animating and _is_valid_qobj(self.welcome_root):
            self.welcome_root.move(0, cur_y)
        self.root_layout.activate()
        if self._view_stage == "hub":
            self._sync_hub_layout()
        return cur_y

    def preload(self, target_w: int = 0, target_h: int = 0):
        if target_w <= 0 or target_h <= 0:
            from PySide6.QtGui import QGuiApplication
            screen = QGuiApplication.primaryScreen()
            if screen:
                avail = screen.availableGeometry()
                sb_w = getattr(config, 'SIDEBAR_WIDTH', config.S(50))
                target_w = max(config.S(600), avail.width() - 2 * sb_w)
                target_h = max(config.S(400), avail.height() - config.S(36))
            else:
                target_w = config.S(1280)
                target_h = config.S(800)
        self._sync_content_height()
        self.resize(target_w, target_h)
        self.resizeEvent(None)
        self.ensurePolished()
        self.welcome_root.ensurePolished()
        for child in self.welcome_root.findChildren(QWidget):
            child.ensurePolished()
        if hasattr(self.win, 'welcome_stack') and self.win.welcome_stack:
            for i in range(self.win.welcome_stack.count()):
                w = self.win.welcome_stack.widget(i)
                if w:
                    w.ensurePolished()
                    if w.layout():
                        w.layout().activate()
        self._sync_content_height()
        if hasattr(self.win, '_sync_script_edit_height'):
            self.win._sync_script_edit_height(animated=False)

    def get_visual_height(self, idx: int, source_type: str = None) -> int:
        is_standalone = getattr(self.win, 'is_standalone', True)
        if source_type is None:
            source_type = getattr(self.win, 'current_source_type', 'file')

        if not is_standalone:
            content_h = config.S(274) if idx == 0 else config.S(468)
        else:
            if idx == 0:
                content_h = config.S(358)
            else:
                content_h = config.S(430) if source_type == 'file' else config.S(520)

        return self.H_HEADER + content_h

    def _target_y(self, idx: int, source_type: str = None, ws_height_override: int = None) -> int:
        vis_h = self._compute_vis_height(idx, source_type=source_type, ws_height_override=ws_height_override)
        avail_h = self.height()
        if avail_h <= 0:
            avail_h = config.S(800)
        return max(config.S(12), (avail_h - vis_h) // 2)

    def animate_y_step(self):
        if not self._is_animating:
            cur_y = self._target_y(self._current_idx)
            self.welcome_root.move(0, cur_y)

    def animate_y_to_content(self, duration: int = 260):
        if self._y_anim and self._y_anim.state() == QVariantAnimation.Running:
            self._y_anim.stop()
        start_y = self.welcome_root.y()
        end_y = self._target_y(self._current_idx)
        if start_y == end_y or duration <= 0:
            self.welcome_root.move(0, end_y)
            return

        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(start_y)
        anim.setEndValue(end_y)
        anim.setEasingCurve(QEasingCurve.InOutCubic)

        def _on_anim_step(y):
            if _is_valid_qobj(self) and _is_valid_qobj(self.welcome_root):
                self.welcome_root.move(0, int(y))

        anim.valueChanged.connect(_on_anim_step)
        self._y_anim = anim
        anim.start()

    def resizeEvent(self, event):
        if event is not None:
            super().resizeEvent(event)
        w = self.width()
        h = max(1, self.height())
        if w <= 0:
            return
        if hasattr(self, '_scroll') and self._scroll:
            self._scroll.setGeometry(0, 0, w, h)
        self.workspace_container.setFixedWidth(w)
        self.sync_layout_and_scroll(self._current_idx, move_root=not self._is_animating)
        self.fade_canvas.setGeometry(0, 0, w, self.H_MAX_CONTENT)
        if hasattr(self, 'btn_welcome_back') and _is_valid_qobj(self.btn_welcome_back) and self.btn_welcome_back.isVisible():
            self.btn_welcome_back.move(config.S(20), config.S(16))
            self.btn_welcome_back.raise_()
        self._layout_footer_widgets()

    def showEvent(self, event):
        super().showEvent(event)
        self._layout_footer_widgets()

    def _txt_safe(self, key: str, default: str = "", **kwargs) -> str:
        win = self.win
        if win is not None and hasattr(win, "txt"):
            try:
                val = win.txt(key)
                if isinstance(val, str) and val and val != key:
                    return val.format(**kwargs) if kwargs else val
            except Exception:
                pass
        from gui.utils import _txt
        lang = getattr(win, "lang", "en") if win is not None else "en"
        return _txt(lang, key, default=default, **kwargs)

    def _on_stats_pill_clicked(self):
        win = self.win
        if win is None or not hasattr(win, "_on_settings"):
            return
        try:
            win._on_settings("about")
        except TypeError:
            win._on_settings()
            dlg = getattr(win, "_settings_dialog", None)
            if dlg is not None and hasattr(dlg, "open_section"):
                dlg.open_section("about")

    def _show_stats_tooltip(self):
        btn = getattr(self, "btn_welcome_stats", None)
        tip = getattr(self.win, "shared_tooltip", None)
        if btn is None or tip is None or not btn.isVisible():
            return
        tt_text = self._txt_safe(
            "tt_welcome_usage_pill",
            "Local all-time stats (stored on this computer only, no limits). Click to view details.",
        )
        try:
            tip.show_at(btn, tt_text)
        except Exception:
            pass

    def eventFilter(self, obj, event):
        if obj is getattr(self, "btn_welcome_stats", None):
            from gui.widgets.tooltip import TOOLTIP_DELAY_MS
            etype = event.type()
            tip = getattr(self.win, "shared_tooltip", None)
            if etype == QEvent.Enter and tip is not None and self.btn_welcome_stats.isVisible():
                if tip.isVisible():
                    self._stats_tt_timer.stop()
                    self._show_stats_tooltip()
                else:
                    self._stats_tt_timer.start(TOOLTIP_DELAY_MS)
            elif etype in (QEvent.Leave, QEvent.Hide, QEvent.MouseButtonPress, QEvent.Wheel):
                if hasattr(self, "_stats_tt_timer"):
                    self._stats_tt_timer.stop()
                if tip is not None:
                    try:
                        tip.hide()
                    except Exception:
                        pass
        return super().eventFilter(obj, event)

    def refresh_usage_badge(self):
        """Updates the discreet Welcome footer usage pill from local user.json stats."""
        btn = getattr(self, "btn_welcome_stats", None)
        if btn is None or not _is_valid_qobj(btn):
            return
        try:
            from engine.usage_stats import (
                format_audio_duration,
                format_compact_count,
                format_count,
                get_usage_stats,
            )
            os_doc = getattr(getattr(self.win, "engine", None), "os_doc", None)
            stats = get_usage_stats(os_doc)
        except Exception:
            self._has_usage_stats = False
            self._full_stats_pill_text = ""
            btn.hide()
            return

        self._has_usage_stats = bool(stats["sessions"] > 0)
        if not self._has_usage_stats:
            self._full_stats_pill_text = ""
            btn.hide()
            return

        audio_s = format_audio_duration(stats["audio_seconds"])
        sessions_s = format_count(stats["sessions"])
        if stats["est_tokens"] > 0:
            tokens_s = format_compact_count(stats["est_tokens"])
            text = self._txt_safe(
                "welcome_usage_pill",
                "{audio}  -  {sessions} sessions  -  ~{tokens} est. tokens",
                audio=audio_s,
                sessions=sessions_s,
                tokens=tokens_s,
            )
        else:
            text = self._txt_safe(
                "welcome_usage_pill_no_tokens",
                "{audio}  -  {sessions} sessions",
                audio=audio_s,
                sessions=sessions_s,
            )
        self._full_stats_pill_text = text
        btn.setText(text)
        self._layout_footer_widgets()

    def _layout_footer_widgets(self):
        margin = config.S(16)
        btn_s = config.S(40)
        settings_y = self.height() - btn_s - margin
        if hasattr(self, 'btn_welcome_settings') and self.btn_welcome_settings:
            btn_s = self.btn_welcome_settings.width()
            settings_y = self.height() - btn_s - margin
            self.btn_welcome_settings.move(margin, settings_y)
            self.btn_welcome_settings.raise_()

        btn_stats = getattr(self, 'btn_welcome_stats', None)
        if btn_stats is None or not _is_valid_qobj(btn_stats):
            return
        if not getattr(self, '_has_usage_stats', False):
            btn_stats.hide()
            return
        full_text = getattr(self, '_full_stats_pill_text', '') or btn_stats.text()
        left_bound = margin + btn_s + config.S(16)
        right_bound = max(left_bound, self.width() - margin)
        max_w = max(0, right_bound - left_bound)
        can_show = max_w >= config.S(60)
        btn_stats.setVisible(can_show)
        if not can_show:
            return
        fm = QFontMetrics(btn_stats.font())
        pad_h = config.S(18)
        elided = fm.elidedText(full_text, Qt.ElideRight, max(0, max_w - pad_h))
        btn_stats.setText(elided)
        pill_w = min(max_w, fm.horizontalAdvance(elided) + pad_h)
        pill_h = btn_stats.height()
        centered_x = (self.width() - pill_w) // 2
        pill_x = max(left_bound, min(centered_x, right_bound - pill_w))
        pill_y = settings_y + (btn_s - pill_h) // 2
        btn_stats.setGeometry(pill_x, pill_y, pill_w, pill_h)
        btn_stats.raise_()

    def switch_workspace_animated(self, target_idx: int):
        if self._current_idx == target_idx and not self._is_animating:
            return

        if self._y_anim and self._y_anim.state() == QVariantAnimation.Running:
            self._y_anim.stop()
            self.fade_canvas.finish()

        duration = 400
        self.win.welcome_mode_switch.animate_indicator(target_idx, duration=duration)

        current_w = self.win.welcome_stack.widget(self._current_idx)
        target_w = self.win.welcome_stack.widget(target_idx)

        if current_w is None or target_w is None:
            self.switch_workspace_instant(target_idx)
            return

        w = self.width()
        self.welcome_root.setFixedWidth(w)
        self.workspace_container.setFixedWidth(w)
        self.win.welcome_stack.setFixedSize(w, self.H_MAX_CONTENT)
        self.fade_canvas.setGeometry(0, 0, w, self.H_MAX_CONTENT)

        pix_from = current_w.grab()

        # Preload target workspace before snapshotting
        if target_idx == 0 and hasattr(self.win, '_sync_script_edit_height'):
            self.win._sync_script_edit_height(animated=False)

        target_w.resize(w, self.H_MAX_CONTENT)
        force_sync_geometry(target_w)
        pix_to = target_w.grab()

        self.fade_canvas.set_transition(pix_from, pix_to)
        current_w.hide()

        start_y = self.welcome_root.y()
        end_y = self._target_y(target_idx)

        self._is_animating = True
        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.InOutCubic)

        def _step(v: float):
            if not _is_valid_qobj(self):
                return
            cur_y = int(start_y + (end_y - start_y) * v)
            self.welcome_root.move(0, cur_y)
            self.fade_canvas.set_progress(v)

        def _done():
            if not _is_valid_qobj(self):
                return
            self.welcome_root.move(0, end_y)
            self._current_idx = target_idx
            self.win.welcome_stack.setCurrentIndex(target_idx)
            cur_w = self.width()
            self.win.welcome_stack.setFixedSize(cur_w, self.H_MAX_CONTENT)
            target_w.resize(cur_w, self.H_MAX_CONTENT)
            target_w.show()
            target_w.raise_()
            if target_idx == 0 and hasattr(self.win, '_sync_script_edit_height'):
                self.win._sync_script_edit_height(animated=False)
            force_sync_geometry(target_w)
            self.fade_canvas.finish()
            self._is_animating = False

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        self._y_anim = anim
        anim.start()

    def switch_workspace_instant(self, target_idx: int):
        if self._y_anim and self._y_anim.state() == QVariantAnimation.Running:
            self._y_anim.stop()
        self.fade_canvas.finish()
        self._current_idx = target_idx
        self.win.welcome_stack.setCurrentIndex(target_idx)
        w = self.width()
        self.welcome_root.setFixedWidth(w)
        self.workspace_container.setFixedWidth(w)
        if hasattr(self.win, 'welcome_stack') and self.win.welcome_stack:
            self.win.welcome_stack.setFixedSize(w, self.H_MAX_CONTENT)
            target_w = self.win.welcome_stack.widget(target_idx)
            if target_w:
                target_w.resize(w, self.H_MAX_CONTENT)
                force_sync_geometry(target_w)
                target_w.show()
                target_w.raise_()
        if target_idx == 0 and hasattr(self.win, '_sync_script_edit_height'):
            self.win._sync_script_edit_height(animated=False)
        self.win.welcome_mode_switch.set_index(target_idx, trigger_callback=False)
        self.win.welcome_mode_switch.animate_indicator(target_idx, duration=0)
        y = self._target_y(target_idx)
        self.welcome_root.move(0, y)
        self._is_animating = False

    def _apply_source_mode(self, mode: str, animated: bool = False, duration: int = 310):
        win = self.win
        win.current_source_type = mode

        opt_file = win.txt("src_local_file") if hasattr(win, 'txt') else "Local file"
        opt_dr = win.txt("src_davinci_resolve") if hasattr(win, 'txt') else "DaVinci Resolve"

        for combo in (getattr(win, 'combo_source_0', None), getattr(win, 'combo_source_1', None)):
            if combo:
                combo.blockSignals(True)
                combo.setText(opt_file if mode == "file" else opt_dr)
                update_source_combo_style(combo, mode)
                combo.blockSignals(False)

        for hdr in (getattr(win, 'header_source_0', None), getattr(win, 'header_source_1', None)):
            if hdr:
                hdr.set_source_mode(mode, animated=animated, duration=duration)

        rh = getattr(win.engine, 'resolve_handler', None) if hasattr(win, 'engine') else None
        is_bridge = rh.is_bridge_connected() if rh else False

        for box in (getattr(win, 'source_actions_0', None), getattr(win, 'source_actions_1', None)):
            if box:
                box.set_state(mode == "resolve", is_bridge, animated=animated, duration=duration)

        for sa in (getattr(win, 'source_area_0', None), getattr(win, 'source_area_1', None)):
            if sa:
                sa.set_mode(mode, animated=animated, duration=duration)

        if hasattr(win, 'silence_options_area') and win.silence_options_area:
            win.silence_options_area.set_mode(mode, animated=animated, duration=duration)
        else:
            if hasattr(win, 'w_fs_resolve_group') and win.w_fs_resolve_group:
                win.w_fs_resolve_group.setVisible(mode == "resolve")
            if hasattr(win, 'w_fs_hidden_info') and win.w_fs_hidden_info:
                win.w_fs_hidden_info.setVisible(mode == "file")

        if hasattr(win, 'welcome_stack') and win.welcome_stack:
            for i in range(win.welcome_stack.count()):
                w_item = win.welcome_stack.widget(i)
                if w_item:
                    force_sync_geometry(w_item)
        self._sync_content_height()
        if hasattr(win, 'settings_layout') and win.settings_layout:
            win.settings_layout.activate()
        if hasattr(win, 'slider_widget') and win.slider_widget:
            win.slider_widget.adjustSize()
        if hasattr(win, '_sync_script_edit_height'):
            win._sync_script_edit_height(animated=False)
        if hasattr(win, 'btn_assemble'):
            win.btn_assemble.set_export_mode(mode == "file")
        if hasattr(win, '_update_assembly_file_mode'):
            win._update_assembly_file_mode(mode == "file")
        # Collapse TrackOptionsDrawer cleanly when switching to File Mode.
        if mode == "file":
            drawer = getattr(win, 'w_track_options', None)
            if drawer is not None and _is_valid_qobj(drawer) and getattr(drawer, 'is_expanded', False):
                if hasattr(drawer, 'collapse_instant'):
                    drawer.collapse_instant()
        if mode == "resolve" and hasattr(win, '_populate_timeline_track_combos') and not getattr(win, '_rebuilding_scale', False):
            win._populate_timeline_track_combos()

    def switch_source_animated(self, mode: str):
        if getattr(self.win, 'current_source_type', 'file') == mode and not self._is_animating:
            return

        if self._y_anim and self._y_anim.state() == QVariantAnimation.Running:
            self._y_anim.stop()

        duration = 310
        active_idx = self.win.welcome_stack.currentIndex() if (hasattr(self.win, 'welcome_stack') and self.win.welcome_stack) else self._current_idx
        animated = self.isVisible() and self.width() > 0

        self._apply_source_mode(mode, animated=animated, duration=duration)

        start_y = self.welcome_root.y()
        end_y = self._target_y(active_idx, mode)

        if not animated or start_y == end_y:
            self.welcome_root.move(0, end_y)
            self._is_animating = False
            return

        self._is_animating = True
        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.InOutCubic)

        def _step(v: float):
            if not _is_valid_qobj(self):
                return
            cur_y = int(start_y + (end_y - start_y) * v)
            self.welcome_root.move(0, cur_y)

        def _done():
            if not _is_valid_qobj(self):
                return
            self.welcome_root.move(0, end_y)
            self._is_animating = False

        anim.valueChanged.connect(_step)
        anim.finished.connect(_done)
        self._y_anim = anim
        anim.start()


def build_welcome_view(win) -> QWidget:
    """Build Page 0 of the main stack: Welcome / Configuration screen."""
    # INVARIANT (Point 11 / Sec. 12): NEVER add any Whisper model selector to the Welcome screen.
    prefs = win.engine.load_preferences() or {}
    is_more_accurate = prefs.get('ai_more_accurate', config.DEFAULT_SETTINGS.get('ai_more_accurate', False))

    resolve_installed = False
    if hasattr(win, 'engine') and hasattr(win.engine, 'os_doc'):
        resolve_installed = win.engine.os_doc.get_resolve_installation_info().get("installed", False)

    is_standalone = not is_embedded_in_resolve()
    win.is_standalone = is_standalone
    rh = getattr(win.engine, 'resolve_handler', None)
    if is_standalone and resolve_installed and rh and rh.is_connected():
        win.current_source_type = "resolve"
    else:
        win.current_source_type = "file" if is_standalone else "resolve"

    opt_file = win.txt("src_local_file") if hasattr(win, 'txt') else "Local file"
    opt_dr = win.txt("src_davinci_resolve") if hasattr(win, 'txt') else "DaVinci Resolve"
    source_options = [opt_file, opt_dr] if resolve_installed else [opt_file]

    def _on_stop_bridge():
        if hasattr(win, 'engine') and hasattr(win.engine, 'resolve_handler'):
            win.engine.resolve_handler.stop_bridge()
        if hasattr(win, 'header_source_0'):
            win.header_source_0.update_status()
        if hasattr(win, 'header_source_1'):
            win.header_source_1.update_status()
        # INVARIANT (Point 11): Do not re-ping the bridge we just stopped.
        if hasattr(win, '_populate_timeline_track_combos'):
            win._populate_timeline_track_combos(should_refresh=False)
        wp = getattr(win, 'welcome_page', None)
        if wp is not None and hasattr(wp, 'refresh_hub_resolve_status'):
            wp.refresh_hub_resolve_status()

    # Zero-overhead event-driven bridge watcher (OS-level ReadDirectoryChangesW / inotify)
    # Consumes 0% CPU, spawns zero subprocesses (no terminal popups), and zero GIL contention.
    if is_standalone and resolve_installed and not hasattr(win, '_bridge_file_watcher'):
        from PySide6.QtCore import QFileSystemWatcher
        win._bridge_file_watcher = QFileSystemWatcher(win)

        handler = getattr(win.engine, 'resolve_handler', None)
        watch_paths = []
        if handler and hasattr(handler, 'bridge_client') and handler.bridge_client:
            mb_dir = str(handler.bridge_client.mailbox_dir)
            if os.path.isdir(mb_dir):
                watch_paths.append(mb_dir)
            if sys.platform == "darwin":
                try:
                    from config.runtime_data import get_macos_app_store_resolve_dirs
                    for mas_r in get_macos_app_store_resolve_dirs():
                        for sub in (
                            os.path.join(mas_r, "Fusion", "Scripts", "Utility", "bridge"),
                            os.path.join(os.path.dirname(os.path.dirname(mas_r)), "BadWords", "bridge"),
                            os.path.join(mas_r, "Fusion", "Profiles"),
                        ):
                            if os.path.isdir(sub) and sub not in watch_paths:
                                watch_paths.append(sub)
                except Exception:
                    pass
        for wp in watch_paths:
            try:
                win._bridge_file_watcher.addPath(wp)
            except Exception:
                pass

        win._bridge_watch_timer = QTimer(win)
        win._bridge_watch_timer.setSingleShot(True)
        win._bridge_watch_timer.setInterval(1500)

        def _do_debounced_bridge_refresh():
            if getattr(win, '_is_closing', False):
                return
            if getattr(win, 'current_source_type', 'file') != 'resolve':
                return
            h = getattr(win.engine, 'resolve_handler', None)
            if h and not h.is_connected() and not getattr(win, '_refreshing_connection', False):
                if hasattr(win, '_refresh_davinci_connection'):
                    win._refresh_davinci_connection()

        win._bridge_watch_timer.timeout.connect(_do_debounced_bridge_refresh)

        def _on_bridge_event(path):
            if getattr(win, '_is_closing', False):
                return
            if getattr(win, 'current_source_type', 'file') != 'resolve':
                return
            # Ignore request mailbox writes while BadWords itself is querying the bridge
            norm_p = str(path or "").replace("\\", "/")
            if norm_p.endswith("/request.lua") or norm_p.endswith("/request.tmp"):
                return
            h = getattr(win.engine, 'resolve_handler', None)
            if h and not h.is_connected():
                if not win._bridge_watch_timer.isActive():
                    win._bridge_watch_timer.start()

        win._bridge_file_watcher.directoryChanged.connect(_on_bridge_event)
        win._bridge_file_watcher.fileChanged.connect(_on_bridge_event)

    page = WelcomePageView(win)
    win.welcome_page = page

    def _row(label_text: str, widget: QWidget) -> QVBoxLayout:
        row_l = QVBoxLayout()
        row_l.setContentsMargins(0, 0, 0, 0)
        row_l.setSpacing(config.S(4))
        lbl = QLabel(label_text)
        lbl.setFixedHeight(config.S(18))
        lbl.setStyleSheet(
            f"color: #9e9e9e; font-size: {config.FS_PX(9.5)}px; font-weight: 500;"
            f" font-family: '{config.UI_FONT_NAME}'; background: transparent; padding: 0;"
        )
        row_l.addWidget(lbl)
        row_l.addWidget(widget)
        return row_l

    # ═══════════════════════════════════════════════════════════════
    # PAGE 0: TRANSCRIPTION WORKSPACE
    # ═══════════════════════════════════════════════════════════════
    p_transcription = QWidget()
    p_transcription.setCursor(Qt.ArrowCursor)
    p_transcription.setStyleSheet("background: transparent;")
    l_trans = QVBoxLayout(p_transcription)
    l_trans.setContentsMargins(0, 0, 0, 0)
    l_trans.setSpacing(0)
    l_trans.setAlignment(Qt.AlignTop)

    win.slider_widget = QWidget()
    win.slider_widget.setCursor(Qt.ArrowCursor)
    win.slider_widget.setStyleSheet("background: transparent;")
    win.slider_layout = QHBoxLayout(win.slider_widget)
    win.slider_layout.setContentsMargins(0, 0, 0, 0)
    win.slider_layout.setSpacing(0)
    win.slider_layout.setAlignment(Qt.AlignTop)

    # ── Left Column: Settings Container (325px + shake padding) ──────────────
    pad = config.S(10)
    win.settings_container = QWidget()
    win.settings_container.setCursor(Qt.ArrowCursor)
    win.settings_container.setFixedWidth(config.S(325) + 2 * pad)
    win.settings_container.setStyleSheet("background: transparent;")
    win.settings_layout = QVBoxLayout(win.settings_container)
    win.settings_layout.setContentsMargins(pad, 0, pad, 0)
    win.settings_layout.setSpacing(0)
    win.settings_layout.setAlignment(Qt.AlignTop)
    win.slider_layout.addWidget(win.settings_container)

    def _build_source_section(idx_suffix: str, target_layout: QVBoxLayout, mirror_tl_getter):
        """Shared source/timeline/track block builder keeping Page 0 and Page 1 identical."""
        combo_tl = CustomDropdown([])
        combo_tl.setFixedHeight(config.S(30))
        combo_tr = MultiSelectDropdown([])
        combo_tr.setFixedHeight(config.S(30))
        setattr(win, f"combo_tl_{idx_suffix}", combo_tl)
        setattr(win, f"combo_tr_{idx_suffix}", combo_tr)
        combo_tl.valueChanged.connect(
            lambda tl, tr=combo_tr, get_m=mirror_tl_getter: win._on_timeline_selected(tl, tr, get_m())
        )

        vbox_tl = QVBoxLayout()
        vbox_tl.setContentsMargins(0, 0, 0, 0)
        vbox_tl.setSpacing(config.S(4))
        lbl_tl = QLabel(win.txt("lbl_timeline_selection"))
        lbl_tl.setFixedHeight(config.S(18))
        lbl_tl.setStyleSheet(
            f"color: #9e9e9e; font-size: {config.FS_PX(9.5)}px; font-weight: 500;"
            f" font-family: '{config.UI_FONT_NAME}'; background: transparent; padding: 0;"
        )
        hbox_tl = QHBoxLayout()
        hbox_tl.setContentsMargins(0, 0, 0, 0)
        hbox_tl.setSpacing(config.S(4))
        hbox_tl.setAlignment(Qt.AlignVCenter)
        hbox_tl.addWidget(combo_tl, 1)

        btn_ref_tl = ReloadButton(size=30)
        btn_ref_tl.setToolTip(win.txt("tt_refresh_timelines"))
        btn_ref_tl.clicked.connect(win._populate_timeline_track_combos)
        setattr(win, f"btn_ref_tl{idx_suffix}", btn_ref_tl)
        hbox_tl.addWidget(btn_ref_tl)

        vbox_tl.addWidget(lbl_tl)
        vbox_tl.addLayout(hbox_tl)

        if is_standalone:
            combo_source = CustomDropdown(source_options)
            combo_source.setText(opt_file if win.current_source_type == "file" else opt_dr)
            combo_source.setFixedHeight(config.S(30))
            setattr(win, f"combo_source_{idx_suffix}", combo_source)

            header_source = SourceHeaderWidget(win)
            setattr(win, f"header_source_{idx_suffix}", header_source)
            target_layout.addWidget(header_source)
            target_layout.addSpacing(config.S(4))

            hbox_source = QHBoxLayout()
            hbox_source.setContentsMargins(0, 0, 0, 0)
            hbox_source.setSpacing(0)
            hbox_source.addWidget(combo_source, 1)

            btn_stop_bridge = QPushButton(win.txt("btn_stop_bridge") if hasattr(win, 'txt') else "Stop Bridge")
            btn_stop_bridge.setFixedHeight(config.S(30))
            btn_stop_bridge.setMinimumWidth(config.S(85))
            btn_stop_bridge.setMaximumWidth(config.S(125))
            btn_stop_bridge.setCursor(Qt.PointingHandCursor)
            btn_stop_bridge.setToolTip(win.txt("tt_stop_bridge") if hasattr(win, 'txt') else "Stop BadWords Bridge script in DaVinci Resolve")
            btn_stop_bridge.setStyleSheet(f"""
                QPushButton {{
                    background-color: #242424; color: #d4d4d4; font-family: "{config.UI_FONT_NAME}";
                    font-size: {config.FS_PX(8.5)}px; border: 1px solid #3c3c3c; border-radius: {config.S(4)}px;
                    padding: 0 {config.S(6)}px;
                }}
                QPushButton:hover {{ background-color: #383838; color: #ffffff; border-color: #505050; }}
                QPushButton:pressed {{ background-color: #702525; color: #ffffff; border-color: #903030; }}
            """)
            btn_stop_bridge.clicked.connect(_on_stop_bridge)
            setattr(win, f"btn_stop_bridge_{idx_suffix}", btn_stop_bridge)

            btn_ref_source = ReloadButton(size=30)
            btn_ref_source.setToolTip(win.txt("btn_reconnect_resolve") if hasattr(win, 'txt') else "Reconnect")
            btn_ref_source.clicked.connect(win._refresh_davinci_connection)
            setattr(win, f"btn_ref_source_{idx_suffix}", btn_ref_source)

            source_actions = SourceActionsBox(btn_stop_bridge, btn_ref_source, parent=win)
            setattr(win, f"source_actions_{idx_suffix}", source_actions)
            hbox_source.addWidget(source_actions)

            target_layout.addLayout(hbox_source)
            source_actions.set_state(
                win.current_source_type == "resolve",
                (rh.is_bridge_connected() if rh else False),
                animated=False,
            )
            update_source_combo_style(combo_source, win.current_source_type)

            drop_zone = FileDropZone(lang=getattr(win, 'lang', None))
            davinci_box = DavinciSourceBox(vbox_tl, _row(win.txt("lbl_tracks_selection"), combo_tr))
            source_area = SourceAreaWidget(drop_zone, davinci_box, initial_mode=win.current_source_type)
            source_area.set_mode(win.current_source_type)
            setattr(win, f"drop_zone_{idx_suffix}", drop_zone)
            setattr(win, f"davinci_box_{idx_suffix}", davinci_box)
            setattr(win, f"source_area_{idx_suffix}", source_area)
            target_layout.addWidget(source_area)
            target_layout.addSpacing(config.S(14))
        else:
            target_layout.addLayout(vbox_tl)
            target_layout.addSpacing(config.S(14))
            target_layout.addLayout(_row(win.txt("lbl_tracks_selection"), combo_tr))
            target_layout.addSpacing(config.S(14))

    # ── 1. Source Selection & Controls ────────────────────────────────────────
    _build_source_section("0", win.settings_layout, lambda: getattr(win, 'combo_tl_1', None))

    # ── 2. Language Selection ─────────────────────────────────────────────────
    from engine.language_id import (
        MULTILINGUAL_LANG_TOKEN,
        resolve_default_fallback_language,
    )
    from gui.utils import get_vector_pixmap

    def _get_ml_support() -> tuple:
        fn = getattr(win.engine, "get_multilingual_support_status", None)
        if callable(fn):
            try:
                res = fn()
                if isinstance(res, (tuple, list)) and len(res) >= 2:
                    return (bool(res[0]), str(res[1] or "").lower())
            except Exception:
                pass
        return (False, "cpu_fw")

    def _ml_unavailable_reason(backend: str) -> str:
        if str(backend or "").lower() in ("wcpp_vulkan", "wcpp_cpu"):
            return win.txt("tt_multilingual_unavailable_vulkan")
        return win.txt("tt_multilingual_unavailable_cpu")

    multilingual_label = win.txt("opt_lang_multilingual", "Multilingual (Experimental)")
    win._multilingual_lang_label = multilingual_label
    _all_lang_names = list(config.SUPPORTED_LANGUAGES.values())
    lang_items = [multilingual_label] + _all_lang_names
    win._combo_lang = SearchableDropdown(lang_items)
    win._combo_lang.setFixedHeight(config.S(30))

    _ml_supported_init, _ml_bk_init = _get_ml_support()
    win._combo_lang.set_disabled_items(
        {} if _ml_supported_init else {multilingual_label: _ml_unavailable_reason(_ml_bk_init)}
    )

    saved_lang = prefs.get('lang', '')
    _is_saved_ml = str(saved_lang or '').strip().lower() == MULTILINGUAL_LANG_TOKEN
    placeholder = win.txt("lbl_choose_recording_language") if hasattr(win, 'txt') else "Select recording language"
    if _is_saved_ml and not _ml_supported_init:
        display_name = placeholder
    else:
        display_name = multilingual_label if _is_saved_ml else config.SUPPORTED_LANGUAGES.get(saved_lang, saved_lang)
    win._combo_lang.setText(display_name if display_name in lang_items else placeholder)
    win.settings_layout.addLayout(_row(win.txt("lbl_lang"), win._combo_lang))

    # Collapsible Fallback Language + Honest Explanation Card (zero QGraphicsOpacityEffect, 0 MB extra download)
    # Outer container clips cleanly with setFixedHeight(); inner container stays at natural height so children never squash mid-animation.
    _ml_col_w = config.S(325)
    win._multilingual_fallback_container = QWidget()
    win._multilingual_fallback_container.setStyleSheet("background: transparent;")
    win._multilingual_fallback_container.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    win._multilingual_fallback_container.setFixedWidth(_ml_col_w)

    win._ml_fb_inner = QWidget(win._multilingual_fallback_container)
    win._ml_fb_inner.setStyleSheet("background: transparent;")
    win._ml_fb_inner.move(0, 0)
    win._ml_fb_inner.setFixedWidth(_ml_col_w)
    _ml_fb_lay = QVBoxLayout(win._ml_fb_inner)
    _ml_fb_lay.setContentsMargins(0, 0, 0, 0)
    _ml_fb_lay.setSpacing(0)
    _ml_fb_lay.addSpacing(config.S(10))

    _fb_hdr = QHBoxLayout()
    _fb_hdr.setContentsMargins(0, 0, 0, 0)
    _fb_hdr.setSpacing(config.S(4))
    _lbl_fb = QLabel(win.txt("lbl_multilingual_fallback", "Fallback language"))
    _lbl_fb.setFixedHeight(config.S(18))
    _lbl_fb.setStyleSheet(
        f"color: #9e9e9e; font-size: {config.FS_PX(9.5)}px; font-weight: 500;"
        f" font-family: '{config.UI_FONT_NAME}'; background: transparent; padding: 0;"
    )
    _fb_hdr.addWidget(_lbl_fb)
    _fb_hdr.addWidget(win._create_info_icon("tt_multilingual_fallback"))
    _fb_hdr.addStretch()
    _ml_fb_lay.addLayout(_fb_hdr)
    _ml_fb_lay.addSpacing(config.S(4))

    win._combo_fallback_lang = SearchableDropdown(_all_lang_names)
    win._combo_fallback_lang.setFixedHeight(config.S(30))
    _init_fb_code = resolve_default_fallback_language(prefs)
    _init_fb_label = config.SUPPORTED_LANGUAGES.get(_init_fb_code, "English")
    win._combo_fallback_lang.setText(_init_fb_label)
    _ml_fb_lay.addWidget(win._combo_fallback_lang)

    _ml_card_pad_x = config.S(12)
    _ml_card_pad_y = config.S(10)

    win._w_multilingual_info_card = QWidget()
    win._w_multilingual_info_card.setStyleSheet("background: transparent;")
    _ml_info_outer_lay = QVBoxLayout(win._w_multilingual_info_card)
    _ml_info_outer_lay.setContentsMargins(0, config.S(8), 0, 0)
    _ml_info_outer_lay.setSpacing(0)

    _ml_info_frame = QFrame(win._w_multilingual_info_card)
    _ml_info_frame.setObjectName("MultilingualInfoCard")
    _ml_info_frame.setStyleSheet(
        f"#MultilingualInfoCard {{"
        f"  background-color: #202020;"
        f"  border: 1px solid #353535;"
        f"  border-radius: {config.S(4)}px;"
        f"}}"
    )
    _ml_info_lay = QVBoxLayout(_ml_info_frame)
    _ml_info_lay.setContentsMargins(_ml_card_pad_x, _ml_card_pad_y, _ml_card_pad_x, _ml_card_pad_y)
    _ml_info_lay.setSpacing(0)

    _ml_info_avail_w = max(config.S(160), _ml_col_w - 2 * _ml_card_pad_x - 2)
    _ml_info_lbl = QLabel(
        win.txt("msg_multilingual_info"),
        _ml_info_frame,
    )
    _ml_info_lbl.setFont(config.make_font(config.UI_FONT_NAME, 9.0))
    _ml_info_lbl.setWordWrap(True)
    _ml_info_lbl.setAlignment(Qt.AlignTop | Qt.AlignLeft)
    _ml_info_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    _ml_info_lbl.setFixedWidth(_ml_info_avail_w)
    _ml_info_lbl.setStyleSheet(
        f"color: #b8b8b8; font-family: '{config.UI_FONT_NAME}';"
        f" font-size: {config.FS_PX(9.0)}px; background: transparent; border: none;"
        f" padding: 0; margin: 0;"
    )
    win._ml_info_lbl = _ml_info_lbl
    _ml_info_lay.addWidget(_ml_info_lbl, 0, Qt.AlignTop)
    _ml_info_outer_lay.addWidget(_ml_info_frame)

    _ml_fb_lay.addWidget(win._w_multilingual_info_card)
    win.settings_layout.addWidget(win._multilingual_fallback_container)
    win.settings_layout.addSpacing(config.S(14))

    def _sync_ml_info_label_height() -> int:
        if not (_is_valid_qobj(_ml_info_lbl) and _is_valid_qobj(_ml_info_frame)):
            return config.S(48)
        _ml_info_lbl.ensurePolished()
        _w = _ml_info_lbl.width()
        if _w <= 0:
            _w = _ml_info_avail_w
        _doc = QTextDocument()
        _doc.setDefaultFont(_ml_info_lbl.font())
        _doc.setDocumentMargin(0.0)
        _doc.setTextWidth(float(_w))
        _doc.setPlainText(_ml_info_lbl.text())
        _exact_h = max(config.S(18), int(math.ceil(_doc.size().height())))
        _ml_info_lbl.setFixedHeight(_exact_h)
        _needed_frame_h = _exact_h + 2 * _ml_card_pad_y + 2
        _ml_info_frame.setFixedHeight(_needed_frame_h)
        _ml_info_lay.activate()
        _ml_info_outer_lay.activate()
        return _needed_frame_h + config.S(8)

    _sync_ml_info_label_height()

    def _on_fallback_lang_selected(val_txt: str):
        val_low = str(val_txt or "").strip().lower()
        fb_iso = next(
            (k for k, v in config.SUPPORTED_LANGUAGES.items() if str(v).strip().lower() == val_low or str(k).strip().lower() == val_low),
            "",
        )
        if fb_iso:
            win.engine.save_preferences({
                "multilingual_fallback_lang": fb_iso,
                "multilingual_fallback_manual": True,
            })

    win._combo_fallback_lang.valueChanged.connect(_on_fallback_lang_selected)

    def _calc_ml_container_target_h() -> int:
        _w_info = getattr(win, "_w_multilingual_info_card", None)
        if _is_valid_qobj(_w_info):
            _w_info.setVisible(True)
        _card_h = _sync_ml_info_label_height()
        _ml_fb_lay.activate()
        _min_h = config.S(10 + 18 + 4 + 30) + _card_h
        _inner_h = max(_min_h, int(_ml_fb_lay.sizeHint().height()))
        if _is_valid_qobj(getattr(win, "_ml_fb_inner", None)):
            win._ml_fb_inner.setFixedSize(_ml_col_w, _inner_h)
            win._ml_fb_inner.move(0, 0)
        return _inner_h

    def _activate_ml_ancestor_layouts():
        if _is_valid_qobj(getattr(win, "settings_layout", None)):
            win.settings_layout.invalidate()
            win.settings_layout.activate()
        if _is_valid_qobj(getattr(win, "settings_container", None)):
            win.settings_container.updateGeometry()
            win.settings_container.adjustSize()
            if _is_valid_qobj(getattr(win, "settings_layout", None)):
                win.settings_layout.activate()
        for _sc_name in ("w_row_acc", "script_content_widget", "script_container"):
            _sc_w = getattr(win, _sc_name, None)
            if _is_valid_qobj(_sc_w):
                if _sc_w.layout() is not None:
                    _sc_w.layout().invalidate()
                    _sc_w.layout().activate()
                _sc_w.updateGeometry()
                _sc_w.adjustSize()
                if _sc_w.layout() is not None:
                    _sc_w.layout().activate()
        if _is_valid_qobj(getattr(win, "slider_widget", None)):
            if win.slider_widget.layout() is not None:
                win.slider_widget.layout().invalidate()
                win.slider_widget.layout().activate()
            win.slider_widget.updateGeometry()
            win.slider_widget.adjustSize()
            if win.slider_widget.layout() is not None:
                win.slider_widget.layout().activate()
        if _is_valid_qobj(p_transcription) and p_transcription.layout() is not None:
            p_transcription.layout().invalidate()
            p_transcription.layout().activate()

    def _sync_multilingual_ui(animated: bool = False):
        if not _is_valid_qobj(getattr(win, "_multilingual_fallback_container", None)):
            return
        cur_p = win.engine.load_preferences() or {}
        _ml_sup, _ml_bk = _get_ml_support()

        if _is_valid_qobj(getattr(win, "_combo_lang", None)):
            win._combo_lang.set_disabled_items(
                {} if _ml_sup else {multilingual_label: _ml_unavailable_reason(_ml_bk)}
            )

        fb_code = resolve_default_fallback_language(cur_p)
        fb_lbl = config.SUPPORTED_LANGUAGES.get(fb_code, "English")
        if _is_valid_qobj(getattr(win, "_combo_fallback_lang", None)):
            win._combo_fallback_lang.blockSignals(True)
            win._combo_fallback_lang.setText(fb_lbl)
            win._combo_fallback_lang.blockSignals(False)

        if _is_valid_qobj(getattr(win, "_w_multilingual_info_card", None)):
            win._w_multilingual_info_card.setVisible(True)
            _sync_ml_info_label_height()

        cur_lang_txt = win._combo_lang.text() if _is_valid_qobj(getattr(win, "_combo_lang", None)) else ""
        _is_ml = bool(
            cur_lang_txt == multilingual_label
            or cur_lang_txt.strip().lower() == MULTILINGUAL_LANG_TOKEN
        )

        # If backend became unsupported while Multilingual was selected, reset cleanly to placeholder
        if _is_ml and not _ml_sup:
            if _is_valid_qobj(getattr(win, "_combo_lang", None)):
                win._combo_lang.blockSignals(True)
                win._combo_lang.setText(placeholder)
                win._combo_lang.blockSignals(False)
            if str(cur_p.get("lang", "")).strip().lower() == MULTILINGUAL_LANG_TOKEN:
                win.engine.save_preferences({"lang": ""})
            _is_ml = False

        old_anim = getattr(win, "_ml_fb_height_anim", None)
        if old_anim is not None and _is_valid_qobj(old_anim) and old_anim.state() == QVariantAnimation.Running:
            old_anim.stop()

        wp = getattr(win, "welcome_page", None)
        if wp is not None and _is_valid_qobj(wp):
            wp_y_anim = getattr(wp, "_y_anim", None)
            if wp_y_anim is not None and _is_valid_qobj(wp_y_anim) and wp_y_anim.state() == QVariantAnimation.Running:
                wp_y_anim.stop()

        container = win._multilingual_fallback_container
        natural_h = _calc_ml_container_target_h()
        target_h = natural_h if _is_ml else 0
        start_h = container.height() if container.isVisible() else 0

        if not animated or (container.parentWidget() is not None and not container.parentWidget().isVisible()) or start_h == target_h:
            container.setFixedHeight(target_h)
            container.setVisible(_is_ml)
            _activate_ml_ancestor_layouts()
            if wp is not None and _is_valid_qobj(wp):
                wp.sync_layout_and_scroll(0, move_root=True)
            _activate_ml_ancestor_layouts()
            if hasattr(win, "_sync_script_edit_height"):
                try:
                    win._sync_script_edit_height(animated=False, duration=0)
                except Exception:
                    pass
                _activate_ml_ancestor_layouts()
            if wp is not None and _is_valid_qobj(wp):
                wp.sync_layout_and_scroll(0, move_root=True)
            return

        # Pre-compute exact start/end Y and optional lockstep script box height BEFORE starting animation
        if _is_ml:
            container.setFixedHeight(start_h)
            container.setVisible(True)
            _activate_ml_ancestor_layouts()

        start_y = wp.welcome_root.y() if (wp is not None and _is_valid_qobj(wp)) else 0
        end_y = start_y
        delta_h = target_h - start_h
        if wp is not None and _is_valid_qobj(wp):
            cur_ws_h = p_transcription.layout().sizeHint().height() if p_transcription.layout() is not None else 0
            target_ws_h = max(0, cur_ws_h + delta_h)
            if _is_ml and delta_h > 0:
                wp.sync_layout_and_scroll(0, extra_content_h=delta_h, move_root=False)
            end_y = wp._target_y(0, ws_height_override=target_ws_h)

        script_edit = getattr(win, "welcome_script_edit", None)
        script_box = getattr(win, "script_container", None)
        script_anim_active = bool(
            _is_valid_qobj(script_edit)
            and _is_valid_qobj(script_box)
            and script_box.isVisible()
        )
        start_script_h = script_edit.height() if script_anim_active else 0
        end_script_h = max(config.S(120), start_script_h + delta_h) if script_anim_active else 0
        if script_anim_active:
            old_sc_anim = getattr(win, "_script_h_anim", None)
            if old_sc_anim is not None and _is_valid_qobj(old_sc_anim) and old_sc_anim.state() == QVariantAnimation.Running:
                old_sc_anim.stop()

        anim = QVariantAnimation(container)
        anim.setDuration(260)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.InOutCubic)

        def _step(v: float):
            if not _is_valid_qobj(container):
                return
            vf = float(v)
            cur_h = int(round(start_h + (target_h - start_h) * vf))
            container.setFixedHeight(cur_h)
            _activate_ml_ancestor_layouts()
            if wp is not None and _is_valid_qobj(wp) and _is_valid_qobj(wp.welcome_root):
                cur_y = int(round(start_y + (end_y - start_y) * vf))
                wp.welcome_root.move(0, cur_y)
            if script_anim_active and _is_valid_qobj(script_edit):
                cur_sh = int(round(start_script_h + (end_script_h - start_script_h) * vf))
                script_edit.setFixedHeight(cur_sh)

        def _on_ml_anim_done():
            if not _is_valid_qobj(container):
                return
            container.setFixedHeight(target_h)
            container.setVisible(_is_ml)
            if script_anim_active and _is_valid_qobj(script_edit):
                script_edit.setFixedHeight(end_script_h)
            _activate_ml_ancestor_layouts()
            if hasattr(win, "_sync_script_edit_height"):
                try:
                    win._sync_script_edit_height(animated=False, duration=0)
                except Exception:
                    pass
                _activate_ml_ancestor_layouts()
            if wp is not None and _is_valid_qobj(wp):
                wp.sync_layout_and_scroll(0, move_root=True)

        anim.valueChanged.connect(_step)
        anim.finished.connect(_on_ml_anim_done)
        win._ml_fb_height_anim = anim
        anim.start()

    win._sync_multilingual_ui = _sync_multilingual_ui

    def _on_lang_combo_changed(val_txt: str):
        if val_txt == multilingual_label or str(val_txt or "").strip().lower() == MULTILINGUAL_LANG_TOKEN:
            _ml_sup, _ = _get_ml_support()
            if not _ml_sup:
                _sync_multilingual_ui(animated=False)
                return
            win.engine.save_preferences({"lang": MULTILINGUAL_LANG_TOKEN})
            _sync_multilingual_ui(animated=True)
        else:
            win.engine.save_preferences({"lang": val_txt})
            _sync_multilingual_ui(animated=True)

    win._combo_lang.valueChanged.connect(_on_lang_combo_changed)
    _sync_multilingual_ui(animated=False)

    # Model selection moved to Settings -> AI Engine (defaults dynamically by hardware/RAM via Decision 1A)
    if not str(prefs.get("model", "") or "").strip():
        win.engine.save_preferences({"model": "large-v3", "model_manually_selected": False})

    # ── 4. More Accurate Mode Toggle ──────────────────────────────────────────
    win.tgl_more_accurate = ToggleSwitch()
    win.tgl_more_accurate.setChecked(is_more_accurate)
    win.tgl_more_accurate.toggled.connect(win._on_more_accurate_toggled)

    lbl_acc = QLabel(win.txt("lbl_more_accurate"))
    lbl_acc.setStyleSheet(f"color: {config.FG_COLOR}; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px;")

    info_acc = win._create_info_icon("tt_more_accurate")

    w_row_acc = QWidget()
    w_row_acc.setFixedHeight(config.S(30))
    row_acc = QHBoxLayout(w_row_acc)
    row_acc.setContentsMargins(0, 0, 0, 0)
    row_acc.setSpacing(0)
    row_acc.addWidget(lbl_acc)
    row_acc.addStretch()
    row_acc.addWidget(info_acc)
    row_acc.addSpacing(config.S(6))
    row_acc.addWidget(win.tgl_more_accurate)

    win.w_row_acc = w_row_acc
    win.settings_layout.addWidget(w_row_acc)

    # ── Right Column: Full-Height Script Container (325px + shake padding) ───
    target_script_w = config.S(16) + config.S(325) + pad
    win.script_container = QWidget(win.slider_widget)
    win.script_container.setFixedWidth(target_script_w if is_more_accurate else 0)
    win.script_container.setStyleSheet("background: transparent;")

    win.script_container_layout = QHBoxLayout(win.script_container)
    win.script_container_layout.setContentsMargins(config.S(16), 0, pad, 0)
    win.script_container_layout.setAlignment(Qt.AlignRight | Qt.AlignTop)

    win.script_content_widget = QWidget()
    win.script_content_widget.setFixedWidth(config.S(325))
    win.script_layout = QVBoxLayout(win.script_content_widget)
    win.script_layout.setContentsMargins(0, 0, 0, 0)
    win.script_layout.setSpacing(0)
    win.script_layout.setAlignment(Qt.AlignTop)

    _lbl_script = QLabel(win.txt("lbl_script"))
    _lbl_script.setFixedHeight(config.S(18))
    _lbl_script.setStyleSheet(
        f"color: #9e9e9e; font-size: {config.FS_PX(9.5)}px; font-weight: 500;"
        f" font-family: '{config.UI_FONT_NAME}'; background: transparent; padding: 0;"
    )
    win.script_layout.addWidget(_lbl_script)
    win.script_layout.addSpacing(config.S(4))

    win.welcome_script_edit = QTextEdit()
    win.welcome_script_edit.setFixedHeight(config.S(267) if is_standalone else config.S(201))
    win.welcome_script_edit.setAcceptRichText(False)
    win.welcome_script_edit.setStyleSheet(f"""
        QTextEdit {{
            background-color: #1e1e1e; color: #d4d4d4; 
            border: 1px solid #3a3a3a; border-radius: {config.S(4)}px; 
            padding: {config.S(6)}px {config.S(10)}px; outline: none; font-family: '{config.UI_FONT_NAME}';
            font-size: {config.FS_PX(9.5)}px;
        }}
        QTextEdit:focus {{ border: 1px solid #1a7a3e; }}
    """)
    win.script_layout.addWidget(win.welcome_script_edit)
    win.script_container_layout.addWidget(win.script_content_widget)
    win.slider_layout.addWidget(win.script_container)
    win.script_container.setVisible(bool(is_more_accurate))

    w_settings = config.S(325) + 2 * pad
    w_initial_slider = (w_settings + target_script_w) if is_more_accurate else w_settings
    win.slider_widget.setFixedWidth(w_initial_slider)

    h_slider = QHBoxLayout()
    h_slider.setContentsMargins(0, 0, 0, 0)
    h_slider.addStretch()
    h_slider.addWidget(win.slider_widget)
    h_slider.addStretch()
    l_trans.addLayout(h_slider)

    # ── Action Buttons ────────────────────────────────────────────────────────
    l_trans.addSpacing(config.S(18))

    btn_row_t = QHBoxLayout()
    btn_row_t.setContentsMargins(0, 0, 0, 0)
    btn_row_t.setSpacing(0)

    btn_import = QPushButton(win.txt("btn_import_project"))
    btn_import.setObjectName("btn_ghost")
    btn_import.setCursor(Qt.PointingHandCursor)
    btn_import.setFixedHeight(config.S(30))
    btn_import.setStyleSheet(f"""
        QPushButton#btn_ghost {{
            background-color: #1e1e1e; color: {config.FG_COLOR};
            font-family: "{config.UI_FONT_NAME}"; font-size: {config.FS_PX(9.5)}px;
            border: 1px solid #3a3a3a; border-radius: {config.S(4)}px; padding: 0 {config.S(14)}px;
        }}
        QPushButton#btn_ghost:hover {{ background-color: #2a2d2e; }}
        QPushButton#btn_ghost:pressed {{ background-color: #3a3d3e; }}
    """)
    btn_import.clicked.connect(win._on_import_project)
    btn_row_t.addWidget(btn_import)

    btn_analyze = QPushButton(win.txt("btn_analyze"))
    btn_analyze.setObjectName("btn_primary")
    btn_analyze.setIcon(get_play_icon(config.S(12), "#ffffff", 1.5))
    btn_analyze.setIconSize(QSize(config.S(12), config.S(12)))
    btn_analyze.setCursor(Qt.PointingHandCursor)
    btn_analyze.setFixedHeight(config.S(30))
    btn_analyze.setStyleSheet(f"""
        QPushButton#btn_primary {{
            background-color: {config.BTN_BG}; color: #ffffff;
            font-family: "{config.UI_FONT_NAME}"; font-size: {config.FS_PX(9.5)}px; font-weight: bold;
            border: none; border-radius: {config.S(4)}px; padding: 0 {config.S(18)}px;
        }}
        QPushButton#btn_primary:hover {{ background-color: {config.BTN_ACTIVE}; }}
        QPushButton#btn_primary:pressed {{ background-color: #176e38; }}
    """)
    btn_analyze.clicked.connect(win._on_start_analysis)
    btn_row_t.addSpacing(config.S(8))
    btn_row_t.addWidget(btn_analyze)

    win.btn_import_welcome_script = QPushButton(win.txt("btn_import_script"))
    win.btn_import_welcome_script.setObjectName("btn_ghost")
    win.btn_import_welcome_script.setCursor(Qt.PointingHandCursor)
    win.btn_import_welcome_script.setFixedHeight(config.S(30))
    win.btn_import_welcome_script.setStyleSheet(f"""
        QPushButton#btn_ghost {{
            background-color: #1e1e1e; color: {config.FG_COLOR};
            font-family: "{config.UI_FONT_NAME}"; font-size: {config.FS_PX(9.5)}px;
            border: 1px solid #3a3a3a; border-radius: {config.S(4)}px; padding: 0 {config.S(12)}px;
        }}
        QPushButton#btn_ghost:hover {{ background-color: #2a2d2e; }}
        QPushButton#btn_ghost:pressed {{ background-color: #3a3d3e; }}
    """)
    win.btn_import_welcome_script.clicked.connect(win._on_import_script)

    win.btn_import_wrapper = QWidget(p_transcription)
    win.btn_import_wrapper.setStyleSheet("background: transparent;")
    wrapper_l = QHBoxLayout(win.btn_import_wrapper)
    wrapper_l.setContentsMargins(config.S(8), 0, 0, 0)
    wrapper_l.setSpacing(0)
    wrapper_l.addWidget(win.btn_import_welcome_script)
    btn_row_t.addWidget(win.btn_import_wrapper)

    btn_row_t_centered = QHBoxLayout()
    btn_row_t_centered.setContentsMargins(0, 0, 0, 0)
    btn_row_t_centered.addStretch()
    btn_row_t_centered.addLayout(btn_row_t)
    btn_row_t_centered.addStretch()

    l_trans.addLayout(btn_row_t_centered)
    l_trans.addStretch()

    win.welcome_stack.addWidget(p_transcription)
    win.btn_import_wrapper.setVisible(bool(is_more_accurate))

    # ═══════════════════════════════════════════════════════════════
    # PAGE 1: FAST SILENCE WORKSPACE (325px)
    # ═══════════════════════════════════════════════════════════════
    p_silence_outer = QWidget()
    p_silence_outer.setCursor(Qt.ArrowCursor)
    p_silence_outer.setStyleSheet("background: transparent;")
    p_silence_outer_layout = QHBoxLayout(p_silence_outer)
    p_silence_outer_layout.setContentsMargins(0, 0, 0, 0)
    p_silence_outer_layout.setSpacing(0)

    p_silence = QWidget()
    p_silence.setCursor(Qt.ArrowCursor)
    p_silence.setFixedWidth(config.S(325) + 2 * pad)
    p_silence.setStyleSheet("background: transparent;")
    l_fast = QVBoxLayout(p_silence)
    l_fast.setContentsMargins(pad, 0, pad, 0)
    l_fast.setSpacing(0)
    l_fast.setAlignment(Qt.AlignTop)

    p_silence_outer_layout.addStretch()
    p_silence_outer_layout.addWidget(p_silence)
    p_silence_outer_layout.addStretch()

    # ── 1. Source Selection & Controls (Fast Silence) ─────────────────────────
    _build_source_section("1", l_fast, lambda: getattr(win, 'combo_tl_0', None))

    # ── 2. Silence Threshold Inputs ───────────────────────────────────────────
    h_in = config.S(30) - 2
    input_style = f"""
        QLineEdit {{
            background-color: #1e1e1e; color: #d4d4d4; 
            border: 1px solid #3a3a3a; border-radius: {config.S(4)}px; 
            padding: 0px {config.S(8)}px;
            min-height: {h_in}px;
            max-height: {h_in}px;
            height: {h_in}px;
            outline: none;
            font-family: '{config.UI_FONT_NAME}';
            font-size: {config.FS_PX(9.5)}px;
        }}
        QLineEdit:focus {{ border: 1px solid #1a7a3e; }}
    """

    def _row_rst(lbl_text, line_edit, default_val):
        vbox = QVBoxLayout()
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(config.S(4))
        lbl = QLabel(lbl_text)
        lbl.setFixedHeight(config.S(18))
        lbl.setStyleSheet(f"color: #9e9e9e; font-size: {config.FS_PX(9.5)}px; font-weight: 500; font-family: '{config.UI_FONT_NAME}'; background: transparent; padding: 0;")
        vbox.addWidget(lbl)
        hbox = QHBoxLayout()
        hbox.setContentsMargins(0, 0, 0, 0)
        hbox.setSpacing(config.S(4))
        hbox.addWidget(line_edit, 1)
        rst = ReloadButton(size=30)
        rst.setToolTip(win.txt("tt_reset_to_default"))
        rst.clicked.connect(lambda: line_edit.setText(default_val))
        hbox.addWidget(rst)
        vbox.addLayout(hbox)
        return vbox

    # Auto-threshold toggle (P10/P85) - Decision 1A (default ON)
    w_fs_auto = QWidget()
    w_fs_auto.setFixedHeight(config.S(22))
    row_fs_auto = QHBoxLayout(w_fs_auto)
    row_fs_auto.setContentsMargins(0, 0, 0, 0)
    lbl_fs_auto = QLabel(win.txt("lbl_auto_silence_threshold"))
    lbl_fs_auto.setStyleSheet(f"color: {config.FG_COLOR}; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; background: transparent;")
    row_fs_auto.addWidget(lbl_fs_auto)
    row_fs_auto.addStretch()
    info_fs_auto = win._create_info_icon("tt_auto_silence_threshold")
    row_fs_auto.addWidget(info_fs_auto)
    row_fs_auto.addSpacing(config.S(6))
    win.tgl_fs_auto_thresh = ToggleSwitch()
    _init_fs_auto = bool(prefs.get('silence_auto_threshold', True))
    win.tgl_fs_auto_thresh.setChecked(_init_fs_auto, animated=False)
    row_fs_auto.addWidget(win.tgl_fs_auto_thresh)
    l_fast.addWidget(w_fs_auto)
    l_fast.addSpacing(config.S(8))

    win.input_fs_thresh = QLineEdit()
    win.input_fs_thresh.setText(str(prefs.get('silence_threshold_db', prefs.get('ui_spin_thresh', -42.0))))
    win.input_fs_thresh.setStyleSheet(input_style)
    win.input_fs_thresh.setFixedHeight(config.S(30))
    _vb_fs_thresh = _row_rst(win.txt("lbl_silence_threshold_db"), win.input_fs_thresh, "-42.0")
    _fs_thresh_lbl = _vb_fs_thresh.itemAt(0).widget()
    _fs_thresh_hbox = _vb_fs_thresh.itemAt(1).layout()
    _fs_thresh_rst = _fs_thresh_hbox.itemAt(1).widget() if _fs_thresh_hbox and _fs_thresh_hbox.count() > 1 else None

    input_dimmed_style = f"""
        QLineEdit {{
            background-color: #191919;
            color: #666666;
            border: 1px solid #2b2b2b;
            border-radius: {config.S(4)}px;
            padding: 0px {config.S(8)}px;
            min-height: {h_in}px;
            max-height: {h_in}px;
            height: {h_in}px;
            outline: none;
            font-family: '{config.UI_FONT_NAME}';
            font-size: {config.FS_PX(9.5)}px;
        }}
    """

    def _update_fs_auto_thresh_ui(auto_on: bool):
        is_manual = not bool(auto_on)
        win.input_fs_thresh.setEnabled(is_manual)
        win.input_fs_thresh.setAttribute(Qt.WA_TransparentForMouseEvents, not is_manual)
        win.input_fs_thresh.setStyleSheet(input_style if is_manual else input_dimmed_style)
        if _fs_thresh_lbl is not None:
            _fs_thresh_lbl.setStyleSheet(
                f"color: {'#9e9e9e' if is_manual else '#5a5a5a'}; font-size: {config.FS_PX(9.5)}px; "
                f"font-weight: 500; font-family: '{config.UI_FONT_NAME}'; background: transparent; padding: 0;"
            )
        if _fs_thresh_rst is not None:
            _fs_thresh_rst.setEnabled(is_manual)
            _fs_thresh_rst.setAttribute(Qt.WA_TransparentForMouseEvents, not is_manual)
            if hasattr(_fs_thresh_rst, "set_opacity"):
                _fs_thresh_rst.set_opacity(1.0 if is_manual else 0.35)

    win._update_fs_auto_thresh_ui = _update_fs_auto_thresh_ui

    def _on_fs_auto_toggled(checked: bool):
        _update_fs_auto_thresh_ui(bool(checked))
        if hasattr(win, '_save_single_pref'):
            win._save_single_pref('silence_auto_threshold', bool(checked))
        ed_tgl = getattr(win, 'tgl_silence_auto_thresh', None)
        if ed_tgl is not None and ed_tgl.isChecked() != bool(checked):
            ed_tgl.blockSignals(True)
            ed_tgl.setChecked(bool(checked), animated=False)
            ed_tgl.blockSignals(False)
            if hasattr(win, '_update_silence_auto_thresh_ui'):
                win._update_silence_auto_thresh_ui(bool(checked))

    win.tgl_fs_auto_thresh.toggled.connect(_on_fs_auto_toggled)
    _update_fs_auto_thresh_ui(_init_fs_auto)

    l_fast.addLayout(_vb_fs_thresh)
    l_fast.addSpacing(config.S(10))

    win.input_fs_pad = QLineEdit()
    win.input_fs_pad.setText(str(prefs.get('ui_spin_pad', 0.1)))
    win.input_fs_pad.setStyleSheet(input_style)
    win.input_fs_pad.setFixedHeight(config.S(30))
    l_fast.addLayout(_row_rst(win.txt("lbl_padding_s"), win.input_fs_pad, "0.1"))
    l_fast.addSpacing(config.S(10))

    win.input_fs_min_dur = QLineEdit()
    win.input_fs_min_dur.setText(str(prefs.get('silence_min_dur', 0.2)))
    win.input_fs_min_dur.setStyleSheet(input_style)
    win.input_fs_min_dur.setFixedHeight(config.S(30))
    win.input_fs_min_dur.setToolTip(win.txt("tt_min_silence_dur"))
    l_fast.addLayout(_row_rst(win.txt("lbl_min_silence_dur"), win.input_fs_min_dur, "0.2"))
    l_fast.addSpacing(config.S(6))

    # ── 3. Mode Toggles & Standalone Info ─────────────────────────────────────
    win.w_fs_cut = QWidget()
    win.w_fs_cut.setFixedHeight(config.S(22))
    row_fs_cut = QHBoxLayout(win.w_fs_cut)
    row_fs_cut.setContentsMargins(0, 0, 0, 0)
    lbl_fs_cut = QLabel(win.txt("lbl_cut_silence_directly"))
    lbl_fs_cut.setStyleSheet(f"color: {config.FG_COLOR}; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; background: transparent;")
    row_fs_cut.addWidget(lbl_fs_cut)
    row_fs_cut.addStretch()
    info_fs_cut = win._create_info_icon("tt_cut_silence_directly")
    row_fs_cut.addWidget(info_fs_cut)
    row_fs_cut.addSpacing(config.S(6))
    win.tgl_fs_cut = ToggleSwitch()
    win.tgl_fs_cut.setChecked(prefs.get('fs_cut_mode', True), animated=False)
    row_fs_cut.addWidget(win.tgl_fs_cut)

    win.w_fs_mark = QWidget()
    win.w_fs_mark.setFixedHeight(config.S(22))
    row_fs_mark = QHBoxLayout(win.w_fs_mark)
    row_fs_mark.setContentsMargins(0, 0, 0, 0)
    lbl_fs_mark = QLabel(win.txt("lbl_mark_silence_with_color"))
    lbl_fs_mark.setStyleSheet(f"color: {config.FG_COLOR}; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; background: transparent;")
    row_fs_mark.addWidget(lbl_fs_mark)
    row_fs_mark.addStretch()
    info_fs_mark = win._create_info_icon("tt_mark_silence_with_color")
    row_fs_mark.addWidget(info_fs_mark)
    row_fs_mark.addSpacing(config.S(6))
    win.tgl_fs_mark = ToggleSwitch()
    win.tgl_fs_mark.setChecked(prefs.get('fs_mark_mode', False), animated=False)
    row_fs_mark.addWidget(win.tgl_fs_mark)

    win.w_fs_resolve_group = QWidget()
    win.w_fs_resolve_group.setStyleSheet("background: transparent;")
    lay_fs_resolve = QVBoxLayout(win.w_fs_resolve_group)
    lay_fs_resolve.setContentsMargins(0, config.S(6), 0, 0)
    lay_fs_resolve.setSpacing(config.S(8))
    lay_fs_resolve.addWidget(win.w_fs_cut)
    lay_fs_resolve.addWidget(win.w_fs_mark)

    # Info row when in Local File mode (toggles are hidden)
    win.w_fs_hidden_info = QWidget()
    win.w_fs_hidden_info.setFixedHeight(config.S(24))
    row_fs_hidden = QHBoxLayout(win.w_fs_hidden_info)
    row_fs_hidden.setContentsMargins(0, 0, 0, 0)
    row_fs_hidden.setSpacing(config.S(6))
    lbl_why_hidden = QLabel(win.txt("lbl_why_options_hidden") if hasattr(win, 'txt') else "Why are some options hidden?")
    lbl_why_hidden.setStyleSheet(
        f"color: #9e9e9e; font-family: '{config.UI_FONT_NAME}'; "
        f"font-size: {config.FS_PX(9.0)}px; font-style: italic; background: transparent; padding: 0;"
    )
    row_fs_hidden.addWidget(lbl_why_hidden)
    info_why = win._create_info_icon("tt_why_silence_options_hidden")
    row_fs_hidden.addWidget(info_why)
    row_fs_hidden.addStretch()

    win.silence_options_area = SilenceOptionsAreaWidget(
        win.w_fs_resolve_group,
        win.w_fs_hidden_info,
        initial_mode=win.current_source_type
    )
    l_fast.addWidget(win.silence_options_area)

    l_fast.addSpacing(config.S(16))

    win.tgl_fs_cut.toggled.connect(lambda c: win.tgl_fs_mark.setChecked(False) if c else None)
    win.tgl_fs_mark.toggled.connect(lambda c: win.tgl_fs_cut.setChecked(False) if c else None)
    win.tgl_fs_cut.toggled.connect(lambda v: win._save_single_pref('fs_cut_mode', v))
    win.tgl_fs_mark.toggled.connect(lambda v: win._save_single_pref('fs_mark_mode', v))

    # ── 4. Run Detection Button ───────────────────────────────────────────────
    btn_row_fs = QHBoxLayout()
    btn_row_fs.setContentsMargins(0, 0, 0, 0)
    btn_row_fs.addStretch()

    win.btn_run_fs = QPushButton(win.txt("btn_run_standalone_silence"))
    win.btn_run_fs.setCursor(Qt.PointingHandCursor)
    win.btn_run_fs.setFixedHeight(config.S(30))
    win.btn_run_fs.setMinimumWidth(config.S(110))
    win.btn_run_fs.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
    win.btn_run_fs.setStyleSheet(f"""
        QPushButton {{
            background-color: {config.BTN_BG}; color: #ffffff;
            font-family: "{config.UI_FONT_NAME}"; font-size: {config.FS_PX(9.5)}px; font-weight: bold;
            border: none; border-radius: {config.S(4)}px; padding: 0 {config.S(14)}px;
        }}
        QPushButton:hover {{ background-color: {config.BTN_ACTIVE}; }}
        QPushButton:pressed {{ background-color: #176e38; }}
    """)
    win.btn_run_fs.clicked.connect(win._on_fast_silence)
    btn_row_fs.addWidget(win.btn_run_fs)
    btn_row_fs.addStretch()

    l_fast.addLayout(btn_row_fs)
    l_fast.addStretch()

    win.welcome_stack.addWidget(p_silence_outer)

    # ── 5. Standalone Synchronization ─────────────────────────────────────────
    if is_standalone:
        p_txt = win.txt("lbl_drop_file_prompt") if hasattr(win, 'txt') else "Drag & drop video or audio file here"
        sub_txt = win.txt("lbl_drop_file_subprompt") if hasattr(win, 'txt') else "or click to browse from disk"
        add_txt = win.txt("btn_add") if hasattr(win, 'txt') else "Add"
        clear_txt = win.txt("btn_clear") if hasattr(win, 'txt') else "Clear"
        queue_txt = win.txt("lbl_queue") if hasattr(win, 'txt') else "Queue"
        win.drop_zone_0.set_texts(p_txt, sub_txt, add_txt=add_txt, clear_txt=clear_txt, queue_txt=queue_txt)
        win.drop_zone_1.set_texts(p_txt, sub_txt, add_txt=add_txt, clear_txt=clear_txt, queue_txt=queue_txt)

        page._apply_source_mode(win.current_source_type)
        page.welcome_root.move(0, page._target_y(0, win.current_source_type))

        def _sync_source(idx: int):
            mode = "file" if idx == 0 else "resolve"
            page.switch_source_animated(mode)

        win.combo_source_0.valueChanged.connect(lambda val: _sync_source(0 if val == opt_file else 1))
        win.combo_source_1.valueChanged.connect(lambda val: _sync_source(0 if val == opt_file else 1))

        # INVARIANT (Point 11): Share probe caches & sync drop zones via link_peer to avoid duplicate ffprobe threads.
        win.drop_zone_0.link_peer(win.drop_zone_1)
    else:
        page.welcome_root.move(0, page._target_y(0, "resolve"))

    page.sync_layout_and_scroll(0, move_root=True)

    # ── 6. Wire Welcome Hub Signals (Note #031 Stage 2) ───────────────────────
    def _get_msgbox_cls():
        from gui.dialogs.msgbox import CustomMsgBox
        return CustomMsgBox

    def _on_hub_media_dropped(files: list):
        page.show_config(source_mode="file", animated=False)
        dz0 = getattr(win, "drop_zone_0", None)
        if dz0 is not None and _is_valid_qobj(dz0) and files:
            dz0.set_files(list(files))

    def _on_hub_import_project(override_path: str = None):
        fn = getattr(win, "_on_import_project", None)
        if not callable(fn):
            return
        if override_path:
            try:
                fn(override_path=override_path)
            except TypeError:
                fn()
        else:
            fn()

    def _on_hub_open_project(project_id: str):
        fn = getattr(win, "open_library_project", None)
        if callable(fn):
            fn(project_id)

    def _on_hub_pin_project(project_id: str, pinned: bool):
        lib = getattr(win, "project_library", None)
        if lib is not None and hasattr(lib, "set_pinned"):
            lib.set_pinned(project_id, bool(pinned))
        page.refresh_hub()

    def _on_hub_rename_project(project_id: str):
        lib = getattr(win, "project_library", None)
        if lib is None or not hasattr(lib, "get_project"):
            return
        entry = lib.get_project(project_id)
        if not entry:
            return
        dlg = ProjectRenameDialog(win, entry.get("display_name", ""), lang=getattr(win, "lang", "en"))
        if dlg.exec() == QDialog.Accepted:
            new_name = dlg.get_new_name()
            if new_name:
                lib.rename_project(project_id, new_name)
                page.refresh_hub()

    def _on_hub_export_copy(project_id: str):
        import shutil
        from engine.bws_project import sanitize_project_filename_stem
        lib = getattr(win, "project_library", None)
        if lib is None or not hasattr(lib, "get_project"):
            return
        entry = lib.get_project(project_id)
        if not entry or not entry.get("bws_path") or not os.path.isfile(entry["bws_path"]):
            return
        stem = sanitize_project_filename_stem(entry.get("display_name", "Project"), default="Project")
        default_dir = os.path.expanduser("~")
        default_path = os.path.join(default_dir, f"BadWords_{stem}.bws")
        dest_path, _ = QFileDialog.getSaveFileName(
            win,
            page._txt_safe("menu_proj_export_copy", "Export .bws copy..."),
            default_path,
            "BadWords Save (*.bws)",
        )
        if not dest_path:
            return
        if not dest_path.lower().endswith(".bws"):
            dest_path += ".bws"
        MsgBox = _get_msgbox_cls()
        try:
            shutil.copy2(entry["bws_path"], dest_path)
            MsgBox(
                win,
                page._txt_safe("msg_success", "Success"),
                page._txt_safe("msg_export_copy_success", "Saved a copy to:\n{path}", path=dest_path),
                page._txt_safe("btn_ok", "OK"),
            ).exec()
        except Exception:
            MsgBox(
                win,
                page._txt_safe("lbl_error", "Error"),
                page._txt_safe("msg_export_copy_failed", "Could not export a copy of this project."),
                page._txt_safe("btn_ok", "OK"),
            ).exec()

    def _on_hub_delete_project(project_id: str):
        lib = getattr(win, "project_library", None)
        if lib is None or not hasattr(lib, "get_project"):
            return
        entry = lib.get_project(project_id)
        if not entry:
            return
        MsgBox = _get_msgbox_cls()
        confirm = MsgBox(
            win,
            page._txt_safe("msg_delete_project_title", "Delete Project"),
            page._txt_safe(
                "msg_delete_project_desc",
                'Delete "{name}" from the project library? This cannot be undone.',
                name=entry.get("display_name", "Project"),
            ),
            page._txt_safe("btn_yes", "Yes"),
            page._txt_safe("btn_no", "No"),
        )
        if confirm.exec() != QDialog.Accepted:
            return
        ok = bool(lib.delete_project(project_id))
        if not ok:
            MsgBox(
                win,
                page._txt_safe("lbl_error", "Error"),
                page._txt_safe("msg_delete_project_failed", "Could not delete this project from disk."),
                page._txt_safe("btn_ok", "OK"),
            ).exec()
            return
        asm_mgr = getattr(win, "autosave_manager", None)
        if asm_mgr is not None and hasattr(asm_mgr, "get_active_project_id"):
            try:
                if asm_mgr.get_active_project_id() == project_id and hasattr(asm_mgr, "clear_active_project"):
                    asm_mgr.clear_active_project()
            except Exception:
                pass
        page.refresh_hub()

    hub = page.welcome_hub
    hub.openResolveConfigRequested.connect(lambda: page.show_config(source_mode="resolve", animated=False))
    hub.openFileConfigRequested.connect(lambda: page.show_config(source_mode="file", animated=False))
    hub.mediaFilesDropped.connect(_on_hub_media_dropped)
    hub.continueProjectRequested.connect(_on_hub_open_project)
    hub.importProjectRequested.connect(lambda: _on_hub_import_project())
    hub.importProjectFileDropped.connect(_on_hub_import_project)
    hub.projectOpenRequested.connect(_on_hub_open_project)
    hub.projectPinRequested.connect(_on_hub_pin_project)
    hub.projectRenameRequested.connect(_on_hub_rename_project)
    hub.projectExportCopyRequested.connect(_on_hub_export_copy)
    hub.projectDeleteRequested.connect(_on_hub_delete_project)

    page.show_hub(animated=False)

    if hasattr(win, '_sync_script_edit_height'):
        QTimer.singleShot(0, win._sync_script_edit_height)

    return page
