#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: engine/project_library.py
ROLE: Yellow-Zone Core Module (Single Source of Truth, ZERO Qt imports)
DESCRIPTION:
Thread-safe multi-project library index and storage manager for BadWords .bws v2
archives inside <saves_dir>/projects/. Provides zero-decompression listing,
atomic JSON indexing, safe project ID validation, retention pruning that never
evicts pinned or protected active projects, and orphan/dangling reconciliation.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from typing import Optional
import uuid
import zipfile

from engine.bws_project import (
    _is_safe_zip_member,
    _normalize_zip_posix,
    atomic_write_json,
    cross_os_basename,
    derive_project_display_name,
)

LIBRARY_SCHEMA_VERSION = 1
INDEX_FILENAME = "library_index.json"
MAX_SOURCE_FILES_IN_INDEX = 10
PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")


def validate_project_id(project_id: str) -> str:
    """Validate and return a safe project ID, raising ValueError on any invalid input."""
    if not isinstance(project_id, str):
        raise ValueError("Invalid project_id: expected string.")
    if not PROJECT_ID_RE.fullmatch(project_id):
        raise ValueError(f"Invalid project_id: {project_id!r}")
    return project_id


def generate_project_id() -> str:
    """Generate a unique, path-safe project ID like proj_<ms>_<uuid6>."""
    return f"proj_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"


def format_bytes(num_bytes: int) -> str:
    """Format a byte count cleanly as '0 B', '12.4 KB', '42.5 MB', or '1.2 GB'."""
    try:
        n = int(num_bytes)
    except (TypeError, ValueError):
        n = 0
    if n < 0:
        n = 0
    if n < 1024:
        return f"{n} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.1f} KB"
    if n < 1024 ** 3:
        return f"{n / (1024 ** 2):.1f} MB"
    return f"{n / (1024 ** 3):.1f} GB"


def _safe_pos_finite_float(val) -> float:
    if isinstance(val, bool):
        return 0.0
    try:
        f = float(val)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(f) or f <= 0.0:
        return 0.0
    return f


def compute_packet_metrics(packet: dict) -> tuple[float, int]:
    """
    Compute (duration_s, word_count) purely from a project data packet.
    - duration_s prefers words_data[0]["meta_audio_duration"] when positive finite,
      otherwise falls back to max(max word end, sum of clips_info durations), else 0.0.
    - word_count counts real spoken words (excluding hidden, silence, inaudible,
      empty/whitespace, "(...)", and Fast Silence placeholder sessions).
    """
    if not isinstance(packet, dict):
        return 0.0, 0
    words_data = packet.get("words_data")
    if not isinstance(words_data, list) or not words_data:
        return 0.0, 0

    first = words_data[0] if isinstance(words_data[0], dict) else {}

    meta_dur = _safe_pos_finite_float(first.get("meta_audio_duration"))
    if meta_dur > 0.0:
        duration_s = meta_dur
    else:
        max_end = 0.0
        for w in words_data:
            if not isinstance(w, dict):
                continue
            end_v = _safe_pos_finite_float(w.get("end"))
            if end_v > max_end:
                max_end = end_v

        clips_sum = 0.0
        clips_info = first.get("clips_info")
        if isinstance(clips_info, list):
            for c in clips_info:
                if isinstance(c, dict):
                    clips_sum += _safe_pos_finite_float(c.get("duration"))

        duration_s = max(max_end, clips_sum)

    is_fast_silence = (
        first.get("meta_is_fast_silence") is True
        or first.get("text") == "[FAST_SILENCE_TRACK]"
    )
    if is_fast_silence:
        return round(duration_s, 2), 0

    word_count = 0
    for w in words_data:
        if not isinstance(w, dict):
            continue
        if w.get("is_hidden_word") is True:
            continue
        if str(w.get("type") or "").strip().lower() == "silence":
            continue
        if w.get("is_inaudible") is True:
            continue
        raw_tok = w.get("word") if w.get("word") is not None else w.get("text")
        if not isinstance(raw_tok, str):
            continue
        tok = raw_tok.strip()
        if not tok or tok == "(...)" or tok == "[FAST_SILENCE_TRACK]":
            continue
        word_count += 1

    return round(duration_s, 2), word_count


def _extract_source_meta(packet: dict) -> tuple[str, str, list[str]]:
    """Return (source_type, timeline_name, source_file_basenames_up_to_10)."""
    if not isinstance(packet, dict):
        return "resolve", "", []
    snap = packet.get("transcription_source")
    if not isinstance(snap, dict):
        settings = packet.get("settings")
        snap = settings.get("transcription_source") if isinstance(settings, dict) else None
    if not isinstance(snap, dict):
        return "resolve", "", []

    raw_st = str(snap.get("source_type") or "").strip().lower()
    raw_single = snap.get("source_file")
    raw_list = snap.get("source_files")

    if raw_st in ("resolve", "file"):
        source_type = raw_st
    elif raw_single or raw_list:
        source_type = "file"
    else:
        source_type = "resolve"

    timeline_name = str(snap.get("timeline_name") or "").strip()

    basenames: list[str] = []
    seen: set[str] = set()
    candidates: list = []
    if isinstance(raw_list, (list, tuple)):
        candidates.extend(raw_list)
    if raw_single:
        candidates.append(raw_single)
    for fp in candidates:
        base = cross_os_basename(str(fp or ""))
        if base and base not in seen:
            seen.add(base)
            basenames.append(base)
            if len(basenames) >= MAX_SOURCE_FILES_IN_INDEX:
                break

    return source_type, timeline_name, basenames


def _inspect_orphan_bws(bws_path: str) -> Optional[dict]:
    """
    Validate an orphan .bws archive and read lightweight metadata (preferring manifest.json,
    falling back to project.json only when manifest lacks display name).
    Returns metadata dict or None if invalid/corrupt.
    """
    try:
        if not os.path.isfile(bws_path) or os.path.getsize(bws_path) <= 0:
            return None
    except OSError:
        return None

    manifest: dict = {}
    project_state: Optional[dict] = None
    has_project_json = False
    has_xml = False
    has_drt = False

    if zipfile.is_zipfile(bws_path):
        try:
            with zipfile.ZipFile(bws_path, "r") as zf:
                names = [n for n in zf.namelist() if _is_safe_zip_member(n)]
                proj_member = None
                man_member = None
                for n in names:
                    norm = _normalize_zip_posix(n)
                    if norm == "project.json" or norm.endswith("/project.json"):
                        if proj_member is None or norm == "project.json":
                            proj_member = n
                        has_project_json = True
                    elif norm == "manifest.json" or norm.endswith("/manifest.json"):
                        if man_member is None or norm == "manifest.json":
                            man_member = n
                    elif norm in ("timeline/source.xml", "source.xml") or norm.endswith("/timeline/source.xml"):
                        has_xml = True
                    elif norm in ("timeline/source.drt", "source.drt") or norm.endswith("/timeline/source.drt"):
                        has_drt = True

                if not has_project_json or proj_member is None:
                    return None

                if man_member is not None:
                    try:
                        loaded_man = json.loads(zf.read(man_member).decode("utf-8"))
                        if isinstance(loaded_man, dict):
                            manifest = loaded_man
                    except Exception:
                        manifest = {}

                man_name = str(manifest.get("project_name") or manifest.get("timeline_name") or "").strip()
                if not man_name:
                    try:
                        loaded_proj = json.loads(zf.read(proj_member).decode("utf-8"))
                        if isinstance(loaded_proj, dict):
                            project_state = loaded_proj
                    except Exception:
                        project_state = None
        except Exception:
            return None
    else:
        try:
            with open(bws_path, "r", encoding="utf-8") as f:
                loaded_proj = json.load(f)
            if not isinstance(loaded_proj, dict) or not loaded_proj:
                return None
            project_state = loaded_proj
        except Exception:
            return None

    display_name = str(manifest.get("project_name") or manifest.get("timeline_name") or "").strip()
    timeline_name = str(manifest.get("timeline_name") or "").strip()
    resolve_project = str(manifest.get("resolve_project") or "").strip()
    bw_version = str(manifest.get("badwords_version") or "").strip()
    source_type = "file" if not resolve_project else "resolve"
    source_files: list[str] = []
    duration_s = 0.0
    word_count = 0

    if isinstance(project_state, dict):
        if not display_name:
            display_name = derive_project_display_name(project_state, default="Untitled Project")
        st_parsed, tl_parsed, sf_parsed = _extract_source_meta(project_state)
        source_type = st_parsed
        if not timeline_name:
            timeline_name = tl_parsed
        source_files = sf_parsed
        duration_s, word_count = compute_packet_metrics(project_state)
        if not bw_version:
            bw_version = str(project_state.get("version") or "").strip()
    else:
        inv = manifest.get("media_inventory")
        if isinstance(inv, list):
            seen: set[str] = set()
            for item in inv:
                if not isinstance(item, dict):
                    continue
                base = str(item.get("basename") or cross_os_basename(str(item.get("path") or ""))).strip()
                if base and base not in seen:
                    seen.add(base)
                    source_files.append(base)
                    if len(source_files) >= MAX_SOURCE_FILES_IN_INDEX:
                        break
        if not display_name:
            display_name = source_files[0] if source_files else "Untitled Project"

    return {
        "display_name": display_name,
        "source_type": source_type,
        "resolve_project": "" if source_type == "file" else resolve_project,
        "timeline_name": timeline_name,
        "source_files": source_files,
        "duration_s": duration_s,
        "word_count": word_count,
        "has_source_xml": has_xml,
        "has_source_drt": has_drt,
        "badwords_version": bw_version,
    }


class ProjectLibrary:
    """Thread-safe manager for <saves_dir>/projects/ and library_index.json."""

    def __init__(self, library_dir: str) -> None:
        self.library_dir = os.path.abspath(os.fspath(library_dir))
        self.index_path = os.path.join(self.library_dir, INDEX_FILENAME)
        self._lock = threading.RLock()
        os.makedirs(self.library_dir, exist_ok=True)

    def generate_project_id(self) -> str:
        """Generate a unique, path-safe project ID."""
        return generate_project_id()

    def get_bws_path(self, project_id: str) -> str:
        """Validate project_id and return the full path to <library_dir>/<project_id>.bws."""
        pid = validate_project_id(project_id)
        return os.path.join(self.library_dir, f"{pid}.bws")

    def _entry_bws_path(self, project_id: str, entry: dict) -> str:
        pid = validate_project_id(project_id)
        fname = str(entry.get("bws_filename") or f"{pid}.bws")
        expected = f"{pid}.bws"
        if fname != expected:
            fname = expected
        return os.path.join(self.library_dir, fname)

    def _load_index_unlocked(self) -> dict[str, dict]:
        """Load projects map from library_index.json, self-healing to {} on missing/corrupt data."""
        if not os.path.isfile(self.index_path):
            return {}
        try:
            with open(self.index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {}
            projects = data.get("projects")
            if not isinstance(projects, dict):
                return {}
            clean: dict[str, dict] = {}
            for k, v in projects.items():
                if not isinstance(k, str) or not isinstance(v, dict):
                    continue
                if not PROJECT_ID_RE.fullmatch(k):
                    continue
                clean[k] = dict(v)
            return clean
        except Exception:
            return {}

    def _save_index_unlocked(self, projects: dict[str, dict]) -> None:
        os.makedirs(self.library_dir, exist_ok=True)
        payload = {
            "schema_version": LIBRARY_SCHEMA_VERSION,
            "projects": projects,
        }
        atomic_write_json(self.index_path, payload, compact=False)

    def _materialize_entry(self, project_id: str, entry: dict) -> Optional[dict]:
        try:
            bws_path = self._entry_bws_path(project_id, entry)
        except ValueError:
            return None
        if not os.path.isfile(bws_path):
            return None
        out = dict(entry)
        out["project_id"] = project_id
        out["bws_filename"] = f"{project_id}.bws"
        out["bws_path"] = bws_path
        return out

    def list_projects(self, *, pinned_first: bool = False) -> list[dict]:
        """Fast 0-decompression listing of existing library projects from library_index.json."""
        with self._lock:
            projects = self._load_index_unlocked()
            items: list[dict] = []
            for pid, entry in projects.items():
                mat = self._materialize_entry(pid, entry)
                if mat is not None:
                    items.append(mat)
            if pinned_first:
                items.sort(
                    key=lambda e: (-int(bool(e.get("pinned", False))), -float(e.get("saved_at") or 0.0))
                )
            else:
                items.sort(key=lambda e: -float(e.get("saved_at") or 0.0))
            return items

    def get_project(self, project_id: str) -> Optional[dict]:
        """Return a copy of the project entry with bws_path if valid and present on disk."""
        try:
            pid = validate_project_id(project_id)
        except ValueError:
            return None
        with self._lock:
            projects = self._load_index_unlocked()
            entry = projects.get(pid)
            if not entry:
                return None
            return self._materialize_entry(pid, entry)

    def get_most_recent_project(self) -> Optional[dict]:
        """Return the entry with highest saved_at whose .bws exists on disk (ignoring pins)."""
        items = self.list_projects(pinned_first=False)
        return items[0] if items else None

    def register_or_update_project(
        self,
        project_id: str,
        bws_path: str,
        packet: dict,
        *,
        resolve_project: str = "",
        has_source_xml: bool = False,
        has_source_drt: bool = False,
        badwords_version: str = "",
        max_projects: int = 20,
    ) -> dict:
        """Register or update a project entry atomically and prune unpinned projects to max_projects."""
        pid = validate_project_id(project_id)
        now = time.time()
        with self._lock:
            projects = self._load_index_unlocked()
            existing = projects.get(pid) or {}

            source_type, timeline_name, source_files = _extract_source_meta(packet)
            duration_s, word_count = compute_packet_metrics(packet)

            custom_name = bool(existing.get("custom_name", False))
            if custom_name and str(existing.get("display_name") or "").strip():
                display_name = str(existing["display_name"]).strip()
            else:
                display_name = derive_project_display_name(packet, default="Untitled Project")
                custom_name = False

            created_at = float(existing.get("created_at") or now)
            pinned = bool(existing.get("pinned", False))

            try:
                size_bytes = int(os.path.getsize(bws_path)) if bws_path and os.path.isfile(bws_path) else 0
            except OSError:
                size_bytes = 0

            entry = {
                "project_id": pid,
                "bws_filename": f"{pid}.bws",
                "display_name": display_name,
                "custom_name": custom_name,
                "source_type": source_type,
                "resolve_project": "" if source_type == "file" else str(resolve_project or ""),
                "timeline_name": timeline_name,
                "source_files": source_files,
                "duration_s": round(float(duration_s), 2),
                "word_count": int(word_count),
                "created_at": created_at,
                "saved_at": now,
                "saved_at_str": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                "size_bytes": size_bytes,
                "pinned": pinned,
                "has_source_xml": bool(has_source_xml),
                "has_source_drt": bool(has_source_drt),
                "badwords_version": str(badwords_version or ""),
            }
            projects[pid] = entry
            self._save_index_unlocked(projects)
            self._prune_to_limit_unlocked(projects, max_projects=max_projects, protected_ids={pid})

            out = dict(entry)
            out["bws_path"] = os.path.abspath(bws_path) if bws_path else self.get_bws_path(pid)
            return out

    def rename_project(self, project_id: str, new_name: str) -> bool:
        """Set a custom display_name on an existing project entry."""
        pid = validate_project_id(project_id)
        cleaned = str(new_name or "").strip()
        if not cleaned:
            return False
        with self._lock:
            projects = self._load_index_unlocked()
            entry = projects.get(pid)
            if not entry:
                return False
            entry["display_name"] = cleaned
            entry["custom_name"] = True
            self._save_index_unlocked(projects)
            return True

    def set_pinned(self, project_id: str, pinned: bool) -> bool:
        """Pin or unpin an existing project entry."""
        pid = validate_project_id(project_id)
        with self._lock:
            projects = self._load_index_unlocked()
            entry = projects.get(pid)
            if not entry:
                return False
            entry["pinned"] = bool(pinned)
            self._save_index_unlocked(projects)
            return True

    def delete_project(self, project_id: str) -> bool:
        """Delete a project's .bws file and index entry safely."""
        pid = validate_project_id(project_id)
        bws_path = self.get_bws_path(pid)
        with self._lock:
            projects = self._load_index_unlocked()
            existed = pid in projects
            if os.path.exists(bws_path):
                try:
                    os.remove(bws_path)
                    existed = True
                except OSError:
                    return False
            if pid in projects:
                del projects[pid]
                self._save_index_unlocked(projects)
            return existed

    def clear_unpinned_projects(self, *, protected_ids: Optional[set[str]] = None) -> tuple[int, int]:
        """
        Delete all unpinned projects whose ID is not in protected_ids.
        Returns (deleted_count, freed_bytes).
        """
        # INVARIANT (Note #031 Stage 1): NEVER delete pinned projects or protected_ids.
        protected = set(protected_ids or ())
        deleted_count = 0
        freed_bytes = 0
        with self._lock:
            projects = self._load_index_unlocked()
            to_delete: list[str] = []
            for pid, entry in projects.items():
                if bool(entry.get("pinned", False)) or pid in protected:
                    continue
                to_delete.append(pid)

            for pid in to_delete:
                entry = projects.pop(pid, None) or {}
                bws_path = self._entry_bws_path(pid, entry)
                file_bytes = 0
                if os.path.isfile(bws_path):
                    try:
                        file_bytes = int(os.path.getsize(bws_path))
                    except OSError:
                        file_bytes = 0
                    try:
                        os.remove(bws_path)
                    except OSError:
                        projects[pid] = entry
                        continue
                else:
                    file_bytes = int(entry.get("size_bytes") or 0)
                deleted_count += 1
                freed_bytes += max(0, file_bytes)

            if to_delete:
                self._save_index_unlocked(projects)
        return deleted_count, freed_bytes

    def _prune_to_limit_unlocked(
        self,
        projects: dict[str, dict],
        *,
        max_projects: int,
        protected_ids: Optional[set[str]] = None,
    ) -> list[str]:
        # INVARIANT (Note #031 Stage 1): NEVER evict pinned projects or protected_ids.
        if isinstance(max_projects, bool):
            limit = 20
        else:
            try:
                limit = int(max_projects)
            except (TypeError, ValueError):
                limit = 20
        if limit <= 0:
            return []

        protected = set(protected_ids or ())
        unpinned = [
            (pid, float(entry.get("saved_at") or 0.0))
            for pid, entry in projects.items()
            if not bool(entry.get("pinned", False))
        ]
        if len(unpinned) <= limit:
            return []

        # Sort newest first so we evict from the tail (oldest unpinned)
        unpinned.sort(key=lambda pair: -pair[1])
        excess = len(unpinned) - limit
        evicted: list[str] = []

        for pid, _ts in reversed(unpinned):
            if excess <= 0:
                break
            if pid in protected:
                continue
            entry = projects.pop(pid, None)
            if entry is None:
                continue
            bws_path = self._entry_bws_path(pid, entry)
            if os.path.exists(bws_path):
                try:
                    os.remove(bws_path)
                except OSError:
                    projects[pid] = entry
                    continue
            evicted.append(pid)
            excess -= 1

        if evicted:
            self._save_index_unlocked(projects)
        return evicted

    def prune_to_limit(
        self,
        max_projects: int,
        *,
        protected_ids: Optional[set[str]] = None,
    ) -> list[str]:
        """Evict oldest unpinned projects beyond max_projects (0 or negative = unlimited)."""
        with self._lock:
            projects = self._load_index_unlocked()
            return self._prune_to_limit_unlocked(
                projects,
                max_projects=max_projects,
                protected_ids=protected_ids,
            )

    def get_storage_stats(self) -> dict:
        """Fast 0-decompression storage summary counting only existing .bws files."""
        with self._lock:
            projects = self._load_index_unlocked()
            total_projects = 0
            pinned_count = 0
            unpinned_count = 0
            total_bytes = 0
            for pid, entry in projects.items():
                try:
                    bws_path = self._entry_bws_path(pid, entry)
                except ValueError:
                    continue
                if not os.path.isfile(bws_path):
                    continue
                total_projects += 1
                if bool(entry.get("pinned", False)):
                    pinned_count += 1
                else:
                    unpinned_count += 1
                try:
                    total_bytes += int(os.path.getsize(bws_path))
                except OSError:
                    total_bytes += max(0, int(entry.get("size_bytes") or 0))
            return {
                "total_projects": total_projects,
                "pinned_count": pinned_count,
                "unpinned_count": unpinned_count,
                "total_bytes": total_bytes,
            }

    def reconcile_index(self) -> int:
        """
        Remove dangling index entries whose .bws is missing and adopt valid orphan
        *.bws files inside library_dir. Returns total count of removed + added entries.
        """
        changes = 0
        with self._lock:
            os.makedirs(self.library_dir, exist_ok=True)
            projects = self._load_index_unlocked()

            dangling = [
                pid
                for pid, entry in projects.items()
                if not os.path.isfile(self._entry_bws_path(pid, entry))
            ]
            for pid in dangling:
                del projects[pid]
                changes += 1

            try:
                filenames = sorted(os.listdir(self.library_dir))
            except OSError:
                filenames = []

            lib_real = os.path.realpath(self.library_dir)
            for fname in filenames:
                if not fname.lower().endswith(".bws"):
                    continue
                stem = fname[:-4]
                if not PROJECT_ID_RE.fullmatch(stem):
                    continue
                if stem in projects:
                    continue
                bws_path = os.path.join(self.library_dir, fname)
                if os.path.islink(bws_path):
                    continue
                try:
                    cand_real = os.path.realpath(bws_path)
                    if cand_real == lib_real or os.path.commonpath([lib_real, cand_real]) != lib_real:
                        continue
                except (TypeError, ValueError, OSError):
                    continue
                if not os.path.isfile(bws_path):
                    continue
                meta = _inspect_orphan_bws(bws_path)
                if meta is None:
                    continue
                try:
                    st = os.stat(bws_path)
                    mtime = float(st.st_mtime)
                    size_bytes = int(st.st_size)
                except OSError:
                    mtime = time.time()
                    size_bytes = 0
                projects[stem] = {
                    "project_id": stem,
                    "bws_filename": fname,
                    "display_name": meta["display_name"],
                    "custom_name": False,
                    "source_type": meta["source_type"],
                    "resolve_project": meta["resolve_project"],
                    "timeline_name": meta["timeline_name"],
                    "source_files": meta["source_files"],
                    "duration_s": round(float(meta["duration_s"]), 2),
                    "word_count": int(meta["word_count"]),
                    "created_at": mtime,
                    "saved_at": mtime,
                    "saved_at_str": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)),
                    "size_bytes": size_bytes,
                    "pinned": False,
                    "has_source_xml": bool(meta["has_source_xml"]),
                    "has_source_drt": bool(meta["has_source_drt"]),
                    "badwords_version": meta["badwords_version"],
                }
                changes += 1

            if changes > 0:
                self._save_index_unlocked(projects)
        return changes
