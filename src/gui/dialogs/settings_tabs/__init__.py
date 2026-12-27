#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: __init__.py
ROLE: GUI Dialog Subpackage
DESCRIPTION:
SettingsDialog tab mixins and shared helpers.
"""

import sys
from PySide6.QtCore import QObject, QEvent
from PySide6.QtGui import QColor

import config

_CACHED_FONT_FAMILIES = None
_MAX_SUPPORT_SCREENSHOTS = 5


def _dialog_facade(name: str, fallback):
    """Resolves patchable dialog classes through gui.dialogs.settings_dialog for test parity."""
    mod = sys.modules.get("gui.dialogs.settings_dialog")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return fallback


def _get_system_font_families():
    global _CACHED_FONT_FAMILIES
    if _CACHED_FONT_FAMILIES is None:
        try:
            from PySide6.QtGui import QFontDatabase
            _CACHED_FONT_FAMILIES = sorted(list(set(QFontDatabase.families())))
        except Exception:
            _CACHED_FONT_FAMILIES = [config.UI_FONT_NAME, "Ubuntu", "Arial", "Helvetica", "sans-serif"]
    return _CACHED_FONT_FAMILIES


def _is_segmented_text(text: str) -> bool:
    if not text:
        return False
    seg_texts = {
        trans.get('opt_segmented_blocks')
        for trans in getattr(config, 'TRANS', {}).values()
        if 'opt_segmented_blocks' in trans
    } | {
        'Segmented blocks', 'Segmentowane bloki', 'Segmentierte Blöcke',
        'Bloques segmentados', 'Blocs segmentés', 'Blocchi segmentati',
        'Blocos segmentados', 'Сегментированные блоки', 'Сегментовані блоки',
        'Gesegmenteerde blokken', '分段块'
    }
    return text in seg_texts


def _is_continuous_text(text: str) -> bool:
    if not text:
        return False
    cont_texts = {
        trans.get('opt_continuous_flow')
        for trans in getattr(config, 'TRANS', {}).values()
        if 'opt_continuous_flow' in trans
    } | {
        'Continuous flow', 'Continuous Flow', 'Ciągły przepływ',
        'Kontinuierlicher Fluss', 'Fluxo Contínuo', 'Flusso Continuo',
        'Непрерывный поток', 'Continue Stroom', 'Flujo Continuo',
        'Безперервний потік', 'Flux continu', '连续流式', '连续流'
    }
    return text in cont_texts


def _get_mouse_mode_from_text(text: str, default: str = 'box') -> str:
    if not text:
        return default
    box_texts = {trans.get('opt_mouse_box') for trans in getattr(config, 'TRANS', {}).values() if 'opt_mouse_box' in trans} | {'Box selection', 'Zaznaczanie obszarem', 'Marquee Box Selection'}
    text_texts = {trans.get('opt_mouse_text') for trans in getattr(config, 'TRANS', {}).values() if 'opt_mouse_text' in trans} | {'Text Selection (Notepad)', 'Text selection', 'Zaznaczanie tekstu (Notatnik)', 'Zaznaczanie tekstu'}
    brush_texts = {trans.get('opt_mouse_brush') for trans in getattr(config, 'TRANS', {}).values() if 'opt_mouse_brush' in trans} | {'Brush selection', 'Pędzel / malowanie', 'Brush Painting'}
    none_texts = {trans.get('opt_mouse_none') for trans in getattr(config, 'TRANS', {}).values() if 'opt_mouse_none' in trans} | {'None', 'Brak', 'Disabled'}
    if text in box_texts:
        return 'box'
    if text in text_texts:
        return 'text'
    if text in brush_texts:
        return 'brush'
    if text in none_texts:
        return 'none'
    return default


def _blend_hex(fg_hex: str, bg_hex: str, factor: float) -> str:
    t = max(0.0, min(1.0, float(factor)))
    fg = QColor(fg_hex)
    bg = QColor(bg_hex)
    r = int(round(bg.red() + (fg.red() - bg.red()) * t))
    g = int(round(bg.green() + (fg.green() - bg.green()) * t))
    b = int(round(bg.blue() + (fg.blue() - bg.blue()) * t))
    return f"#{r:02x}{g:02x}{b:02x}"


class _IdeHoverTooltipFilter(QObject):
    """Shows BadWords' styled IDETooltip on hover/ToolTip event instead of native OS QToolTip."""

    def __init__(self, dialog, text_getter, anchor_widget=None):
        super().__init__(dialog)
        self._dialog = dialog
        self._text_getter = text_getter
        self._anchor = anchor_widget

    def _resolve_tip(self):
        main_win = self._dialog._get_main_window() if hasattr(self._dialog, "_get_main_window") else None
        tip = getattr(main_win, "shared_tooltip", None) if main_win is not None else None
        if tip is None:
            tip = getattr(self._dialog, "_local_ide_tooltip", None)
            if tip is None:
                from gui.widgets.labels import IDETooltip
                tip = IDETooltip()
                self._dialog._local_ide_tooltip = tip
        return tip

    def _show_for(self, obj):
        tip = self._resolve_tip()
        text = self._text_getter() if callable(self._text_getter) else str(self._text_getter or "")
        if tip is not None and text:
            target = self._anchor if self._anchor is not None else obj
            try:
                tip.show_at(target, text)
            except Exception:
                pass

    def _hide(self):
        main_win = self._dialog._get_main_window() if hasattr(self._dialog, "_get_main_window") else None
        tip = (
            getattr(main_win, "shared_tooltip", None) if main_win is not None else None
        ) or getattr(self._dialog, "_local_ide_tooltip", None)
        if tip is not None:
            try:
                tip.hide()
            except Exception:
                pass

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == QEvent.ToolTip:
            self._show_for(obj)
            return True
        if etype == QEvent.Enter:
            self._show_for(obj)
        elif etype in (QEvent.Leave, QEvent.Hide, QEvent.MouseButtonPress):
            self._hide()
        return False


from .general_tab import GeneralTabMixin  # noqa: E402,F401
from .appearance_editor_tabs import AppearanceEditorTabsMixin  # noqa: E402,F401
from .davinci_tab import DaVinciTabMixin  # noqa: E402,F401
from .shortcuts_markers_tabs import ShortcutsMarkersTabsMixin  # noqa: E402,F401
from .ai_engine_tab import AIEngineTabMixin  # noqa: E402,F401
from .support_about_tabs import SupportAboutTabsMixin  # noqa: E402,F401
from .state_manager import SettingsStateMixin  # noqa: E402,F401
from .search_mixin import SettingsSearchMixin  # noqa: E402,F401
