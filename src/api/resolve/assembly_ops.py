#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: api/resolve/assembly_ops.py
ROLE: Resolve DRT/FCP7 XML export, filtering, cut assembly, and clip color operations mixin.
"""

import os
import re
import sys

from . import _resolve_time_mod
from engine.frame_math import get_fcp7_rate_params, op_resolve_color

try:
    from osdoc import log_error, log_info, log_warn
except ImportError:
    def log_error(m): print(f"[ERR] {m}")
    def log_info(m): print(f"[INFO] {m}")
    def log_warn(m): print(f"[WARN] {m}")


class ResolveAssemblyOpsMixin:
    """DRT/XML export, import, cut assembly, and clip color management."""

    def can_use_drt(self, timeline_name: str = None) -> bool:
        """
        Fast probe to check if native DRT export is supported and non-blocking on this Resolve instance.
        Returns False immediately without freezing UI if DRT export is blocked or restricted.
        """
        if self.is_free_21_1_or_newer():
            return False

        if getattr(self, '_drt_probe_cached', None) is True:
            return True

        from osdoc import get_resolve_exchange_temp_dir
        temp_probe_path = os.path.join(get_resolve_exchange_temp_dir(self.os_doc, self), f"bw_drt_probe_{int(_resolve_time_mod().time())}.drt")
        try:
            ok, _ = self.export_timeline_drt(timeline_name or "", temp_probe_path, timeout_secs=8.0)
            if ok:
                self._drt_probe_cached = True
            try:
                if os.path.exists(temp_probe_path):
                    os.remove(temp_probe_path)
            except Exception:
                pass
            log_info(f"can_use_drt: DRT capability probe result: {bool(ok)}")
            return bool(ok)
        except Exception as e:
            log_info(f"can_use_drt: DRT capability probe exception: {e}")
            return False

    def export_timeline_drt(self, timeline_name: str, output_path: str, timeout_secs: float = 15.0) -> tuple[bool, int]:
        """
        Exports the named timeline as native .drt to output_path.
        Returns (success: bool, start_frame: int).
        Uses a fast timeout (default 3.0s) so blocked exports never freeze the UI.
        """
        if self.backend == 'bridge':
            if self.is_free_21_1_or_newer():
                log_info("export_timeline_drt: Resolve Free 21.1+ detected - bypassing DRT export directly to XML.")
                return False, 0
            try:
                res = self.bridge_client.call("ExportTimelineDrt", {
                    "timeline_name": timeline_name,
                    "output_path": output_path
                }, timeout_secs=timeout_secs)
                if res and res.get("ok"):
                    return True, int(res.get("start_frame") or 0)
                log_error(f"export_timeline_drt (bridge) failed: {res}")
                return False, 0
            except Exception as e:
                log_error(f"export_timeline_drt (bridge) error: {e}")
                return False, 0

        try:
            target_tl = None
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == timeline_name:
                    target_tl = tl
                    break
            if not target_tl:
                log_error(f"export_timeline_drt: timeline '{timeline_name}' not found.")
                return False, 0
            export_type = getattr(self.resolve, 'EXPORT_DRT', 1)
            ok = target_tl.Export(output_path, export_type)
            start_f = target_tl.GetStartFrame() or 0
            return bool(ok and os.path.exists(output_path)), start_f
        except Exception as e:
            log_error(f"export_timeline_drt error: {e}")
            return False, 0

    def import_timeline_drt(self, drt_path: str, timeline_name: str = None) -> tuple[bool, str]:
        """
        Imports a native .drt file into Resolve as a timeline.
        Returns (success: bool, actual_timeline_name: str).
        """
        if self.backend == 'bridge':
            try:
                payload = {"drt_path": drt_path}
                if timeline_name:
                    payload["timeline_name"] = timeline_name
                res = self.bridge_client.call("ImportTimelineDrt", payload, timeout_secs=30.0)
                if res and res.get("ok"):
                    actual = res.get("timeline_name") or timeline_name or ""
                    if actual and actual not in self.bridge_timelines:
                        self.bridge_timelines.append(actual)
                    return True, actual
                log_error(f"import_timeline_drt (bridge) failed: {res}")
                return False, ""
            except Exception as e:
                log_error(f"import_timeline_drt (bridge) error: {e}")
                return False, ""

        try:
            if not self.media_pool:
                log_error("import_timeline_drt: media_pool not available.")
                return False, ""
            root_folder = self.media_pool.GetRootFolder()
            if root_folder:
                self.media_pool.SetCurrentFolder(root_folder)
            new_tl = self.media_pool.ImportTimelineFromFile(drt_path)
            if not new_tl:
                return False, ""
            actual_name = new_tl.GetName()
            if timeline_name and timeline_name != actual_name:
                try:
                    new_tl.SetName(timeline_name)
                    actual_name = new_tl.GetName()
                except Exception:
                    pass
            return True, actual_name
        except Exception as e:
            log_error(f"import_timeline_drt error: {e}")
            return False, ""

    def export_timeline_xml(self, timeline_name, output_path):
        """
        Exports the named timeline as FCP7 XML to output_path.
        Returns True on success, False otherwise.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("ExportTimelineXml", {
                    "timeline_name": timeline_name,
                    "output_path": output_path
                }, timeout_secs=30.0)
                return bool(res and res.get("ok"))
            except Exception as e:
                log_error(f"export_timeline_xml (bridge) error: {e}")
                return False

        try:
            target_tl = None
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == timeline_name:
                    target_tl = tl
                    break

            if not target_tl:
                log_error(f"export_timeline_xml: timeline '{timeline_name}' not found.")
                return False

            export_type = getattr(self.resolve, 'EXPORT_FCP_7_XML', None)
            if export_type is None:
                log_error("export_timeline_xml: resolve.EXPORT_FCP_7_XML constant not available.")
                return False

            result = target_tl.Export(output_path, export_type)
            if result:
                log_info(f"Exported timeline XML: {output_path}")
            else:
                log_error(f"export_timeline_xml: Export() returned False for '{timeline_name}'.")
            return bool(result)
        except Exception as e:
            log_error(f"export_timeline_xml error: {e}")
            return False

    def import_timeline_xml(self, xml_path: str, timeline_name: str = None) -> bool:
        """
        Imports an FCP7 XML into Resolve as a timeline.
        Works across both native API and Mailbox Bridge.
        """
        if self.backend == 'bridge':
            try:
                payload = {"xml_path": xml_path}
                if timeline_name:
                    payload["timeline_name"] = timeline_name
                res = self.bridge_client.call("ImportTimelineXml", payload, timeout_secs=30.0)
                if res and res.get("ok"):
                    imported_name = res.get("timeline_name") or timeline_name
                    self._last_imported_timeline_name = imported_name or ""
                    if imported_name and imported_name not in self.bridge_timelines:
                        self.bridge_timelines.append(imported_name)
                    return True
                log_error(f"import_timeline_xml (bridge) failed: {res}")
                return False
            except Exception as e:
                log_error(f"import_timeline_xml (bridge) error: {e}")
                return False

        try:
            if not self.media_pool:
                log_error("import_timeline_xml: media_pool not available.")
                return False

            root_folder = self.media_pool.GetRootFolder()
            if root_folder:
                self.media_pool.SetCurrentFolder(root_folder)

            import_options = {"importSourceClips": True}
            if timeline_name:
                import_options["timelineName"] = timeline_name

            new_tl = self.media_pool.ImportTimelineFromFile(xml_path, import_options)
            if not new_tl and timeline_name:
                new_tl = self.media_pool.ImportTimelineFromFile(
                    xml_path, {"timelineName": timeline_name, "importSourceClips": False}
                )
            if not new_tl and timeline_name:
                new_tl = self.media_pool.ImportTimelineFromFile(
                    xml_path, {"timelineName": timeline_name}
                )
            if not new_tl:
                new_tl = self.media_pool.ImportTimelineFromFile(xml_path)
            if new_tl is not None:
                try:
                    self._last_imported_timeline_name = new_tl.GetName() or timeline_name or ""
                except Exception:
                    self._last_imported_timeline_name = timeline_name or ""
            else:
                self._last_imported_timeline_name = ""
            return bool(new_tl is not None)
        except Exception as e:
            log_error(f"import_timeline_xml error: {e}")
            return False

    def assemble_nested_timeline(self, source_timeline_name: str, new_timeline_name: str, ops: list) -> bool:
        """
        TIER 3 fallback: Assembles a new timeline by slicing the source timeline as a nested MediaPoolItem.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("AssembleNestedTimeline", {
                    "source_timeline_name": source_timeline_name,
                    "new_timeline_name": new_timeline_name,
                    "ops": ops
                }, timeout_secs=60.0)
                if res and res.get("ok"):
                    if new_timeline_name not in self.bridge_timelines:
                        self.bridge_timelines.append(new_timeline_name)
                    return True
                log_error(f"assemble_nested_timeline (bridge) failed: {res}")
                return False
            except Exception as e:
                log_error(f"assemble_nested_timeline (bridge) error: {e}")
                return False

        try:
            if not self.media_pool or not self.project:
                log_error("assemble_nested_timeline: media_pool or project not available.")
                return False

            root = self.media_pool.GetRootFolder()
            src_item = self.find_timeline_item_recursive(root, source_timeline_name)
            if not src_item:
                for c in (root.GetClipList() or []):
                    if c.GetName() == source_timeline_name:
                        src_item = c
                        break
            if not src_item:
                log_error(f"assemble_nested_timeline: source timeline item '{source_timeline_name}' not found in Media Pool.")
                return False

            new_tl = self.media_pool.CreateEmptyTimeline(new_timeline_name)
            if not new_tl:
                log_error(f"assemble_nested_timeline: CreateEmptyTimeline failed for '{new_timeline_name}'.")
                return False

            self.project.SetCurrentTimeline(new_tl)
            clip_infos = []
            for op in ops:
                sf = int(op.get('s', op.get('startFrame', 0)))
                ef = int(op.get('e', op.get('endFrame', 0)))
                if ef > sf:
                    clip_infos.append({
                        "mediaPoolItem": src_item,
                        "startFrame": sf,
                        "endFrame": ef
                    })
            if not clip_infos:
                return False
            return bool(self.media_pool.AppendToTimeline(clip_infos))
        except Exception as e:
            log_error(f"assemble_nested_timeline error: {e}")
            return False

    def filter_xml_tracks(self, input_path, output_path, track_indices):
        """
        Filters an FCP7 XML file to keep only the specified audio track indices (1-based).
        Video clips are trimmed to end at the max end frame of the kept audio tracks.
        Returns True on success, False otherwise.
        """
        try:
            import xml.etree.ElementTree as ET

            tree = ET.parse(input_path)
            root = tree.getroot()

            keep_set = set(track_indices)

            # Diagnostic: log media paths
            all_paths = [el.text for el in root.iter('pathurl') if el.text]
            log_info(f"filter_xml_tracks: media paths in XML: {all_paths[:10]}")

            # ── Step 1: Filter audio tracks, collect kept elements ─────────────
            kept_track_elements = []
            for audio_section in root.iter('audio'):
                tracks = audio_section.findall('track')
                log_info(f"filter_xml_tracks: found {len(tracks)} audio tracks; keeping {sorted(keep_set)}")
                for i, t in enumerate(tracks):
                    clips = t.findall('.//name')
                    clip_name = clips[0].text if clips else '(unknown)'
                    log_info(f"  track[{i+1}]: '{clip_name}' -> {'KEEP' if (i+1) in keep_set else 'REMOVE'}")
                for idx, track in reversed(list(enumerate(tracks))):
                    if (idx + 1) not in keep_set:
                        audio_section.remove(track)
                    else:
                        kept_track_elements.append(track)

            # ── Step 2: Find max end frame of kept audio tracks ───────────────
            max_end_frame = None
            for track in kept_track_elements:
                for clipitem in track.findall('.//clipitem'):
                    end_el = clipitem.find('end')
                    if end_el is not None and end_el.text:
                        try:
                            end_f = int(end_el.text)
                            if max_end_frame is None or end_f > max_end_frame:
                                max_end_frame = end_f
                        except ValueError:
                            pass

            if max_end_frame is not None:
                log_info(f"filter_xml_tracks: audio ends at frame {max_end_frame}. Trimming video and duration.")

                # ── Step 3: Trim video clips to max_end_frame ─────────────────
                # This is the real fix for timeline length - video clips set the TL length.
                for video_section in root.iter('video'):
                    for track in video_section.findall('track'):
                        clips_to_remove = []
                        for clipitem in track.findall('clipitem'):
                            start_el = clipitem.find('start')
                            end_el   = clipitem.find('end')
                            if start_el is None or end_el is None:
                                continue
                            try:
                                clip_start = int(start_el.text)
                                clip_end   = int(end_el.text)
                            except ValueError:
                                continue

                            if clip_start >= max_end_frame:
                                # Entirely after the audio - remove
                                clips_to_remove.append(clipitem)
                            elif clip_end > max_end_frame:
                                # Partially overlapping - trim to exact audio end
                                end_el.text = str(max_end_frame)
                                # Also adjust the source out-point to match the cut
                                source_out = clipitem.find('out')
                                if source_out is not None:
                                    try:
                                        source_in  = int(clipitem.find('in').text) if clipitem.find('in') is not None else 0
                                        new_dur    = max_end_frame - clip_start
                                        source_out.text = str(source_in + new_dur)
                                    except Exception:
                                        pass

                        for ci in clips_to_remove:
                            track.remove(ci)

                # ── Step 4: Patch sequence <duration> ────────────────────────
                for seq in root.iter('sequence'):
                    dur_el = seq.find('duration')
                    if dur_el is not None:
                        dur_el.text = str(max_end_frame)
                    out_el = seq.find('out')
                    if out_el is not None:
                        out_el.text = str(max_end_frame)
                    break

            # ── Step 5: Write output ──────────────────────────────────────────
            tree.write(output_path, encoding="unicode", xml_declaration=False)
            with open(output_path, 'r', encoding='utf-8') as f:
                content = f.read()
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\n' + content)

            log_info(f"Filtered XML written to: {output_path}")
            return True
        except Exception as e:
            log_error(f"filter_xml_tracks error: {e}")
            return False

    def apply_ops_cuts_to_timeline_xml(self, xml_path, ops, output_path, audio_only_mode=False, tl_start_frame=None, audio_track_filter=None, video_track_filter=None, preserve_track_order=False, link_av_clips=True, link_all_tracks=False, audio_track_subtypes=None, new_timeline_name=None):
        """
        Takes Resolve's NATIVE FCP7 XML export of a timeline and applies the
        BadWords op-cuts to it, producing a new XML ready for import.

        WHY THIS APPROACH:
        Building XML from scratch (build_edit_xml_from_ops) skips any clip that
        has no GetMediaPoolItem() - adjustment clips, generators, Fusion comps, etc.
        By modifying Resolve's OWN export, ALL clip types are preserved because
        Resolve already knows how to represent and re-import them.

        ALGORITHM:
        - ops is a sorted list of {'s': int, 'e': int, 'type': str} in 0-based frames.
        - In FCP7 XML, clipitem <start>/<end> are almost always 0-based relative to the sequence start.
        - We detect if clipitems are already 0-based (min_abs_start < tl_start_frame):
          If so, xml_base_offset = 0 (we do NOT subtract or add tl_start_frame, which would cause huge gaps).
          If min_abs_start >= tl_start_frame and tl_start_frame > 0, xml_base_offset = tl_start_frame.
        - For each clipitem that overlaps with kept ops: emit one clipitem per op-overlap,
          adjusting <in>/<out>/<start>/<end>/<duration> accordingly.
        - Returns (success: bool, color_schedule: dict)
          color_schedule maps dest_start_frame → color|None for reapply_clip_colors().
        """
        import xml.etree.ElementTree as ET
        import copy
        import re

        def _is_mono_channel_clip_name(clip_name: str) -> bool:
            raw_name = (clip_name or "").strip()
            if not raw_name:
                return False
            stem = os.path.splitext(raw_name)[0].strip()
            pat = r'(?i)(?:audio\s*\d+\s*[-_]\s*[lr]|[-_.\s]\s*ch(?:annel)?\s*\d+|[-_.]\s*[lr]|\(\s*[lr]\s*\))\s*$'
            return bool(re.search(pat, raw_name) or (stem and re.search(pat, stem)))

        def _is_mono_clipitem(ci_el, unlinked_elem_ids: set) -> bool:
            if id(ci_el) in unlinked_elem_ids:
                return True
            if (ci_el.get('premiereChannelType') or '').strip().lower() == 'mono':
                return True
            st_idx = (ci_el.findtext('sourcetrack/trackindex') or '').strip()
            if st_idx.isdigit() and int(st_idx) >= 2:
                return True
            if _is_mono_channel_clip_name(ci_el.findtext('name') or ''):
                return True
            return False

        _AUDIO_EXTS = {
            '.wav', '.mp3', '.aac', '.m4a', '.flac', '.ogg', '.wma', '.aiff', '.aif'
        }

        try:
            tree = ET.parse(xml_path)
            root = tree.getroot()

            # ── 1. Determine xml_base_offset ──────────────────────────────────────────────
            if tl_start_frame is None:
                try:
                    tl_start_frame = self.get_timeline_start_frame() or 0
                except Exception:
                    tl_start_frame = 0

            min_abs_start = None
            max_abs_end = None
            for ci in root.iter():
                if ci.tag not in ('clipitem', 'generatoritem', 'transitionitem'):
                    continue
                s_el = ci.find('start')
                if s_el is not None and s_el.text and s_el.text.strip() != '-1':
                    try:
                        v = int(s_el.text)
                        if v >= 0 and (min_abs_start is None or v < min_abs_start):
                            min_abs_start = v
                    except ValueError:
                        pass
                e_el = ci.find('end')
                if e_el is not None and e_el.text and e_el.text.strip() != '-1':
                    try:
                        v = int(e_el.text)
                        if v >= 0 and (max_abs_end is None or v > max_abs_end):
                            max_abs_end = v
                    except ValueError:
                        pass

            seq_duration = 0
            seq_dur_txt = root.findtext('.//sequence/duration')
            if seq_dur_txt:
                try:
                    seq_duration = int(seq_dur_txt.strip())
                except (ValueError, TypeError):
                    seq_duration = 0

            # INVARIANT (Point 17): Distinguish 0-based Resolve XML with a leading gap
            # past tl_start_frame from timecode-absolute XML by checking max_abs_end
            # against <sequence><duration>.
            if tl_start_frame > 0 and min_abs_start is not None and min_abs_start >= tl_start_frame:
                if seq_duration > 0 and max_abs_end is not None and max_abs_end <= seq_duration and min_abs_start != tl_start_frame:
                    xml_base_offset = 0
                else:
                    xml_base_offset = tl_start_frame
            else:
                xml_base_offset = 0

            log_info(f"apply_ops_cuts: tl_start_frame={tl_start_frame}, xml_base_offset={xml_base_offset}, "
                     f"min_abs_start={min_abs_start}, ops={len(ops)}, audio_only_mode={audio_only_mode}, "
                     f"preserve_order={preserve_track_order}")

            # ── 1.5. Build Master File Registry ───────────────────────────────────────────
            # In FCP7 XML, clipitems reference master <file id="..."> elements.
            # We index all file IDs so shallow or cross-track references preserve full media info and pathurl.
            file_registry = {}  # fid -> {'elem': copy.deepcopy(file_el), 'has_valid_file': bool, 'is_audio': bool, 'audio_channels': int}
            for file_el in root.iter('file'):
                fid = file_el.get('id')
                if not fid:
                    continue
                path_el = file_el.find('pathurl')
                has_file = bool(path_el is not None and path_el.text and path_el.text.strip())
                is_aud = False
                if has_file:
                    raw = path_el.text.strip()
                    ext = os.path.splitext(raw)[1].lower()
                    is_aud = (ext in _AUDIO_EXTS)
                ch_count = 0
                ch_txt = file_el.findtext('media/audio/channelcount')
                if ch_txt:
                    try:
                        ch_count = int(ch_txt.strip())
                    except (ValueError, TypeError):
                        ch_count = 0
                if fid not in file_registry or (has_file and not file_registry[fid]['has_valid_file']):
                    file_registry[fid] = {
                        'elem': copy.deepcopy(file_el),
                        'has_valid_file': has_file,
                        'is_audio': is_aud,
                        'audio_channels': ch_count or (file_registry.get(fid, {}).get('audio_channels', 0)),
                    }
                elif ch_count > 0 and file_registry[fid].get('audio_channels', 0) <= 0:
                    file_registry[fid]['audio_channels'] = ch_count

            # ── 1.55. Extract Original Audio Stereo/Multi-Channel Pair Groups ──────────────
            # In DaVinci Resolve FCP7 XML exports, a Stereo audio track (e.g. A1) is exported as
            # TWO <track> elements (Left Ch 1 + Right Ch 2) whose <clipitem>s share a <link>
            # <groupindex> (or totalExplodedTrackCount / matching file+range+sequential sourcetrack).
            # Preserving these stereo groups prevents stereo WAV/MOV tracks from collapsing into
            # left-channel-only mono on filter or re-import!
            orig_audio_pair_map = {}  # orig_ci_id -> (pair_group_id, groupindex_str)
            unlinked_mono_pair_elems = set()  # id(orig_ci_elem) for unlinked 1ch/2ch split mono clips across tracks
            _pair_counter = [0]
            _subtypes_map = {int(k): str(v).strip().lower() for k, v in (audio_track_subtypes or {}).items() if v}

            def _analyze_audio_section_groups(audio_sec):
                tracks = list(audio_sec.findall('track'))
                n_tracks = len(tracks)
                if n_tracks == 0:
                    return []

                # Map orig clipitem id -> (track_idx_0, ci_elem)
                ci_to_track = {}
                ci_links_to = {}
                for t0, tr in enumerate(tracks):
                    for ci in tr:
                        if ci.tag == 'clipitem':
                            cid = ci.get('id')
                            if cid:
                                ci_to_track[cid] = (t0, ci)
                                refs_set = set()
                                for lnk in ci.findall('link'):
                                    if (lnk.findtext('mediatype') or '').strip().lower() == 'audio':
                                        ref = (lnk.findtext('linkclipref') or '').strip()
                                        if ref:
                                            refs_set.add(ref)
                                ci_links_to[cid] = refs_set

                # Union-find over track indices that belong to the same logical audio track
                parent = list(range(n_tracks))
                def _find(x):
                    while parent[x] != x:
                        parent[x] = parent[parent[x]]
                        x = parent[x]
                    return x
                def _union(a, b):
                    ra, rb = _find(a), _find(b)
                    if ra != rb:
                        if ra < rb:
                            parent[rb] = ra
                        else:
                            parent[ra] = rb

                # 1. Inspect original <link> tags with <groupindex> between audio clipitems
                seen_pair_sets = {}
                for t0, tr in enumerate(tracks):
                    for ci in tr:
                        if ci.tag != 'clipitem':
                            continue
                        cid = ci.get('id')
                        if not cid:
                            continue
                        grouped_refs = {}
                        for lnk in ci.findall('link'):
                            if (lnk.findtext('mediatype') or '').strip().lower() != 'audio':
                                continue
                            gidx = (lnk.findtext('groupindex') or '').strip()
                            ref = (lnk.findtext('linkclipref') or '').strip()
                            if gidx and ref and ref in ci_to_track:
                                grouped_refs.setdefault(gidx, set()).add(ref)
                        for gidx, refs in grouped_refs.items():
                            if len(refs) >= 2:
                                ref_tracks = sorted({ci_to_track[r][0] for r in refs})
                                for rt in ref_tracks[1:]:
                                    _union(ref_tracks[0], rt)
                                key = (gidx, tuple(sorted(refs)))
                                if key not in seen_pair_sets:
                                    _pair_counter[0] += 1
                                    seen_pair_sets[key] = (_pair_counter[0], gidx)
                                pid, gstr = seen_pair_sets[key]
                                for r in refs:
                                    orig_audio_pair_map[r] = (pid, gstr)

                # 2. Fallback: exploded track attributes (currentExplodedTrackIndex / totalExplodedTrackCount)
                idx = 0
                while idx < n_tracks:
                    tr = tracks[idx]
                    try:
                        tot = int(tr.get('totalExplodedTrackCount') or 0)
                        cur = int(tr.get('currentExplodedTrackIndex') or -1)
                    except (ValueError, TypeError):
                        tot, cur = 0, -1
                    if tot >= 2 and cur == 0 and idx + tot <= n_tracks:
                        ok_run = True
                        for off in range(1, tot):
                            try:
                                if int(tracks[idx + off].get('totalExplodedTrackCount') or 0) != tot or int(tracks[idx + off].get('currentExplodedTrackIndex') or -1) != off:
                                    ok_run = False
                                    break
                            except (ValueError, TypeError):
                                ok_run = False
                                break
                        if ok_run:
                            for off in range(1, tot):
                                _union(idx, idx + off)
                            idx += tot
                            continue
                    idx += 1

                # 3. Fallback: pair adjacent track clipitems ONLY when they are genuinely linked
                # exploded stereo pairs (mutual audio <link>, identical non-mono-split names, same file+range,
                # and not two independent Resolve tracks). Unlinked A1(ch1)+A2(ch2) clips stay separate Mono!
                subtypes_match_xml_tracks = bool(_subtypes_map) and (len(_subtypes_map) == n_tracks)
                for t0 in range(n_tracks - 1):
                    sub_a = _subtypes_map.get(t0 + 1, "") if subtypes_match_xml_tracks else ""
                    sub_b = _subtypes_map.get(t0 + 2, "") if subtypes_match_xml_tracks else ""
                    separate_resolve_tracks = (sub_a == "mono" or sub_b == "mono" or (bool(sub_a) and bool(sub_b)))
                    cis_a = [c for c in tracks[t0] if c.tag == 'clipitem']
                    cis_b = [c for c in tracks[t0 + 1] if c.tag == 'clipitem']
                    if not cis_a or not cis_b:
                        continue
                    b_by_sig = {}
                    for cb in cis_b:
                        cid_b = cb.get('id')
                        if cid_b and cid_b in orig_audio_pair_map:
                            continue
                        fb = cb.find('file')
                        fid_b = fb.get('id') if fb is not None else None
                        if fid_b and cb.findtext('sourcetrack/trackindex') == '2':
                            sig = (fid_b, cb.findtext('start'), cb.findtext('end'))
                            b_by_sig.setdefault(sig, []).append(cb)
                    pair_list = []
                    for ca in cis_a:
                        cid_a = ca.get('id')
                        if cid_a and cid_a in orig_audio_pair_map:
                            continue
                        fa = ca.find('file')
                        fid_a = fa.get('id') if fa is not None else None
                        if fid_a and ca.findtext('sourcetrack/trackindex') == '1':
                            sig = (fid_a, ca.findtext('start'), ca.findtext('end'))
                            matches = b_by_sig.get(sig)
                            if matches:
                                cb = matches.pop(0)
                                cid_b = cb.get('id')
                                name_a = (ca.findtext('name') or '').strip()
                                name_b = (cb.findtext('name') or '').strip()
                                is_linked_pair = bool(
                                    cid_a and cid_b
                                    and cid_b in ci_links_to.get(cid_a, ())
                                    and cid_a in ci_links_to.get(cid_b, ())
                                )
                                is_split_mono_names = (
                                    _is_mono_channel_clip_name(name_a)
                                    or _is_mono_channel_clip_name(name_b)
                                    or (name_a != name_b)
                                )
                                if (not separate_resolve_tracks) and is_linked_pair and (not is_split_mono_names):
                                    pair_list.append((cid_a, cid_b))
                                else:
                                    unlinked_mono_pair_elems.add(id(ca))
                                    unlinked_mono_pair_elems.add(id(cb))
                    if pair_list:
                        _union(t0, t0 + 1)
                        for id_a, id_b in pair_list:
                            _pair_counter[0] += 1
                            orig_audio_pair_map[id_a] = (_pair_counter[0], "1")
                            orig_audio_pair_map[id_b] = (_pair_counter[0], "1")

                # Also detect unlinked split-mono pairs (trackindex=1 vs trackindex=2) across non-adjacent tracks
                for ta in range(n_tracks):
                    for ca in tracks[ta]:
                        if ca.tag != 'clipitem':
                            continue
                        cid_a = ca.get('id')
                        if cid_a and cid_a in orig_audio_pair_map:
                            continue
                        fa = ca.find('file')
                        fid_a = fa.get('id') if fa is not None else None
                        if not fid_a or ca.findtext('sourcetrack/trackindex') != '1':
                            continue
                        sig_a = (fid_a, ca.findtext('start'), ca.findtext('end'))
                        for tb in range(n_tracks):
                            if tb == ta:
                                continue
                            for cb in tracks[tb]:
                                if cb.tag != 'clipitem':
                                    continue
                                cid_b = cb.get('id')
                                if cid_b and cid_b in orig_audio_pair_map:
                                    continue
                                fb = cb.find('file')
                                fid_b = fb.get('id') if fb is not None else None
                                if fid_b == fid_a and cb.findtext('sourcetrack/trackindex') == '2':
                                    if (fid_b, cb.findtext('start'), cb.findtext('end')) == sig_a:
                                        unlinked_mono_pair_elems.add(id(ca))
                                        unlinked_mono_pair_elems.add(id(cb))

                # Build ordered logical groups (1-based logical track index -> list of XML track indices)
                groups_by_root = {}
                ordered_roots = []
                for t0 in range(n_tracks):
                    r = _find(t0)
                    if r not in groups_by_root:
                        groups_by_root[r] = []
                        ordered_roots.append(r)
                    groups_by_root[r].append(t0)
                return [groups_by_root[r] for r in ordered_roots]

            # ── 1.6. Track Filtering ──────────────────────────────────────────────────────
            def _filter_section_tracks(section_el, keep_indices, preserve_order, logical_groups=None):
                if keep_indices is None or section_el is None:
                    return
                tracks = list(section_el.findall('track'))
                if logical_groups is None:
                    logical_groups = [[i] for i in range(len(tracks))]
                keep_xml_indices = set()
                for logical_idx_0, xml_indices in enumerate(logical_groups):
                    if (logical_idx_0 + 1) in keep_indices:
                        keep_xml_indices.update(xml_indices)
                for i, tr in enumerate(tracks):
                    if i not in keep_xml_indices:
                        if preserve_order or (i == 0 and not keep_indices):
                            for ci in list(tr):
                                if ci.tag in ('clipitem', 'generatoritem'):
                                    tr.remove(ci)
                        else:
                            section_el.remove(tr)

            for video_sec in root.iter('video'):
                if audio_only_mode:
                    for tr in video_sec.findall('track'):
                        for ci in list(tr):
                            if ci.tag in ('clipitem', 'generatoritem'):
                                tr.remove(ci)
                elif video_track_filter is not None:
                    _filter_section_tracks(video_sec, video_track_filter, preserve_track_order)

            single_track_multich_tracks = {}  # id(track_el) -> subtype_str or "stereo"
            for audio_sec in root.iter('audio'):
                logical_audio_groups = _analyze_audio_section_groups(audio_sec)
                all_a_tracks = list(audio_sec.findall('track'))
                is_explicit_mono_outputs = (audio_sec.findtext('outputs/group/numchannels') == '1')
                for l_idx_0, xml_indices in enumerate(logical_audio_groups):
                    if len(xml_indices) != 1:
                        continue
                    tr_el = all_a_tracks[xml_indices[0]]
                    l_sub = _subtypes_map.get(l_idx_0 + 1, "")
                    if l_sub == "mono" or is_explicit_mono_outputs or tr_el.get('premiereTrackType') == 'Mono':
                        continue
                    if l_sub in ("stereo", "5.1", "5.1film", "7.1", "7.1film", "quad", "adaptive") or any(
                        tok in l_sub for tok in ("stereo", "5.1", "7.1")
                    ):
                        single_track_multich_tracks[id(tr_el)] = l_sub
                    elif not l_sub:
                        # Heuristic for Resolve FCP7 XML exports (1 <track> per Resolve track, no <outputs>):
                        # if clips reference multi-channel media (>=2ch) with sourcetrack=1 and are NOT
                        # 1ch mono split clips, mark track as multi-channel candidate (checked per-clip below).
                        has_multich_clip = any(
                            file_registry.get(
                                (ci.find('file').get('id') if ci.find('file') is not None else None), {}
                            ).get('audio_channels', 0) >= 2
                            and ci.findtext('sourcetrack/trackindex') == '1'
                            and not _is_mono_clipitem(ci, unlinked_mono_pair_elems)
                            for ci in tr_el.findall('clipitem')
                        )
                        if has_multich_clip:
                            single_track_multich_tracks[id(tr_el)] = "stereo"
                if audio_track_filter is not None:
                    _filter_section_tracks(audio_sec, audio_track_filter, preserve_track_order, logical_groups=logical_audio_groups)

            # -- 2. Build dest_offset lookup: for a 0-based src frame, return dest frame --
            sorted_ops = sorted(
                [op for op in (ops or []) if op.get('type') != 'silence_cut' and int(op['e']) > int(op['s'])],
                key=lambda x: x['s'],
            )
            dest_offsets = []
            acc = 0
            for op in sorted_ops:
                dest_offsets.append(acc)
                acc += (op['e'] - op['s'])
            total_dest_frames = acc

            def _transition_cut_point(tr_el):
                try:
                    ts = int(tr_el.findtext('start'))
                    te = int(tr_el.findtext('end'))
                except (TypeError, ValueError):
                    return None
                align = (tr_el.findtext('alignment') or 'center').strip().lower()
                if align == 'start':
                    cp = ts
                elif align == 'end':
                    cp = te
                else:
                    cp = (ts + te) // 2
                return cp, ts, te

            # -- 3. Process all tracks -----------------------------------------------------
            color_schedule = {}  # dest_start -> color|None
            ci_id_counter = [0]
            emitted_fids = set()
            from collections import defaultdict
            links_map = defaultdict(list)
            stereo_pair_links = defaultdict(list)  # (op_idx, orig_pair_id) -> list of emitted item dicts

            for sec_name in ('video', 'audio'):
                is_vid_sec = (sec_name == 'video')
                for sec_el in root.iter(sec_name):
                    tracks = list(sec_el.findall('track'))
                    for track_idx_0, track in enumerate(tracks):
                        track_idx = track_idx_0 + 1
                        track_ci_counter = 0
                        track_children = list(track)
                        original_items = [ci for ci in track_children if ci.tag in ('clipitem', 'generatoritem')]
                        transition_items = [tr_el for tr_el in track_children if tr_el.tag == 'transitionitem']
                        for ci in original_items:
                            track.remove(ci)
                        # INVARIANT (Point 17): Remove stale <transitionitem> elements so Resolve
                        # never rejects stale pre-cut transition bounds on re-import.
                        for tr_el in transition_items:
                            track.remove(tr_el)

                        # Map immediately adjacent transitions in document order for -1 boundary resolution
                        prev_tr_by_id = {}
                        next_tr_by_id = {}
                        last_tr = None
                        for el in track_children:
                            if el.tag == 'transitionitem':
                                last_tr = _transition_cut_point(el)
                            elif el.tag in ('clipitem', 'generatoritem'):
                                prev_tr_by_id[id(el)] = last_tr
                                last_tr = None
                        next_tr = None
                        for el in reversed(track_children):
                            if el.tag == 'transitionitem':
                                next_tr = _transition_cut_point(el)
                            elif el.tag in ('clipitem', 'generatoritem'):
                                next_tr_by_id[id(el)] = next_tr
                                next_tr = None

                        has_normal_clips = any(item.find('file') is not None for item in original_items)

                        for ci in original_items:
                            if has_normal_clips and ci.find('sequence') is not None:
                                continue
                            orig_ci_id = ci.get('id')
                            orig_pair_info = orig_audio_pair_map.get(orig_ci_id) if (not is_vid_sec and orig_ci_id) else None
                            is_orig_mono_clip = (not is_vid_sec) and _is_mono_clipitem(ci, unlinked_mono_pair_elems)

                            s_el  = ci.find('start')
                            e_el  = ci.find('end')
                            in_el = ci.find('in')
                            out_el = ci.find('out')

                            if s_el is None or e_el is None:
                                continue
                            try:
                                abs_s = int(s_el.text)
                                abs_e = int(e_el.text)
                            except (ValueError, TypeError):
                                continue

                            # Source in/out (media head offsets) parsed before -1 boundary resolution
                            try:
                                src_in = int(in_el.text) if in_el is not None and in_el.text else 0
                            except (ValueError, AttributeError) as e:
                                log_error(f"apply_ops_cuts: failed to parse src_in '{in_el.text if in_el is not None else None}': {e}")
                                src_in = 0
                            raw_src_out = None
                            if out_el is not None and out_el.text:
                                try:
                                    raw_src_out = int(out_el.text)
                                except (ValueError, AttributeError) as e:
                                    log_error(f"apply_ops_cuts: failed to parse src_out '{out_el.text}': {e}")
                                    raw_src_out = None

                            # INVARIANT (Point 17): Resolve -1 clip boundaries caused by FCP7 XML
                            # <transitionitem> handles so clips adjacent to transitions are preserved
                            # without negative <in> or losing retimed/different-rate ratios.
                            raw_src_dur = (raw_src_out - src_in) if raw_src_out is not None else 0
                            if abs_s == -1 or abs_e == -1:
                                prev_tr = prev_tr_by_id.get(id(ci))
                                next_tr = next_tr_by_id.get(id(ci))
                                if abs_s == -1 and abs_e == -1:
                                    if prev_tr is not None and next_tr is not None:
                                        p_cp, p_ts, p_te = prev_tr
                                        n_cp, n_ts, n_te = next_tr
                                        abs_s = p_cp
                                        abs_e = n_cp
                                        if abs_e > abs_s and raw_src_dur > 0:
                                            if raw_src_dur == (abs_e - abs_s):
                                                pass
                                            elif n_te > p_ts and (p_cp > p_ts or n_te > n_cp):
                                                scale_h = raw_src_dur / float(n_te - p_ts)
                                                src_in = max(0, src_in + int(round((p_cp - p_ts) * scale_h)))
                                                raw_src_out = max(src_in + 1, src_in + max(1, int(round((abs_e - abs_s) * scale_h))))
                                    else:
                                        continue
                                elif abs_e == -1:
                                    if next_tr is not None:
                                        n_cp, n_ts, n_te = next_tr
                                        abs_e = n_cp
                                        if abs_e > abs_s and raw_src_dur > 0:
                                            if raw_src_dur == (abs_e - abs_s):
                                                pass
                                            elif raw_src_dur == (n_te - abs_s):
                                                raw_src_out = src_in + (abs_e - abs_s)
                                            elif n_te > abs_s and n_te > abs_e:
                                                trimmed_dur = max(1, int(round(raw_src_dur * (abs_e - abs_s) / float(n_te - abs_s))))
                                                raw_src_out = src_in + trimmed_dur
                                    else:
                                        abs_e = abs_s + max(1, raw_src_dur) if raw_src_dur > 0 else abs_s
                                elif abs_s == -1:
                                    if prev_tr is not None:
                                        p_cp, p_ts, p_te = prev_tr
                                        abs_s = p_cp
                                        if abs_e > abs_s and raw_src_dur > 0:
                                            if raw_src_dur == (abs_e - abs_s):
                                                pass
                                            elif raw_src_dur == (abs_e - p_ts):
                                                src_in = max(0, raw_src_out - (abs_e - abs_s))
                                            elif abs_e > p_ts and p_cp > p_ts:
                                                trimmed_dur = max(1, int(round(raw_src_dur * (abs_e - abs_s) / float(abs_e - p_ts))))
                                                src_in = max(0, raw_src_out - trimmed_dur)
                                    else:
                                        abs_s = max(0, abs_e - max(1, raw_src_dur)) if raw_src_dur > 0 else abs_e

                            if abs_s < 0 or abs_e <= abs_s:
                                continue
                            src_in = max(0, src_in)
                            if raw_src_out is None or raw_src_out <= src_in:
                                raw_src_out = src_in + (abs_e - abs_s)

                            # Convert to 0-based
                            src_s = abs_s - xml_base_offset
                            src_e = abs_e - xml_base_offset
                            orig_dur = src_e - src_s
                            src_out = raw_src_out if raw_src_out is not None else (src_in + orig_dur)
                            src_dur = src_out - src_in

                            # Find all op-overlaps for this clipitem
                            for i, op in enumerate(sorted_ops):
                                overlap_s = max(src_s, op['s'])
                                overlap_e = min(src_e, op['e'])
                                if overlap_e <= overlap_s:
                                    continue

                                clip_offset = overlap_s - src_s
                                seg_dur     = overlap_e - overlap_s

                                new_dest_rel = dest_offsets[i] + (overlap_s - op['s'])
                                new_dest_s = new_dest_rel + xml_base_offset
                                new_dest_e = new_dest_s + seg_dur
                                # INVARIANT (Point 17): Scale <in>/<out> proportionally for retimed
                                # or different-rate clips (src_dur != orig_dur) while preserving
                                # exact integer arithmetic for normal 1:1 clips.
                                if orig_dur > 0 and src_dur > 0 and src_dur != orig_dur:
                                    scale = src_dur / float(orig_dur)
                                    new_src_in = src_in + int(round(clip_offset * scale))
                                    new_src_out = max(new_src_in + 1, src_in + int(round((clip_offset + seg_dur) * scale)))
                                else:
                                    new_src_in  = src_in  + clip_offset
                                    new_src_out = new_src_in + seg_dur

                                new_ci = copy.deepcopy(ci)
                                ci_id_counter[0] += 1
                                track_ci_counter += 1
                                new_ci_id = f"bw-ci-{ci_id_counter[0]}"
                                new_ci.set('id', new_ci_id)

                                # Remove stale links referencing original uncut IDs
                                for l in list(new_ci.findall('link')):
                                    new_ci.remove(l)

                                orig_ci_dur = ci.findtext('duration')
                                def _set(el_name, val):
                                    el = new_ci.find(el_name)
                                    if el is None:
                                        el = ET.SubElement(new_ci, el_name)
                                    el.text = str(val)

                                _set('start',    new_dest_s)
                                _set('end',      new_dest_e)
                                if orig_ci_dur:
                                    _set('duration', orig_ci_dur)
                                else:
                                    _set('duration', seg_dur)
                                _set('in',       new_src_in)
                                _set('out',      new_src_out)

                                fid = None
                                file_el = new_ci.find('file')
                                if file_el is not None:
                                    fid = file_el.get('id')
                                    reg = file_registry.get(fid)
                                    if reg and reg['has_valid_file']:
                                        # REAL PHYSICAL MEDIA FILE on disk:
                                        # FCP7 XML spec requires master definition on FIRST occurrence,
                                        # and shallow reference <file id="..." /> on all subsequent occurrences.
                                        new_ci.tag = 'clipitem'
                                        file_idx = list(new_ci).index(file_el)
                                        new_ci.remove(file_el)
                                        if fid not in emitted_fids:
                                            emitted_fids.add(fid)
                                            new_ci.insert(file_idx, copy.deepcopy(reg['elem']))
                                        else:
                                            shallow_el = ET.Element('file', {'id': fid})
                                            new_ci.insert(file_idx, shallow_el)
                                        # INVARIANT (DaVinci Resolve FCP7 XML Stereo vs Mono Preservation):
                                        # Resolve exports a 2.0 Stereo clip on a 2.0 track with
                                        # <sourcetrack><trackindex>1</trackindex></sourcetrack>; on re-import that
                                        # forces 1.0 Left-only Mono. However, 1-channel Mono clips on a 2.0 track
                                        # (e.g. trackindex>=2, '-L'/'-R' split clips, or unlinked A1/A2 mono pairs)
                                        # MUST keep their <sourcetrack> so they stay 1ch Mono!
                                        if not is_vid_sec and id(track) in single_track_multich_tracks:
                                            f_ch = int(reg.get('audio_channels', 0) or 0)
                                            if f_ch != 1 and not is_orig_mono_clip:
                                                for st in list(new_ci.findall('sourcetrack')):
                                                    new_ci.remove(st)
                                    else:
                                        # Non-physical file (compound clip, generator, title, solid, adjustment clip)
                                        new_ci.tag = 'generatoritem'
                                        new_ci.remove(file_el)
                                        for st in list(new_ci.findall('sourcetrack')):
                                            new_ci.remove(st)

                                track.append(new_ci)
                                color_schedule[new_dest_rel] = op_resolve_color(op)

                                item_meta = {
                                    'elem': new_ci,
                                    'track_elem': track,
                                    'id': new_ci_id,
                                    'mediatype': 'video' if is_vid_sec else 'audio',
                                    'trackindex': track_idx,
                                    'clipindex': track_ci_counter,
                                    'file_id': fid,
                                    'groupindex': orig_pair_info[1] if orig_pair_info else None,
                                }
                                l_key = i if link_all_tracks else (i, fid if fid else f"nonfile_{new_ci_id}")
                                links_map[l_key].append(item_meta)
                                if orig_pair_info is not None:
                                    stereo_pair_links[(i, orig_pair_info[0])].append(item_meta)

            # ── 3.1. Track Packing (when preserve_track_order is False) ───────────
            # Run BEFORE rebuilding <link> tags so every <trackindex> reflects the final track layout.
            if not preserve_track_order:
                for section_tag in ('video', 'audio'):
                    for sec in root.iter(section_tag):
                        tracks = list(sec.findall('track'))
                        if audio_only_mode and section_tag == 'video':
                            for tr in tracks[1:]:
                                sec.remove(tr)
                            continue
                        # A track is non-empty if it contains ANY clipitem or generatoritem
                        non_empty = [tr for tr in tracks if any(ci.tag in ('clipitem', 'generatoritem') for ci in tr)]
                        if non_empty:
                            for tr in tracks:
                                if tr not in non_empty:
                                    sec.remove(tr)
                        elif len(tracks) > 1:
                            for tr in tracks[1:]:
                                sec.remove(tr)

            # Recompute authoritative 1-based trackindex for every surviving track
            final_track_index = {}
            for section_tag in ('video', 'audio'):
                for sec in root.iter(section_tag):
                    for idx_0, tr in enumerate(sec.findall('track')):
                        final_track_index[id(tr)] = idx_0 + 1

            # ── 3.2. Rebuild XML Links (ALWAYS preserve stereo pairs + optional A/V linking) ──
            # Collect final link targets per clipitem id to avoid duplicate <link> elements
            ci_link_targets = defaultdict(list)  # item_id -> list of (target_item, groupindex_or_None)
            ci_link_seen = defaultdict(set)      # item_id -> set of target_ids
            ci_by_id = {}

            # 1. Mandatory stereo / multi-channel audio pair links (with <groupindex>)
            for _sp_key, sp_items in stereo_pair_links.items():
                if len(sp_items) > 1:
                    for item in sp_items:
                        ci_by_id[item['id']] = item
                        for target in sp_items:
                            if target['id'] not in ci_link_seen[item['id']]:
                                ci_link_seen[item['id']].add(target['id'])
                                ci_link_targets[item['id']].append((target, target.get('groupindex') or "1"))

            # 2. Optional A/V or cross-track links
            if link_av_clips or link_all_tracks:
                for _group_key, items in links_map.items():
                    if len(items) > 1:
                        # When link_all_tracks is False, link_av_clips only links Video <-> Audio
                        # from the same file; never cross-link independent audio-only tracks!
                        if not link_all_tracks and not any(it['mediatype'] == 'video' for it in items):
                            continue
                        for item in items:
                            ci_by_id[item['id']] = item
                            for target in items:
                                if target['id'] not in ci_link_seen[item['id']]:
                                    ci_link_seen[item['id']].add(target['id'])
                                    gidx = target.get('groupindex') if target['mediatype'] == 'audio' else None
                                    ci_link_targets[item['id']].append((target, gidx))

            for item_id, targets in ci_link_targets.items():
                if len(targets) <= 1:
                    continue
                src_elem = ci_by_id[item_id]['elem']
                for target, gidx in targets:
                    t_idx = final_track_index.get(id(target['track_elem']), target['trackindex'])
                    link_el = ET.SubElement(src_elem, 'link')
                    ET.SubElement(link_el, 'linkclipref').text = target['id']
                    ET.SubElement(link_el, 'mediatype').text = target['mediatype']
                    ET.SubElement(link_el, 'trackindex').text = str(t_idx)
                    ET.SubElement(link_el, 'clipindex').text = str(target['clipindex'])
                    if gidx:
                        ET.SubElement(link_el, 'groupindex').text = str(gidx)

            # ── 4. Patch sequence <name>, <duration>, <in> and <out> ──────────────────────
            for seq in root.findall('.//sequence'):
                def _patch(tag, val):
                    el = seq.find(tag)
                    if el is None:
                        el = ET.SubElement(seq, tag)
                    el.text = str(val)
                if new_timeline_name:
                    _patch('name', new_timeline_name)
                _patch('duration', total_dest_frames)
                if xml_base_offset > 0:
                    _patch('in',  xml_base_offset)
                    _patch('out', xml_base_offset + total_dest_frames)
                else:
                    _patch('in',  -1)
                    _patch('out', -1)
                break

            # ── 5. Inject dummy video block for pure audio sequences only ────────────
            # Scope strictly to sequence/media so we never inject <video> into a .wav <file><media>.
            if audio_only_mode:
                for media_el in root.findall('.//sequence/media'):
                    if media_el.find('video') is None:
                        video_el = ET.Element('video')
                        format_el = ET.SubElement(video_el, 'format')
                        sc_el = ET.SubElement(format_el, 'samplecharacteristics')
                        ET.SubElement(sc_el, 'width').text = '1920'
                        ET.SubElement(sc_el, 'height').text = '1080'
                        media_el.insert(0, video_el)

            # ── 6. Write output XML ────────────────────────────────────────────────────────
            raw = ET.tostring(root, encoding='unicode', xml_declaration=False)
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
                f.write(raw)

            log_info(f"apply_ops_cuts: wrote {output_path} "
                     f"(tl_start={tl_start_frame}, xml_base={xml_base_offset}, total_dest={total_dest_frames}f, "
                     f"color_entries={len(color_schedule)})")
            return True, color_schedule

        except Exception as e:
            import traceback
            log_error(f"apply_ops_cuts_to_timeline_xml error: {e}\n{traceback.format_exc()}")
            return False, {}

    def import_xml_as_timeline(self, xml_path, source_tl_name, audio_only_mode: bool = False, *args, **kwargs):
        """
        Imports a filtered FCP7 XML into Resolve as a new named timeline.
        """
        base_name, xml_idx = self.get_next_xml_index(source_tl_name)
        xml_tl_name = f"{base_name} BadWords Filtered {xml_idx}"

        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("ImportTimelineXml", {
                    "xml_path": xml_path,
                    "timeline_name": xml_tl_name
                }, timeout_secs=30.0)
                if res and res.get("ok"):
                    return res.get("timeline_name") or xml_tl_name
            except Exception as e:
                log_error(f"import_xml_as_timeline (bridge) error: {e}")
            return None

        try:
            if not self.media_pool:
                log_error("import_xml_as_timeline: media_pool not available.")
                return None

            base_name, xml_idx = self.get_next_xml_index(source_tl_name)
            xml_tl_name = f"{base_name} BadWords Filtered {xml_idx}"

            # Source clips are already in the user's media pool (they came from
            # the original timeline). We do NOT change the current folder - clips
            # that Resolve touches will stay in their original location.
            import_options = {
                "timelineName":      xml_tl_name,
                "importSourceClips": True,
            }
            log_info(f"import_xml_as_timeline: importing as '{xml_tl_name}' from '{xml_path}'")
            new_tl = self.media_pool.ImportTimelineFromFile(xml_path, import_options)

            if not new_tl:
                log_error(f"import_xml_as_timeline: ImportTimelineFromFile returned None for '{xml_path}'.")
                log_error("  Possible causes: XML malformed, media paths wrong, or Resolve API version mismatch.")
                return None

            name = new_tl.GetName()
            log_info(f"import_xml_as_timeline: Imported timeline '{name}' successfully.")

            # Diagnostic
            try:
                a_cnt = new_tl.GetTrackCount("audio")
                v_cnt = new_tl.GetTrackCount("video")
                log_info(f"import_xml_as_timeline: result has {v_cnt} video track(s), {a_cnt} audio track(s).")
            except Exception:
                pass

            # NOTE: Filtered timeline intentionally left in its landing folder.
            # No Resources bin is created - source clips stay where they are.

            return name

        except Exception as e:
            log_error(f"import_xml_as_timeline error: {e}")
            return None

    def get_optimal_source_item(self, original_timeline_name):
        """
        AUTO-SOURCING LOGIC:
        Condition A: Exactly 1 uncut clip on the timeline -> returns the MediaPoolItem of that clip.
        Condition B: Timeline is cut or multi-clip -> returns the entire Timeline from Media Pool as a clip.
        """
        if not self.project or not self.media_pool: 
            return None, None

        # 1. Find the timeline object to count its contents
        target_tl = None
        count = self.project.GetTimelineCount()
        for i in range(1, count + 1):
            tl = self.project.GetTimelineByIndex(i)
            if tl.GetName() == original_timeline_name:
                target_tl = tl
                break
                
        if not target_tl:
            log_error(f"Could not find timeline '{original_timeline_name}'.")
            return None, None

        # 2. Count clips on all tracks
        total_v_items = 0
        v_track_count = target_tl.GetTrackCount("video")
        v_clips_all = []
        for i in range(1, v_track_count + 1):
            items = target_tl.GetItemListInTrack("video", i)
            if items: 
                total_v_items += len(items)
                v_clips_all.extend(items)

        total_a_items = 0
        a_track_count = target_tl.GetTrackCount("audio")
        a_clips_all = []
        for i in range(1, a_track_count + 1):
            items = target_tl.GetItemListInTrack("audio", i)
            if items: 
                total_a_items += len(items)
                a_clips_all.extend(items)

        # 3. Logika A/B
        is_single_uncut = False
        source_media_item = None
        context_type = 'video'

        if total_v_items == 1 and total_a_items <= 1:
            v_pool_item = v_clips_all[0].GetMediaPoolItem()
            # Adjustment clips, generators, etc. have no MediaPoolItem → fall to Condition B.
            if v_pool_item is None:
                log_info("Auto-Sourcing: V1 clip has no MediaPoolItem (adjustment/generator). "
                         "Falling to Condition B.")
            elif total_a_items == 1:
                a_pool_item = a_clips_all[0].GetMediaPoolItem()
                if a_pool_item is None:
                    log_info("Auto-Sourcing: A1 clip has no MediaPoolItem. Falling to Condition B.")
                else:
                    v_path = v_pool_item.GetClipProperty("File Path")
                    a_path = a_pool_item.GetClipProperty("File Path")

                    # Critical condition: Ensure video and audio originate from the same physical file
                    # Guards against errors when the user manually replaced the audio track
                    if v_path and a_path and v_path == a_path:
                        source_media_item = v_pool_item
                        is_single_uncut = True
                        context_type = 'video'
            else:
                source_media_item = v_pool_item
                is_single_uncut = True
                context_type = 'video'

        elif total_v_items == 0 and total_a_items == 1:
            source_media_item = a_clips_all[0].GetMediaPoolItem()
            is_single_uncut = True
            context_type = 'audio'


        # RETURN RESULT BASED ON CONDITIONS
        if is_single_uncut and source_media_item:
            log_info("Auto-Sourcing: Condition A (Single clip). Using base file.")
            return source_media_item, context_type

        # CONDITION B (Entire Timeline as a clip)
        log_info("Auto-Sourcing: Condition B (Complex assembly). Using timeline from Media Pool.")
        root_folder = self.media_pool.GetRootFolder()
        timeline_media_item = self.find_timeline_item_recursive(root_folder, original_timeline_name)
        
        context_type = 'audio' if total_v_items == 0 else 'video'
        
        return timeline_media_item, context_type

    def _path_to_fileurl(self, path):
        """
        Converts a filesystem path to a valid file:// URL for FCP7 XML.
        Handles Windows drive letters and Linux/macOS absolute paths.
        Spaces and special chars are percent-encoded (RFC 3986).
        """
        import urllib.parse
        # Normalise separators
        path = path.replace('\\', '/')
        # Windows: "C:/..." → "/C:/..."
        if len(path) >= 2 and path[1] == ':':
            path = '/' + path
        # Quote everything except safe URL characters (slashes, colon for drive)
        encoded = urllib.parse.quote(path, safe='/:@')
        return 'file://' + encoded

    def _get_fps_params(self, fps):
        """
        Returns (timebase_int, is_ntsc) for FCP7 XML <rate> elements.
        Delegates to engine.frame_math.get_fcp7_rate_params.
        """
        return get_fcp7_rate_params(fps)

    def _build_source_clip_map(self, timeline, track_type, track_idx, tl_start_frame=0):
        """
        Returns an ordered list of clip dicts for one track on the given timeline.
        Each dict:
          abs_start  - raw frame from item.GetStart() (may be timecode-absolute or 0-based)
          abs_end    - abs_start + duration
          rel_start  - 0-based position from TL start  = abs_start - tl_start_frame
          rel_end    - rel_start + duration
          src_in     - source media in-point (frames from media file beginning)
          src_out    - source media out-point (exclusive)
          file_path  - absolute filesystem path to the media file
        Clips are sorted by rel_start ascending.
        Using rel_start/rel_end in op_to_clipitems guarantees correct mapping
        regardless of whether GetStart() uses timecode-absolute or 0-based space.
        """
        clips = []
        try:
            items = timeline.GetItemListInTrack(track_type, track_idx)
            if not items:
                return clips
            for item in items:
                try:
                    pool_item = item.GetMediaPoolItem()
                    if not pool_item:
                        continue
                    fp          = pool_item.GetClipProperty("File Path") or ""
                    abs_start   = int(item.GetStart())
                    duration    = int(item.GetDuration())
                    src_in      = int(item.GetLeftOffset())  # frames from media head to in-point
                    rel_start   = abs_start - tl_start_frame
                    # CRITICAL: total source file duration prevents Freeze Time in FCP7 XML.
                    # When src_in > 0 and <file><duration> < src_out, Resolve freezes the clip.
                    try:
                        total_frames = int(pool_item.GetClipProperty("Frames") or 0)
                    except Exception:
                        total_frames = 0
                    if total_frames <= 0:
                        # Fallback: at minimum must be >= src_in + duration
                        total_frames = src_in + duration
                    clips.append({
                        "abs_start":    abs_start,
                        "abs_end":      abs_start + duration,
                        "rel_start":    rel_start,              # KEY: 0-based from TL start
                        "rel_end":      rel_start + duration,   # KEY: 0-based from TL start
                        "src_in":       src_in,
                        "src_out":      src_in + duration,
                        "file_path":    fp,
                        "total_frames": total_frames,           # KEY: full source file length
                    })
                except Exception as ci_err:
                    log_error(f"_build_source_clip_map: skipping clip: {ci_err}")
            clips.sort(key=lambda c: c["rel_start"])
        except Exception as e:
            log_error(f"_build_source_clip_map({track_type}, {track_idx}): {e}")
        return clips

    def build_edit_xml_from_ops(self, ops, source_tl_name, new_tl_name,
                                 track_indices, audio_only_mode, output_path,
                                 preserve_track_order=False):
        """
        Constructs a complete FCP7 XML file ready to be imported as a new
        DaVinci Resolve timeline.

        Returns: (success: bool, color_schedule: dict)
          color_schedule maps dest_start_frame → color_string (or None for normal clips).
          This schedule covers EVERY clipitem (including multi-clip-source splits),
          enabling reapply_clip_colors() to verify/correct colors with 100% coverage.
        """
        import xml.etree.ElementTree as ET

        try:
            # ── 1. Find source timeline ───────────────────────────────────────
            target_tl = None
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl.GetName() == source_tl_name:
                    target_tl = tl
                    break
            if not target_tl:
                log_error(f"build_edit_xml_from_ops: timeline '{source_tl_name}' not found.")
                return False, {}

            # ── 2. FPS & rate params ──────────────────────────────────────────
            try:
                raw_fps = float(target_tl.GetSetting("timelineFrameRate"))
            except Exception:
                raw_fps = self.fps or 24.0
            timebase, is_ntsc = self._get_fps_params(raw_fps)
            ntsc_str = "TRUE" if is_ntsc else "FALSE"
            log_info(f"build_edit_xml_from_ops: fps={raw_fps} → timebase={timebase}, ntsc={ntsc_str}")

            tl_start_frame = int(target_tl.GetStartFrame())

            # ── 3. Determine which audio tracks to include ────────────────────
            a_track_count = target_tl.GetTrackCount("audio")
            v_track_count = target_tl.GetTrackCount("video")

            if track_indices:
                audio_tracks_src = sorted(set(i for i in track_indices
                                              if 1 <= i <= a_track_count))
            else:
                audio_tracks_src = list(range(1, a_track_count + 1))

            # Build clip maps - pass tl_start_frame so clips store rel_start/rel_end
            # Video: always ALL video tracks (user decision)
            video_clip_maps = {}
            if not audio_only_mode:
                for vi in range(1, v_track_count + 1):
                    clips = self._build_source_clip_map(target_tl, "video", vi, tl_start_frame)
                    if clips:
                        video_clip_maps[vi] = clips

            # Audio: only selected tracks
            audio_clip_maps = {}
            for ai in audio_tracks_src:
                clips = self._build_source_clip_map(target_tl, "audio", ai, tl_start_frame)
                if clips:
                    audio_clip_maps[ai] = clips

            log_info(f"build_edit_xml_from_ops: {len(video_clip_maps)} video track(s), "
                     f"{len(audio_clip_maps)} audio track(s), tl_start={tl_start_frame}")

            # ── 4. Filter ops ─────────────────────────────────────────────────
            # IMPORTANT: `ops` (clean_ops from engine) is ALREADY filtered by
            # calculate_timeline_structure() which respects do_auto_del, do_silence_cut etc.
            # The ONLY thing we skip here is 'silence_cut' - a cut-point marker with
            # zero payload that AppendToTimeline also never placed on the timeline.
            # We do NOT touch 'bad' here - if auto_del was ON, they’re already gone.
            # If auto_del was OFF, red clips MUST appear in the output (Violet color).
            kept_ops = [op for op in ops
                        if op["type"] != "silence_cut" and (op["e"] - op["s"]) >= 2]

            if not kept_ops:
                log_error("build_edit_xml_from_ops: no ops to assemble after filtering.")
                return False, {}


            # ── 5. Helper: map one op range onto source clips ─────────────────
            def op_to_clipitems(op, clip_map):
                """
                Maps one op (in 0-based frames, same space as ops list) onto the
                source clips using their rel_start/rel_end fields (also 0-based).
                Returns a list of segment dicts for clips that overlap the op.
                Correctly handles multi-clip source timelines with any number of
                sequential or non-sequential clips.
                """
                result = []
                for clip in clip_map:
                    # All in 0-based space - no tl_start_frame addition needed
                    overlap_start = max(op["s"], clip["rel_start"])
                    overlap_end   = min(op["e"], clip["rel_end"])
                    if overlap_end <= overlap_start:
                        continue
                    offset  = overlap_start - clip["rel_start"]
                    src_in  = clip["src_in"] + offset
                    dur     = overlap_end - overlap_start
                    src_out = src_in + dur
                    # op_offset: how many frames into the op this segment starts.
                    # CRITICAL for correct dest_pos placement when a clip boundary
                    # falls inside an op (prevents marker / timeline desync).
                    op_offset = overlap_start - op["s"]
                    result.append({
                        "src_in":    src_in,
                        "src_out":   src_out,
                        "duration":  dur,
                        "file_path": clip["file_path"],
                        "op_offset": op_offset,
                    })
                return result

            # ── 6. Build XML tree ─────────────────────────────────────────────
            # Collect unique file paths for the <file> registry
            file_registry = {}  # path → xml id string
            file_id_counter = [0]

            def get_file_id(path):
                if path not in file_registry:
                    file_id_counter[0] += 1
                    file_registry[path] = f"file-{file_id_counter[0]}"
                return file_registry[path]

            # Build file_total_frames map: path → max known total frames
            # Used in <file> elements to prevent Freeze Time when src_in > 0
            file_total_frames = {}
            for cm_dict in list(video_clip_maps.values()) + list(audio_clip_maps.values()):
                for clip in cm_dict:
                    fp = clip["file_path"]
                    tf = clip.get("total_frames", 0)
                    if tf > file_total_frames.get(fp, 0):
                        file_total_frames[fp] = tf

            # color_schedule: dest_start_frame → color_string|None
            # Every clipitem (including multi-clip splits) gets an entry.
            # This is the source of truth for reapply_clip_colors().
            color_schedule = {}

            # Pre-walk all ops to register files in order
            for op in kept_ops:
                for vm in video_clip_maps.values():
                    for seg in op_to_clipitems(op, vm):
                        get_file_id(seg["file_path"])
                for am in audio_clip_maps.values():
                    for seg in op_to_clipitems(op, am):
                        get_file_id(seg["file_path"])

            def make_rate_elem(parent, ntsc=ntsc_str, tb=timebase):
                r = ET.SubElement(parent, "rate")
                ET.SubElement(r, "timebase").text = str(tb)
                ET.SubElement(r, "ntsc").text = ntsc
                return r

            # Audio-only file extensions - used to emit correct <mediatype> in <file>
            _AUDIO_EXTS = {
                ".wav", ".mp3", ".aac", ".aiff", ".aif", ".flac",
                ".m4a", ".ogg", ".opus", ".w64", ".caf",
            }

            def make_file_elem(parent, path, emit_full):
                """
                Emits <file id="file-N"> with full content (first time),
                or a self-closing reference <file id="file-N"/> (subsequent).
                Includes <duration> = total source frames to prevent Freeze Time
                when src_in > 0 (trimmed clips).

                CRITICAL: <mediatype> MUST be emitted for audio-only source files
                (e.g. .wav).  Without it, Resolve cannot determine the stream type
                and marks every clip on the imported timeline as "media offline"
                (red error).  For mixed-media files (video+audio) the element is
                omitted - Resolve defaults to "video" which is correct.
                """
                fid = get_file_id(path)
                file_el = ET.SubElement(parent, "file", id=fid)
                if emit_full:
                    ET.SubElement(file_el, "name").text = path.split("/")[-1].split("\\")[-1]
                    ET.SubElement(file_el, "pathurl").text = self._path_to_fileurl(path)
                    make_rate_elem(file_el)
                    # Full source file duration - MUST be >= max(src_out) for all clips
                    # using this file, otherwise Resolve shows Freeze Time.
                    tf = file_total_frames.get(path, 0)
                    if tf > 0:
                        ET.SubElement(file_el, "duration").text = str(tf)
                    # Emit <mediatype> only for audio-only source files.
                    # Resolve requires this to correctly link .wav/.mp3/etc. clips.
                    # For video files (even those with embedded audio) the element
                    # must be absent - Resolve then defaults to "video" correctly.
                    ext = os.path.splitext(path)[1].lower()
                    if ext in _AUDIO_EXTS:
                        ET.SubElement(file_el, "mediatype").text = "audio"
                        log_info(f"make_file_elem: audio-only source detected ({ext}), "
                                 f"emitting <mediatype>audio</mediatype> for '{path.split('/')[-1]}'")
                # else: empty element = reference only

            def make_clipitem(parent, ci_id, dest_start, dest_end,
                              src_in, src_out, duration, file_path,
                              color=None, sourcetrack_type=None, sourcetrack_idx=None):
                ci = ET.SubElement(parent, "clipitem", id=ci_id)
                ET.SubElement(ci, "name").text = file_path.split("/")[-1].split("\\")[-1]
                ET.SubElement(ci, "duration").text = str(duration)
                make_rate_elem(ci)
                ET.SubElement(ci, "start").text   = str(dest_start)
                ET.SubElement(ci, "end").text     = str(dest_end)
                ET.SubElement(ci, "in").text      = str(src_in)
                ET.SubElement(ci, "out").text     = str(src_out)
                # First emission of a file path includes full definition; subsequent refs only
                first_emit = file_path not in getattr(make_clipitem, "_emitted_files", set())
                if not hasattr(make_clipitem, "_emitted_files"):
                    make_clipitem._emitted_files = set()
                make_file_elem(ci, file_path, emit_full=first_emit)
                make_clipitem._emitted_files.add(file_path)
                # PRIMARY color embed - Resolve honours <logginginfo><clipcolor> on import
                # reapply_clip_colors() will verify and correct these after import
                if color:
                    li = ET.SubElement(ci, "logginginfo")
                    ET.SubElement(li, "clipcolor").text = color
                # Audio sourcetrack sub-element (emit for ALL audio streams, including audio-only .wav,
                # so multi-channel tracks bind Ch 1 & Ch 2 properly instead of defaulting to Ch 1 only)
                if sourcetrack_type:
                    st = ET.SubElement(ci, "sourcetrack")
                    ET.SubElement(st, "mediatype").text = sourcetrack_type
                    if sourcetrack_idx is not None:
                        ET.SubElement(st, "trackindex").text = str(sourcetrack_idx)
                # Record in color_schedule for reapply verification
                color_schedule[dest_start] = color
                return ci

            # Reset statics
            if hasattr(make_clipitem, "_emitted_files"):
                del make_clipitem._emitted_files

            # Root
            xmeml = ET.Element("xmeml", version="5")
            seq   = ET.SubElement(xmeml, "sequence", id="sequence-1")
            ET.SubElement(seq, "name").text = new_tl_name

            # Calculate total destination frames
            total_dest_frames = sum(op["e"] - op["s"] for op in kept_ops)
            ET.SubElement(seq, "duration").text = str(total_dest_frames)
            make_rate_elem(seq)

            media = ET.SubElement(seq, "media")

            # ── VIDEO section ─────────────────────────────────────────
            video_el = ET.SubElement(media, "video")

            # Format
            fmt = ET.SubElement(video_el, "format")
            sc  = ET.SubElement(fmt, "samplecharacteristics")
            try:
                w = int(target_tl.GetSetting("timelineResolutionWidth")  or 1920)
                h = int(target_tl.GetSetting("timelineResolutionHeight") or 1080)
            except Exception:
                w, h = 1920, 1080
            ET.SubElement(sc, "width").text  = str(w)
            ET.SubElement(sc, "height").text = str(h)
            make_rate_elem(sc)

            if not audio_only_mode and video_clip_maps:
                ci_counter = [0]
                for vi_src, vclips in sorted(video_clip_maps.items()):
                    v_track_el = ET.SubElement(video_el, "track")
                    dest_pos = 0
                    for op in kept_ops:
                        op_dur = op["e"] - op["s"]
                        color  = op_resolve_color(op)
                        segs = op_to_clipitems(op, vclips)
                        for seg in segs:
                            # dest_start accounts for where in the op this segment begins
                            # (op_offset > 0 when a clip boundary falls inside the op)
                            ci_dest_start = dest_pos + seg["op_offset"]
                            ci_counter[0] += 1
                            make_clipitem(
                                v_track_el,
                                ci_id      = f"clipitem-v{vi_src}-{ci_counter[0]}",
                                dest_start = ci_dest_start,
                                dest_end   = ci_dest_start + seg["duration"],
                                src_in     = seg["src_in"],
                                src_out    = seg["src_out"],
                                duration   = seg["duration"],
                                file_path  = seg["file_path"],
                                color      = color,
                            )
                        # ALWAYS advance by full op duration - keeps all tracks in sync
                        dest_pos += op_dur
            else:
                # Empty video track placeholder (required by FCP7 XML schema)
                ET.SubElement(video_el, "track")

            # ── AUDIO section ─────────────────────────────────────────
            audio_el = ET.SubElement(media, "audio")

            if audio_clip_maps:
                ci_counter_a = [0]
                sorted_src_tracks = sorted(audio_clip_maps.keys())

                if preserve_track_order:
                    # Emit one <track> per position from 1 to max selected source track.
                    # Non-selected positions get an empty <track> element (gap placeholder).
                    # sourcetrack_idx uses out_idx (sequential channel of source file),
                    # NOT ai_src - because trackindex refers to the source FILE's audio
                    # channel, not the source timeline track number.
                    max_src_track  = sorted_src_tracks[-1]
                    track_positions = range(1, max_src_track + 1)
                else:
                    # Pack tracks sequentially: A1→1, A4→2, etc.
                    track_positions = range(1, len(sorted_src_tracks) + 1)

                for track_pos in track_positions:
                    a_track_el = ET.SubElement(audio_el, "track")

                    if preserve_track_order:
                        ai_src = track_pos
                    else:
                        ai_src = sorted_src_tracks[track_pos - 1]

                    if ai_src not in audio_clip_maps:
                        # Gap placeholder - empty track, no clipitems
                        continue

                    aclips  = audio_clip_maps[ai_src]
                    # out_idx = sequential rank among selected tracks (1-based).
                    # This is the SOURCE FILE's channel index - NOT the TL track number.
                    out_idx = sorted_src_tracks.index(ai_src) + 1

                    dest_pos = 0
                    for op in kept_ops:
                        op_dur = op["e"] - op["s"]
                        color  = op_resolve_color(op)
                        segs = op_to_clipitems(op, aclips)
                        for seg in segs:
                            ci_dest_start = dest_pos + seg["op_offset"]
                            ci_counter_a[0] += 1
                            make_clipitem(
                                a_track_el,
                                ci_id            = f"clipitem-a{ai_src}-{ci_counter_a[0]}",
                                dest_start       = ci_dest_start,
                                dest_end         = ci_dest_start + seg["duration"],
                                src_in           = seg["src_in"],
                                src_out          = seg["src_out"],
                                duration         = seg["duration"],
                                file_path        = seg["file_path"],
                                color            = color,
                                sourcetrack_type = "audio",
                                sourcetrack_idx  = out_idx,
                            )
                        # ALWAYS advance by full op duration - keeps all tracks in sync
                        dest_pos += op_dur
            else:
                ET.SubElement(audio_el, "track")

            # ── 7. Write XML with proper declaration ──────────────────
            tree = ET.ElementTree(xmeml)
            raw_bytes = ET.tostring(xmeml, encoding="unicode", xml_declaration=False)
            with open(output_path, "w", encoding="utf-8") as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
                f.write(raw_bytes)

            log_info(f"build_edit_xml_from_ops: wrote {output_path} "
                     f"({len(kept_ops)} ops, {total_dest_frames} frames, "
                     f"{len(color_schedule)} colored clipitems)")
            return True, color_schedule

        except Exception as e:
            import traceback
            log_error(f"build_edit_xml_from_ops error: {e}\n{traceback.format_exc()}")
            return False, {}

    def reapply_clip_colors(self, tl_name, color_schedule):
        """
        POST-IMPORT COLOR VERIFICATION & CORRECTION.
        Works across both Direct API and BadWords Bridge.
        """
        if not color_schedule:
            log_info("reapply_clip_colors: empty schedule, skipping.")
            return

        # Normalize schedule colors to Title Case
        norm_schedule = {}
        for k, v in color_schedule.items():
            if v:
                norm_schedule[int(k)] = str(v).capitalize()
            else:
                norm_schedule[int(k)] = None

        colored_entries = {k: v for k, v in norm_schedule.items() if v}
        if not colored_entries:
            log_info("reapply_clip_colors: no colored clips in schedule, skipping.")
            return

        if self.backend == 'bridge':
            try:
                sched_list = []
                for k, v in colored_entries.items():
                    sched_list.append({"start_frame": k, "color": v})

                res = self.bridge_client.call("ReapplyClipColors", {
                    "timeline_name": tl_name,
                    "color_schedule": sched_list
                }, timeout_secs=30.0)
                applied = res.get("applied", 0) if res else 0
                log_info(f"reapply_clip_colors (bridge): '{tl_name}' - applied {applied} clip color(s).")
                return bool(res and res.get("ok"))
            except Exception as e:
                log_error(f"reapply_clip_colors (bridge) error: {e}")
                return False

        try:
            target_tl = None
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == tl_name:
                    target_tl = tl
                    break
            if not target_tl:
                log_error(f"reapply_clip_colors: timeline '{tl_name}' not found.")
                return

            # CRITICAL: Activate timeline so Resolve permits modifying clip properties!
            try:
                self.project.SetCurrentTimeline(target_tl)
            except Exception as e:
                log_error(f"reapply_clip_colors: SetCurrentTimeline failed: {e}")

            tl_start = int(target_tl.GetStartFrame() or 0)

            # Collect all clip start frames to select ONE winning base offset
            all_starts = []
            min_clip_start = None
            for track_type in ("video", "audio"):
                tc = target_tl.GetTrackCount(track_type) or 0
                for ti in range(1, tc + 1):
                    for it in (target_tl.GetItemListInTrack(track_type, ti) or []):
                        if it:
                            try:
                                s = int(it.GetStart())
                                all_starts.append(s)
                                if min_clip_start is None or s < min_clip_start:
                                    min_clip_start = s
                            except Exception:
                                pass

            candidate_offsets = [tl_start]
            if min_clip_start is not None and min_clip_start not in candidate_offsets:
                candidate_offsets.append(min_clip_start)
            if 0 not in candidate_offsets:
                candidate_offsets.append(0)

            # INVARIANT (Point 17): Select ONE winning base_off by maximizing exact
            # (delta == 0) hits across all timeline items (preferring tl_start on tie),
            # and narrow fuzzy tolerance to (0, -1, 1) so 2-frame normal clips adjacent
            # to colored clips are never falsely painted.
            best_off = candidate_offsets[0]
            best_hits = -1
            for off in candidate_offsets:
                hits = sum(1 for s in all_starts if (s - off) in norm_schedule)
                if hits > best_hits:
                    best_hits = hits
                    best_off = off

            def sched_color(item_start):
                """Returns expected color for a clip at item_start using winning base_off (+/-1 frame tolerance)."""
                rel = item_start - best_off
                if rel in norm_schedule:
                    return norm_schedule[rel]
                for delta in (-1, 1):
                    test_key = rel + delta
                    if test_key in norm_schedule and norm_schedule[test_key] is not None:
                        return norm_schedule[test_key]
                return False  # not found

            corrected = 0
            ok_count  = 0
            missed    = 0

            def verify_track(track_type, track_count):
                nonlocal corrected, ok_count, missed
                for ti in range(1, track_count + 1):
                    try:
                        items = target_tl.GetItemListInTrack(track_type, ti) or []
                        for item in items:
                            if not item:
                                continue
                            item_start = int(item.GetStart())
                            expected_color = sched_color(item_start)
                            if expected_color is False or not expected_color:
                                if expected_color is False:
                                    missed += 1
                                else:
                                    ok_count += 1
                                continue

                            try:
                                actual_color = item.GetClipColor() or ""
                            except Exception:
                                actual_color = ""
                            if actual_color.lower() == expected_color.lower():
                                ok_count += 1
                            else:
                                item.SetClipColor(expected_color)
                                corrected += 1
                    except Exception as te:
                        log_error(f"reapply_clip_colors verify {track_type}{ti}: {te}")

            v_count = target_tl.GetTrackCount("video")
            a_count = target_tl.GetTrackCount("audio")
            verify_track("video", v_count)
            verify_track("audio", a_count)

            log_info(f"reapply_clip_colors: '{tl_name}' - "
                     f"{ok_count} ok from XML, {corrected} corrected via API"
                     + (f", {missed} unmatched (normal)" if missed else "."))

        except Exception as e:
            log_error(f"reapply_clip_colors error: {e}")

    def generate_timeline_from_ops(self, ops, source_item, new_tl_name, audio_only_mode=False, progress_callback=None):
        if not self.media_pool or not ops: return False
        
        # [CRITICAL OPTIMIZATION] Lock UI rendering by switching to the Media page
        if self.resolve:
            self.resolve.OpenPage("media")
            
        try:
            log_info(f"Creating timeline: {new_tl_name} (AudioOnly: {audio_only_mode})")

            # Place new timeline directly in BadWords/ root bin (no Edits subfolder).
            bw_bin = self.get_badwords_root_bin()
            if bw_bin:
                self.media_pool.SetCurrentFolder(bw_bin)

            new_tl = self.media_pool.CreateEmptyTimeline(new_tl_name)
            if not new_tl:
                log_error("Failed to create new timeline.")
                return False
            
            self.project.SetCurrentTimeline(new_tl)

            
            clip_infos = []
            valid_ops = []
            
            for op in ops:
                if op.get('type') == 'silence_cut': continue
                start_f = int(op['s'])
                end_f = int(op['e'])
                if (end_f - start_f) < 2: continue
                
                clip_infos.append({
                    "mediaPoolItem": source_item,
                    "startFrame": start_f,
                    # CRITICAL FIX: Resolve AppendToTimeline uses EXCLUSIVE endFrame
                    # (first frame NOT included in the clip, same as Python slices).
                    # Old code used end_f - 1 (inclusive), which lost 1 frame per clip.
                    # At 55 clips / 25fps that caused ~2.2 seconds of cumulative drift.
                    "endFrame": end_f,
                })
                valid_ops.append(op)

            if not clip_infos:
                log_info("No clips to append.")
                return True

            total_clips = len(clip_infos)
            chunk_size = 50 # Process 50 clips at a time
            
            log_info(f"Starting lazy assembly of {total_clips} clips in chunks of {chunk_size}...")
            
            for i in range(0, total_clips, chunk_size):
                chunk = clip_infos[i:i + chunk_size]
                self.media_pool.AppendToTimeline(chunk)
                
                if progress_callback:
                    current_count = min(i + chunk_size, total_clips)
                    progress_callback(current_count, total_clips)
                    
                # NOTE: _resolve_time_mod().sleep(0.05) is removed because the UI is frozen on the Media page.

            # Cleanup video if audio_only_mode
            if audio_only_mode:
                video_garbage = new_tl.GetItemListInTrack("video", 1) or []
                if video_garbage:
                    try: new_tl.DeleteClips(video_garbage, False)
                    except Exception as e: log_error(f"Failed to delete video garbage clips: {e}")

            # Apply Colors
            video_items = [] if audio_only_mode else (new_tl.GetItemListInTrack("video", 1) or [])
            audio_items = new_tl.GetItemListInTrack("audio", 1) or []
            
            if video_items:
                for i, item in enumerate(video_items):
                    if item and i < len(valid_ops):
                        color = op_resolve_color(valid_ops[i])
                        if color: item.SetClipColor(color)
            
            if len(audio_items) == len(valid_ops):
                 for i, item in enumerate(audio_items):
                    if item:
                        color = op_resolve_color(valid_ops[i])
                        if color: item.SetClipColor(color)
            else:
                current_rec_head = new_tl.GetStartFrame()
                ops_map = []
                for op in valid_ops:
                    dur = int(op['e']) - int(op['s'])
                    ops_map.append({'op': op, 'start': current_rec_head, 'dur': dur})
                    current_rec_head += dur
                
                for a_item in audio_items:
                    if not a_item: continue
                    a_start = a_item.GetStart()
                    match = next((m for m in ops_map if abs(m['start'] - a_start) <= 2), None)
                    if match:
                        color = op_resolve_color(match['op'])
                        if color: a_item.SetClipColor(color)

            # Reset Playhead
            try:
                start_frame = new_tl.GetStartFrame()
                new_tl.SetCurrentTimecode(self._frames_to_tc(start_frame))
            except Exception as e:
                log_error(f"Failed to reset playhead: {e}")

            # >>> AGGRESSIVE SWIG/RPC MEMORY CLEANUP <<<
            # We must sever the Python references to Resolve's internal C++ objects.
            # If we don't, the RPC server gets bloated and freezes Resolve on subsequent runs.
            try:
                del video_items
                del audio_items
                del clip_infos
                del valid_ops
                # Delete ops_map if it exists in the local scope
                if 'ops_map' in locals():
                    del ops_map
                del new_tl
            except Exception:
                pass
                
            import gc
            gc.collect()
            # >>> END CLEANUP <<<

            return True

        except Exception as e:
            log_error(f"Generate Timeline Error: {e}")
            import traceback
            log_error(traceback.format_exc())
            return False
            
        finally:
            # ALWAYS return to the Edit page, even if the process failed
            if self.resolve:
                self.resolve.OpenPage("edit")
