#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: canvas/helpers.py
ROLE: Pure Qt-Free Canvas Helpers (Green Zone)
DESCRIPTION:
Stateless, fast unit-testable helpers for transcript formatting, RTL detection,
streaming mark preservation, visibility filtering, LTR/RTL continuous strikethrough
merging, RMS-valley word splitting, cached search matching, and safe word indexing.
"""

import bisect
from collections import deque
import re

import config

_CLEAN_WORD_RE = re.compile(r'[^\w\s]')
_RTL_ENGLISH_NAMES = frozenset({'arabic', 'hebrew', 'persian', 'urdu', 'yiddish', 'pashto', 'sindhi'})


def format_segment_timestamp(secs: float, precise: bool = False) -> str:
    """Formats a non-negative timestamp in seconds as [MM:SS] or [MM:SS.mmm]."""
    try:
        val = max(0.0, float(secs))
    except Exception:
        val = 0.0
    if precise:
        total_ms = int(round(val * 1000.0))
        m = total_ms // 60000
        s = (total_ms % 60000) // 1000
        ms = total_ms % 1000
        return f"[{m:02d}:{s:02d}.{ms:03d}]"
    total_s = int(round(val))
    m = total_s // 60
    s = total_s % 60
    return f"[{m:02d}:{s:02d}]"


def detect_rtl_mode(prefs: dict, words_data: list) -> bool:
    """Determines whether the transcript should lay out right-to-left."""
    prefs = prefs or {}
    lang_pref = prefs.get('lang', 'Auto')
    rtl_codes = getattr(config, 'RTL_LANGUAGES', {'ar', 'he', 'fa', 'ur', 'yi', 'ps', 'sd'})
    supported = getattr(config, 'SUPPORTED_LANGUAGES', {})
    rtl_native_names = {supported.get(code, code) for code in rtl_codes}

    if isinstance(lang_pref, str) and lang_pref.lower() != 'auto':
        if (
            lang_pref in rtl_native_names
            or lang_pref.lower() in rtl_codes
            or lang_pref.lower() in _RTL_ENGLISH_NAMES
        ):
            return True
    elif words_data and isinstance(words_data[0], dict):
        meta_lang = words_data[0].get('meta_language')
        if isinstance(meta_lang, str) and (
            meta_lang.lower() in rtl_codes or meta_lang.lower() in _RTL_ENGLISH_NAMES
        ):
            return True
    return False


def merge_manual_marks_into_words(source_words: list, target_words: list, layer_fn=None) -> int:
    """Preserves manual user markings made during live streaming when target_words replaces them."""
    if not source_words or not target_words:
        return 0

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


def filter_visible_words(
    words_data: list,
    *,
    show_hidden_start: bool = False,
    show_inaudible: bool = True,
) -> list:
    """Filters words for display: skips silence, optional hidden starts, and deduplicates (...) runs.

    # INVARIANT (Stage 9 / Point 12A): Consecutive inaudible tokens are collapsed in the view layer
    only (data remains intact in memory), while propagating is_segment_start when a hidden/filtered
    token opened a segment.
    """
    if not words_data:
        return []

    vis = []
    previous_was_inaudible = False
    force_segment_start = False

    for w in words_data:
        if w.get('type') == 'silence':
            continue

        if w.get('is_hidden_start') and not show_hidden_start:
            if w.get('is_segment_start'):
                force_segment_start = True
            continue

        is_inaudible = bool(w.get('is_inaudible') or w.get('type') == 'inaudible')
        if is_inaudible:
            if not show_inaudible:
                if w.get('is_segment_start'):
                    force_segment_start = True
                previous_was_inaudible = True
                continue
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


def _extract_color_key(item: dict) -> str:
    if 'color_key' in item and item['color_key'] is not None:
        return str(item['color_key']).lower()
    col = item.get('color')
    if col is None:
        return ''
    if hasattr(col, 'name'):
        try:
            return str(col.name()).lower()
        except Exception:
            pass
    return str(col).lower()


def merge_strikethrough_runs(items: list, *, y_tol: int, max_gap: int) -> list:
    """Merges adjacent cut-word strikethrough segments into continuous lines.

    # INVARIANT (Point 12A): Supports BOTH LTR (0 <= left - end_x <= max_gap) and
    RTL (0 <= start_x - right <= max_gap) merging on the same visual row while
    keeping distinct colors isolated (e.g. active karaoke #222222 never bleeds
    into #8a8a8a cut text). Any None or {"break": True} sentinel acts as a hard
    run separator so strikethroughs NEVER bridge across kept words.
    """
    if not items:
        return []

    runs = []
    current = None
    for item in items:
        if item is None or item.get('break'):
            if current is not None:
                runs.append(current)
                current = None
            continue

        mid_y = int(item['mid_y'])
        left = int(item['left'])
        right = int(item['right'])
        if right < left:
            left, right = right, left
        color = item.get('color')
        color_key = _extract_color_key(item)

        if current is not None:
            same_row = abs(mid_y - current['mid_y']) <= y_tol
            same_color = (color_key == current['color_key'])
            ltr_gap = left - current['end_x']
            rtl_gap = current['start_x'] - right
            adjacent_ltr = (0 <= ltr_gap <= max_gap)
            adjacent_rtl = (0 <= rtl_gap <= max_gap)

            if same_row and same_color and (adjacent_ltr or adjacent_rtl):
                current['start_x'] = min(current['start_x'], left)
                current['end_x'] = max(current['end_x'], right)
                continue
            runs.append(current)

        current = {
            'mid_y': mid_y,
            'start_x': left,
            'end_x': right,
            'color': color,
            'color_key': color_key,
        }

    if current is not None:
        runs.append(current)
    return runs


def compute_split_timestamps(
    tokens: list,
    span_start: float,
    span_end: float,
    *,
    rms_arr=None,
    pps: float = 0.0,
) -> list:
    """Splits [span_start, span_end] across tokens using RMS energy valleys + char weights."""
    k = len(tokens)
    if k <= 0:
        return []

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

    pps_f = float(pps or 0.0)
    has_rms = rms_arr is not None and len(rms_arr) > 4 and pps_f > 0.0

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
            idx0 = max(0, int(win_lo * pps_f))
            idx1 = min(len(rms_arr) - 1, int(win_hi * pps_f))
            if idx1 > idx0:
                best_idx = idx0
                best_score = float('inf')
                span_win = max(1e-6, win_hi - win_lo)
                for idx_p in range(idx0, idx1 + 1):
                    pt_t = idx_p / pps_f
                    dist_pen = 1e-4 * (abs(pt_t - target_t) / span_win)
                    score = float(rms_arr[idx_p]) + dist_pen
                    if score < best_score:
                        best_score = score
                        best_idx = idx_p
                chosen_t = max(lo_b, min(hi_b, best_idx / pps_f))

        bounds.append(chosen_t)
    bounds.append(s1)

    return [(round(bounds[j], 4), round(bounds[j + 1], 4)) for j in range(k)]


def find_search_matches(words_data: list, query: str) -> list:
    """Pure sliding-window search with per-word clean/raw caching.

    # INVARIANT (Sec. 11 / Point 12A): Skips silence and _hidden words, caches
    _search_cached_src/_search_clean/_search_raw per word dict, requires full match
    on leading query tokens and partial/contains match on the final token, and falls
    back to raw tokens when the query contains only punctuation/symbols.
    """
    if not words_data:
        return []
    q_stripped = str(query or '').strip()
    if not q_stripped:
        return []

    q_lower = q_stripped.lower()
    q_words = [_CLEAN_WORD_RE.sub('', q) for q in q_lower.split() if q]
    q_words = [q for q in q_words if q]
    if not q_words:
        q_words = [q for q in q_lower.split() if q]
        if not q_words:
            return []

    searchable = []
    for idx, w in enumerate(words_data):
        if not isinstance(w, dict) or w.get('type') == 'silence' or w.get('_hidden'):
            continue
        d_text = w.get('_display_text', w.get('text', ''))
        if not isinstance(d_text, str):
            d_text = str(d_text or '')
        if not d_text.strip():
            continue
        if w.get('_search_cached_src') != d_text:
            w['_search_cached_src'] = d_text
            w['_search_clean'] = _CLEAN_WORD_RE.sub('', d_text).lower()
            w['_search_raw'] = d_text.lower()
        searchable.append((idx, w['_search_clean'], w['_search_raw']))

    q_len = len(q_words)
    if q_len > len(searchable):
        return []

    matches = []
    for i in range(len(searchable) - q_len + 1):
        is_match = True
        matched_indices = []
        for j in range(q_len):
            idx, clean_text, raw_text = searchable[i + j]
            q_word = q_words[j]
            if j < q_len - 1:
                if q_word != clean_text and q_word != raw_text:
                    is_match = False
                    break
            else:
                if q_word not in clean_text and q_word not in raw_text:
                    is_match = False
                    break
            matched_indices.append(idx)
        if is_match:
            matches.append(matched_indices)

    return matches


def resolve_word_list_index(words_data: list, target_word: dict) -> int:
    """Finds target_word's real list index safely (identity -> id+text -> id fallback)."""
    if not words_data or not isinstance(target_word, dict):
        return -1

    for i, cand in enumerate(words_data):
        if cand is target_word:
            return i

    tid = target_word.get('id')
    ttext = target_word.get('text')
    if tid is not None:
        for i, cand in enumerate(words_data):
            if isinstance(cand, dict) and cand.get('id') == tid and cand.get('text') == ttext:
                return i
        for i, cand in enumerate(words_data):
            if isinstance(cand, dict) and cand.get('id') == tid:
                return i

    return -1


def collect_inaudible_run_indices(words_data: list, center_idx: int) -> list:
    """Returns real list indices covering a contiguous inaudible/silence run around center_idx."""
    if not words_data or not (0 <= center_idx < len(words_data)):
        return []
    center_w = words_data[center_idx]
    if not isinstance(center_w, dict):
        return []
    if not (center_w.get('is_inaudible') or center_w.get('type') == 'inaudible'):
        return [center_idx]

    start = center_idx
    while start > 0:
        prev_w = words_data[start - 1]
        if isinstance(prev_w, dict) and (
            prev_w.get('is_inaudible')
            or prev_w.get('type') in ('inaudible', 'silence')
        ):
            start -= 1
        else:
            break

    end = center_idx
    while end < len(words_data) - 1:
        nxt_w = words_data[end + 1]
        if isinstance(nxt_w, dict) and (
            nxt_w.get('is_inaudible')
            or nxt_w.get('type') in ('inaudible', 'silence')
        ):
            end += 1
        else:
            break

    return list(range(start, end + 1))


def natural_word_start(word: dict) -> float:
    """Returns a word's un-stitched natural start timestamp for ordering and seam grouping."""
    if not isinstance(word, dict):
        return 0.0
    return float(word.get('hidden_stitch_orig_start', word.get('start', 0.0)))


def natural_word_end(word: dict) -> float:
    """Returns a word's un-stitched natural end timestamp for ordering and gap calculation."""
    if not isinstance(word, dict):
        return 0.0
    return float(word.get('hidden_stitch_orig_end', word.get('end', word.get('start', 0.0))))


def group_hidden_words_by_seam(visible_words: list, hidden_words: list) -> list:
    """Groups meta_hidden_words entries into visual seams between adjacent visible words.

    Returns a list of seam dicts sorted by seam_index:
        {
            "seam_index": int,
            "prev_word": dict | None,
            "next_word": dict | None,
            "entries": list[dict],
            "start": float,
            "end": float,
        }
    Skips non-transcript layout placeholders (script words/bg/placeholders and separators).
    """
    if not hidden_words:
        return []

    real_vis = [
        w for w in (visible_words or [])
        if isinstance(w, dict)
        and w.get('type') != 'silence'
        and not w.get('is_script_word')
        and not w.get('is_script_bg')
        and not w.get('is_script_placeholder')
        and not ('_separator_y' in w and '_rect' not in w and 'text' not in w)
    ]

    valid_hidden = [h for h in hidden_words if isinstance(h, dict)]
    if not valid_hidden:
        return []

    valid_hidden.sort(key=lambda h: (float(h.get('start', 0.0)), float(h.get('end', 0.0))))

    buckets = {}
    n_vis = len(real_vis)
    # INVARIANT (Point 12B): Use binary search over natural starts to avoid O(H * N) scans on multi-hour transcripts.
    vis_starts = [natural_word_start(vw) for vw in real_vis]
    vis_monotonic = all(vis_starts[i] <= vis_starts[i + 1] for i in range(n_vis - 1)) if n_vis > 1 else True
    for entry in valid_hidden:
        if n_vis == 0:
            seam_idx = 0
        else:
            h_start = float(entry.get('start', 0.0))
            stitch_mode = entry.get('stitch_mode')
            neighbor_id = entry.get('neighbor_id')
            seam_idx = n_vis
            start_i = bisect.bisect_left(vis_starts, h_start - 1e-6) if vis_monotonic else 0
            for i in range(start_i, n_vis):
                vw = real_vis[i]
                vw_start = vis_starts[i]
                if vw_start > h_start + 1e-6:
                    seam_idx = i
                    break
                if abs(vw_start - h_start) <= 1e-6:
                    if stitch_mode == 'next' and neighbor_id is not None and vw.get('id') == neighbor_id:
                        seam_idx = i
                        break
                    if stitch_mode == 'next' and i == 0:
                        seam_idx = 0
                        break
        buckets.setdefault(seam_idx, []).append(entry)

    groups = []
    for seam_idx in sorted(buckets.keys()):
        entries = buckets[seam_idx]
        prev_w = real_vis[seam_idx - 1] if 0 < seam_idx <= n_vis else None
        next_w = real_vis[seam_idx] if 0 <= seam_idx < n_vis else None
        starts = [float(e.get('start', 0.0)) for e in entries]
        ends = [float(e.get('end', e.get('start', 0.0))) for e in entries]
        groups.append({
            "seam_index": seam_idx,
            "prev_word": prev_w,
            "next_word": next_w,
            "entries": entries,
            "start": min(starts) if starts else 0.0,
            "end": max(ends) if ends else 0.0,
        })
    return groups
