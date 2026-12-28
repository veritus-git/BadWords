#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: utils.py
ROLE: Core Module
DESCRIPTION:
Helper utilities for GUI (e.g., time formatting, icon loading).
"""

import os
import platform
import re
import sys
from collections import OrderedDict
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtGui import QIcon, QFontDatabase, QPixmap
from PySide6.QtCore import QByteArray
import config


_SVG_PIXMAP_CACHE: "OrderedDict[tuple, QPixmap]" = OrderedDict()
_SVG_PIXMAP_CACHE_MAX = 256
_SHORTCUT_CTRL_RE = re.compile(r"\bCtrl\b")
_SHORTCUT_ALT_RE = re.compile(r"\bAlt\b")


def is_valid_qobj(obj) -> bool:
    """Return True if a PySide6/Qt wrapper still backs a live C++ QObject."""
    if obj is None:
        return False
    try:
        from shiboken6 import isValid
        return bool(isValid(obj))
    except Exception:
        return True


def safe_emit(owner, signal, *args) -> bool:
    """Emit a Qt signal from a background thread only if owner is still alive.

    Returns True when emitted, False when owner/signal source has been deleted.
    Re-raises unrelated RuntimeError instances when owner is still valid.
    """
    # INVARIANT (#032): Background worker threads must never emit directly on a
    # QObject that can be closed/destroyed (e.g. WA_DeleteOnClose dialogs or
    # closing windows); otherwise Qt raises RuntimeError: Signal source has
    # been deleted, and naive except blocks re-emit and crash the thread.
    if not is_valid_qobj(owner):
        return False
    try:
        signal.emit(*args)
        return True
    except RuntimeError as exc:
        if not is_valid_qobj(owner) or "deleted" in str(exc).lower():
            return False
        raise


def localize_shortcut_text(text: str) -> str:
    """Formats shortcut strings for macOS display (Ctrl -> Cmd, Alt -> Option) while keeping Windows/Linux unchanged."""
    if not text or sys.platform != "darwin":
        return text or ""
    out = _SHORTCUT_CTRL_RE.sub("Cmd", text)
    out = _SHORTCUT_ALT_RE.sub("Option", out)
    return out


def init_embedded_fonts():
    """
    Registers embedded Ubuntu font weights (Classic Bold, Regular, Light, Bold, Medium, Italic)
    into the Qt Font Database from memory across all platforms (macOS, Windows, Linux).
    """
    try:
        import zlib
        import base64
        from .fonts_data import EMBEDDED_FONTS

        for b64_font in EMBEDDED_FONTS:
            raw_data = zlib.decompress(base64.b64decode(b64_font))
            QFontDatabase.addApplicationFontFromData(QByteArray(raw_data))
    except Exception:
        pass


_VECTOR_SVGS = {
    "info": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<circle cx="12" cy="12" r="9.5" stroke="{color}" stroke-width="1.8"/>'
        '<circle cx="12" cy="7.6" r="1.25" fill="{color}"/>'
        '<path d="M12 11.2v5.4" stroke="{color}" stroke-width="2.1" stroke-linecap="round"/>'
        '</svg>'
    ),
    "question": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<circle cx="12" cy="12" r="9.5" stroke="{color}" stroke-width="1.8"/>'
        '<path d="M9.6 9.3a2.5 2.5 0 014.8.8c0 1.5-2.4 2-2.4 3.4" stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>'
        '<circle cx="12" cy="16.8" r="1.15" fill="{color}"/>'
        '</svg>'
    ),
    "warning": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<circle cx="12" cy="12" r="9.5" stroke="{color}" stroke-width="1.8"/>'
        '<path d="M12 7.2v6.2" stroke="{color}" stroke-width="2.1" stroke-linecap="round"/>'
        '<circle cx="12" cy="16.8" r="1.2" fill="{color}"/>'
        '</svg>'
    ),
    "search": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<circle cx="10.8" cy="10.8" r="6.8" stroke="{color}" stroke-width="2"/>'
        '<path d="M16 16l4.6 4.6" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
        '</svg>'
    ),
    "close": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M6.5 6.5L17.5 17.5M17.5 6.5L6.5 17.5" stroke="{color}" stroke-width="2.2" stroke-linecap="round"/>'
        '</svg>'
    ),
    "check": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M5 12.6l4.6 4.6L19 7.2" stroke="{color}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "chevron_up": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M6.5 14.5L12 8.8l5.5 5.7" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "chevron_down": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M6.5 9.5L12 15.2l5.5-5.7" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "chevron_left": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M14.5 6.5L8.8 12l5.7 5.5" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "chevron_right": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M9.5 6.5L15.2 12l-5.7 5.5" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "arrow_right": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M4.5 12h14.5M13.8 6.5L19.5 12l-5.7 5.5" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "plus": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M12 6v12M6 12h12" stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>'
        '</svg>'
    ),
    "lock_closed": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M7.5 10.5V7.5a4.5 4.5 0 0 1 9 0v3" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>'
        '<rect x="4.5" y="10.5" width="15" height="10.5" rx="2.5" fill="{color}" fill-opacity="0.24" stroke="{color}" stroke-width="2.1"/>'
        '<circle cx="12" cy="15.2" r="1.35" fill="{color}"/>'
        '<path d="M12 16.4v2" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>'
        '</svg>'
    ),
    "lock_open": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M7.5 10.5V7.5a4.5 4.5 0 0 1 8.4-2.2" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>'
        '<rect x="4.5" y="10.5" width="15" height="10.5" rx="2.5" fill="{color}" fill-opacity="0.12" stroke="{color}" stroke-width="2.1"/>'
        '<circle cx="12" cy="15.2" r="1.35" fill="{color}"/>'
        '<path d="M12 16.4v2" stroke="{color}" stroke-width="1.8" stroke-linecap="round"/>'
        '</svg>'
    ),
    "minus": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M6 12h12" stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>'
        '</svg>'
    ),
    "fit_timeline": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M4 8V5.5A1.5 1.5 0 0 1 5.5 4H8M16 4h2.5A1.5 1.5 0 0 1 20 5.5V8M20 16v2.5a1.5 1.5 0 0 1-1.5 1.5H16M8 20H5.5A1.5 1.5 0 0 1 4 18.5V16" '
        'stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M8.5 12h7" stroke="{color}" stroke-width="1.9" stroke-linecap="round"/>'
        '</svg>'
    ),
    "magnet": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M6 4.5v7.5a6 6 0 0 0 12 0V4.5" stroke="{color}" stroke-width="2.2" stroke-linecap="round"/>'
        '<path d="M6 8.5h0.01M18 8.5h0.01" stroke="{color}" stroke-width="3.2" stroke-linecap="round"/>'
        '<rect x="4.6" y="3.8" width="2.8" height="3.2" rx="0.8" fill="{color}"/>'
        '<rect x="16.6" y="3.8" width="2.8" height="3.2" rx="0.8" fill="{color}"/>'
        '</svg>'
    ),
    "skip_cuts": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M4.5 16.5V13a5.5 5.5 0 0 1 11 0v1.5" stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>'
        '<path d="M12.8 12.2l2.7 2.8 2.7-2.8" stroke="{color}" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M4.5 19.5h4M15.5 19.5h4" stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>'
        '<path d="M10.5 19.5h3" stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-opacity="0.45"/>'
        '</svg>'
    ),
    "word_bounds": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<rect x="3.5" y="7" width="6.2" height="10" rx="1.6" stroke="{color}" stroke-width="1.8"/>'
        '<rect x="14.3" y="7" width="6.2" height="10" rx="1.6" stroke="{color}" stroke-width="1.8"/>'
        '<path d="M12 4v16" stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>'
        '</svg>'
    ),
    "video_preview": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<rect x="3.5" y="5.5" width="17" height="13" rx="2.4" stroke="{color}" stroke-width="1.9"/>'
        '<path d="M10 9.2l5.2 2.8-5.2 2.8V9.2z" fill="{color}"/>'
        '</svg>'
    ),
    "timeline_preview": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M4 12v0M7.2 8.5v7M10.4 5.5v13M13.6 9v6M16.8 6.5v11M20 11v2" '
        'stroke="{color}" stroke-width="2.0" stroke-linecap="round"/>'
        '</svg>'
    ),
    "player_play": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M7.5 5.4c0-.95 1.05-1.52 1.85-1.01l9.8 6.6c.72.48.72 1.54 0 2.02l-9.8 6.6c-.8.51-1.85-.06-1.85-1.01V5.4z" '
        'fill="{color}"/>'
        '</svg>'
    ),
    "player_pause": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<rect x="6.5" y="4.5" width="4" height="15" rx="1.4" fill="{color}"/>'
        '<rect x="13.5" y="4.5" width="4" height="15" rx="1.4" fill="{color}"/>'
        '</svg>'
    ),
    "close_x": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M7 7l10 10M17 7L7 17" stroke="{color}" stroke-width="2.1" stroke-linecap="round"/>'
        '</svg>'
    ),
    "eye_off": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M10.6 10.6a2 2 0 0 0 2.8 2.8" stroke="{color}" stroke-width="1.85" stroke-linecap="round"/>'
        '<path d="M9.9 5.2A9.7 9.7 0 0 1 12 5c5.2 0 9.1 3.7 10 7-.4 1.3-1.2 2.7-2.4 3.8M6.6 6.7C4.5 8 2.9 9.9 2 12c.9 3.3 4.8 7 10 7 1.9 0 3.7-.5 5.2-1.3" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M3 3l18 18" stroke="{color}" stroke-width="1.85" stroke-linecap="round"/>'
        '</svg>'
    ),
    "restore": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M4 12a8 8 0 1 0 2.3-5.6L4 8.7" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M4 4.5v4.2h4.2" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "edit_pencil": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M17 3a2.83 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z" '
        'stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M15 5l4 4" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "split_word": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M8 19H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h3" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M16 5h3a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-3" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M12 4v16" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    "waveform_bars": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<path d="M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4" '
        'stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
}


def render_svg_pixmap(
    svg_source: str,
    height: int = 14,
    width: int = None,
    color: str = None,
    dpr: float = 2.0,
    is_file: bool = False,
) -> QPixmap:
    """Renders an SVG file or markup string into a crisp HiDPI QPixmap (LRU cached), preserving aspect ratio."""
    try:
        from PySide6.QtSvg import QSvgRenderer
        from PySide6.QtGui import QPainter
        from PySide6.QtCore import Qt

        h = max(1, int(round(height)))
        w_req = max(1, int(round(width))) if width is not None else None
        eff_dpr = float(dpr) if (dpr and dpr > 0) else 2.0
        app_inst = QApplication.instance()
        cache_key = (
            id(app_inst) if app_inst is not None else 0,
            svg_source or "",
            h,
            w_req,
            color or "",
            round(eff_dpr, 3),
            bool(is_file),
        )
        cached = _SVG_PIXMAP_CACHE.get(cache_key)
        if cached is not None and not cached.isNull():
            _SVG_PIXMAP_CACHE.move_to_end(cache_key)
            return cached

        if is_file:
            if not svg_source or not os.path.isfile(svg_source):
                return QPixmap()
            with open(svg_source, "r", encoding="utf-8") as f:
                svg_data = f.read()
        else:
            svg_data = svg_source or ""

        if color:
            if "{color}" in svg_data:
                svg_data = svg_data.replace("{color}", color)
            elif is_file:
                if re.search(r'\bfill="[^"]*"', svg_data):
                    svg_data = re.sub(r'\bfill="(?!none")[^"]*"', f'fill="{color}"', svg_data)
                else:
                    svg_data = svg_data.replace('<path ', f'<path fill="{color}" ')
                if 'fill=' not in svg_data and 'stroke=' not in svg_data:
                    svg_data = svg_data.replace('<svg ', f'<svg fill="{color}" ')

        renderer = QSvgRenderer(QByteArray(svg_data.encode("utf-8")))
        if not renderer.isValid():
            return QPixmap()

        if w_req is not None:
            w = w_req
        else:
            vb = renderer.viewBoxF()
            aspect = (vb.width() / vb.height()) if (vb.isValid() and vb.height() > 0) else 1.0
            w = max(1, int(round(h * aspect)))

        pixmap = QPixmap(max(1, int(round(w * eff_dpr))), max(1, int(round(h * eff_dpr))))
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        renderer.render(painter)
        painter.end()
        pixmap.setDevicePixelRatio(eff_dpr)

        if app_inst is not None and not pixmap.isNull():
            _SVG_PIXMAP_CACHE[cache_key] = pixmap
            _SVG_PIXMAP_CACHE.move_to_end(cache_key)
            while len(_SVG_PIXMAP_CACHE) > _SVG_PIXMAP_CACHE_MAX:
                _SVG_PIXMAP_CACHE.popitem(last=False)
        return pixmap
    except Exception:
        return QPixmap()


def get_svg_icon(svg_str: str, size: int = 12) -> QIcon:
    """Renders an SVG string into a crisp, HighDPI anti-aliased QIcon."""
    pix = render_svg_pixmap(svg_str, height=size, width=size, dpr=2.0, is_file=False)
    return QIcon(pix) if not pix.isNull() else QIcon()


def get_vector_pixmap(kind: str, size: int = 14, color: str = "#d4d4d4", dpr: float = 2.0) -> QPixmap:
    """Returns a crisp HiDPI vector QPixmap for standard UI glyphs (zero system emojis)."""
    tpl = _VECTOR_SVGS.get(kind)
    if not tpl:
        return QPixmap()
    return render_svg_pixmap(tpl, height=size, width=size, color=color, dpr=dpr, is_file=False)


def get_vector_icon(kind: str, size: int = 14, color: str = "#d4d4d4", dpr: float = 2.0) -> QIcon:
    """Returns a crisp HiDPI vector QIcon for standard UI glyphs (zero system emojis)."""
    pix = get_vector_pixmap(kind, size=size, color=color, dpr=dpr)
    return QIcon(pix) if not pix.isNull() else QIcon()


_SMOOTH_INFO_ICON_CLS = None


def _get_smooth_info_icon_cls():
    """Returns the singleton _SmoothInfoIcon QLabel subclass (never allocates per-call classes)."""
    global _SMOOTH_INFO_ICON_CLS
    if _SMOOTH_INFO_ICON_CLS is not None:
        return _SMOOTH_INFO_ICON_CLS
    from PySide6.QtCore import Qt, QVariantAnimation, QEasingCurve
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QLabel

    class _SmoothInfoIcon(QLabel):
        """
        Pure-QPainter info icon (zero QGraphicsOpacityEffect) supporting silky-smooth
        continuous frame-by-frame opacity interpolation (1.0 <-> 0.35) without Qt Fusion's
        abrupt disabled-state snap or double-darkening.
        """
        def __init__(self, parent_w=None, dim_target_op: float = 0.35):
            super().__init__(parent_w)
            self._normal_pix = QPixmap()
            self._dimmed_pix = QPixmap()
            self._opacity = 1.0
            self._dimmed = False
            self._dim_target_op = max(0.05, min(1.0, float(dim_target_op)))
            self._op_anim = None

        def set_opacity(self, opacity: float) -> None:
            op = max(0.05, min(1.0, float(opacity)))
            if abs(op - self._opacity) < 0.002:
                return
            self._opacity = op
            is_dim = (op < 0.9)
            self._dimmed = is_dim
            if self.testAttribute(Qt.WA_TransparentForMouseEvents) != is_dim:
                self.setAttribute(Qt.WA_TransparentForMouseEvents, is_dim)
            self.update()

        def set_dimmed(self, dimmed: bool, animated: bool = False) -> None:
            target = self._dim_target_op if dimmed else 1.0
            self._dimmed = bool(dimmed)
            if self.testAttribute(Qt.WA_TransparentForMouseEvents) != self._dimmed:
                self.setAttribute(Qt.WA_TransparentForMouseEvents, self._dimmed)
            if animated and self.isVisible():
                if self._op_anim is None:
                    self._op_anim = QVariantAnimation(self)
                    self._op_anim.setDuration(220)
                    self._op_anim.setEasingCurve(QEasingCurve.InOutQuad)
                    self._op_anim.valueChanged.connect(lambda v: self.set_opacity(float(v)))
                self._op_anim.stop()
                self._op_anim.setStartValue(self._opacity)
                self._op_anim.setEndValue(target)
                self._op_anim.start()
            else:
                if self._op_anim is not None:
                    self._op_anim.stop()
                self._opacity = target
                self.update()

        def paintEvent(self, event) -> None:
            pix = self._normal_pix
            if pix is None or pix.isNull():
                return
            p = QPainter(self)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.setOpacity(self._opacity)
            dpr = pix.devicePixelRatioF() if hasattr(pix, "devicePixelRatioF") and pix.devicePixelRatioF() > 0 else 1.0
            pw = pix.width() / dpr
            ph = pix.height() / dpr
            x = int(round((self.width() - pw) * 0.5))
            y = int(round((self.height() - ph) * 0.5))
            p.drawPixmap(x, y, pix)
            p.end()

    _SMOOTH_INFO_ICON_CLS = _SmoothInfoIcon
    return _SMOOTH_INFO_ICON_CLS


def create_info_icon(
    tooltip_key: str,
    txt_fn=None,
    tooltip_widget=None,
    size: int = 16,
    dim_opacity: float = 0.35,
    parent=None,
):
    """
    Unified (i) information icon factory with HiDPI scaling, smooth continuous opacity dimming,
    vector SVG fallback (zero emojis), and unified delayed IDETooltip hover.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QCursor, QPainter

    info_cls = _get_smooth_info_icon_cls()
    info = info_cls(parent, dim_target_op=dim_opacity)
    info.setObjectName("bw_info_icon")
    info.setStyleSheet("QLabel#bw_info_icon { background: transparent; border: none; }")
    sz = config.S(size)
    info.setFixedSize(sz, sz)
    info.setAlignment(Qt.AlignCenter)

    dpr = info.devicePixelRatioF() if hasattr(info, "devicePixelRatioF") else 2.0
    if not dpr or dpr < 1.0:
        dpr = 2.0

    scaled_pix = QPixmap()
    info_icon_path = get_layout_icon_path("information.png")
    if info_icon_path and os.path.isfile(info_icon_path):
        pix = QPixmap(info_icon_path)
        if not pix.isNull():
            scaled_pix = pix.scaled(
                max(1, int(round(sz * dpr))),
                max(1, int(round(sz * dpr))),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
            scaled_pix.setDevicePixelRatio(dpr)

    if scaled_pix.isNull():
        scaled_pix = get_vector_pixmap("info", size=sz, color="#888888", dpr=dpr)

    dimmed_pix = QPixmap(scaled_pix.size())
    dimmed_pix.fill(Qt.transparent)
    painter = QPainter(dimmed_pix)
    painter.setOpacity(max(0.05, min(1.0, float(dim_opacity))))
    painter.drawPixmap(0, 0, scaled_pix)
    painter.end()
    dimmed_pix.setDevicePixelRatio(dpr)

    info._normal_pix = scaled_pix
    info._dimmed_pix = dimmed_pix
    info.setPixmap(scaled_pix)

    if callable(txt_fn):
        tt_text = txt_fn(tooltip_key) or ""
    elif parent is not None and hasattr(parent, "txt"):
        tt_text = parent.txt(tooltip_key) or ""
    else:
        tt_text = _txt("en", tooltip_key) or tooltip_key

    info.custom_tooltip_text = tt_text
    info._bw_tooltip_key = tooltip_key
    info._bw_tooltip_managed = True
    info.setToolTip(tt_text)
    info.setCursor(Qt.WhatsThisCursor)

    from PySide6.QtCore import QTimer
    from gui.widgets.tooltip import (
        TOOLTIP_DELAY_MS,
        format_tooltip_key,
        get_tooltip_spec,
        resolve_tooltip_widget,
    )

    _tt_timer = QTimer(info)
    _tt_timer.setSingleShot(True)
    _tt_timer.setInterval(TOOLTIP_DELAY_MS)
    info._bw_tooltip_timer = _tt_timer

    def _resolve_tip():
        if tooltip_widget is not None and is_valid_qobj(tooltip_widget):
            return tooltip_widget
        return resolve_tooltip_widget(info)

    def _resolve_content():
        spec = get_tooltip_spec(info)
        if spec is not None:
            return spec
        if tooltip_key:
            _fn = txt_fn if callable(txt_fn) else (
                parent.txt if (parent is not None and hasattr(parent, "txt")) else (lambda k: _txt("en", k))
            )
            spec = format_tooltip_key(tooltip_key, _fn)
            if spec is not None:
                return spec
        return getattr(info, "custom_tooltip_text", "") or ""

    def _show_now():
        if not is_valid_qobj(info) or not info.isVisible():
            return
        if not info.isEnabled() or getattr(info, "_dimmed", False):
            return
        tip = _resolve_tip()
        content = _resolve_content()
        if tip and content:
            tip.show_global(content, QCursor.pos())

    def _hide_now():
        _tt_timer.stop()
        tip = _resolve_tip()
        if tip:
            try:
                tip.hide()
            except Exception:
                pass

    _tt_timer.timeout.connect(_show_now)

    def _on_enter(e):
        if not info.isEnabled() or getattr(info, "_dimmed", False):
            return
        tip = _resolve_tip()
        if tip is not None and tip.isVisible():
            _tt_timer.stop()
            _show_now()
        else:
            _tt_timer.start(TOOLTIP_DELAY_MS)

    def _on_leave(e):
        _hide_now()

    def _on_hide(e):
        _hide_now()
        type(info).hideEvent(info, e)

    def _on_press(e):
        _hide_now()
        type(info).mousePressEvent(info, e)

    def _on_wheel(e):
        _hide_now()
        type(info).wheelEvent(info, e)

    info.enterEvent = _on_enter
    info.leaveEvent = _on_leave
    info.hideEvent = _on_hide
    info.mousePressEvent = _on_press
    info.wheelEvent = _on_wheel
    return info


def get_play_icon(size: int = 12, color: str = "#ffffff", y_offset: float = 1.2) -> QIcon:
    """Returns a modern, slender vector play icon for action buttons, optically centered on Y-axis."""
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
      <g transform="translate(0, {y_offset})">
        <path d="M8 5.14v13.72a1 1 0 001.5.86l11.43-6.86a1 1 0 000-1.72L9.5 4.28A1 1 0 008 5.14z" fill="{color}"/>
      </g>
    </svg>'''
    return get_svg_icon(svg, size)


def get_export_pixmap(height: int = 11, color: str = "#ffffff", dpr: float = 2.0) -> QPixmap:
    """Renders the export/upload SVG preserving its native 512x379.661 aspect ratio."""
    p = get_layout_icon_path("upload-bold-arrow-icon.svg")
    w = int(round(height * 512.0 / 379.661))
    return render_svg_pixmap(p, height=height, width=w, color=color, dpr=dpr, is_file=True)


def get_export_icon(size: int = 13, color: str = "#ffffff") -> QIcon:
    """Returns the export/upload icon from assets/layout/upload-bold-arrow-icon.svg rendered with preserved aspect ratio."""
    pix = get_export_pixmap(size, color)
    if not pix.isNull():
        return QIcon(pix)
    return QIcon()


def get_icon_path(icon_name: str = "default") -> str:
    """Returns absolute path to an app icon (.ico on Windows, .png/.icns on Unix), checking assets/icons."""
    try:
        install_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        is_win = platform.system() == "Windows"
        ext = ".ico" if is_win else ".png"

        candidates = [
            os.path.join(install_dir, "assets", "icons", f"icon_{icon_name}{ext}"),
            os.path.join(os.path.dirname(install_dir), "assets", "icons", f"icon_{icon_name}{ext}"),
            os.path.join(install_dir, "icons", f"icon_{icon_name}{ext}"),
        ]

        if is_win:
            candidates.extend([
                os.path.join(install_dir, "assets", "icons", f"icon_{icon_name}.png"),
                os.path.join(os.path.dirname(install_dir), "assets", "icons", f"icon_{icon_name}.png"),
                os.path.join(install_dir, "icons", f"icon_{icon_name}.png"),
            ])
        elif platform.system() == "Darwin":
            candidates.extend([
                os.path.join(install_dir, "assets", "icons", f"icon_{icon_name}.icns"),
                os.path.join(os.path.dirname(install_dir), "assets", "icons", f"icon_{icon_name}.icns"),
                os.path.join(install_dir, "icons", f"icon_{icon_name}.icns"),
            ])

        for p in candidates:
            if os.path.isfile(p):
                return p

        if icon_name != "default":
            return get_icon_path("default")
    except Exception:
        pass
    return ""


def get_layout_dir() -> str:
    """Returns absolute path to layout icons folder, looking directly in assets/layout."""
    src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    prod_nested = os.path.join(src_dir, "assets", "layout")
    if os.path.isdir(prod_nested):
        return prod_nested
    dev_layout = os.path.join(os.path.dirname(src_dir), "assets", "layout")
    if os.path.isdir(dev_layout):
        return dev_layout
    prod_layout = os.path.join(src_dir, "layout")
    if os.path.isdir(prod_layout):
        return prod_layout
    return prod_nested


def get_layout_icon_path(icon_name: str) -> str:
    """Returns path to a specific layout image asset."""
    layout_dir = get_layout_dir()
    return os.path.join(layout_dir, icon_name)


def _read_saved_app_icon_name() -> str:
    """Returns configured app_icon name from active OSDoctor, DEV workspace, install dir, or user profile."""
    try:
        import osdoc as _osdoc
        active = getattr(_osdoc, "_ACTIVE_OS_DOC", None)
        if active is not None and isinstance(getattr(active, "settings", None), dict):
            return active.settings.get("app_icon", "default") or "default"
    except Exception:
        pass

    try:
        import json
        install_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        candidates = [
            os.path.join(os.path.dirname(install_dir), ".dev_workspace", "settings.json"),
            os.path.join(install_dir, "settings.json"),
            os.path.join(os.path.dirname(install_dir), "settings.json"),
        ]
        try:
            from config.runtime_data import get_user_profile_data_dir
            candidates.append(
                os.path.join(get_user_profile_data_dir(platform.system(), os.path.expanduser("~")), "settings.json")
            )
        except Exception:
            pass
        for sc in candidates:
            if os.path.isfile(sc):
                try:
                    with open(sc, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict) and data.get("app_icon"):
                            return str(data["app_icon"])
                except Exception:
                    pass
    except Exception:
        pass
    return "default"


# INVARIANT: Cache QIcon/titlebar icons in memory so opening dialogs/titlebars never decodes multi-res icons from disk repeatedly.
_APP_ICON_CACHE: dict[str, QIcon] = {}
_TITLEBAR_ICON_CACHE: dict[str, QIcon] = {}


def _app_icon(icon_name: str = None) -> QIcon:
    try:
        name = icon_name or _read_saved_app_icon_name()
        cached = _APP_ICON_CACHE.get(name)
        if cached is not None:
            return cached
        icon_path = get_icon_path(name)
        if icon_path and os.path.exists(icon_path):
            ic = QIcon(icon_path)
            _APP_ICON_CACHE[name] = ic
            return ic
    except Exception:
        pass
    return QIcon()


def _titlebar_icon(icon_name: str = None) -> QIcon:
    """Returns the no-background icon for titlebars, falling back to app_icon if missing."""
    try:
        name = icon_name or _read_saved_app_icon_name()
        cached = _TITLEBAR_ICON_CACHE.get(name)
        if cached is not None:
            return cached
        install_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        candidates = [
            os.path.join(install_dir, "assets", "icons", f"icon_{name}_nobg.png"),
            os.path.join(os.path.dirname(install_dir), "assets", "icons", f"icon_{name}_nobg.png"),
            os.path.join(install_dir, "icons", f"icon_{name}_nobg.png"),
        ]
        for p in candidates:
            if os.path.isfile(p):
                ic = QIcon(p)
                _TITLEBAR_ICON_CACHE[name] = ic
                return ic
        return _app_icon(name)
    except Exception:
        pass
    return _app_icon()


def apply_app_icon_everywhere(icon_name: str = None):
    """Updates QApplication icon, all top-level windows, all titlebars, and macOS Dock/bundle icon live."""
    name = icon_name or _read_saved_app_icon_name()
    icon = _app_icon(name)
    app = QApplication.instance()
    if app is not None:
        if not icon.isNull():
            app.setWindowIcon(icon)
        for w in app.topLevelWidgets():
            try:
                if not icon.isNull():
                    w.setWindowIcon(icon)
                tb = getattr(w, "_title_bar", getattr(w, "_tb", None))
                if tb is not None and hasattr(tb, "update_titlebar_icon"):
                    tb.update_titlebar_icon(name)
            except Exception:
                pass
    if platform.system() == "Darwin":
        set_macos_runtime_icon(name)
        import threading
        threading.Thread(
            target=update_macos_bundle_icon,
            args=(name,),
            daemon=True,
        ).start()


def apply_dark_title_bar(window: QWidget):
    """Forces the native Windows title bar to dark mode without forcing premature winId creation."""
    if platform.system() == "Windows" and window is not None:
        try:
            from PySide6.QtCore import Qt
            if not window.testAttribute(Qt.WA_WState_Created):
                return
            import ctypes
            from ctypes import wintypes
            dwmapi = ctypes.windll.dwmapi
            dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
            hwnd = wintypes.HWND(int(window.winId()))
            val = ctypes.c_int(1)
            if dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), 4) != 0:
                dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), 4)
        except Exception:
            pass


def clamp_rect_to_screen(w: int, h: int, screen_geo, ref_geo=None):
    """Clamps size (w, h) to fit inside screen_geo and centers over ref_geo (supporting negative coords)."""
    avail_w = max(1, screen_geo.width())
    avail_h = max(1, screen_geo.height())
    cw = min(max(1, int(w)), max(1, avail_w - 20)) if avail_w > 40 else min(max(1, int(w)), avail_w)
    ch = min(max(1, int(h)), max(1, avail_h - 20)) if avail_h > 40 else min(max(1, int(h)), avail_h)

    if ref_geo is not None and ref_geo.isValid():
        x = ref_geo.x() + (ref_geo.width() - cw) // 2
        y = ref_geo.y() + (ref_geo.height() - ch) // 2
    else:
        x = screen_geo.x() + (avail_w - cw) // 2
        y = screen_geo.y() + (avail_h - ch) // 2

    x = max(screen_geo.left(), min(x, screen_geo.right() - cw + 1))
    y = max(screen_geo.top(), min(y, screen_geo.bottom() - ch + 1))
    return x, y, cw, ch


def _center_on_screen(widget: QWidget, w: int, h: int, reference_window: QWidget = None):
    """Centers *widget* over *reference_window* or active cursor monitor, clamping to screen bounds."""
    from PySide6.QtGui import QGuiApplication, QCursor
    ref = reference_window or (widget.parentWidget() if widget is not None else None)
    screen = None
    ref_geo = None
    if ref is not None and hasattr(ref, "isVisible") and ref.isVisible():
        ref_geo = ref.geometry()
        screen = QGuiApplication.screenAt(ref_geo.center()) or (ref.screen() if hasattr(ref, "screen") else None)
    if screen is None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    if screen:
        geo = screen.availableGeometry()
        x, y, cw, ch = clamp_rect_to_screen(w, h, geo, ref_geo=ref_geo)
        widget.setGeometry(x, y, cw, ch)


def fit_dialog_to_screen(widget: QWidget, preferred_w: int, preferred_min_h: int = 0, reference_window: QWidget = None):
    """Fits a dialog proportionally to preferred_w and its scaled layout height while clamping to the active screen."""
    # INVARIANT: Include inner QScrollArea widget height so scaled dialogs show all buttons and add scrollbars only if screen height is exceeded.
    from PySide6.QtGui import QGuiApplication, QCursor
    ref = reference_window or (widget.parentWidget() if widget is not None else None)
    screen = None
    ref_geo = None
    if ref is not None and hasattr(ref, "isVisible") and ref.isVisible():
        ref_geo = ref.geometry()
        screen = QGuiApplication.screenAt(ref_geo.center()) or (ref.screen() if hasattr(ref, "screen") else None)
    if screen is None and widget is not None and hasattr(widget, "screen"):
        screen = widget.screen()
    if screen is None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()

    if screen:
        geo = screen.availableGeometry()
        avail_w = max(320, geo.width() - (24 if geo.width() > 48 else 0))
        avail_h = max(240, geo.height() - (28 if geo.height() > 56 else 0))
    else:
        avail_w, avail_h = 1240, 690

    target_w = min(max(1, int(preferred_w)), avail_w)
    widget.setMinimumWidth(min(config.S(300), target_w))
    widget.setMaximumWidth(target_w)
    widget.resize(target_w, max(1, preferred_min_h or 1))
    if widget.layout():
        widget.layout().activate()
    sh = widget.sizeHint()

    from PySide6.QtWidgets import QScrollArea
    extra_scroll_h = 0
    for sa in widget.findChildren(QScrollArea):
        inner = sa.widget()
        if inner is not None:
            sa_vp_w = max(120, target_w - config.S(6))
            inner.setFixedWidth(sa_vp_w)
            inner.adjustSize()
            inner.setMinimumWidth(0)
            inner.setMaximumWidth(16777215)
            if inner.layout():
                inner.layout().activate()
            ih = inner.heightForWidth(sa_vp_w) if inner.hasHeightForWidth() else inner.sizeHint().height()
            extra_scroll_h += max(0, ih - sa.sizeHint().height()) + config.S(4)

    target_h = max(int(preferred_min_h or 0), sh.height() + extra_scroll_h)
    target_h = min(max(1, target_h), avail_h)
    widget.setMaximumHeight(avail_h)
    widget.resize(target_w, target_h)
    _center_on_screen(widget, target_w, target_h, reference_window=reference_window)


def _txt(lang: str, key: str, default: str = None, **kwargs) -> str:
    """Return translation string for *key* in *lang*, falling back to 'en' or default."""
    # INVARIANT: Non-empty strings only; missing or empty locale entries fall back to English before caller default.
    lang_dict = config.TRANS.get(lang, config.TRANS.get("en", {}))
    en_dict = config.TRANS.get("en", {})
    fallback = default if default is not None else key
    raw = lang_dict.get(key)
    if isinstance(raw, str) and raw != "":
        text = raw
    else:
        en_raw = en_dict.get(key)
        text = en_raw if (isinstance(en_raw, str) and en_raw != "") else fallback
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text


def _qwidget_txt(self, key: str, default: str = None, **kwargs) -> str:
    w = self.window()
    if hasattr(w, 'txt') and w != self:
        try:
            res = w.txt(key, default=default, **kwargs)
            if res is not None:
                return res
        except Exception:
            pass
    return _txt("en", key, default=default, **kwargs)

QWidget.txt = _qwidget_txt


def set_macos_runtime_icon(icon_name: str = "default"):
    """Dynamically updates the running application icon in macOS Dock and WindowServer."""
    if platform.system() != "Darwin":
        return
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QIcon
        icon_path = get_icon_path(icon_name)
        if not icon_path or not os.path.exists(icon_path):
            icon_path = get_icon_path("default")
        if not icon_path or not os.path.exists(icon_path):
            return

        q_app = QApplication.instance()
        if q_app:
            q_app.setWindowIcon(QIcon(icon_path))

        # Native AppKit dock tile icon update
        import ctypes, ctypes.util
        objc_path = ctypes.util.find_library('objc')
        if not objc_path:
            return
        objc = ctypes.cdll.LoadLibrary(objc_path)

        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        msgSend = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
        msgSend_ptr = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
        msgSend_str = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p))

        cls_NSString = objc.objc_getClass(b"NSString")
        sel_stringWithUTF8 = objc.sel_registerName(b"stringWithUTF8String:")
        ns_path = msgSend_str(cls_NSString, sel_stringWithUTF8, icon_path.encode('utf-8'))

        cls_NSImage = objc.objc_getClass(b"NSImage")
        sel_alloc = objc.sel_registerName(b"alloc")
        sel_initWithContents = objc.sel_registerName(b"initWithContentsOfFile:")
        msgSend_init = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))

        img_alloc = msgSend(cls_NSImage, sel_alloc)
        img = msgSend_init(img_alloc, sel_initWithContents, ns_path)

        if img:
            cls_NSApp = objc.objc_getClass(b"NSApplication")
            sel_sharedApp = objc.sel_registerName(b"sharedApplication")
            sel_setIcon = objc.sel_registerName(b"setApplicationIconImage:")
            app = msgSend(cls_NSApp, sel_sharedApp)
            if app:
                msgSend_ptr(app, sel_setIcon, img)
    except Exception:
        pass


def setup_macos_standalone_identity(app_name: str = "BadWords", icon_name: str = "default"):
    """
    Ensures macOS Menu Bar displays app_name and Stage Manager/Dock show the BadWords icon
    instead of Python and the python rocket icon in standalone mode.
    """
    if platform.system() != "Darwin":
        return

    # If icon_name was not explicitly specified, load user choice from settings.json
    if icon_name == "default":
        icon_name = _read_saved_app_icon_name()

    try:
        import ctypes, ctypes.util
        objc_path = ctypes.util.find_library('objc')
        if not objc_path:
            return
        objc = ctypes.cdll.LoadLibrary(objc_path)

        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        msgSend = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
        msgSend_ptr = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
        msgSend_str = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p))
        msgSend_idx = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long))

        cls_NSString = objc.objc_getClass(b"NSString")
        sel_stringWithUTF8 = objc.sel_registerName(b"stringWithUTF8String:")
        ns_name = msgSend_str(cls_NSString, sel_stringWithUTF8, app_name.encode('utf-8'))

        # 1. Update [NSProcessInfo processInfo] setProcessName:
        cls_NSProcessInfo = objc.objc_getClass(b"NSProcessInfo")
        sel_processInfo = objc.sel_registerName(b"processInfo")
        sel_setProcessName = objc.sel_registerName(b"setProcessName:")
        p_info = msgSend(cls_NSProcessInfo, sel_processInfo)
        if p_info and ns_name:
            msgSend_ptr(p_info, sel_setProcessName, ns_name)

        # 2. Update Application Menu title in NSApp.mainMenu if available
        cls_NSApp = objc.objc_getClass(b"NSApplication")
        sel_sharedApp = objc.sel_registerName(b"sharedApplication")
        sel_mainMenu = objc.sel_registerName(b"mainMenu")
        sel_itemAtIndex = objc.sel_registerName(b"itemAtIndex:")
        sel_submenu = objc.sel_registerName(b"submenu")
        sel_setTitle = objc.sel_registerName(b"setTitle:")

        app = msgSend(cls_NSApp, sel_sharedApp)
        if app and ns_name:
            main_menu = msgSend(app, sel_mainMenu)
            if main_menu:
                first_item = msgSend_idx(main_menu, sel_itemAtIndex, 0)
                if first_item:
                    msgSend_ptr(first_item, sel_setTitle, ns_name)
                    submenu = msgSend(first_item, sel_submenu)
                    if submenu:
                        msgSend_ptr(submenu, sel_setTitle, ns_name)

        # 3. Set application icon image in Dock
        set_macos_runtime_icon(icon_name)
    except Exception:
        pass


def _notify_macos_filesystem_changed(app_bundle: str):
    """Notifies Cocoa NSWorkspace that *app_bundle* changed on disk (never restarts Dock)."""
    if platform.system() != "Darwin":
        return
    try:
        import ctypes, ctypes.util
        objc_path = ctypes.util.find_library('objc')
        if not objc_path:
            return
        objc = ctypes.cdll.LoadLibrary(objc_path)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        msgSend = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
        msgSend_ptr = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
        msgSend_str = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p))

        cls_NSString = objc.objc_getClass(b"NSString")
        sel_utf8 = objc.sel_registerName(b"stringWithUTF8String:")
        ns_path = msgSend_str(cls_NSString, sel_utf8, str(app_bundle).encode('utf-8'))

        cls_NSWorkspace = objc.objc_getClass(b"NSWorkspace")
        sel_shared = objc.sel_registerName(b"sharedWorkspace")
        sel_note = objc.sel_registerName(b"noteFileSystemChanged:")
        ws = msgSend(cls_NSWorkspace, sel_shared)
        if ws and ns_path:
            msgSend_ptr(ws, sel_note, ns_path)
    except Exception:
        pass


def update_macos_bundle_icon(icon_name: str):
    """
    Atomically updates icon.icns inside ~/Applications or writable /Applications BadWords.app,
    re-signs ad-hoc ONLY when unsigned or Signature=adhoc (never overwrites Apple Developer ID),
    and refreshes LaunchServices (lsregister -f + NSWorkspace noteFileSystemChanged).
    NOTE: Runtime Dock/AppKit icon update (set_macos_runtime_icon) stays strictly on the Qt main thread.
    """
    if platform.system() != "Darwin":
        return
    try:
        import shutil, subprocess
        home = os.path.expanduser("~")
        install_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        icns_candidates = [
            os.path.join(install_dir, "assets", "icons", f"icon_{icon_name}.icns"),
            os.path.join(os.path.dirname(install_dir), "assets", "icons", f"icon_{icon_name}.icns"),
            os.path.join(install_dir, "icons", f"icon_{icon_name}.icns"),
        ]
        target_icns = next((c for c in icns_candidates if os.path.isfile(c)), None)
        lsregister_bin = (
            "/System/Library/Frameworks/CoreServices.framework/"
            "Frameworks/LaunchServices.framework/Support/lsregister"
        )

        if target_icns:
            for app_bundle in (
                os.path.join(home, "Applications", "BadWords.app"),
                "/Applications/BadWords.app",
            ):
                if os.path.isdir(app_bundle) and os.access(app_bundle, os.W_OK):
                    dest_icns = os.path.join(app_bundle, "Contents", "Resources", "icon.icns")
                    res_dir = os.path.dirname(dest_icns)
                    if os.path.isdir(res_dir):
                        tmp_icns = os.path.join(res_dir, f".icon_{os.getpid()}.icns.tmp")
                        try:
                            shutil.copy2(target_icns, tmp_icns)
                            os.replace(tmp_icns, dest_icns)
                        finally:
                            if os.path.exists(tmp_icns):
                                try:
                                    os.remove(tmp_icns)
                                except Exception:
                                    pass
                        try:
                            subprocess.run(
                                ["touch", app_bundle],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5
                            )
                        except Exception:
                            pass
                        # Re-sign ad-hoc ONLY if Signature=adhoc or unsigned (NEVER overwrite Developer ID!)
                        try:
                            sig_res = subprocess.run(
                                ["codesign", "-dvv", app_bundle],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5
                            )
                            sig_out = f"{sig_res.stdout or ''}\n{sig_res.stderr or ''}"
                            is_adhoc = "Signature=adhoc" in sig_out
                            is_unsigned = (
                                sig_res.returncode != 0
                                and ("not signed" in sig_out.lower() or "code object is not signed" in sig_out.lower())
                                and "Authority=" not in sig_out
                            )
                            if (is_adhoc or is_unsigned) and "Authority=" not in sig_out:
                                subprocess.run(
                                    ["codesign", "--force", "--deep", "--sign", "-", app_bundle],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5
                                )
                        except Exception:
                            pass
                        try:
                            if os.path.exists(lsregister_bin):
                                subprocess.run(
                                    [lsregister_bin, "-f", app_bundle],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5
                                )
                        except Exception:
                            pass
                        _notify_macos_filesystem_changed(app_bundle)
    except Exception:
        pass



