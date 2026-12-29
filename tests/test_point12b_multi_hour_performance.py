#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Regression & performance test suite for Point 12B (Multi-hour editing & cut recalculation)."""

import copy
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from unittest.mock import MagicMock

import numpy as np

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QImage, QMouseEvent, QPaintEvent, QRegion
from PySide6.QtWidgets import QApplication

import config
from engine.audio_engine import AudioEngine
from gui.components.audio_preview import AudioPreviewWidget
from gui.components.canvas.helpers import group_hidden_words_by_seam, natural_word_start
from gui.components.transcription_canvas import TranscriptionCanvas
from gui.components.waveform_timeline import WaveformPeaks, WaveformTimelineWidget
from gui.controllers.editor_stats_controller import EditorStatsController, is_status_auto_cut
from handlers.autosave_manager import AutoSaveManager
from handlers.undo_manager import UndoManager


def _make_engine():
    eng = AudioEngine.__new__(AudioEngine)
    eng.os_doc = MagicMock()
    eng.resolve_handler = MagicMock()
    eng.resolve_handler.fps = 24.0
    eng.ffmpeg_cmd = "ffmpeg"
    return eng


def _oracle_apply_silence_overrides(auto_ranges_f, overrides, eff_fps, audio_end_f, audio_end_s, include_auto_overrides=True):
    """Reference brute-force O(A * O) oracle matching pre-Point-12B semantics."""
    def t2f(t):
        return int(round(t * eff_fps))

    clean_overrides = []
    if isinstance(overrides, list):
        for ov in overrides:
            if not isinstance(ov, dict):
                continue
            mode = str(ov.get("mode", "")).strip().lower()
            if mode not in ("edited", "manual", "suppressed"):
                continue
            if mode != "manual" and not include_auto_overrides:
                continue
            try:
                s_val = max(0.0, float(ov.get("s", 0.0)))
                e_val = min(float(audio_end_s), float(ov.get("e", 0.0)))
                orig_s = max(0.0, float(ov.get("orig_s", s_val)))
                orig_e = min(float(audio_end_s), float(ov.get("orig_e", e_val)))
            except (TypeError, ValueError):
                continue
            if mode in ("edited", "manual") and (e_val - s_val) < 0.02:
                continue
            if mode == "suppressed" and max(orig_e, e_val) <= min(orig_s, s_val):
                continue
            clean_overrides.append({
                "id": str(ov.get("id") or f"sil_{len(clean_overrides)}"),
                "mode": mode,
                "s": s_val,
                "e": e_val,
                "orig_s": orig_s,
                "orig_e": orig_e,
                "locked": bool(ov.get("locked", False)),
            })

    if not clean_overrides:
        return [
            {
                "s": int(s_f),
                "e": int(e_f),
                "start_s": s_f / eff_fps,
                "end_s": e_f / eff_fps,
                "override_id": None,
                "override_mode": None,
                "locked": False,
            }
            for (s_f, e_f) in auto_ranges_f
            if e_f > s_f
        ]

    exclusions = []
    for ov in clean_overrides:
        if ov["mode"] == "manual":
            exclusions.append((ov["s"], ov["e"], "manual"))
        else:
            ex_s = min(ov["orig_s"], ov["s"]) - 0.02
            ex_e = max(ov["orig_e"], ov["e"]) + 0.02
            exclusions.append((max(0.0, ex_s), min(float(audio_end_s), ex_e), ov["mode"]))

    effective = []
    for (as_f, ae_f) in auto_ranges_f:
        if ae_f <= as_f:
            continue
        pieces = [(as_f / eff_fps, ae_f / eff_fps)]
        for ex_s, ex_e, ex_mode in exclusions:
            next_pieces = []
            ex_len = max(1e-6, ex_e - ex_s)
            for ps, pe in pieces:
                if pe <= ex_s or ps >= ex_e:
                    next_pieces.append((ps, pe))
                    continue
                ov_len = min(pe, ex_e) - max(ps, ex_s)
                p_len = max(1e-6, pe - ps)
                left_tail = ex_s - ps
                right_tail = pe - ex_e
                if (
                    ex_mode in ("suppressed", "edited")
                    and (ov_len >= 0.45 * p_len or ov_len >= 0.45 * ex_len)
                    and left_tail < 0.20
                    and right_tail < 0.20
                ):
                    continue
                if left_tail >= 0.05:
                    next_pieces.append((ps, ex_s))
                if right_tail >= 0.05:
                    next_pieces.append((ex_e, pe))
            pieces = next_pieces
        for ps, pe in pieces:
            sf = max(0, t2f(ps))
            ef = min(audio_end_f, t2f(pe))
            if ef - sf >= 2:
                effective.append({
                    "s": sf,
                    "e": ef,
                    "start_s": ps,
                    "end_s": pe,
                    "override_id": None,
                    "override_mode": None,
                    "locked": False,
                })

    for ov in clean_overrides:
        if ov["mode"] not in ("edited", "manual"):
            continue
        sf = max(0, min(audio_end_f, t2f(ov["s"])))
        ef = max(0, min(audio_end_f, t2f(ov["e"])))
        if ef - sf < 2 and audio_end_f >= 2:
            ef = min(audio_end_f, sf + 2)
            if ef - sf < 2:
                sf = max(0, ef - 2)
        if ef > sf:
            effective.append({
                "s": sf,
                "e": ef,
                "start_s": ov["s"],
                "end_s": ov["e"],
                "override_id": ov["id"],
                "override_mode": ov["mode"],
                "locked": ov["locked"],
            })

    effective.sort(key=lambda item: (item["start_s"], item["end_s"]))
    resolved = []
    for item in effective:
        if resolved and item["s"] < resolved[-1]["e"]:
            prev = resolved[-1]
            if item["override_id"] and not prev["override_id"]:
                prev["e"] = item["s"]
                prev["end_s"] = min(prev["end_s"], item["start_s"])
                if prev["e"] - prev["s"] < 2:
                    resolved.pop()
            else:
                item = dict(item)
                item["s"] = prev["e"]
                item["start_s"] = max(item["start_s"], prev["end_s"])
                if item["e"] - item["s"] < 2:
                    continue
        resolved.append(item)
    return resolved


def _oracle_calculate_timeline_structure_with_cuts(eng, words_data, fps, settings):
    """Reference brute-force O(M * S) oracle for mathematical equivalence checks."""
    ops = []
    cuts = []
    if not words_data:
        return ops, cuts

    head_meta = words_data[0] if isinstance(words_data[0], dict) else {}
    is_asr_v2 = (
        head_meta.get("meta_asr_version") == 2
        or head_meta.get("meta_exp_align") in ("wav2vec2_onnx_int8", "mms_fa_onnx_int8", "whisper_fallback_133ms")
    )
    offset_s = 0.0 if is_asr_v2 else settings.get("offset", 0.133)
    pad_s = settings.get("ui_spin_pad", 0.0)
    do_silence_cut = settings.get("silence_cut", False)
    do_silence_mark = settings.get("silence_mark", False)
    do_show_inaudible = settings.get("show_inaudible", True)
    do_mark_inaudible = settings.get("mark_inaudible", False)
    do_show_typos = settings.get("show_typos", True)
    raw_auto_cut = settings.get("auto_cut_colors", [])
    auto_cut_colors = [c.lower() for c in raw_auto_cut] if isinstance(raw_auto_cut, list) else []

    def _get_exact_fps(f_rate):
        if abs(f_rate - 23.976) < 0.01: return 24000.0 / 1001.0
        if abs(f_rate - 29.97) < 0.01: return 30000.0 / 1001.0
        if abs(f_rate - 47.952) < 0.01: return 48000.0 / 1001.0
        if abs(f_rate - 59.94) < 0.01: return 60000.0 / 1001.0
        return float(f_rate)

    eff_fps = _get_exact_fps(fps)
    def t2f(t): return int(round(t * eff_fps))
    offset_f = int(round(offset_s * eff_fps))
    pad_f = int(round(pad_s * eff_fps))

    raw_silence = words_data[0].get("meta_global_silence", None)
    _audio_end_s = float(words_data[-1].get("end", 0.0) or 0.0)
    for _dur_cand in (head_meta.get("meta_audio_duration"), settings.get("audio_duration_s")):
        try:
            if _dur_cand is not None and float(_dur_cand) > 0:
                _audio_end_s = max(_audio_end_s, float(_dur_cand))
        except (TypeError, ValueError):
            pass
    if raw_silence:
        _last_sil_e = float(raw_silence[-1].get("e", 0.0) or 0.0)
        if _last_sil_e < 900000.0 or _audio_end_s <= 0.0:
            _audio_end_s = max(_audio_end_s, _last_sil_e)
        elif _audio_end_s > 0.0:
            raw_silence = [
                {"s": float(s["s"]), "e": min(float(s["e"]), _audio_end_s)}
                for s in raw_silence
                if min(float(s["e"]), _audio_end_s) > float(s["s"])
            ]
    audio_end_f = t2f(_audio_end_s)

    audio_end_cap_s = settings.get("audio_end_cap_s")
    if audio_end_cap_s:
        cap_f = t2f(audio_end_cap_s)
        if cap_f < audio_end_f:
            audio_end_f = cap_f
        if raw_silence:
            raw_silence = [s for s in raw_silence if s["s"] < audio_end_cap_s]
            if raw_silence and raw_silence[-1]["e"] > audio_end_cap_s:
                raw_silence[-1] = dict(raw_silence[-1])
                raw_silence[-1]["e"] = audio_end_cap_s
        words_data = [w for w in words_data if w.get("start", 0.0) < audio_end_cap_s]

    silence_blocks = [w for w in words_data if w.get("type") == "silence"]
    processed_words = []
    for w in words_data:
        if w.get("type") == "silence":
            continue
        is_inaudible = w.get("is_inaudible") or w.get("type") == "inaudible"
        if is_inaudible and not do_show_inaudible:
            continue
        processed_words.append(w)
    if not processed_words:
        return [], []

    chunks = []
    current_chunk = None
    for w in processed_words:
        status = w.get("status", "normal") or "normal"
        if status == "typo" and w.get("is_auto") and not do_show_typos:
            status = "normal"
        if status == "inaudible" and not do_mark_inaudible and ("chocolate" not in auto_cut_colors and "inaudible" not in auto_cut_colors):
            status = "normal"
        if current_chunk is None or current_chunk["status"] != status:
            if current_chunk is not None:
                chunks.append(current_chunk)
            current_chunk = {"status": status, "words": [w]}
        else:
            current_chunk["words"].append(w)
    if current_chunk:
        chunks.append(current_chunk)

    ops_raw = []
    current_time_f = 0
    current_time_s = 0.0
    running_spoken_end_s = 0.0
    for i, chunk in enumerate(chunks):
        chunk_end_w = chunk["words"][-1]["end"]
        block_start_f = current_time_f
        block_start_s = current_time_s
        w0 = chunk["words"][0]
        w0_locked = bool(
            w0.get("manual_locked_start")
            or w0.get("manual_edited_start")
            or (w0.get("manual_time_edited") and "manual_edited_start" not in w0 and "orig_end" not in w0)
        )
        if i < len(chunks) - 1:
            next_w0 = chunks[i + 1]["words"][0]
            next_chunk_start = float(next_w0["start"])
            use_exact = bool(
                next_w0.get("manual_locked_start")
                or next_w0.get("manual_edited_start")
                or (next_w0.get("manual_time_edited") and "manual_edited_start" not in next_w0 and "orig_end" not in next_w0)
            )
            cut_f = t2f(next_chunk_start) if use_exact else (t2f(next_chunk_start) + offset_f)
            if cut_f < block_start_f:
                cut_f = block_start_f + 1
            block_end_f = cut_f
            block_end_s = max(block_start_s, next_chunk_start) if use_exact else (cut_f / eff_fps)
        else:
            raw_block_end = max(audio_end_f, t2f(chunk_end_w)) + pad_f
            block_end_f = min(raw_block_end, audio_end_f)
            block_end_s = max(block_start_s, block_end_f / eff_fps)
        ops_raw.append({
            "s": block_start_f,
            "e": block_end_f,
            "start_s_exact": block_start_s,
            "end_s_exact": block_end_s,
            "type": chunk["status"],
            "is_chunk_head": True,
            "chunk_start_locked": w0_locked,
            "prev_spoken_end_s": running_spoken_end_s,
        })
        current_time_f = block_end_f
        current_time_s = block_end_s
        for _cw in chunk["words"]:
            _cw_end = float(_cw.get("end", 0.0) or 0.0)
            if not is_asr_v2 and offset_s > 0:
                _end_moved = bool(
                    _cw.get("manual_locked_end")
                    or _cw.get("manual_edited_end")
                    or (_cw.get("manual_time_edited") and "manual_edited_end" not in _cw and "orig_end" not in _cw)
                )
                if not _end_moved:
                    _cw_end += offset_s
            if _cw_end > running_spoken_end_s:
                running_spoken_end_s = _cw_end

    cut_ops = []
    raw_overrides = head_meta.get("meta_silence_overrides", None)
    has_manual_silences = bool(
        isinstance(raw_overrides, list) and any(isinstance(o, dict) and o.get("mode") == "manual" for o in raw_overrides)
    )
    _audio_end_s_eff = audio_end_f / eff_fps if eff_fps > 0 else _audio_end_s
    effective_silences = []
    silence_as_mark = bool(do_silence_mark and not do_silence_cut)

    if do_silence_cut or do_silence_mark or has_manual_silences:
        final_ops = []
        s_ranges = []
        if do_silence_cut or do_silence_mark:
            try:
                min_sil_s = max(0.01, float(settings.get("panel_silence_min_dur", settings.get("silence_min_dur", 0.2))))
            except (TypeError, ValueError):
                min_sil_s = 0.2
            if raw_silence is not None:
                for s in raw_silence:
                    if (s["e"] - s["s"]) < min_sil_s:
                        continue
                    s_ranges.append((t2f(s["s"]), t2f(s["e"])))
            else:
                for s in silence_blocks:
                    if (s["end"] - s["start"]) < min_sil_s:
                        continue
                    s_ranges.append((t2f(s["start"]), t2f(s["end"])))
            if s_ranges and audio_end_f > 0:
                is_fast_silence_track = len(processed_words) == 1 and processed_words[0].get("text") == "[FAST_SILENCE_TRACK]"
                last_word_end_f = 0 if is_fast_silence_track else t2f(float(processed_words[-1].get("end", 0.0) or 0.0))
                try:
                    _keep_s_cfg = max(0.0, float(settings.get("silence_keep", 0.1)))
                except (TypeError, ValueError):
                    _keep_s_cfg = 0.1
                _tail_snap_f = max(2, t2f(max(0.15, float(pad_s) + _keep_s_cfg)))
                last_s, last_e = s_ranges[-1]
                if last_e < audio_end_f and (audio_end_f - last_e) <= _tail_snap_f:
                    if is_fast_silence_track or last_s >= max(0, last_word_end_f - 1):
                        s_ranges[-1] = (last_s, audio_end_f)
            s_ranges = eng.tune_silence_ranges(s_ranges, settings, fps, audio_end_f)

        effective_silences = _oracle_apply_silence_overrides(
            s_ranges, raw_overrides, eff_fps, audio_end_f, _audio_end_s_eff,
            include_auto_overrides=(do_silence_cut or do_silence_mark),
        )
        ops_raw.sort(key=lambda x: x["s"])
        for op in ops_raw:
            op_is_marked_bad = bool((op["type"] == "bad" or op["type"] == "inaudible") and silence_as_mark)
            sub_segments = [op]
            for sil in effective_silences:
                if op_is_marked_bad and not sil.get("override_id"):
                    continue
                s_s, s_e = sil["s"], sil["e"]
                s_start_exact, s_end_exact = sil["start_s"], sil["end_s"]
                new_sub = []
                for sub in sub_segments:
                    if s_e <= sub["s"] or s_s >= sub["e"]:
                        new_sub.append(sub)
                    elif s_s <= sub["s"] and s_e >= sub["e"]:
                        if silence_as_mark:
                            new_sub.append({
                                "s": sub["s"], "e": sub["e"],
                                "start_s_exact": sub.get("start_s_exact", sub["s"] / eff_fps),
                                "end_s_exact": sub.get("end_s_exact", sub["e"] / eff_fps),
                                "type": "silence_mark",
                                "silence_override_id": sil["override_id"],
                                "silence_override_mode": sil["override_mode"],
                                "silence_locked": sil["locked"],
                            })
                    else:
                        if s_s > sub["s"]:
                            left_seg = {
                                "s": sub["s"], "e": s_s,
                                "start_s_exact": sub.get("start_s_exact", sub["s"] / eff_fps),
                                "end_s_exact": s_start_exact,
                                "type": sub["type"],
                            }
                            if sub.get("is_chunk_head"):
                                left_seg["is_chunk_head"] = True
                                left_seg["chunk_start_locked"] = sub.get("chunk_start_locked", False)
                                left_seg["prev_spoken_end_s"] = sub.get("prev_spoken_end_s", 0.0)
                            new_sub.append(left_seg)
                        if silence_as_mark:
                            overlap_s = max(sub["s"], s_s)
                            overlap_e = min(sub["e"], s_e)
                            new_sub.append({
                                "s": overlap_s, "e": overlap_e,
                                "start_s_exact": max(sub.get("start_s_exact", sub["s"] / eff_fps), s_start_exact),
                                "end_s_exact": min(sub.get("end_s_exact", sub["e"] / eff_fps), s_end_exact),
                                "type": "silence_mark",
                                "silence_override_id": sil["override_id"],
                                "silence_override_mode": sil["override_mode"],
                                "silence_locked": sil["locked"],
                            })
                        if s_e < sub["e"]:
                            new_sub.append({
                                "s": s_e, "e": sub["e"],
                                "start_s_exact": s_end_exact,
                                "end_s_exact": sub.get("end_s_exact", sub["e"] / eff_fps),
                                "type": sub["type"],
                            })
                sub_segments = new_sub
            final_ops.extend(sub_segments)
        ops_raw = final_ops
        if not silence_as_mark:
            for sil in effective_silences:
                if sil["e"] - sil["s"] >= 2:
                    cut_ops.append({
                        "s": sil["s"], "e": sil["e"],
                        "start_s": sil["start_s"], "end_s": sil["end_s"],
                        "cut_type": "silence_cut", "source_type": "silence",
                        "silence_override_id": sil["override_id"],
                        "silence_override_mode": sil["override_mode"],
                        "silence_locked": sil["locked"],
                    })

    ops_raw.sort(key=lambda x: x["s"])
    merged_ops = []
    if ops_raw:
        curr = ops_raw[0]
        for next_op in ops_raw[1:]:
            if (
                next_op["type"] == curr["type"]
                and next_op["s"] <= curr["e"] + 1
                and next_op.get("silence_override_id") == curr.get("silence_override_id")
            ):
                curr["e"] = max(curr["e"], next_op["e"])
                curr["end_s_exact"] = max(curr.get("end_s_exact", curr["e"] / eff_fps), next_op.get("end_s_exact", next_op["e"] / eff_fps))
            else:
                merged_ops.append(curr)
                curr = next_op
        merged_ops.append(curr)

    for w in processed_words:
        start_moved = bool(
            w.get("manual_locked_start")
            or w.get("manual_edited_start")
            or (w.get("manual_time_edited") and "manual_edited_start" not in w and "orig_end" not in w)
        )
        if start_moved:
            w["anchor_start"] = round(max(0.0, float(w.get("start", 0.0))), 4)
        else:
            w_start_f = max(0, t2f(w.get("start", 0.0)) + offset_f)
            w["anchor_start"] = w_start_f / eff_fps

    def _norm(name):
        s = str(name).lower().strip()
        if s in ("violet", "red", "bad"): return {"violet", "red", "bad"}
        if s in ("navy", "blue", "repeat"): return {"navy", "blue", "repeat"}
        if s in ("olive", "green", "typo"): return {"olive", "green", "typo"}
        if s in ("chocolate", "inaudible"): return {"chocolate", "inaudible"}
        if s == "brown": return {"brown"}
        if s in ("tan", "silence_mark", "silence"): return {"tan", "silence_mark", "silence"}
        if s.startswith("custom_"):
            return {s, s.split("_", 1)[1].lower()}
        return {s}

    auto_cut_set = set()
    for c in auto_cut_colors:
        auto_cut_set.update(_norm(c))

    if do_silence_cut and not silence_as_mark and effective_silences:
        for idx, op in enumerate(merged_ops):
            if not op.get("is_chunk_head") or op.get("chunk_start_locked"):
                continue
            op_aliases = _norm(op["type"])
            if not (op_aliases & auto_cut_set) or "silence_mark" in op_aliases:
                continue
            adj_sil = None
            for sil in effective_silences:
                if sil["e"] < op["s"]:
                    adj_sil = sil
                else:
                    break
            if adj_sil is None or adj_sil.get("override_id") or adj_sil.get("locked"):
                continue
            prev_spoken_end = float(op.get("prev_spoken_end_s", 0.0) or 0.0)
            if prev_spoken_end > float(adj_sil["end_s"]) + 1e-4 or t2f(prev_spoken_end) > adj_sil["e"]:
                continue
            if idx > 0:
                prev_op = merged_ops[idx - 1]
                if prev_op["e"] > adj_sil["e"]:
                    if prev_op["s"] != adj_sil["e"]:
                        continue
                    if _norm(prev_op["type"]) & auto_cut_set:
                        continue
                    prev_op["e"] = adj_sil["e"]
                    prev_op["end_s_exact"] = adj_sil["end_s"]
            op["s"] = adj_sil["e"]
            op["start_s_exact"] = adj_sil["end_s"]
        merged_ops = [m for m in merged_ops if m["e"] > m["s"]]

    final_result = []
    for op in merged_ops:
        op_aliases = _norm(op["type"])
        if op_aliases & auto_cut_set:
            primary_name = (
                "red" if ("bad" in op_aliases or "red" in op_aliases or "violet" in op_aliases) else (
                    "blue" if ("repeat" in op_aliases or "blue" in op_aliases or "navy" in op_aliases) else (
                        "green" if ("typo" in op_aliases or "green" in op_aliases or "olive" in op_aliases) else op["type"]
                    )
                )
            )
            cut_ops.append({
                "s": op["s"], "e": op["e"],
                "start_s": op.get("start_s_exact", op["s"] / eff_fps),
                "end_s": op.get("end_s_exact", op["e"] / eff_fps),
                "cut_type": f"{primary_name}_cut",
                "source_type": op["type"],
            })
            continue
        if op["e"] - op["s"] < 2:
            continue
        op["start_s"] = op.get("start_s_exact", op["s"] / eff_fps)
        op["end_s"] = op.get("end_s_exact", op["e"] / eff_fps)
        final_result.append(op)

    cut_ops.sort(key=lambda x: x["s"])
    return final_result, cut_ops


def _build_synthetic_recording(n_words: int):
    """Generates a realistic multi-hour transcript with silences, repeats, fillers, and pauses."""
    vocab = ("hello", "world", "video", "editing", "timeline", "check", "sound", "camera", "action", "really", "actually", "today", "everyone", "recording", "audio")
    words = []
    silences = []
    t = 0.0
    for i in range(n_words):
        if i > 0 and i % 10 == 0:
            sil_s = t
            sil_e = t + 0.65
            silences.append({"s": round(sil_s, 4), "e": round(sil_e, 4)})
            t = sil_e
        dur = 0.30 + (i % 5) * 0.03
        st = "normal"
        if i % 17 == 0:
            st = "repeat"
        elif i % 29 == 0:
            st = "bad"
        elif i % 53 == 0:
            st = "typo"
        w = {
            "id": i,
            "text": vocab[i % len(vocab)],
            "start": round(t, 4),
            "end": round(t + dur, 4),
            "status": st,
            "manual_status": st if st != "normal" else None,
            "is_segment_start": (i % 15 == 0),
        }
        words.append(w)
        t += dur + 0.02
    words[0]["meta_asr_version"] = 2
    words[0]["meta_global_silence"] = silences
    words[0]["meta_audio_duration"] = round(t + 0.5, 4)
    return words, silences, round(t + 0.5, 4)


class _DummyCheckedBtn:
    def __init__(self, status_id="bad"):
        self._sid = status_id

    def property(self, key):
        return self._sid if key == "status_id" else None


class _DummyBtnGroup:
    def __init__(self, status_id="bad"):
        self.btn = _DummyCheckedBtn(status_id)

    def checkedButton(self):
        return self.btn


class _DummyToggle:
    def __init__(self, checked):
        self._c = checked

    def isChecked(self):
        return self._c


class _DummyMainWindow:
    def __init__(self, engine, prefs):
        self.engine = engine
        self.prefs = prefs
        self.marker_btn_group = _DummyBtnGroup("bad")
        self.tgl_silence_cut = _DummyToggle(True)
        self.tgl_silence_mark = _DummyToggle(False)
        self.tgl_show_inaudible = _DummyToggle(True)
        self.tgl_mark_inaudible = _DummyToggle(False)
        self.tgl_show_typos = _DummyToggle(True)
        self.tgl_auto_filler = _DummyToggle(True)
        self.show_hidden_start = False
        self.text_canvas = None
        self.waveform_timeline = None
        self.stats_ctrl = EditorStatsController(self)
        self.undo_manager = None
        self._chapters = []
        self._current_chapter_idx = -1

    def _calculate_visual_layer(self, word_obj):
        return self.stats_ctrl.calculate_visual_layer(word_obj)

    def _get_active_auto_cut_colors(self):
        return ["Violet"]

    def _refresh_cut_preview(self, color_only=False):
        return self.stats_ctrl.refresh_cut_preview(color_only=color_only)

    def _update_text_cut_preview(self, surviving_ops=None, cut_ops=None):
        return self.stats_ctrl.update_text_cut_preview(surviving_ops, cut_ops)

    def is_color_cut(self, status):
        return self.stats_ctrl.is_color_cut(status)

    def txt(self, key, default=""):
        return default or key


class TestPoint12BMultiHourPerformance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.eng = _make_engine()
        cls.prefs = {
            "silence_cut": True,
            "silence_mark": False,
            "panel_silence_min_dur": 0.25,
            "silence_keep": 0.1,
            "auto_cut_colors": ["Violet"],
            "show_inaudible": True,
            "mark_inaudible": False,
            "show_typos": True,
            "view_mode": "segmented",
            "mouse_lmb_mode": "brush",
            "editor_font_size": 12,
            "editor_line_height": 7,
        }
        cls.eng.load_preferences = lambda: dict(cls.prefs)
        cls.eng.save_preferences = lambda p: None

        # Build 5h (45,000 words, 4,499 silences) ONCE and 1h slice (9,000 words)
        cls.words_5h, cls.sil_5h, cls.dur_5h = _build_synthetic_recording(45000)
        cls.words_1h, cls.sil_1h, cls.dur_1h = _build_synthetic_recording(9000)

        # Build canvas & waveform ONCE for fast benchmark tests
        cls.mw_5h = _DummyMainWindow(cls.eng, cls.prefs)
        cls.canvas_5h = TranscriptionCanvas(cls.mw_5h)
        cls.canvas_5h.resize(900, 600)
        cls.mw_5h.text_canvas = cls.canvas_5h
        cls.mw_5h.undo_manager = UndoManager(cls.mw_5h, cls.canvas_5h)

        # Precompute word layout rects quickly once (mirrors _calculate_layout_impl output)
        cls.canvas_5h.words_data = cls.words_5h
        cls.canvas_5h._calculate_layout()

        cls.wt_5h = WaveformTimelineWidget(main_window=cls.mw_5h)
        cls.wt_5h.resize(1200, 140)
        cls.wt_5h._duration = cls.dur_5h
        pps = 10.0
        n_pts = int(cls.dur_5h * pps)
        cls.wt_5h._peaks = WaveformPeaks(
            duration=cls.dur_5h,
            points_per_second=pps,
            peaks_max=np.full(n_pts, 0.45, dtype=np.float32),
            peaks_min=np.full(n_pts, -0.45, dtype=np.float32),
            peaks_rms=np.full(n_pts, 0.25, dtype=np.float32),
        )
        cls.mw_5h.waveform_timeline = cls.wt_5h
        cls.wt_5h.set_words_data(cls.words_5h)

    def test_01_audio_engine_mathematical_equivalence(self):
        cases = []
        # Case A: mixed silence_cut, overrides (edited/manual/suppressed), locks, fractional fps
        w_a, s_a, d_a = _build_synthetic_recording(120)
        w_a[20]["manual_locked_start"] = True
        w_a[20]["manual_time_edited"] = True
        w_a[55]["manual_edited_start"] = True
        w_a[55]["start"] = round(w_a[55]["start"] + 0.04, 4)
        w_a[0]["meta_silence_overrides"] = [
            {"id": "ov_ed", "mode": "edited", "s": s_a[1]["s"] + 0.05, "e": s_a[1]["e"] - 0.05, "orig_s": s_a[1]["s"], "orig_e": s_a[1]["e"], "locked": True},
            {"id": "ov_sup", "mode": "suppressed", "s": s_a[3]["s"], "e": s_a[3]["e"], "orig_s": s_a[3]["s"], "orig_e": s_a[3]["e"]},
            {"id": "ov_man", "mode": "manual", "s": w_a[42]["start"] + 0.02, "e": w_a[42]["start"] + 0.22},
        ]
        # Add EOF tail silence close to audio end
        s_a.append({"s": round(w_a[-1]["end"] + 0.02, 4), "e": round(d_a - 0.06, 4)})
        for fps in (23.976, 29.97, 59.94):
            cases.append((
                f"cut_overrides_{fps}",
                w_a,
                fps,
                {
                    "silence_cut": True, "silence_mark": False, "auto_cut_colors": ["Violet", "Navy"],
                    "panel_silence_min_dur": 0.2, "silence_keep": 0.1, "ui_spin_pad": 0.05,
                },
            ))
            cases.append((
                f"mark_overrides_{fps}",
                w_a,
                fps,
                {
                    "silence_cut": False, "silence_mark": True, "auto_cut_colors": ["Violet", "Olive"],
                    "panel_silence_min_dur": 0.2, "silence_keep": 0.1, "ui_spin_pad": 0.0,
                },
            ))

        # Case B: audio_end_cap_s + legacy offset (+133ms)
        w_b = copy.deepcopy(w_a)
        w_b[0]["meta_asr_version"] = 1
        cases.append((
            "legacy_cap",
            w_b,
            24.0,
            {
                "silence_cut": True, "silence_mark": False, "auto_cut_colors": ["Violet"],
                "offset": 0.133, "audio_end_cap_s": w_b[80]["end"],
            },
        ))

        # Case C: real demo.bws if present
        demo_path = os.path.join(ROOT_DIR, ".dev_workspace", "mockup_assets", "demo.bws")
        if os.path.isfile(demo_path):
            with zipfile.ZipFile(demo_path, "r") as zf:
                if "project.json" in zf.namelist():
                    pdata = json.loads(zf.read("project.json").decode("utf-8"))
                    dw = pdata.get("words_data") or []
                    if dw:
                        cases.append((
                            "demo_bws",
                            dw,
                            23.976,
                            {
                                "silence_cut": True, "silence_mark": False,
                                "auto_cut_colors": pdata.get("auto_cut_colors") or ["Violet"],
                                "panel_silence_min_dur": 0.25, "silence_keep": 0.1,
                            },
                        ))

        for name, words, fps, settings in cases:
            w_fast = copy.deepcopy(words)
            w_ref = copy.deepcopy(words)
            surv_fast, cuts_fast = self.eng.calculate_timeline_structure_with_cuts(w_fast, fps, settings)
            surv_ref, cuts_ref = _oracle_calculate_timeline_structure_with_cuts(self.eng, w_ref, fps, settings)
            self.assertEqual(surv_fast, surv_ref, f"surviving_ops mismatch on {name}")
            self.assertEqual(cuts_fast, cuts_ref, f"cut_ops mismatch on {name}")
            anchors_fast = [w.get("anchor_start") for w in w_fast if w.get("type") != "silence"]
            anchors_ref = [w.get("anchor_start") for w in w_ref if w.get("type") != "silence"]
            self.assertEqual(anchors_fast, anchors_ref, f"anchor_start mismatch on {name}")

    def test_02_apply_silence_overrides_equivalence(self):
        auto_ranges = [(i * 240, i * 240 + 40) for i in range(60)]
        overrides = [
            {"id": "e1", "mode": "edited", "s": 10.1, "e": 11.5, "orig_s": 10.0, "orig_e": 11.66, "locked": True},
            {"id": "s1", "mode": "suppressed", "s": 30.0, "e": 31.66, "orig_s": 30.0, "orig_e": 31.66},
            {"id": "m1", "mode": "manual", "s": 55.0, "e": 55.8},
            {"id": "e2", "mode": "edited", "s": 100.2, "e": 101.2, "orig_s": 100.0, "orig_e": 101.66},
        ]
        fast = self.eng._apply_silence_overrides(auto_ranges, overrides, 24.0, 20000, 20000 / 24.0)
        ref = _oracle_apply_silence_overrides(auto_ranges, overrides, 24.0, 20000, 20000 / 24.0)
        self.assertEqual(fast, ref)

    def test_03_performance_budgets_1h_and_5h(self):
        # 1h baseline timing
        t0 = time.perf_counter()
        self.eng.calculate_timeline_structure_with_cuts(self.words_1h, 24.0, self.prefs)
        calc_1h_ms = (time.perf_counter() - t0) * 1000.0

        # 5h timeline calculation (generous ceiling for 4-worker RPi 5 contention + strict linear-scaling check)
        t0 = time.perf_counter()
        self.eng.calculate_timeline_structure_with_cuts(self.words_5h, 24.0, self.prefs)
        calc_5h_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(calc_5h_ms, 800.0, f"5h calc took {calc_5h_ms:.1f}ms")
        # Quadratic pre-12B scaled 24.6x from 1h to 5h; O(M + S) must stay near ~5x (well under 12x).
        scale_ratio = calc_5h_ms / max(1.0, calc_1h_ms)
        self.assertLess(scale_ratio, 12.0, f"5h/1h scaling ratio {scale_ratio:.1f}x suggests non-linear regression")

        # Canvas paintEvent at top / mid / bottom (real QWidget.render into offscreen QImage)
        img = QImage(900, 600, QImage.Format_ARGB32)
        total_h = self.canvas_5h.minimumHeight()
        # One-time Qt font glyph rasterizer warmup before measuring steady-state paints
        warm_r = QRect(0, 0, 900, 600)
        self.canvas_5h._get_clip_rect = lambda r=warm_r: r
        self.canvas_5h.render(img, QPoint(0, 0), QRegion(warm_r))
        paint_times = []
        for y_off in (0, max(0, total_h // 2), max(0, total_h - 600)):
            dirty = QRect(0, y_off, 900, 600)
            self.canvas_5h._get_clip_rect = lambda r=dirty: r
            t0 = time.perf_counter()
            self.canvas_5h.render(img, QPoint(0, 0), QRegion(dirty))
            p_ms = (time.perf_counter() - t0) * 1000.0
            paint_times.append(p_ms)
        if "_get_clip_rect" in self.canvas_5h.__dict__:
            del self.canvas_5h.__dict__["_get_clip_rect"]
        max_paint_ms = max(paint_times)
        self.assertLess(max_paint_ms, 80.0, f"5h paint took {max_paint_ms:.1f}ms")

        # Hit testing (_word_at_pos & _hit_word_strict)
        mid_w = self.words_5h[22500]
        pt = mid_w["_rect"].center()
        t0 = time.perf_counter()
        hit1 = self.canvas_5h._word_at_pos(pt)
        word_at_pos_ms = (time.perf_counter() - t0) * 1000.0
        self.assertIs(hit1, mid_w)
        self.assertLess(word_at_pos_ms, 5.0, f"_word_at_pos took {word_at_pos_ms:.3f}ms")

        t0 = time.perf_counter()
        hit2 = self.canvas_5h._hit_word_strict(pt)
        hit_strict_ms = (time.perf_counter() - t0) * 1000.0
        self.assertIs(hit2, mid_w)
        self.assertLess(hit_strict_ms, 5.0, f"_hit_word_strict took {hit_strict_ms:.3f}ms")

        # Pre-warm waveform unit pixmap (mirrors normal editing session after opening file)
        self.wt_5h._rebuild_waveform_pixmap()

        # Mark 1 word E2E (incl. waveform recalc + pixmap rebuild + real canvas render)
        target_1 = self.words_5h[12345]
        dirty_row = QRect(0, max(0, target_1["_rect"].top() - 8), 900, target_1["_rect"].height() + 16)
        self.canvas_5h._get_clip_rect = lambda r=dirty_row: r
        t0 = time.perf_counter()
        self.canvas_5h._apply_marker_to_words([target_1])
        self.wt_5h._rebuild_waveform_pixmap()
        self.canvas_5h.render(img, QPoint(0, 0), QRegion(dirty_row))
        mark_1_e2e_ms = (time.perf_counter() - t0) * 1000.0
        del self.canvas_5h.__dict__["_get_clip_rect"]
        self.assertLess(mark_1_e2e_ms, 1200.0, f"mark_1_e2e took {mark_1_e2e_ms:.1f}ms")

        # Mark 25 words
        batch_25 = self.words_5h[15000:15025]
        t0 = time.perf_counter()
        self.canvas_5h._apply_marker_to_words(batch_25)
        mark_25_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(mark_25_ms, 1200.0, f"mark_25 took {mark_25_ms:.1f}ms")

        # Brush 10 words
        self.canvas_5h._last_dragged_id = -1
        self.canvas_5h._brush_auto_cut_set = self.mw_5h.stats_ctrl.get_active_auto_cut_set()
        self.canvas_5h._current_undo_action = {"type": "paint", "changes": {}}
        brush_words = self.words_5h[20000:20010]
        t0 = time.perf_counter()
        for bw in brush_words:
            self.canvas_5h._handle_mouse(bw["_rect"].center())
        brush_10_ms = (time.perf_counter() - t0) * 1000.0
        self.canvas_5h._brush_auto_cut_set = None
        self.canvas_5h._current_undo_action = None
        self.assertLess(brush_10_ms, 80.0, f"brush_10 took {brush_10_ms:.1f}ms")

        # Waveform pixmap rebuild zoomed out (1.0x) and zoomed in (8.0x)
        self.wt_5h.set_zoom(1.0)
        t0 = time.perf_counter()
        self.wt_5h._rebuild_waveform_pixmap()
        wf_out_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(wf_out_ms, 160.0, f"wf_zoom_out took {wf_out_ms:.1f}ms")

        self.wt_5h.set_zoom(8.0, center_time=self.dur_5h * 0.5)
        t0 = time.perf_counter()
        self.wt_5h._rebuild_waveform_pixmap()
        wf_in_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(wf_in_ms, 300.0, f"wf_zoom_in took {wf_in_ms:.1f}ms")
        self.wt_5h.set_zoom(1.0)

        print(
            f"\n[Point 12B Bench] calc_1h={calc_1h_ms:.1f}ms calc_5h={calc_5h_ms:.1f}ms "
            f"paint_max={max_paint_ms:.2f}ms word_at_pos={word_at_pos_ms:.3f}ms "
            f"mark_1_e2e={mark_1_e2e_ms:.1f}ms mark_25={mark_25_ms:.1f}ms "
            f"brush_10={brush_10_ms:.2f}ms wf_out={wf_out_ms:.1f}ms wf_in={wf_in_ms:.1f}ms"
        )

    def test_04_audio_preview_ologc_and_highlight_cache(self):
        ap = AudioPreviewWidget.__new__(AudioPreviewWidget)
        ap.waveform_timeline = self.wt_5h
        ap.main_window = self.mw_5h
        ap._cut_cache_version = None
        ap._cached_cut_intervals = []
        ap._cached_cut_starts = []
        ap._cached_cut_ends = []
        ap._cached_cut_prefix_dur = [0.0]
        ap._cached_kept_prefix_end = []
        ap._cached_final_duration = 0.0
        ap._active_highlighted_word = None
        ap.current_word_idx = -1
        ap._highlight_cache_key = None
        ap._highlight_cache_gen = 0
        ap._cached_eff_starts = []
        ap._cached_word_indices = []
        ap.get_total_duration = lambda: self.dur_5h

        # Also test with a cut starting exactly at 0.0s
        cuts = ap.get_cut_intervals()
        self.assertGreater(len(cuts), 1000)

        def linear_raw_to_final(raw_t):
            raw_dur = self.dur_5h
            t = max(0.0, min(raw_dur, float(raw_t)))
            cut_before = 0.0
            for c_start, c_end in cuts:
                s = max(0.0, float(c_start))
                e = min(t, float(c_end))
                if e > s:
                    cut_before += (e - s)
                if c_start >= t:
                    break
            final_dur = ap.get_final_duration()
            return max(0.0, min(final_dur if final_dur > 0.0 else t, t - cut_before))

        def linear_final_to_raw(final_t):
            raw_dur = self.dur_5h
            target = max(0.0, float(final_t))
            cursor = 0.0
            acc_kept = 0.0
            for c_start, c_end in cuts:
                s = max(cursor, min(raw_dur, float(c_start)))
                e = max(s, min(raw_dur, float(c_end)))
                kept_len = s - cursor
                if kept_len > 0.0:
                    if acc_kept + kept_len >= target - 1e-6:
                        return max(0.0, min(raw_dur, cursor + (target - acc_kept)))
                    acc_kept += kept_len
                cursor = max(cursor, e)
            if cursor < raw_dur and acc_kept + (raw_dur - cursor) >= target - 1e-6:
                return max(0.0, min(raw_dur, cursor + (target - acc_kept)))
            return raw_dur

        for frac in (0.0, 0.05, 0.25, 0.5, 0.77, 0.99, 1.0):
            rt = self.dur_5h * frac
            self.assertAlmostEqual(ap._raw_to_final_time(rt), linear_raw_to_final(rt), places=6)
            ft = ap.get_final_duration() * frac
            self.assertAlmostEqual(ap._final_to_raw_time(ft), linear_final_to_raw(ft), places=6)

        # Highlight index stability across color-only mark
        ap._get_cached_highlight_index(self.words_5h)
        k_before = ap._highlight_cache_key
        t_ver_before = self.wt_5h._word_timings_version
        self.wt_5h.set_words_data(self.words_5h, color_only=True)
        self.assertEqual(self.wt_5h._word_timings_version, t_ver_before)
        ap._get_cached_highlight_index(self.words_5h)
        self.assertEqual(ap._highlight_cache_key, k_before)

        # O(1) _clear_highlights clears active word cleanly without scanning 45k words
        active_w = self.words_5h[500]
        active_w["_audio_active"] = True
        ap._active_highlighted_word = active_w
        ap.current_word_idx = 500
        t0 = time.perf_counter()
        ap._clear_highlights()
        clear_ms = (time.perf_counter() - t0) * 1000.0
        self.assertNotIn("_audio_active", active_w)
        self.assertIsNone(ap._active_highlighted_word)
        self.assertLess(clear_ms, 5.0)

    def test_05_undo_autosave_and_optimize_strip(self):
        um = self.mw_5h.undo_manager
        w_t = self.words_5h[3333]
        orig_st = w_t.get("manual_status")
        action = {
            "type": "paint",
            "changes": {
                w_t["id"]: {
                    "status": w_t.get("status"),
                    "manual_status": orig_st,
                    "algo_status": w_t.get("algo_status"),
                    "is_auto": w_t.get("is_auto"),
                    "selected": w_t.get("selected"),
                    "overlay_suppressed": False,
                }
            },
        }
        w_t["manual_status"] = "bad"
        w_t["status"] = "bad"
        um.push(action)
        t_ver_before = self.wt_5h._word_timings_version
        um.undo()
        self.assertEqual(w_t.get("manual_status"), orig_st)
        self.assertEqual(self.wt_5h._word_timings_version, t_ver_before)
        um.redo()
        self.assertEqual(w_t.get("manual_status"), "bad")

        # Background _optimize_words_floats strips transient UI keys while preserving _is_hallucination
        dirty_words = [
            {
                "id": 0, "text": "hello", "start": 1.234567, "end": 1.567891,
                "_rect": QRect(0, 0, 40, 20), "_ts_rect": QRect(0, 0, 20, 20),
                "_display_text": "hello", "_calc_w": 40, "_is_hallucination": True,
            }
        ]
        cleaned = self.eng._optimize_words_floats(dirty_words)
        self.assertNotIn("_rect", cleaned[0])
        self.assertNotIn("_ts_rect", cleaned[0])
        self.assertNotIn("_display_text", cleaned[0])
        self.assertNotIn("_calc_w", cleaned[0])
        self.assertTrue(cleaned[0].get("_is_hallucination"))
        self.assertEqual(cleaned[0]["start"], 1.2346)

        # AutoSaveManager trailing debounce + max-wait cap
        with tempfile.TemporaryDirectory() as td:
            asm = AutoSaveManager(self.eng, td)
            asm._DEBOUNCE_MS = 200
            asm._MAX_WAIT_MS = 350
            fired = []
            asm._do_save = lambda: fired.append(time.monotonic())
            asm.schedule(lambda: {})
            time.sleep(0.08)
            asm.schedule(lambda: {})
            self.assertEqual(len(fired), 0)
            asm._first_dirty_mono = time.monotonic() - 0.5
            asm.schedule(lambda: {})
            self.assertEqual(len(fired), 1)
            asm.stop(0.1)

    def test_06_spatial_invalidation_partial_repaint_and_hidden_bisect(self):
        # External mutation of _cached_visible_words auto-invalidates spatial index
        words = [
            {"id": i, "text": f"w{i}", "start": i * 0.4, "end": i * 0.4 + 0.35, "status": "bad" if i in (1, 2, 3) else "normal"}
            for i in range(6)
        ]
        mw = _DummyMainWindow(self.eng, self.prefs)
        canvas = TranscriptionCanvas(mw)
        canvas.resize(600, 300)
        canvas.words_data = words
        canvas._calculate_layout()
        # Mutate _cached_visible_words externally (replace list)
        ext = list(words) + [{"id": 99, "text": "extra", "start": 2.5, "end": 2.8, "_rect": QRect(10, 120, 40, 20)}]
        canvas._cached_visible_words = ext
        found = canvas._query_visible_words_y(115, 145)
        self.assertTrue(any(w.get("id") == 99 for w in found))

        # Hidden-word seam grouping bisect matches linear scan on stitch_mode='next' ties
        vis = [
            {"id": 10, "text": "a", "start": 1.0, "end": 1.2},
            {"id": 11, "text": "b", "start": 2.0, "end": 2.2},
            {"id": 12, "text": "c", "start": 2.0, "end": 2.4},
            {"id": 13, "text": "d", "start": 3.0, "end": 3.2},
        ]
        hidden = [
            {"text": "h1", "start": 2.0, "end": 2.1, "stitch_mode": "next", "neighbor_id": 12},
            {"text": "h2", "start": 1.0, "end": 1.1, "stitch_mode": "next"},
            {"text": "h3", "start": 2.5, "end": 2.6},
        ]
        groups = group_hidden_words_by_seam(vis, hidden)
        by_text = {e["text"]: g["seam_index"] for g in groups for e in g["entries"]}
        self.assertEqual(by_text["h2"], 0)
        self.assertEqual(by_text["h1"], 2)
        self.assertEqual(by_text["h3"], 3)

        # Partial dirty-rect query includes neighbor words on same row
        r_mid = words[2]["_rect"]
        band = canvas._query_visible_words_y(r_mid.top() - 4, r_mid.bottom() + 4)
        band_ids = {w["id"] for w in band}
        self.assertTrue({1, 2, 3}.issubset(band_ids))

        # Zero-alloc is_status_auto_cut check
        ac_set = {"violet", "red", "bad"}
        self.assertTrue(is_status_auto_cut("bad", ac_set))
        self.assertTrue(is_status_auto_cut("Violet", ac_set))
        self.assertFalse(is_status_auto_cut("normal", ac_set))
        self.assertFalse(is_status_auto_cut("repeat", ac_set))

        # SBS + RTL spatial culling matches full-scan
        canvas.is_sbs_mode = True
        canvas.sbs_rows = [
            {"script_text": "hello world", "transcript_tokens": [{"original_word": words[0], "start": 0.0}]},
            {"script_text": "second row", "transcript_tokens": [{"original_word": words[1], "start": 0.4}]},
        ]
        canvas._calculate_layout()
        rect_q = QRect(0, 0, 600, 300)
        linear_hits = {id(w) for w in canvas._cached_visible_words if "_rect" in w and rect_q.intersects(w["_rect"])}
        bucket_hits = {
            id(w) for w in canvas._query_visible_words_y(rect_q.top() - 4, rect_q.bottom() + 4)
            if w["_rect"].bottom() >= rect_q.top() - 4 and w["_rect"].top() <= rect_q.bottom() + 4
        }
        self.assertTrue(linear_hits.issubset(bucket_hits))


if __name__ == "__main__":
    unittest.main()
