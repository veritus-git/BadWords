#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: hidden_words_dialog.py
ROLE: GUI Dialog (Green Zone)
DESCRIPTION:
Compact dark-themed dialog listing words hidden from the transcript text only
(audio/video untouched), allowing users to jump to their position or restore
individual entries or all entries at once.
"""

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

import config
from gui.components.canvas.helpers import format_segment_timestamp
from gui.components.mixins import FramelessWindowMixin, _BaseDialog, _HAS_QFRAMELESS
from gui.components.titlebar import CustomTitleBar
from gui.utils import _center_on_screen, get_vector_icon, is_valid_qobj


class HiddenWordsDialog(FramelessWindowMixin, _BaseDialog):
    """Frameless dark-themed dialog for managing non-destructively hidden transcript words."""

    def __init__(self, main_window, parent=None):
        super().__init__(parent or main_window)
        self.main_window = main_window
        self._lang = getattr(main_window, "lang", None) or "en"
        self._restoring = False
        self.setObjectName("HiddenWordsDialog")
        title_text = self._t("dlg_hidden_words_title", "Hidden from transcript")
        self.setWindowTitle(title_text)
        self.frameless_init(is_popup=True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setWindowModality(Qt.ApplicationModal)
        self.setMinimumWidth(config.S(440))
        self.setMinimumHeight(config.S(280))
        self.resize(config.S(500), config.S(410))

        self.setStyleSheet(f"""
            QDialog#HiddenWordsDialog {{
                background-color: {config.BG_COLOR};
                color: {config.FG_COLOR};
                font-family: "{config.UI_FONT_NAME}";
            }}
            #MainInnerFrame {{
                background-color: {config.BG_COLOR};
                border: 1px solid #2e2e2e;
                border-radius: 0px;
            }}
            QLabel#HiddenTitle {{
                color: #f0f4f8;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(12.5)}px;
                font-weight: bold;
                background: transparent;
            }}
            QLabel#HiddenSubtitle {{
                color: #9aa4b2;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9)}px;
                background: transparent;
            }}
            QLabel#HiddenEmpty {{
                color: #7a8490;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
                background: transparent;
            }}
            QScrollArea#HiddenWordsScroll {{
                background-color: #161616;
                border: 1px solid #2b2b2b;
                border-radius: {config.S(6)}px;
            }}
            QWidget#HiddenWordsListHost {{
                background-color: #161616;
            }}
            QFrame#HiddenWordRow {{
                background-color: #1e1e1e;
                border: 1px solid #2a2a2a;
                border-radius: {config.S(5)}px;
            }}
            QFrame#HiddenWordRow:hover {{
                background-color: #232629;
                border-color: #3a4048;
            }}
            QLabel#HiddenWordTs {{
                background-color: #252930;
                color: #9aa4b2;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(8.5)}px;
                font-weight: bold;
                border-radius: {config.S(4)}px;
                padding: {config.S(2)}px {config.S(6)}px;
            }}
            QLabel#HiddenWordText {{
                color: #f0f4f8;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
                font-weight: bold;
                background: transparent;
            }}
            QPushButton#BtnShowHidden {{
                background-color: #26292e;
                color: #d4dbe3;
                border: 1px solid #383e47;
                border-radius: {config.S(4)}px;
                padding: {config.S(4)}px {config.S(10)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(8.5)}px;
            }}
            QPushButton#BtnShowHidden:hover {{
                background-color: #30353c;
                color: #ffffff;
            }}
            QPushButton#BtnRestoreHidden {{
                background-color: rgba(92, 225, 146, 0.14);
                color: #5ce192;
                border: 1px solid rgba(92, 225, 146, 0.45);
                border-radius: {config.S(4)}px;
                padding: {config.S(4)}px {config.S(10)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(8.5)}px;
                font-weight: bold;
            }}
            QPushButton#BtnRestoreHidden:hover {{
                background-color: rgba(92, 225, 146, 0.25);
                color: #e9fff2;
                border-color: #5ce192;
            }}
            QPushButton#BtnRestoreHidden:disabled {{
                color: #5c6670;
                border-color: #2e343a;
                background-color: transparent;
            }}
            QPushButton#BtnRestoreAllHidden {{
                background-color: #1f5c3a;
                color: #e9fff2;
                border: 1px solid #2f8c58;
                border-radius: {config.S(4)}px;
                padding: {config.S(6)}px {config.S(14)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9)}px;
                font-weight: bold;
            }}
            QPushButton#BtnRestoreAllHidden:hover {{
                background-color: #277348;
            }}
            QPushButton#BtnRestoreAllHidden:disabled {{
                background-color: #222528;
                color: #666c73;
                border-color: #303438;
            }}
            QPushButton#BtnCloseHidden {{
                background-color: {config.BTN_GHOST_BG};
                color: {config.BTN_FG};
                border: 1px solid #353535;
                border-radius: {config.S(4)}px;
                padding: {config.S(6)}px {config.S(14)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9)}px;
            }}
            QPushButton#BtnCloseHidden:hover {{
                background-color: {config.BTN_GHOST_ACTIVE};
            }}
        """)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        self.inner_frame = QFrame(self)
        self.inner_frame.setObjectName("MainInnerFrame")
        outer_layout.addWidget(self.inner_frame)

        frame_layout = QVBoxLayout(self.inner_frame)
        frame_layout.setContentsMargins(0, 0, 0, 0)
        frame_layout.setSpacing(0)

        self._tb = CustomTitleBar(self, self._lang, parent=self.inner_frame)
        if _HAS_QFRAMELESS and getattr(self, "_is_win", False) and hasattr(self, "setTitleBar"):
            self.setTitleBar(self._tb)
        self._tb.btn_min.hide()
        self._tb.btn_max.hide()
        self._tb.set_title(title_text)
        frame_layout.addWidget(self._tb)

        content = QWidget(self.inner_frame)
        content.setStyleSheet("background: transparent;")
        root = QVBoxLayout(content)
        root.setContentsMargins(config.S(18), config.S(16), config.S(18), config.S(16))
        root.setSpacing(config.S(12))
        frame_layout.addWidget(content, 1)

        header_col = QVBoxLayout()
        header_col.setSpacing(config.S(4))

        title_row = QHBoxLayout()
        title_row.setSpacing(config.S(8))
        ico_lbl = QLabel(content)
        ico_sz = max(14, config.S(16))
        ico_lbl.setPixmap(get_vector_icon("eye_off", size=ico_sz, color="#9aa4b2").pixmap(QSize(ico_sz, ico_sz)))
        ico_lbl.setStyleSheet("background: transparent;")
        title_row.addWidget(ico_lbl, 0, Qt.AlignVCenter)

        self.lbl_title = QLabel(title_text, content)
        self.lbl_title.setObjectName("HiddenTitle")
        title_row.addWidget(self.lbl_title, 1)
        header_col.addLayout(title_row)

        self.lbl_subtitle = QLabel(
            self._t(
                "dlg_hidden_words_subtitle",
                "These words were hidden from the text only. Audio and video stayed unchanged.",
            ),
            content,
        )
        self.lbl_subtitle.setObjectName("HiddenSubtitle")
        self.lbl_subtitle.setWordWrap(True)
        header_col.addWidget(self.lbl_subtitle)
        root.addLayout(header_col)

        self.scroll_area = QScrollArea(content)
        self.scroll_area.setObjectName("HiddenWordsScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.list_host = QWidget()
        self.list_host.setObjectName("HiddenWordsListHost")
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(config.S(8), config.S(8), config.S(8), config.S(8))
        self.list_layout.setSpacing(config.S(6))
        self.scroll_area.setWidget(self.list_host)
        root.addWidget(self.scroll_area, 1)

        footer = QHBoxLayout()
        footer.setSpacing(config.S(8))

        self.btn_restore_all = QPushButton(content)
        self.btn_restore_all.setObjectName("BtnRestoreAllHidden")
        self.btn_restore_all.setCursor(Qt.PointingHandCursor)
        self.btn_restore_all.setIcon(get_vector_icon("restore", size=max(12, config.S(13)), color="#e9fff2"))
        self.btn_restore_all.setIconSize(QSize(max(12, config.S(13)), max(12, config.S(13))))
        self.btn_restore_all.clicked.connect(self._on_restore_all)
        footer.addWidget(self.btn_restore_all)

        footer.addStretch(1)

        self.btn_close = QPushButton(self._t("btn_close_dialog", "Close"), content)
        self.btn_close.setObjectName("BtnCloseHidden")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.reject)
        footer.addWidget(self.btn_close)

        root.addLayout(footer)

        self.refresh_entries()
        _center_on_screen(self, self.width(), self.height(), reference_window=self.parentWidget())

    def _t(self, key: str, default: str = "") -> str:
        mw = self.main_window
        if mw is not None and hasattr(mw, "txt"):
            val = mw.txt(key, default)
            if val and val != key:
                return val
        return default

    def _get_canvas(self):
        return getattr(self.main_window, "text_canvas", None) if self.main_window is not None else None

    def _is_locked(self) -> bool:
        canvas = self._get_canvas()
        if canvas is not None and hasattr(canvas, "_is_word_edit_locked_streaming"):
            return bool(canvas._is_word_edit_locked_streaming())
        return bool(getattr(self.main_window, "_is_live_transcribing", False))

    def refresh_entries(self) -> None:
        if not is_valid_qobj(self) or not is_valid_qobj(getattr(self, "list_layout", None)):
            return
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None and is_valid_qobj(w):
                w.hide()
                w.setParent(None)
                w.deleteLater()

        canvas = self._get_canvas()
        entries = canvas.get_hidden_words() if (canvas is not None and hasattr(canvas, "get_hidden_words")) else []
        locked = self._is_locked()

        self._row_buttons = []
        if not entries:
            empty_lbl = QLabel(self._t("dlg_hidden_words_empty", "No hidden words in this transcript."), self.list_host)
            empty_lbl.setObjectName("HiddenEmpty")
            empty_lbl.setAlignment(Qt.AlignCenter)
            self.list_layout.addStretch(1)
            self.list_layout.addWidget(empty_lbl)
            self.list_layout.addStretch(1)
            self.btn_restore_all.setText(self._t("btn_restore_all_hidden", "Restore all ({count})").replace("{count}", "0"))
            self.btn_restore_all.setEnabled(False)
            return

        ico_sz = max(11, config.S(12))
        restore_ico = get_vector_icon("restore", size=ico_sz, color="#5ce192")
        show_txt = self._t("btn_show_hidden_word", "Show")
        restore_txt = self._t("btn_restore_hidden_word", "Restore")

        for ent in entries:
            if not isinstance(ent, dict):
                continue
            eid = ent.get("id")
            row = QFrame(self.list_host)
            row.setObjectName("HiddenWordRow")
            row_lay = QHBoxLayout(row)
            row_lay.setContentsMargins(config.S(10), config.S(7), config.S(10), config.S(7))
            row_lay.setSpacing(config.S(8))

            ts_str = format_segment_timestamp(ent.get("start", 0.0), precise=False)
            lbl_ts = QLabel(ts_str, row)
            lbl_ts.setObjectName("HiddenWordTs")
            lbl_ts.setAlignment(Qt.AlignCenter)
            row_lay.addWidget(lbl_ts, 0)

            word_txt = str(ent.get("text", "")).strip() or "(...)"
            lbl_word = QLabel(word_txt, row)
            lbl_word.setObjectName("HiddenWordText")
            lbl_word.setWordWrap(False)
            row_lay.addWidget(lbl_word, 1)

            btn_show = QPushButton(show_txt, row)
            btn_show.setObjectName("BtnShowHidden")
            btn_show.setCursor(Qt.PointingHandCursor)
            btn_show.clicked.connect(lambda _=False, e=ent: self._on_show_entry(e))
            row_lay.addWidget(btn_show, 0)

            btn_rest = QPushButton(restore_txt, row)
            btn_rest.setObjectName("BtnRestoreHidden")
            btn_rest.setCursor(Qt.PointingHandCursor)
            btn_rest.setIcon(restore_ico)
            btn_rest.setIconSize(QSize(ico_sz, ico_sz))
            btn_rest.setEnabled(not locked)
            btn_rest.clicked.connect(lambda _=False, entry_id=eid, b=btn_rest: self._on_restore_entry(entry_id, b))
            row_lay.addWidget(btn_rest, 0)

            self._row_buttons.append((eid, btn_show, btn_rest))
            self.list_layout.addWidget(row)

        self.list_layout.addStretch(1)
        all_tpl = self._t("btn_restore_all_hidden", "Restore all ({count})")
        self.btn_restore_all.setText(all_tpl.replace("{count}", str(len(entries))))
        self.btn_restore_all.setEnabled((not locked) and len(entries) > 0)

    def _on_show_entry(self, entry: dict) -> None:
        canvas = self._get_canvas()
        if canvas is not None:
            fake_word = {
                "start": float(entry.get("start", 0.0)),
                "end": float(entry.get("end", entry.get("start", 0.0))),
            }
            if hasattr(canvas, "scroll_and_highlight_word"):
                canvas.scroll_and_highlight_word(fake_word)
            if hasattr(canvas, "_jump_word_to_waveform"):
                canvas._jump_word_to_waveform(fake_word)

    def _schedule_post_restore(self, close_if_empty: bool = False, force_close: bool = False) -> None:
        def _apply():
            if not is_valid_qobj(self):
                return
            self._restoring = False
            canvas = self._get_canvas()
            remaining = canvas.get_hidden_words() if (canvas is not None and hasattr(canvas, "get_hidden_words")) else []
            if force_close or (close_if_empty and not remaining):
                self.accept()
                return
            self.refresh_entries()

        QTimer.singleShot(0, _apply)

    def _on_restore_entry(self, entry_id: str, source_btn=None) -> None:
        if self._restoring or not is_valid_qobj(self):
            return
        canvas = self._get_canvas()
        if canvas is None or not hasattr(canvas, "restore_hidden_word"):
            return
        self._restoring = True
        if source_btn is not None and is_valid_qobj(source_btn):
            source_btn.setEnabled(False)
        try:
            restored = bool(canvas.restore_hidden_word(entry_id))
        except Exception:
            self._restoring = False
            if source_btn is not None and is_valid_qobj(source_btn):
                source_btn.setEnabled(not self._is_locked())
            raise
        if restored:
            # Defer row teardown and accept() out of the clicked signal stack to prevent
            # destroying the emitting button or closing the WA_DeleteOnClose modal mid-event.
            self._schedule_post_restore(close_if_empty=True)
        else:
            self._restoring = False
            if source_btn is not None and is_valid_qobj(source_btn):
                source_btn.setEnabled(not self._is_locked())

    def _on_restore_all(self) -> None:
        if self._restoring or not is_valid_qobj(self):
            return
        canvas = self._get_canvas()
        if canvas is None or not hasattr(canvas, "restore_all_hidden_words"):
            return
        self._restoring = True
        if is_valid_qobj(self.btn_restore_all):
            self.btn_restore_all.setEnabled(False)
        try:
            count = int(canvas.restore_all_hidden_words() or 0)
        except Exception:
            self._restoring = False
            if is_valid_qobj(self.btn_restore_all):
                self.btn_restore_all.setEnabled(not self._is_locked())
            raise
        if count > 0:
            self._schedule_post_restore(force_close=True)
        else:
            self._restoring = False
            if is_valid_qobj(self.btn_restore_all):
                self.btn_restore_all.setEnabled(False)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)
