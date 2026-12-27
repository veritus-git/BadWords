#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: support_about_tabs.py
ROLE: GUI Dialog Tab Mixin
DESCRIPTION:
Support diagnostics and About & Privacy tab builders, local usage stats, and geo dimming.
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


class SupportAboutTabsMixin:

    def _build_page_support(self, prefs):
        self._current_building_page_idx = self.TAB_SUPPORT
        page_support = QWidget()
        scope_transparent(page_support, border_none=False)
        l_support = QVBoxLayout(page_support)
        l_support.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        l_support.setSpacing(config.S(12))

        l_support.addWidget(SettingsPageHeader(self.txt("tab_support"), self.txt("hdr_support_sub"), parent=page_support))

        form_card = SettingsCard(parent=page_support)
        form_inner = QWidget(form_card)
        scope_transparent(form_inner)
        fl = QVBoxLayout(form_inner)
        fl.setContentsMargins(config.S(18), config.S(16), config.S(18), config.S(16))
        fl.setSpacing(config.S(12))

        def _field_lbl(text: str, required: bool = False) -> QLabel:
            lbl = QLabel(f"{text} <span style='color: #23a559;'>*</span>" if required else text, form_inner)
            lbl.setTextFormat(Qt.RichText)
            lbl.setStyleSheet(
                f"color: #d8d8d8; font-size: {config.FS_PX(9.5)}px; font-weight: 600; "
                f"background: transparent; border: none;"
            )
            return lbl

        # Row 1: Category + Email side by side
        top_grid = QHBoxLayout()
        top_grid.setSpacing(config.S(12))

        col_cat = QVBoxLayout()
        col_cat.setSpacing(config.S(5))
        col_cat.addWidget(_field_lbl(self.txt("lbl_support_category")))
        self._support_cat_items = [
            ("Bug", self.txt("cat_support_bug")),
            ("Feature", self.txt("cat_support_feature")),
            ("Question", self.txt("cat_support_question")),
        ]
        self.combo_support_category = CustomDropdown([lbl for _, lbl in self._support_cat_items], parent=form_inner)
        self.combo_support_category.setText(self._support_cat_items[0][1])
        self.combo_support_category.setFixedHeight(config.S(32))
        col_cat.addWidget(self.combo_support_category)
        top_grid.addLayout(col_cat, 1)

        col_email = QVBoxLayout()
        col_email.setSpacing(config.S(5))
        col_email.addWidget(_field_lbl(self.txt("lbl_support_email_field")))
        self.input_support_email = QLineEdit(form_inner)
        self.input_support_email.setPlaceholderText(self.txt("ph_support_email"))
        self.input_support_email.setFixedHeight(config.S(32))
        col_email.addWidget(self.input_support_email)
        top_grid.addLayout(col_email, 1)

        fl.addLayout(top_grid)

        # Subject
        col_title = QVBoxLayout()
        col_title.setSpacing(config.S(5))
        col_title.addWidget(_field_lbl(self.txt("lbl_support_title_field"), required=True))
        self.input_support_title = QLineEdit(form_inner)
        self.input_support_title.setPlaceholderText(self.txt("lbl_support_title"))
        self.input_support_title.setFixedHeight(config.S(32))
        col_title.addWidget(self.input_support_title)
        fl.addLayout(col_title)

        # Description
        col_body = QVBoxLayout()
        col_body.setSpacing(config.S(5))
        col_body.addWidget(_field_lbl(self.txt("lbl_support_body_field"), required=True))
        self.input_support_body = WrappingPlaceholderTextEdit(form_inner)
        self.input_support_body.setPlaceholderText(self.txt("lbl_support_body"))
        self.input_support_body.setMinimumHeight(config.S(96))
        col_body.addWidget(self.input_support_body)
        fl.addLayout(col_body)

        # Screenshots Drop/Paste + Thumbnail Gallery
        col_imgs = QVBoxLayout()
        col_imgs.setSpacing(config.S(6))
        col_imgs.addWidget(_field_lbl(self.txt("lbl_support_screenshots")))

        self.support_attachments = []
        self._support_dropzone = SupportDropZone(
            hint_text=self.txt("hint_support_drop_paste"),
            btn_text=self.txt("btn_add_screenshots"),
            parent=form_inner,
        )
        col_imgs.addWidget(self._support_dropzone)

        self.w_attachments_list = QWidget(form_inner)
        scope_transparent(self.w_attachments_list)
        self.l_attachments_list = FlowLayout(self.w_attachments_list, margin=0, hSpacing=config.S(8), vSpacing=config.S(8))
        col_imgs.addWidget(self.w_attachments_list)
        self.w_attachments_list.hide()

        fl.addLayout(col_imgs)

        # Validation border reset on typing
        _normal_title_ss = (
            f"background-color: {SETTINGS_INPUT_BG}; color: {config.INPUT_FG}; "
            f"border: 1px solid {SETTINGS_INPUT_BORDER}; border-radius: {config.S(4)}px; padding: {config.S(4)}px {config.S(8)}px;"
        )
        _err_ss = (
            f"background-color: {SETTINGS_INPUT_BG}; color: {config.INPUT_FG}; "
            f"border: 1px solid #ed4245; border-radius: {config.S(4)}px; padding: {config.S(4)}px {config.S(8)}px;"
        )

        self.lbl_support_status = QLabel("", form_inner)
        self.lbl_support_status.setWordWrap(True)
        self.lbl_support_status.setStyleSheet(f"color: #9a9a9a; font-size: {config.FS_PX(9)}px; background: transparent;")
        self.lbl_support_status.hide()

        def _clear_title_err(_=None):
            self.input_support_title.setStyleSheet("")
            if self.lbl_support_status.property("is_err"):
                self.lbl_support_status.hide()

        def _clear_body_err():
            self.input_support_body.setStyleSheet("")
            if self.lbl_support_status.property("is_err"):
                self.lbl_support_status.hide()

        self.input_support_title.textChanged.connect(_clear_title_err)
        self.input_support_body.textChanged.connect(_clear_body_err)

        def _render_attachments():
            while self.l_attachments_list.count():
                child = self.l_attachments_list.takeAt(0)
                if child and child.widget():
                    child.widget().deleteLater()

            if not self.support_attachments:
                self.w_attachments_list.hide()
                return

            self.w_attachments_list.show()
            for p in list(self.support_attachments):
                card_t = AttachmentThumbCard(
                    p,
                    preview_tooltip=self.txt("tt_support_preview_image"),
                    parent=self.w_attachments_list,
                )
                card_t.removeRequested.connect(lambda path_rem: _remove_attachment(path_rem))
                card_t.previewRequested.connect(lambda path_prev: _preview_attachment(path_prev))
                self.l_attachments_list.addWidget(card_t)
            self.w_attachments_list.updateGeometry()

        self._render_attachments_fn = _render_attachments

        def _remove_attachment(path_rem: str):
            if path_rem in self.support_attachments:
                self.support_attachments.remove(path_rem)
                _render_attachments()

        def _preview_attachment(path_prev: str):
            dlg_prev = ScreenshotPreviewDialog(path_prev, self.txt("lbl_support_preview_title"), parent=self)
            dlg_prev.exec()

        def _add_image_paths(paths: list[str]):
            added = False
            for f in paths:
                if len(self.support_attachments) >= _MAX_SUPPORT_SCREENSHOTS:
                    self.lbl_support_status.setProperty("is_err", True)
                    self.lbl_support_status.setText(self.txt("msg_support_max_images", max=_MAX_SUPPORT_SCREENSHOTS))
                    self.lbl_support_status.setStyleSheet(f"color: #f4a641; font-size: {config.FS_PX(9)}px; background: transparent;")
                    self.lbl_support_status.show()
                    break
                if f and f not in self.support_attachments:
                    self.support_attachments.append(f)
                    added = True
            if added:
                _render_attachments()

        def _browse_images():
            from PySide6.QtWidgets import QFileDialog
            files, _ = QFileDialog.getOpenFileNames(
                self, self.txt("btn_add_screenshots"), "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
            )
            if files:
                _add_image_paths(files)

        self._support_dropzone.browseClicked.connect(_browse_images)
        self._support_dropzone.filesDropped.connect(_add_image_paths)

        # Ctrl+V clipboard screenshot paste handler on Support page
        class _PasteFilter(QObject):
            def eventFilter(self_f, obj, ev):
                if ev.type() == QEvent.KeyPress and (ev.modifiers() & Qt.ControlModifier) and ev.key() == Qt.Key_V:
                    cb = QGuiApplication.clipboard()
                    if cb and cb.mimeData() and cb.mimeData().hasImage():
                        img = cb.image()
                        saved = save_clipboard_image_temp(img)
                        if saved:
                            self._temp_clipboard_images.append(saved)
                            _add_image_paths([saved])
                            return True
                return False

        self._support_paste_filter = _PasteFilter(page_support)
        page_support.installEventFilter(self._support_paste_filter)
        self.input_support_body.installEventFilter(self._support_paste_filter)
        self.input_support_title.installEventFilter(self._support_paste_filter)

        # Mandatory sanitized logs notice banner (replaces old optional checkbox)
        notice_box = QFrame(form_inner)
        notice_box.setObjectName("SupportNoticeBox")
        notice_box.setStyleSheet(
            f"QFrame#SupportNoticeBox {{ background-color: #18231d; border: 1px solid #274032; border-radius: {config.S(6)}px; }}"
        )
        nl = QHBoxLayout(notice_box)
        nl.setContentsMargins(config.S(12), config.S(10), config.S(12), config.S(10))
        nl.setSpacing(config.S(10))

        lbl_shield = QLabel(notice_box)
        lbl_shield.setFixedSize(config.S(18), config.S(18))
        lbl_shield.setPixmap(get_svg_icon(SVG_SHIELD, size=18).pixmap(config.S(18), config.S(18)))
        lbl_shield.setStyleSheet("background: transparent; border: none;")
        nl.addWidget(lbl_shield, 0, Qt.AlignTop)

        lbl_logs_note = QLabel(self.txt("msg_support_logs_mandatory"), notice_box)
        lbl_logs_note.setWordWrap(True)
        lbl_logs_note.setStyleSheet(
            f"color: #b7d7c2; font-size: {config.FS_PX(8.8)}px; background: transparent; border: none;"
        )
        nl.addWidget(lbl_logs_note, 1)
        fl.addWidget(notice_box)

        fl.addWidget(self.lbl_support_status)

        # Submit row inside form card
        w_send = QWidget(form_inner)
        scope_transparent(w_send)
        l_send = QHBoxLayout(w_send)
        l_send.setContentsMargins(0, config.S(4), 0, 0)
        l_send.addStretch()

        btn_send = QPushButton(self.txt("btn_send_report"), w_send)
        self.btn_send_report = btn_send
        btn_send.setObjectName("btn_apply")
        btn_send.setFixedHeight(config.S(34))
        btn_send.setMinimumWidth(config.S(140))
        btn_send.setCursor(Qt.PointingHandCursor)

        def _send_report():
            raw_title = self.input_support_title.text().strip()
            body = self.input_support_body.toPlainText().strip()
            email = self.input_support_email.text().strip()

            missing = False
            if not raw_title:
                self.input_support_title.setStyleSheet(_err_ss)
                missing = True
            if not body:
                self.input_support_body.setStyleSheet(_err_ss)
                missing = True
            if missing:
                self.lbl_support_status.setProperty("is_err", True)
                self.lbl_support_status.setText(self.txt("msg_support_validation_required"))
                self.lbl_support_status.setStyleSheet(f"color: #ff6b6b; font-size: {config.FS_PX(9)}px; background: transparent;")
                self.lbl_support_status.show()
                return

            sel_cat_label = self.combo_support_category.currentText()
            cat_tag = next((tag for tag, lbl in self._support_cat_items if lbl == sel_cat_label), "Bug")
            tagged_title = f"[{cat_tag}] {raw_title}"

            btn_send.setEnabled(False)
            btn_send.setText(self.txt("msg_support_sending"))
            self.lbl_support_status.setProperty("is_err", False)
            self.lbl_support_status.setText(self.txt("msg_support_sending"))
            self.lbl_support_status.setStyleSheet(f"color: #aaaaaa; font-size: {config.FS_PX(9)}px; background: transparent;")
            self.lbl_support_status.show()

            attachments = list(self.support_attachments)

            class SendSignals(QObject):
                finished = Signal(bool, str)

            signals = SendSignals(self)

            def _worker():
                import zipfile, tempfile, platform
                from osdoc import log_info, log_error
                from startup.crash_report import post_support_report, sanitize_crash_text, _MAX_LOG_BYTES

                tmp_logs = ""
                src_dir = getattr(self.engine.os_doc, 'install_dir', None)
                try:
                    fd, tmp_logs = tempfile.mkstemp(suffix='.zip', prefix='bw_logs_')
                    os.close(fd)
                    with zipfile.ZipFile(tmp_logs, 'w', zipfile.ZIP_DEFLATED) as zf:
                        # Sanitized system metadata
                        try:
                            os_sum = f"{platform.system()} {platform.release()} ({platform.machine()})".strip()
                            res_info = {}
                            if hasattr(self.engine, 'os_doc') and hasattr(self.engine.os_doc, 'get_resolve_installation_info'):
                                res_info = self.engine.os_doc.get_resolve_installation_info() or {}
                            sys_lines = [
                                f"Category: {cat_tag}",
                                f"AppVersion: {getattr(config, 'VERSION', 'Unknown')}",
                                f"OS: {os_sum}",
                                f"Python: {sys.version.split()[0]}",
                                f"UI Scale: {getattr(config, 'UI_SCALE_PERCENT', 100)}% ({getattr(config, 'UI_SCALE_MODE', 'auto')})",
                                f"Resolve: {res_info.get('edition', 'Unknown')} {res_info.get('version', '')}".strip(),
                            ]
                            zf.writestr("system_info.txt", sanitize_crash_text("\n".join(sys_lines), src_dir=src_dir).encode("utf-8"))
                        except Exception:
                            pass

                        # Mandatory sanitized diagnostic log (tail 256 KB, matching crash_report)
                        l_file = getattr(self.engine.os_doc, 'log_file', '')
                        if l_file and os.path.isfile(l_file):
                            try:
                                sz = os.path.getsize(l_file)
                                with open(l_file, "rb") as lf:
                                    if sz > _MAX_LOG_BYTES:
                                        lf.seek(sz - _MAX_LOG_BYTES)
                                    raw_log = lf.read().decode("utf-8", errors="replace")
                                clean_log = sanitize_crash_text(raw_log, src_dir=src_dir)
                                zf.writestr(os.path.basename(l_file), clean_log.encode("utf-8", errors="replace"))
                            except Exception:
                                pass

                        # Mandatory sanitized configuration files
                        inst_dir = getattr(self.engine.os_doc, 'install_dir', '')
                        u_file = getattr(self.engine.os_doc, 'user_file', os.path.join(inst_dir, 'user.json'))
                        s_file = getattr(self.engine.os_doc, 'settings_file', os.path.join(inst_dir, 'settings.json'))
                        p_file = getattr(self.engine.os_doc, 'legacy_pref_file', os.path.join(inst_dir, 'pref.json'))
                        for cfile, p in [('user.json', u_file), ('settings.json', s_file), ('pref.json', p_file)]:
                            if p and os.path.isfile(p):
                                try:
                                    with open(p, "r", encoding="utf-8", errors="replace") as cf:
                                        clean_cfg = sanitize_crash_text(cf.read(), src_dir=src_dir)
                                    zf.writestr(cfile, clean_cfg.encode("utf-8", errors="replace"))
                                except Exception:
                                    pass

                        # Resized JPEG screenshots
                        from PySide6.QtGui import QImage
                        for i, p in enumerate(attachments):
                            if os.path.exists(p):
                                img = QImage(p)
                                if not img.isNull():
                                    if img.width() > 1920 or img.height() > 1080:
                                        img = img.scaled(1920, 1080, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                                    fd_img, tmp_img = tempfile.mkstemp(suffix='.jpg')
                                    os.close(fd_img)
                                    img.save(tmp_img, "JPG", 75)
                                    zf.write(tmp_img, f"screenshot_{i+1}.jpg")
                                    try:
                                        os.remove(tmp_img)
                                    except Exception:
                                        pass
                                else:
                                    zf.write(p, f"screenshot_{i+1}{os.path.splitext(p)[1]}")

                    webhook_url = getattr(config, 'SUPPORT_WEBHOOK_URL', '')
                    if not webhook_url:
                        import time
                        time.sleep(0.3)
                        log_info("Webhook URL not defined in config.py, skipping actual HTTP POST.")
                        return True, ""

                    zip_bytes = None
                    if os.path.exists(tmp_logs):
                        with open(tmp_logs, "rb") as f_zip:
                            zip_bytes = f_zip.read()

                    clean_body = body
                    success, detail = post_support_report(
                        webhook_url,
                        version=getattr(config, 'VERSION', 'Unknown'),
                        title=tagged_title,
                        body=clean_body,
                        email=email,
                        zip_bytes=zip_bytes,
                        timeout=30,
                    )
                    if not success:
                        log_error(f"Support report send failed: {detail}")
                    return success, detail
                except Exception as e:
                    log_error(f"Support report exception: {e}")
                    return False, str(e)
                finally:
                    if tmp_logs and os.path.exists(tmp_logs):
                        try:
                            os.remove(tmp_logs)
                        except Exception:
                            pass

            def _thread_target():
                success, msg = _worker()
                # INVARIANT (#032): Support dialog may be closed while upload thread runs.
                safe_emit(signals, signals.finished, success, msg)

            def _on_finished(success, msg):
                if not _is_valid_qobj(self):
                    return
                if _is_valid_qobj(btn_send):
                    btn_send.setEnabled(True)
                    btn_send.setText(self.txt("btn_send_report"))
                lbl_status = getattr(self, "lbl_support_status", None)
                if not _is_valid_qobj(lbl_status):
                    return
                if success:
                    lbl_status.setProperty("is_err", False)
                    lbl_status.setText(self.txt("msg_support_sent_ok"))
                    lbl_status.setStyleSheet(f"color: #39d377; font-size: {config.FS_PX(9.2)}px; font-weight: bold; background: transparent;")
                    lbl_status.show()

                    if _is_valid_qobj(getattr(self, "input_support_title", None)):
                        self.input_support_title.clear()
                    if _is_valid_qobj(getattr(self, "input_support_body", None)):
                        self.input_support_body.clear()
                    if _is_valid_qobj(getattr(self, "input_support_email", None)):
                        self.input_support_email.clear()
                    self.support_attachments.clear()
                    _render_attachments()
                    QTimer.singleShot(
                        4500,
                        lambda lbl=lbl_status: lbl.hide() if (_is_valid_qobj(lbl) and not lbl.property("is_err")) else None,
                    )
                else:
                    lbl_status.setProperty("is_err", True)
                    lbl_status.setText(self.txt("msg_support_send_error", error=msg[:120]))
                    lbl_status.setStyleSheet(f"color: #ff6b6b; font-size: {config.FS_PX(9)}px; background: transparent;")
                    lbl_status.show()
                    _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
                        self,
                        self.txt("tab_support"),
                        self.txt("msg_support_send_error", error=msg[:120]),
                        self.txt("btn_ok")
                    ).exec()

            signals.finished.connect(_on_finished)
            import threading
            threading.Thread(target=_thread_target, daemon=True).start()

        btn_send.clicked.connect(_send_report)
        l_send.addWidget(btn_send)
        fl.addWidget(w_send)

        form_card._lay.addWidget(form_inner)
        l_support.addWidget(form_card)

        self._register_search_entry(
            self.TAB_SUPPORT, form_card,
            title_key="tab_support", desc_key="hdr_support_sub",
            tab_key="tab_support",
            options_keys=["cat_support_bug", "cat_support_feature", "cat_support_question"],
            keywords_en="support feedback bug report crash contact logs email screenshot",
        )

        l_support.addStretch(1)
        return page_support

    def _build_page_about(self, prefs):
        self._current_building_page_idx = self.TAB_ABOUT
        page_about = QWidget()
        scope_transparent(page_about, border_none=False)
        layout = QVBoxLayout(page_about)
        layout.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        layout.setSpacing(config.S(12))

        layout.addWidget(SettingsPageHeader(self.txt("tab_about"), self.txt("hdr_about_sub"), parent=page_about))

        # Card 1: Clean App Identity & Short About + Links (no cluttered badge or nested CTA)
        hero_card = SettingsCard(parent=page_about)

        hero_top = QWidget(hero_card)
        scope_transparent(hero_top)
        ht_lay = QHBoxLayout(hero_top)
        ht_lay.setContentsMargins(config.S(18), config.S(16), config.S(18), config.S(14))
        ht_lay.setSpacing(config.S(14))

        lbl_logo = QLabel(hero_top)
        lbl_logo.setFixedSize(config.S(42), config.S(42))
        app_ico = _app_icon(prefs.get("app_icon"))
        if not app_ico.isNull():
            lbl_logo.setPixmap(app_ico.pixmap(config.S(42), config.S(42)))
        lbl_logo.setStyleSheet("background: transparent; border: none;")
        ht_lay.addWidget(lbl_logo, 0, Qt.AlignVCenter)

        hero_txt = QVBoxLayout()
        hero_txt.setSpacing(config.S(3))

        lbl_app = QLabel(f"BadWords v{config.VERSION}", hero_top)
        lbl_app.setStyleSheet(f"font-size: {config.FS_PX(13.5)}px; font-weight: bold; color: #ffffff; background: transparent;")
        hero_txt.addWidget(lbl_app)

        lbl_tagline = QLabel(self.txt("about_tagline"), hero_top)
        lbl_tagline.setWordWrap(True)
        lbl_tagline.setStyleSheet(f"font-size: {config.FS_PX(9.5)}px; color: #b5b5b5; background: transparent;")
        hero_txt.addWidget(lbl_tagline)

        ht_lay.addLayout(hero_txt, 1)
        hero_card._lay.addWidget(hero_top)
        hero_card.add_divider()

        # Short developer note + quick links
        story_box = QWidget(hero_card)
        scope_transparent(story_box)
        sb_lay = QVBoxLayout(story_box)
        sb_lay.setContentsMargins(config.S(18), config.S(14), config.S(18), config.S(16))
        sb_lay.setSpacing(config.S(12))

        lbl_st_title = QLabel(self.txt("about_story_title"), story_box)
        lbl_st_title.setStyleSheet(f"font-size: {config.FS_PX(10.5)}px; font-weight: bold; color: #ffffff; background: transparent;")
        sb_lay.addWidget(lbl_st_title)

        lbl_st_body = QLabel(self.txt("about_story_body"), story_box)
        lbl_st_body.setWordWrap(True)
        lbl_st_body.setStyleSheet(f"font-size: {config.FS_PX(9.8)}px; color: #bbbbbb; line-height: 1.35; background: transparent;")
        sb_lay.addWidget(lbl_st_body)

        links_row = QHBoxLayout()
        links_row.setSpacing(config.S(8))

        btn_gh = QPushButton(self.txt("btn_about_github"), story_box)
        btn_gh.setObjectName("btn_ghost_sm")
        btn_gh.setFixedHeight(config.S(28))
        btn_gh.setCursor(Qt.PointingHandCursor)
        btn_gh.clicked.connect(lambda: self._open_external_url("https://github.com/veritus-git/BadWords"))
        links_row.addWidget(btn_gh)

        btn_rep = QPushButton(self.txt("btn_about_report"), story_box)
        btn_rep.setObjectName("btn_ghost_sm")
        btn_rep.setFixedHeight(config.S(28))
        btn_rep.setCursor(Qt.PointingHandCursor)
        btn_rep.clicked.connect(lambda: self.open_section("support"))
        links_row.addWidget(btn_rep)

        btn_em = QPushButton(self.txt("btn_about_email"), story_box)
        btn_em.setObjectName("btn_ghost_sm")
        btn_em.setFixedHeight(config.S(28))
        btn_em.setCursor(Qt.PointingHandCursor)
        btn_em.clicked.connect(lambda: self._open_external_url("mailto:badwords.git@gmail.com"))
        links_row.addWidget(btn_em)

        btn_lic = QPushButton(self.txt("btn_about_license"), story_box)
        btn_lic.setObjectName("btn_ghost_sm")
        btn_lic.setFixedHeight(config.S(28))
        btn_lic.setCursor(Qt.PointingHandCursor)
        btn_lic.clicked.connect(lambda: self._open_external_url("https://github.com/veritus-git/BadWords/blob/main/LICENSE"))
        links_row.addWidget(btn_lic)

        links_row.addStretch()
        sb_lay.addLayout(links_row)
        hero_card._lay.addWidget(story_box)
        layout.addWidget(hero_card)

        # Card 2: Dedicated Separate Support / Buy Me a Coffee Card
        coffee_cta = QFrame(page_about)
        coffee_cta.setObjectName("AboutCoffeeCta")
        coffee_cta.setStyleSheet(
            f"QFrame#AboutCoffeeCta {{ background-color: #192920; border: 1px solid #29523b; border-radius: {config.S(8)}px; }}"
        )
        cc_lay = QHBoxLayout(coffee_cta)
        cc_lay.setContentsMargins(config.S(18), config.S(14), config.S(18), config.S(14))
        cc_lay.setSpacing(config.S(14))

        cc_txt = QVBoxLayout()
        cc_txt.setSpacing(config.S(3))
        lbl_cf_t = QLabel(self.txt("about_coffee_title"), coffee_cta)
        lbl_cf_t.setStyleSheet(f"color: #ffffff; font-size: {config.FS_PX(10.5)}px; font-weight: bold; background: transparent; border: none;")
        lbl_cf_d = QLabel(self.txt("about_coffee_desc"), coffee_cta)
        lbl_cf_d.setWordWrap(True)
        lbl_cf_d.setStyleSheet(f"color: #a9d6bc; font-size: {config.FS_PX(9.5)}px; background: transparent; border: none;")
        cc_txt.addWidget(lbl_cf_t)
        cc_txt.addWidget(lbl_cf_d)
        cc_lay.addLayout(cc_txt, 1)

        btn_coffee = QPushButton(self.txt("link_coffee_label"), coffee_cta)
        btn_coffee.setObjectName("btn_apply")
        btn_coffee.setIcon(get_svg_icon(SVG_COFFEE, size=15))
        btn_coffee.setIconSize(QSize(config.S(15), config.S(15)))
        btn_coffee.setFixedHeight(config.S(34))
        btn_coffee.setCursor(Qt.PointingHandCursor)
        btn_coffee.clicked.connect(lambda: self._open_external_url("https://buymeacoffee.com/badwords"))
        cc_lay.addWidget(btn_coffee, 0, Qt.AlignVCenter)
        layout.addWidget(coffee_cta)

        self._register_search_entry(
            self.TAB_ABOUT, coffee_cta,
            title_key="link_coffee_label", desc_key="about_coffee_desc",
            tab_key="tab_about", keywords_en="donate coffee support developer author github license",
        )

        # Card 2: Local Usage Stats (purely local, read-only, zero limits)
        layout.addSpacing(config.S(4))
        layout.addWidget(SettingsSectionLabel(self.txt("header_local_usage_stats"), page_about))
        card_stats = SettingsCard(parent=page_about)
        card_stats.setObjectName("LocalUsageStatsCard")
        card_stats.setStyleSheet(
            f"QFrame#LocalUsageStatsCard {{ background-color: {SETTINGS_CARD_BG}; "
            f"border: 1px solid {SETTINGS_CARD_BORDER}; border-radius: {config.S(8)}px; }}"
        )

        metrics_wrap = QWidget(card_stats)
        metrics_wrap.setObjectName("LocalUsageStatsMetrics")
        scope_transparent(metrics_wrap)
        m_lay = QHBoxLayout(metrics_wrap)
        m_lay.setContentsMargins(config.S(12), config.S(16), config.S(12), config.S(14))
        m_lay.setSpacing(0)

        def _make_stat_col(label_key: str, with_info_icon: bool = False):
            col_w = QWidget(metrics_wrap)
            col_w.setObjectName(f"stat_col_{label_key}")
            col_w.setMinimumWidth(0)
            scope_transparent(col_w)
            col_lay = QVBoxLayout(col_w)
            col_lay.setContentsMargins(config.S(8), 0, config.S(8), 0)
            col_lay.setSpacing(config.S(4))
            col_lay.setAlignment(Qt.AlignCenter)

            val_lbl = QLabel("0", col_w)
            val_lbl.setAlignment(Qt.AlignCenter)
            val_lbl.setMinimumWidth(0)
            val_lbl.setStyleSheet(
                f"color: #ffffff; font-size: {config.FS_PX(13.5)}px; font-weight: bold; "
                f"background: transparent; border: none;"
            )
            col_lay.addWidget(val_lbl)

            if with_info_icon:
                lbl_row = QWidget(col_w)
                lbl_row.setObjectName("stat_lbl_row_tokens")
                scope_transparent(lbl_row)
                lr_lay = QHBoxLayout(lbl_row)
                lr_lay.setContentsMargins(0, 0, 0, 0)
                lr_lay.setSpacing(config.S(4))
                lr_lay.setAlignment(Qt.AlignCenter)
                key_lbl = QLabel(self.txt(label_key), lbl_row)
                key_lbl.setAlignment(Qt.AlignCenter)
                key_lbl.setWordWrap(True)
                key_lbl.setMinimumWidth(0)
                key_lbl.setStyleSheet(
                    f"color: #8d8d8d; font-size: {config.FS_PX(9.0)}px; "
                    f"background: transparent; border: none;"
                )
                lr_lay.addWidget(key_lbl, 0, Qt.AlignVCenter)
                info_dot = QLabel(lbl_row)
                info_sz = config.S(12)
                info_dot.setFixedSize(info_sz, info_sz)
                info_dot.setPixmap(get_vector_pixmap("info", size=info_sz, color="#787878"))
                info_dot.setStyleSheet("background: transparent; border: none;")
                lr_lay.addWidget(info_dot, 0, Qt.AlignVCenter)
                col_lay.addWidget(lbl_row)
            else:
                key_lbl = QLabel(self.txt(label_key), col_w)
                key_lbl.setAlignment(Qt.AlignCenter)
                key_lbl.setWordWrap(True)
                key_lbl.setMinimumWidth(0)
                key_lbl.setStyleSheet(
                    f"color: #8d8d8d; font-size: {config.FS_PX(9.0)}px; "
                    f"background: transparent; border: none;"
                )
                col_lay.addWidget(key_lbl)
            return col_w, val_lbl

        def _make_v_divider():
            div = QFrame(metrics_wrap)
            div.setFrameShape(QFrame.VLine)
            div.setFixedWidth(1)
            div.setStyleSheet("background-color: #282828; border: none; margin: 4px 0px;")
            return div

        col_audio, self.lbl_stats_audio_val = _make_stat_col("stats_label_audio")
        col_sessions, self.lbl_stats_sessions_val = _make_stat_col("stats_label_sessions")
        col_words, self.lbl_stats_words_val = _make_stat_col("stats_label_words")
        col_tokens, self.lbl_stats_tokens_val = _make_stat_col("stats_label_est_tokens", with_info_icon=True)

        self._tokens_tt_filter = _IdeHoverTooltipFilter(
            self,
            lambda: self.txt("tt_stats_est_tokens"),
            anchor_widget=col_tokens,
        )
        col_tokens.installEventFilter(self._tokens_tt_filter)
        col_tokens.setCursor(Qt.WhatsThisCursor)

        m_lay.addWidget(col_audio, 1)
        m_lay.addWidget(_make_v_divider())
        m_lay.addWidget(col_sessions, 1)
        m_lay.addWidget(_make_v_divider())
        m_lay.addWidget(col_words, 1)
        m_lay.addWidget(_make_v_divider())
        m_lay.addWidget(col_tokens, 1)
        card_stats._lay.addWidget(metrics_wrap)

        card_stats.add_divider()

        footer_stats = QWidget(card_stats)
        footer_stats.setObjectName("LocalUsageStatsFooter")
        scope_transparent(footer_stats)
        fs_lay = QHBoxLayout(footer_stats)
        fs_lay.setContentsMargins(config.S(18), config.S(11), config.S(18), config.S(11))
        fs_lay.setSpacing(config.S(10))

        lbl_stats_ico = QLabel(footer_stats)
        stats_ico_sz = config.S(15)
        lbl_stats_ico.setFixedSize(stats_ico_sz, stats_ico_sz)
        lbl_stats_ico.setPixmap(get_svg_icon(SVG_LOCAL_STATS, size=15).pixmap(stats_ico_sz, stats_ico_sz))
        lbl_stats_ico.setStyleSheet("background: transparent; border: none;")
        fs_lay.addWidget(lbl_stats_ico, 0, Qt.AlignVCenter)

        lbl_stats_note = QLabel(self.txt("stats_local_note"), footer_stats)
        lbl_stats_note.setWordWrap(True)
        lbl_stats_note.setMinimumWidth(0)
        lbl_stats_note.setStyleSheet(
            f"color: #8f8f8f; font-size: {config.FS_PX(8.8)}px; background: transparent; border: none;"
        )
        fs_lay.addWidget(lbl_stats_note, 1, Qt.AlignVCenter)

        self.btn_reset_usage_stats = QPushButton(self.txt("btn_stats_reset"), footer_stats)
        self.btn_reset_usage_stats.setObjectName("btn_ghost_sm")
        self.btn_reset_usage_stats.setFixedHeight(config.S(26))
        self.btn_reset_usage_stats.setCursor(Qt.PointingHandCursor)
        self.btn_reset_usage_stats.clicked.connect(self._on_reset_usage_stats_clicked)
        fs_lay.addWidget(self.btn_reset_usage_stats, 0, Qt.AlignVCenter)

        card_stats._lay.addWidget(footer_stats)
        layout.addWidget(card_stats)
        self._card_local_usage_stats = card_stats

        self._register_search_entry(
            self.TAB_ABOUT, card_stats,
            title_key="header_local_usage_stats", desc_key="stats_local_note",
            tab_key="tab_about",
            keywords_en="usage stats statistics counter hours minutes sessions words tokens audio local all-time history",
        )
        self._refresh_usage_stats_ui()

        # Card 3: Privacy & Telemetry (with live animated dimming on geo when telemetry is OFF)
        layout.addSpacing(config.S(4))
        layout.addWidget(SettingsSectionLabel(self.txt("header_privacy_telemetry"), page_about))
        card_priv = SettingsCard(parent=page_about)

        raw_user_data = getattr(self.engine.os_doc, 'user_data', {})
        user_data = raw_user_data if isinstance(raw_user_data, dict) else {}

        self.chk_telemetry_opt_in = ToggleSwitch()
        telem_on = bool(user_data.get('telemetry_opt_in', False))
        self.chk_telemetry_opt_in.setChecked(telem_on, animated=False)
        self._add_card_row(
            card_priv, "chk_telemetry_opt_in", self.chk_telemetry_opt_in, False,
            lambda v: self.chk_telemetry_opt_in.setChecked(v, animated=True),
            info_key="tt_telemetry_opt_in", add_divider_above=False,
            section_key="header_privacy_telemetry", tab_key="tab_about",
            keywords_en="telemetry anonymous analytics privacy ping",
        )

        self.chk_telemetry_geo = ToggleSwitch()
        geo_val = user_data.get('telemetry_geo')
        self.chk_telemetry_geo.setChecked(True if geo_val is None else bool(geo_val), animated=False)
        self._row_telemetry_geo = self._add_card_row(
            card_priv, "chk_telemetry_geo", self.chk_telemetry_geo, True,
            lambda v: self.chk_telemetry_geo.setChecked(v, animated=True),
            info_key="tt_telemetry_geo",
            section_key="header_privacy_telemetry", tab_key="tab_about",
            keywords_en="geolocation location country city telemetry",
        )

        # Live smooth dimming animation for telemetry geo row when telemetry is OFF
        self._geo_dim_anim = QVariantAnimation(self)
        self._geo_dim_anim.setDuration(220)
        self._geo_dim_anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._geo_dim_anim.valueChanged.connect(self._apply_geo_dim_opacity)
        self._curr_geo_op = 1.0

        def _on_telem_opt_changed(checked: bool):
            self._update_geo_availability(bool(checked), animated=True)

        self.chk_telemetry_opt_in.toggled.connect(_on_telem_opt_changed)
        self._update_geo_availability(telem_on, animated=False)

        raw_crash = user_data.get('auto_crash_report', prefs.get('auto_crash_report'))
        crash_checked = True if raw_crash is None else bool(raw_crash)
        self.chk_auto_crash_report = ToggleSwitch()
        self.chk_auto_crash_report.setChecked(crash_checked, animated=False)
        self._add_card_row(
            card_priv, "chk_auto_crash_report", self.chk_auto_crash_report, True,
            lambda v: self.chk_auto_crash_report.setChecked(v, animated=True),
            info_key="tt_auto_crash_report",
            section_key="header_privacy_telemetry", tab_key="tab_about",
            keywords_en="automatic crash error reports privacy logs",
        )

        layout.addWidget(card_priv)
        layout.addStretch(1)
        return page_about

    def _refresh_usage_stats_ui(self):
        """Refreshes the read-only local usage stats card from os_doc.user_data."""
        lbl_audio = getattr(self, "lbl_stats_audio_val", None)
        if lbl_audio is None or not _is_valid_qobj(lbl_audio):
            return
        try:
            from engine.usage_stats import (
                format_audio_duration,
                format_count,
                get_usage_stats,
            )
            os_doc = getattr(getattr(self, "engine", None), "os_doc", None)
            stats = get_usage_stats(os_doc)
        except Exception:
            return

        lbl_audio.setText(format_audio_duration(stats["audio_seconds"]))
        lbl_sess = getattr(self, "lbl_stats_sessions_val", None)
        if lbl_sess is not None and _is_valid_qobj(lbl_sess):
            lbl_sess.setText(format_count(stats["sessions"]))
        lbl_words = getattr(self, "lbl_stats_words_val", None)
        if lbl_words is not None and _is_valid_qobj(lbl_words):
            lbl_words.setText(format_count(stats["words"]))
        lbl_tok = getattr(self, "lbl_stats_tokens_val", None)
        if lbl_tok is not None and _is_valid_qobj(lbl_tok):
            tok = stats["est_tokens"]
            lbl_tok.setText(f"~{format_count(tok)}" if tok > 0 else "0")
        has_data = bool(
            stats["sessions"] > 0
            or stats["audio_seconds"] > 0
            or stats["words"] > 0
            or stats["est_tokens"] > 0
        )
        btn_reset = getattr(self, "btn_reset_usage_stats", None)
        if btn_reset is not None and _is_valid_qobj(btn_reset):
            btn_reset.setEnabled(has_data)

    def _on_reset_usage_stats_clicked(self):
        """Confirms and resets local all-time usage stats without dirtying Settings state."""
        msg_box = _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
            self,
            self.txt("msg_stats_reset_title"),
            self.txt("msg_stats_reset_desc"),
            self.txt("btn_yes"),
            self.txt("btn_no"),
        )
        if msg_box.exec() == QDialog.Accepted:
            from engine.usage_stats import reset_usage_stats
            os_doc = getattr(getattr(self, "engine", None), "os_doc", None)
            reset_usage_stats(os_doc)
            self._refresh_usage_stats_ui()
            mw = self._get_main_window()
            if mw is not None and hasattr(mw, "_refresh_welcome_usage_badge"):
                try:
                    mw._refresh_welcome_usage_badge()
                except Exception:
                    pass

    def _apply_geo_dim_opacity(self, val: float):
        self._curr_geo_op = float(val)
        self._apply_rows_dim_opacity(
            [("_row_telemetry_geo", None, "chk_telemetry_geo", "transparent")],
            val,
        )

    def _update_geo_availability(self, enabled: bool, animated: bool = False):
        if hasattr(self, "chk_telemetry_geo"):
            self.chk_telemetry_geo.set_blocked(not enabled)
        target_op = 1.0 if enabled else 0.35
        if animated and self.isVisible():
            self._geo_dim_anim.stop()
            self._geo_dim_anim.setStartValue(self._curr_geo_op)
            self._geo_dim_anim.setEndValue(target_op)
            self._geo_dim_anim.start()
        else:
            if hasattr(self, "_geo_dim_anim"):
                self._geo_dim_anim.stop()
            self._curr_geo_op = target_op
            self._apply_geo_dim_opacity(target_op)
