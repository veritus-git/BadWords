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
        self._save_lock = threading.Lock()
        self._worker_running = False
        self._worker_thread = None
        self._resave_pending = False

    def schedule(self, data_packet_fn):
        """Schedule an auto-save. data_packet_fn is called only when save fires."""
        self._pending_packet_fn = data_packet_fn
        if self._worker_running:
            self._resave_pending = True
            return
        if not self._timer.isActive():
            self._timer.start(self._DEBOUNCE_MS)

    def stop(self, wait_timeout_s: float = 0.5) -> None:
        """Stops debounce timer, clears pending save callbacks, and deterministically joins any active save thread."""
        try:
            if getattr(self, "_timer", None) is not None and self._timer.isActive():
                self._timer.stop()
        except Exception:
            pass
        self._pending_packet_fn = None
        self._resave_pending = False
        wt = getattr(self, "_worker_thread", None)
        if wt is not None:
            try:
                if wt.is_alive():
                    wt.join(timeout=max(0.0, float(wait_timeout_s)))
            except Exception:
                pass

    def _do_save(self):
        """Execute auto-save in background thread - invisible to user."""
        if not self._pending_packet_fn:
            return
        if self._worker_running:
            self._resave_pending = True
            return
        try:
            result = self._pending_packet_fn()
            if isinstance(result, tuple) and len(result) == 2:
                packet, bws_extras = result
            else:
                packet, bws_extras = result, {}
        except Exception:
            return
        import threading
        self._worker_running = True
        self._resave_pending = False
        t = threading.Thread(target=self._save_worker, args=(packet, bws_extras), daemon=True)
        self._worker_thread = t
        t.start()

    def _save_worker(self, packet, bws_extras=None):
        import json, time, os, threading
        import config
        with self._save_lock:
            try:
                bws_extras = bws_extras or {}
                # Try to grab audio path if available
                audio_path = bws_extras.get("audio_path")
                if not audio_path:
                    words = packet.get("words_data", [])
                    if words and words[0].get("meta_audio_path"):
                        audio_path = words[0].get("meta_audio_path")

                self._engine.save_bws(
                    self._save_path,
                    packet,
                    audio_path=audio_path,
                    drt_path=bws_extras.get("drt_path"),
                    assembly_recipe=bws_extras.get("assembly_recipe"),
                    timeline_fingerprint=bws_extras.get("timeline_fingerprint"),
                    media_inventory=bws_extras.get("media_inventory")
                )
                # Write metadata atomically alongside for crash recovery
                t_name = (packet.get("transcription_source") or {}).get("timeline_name", "")
                meta = {
                    "timeline_name": t_name,
                    "project_name": t_name,
                    "resolve_project": self._engine._get_resolve_project_name(),
                    "saved_at": time.time(),
                    "timestamp": time.strftime("%H:%M:%S"),
                    "badwords_version": config.VERSION
                }
                tmp_meta = f"{self._meta_path}.{os.getpid()}.tmp"
                with open(tmp_meta, 'w', encoding='utf-8') as f:
                    json.dump(meta, f)
                    f.flush()
                os.replace(tmp_meta, self._meta_path)
            except Exception as e:
                from osdoc import log_error
                log_error(f"AutoSave failed: {e}")
            finally:
                self._worker_running = False
                if getattr(self, "_worker_thread", None) is threading.current_thread():
                    self._worker_thread = None
                if self._resave_pending and self._pending_packet_fn:
                    self._resave_pending = False
                    try:
                        from PySide6.QtCore import QMetaObject, Qt
                        QMetaObject.invokeMethod(self._timer, "start", Qt.QueuedConnection)
                    except Exception:
                        pass

