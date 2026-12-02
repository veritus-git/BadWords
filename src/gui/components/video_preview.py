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
from PySide6.QtCore import Qt, QSize, QTimer, QRectF, QPointF, Signal
from PySide6.QtWidgets import QFrame, QVBoxLayout, QLabel, QSizePolicy, QWidget
from PySide6.QtGui import QPainter, QPainterPath, QColor, QFont, QFontMetrics, QPen, QImage, QCursor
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

    def _on_frame_changed(self, frame) -> None:
        try:
            if not self.isVisible():
                return
            if frame is None or not frame.isValid():
                return
            img = frame.toImage()
            if not img.isNull():
                self._frame_image = img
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


class VideoLoadingWidget(QWidget):
    """
    Subtle loading widget with a smooth vector spinner and gray status text,
    matching TopStatusIsland style.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self._spinner_angle = 0
        self._text = ""

        # VSync-paced timer for vector spinner animation
        from gui.vsync import subscribe_timer
        self._timer = QTimer(self)
        subscribe_timer(self._timer)
        self._timer.timeout.connect(self._on_tick)

        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_text(self, text: str):
        self._text = str(text or "").strip()
        self.update()

    def start(self, text: str = ""):
        self.set_text(text)
        self._spinner_angle = 0
        if not self._timer.isActive():
            self._timer.start()
        self.show()

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()
        self.hide()

    def _on_tick(self):
        if self.isVisible():
            iv = max(1, self._timer.interval())
            self._spinner_angle = (self._spinner_angle + 360.0 * (iv / 1000.0)) % 360.0
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        w = float(self.width())
        h = float(self.height())

        f = config.make_font(config.UI_FONT_NAME, 8.5)
        p.setFont(f)
        fm = QFontMetrics(f)

        spinner_size = float(config.S(12.0))
        gap = float(config.S(8.0))

        # Compute text and handle eliding if space is tight
        max_text_w = max(10.0, w - spinner_size - gap - float(config.S(16.0)))
        elided_text = fm.elidedText(self._text, Qt.ElideRight, int(max_text_w)) if self._text else ""
        text_w = fm.horizontalAdvance(elided_text) if elided_text else 0

        total_w = spinner_size + (gap + text_w if elided_text else 0)
        start_x = (w - total_w) / 2.0
        cy = h / 2.0

        # Draw rotating vector spinner (exact same arc style as TopStatusIsland)
        spinner_cx = start_x + spinner_size / 2.0
        r = spinner_size / 2.0

        p.save()
        p.translate(spinner_cx, cy)
        p.rotate(self._spinner_angle)
        arc_rect = QRectF(-r, -r, r * 2.0, r * 2.0)
        spinner_pen = QPen(QColor("#23a559"), config.S(1.6), Qt.SolidLine, Qt.RoundCap)
        p.setPen(spinner_pen)
        p.drawArc(arc_rect, 0, 270 * 16)
        p.restore()

        # Draw subtle gray text (zero emojis, non-intrusive)
        if elided_text:
            text_x = start_x + spinner_size + gap
            text_y = (h + fm.ascent() - fm.descent()) / 2.0
            p.setPen(QColor("#888888"))
            p.drawText(QPointF(text_x, text_y), elided_text)


class VideoPreviewWidget(QFrame):
    """
    Video playback monitor container for talking-head and timeline footage.
    Embedded in the bottom dock alongside the Timeline Preview ribbon.
    """
    open_proxy_settings_requested = Signal()

    def __init__(self, parent: Optional[QFrame] = None):
        super().__init__(parent)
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

    def _tr(self, key: str, default: str) -> str:
        try:
            from gui.i18n import _txt
            w = self.window()
            lang = getattr(w, "lang", "en") if w is not None else "en"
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
            self.loading_widget.stop()
            self.lbl_placeholder.hide()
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
            self.loading_widget.stop()
            self.proxy_disabled_banner.hide()
            if self.video_widget is not None:
                self.video_widget.clear_frame()
                self.video_widget.hide()
            self.lbl_placeholder.setStyleSheet(f"color: #4a4a4a; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(8.5)}px; font-style: italic; background: transparent; border: none;")
            self.lbl_placeholder.setText(text if text else self._tr("lbl_video_preview", "Video Preview"))
            self.lbl_placeholder.show()
        else:
            self.lbl_placeholder.hide()
            self.proxy_disabled_banner.hide()
            if not self.loading_widget.isVisible():
                self.video_widget.show()

    def show_loading(self, show: bool = True, text: str = None) -> None:
        if show:
            self.lbl_placeholder.hide()
            self.proxy_disabled_banner.hide()
            if self.video_widget is not None:
                self.video_widget.hide()
            self.loading_widget.start(text if text else self._tr("lbl_generating_preview", "Generating preview..."))
        else:
            self.loading_widget.stop()
            if (
                not self.lbl_placeholder.isVisible()
                and not self.proxy_disabled_banner.isVisible()
                and self.video_widget is not None
                and self.video_sink is not None
            ):
                self.video_widget.show()
