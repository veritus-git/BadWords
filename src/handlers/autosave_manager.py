#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: autosave_manager.py
ROLE: Background Handler
DESCRIPTION:
Manages asynchronous, safe background saving of workspace history and
multi-project library slots (Note #031 Stage 1).
"""

from typing import Optional


class AutoSaveManager:
    """Transparent background auto-save with debouncing and non-overlapping worker locking."""

    def __init__(self, engine, saves_dir, *, project_library=None, get_max_projects_fn=None):
        from PySide6.QtCore import QTimer
        import os
        import threading
        self._engine = engine
        os.makedirs(saves_dir, exist_ok=True)
        self._save_path = os.path.join(saves_dir, "recovery.bws")
        self._meta_path = os.path.join(saves_dir, "recovery_meta.json")
        self._project_library = project_library
        self._get_max_projects_fn = get_max_projects_fn
        self._active_project_id: Optional[str] = None
        self._id_lock = threading.RLock()
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._do_save)
        self._pending_packet_fn = None
        self._DEBOUNCE_MS = 3000
        self._MAX_WAIT_MS = 15000
        self._LARGE_PROJECT_BYTES = 40 * 1024 * 1024
        self._LARGE_PROJECT_WORDS = 4000
        self._LARGE_DEBOUNCE_MS = 10000
        self._LARGE_MAX_WAIT_MS = 45000
        self._last_word_count = 0
        self._first_dirty_mono = None
        self._save_lock = threading.Lock()
        self._worker_running = False
        self._resave_pending = False
        self._stopped = False
        self._save_thread = None

    def get_active_project_id(self) -> Optional[str]:
        """Return the currently bound library project ID, or None."""
        with self._id_lock:
            return self._active_project_id

    def set_active_project_id(self, project_id: Optional[str]) -> None:
        """Bind autosave writes to an existing validated library project ID (or None)."""
        with self._id_lock:
            if project_id is None or project_id == "":
                self._active_project_id = None
                return
            from engine.project_library import validate_project_id
            self._active_project_id = validate_project_id(str(project_id))

    def begin_new_project(self, project_id: Optional[str] = None) -> str:
        """Start a fresh library project slot and return its validated ID (or '' if no library)."""
        lib = getattr(self, "_project_library", None)
        with self._id_lock:
            if project_id is not None and str(project_id).strip():
                from engine.project_library import validate_project_id
                pid = validate_project_id(str(project_id).strip())
                self._active_project_id = pid
                return pid
            if lib is None:
                self._active_project_id = None
                return ""
            pid = lib.generate_project_id()
            self._active_project_id = pid
            return pid

    def _resolve_max_projects(self) -> int:
        fn = getattr(self, "_get_max_projects_fn", None)
        if callable(fn):
            try:
                raw = fn()
                if isinstance(raw, bool):
                    return 20
                return max(0, int(raw))
            except Exception:
                return 20
        return 20

    def _is_large_project(self) -> bool:
        import os
        if int(getattr(self, "_last_word_count", 0) or 0) >= int(getattr(self, "_LARGE_PROJECT_WORDS", 4000)):
            return True
        check_path = self._save_path
        lib = getattr(self, "_project_library", None)
        if lib is not None:
            pid = self.get_active_project_id()
            if pid:
                try:
                    check_path = lib.get_bws_path(pid)
                except ValueError:
                    check_path = self._save_path
        try:
            if check_path and os.path.exists(check_path) and os.path.getsize(check_path) >= int(getattr(self, "_LARGE_PROJECT_BYTES", 40 * 1024 * 1024)):
                return True
        except Exception:
            pass
        return False

    def _effective_timings(self):
        base_debounce = int(getattr(self, "_DEBOUNCE_MS", 3000))
        base_max_wait = int(getattr(self, "_MAX_WAIT_MS", 15000))
        # Preserve custom test overrides while adapting default timings for huge projects
        if base_debounce == 3000 and base_max_wait == 15000 and self._is_large_project():
            return int(getattr(self, "_LARGE_DEBOUNCE_MS", 10000)), int(getattr(self, "_LARGE_MAX_WAIT_MS", 45000))
        return base_debounce, base_max_wait

    def _stop_timer_safe(self) -> bool:
        """Stop debounce timer safely; returns True iff it was active."""
        tmr = getattr(self, "_timer", None)
        if tmr is None:
            return False
        try:
            from shiboken6 import isValid as _is_valid
            tmr_valid = bool(_is_valid(tmr))
        except Exception:
            tmr_valid = True
        if not tmr_valid:
            return False
        try:
            was_active = bool(tmr.isActive())
            if was_active:
                tmr.stop()
            return was_active
        except Exception:
            return False

    def schedule(self, data_packet_fn, *, immediate: bool = False):
        """Schedule an auto-save with trailing debounce and max-wait cap (or run right away when immediate=True)."""
        import time
        if getattr(self, "_stopped", False):
            return
        self._pending_packet_fn = data_packet_fn
        if self._worker_running:
            self._resave_pending = True
            return
        if immediate:
            self._stop_timer_safe()
            self._first_dirty_mono = None
            self._do_save()
            return
        now = time.monotonic()
        if self._first_dirty_mono is None:
            self._first_dirty_mono = now
        elapsed_ms = (now - self._first_dirty_mono) * 1000.0
        debounce_ms, max_wait_ms = self._effective_timings()
        remaining_ms = max_wait_ms - elapsed_ms
        if remaining_ms <= 0:
            self._timer.stop()
            self._first_dirty_mono = None
            self._do_save()
            return
        delay_ms = int(min(debounce_ms, remaining_ms))
        self._timer.start(max(1, delay_ms))

    def has_pending_save(self) -> bool:
        """Return True when a debounce save timer, queued resave, or active worker exists."""
        if getattr(self, "_resave_pending", False) or getattr(self, "_worker_running", False):
            return True
        if getattr(self, "_first_dirty_mono", None) is not None and getattr(self, "_pending_packet_fn", None) is not None:
            return True
        tmr = getattr(self, "_timer", None)
        if tmr is not None:
            try:
                from shiboken6 import isValid as _is_valid
                if bool(_is_valid(tmr)) and bool(tmr.isActive()):
                    return True
            except Exception:
                pass
        return False

    def stop(self, wait_timeout_s: float = 0.5, *, flush_pending: bool = False) -> None:
        """
        Stops debounce timer and waits briefly for any in-flight atomic .bws save to finish.
        When flush_pending=True, performs one final save before joining if edits were pending.
        """
        import threading
        import time

        timeout = max(0.0, float(wait_timeout_s))
        deadline = time.monotonic() + timeout
        was_active = self._stop_timer_safe()
        pending_fn = self._pending_packet_fn
        should_flush = bool(
            flush_pending
            and not getattr(self, "_stopped", False)
            and pending_fn is not None
            and (was_active or self._resave_pending or self._first_dirty_mono is not None)
        )

        self._pending_packet_fn = None
        self._resave_pending = False
        self._first_dirty_mono = None

        if not should_flush:
            self._stopped = True
            self._join_inflight(deadline)
            return

        # Wait briefly for any currently running worker so final flush sees the latest state
        self._join_inflight(deadline)
        if getattr(self, "_stopped", False):
            return

        try:
            result = pending_fn()
            if isinstance(result, tuple) and len(result) == 2:
                packet, bws_extras = result
            else:
                packet, bws_extras = result, {}
            pid_snap = self.get_active_project_id()
            self._worker_running = True
            th = threading.Thread(
                target=self._save_worker,
                args=(packet, bws_extras, pid_snap),
                daemon=True,
            )
            self._save_thread = th
            th.start()
            self._join_inflight(deadline)
        except Exception:
            self._worker_running = False
        finally:
            self._stopped = True

    def _join_inflight(self, deadline: float) -> None:
        import threading
        import time
        remaining = max(0.0, deadline - time.monotonic())
        th = getattr(self, "_save_thread", None)
        if th is not None and th is not threading.current_thread() and th.is_alive():
            try:
                th.join(timeout=remaining)
            except Exception:
                pass
        elif self._worker_running:
            acquired = False
            try:
                acquired = self._save_lock.acquire(timeout=remaining)
            except Exception:
                acquired = False
            finally:
                if acquired:
                    try:
                        self._save_lock.release()
                    except Exception:
                        pass

    def _do_save(self):
        """Execute auto-save in background thread - invisible to user."""
        if getattr(self, "_stopped", False) or not self._pending_packet_fn:
            return
        if self._worker_running:
            self._resave_pending = True
            return
        self._first_dirty_mono = None
        try:
            result = self._pending_packet_fn()
            if isinstance(result, tuple) and len(result) == 2:
                packet, bws_extras = result
            else:
                packet, bws_extras = result, {}
            try:
                words_list = packet.get("words_data", []) if isinstance(packet, dict) else []
                self._last_word_count = len(words_list) if words_list is not None else 0
                eff_debounce, _ = self._effective_timings()
                self._timer.setInterval(max(1, int(eff_debounce)))
            except Exception:
                pass
        except Exception:
            return
        import threading
        if getattr(self, "_stopped", False):
            return
        pid_snap = self.get_active_project_id()
        if getattr(self, "_project_library", None) is not None and not pid_snap:
            pid_snap = self.begin_new_project()
        self._worker_running = True
        self._resave_pending = False
        th = threading.Thread(target=self._save_worker, args=(packet, bws_extras, pid_snap), daemon=True)
        self._save_thread = th
        if getattr(self, "_stopped", False):
            self._worker_running = False
            self._save_thread = None
            return
        th.start()

    def discard_autosave(self) -> bool:
        """Cancel pending autosave and remove legacy recovery.bws + recovery_meta.json safely (never deletes library projects)."""
        import os
        self._pending_packet_fn = None
        self._resave_pending = False
        self._first_dirty_mono = None
        self._stop_timer_safe()
        with self._save_lock:
            for p in (self._save_path, self._meta_path):
                try:
                    if p and os.path.exists(p):
                        os.remove(p)
                except Exception:
                    pass
        return True

    def has_valid_recovery(self) -> bool:
        """Return True iff autosave dir currently holds a valid recoverable crash session."""
        import os
        from engine.bws_project import inspect_recovery_candidate
        return bool(inspect_recovery_candidate(os.path.dirname(self._save_path)))

    def _save_worker(self, packet, bws_extras=None, project_id_override=None):
        import os
        import time
        import config
        from engine.bws_project import atomic_write_json, derive_project_display_name
        with self._save_lock:
            try:
                if getattr(self, "_stopped", False):
                    return
                bws_extras = bws_extras or {}
                # Try to grab audio path if available
                audio_path = bws_extras.get("audio_path")
                if not audio_path:
                    words = packet.get("words_data", [])
                    if words and isinstance(words[0], dict) and words[0].get("meta_audio_path"):
                        audio_path = words[0].get("meta_audio_path")

                lib = getattr(self, "_project_library", None)
                xml_path = bws_extras.get("xml_path")
                drt_path = bws_extras.get("drt_path")
                resolve_proj = self._engine._get_resolve_project_name()

                if lib is not None:
                    pid = project_id_override or self.get_active_project_id()
                    if not pid:
                        pid = self.begin_new_project()
                    target_path = lib.get_bws_path(pid)
                    save_ok = self._engine.save_bws(
                        target_path,
                        packet,
                        audio_path=audio_path,
                        drt_path=drt_path,
                        xml_path=xml_path,
                        assembly_recipe=bws_extras.get("assembly_recipe"),
                        timeline_fingerprint=bws_extras.get("timeline_fingerprint"),
                        media_inventory=bws_extras.get("media_inventory"),
                    )
                    if save_ok is False:
                        return

                    max_projects = self._resolve_max_projects()
                    entry = lib.register_or_update_project(
                        pid,
                        target_path,
                        packet,
                        resolve_project=resolve_proj,
                        has_source_xml=bool(xml_path and os.path.exists(xml_path)),
                        has_source_drt=bool(drt_path and os.path.exists(drt_path)),
                        badwords_version=config.VERSION,
                        max_projects=max_projects,
                    )
                    t_name = (packet.get("transcription_source") or {}).get("timeline_name", "")
                    meta = {
                        "project_id": pid,
                        "bws_path": target_path,
                        "timeline_name": t_name,
                        "project_name": entry.get("display_name") or derive_project_display_name(packet, default="Untitled Project"),
                        "resolve_project": resolve_proj,
                        "saved_at": entry.get("saved_at") or time.time(),
                        "timestamp": entry.get("saved_at_str") or time.strftime("%Y-%m-%d %H:%M:%S"),
                        "badwords_version": config.VERSION,
                    }
                    atomic_write_json(self._meta_path, meta, compact=False)
                else:
                    self._engine.save_bws(
                        self._save_path,
                        packet,
                        audio_path=audio_path,
                        drt_path=drt_path,
                        xml_path=xml_path,
                        assembly_recipe=bws_extras.get("assembly_recipe"),
                        timeline_fingerprint=bws_extras.get("timeline_fingerprint"),
                        media_inventory=bws_extras.get("media_inventory"),
                    )
                    # Write metadata atomically alongside for crash recovery
                    t_name = (packet.get("transcription_source") or {}).get("timeline_name", "")
                    project_name = derive_project_display_name(packet, default="Untitled Project")
                    meta = {
                        "timeline_name": t_name,
                        "project_name": project_name,
                        "resolve_project": resolve_proj,
                        "saved_at": time.time(),
                        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "badwords_version": config.VERSION,
                    }
                    atomic_write_json(self._meta_path, meta, compact=False)
            except Exception as e:
                from osdoc import log_error
                log_error(f"AutoSave failed: {e}")
            finally:
                self._worker_running = False
                if (
                    not getattr(self, "_stopped", False)
                    and self._resave_pending
                    and self._pending_packet_fn
                ):
                    self._resave_pending = False
                    tmr = getattr(self, "_timer", None)
                    if tmr is not None:
                        try:
                            from shiboken6 import isValid as _is_valid
                            tmr_valid = bool(_is_valid(tmr))
                        except Exception:
                            tmr_valid = True
                        if tmr_valid:
                            try:
                                from PySide6.QtCore import QMetaObject, Qt
                                QMetaObject.invokeMethod(tmr, "start", Qt.QueuedConnection)
                            except Exception:
                                pass
