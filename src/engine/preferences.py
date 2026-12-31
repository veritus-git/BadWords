#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: preferences.py
ROLE: Core Engine
DESCRIPTION:
Management of persistent user preferences.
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

class PreferencesMixin:
    # ==========================================
    # PREFERENCES MANAGEMENT
    def txt(self, key: str, default: str = None, **kwargs) -> str:
        import config
        os_doc = getattr(self, "os_doc", None)
        if os_doc is not None and isinstance(getattr(os_doc, "settings", None), dict):
            lang = os_doc.settings.get("gui_lang", "en")
        else:
            prefs = self.load_preferences() or {}
            lang = prefs.get("gui_lang", "en")
        lang_map = config.TRANS.get(lang) or config.TRANS["en"]
        text = lang_map.get(key)
        if text is None:
            text = config.TRANS["en"].get(key)
        if text is None:
            text = default if default is not None else key
        if kwargs:
            return text.format(**kwargs)
        return text

    def set_live_pref_override(self, key: str, value):
        """Updates an in-memory preference override for zero-latency 60 FPS UI sliders."""
        overrides = getattr(self, "_live_pref_overrides", None)
        if overrides is None:
            overrides = {}
            self._live_pref_overrides = overrides
        overrides[key] = value

    def save_preferences(self, settings_dict):
        """Delegates all preference saving to OSDoctor's smart router.
        Keys are automatically routed to user.json or settings.json.
        """
        overrides = getattr(self, "_live_pref_overrides", None)
        if overrides and isinstance(settings_dict, dict):
            for k, v in settings_dict.items():
                if k in overrides:
                    overrides[k] = v
        self.os_doc.save_all_prefs(settings_dict)

    def load_preferences(self):
        """Delegates all preference loading to OSDoctor's smart router.
        Returns a merged dict of user data + settings.
        """
        prefs = self.os_doc.get_all_prefs()
        overrides = getattr(self, "_live_pref_overrides", None)
        if overrides and isinstance(prefs, dict):
            merged = dict(prefs)
            merged.update(overrides)
            return merged
        return prefs

    def send_telemetry_ping(self, event_name="app_started"):
        """
        Asynchronously sends a telemetry ping to PostHog.
        Only sends with user consent and only once per version.
        """
        try:
            # 1. Check opt-in flag — account for string parsing from JSON
            opt_in = self.os_doc.get_telemetry_pref("telemetry_opt_in")
            if opt_in not in [True, "True", "true", 1, "1"]:
                log_info("Telemetry: Oczekuje na zgode lub zgoda zostala odrzucona.")
                return 
            
            last_ping = self.os_doc.get_telemetry_pref("last_pinged_version")
            current_version = config.VERSION
            
            if last_ping == current_version:
                log_info(f"Telemetry: Ping for version {current_version} already sent. Skipping.")
                return 

            if getattr(self, "_telemetry_pinging", False):
                log_info("Telemetry: Ping attempt already in progress. Skipping duplicate thread.")
                return
                
            self._telemetry_pinging = True
            
            # Global marker allowing identification as "Update" even after full app removal
            _app_clean = getattr(config, "APP_NAME", "badwords").lower().replace(" ", "")
            global_marker = os.path.join(self.os_doc.home_dir, f".{_app_clean}_installed")
            
            if not last_ping:
                if os.path.exists(global_marker):
                    install_type = "Update"
                else:
                    install_type = "New Install"
                    try:
                        with open(global_marker, "w", encoding="utf-8") as f:
                            f.write(current_version)
                    except Exception: pass
            else:
                install_type = "Update"
                try:
                    if not os.path.exists(global_marker):
                        with open(global_marker, "w", encoding="utf-8") as f:
                            f.write(current_version)
                except Exception: pass
                
            uuid_str = self.os_doc.get_telemetry_pref("analytics_uuid") or "unknown"
            allow_geo = self.os_doc.get_telemetry_pref("telemetry_allow_geo")
            machine_id = self.os_doc.get_telemetry_pref("analytics_uuid") or ""
            
            def _ping_thread():
                import ssl
                try:
                    # distinct_id duplicated in properties and at top level for safety (PostHog API requirement)
                    payload = {
                        "api_key": getattr(config, "POSTHOG_API_KEY", ""),
                        "event": event_name,
                        "distinct_id": uuid_str, 
                        "properties": {
                            "distinct_id": uuid_str,
                            "app_name": getattr(config, "APP_NAME", "BadWords"),
                            "$app_name": getattr(config, "APP_NAME", "BadWords"),
                            "version": current_version,
                            "$app_version": current_version,
                            "os": self.os_doc.os_type,
                            "install_type": install_type,
                            "$lib": "urllib_python"
                        }
                    }
                    if not allow_geo:
                        payload["properties"]["$geoip_disable"] = True
                    
                    if machine_id == "762c22f5-0dbe-8238-43d4-31c0d0d33d5a":
                        payload["properties"]["is_dev_env"] = True
                        log_info("Dev environment recognized. Telemetry ping flagged as is_dev_env.")
                    
                    if not payload["api_key"] or "TUTAJ_WKLEISZ" in payload["api_key"]:
                        log_info("Telemetry skip: Default/Empty API Key in config.")
                        return

                    data = json.dumps(payload).encode('utf-8')
                    host = getattr(config, "POSTHOG_HOST", "https://eu.i.posthog.com")
                    url = f"{host.rstrip('/')}/capture/"
                    
                    # Removed User-Agent, added Accept. Prevents blocking by Cloudflare.
                    headers = {
                        'Content-Type': 'application/json',
                        'Accept': '*/*'
                    }
                    req = urllib.request.Request(url, data=data, headers=headers)
                    
                    # OMINIECIE PROBLEMU Z BRAKIEM CERTYFIKATOW SSL W PORTABLE PYTHON
                    try:
                        import certifi
                        ctx = ssl.create_default_context(cafile=certifi.where())
                    except Exception:
                        ctx = ssl.create_default_context()
                    
                    with urllib.request.urlopen(req, timeout=10, context=ctx) as response:
                        if response.getcode() == 200:
                            self.os_doc.set_telemetry_pref("last_pinged_version", current_version)
                            log_info(f"Telemetry ping sent successfully ({install_type} - {current_version}).")
                        else:
                            log_error(f"Telemetry ping failed with HTTP code {response.getcode()}")
                except Exception as e:
                    log_error(f"Telemetry ping HTTP request failed: {e}")
                finally:
                    self._telemetry_pinging = False

            threading.Thread(target=_ping_thread, daemon=True).start()

        except Exception as e:
            self._telemetry_pinging = False
            log_error(f"Telemetry initialization failed: {e}")

    def save_project_state(self, file_path, data_packet):
        from engine.bws_project import atomic_write_json, prepare_project_state_for_save
        try:
            fallback_colors = self._resolve_fallback_auto_cut_colors()
            project_state = prepare_project_state_for_save(
                data_packet,
                version=config.VERSION,
                fallback_auto_cut_colors=fallback_colors,
                strip_audio_path=False,
            )
            atomic_write_json(file_path, project_state, compact=True)
            return True
        except Exception as e:
            log_error(f"Save Project Error: {e}")
            raise e

    def load_project_state(self, file_path):
        from engine.bws_project import normalize_loaded_project_state
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                project_state = json.load(f)

            project_state = normalize_loaded_project_state(project_state)
            words = project_state.get("words_data", [])
            segments = self._reconstruct_segments(words)

            return project_state, segments
        except Exception as e:
            log_error(f"Load Project Error: {e}")
            raise e

    def _reconstruct_segments(self, words_data):
        from engine.bws_project import reconstruct_segments
        return reconstruct_segments(words_data)

    def _resolve_fallback_auto_cut_colors(self):
        try:
            cur_prefs = self.load_preferences() or {}
        except Exception:
            cur_prefs = {}
        if isinstance(cur_prefs.get("auto_cut_colors"), list):
            return list(cur_prefs["auto_cut_colors"])
        return list(getattr(config, "DEFAULT_SETTINGS", {}).get("auto_cut_colors", ["Violet"]))

    def _get_or_build_bws_preview_flac(self, audio_path: str):
        """Returns a cached _bws_preview.flac path for unchanged WAV audio within the session."""
        if not audio_path or not os.path.exists(audio_path):
            return None
        lock = getattr(self, "_bws_flac_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._bws_flac_lock = lock
        with lock:
            try:
                st = os.stat(audio_path)
                sig = (os.path.abspath(audio_path), int(st.st_size), int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))))
            except Exception:
                sig = (os.path.abspath(audio_path), 0, 0)

            cache = getattr(self, "_flac_preview_cache", None)
            if isinstance(cache, dict) and cache.get("sig") == sig:
                cached_path = cache.get("flac_path")
                if cached_path and os.path.exists(cached_path) and os.path.getsize(cached_path) > 0:
                    return cached_path

            # Remove previous stale cached FLAC if switching to a different audio file
            if isinstance(cache, dict):
                old_path = cache.get("flac_path")
                if old_path and old_path != (audio_path.rsplit('.', 1)[0] + '_bws_preview.flac') and os.path.exists(old_path):
                    try:
                        os.remove(old_path)
                    except Exception:
                        pass

            flac_temp_path = audio_path.rsplit('.', 1)[0] + '_bws_preview.flac'
            if not self._convert_wav_to_flac(audio_path, flac_temp_path):
                return None

            os_doc = getattr(self, "os_doc", None)
            if os_doc is not None and hasattr(os_doc, "register_active_temp_path"):
                try:
                    os_doc.register_active_temp_path(flac_temp_path)
                except Exception:
                    pass
            self._flac_preview_cache = {"sig": sig, "flac_path": flac_temp_path}
            return flac_temp_path

    def save_bws(self, file_path, data_packet, audio_path=None, drt_path=None,
                 assembly_recipe=None, timeline_fingerprint=None, media_inventory=None,
                 xml_path=None):
        """
        Save project as .bws archive (ZIP-based).

        Archive structure:
            project.json           - transcript data, chapters, source info
            manifest.json          - archive metadata, fingerprints, file inventory
            audio/source.flac      - source audio converted to FLAC (preview-only)
            timeline/source.drt    - original unedited DaVinci timeline (optional)
            timeline/source.xml    - fallback timeline XML (for Resolve Free 21.1+)
            recipes/assembly_ops.json - FFmpeg recipe to recreate assembled audio
        """
        from engine.bws_project import prepare_project_state_for_save, save_bws_archive

        bws_lock = getattr(self, "_bws_write_lock", None)
        if bws_lock is None:
            bws_lock = threading.Lock()
            self._bws_write_lock = bws_lock

        with bws_lock:
            try:
                # 1. Build optimized project.json without mutating caller dicts
                project_state = prepare_project_state_for_save(
                    data_packet,
                    version=config.VERSION,
                    fallback_auto_cut_colors=self._resolve_fallback_auto_cut_colors(),
                    strip_audio_path=True,
                )

                # 2. Convert WAV -> FLAC (reusing session cache when WAV is unchanged)
                flac_temp_path = self._get_or_build_bws_preview_flac(audio_path)

                # 3. Write ZIP64 archive atomically (tmp -> fsync -> os.replace)
                archive_size = save_bws_archive(
                    file_path,
                    project_state,
                    flac_path=flac_temp_path,
                    drt_path=drt_path,
                    xml_path=xml_path,
                    assembly_recipe=assembly_recipe,
                    timeline_fingerprint=timeline_fingerprint,
                    resolve_project=self._get_resolve_project_name(),
                    media_inventory=media_inventory,
                    badwords_version=config.VERSION,
                )
                log_info(f"save_bws: wrote robust container {file_path} ({archive_size} bytes)")
                return True

            except Exception as e:
                log_error(f"save_bws error: {e}\n{traceback.format_exc()}")
                raise e

    def load_bws(self, file_path):
        """
        Load project from robust .bws archive (or unpacked project folder / .zip file).

        Returns:
            (project_state, segments, bws_extras)
            bws_extras is a dict with:
                - audio_path: str|None - path to extracted FLAC in temp
                - drt_path: str|None - path to extracted DRT in temp
                - xml_path: str|None - path to extracted XML in temp (Resolve 21.1+ Free)
                - assembly_recipe: dict|None - FFmpeg recipe for assembled audio
                - manifest: dict - full manifest
                - media_inventory: list - source file references
                - timeline_fingerprint: str|None - SHA-256 content hash
        """
        from engine.bws_project import load_bws_archive

        try:
            temp_dir = self.os_doc.get_temp_folder()
            register_fn = getattr(self.os_doc, "register_active_temp_path", None)
            project_state, segments, bws_extras = load_bws_archive(
                file_path,
                temp_dir,
                register_temp_fn=register_fn if callable(register_fn) else None,
            )

            log_info(f"load_bws: successfully loaded from {file_path} "
                     f"(audio={'yes' if bws_extras['audio_path'] else 'no'}, "
                     f"drt={'yes' if bws_extras['drt_path'] else 'no'}, "
                     f"xml={'yes' if bws_extras['xml_path'] else 'no'}, "
                     f"recipe={'yes' if bws_extras['assembly_recipe'] else 'no'})")

            return project_state, segments, bws_extras

        except Exception as e:
            log_error(f"load_bws error: {e}\n{traceback.format_exc()}")
            raise e

