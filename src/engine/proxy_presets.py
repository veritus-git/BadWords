#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: proxy_presets.py
ROLE: Centralized Proxy Dimensions, Encoder Probing & Resolve Codec Ranking
DESCRIPTION:
Pure-Python (zero Qt imports) single source of truth for preview proxy dimensions,
FFmpeg hardware-vs-CPU H.264 encoder probing/fallback (always enforcing yuv420p),
and DaVinci Resolve proxy format/codec ranking.
"""

from __future__ import annotations

import platform
import subprocess
from typing import Dict, List, Optional, Tuple


PROXY_DIMENSIONS: Dict[str, Tuple[int, int]] = {
    "360p": (640, 360),
    "480p": (854, 480),
    "720p": (1280, 720),
    "1080p": (1920, 1080),
}

_HEIGHT_TO_BBOX: Dict[int, Tuple[int, int]] = {h: dims for dims in PROXY_DIMENSIONS.values() for h in (dims[1],)}

CPU_LIBX264_PROXY_ARGS: List[str] = [
    "-pix_fmt", "yuv420p",
    "-c:v", "libx264",
    "-preset", "ultrafast",
    "-tune", "fastdecode",
    "-crf", "32",
    "-g", "30",
]

_HARDWARE_ENCODERS = ("h264_nvenc", "h264_videotoolbox", "h264_qsv")

PREFERRED_RESOLVE_PROXY_CODEC_TOKENS: Tuple[str, ...] = (
    "h264", "h.264", "avc",
    "dnxhr_lb", "dnxhr lb",
    "mjpeg", "photojpeg", "jpeg",
    "prores422proxy", "proxy", "prores422lt",
    "cineform", "cfhd",
    "dnxhr_sq", "dnxhr sq", "dnxhr", "dnxhd",
    "gv_hq", "grass",
    "vp9", "av1", "h265", "hevc",
    "mpeg4", "mp4v",
)

_USER_PROXY_CODEC_MAP: Dict[str, Tuple[str, ...]] = {
    "h264": ("h264", "h.264", "avc"),
    "h265": ("h265", "hevc"),
    "dnxhr_lb": ("dnxhr_lb", "dnxhr lb", "dnxhrlb", "dnxhr"),
    "prores_proxy": ("prores422proxy", "proxy", "prores422lt", "prores"),
    "mjpeg": ("mjpeg", "photojpeg", "jpeg"),
    "cineform": ("cineform", "cfhd"),
}

_AUDIO_TOKENS: Tuple[str, ...] = (
    "wav", "mp3", "aac", "flac", "aiff", "m4a", "ogg", "lpcm", "pcm",
)


def parse_proxy_height(res_str: str) -> int:
    """Convert a UI proxy resolution string ('360p', '480p', '720p', '1080p') into pixel height."""
    return resolve_proxy_dimensions(res_str)[1]


def resolve_proxy_dimensions(resolution_choice: str) -> Tuple[int, int]:
    """Maps user proxy resolution choice ('360p'/'480p'/'720p'/'1080p') to (width, height). Default: 360p."""
    key = str(resolution_choice or "360p").strip().lower()
    return PROXY_DIMENSIONS.get(key, PROXY_DIMENSIONS["360p"])


def proxy_bbox_for_height(target_height: int) -> Tuple[int, int]:
    """Maps requested proxy height (360/480/720/1080) to even 16:9 bounding box (w, h)."""
    try:
        h_int = int(target_height)
    except Exception:
        h_int = 360
    return _HEIGHT_TO_BBOX.get(h_int, PROXY_DIMENSIONS["360p"])


def is_hardware_encoder_args(enc_args: List[str]) -> bool:
    """Returns True if encoder argument list uses a hardware H.264 encoder."""
    if not enc_args:
        return False
    return any(tok in _HARDWARE_ENCODERS for tok in enc_args)


def probe_fast_video_encoder_args(
    ffmpeg_cmd: str,
    sp_kwargs: Optional[dict] = None,
    timeout_s: float = 8.0,
    platform_name: Optional[str] = None,
) -> List[str]:
    """
    Probes best available H.264 encoder (NVENC -> VideoToolbox -> QSV -> CPU libx264)
    with explicit timeouts and mandatory `-pix_fmt yuv420p` so 10-bit / 4:2:2 / HDR
    sources always produce QMediaPlayer-compatible proxy MP4s across all platforms.
    """
    kwargs = dict(sp_kwargs or {})
    plat = platform_name if platform_name is not None else platform.system()

    # INVARIANT (Point 14): Every probe uses -nostdin, stdin=DEVNULL, explicit timeout,
    # and every returned encoder list enforces -pix_fmt yuv420p.
    probes: List[Tuple[str, List[str]]] = [
        (
            "h264_nvenc",
            [
                "-pix_fmt", "yuv420p",
                "-c:v", "h264_nvenc",
                "-preset", "p1",
                "-tune", "ll",
                "-rc", "constqp",
                "-qp", "32",
                "-g", "30",
            ],
        ),
    ]
    if plat == "Darwin":
        probes.append(
            (
                "h264_videotoolbox",
                [
                    "-pix_fmt", "yuv420p",
                    "-c:v", "h264_videotoolbox",
                    "-b:v", "1200k",
                    "-g", "30",
                ],
            )
        )
    probes.append(
        (
            "h264_qsv",
            [
                "-pix_fmt", "yuv420p",
                "-c:v", "h264_qsv",
                "-preset", "veryfast",
                "-global_quality", "32",
                "-g", "30",
            ],
        )
    )

    for codec_name, args in probes:
        try:
            test_cmd = [
                ffmpeg_cmd, "-y", "-nostdin",
                "-f", "lavfi", "-i", "testsrc=size=64x64:rate=30",
                "-t", "0.1",
                "-pix_fmt", "yuv420p",
                "-c:v", codec_name,
                "-f", "null", "-",
            ]
            res = subprocess.run(
                test_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_s,
                **kwargs,
            )
            if res.returncode == 0:
                return list(args)
        except Exception:
            pass

    return list(CPU_LIBX264_PROXY_ARGS)


def is_audio_render_format_or_codec(fmt_val, codec_val) -> bool:
    """Returns True if Resolve render format/codec points to an audio-only target."""
    f = str(fmt_val or "").strip().lower()
    c = str(codec_val or "").strip().lower()
    if "audio" in f or "audio" in c:
        return True
    return (f in _AUDIO_TOKENS) or (c in _AUDIO_TOKENS)


def user_proxy_codec_tokens(codec_choice: str) -> Tuple[str, ...]:
    """Maps user proxy codec preference ('auto', 'h264', 'h265', 'dnxhr_lb', 'prores_proxy', 'mjpeg', 'cineform') to token hints."""
    c = str(codec_choice or "auto").strip().lower()
    if not c or c == "auto":
        return ()
    return _USER_PROXY_CODEC_MAP.get(c, (c,))


def is_excluded_proxy_codec(desc, cid) -> bool:
    """Excludes uncompressed and APV formats from primary proxy candidate selection."""
    dl, cl = str(desc).lower(), str(cid).lower()
    return (
        "uncompressed" in dl
        or "uncompressed" in cl
        or "apvyuv" in dl
        or "apvyuv" in cl
        or cl.startswith("apv")
        or "apv " in dl
    )


def rank_resolve_proxy_candidates(
    fmt_codecs: List[Tuple],
    proxy_codec_pref: str = "auto",
) -> List[Tuple[str, str, str]]:
    """
    Ranks DaVinci Resolve proxy render format/codec candidates in priority order:
    1. User-selected codec tokens (excluding uncompressed/APV)
    2. Preferred codec tokens (excluding uncompressed/APV)
    3. Remaining non-excluded codecs
    4. Excluded codecs as absolute last resort
    Deduplicates by (str(f_arg), str(c_arg)).
    Returns list of (f_arg, c_arg, str(desc)).
    """
    ranked: List[Tuple[str, str, str]] = []
    seen = set()

    def _push(f_name, f_ext, desc, cid):
        for f_arg in (f_ext, f_name):
            if not f_arg:
                continue
            for c_arg in (cid, desc):
                if not c_arg:
                    continue
                key = (str(f_arg), str(c_arg))
                if key not in seen:
                    seen.add(key)
                    ranked.append((str(f_arg), str(c_arg), str(desc)))

    user_tokens = user_proxy_codec_tokens(proxy_codec_pref)
    for tok in user_tokens:
        for f_name, f_ext, codecs in fmt_codecs:
            for desc, cid in codecs.items():
                if not is_excluded_proxy_codec(desc, cid):
                    if tok in str(cid).lower() or tok in str(desc).lower():
                        _push(f_name, f_ext, desc, cid)

    for tok in PREFERRED_RESOLVE_PROXY_CODEC_TOKENS:
        for f_name, f_ext, codecs in fmt_codecs:
            for desc, cid in codecs.items():
                if not is_excluded_proxy_codec(desc, cid):
                    if tok in str(cid).lower() or tok in str(desc).lower():
                        _push(f_name, f_ext, desc, cid)

    for f_name, f_ext, codecs in fmt_codecs:
        for desc, cid in codecs.items():
            if not is_excluded_proxy_codec(desc, cid):
                _push(f_name, f_ext, desc, cid)

    for f_name, f_ext, codecs in fmt_codecs:
        for desc, cid in codecs.items():
            _push(f_name, f_ext, desc, cid)

    return ranked


def rank_resolve_proxy_candidate_entries(
    fmt_entries: List[Tuple[Tuple[str, str], Dict]],
    proxy_codec_pref: str = "auto",
) -> List[Dict[str, str]]:
    """
    Bridge helper wrapping rank_resolve_proxy_candidates() to return dicts with
    {'fmt_arg', 'codec_id', 'ext', 'desc'} matching ResolvePyBridge expectations.
    """
    ext_map: Dict[str, str] = {}
    flat: List[Tuple[str, str, Dict]] = []
    for (fname, fext), codecs in fmt_entries:
        flat.append((fname, fext, codecs))
        if fext:
            ext_map[str(fext)] = str(fext)
        if fname:
            ext_map[str(fname)] = str(fext)
    out: List[Dict[str, str]] = []
    for f_arg, c_arg, desc in rank_resolve_proxy_candidates(flat, proxy_codec_pref):
        out.append({
            "fmt_arg": f_arg,
            "codec_id": c_arg,
            "ext": ext_map.get(f_arg, ""),
            "desc": desc,
        })
    return out
