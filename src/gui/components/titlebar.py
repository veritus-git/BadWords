#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: titlebar.py
ROLE: GUI Component
DESCRIPTION:
Custom window titlebar with window control buttons, menu dropdowns,
centered source label with overlap protection, and cross-OS window actions.
"""

from PySide6.QtWidgets import (
    QWidget, QPushButton, QLabel, QHBoxLayout, QVBoxLayout, QFrame, QListWidget
)
from PySide6.QtCore import Qt, QSize, QVariantAnimation, QEasingCurve, Signal, QPoint
from PySide6.QtGui import QIcon, QPixmap, QColor, QPainter, QGuiApplication
import config
from ..widgets.buttons import TitleDropdown
from ..utils import _app_icon, _titlebar_icon


class AnimatedTitleButton(QPushButton):
    """
    Title-bar control button with a 150ms QVariantAnimation colour transition on hover.
    # INVARIANT: Never change the close button hover color to red; keep neutral
    # COLOR_TITLEBAR_HOVER across minimize, maximize, and close buttons.
    """

    def __init__(self, icon_path: str, tooltip_key: str, lang: str, parent=None):
        super().__init__(parent)
        self.setObjectName("TitleBarBtn")
        self._bg = config.COLOR_TITLEBAR_BG
        self._hover = config.COLOR_TITLEBAR_HOVER
        self._press = "#3a3a3d"
        self._cur = self._bg
        self._native_hovered = False
        self._native_pressed = False

        s_sz = config.S(32)
        self.setFixedSize(s_sz, s_sz)
        from ..utils import _txt
        self.setToolTip(_txt(lang, tooltip_key))
        self.setCursor(Qt.ArrowCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setAutoFillBackground(False)
        self.setFlat(True)

        pix = QPixmap(icon_path)
        if not pix.isNull():
            self.setIcon(QIcon(pix))
            self.setIconSize(QSize(config.S(12), config.S(12)))

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutQuad)
        self._anim.valueChanged.connect(self._on_color_changed)
        self._icon_path = icon_path

        self.setStyleSheet(f"""
            QPushButton#TitleBarBtn {{
                border: none; border-radius: 0px;
                min-width: {s_sz}px; max-width: {s_sz}px; min-height: {s_sz}px; max-height: {s_sz}px;
                margin: 0px; padding: 0px;
                background: transparent;
            }}
        """)

    def change_base_icon(self, new_icon_path: str):
        self._icon_path = new_icon_path
        self.setIcon(QIcon(new_icon_path))
        self.update()

    def set_native_hover(self, hovered: bool):
        hovered = bool(hovered)
        if hovered == self._native_hovered:
            return
        self._native_hovered = hovered
        self._anim.stop()
        self._anim.setStartValue(QColor(self._cur))
        self._anim.setEndValue(QColor(self._hover if hovered else self._bg))
        self._anim.start()

    def set_native_pressed(self, pressed: bool):
        pressed = bool(pressed)
        if pressed == self._native_pressed:
            return
        self._native_pressed = pressed
        self.update()

    def _on_color_changed(self, color):
        self._cur = color.name() if hasattr(color, 'name') else str(color)
        self.update()

    def reset_state(self):
        self._anim.stop()
        self._native_hovered = False
        self._native_pressed = False
        self._cur = self._bg
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        bg = QColor(self._press if (self.isDown() or self._native_pressed) else self._cur)
        painter.fillRect(self.rect(), bg)
        icon = self.icon()
        if not icon.isNull():
            sz = self.iconSize()
            x = (self.width() - sz.width()) // 2
            y = (self.height() - sz.height()) // 2
            icon.paint(painter, x, y, sz.width(), sz.height())

    def hideEvent(self, event):
        self.reset_state()
        super().hideEvent(event)

    def showEvent(self, event):
        self.reset_state()
        super().showEvent(event)

    def enterEvent(self, event):
        self._anim.stop()
        self._anim.setStartValue(QColor(self._cur))
        self._anim.setEndValue(QColor(self._hover))
        self._anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._native_hovered = False
        self._native_pressed = False
        self._anim.stop()
        self._anim.setStartValue(QColor(self._cur))
        self._anim.setEndValue(QColor(self._bg))
        self._anim.start()
        super().leaveEvent(event)


class CustomTitleBar(QWidget):
    """
    Cross-platform custom title bar.
    """

    _MENU_BTN_QSS = """
        QPushButton {{
            background: transparent;
            color: {fg};
            font-family: "{font}";
            font-size: {font_size}px;
            border: none;
            padding: {pad_y}px {pad_x}px;
            border-radius: {radius}px;
        }}
        QPushButton:hover {{ background: #2b2b2b; color: #ffffff; }}
        QPushButton:pressed {{ background: #333333; color: #ffffff; }}
    """

    projectExportRequested = Signal()
    projectImportRequested = Signal()
    transcriptExportTxtRequested = Signal()
    transcriptExportTxtCleanRequested = Signal()
    transcriptCopyRequested = Signal()
    transcriptCopyCleanRequested = Signal()
    transcriptHiddenWordsRequested = Signal()
    transcriptToggleHiddenMarkersRequested = Signal()

    def __init__(self, window: QWidget, lang: str, parent=None):
        super().__init__(parent)
        self._win = window
        self._lang = lang
        self._transcription_active = False
        self.setObjectName("CustomTitleBar")
        self.setFixedHeight(config.S(32))
        self.setAutoFillBackground(True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            f"QWidget#CustomTitleBar {{ background-color: {config.COLOR_TITLEBAR_BG}; }}"
        )

        lay = QHBoxLayout(self)
        lay.setContentsMargins(config.S(12), 0, 0, 0)
        lay.setSpacing(0)

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(config.S(18), config.S(32))
        self._icon_lbl.setStyleSheet("background: transparent;")
        self._icon_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.update_titlebar_icon()
        lay.addWidget(self._icon_lbl)
        lay.addSpacing(config.S(6))

        self._lbl_title = QLabel(config.APP_NAME)
        self._full_title = config.APP_NAME
        self._plain_title = config.APP_NAME
        self._last_elision_key = None
        self._lbl_title.setTextFormat(Qt.RichText)
        self._lbl_title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_title.setStyleSheet(
            f"color: #999999; font-family: \"{config.UI_FONT_NAME}\"; "
            f"font-size: {config.FS_PX(9)}px; background: transparent;"
        )
        lay.addWidget(self._lbl_title)

        self._menu_container = QWidget(self)
        self._menu_container.setStyleSheet("background: transparent;")
        menu_lay = QHBoxLayout(self._menu_container)
        menu_lay.setContentsMargins(0, 0, 0, 0)
        menu_lay.setSpacing(config.S(2))

        _btn_qss = self._MENU_BTN_QSS.format(
            fg="#888888",
            font=config.UI_FONT_NAME,
            font_size=config.FS_PX(9),
            pad_y=config.S(2),
            pad_x=config.S(8),
            radius=config.S(3),
        )

        def _t(key):
            return config.get_trans(key, lang)

        self.btn_menu_project = QPushButton(_t("titlebar_project"))
        self.btn_menu_project.setStyleSheet(_btn_qss)
        self.btn_menu_project.setCursor(Qt.PointingHandCursor)
        self.btn_menu_project.clicked.connect(self._show_project_menu)
        menu_lay.addWidget(self.btn_menu_project)

        self.btn_menu_transcript = QPushButton(_t("titlebar_transcript"))
        self.btn_menu_transcript.setStyleSheet(_btn_qss)
        self.btn_menu_transcript.setCursor(Qt.PointingHandCursor)
        self.btn_menu_transcript.clicked.connect(self._show_transcript_menu)
        menu_lay.addWidget(self.btn_menu_transcript)

        self.btn_menu_edit = QPushButton(_t("titlebar_edit"))
        self.btn_menu_edit.setStyleSheet(_btn_qss)
        self.btn_menu_edit.setCursor(Qt.PointingHandCursor)
        self.btn_menu_edit.clicked.connect(self._show_edit_menu)
        menu_lay.addWidget(self.btn_menu_edit)

        self._menu_container.hide()
        lay.addWidget(self._menu_container)
        lay.addStretch()

        self._lbl_source_info = QLabel(self)
        self._lbl_source_info.setTextFormat(Qt.RichText)
        self._lbl_source_info.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_source_info.setStyleSheet(
            f"color: #777777; font-family: \"{config.UI_FONT_NAME}\"; "
            f"font-size: {config.FS_PX(9)}px; background: transparent;"
        )
        self._lbl_source_info.hide()
        self._full_source_info = ""
        self._plain_source_info = ""
        self._last_source_geo = None
        self._last_source_text = None

        _orig_label = config.get_trans("titlebar_original", lang)
        self.chapter_dropdown = TitleDropdown([_orig_label], parent=self)
        self.chapter_dropdown.setFixedHeight(config.S(24))
        self.chapter_dropdown.setMinimumWidth(config.S(100))
        self.chapter_dropdown.hide()

        from ..utils import get_layout_icon_path
        self.btn_min = AnimatedTitleButton(
            get_layout_icon_path("minimize.png"),
            "btn_minimize", lang, parent=self
        )
        self.btn_max = AnimatedTitleButton(
            get_layout_icon_path("maximize.png"),
            "btn_maximize", lang, parent=self
        )
        self.btn_close = AnimatedTitleButton(
            get_layout_icon_path("exit.png"),
            "btn_close", lang, parent=self
        )

        self.btn_min.clicked.connect(self._minimize_window)
        self.btn_max.clicked.connect(lambda: self._toggle_maximize(via_button=True))
        self.btn_close.clicked.connect(self._close_window)

        for btn in (self.btn_min, self.btn_max, self.btn_close):
            lay.addWidget(btn)

    def update_titlebar_icon(self, icon_name: str = None):
        if hasattr(self, '_icon_lbl'):
            from ..utils import _read_saved_app_icon_name
            name = icon_name or _read_saved_app_icon_name()
            sz = config.S(14)
            cache = getattr(CustomTitleBar, "_pix_cache", None)
            if cache is None:
                cache = {}
                CustomTitleBar._pix_cache = cache
            pix = cache.get((name, sz))
            if pix is None:
                pix = _titlebar_icon(name).pixmap(QSize(sz, sz))
                if not pix.isNull():
                    cache[(name, sz)] = pix
            if pix is not None and not pix.isNull():
                self._icon_lbl.setPixmap(pix)

    def _popup_flags_for_window(self):
        flags = Qt.Popup | Qt.FramelessWindowHint
        win = self.window()
        if win is not None and (
            getattr(win, '_always_on_top_active', False) or bool(win.windowFlags() & Qt.WindowStaysOnTopHint)
        ):
            flags |= Qt.WindowStaysOnTopHint
        return flags

    def _position_popup_on_screen(self, popup: QWidget, global_pos: QPoint):
        win = self.window()
        scr = (
            QGuiApplication.screenAt(global_pos)
            or (win.screen() if win else None)
            or QGuiApplication.primaryScreen()
        )
        x, y = global_pos.x(), global_pos.y()
        if scr is not None:
            sg = scr.availableGeometry()
            pw = max(popup.width(), popup.sizeHint().width())
            ph = max(popup.height(), popup.sizeHint().height())
            x = max(sg.left() + 4, min(x, sg.right() - pw - 4))
            if y + ph > sg.bottom() - 4:
                y = max(sg.top() + 4, global_pos.y() - ph - self.height() - 4)
            y = max(sg.top() + 4, min(y, sg.bottom() - ph - 4))
        popup.move(x, y)

    def _show_titlebar_popup(self, anchor_btn, items):
        """Generic popup for titlebar menus.

        Each item in items may be:
        - None: renders a subtle horizontal separator line
        - (label, callback): standard enabled button row
        - dict: {"label": str, "callback": fn, "enabled": bool, "checked": bool | None}
        """
        popup = QFrame(self, self._popup_flags_for_window())
        popup.setAttribute(Qt.WA_DeleteOnClose)
        popup.setStyleSheet(f"""
            QFrame {{
                background-color: #1a1a1a;
                border: 1px solid #2e2e2e;
                border-radius: 0px;
                padding: {config.S(4)}px 0;
            }}
        """)
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(0, config.S(4), 0, config.S(4))
        layout.setSpacing(0)

        from ..utils import get_vector_icon
        has_any_check = any(isinstance(it, dict) and it.get("checked") is not None for it in items)
        ico_sz = max(12, config.S(12))

        for item in items:
            if item is None:
                sep = QFrame(popup)
                sep.setFrameShape(QFrame.Shape.HLine)
                sep.setFixedHeight(1)
                sep.setStyleSheet("background-color: #2c2c2c; border: none; margin: 0px;")
                sep_wrap = QWidget(popup)
                sep_wrap.setStyleSheet("background: transparent;")
                sep_lay = QVBoxLayout(sep_wrap)
                sep_lay.setContentsMargins(config.S(10), config.S(4), config.S(10), config.S(4))
                sep_lay.setSpacing(0)
                sep_lay.addWidget(sep)
                layout.addWidget(sep_wrap)
                continue

            if isinstance(item, dict):
                label = item.get("label", "")
                callback = item.get("callback")
                enabled = bool(item.get("enabled", True))
                checked = item.get("checked")
            else:
                label, callback = item
                enabled = True
                checked = None

            btn = QPushButton(label)
            btn.setEnabled(enabled)
            btn.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)
            left_pad = config.S(14)
            if has_any_check:
                if checked:
                    btn.setIcon(get_vector_icon("check", size=ico_sz, color="#5ce192"))
                    btn.setIconSize(QSize(ico_sz, ico_sz))
                    left_pad = config.S(10)
                else:
                    left_pad = config.S(10 + ico_sz + 5)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent;
                    color: {"#b0b0b0" if enabled else "#585e66"};
                    font-family: "{config.UI_FONT_NAME}";
                    font-size: {config.FS_PX(9)}px;
                    text-align: left;
                    padding: {config.S(5)}px {config.S(14)}px {config.S(5)}px {left_pad}px;
                    border: none;
                    border-radius: 0px;
                }}
                QPushButton:hover {{ background: #222222; color: #ffffff; }}
                QPushButton:disabled {{ background: transparent; color: #585e66; }}
            """)
            if enabled and callable(callback):
                btn.clicked.connect(lambda checked_sig=False, cb=callback, p=popup: (p.close(), cb()))
            layout.addWidget(btn)

        global_pos = anchor_btn.mapToGlobal(QPoint(0, anchor_btn.height() + 2))
        popup.adjustSize()
        anchor_w = anchor_btn.width() if anchor_btn.isVisible() else anchor_btn.sizeHint().width()
        popup_w = max(anchor_w, popup.sizeHint().width())
        popup.setMinimumWidth(popup_w)
        popup.resize(popup_w, popup.sizeHint().height())
        self._position_popup_on_screen(popup, global_pos)
        popup.show()

    def _show_project_menu(self):
        def _t(key):
            return config.get_trans(key, self._lang)
        self._show_titlebar_popup(self.btn_menu_project, [
            (_t("titlebar_export_project"), lambda: self.projectExportRequested.emit()),
            (_t("titlebar_import_project"), lambda: self.projectImportRequested.emit()),
        ])

    def _get_transcript_hidden_state(self):
        win = self.window()
        count = 0
        show_markers = True
        locked = False
        if win is not None:
            canvas = getattr(win, "text_canvas", None)
            if canvas is not None and hasattr(canvas, "get_hidden_words"):
                try:
                    count = len(canvas.get_hidden_words())
                except Exception:
                    count = 0
            if canvas is not None and hasattr(canvas, "_is_word_edit_locked_streaming"):
                try:
                    locked = bool(canvas._is_word_edit_locked_streaming())
                except Exception:
                    locked = False
            else:
                locked = bool(getattr(win, "_is_live_transcribing", False))
            eng = getattr(win, "engine", None)
            if eng is not None and hasattr(eng, "load_preferences"):
                try:
                    prefs = eng.load_preferences() or {}
                    show_markers = bool(prefs.get("show_hidden_word_markers", True))
                except Exception:
                    show_markers = True
        return count, show_markers, locked

    def _show_transcript_menu(self):
        def _t(key, default=""):
            val = config.get_trans(key, self._lang)
            return val if val and val != key else default

        hidden_count, show_markers, locked = self._get_transcript_hidden_state()
        hidden_tpl = _t("titlebar_hidden_words", "Hidden words ({count})...")
        hidden_label = hidden_tpl.replace("{count}", str(hidden_count))
        markers_label = _t("titlebar_show_hidden_markers", "Show hidden word markers")

        self._show_titlebar_popup(self.btn_menu_transcript, [
            (_t("titlebar_export_txt", "Export as TXT"), lambda: self.transcriptExportTxtRequested.emit()),
            (_t("titlebar_export_txt_clean", "Export kept text as .txt"), lambda: self.transcriptExportTxtCleanRequested.emit()),
            (_t("titlebar_copy_clipboard", "Copy to clipboard"), lambda: self.transcriptCopyRequested.emit()),
            (_t("titlebar_copy_clipboard_clean", "Copy kept text"), lambda: self.transcriptCopyCleanRequested.emit()),
            None,
            {
                "label": hidden_label,
                "callback": lambda: self.transcriptHiddenWordsRequested.emit(),
                "enabled": (hidden_count > 0) and (not locked),
            },
            {
                "label": markers_label,
                "callback": lambda: self.transcriptToggleHiddenMarkersRequested.emit(),
                "enabled": True,
                "checked": show_markers,
            },
        ])

    def _show_edit_menu(self):
        """Shows the edit/chapter selection popup."""
        popup = QFrame(self, self._popup_flags_for_window())
        popup.setAttribute(Qt.WA_DeleteOnClose)
        popup.setStyleSheet(f"""
            QFrame {{
                background-color: #1a1a1a;
                border: 1px solid #2e2e2e;
                border-radius: 0px;
                padding: 0px;
                margin: 0px;
            }}
        """)
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        list_widget = QListWidget()
        list_widget.setFrameShape(QFrame.Shape.NoFrame)
        list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_widget.addItems(self.chapter_dropdown.options_list)
        list_widget.setStyleSheet(f"""
            QListWidget {{
                border: none; padding: 0px; margin: 0px; outline: none;
                background: transparent; color: #b0b0b0; font-size: {config.FS_PX(9)}px;
            }}
            QListWidget::item {{ height: {config.S(26)}px; padding: 0px {config.S(8)}px; border: none; }}
            QListWidget::item:selected {{ background-color: #171717; color: #1ed760; font-weight: bold; }}
            QListWidget::item:focus {{ border: none; outline: none; }}
            QListWidget::item:hover {{ background-color: #222222; color: #ffffff; }}
            QListWidget::item:selected:hover {{ background-color: #171717; color: #1ed760; }}
        """)

        cur = self.chapter_dropdown.currentText()
        for row in range(list_widget.count()):
            if list_widget.item(row).text() == cur:
                list_widget.setCurrentRow(row)
                break

        def _on_item(item):
            self.chapter_dropdown._on_item_clicked(item, popup)

        list_widget.itemClicked.connect(_on_item)
        layout.addWidget(list_widget)

        row_h = config.S(26)
        display_count = list_widget.count()
        list_height = display_count * row_h
        list_widget.setFixedHeight(list_height)
        popup.setFixedHeight(list_height + 2)
        popup.setFixedWidth(max(self.btn_menu_edit.width(), config.S(140)))

        global_pos = self.btn_menu_edit.mapToGlobal(QPoint(0, self.btn_menu_edit.height() + 2))
        self._position_popup_on_screen(popup, global_pos)
        popup.show()

    def activate_transcription_mode(self):
        """Switch from simple 'BadWords' title to [Project] [Transcript] [Edit] menus."""
        self._transcription_active = True
        self._lbl_title.hide()
        self._menu_container.show()
        self._lbl_source_info.show()
        self._update_source_info_placement()

    def deactivate_transcription_mode(self):
        """Switch back to simple 'BadWords' title."""
        self._transcription_active = False
        self._lbl_title.show()
        self._lbl_title.setText(config.APP_NAME)
        self._full_title = config.APP_NAME
        self._menu_container.hide()
        self._lbl_source_info.hide()

    @staticmethod
    def _html_to_plain(raw_text: str) -> str:
        s = str(raw_text or "")
        if "<" not in s:
            return s
        from PySide6.QtGui import QTextDocument
        doc = QTextDocument()
        doc.setHtml(s)
        return doc.toPlainText()

    def set_source_info(self, tl_name, tracks_str):
        """Update the centered source info label."""
        def _t(key):
            return config.get_trans(key, self._lang)
        msg = _t("titlebar_source_info")
        if "{tl}" in msg:
            text = msg.replace("{tl}", tl_name).replace("{tr}", tracks_str)
        else:
            text = f"Source: <i>{tl_name}</i> - Tracks: <i>{tracks_str}</i>"
        self._full_source_info = text
        self._plain_source_info = self._html_to_plain(text)
        self._last_source_text = None
        self._last_source_geo = None
        self._lbl_source_info.setText(text)
        self._update_source_info_placement()

    def set_title(self, text):
        """Legacy title setter."""
        self._full_title = text
        self._plain_title = self._html_to_plain(text)
        self._last_elision_key = None
        if not self._transcription_active:
            self._lbl_title.setText(text)
            self.update_elision()

    def _right_controls_left_edge(self) -> int:
        visible_xs = [
            btn.x()
            for btn in (self.btn_min, self.btn_max, self.btn_close)
            if not btn.isHidden() and btn.x() > 0
        ]
        if visible_xs:
            return min(visible_xs)
        visible_count = sum(1 for btn in (self.btn_min, self.btn_max, self.btn_close) if not btn.isHidden())
        return max(0, self.width() - visible_count * self.btn_close.width())

    def update_elision(self):
        from PySide6.QtGui import QFontMetrics
        if self._transcription_active:
            self._update_source_info_placement()
            return

        right_bound = self._right_controls_left_edge() - config.S(8)
        left_x = max(config.S(36), self._lbl_title.x())
        max_w = max(10, right_bound - left_x)
        cache_key = (self._full_title, max_w)
        if cache_key == getattr(self, "_last_elision_key", None):
            return
        self._last_elision_key = cache_key

        plain = getattr(self, "_plain_title", None)
        if plain is None:
            plain = self._html_to_plain(self._full_title)
            self._plain_title = plain

        fm = QFontMetrics(self._lbl_title.font())
        if fm.horizontalAdvance(plain) <= max_w:
            target_txt = self._full_title
        else:
            target_txt = fm.elidedText(plain, Qt.ElideRight, max_w)
        if self._lbl_title.text() != target_txt:
            self._lbl_title.setText(target_txt)

    def _update_source_info_placement(self):
        """Centers the source info label cleanly without ever overlapping menu or control buttons."""
        if not self._transcription_active:
            return
        from PySide6.QtGui import QFontMetrics

        pad = config.S(12)
        if not self._menu_container.isHidden():
            menu_hint_w = max(self._menu_container.width(), self._menu_container.sizeHint().width())
            menu_x = self._menu_container.x() if self._menu_container.x() > 0 else config.S(36)
            left_bound = menu_x + menu_hint_w + pad
        else:
            left_bound = self._icon_lbl.x() + self._icon_lbl.width() + pad

        right_bound = self._right_controls_left_edge() - pad
        avail_space = right_bound - left_bound
        if avail_space < config.S(40):
            if not self._lbl_source_info.isHidden():
                self._lbl_source_info.hide()
            return

        if self._lbl_source_info.isHidden():
            self._lbl_source_info.show()
        plain = getattr(self, "_plain_source_info", None)
        if plain is None:
            plain = self._html_to_plain(self._full_source_info)
            self._plain_source_info = plain
        fm = QFontMetrics(self._lbl_source_info.font())

        desired_w = fm.horizontalAdvance(plain) + config.S(8)
        text_w = min(desired_w, avail_space)

        # Ideal centered X, then clamped strictly into [left_bound, right_bound - text_w]
        centered_x = (self.width() - text_w) // 2
        lbl_x = max(left_bound, min(centered_x, right_bound - text_w))
        geo_tuple = (lbl_x, 0, text_w, self.height())
        if geo_tuple != getattr(self, "_last_source_geo", None):
            self._last_source_geo = geo_tuple
            self._lbl_source_info.setGeometry(*geo_tuple)

        avail = max(4, text_w - config.S(4))
        if fm.horizontalAdvance(plain) > avail:
            target_txt = fm.elidedText(plain, Qt.ElideRight, avail)
        else:
            target_txt = self._full_source_info
        if target_txt != getattr(self, "_last_source_text", None):
            self._last_source_text = target_txt
            self._lbl_source_info.setText(target_txt)

    def update_dropdown_placement(self):
        self._update_source_info_placement()
        if not self._transcription_active:
            self.update_elision()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_dropdown_placement()

    def update_maximize_icon(self, is_maximized):
        icon_name = 'windowed.png' if is_maximized else 'maximize.png'
        from ..utils import get_layout_icon_path
        icon_path = get_layout_icon_path(icon_name)
        self.btn_max.change_base_icon(icon_path)
        self.btn_max.setIconSize(QSize(config.S(12), config.S(12)))

    def _minimize_window(self):
        win = self.window()
        if getattr(win, '_is_win', False):
            try:
                from .mixins import _get_win32_apis
                user32, _, _ = _get_win32_apis()
                user32.PostMessageW(int(win.winId()), 0x0112, 0xF020, 0)  # SC_MINIMIZE
                return
            except Exception:
                pass
        win.showMinimized()

    def _close_window(self):
        win = self.window()
        if getattr(win, '_is_win', False) and getattr(win, '_is_root', False):
            try:
                from .mixins import _get_win32_apis
                user32, _, _ = _get_win32_apis()
                user32.PostMessageW(int(win.winId()), 0x0112, 0xF060, 0)  # SC_CLOSE
                return
            except Exception:
                pass
        win.close()

    def _toggle_maximize(self, via_button: bool = True):
        win = self.window()
        if not getattr(win, '_is_root', False):
            return

        if getattr(win, '_is_win', False):
            try:
                from .mixins import _get_win32_apis
                user32, _, _ = _get_win32_apis()
                hwnd = int(win.winId())
                is_max = bool(win._is_effectively_maximized()) if hasattr(win, '_is_effectively_maximized') else win.isMaximized()
                if is_max:
                    win._restore_via_button = bool(via_button)
                    if hasattr(win, '_sync_win_normal_placement'):
                        win._sync_win_normal_placement(use_button_restore=bool(via_button))
                    user32.PostMessageW(hwnd, 0x0112, 0xF120, 0)  # SC_RESTORE
                else:
                    if hasattr(win, '_snapshot_pre_maximize_geometry'):
                        win._snapshot_pre_maximize_geometry()
                    user32.PostMessageW(hwnd, 0x0112, 0xF030, 0)  # SC_MAXIMIZE
                return
            except Exception:
                pass

        is_max = bool(win._is_effectively_maximized()) if hasattr(win, '_is_effectively_maximized') else win.isMaximized()
        if is_max:
            win._restore_via_button = bool(via_button)
            win.showNormal()
            if hasattr(win, '_restore_after_unmaximize'):
                win._restore_after_unmaximize(via_button=bool(via_button))
        else:
            if hasattr(win, '_snapshot_pre_maximize_geometry'):
                win._snapshot_pre_maximize_geometry()
            win.showMaximized()

    def mousePressEvent(self, event):
        if not getattr(self, 'movable', True):
            event.ignore()
            return
        if event.button() == Qt.LeftButton:
            self._is_dragging = True
            self._manual_drag_active = False
            self._manual_drag_offset = None
            self._rip_pending_system_move = False
            self._rip_drag_offset = None
            self._rip_target_size = None
            self._click_pos = event.position().toPoint()
            self._press_global_pos = event.globalPosition().toPoint()
            win = self.window()
            if getattr(win, '_is_mac', False) and getattr(win, '_is_popup', False):
                self._manual_drag_offset = self._press_global_pos - win.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def _begin_rip_system_move(self, win, tw: int, th: int):
        if not getattr(self, '_rip_pending_system_move', False):
            return
        self._rip_pending_system_move = False
        offset = getattr(self, '_rip_drag_offset', None)
        from PySide6.QtWidgets import QApplication
        if not (QApplication.mouseButtons() & Qt.LeftButton):
            return
        try:
            if offset is not None:
                cur = QGuiApplication.primaryScreen()
                cur_pos = win.mapToGlobal(self.mapTo(win, QPoint(0, 0)))
                from PySide6.QtGui import QCursor
                gpos = QCursor.pos()
                scr = QGuiApplication.screenAt(gpos) or win.screen() or cur
                sg = scr.availableGeometry() if scr else None
                nx = gpos.x() - offset.x()
                ny = gpos.y() - offset.y()
                if sg and sg.isValid():
                    nx = max(sg.left(), min(nx, sg.left() + sg.width() - tw))
                    ny = max(sg.top(), min(ny, sg.top() + sg.height() - th))
                win.setGeometry(nx, ny, tw, th)
                if hasattr(win, 'windowHandle') and win.windowHandle():
                    win.windowHandle().setGeometry(nx, ny, tw, th)
            QGuiApplication.sync()
            if hasattr(win, 'windowHandle') and win.windowHandle():
                win.windowHandle().startSystemMove()
        except Exception as e:
            from osdoc import log_info
            log_info(f"startSystemMove error: {e}")

    def mouseMoveEvent(self, event):
        if not getattr(self, 'movable', True):
            event.ignore()
            return

        cur_global = event.globalPosition().toPoint()

        # While X11 WM settles un-maximize before startSystemMove, keep window locked under cursor
        if getattr(self, '_rip_pending_system_move', False):
            win = self.window()
            offset = getattr(self, '_rip_drag_offset', None)
            tsize = getattr(self, '_rip_target_size', None)
            if offset is not None and tsize is not None:
                scr = QGuiApplication.screenAt(cur_global) or win.screen() or QGuiApplication.primaryScreen()
                sg = scr.availableGeometry() if scr else None
                tw, th = tsize
                nx = cur_global.x() - offset.x()
                ny = cur_global.y() - offset.y()
                if sg and sg.isValid():
                    nx = max(sg.left(), min(nx, sg.left() + sg.width() - tw))
                    ny = max(sg.top(), min(ny, sg.top() + sg.height() - th))
                win.setGeometry(nx, ny, tw, th)
                if hasattr(win, 'windowHandle') and win.windowHandle():
                    win.windowHandle().setGeometry(nx, ny, tw, th)
            event.accept()
            return

        if not getattr(self, '_is_dragging', False):
            super().mouseMoveEvent(event)
            return

        press_global = getattr(self, '_press_global_pos', cur_global)
        if not getattr(self, '_manual_drag_active', False) and (cur_global - press_global).manhattanLength() < 4:
            event.accept()
            return

        win = self.window()

        # INVARIANT: On macOS, popups/dialogs (_is_popup=True) must drag via manual clamped
        # win.move() - never startSystemMove() (which distorts Cocoa fixed bounds and triggers Sequoia tiling).
        if getattr(self, '_manual_drag_offset', None) is not None and getattr(win, '_is_mac', False) and getattr(win, '_is_popup', False):
            self._manual_drag_active = True
            nx = cur_global.x() - self._manual_drag_offset.x()
            ny = cur_global.y() - self._manual_drag_offset.y()
            scr = QGuiApplication.screenAt(cur_global) or win.screen() or QGuiApplication.primaryScreen()
            sg = scr.availableGeometry() if scr else None
            if sg and sg.isValid():
                nx = max(sg.left() - win.width() + 60, min(nx, sg.right() - 60))
                ny = max(sg.top(), min(ny, sg.bottom() - 40))
            win.move(nx, ny)
            event.accept()
            return

        self._is_dragging = False

        # INVARIANT: On Linux/macOS, ripping out of maximized MUST un-maximize & resize to target
        # size (70% x 70% MainWindow; small default Settings) with exact proportional horizontal
        # cursor placement BEFORE startSystemMove() so WMs never jump left or revert size.
        is_max = bool(win._is_effectively_maximized()) if hasattr(win, '_is_effectively_maximized') else win.isMaximized()
        if is_max and not getattr(win, '_is_win', False):
            win._restore_via_button = False
            win._restoring_from_max = True
            from PySide6.QtCore import QTimer
            try:
                from .mixins import compute_proportional_rip_rect
                scr = QGuiApplication.screenAt(cur_global) or win.screen() or QGuiApplication.primaryScreen()
                sg = scr.availableGeometry() if scr else None
                rip_geo = win._compute_rip_geometry(screen=scr) if hasattr(win, '_compute_rip_geometry') else None
                if rip_geo and rip_geo.isValid():
                    tw, th = rip_geo.width(), rip_geo.height()
                    click_pt = getattr(self, '_click_pos', QPoint(win.width() // 2, 16))
                    max_w = max(1, win.width())
                    target_rect = compute_proportional_rip_rect(
                        cursor_x=cur_global.x(),
                        cursor_y=cur_global.y(),
                        click_x=click_pt.x(),
                        click_y=click_pt.y(),
                        maximized_w=max_w,
                        target_w=tw,
                        target_h=th,
                        screen_geo=sg,
                    )
                    if getattr(win, '_is_wayland', False):
                        win.showNormal()
                        win.resize(target_rect.width(), target_rect.height())
                        if hasattr(win, 'windowHandle') and win.windowHandle():
                            win.windowHandle().startSystemMove()
                    else:
                        self._rip_drag_offset = QPoint(
                            cur_global.x() - target_rect.x(),
                            cur_global.y() - target_rect.y(),
                        )
                        self._rip_target_size = (target_rect.width(), target_rect.height())
                        self._rip_pending_system_move = True
                        win.showNormal()
                        win.setGeometry(target_rect)
                        if hasattr(win, 'windowHandle') and win.windowHandle():
                            win.windowHandle().setGeometry(target_rect)
                        QGuiApplication.sync()
                        # Wait ~25ms for X11 WM (Muffin/KWin/Mutter) to process _NET_WM_STATE
                        # unmaximize & ConfigureNotify at target_rect BEFORE starting system move grab.
                        QTimer.singleShot(
                            25,
                            lambda w=win, rw=target_rect.width(), rh=target_rect.height(): self._begin_rip_system_move(w, rw, rh),
                        )
                    QTimer.singleShot(160, lambda w=win: setattr(w, '_restoring_from_max', False))
                    event.accept()
                    return
            except Exception:
                QTimer.singleShot(120, lambda w=win: setattr(w, '_restoring_from_max', False))

        if hasattr(win, 'windowHandle') and win.windowHandle():
            try:
                win.windowHandle().startSystemMove()
            except Exception as e:
                from osdoc import log_info
                log_info(f"startSystemMove error: {e}")

        event.accept()

    def mouseReleaseEvent(self, event):
        self._is_dragging = False
        self._manual_drag_active = False
        self._manual_drag_offset = None
        self._rip_pending_system_move = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not getattr(self, 'movable', True):
            event.ignore()
            return
        if event.button() == Qt.LeftButton:
            self._is_dragging = False
            self._toggle_maximize(via_button=False)
        super().mouseDoubleClickEvent(event)
