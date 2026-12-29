#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: canvas/interaction.py
ROLE: GUI Component Mixin (Green Zone)
DESCRIPTION:
Mouse/keyboard interaction, text/box/brush selection modes, safe undo capture
for non-contiguous IDs, playhead jump-to-word, and located-word highlighting.
"""

import html
import time

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication

import config
from .helpers import collect_inaudible_run_indices, format_segment_timestamp, resolve_word_list_index


class CanvasInteractionMixin:
    """Mouse, keyboard, selection, and playhead-jump methods for TranscriptionCanvas."""

    def get_mouse_modes(self):
        """Returns (lmb_mode, rmb_mode). Under 2A, LMB handles selection and RMB is dedicated to the context menu."""
        prefs = getattr(self.main_window.engine, 'load_preferences', lambda: {})() or {}
        lmb = prefs.get('mouse_lmb_mode', 'text')
        if lmb not in ('text', 'box', 'brush'):
            lmb = 'text'
        return lmb, 'none'

    def _word_at_pos(self, pos):
        """Finds the transcription word under or closest to the given QPoint in O(1) via Y-buckets."""
        px, py = pos.x(), pos.y()
        # (py - cy)^2 * 6 <= 25000 => |py - cy| <= 64.55px; +/-75px guarantees exact equivalence.
        candidates = self._query_visible_words_y(py - 75, py + 75)
        for w in candidates:
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue
            rect = w.get('_rect')
            if rect and rect.adjusted(-4, -2, 4, 2).contains(pos):
                return w
        best_w = None
        min_dist = float('inf')
        for w in candidates:
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue
            rect = w.get('_rect')
            if not rect:
                continue
            cx = rect.center().x()
            cy = rect.center().y()
            dist = (py - cy) ** 2 * 6 + (px - cx) ** 2
            if dist < min_dist:
                min_dist = dist
                best_w = w
        if min_dist <= 25000:
            return best_w
        return None

    def _hit_hidden_marker_idx(self, pos) -> int:
        """Returns index into _hidden_marker_hitboxes if pos hits a hidden-word micro-marker, else -1."""
        hitboxes = getattr(self, '_hidden_marker_hitboxes', None)
        if not hitboxes:
            return -1
        py = pos.y()
        for idx in self._query_hidden_marker_indices_y(py - 2, py + 2):
            if 0 <= idx < len(hitboxes):
                rect = hitboxes[idx].get('rect')
                if rect is not None and rect.contains(pos):
                    return idx
        return -1

    def _format_hidden_marker_tooltip(self, marker: dict) -> str:
        mw = getattr(self, 'main_window', None)
        txt_fn = getattr(mw, 'txt', lambda _k, d='': d)
        entries = list((marker or {}).get('entries') or [])
        if not entries:
            return ""
        ts_str = format_segment_timestamp(entries[0].get('start', 0.0), precise=False).strip("[]")
        if len(entries) == 1:
            txt_val = str(entries[0].get('text', '')).strip() or "(...)"
            if len(txt_val) > 36:
                txt_val = txt_val[:35] + "..."
            tpl = txt_fn(
                "tt_hidden_marker_single",
                'Hidden from text (audio unchanged): "{text}" [{ts}] - click to restore',
            )
            return tpl.replace("{text}", html.escape(txt_val)).replace("{ts}", ts_str)
        joined = " ".join(str(e.get('text', '')).strip() or "(...)" for e in entries)
        if len(joined) > 42:
            joined = joined[:41] + "..."
        tpl = txt_fn(
            "tt_hidden_marker_multi",
            'Hidden from text ({count} words, {ts}): "{text}" - click to restore',
        )
        return tpl.replace("{count}", str(len(entries))).replace("{ts}", ts_str).replace("{text}", html.escape(joined))

    def _clear_hidden_marker_hover(self) -> None:
        self._last_hidden_tip_key = None
        if getattr(self, '_hovered_hidden_marker_idx', -1) != -1:
            self._hovered_hidden_marker_idx = -1
            self.setCursor(Qt.ArrowCursor)
            self._hide_canvas_tooltip()
            self.update()

    def _hit_word_strict(self, pos):
        """Returns the exact visible transcript word or (...) token directly under pos in O(1)."""
        py = pos.y()
        for w in self._query_visible_words_y(py - 12, py + 12):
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

        if target_id is not None:
            self._ensure_spatial_index()
            vis_idx = self._vis_id_to_idx.get(target_id)
            if vis_idx is not None and 0 <= vis_idx < len(self._cached_visible_words):
                cand = self._cached_visible_words[vis_idx]
                if cand is word_obj or cand.get('id') == target_id:
                    target_w = cand
        if target_w is None:
            for w in self._cached_visible_words:
                if w is word_obj or (target_id is not None and w.get('id') == target_id):
                    target_w = w
                    break
        if target_w is None and target_s >= 0.0:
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

    def _finish_text_selection(self):
        start_id = getattr(self, '_text_selection_start_word_id', None)
        curr_id = getattr(self, '_text_selection_current_word_id', None)
        if start_id is None or curr_id is None or not self.words_data:
            return

        # INVARIANT (Point 12A): Resolve start/curr word IDs to real list indices in words_data
        # and exclude silence/script placeholders so drags across pauses or edited IDs never fail.
        start_idx = self._resolve_word_index_fast({'id': start_id})
        curr_idx = self._resolve_word_index_fast({'id': curr_id})
        if start_idx < 0 or curr_idx < 0:
            return

        lo_idx, hi_idx = (start_idx, curr_idx) if start_idx <= curr_idx else (curr_idx, start_idx)
        matched_words = [
            w for w in self.words_data[lo_idx : hi_idx + 1]
            if isinstance(w, dict)
            and w.get('type') != 'silence'
            and not w.get('is_script_word')
            and not w.get('is_script_bg')
            and not w.get('is_script_placeholder')
        ]
        if matched_words:
            self._apply_marker_to_words(matched_words)

    def _finish_box_selection(self, end_pos):
        if not getattr(self, '_selection_start_pos', None):
            return
        sel_rect = QRect(self._selection_start_pos, end_pos).normalized()
        is_single_click = (sel_rect.width() <= 4 and sel_rect.height() <= 4)

        matched_words = []
        candidates = self._query_visible_words_y(sel_rect.top() - 4, sel_rect.bottom() + 4)
        for w in candidates:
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

    def _capture_undo_state_for_word(self, word_obj, changes: dict) -> None:
        list_idx = self._resolve_word_index_fast(word_obj)
        if list_idx < 0:
            return
        for idx_i in collect_inaudible_run_indices(self.words_data, list_idx):
            old_w = self.words_data[idx_i]
            wid = old_w.get('id')
            if wid is None or wid in changes:
                continue
            changes[wid] = {
                'status': old_w.get('status'),
                'manual_status': old_w.get('manual_status'),
                'algo_status': old_w.get('algo_status'),
                'is_auto': old_w.get('is_auto'),
                'selected': old_w.get('selected'),
                'overlay_suppressed': bool(old_w.get('overlay_suppressed', False)),
            }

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
            self._capture_undo_state_for_word(w, changes)

        import algorithms
        layer_engine = getattr(self.main_window, '_calculate_visual_layer', None)
        stats_ctrl = getattr(self.main_window, 'stats_ctrl', None)
        if stats_ctrl is not None:
            from gui.controllers.editor_stats_controller import is_status_auto_cut
            auto_cut_set = stats_ctrl.get_active_auto_cut_set()
            is_color_cut_fn = lambda st: is_status_auto_cut(st, auto_cut_set)
        else:
            is_color_cut_fn = getattr(self.main_window, 'is_color_cut', None)

        dirty_top = None
        dirty_bot = None
        for w in matched_words:
            if 'id' not in w:
                continue
            updates = algorithms.propagate_status_change(self.words_data, w['id'], status)
            if updates:
                for wid, _raw in updates:
                    word_obj = self._get_word_by_id(wid)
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
                    wr = word_obj.get('_rect')
                    if wr is not None:
                        dirty_top = wr.top() if dirty_top is None else min(dirty_top, wr.top())
                        dirty_bot = wr.bottom() if dirty_bot is None else max(dirty_bot, wr.bottom())

        if changes and self._current_undo_action:
            if hasattr(self.main_window, 'undo_manager'):
                self.main_window.undo_manager.push(self._current_undo_action)
            if hasattr(self.main_window, '_refresh_cut_preview'):
                try:
                    self.main_window._refresh_cut_preview(color_only=True)
                except TypeError:
                    self.main_window._refresh_cut_preview()
            elif hasattr(self.main_window, 'waveform_timeline') and self.main_window.waveform_timeline:
                try:
                    self.main_window.waveform_timeline.set_words_data(self.words_data, color_only=True)
                except TypeError:
                    self.main_window.waveform_timeline.set_words_data(self.words_data)
            if dirty_top is not None and dirty_bot is not None:
                self.update(QRect(0, max(0, dirty_top - 8), self.width(), (dirty_bot - dirty_top) + 16))
            else:
                self.update()
        self._current_undo_action = None

    def _handle_mouse(self, pos):
        py = pos.y()
        for w in self._query_visible_words_y(py - 12, py + 12):
            if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                continue

            if '_rect' in w and w['_rect'].adjusted(-3, -1, 3, 1).contains(pos):
                wid_hit = w.get('id')
                if wid_hit is not None and wid_hit != self._last_dragged_id:
                    self._last_dragged_id = wid_hit
                    checked_btn = self.main_window.marker_btn_group.checkedButton()
                    status = checked_btn.property('status_id') if checked_btn else None
                    if status == 'eraser':
                        status = 'normal'

                    if getattr(self, '_current_undo_action', None) is not None:
                        self._capture_undo_state_for_word(w, self._current_undo_action['changes'])

                    import algorithms
                    updates = algorithms.propagate_status_change(self.words_data, wid_hit, status)

                    if updates:
                        layer_engine = getattr(self.main_window, '_calculate_visual_layer', None)
                        stats_ctrl = getattr(self.main_window, 'stats_ctrl', None)
                        if stats_ctrl is not None:
                            from gui.controllers.editor_stats_controller import is_status_auto_cut
                            auto_cut_set = getattr(self, '_brush_auto_cut_set', None)
                            if auto_cut_set is None:
                                auto_cut_set = stats_ctrl.get_active_auto_cut_set()
                                self._brush_auto_cut_set = auto_cut_set
                            is_color_cut_fn = lambda st: is_status_auto_cut(st, auto_cut_set)
                        else:
                            is_color_cut_fn = getattr(self.main_window, 'is_color_cut', None)
                        dirty_top = None
                        dirty_bot = None
                        for wid, _raw in updates:
                            word_obj = self._get_word_by_id(wid)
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
                            wr = word_obj.get('_rect')
                            if wr is not None:
                                dirty_top = wr.top() if dirty_top is None else min(dirty_top, wr.top())
                                dirty_bot = wr.bottom() if dirty_bot is None else max(dirty_bot, wr.bottom())

                        if dirty_top is not None and dirty_bot is not None:
                            self.update(QRect(0, max(0, dirty_top - 8), self.width(), (dirty_bot - dirty_top) + 16))
                        else:
                            self.update()
                break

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

        idx = resolve_word_list_index(self.words_data, w)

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
            QTimer.singleShot(0, lambda t=audio_ts: self.main_window._jump_playhead(t))

    def mouseDoubleClickEvent(self, event):
        # 2A: LMB double-click does NOT open inline word editing.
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

        prefs = getattr(self.main_window.engine, 'load_preferences', lambda: {})() or {}
        shortcuts = prefs.get('shortcuts', getattr(config, 'DEFAULT_SETTINGS', {}).get('shortcuts', {}))
        jump_opt = shortcuts.get('jump_to_word', 'opt_ctrl_rmb')

        expected_btn = Qt.RightButton if 'rmb' in jump_opt else Qt.LeftButton
        if 'ctrl' in jump_opt:
            expected_mod = Qt.KeyboardModifier.ControlModifier
        elif 'alt' in jump_opt:
            expected_mod = Qt.KeyboardModifier.AltModifier
        elif 'shift' in jump_opt:
            expected_mod = Qt.KeyboardModifier.ShiftModifier
        else:
            expected_mod = Qt.KeyboardModifier.ControlModifier

        # INVARIANT (Point 12A): Use global keyboard state on real OS platforms to defeat Qt's
        # stuck Alt-Tab modifier bug, while honoring event.modifiers() under headless offscreen tests.
        if QGuiApplication.platformName() == "offscreen":
            raw_mods = event.modifiers()
        else:
            raw_mods = QGuiApplication.queryKeyboardModifiers()
        active_mods = raw_mods & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.ShiftModifier
        )

        if event.button() == expected_btn and active_mods == expected_mod:
            py = event.pos().y()
            for w in self._query_visible_words_y(py - 12, py + 12):
                if w.get('is_script_word') or w.get('is_script_bg') or w.get('is_script_placeholder'):
                    continue
                if '_rect' in w and w['_rect'].adjusted(-10, -5, 10, 5).contains(event.pos()):
                    self._jump_to_word_playhead(w)
                    break
            return

        # INVARIANT (Point 9, Decision 3A): Clicking a left-column timestamp [01:23] in
        # Side-by-Side mode seeks the audio preview and waveform playhead to that row.
        if event.button() == Qt.LeftButton and active_mods == Qt.KeyboardModifier.NoModifier and getattr(self, 'is_sbs_mode', False):
            py = event.pos().y()
            for w in self._query_visible_words_y(py - 12, py + 12):
                ts_rect = w.get('_ts_rect')
                if ts_rect and ts_rect.adjusted(-4, -2, 4, 2).contains(event.pos()):
                    self._jump_to_word_playhead(w)
                    event.accept()
                    return

        # Option 1: Direct click (LMB without modifiers or pure RMB) on a hidden-word micro-marker opens restore menu
        is_active_drag = bool(
            getattr(self, '_is_box_selecting', False)
            or getattr(self, '_is_painting', False)
            or getattr(self, '_is_text_selecting', False)
        )
        if not is_active_drag:
            ev_pt = event.position().toPoint() if hasattr(event, 'position') else event.pos()
            m_idx = self._hit_hidden_marker_idx(ev_pt)
            if m_idx >= 0 and (
                (event.button() == Qt.LeftButton and active_mods == Qt.KeyboardModifier.NoModifier)
                or (event.button() == Qt.RightButton and active_mods == Qt.KeyboardModifier.NoModifier)
            ):
                marker = self._hidden_marker_hitboxes[m_idx]
                g_pos = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else event.globalPos()
                self._clear_hidden_marker_hover()
                self._open_hidden_marker_menu(marker, g_pos)
                event.accept()
                return

        # 2A / Point 9 Decision 3A: Pure RMB opens the word context menu immediately.
        if event.button() == Qt.RightButton:
            hit_w = self._hit_word_strict(event.pos())
            if hit_w is not None and hit_w.get('type') != 'silence':
                g_pos = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else event.globalPos()
                self._open_word_context_menu(hit_w, g_pos)
                event.accept()
                return
            return

        if getattr(self, '_is_box_selecting', False) or getattr(self, '_is_painting', False) or getattr(self, '_is_text_selecting', False):
            return

        lmb_mode, _rmb_mode = self.get_mouse_modes()
        action_mode = lmb_mode if event.button() == Qt.LeftButton else None

        if action_mode == 'box':
            self._clear_hidden_marker_hover()
            self._is_box_selecting = True
            self._active_box_btn = event.button()
            self._selection_start_pos = event.pos()
            self._selection_current_pos = event.pos()
            self._current_undo_action = {"type": "paint", "changes": {}}
            self.update()
        elif action_mode == 'text':
            self._clear_hidden_marker_hover()
            hit_w = self._word_at_pos(event.pos())
            if hit_w and 'id' in hit_w:
                self._is_text_selecting = True
                self._active_text_btn = event.button()
                self._text_selection_start_word_id = hit_w['id']
                self._text_selection_current_word_id = hit_w['id']
                self._current_undo_action = {"type": "paint", "changes": {}}
                self.update()
        elif action_mode == 'brush':
            self._clear_hidden_marker_hover()
            self._is_painting = True
            self._active_paint_btn = event.button()
            self._last_dragged_id = -1
            stats_ctrl = getattr(self.main_window, 'stats_ctrl', None)
            self._brush_auto_cut_set = stats_ctrl.get_active_auto_cut_set() if stats_ctrl is not None else None
            self._current_undo_action = {"type": "paint", "changes": {}}
            self._handle_mouse(event.pos())

    def mouseMoveEvent(self, event):
        if getattr(self, '_is_box_selecting', False) and (event.buttons() & getattr(self, '_active_box_btn', Qt.NoButton)):
            self._selection_current_pos = event.pos()
            self._autoscroll_for_drag(event)
            self.update()
        elif getattr(self, '_is_text_selecting', False) and (event.buttons() & getattr(self, '_active_text_btn', Qt.NoButton)):
            hit_w = self._word_at_pos(event.pos())
            if hit_w and 'id' in hit_w and hit_w['id'] != getattr(self, '_text_selection_current_word_id', None):
                self._text_selection_current_word_id = hit_w['id']
                self.update()
            self._autoscroll_for_drag(event)
        elif getattr(self, '_is_painting', False) and (event.buttons() & getattr(self, '_active_paint_btn', Qt.NoButton)):
            self._handle_mouse(event.pos())
        else:
            ev_pt = event.position().toPoint() if hasattr(event, 'position') else event.pos()
            m_idx = self._hit_hidden_marker_idx(ev_pt)
            prev_idx = getattr(self, '_hovered_hidden_marker_idx', -1)
            if m_idx >= 0:
                if m_idx != prev_idx:
                    self._hovered_hidden_marker_idx = m_idx
                    self.setCursor(Qt.PointingHandCursor)
                    self.update()
                marker = self._hidden_marker_hitboxes[m_idx]
                tip_text = self._format_hidden_marker_tooltip(marker)
                if tip_text:
                    tip_key = (m_idx, tip_text)
                    if tip_key != getattr(self, '_last_hidden_tip_key', None):
                        self._last_hidden_tip_key = tip_key
                        tip = self._get_menu_tooltip_widget()
                        if tip is not None:
                            g_pos = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else event.globalPos()
                            tip.show_global(tip_text, g_pos)
            elif prev_idx != -1:
                self._clear_hidden_marker_hover()

    def leaveEvent(self, event):
        self._clear_hidden_marker_hover()
        super().leaveEvent(event)

    def _autoscroll_for_drag(self, event) -> None:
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
            self._brush_auto_cut_set = None
            action = getattr(self, '_current_undo_action', None)
            if action and action.get('changes'):
                if hasattr(self.main_window, 'undo_manager'):
                    self.main_window.undo_manager.push(action)
                if hasattr(self.main_window, '_refresh_cut_preview'):
                    try:
                        self.main_window._refresh_cut_preview(color_only=True)
                    except TypeError:
                        self.main_window._refresh_cut_preview()
                elif hasattr(self.main_window, 'waveform_timeline') and self.main_window.waveform_timeline:
                    try:
                        self.main_window.waveform_timeline.set_words_data(self.words_data, color_only=True)
                    except TypeError:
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
