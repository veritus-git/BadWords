#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: canvas/layout.py
ROLE: GUI Component Mixin (Green Zone)
DESCRIPTION:
Font/metric caching, incremental streaming layout, viewport culling, and
full standard / RTL / Side-by-Side layout calculation for TranscriptionCanvas.
"""

from PySide6.QtCore import QRect
from PySide6.QtGui import QFont, QFontMetrics

import config
from .helpers import (
    detect_rtl_mode,
    filter_visible_words,
    format_segment_timestamp,
    group_hidden_words_by_seam,
    merge_manual_marks_into_words,
)


class CanvasLayoutMixin:
    """Layout, font-caching, streaming, and viewport-culling methods for TranscriptionCanvas."""

    def _get_font_and_metrics(self):
        """Returns cached QFont, QFontMetrics, and layout metrics without reading disk."""
        if (
            self._cached_editor_font is None
            or self._cached_metrics is None
            or getattr(self, '_cached_prefs', None) is None
        ):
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
            self._cached_line_height,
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
        self._close_inline_editor(commit=False)
        self._located_word_id = None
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
        if vbar.maximum() > 0 and value >= vbar.maximum() - 15:
            self._follow_tail_scroll = True
        elif value < vbar.maximum() - 35:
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
        """Incrementally reveals and lays out tokens immediately with scaled margins matching _calculate_layout."""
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
                if (
                    tw.get('text') != cw.get('text')
                    or status_diff
                    or tw.get('is_segment_start') != cw.get('is_segment_start')
                ):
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

        # INVARIANT (Point 12A): Use scaled margins matching _calculate_layout so streamed
        # paragraphs stay 1:1 aligned across 75%-200% scale with zero jump on finalization.
        prefs, _active_font, metrics, _ts_font, ts_metrics, space_w, line_height = self._get_font_and_metrics()
        margin_x = config.S(20)
        half_margin = config.S(10)
        line_vpad = config.S(4)
        ts_extra_gap = config.S(5)
        max_w = self.width() - config.S(40)
        view_mode = prefs.get('view_mode', 'segmented')
        precise_ts = prefs.get('timestamp_precise', config.DEFAULT_SETTINGS['timestamp_precise'])

        if curr_len > 0 and '_rect' in self.words_data[-1]:
            prev_rect = self.words_data[-1]['_rect']
            cx = prev_rect.right() + space_w + 1
            cy = prev_rect.top()
        else:
            cx = margin_x
            cy = margin_x

        dirty_rects = []
        rect_h = metrics.height() + line_vpad

        for w in tokens_to_add:
            w.pop('_ts_rect', None)
            w.pop('_ts_text', None)
            w.pop('_ts_calc_w', None)
            w.pop('_separator_y', None)

            if view_mode == 'segmented' and w.get('is_segment_start'):
                if cx > margin_x:
                    cy += line_height
                if cy > margin_x:
                    w['_separator_y'] = cy + half_margin
                    dirty_rects.append(QRect(0, cy + max(1, half_margin - config.S(2)), self.width(), config.S(6)))
                    cy += margin_x
                cx = margin_x

                ts_text = format_segment_timestamp(w.get('start', 0), precise=precise_ts)
                w['_ts_text'] = ts_text
                ts_w = w.get('_ts_calc_w')
                if ts_w is None:
                    ts_w = ts_metrics.horizontalAdvance(ts_text)
                    w['_ts_calc_w'] = ts_w

                w['_ts_rect'] = QRect(cx, cy, ts_w, rect_h)
                dirty_rects.append(w['_ts_rect'])
                cx += ts_w + space_w + ts_extra_gap

            is_inaudible = w.get('is_inaudible') or w.get('type') == 'inaudible'
            raw_text = "(...)" if is_inaudible else w.get('text', '')
            w['_display_text'] = raw_text
            word_w = w.get('_calc_w')
            if word_w is None:
                word_w = metrics.horizontalAdvance(raw_text)
                w['_calc_w'] = word_w

            if cx + word_w > max_w and cx > margin_x:
                cx = margin_x
                cy += line_height

            w['_rect'] = QRect(cx, cy, word_w, rect_h)
            dirty_rects.append(w['_rect'])
            cx += word_w + space_w

            self.words_data.append(w)

        self._cached_visible_words = self.words_data

        needed_h = cy + line_height + config.S(40)
        if needed_h > self.minimumHeight():
            self.setMinimumHeight(needed_h + config.S(250))
            if getattr(self, '_follow_tail_scroll', False):
                scroll = getattr(self.main_window, 'scroll_area', None)
                if scroll:
                    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())

        if dirty_rects:
            top_y = min(r.top() for r in dirty_rects) - config.S(4)
            bot_y = max(r.bottom() for r in dirty_rects) + config.S(4)
            dirty_rect = QRect(0, max(0, top_y), self.width(), (bot_y - top_y) + config.S(8))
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
        """Returns a filtered list of only the words that should physically render."""
        show_hidden_start = bool(getattr(self.main_window, 'show_hidden_start', False))
        show_inaudible = True
        if hasattr(self.main_window, 'tgl_show_inaudible'):
            show_inaudible = bool(self.main_window.tgl_show_inaudible.isChecked())
        return filter_visible_words(
            self.words_data,
            show_hidden_start=show_hidden_start,
            show_inaudible=show_inaudible,
        )

    def _get_clip_rect(self):
        """Returns the visible viewport rect in canvas coordinates with vertical buffer."""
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
                buf = 400
                return QRect(x_off, max(0, y_off - buf), vp_w, vp_h + buf * 2)
        except Exception:
            pass
        return self.rect()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not event.oldSize().isValid() or event.oldSize().width() != event.size().width():
            self._calculate_layout()

    def _get_hidden_marker_seam_next_ids(self, visible_words: list, prefs: dict) -> set:
        """Returns id(w) of visible words that immediately follow a hidden-word seam."""
        if not bool((prefs or {}).get('show_hidden_word_markers', True)):
            return set()
        if not self.words_data or not isinstance(self.words_data[0], dict):
            return set()
        hidden_words = self.words_data[0].get('meta_hidden_words')
        if not isinstance(hidden_words, list) or not hidden_words:
            return set()
        groups = group_hidden_words_by_seam(visible_words, hidden_words)
        return {
            id(g['next_word'])
            for g in groups
            if isinstance(g.get('prev_word'), dict) and isinstance(g.get('next_word'), dict)
        }

    def _compute_hidden_word_markers(self, visible_words: list, prefs: dict, is_rtl: bool, space_w: int, line_height: int, is_sbs: bool = False) -> None:
        """Computes non-intrusive micro-marker hitboxes in inter-word gaps without altering _cached_visible_words."""
        self._hidden_marker_hitboxes = []
        self._hovered_hidden_marker_idx = -1
        if not bool((prefs or {}).get('show_hidden_word_markers', True)):
            return
        if not self.words_data or not isinstance(self.words_data[0], dict):
            return
        hidden_words = self.words_data[0].get('meta_hidden_words')
        if not isinstance(hidden_words, list) or not hidden_words:
            return

        groups = group_hidden_words_by_seam(visible_words, hidden_words)
        if not groups:
            return

        margin_x = config.S(20)
        marker_gap = config.S(6)
        min_x_clamp = max(config.S(4), margin_x - config.S(10))
        max_x_clamp = max(min_x_clamp, self.width() - config.S(4))
        row_tol = max(4, line_height // 3)
        edge_step = max(config.S(4), marker_gap // 2 + config.S(1))

        for grp in groups:
            prev_w = grp.get('prev_word')
            next_w = grp.get('next_word')
            pr = prev_w.get('_rect') if isinstance(prev_w, dict) else None
            nr = next_w.get('_rect') if isinstance(next_w, dict) else None

            if pr is not None and nr is not None and abs(pr.top() - nr.top()) <= row_tol:
                if nr.left() >= pr.right() - 2:
                    mx = (pr.right() + nr.left()) // 2
                    gap_w = max(0, nr.left() - pr.right())
                elif pr.left() >= nr.right() - 2:
                    mx = (nr.right() + pr.left()) // 2
                    gap_w = max(0, pr.left() - nr.right())
                else:
                    mx = (pr.right() + nr.left()) // 2
                    gap_w = 0
                top_y = min(pr.top(), nr.top())
                bot_y = max(pr.bottom(), nr.bottom())
                half_w = max(config.S(4), min(config.S(7), gap_w // 2))
            elif nr is not None:
                mx = (nr.right() + edge_step) if is_rtl else (nr.left() - edge_step)
                top_y = nr.top()
                bot_y = nr.bottom()
                half_w = max(config.S(3), min(config.S(5), edge_step - 1))
            elif pr is not None:
                mx = (pr.left() - edge_step) if is_rtl else (pr.right() + edge_step)
                top_y = pr.top()
                bot_y = pr.bottom()
                half_w = max(config.S(3), min(config.S(5), edge_step - 1))
            else:
                continue

            if is_sbs:
                sbs_min = max(min_x_clamp, self.width() // 2 + config.S(2))
                mx = max(sbs_min, min(max_x_clamp, int(mx)))
            else:
                mx = max(min_x_clamp, min(max_x_clamp, int(mx)))

            # Keep hitbox strictly inside the gap between adjacent same-row word rects
            rx_left = int(mx - half_w)
            rx_right = int(mx + half_w)
            if pr is not None and nr is not None and abs(pr.top() - nr.top()) <= row_tol:
                if nr.left() > pr.right() + 2:
                    rx_left = max(rx_left, pr.right() + 1)
                    rx_right = min(rx_right, nr.left() - 1)
                elif pr.left() > nr.right() + 2:
                    rx_left = max(rx_left, nr.right() + 1)
                    rx_right = min(rx_right, pr.left() - 1)
            hit_w = max(2, rx_right - rx_left)

            mh = max(config.S(16), int(bot_y - top_y))
            self._hidden_marker_hitboxes.append({
                "rect": QRect(rx_left, int(top_y), hit_w, mh),
                "cx": int(mx),
                "top_y": int(top_y),
                "bot_y": int(top_y + mh),
                "entries": grp["entries"],
                "seam_index": grp["seam_index"],
            })

    def _calculate_layout(self, *, close_inline: bool = True):
        self._in_layout_calc = True
        try:
            if close_inline and not getattr(self, '_inline_relayout_active', False):
                self._close_inline_editor(commit=False, relayout=False)
            self._calculate_layout_impl()
        finally:
            self._in_layout_calc = False

    def _calculate_layout_impl(self):
        if not hasattr(self, 'words_data') or not self.words_data:
            self._cached_visible_words = []
            self._hidden_marker_hitboxes = []
            self._hovered_hidden_marker_idx = -1
            return

        words_to_clean = []
        if hasattr(self, 'words_data') and self.words_data:
            words_to_clean.extend(self.words_data)
        if hasattr(self, '_cached_visible_words') and self._cached_visible_words:
            words_to_clean.extend(self._cached_visible_words)

        for w in words_to_clean:
            w.pop('_ts_rect', None)
            w.pop('_ts_text', None)
            w.pop('_ts_calc_w', None)
            w.pop('_separator_y', None)

        prefs, active_font, metrics, _ts_font, ts_metrics, space_w, line_height = self._get_font_and_metrics()
        view_mode = prefs.get('view_mode', 'segmented')
        precise_ts = prefs.get('timestamp_precise', config.DEFAULT_SETTINGS['timestamp_precise'])
        is_rtl = detect_rtl_mode(prefs, self.words_data)

        margin_x = config.S(20)
        half_margin = config.S(10)
        line_vpad = config.S(4)
        ts_extra_gap = config.S(5)
        max_w = self.width() - config.S(40)
        x = max_w if is_rtl else margin_x
        y = margin_x

        is_sbs = getattr(self, 'is_sbs_mode', False)

        if is_sbs and hasattr(self, 'sbs_rows'):
            for w in self.words_data:
                for key in ('_rect', '_ts_rect', '_display_text', '_ts_text', '_ts_calc_w', '_separator_y'):
                    w.pop(key, None)

            visible_words = []
            right_start_x = self.width() // 2 + half_margin
            max_w = self.width() - margin_x

            sample_ts = "[00:00.000]" if precise_ts else "[00:00]"
            ts_base_w = ts_metrics.horizontalAdvance(sample_ts)
            default_script_start_x = margin_x + ts_base_w + half_margin
            default_script_w = (self.width() // 2 - margin_x) - default_script_start_x

            cue_font = QFont(active_font)
            cue_font.setItalic(True)
            cue_metrics = QFontMetrics(cue_font)

            show_inaudible = True
            if hasattr(self.main_window, 'tgl_show_inaudible'):
                show_inaudible = self.main_window.tgl_show_inaudible.isChecked()

            sbs_marker_gap = config.S(6)
            sbs_pre_vis = []
            for r_pre in self.sbs_rows:
                for tok_pre in r_pre.get("transcript_tokens", []):
                    ow_pre = tok_pre.get("original_word")
                    if not ow_pre:
                        continue
                    if not show_inaudible and (
                        tok_pre.get("is_inaudible")
                        or ow_pre.get('is_inaudible')
                        or ow_pre.get('type') == 'inaudible'
                    ):
                        continue
                    sbs_pre_vis.append(ow_pre)
            sbs_seam_next_ids = self._get_hidden_marker_seam_next_ids(sbs_pre_vis, prefs)

            for row in self.sbs_rows:
                script_text = row.get("script_text", "")
                raw_trans_toks = row.get("transcript_tokens", [])

                # INVARIANT (Point 9, Decision 3A): Filter inaudible tokens non-destructively
                # during layout so toggling 'Show inaudible fragments' OFF and back ON restores (...).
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

                if y > margin_x:
                    if is_interruption:
                        y += half_margin
                    else:
                        y += margin_x
                        visible_words.append({'_separator_y': y - half_margin})

                row_start_y = y
                x = max_w if is_rtl else right_start_x

                script_start_x = default_script_start_x
                script_w = default_script_w

                if trans_toks:
                    ts_text = format_segment_timestamp(trans_toks[0].get('start', 0), precise=precise_ts)
                    w_ts = trans_toks[0].get("original_word")
                    if w_ts:
                        w_ts['_ts_text'] = f"\u202A\u2068{ts_text}\u2069\u202C" if is_rtl else ts_text
                        ts_w = ts_metrics.horizontalAdvance(w_ts['_ts_text'])
                        w_ts['_ts_rect'] = QRect(margin_x, y, ts_w, metrics.height() + line_vpad)
                        script_start_x = margin_x + ts_w + half_margin
                        script_w = (self.width() // 2 - margin_x) - script_start_x

                prev_status = None
                force_newline = False

                for tok in trans_toks:
                    w = tok.get("original_word")
                    if not w:
                        continue

                    curr_status = w.get("status")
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
                    inline_wid = getattr(self, '_inline_edit_word_id', None)
                    if inline_wid is not None and w.get('id') == inline_wid:
                        reserve_w = int(getattr(self, '_inline_edit_reserve_w', 0) or 0)
                        if reserve_w > word_w:
                            word_w = reserve_w
                    lead_gap = sbs_marker_gap if id(w) in sbs_seam_next_ids else 0

                    if is_rtl:
                        if x - lead_gap - word_w < right_start_x and x < max_w:
                            x = max_w
                            y += line_height
                        x -= (lead_gap + word_w)
                        w['_rect'] = QRect(x, y, word_w, metrics.height() + line_vpad)
                        x -= space_w
                    else:
                        if x + lead_gap + word_w > max_w and x > right_start_x:
                            x = right_start_x
                            y += line_height
                        x += lead_gap
                        w['_rect'] = QRect(x, y, word_w, metrics.height() + line_vpad)
                        x += word_w + space_w

                    visible_words.append(w)

                    if curr_status == "repeat" and raw_text.endswith((".", "?", "!", "...")):
                        force_newline = True
                    else:
                        force_newline = False
                    prev_status = curr_status

                transcript_h = (y + line_height) - row_start_y

                script_kind = row.get("script_kind")
                script_y = row_start_y
                sx = script_start_x
                # INVARIANT (Point 9): Wrap left script column to actual remaining width script_w
                # so precise/long timestamps never push text across the center divider.
                effective_script_w = max(config.S(40), script_w)

                script_words = script_text.split()
                # INVARIANT (Compare v2.5, Decision 2A): Track inline [...] director cues
                # so they render muted grey italic without yellow missing highlights.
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
                        'script_kind': "director_note" if is_cue_word else script_kind,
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
                        '_rect': bg_rect,
                    })

                    if script_kind == "missing":
                        placeholder = self.main_window.txt("sbs_skipped")
                        pw = metrics.horizontalAdvance(placeholder)
                        rx = (max_w - pw) if is_rtl else right_start_x
                        visible_words.append({
                            'text': placeholder,
                            '_display_text': placeholder,
                            '_rect': QRect(rx, row_start_y + (row_h - metrics.height()) // 2, pw, metrics.height() + line_vpad),
                            'is_script_placeholder': True,
                            'script_kind': "improv_gap",
                        })

                y = row_start_y + row_h

            self._cached_visible_words = visible_words
            self._compute_hidden_word_markers(visible_words, prefs, is_rtl, space_w, line_height, is_sbs=True)
            self.setMinimumHeight(y + line_height + config.S(40))
            return

        if hasattr(self, 'sbs_editors'):
            for ed in self.sbs_editors:
                ed.hide()

        visible_words = self._get_visible_words()
        self._cached_visible_words = visible_words
        marker_gap = config.S(6)
        seam_next_ids = self._get_hidden_marker_seam_next_ids(visible_words, prefs)

        for w in visible_words:
            w.pop('_ts_rect', None)
            w.pop('_ts_text', None)
            w.pop('_ts_calc_w', None)
            w.pop('_separator_y', None)

            if view_mode == 'segmented' and w.get('is_segment_start'):
                has_advanced = (x < max_w) if is_rtl else (x > margin_x)
                if has_advanced:
                    y += line_height
                if y > margin_x:
                    w['_separator_y'] = y + half_margin
                    y += margin_x
                x = max_w if is_rtl else margin_x

                ts_text = format_segment_timestamp(w.get('start', 0), precise=precise_ts)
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

            is_inaudible = w.get('is_inaudible') or w.get('type') == 'inaudible'
            raw_text = "(...)" if is_inaudible else w.get('text', '')

            display_text = w.get('_display_text')
            if display_text is None:
                display_text = f"\u202B\u2068{raw_text}\u2069\u202C" if is_rtl else raw_text
                w['_display_text'] = display_text

            word_w = w.get('_calc_w')
            if word_w is None:
                word_w = metrics.horizontalAdvance(display_text)
                w['_calc_w'] = word_w
            inline_wid = getattr(self, '_inline_edit_word_id', None)
            if inline_wid is not None and w.get('id') == inline_wid:
                reserve_w = int(getattr(self, '_inline_edit_reserve_w', 0) or 0)
                if reserve_w > word_w:
                    word_w = reserve_w
            lead_gap = marker_gap if id(w) in seam_next_ids else 0

            if is_rtl:
                if x - lead_gap - word_w < margin_x and x < max_w:
                    x = max_w
                    y += line_height
                x -= (lead_gap + word_w)
                w['_rect'] = QRect(x, y, word_w, metrics.height() + line_vpad)
                x -= space_w
            else:
                if x + lead_gap + word_w > max_w and x > margin_x:
                    x = margin_x
                    y += line_height
                x += lead_gap
                w['_rect'] = QRect(x, y, word_w, metrics.height() + line_vpad)
                x += word_w + space_w

        self._compute_hidden_word_markers(visible_words, prefs, is_rtl, space_w, line_height, is_sbs=False)
        self.setMinimumHeight(y + line_height + config.S(40))
