#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: tooltip.py
ROLE: GUI Widget (Single Source of Truth)
DESCRIPTION:
Unified dark-IDE tooltip engine with mathematically symmetric padding, balanced
line wrapping, forced structured TooltipSpec rendering, shared hover scheduling,
and multi-monitor screen clamping. Zero native OS QToolTip popups.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Sequence, Tuple, Union

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QObject
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QGuiApplication,
    QImage,
    QPainter,
    QPen,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QApplication, QWidget

import config

try:
    from shiboken6 import isValid as _shiboken_is_valid
except Exception:
    _shiboken_is_valid = None


# Visual Palette & Layout Constants (logical px unless noted)
TOOLTIP_BG = "#1e1e1e"
TOOLTIP_FG = "#d4d4d4"
TOOLTIP_NOTE_FG = "#b8b8b8"
TOOLTIP_BORDER = "#3c3c3c"

TOOLTIP_DELAY_MS = 380
TOOLTIP_MAX_WIDTH = 340
TOOLTIP_RAW_MAX_WIDTH = 420
TOOLTIP_PAD_X = 10
TOOLTIP_PAD_Y = 7
TOOLTIP_PARA_GAP = 6
TOOLTIP_LINE_HEIGHT_PCT = 122
TOOLTIP_EDGE_MARGIN = 10
TOOLTIP_SIDE_GAP = 6
TOOLTIP_BORDER_WIDTH = 1

_RAW_RE = re.compile(
    r"^\s*(?:<!--\s*raw(?:\s+width=(\d+))?\s*-->|<raw(?:\s+width=(\d+))?>)(.*?)(?:</raw>)?$",
    flags=re.DOTALL | re.IGNORECASE,
)
_BR_RE = re.compile(r"<br\s*/?>", flags=re.IGNORECASE)
_BLOCK_TAG_RE = re.compile(r"</?(?:p|div)(?:\s+[^>]*)?>", flags=re.IGNORECASE)
_INLINE_TAG_RE = re.compile(r"</?(?:b|i|strong|em|span)(?:\s+[^>]*)?>", flags=re.IGNORECASE)
_WS_RE = re.compile(r"[ \t\f\v]+")
_NEWLINE_RE = re.compile(r"\s*\n+\s*")

# CJK / Kana / Hangul / fullwidth punctuation ranges for clean line-break collapsing
def _is_cjk_char(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch)
    return (
        0x2E80 <= cp <= 0x2EFF
        or 0x3000 <= cp <= 0x303F
        or 0x3040 <= cp <= 0x30FF
        or 0x3100 <= cp <= 0x312F
        or 0x3200 <= cp <= 0x33FF
        or 0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xAC00 <= cp <= 0xD7AF
        or 0xF900 <= cp <= 0xFAFF
        or 0xFE30 <= cp <= 0xFE4F
        or 0xFF00 <= cp <= 0xFFEF
    )


def _is_qt_valid(obj) -> bool:
    if obj is None:
        return False
    if _shiboken_is_valid is not None:
        try:
            return bool(_shiboken_is_valid(obj))
        except RuntimeError:
            return False
        except TypeError:
            return True
    return True


def _collapse_newlines(text: str) -> str:
    """Replaces line breaks with spaces for Latin/Cyrillic or empty string between CJK chars."""
    if "\n" not in text:
        return _WS_RE.sub(" ", text).strip()
    out = []
    pos = 0
    for m in _NEWLINE_RE.finditer(text):
        before = text[pos:m.start()]
        out.append(before)
        prev_ch = before[-1] if before else (out[-1][-1] if out and out[-1] else "")
        next_ch = text[m.end():m.end() + 1]
        if _is_cjk_char(prev_ch) and _is_cjk_char(next_ch):
            pass
        elif prev_ch and next_ch:
            out.append(" ")
        pos = m.end()
    out.append(text[pos:])
    return _WS_RE.sub(" ", "".join(out)).strip()


def normalize_plain_text(text: str) -> str:
    """Normalizes plain tooltip text: removes manual line breaks & simple HTML wrappers."""
    if not text:
        return ""
    s = str(text)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _BR_RE.sub("\n", s)
    s = _BLOCK_TAG_RE.sub("\n", s)
    s = _INLINE_TAG_RE.sub("", s)
    return _collapse_newlines(s)


def _get_current_scale() -> float:
    sf = getattr(config, "SCALE_FACTOR", None)
    if sf is None:
        return 1.0
    try:
        return float(sf)
    except Exception:
        return 1.0


def _get_screen_avail(pos: Optional[QPoint] = None, widget: Optional[QWidget] = None) -> Optional[QRect]:
    scr = None
    if pos is not None:
        try:
            scr = QGuiApplication.screenAt(pos)
        except Exception:
            scr = None
    if scr is None and widget is not None and _is_qt_valid(widget):
        try:
            scr = widget.screen()
        except Exception:
            scr = None
    if scr is None:
        try:
            scr = QGuiApplication.primaryScreen()
        except Exception:
            scr = None
    if scr is None:
        return None
    return scr.availableGeometry()


def _doc_line_count(doc: QTextDocument) -> int:
    total = 0
    blk = doc.begin()
    while blk.isValid():
        lay = blk.layout()
        if lay is not None:
            total += max(1, lay.lineCount())
        else:
            total += 1
        blk = blk.next()
    return max(1, total)


def _measure_ink_bounds(
    doc: QTextDocument,
    render_w: int,
    render_h: int,
    dpr: float = 1.0,
) -> Optional[Tuple[float, float, float, float]]:
    """
    Renders doc onto a transparent Alpha8/ARGB32 buffer at the given DPR and returns the
    tight logical ink bounding box (x_min, y_min, x_max_excl, y_max_excl).
    """
    eff_dpr = max(1.0, float(dpr or 1.0))
    pad_guard = 8
    pw = max(16, int(math.ceil((render_w + pad_guard * 2) * eff_dpr)))
    ph = max(16, int(math.ceil((render_h + pad_guard * 2) * eff_dpr)))
    # Cap safety guard against extreme runaway inputs
    if pw > 2400 or ph > 3200:
        return None

    img = QImage(pw, ph, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    img.setDevicePixelRatio(eff_dpr)

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.translate(pad_guard, pad_guard)
    doc.drawContents(p)
    p.end()

    alpha = img.convertToFormat(QImage.Format_Alpha8)
    w = alpha.width()
    h = alpha.height()
    bpl = alpha.bytesPerLine()
    mv = memoryview(alpha.constBits())
    zero_row = b"\x00" * w

    top = -1
    for y in range(h):
        off = y * bpl
        if mv[off:off + w].tobytes() != zero_row:
            top = y
            break
    if top < 0:
        return None

    bottom = top
    for y in range(h - 1, top - 1, -1):
        off = y * bpl
        if mv[off:off + w].tobytes() != zero_row:
            bottom = y
            break

    left = w
    right = -1
    for y in range(top, bottom + 1):
        off = y * bpl
        row = mv[off:off + w].tobytes()
        if row == zero_row:
            continue
        first_nz = len(row) - len(row.lstrip(b"\x00"))
        if first_nz < left:
            left = first_nz
        last_nz = len(row.rstrip(b"\x00")) - 1
        if last_nz > right:
            right = last_nz

    if right < left:
        return None

    return (
        (left / eff_dpr) - pad_guard,
        (top / eff_dpr) - pad_guard,
        ((right + 1) / eff_dpr) - pad_guard,
        ((bottom + 1) / eff_dpr) - pad_guard,
    )


def _has_text(val) -> bool:
    return bool(val is not None and str(val).strip())


def _bullet_has_text(item) -> bool:
    if isinstance(item, (tuple, list)):
        if len(item) >= 2:
            return _has_text(item[0]) or _has_text(item[1])
        return any(_has_text(x) for x in item)
    return _has_text(item)


@dataclass
class TooltipSpec:
    """Forced structured tooltip specification with balanced auto-wrapping."""

    title: str = ""
    paragraphs: Tuple[str, ...] = ()
    section_title: str = ""
    bullets: Tuple[Union[Tuple[str, str], str], ...] = ()
    note: str = ""
    max_width: int = 0
    extra_sections: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()

    def is_empty(self) -> bool:
        return not (
            _has_text(self.title)
            or any(_has_text(p) for p in self.paragraphs)
            or _has_text(self.section_title)
            or any(_bullet_has_text(b) for b in self.bullets)
            or _has_text(self.note)
            or any(
                _has_text(hdr) or any(_has_text(sp) for sp in paras)
                for hdr, paras in self.extra_sections
            )
        )


TooltipContent = Union[str, TooltipSpec]

_TOOLTIP_FORMATTERS: Dict[str, Callable[[Callable[[str], str]], Optional[TooltipSpec]]] = {}
_DEFAULT_SPECS_LOADED = False
_FALLBACK_TOOLTIPS: Dict[int, "IDETooltip"] = {}


def set_tooltip_spec(widget: QWidget, spec_or_callable) -> None:
    """Attaches a TooltipSpec (or zero-arg callable returning one) directly to *widget*."""
    if widget is None:
        return
    widget._bw_tooltip_spec = spec_or_callable


def get_tooltip_spec(widget: QWidget) -> Optional[TooltipSpec]:
    """Resolves a TooltipSpec attached to *widget*, calling it if callable."""
    if widget is None or not _is_qt_valid(widget):
        return None
    raw = getattr(widget, "_bw_tooltip_spec", None)
    if raw is None:
        return None
    try:
        spec = raw() if callable(raw) else raw
    except Exception:
        return None
    return spec if isinstance(spec, TooltipSpec) else None


def register_tooltip_formatter(
    key: str,
    builder_fn: Callable[[Callable[[str], str]], Optional[TooltipSpec]],
) -> None:
    """Registers a structured TooltipSpec builder for an i18n tooltip key."""
    if key and callable(builder_fn):
        _TOOLTIP_FORMATTERS[str(key)] = builder_fn


def format_tooltip_key(key: str, txt_fn: Callable[[str], str]) -> Optional[TooltipSpec]:
    """Returns a TooltipSpec for *key* if a formatter is registered, else None."""
    global _DEFAULT_SPECS_LOADED
    if not key or not callable(txt_fn):
        return None
    if not _DEFAULT_SPECS_LOADED:
        _DEFAULT_SPECS_LOADED = True
        try:
            from gui.widgets.tooltip_specs import ensure_default_tooltip_specs
            ensure_default_tooltip_specs()
        except Exception:
            pass
    builder = _TOOLTIP_FORMATTERS.get(key)
    if builder is None:
        return None
    try:
        spec = builder(txt_fn)
        return spec if isinstance(spec, TooltipSpec) and not spec.is_empty() else None
    except Exception:
        return None


def resolve_tooltip_widget(widget: Optional[QWidget] = None, create: bool = True) -> Optional["IDETooltip"]:
    """
    Finds the active shared IDETooltip on *widget*'s window/parent chain, or returns a
    single cached app-level fallback IDETooltip (always mouse-transparent).
    """
    if widget is not None and _is_qt_valid(widget):
        candidates = []
        try:
            candidates.append(widget)
            win = widget.window() if hasattr(widget, "window") else None
            if win is not None:
                candidates.append(win)
            par = widget.parentWidget() if hasattr(widget, "parentWidget") else (
                widget.parent() if hasattr(widget, "parent") else None
            )
            if par is not None:
                candidates.append(par)
                pwin = par.window() if hasattr(par, "window") else None
                if pwin is not None:
                    candidates.append(pwin)
        except Exception:
            pass
        for cand in candidates:
            if not _is_qt_valid(cand):
                continue
            for attr in ("shared_tooltip", "_local_tooltip", "_local_ide_tooltip", "_local_vol_tooltip"):
                tip = getattr(cand, attr, None)
                if tip is not None and _is_qt_valid(tip) and hasattr(tip, "show_global"):
                    return tip
            for host_attr in ("main_window", "parent_gui"):
                host = getattr(cand, host_attr, None)
                if host is not None:
                    tip = getattr(host, "shared_tooltip", None)
                    if tip is not None and _is_qt_valid(tip) and hasattr(tip, "show_global"):
                        return tip

    app = QApplication.instance()
    app_key = id(app) if app is not None else 0
    fallback = _FALLBACK_TOOLTIPS.get(app_key)
    if fallback is not None and _is_qt_valid(fallback):
        return fallback
    if not create:
        return None
    fallback = IDETooltip()
    _FALLBACK_TOOLTIPS[app_key] = fallback
    return fallback


class TooltipScheduler(QObject):
    """
    Single-shot hover scheduler shared across custom widgets.
    If a tooltip is already visible and the cursor moves directly to another hovered item,
    updates immediately (0ms) instead of flickering off.
    """

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)
        self._owner = None
        self._key = None
        self._content: Optional[TooltipContent] = None
        self._mode: str = "global"
        self._pos: Optional[QPoint] = None
        self._anchor: Optional[QWidget] = None
        self._is_right_side: bool = False
        self._tip_override: Optional["IDETooltip"] = None

    def _resolve_tip(self) -> Optional["IDETooltip"]:
        if self._tip_override is not None and _is_qt_valid(self._tip_override):
            return self._tip_override
        w = self._anchor if _is_qt_valid(self._anchor) else (
            self._owner if isinstance(self._owner, QWidget) and _is_qt_valid(self._owner) else None
        )
        return resolve_tooltip_widget(w)

    def _is_currently_visible(self) -> bool:
        tip = self._resolve_tip()
        try:
            return bool(tip is not None and _is_qt_valid(tip) and tip.isVisible())
        except Exception:
            return False

    def schedule_global(
        self,
        owner,
        key,
        content: TooltipContent,
        pos: QPoint,
        delay_ms: int = TOOLTIP_DELAY_MS,
        tip_widget: Optional["IDETooltip"] = None,
    ) -> None:
        if not content or (isinstance(content, TooltipSpec) and content.is_empty()):
            self.cancel(owner)
            return
        self._owner = owner
        self._key = key
        self._content = content
        self._mode = "global"
        self._pos = QPoint(pos) if pos is not None else QCursor.pos()
        self._anchor = None
        self._tip_override = tip_widget
        if self._is_currently_visible():
            self._timer.stop()
            self._flush()
            return
        self._timer.start(max(0, int(delay_ms)))

    def schedule_beside(
        self,
        owner,
        key,
        content: TooltipContent,
        anchor: QWidget,
        is_right_side: bool = False,
        delay_ms: int = TOOLTIP_DELAY_MS,
        tip_widget: Optional["IDETooltip"] = None,
    ) -> None:
        if not content or (isinstance(content, TooltipSpec) and content.is_empty()):
            self.cancel(owner)
            return
        self._owner = owner
        self._key = key
        self._content = content
        self._mode = "beside"
        self._anchor = anchor
        self._is_right_side = bool(is_right_side)
        self._pos = None
        self._tip_override = tip_widget
        if self._is_currently_visible():
            self._timer.stop()
            self._flush()
            return
        self._timer.start(max(0, int(delay_ms)))

    def update_if_visible(
        self,
        owner,
        key,
        content: TooltipContent,
        pos: Optional[QPoint] = None,
        anchor: Optional[QWidget] = None,
        is_right_side: bool = False,
        tip_widget: Optional["IDETooltip"] = None,
    ) -> bool:
        if not self._is_currently_visible():
            return False
        self._owner = owner
        self._key = key
        self._content = content
        self._tip_override = tip_widget
        if anchor is not None:
            self._mode = "beside"
            self._anchor = anchor
            self._is_right_side = bool(is_right_side)
            self._pos = None
        else:
            self._mode = "global"
            self._pos = QPoint(pos) if pos is not None else QCursor.pos()
            self._anchor = None
        self._flush()
        return True

    def cancel(self, owner=None) -> None:
        if owner is not None and self._owner is not None and owner is not self._owner:
            return
        self._timer.stop()
        self._owner = None
        self._key = None
        self._content = None
        self._pos = None
        self._anchor = None

    def hide_now(self, owner=None, tip_widget: Optional["IDETooltip"] = None) -> None:
        if owner is not None and self._owner is not None and owner is not self._owner:
            return
        tip = tip_widget if (tip_widget is not None and _is_qt_valid(tip_widget)) else self._resolve_tip()
        self.cancel(owner=None)
        if tip is not None and _is_qt_valid(tip):
            try:
                tip.hide()
            except Exception:
                pass

    def _flush(self) -> None:
        content = self._content
        if not content or (isinstance(content, TooltipSpec) and content.is_empty()):
            return
        owner = self._owner
        if isinstance(owner, QWidget):
            if not _is_qt_valid(owner) or not owner.isVisible():
                self.cancel()
                return
        tip = self._resolve_tip()
        if tip is None or not _is_qt_valid(tip):
            return
        if self._mode == "beside":
            anchor = self._anchor
            if not _is_qt_valid(anchor) or not anchor.isVisible():
                self.cancel()
                return
            tip.show_at(anchor, content, is_right_side=self._is_right_side)
        else:
            pos = self._pos if self._pos is not None else QCursor.pos()
            tip.show_global(content, pos)


class IDETooltip(QWidget):
    """
    Unified dark-IDE tooltip widget with custom paintEvent, pixel-symmetric padding,
    balanced wrapping, TooltipSpec forced layouts, and multi-monitor clamping.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.ToolTip
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setFocusPolicy(Qt.NoFocus)

        self._raw_content: TooltipContent = ""
        self._doc: Optional[QTextDocument] = None
        self._crop_x: float = 0.0
        self._crop_y: float = 0.0
        self._last_scale: float = -1.0
        self._last_font_name: str = ""

        self.pad_h: int = TOOLTIP_PAD_X
        self.pad_v: int = TOOLTIP_PAD_Y
        self.border_w: int = TOOLTIP_BORDER_WIDTH
        self.para_gap: int = TOOLTIP_PARA_GAP
        self._font: QFont = QFont()

        self.refresh_scale()

    # ------------------------------------------------------------------
    # Scaling & Compatibility API
    # ------------------------------------------------------------------

    def refresh_scale(self) -> None:
        self._last_scale = _get_current_scale()
        self._last_font_name = str(getattr(config, "UI_FONT_NAME", "Ubuntu Sans") or "Ubuntu Sans")
        self.pad_h = config.S(TOOLTIP_PAD_X)
        self.pad_v = config.S(TOOLTIP_PAD_Y)
        self.border_w = TOOLTIP_BORDER_WIDTH
        self.para_gap = config.S(TOOLTIP_PARA_GAP)

        font = QFont(self._last_font_name)
        font.setPixelSize(config.FS_PX(9))
        self._font = font
        self.setFont(font)

    def _ensure_scale_fresh(self) -> None:
        cur_scale = _get_current_scale()
        cur_font = str(getattr(config, "UI_FONT_NAME", "Ubuntu Sans") or "Ubuntu Sans")
        if abs(cur_scale - self._last_scale) > 1e-4 or cur_font != self._last_font_name:
            self.refresh_scale()

    def setWordWrap(self, _wrap: bool) -> None:
        # Always wraps according to the unified engine rules.
        return None

    def text(self) -> str:
        if isinstance(self._raw_content, TooltipSpec):
            parts = []
            if self._raw_content.title:
                parts.append(self._raw_content.title)
            parts.extend(p for p in self._raw_content.paragraphs if p)
            if self._raw_content.section_title:
                parts.append(self._raw_content.section_title)
            for b in self._raw_content.bullets:
                if isinstance(b, (tuple, list)):
                    if len(b) >= 2:
                        parts.append(f"{b[0]} {b[1]}".strip())
                    elif len(b) == 1:
                        parts.append(str(b[0]).strip())
                else:
                    parts.append(str(b))
            for sec_hdr, sec_paras in self._raw_content.extra_sections:
                if sec_hdr:
                    parts.append(sec_hdr)
                parts.extend(p for p in sec_paras if p)
            if self._raw_content.note:
                parts.append(self._raw_content.note)
            return "\n".join(parts)
        return str(self._raw_content or "")

    def setText(self, content: TooltipContent) -> None:
        self.prepare_content(content)

    def hide_tooltip(self) -> None:
        self.hide()

    # ------------------------------------------------------------------
    # Document Builders
    # ------------------------------------------------------------------

    def _new_doc(self) -> QTextDocument:
        doc = QTextDocument()
        doc.setDefaultFont(self._font)
        doc.setDocumentMargin(0.0)
        return doc

    def _make_block_fmt(
        self,
        bottom_margin: float = 0.0,
        left_margin: float = 0.0,
        text_indent: float = 0.0,
    ) -> QTextBlockFormat:
        bf = QTextBlockFormat()
        bf.setTopMargin(0.0)
        bf.setBottomMargin(float(bottom_margin))
        bf.setLeftMargin(float(left_margin))
        bf.setTextIndent(float(text_indent))
        bf.setLineHeight(float(TOOLTIP_LINE_HEIGHT_PCT), QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        return bf

    def _make_char_fmt(self, color: str = TOOLTIP_FG, bold: bool = False, italic: bool = False) -> QTextCharFormat:
        cf = QTextCharFormat()
        cf.setFont(self._font)
        cf.setFontWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
        cf.setFontItalic(bool(italic))
        cf.setForeground(QColor(color))
        return cf

    def _build_plain_doc(self, plain: str) -> QTextDocument:
        doc = self._new_doc()
        cur = QTextCursor(doc)
        cur.setBlockFormat(self._make_block_fmt(bottom_margin=0.0))
        cur.setCharFormat(self._make_char_fmt(TOOLTIP_FG))
        cur.insertText(plain)
        return doc

    def _build_spec_doc(self, spec: TooltipSpec) -> Optional[QTextDocument]:
        doc = self._new_doc()
        cur = QTextCursor(doc)

        blocks = []
        if _has_text(spec.title):
            blocks.append(("title", str(spec.title).strip()))
        for p in spec.paragraphs:
            pc = normalize_plain_text(p)
            if pc:
                blocks.append(("para", pc))
        if _has_text(spec.section_title):
            blocks.append(("section_title", str(spec.section_title).strip()))
        for item in spec.bullets:
            if isinstance(item, (tuple, list)):
                if len(item) >= 2:
                    lbl = str(item[0]).strip()
                    val = str(item[1]).strip()
                    if lbl or val:
                        blocks.append(("bullet_pair", (lbl, val)))
                elif len(item) == 1:
                    bc = normalize_plain_text(str(item[0]))
                    if bc:
                        blocks.append(("bullet", bc))
            else:
                bc = normalize_plain_text(str(item))
                if bc:
                    blocks.append(("bullet", bc))
        for sec_hdr, sec_paras in spec.extra_sections:
            if _has_text(sec_hdr):
                blocks.append(("section_title", str(sec_hdr).strip()))
            for sp in sec_paras:
                spc = normalize_plain_text(sp)
                if spc:
                    blocks.append(("para", spc))
        if spec.note:
            nc = normalize_plain_text(spec.note)
            if nc:
                blocks.append(("note", nc))

        if not blocks:
            return None

        bullet_indent = float(config.S(11))
        sub_gap = float(max(2, config.S(3)))
        bullet_gap = float(max(1, config.S(2)))
        para_gap = float(self.para_gap)

        for idx, (kind, payload) in enumerate(blocks):
            is_last = idx == len(blocks) - 1
            next_kind = blocks[idx + 1][0] if not is_last else ""

            if is_last:
                bm = 0.0
            elif kind == "title":
                bm = sub_gap if next_kind in ("bullet", "bullet_pair") else para_gap
            elif kind == "section_title":
                bm = sub_gap
            elif kind in ("bullet", "bullet_pair"):
                bm = bullet_gap if next_kind in ("bullet", "bullet_pair") else para_gap
            else:
                bm = para_gap

            if idx > 0:
                cur.insertBlock()

            if kind in ("bullet", "bullet_pair"):
                cur.setBlockFormat(self._make_block_fmt(
                    bottom_margin=bm,
                    left_margin=bullet_indent,
                    text_indent=-bullet_indent,
                ))
                cur.setCharFormat(self._make_char_fmt(TOOLTIP_FG, bold=False))
                cur.insertText("\u2022 ")
                if kind == "bullet_pair":
                    lbl, val = payload
                    cur.setCharFormat(self._make_char_fmt(TOOLTIP_FG, bold=False))
                    if lbl:
                        cur.insertText(lbl + (" " if not lbl.endswith(("\uff1a", " ")) else ""))
                    cur.setCharFormat(self._make_char_fmt(TOOLTIP_FG, bold=True))
                    cur.insertText(val)
                else:
                    cur.insertText(payload)
            elif kind in ("title", "section_title"):
                cur.setBlockFormat(self._make_block_fmt(bottom_margin=bm))
                cur.setCharFormat(self._make_char_fmt(TOOLTIP_FG, bold=True))
                cur.insertText(payload)
            elif kind == "note":
                cur.setBlockFormat(self._make_block_fmt(bottom_margin=bm))
                cur.setCharFormat(self._make_char_fmt(TOOLTIP_NOTE_FG, italic=True))
                cur.insertText(payload)
            else:
                cur.setBlockFormat(self._make_block_fmt(bottom_margin=bm))
                cur.setCharFormat(self._make_char_fmt(TOOLTIP_FG))
                cur.insertText(payload)

        return doc

    def _build_raw_doc(self, raw_html: str) -> QTextDocument:
        doc = self._new_doc()
        doc.setHtml(
            f"<div style=\"color:{TOOLTIP_FG}; font-family:'{self._last_font_name}'; "
            f"font-size:{config.FS_PX(9)}px;\">{raw_html}</div>"
        )
        # Apply consistent proportional line height and zero bottom margin on last block
        cur = QTextCursor(doc)
        blk = doc.begin()
        last_blk = doc.lastBlock()
        while blk.isValid():
            cur.setPosition(blk.position())
            bf = blk.blockFormat()
            bf.setLineHeight(
                float(TOOLTIP_LINE_HEIGHT_PCT),
                QTextBlockFormat.LineHeightTypes.ProportionalHeight.value,
            )
            if blk == last_blk:
                bf.setBottomMargin(0.0)
            cur.setBlockFormat(bf)
            blk = blk.next()
        return doc

    # ------------------------------------------------------------------
    # Width Balancing & Symmetric Ink Measurement
    # ------------------------------------------------------------------

    def _max_content_width(self, logical_cap: int, screen_pos: Optional[QPoint] = None) -> int:
        edge = config.S(TOOLTIP_EDGE_MARGIN)
        outer_cap = config.S(logical_cap)
        avail = _get_screen_avail(pos=screen_pos, widget=self)
        if avail is not None:
            outer_cap = min(outer_cap, max(config.S(140), avail.width() - 2 * edge))
        chrome = 2 * (self.border_w + self.pad_h)
        return max(config.S(80), outer_cap - chrome)

    def _balance_doc_width(self, doc: QTextDocument, max_content_w: int, min_ratio: float = 0.58) -> None:
        doc.setTextWidth(-1.0)
        ideal_w = doc.idealWidth()
        if ideal_w <= float(max_content_w):
            # Snug single-line fit with tiny safety cushion so Qt never wraps unexpectedly
            doc.setTextWidth(float(math.ceil(ideal_w) + 2))
            return

        doc.setTextWidth(float(max_content_w))
        target_lines = _doc_line_count(doc)

        lo = max(config.S(80), int(math.floor(max_content_w * min_ratio)))
        hi = int(max_content_w)
        best = hi
        while lo <= hi:
            mid = (lo + hi) // 2
            doc.setTextWidth(float(mid))
            if _doc_line_count(doc) <= target_lines:
                best = mid
                hi = mid - 1
            else:
                lo = mid + 1
        doc.setTextWidth(float(best))

    def _finalize_geometry_from_doc(self, doc: QTextDocument) -> None:
        doc.documentLayout().documentSize()
        size_f = doc.size()
        render_w = max(1, int(math.ceil(size_f.width())))
        render_h = max(1, int(math.ceil(size_f.height())))

        dpr = 1.0
        try:
            dpr = float(self.devicePixelRatioF() or 1.0)
        except Exception:
            dpr = 1.0

        bounds = _measure_ink_bounds(doc, render_w, render_h, dpr=dpr)
        if bounds is not None:
            ix0, iy0, ix1, iy1 = bounds
            # Round outward slightly so glyphs never clip, keeping left/right and top/bottom symmetric
            cx0 = math.floor(ix0 * dpr) / dpr
            cy0 = math.floor(iy0 * dpr) / dpr
            cx1 = math.ceil(ix1 * dpr) / dpr
            cy1 = math.ceil(iy1 * dpr) / dpr
            ink_w = max(1, int(math.ceil(cx1 - cx0)))
            ink_h = max(1, int(math.ceil(cy1 - cy0)))
            self._crop_x = cx0
            self._crop_y = cy0
        else:
            ink_w = max(1, render_w)
            ink_h = max(1, render_h)
            self._crop_x = 0.0
            self._crop_y = 0.0

        total_w = 2 * self.border_w + 2 * self.pad_h + ink_w
        total_h = 2 * self.border_w + 2 * self.pad_v + ink_h
        self._doc = doc
        self.setFixedSize(total_w, total_h)
        self.update()

    def prepare_content(self, content: TooltipContent, screen_pos: Optional[QPoint] = None) -> None:
        self._ensure_scale_fresh()
        self._raw_content = content

        # 1. Forced structured TooltipSpec
        if isinstance(content, TooltipSpec):
            if content.is_empty():
                self._doc = None
                self.setFixedSize(0, 0)
                return
            cap = int(content.max_width) if content.max_width and content.max_width > 0 else TOOLTIP_RAW_MAX_WIDTH
            max_cw = self._max_content_width(cap, screen_pos=screen_pos)
            doc = self._build_spec_doc(content)
            if doc is None:
                self._doc = None
                self.setFixedSize(0, 0)
                return
            self._balance_doc_width(doc, max_cw, min_ratio=0.68)
            self._finalize_geometry_from_doc(doc)
            return

        raw_str = str(content or "")
        if not raw_str.strip():
            self._doc = None
            self.setFixedSize(0, 0)
            return

        # 2. Explicit raw HTML override (<!-- raw [width=N] --> or <raw [width=N]>...</raw>)
        m = _RAW_RE.match(raw_str)
        if m:
            custom_w = m.group(1) or m.group(2)
            inner = (m.group(3) or "").strip()
            cap = int(custom_w) if custom_w else TOOLTIP_RAW_MAX_WIDTH
            max_cw = self._max_content_width(cap, screen_pos=screen_pos)
            doc = self._build_raw_doc(inner)
            if custom_w:
                doc.setTextWidth(float(max_cw))
            else:
                doc.setTextWidth(-1.0)
                if doc.idealWidth() > float(max_cw):
                    doc.setTextWidth(float(max_cw))
                else:
                    doc.setTextWidth(float(math.ceil(doc.idealWidth()) + 2))
            self._finalize_geometry_from_doc(doc)
            return

        # 3. Default plain auto-wrapped text path with balanced wrapping
        plain = normalize_plain_text(raw_str)
        if not plain:
            self._doc = None
            self.setFixedSize(0, 0)
            return

        max_cw = self._max_content_width(TOOLTIP_MAX_WIDTH, screen_pos=screen_pos)
        doc = self._build_plain_doc(plain)
        self._balance_doc_width(doc, max_cw, min_ratio=0.58)
        self._finalize_geometry_from_doc(doc)

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(self.rect(), QColor(TOOLTIP_BG))

        # Crisp 1px pixel-aligned border
        p.setPen(QPen(QColor(TOOLTIP_BORDER), self.border_w))
        p.drawRect(0, 0, self.width() - 1, self.height() - 1)

        if self._doc is not None:
            p.setRenderHint(QPainter.TextAntialiasing, True)
            p.translate(
                float(self.border_w + self.pad_h) - self._crop_x,
                float(self.border_w + self.pad_v) - self._crop_y,
            )
            self._doc.drawContents(p)
        p.end()

    # ------------------------------------------------------------------
    # Positioning & Multi-Monitor Clamping
    # ------------------------------------------------------------------

    def show_at(self, widget: QWidget, content: TooltipContent, is_right_side: bool = False) -> None:
        pos = None
        if widget is not None and _is_qt_valid(widget):
            try:
                pos = widget.mapToGlobal(widget.rect().center())
            except Exception:
                pos = None
        self.prepare_content(content, screen_pos=pos)
        if self._doc is None:
            self.hide()
            return
        self.show_beside(widget, is_right_side=is_right_side)

    def show_beside(self, widget: QWidget, is_right_side: bool = False) -> None:
        if widget is None or not _is_qt_valid(widget):
            return
        rect = widget.rect()
        global_pos = widget.mapToGlobal(rect.topLeft())
        gap = config.S(TOOLTIP_SIDE_GAP)
        margin = config.S(TOOLTIP_EDGE_MARGIN)
        w = self.width()
        h = self.height()

        if not is_right_side:
            x = global_pos.x() + rect.width() + gap
        else:
            x = global_pos.x() - w - gap
        y = global_pos.y() + (rect.height() - h) // 2

        avail = _get_screen_avail(pos=global_pos, widget=widget)
        if avail is not None:
            if not is_right_side and x + w > avail.right() - margin:
                alt_x = global_pos.x() - w - gap
                x = alt_x if alt_x >= avail.left() + margin else (avail.right() - w - margin + 1)
            elif is_right_side and x < avail.left() + margin:
                alt_x = global_pos.x() + rect.width() + gap
                x = alt_x if alt_x + w <= avail.right() - margin else (avail.left() + margin)

            x = max(avail.left() + margin, min(x, avail.right() - w - margin + 1))
            y = max(avail.top() + margin, min(y, avail.bottom() - h - margin + 1))

        self.move(int(x), int(y))
        self.show()

    def show_global(self, content: TooltipContent, pos: QPoint) -> None:
        if pos is None:
            pos = QCursor.pos()
        self.prepare_content(content, screen_pos=pos)
        if self._doc is None:
            self.hide()
            return

        margin = config.S(TOOLTIP_EDGE_MARGIN)
        w = self.width()
        h = self.height()
        x = pos.x() + config.S(2)
        y = pos.y() + config.S(14)

        avail = _get_screen_avail(pos=pos, widget=self)
        if avail is not None:
            if x + w > avail.right() - margin:
                x = avail.right() - w - margin + 1
            if x < avail.left() + margin:
                x = avail.left() + margin
            if y + h > avail.bottom() - margin:
                y = pos.y() - h - config.S(8)
            y = max(avail.top() + margin, min(y, avail.bottom() - h - margin + 1))

        self.move(int(x), int(y))
        self.show()
