#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: waveform/boundaries.py
ROLE: WaveformBoundariesMixin (word/silence handles, overrides, snap, undo/redo, locks)
"""

from __future__ import annotations

import bisect
import copy
import html
import math
import os
import sys
import time
from typing import Optional, List, Dict, Any, Tuple

import numpy as np
from PySide6.QtCore import Qt, QRectF, QPointF, QPoint, QLineF, Signal, QThread, QTimer, QSize
from PySide6.QtGui import (
    QPainter,
    QColor,
    QPen,
    QBrush,
    QPainterPath,
    QPixmap,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget, QSizePolicy, QMenu

import config
from engine.waveform import WaveformPeaks, WaveformExtractor
from gui.utils import get_vector_icon, get_vector_pixmap
from osdoc import log_info, log_error
from .geometry import (
    RESOLVE_CLIP_COLORS,
    CUT_VOID_COLOR,
    get_segment_color,
    choose_ruler_step,
    compute_visual_gain,
    compute_waveform_columns,
    build_filled_timeline_segments,
    WaveformWorker,
)

class WaveformBoundariesMixin:
    """Boundary editing & override mixin for WaveformTimelineWidget."""

    _TIMING_UNDO_KEYS = (
        "start", "end", "anchor_start", "seg_start", "seg_end",
        "orig_start", "orig_end", "orig_anchor_start",
        "manual_locked_start", "manual_locked_end",
        "manual_edited_start", "manual_edited_end",
        "manual_time_edited",
    )

    @staticmethod
    def _is_word_edge_edited(w: Dict[str, Any], edge: str) -> bool:
        """Checks whether a specific boundary edge ('start' or 'end') was manually moved or locked."""
        if edge == "start":
            if w.get("manual_locked_start"):
                return True
            if "manual_edited_start" in w:
                return bool(w.get("manual_edited_start"))
            if "orig_start" in w:
                return abs(float(w.get("start", 0.0)) - float(w["orig_start"])) > 1e-4
            return bool(w.get("manual_time_edited")) and ("orig_end" not in w)
        if w.get("manual_locked_end"):
            return True
        if "manual_edited_end" in w:
            return bool(w.get("manual_edited_end"))
        if "orig_end" in w:
            return abs(float(w.get("end", 0.0)) - float(w["orig_end"])) > 1e-4
        return bool(w.get("manual_time_edited")) and ("orig_start" not in w)

    def clear_pending_locks(self) -> None:
        """Cancels any pending 3.0s auto-lock grace entries without locking them."""
        self._auto_lock_timer.stop()
        self._pending_lock_edges.clear()
        self.update()

    def commit_pending_locks(self) -> None:
        """Immediately commits all pending grace-period boundaries to locked state."""
        self._commit_pending_locks()

    def _schedule_autosave(self) -> None:
        mw = self.main_window
        if mw and callable(getattr(mw, "mark_project_dirty", None)):
            mw.mark_project_dirty("waveform_boundary")
        if mw and getattr(mw, "autosave_manager", None) and hasattr(mw, "_build_autosave_payload"):
            mw.autosave_manager.schedule(mw._build_autosave_payload)

    def _commit_pending_locks(self) -> None:
        """Auto-lock callback triggered 3.0s after boundary adjustment or by clicking open padlock."""
        self._auto_lock_timer.stop()
        if not self._pending_lock_edges:
            return
        pending_items = list(self._pending_lock_edges.values())
        self._pending_lock_edges.clear()
        for target_w, edge in pending_items:
            if edge == "start":
                target_w["manual_locked_start"] = True
            else:
                target_w["manual_locked_end"] = True
            target_w["manual_time_edited"] = True
        self._words_cache_gen += 1
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        self._schedule_autosave()
        self.update()

    def _capture_timing_undo(
        self,
        targets: List[Tuple[Dict[str, Any], str]],
        extra_words: Optional[List[Optional[Dict[str, Any]]]] = None,
    ) -> Dict[Any, Dict[str, Any]]:
        snap: Dict[Any, Dict[str, Any]] = {}
        for tw, _ in targets:
            wid = tw.get("id")
            if wid is None or wid in snap:
                continue
            snap[wid] = {k: tw.get(k) for k in self._TIMING_UNDO_KEYS if k in tw}
        for ew in (extra_words or ()):
            if not isinstance(ew, dict):
                continue
            wid = ew.get("id")
            if wid is None or wid in snap:
                continue
            snap[wid] = {k: ew.get(k) for k in self._TIMING_UNDO_KEYS if k in ew}
        return snap

    def _push_timing_undo(self, pre_snap: Dict[Any, Dict[str, Any]]) -> None:
        if not pre_snap:
            return
        if self.main_window and hasattr(self.main_window, "undo_manager") and self.main_window.undo_manager:
            self.main_window.undo_manager.push({
                "type": "timing",
                "changes": pre_snap,
            })

    def _ensure_original_timestamps(self, target_w: Dict[str, Any], edge: str) -> None:
        """Records the original BadWords ASR timestamp once before the first manual move."""
        if edge == "start":
            if "orig_start" not in target_w:
                target_w["orig_start"] = round(float(target_w.get("start", 0.0)), 4)
            if "orig_anchor_start" not in target_w:
                default_off = self._cached_default_offset
                target_w["orig_anchor_start"] = round(
                    float(target_w.get("anchor_start", float(target_w.get("start", 0.0)) + default_off)),
                    4,
                )
        else:
            if "orig_end" not in target_w:
                target_w["orig_end"] = round(float(target_w.get("end", float(target_w.get("start", 0.0)) + 0.05)), 4)

    @staticmethod
    def _is_inaudible_word(w: Any) -> bool:
        return isinstance(w, dict) and bool(w.get("is_inaudible") or w.get("type") == "inaudible")

    @staticmethod
    def _handle_extra_undo_words(handle: Dict[str, Any]) -> List[Dict[str, Any]]:
        extra: List[Dict[str, Any]] = []
        if isinstance(handle.get("prev_word"), dict):
            extra.append(handle["prev_word"])
        for key in ("inaudible_group", "prev_inaudible_group"):
            grp = handle.get(key)
            if isinstance(grp, list):
                extra.extend(w for w in grp if isinstance(w, dict))
        return extra

    def _handle_can_reset(self, handle: Dict[str, Any]) -> bool:
        """Returns True if any target edge (or merged (...) sub-part) has a recorded original timestamp or lock."""
        for tw, edge in handle.get("targets", []):
            if edge == "start":
                if "orig_start" in tw and abs(float(tw.get("start", 0.0)) - float(tw["orig_start"])) > 1e-4:
                    return True
                if tw.get("manual_locked_start"):
                    return True
            else:
                if "orig_end" in tw and abs(float(tw.get("end", 0.0)) - float(tw["orig_end"])) > 1e-4:
                    return True
                if tw.get("manual_locked_end"):
                    return True

        is_end_h = (handle.get("kind") == "end")
        grp = handle.get("inaudible_group")
        if isinstance(grp, list) and len(grp) > 1:
            for j, gw in enumerate(grp):
                if j > 0:
                    if "orig_start" in gw and abs(float(gw.get("start", 0.0)) - float(gw["orig_start"])) > 1e-4:
                        return True
                    if gw.get("manual_locked_start"):
                        return True
                if is_end_h or j < len(grp) - 1:
                    if "orig_end" in gw and abs(float(gw.get("end", 0.0)) - float(gw["orig_end"])) > 1e-4:
                        return True
                    if gw.get("manual_locked_end"):
                        return True

        pgrp = handle.get("prev_inaudible_group")
        if isinstance(pgrp, list) and len(pgrp) > 1:
            for j, gw in enumerate(pgrp):
                if j > 0:
                    if "orig_start" in gw and abs(float(gw.get("start", 0.0)) - float(gw["orig_start"])) > 1e-4:
                        return True
                if "orig_end" in gw and abs(float(gw.get("end", 0.0)) - float(gw["orig_end"])) > 1e-4:
                    return True
        return bool(handle.get("is_locked") or handle.get("is_edited"))

    def _snap_boundary_time(
        self,
        handle: Dict[str, Any],
        raw_t: float,
        vis_dur: float,
        rw: float,
        bypass_snap: bool = False,
    ) -> Tuple[float, Optional[Tuple[float, str]]]:
        """Applies subtle magnetic snapping (playhead, original timestamp, cut edges, quiet RMS valleys)."""
        min_t = float(handle["min_t"])
        max_t = float(handle["max_t"])
        clamped_raw = max(min_t, min(max_t, float(raw_t)))
        if bypass_snap or not self._snap_enabled or rw <= 10 or vis_dur <= 0:
            return clamped_raw, None

        snap_tol_s = (float(config.S(7.5)) / max(1.0, rw)) * vis_dur
        candidates: List[Tuple[float, float, str]] = []  # (dist, time_s, kind)

        # 1. Playhead snap
        if min_t <= self._playhead_time <= max_t:
            d = abs(clamped_raw - self._playhead_time)
            if d <= snap_tol_s:
                candidates.append((d * 0.85, self._playhead_time, "playhead"))

        # 2. Original BadWords ASR timestamp snap
        for tw, edge in handle.get("targets", []):
            orig_k = "orig_anchor_start" if (edge == "start" and "orig_anchor_start" in tw) else ("orig_start" if edge == "start" else "orig_end")
            if orig_k in tw:
                ot = float(tw[orig_k])
                if min_t <= ot <= max_t:
                    d = abs(clamped_raw - ot)
                    if d <= snap_tol_s:
                        candidates.append((d * 0.80, ot, "orig"))

        # 3. Cut segment edges (skip self when dragging a silence edge) using bisect
        self_sil = handle.get("silence_seg")
        segs_snap = self._timeline_segments
        if segs_snap:
            seg_ends_snap = getattr(self, "_seg_ends", None)
            if seg_ends_snap is None or len(seg_ends_snap) != len(segs_snap):
                seg_ends_snap = [float(s["end_s"]) for s in segs_snap]
                self._seg_ends = seg_ends_snap
            snap_lo = max(min_t, clamped_raw - snap_tol_s)
            snap_hi = min(max_t, clamped_raw + snap_tol_s)
            s_idx0 = bisect.bisect_right(seg_ends_snap, snap_lo - 1e-6)
            for s_idx in range(s_idx0, len(segs_snap)):
                seg = segs_snap[s_idx]
                ss = float(seg.get("start_s", -1.0))
                if ss > snap_hi + 1e-6:
                    break
                if seg is self_sil or not seg.get("is_cut"):
                    continue
                for edge_t in (ss, float(seg.get("end_s", -1.0))):
                    if min_t <= edge_t <= max_t:
                        d = abs(clamped_raw - edge_t)
                        if d <= snap_tol_s:
                            candidates.append((d, edge_t, "cut"))

        # 4. Quiet RMS valley snap (snaps cleanly to silent pause dips near cursor)
        peaks = self._peaks
        if peaks is not None and getattr(peaks, "peaks_rms", None) is not None:
            rms = peaks.peaks_rms
            pps = float(getattr(peaks, "points_per_second", 0) or 0)
            if pps > 0 and len(rms) > 4:
                win_s = min(0.055, snap_tol_s * 1.15)
                lo_t = max(min_t, clamped_raw - win_s)
                hi_t = min(max_t, clamped_raw + win_s)
                i0 = max(0, int(lo_t * pps))
                i1 = min(len(rms) - 1, int(hi_t * pps))
                if i1 > i0 + 1:
                    seg_rms = rms[i0 : i1 + 1]
                    min_rel = int(np.argmin(seg_rms))
                    min_val = float(seg_rms[min_rel])
                    med_val = float(np.median(seg_rms))
                    if med_val > 0.015 and min_val < med_val * 0.45:
                        vt = (i0 + min_rel) / pps
                        if min_t <= vt <= max_t:
                            d = abs(clamped_raw - vt)
                            if d <= snap_tol_s:
                                candidates.append((d * 1.15, vt, "valley"))

        if not candidates:
            return clamped_raw, None
        candidates.sort(key=lambda item: item[0])
        _, best_t, best_kind = candidates[0]
        return best_t, (best_t, best_kind)

    # -------------------------------------------------------------------------
    # Interactive Silence Overrides (2A: Auto-protected from sliders + Optional Lock)
    # -------------------------------------------------------------------------

    _MIN_SILENCE_DUR_S = 0.03

    def _get_silence_overrides(self) -> List[Dict[str, Any]]:
        if not self._words_data or not isinstance(self._words_data[0], dict):
            return []
        ov = self._words_data[0].get("meta_silence_overrides")
        return ov if isinstance(ov, list) else []

    def _set_silence_overrides(self, new_list: List[Dict[str, Any]]) -> None:
        if not self._words_data or not isinstance(self._words_data[0], dict):
            return
        if new_list:
            self._words_data[0]["meta_silence_overrides"] = new_list
        else:
            self._words_data[0].pop("meta_silence_overrides", None)

    def _push_silence_undo(self, pre_overrides: List[Dict[str, Any]]) -> None:
        if self.main_window and hasattr(self.main_window, "undo_manager") and self.main_window.undo_manager:
            self.main_window.undo_manager.push({
                "type": "silence_overrides",
                "overrides": copy.deepcopy(pre_overrides),
                "changes": True,
            })

    def _commit_silence_override_change(self, pre_overrides: List[Dict[str, Any]]) -> None:
        self._push_silence_undo(pre_overrides)
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self._schedule_autosave()
        self.update()

    def _ensure_silence_override_for_segment(self, seg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not self._words_data or not isinstance(self._words_data[0], dict):
            return None
        overrides = list(self._get_silence_overrides())
        ov_id = seg.get("silence_override_id")
        if ov_id:
            for item in overrides:
                if isinstance(item, dict) and item.get("id") == ov_id:
                    return item
        s_val = round(max(0.0, float(seg.get("start_s", 0.0))), 4)
        e_val = round(max(s_val + self._MIN_SILENCE_DUR_S, float(seg.get("end_s", s_val + 0.1))), 4)
        new_ov = {
            "id": f"sil_{int(time.time() * 1000)}_{len(overrides)}",
            "mode": "edited",
            "s": s_val,
            "e": e_val,
            "orig_s": s_val,
            "orig_e": e_val,
            "locked": False,
        }
        overrides.append(new_ov)
        self._set_silence_overrides(overrides)
        seg["silence_override_id"] = new_ov["id"]
        seg["silence_override_mode"] = new_ov["mode"]
        return new_ov

    def suppress_silence_segment(self, seg: Dict[str, Any]) -> bool:
        """Disables a single auto/edited silence block (turning it back into kept audio), or removes a manual block."""
        if not seg or not self._words_data:
            return False
        pre = copy.deepcopy(self._get_silence_overrides())
        ov_id = seg.get("silence_override_id")
        overrides = list(self._get_silence_overrides())
        if ov_id:
            for i, item in enumerate(overrides):
                if isinstance(item, dict) and item.get("id") == ov_id:
                    if item.get("mode") == "manual":
                        overrides.pop(i)
                    else:
                        item["mode"] = "suppressed"
                        item["locked"] = False
                    self._set_silence_overrides(overrides)
                    self._commit_silence_override_change(pre)
                    return True
        s_val = round(max(0.0, float(seg.get("start_s", 0.0))), 4)
        e_val = round(max(s_val + 0.02, float(seg.get("end_s", s_val + 0.1))), 4)
        overrides.append({
            "id": f"sil_{int(time.time() * 1000)}_{len(overrides)}",
            "mode": "suppressed",
            "s": s_val,
            "e": e_val,
            "orig_s": s_val,
            "orig_e": e_val,
            "locked": False,
        })
        self._set_silence_overrides(overrides)
        self._commit_silence_override_change(pre)
        return True

    def restore_suppressed_silence(self, override_id: str) -> bool:
        """Restores a previously suppressed auto silence block so global silence sliders apply to it again."""
        if not override_id or not self._words_data:
            return False
        pre = copy.deepcopy(self._get_silence_overrides())
        overrides = [ov for ov in self._get_silence_overrides() if not (isinstance(ov, dict) and ov.get("id") == override_id)]
        if len(overrides) == len(pre):
            return False
        self._set_silence_overrides(overrides)
        self._commit_silence_override_change(pre)
        return True

    def reset_silence_override(self, override_id: str) -> bool:
        """Resets an edited silence block back to automatic detection, or deletes a hand-added manual silence block."""
        return self.restore_suppressed_silence(override_id)

    def toggle_lock_silence_segment(self, seg: Dict[str, Any]) -> bool:
        """Explicitly locks or unlocks a silence block against accidental mouse drags (2A optional padlock)."""
        if not seg or not self._words_data:
            return False
        pre = copy.deepcopy(self._get_silence_overrides())
        ov = self._ensure_silence_override_for_segment(seg)
        if ov is None:
            return False
        ov["locked"] = not bool(ov.get("locked", False))
        self._commit_silence_override_change(pre)
        return True

    def add_manual_silence_at(self, center_t: float, default_dur: float = 0.30) -> Optional[Dict[str, Any]]:
        """Adds a new manually resizable silence block centered around center_t (clamped against adjacent silence blocks)."""
        if not self._words_data or not isinstance(self._words_data[0], dict) or self._duration <= 0:
            return None
        center_t = max(0.0, min(float(self._duration), float(center_t)))

        # Find nearest existing active silence bounds so we never overlap another silence block
        left_limit = 0.0
        right_limit = float(self._duration)
        for seg in self._timeline_segments:
            if seg.get("type") not in ("silence_cut", "silence_mark"):
                continue
            ss, se = float(seg["start_s"]), float(seg["end_s"])
            if ss <= center_t <= se:
                return None  # Already inside a silence block
            if se <= center_t:
                left_limit = max(left_limit, se + 0.02)
            elif ss >= center_t:
                right_limit = min(right_limit, ss - 0.02)

        avail = right_limit - left_limit
        if avail < 0.06:
            return None

        half = min(float(default_dur) * 0.5, avail * 0.45)
        s_val = max(left_limit, center_t - half)
        e_val = min(right_limit, s_val + 2.0 * half)
        if e_val - s_val < 0.05:
            s_val = max(left_limit, right_limit - min(float(default_dur), avail))
            e_val = right_limit

        pre = copy.deepcopy(self._get_silence_overrides())
        overrides = list(self._get_silence_overrides())
        new_ov = {
            "id": f"sil_man_{int(time.time() * 1000)}_{len(overrides)}",
            "mode": "manual",
            "s": round(s_val, 4),
            "e": round(e_val, 4),
            "orig_s": round(s_val, 4),
            "orig_e": round(e_val, 4),
            "locked": False,
        }
        overrides.append(new_ov)
        self._set_silence_overrides(overrides)
        self._commit_silence_override_change(pre)
        return new_ov

    def _collect_silence_handles(self, vis_dur: float, t_start: float, t_end: float, rx: float, rw: float) -> List[Dict[str, Any]]:
        """
        1A/2A Interactive Silence Cut & Mark Edges:
        Always active (even when Word cuts is OFF) so the user can trim any silence block's
        left or right edge directly on the waveform in both Cut and Mark modes.
        """
        if not self._words_data or self._duration <= 0 or vis_dur > 120.0:
            return []

        sil_segs = getattr(self, "_cached_sil_segs", None)
        sil_ends = getattr(self, "_cached_sil_ends", None)
        if not sil_segs or sil_ends is None or len(sil_ends) != len(sil_segs):
            sil_segs = [
                seg for seg in self._timeline_segments
                if seg.get("type") in ("silence_cut", "silence_mark")
                and float(seg.get("end_s", 0.0)) > float(seg.get("start_s", 0.0))
            ]
            sil_ends = [float(s["end_s"]) for s in sil_segs]
            self._cached_sil_segs = sil_segs
            self._cached_sil_ends = sil_ends
        if not sil_segs:
            return []

        handles: List[Dict[str, Any]] = []
        n_sil = len(sil_segs)
        pad_s = vis_dur * 0.1
        win_lo = t_start - pad_s
        win_hi = t_end + pad_s
        start_idx = bisect.bisect_right(sil_ends, win_lo)
        for idx in range(start_idx, n_sil):
            seg = sil_segs[idx]
            ss = float(seg["start_s"])
            if ss > win_hi:
                break
            se = float(seg["end_s"])
            if se < win_lo:
                continue

            x_s = rx + ((ss - t_start) / vis_dur) * rw
            x_e = rx + ((se - t_start) / vis_dur) * rw
            ov_id = seg.get("silence_override_id")
            ov_mode = seg.get("silence_override_mode")
            is_locked = bool(seg.get("silence_locked", False))
            is_edited = bool(ov_mode in ("edited", "manual"))
            if (x_e - x_s) < float(config.S(4)) and not is_edited and not is_locked:
                continue

            prev_end = float(sil_segs[idx - 1]["end_s"]) + 0.02 if idx > 0 else 0.0
            next_start = float(sil_segs[idx + 1]["start_s"]) - 0.02 if idx + 1 < n_sil else float(self._duration)
            prev_end = max(0.0, min(prev_end, ss))
            next_start = min(float(self._duration), max(next_start, se))

            key_id = str(ov_id or f"auto_{idx}_{round(ss, 3)}")
            handles.append({
                "id": f"sil:{key_id}:start",
                "idx": -1000 - idx,
                "kind": "silence_start",
                "is_silence": True,
                "time": ss,
                "other_time": se,
                "x": x_s,
                "seg_x0": x_s,
                "seg_x1": x_e,
                "min_t": prev_end,
                "max_t": max(prev_end, se - self._MIN_SILENCE_DUR_S),
                "targets": [],
                "silence_seg": seg,
                "override_id": ov_id,
                "override_mode": ov_mode,
                "is_locked": is_locked,
                "is_edited": is_edited,
                "is_grace": False,
                "label": "",
            })
            handles.append({
                "id": f"sil:{key_id}:end",
                "idx": -1000 - idx,
                "kind": "silence_end",
                "is_silence": True,
                "time": se,
                "other_time": ss,
                "x": x_e,
                "seg_x0": x_s,
                "seg_x1": x_e,
                "min_t": min(next_start, ss + self._MIN_SILENCE_DUR_S),
                "max_t": next_start,
                "targets": [],
                "silence_seg": seg,
                "override_id": ov_id,
                "override_mode": ov_mode,
                "is_locked": is_locked,
                "is_edited": is_edited,
                "is_grace": False,
                "label": "",
            })

        return handles

    def get_silence_boundary_handles(self) -> List[Dict[str, Any]]:
        """Returns active interactive silence boundary handles for the visible timeline viewport."""
        clip_rect = self._get_clip_rect()
        rw = max(1.0, clip_rect.width())
        vis_dur = self.visible_duration()
        t_start = self._view_start_time
        t_end = t_start + vis_dur
        return self._collect_silence_handles(vis_dur, t_start, t_end, clip_rect.x(), rw)

    def _get_indexed_word_handles_cache(self) -> Tuple[List[Dict[str, Any]], List[float], float]:
        """Returns cached (view_words, sorted_disp_starts, default_off), merging consecutive (...) in view layer only."""
        words = self._words_data or []
        if (
            self._cached_words_ref is words
            and self._cached_words_len == len(words)
            and self._cached_words_gen == self._words_cache_gen
        ):
            return self._cached_real_words, self._cached_word_starts, self._cached_default_off

        raw_real = [
            w for w in words
            if isinstance(w, dict)
            and w.get("type") != "silence"
            and (str(w.get("text", "")).strip() or float(w.get("end", 0.0)) > float(w.get("start", 0.0)))
        ]
        if not raw_real:
            self._cached_words_ref = words
            self._cached_words_len = len(words)
            self._cached_words_gen = self._words_cache_gen
            self._cached_real_words = []
            self._cached_word_groups = []
            self._cached_word_starts = []
            self._cached_default_off = 0.0
            return [], [], 0.0

        # HF-11: Collapse consecutive is_inaudible entries exclusively in the view layer (never mutate words_data!)
        groups: List[List[Dict[str, Any]]] = []
        for w in raw_real:
            if self._is_inaudible_word(w) and groups and self._is_inaudible_word(groups[-1][0]):
                groups[-1].append(w)
            else:
                groups.append([w])
        real_words = [g[0] for g in groups]

        head_asr_ver = words[0].get("meta_asr_version") if (words and isinstance(words[0], dict)) else None
        has_v2 = bool(
            head_asr_ver == 2
            or (head_asr_ver is None and raw_real[0].get("meta_asr_version") == 2)
        )
        default_off = 0.0 if has_v2 else self._cached_default_offset
        disp_starts: List[float] = []
        for w in real_words:
            raw_s = float(w.get("start", 0.0))
            start_edited = self._is_word_edge_edited(w, "start")
            disp_s = raw_s if start_edited else float(w.get("anchor_start", raw_s + default_off))
            disp_starts.append(disp_s)

        self._cached_words_ref = words
        self._cached_words_len = len(words)
        self._cached_words_gen = self._words_cache_gen
        self._cached_real_words = real_words
        self._cached_word_groups = groups
        self._cached_word_starts = disp_starts
        self._cached_default_off = default_off
        return real_words, disp_starts, default_off

    def _collect_word_handles(self, vis_dur: float, t_start: float, t_end: float, rx: float, rw: float) -> List[Dict[str, Any]]:
        """
        1A WYSIWYG Cut & Word Boundaries:
        - Uses binary search on cached word timestamps to inspect ONLY words overlapping [t_start, t_end].
        - Merges consecutive is_inaudible entries into a single (...) view block without mutating words_data.
        - When Word cuts is ON (vis_dur <= 28s): shows visible word start boundaries + word pills.
        - When Word cuts is OFF (vis_dur <= 120s): exposes ONLY outer color-cut transition
          edges within the visible window so real cut boundaries are always trimmable at 60-144 FPS.
        """
        cut_edges_only = not self._show_word_bounds
        if not self._words_data or self._duration <= 0:
            return []
        if cut_edges_only and vis_dur > 120.0:
            return []
        if not cut_edges_only and vis_dur > 28.0:
            return []

        real_words, disp_starts, default_off = self._get_indexed_word_handles_cache()
        groups = getattr(self, "_cached_word_groups", None)
        if not groups or len(groups) != len(real_words):
            groups = [[w] for w in real_words]
        n_words = len(real_words)
        if n_words == 0:
            return []

        active_drag_id = self._active_drag["handle"]["id"] if self._active_drag else None
        active_drag_idx = self._active_drag["handle"].get("idx") if self._active_drag else None

        # When Word cuts is OFF, collect ONLY cut edges overlapping the visible window [t_start, t_end]
        visible_word_cut_edges: List[float] = []
        if cut_edges_only:
            seg_lo = t_start - 0.5
            seg_hi = t_end + 0.5
            segs_ce = self._timeline_segments
            seg_ends_ce = getattr(self, "_seg_ends", None)
            if segs_ce:
                if seg_ends_ce is None or len(seg_ends_ce) != len(segs_ce):
                    seg_ends_ce = [float(s["end_s"]) for s in segs_ce]
                    self._seg_ends = seg_ends_ce
                ce_idx0 = bisect.bisect_right(seg_ends_ce, seg_lo)
            else:
                ce_idx0 = 0
            for ce_idx in range(ce_idx0, len(segs_ce)):
                seg = segs_ce[ce_idx]
                ss = float(seg.get("start_s", -1.0))
                if ss > seg_hi:
                    break
                se = float(seg.get("end_s", -1.0))
                if se < seg_lo:
                    continue
                st = str(seg.get("type") or "normal").lower()
                if st in ("normal", "silence_cut", "silence_mark"):
                    continue
                visible_word_cut_edges.append(ss)
                visible_word_cut_edges.append(se)
            if not visible_word_cut_edges and not active_drag_id:
                return []
            visible_word_cut_edges.sort()

        # Binary search visible word range [lo, hi) with a small buffer for spanning words
        lo = max(0, bisect.bisect_left(disp_starts, t_start - 0.5) - 1)
        hi = min(n_words, bisect.bisect_right(disp_starts, t_end + 0.5) + 1)

        candidate_indices = list(range(lo, hi))
        if (
            active_drag_idx is not None
            and isinstance(active_drag_idx, int)
            and 0 <= active_drag_idx < n_words
            and not (lo <= active_drag_idx < hi)
        ):
            candidate_indices.append(active_drag_idx)

        handles: List[Dict[str, Any]] = []
        win_pad = 0.05

        for idx in candidate_indices:
            group = groups[idx]
            w = group[0]
            last_in_group = group[-1]
            prev_group = groups[idx - 1] if idx > 0 else None
            prev_w = prev_group[-1] if prev_group else None
            next_group = groups[idx + 1] if idx + 1 < n_words else None
            next_w = next_group[0] if next_group else None

            raw_s = float(w.get("start", 0.0))
            raw_e = float(last_in_group.get("end", raw_s + 0.05))
            start_edited = self._is_word_edge_edited(w, "start")
            disp_s = raw_s if start_edited else float(w.get("anchor_start", raw_s + default_off))

            if next_w is not None:
                nxt_exact = self._is_word_edge_edited(next_w, "start")
                next_start_s = float(next_w.get("start", raw_e)) if nxt_exact else float(
                    next_w.get("anchor_start", float(next_w.get("start", raw_e)) + default_off)
                )
            else:
                next_start_s = self._duration if self._duration > 0 else max(raw_e, disp_s + 0.1)

            handle_id = f"{idx}:start"
            end_handle_id = f"{idx}:end"
            if max(disp_s, next_start_s) < t_start - win_pad or disp_s > t_end + win_pad:
                if active_drag_id not in (handle_id, end_handle_id):
                    continue

            if cut_edges_only:
                is_cut_edge = (active_drag_id == handle_id)
                if not is_cut_edge and visible_word_cut_edges:
                    pos = bisect.bisect_left(visible_word_cut_edges, disp_s)
                    if (pos < len(visible_word_cut_edges) and abs(visible_word_cut_edges[pos] - disp_s) <= 0.025) or (
                        pos > 0 and abs(visible_word_cut_edges[pos - 1] - disp_s) <= 0.025
                    ):
                        is_cut_edge = True
                if not is_cut_edge:
                    continue
            else:
                w_status = str(w.get("status") or "normal").lower()
                prev_status = str(prev_w.get("status") or "normal").lower() if prev_w is not None else "normal"
                is_cut_edge = bool(prev_w is not None and w_status != prev_status)

            if prev_group is not None:
                prev_first = prev_group[0]
                prev_exact = self._is_word_edge_edited(prev_first, "start")
                prev_start_s = float(prev_first.get("start", 0.0)) if prev_exact else float(
                    prev_first.get("anchor_start", float(prev_first.get("start", 0.0)) + default_off)
                )
                k_prev = len(prev_group)
                if k_prev == 1:
                    min_t = prev_start_s + self._MIN_WORD_DUR_S
                else:
                    span_prev = max(0.0, disp_s - prev_start_s)
                    part_floor_prev = (
                        self._MIN_WORD_DUR_S
                        if (span_prev >= k_prev * self._MIN_WORD_DUR_S + 0.005)
                        else max(0.002, span_prev / (k_prev + 1.0))
                    )
                    min_t = prev_start_s + k_prev * part_floor_prev
                    for pw in prev_group:
                        if pw.get("manual_locked_end"):
                            min_t = max(min_t, float(pw.get("end", min_t)))
                        if pw is not prev_first and pw.get("manual_locked_start"):
                            min_t = max(min_t, float(pw.get("start", min_t)) + part_floor_prev)
            else:
                min_t = 0.0

            k_cur = len(group)
            if k_cur == 1:
                max_t = next_start_s - self._MIN_WORD_DUR_S
            else:
                span_cur = max(0.0, next_start_s - min_t)
                part_floor_cur = (
                    self._MIN_WORD_DUR_S
                    if (span_cur >= k_cur * self._MIN_WORD_DUR_S + 0.005)
                    else max(0.002, span_cur / (k_cur + 1.0))
                )
                max_t = next_start_s - k_cur * part_floor_cur
                for gw in group:
                    if gw is not w and gw.get("manual_locked_start"):
                        max_t = min(max_t, float(gw.get("start", max_t)) - part_floor_cur)
                    if gw.get("manual_locked_end"):
                        max_t = min(max_t, float(gw.get("end", max_t)) - part_floor_cur)

            if max_t < min_t:
                mid = 0.5 * (min_t + max_t)
                min_t = max_t = max(0.0, mid)

            is_coupled = (
                prev_w is not None
                and abs(raw_s - float(prev_w.get("end", 0.0))) <= self._COUPLED_GAP_S
            )
            targets: List[Tuple[Dict[str, Any], str]] = (
                [(prev_w, "end"), (w, "start")] if (is_coupled and prev_w is not None) else [(w, "start")]
            )
            is_locked = bool(w.get("manual_locked_start") or (is_coupled and prev_w is not None and prev_w.get("manual_locked_end")))
            is_edited = bool(
                start_edited
                or (is_coupled and prev_w is not None and self._is_word_edge_edited(prev_w, "end"))
                or (k_cur > 1 and any(self._is_word_edge_edited(gw, "start") or self._is_word_edge_edited(gw, "end") for gw in group[:-1] if gw is not w))
            )
            kind = "seam" if is_coupled else "start"

            x_s = rx + ((disp_s - t_start) / vis_dur) * rw
            x_span_end = rx + ((max(disp_s, next_start_s) - t_start) / vis_dur) * rw
            is_inaud_block = self._is_inaudible_word(w)
            lbl = "" if cut_edges_only else ("(...)" if is_inaud_block else (str(w.get("text", "")).strip() or "(...)"))
            inaud_grp_ref = group if k_cur > 1 else None
            prev_inaud_ref = prev_group if (prev_group and len(prev_group) > 1) else None
            handles.append({
                "id": handle_id,
                "idx": idx,
                "kind": kind,
                "is_silence": False,
                "is_cut_edge": is_cut_edge,
                "cut_edges_only": cut_edges_only,
                "time": disp_s,
                "word_start": disp_s,
                "word_end": max(disp_s, next_start_s),
                "x": x_s,
                "word_x0": x_s,
                "word_x1": x_span_end,
                "min_t": min_t,
                "max_t": max_t,
                "targets": targets,
                "prev_word": prev_w,
                "primary_word": w,
                "inaudible_group": inaud_grp_ref,
                "prev_inaudible_group": prev_inaud_ref,
                "is_locked": is_locked,
                "is_edited": is_edited,
                "is_grace": False,
                "label": lbl,
                "next_anchor_s": next_start_s if next_w is not None else None,
            })

            # For trailing or uncoupled multi-part (...) blocks, expose explicit right-edge handle
            if (not cut_edges_only) and k_cur > 1 and (
                next_w is None or (next_start_s - raw_e > self._COUPLED_GAP_S)
            ):
                has_sil_at_end = any(
                    seg.get("type") in ("silence_cut", "silence_mark")
                    and abs(float(seg.get("start_s", -999.0)) - raw_e) <= self._COUPLED_GAP_S
                    for seg in self._timeline_segments
                )
                if not has_sil_at_end and (t_start - win_pad <= raw_e <= t_end + win_pad or active_drag_id == end_handle_id):
                    part_floor_end = (
                        self._MIN_WORD_DUR_S
                        if (max(0.0, raw_e - disp_s) >= k_cur * self._MIN_WORD_DUR_S + 0.005)
                        else max(0.002, max(0.0, raw_e - disp_s) / (k_cur + 1.0))
                    )
                    end_min_t = disp_s + k_cur * part_floor_end
                    for gw in group:
                        if gw is not last_in_group and gw.get("manual_locked_end"):
                            end_min_t = max(end_min_t, float(gw.get("end", end_min_t)) + part_floor_end)
                        if gw.get("manual_locked_start"):
                            end_min_t = max(end_min_t, float(gw.get("start", end_min_t)) + part_floor_end)
                    end_max_t = next_start_s
                    if end_max_t < end_min_t:
                        end_min_t = end_max_t = max(0.0, 0.5 * (end_min_t + end_max_t))
                    x_e = rx + ((raw_e - t_start) / vis_dur) * rw
                    handles.append({
                        "id": end_handle_id,
                        "idx": idx,
                        "kind": "end",
                        "is_silence": False,
                        "is_cut_edge": False,
                        "cut_edges_only": False,
                        "time": raw_e,
                        "word_start": disp_s,
                        "word_end": raw_e,
                        "x": x_e,
                        "word_x0": x_s,
                        "word_x1": x_e,
                        "min_t": end_min_t,
                        "max_t": end_max_t,
                        "targets": [(last_in_group, "end")],
                        "prev_word": prev_w,
                        "primary_word": last_in_group,
                        "inaudible_group": group,
                        "prev_inaudible_group": group,
                        "is_locked": bool(last_in_group.get("manual_locked_end")),
                        "is_edited": bool(self._is_word_edge_edited(last_in_group, "end")),
                        "is_grace": False,
                        "label": "",
                        "owner_label": "(...)",
                        "next_anchor_s": None,
                    })

        return handles

    def _apply_handle_time(
        self,
        handle: Dict[str, Any],
        target_time_s: float,
        arm_grace: bool = False,
        defer_recalc: bool = False,
    ) -> float:
        """
        Applies clamped boundary edit for either a word boundary or a silence cut/mark edge.
        2A: Silence edits automatically become slider-protected overrides (edited/manual),
        remaining freely draggable until explicitly locked via RMB -> Lock.
        """
        clamped = round(max(float(handle["min_t"]), min(float(handle["max_t"]), float(target_time_s))), 4)

        if handle.get("is_silence"):
            ov = handle.get("_active_override")
            if ov is None:
                ov = self._ensure_silence_override_for_segment(handle["silence_seg"])
                handle["_active_override"] = ov
            if ov is not None:
                if handle["kind"] == "silence_start":
                    ov["s"] = clamped
                    handle["silence_seg"]["start_s"] = clamped
                else:
                    ov["e"] = clamped
                    handle["silence_seg"]["end_s"] = clamped
                handle["override_id"] = ov["id"]
                handle["override_mode"] = ov["mode"]
            handle["time"] = clamped
            handle["is_edited"] = True
            if not defer_recalc:
                self._recalculate_cut_ranges()
                self._needs_pixmap_rebuild = True
                if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
                    self.main_window.text_canvas.update()
                self.word_timing_changed.emit()
            self.update()
            return clamped

        for target_w, edge in handle["targets"]:
            self._ensure_original_timestamps(target_w, edge)
            if edge == "start":
                target_w["start"] = clamped
                target_w["anchor_start"] = clamped
                target_w["manual_edited_start"] = True
                # Keep own end cleanly >= new start + min_dur so dragging right never jams
                if float(target_w.get("end", clamped)) < clamped + self._MIN_WORD_DUR_S:
                    self._ensure_original_timestamps(target_w, "end")
                    target_w["end"] = round(min(float(handle["max_t"]) + self._MIN_WORD_DUR_S, clamped + self._MIN_WORD_DUR_S), 4)
                    target_w["manual_edited_end"] = True
            else:
                target_w["end"] = clamped
                target_w["manual_edited_end"] = True
            target_w["manual_time_edited"] = True

        # HF-11: Monotonic forward push through merged (...) group when left edge moves right
        inaud_grp = handle.get("inaudible_group")
        if handle.get("kind") != "end" and isinstance(inaud_grp, list) and len(inaud_grp) > 1:
            k_g = len(inaud_grp)
            last_end_g = float(inaud_grp[-1].get("end", clamped))
            part_floor = min(self._MIN_WORD_DUR_S, max(0.002, (float(handle.get("word_end", last_end_g)) - clamped) / max(1, k_g)))
            cursor = clamped
            for j, gw in enumerate(inaud_grp):
                if j > 0 and float(gw.get("start", 0.0)) < cursor:
                    self._ensure_original_timestamps(gw, "start")
                    gw["start"] = round(cursor, 4)
                    gw["anchor_start"] = round(cursor, 4)
                    gw["manual_edited_start"] = True
                    gw["manual_time_edited"] = True
                cur_s = float(gw.get("start", cursor))
                min_e = cur_s + part_floor
                if float(gw.get("end", 0.0)) < min_e:
                    self._ensure_original_timestamps(gw, "end")
                    gw["end"] = round(min_e, 4)
                    gw["manual_edited_end"] = True
                    gw["manual_time_edited"] = True
                cursor = float(gw.get("end", min_e))

        # HF-11: Monotonic backward compression through preceding (...) group when right edge moves left
        prev_grp = handle.get("prev_inaudible_group")
        if isinstance(prev_grp, list) and len(prev_grp) > 1:
            k_p = len(prev_grp)
            first_s_p = float(prev_grp[0].get("start", 0.0))
            part_floor_p = min(self._MIN_WORD_DUR_S, max(0.002, (clamped - first_s_p) / max(1, k_p)))
            cursor = clamped
            for j in range(k_p - 1, -1, -1):
                pw = prev_grp[j]
                if float(pw.get("end", 0.0)) > cursor:
                    self._ensure_original_timestamps(pw, "end")
                    pw["end"] = round(cursor, 4)
                    pw["manual_edited_end"] = True
                    pw["manual_time_edited"] = True
                cur_e = float(pw.get("end", cursor))
                max_s = cur_e - part_floor_p
                if j > 0 and float(pw.get("start", 0.0)) > max_s:
                    self._ensure_original_timestamps(pw, "start")
                    pw["start"] = round(max_s, 4)
                    pw["anchor_start"] = round(max_s, 4)
                    pw["manual_edited_start"] = True
                    pw["manual_time_edited"] = True
                cursor = float(pw.get("start", max_s))
        else:
            # Ensure previous word's end never exceeds this word's moved start
            prev_w = handle.get("prev_word")
            if prev_w is not None and float(prev_w.get("end", 0.0)) > clamped:
                self._ensure_original_timestamps(prev_w, "end")
                prev_w["end"] = clamped
                prev_w["manual_edited_end"] = True
                prev_w["manual_time_edited"] = True

        handle["time"] = clamped
        handle["is_edited"] = True
        self._word_timings_version += 1
        self._words_cache_gen += 1

        if not defer_recalc:
            self._recalculate_cut_ranges()
            self._needs_pixmap_rebuild = True
            if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
                self.main_window.text_canvas.update()
            self.word_timing_changed.emit()

        self.update()
        return clamped

    def _finalize_drag_timing(self) -> None:
        """Commits heavy cut recalculation + pixmap rebuild once on mouse release after smooth drag."""
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self.word_timing_changed.emit()
        self._schedule_autosave()
        self.update()

    def _toggle_padlock_handle(self, handle: Dict[str, Any]) -> None:
        """Explicitly locks (RMB -> Lock boundary) or unlocks (padlock click / RMB -> Unlock) a word or silence boundary."""
        if handle.get("is_silence"):
            self.toggle_lock_silence_segment(handle["silence_seg"])
            return

        pre_snap = self._capture_timing_undo(handle["targets"], extra_words=self._handle_extra_undo_words(handle))
        is_locked = bool(handle.get("is_locked"))

        if not is_locked:
            for target_w, edge in handle["targets"]:
                self._ensure_original_timestamps(target_w, edge)
                if edge == "start":
                    target_w["manual_locked_start"] = True
                else:
                    target_w["manual_locked_end"] = True
                target_w["manual_time_edited"] = True
        else:
            for target_w, edge in handle["targets"]:
                if edge == "start":
                    target_w["manual_locked_start"] = False
                    s_shifted = "orig_start" in target_w and abs(float(target_w.get("start", 0.0)) - float(target_w["orig_start"])) > 1e-4
                    target_w["manual_edited_start"] = bool(s_shifted)
                else:
                    target_w["manual_locked_end"] = False
                    e_shifted = "orig_end" in target_w and abs(float(target_w.get("end", 0.0)) - float(target_w["orig_end"])) > 1e-4
                    target_w["manual_edited_end"] = bool(e_shifted)
                target_w["manual_time_edited"] = bool(
                    self._is_word_edge_edited(target_w, "start") or self._is_word_edge_edited(target_w, "end")
                )

        self._push_timing_undo(pre_snap)
        self._word_timings_version += 1
        self._words_cache_gen += 1
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self._schedule_autosave()
        self.update()

    def _reset_word_edge_raw(self, target_w: Dict[str, Any], edge: str) -> bool:
        changed = False
        self._pending_lock_edges.pop((id(target_w), edge), None)
        if edge == "start":
            if "orig_start" in target_w:
                # Do NOT clamp raw orig_start against shifted (+133ms) display min_t/max_t on 4.1.x .bws
                restored = round(max(0.0, float(target_w["orig_start"])), 4)
                if abs(float(target_w.get("start", 0.0)) - restored) > 1e-5:
                    changed = True
                target_w["start"] = restored
                orig_anc = float(target_w.get("orig_anchor_start", restored))
                target_w["anchor_start"] = round(max(0.0, orig_anc), 4)
            if target_w.get("manual_edited_start"):
                changed = True
            target_w.pop("manual_edited_start", None)
            if target_w.get("manual_locked_start"):
                target_w["manual_locked_start"] = False
                changed = True
        else:
            if "orig_end" in target_w:
                restored = round(max(0.0, float(target_w["orig_end"])), 4)
                if abs(float(target_w.get("end", 0.0)) - restored) > 1e-5:
                    changed = True
                target_w["end"] = restored
            if target_w.get("manual_edited_end"):
                changed = True
            target_w.pop("manual_edited_end", None)
            if target_w.get("manual_locked_end"):
                target_w["manual_locked_end"] = False
                changed = True
        target_w["manual_time_edited"] = bool(
            self._is_word_edge_edited(target_w, "start") or self._is_word_edge_edited(target_w, "end")
        )
        return changed

    def reset_boundary_to_original(self, handle: Dict[str, Any]) -> bool:
        """Resets a manually moved/locked word boundary (and any merged (...) sub-parts) back to BadWords ASR timestamps."""
        targets = handle.get("targets") or []
        if not targets:
            return False
        pre_snap = self._capture_timing_undo(targets, extra_words=self._handle_extra_undo_words(handle))
        changed = False

        for target_w, edge in targets:
            if self._reset_word_edge_raw(target_w, edge):
                changed = True

        # Reset internal sub-parts of merged (...) groups affected by this boundary
        is_end_h = (handle.get("kind") == "end")
        grp = handle.get("inaudible_group")
        if isinstance(grp, list) and len(grp) > 1:
            for j, gw in enumerate(grp):
                if j > 0 and not gw.get("manual_locked_start"):
                    if self._reset_word_edge_raw(gw, "start"):
                        changed = True
                can_reset_end = is_end_h or (j < len(grp) - 1) or (
                    "orig_end" in gw and float(gw.get("end", 0.0)) > float(gw["orig_end"]) + 1e-4
                )
                if can_reset_end and not gw.get("manual_locked_end"):
                    if self._reset_word_edge_raw(gw, "end"):
                        changed = True

        pgrp = handle.get("prev_inaudible_group")
        if isinstance(pgrp, list) and len(pgrp) > 1 and not is_end_h:
            for j, gw in enumerate(pgrp):
                if j > 0 and not gw.get("manual_locked_start"):
                    if self._reset_word_edge_raw(gw, "start"):
                        changed = True
                if not gw.get("manual_locked_end"):
                    if self._reset_word_edge_raw(gw, "end"):
                        changed = True

        if not self._pending_lock_edges:
            self._auto_lock_timer.stop()

        if not changed:
            return False

        self._push_timing_undo(pre_snap)
        self._word_timings_version += 1
        self._words_cache_gen += 1
        self._recalculate_cut_ranges()
        self._needs_pixmap_rebuild = True
        self.word_timing_changed.emit()
        if self.main_window and hasattr(self.main_window, "text_canvas") and self.main_window.text_canvas:
            self.main_window.text_canvas.update()
        self._schedule_autosave()
        self.update()
        return True

    def reset_boundary_handle(self, handle_id: str) -> bool:
        """Public helper to reset a word or silence boundary handle by ID back to BadWords default."""
        handles = self.get_word_boundary_handles() + self.get_silence_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None:
            return False
        if match.get("is_silence"):
            ov_id = match.get("override_id")
            return self.reset_silence_override(ov_id) if ov_id else False
        return self.reset_boundary_to_original(match)

    def get_word_boundary_handles(self) -> List[Dict[str, Any]]:
        """Returns active interactive word boundary handles for the visible timeline viewport."""
        clip_rect = self._get_clip_rect()
        rw = max(1.0, clip_rect.width())
        vis_dur = self.visible_duration()
        t_start = self._view_start_time
        t_end = t_start + vis_dur
        return self._collect_word_handles(vis_dur, t_start, t_end, clip_rect.x(), rw)

    def drag_boundary_to_time(self, handle_id: str, target_time_s: float) -> bool:
        """Moves an UNLOCKED word or silence boundary handle to target_time_s. Refuses manually locked handles."""
        handles = self.get_word_boundary_handles() + self.get_silence_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None or match.get("is_locked"):
            return False
        if match.get("is_silence"):
            pre_sil = copy.deepcopy(self._get_silence_overrides())
            new_t = self._apply_handle_time(match, target_time_s, arm_grace=False, defer_recalc=False)
            self._push_silence_undo(pre_sil)
            self._schedule_autosave()
            return abs(new_t - float(match["min_t"])) >= -1e-6
        pre_snap = self._capture_timing_undo(match["targets"], extra_words=self._handle_extra_undo_words(match))
        new_t = self._apply_handle_time(match, target_time_s, arm_grace=False, defer_recalc=False)
        if pre_snap:
            self._push_timing_undo(pre_snap)
        self._schedule_autosave()
        return abs(new_t - float(match["min_t"])) >= -1e-6

    def toggle_lock_handle(self, handle_id: str) -> bool:
        """Explicitly locks or unlocks a word or silence boundary (1A/2A optional manual lock via RMB)."""
        handles = self.get_word_boundary_handles() + self.get_silence_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None:
            return False
        self._toggle_padlock_handle(match)
        return True

    def click_padlock(self, handle_id: str) -> bool:
        """Unlocks a manually locked word or silence boundary by clicking its padlock above the waveform."""
        handles = self.get_word_boundary_handles() + self.get_silence_boundary_handles()
        match = next((h for h in handles if h["id"] == handle_id), None)
        if match is None or not match.get("is_locked"):
            return False
        self._toggle_padlock_handle(match)
        return True

