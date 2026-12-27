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

from PySide6.QtCore import QRect, QSize, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLineEdit, QMenu, QPushButton

import config
from .helpers import compute_split_timestamps, resolve_word_list_index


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

    def delete_word_from_transcript(self, word_obj) -> bool:
        """
        Physically removes a token (or contiguous (...) run) from the transcript (3B).
        Stitches timestamps by extending the previous word's end to the removed token's end,
        or extending the next word's start backward when deleting the first word.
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

        rem_start = float(self.words_data[idx].get('start', 0.0))
        rem_end = float(self.words_data[end_idx].get('end', rem_start))
        was_seg_start = any(bool(self.words_data[k].get('is_segment_start')) for k in range(idx, end_idx + 1))
        head_meta = {
            k: v for k, v in self.words_data[0].items()
            if str(k).startswith('meta_') or k in ('clips_info', 'proxy_video_path')
        } if idx == 0 else {}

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

        self._sync_after_topology_change()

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
        """Opens a dark inline editor scaled to BOTH UI scale and transcript text size, blocking click-through."""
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
        rect = word_obj.get('_rect') or QRect(config.S(20), config.S(20), config.S(90), max(metrics.height(), config.S(24)))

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
        # INVARIANT (Point 12A): Clamp ed_y to both top and bottom bounds so editing a word
        # on the last line at 150%-200% scale never clips the editor border outside the canvas.
        min_y = config.S(4)
        max_y = max(min_y, self.height() - config.S(4) - ed_h)
        ed_y = max(min_y, min(max_y, rect.center().y() - ed_h // 2))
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
