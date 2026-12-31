#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: audio_engine.py
ROLE: Core Engine
DESCRIPTION:
Engine managing audio processing and playback.
"""

import os
import sys
import json
import time
import threading
import shutil
import subprocess
import urllib.request
import re
import traceback
import platform
import random
import difflib  # Essential for on-the-fly fuzzy matching

import config
import algorithms
from osdoc import log_info, log_warn, log_error

import tempfile
from config.runtime_data import discover_sibling_installed_dir
from .proxy_presets import (
    CPU_LIBX264_PROXY_ARGS,
    is_hardware_encoder_args,
    probe_fast_video_encoder_args,
    proxy_bbox_for_height,
)
from .frame_math import get_exact_fps, sanitize_exchange_basename
from .preferences import PreferencesMixin
from .audio_extraction import AudioExtractionMixin
from .transcription import (
    TranscriptionMixin,
    ModelDownloadError,
    LowMemoryError,
    TranscriptionRuntimeError,
)

# Cached frozensets for zero-allocation color alias lookups in hot loops (Point 12B)
_VIOLET_FROZEN = frozenset({"violet", "red", "bad"})
_NAVY_FROZEN = frozenset({"navy", "blue", "repeat"})
_OLIVE_FROZEN = frozenset({"olive", "green", "typo"})
_CHOCOLATE_FROZEN = frozenset({"chocolate", "inaudible"})
_BROWN_FROZEN = frozenset({"brown"})
_TAN_FROZEN = frozenset({"tan", "silence_mark", "silence"})
_NORMAL_FROZEN = frozenset({"normal"})
_COLOR_ALIAS_FROZENSETS = {
    "normal": _NORMAL_FROZEN,
    "violet": _VIOLET_FROZEN,
    "red": _VIOLET_FROZEN,
    "bad": _VIOLET_FROZEN,
    "navy": _NAVY_FROZEN,
    "blue": _NAVY_FROZEN,
    "repeat": _NAVY_FROZEN,
    "olive": _OLIVE_FROZEN,
    "green": _OLIVE_FROZEN,
    "typo": _OLIVE_FROZEN,
    "chocolate": _CHOCOLATE_FROZEN,
    "inaudible": _CHOCOLATE_FROZEN,
    "brown": _BROWN_FROZEN,
    "tan": _TAN_FROZEN,
    "silence_mark": _TAN_FROZEN,
    "silence": _TAN_FROZEN,
}


def _normalize_color_aliases_fast(name: str) -> frozenset:
    """Zero-allocation color/status alias lookup returning cached frozensets."""
    s = name if isinstance(name, str) else str(name)
    res = _COLOR_ALIAS_FROZENSETS.get(s)
    if res is not None:
        return res
    sl = s.lower().strip()
    res = _COLOR_ALIAS_FROZENSETS.get(sl)
    if res is not None:
        return res
    if sl.startswith("custom_"):
        c = sl.split("_", 1)[1].lower()
        return frozenset((sl, c))
    return frozenset((sl,))

class PipelineUserError(RuntimeError):
    """Environmental or user-side pipeline failure (not a code crash)."""
    technical = False


class AudioEngine(PreferencesMixin, AudioExtractionMixin, TranscriptionMixin):
    def __init__(self, os_doctor, resolve_handler):
        self.os_doc = os_doctor
        self.resolve_handler = resolve_handler
        self.ffmpeg_cmd = self.os_doc.get_ffmpeg_cmd() or "ffmpeg"
        
        sibling_files_dir = discover_sibling_installed_dir(
            self.os_doc.install_dir, getattr(self.os_doc, "repo_root", "")
        )

        # Determine path to local libs for subprocess injection
        cand_libs = [
            os.path.abspath(os.path.join(self.os_doc.install_dir, "libs")),
            os.path.abspath(os.path.join(os.path.dirname(self.os_doc.install_dir), "libs")),
        ]
        if sibling_files_dir:
            cand_libs.append(os.path.join(sibling_files_dir, "libs"))
        self.libs_dir = cand_libs[0]
        for lb in cand_libs:
            if os.path.isdir(lb):
                self.libs_dir = lb
                break

        if getattr(self.os_doc, 'is_dev', False):
            cand_models = []
            if sibling_files_dir:
                cand_models.append(os.path.join(sibling_files_dir, "models"))
            cand_models.extend([
                os.path.join(os.path.dirname(self.os_doc.install_dir), "models"),
                os.path.join(self.os_doc.app_data_dir, "models"),
            ])
            self.models_dir = os.path.join(self.os_doc.app_data_dir, "models")
        else:
            cand_models = [
                os.path.join(self.os_doc.install_dir, "models"),
                os.path.join(os.path.dirname(self.os_doc.install_dir), "models"),
            ]
            if sibling_files_dir:
                cand_models.append(os.path.join(sibling_files_dir, "models"))
            self.models_dir = cand_models[0]
        for m in cand_models:
            if os.path.isdir(m) and any(e.startswith("models--") for e in os.listdir(m)):
                self.models_dir = m
                break

        try:
            os.makedirs(self.models_dir, exist_ok=True)
        except Exception as e:
            log_error(f"Failed to create models dir: {e}")

        self.current_proxy_video_path = None
        self.current_clips_info = None

    def _get_ffprobe_cmd(self):
        """Returns verified ffprobe binary path if available, else None."""
        os_doc = getattr(self, "os_doc", None)
        if os_doc is not None and hasattr(os_doc, "get_ffprobe_cmd"):
            try:
                cmd = os_doc.get_ffprobe_cmd()
                if isinstance(cmd, str) and cmd:
                    return cmd
                return None
            except Exception:
                pass
        import osdoc as _osdoc
        return _osdoc.get_ffprobe_cmd()

    def _resolve_working_ffmpeg(self) -> str | None:
        """Returns a verified ffmpeg command path/binary or None if missing/broken."""
        os_doc = getattr(self, "os_doc", None)
        if os_doc is not None and hasattr(os_doc, "get_ffmpeg_cmd"):
            try:
                cmd = os_doc.get_ffmpeg_cmd()
                if isinstance(cmd, str) and cmd:
                    self.ffmpeg_cmd = cmd
                    return cmd
                return None
            except Exception:
                pass
        cached = getattr(self, "ffmpeg_cmd", None)
        if isinstance(cached, str) and cached:
            if os.path.exists(cached) or shutil.which(cached):
                return cached
        return None

    def _get_ffmpeg_cmd(self) -> str:
        """Returns verified ffmpeg binary path or 'ffmpeg'."""
        cached = getattr(self, "ffmpeg_cmd", None)
        if isinstance(cached, str) and cached:
            if os.path.exists(cached) or shutil.which(cached):
                return cached
        os_doc = getattr(self, "os_doc", None)
        if os_doc is not None and hasattr(os_doc, "get_ffmpeg_cmd"):
            try:
                cmd = os_doc.get_ffmpeg_cmd()
                if isinstance(cmd, str) and cmd:
                    self.ffmpeg_cmd = cmd
                    return cmd
            except Exception:
                pass
        import osdoc as _osdoc
        return _osdoc.get_ffmpeg_cmd() or "ffmpeg"

    def _get_file_fps(self, file_path: str) -> float:
        """Inspects media file to determine its frame rate via ffprobe or ffmpeg -i fallback, default 24.0."""
        sp_kwargs = self.os_doc.get_subprocess_kwargs() if hasattr(self.os_doc, 'get_subprocess_kwargs') else {}
        ffprobe_bin = self._get_ffprobe_cmd()
        if ffprobe_bin:
            try:
                cmd = [
                    ffprobe_bin, "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=r_frame_rate",
                    "-of", "default=noprint_wrappers=1:nokey=1", file_path
                ]
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace', timeout=3, **sp_kwargs)
                if res.returncode == 0 and res.stdout.strip():
                    val = res.stdout.strip()
                    if "/" in val:
                        num, den = val.split("/", 1)
                        if float(den) > 0:
                            return float(num) / float(den)
                    return float(val)
            except Exception:
                pass

        # Fallback: parse `ffmpeg -i` stderr when ffprobe is unavailable
        try:
            import assembler as _asm
            ffmpeg_bin = self._get_ffmpeg_cmd()
            res = subprocess.run(
                [ffmpeg_bin, "-nostdin", "-i", file_path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8', errors='replace', timeout=10, **sp_kwargs
            )
            parsed = _asm.parse_ffmpeg_probe_stderr(res.stderr or "")
            if parsed.get("has_video") and parsed.get("fps", 0.0) > 0:
                return float(parsed["fps"])
        except Exception:
            pass
        return 24.0

    def probe_media_files(self, file_paths: list) -> list:
        """
        Inspects each media file in the queue to build the sequential clips mapping table:
        duration, timeline offset, frame rate, resolution, stream types, audio channels, and audio stream tags.
        Uses ffprobe JSON when available and falls back to `ffmpeg -i` stderr parsing.
        """
        import assembler as _asm
        clips_info = []
        accum_offset = 0.0
        sp_kwargs = self.os_doc.get_subprocess_kwargs() if hasattr(self.os_doc, 'get_subprocess_kwargs') else {}
        ffprobe_bin = self._get_ffprobe_cmd()
        ffmpeg_bin = self._get_ffmpeg_cmd()

        for idx, fp in enumerate(file_paths):
            if not fp or not os.path.isfile(fp):
                continue
            dur = 0.0
            has_video = False
            fps = 24.0
            width = 1920
            height = 1080
            audio_channels = 0
            audio_streams = []
            probed_ok = False

            if ffprobe_bin:
                try:
                    cmd = [
                        ffprobe_bin, "-v", "error",
                        "-show_entries", "format=duration:format_tags=time_reference,timecode:stream=index,codec_type,codec_name,width,height,r_frame_rate,channels,channel_layout,sample_rate:stream_tags=timecode,title,language",
                        "-of", "json", fp
                    ]
                    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace', timeout=15, **sp_kwargs)
                    if res.returncode == 0 and res.stdout.strip():
                        p_data = json.loads(res.stdout.strip())
                        fmt = p_data.get("format", {})
                        if fmt.get("duration"):
                            dur = max(0.1, float(fmt["duration"]))
                        for s in p_data.get("streams", []):
                            if s.get("codec_type") == "video" and not has_video:
                                has_video = True
                                width = int(s.get("width", 1920))
                                height = int(s.get("height", 1080))
                                rf = s.get("r_frame_rate", "")
                                if "/" in rf:
                                    n, d = rf.split("/", 1)
                                    if float(d) > 0:
                                        fps = get_exact_fps(float(n) / float(d))
                                elif rf.replace(".", "").isdigit():
                                    fps = get_exact_fps(float(rf))
                            elif s.get("codec_type") == "audio":
                                s_ch = max(1, int(s.get("channels", 2)))
                                s_sr = 48000
                                if s.get("sample_rate"):
                                    try:
                                        s_sr = int(s["sample_rate"])
                                    except Exception:
                                        pass
                                s_tags = s.get("tags") or {}
                                audio_streams.append({
                                    "stream_index": len(audio_streams),
                                    "ffprobe_index": s.get("index"),
                                    "channels": s_ch,
                                    "sample_rate": s_sr,
                                    "channel_layout": s.get("channel_layout") or "",
                                    "codec_name": s.get("codec_name") or "",
                                    "title": str(s_tags.get("title") or "").strip(),
                                    "language": str(s_tags.get("language") or "").strip(),
                                })
                        if audio_streams:
                            audio_channels = sum(st["channels"] for st in audio_streams)
                        if dur > 0.0:
                            probed_ok = True
                except Exception:
                    pass

            if not probed_ok:
                try:
                    res = subprocess.run(
                        [ffmpeg_bin, "-nostdin", "-i", fp],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, encoding='utf-8', errors='replace', timeout=15, **sp_kwargs
                    )
                    parsed = _asm.parse_ffmpeg_probe_stderr(res.stderr or "")
                    if parsed.get("duration", 0.0) > 0.0:
                        dur = max(0.1, float(parsed["duration"]))
                    if parsed.get("has_video"):
                        has_video = True
                        width = int(parsed.get("width", 1920))
                        height = int(parsed.get("height", 1080))
                        fps = float(parsed.get("fps", 24.0) or 24.0)
                    if parsed.get("audio_streams"):
                        audio_streams = list(parsed["audio_streams"])
                        audio_channels = max(1, int(parsed.get("audio_channels", 2)))
                    if dur > 0.0 or has_video or audio_streams:
                        probed_ok = True
                except Exception:
                    pass

            if dur <= 0.0 and fp.lower().endswith(".wav"):
                try:
                    import wave
                    with wave.open(fp, "rb") as wf:
                        fr = wf.getframerate()
                        nf = wf.getnframes()
                        if fr > 0 and nf > 0:
                            dur = max(0.1, float(nf) / float(fr))
                            if not audio_streams:
                                ch = max(1, int(wf.getnchannels()))
                                audio_channels = ch
                                audio_streams = [{
                                    "stream_index": 0,
                                    "ffprobe_index": 0,
                                    "channels": ch,
                                    "sample_rate": fr,
                                    "channel_layout": "mono" if ch == 1 else ("stereo" if ch == 2 else f"{ch}ch"),
                                    "codec_name": "pcm_s16le",
                                    "title": "",
                                    "language": "",
                                }]
                            probed_ok = True
                except Exception:
                    pass

            has_audio = bool(audio_streams) if probed_ok else True
            clips_info.append({
                "index": idx,
                "path": os.path.abspath(fp),
                "duration": dur,
                "offset": accum_offset,
                "has_video": has_video,
                "has_audio": has_audio,
                "fps": fps,
                "width": width,
                "height": height,
                "audio_channels": audio_channels if audio_streams else (0 if probed_ok else 2),
                "audio_streams": audio_streams,
            })
            accum_offset += dur

        return clips_info

    def heal_clips_info(
        self,
        clips_info: list = None,
        words_data: list = None,
        source_files: list = None,
        prefs: dict = None,
    ) -> list:
        """
        Repairs missing or damaged clips_info (e.g. legacy .bws files saved with duration=0.0):
        1) If clips_info is empty, probes existing source_files (or builds fallback entries).
        2) For any clip with duration <= 0.0, re-probes existing disk files via probe_media_files().
        3) If a file was moved/missing, falls back to meta_audio_duration / audio_duration_s / max word['end']
           and recomputes sequential clip offsets.
        """
        import copy as _copy
        clips = [_copy.deepcopy(c) for c in (clips_info or []) if isinstance(c, dict)]

        if not clips and source_files:
            existing = [p for p in source_files if p and os.path.isfile(p)]
            if existing:
                clips = self.probe_media_files(existing)
            else:
                video_exts = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".mxf"}
                for idx, p in enumerate(source_files):
                    if not p:
                        continue
                    ext = os.path.splitext(str(p))[1].lower()
                    clips.append({
                        "index": idx,
                        "path": str(p),
                        "duration": 0.0,
                        "offset": 0.0,
                        "has_video": ext in video_exts,
                        "has_audio": True,
                        "fps": 24.0,
                        "width": 1920,
                        "height": 1080,
                        "audio_channels": 2,
                        "audio_streams": [],
                    })

        if not clips:
            return []

        # Re-probe any clip with non-positive duration whose source file still exists on disk
        for c in clips:
            try:
                cur_dur = float(c.get("duration") or 0.0)
            except (TypeError, ValueError):
                cur_dur = 0.0
            if cur_dur <= 0.0:
                fp = c.get("path") or ""
                if fp and os.path.isfile(fp):
                    probed = self.probe_media_files([fp])
                    if probed and float(probed[0].get("duration") or 0.0) > 0.0:
                        for k in ("duration", "has_video", "has_audio", "fps", "width", "height", "audio_channels", "audio_streams"):
                            c[k] = probed[0][k]

        # Fallback duration from project metadata / word timestamps if any clip still has duration <= 0.0
        broken_indices = []
        valid_sum = 0.0
        for idx, c in enumerate(clips):
            try:
                d = float(c.get("duration") or 0.0)
            except (TypeError, ValueError):
                d = 0.0
            if d <= 0.0:
                broken_indices.append(idx)
            else:
                valid_sum += d

        if broken_indices:
            meta_dur = 0.0
            if words_data and isinstance(words_data[0], dict):
                try:
                    meta_dur = float(words_data[0].get("meta_audio_duration") or 0.0)
                except (TypeError, ValueError):
                    meta_dur = 0.0
            pref_dur = 0.0
            if prefs and isinstance(prefs, dict):
                try:
                    pref_dur = float(prefs.get("audio_duration_s") or 0.0)
                except (TypeError, ValueError):
                    pref_dur = 0.0
            word_dur = 0.0
            for w in (words_data or []):
                if isinstance(w, dict):
                    try:
                        we = float(w.get("end") or 0.0)
                        if we > word_dur:
                            word_dur = we
                    except (TypeError, ValueError):
                        pass

            fallback_total = max(meta_dur, pref_dur, word_dur)
            if fallback_total > 0.0:
                rem = max(0.1, fallback_total - valid_sum) if valid_sum < fallback_total else 0.1
                per_clip = max(0.1, rem / len(broken_indices))
                for b_idx in broken_indices:
                    clips[b_idx]["duration"] = per_clip

        accum_offset = 0.0
        for idx, c in enumerate(clips):
            c["index"] = idx
            c["offset"] = accum_offset
            try:
                d = max(0.0, float(c.get("duration") or 0.0))
            except (TypeError, ValueError):
                d = 0.0
            accum_offset += d

        return clips

    @staticmethod
    def _escape_ffmpeg_concat_path(path: str) -> str:
        """Cross-platform FFmpeg concat demuxer path escaping (safe for Windows backslashes, spaces, Unicode, and apostrophes)."""
        # Forward slashes work reliably in FFmpeg concat lists on Windows, macOS, and Linux.
        fwd = os.path.abspath(path).replace("\\", "/")
        return fwd.replace("'", "'\\''")

    def _build_clip_audio_extract_cmd(self, clip: dict, out_wav: str, stream_spec=0) -> list:
        """
        Builds FFmpeg command to extract 48 kHz mono 16-bit PCM WAV from a single clip.
        Supports:
          - silent clip (`has_audio is False`): synthesizes exact-duration digital silence (Decision 4A)
          - single stream index (`0`, `1`, ...): `-map 0:a:{idx}` (Decision 3A)
          - `"all"` on multi-stream files: `amix` across all audio streams
        """
        streams = clip.get("audio_streams") or []
        has_audio = clip.get("has_audio", True)
        if has_audio is False or (isinstance(streams, list) and len(streams) == 0 and clip.get("has_video") and clip.get("audio_channels", 1) == 0):
            dur_s = max(0.1, float(clip.get("duration") or 0.1))
            return [
                self.ffmpeg_cmd, "-y", "-nostdin",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
                "-t", f"{dur_s:.6f}",
                "-ar", "48000", "-ac", "1",
                "-c:a", "pcm_s16le",
                out_wav,
            ]

        n_streams = len(streams)
        if str(stream_spec).strip().lower() == "all" and n_streams >= 2:
            inputs_lbl = "".join(f"[0:a:{i}]" for i in range(n_streams))
            fc = f"{inputs_lbl}amix=inputs={n_streams}:duration=longest:normalize=0[aout]"
            return [
                self.ffmpeg_cmd, "-y", "-nostdin",
                "-threads", "0",
                "-i", clip["path"],
                "-vn",
                "-filter_complex", fc,
                "-map", "[aout]",
                "-ar", "48000", "-ac", "1",
                "-c:a", "pcm_s16le",
                out_wav,
            ]

        try:
            s_idx = int(stream_spec)
        except (TypeError, ValueError):
            s_idx = 0
        if n_streams > 0:
            s_idx = max(0, min(s_idx, n_streams - 1))
        else:
            s_idx = max(0, s_idx)

        return [
            self.ffmpeg_cmd, "-y", "-nostdin",
            "-threads", "0",
            "-i", clip["path"],
            "-vn", "-map", f"0:a:{s_idx}",
            "-ar", "48000", "-ac", "1",
            "-c:a", "pcm_s16le",
            out_wav,
        ]

    def extract_and_concat_source_audio(
        self,
        clips_info: list,
        output_wav: str,
        callback_status=None,
        progress_callback=None,
        audio_stream_selection: dict = None,
    ) -> bool:
        """
        Extracts high-fidelity 48kHz 16-bit mono WAV and concatenates all clips seamlessly
        into a single unified audio file for ASR v2, playback preview, and P10/P85 silence detection.
        - Decision 3A: Honors per-file `audio_stream_selection` (`0`, `1`, ..., or `"all"`).
        - Decision 4A: Fails cleanly with `err_no_audio_track` when ALL clips lack audio;
          synthesizes exact-duration silence for silent B-roll clips in a mixed multi-clip queue.
        - Emits live monotonic progress via `-progress pipe:1` and aborts immediately on cancel.
        """
        if not clips_info:
            return False

        # Decision 4A: check if every single clip in the queue is confirmed audio-less
        any_has_audio = any(c.get("has_audio", True) for c in clips_info)
        if not any_has_audio:
            err_msg = self.txt(
                "err_no_audio_track",
                "The selected file does not contain an audio track.",
            )
            self.last_pipeline_error = (PipelineUserError(err_msg), "")
            log_error("[AudioExtract] All selected media files have no audio stream.")
            return False

        sel_map = audio_stream_selection if isinstance(audio_stream_selection, dict) else {}

        def _sel_for_clip(clip_dict):
            p = clip_dict.get("path") or ""
            if p in sel_map:
                return sel_map[p]
            abs_p = os.path.abspath(p) if p else ""
            if abs_p in sel_map:
                return sel_map[abs_p]
            return 0

        sp_kwargs = self.os_doc.get_subprocess_kwargs() if hasattr(self.os_doc, 'get_subprocess_kwargs') else {}
        is_cancel = getattr(self, "_is_analysis_cancelled", None)

        if len(clips_info) == 1:
            clip0 = clips_info[0]
            dur0 = max(0.1, float(clip0.get("duration") or 0.0))
            cmd = self._build_clip_audio_extract_cmd(clip0, output_wav, stream_spec=_sel_for_clip(clip0))
            ok_ff, err_tail = self._run_ffmpeg_with_progress(
                cmd,
                expected_dur_s=dur0,
                progress_callback=progress_callback,
                is_cancelled_cb=is_cancel,
                pct_start=12.0,
                pct_end=40.0,
            )
            if not ok_ff:
                if err_tail == "cancelled":
                    try:
                        if os.path.exists(output_wav):
                            os.remove(output_wav)
                    except Exception:
                        pass
                    return False
                if "matches no streams" in err_tail.lower() or "does not contain any stream" in err_tail.lower():
                    err_msg = self.txt(
                        "err_no_audio_track",
                        "The selected file does not contain an audio track.",
                    )
                    self.last_pipeline_error = (PipelineUserError(err_msg), "")
                log_error(f"extract_and_concat_source_audio: FFmpeg failed: {err_tail[-300:]}")
                return False
            return os.path.isfile(output_wav) and os.path.getsize(output_wav) > 0

        temp_dir = os.path.dirname(output_wav)
        part_wavs = []
        concat_txt = os.path.join(temp_dir, f"concat_audio_{os.getpid()}_{int(time.time())}.txt")
        clip_durs = [max(0.1, float(c.get("duration") or 0.1)) for c in clips_info]
        total_dur_s = max(0.1, sum(clip_durs))
        done_dur_s = 0.0
        try:
            for idx, clip in enumerate(clips_info):
                if callable(is_cancel) and is_cancel():
                    return False
                if callback_status:
                    callback_status(self.txt("status_extracting_audio", idx=idx+1, total=len(clips_info)))
                if clip.get("has_audio", True) is False:
                    log_info(
                        f"[AudioExtract] Clip {idx+1}/{len(clips_info)} ('{os.path.basename(clip.get('path', ''))}') "
                        f"has no audio stream; inserting {clip_durs[idx]:.2f}s digital silence to preserve queue sync."
                    )
                part_path = os.path.join(temp_dir, f"tmp_part_{idx}_{os.getpid()}_{int(time.time())}.wav")
                cmd = self._build_clip_audio_extract_cmd(clip, part_path, stream_spec=_sel_for_clip(clip))
                p_start = 12.0 + (done_dur_s / total_dur_s) * 24.0
                p_end = 12.0 + ((done_dur_s + clip_durs[idx]) / total_dur_s) * 24.0
                ok_part, err_tail = self._run_ffmpeg_with_progress(
                    cmd,
                    expected_dur_s=clip_durs[idx],
                    progress_callback=progress_callback,
                    is_cancelled_cb=is_cancel,
                    pct_start=p_start,
                    pct_end=p_end,
                )
                if not ok_part or not os.path.isfile(part_path) or os.path.getsize(part_path) == 0:
                    if err_tail != "cancelled":
                        log_error(f"Failed to extract audio part for {clip['path']}: {err_tail[-300:]}")
                    return False
                part_wavs.append(part_path)
                done_dur_s += clip_durs[idx]

            if callable(is_cancel) and is_cancel():
                return False

            with open(concat_txt, "w", encoding="utf-8") as f:
                for pw in part_wavs:
                    safe_p = self._escape_ffmpeg_concat_path(pw)
                    f.write(f"file '{safe_p}'\n")

            if callback_status:
                callback_status(self.txt("status_combining_audio"))

            cmd_c = [
                self.ffmpeg_cmd, "-y", "-nostdin",
                "-f", "concat", "-safe", "0",
                "-i", concat_txt,
                "-c", "copy",
                output_wav
            ]
            # INVARIANT: Always decode FFmpeg stderr as UTF-8 with replacement (#016 Windows cp1252 crash).
            res_c = subprocess.run(cmd_c, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', **sp_kwargs)
            if progress_callback and res_c.returncode == 0:
                try:
                    progress_callback(40)
                except Exception:
                    pass
            return res_c.returncode == 0 and os.path.isfile(output_wav) and os.path.getsize(output_wav) > 0
        finally:
            for pw in part_wavs:
                try: os.remove(pw)
                except Exception: pass
            try: os.remove(concat_txt)
            except Exception: pass

    def _get_fast_video_encoder_args(self) -> list:
        """Determines best hardware-accelerated H.264 encoder args for ultra-fast proxy generation."""
        if hasattr(self, "_cached_video_encoder_args") and self._cached_video_encoder_args:
            return list(self._cached_video_encoder_args)

        sp_kwargs = self.os_doc.get_subprocess_kwargs() if hasattr(self.os_doc, 'get_subprocess_kwargs') else {}
        self._cached_video_encoder_args = probe_fast_video_encoder_args(
            self.ffmpeg_cmd,
            sp_kwargs=sp_kwargs,
            timeout_s=8.0,
            platform_name=platform.system(),
        )
        return list(self._cached_video_encoder_args)

    @staticmethod
    def _proxy_bbox_for_height(target_height: int) -> tuple[int, int]:
        """Maps requested proxy height (360/480/720/1080) to even 16:9 bounding box (w, h)."""
        return proxy_bbox_for_height(target_height)

    @staticmethod
    def _parse_ffmpeg_out_time_seconds(line: str) -> float | None:
        """Parses FFmpeg `-progress pipe:1` time lines (`out_time_us`, `out_time_ms`, `out_time`)."""
        if not line or "=" not in line:
            return None
        key, val = line.strip().split("=", 1)
        val = val.strip()
        if val in ("", "N/A"):
            return None
        try:
            if key == "out_time_us":
                return max(0.0, float(val) / 1_000_000.0)
            if key == "out_time_ms":
                # FFmpeg traditionally prints out_time_ms in microseconds despite the name
                return max(0.0, float(val) / 1_000_000.0)
            if key == "out_time" and ":" in val:
                hh, mm, ss = val.split(":", 2)
                return max(0.0, int(hh) * 3600.0 + int(mm) * 60.0 + float(ss))
        except Exception:
            return None
        return None

    def generate_preview_proxy(
        self,
        clips_info: list,
        output_proxy_mp4: str,
        target_fps=30.0,
        callback_status=None,
        is_cancelled_cb=None,
        target_height: int = 360,
        allow_single_clip: bool = False,
        progress_callback=None,
    ) -> bool:
        """
        Generates an ultra-fast, lightweight H.264 preview proxy (default 360p) with short GOP
        for stutter-free playback and scrubbing in QMediaPlayer.
        Emits one unified monotonic 0-100% progress curve across all clips and supports
        immediate FFmpeg termination + partial file cleanup on cancel.
        """
        if not clips_info:
            return False
        if not any(c.get("has_video") for c in clips_info):
            return False

        # Single <=1080p video clip does not need proxy re-encoding unless explicitly requested (e.g. >1080p)
        if len(clips_info) == 1 and clips_info[0].get("has_video") and not allow_single_clip:
            return False

        box_w, box_h = self._proxy_bbox_for_height(target_height)
        sp_kwargs = self.os_doc.get_subprocess_kwargs() if hasattr(self.os_doc, 'get_subprocess_kwargs') else {}
        temp_dir = os.path.dirname(os.path.abspath(output_proxy_mp4))
        os.makedirs(temp_dir, exist_ok=True)
        part_proxies = []
        concat_txt = os.path.join(temp_dir, f"concat_proxy_{os.getpid()}_{time.time_ns()}.txt")
        v_enc_args = list(self._get_fast_video_encoder_args())
        if "-pix_fmt" not in v_enc_args:
            v_enc_args = ["-pix_fmt", "yuv420p"] + v_enc_args

        clip_durations = [max(0.1, float(c.get("duration") or 0.0)) for c in clips_info]
        total_dur_s = max(0.1, sum(clip_durations))
        elapsed_before_s = 0.0
        last_pct = -1

        def _emit_pct(raw_pct: int):
            nonlocal last_pct
            clamped = max(0, min(100, int(raw_pct)))
            if clamped > last_pct:
                last_pct = clamped
                if progress_callback:
                    try:
                        progress_callback(clamped)
                    except Exception:
                        pass

        def _remove_output_if_exists():
            if output_proxy_mp4 and os.path.exists(output_proxy_mp4):
                try:
                    os.remove(output_proxy_mp4)
                except Exception:
                    pass

        try:
            for idx, clip in enumerate(clips_info):
                if is_cancelled_cb and is_cancelled_cb():
                    _remove_output_if_exists()
                    return False
                if callback_status:
                    callback_status(self.txt("status_generating_proxy_bg"))

                clip_dur_s = clip_durations[idx]
                part_path = os.path.join(temp_dir, f"tmp_proxy_part_{idx}_{os.getpid()}_{time.time_ns()}.mp4")
                part_ok = False
                rc = -1
                # INVARIANT (Point 14): If a hardware encoder fails at runtime (e.g. driver limit,
                # unsupported pixel format or resolution), permanently downgrade to CPU libx264 for
                # the session and retry this clip once cleanly.
                for _attempt in range(2):
                    if clip.get("has_video"):
                        cmd = [
                            self.ffmpeg_cmd, "-y", "-nostdin",
                            "-progress", "pipe:1",
                            "-threads", "0",
                            "-i", clip["path"],
                            "-sws_flags", "fast_bilinear",
                            "-vf", f"scale={box_w}:{box_h}:force_original_aspect_ratio=decrease,pad={box_w}:{box_h}:(ow-iw)/2:(oh-ih)/2,setsar=1",
                            "-r", str(target_fps),
                        ] + v_enc_args + [
                            "-c:a", "aac", "-b:a", "64k", "-ar", "48000", "-ac", "1",
                            part_path
                        ]
                    else:
                        cmd = [
                            self.ffmpeg_cmd, "-y", "-nostdin",
                            "-progress", "pipe:1",
                            "-threads", "0",
                            "-f", "lavfi", "-i", f"color=c=black:s={box_w}x{box_h}:r={target_fps}:d={clip_dur_s}",
                            "-i", clip["path"],
                            "-map", "0:v:0", "-map", "1:a:0",
                        ] + v_enc_args + [
                            "-c:a", "aac", "-b:a", "64k", "-ar", "48000", "-ac", "1",
                            "-shortest",
                            part_path
                        ]

                    proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        bufsize=1,
                        encoding='utf-8',
                        errors='replace',
                        **sp_kwargs,
                    )
                    cancelled = False
                    rc = -1
                    try:
                        if proc.stdout is not None:
                            # Line-buffered readline() avoids Python's 8 KB block buffer so FFmpeg
                            # `-progress pipe:1` updates stream smoothly every ~0.25-0.5s instead of 10s jumps.
                            line_iter = iter(proc.stdout.readline, "") if hasattr(proc.stdout, "readline") else proc.stdout
                            for raw_line in line_iter:
                                if is_cancelled_cb and is_cancelled_cb():
                                    cancelled = True
                                    break
                                out_t = self._parse_ffmpeg_out_time_seconds(raw_line)
                                if out_t is not None:
                                    clip_done = min(clip_dur_s, out_t)
                                    frac = (elapsed_before_s + clip_done) / total_dur_s
                                    _emit_pct(int(min(98.0, max(0.0, frac * 98.0))))
                        # INVARIANT (Point 14): Never block in proc.wait() before terminating
                        # a cancelled FFmpeg process; terminate immediately in finally.
                        if not cancelled and not (is_cancelled_cb and is_cancelled_cb()):
                            rc = proc.wait()
                        else:
                            cancelled = True
                    finally:
                        if proc.stdout is not None:
                            try:
                                proc.stdout.close()
                            except Exception:
                                pass
                        if cancelled or (is_cancelled_cb and is_cancelled_cb()):
                            try:
                                if proc.poll() is None:
                                    proc.terminate()
                                    try:
                                        proc.wait(timeout=1.0)
                                    except Exception:
                                        proc.kill()
                                        proc.wait()
                            except Exception:
                                pass
                            try:
                                if os.path.exists(part_path):
                                    os.remove(part_path)
                            except Exception:
                                pass
                            _remove_output_if_exists()
                            return False

                    if rc == 0 and os.path.isfile(part_path) and os.path.getsize(part_path) > 0:
                        part_ok = True
                        break

                    try:
                        if os.path.exists(part_path):
                            os.remove(part_path)
                    except Exception:
                        pass

                    if _attempt == 0 and is_hardware_encoder_args(v_enc_args):
                        log_warn(f"Proxy HW encoder failed for part {idx} (rc={rc}); falling back to CPU libx264.")
                        v_enc_args = list(CPU_LIBX264_PROXY_ARGS)
                        self._cached_video_encoder_args = list(CPU_LIBX264_PROXY_ARGS)
                        continue
                    break

                if part_ok:
                    part_proxies.append(part_path)
                    elapsed_before_s += clip_dur_s
                    _emit_pct(int(min(98.0, (elapsed_before_s / total_dur_s) * 98.0)))
                else:
                    log_error(f"Proxy generation failed for part {idx}: rc={rc}")
                    _remove_output_if_exists()
                    return False

            if is_cancelled_cb and is_cancelled_cb():
                _remove_output_if_exists()
                return False

            if len(part_proxies) == 1:
                os.replace(part_proxies[0], output_proxy_mp4)
                part_proxies.clear()
                _emit_pct(100)
                return True

            with open(concat_txt, "w", encoding="utf-8") as f:
                for pp in part_proxies:
                    safe_p = self._escape_ffmpeg_concat_path(pp)
                    f.write(f"file '{safe_p}'\n")

            _emit_pct(99)
            cmd_c = [
                self.ffmpeg_cmd, "-y", "-nostdin",
                "-f", "concat", "-safe", "0",
                "-i", concat_txt,
                "-c", "copy",
                output_proxy_mp4
            ]
            res_c = subprocess.run(cmd_c, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', **sp_kwargs)
            ok = res_c.returncode == 0 and os.path.isfile(output_proxy_mp4) and os.path.getsize(output_proxy_mp4) > 0
            if ok:
                _emit_pct(100)
            else:
                _remove_output_if_exists()
            return ok
        finally:
            for pp in part_proxies:
                try: os.remove(pp)
                except Exception: pass
            try: os.remove(concat_txt)
            except Exception: pass

    def mux_audio_into_proxy(
        self,
        proxy_video_path: str,
        audio_wav_path: str,
        target_height: int = 360,
        is_cancelled_cb=None,
    ) -> str | None:
        """
        Muxes an already-extracted timeline WAV into a video-only Resolve proxy clip.
        Uses fast FFmpeg video stream-copy (-c:v copy) when Resolve already produced a
        lightweight H.264 MP4, and automatically transcodes to a target_height H.264 MP4
        when Resolve produced a Linux-Free MOV/DNxHR/MJPEG clip (removing the raw clip).
        Returns the final playable .mp4 path on success, or None on failure/cancel.
        """
        if not proxy_video_path or not os.path.isfile(proxy_video_path):
            return None
        if not audio_wav_path or not os.path.isfile(audio_wav_path):
            return None
        if is_cancelled_cb and is_cancelled_cb():
            return None

        ffmpeg_cmd = getattr(self, "ffmpeg_cmd", None) or "ffmpeg"
        sp_kwargs = self.os_doc.get_subprocess_kwargs() if hasattr(self.os_doc, "get_subprocess_kwargs") else {}
        _, box_h = self._proxy_bbox_for_height(target_height)

        base_no_ext, ext = os.path.splitext(proxy_video_path)
        final_mp4 = proxy_video_path if ext.lower() == ".mp4" else f"{base_no_ext}.mp4"
        tmp_muxed = f"{base_no_ext}.muxing.mp4"

        def _cleanup_tmp():
            if os.path.isfile(tmp_muxed):
                try:
                    os.remove(tmp_muxed)
                except Exception:
                    pass

        def _run_ffmpeg(cmd: list):
            """Runs FFmpeg with -nostdin/stdin=DEVNULL; polls Popen when cancellable."""
            if is_cancelled_cb is None:
                res = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    **sp_kwargs,
                )
                return res.returncode, (res.stderr or ""), False

            if is_cancelled_cb():
                return -1, "", True

            with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as err_f:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=err_f,
                    **sp_kwargs,
                )
                try:
                    while True:
                        rc = proc.poll()
                        if rc is not None:
                            err_f.seek(0)
                            return rc, err_f.read(), False
                        if is_cancelled_cb():
                            return -1, "", True
                        time.sleep(0.05)
                finally:
                    # INVARIANT (Point 14): Guarantee FFmpeg subprocess cleanup on cancel or exception.
                    try:
                        if proc.poll() is None:
                            proc.terminate()
                            try:
                                proc.wait(timeout=1.0)
                            except Exception:
                                proc.kill()
                                proc.wait(timeout=2.0)
                    except Exception:
                        pass

        try:
            # INVARIANT (Point 14 / Sec. 13): Always pass -nostdin and stdin=DEVNULL to FFmpeg.
            # Fast path: Resolve already rendered an MP4 (H.264 on Win/Mac/Studio)
            if ext.lower() == ".mp4":
                cmd_copy = [
                    ffmpeg_cmd, "-y", "-nostdin",
                    "-i", proxy_video_path,
                    "-i", audio_wav_path,
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
                    "-shortest",
                    "-movflags", "+faststart",
                    tmp_muxed,
                ]
                rc, _, cancelled = _run_ffmpeg(cmd_copy)
                if cancelled:
                    _cleanup_tmp()
                    return None
                if rc == 0 and os.path.isfile(tmp_muxed) and os.path.getsize(tmp_muxed) > 0:
                    os.replace(tmp_muxed, final_mp4)
                    return final_mp4
                _cleanup_tmp()

            # Universal fallback (Linux Free QuickTime DNxHR/MJPEG/MPEG4 or incompatible codec):
            # Transcode swiftly to lightweight target_height H.264 MP4 so QtMultimedia plays smoothly everywhere.
            cmd_transcode = [
                ffmpeg_cmd, "-y", "-nostdin",
                "-i", proxy_video_path,
                "-i", audio_wav_path,
                "-map", "0:v:0", "-map", "1:a:0",
                "-vf", f"scale=-2:{box_h}:flags=fast_bilinear",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
                "-shortest",
                "-movflags", "+faststart",
                tmp_muxed,
            ]
            rc2, err2, cancelled2 = _run_ffmpeg(cmd_transcode)
            if cancelled2:
                _cleanup_tmp()
                return None
            if rc2 == 0 and os.path.isfile(tmp_muxed) and os.path.getsize(tmp_muxed) > 0:
                os.replace(tmp_muxed, final_mp4)
                if os.path.abspath(proxy_video_path) != os.path.abspath(final_mp4):
                    try:
                        os.remove(proxy_video_path)
                    except Exception:
                        pass
                return final_mp4

            log_error(f"mux_audio_into_proxy failed: {err2[-300:] if err2 else 'unknown'}")
            return None
        except Exception as e:
            log_error(f"mux_audio_into_proxy exception: {e}")
            return None
        finally:
            _cleanup_tmp()

    # ==========================================

    # ==========================================
    # TELEMETRY (POSTHOG)
    # ==========================================

    # ==========================================
    # 0. SMART COMPUTE DETECTION
    # ==========================================

    # ==========================================
    # 1. EXTERNAL PROCESS MANAGEMENT (FASTER-WHISPER)
    # ==========================================

    # ==========================================
    # 2. AUDIO PROCESSING (FFMPEG)
    # ==========================================

    # ==========================================
    # 2.5 HELPER: ENFORCE HALLUCINATION STATUS
    # ==========================================
    
    def _enforce_hallucination_status(self, words_data):
        """
        Restores automatic 'bad' status on AI hallucination loops after Standalone/Compare
        resets, while respecting any explicit user override (Gumka 'normal', manual color,
        or Clear All overlay suppression).
        """
        # INVARIANT (Point 8, Decision 4A): Hallucinations are AUTO ('algo_status'='bad'),
        # never fake manual marks. If the user erased or painted a hallucination, keep their choice.
        for w in (words_data or []):
            if not isinstance(w, dict) or not w.get('_is_hallucination'):
                continue
            if w.get('manual_status') is not None or w.get('overlay_suppressed', False):
                continue
            w['status'] = 'bad'
            w['selected'] = True
            w['is_auto'] = True
            w['algo_status'] = 'bad'
        return words_data

    # ==========================================
    # 3. MAIN ANALYSIS PIPELINE
    # ==========================================

    def _get_ffmpeg_missing_error_text(self) -> str:
        """Returns OS-specific localized missing-FFmpeg user guidance (Decision 5A)."""
        key = "err_ffmpeg_missing"
        if hasattr(self.os_doc, "get_ffmpeg_missing_i18n_key"):
            try:
                key = self.os_doc.get_ffmpeg_missing_i18n_key()
            except Exception:
                key = "err_ffmpeg_missing"
        fallback = self.txt(
            "err_ffmpeg_missing",
            "FFmpeg could not be started or was not found on this system. "
            "Please install FFmpeg (e.g. via your system package manager on Linux) "
            "or re-run the BadWords Setup Installer to repair bin/ffmpeg.",
        )
        return self.txt(key, fallback)

    def run_fast_silence_pipeline(self, settings, callback_status=None, callback_progress=None, callback_chunk=None, **kwargs):
        """
        Fast Silence Cut: extract/render audio and run the dedicated P10/P85 silence track
        (highpass 80 Hz -> 20 ms RMS -> P10/P85 auto-threshold + hysteresis + optional Silero VAD)
        without modifying the raw WAV used for playback.
        """
        def update_status(msg):
            if callback_status: callback_status(msg)
        def update_progress(val):
            if callback_progress: callback_progress(val)

        wav_path = None

        try:
            saved_prefs = self.os_doc.get_all_prefs() or {}
            import math as _math
            def _clamp_param(val, default_v, lo, hi):
                try:
                    fv = float(val)
                except (TypeError, ValueError):
                    return float(default_v)
                if not _math.isfinite(fv):
                    return float(default_v)
                return max(float(lo), min(float(hi), fv))
            # INVARIANT (Point 11): Defensively clamp Fast Silence parameters without altering words_data[0] contract.
            threshold_db = _clamp_param(settings.get('threshold_db', saved_prefs.get('silence_threshold_db', -42.0)), -42.0, -90.0, 0.0)
            padding_s    = _clamp_param(settings.get('padding_s', saved_prefs.get('ui_spin_pad', 0.05)), 0.05, 0.0, 2.0)
            auto_thresh  = bool(settings.get('silence_auto_threshold', saved_prefs.get('silence_auto_threshold', True)))
            use_vad      = bool(settings.get('silence_vad_guard', saved_prefs.get('silence_vad_guard', True)))
            audio_stream_selection = settings.get('audio_stream_selection')

            unique_id = f"BW_FSC_{os.getpid()}_{int(time.time())}_{random.randint(1000, 9999)}"
            update_status(self.txt("status_render"))
            update_progress(10)

            source_file = settings.get('source_file')
            source_files = settings.get('source_files')
            if not source_files and source_file:
                source_files = [source_file]

            from osdoc import get_resolve_exchange_temp_dir
            temp_dir = self.os_doc.get_temp_folder() if source_files else get_resolve_exchange_temp_dir(self.os_doc, self.resolve_handler)
            os.makedirs(temp_dir, exist_ok=True)

            clips_info = None
            proxy_video_path = None
            wav_path = None

            if not self._resolve_working_ffmpeg():
                err_msg = self._get_ffmpeg_missing_error_text()
                self.last_pipeline_error = (PipelineUserError(err_msg), "")
                log_error(f"[FastSilence] {err_msg}")
                return None, None

            if source_files:
                log_info(f"[FastSilence] Using standalone source files ({len(source_files)}): {source_files}")
                clips_info = self.probe_media_files(source_files)
                if not clips_info:
                    err_msg = self.txt(
                        "err_no_valid_media_clips",
                        "No valid media files could be read from the selected queue.",
                    )
                    self.last_pipeline_error = (PipelineUserError(err_msg), "")
                    log_error("[FastSilence] No valid clips found in queue.")
                    return None, None

                self.current_clips_info = clips_info
                update_status(self.txt("status_extracting_source"))
                update_progress(12)
                wav_path = os.path.join(temp_dir, f"{unique_id}_source.wav")
                try:
                    ok_audio = self.extract_and_concat_source_audio(
                        clips_info,
                        wav_path,
                        callback_status=update_status,
                        progress_callback=update_progress,
                        audio_stream_selection=audio_stream_selection,
                    )
                except TypeError:
                    ok_audio = self.extract_and_concat_source_audio(
                        clips_info,
                        wav_path,
                        callback_status=update_status,
                    )
                if not ok_audio or not os.path.exists(wav_path) or os.path.getsize(wav_path) == 0:
                    if not self._is_analysis_cancelled() and not getattr(self, "last_pipeline_error", None):
                        err_msg = self.txt(
                            "err_audio_extract_failed",
                            "Failed to extract audio from the selected media file(s). "
                            "Please verify the file is not corrupted and FFmpeg is working properly.",
                        )
                        self.last_pipeline_error = (PipelineUserError(err_msg), "")
                    log_error("[FastSilence] FFmpeg audio extraction/concat failed.")
                    return None, None
            else:
                # 1. Try Direct Audio first (skip Resolve render when possible)
                tl_name_for_direct = settings.get('timeline_name') or (
                    self.resolve_handler.timeline.GetName() if self.resolve_handler.timeline else getattr(self.resolve_handler, 'bridge_timeline_name', '')
                )
                track_indices_for_render = settings.get('track_indices') or None
                direct_info = None
                if tl_name_for_direct:
                    try:
                        direct_info = self.resolve_handler.get_direct_audio_info(
                            tl_name_for_direct, track_indices_for_render
                        )
                    except Exception as _di_err:
                        log_info(f"[DirectAudio] Inspection error (harmless, using render): {_di_err}")

                if direct_info:
                    _direct_wav = os.path.join(temp_dir, f"{unique_id}_direct.wav")
                    ok_direct = self._extract_audio_direct(
                        direct_info, _direct_wav,
                        callback_status=update_status,
                        progress_callback=update_progress,
                    )
                    if ok_direct:
                        wav_path = _direct_wav
                        log_info(f"[DirectAudio] Using direct source audio ({direct_info['mode']})")
                        update_progress(40)
                    else:
                        log_info("[DirectAudio] Direct extraction failed, falling back to Resolve render.")

                # 2. Fall back to Resolve render only if Direct Audio was not possible
                if not wav_path and not self._is_analysis_cancelled():
                    end_frame_override = None
                    if track_indices_for_render and tl_name_for_direct:
                        end_seconds = self.resolve_handler.get_selected_tracks_end_seconds(
                            tl_name_for_direct, track_indices_for_render
                        )
                        if end_seconds:
                            fps = self.resolve_handler.fps or 60.0
                            end_frame_override = int(round(end_seconds * fps))
                            log_info(f"fast_silence: render end_frame_override={end_frame_override} ({end_seconds:.2f}s)")

                    update_status(self.txt("status_render"))
                    update_progress(-1)  # Indeterminate infinite progress bar

                    wav_path = self.resolve_handler.render_audio(
                        unique_id, temp_dir,
                        timeline_name=settings.get('timeline_name'),
                        track_indices=track_indices_for_render,
                        end_frame_override=end_frame_override,
                        progress_callback=lambda p: update_progress(10 + int(max(0, min(100, p)) * 0.30)),
                        is_cancelled_cb=self._is_analysis_cancelled,
                    )

            if not wav_path:
                if not self._is_analysis_cancelled() and not getattr(self, "last_pipeline_error", None):
                    if getattr(self.resolve_handler, "last_render_audio_error", None) == "stalled":
                        err_msg = self.txt(
                            "err_resolve_render_stalled",
                            "DaVinci Resolve stopped making progress while rendering timeline audio. "
                            "Please check DaVinci Resolve for any open dialog or paused render job and try again.",
                        )
                    else:
                        err_msg = self.txt(
                            "err_resolve_render_failed",
                            "DaVinci Resolve could not render audio from the timeline. "
                            "Please check that the timeline has an unmuted audio track with clips and enough free disk space.",
                        )
                    self.last_pipeline_error = (PipelineUserError(err_msg), "")
                log_error("Fast Silence: render failed.")
                return None, None

            if self._is_analysis_cancelled():
                return None, None
            self.current_analysis_audio_path = wav_path
            self.last_audio_path = wav_path
            if hasattr(self.os_doc, "register_active_temp_path"):
                self.os_doc.register_active_temp_path(wav_path)

            # Compute audio duration from the physical WAV file
            duration_s = self._get_audio_duration(wav_path)

            update_progress(45)
            update_status(self.txt("status_silence"))

            # Dedicated P10/P85 silence track (zero disk copy, zero interference with playback WAV)
            min_silence_dur = _clamp_param(settings.get('silence_min_dur', 0.2), 0.2, 0.05, 10.0)
            raw_silences, sil_meta = self.detect_silence_v2(
                wav_path,
                threshold_db=threshold_db,
                min_dur=min_silence_dur,
                auto_threshold=auto_thresh,
                use_vad_guard=use_vad,
                total_duration_hint=duration_s,
                progress_callback=lambda p: update_progress(45 + int(p * 0.40)),
            )
            if self._is_analysis_cancelled():
                return None, None

            update_progress(88)
            update_status(self.txt("status_process"))

            from engine.silence_detector import postprocess_silence_ranges
            padded_silences = postprocess_silence_ranges(
                raw_silences,
                duration_s=duration_s,
                pad_s=padding_s,
            )

            # Single fake word that spans the entire audio;
            # calculate_timeline_structure will use meta_global_silence for precise cuts.
            words_data = [{
                'text':             '[FAST_SILENCE_TRACK]',
                'start':            0.0,
                'end':              duration_s,
                'type':             'word',
                'status':           'normal',
                'selected':         False,
                'seg_start':        0.0,
                'seg_end':          duration_s,
                'is_segment_start': True,
                'id':               0,
                'meta_global_silence': padded_silences,
                'meta_audio_duration': float(duration_s) if duration_s and duration_s > 0 else 0.0,
                'meta_silence_auto_threshold_db': sil_meta.get('auto_threshold_db'),
                'meta_silence_noise_floor_db': sil_meta.get('noise_floor_db'),
                'meta_silence_speech_p85_db': sil_meta.get('speech_p85_db'),
                'meta_silence_threshold_used_db': sil_meta.get('threshold_used_db'),
                'meta_silence_auto_mode': bool(auto_thresh),
                'clips_info':       clips_info,
                'proxy_video_path': proxy_video_path,
            }]

            update_progress(100)
            update_status(self.txt("status_finalize"))
            return words_data, []

        except Exception as e:
            self.last_pipeline_error = (e, traceback.format_exc())
            log_error(f"run_fast_silence_pipeline error: {traceback.format_exc()}")
            return None, None
        finally:
            if wav_path and os.path.exists(wav_path) and 'words_data' in locals() and words_data:
                words_data[0]['meta_audio_path'] = wav_path
                if clips_info:
                    words_data[0]['clips_info'] = clips_info
                if proxy_video_path:
                    words_data[0]['proxy_video_path'] = proxy_video_path


    def run_analysis_pipeline(self, settings, callback_status=None, callback_progress=None, callback_chunk=None):
        def update_status(msg):
            if callback_status: callback_status(msg)
        def update_progress(val):
            if callback_progress: callback_progress(val)

        try:
            lang = settings.get('lang')
            is_multilingual = isinstance(lang, str) and lang.strip().lower() == "multilingual"
            # Whisper expects None for auto-detection, not the string "auto"
            if isinstance(lang, str) and lang.lower() == "auto":
                lang = None
            # --- ASR v2 BACKEND RESOLUTION & COMPUTE TYPE ---
            raw_device = settings.get('device', 'Auto')
            asr_backend, device_mode = self.resolve_transcription_backend(raw_device)
            use_mlx = asr_backend in ("mlx", "mlx_cpu")
            log_info(f"[ASRv2] Backend resolved: {asr_backend} (device_mode={device_mode}, raw_device={raw_device!r}).")
            hw_dec = getattr(self, "_last_hardware_decision", None)
            if isinstance(hw_dec, dict) and hw_dec.get("fallback_occurred") and device_mode == "CPU":
                update_status(
                    self.txt(
                        "status_gpu_fallback_cpu",
                        "GPU unavailable - switched to CPU mode...",
                    )
                )

            saved_prefs = self.os_doc.get_all_prefs()
            from engine.wcpp_backend import normalize_language_code as _norm_lang
            from engine.language_id import (
                is_multilingual_backend_supported,
                resolve_default_fallback_language,
            )
            if is_multilingual and not is_multilingual_backend_supported(asr_backend):
                raise PipelineUserError(
                    self.txt(
                        "msg_multilingual_unsupported_backend",
                        "Multilingual (Experimental) mode is only supported on NVIDIA (CUDA) and Apple Silicon (MLX) GPUs. Please select a single recording language or enable GPU acceleration in Settings.",
                    )
                )
            fallback_lang = (
                _norm_lang(settings.get("fallback_lang"))
                or resolve_default_fallback_language(saved_prefs)
            )
            manual_model_flag = settings.get("model_manually_selected")
            if manual_model_flag is None:
                # Direct pipeline callers that pass an explicit non-default model keep it;
                # callers without manual flag honor saved_prefs['model_manually_selected'].
                if "model" in settings and str(settings.get("model") or "").strip().lower() not in ("", "auto"):
                    manual_model_flag = True
                else:
                    manual_model_flag = bool(saved_prefs.get("model_manually_selected", False))

            _raw_model = str(settings.get('model') or saved_prefs.get('model') or '').strip()
            if not manual_model_flag or _raw_model.lower() in ("", "auto"):
                model = self.get_recommended_whisper_model(asr_backend)
                log_info(f"[ASRv2] Decision 1A auto-selected model '{model}' for backend={asr_backend}.")
            elif "turbo" in _raw_model.lower():
                model = "large-v3-turbo"
            elif _raw_model.lower() == "large":
                model = "large-v3"
            else:
                model = _raw_model.split()[0].lower()

            # Determine Compute Type based on resolved ASR backend
            # Stage 6A: Prefer user-saved ai_compute_type from settings; auto-detect for CUDA only
            saved_compute      = saved_prefs.get('ai_compute_type', '')
            user_custom_prompt = saved_prefs.get('ai_initial_prompt', '').strip()

            from engine.asr_v2 import get_clean_verbatim_prompt, extract_hotwords_v2

            ai_initial_prompt = get_clean_verbatim_prompt(
                (fallback_lang if is_multilingual else lang),
                user_custom_prompt,
                config.get_whisper_prompt_for_lang,
            )
            hotwords_str_native = ""
            expected_script = settings.get('expected_script', '').strip()
            if expected_script:
                hotwords_str_native = extract_hotwords_v2(expected_script)
                if hotwords_str_native:
                    log_info(f"[ASRv2] Extracted native hotwords ({len(hotwords_str_native)} chars).")

            log_info(f"[Prompt] backend={asr_backend} lang={lang!r} -> using {'custom' if user_custom_prompt else 'per-lang/golden'} prompt.")
            algo_settings   = {k: saved_prefs[k] for k in (
                'algo_fuzzy_threshold', 'algo_retake_lookahead',
                'algo_distance_penalty', 'algo_anchor_depth',
                'algo_standalone_sensitivity',
            ) if k in saved_prefs}
            # Store so GUI-triggered compare calls can reuse them
            self._last_algo_settings = algo_settings

            fw_compute = "int8"  # universal CPU / non-CUDA default
            if asr_backend == "cuda_fw":
                if saved_compute and saved_compute.lower() not in ("auto", ""):
                    # User explicitly chose float16 or float32 — respect it unconditionally
                    fw_compute = saved_compute
                    log_info(f"[Compute] User override (CUDA): {fw_compute}")
                else:
                    fw_compute = self._get_optimal_compute_type(device="cuda")
                    log_info(f"[Compute] Auto-detected (CUDA cc-based): {fw_compute}")
            elif "GPU" in device_mode.upper():
                if saved_compute and saved_compute.lower() not in ("auto", ""):
                    fw_compute = saved_compute
                    log_info(f"[Compute] User override ({asr_backend}): {fw_compute}")
                else:
                    fw_compute = "int8"
                    log_info(f"[Compute] {asr_backend} ({device_mode}): {fw_compute}")
            else:
                if saved_compute and saved_compute.lower() not in ("auto", ""):
                    fw_compute = saved_compute
                    log_info(f"[Compute] User override (CPU): {fw_compute}")
                else:
                    fw_compute = "int8"
                    log_info(f"[Compute] Auto (CPU): {fw_compute}")

            # --- OOM PROTECTION ---
            try:
                ram_gb = self._get_system_ram_gb()
                if ram_gb < 12.0 and fw_compute == "float32" and "large" in model.lower():
                    log_info(f"[OOM Protection] System has only {ram_gb:.1f}GB RAM. Downgrading {model} from float32 to prevent crash.")
                    fw_compute = "int8"
            except Exception:
                pass

            from engine.transcription import get_min_free_ram_gb_for_model
            min_free_gb = get_min_free_ram_gb_for_model(model, asr_backend)
            if min_free_gb > 0.0:
                avail_ram_gb = self._get_available_ram_gb()
                if avail_ram_gb is not None and avail_ram_gb < min_free_gb:
                    log_error(
                        f"[LowMemory] Critically low free RAM ({avail_ram_gb:.2f} GB < {min_free_gb:.1f} GB) "
                        f"before loading '{model}' on backend={asr_backend}."
                    )
                    raise LowMemoryError(
                        self.txt(
                            "msg_low_ram_for_model",
                            model=model,
                            avail_gb=f"{avail_ram_gb:.1f}",
                            min_gb=f"{min_free_gb:.1f}",
                        )
                    )


            filler_words = settings.get('filler_words', [])
            source_file = settings.get('source_file')
            source_files = settings.get('source_files')
            if not source_files and source_file:
                source_files = [source_file]

            clips_info = None
            proxy_video_path = None
            self.current_proxy_video_path = None
            if source_files:
                clips_info = self.probe_media_files(source_files)
                self.current_clips_info = clips_info
                if clips_info and clips_info[0].get("fps"):
                    fps = clips_info[0]["fps"]
                else:
                    fps = 24.0
            else:
                self.current_clips_info = None
                fps = self.resolve_handler.fps or 24.0

            txt_inaudible = "inaudible"
            
            unique_id = f"BW_{os.getpid()}_{int(time.time())}_{random.randint(1000, 9999)}"
            update_progress(10)

            from osdoc import get_resolve_exchange_temp_dir
            temp_dir = self.os_doc.get_temp_folder() if clips_info else get_resolve_exchange_temp_dir(self.os_doc, self.resolve_handler)
            os.makedirs(temp_dir, exist_ok=True)

            if not self._resolve_working_ffmpeg():
                err_msg = self._get_ffmpeg_missing_error_text()
                self.last_pipeline_error = (PipelineUserError(err_msg), "")
                log_error(f"[AnalysisPipeline] {err_msg}")
                return None, None

            wav_path = None
            audio_stream_selection = settings.get('audio_stream_selection')
            if clips_info:
                log_info(f"[AnalysisPipeline] Using standalone source files ({len(clips_info)}): {[c['path'] for c in clips_info]}")
                update_status(self.txt("status_extracting_source"))
                update_progress(12)
                wav_path = os.path.join(temp_dir, f"{unique_id}_source.wav")
                try:
                    ok_audio = self.extract_and_concat_source_audio(
                        clips_info,
                        wav_path,
                        callback_status=update_status,
                        progress_callback=update_progress,
                        audio_stream_selection=audio_stream_selection,
                    )
                except TypeError:
                    ok_audio = self.extract_and_concat_source_audio(
                        clips_info,
                        wav_path,
                        callback_status=update_status,
                    )
                if not ok_audio or not os.path.exists(wav_path) or os.path.getsize(wav_path) == 0:
                    if not self._is_analysis_cancelled() and not getattr(self, "last_pipeline_error", None):
                        err_msg = self.txt(
                            "err_audio_extract_failed",
                            "Failed to extract audio from the selected media file(s). "
                            "Please verify the file is not corrupted and FFmpeg is working properly.",
                        )
                        self.last_pipeline_error = (PipelineUserError(err_msg), "")
                    log_error("[AnalysisPipeline] Audio extraction/concat failed.")
                    return None, None

                update_progress(40)
            else:
                update_status(self.txt("status_render"))
                # 1. Try Direct Audio first (skip Resolve render when possible)
                tl_name_for_direct = settings.get('timeline_name') or (
                    self.resolve_handler.timeline.GetName() if self.resolve_handler.timeline else getattr(self.resolve_handler, 'bridge_timeline_name', '')
                )
                track_indices_for_render = settings.get('track_indices') or None
                direct_info = None
                if tl_name_for_direct:
                    try:
                        direct_info = self.resolve_handler.get_direct_audio_info(
                            tl_name_for_direct, track_indices_for_render
                        )
                    except Exception as _di_err:
                        log_info(f"[DirectAudio] Inspection error (harmless, using render): {_di_err}")

                if direct_info:
                    _direct_wav = os.path.join(temp_dir, f"{unique_id}_direct.wav")
                    ok_direct = self._extract_audio_direct(
                        direct_info, _direct_wav,
                        callback_status=update_status,
                        progress_callback=update_progress,
                    )
                    if ok_direct:
                        wav_path = _direct_wav
                        log_info(f"[DirectAudio] Using direct source audio ({direct_info['mode']})")
                        update_progress(40)
                    else:
                        log_info("[DirectAudio] Direct extraction failed, falling back to Resolve render.")

                # 2. Fall back to Resolve render only if Direct Audio was not possible
                if not wav_path and not self._is_analysis_cancelled():
                    end_frame_override_tx = None
                    if track_indices_for_render and tl_name_for_direct:
                        _end_s = self.resolve_handler.get_selected_tracks_end_seconds(
                            tl_name_for_direct, track_indices_for_render
                        )
                        if _end_s:
                            _fps = self.resolve_handler.fps or 60.0
                            end_frame_override_tx = int(round(_end_s * _fps))
                            log_info(f"transcribe_audio: render end_frame_override={end_frame_override_tx} ({_end_s:.2f}s)")

                    update_status(self.txt("status_render"))
                    update_progress(-1)  # Indeterminate infinite progress bar

                    wav_path = self.resolve_handler.render_audio(
                        unique_id, temp_dir,
                        timeline_name=settings.get('timeline_name'),
                        track_indices=track_indices_for_render,
                        end_frame_override=end_frame_override_tx,
                        progress_callback=lambda p: update_progress(10 + int(max(0, min(100, p)) * 0.45)),
                        is_cancelled_cb=self._is_analysis_cancelled,
                    )
            if not wav_path:
                if not self._is_analysis_cancelled() and not getattr(self, "last_pipeline_error", None):
                    if getattr(self.resolve_handler, "last_render_audio_error", None) == "stalled":
                        err_msg = self.txt(
                            "err_resolve_render_stalled",
                            "DaVinci Resolve stopped making progress while rendering timeline audio. "
                            "Please check DaVinci Resolve for any open dialog or paused render job and try again.",
                        )
                    else:
                        err_msg = self.txt(
                            "err_resolve_render_failed",
                            "DaVinci Resolve could not render audio from the timeline. "
                            "Please check that the timeline has an unmuted audio track with clips and enough free disk space.",
                        )
                    self.last_pipeline_error = (PipelineUserError(err_msg), "")
                log_error("Render failed.")
                return None, None

            if self._is_analysis_cancelled():
                return None, None

            # INVARIANT: Keep raw source WAV completely untouched for ASR v2 and preview playback.
            # No _norm.wav disk copy is created; silence detection runs on a dedicated in-memory stream.
            current_wav_path = wav_path
            self.current_analysis_audio_path = current_wav_path
            if hasattr(self.os_doc, "register_active_temp_path"):
                self.os_doc.register_active_temp_path(current_wav_path)
            self.last_audio_path = current_wav_path

            update_progress(60)
            update_status(self.txt("status_check_model"))
            
            # Switch to Indeterminate during model check phase
            update_progress(-1)

            if self._is_analysis_cancelled():
                return None, None

            # Check/Download logic (ASR v2: faster-whisper / whisper.cpp ggml / mlx-whisper + Silero VAD + CTC aligner)
            if not self.check_model_exists(model, use_mlx, backend=asr_backend):
                update_status(self.txt("status_downloading_model"))
                dl_ok = self.download_whisper_model_interactive(
                    model,
                    progress_callback=update_progress,
                    status_callback=update_status,
                    use_mlx=use_mlx,
                    backend=asr_backend,
                )
                if self._is_analysis_cancelled():
                    return None, None
                if not dl_ok:
                    err_detail = str(getattr(self, "last_download_error", "") or "").strip()
                    err_kind = getattr(self, "last_download_error_kind", None) or "network"
                    log_error(f"Model download/verification failed (kind={err_kind}): {err_detail}")
                    if err_kind == "disk_space":
                        msg = self.txt("msg_model_download_disk_space", model=model, path=self.models_dir)
                    elif err_kind == "permission":
                        msg = self.txt("msg_model_download_permission", model=model, path=self.models_dir)
                    else:
                        msg = self.txt("msg_model_download_failed", model=model, path=self.models_dir)
                        if err_kind == "technical" and err_detail:
                            msg = f"{msg}\n\n{err_detail}"
                    raise ModelDownloadError(
                        msg,
                        technical=(err_kind == "technical"),
                        detail=err_detail,
                        kind=err_kind,
                    )

            if self._is_analysis_cancelled():
                return None, None

            from engine.asr_v2 import (
                ensure_silero_vad_onnx,
                is_aligner_cached,
                normalize_language_code,
            )
            ensure_silero_vad_onnx(
                self.models_dir,
                download_if_missing=True,
                timeout_s=10.0,
                is_cancelled_cb=self._is_analysis_cancelled,
            )
            if self._is_analysis_cancelled():
                return None, None
            if is_multilingual:
                if not is_aligner_cached(fallback_lang, self.models_dir):
                    _align_label = self.txt("status_downloading_aligner")
                    update_status(_align_label)
                    update_progress(-1)
                    al_ok = self.download_onnx_aligner_interactive(
                        fallback_lang,
                        progress_callback=update_progress,
                        status_callback=update_status,
                        status_text=_align_label,
                        timeout_s=12.0,
                    )
                    if self._is_analysis_cancelled():
                        return None, None
                    if not al_ok or not is_aligner_cached(fallback_lang, self.models_dir):
                        log_warn(f"[ASRv2] ONNX aligner unavailable for fallback_lang={fallback_lang!r}; continuing with +133 ms Whisper fallback.")
            elif lang and str(lang).lower() not in ("auto", "none", ""):
                if not is_aligner_cached(lang, self.models_dir):
                    _align_label = self.txt("status_downloading_aligner")
                    update_status(_align_label)
                    update_progress(-1)
                    al_ok = self.download_onnx_aligner_interactive(
                        lang,
                        progress_callback=update_progress,
                        status_callback=update_status,
                        status_text=_align_label,
                        timeout_s=12.0,
                    )
                    if self._is_analysis_cancelled():
                        return None, None
                    if not al_ok or not is_aligner_cached(lang, self.models_dir):
                        log_warn(f"[ASRv2] ONNX aligner unavailable for lang={lang!r}; continuing with +133 ms Whisper fallback.")
            
            update_status(self.txt("status_whisper_init"))
            update_progress(-1)  # Indeterminate bar during init

            def whisper_live_progress(pct):
                val = int(pct)
                if val > 0:
                    update_progress(val)
                    update_status(self.txt('status_transcribing'))
                else:
                    update_progress(-1)
                    update_status(self.txt('status_whisper_init'))

            # Dedicated P10/P85 silence track BEFORE Whisper (never touches raw audio for ASR v2 or playback).
            # ASR v2 uses its own Silero VAD v6 chunking, so legacy FFmpeg sound islands are no longer computed.
            update_status(self.txt("status_silence"))
            _silence_prefs       = self.os_doc.get_all_prefs()
            silence_threshold_db = float(_silence_prefs.get('silence_threshold_db', -42.0))
            silence_min_dur      = float(_silence_prefs.get('silence_min_dur', 0.2))
            silence_auto_mode    = bool(_silence_prefs.get('silence_auto_threshold', True))
            silence_vad_guard    = bool(_silence_prefs.get('silence_vad_guard', True))
            total_dur = self._get_audio_duration(current_wav_path)
            silence_ranges, silence_meta = self.detect_silence_v2(
                current_wav_path,
                threshold_db=silence_threshold_db,
                min_dur=silence_min_dur,
                auto_threshold=silence_auto_mode,
                use_vad_guard=silence_vad_guard,
                total_duration_hint=total_dur,
            )
            if self._is_analysis_cancelled():
                return None, None
            
            accumulated_chunks = {}
            committed_words = []
            pending_raw_tail = []
            expected_stream_idx = 0
            _silence_prefs = self.os_doc.get_all_prefs()
            _lang_code = normalize_language_code(lang) or ""
            _align_meta = "wav2vec2_onnx_int8" if (_lang_code == "en" or not _lang_code) else "mms_fa_onnx_int8"

            def _attach_stream_meta(words_list):
                if words_list and "meta_asr_version" not in words_list[0]:
                    words_list[0]["meta_asr_version"] = 2
                    words_list[0]["meta_asr_backend"] = asr_backend
                    if silence_ranges and "meta_global_silence" not in words_list[0]:
                        if total_dur and total_dur > 0:
                            clamped_sr = []
                            for _sr in silence_ranges:
                                _ss = max(0.0, float(_sr.get("s", 0.0)))
                                _ee = min(float(_sr.get("e", 0.0)), float(total_dur))
                                if _ee > _ss:
                                    clamped_sr.append({"s": _ss, "e": _ee})
                            words_list[0]["meta_global_silence"] = clamped_sr
                        else:
                            words_list[0]["meta_global_silence"] = silence_ranges
                    if total_dur and total_dur > 0 and "meta_audio_duration" not in words_list[0]:
                        words_list[0]["meta_audio_duration"] = float(total_dur)
                    words_list[0]["meta_silence_auto_threshold_db"] = silence_meta.get("auto_threshold_db")
                    words_list[0]["meta_silence_noise_floor_db"] = silence_meta.get("noise_floor_db")
                    words_list[0]["meta_silence_speech_p85_db"] = silence_meta.get("speech_p85_db")
                    words_list[0]["meta_silence_threshold_used_db"] = silence_meta.get("threshold_used_db")
                    words_list[0]["meta_silence_auto_mode"] = bool(silence_auto_mode)
                    words_list[0]["meta_exp_align"] = _align_meta

            def on_whisper_chunk(chunk_data):
                nonlocal pending_raw_tail, expected_stream_idx
                if not callback_chunk:
                    return
                if isinstance(chunk_data, dict) and chunk_data.get("reset_stream"):
                    accumulated_chunks.clear()
                    committed_words.clear()
                    pending_raw_tail = []
                    expected_stream_idx = 0
                    callback_chunk({"reset_stream": True})
                    return
                c_idx = chunk_data.get("idx", 0)
                tot = chunk_data.get("total", -1)
                pct = chunk_data.get("percent", -1)
                st = chunk_data.get("start", 0.0)
                en = chunk_data.get("end", 0.0)

                chunk_words = []
                for seg in chunk_data.get("segments", []):
                    for w in seg.get("words", []):
                        chunk_words.append(w)
                accumulated_chunks[c_idx] = chunk_words

                if c_idx == expected_stream_idx:
                    expected_stream_idx += 1
                    buf_raw = pending_raw_tail + chunk_words
                    committed_part, tail_objs, new_tail_raw = self._chunk_raw_words_incremental(
                        buf_raw, filler_words, _silence_prefs,
                        start_word_id=len(committed_words),
                        safe_sanitizer=True,
                    )
                    if committed_part:
                        committed_words.extend(committed_part)
                    pending_raw_tail = new_tail_raw
                    chunked_words = committed_words + tail_objs
                else:
                    # Fallback only if chunks ever arrive out of sequence
                    all_words = []
                    for idx in sorted(accumulated_chunks.keys()):
                        all_words.extend(accumulated_chunks[idx])
                    chunked_words = self._chunk_raw_words(
                        all_words, filler_words, _silence_prefs, quick=True, safe_sanitizer=True
                    )

                _attach_stream_meta(chunked_words)

                callback_chunk({
                    "idx": c_idx,
                    "total": tot,
                    "percent": pct,
                    "start": st,
                    "end": en,
                    "words": chunked_words,
                    "audio_path": wav_path,
                })

            update_status(self.txt("status_whisper_init"))
            update_progress(-1)
            
            # ASR v2 transcribes raw extracted audio directly (preserving quiet dynamics
            # and never touched by the separate P10/P85 silence detector).
            json_path = self.run_whisper(
                current_wav_path, model, (None if is_multilingual else lang), True, device_mode, fw_compute,
                filler_words,
                initial_prompt=ai_initial_prompt,
                progress_callback=whisper_live_progress,
                islands=None,
                chunk_callback=on_whisper_chunk,
                backend_override=asr_backend,
                hotwords_str=hotwords_str_native,
                status_callback=update_status,
                download_progress_callback=update_progress,
                multilingual_mode=is_multilingual,
                fallback_lang=fallback_lang,
                user_custom_prompt=user_custom_prompt,
            )
            
            if self._is_analysis_cancelled():
                return None, None
            if not json_path:
                last_tx_err = str(getattr(self, "last_transcription_error", "") or "").strip()
                log_error(f"Whisper failed.{(' Detail: ' + last_tx_err) if last_tx_err else ''}")
                if not getattr(self, "last_pipeline_error", None):
                    if last_tx_err:
                        err_msg = self.txt("msg_transcription_failed_detail", detail=last_tx_err)
                    else:
                        err_msg = self.txt("msg_analysis_failed")
                    self.last_pipeline_error = (
                        TranscriptionRuntimeError(err_msg, detail=last_tx_err, technical=True),
                        "",
                    )
                return None, None

            # silence_ranges already computed above - reused here for data structure
            final_audio = wav_path
            update_status(self.txt("status_process"))
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                
            # Compute real timeline duration from the original wav file
            duration_s = self._get_audio_duration(wav_path)

            words_data, segments_data = self._build_data_structure(
                data, silence_ranges, filler_words, fps, 
                txt_inaudible,
                expected_script=expected_script,
                audio_duration=duration_s,
                safe_sanitizer=True,
            )
            
            if final_audio and os.path.exists(final_audio) and words_data:
                words_data[0]['meta_audio_path'] = final_audio
                words_data[0]['meta_asr_version'] = data.get('asr_version', 2)
                words_data[0]['meta_asr_backend'] = data.get('asr_backend', asr_backend)
                words_data[0]['meta_exp_align'] = data.get('asr_align_method', 'wav2vec2_onnx_int8')
                words_data[0]['meta_language'] = (
                    data.get('language')
                    or (fallback_lang if is_multilingual else normalize_language_code(lang))
                )
                if is_multilingual or data.get('language_mode') == 'multilingual':
                    words_data[0]['meta_language_mode'] = 'multilingual'
                    words_data[0]['meta_fallback_language'] = data.get('fallback_language') or fallback_lang
                    words_data[0]['meta_detected_languages'] = data.get('detected_languages') or []
                words_data[0]['meta_silence_auto_threshold_db'] = silence_meta.get('auto_threshold_db')
                words_data[0]['meta_silence_noise_floor_db'] = silence_meta.get('noise_floor_db')
                words_data[0]['meta_silence_speech_p85_db'] = silence_meta.get('speech_p85_db')
                words_data[0]['meta_silence_threshold_used_db'] = silence_meta.get('threshold_used_db')
                words_data[0]['meta_silence_auto_mode'] = bool(silence_auto_mode)
                if clips_info:
                    words_data[0]['clips_info'] = clips_info
                if proxy_video_path:
                    words_data[0]['proxy_video_path'] = proxy_video_path
                self.current_analysis_audio_path = final_audio
                self.last_audio_path = final_audio
                # Do not delete final_audio so it can be used for audio preview
            
            if words_data:
                update_status(self.txt("status_finalize"))
                
                # --- AUTO COMPARE PHASE ---
                import algorithms
                if expected_script:
                    log_info("Auto-running CompareEngine post-transcription with Phase G...")
                    update_progress(-1)
                    algo_settings_copy = dict(settings.get("algo_settings", {}))
                    algo_settings_copy['run_phase_g'] = True
                    compare_result = self.run_compare_in_subprocess(
                        expected_script,
                        words_data,
                        algo_settings=algo_settings_copy,
                        audio_path=final_audio,
                        lang=words_data[0].get("meta_language") if words_data else None,
                    )
                    words_data = self._enforce_hallucination_status(compare_result)
                    
                    # Generate SBS cache immediately
                    try:
                        sbs_rows = algorithms.build_side_by_side_alignment(expected_script, words_data)
                        curr_hash = algorithms.compute_script_hash(expected_script)
                        self.sbs_cache = {
                            "hash": curr_hash,
                            "rows": sbs_rows
                        }
                    except Exception as e:
                        log_error(f"Failed to pre-calculate SBS cache: {e}")
                        self.sbs_cache = None

                words_data = algorithms.absorb_inaudible_into_repeats(words_data)
                
                # Mark model as successfully used via a marker file
                try:
                    model_folder_name = self.model_cache_folder(model, use_mlx, backend=asr_backend)
                    model_folder_path = os.path.join(self.models_dir, model_folder_name)
                    os.makedirs(model_folder_path, exist_ok=True)
                    marker_path = os.path.join(model_folder_path, ".badwords_initialized")
                    with open(marker_path, "w") as mf:
                        mf.write("1")
                except Exception as e:
                    log_error(f"Failed to save model init marker: {e}")
                    
                # Re-index IDs and rebuild segments_data (since Phase G or absorb_inaudible might have shrunk the list)
                for i, w in enumerate(words_data):
                    w['id'] = i
                
                segments_data = []
                current_seg = []
                for w in words_data:
                    if w.get('is_segment_start') and current_seg:
                        segments_data.append(current_seg)
                        current_seg = []
                    current_seg.append(w)
                if current_seg:
                    segments_data.append(current_seg)

            update_progress(100)
            return words_data, segments_data


        except (ModelDownloadError, PipelineUserError):
            # User-actionable or download diagnostic: let it reach AnalysisWorker
            raise
        except Exception as e:
            self.last_pipeline_error = (e, traceback.format_exc())
            log_error(f"Pipeline Critical Error: {traceback.format_exc()}")
            return None, None

    def _run_chunk_passes(
        self,
        all_raw_words,
        filler_words,
        prefs,
        quick=False,
        safe_sanitizer=True,
        start_word_id=0,
    ):
        """
        Shared Pass 1 (hallucination compressor), Pass 2 (Z-Lookahead chunking),
        and Pass 3 (word dict builder). Returns (segment_word_lists, raw_chunks).
        """
        import re
        import algorithms

        def clean_word(txt):
            return algorithms.normalize_token_edges(txt)

        dynamic_bad = {clean_word(w) for w in (filler_words or []) if clean_word(w)}

        # Pass 1: Tempo-aware N-gram Hallucination Compressor (single canonical ASR v2 sanitizer)
        # INVARIANT (Point 8): Always use tempo-calibrated sanitize_hallucinations_safe so
        # slow 2x-4x human retakes are never collapsed into robotic [xN] hallucination blocks.
        from engine.asr_v2 import sanitize_hallucinations_safe
        raw_words = sanitize_hallucinations_safe(all_raw_words, quick=quick)

        compressed_words = raw_words

        # Pass 2: Smart Chunking (Z-Lookahead)
        c_max = int(prefs.get('chunk_max_words', 15))
        c_look = int(prefs.get('chunk_lookahead', 3))
        c_min = int(prefs.get('chunk_min_words', 7))
        c_hard_limit = c_max + c_look

        chunks = []
        curr_chunk = []
        for i, w in enumerate(compressed_words):
            curr_chunk.append(w)
            last_word_text = w.get('word', '').strip()
            has_punct = algorithms.ends_sentence_punct(last_word_text)
            should_break = False

            if len(curr_chunk) >= c_hard_limit:
                should_break = True
            elif len(curr_chunk) >= c_max:
                if has_punct:
                    should_break = True
                else:
                    allowance = c_hard_limit - len(curr_chunk)
                    lookahead_limit = min(allowance, len(compressed_words) - i - 1)
                    found_punct = False
                    for j in range(1, lookahead_limit + 1):
                        next_w_text = compressed_words[i + j].get('word', '').strip()
                        if algorithms.ends_sentence_punct(next_w_text):
                            found_punct = True
                            break
                    if not found_punct:
                        should_break = True
            elif len(curr_chunk) >= c_min and has_punct:
                should_break = True

            if should_break:
                chunks.append(curr_chunk)
                curr_chunk = []

        if curr_chunk:
            chunks.append(curr_chunk)

        # Pass 3: Raw Data & Word Objects per segment
        seg_word_lists = []
        word_id = start_word_id
        for chunk in chunks:
            if not chunk:
                seg_word_lists.append([])
                continue

            seg_start = chunk[0].get('start', 0)
            seg_end = chunk[-1].get('end', 0)
            is_first = True
            seg_objs = []

            for w in chunk:
                raw_txt = w.get('word', '').strip()
                cleaned = clean_word(raw_txt)
                is_hallucination = bool(w.get('_is_hallucination', False))

                if cleaned or is_hallucination:
                    is_filler_word = (cleaned in dynamic_bad) and not is_hallucination
                    is_bad = is_filler_word or is_hallucination
                    real_start = w.get('start', 0)
                    real_end = w.get('end', 0)

                    status = "bad" if is_bad else None

                    w_obj = {
                        "text": raw_txt,
                        "start": real_start,
                        "end": real_end,
                        "selected": is_bad,
                        "status": status,
                        "is_filler": is_filler_word,
                        "seg_start": seg_start,
                        "seg_end": seg_end,
                        "is_segment_start": is_first,
                        "type": "word",
                        "id": word_id,
                    }
                    raw_prob = w.get("probability", w.get("prob"))
                    if raw_prob is not None:
                        try:
                            p_val = float(raw_prob)
                            if 0.0 <= p_val < 0.999:
                                w_obj["prob"] = round(p_val, 3)
                        except (TypeError, ValueError):
                            pass
                    if w.get("lang"):
                        w_obj["lang"] = str(w["lang"])
                    word_id += 1

                    if is_filler_word:
                        w_obj['is_auto'] = True
                        w_obj['algo_status'] = 'bad'
                    if is_hallucination:
                        # INVARIANT (Point 8, Decision 4A): Hallucinations are auto-marked 'bad'
                        # with manual_status=None so Gumka or manual colors override them cleanly.
                        w_obj['_is_hallucination'] = True
                        w_obj['is_auto'] = True
                        w_obj['algo_status'] = 'bad'

                    if is_first:
                        is_first = False
                    seg_objs.append(w_obj)

            seg_word_lists.append(seg_objs)

        return seg_word_lists, chunks

    def _chunk_raw_words_incremental(
        self,
        tail_plus_new_raw,
        filler_words,
        prefs,
        start_word_id=0,
        safe_sanitizer=True,
    ):
        """
        O(M) incremental chunker for live streaming: processes only the uncommitted
        tail segment + newest chunk words, commits all completed segments, and returns
        (committed_objs, tail_objs, new_tail_raw).
        """
        if not tail_plus_new_raw:
            return [], [], []
        seg_word_lists, chunks = self._run_chunk_passes(
            tail_plus_new_raw,
            filler_words,
            prefs,
            quick=False,
            safe_sanitizer=safe_sanitizer,
            start_word_id=start_word_id,
        )
        if not chunks:
            return [], [], []
        if len(chunks) == 1:
            return [], seg_word_lists[0], list(chunks[0])
        committed_objs = []
        for seg_objs in seg_word_lists[:-1]:
            committed_objs.extend(seg_objs)
        return committed_objs, seg_word_lists[-1], list(chunks[-1])

    def _chunk_raw_words(self, all_raw_words, filler_words, prefs, quick=False, safe_sanitizer=True):
        """Pass 1 (hallucination compressor), Pass 2 (smart chunking with lookahead),
        and Pass 3 (word structures with segment boundaries) used for both
        dynamic live streaming and final transcript creation.
        """
        seg_word_lists, _ = self._run_chunk_passes(
            all_raw_words, filler_words, prefs, quick=quick, safe_sanitizer=safe_sanitizer, start_word_id=0
        )
        temp_words = []
        for seg_objs in seg_word_lists:
            temp_words.extend(seg_objs)
        return temp_words

    def _build_data_structure(self, json_data, silence_ranges, filler_words, fps, 
                              txt_inaudible="inaudible",
                              expected_script=None, audio_duration=None, safe_sanitizer=True):
        prefs = self.os_doc.get_all_prefs()
        all_raw_words = []
        for seg in json_data.get('segments', []):
            for w in seg.get('words', []):
                all_raw_words.append(w)

        temp_words = self._chunk_raw_words(all_raw_words, filler_words, prefs, safe_sanitizer=safe_sanitizer)

        # NOTE: Stretched-word inaudible detector removed (v14.1) — replaced by
        # gap-based inaudible detection below which has no false positives.

        # --- GAP BRIDGING & PADDING (SILENCE LOGIC) ---
        scaled_silence = []
        if silence_ranges:
            for s in silence_ranges:
                s_s = max(0.0, float(s['s']))
                s_e = float(s['e'])
                if audio_duration is not None and float(audio_duration) > 0:
                    s_e = min(s_e, float(audio_duration))
                if s_e > s_s:
                    scaled_silence.append({'s': s_s, 'e': s_e})
        
        if scaled_silence:
            bridged = []
            curr = scaled_silence[0]
            for next_s in scaled_silence[1:]:
                if next_s['s'] - curr['e'] < 0.15:
                    curr['e'] = next_s['e'] 
                else:
                    bridged.append(curr)
                    curr = next_s
            bridged.append(curr)
            scaled_silence = bridged

        pad_s = prefs.get('ui_spin_pad', 0.05)
        if scaled_silence:
            padded = []
            for s in scaled_silence:
                new_start = s['s'] if s['s'] < 0.01 else s['s'] + pad_s
                
                new_end = s['e']
                if audio_duration is not None and (s['e'] >= audio_duration or abs(s['e'] - audio_duration) < 0.01):
                    pass # Touching absolute end, do not pad
                else:
                    new_end -= pad_s
                    
                if new_end > new_start:
                    padded.append({'s': new_start, 'e': new_end})
            scaled_silence = padded

        raw_global_silence = scaled_silence
        silence_ranges = scaled_silence
        
        final_words = []
        
        if silence_ranges and temp_words and silence_ranges[0]['e'] < temp_words[0]['start']:
             s_start = silence_ranges[0]['s']
             s_end = silence_ranges[0]['e']
             if s_end - s_start > 0.1:
                 final_words.append({
                     "start": s_start, "end": s_end, "text": "[SILENCE]",
                     "type": "silence", "status": "silence", "selected": False,
                     "seg_start": 0, "seg_end": 0, "is_segment_start": False
                 })

        if temp_words:
            final_words.append(temp_words[0])
            for i in range(1, len(temp_words)):
                prev_w = temp_words[i-1]
                curr_w = temp_words[i]
                
                gap_start = prev_w['end']
                gap_end = curr_w['start']
                current_pos = gap_start
                
                relevant = [s for s in silence_ranges if s['e'] > gap_start and s['s'] < gap_end]
                relevant.sort(key=lambda x: x['s'])

                if not relevant:
                    if (gap_end - gap_start) >= 0.67:  # v14.2: 0.67s minimum (filters trailing breaths/decay)
                        final_words.append({
                            "start": gap_start, "end": gap_end,
                            "text": txt_inaudible,
                            "type": "inaudible", "status": "inaudible", "selected": True, "is_inaudible": True,
                            "seg_start": curr_w['seg_start'], "seg_end": curr_w['seg_end'], "is_segment_start": False,
                            "manual_status": None, "algo_status": "inaudible", "is_auto": True
                        })
                else:
                    for s in relevant:
                        valid_start = max(current_pos, s['s'])
                        valid_end = min(s['e'], gap_end)
                        
                        if valid_start - current_pos >= 0.67:  # v14.2: 0.67s minimum
                             final_words.append({
                                "start": current_pos, "end": valid_start,
                                "text": txt_inaudible,
                                "type": "inaudible", "status": "inaudible", "selected": True, "is_inaudible": True,
                                "seg_start": curr_w['seg_start'], "seg_end": curr_w['seg_end'], "is_segment_start": False,
                                "manual_status": None, "algo_status": "inaudible", "is_auto": True
                            })
                             current_pos = valid_start

                        if valid_end - valid_start > 0.1:
                            final_words.append({
                                "start": valid_start, "end": valid_end,
                                "text": "[SILENCE]",
                                "type": "silence", "status": "silence", "selected": False,
                                "seg_start": curr_w['seg_start'], "seg_end": curr_w['seg_end'], "is_segment_start": False
                            })
                            current_pos = valid_end
                    
                    if gap_end - current_pos >= 0.67:
                        final_words.append({
                            "start": current_pos, "end": gap_end,
                            "text": txt_inaudible,
                            "type": "inaudible", "status": "inaudible", "selected": True, "is_inaudible": True,
                            "seg_start": curr_w['seg_start'], "seg_end": curr_w['seg_end'], "is_segment_start": False,
                            "manual_status": None, "algo_status": "inaudible", "is_auto": True
                        })

                final_words.append(curr_w)

        # Identify start noise (never hide all tokens if the recording contains ONLY fillers/hallucinations)
        first_good_found = False
        for w in final_words:
            if w.get('type') == 'silence':
                continue
            if w.get('status') in ['bad', 'inaudible']:
                if not first_good_found:
                    w['is_hidden_start'] = True
            else:
                first_good_found = True

        if not first_good_found:
            # INVARIANT (Point 8): If a recording has only fillers/hallucinations/inaudible,
            # never hide every word (prevents an empty transcript canvas).
            for w in final_words:
                w.pop('is_hidden_start', None)

        for i, w in enumerate(final_words): w['id'] = i
        if final_words:
            # INVARIANT (Point 8): words_data[0] carries project-wide metadata (silence map,
            # audio duration, language, ASR v2 markers). Downstream passes must preserve index 0 keys.
            final_words[0]['meta_global_silence'] = raw_global_silence
            if audio_duration is not None and float(audio_duration) > 0:
                final_words[0]['meta_audio_duration'] = float(audio_duration)
            if 'language' in json_data:
                from engine.wcpp_backend import normalize_language_code
                raw_lang = json_data.get('language')
                final_words[0]['meta_language'] = normalize_language_code(raw_lang) or raw_lang

        segments = []
        current_seg = []
        for w in final_words:
            if w.get('is_segment_start') and current_seg:
                segments.append(current_seg)
                current_seg = []
            current_seg.append(w)
        if current_seg: segments.append(current_seg)

        return final_words, segments

    # ==========================================
    # 4. TIMELINE GENERATION LOGIC (BLOCK-BASED)
    # ==========================================

    def tune_silence_ranges(self, s_ranges, settings, fps, audio_end_f):
        """
        Editor-facing smoothing of silence cuts, applied live (no re-analysis):
          silence_cut_pct  - remove only the longest pauses, up to this % of total pause time
          silence_min_clip - never leave a kept piece shorter than this (s) between two pauses
          silence_keep     - leave this much (s) of every removed pause in place
        s_ranges: list of (start_f, end_f). Returns the tuned list, sorted by start.
        """
        def _num(key, default):
            try:
                return float(settings.get(key, default))
            except (TypeError, ValueError):
                return default

        eff_fps = get_exact_fps(fps)
        pct = min(100.0, max(0.0, _num('silence_cut_pct', 100.0)))
        min_clip_f = int(round(max(0.0, _num('silence_min_clip', 0.0)) * eff_fps))
        keep_f = int(round(max(0.0, _num('silence_keep', 0.1)) * eff_fps))
        ranges = sorted(r for r in s_ranges if r[1] > r[0])

        if pct < 100.0 and ranges:
            budget = sum(e - s for s, e in ranges) * pct / 100.0
            picked, acc = set(), 0
            for r in sorted(ranges, key=lambda r: r[1] - r[0], reverse=True):
                if acc >= budget:
                    break
                picked.add(r)
                acc += r[1] - r[0]
            ranges = [r for r in ranges if r in picked]

        if min_clip_f > 0:
            kept = []
            for r in ranges:
                kept.append(r)
                # A short kept piece between two pauses is a jumpy micro-cut:
                # cut only the longer pause of the pair, then re-check backwards.
                while len(kept) >= 2 and kept[-1][0] - kept[-2][1] < min_clip_f:
                    a, b = kept[-2], kept[-1]
                    kept[-2:] = [a if (a[1] - a[0]) >= (b[1] - b[0]) else b]
            ranges = kept

        if keep_f > 0:
            half = keep_f // 2
            shrunk = []
            for s, e in ranges:
                ns = s + half if s > 0 else s
                ne = e - (keep_f - half) if e < audio_end_f else e
                if ne - ns >= 2:
                    shrunk.append((ns, ne))
            ranges = shrunk

        return ranges

    def _apply_silence_overrides(
        self,
        auto_ranges_f,
        overrides,
        eff_fps,
        audio_end_f,
        audio_end_s,
        include_auto_overrides=True,
    ):
        """
        Merges auto-detected tuned silence frame ranges [(s_f, e_f), ...] with
        user-defined per-block silence overrides stored in words_data[0]['meta_silence_overrides'].

        Overrides stay protected when global silence sliders change:
          - 'edited': replaces the matching auto pause with user-adjusted [s, e]
          - 'manual': inserts a user-added silence block [s, e]
          - 'suppressed': keeps the matching auto pause as normal kept audio
        """
        def t2f(t):
            return int(round(t * eff_fps))

        clean_overrides = []
        if isinstance(overrides, list):
            for ov in overrides:
                if not isinstance(ov, dict):
                    continue
                mode = str(ov.get('mode', '')).strip().lower()
                if mode not in ('edited', 'manual', 'suppressed'):
                    continue
                if mode != 'manual' and not include_auto_overrides:
                    continue
                try:
                    s_val = max(0.0, float(ov.get('s', 0.0)))
                    e_val = min(float(audio_end_s), float(ov.get('e', 0.0)))
                    orig_s = max(0.0, float(ov.get('orig_s', s_val)))
                    orig_e = min(float(audio_end_s), float(ov.get('orig_e', e_val)))
                except (TypeError, ValueError):
                    continue
                if mode in ('edited', 'manual') and (e_val - s_val) < 0.02:
                    continue
                if mode == 'suppressed' and max(orig_e, e_val) <= min(orig_s, s_val):
                    continue
                clean_overrides.append({
                    'id': str(ov.get('id') or f"sil_{len(clean_overrides)}"),
                    'mode': mode,
                    's': s_val,
                    'e': e_val,
                    'orig_s': orig_s,
                    'orig_e': orig_e,
                    'locked': bool(ov.get('locked', False)),
                })

        if not clean_overrides:
            return [
                {
                    's': int(s_f),
                    'e': int(e_f),
                    'start_s': s_f / eff_fps,
                    'end_s': e_f / eff_fps,
                    'override_id': None,
                    'override_mode': None,
                    'locked': False,
                }
                for (s_f, e_f) in auto_ranges_f
                if e_f > s_f
            ]

        exclusions = []
        for ov in clean_overrides:
            if ov['mode'] == 'manual':
                exclusions.append((ov['s'], ov['e'], 'manual'))
            else:
                ex_s = min(ov['orig_s'], ov['s']) - 0.02
                ex_e = max(ov['orig_e'], ov['e']) + 0.02
                exclusions.append((max(0.0, ex_s), min(float(audio_end_s), ex_e), ov['mode']))

        # INVARIANT (Point 12B): Sweep sorted auto ranges against sorted exclusions in O(A log A + O log O + A + O)
        # instead of quadratic O(A * O) scanning on multi-hour timelines.
        exclusions.sort(key=lambda item: (item[0], item[1]))
        valid_auto = [(as_f, ae_f) for (as_f, ae_f) in auto_ranges_f if ae_f > as_f]
        valid_auto.sort(key=lambda item: (item[0], item[1]))
        n_ex = len(exclusions)
        ex_idx = 0

        effective = []
        for (as_f, ae_f) in valid_auto:
            a_s = as_f / eff_fps
            a_e = ae_f / eff_fps
            pieces = [(a_s, a_e)]
            while ex_idx < n_ex and exclusions[ex_idx][1] <= a_s:
                ex_idx += 1
            j = ex_idx
            while j < n_ex and exclusions[j][0] < a_e:
                ex_s, ex_e, ex_mode = exclusions[j]
                j += 1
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
                    if ex_mode in ('suppressed', 'edited') and (
                        ov_len >= 0.45 * p_len or ov_len >= 0.45 * ex_len
                    ) and left_tail < 0.20 and right_tail < 0.20:
                        # Same auto pause that user edited or suppressed - drop cleanly
                        continue
                    if left_tail >= 0.05:
                        next_pieces.append((ps, ex_s))
                    if right_tail >= 0.05:
                        next_pieces.append((ex_e, pe))
                pieces = next_pieces
                if not pieces:
                    break
            for ps, pe in pieces:
                sf = max(0, t2f(ps))
                ef = min(audio_end_f, t2f(pe))
                if ef - sf >= 2:
                    effective.append({
                        's': sf,
                        'e': ef,
                        'start_s': ps,
                        'end_s': pe,
                        'override_id': None,
                        'override_mode': None,
                        'locked': False,
                    })

        for ov in clean_overrides:
            if ov['mode'] not in ('edited', 'manual'):
                continue
            sf = max(0, min(audio_end_f, t2f(ov['s'])))
            ef = max(0, min(audio_end_f, t2f(ov['e'])))
            if ef - sf < 2 and audio_end_f >= 2:
                ef = min(audio_end_f, sf + 2)
                if ef - sf < 2:
                    sf = max(0, ef - 2)
            if ef > sf:
                effective.append({
                    's': sf,
                    'e': ef,
                    'start_s': ov['s'],
                    'end_s': ov['e'],
                    'override_id': ov['id'],
                    'override_mode': ov['mode'],
                    'locked': ov['locked'],
                })

        effective.sort(key=lambda item: (item['start_s'], item['end_s']))

        # Prevent overlap between adjacent silence entries (preserve manual/edited bounds)
        resolved = []
        for item in effective:
            if resolved and item['s'] < resolved[-1]['e']:
                prev = resolved[-1]
                if item['override_id'] and not prev['override_id']:
                    prev['e'] = item['s']
                    prev['end_s'] = min(prev['end_s'], item['start_s'])
                    if prev['e'] - prev['s'] < 2:
                        resolved.pop()
                else:
                    item = dict(item)
                    item['s'] = prev['e']
                    item['start_s'] = max(item['start_s'], prev['end_s'])
                    if item['e'] - item['s'] < 2:
                        continue
            resolved.append(item)

        return resolved

    def calculate_timeline_structure_with_cuts(self, words_data, fps, settings, *, update_anchors: bool = True):
        """
        Calculates both the surviving timeline clips and the cut segments.
        Returns: (surviving_ops, cut_ops)
        where cut_ops contains segments that are ripple-deleted (silence cuts and color cuts).
        """
        ops = []
        cuts = []
        if not words_data:
            return ops, cuts

        head_meta = words_data[0] if isinstance(words_data[0], dict) else {}
        _asr_ver = head_meta.get('meta_asr_version')
        try:
            _is_v2_ver = int(_asr_ver) == 2
        except (TypeError, ValueError):
            _is_v2_ver = False
        is_asr_v2 = (
            _is_v2_ver
            or head_meta.get('meta_exp_align') in (
                'wav2vec2_onnx_int8', 'mms_fa_onnx_int8', 'whisper_fallback_133ms'
            )
        )
        offset_s = 0.0 if is_asr_v2 else settings.get('offset', 0.133)
        pad_s = settings.get('ui_spin_pad', 0.0)
        
        do_silence_cut = settings.get('silence_cut', False)
        do_silence_mark = settings.get('silence_mark', False)
        do_show_inaudible = settings.get('show_inaudible', True)
        do_mark_inaudible = settings.get('mark_inaudible', False)
        do_show_typos = settings.get('show_typos', True)
        raw_auto_cut = settings.get('auto_cut_colors', [])
        auto_cut_colors = [c.lower() for c in raw_auto_cut] if isinstance(raw_auto_cut, list) else []

        eff_fps = get_exact_fps(fps)

        _round = round
        _int = int
        offset_f = _int(_round(offset_s * eff_fps))
        pad_f = _int(_round(pad_s * eff_fps))

        raw_silence = words_data[0].get('meta_global_silence', None)
        _audio_end_s = float(words_data[-1].get('end', 0.0) or 0.0)
        for _dur_cand in (head_meta.get('meta_audio_duration'), settings.get('audio_duration_s')):
            try:
                if _dur_cand is not None and float(_dur_cand) > 0:
                    _audio_end_s = max(_audio_end_s, float(_dur_cand))
            except (TypeError, ValueError):
                pass
        if raw_silence:
            _last_sil_e = float(raw_silence[-1].get('e', 0.0) or 0.0)
            # Guard against legacy unclamped 999999.0 markers when real audio duration is known
            if _last_sil_e < 900000.0 or _audio_end_s <= 0.0:
                _audio_end_s = max(_audio_end_s, _last_sil_e)
            elif _audio_end_s > 0.0:
                raw_silence = [
                    {'s': float(s['s']), 'e': min(float(s['e']), _audio_end_s)}
                    for s in raw_silence
                    if min(float(s['e']), _audio_end_s) > float(s['s'])
                ]
        audio_end_f = _int(_round(_audio_end_s * eff_fps))

        # ── CAP to selected track duration ──
        audio_end_cap_s = settings.get("audio_end_cap_s")
        if audio_end_cap_s:
            cap_f = _int(_round(audio_end_cap_s * eff_fps))
            log_info(f"calculate_timeline_structure: audio_end_f={audio_end_f} cap_f={cap_f} audio_end_cap_s={audio_end_cap_s:.3f}s")
            if cap_f < audio_end_f:
                log_info(f"calculate_timeline_structure: capping audio_end_f {audio_end_f} → {cap_f}.")
                audio_end_f = cap_f
            if raw_silence:
                raw_silence = [s for s in raw_silence if s['s'] < audio_end_cap_s]
                if raw_silence and raw_silence[-1]['e'] > audio_end_cap_s:
                    raw_silence[-1] = dict(raw_silence[-1])
                    raw_silence[-1]['e'] = audio_end_cap_s
            words_data = [w for w in words_data if w.get('start', 0.0) < audio_end_cap_s]

        silence_blocks = []
        processed_count = 0
        first_processed = None
        last_processed = None
        _inaud_auto_cut = ("chocolate" in auto_cut_colors or "inaudible" in auto_cut_colors)
        chunks = []  # tuples: (status, first_w, last_end_w, prev_spoken_end_s)
        current_status = None
        current_first_w = None
        current_last_end = 0.0
        current_prev_spoken_end_s = 0.0
        running_spoken_end_s = 0.0
        _append_chunk = chunks.append
        _append_silence = silence_blocks.append

        # Single-pass filter + chunk grouping + fused anchor_start writeback (Point 12B)
        # Note: _use_offset only shifts spoken ends when offset_s > 0; anchor_start must
        # include offset_f whenever offset_f != 0 (including negative offset_s < 0).
        _use_offset = (not is_asr_v2 and offset_s > 0)
        _zero_offset = (offset_f == 0 and not _use_offset)
        for w in words_data:
            w_type = w.get('type')
            if w_type == 'silence':
                _append_silence(w)
                continue
            if not do_show_inaudible and (w_type == 'inaudible' or ('is_inaudible' in w and w['is_inaudible'])):
                continue

            if processed_count == 0:
                first_processed = w
            last_processed = w
            processed_count += 1

            status = w['status'] if 'status' in w else 'normal'
            if status is None:
                status = 'normal'
            elif status == 'typo' and not do_show_typos and ('is_auto' in w and w['is_auto']):
                status = 'normal'
            elif status == 'inaudible' and not do_mark_inaudible and not _inaud_auto_cut:
                status = 'normal'

            if current_first_w is None:
                current_status = status
                current_first_w = w
                current_prev_spoken_end_s = running_spoken_end_s
            elif current_status != status:
                _append_chunk((current_status, current_first_w, current_last_end, current_prev_spoken_end_s))
                current_status = status
                current_first_w = w
                current_prev_spoken_end_s = running_spoken_end_s

            w_end = w['end'] if 'end' in w else 0.0
            current_last_end = w_end

            need_anchor = update_anchors or ('anchor_start' not in w)
            has_manual = (
                'manual_time_edited' in w
                or 'manual_locked_start' in w
                or 'manual_edited_start' in w
            )
            if _zero_offset and not has_manual:
                if need_anchor:
                    _cw_start = w['start'] if 'start' in w else 0.0
                    w_start_f = _int(_round(_cw_start * eff_fps))
                    new_anchor = (w_start_f if w_start_f > 0 else 0) / eff_fps
                    if 'anchor_start' not in w or w['anchor_start'] != new_anchor:
                        w['anchor_start'] = new_anchor
                _cw_end = float(w_end or 0.0)
            else:
                if need_anchor:
                    _cw_start = w['start'] if 'start' in w else 0.0
                    _start_moved = (
                        ('manual_locked_start' in w and w['manual_locked_start'])
                        or ('manual_edited_start' in w and w['manual_edited_start'])
                        or ('manual_time_edited' in w and w['manual_time_edited'] and 'manual_edited_start' not in w and 'orig_end' not in w)
                    )
                    if _start_moved:
                        _sf = float(_cw_start)
                        new_anchor = _round(_sf if _sf > 0.0 else 0.0, 4)
                    else:
                        w_start_f = _int(_round(_cw_start * eff_fps)) + offset_f
                        if w_start_f < 0:
                            w_start_f = 0
                        new_anchor = w_start_f / eff_fps
                    if 'anchor_start' not in w or w['anchor_start'] != new_anchor:
                        w['anchor_start'] = new_anchor

                _cw_end = float(w_end or 0.0)
                if _use_offset:
                    _end_moved = (
                        ('manual_locked_end' in w and w['manual_locked_end'])
                        or ('manual_edited_end' in w and w['manual_edited_end'])
                        or ('manual_time_edited' in w and w['manual_time_edited'] and 'manual_edited_end' not in w and 'orig_end' not in w)
                    )
                    if not _end_moved:
                        _cw_end += offset_s
            if _cw_end > running_spoken_end_s:
                running_spoken_end_s = _cw_end

        if processed_count == 0:
            return [], []
        if current_first_w is not None:
            _append_chunk((current_status, current_first_w, current_last_end, current_prev_spoken_end_s))

        ops_raw = []
        current_time_f = 0
        current_time_s = 0.0
        n_chunks = len(chunks)
        last_chunk_i = n_chunks - 1
        _append_op = ops_raw.append

        for i in range(n_chunks):
            c_status, w0, chunk_end_w, prev_spoken_end_s = chunks[i]
            block_start_f = current_time_f
            block_start_s = current_time_s
            # INVARIANT (Point 17): When audio_end_cap_s is set, clamp cut_f = min(cut_f, audio_end_f)
            # and skip emitting any chunk op where block_start_f >= audio_end_f so no op exceeds
            # cap_f or has s >= e.
            if audio_end_cap_s and block_start_f >= audio_end_f:
                break
            w0_locked = bool(
                ('manual_locked_start' in w0 and w0['manual_locked_start'])
                or ('manual_edited_start' in w0 and w0['manual_edited_start'])
                or ('manual_time_edited' in w0 and w0['manual_time_edited'] and 'manual_edited_start' not in w0 and 'orig_end' not in w0)
            )

            if i < last_chunk_i:
                next_w0 = chunks[i + 1][1]
                next_chunk_start = float(next_w0['start'])
                use_exact = bool(
                    ('manual_locked_start' in next_w0 and next_w0['manual_locked_start'])
                    or ('manual_edited_start' in next_w0 and next_w0['manual_edited_start'])
                    or ('manual_time_edited' in next_w0 and next_w0['manual_time_edited'] and 'manual_edited_start' not in next_w0 and 'orig_end' not in next_w0)
                )
                raw_nf = _int(_round(next_chunk_start * eff_fps))
                cut_f = raw_nf if use_exact else (raw_nf + offset_f)
                if audio_end_cap_s and cut_f > audio_end_f:
                    cut_f = audio_end_f

                if cut_f < block_start_f:
                    cut_f = block_start_f + 1
                block_end_f = cut_f
                # INVARIANT (Point 17): Skip zero-frame rounded chunks without aborting the loop;
                # only terminate when block_start_f has reached audio_end_f.
                if audio_end_cap_s and block_end_f <= block_start_f:
                    continue
                # 2B: Keep exact sub-frame boundary for visual timeline preview so colors align 1:1 with lines
                block_end_s = (next_chunk_start if next_chunk_start > block_start_s else block_start_s) if use_exact else (cut_f / eff_fps)
            else:
                e_f = _int(_round(chunk_end_w * eff_fps))
                raw_block_end = (e_f if e_f > audio_end_f else audio_end_f) + pad_f
                block_end_f = audio_end_f if raw_block_end > audio_end_f else raw_block_end
                if audio_end_cap_s and block_end_f <= block_start_f:
                    break
                cand_s = block_end_f / eff_fps
                block_end_s = cand_s if cand_s > block_start_s else block_start_s

            _append_op({
                's': block_start_f,
                'e': block_end_f,
                'start_s_exact': block_start_s,
                'end_s_exact': block_end_s,
                'type': c_status,
                'is_chunk_head': True,
                'chunk_start_locked': w0_locked,
                'prev_spoken_end_s': prev_spoken_end_s,
            })
            current_time_f = block_end_f
            current_time_s = block_end_s

        cut_ops = []

        raw_overrides = head_meta.get('meta_silence_overrides', None)
        has_manual_silences = bool(
            isinstance(raw_overrides, list)
            and any(isinstance(o, dict) and o.get('mode') == 'manual' for o in raw_overrides)
        )
        _audio_end_s_eff = audio_end_f / eff_fps if eff_fps > 0 else _audio_end_s
        effective_silences = []
        silence_as_mark = bool(do_silence_mark and not do_silence_cut)

        if do_silence_cut or do_silence_mark or has_manual_silences:
            final_ops = []
            s_ranges = []
            
            if do_silence_cut or do_silence_mark:
                # Reads panel_silence_min_dur (decoupled from pre-transcription silence_min_dur)
                try:
                    min_sil_s = max(0.01, float(settings.get('panel_silence_min_dur', settings.get('silence_min_dur', 0.2))))
                except (TypeError, ValueError):
                    min_sil_s = 0.2

                if raw_silence is not None:
                    _append_sr = s_ranges.append
                    for s in raw_silence:
                        s_s = s['s']
                        s_e = s['e']
                        if (s_e - s_s) < min_sil_s:
                            continue
                        _append_sr((_int(_round(s_s * eff_fps)), _int(_round(s_e * eff_fps))))
                else:
                    _append_sr = s_ranges.append
                    for s in silence_blocks:
                        s_s = s['start']
                        s_e = s['end']
                        if (s_e - s_s) < min_sil_s:
                            continue
                        _append_sr((_int(_round(s_s * eff_fps)), _int(_round(s_e * eff_fps))))

                # Snap trailing silence ending within (pad_s + keep_s) / ~0.15s of EOF to audio_end_f
                # when it starts after the last spoken word (or on a Fast Silence track) so no untouchable tail remains.
                if s_ranges and audio_end_f > 0:
                    is_fast_silence_track = (
                        processed_count == 1
                        and first_processed.get('text') == '[FAST_SILENCE_TRACK]'
                    )
                    last_word_end_f = 0 if is_fast_silence_track else _int(_round(float(last_processed.get('end', 0.0) or 0.0) * eff_fps))
                    try:
                        _keep_s_cfg = max(0.0, float(settings.get('silence_keep', 0.1)))
                    except (TypeError, ValueError):
                        _keep_s_cfg = 0.1
                    _tail_snap_f = max(2, _int(_round(max(0.15, float(pad_s) + _keep_s_cfg) * eff_fps)))
                    last_s, last_e = s_ranges[-1]
                    if last_e < audio_end_f and (audio_end_f - last_e) <= _tail_snap_f:
                        if is_fast_silence_track or last_s >= max(0, last_word_end_f - 1):
                            s_ranges[-1] = (last_s, audio_end_f)

                s_ranges = self.tune_silence_ranges(s_ranges, settings, eff_fps, audio_end_f)

            effective_silences = self._apply_silence_overrides(
                s_ranges,
                raw_overrides,
                eff_fps,
                audio_end_f,
                _audio_end_s_eff,
                include_auto_overrides=(do_silence_cut or do_silence_mark),
            )

            effective_silences.sort(key=lambda item: (item['s'], item['e']))
            if len(ops_raw) > 1:
                _prev_s = ops_raw[0]['s']
                _need_sort = False
                for _op_chk in ops_raw[1:]:
                    _cur_s = _op_chk['s']
                    if _cur_s < _prev_s:
                        _need_sort = True
                        break
                    _prev_s = _cur_s
                if _need_sort:
                    ops_raw.sort(key=lambda x: x['s'])

            # INVARIANT (Point 12B): Linear O(M + S) two-pointer sweep over sorted effective_silences
            # replaces the quadratic O(M * S) nested loop that stalled 5h edits (~7.7s -> <50ms).
            sil_idx = 0
            n_sil = len(effective_silences)

            for op in ops_raw:
                op_is_marked_bad = bool((op['type'] == 'bad' or op['type'] == 'inaudible') and silence_as_mark)

                sub_segments = [op]
                while sil_idx < n_sil and effective_silences[sil_idx]['e'] <= op['s']:
                    sil_idx += 1
                j = sil_idx
                while j < n_sil and effective_silences[j]['s'] < op['e']:
                    sil = effective_silences[j]
                    j += 1
                    if op_is_marked_bad and not sil.get('override_id'):
                        continue
                    s_s, s_e = sil['s'], sil['e']
                    s_start_exact, s_end_exact = sil['start_s'], sil['end_s']
                    new_sub = []
                    for sub in sub_segments:
                        if s_e <= sub['s'] or s_s >= sub['e']:
                            new_sub.append(sub)
                        elif s_s <= sub['s'] and s_e >= sub['e']:
                            if silence_as_mark:
                                new_sub.append({
                                    's': sub['s'], 'e': sub['e'],
                                    'start_s_exact': sub.get('start_s_exact', sub['s'] / eff_fps),
                                    'end_s_exact': sub.get('end_s_exact', sub['e'] / eff_fps),
                                    'type': 'silence_mark',
                                    'silence_override_id': sil['override_id'],
                                    'silence_override_mode': sil['override_mode'],
                                    'silence_locked': sil['locked'],
                                })
                        else:
                            if s_s > sub['s']:
                                left_seg = {
                                    's': sub['s'], 'e': s_s,
                                    'start_s_exact': sub.get('start_s_exact', sub['s'] / eff_fps),
                                    'end_s_exact': s_start_exact,
                                    'type': sub['type'],
                                }
                                if sub.get('is_chunk_head'):
                                    left_seg['is_chunk_head'] = True
                                    left_seg['chunk_start_locked'] = sub.get('chunk_start_locked', False)
                                    left_seg['prev_spoken_end_s'] = sub.get('prev_spoken_end_s', 0.0)
                                new_sub.append(left_seg)

                            if silence_as_mark:
                                overlap_s = max(sub['s'], s_s)
                                overlap_e = min(sub['e'], s_e)
                                ov_start_exact = max(sub.get('start_s_exact', sub['s'] / eff_fps), s_start_exact)
                                ov_end_exact = min(sub.get('end_s_exact', sub['e'] / eff_fps), s_end_exact)
                                new_sub.append({
                                    's': overlap_s, 'e': overlap_e,
                                    'start_s_exact': ov_start_exact,
                                    'end_s_exact': ov_end_exact,
                                    'type': 'silence_mark',
                                    'silence_override_id': sil['override_id'],
                                    'silence_override_mode': sil['override_mode'],
                                    'silence_locked': sil['locked'],
                                })

                            if s_e < sub['e']:
                                new_sub.append({
                                    's': s_e, 'e': sub['e'],
                                    'start_s_exact': s_end_exact,
                                    'end_s_exact': sub.get('end_s_exact', sub['e'] / eff_fps),
                                    'type': sub['type'],
                                })

                    sub_segments = new_sub
                final_ops.extend(sub_segments)
            ops_raw = final_ops

            if not silence_as_mark:
                # Record silence cuts for timeline preview visualization
                for sil in effective_silences:
                    if sil['e'] - sil['s'] >= 2:
                        cut_ops.append({
                            's': sil['s'],
                            'e': sil['e'],
                            'start_s': sil['start_s'],
                            'end_s': sil['end_s'],
                            'cut_type': 'silence_cut',
                            'source_type': 'silence',
                            'silence_override_id': sil['override_id'],
                            'silence_override_mode': sil['override_mode'],
                            'silence_locked': sil['locked'],
                        })

        if len(ops_raw) > 1:
            _prev_s = ops_raw[0]['s']
            _need_sort = False
            for _op_chk in ops_raw[1:]:
                _cur_s = _op_chk['s']
                if _cur_s < _prev_s:
                    _need_sort = True
                    break
                _prev_s = _cur_s
            if _need_sort:
                ops_raw.sort(key=lambda x: x['s'])
        
        merged_ops = []
        if ops_raw:
            curr = ops_raw[0]
            for next_op in ops_raw[1:]:
                if (
                    next_op['type'] == curr['type']
                    and next_op['s'] <= curr['e'] + 1
                    and next_op.get('silence_override_id') == curr.get('silence_override_id')
                ):
                    curr['e'] = max(curr['e'], next_op['e'])
                    curr['end_s_exact'] = max(
                        curr.get('end_s_exact', curr['e'] / eff_fps),
                        next_op.get('end_s_exact', next_op['e'] / eff_fps),
                    )
                else:
                    merged_ops.append(curr)
                    curr = next_op
            merged_ops.append(curr)
            
        auto_cut_set = set()
        for c in auto_cut_colors:
            auto_cut_set.update(_normalize_color_aliases_fast(c))

        # Silence-cut neighbor edge trimming (silence_cut ONLY, never silence_mark):
        # If an auto-cut word block immediately follows an unlocked/unmodified silence_cut block
        # with only a dead non-speech tail in between, pull the cut block start left to sil.end
        # and trim the dead tail, while keeping [Word1.end .. sil.start] and manual locks untouched.
        if do_silence_cut and not silence_as_mark and effective_silences:
            sil_ptr = 0
            n_sil = len(effective_silences)
            for idx, op in enumerate(merged_ops):
                if not ('is_chunk_head' in op and op['is_chunk_head']) or ('chunk_start_locked' in op and op['chunk_start_locked']):
                    continue
                op_type = op['type']
                if op_type == 'normal':
                    continue
                op_aliases = _normalize_color_aliases_fast(op_type)
                if not (op_aliases & auto_cut_set) or 'silence_mark' in op_aliases:
                    continue
                op_s = op['s']
                while sil_ptr < n_sil and effective_silences[sil_ptr]['e'] < op_s:
                    sil_ptr += 1
                adj_sil = effective_silences[sil_ptr - 1] if sil_ptr > 0 else None
                if adj_sil is None:
                    continue
                if adj_sil['override_id'] or adj_sil['locked']:
                    continue
                prev_spoken_end = float(op.get('prev_spoken_end_s', 0.0) or 0.0)
                if prev_spoken_end > float(adj_sil['end_s']) + 1e-4 or _int(_round(prev_spoken_end * eff_fps)) > adj_sil['e']:
                    continue
                if idx > 0:
                    prev_op = merged_ops[idx - 1]
                    if prev_op['e'] > adj_sil['e']:
                        if prev_op['s'] != adj_sil['e']:
                            continue
                        if _normalize_color_aliases_fast(prev_op['type']) & auto_cut_set:
                            continue
                        prev_op['e'] = adj_sil['e']
                        prev_op['end_s_exact'] = adj_sil['end_s']
                op['s'] = adj_sil['e']
                op['start_s_exact'] = adj_sil['end_s']
            merged_ops = [m for m in merged_ops if m['e'] > m['s']]

        final_result = []
        _append_final = final_result.append
        _append_cut = cut_ops.append
        for op in merged_ops:
            op_type = op['type']
            if op_type != 'normal':
                op_aliases = _normalize_color_aliases_fast(op_type)
                if op_aliases & auto_cut_set:
                    # Op is cut! Record it in cut_ops
                    primary_name = "red" if ("bad" in op_aliases or "red" in op_aliases or "violet" in op_aliases) else (
                        "blue" if ("repeat" in op_aliases or "blue" in op_aliases or "navy" in op_aliases) else (
                            "green" if ("typo" in op_aliases or "green" in op_aliases or "olive" in op_aliases) else op_type
                        )
                    )
                    _append_cut({
                        's': op['s'],
                        'e': op['e'],
                        'start_s': op['start_s_exact'] if 'start_s_exact' in op else op['s'] / eff_fps,
                        'end_s': op['end_s_exact'] if 'end_s_exact' in op else op['e'] / eff_fps,
                        'cut_type': f"{primary_name}_cut",
                        'source_type': op_type
                    })
                    continue

            if op['e'] - op['s'] < 2:
                continue

            op['start_s'] = op['start_s_exact'] if 'start_s_exact' in op else op['s'] / eff_fps
            op['end_s'] = op['end_s_exact'] if 'end_s_exact' in op else op['e'] / eff_fps
            _append_final(op)
            
        cut_ops.sort(key=lambda x: x['s'])
        return final_result, cut_ops

    def calculate_timeline_structure(self, words_data, fps, settings):
        """Calculates surviving timeline operations for assembly (legacy facade)."""
        ops, _ = self.calculate_timeline_structure_with_cuts(words_data, fps, settings)
        return ops

    # ==========================================
    # 5. PROJECT & DATA MANAGEMENT (Data Controller)
    # ==========================================

    def api_delete_clips_by_color(self, color_name, new_timeline=True):
        if self.resolve_handler:
            return self.resolve_handler.delete_clips_by_color(color_name, new_timeline)
        return {"ok": False, "deleted": 0, "timeline_name": "", "error": "DaVinci Resolve not connected"}

    # ==========================================
    # 5b. BWS PROJECT ARCHIVE (v2)
    # ==========================================

    def build_assembly_recipe(self, clean_ops, fps):
        """Build an assembly recipe dict from ops for storage in .bws."""
        if not clean_ops:
            return None
        return {
            "type": "wave_concat",
            "fps": fps,
            "source": "audio/source.flac",
            "ops": [{"s": op["s"], "e": op["e"], "type": op["type"]} for op in clean_ops]
        }

    def execute_assembly_recipe(self, recipe, source_audio_path, output_path):
        """
        Execute an assembly recipe against a source audio file (using exact wave slicing).
        Produces the assembled/cut audio at output_path atomically.
        Returns True on success.
        """
        if not recipe or recipe.get("type") not in ("ffmpeg_concat", "wave_concat"):
            return False

        ops = recipe.get("ops", [])
        fps = float(recipe.get("fps", 24.0) or 24.0)
        if fps <= 0 or not ops or not source_audio_path or not os.path.exists(source_audio_path):
            return False

        import subprocess
        import uuid
        import wave

        temp_dir = self.os_doc.get_temp_folder() if getattr(self, "os_doc", None) else os.path.dirname(os.path.abspath(output_path))
        os.makedirs(temp_dir, exist_ok=True)
        uid = f"{os.getpid()}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        temp_wav_src = os.path.join(temp_dir, f"bws_asm_src_{uid}.wav")
        temp_wav_cut = os.path.join(temp_dir, f"bws_asm_cut_{uid}.wav")
        temp_out = f"{output_path}.{uid}.tmp"
        sub_kwargs = self.os_doc.get_subprocess_kwargs() if getattr(self, "os_doc", None) else {}
        timeout_s = max(120, int(len(ops) * 0.5) + 120)

        try:
            # 1. Decode source (FLAC or other) to WAV
            decode_cmd = [
                self.ffmpeg_cmd, "-nostdin", "-y", "-i", source_audio_path,
                "-acodec", "pcm_s16le", temp_wav_src
            ]
            dec_res = subprocess.run(
                decode_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_s,
                **sub_kwargs,
            )
            if dec_res.returncode != 0 or not os.path.exists(temp_wav_src):
                log_error(f"execute_assembly_recipe: decode failed (rc={dec_res.returncode})")
                return False

            # 2. Slice EXACTLY using wave, clamping fractional FPS rounding safely
            with wave.open(temp_wav_src, 'rb') as w_in:
                params = w_in.getparams()
                nframes = int(params.nframes)
                sr = params.framerate
                with wave.open(temp_wav_cut, 'wb') as w_out:
                    w_out.setparams(params)
                    for op in ops:
                        start_s = float(op['s']) / fps
                        end_s = float(op['e']) / fps
                        start_frame = max(0, min(nframes, int(round(start_s * sr))))
                        end_frame = max(start_frame, min(nframes, int(round(end_s * sr))))
                        frames_to_read = end_frame - start_frame
                        if frames_to_read > 0:
                            w_in.setpos(start_frame)
                            data = w_in.readframes(frames_to_read)
                            w_out.writeframes(data)

            # 3. Encode cut WAV to FLAC atomically
            out_parent = os.path.dirname(os.path.abspath(output_path))
            if out_parent:
                os.makedirs(out_parent, exist_ok=True)
            encode_cmd = [
                self.ffmpeg_cmd, "-nostdin", "-y", "-i", temp_wav_cut,
                "-acodec", "flac", "-compression_level", "5",
                "-f", "flac", temp_out
            ]
            enc_res = subprocess.run(
                encode_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_s,
                **sub_kwargs,
            )
            if enc_res.returncode != 0 or not os.path.exists(temp_out) or os.path.getsize(temp_out) <= 0:
                log_error(f"execute_assembly_recipe: encode failed (rc={enc_res.returncode})")
                return False

            os.replace(temp_out, output_path)
            temp_out = None
            log_info(f"execute_assembly_recipe: wrote {output_path}")
            return True

        except Exception as e:
            log_error(f"execute_assembly_recipe error: {e}")
            return False
        finally:
            for p in (temp_wav_src, temp_wav_cut, temp_out):
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass

    def build_media_inventory(self, source_files):
        """
        Build a media inventory list from source file paths.
        Each entry stores cross-OS basename, size, and a partial 4KB checksum.
        """
        from engine.bws_project import build_media_inventory as _build_inv
        return _build_inv(source_files)

    def verify_and_relocate_media_inventory(self, inventory, search_dirs=None):
        """
        Verify media inventory files and relocate side-by-side files from search_dirs.
        Returns (missing: list, changed: list, relocated: dict).
        """
        from engine.bws_project import verify_and_relocate_media_inventory as _verify_reloc
        return _verify_reloc(inventory, search_dirs=search_dirs)

    def verify_media_inventory(self, inventory, search_dirs=None):
        """
        Verify that all media files from an inventory exist and match.
        Returns (missing: list, changed: list) of inventory entries.
        """
        missing, changed, _ = self.verify_and_relocate_media_inventory(inventory, search_dirs=search_dirs)
        return missing, changed

    def export_source_drt(self, timeline_name):
        """
        Export the source timeline as .drt for bundling into .bws.
        Returns the path to the exported .drt file, or None on failure.
        """
        if not self.resolve_handler or not timeline_name:
            return None
        try:
            if hasattr(self.resolve_handler, 'is_free_21_1_or_newer') and self.resolve_handler.is_free_21_1_or_newer():
                log_info("export_source_drt: Resolve Free 21.1+ detected - DRT export blocked by Blackmagic.")
                return None

            if hasattr(self.resolve_handler, 'is_connected') and not self.resolve_handler.is_connected():
                return None

            from engine.frame_math import sanitize_exchange_basename
            from osdoc import get_resolve_exchange_temp_dir
            temp_dir = get_resolve_exchange_temp_dir(self.os_doc, self.resolve_handler)
            os.makedirs(temp_dir, exist_ok=True)
            safe_name = sanitize_exchange_basename(timeline_name)
            drt_path = os.path.join(temp_dir, f"bws_source_{safe_name}.drt")

            if os.path.exists(drt_path):
                try:
                    os.remove(drt_path)
                except Exception as e:
                    log_error(f"export_source_drt: could not remove existing file: {e}")

            def _register_drt(p):
                if getattr(self, "os_doc", None) and hasattr(self.os_doc, "register_active_temp_path"):
                    try:
                        self.os_doc.register_active_temp_path(p)
                    except Exception:
                        pass

            if getattr(self.resolve_handler, 'backend', None) == 'bridge':
                if hasattr(self.resolve_handler, 'export_timeline_drt'):
                    ok, _ = self.resolve_handler.export_timeline_drt(timeline_name, drt_path)
                    if ok and os.path.exists(drt_path):
                        _register_drt(drt_path)
                        log_info(f"export_source_drt (bridge): exported '{timeline_name}' -> {drt_path} "
                                 f"({os.path.getsize(drt_path)} bytes)")
                        return drt_path
                return None

            project = getattr(self.resolve_handler, 'project', None)
            if not project:
                return None

            target_tl = None
            count = project.GetTimelineCount() or 0
            for i in range(1, count + 1):
                tl = project.GetTimelineByIndex(i)
                if tl and tl.GetName() == timeline_name:
                    target_tl = tl
                    break

            if not target_tl:
                log_error(f"export_source_drt: timeline '{timeline_name}' not found.")
                return None

            export_type = getattr(getattr(self.resolve_handler, 'resolve', None), 'EXPORT_DRT', None)
            if export_type is None:
                log_info("export_source_drt: EXPORT_DRT not available in this Resolve version.")
                return None

            export_ok = target_tl.Export(drt_path, export_type)
            if export_ok and os.path.exists(drt_path):
                _register_drt(drt_path)
                log_info(f"export_source_drt: exported '{timeline_name}' -> {drt_path} "
                         f"({os.path.getsize(drt_path)} bytes)")
                return drt_path
            else:
                log_error("export_source_drt: Export() failed.")
                return None

        except Exception as e:
            log_error(f"export_source_drt error: {e}")
            return None

    def _get_resolve_project_name(self):
        """Get the current DaVinci Resolve project name (Native or Bridge), or empty string."""
        rh = getattr(self, "resolve_handler", None)
        if not rh:
            return ""
        try:
            proj = getattr(rh, "project", None)
            if proj is not None:
                name = proj.GetName()
                if name:
                    return str(name)
        except Exception:
            pass
        try:
            bridge_name = getattr(rh, "bridge_project_name", "")
            if bridge_name:
                return str(bridge_name)
            get_name_fn = getattr(rh, "get_current_project_name", None)
            is_conn_fn = getattr(rh, "is_connected", None)
            if callable(get_name_fn) and (not callable(is_conn_fn) or is_conn_fn()):
                name = get_name_fn()
                if name:
                    return str(name)
        except Exception:
            pass
        return ""

    def _optimize_words_floats(self, words):
        """Round float fields in words list for compact JSON and strip transient UI keys off the GUI thread."""
        from engine.bws_project import optimize_words_for_save
        return optimize_words_for_save(words, strip_audio_path=False)

    # ==========================================
    # 6. WRAPPERS (Logic Orchestration)
    # ==========================================

    def cancel_standalone_subprocess(self):
        """Terminates any active standalone repeat-analysis subprocess cleanly (e.g. on app close)."""
        self._standalone_cancelled = True
        proc = getattr(self, "_active_standalone_proc", None)
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except Exception:
                        proc.kill()
            except Exception:
                pass
            self._active_standalone_proc = None

    def run_standalone_in_subprocess(self, words_data, show_inaudible=True, algo_settings=None, audio_path=None):
        """
        Runs standalone repeat analysis via the permanent `engine/standalone_analyze_runner.py`
        module with a UTF-8 JSON config file so heavy retake detection never contends with the
        Qt GUI GIL. Falls back cleanly to in-process execution if the subprocess fails.
        """
        import time
        import subprocess

        self._standalone_cancelled = False
        self.last_standalone_error = ""

        # Resolve WAV audio path from arguments, words_data[0] metadata, or active engine session
        resolved_audio = audio_path
        if not resolved_audio and words_data and isinstance(words_data[0], dict):
            resolved_audio = words_data[0].get("meta_audio_path")
        if not resolved_audio:
            resolved_audio = getattr(self, "current_analysis_audio_path", None) or getattr(self, "last_audio_path", None)
        if resolved_audio and not os.path.isfile(str(resolved_audio)):
            resolved_audio = None

        def _fallback_in_process():
            pw, cnt = algorithms.analyze_repeats(
                words_data,
                show_inaudible=show_inaudible,
                algo_settings=algo_settings or {},
                audio_path=resolved_audio,
            )
            pw = algorithms.absorb_inaudible_into_repeats(pw)
            return pw, cnt

        unique_name = f"standalone_{os.getpid()}_{int(time.time() * 1000)}"
        cfg_json_path = None
        output_json_path = None
        proc = None
        try:
            output_dir = self.os_doc.get_temp_folder()
            if not isinstance(output_dir, (str, os.PathLike)) or not str(output_dir):
                return _fallback_in_process()
            os.makedirs(output_dir, exist_ok=True)

            cfg_json_path = os.path.join(output_dir, f"{unique_name}_cfg.json")
            output_json_path = os.path.join(output_dir, f"{unique_name}_out.json")
            # INVARIANT: Always execute permanent src/engine/standalone_analyze_runner.py (never write temp .py scripts).
            runner_module_path = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "standalone_analyze_runner.py")
            )

            clean_words = []
            for w in words_data:
                if isinstance(w, dict):
                    clean_w = {}
                    for k, v in w.items():
                        if isinstance(v, (str, int, float, bool, type(None), list, dict)):
                            clean_w[k] = v
                    clean_words.append(clean_w)
                else:
                    clean_words.append(w)

            with open(cfg_json_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "words_data": clean_words,
                        "show_inaudible": bool(show_inaudible),
                        "algo_settings": algo_settings or {},
                        "audio_path": resolved_audio or "",
                        "output_json_path": output_json_path,
                    },
                    f,
                    ensure_ascii=False,
                )

            python_exec = self._get_python_executable()
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            cmd = [python_exec, runner_module_path, "--config", cfg_json_path]

            log_info(f"Running StandaloneAnalysis via permanent runner: {runner_module_path}")
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                **self.os_doc.get_subprocess_kwargs(),
            )
            self._active_standalone_proc = proc
            stdout, _ = proc.communicate()

            if getattr(self, "_standalone_cancelled", False):
                return words_data, 0

            if proc.returncode != 0:
                err_detail = ""
                for ln in (stdout or "").splitlines():
                    if ln.startswith("STANDALONE_ERROR:"):
                        err_detail = ln.split("STANDALONE_ERROR:", 1)[1].strip()
                self.last_standalone_error = err_detail or f"exit_code={proc.returncode}"
                log_error(f"Standalone subprocess failed (falling back in-process):\n{stdout}")
                return _fallback_in_process()

            if not os.path.exists(output_json_path):
                self.last_standalone_error = "missing_output"
                log_error("Standalone subprocess finished but output json not found; falling back in-process.")
                return _fallback_in_process()

            with open(output_json_path, "r", encoding="utf-8") as f:
                payload = json.load(f)

            if isinstance(payload, dict) and "words_data" in payload:
                out_words = payload.get("words_data", words_data)
                out_count = int(payload.get("count", 0) or 0)
                return out_words, out_count
            return _fallback_in_process()
        except Exception as e:
            if getattr(self, "_standalone_cancelled", False):
                return words_data, 0
            self.last_standalone_error = str(e)
            log_error(f"Error launching standalone subprocess (falling back in-process): {e}")
            return _fallback_in_process()
        finally:
            if getattr(self, "_active_standalone_proc", None) is proc:
                self._active_standalone_proc = None
            if cfg_json_path:
                try:
                    os.remove(cfg_json_path)
                except Exception:
                    pass
            if output_json_path:
                try:
                    os.remove(output_json_path)
                except Exception:
                    pass

    def run_standalone_analysis(self, words_data, show_inaudible=True, audio_path=None):
        prefs = self.os_doc.get_all_prefs()
        algo_settings = {
            k: prefs[k]
            for k in (
                'algo_fuzzy_threshold',
                'algo_retake_lookahead',
                'algo_distance_penalty',
                'algo_anchor_depth',
                'algo_standalone_sensitivity',
            )
            if k in prefs
        }
        resolved_audio = audio_path
        if not resolved_audio and words_data and isinstance(words_data[0], dict):
            resolved_audio = words_data[0].get('meta_audio_path')
        if not resolved_audio:
            resolved_audio = getattr(self, 'current_analysis_audio_path', None) or getattr(self, 'last_audio_path', None)

        # Respect unit-test monkeypatches on algorithms.analyze_repeats; run isolated subprocess in production.
        if getattr(algorithms.analyze_repeats, '__module__', '') != 'algorithms':
            processed_words, count = algorithms.analyze_repeats(
                words_data,
                show_inaudible=show_inaudible,
                algo_settings=algo_settings,
                audio_path=resolved_audio,
            )
            processed_words = algorithms.absorb_inaudible_into_repeats(processed_words)
        else:
            processed_words, count = self.run_standalone_in_subprocess(
                words_data,
                show_inaudible=show_inaudible,
                algo_settings=algo_settings,
                audio_path=resolved_audio,
            )

        processed_words = self._enforce_hallucination_status(processed_words)

        # Re-index IDs to prevent UI selection desync after word deletion
        for i, w in enumerate(processed_words):
            w['id'] = i

        return processed_words, count

    def cancel_compare_subprocess(self):
        """Terminates any active script-comparison subprocess cleanly (e.g. on app close)."""
        proc = getattr(self, "_active_compare_proc", None)
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except Exception:
                        proc.kill()
            except Exception:
                pass
            self._active_compare_proc = None

    def run_compare_in_subprocess(self, script_text, words_data, algo_settings=None, mode="linear", audio_path=None, lang=None):
        """
        Runs script comparison via the permanent `engine/script_compare_runner.py` module
        with a UTF-8 JSON config file (never generating executable temp .py scripts).
        """
        import time
        import subprocess
        from engine.script_compare import AnalysisResult

        self.last_compare_error = ""
        unique_name = f"compare_{os.getpid()}_{int(time.time() * 1000)}"
        output_dir = self.os_doc.get_temp_folder()
        os.makedirs(output_dir, exist_ok=True)

        cfg_json_path = os.path.join(output_dir, f"{unique_name}_cfg.json")
        output_json_path = os.path.join(output_dir, f"{unique_name}_out.json")
        # INVARIANT (Point 9): Always execute permanent src/engine/script_compare_runner.py (never write temp .py scripts).
        runner_module_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "script_compare_runner.py")
        )

        # Resolve WAV audio path & language from arguments, words_data[0] metadata, or active engine session
        resolved_audio = audio_path
        if not resolved_audio and words_data and isinstance(words_data[0], dict):
            resolved_audio = words_data[0].get("meta_audio_path")
        if not resolved_audio:
            resolved_audio = getattr(self, "current_analysis_audio_path", None) or getattr(self, "last_audio_path", None)
        if resolved_audio and not os.path.isfile(str(resolved_audio)):
            resolved_audio = None

        resolved_lang = lang
        if not resolved_lang and words_data and isinstance(words_data[0], dict):
            resolved_lang = words_data[0].get("meta_language")

        clean_words = []
        for w in words_data:
            clean_w = {}
            for k, v in w.items():
                if isinstance(v, (str, int, float, bool, type(None), list, dict)):
                    clean_w[k] = v
            clean_words.append(clean_w)

        with open(cfg_json_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "script_text": script_text,
                    "words_data": clean_words,
                    "algo_settings": algo_settings or {},
                    "mode": mode,
                    "audio_path": resolved_audio or "",
                    "lang": resolved_lang or "",
                    "output_json_path": output_json_path,
                },
                f,
                ensure_ascii=False,
            )

        python_exec = self._get_python_executable()
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        cmd = [python_exec, runner_module_path, "--config", cfg_json_path]

        log_info(f"Running CompareEngine via permanent runner: {runner_module_path}")
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                **self.os_doc.get_subprocess_kwargs(),
            )
            self._active_compare_proc = proc
            stdout, _ = proc.communicate()

            if proc.returncode != 0:
                err_detail = ""
                for ln in (stdout or "").splitlines():
                    if ln.startswith("COMPARE_ERROR:"):
                        err_detail = ln.split("COMPARE_ERROR:", 1)[1].strip()
                self.last_compare_error = err_detail or f"exit_code={proc.returncode}"
                log_error(f"Compare subprocess failed:\n{stdout}")
                return words_data

            if not os.path.exists(output_json_path):
                self.last_compare_error = "missing_output"
                log_error("Compare subprocess finished but output json not found.")
                return words_data

            with open(output_json_path, "r", encoding="utf-8") as f:
                payload = json.load(f)

            if isinstance(payload, dict):
                out_words = payload.get("words_data", words_data)
                missing_idx = payload.get("missing_indices", [])
                align_mode = payload.get("alignment_mode", mode)
                return AnalysisResult(out_words, missing_indices=missing_idx, alignment_mode=align_mode)
            return AnalysisResult(payload)
        except Exception as e:
            self.last_compare_error = str(e)
            log_error(f"Error launching compare subprocess: {e}")
            return words_data
        finally:
            if getattr(self, "_active_compare_proc", None) is proc:
                self._active_compare_proc = None
            try:
                os.remove(cfg_json_path)
            except Exception:
                pass
            try:
                os.remove(output_json_path)
            except Exception:
                pass

    def run_comparison_analysis(self, script_text, words_data):
        prefs = self.os_doc.get_all_prefs()
        algo_settings = {
            k: prefs[k]
            for k in (
                "algo_fuzzy_threshold",
                "algo_retake_lookahead",
                "algo_distance_penalty",
                "algo_anchor_depth",
            )
            if k in prefs
        }
        # INVARIANT (Point 9, Decision 2A): Both post-transcription auto-compare and manual
        # Analyze (Compare) enable Phase G technical token merging (protecting locks/edits/manual colors).
        algo_settings["run_phase_g"] = True

        result_words = self.run_compare_in_subprocess(
            script_text, words_data, algo_settings=algo_settings
        )

        final_words = algorithms.absorb_inaudible_into_repeats(result_words)
        final_words = self._enforce_hallucination_status(final_words)

        for i, w in enumerate(final_words):
            w["id"] = i

        return final_words

    # ==========================================
    # 7. ASSEMBLY ORCHESTRATION (THE COMPOUND FIX)
    # ==========================================

    def start_timeline_generation(self, words_data, settings, callbacks):
        import threading
        
        def runner():
            result = self.assemble_timeline(
                words_data,
                settings,
                callback_status=callbacks.get('on_status'),
                callback_progress=callbacks.get('on_progress')
            )
            
            if isinstance(result, tuple):
                success, warning = result
            else:
                success, warning = result, None
            
            if success:
                if callbacks.get('on_success'):
                    try:
                        callbacks['on_success'](warning)
                    except TypeError:
                         callbacks['on_success']()
            else:
                if callbacks.get('on_error'): callbacks['on_error']("Assembly failed. Check logs.")

        t = threading.Thread(target=runner, daemon=True)
        t.start()

    def assemble_timeline(self, words_data, settings, callback_status=None, callback_progress=None):
        """
        3-TIER ASSEMBLY PIPELINE:

        TIER 1 — DRT (primary): Export source timeline as native .drt,
        modify SeqContainer XML (Start/Duration/In only), reimport.
        Preserves 100% of DaVinci-specific data.

        TIER 2 — FCP7 XML (fallback): Export as FCP7 XML, apply ops,
        reimport.  Handles most clip types but loses some DaVinci specifics.

        TIER 3 — AppendToTimeline (emergency): Legacy clip-by-clip method.
        Used only when both DRT and XML paths fail completely.
        """
        warning_code = None

        def set_status(msg):
            if callback_status: callback_status(msg)
            else: log_info(msg)

        def set_progress(val):
            if callback_progress: callback_progress(val)

        try:
            set_status(self.txt("status_assembly_init"))
            set_progress(-1)

            source_snapshot   = settings.get("source_snapshot") or {}
            source_file       = source_snapshot.get("source_file") or settings.get("source_file")

            # -- STANDALONE MEDIA FILE ASSEMBLY (SEAMLESS / DIRECT CUT) --------
            source_files_list = list(source_snapshot.get("source_files") or settings.get("source_files") or [])
            direct_accurate = bool(settings.get("direct_cut_accurate"))
            if (len(source_files_list) > 1 or (direct_accurate and source_files_list)) or (
                source_file and os.path.isfile(source_file) and direct_accurate
            ):
                import assembler
                clips_info = list(settings.get("clips_info") or [])
                if not clips_info:
                    paths_to_probe = [p for p in source_files_list if p and os.path.isfile(p)]
                    if not paths_to_probe and source_file and os.path.isfile(source_file):
                        paths_to_probe = [source_file]
                    if paths_to_probe:
                        clips_info = self.probe_media_files(paths_to_probe)
                if clips_info:
                    first_clip = clips_info[0]
                    raw_fps = settings.get("fps") or first_clip.get("fps") or 24.0
                    fps = get_exact_fps(raw_fps)
                    width = int(settings.get("width") or first_clip.get("width") or 1920)
                    height = int(settings.get("height") or first_clip.get("height") or 1080)
                    calc_settings = dict(settings)
                    clean_ops = self.calculate_timeline_structure(words_data, fps, calc_settings)
                    base_p = first_clip.get("original_path") or first_clip.get("path") or source_file or "output.mp4"
                    base, ext = os.path.splitext(base_p)
                    any_vid = any(c.get("has_video") for c in clips_info)
                    default_ext = ".mp4" if any_vid else (ext or ".wav")
                    output_path = settings.get("output_path") or f"{base}_cut{default_ext}"
                    ok, res_path = assembler.assemble_direct_media(
                        clips_info=clips_info,
                        ops=clean_ops,
                        output_path=output_path,
                        fps=fps,
                        width=width,
                        height=height,
                        temp_dir=self.os_doc.get_temp_folder(),
                        callback_status=set_status,
                        callback_progress=set_progress,
                        ffmpeg_cmd=self.ffmpeg_cmd,
                    )
                    if ok:
                        return True, None, res_path, clean_ops
                    return False, res_path, None, None

            if source_file and os.path.isfile(source_file):
                log_info(f"assemble_timeline: Standalone file assembly via Seamless Cut -> '{source_file}'")
                fps = get_exact_fps(self._get_file_fps(source_file))
                calc_settings = dict(settings)
                clean_ops = self.calculate_timeline_structure(words_data, fps, calc_settings)

                base, ext = os.path.splitext(source_file)
                output_path = settings.get("output_path") or f"{base}_cut{ext}"

                import assembler
                ok, res_path = assembler.assemble_via_seamless_cut(
                    source_file=source_file,
                    ops=clean_ops,
                    output_path=output_path,
                    fps=fps,
                    temp_dir=self.os_doc.get_temp_folder(),
                    callback_status=set_status,
                    callback_progress=set_progress,
                    ffmpeg_cmd=self.ffmpeg_cmd
                )
                if ok:
                    return True, None, res_path, clean_ops
                else:
                    return False, res_path, None, None

            # ── DAVINCI RESOLVE TIMELINE ASSEMBLY (DRT / XML) ─────────────────
            self.resolve_handler.refresh_context()
            if not self.resolve_handler.is_connected():
                log_error("No active timeline found.")
                return False, None, None, None

            original_tl_name = source_snapshot.get("timeline_name") or settings.get("original_timeline_name")
            if not original_tl_name:
                if self.resolve_handler.timeline:
                    original_tl_name = self.resolve_handler.timeline.GetName()
                elif hasattr(self.resolve_handler, 'bridge_timeline_name'):
                    original_tl_name = self.resolve_handler.bridge_timeline_name
                log_info(f"assemble_timeline: No source snapshot, using active: '{original_tl_name}'")
            else:
                log_info(f"assemble_timeline: Source snapshot → '{original_tl_name}'")

            track_indices = source_snapshot.get("track_indices") or []

            # ── SOURCE TIMELINE INSPECTION (single pass) ──────────────────────
            # Determine: audio_only_mode, a_track_count, for later use.
            context_type  = "video"  # default
            a_tracks, v_tracks = self.resolve_handler.get_timeline_tracks(original_tl_name)
            a_track_count = len(a_tracks)
            if self.resolve_handler.project:
                try:
                    count = self.resolve_handler.project.GetTimelineCount()
                    for i in range(1, count + 1):
                        tl = self.resolve_handler.project.GetTimelineByIndex(i)
                        if tl and tl.GetName() == original_tl_name:
                            v_count       = tl.GetTrackCount("video")
                            v_has_clips   = False
                            for vi in range(1, v_count + 1):
                                if tl.GetItemListInTrack("video", vi):
                                    v_has_clips = True
                                    break
                            if not v_has_clips:
                                context_type = "audio"
                            break
                except Exception:
                    pass
            elif len(v_tracks) == 0:
                context_type = "audio"
            audio_only_mode = (context_type == "audio")

            # ── AUDIO CAP: determine true end of selected tracks ──────────────
            audio_end_cap_s = None

            all_tracks_selected = (not track_indices) or (
                a_track_count > 0 and len(track_indices) >= a_track_count
            )

            if track_indices and not all_tracks_selected:
                audio_end_cap_s = self.resolve_handler.get_selected_tracks_end_seconds(
                    original_tl_name, track_indices
                )
                if audio_end_cap_s:
                    log_info(f"assemble_timeline: audio cap at {audio_end_cap_s:.3f}s")

            # -- CALCULATE CUTS ------------------------------------------------
            set_status(self.txt("status_calc_cuts"))
            if hasattr(self.resolve_handler, 'get_timeline_fps'):
                fps = self.resolve_handler.get_timeline_fps(original_tl_name)
            else:
                fps = self.resolve_handler.fps
            calc_settings = dict(settings)
            if audio_end_cap_s:
                calc_settings["audio_end_cap_s"] = audio_end_cap_s
            clean_ops = self.calculate_timeline_structure(words_data, fps, calc_settings)
            if not clean_ops:
                log_warn("assemble_timeline: clean_ops is empty - aborting assembly before Resolve export/import.")
                return False, "empty_ops", None, None
            time.sleep(0.05)

            # -- NAME FOR NEW TIMELINE -----------------------------------------
            clean_name, next_idx = self.resolve_handler.get_next_badwords_edit_index(original_tl_name)
            new_tl_name = f"{clean_name} BadWords Edit {next_idx}"
            safe_name = sanitize_exchange_basename(new_tl_name)

            from osdoc import get_resolve_exchange_temp_dir
            temp_dir = get_resolve_exchange_temp_dir(self.os_doc, self.resolve_handler)
            os.makedirs(temp_dir, exist_ok=True)

            # ── LOAD SETTINGS ─────────────────────────────────────────────────
            import config
            prefs = self.os_doc.get_all_prefs()
            preserve_track_order = bool(prefs.get(
                "xml_preserve_track_order",
                config.DEFAULT_SETTINGS["xml_preserve_track_order"]
            ))
            # auto_del is already baked into clean_ops by calculate_timeline_structure().
            # No need to pass it further down the XML pipeline.

            audio_track_filter = None
            video_track_filter = None

            track_config = source_snapshot.get('assembly_track_config')
            if track_config:
                amode = track_config.get('audio_mode', 'all')
                if amode == 'tr':
                    audio_track_filter = track_indices if track_indices else None
                elif amode == 'cust':
                    audio_track_filter = track_config.get('audio_custom', [])

                vmode = track_config.get('video_mode', 'all')
                if vmode == 'none':
                    video_track_filter = []
                elif vmode == 'cust':
                    video_track_filter = track_config.get('video_custom', [])

            # ══════════════════════════════════════════════════════════════════
            # TIER 1 — PRIMARY: NATIVE .drt ASSEMBLY
            # Preserves 100% of DaVinci-specific data (adjustment clips,
            # generators, Fusion comps, color grading, all binary metadata).
            # ══════════════════════════════════════════════════════════════════
            drt_success = False
            drt_tl_name = None

            try:
                import assembler

                # In DaVinci Resolve Free 21.1+, DRT export is blocked by Blackmagic and causes a 30s hang.
                # Skip DRT immediately and go straight to XML assembly.
                # Also respect the user's explicit DRT vs XML selection in Settings:
                # link_av_clips / link_all_cut_tracks are XML-only options (dimmed when DRT is selected)
                # and must NEVER silently override an explicit DRT choice.
                skip_drt = False
                asm_method = str(prefs.get("timeline_assembly_method", "")).strip().lower()
                if os.environ.get("BADWORDS_FORCE_XML") == "1":
                    force_xml = True
                elif asm_method == "drt":
                    force_xml = False
                elif asm_method == "xml":
                    force_xml = True
                else:
                    force_xml = bool(prefs.get("force_xml_assembly", False))

                if force_xml:
                    log_info("assemble_timeline: XML assembly selected (force_xml_assembly / timeline_assembly_method=xml) - bypassing DRT path directly to XML.")
                    skip_drt = True
                elif hasattr(self.resolve_handler, 'is_free_21_1_or_newer') and self.resolve_handler.is_free_21_1_or_newer():
                    log_info("assemble_timeline: Resolve Free 21.1+ detected - bypassing DRT path directly to TIER 2 XML.")
                    skip_drt = True
                elif hasattr(self.resolve_handler, 'can_use_drt'):
                    if not self.resolve_handler.can_use_drt(original_tl_name):
                        log_info("assemble_timeline: DRT probe unavailable/blocked - bypassing DRT directly to TIER 2 XML.")
                        skip_drt = True

                if not skip_drt:
                    set_status(self.txt("status_assembly_drt_build"))
                    set_progress(-1)
                    log_info("assemble_timeline: TIER 1 — attempting DRT primary path...")
                    drt_ok, drt_colors, drt_name = assembler.assemble_via_drt(
                        self.resolve_handler,
                        original_tl_name,
                        clean_ops,
                        new_tl_name,
                        audio_only_mode=audio_only_mode,
                        audio_track_filter=audio_track_filter,
                        video_track_filter=video_track_filter,
                        preserve_track_order=preserve_track_order,
                        temp_dir=temp_dir,
                        status_cb=lambda step: set_status(self.txt("status_assembly_drt_import")) if step == "import" else None
                    )

                    if drt_ok and drt_name:
                        drt_success = True
                        drt_tl_name = drt_name
                        log_info(f"assemble_timeline: DRT path succeeded → '{drt_tl_name}'")

                        # Apply / verify clip colors
                        set_status(self.txt("status_assembly_colors"))
                        self.resolve_handler.reapply_clip_colors(drt_tl_name, drt_colors or {})
                        new_tl_name = drt_tl_name
                    else:
                        log_error("assemble_timeline: DRT path failed, falling to TIER 2 (XML)...")

            except Exception as drt_err:
                log_error(f"assemble_timeline: DRT path exception: {drt_err}")
                import traceback as _tb
                log_error(_tb.format_exc())

            # ──────────────────────────────────────────────────────────────────
            # TIER 2 — FCP7 XML ASSEMBLY
            # Exports source timeline XML, slices clips at subframe precision,
            # and re-imports the assembled cut timeline cleanly without nesting.
            # ──────────────────────────────────────────────────────────────────
            xml_success = False
            xml_tl_name = None

            if not drt_success:
                src_xml_path = os.path.join(temp_dir, f"bw_src_{safe_name}.xml")
                cut_xml_path = os.path.join(temp_dir, f"bw_cut_{safe_name}.xml")
                try:
                    set_status(self.txt("status_assembly_xml_build"))
                    set_progress(-1)
                    time.sleep(0.05)
                    log_info("assemble_timeline: TIER 2 — attempting FCP7 XML path...")
                    export_ok = self.resolve_handler.export_timeline_xml(
                        original_tl_name, src_xml_path
                    )
                    time.sleep(0.05)
                    if not export_ok:
                        log_error("assemble_timeline: source XML export failed.")
                    else:
                        # Get the authoritative timeline start frame from Resolve API
                        # (same as DRT path uses target_tl.GetStartFrame())
                        try:
                            tl_start_frame = self.resolve_handler.get_timeline_start_frame(original_tl_name)
                        except TypeError:
                            tl_start_frame = self.resolve_handler.get_timeline_start_frame()
                        audio_track_subtypes = self.resolve_handler.get_audio_track_subtypes(original_tl_name)
                        link_av = settings.get("link_av_clips", True)
                        link_all = settings.get("link_all_cut_tracks", False)
                        ok_cut, color_schedule = self.resolve_handler.apply_ops_cuts_to_timeline_xml(
                            src_xml_path, clean_ops, cut_xml_path,
                            audio_only_mode=audio_only_mode,
                            tl_start_frame=tl_start_frame,
                            audio_track_filter=audio_track_filter,
                            video_track_filter=video_track_filter,
                            preserve_track_order=preserve_track_order,
                            link_av_clips=link_av,
                            link_all_tracks=link_all,
                            audio_track_subtypes=audio_track_subtypes,
                            new_timeline_name=new_tl_name,
                        )
                        time.sleep(0.05)

                        if ok_cut:
                            set_status(self.txt("status_assembly_xml_import"))
                            set_progress(-1)

                            if self.resolve_handler.backend == 'bridge':
                                ok_imp = self.resolve_handler.import_timeline_xml(cut_xml_path, new_tl_name)
                                if ok_imp:
                                    xml_tl_name = getattr(self.resolve_handler, '_last_imported_timeline_name', None) or new_tl_name
                                    xml_success = True
                                    log_info(f"assemble_timeline: XML import OK (bridge) -> '{xml_tl_name}'")
                                    set_status(self.txt("status_assembly_colors"))
                                    self.resolve_handler.reapply_clip_colors(xml_tl_name, color_schedule)
                                    new_tl_name = xml_tl_name
                                else:
                                    log_error("assemble_timeline: import_timeline_xml (bridge) failed.")
                            else:
                                root_folder = self.resolve_handler.media_pool.GetRootFolder()
                                if root_folder:
                                    self.resolve_handler.media_pool.SetCurrentFolder(root_folder)

                                initial_tl_count = 0
                                try:
                                    initial_tl_count = int(self.resolve_handler.project.GetTimelineCount() or 0)
                                except Exception:
                                    initial_tl_count = 0

                                new_tl = self.resolve_handler.media_pool.ImportTimelineFromFile(
                                    cut_xml_path,
                                    {"timelineName": new_tl_name, "importSourceClips": True},
                                )
                                if not new_tl:
                                    new_tl = self.resolve_handler.media_pool.ImportTimelineFromFile(
                                        cut_xml_path,
                                        {"timelineName": new_tl_name, "importSourceClips": False},
                                    )
                                if not new_tl:
                                    new_tl = self.resolve_handler.media_pool.ImportTimelineFromFile(
                                        cut_xml_path,
                                        {"timelineName": new_tl_name},
                                    )
                                if not new_tl:
                                    try:
                                        cur_cnt = int(self.resolve_handler.project.GetTimelineCount() or 0)
                                    except Exception:
                                        cur_cnt = initial_tl_count
                                    if cur_cnt == initial_tl_count:
                                        new_tl = self.resolve_handler.media_pool.ImportTimelineFromFile(cut_xml_path)
                                time.sleep(0.05)

                                if new_tl:
                                    actual_name = new_tl.GetName()
                                    log_info(f"assemble_timeline: XML import OK -> '{actual_name}'")
                                    xml_tl_name = actual_name
                                    try:
                                        self.resolve_handler.project.SetCurrentTimeline(new_tl)
                                        self.resolve_handler.timeline = new_tl
                                    except Exception:
                                        pass
                                    bw_bin = self.resolve_handler.get_badwords_root_bin()
                                    if bw_bin:
                                        try:
                                            tl_item = self.resolve_handler.find_timeline_item_recursive(
                                                self.resolve_handler.media_pool.GetRootFolder(), actual_name
                                            )
                                            if tl_item:
                                                self.resolve_handler.media_pool.MoveClips([tl_item], bw_bin)
                                        except Exception as move_err:
                                            log_warn(f"assemble_timeline: MoveClips error: {move_err}")

                                    set_status(self.txt("status_assembly_colors"))
                                    self.resolve_handler.reapply_clip_colors(xml_tl_name, color_schedule)
                                    xml_success = True
                                    new_tl_name = xml_tl_name
                                else:
                                    log_error("assemble_timeline: ImportTimelineFromFile returned None.")
                                    try:
                                        import shutil as _sh
                                        diag_path = os.path.join(temp_dir, "last_failed_import.xml")
                                        _sh.copy2(cut_xml_path, diag_path)
                                        log_warn(f"assemble_timeline: saved failing XML snapshot to {diag_path}")
                                    except Exception:
                                        pass
                        else:
                            log_error("assemble_timeline: apply_ops_cuts_to_timeline_xml failed.")
                except Exception as xml_err:
                    log_error(f"assemble_timeline: XML path exception: {xml_err}")
                    import traceback as _tb
                    log_error(_tb.format_exc())
                finally:
                    for _p in [src_xml_path, cut_xml_path]:
                        try:
                            if os.path.exists(_p): os.remove(_p)
                        except Exception: pass

            # ──────────────────────────────────────────────────────────────────
            # TIER 3 — FALLBACK: Nested Timeline Slice Assembly
            # Triggered ONLY if DRT and XML paths failed.
            # ──────────────────────────────────────────────────────────────────
            tier3_success = False
            if not drt_success and not xml_success:
                try:
                    log_info(f"assemble_timeline: TIER 3 — Fallback nested slice assembly for '{original_tl_name}' -> '{new_tl_name}'...")
                    ok_nested = self.resolve_handler.assemble_nested_timeline(original_tl_name, new_tl_name, clean_ops)
                    if ok_nested:
                        tier3_success = True
                        log_info(f"assemble_timeline: Nested assembly OK → '{new_tl_name}'")
                    else:
                        log_error("assemble_timeline: assemble_nested_timeline fallback failed.")
                except Exception as nested_err:
                    log_error(f"assemble_timeline: Nested assembly exception: {nested_err}")

            # ──────────────────────────────────────────────────────────────────
            # TIER 4 — EMERGENCY FALLBACK: Legacy AppendToTimeline
            # Triggered ONLY if DRT, XML, and Nested paths failed.
            # ──────────────────────────────────────────────────────────────────
            if not drt_success and not xml_success and not tier3_success:
                log_error("assemble_timeline: !! EMERGENCY FALLBACK — AppendToTimeline !!")
                log_error("assemble_timeline: XML path failed. Using legacy method.")

                # For fallback we need a source_item (old logic)
                source_tl_for_fallback = original_tl_name
                if track_indices and not all_tracks_selected:
                    # Try to create filtered TL as before (old code reused)
                    try:
                        from osdoc import get_resolve_exchange_temp_dir
                        tmp_dir = get_resolve_exchange_temp_dir(self.os_doc, self.resolve_handler)
                        os.makedirs(tmp_dir, exist_ok=True)
                        s_safe = "".join(c for c in original_tl_name
                                         if c.isalnum() or c in '_-')
                        raw_xml      = os.path.join(tmp_dir, f"bw_raw_{s_safe}.xml")
                        filtered_xml = os.path.join(tmp_dir, f"bw_filtered_{s_safe}.xml")
                        if self.resolve_handler.export_timeline_xml(original_tl_name, raw_xml):
                            if self.resolve_handler.filter_xml_tracks(raw_xml, filtered_xml, track_indices):
                                fl_name = self.resolve_handler.import_xml_as_timeline(
                                    filtered_xml, original_tl_name, audio_only_mode=audio_only_mode
                                )
                                if fl_name:
                                    source_tl_for_fallback = fl_name
                    except Exception as fb_xml_err:
                        log_error(f"assemble_timeline: Fallback XML pre-filter: {fb_xml_err}")

                set_status(self.txt("status_assembly_source"))
                source_item, fb_context = self.resolve_handler.get_optimal_source_item(
                    source_tl_for_fallback
                )
                if not source_item:
                    log_error("assemble_timeline: Fallback also failed — no source item.")
                    return False, None, None, None

                audio_only_mode = (fb_context == "audio")

                # Re-compute edit name (may have been taken if XML partially worked)
                fb_name, fb_idx = self.resolve_handler.get_next_badwords_edit_index(original_tl_name)
                fb_tl_name = f"{fb_name} BadWords Edit {fb_idx}"

                def fb_progress(current, total):
                    set_progress(int((current / max(1, total)) * 100))
                    set_status(f"{self.txt('status_assembly_clips')} {current}/{total}...")

                set_status(self.txt("status_assembly_resolve"))
                fb_ok = self.resolve_handler.generate_timeline_from_ops(
                    clean_ops, source_item, fb_tl_name,
                    audio_only_mode=audio_only_mode,
                    progress_callback=fb_progress
                )
                if not fb_ok:
                    log_error("assemble_timeline: Emergency fallback also failed.")
                    return False, None, None, None

                new_tl_name = fb_tl_name
                log_info(f"assemble_timeline: Fallback succeeded → '{new_tl_name}'")

            # ── Activate newly assembled timeline & return to Edit page ──────
            try:
                if new_tl_name and self.resolve_handler:
                    self.resolve_handler.set_current_timeline(new_tl_name)
                if self.resolve_handler and self.resolve_handler.resolve:
                    self.resolve_handler.resolve.OpenPage("edit")
            except Exception as nav_err:
                log_error(f"assemble_timeline: post-assembly navigation error: {nav_err}")

            import gc
            gc.collect()

            set_progress(100)
            return True, warning_code, new_tl_name, clean_ops

        except Exception as e:
            log_error(f"Assembly Critical Error: {e}")
            traceback.print_exc()
            return False, None, None, None
