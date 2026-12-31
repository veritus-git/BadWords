#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: autosave_manager.py
ROLE: Background Handler
DESCRIPTION:
Manages asynchronous, safe background saving of workspace history.
"""

class AutoSaveManager:
    """Transparent background auto-save with debouncing and non-overlapping worker locking."""

    def __init__(self, engine, saves_dir):
        from PySide6.QtCore import QTimer
        import os
        import threading
        self._engine = engine
        os.makedirs(saves_dir, exist_ok=True)
        self._save_path = os.path.join(saves_dir, "recovery.bws")
        self._meta_path = os.path.join(saves_dir, "recovery_meta.json")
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

    def _is_large_project(self) -> bool:
        import os
        if int(getattr(self, "_last_word_count", 0) or 0) >= int(getattr(self, "_LARGE_PROJECT_WORDS", 4000)):
            return True
        try:
            if os.path.exists(self._save_path) and os.path.getsize(self._save_path) >= int(getattr(self, "_LARGE_PROJECT_BYTES", 40 * 1024 * 1024)):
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

    def schedule(self, data_packet_fn):
        """Schedule an auto-save with trailing debounce and max-wait cap."""
        import time
        if getattr(self, "_stopped", False):
            return
        self._pending_packet_fn = data_packet_fn
        if self._worker_running:
            self._resave_pending = True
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

    def stop(self, wait_timeout_s: float = 0.5) -> None:
        """Stops debounce timer and waits briefly for any in-flight atomic .bws save to finish."""
        import threading
        self._stopped = True
        self._pending_packet_fn = None
        self._resave_pending = False
        self._first_dirty_mono = None
        tmr = getattr(self, "_timer", None)
        if tmr is not None:
            try:
                from shiboken6 import isValid as _is_valid
                tmr_valid = bool(_is_valid(tmr))
            except Exception:
                tmr_valid = True
            if tmr_valid:
                try:
                    if tmr.isActive():
                        tmr.stop()
                except Exception:
                    pass
        th = getattr(self, "_save_thread", None)
        timeout = max(0.0, float(wait_timeout_s))
        if th is not None and th is not threading.current_thread() and th.is_alive():
            try:
                th.join(timeout=timeout)
            except Exception:
                pass
        elif self._worker_running:
            acquired = False
            try:
                acquired = self._save_lock.acquire(timeout=timeout)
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
        self._worker_running = True
        self._resave_pending = False
        th = threading.Thread(target=self._save_worker, args=(packet, bws_extras), daemon=True)
        self._save_thread = th
        if getattr(self, "_stopped", False):
            self._worker_running = False
            self._save_thread = None
            return
        th.start()

    def discard_autosave(self) -> bool:
        """Cancel pending autosave and remove recovery.bws + recovery_meta.json safely."""
        import os
        self._pending_packet_fn = None
        self._resave_pending = False
        self._first_dirty_mono = None
        tmr = getattr(self, "_timer", None)
        if tmr is not None:
            try:
                from shiboken6 import isValid as _is_valid
                tmr_valid = bool(_is_valid(tmr))
            except Exception:
                tmr_valid = True
            if tmr_valid:
                try:
                    if tmr.isActive():
                        tmr.stop()
                except Exception:
                    pass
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

    def _save_worker(self, packet, bws_extras=None):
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

                self._engine.save_bws(
                    self._save_path,
                    packet,
                    audio_path=audio_path,
                    drt_path=bws_extras.get("drt_path"),
                    xml_path=bws_extras.get("xml_path"),
                    assembly_recipe=bws_extras.get("assembly_recipe"),
                    timeline_fingerprint=bws_extras.get("timeline_fingerprint"),
                    media_inventory=bws_extras.get("media_inventory")
                )
                # Write metadata atomically alongside for crash recovery
                t_name = (packet.get("transcription_source") or {}).get("timeline_name", "")
                project_name = derive_project_display_name(packet, default="Untitled Project")
                meta = {
                    "timeline_name": t_name,
                    "project_name": project_name,
                    "resolve_project": self._engine._get_resolve_project_name(),
                    "saved_at": time.time(),
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "badwords_version": config.VERSION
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

