#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: search_overlay.py
ROLE: GUI Component
DESCRIPTION:
GUI component for transcription search and filtering.
"""


from PySide6.QtWidgets import (
    QLabel, QFrame
)

import config
from gui.widgets.buttons import CloseIconButton

# --- INJECTED WIDGET IMPORTS ---
from gui.widgets.labels import QLabel
# -------------------------------

# ==========================================



class SearchOverlayWidget(QFrame):
    def __init__(self, parent_widget, main_window):
        super().__init__(parent_widget)
        self.main_window = main_window
        from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QFrame, QGraphicsOpacityEffect
        from PySide6.QtCore import Qt, QTimer, QSize
        from PySide6.QtGui import QIcon, QPixmap
        
        self.setObjectName("SearchOverlay")
        self.setProperty("expanded", False)
        self.setFixedHeight(config.S(36))
        
        self.setStyleSheet(f"""
            QFrame#SearchOverlay {{
                background-color: transparent;
                border: none;
            }}
            QFrame#SearchContainer {{
                background-color: #252525;
                border: 1px solid #3a3a3a;
                border-radius: {config.S(6)}px;
            }}
            QLineEdit, QLabel, QPushButton {{
                background: transparent;
                border: none;
                color: #dddddd;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
            }}
            QLineEdit {{
                padding: {config.S(4)}px;
            }}
            QLabel {{
                padding-right: {config.S(8)}px;
            }}
            QPushButton {{
                font-weight: bold;
                padding: {config.S(4)}px;
            }}
            QPushButton:hover {{
                color: #ffffff;
                background-color: #333333;
                border-radius: {config.S(4)}px;
            }}
            QPushButton#BtnOpenSearch {{
                border-radius: {config.S(6)}px;
                background-color: transparent;
            }}
            QPushButton#BtnOpenSearch:hover {{
                background-color: #333333;
            }}
        """)
        
        self.opacity_effect = QGraphicsOpacityEffect(self)
        self.opacity_effect.setOpacity(1.0)
        self.setGraphicsEffect(self.opacity_effect)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        
        from gui.utils import get_layout_icon_path, get_vector_icon
        _icon_path = get_layout_icon_path("search.png")
        self.btn_open_search = QPushButton()
        self.btn_open_search.setObjectName("BtnOpenSearch")
        self.btn_open_search.setFixedSize(config.S(36), config.S(36))
        
        pix = QPixmap(_icon_path)
        if not pix.isNull():
            self.btn_open_search.setIcon(QIcon(pix))
        else:
            self.btn_open_search.setIcon(get_vector_icon("search", size=config.S(18), color="#cccccc"))
        self.btn_open_search.setIconSize(QSize(config.S(18), config.S(18)))
            
        self.btn_open_search.setToolTip(self.main_window.txt("search_placeholder"))
        self.btn_open_search.clicked.connect(self.toggle_search)
        
        self.search_container = QFrame()
        self.search_container.setObjectName("SearchContainer")
        self.search_container.setFixedSize(config.S(300), config.S(36))
        search_layout = QHBoxLayout(self.search_container)
        search_layout.setContentsMargins(config.S(8), config.S(6), config.S(8), config.S(6))
        search_layout.setSpacing(config.S(4))
        
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(self.main_window.txt("search_placeholder"))
        
        self.counter_label = QLabel(self.main_window.txt("search_results_counter_empty"))
        
        self.btn_prev = QPushButton()
        self.btn_prev.setIcon(get_vector_icon("chevron_up", size=config.S(12), color="#dddddd"))
        self.btn_prev.setIconSize(QSize(config.S(12), config.S(12)))
        self.btn_prev.setToolTip(self.main_window.txt("search_tooltip_prev"))
        self.btn_prev.setFixedSize(config.S(24), config.S(24))
        
        self.btn_next = QPushButton()
        self.btn_next.setIcon(get_vector_icon("chevron_down", size=config.S(12), color="#dddddd"))
        self.btn_next.setIconSize(QSize(config.S(12), config.S(12)))
        self.btn_next.setToolTip(self.main_window.txt("search_tooltip_next"))
        self.btn_next.setFixedSize(config.S(24), config.S(24))
        
        self.btn_close = CloseIconButton(size=24)
        self.btn_close.setToolTip(self.main_window.txt("search_tooltip_close"))
        self.btn_close.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                border: none;
                padding: 0px;
            }
            QPushButton:hover {
                background-color: #2a2d2e;
                border: none;
            }
            QPushButton:pressed {
                background-color: #1a1a1a;
                border: none;
            }
        """)
        # 20% larger icon
        self.btn_close.setIconSize(QSize(config.S(14), config.S(14)))
        
        search_layout.addWidget(self.search_input)
        search_layout.addWidget(self.counter_label)
        search_layout.addWidget(self.btn_prev)
        search_layout.addWidget(self.btn_next)
        search_layout.addWidget(self.btn_close)
        
        from PySide6.QtWidgets import QScrollArea
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidget(self.search_container)
        self.scroll_area.setWidgetResizable(False)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll_area.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        
        layout.addWidget(self.scroll_area)
        layout.addWidget(self.btn_open_search)
        
        self.scroll_area.hide()
        
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(300)
        self.search_timer.timeout.connect(self._perform_search)
        
        self.search_input.textChanged.connect(self._on_text_changed)
        self.search_input.returnPressed.connect(self._on_enter_pressed)
        self.search_input.installEventFilter(self)
        
        self.btn_prev.clicked.connect(self.prev_match)
        self.btn_next.clicked.connect(self.next_match)
        self.btn_close.clicked.connect(self.close_search)
        
        self.matches = []
        self.current_index = -1
        self._anim = None
        
        if parent_widget:
            parent_widget.installEventFilter(self)
            
        self.show()
        QTimer.singleShot(0, self._reposition)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent, Qt
        if obj == self.parentWidget() and event.type() == QEvent.Resize:
            self._reposition()
        elif obj == self.search_input and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                self.close_search()
                return True
            elif event.key() == Qt.Key_Up:
                self.prev_match()
                return True
            elif event.key() == Qt.Key_Down:
                self.next_match()
                return True
        return super().eventFilter(obj, event)

    def _on_text_changed(self, text):
        if not text.strip():
            self.search_timer.stop()
            self._perform_search()
            return
        self.search_timer.start()

    def _on_enter_pressed(self):
        if self.search_timer.isActive():
            self.search_timer.stop()
            self._perform_search()
        from PySide6.QtGui import QGuiApplication
        mods = QGuiApplication.keyboardModifiers()
        from PySide6.QtCore import Qt
        if mods & Qt.ShiftModifier:
            self.prev_match()
        else:
            self.next_match()

    _CLEAN_WORD_RE = None

    def _perform_search(self):
        query = self.search_input.text().strip()
        self.matches.clear()
        self.current_index = -1
        
        canvas = getattr(self.main_window, 'text_canvas', None)
        if not canvas or getattr(canvas, 'words_data', None) is None:
            self._update_counter()
            return
            
        # Clean flags
        for w in canvas.words_data:
            w.pop('_search_match', None)
            w.pop('_search_active', None)
            
        if not query:
            canvas.update()
            self._update_counter()
            return
            
        import re
        if SearchOverlayWidget._CLEAN_WORD_RE is None:
            SearchOverlayWidget._CLEAN_WORD_RE = re.compile(r'[^\w\s]')
        clean_re = SearchOverlayWidget._CLEAN_WORD_RE
        q_lower = query.lower()
        # Break query into words removing special chars for matching
        q_words = [clean_re.sub('', q) for q in q_lower.split() if q]
        if not q_words:
            # If all were special chars, just use the raw query tokens
            q_words = [q for q in q_lower.split() if q]
            if not q_words:
                canvas.update()
                self._update_counter()
                return
        
        # Build searchable list with per-word cached clean/raw strings
        searchable = []
        for idx, w in enumerate(canvas.words_data):
            if w.get('type') == 'silence' or w.get('_hidden'):
                continue
            d_text = w.get('_display_text', w.get('text', ''))
            if not d_text.strip():
                continue
            if w.get('_search_cached_src') != d_text:
                w['_search_cached_src'] = d_text
                w['_search_clean'] = clean_re.sub('', d_text).lower()
                w['_search_raw'] = d_text.lower()
            searchable.append((idx, w['_search_clean'], w['_search_raw']))
            
        # Sliding window
        q_len = len(q_words)
        for i in range(len(searchable) - q_len + 1):
            match = True
            matched_indices = []
            
            for j in range(q_len):
                idx, clean_text, raw_text = searchable[i + j]
                q_word = q_words[j]
                
                # Full match required for all except the last word
                if j < q_len - 1:
                    # check exact match on clean text or raw text
                    if q_word != clean_text and q_word != raw_text:
                        match = False
                        break
                else:
                    # Last word can be a partial (contains) match
                    if q_word not in clean_text and q_word not in raw_text:
                        match = False
                        break
                        
                matched_indices.append(idx)
                
            if match:
                self.matches.append(matched_indices)
                for idx in matched_indices:
                    canvas.words_data[idx]['_search_match'] = True

        if self.matches:
            self.current_index = 0
            self._apply_active_highlight()
            
        self._update_counter()
        canvas.update()

    def _apply_active_highlight(self):
        canvas = getattr(self.main_window, 'text_canvas', None)
        if not canvas or not getattr(canvas, 'words_data', None): return
        
        for matched_indices in self.matches:
            for idx in matched_indices:
                canvas.words_data[idx].pop('_search_active', None)
            
        if 0 <= self.current_index < len(self.matches):
            active_indices = self.matches[self.current_index]
            for idx in active_indices:
                canvas.words_data[idx]['_search_active'] = True
            
            w = canvas.words_data[active_indices[0]]
            if '_rect' in w:
                rect = w['_rect']
                if hasattr(self.main_window, 'scroll_area'):
                    scroll_area = self.main_window.scroll_area
                    # Podstawowe przesunięcie X jeśli schowane
                    scroll_area.ensureVisible(rect.x(), rect.y(), 50, 50)
                    
                    # Wymuszenie idealnego wyśrodkowania w pionie
                    vp_h = scroll_area.viewport().height()
                    vbar = scroll_area.verticalScrollBar()
                    target_y = rect.center().y()
                    new_val = int(target_y - vp_h / 2)
                    vbar.setValue(max(vbar.minimum(), min(new_val, vbar.maximum())))
                
        canvas.update()

    def _update_counter(self):
        if not self.matches:
            self.counter_label.setText(self.main_window.txt("search_results_counter_empty"))
        else:
            self.counter_label.setText(f"{self.current_index + 1}/{len(self.matches)}")

    def next_match(self):
        if not self.matches: return
        self.current_index = (self.current_index + 1) % len(self.matches)
        self._apply_active_highlight()
        self._update_counter()

    def prev_match(self):
        if not self.matches: return
        self.current_index = (self.current_index - 1) % len(self.matches)
        self._apply_active_highlight()
        self._update_counter()

    def toggle_search(self):
        if self.property("expanded"):
            self.close_search()
        else:
            self.open_search()

    def close_search(self):
        if not self.property("expanded"): return
        self.search_input.clear()
        
        canvas = getattr(self.main_window, 'text_canvas', None)
        if canvas and canvas.words_data:
            for w in canvas.words_data:
                w.pop('_search_match', None)
                w.pop('_search_active', None)
            canvas.update()
            
        self.setProperty("expanded", False)

        from PySide6.QtWidgets import QApplication
        focus_w = QApplication.focusWidget()
        if focus_w is not None and (focus_w is self or self.isAncestorOf(focus_w)):
            focus_w.clearFocus()
            if canvas is not None and canvas.isVisible():
                canvas.setFocus()
        if self.main_window and hasattr(self.main_window, '_update_shortcut_enabled_states'):
            self.main_window._update_shortcut_enabled_states()

        from PySide6.QtCore import QPropertyAnimation, QEasingCurve, QRect
        if getattr(self, '_anim', None) and self._anim.state() == QPropertyAnimation.Running:
            self._anim.stop()

        self._anim = QPropertyAnimation(self, b"geometry")
        self._anim.setDuration(250)
        self._anim.setEasingCurve(QEasingCurve.InOutQuad)
        start_geom = self.geometry()
        self._anim.setStartValue(start_geom)
        
        parent_w = self.parentWidget().width()
        target_w = config.S(36)
        margin = config.S(8)
        target_x = parent_w - target_w - margin
        self._anim.setEndValue(QRect(target_x, start_geom.y(), target_w, target_w))
        
        def on_finished():
            self.scroll_area.hide()
            self.btn_open_search.show()
            self._reposition()
            
        self._anim.finished.connect(on_finished)
        self._anim.start()

    def open_search(self):
        if self.property("expanded"):
            self.search_input.setFocus()
            self.search_input.selectAll()
            return
            
        self.show()
        self.raise_()
            
        self.btn_open_search.hide()
        self.scroll_area.show()
        
        self.setProperty("expanded", True)
        
        from PySide6.QtCore import QPropertyAnimation, QEasingCurve, QRect
        if getattr(self, '_anim', None) and self._anim.state() == QPropertyAnimation.Running:
            self._anim.stop()

        self._anim = QPropertyAnimation(self, b"geometry")
        self._anim.setDuration(300)
        self._anim.setEasingCurve(QEasingCurve.InOutQuad)
        
        start_geom = self.geometry()
        self._anim.setStartValue(start_geom)
        
        parent_w = self.parentWidget().width()
        target_w = min(config.S(300), max(config.S(160), parent_w - config.S(16)))
        margin = config.S(8)
        target_x = parent_w - target_w - margin
        
        self._anim.setEndValue(QRect(target_x, start_geom.y(), target_w, config.S(36)))
        
        def on_finished():
            self.search_input.setFocus()
            self.search_input.selectAll()
            
        self._anim.finished.connect(on_finished)
        self._anim.start()

    def _reposition(self):
        try:
            if not self.parentWidget(): return
            parent_w = self.parentWidget().width()
            margin = config.S(8)
            btn_sz = config.S(36)
            if self.property("expanded"):
                target_w = self.sizeHint().width()
                min_w = config.S(300)
                if target_w < min_w: target_w = min_w
                target_w = min(target_w, max(config.S(160), parent_w - config.S(16)))
                self.setGeometry(parent_w - target_w - margin, margin, target_w, btn_sz)
            else:
                self.setGeometry(parent_w - btn_sz - margin, margin, btn_sz, btn_sz)
        except Exception as e:
            import osdoc
            osdoc.log_error(f"Search positioning error: {str(e)}")


