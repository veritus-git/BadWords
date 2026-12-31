#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: gui/views/welcome_hub.py
ROLE: Green Zone Decoupled View Components (Note #031 Stage 2)
DESCRIPTION:
Minimalist dark BadWords Welcome Hub displayed as the default Stage 1 landing
view on Page 0. Provides:
- Crisp inline vector SVG icons rendered at DPR >= 2.0
- 3 interactive action cards (DaVinci Resolve, Local file with drag & drop,
  Continue last project)
- Full-width .bws / .json project import bar with drag & drop
- Searchable Recent Projects table with aligned columns, pin badges, and dark
  per-row context menu (Open, Pin/Unpin, Rename, Export .bws copy, Delete)
- Frameless dark ProjectRenameDialog

Strictly follows BadWords UI invariants:
- Zero system emojis
- Zero native QToolTip / setToolTip()
- Zero permanent QGraphicsOpacityEffect at rest
- Pure ASCII '-' dashes only
"""

from __future__ import annotations

import os
import time
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import config
from gui.components.mixins import FramelessWindowMixin, _BaseDialog, _HAS_QFRAMELESS
from gui.components.titlebar import CustomTitleBar
from gui.utils import _center_on_screen, _txt, is_valid_qobj, render_svg_pixmap
from gui.widgets.file_drop_zone import FileDropZone


# ---------------------------------------------------------------------------
# Color Tokens (BadWords Dark Minimalism)
# ---------------------------------------------------------------------------

HUB_BG = "#121212"
HUB_CARD_BG = "#181818"
HUB_CARD_BG_HOVER = "#1f2321"
HUB_CARD_BG_DRAG = "#1a2820"
HUB_CARD_BG_DISABLED = "#141414"
HUB_CARD_BORDER = "#2b2b2b"
HUB_CARD_BORDER_HOVER = "#2f6b47"
HUB_CARD_BORDER_DRAG = "#2fd072"
HUB_CARD_BORDER_DISABLED = "#222222"

HUB_TABLE_BG = "#171717"
HUB_TABLE_BORDER = "#282828"
HUB_TABLE_HEADER_BG = "#1a1a1a"
HUB_ROW_HOVER_BG = "#1f2321"
HUB_ROW_DIVIDER = "#232323"

HUB_ACCENT = "#2fd072"
HUB_ACCENT_BTN = "#1a7a3e"
HUB_ACCENT_BTN_HOVER = "#23a559"

HUB_TEXT_PRIMARY = "#f0f0f0"
HUB_TEXT_SECONDARY = "#8e8e8e"
HUB_TEXT_MUTED = "#666666"
HUB_TEXT_HEADER = "#787878"

# Shared table column metrics (single source of truth for header + rows)
_COL_PROJECT_STRETCH = 42
_COL_SOURCE_STRETCH = 22
_COL_LENGTH_W = 72
_COL_WORDS_W = 72
_COL_SAVED_W = 136
_COL_ACTIONS_W = 38
_COL_SPACING = 10
_TABLE_PAD_X = 16

_CARD_FIXED_H = 168
_IMPORT_BAR_H = 60
_ROW_FIXED_H = 54
_TABLE_HEADER_H = 34
_EMPTY_STATE_H = 114


# ---------------------------------------------------------------------------
# Crisp Inline Vector SVG Helpers
# ---------------------------------------------------------------------------

def _svg_pixmap(svg_markup: str, size: int, color: str, dpr: float = 2.0):
    eff_dpr = max(2.0, float(dpr or 2.0))
    return render_svg_pixmap(svg_markup, height=size, width=size, color=color, dpr=eff_dpr, is_file=False)


def _svg_icon(svg_markup: str, size: int, color: str, dpr: float = 2.0) -> QIcon:
    pix = _svg_pixmap(svg_markup, size=size, color=color, dpr=dpr)
    return QIcon(pix) if not pix.isNull() else QIcon()


_SVG_RESOLVE_TIMELINE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
  <rect x="3" y="4" width="18" height="4" rx="1.2"/>
  <rect x="3" y="10.5" width="11" height="4" rx="1.2"/>
  <rect x="16" y="10.5" width="5" height="4" rx="1.2"/>
  <rect x="3" y="17" width="15" height="3.5" rx="1.2"/>
  <line x1="12" y1="2.5" x2="12" y2="21.5" stroke-width="1.6"/>
</svg>"""

_SVG_FILE_MEDIA = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
  <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/>
  <polyline points="14 3 14 8 19 8"/>
  <polygon points="10.2 12 10.2 17.2 15 14.6 10.2 12" fill="{color}" stroke="none"/>
</svg>"""

_SVG_CONTINUE_CLOCK = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
  <path d="M3.5 12a8.5 8.5 0 1 0 2.5-6"/>
  <polyline points="3 4 3 8.5 7.5 8.5"/>
  <polyline points="12 7.5 12 12.2 15.2 14"/>
</svg>"""

_SVG_IMPORT_FOLDER = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
  <path d="M3 7a2 2 0 0 1 2-2h4.2l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>
  <line x1="12" y1="10.5" x2="12" y2="16"/>
  <polyline points="9.5 13.5 12 16 14.5 13.5"/>
</svg>"""

_SVG_ARROW_RIGHT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <line x1="5" y1="12" x2="19" y2="12"/>
  <polyline points="13.5 6.5 19 12 13.5 17.5"/>
</svg>"""

_SVG_ARROW_LEFT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <line x1="19" y1="12" x2="5" y2="12"/>
  <polyline points="10.5 6.5 5 12 10.5 17.5"/>
</svg>"""

_SVG_PIN_OUTLINE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
  <path d="M12 17v5"/>
  <path d="M8.5 3.5h7l-.8 5.2 2.8 3.3v1.5h-11V12l2.8-3.3z"/>
</svg>"""

_SVG_PIN_FILLED = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{color}" stroke="{color}" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round">
  <path d="M12 16.5v5.5" fill="none" stroke-width="2"/>
  <path d="M8 3h8l-.9 5.5L18 12v1.8H6V12l2.9-3.5z"/>
</svg>"""

_SVG_MORE_DOTS = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{color}">
  <circle cx="5.5" cy="12" r="2"/>
  <circle cx="12" cy="12" r="2"/>
  <circle cx="18.5" cy="12" r="2"/>
</svg>"""

_SVG_SEARCH = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <circle cx="10.5" cy="10.5" r="6.5"/>
  <line x1="15.5" y1="15.5" x2="20.5" y2="20.5"/>
</svg>"""

_SVG_RESOLVE_BADGE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <circle cx="12" cy="6.8" r="3.4"/>
  <circle cx="7" cy="16.2" r="3.4"/>
  <circle cx="17" cy="16.2" r="3.4"/>
</svg>"""

_SVG_FILE_BADGE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/>
  <polyline points="14 3 14 8 19 8"/>
</svg>"""

_SVG_MENU_OPEN = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
  <path d="M14 4h6v6"/>
  <line x1="10" y1="14" x2="20" y2="4"/>
  <path d="M20 14v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h5"/>
</svg>"""

_SVG_MENU_RENAME = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
  <path d="M12 20h9"/>
  <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>
</svg>"""

_SVG_MENU_EXPORT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
  <path d="M12 3v12"/>
  <polyline points="7.5 10.5 12 15 16.5 10.5"/>
  <path d="M5 19h14"/>
</svg>"""

_SVG_MENU_DELETE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
  <polyline points="3 6 5 6 21 6"/>
  <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>
  <path d="M10 11v6"/>
  <path d="M14 11v6"/>
  <path d="M9 6V4h6v2"/>
</svg>"""


# ---------------------------------------------------------------------------
# Pure Formatting & Filtering Helpers
# ---------------------------------------------------------------------------

def format_duration_compact(seconds) -> str:
    """Format duration in seconds as M:SS or H:MM:SS (or '-' when <= 0)."""
    if isinstance(seconds, bool):
        return "-"
    try:
        total = int(round(float(seconds or 0.0)))
    except (TypeError, ValueError):
        return "-"
    if total <= 0:
        return "-"
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_word_count_compact(count) -> str:
    """Format word count with thin space thousands grouping (or '-' when <= 0)."""
    if isinstance(count, bool):
        return "-"
    try:
        n = int(count or 0)
    except (TypeError, ValueError):
        return "-"
    if n <= 0:
        return "-"
    return f"{n:,}".replace(",", " ")


def format_saved_at_compact(entry: dict) -> str:
    """Return compact YYYY-MM-DD HH:MM from a library entry dict."""
    if not isinstance(entry, dict):
        return "-"
    raw_str = str(entry.get("saved_at_str") or "").strip()
    if len(raw_str) >= 16:
        return raw_str[:16]
    if raw_str:
        return raw_str
    raw_ts = entry.get("saved_at")
    if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool) and raw_ts > 0:
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(raw_ts)))
        except Exception:
            pass
    return "-"


def filter_hub_projects(projects: list[dict], query: str) -> list[dict]:
    """Case-insensitive substring filter across name, Resolve project, timeline, and source files."""
    if not projects:
        return []
    q = str(query or "").strip().lower()
    if not q:
        return list(projects)
    matched: list[dict] = []
    for entry in projects:
        if not isinstance(entry, dict):
            continue
        haystack_parts = [
            str(entry.get("display_name") or ""),
            str(entry.get("resolve_project") or ""),
            str(entry.get("timeline_name") or ""),
        ]
        src_files = entry.get("source_files")
        if isinstance(src_files, (list, tuple)):
            haystack_parts.extend(str(f or "") for f in src_files)
        if q in " ".join(haystack_parts).lower():
            matched.append(entry)
    return matched


def _safe_txt(win, key: str, default: str = "", **kwargs) -> str:
    """Resolve localized string from win.txt with clean fallback."""
    if win is not None and hasattr(win, "txt"):
        try:
            val = win.txt(key)
            if isinstance(val, str) and val and val != key:
                return val.format(**kwargs) if kwargs else val
        except Exception:
            pass
    lang = getattr(win, "lang", "en") if win is not None else "en"
    return _txt(lang, key, default=default, **kwargs)


def _install_shared_tooltip(widget: QWidget, win, text_getter) -> None:
    """Attach hover tooltip routed exclusively through shared_tooltip (never native QToolTip)."""
    from gui.widgets.tooltip import TOOLTIP_DELAY_MS

    timer = QTimer(widget)
    timer.setSingleShot(True)
    timer.setInterval(TOOLTIP_DELAY_MS)

    def _get_tip():
        return getattr(win, "shared_tooltip", None) if win is not None else None

    def _show():
        tip = _get_tip()
        if tip is None or not is_valid_qobj(widget) or not widget.isVisible():
            return
        txt = text_getter() if callable(text_getter) else str(text_getter or "")
        if txt:
            try:
                tip.show_at(widget, txt)
            except Exception:
                pass

    timer.timeout.connect(_show)

    class _Filter(QObject):
        def eventFilter(self, obj, event):
            etype = event.type()
            tip = _get_tip()
            if etype == QEvent.Enter and tip is not None and is_valid_qobj(widget) and widget.isVisible():
                if tip.isVisible():
                    timer.stop()
                    _show()
                else:
                    timer.start()
            elif etype in (QEvent.Leave, QEvent.Hide, QEvent.MouseButtonPress, QEvent.Wheel):
                timer.stop()
                if tip is not None:
                    try:
                        tip.hide()
                    except Exception:
                        pass
            return False

    filt = _Filter(widget)
    widget._bw_hub_tt_filter = filt
    widget._bw_hub_tt_timer = timer
    widget._bw_tooltip_managed = True
    widget.installEventFilter(filt)


def _extract_local_urls(event) -> list[str]:
    mime = event.mimeData() if event is not None else None
    if mime is None or not mime.hasUrls():
        return []
    paths: list[str] = []
    for url in mime.urls():
        if url.isLocalFile():
            lp = url.toLocalFile()
            if lp:
                paths.append(lp)
    return paths


def _filter_media_paths(paths: list[str]) -> list[str]:
    valid: list[str] = []
    for p in paths:
        if os.path.isfile(p) and FileDropZone.is_supported_file(p):
            valid.append(os.path.abspath(p))
    return valid


def _find_project_file_path(paths: list[str]) -> Optional[str]:
    for p in paths:
        if os.path.isfile(p) and p.lower().endswith((".bws", ".json")):
            return os.path.abspath(p)
    return None


# ---------------------------------------------------------------------------
# Small Visual Widgets
# ---------------------------------------------------------------------------

class _HubStatusDot(QWidget):
    """Anti-aliased circular status dot (connected green / disconnected red / muted gray)."""

    def __init__(self, color: str = "#666666", parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        sz = max(6, config.S(7))
        self.setFixedSize(sz, sz)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setBrush(self._color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(self.rect())
        p.end()


class _ElidedLabel(QLabel):
    """Single-line label that always elides from full_text using its real painted width."""

    def __init__(self, text: str = "", parent=None, *, mode=Qt.ElideRight):
        super().__init__("", parent)
        self._full_text = str(text or "")
        self._elide_mode = mode
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._apply_elision()

    def set_full_text(self, text: str) -> None:
        self._full_text = str(text or "")
        self._apply_elision()

    def full_text(self) -> str:
        return self._full_text

    def _apply_elision(self) -> None:
        if not self._full_text:
            super().setText("")
            return
        w = self.contentsRect().width()
        if w <= 2:
            super().setText(self._full_text)
            return
        fm = QFontMetrics(self.font())
        super().setText(fm.elidedText(self._full_text, self._elide_mode, w))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elision()

    def paintEvent(self, event) -> None:
        # Ensure elided text always matches final geometry even on first frame before resizeEvent
        if self._full_text:
            w = self.contentsRect().width()
            if w > 2:
                fm = QFontMetrics(self.font())
                desired = fm.elidedText(self._full_text, self._elide_mode, w)
                if desired != self.text():
                    super().setText(desired)
        super().paintEvent(event)


# ---------------------------------------------------------------------------
# HubActionCard
# ---------------------------------------------------------------------------

class HubActionCard(QFrame):
    """Interactive dark action card for the minimalist Welcome Hub."""

    clicked = Signal()
    filesDropped = Signal(list)

    def __init__(
        self,
        *,
        object_name: str,
        icon_svg: str,
        icon_color: str,
        icon_pill_bg: str,
        title: str,
        description: str,
        show_status_dot: bool = False,
        accept_media_drops: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(config.S(_CARD_FIXED_H))
        self.setMinimumWidth(0)
        self.setCursor(Qt.PointingHandCursor)

        self._icon_svg = icon_svg
        self._icon_color = icon_color
        self._icon_pill_bg = icon_pill_bg
        self._accept_media_drops = bool(accept_media_drops)
        self._hovered = False
        self._drag_active = False
        self._full_status_text = ""

        if self._accept_media_drops:
            self.setAcceptDrops(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(config.S(18), config.S(16), config.S(18), config.S(15))
        lay.setSpacing(0)

        # Icon pill
        pill_sz = config.S(34)
        self._icon_pill = QLabel(self)
        self._icon_pill.setFixedSize(pill_sz, pill_sz)
        self._icon_pill.setAlignment(Qt.AlignCenter)
        self._icon_pill.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay.addWidget(self._icon_pill, 0, Qt.AlignLeft)
        lay.addSpacing(config.S(13))

        # Title
        self._lbl_title = QLabel(title, self)
        self._lbl_title.setWordWrap(True)
        self._lbl_title.setMinimumWidth(0)
        self._lbl_title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_title.setStyleSheet(
            f"color: {HUB_TEXT_PRIMARY}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(11.0)}px; font-weight: bold;"
            f" background: transparent; border: none;"
        )
        lay.addWidget(self._lbl_title)
        lay.addSpacing(config.S(5))

        # Description
        self._lbl_desc = QLabel(description, self)
        self._lbl_desc.setWordWrap(True)
        self._lbl_desc.setMinimumWidth(0)
        self._lbl_desc.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._lbl_desc.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_desc.setStyleSheet(
            f"color: {HUB_TEXT_SECONDARY}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.8)}px; background: transparent; border: none;"
        )
        lay.addWidget(self._lbl_desc)
        lay.addStretch(1)
        lay.addSpacing(config.S(10))

        # Footer row: optional dot + elided status + arrow SVG
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(config.S(6))

        self._status_dot: Optional[_HubStatusDot] = None
        if show_status_dot:
            self._status_dot = _HubStatusDot("#666666", self)
            footer.addWidget(self._status_dot, 0, Qt.AlignVCenter)

        self._lbl_status = _ElidedLabel("", self)
        self._lbl_status.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        footer.addWidget(self._lbl_status, 1, Qt.AlignVCenter)

        self._lbl_arrow = QLabel(self)
        arrow_sz = config.S(15)
        self._lbl_arrow.setFixedSize(arrow_sz, arrow_sz)
        self._lbl_arrow.setAlignment(Qt.AlignCenter)
        self._lbl_arrow.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_arrow.setStyleSheet("background: transparent; border: none;")
        footer.addWidget(self._lbl_arrow, 0, Qt.AlignVCenter)

        lay.addLayout(footer)
        self._status_color = HUB_TEXT_SECONDARY
        self._refresh_visual_state()

    def set_status(self, text: str, *, color: str = HUB_TEXT_SECONDARY, dot_color: Optional[str] = None) -> None:
        self._full_status_text = str(text or "")
        self._status_color = color
        if self._status_dot is not None and dot_color is not None:
            self._status_dot.set_color(dot_color)
        self._update_status_elision()
        self._refresh_status_style()

    def set_enabled_state(self, enabled: bool) -> None:
        self.setEnabled(bool(enabled))
        self.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)
        if not enabled:
            self._hovered = False
            self._drag_active = False
        self._refresh_visual_state()

    def _refresh_status_style(self) -> None:
        col = self._status_color if self.isEnabled() else HUB_TEXT_MUTED
        self._lbl_status.setStyleSheet(
            f"color: {col}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.3)}px; background: transparent; border: none;"
        )

    def _update_status_elision(self) -> None:
        self._lbl_status.set_full_text(self._full_status_text)

    def _refresh_visual_state(self) -> None:
        oname = self.objectName()
        r = config.S(10)
        pill_r = config.S(8)
        icon_sz = config.S(17)
        arrow_sz = config.S(14)

        if not self.isEnabled():
            bg = HUB_CARD_BG_DISABLED
            border = HUB_CARD_BORDER_DISABLED
            title_col = "#707070"
            desc_col = "#565656"
            pill_bg = "#1b1b1b"
            icon_col = "#555555"
            arrow_col = "#444444"
        elif self._drag_active:
            bg = HUB_CARD_BG_DRAG
            border = HUB_CARD_BORDER_DRAG
            title_col = "#ffffff"
            desc_col = "#a8c4b2"
            pill_bg = "#1d3d29"
            icon_col = HUB_ACCENT
            arrow_col = HUB_ACCENT
        elif self._hovered:
            bg = HUB_CARD_BG_HOVER
            border = HUB_CARD_BORDER_HOVER
            title_col = "#ffffff"
            desc_col = "#a6a6a6"
            pill_bg = self._icon_pill_bg
            icon_col = self._icon_color
            arrow_col = HUB_ACCENT
        else:
            bg = HUB_CARD_BG
            border = HUB_CARD_BORDER
            title_col = HUB_TEXT_PRIMARY
            desc_col = HUB_TEXT_SECONDARY
            pill_bg = self._icon_pill_bg
            icon_col = self._icon_color
            arrow_col = "#767676"

        self.setStyleSheet(
            f"QFrame#{oname} {{"
            f"  background-color: {bg};"
            f"  border: 1px solid {border};"
            f"  border-radius: {r}px;"
            f"}}"
        )
        self._icon_pill.setStyleSheet(
            f"background-color: {pill_bg}; border: none; border-radius: {pill_r}px;"
        )
        self._icon_pill.setPixmap(_svg_pixmap(self._icon_svg, size=icon_sz, color=icon_col))
        self._lbl_title.setStyleSheet(
            f"color: {title_col}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(10.8)}px; font-weight: bold;"
            f" background: transparent; border: none;"
        )
        self._lbl_desc.setStyleSheet(
            f"color: {desc_col}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.7)}px; background: transparent; border: none;"
        )
        self._lbl_arrow.setPixmap(_svg_pixmap(_SVG_ARROW_RIGHT, size=arrow_sz, color=arrow_col))
        self._refresh_status_style()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_status_elision()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        if self.isEnabled():
            self._hovered = True
            self._refresh_visual_state()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hovered = False
        self._refresh_visual_state()

    def mouseReleaseEvent(self, event) -> None:
        if self.isEnabled() and event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:
        if self._accept_media_drops and self.isEnabled():
            valid = _filter_media_paths(_extract_local_urls(event))
            if valid:
                self._drag_active = True
                self._refresh_visual_state()
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        if self._drag_active:
            self._drag_active = False
            self._refresh_visual_state()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        was_drag = self._drag_active
        self._drag_active = False
        if was_drag:
            self._refresh_visual_state()
        if self._accept_media_drops and self.isEnabled():
            valid = _filter_media_paths(_extract_local_urls(event))
            if valid:
                self.filesDropped.emit(valid)
                event.acceptProposedAction()
                return
        event.ignore()


# ---------------------------------------------------------------------------
# HubImportBar
# ---------------------------------------------------------------------------

class HubImportBar(QFrame):
    """Full-width slim bar to open or drag-drop a .bws / .json BadWords project."""

    clicked = Signal()
    projectFileDropped = Signal(str)

    def __init__(self, title: str, subtitle: str, parent=None):
        super().__init__(parent)
        self.setObjectName("hub_import_bar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAcceptDrops(True)
        self.setFixedHeight(config.S(_IMPORT_BAR_H))
        self.setCursor(Qt.PointingHandCursor)

        self._hovered = False
        self._drag_active = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(config.S(16), config.S(10), config.S(18), config.S(10))
        lay.setSpacing(config.S(12))

        self._icon_pill = QLabel(self)
        self._icon_pill.setFixedSize(config.S(32), config.S(32))
        self._icon_pill.setAlignment(Qt.AlignCenter)
        self._icon_pill.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay.addWidget(self._icon_pill, 0, Qt.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(config.S(1))

        self._lbl_title = QLabel(title, self)
        self._lbl_title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_title.setStyleSheet(
            f"color: {HUB_TEXT_PRIMARY}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(9.8)}px; font-weight: bold;"
            f" background: transparent; border: none;"
        )
        text_col.addWidget(self._lbl_title)

        self._lbl_sub = QLabel(subtitle, self)
        self._lbl_sub.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_sub.setStyleSheet(
            f"color: {HUB_TEXT_SECONDARY}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.4)}px; background: transparent; border: none;"
        )
        text_col.addWidget(self._lbl_sub)

        lay.addLayout(text_col, 1)

        self._lbl_arrow = QLabel(self)
        self._lbl_arrow.setFixedSize(config.S(15), config.S(15))
        self._lbl_arrow.setAlignment(Qt.AlignCenter)
        self._lbl_arrow.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_arrow.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(self._lbl_arrow, 0, Qt.AlignVCenter)

        self._refresh_visual_state()

    def _refresh_visual_state(self) -> None:
        r = config.S(10)
        if self._drag_active:
            bg = HUB_CARD_BG_DRAG
            border = HUB_CARD_BORDER_DRAG
            pill_bg = "#1d3d29"
            icon_col = HUB_ACCENT
            arrow_col = HUB_ACCENT
        elif self._hovered:
            bg = HUB_CARD_BG_HOVER
            border = HUB_CARD_BORDER_HOVER
            pill_bg = "#202e25"
            icon_col = HUB_ACCENT
            arrow_col = HUB_ACCENT
        else:
            bg = HUB_CARD_BG
            border = HUB_CARD_BORDER
            pill_bg = "#222222"
            icon_col = "#b8b8b8"
            arrow_col = "#767676"

        self.setStyleSheet(
            f"QFrame#hub_import_bar {{"
            f"  background-color: {bg};"
            f"  border: 1px solid {border};"
            f"  border-radius: {r}px;"
            f"}}"
        )
        self._icon_pill.setStyleSheet(
            f"background-color: {pill_bg}; border: none; border-radius: {config.S(7)}px;"
        )
        self._icon_pill.setPixmap(_svg_pixmap(_SVG_IMPORT_FOLDER, size=config.S(16), color=icon_col))
        self._lbl_arrow.setPixmap(_svg_pixmap(_SVG_ARROW_RIGHT, size=config.S(14), color=arrow_col))

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self._hovered = True
        self._refresh_visual_state()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hovered = False
        self._refresh_visual_state()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:
        if _find_project_file_path(_extract_local_urls(event)) is not None:
            self._drag_active = True
            self._refresh_visual_state()
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        if self._drag_active:
            self._drag_active = False
            self._refresh_visual_state()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        was_drag = self._drag_active
        self._drag_active = False
        if was_drag:
            self._refresh_visual_state()
        proj_path = _find_project_file_path(_extract_local_urls(event))
        if proj_path is not None:
            self.projectFileDropped.emit(proj_path)
            event.acceptProposedAction()
            return
        event.ignore()


# ---------------------------------------------------------------------------
# Frameless Dark Rename Dialog
# ---------------------------------------------------------------------------

class ProjectRenameDialog(FramelessWindowMixin, _BaseDialog):
    """Frameless dark modal dialog to rename a library project."""

    def __init__(self, parent, current_name: str, *, lang: str = None):
        super().__init__(parent)
        self.frameless_init(is_popup=True)
        self._new_name = ""
        self._lang = lang or getattr(parent, "lang", None) or getattr(parent, "_lang", None) or "en"

        def _t(key: str, default: str) -> str:
            if parent is not None and hasattr(parent, "txt"):
                try:
                    val = parent.txt(key)
                    if isinstance(val, str) and val and val != key:
                        return val
                except Exception:
                    pass
            return _txt(self._lang, key, default=default)

        self.setStyleSheet(f"""
            QDialog {{ background-color: {config.BG_COLOR}; }}
            #MainInnerFrame {{ background-color: {config.BG_COLOR}; border: 1px solid #2e2e2e; border-radius: 0px; }}
            QLabel {{ color: {config.FG_COLOR}; font-family: "{config.UI_FONT_NAME}"; background: transparent; border: none; }}
            QLabel#lbl_title {{ font-size: {config.FS_PX(13.5)}px; font-weight: bold; color: #f2f2f2; }}
            QLabel#lbl_field {{ font-size: {config.FS_PX(9.2)}px; color: #9a9a9a; }}
            QLineEdit#rename_input {{
                background-color: #141414;
                color: #f0f0f0;
                border: 1px solid #353535;
                border-radius: {config.S(5)}px;
                padding: 0px {config.S(10)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(10.0)}px;
                selection-background-color: #1a7a3e;
                selection-color: #ffffff;
            }}
            QLineEdit#rename_input:focus {{
                border: 1px solid #2fd072;
            }}
            QPushButton {{
                background-color: #242424;
                color: #dcdcdc;
                border: 1px solid #363636;
                padding: {config.S(6)}px {config.S(16)}px;
                border-radius: {config.S(5)}px;
                min-width: {config.S(78)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
                font-weight: bold;
            }}
            QPushButton:hover {{ background-color: #303030; color: #ffffff; }}
            QPushButton#btn_save {{
                background-color: {HUB_ACCENT_BTN};
                border: 1px solid #249b52;
                color: #ffffff;
            }}
            QPushButton#btn_save:hover {{ background-color: {HUB_ACCENT_BTN_HOVER}; }}
            QPushButton#btn_save:disabled {{
                background-color: #1f2a23;
                border: 1px solid #28352c;
                color: #6b7b70;
            }}
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.inner_frame = QFrame(self)
        self.inner_frame.setObjectName("MainInnerFrame")
        outer.addWidget(self.inner_frame)

        root_l = QVBoxLayout(self.inner_frame)
        root_l.setContentsMargins(0, 0, 0, 0)
        root_l.setSpacing(0)

        self._tb = CustomTitleBar(self, self._lang, parent=self.inner_frame)
        if _HAS_QFRAMELESS and getattr(self, "_is_win", False) and hasattr(self, "setTitleBar"):
            self.setTitleBar(self._tb)
        self._tb.btn_min.hide()
        self._tb.btn_max.hide()
        root_l.addWidget(self._tb)

        content = QVBoxLayout()
        content.setContentsMargins(config.S(22), config.S(20), config.S(22), config.S(20))
        content.setSpacing(config.S(10))
        root_l.addLayout(content)

        lbl_title = QLabel(_t("dlg_rename_project_title", "Rename Project"), self.inner_frame)
        lbl_title.setObjectName("lbl_title")
        content.addWidget(lbl_title)

        content.addSpacing(config.S(2))

        lbl_field = QLabel(_t("dlg_rename_project_lbl", "Project name"), self.inner_frame)
        lbl_field.setObjectName("lbl_field")
        content.addWidget(lbl_field)

        self.input_name = QLineEdit(str(current_name or ""), self.inner_frame)
        self.input_name.setObjectName("rename_input")
        self.input_name.setPlaceholderText(_t("dlg_rename_project_ph", "Enter project name..."))
        self.input_name.setFixedSize(config.S(380), config.S(34))
        self.input_name.selectAll()
        content.addWidget(self.input_name)

        content.addSpacing(config.S(8))

        btn_row = QHBoxLayout()
        btn_row.setSpacing(config.S(8))
        btn_row.addStretch()

        self.btn_cancel = QPushButton(_t("btn_cancel", "Cancel"), self.inner_frame)
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_save = QPushButton(_t("btn_save", "Save"), self.inner_frame)
        self.btn_save.setObjectName("btn_save")
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(self.btn_save)

        content.addLayout(btn_row)

        self.input_name.textChanged.connect(self._sync_save_enabled)
        self.input_name.returnPressed.connect(self._on_save)
        self._sync_save_enabled()

        self.adjustSize()
        _center_on_screen(self, self.width(), self.height(), reference_window=parent)

    def _sync_save_enabled(self) -> None:
        valid = bool(self.input_name.text().strip())
        self.btn_save.setEnabled(valid)

    def _on_save(self) -> None:
        cleaned = self.input_name.text().strip()
        if not cleaned:
            return
        self._new_name = cleaned
        self.accept()

    def get_new_name(self) -> str:
        return self._new_name


# ---------------------------------------------------------------------------
# Dark Context Menu & Project Table Row
# ---------------------------------------------------------------------------

def build_project_actions_menu(win, entry: dict, parent=None) -> tuple[QMenu, dict]:
    """Create a dark BadWords-styled context menu for a project row."""
    menu = QMenu(parent)
    menu.setObjectName("hub_project_actions_menu")
    menu.setStyleSheet(f"""
        QMenu#hub_project_actions_menu {{
            background-color: #1c1c1c;
            border: 1px solid #323232;
            border-radius: {config.S(8)}px;
            padding: {config.S(5)}px;
            font-family: "{config.UI_FONT_NAME}";
            font-size: {config.FS_PX(9.2)}px;
            color: #e4e4e4;
        }}
        QMenu#hub_project_actions_menu::item {{
            background-color: transparent;
            padding: {config.S(7)}px {config.S(14)}px;
            border-radius: {config.S(5)}px;
            min-width: {config.S(148)}px;
        }}
        QMenu#hub_project_actions_menu::item:selected {{
            background-color: #24362b;
            color: #ffffff;
        }}
        QMenu#hub_project_actions_menu::separator {{
            height: 1px;
            background: #2c2c2c;
            margin: {config.S(4)}px {config.S(8)}px;
        }}
    """)

    pinned = bool(entry.get("pinned", False))
    ic_sz = config.S(13)
    act_open = menu.addAction(_svg_icon(_SVG_MENU_OPEN, size=ic_sz, color="#b8b8b8"), _safe_txt(win, "menu_proj_open", "Open"))
    act_pin = menu.addAction(
        _svg_icon(_SVG_PIN_OUTLINE if pinned else _SVG_PIN_FILLED, size=ic_sz, color="#b8b8b8" if pinned else HUB_ACCENT),
        _safe_txt(win, "menu_proj_unpin", "Unpin") if pinned else _safe_txt(win, "menu_proj_pin", "Pin to top"),
    )
    act_rename = menu.addAction(_svg_icon(_SVG_MENU_RENAME, size=ic_sz, color="#b8b8b8"), _safe_txt(win, "menu_proj_rename", "Rename..."))
    act_export = menu.addAction(_svg_icon(_SVG_MENU_EXPORT, size=ic_sz, color="#b8b8b8"), _safe_txt(win, "menu_proj_export_copy", "Export .bws copy..."))
    menu.addSeparator()
    act_delete = menu.addAction(_svg_icon(_SVG_MENU_DELETE, size=ic_sz, color="#e05555"), _safe_txt(win, "menu_proj_delete", "Delete"))

    actions = {
        "open": act_open,
        "pin": act_pin,
        "rename": act_rename,
        "export_copy": act_export,
        "delete": act_delete,
    }
    return menu, actions


class HubProjectRow(QFrame):
    """Single aligned row inside the Welcome Hub Recent Projects table."""

    openRequested = Signal(str)
    pinRequested = Signal(str, bool)
    renameRequested = Signal(str)
    exportCopyRequested = Signal(str)
    deleteRequested = Signal(str)

    def __init__(self, win, entry: dict, *, is_last: bool = False, parent=None):
        super().__init__(parent)
        self.win = win
        self.entry = dict(entry or {})
        self.project_id = str(self.entry.get("project_id") or "")
        self._is_last = bool(is_last)
        self._hovered = False
        self._active_menu: Optional[QMenu] = None

        self.setObjectName("hub_project_row")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(config.S(_ROW_FIXED_H))
        self.setCursor(Qt.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(config.S(_TABLE_PAD_X), config.S(7), config.S(_TABLE_PAD_X - 4), config.S(7))
        lay.setSpacing(config.S(_COL_SPACING))

        # ── Col 1: PROJECT (pin + bold name + subtle meta subtitle) ────────
        proj_col = QWidget(self)
        proj_col.setStyleSheet("background: transparent; border: none;")
        proj_col.setMinimumWidth(config.S(140))
        proj_col.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        p_h = QHBoxLayout(proj_col)
        p_h.setContentsMargins(0, 0, 0, 0)
        p_h.setSpacing(config.S(8))

        pinned = bool(self.entry.get("pinned", False))
        self._pin_lbl = QLabel(proj_col)
        pin_sz = config.S(13)
        self._pin_lbl.setFixedSize(pin_sz, pin_sz)
        self._pin_lbl.setAlignment(Qt.AlignCenter)
        if pinned:
            self._pin_lbl.setPixmap(_svg_pixmap(_SVG_PIN_FILLED, size=pin_sz, color=HUB_ACCENT))
        else:
            self._pin_lbl.setPixmap(_svg_pixmap(_SVG_PIN_OUTLINE, size=pin_sz, color="#3f3f3f"))
        self._pin_lbl.setVisible(pinned)
        p_h.addWidget(self._pin_lbl, 0, Qt.AlignVCenter)

        text_v = QVBoxLayout()
        text_v.setContentsMargins(0, 0, 0, 0)
        text_v.setSpacing(config.S(1))

        self._full_name = str(self.entry.get("display_name") or "Untitled Project").strip() or "Untitled Project"
        self._lbl_name = _ElidedLabel(self._full_name, proj_col)
        self._lbl_name.setStyleSheet(
            f"color: {HUB_TEXT_PRIMARY}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(9.4)}px; font-weight: bold;"
            f" background: transparent; border: none;"
        )
        text_v.addWidget(self._lbl_name)

        sub_parts: list[str] = []
        from engine.project_library import format_bytes
        sz_b = int(self.entry.get("size_bytes") or 0)
        if sz_b > 0:
            sub_parts.append(format_bytes(sz_b))
        tl_name = str(self.entry.get("timeline_name") or "").strip()
        src_files = self.entry.get("source_files") or []
        if tl_name and tl_name != self._full_name:
            sub_parts.append(tl_name)
        elif src_files and str(src_files[0]) != self._full_name:
            sub_parts.append(str(src_files[0]))
        self._full_sub = "  -  ".join(sub_parts)
        self._lbl_sub = _ElidedLabel(self._full_sub, proj_col)
        self._lbl_sub.setVisible(bool(self._full_sub))
        self._lbl_sub.setStyleSheet(
            f"color: {HUB_TEXT_MUTED}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(7.9)}px; background: transparent; border: none;"
        )
        text_v.addWidget(self._lbl_sub)
        p_h.addLayout(text_v, 1)
        lay.addWidget(proj_col, _COL_PROJECT_STRETCH)

        # ── Col 2: SOURCE (icon + Resolve project / Local file) ────────────
        src_col = QWidget(self)
        src_col.setStyleSheet("background: transparent; border: none;")
        src_col.setMinimumWidth(config.S(95))
        src_col.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        s_h = QHBoxLayout(src_col)
        s_h.setContentsMargins(0, 0, 0, 0)
        s_h.setSpacing(config.S(6))

        src_type = str(self.entry.get("source_type") or "resolve").lower()
        is_file = (src_type == "file")
        badge_svg = _SVG_FILE_BADGE if is_file else _SVG_RESOLVE_BADGE
        badge_col = "#7ea5c8" if is_file else "#54c986"
        src_icon = QLabel(src_col)
        src_icon.setFixedSize(config.S(14), config.S(14))
        src_icon.setAlignment(Qt.AlignCenter)
        src_icon.setPixmap(_svg_pixmap(badge_svg, size=config.S(13), color=badge_col))
        s_h.addWidget(src_icon, 0, Qt.AlignVCenter)

        if is_file:
            src_label_raw = _safe_txt(win, "hub_source_local_file", "Local file")
        else:
            rp = str(self.entry.get("resolve_project") or "").strip()
            src_label_raw = rp or _safe_txt(win, "hub_source_resolve", "DaVinci Resolve")
        self._full_src = src_label_raw
        self._lbl_src = _ElidedLabel(src_label_raw, src_col)
        self._lbl_src.setStyleSheet(
            f"color: #b4b4b4; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.6)}px; background: transparent; border: none;"
        )
        s_h.addWidget(self._lbl_src, 1, Qt.AlignVCenter)
        lay.addWidget(src_col, _COL_SOURCE_STRETCH)

        # ── Col 3: LENGTH ──────────────────────────────────────────────────
        lbl_len = QLabel(format_duration_compact(self.entry.get("duration_s", 0.0)), self)
        lbl_len.setFixedWidth(config.S(_COL_LENGTH_W))
        lbl_len.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl_len.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lbl_len.setStyleSheet(
            f"color: #9e9e9e; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.6)}px; background: transparent; border: none;"
        )
        lay.addWidget(lbl_len, 0)

        # ── Col 4: WORDS ───────────────────────────────────────────────────
        lbl_words = QLabel(format_word_count_compact(self.entry.get("word_count", 0)), self)
        lbl_words.setFixedWidth(config.S(_COL_WORDS_W))
        lbl_words.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl_words.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lbl_words.setStyleSheet(
            f"color: #9e9e9e; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.6)}px; background: transparent; border: none;"
        )
        lay.addWidget(lbl_words, 0)

        # ── Col 5: SAVED ───────────────────────────────────────────────────
        lbl_saved = QLabel(format_saved_at_compact(self.entry), self)
        lbl_saved.setFixedWidth(config.S(_COL_SAVED_W))
        lbl_saved.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl_saved.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lbl_saved.setStyleSheet(
            f"color: #7c7c7c; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.3)}px; background: transparent; border: none;"
        )
        lay.addWidget(lbl_saved, 0)

        # ── Col 6: Actions (...) button ────────────────────────────────────
        actions_wrap = QWidget(self)
        actions_wrap.setFixedWidth(config.S(_COL_ACTIONS_W))
        actions_wrap.setStyleSheet("background: transparent; border: none;")
        a_h = QHBoxLayout(actions_wrap)
        a_h.setContentsMargins(0, 0, 0, 0)
        a_h.setAlignment(Qt.AlignCenter)

        self.btn_row_menu = QPushButton(actions_wrap)
        self.btn_row_menu.setObjectName("btn_row_menu")
        btn_sz = config.S(26)
        self.btn_row_menu.setFixedSize(btn_sz, btn_sz)
        self.btn_row_menu.setCursor(Qt.PointingHandCursor)
        self.btn_row_menu.setFocusPolicy(Qt.NoFocus)
        self.btn_row_menu.setIcon(_svg_icon(_SVG_MORE_DOTS, size=config.S(14), color="#8c8c8c"))
        self.btn_row_menu.setIconSize(QSize(config.S(14), config.S(14)))
        self.btn_row_menu.setStyleSheet(f"""
            QPushButton#btn_row_menu {{
                background: transparent;
                border: 1px solid transparent;
                border-radius: {config.S(6)}px;
                padding: 0;
            }}
            QPushButton#btn_row_menu:hover {{
                background-color: #2b2b2b;
                border: 1px solid #383838;
            }}
            QPushButton#btn_row_menu:pressed {{
                background-color: #343434;
            }}
        """)
        _install_shared_tooltip(
            self.btn_row_menu,
            win,
            lambda: _safe_txt(win, "hub_row_more_actions", "Project actions"),
        )
        self.btn_row_menu.clicked.connect(self.open_actions_menu)
        a_h.addWidget(self.btn_row_menu)
        lay.addWidget(actions_wrap, 0)

        self._refresh_style()

    def open_actions_menu(self) -> tuple[QMenu, dict]:
        menu, actions = build_project_actions_menu(self.win, self.entry, parent=self)
        self._active_menu = menu

        pinned = bool(self.entry.get("pinned", False))
        actions["open"].triggered.connect(lambda: self.openRequested.emit(self.project_id))
        actions["pin"].triggered.connect(lambda: self.pinRequested.emit(self.project_id, not pinned))
        actions["rename"].triggered.connect(lambda: self.renameRequested.emit(self.project_id))
        actions["export_copy"].triggered.connect(lambda: self.exportCopyRequested.emit(self.project_id))
        actions["delete"].triggered.connect(lambda: self.deleteRequested.emit(self.project_id))

        anchor = self.btn_row_menu.mapToGlobal(QPoint(self.btn_row_menu.width(), self.btn_row_menu.height() + config.S(4)))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(anchor)
        # Align right edge of menu with right edge of button once sizeHint is known
        mw = menu.sizeHint().width()
        menu.move(anchor.x() - mw, anchor.y())
        return menu, actions

    def _refresh_style(self) -> None:
        bg = HUB_ROW_HOVER_BG if self._hovered else "transparent"
        bottom_border = "none" if self._is_last else f"1px solid {HUB_ROW_DIVIDER}"
        rad_bottom = config.S(9) if self._is_last else 0
        self.setStyleSheet(
            f"QFrame#hub_project_row {{"
            f"  background-color: {bg};"
            f"  border: none;"
            f"  border-bottom: {bottom_border};"
            f"  border-bottom-left-radius: {rad_bottom}px;"
            f"  border-bottom-right-radius: {rad_bottom}px;"
            f"}}"
        )

    def _update_elision(self) -> None:
        self._lbl_name._apply_elision()
        self._lbl_sub._apply_elision()
        self._lbl_src._apply_elision()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_elision()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self._hovered = True
        self._refresh_style()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hovered = False
        self._refresh_style()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            btn_rect = self.btn_row_menu.geometry().translated(self.btn_row_menu.parentWidget().pos())
            if not btn_rect.contains(event.pos()):
                self.openRequested.emit(self.project_id)
                event.accept()
                return
        super().mouseReleaseEvent(event)


# ---------------------------------------------------------------------------
# WelcomeHubWidget
# ---------------------------------------------------------------------------

class WelcomeHubWidget(QWidget):
    """Minimalist dark Welcome Hub centered on Page 0 (Stage 1 landing view)."""

    openResolveConfigRequested = Signal()
    openFileConfigRequested = Signal()
    mediaFilesDropped = Signal(list)
    continueProjectRequested = Signal(str)
    importProjectRequested = Signal()
    importProjectFileDropped = Signal(str)

    projectOpenRequested = Signal(str)
    projectPinRequested = Signal(str, bool)
    projectRenameRequested = Signal(str)
    projectExportCopyRequested = Signal(str)
    projectDeleteRequested = Signal(str)

    def __init__(self, win, parent=None, *, branding_widget=None):
        super().__init__(parent)
        self.win = win
        self.setObjectName("welcome_hub")
        self.setStyleSheet("QWidget#welcome_hub { background: transparent; }")
        self._all_projects: list[dict] = []
        self._most_recent_id: str = ""
        self.rows: list[HubProjectRow] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(config.S(24), 0, config.S(24), 0)
        root.setSpacing(0)
        root.setAlignment(Qt.AlignTop)

        self._brand_h = 0
        # ── 1. Branding + Subtitle ─────────────────────────────────────────
        if branding_widget is not None:
            branding_widget.setParent(self)
            branding_widget.setObjectName("hub_welcome_title")
            self._brand_h = max(config.S(36), branding_widget.height())
            h_brand = QHBoxLayout()
            h_brand.setContentsMargins(0, 0, 0, 0)
            h_brand.addStretch()
            h_brand.addWidget(branding_widget)
            h_brand.addStretch()
            root.addLayout(h_brand)
            root.addSpacing(config.S(10))

        self.lbl_hub_subtitle = QLabel(
            _safe_txt(win, "welcome_hub_subtitle", "Edit transcripts, cut silence, or pick up where you left off."),
            self,
        )
        self.lbl_hub_subtitle.setAlignment(Qt.AlignCenter)
        self.lbl_hub_subtitle.setWordWrap(True)
        self.lbl_hub_subtitle.setStyleSheet(
            f"color: {HUB_TEXT_SECONDARY}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(9.8)}px; background: transparent; border: none;"
        )
        root.addWidget(self.lbl_hub_subtitle)
        root.addSpacing(config.S(28))

        # ── 2. Three Primary Action Cards ──────────────────────────────────
        self.hub_cards_row = QWidget(self)
        self.hub_cards_row.setObjectName("hub_cards_row")
        self.hub_cards_row.setStyleSheet("background: transparent;")
        cards_l = QHBoxLayout(self.hub_cards_row)
        cards_l.setContentsMargins(0, 0, 0, 0)
        cards_l.setSpacing(config.S(14))

        self.card_resolve = HubActionCard(
            object_name="hub_card_resolve",
            icon_svg=_SVG_RESOLVE_TIMELINE,
            icon_color="#3fd67e",
            icon_pill_bg="#172b1f",
            title=_safe_txt(win, "welcome_card_resolve_title", "Open DaVinci Resolve"),
            description=_safe_txt(
                win,
                "welcome_card_resolve_desc",
                "Connect to an active timeline for live cuts and clip colors.",
            ),
            show_status_dot=True,
            accept_media_drops=False,
            parent=self.hub_cards_row,
        )
        self.card_resolve.clicked.connect(self.openResolveConfigRequested.emit)
        cards_l.addWidget(self.card_resolve, 1)

        self.card_file = HubActionCard(
            object_name="hub_card_file",
            icon_svg=_SVG_FILE_MEDIA,
            icon_color="#7db4e0",
            icon_pill_bg="#1c242d",
            title=_safe_txt(win, "welcome_card_file_title", "Open local file"),
            description=_safe_txt(
                win,
                "welcome_card_file_desc",
                "Transcribe or cut silence from video or audio on disk, or drop files here.",
            ),
            show_status_dot=False,
            accept_media_drops=True,
            parent=self.hub_cards_row,
        )
        self.card_file.set_status(
            _safe_txt(win, "welcome_card_file_ready", "Drop media or click to browse"),
            color="#8ab2cf",
        )
        self.card_file.clicked.connect(self.openFileConfigRequested.emit)
        self.card_file.filesDropped.connect(self.mediaFilesDropped.emit)
        cards_l.addWidget(self.card_file, 1)

        self.card_continue = HubActionCard(
            object_name="hub_card_continue",
            icon_svg=_SVG_CONTINUE_CLOCK,
            icon_color="#6cd1a2",
            icon_pill_bg="#182722",
            title=_safe_txt(win, "welcome_card_continue_title", "Continue last project"),
            description=_safe_txt(
                win,
                "welcome_card_continue_desc",
                "Jump straight back into your most recently saved session.",
            ),
            show_status_dot=False,
            accept_media_drops=False,
            parent=self.hub_cards_row,
        )
        self.card_continue.clicked.connect(self._on_continue_clicked)
        cards_l.addWidget(self.card_continue, 1)

        # Convenient aliases matching spec
        self.hub_card_resolve = self.card_resolve
        self.hub_card_file = self.card_file
        self.hub_card_continue = self.card_continue

        root.addWidget(self.hub_cards_row)
        root.addSpacing(config.S(12))

        # ── 3. Import Project Bar (.bws / .json) ───────────────────────────
        self.import_bar = HubImportBar(
            _safe_txt(win, "welcome_import_bar_title", "Import a project file"),
            _safe_txt(
                win,
                "welcome_import_bar_desc",
                "Open a .bws or .json BadWords project, or drop it here",
            ),
            parent=self,
        )
        self.hub_import_bar = self.import_bar
        self.import_bar.clicked.connect(self.importProjectRequested.emit)
        self.import_bar.projectFileDropped.connect(self.importProjectFileDropped.emit)
        root.addWidget(self.import_bar)
        root.addSpacing(config.S(26))

        # ── 4. Recent Projects Section ─────────────────────────────────────
        self.hub_recent_section = QWidget(self)
        self.hub_recent_section.setObjectName("hub_recent_section")
        self.hub_recent_section.setStyleSheet("background: transparent;")
        sec_l = QVBoxLayout(self.hub_recent_section)
        sec_l.setContentsMargins(0, 0, 0, 0)
        sec_l.setSpacing(config.S(10))

        # Header row: title + count pill + search input
        hdr_row = QHBoxLayout()
        hdr_row.setContentsMargins(config.S(2), 0, config.S(2), 0)
        hdr_row.setSpacing(config.S(8))

        self._lbl_recent_title = QLabel(_safe_txt(win, "welcome_recent_title", "Recent projects"), self.hub_recent_section)
        self._lbl_recent_title.setStyleSheet(
            f"color: #d6d6d6; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(10.0)}px; font-weight: bold;"
            f" background: transparent; border: none;"
        )
        hdr_row.addWidget(self._lbl_recent_title, 0, Qt.AlignVCenter)

        self._lbl_recent_count = QLabel("0", self.hub_recent_section)
        self._lbl_recent_count.setAlignment(Qt.AlignCenter)
        self._lbl_recent_count.setMinimumWidth(config.S(22))
        self._lbl_recent_count.setFixedHeight(config.S(18))
        self._lbl_recent_count.setStyleSheet(
            f"color: #9e9e9e; background-color: #202020; border: 1px solid #2e2e2e;"
            f" border-radius: {config.S(9)}px; padding: 0px {config.S(6)}px;"
            f" font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(7.9)}px; font-weight: bold;"
        )
        hdr_row.addWidget(self._lbl_recent_count, 0, Qt.AlignVCenter)
        hdr_row.addStretch(1)

        # Compact search input (shown when library has >= 2 projects or active query)
        self._search_wrap = QFrame(self.hub_recent_section)
        self._search_wrap.setObjectName("hub_search_wrap")
        self._search_wrap.setFixedHeight(config.S(28))
        self._search_wrap.setFixedWidth(config.S(210))
        self._search_wrap.setStyleSheet(
            f"QFrame#hub_search_wrap {{"
            f"  background-color: #171717; border: 1px solid #2a2a2a; border-radius: {config.S(6)}px;"
            f"}}"
            f"QFrame#hub_search_wrap:focus-within {{"
            f"  border-color: #2f6b47;"
            f"}}"
        )
        sw_l = QHBoxLayout(self._search_wrap)
        sw_l.setContentsMargins(config.S(8), 0, config.S(6), 0)
        sw_l.setSpacing(config.S(6))

        sw_icon = QLabel(self._search_wrap)
        sw_icon.setFixedSize(config.S(13), config.S(13))
        sw_icon.setAlignment(Qt.AlignCenter)
        sw_icon.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        sw_icon.setPixmap(_svg_pixmap(_SVG_SEARCH, size=config.S(12), color="#6c6c6c"))
        sw_l.addWidget(sw_icon, 0, Qt.AlignVCenter)

        self.search_input = QLineEdit(self._search_wrap)
        self.search_input.setObjectName("hub_search_input")
        self.hub_search_input = self.search_input
        self.search_input.setPlaceholderText(_safe_txt(win, "welcome_recent_search_ph", "Filter projects..."))
        self.search_input.setClearButtonEnabled(False)
        self.search_input.setStyleSheet(
            f"QLineEdit#hub_search_input {{"
            f"  background: transparent; border: none; color: #e2e2e2;"
            f"  font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(8.6)}px;"
            f"  padding: 0;"
            f"}}"
        )
        self.search_input.textChanged.connect(lambda _t: self._rebuild_rows())
        sw_l.addWidget(self.search_input, 1)
        hdr_row.addWidget(self._search_wrap, 0, Qt.AlignVCenter)
        sec_l.addLayout(hdr_row)

        # Rounded table container
        self.recent_table = QFrame(self.hub_recent_section)
        self.recent_table.setObjectName("hub_recent_table")
        self.hub_recent_table = self.recent_table
        self.recent_table.setAttribute(Qt.WA_StyledBackground, True)
        self.recent_table.setStyleSheet(
            f"QFrame#hub_recent_table {{"
            f"  background-color: {HUB_TABLE_BG};"
            f"  border: 1px solid {HUB_TABLE_BORDER};"
            f"  border-radius: {config.S(10)}px;"
            f"}}"
        )
        tbl_l = QVBoxLayout(self.recent_table)
        tbl_l.setContentsMargins(0, 0, 0, 0)
        tbl_l.setSpacing(0)

        # Header bar
        self._table_header = QFrame(self.recent_table)
        self._table_header.setObjectName("hub_table_header")
        self._table_header.setFixedHeight(config.S(_TABLE_HEADER_H))
        self._table_header.setStyleSheet(
            f"QFrame#hub_table_header {{"
            f"  background-color: {HUB_TABLE_HEADER_BG};"
            f"  border: none;"
            f"  border-bottom: 1px solid #262626;"
            f"  border-top-left-radius: {config.S(9)}px;"
            f"  border-top-right-radius: {config.S(9)}px;"
            f"}}"
        )
        th_l = QHBoxLayout(self._table_header)
        th_l.setContentsMargins(config.S(_TABLE_PAD_X), 0, config.S(_TABLE_PAD_X - 4), 0)
        th_l.setSpacing(config.S(_COL_SPACING))

        def _hdr_lbl(text: str, align=Qt.AlignLeft | Qt.AlignVCenter, fixed_w: int = 0) -> QLabel:
            lbl = QLabel(text, self._table_header)
            lbl.setAlignment(align)
            lbl.setStyleSheet(
                f"color: {HUB_TEXT_HEADER}; font-family: '{config.UI_FONT_NAME}';"
                f" font-size: {config.FS_PX(7.4)}px; font-weight: bold;"
                f" letter-spacing: 0.6px; background: transparent; border: none;"
            )
            if fixed_w > 0:
                lbl.setFixedWidth(fixed_w)
            return lbl

        lbl_col_proj = _hdr_lbl(_safe_txt(win, "hub_col_project", "PROJECT"))
        lbl_col_proj.setMinimumWidth(config.S(140))
        th_l.addWidget(lbl_col_proj, _COL_PROJECT_STRETCH)

        lbl_col_src = _hdr_lbl(_safe_txt(win, "hub_col_source", "SOURCE"))
        lbl_col_src.setMinimumWidth(config.S(95))
        th_l.addWidget(lbl_col_src, _COL_SOURCE_STRETCH)

        th_l.addWidget(_hdr_lbl(_safe_txt(win, "hub_col_length", "LENGTH"), Qt.AlignRight | Qt.AlignVCenter, config.S(_COL_LENGTH_W)), 0)
        th_l.addWidget(_hdr_lbl(_safe_txt(win, "hub_col_words", "WORDS"), Qt.AlignRight | Qt.AlignVCenter, config.S(_COL_WORDS_W)), 0)
        th_l.addWidget(_hdr_lbl(_safe_txt(win, "hub_col_saved", "SAVED"), Qt.AlignRight | Qt.AlignVCenter, config.S(_COL_SAVED_W)), 0)
        th_l.addWidget(_hdr_lbl("", Qt.AlignCenter, config.S(_COL_ACTIONS_W)), 0)

        tbl_l.addWidget(self._table_header)

        # Dynamic rows host
        self._rows_container = QWidget(self.recent_table)
        self._rows_container.setStyleSheet("background: transparent; border: none;")
        self._rows_layout = QVBoxLayout(self._rows_container)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(0)
        tbl_l.addWidget(self._rows_container)

        # Empty state widget
        self._empty_state = QWidget(self.recent_table)
        self._empty_state.setFixedHeight(config.S(_EMPTY_STATE_H))
        self._empty_state.setStyleSheet("background: transparent; border: none;")
        es_l = QVBoxLayout(self._empty_state)
        es_l.setContentsMargins(config.S(24), config.S(24), config.S(24), config.S(24))
        es_l.setSpacing(config.S(6))
        es_l.setAlignment(Qt.AlignCenter)

        self._lbl_empty_title = QLabel(_safe_txt(win, "welcome_recent_empty_title", "No projects yet"), self._empty_state)
        self._lbl_empty_title.setAlignment(Qt.AlignCenter)
        self._lbl_empty_title.setStyleSheet(
            f"color: #a8a8a8; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(9.6)}px; font-weight: bold; background: transparent; border: none;"
        )
        es_l.addWidget(self._lbl_empty_title)

        self._lbl_empty_desc = QLabel(
            _safe_txt(
                win,
                "welcome_recent_empty_desc",
                "Projects you analyze or open are saved here automatically for quick access.",
            ),
            self._empty_state,
        )
        self._lbl_empty_desc.setAlignment(Qt.AlignCenter)
        self._lbl_empty_desc.setWordWrap(True)
        self._lbl_empty_desc.setStyleSheet(
            f"color: {HUB_TEXT_MUTED}; font-family: '{config.UI_FONT_NAME}';"
            f" font-size: {config.FS_PX(8.5)}px; background: transparent; border: none;"
        )
        es_l.addWidget(self._lbl_empty_desc)
        tbl_l.addWidget(self._empty_state)

        sec_l.addWidget(self.recent_table)
        root.addWidget(self.hub_recent_section)

        self.refresh(projects=[])
        self.refresh_resolve_status()

    def _on_continue_clicked(self) -> None:
        if self._most_recent_id:
            self.continueProjectRequested.emit(self._most_recent_id)

    def refresh_resolve_status(self) -> None:
        """Update Resolve card strictly from cached state (ZERO blocking RPCs)."""
        win = self.win
        engine = getattr(win, "engine", None)
        os_doc = getattr(engine, "os_doc", None) if engine is not None else None
        rh = getattr(engine, "resolve_handler", None) if engine is not None else None

        installed = False
        if os_doc is not None and hasattr(os_doc, "get_resolve_installation_info"):
            try:
                info = os_doc.get_resolve_installation_info() or {}
                installed = bool(info.get("installed", False))
            except Exception:
                installed = False

        if not installed:
            self.card_resolve.set_enabled_state(False)
            self.card_resolve.set_status(
                _safe_txt(win, "welcome_card_resolve_not_installed", "DaVinci Resolve not detected"),
                color=HUB_TEXT_MUTED,
                dot_color="#555555",
            )
            return

        self.card_resolve.set_enabled_state(True)
        is_conn = False
        is_bridge = False
        proj_name = ""
        if rh is not None:
            try:
                is_conn = bool(rh.is_connected())
            except Exception:
                is_conn = False
            if is_conn:
                try:
                    is_bridge = bool(rh.is_bridge_connected())
                except Exception:
                    is_bridge = False
                try:
                    proj_name = str(rh.get_current_project_name() or "")
                except Exception:
                    proj_name = ""

        if is_conn:
            disp_proj = proj_name or _safe_txt(win, "lbl_active", "Active")
            key = "status_resolve_bridge_connected" if is_bridge else "status_resolve_connected"
            status_txt = _safe_txt(win, key, "Connected: {project}").replace("{project}", disp_proj)
            self.card_resolve.set_status(status_txt, color="#6fd496", dot_color=HUB_ACCENT)
        else:
            status_txt = _safe_txt(win, "status_resolve_not_connected", "DaVinci Resolve not connected")
            self.card_resolve.set_status(status_txt, color="#d97272", dot_color="#e05555")

    def refresh(self, projects: Optional[list[dict]] = None, *, most_recent: Optional[dict] = None) -> None:
        """Refresh Continue card and Recent Projects table."""
        if projects is None:
            lib = getattr(self.win, "project_library", None)
            if lib is not None and hasattr(lib, "list_projects"):
                try:
                    projects = lib.list_projects(pinned_first=True) or []
                except Exception:
                    projects = []
            else:
                projects = []

        self._all_projects = [dict(p) for p in (projects or []) if isinstance(p, dict)]

        # Resolve most recent project (strictly newest saved_at, ignoring pin)
        recent_entry = most_recent if isinstance(most_recent, dict) else None
        if recent_entry is None and self._all_projects:
            recent_entry = max(
                self._all_projects,
                key=lambda e: float(e.get("saved_at") or 0.0),
            )

        if recent_entry and recent_entry.get("project_id"):
            self._most_recent_id = str(recent_entry["project_id"])
            self.card_continue.set_enabled_state(True)
            r_name = str(recent_entry.get("display_name") or "Untitled Project").strip()
            r_when = format_saved_at_compact(recent_entry)
            status = f"{r_name}  -  {r_when}" if r_when != "-" else r_name
            self.card_continue.set_status(status, color="#7ed2aa")
        else:
            self._most_recent_id = ""
            self.card_continue.set_enabled_state(False)
            self.card_continue.set_status(
                _safe_txt(self.win, "welcome_card_continue_empty", "No saved projects yet"),
                color=HUB_TEXT_MUTED,
            )

        self._lbl_recent_count.setText(str(len(self._all_projects)))
        has_query = bool(self.search_input.text().strip())
        self._search_wrap.setVisible(len(self._all_projects) >= 2 or has_query)
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self.rows.clear()

        query = self.search_input.text()
        filtered = filter_hub_projects(self._all_projects, query)

        if not filtered:
            self._rows_container.hide()
            self._rows_container.setFixedHeight(0)
            self._table_header.setVisible(bool(self._all_projects))
            if self._all_projects and query.strip():
                self._lbl_empty_title.setText(
                    _safe_txt(self.win, "welcome_recent_no_match", "No projects match your filter.")
                )
                self._lbl_empty_desc.hide()
            else:
                self._lbl_empty_title.setText(
                    _safe_txt(self.win, "welcome_recent_empty_title", "No projects yet")
                )
                self._lbl_empty_desc.setText(
                    _safe_txt(
                        self.win,
                        "welcome_recent_empty_desc",
                        "Projects you analyze or open are saved here automatically for quick access.",
                    )
                )
                self._lbl_empty_desc.show()
            self._empty_state.show()
            table_h = (config.S(_TABLE_HEADER_H) if self._all_projects else 0) + config.S(_EMPTY_STATE_H) + 2
        else:
            self._empty_state.hide()
            self._table_header.show()
            self._rows_container.show()
            last_idx = len(filtered) - 1
            for i, entry in enumerate(filtered):
                row = HubProjectRow(self.win, entry, is_last=(i == last_idx), parent=self._rows_container)
                row.openRequested.connect(self.projectOpenRequested.emit)
                row.pinRequested.connect(self.projectPinRequested.emit)
                row.renameRequested.connect(self.projectRenameRequested.emit)
                row.exportCopyRequested.connect(self.projectExportCopyRequested.emit)
                row.deleteRequested.connect(self.projectDeleteRequested.emit)
                self._rows_layout.addWidget(row)
                self.rows.append(row)
            rows_h = len(filtered) * config.S(_ROW_FIXED_H)
            self._rows_container.setFixedHeight(rows_h)
            table_h = config.S(_TABLE_HEADER_H) + rows_h + 2

        self.recent_table.setFixedHeight(table_h)
        self._rows_layout.invalidate()
        self._rows_layout.activate()
        self.hub_recent_section.layout().invalidate()
        self.hub_recent_section.layout().activate()
        self.layout().invalidate()
        self.layout().activate()
        self.updateGeometry()
        parent_page = getattr(self.win, "welcome_page", None)
        if parent_page is not None and is_valid_qobj(parent_page) and hasattr(parent_page, "_sync_hub_layout"):
            try:
                parent_page._sync_hub_layout()
            except Exception:
                pass

    def compute_hub_height(self) -> int:
        """Exact deterministic Hub height across all scales (never clips cards or rows)."""
        brand_block = (self._brand_h + config.S(10)) if self._brand_h > 0 else 0
        sub_h = max(config.S(18), self.lbl_hub_subtitle.sizeHint().height())
        cards_h = config.S(_CARD_FIXED_H)
        bar_h = config.S(_IMPORT_BAR_H)
        hdr_h = max(config.S(28), self._lbl_recent_title.sizeHint().height())
        table_h = max(self.recent_table.height(), config.S(_EMPTY_STATE_H) + 2)
        total = (
            brand_block
            + sub_h
            + config.S(28)
            + cards_h
            + config.S(12)
            + bar_h
            + config.S(26)
            + hdr_h
            + config.S(10)
            + table_h
            + config.S(8)
        )
        return max(total, self.layout().sizeHint().height())

    def refresh_elisions(self) -> None:
        for card in (self.card_resolve, self.card_file, self.card_continue):
            card._update_status_elision()
        for row in self.rows:
            row._update_elision()
