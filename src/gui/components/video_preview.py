#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: video_preview.py
ROLE: GUI Component
DESCRIPTION:
16:9 Video playback preview container rendered via pure-Qt QVideoSink + QPainter.
Avoids QVideoWidget native child-window surfaces that punch transparent holes through
frameless windows on Linux Wayland/X11, Windows, and macOS while providing crisp
rounded corners, aspect-ratio preservation, and opaque #0c0c0c backing at all times.
"""

from __future__ import annotations

from typing import Optional
from PySide6.QtCore import Qt, QSize, QTimer, QRectF, Signal
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QSizePolicy, QWidget,
    QProgressBar, QPushButton,
)
from PySide6.QtGui import QPainter, QPainterPath, QColor, QPen, QImage, QCursor
from PySide6.QtMultimedia import QVideoSink

import config


class _VideoCanvasWidget(QWidget):
    """
    Pure-Qt opaque video canvas backed by QVideoSink.
    Never creates a native OS child window (WA_NativeWindow), eliminating
    window punch-through / transparent hole glitches when toggled or loading.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._frame_image: Optional[QImage] = None
        self._accept_next_hidden_frame: bool = False
        self._sink: Optional[QVideoSink] = None
        try:
            self._sink = QVideoSink(self)
            self._sink.videoFrameChanged.connect(self._on_frame_changed)
        except Exception as e:
            from osdoc import log_warn
            log_warn(f"_VideoCanvasWidget could not initialize QVideoSink ({e}); continuing without video sink.")
            self._sink = None

    @property
    def video_sink(self) -> Optional[QVideoSink]:
        return self._sink

    def clear_frame(self) -> None:
        if self._frame_image is not None:
            self._frame_image = None
            self.update()

    def prime_next_frame(self) -> None:
        """Allows capturing a single initial frame even if visibility settles milliseconds later."""
        self._accept_next_hidden_frame = True

    def _on_frame_changed(self, frame) -> None:
        try:
            if not self.isVisible():
                if not self._accept_next_hidden_frame:
                    return
            if frame is None or not frame.isValid():
                return
            img = frame.toImage()
            if not img.isNull():
                self._frame_image = img
                self._accept_next_hidden_frame = False
                self.update()
        except Exception:
            pass

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        radius = float(config.S(5))
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        # Always paint an opaque #0c0c0c backdrop so the area never shows through
        p.fillRect(rect, QColor("#0c0c0c"))
        p.setClipPath(clip_path)

        img = self._frame_image
        if img is not None and not img.isNull() and img.width() > 0 and img.height() > 0:
            w = float(self.width())
            h = float(self.height())
            iw = float(img.width())
            ih = float(img.height())
            scale = min(w / iw, h / ih)
            dw = iw * scale
            dh = ih * scale
            dx = (w - dw) * 0.5
            dy = (h - dh) * 0.5
            p.drawImage(QRectF(dx, dy, dw, dh), img)

        p.end()


class _VectorSpinner(QWidget):
    """Compact rotating vector arc matching TopStatusIsland style (zero emojis)."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._angle = 0.0
        sz = max(12, config.S(14))
        self.setFixedSize(sz, sz)
        self.setStyleSheet("background: transparent; border: none;")

    def advance(self, interval_ms: int) -> None:
        self._angle = (self._angle + 360.0 * (max(1, interval_ms) / 1000.0)) % 360.0
        self.update()

    def reset(self) -> None:
        self._angle = 0.0
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        r = max(3.0, min(w, h) * 0.5 - float(config.S(1.8)))
        p.translate(w * 0.5, h * 0.5)
        p.rotate(self._angle)
        pen = QPen(QColor("#23a559"), max(1.2, float(config.S(1.6))), Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(QRectF(-r, -r, r * 2.0, r * 2.0), 0, 270 * 16)
        p.end()


class VideoLoadingWidget(QWidget):
    """
    Interactive proxy render status panel inside VideoPreviewWidget.
    Supports three states:
      1) initializing: spinner + status text + Cancel button
      2) progress: unified 0-100% bar + percentage label + Cancel button
      3) cancelled: cancelled message + Retry render button (stays visible)
    """
    cancel_requested = Signal()
    retry_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        self._state = "initializing"
        self._progress_pct = 0

        # VSync-paced timer for vector spinner animation
        from gui.vsync import subscribe_timer
        self._timer = QTimer(self)
        subscribe_timer(self._timer)
        self._timer.timeout.connect(self._on_tick)

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet("background: transparent; border: none;")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(config.S(12), config.S(8), config.S(12), config.S(8))
        outer.setSpacing(0)
        outer.setAlignment(Qt.AlignCenter)

        # Compact elevated BadWords-styled status card inside the #0c0c0c video monitor
        self._card = QFrame(self)
        self._card.setObjectName("ProxyStatusCard")
        self._card.setMinimumWidth(config.S(184))
        self._card.setMaximumWidth(config.S(276))
        self._card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._card.setStyleSheet(
            f"QFrame#ProxyStatusCard {{ "
            f"background-color: #141414; "
            f"border: 1px solid #262626; "
            f"border-radius: {config.S(8)}px; "
            f"}}"
        )
        card_lay = QVBoxLayout(self._card)
        card_lay.setContentsMargins(config.S(14), config.S(11), config.S(14), config.S(11))
        card_lay.setSpacing(config.S(8))

        # Row 1: Spinner + Status text + right-aligned tabular % badge
        row_top = QHBoxLayout()
        row_top.setContentsMargins(0, 0, 0, 0)
        row_top.setSpacing(config.S(7))

        self._spinner = _VectorSpinner(self._card)
        row_top.addWidget(self._spinner, 0, Qt.AlignVCenter)

        self.lbl_status = QLabel(self._card)
        self.lbl_status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(
            f"color: #d8d8d8; font-family: '{config.UI_FONT_NAME}'; font-weight: 500; "
            f"font-size: {config.FS_PX(8.4)}px; background: transparent; border: none;"
        )
        row_top.addWidget(self.lbl_status, 1, Qt.AlignVCenter)

        self.lbl_pct = QLabel("0%", self._card)
        self.lbl_pct.setAlignment(Qt.AlignCenter)
        self.lbl_pct.setStyleSheet(
            f"color: #36d27a; background-color: rgba(35, 165, 89, 0.14); "
            f"border: 1px solid rgba(35, 165, 89, 0.34); "
            f"border-radius: {config.S(4)}px; padding: {config.S(1)}px {config.S(6)}px; "
            f"font-family: '{config.UI_FONT_NAME}'; font-weight: 700; "
            f"font-size: {config.FS_PX(8.0)}px;"
        )
        self.lbl_pct.hide()
        row_top.addWidget(self.lbl_pct, 0, Qt.AlignVCenter)
        card_lay.addLayout(row_top)

        # Row 2: Full-width sleek rounded 0-100% progress track with emerald gradient chunk
        self.progress_bar = QProgressBar(self._card)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(max(5, config.S(6)))
        self.progress_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ "
            f"background-color: #1f1f1f; border: 1px solid #2b2b2b; "
            f"border-radius: {config.S(3)}px; "
            f"}}"
            f"QProgressBar::chunk {{ "
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1e9c50, stop:1 #2fd072); "
            f"border-radius: {config.S(2)}px; "
            f"}}"
        )
        self.progress_bar.hide()
        card_lay.addWidget(self.progress_bar)

        # Row 3: Refined Cancel / Retry pill buttons
        row_btn = QHBoxLayout()
        row_btn.setContentsMargins(0, config.S(2), 0, 0)
        row_btn.setSpacing(config.S(6))
        row_btn.setAlignment(Qt.AlignCenter)

        self.btn_cancel = QPushButton(self._tr("btn_cancel", "Cancel"), self._card)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.setStyleSheet(
            f"QPushButton {{ background-color: #1d1d1d; color: #bdbdbd; border: 1px solid #303030; "
            f"border-radius: {config.S(5)}px; padding: {config.S(4)}px {config.S(14)}px; "
            f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(8.0)}px; font-weight: 500; }}"
            f"QPushButton:hover {{ background-color: #272727; color: #f0f0f0; border-color: #454545; }}"
            f"QPushButton:pressed {{ background-color: #181818; }}"
        )
        self.btn_cancel.clicked.connect(self.cancel_requested.emit)
        row_btn.addWidget(self.btn_cancel)

        self.btn_retry = QPushButton(self._tr("btn_retry_proxy_render", "Retry render"), self._card)
        self.btn_retry.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_retry.setStyleSheet(
            f"QPushButton {{ background-color: #23a559; color: #ffffff; border: 1px solid #2ab866; "
            f"border-radius: {config.S(5)}px; padding: {config.S(4)}px {config.S(15)}px; "
            f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(8.1)}px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: #28b863; border-color: #36d27a; }}"
            f"QPushButton:pressed {{ background-color: #1c8a4a; }}"
        )
        self.btn_retry.clicked.connect(self.retry_requested.emit)
        self.btn_retry.hide()
        row_btn.addWidget(self.btn_retry)

        card_lay.addLayout(row_btn)
        outer.addWidget(self._card, 0, Qt.AlignCenter)

    def _tr(self, key: str, default: str) -> str:
        try:
            # INVARIANT (#023): Import _txt from gui.utils (gui.i18n does not exist) so
            # Cancel/Retry buttons and loading/hint labels respect the active UI language.
            from gui.utils import _txt
            w = self.window()
            lang = (
                getattr(w, "lang", None)
                or getattr(getattr(w, "engine", None), "current_lang", None)
                or "en"
            )
            return _txt(lang, key, default=default)
        except Exception:
            return default

    def retranslate_buttons(self) -> None:
        self.btn_cancel.setText(self._tr("btn_cancel", "Cancel"))
        if self._state == "cancelled":
            self.btn_retry.setText(self._tr("btn_retry_proxy_render", "Retry render"))

    def set_text(self, text: str):
        self._text = str(text or "").strip()
        self.lbl_status.setText(self._text)
        self.update()

    def start(self, text: str = ""):
        self._state = "initializing"
        self._progress_pct = 0
        self.retranslate_buttons()
        init_txt = str(text or "").strip() or self._tr("msg_proxy_initializing", "Initializing render...")
        self.set_text(init_txt)
        self.lbl_status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._spinner.reset()
        self._spinner.show()
        self.progress_bar.setValue(0)
        self.progress_bar.hide()
        self.lbl_pct.hide()
        self.btn_retry.hide()
        self.btn_cancel.show()
        if not self._timer.isActive():
            self._timer.start()
        self.show()

    def set_progress(self, pct: int, text: str = None):
        self._state = "progress"
        clamped = max(0, min(100, int(pct)))
        self._progress_pct = clamped
        self.retranslate_buttons()
        if text is not None:
            self.set_text(text)
        elif not self._text or self._text == self._tr("msg_proxy_initializing", "Initializing render..."):
            self.set_text(self._tr("lbl_generating_preview", "Generating preview..."))
        self.lbl_status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._spinner.show()
        self.progress_bar.setValue(clamped)
        self.progress_bar.show()
        self.lbl_pct.setText(f"{clamped}%")
        self.lbl_pct.show()
        self.btn_retry.hide()
        self.btn_cancel.show()
        if not self._timer.isActive():
            self._timer.start()
        self.show()

    def show_cancelled(self, text: str = None, retry_text: str = None):
        self._state = "cancelled"
        if self._timer.isActive():
            self._timer.stop()
        self.lbl_status.setAlignment(Qt.AlignCenter)
        self._spinner.hide()
        self.progress_bar.hide()
        self.lbl_pct.hide()
        self.btn_cancel.hide()
        self.set_text(text or self._tr("msg_proxy_cancelled", "Proxy render cancelled."))
        self.btn_retry.setText(retry_text or self._tr("btn_retry_proxy_render", "Retry render"))
        self.btn_retry.show()
        self.show()

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()
        self.hide()

    def _on_tick(self):
        if self.isVisible() and self._state in ("initializing", "progress"):
            self._spinner.advance(self._timer.interval())


class VideoPreviewWidget(QFrame):
    """
    Video playback monitor container for talking-head and timeline footage.
    Embedded in the bottom dock alongside the Timeline Preview ribbon.
    """
    open_proxy_settings_requested = Signal()
    proxy_cancel_requested = Signal()
    proxy_retry_requested = Signal()
    enable_file_proxy_requested = Signal()
    file_proxy_hint_dismissed = Signal()

    def __init__(self, parent: Optional[QFrame] = None):
        super().__init__(parent)
        self._proxy_cancelled = False
        self.setObjectName("VideoPreviewWidget")
        self.setStyleSheet(f"""
            QFrame#VideoPreviewWidget {{
                background-color: #0c0c0c;
                border: 1px solid #242424;
                border-radius: {config.S(6)}px;
            }}
        """)
        self.setMinimumHeight(config.S(90))
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.video_widget: Optional[_VideoCanvasWidget] = None
        self.video_sink: Optional[QVideoSink] = None
        try:
            self.video_widget = _VideoCanvasWidget(self)
            self.video_sink = self.video_widget.video_sink
            layout.addWidget(self.video_widget)
        except Exception as e:
            from osdoc import log_warn
            log_warn(f"VideoPreviewWidget could not initialize video canvas ({e}); continuing without video surface.")
            self.video_widget = None
            self.video_sink = None

        self.loading_widget = VideoLoadingWidget(self)
        self.loading_widget.cancel_requested.connect(self.proxy_cancel_requested.emit)
        self.loading_widget.retry_requested.connect(self.proxy_retry_requested.emit)
        self.loading_widget.hide()
        layout.addWidget(self.loading_widget)

        self.lbl_placeholder = QLabel(self)
        self.lbl_placeholder.setAlignment(Qt.AlignCenter)
        self.lbl_placeholder.setStyleSheet(f"color: #4a4a4a; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(8.5)}px; font-style: italic; background: transparent; border: none;")
        self.lbl_placeholder.setText(self._tr("lbl_video_preview", "Video Preview"))
        self.lbl_placeholder.setVisible(self.video_sink is None)
        layout.addWidget(self.lbl_placeholder)

        # Resolve proxy-disabled info banner with BadWords green direct link to Settings
        self.proxy_disabled_banner = QWidget(self)
        self.proxy_disabled_banner.setObjectName("ResolveProxyDisabledBanner")
        self.proxy_disabled_banner.setStyleSheet("background: transparent; border: none;")
        _b_lay = QVBoxLayout(self.proxy_disabled_banner)
        _b_lay.setContentsMargins(config.S(10), config.S(8), config.S(10), config.S(8))
        _b_lay.setSpacing(config.S(4))
        _b_lay.setAlignment(Qt.AlignCenter)

        self.lbl_proxy_disabled_info = QLabel(self.proxy_disabled_banner)
        self.lbl_proxy_disabled_info.setAlignment(Qt.AlignCenter)
        self.lbl_proxy_disabled_info.setWordWrap(True)
        self.lbl_proxy_disabled_info.setStyleSheet(
            f"color: #8f8f8f; font-family: '{config.UI_FONT_NAME}'; "
            f"font-size: {config.FS_PX(8.2)}px; background: transparent; border: none;"
        )
        _b_lay.addWidget(self.lbl_proxy_disabled_info)

        self.lbl_proxy_settings_link = QLabel(self.proxy_disabled_banner)
        self.lbl_proxy_settings_link.setAlignment(Qt.AlignCenter)
        self.lbl_proxy_settings_link.setTextFormat(Qt.RichText)
        self.lbl_proxy_settings_link.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
        self.lbl_proxy_settings_link.setOpenExternalLinks(False)
        self.lbl_proxy_settings_link.setCursor(QCursor(Qt.PointingHandCursor))
        self.lbl_proxy_settings_link.setStyleSheet(
            f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(8.5)}px; "
            f"font-weight: 600; background: transparent; border: none;"
        )
        self.lbl_proxy_settings_link.linkActivated.connect(lambda _href: self.open_proxy_settings_requested.emit())
        _b_lay.addWidget(self.lbl_proxy_settings_link)

        self.proxy_disabled_banner.hide()
        layout.addWidget(self.proxy_disabled_banner)

        # Decision 1A: Subtle hint bar for local >1080p files when file_mode_proxy_enabled is False
        self.file_proxy_hint_bar = QFrame(self)
        self.file_proxy_hint_bar.setObjectName("FileProxyHintBar")
        self.file_proxy_hint_bar.setStyleSheet(
            f"QFrame#FileProxyHintBar {{ background-color: #141414; border-top: 1px solid #262626; "
            f"border-bottom-left-radius: {config.S(5)}px; border-bottom-right-radius: {config.S(5)}px; }}"
        )
        _fh_lay = QHBoxLayout(self.file_proxy_hint_bar)
        _fh_lay.setContentsMargins(config.S(8), config.S(4), config.S(8), config.S(4))
        _fh_lay.setSpacing(config.S(6))

        self.lbl_file_proxy_hint = QLabel(self.file_proxy_hint_bar)
        self.lbl_file_proxy_hint.setStyleSheet(
            f"color: #9e9e9e; font-family: '{config.UI_FONT_NAME}'; "
            f"font-size: {config.FS_PX(7.6)}px; background: transparent; border: none;"
        )
        _fh_lay.addWidget(self.lbl_file_proxy_hint, 1)

        self.btn_enable_file_proxy = QPushButton(self.file_proxy_hint_bar)
        self.btn_enable_file_proxy.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_enable_file_proxy.setStyleSheet(
            f"QPushButton {{ background-color: #173a25; color: #36d27a; border: 1px solid #23a559; "
            f"border-radius: {config.S(3)}px; padding: {config.S(2)}px {config.S(7)}px; "
            f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(7.6)}px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: #1f4f32; color: #ffffff; }}"
        )
        self.btn_enable_file_proxy.clicked.connect(self.enable_file_proxy_requested.emit)
        _fh_lay.addWidget(self.btn_enable_file_proxy, 0)

        self.btn_hide_file_proxy_hint = QPushButton(self.file_proxy_hint_bar)
        self.btn_hide_file_proxy_hint.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_hide_file_proxy_hint.setStyleSheet(
            f"QPushButton {{ background-color: transparent; color: #7a7a7a; border: 1px solid #2d2d2d; "
            f"border-radius: {config.S(3)}px; padding: {config.S(2)}px {config.S(6)}px; "
            f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(7.5)}px; }}"
            f"QPushButton:hover {{ color: #d0d0d0; border-color: #444444; }}"
        )
        self.btn_hide_file_proxy_hint.clicked.connect(self._on_hide_file_proxy_hint)
        _fh_lay.addWidget(self.btn_hide_file_proxy_hint, 0)

        self.file_proxy_hint_bar.hide()
        layout.addWidget(self.file_proxy_hint_bar)

    def _on_hide_file_proxy_hint(self) -> None:
        self.file_proxy_hint_bar.hide()
        self.file_proxy_hint_dismissed.emit()

    def is_cancelled_state(self) -> bool:
        return bool(self._proxy_cancelled)

    def show_file_proxy_hint(self, show: bool = True, resolution: str = "360p") -> None:
        if show and not self._proxy_cancelled and not self.loading_widget.isVisible() and not self.proxy_disabled_banner.isVisible():
            res_lbl = str(resolution or "360p").strip().lower()
            self.lbl_file_proxy_hint.setText(
                self._tr("msg_file_proxy_4k_hint", "High-res video (>1080p)")
            )
            btn_tpl = self._tr("btn_enable_file_proxy_res", "Enable proxy ({res})")
            self.btn_enable_file_proxy.setText(btn_tpl.replace("{res}", res_lbl))
            self.btn_hide_file_proxy_hint.setText(self._tr("btn_hide", "Hide"))
            self.file_proxy_hint_bar.show()
        else:
            self.file_proxy_hint_bar.hide()

    def _tr(self, key: str, default: str) -> str:
        try:
            # INVARIANT (#023): Import _txt from gui.utils (gui.i18n does not exist) so
            # Cancel/Retry buttons and loading/hint labels respect the active UI language.
            from gui.utils import _txt
            w = self.window()
            lang = (
                getattr(w, "lang", None)
                or getattr(getattr(w, "engine", None), "current_lang", None)
                or "en"
            )
            return _txt(lang, key, default=default)
        except Exception:
            return default

    def clear_frame(self) -> None:
        if self.video_widget is not None:
            self.video_widget.clear_frame()

    def sizeHint(self) -> QSize:
        h = max(config.S(90), self.height() if self.height() > 0 else config.S(145))
        w = int(h * 16.0 / 9.0)
        return QSize(w, h)

    def show_proxy_disabled_banner(self, show: bool = True, info_text: str = None, link_text: str = None) -> None:
        if show:
            self._proxy_cancelled = False
            self.loading_widget.stop()
            self.lbl_placeholder.hide()
            self.file_proxy_hint_bar.hide()
            if self.video_widget is not None:
                self.video_widget.clear_frame()
                self.video_widget.hide()
            msg = info_text or self._tr(
                "msg_resolve_proxy_disabled_preview",
                "DaVinci Resolve video proxy preview is disabled to save resources."
            )
            lnk = link_text or self._tr(
                "lnk_enable_resolve_proxy_settings",
                "Enable in Settings -> DaVinci Resolve"
            )
            import html as _html
            self.lbl_proxy_disabled_info.setText(msg)
            self.lbl_proxy_settings_link.setText(
                f'<a href="open_proxy_settings" style="color:#23a559; text-decoration:underline;">'
                f'{_html.escape(lnk)}</a>'
            )
            self.proxy_disabled_banner.show()
        else:
            self.proxy_disabled_banner.hide()
            if not self.loading_widget.isVisible() and not self.lbl_placeholder.isVisible():
                if self.video_widget is not None and self.video_sink is not None:
                    self.video_widget.show()

    def show_placeholder(self, show: bool = True, text: str = None) -> None:
        if show or self.video_widget is None or self.video_sink is None:
            self._proxy_cancelled = False
            self.loading_widget.stop()
            self.proxy_disabled_banner.hide()
            self.file_proxy_hint_bar.hide()
            if self.video_widget is not None:
                self.video_widget.clear_frame()
                self.video_widget.hide()
            self.lbl_placeholder.setStyleSheet(f"color: #4a4a4a; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(8.5)}px; font-style: italic; background: transparent; border: none;")
            self.lbl_placeholder.setText(text if text else self._tr("lbl_video_preview", "Video Preview"))
            self.lbl_placeholder.show()
        else:
            self._proxy_cancelled = False
            self.lbl_placeholder.hide()
            self.proxy_disabled_banner.hide()
            if not self.loading_widget.isVisible():
                self.video_widget.show()

    def show_loading(self, show: bool = True, text: str = None) -> None:
        if show:
            self._proxy_cancelled = False
            self.lbl_placeholder.hide()
            self.proxy_disabled_banner.hide()
            self.file_proxy_hint_bar.hide()
            if self.video_widget is not None:
                self.video_widget.hide()
            self.loading_widget.start(text if text else self._tr("msg_proxy_initializing", "Initializing render..."))
        else:
            self._proxy_cancelled = False
            self.loading_widget.stop()
            if (
                not self.lbl_placeholder.isVisible()
                and not self.proxy_disabled_banner.isVisible()
                and self.video_widget is not None
                and self.video_sink is not None
            ):
                self.video_widget.show()

    def set_loading_progress(self, pct: int, text: str = None) -> None:
        self._proxy_cancelled = False
        self.lbl_placeholder.hide()
        self.proxy_disabled_banner.hide()
        self.file_proxy_hint_bar.hide()
        if self.video_widget is not None:
            self.video_widget.hide()
        self.loading_widget.set_progress(pct, text=text)

    def show_proxy_cancelled(self, text: str = None, retry_text: str = None) -> None:
        self._proxy_cancelled = True
        self.lbl_placeholder.hide()
        self.proxy_disabled_banner.hide()
        self.file_proxy_hint_bar.hide()
        if self.video_widget is not None:
            self.video_widget.clear_frame()
            self.video_widget.hide()
        self.loading_widget.show_cancelled(text=text, retry_text=retry_text)
