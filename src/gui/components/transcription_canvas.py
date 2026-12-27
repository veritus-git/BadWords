#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: transcription_canvas.py
ROLE: GUI Component
DESCRIPTION:
Main canvas displaying analyzed word segments.
"""


import copy
import time
from PySide6.QtWidgets import (
    QWidget, QLineEdit, QMenu, QApplication
)
from PySide6.QtCore import (
    Qt, QRect, QRectF, QTimer
)
from PySide6.QtGui import (
    QColor, QPen, QBrush, QPainter
)

import config

# --- INJECTED WIDGET IMPORTS ---
# -------------------------------


def merge_manual_marks_into_words(source_words: list, target_words: list, layer_fn=None) -> int:
    """Preserves manual user markings made during live streaming when target_words replaces them."""
    if not source_words or not target_words:
        return 0

    from collections import deque

    exact_buckets = {}
    fuzzy_buckets = {}
    for sw in source_words:
        if not isinstance(sw, dict) or sw.get('type') == 'silence':
            continue
        has_user_edit = bool(
            sw.get('overlay_suppressed')
            or sw.get('manual_status') is not None
            or (sw.get('selected') and not sw.get('is_filler') and not sw.get('is_auto'))
        )
        if not has_user_edit:
            continue
        raw_txt = str(sw.get('text', '')).strip().lower()
        try:
            s_val = float(sw.get('start', -1.0))
            e_val = float(sw.get('end', -1.0))
        except Exception:
            s_val, e_val = -1.0, -1.0
        ex_key = (round(s_val, 2), round(e_val, 2), raw_txt)
        exact_buckets.setdefault(ex_key, deque()).append(sw)
        fz_key = (round(s_val, 1), raw_txt.strip('.,!?;:"\' '))
        fuzzy_buckets.setdefault(fz_key, deque()).append(sw)

    if not exact_buckets:
        return 0

    merged_count = 0
    for tw in target_words:
        if not isinstance(tw, dict) or tw.get('type') == 'silence':
            continue
        raw_txt = str(tw.get('text', '')).strip().lower()
        try:
            s_val = float(tw.get('start', -1.0))
            e_val = float(tw.get('end', -1.0))
        except Exception:
            s_val, e_val = -1.0, -1.0

        ex_key = (round(s_val, 2), round(e_val, 2), raw_txt)
        src = None
        q = exact_buckets.get(ex_key)
        if q:
            src = q.popleft()
        else:
            fz_key = (round(s_val, 1), raw_txt.strip('.,!?;:"\' '))
            fq = fuzzy_buckets.get(fz_key)
            if fq:
                src = fq.popleft()

        if src is None:
            continue

        tw['manual_status'] = src.get('manual_status')
        tw['selected'] = bool(src.get('selected', False))
        tw['status'] = src.get('status')
        if 'is_auto' in src:
            tw['is_auto'] = src.get('is_auto')
        if src.get('overlay_suppressed'):
            tw['overlay_suppressed'] = True
        if callable(layer_fn):
            layer_fn(tw)
        merged_count += 1

    return merged_count


class _InlineWordEdit(QLineEdit):
    """Frameless compact inline editor that cancels cleanly on Escape."""
    def __init__(self, canvas: "TranscriptionCanvas"):
        super().__init__(canvas)
        self._canvas = canvas

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._canvas._close_inline_editor(commit=False)
            self._canvas.setFocus()
            event.accept()
            return
        super().keyPressEvent(event)


class TranscriptionCanvas(QWidget):
    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.words_data = []
        self.setCursor(Qt.ArrowCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._last_dragged_id = -1
        # Eliminate system background erase and double-buffering compositing stalls on X11/Linux
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)

        # --- SELECTION & MARKING STATE (Rubberband / Marquee box + Brush + Notepad Text Select) ---
        self._is_box_selecting = False
        self._selection_start_pos = None
        self._selection_current_pos = None
        self._active_box_btn = None
        self._is_painting = False
        self._active_paint_btn = None
        self._is_text_selecting = False
        self._active_text_btn = None
        self._text_selection_start_word_id = None
        self._text_selection_current_word_id = None
        self._current_undo_action = None
        self._inline_container = None
        self._inline_editor = None
        self._inline_edit_word = None
        self._inline_committing = False
        self._located_word_id = None
        self._located_timer = QTimer(self)
        self._located_timer.setSingleShot(True)
        self._located_timer.setInterval(1800)
        self._located_timer.timeout.connect(self._clear_located_word_highlight)
        self.manual_edits = {}

        # --- VIEWPORT CULLING: cache visible_words so paintEvent never recomputes it ---
        self._cached_visible_words = []

        # word id -> 'cut' (next Assemble drops it) or 'jump' (a pause before it is cut out)
        self._cut_preview = {}

        # --- Cached fonts, metrics and preferences to eliminate disk I/O in paint/layout ---
        self._cached_prefs = {}
        self._cached_editor_font = None
        self._cached_bold_font = None
        self._cached_metrics = None
        self._cached_ts_font = None
        self._cached_ts_metrics = None
        self._cached_space_w = 0
        self._cached_line_height = 0

        # --- STREAMED CHUNK TRANSCRIPTION ENGINE (High-Performance Incremental LLM-style) ---
        self._is_streaming = False
        self._target_streamed_words = []
        self._stream_timer = QTimer(self)
        self._stream_timer.setInterval(33)  # Calm ~30 FPS pacing
        self._stream_timer.timeout.connect(self._process_streaming_tick)

    def _get_font_and_metrics(self):
        """Returns cached QFont, QFontMetrics, and layout metrics without reading disk."""
        if self._cached_editor_font is None or self._cached_metrics is None or getattr(self, '_cached_prefs', None) is None:
            engine = getattr(self.main_window, 'engine', None)
            prefs = engine.load_preferences() if engine and hasattr(engine, 'load_preferences') else {}
            self._cached_prefs = prefs
            pref_family = prefs.get('editor_font_family', config.UI_FONT_NAME)
            try:
                pref_size_pt = float(prefs.get('editor_font_size', 12))
            except Exception:
                pref_size_pt = 12.0
            try:
                pref_lh = config.S(float(prefs.get('editor_line_height', 7)))
            except Exception:
                pref_lh = config.S(7)

            from PySide6.QtGui import QFontMetrics
            self._cached_editor_font = config.make_font(pref_family, pref_size_pt)
            self._cached_bold_font = config.make_font(pref_family, pref_size_pt, bold=True)
            self._cached_metrics = QFontMetrics(self._cached_editor_font)
            self._cached_ts_font = config.make_font(config.UI_FONT_NAME, max(8.0, pref_size_pt - 2.0))
            self._cached_ts_metrics = QFontMetrics(self._cached_ts_font)
            self._cached_space_w = self._cached_metrics.horizontalAdvance(" ") + config.S(2)
            self._cached_line_height = self._cached_metrics.height() + pref_lh
        return (
            self._cached_prefs,
            self._cached_editor_font,
            self._cached_metrics,
            self._cached_ts_font,
            self._cached_ts_metrics,
            self._cached_space_w,
            self._cached_line_height
        )

    def invalidate_font_cache(self):
        """Invalidates font metrics when preferences change."""
        self._cached_prefs = None
        self._cached_editor_font = None
        self._cached_bold_font = None
        self._cached_metrics = None
        self._cached_ts_font = None
        self._cached_ts_metrics = None
        if hasattr(self, 'words_data') and self.words_data:
            for w in self.words_data:
                w.pop('_calc_w', None)
                w.pop('_ts_calc_w', None)
                w.pop('_ts_text', None)
                w.pop('_ts_rect', None)

    def prepare_for_streaming(self):
        """Prepares canvas for real-time streaming chunks."""
        if hasattr(self, '_stream_timer') and self._stream_timer.isActive():
            self._stream_timer.stop()
        self._target_streamed_words = []
        self._fading_tokens = []
        self.words_data = []
        self._cached_visible_words = []
        self._is_streaming = True
        self._follow_tail_scroll = False
        self._last_dragged_id = -1
        self.setMinimumHeight(config.S(400))

        # Hook scrollbar to track if user explicitly scrolled to the bottom
        scroll = getattr(self.main_window, 'scroll_area', None)
        if scroll and not getattr(self, '_scroll_signals_bound', False):
            vbar = scroll.verticalScrollBar()
            vbar.valueChanged.connect(self._on_vbar_value_changed)
            vbar.rangeChanged.connect(self._on_vbar_range_changed)
            self._scroll_signals_bound = True

        self.update()

    def _on_vbar_value_changed(self, value):
        if not getattr(self, '_is_streaming', False):
            return
        scroll = getattr(self.main_window, 'scroll_area', None)
        if not scroll:
            return
        vbar = scroll.verticalScrollBar()
        # If user scrolled to the very bottom (within 15px of max), latch follow-scroll
        if vbar.maximum() > 0 and value >= vbar.maximum() - 15:
            self._follow_tail_scroll = True
        elif value < vbar.maximum() - 35:
            # User scrolled up away from bottom, pause follow-scroll
            self._follow_tail_scroll = False

    def _on_vbar_range_changed(self, min_val, max_val):
        if getattr(self, '_is_streaming', False) and getattr(self, '_follow_tail_scroll', False):
            scroll = getattr(self.main_window, 'scroll_area', None)
            if scroll:
                scroll.verticalScrollBar().setValue(max_val)

    def load_streamed_words(self, words_data: list):
        """Receives new chunk data from background thread and displays it immediately without UI lag."""
        if not words_data:
            return
        self._is_streaming = True
        self._target_streamed_words = words_data
        self._process_streaming_tick()

    def append_chunk_stream(self, chunk_payload: dict):
        """Streams chunk words. If words list provided, uses load_streamed_words."""
        words = chunk_payload.get("words", [])
        if words:
            self.load_streamed_words(words)

    def _process_streaming_tick(self):
        """Incrementally reveals and lays out tokens immediately with zero lag."""
        target_words = getattr(self, '_target_streamed_words', [])
        target_len = len(target_words)
        curr_len = len(self.words_data) if hasattr(self, 'words_data') else 0

        # Check for tail divergence (if Whisper adjusted the last sentence boundary)
        rewind_idx = curr_len
        for check_idx in range(max(0, curr_len - 6), curr_len):
            if check_idx < target_len:
                tw = target_words[check_idx]
                cw = self.words_data[check_idx]
                user_touched = bool(
                    cw.get('overlay_suppressed')
                    or cw.get('manual_status') is not None
                    or cw.get('selected')
                )
                status_diff = False if user_touched else (tw.get('status') != cw.get('status'))
                if (tw.get('text') != cw.get('text') or
                    status_diff or
                    tw.get('is_segment_start') != cw.get('is_segment_start')):
                    rewind_idx = check_idx
                    break

        rewound_words = []
        if rewind_idx < curr_len:
            rewound_words = list(self.words_data[rewind_idx:])
            self.words_data = self.words_data[:rewind_idx]
            curr_len = rewind_idx

        if curr_len >= target_len:
            return

        tokens_to_add = target_words[curr_len:target_len]
        if not tokens_to_add:
            return
        if rewound_words:
            merge_manual_marks_into_words(
                rewound_words,
                tokens_to_add,
                layer_fn=getattr(self.main_window, '_calculate_visual_layer', None),
            )

        # Layout new tokens
        prefs, active_font, metrics, ts_font, ts_metrics, space_w, line_height = self._get_font_and_metrics()
        max_w = self.width() - 40
        view_mode = prefs.get('view_mode', 'segmented')
        precise_ts = prefs.get('timestamp_precise', config.DEFAULT_SETTINGS['timestamp_precise'])

        # Start cursor from the previous token if exists
        if curr_len > 0 and '_rect' in self.words_data[-1]:
            prev_rect = self.words_data[-1]['_rect']
            cx = prev_rect.right() + space_w + 1
            cy = prev_rect.top()
        else:
            cx = 20
            cy = 20

        dirty_rects = []

        for w in tokens_to_add:
            # Clean previous markers
            w.pop('_ts_rect', None)
            w.pop('_ts_text', None)
            w.pop('_ts_calc_w', None)
            w.pop('_separator_y', None)

            # Segment boundary / paragraph start
            if view_mode == 'segmented' and w.get('is_segment_start'):
                if cx > 20:
                    cy += line_height
                if cy > 20:
                    w['_separator_y'] = cy + 10
                    dirty_rects.append(QRect(0, cy + 8, self.width(), 6))
                    cy += 20
                cx = 20

                # Formatted timestamp
                secs = w.get('start', 0)
                if precise_ts:
                    total_ms = int(round(max(0.0, float(secs)) * 1000))
                    m = total_ms // 60000
                    s = (total_ms % 60000) // 1000
                    ms = total_ms % 1000
                    ts_text = f"[{m:02d}:{s:02d}.{ms:03d}]"
                else:
                    total_s = int(round(max(0.0, float(secs))))
                    m = total_s // 60
                    s = total_s % 60
                    ts_text = f"[{m:02d}:{s:02d}]"

                w['_ts_text'] = ts_text
                ts_w = w.get('_ts_calc_w')
                if ts_w is None:
                    ts_w = ts_metrics.horizontalAdvance(ts_text)
                    w['_ts_calc_w'] = ts_w

                pad_x = config.S(20)
                max_w_stream = self.width() - config.S(40)
                rect_h = metrics.height() + config.S(4)
                w['_ts_rect'] = QRect(cx, cy, ts_w, rect_h)
                dirty_rects.append(w['_ts_rect'])
                cx += ts_w + space_w + config.S(5)

            # Word text & width
            is_inaudible = w.get('is_inaudible') or w.get('type') == 'inaudible'
            raw_text = "(...)" if is_inaudible else w.get('text', '')
            w['_display_text'] = raw_text
            word_w = w.get('_calc_w')
            if word_w is None:
                word_w = metrics.horizontalAdvance(raw_text)
                w['_calc_w'] = word_w

            pad_x = config.S(20)
            max_w_stream = self.width() - config.S(40)
            rect_h = metrics.height() + config.S(4)
            if cx + word_w > max_w_stream and cx > pad_x:
                cx = pad_x
                cy += line_height

            w['_rect'] = QRect(cx, cy, word_w, rect_h)
            dirty_rects.append(w['_rect'])
            cx += word_w + space_w

            self.words_data.append(w)

        self._cached_visible_words = self.words_data

        # Height expansion buffer: only update minimum height when needed, with scaled headroom
        needed_h = cy + line_height + config.S(40)
        if needed_h > self.minimumHeight():
            self.setMinimumHeight(needed_h + config.S(250))
            if getattr(self, '_follow_tail_scroll', False):
                scroll = getattr(self.main_window, 'scroll_area', None)
                if scroll:
                    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())

        # Repaint dirty region covering both new tokens and separator lines
        if dirty_rects:
            top_y = min(r.top() for r in dirty_rects) - 4
            bot_y = max(r.bottom() for r in dirty_rects) + 4
            dirty_rect = QRect(0, max(0, top_y), self.width(), (bot_y - top_y) + 8)
            self.update(dirty_rect)

    def finalize_streaming(self, final_words_data=None):
        """Flushes the stream queue and sets canonical finalized data."""
        if hasattr(self, '_stream_timer') and self._stream_timer.isActive():
            self._stream_timer.stop()
        self._is_streaming = False
        self._follow_tail_scroll = False
        self._fading_tokens = []
        self._current_fade_dur = 0.0

        scroll = getattr(self.main_window, 'scroll_area', None)
        vbar = scroll.verticalScrollBar() if scroll else None
        old_scroll_val = vbar.value() if vbar else 0

        if final_words_data is not None:
            self.words_data = final_words_data
        elif hasattr(self, '_target_streamed_words') and self._target_streamed_words:
            self.words_data = self._target_streamed_words
        self._target_streamed_words = []

        if hasattr(self, 'words_data'):
            for w in self.words_data:
                w.pop('_stream_reveal_time', None)

        self._calculate_layout()

        if vbar:
            vbar.setValue(old_scroll_val)

        if hasattr(self.main_window, '_refresh_cut_preview'):
            self.main_window._refresh_cut_preview()

        self.update()

    def recalculate_layout(self):
        """Public alias that clears stale text measurements and recalculates word pill layout."""
        for w in (self.words_data or []):
            if isinstance(w, dict):
                w.pop('_display_text', None)
                w.pop('_calc_w', None)
        self._calculate_layout()

    def load_data(self, words_data, *, refresh_preview: bool = True):
        self._close_inline_editor(commit=False)
        if hasattr(self, '_stream_timer') and self._stream_timer.isActive():
            self._stream_timer.stop()
        self._stream_token_queue = []
        self._fading_tokens = []
        self._is_streaming = False
        self._follow_tail_scroll = False

        scroll = getattr(self.main_window, 'scroll_area', None)
        vbar = scroll.verticalScrollBar() if scroll else None
        old_scroll_val = vbar.value() if vbar else 0

        self.words_data = words_data
        if hasattr(self, 'words_data'):
            for w in self.words_data:
                w.pop('_stream_reveal_time', None)

        self._calculate_layout()

        if vbar:
            vbar.setValue(old_scroll_val)

        if refresh_preview and hasattr(self.main_window, '_refresh_cut_preview'):
            self.main_window._refresh_cut_preview()

        self.update()

    def set_cut_preview(self, preview):
        """preview: {word id: 'cut' | 'jump'} from the current cut settings."""
        if preview != self._cut_preview:
            self._cut_preview = preview
            self.update()

    def _get_visible_words(self):
        """Returns a filtered list of only the words that should physically render.
        STAGE 9: Consecutive inaudible tokens are deduplicated in the view layer —
        only the first (...) of a run is shown; data remains intact in memory.
        Result is cached in self._cached_visible_words — do NOT call this inside paintEvent.
        """
        if not self.words_data: return []
        
        vis = []
        previous_was_inaudible = False
        force_segment_start = False

        for w in self.words_data:
            if w.get('type') == 'silence':
                continue
                
            if w.get('is_hidden_start') and not getattr(self.main_window, 'show_hidden_start', False):
                if w.get('is_segment_start'):
                    force_segment_start = True
                continue
                
            is_inaudible = w.get('is_inaudible') or w.get('type') == 'inaudible'

            if is_inaudible:
                # Hide if the user toggled inaudible off
                if hasattr(self.main_window, 'tgl_show_inaudible') and not self.main_window.tgl_show_inaudible.isChecked():
                    if w.get('is_segment_start'):
                        force_segment_start = True
                    previous_was_inaudible = True
                    continue
                # STAGE 9: Skip consecutive (...) clutter — show only the first of a run
                if previous_was_inaudible:
                    continue
                previous_was_inaudible = True
            else:
                previous_was_inaudible = False

            if force_segment_start:
                w_copy = w.copy()
                w_copy['is_segment_start'] = True
                vis.append(w_copy)
                force_segment_start = False
            else:
                vis.append(w)
        return vis

    def _get_clip_rect(self):
        """Returns the QRect of the currently visible viewport area in canvas coordinates,
        expanded by a generous vertical buffer so words near the edge are never clipped.
        Falls back to the full canvas rect when no parent scroll area is found."""
        try:
            scroll = getattr(self.main_window, 'scroll_area', None)
            if scroll is not None:
                vbar = scroll.verticalScrollBar()
                hbar = scroll.horizontalScrollBar()
                y_off = vbar.value()
                x_off = hbar.value()
                vp = scroll.viewport()
                vp_h = vp.height()
                vp_w = vp.width()
                # 400px vertical buffer — ensures words on partially-visible lines render correctly
                BUFFER = 400
                return QRect(x_off, max(0, y_off - BUFFER), vp_w, vp_h + BUFFER * 2)
        except Exception:
            pass
        return self.rect()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Prevent infinite layout loops: only recalculate when width changes
        if not event.oldSize().isValid() or event.oldSize().width() != event.size().width():
            self._calculate_layout()

    def _calculate_layout(self):
        self._close_inline_editor(commit=False)
        if not hasattr(self, 'words_data') or not self.words_data:
            self._cached_visible_words = []
            return
            
        # Clean up leftover artifacts from previous layout passes
        words_to_clean = []
        if hasattr(self, 'words_data') and self.words_data:
            words_to_clean.extend(self.words_data)
        if hasattr(self, '_cached_visible_words') and self._cached_visible_words:
            # We don't use set() since dicts are unhashable, just iterate all.
            words_to_clean.extend(self._cached_visible_words)
            
        for w in words_to_clean:
            w.pop('_ts_rect', None)
            w.pop('_ts_text', None)
            w.pop('_ts_calc_w', None)
            w.pop('_separator_y', None)

        from PySide6.QtGui import QFontMetrics, QFont
        from PySide6.QtCore import QRect
        
        prefs, active_font, metrics, ts_font, ts_metrics, space_w, line_height = self._get_font_and_metrics()
        view_mode = prefs.get('view_mode', 'segmented')
        
        is_rtl = False
        lang_pref = prefs.get('lang', 'Auto')
        
        rtl_codes = getattr(config, 'RTL_LANGUAGES', {'ar', 'he', 'fa', 'ur', 'yi', 'ps', 'sd'})
        rtl_english_names = {'arabic', 'hebrew', 'persian', 'urdu', 'yiddish', 'pashto', 'sindhi'}
        rtl_native_names = {config.SUPPORTED_LANGUAGES.get(code, code) for code in rtl_codes}
        
        if isinstance(lang_pref, str) and lang_pref.lower() != 'auto':
            if lang_pref in rtl_native_names or lang_pref.lower() in rtl_codes or lang_pref.lower() in rtl_english_names:
                is_rtl = True
        elif self.words_data:
            meta_lang = self.words_data[0].get('meta_language')
            if isinstance(meta_lang, str) and (meta_lang.lower() in rtl_codes or meta_lang.lower() in rtl_english_names):
                is_rtl = True
        margin_x = config.S(20)
        half_margin = config.S(10)
        line_vpad = config.S(4)
        ts_extra_gap = config.S(5)
        max_w = self.width() - config.S(40)
        x = max_w if is_rtl else margin_x
        y = margin_x
        
        is_sbs = getattr(self, 'is_sbs_mode', False)
        
        if is_sbs and hasattr(self, 'sbs_rows'):
            # 0. CLEANUP (usuwamy śmieci z normalnego widoku, które powodowały problemy z separatorami)
            for w in self.words_data:
                for key in ['_rect', '_ts_rect', '_display_text', '_ts_text', '_ts_calc_w', '_separator_y']:
                    w.pop(key, None)
                    
            visible_words = []
            right_start_x = self.width() // 2 + half_margin
            max_w = self.width() - margin_x
            
            # Estimate timestamp width for consistent left-column alignment
            sample_ts = "[00:00.000]" if prefs.get('timestamp_precise', config.DEFAULT_SETTINGS['timestamp_precise']) else "[00:00]"
            ts_base_w = ts_metrics.horizontalAdvance(sample_ts)
            default_script_start_x = margin_x + ts_base_w + half_margin
            default_script_w = (self.width() // 2 - margin_x) - default_script_start_x

            cue_font = QFont(active_font)
            cue_font.setItalic(True)
            cue_metrics = QFontMetrics(cue_font)
            
            show_inaudible = True
            if hasattr(self.main_window, 'tgl_show_inaudible'):
                show_inaudible = self.main_window.tgl_show_inaudible.isChecked()

            for idx, row in enumerate(self.sbs_rows):
                script_text = row.get("script_text", "")
                
                raw_trans_toks = row.get("transcript_tokens", [])
                
                # INVARIANT (Point 9, Decision 3A): Filter inaudible tokens non-destructively
                # during layout (never mutating row['transcript_tokens']) so toggling
                # 'Show inaudible fragments' OFF and back ON restores (...) reliably.
                if not show_inaudible:
                    trans_toks = [
                        tok for tok in raw_trans_toks
                        if not (
                            tok.get("is_inaudible")
                            or tok.get("original_word", {}).get('is_inaudible')
                            or tok.get("original_word", {}).get('type') == 'inaudible'
                        )
                    ]
                else:
                    trans_toks = raw_trans_toks
                    
                if not script_text.strip() and not trans_toks:
                    continue
                
                is_interruption = row.get("_is_interruption", False)
                
                # Separator line between rows
                if y > margin_x:
                    if is_interruption:
                        y += half_margin
                    else:
                        y += margin_x
                        # Store separator on a virtual dictionary to avoid tainting real words
                        sep_marker = {'_separator_y': y - half_margin}
                        visible_words.append(sep_marker)
                            
                row_start_y = y
                x = max_w if is_rtl else right_start_x
                
                # Script editor position defaults
                script_start_x = default_script_start_x
                script_w = default_script_w
                
                if trans_toks:
                    secs = trans_toks[0].get('start', 0)
                    if prefs.get('timestamp_precise', config.DEFAULT_SETTINGS['timestamp_precise']):
                        total_ms = int(round(max(0.0, float(secs)) * 1000))
                        m = total_ms // 60000
                        s = (total_ms % 60000) // 1000
                        ms = total_ms % 1000
                        ts_text = f"[{m:02d}:{s:02d}.{ms:03d}]"
                    else:
                        total_s = int(round(max(0.0, float(secs))))
                        m = total_s // 60
                        s = total_s % 60
                        ts_text = f"[{m:02d}:{s:02d}]"
                        
                    w_ts = trans_toks[0].get("original_word")
                    if w_ts:
                        w_ts['_ts_text'] = f"\u202A\u2068{ts_text}\u2069\u202C" if is_rtl else ts_text
                        ts_w = ts_metrics.horizontalAdvance(w_ts['_ts_text'])
                        
                        # Timestamp on the far left
                        w_ts['_ts_rect'] = QRect(margin_x, y, ts_w, metrics.height() + line_vpad)
                        script_start_x = margin_x + ts_w + half_margin
                        script_w = (self.width() // 2 - margin_x) - script_start_x

                prev_status = None
                force_newline = False
                
                for tok in trans_toks:
                    w = tok.get("original_word")
                    if not w: continue
                    
                    curr_status = w.get("status")
                    
                    # Smart line break for repeat runs
                    is_line_started = (x < max_w) if is_rtl else (x > right_start_x)
                    if curr_status == "repeat" and prev_status != "repeat" and is_line_started:
                        x = max_w if is_rtl else right_start_x
                        y += line_height
                    elif prev_status == "repeat" and curr_status != "repeat" and is_line_started:
                        x = max_w if is_rtl else right_start_x
                        y += line_height
                    elif prev_status == "repeat" and curr_status == "repeat" and force_newline and is_line_started:
                        x = max_w if is_rtl else right_start_x
                        y += line_height
                    
                    is_inaudible = w.get('is_inaudible') or w.get('type') == 'inaudible'
                    raw_text = "(...)" if is_inaudible else w.get('text', '')
                    display_text = f"\u202B\u2068{raw_text}\u2069\u202C" if is_rtl else raw_text
                    w['_display_text'] = display_text
                    word_w = metrics.horizontalAdvance(display_text)
                    
                    if is_rtl:
                        if x - word_w < right_start_x and x < max_w:
                            x = max_w
                            y += line_height
                        x -= word_w
                        w['_rect'] = QRect(x, y, word_w, metrics.height() + line_vpad)
                        x -= space_w
                    else:
                        if x + word_w > max_w and x > right_start_x:
                            x = right_start_x
                            y += line_height
                        w['_rect'] = QRect(x, y, word_w, metrics.height() + line_vpad)
                        x += word_w + space_w
                        
                    visible_words.append(w)
                    
                    if curr_status == "repeat" and raw_text.endswith((".", "?", "!", "...")):
                        force_newline = True
                    else:
                        force_newline = False
                        
                    prev_status = curr_status
                    
                # Transcript content height
                transcript_h = (y + line_height) - row_start_y
                
                script_kind = row.get("script_kind")
                script_y = row_start_y
                sx = script_start_x
                # INVARIANT (Point 9): Wrap left script column to actual remaining width `script_w`
                # (never `default_script_w`) so precise/long timestamps never push text across the center divider.
                effective_script_w = max(config.S(40), script_w)
                
                script_words = script_text.split()
                # INVARIANT (Compare v2.5, Decision 2A): Track inline `[...]` director cues
                # (e.g. `[B-ROLL: ...]`, `[PAUZA 2s]`) so they render muted grey italic in Side-by-Side
                # without yellow missing highlights, while keeping spoken words bright.
                in_cue_bracket = False
                for w_text in script_words:
                    starts_cue = ("[" in w_text)
                    ends_cue = ("]" in w_text)
                    is_cue_word = (script_kind == "director_note") or in_cue_bracket or starts_cue
                    if starts_cue and not ends_cue:
                        in_cue_bracket = True
                    elif ends_cue:
                        in_cue_bracket = False

                    if is_cue_word:
                        # Measure with italic metrics + small side overhang padding so slanted glyphs never clip
                        w_w = max(cue_metrics.horizontalAdvance(w_text), cue_metrics.boundingRect(w_text).width()) + config.S(4)
                    else:
                        w_w = metrics.horizontalAdvance(w_text)
                    if sx + w_w > script_start_x + effective_script_w and sx > script_start_x:
                        sx = script_start_x
                        script_y += line_height
                        
                    visible_words.append({
                        'text': w_text,
                        '_display_text': w_text,
                        '_rect': QRect(sx, script_y, w_w, metrics.height() + line_vpad),
                        'is_script_word': True,
                        'script_kind': "director_note" if is_cue_word else script_kind
                    })
                    sx += w_w + space_w
                    
                if script_words:
                    script_y += line_height
                
                script_h = script_y - row_start_y
                row_h = max(transcript_h, script_h, line_height)
                
                if script_kind in ("missing", "improv_gap"):
                    bg_rect = QRect(script_start_x - half_margin, row_start_y, effective_script_w + margin_x, row_h)
                    visible_words.insert(0, {
                        'is_script_bg': True,
                        'script_kind': script_kind,
                        '_rect': bg_rect
                    })
                    
                    if script_kind == "missing":
                        placeholder = self.main_window.txt("sbs_skipped")
                        pw = metrics.horizontalAdvance(placeholder)
                        rx = right_start_x
                        if is_rtl: rx = max_w - pw
                        visible_words.append({
                            'text': placeholder,
                            '_display_text': placeholder,
                            '_rect': QRect(rx, row_start_y + (row_h - metrics.height()) // 2, pw, metrics.height() + line_vpad),
                            'is_script_placeholder': True,
                            'script_kind': "improv_gap"  # use same styling as improv gap (italic, gray)
                        })
                
                y = row_start_y + row_h

            self._cached_visible_words = visible_words
            self.setMinimumHeight(y + line_height + config.S(40))
            return
            
        # Hide editors if returning to normal view
        if hasattr(self, 'sbs_editors'):
            for ed in self.sbs_editors:
                ed.hide()
        
        # Rebuild the cached list once — paintEvent reads it directly, never recomputes
        visible_words = self._get_visible_words()
        self._cached_visible_words = visible_words
        
        for w in visible_words:
            # Clean previous iteration markers
            w.pop('_ts_rect', None)
            w.pop('_ts_text', None)
            w.pop('_ts_calc_w', None)
            w.pop('_separator_y', None)
            
            # Paragraph formatting based on Engine's Chunking
            if view_mode == 'segmented' and w.get('is_segment_start'):
                has_advanced = (x < max_w) if is_rtl else (x > margin_x)
                if has_advanced: 
                    y += line_height
                if y > margin_x: 
                    w['_separator_y'] = y + half_margin
                    y += margin_x
                x = max_w if is_rtl else margin_x
                
                # Generate Timestamp — format depends on 'timestamp_precise' setting
                secs = w.get('start', 0)
                if prefs.get('timestamp_precise', config.DEFAULT_SETTINGS['timestamp_precise']):
                    total_ms = int(round(max(0.0, float(secs)) * 1000))
                    m = total_ms // 60000
                    s = (total_ms % 60000) // 1000
                    ms = total_ms % 1000
                    ts_text = f"[{m:02d}:{s:02d}.{ms:03d}]"
                else:
                    total_s = int(round(max(0.0, float(secs))))
                    m = total_s // 60
                    s = total_s % 60
                    ts_text = f"[{m:02d}:{s:02d}]"
                
                # Ensure timestamps stay isolated as LTR natively, using LTR Embedding, if in RTL mode.
                w['_ts_text'] = f"\u202A\u2068{ts_text}\u2069\u202C" if is_rtl else ts_text
                ts_w = w.get('_ts_calc_w')
                if ts_w is None:
                    ts_w = ts_metrics.horizontalAdvance(w['_ts_text'])
                    w['_ts_calc_w'] = ts_w
                
                if is_rtl:
                    x -= ts_w
                    w['_ts_rect'] = QRect(x, y, ts_w, metrics.height() + line_vpad)
                    x -= (space_w + ts_extra_gap)
                else:
                    w['_ts_rect'] = QRect(x, y, ts_w, metrics.height() + line_vpad)
                    x += ts_w + space_w + ts_extra_gap
            
            # Standard word layout
            is_inaudible = w.get('is_inaudible') or w.get('type') == 'inaudible'
            raw_text = "(...)" if is_inaudible else w.get('text', '')
            
            # Use BiDirectional formatting to perfectly resolve neutral chars (e.g. dots, numbers) in RTL.
            display_text = w.get('_display_text')
            if display_text is None:
                display_text = f"\u202B\u2068{raw_text}\u2069\u202C" if is_rtl else raw_text
                w['_display_text'] = display_text
            
            word_w = w.get('_calc_w')
            if word_w is None:
                word_w = metrics.horizontalAdvance(display_text)
                w['_calc_w'] = word_w
            
            if is_rtl:
                if x - word_w < margin_x and x < max_w:
                    x = max_w
                    y += line_height
                x -= word_w
                w['_rect'] = QRect(x, y, word_w, metrics.height() + line_vpad)
                x -= space_w
            else:
                if x + word_w > max_w and x > margin_x:
                    x = margin_x
                    y += line_height
                w['_rect'] = QRect(x, y, word_w, metrics.height() + line_vpad)
                x += word_w + space_w
            
        self.setMinimumHeight(y + line_height + config.S(40))



    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QColor, QFont, QPen
        from PySide6.QtCore import QRectF, Qt
        
        prefs, active_font, metrics, ts_font, ts_metrics, space_w, line_height = self._get_font_and_metrics()
        now = time.time()
        fade_duration = getattr(self, '_current_fade_dur', 0.16)
        
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        
        color_map = {
            'bad': (QColor(config.WORD_BAD_BG), QColor(config.WORD_BAD_FG)),
            'repeat': (QColor(config.WORD_REPEAT_BG), QColor(config.WORD_REPEAT_FG)),
            'typo': (QColor(config.WORD_TYPO_BG), QColor(config.WORD_TYPO_FG)),
            'inaudible': (QColor(config.WORD_INAUDIBLE_BG), QColor(config.WORD_INAUDIBLE_FG))
        }
        
        cut_preview = self._cut_preview

        def get_status(w):
            s = w.get('status')
            if s == 'inaudible' and hasattr(self.main_window, 'tgl_mark_inaudible') and not self.main_window.tgl_mark_inaudible.isChecked():
                if w.get('manual_status') != 'inaudible' or w.get('is_auto', False):
                    return None
            if s == 'typo' and hasattr(self.main_window, 'tgl_show_typos') and not self.main_window.tgl_show_typos.isChecked():
                if w.get('manual_status') != 'typo' or w.get('is_auto', False):
                    return None
            return s

        def get_color_tuple(status_val):
            if status_val in color_map: return color_map[status_val]
            if status_val and str(status_val).startswith("custom_"):
                c_name = status_val.split("_")[1]
                return (QColor(config.RESOLVE_COLORS_HEX.get(c_name, "#ffffff")), QColor("#ffffff"))
            return None
            
        def get_base_bg_fg(w):
            status = get_status(w)
            c_res = get_color_tuple(status)
            if c_res:
                bg, fg = c_res[0], c_res[1]
                if w.get('is_assembled_cut'):
                    # Interpolate sharply towards dark gray background to dim seamlessly
                    r = int(bg.red() * 0.2 + 30 * 0.8)
                    g = int(bg.green() * 0.2 + 30 * 0.8)
                    b = int(bg.blue() * 0.2 + 30 * 0.8)
                    bg = QColor(r, g, b, 255)
                elif cut_preview.get(w.get('id')) == 'cut':
                    # Will be cut: dim, but keep enough colour to tell why
                    r = int(bg.red() * 0.45 + 30 * 0.55)
                    g = int(bg.green() * 0.45 + 30 * 0.55)
                    b = int(bg.blue() * 0.45 + 30 * 0.55)
                    bg = QColor(r, g, b, 255)
                return bg, fg, False
            return None, QColor(config.WORD_NORMAL_FG), True

        p.setPen(Qt.NoPen)

        # ── VIEWPORT / DIRTY CULLING ─────────────────────────────────────────────
        all_visible = self._cached_visible_words
        if not all_visible:
            return
        dirty = event.rect()
        clip = self._get_clip_rect()
        target_clip = clip.intersected(dirty) if dirty.isValid() else clip

        # Fill background of dirty rect (prevents tearing with WA_OpaquePaintEvent)
        p.fillRect(dirty, QColor(config.BG_COLOR))
        # ────────────────────────────────────────────────────────────────────────

        # Oś Y separatorów (drawn unconditionally whenever sep_y is within visible clip range)
        p.setPen(QPen(QColor("#333333"), 1))
        is_sbs = getattr(self, 'is_sbs_mode', False)
        clip_top = target_clip.top() - 2
        clip_bot = target_clip.bottom() + 2
        margin_x = config.S(20)
        for w in all_visible:
            if '_separator_y' in w:
                sep_y = w['_separator_y']
                if clip_top <= sep_y <= clip_bot:
                    if is_sbs:
                        mid = self.width() // 2
                        p.drawLine(margin_x, sep_y, mid - margin_x, sep_y)
                        p.drawLine(mid + margin_x, sep_y, self.width() - margin_x, sep_y)
                    else:
                        p.drawLine(margin_x, sep_y, self.width() - margin_x, sep_y)

        p.setPen(Qt.NoPen)

        visible_words = [w for w in all_visible if '_rect' not in w or target_clip.intersects(w['_rect'])]
        if not visible_words:
            return
        
        # 1. CZYSZCZENIE ŚMIECI PO POPRZEDNICH ITERACJACH
        # Only clear per-frame keys on the culled (visible) set — no reason to touch off-screen words
        for w in visible_words:
            for key in ['_search_brush', '_search_fg', '_is_bold']:
                w.pop(key, None)
            
        groups = []
        curr_group = []
        curr_state = None # Teraz będzie przechowywać tuple: (search_state, bg_color)
        
        for w in visible_words:
            if '_rect' not in w: continue
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'): continue
            
            # Pobieramy stan wyszukiwania i kolor tła dla danego słowa
            search_state = 'active' if w.get('_search_active') else ('match' if w.get('_search_match') else None)
            bg_color, _, _ = get_base_bg_fg(w)
            
            # Nasz nowy klucz grupowania to kombinacja stanu i koloru
            state = (search_state, bg_color) if search_state else None
            
            if state:
                # Grupujemy tylko jeśli: ten sam stan, ten sam kolor i ta sama linia Y
                if curr_state == state and curr_group and w['_rect'].y() == curr_group[-1]['_rect'].y():
                    curr_group.append(w)
                else:
                    if curr_group: groups.append((curr_group, curr_state[0])) # Zapisujemy tylko search_state do grup
                    curr_group = [w]
                    curr_state = state
            else:
                if curr_group: groups.append((curr_group, curr_state[0]))
                curr_group = []
                curr_state = None
        if curr_group: groups.append((curr_group, curr_state[0]))

        # Uproszczone wygaszanie kolorów
        def get_dimmed_center(color):
            h, s, v, a = color.getHsv()
            if h == -1: h = 0
            return QColor.fromHsv(h, s, max(0, int(v * 0.90)), a)

        def get_dimmed_edge(color):
            h, s, v, a = color.getHsv()
            if h == -1: h = 0
            return QColor.fromHsv(h, s, max(0, int(v * 0.70)), a) 

        from PySide6.QtGui import QRadialGradient, QBrush, QTransform
        
        active_underlines = []
        active_line_rect = None
        active_line_color = None

        for grp_words, state in groups:
            is_active = (state == 'active')
            bg, fg, is_neutral = get_base_bg_fg(grp_words[0])
            
            min_x = min(w['_rect'].left() for w in grp_words)
            max_x = max(w['_rect'].right() for w in grp_words)
            r0 = grp_words[0]['_rect']
            
            if is_active:
                # Obliczamy prostokąt obejmujący płótno (teraz zawsze na pełną szerokość, również w SBS)
                active_line_rect = QRectF(0, r0.top() - 4, self.width(), r0.height() + 8)
                    
                # Dynamiczny kolor linii
                if is_neutral:
                    active_line_color = QColor(255, 200, 50, 15) # Domyślny, delikatny żółty
                else:
                    active_line_color = QColor(bg.red(), bg.green(), bg.blue(), 18) # 7% przezroczystości natywnego koloru markera
            
            if is_neutral:
                # KLON VS CODE: Jeden zbiorczy prostokąt dla całej frazy (Brak Alpha Stacking!)
                p.setBrush(QColor(255, 140, 0, 120) if is_active else QColor(255, 200, 50, 60))
                p.drawRoundedRect(QRectF(min_x - 2, r0.top() - 1, (max_x - min_x) + 4, r0.height() + 2), 3, 3)
                for w in grp_words:
                    w['_search_fg'] = fg 
                    w['_is_bold'] = False
            else:
                # KOLOROWE TAGI: Wygaszony gradient
                center_x = (min_x + max_x) / 2.0
                center_y = r0.center().y()
                half_w = max(1.0, (max_x - min_x) / 2.0 + 6)
                half_h = max(1.0, r0.height() / 2.0 + 1)
                
                grad = QRadialGradient(0, 0, 1.0)
                h, s, v, a = bg.getHsv()
                if h == -1: h = 0
                grad.setColorAt(0.0, get_dimmed_center(bg))
                grad.setColorAt(1.0, get_dimmed_edge(bg))
                    
                brush = QBrush(grad)
                brush.setTransform(QTransform().translate(center_x, center_y).scale(half_w, half_h))
                
                for w in grp_words:
                    w['_search_brush'] = brush
                    w['_search_fg'] = QColor("#ffffff") if is_active else fg
                    w['_is_bold'] = is_active
                    
                if is_active:
                    active_underlines.append(QRectF(min_x, r0.bottom() - 3, max_x - min_x, 2))

        # PASS 0: Podświetlenie aktywnej linii
        if active_line_rect and active_line_color:
            p.setPen(Qt.NoPen)
            p.setBrush(active_line_color)
            p.drawRect(active_line_rect)

        # PASS -1: Script Backgrounds
        for w in visible_words:
            if w.get('is_script_bg'):
                script_kind = w.get('script_kind')
                rect = w.get('_rect')
                if rect:
                    if script_kind == "improv_gap":
                        bg = QColor(config.RESOLVE_COLORS_HEX.get('Red', "#ff0000"))
                        p.setBrush(QColor(bg.red(), bg.green(), bg.blue(), 25))
                    elif script_kind == "missing":
                        p.setBrush(QColor(255, 200, 50, 20))
                    else:
                        continue
                    p.drawRect(QRectF(0, rect.top() - 5, self.width(), rect.height() + 10))

        p.setPen(Qt.NoPen)
        # PASS 1: Base Backgrounds
        pill_rad = config.S(5)
        expand_search = config.S(6)
        expand_normal = config.S(3)
        bridge_pad = config.S(5)
        for w in visible_words:
            if '_rect' not in w or w.get('is_script_word') or w.get('is_script_bg'): continue
            bg, _, _ = get_base_bg_fg(w)
            brush = w.get('_search_brush', bg)
            if brush:
                alpha = 1.0
                if '_stream_reveal_time' in w:
                    age = now - w['_stream_reveal_time']
                    if age < fade_duration:
                        alpha = min(1.0, max(0.0, age / fade_duration))
                        p.setOpacity(alpha)
                p.setBrush(brush)
                expand = expand_search if '_search_brush' in w else expand_normal
                p.drawRoundedRect(w['_rect'].adjusted(-expand, -1, expand, 1), pill_rad, pill_rad)
                if alpha < 1.0:
                    p.setOpacity(1.0)

        # PASS 2: Sharp Bridges (calculated directly on culled visible sequence)
        p.setPen(Qt.NoPen)
        for i in range(len(visible_words) - 1):
            w1 = visible_words[i]
            w2 = visible_words[i+1]
            if '_rect' not in w1 or '_rect' not in w2: continue
            if w1['_rect'].y() != w2['_rect'].y(): continue 
            
            bg1, _, _ = get_base_bg_fg(w1)
            bg2, _, _ = get_base_bg_fg(w2)
            
            brush1 = w1.get('_search_brush', bg1)
            brush2 = w2.get('_search_brush', bg2)
            
            if brush1 and brush2:
                expand1 = expand_search if '_search_brush' in w1 else expand_normal
                expand2 = expand_search if '_search_brush' in w2 else expand_normal
                
                r1 = w1['_rect'].adjusted(-expand1, -1, expand1, 1)
                r2 = w2['_rect'].adjusted(-expand2, -1, expand2, 1)
                
                left_rect = r1 if r1.left() <= r2.left() else r2
                right_rect = r2 if r1.left() <= r2.left() else r1
                brush_left = brush1 if r1.left() <= r2.left() else brush2
                brush_right = brush2 if r1.left() <= r2.left() else brush1
                
                if brush1 == brush2:
                    p.setBrush(brush1)
                    bridge_rect = QRectF(left_rect.right() - bridge_pad, left_rect.y(), right_rect.left() - left_rect.right() + (bridge_pad * 2), left_rect.height())
                    if bridge_rect.width() > 0:
                        p.drawRect(bridge_rect)
                else:
                    p.setRenderHint(QPainter.Antialiasing, False)
                    gap_mid = int(left_rect.right() + (right_rect.left() - left_rect.right()) / 2.0)
                    
                    if right_rect.left() - left_rect.right() > 0:
                        p.setBrush(brush_left)
                        p.drawRect(QRectF(left_rect.right() - bridge_pad, left_rect.y(), gap_mid - left_rect.right() + bridge_pad + 1, left_rect.height()))
                        p.setBrush(brush_right)
                        p.drawRect(QRectF(gap_mid, right_rect.y(), right_rect.left() - gap_mid + bridge_pad, right_rect.height()))
                        
                    p.setRenderHint(QPainter.Antialiasing, True)
                    
        # PASS 3: Timestamps & Text
        ts_font = self._cached_ts_font or config.make_font(config.UI_FONT_NAME, 10)
        if self._cached_bold_font is not None:
            bold_font = self._cached_bold_font
        else:
            bold_font = QFont(active_font)
            bold_font.setBold(True)
        ts_color = QColor("#666666")
        p.setFont(active_font)
        
        cut_runs = []
        current_run = None
        
        for w in visible_words:
            if w.get('is_script_bg'): continue

            # Determine opacity for streaming token fade-in
            alpha = 1.0
            if '_stream_reveal_time' in w:
                age = now - w['_stream_reveal_time']
                if age < fade_duration:
                    alpha = min(1.0, max(0.0, age / fade_duration))
                else:
                    alpha = 1.0

            if alpha < 1.0:
                p.setOpacity(alpha)
            
            if '_ts_rect' in w:
                p.setFont(ts_font)
                p.setPen(ts_color)
                p.drawText(w['_ts_rect'], Qt.AlignLeft | Qt.AlignVCenter, w.get('_ts_text', ''))
                p.setFont(active_font)
                
            if '_rect' not in w:
                if alpha < 1.0:
                    p.setOpacity(1.0)
                continue
            
            if w.get('is_script_word') or w.get('is_script_placeholder'):
                script_kind = w.get('script_kind')
                if script_kind == "director_note":
                    p.setPen(QColor("#7f848d"))
                    cue_font = QFont(active_font)
                    cue_font.setItalic(True)
                    p.setFont(cue_font)
                elif script_kind == "improv_gap":
                    p.setPen(QColor("#9a9a9a"))
                    p.setFont(active_font)
                elif script_kind == "missing":
                    p.setPen(QColor(config.FG_COLOR))
                    p.setFont(active_font)
                else:
                    p.setPen(QColor(config.FG_COLOR))
                    p.setFont(active_font)
                    
                p.drawText(w['_rect'], Qt.AlignCenter, w.get('_display_text', w.get('text', '')))
                if script_kind == "director_note":
                    p.setFont(active_font)
                if alpha < 1.0:
                    p.setOpacity(1.0)
                continue
            
            _, fg, _ = get_base_bg_fg(w)
            final_fg = w.get('_search_fg', fg)
            
            if w.get('_is_bold') or w.get('_audio_active'):
                p.setFont(bold_font)
            else:
                p.setFont(active_font)
                
            if w.get('_audio_active'):
                p.setBrush(QColor("#ffffff"))
                p.setPen(Qt.NoPen)
                ax, ay = config.S(8), config.S(2)
                ar = config.S(6)
                active_rect = w['_rect'].adjusted(-ax, -ay, ax, ay)
                p.drawRoundedRect(active_rect, ar, ar)
                final_fg = QColor("#222222")
            elif self._located_word_id is not None and w.get('id') == self._located_word_id:
                p.save()
                p.setRenderHint(QPainter.Antialiasing, True)
                p.setBrush(QColor(92, 225, 146, 52))
                p.setPen(QPen(QColor("#5ce192"), max(1.4, float(config.S(1.6)))))
                lx, ly = config.S(5), config.S(2)
                loc_rect = w['_rect'].adjusted(-lx, -ly, lx, ly)
                p.drawRoundedRect(loc_rect, config.S(5), config.S(5))
                p.restore()
                
            preview_state = cut_preview.get(w.get('id'))
            is_cut = w.get('is_assembled_cut') or preview_state == 'cut'
            if w.get('is_assembled_cut'):
                final_fg = QColor("#5a5a5a")
            elif is_cut and not w.get('_audio_active'):
                final_fg = QColor("#8a8a8a")
                
            p.setPen(final_fg)
            adx = config.S(20)
            draw_rect = w['_rect'].adjusted(-adx, 0, adx, 0) if w.get('_audio_active') else w['_rect']
            p.drawText(draw_rect, Qt.AlignCenter, w.get('_display_text', w.get('text', '')))
            
            if is_cut:
                w_mid_y = int(w['_rect'].center().y()) + 1
                w_left = int(w['_rect'].left())
                w_right = int(w['_rect'].right())
                w_pen_color = final_fg

                if current_run is not None:
                    # Continue unbroken strikethrough if on same text row within word gap
                    if abs(w_mid_y - current_run['mid_y']) <= config.S(3) and 0 <= (w_left - current_run['end_x']) <= config.S(45):
                        current_run['end_x'] = w_right
                    else:
                        cut_runs.append(current_run)
                        current_run = {'mid_y': w_mid_y, 'start_x': w_left, 'end_x': w_right, 'color': w_pen_color}
                else:
                    current_run = {'mid_y': w_mid_y, 'start_x': w_left, 'end_x': w_right, 'color': w_pen_color}
            else:
                if current_run is not None:
                    cut_runs.append(current_run)
                    current_run = None

            if alpha < 1.0:
                p.setOpacity(1.0)
            
        if current_run is not None:
            cut_runs.append(current_run)
            current_run = None

        # PASS 3.5: Merged Continuous Strikethroughs across adjacent cut words/sentences
        strike_w = max(1.0, 1.5 * config.SCALE_FACTOR)
        for run in cut_runs:
            p.setPen(QPen(run.get('color', QColor("#8a8a8a")), strike_w))
            p.drawLine(run['start_x'], run['mid_y'], run['end_x'], run['mid_y'])
            
        # PASS 4: Active Underlines
        if active_underlines:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffffff"))
            for rect in active_underlines:
                p.drawRoundedRect(rect, 1, 1)

        # PASS 5: Rubberband / Marquee selection box OR Linear Text Selection
        if getattr(self, '_is_box_selecting', False) and getattr(self, '_selection_start_pos', None) and getattr(self, '_selection_current_pos', None):
            sel_rect = QRect(self._selection_start_pos, self._selection_current_pos).normalized()
            if sel_rect.width() > 1 or sel_rect.height() > 1:
                marker_col = self.get_current_marker_color()
                fill_color = QColor(marker_col.red(), marker_col.green(), marker_col.blue(), 45)
                border_color = QColor(marker_col.red(), marker_col.green(), marker_col.blue(), 210)

                p.save()
                p.setRenderHint(QPainter.Antialiasing, True)
                p.setPen(QPen(border_color, 1.2, Qt.SolidLine))
                p.setBrush(QBrush(fill_color))
                p.drawRoundedRect(QRectF(sel_rect), 2.5, 2.5)
                p.restore()
        elif getattr(self, '_is_text_selecting', False) and getattr(self, '_text_selection_start_word_id', None) is not None and getattr(self, '_text_selection_current_word_id', None) is not None:
            min_id = min(self._text_selection_start_word_id, self._text_selection_current_word_id)
            max_id = max(self._text_selection_start_word_id, self._text_selection_current_word_id)
            marker_col = self.get_current_marker_color()
            fill_color = QColor(marker_col.red(), marker_col.green(), marker_col.blue(), 85)
            border_color = QColor(marker_col.red(), marker_col.green(), marker_col.blue(), 230)

            p.save()
            p.setRenderHint(QPainter.Antialiasing, False)
            p.setPen(QPen(border_color, 1.0, Qt.SolidLine))
            p.setBrush(QBrush(fill_color))

            selected_words = [
                w for w in self._cached_visible_words
                if min_id <= w.get('id', -1) <= max_id and w.get('_rect')
            ]
            lines = {}
            for w in selected_words:
                wr = w['_rect']
                line_key = round(wr.top() / 6.0) * 6
                lines.setdefault(line_key, []).append(wr)

            for _, rects in lines.items():
                min_x = min(r.left() for r in rects)
                max_x = max(r.right() for r in rects)
                top = min(r.top() for r in rects) - 1.0
                bottom = max(r.bottom() for r in rects) + 1.0
                p.drawRect(QRectF(min_x - 2.0, top, (max_x - min_x) + 4.0, bottom - top))
            p.restore()

    def get_current_marker_color(self) -> QColor:
        """Returns the QColor corresponding to the currently selected marker tool."""
        checked_btn = getattr(self.main_window, 'marker_btn_group', None) and self.main_window.marker_btn_group.checkedButton()
        status = checked_btn.property('status_id') if checked_btn else None
        if status == 'bad':
            return QColor(config.WORD_BAD_BG)
        elif status == 'repeat':
            return QColor(config.WORD_REPEAT_BG)
        elif status == 'typo':
            return QColor(config.WORD_TYPO_BG)
        elif status == 'eraser':
            return QColor("#aaaaaa")
        elif status and str(status).startswith("custom_"):
            c_name = str(status).split("_", 1)[1]
            hex_col = config.RESOLVE_COLORS_HEX.get(c_name, "#ffffff")
            return QColor(hex_col)
        return QColor(config.WORD_BAD_BG)

    def get_mouse_modes(self):
        """Returns (lmb_mode, rmb_mode). Under 2A, LMB handles selection and RMB is dedicated to the context menu."""
        prefs = getattr(self.main_window.engine, 'load_preferences', lambda: {})() or {}
        lmb = prefs.get('mouse_lmb_mode', 'text')
        return lmb, 'none'

    def _word_at_pos(self, pos):
        """Finds the transcription word under or closest to the given QPoint."""
        for w in self._cached_visible_words:
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue
            rect = w.get('_rect')
            if rect and rect.adjusted(-4, -2, 4, 2).contains(pos):
                return w
        # If no direct hit, find closest word within range
        best_w = None
        min_dist = float('inf')
        px, py = pos.x(), pos.y()
        for w in self._cached_visible_words:
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue
            rect = w.get('_rect')
            if not rect:
                continue
            cx = rect.center().x()
            cy = rect.center().y()
            # Strongly weight current line distance
            dist = (py - cy)**2 * 6 + (px - cx)**2
            if dist < min_dist:
                min_dist = dist
                best_w = w
        if min_dist <= 25000:
            return best_w
        return None

    def _finish_text_selection(self):
        start_id = getattr(self, '_text_selection_start_word_id', None)
        curr_id = getattr(self, '_text_selection_current_word_id', None)
        if start_id is None or curr_id is None or not self.words_data:
            return
        min_id = max(0, min(start_id, curr_id))
        max_id = min(len(self.words_data) - 1, max(start_id, curr_id))
        matched_words = [
            self.words_data[i] for i in range(min_id, max_id + 1)
            if not self.words_data[i].get('is_script_word') and not self.words_data[i].get('is_script_bg') and not self.words_data[i].get('is_script_placeholder')
        ]
        if matched_words:
            self._apply_marker_to_words(matched_words)

    def _finish_box_selection(self, end_pos):
        if not getattr(self, '_selection_start_pos', None):
            return
        sel_rect = QRect(self._selection_start_pos, end_pos).normalized()
        is_single_click = (sel_rect.width() <= 4 and sel_rect.height() <= 4)

        matched_words = []
        for w in self._cached_visible_words:
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue
            w_rect = w.get('_rect')
            if not w_rect:
                continue
            if is_single_click:
                if w_rect.adjusted(-3, -1, 3, 1).contains(end_pos):
                    matched_words.append(w)
                    break
            else:
                if sel_rect.intersects(w_rect):
                    matched_words.append(w)

        if matched_words:
            self._apply_marker_to_words(matched_words)

    def _apply_marker_to_words(self, matched_words):
        if not matched_words:
            return

        checked_btn = getattr(self.main_window, 'marker_btn_group', None) and self.main_window.marker_btn_group.checkedButton()
        status = checked_btn.property('status_id') if checked_btn else None
        if status == 'eraser':
            status = 'normal'

        if self._current_undo_action is None:
            self._current_undo_action = {"type": "paint", "changes": {}}
        changes = self._current_undo_action['changes']

        for w in matched_words:
            ids_to_save = [w['id']]
            if w.get('is_inaudible'):
                start = w['id']
                while start > 0 and (self.words_data[start-1].get('is_inaudible') or self.words_data[start-1].get('type') == 'silence'):
                    start -= 1
                end = w['id']
                while end < len(self.words_data) - 1 and (self.words_data[end+1].get('is_inaudible') or self.words_data[end+1].get('type') == 'silence'):
                    end += 1
                ids_to_save = range(start, end + 1)

            for wid in ids_to_save:
                if wid not in changes and wid < len(self.words_data):
                    old_w = self.words_data[wid]
                    changes[wid] = {
                        'status': old_w.get('status'),
                        'manual_status': old_w.get('manual_status'),
                        'algo_status': old_w.get('algo_status'),
                        'is_auto': old_w.get('is_auto'),
                        'selected': old_w.get('selected'),
                        'overlay_suppressed': bool(old_w.get('overlay_suppressed', False)),
                    }

        import algorithms
        id_map = {wo['id']: wo for wo in self.words_data}
        layer_engine = getattr(self.main_window, '_calculate_visual_layer', None)
        stats_ctrl = getattr(self.main_window, 'stats_ctrl', None)
        if stats_ctrl is not None:
            from gui.controllers.editor_stats_controller import is_status_auto_cut
            auto_cut_set = stats_ctrl.get_active_auto_cut_set()
            is_color_cut_fn = lambda st: is_status_auto_cut(st, auto_cut_set)
        else:
            is_color_cut_fn = getattr(self.main_window, 'is_color_cut', None)

        for w in matched_words:
            updates = algorithms.propagate_status_change(self.words_data, w['id'], status)
            if updates:
                for wid, _raw in updates:
                    word_obj = id_map.get(wid)
                    if word_obj is None:
                        continue
                    word_obj['overlay_suppressed'] = True
                    word_obj.pop('is_assembled_cut', None)
                    if layer_engine:
                        layer_engine(word_obj)
                    if is_color_cut_fn:
                        if is_color_cut_fn(word_obj.get('status')):
                            self._cut_preview[wid] = 'cut'
                        else:
                            self._cut_preview.pop(wid, None)

        if changes and self._current_undo_action:
            if hasattr(self.main_window, 'undo_manager'):
                self.main_window.undo_manager.push(self._current_undo_action)
            if hasattr(self.main_window, '_refresh_cut_preview'):
                self.main_window._refresh_cut_preview()
            elif hasattr(self.main_window, 'waveform_timeline') and self.main_window.waveform_timeline:
                self.main_window.waveform_timeline.set_words_data(self.words_data)
        self._current_undo_action = None

    def _handle_mouse(self, pos):
        visible_words = self._cached_visible_words
        for w in visible_words:
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue

            if '_rect' in w and w['_rect'].adjusted(-3, -1, 3, 1).contains(pos):
                if w['id'] != self._last_dragged_id:
                    self._last_dragged_id = w['id']
                    checked_btn = self.main_window.marker_btn_group.checkedButton()
                    status = checked_btn.property('status_id') if checked_btn else None
                    if status == 'eraser':
                        status = 'normal'
                    # rb_eraser -> manual_status='normal' cleanly overrides algo/auto markings and clears word

                    # UNDO SUPPORT: Save old state before algorithms modifies words_data
                    if getattr(self, '_current_undo_action', None) is not None:
                        ids_to_save = [w['id']]
                        if w.get('is_inaudible'):
                            start = w['id']
                            while start > 0 and (self.words_data[start-1].get('is_inaudible') or self.words_data[start-1].get('type') == 'silence'): start -= 1
                            end = w['id']
                            while end < len(self.words_data)-1 and (self.words_data[end+1].get('is_inaudible') or self.words_data[end+1].get('type') == 'silence'): end += 1
                            ids_to_save = range(start, end + 1)

                        changes = self._current_undo_action['changes']
                        for wid in ids_to_save:
                            if wid not in changes: # Save only the first state observed during this drag session
                                old_w = self.words_data[wid]
                                changes[wid] = {
                                    'status': old_w.get('status'),
                                    'manual_status': old_w.get('manual_status'),
                                    'algo_status': old_w.get('algo_status'),
                                    'is_auto': old_w.get('is_auto'),
                                    'selected': old_w.get('selected'),
                                    'overlay_suppressed': bool(old_w.get('overlay_suppressed', False)),
                                }

                    import algorithms
                    updates = algorithms.propagate_status_change(self.words_data, w['id'], status)

                    if updates:
                        # Build a fast O(1) lookup: id → word_obj
                        id_map = {wo['id']: wo for wo in self.words_data}

                        layer_engine = getattr(self.main_window, '_calculate_visual_layer', None)
                        stats_ctrl = getattr(self.main_window, 'stats_ctrl', None)
                        if stats_ctrl is not None:
                            from gui.controllers.editor_stats_controller import is_status_auto_cut
                            auto_cut_set = stats_ctrl.get_active_auto_cut_set()
                            is_color_cut_fn = lambda st: is_status_auto_cut(st, auto_cut_set)
                        else:
                            is_color_cut_fn = getattr(self.main_window, 'is_color_cut', None)
                        for wid, _raw in updates:
                            word_obj = id_map.get(wid)
                            if word_obj is None:
                                continue
                            # Stamp overlay_suppressed so the algo overlay sinks
                            # below the user's manual paint until the next reload.
                            word_obj['overlay_suppressed'] = True
                            word_obj.pop('is_assembled_cut', None)
                            # Route through the Layer Engine — this is what actually
                            # writes word_obj['status'] to the correct final value.
                            if layer_engine:
                                layer_engine(word_obj)
                            if is_color_cut_fn:
                                if is_color_cut_fn(word_obj.get('status')):
                                    self._cut_preview[wid] = 'cut'
                                else:
                                    self._cut_preview.pop(wid, None)

                        self.update()
                break


    def _hit_word_strict(self, pos):
        """Returns the exact visible transcript word or (...) token directly under pos."""
        for w in self._cached_visible_words:
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue
            rect = w.get('_rect')
            if rect and rect.adjusted(-4, -2, 4, 2).contains(pos):
                return w
        return None

    def _clear_located_word_highlight(self) -> None:
        if self._located_word_id is not None:
            self._located_word_id = None
            self.update()

    def scroll_and_highlight_word(self, word_obj) -> bool:
        """Scrolls the transcript view to center word_obj and flashes an emerald highlight halo."""
        if not word_obj or not self._cached_visible_words:
            return False

        target_w = None
        target_id = word_obj.get('id')
        target_s = float(word_obj.get('start', -1.0))

        for w in self._cached_visible_words:
            if w is word_obj or (target_id is not None and w.get('id') == target_id):
                target_w = w
                break
        if target_w is None and target_s >= 0.0:
            # Fallback if word_obj was part of a collapsed (...) run or copied dict
            best_diff = float('inf')
            for w in self._cached_visible_words:
                if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                    continue
                ws = float(w.get('start', -1.0))
                we = float(w.get('end', ws))
                if ws <= target_s <= we:
                    target_w = w
                    break
                d = abs(ws - target_s)
                if d < best_diff:
                    best_diff = d
                    target_w = w

        if target_w is None or '_rect' not in target_w:
            return False

        rect = target_w['_rect']
        scroll_area = getattr(self.main_window, 'scroll_area', None)
        if scroll_area is not None:
            vp_h = scroll_area.viewport().height()
            vbar = scroll_area.verticalScrollBar()
            target_y = int(rect.center().y() - vp_h / 2)
            vbar.setValue(max(vbar.minimum(), min(target_y, vbar.maximum())))

        self._located_word_id = target_w.get('id')
        self._located_timer.start()
        self.update()
        return True

    def _is_word_edit_locked_streaming(self) -> bool:
        """
        # INVARIANT (Point 7 Decision 2A): Lock inline word text editing, splitting, and
        deletion during live streaming so user text edits cannot be lost on finalization,
        while keeping color marking and playback seeking 100% functional.
        """
        return bool(
            getattr(self, "_is_streaming", False)
            or getattr(self.main_window, "_is_live_transcribing", False)
        )

    def delete_word_from_transcript(self, word_obj) -> bool:
        if self._is_word_edit_locked_streaming():
            return False
        """
        Physically removes a token (or contiguous (...) run) from the transcript (3B).
        Stitches timestamps by extending the previous word's end to the removed token's end,
        or extending the next word's start backward when deleting the first word.
        Preserves words_data[0] metadata, segment boundaries, and Snapshot Undo (Ctrl+Z).
        """
        if not self.words_data or word_obj is None:
            return False

        idx = -1
        for i, cand in enumerate(self.words_data):
            if cand is word_obj or (
                word_obj.get('id') is not None
                and cand.get('id') == word_obj.get('id')
                and cand.get('text') == word_obj.get('text')
            ):
                idx = i
                word_obj = cand
                break
        if idx < 0:
            return False

        is_inaud = bool(word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible')
        end_idx = idx
        if is_inaud:
            while end_idx + 1 < len(self.words_data):
                nxt = self.words_data[end_idx + 1]
                if isinstance(nxt, dict) and (nxt.get('is_inaudible') or nxt.get('type') == 'inaudible'):
                    end_idx += 1
                else:
                    break

        # Find nearest real non-silence neighbors outside [idx..end_idx]
        prev_idx = None
        for i in range(idx - 1, -1, -1):
            cand = self.words_data[i]
            if isinstance(cand, dict) and cand.get('type') != 'silence':
                prev_idx = i
                break
        next_idx = None
        for i in range(end_idx + 1, len(self.words_data)):
            cand = self.words_data[i]
            if isinstance(cand, dict) and cand.get('type') != 'silence':
                next_idx = i
                break

        # Never delete the sole remaining word in the transcript (preserves timeline & metadata)
        if prev_idx is None and next_idx is None:
            return False

        pre_words = copy.deepcopy(self.words_data)
        pre_manual = copy.deepcopy(getattr(self, 'manual_edits', {}))

        rem_start = float(self.words_data[idx].get('start', 0.0))
        rem_end = float(self.words_data[end_idx].get('end', rem_start))
        was_seg_start = any(bool(self.words_data[k].get('is_segment_start')) for k in range(idx, end_idx + 1))
        head_meta = {
            k: v for k, v in self.words_data[0].items()
            if str(k).startswith('meta_') or k in ('clips_info', 'proxy_video_path')
        } if idx == 0 else {}

        # 3B neighbor timestamp stitching:
        # Extend previous word's end to removed end; if no previous word, extend next word's start backward.
        if prev_idx is not None:
            prev_w = self.words_data[prev_idx]
            if 'orig_end' not in prev_w:
                prev_w['orig_end'] = round(float(prev_w.get('end', rem_start)), 4)
            prev_w['end'] = round(max(float(prev_w.get('end', rem_start)), rem_end), 4)
            # INVARIANT (Point 8): Mark stitched end boundary as manually edited so downstream
            # number/combo mergers never overwrite the stitched duration.
            prev_w['manual_edited_end'] = True
            prev_w['manual_time_edited'] = True
        elif next_idx is not None:
            next_w = self.words_data[next_idx]
            if 'orig_start' not in next_w:
                next_w['orig_start'] = round(float(next_w.get('start', rem_end)), 4)
            if 'orig_anchor_start' not in next_w:
                next_w['orig_anchor_start'] = round(float(next_w.get('anchor_start', next_w.get('start', rem_end))), 4)
            new_s = round(min(float(next_w.get('start', rem_end)), rem_start), 4)
            next_w['start'] = new_s
            next_w['anchor_start'] = new_s
            next_w['manual_edited_start'] = True
            next_w['manual_time_edited'] = True

        if was_seg_start and next_idx is not None:
            self.words_data[next_idx]['is_segment_start'] = True

        del self.words_data[idx : end_idx + 1]

        if head_meta and self.words_data and isinstance(self.words_data[0], dict):
            for mk, mv in head_meta.items():
                self.words_data[0].setdefault(mk, mv)

        um = getattr(self.main_window, 'undo_manager', None)
        if um is not None:
            um.push({
                "type": "snapshot",
                "changes": True,
                "words_data": pre_words,
                "manual_edits": pre_manual,
            })

        if hasattr(self.main_window, '_rebuild_segments_and_refresh_editor'):
            self.main_window._rebuild_segments_and_refresh_editor()
        else:
            self.recalculate_layout()
            self.update()

        mw = self.main_window
        if mw and getattr(mw, 'autosave_manager', None) and hasattr(mw, '_build_autosave_payload'):
            mw.autosave_manager.schedule(mw._build_autosave_payload)
        return True

    def _on_inline_editing_finished(self) -> None:
        """Commits inline edits on focus loss, unless focus moved to the X cancel button."""
        btn_cancel = getattr(self, '_inline_cancel_btn', None)
        if btn_cancel is not None:
            try:
                if QApplication.focusWidget() is btn_cancel or btn_cancel.underMouse():
                    return
            except RuntimeError:
                pass
        self._close_inline_editor(commit=True)

    def _close_inline_editor(self, commit: bool = True) -> None:
        ed = getattr(self, '_inline_editor', None)
        container = getattr(self, '_inline_container', None)
        word_obj = getattr(self, '_inline_edit_word', None)
        if ed is None and container is None:
            return
        if self._inline_committing:
            return
        self._inline_committing = True
        try:
            self._suppress_canvas_mouse_until = time.monotonic() + 0.22
            self._is_painting = False
            self._is_text_selecting = False
            self._is_box_selecting = False
            new_text = ed.text() if ed else ""
            self._inline_editor = None
            self._inline_container = None
            self._inline_cancel_btn = None
            self._inline_edit_word = None
            if container is not None:
                container.hide()
                container.deleteLater()
            elif ed is not None:
                ed.hide()
                ed.deleteLater()
            if commit and word_obj is not None:
                self.apply_word_edit_or_split(word_obj, new_text)
        finally:
            self._inline_committing = False
            if hasattr(self.main_window, '_update_shortcut_enabled_states'):
                self.main_window._update_shortcut_enabled_states()

    def open_inline_word_editor(self, word_obj, split_mode: bool = False):
        if self._is_word_edit_locked_streaming():
            return
        """Opens a dark inline editor scaled to BOTH UI scale and transcript text size, blocking click-through."""
        if not word_obj or word_obj.get('type') == 'silence':
            return None
        if word_obj.get('is_script_word') or word_obj.get('is_script_bg') or word_obj.get('is_script_placeholder'):
            return None

        self._close_inline_editor(commit=False)

        is_inaud = bool(word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible')
        init_txt = "" if is_inaud else str(word_obj.get('text', '')).strip()

        from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton
        from PySide6.QtCore import QSize
        from gui.utils import get_vector_icon

        class _InlineEditBox(QFrame):
            def mousePressEvent(self, ev):
                ev.accept()
            def mouseMoveEvent(self, ev):
                ev.accept()
            def mouseReleaseEvent(self, ev):
                ev.accept()
            def mouseDoubleClickEvent(self, ev):
                ev.accept()

        class _InlineCancelBtn(QPushButton):
            def __init__(self, on_cancel, parent=None):
                super().__init__("", parent)
                self._on_cancel = on_cancel
            def mousePressEvent(self, ev):
                if ev.button() == Qt.LeftButton:
                    ev.accept()
                    self._on_cancel()
                    return
                ev.accept()
            def mouseReleaseEvent(self, ev):
                ev.accept()

        _prefs, active_font, metrics, *_ = self._get_font_and_metrics()
        rect = word_obj.get('_rect') or QRect(config.S(20), config.S(20), config.S(90), max(metrics.height(), config.S(24)))

        # Compute exact pixel font size matching the live transcript canvas (prevents parent QSS from shrinking text!)
        font_px = active_font.pixelSize()
        if font_px <= 0:
            try:
                pref_pt = float(_prefs.get('editor_font_size', 12))
            except Exception:
                pref_pt = 12.0
            font_px = max(10, int(round(config.FS_PX(pref_pt))))
        font_family = active_font.family() or config.UI_FONT_NAME

        line_h = max(metrics.height(), rect.height(), font_px + config.S(4))
        pad_x = max(config.S(6), int(round(line_h * 0.28)))
        pad_y = max(config.S(3), int(round(line_h * 0.16)))
        btn_sz = max(config.S(18), int(round(line_h * 0.85)))
        ico_sz = max(config.S(10), int(round(btn_sz * 0.52)))
        radius = max(config.S(5), int(round(line_h * 0.22)))

        box = _InlineEditBox(self)
        box.setObjectName("InlineWordEditBox")
        box.setStyleSheet(f"""
            QFrame#InlineWordEditBox {{
                background-color: #181818;
                border: 1.5px solid #2ecc71;
                border-radius: {radius}px;
            }}
        """)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(pad_x, pad_y, max(config.S(3), pad_x // 2), pad_y)
        lay.setSpacing(max(config.S(3), pad_x // 2))

        ed = _InlineWordEdit(self)
        ed.setParent(box)
        ed.setObjectName("InlineWordEdit")
        ed.setFont(active_font)
        ph_txt = (
            self.main_window.txt("ph_inline_word_edit", "Type word(s)...")
            if (self.main_window and hasattr(self.main_window, "txt"))
            else "Type word(s)..."
        )
        ed.setPlaceholderText(ph_txt)
        ed.setText(init_txt)
        ed.setStyleSheet(f"""
            QLineEdit#InlineWordEdit {{
                background: transparent;
                color: #f0f6fa;
                border: none;
                padding: 0px;
                font-family: "{font_family}";
                font-size: {font_px}px;
                selection-background-color: #2f614d;
                selection-color: #ffffff;
            }}
        """)
        lay.addWidget(ed, 1)

        btn_cancel = _InlineCancelBtn(lambda: self._close_inline_editor(commit=False), box)
        btn_cancel.setObjectName("InlineWordCancelBtn")
        btn_cancel.setFocusPolicy(Qt.ClickFocus)
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedSize(btn_sz, btn_sz)
        btn_cancel.setIcon(get_vector_icon("close_x", size=ico_sz, color="#9aa4b2"))
        btn_cancel.setIconSize(QSize(ico_sz, ico_sz))
        btn_cancel.setToolTip(
            self.main_window.txt("tt_cancel_inline_edit", "Cancel (Esc)")
            if (self.main_window and hasattr(self.main_window, "txt"))
            else "Cancel (Esc)"
        )
        btn_cancel.setStyleSheet(f"""
            QPushButton#InlineWordCancelBtn {{
                background: transparent;
                border: none;
                border-radius: {max(config.S(3), radius // 2)}px;
                padding: 0px;
            }}
            QPushButton#InlineWordCancelBtn:hover {{
                background-color: rgba(255, 255, 255, 0.12);
            }}
        """)
        btn_cancel.clicked.connect(lambda _=False: self._close_inline_editor(commit=False))
        lay.addWidget(btn_cancel, 0, Qt.AlignVCenter)

        text_w = metrics.horizontalAdvance(init_txt or ph_txt)
        extra_w = btn_sz + pad_x * 3 + max(config.S(24), int(round(line_h * 1.1)))
        ed_w = max(rect.width() + extra_w, text_w + extra_w, max(config.S(142), int(round(line_h * 6.0))))
        max_avail_w = max(config.S(120), self.width() - config.S(12))
        ed_w = min(ed_w, max_avail_w)
        ed_h = max(rect.height() + pad_y * 2 + config.S(2), line_h + pad_y * 2 + config.S(4))
        ed_x = max(config.S(6), min(max(config.S(6), self.width() - config.S(6) - ed_w), rect.x() - pad_x))
        ed_y = max(config.S(4), rect.center().y() - ed_h // 2)
        box.setGeometry(ed_x, ed_y, ed_w, ed_h)

        self._inline_container = box
        self._inline_editor = ed
        self._inline_cancel_btn = btn_cancel
        self._inline_edit_word = word_obj
        ed.returnPressed.connect(lambda: self._close_inline_editor(commit=True))
        ed.editingFinished.connect(self._on_inline_editing_finished)

        box.show()
        box.raise_()
        ed.setFocus(Qt.MouseFocusReason)
        if split_mode and init_txt:
            ed.setCursorPosition(len(init_txt) // 2)
        else:
            ed.selectAll()
        if hasattr(self.main_window, '_update_shortcut_enabled_states'):
            self.main_window._update_shortcut_enabled_states()
        return ed

    def _compute_split_timestamps(self, tokens, span_start: float, span_end: float):
        """Splits [span_start, span_end] across multiple tokens using RMS energy valleys + char weights."""
        k = len(tokens)
        s0 = max(0.0, float(span_start))
        s1 = max(s0 + 0.005 * k, float(span_end))
        total_dur = s1 - s0
        min_piece = min(0.020, total_dur / max(1, k))

        weights = [max(1, len(tok.strip('.,!?;:"\' '))) for tok in tokens]
        total_w = float(sum(weights))
        cum = 0.0
        prop_bounds = []
        for w_val in weights[:-1]:
            cum += float(w_val)
            prop_bounds.append(s0 + (cum / total_w) * total_dur)

        peaks = None
        wt = getattr(self.main_window, 'waveform_timeline', None)
        if wt is not None:
            peaks = getattr(wt, '_peaks', None)

        rms_arr = getattr(peaks, 'peaks_rms', None) if peaks is not None else None
        pps = float(getattr(peaks, 'points_per_second', 0) or 0) if peaks is not None else 0.0
        has_rms = rms_arr is not None and len(rms_arr) > 4 and pps > 0.0

        bounds = [s0]
        search_half = min(0.12, 0.35 * (total_dur / k))
        for i in range(k - 1):
            lo_b = bounds[-1] + min_piece
            hi_b = s1 - min_piece * (k - 1 - i)
            if hi_b < lo_b:
                hi_b = lo_b
            target_t = max(lo_b, min(hi_b, prop_bounds[i]))
            chosen_t = target_t

            if has_rms and search_half > 0.005:
                win_lo = max(lo_b, target_t - search_half)
                win_hi = min(hi_b, target_t + search_half)
                idx0 = max(0, int(win_lo * pps))
                idx1 = min(len(rms_arr) - 1, int(win_hi * pps))
                if idx1 > idx0:
                    best_idx = idx0
                    best_score = float('inf')
                    span_win = max(1e-6, win_hi - win_lo)
                    for idx_p in range(idx0, idx1 + 1):
                        pt_t = idx_p / pps
                        dist_pen = 1e-4 * (abs(pt_t - target_t) / span_win)
                        score = float(rms_arr[idx_p]) + dist_pen
                        if score < best_score:
                            best_score = score
                            best_idx = idx_p
                    chosen_t = max(lo_b, min(hi_b, best_idx / pps))

            bounds.append(chosen_t)
        bounds.append(s1)

        return [(round(bounds[j], 4), round(bounds[j + 1], 4)) for j in range(k)]

    def apply_word_edit_or_split(self, word_obj, new_text: str) -> bool:
        """Applies an inline text edit, multi-word split, or (...) expansion with Snapshot Undo."""
        if not self.words_data or word_obj is None:
            return False

        tokens = [t for t in str(new_text or "").strip().split() if t]
        if not tokens:
            return False

        idx = -1
        for i, cand in enumerate(self.words_data):
            if cand is word_obj or (word_obj.get('id') is not None and cand.get('id') == word_obj.get('id') and cand.get('text') == word_obj.get('text')):
                idx = i
                word_obj = cand
                break
        if idx < 0:
            return False

        is_inaud = bool(word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible')
        end_idx = idx
        if is_inaud:
            while end_idx + 1 < len(self.words_data):
                nxt = self.words_data[end_idx + 1]
                if isinstance(nxt, dict) and (nxt.get('is_inaudible') or nxt.get('type') == 'inaudible'):
                    end_idx += 1
                else:
                    break

        if len(tokens) == 1 and not is_inaud and tokens[0] == str(word_obj.get('text', '')).strip():
            return False

        pre_words = copy.deepcopy(self.words_data)
        pre_manual = copy.deepcopy(getattr(self, 'manual_edits', {}))

        orig_s = float(word_obj.get('start', 0.0))
        orig_e = float(self.words_data[end_idx].get('end', orig_s + 0.1))
        layer_engine = getattr(self.main_window, '_calculate_visual_layer', None)

        # Decision 5A: Re-evaluate filler flag on inline text edit/split using active filler list
        import algorithms
        _mw = getattr(self, 'main_window', None)
        _prefs = {}
        if _mw is not None and getattr(_mw, 'engine', None) is not None and hasattr(_mw.engine, 'load_preferences'):
            try:
                _prefs = _mw.engine.load_preferences() or {}
            except Exception:
                _prefs = {}
        _raw_fillers = _prefs.get('filler_words', config.DEFAULT_BAD_WORDS)
        _fillers_set = {
            algorithms.normalize_token_edges(f)
            for f in (_raw_fillers or [])
            if algorithms.normalize_token_edges(f)
        }
        _auto_fillers_on = (
            _mw.tgl_auto_filler.isChecked()
            if (_mw is not None and hasattr(_mw, 'tgl_auto_filler'))
            else bool(_prefs.get('auto_filler_enabled', True))
        )

        if len(tokens) == 1:
            tok = tokens[0]
            if is_inaud:
                word_obj['type'] = 'word'
                word_obj.pop('is_inaudible', None)
                word_obj['algo_status'] = 'normal'
                if word_obj.get('manual_status') == 'inaudible':
                    word_obj.pop('manual_status', None)
                if word_obj.get('status') == 'inaudible':
                    word_obj['status'] = 'normal'
                    word_obj['selected'] = False
                word_obj['end'] = round(orig_e, 4)
            word_obj['text'] = tok
            word_obj['word'] = tok
            word_obj['manual_text_edited'] = True
            # INVARIANT (Point 8, Decision 5A): Re-sync filler status after inline text edit.
            # Editing a filler word (e.g. 'um' -> 'dom') removes auto-filler red unless manually painted.
            _was_filler = bool(word_obj.get('is_filler'))
            _tok_norm = algorithms.normalize_token_edges(tok)
            _now_filler = bool(_tok_norm and _tok_norm in _fillers_set) and not word_obj.get('_is_hallucination')
            word_obj['is_filler'] = _now_filler
            if _was_filler and not _now_filler and word_obj.get('manual_status') is None and not word_obj.get('_is_hallucination'):
                if word_obj.get('algo_status') == 'bad':
                    word_obj['algo_status'] = None
                if word_obj.get('status') == 'bad':
                    word_obj['status'] = None
                    word_obj['is_auto'] = False
                    word_obj['selected'] = False
            elif _now_filler and _auto_fillers_on and word_obj.get('manual_status') is None:
                if word_obj.get('algo_status') in (None, 'normal'):
                    word_obj['algo_status'] = 'bad'
                word_obj['is_auto'] = True
            word_obj.pop('_display_text', None)
            word_obj.pop('_calc_w', None)
            if layer_engine:
                layer_engine(word_obj)
            if end_idx > idx:
                del self.words_data[idx + 1 : end_idx + 1]
        else:
            spans = self._compute_split_timestamps(tokens, orig_s, orig_e)
            head_meta = {
                k: v for k, v in word_obj.items()
                if str(k).startswith('meta_') or k in ('clips_info', 'proxy_video_path')
            } if idx == 0 else {}
            base_manual_status = None if is_inaud else word_obj.get('manual_status')
            src_was_filler = bool(word_obj.get('is_filler'))
            base_algo = 'normal' if is_inaud else word_obj.get('algo_status', 'normal')
            base_is_bad = False if is_inaud else bool(word_obj.get('is_bad', False))
            last_src_w = self.words_data[end_idx]
            last_locked_end = bool(last_src_w.get('manual_locked_end'))

            replacement = []
            for j, (tok, (s_j, e_j)) in enumerate(zip(tokens, spans)):
                _tok_norm = algorithms.normalize_token_edges(tok)
                _tok_is_filler = bool(_tok_norm and _tok_norm in _fillers_set)
                _tok_algo = base_algo
                if src_was_filler and base_manual_status is None and not word_obj.get('_is_hallucination'):
                    _tok_algo = 'bad' if (_tok_is_filler and _auto_fillers_on) else None
                nw = {
                    'text': tok,
                    'word': tok,
                    'start': s_j,
                    'end': e_j,
                    'anchor_start': s_j,
                    'type': 'word',
                    'algo_status': _tok_algo,
                    'is_bad': base_is_bad,
                    'is_filler': _tok_is_filler,
                    'manual_status': base_manual_status,
                    'manual_text_edited': True,
                    'is_segment_start': bool(word_obj.get('is_segment_start')) if j == 0 else False,
                    'seg_start': word_obj.get('seg_start', orig_s),
                    'seg_end': word_obj.get('seg_end', orig_e),
                }
                if word_obj.get('overlay_suppressed') and not is_inaud:
                    nw['overlay_suppressed'] = True
                if j == 0 and head_meta:
                    nw.update(head_meta)
                if j == 0:
                    if 'orig_start' in word_obj:
                        nw['orig_start'] = word_obj['orig_start']
                    if 'orig_anchor_start' in word_obj:
                        nw['orig_anchor_start'] = word_obj['orig_anchor_start']
                    if word_obj.get('manual_edited_start'):
                        nw['manual_edited_start'] = True
                        nw['manual_time_edited'] = True
                    if word_obj.get('manual_locked_start'):
                        nw['manual_locked_start'] = True
                        nw['manual_time_edited'] = True
                if j == len(tokens) - 1:
                    if 'orig_end' in last_src_w:
                        nw['orig_end'] = last_src_w['orig_end']
                    if last_src_w.get('manual_edited_end'):
                        nw['manual_edited_end'] = True
                        nw['manual_time_edited'] = True
                    if last_locked_end:
                        nw['manual_locked_end'] = True
                        nw['manual_time_edited'] = True
                if layer_engine:
                    layer_engine(nw)
                replacement.append(nw)

            self.words_data[idx : end_idx + 1] = replacement

        if not hasattr(self, 'manual_edits') or self.manual_edits is None:
            self.manual_edits = {}
        self.manual_edits[f"{round(orig_s, 4)}:{idx}"] = " ".join(tokens)

        um = getattr(self.main_window, 'undo_manager', None)
        if um is not None:
            um.push({
                "type": "snapshot",
                "changes": True,
                "words_data": pre_words,
                "manual_edits": pre_manual,
            })

        if hasattr(self.main_window, '_rebuild_segments_and_refresh_editor'):
            self.main_window._rebuild_segments_and_refresh_editor()
        else:
            self.recalculate_layout()
            self.update()
        return True

    def _jump_word_to_waveform(self, word_obj) -> None:
        """Moves waveform viewport and playhead directly to word_obj."""
        if not word_obj:
            return
        start_time = float(word_obj.get('start', 0.0))
        end_time = float(word_obj.get('end', start_time + 0.25))
        words_list = getattr(self, 'words_data', None) or []
        head_meta = words_list[0] if words_list and isinstance(words_list[0], dict) else {}
        is_v2 = (
            head_meta.get('meta_asr_version') == 2
            or head_meta.get('meta_exp_align') in (
                'wav2vec2_onnx_int8', 'mms_fa_onnx_int8', 'whisper_fallback_133ms'
            )
        )
        prefs = getattr(getattr(self.main_window, 'engine', None), 'load_preferences', lambda: {})() or {}
        off = 0.0 if is_v2 else float(prefs.get('offset', 0.133))
        audio_ts = float(word_obj.get('anchor_start', max(0.0, start_time + off)))

        is_assembled = bool(hasattr(self.main_window, '_current_chapter_idx') and self.main_window._current_chapter_idx > 0)
        idx = word_obj.get('id', -1)
        if is_assembled and hasattr(self.main_window, 'audio_preview'):
            if hasattr(self.main_window.audio_preview, 'resume_follow'):
                self.main_window.audio_preview.resume_follow()
            audio_ts = self.main_window.audio_preview._original_to_audio_time(audio_ts)
            self.main_window.audio_preview.set_position_ms(int(audio_ts * 1000), force_word_idx=idx)
        elif hasattr(self.main_window, 'audio_preview') and self.main_window.audio_preview.is_preview_active():
            if hasattr(self.main_window.audio_preview, 'resume_follow'):
                self.main_window.audio_preview.resume_follow()
            self.main_window.audio_preview.set_position_ms(int(audio_ts * 1000), force_word_idx=idx)

        wt = getattr(self.main_window, 'waveform_timeline', None)
        if wt is not None:
            wt.set_playhead_time(audio_ts)
            dur = float(getattr(wt, '_duration', 0.0) or 0.0)
            if dur > 0.0:
                center_t = 0.5 * (start_time + end_time)
                if wt.visible_duration() > 6.5:
                    wt.set_zoom(max(float(getattr(wt, '_zoom_level', 1.0)), dur / 4.5), center_time=center_t)
                wt.scroll_to_time(max(0.0, center_t - wt.visible_duration() * 0.5))

        if hasattr(self.main_window, '_jump_playhead'):
            QTimer.singleShot(0, lambda t=audio_ts: self.main_window._jump_playhead(t))

    def build_word_context_menu(self, word_obj) -> QMenu:
        """Builds themed context menu for editing, splitting, locating, or deleting a transcript token."""
        menu = QMenu(self)
        menu.setObjectName("WordContextMenu")
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: #1e1e1e;
                color: #e6e6e6;
                border: 1px solid #323232;
                border-radius: {config.S(6)}px;
                padding: {config.S(4)}px;
            }}
            QMenu::item {{
                padding: {config.S(6)}px {config.S(14)}px;
                border-radius: {config.S(4)}px;
            }}
            QMenu::item:selected {{
                background-color: #263c32;
                color: #ffffff;
            }}
            QMenu::item:disabled {{
                color: #6a6a6a;
                background-color: transparent;
            }}
            QMenu::separator {{
                height: 1px;
                background: #2c2c2c;
                margin: {config.S(4)}px {config.S(6)}px;
            }}
        """)

        mw = self.main_window
        txt_fn = getattr(mw, 'txt', lambda _k, d='': d)
        is_inaud = bool(word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible')
        edit_locked = self._is_word_edit_locked_streaming()

        edit_label = (
            txt_fn("ctx_expand_inaudible", "Transcribe (...)")
            if is_inaud
            else txt_fn("ctx_edit_word", "Edit word")
        )
        act_edit = menu.addAction(edit_label)
        act_edit.setData("edit")
        act_edit.setEnabled(not edit_locked)
        act_edit.triggered.connect(lambda _=False, w=word_obj: self.open_inline_word_editor(w, split_mode=False))

        act_split = menu.addAction(txt_fn("ctx_split_word", "Split word (add space)"))
        act_split.setData("split")
        act_split.setEnabled(not edit_locked)
        act_split.triggered.connect(lambda _=False, w=word_obj: self.open_inline_word_editor(w, split_mode=True))

        if edit_locked:
            act_hint = menu.addAction(
                txt_fn("tt_edit_word_locked_streaming", "Word text editing unlocks after transcription finishes")
            )
            act_hint.setData("streaming_hint")
            act_hint.setEnabled(False)

        menu.addSeparator()

        act_jump = menu.addAction(txt_fn("ctx_jump_to_waveform", "Jump to waveform"))
        act_jump.setData("jump")
        act_jump.triggered.connect(lambda _=False, w=word_obj: self._jump_word_to_waveform(w))

        menu.addSeparator()

        act_del = menu.addAction(txt_fn("ctx_delete_word", "Delete from transcript"))
        act_del.setData("delete")
        act_del.setEnabled(not edit_locked)
        act_del.triggered.connect(lambda _=False, w=word_obj: self.delete_word_from_transcript(w))

        return menu

    def _open_word_context_menu(self, word_obj, global_pos) -> None:
        menu = self.build_word_context_menu(word_obj)
        menu.exec(global_pos)

    def _jump_to_word_playhead(self, w: dict) -> None:
        """Seeks audio preview and waveform playhead to the given word dict (shared by Ctrl+Click and SBS timestamp click)."""
        start_time = float(w.get('start', 0.0) or 0.0)
        is_assembled = bool(
            hasattr(self.main_window, '_current_chapter_idx') and self.main_window._current_chapter_idx > 0
        )
        if 'anchor_start' in w:
            audio_ts = float(w['anchor_start'])
        else:
            prefs = {}
            fps = 24.0
            if hasattr(self.main_window, 'engine') and self.main_window.engine:
                prefs = self.main_window.engine.load_preferences() or {}
                if getattr(self.main_window.engine, 'resolve_handler', None):
                    fps = getattr(self.main_window.engine.resolve_handler, 'fps', 24.0)
            words_list = getattr(self, 'words_data', None) or []
            head_meta = words_list[0] if words_list and isinstance(words_list[0], dict) else {}
            is_v2 = (
                head_meta.get('meta_asr_version') == 2
                or head_meta.get('meta_exp_align') in (
                    'wav2vec2_onnx_int8', 'mms_fa_onnx_int8', 'whisper_fallback_133ms'
                )
            )
            offset_s = 0.0 if is_v2 else prefs.get('offset', 0.133)
            offset_f = int(round(offset_s * fps))
            w_start_f = int(round(start_time * fps)) + offset_f
            audio_ts = max(0.0, w_start_f / fps)

        idx = -1
        try:
            idx = self.words_data.index(w)
        except Exception:
            wid = w.get('id')
            if isinstance(wid, int) and 0 <= wid < len(self.words_data):
                idx = wid

        ap = getattr(self.main_window, 'audio_preview', None)
        if is_assembled and ap is not None:
            if hasattr(ap, 'resume_follow'):
                ap.resume_follow()
            audio_ts = ap._original_to_audio_time(audio_ts)
            ap.set_position_ms(int(audio_ts * 1000), force_word_idx=idx)
        elif ap is not None and ap.is_preview_active():
            if hasattr(ap, 'resume_follow'):
                ap.resume_follow()
            ap.set_position_ms(int(audio_ts * 1000), force_word_idx=idx)

        if hasattr(self.main_window, '_jump_playhead'):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda t=audio_ts: self.main_window._jump_playhead(t))

    def mouseDoubleClickEvent(self, event):
        # 2A: LMB double-click does NOT open inline word editing (avoids accidental eraser/marker flashes).
        # Word editing, splitting, locating, and deletion live cleanly in the RMB context menu.
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if time.monotonic() < getattr(self, '_suppress_canvas_mouse_until', 0.0):
            event.accept()
            return
        if getattr(self, '_inline_editor', None) and self._inline_editor.isVisible():
            box = getattr(self, '_inline_container', None)
            if box is not None and box.isVisible() and box.geometry().contains(event.pos()):
                event.accept()
                return
            self._close_inline_editor(commit=True)
            event.accept()
            return

        from PySide6.QtGui import QGuiApplication
        prefs = getattr(self.main_window.engine, 'load_preferences', lambda: {})() or {}
        shortcuts = prefs.get('shortcuts', getattr(config, 'DEFAULT_SETTINGS', {}).get('shortcuts', {}))
        jump_opt = shortcuts.get('jump_to_word', 'opt_ctrl_rmb')

        expected_btn = Qt.RightButton if 'rmb' in jump_opt else Qt.LeftButton

        if 'ctrl' in jump_opt: expected_mod = Qt.KeyboardModifier.ControlModifier
        elif 'alt' in jump_opt: expected_mod = Qt.KeyboardModifier.AltModifier
        elif 'shift' in jump_opt: expected_mod = Qt.KeyboardModifier.ShiftModifier
        else: expected_mod = Qt.KeyboardModifier.ControlModifier

        # Querying global keyboard state prevents Qt's stuck modifier bug (especially after Alt-Tab)
        global_mods = QGuiApplication.queryKeyboardModifiers()
        active_mods = global_mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier)

        if event.button() == expected_btn:
            if active_mods == expected_mod:
                for w in self._cached_visible_words:
                    if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                        continue
                    if '_rect' in w and w['_rect'].adjusted(-10, -5, 10, 5).contains(event.pos()):
                        start_time = w.get('start', 0.0)

                        audio_ts = start_time

                        is_assembled = False
                        if hasattr(self.main_window, '_current_chapter_idx') and self.main_window._current_chapter_idx > 0:
                            is_assembled = True

                        # Use the engine's pre-calculated anchor point if available
                        audio_ts = start_time
                        if 'anchor_start' in w:
                            audio_ts = w['anchor_start']
                        else:
                            # Fallback if anchor_start is missing
                            prefs = {}
                            fps = 24.0
                            if hasattr(self.main_window, 'engine') and self.main_window.engine:
                                prefs = self.main_window.engine.load_preferences() or {}
                                if getattr(self.main_window.engine, 'resolve_handler', None):
                                    fps = getattr(self.main_window.engine.resolve_handler, 'fps', 24.0)

                            words_list = getattr(self, 'words_data', None) or []
                            head_meta = words_list[0] if words_list and isinstance(words_list[0], dict) else {}
                            is_v2 = (
                                head_meta.get('meta_asr_version') == 2
                                or head_meta.get('meta_exp_align') in (
                                    'wav2vec2_onnx_int8', 'mms_fa_onnx_int8', 'whisper_fallback_133ms'
                                )
                            )
                            offset_s = 0.0 if is_v2 else prefs.get('offset', 0.133)
                            offset_f = int(round(offset_s * fps))
                            w_start_f = int(round(start_time * fps)) + offset_f
                            audio_ts = max(0.0, w_start_f / fps)

                        idx = -1
                        try:
                            idx = self.words_data.index(w)
                        except Exception:
                            pass

                        if is_assembled and hasattr(self.main_window, 'audio_preview'):
                            # When on an assembled timeline, map the padded anchor point to the assembled coordinate space.
                            # This ensures we hit the exact frame boundary DaVinci cut at.
                            if hasattr(self.main_window.audio_preview, 'resume_follow'):
                                self.main_window.audio_preview.resume_follow()
                            audio_ts = self.main_window.audio_preview._original_to_audio_time(audio_ts)
                            self.main_window.audio_preview.set_position_ms(int(audio_ts * 1000), force_word_idx=idx)
                        elif hasattr(self.main_window, 'audio_preview') and self.main_window.audio_preview.is_preview_active():
                            # When on marking mode but audio preview is running
                            if hasattr(self.main_window.audio_preview, 'resume_follow'):
                                self.main_window.audio_preview.resume_follow()
                            self.main_window.audio_preview.set_position_ms(int(audio_ts * 1000), force_word_idx=idx)

                        if hasattr(self.main_window, '_jump_playhead'):
                            from PySide6.QtCore import QTimer
                            QTimer.singleShot(0, lambda t=audio_ts: self.main_window._jump_playhead(t))
                        break
                return  # Block painting if jump shortcut was used

        # INVARIANT (Point 9, Decision 3A): Clicking a left-column timestamp [01:23] in
        # Side-by-Side mode seeks the audio preview and waveform playhead to that row.
        if event.button() == Qt.LeftButton and active_mods == Qt.KeyboardModifier.NoModifier and getattr(self, 'is_sbs_mode', False):
            for w in self._cached_visible_words:
                ts_rect = w.get('_ts_rect')
                if ts_rect and ts_rect.adjusted(-4, -2, 4, 2).contains(event.pos()):
                    self._jump_to_word_playhead(w)
                    event.accept()
                    return

        # 2A / Point 9 Decision 3A: Pure RMB opens the word context menu immediately
        # in both normal view and Side-by-Side view (edits/splits/deletes rebuild SBS rows cleanly).
        if event.button() == Qt.RightButton:
            hit_w = self._hit_word_strict(event.pos())
            if hit_w is not None and hit_w.get('type') != 'silence':
                g_pos = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else event.globalPos()
                self._open_word_context_menu(hit_w, g_pos)
                event.accept()
                return
            return

        # Prevent dual-button conflict while dragging
        if getattr(self, '_is_box_selecting', False) or getattr(self, '_is_painting', False) or getattr(self, '_is_text_selecting', False):
            return

        lmb_mode, _rmb_mode = self.get_mouse_modes()
        action_mode = lmb_mode if event.button() == Qt.LeftButton else None

        if action_mode == 'box':
            self._is_box_selecting = True
            self._active_box_btn = event.button()
            self._selection_start_pos = event.pos()
            self._selection_current_pos = event.pos()
            self._current_undo_action = {"type": "paint", "changes": {}}
            self.update()
        elif action_mode == 'text':
            hit_w = self._word_at_pos(event.pos())
            if hit_w:
                self._is_text_selecting = True
                self._active_text_btn = event.button()
                self._text_selection_start_word_id = hit_w['id']
                self._text_selection_current_word_id = hit_w['id']
                self._current_undo_action = {"type": "paint", "changes": {}}
                self.update()
        elif action_mode == 'brush':
            self._is_painting = True
            self._active_paint_btn = event.button()
            self._last_dragged_id = -1
            self._current_undo_action = {"type": "paint", "changes": {}}
            self._handle_mouse(event.pos())

    def mouseMoveEvent(self, event):
        if getattr(self, '_is_box_selecting', False) and (event.buttons() & getattr(self, '_active_box_btn', Qt.NoButton)):
            self._selection_current_pos = event.pos()
            try:
                scroll = getattr(self.main_window, 'scroll_area', None)
                if scroll is not None and hasattr(scroll, 'viewport') and scroll.viewport() is not None:
                    vp = scroll.viewport()
                    g_pos = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else event.globalPos()
                    vp_pt = vp.mapFromGlobal(g_pos)
                    vbar = scroll.verticalScrollBar()
                    if hasattr(vp_pt, 'y') and hasattr(vbar, 'setValue'):
                        if vp_pt.y() < 25:
                            vbar.setValue(vbar.value() - 15)
                        elif vp_pt.y() > vp.height() - 25:
                            vbar.setValue(vbar.value() + 15)
            except Exception:
                pass
            self.update()
        elif getattr(self, '_is_text_selecting', False) and (event.buttons() & getattr(self, '_active_text_btn', Qt.NoButton)):
            hit_w = self._word_at_pos(event.pos())
            if hit_w and hit_w['id'] != getattr(self, '_text_selection_current_word_id', None):
                self._text_selection_current_word_id = hit_w['id']
                self.update()
            try:
                scroll = getattr(self.main_window, 'scroll_area', None)
                if scroll is not None and hasattr(scroll, 'viewport') and scroll.viewport() is not None:
                    vp = scroll.viewport()
                    g_pos = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else event.globalPos()
                    vp_pt = vp.mapFromGlobal(g_pos)
                    vbar = scroll.verticalScrollBar()
                    if hasattr(vp_pt, 'y') and hasattr(vbar, 'setValue'):
                        if vp_pt.y() < 25:
                            vbar.setValue(vbar.value() - 15)
                        elif vp_pt.y() > vp.height() - 25:
                            vbar.setValue(vbar.value() + 15)
            except Exception:
                pass
        elif getattr(self, '_is_painting', False) and (event.buttons() & getattr(self, '_active_paint_btn', Qt.NoButton)):
            self._handle_mouse(event.pos())

    def mouseReleaseEvent(self, event):
        if getattr(self, '_is_box_selecting', False) and event.button() == getattr(self, '_active_box_btn', None):
            self._is_box_selecting = False
            self._active_box_btn = None
            self._finish_box_selection(event.pos())
            self._selection_start_pos = None
            self._selection_current_pos = None
            self.update()
        elif getattr(self, '_is_text_selecting', False) and event.button() == getattr(self, '_active_text_btn', None):
            self._is_text_selecting = False
            self._active_text_btn = None
            self._finish_text_selection()
            self._text_selection_start_word_id = None
            self._text_selection_current_word_id = None
            self.update()
        elif getattr(self, '_is_painting', False) and event.button() == getattr(self, '_active_paint_btn', None):
            self._is_painting = False
            self._active_paint_btn = None
            action = getattr(self, '_current_undo_action', None)
            if action and action.get('changes'):
                if hasattr(self.main_window, 'undo_manager'):
                    self.main_window.undo_manager.push(action)
                if hasattr(self.main_window, '_refresh_cut_preview'):
                    self.main_window._refresh_cut_preview()
                elif hasattr(self.main_window, 'waveform_timeline') and self.main_window.waveform_timeline:
                    self.main_window.waveform_timeline.set_words_data(self.words_data)
            self._current_undo_action = None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if getattr(self, '_is_box_selecting', False):
                self._is_box_selecting = False
                self._selection_start_pos = None
                self._selection_current_pos = None
                self._active_box_btn = None
                self._current_undo_action = None
                self.update()
                return
            if getattr(self, '_is_text_selecting', False):
                self._is_text_selecting = False
                self._active_text_btn = None
                self._text_selection_start_word_id = None
                self._text_selection_current_word_id = None
                self._current_undo_action = None
                self.update()
                return
        super().keyPressEvent(event)

# ==========================================
