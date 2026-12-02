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

class UndoManager:
    def __init__(self, main_window, canvas):
        from collections import deque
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
        
        if hasattr(self.main_window, 'autosave_manager'):
            self.main_window.autosave_manager.schedule(self.main_window._build_autosave_payload)

    def undo(self):
        if not self.undo_stack: return
        action = self.undo_stack.pop()
        redo_action = self._apply_action(action)
        self.redo_stack.append(redo_action)
        self.canvas.update()
        if hasattr(self.main_window, 'waveform_timeline') and self.main_window.waveform_timeline:
            if hasattr(self.main_window.waveform_timeline, 'clear_pending_locks'):
                self.main_window.waveform_timeline.clear_pending_locks()
            self.main_window.waveform_timeline.set_words_data(self.canvas.words_data)
        
        if hasattr(self.main_window, 'autosave_manager'):
            self.main_window.autosave_manager.schedule(self.main_window._build_autosave_payload)

    def redo(self):
        if not self.redo_stack: return
        action = self.redo_stack.pop()
        undo_action = self._apply_action(action)
        self.undo_stack.append(undo_action)
        self.canvas.update()
        if hasattr(self.main_window, 'waveform_timeline') and self.main_window.waveform_timeline:
            if hasattr(self.main_window.waveform_timeline, 'clear_pending_locks'):
                self.main_window.waveform_timeline.clear_pending_locks()
            self.main_window.waveform_timeline.set_words_data(self.canvas.words_data)
        
        if hasattr(self.main_window, 'autosave_manager'):
            self.main_window.autosave_manager.schedule(self.main_window._build_autosave_payload)

    def _apply_action(self, action):
        import copy

        atype = action.get("type", "paint")
        if atype == "snapshot":
            # Full transcript topology/text/timing snapshot (word split, (...) expand, word rename)
            prev_words = copy.deepcopy(getattr(self.canvas, "words_data", []) or [])
            prev_manual = copy.deepcopy(getattr(self.canvas, "manual_edits", {}) or {})
            target_words = copy.deepcopy(action.get("words_data", []))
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
        id_map = {wo['id']: wo for wo in self.canvas.words_data}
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
                word_obj = id_map.get(wid)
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
            word_obj = id_map.get(wid)
            if not word_obj: continue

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


