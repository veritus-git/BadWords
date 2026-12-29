#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: search_mixin.py
ROLE: GUI Dialog Tab Mixin
DESCRIPTION:
Brave-style ranked settings search registration, rendering, and target navigation.
"""

import os
import sys

from PySide6.QtCore import (
    Qt, QPoint, QRect, QSize, QTimer, Signal, QObject, QVariantAnimation, QEasingCurve, QUrl, QEvent
)
from PySide6.QtGui import (
    QFont, QFontMetrics, QGuiApplication, QDesktopServices, QColor, QPixmap
)
from PySide6.QtWidgets import (
    QApplication, QDialog, QLabel, QPushButton, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QSizePolicy, QFrame, QScrollArea, QStackedWidget, QLineEdit,
    QButtonGroup, QTextEdit
)

import config
from gui.widgets.buttons import (
    QPushButton, ToggleSwitch, ShortcutCaptureButton,
    MouseShortcutCaptureButton, CustomDropdown, SearchableDropdown,
    ReloadButton, CloseIconButton, SquareIconButton, CustomNumberInput,
    AssemblyModeSelector,
)
from gui.widgets.layouts import FlowLayout
from gui.widgets.sliders import JumpSlider
from gui.widgets.labels import QLabel
from gui.widgets.text_edits import WrappingPlaceholderTextEdit
from gui.widgets.delegates import MarqueeItemDelegate
from gui.utils import (
    _txt, _app_icon, _center_on_screen, get_svg_icon, create_info_icon,
    get_vector_pixmap, is_valid_qobj, safe_emit,
)
from gui.dialogs.msgbox import CustomMsgBox as _DefaultCustomMsgBox
from gui.dialogs.update_dialog import UpdateCheckThread as _DefaultUpdateCheckThread
from gui.dialogs.marker_dialog import MarkerDialog as _DefaultMarkerDialog
from gui.dialogs.unsaved_changes_dialog import UnsavedChangesDialog as _DefaultUnsavedChangesDialog
from gui.dialogs.overlay import MarkerDragZone, MarkerRowWidget
from gui.dialogs.settings_widgets import (
    SETTINGS_VIEWPORT_BG, SETTINGS_CARD_BG, SETTINGS_CARD_BORDER,
    SETTINGS_DIVIDER_COL, SETTINGS_INPUT_BG, SETTINGS_INPUT_BORDER,
    SVG_SHIELD, SVG_COFFEE, SVG_GRIP_DOTS, SVG_SEARCH_EMPTY, SVG_TRASH, SVG_CHEVRON_RIGHT,
    SVG_LOCAL_STATS,
    SettingsPageHeader, SettingsSectionLabel, SettingsRowWidget, SettingsCard,
    SettingsSearchBar, SearchResultCard, AttachmentThumbCard, SupportDropZone,
    ScreenshotPreviewDialog, save_clipboard_image_temp, scope_transparent,
    fold_accents, highlight_text_html, score_search_entry,
)

_is_valid_qobj = is_valid_qobj
_MAX_SUPPORT_SCREENSHOTS = 5


def _dialog_facade(name: str, fallback):
    """Resolves patchable dialog classes through gui.dialogs.settings_dialog for test parity."""
    mod = sys.modules.get("gui.dialogs.settings_dialog")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return fallback
from gui.dialogs.settings_tabs import (
    _blend_hex, _get_system_font_families, _is_segmented_text,
    _is_continuous_text, _get_mouse_mode_from_text, _IdeHoverTooltipFilter,
)


class SettingsSearchMixin:

    def _register_search_entry(
        self,
        page_idx: int,
        widget: QWidget,
        title_key: str = "",
        desc_key: str = "",
        section_key: str = "",
        tab_key: str = "",
        is_advanced: bool = False,
        title_override: tuple[str, str] = None,
        desc_override: tuple[str, str] = None,
        options_keys: list[str] = None,
        options_static: list[str] = None,
        keywords_en: str = "",
    ):
        """Registers an option/section in the unified search index (active lang + English only)."""
        if title_override:
            title_loc, title_en = title_override
        else:
            title_loc = self.txt(title_key) if title_key else ""
            title_en = self._en(title_key) if title_key else ""

        if desc_override:
            desc_loc, desc_en = desc_override
        elif desc_key:
            desc_loc = self.txt(desc_key)
            desc_en = self._en(desc_key)
        else:
            desc_loc, desc_en = "", ""

        tab_loc = self.txt(tab_key) if tab_key else ""
        tab_en = self._en(tab_key) if tab_key else ""
        sec_loc = self.txt(section_key) if section_key else ""
        sec_en = self._en(section_key) if section_key else ""

        cat_loc = f"{tab_loc} › {sec_loc}" if (tab_loc and sec_loc) else (tab_loc or sec_loc)
        cat_en = f"{tab_en} › {sec_en}" if (tab_en and sec_en) else (tab_en or sec_en)

        opts_loc = [self.txt(ok) for ok in (options_keys or [])] + list(options_static or [])
        opts_en = [self._en(ok) for ok in (options_keys or [])] + list(options_static or [])

        self._search_entries.append({
            "page_idx": page_idx,
            "widget": widget,
            "is_advanced": bool(is_advanced),
            "title_loc": title_loc,
            "title_en": title_en,
            "desc_loc": desc_loc,
            "desc_en": desc_en,
            "category_loc": cat_loc,
            "category_en": cat_en,
            "options_loc": opts_loc,
            "options_en": opts_en,
            "keywords_en": keywords_en,
        })

    def _navigate_to_target(self, page_idx: int, target_widget: QWidget = None):
        """Clears search if needed, switches to page_idx, centers target_widget vertically, and flashes green."""
        is_adv_target = target_widget is not None and (
            target_widget in getattr(self, "_advanced_widgets", [])
            or any(
                e.get("widget") is target_widget and e.get("is_advanced")
                for e in getattr(self, "_search_entries", [])
            )
        )
        if getattr(self, "_is_basic_mode", True) and is_adv_target:
            self._set_view_mode("advanced")

        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()

        if hasattr(self, "search_edit") and self.search_edit.text():
            self.search_edit.line_edit.blockSignals(True)
            self.search_edit.line_edit.clear()
            self.search_edit.btn_clear.hide()
            self.search_edit.line_edit.blockSignals(False)

        self._ensure_page_built(page_idx)
        self.category_list.setCurrentRow(page_idx)
        self.stack.setCurrentIndex(page_idx)
        self._sync_footer_for_page(page_idx)

        scroll = self.stack.widget(page_idx)
        if target_widget is not None and isinstance(scroll, QScrollArea):
            def _scroll_and_flash():
                if not (_is_valid_qobj(self) and _is_valid_qobj(scroll) and _is_valid_qobj(target_widget)):
                    return
                try:
                    content_w = scroll.widget()
                    vp = scroll.viewport()
                    sb = scroll.verticalScrollBar()
                    if content_w is not None and content_w.layout():
                        content_w.layout().activate()
                    if content_w is not None and vp is not None and sb is not None:
                        pos_in_content = target_widget.mapTo(content_w, QPoint(0, 0))
                        center_y = pos_in_content.y() + (target_widget.height() // 2)
                        target_y = max(0, min(sb.maximum(), center_y - (vp.height() // 2)))
                        sb.setValue(target_y)
                    else:
                        scroll.ensureWidgetVisible(target_widget, 0, config.S(60))
                    if hasattr(target_widget, "flash_highlight"):
                        target_widget.flash_highlight()
                    else:
                        p = target_widget.parentWidget()
                        while p is not None and p is not scroll:
                            if hasattr(p, "flash_highlight"):
                                p.flash_highlight()
                                break
                            p = p.parentWidget()
                except RuntimeError:
                    pass
            QTimer.singleShot(0, _scroll_and_flash)

    def _sync_footer_for_page(self, idx: int):
        if not hasattr(self, "w_footer"):
            return
        if idx == self.TAB_SUPPORT:
            self.w_footer.hide()
        else:
            self.w_footer.show()

    def _on_search_query_changed(self, text: str):
        query = text.strip()
        if not query:
            if hasattr(self, "_search_debounce_timer"):
                self._search_debounce_timer.stop()
            # Return cleanly to currently selected category without hiding anything
            curr = self.category_list.currentRow()
            if curr < 0 or curr >= self.TAB_ABOUT + 1:
                curr = 0
                self.category_list.setCurrentRow(0)
            self._ensure_page_built(curr)
            self.stack.setCurrentIndex(curr)
            self._sync_footer_for_page(curr)
            return

        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.start()
        else:
            self._execute_pending_search()

    def _execute_pending_search(self):
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        query = self.search_edit.text().strip() if hasattr(self, "search_edit") else ""
        if not query:
            return
        self._ensure_all_pages_built()
        self.stack.setCurrentIndex(self.STACK_SEARCH_IDX)
        self.w_footer.show()
        self._render_search_results(query)

    def _render_search_results(self, query: str):
        container = getattr(self, "_search_results_container", None)
        lay = getattr(self, "_search_results_layout", None)
        if container is None or lay is None:
            return

        container.setUpdatesEnabled(False)
        try:
            self._render_search_results_inner(query, container, lay)
        finally:
            container.setUpdatesEnabled(True)

    def _render_search_results_inner(self, query: str, container, lay):
        while lay.count() > 0:
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        gui_lang = self._active_lang()
        visible_hits = []
        hidden_adv_hits = []

        for entry in self._search_entries:
            target_w = entry.get("widget")
            if target_w is not None and getattr(target_w, "_is_conditionally_hidden", False):
                continue
            score, via_en, en_snip = score_search_entry(query, entry, gui_lang)
            if score <= 0:
                continue
            item_tuple = (score, via_en, en_snip, entry)
            if entry["is_advanced"] and self._is_basic_mode:
                hidden_adv_hits.append(item_tuple)
            else:
                visible_hits.append(item_tuple)

        # Also search dynamic custom markers by name & shortcut!
        for idx, m in enumerate(getattr(self, "current_custom_markers", [])):
            name = m.get("name", "")
            color = m.get("color", "")
            color_loc = self.txt(f"resolve_color_{color.lower()}") if color else ""
            s_key = f"custom_marker_{name}"
            sc_seq = self._pending_shortcuts.get(s_key, "")
            dyn_entry = {
                "page_idx": self.TAB_MARKERS,
                "widget": getattr(self, "markers_card", None),
                "is_advanced": False,
                "title_loc": name,
                "title_en": name,
                "desc_loc": f"{self.txt('search_marker_label')} · {color_loc}" + (f" · {sc_seq}" if sc_seq else ""),
                "desc_en": f"Custom Marker · {color}" + (f" · {sc_seq}" if sc_seq else ""),
                "category_loc": self.txt('tab_custom_markers'),
                "category_en": "Custom Markers",
                "options_loc": [color_loc, sc_seq],
                "options_en": [color, sc_seq],
                "keywords_en": "custom marker color tag",
            }
            sc, via_en, en_snip = score_search_entry(query, dyn_entry, gui_lang)
            if sc > 0:
                visible_hits.append((sc, via_en, en_snip, dyn_entry))

        visible_hits.sort(key=lambda x: (-x[0], x[3].get("page_idx", 0), x[3].get("title_loc", "")))
        hidden_adv_hits.sort(key=lambda x: (-x[0], x[3].get("page_idx", 0), x[3].get("title_loc", "")))

        # Page header
        count_n = len(visible_hits)
        if count_n == 1:
            sub_txt = self.txt("search_results_count_one")
        elif count_n > 1:
            sub_txt = self.txt("search_results_count", count=count_n)
        else:
            sub_txt = ""
        lay.addWidget(SettingsPageHeader(self.txt("search_results_title"), sub_txt, parent=container))
        lay.addSpacing(config.S(6))

        if not visible_hits:
            empty_card = SettingsCard(parent=container)
            empty_w = QWidget(empty_card)
            scope_transparent(empty_w)
            el = QVBoxLayout(empty_w)
            el.setContentsMargins(config.S(24), config.S(28), config.S(24), config.S(28))
            el.setSpacing(config.S(10))

            ic = QLabel(empty_w)
            ic.setFixedSize(config.S(36), config.S(36))
            ic.setAlignment(Qt.AlignCenter)
            ic.setPixmap(get_svg_icon(SVG_SEARCH_EMPTY, size=32).pixmap(config.S(32), config.S(32)))
            scope_transparent(ic)
            el.addWidget(ic, 0, Qt.AlignCenter)

            lbl_empty_title = QLabel(self.txt("search_no_results_title", query=query), empty_w)
            lbl_empty_title.setWordWrap(True)
            lbl_empty_title.setAlignment(Qt.AlignCenter)
            lbl_empty_title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            lbl_empty_title.setStyleSheet(
                f"color: #ffffff; font-size: {config.FS_PX(11.5)}px; font-weight: bold; background: transparent; padding: {config.S(2)}px 0px;"
            )
            el.addWidget(lbl_empty_title)

            lbl_empty_hint = QLabel(self.txt("search_no_results_hint"), empty_w)
            lbl_empty_hint.setWordWrap(True)
            lbl_empty_hint.setAlignment(Qt.AlignCenter)
            lbl_empty_hint.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            lbl_empty_hint.setStyleSheet(
                f"color: #8f8f8f; font-size: {config.FS_PX(9.5)}px; background: transparent; padding-bottom: {config.S(4)}px;"
            )
            el.addWidget(lbl_empty_hint)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(config.S(8))
            btn_row.setAlignment(Qt.AlignCenter)

            btn_clr = QPushButton(self.txt("btn_clear_search"), empty_w)
            btn_clr.setObjectName("btn_secondary")
            btn_clr.setFixedHeight(config.S(30))
            btn_clr.setCursor(Qt.PointingHandCursor)
            btn_clr.clicked.connect(self.search_edit.clear)
            btn_row.addWidget(btn_clr)

            if hidden_adv_hits:
                btn_adv = QPushButton(self.txt("btn_switch_advanced_results"), empty_w)
                btn_adv.setObjectName("btn_apply")
                btn_adv.setFixedHeight(config.S(30))
                btn_adv.setCursor(Qt.PointingHandCursor)
                btn_adv.clicked.connect(self._switch_to_advanced_and_refresh_search)
                btn_row.addWidget(btn_adv)

            el.addSpacing(config.S(4))
            el.addLayout(btn_row)
            empty_card.add_content_widget(empty_w, margins=(0, 0, 0, 0))
            lay.addWidget(empty_card)
            empty_w.updateGeometry()
            empty_card.updateGeometry()

        for _score, via_en, en_snip, entry in visible_hits:
            t_html = highlight_text_html(entry["title_loc"], query, fg_color="#f2f2f2")
            d_txt = entry.get("desc_loc", "")
            d_html = highlight_text_html(d_txt, query, fg_color="#a0a0a0") if d_txt else ""
            en_hint_html = ""
            if via_en and en_snip:
                en_pfx = self.txt("search_en_match_prefix")
                en_hint_html = f'<span style="color: #777777;">{en_pfx} </span>' + highlight_text_html(en_snip, query, fg_color="#a8a8a8")
            else:
                q_fold = fold_accents(query)
                title_desc_fold = fold_accents(entry.get("title_loc", "") + " " + entry.get("desc_loc", ""))
                if q_fold and q_fold not in title_desc_fold:
                    matched_opt = next((o for o in entry.get("options_loc", []) if q_fold in fold_accents(o)), "")
                    if matched_opt:
                        en_hint_html = highlight_text_html(matched_opt, query, fg_color="#a8a8a8")
                    elif en_snip:
                        en_pfx = self.txt("search_en_match_prefix")
                        en_hint_html = f'<span style="color: #777777;">{en_pfx} </span>' + highlight_text_html(en_snip, query, fg_color="#a8a8a8")

            badge = self.txt("btn_view_advanced") if entry.get("is_advanced") else ""
            card = SearchResultCard(
                title_html=t_html,
                category_text=entry.get("category_loc", ""),
                desc_html=d_html,
                en_hint_html=en_hint_html,
                badge_text=badge,
                parent=container,
            )
            p_idx = entry["page_idx"]
            target_w = entry["widget"]
            card.clicked.connect(lambda pi=p_idx, tw=target_w: self._navigate_to_target(pi, tw))
            lay.addWidget(card)

        if visible_hits and hidden_adv_hits:
            adv_banner = QFrame(container)
            adv_banner.setStyleSheet(
                f"QFrame {{ background-color: #1c2420; border: 1px solid #2b4536; border-radius: {config.S(8)}px; }}"
            )
            bl = QHBoxLayout(adv_banner)
            bl.setContentsMargins(config.S(14), config.S(10), config.S(14), config.S(10))
            bl.setSpacing(config.S(10))
            lbl_adv = QLabel(self.txt("search_hidden_advanced_notice", count=len(hidden_adv_hits)), adv_banner)
            lbl_adv.setWordWrap(True)
            lbl_adv.setStyleSheet(f"color: #b7dfc6; font-size: {config.FS_PX(9.3)}px; background: transparent; border: none;")
            bl.addWidget(lbl_adv, 1)

            btn_sw = QPushButton(self.txt("btn_switch_advanced_results"), adv_banner)
            btn_sw.setObjectName("btn_apply")
            btn_sw.setFixedHeight(config.S(28))
            btn_sw.setCursor(Qt.PointingHandCursor)
            btn_sw.clicked.connect(self._switch_to_advanced_and_refresh_search)
            bl.addWidget(btn_sw)
            lay.addSpacing(config.S(6))
            lay.addWidget(adv_banner)

        lay.addStretch(1)
        if hasattr(self, "_search_scroll") and self._search_scroll is not None:
            self._search_scroll.verticalScrollBar().setValue(0)

    def _switch_to_advanced_and_refresh_search(self):
        self._set_view_mode("advanced")
        if hasattr(self, "search_edit") and self.search_edit.text().strip():
            self._render_search_results(self.search_edit.text().strip())
