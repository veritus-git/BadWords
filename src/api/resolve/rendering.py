#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: api/resolve/rendering.py
ROLE: Resolve Deliver-page audio and timeline video proxy rendering mixin.
"""

import os
import re
import sys

from engine.proxy_presets import (
    is_audio_render_format_or_codec as _preset_is_audio_render_format_or_codec,
    rank_resolve_proxy_candidates as _preset_rank_resolve_proxy_candidates,
    resolve_proxy_dimensions as _preset_resolve_proxy_dimensions,
    user_proxy_codec_tokens as _preset_user_proxy_codec_tokens,
)
from . import _resolve_time_mod

try:
    from osdoc import log_error, log_info, log_warn
except ImportError:
    def log_error(m): print(f"[ERR] {m}")
    def log_info(m): print(f"[INFO] {m}")
    def log_warn(m): print(f"[WARN] {m}")


class ResolveRenderingMixin:
    """Audio and video proxy rendering operations on DaVinci Resolve timelines."""

    PROXY_POLL_INTERVAL_SECONDS = 0.25

    def _resolve_rendered_audio_output(self, export_path: str, unique_id: str, reported_path: str = None) -> str:
        """
        Verifies rendered audio file exists and has non-zero size. If Resolve split multi-channel
        tracks into `<unique_id>_A01_L.wav` / `_A01_R.wav` (etc.), mixes them via FFmpeg into `<unique_id>.wav`.
        """
        if reported_path and os.path.isfile(reported_path) and os.path.getsize(reported_path) > 0:
            return reported_path
        if not export_path or not os.path.isdir(export_path):
            return None

        expected_wav = os.path.join(export_path, f"{unique_id}.wav")
        if os.path.isfile(expected_wav) and os.path.getsize(expected_wav) > 0:
            return expected_wav

        audio_exts = (".wav", ".mov", ".mp4", ".m4a", ".aiff", ".flac")
        matched = []
        try:
            for fn in sorted(os.listdir(export_path)):
                if fn.startswith(unique_id) and fn.lower().endswith(audio_exts):
                    fp = os.path.join(export_path, fn)
                    if os.path.isfile(fp) and os.path.getsize(fp) > 0:
                        matched.append(fp)
        except Exception:
            pass

        if len(matched) == 1:
            return matched[0]
        if len(matched) > 1:
            ffmpeg_cmd = "ffmpeg"
            if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_ffmpeg_cmd"):
                try:
                    cmd = self.os_doc.get_ffmpeg_cmd()
                    if isinstance(cmd, str) and cmd:
                        ffmpeg_cmd = cmd
                except Exception:
                    pass
            import subprocess
            ff_args = [ffmpeg_cmd, "-y", "-nostdin"]
            for mp in matched:
                ff_args.extend(["-i", mp])
            ff_args.extend([
                "-filter_complex",
                f"amix=inputs={len(matched)}:duration=longest:normalize=0",
                "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1",
                expected_wav,
            ])
            total_mb = 0.0
            try:
                total_mb = sum(os.path.getsize(p) for p in matched) / (1024.0 * 1024.0)
            except OSError:
                total_mb = 0.0
            merge_timeout = max(180, int(total_mb * 0.25) + 120)
            try:
                kwargs = self.os_doc.get_subprocess_kwargs() if (getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_subprocess_kwargs")) else {}
                res = subprocess.run(
                    ff_args,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=merge_timeout,
                    **kwargs,
                )
                if res.returncode == 0 and os.path.isfile(expected_wav) and os.path.getsize(expected_wav) > 0:
                    log_info(f"render_audio: merged {len(matched)} split Resolve audio files into {expected_wav}")
                    return expected_wav
            except Exception as me:
                log_warn(f"render_audio: FFmpeg merge of split Resolve audio files failed ({me}); using {matched[0]}")
            return matched[0]

        log_error(f"render_audio: Resolve produced no audio file matching '{unique_id}' in {export_path}")
        return None

    @staticmethod
    def _get_render_output_bytes(export_path: str, unique_id: str) -> int:
        """Returns total size in bytes of existing files in export_path matching unique_id prefix."""
        if not export_path or not unique_id:
            return 0
        total = 0
        try:
            for fn in os.listdir(export_path):
                if fn.startswith(unique_id):
                    fp = os.path.join(export_path, fn)
                    try:
                        if os.path.isfile(fp):
                            total += os.path.getsize(fp)
                    except OSError:
                        pass
        except OSError:
            return 0
        return total

    def render_audio(
        self,
        unique_id,
        export_path,
        timeline_name=None,
        track_indices=None,
        end_frame_override=None,
        progress_callback=None,
        is_cancelled_cb=None,
    ):
        """
        Renders audio from the specified timeline to a WAV file.
        # INVARIANT (#032): Progress-based stall watchdog (no hardcoded 600s total timeout);
        # StopRendering() before DeleteRenderJob(pid).
        """
        self.last_render_audio_error = None

        if self.backend == 'bridge':
            if is_cancelled_cb and is_cancelled_cb():
                self.last_render_audio_error = "cancelled"
                return None
            req_args = {
                "unique_id": unique_id,
                "export_path": export_path,
                "timeline_name": timeline_name,
                "track_indices": track_indices,
                "end_frame_override": end_frame_override,
            }
            job_id = None
            try:
                start_res = self.bridge_client.call("StartAudioRender", req_args, timeout_secs=25.0)

                # Backwards compatibility if an older BadWords Bridge.lua is still loaded in Resolve
                if start_res and "Unknown function" in str(start_res.get("error", "")):
                    log_warn("render_audio: older Bridge detected, falling back to blocking RenderAudio.")
                    res = self.bridge_client.call("RenderAudio", req_args, timeout_secs=300.0)
                    if res and res.get("ok"):
                        out = self._resolve_rendered_audio_output(export_path, unique_id, res.get("file_path"))
                        if not out:
                            self.last_render_audio_error = "failed"
                        return out
                    log_error(f"render_audio (bridge legacy) failed: {res.get('error') if res else 'unknown'}")
                    self.last_render_audio_error = "failed"
                    return None

                if not start_res or not start_res.get("ok"):
                    log_error(f"render_audio (bridge start) failed: {start_res.get('error') if start_res else 'unknown'}")
                    self.last_render_audio_error = "failed"
                    return None

                job_id = start_res.get("job_id")
                last_pct = -1
                last_bytes = self._get_render_output_bytes(export_path, unique_id)
                last_activity_ts = _resolve_time_mod().time()
                inactivity_timeout_s = 300.0
                ready_idle_since = None
                not_in_prog_other_ticks = 0
                consecutive_poll_errors = 0

                while True:
                    if self._sleep_interruptible(0.5, is_cancelled_cb):
                        log_info("render_audio (bridge): cancelled by user.")
                        try:
                            self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                        except Exception:
                            pass
                        self.last_render_audio_error = "cancelled"
                        return None

                    try:
                        poll_res = self.bridge_client.call("PollAudioRender", {
                            "job_id": job_id,
                            "export_path": export_path,
                            "unique_id": unique_id,
                        }, timeout_secs=15.0)
                    except Exception as poll_err:
                        consecutive_poll_errors += 1
                        log_warn(f"render_audio (bridge poll) error ({consecutive_poll_errors}/5): {poll_err}")
                        if consecutive_poll_errors >= 5:
                            try:
                                self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                            except Exception:
                                pass
                            self.last_render_audio_error = "failed"
                            return None
                        continue

                    if not poll_res:
                        consecutive_poll_errors += 1
                        log_warn(f"render_audio (bridge poll) empty response ({consecutive_poll_errors}/5)")
                        if consecutive_poll_errors >= 5:
                            log_error("render_audio (bridge): 5 consecutive empty poll responses; cancelling.")
                            try:
                                self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                            except Exception:
                                pass
                            self.last_render_audio_error = "failed"
                            return None
                        continue

                    consecutive_poll_errors = 0
                    state = str(poll_res.get("state", "")).lower()
                    pct = int(poll_res.get("progress") or 0)
                    if pct > last_pct:
                        last_pct = pct
                        last_activity_ts = _resolve_time_mod().time()
                    cur_bytes = self._get_render_output_bytes(export_path, unique_id)
                    if cur_bytes > last_bytes:
                        last_bytes = cur_bytes
                        last_activity_ts = _resolve_time_mod().time()
                    if progress_callback and "progress" in poll_res:
                        try:
                            progress_callback(pct)
                        except Exception:
                            pass

                    if state == "complete":
                        out = self._resolve_rendered_audio_output(export_path, unique_id, poll_res.get("file_path"))
                        if not out:
                            self.last_render_audio_error = "failed"
                        return out
                    if state == "cancelled":
                        log_info("render_audio (bridge poll): job reported cancelled.")
                        self.last_render_audio_error = "cancelled"
                        return None
                    if state == "failed" or (poll_res.get("ok") is False and poll_res.get("error")):
                        log_error(f"render_audio (bridge poll) failed: {poll_res.get('error')}")
                        self.last_render_audio_error = "failed"
                        return None

                    in_prog = bool(poll_res.get("in_progress"))
                    if not in_prog:
                        if state in ("ready", "queued", ""):
                            not_in_prog_other_ticks = 0
                            if ready_idle_since is None:
                                ready_idle_since = _resolve_time_mod().time()
                            elif (_resolve_time_mod().time() - ready_idle_since) >= 15.0:
                                log_error("render_audio (bridge): job stayed Ready/Queued for 15s without starting; cancelling.")
                                try:
                                    self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                self.last_render_audio_error = "stalled"
                                return None
                        else:
                            ready_idle_since = None
                            not_in_prog_other_ticks += 1
                            if not_in_prog_other_ticks >= 3:
                                log_error(f"render_audio (bridge): stopped unexpectedly in state '{state}' (in_progress=False); cancelling.")
                                try:
                                    self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                self.last_render_audio_error = "failed"
                                return None
                    else:
                        ready_idle_since = None
                        not_in_prog_other_ticks = 0
                        # No fixed total cap while Resolve actively advances % or grows output bytes; abort only on 300s inactivity
                        if (_resolve_time_mod().time() - last_activity_ts) >= inactivity_timeout_s:
                            log_error(f"render_audio (bridge): stalled at {max(0, last_pct)}% with no progress for {int(inactivity_timeout_s)}s; cancelling.")
                            try:
                                self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                            except Exception:
                                pass
                            self.last_render_audio_error = "stalled"
                            return None
            except Exception as e:
                log_error(f"render_audio (bridge) error: {e}")
                if job_id:
                    try:
                        self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=3.0)
                    except Exception:
                        pass
                if self.last_render_audio_error is None:
                    self.last_render_audio_error = "failed"
            return None

        if not self.project or not self.timeline:
            self.last_render_audio_error = "failed"
            return None

        target_file = os.path.join(export_path, f"{unique_id}.wav")

        # ── 1. Switch to the requested timeline (if specified) ────────────────
        original_timeline = self.timeline
        switched_timeline = False

        if timeline_name and timeline_name != self.timeline.GetName():
            tl_count = self.project.GetTimelineCount()
            for i in range(1, tl_count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl.GetName() == timeline_name:
                    self.project.SetCurrentTimeline(tl)
                    self.timeline = tl
                    switched_timeline = True
                    log_info(f"Switched to timeline: {timeline_name}")
                    break
            if not switched_timeline:
                log_error(f"Timeline '{timeline_name}' not found. Using current timeline.")

        render_timeline = self.timeline

        # ── 2. Mute / solo audio tracks (if specific tracks were requested) ───
        mute_state_backup = []  # List of indices we explicitly muted
        track_isolated = False
        working_set_name = None

        if track_indices:
            a_track_count = render_timeline.GetTrackCount("audio")
            
            # If all tracks are selected, we skip isolation entirely!
            if len(track_indices) == a_track_count:
                track_indices = None

        if track_indices:
            for _set_name, _get_name in [
                ("SetTrackEnable",   "GetTrackEnable"),
                ("SetTrackEnable",   "GetIsTrackEnabled"),
                ("SetTrackEnabled",  "GetIsTrackEnabled"),
                ("SetTrackEnabled",  "GetTrackEnable"),
            ]:
                if track_isolated:
                    break
                try:
                    _set = getattr(render_timeline, _set_name)
                    _get = getattr(render_timeline, _get_name)
                    if not callable(_set) or not callable(_get):
                        continue

                    # Only mute tracks that are CURRENTLY enabled AND NOT in track_indices
                    for idx in range(1, a_track_count + 1):
                        is_enabled = bool(_get("audio", idx))
                        if is_enabled and (idx not in track_indices):
                            _set("audio", idx, False)
                            mute_state_backup.append(idx)

                    track_isolated = True
                    working_set_name = _set_name
                    log_info(f"Track isolation via {_set_name} / {_get_name}: {track_indices}")
                except Exception:
                    mute_state_backup.clear()

            if not track_isolated:
                log_error("Track isolation unavailable in this Resolve version - rendering all audio tracks instead.")

        # ── 3. Configure render range and execute ─────────────────────────────
        render_ok = False
        mark_range_set = False
        pid = None
        pid_deleted = False
        # These are captured inside the try block and accessed in finally for restore
        _tl_start_for_restore = None
        _tl_end_for_restore   = None

        try:
            if self.resolve:
                try:
                    self.resolve.OpenPage("deliver")
                    _resolve_time_mod().sleep(0.15)
                except Exception:
                    pass
            self.project.LoadRenderPreset("Audio Only")
            try:
                self.project.SetCurrentRenderMode(1)
            except Exception:
                pass

            tl_start = render_timeline.GetStartFrame()
            tl_end   = render_timeline.GetEndFrame()
            _tl_start_for_restore = tl_start
            _tl_end_for_restore   = tl_end

            if end_frame_override is not None:
                # Convert relative frame to absolute (add TL timecode start offset)
                abs_end_frame = tl_start + end_frame_override
                abs_end_frame = min(abs_end_frame, tl_end)
                log_info(f"render_audio: limiting render to frame {abs_end_frame} "
                         f"(relative {end_frame_override}, tl_start={tl_start})")

                core_audio_settings = {
                    "SelectAllFrames": 0,
                    "MarkIn":          tl_start,
                    "MarkOut":         abs_end_frame,
                    "TargetDir":       export_path,
                    "CustomName":      unique_id,
                    "ExportVideo":     False,
                    "ExportAudio":     True,
                }
                mark_range_set = True
            else:
                core_audio_settings = {
                    "SelectAllFrames": 1,
                    "TargetDir":       export_path,
                    "CustomName":      unique_id,
                    "ExportVideo":     False,
                    "ExportAudio":     True,
                }

            rs_audio_ok = self.project.SetRenderSettings(core_audio_settings)
            if rs_audio_ok is False:
                self.project.SetRenderSettings({"TargetDir": export_path, "CustomName": unique_id})
                self.project.SetRenderSettings({"ExportVideo": False, "ExportAudio": True})
            try:
                self.project.SetRenderSettings({
                    "AudioCodec":      "wav",
                    "AudioBitDepth":   16,
                    "AudioSampleRate": 48000,
                })
            except Exception:
                pass

            pid = self.project.AddRenderJob()
            if not pid:
                log_error("render_audio: AddRenderJob() returned empty/None job ID.")
                self.last_render_audio_error = "failed"
                render_ok = False
            else:
                started = self.project.StartRendering(pid)
                if not started:
                    self.project.StartRendering()

                # Progress-based stall watchdog: no fixed 600s total timeout while Resolve
                # advances CompletionPercentage or writes output bytes; abort on >=300s stall.
                inactivity_timeout_s = 300.0
                last_pct = -1
                last_emitted_pct = -1
                last_bytes = self._get_render_output_bytes(export_path, unique_id)
                last_activity_ts = _resolve_time_mod().time()
                ready_idle_since = None
                not_in_prog_rendering_ticks = 0
                render_stalled = False
                render_cancelled = False

                while True:
                    if is_cancelled_cb and is_cancelled_cb():
                        log_info("render_audio: cancelled by user.")
                        try:
                            self.project.StopRendering()
                        except Exception:
                            pass
                        render_cancelled = True
                        self.last_render_audio_error = "cancelled"
                        render_ok = False
                        break

                    in_prog = bool(self.project.IsRenderingInProgress())
                    status = self.project.GetRenderJobStatus(pid)
                    s_job = str(status.get("JobStatus") or status.get("Status") or "") if isinstance(status, dict) else ""

                    if isinstance(status, dict) and "CompletionPercentage" in status:
                        pct = max(0, min(100, int(status.get("CompletionPercentage") or 0)))
                        if pct > last_pct:
                            last_pct = pct
                            last_activity_ts = _resolve_time_mod().time()
                        if progress_callback and pct != last_emitted_pct:
                            last_emitted_pct = pct
                            try:
                                progress_callback(pct)
                            except Exception:
                                pass

                    cur_bytes = self._get_render_output_bytes(export_path, unique_id)
                    if cur_bytes > last_bytes:
                        last_bytes = cur_bytes
                        last_activity_ts = _resolve_time_mod().time()

                    if s_job in ("Complete", "Completed"):
                        render_ok = True
                        if progress_callback and last_emitted_pct < 100:
                            try:
                                progress_callback(100)
                            except Exception:
                                pass
                        break
                    if s_job in ("Cancelled", "Failed"):
                        render_ok = False
                        self.last_render_audio_error = "failed"
                        log_error(f"Render failed. Status: {status}")
                        break

                    if not in_prog:
                        if s_job == "" and isinstance(status, dict) and status and "JobStatus" not in status and "Status" not in status:
                            render_ok = True
                            break
                        if s_job in ("Ready", "Queued", ""):
                            if ready_idle_since is None:
                                ready_idle_since = _resolve_time_mod().time()
                            elif (_resolve_time_mod().time() - ready_idle_since) >= 15.0:
                                log_error(f"render_audio: job stayed '{s_job or 'Ready'}' for 15s without starting; stopping and cancelling job.")
                                try:
                                    self.project.StopRendering()
                                except Exception:
                                    pass
                                render_stalled = True
                                self.last_render_audio_error = "stalled"
                                render_ok = False
                                break
                        else:
                            not_in_prog_rendering_ticks += 1
                            if not_in_prog_rendering_ticks >= 3:
                                recheck = self.project.GetRenderJobStatus(pid)
                                s_recheck = str(recheck.get("JobStatus") or recheck.get("Status") or "") if isinstance(recheck, dict) else ""
                                if s_recheck in ("Complete", "Completed"):
                                    render_ok = True
                                    if progress_callback and last_emitted_pct < 100:
                                        try:
                                            progress_callback(100)
                                        except Exception:
                                            pass
                                else:
                                    render_ok = False
                                    self.last_render_audio_error = "failed"
                                    log_error(f"Render failed (stopped unexpectedly). Status: {recheck}")
                                break
                    else:
                        ready_idle_since = None
                        not_in_prog_rendering_ticks = 0
                        if (_resolve_time_mod().time() - last_activity_ts) >= inactivity_timeout_s:
                            log_error(
                                f"render_audio: stalled at {max(0, last_pct)}% with no progress for "
                                f"{int(inactivity_timeout_s)}s; stopping and cancelling job."
                            )
                            try:
                                self.project.StopRendering()
                            except Exception:
                                pass
                            render_stalled = True
                            self.last_render_audio_error = "stalled"
                            render_ok = False
                            break

                    if self._sleep_interruptible(0.5, is_cancelled_cb):
                        log_info("render_audio: cancelled by user.")
                        try:
                            self.project.StopRendering()
                        except Exception:
                            pass
                        render_cancelled = True
                        self.last_render_audio_error = "cancelled"
                        render_ok = False
                        break

                self.project.DeleteRenderJob(pid)
                pid_deleted = True

        except Exception as e:
            log_error(f"Render error: {e}")
            if self.last_render_audio_error is None:
                self.last_render_audio_error = "failed"
            render_ok = False

        finally:
            if pid and not pid_deleted:
                if not render_ok:
                    try:
                        self.project.StopRendering()
                    except Exception:
                        pass
                try:
                    self.project.DeleteRenderJob(pid)
                except Exception:
                    pass
            # ── Step A: Restore render range ──────────────────────────────────
            # SetRenderSettings may trigger a Deliver page switch internally.
            # We do this FIRST before OpenPage so it doesn't undo our page switch.
            if mark_range_set:
                try:
                    _rs = _tl_start_for_restore
                    _re = _tl_end_for_restore
                    if _rs is None or _re is None:
                        _rs = render_timeline.GetStartFrame()
                        _re = render_timeline.GetEndFrame()
                    self.project.SetRenderSettings({
                        "SelectAllFrames": 1,
                        "MarkIn":          _rs,
                        "MarkOut":         _re,
                    })
                    log_info(f"render_audio: restored full render range (MarkIn={_rs}, MarkOut={_re}).")
                except Exception as rr_err:
                    log_error(f"render_audio: could not restore render range: {rr_err}")
                    try:
                        self.project.SetRenderSettings({"SelectAllFrames": 1})
                    except Exception:
                        pass

            # -- Step B: Return to Edit page --
            # Must happen AFTER SetRenderSettings (Step A) but BEFORE unmute (Step C).
            # SetTrackEnable only works correctly while on the Edit page.
            if self.resolve:
                try:
                    self.resolve.OpenPage("edit")
                    # Poll for page switch instead of fixed 1.0s wait
                    deadline = _resolve_time_mod().time() + 2.0
                    while self.resolve.GetCurrentPage() != "edit" and _resolve_time_mod().time() < deadline:
                        _resolve_time_mod().sleep(0.1)
                except Exception:
                    pass

            # -- Step C: Restore muted tracks --
            # Now on Edit page - track enable/disable is reliable here.
            if mute_state_backup and working_set_name:
                try:
                    _set = getattr(render_timeline, working_set_name)
                    if callable(_set):
                        for idx in mute_state_backup:
                            _set("audio", idx, True)
                        log_info(f"render_audio: unmuted tracks {mute_state_backup}.")
                except Exception as restore_err:
                    log_error(f"Track restore via {working_set_name} failed: {restore_err}")

            # -- Step D: Restore original timeline --
            if switched_timeline and original_timeline:
                try:
                    self.project.SetCurrentTimeline(original_timeline)
                    self.timeline = original_timeline
                except Exception as tl_err:
                    log_error(f"Could not restore original timeline: {tl_err}")

        if not render_ok:
            if self.last_render_audio_error is None:
                self.last_render_audio_error = "failed"
            return None
        resolved_out = self._resolve_rendered_audio_output(export_path, unique_id, target_file)
        if not resolved_out and self.last_render_audio_error is None:
            self.last_render_audio_error = "failed"
        return resolved_out

    def has_complex_timeline_video(self, timeline_name: str = None) -> bool:
        """
        Detects if the timeline has complex video arrangements (multiple video tracks,
        in-point trims, gaps, transitions, Fusion titles or generators) as opposed to
        raw clips placed back-to-back.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("CheckComplexVideo", {
                    "timeline_name": timeline_name or ""
                }, timeout_secs=5.0)
                if res and res.get("ok"):
                    return bool(res.get("is_complex", False))
            except Exception as e:
                log_error(f"has_complex_timeline_video (bridge) error: {e}")
            return False

        if not self.project:
            return False

        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                return False

            v_count = target_tl.GetTrackCount("video") or 0
            if v_count > 1:
                for vi in range(2, v_count + 1):
                    v_items = target_tl.GetItemListInTrack("video", vi) or []
                    if len(v_items) > 0:
                        return True

            items_v1 = target_tl.GetItemListInTrack("video", 1) or []
            if not items_v1:
                return False

            prev_end = None
            for item in items_v1:
                left_off = item.GetLeftOffset() or 0
                if left_off > 0:
                    return True  # Trimmed head / in-point
                s_f = item.GetStart()
                dur_f = item.GetDuration()
                if prev_end is not None and s_f != prev_end:
                    return True  # Gap between clips
                prev_end = s_f + dur_f

                mpi = item.GetMediaPoolItem()
                if not mpi:
                    return True  # Fusion title, solid color, generator, etc.

                # Check if transitions exist (callable guard avoids NoneType is not callable on partial Resolve bindings)
                left_tr_fn = getattr(item, "GetLeftTransition", None)
                if callable(left_tr_fn) and left_tr_fn():
                    return True
                right_tr_fn = getattr(item, "GetRightTransition", None)
                if callable(right_tr_fn) and right_tr_fn():
                    return True

            return False
        except Exception as e:
            log_error(f"has_complex_timeline_video error: {e}")
            return False

    @staticmethod
    def _is_audio_render_format_or_codec(fmt_val, codec_val) -> bool:
        """Returns True if Resolve render format/codec points to an audio-only target."""
        return _preset_is_audio_render_format_or_codec(fmt_val, codec_val)

    def _load_video_render_preset(self):
        """Loads a real video render preset from GetRenderPresetList() instead of hardcoded 'Custom'."""
        if not self.project or not hasattr(self.project, "GetRenderPresetList"):
            return None
        try:
            presets_raw = self.project.GetRenderPresetList()
        except Exception:
            return None

        if isinstance(presets_raw, dict):
            raw_items = list(presets_raw.values())
        elif isinstance(presets_raw, (list, tuple)):
            raw_items = list(presets_raw)
        else:
            return None

        names = []
        for item in raw_items:
            pname = None
            if isinstance(item, str):
                pname = item
            elif isinstance(item, dict):
                pname = item.get("Name") or item.get("name") or item.get("PresetName")
            if isinstance(pname, str) and pname.strip():
                names.append(pname.strip())

        def _is_non_video_preset(name: str) -> bool:
            low = name.lower()
            return any(tok in low for tok in ("audio", "xml", "aaf", "wav", "mp3", "aac", "flac"))

        chosen = None
        for target in ("custom export", "h.264 master", "h.265 master", "prores"):
            for pname in names:
                if pname.lower() == target:
                    chosen = pname
                    break
            if chosen:
                break

        if not chosen:
            for pname in names:
                if not _is_non_video_preset(pname) and "prores" in pname.lower():
                    chosen = pname
                    break

        if not chosen:
            for pname in names:
                if not _is_non_video_preset(pname):
                    chosen = pname
                    break

        if chosen:
            try:
                self.project.LoadRenderPreset(chosen)
            except Exception:
                pass
        return chosen

    def _verify_non_audio_render_format(self) -> bool:
        """Checks GetCurrentRenderFormatAndCodec() to ensure Resolve did not fall back to an audio format."""
        try:
            cur_fc = self.project.GetCurrentRenderFormatAndCodec()
        except Exception:
            return True
        if isinstance(cur_fc, dict) and cur_fc:
            cur_f = cur_fc.get("format") or cur_fc.get("Format") or ""
            cur_c = cur_fc.get("codec") or cur_fc.get("Codec") or ""
            if self._is_audio_render_format_or_codec(cur_f, cur_c):
                log_warn(f"render_timeline_video_proxy: rejecting audio format/codec: {cur_fc}")
                return False
        return True

    @staticmethod
    def _sleep_interruptible(seconds: float, is_cancelled_cb=None) -> bool:
        """Sleeps in ~0.1s slices while checking cancellation; immune to mocked _resolve_time_mod().time() clocks."""
        total = max(0.0, float(seconds))
        if total <= 0.0:
            return bool(is_cancelled_cb and is_cancelled_cb())
        slice_len = 0.1
        n_slices = max(1, int(total / slice_len))
        rem = total - (n_slices * slice_len)
        for _ in range(n_slices):
            if is_cancelled_cb and is_cancelled_cb():
                return True
            _resolve_time_mod().sleep(slice_len)
        if rem > 0.005:
            if is_cancelled_cb and is_cancelled_cb():
                return True
            _resolve_time_mod().sleep(rem)
        return bool(is_cancelled_cb and is_cancelled_cb())

    @staticmethod
    def _cleanup_proxy_candidates(export_path: str, unique_id: str) -> None:
        if not export_path or not unique_id:
            return
        for ext in (".mp4", ".mov", ".avi", ".mkv", ".mxf"):
            cand = os.path.join(export_path, f"{unique_id}{ext}")
            if os.path.isfile(cand):
                try:
                    os.remove(cand)
                except Exception:
                    pass

    @staticmethod
    def _resolve_proxy_dimensions(resolution_choice: str) -> tuple[int, int]:
        """Maps user proxy resolution choice ('360p'/'480p'/'720p'/'1080p') to (width, height). Default: 360p."""
        return _preset_resolve_proxy_dimensions(resolution_choice)

    @staticmethod
    def _user_proxy_codec_tokens(codec_choice: str) -> tuple[str, ...]:
        """Maps user proxy codec preference ('auto', 'h264', 'h265', 'dnxhr_lb', 'prores_proxy', 'mjpeg', 'cineform') to token hints."""
        return _preset_user_proxy_codec_tokens(codec_choice)

    def render_timeline_video_proxy(
        self,
        timeline_name: str,
        export_path: str,
        unique_id: str,
        progress_callback=None,
        is_cancelled_cb=None,
        cleanup_existing: bool = False,
        proxy_resolution: str = "360p",
        proxy_codec: str = "auto",
    ) -> str:
        """
        Renders a lightweight timeline video proxy (default 360p, configurable resolution & codec)
        in DaVinci Resolve for 100% visual fidelity of edited timelines (grades, Fusion titles, b-roll, cuts).
        Runs after transcription to prevent GPU/CUDA resource contention.
        Uses non-blocking Start/Poll/Cancel RPCs with >=0.70s polling so Resolve and Qt GUI never freeze.
        """
        proxy_w, proxy_h = self._resolve_proxy_dimensions(proxy_resolution)
        proxy_codec_pref = str(proxy_codec or "auto").strip().lower() or "auto"

        if cleanup_existing:
            self._cleanup_proxy_candidates(export_path, unique_id)
        if self.backend == 'bridge':
            skip_pairs = []
            skip_descs = []
            max_codec_retries = 3
            for attempt in range(max_codec_retries):
                job_id = None
                try:
                    start_res = self.bridge_client.call("StartVideoProxyRender", {
                        "unique_id": unique_id,
                        "export_path": export_path,
                        "timeline_name": timeline_name,
                        "skip_pairs": skip_pairs,
                        "skip_descs": skip_descs,
                        "proxy_width": proxy_w,
                        "proxy_height": proxy_h,
                        "proxy_codec": proxy_codec_pref,
                    }, timeout_secs=20.0)

                    # Backwards compatibility if an older BadWords Bridge.lua is still loaded in Resolve
                    if start_res and "Unknown function" in str(start_res.get("error", "")):
                        log_warn("render_timeline_video_proxy: older Bridge detected, falling back to blocking RenderVideoProxy.")
                        res = self.bridge_client.call("RenderVideoProxy", {
                            "unique_id": unique_id,
                            "export_path": export_path,
                            "timeline_name": timeline_name
                        }, timeout_secs=600.0)
                        if res and res.get("ok"):
                            return res.get("file_path")
                        log_error(f"render_timeline_video_proxy (bridge legacy) failed: {res.get('error') if res else 'unknown'}")
                        return None

                    if not start_res or not start_res.get("ok"):
                        log_error(f"render_timeline_video_proxy (bridge start) failed: {start_res.get('error') if start_res else 'unknown'}")
                        return None

                    job_id = start_res.get("job_id")
                    cur_fmt = str(start_res.get("format") or "")
                    cur_codec = str(start_res.get("codec") or "")
                    cur_desc = str(start_res.get("desc") or "")
                    ready_idle_since = None
                    last_pct = -1
                    last_emitted_pct = -1
                    last_progress_ts = _resolve_time_mod().time()
                    consecutive_poll_errors = 0
                    not_in_prog_other_ticks = 0
                    should_retry_next_codec = False

                    while True:
                        if self._sleep_interruptible(self.PROXY_POLL_INTERVAL_SECONDS, is_cancelled_cb):
                            try:
                                self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                            except Exception:
                                pass
                            self._cleanup_proxy_candidates(export_path, unique_id)
                            return None

                        try:
                            poll_res = self.bridge_client.call("PollVideoProxyRender", {
                                "job_id": job_id,
                                "export_path": export_path,
                                "unique_id": unique_id,
                            }, timeout_secs=10.0)
                        except Exception as poll_err:
                            consecutive_poll_errors += 1
                            log_warn(f"render_timeline_video_proxy (bridge poll) error ({consecutive_poll_errors}/5): {poll_err}")
                            if consecutive_poll_errors >= 5:
                                try:
                                    self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                should_retry_next_codec = True
                                break
                            continue

                        if not poll_res:
                            consecutive_poll_errors += 1
                            log_warn(f"render_timeline_video_proxy (bridge poll) empty response ({consecutive_poll_errors}/5)")
                            if consecutive_poll_errors >= 5:
                                try:
                                    self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                should_retry_next_codec = True
                                break
                            continue

                        consecutive_poll_errors = 0
                        state = str(poll_res.get("state", "")).lower()
                        pct = int(poll_res.get("progress") or 0)
                        if pct > last_pct:
                            last_pct = pct
                            last_progress_ts = _resolve_time_mod().time()
                        if progress_callback and "progress" in poll_res and pct != last_emitted_pct:
                            last_emitted_pct = pct
                            try:
                                progress_callback(pct)
                            except Exception:
                                pass

                        if state == "complete":
                            if poll_res.get("file_path"):
                                return poll_res.get("file_path")
                            log_warn(f"render_timeline_video_proxy (bridge poll) completed without file_path (format={cur_fmt}, codec={cur_codec}) - switching codec.")
                            should_retry_next_codec = True
                            break
                        if state in ("failed", "cancelled") or (poll_res.get("ok") is False and poll_res.get("error")):
                            log_warn(f"render_timeline_video_proxy (bridge poll) {state or 'failed'} (format={cur_fmt}, codec={cur_codec}): {poll_res.get('error')}")
                            should_retry_next_codec = True
                            break

                        in_prog = bool(poll_res.get("in_progress"))
                        if not in_prog:
                            if state in ("ready", "queued", ""):
                                not_in_prog_other_ticks = 0
                                if ready_idle_since is None:
                                    ready_idle_since = _resolve_time_mod().time()
                                elif _resolve_time_mod().time() - ready_idle_since >= 8.0:
                                    log_warn(f"render_timeline_video_proxy (bridge): job stayed Ready/Queued for 8s (format={cur_fmt}, codec={cur_codec}) - switching codec.")
                                    try:
                                        self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                    except Exception:
                                        pass
                                    should_retry_next_codec = True
                                    break
                            else:
                                ready_idle_since = None
                                not_in_prog_other_ticks += 1
                                if not_in_prog_other_ticks >= 3:
                                    log_warn(f"render_timeline_video_proxy (bridge): stopped unexpectedly in state '{state}' (in_progress=False, format={cur_fmt}, codec={cur_codec}) - switching codec.")
                                    try:
                                        self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                    except Exception:
                                        pass
                                    should_retry_next_codec = True
                                    break
                        else:
                            ready_idle_since = None
                            not_in_prog_other_ticks = 0
                            if last_pct < 100 and (_resolve_time_mod().time() - last_progress_ts) >= 30.0:
                                log_warn(f"render_timeline_video_proxy (bridge): stalled at {last_pct}% for 30s (format={cur_fmt}, codec={cur_codec}) - cancelling & trying next codec.")
                                try:
                                    self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                should_retry_next_codec = True
                                break
                            elif last_pct >= 100 and (_resolve_time_mod().time() - last_progress_ts) >= 120.0:
                                log_warn(f"render_timeline_video_proxy (bridge): stalled at 100% finalizing for 120s (format={cur_fmt}, codec={cur_codec}) - cancelling & trying next codec.")
                                try:
                                    self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                should_retry_next_codec = True
                                break

                    if should_retry_next_codec and attempt + 1 < max_codec_retries:
                        if cur_fmt or cur_codec:
                            skip_pairs.append(f"{cur_fmt}::{cur_codec}")
                        if cur_desc:
                            skip_descs.append(cur_desc)
                        continue

                    return None
                except Exception as e:
                    log_error(f"render_timeline_video_proxy (bridge) error: {e}")
                    if job_id:
                        try:
                            self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=3.0)
                        except Exception:
                            pass
                    return None
            return None

        if not self.project:
            return None

        target_file = None
        original_timeline = self.timeline
        switched_timeline = False

        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                return None

            if target_tl != self.timeline:
                self.project.SetCurrentTimeline(target_tl)
                self.timeline = target_tl
                switched_timeline = True

            if self.resolve:
                try:
                    self.resolve.OpenPage("deliver")
                    _resolve_time_mod().sleep(0.15)
                except Exception:
                    pass

            # Clear any leftover "Audio Only" preset via a real video preset, switch to Single Clip mode (1),
            # and explicitly enable ExportVideo=True / ExportAudio=False BEFORE querying or setting format/codec.
            self._load_video_render_preset()
            try:
                self.project.SetCurrentRenderMode(1)
            except Exception:
                pass
            try:
                init_rs_ok = self.project.SetRenderSettings({"ExportVideo": True, "ExportAudio": False})
                if init_rs_ok is False:
                    log_warn("render_timeline_video_proxy: initial SetRenderSettings(ExportVideo=True) returned False")
            except Exception:
                pass

            # Smart cross-platform format + codec selection across ALL formats so Linux Free
            # picks QuickTime DNxHR/CineForm/MJPEG before exotic MP4 codecs like APVYUV422_10.
            rf_formats = self.project.GetRenderFormats() or {}
            preferred_exts = ("mp4", "mov", "avi", "mkv")
            ordered_fmts = []
            seen_fmts = set()
            for want_ext in preferred_exts:
                for k, v in rf_formats.items():
                    ks, vs = str(k).lower(), str(v).lower()
                    if vs == want_ext or ks == want_ext or (want_ext == "mov" and "quicktime" in ks):
                        if (k, v) not in seen_fmts:
                            seen_fmts.add((k, v))
                            ordered_fmts.append((k, v))
            for k, v in rf_formats.items():
                ks, vs = str(k).lower(), str(v).lower()
                if "audio" not in ks and vs not in ("wav", "mp3", "aac", "flac", "aiff", "m4a", "ogg", "dpx", "exr", "tif", "tiff", "png", "jpg", "jpeg"):
                    if (k, v) not in seen_fmts:
                        seen_fmts.add((k, v))
                        ordered_fmts.append((k, v))

            fmt_codecs = []
            for f_name, f_ext in ordered_fmts:
                codecs = {}
                for f_arg in (f_ext, f_name):
                    try:
                        c = self.project.GetRenderCodecs(f_arg)
                        if isinstance(c, dict) and c:
                            codecs = c
                            break
                    except Exception:
                        pass
                if codecs:
                    fmt_codecs.append((f_name, f_ext, codecs))

            proxy_candidates = _preset_rank_resolve_proxy_candidates(fmt_codecs, proxy_codec_pref)

            # Match Bridge resilience: up to 12 candidate formats/codecs and up to 3 runtime codec retries
            max_attempts = 12
            max_codec_retries = 3
            attempts = 0
            started_failures = 0
            failed_descs = set()
            failed_pairs = set()
            succeeded_descs = set()
            rej_set_fc = 0
            rej_add_job = 0
            rej_start = 0

            for f_arg, c_arg, c_desc in proxy_candidates:
                if is_cancelled_cb and is_cancelled_cb():
                    return None
                pair_key = f"{f_arg}::{c_arg}"
                ext_desc_key = f"{f_arg}::{c_desc}"
                if pair_key in failed_pairs or (c_desc and c_desc in failed_descs) or ext_desc_key in succeeded_descs:
                    continue

                try:
                    self.project.SetCurrentRenderMode(1)
                    self.project.SetRenderSettings({"ExportVideo": True, "ExportAudio": False})
                except Exception:
                    pass

                try:
                    if not self.project.SetCurrentRenderFormatAndCodec(f_arg, c_arg):
                        rej_set_fc += 1
                        continue
                except Exception:
                    rej_set_fc += 1
                    continue

                if not self._verify_non_audio_render_format():
                    continue

                attempts += 1
                succeeded_descs.add(ext_desc_key)
                pid = None
                started = False
                for use_scaled in (True, False):
                    render_settings = {
                        "SelectAllFrames": True,
                        "TargetDir": export_path,
                        "CustomName": unique_id,
                        "ExportVideo": True,
                        "ExportAudio": False,  # Video-only from Resolve; ResolveTimelineProxyWorker muxes the exact selected-tracks WAV via FFmpeg
                    }
                    try:
                        rs_ok = self.project.SetRenderSettings(render_settings)
                    except Exception:
                        rs_ok = False
                    if rs_ok is False:
                        # Fall back to applying core path/mode keys individually so an ignored optional key never blocks rendering
                        try:
                            rs_ok = self.project.SetRenderSettings({"TargetDir": export_path, "CustomName": unique_id})
                            self.project.SetRenderSettings({"SelectAllFrames": 1})
                            self.project.SetRenderSettings({"ExportVideo": True})
                            self.project.SetRenderSettings({"ExportAudio": False})
                        except Exception:
                            rs_ok = False
                    if rs_ok is False:
                        log_warn(f"render_timeline_video_proxy: SetRenderSettings rejected settings (scaled={use_scaled}, format={f_arg}, codec={c_arg})")
                        continue
                    if use_scaled:
                        try:
                            scale_ok = self.project.SetRenderSettings({"FormatWidth": proxy_w, "FormatHeight": proxy_h})
                        except Exception:
                            scale_ok = False
                        if scale_ok is False:
                            log_warn(f"render_timeline_video_proxy: SetRenderSettings rejected {proxy_w}x{proxy_h} scaling (format={f_arg}, codec={c_arg})")
                            continue
                    if not self._verify_non_audio_render_format():
                        continue

                    cand_pid = self.project.AddRenderJob()
                    if not cand_pid:
                        rej_add_job += 1
                        continue
                    cand_started = False
                    try:
                        cand_started = bool(self.project.StartRendering(cand_pid))
                    except Exception:
                        cand_started = False
                    if not cand_started:
                        try:
                            cand_started = bool(self.project.StartRendering())
                        except Exception:
                            cand_started = False
                    if cand_started:
                        pid = cand_pid
                        started = True
                        break
                    rej_start += 1
                    try:
                        self.project.DeleteRenderJob(cand_pid)
                    except Exception:
                        pass

                if started and pid:
                    ready_idle_since = None
                    not_in_prog_other_ticks = 0
                    last_pct = -1
                    last_emitted_pct = -1
                    last_progress_ts = _resolve_time_mod().time()
                    runtime_failed = False

                    while True:
                        if is_cancelled_cb and is_cancelled_cb():
                            try: self.project.StopRendering()
                            except Exception: pass
                            try: self.project.DeleteRenderJob(pid)
                            except Exception: pass
                            self._cleanup_proxy_candidates(export_path, unique_id)
                            return None
                        status = self.project.GetRenderJobStatus(pid)
                        in_prog = bool(self.project.IsRenderingInProgress())
                        s_job = status.get("JobStatus", "") if isinstance(status, dict) else ""
                        pct = int(status.get("CompletionPercentage", 0) or 0) if isinstance(status, dict) else 0
                        if pct > last_pct:
                            last_pct = pct
                            last_progress_ts = _resolve_time_mod().time()
                        if progress_callback and isinstance(status, dict) and "CompletionPercentage" in status and pct != last_emitted_pct:
                            last_emitted_pct = pct
                            try:
                                progress_callback(pct)
                            except Exception:
                                pass
                        if s_job in ("Complete", "Completed"):
                            break
                        if s_job in ("Cancelled", "Failed"):
                            log_warn(f"render_timeline_video_proxy: native job {s_job} (format={f_arg}, codec={c_arg}) - switching codec.")
                            runtime_failed = True
                            break
                        if not in_prog:
                            if s_job in ("Ready", "Queued", ""):
                                not_in_prog_other_ticks = 0
                                if ready_idle_since is None:
                                    ready_idle_since = _resolve_time_mod().time()
                                elif _resolve_time_mod().time() - ready_idle_since >= 8.0:
                                    log_warn(f"render_timeline_video_proxy: native job stayed Ready/Queued for 8s (format={f_arg}, codec={c_arg}) - switching codec.")
                                    runtime_failed = True
                                    break
                            else:
                                ready_idle_since = None
                                not_in_prog_other_ticks += 1
                                if not_in_prog_other_ticks >= 3:
                                    recheck = self.project.GetRenderJobStatus(pid)
                                    s_recheck = str(recheck.get("JobStatus") or "") if isinstance(recheck, dict) else ""
                                    if s_recheck in ("Complete", "Completed"):
                                        break
                                    log_warn(
                                        f"render_timeline_video_proxy: native job stopped unexpectedly "
                                        f"(status={s_recheck or s_job!r}, format={f_arg}, codec={c_arg}) - switching codec."
                                    )
                                    try: self.project.StopRendering()
                                    except Exception: pass
                                    runtime_failed = True
                                    break
                        else:
                            ready_idle_since = None
                            not_in_prog_other_ticks = 0
                            if last_pct < 100 and (_resolve_time_mod().time() - last_progress_ts) >= 30.0:
                                log_warn(f"render_timeline_video_proxy: native job stalled at {last_pct}% for 30s (format={f_arg}, codec={c_arg}) - cancelling & trying next codec.")
                                try: self.project.StopRendering()
                                except Exception: pass
                                runtime_failed = True
                                break
                            elif last_pct >= 100 and (_resolve_time_mod().time() - last_progress_ts) >= 120.0:
                                log_warn(f"render_timeline_video_proxy: native job stalled at 100% finalizing for 120s (format={f_arg}, codec={c_arg}) - cancelling & trying next codec.")
                                try: self.project.StopRendering()
                                except Exception: pass
                                runtime_failed = True
                                break
                        if self._sleep_interruptible(self.PROXY_POLL_INTERVAL_SECONDS, is_cancelled_cb):
                            try: self.project.StopRendering()
                            except Exception: pass
                            try: self.project.DeleteRenderJob(pid)
                            except Exception: pass
                            self._cleanup_proxy_candidates(export_path, unique_id)
                            return None

                    status = self.project.GetRenderJobStatus(pid)
                    try: self.project.DeleteRenderJob(pid)
                    except Exception: pass

                    if not runtime_failed:
                        s_final = status.get("JobStatus", "") if isinstance(status, dict) else ""
                        if s_final in ("Cancelled", "Failed"):
                            runtime_failed = True

                    if not runtime_failed:
                        for ext in [".mp4", ".mov", ".avi", ".mkv", ".mxf"]:
                            cand = os.path.join(export_path, f"{unique_id}{ext}")
                            if os.path.isfile(cand) and os.path.getsize(cand) > 0:
                                target_file = cand
                                break
                        if target_file:
                            break
                        runtime_failed = True
                        log_warn(f"render_timeline_video_proxy: native render finished without output file (format={f_arg}, codec={c_arg}) - trying next codec.")

                    if runtime_failed:
                        started_failures += 1
                        failed_pairs.add(pair_key)
                        if c_desc:
                            failed_descs.add(c_desc)
                        if started_failures >= max_codec_retries:
                            log_error("render_timeline_video_proxy: reached max native codec retries (3).")
                            break

                if attempts >= max_attempts:
                    break

            if not target_file:
                log_error(
                    f"render_timeline_video_proxy: failed to render video proxy for any available format/codec "
                    f"(candidates={len(proxy_candidates)}, attempts={attempts}, rej_fc={rej_set_fc}, rej_add={rej_add_job}, rej_start={rej_start})"
                )
                return None

        except Exception as e:
            log_error(f"render_timeline_video_proxy error: {e}")
        finally:
            try: self.project.SetRenderSettings({"SelectAllFrames": True})
            except Exception: pass
            if self.resolve:
                try: self.resolve.OpenPage("edit")
                except Exception: pass
            if switched_timeline and original_timeline:
                try:
                    self.project.SetCurrentTimeline(original_timeline)
                    self.timeline = original_timeline
                except Exception: pass

        return target_file
