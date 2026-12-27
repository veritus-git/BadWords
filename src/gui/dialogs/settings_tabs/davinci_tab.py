#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: davinci_tab.py
ROLE: GUI Dialog Tab Mixin
DESCRIPTION:
DaVinci Resolve tab builder, Resolve Free 21.1+ DRT lock, proxy & XML linking dimming.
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


class DaVinciTabMixin:

    def _build_page_davinci(self, prefs):
        self._current_building_page_idx = self.TAB_DAVINCI
        page_dav = QWidget()
        scope_transparent(page_dav, border_none=False)
        l_dav = QVBoxLayout(page_dav)
        l_dav.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        l_dav.setSpacing(config.S(12))

        l_dav.addWidget(SettingsPageHeader(self.txt("tab_davinci"), self.txt("hdr_davinci_sub"), parent=page_dav))

        is_free_21_1 = False
        rh = getattr(self.engine, 'resolve_handler', None)
        if rh and hasattr(rh, 'is_free_21_1_or_newer'):
            is_free_21_1 = rh.is_free_21_1_or_newer()
        elif rh and hasattr(rh, 'get_resolve_edition_info'):
            ed_info = rh.get_resolve_edition_info() or {}
            is_free_21_1 = (ed_info.get("edition") == "Free" and ed_info.get("is_21_1_or_newer", False))
        elif hasattr(self.engine, 'os_doc') and hasattr(self.engine.os_doc, 'get_resolve_installation_info'):
            ed_info = self.engine.os_doc.get_resolve_installation_info() or {}
            is_free_21_1 = (ed_info.get("edition") == "Free" and ed_info.get("is_21_1_or_newer", False))

        # Section 1: Assembly & Linking
        l_dav.addWidget(SettingsSectionLabel(self.txt("sec_dav_assembly"), page_dav))
        card_asm = SettingsCard(parent=page_dav)

        # INVARIANT: Resolve Free 21.1+ disables DRT import via Scripting API; force XML
        # and keep DRT locked even across _restore_state_dict / _reload_preferences.
        self._is_resolve_free_21_1 = bool(is_free_21_1)
        force_xml_init = bool(prefs.get("force_xml_assembly", config.DEFAULT_SETTINGS["force_xml_assembly"]))
        if is_free_21_1:
            force_xml_init = True

        self.w_assembly_selector = AssemblyModeSelector(
            current_mode="xml" if force_xml_init else "drt",
            is_drt_disabled=is_free_21_1,
            parent=card_asm
        )
        if is_free_21_1:
            self.w_assembly_selector.set_drt_disabled(True, self.txt("tt_assembly_drt_disabled_free"))
        else:
            self.w_assembly_selector.btn_xml.setToolTip(self.txt("tt_assembly_xml"))
            self.w_assembly_selector.btn_drt.setToolTip(self.txt("tt_assembly_drt"))
        self._bind_ide_tooltip(self.w_assembly_selector.btn_xml)
        self._bind_ide_tooltip(self.w_assembly_selector.btn_drt)
        self.tgl_force_xml_assembly = self.w_assembly_selector

        self._add_card_row(
            card_asm, "lbl_assembly_method", self.w_assembly_selector, True,
            lambda v: self.w_assembly_selector.setChecked(v),
            info_key="tt_assembly_method", add_divider_above=False,
            section_key="sec_dav_assembly", tab_key="tab_davinci",
            options_static=["XML", "DRT"],
            keywords_en="timeline assembly method fcp7 xml drt resolve",
        )

        self.tgl_xml_preserve_track_order = ToggleSwitch()
        self.tgl_xml_preserve_track_order.setChecked(bool(prefs.get("xml_preserve_track_order", config.DEFAULT_SETTINGS["xml_preserve_track_order"])), animated=False)
        self._row_xml_track = self._add_card_row(
            card_asm, "lbl_xml_preserve_track_order", self.tgl_xml_preserve_track_order, False,
            lambda v: self.tgl_xml_preserve_track_order.setChecked(v, animated=True),
            info_key="tt_xml_preserve_track_order", is_advanced=True,
            section_key="sec_dav_assembly", tab_key="tab_davinci",
            keywords_en="preserve original track order xml audio video",
        )
        self.lbl_xml_track = self._row_xml_track._label_widget

        self.tgl_link_av_clips = ToggleSwitch()
        self.tgl_link_av_clips.setChecked(bool(prefs.get("link_av_clips", config.DEFAULT_SETTINGS["link_av_clips"])), animated=False)
        self._row_link_av = self._add_card_row(
            card_asm, "lbl_link_av_clips", self.tgl_link_av_clips, False,
            lambda v: self.tgl_link_av_clips.setChecked(v, animated=True),
            info_key="tt_link_av_clips",
            section_key="sec_dav_assembly", tab_key="tab_davinci",
            keywords_en="link matching audio video clips xml",
        )
        self.lbl_link_av = self._row_link_av._label_widget

        self.tgl_link_all_cut_tracks = ToggleSwitch()
        self.tgl_link_all_cut_tracks.setChecked(bool(prefs.get("link_all_cut_tracks", config.DEFAULT_SETTINGS["link_all_cut_tracks"])), animated=False)
        self._row_link_all = self._add_card_row(
            card_asm, "lbl_link_all_cut_tracks", self.tgl_link_all_cut_tracks, False,
            lambda v: self.tgl_link_all_cut_tracks.setChecked(v, animated=True),
            info_key="tt_link_all_cut_tracks",
            section_key="sec_dav_assembly", tab_key="tab_davinci",
            keywords_en="link all cut tracks xml",
        )
        self.lbl_link_all = self._row_link_all._label_widget
        for _rw_lnk in (self._row_link_av, self._row_link_all, self._row_xml_track):
            self._bind_ide_tooltip(_rw_lnk)

        # Animated linking dimming (no immediate disk write - waits for Apply)
        self._linking_anim = QVariantAnimation(self)
        self._linking_anim.setDuration(250)
        self._linking_anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._linking_anim.valueChanged.connect(self._apply_linking_opacity)
        self._curr_linking_op = 1.0

        self.w_assembly_selector.mode_changed.connect(
            lambda mode: self._update_linking_availability(mode == "xml", animated=True)
        )
        self._update_linking_availability(self.w_assembly_selector.isChecked(), animated=False)

        l_dav.addWidget(card_asm)

        # Section 2: Playback & Preview
        l_dav.addSpacing(config.S(4))
        l_dav.addWidget(SettingsSectionLabel(self.txt("sec_dav_playback"), page_dav))
        card_play = SettingsCard(parent=page_dav)

        self.chk_sync_davinci = ToggleSwitch()
        self.chk_sync_davinci.setChecked(bool(prefs.get('sync_davinci_chapter', True)), animated=False)
        self._add_card_row(
            card_play, "chk_sync_davinci", self.chk_sync_davinci, True,
            lambda v: self.chk_sync_davinci.setChecked(v, animated=True),
            info_key="tt_sync_davinci_chapter", add_divider_above=False,
            section_key="sec_dav_playback", tab_key="tab_davinci",
            keywords_en="sync davinci timeline chapter switch",
        )

        self.tgl_resolve_render_timeline_proxy = ToggleSwitch()
        proxy_enabled_init = bool(prefs.get("resolve_render_timeline_proxy", config.DEFAULT_SETTINGS["resolve_render_timeline_proxy"]))
        self.tgl_resolve_render_timeline_proxy.setChecked(proxy_enabled_init, animated=False)
        self._row_resolve_proxy = self._add_card_row(
            card_play, "lbl_resolve_render_timeline_proxy", self.tgl_resolve_render_timeline_proxy, False,
            lambda v: self.tgl_resolve_render_timeline_proxy.setChecked(v, animated=True),
            info_key="tt_resolve_render_timeline_proxy", is_advanced=False,
            section_key="sec_dav_playback", tab_key="tab_davinci",
            keywords_en="render davinci timeline preview proxy 720p 360p disable off",
        )

        self._proxy_res_options = [
            ("360p", "360p (640x360)"),
            ("480p", "480p (854x480)"),
            ("720p", "720p (1280x720)"),
            ("1080p", "1080p (1920x1080)"),
        ]
        self._proxy_res_label_to_key = {lbl: k for k, lbl in self._proxy_res_options}
        self._proxy_res_key_to_label = {k: lbl for k, lbl in self._proxy_res_options}
        cur_proxy_res = str(prefs.get("resolve_proxy_resolution", config.DEFAULT_SETTINGS["resolve_proxy_resolution"]) or "360p").lower()
        if cur_proxy_res not in self._proxy_res_key_to_label:
            cur_proxy_res = "360p"
        self.dropdown_proxy_res = CustomDropdown([lbl for _, lbl in self._proxy_res_options])
        self.dropdown_proxy_res.setText(self._proxy_res_key_to_label[cur_proxy_res])
        self._row_proxy_res = self._add_card_row(
            card_play, "lbl_resolve_proxy_resolution", self.dropdown_proxy_res,
            self._proxy_res_key_to_label[config.DEFAULT_SETTINGS["resolve_proxy_resolution"]],
            lambda v: self.dropdown_proxy_res.setText(v),
            info_key="tt_resolve_proxy_resolution", is_advanced=False,
            section_key="sec_dav_playback", tab_key="tab_davinci",
            options_static=[lbl for _, lbl in self._proxy_res_options],
            keywords_en="davinci resolve proxy resolution 360p 480p 720p 1080p",
        )
        self.lbl_proxy_res = self._row_proxy_res._label_widget

        auto_codec_lbl = self.txt("opt_proxy_codec_auto", "Auto (Recommended)")
        self._proxy_codec_options = [
            ("auto", auto_codec_lbl),
            ("h264", "H.264 / MP4"),
            ("h265", "H.265 / HEVC"),
            ("dnxhr_lb", "DNxHR LB"),
            ("prores_proxy", "ProRes 422 Proxy"),
            ("mjpeg", "MJPEG / Photo-JPEG"),
            ("cineform", "GoPro CineForm"),
        ]
        self._proxy_codec_label_to_key = {lbl: k for k, lbl in self._proxy_codec_options}
        self._proxy_codec_key_to_label = {k: lbl for k, lbl in self._proxy_codec_options}
        cur_proxy_codec = str(prefs.get("resolve_proxy_codec", config.DEFAULT_SETTINGS["resolve_proxy_codec"]) or "auto").lower()
        if cur_proxy_codec not in self._proxy_codec_key_to_label:
            cur_proxy_codec = "auto"
        self.dropdown_proxy_codec = CustomDropdown([lbl for _, lbl in self._proxy_codec_options])
        self.dropdown_proxy_codec.setText(self._proxy_codec_key_to_label[cur_proxy_codec])
        self._row_proxy_codec = self._add_card_row(
            card_play, "lbl_resolve_proxy_codec", self.dropdown_proxy_codec,
            self._proxy_codec_key_to_label[config.DEFAULT_SETTINGS["resolve_proxy_codec"]],
            lambda v: self.dropdown_proxy_codec.setText(v),
            info_key="tt_resolve_proxy_codec", is_advanced=False,
            section_key="sec_dav_playback", tab_key="tab_davinci",
            options_static=[lbl for _, lbl in self._proxy_codec_options],
            keywords_en="davinci resolve proxy codec auto h264 h265 dnxhr prores mjpeg cineform",
        )
        self.lbl_proxy_codec = self._row_proxy_codec._label_widget

        self._proxy_opts_anim = QVariantAnimation(self)
        self._proxy_opts_anim.setDuration(220)
        self._proxy_opts_anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._curr_proxy_opts_op = 1.0 if proxy_enabled_init else 0.35
        self._proxy_opts_anim.valueChanged.connect(self._apply_proxy_options_opacity)
        self.tgl_resolve_render_timeline_proxy.toggled.connect(
            lambda checked: self._update_proxy_options_availability(checked, animated=True)
        )
        self._update_proxy_options_availability(proxy_enabled_init, animated=False)

        l_dav.addWidget(card_play)
        l_dav.addStretch(1)
        return page_dav

    def _apply_proxy_options_opacity(self, val: float):
        self._curr_proxy_opts_op = float(val)
        self._apply_rows_dim_opacity(
            [
                ('_row_proxy_res', 'lbl_proxy_res', 'dropdown_proxy_res', 'disable'),
                ('_row_proxy_codec', 'lbl_proxy_codec', 'dropdown_proxy_codec', 'disable'),
            ],
            val,
        )

    def _update_proxy_options_availability(self, enabled: bool, animated: bool = False):
        target_op = 1.0 if enabled else 0.35
        if animated and self.isVisible() and hasattr(self, '_proxy_opts_anim'):
            self._proxy_opts_anim.stop()
            self._proxy_opts_anim.setStartValue(self._curr_proxy_opts_op)
            self._proxy_opts_anim.setEndValue(target_op)
            self._proxy_opts_anim.start()
        else:
            if hasattr(self, '_proxy_opts_anim'):
                self._proxy_opts_anim.stop()
            self._curr_proxy_opts_op = target_op
            self._apply_proxy_options_opacity(target_op)

    def _apply_linking_opacity(self, val: float):
        self._curr_linking_op = float(val)
        self._apply_rows_dim_opacity(
            [
                ('_row_link_av', 'lbl_link_av', 'tgl_link_av_clips', 'block'),
                ('_row_link_all', 'lbl_link_all', 'tgl_link_all_cut_tracks', 'block'),
                ('_row_xml_track', 'lbl_xml_track', 'tgl_xml_preserve_track_order', 'block'),
            ],
            val,
        )

    def _update_linking_availability(self, is_xml_on: bool, animated: bool = False):
        enabled = bool(is_xml_on)
        for tgl_attr in ('tgl_link_av_clips', 'tgl_link_all_cut_tracks', 'tgl_xml_preserve_track_order'):
            tgl = getattr(self, tgl_attr, None)
            if tgl is not None:
                tgl.set_blocked(not enabled)

        tt = "" if enabled else self.txt("tt_linking_requires_xml")
        for row_attr in ('_row_link_av', '_row_link_all', '_row_xml_track'):
            rw = getattr(self, row_attr, None)
            if rw is not None:
                rw.setToolTip(tt)

        target_op = 1.0 if enabled else 0.35
        if animated and self.isVisible():
            if hasattr(self, '_linking_anim'):
                self._linking_anim.stop()
                self._linking_anim.setStartValue(self._curr_linking_op)
                self._linking_anim.setEndValue(target_op)
                self._linking_anim.start()
        else:
            if hasattr(self, '_linking_anim'):
                self._linking_anim.stop()
            self._curr_linking_op = target_op
            self._apply_linking_opacity(target_op)
