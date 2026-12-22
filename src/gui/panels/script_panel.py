#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: script_panel.py
ROLE: GUI Activity Panel
DESCRIPTION:
Sidebar activity panel for pasting, importing, and comparing script text with audio transcription.
"""

from PySide6.QtCore import Qt, QVariantAnimation, QEasingCurve
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton, QFrame
)
from PySide6.QtGui import QColor

import config


def create_panel_header(win, title_key: str, desc_key: str, default_title: str = "", default_desc: str = "", show_divider: bool = True) -> QWidget:
    """Create a standardized panel header with title, short description, and optional divider line."""
    from gui.widgets.labels import QLabel
    header = QWidget()
    header.setObjectName("PanelHeaderWidget")
    h_layout = QVBoxLayout(header)
    h_layout.setContentsMargins(0, 0, 0, 0)
    h_layout.setSpacing(config.S(10))

    lbl_title = QLabel(win.txt(title_key, default_title))
    lbl_title.setStyleSheet(f"font-weight: bold; font-size: {config.FS_PX(11)}px; color: #ffffff;")
    h_layout.addWidget(lbl_title)

    lbl_desc = QLabel(win.txt(desc_key, default_desc))
    lbl_desc.setWordWrap(True)
    lbl_desc.setStyleSheet(f"color: #888888; font-size: {config.FS_PX(9.5)}px; line-height: 1.35;")
    h_layout.addWidget(lbl_desc)

    if show_divider:
        div = QFrame()
        div.setFixedHeight(config.S(1))
        div.setStyleSheet("background-color: #383838; margin-top: 6px; margin-bottom: 8px; border: none;")
        h_layout.addWidget(div)

    # Register for global show/hide preference
    if not hasattr(win, '_panel_headers'):
        win._panel_headers = []
    win._panel_headers.append(header)

    # INVARIANT: Never call setVisible(True) on a parentless PanelHeaderWidget before layout attachment (prevents Win11 startup flashes).
    prefs = getattr(win, 'prefs', {}) or {}
    if not bool(prefs.get('show_panel_headers', True)):
        header.hide()

    return header


def wrap_activity_panel(widget: QWidget) -> QFrame:
    """Wrap any panel widget into a styled, vertically scrollable ActivityPanel frame container."""
    from PySide6.QtWidgets import QScrollArea
    container = QFrame()
    container.setObjectName("ActivityPanel")
    container.setAttribute(Qt.WA_StyledBackground, True)

    container.setStyleSheet(f"""
        QFrame#ActivityPanel {{
            background-color: #212121;
            border-radius: 0px;
            margin: 0px;
            border: none;
        }}
        QFrame#ActivityPanel QScrollArea {{
            background-color: transparent;
            border: none;
        }}
        /* Force all generic children to be transparent so the grey shows through */
        QFrame#ActivityPanel QWidget {{
            background-color: transparent;
        }}
        /* Restore specific background for input fields so they don't blend in */
        QFrame#ActivityPanel QTextEdit,
        QFrame#ActivityPanel QDoubleSpinBox,
        QFrame#ActivityPanel QLineEdit {{
            background-color: #1e1e1e;
            border: 1px solid #3a3a3a;
            color: #ffffff;
            font-family: "{config.UI_FONT_NAME}";
            font-size: {config.FS_PX(9.5)}px;
        }}
        QFrame#ActivityPanel QPushButton {{
            background-color: #333333;
            border: 1px solid #454545;
            border-radius: {config.S(4)}px;
            padding: {config.S(5)}px;
            color: #d9d9d9;
            font-family: "{config.UI_FONT_NAME}";
            font-size: {config.FS_PX(9.5)}px;
        }}
        QFrame#ActivityPanel QPushButton:hover {{ background-color: #404040; border-color: #555555; }}
        QFrame#ActivityPanel QPushButton:disabled {{ background-color: #2a2a2a; border-color: #222; color: #555555; }}
    """)
    scroll = QScrollArea(container)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    scroll.setWidget(widget)

    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(scroll)
    container._scroll_area = scroll
    container._content_widget = widget
    return container


def build_script_panel(win) -> QFrame:
    """Build the Script Analysis activity panel and bind widgets to main window."""
    p_script_analysis = QWidget()
    l_script_analysis = QVBoxLayout(p_script_analysis)
    l_script_analysis.setContentsMargins(config.S(15), config.S(15), config.S(15), config.S(15))
    l_script_analysis.setSpacing(config.S(10))
    
    header = create_panel_header(
        win,
        "panel_script_title",
        "panel_script_desc",
        "Script Comparison",
        "Paste or import script text (.docx, .pdf, .txt) to automatically detect off-script words and missing lines.",
        show_divider=False
    )
    l_script_analysis.addWidget(header)

    win.text_script = QTextEdit()
    win.text_script.setAcceptRichText(False)
    win.text_script.setPlaceholderText(win.txt("ph_paste_script_here"))
    l_script_analysis.addWidget(win.text_script)
    
    btn_row_script = QHBoxLayout()
    win.btn_import_script = QPushButton(win.txt("btn_import_script"))
    win.btn_import_script.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_clear_script = QPushButton(win.txt("btn_clear"))
    win.btn_clear_script.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_row_script.addWidget(win.btn_import_script)
    btn_row_script.addWidget(win.btn_clear_script)
    l_script_analysis.addLayout(btn_row_script)
    
    win.btn_analyze_standalone = QPushButton(win.txt("btn_analyze_standalone"))
    win.btn_analyze_standalone.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_analyze_standalone.setFixedHeight(config.S(35))
    win.btn_analyze_standalone.setStyleSheet(f"""
        QPushButton {{ background-color: {config.BTN_BG}; border: 1px solid #111; border-radius: {config.S(4)}px; color: #fff; font-weight: bold; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(10)}px; padding: {config.S(8)}px; }}
        QPushButton:hover {{ background-color: #1ed760; }}
    """)
    l_script_analysis.addWidget(win.btn_analyze_standalone)

    win.btn_analyze_compare = QPushButton(win.txt("btn_analyze_compare"))
    win.btn_analyze_compare.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_analyze_compare.setFixedHeight(config.S(35))
    win.btn_analyze_compare.setStyleSheet(f"""
        QPushButton {{ background-color: {config.BTN_BG}; color: white; font-weight: bold; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(10.5)}px; border: none; border-radius: {config.S(4)}px; padding: {config.S(8)}px; }}
        QPushButton:hover {{ background-color: #1ed760; }}
    """)
    l_script_analysis.addWidget(win.btn_analyze_compare)

    win.btn_side_by_side_compare = QPushButton(win.txt("btn_side_by_side_compare"))
    win.btn_side_by_side_compare.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_side_by_side_compare.setFixedHeight(config.S(32))
    win.btn_side_by_side_compare.setEnabled(False)
    win.btn_side_by_side_compare.setStyleSheet(f"""
        QPushButton {{ background-color: #2d3f35; color: #d9d9d9;
        font-weight: bold; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; border: 1px solid #3d5f4b; border-radius: {config.S(4)}px; padding: {config.S(6)}px; }}
        QPushButton:hover {{ background-color: #36513f; }}
        QPushButton:disabled {{ background-color: #2a2a2a; border-color: #222; color: #555555; }}
    """)
    l_script_analysis.addWidget(win.btn_side_by_side_compare)
    
    # Clean Side-by-Side active state card (shown instead of script controls while SBS is open)
    from PySide6.QtWidgets import QSizePolicy
    from gui.widgets.labels import QLabel
    win.sbs_active_card = QFrame()
    win.sbs_active_card.setObjectName("SbsActiveCard")
    win.sbs_active_card.setAttribute(Qt.WA_StyledBackground, True)
    win.sbs_active_card.setStyleSheet(f"""
        QFrame#SbsActiveCard {{
            background-color: #262b28;
            border: 1px solid #354a3e;
            border-radius: {config.S(6)}px;
        }}
        QFrame#SbsActiveCard QLabel {{
            background: transparent;
            border: none;
        }}
    """)
    sbs_card_lay = QVBoxLayout(win.sbs_active_card)
    sbs_card_lay.setContentsMargins(config.S(12), config.S(12), config.S(12), config.S(12))
    sbs_card_lay.setSpacing(config.S(8))

    lbl_sbs_title = QLabel(win.txt("sbs_active_title", "Side-by-Side View Active"))
    lbl_sbs_title.setWordWrap(True)
    lbl_sbs_title.setStyleSheet(
        f"color: #6fe39c; font-weight: bold; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(10)}px;"
    )
    sbs_card_lay.addWidget(lbl_sbs_title)

    lbl_sbs_desc = QLabel(
        win.txt(
            "sbs_active_desc",
            "Script on the left, your recording on the right. Click any timestamp to jump, or right-click a word to edit.",
        )
    )
    lbl_sbs_desc.setWordWrap(True)
    lbl_sbs_desc.setStyleSheet(
        f"color: #a8b0ab; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9)}px; line-height: 1.35;"
    )
    sbs_card_lay.addWidget(lbl_sbs_desc)
    sbs_card_lay.addSpacing(config.S(4))

    win.btn_exit_sbs_text = QPushButton(win.txt("btn_return_normal", "Return to Normal View"))
    win.btn_exit_sbs_text.setObjectName("BtnExitSbs")
    win.btn_exit_sbs_text.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_exit_sbs_text.setFixedHeight(config.S(34))
    win.btn_exit_sbs_text.setStyleSheet(f"""
        QPushButton#BtnExitSbs {{
            background-color: #2d4236;
            color: #ffffff;
            border: 1px solid #3f6650;
            border-radius: {config.S(4)}px;
            padding: {config.S(6)}px {config.S(10)}px;
            font-weight: bold;
            font-family: '{config.UI_FONT_NAME}';
            font-size: {config.FS_PX(9.5)}px;
        }}
        QPushButton#BtnExitSbs:hover {{
            background-color: #365242;
            border-color: #528468;
        }}
        QPushButton#BtnExitSbs:pressed {{
            background-color: #24362c;
        }}
    """)
    win.btn_exit_sbs_text.clicked.connect(win._exit_side_by_side)
    sbs_card_lay.addWidget(win.btn_exit_sbs_text)
    win.sbs_active_card.hide()
    l_script_analysis.addWidget(win.sbs_active_card)

    # Expanding bottom filler shown ONLY in Side-by-Side mode so sbs_active_card stays pinned cleanly at top
    win._sbs_panel_spacer = QWidget()
    win._sbs_panel_spacer.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
    win._sbs_panel_spacer.hide()
    l_script_analysis.addWidget(win._sbs_panel_spacer)
    
    win._analyze_color_anim = QVariantAnimation(win)
    win._analyze_color_anim.setDuration(250)
    win._analyze_color_anim.setEasingCurve(QEasingCurve.InOutQuad)

    def update_btn_style(color):
        # INVARIANT (Point 9): Preserve font family, scaled font size, hover, and disabled styling
        # across the compare-button color animation.
        hover_bg = "#1ed760" if win.btn_analyze_compare.isEnabled() else color.name()
        style = (
            f"QPushButton {{ background-color: {color.name()}; border: 1px solid #111; "
            f"border-radius: {config.S(4)}px; color: #ffffff; font-weight: bold; "
            f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(10.5)}px; "
            f"padding: {config.S(8)}px; }} "
            f"QPushButton:hover {{ background-color: {hover_bg}; }} "
            f"QPushButton:disabled {{ background-color: #2a2a2a; border-color: #222; color: #555555; }}"
        )
        win.btn_analyze_compare.setStyleSheet(style)
        
    win._analyze_color_anim.valueChanged.connect(update_btn_style)
    
    def update_compare_btn():
        has_text = bool(win.text_script.toPlainText().strip())
        if getattr(win, '_analyze_last_state', None) == has_text:
            return 
        win._analyze_last_state = has_text
        
        win.btn_analyze_compare.setEnabled(has_text)
        win.btn_side_by_side_compare.setEnabled(has_text)
        
        start_color = QColor("#2a2a2a") if has_text else QColor(config.BTN_BG)
        end_color = QColor(config.BTN_BG) if has_text else QColor("#2a2a2a")

        win._analyze_color_anim.stop()
        win._analyze_color_anim.setStartValue(start_color)
        win._analyze_color_anim.setEndValue(end_color)
        win._analyze_color_anim.start()
        
    win._update_compare_btn = update_compare_btn
    win.text_script.textChanged.connect(win._update_compare_btn)
    win._update_compare_btn()

    return wrap_activity_panel(p_script_analysis)
