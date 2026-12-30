#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: api/resolve/timeline_ops.py
ROLE: Resolve timeline inspection, metadata, fingerprint, and Media Pool bin operations mixin.
"""

import hashlib
import json
import os
import re
import subprocess
import sys

from . import _resolve_time_mod

try:
    from osdoc import log_error, log_info, log_warn
except ImportError:
    def log_error(m): print(f"[ERR] {m}")
    def log_info(m): print(f"[INFO] {m}")
    def log_warn(m): print(f"[WARN] {m}")


class ResolveTimelineOpsMixin:
    """Timeline inspection, fingerprinting, clip cleanup, and bin operations."""

    MAX_DIRECT_AUDIO_SOURCES = 32
    MAX_DIRECT_AUDIO_CLIPS = 64

    def _collect_clips_by_color(self, tl, color_name):
        clips = []
        for track_type in ["video", "audio"]:
            count = tl.GetTrackCount(track_type)
            for i in range(1, count + 1):
                items = tl.GetItemListInTrack(track_type, i)
                if not items: continue

                # Check track color if clip has no explicit color
                try:
                    track_color = tl.GetTrackColor(track_type, i)
                except Exception:
                    track_color = ""

                if not track_color:
                    track_color = "Blue" if track_type == "video" else "Green"

                for item in items:
                    c = item.GetClipColor()
                    # If clip has no explicit color, it inherits from track
                    actual_color = c if c else track_color

                    if actual_color and actual_color.lower() == color_name.lower():
                        clips.append(item)
        return clips

    def delete_clips_by_color(self, color_name, new_timeline=True):
        """
        Deletes all clips of `color_name` from the active timeline (or a duplicate of it).
        Returns {"ok": bool, "deleted": int, "timeline_name": str, "error": str|None}
        so the GUI can tell the user what actually happened (including 0 clips found).
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("DeleteClipsByColor", {
                    "color_name": color_name,
                    "new_timeline": new_timeline
                }, timeout_secs=15.0)
                if res and res.get("ok"):
                    self.bridge_timeline_name = res.get("timeline_name", self.bridge_timeline_name)
                    return {"ok": True, "deleted": int(res.get("deleted", 0)),
                            "timeline_name": res.get("timeline_name", ""), "error": None}
                err = (res or {}).get("error") or "Bridge did not respond"
                return {"ok": False, "deleted": 0, "timeline_name": (res or {}).get("timeline_name", ""), "error": err}
            except Exception as e:
                log_error(f"delete_clips_by_color (bridge) error: {e}")
                return {"ok": False, "deleted": 0, "timeline_name": "", "error": str(e)}

        if not self.project or not self.timeline:
            return {"ok": False, "deleted": 0, "timeline_name": "", "error": "No active timeline"}

        target_tl = self.timeline

        # Nothing to cut: report it, and don't leave an identical "- Cut X" duplicate behind
        if not self._collect_clips_by_color(target_tl, color_name):
            log_info(f"No clips found with color {color_name}.")
            return {"ok": True, "deleted": 0, "timeline_name": target_tl.GetName(), "error": None}

        try:
            if new_timeline:
                new_name = f"{target_tl.GetName()} - Cut {color_name}"
                duplicated = False
                
                # 1. Try DaVinci 18.5+ API
                try:
                    new_tl = target_tl.DuplicateTimeline(new_name)
                    if new_tl:
                        target_tl = new_tl
                        duplicated = True
                except Exception:
                    pass
                    
                # 2. Try DaVinci 18.1 API (no arguments)
                if not duplicated:
                    try:
                        new_tl = target_tl.DuplicateTimeline()
                        if new_tl:
                            new_tl.SetName(new_name)
                            target_tl = new_tl
                            duplicated = True
                    except Exception:
                        pass
                
                # 3. Fallback: Export and Import DRT
                if not duplicated and not self.is_free_21_1_or_newer():
                    log_info("DuplicateTimeline API not available, falling back to DRT duplication...")
                    from osdoc import get_resolve_exchange_temp_dir
                    from assembler import _snapshot_media_pool, _cleanup_duplicate_media
                    temp_dir = get_resolve_exchange_temp_dir(self.os_doc, self)
                    os.makedirs(temp_dir, exist_ok=True)
                    drt_path = os.path.join(temp_dir, "bw_dup_temp.drt")
                    export_type = getattr(self.resolve, 'EXPORT_DRT', None)
                    if export_type is not None:
                        if target_tl.Export(drt_path, export_type):
                            pre_import_counts = _snapshot_media_pool(self.media_pool)
                            new_tl = self.media_pool.ImportTimelineFromFile(drt_path)
                            if new_tl:
                                new_tl.SetName(new_name)
                                target_tl = new_tl
                                duplicated = True

                                # Cleanup Media Pool duplicates created by import
                                try:
                                    _cleanup_duplicate_media(self.media_pool, pre_import_counts, self)
                                except Exception as cleanup_err:
                                    log_error(f"delete_clips_by_color: duplicate cleanup error: {cleanup_err}")
                            try:
                                if os.path.exists(drt_path): os.remove(drt_path)
                            except Exception:
                                pass

                if duplicated:
                    self.project.SetCurrentTimeline(target_tl)
                    self.timeline = target_tl
                    self.move_to_badwords_bin(new_name, bin_type="edits")
                else:
                    log_error("Failed to duplicate timeline completely, falling back to current.")
        except Exception as e:
            log_error(f"Error during duplication attempt: {e}")

        # Collect clips matching color (again: a duplicated timeline has its own items)
        clips_to_delete = self._collect_clips_by_color(target_tl, color_name)
        tl_name = target_tl.GetName()

        if not clips_to_delete:
            log_info(f"No clips found with color {color_name}.")
            return {"ok": True, "deleted": 0, "timeline_name": tl_name, "error": None}

        try:
            # timeline.DeleteClips(clipList, bool_ripple)
            res = target_tl.DeleteClips(clips_to_delete, True)
            if not res:
                log_error("DeleteClips returned False. Trying without ripple.")
                res = target_tl.DeleteClips(clips_to_delete, False)
            if not res:
                log_error("DeleteClips returned False without ripple too.")
                return {"ok": False, "deleted": 0, "timeline_name": tl_name, "error": "DaVinci Resolve refused to delete the clips"}
            return {"ok": True, "deleted": len(clips_to_delete), "timeline_name": tl_name, "error": None}
        except Exception as e:
            log_error(f"delete_clips_by_color error: {e}")
            return {"ok": False, "deleted": 0, "timeline_name": tl_name, "error": str(e)}

    def get_all_timelines(self):
        """
        Returns a list of all timeline names in the current project.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetTimelineInfo", timeout_secs=6.0)
                if res and res.get("ok"):
                    self.bridge_timelines = res.get("timelines", [])
                    self.bridge_project_name = res.get("project", "")
                    self.bridge_timeline_name = res.get("current_timeline", "")
                    self.bridge_product_name = res.get("product_name", "")
                    self.bridge_version = res.get("version", "")
                    self.fps = float(res.get("fps", 24.0))
                    self.bridge_start_frame = int(res.get("start_frame", 0))
                    return self.bridge_timelines
            except Exception as e:
                log_error(f"get_all_timelines (bridge) error: {e}")
                self._report_bridge_technical_error("get_all_timelines", e)
                if not self.bridge_client.is_bridge_alive(timeout_secs=0.8):
                    self.backend = None
                    self.bridge_project_name = ""
                    self.bridge_timeline_name = ""
            return self.bridge_timelines

        if self.project_manager:
            try:
                curr_proj = self.project_manager.GetCurrentProject()
                if curr_proj:
                    self.project = curr_proj
            except Exception:
                pass

        if not self.project:
            return []
        try:
            count = self.project.GetTimelineCount()
            names = []
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl:
                    names.append(tl.GetName())
            return names
        except Exception as e:
            log_error(f"get_all_timelines error: {e}")
            return []

    def get_audio_tracks(self, timeline_name=None):
        """
        Returns a list of audio track labels for the specified timeline.
        """
        if self.backend == 'bridge':
            if not hasattr(self, '_tracks_cache'):
                self._tracks_cache = {}
            cache_key = str(timeline_name or self.bridge_timeline_name or "")
            if cache_key and cache_key in self._tracks_cache:
                return self._tracks_cache[cache_key]

            try:
                res = self.bridge_client.call("GetAudioTracks", {"timeline_name": timeline_name}, timeout_secs=6.0)
                if res and res.get("ok"):
                    tracks = res.get("tracks", [])
                    res_tracks = []
                    for i, t in enumerate(tracks):
                        idx = t.get('index', i + 1)
                        custom_name = (t.get('name') or "").strip()
                        if custom_name and custom_name not in (f"Audio {idx}", f"A{idx}"):
                            res_tracks.append(f"A{idx}: {custom_name}")
                        else:
                            res_tracks.append(f"A{idx}")
                    if cache_key:
                        self._tracks_cache[cache_key] = res_tracks
                    return res_tracks
            except Exception as e:
                log_error(f"get_audio_tracks (bridge) error: {e}")
                self._report_bridge_technical_error("get_audio_tracks", e)
                if not self.bridge_client.is_bridge_alive(timeout_secs=0.8):
                    self.backend = None
                    self.bridge_project_name = ""
                    self.bridge_timeline_name = ""
            return []

        if not self.project:
            return []
        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                return []

            a_count = target_tl.GetTrackCount("audio") or 0
            _get_name_fn = getattr(target_tl, "GetTrackName", None)
            
            tracks = []
            for i in range(1, a_count + 1):
                custom_name = ""
                if callable(_get_name_fn):
                    try:
                        custom_name = _get_name_fn("audio", i)
                    except Exception:
                        pass
                if custom_name and custom_name.strip() and custom_name.strip() not in (f"Audio {i}", f"A{i}"):
                    tracks.append(f"A{i}: {custom_name.strip()}")
                else:
                    tracks.append(f"A{i}")
            return tracks

        except Exception as e:
            log_error(f"get_audio_tracks error: {e}")
            return []

    def get_audio_track_subtypes(self, timeline_name=None):
        """
        Returns a mapping of 1-based audio track index -> lowercased Resolve track subtype
        (e.g. {1: 'stereo', 2: 'mono'}), or {} if unavailable.
        """
        if self.backend == 'bridge':
            if not hasattr(self, '_tracks_cache'):
                self._tracks_cache = {}
            base_key = str(timeline_name or getattr(self, 'bridge_timeline_name', '') or "")
            cache_key = f"__subtypes__:{base_key}"
            if base_key and cache_key in self._tracks_cache:
                return dict(self._tracks_cache[cache_key])
            try:
                res = self.bridge_client.call("GetTimelineTracks", {"timeline_name": timeline_name}, timeout_secs=6.0)
                if res and res.get("ok"):
                    subtypes = {}
                    raw_tracks = res.get("audio_tracks")
                    if raw_tracks is None:
                        raw_tracks = res.get("tracks", [])
                    for i, t in enumerate(raw_tracks or []):
                        idx = int(t.get("index", i + 1))
                        st = str(t.get("subtype") or "").strip().lower()
                        if st:
                            subtypes[idx] = st
                    if base_key and subtypes:
                        self._tracks_cache[cache_key] = dict(subtypes)
                    return subtypes
            except Exception as e:
                log_error(f"get_audio_track_subtypes (bridge) error: {e}")
            return {}

        if not self.project:
            return {}
        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                return {}
            _get_sub_fn = getattr(target_tl, "GetTrackSubType", None)
            if not callable(_get_sub_fn):
                return {}
            a_count = target_tl.GetTrackCount("audio") or 0
            subtypes = {}
            for i in range(1, a_count + 1):
                try:
                    st = _get_sub_fn("audio", i)
                    if st:
                        subtypes[i] = str(st).strip().lower()
                except Exception:
                    pass
            return subtypes
        except Exception as e:
            log_error(f"get_audio_track_subtypes error: {e}")
            return {}

    def get_timeline_tracks(self, timeline_name=None):
        """
        Returns (audio_tracks, video_tracks) where each is a list of (index, name) tuples.
        Works across both native/Direct API and bridge backends.
        """
        if not hasattr(self, '_tracks_cache'):
            self._tracks_cache = {}
        cache_key = f"tl_tracks_{timeline_name or self.bridge_timeline_name or ''}"
        if cache_key in self._tracks_cache:
            return self._tracks_cache[cache_key]

        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetTimelineTracks", {
                    "timeline_name": timeline_name or ""
                }, timeout_secs=5.0)
                if res and res.get("ok"):
                    a_tracks = [(t.get("index", i + 1), t.get("name", f"Audio {i+1}"))
                                for i, t in enumerate(res.get("audio_tracks", []))]
                    v_tracks = [(t.get("index", i + 1), t.get("name", f"Video {i+1}"))
                                for i, t in enumerate(res.get("video_tracks", []))]
                    self._tracks_cache[cache_key] = (a_tracks, v_tracks)
                    return a_tracks, v_tracks
            except Exception as e:
                log_error(f"get_timeline_tracks (bridge) error: {e}")
            return [], []

        if not self.project:
            return [], []

        target_tl = self.timeline
        if timeline_name and (not target_tl or target_tl.GetName() != timeline_name):
            try:
                cnt = self.project.GetTimelineCount()
                for i in range(1, cnt + 1):
                    tl = self.project.GetTimelineByIndex(i)
                    if tl and tl.GetName() == timeline_name:
                        target_tl = tl
                        break
            except Exception:
                pass

        if not target_tl:
            try:
                target_tl = self.project.GetCurrentTimeline()
            except Exception:
                pass

        if not target_tl:
            return [], []

        audio_tracks = []
        video_tracks = []

        try:
            ac = target_tl.GetTrackCount("audio") or 0
            _get_a_name = getattr(target_tl, "GetTrackName", None)
            for i in range(1, ac + 1):
                tname = ""
                if callable(_get_a_name):
                    try: tname = _get_a_name("audio", i)
                    except Exception: pass
                if not tname: tname = f"Audio {i}"
                audio_tracks.append((i, tname))
        except Exception:
            pass

        try:
            vc = target_tl.GetTrackCount("video") or 0
            _get_v_name = getattr(target_tl, "GetTrackName", None)
            for i in range(1, vc + 1):
                tname = ""
                if callable(_get_v_name):
                    try: tname = _get_v_name("video", i)
                    except Exception: pass
                if not tname: tname = f"Video {i}"
                video_tracks.append((i, tname))
        except Exception:
            pass

        res = (audio_tracks, video_tracks)
        self._tracks_cache[cache_key] = res
        return res

    def get_timeline_clips_layout(self, timeline_name=None, track_indices=None) -> list[dict]:
        """
        Returns a sorted list of clip boundary dicts for timeline preview:
        [{"name": str, "start_s": float, "end_s": float, "track": int, "track_type": str}]
        Supports gaps, overlaps, and multi-track inspection across Direct API and Mailbox Bridge.
        """
        clips_layout = []
        fps = float(self.fps or 24.0)

        if self.backend == 'bridge':
            # INVARIANT: Bridge fingerprint must strip clip names and match Native schema (start, duration, left_offset) 1:1.
            try:
                res = self.bridge_client.call("GetTimelineStructure", {
                    "timeline_name": timeline_name or ""
                }, timeout_secs=5.0)
                if res and res.get("ok"):
                    fps = float(res.get("fps") or fps)
                    tracks = res.get("tracks", [])
                    filtered_tracks = []
                    if track_indices:
                        filtered_tracks = [t for t in tracks if t.get("type") == "audio" and t.get("index") in track_indices]
                    if not filtered_tracks:
                        filtered_tracks = [t for t in tracks if t.get("type") == "audio"]
                    if not filtered_tracks:
                        filtered_tracks = [t for t in tracks if t.get("type") == "video"]

                    for tr in filtered_tracks:
                        tr_idx = tr.get("index", 1)
                        tr_type = tr.get("type", "audio")
                        for c in tr.get("clips", []):
                            s_s = max(0.0, float(c.get("start", 0)) / fps)
                            dur_s = max(0.0, float(c.get("duration", 0)) / fps)
                            if dur_s <= 0.001:
                                continue
                            clips_layout.append({
                                "name": c.get("name") or f"Clip {len(clips_layout)+1}",
                                "start_s": s_s,
                                "end_s": s_s + dur_s,
                                "track": tr_idx,
                                "track_type": tr_type
                            })
            except Exception as e:
                log_error(f"get_timeline_clips_layout (bridge) error: {e}")

        elif self.project:
            try:
                target_tl = self._resolve_target_timeline(timeline_name)
                if target_tl:
                    fps = float(self.fps or target_tl.GetSetting("timelineFrameRate") or 24.0)
                    tl_start_frame = int(target_tl.GetStartFrame() or 0)
                    a_count = target_tl.GetTrackCount("audio") or 0
                    check_tracks = track_indices if track_indices else list(range(1, a_count + 1))
                    for ai in check_tracks:
                        items = target_tl.GetItemListInTrack("audio", ai) or []
                        for item in items:
                            try:
                                abs_s = int(item.GetStart()) - tl_start_frame
                                dur = int(item.GetDuration())
                                if dur <= 0:
                                    continue
                                s_s = max(0.0, abs_s / fps)
                                dur_s = max(0.0, dur / fps)
                                c_name = ""
                                try:
                                    c_name = item.GetName() or ""
                                except Exception:
                                    pass
                                if not c_name:
                                    try:
                                        mpi = item.GetMediaPoolItem()
                                        if mpi:
                                            c_name = mpi.GetName() or mpi.GetClipProperty("Clip Name") or mpi.GetClipProperty("File Name") or ""
                                    except Exception:
                                        pass
                                if not c_name:
                                    c_name = f"A{ai} Clip"

                                clips_layout.append({
                                    "name": c_name,
                                    "start_s": s_s,
                                    "end_s": s_s + dur_s,
                                    "track": ai,
                                    "track_type": "audio"
                                })
                            except Exception:
                                pass
            except Exception as e:
                log_error(f"get_timeline_clips_layout (direct) error: {e}")

        # Deduplicate overlapping identical intervals on multiple tracks and sort by start_s
        unique_clips = []
        seen = set()
        for c in sorted(clips_layout, key=lambda x: (x["start_s"], x["end_s"])):
            key = (round(c["start_s"], 3), round(c["end_s"], 3))
            if key not in seen:
                seen.add(key)
                unique_clips.append(c)

        # Fallback: if clip names are generic or empty, enrich from get_direct_audio_info
        try:
            has_generic_names = any(not c.get("name") or c.get("name").startswith("Clip ") for c in unique_clips)
            if has_generic_names:
                d_info = self.get_direct_audio_info(timeline_name, track_indices)
                d_clips = (d_info or {}).get("clips", [])
                if d_clips:
                    for i, c in enumerate(unique_clips):
                        if not c.get("name") or c.get("name").startswith("Clip "):
                            c_dur = c["end_s"] - c["start_s"]
                            best_match = None
                            for dc in d_clips:
                                if abs(dc.get("duration_s", 0.0) - c_dur) < 0.05:
                                    best_match = dc
                                    break
                            if best_match and best_match.get("file_path"):
                                c["name"] = os.path.basename(best_match["file_path"])
                            elif i < len(d_clips) and d_clips[i].get("file_path"):
                                c["name"] = os.path.basename(d_clips[i]["file_path"])
        except Exception as e:
            pass

        return unique_clips

    def get_next_badwords_edit_index(self, original_name):
        """
        Calculates the next suffix index for the new Edit timeline.
        """
        base_name = re.sub(r" BadWords Edit \d+$", "", original_name)
        idx = 1

        if self.backend == 'bridge':
            self.get_all_timelines()
            for name in (self.bridge_timelines or []):
                if name.startswith(f"{base_name} BadWords Edit "):
                    try:
                        curr_idx = int(name.split(" BadWords Edit ")[-1])
                        if curr_idx >= idx: idx = curr_idx + 1
                    except (ValueError, IndexError):
                        pass
            return base_name, idx

        if not self.project:
            return base_name, 1

        count_map = self.project.GetTimelineCount()
        for i in range(1, count_map + 1):
            tl = self.project.GetTimelineByIndex(i)
            if not tl: continue
            name = tl.GetName()
            if name.startswith(f"{base_name} BadWords Edit "):
                try:
                    curr_idx = int(name.split(" BadWords Edit ")[-1])
                    if curr_idx >= idx: idx = curr_idx + 1
                except (ValueError, IndexError):
                    pass  # nazwa nie zawiera poprawnego indeksu - pomijamy
        
        return base_name, idx

    def _resolve_target_timeline(self, timeline_name: str = None):
        """
        Locates the target timeline object and ensures it is active in DaVinci Resolve.
        In DaVinci Resolve, GetItemListInTrack only returns clips for the currently active timeline.
        """
        if not self.project:
            return None

        curr_tl = None
        try:
            curr_tl = self.project.GetCurrentTimeline()
        except Exception:
            pass

        if curr_tl and (not timeline_name or curr_tl.GetName() == timeline_name):
            self.timeline = curr_tl
            return curr_tl

        count = self.project.GetTimelineCount() or 0
        for i in range(1, count + 1):
            tl = self.project.GetTimelineByIndex(i)
            if tl and tl.GetName() == timeline_name:
                try:
                    self.project.SetCurrentTimeline(tl)
                except Exception:
                    pass
                self.timeline = tl
                return tl

        if timeline_name:
            return None

        if curr_tl:
            self.timeline = curr_tl
            return curr_tl

        return None

    def get_selected_tracks_end_seconds(self, timeline_name, track_indices):
        """
        Returns the end time (in seconds, from position 0) of the last clip on the
        specified audio track indices within the named timeline.

        CRITICAL: DaVinci Resolve's GetStart() returns ABSOLUTE timeline frame positions
        (e.g. if the timeline starts at 01:00:00:00 @ 60fps, GetStartFrame() = 216000).
        GetStart() on a clip that starts at the first frame of the TL would return 216000,
        NOT 0. We must subtract GetStartFrame() to get a 0-based position that matches
        the WAV file timestamps from Whisper.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetDirectAudioInfo", {
                    "timeline_name": timeline_name,
                    "track_indices": track_indices
                }, timeout_secs=10.0)
                if res and res.get("ok"):
                    raw_clips = res.get("clips", [])
                    if not raw_clips:
                        return None
                    fps = float(self.fps or 24.0)
                    start_frame = int(res.get("start_frame") if res.get("start_frame") is not None else (self.bridge_start_frame or 0))
                    max_rel_frame = 0
                    for c in raw_clips:
                        if c.get("track_type") and c.get("track_type") != "audio":
                            continue
                        abs_end = int(c.get("end_frame", 0))
                        rel_end = abs_end - start_frame
                        if rel_end > max_rel_frame:
                            max_rel_frame = rel_end
                    if max_rel_frame > 0:
                        end_seconds = max_rel_frame / fps
                        log_info(f"get_selected_tracks_end_seconds (bridge): selected tracks end at {end_seconds:.3f}s (rel frame {max_rel_frame}).")
                        return end_seconds
            except Exception as e:
                log_error(f"get_selected_tracks_end_seconds (bridge) error: {e}")
            return None

        if not self.project:
            return None

        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                log_error(f"get_selected_tracks_end_seconds: timeline '{timeline_name}' not found.")
                return None

            fps = self.fps
            if not fps or fps == 0:
                return None

            # The offset to subtract - timeline start timecode in frames
            tl_start_frame = target_tl.GetStartFrame()
            log_info(f"get_selected_tracks_end_seconds: tl_start_frame={tl_start_frame}, fps={fps}")

            max_rel_frame = 0  # relative to timeline start = 0
            for idx in track_indices:
                items = target_tl.GetItemListInTrack("audio", idx)
                if not items:
                    log_info(f"  track A{idx}: no items.")
                    continue
                for item in items:
                    abs_end = item.GetStart() + item.GetDuration()
                    rel_end = abs_end - tl_start_frame  # 0-based
                    log_info(f"  track A{idx}: abs_end={abs_end}, rel_end={rel_end} ({rel_end/fps:.2f}s)")
                    if rel_end > max_rel_frame:
                        max_rel_frame = rel_end

            if max_rel_frame == 0:
                log_error(f"get_selected_tracks_end_seconds: no clips found on tracks {track_indices}.")
                return None

            end_seconds = max_rel_frame / fps
            log_info(f"get_selected_tracks_end_seconds: selected tracks end at {end_seconds:.3f}s (rel frame {max_rel_frame}).")
            return end_seconds

        except Exception as e:
            log_error(f"get_selected_tracks_end_seconds error: {e}")
            return None

    @staticmethod
    def _exact_resolve_fps(f_rate: float) -> float:
        """Converts nominal NTSC rates to exact fractional frame rates (24000/1001, 30000/1001, etc.)."""
        try:
            fr = float(f_rate or 24.0)
        except (TypeError, ValueError):
            return 24.0
        if abs(fr - 23.976) < 0.01:
            return 24000.0 / 1001.0
        if abs(fr - 29.97) < 0.01:
            return 30000.0 / 1001.0
        if abs(fr - 47.952) < 0.01:
            return 48000.0 / 1001.0
        if abs(fr - 59.94) < 0.01:
            return 60000.0 / 1001.0
        return fr if fr > 0.0 else 24.0

    def _count_source_audio_streams(self, file_path: str) -> int:
        """
        Fast cached check returning the number of embedded audio streams in `file_path`
        (Decision 6A: multi-stream OBS files fall back to Resolve render so track selection is 100% exact).
        """
        if not file_path or not os.path.isfile(file_path):
            return 0
        cache = getattr(self, "_source_audio_stream_count_cache", None)
        if cache is None:
            cache = {}
            self._source_audio_stream_count_cache = cache
        try:
            st = os.stat(file_path)
            ck = (os.path.abspath(file_path), int(st.st_size), float(st.st_mtime))
        except OSError:
            return 0
        if ck in cache:
            return cache[ck]

        count = 1
        try:
            from osdoc import get_ffprobe_cmd, get_ffmpeg_cmd, get_subprocess_kwargs
            sp_kw = self.os_doc.get_subprocess_kwargs() if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_subprocess_kwargs") else get_subprocess_kwargs()
            ffprobe_bin = self.os_doc.get_ffprobe_cmd() if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_ffprobe_cmd") else get_ffprobe_cmd()
            if ffprobe_bin:
                res = subprocess.run(
                    [ffprobe_bin, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", file_path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace", timeout=8, **sp_kw,
                )
                if res.returncode == 0:
                    lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
                    count = len(lines)
                    cache[ck] = count
                    return count
            ffmpeg_bin = self.os_doc.get_ffmpeg_cmd() if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_ffmpeg_cmd") else get_ffmpeg_cmd()
            if ffmpeg_bin:
                import assembler as _asm
                res_ff = subprocess.run(
                    [ffmpeg_bin, "-nostdin", "-i", file_path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", timeout=8, **sp_kw,
                )
                parsed = _asm.parse_ffmpeg_probe_stderr(res_ff.stderr or "")
                count = len(parsed.get("audio_streams") or [])
        except Exception:
            count = 1
        cache[ck] = count
        return count

    def get_direct_audio_info(self, timeline_name, track_indices=None):
        """
        Uses Resolve's scripting API to inspect the audio clips on the given timeline
        WITHOUT requiring an XML export.
        # INVARIANT (Decision 6A): Both Bridge (Free 21.1+) and Native paths reject direct extraction
        # and fall back to Resolve render if any clip has speed != 100%, Audio FX, disabled clip/track,
        # or if any source container holds >=2 audio streams (e.g. OBS Game + Mic recordings).
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetDirectAudioInfo", {
                    "timeline_name": timeline_name,
                    "track_indices": track_indices
                }, timeout_secs=10.0)
                if res and res.get("ok"):
                    if res.get("requires_render"):
                        log_info(
                            f"get_direct_audio_info (bridge): requires_render=True "
                            f"(reason={res.get('render_reason') or 'unknown'}) - falling back to render."
                        )
                        return None
                    raw_clips = res.get("clips", [])
                    if not raw_clips:
                        return None
                    # Filter for AUDIO tracks first! Every audio clip MUST have a valid file_path on disk.
                    raw_audio_clips = [c for c in raw_clips if c.get("track_type") == "audio"]
                    if raw_audio_clips:
                        for c in raw_audio_clips:
                            fp = c.get("file_path") or ""
                            if not fp or not os.path.isfile(fp):
                                log_info(
                                    f"get_direct_audio_info (bridge): audio clip missing valid file_path '{fp}' - falling back to render."
                                )
                                return None
                        audio_clips = raw_audio_clips
                    else:
                        # Fallback if no audio tracks found, try video clips with valid file_path
                        audio_clips = [c for c in raw_clips if c.get("file_path")]
                    if not audio_clips:
                        return None
                    # Guard clip_enabled / clip_speed / audio_fx even if older Bridge omitted requires_render
                    for c in audio_clips:
                        if c.get("clip_enabled") is False:
                            log_info("get_direct_audio_info (bridge): disabled clip detected - falling back to render.")
                            return None
                        try:
                            spd = float(c.get("clip_speed", 100.0) or 100.0)
                            if abs(spd - 100.0) > 0.5:
                                log_info(f"get_direct_audio_info (bridge): clip speed {spd}% - falling back to render.")
                                return None
                        except (TypeError, ValueError):
                            pass
                        fx_str = str(c.get("audio_fx") or "").strip()
                        if fx_str not in ("", "0", "None", "false", "nil"):
                            log_info(f"get_direct_audio_info (bridge): Audio FX '{fx_str}' - falling back to render.")
                            return None

                    ordered_sources = []
                    seen_sources = set()
                    for c in audio_clips:
                        fp = c.get("file_path") or ""
                        if not fp:
                            continue
                        norm_fp = os.path.normcase(os.path.abspath(fp))
                        if norm_fp not in seen_sources:
                            seen_sources.add(norm_fp)
                            ordered_sources.append(fp)

                    if not (1 <= len(ordered_sources) <= self.MAX_DIRECT_AUDIO_SOURCES):
                        log_info(
                            f"get_direct_audio_info (bridge): {len(ordered_sources)} source file(s) "
                            f"(limit 1..{self.MAX_DIRECT_AUDIO_SOURCES}) - falling back to render."
                        )
                        return None

                    for fp in ordered_sources:
                        if not os.path.isfile(fp):
                            log_info(f"get_direct_audio_info (bridge): source not on disk '{fp}' - falling back to render.")
                            return None
                        # Decision 6A: Multi-stream source container (e.g. OBS Game + Mic) -> let Resolve render exact track
                        if self._count_source_audio_streams(fp) >= 2:
                            log_info(
                                f"get_direct_audio_info (bridge): multi-stream source file '{os.path.basename(fp)}' "
                                f"(>=2 audio streams) - falling back to Resolve render for exact track selection."
                            )
                            return None

                    fps = self._exact_resolve_fps(float(res.get("fps") or self.fps or 24.0))
                    tl_start_frame = int(
                        res.get("tl_start_frame")
                        if res.get("tl_start_frame") is not None
                        else (res.get("start_frame") if res.get("start_frame") is not None else (self.bridge_start_frame or 0))
                    )

                    # Deduplicate parallel audio tracks (e.g. A1 + A2 stereo pair from the SAME file).
                    # Simultaneous clips from DIFFERENT files keep distinct keys and trigger overlap -> render.
                    seen_intervals = set()
                    unique_clips = []
                    for c in audio_clips:
                        fp = c.get("file_path") or ""
                        norm_fp = os.path.normcase(os.path.abspath(fp)) if fp else ""
                        key = (c.get("start_frame"), c.get("duration"), c.get("left_offset"), norm_fp)
                        if key in seen_intervals:
                            continue
                        seen_intervals.add(key)
                        unique_clips.append(c)

                    if len(unique_clips) > self.MAX_DIRECT_AUDIO_CLIPS:
                        log_info(
                            f"get_direct_audio_info (bridge): {len(unique_clips)} clips exceed cap "
                            f"({self.MAX_DIRECT_AUDIO_CLIPS}) - falling back to render."
                        )
                        return None

                    # Resolve 0-based timeline start frames (supports both absolute start_frame + tl_start_frame and explicit rel_start_frame)
                    raw_starts = [int(c.get("start_frame", 0) or 0) for c in unique_clips]
                    min_raw_start = min(raw_starts) if raw_starts else 0
                    base_offset = tl_start_frame if (tl_start_frame > 0 and min_raw_start >= tl_start_frame) else 0
                    for c in unique_clips:
                        if c.get("rel_start_frame") is not None:
                            c["_rel_start_f"] = max(0, int(c.get("rel_start_frame") or 0))
                        else:
                            c["_rel_start_f"] = max(0, int(c.get("start_frame", 0) or 0) - base_offset)

                    # Sort unique clips by relative timeline start frame
                    unique_clips.sort(key=lambda c: c["_rel_start_f"])

                    # If multiple clips exist, check for timeline overlap:
                    for i in range(len(unique_clips) - 1):
                        end_f = int(unique_clips[i]["_rel_start_f"]) + int(unique_clips[i].get("duration", 0) or 0)
                        next_start_f = int(unique_clips[i+1]["_rel_start_f"])
                        if end_f > next_start_f:
                            log_info("get_direct_audio_info (bridge): overlapping audio clips on timeline, falling back to render.")
                            return None

                    clips_seconds = [
                        {
                            "src_in_s": float(c.get("left_offset", 0)) / fps,
                            "duration_s": float(c.get("duration", 0)) / fps,
                            "tl_start_s": float(c["_rel_start_f"]) / fps,
                            "file_path": c.get("file_path", ""),
                        }
                        for c in unique_clips
                    ]
                    if len(ordered_sources) > 1:
                        mode = "multi_source"
                    elif len(clips_seconds) == 1:
                        mode = "single_uncut"
                    else:
                        mode = "single_source_multicopy"
                    return {
                        "mode": mode,
                        "source_file": ordered_sources[0],
                        "source_files": ordered_sources,
                        "clips": clips_seconds,
                        "fps": fps,
                    }
            except Exception as e:
                log_error(f"get_direct_audio_info (bridge) error: {e}")
            return None

        if not self.project:
            return None

        target_tl = self._resolve_target_timeline(timeline_name)
        if not target_tl:
            log_info(f"get_direct_audio_info: timeline '{timeline_name}' not found.")
            return None

        try:
            fps = self.fps
            try:
                fps = float(target_tl.GetSetting("timelineFrameRate")) or fps
            except Exception:
                pass
            fps = self._exact_resolve_fps(fps)

            a_track_count = target_tl.GetTrackCount("audio")
            if a_track_count == 0:
                return None

            # Which audio tracks to inspect
            if track_indices:
                check_tracks = [i for i in track_indices if 1 <= i <= a_track_count]
            else:
                check_tracks = list(range(1, a_track_count + 1))

            if not check_tracks:
                return None

            tl_start_frame = int(target_tl.GetStartFrame())
            ordered_sources = []
            seen_sources = set()
            seen_clip_keys = set()
            collected_clips = []  # {src_in_f, src_out_f, tl_start_f, file_path}

            for ai in check_tracks:
                try:
                    if hasattr(target_tl, "GetIsTrackEnabled") and target_tl.GetIsTrackEnabled("audio", ai) is False:
                        if track_indices:
                            log_info(f"get_direct_audio_info: selected track A{ai} is disabled - render required.")
                            return None
                        continue
                except Exception:
                    pass

                raw_items = target_tl.GetItemListInTrack("audio", ai)
                if not raw_items:
                    continue

                for item in raw_items:
                    try:
                        # -- Clip enabled check --
                        try:
                            if hasattr(item, "GetClipEnabled") and item.GetClipEnabled() is False:
                                log_info(f"get_direct_audio_info: clip on A{ai} is disabled - render required.")
                                return None
                        except Exception:
                            pass

                        # -- Speed check --
                        # GetProperty returns a string; '100.00' means normal speed.
                        try:
                            speed_str = item.GetProperty("Clip Speed") or ""
                            speed_val = float(speed_str.replace("%", "").strip() or "100")
                            if abs(speed_val - 100.0) > 0.5:
                                log_info(f"get_direct_audio_info: clip on A{ai} has speed {speed_val}% - render required.")
                                return None
                        except (ValueError, AttributeError):
                            pass  # property unavailable - assume normal speed

                        # -- Audio FX check --
                        try:
                            fx = item.GetProperty("Audio FX") or ""
                            if str(fx).strip() not in ("", "0", "None", "false"):
                                log_info(f"get_direct_audio_info: clip on A{ai} has Audio FX '{fx}' - render required.")
                                return None
                        except Exception:
                            pass  # property unavailable - assume no FX

                        # -- Media pool item / file path --
                        pool_item = item.GetMediaPoolItem()
                        if not pool_item:
                            log_info(f"get_direct_audio_info: clip on A{ai} has no pool item - render required.")
                            return None

                        fp = pool_item.GetClipProperty("File Path") or ""
                        if not fp:
                            log_info(f"get_direct_audio_info: clip on A{ai} has no file path - render required.")
                            return None

                        if not os.path.isfile(fp):
                            log_info(f"get_direct_audio_info: source not on disk: '{fp}' - render required.")
                            return None

                        norm_fp = os.path.normcase(os.path.abspath(fp))
                        if norm_fp not in seen_sources:
                            seen_sources.add(norm_fp)
                            ordered_sources.append(fp)

                        # -- Clip geometry (all in frames) --
                        abs_start = int(item.GetStart())
                        duration = int(item.GetDuration())
                        src_in_f = int(item.GetLeftOffset())  # offset from media head
                        tl_rel_start = abs_start - tl_start_frame

                        # Deduplicate only identical intervals from the SAME normalized file path
                        clip_key = (tl_rel_start, duration, src_in_f, norm_fp)
                        if clip_key in seen_clip_keys:
                            continue
                        seen_clip_keys.add(clip_key)

                        collected_clips.append({
                            "src_in_f":   src_in_f,
                            "src_out_f":  src_in_f + duration,
                            "tl_start_f": tl_rel_start,  # 0-based
                            "file_path":  fp,
                        })

                    except Exception as ci_err:
                        log_error(f"get_direct_audio_info: skipping clip on A{ai}: {ci_err}")
                        return None  # conservative: any error -> render

            if not collected_clips:
                log_info("get_direct_audio_info: no clips found.")
                return None

            if not (1 <= len(ordered_sources) <= self.MAX_DIRECT_AUDIO_SOURCES):
                log_info(
                    f"get_direct_audio_info: {len(ordered_sources)} source files "
                    f"(limit 1..{self.MAX_DIRECT_AUDIO_SOURCES}) - render required."
                )
                return None

            if not (1 <= len(collected_clips) <= self.MAX_DIRECT_AUDIO_CLIPS):
                log_info(
                    f"get_direct_audio_info: {len(collected_clips)} clips "
                    f"(limit 1..{self.MAX_DIRECT_AUDIO_CLIPS}) - render required."
                )
                return None

            # Decision 6A: Multi-stream source container (e.g. OBS Game + Mic) -> let Resolve render exact track
            for fp in ordered_sources:
                if self._count_source_audio_streams(fp) >= 2:
                    log_info(
                        f"get_direct_audio_info: multi-stream source file '{os.path.basename(fp)}' "
                        f"(>=2 audio streams) - render required for exact track selection."
                    )
                    return None

            # Sort by timeline position
            collected_clips.sort(key=lambda c: c["tl_start_f"])

            # Check for timeline overlap:
            for i in range(len(collected_clips) - 1):
                end_f = collected_clips[i]["tl_start_f"] + (collected_clips[i]["src_out_f"] - collected_clips[i]["src_in_f"])
                next_start_f = collected_clips[i+1]["tl_start_f"]
                if end_f > next_start_f:
                    log_info("get_direct_audio_info: overlapping clips detected across tracks - render required.")
                    return None

            # Convert frame counts to seconds for FFmpeg
            clips_seconds = [
                {
                    "src_in_s":   c["src_in_f"] / fps,
                    "duration_s": (c["src_out_f"] - c["src_in_f"]) / fps,
                    "tl_start_s": float(max(0, c["tl_start_f"])) / fps,
                    "file_path":  c["file_path"],
                }
                for c in collected_clips
            ]

            if len(ordered_sources) > 1:
                mode = "multi_source"
            elif len(clips_seconds) == 1:
                mode = "single_uncut"
            else:
                mode = "single_source_multicopy"
            log_info(
                f"get_direct_audio_info: mode={mode}, sources={len(ordered_sources)}, "
                f"clips={len(clips_seconds)}, fps={fps}, primary='{ordered_sources[0]}'"
            )
            return {
                "mode":         mode,
                "source_file":  ordered_sources[0],
                "source_files": ordered_sources,
                "clips":        clips_seconds,
                "fps":          fps,
            }

        except Exception as e:
            log_error(f"get_direct_audio_info: unexpected error: {e}")
            return None

    def compute_timeline_fingerprint(self, timeline_name):
        """
        Generate a content-based SHA-256 fingerprint for a DaVinci Resolve timeline.

        The hash is computed from the timeline's structural content (clip layout),
        NOT its name. This means:
        - Renaming the timeline does NOT change the fingerprint.
        - Adding/removing/moving clips DOES change it.

        Hash inputs:
        - FPS, start frame offset
        - For each track (audio + video), for each clip:
            - Source file basename (portable across machines)
            - Source file size (catches re-renders of same-name files)
            - Clip start frame (relative to TL start)
            - Clip duration (frames)
            - Clip left offset (source in-point)
        """
        import hashlib

        if self.backend == 'bridge':
            # INVARIANT: Bridge fingerprint must strip clip names and match Native schema (start, duration, left_offset) 1:1.
            try:
                res = self.bridge_client.call("GetTimelineStructure", {
                    "timeline_name": timeline_name
                }, timeout_secs=15.0)
                if res and res.get("ok"):
                    norm_tracks = []
                    for tr in (res.get("tracks") or []):
                        clips = []
                        for c in (tr.get("clips") or []):
                            clips.append({
                                "start": int(c.get("start") or 0),
                                "duration": int(c.get("duration") or 0),
                                "left_offset": int(c.get("left_offset") or 0),
                            })
                        if clips:
                            norm_tracks.append({
                                "type": tr.get("type", ""),
                                "index": int(tr.get("index") or 0),
                                "clips": clips,
                            })
                    fp_data = {
                        "fps": float(res.get("fps") or self.fps or 24.0),
                        "start_frame": int(res.get("start_frame") or 0),
                        "tracks": norm_tracks
                    }
                    canonical = json.dumps(fp_data, sort_keys=True, separators=(',', ':'))
                    fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
                    log_info(f"compute_timeline_fingerprint (bridge): '{timeline_name}' → {fingerprint[:16]}...")
                    return fingerprint
            except Exception as e:
                log_error(f"compute_timeline_fingerprint (bridge) error: {e}")
                self._report_bridge_technical_error("compute_timeline_fingerprint", e)
            return None

        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                log_error(f"compute_timeline_fingerprint: timeline '{timeline_name}' not found.")
                return None

            fps = self.fps
            try:
                fps = float(target_tl.GetSetting("timelineFrameRate")) or fps
            except Exception:
                pass

            tl_start_frame = int(target_tl.GetStartFrame())

            fp_data = {
                "fps": fps,
                "start_frame": tl_start_frame,
                "tracks": []
            }

            for track_type in ("video", "audio"):
                try:
                    track_count = target_tl.GetTrackCount(track_type)
                except Exception:
                    continue
                for idx in range(1, track_count + 1):
                    try:
                        items = target_tl.GetItemListInTrack(track_type, idx)
                    except Exception:
                        continue
                    if not items:
                        continue
                    track_clips = []
                    for item in items:
                        try:
                            pool_item = item.GetMediaPoolItem()
                            track_clips.append({
                                "start": int(item.GetStart()) - tl_start_frame,
                                "duration": int(item.GetDuration()),
                                "left_offset": int(item.GetLeftOffset()),
                            })
                        except Exception:
                            # Include a placeholder so clip count is preserved in hash
                            track_clips.append({"start": 0, "duration": 0, "left_offset": 0})
                    fp_data["tracks"].append({
                        "type": track_type,
                        "index": idx,
                        "clips": track_clips
                    })

            canonical = json.dumps(fp_data, sort_keys=True, separators=(',', ':'))
            fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
            log_info(f"compute_timeline_fingerprint: '{timeline_name}' → {fingerprint[:16]}...")
            return fingerprint

        except Exception as e:
            log_error(f"compute_timeline_fingerprint error: {e}")
            return None

    def find_timeline_by_fingerprint(self, target_fingerprint, preferred_name: str = None):
        """
        Scan timelines in the current project and find one whose
        content fingerprint matches the target.
        Fast path: checks preferred_name first to prevent unnecessary scans and UI lag.

        Returns (timeline_name, exact_match) or (None, False).
        """
        if not target_fingerprint or not self.is_connected():
            return None, False

        try:
            # 1. Fast path: check preferred_name first!
            if preferred_name:
                fp = self.compute_timeline_fingerprint(preferred_name)
                if fp and fp == target_fingerprint:
                    log_info(f"find_timeline_by_fingerprint: fast match found on preferred_name → '{preferred_name}'")
                    return preferred_name, True

            # 2. Otherwise scan remaining timelines
            tls = self.get_all_timelines()
            for tl_name in tls:
                if preferred_name and tl_name == preferred_name:
                    continue
                fp = self.compute_timeline_fingerprint(tl_name)
                if fp and fp == target_fingerprint:
                    log_info(f"find_timeline_by_fingerprint: match found → '{tl_name}'")
                    return tl_name, True
        except Exception as e:
            log_error(f"find_timeline_by_fingerprint error: {e}")

        return None, False

    def timeline_exists(self, timeline_name):
        """Returns True if a timeline with the given name exists in the current project."""
        if self.backend == 'bridge':
            if not self.bridge_timelines:
                self.get_all_timelines()
            return timeline_name in (self.bridge_timelines or [])
        try:
            if not self.project: return False
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == timeline_name:
                    return True
            return False
        except Exception:
            return False

    def delete_timeline_by_name(self, timeline_name: str) -> bool:
        """Deletes a timeline by name from the media pool."""
        if not timeline_name:
            return False
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("DeleteTimelineByName", {"timeline_name": timeline_name}, timeout_secs=5.0)
                if res and res.get("ok"):
                    if timeline_name in self.bridge_timelines:
                        self.bridge_timelines.remove(timeline_name)
                    return True
                return False
            except Exception as e:
                log_error(f"delete_timeline_by_name (bridge) error: {e}")
                return False
        if not self.project or not self.media_pool:
            return False
        try:
            count = self.project.GetTimelineCount() or 0
            for i in range(count, 0, -1):
                t = self.project.GetTimelineByIndex(i)
                if t and t.GetName() == timeline_name:
                    return bool(self.media_pool.DeleteTimelines([t]))
        except Exception as e:
            log_error(f"delete_timeline_by_name error: {e}")
        return False

    def get_next_xml_index(self, source_tl_name):
        """
        Calculates the next suffix index for BadWords Filtered timelines.
        Format: '{source_tl_name} BadWords Filtered N'
        """
        base_name = re.sub(r" BadWords (Filtered|Edit) \d+$", "", source_tl_name)
        idx = 1
        if self.backend == 'bridge':
            for name in (self.bridge_timelines or []):
                if name.startswith(f"{base_name} BadWords Filtered "):
                    try:
                        curr_idx = int(name.split(" BadWords Filtered ")[-1])
                        if curr_idx >= idx: idx = curr_idx + 1
                    except (ValueError, IndexError):
                        pass
            return base_name, idx

        if not self.project:
            return base_name, 1

        count_map = self.project.GetTimelineCount()
        for i in range(1, count_map + 1):
            tl = self.project.GetTimelineByIndex(i)
            if not tl: continue
            name = tl.GetName()
            if name.startswith(f"{base_name} BadWords Filtered "):
                try:
                    curr_idx = int(name.split(" BadWords Filtered ")[-1])
                    if curr_idx >= idx: idx = curr_idx + 1
                except (ValueError, IndexError):
                    pass  # nazwa nie zawiera poprawnego indeksu - pomijamy
        return base_name, idx

    def _get_or_create_folder(self, parent_folder, name):
        """Returns existing subfolder by name, or creates it."""
        try:
            for sub in parent_folder.GetSubFolderList():
                if sub.GetName() == name:
                    return sub
            return self.media_pool.AddSubFolder(parent_folder, name)
        except Exception as e:
            log_error(f"_get_or_create_folder('{name}') error: {e}")
            return None

    def get_badwords_root_bin(self):
        """Returns (or creates) the top-level 'BadWords' bin under Master."""
        try:
            root = self.media_pool.GetRootFolder()
            return self._get_or_create_folder(root, "BadWords")
        except Exception as e:
            log_error(f"get_badwords_root_bin error: {e}")
            return None

    def get_badwords_edits_bin(self):
        """Returns (or creates) BadWords/Edits - for final assembled timelines."""
        bw = self.get_badwords_root_bin()
        if not bw: return None
        return self._get_or_create_folder(bw, "Edits")

    def get_badwords_resources_bin(self):
        """Returns (or creates) BadWords/Resources - for all intermediate files."""
        bw = self.get_badwords_root_bin()
        if not bw: return None
        return self._get_or_create_folder(bw, "Resources")

    def move_to_badwords_bin(self, item_name, bin_type="resources"):
        """
        Moves a Media Pool item by name to the appropriate BadWords bin.
        bin_type: 'edits' or 'resources'
        """
        try:
            target_bin = self.get_badwords_edits_bin() if bin_type == "edits" else self.get_badwords_resources_bin()
            if not target_bin:
                return
            item = self.find_timeline_item_recursive(self.media_pool.GetRootFolder(), item_name)
            if item:
                self.media_pool.MoveClips([item], target_bin)
                log_info(f"Moved '{item_name}' to BadWords/{bin_type.capitalize()}.")
        except Exception as e:
            log_error(f"move_to_badwords_bin('{item_name}') error: {e}")

    def find_timeline_item_recursive(self, folder, name):
        """Recursively finds a timeline MediaPoolItem by name."""
        for clip in folder.GetClipList():
            if clip.GetClipProperty("Type") == "Timeline" and clip.GetName() == name:
                return clip
        
        for sub in folder.GetSubFolderList():
            res = self.find_timeline_item_recursive(sub, name)
            if res: return res
        return None

    def delete_item(self, item):
        if self.media_pool and item:
            try:
                self.media_pool.DeleteClips([item])
            except Exception as e:
                log_error(f"delete_item: DeleteClips failed: {e}")

    def get_timeline_source_files(self, timeline_name, track_indices=None):
        """
        Returns a list of all unique file paths used by clips on the specified timeline (audio and video).
        Supports both direct Python API and Bridge IPC backend.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetDirectAudioInfo", {
                    "timeline_name": timeline_name,
                    "track_indices": track_indices
                }, timeout_secs=10.0)
                if res and res.get("ok"):
                    clips = res.get("clips", [])
                    fps = [c.get("file_path") for c in clips if c.get("file_path")]
                    return list(dict.fromkeys(fps))
            except Exception as e:
                log_error(f"get_timeline_source_files (bridge) error: {e}")
            return []

        if not self.project: return []
        
        target_tl = self._resolve_target_timeline(timeline_name)
        if not target_tl: return []
        
        source_paths = set()
        
        # 1. Check audio tracks
        a_track_count = target_tl.GetTrackCount("audio") or 0
        check_tracks = track_indices if track_indices else list(range(1, a_track_count + 1))
        for ai in check_tracks:
            if not (1 <= ai <= a_track_count): continue
            items = target_tl.GetItemListInTrack("audio", ai)
            for item in (items or []):
                try:
                    pool_item = item.GetMediaPoolItem()
                    if pool_item:
                        fp = pool_item.GetClipProperty("File Path")
                        if fp:
                            source_paths.add(fp)
                except Exception:
                    pass

        # 2. Check video tracks for original video clips
        v_track_count = target_tl.GetTrackCount("video") or 0
        for vi in range(1, v_track_count + 1):
            items = target_tl.GetItemListInTrack("video", vi)
            for item in (items or []):
                try:
                    pool_item = item.GetMediaPoolItem()
                    if pool_item:
                        fp = pool_item.GetClipProperty("File Path")
                        if fp:
                            source_paths.add(fp)
                except Exception:
                    pass
                    
        return list(source_paths)
