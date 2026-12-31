#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: canvas/inline_edit.py
ROLE: GUI Component Mixin (Green Zone)
DESCRIPTION:
Inline word editing, multi-word RMS-valley splitting, (...) expansion, word deletion
with timestamp stitching, streaming lock enforcement, and word context menu builder.
"""

import copy
import time
import uuid

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QWidgetAction,
)

import config
from .helpers import (
    compute_split_timestamps,
    format_segment_timestamp,
    natural_word_end,
    natural_word_start,
    resolve_word_list_index,
)

_STITCH_START_KEYS = (
    'hidden_stitch_orig_start',
    'hidden_stitch_orig_anchor_start',
    'hidden_stitch_had_manual_start',
    'hidden_stitch_had_orig_start',
    'hidden_stitch_had_orig_anchor',
    'hidden_stitch_had_manual_time_start',
    'hidden_stitch_target_start',
    'hidden_stitch_inherited_seg_start',
)
_STITCH_END_KEYS = (
    'hidden_stitch_orig_end',
    'hidden_stitch_had_manual_end',
    'hidden_stitch_had_orig_end',
    'hidden_stitch_had_manual_time_end',
    'hidden_stitch_target_end',
)
_MANUAL_TIME_FLAG_KEYS = (
    'manual_edited_start',
    'manual_edited_end',
    'manual_locked_start',
    'manual_locked_end',
)


def _extract_head_meta(word_dict: dict) -> dict:
    """Returns deep copies of head-level project metadata keys stored on words_data[0]."""
    if not isinstance(word_dict, dict):
        return {}
    return {
        k: copy.deepcopy(v)
        for k, v in word_dict.items()
        if str(k).startswith('meta_') or k in ('clips_info', 'proxy_video_path')
    }


def _strip_hidden_word_metadata(word_dict: dict) -> dict:
    """Deep copies a word dict for meta_hidden_words, stripping transient, stitch, and head-level keys."""
    cleaned = {}
    for k, v in word_dict.items():
        ks = str(k)
        if ks.startswith('_') and ks != '_is_hallucination':
            continue
        if ks.startswith('meta_') or ks.startswith('hidden_stitch_') or ks in ('clips_info', 'proxy_video_path'):
            continue
        cleaned[k] = copy.deepcopy(v)
    return cleaned


def _is_stitch_end_untouched(w: dict) -> bool:
    return (
        'hidden_stitch_orig_end' in w
        and abs(float(w.get('end', 0.0)) - float(w.get('hidden_stitch_target_end', -999.0))) <= 1e-3
    )


def _is_stitch_start_untouched(w: dict) -> bool:
    return (
        'hidden_stitch_orig_start' in w
        and abs(float(w.get('start', 0.0)) - float(w.get('hidden_stitch_target_start', -999.0))) <= 1e-3
    )


def _clear_stitch_end_keys(w: dict) -> None:
    for k in _STITCH_END_KEYS:
        w.pop(k, None)


def _clear_stitch_start_keys(w: dict) -> None:
    for k in _STITCH_START_KEYS:
        w.pop(k, None)


def _stitch_end_to(w: dict, target_end: float) -> None:
    target_end = round(float(target_end), 4)
    if 'hidden_stitch_orig_end' not in w or not _is_stitch_end_untouched(w):
        w['hidden_stitch_orig_end'] = round(float(w.get('end', target_end)), 4)
        w['hidden_stitch_had_manual_end'] = bool(w.get('manual_edited_end', False))
        w['hidden_stitch_had_orig_end'] = ('orig_end' in w)
        w['hidden_stitch_had_manual_time_end'] = bool(
            w.get('hidden_stitch_had_manual_time_start', False)
            if 'hidden_stitch_orig_start' in w
            else w.get('manual_time_edited', False)
        )
    if 'orig_end' not in w:
        w['orig_end'] = round(float(w.get('end', target_end)), 4)
    new_e = round(max(float(w.get('end', target_end)), target_end), 4)
    w['end'] = new_e
    w['hidden_stitch_target_end'] = new_e
    # INVARIANT (Point 8): Mark stitched end boundary as manually edited so downstream
    # number/combo mergers never overwrite the stitched duration.
    w['manual_edited_end'] = True
    w['manual_time_edited'] = True


def _set_stitch_end_to(w: dict, new_end: float) -> None:
    if not _is_stitch_end_untouched(w):
        return
    orig_e = round(float(w['hidden_stitch_orig_end']), 4)
    val = round(max(orig_e, float(new_end)), 4)
    w['end'] = val
    w['hidden_stitch_target_end'] = val


def _unstitch_end(w: dict, *, restore_value: bool = True) -> None:
    if 'hidden_stitch_orig_end' not in w:
        return
    if restore_value and _is_stitch_end_untouched(w):
        w['end'] = round(float(w['hidden_stitch_orig_end']), 4)
        if not w.get('hidden_stitch_had_manual_end', False):
            w.pop('manual_edited_end', None)
            if not w.get('hidden_stitch_had_orig_end', False):
                w.pop('orig_end', None)
            if (
                not w.get('hidden_stitch_had_manual_time_end', False)
                and not any(w.get(k) for k in _MANUAL_TIME_FLAG_KEYS)
            ):
                w.pop('manual_time_edited', None)
    _clear_stitch_end_keys(w)


def _stitch_start_to(w: dict, target_start: float) -> None:
    target_start = round(float(target_start), 4)
    if 'hidden_stitch_orig_start' not in w or not _is_stitch_start_untouched(w):
        w['hidden_stitch_orig_start'] = round(float(w.get('start', target_start)), 4)
        w['hidden_stitch_orig_anchor_start'] = round(float(w.get('anchor_start', w.get('start', target_start))), 4)
        w['hidden_stitch_had_manual_start'] = bool(w.get('manual_edited_start', False))
        w['hidden_stitch_had_orig_start'] = ('orig_start' in w)
        w['hidden_stitch_had_orig_anchor'] = ('orig_anchor_start' in w)
        w['hidden_stitch_had_manual_time_start'] = bool(
            w.get('hidden_stitch_had_manual_time_end', False)
            if 'hidden_stitch_orig_end' in w
            else w.get('manual_time_edited', False)
        )
    if 'orig_start' not in w:
        w['orig_start'] = round(float(w.get('start', target_start)), 4)
    if 'orig_anchor_start' not in w:
        w['orig_anchor_start'] = round(float(w.get('anchor_start', w.get('start', target_start))), 4)
    new_s = round(min(float(w.get('start', target_start)), target_start), 4)
    w['start'] = new_s
    w['anchor_start'] = new_s
    w['hidden_stitch_target_start'] = new_s
    w['manual_edited_start'] = True
    w['manual_time_edited'] = True


def _unstitch_start(w: dict, *, restore_value: bool = True, clear_seg_start: bool = True) -> None:
    if 'hidden_stitch_orig_start' not in w:
        return
    if restore_value and _is_stitch_start_untouched(w):
        orig_s = round(float(w['hidden_stitch_orig_start']), 4)
        orig_a = round(float(w.get('hidden_stitch_orig_anchor_start', orig_s)), 4)
        w['start'] = orig_s
        w['anchor_start'] = orig_a
        if not w.get('hidden_stitch_had_manual_start', False):
            w.pop('manual_edited_start', None)
            if not w.get('hidden_stitch_had_orig_start', False):
                w.pop('orig_start', None)
            if not w.get('hidden_stitch_had_orig_anchor', False):
                w.pop('orig_anchor_start', None)
            if (
                not w.get('hidden_stitch_had_manual_time_start', False)
                and not any(w.get(k) for k in _MANUAL_TIME_FLAG_KEYS)
            ):
                w.pop('manual_time_edited', None)
    keep_inherited_seg = bool(not clear_seg_start and w.get('hidden_stitch_inherited_seg_start', False))
    if restore_value and clear_seg_start and w.get('hidden_stitch_inherited_seg_start', False):
        w['is_segment_start'] = False
    _clear_stitch_start_keys(w)
    if keep_inherited_seg:
        w['hidden_stitch_inherited_seg_start'] = True
        w['is_segment_start'] = True


class _InlineWordEdit(QLineEdit):
    """Frameless compact inline editor that cancels cleanly on Escape."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self._canvas = canvas

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._canvas._close_inline_editor(commit=False)
            self._canvas.setFocus()
            event.accept()
            return
        super().keyPressEvent(event)


class CanvasInlineEditMixin:
    """Inline edit, split, delete, and context-menu methods for TranscriptionCanvas."""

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

    def _sync_after_topology_change(self) -> None:
        """Clears located highlight and refreshes any expanded search overlay after word edits/deletes."""
        self._located_word_id = None
        mw = getattr(self, 'main_window', None)
        so = getattr(mw, 'search_overlay', None) if mw is not None else None
        if so is not None and hasattr(so, 'refresh_after_data_change'):
            try:
                if so.property("expanded"):
                    so.refresh_after_data_change()
            except Exception:
                pass

    def _get_meta_head(self):
        """Returns words_data[0] safely as metadata owner (even if it is a silence token)."""
        if not self.words_data:
            return None
        head = self.words_data[0]
        return head if isinstance(head, dict) else None

    def get_hidden_words(self) -> list:
        """Returns the list of non-destructively hidden word entries stored on words_data[0]."""
        head = self._get_meta_head()
        if head is None:
            return []
        raw = head.get('meta_hidden_words')
        if not isinstance(raw, list):
            return []
        return list(raw)

    def _get_menu_tooltip_widget(self):
        mw = getattr(self, 'main_window', None)
        tip = getattr(mw, 'shared_tooltip', None) if mw is not None else None
        if tip is not None and hasattr(tip, 'show_global'):
            return tip
        from gui.widgets.tooltip import resolve_tooltip_widget
        return resolve_tooltip_widget(self)

    def _hide_canvas_tooltip(self) -> None:
        mw = getattr(self, 'main_window', None)
        tip = getattr(mw, 'shared_tooltip', None) if mw is not None else None
        if tip is not None:
            try:
                tip.hide()
            except Exception:
                pass
            return
        try:
            from gui.widgets.tooltip import resolve_tooltip_widget
            fallback = resolve_tooltip_widget(self)
            if fallback is not None:
                fallback.hide()
        except Exception:
            pass

    def _sync_mw_transcript_menu(self) -> None:
        mw = getattr(self, 'main_window', None)
        if mw is not None and hasattr(mw, '_sync_transcript_menu_state'):
            try:
                mw._sync_transcript_menu_state()
            except Exception:
                pass

    def delete_word_from_transcript(self, word_obj) -> bool:
        """
        Non-destructively hides a token (or contiguous (...) run) from the transcript text
        and archives it in words_data[0]['meta_hidden_words'] so it can be restored beyond
        Ctrl+Z and persisted in .bws files. Stitches timestamps by extending the previous
        word's end (or next word's start backward when hiding Word 0).
        Preserves words_data[0] metadata, segment boundaries, and Snapshot Undo (Ctrl+Z).
        """
        if self._is_word_edit_locked_streaming():
            return False
        if not self.words_data or word_obj is None:
            return False

        idx = resolve_word_list_index(self.words_data, word_obj)
        if idx < 0:
            return False
        word_obj = self.words_data[idx]

        is_inaud = bool(word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible')
        end_idx = idx
        if is_inaud:
            while end_idx + 1 < len(self.words_data):
                nxt = self.words_data[end_idx + 1]
                if isinstance(nxt, dict) and (nxt.get('is_inaudible') or nxt.get('type') == 'inaudible'):
                    end_idx += 1
                else:
                    break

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

        if prev_idx is None and next_idx is None:
            return False

        pre_words = copy.deepcopy(self.words_data)
        pre_manual = copy.deepcopy(getattr(self, 'manual_edits', {}))

        removed_slice = self.words_data[idx : end_idx + 1]
        full_rem_start = float(removed_slice[0].get('start', 0.0))
        full_rem_end = float(removed_slice[-1].get('end', full_rem_start))
        raw_was_seg_start = any(bool(w.get('is_segment_start')) for w in removed_slice)
        head_meta = _extract_head_meta(self.words_data[0]) if idx == 0 else {}

        meta_head = self._get_meta_head()
        existing_hidden = meta_head.get('meta_hidden_words') if meta_head is not None else None
        if not isinstance(existing_hidden, list):
            existing_hidden = []
        next_seq = max((int(e.get('seq', 0)) for e in existing_hidden if isinstance(e, dict)), default=0) + 1

        # Archive each removed word with its OWN clean un-stitched start/end timestamps
        archived_words = []
        for slice_pos, src_w in enumerate(removed_slice):
            aw = _strip_hidden_word_metadata(src_w)
            reverted_s = (slice_pos == 0 and _is_stitch_start_untouched(src_w))
            reverted_e = (slice_pos == len(removed_slice) - 1 and _is_stitch_end_untouched(src_w))
            if reverted_s:
                orig_s = round(float(src_w['hidden_stitch_orig_start']), 4)
                orig_a = round(float(src_w.get('hidden_stitch_orig_anchor_start', orig_s)), 4)
                aw['start'] = orig_s
                aw['anchor_start'] = orig_a
                if not src_w.get('hidden_stitch_had_manual_start', False):
                    aw.pop('manual_edited_start', None)
                    if not src_w.get('hidden_stitch_had_orig_start', False):
                        aw.pop('orig_start', None)
                    if not src_w.get('hidden_stitch_had_orig_anchor', False):
                        aw.pop('orig_anchor_start', None)
            if slice_pos == 0 and src_w.get('hidden_stitch_inherited_seg_start', False):
                aw['is_segment_start'] = False
            if reverted_e:
                orig_e = round(float(src_w['hidden_stitch_orig_end']), 4)
                aw['end'] = orig_e
                if not src_w.get('hidden_stitch_had_manual_end', False):
                    aw.pop('manual_edited_end', None)
                    if not src_w.get('hidden_stitch_had_orig_end', False):
                        aw.pop('orig_end', None)
            if reverted_s or reverted_e:
                had_mt_before = (
                    (bool(src_w.get('hidden_stitch_had_manual_time_start', False)) if reverted_s else False)
                    or (bool(src_w.get('hidden_stitch_had_manual_time_end', False)) if reverted_e else False)
                )
                if not had_mt_before and not any(aw.get(k) for k in _MANUAL_TIME_FLAG_KEYS):
                    aw.pop('manual_time_edited', None)
            archived_words.append(aw)

        rem_start = round(float(archived_words[0].get('start', full_rem_start)), 4)
        rem_end = round(float(archived_words[-1].get('end', full_rem_end)), 4)
        if rem_end < rem_start:
            rem_end = rem_start
        was_seg_start = any(bool(w.get('is_segment_start')) for w in archived_words)

        stitch_mode = "prev" if prev_idx is not None else "next"
        neighbor_w = self.words_data[prev_idx] if prev_idx is not None else self.words_data[next_idx]
        next_had_seg_start = bool(self.words_data[next_idx].get('is_segment_start', False)) if next_idx is not None else False
        hidden_entry = {
            "id": uuid.uuid4().hex[:10],
            "seq": next_seq,
            "words": archived_words,
            "start": rem_start,
            "end": rem_end,
            "text": " ".join(str(w.get("text", "")).strip() or "(...)" for w in archived_words),
            "stitch_mode": stitch_mode,
            "neighbor_id": neighbor_w.get("id"),
            "neighbor_had_is_segment_start": next_had_seg_start,
            "was_seg_start": bool(was_seg_start),
        }

        if prev_idx is not None:
            _stitch_end_to(self.words_data[prev_idx], full_rem_end)
        elif next_idx is not None:
            _stitch_start_to(self.words_data[next_idx], full_rem_start)

        if raw_was_seg_start and next_idx is not None:
            nxt_w = self.words_data[next_idx]
            if not nxt_w.get('is_segment_start'):
                nxt_w['hidden_stitch_inherited_seg_start'] = True
            nxt_w['is_segment_start'] = True

        del self.words_data[idx : end_idx + 1]

        new_head = self._get_meta_head()
        if head_meta and new_head is not None:
            for mk, mv in head_meta.items():
                new_head.setdefault(mk, mv)

        if new_head is not None:
            cur_hidden = new_head.get('meta_hidden_words')
            if not isinstance(cur_hidden, list):
                cur_hidden = []
            cur_hidden.append(hidden_entry)
            cur_hidden.sort(key=lambda e: (float(e.get('start', 0.0)), float(e.get('end', 0.0)), int(e.get('seq', 0))))
            new_head['meta_hidden_words'] = cur_hidden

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

        self._sync_after_topology_change()
        self._sync_mw_transcript_menu()

        mw = self.main_window
        if mw and callable(getattr(mw, 'mark_project_dirty', None)):
            mw.mark_project_dirty("hide_word")
        if mw and getattr(mw, 'autosave_manager', None) and hasattr(mw, '_build_autosave_payload'):
            mw.autosave_manager.schedule(mw._build_autosave_payload)
        if mw is not None and hasattr(mw, '_show_temporary_status'):
            txt_fn = getattr(mw, 'txt', lambda _k, d='': d)
            mw._show_temporary_status(
                txt_fn(
                    "msg_word_hidden_from_text",
                    "Hidden from text only (audio unchanged) - click the marker or press Ctrl+Z to restore",
                ),
                4000,
            )
        return True

    def _restore_hidden_entry_in_place(self, entry_id: str):
        """Restores a single entry from meta_hidden_words into self.words_data without pushing Undo.

        Returns the list of restored word dicts, or None if not found.
        """
        meta_head = self._get_meta_head()
        if meta_head is None:
            return None
        hidden_list = meta_head.get('meta_hidden_words')
        if not isinstance(hidden_list, list) or not hidden_list:
            return None

        match_pos = -1
        for i, item in enumerate(hidden_list):
            if isinstance(item, dict) and item.get('id') == entry_id:
                match_pos = i
                break
        if match_pos < 0:
            return None

        entry = hidden_list.pop(match_pos)
        if not hidden_list:
            meta_head.pop('meta_hidden_words', None)

        raw_words = entry.get('words') or []
        if not raw_words:
            return None

        entry_start = float(entry.get('start', 0.0))
        entry_end = float(entry.get('end', entry_start))
        if entry_end < entry_start:
            entry_end = entry_start
        entry_seq = int(entry.get('seq', 0))
        stitch_mode = entry.get('stitch_mode', 'prev')
        neighbor_id = entry.get('neighbor_id')
        layer_engine = getattr(self.main_window, '_calculate_visual_layer', None)

        used_ids = {
            w.get('id')
            for w in self.words_data
            if isinstance(w, dict) and w.get('id') is not None
        }
        next_free_id = max((int(i) for i in used_ids if isinstance(i, int)), default=-1) + 1

        restored_words = []
        for rw_src in raw_words:
            rw = _strip_hidden_word_metadata(rw_src)
            wid = rw.get('id')
            if wid is None or wid in used_ids:
                rw['id'] = next_free_id
                next_free_id += 1
            used_ids.add(rw['id'])
            if layer_engine:
                try:
                    layer_engine(rw)
                except Exception:
                    pass
            restored_words.append(rw)

        # Find chronological insertion index using each surviving word's natural un-stitched start
        remaining_entries = [h for h in hidden_list if isinstance(h, dict)]
        insert_idx = len(self.words_data)
        for i, cand in enumerate(self.words_data):
            if not isinstance(cand, dict) or cand.get('type') == 'silence':
                continue
            cs_nat = natural_word_start(cand)
            if cs_nat > entry_start + 1e-4:
                insert_idx = i
                break
            if abs(cs_nat - entry_start) <= 1e-4 and entry_end <= cs_nat + 1e-4:
                if stitch_mode == 'next' or neighbor_id is None or cand.get('id') == neighbor_id or i == 0:
                    insert_idx = i
                    break

        # If inserting at index 0, transfer ALL head-level metadata to the newly inserted word 0
        if insert_idx == 0 and self.words_data and isinstance(self.words_data[0], dict):
            old_head = self.words_data[0]
            head_meta = _extract_head_meta(old_head)
            for mk in list(head_meta.keys()):
                old_head.pop(mk, None)
            restored_words[0].update(head_meta)
            if isinstance(restored_words[0].get('meta_hidden_words'), list):
                hidden_list = restored_words[0]['meta_hidden_words']
                remaining_entries = [h for h in hidden_list if isinstance(h, dict)]

        self.words_data[insert_idx:insert_idx] = restored_words

        # Locate immediate non-silence neighbors around the restored slice
        prev_w = None
        for i in range(insert_idx - 1, -1, -1):
            cand = self.words_data[i]
            if isinstance(cand, dict) and cand.get('type') != 'silence':
                prev_w = cand
                break
        next_w = None
        after_pos = insert_idx + len(restored_words)
        for i in range(after_pos, len(self.words_data)):
            cand = self.words_data[i]
            if isinstance(cand, dict) and cand.get('type') != 'silence':
                next_w = cand
                break

        restored_first = restored_words[0]
        restored_last = restored_words[-1]
        r_start = float(restored_first.get('start', entry_start))
        r_end = float(restored_last.get('end', entry_end))

        # Left side: redistribute or un-stitch prev_w (or stitch restored_first if leading words remain)
        left_break_pool = []
        if prev_w is None:
            leading_hidden = [
                e for e in remaining_entries
                if float(e.get('start', 0.0)) < r_start - 1e-4
                or (
                    abs(float(e.get('start', 0.0)) - r_start) <= 1e-4
                    and float(e.get('end', e.get('start', 0.0))) <= r_start + 1e-4
                )
            ]
            left_break_pool = leading_hidden
            if leading_hidden:
                _stitch_start_to(restored_first, min(float(e.get('start', r_start)) for e in leading_hidden))
        else:
            prev_nat_end = natural_word_end(prev_w)
            between_prev = [
                e for e in remaining_entries
                if float(e.get('start', 0.0)) >= prev_nat_end - 1e-4
                and (
                    float(e.get('start', 0.0)) < r_start - 1e-4
                    or (
                        abs(float(e.get('start', 0.0)) - r_start) <= 1e-4
                        and float(e.get('end', e.get('start', 0.0))) <= r_start + 1e-4
                    )
                )
            ]
            left_break_pool = between_prev
            if 'hidden_stitch_orig_end' in prev_w:
                if _is_stitch_end_untouched(prev_w):
                    if between_prev:
                        _set_stitch_end_to(prev_w, max(float(e.get('end', prev_nat_end)) for e in between_prev))
                    else:
                        _unstitch_end(prev_w, restore_value=True)
                elif not between_prev:
                    # User manually edited prev_w['end']: preserve it verbatim and only drop stale stitch keys
                    _clear_stitch_end_keys(prev_w)

        # Right side: redistribute or un-stitch next_w; any remaining right gap belongs to restored_last
        between_next = []
        if next_w is not None:
            next_nat_start = natural_word_start(next_w)
            between_next = [
                e for e in remaining_entries
                if float(e.get('start', 0.0)) >= r_end - 1e-4
                and (
                    float(e.get('start', 0.0)) < next_nat_start - 1e-4
                    or (
                        abs(float(e.get('start', 0.0)) - next_nat_start) <= 1e-4
                        and float(e.get('end', e.get('start', 0.0))) <= next_nat_start + 1e-4
                    )
                )
            ]
            if between_next:
                _stitch_end_to(restored_last, max(float(e.get('end', r_end)) for e in between_next))
            if 'hidden_stitch_orig_start' in next_w:
                _unstitch_start(
                    next_w,
                    restore_value=True,
                    clear_seg_start=not any(bool(h.get('was_seg_start')) for h in between_next),
                )
        else:
            trailing_hidden = [
                e for e in remaining_entries
                if float(e.get('start', 0.0)) >= r_end - 1e-4
            ]
            if trailing_hidden:
                _stitch_end_to(restored_last, max(float(e.get('end', r_end)) for e in trailing_hidden))

        # Final defensive clamp on restored words and immediate neighbors so start <= end always
        for chk_w in (prev_w, restored_words[0], restored_words[-1], next_w):
            if isinstance(chk_w, dict) and float(chk_w.get('start', 0.0)) > float(chk_w.get('end', 0.0)):
                mid = round(float(chk_w.get('end', 0.0)), 4)
                chk_w['start'] = mid
                if float(chk_w.get('anchor_start', mid)) > mid:
                    chk_w['anchor_start'] = mid

        # Restore segment break cleanly:
        # 1) Inherit a break from any still-hidden word immediately before restored_first.
        if any(bool(e.get('was_seg_start')) for e in left_break_pool) and not restored_first.get('is_segment_start'):
            restored_first['hidden_stitch_inherited_seg_start'] = True
            restored_first['is_segment_start'] = True
        # 2) Restore restored_first's own segment break if originally set.
        if entry.get('was_seg_start'):
            restored_first['is_segment_start'] = True
            restored_first.pop('hidden_stitch_inherited_seg_start', None)
        # 3) Clear next_w's break ONLY if next_w actually inherited it (never an owned break)
        #    and no hidden word remaining between restored_last and next_w owns a break.
        if (
            next_w is not None
            and next_w.get('hidden_stitch_inherited_seg_start', False)
            and not any(bool(h.get('was_seg_start')) for h in between_next)
        ):
            next_w['is_segment_start'] = False
            next_w.pop('hidden_stitch_inherited_seg_start', None)

        return restored_words

    def _restore_hidden_entries(
        self,
        entry_ids: list,
        *,
        status_msg: str = None,
        highlight_last: bool = False,
    ) -> int:
        """Shared helper to restore one or more hidden word entries in a single Undo snapshot."""
        if self._is_word_edit_locked_streaming() or not self.words_data or not entry_ids:
            return 0
        existing_ids = {
            e.get('id')
            for e in self.get_hidden_words()
            if isinstance(e, dict) and e.get('id')
        }
        valid_ids = [eid for eid in entry_ids if eid in existing_ids]
        if not valid_ids:
            return 0

        pre_words = copy.deepcopy(self.words_data)
        pre_manual = copy.deepcopy(getattr(self, 'manual_edits', {}))

        restored_count = 0
        last_restored = None
        for eid in valid_ids:
            res = self._restore_hidden_entry_in_place(eid)
            if res:
                restored_count += 1
                last_restored = res

        if restored_count <= 0 or not last_restored:
            return 0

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

        self._sync_after_topology_change()
        self._sync_mw_transcript_menu()

        mw = self.main_window
        if mw and callable(getattr(mw, 'mark_project_dirty', None)):
            mw.mark_project_dirty("restore_hidden_word")
        if mw and getattr(mw, 'autosave_manager', None) and hasattr(mw, '_build_autosave_payload'):
            mw.autosave_manager.schedule(mw._build_autosave_payload)
        if status_msg and mw is not None and hasattr(mw, '_show_temporary_status'):
            mw._show_temporary_status(status_msg, 3500)
        if highlight_last and hasattr(self, 'scroll_and_highlight_word'):
            self.scroll_and_highlight_word(last_restored[0])
        return restored_count

    def restore_hidden_word(self, entry_id: str) -> bool:
        """Restores a single hidden word entry back into words_data with full Undo support."""
        if not entry_id:
            return False
        return self._restore_hidden_entries([entry_id], highlight_last=True) > 0

    def restore_all_hidden_words(self) -> int:
        """Restores all hidden words in a single Undo snapshot and returns the restored entry count."""
        existing = self.get_hidden_words()
        if not existing:
            return 0
        ordered_ids = [
            e['id']
            for e in sorted(
                [e for e in existing if isinstance(e, dict) and e.get('id')],
                key=lambda e: (int(e.get('seq', 0)), float(e.get('end', e.get('start', 0.0)))),
                reverse=True,
            )
        ]
        mw = self.main_window
        txt_fn = getattr(mw, 'txt', lambda _k, d='': d) if mw is not None else (lambda _k, d='': d)
        msg_tpl = txt_fn("msg_hidden_words_restored_all", "Restored {count} hidden word(s) to transcript")
        restored_count = self._restore_hidden_entries(ordered_ids)
        if restored_count > 0 and mw is not None and hasattr(mw, '_show_temporary_status'):
            mw._show_temporary_status(msg_tpl.replace("{count}", str(restored_count)), 3500)
        return restored_count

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

    def _close_inline_editor(self, commit: bool = True, relayout: bool = True) -> None:
        ed = getattr(self, '_inline_editor', None)
        container = getattr(self, '_inline_container', None)
        word_obj = getattr(self, '_inline_edit_word', None)
        if ed is None and container is None:
            return
        if self._inline_committing:
            return
        self._inline_committing = True
        did_relayout = False
        try:
            self._suppress_canvas_mouse_until = time.monotonic() + 0.22
            self._is_painting = False
            self._is_text_selecting = False
            self._is_box_selecting = False
            new_text = ed.text() if ed else ""
            had_reserve = getattr(self, '_inline_edit_word_id', None) is not None
            self._inline_editor = None
            self._inline_container = None
            self._inline_cancel_btn = None
            self._inline_edit_word = None
            self._inline_edit_word_id = None
            self._inline_edit_reserve_w = 0
            if container is not None:
                container.hide()
                container.deleteLater()
            elif ed is not None:
                ed.hide()
                ed.deleteLater()
            if commit and word_obj is not None:
                did_relayout = bool(self.apply_word_edit_or_split(word_obj, new_text))
            if relayout and had_reserve and not did_relayout and not getattr(self, '_in_layout_calc', False):
                self.recalculate_layout()
                self.update()
        finally:
            self._inline_committing = False
            if hasattr(self.main_window, '_update_shortcut_enabled_states'):
                self.main_window._update_shortcut_enabled_states()

    def open_inline_word_editor(self, word_obj, split_mode: bool = False):
        """Opens a seamless in-flow inline editor that reserves space in the transcript line."""
        if self._is_word_edit_locked_streaming():
            return None
        if not word_obj or word_obj.get('type') == 'silence':
            return None
        if word_obj.get('is_script_word') or word_obj.get('is_script_bg') or word_obj.get('is_script_placeholder'):
            return None

        self._close_inline_editor(commit=False)

        is_inaud = bool(word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible')
        init_txt = "" if is_inaud else str(word_obj.get('text', '')).strip()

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
        orig_rect = word_obj.get('_rect') or QRect(config.S(20), config.S(20), config.S(90), max(metrics.height(), config.S(24)))

        font_px = active_font.pixelSize()
        if font_px <= 0:
            try:
                pref_pt = float(_prefs.get('editor_font_size', 12))
            except Exception:
                pref_pt = 12.0
            font_px = max(10, int(round(config.FS_PX(pref_pt))))
        font_family = active_font.family() or config.UI_FONT_NAME

        line_h = max(metrics.height(), orig_rect.height())
        pad_x = max(config.S(5), int(round(line_h * 0.22)))
        btn_sz = max(config.S(14), int(round(line_h * 0.72)))
        ico_sz = max(config.S(8), int(round(btn_sz * 0.56)))
        spacing = max(config.S(2), config.S(3))
        extra_w = btn_sz + spacing + pad_x * 2 + config.S(8)

        box = _InlineEditBox(self)
        box.setObjectName("InlineWordEditBox")
        box.setStyleSheet(f"""
            QFrame#InlineWordEditBox {{
                background-color: #131313;
                border: 1px solid #2b2b2b;
                border-radius: {max(config.S(3), 3)}px;
            }}
        """)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(pad_x, 0, pad_x, 0)
        lay.setSpacing(spacing)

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
                color: #e8ecef;
                border: none;
                padding: 0px;
                font-family: "{font_family}";
                font-size: {font_px}px;
                selection-background-color: #3a3f44;
                selection-color: #f0f6fa;
            }}
        """)
        lay.addWidget(ed, 1)

        btn_cancel = _InlineCancelBtn(lambda: self._close_inline_editor(commit=False), box)
        btn_cancel.setObjectName("InlineWordCancelBtn")
        btn_cancel.setFocusPolicy(Qt.ClickFocus)
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedSize(btn_sz, btn_sz)
        btn_cancel.setIcon(get_vector_icon("close_x", size=ico_sz, color="#7d838a"))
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
                border-radius: 0px;
                padding: 0px;
            }}
            QPushButton#InlineWordCancelBtn:hover {{
                background-color: rgba(255, 255, 255, 0.08);
            }}
        """)
        btn_cancel.clicked.connect(lambda _=False: self._close_inline_editor(commit=False))
        lay.addWidget(btn_cancel, 0, Qt.AlignVCenter)

        def _compute_reserve_w(cur_text: str) -> int:
            raw = cur_text if cur_text else ph_txt
            t_w = metrics.horizontalAdvance(raw)
            is_sbs = getattr(self, 'is_sbs_mode', False)
            if is_sbs:
                max_avail = max(config.S(60), self.width() // 2 - config.S(36))
            else:
                max_avail = max(config.S(60), self.width() - config.S(44))
            return min(max_avail, max(t_w + extra_w, config.S(44)))

        def _sync_inline_geometry(cur_text: str) -> None:
            if getattr(self, '_inline_editor', None) is not ed or getattr(self, '_inline_committing', False):
                return
            self._inline_edit_reserve_w = _compute_reserve_w(cur_text)
            self._inline_relayout_active = True
            try:
                self._calculate_layout(close_inline=False)
            finally:
                self._inline_relayout_active = False

            cur_rect = word_obj.get('_rect') or orig_rect
            ed_w = min(max(config.S(44), self.width() - config.S(12)), max(cur_rect.width(), self._inline_edit_reserve_w))
            ed_h = max(cur_rect.height(), metrics.height() + config.S(4)) + config.S(4)
            ed_x = max(config.S(4), min(max(config.S(4), self.width() - config.S(4) - ed_w), cur_rect.x()))
            # INVARIANT (Point 12A): Clamp ed_y to both top and bottom bounds so editing a word
            # on the last line at 150%-200% scale never clips the editor border outside the canvas.
            min_y = config.S(4)
            max_y = max(min_y, self.height() - config.S(4) - ed_h)
            ed_y = max(min_y, min(max_y, cur_rect.center().y() - ed_h // 2))
            box.setGeometry(ed_x, ed_y, ed_w, ed_h)
            self.update()

        self._inline_container = box
        self._inline_editor = ed
        self._inline_cancel_btn = btn_cancel
        self._inline_edit_word = word_obj
        self._inline_edit_word_id = word_obj.get('id')
        self._inline_edit_reserve_w = _compute_reserve_w(init_txt)

        _sync_inline_geometry(init_txt)
        ed.textChanged.connect(_sync_inline_geometry)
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
        peaks = None
        wt = getattr(self.main_window, 'waveform_timeline', None)
        if wt is not None:
            peaks = getattr(wt, '_peaks', None)

        rms_arr = getattr(peaks, 'peaks_rms', None) if peaks is not None else None
        pps = float(getattr(peaks, 'points_per_second', 0) or 0) if peaks is not None else 0.0
        return compute_split_timestamps(tokens, span_start, span_end, rms_arr=rms_arr, pps=pps)

    def apply_word_edit_or_split(self, word_obj, new_text: str) -> bool:
        """Applies an inline text edit, multi-word split, or (...) expansion with Snapshot Undo."""
        # INVARIANT (Point 7 Decision 2A / Point 12A): Enforce streaming lock parity with open/delete.
        if self._is_word_edit_locked_streaming():
            return False
        if not self.words_data or word_obj is None:
            return False

        tokens = [t for t in str(new_text or "").strip().split() if t]
        if not tokens:
            return False

        idx = resolve_word_list_index(self.words_data, word_obj)
        if idx < 0:
            return False
        word_obj = self.words_data[idx]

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

        self._sync_after_topology_change()

        if um is None and _mw and callable(getattr(_mw, 'mark_project_dirty', None)):
            _mw.mark_project_dirty("inline_word_edit")
        if um is None and _mw and getattr(_mw, 'autosave_manager', None) and hasattr(_mw, '_build_autosave_payload'):
            _mw.autosave_manager.schedule(_mw._build_autosave_payload)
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

    def _make_menu_section_header(self, menu: QMenu, text: str) -> QWidgetAction:
        """Creates a subtle non-clickable section header inside a QMenu."""
        wa = QWidgetAction(menu)
        lbl = QLabel(text, menu)
        lbl.setObjectName("ContextMenuSectionHeader")
        lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lbl.setStyleSheet(f"""
            QLabel#ContextMenuSectionHeader {{
                background: transparent;
                color: #858585;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {max(8, int(round(config.FS_PX(8.0))))}px;
                font-weight: bold;
                letter-spacing: 0.5px;
                padding: {config.S(5)}px {config.S(12)}px {config.S(4)}px {config.S(10)}px;
            }}
        """)
        wa.setDefaultWidget(lbl)
        wa.setEnabled(False)
        return wa

    def _style_context_menu(self, menu: QMenu) -> None:
        try:
            menu.setWindowFlags(menu.windowFlags() | Qt.NoDropShadowWindowHint)
        except Exception:
            pass
        icon_left = config.S(10)
        text_left = config.S(13)
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: #1e1e1e;
                color: #e6e6e6;
                border: 1px solid #3c3c3c;
                border-radius: 0px;
                padding: {config.S(4)}px 0px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {max(10, int(round(config.FS_PX(9.5))))}px;
            }}
            QMenu::icon {{
                position: absolute;
                left: {icon_left}px;
            }}
            QMenu::item {{
                padding: {config.S(6)}px {config.S(12)}px {config.S(6)}px {text_left}px;
                border-radius: 0px;
            }}
            QMenu::item:selected {{
                background-color: #263d32;
                color: #f2f5f7;
            }}
            QMenu::item:disabled {{
                color: #6a6a6a;
                background-color: transparent;
            }}
            QMenu::separator {{
                height: 1px;
                background: #323232;
                margin: {config.S(4)}px {config.S(10)}px;
            }}
        """)

    def build_word_context_menu(self, word_obj) -> QMenu:
        """Builds Variant A themed context menu separating text-only edits from video/audio cuts."""
        from gui.utils import get_vector_icon

        menu = QMenu(self)
        menu.setObjectName("WordContextMenu")
        self._style_context_menu(menu)

        mw = self.main_window
        txt_fn = getattr(mw, 'txt', lambda _k, d='': d)
        is_inaud = bool(word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible')
        edit_locked = self._is_word_edit_locked_streaming()
        ico_sz = max(13, config.S(14))

        header_txt = txt_fn("ctx_section_text_correction", "TEXT CORRECTION (AUDIO UNCHANGED)")
        menu.addAction(self._make_menu_section_header(menu, header_txt))

        edit_label = (
            txt_fn("ctx_expand_inaudible", "Transcribe (...)")
            if is_inaud
            else txt_fn("ctx_edit_word", "Edit word")
        )
        act_edit = menu.addAction(edit_label)
        act_edit.setIcon(get_vector_icon("edit_pencil", size=ico_sz, color="#9aa4b2"))
        act_edit.setData("edit")
        act_edit.setEnabled(not edit_locked)
        act_edit.triggered.connect(lambda _=False, w=word_obj: self.open_inline_word_editor(w, split_mode=False))

        act_split = menu.addAction(txt_fn("ctx_split_word", "Split word (add space)"))
        act_split.setIcon(get_vector_icon("split_word", size=ico_sz, color="#9aa4b2"))
        act_split.setData("split")
        act_split.setEnabled(not edit_locked)
        act_split.triggered.connect(lambda _=False, w=word_obj: self.open_inline_word_editor(w, split_mode=True))

        act_del = menu.addAction(txt_fn("ctx_delete_word", "Hide from text (keeps audio)"))
        act_del.setIcon(get_vector_icon("eye_off", size=ico_sz, color="#9aa4b2"))
        act_del.setData("delete")
        act_del.setEnabled(not edit_locked)
        act_del.triggered.connect(lambda _=False, w=word_obj: self.delete_word_from_transcript(w))

        if edit_locked:
            act_hint = menu.addAction(
                txt_fn("tt_edit_word_locked_streaming", "Word text editing unlocks after transcription finishes")
            )
            act_hint.setIcon(get_vector_icon("lock_closed", size=ico_sz, color="#6a6a6a"))
            act_hint.setData("streaming_hint")
            act_hint.setEnabled(False)

        menu.addSeparator()

        act_jump = menu.addAction(txt_fn("ctx_jump_to_waveform", "Jump to waveform"))
        act_jump.setIcon(get_vector_icon("waveform_bars", size=ico_sz, color="#9aa4b2"))
        act_jump.setData("jump")
        act_jump.triggered.connect(lambda _=False, w=word_obj: self._jump_word_to_waveform(w))

        tt_hide_text = txt_fn(
            "tt_hide_word_from_text",
            "Hides a misheard word or AI hallucination from the text only. Audio and video stay untouched - to cut a clip from your video, mark it with a color.",
        )

        def _on_menu_hovered(act):
            if act is act_del:
                tip = self._get_menu_tooltip_widget()
                if tip is not None:
                    try:
                        geo = menu.actionGeometry(act_del)
                        tip.prepare_content(tt_hide_text)
                        tip_w = tip.width()
                        tip_h = tip.height()
                        menu_tl = menu.mapToGlobal(QPoint(0, 0))
                        from gui.widgets.tooltip import TOOLTIP_EDGE_MARGIN
                        gap = config.S(6)
                        edge_margin = config.S(TOOLTIP_EDGE_MARGIN)
                        x = menu_tl.x() + menu.width() + gap
                        y = menu.mapToGlobal(QPoint(0, geo.top())).y()
                        scr = QGuiApplication.screenAt(menu.mapToGlobal(geo.center())) or QGuiApplication.primaryScreen()
                        if scr is not None:
                            sg = scr.availableGeometry()
                            if x + tip_w > sg.right() - edge_margin:
                                left_x = menu_tl.x() - tip_w - gap
                                if left_x >= sg.left() + edge_margin:
                                    x = left_x
                                else:
                                    x = max(sg.left() + edge_margin, sg.right() - tip_w - edge_margin)
                            y = max(sg.top() + edge_margin, min(y, sg.bottom() - tip_h - edge_margin))
                        tip.move(x, y)
                        tip.show()
                    except Exception:
                        tip.show_global(tt_hide_text, QCursor.pos())
            else:
                self._hide_canvas_tooltip()

        menu.hovered.connect(_on_menu_hovered)
        menu.aboutToHide.connect(self._hide_canvas_tooltip)

        return menu

    def build_hidden_marker_menu(self, marker: dict) -> QMenu:
        """Builds themed menu for restoring hidden word(s) at a micro-marker seam."""
        from gui.utils import get_vector_icon

        menu = QMenu(self)
        menu.setObjectName("HiddenMarkerMenu")
        self._style_context_menu(menu)

        mw = self.main_window
        txt_fn = getattr(mw, 'txt', lambda _k, d='': d)
        edit_locked = self._is_word_edit_locked_streaming()
        entries = list((marker or {}).get('entries') or [])
        ico_sz = max(13, config.S(14))

        header_txt = txt_fn("ctx_hidden_header", "HIDDEN FROM TEXT (AUDIO UNCHANGED)")
        menu.addAction(self._make_menu_section_header(menu, header_txt))

        restore_icon = get_vector_icon("restore", size=ico_sz, color="#5ce192")

        if len(entries) == 1:
            ent = entries[0]
            word_txt = str(ent.get('text', '')).strip() or "(...)"
            if len(word_txt) > 26:
                word_txt = word_txt[:25] + "..."
            lbl_tpl = txt_fn("ctx_restore_word", 'Restore "{word}" to transcript')
            lbl = lbl_tpl.replace("{word}", word_txt) if "{word}" in lbl_tpl else f'{lbl_tpl}: {word_txt}'
            act = menu.addAction(restore_icon, lbl)
            act.setData(("restore", ent.get('id')))
            act.setEnabled(not edit_locked)
            act.triggered.connect(lambda _=False, eid=ent.get('id'): self.restore_hidden_word(eid))
        elif len(entries) > 1:
            all_tpl = txt_fn("ctx_restore_all_here", "Restore all here ({count})")
            all_lbl = all_tpl.replace("{count}", str(len(entries)))
            act_all = menu.addAction(restore_icon, all_lbl)
            act_all.setData("restore_seam_all")
            act_all.setEnabled(not edit_locked)
            ids_ordered = [
                e.get('id')
                for e in sorted(
                    entries,
                    key=lambda item: (int(item.get('seq', 0)), float(item.get('end', item.get('start', 0.0)))),
                    reverse=True,
                )
                if e.get('id')
            ]

            def _restore_seam(_=False, eid_list=ids_ordered):
                self._restore_hidden_entries(eid_list, highlight_last=True)

            act_all.triggered.connect(_restore_seam)
            menu.addSeparator()

            item_tpl = txt_fn("ctx_restore_word_ts", 'Restore "{word}" [{ts}]')
            for ent in entries:
                word_txt = str(ent.get('text', '')).strip() or "(...)"
                if len(word_txt) > 22:
                    word_txt = word_txt[:21] + "..."
                ts_str = format_segment_timestamp(ent.get('start', 0.0), precise=False).strip("[]")
                lbl = item_tpl.replace("{word}", word_txt).replace("{ts}", ts_str)
                act_i = menu.addAction(restore_icon, lbl)
                act_i.setData(("restore", ent.get('id')))
                act_i.setEnabled(not edit_locked)
                act_i.triggered.connect(lambda _=False, eid=ent.get('id'): self.restore_hidden_word(eid))

        menu.addSeparator()
        act_hide_markers = menu.addAction(txt_fn("ctx_hide_hidden_markers", "Hide markers in text"))
        act_hide_markers.setIcon(get_vector_icon("eye_off", size=ico_sz, color="#9aa4b2"))
        act_hide_markers.setData("hide_markers")

        def _hide_markers(_=False):
            mw_in = self.main_window
            if mw_in is not None and hasattr(mw_in, '_set_show_hidden_word_markers'):
                mw_in._set_show_hidden_word_markers(False)
            elif mw_in is not None and getattr(mw_in, 'engine', None) is not None and hasattr(mw_in.engine, 'save_preferences'):
                mw_in.engine.save_preferences({'show_hidden_word_markers': False})
                self.invalidate_font_cache()
                self._calculate_layout()
                self.update()

        act_hide_markers.triggered.connect(_hide_markers)
        return menu

    def _open_hidden_marker_menu(self, marker: dict, global_pos) -> None:
        self._hide_canvas_tooltip()
        menu = self.build_hidden_marker_menu(marker)
        menu.exec(global_pos)

    def _open_word_context_menu(self, word_obj, global_pos) -> None:
        menu = self.build_word_context_menu(word_obj)
        self._context_menu_word_id = word_obj.get('id') if isinstance(word_obj, dict) else None
        self.update()

        def _clear_ctx_highlight():
            if getattr(self, '_context_menu_word_id', None) is not None:
                self._context_menu_word_id = None
                self.update()

        menu.aboutToHide.connect(_clear_ctx_highlight)
        try:
            menu.exec(global_pos)
        finally:
            _clear_ctx_highlight()
