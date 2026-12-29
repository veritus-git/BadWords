#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: timeline_clock.py
ROLE: Pure Playback Math & Karaoke Indexing Helpers (GUI-free)
DESCRIPTION:
Deterministic O(log C) cut-interval prefix-sum timeline mapping, clean_ops conversion,
ASR v2 / legacy karaoke highlight index construction, SMPTE timecode, and MM:SS formatting.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class CutTimelineCache:
    """Immutable prefix-sum cache of merged active cut intervals for O(log C) lookups."""
    cut_intervals: List[Tuple[float, float]]
    cut_starts: List[float]
    cut_ends: List[float]
    cut_prefix_dur: List[float]
    kept_prefix_end: List[float]
    final_duration: float


def build_cut_cache(
    segments: Optional[Sequence[Dict[str, Any]]],
    cut_ranges: Optional[Sequence[Sequence[float]]],
    raw_dur: float,
) -> CutTimelineCache:
    """
    Builds sorted, merged (0.03s threshold) cut intervals and parallel prefix-sum arrays.
    # INVARIANT (Point 13): Preserves Point 12B O(log C) prefix-sum arrays so multi-hour
    # timelines with 5,000+ cuts never linearly scan intervals during 60-144 FPS playback.
    """
    raw_dur = max(0.0, float(raw_dur or 0.0))
    cuts: List[Tuple[float, float]] = []
    for seg in (segments or ()):
        if seg.get("is_cut"):
            s_s = float(seg.get("start_s", 0.0))
            e_s = float(seg.get("end_s", 0.0))
            if e_s > s_s + 0.01:
                cuts.append((s_s, e_s))
    if not cuts:
        for r in (cut_ranges or ()):
            if len(r) >= 2:
                s_s, e_s = float(r[0]), float(r[1])
                if e_s > s_s + 0.01:
                    cuts.append((s_s, e_s))

    if not cuts:
        return CutTimelineCache(
            cut_intervals=[],
            cut_starts=[],
            cut_ends=[],
            cut_prefix_dur=[0.0],
            kept_prefix_end=[],
            final_duration=raw_dur,
        )

    cuts.sort(key=lambda x: x[0])
    merged: List[Tuple[float, float]] = [cuts[0]]
    for cur in cuts[1:]:
        prev_s, prev_e = merged[-1]
        if cur[0] <= prev_e + 0.03:
            merged[-1] = (prev_s, max(prev_e, cur[1]))
        else:
            merged.append(cur)

    cut_starts: List[float] = []
    cut_ends: List[float] = []
    cut_prefix_dur: List[float] = [0.0]
    kept_prefix_end: List[float] = []
    cut_dur = 0.0
    cursor = 0.0
    acc_kept = 0.0
    for c_start, c_end in merged:
        cs = max(0.0, float(c_start))
        ce = max(cs, float(c_end))
        if raw_dur > 0.0:
            s = max(cursor, min(raw_dur, cs))
            e = max(s, min(raw_dur, ce))
            kept_len = s - cursor
            if kept_len > 0.0:
                acc_kept += kept_len
            if e > s:
                cut_dur += (e - s)
            cursor = e
        cut_starts.append(cs)
        cut_ends.append(ce)
        cut_prefix_dur.append(cut_dur)
        kept_prefix_end.append(acc_kept)

    final_dur = max(0.0, raw_dur - cut_dur) if raw_dur > 0.0 else 0.0
    return CutTimelineCache(
        cut_intervals=merged,
        cut_starts=cut_starts,
        cut_ends=cut_ends,
        cut_prefix_dur=cut_prefix_dur,
        kept_prefix_end=kept_prefix_end,
        final_duration=final_dur,
    )


def raw_to_final_time(cache: CutTimelineCache, raw_t: float, raw_dur: float) -> float:
    """Maps a timestamp on the raw timeline into elapsed kept time in O(log C)."""
    raw_dur = max(0.0, float(raw_dur or 0.0))
    t = max(0.0, float(raw_t))
    if raw_dur > 0.0:
        t = min(raw_dur, t)
    cut_starts = cache.cut_starts
    final_dur = float(cache.final_duration)
    if not cut_starts:
        return max(0.0, min(final_dur if final_dur > 0.0 else t, t))

    idx = bisect.bisect_right(cut_starts, t)
    if idx == 0:
        cut_before = 0.0
    else:
        last_i = idx - 1
        cut_before = cache.cut_prefix_dur[last_i]
        cs = cut_starts[last_i]
        ce = cache.cut_ends[last_i]
        e = t if t < ce else ce
        if e > cs:
            cut_before += (e - cs)
    return max(0.0, min(final_dur if final_dur > 0.0 else t, t - cut_before))


def final_to_raw_time(cache: CutTimelineCache, final_t: float, raw_dur: float) -> float:
    """Maps a timestamp in final (post-cut) time back onto the raw timeline in O(log C)."""
    raw_dur = max(0.0, float(raw_dur or 0.0))
    if raw_dur <= 0.0:
        return 0.0
    target = max(0.0, float(final_t))
    cut_ends = cache.cut_ends
    if not cut_ends:
        return min(raw_dur, target)

    kept_prefix_end = cache.kept_prefix_end
    n = len(kept_prefix_end)
    thresh = target - 1e-6
    pos = bisect.bisect_left(kept_prefix_end, thresh)
    # Skip zero-width kept spans (e.g. a cut starting at 0.0) to match linear walk identically.
    while pos < n and (
        (pos == 0 and kept_prefix_end[0] <= 0.0)
        or (pos > 0 and kept_prefix_end[pos] <= kept_prefix_end[pos - 1])
    ):
        pos += 1
    if pos == 0:
        return max(0.0, min(raw_dur, target))
    if pos < n:
        prev_end_raw = min(raw_dur, cut_ends[pos - 1])
        prev_kept = kept_prefix_end[pos - 1]
        return max(0.0, min(raw_dur, prev_end_raw + (target - prev_kept)))
    prev_end_raw = min(raw_dur, cut_ends[-1])
    prev_kept = kept_prefix_end[-1]
    if prev_end_raw < raw_dur and prev_kept + (raw_dur - prev_end_raw) >= thresh:
        return max(0.0, min(raw_dur, prev_end_raw + (target - prev_kept)))
    return raw_dur


def compute_seek_slider_value(cache: CutTimelineCache, raw_t: float, raw_dur: float) -> int:
    """Computes slider_seek position (0..1000) in final (post-cut) timeline coordinates."""
    raw_dur = max(0.0, float(raw_dur or 0.0))
    final_dur = float(cache.final_duration)
    if final_dur > 0.001:
        final_cur = raw_to_final_time(cache, raw_t, raw_dur)
        ratio = max(0.0, min(1.0, final_cur / final_dur))
    elif raw_dur > 0.001:
        ratio = max(0.0, min(1.0, max(0.0, float(raw_t)) / raw_dur))
    else:
        ratio = 0.0
    return int(round(ratio * 1000.0))


def find_cut_for_skip(cache: CutTimelineCache, audio_t: float) -> Optional[Tuple[float, float]]:
    """O(log C) lookup returning (c_start, c_end) when audio_t lies inside a skippable cut."""
    cut_intervals = cache.cut_intervals
    if not cut_intervals:
        return None
    t = float(audio_t)
    idx_c = bisect.bisect_right(cache.cut_starts, t + 0.01)
    for cand_i in (idx_c - 1, idx_c):
        if 0 <= cand_i < len(cut_intervals):
            c_start, c_end = cut_intervals[cand_i]
            if c_start - 0.01 <= t < c_end - 0.02:
                return (c_start, c_end)
    return None


def audio_to_original_time(
    clean_ops: Optional[Sequence[Dict[str, Any]]],
    audio_t: float,
    fps: float = 24.0,
) -> float:
    """Maps assembled audio time back onto original timeline seconds using clean_ops."""
    if not clean_ops:
        return audio_t
    fps_f = float(fps or 24.0)
    if fps_f <= 0.0:
        fps_f = 24.0
    audio_frames = audio_t * fps_f
    current_audio_f = 0.0
    for op in clean_ops:
        dur = op["e"] - op["s"]
        if current_audio_f <= audio_frames < current_audio_f + dur:
            return (op["s"] + (audio_frames - current_audio_f)) / fps_f
        current_audio_f += dur
    return clean_ops[-1]["e"] / fps_f


def original_to_audio_time(
    clean_ops: Optional[Sequence[Dict[str, Any]]],
    orig_t: float,
    fps: float = 24.0,
) -> float:
    """Maps original timeline seconds into assembled audio time using clean_ops."""
    if not clean_ops:
        return orig_t
    fps_f = float(fps or 24.0)
    if fps_f <= 0.0:
        fps_f = 24.0
    orig_frames = orig_t * fps_f
    current_audio_f = 0.0
    for op in clean_ops:
        if orig_frames < op["s"]:
            break
        if op["s"] <= orig_frames <= op["e"]:
            return (current_audio_f + (orig_frames - op["s"])) / fps_f
        current_audio_f += (op["e"] - op["s"])
    return current_audio_f / fps_f


def build_highlight_index(
    words: Optional[Sequence[Dict[str, Any]]],
    default_legacy_offset: float = 0.133,
) -> Tuple[List[float], List[int]]:
    """
    Builds sorted effective word start timestamps and matching indices for O(log N) karaoke lookup.
    Respects ASR v2 (0.0s offset) vs legacy (+default_legacy_offset), skips silence items,
    merges consecutive inaudible runs, and honors manual start locks / anchors.
    """
    if not words:
        return [], []
    is_asr_v2 = bool(isinstance(words[0], dict) and words[0].get("meta_asr_version") == 2)
    default_off = 0.0 if is_asr_v2 else float(default_legacy_offset)
    eff_starts: List[float] = []
    word_indices: List[int] = []
    prev_was_inaud = False
    for i, w_item in enumerate(words):
        if not isinstance(w_item, dict) or w_item.get("type") == "silence":
            continue
        is_inaud = bool(w_item.get("is_inaudible") or w_item.get("type") == "inaudible")
        if is_inaud:
            if prev_was_inaud:
                continue
            prev_was_inaud = True
        else:
            prev_was_inaud = False
        start_moved = bool(
            w_item.get("manual_locked_start")
            or w_item.get("manual_edited_start")
            or (w_item.get("manual_time_edited") and "manual_edited_start" not in w_item and "orig_end" not in w_item)
        )
        if start_moved:
            eff_start = float(w_item.get("start", 0.0))
        elif "anchor_start" in w_item:
            eff_start = float(w_item["anchor_start"])
        else:
            eff_start = float(w_item.get("start", 0.0)) + default_off
        eff_starts.append(eff_start)
        word_indices.append(i)
    return eff_starts, word_indices


def find_highlight_word_index(
    eff_starts: Sequence[float],
    word_indices: Sequence[int],
    orig_t: float,
) -> int:
    """Returns the word index active at orig_t (with 15ms lookahead), or -1 if none."""
    if not eff_starts:
        return -1
    match_t = float(orig_t) + 0.015
    pos = bisect.bisect_right(eff_starts, match_t) - 1
    return int(word_indices[pos]) if pos >= 0 else -1


def format_smpte_timecode(
    seconds: float,
    fps: float = 24.0,
    start_frame: int = 0,
) -> str:
    """
    Formats seconds to SMPTE timecode (HH:MM:SS:FF) matching DaVinci Resolve.
    # INVARIANT (Point 13): Uses rounded nominal FPS (23.976->24, 29.97->30, 59.94->60)
    # matching ResolveHandler._frames_to_tc, BadWords Bridge.lua, and resolve_py_bridge.py.
    """
    fps_f = float(fps or 24.0)
    if fps_f <= 0.0:
        fps_f = 24.0
    sf = int(start_frame or 0)
    # Fallback start frame 01:00:00:00 (standard DaVinci Resolve timeline start)
    if sf <= 0 and fps_f > 0.0:
        sf = int(3600 * fps_f)
    int_fps = max(1, int(round(fps_f)))
    curr_frame = max(0, sf + int(round(max(0.0, float(seconds or 0.0)) * fps_f)))
    ff = curr_frame % int_fps
    total_s = curr_frame // int_fps
    ss = total_s % 60
    mm = (total_s // 60) % 60
    hh = total_s // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def format_mmss(seconds: float) -> str:
    """Formats seconds compactly as M:SS (or H:MM:SS above 1 hour)."""
    total = max(0, int(round(float(seconds or 0.0))))
    hh, rem = divmod(total, 3600)
    mm, ss = divmod(rem, 60)
    if hh > 0:
        return f"{hh}:{mm:02d}:{ss:02d}"
    return f"{mm}:{ss:02d}"
