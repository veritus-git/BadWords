#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: editor_stats_controller.py
ROLE: Green Zone Controller (Point 10A)
DESCRIPTION:
Decoupled controller owning editor statistics, color legend rendering, single-pass
text cut preview, visual layer calculation, assembly color/toggle synchronization,
cut-now actions, segment rebuilding, and plain-text transcript export/copy.
"""

import html
import os
from typing import Iterable, Optional

from PySide6.QtCore import Qt, QTimer, QVariantAnimation
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QHBoxLayout, QWidget

try:
    import shiboken6
    _shiboken_is_valid = shiboken6.isValid
except Exception:
    _shiboken_is_valid = None

import config
from gui.widgets.labels import QLabel


LEGEND_OP_KEYS = {
    "bad": "Violet",
    "repeat": "Navy",
    "typo": "Olive",
    "inaudible": "Chocolate",
    "silence_mark": "Tan",
}
LEGEND_CUT_KEYS = {
    "red_cut": "Violet",
    "blue_cut": "Navy",
    "green_cut": "Olive",
    "inaudible_cut": "Chocolate",
    "silence_cut": "Tan",
}
LEGEND_MEANINGS = {
    "Violet": "legend_meaning_bad",
    "Navy": "legend_meaning_repeat",
    "Olive": "legend_meaning_typo",
    "Tan": "legend_meaning_silence",
    "Chocolate": "legend_meaning_inaudible",
}

_VIOLET_ALIASES = frozenset({"violet", "red", "bad"})
_NAVY_ALIASES = frozenset({"navy", "blue", "repeat"})
_OLIVE_ALIASES = frozenset({"olive", "green", "typo"})
_CHOCOLATE_ALIASES = frozenset({"chocolate", "inaudible"})
_BROWN_ALIASES = frozenset({"brown"})
_TAN_ALIASES = frozenset({"tan", "silence_mark", "silence"})

_CANONICAL_COLOR_ALIASES = {
    "violet": _VIOLET_ALIASES,
    "red": _VIOLET_ALIASES,
    "bad": _VIOLET_ALIASES,
    "navy": _NAVY_ALIASES,
    "blue": _NAVY_ALIASES,
    "repeat": _NAVY_ALIASES,
    "olive": _OLIVE_ALIASES,
    "green": _OLIVE_ALIASES,
    "typo": _OLIVE_ALIASES,
    "chocolate": _CHOCOLATE_ALIASES,
    "inaudible": _CHOCOLATE_ALIASES,
    "brown": _BROWN_ALIASES,
    "tan": _TAN_ALIASES,
    "silence_mark": _TAN_ALIASES,
    "silence": _TAN_ALIASES,
}


def _is_qt_valid(obj) -> bool:
    """Returns False if a PySide6 C++ wrapper has already been destroyed."""
    if obj is None:
        return False
    if _shiboken_is_valid is not None:
        try:
            return bool(_shiboken_is_valid(obj))
        except RuntimeError:
            return False
        except TypeError:
            return True
    return True


# ---------------------------------------------------------------------------
# Pure, Qt-free helpers (zero GUI access, zero disk I/O)
# ---------------------------------------------------------------------------

def normalize_color_aliases(name: str) -> set[str]:
    """Expands a color/status name into its equivalent canonical alias set."""
    s = str(name or "").lower().strip()
    canonical = _CANONICAL_COLOR_ALIASES.get(s)
    if canonical is not None:
        return set(canonical)
    if s.startswith("custom_"):
        c = s.split("_", 1)[1].lower()
        return {s, c}
    return {s}


def legend_key_for_op(type_name, is_cut: bool) -> Optional[str]:
    """Map an op type (kept) or cut_type (removed) to its Resolve colour name."""
    t = str(type_name or "")
    table = LEGEND_CUT_KEYS if is_cut else LEGEND_OP_KEYS
    if t in table:
        return table[t]
    if is_cut and t.endswith("_cut"):
        t = t[:-4]
    if t.startswith("custom_"):
        c = t.split("_", 1)[1].lower()
        for name in config.RESOLVE_COLORS_HEX:
            if name.lower() == c:
                return name
    return None


def format_duration_short(seconds: float) -> str:
    """Formats seconds as M:SS (< 1h) or H:MM:SS (>= 1h), floored cleanly."""
    total_s = max(0, int(seconds))
    if total_s >= 3600:
        return f"{total_s // 3600}:{(total_s % 3600) // 60:02d}:{total_s % 60:02d}"
    return f"{total_s // 60}:{total_s % 60:02d}"


def calculate_visual_layer_pure(
    word_obj: dict,
    *,
    auto_filler_on: bool = True,
    show_typos: bool = True,
    mark_inaudible: bool = False,
) -> str:
    """
    Non-Destructive Two-Layer Engine (pure helper).

    BASE LAYER  - what the word 'is' permanently:
        manual_status (if set by user) > hard auto (hallucination/is_bad) >
        auto-filler (when Auto-Fillers ON) > algo repeat/bad > normal

    OVERLAY LAYER - a transient algo highlight that floats on top:
        active only when the matching toggle is ON and overlay_suppressed is False.
    """
    # INVARIANT (Point 8, Decisions 3B & 4A):
    # Base priority: manual_status (including Eraser 'normal') > unsuppressed hallucination/is_bad >
    # unsuppressed auto-filler (when Auto-Fillers ON) > algo_status ('repeat' / 'bad') > 'normal'.
    base = word_obj.get('manual_status')  # None means 'not set by user'
    is_suppressed = bool(word_obj.get('overlay_suppressed', False))
    if base is None:
        if (word_obj.get('_is_hallucination') or word_obj.get('is_bad')) and not is_suppressed:
            base = 'bad'
        elif word_obj.get('is_filler') and auto_filler_on and not is_suppressed:
            base = 'bad'
        elif word_obj.get('algo_status') == 'repeat':
            base = 'repeat'
        elif word_obj.get('algo_status') == 'bad':
            base = 'bad'
        else:
            base = 'normal'

    # INVARIANT (Point 8, Decision 3B): Toggle reload (Mark inaudible / Show typos ON)
    # clears overlay_suppressed so brown/green resurfaces on top without modifying manual_status.
    overlay = None
    if not is_suppressed:
        if show_typos and word_obj.get('algo_status') == 'typo':
            overlay = 'typo'
        elif mark_inaudible and (word_obj.get('is_inaudible') or word_obj.get('type') == 'inaudible'):
            overlay = 'inaudible'

    final = overlay if overlay is not None else base
    word_obj['status'] = final
    word_obj['selected'] = final in ('bad', 'inaudible', 'typo', 'repeat')
    return final


def build_auto_cut_alias_set(auto_cut_colors: Iterable) -> set[str]:
    """Expands an iterable of auto-cut color names into a unified lowercase alias set."""
    auto_cut_set: set[str] = set()
    if not auto_cut_colors:
        return auto_cut_set
    for c in auto_cut_colors:
        auto_cut_set.update(normalize_color_aliases(str(c)))
    return auto_cut_set


def is_status_auto_cut(status: str, auto_cut_set: set[str]) -> bool:
    """Returns True if status maps to a color currently selected for auto-cutting (zero-alloc hot path)."""
    if not status or status in ('normal', 'silence') or not auto_cut_set:
        return False
    # Fast-path: build_auto_cut_alias_set() already expands all canonical aliases into auto_cut_set.
    if status in auto_cut_set:
        return True
    s = status if isinstance(status, str) else str(status)
    sl = s.lower()
    if sl in ('normal', 'silence'):
        return False
    if sl in auto_cut_set:
        return True
    aliases = _CANONICAL_COLOR_ALIASES.get(sl)
    if aliases is not None:
        return bool(aliases & auto_cut_set)
    if sl.startswith("custom_"):
        return sl.split("_", 1)[1] in auto_cut_set
    return False


def compute_silence_stats(
    surviving_ops,
    cut_ops,
    total_dur: float,
    *,
    cut_enabled: bool,
    mark_enabled: bool,
) -> Optional[tuple[str, int, float, int]]:
    """Computes (i18n_key, count, removed_secs, pct) for the silence stats readout."""
    if cut_enabled:
        spans = [(op['start_s'], op['end_s']) for op in cut_ops if op.get('cut_type') == 'silence_cut']
        key = "lbl_silence_stats_cut"
    elif mark_enabled:
        spans = [(op['start_s'], op['end_s']) for op in surviving_ops if op.get('type') == 'silence_mark']
        key = "lbl_silence_stats_mark"
    else:
        return None
    secs = sum(max(0.0, e - s) for s, e in spans)
    pct = int(round(100.0 * secs / total_dur)) if total_dur > 0 else 0
    return (key, len(spans), secs, pct)


def compute_legend_stats(surviving_ops, cut_ops) -> tuple[dict, tuple]:
    """Single-pass aggregation of kept/removed counts and durations per Resolve color key."""
    stats: dict[str, list] = {}
    for ops, is_cut, field in ((surviving_ops, False, 'type'), (cut_ops, True, 'cut_type')):
        for op in ops:
            key = legend_key_for_op(op.get(field), is_cut)
            if not key:
                continue
            st = stats.setdefault(key, [0, 0.0, 0, 0.0])
            i = 2 if is_cut else 0
            st[i] += 1
            st[i + 1] += max(0.0, float(op.get('end_s', 0.0)) - float(op.get('start_s', 0.0)))
    sig = tuple(sorted((k, v[0], round(v[1], 1), v[2], round(v[3], 1)) for k, v in stats.items()))
    return stats, sig


_CANONICAL_LOWER_STATUSES = frozenset({'bad', 'repeat', 'typo', 'inaudible'})


def compute_text_cut_preview(
    words_data,
    *,
    auto_cut_set: set[str],
    mark_inaudible: bool,
    show_typos: bool,
) -> dict[int, str]:
    """
    Single-pass O(N) calculation of word IDs that the next Assemble will remove.
    Silence cuts never strike through spoken words; consecutive inaudible runs
    propagate cut status so visible '(...)' markers always match hidden tokens.
    """
    inaud_auto_cut = bool(_CHOCOLATE_ALIASES & auto_cut_set)
    preview: dict[int, str] = {}
    inaud_run: list[dict] = []

    def _flush_inaud_run() -> None:
        if not inaud_run:
            return
        if inaud_auto_cut or any(preview.get(m['id']) == 'cut' for m in inaud_run if 'id' in m):
            for m in inaud_run:
                if 'id' in m:
                    preview[m['id']] = 'cut'
        inaud_run.clear()

    for w in words_data or []:
        w_type = w['type'] if 'type' in w else None
        is_inaudible_token = bool(
            ('is_inaudible' in w and w['is_inaudible'])
            or w_type == 'inaudible'
            or ('text' in w and w['text'] == '(...)')
        )
        if is_inaudible_token:
            inaud_run.append(w)
        elif inaud_run:
            _flush_inaud_run()

        if w_type == 'silence' or 'id' not in w:
            continue

        wid = w['id']
        if 'is_assembled_cut' in w and w['is_assembled_cut']:
            preview[wid] = 'cut'
            continue

        status = w['status'] if 'status' in w else None
        if not status:
            status = 'inaudible' if is_inaudible_token else 'normal'
        elif (
            status == 'inaudible'
            and not mark_inaudible
            and (
                ('manual_status' not in w or w['manual_status'] != 'inaudible')
                or ('is_auto' in w and w['is_auto'])
            )
        ):
            status = 'inaudible' if inaud_auto_cut else 'normal'
        elif (
            status == 'typo'
            and not show_typos
            and (
                ('manual_status' not in w or w['manual_status'] != 'typo')
                or ('is_auto' in w and w['is_auto'])
            )
        ):
            status = 'normal'

        if is_inaudible_token and inaud_auto_cut:
            preview[wid] = 'cut'
            continue

        if status != 'normal' and status != 'silence':
            if status in _CANONICAL_LOWER_STATUSES:
                if status in auto_cut_set:
                    preview[wid] = 'cut'
            elif status in auto_cut_set or is_status_auto_cut(status, auto_cut_set):
                preview[wid] = 'cut'

    _flush_inaud_run()
    return preview


def rebuild_word_segments(words_data: list) -> list[list[dict]]:
    """Re-indexes dict word IDs sequentially, groups segments, and updates seg_start/seg_end."""
    segments_data: list[list[dict]] = []
    current_seg: list[dict] = []
    id_remap: dict = {}

    for idx, w in enumerate(words_data or []):
        if not isinstance(w, dict):
            continue
        old_id = w.get('id')
        if old_id is not None:
            id_remap[old_id] = idx
        w['id'] = idx
        if w.get('is_segment_start') and current_seg:
            segments_data.append(current_seg)
            current_seg = []
        current_seg.append(w)
    if current_seg:
        segments_data.append(current_seg)

    # Keep meta_hidden_words neighbor_id references synchronized with sequential IDs
    # so out-of-order restores never alias a different surviving word.
    if words_data and isinstance(words_data[0], dict):
        hidden_list = words_data[0].get('meta_hidden_words')
        if isinstance(hidden_list, list):
            for h in hidden_list:
                if not isinstance(h, dict):
                    continue
                old_nid = h.get('neighbor_id')
                if old_nid is not None:
                    h['neighbor_id'] = id_remap.get(old_nid)

    for seg in segments_data:
        if not seg:
            continue
        real_toks = [x for x in seg if x.get('type') != 'silence']
        s0 = float(real_toks[0].get('start', 0.0)) if real_toks else float(seg[0].get('start', 0.0))
        e0 = float(real_toks[-1].get('end', s0)) if real_toks else float(seg[-1].get('end', s0))
        for x in seg:
            x['seg_start'] = s0
            x['seg_end'] = e0

    return segments_data


def build_transcript_plaintext(
    words_data,
    *,
    is_segmented: bool,
    show_hidden_start: bool = False,
    exclude_cut_ids=None,
) -> Optional[str]:
    """
    Build a plain-text representation of the transcript.
    Segmented view -> one line per segment.
    Continuous view -> one long paragraph.
    When exclude_cut_ids is provided, words whose id is in exclude_cut_ids or
    that carry is_assembled_cut are omitted cleanly without extra blank lines
    or double spaces.
    Returns None if no words_data is provided.
    """
    if not words_data:
        return None

    skip_ids = set(exclude_cut_ids) if exclude_cut_ids is not None else None
    lines: list[str] = []
    current_line_words: list[str] = []

    for w in words_data:
        if w.get('type') in ('silence', 'inaudible'):
            continue
        if w.get('is_inaudible'):
            continue
        if w.get('is_hidden_start') and not show_hidden_start:
            continue
        if skip_ids is not None:
            if w.get('is_assembled_cut') or w.get('id') in skip_ids:
                continue

        if is_segmented and w.get('is_segment_start') and current_line_words:
            lines.append(' '.join(current_line_words))
            current_line_words = []

        text = w.get('text', '').strip()
        if text:
            current_line_words.append(text)

    if current_line_words:
        lines.append(' '.join(current_line_words))

    return '\n'.join(lines) if is_segmented else ' '.join(lines)


def build_safe_transcript_filename(timeline_name: str, *, clean: bool = False) -> str:
    """Builds a Unicode-safe TXT filename with 'Transcript' fallback for empty results."""
    raw = str(timeline_name or "")
    safe_name = "".join(c for c in raw if c.isalpha() or c.isdigit() or c in ' -_').strip(" .")
    if not safe_name:
        safe_name = "Transcript"
    suffix = "_clean" if clean else ""
    return f"BadWords_{safe_name}_transcript{suffix}.txt"


# ---------------------------------------------------------------------------
# Stateful Green-Zone Controller bound to BadWordsGUI
# ---------------------------------------------------------------------------

class EditorStatsController:
    """Owns Point 10A editor stats, legend, cut preview, assembly color sync, and text export."""

    def __init__(self, win):
        self.win = win
        self._pending_legend_stats: Optional[dict] = None
        self._legend_render_scheduled: bool = False

    def reset_pending_legend(self) -> None:
        """Clears any queued deferred legend render before tearing down/rebuilding UI."""
        self._pending_legend_stats = None
        self._legend_render_scheduled = False

    @staticmethod
    def calculate_visual_layer_for(win, word_obj: dict) -> str:
        """Computes and applies the two-layer visual status for any window/mock object."""
        auto_filler_on = (
            win.tgl_auto_filler.isChecked()
            if hasattr(win, 'tgl_auto_filler')
            else True
        )
        show_typos = hasattr(win, 'tgl_show_typos') and win.tgl_show_typos.isChecked()
        mark_inaud = hasattr(win, 'tgl_mark_inaudible') and win.tgl_mark_inaudible.isChecked()
        return calculate_visual_layer_pure(
            word_obj,
            auto_filler_on=auto_filler_on,
            show_typos=show_typos,
            mark_inaudible=mark_inaud,
        )

    def calculate_visual_layer(self, word_obj: dict) -> str:
        """Applies the non-destructive two-layer status engine to word_obj."""
        return self.calculate_visual_layer_for(self.win, word_obj)

    def finalize_analysis_words(self, updated_words, pre_words=None, pre_manual=None) -> None:
        """Updates visual layers, pushes Undo snapshot, and runs a single segment/preview rebuild."""
        win = self.win
        for w in (updated_words or []):
            if isinstance(w, dict) and not (w.get('is_inaudible') or w.get('type') == 'inaudible'):
                win._calculate_visual_layer(w)
        if pre_words and hasattr(win, 'undo_manager') and win.undo_manager:
            win.undo_manager.push({
                "type": "snapshot",
                "changes": True,
                "words_data": pre_words,
                "manual_edits": pre_manual or {},
            })
        # INVARIANT (Point 10A): Avoid double layout/cut calculation when _rebuild_segments_and_refresh_editor runs right after load_data.
        if hasattr(win, '_rebuild_segments_and_refresh_editor'):
            try:
                win.text_canvas.load_data(updated_words, refresh_preview=False)
            except TypeError:
                win.text_canvas.load_data(updated_words)
            win._rebuild_segments_and_refresh_editor()
        else:
            win.text_canvas.load_data(updated_words)
            if hasattr(win, '_refresh_cut_preview'):
                win._refresh_cut_preview()

    def rebuild_segments_and_refresh_editor(self) -> None:
        """Re-indexes word IDs, updates segment bounds, and refreshes canvas, waveform, and autosave."""
        win = self.win
        if not hasattr(win, 'text_canvas'):
            return
        words = getattr(win.text_canvas, 'words_data', None) or []
        win.segments_data = rebuild_word_segments(words)

        ch_idx = getattr(win, '_current_chapter_idx', -1)
        chapters = getattr(win, '_chapters', None) or []
        if len(chapters) > 1 and 0 <= ch_idx < len(chapters):
            chapters[ch_idx]['words'] = win._get_clean_words_data()

        # INVARIANT (Point 9, Decision 3A): Rebuild live Side-by-Side rows whenever
        # words_data topology changes (Undo/Redo snapshot, inline edit, split, delete, Compare)
        # so SBS view never paints stale detached word dictionaries.
        if getattr(win.text_canvas, 'is_sbs_mode', False):
            import algorithms as _alg
            _cur_script = win.text_script.toPlainText().strip() if hasattr(win, 'text_script') else ""
            if _cur_script:
                win.text_canvas.sbs_rows = _alg.build_side_by_side_alignment(_cur_script, words)

        win.text_canvas._calculate_layout()
        win.text_canvas.update()

        if hasattr(win, 'waveform_timeline') and win.waveform_timeline:
            win.waveform_timeline.set_words_data(words)
        elif hasattr(win, '_refresh_cut_preview'):
            win._refresh_cut_preview()

        if callable(getattr(win, 'mark_project_dirty', None)):
            win.mark_project_dirty("editor_stats_edit")
        if getattr(win, 'autosave_manager', None) and hasattr(win, '_build_autosave_payload'):
            win.autosave_manager.schedule(win._build_autosave_payload)

    def update_assembly_file_mode(self, is_file_mode=None) -> None:
        """Hides Resolve-only Scissors buttons and reserved Resolve colors in File Mode."""
        win = self.win
        if is_file_mode is None:
            src = getattr(win, '_transcription_source', None) or {}
            if src.get('source_type') in ('file', 'resolve'):
                is_file = (src.get('source_type') == 'file')
            else:
                is_file = (getattr(win, 'current_source_type', 'resolve') == 'file')
        else:
            is_file = bool(is_file_mode)

        for btn in getattr(win, '_assembly_scissors_buttons', []):
            if btn is not None:
                try:
                    btn.setVisible(not is_file)
                except RuntimeError:
                    pass

        div_res = getattr(win, '_assembly_reserved_divider', None)
        if div_res is not None:
            try:
                div_res.setVisible(not is_file)
            except RuntimeError:
                pass

        for rw in getattr(win, '_assembly_reserved_rows', []):
            if rw is not None:
                try:
                    rw.setVisible(not is_file)
                except RuntimeError:
                    pass

        any_visible_fav = False
        for entry in (getattr(win, '_favorite_proxies', {}) or {}).values():
            sc_btn = entry.get('scissors_btn')
            if sc_btn is not None:
                try:
                    sc_btn.setVisible(not is_file)
                except RuntimeError:
                    pass
            row_w = entry.get('row_widget')
            vis = not (is_file and entry.get('is_reserved'))
            if row_w is not None:
                try:
                    row_w.setVisible(vis)
                except RuntimeError:
                    pass
            if vis:
                any_visible_fav = True

        lbl_fav = getattr(win, 'lbl_pinned_favorites', None)
        if lbl_fav is not None:
            try:
                lbl_fav.setVisible(any_visible_fav)
            except RuntimeError:
                pass

        p_assembly = getattr(win, '_p_assembly', None)
        if p_assembly is not None:
            try:
                p_assembly.adjust_spacings()
            except Exception:
                pass

    def get_active_auto_cut_colors(self) -> list[str]:
        """Single authoritative source of truth syncing prefs['auto_cut_colors'] with live Assembly toggles."""
        win = self.win
        prefs = win.engine.load_preferences() or {}
        default_colors = getattr(config, 'DEFAULT_SETTINGS', {}).get('auto_cut_colors', ['Violet'])
        raw = prefs.get('auto_cut_colors', default_colors)
        auto_cut = list(raw) if isinstance(raw, list) else []
        buttons = getattr(win, 'color_cut_buttons', None)
        if buttons:
            for c_name, btn in buttons.items():
                aliases = normalize_color_aliases(c_name)
                if btn.isChecked():
                    if not any(str(c).lower() in aliases for c in auto_cut):
                        auto_cut.append(c_name)
                else:
                    auto_cut = [c for c in auto_cut if str(c).lower() not in aliases]
        return auto_cut

    def get_active_auto_cut_set(self) -> set[str]:
        """Returns the expanded lowercase alias set for currently active auto-cut colors."""
        return build_auto_cut_alias_set(self.get_active_auto_cut_colors())

    def _sync_favorite_proxy_checked(self, color_name: str, checked: bool) -> None:
        """Syncs a pinned favorite proxy button for a color without re-entering save signals."""
        favs = getattr(self.win, '_favorite_proxies', None) or {}
        entry = favs.get(f"cut_{str(color_name).lower()}")
        if not entry:
            return
        proxy = entry.get('proxy')
        if proxy is None or not _is_qt_valid(proxy):
            return
        if proxy.isChecked() != checked:
            proxy.blockSignals(True)
            try:
                proxy.setChecked(checked)
                upd = entry.get('update_icon')
                if callable(upd):
                    upd(checked, proxy)
            finally:
                proxy.blockSignals(False)

    def apply_project_auto_cut_colors(self, colors_list: list[str], refresh_preview: bool = True) -> None:
        """Sets active project auto_cut_colors across prefs, Assembly toggles, favorite proxies, legend, and preview."""
        win = self.win
        norm_list = list(colors_list) if isinstance(colors_list, list) else []
        prefs = win.engine.load_preferences() or {}
        prefs['auto_cut_colors'] = list(norm_list)
        win.engine.save_preferences(prefs)

        buttons = getattr(win, 'color_cut_buttons', None)
        if buttons:
            norm_lower = {str(c).lower() for c in norm_list}
            for c_name, btn in buttons.items():
                aliases = normalize_color_aliases(c_name)
                should_check = bool(norm_lower & aliases)
                if btn.isChecked() != should_check:
                    btn.blockSignals(True)
                    try:
                        btn.setChecked(should_check)
                        if hasattr(btn, '_update_auto_icon') and callable(btn._update_auto_icon):
                            btn._update_auto_icon(should_check, btn)
                    finally:
                        btn.blockSignals(False)
                self._sync_favorite_proxy_checked(c_name, should_check)

        win._legend_signature = None
        if refresh_preview:
            if hasattr(win, '_refresh_cut_preview'):
                win._refresh_cut_preview()
            else:
                self.refresh_cut_preview()

    def save_auto_cut_prefs(self) -> None:
        """Persists Assembly color cut toggle states and triggers a single preview refresh."""
        win = self.win
        if getattr(win, '_is_live_transcribing', False):
            win._user_modified_auto_cut_during_stream = True
        prefs = win.engine.load_preferences() or {}
        auto_cut = list(prefs.get('auto_cut_colors', []))
        buttons = getattr(win, 'color_cut_buttons', None)
        if buttons:
            for c_name, btn in buttons.items():
                aliases = normalize_color_aliases(c_name)
                if btn.isChecked():
                    if not any(str(c).lower() in aliases for c in auto_cut):
                        auto_cut.append(c_name)
                else:
                    auto_cut = [c for c in auto_cut if str(c).lower() not in aliases]
        prefs['auto_cut_colors'] = auto_cut
        win.engine.save_preferences(prefs)
        canvas = getattr(win, 'text_canvas', None)
        if canvas is not None and getattr(canvas, 'words_data', None):
            if callable(getattr(win, 'mark_project_dirty', None)):
                win.mark_project_dirty("auto_cut_colors")
        if hasattr(win, '_refresh_cut_preview'):
            win._refresh_cut_preview()
        else:
            self.refresh_cut_preview()

    def save_top_toggles_prefs(self) -> None:
        """Persists inaudible/typo top toggle states and refreshes waveform/preview."""
        win = self.win
        prefs = win.engine.load_preferences() or {}
        if hasattr(win, 'tgl_show_inaudible'):
            prefs['show_inaudible'] = win.tgl_show_inaudible.isChecked()
        if hasattr(win, 'tgl_show_typos'):
            prefs['show_typos'] = win.tgl_show_typos.isChecked()
        if hasattr(win, 'tgl_mark_inaudible'):
            prefs['mark_inaudible'] = win.tgl_mark_inaudible.isChecked()
        win.engine.save_preferences(prefs)
        if hasattr(win, '_refresh_cut_preview'):
            win._refresh_cut_preview()
        else:
            self.refresh_cut_preview()

    def save_silence_toggles_prefs(self) -> None:
        """Persists silence cut/mark toggle states and refreshes preview."""
        win = self.win
        prefs = win.engine.load_preferences() or {}
        if hasattr(win, 'tgl_silence_cut'):
            v_cut = win.tgl_silence_cut.isChecked()
            prefs['silence_cut'] = v_cut
            prefs['ui_tgl_silence_cut'] = v_cut
        if hasattr(win, 'tgl_silence_mark'):
            v_mark = win.tgl_silence_mark.isChecked()
            prefs['silence_mark'] = v_mark
            prefs['ui_tgl_silence_mark'] = v_mark
        win.engine.save_preferences(prefs)
        if hasattr(win, '_refresh_cut_preview'):
            win._refresh_cut_preview()
        else:
            self.refresh_cut_preview()

    def refresh_cut_preview(self, *, color_only: bool = False) -> None:
        """Recomputes cut preview once from current prefs/toggles (falls back to text preview when no waveform exists)."""
        win = self.win
        wt = None
        ap = getattr(win, 'audio_preview', None)
        if ap is not None and hasattr(ap, 'waveform_timeline'):
            wt = ap.waveform_timeline
        if wt is None:
            wt = getattr(win, 'waveform_timeline', None)
        if wt is not None and _is_qt_valid(wt):
            canvas = getattr(win, 'text_canvas', None)
            words = canvas.words_data if canvas else []
            try:
                wt.set_words_data(words, color_only=color_only)
            except TypeError:
                wt.set_words_data(words)
        else:
            self.update_text_cut_preview()

    def update_silence_stats(self, surviving_ops, cut_ops, total_dur: float) -> None:
        """Updates the silence stats label, clearing stale text when inactive and not fading out."""
        win = self.win
        lbl = getattr(win, 'lbl_silence_stats', None)
        if lbl is None or not _is_qt_valid(lbl):
            return
        cut_on = win.tgl_silence_cut.isChecked() if hasattr(win, 'tgl_silence_cut') else False
        mark_on = win.tgl_silence_mark.isChecked() if hasattr(win, 'tgl_silence_mark') else False
        if total_dur <= 0 and not surviving_ops and not cut_ops:
            try:
                lbl.setText("")
            except RuntimeError:
                pass
            return
        stats = compute_silence_stats(
            surviving_ops, cut_ops, total_dur, cut_enabled=cut_on, mark_enabled=mark_on
        )
        if stats is None:
            # INVARIANT (#030 / Point 10A): Leave text intact during active fade-out animation,
            # otherwise clear immediately so stale pause counts never linger.
            anim = getattr(win, '_silence_stats_fade_anim', None)
            eff = getattr(win, '_silence_stats_opacity_effect', None)
            anim_running = False
            if anim is not None and _is_qt_valid(anim):
                try:
                    anim_running = (anim.state() == QVariantAnimation.Running)
                except RuntimeError:
                    anim_running = False
            eff_opacity = 0.0
            if eff is not None and _is_qt_valid(eff):
                try:
                    eff_opacity = float(eff.opacity())
                except RuntimeError:
                    eff_opacity = 0.0
            if not anim_running and eff_opacity <= 0.01:
                try:
                    lbl.setText("")
                except RuntimeError:
                    pass
            return
        key, count, secs, pct = stats
        lbl.setText(win.txt(key).format(count=count, removed=format_duration_short(secs), pct=pct))
        lbl.update()

    def is_color_cut(self, status: str) -> bool:
        """Returns True if the given status corresponds to an active auto-cut color."""
        if not status or status == 'normal':
            return False
        return is_status_auto_cut(status, self.get_active_auto_cut_set())

    def update_text_cut_preview(self, surviving_ops=None, cut_ops=None, *, auto_cut_colors=None) -> None:
        """Updates text canvas cut strikethrough preview using a single O(N) pass."""
        win = self.win
        canvas = getattr(win, 'text_canvas', None)
        if canvas is None or not hasattr(canvas, 'set_cut_preview'):
            return
        if auto_cut_colors is not None:
            auto_cut_set = build_auto_cut_alias_set(auto_cut_colors)
        else:
            auto_cut_set = self.get_active_auto_cut_set()
        mark_inaudible = win.tgl_mark_inaudible.isChecked() if hasattr(win, 'tgl_mark_inaudible') else False
        show_typos = win.tgl_show_typos.isChecked() if hasattr(win, 'tgl_show_typos') else True
        preview = compute_text_cut_preview(
            canvas.words_data or [],
            auto_cut_set=auto_cut_set,
            mark_inaudible=mark_inaudible,
            show_typos=show_typos,
        )
        canvas.set_cut_preview(preview)

    def update_color_legend(self, surviving_ops, cut_ops) -> None:
        """Coalesces color legend updates via a single deferred timer guarded against torn-down layouts."""
        win = self.win
        if not hasattr(win, 'legend_layout') or win.legend_layout is None:
            return
        stats, sig = compute_legend_stats(surviving_ops, cut_ops)
        if sig == getattr(win, '_legend_signature', None):
            return
        win._legend_signature = sig
        self._pending_legend_stats = stats
        # INVARIANT (Point 10A): Coalesce rapid updates into a single QTimer.singleShot(0) render
        # so the newest stats always win and torn-down layouts after scale rebuild/close are never touched.
        if not self._legend_render_scheduled:
            self._legend_render_scheduled = True
            QTimer.singleShot(0, self._flush_pending_legend_render)

    def _flush_pending_legend_render(self) -> None:
        self._legend_render_scheduled = False
        stats = self._pending_legend_stats
        self._pending_legend_stats = None
        win = self.win
        if stats is None or getattr(win, '_is_closing', False):
            return
        lay = getattr(win, 'legend_layout', None)
        if lay is None or not _is_qt_valid(lay):
            return
        self.render_color_legend(stats)

    def render_color_legend(self, stats: dict) -> None:
        """Renders the Colors in this edit legend list inside win.legend_layout."""
        win = self.win
        lay = getattr(win, 'legend_layout', None)
        if lay is None or not _is_qt_valid(lay):
            return
        try:
            while lay.count():
                item = lay.takeAt(0)
                if item is None:
                    continue
                w = item.widget()
                if w is not None and _is_qt_valid(w):
                    w.setParent(None)
                    w.deleteLater()
        except RuntimeError:
            return

        matching_keys = [k for k in config.RESOLVE_COLORS_HEX if k in stats]
        has_items = bool(matching_keys)
        win._legend_has_items = has_items

        show_headers = getattr(win, 'prefs', {}).get('show_panel_headers', True)
        header_legend = getattr(win, 'header_legend', None)
        if header_legend is not None and _is_qt_valid(header_legend):
            header_legend.setVisible(show_headers)
        lbl_title = getattr(win, 'lbl_legend_title', None)
        if lbl_title is not None and _is_qt_valid(lbl_title):
            lbl_title.setVisible(show_headers)
        lbl_hint = getattr(win, 'lbl_legend_hint', None)
        if lbl_hint is not None and _is_qt_valid(lbl_hint):
            lbl_hint.setVisible(has_items and show_headers)
        div_legend = getattr(win, 'div_legend', None)
        if div_legend is not None and _is_qt_valid(div_legend):
            div_legend.setVisible(has_items and show_headers)

        if not has_items:
            empty = QLabel(win.txt("legend_empty"))
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: #808080; font-size: {config.FS_PX(9)}px;")
            lay.addWidget(empty)
            return

        # Load preferences ONCE before iterating colors
        prefs = win.engine.load_preferences() or {}
        markers: dict[str, list[str]] = {}
        for cm in prefs.get('custom_markers', []) or []:
            if cm.get('name') and cm.get('color'):
                markers.setdefault(cm['color'].lower(), []).append(cm['name'])

        default_cut = getattr(config, 'DEFAULT_SETTINGS', {}).get('auto_cut_colors', ['Violet'])
        raw_auto = prefs.get('auto_cut_colors', default_cut)
        auto_cut_list = [str(c).lower() for c in raw_auto] if isinstance(raw_auto, list) else []
        auto_cut_set = build_auto_cut_alias_set(auto_cut_list)
        cut_buttons = getattr(win, 'color_cut_buttons', None) or {}

        # INVARIANT (Point 10A): Silence color (Tan) is ALWAYS rendered at the very bottom.
        keys_to_render = [k for k in config.RESOLVE_COLORS_HEX if k in stats and k != "Tan"]
        if "Tan" in stats:
            keys_to_render.append("Tan")

        for key in keys_to_render:
            hex_col = config.RESOLVE_COLORS_HEX[key]
            kept_n, kept_s, cut_n, cut_s = stats[key]
            name = win.txt(f"resolve_color_{key.lower()}")
            if key in LEGEND_MEANINGS:
                meaning = win.txt(LEGEND_MEANINGS[key])
            else:
                meaning = ", ".join(markers.get(key.lower(), [])) or win.txt("legend_meaning_custom")
            parts = []
            if kept_n:
                parts.append(win.txt("legend_kept").format(count=kept_n, dur=format_duration_short(kept_s)))
            if cut_n:
                parts.append(win.txt("legend_removed").format(count=cut_n, dur=format_duration_short(cut_s)))
            if name.lower() != key.lower():
                parts.append(win.txt("legend_resolve_name").format(color=key))

            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(config.S(8))
            swatch = QLabel()
            swatch.setFixedSize(config.S(12), config.S(12))
            swatch.setStyleSheet(f"background: {hex_col}; border-radius: {config.S(2)}px;")
            h.addWidget(swatch, 0, Qt.AlignTop)
            text = QLabel(
                f"<b>{html.escape(name)}</b> · {html.escape(meaning)}"
                f"<br><span style='color:#808080'>{html.escape(' · '.join(parts))}</span>"
            )
            text.setWordWrap(True)
            h.addWidget(text, 1)

            if key == "Tan":
                lbl_managed = QLabel(win.txt("legend_silence_managed", "(managed in Silence panel)"))
                lbl_managed.setStyleSheet(f"color: #777777; font-size: {config.FS_PX(8.5)}px; font-style: italic;")
                lbl_managed.setToolTip(
                    win.txt("tt_legend_silence_managed", "Silence cutting is configured in the Silence panel.")
                )
                h.addWidget(lbl_managed, 0, Qt.AlignTop)
            else:
                if key in cut_buttons:
                    is_checked = cut_buttons[key].isChecked()
                else:
                    is_checked = bool(normalize_color_aliases(key) & auto_cut_set)

                cb = QCheckBox(win.txt("legend_remove"))
                cb.setChecked(is_checked)
                cb.setToolTip(win.txt("tt_legend_remove"))
                cb.toggled.connect(lambda c, k=key: win._on_legend_remove_toggled(k, c))
                h.addWidget(cb, 0, Qt.AlignTop)
            lay.addWidget(row)

    def on_legend_remove_toggled(self, key: str, checked: bool) -> None:
        """Legend checkbox = the colour's auto-cut (A) button, with single save and single preview refresh."""
        win = self.win
        if getattr(win, '_is_live_transcribing', False):
            win._user_modified_auto_cut_during_stream = True
        prefs = win.engine.load_preferences() or {}
        raw_auto_cut = list(prefs.get('auto_cut_colors', []))
        aliases = normalize_color_aliases(key)

        if checked:
            if not any(str(c).lower() in aliases for c in raw_auto_cut):
                raw_auto_cut.append(key)
        else:
            raw_auto_cut = [c for c in raw_auto_cut if str(c).lower() not in aliases]

        prefs['auto_cut_colors'] = raw_auto_cut
        win.engine.save_preferences(prefs)

        # INVARIANT (Point 10A): Block signals while syncing Assembly button and favorite proxy
        # so toggling from the legend triggers exactly 1 save and 1 cut-preview refresh.
        btn = (getattr(win, 'color_cut_buttons', None) or {}).get(key)
        if btn is not None and btn.isChecked() != checked:
            btn.blockSignals(True)
            try:
                btn.setChecked(checked)
                if hasattr(btn, '_update_auto_icon') and callable(btn._update_auto_icon):
                    btn._update_auto_icon(checked, btn)
            finally:
                btn.blockSignals(False)

        self._sync_favorite_proxy_checked(key, checked)
        if hasattr(win, '_refresh_cut_preview'):
            win._refresh_cut_preview()
        else:
            self.refresh_cut_preview()

    def on_cut_now_clicked(self, color_name: str) -> None:
        """Deletes clips of color_name from Resolve or offers to assemble without them if 0 exist."""
        from gui.components.dialogs import CustomMsgBox

        win = self.win
        rh = getattr(win.engine, 'resolve_handler', None)
        if rh:
            rh.get_current_timeline_name()

        localized_color_name = win.txt(f"resolve_color_{color_name.lower()}")
        title = win.txt("msg_cut_color_title").format(color=localized_color_name)
        desc = win.txt("msg_cut_color_desc")

        box = CustomMsgBox(
            win, title, desc,
            win.txt("btn_cut_new_timeline"),
            win.txt("btn_cut_current_timeline"),
            win.txt("btn_cancel"),
        )
        ret = box.exec()
        if ret == 2:
            return
        new_timeline = (ret == 1)
        res = win.engine.api_delete_clips_by_color(color_name, new_timeline) or {}

        tl_name = res.get("timeline_name", "")
        if not res.get("ok"):
            msg_title = win.txt("msg_warning")
            msg = win.txt("msg_cut_result_failed").format(error=res.get("error") or "?")
        elif res.get("deleted", 0) == 0:
            if self.offer_assemble_without(color_name, localized_color_name, tl_name):
                return
            msg_title = win.txt("msg_warning")
            msg = win.txt("msg_cut_result_none").format(
                color=localized_color_name,
                tl=tl_name,
                assemble=win.txt("btn_assemble"),
                original=win.txt("titlebar_original"),
            )
        else:
            msg_title = win.txt("msg_success")
            msg = win.txt("msg_cut_result_deleted").format(
                count=res["deleted"], color=localized_color_name, tl=tl_name
            )
        CustomMsgBox(win, msg_title, msg, win.txt("btn_ok")).exec()

    def offer_assemble_without(self, color_name: str, localized_color_name: str, tl_name: str) -> bool:
        """Offers a one-step assemble without color_name when Resolve has 0 clips of that color."""
        from gui.components.dialogs import CustomMsgBox

        win = self.win
        if getattr(win, '_is_live_transcribing', False):
            return False
        canvas = getattr(win, 'text_canvas', None)
        if not canvas or not canvas.words_data:
            return False
        is_silence = color_name.lower() == "tan"
        auto_btn = (getattr(win, 'color_cut_buttons', None) or {}).get(color_name)
        if not is_silence and auto_btn is None:
            return False

        probe = dict(win.engine.load_preferences() or {})
        probe['auto_cut_colors'] = [] if is_silence else [color_name]
        probe['silence_cut'] = is_silence
        probe['silence_mark'] = False
        rh = getattr(win.engine, 'resolve_handler', None)
        fps = getattr(rh, 'fps', None) or 24.0
        try:
            _, cut_ops = win.engine.calculate_timeline_structure_with_cuts(
                [dict(w) for w in canvas.words_data], fps, probe
            )
        except Exception:
            return False
        if not cut_ops:
            return False

        if is_silence:
            note = win.txt("msg_cut_offer_note_silence").format(setting=win.txt("lbl_detect_and_cut_silence"))
        else:
            note = win.txt("msg_cut_offer_note_auto").format(color=localized_color_name)
        msg = win.txt("msg_cut_offer_assemble").format(
            color=localized_color_name,
            tl=tl_name,
            assemble=win.txt("btn_assemble"),
            count=len(cut_ops),
            note=note,
        )
        box = CustomMsgBox(
            win,
            win.txt("msg_warning"),
            msg,
            win.txt("btn_cut_assemble_without").format(color=localized_color_name),
            win.txt("btn_cancel"),
        )
        if box.exec() == 1:
            if is_silence:
                win.tgl_silence_cut.setChecked(True)
            else:
                auto_btn.setChecked(True)
            win._on_assemble()
        return True

    def build_transcript_plaintext(self, exclude_cuts: bool = False) -> Optional[str]:
        """Builds plain-text transcript from current canvas words and view_mode preference."""
        win = self.win
        canvas = getattr(win, 'text_canvas', None)
        if canvas is None or not getattr(canvas, 'words_data', None):
            return None
        prefs = win.engine.load_preferences() or {}
        is_segmented = (prefs.get('view_mode', 'segmented') == 'segmented')
        exclude_cut_ids = None
        if exclude_cuts:
            mark_inaudible = win.tgl_mark_inaudible.isChecked() if hasattr(win, 'tgl_mark_inaudible') else False
            show_typos = win.tgl_show_typos.isChecked() if hasattr(win, 'tgl_show_typos') else True
            preview = compute_text_cut_preview(
                canvas.words_data or [],
                auto_cut_set=self.get_active_auto_cut_set(),
                mark_inaudible=mark_inaudible,
                show_typos=show_typos,
            )
            exclude_cut_ids = {wid for wid, state in preview.items() if state == 'cut'}
        return build_transcript_plaintext(
            canvas.words_data,
            is_segmented=is_segmented,
            show_hidden_start=bool(getattr(win, 'show_hidden_start', False)),
            exclude_cut_ids=exclude_cut_ids,
        )

    def on_export_transcript_txt(self, exclude_cuts: bool = False) -> None:
        """Exports the transcript as a plain UTF-8 .txt file with safe filename and OSError handling."""
        from gui.components.dialogs import CustomMsgBox

        win = self.win
        text = self.build_transcript_plaintext(exclude_cuts=exclude_cuts)
        if not text:
            if exclude_cuts and hasattr(win, '_show_temporary_status'):
                win._show_temporary_status(
                    win.txt("msg_transcript_clean_empty", "Nothing to export - all words are marked for removal.")
                )
            return

        saves_dir = getattr(
            win.engine.os_doc,
            'saves_dir',
            os.path.join(win.engine.os_doc.install_dir, "saves"),
        )
        try:
            os.makedirs(saves_dir, exist_ok=True)
        except OSError as exc:
            try:
                from osdoc import log_error
                log_error(f"Transcript TXT export dir failed for {saves_dir}: {exc}")
            except Exception:
                pass
            CustomMsgBox(win, win.txt("msg_warning"), str(exc), win.txt("btn_ok")).exec()
            return

        timeline_name = "Transcript"
        snap = getattr(win, '_transcription_source', None)
        if snap and snap.get('timeline_name'):
            timeline_name = snap['timeline_name']
        default_filename = build_safe_transcript_filename(timeline_name, clean=exclude_cuts)

        dlg_title = (
            win.txt("titlebar_export_txt_clean", "Export kept text as .txt")
            if exclude_cuts
            else win.txt("titlebar_export_txt")
        )
        path, _ = QFileDialog.getSaveFileName(
            win,
            dlg_title,
            os.path.join(saves_dir, default_filename),
            "Text Files (*.txt)",
        )
        if not path:
            return

        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(text)
        except OSError as exc:
            try:
                from osdoc import log_error
                log_error(f"Transcript TXT export failed for {path}: {exc}")
            except Exception:
                pass
            CustomMsgBox(win, win.txt("msg_warning"), str(exc), win.txt("btn_ok")).exec()
            return

        win._show_temporary_status(win.txt("msg_transcript_exported"))

    def on_copy_transcript_clipboard(self, exclude_cuts: bool = False) -> None:
        """Copies plain-text transcript to the system clipboard."""
        win = self.win
        text = self.build_transcript_plaintext(exclude_cuts=exclude_cuts)
        if not text:
            if exclude_cuts and hasattr(win, '_show_temporary_status'):
                win._show_temporary_status(
                    win.txt("msg_transcript_clean_empty", "Nothing to export - all words are marked for removal.")
                )
            return
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        clipboard.setText(text)
        win._show_temporary_status(win.txt("msg_transcript_copied"))
