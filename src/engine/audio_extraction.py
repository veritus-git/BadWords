#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: audio_extraction.py
ROLE: Core Engine
DESCRIPTION:
Module for audio track extraction and conversion using FFmpeg.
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
from osdoc import log_info, log_error

class AudioExtractionMixin:
    def _run_ffmpeg_with_progress(
        self,
        cmd,
        expected_dur_s: float = 0.0,
        progress_callback=None,
        is_cancelled_cb=None,
        pct_start: float = 0.0,
        pct_end: float = 100.0,
    ) -> tuple[bool, str]:
        """
        Runs an FFmpeg command with `-progress pipe:1`, streaming monotonic progress updates
        and supporting immediate subprocess termination on cancel.
        Returns (success: bool, stderr_tail: str).
        """
        sp_kwargs = self.os_doc.get_subprocess_kwargs() if hasattr(self.os_doc, "get_subprocess_kwargs") else {}
        is_cancel = is_cancelled_cb or getattr(self, "_is_analysis_cancelled", None)
        last_pct = -1

        def _emit(p_val: int):
            nonlocal last_pct
            clamped = max(0, min(100, int(p_val)))
            if clamped > last_pct:
                last_pct = clamped
                if progress_callback:
                    try:
                        progress_callback(clamped)
                    except Exception:
                        pass

        # Insert `-progress pipe:1` right after executable if not already present
        full_cmd = list(cmd)
        if "-progress" not in full_cmd:
            full_cmd[1:1] = ["-progress", "pipe:1"]

        proc = None
        stderr_chunks = []

        def _drain_stderr(pipe):
            try:
                for ln in iter(pipe.readline, ""):
                    if len(stderr_chunks) < 120:
                        stderr_chunks.append(ln)
                    else:
                        stderr_chunks.pop(0)
                        stderr_chunks.append(ln)
            except Exception:
                pass

        try:
            proc = subprocess.Popen(
                full_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                **sp_kwargs,
            )
            if hasattr(self, "_register_subprocess"):
                try:
                    self._register_subprocess(proc)
                except Exception:
                    pass
            t_err = threading.Thread(target=_drain_stderr, args=(proc.stderr,), daemon=True)
            t_err.start()

            cancelled = False
            if proc.stdout is not None:
                for raw_line in iter(proc.stdout.readline, ""):
                    if callable(is_cancel) and is_cancel():
                        cancelled = True
                        break
                    if expected_dur_s and expected_dur_s > 0.0 and hasattr(self, "_parse_ffmpeg_out_time_seconds"):
                        out_t = self._parse_ffmpeg_out_time_seconds(raw_line)
                        if out_t is not None:
                            frac = min(1.0, max(0.0, out_t / float(expected_dur_s)))
                            mapped = pct_start + frac * (pct_end - pct_start)
                            _emit(int(min(pct_end, mapped)))
            if cancelled or (callable(is_cancel) and is_cancel()):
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
                t_err.join(timeout=0.5)
                return False, "cancelled"

            rc = proc.wait()
            t_err.join(timeout=1.0)
            err_tail = "".join(stderr_chunks)[-400:]
            return (rc == 0), err_tail
        except Exception as e:
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait()
                except Exception:
                    pass
            return False, str(e)
        finally:
            if proc is not None:
                for s in (proc.stdout, proc.stderr):
                    if s is not None:
                        try:
                            s.close()
                        except Exception:
                            pass

    def normalize_audio(self, input_path):
        """
        Legacy compatibility helper (not used by the P10/P85 silence track or ASR v2).
        Preserved for backwards compatibility with any external caller/test.
        """
        base, ext = os.path.splitext(input_path)
        norm_path = base + "_norm" + ext
        filter_chain = (
            "highpass=f=80, "
            "acompressor=threshold=-15dB:ratio=2:attack=10:release=50"
        )
        cmd = [self.ffmpeg_cmd, "-y", "-nostdin", "-i", input_path, "-af", filter_chain,
               "-ar", "48000", "-ac", "1", norm_path]
        try:
            subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=True, **self.os_doc.get_subprocess_kwargs())
            return norm_path
        except Exception as e:
            log_error(f"normalize_audio: FFmpeg failed, returning original: {e}")
            return input_path

    def clear_silence_profile_cache(self):
        """Drops the cached in-memory SilenceProfile (called on session reset)."""
        self._silence_profile_cache = None

    def get_or_build_silence_profile(
        self,
        audio_path: str,
        use_vad: bool = True,
        total_duration_hint: float = None,
        progress_callback=None,
        is_cancelled_cb=None,
    ):
        """
        Returns a cached `SilenceProfile` (highpass=80 Hz + 20 ms RMS + P10/P85 + optional Silero VAD)
        for `audio_path`, computing it once via bounded streaming if not cached or modified.
        """
        from engine.silence_detector import compute_silence_profile

        if not audio_path or not os.path.isfile(audio_path):
            return None
        try:
            st = os.stat(audio_path)
            cache_key = (os.path.abspath(audio_path), int(st.st_size), float(st.st_mtime))
        except OSError:
            return None

        cached = getattr(self, "_silence_profile_cache", None)
        if cached is not None:
            c_key, c_prof = cached
            # Reuse cached profile if same file and (VAD not requested OR VAD already present)
            if c_key == cache_key and (not use_vad or c_prof.vad_probs is not None):
                return c_prof

        ff_cmd = self._get_ffmpeg_cmd() if hasattr(self, "_get_ffmpeg_cmd") else getattr(self, "ffmpeg_cmd", "ffmpeg")
        sp_kw = self.os_doc.get_subprocess_kwargs() if hasattr(self.os_doc, "get_subprocess_kwargs") else {}
        models_dir = getattr(self, "models_dir", None)
        cancel_fn = is_cancelled_cb or getattr(self, "_is_analysis_cancelled", None)
        reg_fn = getattr(self, "_register_subprocess", None)

        prof = compute_silence_profile(
            audio_path,
            ffmpeg_cmd=ff_cmd,
            sp_kwargs=sp_kw,
            models_dir=models_dir,
            use_vad=use_vad,
            total_duration_hint=total_duration_hint,
            is_cancelled_cb=cancel_fn,
            progress_callback=progress_callback,
            register_proc_cb=reg_fn,
        )
        if prof is not None:
            self._silence_profile_cache = (cache_key, prof)
        return prof

    def detect_silence_v2(
        self,
        audio_path: str,
        threshold_db: float = -42.0,
        min_dur: float = 0.2,
        auto_threshold: bool = True,
        use_vad_guard: bool = True,
        total_duration_hint: float = None,
        progress_callback=None,
        is_cancelled_cb=None,
    ) -> tuple[list, dict]:
        """
        Dedicated P10/P85 silence detector (highpass 80 Hz + hysteresis + optional Silero VAD).
        Does NOT modify raw audio used by ASR v2 or preview playback.
        Returns (raw_silence_ranges, metadata_dict).
        """
        from engine.silence_detector import detect_silence_from_profile

        prof = self.get_or_build_silence_profile(
            audio_path,
            use_vad=use_vad_guard,
            total_duration_hint=total_duration_hint,
            progress_callback=progress_callback,
            is_cancelled_cb=is_cancelled_cb,
        )
        if prof is None:
            # Emergency fallback to hardened FFmpeg silencedetect if profile could not be built
            fallback_ranges = self.detect_silence(audio_path, threshold_db, min_dur)
            return fallback_ranges, {
                "auto_threshold_db": float(threshold_db),
                "noise_floor_db": None,
                "speech_p85_db": None,
                "threshold_used_db": float(threshold_db),
                "auto_mode": bool(auto_threshold),
                "vad_guard_active": False,
            }

        eff_thr = float(prof.auto_threshold_db) if auto_threshold else float(threshold_db)
        ranges = detect_silence_from_profile(
            prof,
            threshold_db=eff_thr,
            min_dur=min_dur,
            use_vad_guard=bool(use_vad_guard),
        )
        meta = {
            "auto_threshold_db": float(prof.auto_threshold_db),
            "noise_floor_db": float(prof.noise_floor_db),
            "speech_p85_db": float(prof.speech_p85_db),
            "threshold_used_db": float(eff_thr),
            "auto_mode": bool(auto_threshold),
            "vad_guard_active": bool(use_vad_guard and prof.vad_probs is not None),
        }
        return ranges, meta

    def _extract_audio_direct(
        self,
        source_info,
        output_wav_path,
        callback_status=None,
        progress_callback=None,
        is_cancelled_cb=None,
    ):
        """
        Extracts and concatenates audio directly from source file(s) using FFmpeg,
        bypassing DaVinci Resolve render. The source file is NEVER modified -
        we write to output_wav_path (a temp file).

        NOTE: Resolve clip effects (EQ, gain, normalisation) are intentionally
        NOT applied here. Raw source audio is better for Whisper transcription
        accuracy, as Resolve processing may introduce compression artefacts that
        confuse VAD and silence detection.

        Supports:
          single_uncut            -> simple -ss / -t trim
          single_source_multicopy -> filter_complex atrim+concat per clip
          multi_source            -> filter_complex atrim+concat across multiple source files

        Returns True on success, False on failure.
        """
        mode         = source_info.get("mode")
        source_file  = source_info.get("source_file")
        source_files = source_info.get("source_files") or ([source_file] if source_file else [])
        clips        = source_info.get("clips", [])  # [{src_in_s, duration_s, tl_start_s, file_path}, ...]

        if not clips or (not source_file and not source_files and not any(c.get("file_path") for c in clips)):
            log_error("_extract_audio_direct: missing source_file or clips.")
            return False

        if callback_status:
            callback_status(self.txt("status_direct_source"))

        expected_dur_s = sum(max(0.0, float(c.get("duration_s", 0.0) or 0.0)) for c in clips)

        try:
            first_tl_start_s = max(0.0, float(clips[0].get("tl_start_s", 0.0) or 0.0))
            if len(clips) == 1 and first_tl_start_s <= 0.001:
                # Single uncut clip at timeline start: direct trim (zero overhead)
                c = clips[0]
                clip_fp = c.get("file_path") or source_file or (source_files[0] if source_files else None)
                if not clip_fp or not os.path.isfile(clip_fp):
                    log_error(f"_extract_audio_direct: source file missing on disk: '{clip_fp}'")
                    return False
                in_s = c["src_in_s"]
                dur_s = c["duration_s"]
                log_info(f"[DirectAudio] single_uncut: in={in_s:.3f}s dur={dur_s:.3f}s")

                cmd = [
                    self.ffmpeg_cmd, "-y", "-nostdin",
                    "-i", clip_fp,
                    "-ss", f"{in_s:.6f}",
                    "-t", f"{dur_s:.6f}",
                    "-vn",
                    "-map", "0:a:0",
                    "-ar", "48000",
                    "-ac", "1",
                    "-c:a", "pcm_s16le",
                    output_wav_path,
                ]

            else:
                # Multi-clip, multi-source, or offset/gapped concat via filter_complex (48 kHz mono silence gaps)
                valid_clips = []
                input_files = []
                file_to_idx = {}
                for c in clips:
                    dur_s = max(0.0, float(c.get("duration_s", 0.0) or 0.0))
                    if dur_s <= 0.0:
                        continue
                    clip_fp = c.get("file_path") or source_file or (source_files[0] if source_files else None)
                    if not clip_fp or not os.path.isfile(clip_fp):
                        log_error(f"_extract_audio_direct: source file missing on disk: '{clip_fp}'")
                        return False
                    norm_fp = os.path.normcase(os.path.abspath(clip_fp))
                    if norm_fp not in file_to_idx:
                        file_to_idx[norm_fp] = len(input_files)
                        input_files.append(clip_fp)
                    valid_clips.append((c, file_to_idx[norm_fp]))

                if not valid_clips:
                    log_error("_extract_audio_direct: no valid positive-duration clips.")
                    return False

                log_info(
                    f"[DirectAudio] {mode or 'filter_complex'}: {len(valid_clips)} clip(s) "
                    f"from {len(input_files)} file(s)"
                )

                filter_parts = []
                concat_labels = []
                cursor_s = 0.0
                gap_idx = 0
                for idx, (c, in_idx) in enumerate(valid_clips):
                    in_s = max(0.0, float(c.get("src_in_s", 0.0) or 0.0))
                    dur_s = max(0.0, float(c.get("duration_s", 0.0) or 0.0))
                    raw_tl_s = c.get("tl_start_s")
                    tl_start_s = max(0.0, float(raw_tl_s)) if raw_tl_s is not None else cursor_s
                    gap_s = tl_start_s - cursor_s
                    if gap_s > 0.001:
                        g_lbl = f"[g{gap_idx}]"
                        gap_idx += 1
                        filter_parts.append(
                            f"anullsrc=r=48000:cl=mono,atrim=duration={gap_s:.6f},asetpts=PTS-STARTPTS,"
                            f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono{g_lbl}"
                        )
                        concat_labels.append(g_lbl)
                        cursor_s += gap_s

                    end_s = in_s + dur_s
                    s_lbl = f"[s{idx}]"
                    filter_parts.append(
                        f"[{in_idx}:a:0]atrim=start={in_s:.6f}:end={end_s:.6f},"
                        f"asetpts=PTS-STARTPTS,aresample=48000,"
                        f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono{s_lbl}"
                    )
                    concat_labels.append(s_lbl)
                    cursor_s += dur_s

                expected_dur_s = max(expected_dur_s, cursor_s)
                n = len(concat_labels)
                filter_parts.append(f"{''.join(concat_labels)}concat=n={n}:v=0:a=1[out]")
                filter_complex = ";".join(filter_parts)

                cmd = [self.ffmpeg_cmd, "-y", "-nostdin"]
                for fp in input_files:
                    cmd.extend(["-i", fp])
                cmd.extend([
                    "-vn",
                    "-filter_complex", filter_complex,
                    "-map", "[out]",
                    "-ar", "48000",
                    "-ac", "1",
                    "-c:a", "pcm_s16le",
                    output_wav_path,
                ])

            ok_ff, err_tail = self._run_ffmpeg_with_progress(
                cmd,
                expected_dur_s=expected_dur_s,
                progress_callback=progress_callback,
                is_cancelled_cb=is_cancelled_cb,
                pct_start=12.0,
                pct_end=40.0,
            )

            if not ok_ff:
                if err_tail == "cancelled":
                    try:
                        if os.path.exists(output_wav_path):
                            os.remove(output_wav_path)
                    except Exception:
                        pass
                    return False
                log_error(f"[DirectAudio] FFmpeg failed: {err_tail}")
                return False

            if not os.path.exists(output_wav_path) or os.path.getsize(output_wav_path) <= 1024:
                log_error(f"[DirectAudio] Output WAV is missing or empty ({os.path.getsize(output_wav_path) if os.path.exists(output_wav_path) else 0} bytes).")
                return False

            log_info(f"[DirectAudio] Success -> {output_wav_path}")
            return True

        except Exception as e:
            log_error(f"[DirectAudio] Exception: {e}")
            return False

    def detect_silence(self, audio_path, threshold_db, min_dur):
        """
        Hardened FFmpeg silencedetect fallback (signed/scientific timestamp parser + -nostdin).
        """
        from engine.silence_detector import parse_ffmpeg_silencedetect_stderr

        cmd = [self.ffmpeg_cmd, "-nostdin", "-i", audio_path, "-af",
               f"highpass=f=80,silencedetect=noise={threshold_db}dB:d={min_dur}", "-f", "null", "-"]
        try:
            res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, text=True,
                                 encoding='utf-8', errors='replace',
                                 **self.os_doc.get_subprocess_kwargs())
            return parse_ffmpeg_silencedetect_stderr(res.stderr or "")
        except Exception as e:
            log_error(f"Silence Detection Error: {e}")
            return []

    def _get_audio_duration(self, wav_path):
        """Return audio duration in seconds via Python wave module (when <3.8 GiB & header consistent), ffprobe, or ffmpeg fallback."""
        file_size = 0
        try:
            file_size = os.path.getsize(wav_path)
        except OSError:
            file_size = 0

        if 0 < file_size < 3_800_000_000:
            try:
                import wave
                with wave.open(wav_path, 'rb') as wf:
                    framerate = wf.getframerate()
                    nframes = wf.getnframes()
                    nch = wf.getnchannels()
                    sampwidth = wf.getsampwidth()
                    expected_bytes = int(nframes) * int(nch) * int(sampwidth)
                    if (
                        framerate > 0
                        and nframes > 0
                        and expected_bytes > 0
                        and abs(file_size - expected_bytes) <= max(10_000_000, int(file_size * 0.05))
                    ):
                        return float(nframes) / float(framerate)
            except Exception:
                pass

        try:
            ffprobe = self.os_doc.get_ffprobe_cmd() if hasattr(self.os_doc, "get_ffprobe_cmd") else None
            if not isinstance(ffprobe, str) or not ffprobe:
                _ffmpeg_dir = os.path.dirname(self.ffmpeg_cmd)
                _ffprobe_name = "ffprobe" + (".exe" if self.os_doc.is_win else "")
                cand = os.path.join(_ffmpeg_dir, _ffprobe_name) if _ffmpeg_dir else ""
                ffprobe = cand if cand and os.path.exists(cand) else None
            if ffprobe and os.path.exists(ffprobe):
                cmd = [ffprobe, "-v", "error", "-show_entries", "format=duration",
                       "-of", "default=noprint_wrappers=1:nokey=1", wav_path]
                res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, encoding='utf-8', errors='replace', timeout=15,
                                     **self.os_doc.get_subprocess_kwargs())
                return float(res.stdout.strip())
        except Exception:
            pass

        try:
            import re
            cmd = [self.ffmpeg_cmd, "-nostdin", "-i", wav_path]
            res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, encoding='utf-8', errors='replace', timeout=15,
                                 **self.os_doc.get_subprocess_kwargs())
            match = re.search(r'Duration:\s*(\d+):(\d+):(\d+\.\d+)', res.stderr)
            if match:
                h, m, s = match.groups()
                return int(h) * 3600 + int(m) * 60 + float(s)
        except Exception:
            pass

        # Fallback: estimate from file size if PCM 16-bit 48kHz mono (96000 bytes/sec)
        try:
            sz = os.path.getsize(wav_path)
            if sz > 44:
                return float(sz - 44) / 96000.0
        except Exception:
            pass

        return 0.0

    def _compute_sound_islands(self, silence_ranges, total_duration,
                               min_island_dur=0.3, pad_fixed=0.25, pad_threshold=0.5):
        """
        Convert silence_ranges into smart-padded sound islands for chunked transcription.

        Steps:
          1. Invert silences  →  raw islands [(start, end), ...]
          2. Merge islands shorter than min_island_dur with their nearest neighbour
          3. Smart Padding: eat into surrounding silence
               gap >= pad_threshold  →  each side += pad_fixed
               gap <  pad_threshold  →  each side += gap / 2  (never overlap!)
          4. Clip to [0, total_duration] and return list of (start, end) tuples.

        All timings are in the same time-domain as silence_ranges (slow-WAV time).
        """
        if not silence_ranges:
            return [(0.0, total_duration)]

        # Step 1: invert silences → raw islands
        raw = []
        prev_end = 0.0
        for s in sorted(silence_ranges, key=lambda x: x['s']):
            if s['s'] > prev_end:
                raw.append([prev_end, s['s']])
            prev_end = max(prev_end, s['e'])
        if prev_end < total_duration:
            raw.append([prev_end, total_duration])

        if not raw:
            return [(0.0, total_duration)]

        # Step 2: merge short islands
        changed = True
        while changed:
            changed = False
            out = []
            i = 0
            while i < len(raw):
                dur = raw[i][1] - raw[i][0]
                if dur < min_island_dur and len(raw) > 1:
                    if i + 1 < len(raw):
                        raw[i + 1][0] = raw[i][0]
                    elif out:
                        out[-1][1] = raw[i][1]
                        i += 1
                        changed = True
                        continue
                    i += 1
                    changed = True
                    continue
                out.append(raw[i])
                i += 1
            raw = out

        # Step 3: smart padding — compute amounts from ORIGINAL positions
        n = len(raw)
        start_pad = [0.0] * n
        end_pad   = [0.0] * n
        for i in range(n):
            gap_before = raw[i][0] if i == 0 else raw[i][0] - raw[i - 1][1]
            gap_after  = (total_duration - raw[i][1]) if i == n - 1 else raw[i + 1][0] - raw[i][1]
            start_pad[i] = pad_fixed if gap_before >= pad_threshold else gap_before / 2.0
            end_pad[i]   = pad_fixed if gap_after  >= pad_threshold else gap_after  / 2.0

        # Step 4: apply padding and clip
        result = []
        for i in range(n):
            s = max(0.0, raw[i][0] - start_pad[i])
            e = min(total_duration, raw[i][1] + end_pad[i])
            if e > s:
                result.append((s, e))

        return result if result else [(0.0, total_duration)]

    def prepare_preview_audio(self, settings=None, callback_status=None):
        """
        Extracts audio for preview directly from source clip files via FFmpeg first,
        or via Resolve render, ONLY IF the target timeline and source clips match the expected settings.
        Returns the output wav path on success, or None on failure.
        """
        if settings is None:
            settings = {}
        unique_id = f"BW_PREVIEW_{int(time.time())}"
        from osdoc import get_resolve_exchange_temp_dir
        temp_dir = get_resolve_exchange_temp_dir(self.os_doc, self.resolve_handler)
        os.makedirs(temp_dir, exist_ok=True)

        tl_name = settings.get('timeline_name') or ""
        track_indices = settings.get('track_indices') or None
        expected_source_files = settings.get('source_files') or []
        source_type = str(settings.get("source_type") or "").strip().lower()
        audio_stream_selection = settings.get("audio_stream_selection")
        existing_local_files = [f for f in expected_source_files if f and os.path.isfile(f)]
        resolve_connected = bool(self.resolve_handler and self.resolve_handler.is_connected())

        # INVARIANT (Point 13): Recover missing preview audio locally in File Mode
        # (and legacy saves without source_type), NEVER substituting uncut raw source media
        # for an explicit Resolve timeline when DaVinci Resolve is disconnected.
        if source_type == "file" or (not source_type and not resolve_connected and existing_local_files):
            if existing_local_files and hasattr(self, "probe_media_files") and hasattr(self, "extract_and_concat_source_audio"):
                clips_info = self.probe_media_files(existing_local_files)
                if clips_info:
                    local_wav = os.path.join(temp_dir, f"{unique_id}_local.wav")
                    ok_local = self.extract_and_concat_source_audio(
                        clips_info,
                        local_wav,
                        callback_status=callback_status,
                        audio_stream_selection=audio_stream_selection,
                    )
                    if ok_local and os.path.isfile(local_wav) and os.path.getsize(local_wav) > 0:
                        if hasattr(self.os_doc, "register_active_temp_path"):
                            self.os_doc.register_active_temp_path(local_wav)
                        log_info(f"[PreviewAudio] Local File Mode audio recovery successful -> {local_wav}")
                        return local_wav
            log_error("[PreviewAudio] Local File Mode audio recovery failed.")
            return None

        if not resolve_connected:
            log_error("[PreviewAudio] DaVinci Resolve is not connected.")
            return None

        # ── 1. VALIDATE TIMELINE EXISTENCE & MATCHING ────────────────────────
        matching_tl = None
        inspect_tl_name = tl_name or self.resolve_handler.get_current_timeline_name()

        if self.resolve_handler.project and hasattr(self.resolve_handler.project, "GetTimelineCount"):
            try:
                count = int(self.resolve_handler.project.GetTimelineCount())
                for i in range(1, count + 1):
                    t = self.resolve_handler.project.GetTimelineByIndex(i)
                    if t and t.GetName() == inspect_tl_name:
                        matching_tl = t
                        break
            except Exception as e:
                log_info(f"[PreviewAudio] Timeline lookup error: {e}")

        if not matching_tl:
            curr_tl = getattr(self.resolve_handler, 'timeline', None)
            if curr_tl and (not inspect_tl_name or curr_tl.GetName() == inspect_tl_name):
                matching_tl = curr_tl

        if not matching_tl and self.resolve_handler.backend != 'bridge':
            log_error(f"[PreviewAudio] Target timeline '{inspect_tl_name}' not found in DaVinci Resolve.")
            return None
        elif self.resolve_handler.backend == 'bridge':
            if not self.resolve_handler.timeline_exists(inspect_tl_name):
                log_error(f"[PreviewAudio] Target timeline '{inspect_tl_name}' not found in DaVinci Resolve.")
                return None

        # ── 2. VALIDATE SOURCE CLIPS MATCHING ──────────────────────────────
        direct_info = None
        try:
            direct_info = self.resolve_handler.get_direct_audio_info(
                inspect_tl_name, track_indices
            )
        except Exception as e:
            log_info(f"[PreviewAudio] get_direct_audio_info error: {e}")

        if expected_source_files:
            expected_basenames = {os.path.basename(f).lower() for f in expected_source_files if f}
            
            actual_basenames = set()
            if direct_info and direct_info.get('clips'):
                actual_basenames = {os.path.basename(c['file_path']).lower() for c in direct_info['clips'] if c.get('file_path')}
            else:
                try:
                    if matching_tl:
                        for i in range(1, matching_tl.GetTrackCount("audio") + 1):
                            items = matching_tl.GetItemListInTrack("audio", i) or []
                            for item in items:
                                pi = item.GetMediaPoolItem()
                                if pi:
                                    fp = pi.GetClipProperty("File Path") or ""
                                    if fp:
                                        actual_basenames.add(os.path.basename(fp).lower())
                except Exception:
                    pass

            if expected_basenames and actual_basenames:
                intersection = expected_basenames.intersection(actual_basenames)
                if not intersection:
                    log_error(
                        f"[PreviewAudio] Source clip mismatch on timeline '{inspect_tl_name}'. "
                        f"Expected: {expected_basenames}, Found: {actual_basenames}. Aborting preview audio recovery."
                    )
                    return None

        # ── 3. EXTRACT AUDIO (DIRECT OR RENDER) ─────────────────────────────
        if direct_info:
            _direct_wav = os.path.join(temp_dir, f"{unique_id}_direct.wav")
            ok_direct = self._extract_audio_direct(direct_info, _direct_wav, callback_status=callback_status)
            if ok_direct and os.path.exists(_direct_wav) and os.path.getsize(_direct_wav) > 0:
                if hasattr(self.os_doc, "register_active_temp_path"):
                    self.os_doc.register_active_temp_path(_direct_wav)
                log_info(f"[PreviewAudio] Direct source clip audio extraction successful → {_direct_wav}")
                return _direct_wav

        # Fallback to Resolve render
        end_frame_override = None
        if track_indices and self.resolve_handler:
            try:
                end_seconds = self.resolve_handler.get_selected_tracks_end_seconds(
                    inspect_tl_name, track_indices
                )
                if end_seconds:
                    fps = self.resolve_handler.fps or 60.0
                    end_frame_override = int(round(end_seconds * fps))
            except Exception as e:
                log_info(f"prepare_preview_audio: track end calculation error: {e}")

        try:
            wav_path = self.resolve_handler.render_audio(
                unique_id, temp_dir,
                timeline_name=inspect_tl_name,
                track_indices=track_indices,
                end_frame_override=end_frame_override,
                is_cancelled_cb=getattr(self, "_is_analysis_cancelled", None),
            )
            if wav_path and os.path.exists(wav_path) and os.path.getsize(wav_path) > 0:
                if hasattr(self.os_doc, "register_active_temp_path"):
                    self.os_doc.register_active_temp_path(wav_path)
                log_info(f"[PreviewAudio] Resolve audio render successful → {wav_path}")
                return wav_path
        except Exception as e:
            log_error(f"prepare_preview_audio render failed: {e}")

        return None

    def _convert_wav_to_flac(self, wav_path, flac_path):
        """Convert WAV to FLAC using FFmpeg with dynamic long-recording timeout. Returns True on success."""
        try:
            dur_s = self._get_audio_duration(wav_path)
            flac_timeout = max(180, int(dur_s * 0.25) + 60)
            cmd = [
                self.ffmpeg_cmd, "-y", "-nostdin",
                "-i", wav_path,
                "-codec:a", "flac",
                "-compression_level", "5",
                flac_path
            ]
            result = subprocess.run(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", timeout=flac_timeout,
                **self.os_doc.get_subprocess_kwargs()
            )
            if result.returncode == 0 and os.path.exists(flac_path):
                wav_size = os.path.getsize(wav_path)
                flac_size = os.path.getsize(flac_path)
                log_info(f"_convert_wav_to_flac: {wav_size} -> {flac_size} bytes "
                         f"({flac_size/max(1, wav_size)*100:.1f}%)")
                return True
            else:
                log_error(f"_convert_wav_to_flac failed: {result.stderr[:500]}")
                return False
        except Exception as e:
            log_error(f"_convert_wav_to_flac error: {e}")
            return False

