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

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

import config
from gui.components.canvas.helpers import format_segment_timestamp
from gui.utils import get_vector_icon


class HiddenWordsDialog(QDialog):
    """Modal/modeless compact dialog for managing non-destructively hidden transcript words."""

    def __init__(self, main_window, parent=None):
        super().__init__(parent or main_window)
        self.main_window = main_window
        self.setObjectName("HiddenWordsDialog")
        self.setWindowTitle(self._t("dlg_hidden_words_title", "Hidden from transcript"))
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setModal(True)
        self.setMinimumWidth(config.S(440))
        self.setMinimumHeight(config.S(260))
        self.resize(config.S(500), config.S(380))

        self.setStyleSheet(f"""
            QDialog#HiddenWordsDialog {{
                background-color: {config.BG_COLOR};
                color: {config.FG_COLOR};
                font-family: "{config.UI_FONT_NAME}";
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

        root = QVBoxLayout(self)
        root.setContentsMargins(config.S(18), config.S(16), config.S(18), config.S(16))
        root.setSpacing(config.S(12))

        header_col = QVBoxLayout()
        header_col.setSpacing(config.S(4))

        title_row = QHBoxLayout()
        title_row.setSpacing(config.S(8))
        ico_lbl = QLabel(self)
        ico_sz = max(14, config.S(16))
        ico_lbl.setPixmap(get_vector_icon("eye_off", size=ico_sz, color="#9aa4b2").pixmap(QSize(ico_sz, ico_sz)))
        ico_lbl.setStyleSheet("background: transparent;")
        title_row.addWidget(ico_lbl, 0, Qt.AlignVCenter)

        self.lbl_title = QLabel(self._t("dlg_hidden_words_title", "Hidden from transcript"), self)
        self.lbl_title.setObjectName("HiddenTitle")
        title_row.addWidget(self.lbl_title, 1)
        header_col.addLayout(title_row)

        self.lbl_subtitle = QLabel(
            self._t(
                "dlg_hidden_words_subtitle",
                "These words were hidden from the text only. Audio and video stayed unchanged.",
            ),
            self,
        )
        self.lbl_subtitle.setObjectName("HiddenSubtitle")
        self.lbl_subtitle.setWordWrap(True)
        header_col.addWidget(self.lbl_subtitle)
        root.addLayout(header_col)

        self.scroll_area = QScrollArea(self)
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

        self.btn_restore_all = QPushButton(self)
        self.btn_restore_all.setObjectName("BtnRestoreAllHidden")
        self.btn_restore_all.setCursor(Qt.PointingHandCursor)
        self.btn_restore_all.setIcon(get_vector_icon("restore", size=max(12, config.S(13)), color="#e9fff2"))
        self.btn_restore_all.setIconSize(QSize(max(12, config.S(13)), max(12, config.S(13))))
        self.btn_restore_all.clicked.connect(self._on_restore_all)
        footer.addWidget(self.btn_restore_all)

        footer.addStretch(1)

        self.btn_close = QPushButton(self._t("btn_close_dialog", "Close"), self)
        self.btn_close.setObjectName("BtnCloseHidden")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.reject)
        footer.addWidget(self.btn_close)

        root.addLayout(footer)

        self.refresh_entries()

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
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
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
            btn_rest.clicked.connect(lambda _=False, entry_id=eid: self._on_restore_entry(entry_id))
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

    def _on_restore_entry(self, entry_id: str) -> None:
        canvas = self._get_canvas()
        if canvas is None or not hasattr(canvas, "restore_hidden_word"):
            return
        if canvas.restore_hidden_word(entry_id):
            remaining = canvas.get_hidden_words() if hasattr(canvas, "get_hidden_words") else []
            self.refresh_entries()
            if not remaining:
                self.accept()

    def _on_restore_all(self) -> None:
        canvas = self._get_canvas()
        if canvas is None or not hasattr(canvas, "restore_all_hidden_words"):
            return
        if canvas.restore_all_hidden_words() > 0:
            self.refresh_entries()
            self.accept()
