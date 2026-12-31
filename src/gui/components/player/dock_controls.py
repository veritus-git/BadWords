#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: dock_controls.py
ROLE: Media Preview Dock UI Controls, Stylesheet & Symmetric Layout Balancer
DESCRIPTION:
Houses _DockResizeHandle, PreviewToggleBtn, QSS stylesheet builder, control bar builder,
and symmetric left/right balancing keeping Play/Pause centered across 75%-200% scales.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QPointF, QSize, Signal, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QPainter, QColor, QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
)

import config
from gui.widgets.buttons import ToggleSwitch, AnimatedPlayerButton, SpeedDropdown
from gui.widgets.sliders import JumpSlider
from .audio_routing import MAX_VOLUME_PCT


class _DockResizeHandle(QWidget):
    """DaVinci Resolve style top vertical splitter bar (highlights green only when pressed/dragged)."""
    height_dragged = Signal(int)
    drag_finished = Signal()
    reset_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("DockResizeHandle")
        self.setFixedHeight(config.S(6))
        self.setCursor(Qt.SplitVCursor)
        self._dragging = False
        self._drag_start_y = 0
        self._anim_val = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)

    def _on_anim_value(self, val) -> None:
        self._anim_val = float(val)
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._drag_start_y = int(event.globalPosition().y())
            self._anim.stop()
            self._anim.setStartValue(self._anim_val)
            self._anim.setEndValue(1.0)
            self._anim.start()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            cur_y = int(event.globalPosition().y())
            dy = self._drag_start_y - cur_y  # Dragging UP increases dock height
            if dy != 0:
                self._drag_start_y = cur_y
                self.height_dragged.emit(dy)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._anim.stop()
            self._anim.setStartValue(self._anim_val)
            self._anim.setEndValue(0.0)
            self._anim.start()
            self.drag_finished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.reset_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        w = self.width()
        h = self.height()
        p.fillRect(0, 0, w, h, QColor("#191919"))
        line_h = 1 + int(round(self._anim_val * 2.0))
        r = int(42 + (30 - 42) * self._anim_val)
        g = int(42 + (215 - 42) * self._anim_val)
        b = int(42 + (96 - 42) * self._anim_val)
        p.fillRect(0, 0, w, line_h, QColor(r, g, b))


class PreviewToggleBtn(QPushButton):
    """Clean minimalist toggle icon button for Timeline, Video, Skip Cuts, Word Bounds, and Snap Magnet."""
    _MODE_TO_VECTOR = {
        "video": "video_preview",
        "timeline": "timeline_preview",
        "skip_cuts": "skip_cuts",
        "word_bounds": "word_bounds",
        "snap": "magnet",
    }

    def __init__(self, mode: str = "timeline", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.mode = mode
        self._hovered = False
        self.setCheckable(True)
        self.setChecked(True)
        self.setFixedSize(config.S(26), config.S(24))
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"""
            QPushButton {{
                background-color: transparent;
                border: none;
                border-radius: {config.S(4)}px;
                padding: 0px;
            }}
            QPushButton:hover {{
                background-color: rgba(255, 255, 255, 0.08);
            }}
        """)
        self._vector_kind = self._MODE_TO_VECTOR.get(mode, "video_preview")

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self.isChecked():
            color = QColor("#2ecc71")
        else:
            color = QColor("#b8b8b8") if self._hovered else QColor("#828282")
        w = float(self.width())
        h = float(self.height())

        from gui.utils import get_vector_pixmap
        dpr = max(2.0, float(self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 2.0))
        sz = max(13, int(round(config.S(15))))
        pm = get_vector_pixmap(self._vector_kind, size=sz, color=color.name(), dpr=dpr)
        if not pm.isNull():
            painter.drawPixmap(QPointF((w - sz) / 2.0, (h - sz) / 2.0), pm)


def build_audio_preview_stylesheet() -> str:
    """Builds the scaled QSS stylesheet for the bottom AudioPreviewWidget dock."""
    return f"""
        QFrame#AudioPreview {{
            background-color: #191919;
            border: none;
        }}
        QWidget#AudioContent {{
            background-color: #191919;
            border: none;
        }}
        QWidget#TabContainer {{
            background: transparent;
            border: none;
        }}
        QWidget#AudioControls {{
            background-color: #191919;
            border-bottom: 1px solid #262626;
        }}
        QWidget#MediaContainer {{
            background-color: #151515;
        }}
        QLabel#TimeLabel {{
            font-family: "{config.UI_FONT_NAME}";
            font-size: {config.FS_PX(9.6)}px;
            font-weight: 500;
            color: #9c9c9c;
        }}
        QFrame#DockPillGroup {{
            background-color: #212121;
            border: 1px solid rgba(255, 255, 255, 0.07);
            border-radius: {config.S(6)}px;
        }}
        QFrame#TimecodePill {{
            background-color: #141414;
            border: 1px solid #2a2a2a;
            border-radius: {config.S(5)}px;
        }}
        QPushButton#DockZoomBtn {{
            background: transparent;
            border: none;
            border-radius: {config.S(4)}px;
            padding: 0px;
        }}
        QPushButton#DockZoomBtn:hover {{
            background-color: rgba(255, 255, 255, 0.09);
        }}
        QPushButton#DockZoomBtn:pressed {{
            background-color: rgba(46, 204, 113, 0.22);
        }}
        QWidget {{
            background: transparent;
        }}
        QPushButton {{
            background: transparent;
            border: none;
            color: #b0b0b0;
            font-weight: 600;
            font-family: "{config.UI_FONT_NAME}";
            font-size: {config.FS_PX(10)}px;
            padding: {config.S(6)}px {config.S(10)}px;
            border-radius: {config.S(6)}px;
        }}
        QPushButton:hover {{
            background: rgba(255, 255, 255, 0.08);
            color: #ffffff;
        }}
        QPushButton:pressed {{
            background: rgba(255, 255, 255, 0.06);
        }}
        QPushButton#PlayBtn {{
            background: transparent;
            border: none;
            border-radius: {config.S(5)}px;
            padding: 0px;
        }}
        QPushButton#PlayBtn:hover {{
            background-color: rgba(255, 255, 255, 0.08);
        }}
        QPushButton#PlayBtn:pressed {{
            background-color: rgba(255, 255, 255, 0.05);
        }}
        QLabel {{
            background: transparent;
            border: none;
            color: #b0b0b0;
            font-family: "{config.UI_FONT_NAME}";
            font-size: {config.FS_PX(9.5)}px;
        }}
        QComboBox {{
            background: rgba(255, 255, 255, 0.06);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: {config.S(6)}px;
            color: #d0d0d0;
            padding: {config.S(4)}px {config.S(10)}px;
            font-family: "{config.UI_FONT_NAME}";
            font-size: {config.FS_PX(9)}px;
        }}
        QComboBox:hover {{
            border: 1px solid rgba(255, 255, 255, 0.15);
        }}
        QComboBox::drop-down {{
            border: none;
            width: 0px;
        }}
        QSlider::groove:horizontal {{
            height: {config.S(4)}px;
            background: rgba(255, 255, 255, 0.10);
            border-radius: {config.S(2)}px;
        }}
        QSlider::handle:horizontal {{
            background: #d0d0d0;
            width: {config.S(10)}px;
            margin: -{config.S(3)}px 0px;
            border-radius: {config.S(5)}px;
            border: 0px solid transparent;
        }}
        QSlider::handle:horizontal:hover {{
            background: #ffffff;
        }}
        QLabel#TimecodeLabel {{
            font-family: "{config.UI_FONT_NAME}";
            font-size: {config.FS_PX(10.0)}px;
            font-weight: 600;
            color: #ffffff;
        }}
        QLabel#StatusLabel {{
            color: #666666;
            font-style: italic;
            font-size: {config.FS_PX(9)}px;
        }}
    """


def balance_controls_sides(
    ctrl,
    c_lay,
    l_w,
    r_w,
    c_w,
    l_lay,
    r_lay,
    lbl_c=None,
) -> None:
    """
    Balances left and right control containers symmetrically so Play/Pause and the seekbar
    stay centered across 75%-200% scales and narrower widths (e.g. 1280px), while
    preventing clipping on tight viewports.
    """
    if not all((ctrl, c_lay, l_w, r_w, c_w, l_lay, r_lay)):
        return

    avail = int(ctrl.contentsRect().width() - 2 * c_lay.spacing())
    if avail <= 0:
        return

    if lbl_c is not None and not lbl_c.isVisible():
        lbl_c.setVisible(True)

    l_nat = int(l_lay.minimumSize().width())
    r_nat = int(r_lay.minimumSize().width())
    center_min = config.S(150)
    sym_w = max(l_nat, r_nat)

    if avail < 2 * sym_w + center_min and lbl_c is not None and l_nat > r_nat:
        lbl_c.setVisible(False)
        l_lay.activate()
        l_nat = int(l_lay.minimumSize().width())
        sym_w = max(l_nat, r_nat)

    if avail >= 2 * sym_w + center_min:
        l_w.setMinimumWidth(sym_w)
        r_w.setMinimumWidth(sym_w)
        c_w.setMaximumWidth(min(config.S(640), max(center_min, avail - 2 * sym_w)))
    else:
        l_w.setMinimumWidth(0)
        r_w.setMinimumWidth(0)
        if lbl_c is not None and lbl_c.isVisible() and avail < l_nat + r_nat + center_min:
            lbl_c.setVisible(False)
            l_lay.activate()
            l_nat = int(l_lay.minimumSize().width())
        c_w.setMaximumWidth(min(config.S(640), max(center_min, avail - l_nat - r_nat)))


def build_dock_controls(dock, prefs: dict) -> int:
    """
    Constructs the bottom preview control row (Left | Center | Right) and attaches all
    control widgets directly onto `dock`. Returns the clamped saved volume percentage.
    """
    from gui.utils import get_vector_icon, localize_shortcut_text

    mw = dock.main_window
    _txt = mw.txt if (mw and hasattr(mw, "txt")) else (lambda k, d="": d or k)

    dock.controls_widget = QWidget()
    dock.controls_widget.setObjectName("AudioControls")
    dock.controls_widget.setFixedHeight(config.S(58))
    controls_layout = QHBoxLayout(dock.controls_widget)
    controls_layout.setContentsMargins(config.S(12), config.S(2), config.S(12), config.S(6))
    controls_layout.setSpacing(config.S(10))
    dock._controls_layout = controls_layout

    # --- Left Section: Timecode Pill + Keep Centered + Editing Tools Pill ---
    left_widget = QWidget()
    left_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    dock._left_controls_widget = left_widget
    left_layout = QHBoxLayout(left_widget)
    left_layout.setContentsMargins(0, 0, 0, 0)
    left_layout.setSpacing(config.S(8))
    dock._left_controls_layout = left_layout

    tc_pill = QFrame(left_widget)
    tc_pill.setObjectName("TimecodePill")
    tc_pill.setFixedHeight(config.S(28))
    tc_pill_lay = QHBoxLayout(tc_pill)
    tc_pill_lay.setContentsMargins(config.S(8), config.S(2), config.S(8), config.S(2))
    tc_pill_lay.setSpacing(0)

    dock.lbl_timecode = QLabel("01:00:00:00", tc_pill)
    dock.lbl_timecode.setObjectName("TimecodeLabel")
    dock.lbl_timecode.setAlignment(Qt.AlignCenter)
    tc_font = config.make_font(config.UI_FONT_NAME, 10.0, bold=True)
    tc_w = max(config.S(84), QFontMetrics(tc_font).horizontalAdvance("00:00:00:00") + config.S(10))
    dock.lbl_timecode.setFixedWidth(tc_w)
    tc_pill_lay.addWidget(dock.lbl_timecode)
    left_layout.addWidget(tc_pill, 0, Qt.AlignVCenter)

    keep_centered_pref = bool(prefs.get("preview_keep_centered", True))
    dock.tgl_centered = ToggleSwitch(parent=dock)
    dock.tgl_centered.setChecked(keep_centered_pref, animated=False)
    dock.tgl_centered.toggled.connect(dock._on_tgl_centered_changed)
    left_layout.addWidget(dock.tgl_centered, 0, Qt.AlignVCenter)

    dock.lbl_centered = QLabel(_txt("msg_keep_centered", "Keep centered") if mw else "Keep centered")
    dock.lbl_centered.setStyleSheet(f"color: #b0b0b0; font-size: {config.FS_PX(8.8)}px;")
    left_layout.addWidget(dock.lbl_centered, 0, Qt.AlignVCenter)

    tools_pill = QFrame(left_widget)
    tools_pill.setObjectName("DockPillGroup")
    tools_pill.setFixedHeight(config.S(28))
    tools_lay = QHBoxLayout(tools_pill)
    tools_lay.setContentsMargins(config.S(3), config.S(2), config.S(3), config.S(2))
    tools_lay.setSpacing(config.S(2))

    dock.btn_skip_cuts = PreviewToggleBtn("skip_cuts", parent=tools_pill)
    skip_cuts_pref = bool(prefs.get("preview_skip_cuts", False))
    dock.skip_cuts = skip_cuts_pref
    dock.btn_skip_cuts.setChecked(skip_cuts_pref)
    dock.btn_skip_cuts.setToolTip(_txt("tt_skip_cuts", "Skip cut sections during playback") if mw else "Skip cut sections during playback")
    dock.btn_skip_cuts.clicked.connect(dock.toggle_skip_cuts)
    tools_lay.addWidget(dock.btn_skip_cuts)

    dock.btn_word_bounds = PreviewToggleBtn("word_bounds", parent=tools_pill)
    word_bounds_pref = bool(prefs.get("show_word_bounds", prefs.get("exp_show_word_bounds", True)))
    dock.show_word_bounds = word_bounds_pref
    dock.btn_word_bounds.setChecked(word_bounds_pref)
    dock.btn_word_bounds.setToolTip(
        _txt("tt_toggle_word_bounds", "Show word boundaries on zoomed waveform")
        if mw else "Show word boundaries on zoomed waveform"
    )
    dock.btn_word_bounds.clicked.connect(dock.toggle_word_bounds)
    tools_lay.addWidget(dock.btn_word_bounds)

    dock.btn_snap_magnet = PreviewToggleBtn("snap", parent=tools_pill)
    snap_pref = bool(prefs.get("timeline_snap_enabled", True))
    dock.snap_enabled = snap_pref
    dock.btn_snap_magnet.setChecked(snap_pref)
    dock.btn_snap_magnet.setToolTip(
        _txt("tt_toggle_snap", "Toggle Magnetic Snapping (N)")
        if mw else "Toggle Magnetic Snapping (N)"
    )
    dock.btn_snap_magnet.clicked.connect(dock.toggle_snap)
    tools_lay.addWidget(dock.btn_snap_magnet)

    left_layout.addWidget(tools_pill, 0, Qt.AlignVCenter)
    left_layout.addStretch(1)

    # --- Center Section: Compact Transport + Wide Spotify Seekbar with Final Duration Clock ---
    center_widget = QWidget()
    center_widget.setMinimumWidth(config.S(150))
    center_widget.setMaximumWidth(config.S(640))
    center_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    dock._center_controls_widget = center_widget
    center_layout = QVBoxLayout(center_widget)
    center_layout.setContentsMargins(0, 0, 0, config.S(3))
    center_layout.setSpacing(config.S(3))

    play_layout = QHBoxLayout()
    play_layout.setContentsMargins(0, 0, 0, 0)
    play_layout.setSpacing(config.S(8))
    play_layout.setAlignment(Qt.AlignCenter)

    dock.btn_prev = AnimatedPlayerButton("player-backward.png", button_size=config.S(26), icon_size=config.S(12))
    dock.btn_play = AnimatedPlayerButton(
        "player_play",
        button_size=config.S(28),
        icon_size=config.S(16),
        is_circle=False,
    )
    dock.btn_play.setObjectName("PlayBtn")
    dock.btn_next = AnimatedPlayerButton("player-forward.png", button_size=config.S(26), icon_size=config.S(12))

    play_layout.addWidget(dock.btn_prev)
    play_layout.addWidget(dock.btn_play)
    play_layout.addWidget(dock.btn_next)

    seek_layout = QHBoxLayout()
    seek_layout.setContentsMargins(0, 0, 0, 0)
    seek_layout.setSpacing(config.S(8))
    seek_layout.setAlignment(Qt.AlignVCenter)

    time_font = config.make_font(config.UI_FONT_NAME, 9.6)
    time_w = max(config.S(38), QFontMetrics(time_font).horizontalAdvance("00:00") + config.S(6))

    dock.lbl_time_curr = QLabel("0:00", center_widget)
    dock.lbl_time_curr.setObjectName("TimeLabel")
    dock.lbl_time_curr.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    dock.lbl_time_curr.setFixedWidth(time_w)
    seek_layout.addWidget(dock.lbl_time_curr)

    if dock.slider_seek is None:
        from gui.widgets.sliders import SlimAudioSeekBar
        dock.slider_seek = SlimAudioSeekBar(Qt.Horizontal, parent=center_widget)
        dock.slider_seek.sliderPressed.connect(dock._on_seek_pressed)
        dock.slider_seek.sliderReleased.connect(dock._on_seek_released)
        dock.slider_seek.sliderMoved.connect(dock._on_seek_moved)
        if mw is not None and getattr(mw, "slider_seek", None) is None:
            mw.slider_seek = dock.slider_seek
    if isinstance(dock.slider_seek, QWidget):
        dock.slider_seek.setParent(center_widget)
        dock.slider_seek.setFixedHeight(config.S(12))
        dock.slider_seek.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        dock.slider_seek.show()
        seek_layout.addWidget(dock.slider_seek, 1)

    dock.lbl_time_total = QLabel("0:00", center_widget)
    dock.lbl_time_total.setObjectName("TimeLabel")
    dock.lbl_time_total.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    dock.lbl_time_total.setFixedWidth(time_w)
    seek_layout.addWidget(dock.lbl_time_total)

    center_layout.addLayout(play_layout)
    center_layout.addLayout(seek_layout)

    # --- Right Section: Zoom Pill + View Toggles Pill + Speed + Volume (0-150%) ---
    right_widget = QWidget()
    right_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    dock._right_controls_widget = right_widget
    right_layout = QHBoxLayout(right_widget)
    right_layout.setContentsMargins(0, 0, 0, 0)
    right_layout.setSpacing(config.S(8))
    dock._right_controls_layout = right_layout
    right_layout.addStretch(1)

    zoom_pill = QFrame(right_widget)
    zoom_pill.setObjectName("DockPillGroup")
    zoom_pill.setFixedHeight(config.S(28))
    zoom_lay = QHBoxLayout(zoom_pill)
    zoom_lay.setContentsMargins(config.S(3), config.S(2), config.S(3), config.S(2))
    zoom_lay.setSpacing(config.S(2))

    dock.btn_zoom_out = QPushButton("", zoom_pill)
    dock.btn_zoom_out.setObjectName("DockZoomBtn")
    dock.btn_zoom_out.setCursor(Qt.PointingHandCursor)
    dock.btn_zoom_out.setFixedSize(config.S(24), config.S(22))
    dock.btn_zoom_out.setIcon(get_vector_icon("minus", size=config.S(13), color="#c8c8c8"))
    dock.btn_zoom_out.setIconSize(QSize(config.S(13), config.S(13)))
    dock.btn_zoom_out.setToolTip(localize_shortcut_text(
        _txt("tt_zoom_out", "Zoom Out (Ctrl + -)") if mw else "Zoom Out (Ctrl + -)"
    ))
    zoom_lay.addWidget(dock.btn_zoom_out)

    dock.btn_zoom_fit = QPushButton("", zoom_pill)
    dock.btn_zoom_fit.setObjectName("DockZoomBtn")
    dock.btn_zoom_fit.setCursor(Qt.PointingHandCursor)
    dock.btn_zoom_fit.setFixedSize(config.S(26), config.S(22))
    dock.btn_zoom_fit.setIcon(get_vector_icon("fit_timeline", size=config.S(14), color="#c8c8c8"))
    dock.btn_zoom_fit.setIconSize(QSize(config.S(14), config.S(14)))
    dock.btn_zoom_fit.setToolTip(localize_shortcut_text(
        _txt("tt_zoom_fit", "Fit Timeline (Shift + Z)") if mw else "Fit Timeline (Shift + Z)"
    ))
    zoom_lay.addWidget(dock.btn_zoom_fit)

    dock.btn_zoom_in = QPushButton("", zoom_pill)
    dock.btn_zoom_in.setObjectName("DockZoomBtn")
    dock.btn_zoom_in.setCursor(Qt.PointingHandCursor)
    dock.btn_zoom_in.setFixedSize(config.S(24), config.S(22))
    dock.btn_zoom_in.setIcon(get_vector_icon("plus", size=config.S(13), color="#c8c8c8"))
    dock.btn_zoom_in.setIconSize(QSize(config.S(13), config.S(13)))
    dock.btn_zoom_in.setToolTip(localize_shortcut_text(
        _txt("tt_zoom_in", "Zoom In (Alt + Wheel / Ctrl + =)") if mw else "Zoom In (Alt + Wheel)"
    ))
    zoom_lay.addWidget(dock.btn_zoom_in)
    right_layout.addWidget(zoom_pill, 0, Qt.AlignVCenter)

    view_pill = QFrame(right_widget)
    view_pill.setObjectName("DockPillGroup")
    view_pill.setFixedHeight(config.S(28))
    view_lay = QHBoxLayout(view_pill)
    view_lay.setContentsMargins(config.S(3), config.S(2), config.S(3), config.S(2))
    view_lay.setSpacing(config.S(2))

    dock.btn_toggle_video = PreviewToggleBtn("video", parent=view_pill)
    dock.btn_toggle_video.setChecked(dock.show_video)
    dock.btn_toggle_video.setToolTip(_txt("tt_toggle_video", "Toggle Video Preview") if mw else "Toggle Video Preview")
    dock.btn_toggle_video.clicked.connect(dock.toggle_video_preview)
    view_lay.addWidget(dock.btn_toggle_video)

    dock.btn_toggle_timeline = PreviewToggleBtn("timeline", parent=view_pill)
    dock.btn_toggle_timeline.setChecked(dock.show_timeline)
    dock.btn_toggle_timeline.setToolTip(_txt("tt_toggle_timeline", "Toggle Timeline Preview") if mw else "Toggle Timeline Preview")
    dock.btn_toggle_timeline.clicked.connect(dock.toggle_timeline_preview)
    view_lay.addWidget(dock.btn_toggle_timeline)

    right_layout.addWidget(view_pill, 0, Qt.AlignVCenter)

    dock.cb_speed = SpeedDropdown()
    dock.cb_speed.addItems(["0.5x", "0.75x", "1.0x", "1.25x", "1.5x", "2.0x", "3.0x"])
    dock.cb_speed.setCurrentText("1.0x")
    dock.cb_speed.setFixedWidth(config.S(56))
    right_layout.addWidget(dock.cb_speed, 0, Qt.AlignVCenter)

    dock.lbl_vol_icon = QLabel()
    dock.lbl_vol_icon.setFixedSize(config.S(18), config.S(18))
    dock.lbl_vol_icon.setAlignment(Qt.AlignCenter)
    right_layout.addWidget(dock.lbl_vol_icon, 0, Qt.AlignVCenter)

    try:
        saved_vol = max(0, min(MAX_VOLUME_PCT, int(prefs.get("preview_audio_volume", 100))))
    except Exception:
        saved_vol = 100
    dock.slider_vol = JumpSlider(Qt.Horizontal)
    dock.slider_vol.setRange(0, MAX_VOLUME_PCT)
    dock.slider_vol.setValue(saved_vol)
    dock.slider_vol.set_center_mark_ratio(100.0 / float(MAX_VOLUME_PCT))
    dock.slider_vol.setFixedWidth(config.S(72))
    dock.slider_vol.installEventFilter(dock)
    right_layout.addWidget(dock.slider_vol, 0, Qt.AlignVCenter)

    controls_layout.addWidget(left_widget, 1)
    controls_layout.addWidget(center_widget, 2)
    controls_layout.addWidget(right_widget, 1)

    dock.content_layout.addWidget(dock.controls_widget)
    return saved_vol
