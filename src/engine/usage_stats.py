#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: usage_stats.py
ROLE: Pure Helper Module (Yellow/Green-safe, Qt-free)
DESCRIPTION:
Purely local, read-only all-time usage counter (processed audio duration,
sessions, words, and honest Whisper token estimate). Stored strictly in
user.json, never uploaded, with zero limits or SaaS semantics.
"""

from __future__ import annotations

import math
import re
from typing import Optional

DEFAULT_LOCAL_USAGE_STATS = {
    "audio_seconds": 0.0,
    "sessions": 0,
    "words": 0,
    "est_tokens": 0,
}

# CJK Unified Ideographs (+ Ext A & Compatibility), Hiragana, Katakana, Hangul Syllables.
# Whisper BPE typically emits ~1.0 token per CJK/Kana/Hangul character.
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def _safe_nonneg_float(value) -> float:
    if isinstance(value, bool):
        return 0.0
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(v) or v < 0.0:
        return 0.0
    return v


def _safe_nonneg_int(value) -> int:
    if isinstance(value, bool):
        return 0
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(v) or v < 0.0:
        return 0
    return int(v)


def _has_cyrillic_or_latin_diacritic(token: str) -> bool:
    for ch in token:
        cp = ord(ch)
        if 0x0400 <= cp <= 0x052F:
            return True
        if 0x00C0 <= cp <= 0x024F:
            return True
        if 0x1E00 <= cp <= 0x1EFF:
            return True
        if 0x0300 <= cp <= 0x036F:
            return True
    return False


def normalize_usage_stats(raw) -> dict:
    """Safely coerce an arbitrary value into a fresh normalized usage stats dict."""
    if not isinstance(raw, dict):
        return dict(DEFAULT_LOCAL_USAGE_STATS)
    return {
        "audio_seconds": _safe_nonneg_float(raw.get("audio_seconds")),
        "sessions": _safe_nonneg_int(raw.get("sessions")),
        "words": _safe_nonneg_int(raw.get("words")),
        "est_tokens": _safe_nonneg_int(raw.get("est_tokens")),
    }


def estimate_whisper_tokens(text: str) -> int:
    """Honest, language-agnostic Unicode heuristic for Whisper-like BPE token counts."""
    if not isinstance(text, str) or not text.strip():
        return 0
    cjk_matches = _CJK_RE.findall(text)
    total = len(cjk_matches)
    remainder = _CJK_RE.sub(" ", text)
    for tok in remainder.split():
        base = max(1, int(math.ceil(len(tok) / 3.8)))
        if _has_cyrillic_or_latin_diacritic(tok):
            total += int(math.ceil(base * 1.25))
        else:
            total += base
    return int(total)


def compute_run_usage(words_data, is_fast_silence: bool = False) -> Optional[dict]:
    """Compute a single-run usage delta from finished words_data, or None if empty."""
    if not isinstance(words_data, list) or not words_data:
        return None

    first = words_data[0] if isinstance(words_data[0], dict) else {}

    audio_seconds = _safe_nonneg_float(first.get("meta_audio_duration"))
    if audio_seconds <= 0.0:
        max_end = 0.0
        for item in words_data:
            if not isinstance(item, dict):
                continue
            end_val = _safe_nonneg_float(item.get("end"))
            if end_val > max_end:
                max_end = end_val
        audio_seconds = max_end

    fast_silence = (
        bool(is_fast_silence)
        or first.get("text") == "[FAST_SILENCE_TRACK]"
        or first.get("meta_is_fast_silence") is True
    )

    if fast_silence:
        words = 0
        est_tokens = 0
    else:
        words = 0
        est_tokens = 0
        for item in words_data:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "silence":
                continue
            text = item.get("text")
            if not isinstance(text, str):
                continue
            stripped = text.strip()
            if not stripped:
                continue
            words += 1
            est_tokens += estimate_whisper_tokens(stripped)

    if audio_seconds <= 0.0 and words <= 0:
        return None

    return {
        "audio_seconds": float(audio_seconds),
        "sessions": 1,
        "words": int(words),
        "est_tokens": int(est_tokens),
    }


def _persist_usage_stats(os_doc, stats: dict) -> None:
    if os_doc is None:
        return
    if callable(getattr(os_doc, "set_pref", None)):
        os_doc.set_pref("local_usage_stats", stats)
    elif callable(getattr(os_doc, "set_telemetry_pref", None)):
        os_doc.set_telemetry_pref("local_usage_stats", stats)
    elif isinstance(getattr(os_doc, "user_data", None), dict):
        os_doc.user_data["local_usage_stats"] = stats


def _log_stats_error(msg: str) -> None:
    try:
        from osdoc import log_error
        log_error(msg)
    except Exception:
        pass


def get_usage_stats(os_doc) -> dict:
    """Safely read normalized local usage stats from os_doc.user_data."""
    if os_doc is None:
        return dict(DEFAULT_LOCAL_USAGE_STATS)
    raw_ud = getattr(os_doc, "user_data", None)
    raw_stats = raw_ud.get("local_usage_stats") if isinstance(raw_ud, dict) else None
    return normalize_usage_stats(raw_stats)


def record_analysis_usage(os_doc, words_data, is_fast_silence: bool = False) -> Optional[dict]:
    """Compute and atomically accumulate usage stats for a completed run in user.json."""
    try:
        if os_doc is None:
            return None
        delta = compute_run_usage(words_data, is_fast_silence=is_fast_silence)
        if delta is None:
            return None
        current = get_usage_stats(os_doc)
        updated = normalize_usage_stats({
            "audio_seconds": current["audio_seconds"] + delta["audio_seconds"],
            "sessions": current["sessions"] + delta["sessions"],
            "words": current["words"] + delta["words"],
            "est_tokens": current["est_tokens"] + delta["est_tokens"],
        })
        _persist_usage_stats(os_doc, updated)
        return updated
    except Exception as exc:
        _log_stats_error(f"record_analysis_usage failed: {exc}")
        return None


def reset_usage_stats(os_doc) -> dict:
    """Atomically reset local all-time usage stats in user.json to zeros."""
    fresh = dict(DEFAULT_LOCAL_USAGE_STATS)
    try:
        _persist_usage_stats(os_doc, fresh)
    except Exception as exc:
        _log_stats_error(f"reset_usage_stats failed: {exc}")
    return dict(fresh)


def format_count(n: int) -> str:
    """Format an integer with thin ASCII space thousands separators across all locales."""
    val = _safe_nonneg_int(n)
    return f"{val:,}".replace(",", " ")


def format_compact_count(n: int) -> str:
    """Format a non-negative count compactly (e.g. 950, 12.4k, 12k, 1.2M)."""
    val = _safe_nonneg_int(n)
    if val < 1000:
        return str(val)
    if val < 1_000_000:
        scaled = round(val / 1000.0, 1)
        if scaled >= 1000.0:
            return "1M"
        text = f"{scaled:.1f}"
        if text.endswith(".0"):
            text = text[:-2]
        return f"{text}k"
    scaled = round(val / 1_000_000.0, 1)
    text = f"{scaled:.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    return f"{text}M"


def format_audio_duration(seconds: float) -> str:
    """Format processed audio duration without rounding glitches (never '0 h 60 min')."""
    s = _safe_nonneg_float(seconds)
    if s <= 0.0:
        return "0 min"
    if s < 60.0:
        sec_int = int(round(s))
        if sec_int >= 60:
            return "1 min"
        return f"{max(1, sec_int)} s"
    total_mins = int(round(s / 60.0))
    if total_mins < 60:
        return f"{total_mins} min"
    hours, rem_min = divmod(total_mins, 60)
    if rem_min > 0:
        return f"{format_count(hours)} h {rem_min} min"
    return f"{format_count(hours)} h"
