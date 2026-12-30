#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: engine/standalone_export.py
ROLE: Yellow-Zone Core Module
DESCRIPTION:
Single-source-of-truth standalone export and direct FFmpeg media cutting engine:
- Shared clip preparation & cut-plan projection (`prepare_standalone_clips`, `build_standalone_cut_plan`)
- Cross-platform RFC 3986 file:// URL encoding (`_path_to_fileurl`)
- FFmpeg stderr probe parsing & embedded start timecode resolution (`parse_ffmpeg_probe_stderr`, `get_media_start_timecode_info`)
- NLE-incompatible audio detection & PCM WAV conversion (`find_nle_incompatible_audio_clips`, `convert_nle_incompatible_clips_to_wav`)
- Timeline exporters: FCP7 XML, OpenTimelineIO (.otio), Apple FCPXML 1.8, CMX 3600 EDL
- Direct media cutting: lossless stream copy (`assemble_via_seamless_cut`) and frame-accurate
  mixed-media re-encoding/concat (`assemble_direct_media`)
"""

from collections import defaultdict
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET

import osdoc
from engine.frame_math import (
    _drop_frame_params,
    frames_to_timecode,
    get_exact_fps,
    get_fcp7_rate_params,
    get_fcp7_rate_strings,
    timecode_to_frames,
)

# Capture original osdoc lookup functions so tests patching either osdoc.* or
# assembler.* (legacy re-export namespace) both take effect reliably.
_ORIG_GET_FFPROBE_CMD = osdoc.get_ffprobe_cmd
_ORIG_GET_FFMPEG_CMD = osdoc.get_ffmpeg_cmd

NLE_INCOMPATIBLE_AUDIO_EXTS = frozenset({".ogg", ".opus", ".wma"})

_MEDIA_TC_CACHE: dict[tuple[str, float], tuple[int, str, float]] = {}
_H264_ENCODER_CACHE: dict[str, bool] = {}

_FCPXML_NTSC_TAGS = {
    24: "2398",
    30: "2997",
    48: "4795",
    60: "5994",
    120: "11988",
}


# ==============================================================================
# INTERNAL HELPERS (BINARY LOOKUP & CANCELLABLE SUBPROCESS)
# ==============================================================================

def _resolve_ffprobe_cmd() -> str | None:
    """Resolves ffprobe binary dynamically, honoring patches on osdoc or assembler."""
    asm_mod = sys.modules.get("assembler")
    if asm_mod is not None:
        cand = getattr(asm_mod, "get_ffprobe_cmd", _ORIG_GET_FFPROBE_CMD)
        if cand is not _ORIG_GET_FFPROBE_CMD:
            return cand()
    return osdoc.get_ffprobe_cmd()


def _resolve_ffmpeg_cmd() -> str | None:
    """Resolves ffmpeg binary dynamically, honoring patches on osdoc or assembler."""
    asm_mod = sys.modules.get("assembler")
    if asm_mod is not None:
        cand = getattr(asm_mod, "get_ffmpeg_cmd", _ORIG_GET_FFMPEG_CMD)
        if cand is not _ORIG_GET_FFMPEG_CMD:
            return cand()
    return osdoc.get_ffmpeg_cmd()


def _is_cancelled(cancel_cb) -> bool:
    if not cancel_cb:
        return False
    try:
        return bool(cancel_cb())
    except Exception:
        return False


def _run_subprocess_cancellable(
    cmd: list[str],
    *,
    cancel_cb=None,
    timeout: float | None = None,
    capture_stderr: bool = True,
) -> tuple[bool, int, str]:
    """
    Executes a subprocess with stdin=DEVNULL and optional cooperative cancellation.
    Returns (cancelled, returncode, stderr_text).
    Uses a temporary file for stderr when polling Popen to avoid pipe deadlocks.
    """
    kw = dict(osdoc.get_subprocess_kwargs() or {})
    if cancel_cb is None:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE if capture_stderr else subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **kw,
        )
        return False, int(res.returncode), (res.stderr or "") if capture_stderr else ""

    if _is_cancelled(cancel_cb):
        return True, -1, "Cancelled"

    stderr_fh = tempfile.TemporaryFile(mode="w+b") if capture_stderr else None
    proc = None
    deadline = (time.monotonic() + float(timeout)) if timeout else None
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr_fh if stderr_fh is not None else subprocess.DEVNULL,
            **kw,
        )
        while True:
            rc = proc.poll()
            if rc is not None:
                err_txt = ""
                if stderr_fh is not None:
                    stderr_fh.seek(0)
                    err_txt = stderr_fh.read().decode("utf-8", errors="replace")
                return False, int(rc), err_txt

            if _is_cancelled(cancel_cb):
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                return True, -1, "Cancelled"

            if deadline is not None and time.monotonic() >= deadline:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                return False, -1, f"Timed out after {timeout}s"

            time.sleep(0.05)
    finally:
        if stderr_fh is not None:
            try:
                stderr_fh.close()
            except Exception:
                pass


def _safe_remove(path: str) -> None:
    if not path:
        return
    try:
        if os.path.isfile(path):
            os.remove(path)
    except Exception:
        pass


def _has_libx264(ffmpeg_cmd: str) -> bool:
    """Checks whether the configured FFmpeg build exposes libx264 (cached per binary)."""
    key = str(ffmpeg_cmd or "ffmpeg")
    if key in _H264_ENCODER_CACHE:
        return _H264_ENCODER_CACHE[key]
    available = False
    try:
        kw = dict(osdoc.get_subprocess_kwargs() or {})
        res = subprocess.run(
            [key, "-nostdin", "-hide_banner", "-encoders"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            **kw,
        )
        if res.returncode == 0 and re.search(r"\blibx264\b", res.stdout or ""):
            available = True
    except Exception:
        available = False
    _H264_ENCODER_CACHE[key] = available
    return available


def _fps_rational_expr(fps: float) -> str:
    """Returns exact rational FPS string for FFmpeg filters (e.g. '24000/1001', '30000/1001', '25')."""
    tb, is_ntsc = get_fcp7_rate_params(fps)
    if is_ntsc:
        return f"{tb * 1000}/1001"
    exact = get_exact_fps(fps)
    if abs(exact - round(exact)) < 1e-6:
        return str(int(round(exact)))
    return f"{exact:.6f}".rstrip("0").rstrip(".")


def _sanitize_edl_title(name: str) -> str:
    clean = re.sub(r"[\r\n]+", " ", str(name or "BadWords Sequence"))
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean or "BadWords Sequence"


# ==============================================================================
# NLE AUDIO COMPATIBILITY & CONVERSION
# ==============================================================================

def find_nle_incompatible_audio_clips(clips_info: list) -> list:
    """Returns clip dicts from clips_info whose file extension NLEs like DaVinci Resolve reject."""
    out = []
    for c in (clips_info or []):
        # INVARIANT (Point 18): Prefer original_path over any preview proxy path.
        p = str(c.get("original_path") or c.get("path") or "")
        ext = os.path.splitext(p)[1].lower()
        if ext in NLE_INCOMPATIBLE_AUDIO_EXTS:
            out.append(c)
    return out


def convert_nle_incompatible_clips_to_wav(
    clips_info: list,
    dest_dir: str,
    ffmpeg_bin: str = "ffmpeg",
    media_folder_name: str = None,
    cancel_cb=None,
) -> tuple[bool, list, str]:
    """
    Transcodes NLE-incompatible audio clips (.ogg/.opus/.wma) to 48 kHz 24-bit PCM .wav
    next to the exported timeline so DaVinci Resolve and other NLEs import them cleanly.
    Supports optional cooperative cancellation via cancel_cb().
    Returns (success, updated_clips_info, error_message).
    """
    if not clips_info:
        return True, [], ""

    incompat = find_nle_incompatible_audio_clips(clips_info)
    if not incompat:
        return True, [dict(c) for c in clips_info], ""

    if _is_cancelled(cancel_cb):
        return False, clips_info, "Cancelled"

    safe_folder = re.sub(r'[\\/:*?"<>|]+', "_", (media_folder_name or "BadWords_Media")).strip() or "BadWords_Media"
    media_dir = os.path.join(dest_dir, f"{safe_folder}_media")
    os.makedirs(media_dir, exist_ok=True)

    converted_map = {}
    converted_meta = {}
    used_names = set()
    kw = dict(osdoc.get_subprocess_kwargs() or {})

    def _probe_audio_stream_layout(fpath: str) -> tuple[int, list[dict]]:
        """Probes all audio streams and total channel count so multi-stream/multi-channel .ogg/.opus/.wma files keep all tracks."""
        streams_out = []
        ffprobe_bin = _resolve_ffprobe_cmd()
        if ffprobe_bin:
            try:
                p_res = subprocess.run(
                    [
                        ffprobe_bin, "-v", "error", "-select_streams", "a",
                        "-show_entries", "stream=index,channels,sample_rate",
                        "-of", "json", fpath,
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, **kw,
                )
                if p_res.returncode == 0 and p_res.stdout:
                    pdata = json.loads(p_res.stdout)
                    for st in (pdata.get("streams") or []):
                        ch = max(1, int(st.get("channels") or 1))
                        sr = int(st.get("sample_rate") or 48000)
                        streams_out.append({"channels": ch, "sample_rate": sr})
            except Exception:
                streams_out = []
        if not streams_out:
            try:
                p_ff = subprocess.run(
                    [ffmpeg_bin or "ffmpeg", "-nostdin", "-hide_banner", "-i", fpath],
                    stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, **kw,
                )
                parsed = parse_ffmpeg_probe_stderr(p_ff.stderr or "")
                for st in (parsed.get("audio_streams") or []):
                    ch = max(1, int(st.get("channels") or 1))
                    sr = int(st.get("sample_rate") or 48000)
                    streams_out.append({"channels": ch, "sample_rate": sr})
            except Exception:
                pass
        total_ch = sum(s["channels"] for s in streams_out) if streams_out else 0
        return total_ch, streams_out

    for c in incompat:
        if _is_cancelled(cancel_cb):
            return False, clips_info, "Cancelled"

        src_path = str(c.get("original_path") or c.get("path") or "")
        if src_path in converted_map:
            continue
        if not src_path or not os.path.isfile(src_path):
            return False, clips_info, f"Source audio file not found: {src_path}"

        stem = os.path.splitext(os.path.basename(src_path))[0] or "audio"
        cand_name = f"{stem}.wav"
        suffix_idx = 2
        while cand_name.lower() in used_names:
            cand_name = f"{stem}_{suffix_idx}.wav"
            suffix_idx += 1
        used_names.add(cand_name.lower())
        wav_path = os.path.join(media_dir, cand_name)

        total_ch, src_streams = _probe_audio_stream_layout(src_path)
        n_streams = len(src_streams)
        if total_ch <= 0:
            raw_c_streams = list(c.get("audio_streams") or [])
            if raw_c_streams:
                src_streams = [
                    {"channels": max(1, int(s.get("channels") or 1)), "sample_rate": int(s.get("sample_rate") or 48000)}
                    for s in raw_c_streams
                ]
                n_streams = len(src_streams)
                total_ch = sum(s["channels"] for s in src_streams)
            elif c.get("audio_channels"):
                total_ch = max(1, int(c.get("audio_channels")))
                src_streams = [{"channels": total_ch, "sample_rate": 48000}]
                n_streams = 1

        if n_streams > 1:
            # Multi-stream source (.ogg/.opus with separate audio tracks): merge streams as discrete
            # channels via amerge so NO track is dropped or downmixed into stereo!
            in_labels = "".join(f"[0:a:{i}]" for i in range(n_streams))
            cmd = [
                ffmpeg_bin or "ffmpeg",
                "-nostdin",
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-i", src_path,
                "-vn",
                "-filter_complex", f"{in_labels}amerge=inputs={n_streams}[bw_aout]",
                "-map", "[bw_aout]",
                "-c:a", "pcm_s24le",
                "-ar", "48000",
                wav_path,
            ]
        else:
            cmd = [
                ffmpeg_bin or "ffmpeg",
                "-nostdin",
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-i", src_path,
                "-vn",
                "-map", "0:a:0",
                "-c:a", "pcm_s24le",
                "-ar", "48000",
                wav_path,
            ]
        try:
            cancelled, rc, err_raw = _run_subprocess_cancellable(
                cmd, cancel_cb=cancel_cb, timeout=300, capture_stderr=True
            )
            if cancelled:
                _safe_remove(wav_path)
                return False, clips_info, "Cancelled"
            if rc != 0 or not os.path.isfile(wav_path) or os.path.getsize(wav_path) <= 0:
                _safe_remove(wav_path)
                err_txt = (err_raw or "").strip() or f"FFmpeg exit code {rc}"
                osdoc.log_error(f"convert_nle_incompatible_clips_to_wav failed for '{src_path}': {err_txt}")
                return False, clips_info, err_txt
        except Exception as e:
            _safe_remove(wav_path)
            osdoc.log_error(f"convert_nle_incompatible_clips_to_wav exception for '{src_path}': {e}")
            return False, clips_info, str(e)

        out_ch, out_streams = _probe_audio_stream_layout(wav_path)
        final_ch = out_ch if out_ch > 0 else (total_ch if total_ch > 0 else max(1, int(c.get("audio_channels") or 2)))
        final_streams = out_streams if out_streams else [{"channels": final_ch, "sample_rate": 48000}]

        converted_map[src_path] = wav_path
        converted_meta[src_path] = (final_ch, final_streams)
        osdoc.log_info(
            f"convert_nle_incompatible_clips_to_wav: '{src_path}' -> '{wav_path}' "
            f"(channels={final_ch}, src_streams={n_streams})"
        )

    updated = []
    for c in clips_info:
        nc = dict(c)
        sp = str(nc.get("original_path") or nc.get("path") or "")
        if sp in converted_map:
            nc["path"] = converted_map[sp]
            nc.pop("original_path", None)
            nc["name"] = os.path.basename(converted_map[sp])
            if sp in converted_meta:
                nc["audio_channels"], nc["audio_streams"] = converted_meta[sp]
        updated.append(nc)
    return True, updated, ""


# ==============================================================================
# FRAME MATH, URL ENCODING & MEDIA PROBING
# ==============================================================================

def _path_to_fileurl(path: str) -> str:
    """
    Converts a local or UNC filesystem path to a standard RFC 3986 file:// URL.
    - Windows drive path:  C:\\Users\\Szymon\\Klip #1.mp4 -> file://localhost/C:/Users/Szymon/Klip%20%231.mp4
    - Windows UNC path:    \\\\server\\share\\file name.mp4 -> file://server/share/file%20name.mp4
    - POSIX path:          /media/Klip #1: test.mp4 -> file://localhost/media/Klip%20%231%3A%20test.mp4
    """
    raw = str(path or "")
    if not raw:
        return "file://localhost/"

    # Windows UNC path: \\server\share\... or //server/share/...
    if raw.startswith("\\\\") or (raw.startswith("//") and not raw.startswith("///")):
        stripped = raw.replace("\\", "/").lstrip("/")
        host, _sep, rest = stripped.partition("/")
        enc_host = urllib.parse.quote(host, safe=".-_:")
        enc_rest = urllib.parse.quote("/" + rest if rest else "/", safe="/-._~")
        return f"file://{enc_host}{enc_rest}"

    norm = raw.replace("\\", "/")

    # Windows drive path: C:/... or C:
    if re.match(r"^[A-Za-z]:(/|$)", norm):
        drive = norm[:2]
        rest = norm[2:]
        if not rest.startswith("/"):
            rest = "/" + rest
        enc_rest = urllib.parse.quote(rest, safe="/-._~")
        return f"file://localhost/{drive}{enc_rest}"

    # POSIX local path
    if not norm.startswith("/"):
        norm = "/" + norm
    enc_path = urllib.parse.quote(norm, safe="/-._~")
    return f"file://localhost{enc_path}"


def _get_exact_fps(fps: float) -> float:
    """
    Returns exact rational float representation for NTSC frame rates.
    Delegates to engine.frame_math.get_exact_fps.
    """
    return get_exact_fps(fps)


def _get_fps_params(fps: float) -> tuple[int, str]:
    """
    Returns (timebase: int, is_ntsc: str) for XML timeline specifications.
    Delegates to engine.frame_math.get_fcp7_rate_strings.
    """
    return get_fcp7_rate_strings(fps)


def _get_fcpxml_fps_params(fps: float, height: int) -> tuple[str, str, any]:
    """
    Returns (format_name, frame_duration_str, to_time_str_fn) for Apple FCPXML.
    Delegates to engine.frame_math.get_fcp7_rate_params so ALL fractional NTSC
    rates (23.976/23.98, 29.97, 47.952, 59.94, 119.88) and integer rates use
    exact rational fractions with zero raw-float drift.
    """
    tb, is_ntsc = get_fcp7_rate_params(fps)
    h_val = max(1, int(height or 1080))
    if is_ntsc:
        tag = _FCPXML_NTSC_TAGS.get(tb, str(int(round(get_exact_fps(fps) * 100))))
        name = f"FFVideoFormat{h_val}p{tag}"
        den = tb * 1000
        frame_dur = f"1001/{den}s"

        def to_time_str(frames: int) -> str:
            f_int = int(frames)
            return f"{f_int * 1001}/{den}s" if f_int != 0 else "0s"

        return name, frame_dur, to_time_str

    name = f"FFVideoFormat{h_val}p{tb}"
    frame_dur = f"1/{tb}s"

    def to_time_str(frames: int) -> str:
        f_int = int(frames)
        return f"{f_int}/{tb}s" if f_int != 0 else "0s"

    return name, frame_dur, to_time_str


def _format_timecode_edl(frame, fps: float, drop_frame: bool = False) -> str:
    """Calculates SMPTE timecode string for EDL (NDF ':' by default, DF ';' when drop_frame=True)."""
    return frames_to_timecode(frame, fps, drop_frame=drop_frame)


def parse_ffmpeg_probe_stderr(stderr_text: str) -> dict:
    """
    Parses `ffmpeg -i <file>` stderr output into structured media metadata:
    duration, start_sec, timecode, has_video, width, height, fps, audio_channels, audio_streams.
    Used whenever ffprobe is unavailable or fails.
    """
    info = {
        "duration": 0.0,
        "start_sec": 0.0,
        "timecode": "",
        "has_video": False,
        "fps": 24.0,
        "width": 1920,
        "height": 1080,
        "audio_channels": 2,
        "audio_streams": [],
    }
    if not stderr_text:
        return info

    dur_m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr_text)
    if dur_m:
        h, m, s = dur_m.groups()
        try:
            info["duration"] = int(h) * 3600 + int(m) * 60 + float(s)
        except Exception:
            pass

    st_m = re.search(r"Duration:.*?,\s*start:\s*([0-9]+(?:\.[0-9]+)?)", stderr_text)
    if st_m:
        try:
            info["start_sec"] = float(st_m.group(1))
        except Exception:
            pass

    tc_m = re.search(r"(?im)^\s*timecode\s*:\s*(\d{2}[:;]\d{2}[:;]\d{2}[:;]\d{2})\b", stderr_text)
    if tc_m:
        info["timecode"] = tc_m.group(1).strip()

    for line in stderr_text.splitlines():
        if "Video:" in line and not info["has_video"]:
            info["has_video"] = True
            res_m = re.search(r"(?:,\s*|\s)(\d{3,5})x(\d{3,5})(?=[\s,\[]|$)", line)
            if res_m:
                try:
                    w_v, h_v = int(res_m.group(1)), int(res_m.group(2))
                    if w_v >= 64 and h_v >= 64:
                        info["width"] = w_v
                        info["height"] = h_v
                except Exception:
                    pass
            fps_m = re.search(r"(\d+(?:\.\d+)?)\s*fps\b", line) or re.search(r"(\d+(?:\.\d+)?)\s*tbr\b", line)
            if fps_m:
                try:
                    raw_fps = float(fps_m.group(1))
                    if raw_fps > 0:
                        info["fps"] = get_exact_fps(raw_fps)
                except Exception:
                    pass
        elif "Audio:" in line:
            after_audio = line.split("Audio:", 1)[1].strip()
            codec_m = re.match(r"([A-Za-z0-9_]+)", after_audio)
            codec_name = codec_m.group(1) if codec_m else ""
            sr_m = re.search(r"(\d+)\s*Hz\b", after_audio)
            s_sr = int(sr_m.group(1)) if sr_m else 48000

            s_ch = 2
            layout = ""
            low = after_audio.lower()
            ch_m = re.search(r"\b(\d+)\s*channels\b", low)
            if ch_m:
                s_ch = max(1, int(ch_m.group(1)))
                layout = f"{s_ch}ch"
            elif re.search(r"\bmono\b", low):
                s_ch = 1
                layout = "mono"
            elif re.search(r"\bstereo\b|\bdownmix\b", low):
                s_ch = 2
                layout = "stereo"
            elif re.search(r"\bquad\b", low):
                s_ch = 4
                layout = "quad"
            elif re.search(r"\b5\.1\b", low):
                s_ch = 6
                layout = "5.1"
            elif re.search(r"\b7\.1\b", low):
                s_ch = 8
                layout = "7.1"
            else:
                dot_m = re.search(r"\b(\d+)\.(\d+)\b", low)
                if dot_m:
                    s_ch = max(1, int(dot_m.group(1)) + int(dot_m.group(2)))
                    layout = dot_m.group(0)

            s_idx = len(info["audio_streams"])
            st_idx_m = re.search(r"Stream #\d+:(\d+)", line)
            ff_idx = int(st_idx_m.group(1)) if st_idx_m else s_idx
            info["audio_streams"].append({
                "stream_index": s_idx,
                "ffprobe_index": ff_idx,
                "channels": s_ch,
                "sample_rate": s_sr,
                "channel_layout": layout,
                "codec_name": codec_name,
            })

    if info["audio_streams"]:
        info["audio_channels"] = sum(st["channels"] for st in info["audio_streams"])

    return info


def get_media_start_timecode_info(file_path: str, fps: float) -> tuple[int, str, float]:
    """
    Extracts embedded start timecode metadata from media file (BWF WAV, MP4/MOV, etc.).
    Returns (start_frames, tc_string, start_seconds).
    Caches results to avoid repeated ffprobe/ffmpeg calls.
    """
    exact_fps = get_exact_fps(fps)
    cache_key = (file_path, round(exact_fps, 4))
    if cache_key in _MEDIA_TC_CACHE:
        return _MEDIA_TC_CACHE[cache_key]

    default_res = (0, "00:00:00:00", 0.0)
    if not file_path or not os.path.exists(file_path):
        return default_res

    try:
        kwargs = dict(osdoc.get_subprocess_kwargs() or {})
        ffprobe_bin = _resolve_ffprobe_cmd()
        if ffprobe_bin:
            cmd = [
                ffprobe_bin, "-v", "error",
                "-show_entries", "format:stream",
                "-of", "json", file_path,
            ]
            res = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                **kwargs,
            )
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)
                fmt = data.get("format", {})
                tags = fmt.get("tags", {})
                streams = data.get("streams", [])

                # 1. BWF WAV time_reference (samples since midnight / start)
                if "time_reference" in tags:
                    try:
                        tref = int(tags["time_reference"])
                        sr = 48000
                        for s in streams:
                            if s.get("codec_type") == "audio" and "sample_rate" in s:
                                sr = int(s["sample_rate"])
                                break
                        sec = tref / sr
                        f = int(round(sec * exact_fps))
                        tc_str = frames_to_timecode(f, exact_fps)
                        val = (f, tc_str, sec)
                        _MEDIA_TC_CACHE[cache_key] = val
                        return val
                    except Exception:
                        pass

                # 2. Container or Stream timecode tag (e.g. MOV/MP4 or WAV timecode tag)
                tc_tag = tags.get("timecode")
                if not tc_tag:
                    for s in streams:
                        stags = s.get("tags", {})
                        if "timecode" in stags:
                            tc_tag = stags["timecode"]
                            break

                if tc_tag and isinstance(tc_tag, str):
                    parts = [p for p in re.split(r"[:;]", tc_tag.strip()) if p.isdigit()]
                    if len(parts) == 4:
                        f = timecode_to_frames(tc_tag, exact_fps)
                        sec = f / exact_fps
                        val = (f, tc_tag, sec)
                        _MEDIA_TC_CACHE[cache_key] = val
                        return val

                # 3. Container start_time
                st = fmt.get("start_time")
                if st:
                    try:
                        sec = float(st)
                        if sec > 0.001:
                            f = int(round(sec * exact_fps))
                            tc_str = frames_to_timecode(f, exact_fps)
                            val = (f, tc_str, sec)
                            _MEDIA_TC_CACHE[cache_key] = val
                            return val
                    except Exception:
                        pass

        # Fallback: parse `ffmpeg -i` stderr when ffprobe is unavailable or returned no timecode
        ffmpeg_bin = _resolve_ffmpeg_cmd()
        if ffmpeg_bin:
            res_ff = subprocess.run(
                [ffmpeg_bin, "-nostdin", "-i", file_path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                **kwargs,
            )
            parsed = parse_ffmpeg_probe_stderr(res_ff.stderr or "")
            tc_tag = parsed.get("timecode") or ""
            if tc_tag:
                parts = [p for p in re.split(r"[:;]", tc_tag.strip()) if p.isdigit()]
                if len(parts) == 4:
                    f = timecode_to_frames(tc_tag, exact_fps)
                    sec = f / exact_fps
                    val = (f, tc_tag, sec)
                    _MEDIA_TC_CACHE[cache_key] = val
                    return val
            sec = float(parsed.get("start_sec") or 0.0)
            if sec > 0.001:
                f = int(round(sec * exact_fps))
                tc_str = frames_to_timecode(f, exact_fps)
                val = (f, tc_str, sec)
                _MEDIA_TC_CACHE[cache_key] = val
                return val

    except Exception:
        pass

    _MEDIA_TC_CACHE[cache_key] = default_res
    return default_res


# ==============================================================================
# SHARED SINGLE-SOURCE-OF-TRUTH CUT PLAN
# ==============================================================================

def prepare_standalone_clips(
    clips_info: list,
    fps: float,
    *,
    resolve_timecode: bool = True,
) -> list[dict]:
    """
    Normalizes raw clip dicts into frame-exact standalone clip records shared by
    all 4 NLE timeline exporters and direct FFmpeg media cutting.
    """
    eff_fps = get_exact_fps(fps)
    processed = []
    for c in (clips_info or []):
        # INVARIANT (Point 18): Never allow a 360p preview proxy path to replace original
        # source media paths. Always prefer original_path when explicitly provided.
        raw_path = str(c.get("original_path") or c.get("path") or "")
        if not raw_path:
            continue

        start_f = int(round(float(c.get("offset", 0.0) or 0.0) * eff_fps))
        dur_f = max(1, int(round(float(c.get("duration", 0.0) or 0.0) * eff_fps)))
        raw_streams = list(c.get("audio_streams") or [])

        raw_ch = c.get("audio_channels")
        if "has_audio" in c:
            has_audio = bool(c["has_audio"])
        elif raw_ch is not None and int(raw_ch) == 0:
            has_audio = False
        else:
            has_audio = True

        if not has_audio:
            ch_count = 0
        elif raw_ch is not None and int(raw_ch) > 0:
            ch_count = int(raw_ch)
        elif raw_streams:
            ch_count = max(1, sum(max(1, int(st.get("channels", 1) or 1)) for st in raw_streams))
        else:
            ch_count = 2

        sample_rate = 48000
        if raw_streams:
            try:
                sample_rate = int(raw_streams[0].get("sample_rate", 48000) or 48000)
            except Exception:
                sample_rate = 48000
        elif c.get("sample_rate"):
            try:
                sample_rate = int(c.get("sample_rate") or 48000)
            except Exception:
                sample_rate = 48000

        try:
            clip_w = max(2, int(c.get("width") or 1920))
        except Exception:
            clip_w = 1920
        try:
            clip_h = max(2, int(c.get("height") or 1080))
        except Exception:
            clip_h = 1080
        clip_fps = get_exact_fps(c.get("fps") or eff_fps)

        if resolve_timecode:
            tc_frames, tc_str, tc_sec = get_media_start_timecode_info(raw_path, eff_fps)
            tc_is_df = ";" in str(tc_str or "")
        else:
            tc_frames, tc_str, tc_sec, tc_is_df = 0, "00:00:00:00", 0.0, False

        processed.append({
            "path": raw_path,
            "name": os.path.basename(raw_path),
            "rel_start": start_f,
            "rel_end": start_f + dur_f,
            "src_in": 0,
            "src_out": dur_f,
            "total_frames": dur_f,
            "has_video": bool(c.get("has_video", False)),
            "has_audio": has_audio,
            "audio_channels": ch_count,
            "audio_streams": raw_streams,
            "sample_rate": sample_rate,
            "width": clip_w,
            "height": clip_h,
            "fps": clip_fps,
            "tc_frames": tc_frames,
            "tc_str": tc_str,
            "tc_sec": tc_sec,
            "tc_is_df": tc_is_df,
        })
    return processed


def build_standalone_cut_plan(
    clips_info: list,
    ops: list,
    fps: float,
    *,
    resolve_timecode: bool = True,
) -> dict:
    """
    Projects kept ops against normalized standalone clip bounds into deterministic
    segment records consumed identically by FCP7 XML, OTIO, FCPXML 1.8, EDL, and
    direct FFmpeg media cutting.
    """
    eff_fps = get_exact_fps(fps)
    kept_ops = [
        op for op in (ops or [])
        if op.get("type") != "silence_cut" and int(op["e"]) > int(op["s"])
    ]
    clips = prepare_standalone_clips(clips_info, eff_fps, resolve_timecode=resolve_timecode)

    segments = []
    dest_pos = 0
    for op_idx, op in enumerate(kept_ops):
        op_s = int(op["s"])
        op_e = int(op["e"])
        op_dur = op_e - op_s
        for clip_idx, clip in enumerate(clips):
            ov_start = max(op_s, clip["rel_start"])
            ov_end = min(op_e, clip["rel_end"])
            if ov_end > ov_start:
                src_in = ov_start - clip["rel_start"]
                seg_dur = ov_end - ov_start
                op_offset = ov_start - op_s
                ci_start = dest_pos + op_offset
                segments.append({
                    "op_idx": op_idx,
                    "clip_idx": clip_idx,
                    "clip": clip,
                    "src_in": src_in,
                    "src_out": src_in + seg_dur,
                    "seg_dur": seg_dur,
                    "ci_start": ci_start,
                    "ci_end": ci_start + seg_dur,
                })
        dest_pos += op_dur

    return {
        "fps": eff_fps,
        "kept_ops": kept_ops,
        "clips": clips,
        "segments": segments,
        "total_dest_frames": dest_pos,
    }


# ==============================================================================
# STANDALONE TIMELINE EXPORTERS (FCP7 XML, OpenTimelineIO, FCPXML 1.8, EDL)
# ==============================================================================

def build_standalone_fcp7_xml(
    clips_info: list,
    ops: list,
    output_path: str,
    fps: float = 24.0,
    width: int = 1920,
    height: int = 1080,
    preserve_audio_tracks: bool = True,
    timeline_name: str = "BadWords Sequence",
    link_all_tracks: bool = False,
    link_av_clips: bool = True,
) -> tuple[bool, str]:
    """
    Builds a frame-accurate Final Cut Pro 7 XML (<xmeml version="5">) for standalone files.
    References only original source files on disk (never proxies).
    Fully supports mixed media: V1 track contains video items where video exists, with empty
    gaps during audio-only segments. A1..An tracks receive multi-channel audio clips.
    """
    try:
        if not clips_info:
            return False, "No source clip data provided."

        plan = build_standalone_cut_plan(clips_info, ops, fps, resolve_timecode=True)
        kept_ops = plan["kept_ops"]
        if not kept_ops:
            return False, "No cut operations to export."

        processed_clips = plan["clips"]
        if not processed_clips:
            return False, "No source clip data provided."

        segments = plan["segments"]
        total_dest_frames = plan["total_dest_frames"]
        eff_fps = plan["fps"]
        timebase, ntsc_str = get_fcp7_rate_strings(eff_fps)

        # Root XML element
        xmeml = ET.Element("xmeml", version="5")
        seq = ET.SubElement(xmeml, "sequence", id="sequence-1")
        ET.SubElement(seq, "name").text = timeline_name
        ET.SubElement(seq, "duration").text = str(total_dest_frames)

        r_seq = ET.SubElement(seq, "rate")
        ET.SubElement(r_seq, "timebase").text = str(timebase)
        ET.SubElement(r_seq, "ntsc").text = ntsc_str

        media_el = ET.SubElement(seq, "media")

        # -- Video Section -----------------------------------------------------
        video_el = ET.SubElement(media_el, "video")
        fmt = ET.SubElement(video_el, "format")
        sc = ET.SubElement(fmt, "samplecharacteristics")
        ET.SubElement(sc, "width").text = str(width)
        ET.SubElement(sc, "height").text = str(height)
        r_sc = ET.SubElement(sc, "rate")
        ET.SubElement(r_sc, "timebase").text = str(timebase)
        ET.SubElement(r_sc, "ntsc").text = ntsc_str

        # File registry
        file_registry: dict[str, str] = {}
        file_id_counter = [0]

        def get_file_id(fp: str) -> str:
            if fp not in file_registry:
                file_id_counter[0] += 1
                file_registry[fp] = f"file-{file_id_counter[0]}"
            return file_registry[fp]

        emitted_full_files: set[str] = set()

        def make_file_elem(parent_el, clip_rec: dict):
            fp = clip_rec["path"]
            fid = get_file_id(fp)
            file_el = ET.SubElement(parent_el, "file", id=fid)
            if fp not in emitted_full_files:
                emitted_full_files.add(fp)
                ET.SubElement(file_el, "name").text = os.path.basename(fp)
                ET.SubElement(file_el, "pathurl").text = _path_to_fileurl(fp)
                r_f = ET.SubElement(file_el, "rate")
                ET.SubElement(r_f, "timebase").text = str(timebase)
                ET.SubElement(r_f, "ntsc").text = ntsc_str

                match_dur = 0
                clip_has_vid = False
                clip_has_aud = False
                clip_ch = 0
                clip_sr = 48000
                clip_w = width
                clip_h = height
                tc_frames = clip_rec["tc_frames"]
                tc_str = clip_rec["tc_str"]
                tc_is_df = clip_rec["tc_is_df"]
                for pc in processed_clips:
                    if pc["path"] == fp:
                        match_dur = max(match_dur, pc["total_frames"])
                        clip_has_vid = clip_has_vid or pc["has_video"]
                        clip_has_aud = clip_has_aud or pc["has_audio"]
                        clip_ch = max(clip_ch, pc["audio_channels"])
                        clip_sr = pc["sample_rate"]
                        clip_w = pc["width"]
                        clip_h = pc["height"]
                if match_dur > 0:
                    ET.SubElement(file_el, "duration").text = str(match_dur)

                # Timecode block matching media embedded timecode for online conform
                tc_el = ET.SubElement(file_el, "timecode")
                r_tc = ET.SubElement(tc_el, "rate")
                ET.SubElement(r_tc, "timebase").text = str(timebase)
                ET.SubElement(r_tc, "ntsc").text = ntsc_str
                ET.SubElement(tc_el, "string").text = tc_str
                ET.SubElement(tc_el, "frame").text = str(tc_frames)
                ET.SubElement(tc_el, "displayformat").text = "DF" if tc_is_df else "NDF"

                media_sub = ET.SubElement(file_el, "media")
                if clip_has_vid:
                    v_sub = ET.SubElement(media_sub, "video")
                    sc_v = ET.SubElement(v_sub, "samplecharacteristics")
                    ET.SubElement(sc_v, "width").text = str(clip_w)
                    ET.SubElement(sc_v, "height").text = str(clip_h)

                # INVARIANT (Point 18): For video-only clips (has_audio=False, audio_channels=0),
                # do NOT emit <file><media><audio>.
                if clip_has_aud and clip_ch > 0:
                    a_sub = ET.SubElement(media_sub, "audio")
                    sc_a = ET.SubElement(a_sub, "samplecharacteristics")
                    ET.SubElement(sc_a, "depth").text = "24" if not clip_has_vid else "16"
                    ET.SubElement(sc_a, "samplerate").text = str(clip_sr)
                    ET.SubElement(a_sub, "channelcount").text = str(max(1, clip_ch))

        links_by_key = defaultdict(list)

        ci_counter_v = 0
        any_video = any(c["has_video"] for c in processed_clips)
        if any_video:
            v_track = ET.SubElement(video_el, "track")
            for seg in segments:
                clip = seg["clip"]
                if not clip["has_video"]:
                    continue
                ci_counter_v += 1
                ci_id = f"clipitem-v1-{ci_counter_v}"
                ci = ET.SubElement(v_track, "clipitem", id=ci_id)
                ET.SubElement(ci, "name").text = clip["name"]
                ET.SubElement(ci, "duration").text = str(seg["seg_dur"])
                r_ci = ET.SubElement(ci, "rate")
                ET.SubElement(r_ci, "timebase").text = str(timebase)
                ET.SubElement(r_ci, "ntsc").text = ntsc_str
                ET.SubElement(ci, "start").text = str(seg["ci_start"])
                ET.SubElement(ci, "end").text = str(seg["ci_end"])
                ET.SubElement(ci, "in").text = str(seg["src_in"])
                ET.SubElement(ci, "out").text = str(seg["src_out"])
                make_file_elem(ci, clip)

                if link_all_tracks or link_av_clips:
                    l_key = seg["op_idx"] if link_all_tracks else (seg["op_idx"], seg["clip_idx"])
                    links_by_key[l_key].append({
                        "id": ci_id,
                        "mediatype": "video",
                        "trackindex": 1,
                        "clipindex": ci_counter_v,
                        "elem": ci,
                    })
        else:
            ET.SubElement(video_el, "track")

        # -- Audio Section -----------------------------------------------------
        # INVARIANT (FCP7 XML / DaVinci Resolve audio channel mapping):
        # - preserve_audio_tracks=True: separate unlinked Mono tracks (A1..An, up to 32), pan=0.
        #   Mixed channel counts NEVER duplicate shorter-channel clips onto higher tracks.
        # - preserve_audio_tracks=False + mono source (max_ch==1): 1 Mono track (pan=0).
        # - preserve_audio_tracks=False + stereo source (max_ch>=2): 1 true 2.0 Stereo track
        #   (<numOutputChannels>2, <outputs><group><numchannels>2, premiereTrackType="Stereo",
        #   and NO <sourcetrack> pin on multi-channel clips so Resolve maps L+R).
        audio_el = ET.SubElement(media_el, "audio")
        audio_clips = [c for c in processed_clips if c["has_audio"] and c["audio_channels"] > 0]
        max_ch = max((c["audio_channels"] for c in audio_clips), default=0)
        is_stereo_pair_mode = (not preserve_audio_tracks) and (max_ch >= 2)
        if preserve_audio_tracks:
            num_audio_tracks = max(1, min(max_ch, 32)) if max_ch > 0 else 1
        else:
            num_audio_tracks = 1

        ET.SubElement(audio_el, "numOutputChannels").text = "2" if is_stereo_pair_mode else str(num_audio_tracks)
        fmt_a = ET.SubElement(audio_el, "format")
        sc_a = ET.SubElement(fmt_a, "samplecharacteristics")
        ET.SubElement(sc_a, "depth").text = "16"
        ET.SubElement(sc_a, "samplerate").text = "48000"

        outputs_el = ET.SubElement(audio_el, "outputs")
        if is_stereo_pair_mode:
            grp = ET.SubElement(outputs_el, "group")
            ET.SubElement(grp, "index").text = "1"
            ET.SubElement(grp, "numchannels").text = "2"
            ET.SubElement(grp, "downmix").text = "0"
            ch1 = ET.SubElement(grp, "channel")
            ET.SubElement(ch1, "index").text = "1"
            ch2 = ET.SubElement(grp, "channel")
            ET.SubElement(ch2, "index").text = "2"
        else:
            for o_idx in range(1, num_audio_tracks + 1):
                grp = ET.SubElement(outputs_el, "group")
                ET.SubElement(grp, "index").text = str(o_idx)
                ET.SubElement(grp, "numchannels").text = "1"
                ET.SubElement(grp, "downmix").text = "0"
                ch_el = ET.SubElement(grp, "channel")
                ET.SubElement(ch_el, "index").text = str(o_idx)

        stereo_pair_by_key = defaultdict(list)
        emitted_audio_clips = 0

        for t_idx in range(1, num_audio_tracks + 1):
            track_ci_idx = 0
            if is_stereo_pair_mode:
                a_track = ET.SubElement(audio_el, "track", premiereTrackType="Stereo")
            else:
                a_track = ET.SubElement(audio_el, "track", premiereTrackType="Mono")
            ET.SubElement(a_track, "outputchannelindex").text = str(t_idx)

            for seg in segments:
                clip = seg["clip"]
                # INVARIANT (Point 18): Never emit audio clipitems for silent video-only clips.
                if not clip["has_audio"] or clip["audio_channels"] <= 0:
                    continue
                clip_ch = clip["audio_channels"]
                # INVARIANT (Point 18): When preserving discrete audio tracks in a mixed-channel
                # project (e.g. 4ch OBS + 1ch mono), do NOT duplicate shorter-channel clips onto
                # higher tracks (skip t_idx > clip_ch).
                if preserve_audio_tracks and t_idx > clip_ch:
                    continue

                src_ch = t_idx if t_idx <= clip_ch else (1 if clip_ch == 1 else ((t_idx - 1) % clip_ch + 1))
                track_ci_idx += 1
                emitted_audio_clips += 1
                ci_id = f"clipitem-a{t_idx}-{track_ci_idx}"
                ci_kwargs = {
                    "id": ci_id,
                    "premiereChannelType": "stereo" if (is_stereo_pair_mode and clip_ch >= 2) else "mono",
                }

                ci = ET.SubElement(a_track, "clipitem", **ci_kwargs)
                ET.SubElement(ci, "name").text = clip["name"]
                ET.SubElement(ci, "duration").text = str(seg["seg_dur"])
                r_ci = ET.SubElement(ci, "rate")
                ET.SubElement(r_ci, "timebase").text = str(timebase)
                ET.SubElement(r_ci, "ntsc").text = ntsc_str
                ET.SubElement(ci, "start").text = str(seg["ci_start"])
                ET.SubElement(ci, "end").text = str(seg["ci_end"])
                ET.SubElement(ci, "in").text = str(seg["src_in"])
                ET.SubElement(ci, "out").text = str(seg["src_out"])
                make_file_elem(ci, clip)

                if not is_stereo_pair_mode or clip_ch == 1:
                    st = ET.SubElement(ci, "sourcetrack")
                    ET.SubElement(st, "mediatype").text = "audio"
                    ET.SubElement(st, "trackindex").text = str(src_ch)

                if preserve_audio_tracks or not is_stereo_pair_mode:
                    flt = ET.SubElement(ci, "filter")
                    eff = ET.SubElement(flt, "effect")
                    ET.SubElement(eff, "name").text = "Audio Pan"
                    ET.SubElement(eff, "effectid").text = "audiopan"
                    ET.SubElement(eff, "effectcategory").text = "audio"
                    ET.SubElement(eff, "effecttype").text = "audio"
                    ET.SubElement(eff, "mediatype").text = "audio"
                    param = ET.SubElement(eff, "parameter")
                    ET.SubElement(param, "parameterid").text = "pan"
                    ET.SubElement(param, "name").text = "Pan"
                    ET.SubElement(param, "value").text = "0"

                item_rec = {
                    "id": ci_id,
                    "mediatype": "audio",
                    "trackindex": t_idx,
                    "clipindex": track_ci_idx,
                    "elem": ci,
                    "groupindex": None,
                }
                if is_stereo_pair_mode:
                    stereo_pair_by_key[(seg["op_idx"], seg["clip_idx"])].append(item_rec)

                if (link_all_tracks and (not preserve_audio_tracks or any_video)) or (link_av_clips and clip["has_video"]):
                    l_key = seg["op_idx"] if link_all_tracks else (seg["op_idx"], seg["clip_idx"])
                    links_by_key[l_key].append(item_rec)

        final_links_by_id = defaultdict(list)
        final_seen_by_id = defaultdict(set)
        item_by_id = {}

        if is_stereo_pair_mode:
            for _sp_key, sp_items in stereo_pair_by_key.items():
                if len(sp_items) > 1:
                    for item in sp_items:
                        item_by_id[item["id"]] = item
                        for target in sp_items:
                            if target["id"] not in final_seen_by_id[item["id"]]:
                                final_seen_by_id[item["id"]].add(target["id"])
                                final_links_by_id[item["id"]].append((target, "1"))

        if link_all_tracks or link_av_clips:
            for _seg_key, items in links_by_key.items():
                if len(items) > 1:
                    for item in items:
                        item_by_id[item["id"]] = item
                        for target in items:
                            if (
                                preserve_audio_tracks
                                and item["mediatype"] == "audio"
                                and target["mediatype"] == "audio"
                                and target["id"] != item["id"]
                            ):
                                continue
                            if target["id"] not in final_seen_by_id[item["id"]]:
                                final_seen_by_id[item["id"]].add(target["id"])
                                final_links_by_id[item["id"]].append((target, target.get("groupindex")))

        for item_id, targets in final_links_by_id.items():
            if len(targets) <= 1:
                continue
            src_elem = item_by_id[item_id]["elem"]
            for target, gidx in targets:
                link_el = ET.SubElement(src_elem, "link")
                ET.SubElement(link_el, "linkclipref").text = target["id"]
                ET.SubElement(link_el, "mediatype").text = target["mediatype"]
                ET.SubElement(link_el, "trackindex").text = str(target["trackindex"])
                ET.SubElement(link_el, "clipindex").text = str(target["clipindex"])
                if gidx:
                    ET.SubElement(link_el, "groupindex").text = str(gidx)

        if ci_counter_v == 0 and emitted_audio_clips == 0:
            return False, "No timeline clips matched the kept cut ranges (check source clip durations)."

        raw_xml = ET.tostring(xmeml, encoding="unicode")
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
            f.write(raw_xml)

        osdoc.log_info(f"build_standalone_fcp7_xml: wrote {output_path} ({len(kept_ops)} cuts, {total_dest_frames} frames)")
        return True, output_path

    except Exception as e:
        import traceback
        osdoc.log_error(f"build_standalone_fcp7_xml failed: {e}\n{traceback.format_exc()}")
        return False, str(e)


def _build_otio_track_items(segments: list[dict], total_dest_frames: int, kind: str) -> tuple[list[dict], int]:
    """Builds a contiguous gap+clip item specification list for an OTIO track ('video' or 'audio')."""
    items = []
    head = 0
    clip_count = 0
    for seg in segments:
        clip = seg["clip"]
        if kind == "video" and not clip["has_video"]:
            continue
        if kind == "audio" and not clip["has_audio"]:
            continue
        ci_start = seg["ci_start"]
        if ci_start > head:
            items.append({"type": "gap", "duration": ci_start - head})
            head = ci_start
        items.append({
            "type": "clip",
            "name": clip["name"],
            "path": clip["path"],
            "src_start": clip["tc_frames"] + seg["src_in"],
            "duration": seg["seg_dur"],
            "avail_start": clip["tc_frames"],
            "avail_duration": clip["total_frames"],
        })
        clip_count += 1
        head = ci_start + seg["seg_dur"]
    if head < total_dest_frames:
        items.append({"type": "gap", "duration": total_dest_frames - head})
    return items, clip_count


def build_standalone_otio(
    clips_info: list,
    ops: list,
    output_path: str,
    fps: float = 24.0,
    width: int = 1920,
    height: int = 1080,
    preserve_audio_tracks: bool = True,
    timeline_name: str = "BadWords Sequence",
) -> tuple[bool, str]:
    """
    Builds an OpenTimelineIO (.otio) JSON timeline file.
    Uses clean absolute local file paths, matched track lengths, and complete schema
    fields for both the opentimelineio library path and pure-Python JSON fallback.
    """
    try:
        if not clips_info:
            return False, "No source clip data provided."

        plan = build_standalone_cut_plan(clips_info, ops, fps, resolve_timecode=True)
        if not plan["kept_ops"]:
            return False, "No cut operations to export."
        processed_clips = plan["clips"]
        if not processed_clips:
            return False, "No source clip data provided."

        eff_fps = plan["fps"]
        total_dest_frames = plan["total_dest_frames"]
        segments = plan["segments"]
        any_video = any(c["has_video"] for c in processed_clips)

        tracks_spec: list[tuple[str, str, list[dict]]] = []
        total_clips = 0
        if any_video:
            v_items, v_count = _build_otio_track_items(segments, total_dest_frames, "video")
            tracks_spec.append(("V1", "Video", v_items))
            total_clips += v_count

        a_items, a_count = _build_otio_track_items(segments, total_dest_frames, "audio")
        tracks_spec.append(("A1", "Audio", a_items))
        total_clips += a_count

        if total_clips == 0:
            return False, "No timeline clips matched the kept cut ranges (check source clip durations)."

        # Try using opentimelineio package if available
        try:
            import opentimelineio as otio
            tl = otio.schema.Timeline(
                name=timeline_name,
                global_start_time=otio.opentime.RationalTime(0, eff_fps),
            )
            for tr_name, tr_kind, tr_items in tracks_spec:
                kind_enum = otio.schema.TrackKind.Video if tr_kind == "Video" else otio.schema.TrackKind.Audio
                track = otio.schema.Track(name=tr_name, kind=kind_enum)
                for it in tr_items:
                    if it["type"] == "gap":
                        track.append(otio.schema.Gap(
                            source_range=otio.opentime.TimeRange(
                                start_time=otio.opentime.RationalTime(0, eff_fps),
                                duration=otio.opentime.RationalTime(it["duration"], eff_fps),
                            )
                        ))
                    else:
                        track.append(otio.schema.Clip(
                            name=it["name"],
                            source_range=otio.opentime.TimeRange(
                                start_time=otio.opentime.RationalTime(it["src_start"], eff_fps),
                                duration=otio.opentime.RationalTime(it["duration"], eff_fps),
                            ),
                            media_reference=otio.schema.ExternalReference(
                                name=it["name"],
                                target_url=it["path"],
                                available_range=otio.opentime.TimeRange(
                                    start_time=otio.opentime.RationalTime(it["avail_start"], eff_fps),
                                    duration=otio.opentime.RationalTime(it["avail_duration"], eff_fps),
                                ),
                            ),
                        ))
                tl.tracks.append(track)

            os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
            otio.adapters.write_to_file(tl, output_path)
            osdoc.log_info(f"build_standalone_otio: wrote {output_path} via opentimelineio")
            return True, output_path

        except ImportError:
            tracks_children = []
            for tr_name, tr_kind, tr_items in tracks_spec:
                children = []
                for it in tr_items:
                    if it["type"] == "gap":
                        children.append({
                            "OTIO_SCHEMA": "Gap.1",
                            "metadata": {},
                            "name": "Gap",
                            "source_range": {
                                "OTIO_SCHEMA": "TimeRange.1",
                                "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": eff_fps, "value": 0.0},
                                "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": eff_fps, "value": float(it["duration"])},
                            },
                            "effects": [],
                            "markers": [],
                            "enabled": True,
                        })
                    else:
                        children.append({
                            "OTIO_SCHEMA": "Clip.1",
                            "metadata": {},
                            "name": it["name"],
                            "source_range": {
                                "OTIO_SCHEMA": "TimeRange.1",
                                "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": eff_fps, "value": float(it["src_start"])},
                                "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": eff_fps, "value": float(it["duration"])},
                            },
                            "effects": [],
                            "markers": [],
                            "enabled": True,
                            "media_reference": {
                                "OTIO_SCHEMA": "ExternalReference.1",
                                "metadata": {},
                                "name": it["name"],
                                "target_url": it["path"],
                                "available_range": {
                                    "OTIO_SCHEMA": "TimeRange.1",
                                    "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": eff_fps, "value": float(it["avail_start"])},
                                    "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": eff_fps, "value": float(it["avail_duration"])},
                                },
                            },
                        })
                tracks_children.append({
                    "OTIO_SCHEMA": "Track.1",
                    "metadata": {},
                    "name": tr_name,
                    "kind": tr_kind,
                    "source_range": None,
                    "effects": [],
                    "markers": [],
                    "enabled": True,
                    "children": children,
                })

            otio_doc = {
                "OTIO_SCHEMA": "Timeline.1",
                "metadata": {},
                "name": timeline_name,
                "global_start_time": {
                    "OTIO_SCHEMA": "RationalTime.1",
                    "rate": float(eff_fps),
                    "value": 0.0,
                },
                "tracks": {
                    "OTIO_SCHEMA": "Stack.1",
                    "metadata": {},
                    "name": "tracks",
                    "source_range": None,
                    "effects": [],
                    "markers": [],
                    "enabled": True,
                    "children": tracks_children,
                },
            }

            os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(otio_doc, f, indent=2)

            osdoc.log_info(f"build_standalone_otio: wrote {output_path} via json fallback")
            return True, output_path

    except Exception as e:
        import traceback
        osdoc.log_error(f"build_standalone_otio failed: {e}\n{traceback.format_exc()}")
        return False, str(e)


def build_standalone_fcpxml(
    clips_info: list,
    ops: list,
    output_path: str,
    fps: float = 24.0,
    width: int = 1920,
    height: int = 1080,
    preserve_audio_tracks: bool = True,
    timeline_name: str = "BadWords Sequence",
) -> tuple[bool, str]:
    """
    Builds an Apple Final Cut Pro X XML (.fcpxml version="1.8").
    Deduplicates <asset> resources by path, respects silent video-only clips,
    uses exact rational NTSC frame durations, and emits contiguous <gap> elements
    on <spine>.
    """
    try:
        if not clips_info:
            return False, "No source clip data provided."

        plan = build_standalone_cut_plan(clips_info, ops, fps, resolve_timecode=True)
        if not plan["kept_ops"]:
            return False, "No cut operations to export."
        processed_clips = plan["clips"]
        if not processed_clips:
            return False, "No source clip data provided."

        eff_fps = plan["fps"]
        total_dest_frames = plan["total_dest_frames"]
        segments = plan["segments"]

        fcpxml = ET.Element("fcpxml", version="1.8")
        resources = ET.SubElement(fcpxml, "resources")
        fmt_name, frame_dur_str, to_time_str = _get_fcpxml_fps_params(eff_fps, height)

        ET.SubElement(
            resources, "format", id="r1", name=fmt_name,
            frameDuration=frame_dur_str, width=str(width), height=str(height),
        )

        # Deduplicate <asset> resources by canonical clip path
        asset_map: dict[str, str] = {}
        asset_meta: dict[str, dict] = {}
        for c in processed_clips:
            p = c["path"]
            if p not in asset_meta:
                asset_meta[p] = {
                    "name": c["name"],
                    "path": p,
                    "tc_frames": c["tc_frames"],
                    "total_frames": c["total_frames"],
                    "has_video": c["has_video"],
                    "has_audio": c["has_audio"],
                    "audio_channels": c["audio_channels"],
                    "sample_rate": c["sample_rate"],
                }
            else:
                am = asset_meta[p]
                am["total_frames"] = max(am["total_frames"], c["total_frames"])
                am["has_video"] = am["has_video"] or c["has_video"]
                am["has_audio"] = am["has_audio"] or c["has_audio"]
                am["audio_channels"] = max(am["audio_channels"], c["audio_channels"])

        for idx, (p, am) in enumerate(asset_meta.items()):
            aid = f"r{idx + 2}"
            asset_map[p] = aid
            asset_attribs = {
                "id": aid,
                "name": am["name"],
                "src": _path_to_fileurl(p),
                "start": to_time_str(am["tc_frames"]) if am["tc_frames"] > 0 else "0s",
                "duration": to_time_str(am["total_frames"]),
                "hasVideo": "1" if am["has_video"] else "0",
                "hasAudio": "1" if am["has_audio"] else "0",
            }
            if am["has_audio"]:
                asset_attribs["audioSources"] = "1"
                asset_attribs["audioChannels"] = str(max(1, am["audio_channels"]))
                asset_attribs["audioRate"] = str(am["sample_rate"] or 48000)
            if am["has_video"]:
                asset_attribs["format"] = "r1"
            ET.SubElement(resources, "asset", **asset_attribs)

        library = ET.SubElement(fcpxml, "library")
        event = ET.SubElement(library, "event", name="BadWords Event")
        project = ET.SubElement(event, "project", name=timeline_name)
        sequence = ET.SubElement(
            project, "sequence", format="r1",
            duration=to_time_str(total_dest_frames),
            tcStart="0s", tcFormat="NDF",
        )
        spine = ET.SubElement(sequence, "spine")

        curr_spine_head = 0
        emitted_fcpxml_clips = 0
        for seg in segments:
            clip = seg["clip"]
            ci_start = seg["ci_start"]
            seg_dur = seg["seg_dur"]
            if ci_start > curr_spine_head:
                ET.SubElement(
                    spine, "gap", name="Gap",
                    offset=to_time_str(curr_spine_head),
                    duration=to_time_str(ci_start - curr_spine_head),
                    start="0s",
                )
                curr_spine_head = ci_start

            emitted_fcpxml_clips += 1
            aid = asset_map.get(clip["path"], "r2")
            clip_kwargs = {
                "ref": aid,
                "name": clip["name"],
                "offset": to_time_str(ci_start),
                "duration": to_time_str(seg_dur),
                "start": to_time_str(clip["tc_frames"] + seg["src_in"]),
            }
            if clip["has_audio"]:
                clip_kwargs["audioRole"] = "dialogue"
            if clip["has_video"]:
                clip_kwargs["format"] = "r1"
            ET.SubElement(spine, "asset-clip", **clip_kwargs)
            curr_spine_head = ci_start + seg_dur

        if emitted_fcpxml_clips == 0:
            return False, "No timeline clips matched the kept cut ranges (check source clip durations)."

        if curr_spine_head < total_dest_frames:
            ET.SubElement(
                spine,
                "gap",
                name="Gap",
                offset=to_time_str(curr_spine_head),
                duration=to_time_str(total_dest_frames - curr_spine_head),
                start="0s",
            )

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        raw_xml = ET.tostring(fcpxml, encoding="unicode")
        with open(output_path, "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n')
            f.write(raw_xml)

        return True, output_path
    except Exception as e:
        return False, str(e)


def build_standalone_edl(
    clips_info: list,
    ops: list,
    output_path: str,
    fps: float = 24.0,
    preserve_audio_tracks: bool = True,
    timeline_name: str = "BadWords Sequence",
) -> tuple[bool, str]:
    """
    Builds a CMX 3600 Edit Decision List (.edl).
    Synchronizes FCM: DROP FRAME / NON-DROP FRAME header with event timecode math
    and emits clean track codes (B, V, AA, A) plus BL black generator in mixed projects.
    """
    try:
        if not clips_info:
            return False, "No source clip data provided."

        plan = build_standalone_cut_plan(clips_info, ops, fps, resolve_timecode=True)
        if not plan["kept_ops"]:
            return False, "No cut operations to export."
        processed_clips = plan["clips"]
        if not processed_clips:
            return False, "No source clip data provided."

        eff_fps = plan["fps"]
        # INVARIANT (Point 18): Synchronize FCM: header with event timecode math!
        _tb, drop_per_min = _drop_frame_params(eff_fps)
        is_drop = drop_per_min > 0
        zero_tc = _format_timecode_edl(0, eff_fps, drop_frame=is_drop)

        safe_title = _sanitize_edl_title(timeline_name)
        lines = [
            f"TITLE: {safe_title}",
            f"FCM: {'DROP FRAME' if is_drop else 'NON-DROP FRAME'}",
            f"* TIMEBASE: {eff_fps:g}",
            "",
        ]

        any_project_video = any(c["has_video"] for c in processed_clips)
        event_idx = 1

        for seg in plan["segments"]:
            clip = seg["clip"]
            src_in_tc = _format_timecode_edl(clip["tc_frames"] + seg["src_in"], eff_fps, drop_frame=is_drop)
            src_out_tc = _format_timecode_edl(clip["tc_frames"] + seg["src_out"], eff_fps, drop_frame=is_drop)
            dst_in_tc = _format_timecode_edl(seg["ci_start"], eff_fps, drop_frame=is_drop)
            dst_out_tc = _format_timecode_edl(seg["ci_end"], eff_fps, drop_frame=is_drop)
            clip_name = clip["name"]

            if clip["has_video"]:
                if clip["has_audio"]:
                    trk_code = "B"
                else:
                    trk_code = "V"
                lines.append(f"{event_idx:03d}  AX       {trk_code:<5} C        {src_in_tc} {src_out_tc} {dst_in_tc} {dst_out_tc}")
                lines.append(f"* FROM CLIP NAME: {clip_name}")
                lines.append(f"* SOURCE FILE: {clip_name}")
                lines.append("")
                event_idx += 1
            else:
                if any_project_video:
                    bl_dur_tc = _format_timecode_edl(seg["seg_dur"], eff_fps, drop_frame=is_drop)
                    lines.append(f"{event_idx:03d}  BL       {'V':<5} C        {zero_tc} {bl_dur_tc} {dst_in_tc} {dst_out_tc}")
                    lines.append("* FROM CLIP NAME: BLACK")
                    lines.append("")
                    event_idx += 1
                trk = "AA" if clip["audio_channels"] >= 2 else "A"
                lines.append(f"{event_idx:03d}  AX       {trk:<5} C        {src_in_tc} {src_out_tc} {dst_in_tc} {dst_out_tc}")
                lines.append(f"* FROM CLIP NAME: {clip_name}")
                lines.append(f"* SOURCE FILE: {clip_name}")
                lines.append("")
                event_idx += 1

        if event_idx <= 1:
            return False, "No timeline clips matched the kept cut ranges (check source clip durations)."

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        return True, output_path
    except Exception as e:
        return False, str(e)


# ==============================================================================
# DIRECT FFMPEG MEDIA CUTTING (LOSSLESS & FRAME-ACCURATE MIXED MEDIA)
# ==============================================================================

def assemble_via_seamless_cut(
    source_file: str,
    ops: list,
    output_path: str,
    fps: float = 24.0,
    temp_dir: str = None,
    callback_status=None,
    callback_progress=None,
    ffmpeg_cmd: str = "ffmpeg",
    cancel_cb=None,
) -> tuple[bool, str]:
    """
    Direct lossless/seamless cut assembly for a single standalone video or audio file
    using FFmpeg stream copy (-c copy) and concat demuxer.
    Supports optional cooperative cancellation via cancel_cb().
    """
    def set_status(msg: str):
        if callback_status:
            callback_status(msg)
        else:
            osdoc.log_info(f"[SeamlessCut] {msg}")

    def set_progress(val: int):
        if callback_progress:
            callback_progress(int(val))

    if not source_file or not os.path.isfile(source_file):
        osdoc.log_error(f"assemble_via_seamless_cut: source file does not exist: {source_file}")
        return False, "Source file not found."

    eff_fps = get_exact_fps(fps)
    kept_ops = [
        op for op in (ops or [])
        if op.get("type") != "silence_cut" and int(op["e"]) > int(op["s"])
    ]
    if not kept_ops:
        osdoc.log_error("assemble_via_seamless_cut: ops list is empty.")
        return False, "No operations to assemble."

    min_dur_s = 0.5 / eff_fps
    keep_segments = []
    for op in sorted(kept_ops, key=lambda x: int(x["s"])):
        start_s = max(0.0, float(int(op["s"])) / eff_fps)
        end_s = max(0.0, float(int(op["e"])) / eff_fps)
        dur_s = end_s - start_s
        if dur_s >= min_dur_s:
            keep_segments.append((start_s, dur_s))

    if not keep_segments:
        osdoc.log_error("assemble_via_seamless_cut: all segments were cut.")
        return False, "All segments were cut out."

    if _is_cancelled(cancel_cb):
        return False, "Cancelled"

    osdoc.log_info(f"assemble_via_seamless_cut: {len(keep_segments)} segment(s) to stitch into '{output_path}'")
    set_status("Preparing lossless assembly...")
    set_progress(5)

    out_abs = os.path.abspath(output_path)
    out_dir = os.path.dirname(out_abs)
    os.makedirs(out_dir, exist_ok=True)
    if temp_dir:
        os.makedirs(temp_dir, exist_ok=True)
        work_dir = tempfile.mkdtemp(prefix="bw_cut_", dir=temp_dir)
    else:
        work_dir = tempfile.mkdtemp(prefix="bw_cut_", dir=out_dir)

    _, ext = os.path.splitext(source_file)
    out_ext = os.path.splitext(output_path)[1] or ext
    tmp_out = os.path.join(out_dir, f".bw_out_{uuid.uuid4().hex[:8]}{out_ext}")
    segment_files = []
    ff_bin = ffmpeg_cmd or _resolve_ffmpeg_cmd() or "ffmpeg"

    try:
        total_segs = len(keep_segments)
        for idx, (start_s, dur_s) in enumerate(keep_segments):
            if _is_cancelled(cancel_cb):
                return False, "Cancelled"

            seg_path = os.path.join(work_dir, f"seg_{idx:05d}{ext}")
            set_status(f"Cutting segment {idx + 1}/{total_segs}...")
            pct = 10 + int((idx / max(1, total_segs)) * 70)
            set_progress(pct)

            cmd = [
                ff_bin,
                "-nostdin",
                "-y",
                "-ss", f"{start_s:.6f}",
                "-i", source_file,
                "-t", f"{dur_s:.6f}",
                "-map", "0:v?",
                "-map", "0:a?",
                "-c", "copy",
                "-avoid_negative_ts", "make_zero",
                seg_path,
            ]
            cancelled, rc, stderr_txt = _run_subprocess_cancellable(
                cmd, cancel_cb=cancel_cb, capture_stderr=True
            )
            if cancelled:
                return False, "Cancelled"
            if rc != 0 or not os.path.isfile(seg_path) or os.path.getsize(seg_path) == 0:
                osdoc.log_error(f"assemble_via_seamless_cut: segment {idx} failed (rc={rc}): {stderr_txt[-300:]}")
                return False, f"Failed to cut segment {idx + 1}."

            segment_files.append(seg_path)

        if _is_cancelled(cancel_cb):
            return False, "Cancelled"

        set_status("Concatenating cut segments without recompression...")
        set_progress(85)

        concat_list_path = os.path.join(work_dir, "concat_list.txt")
        with open(concat_list_path, "w", encoding="utf-8") as f:
            for seg in segment_files:
                safe_path = seg.replace("'", "'\\''")
                f.write(f"file '{safe_path}'\n")

        concat_cmd = [
            ff_bin,
            "-nostdin",
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", concat_list_path,
            "-c", "copy",
            tmp_out,
        ]
        cancelled, rc, stderr_txt = _run_subprocess_cancellable(
            concat_cmd, cancel_cb=cancel_cb, capture_stderr=True
        )
        if cancelled:
            return False, "Cancelled"
        if rc != 0 or not os.path.isfile(tmp_out) or os.path.getsize(tmp_out) == 0:
            osdoc.log_error(f"assemble_via_seamless_cut: concat failed (rc={rc}): {stderr_txt[-300:]}")
            return False, "Failed to concatenate segments."

        os.replace(tmp_out, out_abs)
        set_status("Lossless assembly completed!")
        set_progress(100)
        osdoc.log_info(f"assemble_via_seamless_cut: SUCCESS -> '{out_abs}' ({os.path.getsize(out_abs)} bytes)")
        return True, out_abs

    except Exception as e:
        import traceback
        osdoc.log_error(f"assemble_via_seamless_cut: unexpected error: {e}\n{traceback.format_exc()}")
        return False, str(e)

    finally:
        _safe_remove(tmp_out)
        shutil.rmtree(work_dir, ignore_errors=True)


def assemble_direct_media(
    clips_info: list,
    ops: list,
    output_path: str,
    fps: float = 24.0,
    width: int = 1920,
    height: int = 1080,
    temp_dir: str = None,
    callback_status=None,
    callback_progress=None,
    ffmpeg_cmd: str = "ffmpeg",
    cancel_cb=None,
) -> tuple[bool, str]:
    """
    Frame-accurate direct media cut & assembly for single or multi-clip queues
    (including mixed FPS, mixed resolutions, silent video-only B-roll, and audio-only
    clips mixed with video).
    Consumes build_standalone_cut_plan() so frame boundaries match all 4 NLE exporters.
    """
    def set_status(msg: str):
        if callback_status:
            callback_status(msg)
        else:
            osdoc.log_info(f"[DirectCut] {msg}")

    def set_progress(val: int):
        if callback_progress:
            callback_progress(max(0, min(100, int(val))))

    if not clips_info:
        return False, "No source clip data provided."

    eff_fps = get_exact_fps(fps)
    plan = build_standalone_cut_plan(clips_info, ops, eff_fps, resolve_timecode=False)
    if not plan["kept_ops"]:
        return False, "No cut operations to export."
    segments = plan["segments"]
    if not segments:
        return False, "No timeline clips matched the kept cut ranges (check source clip durations)."

    # Validate source files before starting FFmpeg work
    for seg in segments:
        src_p = seg["clip"]["path"]
        if not src_p or not os.path.isfile(src_p):
            return False, f"Source media file not found: {src_p}"

    if _is_cancelled(cancel_cb):
        return False, "Cancelled"

    ff_bin = ffmpeg_cmd or _resolve_ffmpeg_cmd() or "ffmpeg"
    any_video = any(seg["clip"]["has_video"] for seg in segments)
    out_abs = os.path.abspath(output_path)
    out_dir = os.path.dirname(out_abs)
    out_ext = os.path.splitext(out_abs)[1].lower()
    os.makedirs(out_dir, exist_ok=True)
    if temp_dir:
        os.makedirs(temp_dir, exist_ok=True)
        work_dir = tempfile.mkdtemp(prefix="bw_cut_", dir=temp_dir)
    else:
        work_dir = tempfile.mkdtemp(prefix="bw_cut_", dir=out_dir)

    tmp_ext = out_ext or (".mp4" if any_video else ".wav")
    tmp_out = os.path.join(out_dir, f".bw_out_{uuid.uuid4().hex[:8]}{tmp_ext}")
    segment_files = []

    try:
        total_segs = len(segments)
        set_status("Preparing direct media export...")
        set_progress(2)

        if not any_video:
            # -- Audio-only project --------------------------------------------
            max_ch = max((seg["clip"]["audio_channels"] for seg in segments if seg["clip"]["has_audio"]), default=1)
            target_ch = 1 if max_ch == 1 else 2

            for idx, seg in enumerate(segments):
                if _is_cancelled(cancel_cb):
                    return False, "Cancelled"
                clip = seg["clip"]
                start_s = max(0.0, float(seg["src_in"]) / eff_fps)
                dur_s = max(1e-3, float(seg["seg_dur"]) / eff_fps)
                seg_path = os.path.join(work_dir, f"seg_{idx:05d}.wav")

                set_status(f"Cutting segment {idx + 1}/{total_segs}...")
                set_progress(5 + int((idx / max(1, total_segs)) * 75))

                if clip["has_audio"]:
                    cmd = [
                        ff_bin, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                        "-ss", f"{start_s:.6f}",
                        "-i", clip["path"],
                        "-t", f"{dur_s:.6f}",
                        "-vn",
                        "-map", "0:a:0",
                        "-af", "apad",
                        "-c:a", "pcm_s24le",
                        "-ar", "48000",
                        "-ac", str(target_ch),
                        seg_path,
                    ]
                else:
                    layout = "mono" if target_ch == 1 else "stereo"
                    cmd = [
                        ff_bin, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-t", f"{dur_s:.6f}",
                        "-i", f"anullsrc=channel_layout={layout}:sample_rate=48000",
                        "-c:a", "pcm_s24le",
                        "-ar", "48000",
                        "-ac", str(target_ch),
                        seg_path,
                    ]

                cancelled, rc, stderr_txt = _run_subprocess_cancellable(
                    cmd, cancel_cb=cancel_cb, capture_stderr=True
                )
                if cancelled:
                    return False, "Cancelled"
                if rc != 0 or not os.path.isfile(seg_path) or os.path.getsize(seg_path) == 0:
                    osdoc.log_error(f"assemble_direct_media (audio) seg {idx} failed (rc={rc}): {stderr_txt[-300:]}")
                    return False, f"Failed to cut segment {idx + 1}."
                segment_files.append(seg_path)

            if _is_cancelled(cancel_cb):
                return False, "Cancelled"

            set_status("Concatenating audio segments...")
            set_progress(85)
            concat_list_path = os.path.join(work_dir, "concat_list.txt")
            with open(concat_list_path, "w", encoding="utf-8") as f:
                for seg_p in segment_files:
                    safe_p = seg_p.replace("'", "'\\''")
                    f.write(f"file '{safe_p}'\n")

            if out_ext in ("", ".wav"):
                a_codec_args = ["-c:a", "copy"]
            elif out_ext == ".mp3":
                a_codec_args = ["-c:a", "libmp3lame", "-b:a", "192k", "-ar", "48000", "-ac", str(target_ch)]
            elif out_ext in (".m4a", ".aac"):
                a_codec_args = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", str(target_ch)]
            elif out_ext == ".flac":
                a_codec_args = ["-c:a", "flac", "-ar", "48000", "-ac", str(target_ch)]
            else:
                a_codec_args = ["-c:a", "pcm_s24le", "-ar", "48000", "-ac", str(target_ch)]

            concat_cmd = [
                ff_bin, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0",
                "-i", concat_list_path,
                *a_codec_args,
                tmp_out,
            ]
        else:
            # -- Video / Mixed-media project -----------------------------------
            target_w = max(2, int(width) & ~1)
            target_h = max(2, int(height) & ~1)
            fps_expr = _fps_rational_expr(eff_fps)
            use_x264 = _has_libx264(ff_bin)
            if use_x264:
                v_codec_args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
            else:
                v_codec_args = ["-c:v", "mpeg4", "-q:v", "3", "-pix_fmt", "yuv420p"]

            vf_norm = (
                f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,"
                f"setsar=1,fps={fps_expr},format=yuv420p"
            )
            a_codec_args = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]

            for idx, seg in enumerate(segments):
                if _is_cancelled(cancel_cb):
                    return False, "Cancelled"
                clip = seg["clip"]
                start_s = max(0.0, float(seg["src_in"]) / eff_fps)
                dur_s = max(1e-3, float(seg["seg_dur"]) / eff_fps)
                seg_path = os.path.join(work_dir, f"seg_{idx:05d}.mp4")

                set_status(f"Cutting segment {idx + 1}/{total_segs}...")
                set_progress(5 + int((idx / max(1, total_segs)) * 75))

                if clip["has_video"] and clip["has_audio"]:
                    cmd = [
                        ff_bin, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                        "-ss", f"{start_s:.6f}",
                        "-i", clip["path"],
                        "-map", "0:v:0",
                        "-map", "0:a:0",
                        "-vf", vf_norm,
                        "-af", "apad",
                        *v_codec_args,
                        *a_codec_args,
                        "-r", fps_expr,
                        "-video_track_timescale", "90000",
                        "-t", f"{dur_s:.6f}",
                        seg_path,
                    ]
                elif clip["has_video"] and not clip["has_audio"]:
                    cmd = [
                        ff_bin, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                        "-ss", f"{start_s:.6f}",
                        "-i", clip["path"],
                        "-f", "lavfi", "-t", f"{dur_s:.6f}",
                        "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                        "-map", "0:v:0",
                        "-map", "1:a:0",
                        "-vf", vf_norm,
                        *v_codec_args,
                        *a_codec_args,
                        "-r", fps_expr,
                        "-video_track_timescale", "90000",
                        "-t", f"{dur_s:.6f}",
                        seg_path,
                    ]
                elif not clip["has_video"] and clip["has_audio"]:
                    cmd = [
                        ff_bin, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-t", f"{dur_s:.6f}",
                        "-i", f"color=c=black:s={target_w}x{target_h}:r={fps_expr}:d={dur_s:.6f}",
                        "-ss", f"{start_s:.6f}",
                        "-i", clip["path"],
                        "-map", "0:v:0",
                        "-map", "1:a:0",
                        "-vf", "setsar=1,format=yuv420p",
                        "-af", "apad",
                        *v_codec_args,
                        *a_codec_args,
                        "-r", fps_expr,
                        "-video_track_timescale", "90000",
                        "-t", f"{dur_s:.6f}",
                        seg_path,
                    ]
                else:
                    cmd = [
                        ff_bin, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-t", f"{dur_s:.6f}",
                        "-i", f"color=c=black:s={target_w}x{target_h}:r={fps_expr}:d={dur_s:.6f}",
                        "-f", "lavfi", "-t", f"{dur_s:.6f}",
                        "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                        "-map", "0:v:0",
                        "-map", "1:a:0",
                        "-vf", "setsar=1,format=yuv420p",
                        *v_codec_args,
                        *a_codec_args,
                        "-r", fps_expr,
                        "-video_track_timescale", "90000",
                        "-t", f"{dur_s:.6f}",
                        seg_path,
                    ]

                cancelled, rc, stderr_txt = _run_subprocess_cancellable(
                    cmd, cancel_cb=cancel_cb, capture_stderr=True
                )
                if cancelled:
                    return False, "Cancelled"
                if rc != 0 or not os.path.isfile(seg_path) or os.path.getsize(seg_path) == 0:
                    osdoc.log_error(f"assemble_direct_media (video) seg {idx} failed (rc={rc}): {stderr_txt[-300:]}")
                    return False, f"Failed to cut segment {idx + 1}."
                segment_files.append(seg_path)

            if _is_cancelled(cancel_cb):
                return False, "Cancelled"

            set_status("Concatenating media segments...")
            set_progress(85)
            concat_list_path = os.path.join(work_dir, "concat_list.txt")
            with open(concat_list_path, "w", encoding="utf-8") as f:
                for seg_p in segment_files:
                    safe_p = seg_p.replace("'", "'\\''")
                    f.write(f"file '{safe_p}'\n")

            concat_cmd = [
                ff_bin, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0",
                "-i", concat_list_path,
                "-c", "copy",
                "-movflags", "+faststart",
                tmp_out,
            ]

        cancelled, rc, stderr_txt = _run_subprocess_cancellable(
            concat_cmd, cancel_cb=cancel_cb, capture_stderr=True
        )
        if cancelled:
            return False, "Cancelled"
        if rc != 0 or not os.path.isfile(tmp_out) or os.path.getsize(tmp_out) == 0:
            osdoc.log_error(f"assemble_direct_media concat failed (rc={rc}): {stderr_txt[-300:]}")
            return False, "Failed to concatenate segments."

        os.replace(tmp_out, out_abs)
        set_status("Direct media export completed!")
        set_progress(100)
        osdoc.log_info(f"assemble_direct_media: SUCCESS -> '{out_abs}' ({os.path.getsize(out_abs)} bytes)")
        return True, out_abs

    except Exception as e:
        import traceback
        osdoc.log_error(f"assemble_direct_media: unexpected error: {e}\n{traceback.format_exc()}")
        return False, str(e)

    finally:
        _safe_remove(tmp_out)
        shutil.rmtree(work_dir, ignore_errors=True)
