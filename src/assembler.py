#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: assembler.py
ROLE: Core Module
DESCRIPTION:
Handles the final assembly and composition of video/audio files.
"""

import os
import uuid
import zipfile
import copy
import re
import json
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

from engine.frame_math import (
    RESOLVE_OP_COLOR_MAP,
    frames_to_timecode,
    get_exact_fps,
    get_fcp7_rate_strings,
    op_resolve_color,
    sanitize_exchange_basename,
    timecode_to_frames,
)
from osdoc import log_info, log_warn, log_error, get_subprocess_kwargs, get_ffmpeg_cmd, get_ffprobe_cmd


# ══════════════════════════════════════════════════════════════════════════════
# CONSTANTS
# ══════════════════════════════════════════════════════════════════════════════

COLOR_MAP = dict(RESOLVE_OP_COLOR_MAP)

# All clip element tags we process for cutting
_CLIP_TAGS = frozenset({
    "Sm2TiVideoClip",
    "Sm2TiAudioClip",
    "Sm2TiGenerator",
})

# ══════════════════════════════════════════════════════════════════════════════
# DRT ASSEMBLY PIPELINE
# ══════════════════════════════════════════════════════════════════════════════

def unpack_drt(drt_path, output_dir):
    """
    Unpack a .drt file (ZIP archive) into output_dir.

    Returns the path to the inner timeline directory
    (e.g. output_dir/timeline_name/).
    """
    os.makedirs(output_dir, exist_ok=True)
    with zipfile.ZipFile(drt_path, 'r') as z:
        z.extractall(output_dir)

    # .drt usually contains a single top-level directory
    entries = [e for e in os.listdir(output_dir)
               if os.path.isdir(os.path.join(output_dir, e))]
    if len(entries) == 1:
        return os.path.join(output_dir, entries[0])
    return output_dir


def repack_drt(unpacked_root_dir, output_drt_path):
    """
    Repackage the unpacked directory structure back into a .drt (ZIP) file.
    """
    if os.path.exists(output_drt_path):
        os.remove(output_drt_path)
    with zipfile.ZipFile(output_drt_path, 'w', zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(unpacked_root_dir):
            for fname in files:
                full_path = os.path.join(root, fname)
                arcname = os.path.relpath(full_path, unpacked_root_dir)
                z.write(full_path, arcname)
    log_info(f"repack_drt: wrote {output_drt_path}")


def find_seq_container_xml(unpacked_timeline_dir, target_tl_name=None):
    """
    Locate the SeqContainer XML file inside the unpacked timeline dir.
    When multiple SeqContainer XMLs exist (e.g. compound clips, nested sequences),
    identifies the exact SeqContainer for target_tl_name via MpFolder.xml/project.xml.
    """
    seq_dir = os.path.join(unpacked_timeline_dir, "SeqContainer")
    if not os.path.isdir(seq_dir):
        raise FileNotFoundError(
            f"SeqContainer directory not found in {unpacked_timeline_dir}"
        )
    xml_files = [f for f in os.listdir(seq_dir) if f.endswith('.xml')]
    if not xml_files:
        raise FileNotFoundError(f"No XML file found in {seq_dir}")
    if len(xml_files) == 1 or not target_tl_name:
        return os.path.join(seq_dir, xml_files[0])

    import re

    escaped_name = _xml_escape(target_tl_name)
    needles = [f'<Name>{escaped_name}</Name>']
    if escaped_name != target_tl_name:
        needles.append(f'<Name>{target_tl_name}</Name>')

    # Search MpFolder.xml and project.xml for target_tl_name
    for root_dir, dirs, files in os.walk(unpacked_timeline_dir):
        for fname in files:
            if fname.endswith('.xml') and root_dir != seq_dir:
                fpath = os.path.join(root_dir, fname)
                try:
                    with open(fpath, 'r', encoding='utf-8', errors='ignore') as xf:
                        content = xf.read()
                    if escaped_name not in content and target_tl_name not in content:
                        continue

                    for needle in needles:
                        idx = 0
                        while True:
                            idx = content.find(needle, idx)
                            if idx == -1:
                                break
                            chunk = content[idx:idx + 5000]
                            # Look for hex-encoded SeqRef: 005300650071005200650066 (SeqRef in utf-16-be)
                            seq_ref_pos = chunk.find('005300650071005200650066')
                            if seq_ref_pos != -1:
                                raw_hex = chunk[seq_ref_pos:seq_ref_pos + 400]
                                m_hex = re.match(r'[0-9a-fA-F]+', raw_hex)
                                if m_hex:
                                    hex_clean = m_hex.group(0)
                                    hex_clean = hex_clean[:len(hex_clean) - (len(hex_clean) % 2)]
                                    try:
                                        decoded = bytes.fromhex(hex_clean).decode('utf-16-be', errors='ignore')
                                        m = re.search(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', decoded)
                                        if m:
                                            cand = os.path.join(seq_dir, f"{m.group(0).lower()}.xml")
                                            if os.path.isfile(cand):
                                                log_info(f"find_seq_container_xml: resolved '{target_tl_name}' via SeqRef -> {cand}")
                                                return cand
                                    except Exception:
                                        pass

                            # Match via <Sm2Sequence DbId="...">
                            m_seq = re.search(r'<Sm2Sequence[^>]+DbId="([^"]+)"', chunk)
                            if m_seq:
                                seq_id = m_seq.group(1)
                                for xf_name in xml_files:
                                    cand_path = os.path.join(seq_dir, xf_name)
                                    with open(cand_path, 'r', encoding='utf-8', errors='ignore') as sc:
                                        if seq_id in sc.read():
                                            log_info(f"find_seq_container_xml: resolved '{target_tl_name}' via sequence DbId -> {cand_path}")
                                            return cand_path
                            idx += len(needle)
                except Exception as e:
                    log_error(f"find_seq_container_xml scan error in {fpath}: {e}")

    # Fallback to the largest XML file (the main sequence is virtually always larger than compound clips)
    largest_file = max(xml_files, key=lambda f: os.path.getsize(os.path.join(seq_dir, f)))
    cand_fallback = os.path.join(seq_dir, largest_file)
    log_info(f"find_seq_container_xml: fallback by size -> {cand_fallback}")
    return cand_fallback


# ══════════════════════════════════════════════════════════════════════════════
# CORE CUTTING ENGINE
# ══════════════════════════════════════════════════════════════════════════════



def _get_clip_in(clip_el):
    """Read the <In> value from a clip element. Returns 0 if empty."""
    in_el = clip_el.find('In')
    if in_el is not None and in_el.text and in_el.text.strip():
        try:
            return int(in_el.text)
        except ValueError:
            pass
    return 0


def _set_clip_field(clip_el, tag, value):
    """Set or create a text field on a clip element."""
    el = clip_el.find(tag)
    if el is None:
        el = ET.SubElement(clip_el, tag)
    if value is None or (isinstance(value, int) and value == 0 and tag == 'In'):
        el.text = None  # produces <In/> (empty element)
    else:
        el.text = str(value)


def _op_color(op):
    """Return the Resolve clip color string for an op, or None."""
    return op_resolve_color(op)

def _filter_tracks(track_vec, keep_indices, preserve_order=False):
    """Remove track Elements not in keep_indices (1-based), or clear them if preserve_order is True."""
    if keep_indices is None:
        return
    elements = list(track_vec.findall('Element'))
    for i, el in enumerate(elements):
        if (i + 1) not in keep_indices:
            # If preserve_order is True, or if we are deleting ALL tracks, keep the first one but empty
            if preserve_order or (i == 0 and not keep_indices):
                items_el = el.find('.//Items')
                if items_el is not None:
                    items_el.clear()
            else:
                track_vec.remove(el)


def apply_ops_to_seq_container(seq_xml_path, ops, base_offset, fps, audio_only_mode=False, audio_track_filter=None, video_track_filter=None, preserve_track_order=False):
    """
    Apply BadWords ops cuts to the SeqContainer XML in-place.

    ALGORITHM (mirrors apply_ops_cuts_to_timeline_xml but for .drt format):
      - ops is a sorted list of {'s': int, 'e': int, 'type': str} in 0-based frames.
      - Each clip's <Start> is absolute (base_offset + relative_position).
      - We subtract base_offset to work in 0-based space, apply cuts, then
        write destination positions starting from 0 + base_offset.
      - For each clip that overlaps with kept ops: emit one clip per op-overlap,
        adjusting <Start>, <Duration>, <In> and generating a new DbId.
      - Binary blobs are NEVER touched.

    Args:
        seq_xml_path: path to the SeqContainer/<uuid>.xml file
        ops: sorted list of {'s': int, 'e': int, 'type': str} (0-based frames)
        audio_only_mode: if True, clear video track items

    Returns:
        (success: bool, color_schedule: dict)
        color_schedule maps dest_start_frame → color_string|None
    """
    try:
        raw_bytes = b""
        with open(seq_xml_path, 'rb') as xf:
            raw_bytes = xf.read()

        has_colon_colon = False
        try:
            root = ET.fromstring(raw_bytes)
            tree = ET.ElementTree(root)
        except ET.ParseError as pe:
            log_warn(f"drt_apply_ops: direct XML parse error ({pe}), applying sanitization...")
            try:
                dbg_path = os.path.join(
                    os.path.dirname(seq_xml_path) or tempfile.gettempdir(),
                    "badwords_failed_seq.xml",
                )
                with open(dbg_path, 'wb') as dbg_f:
                    dbg_f.write(raw_bytes)
            except Exception:
                pass

            try:
                text = raw_bytes.decode('utf-8')
            except UnicodeDecodeError:
                text = raw_bytes.decode('latin-1', errors='replace')

            # 1. Strip illegal XML 1.0 control characters (except \t, \n, \r)
            text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)

            # 2. Fix unescaped ampersands that are not valid entities
            text = re.sub(r'&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#[0-9]+|#x[0-9a-fA-F]+);)', '&amp;', text)

            # 3. Fix unescaped less-thans
            text = re.sub(r'<(?![a-zA-Z/_!?])', '&lt;', text)

            # 4. Fix C++ namespace colons in XML tag names (e.g. <ListMgt::LmVersionTable>)
            # XML 1.0 strictly forbids consecutive colons in element tags.
            while '::' in text:
                new_text = re.sub(r'(</?[a-zA-Z0-9_-]+)::([a-zA-Z0-9_-]+)', r'\1_BW_COLONCOLON_\2', text)
                if new_text == text:
                    break
                text = new_text
                has_colon_colon = True

            root = ET.fromstring(text.encode('utf-8'))
            tree = ET.ElementTree(root)
            log_info("drt_apply_ops: XML sanitized and parsed successfully!")

        # ── 1. Base offset is now provided by the timeline ───────────────────
        log_info(f"drt_apply_ops: base_offset={base_offset}, ops={len(ops)}, "
                 f"fps={fps}, audio_only={audio_only_mode}, preserve_order={preserve_track_order}")

        # -- 2. Build sorted ops and cumulative dest offsets -------------------
        exact_tl_fps = get_exact_fps(fps)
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

        color_schedule = {}

        # ── 3. Process each TrackVec ──────────────────────────────────────────
        for track_vec_name in ('VideoTrackVec', 'AudioTrackVec'):
            track_vec = root.find(track_vec_name)
            if track_vec is None:
                continue

            is_video_vec = (track_vec_name == 'VideoTrackVec')

            if is_video_vec and video_track_filter is not None:
                _filter_tracks(track_vec, video_track_filter, preserve_track_order)
            elif (not is_video_vec) and audio_track_filter is not None:
                _filter_tracks(track_vec, audio_track_filter, preserve_track_order)

            # If audio-only mode, clear all video track items
            if audio_only_mode and is_video_vec:
                for track_wrapper in track_vec.findall('Element'):
                    for track_el in track_wrapper:
                        items_el = track_el.find('Items')
                        if items_el is not None:
                            items_el.clear()
                continue

            # Process each track in this vec
            for track_wrapper in track_vec.findall('Element'):
                for track_el in track_wrapper:
                    items_el = track_el.find('Items')
                    if items_el is None:
                        continue

                    # Collect original clip elements
                    original_elements = list(items_el.findall('Element'))
                    # Clear the items - we'll re-add cut versions
                    items_el.clear()

                    for orig_wrapper in original_elements:
                        # Find the actual clip element inside <Element>
                        clip_el = None
                        clip_tag = None
                        for tag in _CLIP_TAGS:
                            clip_el = orig_wrapper.find(tag)
                            if clip_el is not None:
                                clip_tag = tag
                                break

                        if clip_el is None:
                            # Unknown element type - preserve as-is
                            # (safety: don't drop anything we don't understand)
                            items_el.append(orig_wrapper)
                            continue

                        # Read timing
                        start_el = clip_el.find('Start')
                        dur_el = clip_el.find('Duration')
                        if start_el is None or dur_el is None:
                            items_el.append(orig_wrapper)
                            continue

                        try:
                            abs_start = int(start_el.text)
                            duration = int(dur_el.text)
                        except (ValueError, TypeError):
                            items_el.append(orig_wrapper)
                            continue

                        clip_in = _get_clip_in(clip_el)

                        # -- Decode MediaFrameRate to find source scale --------
                        media_fps = exact_tl_fps
                        mfr_el = clip_el.find('MediaFrameRate')
                        if mfr_el is not None and mfr_el.text:
                            hex_str = mfr_el.text.strip()
                            if len(hex_str) >= 16:
                                try:
                                    import struct
                                    decoded_fps = struct.unpack('<d', bytes.fromhex(hex_str[:16]))[0]
                                    if decoded_fps > 0:
                                        media_fps = decoded_fps
                                except Exception:
                                    pass

                        # INVARIANT (Point 17): Normalize both media_fps and timeline fps via
                        # get_exact_fps() and round source_in_offset so 23.976/29.97/59.94 DRT cuts
                        # never lose 1 frame per clip from float truncation.
                        exact_media_fps = get_exact_fps(media_fps) if media_fps and media_fps > 0 else exact_tl_fps
                        if abs(exact_media_fps - exact_tl_fps) < 0.005:
                            source_scale = 1.0
                        else:
                            source_scale = exact_media_fps / exact_tl_fps

                        # Convert to 0-based
                        rel_start = abs_start - base_offset
                        rel_end = rel_start + duration

                        # -- Find all op-overlaps for this clip ----------------
                        for i, op in enumerate(sorted_ops):
                            overlap_s = max(rel_start, op['s'])
                            overlap_e = min(rel_end, op['e'])
                            if overlap_e <= overlap_s:
                                continue

                            # Calculate new timing
                            clip_offset = overlap_s - rel_start
                            seg_dur = overlap_e - overlap_s
                            new_dest_rel = dest_offsets[i] + (overlap_s - op['s'])
                            new_abs_start = new_dest_rel + base_offset

                            # Adjust In point using rounded source scale
                            source_in_offset = int(round(clip_offset * source_scale))
                            new_in = clip_in + source_in_offset

                            # Deep-clone the entire wrapper <Element>
                            new_wrapper = copy.deepcopy(orig_wrapper)
                            new_clip = new_wrapper.find(clip_tag)

                            # Generate new unique DbId
                            new_clip.set('DbId', str(uuid.uuid4()))

                            # Patch timing fields ONLY
                            _set_clip_field(new_clip, 'Start', new_abs_start)
                            _set_clip_field(new_clip, 'Duration', seg_dur)
                            # In: write value if > 0, else leave empty
                            if new_in > 0:
                                _set_clip_field(new_clip, 'In', new_in)
                            else:
                                in_el = new_clip.find('In')
                                if in_el is not None:
                                    in_el.text = None

                            items_el.append(new_wrapper)

                            # Record color schedule
                            color_schedule[new_dest_rel] = _op_color(op)

        # ── 3b. Track Packing (when preserve_track_order is False) ─────────────
        # If preserve_track_order is False: remove all empty tracks (tracks with no clips),
        # so remaining tracks are packed sequentially starting at Track 1.
        if not preserve_track_order:
            for track_vec_name in ('VideoTrackVec', 'AudioTrackVec'):
                track_vec = root.find(track_vec_name)
                if track_vec is None:
                    continue

                if audio_only_mode and track_vec_name == 'VideoTrackVec':
                    # In audio-only mode, ensure exactly 1 empty video track remains
                    v_elements = list(track_vec.findall('Element'))
                    for el in v_elements[1:]:
                        track_vec.remove(el)
                    continue

                elements = list(track_vec.findall('Element'))
                non_empty = []
                for el in elements:
                    items_el = el.find('.//Items')
                    if items_el is not None and len(items_el.findall('Element')) > 0:
                        non_empty.append(el)

                if non_empty:
                    for el in elements:
                        if el not in non_empty:
                            track_vec.remove(el)
                elif len(elements) > 1:
                    # All tracks empty: keep only the first one
                    for el in elements[1:]:
                        track_vec.remove(el)

        # ── 4. Write modified XML back ────────────────────────────────────────
        serialized = ET.tostring(root, encoding='utf-8', xml_declaration=True)
        # Restore C++ namespace tags if replaced
        if has_colon_colon or b'_BW_COLONCOLON_' in serialized:
            serialized = serialized.replace(b'_BW_COLONCOLON_', b'::')

        # Ensure standard double-quote declaration
        if serialized.startswith(b"<?xml version='1.0' encoding='utf-8'?>"):
            serialized = b'<?xml version="1.0" encoding="UTF-8"?>' + serialized[len(b"<?xml version='1.0' encoding='utf-8'?>"):]

        # Preserve original DbAppVer/DbPrjVer comment if present
        m_comment = re.search(rb'(<!--DbAppVer="[^"]*"\s+DbPrjVer="[^"]*"-->)', raw_bytes)
        if m_comment and m_comment.group(1) not in serialized:
            decl_end = serialized.find(b'?>\n')
            if decl_end != -1:
                insert_idx = decl_end + 3
                serialized = serialized[:insert_idx] + m_comment.group(1) + b'\n' + serialized[insert_idx:]

        with open(seq_xml_path, 'wb') as out_f:
            out_f.write(serialized)

        log_info(f"drt_apply_ops: wrote {seq_xml_path} "
                 f"(base={base_offset}, total_dest={total_dest_frames}f, "
                 f"color_entries={len(color_schedule)})")
        return True, color_schedule

    except Exception as e:
        import traceback
        log_error(f"drt_apply_ops error: {e}\n{traceback.format_exc()}")
        return False, {}


# ══════════════════════════════════════════════════════════════════════════════
# MEDIA POOL DUPLICATE CLEANUP
# ══════════════════════════════════════════════════════════════════════════════

def _snapshot_media_pool(media_pool):
    """
    Walk the entire Media Pool and count occurrences of each (file_path, clip_name).
    
    This is used BEFORE .drt import to identify which clips already existed,
    so we can delete the newly-created duplicates afterwards.
    
    We use (file_path, clip_name) as identifiers because Resolve's scripting
    API creates new proxy objects on each GetClipList() call, making Python
    id() unreliable for cross-call comparisons.
    
    Returns a dict of {(file_path, clip_name): count}.
    """
    from collections import Counter
    existing = Counter()
    
    def _walk_folder(folder):
        try:
            clips = folder.GetClipList()
            if clips:
                for clip in clips:
                    try:
                        fp = clip.GetClipProperty("File Path") or ""
                        name = clip.GetName() or ""
                        existing[(fp, name)] += 1
                    except Exception:
                        pass
        except Exception:
            pass
        try:
            for sub in folder.GetSubFolderList():
                _walk_folder(sub)
        except Exception:
            pass
    
    try:
        root = media_pool.GetRootFolder()
        if root:
            _walk_folder(root)
    except Exception as e:
        log_error(f"_snapshot_media_pool error: {e}")
    
    return existing


def _cleanup_duplicate_media(media_pool, pre_import_counts, resolve_handler):
    """
    After .drt import, walk the Media Pool again and compare counts.
    Any (file_path, clip_name) key whose count increased means Resolve
    created duplicates during the .drt import.
    
    CRITICAL: We do NOT delete these clips! The newly imported timeline
    references them internally by database ID. Deleting them would cause
    Media Offline on the assembled timeline.
    
    Instead, we MOVE the surplus copies to BadWords/Resources bin so they
    don't clutter the user's carefully organized Media Pool.
    
    We skip Timeline-type clips (the newly imported timeline is handled separately).
    
    Identification is done via (file_path, clip_name) tuples with occurrence counting.
    """
    from collections import Counter
    
    # Build post-import counts and collect clip references
    post_counts = Counter()
    clip_registry = {}  # key -> list of (clip, folder)
    
    def _walk_folder(folder):
        try:
            clips = folder.GetClipList()
            if clips:
                for clip in clips:
                    try:
                        clip_type = clip.GetClipProperty("Type")
                        if clip_type == "Timeline":
                            continue
                        
                        fp = clip.GetClipProperty("File Path") or ""
                        name = clip.GetName() or ""
                        key = (fp, name)
                        
                        post_counts[key] += 1
                        if key not in clip_registry:
                            clip_registry[key] = []
                        clip_registry[key].append((clip, folder))
                    except Exception:
                        pass
        except Exception:
            pass
        try:
            for sub in folder.GetSubFolderList():
                _walk_folder(sub)
        except Exception:
            pass
    
    try:
        root = media_pool.GetRootFolder()
        if root:
            _walk_folder(root)
    except Exception as e:
        log_error(f"_cleanup_duplicate_media walk error: {e}")
        return
    
    # Find keys where count increased (duplicates created by import)
    to_move = []
    for key, post_count in post_counts.items():
        pre_count = pre_import_counts.get(key, 0)
        surplus = post_count - pre_count
        if surplus > 0:
            # Move the LAST 'surplus' clips for this key (most recently added)
            entries = clip_registry.get(key, [])
            for clip, folder in entries[-surplus:]:
                to_move.append(clip)
    
    if not to_move:
        log_info("drt_cleanup: no duplicate media clips found after import.")
        return
    
    # Move duplicates to BadWords/Resources bin instead of deleting
    resources_bin = resolve_handler.get_badwords_resources_bin()
    if not resources_bin:
        log_error("drt_cleanup: could not get BadWords/Resources bin, skipping cleanup.")
        return
    
    log_info(f"drt_cleanup: moving {len(to_move)} imported source clip(s) to BadWords/Resources...")
    try:
        media_pool.MoveClips(to_move, resources_bin)
        log_info(f"drt_cleanup: moved {len(to_move)} clip(s) to BadWords/Resources.")
    except Exception as move_err:
        log_error(f"drt_cleanup: MoveClips to Resources failed: {move_err}")


# ══════════════════════════════════════════════════════════════════════════════
# HIGH-LEVEL ORCHESTRATOR
# ══════════════════════════════════════════════════════════════════════════════

def assemble_via_drt(resolve_handler, original_tl_name, ops,
                     new_tl_name, audio_only_mode=False,
                     audio_track_filter=None, video_track_filter=None,
                     preserve_track_order=False,
                     temp_dir=None, status_cb=None):
    """
    Full DRT assembly pipeline - direct vertical slicing.

    1. Export source timeline as .drt
    2. Unpack → apply ops cuts to SeqContainer XML → repack
    3. Import modified .drt
    4. Rename timeline (importOptions not supported for .drt)
    5. Return (success, color_schedule, actual_tl_name)
    """
    import time

    if not temp_dir:
        from osdoc import get_resolve_exchange_temp_dir
        temp_dir = get_resolve_exchange_temp_dir(getattr(resolve_handler, 'os_doc', None), resolve_handler) if hasattr(resolve_handler, 'os_doc') else '/tmp'
    os.makedirs(temp_dir, exist_ok=True)

    safe_name = sanitize_exchange_basename(new_tl_name)
    src_drt_path = os.path.join(temp_dir, f"bw_src_{safe_name}.drt")
    cut_drt_path = os.path.join(temp_dir, f"bw_cut_{safe_name}.drt")
    unpack_dir = os.path.join(temp_dir, f"bw_unpack_{safe_name}")

    try:
        # -- Step 1: Export source timeline as .drt ----------------------------
        # Resolve Free 21.1+ does not support DRT export via API/bridge and would hang/fail.
        # Bypass DRT immediately so we jump straight to XML assembly without delay.
        if hasattr(resolve_handler, 'is_free_21_1_or_newer') and resolve_handler.is_free_21_1_or_newer():
            log_info("drt_assemble: Resolve Free 21.1+ detected - bypassing DRT export directly to XML fallback.")
            return False, {}, None

        log_info(f"drt_assemble: exporting '{original_tl_name}' as .drt...")
        if resolve_handler.backend == 'bridge':
            export_ok, base_offset = resolve_handler.export_timeline_drt(original_tl_name, src_drt_path)
            raw_fps = (
                resolve_handler.get_timeline_fps(original_tl_name)
                if hasattr(resolve_handler, 'get_timeline_fps')
                else resolve_handler.fps
            )
            fps = get_exact_fps(raw_fps)
            if not export_ok or not os.path.exists(src_drt_path):
                log_error("drt_assemble: .drt export failed (bridge).")
                return False, {}, None
        else:
            target_tl = None
            count = resolve_handler.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = resolve_handler.project.GetTimelineByIndex(i)
                if tl.GetName() == original_tl_name:
                    target_tl = tl
                    break

            if not target_tl:
                log_error(f"drt_assemble: timeline '{original_tl_name}' not found.")
                return False, {}, None

            # Get critical parameters for math
            base_offset = target_tl.GetStartFrame()
            if hasattr(resolve_handler, 'get_timeline_fps'):
                raw_fps = resolve_handler.get_timeline_fps(original_tl_name)
            else:
                try:
                    raw_fps = target_tl.GetSetting("timelineFrameRate") or resolve_handler.fps
                except Exception:
                    raw_fps = resolve_handler.fps
            fps = get_exact_fps(raw_fps)

            export_type = getattr(resolve_handler.resolve, 'EXPORT_DRT', 1)
            if export_type is None:
                export_type = 1

            export_ok = target_tl.Export(src_drt_path, export_type)
            if not export_ok or not os.path.exists(src_drt_path):
                log_error("drt_assemble: .drt export failed.")
                return False, {}, None

        log_info(f"drt_assemble: exported .drt ({os.path.getsize(src_drt_path)} bytes)")
        time.sleep(0.05)



        # ── Step 2: Unpack .drt ───────────────────────────────────────────────
        timeline_dir = unpack_drt(src_drt_path, unpack_dir)
        seq_xml = find_seq_container_xml(timeline_dir, original_tl_name)
        log_info(f"drt_assemble: SeqContainer at {seq_xml}")

        # ── Step 3: Apply ops cuts ────────────────────────────────────────────
        ok, color_schedule = apply_ops_to_seq_container(
            seq_xml, ops, base_offset, fps, audio_only_mode=audio_only_mode,
            audio_track_filter=audio_track_filter, video_track_filter=video_track_filter,
            preserve_track_order=preserve_track_order
        )
        if not ok:
            log_error("drt_assemble: apply_ops_to_seq_container failed.")
            return False, {}, None

        # ── Step 4: Repack as .drt ────────────────────────────────────────────
        repack_drt(unpack_dir, cut_drt_path)
        time.sleep(0.05)

        if status_cb:
            try:
                status_cb("import")
            except Exception:
                pass

        if resolve_handler.backend == 'bridge':
            log_info("drt_assemble: importing modified .drt via bridge...")
            imp_ok, actual_name = resolve_handler.import_timeline_drt(cut_drt_path, new_tl_name)
            if not imp_ok:
                log_error("drt_assemble: import_timeline_drt (bridge) failed.")
                return False, {}, None
            log_info(f"drt_assemble: SUCCESS (bridge) → '{actual_name}'")
            return True, color_schedule, actual_name

        # ── Step 5: Snapshot Media Pool BEFORE import ─────────────────────────
        # .drt import does NOT support importSourceClips:false, so Resolve will
        # re-import every referenced source file as a new Media Pool clip.
        # We snapshot existing clips beforehand and delete the duplicates after.
        log_info("drt_assemble: snapshotting Media Pool before import...")
        pre_import_clips = _snapshot_media_pool(resolve_handler.media_pool)
        log_info(f"drt_assemble: pre-import snapshot: {len(pre_import_clips)} clip(s)")

        # ── Step 6: Import modified .drt ──────────────────────────────────────
        log_info(f"drt_assemble: importing modified .drt...")

        # Reset to root folder for clean import
        root_folder = resolve_handler.media_pool.GetRootFolder()
        if root_folder:
            resolve_handler.media_pool.SetCurrentFolder(root_folder)

        new_tl = resolve_handler.media_pool.ImportTimelineFromFile(cut_drt_path)
        time.sleep(0.1)

        if not new_tl:
            log_error("drt_assemble: ImportTimelineFromFile returned None.")
            return False, {}, None

        # ── Step 7: Move duplicate media clips to BadWords/Resources ─────────
        # .drt import creates new MediaPoolItems for all referenced source files.
        # We can't delete them (timeline references them by DB ID → Media Offline).
        # Instead, move them to BadWords/Resources to keep the user's bins clean.
        try:
            _cleanup_duplicate_media(resolve_handler.media_pool, pre_import_clips, resolve_handler)
        except Exception as cleanup_err:
            log_error(f"drt_assemble: duplicate cleanup error: {cleanup_err}")

        # ── Step 8: Rename (importOptions not valid for .drt) ─────────────────
        actual_name = new_tl.GetName()
        log_info(f"drt_assemble: imported as '{actual_name}', renaming to '{new_tl_name}'...")
        try:
            new_tl.SetName(new_tl_name)
            actual_name = new_tl.GetName()
            log_info(f"drt_assemble: renamed to '{actual_name}'")
        except Exception as rename_err:
            log_error(f"drt_assemble: SetName failed: {rename_err}")
            # Continue with original name - not fatal
        # ── Step 9: Replaced with safe import retention ───────────────────────
        # Note: Do NOT delete timelines here based on t != new_tl as Python PyRemoteObject
        # instances are distinct wrappers and newly imported DRTs don't have colors populated yet.

        # ── Step 10: Move to BadWords bin ─────────────────────────────────────
        bw_bin = resolve_handler.get_badwords_root_bin()
        if bw_bin:
            try:
                tl_item = resolve_handler.find_timeline_item_recursive(
                    resolve_handler.media_pool.GetRootFolder(), actual_name
                )
                if tl_item:
                    resolve_handler.media_pool.MoveClips([tl_item], bw_bin)
                    log_info(f"drt_assemble: moved '{actual_name}' → BadWords/")
            except Exception as move_err:
                log_error(f"drt_assemble: MoveClips error: {move_err}")

        log_info(f"drt_assemble: SUCCESS → '{actual_name}'")
        return True, color_schedule, actual_name

    except Exception as e:
        import traceback
        log_error(f"drt_assemble: FAILED: {e}\n{traceback.format_exc()}")
        return False, {}, None

    finally:
        # Cleanup temp files
        import shutil
        for p in (src_drt_path, cut_drt_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        try:
            if os.path.exists(unpack_dir):
                shutil.rmtree(unpack_dir)
        except Exception:
            pass


# ==============================================================================
# STANDALONE EXPORT & DIRECT MEDIA CUTTING RE-EXPORTS
# ==============================================================================
# Extracted to engine/standalone_export.py (Yellow Zone) and re-exported here
# to keep 100% backward compatibility with all callers and tests.
from engine.standalone_export import (
    NLE_INCOMPATIBLE_AUDIO_EXTS,
    _MEDIA_TC_CACHE,
    _format_timecode_edl,
    _get_exact_fps,
    _get_fcpxml_fps_params,
    _get_fps_params,
    _path_to_fileurl,
    assemble_direct_media,
    assemble_via_seamless_cut,
    build_standalone_cut_plan,
    build_standalone_edl,
    build_standalone_fcp7_xml,
    build_standalone_fcpxml,
    build_standalone_otio,
    convert_nle_incompatible_clips_to_wav,
    find_nle_incompatible_audio_clips,
    get_media_start_timecode_info,
    parse_ffmpeg_probe_stderr,
    prepare_standalone_clips,
)
