#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: undo_manager.py
ROLE: Background Handler
DESCRIPTION:
Implements the change stack for Undo/Redo operations.
"""

from collections import deque
import copy


class UndoManager:
    def __init__(self, main_window, canvas):
        self.main_window = main_window
        self.canvas = canvas
        self.max_size = 50
        self.undo_stack = deque(maxlen=self.max_size)
        self.redo_stack = deque(maxlen=self.max_size)

    def clear(self):
        self.undo_stack.clear()
        self.redo_stack.clear()

    def push(self, action):
        if not action or not action.get('changes'):
            return
        self.undo_stack.append(action)
        self.redo_stack.clear()

        if callable(getattr(self.main_window, 'mark_project_dirty', None)):
            self.main_window.mark_project_dirty("undo_push")
        if hasattr(self.main_window, 'autosave_manager'):
            self.main_window.autosave_manager.schedule(self.main_window._build_autosave_payload)

    def _close_canvas_inline_editor(self):
        # INVARIANT (Point 12A): Close any open inline word editor before Undo/Redo so an
        # editor bound to a stale or replaced word dict can never commit afterward.
        close_fn = getattr(self.canvas, '_close_inline_editor', None)
        if callable(close_fn):
            close_fn(commit=False)

    def _sync_after_undo_redo(self, atype: str):
        wt = getattr(self.main_window, 'waveform_timeline', None)
        if wt is not None and hasattr(wt, 'clear_pending_locks'):
            wt.clear_pending_locks()

        if atype == "snapshot":
            if hasattr(self.canvas, '_located_word_id'):
                self.canvas._located_word_id = None
            so = getattr(self.main_window, 'search_overlay', None)
            if so is not None and hasattr(so, 'refresh_after_data_change'):
                try:
                    if so.property("expanded"):
                        so.refresh_after_data_change()
                except Exception:
                    pass
            if not hasattr(self.main_window, '_rebuild_segments_and_refresh_editor'):
                if wt is not None and hasattr(wt, 'set_words_data'):
                    wt.set_words_data(self.canvas.words_data)
        elif atype == "silence_overrides":
            if not callable(getattr(self.main_window, '_refresh_cut_preview', None)):
                if wt is not None and hasattr(wt, 'set_words_data'):
                    wt.set_words_data(self.canvas.words_data)
        else:
            # INVARIANT (Point 12A): Refresh cut preview on paint/timing Undo/Redo so
            # strikethroughs, duration stats, legend counts, and waveform overlays stay in sync.
            is_paint = (atype == "paint")
            refresh_fn = getattr(self.main_window, '_refresh_cut_preview', None)
            if callable(refresh_fn):
                if is_paint:
                    try:
                        refresh_fn(color_only=True)
                    except TypeError:
                        refresh_fn()
                else:
                    refresh_fn()
            elif wt is not None and hasattr(wt, 'set_words_data'):
                if is_paint:
                    try:
                        wt.set_words_data(self.canvas.words_data, color_only=True)
                    except TypeError:
                        wt.set_words_data(self.canvas.words_data)
                else:
                    wt.set_words_data(self.canvas.words_data)

        self.canvas.update()

        if callable(getattr(self.main_window, 'mark_project_dirty', None)):
            self.main_window.mark_project_dirty("undo_redo")
        if hasattr(self.main_window, 'autosave_manager'):
            self.main_window.autosave_manager.schedule(self.main_window._build_autosave_payload)

    def undo(self):
        if not self.undo_stack:
            return
        self._close_canvas_inline_editor()
        action = self.undo_stack.pop()
        atype = action.get("type", "paint")
        redo_action = self._apply_action(action)
        self.redo_stack.append(redo_action)
        self._sync_after_undo_redo(atype)

    def redo(self):
        if not self.redo_stack:
            return
        self._close_canvas_inline_editor()
        action = self.redo_stack.pop()
        atype = action.get("type", "paint")
        undo_action = self._apply_action(action)
        self.undo_stack.append(undo_action)
        self._sync_after_undo_redo(atype)

    def _apply_action(self, action):
        atype = action.get("type", "paint")
        if atype == "snapshot":
            # Full transcript topology/text/timing snapshot (word split, (...) expand, word rename)
            prev_words = copy.deepcopy(getattr(self.canvas, "words_data", []) or [])
            prev_manual = copy.deepcopy(getattr(self.canvas, "manual_edits", {}) or {})
            target_words = copy.deepcopy(action.get("words_data", []))
            for _tw in target_words:
                if isinstance(_tw, dict):
                    _tw.pop("_calc_w", None)
                    _tw.pop("_display_text", None)
                    _tw.pop("_ts_calc_w", None)
            target_manual = copy.deepcopy(action.get("manual_edits", {}))

            self.canvas.words_data = target_words
            self.canvas.manual_edits = target_manual
            if hasattr(self.main_window, "_rebuild_segments_and_refresh_editor"):
                self.main_window._rebuild_segments_and_refresh_editor()
            else:
                if hasattr(self.canvas, "recalculate_layout"):
                    self.canvas.recalculate_layout()
                self.canvas.update()
            return {
                "type": "snapshot",
                "changes": action.get("changes", True),
                "words_data": prev_words,
                "manual_edits": prev_manual,
            }

        reverse_changes = {}
        # Guard against MagicMock canvases in unit tests where getattr returns a callable mock.
        use_canvas_fast = (
            callable(getattr(self.canvas, '_get_word_by_id', None))
            and isinstance(getattr(self.canvas, '_words_id_to_idx', None), dict)
        )
        if use_canvas_fast:
            get_word_fast = self.canvas._get_word_by_id
        else:
            id_map = {
                wo['id']: wo
                for wo in (getattr(self.canvas, 'words_data', None) or [])
                if isinstance(wo, dict) and 'id' in wo
            }
            get_word_fast = id_map.get
        layer_engine = getattr(self.main_window, '_calculate_visual_layer', None)

        if atype == "silence_overrides":
            if self.canvas.words_data and isinstance(self.canvas.words_data[0], dict):
                prev_ov = copy.deepcopy(self.canvas.words_data[0].get("meta_silence_overrides", []))
                new_ov = copy.deepcopy(action.get("overrides", []))
                if new_ov:
                    self.canvas.words_data[0]["meta_silence_overrides"] = new_ov
                else:
                    self.canvas.words_data[0].pop("meta_silence_overrides", None)
                if hasattr(self.main_window, "_refresh_cut_preview"):
                    self.main_window._refresh_cut_preview()
                return {"type": "silence_overrides", "overrides": prev_ov, "changes": True}
            return {"type": "silence_overrides", "overrides": [], "changes": True}

        if atype == "timing":
            time_keys = (
                "start", "end", "anchor_start", "seg_start", "seg_end",
                "orig_start", "orig_end", "orig_anchor_start",
                "manual_locked_start", "manual_locked_end",
                "manual_edited_start", "manual_edited_end",
                "manual_time_edited",
            )
            pop_if_absent = (
                "manual_locked_start", "manual_locked_end",
                "manual_edited_start", "manual_edited_end",
                "manual_time_edited",
            )
            for wid, state in action["changes"].items():
                word_obj = get_word_fast(wid)
                if not word_obj:
                    continue
                reverse_changes[wid] = {k: word_obj.get(k) for k in time_keys if k in word_obj}
                for k in time_keys:
                    if k in state:
                        if state[k] is None and k.startswith("manual_"):
                            word_obj.pop(k, None)
                        else:
                            word_obj[k] = state[k]
                for pk in pop_if_absent:
                    if pk not in state:
                        word_obj.pop(pk, None)
            if hasattr(self.canvas, "recalculate_layout"):
                self.canvas.recalculate_layout()
            return {"type": "timing", "changes": reverse_changes}

        for wid, state in action['changes'].items():
            word_obj = get_word_fast(wid)
            if not word_obj:
                continue

            # Save current state for reverse action
            reverse_changes[wid] = {
                'status': word_obj.get('status'),
                'manual_status': word_obj.get('manual_status'),
                'algo_status': word_obj.get('algo_status'),
                'is_auto': word_obj.get('is_auto'),
                'selected': word_obj.get('selected'),
                'overlay_suppressed': bool(word_obj.get('overlay_suppressed', False)),
            }

            # Apply restored state
            word_obj['status'] = state.get('status')
            word_obj['manual_status'] = state.get('manual_status')
            if 'algo_status' in state:
                word_obj['algo_status'] = state.get('algo_status')
            word_obj['is_auto'] = state.get('is_auto')
            word_obj['selected'] = state.get('selected')
            word_obj['overlay_suppressed'] = bool(state['overlay_suppressed']) if 'overlay_suppressed' in state else True

            if layer_engine:
                layer_engine(word_obj)

        return {"type": "paint", "changes": reverse_changes}
