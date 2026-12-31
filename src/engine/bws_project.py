#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: engine/bws_project.py
ROLE: Yellow-Zone Core Module (Single Source of Truth, ZERO Qt imports)
DESCRIPTION:
Pure-Python .bws v2 project container serialization, 4.1.x backward-compatible
normalization, atomic JSON/ZIP writes, cross-machine media inventory relocation,
crash-recovery candidate inspection, project dirty tracking, and unsaved-setting
display formatting.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import ntpath
import os
import platform
import posixpath
import re
import shutil
import threading
import time
from typing import Callable, Optional
import uuid
import zipfile

BWS_SCHEMA_VERSION = 2
BWS_ZIP_COMMENT = b"BADWORDS_BWS_PROJECT_V2"
ROUNDED_WORD_FLOAT_KEYS = (
    "start",
    "end",
    "anchor_start",
    "seg_start",
    "seg_end",
    "orig_start",
    "orig_end",
)

_WINDOWS_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")


class ProjectDirtyTracker:
    """Single-source-of-truth tracker for unsaved project edits."""

    def __init__(self) -> None:
        self.revision: int = 0
        self.saved_revision: int = 0
        self.last_saved_path: Optional[str] = None
        self.dirty_reason: str = ""
        self.has_project: bool = False

    def mark_loaded(self, *, saved_path: Optional[str] = None, is_recovery: bool = False) -> None:
        """Record a freshly loaded or recovered project."""
        # INVARIANT (Point 19): A crash-recovered session has no confirmed user .bws
        # export yet, so it MUST start dirty until the user explicitly saves it.
        self.has_project = True
        if is_recovery:
            self.revision = max(self.revision, self.saved_revision) + 1
            self.last_saved_path = None
            self.dirty_reason = "crash_recovery"
        else:
            self.saved_revision = self.revision
            self.last_saved_path = saved_path
            self.dirty_reason = ""

    def mark_dirty(self, reason: str = "") -> None:
        """Advance project revision when a user edit or fresh analysis occurs."""
        self.has_project = True
        self.revision += 1
        self.dirty_reason = str(reason or "")

    def mark_clean(self, saved_path: Optional[str] = None) -> None:
        """Mark the current revision as persisted to disk."""
        self.saved_revision = self.revision
        if saved_path is not None:
            self.last_saved_path = saved_path
        self.dirty_reason = ""

    def reset(self) -> None:
        """Clear dirty state when no project is active."""
        self.revision = 0
        self.saved_revision = 0
        self.last_saved_path = None
        self.dirty_reason = ""
        self.has_project = False

    @property
    def is_dirty(self) -> bool:
        """Return True iff a project is active and has unsaved edits."""
        return bool(self.has_project and self.revision > self.saved_revision)


def cross_os_basename(path: str) -> str:
    """
    Extract filename from Windows (C:\\a\\b.mp4), UNC (\\\\srv\\share\\b.mp4),
    or POSIX (/a/b.mp4) paths identically on every operating system.
    """
    raw = str(path or "").strip()
    if not raw:
        return ""
    if "\\" in raw or _WINDOWS_DRIVE_RE.match(raw):
        name = ntpath.basename(raw)
        if "/" in name:
            name = posixpath.basename(name)
        return name
    return posixpath.basename(raw)


def derive_project_display_name(data_packet: dict, default: str = "Project") -> str:
    """
    Resolve a human-readable project name from transcription_source metadata:
    timeline_name -> first basename in source_files / source_file -> default.
    """
    fallback = str(default or "Project").strip() or "Project"
    if not isinstance(data_packet, dict):
        return fallback
    snap = data_packet.get("transcription_source")
    if not isinstance(snap, dict):
        settings = data_packet.get("settings")
        snap = settings.get("transcription_source") if isinstance(settings, dict) else None
    if not isinstance(snap, dict):
        return fallback

    tl_name = str(snap.get("timeline_name") or "").strip()
    if tl_name:
        return tl_name

    src_files = snap.get("source_files")
    if isinstance(src_files, (list, tuple)):
        for fp in src_files:
            base = cross_os_basename(str(fp or ""))
            if base:
                return base

    single_file = snap.get("source_file")
    if single_file:
        base = cross_os_basename(str(single_file))
        if base:
            return base

    return fallback


def sanitize_project_filename_stem(name: str, default: str = "Project") -> str:
    """Build an OS-safe filename stem for BadWords_<stem>.bws."""
    fallback = str(default or "Project").strip() or "Project"
    cleaned = _WINDOWS_ILLEGAL_CHARS_RE.sub("_", str(name or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.rstrip(". ").lstrip(".")
    if not cleaned:
        return fallback
    return cleaned


def optimize_words_for_save(words, *, strip_audio_path: bool = False) -> list[dict]:
    """
    Build a save-safe copy of word dicts with rounded timing floats and stripped
    transient UI keys.
    """
    # INVARIANT (Point 19): Never mutate caller's word dicts in place; strip
    # transient '_' UI keys EXCEPT '_is_hallucination'; round float timing fields
    # (including orig_start/orig_end) to 4 decimals.
    optimized: list[dict] = []
    if not isinstance(words, list):
        return optimized
    for w in words:
        if not isinstance(w, dict):
            continue
        w_clean = {
            k: v
            for k, v in w.items()
            if not (isinstance(k, str) and k.startswith("_") and k != "_is_hallucination")
        }
        if strip_audio_path:
            w_clean.pop("meta_audio_path", None)
        for fk in ROUNDED_WORD_FLOAT_KEYS:
            if fk in w_clean:
                val = w_clean[fk]
                if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
                    w_clean[fk] = round(val, 4)
        optimized.append(w_clean)
    return optimized


def prepare_project_state_for_save(
    data_packet: dict,
    *,
    version: str,
    fallback_auto_cut_colors: list,
    strip_audio_path: bool = True,
) -> dict:
    """
    Construct a brand-new serialized project_state dict without mutating
    data_packet, words_data, or chapters in place.
    """
    # INVARIANT (Point 19): Copy container structures so background autosave
    # never races with or mutates live editor word/chapter dicts.
    src = data_packet if isinstance(data_packet, dict) else {}
    project_state = dict(src)
    project_state["version"] = version
    project_state["bws_schema_version"] = BWS_SCHEMA_VERSION
    project_state["timestamp"] = time.time()
    project_state["words_data"] = optimize_words_for_save(
        src.get("words_data", []),
        strip_audio_path=strip_audio_path,
    )

    if "chapters" in src and isinstance(src.get("chapters"), list):
        new_chapters = []
        for ch in src["chapters"]:
            if not isinstance(ch, dict):
                continue
            ch_copy = dict(ch)
            if "words" in ch_copy and isinstance(ch_copy.get("words"), list):
                ch_copy["words"] = optimize_words_for_save(
                    ch_copy["words"],
                    strip_audio_path=strip_audio_path,
                )
            new_chapters.append(ch_copy)
        project_state["chapters"] = new_chapters

    # INVARIANT (Decision 3A / Point 19): Preserve explicit auto_cut_colors list
    # (including empty list []) instead of overwriting with defaults.
    raw_auto_cut = src.get("auto_cut_colors")
    if isinstance(raw_auto_cut, list):
        project_state["auto_cut_colors"] = list(raw_auto_cut)
    else:
        project_state["auto_cut_colors"] = list(fallback_auto_cut_colors or [])

    return project_state


def reconstruct_segments(words_data: list) -> list:
    """Group a flat word list into segment lists using is_segment_start."""
    segments: list = []
    current_seg: list = []
    for w in (words_data or []):
        if isinstance(w, dict) and w.get("is_segment_start") and current_seg:
            segments.append(current_seg)
            current_seg = []
        current_seg.append(w)
    if current_seg:
        segments.append(current_seg)
    return segments


def normalize_loaded_project_state(
    project_state: dict,
    *,
    audio_path: Optional[str] = None,
) -> dict:
    """
    Validate and normalize a loaded project_state dict while preserving all
    ASR v2 / NLE metadata and 4.1.x backward compatibility.
    """
    if not isinstance(project_state, dict):
        raise ValueError("Invalid project state: expected a JSON object.")
    words = project_state.get("words_data", [])
    if not isinstance(words, list):
        raise ValueError("Invalid project state: 'words_data' must be a list.")

    # INVARIANT (Decision 3A / Point 19): Legacy <4.2.1 .bws archives without
    # 'auto_cut_colors' MUST default to [] (Red unchecked), never auto-cutting legacy edits.
    if not isinstance(project_state.get("auto_cut_colors"), list):
        project_state["auto_cut_colors"] = []
    else:
        project_state["auto_cut_colors"] = list(project_state["auto_cut_colors"])

    # INVARIANT (Point 19 / 4.1.x compat): NEVER synthesize meta_asr_version=2 on
    # legacy 4.1.x projects lacking meta_asr_version (preserves +0.133s offset contract).
    if audio_path:
        for w in words:
            if isinstance(w, dict):
                w["meta_audio_path"] = audio_path

    chapters = project_state.get("chapters")
    if isinstance(chapters, list) and chapters:
        if audio_path:
            for ch in chapters:
                if isinstance(ch, dict) and isinstance(ch.get("words"), list):
                    for w in ch["words"]:
                        if isinstance(w, dict):
                            w["meta_audio_path"] = audio_path

        cur_idx = project_state.get("current_chapter_idx")
        if not (
            isinstance(cur_idx, int)
            and not isinstance(cur_idx, bool)
            and 0 <= cur_idx < len(chapters)
        ):
            project_state["current_chapter_idx"] = 0

    return project_state


def atomic_write_json(file_path: str, payload: dict, *, compact: bool = True) -> None:
    """Write JSON atomically using pid+tid temp file, fsync, and os.replace."""
    parent_dir = os.path.dirname(os.path.abspath(file_path))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    tmp_path = f"{file_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            if compact:
                json.dump(payload, f, separators=(",", ":"))
            else:
                json.dump(payload, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, file_path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def save_bws_archive(
    file_path: str,
    project_state: dict,
    *,
    flac_path: Optional[str] = None,
    drt_path: Optional[str] = None,
    xml_path: Optional[str] = None,
    assembly_recipe: Optional[dict] = None,
    timeline_fingerprint: Optional[str] = None,
    resolve_project: str = "",
    media_inventory: Optional[list] = None,
    badwords_version: str = "",
) -> int:
    """
    Write a ZIP64 .bws v2 archive atomically (tmp -> fsync -> os.replace).
    Returns the final archive size in bytes.
    """
    project_json_bytes = json.dumps(project_state, separators=(",", ":")).encode("utf-8")

    manifest = {
        "bws_version": BWS_SCHEMA_VERSION,
        "badwords_version": badwords_version or project_state.get("version", ""),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.system(),
        "timeline_fingerprint": timeline_fingerprint,
        "timeline_name": (project_state.get("transcription_source") or {}).get("timeline_name", ""),
        "project_name": derive_project_display_name(project_state, default=""),
        "resolve_project": resolve_project or "",
        "media_inventory": media_inventory or [],
        "files": {},
    }

    parent_dir = os.path.dirname(os.path.abspath(file_path))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    tmp_bws_path = f"{file_path}.{os.getpid()}.{threading.get_ident()}.tmp"

    try:
        # INVARIANT (Point 19): allowZip64=True supports multi-hour >2 GiB projects;
        # flush + fsync underlying file handle before os.replace prevents torn archives on power loss.
        with open(tmp_bws_path, "wb") as raw_f:
            with zipfile.ZipFile(raw_f, "w", allowZip64=True) as zf:
                zf.comment = BWS_ZIP_COMMENT

                zf.writestr("project.json", project_json_bytes, compress_type=zipfile.ZIP_DEFLATED)
                manifest["files"]["project.json"] = {"size": len(project_json_bytes)}

                if flac_path and os.path.exists(flac_path):
                    zf.write(flac_path, "audio/source.flac", compress_type=zipfile.ZIP_STORED)
                    manifest["files"]["audio/source.flac"] = {"size": os.path.getsize(flac_path)}

                if drt_path and os.path.exists(drt_path):
                    zf.write(drt_path, "timeline/source.drt", compress_type=zipfile.ZIP_STORED)
                    manifest["files"]["timeline/source.drt"] = {"size": os.path.getsize(drt_path)}

                if xml_path and os.path.exists(xml_path):
                    zf.write(xml_path, "timeline/source.xml", compress_type=zipfile.ZIP_DEFLATED)
                    manifest["files"]["timeline/source.xml"] = {"size": os.path.getsize(xml_path)}

                if assembly_recipe:
                    recipe_bytes = json.dumps(assembly_recipe, separators=(",", ":")).encode("utf-8")
                    zf.writestr("recipes/assembly_ops.json", recipe_bytes, compress_type=zipfile.ZIP_DEFLATED)
                    manifest["files"]["recipes/assembly_ops.json"] = {"size": len(recipe_bytes)}

                manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
                zf.writestr("manifest.json", manifest_bytes, compress_type=zipfile.ZIP_DEFLATED)

            raw_f.flush()
            os.fsync(raw_f.fileno())

        os.replace(tmp_bws_path, file_path)
        tmp_bws_path = None
        return int(os.path.getsize(file_path))
    finally:
        if tmp_bws_path and os.path.exists(tmp_bws_path):
            try:
                os.remove(tmp_bws_path)
            except Exception:
                pass


def _is_safe_zip_member(name: str) -> bool:
    """Reject absolute paths, drive prefixes, NUL bytes, and '..' traversal segments."""
    if not isinstance(name, str) or not name or "\x00" in name:
        return False
    posix_name = name.replace("\\", "/")
    if posix_name.startswith("/") or _WINDOWS_DRIVE_RE.match(posix_name):
        return False
    parts = posix_name.split("/")
    if any(p == ".." for p in parts):
        return False
    return True


def _normalize_zip_posix(name: str) -> str:
    return posixpath.normpath(name.replace("\\", "/"))


def load_bws_archive(
    file_path: str,
    temp_dir: str,
    *,
    register_temp_fn: Optional[Callable[[str], None]] = None,
) -> tuple[dict, list, dict]:
    """
    Load a .bws v2 archive, unpacked project directory, or legacy JSON file.
    Returns (project_state, segments, bws_extras).
    """
    # INVARIANT (Point 19): Use a collision-free unique extraction dir and clean it
    # up on any failure so rapid or corrupt loads never leak or overwrite temp data.
    bws_extract_dir = os.path.join(
        temp_dir,
        f"bws_import_{os.getpid()}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}",
    )
    os.makedirs(bws_extract_dir, exist_ok=True)

    manifest: dict = {}
    audio_path: Optional[str] = None
    drt_path: Optional[str] = None
    xml_path: Optional[str] = None
    assembly_recipe: Optional[dict] = None
    project_state: Optional[dict] = None

    try:
        # Case 1: Uncompressed project directory
        if os.path.isdir(file_path):
            root_dir = file_path
            proj_json_path = os.path.join(root_dir, "project.json")
            if not os.path.isfile(proj_json_path):
                # Search at most 1 level deep inside unpacked directory
                for entry in os.scandir(root_dir):
                    if entry.is_dir():
                        cand = os.path.join(entry.path, "project.json")
                        if os.path.isfile(cand):
                            proj_json_path = cand
                            root_dir = entry.path
                            break

            if not os.path.isfile(proj_json_path):
                raise FileNotFoundError(f"Missing project.json in directory: {file_path}")

            with open(proj_json_path, "r", encoding="utf-8") as f:
                project_state = json.load(f)

            man_json_path = os.path.join(root_dir, "manifest.json")
            if os.path.isfile(man_json_path):
                try:
                    with open(man_json_path, "r", encoding="utf-8") as f:
                        loaded_man = json.load(f)
                        if isinstance(loaded_man, dict):
                            manifest = loaded_man
                except Exception:
                    pass

            for cand_rel in (("audio", "source.flac"), ("source.flac",)):
                cand_audio = os.path.join(root_dir, *cand_rel)
                if os.path.isfile(cand_audio):
                    audio_path = cand_audio
                    break

            for cand_rel in (("timeline", "source.drt"), ("source.drt",)):
                cand_drt = os.path.join(root_dir, *cand_rel)
                if os.path.isfile(cand_drt):
                    drt_path = cand_drt
                    break

            for cand_rel in (("timeline", "source.xml"), ("source.xml",)):
                cand_xml = os.path.join(root_dir, *cand_rel)
                if os.path.isfile(cand_xml):
                    xml_path = cand_xml
                    break

            for cand_rel in (("recipes", "assembly_ops.json"), ("assembly_ops.json",)):
                cand_recipe = os.path.join(root_dir, *cand_rel)
                if os.path.isfile(cand_recipe):
                    try:
                        with open(cand_recipe, "r", encoding="utf-8") as f:
                            assembly_recipe = json.load(f)
                    except Exception:
                        pass
                    break

        # Case 2: ZIP archive (.bws / .zip)
        elif os.path.isfile(file_path) and zipfile.is_zipfile(file_path):
            try:
                with zipfile.ZipFile(file_path, "r") as zf:
                    safe_members = [n for n in zf.namelist() if _is_safe_zip_member(n)]

                    proj_name = None
                    for n in safe_members:
                        norm = _normalize_zip_posix(n)
                        if norm == "project.json":
                            proj_name = n
                            break
                    if proj_name is None:
                        for n in safe_members:
                            norm = _normalize_zip_posix(n)
                            if norm.endswith("/project.json"):
                                proj_name = n
                                break
                    if proj_name is None:
                        raise ValueError("Corrupted or incomplete .bws archive: missing project.json")

                    project_state = json.loads(zf.read(proj_name).decode("utf-8"))

                    for n in safe_members:
                        norm = _normalize_zip_posix(n)
                        if norm == "manifest.json" or norm.endswith("/manifest.json"):
                            try:
                                loaded_man = json.loads(zf.read(n).decode("utf-8"))
                                if isinstance(loaded_man, dict):
                                    manifest = loaded_man
                            except Exception:
                                pass
                        elif norm in ("audio/source.flac", "source.flac") or norm.endswith("/audio/source.flac"):
                            dest = os.path.join(bws_extract_dir, "source.flac")
                            with zf.open(n) as src, open(dest, "wb") as dst:
                                shutil.copyfileobj(src, dst)
                            audio_path = dest
                        elif norm in ("timeline/source.drt", "source.drt") or norm.endswith("/timeline/source.drt"):
                            dest = os.path.join(bws_extract_dir, "source.drt")
                            with zf.open(n) as src, open(dest, "wb") as dst:
                                shutil.copyfileobj(src, dst)
                            drt_path = dest
                        elif norm in ("timeline/source.xml", "source.xml") or norm.endswith("/timeline/source.xml"):
                            dest = os.path.join(bws_extract_dir, "source.xml")
                            with zf.open(n) as src, open(dest, "wb") as dst:
                                shutil.copyfileobj(src, dst)
                            xml_path = dest
                        elif norm in ("recipes/assembly_ops.json", "assembly_ops.json") or norm.endswith("/recipes/assembly_ops.json"):
                            try:
                                assembly_recipe = json.loads(zf.read(n).decode("utf-8"))
                            except Exception:
                                pass
            except ValueError:
                raise
            except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError, EOFError, OSError) as exc:
                raise ValueError(f"Corrupted or incomplete .bws archive: {exc}") from exc

        # Case 3: Legacy direct JSON file fallback
        elif os.path.isfile(file_path):
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    project_state = json.load(f)
            except (UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
                raise ValueError("Corrupted or incomplete .bws archive") from exc
        else:
            raise FileNotFoundError(f"Project file not found: {file_path}")

        if not isinstance(project_state, dict) or not project_state:
            raise ValueError(f"Could not load valid project state from: {file_path}")

        project_state = normalize_loaded_project_state(project_state, audio_path=audio_path)
        segments = reconstruct_segments(project_state.get("words_data", []))

        if callable(register_temp_fn):
            try:
                register_temp_fn(bws_extract_dir)
            except Exception:
                pass

        bws_extras = {
            "audio_path": audio_path,
            "drt_path": drt_path,
            "xml_path": xml_path,
            "assembly_recipe": assembly_recipe,
            "manifest": manifest,
            "media_inventory": manifest.get("media_inventory", []),
            "timeline_fingerprint": manifest.get("timeline_fingerprint"),
            "timeline_name": manifest.get("timeline_name", ""),
            "resolve_project": manifest.get("resolve_project", ""),
            "extract_dir": bws_extract_dir,
        }
        return project_state, segments, bws_extras

    except Exception:
        shutil.rmtree(bws_extract_dir, ignore_errors=True)
        raise


def _sha256_head_4k(file_path: str) -> str:
    with open(file_path, "rb") as f:
        head = f.read(4096)
    return hashlib.sha256(head).hexdigest()


def build_media_inventory(source_files) -> list[dict]:
    """
    Build a portable media inventory storing cross-OS basename, file size,
    and a partial 4KB SHA-256 checksum for fast verification/relocation.
    """
    inventory: list[dict] = []
    for fp in (source_files or []):
        if not fp:
            continue
        fp_str = str(fp)
        entry = {
            "path": fp_str,
            "basename": cross_os_basename(fp_str),
            "size_bytes": 0,
            "checksum_sha256_4k": "",
            "last_modified": 0.0,
        }
        try:
            if os.path.exists(fp_str):
                stat = os.stat(fp_str)
                entry["size_bytes"] = int(stat.st_size)
                entry["last_modified"] = float(stat.st_mtime)
                entry["checksum_sha256_4k"] = _sha256_head_4k(fp_str)
        except Exception:
            pass
        inventory.append(entry)
    return inventory


def _matches_inventory_entry(path: str, entry: dict) -> bool:
    expected_size = entry.get("size_bytes", 0)
    actual_size = os.path.getsize(path)
    if expected_size and actual_size != expected_size:
        return False
    expected_hash = entry.get("checksum_sha256_4k", "")
    if expected_hash:
        actual_hash = _sha256_head_4k(path)
        if actual_hash != expected_hash:
            return False
    return True


def verify_and_relocate_media_inventory(
    inventory,
    *,
    search_dirs: Optional[list[str]] = None,
) -> tuple[list, list, dict]:
    """
    Verify inventory files at their original paths and optionally relocate
    side-by-side files from search_dirs across machines/OSes.
    Returns (missing, changed, relocated_map).
    """
    missing: list = []
    changed: list = []
    relocated: dict[str, str] = {}

    clean_dirs = [d for d in (search_dirs or []) if d and os.path.isdir(d)]

    for entry in (inventory or []):
        if not isinstance(entry, dict):
            continue
        old_path = str(entry.get("path", "") or "")
        if old_path and os.path.exists(old_path):
            try:
                if _matches_inventory_entry(old_path, entry):
                    continue
                changed.append(entry)
            except Exception:
                changed.append(entry)
            continue

        # Attempt cross-machine / cross-OS side-by-side relocation by basename
        basename = str(entry.get("basename") or cross_os_basename(old_path) or "").strip()
        relocated_match = None
        mismatched_candidate = None
        if basename and clean_dirs:
            for d in clean_dirs:
                cand = os.path.join(d, basename)
                if os.path.isfile(cand):
                    try:
                        if _matches_inventory_entry(cand, entry):
                            relocated_match = cand
                            break
                        mismatched_candidate = cand
                    except Exception:
                        mismatched_candidate = cand

        if relocated_match is not None:
            if old_path:
                relocated[old_path] = relocated_match
        elif mismatched_candidate is not None:
            changed.append(entry)
        else:
            missing.append(entry)

    return missing, changed, relocated


def relocate_media_paths_in_state(project_state: dict, relocated: dict) -> int:
    """
    Rewrite relocated media file paths inside transcription_source and
    words_data/chapters clips_info. Returns count of updated references.
    """
    if not isinstance(project_state, dict) or not isinstance(relocated, dict) or not relocated:
        return 0
    updated = 0

    def _update_snap(snap: dict) -> None:
        nonlocal updated
        if not isinstance(snap, dict):
            return
        sf = snap.get("source_file")
        if isinstance(sf, str) and sf in relocated:
            snap["source_file"] = relocated[sf]
            updated += 1
        sfs = snap.get("source_files")
        if isinstance(sfs, list):
            new_sfs = []
            for p in sfs:
                if isinstance(p, str) and p in relocated:
                    new_sfs.append(relocated[p])
                    updated += 1
                else:
                    new_sfs.append(p)
            snap["source_files"] = new_sfs

    _update_snap(project_state.get("transcription_source"))
    if isinstance(project_state.get("settings"), dict):
        _update_snap(project_state["settings"].get("transcription_source"))

    def _update_words_clips(words_list) -> None:
        nonlocal updated
        if not isinstance(words_list, list) or not words_list:
            return
        head = words_list[0]
        if not isinstance(head, dict):
            return
        clips = head.get("clips_info")
        if not isinstance(clips, list):
            return
        for c in clips:
            if not isinstance(c, dict):
                continue
            for key in ("path", "original_path"):
                val = c.get(key)
                if isinstance(val, str) and val in relocated:
                    c[key] = relocated[val]
                    updated += 1

    _update_words_clips(project_state.get("words_data"))
    for ch in (project_state.get("chapters") or []):
        if isinstance(ch, dict):
            _update_words_clips(ch.get("words"))

    return updated


def _read_recovery_fallback_from_archive(save_path: str) -> tuple[str, float]:
    """Extract best-effort (project_name, saved_at) directly from recovery.bws."""
    saved_at = 0.0
    try:
        saved_at = float(os.path.getmtime(save_path))
    except Exception:
        pass

    proj_name = ""
    if zipfile.is_zipfile(save_path):
        try:
            with zipfile.ZipFile(save_path, "r") as zf:
                names = [n for n in zf.namelist() if _is_safe_zip_member(n)]
                for n in names:
                    if _normalize_zip_posix(n) == "manifest.json":
                        try:
                            man = json.loads(zf.read(n).decode("utf-8"))
                            if isinstance(man, dict):
                                proj_name = str(man.get("project_name") or man.get("timeline_name") or "").strip()
                        except Exception:
                            pass
                        break
                if not proj_name:
                    for n in names:
                        if _normalize_zip_posix(n) == "project.json":
                            try:
                                pstate = json.loads(zf.read(n).decode("utf-8"))
                                if isinstance(pstate, dict):
                                    proj_name = derive_project_display_name(pstate, default="")
                            except Exception:
                                pass
                            break
        except Exception:
            pass
    else:
        try:
            with open(save_path, "r", encoding="utf-8") as f:
                pstate = json.load(f)
            if isinstance(pstate, dict):
                proj_name = derive_project_display_name(pstate, default="")
        except Exception:
            pass

    return proj_name, saved_at


def _is_valid_recovery_archive_fast(save_path: str) -> bool:
    """
    Fast central-directory-only check for recovery.bws (zero project.json decompression).
    Returns True iff save_path is a non-empty valid ZIP with a safe project.json member
    or a valid non-empty JSON dict file.
    """
    try:
        if not os.path.isfile(save_path) or os.path.getsize(save_path) <= 0:
            return False
    except OSError:
        return False

    if zipfile.is_zipfile(save_path):
        try:
            with zipfile.ZipFile(save_path, "r") as zf:
                for n in zf.namelist():
                    if not _is_safe_zip_member(n):
                        continue
                    norm = _normalize_zip_posix(n)
                    if norm == "project.json" or norm.endswith("/project.json"):
                        return True
            return False
        except Exception:
            return False

    try:
        with open(save_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return isinstance(data, dict) and bool(data)
    except Exception:
        return False


def _is_path_within_dir(target_path: str, allowed_root: str) -> bool:
    """Return True iff target_path resolves strictly inside allowed_root."""
    try:
        root_real = os.path.realpath(os.path.abspath(allowed_root))
        cand_real = os.path.realpath(os.path.abspath(target_path))
        if cand_real == root_real:
            return False
        return os.path.commonpath([root_real, cand_real]) == root_real
    except (TypeError, ValueError, OSError):
        return False


def inspect_recovery_candidate(
    autosave_dir: str,
    *,
    default_project_name: str = "Untitled Project",
) -> Optional[dict]:
    """
    Inspect autosave_dir for a recoverable unclean-exit session.
    Supports both legacy autosave/recovery.bws and library-backed bws_path in
    recovery_meta.json (contained strictly within the parent saves directory).
    Uses a central-directory-only check when recovery_meta.json is complete;
    falls back lazily to reading the archive only if metadata is missing/corrupt.
    """
    if not autosave_dir or not os.path.isdir(autosave_dir):
        return None
    flag_path = os.path.join(autosave_dir, ".clean_exit")
    if os.path.exists(flag_path):
        return None

    meta_path = os.path.join(autosave_dir, "recovery_meta.json")
    meta: dict = {}
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                meta = loaded
        except Exception:
            meta = {}

    saves_parent = os.path.dirname(os.path.abspath(autosave_dir))
    save_path: Optional[str] = None
    project_id: Optional[str] = None

    raw_bws_path = meta.get("bws_path")
    if isinstance(raw_bws_path, str) and raw_bws_path.strip():
        cand_abs = os.path.abspath(raw_bws_path.strip())
        if (
            cand_abs.lower().endswith(".bws")
            and _is_path_within_dir(cand_abs, saves_parent)
            and _is_valid_recovery_archive_fast(cand_abs)
        ):
            save_path = os.path.realpath(cand_abs)
            raw_pid = meta.get("project_id")
            if isinstance(raw_pid, str):
                cand_pid = raw_pid.strip()
                if _PROJECT_ID_RE.fullmatch(cand_pid):
                    project_id = cand_pid

    if save_path is None:
        legacy_path = os.path.join(autosave_dir, "recovery.bws")
        if not _is_valid_recovery_archive_fast(legacy_path):
            return None
        save_path = legacy_path

    # INVARIANT (Point 19): Avoid decompressing project.json on the GUI thread when
    # recovery_meta.json already provides project_name and timestamp/saved_at.
    raw_name = str(meta.get("project_name") or meta.get("timeline_name") or "").strip()
    raw_ts = str(meta.get("timestamp") or "").strip()
    raw_saved_at = meta.get("saved_at")
    saved_at_f: Optional[float] = None
    if raw_saved_at is not None:
        try:
            saved_at_f = float(raw_saved_at)
        except (TypeError, ValueError):
            saved_at_f = None

    fallback_name = ""
    fallback_mtime = 0.0
    if not raw_name or (not raw_ts and saved_at_f is None):
        fallback_name, fallback_mtime = _read_recovery_fallback_from_archive(save_path)

    default_label = str(default_project_name or "Untitled Project").strip() or "Untitled Project"
    proj_name = raw_name or fallback_name or default_label
    if saved_at_f is None:
        saved_at_f = fallback_mtime
    if not raw_ts:
        ts_src = saved_at_f if saved_at_f > 0 else time.time()
        raw_ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts_src))

    result = {
        "save_path": save_path,
        "meta_path": meta_path,
        "project_name": proj_name,
        "timestamp": raw_ts,
        "saved_at": saved_at_f,
    }
    if project_id is not None:
        result["project_id"] = project_id
    return result


def format_unsaved_setting_value(
    value,
    tr_fn: Callable[[str, str], str],
    *,
    max_len: int = 28,
) -> tuple[str, Optional[str]]:
    """
    Format a setting value cleanly for UnsavedChangesDialog pills.
    Returns (short_display_text, full_tooltip_text_or_None).
    """
    def _t(k: str, default: str) -> str:
        try:
            val = tr_fn(k, default)
            return val if val is not None else default
        except TypeError:
            try:
                val = tr_fn(k)
                return val if (val and val != k) else default
            except Exception:
                return default
        except Exception:
            return default

    if isinstance(value, bool):
        text = _t("btn_yes", "Yes") if value else _t("btn_no", "No")
        return text, None

    if isinstance(value, list):
        if not value:
            return "-", None
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("label") or item.get("title") or "").strip()
                if name:
                    parts.append(name)
            else:
                raw_s = str(item)
                translated = _t(raw_s, raw_s)
                parts.append(translated if translated != raw_s else raw_s.replace("_", " ").title())
        text = ", ".join(parts) if parts else "-"
    elif isinstance(value, str):
        translated = _t(value, value)
        text = translated if translated != value else value
    else:
        text = str(value)

    flat_text = " ".join(text.splitlines()).strip()
    if max_len > 4 and len(flat_text) > max_len:
        short = flat_text[: max_len - 3].rstrip() + "..."
        return short, text
    return flat_text or "-", None
