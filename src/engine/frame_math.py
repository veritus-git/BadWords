#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: engine/frame_math.py
ROLE: Yellow-Zone Core Module (Single Source of Truth)
DESCRIPTION:
Dependency-free pure stdlib frame-rate, timecode, FCP7 rate, clip color, and
exchange-filename math shared across AudioEngine, Assembler, and Resolve API layers.
"""

import hashlib
import math
import re
import unicodedata
from typing import Optional

RESOLVE_OP_COLOR_MAP: dict[str, str] = {
    "bad":          "Violet",
    "repeat":       "Navy",
    "typo":         "Olive",
    "inaudible":    "Chocolate",
    "silence_mark": "Tan",
}

# (nominal_timebase, exact_rational_fps, snap_tolerance, df_drop_per_min)
_NTSC_RATES: tuple[tuple[int, float, float, int], ...] = (
    (24,  24000.0 / 1001.0,  0.015, 0),
    (30,  30000.0 / 1001.0,  0.015, 2),
    (48,  48000.0 / 1001.0,  0.015, 0),
    (60,  60000.0 / 1001.0,  0.015, 4),
    (120, 120000.0 / 1001.0, 0.020, 0),
)

_MAX_EXCHANGE_BASENAME_LEN = 80


def get_exact_fps(fps: float) -> float:
    """
    Returns exact rational float representation for fractional NTSC frame rates
    while leaving clean integer rates (24, 25, 30, 48, 50, 60, 120) untouched.
    Falls back to 24.0 for invalid or non-positive inputs.
    """
    try:
        val = float(fps)
    except (TypeError, ValueError):
        return 24.0
    if not math.isfinite(val) or val <= 0.0:
        return 24.0
    for _nominal, exact, tol, _drop in _NTSC_RATES:
        if abs(val - exact) <= tol:
            return exact
    return val


def get_fcp7_rate_params(fps: float) -> tuple[int, bool]:
    """
    Returns (timebase_int, is_ntsc) for FCP7 XML <rate> elements.
    """
    # INVARIANT (Point 17): FCP7 XML <timebase> MUST be the nominal integer
    # (24, 30, 48, 60, 120 - NEVER 23/29/47/59), with ntsc=True ONLY for
    # fractional NTSC rates.
    exact = get_exact_fps(fps)
    for nominal, ntsc_exact, _tol, _drop in _NTSC_RATES:
        if abs(exact - ntsc_exact) < 1e-6:
            return nominal, True
    return max(1, int(round(exact))), False


def get_fcp7_rate_strings(fps: float) -> tuple[int, str]:
    """
    Returns (timebase_int, "TRUE"|"FALSE") for FCP7 XML <rate> elements.
    """
    tb, is_ntsc = get_fcp7_rate_params(fps)
    return tb, ("TRUE" if is_ntsc else "FALSE")


def seconds_to_frame(seconds: float, fps: float) -> int:
    """Converts seconds to the nearest integer frame using exact rational FPS."""
    return int(round(float(seconds) * get_exact_fps(fps)))


def frame_to_seconds(frame: int, fps: float) -> float:
    """Converts a frame index to seconds using exact rational FPS."""
    return float(frame) / get_exact_fps(fps)


def _drop_frame_params(fps: float) -> tuple[int, int]:
    """Returns (nominal_timebase, drop_frames_per_minute) for SMPTE DF handling."""
    exact = get_exact_fps(fps)
    for nominal, ntsc_exact, _tol, drop in _NTSC_RATES:
        if abs(exact - ntsc_exact) < 1e-6:
            return nominal, drop
    return max(1, int(round(exact))), 0


def frames_to_timecode(frames: int, fps: float, drop_frame: bool = False) -> str:
    """
    Converts a non-negative frame count to SMPTE timecode.
    Uses nominal integer timebase so FF is always in 0..tb-1 (never :24 at 23.976).
    Supports standard SMPTE drop-frame (';') at 29.97 (drop=2) and 59.94 (drop=4).
    """
    tb, drop = _drop_frame_params(fps)
    f_val = max(0, int(round(frames)))

    if drop_frame and drop > 0:
        frames_per_10min = tb * 600 - drop * 9
        frames_per_min = tb * 60 - drop
        d = f_val // frames_per_10min
        m = f_val % frames_per_10min
        if m < drop:
            adj = f_val + drop * 9 * d
        else:
            adj = f_val + drop * 9 * d + drop * ((m - drop) // frames_per_min)
        ff = adj % tb
        total_s = adj // tb
        ss = total_s % 60
        total_m = total_s // 60
        mm = total_m % 60
        hh = total_m // 60
        return f"{hh:02d}:{mm:02d}:{ss:02d};{ff:02d}"

    ff = f_val % tb
    total_s = f_val // tb
    ss = total_s % 60
    total_m = total_s // 60
    mm = total_m % 60
    hh = total_m // 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def timecode_to_frames(tc_str: str, fps: float) -> int:
    """
    Parses SMPTE NDF ('HH:MM:SS:FF') or DF ('HH:MM:SS;FF') timecode to frames.
    Matches DaVinci Resolve GetStartFrame() (e.g. 01:00:00:00 @ 23.976 -> 86400,
    01:00:00;00 @ 29.97 -> 107892, 01:00:00;00 @ 59.94 -> 215784).
    """
    if not tc_str or not isinstance(tc_str, str):
        return 0
    raw = tc_str.strip()
    is_df = ";" in raw
    parts = [p for p in re.split(r"[:;]", raw) if p.isdigit()]
    if len(parts) != 4:
        return 0
    hh, mm, ss, ff = (int(p) for p in parts)
    tb, drop = _drop_frame_params(fps)

    if is_df and drop > 0:
        total_min = hh * 60 + mm
        dropped = drop * (total_min - total_min // 10)
        return max(0, ((hh * 3600 + mm * 60 + ss) * tb + ff) - dropped)

    return max(0, (hh * 3600 + mm * 60 + ss) * tb + ff)


def op_resolve_color(op: dict) -> Optional[str]:
    """
    Maps a BadWords op dict to its capitalized DaVinci Resolve clip color name,
    or None if the op has no associated color.
    """
    if not isinstance(op, dict):
        return None
    op_type = str(op.get("type") or "")
    color = RESOLVE_OP_COLOR_MAP.get(op_type)
    if not color and op_type.startswith("custom_"):
        parts = op_type.split("_", 1)
        if len(parts) > 1 and parts[1]:
            color = parts[1]
    if color:
        return color.capitalize()
    return None


def sanitize_exchange_basename(name: str, fallback: str = "timeline") -> str:
    """
    Produces a strictly ASCII-safe filename stem ([A-Za-z0-9_-]) for Resolve
    temp exchange files (.drt/.xml), capped at 80 characters.
    If non-ASCII characters were present, appends a deterministic 6-char SHA-1
    suffix of the original UTF-8 name so distinct Unicode names never collide.
    """
    raw = str(name or "")
    has_non_ascii = any(ord(ch) > 127 for ch in raw)

    # Fold combining accents where possible while keeping ASCII-safe replacement
    # predictable for characters without NFKD ASCII decomposition (e.g. Polish 'ł', CJK).
    normalized = unicodedata.normalize("NFKD", raw)
    ascii_chars = []
    for ch in normalized:
        if unicodedata.combining(ch):
            continue
        code = ord(ch)
        if (65 <= code <= 90) or (97 <= code <= 122) or (48 <= code <= 57) or ch in ("_", "-"):
            ascii_chars.append(ch)
        elif ch.isspace():
            ascii_chars.append("_")
        elif code > 127:
            ascii_chars.append("_")
        else:
            ascii_chars.append("_")

    stem = re.sub(r"_+", "_", "".join(ascii_chars)).strip("_")
    if not stem:
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", str(fallback or "timeline")).strip("_") or "timeline"

    if has_non_ascii:
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6]
        max_stem = _MAX_EXCHANGE_BASENAME_LEN - len(digest) - 1
        trimmed = stem[:max_stem].rstrip("_") or "tl"
        return f"{trimmed}_{digest}"

    return stem[:_MAX_EXCHANGE_BASENAME_LEN]
