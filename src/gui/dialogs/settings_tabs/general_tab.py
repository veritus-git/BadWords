#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: general_tab.py
ROLE: GUI Dialog Tab Mixin
DESCRIPTION:
General settings tab builder and auto-update / file-proxy dimming logic.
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


class GeneralTabMixin:

    def _build_page_general(self, prefs):
        self._current_building_page_idx = self.TAB_GENERAL
        page_gen = QWidget()
        scope_transparent(page_gen, border_none=False)
        l_gen = QVBoxLayout(page_gen)
        l_gen.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        l_gen.setSpacing(config.S(14))

        # Basic / Advanced view switch (preserved cleanly at top as liked by PO)
        view_btn_row = QHBoxLayout()
        view_btn_row.setContentsMargins(0, 0, 0, config.S(2))
        view_btn_row.setSpacing(config.S(10))

        self.btn_view_basic = QPushButton(self.txt("btn_view_basic"))
        self.btn_view_basic.setFixedHeight(config.S(30))
        self.btn_view_basic.setMinimumWidth(0)
        self.btn_view_basic.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.btn_view_basic.setCursor(Qt.PointingHandCursor)
        self.active_btn_style = (
            f"background-color: #1b8745; color: white; border: 1px solid #125c2f; "
            f"border-radius: {config.S(5)}px; font-weight: bold; font-size: {config.FS_PX(10)}px; "
            f"padding: 0px {config.S(6)}px;"
        )
        self.inactive_btn_style = (
            f"background-color: {SETTINGS_CARD_BG}; color: #8c8c8c; border: 1px solid {SETTINGS_CARD_BORDER}; "
            f"border-radius: {config.S(5)}px; font-weight: normal; font-size: {config.FS_PX(10)}px; "
            f"padding: 0px {config.S(6)}px;"
        )
        self.btn_view_basic.setStyleSheet(self.active_btn_style if self._is_basic_mode else self.inactive_btn_style)
        self.btn_view_basic.clicked.connect(lambda: self._set_view_mode('basic'))

        self.btn_view_advanced = QPushButton(self.txt("btn_view_advanced"))
        self.btn_view_advanced.setFixedHeight(config.S(30))
        self.btn_view_advanced.setMinimumWidth(0)
        self.btn_view_advanced.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.btn_view_advanced.setCursor(Qt.PointingHandCursor)
        self.btn_view_advanced.setStyleSheet(self.active_btn_style if not self._is_basic_mode else self.inactive_btn_style)
        self.btn_view_advanced.clicked.connect(lambda: self._set_view_mode('advanced'))

        view_btn_row.addWidget(self.btn_view_basic, 1)
        view_btn_row.addWidget(self.btn_view_advanced, 1)
        l_gen.addLayout(view_btn_row)

        self._register_search_entry(
            self.TAB_GENERAL, self.btn_view_advanced,
            title_key="lbl_view_mode", tab_key="tab_general",
            options_keys=["btn_view_basic", "btn_view_advanced"],
            keywords_en="basic advanced view mode settings",
        )

        # ── Version / Update card ─────────────────────────────────────────
        ver_card = SettingsCard(parent=page_gen)
        ver_top = QWidget(ver_card)
        scope_transparent(ver_top)
        ver_row = QHBoxLayout(ver_top)
        ver_row.setContentsMargins(config.S(16), config.S(12), config.S(16), config.S(12))
        ver_row.setSpacing(config.S(8))

        lbl_ver_key = QLabel(self.txt("lbl_ver_installed") + ":", ver_top)
        lbl_ver_key.setStyleSheet(f"color: #909090; font-size: {config.FS_PX(9.5)}px; background: transparent;")
        lbl_ver_val = QLabel(config.VERSION, ver_top)
        lbl_ver_val.setStyleSheet(f"color: #ffffff; font-size: {config.FS_PX(11)}px; font-weight: bold; background: transparent;")
        self._lbl_ver_icon = QLabel(ver_top)
        self._lbl_ver_icon.setFixedSize(config.S(14), config.S(14))
        self._lbl_ver_icon.setAlignment(Qt.AlignCenter)
        self._lbl_ver_icon.setPixmap(get_vector_pixmap("check", size=config.S(12), color="#39ff7a"))
        scope_transparent(self._lbl_ver_icon)
        self._lbl_ver_icon.hide()

        self._lbl_ver_status = QLabel("...", ver_top)
        self._lbl_ver_status.setWordWrap(True)
        self._lbl_ver_status.setMinimumWidth(0)
        self._lbl_ver_status.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._lbl_ver_status.setStyleSheet(f"color: #777777; font-size: {config.FS_PX(9)}px; background: transparent;")
        self._btn_ver_check = QPushButton(self.txt("btn_check_updates_now"), ver_top)
        self._btn_ver_check.setObjectName("btn_ghost_sm")
        self._btn_ver_check.setStyleSheet(f"padding: {config.S(3)}px {config.S(10)}px; font-size: {config.FS_PX(9)}px;")
        self._btn_ver_check.setCursor(Qt.PointingHandCursor)
        self._btn_ver_check.hide()

        self._btn_ver_update = QPushButton(self.txt("btn_settings_update_now"), ver_top)
        self._btn_ver_update.setObjectName("btn_ghost_sm")
        self._btn_ver_update.setStyleSheet(f"padding: {config.S(3)}px {config.S(10)}px; font-size: {config.FS_PX(9)}px;")
        self._btn_ver_update.setCursor(Qt.PointingHandCursor)
        self._btn_ver_update.hide()

        ver_row.addWidget(lbl_ver_key)
        ver_row.addWidget(lbl_ver_val)
        ver_row.addSpacing(config.S(10))
        ver_row.addWidget(self._lbl_ver_icon)
        ver_row.addWidget(self._lbl_ver_status, 1)
        ver_row.addWidget(self._btn_ver_check)
        ver_row.addWidget(self._btn_ver_update)
        ver_card._lay.addWidget(ver_top)

        auto_check_on = bool(prefs.get('auto_check_updates', True))
        self.tgl_auto_check_updates = ToggleSwitch()
        self.tgl_auto_check_updates.setChecked(auto_check_on, animated=False)
        self._add_card_row(
            ver_card, "lbl_auto_check_updates", self.tgl_auto_check_updates,
            True, lambda v: self.tgl_auto_check_updates.setChecked(v, animated=True),
            info_key="tt_auto_check_updates", tab_key="tab_general",
            keywords_en="update version check notify", show_revert=False,
        )

        self.tgl_auto_update_on_start = ToggleSwitch()
        self.tgl_auto_update_on_start.setChecked(
            bool(prefs.get('auto_update_on_start', False)) if auto_check_on else False,
            animated=False,
        )
        self._row_auto_update_on_start = self._add_card_row(
            ver_card, "lbl_auto_update_on_start", self.tgl_auto_update_on_start,
            False, lambda v: self.tgl_auto_update_on_start.setChecked(v, animated=True),
            info_key="tt_auto_update_on_start", is_advanced=True, tab_key="tab_general",
            keywords_en="auto update startup silent", show_revert=False,
        )

        self.tgl_update_include_beta = ToggleSwitch()
        self.tgl_update_include_beta.setChecked(
            bool(prefs.get('update_include_beta', False)),
            animated=False,
        )
        self._row_update_include_beta = self._add_card_row(
            ver_card, "lbl_update_include_beta", self.tgl_update_include_beta,
            False, lambda v: self.tgl_update_include_beta.setChecked(v, animated=True),
            info_key="tt_update_include_beta", is_advanced=False, tab_key="tab_general",
            keywords_en="beta prerelease pre-release preview update channel", show_revert=False,
        )

        self._upd_dim_anim = QVariantAnimation(self)
        self._upd_dim_anim.setDuration(220)
        self._upd_dim_anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._upd_dim_anim.valueChanged.connect(self._apply_auto_update_dim_opacity)
        self._curr_upd_op = 1.0

        def _on_auto_check_toggled(checked: bool):
            enabled = bool(checked)
            if not enabled:
                if self.tgl_auto_update_on_start.isChecked():
                    self.tgl_auto_update_on_start.setChecked(False, animated=True)
                self._update_auto_update_availability(False, animated=True)
                if not getattr(self._get_main_window(), '_pending_update_ver', None) and self._btn_ver_update.isHidden():
                    self._lbl_ver_icon.hide()
                    self._lbl_ver_status.setText(self.txt("msg_updates_disabled"))
                    self._lbl_ver_status.setStyleSheet(f"color: #888888; font-size: {config.FS_PX(9)}px; background: transparent;")
                    self._btn_ver_check.show()
            else:
                self._update_auto_update_availability(True, animated=True)
                self._btn_ver_check.hide()
                if self._lbl_ver_status.text() in (self.txt("msg_updates_disabled"), "..."):
                    self._run_ver_check(force_refresh=False)

        self.tgl_auto_check_updates.toggled.connect(_on_auto_check_toggled)
        self._update_auto_update_availability(auto_check_on, animated=False)

        l_gen.addWidget(ver_card)

        # Async update check wiring
        _card_engine = self.engine

        def _card_lang():
            p = _card_engine.load_preferences() or {}
            return p.get('gui_lang', 'en')

        def _on_update_known_for_card(latest_ver, gh_url, gl_url, release_notes=""):
            try:
                self._lbl_ver_icon.hide()
                self._btn_ver_check.hide()
                self._btn_ver_check.setEnabled(True)
                main_win = self._get_main_window()
                pending = getattr(main_win, '_pending_update_ver', None)
                if pending and pending == latest_ver:
                    self._lbl_ver_status.setText(self.txt('lbl_ver_pending_restart'))
                    self._lbl_ver_status.setStyleSheet(
                        f"color: #f4a641; font-size: {config.FS_PX(9)}px; font-weight: bold; background: transparent;"
                    )
                    self._btn_ver_update.hide()
                    return

                from gui.dialogs.update_dialog import is_prerelease_version
                is_pre = bool(getattr(getattr(self, '_settings_ver_thread', None), 'latest_is_prerelease', False)) or is_prerelease_version(latest_ver)
                ver_tag_txt = f"{latest_ver} [BETA]" if is_pre else f"{latest_ver}"
                self._lbl_ver_status.setText(f"{self.txt('lbl_ver_update_avail')} {ver_tag_txt}")
                self._lbl_ver_status.setStyleSheet(f"color: #f4a641; font-size: {config.FS_PX(9)}px; background: transparent;")
                self._btn_ver_update.show()
            except RuntimeError:
                return

            def _do_inline_update():
                import threading
                from osdoc import log_info, log_error
                from gui import UpdateNotifyDialog as _UND
                from engine.updater_service import (
                    has_pending_update,
                    is_update_in_progress,
                    run_inline_updater_script,
                )
                is_win = _card_engine.os_doc.is_win
                urls = [_UND._UPDATE_SCRIPT, _UND._UPDATE_SCRIPT_GL]
                target_ver = latest_ver
                target_gh_url = gh_url
                install_dir = getattr(_card_engine.os_doc, 'install_dir', '')

                if is_update_in_progress():
                    self._lbl_ver_status.setText(
                        _txt(_card_lang(), 'update_notify_already_running', default="An update is already in progress in the background.")
                    )
                    self._lbl_ver_status.setStyleSheet(
                        f"color: #f4a641; font-size: {config.FS_PX(9)}px; background: transparent;"
                    )
                    return

                self._btn_ver_update.setEnabled(False)
                self._btn_ver_update.setText(_txt(_card_lang(), 'update_notify_updating'))
                self._lbl_ver_status.setText(_txt(_card_lang(), 'update_notify_wait'))
                self._lbl_ver_status.setStyleSheet(
                    f"color: #888; font-size: {config.FS_PX(9)}px; font-style: italic; background: transparent;"
                )

                class _Bridge(QObject):
                    done = Signal(bool, str)
                _bridge = _Bridge(self)

                def _notify_done(success: bool, err: str) -> None:
                    # INVARIANT (#032): Settings dialog may be closed/deleted while updater runs.
                    if safe_emit(_bridge, _bridge.done, success, err):
                        return
                    if success:
                        log_info("[Updater] Card update succeeded (settings closed).")
                    else:
                        log_error(f"[Updater] Card update failed (settings closed): {err}")
                        try:
                            from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                            if is_technical_update_error(err):
                                send_nonfatal_technical_report(
                                    "Updater failure (settings)",
                                    err,
                                    extra_context={"target_version": target_ver},
                                )
                        except Exception:
                            pass

                def _on_done(success, err):
                    if not _is_valid_qobj(self):
                        return
                    lbl_status = getattr(self, "_lbl_ver_status", None)
                    btn_update = getattr(self, "_btn_ver_update", None)
                    if success:
                        log_info("[Updater] Card update succeeded.")
                        mw_done = self._get_main_window()
                        if mw_done is not None:
                            try:
                                mw_done._pending_update_ver = target_ver
                            except Exception:
                                pass
                        if _is_valid_qobj(lbl_status):
                            if has_pending_update(install_dir):
                                staged_msg = _txt(_card_lang(), 'update_notify_staged_ready')
                                lbl_status.setText(self.txt('lbl_ver_pending_restart'))
                                lbl_status.setStyleSheet(
                                    f"color: #f4a641; font-size: {config.FS_PX(9)}px; font-weight: bold; background: transparent;"
                                )
                                lbl_status.setProperty("bw_staged_tooltip", staged_msg)
                                if getattr(self, "_ver_status_tt_filter", None) is None:
                                    self._ver_status_tt_filter = _IdeHoverTooltipFilter(
                                        self,
                                        lambda l=lbl_status: l.property("bw_staged_tooltip") or "" if _is_valid_qobj(l) else "",
                                        anchor_widget=lbl_status,
                                    )
                                    lbl_status.installEventFilter(self._ver_status_tt_filter)
                            else:
                                lbl_status.setText(_txt(_card_lang(), 'update_notify_success'))
                                lbl_status.setStyleSheet(f"color: #39ff7a; font-size: {config.FS_PX(9)}px; background: transparent;")
                                lbl_status.setProperty("bw_staged_tooltip", "")
                        if _is_valid_qobj(btn_update):
                            btn_update.hide()
                    else:
                        log_error(f"[Updater] Card update failed: {err}")
                        try:
                            from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                            if is_technical_update_error(err):
                                send_nonfatal_technical_report(
                                    "Updater failure (settings)",
                                    err,
                                    extra_context={"target_version": target_ver},
                                )
                        except Exception:
                            pass
                        if _is_valid_qobj(lbl_status):
                            lbl_status.setText(_txt(_card_lang(), 'update_notify_failed'))
                            lbl_status.setStyleSheet(f"color: #ed4245; font-size: {config.FS_PX(9)}px; background: transparent;")
                        if _is_valid_qobj(btn_update):
                            btn_update.setText(_txt(_card_lang(), 'update_notify_win_btn'))
                            btn_update.setEnabled(True)
                            try:
                                btn_update.clicked.disconnect()
                            except Exception:
                                pass
                            from gui import UpdateNotifyDialog as _UND2
                            btn_update.clicked.connect(lambda: _UND2._open_url(target_gh_url))
                            btn_update.show()

                _bridge.done.connect(_on_done)

                def _worker():
                    success, err = run_inline_updater_script(
                        install_dir=install_dir,
                        target_ver=target_ver,
                        is_win=is_win,
                        urls=urls,
                        os_doc=getattr(_card_engine, 'os_doc', None),
                        stage_only=True,
                        log_prefix="[Updater]",
                    )
                    _notify_done(success, err)

                threading.Thread(target=_worker, daemon=True).start()

            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    self._btn_ver_update.clicked.disconnect()
                except Exception:
                    pass
            self._btn_ver_update.clicked.connect(_do_inline_update)

        def _on_check_done_for_card():
            try:
                self._btn_ver_check.setEnabled(True)
                if self._lbl_ver_status.text() in ("...", self.txt("lbl_ver_checking")):
                    self._lbl_ver_status.setText(self.txt("lbl_ver_up_to_date"))
                    self._lbl_ver_status.setStyleSheet(f"color: #39ff7a; font-size: {config.FS_PX(9)}px; background: transparent;")
                    self._lbl_ver_icon.show()
                    if not self.tgl_auto_check_updates.isChecked():
                        self._btn_ver_check.show()
            except RuntimeError:
                pass

        def _run_ver_check(force_refresh: bool = False):
            if force_refresh:
                _dialog_facade('UpdateCheckThread', _DefaultUpdateCheckThread)._checked = False
            self._lbl_ver_icon.hide()
            self._btn_ver_update.hide()
            self._btn_ver_check.setEnabled(False)
            self._lbl_ver_status.setText(self.txt("lbl_ver_checking"))
            self._lbl_ver_status.setStyleSheet(f"color: #888888; font-size: {config.FS_PX(9)}px; background: transparent;")
            include_beta = self.tgl_update_include_beta.isChecked() if hasattr(self, 'tgl_update_include_beta') else False
            _thr = _dialog_facade('UpdateCheckThread', _DefaultUpdateCheckThread)(config.VERSION, include_beta=include_beta, parent=self)
            _thr.update_available.connect(_on_update_known_for_card)
            _thr.finished.connect(_on_check_done_for_card)
            _thr.finished.connect(_thr.deleteLater)
            self._settings_ver_thread = _thr
            _thr.start()

        self._run_ver_check = _run_ver_check
        self._btn_ver_check.clicked.connect(lambda _c=False: _run_ver_check(force_refresh=True))
        self.tgl_update_include_beta.toggled.connect(
            lambda _c=False: (
                _run_ver_check(force_refresh=True)
                if (self.isVisible() and self.tgl_auto_check_updates.isChecked())
                else None
            )
        )

        def _sync_ver_card_state(auto_enabled: bool):
            from engine.updater_service import has_pending_update
            mw = self._get_main_window()
            inst_dir = getattr(getattr(_card_engine, 'os_doc', None), 'install_dir', '')
            p_ver = getattr(mw, '_pending_update_ver', None) or (has_pending_update(inst_dir) if isinstance(inst_dir, str) else False)
            if p_ver:
                self._lbl_ver_status.setText(self.txt('lbl_ver_pending_restart'))
                self._lbl_ver_status.setStyleSheet(
                    f"color: #f4a641; font-size: {config.FS_PX(9)}px; font-weight: bold; background: transparent;"
                )
                self._lbl_ver_icon.hide()
                self._btn_ver_check.hide()
                self._btn_ver_update.hide()
            elif not auto_enabled:
                self._lbl_ver_icon.hide()
                self._btn_ver_update.hide()
                self._lbl_ver_status.setText(self.txt("msg_updates_disabled"))
                self._lbl_ver_status.setStyleSheet(f"color: #888888; font-size: {config.FS_PX(9)}px; background: transparent;")
                self._btn_ver_check.setEnabled(True)
                self._btn_ver_check.show()
            else:
                self._btn_ver_check.hide()
                if self.isVisible():
                    self._ver_check_pending_on_show = False
                    _run_ver_check(force_refresh=False)
                else:
                    self._ver_check_pending_on_show = True
                    self._lbl_ver_status.setText(self.txt("lbl_ver_checking"))
                    self._lbl_ver_status.setStyleSheet(f"color: #888888; font-size: {config.FS_PX(9)}px; background: transparent;")

        self._sync_ver_card_state = _sync_ver_card_state
        _sync_ver_card_state(auto_check_on)

        # ── Main General Preferences Card ─────────────────────────────────
        gen_card = SettingsCard(parent=page_gen)

        self.dropdown_lang = CustomDropdown(list(config.SUPPORTED_LANGS.values()))
        current_lang_code = prefs.get('gui_lang', 'en')
        self.dropdown_lang.setText(config.SUPPORTED_LANGS.get(current_lang_code, 'English'))

        def _on_lang_changed(val):
            code = next((k for k, v in config.SUPPORTED_LANGS.items() if v == val), 'en')
            cur_prefs = self.engine.load_preferences() or {}
            if code == cur_prefs.get('gui_lang'):
                return

            cur_prefs['gui_lang'] = code
            self.engine.save_preferences(cur_prefs)
            if hasattr(self, '_initial_state') and isinstance(self._initial_state, dict):
                self._initial_state['gui_lang'] = code

            target = config.TRANS.get(code, config.TRANS['en'])
            if hasattr(self, 'combo_view') and self.combo_view is not None:
                cur_mode = self.combo_view.property("view_mode_key")
                if not cur_mode or cur_mode not in ('segmented', 'continuous'):
                    cur_txt = self.combo_view.currentText()
                    cur_mode = 'segmented' if _is_segmented_text(cur_txt) else ('continuous' if _is_continuous_text(cur_txt) else cur_prefs.get('view_mode', 'segmented'))
                self.combo_view.setProperty("view_mode_key", cur_mode)
                self.combo_view.options_list = [target.get("opt_continuous_flow", "Continuous flow"), target.get("opt_segmented_blocks", "Segmented blocks")]
                self.combo_view.blockSignals(True)
                self.combo_view.setText(target.get("opt_segmented_blocks" if cur_mode == "segmented" else "opt_continuous_flow"))
                self.combo_view.blockSignals(False)

            if hasattr(self, 'combo_mouse_lmb') and self.combo_mouse_lmb is not None:
                cur_lmb = self.combo_mouse_lmb.property("mouse_mode_key") or _get_mouse_mode_from_text(self.combo_mouse_lmb.currentText(), cur_prefs.get('mouse_lmb_mode', 'text'))
                if cur_lmb not in ('text', 'box', 'brush'):
                    cur_lmb = 'text'
                self.combo_mouse_lmb.setProperty("mouse_mode_key", cur_lmb)
                self.combo_mouse_lmb.options_list = [target.get("opt_mouse_box", "Box selection"), target.get("opt_mouse_text", "Text selection"), target.get("opt_mouse_brush", "Brush selection")]
                lmb_map = {'text': target.get("opt_mouse_text", "Text selection"), 'box': target.get("opt_mouse_box", "Box selection"), 'brush': target.get("opt_mouse_brush", "Brush selection")}
                self.combo_mouse_lmb.blockSignals(True)
                self.combo_mouse_lmb.setText(lmb_map.get(cur_lmb, target.get("opt_mouse_text", "Text selection")))
                self.combo_mouse_lmb.blockSignals(False)

            if hasattr(self, 'combo_standalone_sensitivity') and self.combo_standalone_sensitivity is not None:
                cur_sens = self.combo_standalone_sensitivity.property("sensitivity_key") or cur_prefs.get('algo_standalone_sensitivity', 'balanced')
                if cur_sens not in ('conservative', 'balanced', 'aggressive'):
                    cur_sens = 'balanced'
                self.combo_standalone_sensitivity.setProperty("sensitivity_key", cur_sens)
                sens_map = {
                    'conservative': target.get("opt_sens_conservative", "Conservative"),
                    'balanced': target.get("opt_sens_balanced", "Balanced"),
                    'aggressive': target.get("opt_sens_aggressive", "Aggressive"),
                }
                self.combo_standalone_sensitivity.options_list = [
                    sens_map['conservative'], sens_map['balanced'], sens_map['aggressive']
                ]
                self.combo_standalone_sensitivity.blockSignals(True)
                self.combo_standalone_sensitivity.setText(sens_map.get(cur_sens, sens_map['balanced']))
                self.combo_standalone_sensitivity.blockSignals(False)

            if hasattr(self, 'dropdown_audio_device') and self.dropdown_audio_device is not None:
                auto_txt = target.get("opt_audio_device_auto", "Auto (System Default)")
                cur_id = self.dropdown_audio_device.property("audio_device_id") or "auto"
                if callable(getattr(self, '_refresh_audio_device_map', None)):
                    self._refresh_audio_device_map(allow_scan=False)
                if cur_id == "auto":
                    self.dropdown_audio_device.blockSignals(True)
                    self.dropdown_audio_device.setText(auto_txt)
                    self.dropdown_audio_device.blockSignals(False)

            if hasattr(self, 'dropdown_project_library_max_projects') and self.dropdown_project_library_max_projects is not None:
                cur_lim = self._proj_lib_limit_label_to_val.get(
                    self.dropdown_project_library_max_projects.currentText(),
                    int(cur_prefs.get('project_library_max_projects', 20)),
                )
                unlim_lbl = target.get("opt_project_library_unlimited", "Unlimited")
                self._proj_lib_limit_options = [
                    (10, "10"),
                    (20, "20"),
                    (50, "50"),
                    (100, "100"),
                    (0, unlim_lbl),
                ]
                self._proj_lib_limit_label_to_val = {lbl: val for val, lbl in self._proj_lib_limit_options}
                self._proj_lib_limit_val_to_label = {val: lbl for val, lbl in self._proj_lib_limit_options}
                self.dropdown_project_library_max_projects.options_list = [lbl for _, lbl in self._proj_lib_limit_options]
                self.dropdown_project_library_max_projects.blockSignals(True)
                self.dropdown_project_library_max_projects.setText(
                    self._proj_lib_limit_val_to_label.get(cur_lim, "20")
                )
                self.dropdown_project_library_max_projects.blockSignals(False)

            if hasattr(self, 'textedit_prompt') and self.textedit_prompt:
                new_auto = config.get_whisper_prompt_for_lang(cur_prefs.get('lang', 'Auto'), gui_lang=code)
                self.textedit_prompt.setPlaceholderText(new_auto)
                cur_text = self.textedit_prompt.toPlainText().strip()
                if not cur_text or config.is_default_whisper_prompt(cur_text):
                    self.textedit_prompt.setPlainText("")

            _live_fb_manual = getattr(
                self,
                '_multilingual_fallback_manual',
                bool(cur_prefs.get('multilingual_fallback_manual', False)),
            )
            if not _live_fb_manual:
                if hasattr(self, 'dropdown_multilingual_fallback') and self.dropdown_multilingual_fallback is not None:
                    fb_lbl = config.SUPPORTED_LANGUAGES.get(code, 'English')
                    self.dropdown_multilingual_fallback.setProperty("fallback_lang_code", "")
                    self.dropdown_multilingual_fallback.blockSignals(True)
                    self.dropdown_multilingual_fallback.setText(fb_lbl)
                    self.dropdown_multilingual_fallback.blockSignals(False)
                if not cur_prefs.get('multilingual_fallback_manual', False):
                    main_win = self._get_main_window()
                    if main_win and hasattr(main_win, '_sync_multilingual_ui'):
                        try:
                            main_win._sync_multilingual_ui(animated=False)
                        except Exception:
                            pass

            title = target.get('msg_title_language_changed', 'Language Changed')
            message = target.get('msg_restart_lang_pending', target.get('msg_restart_lang', 'Language changed. Full changes will apply on restart.'))
            ok_text = target.get('btn_ok', 'OK')
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, title, message, ok_text).exec()

        self.dropdown_lang.valueChanged.connect(_on_lang_changed)

        def _reset_lang(val):
            self.dropdown_lang.setText(val)
            _on_lang_changed(val)

        self._add_card_row(
            gen_card, "lbl_language", self.dropdown_lang, 'English', _reset_lang,
            add_divider_above=False, tab_key="tab_general",
            options_static=list(config.SUPPORTED_LANGS.values()),
            keywords_en="language translation locale polish english",
        )

        # Audio Output Device selector (with live QMediaDevices hotplug enumeration)
        self._audio_device_id_by_label = {}
        self._audio_device_label_by_id = {}
        saved_audio_dev = str(prefs.get('audio_output_device', config.DEFAULT_SETTINGS.get('audio_output_device', 'auto')) or 'auto').strip() or 'auto'

        def _refresh_audio_device_map(allow_scan: bool = True):
            import gui.components.audio_preview as _ap_mod
            auto_lbl = self.txt("opt_audio_device_auto", "Auto (System Default)")
            id_to_lbl = {"auto": auto_lbl}
            lbl_to_id = {auto_lbl: "auto"}
            labels = [auto_lbl]
            used = {auto_lbl}
            # Avoid synchronous QMediaDevices.audioOutputs() scan on initial Settings open
            # when cache is cold; scan on dropdown open or deferred post-show warmup.
            if allow_scan or getattr(_ap_mod, "_AUDIO_OUTPUTS_CACHE", None) is not None:
                for dev_id, desc, _is_def in _ap_mod.get_available_audio_outputs(force_refresh=bool(allow_scan)):
                    lbl = desc
                    if lbl in used:
                        lbl = f"{desc} ({dev_id[:12]})"
                    used.add(lbl)
                    labels.append(lbl)
                    lbl_to_id[lbl] = dev_id
                    id_to_lbl[dev_id] = lbl
            elif saved_audio_dev and saved_audio_dev != "auto":
                labels.append(saved_audio_dev)
                lbl_to_id[saved_audio_dev] = saved_audio_dev
                id_to_lbl[saved_audio_dev] = saved_audio_dev
            self._audio_device_id_by_label = lbl_to_id
            self._audio_device_label_by_id = id_to_lbl
            return labels

        self._refresh_audio_device_map = _refresh_audio_device_map
        self.dropdown_audio_device = CustomDropdown(
            _refresh_audio_device_map(allow_scan=False),
            options_getter=lambda: _refresh_audio_device_map(allow_scan=True),
        )
        self.dropdown_audio_device.setProperty("audio_device_id", saved_audio_dev)
        self.dropdown_audio_device.setText(self._audio_device_label_by_id.get(saved_audio_dev, self.txt("opt_audio_device_auto", "Auto (System Default)")))

        def _on_audio_dev_changed(val):
            _refresh_audio_device_map(allow_scan=False)
            dev_id = self._audio_device_id_by_label.get(val, "auto")
            self.dropdown_audio_device.setProperty("audio_device_id", dev_id)

        self.dropdown_audio_device.valueChanged.connect(_on_audio_dev_changed)

        def _reset_audio_dev(val):
            _refresh_audio_device_map(allow_scan=False)
            self.dropdown_audio_device.setProperty("audio_device_id", "auto")
            self.dropdown_audio_device.setText(self.txt("opt_audio_device_auto", "Auto (System Default)"))

        self._add_card_row(
            gen_card, "lbl_audio_output_device", self.dropdown_audio_device,
            self.txt("opt_audio_device_auto", "Auto (System Default)"), _reset_audio_dev,
            info_key="tt_audio_output_device", tab_key="tab_general",
            keywords_en="audio output device headphones speakers sound playback sink",
        )

        # App Icon visual selector
        icon_row = QHBoxLayout()
        icon_row.setSpacing(config.S(6))
        icon_row.setContentsMargins(0, 0, 0, 0)
        self.icon_group = QButtonGroup(self)
        self.icon_group.setExclusive(True)

        icon_names = ["default", "monochrome", "whiteb", "white"]
        saved_icon = prefs.get('app_icon', 'default')
        for i, name in enumerate(icon_names):
            btn = SquareIconButton(name)
            if name == saved_icon:
                btn.setChecked(True)
            self.icon_group.addButton(btn, i)
            icon_row.addWidget(btn, 1)

        icon_container = QWidget()
        icon_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        icon_container.setLayout(icon_row)

        def _reset_icon(_val="default"):
            for btn in self.icon_group.buttons():
                if btn.property("icon_name") == "default":
                    btn.setChecked(True)
                    break

        self._add_card_row(
            gen_card, "lbl_app_icon", icon_container, 'default', _reset_icon,
            tab_key="tab_general", min_widget_w=config.S(140), max_widget_w=config.S(220),
            keywords_en="app icon logo monochrome white",
        )

        # Show panel headers [Advanced] - saved consistently on Apply
        self.tgl_show_panel_headers = ToggleSwitch()
        self.tgl_show_panel_headers.setChecked(bool(prefs.get("show_panel_headers", True)), animated=False)
        self._add_card_row(
            gen_card, "lbl_show_panel_headers", self.tgl_show_panel_headers,
            True, lambda v: self.tgl_show_panel_headers.setChecked(v, animated=True),
            info_key="tt_show_panel_headers", is_advanced=True, tab_key="tab_general",
            keywords_en="panel headers titles descriptions",
        )

        l_gen.addWidget(gen_card)

        # ── Local Files (>1080p) Preview Proxy Card (Decision 1A) ─────────
        l_gen.addWidget(SettingsSectionLabel(self.txt("sec_local_proxy", "Local Files Preview Proxy"), page_gen))
        local_proxy_card = SettingsCard(parent=page_gen)

        self.tgl_file_mode_proxy = ToggleSwitch()
        file_proxy_init = bool(prefs.get("file_mode_proxy_enabled", config.DEFAULT_SETTINGS["file_mode_proxy_enabled"]))
        self.tgl_file_mode_proxy.setChecked(file_proxy_init, animated=False)
        self._row_file_mode_proxy = self._add_card_row(
            local_proxy_card, "lbl_file_mode_proxy_enabled", self.tgl_file_mode_proxy,
            config.DEFAULT_SETTINGS["file_mode_proxy_enabled"],
            lambda v: self.tgl_file_mode_proxy.setChecked(v, animated=True),
            info_key="tt_file_mode_proxy_enabled", add_divider_above=False,
            section_key="sec_local_proxy", tab_key="tab_general",
            keywords_en="file mode local files preview proxy 4k 2k >1080p 360p disable off",
        )

        self._file_proxy_thresh_options = [
            ("all", self.txt("opt_file_proxy_thresh_all", "All videos")),
            ("above_720p", self.txt("opt_file_proxy_thresh_720p", "Above 720p (1080p+)")),
            ("above_1080p", self.txt("opt_file_proxy_thresh_1080p", "Above 1080p (1440p / 4K+)")),
            ("above_1440p", self.txt("opt_file_proxy_thresh_1440p", "Above 1440p (4K+)")),
        ]
        self._file_proxy_thresh_label_to_key = {lbl: k for k, lbl in self._file_proxy_thresh_options}
        self._file_proxy_thresh_key_to_label = {k: lbl for k, lbl in self._file_proxy_thresh_options}
        cur_file_thresh = str(
            prefs.get("file_mode_proxy_threshold", config.DEFAULT_SETTINGS["file_mode_proxy_threshold"]) or "above_1080p"
        ).lower()
        if cur_file_thresh not in self._file_proxy_thresh_key_to_label:
            cur_file_thresh = "above_1080p"
        self.dropdown_file_proxy_threshold = CustomDropdown([lbl for _, lbl in self._file_proxy_thresh_options])
        self.dropdown_file_proxy_threshold.setText(self._file_proxy_thresh_key_to_label[cur_file_thresh])
        self._row_file_proxy_threshold = self._add_card_row(
            local_proxy_card, "lbl_file_mode_proxy_threshold", self.dropdown_file_proxy_threshold,
            self._file_proxy_thresh_key_to_label[config.DEFAULT_SETTINGS["file_mode_proxy_threshold"]],
            lambda v: self.dropdown_file_proxy_threshold.setText(v),
            info_key="tt_file_mode_proxy_threshold", is_advanced=False,
            section_key="sec_local_proxy", tab_key="tab_general",
            options_static=[lbl for _, lbl in self._file_proxy_thresh_options],
            keywords_en="local files file mode proxy threshold quality all videos 720p 1080p 1440p 4k",
        )
        self.lbl_file_proxy_threshold = self._row_file_proxy_threshold._label_widget

        self._file_proxy_res_options = [
            ("360p", "360p (640x360)"),
            ("480p", "480p (854x480)"),
            ("720p", "720p (1280x720)"),
            ("1080p", "1080p (1920x1080)"),
        ]
        self._file_proxy_res_label_to_key = {lbl: k for k, lbl in self._file_proxy_res_options}
        self._file_proxy_res_key_to_label = {k: lbl for k, lbl in self._file_proxy_res_options}
        cur_file_res = str(
            prefs.get("file_mode_proxy_resolution", config.DEFAULT_SETTINGS["file_mode_proxy_resolution"]) or "360p"
        ).lower()
        if cur_file_res not in self._file_proxy_res_key_to_label:
            cur_file_res = "360p"
        self.dropdown_file_proxy_res = CustomDropdown([lbl for _, lbl in self._file_proxy_res_options])
        self.dropdown_file_proxy_res.setText(self._file_proxy_res_key_to_label[cur_file_res])
        self._row_file_proxy_res = self._add_card_row(
            local_proxy_card, "lbl_file_mode_proxy_resolution", self.dropdown_file_proxy_res,
            self._file_proxy_res_key_to_label[config.DEFAULT_SETTINGS["file_mode_proxy_resolution"]],
            lambda v: self.dropdown_file_proxy_res.setText(v),
            info_key="tt_file_mode_proxy_resolution", is_advanced=False,
            section_key="sec_local_proxy", tab_key="tab_general",
            options_static=[lbl for _, lbl in self._file_proxy_res_options],
            keywords_en="local files file mode proxy resolution 360p 480p 720p 1080p 4k",
        )
        self.lbl_file_proxy_res = self._row_file_proxy_res._label_widget

        self._file_proxy_opts_anim = QVariantAnimation(self)
        self._file_proxy_opts_anim.setDuration(220)
        self._file_proxy_opts_anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._curr_file_proxy_opts_op = 1.0 if file_proxy_init else 0.35
        self._file_proxy_opts_anim.valueChanged.connect(self._apply_file_proxy_options_opacity)
        self.tgl_file_mode_proxy.toggled.connect(
            lambda checked: self._update_file_proxy_options_availability(checked, animated=True)
        )
        self._update_file_proxy_options_availability(file_proxy_init, animated=False)

        l_gen.addWidget(local_proxy_card)

        # ── Project Library Card (Note #031 Stage 1, PO Decision 2A) ──────
        l_gen.addWidget(SettingsSectionLabel(self.txt("sec_project_library", "Project Library"), page_gen))
        project_lib_card = SettingsCard(parent=page_gen)

        self._proj_lib_limit_options = [
            (10, "10"),
            (20, "20"),
            (50, "50"),
            (100, "100"),
            (0, self.txt("opt_project_library_unlimited", "Unlimited")),
        ]
        self._proj_lib_limit_label_to_val = {lbl: val for val, lbl in self._proj_lib_limit_options}
        self._proj_lib_limit_val_to_label = {val: lbl for val, lbl in self._proj_lib_limit_options}
        raw_proj_lim = prefs.get(
            "project_library_max_projects",
            config.DEFAULT_SETTINGS.get("project_library_max_projects", 20),
        )
        try:
            cur_proj_lim = 20 if isinstance(raw_proj_lim, bool) else int(raw_proj_lim)
        except (TypeError, ValueError):
            cur_proj_lim = 20
        if cur_proj_lim not in self._proj_lib_limit_val_to_label:
            cur_proj_lim = 20

        self.dropdown_project_library_max_projects = CustomDropdown(
            [lbl for _, lbl in self._proj_lib_limit_options]
        )
        self.dropdown_project_library_max_projects.setText(self._proj_lib_limit_val_to_label[cur_proj_lim])
        self._row_project_library_max_projects = self._add_card_row(
            project_lib_card,
            "lbl_project_library_max_projects",
            self.dropdown_project_library_max_projects,
            self._proj_lib_limit_val_to_label[20],
            lambda v: self.dropdown_project_library_max_projects.setText(v),
            info_key="tt_project_library_max_projects",
            add_divider_above=False,
            section_key="sec_project_library",
            tab_key="tab_general",
            options_static=[lbl for _, lbl in self._proj_lib_limit_options],
            keywords_en="project library autosave recent history retention limit max projects",
        )
        self.lbl_project_library_max_projects = self._row_project_library_max_projects._label_widget

        project_lib_card.add_divider()
        proj_usage_row = SettingsRowWidget(project_lib_card)
        pu_lay = QHBoxLayout(proj_usage_row)
        pu_lay.setContentsMargins(config.S(16), config.S(11), config.S(14), config.S(11))
        pu_lay.setSpacing(config.S(12))

        self.lbl_project_library_usage = QLabel("", proj_usage_row)
        self.lbl_project_library_usage.setWordWrap(True)
        self.lbl_project_library_usage.setStyleSheet(
            f"color: #d4d4d4; font-size: {config.FS_PX(9.5)}px; background: transparent; border: none;"
        )
        proj_usage_row._title_lbl = self.lbl_project_library_usage
        pu_lay.addWidget(self.lbl_project_library_usage, 1)

        self.btn_clear_unpinned_projects = QPushButton(
            self.txt("btn_clear_unpinned_projects", "Clear unpinned"),
            proj_usage_row,
        )
        self.btn_clear_unpinned_projects.setObjectName("btn_ghost_sm")
        self.btn_clear_unpinned_projects.setFixedHeight(config.S(28))
        self.btn_clear_unpinned_projects.setCursor(Qt.PointingHandCursor)
        self.btn_clear_unpinned_projects.clicked.connect(self._on_clear_unpinned_projects)
        pu_lay.addWidget(self.btn_clear_unpinned_projects, 0, Qt.AlignVCenter)

        project_lib_card._lay.addWidget(proj_usage_row)
        self._register_search_entry(
            self.TAB_GENERAL,
            proj_usage_row,
            title_key="lbl_project_library_storage",
            desc_override=(
                self.txt("btn_clear_unpinned_projects", "Clear unpinned"),
                "Clear unpinned auto-saved projects and free disk space",
            ),
            section_key="sec_project_library",
            tab_key="tab_general",
            keywords_en="clear clean delete project library storage disk space unpinned",
        )
        self._refresh_project_library_usage()

        l_gen.addWidget(project_lib_card)

        # ── Application Folder & Direct Log File Opener [Advanced Only] ───
        w_paths_sec = QWidget(page_gen)
        scope_transparent(w_paths_sec, border_none=False)
        lp_sec = QVBoxLayout(w_paths_sec)
        lp_sec.setContentsMargins(0, 0, 0, 0)
        lp_sec.setSpacing(config.S(6))

        lp_sec.addWidget(SettingsSectionLabel(self.txt("sec_general_paths"), w_paths_sec))

        paths_card = SettingsCard(parent=w_paths_sec)
        paths_inner = QWidget(paths_card)
        scope_transparent(paths_inner)
        pi_lay = QVBoxLayout(paths_inner)
        pi_lay.setContentsMargins(config.S(14), config.S(12), config.S(14), config.S(12))
        pi_lay.setSpacing(config.S(8))

        raw_inst = getattr(getattr(self.engine, 'os_doc', None), 'install_dir', '')
        install_dir = os.fspath(raw_inst) if isinstance(raw_inst, (str, os.PathLike)) else ''
        raw_log = getattr(getattr(self.engine, 'os_doc', None), 'log_file', '')
        log_file_path = (
            os.fspath(raw_log)
            if isinstance(raw_log, (str, os.PathLike)) and raw_log
            else (os.path.join(install_dir, 'badwords_debug.log') if install_dir else '')
        )

        lbl_app_dir = QLabel(self.txt("lbl_app_folder"), paths_inner)
        lbl_app_dir.setStyleSheet(f"color: #d8d8d8; font-size: {config.FS_PX(9.5)}px; background: transparent;")
        pi_lay.addWidget(lbl_app_dir)

        val_app_dir = QLineEdit(str(install_dir), paths_inner)
        val_app_dir.setReadOnly(True)
        val_app_dir.setCursorPosition(0)
        val_app_dir.setToolTip(str(install_dir))
        val_app_dir.setFixedHeight(config.S(30))
        val_app_dir.setStyleSheet(
            f'color: #b4b4b4; font-family: "{config.get_mono_font_name()}", sans-serif; font-size: {config.FS_PX(9)}px; '
            f"background: {SETTINGS_INPUT_BG}; border: 1px solid {SETTINGS_INPUT_BORDER}; "
            f"border-radius: {config.S(4)}px; padding: 0 {config.S(10)}px;"
        )
        pi_lay.addWidget(val_app_dir)

        path_btns = QHBoxLayout()
        path_btns.setSpacing(config.S(8))

        btn_copy_app = QPushButton(self.txt("btn_copy_path"), paths_inner)
        btn_copy_app.setObjectName("btn_ghost_sm")
        btn_copy_app.setFixedHeight(config.S(28))
        btn_copy_app.setCursor(Qt.PointingHandCursor)

        def _copy_app_dir():
            if not _is_valid_qobj(btn_copy_app):
                return
            QGuiApplication.clipboard().setText(str(install_dir))
            orig = self.txt("btn_copy_path")
            btn_copy_app.setText(self.txt("btn_copied"))
            QTimer.singleShot(1400, lambda b=btn_copy_app, t=orig: b.setText(t) if _is_valid_qobj(b) else None)

        btn_copy_app.clicked.connect(_copy_app_dir)
        path_btns.addWidget(btn_copy_app)

        btn_open_app = QPushButton(self.txt("btn_open_logs_dir"), paths_inner)
        btn_open_app.setObjectName("btn_ghost_sm")
        btn_open_app.setFixedHeight(config.S(28))
        btn_open_app.setCursor(Qt.PointingHandCursor)
        btn_open_app.clicked.connect(lambda: self._open_local_path(install_dir))
        path_btns.addWidget(btn_open_app)

        path_btns.addStretch()

        btn_open_log = QPushButton(self.txt("btn_open_log_file"), paths_inner)
        btn_open_log.setObjectName("btn_secondary")
        btn_open_log.setFixedHeight(config.S(28))
        btn_open_log.setCursor(Qt.PointingHandCursor)
        btn_open_log.setToolTip(self.txt("tt_open_log_file", path=log_file_path))
        btn_open_log.clicked.connect(lambda: self._open_local_path(log_file_path))
        path_btns.addWidget(btn_open_log)

        pi_lay.addLayout(path_btns)
        paths_card._lay.addWidget(paths_inner)
        lp_sec.addWidget(paths_card)

        self._advanced_widgets.append(w_paths_sec)
        if self._is_basic_mode:
            w_paths_sec.setVisible(False)
        l_gen.addWidget(w_paths_sec)

        self._register_search_entry(
            self.TAB_GENERAL, paths_card,
            title_key="sec_general_paths",
            desc_override=(f"{self.txt('lbl_app_folder')} · {self.txt('btn_open_log_file')}", "Application folder & open diagnostic log file"),
            tab_key="tab_general", is_advanced=True,
            keywords_en="install folder path diagnostics log file open directory",
        )

        l_gen.addStretch(1)

        # ── Import / Export settings (bottom) ─────────────────────────────
        io_row = QHBoxLayout()
        io_row.setContentsMargins(0, config.S(4), 0, 0)
        io_row.setSpacing(config.S(8))

        btn_import_s = QPushButton(self.txt("btn_import_settings"))
        btn_import_s.setObjectName("btn_ghost_sm")
        btn_import_s.setFixedHeight(config.S(28))
        btn_import_s.setCursor(Qt.PointingHandCursor)
        btn_import_s.clicked.connect(self._on_import_settings)
        io_row.addWidget(btn_import_s)

        btn_export_s = QPushButton(self.txt("btn_export_settings"))
        btn_export_s.setObjectName("btn_ghost_sm")
        btn_export_s.setFixedHeight(config.S(28))
        btn_export_s.setCursor(Qt.PointingHandCursor)
        btn_export_s.clicked.connect(self._on_export_settings)
        io_row.addWidget(btn_export_s)
        io_row.addStretch()
        l_gen.addLayout(io_row)

        self._register_search_entry(
            self.TAB_GENERAL, btn_import_s,
            title_key="btn_import_settings", tab_key="tab_general",
            keywords_en="import settings json config backup",
        )
        self._register_search_entry(
            self.TAB_GENERAL, btn_export_s,
            title_key="btn_export_settings", tab_key="tab_general",
            keywords_en="export settings json config backup",
        )

        return page_gen

    def _apply_auto_update_dim_opacity(self, val: float):
        self._curr_upd_op = float(val)
        self._apply_rows_dim_opacity(
            [("_row_auto_update_on_start", None, "tgl_auto_update_on_start", "transparent")],
            val,
        )

    def _update_auto_update_availability(self, enabled: bool, animated: bool = False):
        if hasattr(self, "tgl_auto_update_on_start"):
            self.tgl_auto_update_on_start.set_blocked(not enabled)
        target_op = 1.0 if enabled else 0.35
        if animated and self.isVisible():
            self._upd_dim_anim.stop()
            self._upd_dim_anim.setStartValue(self._curr_upd_op)
            self._upd_dim_anim.setEndValue(target_op)
            self._upd_dim_anim.start()
        else:
            if hasattr(self, "_upd_dim_anim"):
                self._upd_dim_anim.stop()
            self._curr_upd_op = target_op
            self._apply_auto_update_dim_opacity(target_op)

    def _apply_file_proxy_options_opacity(self, val: float):
        self._curr_file_proxy_opts_op = float(val)
        self._apply_rows_dim_opacity(
            [
                ("_row_file_proxy_threshold", "lbl_file_proxy_threshold", "dropdown_file_proxy_threshold", "disable"),
                ("_row_file_proxy_res", "lbl_file_proxy_res", "dropdown_file_proxy_res", "disable"),
            ],
            val,
        )

    def _update_file_proxy_options_availability(self, enabled: bool, animated: bool = False):
        target_op = 1.0 if enabled else 0.35
        if animated and self.isVisible() and hasattr(self, '_file_proxy_opts_anim'):
            self._file_proxy_opts_anim.stop()
            self._file_proxy_opts_anim.setStartValue(self._curr_file_proxy_opts_op)
            self._file_proxy_opts_anim.setEndValue(target_op)
            self._file_proxy_opts_anim.start()
        else:
            if hasattr(self, '_file_proxy_opts_anim'):
                self._file_proxy_opts_anim.stop()
            self._curr_file_proxy_opts_op = target_op
            self._apply_file_proxy_options_opacity(target_op)

    def _get_project_library(self):
        main_win = self._get_main_window()
        lib = getattr(main_win, "project_library", None) if main_win is not None else None
        if lib is not None:
            return lib
        os_doc = getattr(getattr(self, "engine", None), "os_doc", None)
        saves_dir = getattr(os_doc, "saves_dir", None) if os_doc is not None else None
        if isinstance(saves_dir, (str, os.PathLike)) and saves_dir:
            try:
                from engine.project_library import ProjectLibrary
                return ProjectLibrary(os.path.join(os.fspath(saves_dir), "projects"))
            except Exception:
                return None
        return None

    def _get_active_project_ids(self) -> set[str]:
        main_win = self._get_main_window()
        if main_win is None:
            return set()
        asm_mgr = getattr(main_win, "autosave_manager", None)
        if asm_mgr is not None and hasattr(asm_mgr, "get_active_project_id"):
            try:
                pid = asm_mgr.get_active_project_id()
                if isinstance(pid, str) and pid.strip():
                    return {pid.strip()}
            except Exception:
                pass
        return set()

    def _refresh_project_library_usage(self):
        lbl = getattr(self, "lbl_project_library_usage", None)
        btn = getattr(self, "btn_clear_unpinned_projects", None)
        if not _is_valid_qobj(lbl) and not _is_valid_qobj(btn):
            return
        from engine.project_library import format_bytes
        lib = self._get_project_library()
        if lib is not None and hasattr(lib, "get_storage_stats"):
            try:
                stats = lib.get_storage_stats()
            except Exception:
                stats = {"total_projects": 0, "pinned_count": 0, "unpinned_count": 0, "total_bytes": 0}
        else:
            stats = {"total_projects": 0, "pinned_count": 0, "unpinned_count": 0, "total_bytes": 0}

        total_projects = int(stats.get("total_projects") or 0)
        pinned_count = int(stats.get("pinned_count") or 0)
        unpinned_count = int(stats.get("unpinned_count") or 0)
        total_bytes = int(stats.get("total_bytes") or 0)

        clearable_unpinned = unpinned_count
        active_ids = self._get_active_project_ids()
        if active_ids and lib is not None and clearable_unpinned > 0 and hasattr(lib, "get_project"):
            for pid in active_ids:
                try:
                    entry = lib.get_project(pid)
                except Exception:
                    entry = None
                if isinstance(entry, dict) and not bool(entry.get("pinned", False)):
                    clearable_unpinned = max(0, clearable_unpinned - 1)

        usage_txt = self.txt(
            "lbl_project_library_usage_fmt",
            "{count} projects ({size})",
        ).format(count=total_projects, size=format_bytes(total_bytes))
        if pinned_count > 0:
            pin_txt = self.txt(
                "lbl_project_library_pinned_fmt",
                ", {pinned} pinned",
            ).format(pinned=pinned_count)
            usage_txt = f"{usage_txt}{pin_txt}"

        if _is_valid_qobj(lbl):
            lbl.setText(usage_txt)
        if _is_valid_qobj(btn):
            btn.setEnabled(clearable_unpinned > 0)

    def _on_clear_unpinned_projects(self):
        lib = self._get_project_library()
        if lib is None:
            return
        confirm_dlg = _dialog_facade("CustomMsgBox", _DefaultCustomMsgBox)(
            self,
            self.txt("msg_clear_unpinned_title", "Clear Unpinned Projects"),
            self.txt(
                "msg_clear_unpinned_desc",
                "Delete all unpinned auto-saved projects from the library? Pinned projects and the currently open project will be kept.",
            ),
            self.txt("btn_yes", "Yes"),
            self.txt("btn_no", "No"),
        )
        if confirm_dlg.exec() == QDialog.Accepted:
            protected = self._get_active_project_ids()
            deleted_count, freed_bytes = lib.clear_unpinned_projects(protected_ids=protected)
            self._refresh_project_library_usage()
            from engine.project_library import format_bytes
            _dialog_facade("CustomMsgBox", _DefaultCustomMsgBox)(
                self,
                self.txt("msg_clear_unpinned_title", "Clear Unpinned Projects"),
                self.txt(
                    "msg_clear_unpinned_done",
                    "Removed {count} projects and freed {size}.",
                ).format(count=deleted_count, size=format_bytes(freed_bytes)),
                self.txt("btn_ok", "OK"),
            ).exec()
