#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: canvas/painter.py
ROLE: GUI Component Mixin (Green Zone)
DESCRIPTION:
High-performance QPainter rendering for TranscriptionCanvas including empty-canvas
opaque fills, search gradients, bridges, timestamps, active karaoke highlight,
RTL/LTR continuous strikethroughs, and selection overlays.
"""

import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QRadialGradient, QTransform

import config
from .helpers import merge_strikethrough_runs


class CanvasPainterMixin:
    """Painting and marker-color lookup methods for TranscriptionCanvas."""

    def paintEvent(self, event):
        _prefs, active_font, _metrics, _ts_font, _ts_metrics, _space_w, _line_height = self._get_font_and_metrics()
        now = time.time()
        fade_duration = getattr(self, '_current_fade_dur', 0.16)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        dirty = event.rect()
        # INVARIANT (Point 12A): WA_OpaquePaintEvent requires always painting dirty with BG_COLOR,
        # even when there are zero visible words, so ghost pixels never linger on load_data([]) or streaming start.
        p.fillRect(dirty, QColor(config.BG_COLOR))

        all_visible = self._cached_visible_words
        if not all_visible:
            return

        color_map = {
            'bad': (QColor(config.WORD_BAD_BG), QColor(config.WORD_BAD_FG)),
            'repeat': (QColor(config.WORD_REPEAT_BG), QColor(config.WORD_REPEAT_FG)),
            'typo': (QColor(config.WORD_TYPO_BG), QColor(config.WORD_TYPO_FG)),
            'inaudible': (QColor(config.WORD_INAUDIBLE_BG), QColor(config.WORD_INAUDIBLE_FG)),
        }

        cut_preview = self._cut_preview
        mw = self.main_window
        mark_inaudible = bool(mw.tgl_mark_inaudible.isChecked()) if (mw is not None and hasattr(mw, 'tgl_mark_inaudible')) else True
        show_typos = bool(mw.tgl_show_typos.isChecked()) if (mw is not None and hasattr(mw, 'tgl_show_typos')) else True
        normal_fg = QColor(config.WORD_NORMAL_FG)
        custom_color_cache = {}
        dimmed_bg_cache = {}

        def get_status(w):
            s = w.get('status')
            if s == 'inaudible' and not mark_inaudible:
                if w.get('manual_status') != 'inaudible' or w.get('is_auto', False):
                    return None
            if s == 'typo' and not show_typos:
                if w.get('manual_status') != 'typo' or w.get('is_auto', False):
                    return None
            return s

        def get_color_tuple(status_val):
            c = color_map.get(status_val)
            if c is not None:
                return c
            if status_val and str(status_val).startswith("custom_"):
                c = custom_color_cache.get(status_val)
                if c is None:
                    c_name = status_val.split("_")[1]
                    c = (QColor(config.RESOLVE_COLORS_HEX.get(c_name, "#ffffff")), QColor("#ffffff"))
                    custom_color_cache[status_val] = c
                return c
            return None

        def get_base_bg_fg(w):
            status = get_status(w)
            c_res = get_color_tuple(status)
            if c_res:
                bg, fg = c_res[0], c_res[1]
                if w.get('is_assembled_cut'):
                    key = (status, 'asm')
                    dbg = dimmed_bg_cache.get(key)
                    if dbg is None:
                        dbg = QColor(
                            int(bg.red() * 0.2 + 30 * 0.8),
                            int(bg.green() * 0.2 + 30 * 0.8),
                            int(bg.blue() * 0.2 + 30 * 0.8),
                            255,
                        )
                        dimmed_bg_cache[key] = dbg
                    bg = dbg
                elif cut_preview.get(w.get('id')) == 'cut':
                    key = (status, 'cut')
                    dbg = dimmed_bg_cache.get(key)
                    if dbg is None:
                        dbg = QColor(
                            int(bg.red() * 0.45 + 30 * 0.55),
                            int(bg.green() * 0.45 + 30 * 0.55),
                            int(bg.blue() * 0.45 + 30 * 0.55),
                            255,
                        )
                        dimmed_bg_cache[key] = dbg
                    bg = dbg
                return bg, fg, False
            return None, normal_fg, True

        p.setPen(Qt.NoPen)

        clip = self._get_clip_rect()
        target_clip = clip.intersected(dirty) if dirty.isValid() else clip

        # Separator lines (O(log R) bisect lookup, Point 12B)
        p.setPen(QPen(QColor("#333333"), 1))
        is_sbs = getattr(self, 'is_sbs_mode', False)
        clip_top = target_clip.top() - 2
        clip_bot = target_clip.bottom() + 2
        margin_x = config.S(20)
        for sep_y in self._query_separator_ys(clip_top, clip_bot):
            if is_sbs:
                mid = self.width() // 2
                p.drawLine(margin_x, sep_y, mid - margin_x, sep_y)
                p.drawLine(mid + margin_x, sep_y, self.width() - margin_x, sep_y)
            else:
                p.drawLine(margin_x, sep_y, self.width() - margin_x, sep_y)

        p.setPen(Qt.NoPen)

        # INVARIANT (Point 12B): Query full Y-band (not tight X-only clip) so partial dirty-rect
        # repaints ALWAYS include adjacent same-row words and never clip PASS 2 bridges,
        # PASS 3.5 continuous strikethroughs, or PASS 0 search gradient groups.
        band_top = target_clip.top() - 4
        band_bot = target_clip.bottom() + 4
        band_candidates = self._query_visible_words_y(band_top, band_bot)
        visible_words = [
            w for w in band_candidates
            if w['_rect'].bottom() >= band_top and w['_rect'].top() <= band_bot
        ]
        if not visible_words:
            return

        # Clear per-frame keys on culled visible words
        for w in visible_words:
            for key in ('_search_brush', '_search_fg', '_is_bold'):
                w.pop(key, None)

        groups = []
        curr_group = []
        curr_state = None

        for w in visible_words:
            if '_rect' not in w:
                continue
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue

            search_state = 'active' if w.get('_search_active') else ('match' if w.get('_search_match') else None)
            bg_color, _, _ = get_base_bg_fg(w)
            state = (search_state, bg_color) if search_state else None

            if state:
                if curr_state == state and curr_group and w['_rect'].y() == curr_group[-1]['_rect'].y():
                    curr_group.append(w)
                else:
                    if curr_group:
                        groups.append((curr_group, curr_state[0]))
                    curr_group = [w]
                    curr_state = state
            else:
                if curr_group:
                    groups.append((curr_group, curr_state[0]))
                curr_group = []
                curr_state = None
        if curr_group:
            groups.append((curr_group, curr_state[0]))

        def get_dimmed_center(color):
            h, s, v, a = color.getHsv()
            if h == -1:
                h = 0
            return QColor.fromHsv(h, s, max(0, int(v * 0.90)), a)

        def get_dimmed_edge(color):
            h, s, v, a = color.getHsv()
            if h == -1:
                h = 0
            return QColor.fromHsv(h, s, max(0, int(v * 0.70)), a)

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
                active_line_rect = QRectF(0, r0.top() - 4, self.width(), r0.height() + 8)
                if is_neutral:
                    active_line_color = QColor(255, 200, 50, 15)
                else:
                    active_line_color = QColor(bg.red(), bg.green(), bg.blue(), 18)

            if is_neutral:
                p.setBrush(QColor(255, 140, 0, 120) if is_active else QColor(255, 200, 50, 60))
                p.drawRoundedRect(QRectF(min_x - 2, r0.top() - 1, (max_x - min_x) + 4, r0.height() + 2), 3, 3)
                for w in grp_words:
                    w['_search_fg'] = fg
                    w['_is_bold'] = False
            else:
                center_x = (min_x + max_x) / 2.0
                center_y = r0.center().y()
                half_w = max(1.0, (max_x - min_x) / 2.0 + 6)
                half_h = max(1.0, r0.height() / 2.0 + 1)

                grad = QRadialGradient(0, 0, 1.0)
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

        # PASS 0: Active line highlight
        if active_line_rect and active_line_color:
            p.setPen(Qt.NoPen)
            p.setBrush(active_line_color)
            p.drawRect(active_line_rect)

        # PASS -1: Script backgrounds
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

        inline_wid = getattr(self, '_inline_edit_word_id', None)
        has_inline_box = (
            inline_wid is not None
            and getattr(self, '_inline_container', None) is not None
        )

        def is_word_being_edited(w):
            return has_inline_box and w.get('id') == inline_wid

        p.setPen(Qt.NoPen)
        # PASS 1: Base backgrounds
        pill_rad = config.S(5)
        expand_search = config.S(6)
        expand_normal = config.S(3)
        bridge_pad = config.S(5)
        inline_edit_wid = getattr(self, '_inline_edit_word_id', None)
        for w in visible_words:
            if '_rect' not in w or w.get('is_script_word') or w.get('is_script_bg') or is_word_being_edited(w):
                continue
            if inline_edit_wid is not None and w.get('id') == inline_edit_wid:
                continue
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

        # PASS 2: Sharp bridges
        p.setPen(Qt.NoPen)
        for i in range(len(visible_words) - 1):
            w1 = visible_words[i]
            w2 = visible_words[i + 1]
            if '_rect' not in w1 or '_rect' not in w2 or is_word_being_edited(w1) or is_word_being_edited(w2):
                continue
            if inline_edit_wid is not None and (w1.get('id') == inline_edit_wid or w2.get('id') == inline_edit_wid):
                continue
            if w1['_rect'].y() != w2['_rect'].y():
                continue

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
                    bridge_rect = QRectF(
                        left_rect.right() - bridge_pad,
                        left_rect.y(),
                        right_rect.left() - left_rect.right() + (bridge_pad * 2),
                        left_rect.height(),
                    )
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

        cut_items = []

        inline_edit_wid = getattr(self, '_inline_edit_word_id', None)
        ctx_menu_wid = getattr(self, '_context_menu_word_id', None)

        for w in visible_words:
            if w.get('is_script_bg'):
                continue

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
                # INVARIANT (Point 12A): Script words interrupt cut runs so
                # strikethroughs never bridge across kept or script tokens.
                if cut_items and cut_items[-1] is not None:
                    cut_items.append(None)
                if alpha < 1.0:
                    p.setOpacity(1.0)
                continue

            is_being_edited = is_word_being_edited(w)
            if is_being_edited:
                if cut_items and cut_items[-1] is not None:
                    cut_items.append(None)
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
            elif ctx_menu_wid is not None and w.get('id') == ctx_menu_wid:
                p.save()
                p.setRenderHint(QPainter.Antialiasing, True)
                p.setBrush(QColor(255, 255, 255, 34))
                p.setPen(Qt.NoPen)
                cx_pad, cy_pad = config.S(3), config.S(1)
                ctx_rect = w['_rect'].adjusted(-cx_pad, -cy_pad, cx_pad, cy_pad)
                p.drawRoundedRect(ctx_rect, config.S(3), config.S(3))
                p.restore()

            if inline_edit_wid is not None and w.get('id') == inline_edit_wid:
                if cut_items and cut_items[-1] is not None:
                    cut_items.append(None)
                if alpha < 1.0:
                    p.setOpacity(1.0)
                continue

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
                cut_items.append({
                    'mid_y': int(w['_rect'].center().y()) + 1,
                    'left': int(w['_rect'].left()),
                    'right': int(w['_rect'].right()),
                    'color': final_fg,
                    'color_key': final_fg.name(QColor.HexArgb),
                })
            elif cut_items and cut_items[-1] is not None:
                # INVARIANT (Point 12A): Break strikethrough runs at every kept
                # word so continuous lines never bridge short tokens (e.g. "a",
                # "I", "w", "z", "i", or RTL "و") within max_gap.
                cut_items.append(None)

            if alpha < 1.0:
                p.setOpacity(1.0)

        # PASS 3.5: Merged Continuous Strikethroughs (LTR & RTL, color-isolated)
        if cut_items:
            cut_runs = merge_strikethrough_runs(
                cut_items,
                y_tol=config.S(3),
                max_gap=config.S(45),
            )
            strike_w = max(1.0, 1.5 * config.SCALE_FACTOR)
            for run in cut_runs:
                p.setPen(QPen(run.get('color') or QColor("#8a8a8a"), strike_w))
                p.drawLine(run['start_x'], run['mid_y'], run['end_x'], run['mid_y'])

        # PASS 3.6: Option 1 subtle 3-dash vertical bar micro-markers for non-destructively hidden words
        marker_hitboxes = getattr(self, '_hidden_marker_hitboxes', None)
        if marker_hitboxes:
            hovered_m_idx = getattr(self, '_hovered_hidden_marker_idx', -1)
            cand_m_indices = self._query_hidden_marker_indices_y(target_clip.top(), target_clip.bottom())
            if cand_m_indices:
                p.save()
                p.setRenderHint(QPainter.Antialiasing, True)
                for m_idx in cand_m_indices:
                    if m_idx < 0 or m_idx >= len(marker_hitboxes):
                        continue
                    marker = marker_hitboxes[m_idx]
                    m_rect = marker.get('rect')
                    if m_rect is None or not target_clip.intersects(m_rect):
                        continue
                    is_hov = (m_idx == hovered_m_idx)
                    cx = float(marker['cx'])
                    top_y = float(marker['top_y'])
                    bot_y = float(marker['bot_y'])
                    mh = max(8.0, bot_y - top_y)
                    cached_m = getattr(self, '_cached_metrics', None)
                    if cached_m is not None:
                        asc = float(cached_m.ascent())
                        desc = float(cached_m.descent())
                        line_mid = top_y + (mh - desc) * 0.56
                        bar_h = max(float(config.S(11)), min(mh * 0.64, asc * 0.92))
                    else:
                        line_mid = top_y + mh * 0.46
                        bar_h = max(float(config.S(11)), mh * 0.64)
                    bar_top = line_mid - bar_h * 0.5
                    bar_bot = line_mid + bar_h * 0.5

                    # 3 crisp vertical dashes with exact 50/50 dash-to-gap height (3 dashes + 2 gaps = 5 equal units)
                    total_h = max(6.0, bar_bot - bar_top)
                    unit = max(2.0, round(total_h / 5.0))
                    span_h = unit * 5.0
                    start_y = round(line_mid - span_h * 0.5)

                    if is_hov:
                        halo_half_w = min(
                            max(3.5, float(config.S(4.0))),
                            max(3.5, (float(m_rect.width()) - 1.0) / 2.0),
                        )
                        halo_w = halo_half_w * 2.0
                        halo_pad_y = max(2.0, float(config.S(2.5)))
                        halo_rect = QRectF(
                            cx - halo_half_w,
                            start_y - halo_pad_y,
                            halo_w,
                            span_h + halo_pad_y * 2.0,
                        )
                        p.setPen(Qt.NoPen)
                        p.setBrush(QColor(92, 225, 146, 36))
                        p.drawRoundedRect(halo_rect, halo_half_w, halo_half_w)
                        pen_col = QColor("#5ce192")
                        dash_w = max(1.8, float(config.S(1.9)))
                    else:
                        pen_col = QColor("#7e8896")
                        dash_w = max(1.6, float(config.S(1.7)))

                    p.setPen(Qt.NoPen)
                    p.setBrush(pen_col)
                    dash_r = min(dash_w * 0.45, unit * 0.25)
                    for d_i in range(3):
                        seg_y = start_y + d_i * (unit * 2.0)
                        p.drawRoundedRect(QRectF(cx - dash_w * 0.5, seg_y, dash_w, unit), dash_r, dash_r)
                p.restore()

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
        elif (
            getattr(self, '_is_text_selecting', False)
            and getattr(self, '_text_selection_start_word_id', None) is not None
            and getattr(self, '_text_selection_current_word_id', None) is not None
        ):
            start_id = self._text_selection_start_word_id
            curr_id = self._text_selection_current_word_id
            marker_col = self.get_current_marker_color()
            fill_color = QColor(marker_col.red(), marker_col.green(), marker_col.blue(), 85)
            border_color = QColor(marker_col.red(), marker_col.green(), marker_col.blue(), 230)

            p.save()
            p.setRenderHint(QPainter.Antialiasing, False)
            p.setPen(QPen(border_color, 1.0, Qt.SolidLine))
            p.setBrush(QBrush(fill_color))

            # INVARIANT (Point 12B): Resolve selection endpoints in O(1) via _vis_id_to_idx and
            # iterate only the already-culled viewport visible_words so 30k-word drags stay fast.
            self._ensure_spatial_index()
            vis_id_map = self._vis_id_to_idx
            s_idx = vis_id_map.get(start_id, -1)
            c_idx = vis_id_map.get(curr_id, -1)
            if s_idx >= 0 and c_idx >= 0:
                lo_i, hi_i = (s_idx, c_idx) if s_idx <= c_idx else (c_idx, s_idx)
                selected_words = []
                for w in visible_words:
                    if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                        continue
                    wid = w.get('id')
                    if wid is None:
                        continue
                    w_vidx = vis_id_map.get(wid, -1)
                    if lo_i <= w_vidx <= hi_i:
                        selected_words.append(w)
            else:
                min_id = min(start_id, curr_id)
                max_id = max(start_id, curr_id)
                selected_words = [
                    w for w in visible_words
                    if min_id <= w.get('id', -1) <= max_id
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
