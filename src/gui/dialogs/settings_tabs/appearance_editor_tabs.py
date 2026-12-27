#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: appearance_editor_tabs.py
ROLE: GUI Dialog Tab Mixin
DESCRIPTION:
Appearance and Editor & Canvas tab builders, preview update, and chunking dimming.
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


class AppearanceEditorTabsMixin:

    def _build_page_appearance(self, prefs):
        self._current_building_page_idx = self.TAB_APPEARANCE
        page_app = QWidget()
        scope_transparent(page_app, border_none=False)
        l_app = QVBoxLayout(page_app)
        l_app.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        l_app.setSpacing(config.S(12))

        l_app.addWidget(SettingsPageHeader(self.txt("tab_appearance"), self.txt("hdr_appearance_sub"), parent=page_app))

        # Section 1: Interface & Window
        l_app.addWidget(SettingsSectionLabel(self.txt("sec_app_interface"), page_app))
        card_ui = SettingsCard(parent=page_app)

        scale_mode = str(prefs.get('ui_scale_mode', 'auto')).strip().lower()
        if scale_mode not in ('auto', 'manual'):
            scale_mode = 'auto'
        self._ui_scale_mode = scale_mode
        self._updating_scale_slider = False

        os_pct = int(getattr(config, 'OS_SCALE_PERCENT', config.detect_os_scale_pct(self.screen())))
        raw_saved = int(prefs.get('ui_scale_pct', os_pct))
        effective_scale = os_pct if scale_mode == 'auto' else max(config.UI_SCALE_MIN, min(config.UI_SCALE_MAX, raw_saved))

        self.slider_ui_scale = JumpSlider(Qt.Horizontal, snap_step=config.UI_SCALE_STEP)
        self.slider_ui_scale.setRange(config.UI_SCALE_MIN, config.UI_SCALE_MAX)
        self.slider_ui_scale.setSingleStep(config.UI_SCALE_STEP)
        self.slider_ui_scale.setPageStep(25)
        self.slider_ui_scale.setMinimumWidth(config.S(85))
        self.slider_ui_scale.setValue(max(config.UI_SCALE_MIN, min(config.UI_SCALE_MAX, effective_scale)))
        self.slider_ui_scale.setFixedHeight(config.S(20))

        self.lbl_ui_scale_val = QLabel()
        scale_lbl_font = config.make_font(config.UI_FONT_NAME, 9.5)
        scale_lbl_fm = QFontMetrics(scale_lbl_font)
        self.lbl_ui_scale_val.setFont(scale_lbl_font)
        self.lbl_ui_scale_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_ui_scale_val.setFixedWidth(max(config.S(38), scale_lbl_fm.horizontalAdvance("200%") + config.S(4)))
        self.lbl_ui_scale_val.setStyleSheet(f"font-size: {config.FS_PX(9.5)}px; color: #c4c4c4; background: transparent;")

        sys_badge_txt = self.txt('ui_scale_system_badge')
        if sys_badge_txt == 'ui_scale_system_badge':
            sys_badge_txt = 'System'
        base_scale_title = self.txt('lbl_ui_scaling')

        def _refresh_scale_label(pct_val: int, is_auto: bool):
            if hasattr(self, 'lbl_ui_scale_val') and self.lbl_ui_scale_val is not None:
                self.lbl_ui_scale_val.setText(f"{pct_val}%")
            t_lbl = getattr(self, '_lbl_ui_scale_title', None)
            if t_lbl is not None:
                import html as _html
                esc_base = _html.escape(base_scale_title)
                if is_auto:
                    esc_sys = _html.escape(sys_badge_txt)
                    t_lbl.setTextFormat(Qt.RichText)
                    t_lbl.setText(
                        f"{esc_base}&nbsp;&nbsp;"
                        f"<span style='color: #169c56; font-weight: 600;'>{esc_sys}</span>"
                    )
                else:
                    t_lbl.setTextFormat(Qt.PlainText)
                    t_lbl.setText(base_scale_title)

        self._refresh_scale_label = _refresh_scale_label

        scale_row = QWidget()
        scope_transparent(scale_row)
        scale_lay = QHBoxLayout(scale_row)
        scale_lay.setContentsMargins(0, 0, 0, 0)
        scale_lay.setSpacing(config.S(8))
        scale_lay.addWidget(self.slider_ui_scale, 1)
        scale_lay.addWidget(self.lbl_ui_scale_val, 0)

        def _on_scale_val(v):
            if getattr(self, '_updating_scale_slider', False):
                return
            self._ui_scale_mode = 'manual'
            _refresh_scale_label(int(v), False)

        def _reset_scale(_val):
            cur_os = int(config.detect_os_scale_pct(self.screen()))
            self._ui_scale_mode = 'auto'
            self._updating_scale_slider = True
            try:
                self.slider_ui_scale.setValue(max(config.UI_SCALE_MIN, min(config.UI_SCALE_MAX, cur_os)))
            finally:
                self._updating_scale_slider = False
            _refresh_scale_label(cur_os, True)

        self.slider_ui_scale.valueChanged.connect(_on_scale_val)

        ctrl_scale_w = config.S(220)
        row_scale = self._add_card_row(
            card_ui, "lbl_ui_scaling", scale_row, "auto", _reset_scale,
            info_key="tt_ui_scaling", add_divider_above=False,
            min_widget_w=ctrl_scale_w, max_widget_w=ctrl_scale_w,
            section_key="sec_app_interface", tab_key="tab_appearance",
            keywords_en="dpi scaling zoom size factor percentage",
        )
        # Show deep emerald system-mode text inline right beside the left-side label
        # so the right-side percentage stays fixed-width and never resizes the slider.
        self._lbl_ui_scale_title = getattr(row_scale, '_label_widget', None)
        _refresh_scale_label(effective_scale, scale_mode == 'auto')

        self.chk_ontop = ToggleSwitch()
        self.chk_ontop.setChecked(bool(prefs.get('always_on_top', False)), animated=False)
        self._add_card_row(
            card_ui, "lbl_always_on_top", self.chk_ontop, False,
            lambda v: self.chk_ontop.setChecked(v, animated=True),
            info_key="tt_always_on_top",
            section_key="sec_app_interface", tab_key="tab_appearance",
            keywords_en="always on top pin window float",
        )

        is_wayland = getattr(self, '_is_wayland', False) or (os.environ.get('XDG_SESSION_TYPE', '').lower() == 'wayland')
        if is_wayland:
            self.lbl_always_on_top_wayland_hint = QLabel(
                self.txt(
                    "lbl_always_on_top_wayland_hint",
                    "* Note: On Linux Wayland, the system may ignore application-requested Always on Top. "
                    "If needed, right-click the window taskbar icon and enable 'Keep Above Others'."
                )
            )
            self.lbl_always_on_top_wayland_hint.setWordWrap(True)
            self.lbl_always_on_top_wayland_hint.setStyleSheet(
                f"color: #d4a64a; font-size: {config.FS_PX(8.5)}px; background: transparent;"
            )
            card_ui.add_content_widget(
                self.lbl_always_on_top_wayland_hint,
                margins=(config.S(16), 0, config.S(16), config.S(10)),
            )

        l_app.addWidget(card_ui)

        # Section 2: Transcript Typography
        l_app.addSpacing(config.S(4))
        l_app.addWidget(SettingsSectionLabel(self.txt("sec_app_typography"), page_app))
        card_typo = SettingsCard(parent=page_app)

        self.combo_font = SearchableDropdown(_get_system_font_families)
        self.combo_font.setText(prefs.get('editor_font_family', self.DEFAULTS['editor_font_family']))
        self.spin_fsize = CustomNumberInput(int(prefs.get('editor_font_size', self.DEFAULTS['editor_font_size'])), 8, 48)
        self.spin_lheight = CustomNumberInput(int(prefs.get('editor_line_height', self.DEFAULTS['editor_line_height'])), 0, 40)

        self._add_card_row(
            card_typo, "lbl_transcript_font", self.combo_font,
            self.DEFAULTS['editor_font_family'], self.combo_font.setValue,
            add_divider_above=False, section_key="sec_app_typography", tab_key="tab_appearance",
            keywords_en="font family typography transcript",
        )
        self._add_card_row(
            card_typo, "lbl_font_size_pt", self.spin_fsize,
            self.DEFAULTS['editor_font_size'], self.spin_fsize.setValue,
            section_key="sec_app_typography", tab_key="tab_appearance",
            keywords_en="font size pt typography",
        )
        self._add_card_row(
            card_typo, "lbl_line_spacing_px", self.spin_lheight,
            self.DEFAULTS['editor_line_height'], self.spin_lheight.setValue,
            is_advanced=True, section_key="sec_app_typography", tab_key="tab_appearance",
            keywords_en="line spacing height px typography",
        )

        card_typo.add_divider()
        self.lbl_preview = QTextEdit()
        self.lbl_preview.setReadOnly(True)
        self.lbl_preview.setFocusPolicy(Qt.NoFocus)
        self.lbl_preview.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lbl_preview.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lbl_preview.setFrameShape(QFrame.NoFrame)
        self.lbl_preview.document().setDocumentMargin(0)
        self.lbl_preview.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.lbl_preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        def _update_preview_height(_=None):
            try:
                lh = config.S(self.spin_lheight.value())
                new_h = int(self.lbl_preview.document().size().height()) - lh + config.S(24)
                new_h = max(config.S(34), new_h)
                if self.lbl_preview.height() != new_h:
                    self.lbl_preview.setFixedHeight(new_h)
            except Exception:
                pass

        self.lbl_preview.document().documentLayout().documentSizeChanged.connect(_update_preview_height)
        card_typo.add_content_widget(
            self.lbl_preview,
            margins=(config.S(14), config.S(12), config.S(14), config.S(14)),
        )

        self.combo_font.valueChanged.connect(self._update_preview)
        self.spin_fsize.valueChanged.connect(self._update_preview)
        self.spin_lheight.valueChanged.connect(self._update_preview)
        self._update_preview()

        l_app.addWidget(card_typo)
        l_app.addStretch(1)
        return page_app

    def _build_page_editor(self, prefs):
        self._current_building_page_idx = self.TAB_EDITOR
        page_ed = QWidget()
        scope_transparent(page_ed, border_none=False)
        l_ed = QVBoxLayout(page_ed)
        l_ed.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        l_ed.setSpacing(config.S(12))

        l_ed.addWidget(SettingsPageHeader(self.txt("tab_editor"), self.txt("hdr_editor_sub"), parent=page_ed))

        # Section 1: Canvas & Mouse Controls
        l_ed.addWidget(SettingsSectionLabel(self.txt("sec_ed_canvas"), page_ed))
        card_canvas = SettingsCard(parent=page_ed)

        view_items = [self.txt("opt_continuous_flow"), self.txt("opt_segmented_blocks")]
        self.combo_view = CustomDropdown(
            view_items,
            options_getter=lambda: [self.txt("opt_continuous_flow"), self.txt("opt_segmented_blocks")]
        )
        is_seg = prefs.get('view_mode', 'segmented') == 'segmented'
        self.combo_view.setProperty("view_mode_key", "segmented" if is_seg else "continuous")
        self.combo_view.setText(self.txt("opt_segmented_blocks") if is_seg else self.txt("opt_continuous_flow"))
        def _on_view_mode_changed(v):
            mode_key = "segmented" if _is_segmented_text(v) else ("continuous" if _is_continuous_text(v) else self.combo_view.property("view_mode_key"))
            self.combo_view.setProperty("view_mode_key", mode_key)
            if hasattr(self, "_update_chunking_availability"):
                self._update_chunking_availability(mode_key == "segmented", animated=True)

        self.combo_view.valueChanged.connect(_on_view_mode_changed)
        self._add_card_row(
            card_canvas, "lbl_display_mode", self.combo_view,
            self.txt("opt_segmented_blocks"), lambda v: self.combo_view.setValue(self.txt("opt_segmented_blocks")),
            add_divider_above=False, section_key="sec_ed_canvas", tab_key="tab_editor",
            options_keys=["opt_continuous_flow", "opt_segmented_blocks"],
            keywords_en="display view mode segmented blocks continuous flow",
        )

        mouse_lmb_items = [self.txt("opt_mouse_box"), self.txt("opt_mouse_text"), self.txt("opt_mouse_brush"), self.txt("opt_mouse_none")]
        self.combo_mouse_lmb = CustomDropdown(mouse_lmb_items, options_getter=lambda: [self.txt("opt_mouse_box"), self.txt("opt_mouse_text"), self.txt("opt_mouse_brush"), self.txt("opt_mouse_none")])
        curr_lmb = prefs.get('mouse_lmb_mode', 'text')
        self.combo_mouse_lmb.setProperty("mouse_mode_key", curr_lmb)
        lmb_text_map = {'text': self.txt("opt_mouse_text"), 'box': self.txt("opt_mouse_box"), 'brush': self.txt("opt_mouse_brush"), 'none': self.txt("opt_mouse_none")}
        self.combo_mouse_lmb.setText(lmb_text_map.get(curr_lmb, self.txt("opt_mouse_text")))
        self.combo_mouse_lmb.valueChanged.connect(lambda v: self.combo_mouse_lmb.setProperty("mouse_mode_key", _get_mouse_mode_from_text(v, self.combo_mouse_lmb.property("mouse_mode_key") or "text")))
        self._add_card_row(
            card_canvas, "lbl_mouse_lmb_mode", self.combo_mouse_lmb,
            self.txt("opt_mouse_text"), lambda v: self.combo_mouse_lmb.setValue(self.txt("opt_mouse_text")),
            info_key="tt_mouse_lmb_mode", section_key="sec_ed_canvas", tab_key="tab_editor",
            options_keys=["opt_mouse_box", "opt_mouse_text", "opt_mouse_brush", "opt_mouse_none"],
            keywords_en="left mouse button click marquee box brush text selection",
        )

        l_ed.addWidget(card_canvas)

        # Section 1B: Standalone Retake Detection (v6.1 Pure)
        l_ed.addSpacing(config.S(4))
        l_ed.addWidget(SettingsSectionLabel(self.txt("sec_ed_analysis"), page_ed))
        card_analysis = SettingsCard(parent=page_ed)

        def _sens_items():
            return [
                self.txt("opt_sens_conservative"),
                self.txt("opt_sens_balanced"),
                self.txt("opt_sens_aggressive"),
            ]

        def _sens_text_to_key(val_str: str, fallback: str = "balanced") -> str:
            t_low = str(val_str or "").strip().lower()
            for key, i18n_k in (
                ("conservative", "opt_sens_conservative"),
                ("balanced", "opt_sens_balanced"),
                ("aggressive", "opt_sens_aggressive"),
            ):
                if t_low == self.txt(i18n_k).strip().lower():
                    return key
                for lang_dict in config.TRANS.values():
                    if t_low == str(lang_dict.get(i18n_k, "")).strip().lower():
                        return key
            return fallback if fallback in ("conservative", "balanced", "aggressive") else "balanced"

        self.combo_standalone_sensitivity = CustomDropdown(_sens_items(), options_getter=_sens_items)
        curr_sens = str(prefs.get("algo_standalone_sensitivity", "balanced") or "balanced").strip().lower()
        if curr_sens not in ("conservative", "balanced", "aggressive"):
            curr_sens = "balanced"
        self.combo_standalone_sensitivity.setProperty("sensitivity_key", curr_sens)
        sens_label_map = {
            "conservative": self.txt("opt_sens_conservative"),
            "balanced": self.txt("opt_sens_balanced"),
            "aggressive": self.txt("opt_sens_aggressive"),
        }
        self.combo_standalone_sensitivity.setText(sens_label_map[curr_sens])

        def _on_sens_changed(v):
            k = _sens_text_to_key(v, self.combo_standalone_sensitivity.property("sensitivity_key") or "balanced")
            self.combo_standalone_sensitivity.setProperty("sensitivity_key", k)

        self.combo_standalone_sensitivity.valueChanged.connect(_on_sens_changed)
        self._add_card_row(
            card_analysis, "lbl_standalone_sensitivity", self.combo_standalone_sensitivity,
            self.txt("opt_sens_balanced"), lambda v: self.combo_standalone_sensitivity.setValue(self.txt("opt_sens_balanced")),
            info_key="tt_standalone_sensitivity", add_divider_above=False,
            section_key="sec_ed_analysis", tab_key="tab_editor",
            options_keys=["opt_sens_conservative", "opt_sens_balanced", "opt_sens_aggressive"],
            keywords_en="standalone retake repeat stutter sensitivity conservative balanced aggressive podcast",
        )
        l_ed.addWidget(card_analysis)

        # Section 2: Chunking & Timestamps [Advanced Only]
        w_ed_adv = QWidget(page_ed)
        scope_transparent(w_ed_adv, border_none=False)
        l_ed_adv = QVBoxLayout(w_ed_adv)
        l_ed_adv.setContentsMargins(0, config.S(4), 0, 0)
        l_ed_adv.setSpacing(config.S(6))

        self._lbl_sec_chunking = SettingsSectionLabel(self.txt("sec_ed_chunking"), w_ed_adv)
        l_ed_adv.addWidget(self._lbl_sec_chunking)
        card_chunk = SettingsCard(parent=w_ed_adv)

        self.spin_chunk_max = CustomNumberInput(int(prefs.get('chunk_max_words', 15)), 5, 200)
        self._row_chunk_max = self._add_card_row(
            card_chunk, "lbl_chunk_max_words", self.spin_chunk_max, 15, self.spin_chunk_max.setValue,
            info_key="tt_chunk_max_words", is_advanced=True, add_divider_above=False,
            section_key="sec_ed_chunking", tab_key="tab_editor",
            keywords_en="chunk max words transcript line",
        )
        self.lbl_chunk_max = self._row_chunk_max._label_widget

        self.spin_chunk_look = CustomNumberInput(int(prefs.get('chunk_lookahead', 3)), 0, 20)
        self._row_chunk_look = self._add_card_row(
            card_chunk, "lbl_chunk_lookahead", self.spin_chunk_look, 3, self.spin_chunk_look.setValue,
            info_key="tt_chunk_lookahead", is_advanced=True,
            section_key="sec_ed_chunking", tab_key="tab_editor",
            keywords_en="chunk lookahead punctuation words",
        )
        self.lbl_chunk_look = self._row_chunk_look._label_widget

        self.spin_chunk_min = CustomNumberInput(int(prefs.get('chunk_min_chars', 7)), 1, 50)
        self._row_chunk_min = self._add_card_row(
            card_chunk, "lbl_chunk_min_chars", self.spin_chunk_min, 7, self.spin_chunk_min.setValue,
            info_key="tt_chunk_min_chars", is_advanced=True,
            section_key="sec_ed_chunking", tab_key="tab_editor",
            keywords_en="chunk min chars line",
        )
        self.lbl_chunk_min = self._row_chunk_min._label_widget

        self.tgl_timestamp_precise = ToggleSwitch()
        self.tgl_timestamp_precise.setChecked(bool(prefs.get("timestamp_precise", config.DEFAULT_SETTINGS["timestamp_precise"])), animated=False)
        self._row_timestamp_precise = self._add_card_row(
            card_chunk, "lbl_timestamp_precise", self.tgl_timestamp_precise, False,
            lambda v: self.tgl_timestamp_precise.setChecked(v, animated=True),
            info_key="tt_timestamp_precise", is_advanced=True,
            section_key="sec_ed_chunking", tab_key="tab_editor",
            keywords_en="timestamps milliseconds precise ms",
        )
        self.lbl_timestamp_precise = self._row_timestamp_precise._label_widget

        # Animated chunking/timestamps dimming when Display Mode is Continuous Flow
        self._chunking_anim = QVariantAnimation(self)
        self._chunking_anim.setDuration(220)
        self._chunking_anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._chunking_anim.valueChanged.connect(self._apply_chunking_opacity)
        self._curr_chunking_op = 1.0
        self._update_chunking_availability(is_seg, animated=False)

        l_ed_adv.addWidget(card_chunk)
        self._advanced_widgets.append(w_ed_adv)
        if self._is_basic_mode:
            w_ed_adv.setVisible(False)
        l_ed.addWidget(w_ed_adv)

        l_ed.addStretch(1)
        return page_ed

    def _apply_chunking_opacity(self, val: float):
        self._curr_chunking_op = float(val)
        is_translucent = (val < 0.9)

        sec_lbl = getattr(self, '_lbl_sec_chunking', None)
        if sec_lbl is not None:
            sec_lbl.setStyleSheet(
                f"color: {_blend_hex('#b8b8b8', '#181818', val)}; "
                f"font-family: '{config.UI_FONT_NAME}', sans-serif; "
                f"font-size: {config.FS_PX(9.5)}px; font-weight: bold; "
                f"background: transparent; border: none; padding-left: {config.S(2)}px;"
            )

        self._apply_rows_dim_opacity(
            [
                ('_row_chunk_max', 'lbl_chunk_max', 'spin_chunk_max', 'block'),
                ('_row_chunk_look', 'lbl_chunk_look', 'spin_chunk_look', 'block'),
                ('_row_chunk_min', 'lbl_chunk_min', 'spin_chunk_min', 'block'),
                ('_row_timestamp_precise', 'lbl_timestamp_precise', 'tgl_timestamp_precise', 'block'),
            ],
            val,
        )

    def _update_chunking_availability(self, is_segmented: bool, animated: bool = False):
        enabled = bool(is_segmented)
        for ctrl_attr in ('spin_chunk_max', 'spin_chunk_look', 'spin_chunk_min', 'tgl_timestamp_precise'):
            ctrl = getattr(self, ctrl_attr, None)
            if ctrl is not None and hasattr(ctrl, 'set_blocked'):
                ctrl.set_blocked(not enabled)

        tt = "" if enabled else self.txt(
            "tt_chunking_requires_segmented",
            "Only applies to Segmented Blocks display mode.",
        )
        for row_attr in ('_row_chunk_max', '_row_chunk_look', '_row_chunk_min', '_row_timestamp_precise'):
            rw = getattr(self, row_attr, None)
            if rw is not None:
                rw.setToolTip(tt)
                if not getattr(rw, "_ide_tt_bound", False):
                    self._bind_ide_tooltip(rw)
                    rw._ide_tt_bound = True

        target_op = 1.0 if enabled else 0.35
        if animated and self.isVisible():
            if hasattr(self, '_chunking_anim'):
                self._chunking_anim.stop()
                self._chunking_anim.setStartValue(self._curr_chunking_op)
                self._chunking_anim.setEndValue(target_op)
                self._chunking_anim.start()
        else:
            if hasattr(self, '_chunking_anim'):
                self._chunking_anim.stop()
            self._curr_chunking_op = target_op
            self._apply_chunking_opacity(target_op)

    def _update_preview(self):
        ff = self.combo_font.currentText()
        fs = self.spin_fsize.value()
        lh = self.spin_lheight.value()
        self.lbl_preview.setStyleSheet(f"""
            background-color: {SETTINGS_INPUT_BG};
            border: 1px solid #303030;
            border-radius: {config.S(6)}px;
            color: {config.FG_COLOR};
            font-family: "{ff}";
            font-size: {config.FS_PX(fs)}px;
            padding: {config.S(12)}px {config.S(14)}px;
        """)
        self.lbl_preview.setPlainText(self.txt("lbl_font_preview"))
        from PySide6.QtGui import QTextCursor, QTextBlockFormat
        cursor = self.lbl_preview.textCursor()
        cursor.select(QTextCursor.Document)
        fmt = QTextBlockFormat()
        fmt.setLineHeight(float(config.S(lh)), 4)
        cursor.setBlockFormat(fmt)
        cursor.setPosition(0)
        self.lbl_preview.setTextCursor(cursor)
        self.lbl_preview.verticalScrollBar().setValue(0)
