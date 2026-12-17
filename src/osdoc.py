#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: osdoc.py
ROLE: Core Module
DESCRIPTION:
File management and project document structure system.
"""

import os
import sys
import re
import time
import platform
import shutil
import logging
import subprocess
import tempfile
import uuid
import json
import hashlib
import ctypes

from config.runtime_data import (
    DEFAULT_TEMP_MAX_AGE_SECONDS,
    SessionTempManager,
    atomic_write_json,
    detect_dev_mode,
    extract_mas_container_data_dir,
    get_macos_app_store_resolve_dirs,
    get_mas_exchange_temp_dir,
    get_user_profile_data_dir,
    has_macos_standard_resolve,
    is_dir_writable,
    is_macos_mas_resolve_installed,
    is_stream_redirected_to_file,
    load_json_with_recovery,
    migrate_stray_src_files_to_dev_workspace,
    trim_log_file_if_needed,
)

_ACTIVE_OS_DOC = None
_STDOUT_IS_LOG_FILE = False
_STDERR_IS_LOG_FILE = False

# ==========================================
# 0. WINDOWS SUBPROCESS SAFETY HOOK
# ==========================================
# Guarantees that ANY subprocess invoked anywhere in Python on Windows
# NEVER creates a visible console window (conhost.exe).
# INVARIANT: Single idempotent hook installed once when osdoc is imported.
if sys.platform == "win32" or os.name == "nt":
    try:
        if not getattr(subprocess.Popen.__init__, "_bw_hidden", False):
            _orig_popen_init = subprocess.Popen.__init__

            def _safe_popen_init(self, *args, **kwargs):
                kwargs["creationflags"] = kwargs.get("creationflags", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                si = kwargs.get("startupinfo")
                if si is None:
                    si = subprocess.STARTUPINFO()
                si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
                si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
                kwargs["startupinfo"] = si
                if "stdin" not in kwargs or kwargs["stdin"] is None:
                    kwargs["stdin"] = subprocess.DEVNULL
                return _orig_popen_init(self, *args, **kwargs)

            _safe_popen_init._bw_hidden = True
            subprocess.Popen.__init__ = _safe_popen_init
    except Exception:
        pass


def get_subprocess_kwargs() -> dict:
    """Module-level helper returning cross-platform hidden subprocess flags."""
    if sys.platform == "win32" or os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        cf = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        return {"startupinfo": si, "creationflags": cf, "stdin": subprocess.DEVNULL}
    return {}


# ==========================================
# 1. LOGGING & STREAM PROXY
# ==========================================

class ResolveStreamProxy:
    """
    Captures stdout/stderr streams so error messages
    go both to the DaVinci console and the log file.
    # INVARIANT: When stdout/stderr is already redirected to badwords_debug.log by the native launcher,
    suppress_stream_echo prevents writing every line a second time to the same file.
    """
    def __init__(self, stream, log_func, suppress_stream_echo: bool = False):
        self.stream = stream
        self.log_func = log_func
        self.suppress_stream_echo = bool(suppress_stream_echo)
        self._buffer = ""
    
    def write(self, data):
        try:
            self._buffer += data
            if "\n" in self._buffer:
                lines = self._buffer.split("\n")
                self._buffer = lines.pop()
                for line in lines:
                    txt = line.rstrip("\r\n")
                    if (
                        txt
                        and not txt.startswith("[INFO]")
                        and not txt.startswith("[WARN]")
                        and not txt.startswith("[ERROR]")
                        and "[STDOUT/ERR]" not in txt
                    ):
                        self.log_func(f"[STDOUT/ERR] {txt}")
            if not self.suppress_stream_echo and self.stream is not None:
                self.stream.write(data)
        except Exception:
            pass  # StreamProxy: intentional silencing of logging errors
    
    def flush(self):
        try:
            if self._buffer:
                txt = self._buffer.rstrip("\r\n")
                if (
                    txt
                    and not txt.startswith("[INFO]")
                    and not txt.startswith("[WARN]")
                    and not txt.startswith("[ERROR]")
                    and "[STDOUT/ERR]" not in txt
                ):
                    self.log_func(f"[STDOUT/ERR] {txt}")
                self._buffer = ""
            if not self.suppress_stream_echo and hasattr(self.stream, 'flush'):
                self.stream.flush()
        except Exception:
            pass  # StreamProxy: flush may not be supported by all streams
    
    def __getattr__(self, attr):
        return getattr(self.stream, attr)

def log_info(msg):
    logging.info(msg)
    if _STDOUT_IS_LOG_FILE:
        return
    try:
        print(f"[INFO] {msg}")
        sys.stdout.flush()
    except Exception:
        pass  # log_info: silence console print errors only (file logging succeeded)

def log_error(msg):
    logging.error(msg)
    if _STDERR_IS_LOG_FILE:
        return
    try:
        if sys.__stderr__ is not None:
            print(f"[ERROR] {msg}", file=sys.__stderr__)
            sys.__stderr__.flush()
    except Exception:
        pass  # log_error: silence console print errors only (file logging succeeded)

def log_warn(msg):
    logging.warning(msg)
    if _STDOUT_IS_LOG_FILE:
        return
    try:
        print(f"[WARN] {msg}")
        sys.stdout.flush()
    except Exception:
        pass

# Backwards-compatible alias for callers importing log_warning from osdoc
log_warning = log_warn


def load_preferences() -> dict:
    """
    Module-level helper returning merged user & application preferences.
    Uses the active OSDoctor instance when initialized, or reads safely from disk.
    """
    if _ACTIVE_OS_DOC is not None:
        try:
            return _ACTIVE_OS_DOC.get_all_prefs()
        except Exception:
            pass
    try:
        import config as _cfg
        merged = dict(_cfg.DEFAULT_USER_DATA)
        merged.update(_cfg.DEFAULT_SETTINGS)
        inst_dir = os.path.dirname(os.path.abspath(__file__))
        is_dev, repo_root = detect_dev_mode(inst_dir)
        data_dir = os.path.join(repo_root, ".dev_workspace") if is_dev else inst_dir
        for fn in ("user.json", "settings.json"):
            fp = os.path.join(data_dir, fn)
            if os.path.isfile(fp):
                with open(fp, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    merged.update(d)
        for legacy_key in ("snap_max", "mouse_rmb_mode"):
            merged.pop(legacy_key, None)
        return merged
    except Exception:
        return {}


def _get_extra_unix_bin_dirs(os_type: str = None) -> list:
    """Standard user/package-manager binary directories not always present in GUI PATH (e.g. macOS Finder/Dock)."""
    sys_name = os_type or platform.system()
    if sys_name == "Darwin":
        return [
            os.path.expanduser("~/.local/bin"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/opt/local/bin",
        ]
    if sys_name == "Linux":
        return [
            os.path.expanduser("~/.local/bin"),
            "/usr/local/bin",
            "/usr/bin",
        ]
    return []


def get_ffmpeg_cmd():
    """Module-level helper returning the resolved FFmpeg binary path, or None."""
    if _ACTIVE_OS_DOC is not None and hasattr(_ACTIVE_OS_DOC, "get_ffmpeg_cmd"):
        try:
            cmd = _ACTIVE_OS_DOC.get_ffmpeg_cmd()
            if isinstance(cmd, str) and cmd:
                return cmd
            return None
        except Exception:
            pass
    exe_ext = ".exe" if os.name == "nt" else ""
    inst_dir = os.path.dirname(os.path.abspath(__file__))
    local_bin = os.path.join(inst_dir, "bin", f"ffmpeg{exe_ext}")
    if os.path.isfile(local_bin):
        return local_bin
    for d in _get_extra_unix_bin_dirs():
        cand = os.path.join(d, f"ffmpeg{exe_ext}")
        if os.path.isfile(cand):
            return cand
    return shutil.which("ffmpeg")


def get_ffprobe_cmd():
    """Module-level helper returning the resolved FFprobe binary path, or None."""
    if _ACTIVE_OS_DOC is not None and hasattr(_ACTIVE_OS_DOC, "get_ffprobe_cmd"):
        try:
            cmd = _ACTIVE_OS_DOC.get_ffprobe_cmd()
            if isinstance(cmd, str) and cmd:
                return cmd
            return None
        except Exception:
            pass
    exe_ext = ".exe" if os.name == "nt" else ""
    inst_dir = os.path.dirname(os.path.abspath(__file__))
    local_bin = os.path.join(inst_dir, "bin", f"ffprobe{exe_ext}")
    if os.path.isfile(local_bin):
        return local_bin
    ff_cmd = get_ffmpeg_cmd()
    if ff_cmd and os.path.isabs(ff_cmd):
        sib = os.path.join(os.path.dirname(ff_cmd), f"ffprobe{exe_ext}")
        if os.path.isfile(sib):
            return sib
    for d in _get_extra_unix_bin_dirs():
        cand = os.path.join(d, f"ffprobe{exe_ext}")
        if os.path.isfile(cand):
            return cand
    return shutil.which("ffprobe")


def get_resolve_exchange_temp_dir(os_doc, resolve_handler=None) -> str:
    """
    MagicMock-safe helper returning a DaVinci Resolve-accessible temp folder.
    Routes to the Mac App Store container (`.../Data/Library/Application Support/BadWords/temp`)
    when MAS Resolve sandbox is active; otherwise delegates to `os_doc.get_temp_folder()`.
    """
    bc = getattr(resolve_handler, "bridge_client", None) if resolve_handler is not None else None
    if bc is not None and hasattr(bc, "get_active_mas_temp_dir"):
        try:
            mas_dir = bc.get_active_mas_temp_dir()
            if isinstance(mas_dir, str) and mas_dir:
                os.makedirs(mas_dir, exist_ok=True)
                return mas_dir
        except Exception:
            pass
    if os_doc is not None and hasattr(os_doc, "get_resolve_temp_folder"):
        try:
            cand = os_doc.get_resolve_temp_folder(resolve_handler=resolve_handler)
            if isinstance(cand, str) and cand:
                return cand
        except Exception:
            pass
    if os_doc is not None and hasattr(os_doc, "get_temp_folder"):
        return os_doc.get_temp_folder()
    return tempfile.gettempdir()

# ==========================================
# 2. OS DOCTOR CLASS
# ==========================================

def detect_dev_mode(install_dir: str) -> tuple:
    """
    Detects if running in a development workspace (e.g. Git repository checkout).
    Returns: (is_dev: bool, repo_root: str)
    """
    if os.environ.get("BADWORDS_FORCE_INSTALLED") == "1":
        return False, ""
    if os.environ.get("BADWORDS_DEV") == "1":
        cur = os.path.abspath(install_dir)
        parent = os.path.dirname(cur)
        root = parent if os.path.basename(cur) == "src" else cur
        return True, root

    cur = os.path.abspath(install_dir)
    parent = os.path.dirname(cur)
    # 1. If install_dir is 'src' and parent has .git
    if os.path.basename(cur) == "src" and os.path.exists(os.path.join(parent, ".git")):
        return True, parent
    # 2. If install_dir itself has .git
    if os.path.exists(os.path.join(cur, ".git")):
        return True, cur
    # 3. If parent has .git
    if os.path.exists(os.path.join(parent, ".git")):
        return True, parent
    return False, ""


class OSDoctor:
    def __init__(self):
        """
        Initializes the system doctor.
        Now forces paths to be relative to the installation folder (Self-Contained).
        """
        global _ACTIVE_OS_DOC
        self.os_type = platform.system()
        self.is_mac = (self.os_type == "Darwin")
        self.is_win = (self.os_type == "Windows")
        self.is_linux = (self.os_type == "Linux")
        
        self.home_dir = os.path.expanduser("~")
        
        # --- SELF-CONTAINED PATH LOGIC ---
        # Instead of using system APPDATA, we use the directory where this script resides.
        self.install_dir = os.path.dirname(os.path.abspath(__file__))
        
        # --- DEV WORKSPACE VS INSTALLED ENVIRONMENT ISOLATION ---
        self.is_dev, self.repo_root = self._detect_dev_mode()

        if self.is_dev:
            # Development Mode: isolate all runtime data into repo-level .dev_workspace
            self.dev_data_dir = os.path.join(self.repo_root, ".dev_workspace")
            try:
                os.makedirs(self.dev_data_dir, exist_ok=True)
            except Exception as e:
                print(f"[WARN] Failed to create dev workspace directory: {e}")
            self.app_data_dir = self.dev_data_dir
            migrate_stray_src_files_to_dev_workspace(self.install_dir, self.dev_data_dir)
        else:
            # Installed Mode: Self-Contained next to installation files
            self.dev_data_dir = ""
            self.app_data_dir = self.install_dir
        
        # Fallback check: if app_data_dir is read-only (e.g. C:\Program Files),
        # prefer persistent per-user OS profile data dir before volatile OS temp dir.
        if not is_dir_writable(self.app_data_dir):
            profile_fallback = get_user_profile_data_dir(self.os_type, self.home_dir)
            if is_dir_writable(profile_fallback):
                self.app_data_dir = profile_fallback
            else:
                self.app_data_dir = os.path.join(tempfile.gettempdir(), "BadWords_Fallback")
                try:
                    os.makedirs(self.app_data_dir, exist_ok=True)
                except Exception as e:
                    print(f"[ERROR] OSDoctor: cannot create fallback AppData directory: {e}")

        # Define internal structure paths
        self.bin_dir = os.path.join(self.install_dir, "bin")
        self.log_file = os.path.join(self.app_data_dir, "badwords_debug.log")
        # Split config: user identity/consent -> user.json, app prefs -> settings.json
        self.user_file     = os.path.join(self.app_data_dir, 'user.json')
        self.settings_file = os.path.join(self.app_data_dir, 'settings.json')
        # Legacy path for one-time migration
        self.legacy_pref_file = os.path.join(self.app_data_dir, 'pref.json')
        self.saves_dir = os.path.join(self.app_data_dir, "saves")

        # Init Temp & Session Protection
        self.temp_dir = self._init_smart_temp_dir()
        self._temp_manager = SessionTempManager(self.temp_dir)
        
        # Init Logging (includes 5 MB startup log trimming and stream redirect detection)
        self._setup_logging()
        self._log_system_info()

        # Startup sweep of stale temp files (>24h) from previous closed/crashed sessions
        self.cleanup_temp(max_age_seconds=DEFAULT_TEMP_MAX_AGE_SECONDS, close_session=False)

        # CUDA DLL paths are registered lazily off the splash thread in log_hardware_info()
        # and only when an NVIDIA GPU with driver >= 525 is actually present (#007).
        self._startup_nvidia_ok = None
        
        # --- MIGRATE LEGACY CONFIG (pref.json -> user.json + settings.json) ---
        self._migrate_legacy_config()
        
        # --- LOAD CONFIG INTO MEMORY (deep-merge with defaults) ---
        self.user_data = self.load_user_data()
        self.settings  = self.load_settings()
        
        # --- ENSURE TELEMETRY UUID IS GENERATED ---
        self._ensure_telemetry_prefs()
        _ACTIVE_OS_DOC = self

    def _detect_dev_mode(self) -> tuple:
        """
        Detects if running in a development workspace (e.g. Git repository checkout).
        Returns: (is_dev: bool, repo_root: str)
        """
        return detect_dev_mode(self.install_dir)

    def _get_machine_id(self):
        """Retrieves stable, unique OS installation machine ID (Win/Lin/Mac)."""
        try:
            if self.is_win:
                # Windows: Stable MachineGuid from Registry
                import winreg
                registry = winreg.HKEY_LOCAL_MACHINE
                address = r"SOFTWARE\Microsoft\Cryptography"
                key = winreg.OpenKey(registry, address, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
                value, _ = winreg.QueryValueEx(key, "MachineGuid")
                winreg.CloseKey(key)
                return str(value)
            
            elif self.is_linux:
                # Linux: Systemd machine-id
                with open("/etc/machine-id", "r") as f:
                    return f.read().strip()
            
            elif self.os_type == "Darwin": 
                # macOS: Native IOPlatformUUID from Apple hardware registry (ioreg)
                # Does not trigger privacy prompts unlike MAC address
                result = subprocess.run(
                    ['ioreg', '-rd1', '-c', 'IOPlatformExpertDevice'], 
                    capture_output=True, text=True, encoding="utf-8", errors="replace"
                )
                for line in result.stdout.split('\n'):
                    if 'IOPlatformUUID' in line:
                        parts = line.split('=')
                        if len(parts) == 2:
                            return parts[1].strip().strip('"')
                return "mac_fallback_" + str(uuid.getnode())
                
            else:
                return str(uuid.getnode())
        except Exception:
            return "unknown_" + str(uuid.getnode())

    def is_legacy_updater_migration(self) -> bool:
        """Check if this is an upgrade that occurred via legacy 3.x updater.py,
        meaning native launchers, desktop integration, or the new installer are missing.
        Returns False if installed via the new installer or marker exists."""
        dirs_to_check = [self.install_dir, os.path.dirname(self.install_dir)]
        for d in dirs_to_check:
            marker = os.path.join(d, '.v4_migration_notified')
            if os.path.isfile(marker):
                return False

        # Check if the new installer or native desktop launchers exist
        for d in dirs_to_check:
            if self.is_win:
                has_launcher = os.path.isfile(os.path.join(d, 'BadWords.exe'))
                has_installer = os.path.isfile(os.path.join(d, 'uninstall.exe'))
            elif getattr(self, 'is_mac', False) or self.os_type == 'Darwin':
                has_launcher = os.path.isdir(os.path.join(d, 'BadWords.app'))
                has_installer = os.path.isfile(os.path.join(d, 'badwords-installer'))
            else:
                has_launcher = os.path.isfile(os.path.join(d, 'BadWords'))
                has_installer = os.path.isfile(os.path.join(d, 'badwords-installer'))

            if has_launcher or has_installer:
                return False

        return True

    # ==========================
    # CONFIG MIGRATION & LOADERS
    # ==========================

    def _migrate_legacy_config(self):
        """One-time migration: splits legacy pref.json into user.json + settings.json.
        Routes every key dynamically: user identity keys go to user.json, all others to settings.json.
        """
        if not os.path.exists(self.legacy_pref_file):
            return

        try:
            with open(self.legacy_pref_file, 'r', encoding='utf-8') as f:
                legacy = json.load(f)
        except Exception as e:
            log_error(f"Migration: could not read pref.json: {e}")
            return

        import config as _cfg

        user_data = dict(_cfg.DEFAULT_USER_DATA)
        settings  = dict(_cfg.DEFAULT_SETTINGS)

        # Map the one legacy key name that differs from the new schema
        legacy_key_alias = {
            "analytics_uuid":    "uuid",
            "telemetry_allow_geo": "telemetry_geo",
        }

        # Dynamically route every key from the old flat pref.json
        for key, value in legacy.items():
            resolved = legacy_key_alias.get(key, key)
            if resolved in _cfg.DEFAULT_USER_DATA:
                user_data[resolved] = value
            else:
                # Everything else (layout prefs, offsets, model choices, etc.) → settings
                settings[resolved] = value

        # Upgrading from 3.x requires a one-time milestone notice ONLY if updated via legacy updater
        if self.is_legacy_updater_migration():
            settings['v4_migration_notified'] = False
        else:
            settings['v4_migration_notified'] = True

        # --- Save both new files atomically ---
        try:
            atomic_write_json(self.user_file, user_data)
            atomic_write_json(self.settings_file, settings)
        except Exception as e:
            log_error(f"Migration: failed to write new config files: {e}")
            return

        # --- Safely delete the legacy file ---
        try:
            os.remove(self.legacy_pref_file)
        except Exception as e:
            log_error(f"Migration: could not remove pref.json: {e}")

        log_info("Config migrated: pref.json -> user.json + settings.json")

    def load_user_data(self) -> dict:
        """Loads user.json with self-healing deep-merge against DEFAULT_USER_DATA and corrupt .bak recovery."""
        import config as _cfg
        defaults = dict(_cfg.DEFAULT_USER_DATA)

        loaded, was_corrupt = load_json_with_recovery(
            self.user_file, defaults, log_err_fn=log_error, log_info_fn=log_info
        )

        # Deep-merge: add any keys that were introduced in a new version
        needs_save = was_corrupt
        for key, default_val in defaults.items():
            if key not in loaded:
                loaded[key] = default_val
                needs_save = True

        if needs_save:
            try:
                atomic_write_json(self.user_file, loaded)
                log_info("load_user_data: self-healed missing keys in user.json")
            except Exception as e:
                log_error(f"load_user_data: could not persist self-heal: {e}")

        return loaded

    def load_settings(self) -> dict:
        """Loads settings.json with self-healing deep-merge against DEFAULT_SETTINGS and corrupt .bak recovery."""
        import config as _cfg
        defaults = dict(_cfg.DEFAULT_SETTINGS)

        loaded, was_corrupt = load_json_with_recovery(
            self.settings_file, defaults, log_err_fn=log_error, log_info_fn=log_info
        )

        # Force migration for AI parameters for versions < 3.1.0
        current_version = getattr(_cfg, "VERSION", "3.1.0")
        saved_version = loaded.get("settings_version", "0.0.0")
        
        def version_tuple(v):
            try:
                clean_v = ''.join(c if c.isdigit() or c == '.' else '' for c in v)
                return tuple(map(int, (clean_v.split(".") + ["0", "0"])[:3]))
            except Exception:
                return (0, 0, 0)
                
        needs_save = was_corrupt
        
        if loaded and not was_corrupt and version_tuple(saved_version) < version_tuple("3.1.0"):
            log_info(f"Migrating AI settings from {saved_version} to {current_version} (forcing new optimized defaults)")
            loaded["ai_compression_ratio_threshold"] = 2.4
            loaded["ai_no_speech_threshold"] = 0.7
            loaded["ai_logprob_threshold"] = -0.8
            loaded["ai_initial_prompt"] = ""
            loaded["settings_version"] = current_version
            needs_save = True

        # Force migration for default system fonts, calibration constants, and milestone notice when upgrading from v3.x
        if loaded and not was_corrupt and version_tuple(saved_version) < version_tuple("4.0.0"):
            old_font = loaded.get("editor_font_family", "")
            legacy_default_fonts = {"Segoe UI", "Segoe UI Variable", "Segoe UI Variable Display", "Noto Sans", "Ubuntu", "Helvetica Neue", "Arial", "sans-serif", "Sans"}
            if old_font in legacy_default_fonts or not old_font:
                new_font = _cfg.DEFAULT_SETTINGS.get("editor_font_family", "Ubuntu Sans")
                if old_font != new_font:
                    log_info(f"Migrating default editor_font_family from '{old_font}' to '{new_font}' (v3 -> v4 upgrade)")
                    loaded["editor_font_family"] = new_font
                    needs_save = True

            for cal_key, cal_val in (("offset", 0.133), ("pad", 0.0)):
                if loaded.get(cal_key) != cal_val:
                    loaded[cal_key] = cal_val
                    needs_save = True

            if self.is_legacy_updater_migration():
                loaded["v4_migration_notified"] = False
                needs_save = True
            else:
                loaded["v4_migration_notified"] = True
            
        if loaded.get("settings_version") != current_version:
            loaded["settings_version"] = current_version
            needs_save = True

        # Remove lingering user-consent keys from settings if present (they belong exclusively in user.json)
        # Also purge legacy snap_max and mouse_rmb_mode keys removed in S6B.
        for key_to_remove in ("telemetry_opt_in", "telemetry_geo", "auto_crash_report", "snap_max", "mouse_rmb_mode"):
            if key_to_remove in loaded:
                loaded.pop(key_to_remove, None)
                needs_save = True

        # One-time migration for legacy configs without explicit ui_scale_mode:
        # switch to 'auto' so native OS DPI scaling applies with zero double-scaling.
        if "ui_scale_mode" not in loaded:
            loaded["ui_scale_mode"] = "auto"
            needs_save = True
        elif loaded.get("ui_scale_mode") not in ("auto", "manual"):
            loaded["ui_scale_mode"] = "auto"
            needs_save = True

        # One-time migration (D4) for HF-07: assign default 'C' to timeline_playhead_to_cursor
        # if empty on upgrade and 'C' is not already bound to another shortcut.
        if not loaded.get("_migrated_h3_shortcut_c"):
            sc_dict = loaded.get("shortcuts")
            if not isinstance(sc_dict, dict):
                sc_dict = dict(defaults.get("shortcuts", {}))
                loaded["shortcuts"] = sc_dict
                needs_save = True
            cur_c = sc_dict.get("timeline_playhead_to_cursor", "")
            if cur_c is None or str(cur_c).strip() == "":
                used_seqs = {
                    str(v).strip().upper()
                    for k, v in sc_dict.items()
                    if k != "timeline_playhead_to_cursor" and v
                }
                if "C" not in used_seqs:
                    sc_dict["timeline_playhead_to_cursor"] = "C"
            loaded["_migrated_h3_shortcut_c"] = True
            needs_save = True

        # Guard HF-08: ensure preview_keep_centered defaults cleanly to True if null/missing
        if loaded.get("preview_keep_centered") is None:
            loaded["preview_keep_centered"] = True
            needs_save = True

        # Deep-merge: add any keys that were introduced in a new version
        for key, default_val in defaults.items():
            if key not in loaded:
                loaded[key] = default_val
                needs_save = True

        if needs_save:
            try:
                atomic_write_json(self.settings_file, loaded)
                log_info("load_settings: self-healed missing keys in settings.json")
            except Exception as e:
                log_error(f"load_settings: could not persist self-heal: {e}")

        return loaded

    def _ensure_telemetry_prefs(self):
        """Ensures the anonymous tracking UUID exists in user.json.
        last_pinged_version is handled by the deep-merge loader automatically.
        """
        if not self.user_data.get("uuid"):
            machine_id = self._get_machine_id().encode('utf-8')
            hashed_node = hashlib.sha256(machine_id).hexdigest()
            stable_uuid = str(uuid.UUID(hashed_node[:32]))
            self.user_data["uuid"] = stable_uuid
            try:
                atomic_write_json(self.user_file, self.user_data)
            except Exception as e:
                log_error(f"_ensure_telemetry_prefs: cannot write user.json: {e}")

    def get_telemetry_pref(self, key):
        """Reads a telemetry/user preference from the in-memory user_data dict.
        Maps legacy key names used by engine.py to the new schema."""
        key_alias = {
            "analytics_uuid":    "uuid",
            "telemetry_allow_geo": "telemetry_geo",
        }
        resolved = key_alias.get(key, key)
        return self.user_data.get(resolved)

    def set_telemetry_pref(self, key, value):
        """Writes a telemetry/user preference to in-memory user_data and persists atomically to user.json.
        Maps legacy key names used by engine.py to the new schema."""
        key_alias = {
            "analytics_uuid":    "uuid",
            "telemetry_allow_geo": "telemetry_geo",
        }
        resolved = key_alias.get(key, key)
        self.user_data[resolved] = value
        try:
            atomic_write_json(self.user_file, self.user_data)
        except Exception as e:
            log_error(f"set_telemetry_pref: cannot write user.json: {e}")

    def set_pref(self, key, value):
        """Universal preference router.
        User identity/consent keys -> user.json.
        Everything else (app settings, UI prefs) -> settings.json.
        Both in-memory dicts and the respective files are updated atomically.
        """
        import config as _cfg
        if key in _cfg.DEFAULT_USER_DATA:
            self.user_data[key] = value
            try:
                atomic_write_json(self.user_file, self.user_data)
                log_info(f"set_pref: '{key}' saved to user.json")
            except Exception as e:
                log_error(f"set_pref: cannot write user.json ({key}): {e}")
        else:
            self.settings[key] = value
            try:
                atomic_write_json(self.settings_file, self.settings)
                log_info(f"set_pref: '{key}' saved to settings.json")
            except Exception as e:
                log_error(f"set_pref: cannot write settings.json ({key}): {e}")

    def get_all_prefs(self) -> dict:
        """Returns a merged view of all preferences (user data + settings).
        engine.py and gui.py should call this instead of reading JSON directly.
        Settings keys take precedence over user_data keys if names ever collide.
        """
        import copy
        merged = {}
        for k, v in self.user_data.items():
            merged[k] = copy.deepcopy(v) if isinstance(v, (dict, list)) else v
        for k, v in self.settings.items():
            merged[k] = copy.deepcopy(v) if isinstance(v, (dict, list)) else v
        return merged

    @staticmethod
    def _prefs_snapshot(data: dict) -> str:
        try:
            return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        except Exception:
            return repr(sorted((str(k), repr(v)) for k, v in data.items()))

    def save_all_prefs(self, prefs_dict: dict):
        """Bulk preference router: routes each key to user.json or settings.json atomically.
        Skips disk writes and os.fsync when serialized values did not change.
        engine.py and gui.py should call this instead of writing JSON directly.
        """
        import config as _cfg
        user_touched = False
        settings_touched = False

        if not hasattr(self, "_last_saved_user_snapshot"):
            self._last_saved_user_snapshot = (
                self._prefs_snapshot(self.user_data) if os.path.exists(self.user_file) else None
            )
        if not hasattr(self, "_last_saved_settings_snapshot"):
            self._last_saved_settings_snapshot = (
                self._prefs_snapshot(self.settings) if os.path.exists(self.settings_file) else None
            )

        for key, value in prefs_dict.items():
            if not isinstance(key, str):
                log_error(f"save_all_prefs: Filtered out invalid non-string key: {type(key)}")
                continue

            if key in _cfg.DEFAULT_USER_DATA:
                self.user_data[key] = value
                user_touched = True
            else:
                self.settings[key] = value
                settings_touched = True

        if user_touched:
            user_snap = self._prefs_snapshot(self.user_data)
            if (not os.path.exists(self.user_file)) or user_snap != self._last_saved_user_snapshot:
                try:
                    atomic_write_json(self.user_file, self.user_data)
                    self._last_saved_user_snapshot = user_snap
                    log_info("save_all_prefs: user.json updated")
                except Exception as e:
                    log_error(f"save_all_prefs: cannot write user.json: {e}")

        if settings_touched:
            settings_snap = self._prefs_snapshot(self.settings)
            if (not os.path.exists(self.settings_file)) or settings_snap != self._last_saved_settings_snapshot:
                try:
                    atomic_write_json(self.settings_file, self.settings)
                    self._last_saved_settings_snapshot = settings_snap
                    log_info("save_all_prefs: settings.json updated")
                except Exception as e:
                    log_error(f"save_all_prefs: cannot write settings.json: {e}")

    def _init_smart_temp_dir(self):
        """
        Determines the best location for heavy temporary files (Audio Renders).
        """
        if getattr(self, "is_dev", False):
            path = os.path.join(self.app_data_dir, "temp")
            try:
                os.makedirs(path, exist_ok=True)
                return path
            except Exception as e:
                log_error(f"_init_smart_temp_dir: cannot create dev temp directory {path}: {e}")

        # Linux Resolve visibility fix: Use Videos/Documents if possible
        if self.is_linux:
            home = os.path.expanduser("~")
            
            # Priority 1: ~/Videos/BadWords_Temp
            videos = os.path.join(home, "Videos")
            if os.path.exists(videos):
                path = os.path.join(videos, "BadWords_Temp")
            else:
                # Priority 2: In App Folder (Portable)
                path = os.path.join(self.app_data_dir, "temp")
            
            try:
                os.makedirs(path, exist_ok=True)
                return path
            except Exception as e:
                log_error(f"_init_smart_temp_dir: cannot create temp directory {path}: {e}")
                pass
        
        # Windows/Mac Default
        return os.path.join(self.app_data_dir, "temp")

    def _setup_logging(self):
        """Configures logging to file, 5 MB startup log trimming, and non-duplicating stream redirection."""
        global _STDOUT_IS_LOG_FILE, _STDERR_IS_LOG_FILE
        for handler in logging.root.handlers[:]:
            logging.root.removeHandler(handler)

        trim_log_file_if_needed(self.log_file)
        
        try:
            logging.basicConfig(
                filename=self.log_file,
                filemode='a',
                encoding='utf-8',
                level=logging.INFO,
                format='%(asctime)s [%(levelname)s] %(message)s',
                datefmt='%Y-%m-%d %H:%M:%S'
            )
        except PermissionError:
            print(f"CRITICAL: Cannot write to log file {self.log_file}. Logging disabled.")

        _STDOUT_IS_LOG_FILE = is_stream_redirected_to_file(sys.__stdout__, self.log_file)
        _STDERR_IS_LOG_FILE = is_stream_redirected_to_file(sys.__stderr__, self.log_file)
        
        sys.stdout = ResolveStreamProxy(
            sys.__stdout__, logging.info, suppress_stream_echo=_STDOUT_IS_LOG_FILE
        )
        sys.stderr = ResolveStreamProxy(
            sys.__stderr__, logging.error, suppress_stream_echo=_STDERR_IS_LOG_FILE
        )

    def _log_system_info(self):
        """Logs fast system path info on startup without running GPU/CPU probing subprocesses.
        # INVARIANT: OSDoctor.__init__ must not run GPU/CPU probing subprocesses (splash responsiveness).
        """
        log_info("="*30)
        log_info("BadWords Session Started")
        log_info(f"OS: {self.os_type} {platform.release()}")
        log_info(f"Environment Mode: {'Development Workspace (' + self.app_data_dir + ')' if self.is_dev else 'Installed Instance (' + self.install_dir + ')'}")
        log_info(f"Install Dir: {self.install_dir}")
        log_info(f"Data Dir: {self.app_data_dir}")
        log_info(f"Bin Dir (FFmpeg): {self.bin_dir}")
        log_info(f"VENV Python: {self.get_venv_python_path()}")
        log_info("="*30)

    def log_hardware_info(self):
        """Logs NVIDIA GPU and CPU topology diagnostics off the splash critical path."""
        nv_ok = bool(self.has_nvidia_support())
        self._startup_nvidia_ok = nv_ok
        if self.is_win and nv_ok:
            self.setup_cuda_dll_paths()
        log_info(f"NVIDIA Support Detected: {nv_ok}")
        try:
            topo = self.get_cpu_topology()
            if topo.get("is_apple_silicon"):
                log_info(f"CPU Topology: {topo.get('chip_name', 'Apple Silicon')} (P-cores: {topo.get('p_cores')}, E-cores: {topo.get('e_cores')}, Rosetta: {topo.get('is_rosetta')})")
            else:
                log_info(f"CPU Topology: {topo.get('chip_name', platform.machine())} (Physical: {topo.get('physical_cores')}, Logical: {topo.get('logical_cores')})")
        except Exception:
            pass

    # ==========================
    # PATHS & RESOLVE API
    # ==========================

    @staticmethod
    def _clean_windows_resolve_dir(raw_val: str) -> str:
        """Normalizes a Windows registry path or icon value to a directory path."""
        if not raw_val or not isinstance(raw_val, str):
            return ""
        val = raw_val.strip()
        if not val:
            return ""
        # Strip trailing icon index (e.g. "D:\\davinciresolve\\Resolve.exe,0")
        val = re.sub(r",\s*-?\d+$", "", val).strip()
        val = val.strip('"').strip("'").strip()
        if not val:
            return ""
        val = os.path.expandvars(val)
        if val.lower().endswith(".exe"):
            val = os.path.dirname(val)
        return val.rstrip("\\/")

    @staticmethod
    def _is_valid_windows_resolve_dir(dir_path: str) -> bool:
        """Returns True if dir_path looks like a real Windows DaVinci Resolve installation directory."""
        if not dir_path or not os.path.isdir(dir_path):
            return False
        return (
            os.path.isfile(os.path.join(dir_path, "Resolve.exe"))
            or os.path.isfile(os.path.join(dir_path, "fusionscript.dll"))
        )

    def _detect_windows_resolve_dir_from_process(self) -> str:
        """Finds the installation directory of a running Resolve.exe process via Win32 ctypes."""
        try:
            import ctypes
            from ctypes import wintypes

            windll = getattr(ctypes, "windll", None)
            if windll is None:
                return ""
            k32 = windll.kernel32

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260),
                ]

            k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32FirstW.restype = wintypes.BOOL
            k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32NextW.restype = wintypes.BOOL
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

            invalid_handle = wintypes.HANDLE(-1).value
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h_snap = k32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS = 2
            if not h_snap or h_snap == invalid_handle:
                return ""
            try:
                pe = PROCESSENTRY32W()
                pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                if not k32.Process32FirstW(h_snap, ctypes.byref(pe)):
                    return ""
                while True:
                    if str(pe.szExeFile).lower() == "resolve.exe":
                        h_proc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pe.th32ProcessID)
                        if h_proc and h_proc != invalid_handle:
                            try:
                                buf = ctypes.create_unicode_buffer(1024)
                                size = wintypes.DWORD(1024)
                                if k32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)) and buf.value:
                                    proc_dir = os.path.dirname(buf.value)
                                    if self._is_valid_windows_resolve_dir(proc_dir):
                                        return proc_dir
                            finally:
                                k32.CloseHandle(h_proc)
                    if not k32.Process32NextW(h_snap, ctypes.byref(pe)):
                        break
            finally:
                k32.CloseHandle(h_snap)
        except Exception:
            pass
        return ""

    def _detect_windows_resolve_dir_from_registry(self) -> str:
        """Detects custom Windows DaVinci Resolve install dir from Uninstall, Blackmagic Design, and App Paths registry keys."""
        try:
            import winreg
        except ImportError:
            return ""

        try:
            # 1. Uninstall keys (InstallLocation, DisplayIcon)
            for hkey in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for subkey in (
                    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
                ):
                    try:
                        key = winreg.OpenKey(hkey, subkey)
                    except OSError:
                        continue
                    try:
                        num_subkeys = winreg.QueryInfoKey(key)[0]
                        for i in range(num_subkeys):
                            try:
                                sub_name = winreg.EnumKey(key, i)
                                sub_key = winreg.OpenKey(key, sub_name)
                                try:
                                    disp_name, _ = winreg.QueryValueEx(sub_key, "DisplayName")
                                    if "DaVinci Resolve" in str(disp_name):
                                        for val_name in ("InstallLocation", "DisplayIcon"):
                                            try:
                                                raw_val, _ = winreg.QueryValueEx(sub_key, val_name)
                                                cand = self._clean_windows_resolve_dir(str(raw_val))
                                                if self._is_valid_windows_resolve_dir(cand):
                                                    return cand
                                            except OSError:
                                                pass
                                finally:
                                    winreg.CloseKey(sub_key)
                            except (OSError, ValueError):
                                continue
                    finally:
                        winreg.CloseKey(key)

            # 2. HKLM\SOFTWARE\Blackmagic Design\DaVinci Resolve (+ Studio / WOW6432Node / HKCU)
            for hkey in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for bmd_subkey in (
                    r"SOFTWARE\Blackmagic Design\DaVinci Resolve",
                    r"SOFTWARE\Blackmagic Design\DaVinci Resolve Studio",
                    r"SOFTWARE\WOW6432Node\Blackmagic Design\DaVinci Resolve",
                    r"SOFTWARE\WOW6432Node\Blackmagic Design\DaVinci Resolve Studio",
                ):
                    try:
                        bmd_key = winreg.OpenKey(hkey, bmd_subkey)
                    except OSError:
                        continue
                    try:
                        for val_name in ("InstallLocation", "InstallPath", "Path", ""):
                            try:
                                raw_val, _ = winreg.QueryValueEx(bmd_key, val_name)
                                cand = self._clean_windows_resolve_dir(str(raw_val))
                                if self._is_valid_windows_resolve_dir(cand):
                                    return cand
                            except OSError:
                                pass
                    finally:
                        winreg.CloseKey(bmd_key)

            # 3. App Paths\Resolve.exe
            for hkey in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    ap_key = winreg.OpenKey(hkey, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Resolve.exe")
                except OSError:
                    continue
                try:
                    for val_name in ("", "Path"):
                        try:
                            raw_val, _ = winreg.QueryValueEx(ap_key, val_name)
                            cand = self._clean_windows_resolve_dir(str(raw_val))
                            if self._is_valid_windows_resolve_dir(cand):
                                return cand
                        except OSError:
                            pass
                finally:
                    winreg.CloseKey(ap_key)
        except Exception as e:
            log_warn(f"_detect_windows_resolve_dir_from_registry error: {e}")

        return ""

    def _get_windows_resolve_install_dir(self) -> str:
        """
        Detects the real DaVinci Resolve installation directory on Windows in priority order:
        1) Running Resolve.exe process path (Win32 OpenProcess + QueryFullProcessImageNameW)
        2) Windows Registry (Uninstall InstallLocation/DisplayIcon, Blackmagic Design, App Paths)
        3) Default C:\\Program Files\\Blackmagic Design\\DaVinci Resolve
        """
        proc_dir = self._detect_windows_resolve_dir_from_process()
        if proc_dir:
            return proc_dir

        reg_dir = self._detect_windows_resolve_dir_from_registry()
        if reg_dir:
            return reg_dir

        default_dir = r"C:\Program Files\Blackmagic Design\DaVinci Resolve"
        if self._is_valid_windows_resolve_dir(default_dir):
            return default_dir

        prog_files = os.environ.get("ProgramFiles") or os.environ.get("ProgramW6432")
        if prog_files:
            pf_cand = os.path.join(prog_files, "Blackmagic Design", "DaVinci Resolve")
            if self._is_valid_windows_resolve_dir(pf_cand):
                return pf_cand

        return default_dir

    def get_resolve_api_path(self) -> str:
        """Returns the standard path for DaVinci Resolve Scripting API modules and exports env vars."""
        paths = []
        if self.is_mac:
            home_apps = os.path.join(self.home_dir, "Applications")
            paths.extend([
                "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules",
                "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/Modules",
                "/Applications/DaVinci Resolve Studio/DaVinci Resolve.app/Contents/Libraries/Fusion/Modules",
                "/Applications/DaVinci Resolve Studio/DaVinci Resolve Studio.app/Contents/Libraries/Fusion/Modules",
                "/Applications/DaVinci Resolve.app/Contents/Libraries/Fusion/Modules",
                "/Applications/DaVinci Resolve.app/Contents/Resources/Developer/Scripting/Modules",
                "/Applications/DaVinci Resolve Studio.app/Contents/Resources/Developer/Scripting/Modules",
                os.path.join(home_apps, "DaVinci Resolve.app", "Contents", "Libraries", "Fusion", "Modules"),
                os.path.join(home_apps, "DaVinci Resolve.app", "Contents", "Resources", "Developer", "Scripting", "Modules"),
            ])
            for mas_resolve_dir in get_macos_app_store_resolve_dirs(self.home_dir):
                paths.append(os.path.join(mas_resolve_dir, "Developer", "Scripting", "Modules"))
            if "RESOLVE_SCRIPT_LIB" not in os.environ:
                candidates = [
                    "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so",
                    "/Applications/DaVinci Resolve Studio/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so",
                    "/Applications/DaVinci Resolve Studio/DaVinci Resolve Studio.app/Contents/Libraries/Fusion/fusionscript.so",
                    "/Applications/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so",
                    os.path.join(home_apps, "DaVinci Resolve.app", "Contents", "Libraries", "Fusion", "fusionscript.so"),
                    "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Libraries/fusionscript.so",
                ]
                for c in candidates:
                    if os.path.exists(c):
                        os.environ["RESOLVE_SCRIPT_LIB"] = c
                        break
            if "RESOLVE_SCRIPT_API" not in os.environ:
                api_candidates = [
                    "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting",
                ] + [
                    os.path.join(m, "Developer", "Scripting")
                    for m in get_macos_app_store_resolve_dirs(self.home_dir)
                ]
                for api_dir in api_candidates:
                    if os.path.isdir(api_dir):
                        os.environ["RESOLVE_SCRIPT_API"] = api_dir
                        break

        elif self.is_win:
            win_resolve_dir = self._get_windows_resolve_install_dir()
            paths.append(os.path.join(
                os.environ.get("PROGRAMDATA", "C:\\ProgramData"),
                "Blackmagic Design", "DaVinci Resolve", "Support",
                "Developer", "Scripting", "Modules"
            ))
            if win_resolve_dir:
                paths.append(os.path.join(win_resolve_dir, "Developer", "Scripting", "Modules"))
                paths.append(os.path.join(win_resolve_dir, "Support", "Developer", "Scripting", "Modules"))
            if "RESOLVE_SCRIPT_LIB" not in os.environ:
                lib_candidates = []
                if win_resolve_dir:
                    lib_candidates.append(os.path.join(win_resolve_dir, "fusionscript.dll"))
                lib_candidates.append(r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll")
                for c in lib_candidates:
                    if c and os.path.exists(c):
                        os.environ["RESOLVE_SCRIPT_LIB"] = c
                        break

        elif self.is_linux:
            paths.extend([
                "/opt/resolve/Developer/Scripting/Modules",
                "/opt/resolve/libs/Fusion/Modules",
            ])
            if "RESOLVE_SCRIPT_LIB" not in os.environ:
                c = "/opt/resolve/libs/Fusion/fusionscript.so"
                if os.path.exists(c):
                    os.environ["RESOLVE_SCRIPT_LIB"] = c
            if "RESOLVE_SCRIPT_API" not in os.environ:
                api_dir = "/opt/resolve/Developer/Scripting"
                if os.path.isdir(api_dir):
                    os.environ["RESOLVE_SCRIPT_API"] = api_dir
            
        for p in paths:
            if os.path.exists(p):
                return p
                
        # Fallback to environment variables if paths don't exist
        env_paths = [
            os.environ.get("RESOLVE_SCRIPT_API"),
            os.environ.get("RESOLVE_SCRIPT_LIB")
        ]
        for p in env_paths:
            if p and os.path.exists(p):
                return os.path.dirname(p) if os.path.isfile(p) else p
                
        return ""

    def get_resolve_installation_info(self) -> dict:
        """
        Detects installed DaVinci Resolve edition (Studio vs Free) and version.
        Returns:
            dict with keys:
                installed (bool)
                edition ('Studio' | 'Free' | 'Unknown')
                version (str, e.g. '21.1.0')
                version_tuple (tuple, e.g. (21, 1, 0))
                is_21_1_or_newer (bool)
        """
        if hasattr(self, '_resolve_installation_info') and self._resolve_installation_info is not None:
            return dict(self._resolve_installation_info)

        info = {
            "installed": False,
            "edition": "Unknown",
            "version": "",
            "version_tuple": (0, 0, 0),
            "is_21_1_or_newer": False,
        }

        if self.is_win:
            try:
                import winreg
                for hkey in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                    for subkey in (
                        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
                    ):
                        try:
                            key = winreg.OpenKey(hkey, subkey)
                        except OSError:
                            continue
                        try:
                            for i in range(winreg.QueryInfoKey(key)[0]):
                                try:
                                    sub_name = winreg.EnumKey(key, i)
                                    sub_key = winreg.OpenKey(key, sub_name)
                                    disp_name, _ = winreg.QueryValueEx(sub_key, "DisplayName")
                                    if "DaVinci Resolve" in disp_name:
                                        info["installed"] = True
                                        info["edition"] = "Studio" if "Studio" in disp_name else "Free"
                                        try:
                                            ver, _ = winreg.QueryValueEx(sub_key, "DisplayVersion")
                                            info["version"] = ver
                                        except OSError:
                                            pass
                                        winreg.CloseKey(sub_key)
                                        break
                                    winreg.CloseKey(sub_key)
                                except (OSError, ValueError):
                                    continue
                        finally:
                            winreg.CloseKey(key)
                        if info["installed"]:
                            break
                    if info["installed"]:
                        break
            except Exception as e:
                log_warn(f"get_resolve_installation_info registry error: {e}")

            win_resolve_dir = self._get_windows_resolve_install_dir()
            exe_path = os.path.join(win_resolve_dir, "Resolve.exe") if win_resolve_dir else r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe"
            if os.path.isfile(exe_path):
                info["installed"] = True
                # Check for fraunhofer_aac.dll which is only bundled with DaVinci Resolve Studio
                aac_dll = os.path.join(win_resolve_dir, "fraunhofer_aac.dll")
                if os.path.isfile(aac_dll):
                    info["edition"] = "Studio"
                if not info["version"] or info["edition"] == "Unknown":
                    try:
                        import ctypes
                        from ctypes import wintypes
                        ver_dll = ctypes.windll.version
                        ver_dll.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
                        ver_dll.GetFileVersionInfoSizeW.restype = wintypes.DWORD
                        ver_dll.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
                        ver_dll.GetFileVersionInfoW.restype = wintypes.BOOL
                        ver_dll.VerQueryValueW.argtypes = [
                            wintypes.LPCVOID, wintypes.LPCWSTR,
                            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT),
                        ]
                        ver_dll.VerQueryValueW.restype = wintypes.BOOL

                        v_size = ver_dll.GetFileVersionInfoSizeW(exe_path, None)
                        if v_size:
                            buf = ctypes.create_string_buffer(v_size)
                            if ver_dll.GetFileVersionInfoW(exe_path, 0, v_size, buf):
                                lp_trans = ctypes.c_void_p()
                                u_len = wintypes.UINT()
                                if ver_dll.VerQueryValueW(buf, r'\VarFileInfo\Translation', ctypes.byref(lp_trans), ctypes.byref(u_len)) and u_len.value >= 4 and lp_trans.value:
                                    trans = ctypes.cast(lp_trans.value, ctypes.POINTER(wintypes.WORD))
                                    lang, cp = trans[0], trans[1]
                                    lp_buf = ctypes.c_void_p()
                                    if not info["version"]:
                                        sub = f'\\StringFileInfo\\{lang:04x}{cp:04x}\\ProductVersion'
                                        if ver_dll.VerQueryValueW(buf, sub, ctypes.byref(lp_buf), ctypes.byref(u_len)) and lp_buf.value:
                                            info["version"] = ctypes.wstring_at(lp_buf.value).strip()
                                    if info["edition"] == "Unknown":
                                        sub_prod = f'\\StringFileInfo\\{lang:04x}{cp:04x}\\ProductName'
                                        if ver_dll.VerQueryValueW(buf, sub_prod, ctypes.byref(lp_buf), ctypes.byref(u_len)) and lp_buf.value:
                                            prod_name = ctypes.wstring_at(lp_buf.value).strip()
                                            info["edition"] = "Studio" if "Studio" in prod_name else "Free"
                    except Exception as e:
                        log_warn(f"Fast Win32 version check error: {e}")

        elif self.is_mac:
            # Studio 21.x also installs as "DaVinci Resolve/DaVinci Resolve.app" with an identical
            # Info.plist (no "Studio" in name or bundle id), so that path alone can't tell the
            # edition apart. Keep it "Unknown" so the native (Studio) connection is still tried.
            home_apps = os.path.join(self.home_dir, "Applications")
            candidate_apps = [
                ("/Applications/DaVinci Resolve Studio/DaVinci Resolve Studio.app", "Studio"),
                ("/Applications/DaVinci Resolve Studio.app", "Studio"),
                ("/Applications/DaVinci Resolve/DaVinci Resolve.app", "Unknown"),
                ("/Applications/DaVinci Resolve.app", "Unknown"),
                (os.path.join(home_apps, "DaVinci Resolve Studio.app"), "Studio"),
                (os.path.join(home_apps, "DaVinci Resolve.app"), "Unknown"),
            ]
            chosen_app = None
            for app_path, ed in candidate_apps:
                if os.path.isdir(app_path):
                    info["installed"] = True
                    info["edition"] = ed
                    chosen_app = app_path
                    break

            mas_app = is_macos_mas_resolve_installed(self.home_dir)
            std_app_or_support = has_macos_standard_resolve(self.home_dir)
            mas_dirs = get_macos_app_store_resolve_dirs(self.home_dir) if (mas_app or not std_app_or_support) else []
            if not info["installed"] and mas_dirs:
                info["installed"] = True
            info["is_mas"] = bool(mas_app or (bool(mas_dirs) and not std_app_or_support))

            if chosen_app:
                plist_path = os.path.join(chosen_app, "Contents", "Info.plist")
                if os.path.isfile(plist_path):
                    try:
                        import plistlib
                        with open(plist_path, "rb") as f:
                            pl = plistlib.load(f)
                            info["version"] = str(pl.get("CFBundleShortVersionString") or pl.get("CFBundleVersion") or "")
                            bid = str(pl.get("CFBundleIdentifier") or "").lower()
                            dname = str(pl.get("CFBundleDisplayName") or pl.get("CFBundleName") or "").lower()
                            if "studio" in bid or "studio" in dname or bid == "com.blackmagic-design.davinciresolveappstore":
                                info["edition"] = "Studio"
                            if "appstore" in bid or "lite" in bid:
                                info["is_mas"] = True
                    except Exception as e:
                        log_warn(f"Failed to read Info.plist: {e}")

        elif self.is_linux:
            resolve_bin = "/opt/resolve/bin/resolve"
            if os.path.isfile(resolve_bin):
                info["installed"] = True

                # 1. Check documentation files in /opt/resolve/docs/
                for doc_name in ("ReadMe.html", "Welcome.txt", "License.html"):
                    doc_path = os.path.join("/opt/resolve/docs", doc_name)
                    if os.path.isfile(doc_path):
                        try:
                            with open(doc_path, "r", encoding="utf-8", errors="ignore") as f:
                                doc_content = f.read(65536)
                            import re
                            if re.search(r"DaVinci\s+Resolve\s+Studio", doc_content, re.IGNORECASE):
                                info["edition"] = "Studio"
                            elif info["edition"] == "Unknown" and re.search(r"DaVinci\s+Resolve", doc_content, re.IGNORECASE):
                                info["edition"] = "Free"

                            if not info["version"]:
                                vm = re.search(r"DaVinci\s+Resolve(?:\s+Studio)?\s+(?:Version\s+)?(\d+(?:\.\d+)+)", doc_content, re.IGNORECASE)
                                if vm:
                                    info["version"] = vm.group(1)
                        except Exception:
                            pass
                        if info["edition"] == "Studio" and info["version"]:
                            break

                # 2. Check desktop application files (.desktop)
                if info["edition"] != "Studio":
                    desktop_dirs = [
                        "/usr/share/applications",
                        "/usr/local/share/applications",
                        os.path.expanduser("~/.local/share/applications"),
                    ]
                    for d_dir in desktop_dirs:
                        if not os.path.isdir(d_dir):
                            continue
                        try:
                            for fname in os.listdir(d_dir):
                                if "resolve" in fname.lower() or "davinci" in fname.lower():
                                    fpath = os.path.join(d_dir, fname)
                                    if os.path.isfile(fpath):
                                        try:
                                            with open(fpath, "r", encoding="utf-8", errors="ignore") as df:
                                                df_content = df.read(16384)
                                            import re
                                            if re.search(r"Name=.*DaVinci\s+Resolve\s+Studio", df_content, re.IGNORECASE) or "resolve-studio" in fname.lower() or "studio" in fname.lower():
                                                info["edition"] = "Studio"
                                                break
                                        except Exception:
                                            pass
                        except Exception:
                            pass
                        if info["edition"] == "Studio":
                            break

                # 3. Check native Linux package managers (RPM on Fedora/RHEL/openSUSE, Pacman on Arch, DPKG on Debian/Ubuntu)
                if info["edition"] != "Studio":
                    if shutil.which("rpm"):
                        try:
                            res = subprocess.run(["rpm", "-qa", "*resolve*", "*davinci*"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2, **self.get_subprocess_kwargs())
                            if "studio" in (res.stdout or "").lower():
                                info["edition"] = "Studio"
                        except Exception:
                            pass

                    if info["edition"] != "Studio" and shutil.which("pacman"):
                        try:
                            res = subprocess.run(["pacman", "-Qs", "resolve"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2, **self.get_subprocess_kwargs())
                            if res.returncode == 0 and "studio" in (res.stdout or "").lower():
                                info["edition"] = "Studio"
                        except Exception:
                            pass

                    if info["edition"] != "Studio" and shutil.which("dpkg"):
                        try:
                            res = subprocess.run(["dpkg", "-l", "*resolve*", "*davinci*"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2, **self.get_subprocess_kwargs())
                            if res.returncode == 0 and "studio" in (res.stdout or "").lower():
                                info["edition"] = "Studio"
                        except Exception:
                            pass

                # 4. Check resolve -v output (definitive CLI inspection)
                if info["edition"] != "Studio" or not info["version"]:
                    try:
                        res = subprocess.run([resolve_bin, "-v"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2, **self.get_subprocess_kwargs())
                        out = (res.stdout or "") + " " + (res.stderr or "")
                        if "studio" in out.lower():
                            info["edition"] = "Studio"
                        elif info["edition"] == "Unknown" and "davinci resolve" in out.lower():
                            info["edition"] = "Free"

                        if not info["version"]:
                            import re
                            m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
                            if m:
                                info["version"] = m.group(1)
                    except Exception:
                        pass

                # 5. Check license directory (.license with files)
                if info["edition"] != "Studio":
                    lic_dir = "/opt/resolve/.license"
                    if os.path.isdir(lic_dir):
                        try:
                            if any(not f.startswith('.') for f in os.listdir(lic_dir)):
                                info["edition"] = "Studio"
                        except Exception:
                            pass

        # Default unknown edition to "Free" if Resolve is installed or utility dirs exist.
        # Not on macOS: Studio and Free share the same app bundle there (see above), and
        # guessing "Free" makes _connect() skip the native Studio connection entirely.
        if info["edition"] == "Unknown" and not self.is_mac:
            if info["installed"]:
                info["edition"] = "Free"
            else:
                util_dirs = self.get_resolve_script_utility_dirs()
                if any(os.path.isdir(d) for d in util_dirs):
                    info["edition"] = "Free"

        # Parse version tuple
        if info["version"]:
            import re
            nums = re.findall(r"\d+", info["version"])
            if nums:
                t = tuple(int(x) for x in nums[:3])
                while len(t) < 3:
                    t = t + (0,)
                info["version_tuple"] = t
                info["is_21_1_or_newer"] = t >= (21, 1, 0)

        self._resolve_installation_info = dict(info)
        return info

    def get_resolve_script_utility_dirs(self) -> list:
        """Returns candidate Fusion/Scripts/Utility directories on this machine."""
        dirs = []
        if self.is_win:
            for env_var in ("APPDATA", "PROGRAMDATA"):
                base = os.environ.get(env_var)
                if base:
                    dirs.append(os.path.join(base, "Blackmagic Design", "DaVinci Resolve", "Support", "Fusion", "Scripts", "Utility"))
                    dirs.append(os.path.join(base, "Blackmagic Design", "DaVinci Resolve", "Fusion", "Scripts", "Utility"))
        elif self.is_mac:
            std_resolve_dir = os.path.join(self.home_dir, "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve")
            std_util_dir = os.path.join(std_resolve_dir, "Fusion", "Scripts", "Utility")
            mas_dirs = get_macos_app_store_resolve_dirs(self.home_dir)

            # Use ONE standard per-user dir (never also /Library/... which duplicates every entry in Resolve's menu)
            # and at most ONE active MAS container dir when MAS Resolve is present.
            if os.path.isdir(std_resolve_dir) or has_macos_standard_resolve(self.home_dir) or not mas_dirs:
                dirs.append(std_util_dir)
            if mas_dirs:
                dirs.append(os.path.join(mas_dirs[0], "Fusion", "Scripts", "Utility"))
        elif self.is_linux:
            dirs.append(os.path.join(os.path.expanduser("~"), ".local", "share", "DaVinciResolve", "Fusion", "Scripts", "Utility"))
            dirs.append(os.path.join("/opt", "resolve", "libs", "Fusion", "Scripts", "Utility"))
            dirs.append(os.path.join("/opt", "resolve", "Fusion", "Scripts", "Utility"))

        unique = []
        for d in dirs:
            if d not in unique:
                unique.append(d)
        return unique

    def _find_setupfile(self, filename: str) -> str:
        """Locates a file in setupfiles across development and installed directory layouts."""
        cands = [
            os.path.join(self.install_dir, "setupfiles", filename),
            os.path.join(self.install_dir, filename),
            os.path.join(os.path.dirname(self.install_dir), "setupfiles", filename),
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "setupfiles", filename),
        ]
        res_dir = getattr(self, "resources_dir", "")
        if res_dir:
            cands.append(os.path.join(res_dir, "setupfiles", filename))
        for cand in cands:
            if cand and os.path.isfile(cand):
                return cand
        return ""

    def generate_davinci_wrapper_content(self) -> str:
        """Generates cross-platform BadWords.py wrapper script for DaVinci Resolve from unified template."""
        tmpl_path = self._find_setupfile("resolve_wrapper_template.py")
        if not tmpl_path:
            log_warn("resolve_wrapper_template.py not found; skipping BadWords.py generation.")
            return ""
        try:
            with open(tmpl_path, "r", encoding="utf-8") as f:
                tmpl = f.read()
            install_str = self.install_dir.replace("\\", "/")
            return tmpl.replace("__BADWORDS_INSTALL_DIR__", install_str)
        except Exception as e:
            log_warn(f"Failed to read resolve_wrapper_template.py: {e}")
            return ""

    def sync_resolve_scripts(self, force: bool = False) -> None:
        """
        Ensures the correct scripts are installed in DaVinci Resolve based on edition.
        # INVARIANT: never delete BadWords.py based on edition; never write to real Resolve dirs in DEV mode.
        - Studio (any version):
            * BadWords.py: installed in primary dir (duplicates removed from secondary dirs)
            * BadWords Bridge.lua: NEVER installed (removed if present)
        - Free (any version):
            * BadWords.py: installed in primary dir (kept harmlessly in Free 21.1+)
            * BadWords Bridge.lua: installed in primary dir
        """
        try:
            if getattr(self, "is_dev", False) and os.environ.get("BADWORDS_DEV_SYNC_RESOLVE") != "1":
                if not getattr(self, "_dev_sync_logged", False):
                    log_info("[Resolve Sync] DEV mode active — skipping writes to DaVinci Resolve script directories.")
                    self._dev_sync_logged = True
                return

            info = self.get_resolve_installation_info()
            if not info.get("installed", False):
                return
            util_dirs = self.get_resolve_script_utility_dirs()
            if not util_dirs:
                return

            is_studio = (info["edition"] == "Studio")
            lua_src = self._find_setupfile("BadWords Bridge.lua")
            wrapper_content = self.generate_davinci_wrapper_content()

            def _is_mas_util_dir(path_str: str) -> bool:
                return extract_mas_container_data_dir(path_str) is not None or "/Library/Containers/" in path_str.replace("\\", "/")

            # On macOS, clean up any stale copy in /Library/Application Support/... so Scripts menu never shows duplicates
            if self.is_mac:
                sys_util_dir = os.path.join(
                    "/Library", "Application Support", "Blackmagic Design", "DaVinci Resolve",
                    "Fusion", "Scripts", "Utility",
                )
                if sys_util_dir not in util_dirs and os.path.isdir(sys_util_dir):
                    for dup_name in ("BadWords.py", "BadWords Bridge.lua"):
                        dup_path = os.path.join(sys_util_dir, dup_name)
                        if os.path.isfile(dup_path):
                            try:
                                os.remove(dup_path)
                                log_info(f"[Resolve Sync] Removed duplicate script from system dir: {dup_path}")
                            except Exception:
                                pass

            # ── 1. BadWords.py Deployment ──────────────────────────────────────────
            if wrapper_content:
                py_deployed = False
                for ud in util_dirs:
                    is_mas_dir = _is_mas_util_dir(ud)
                    if not os.path.isdir(ud):
                        try: os.makedirs(ud, exist_ok=True)
                        except Exception: continue
                    py_file = os.path.join(ud, "BadWords.py")
                    # On macOS (and any MAS container), deploy harmlessly to every existing/MAS Resolve dir without deleting
                    should_deploy_here = (not py_deployed) or self.is_mac or is_mas_dir
                    if should_deploy_here:
                        try:
                            existing_content = ""
                            if os.path.isfile(py_file):
                                try:
                                    with open(py_file, "r", encoding="utf-8") as f:
                                        existing_content = f.read()
                                except Exception: pass
                            should_write = force or (existing_content != wrapper_content)
                            if should_write:
                                with open(py_file, "w", encoding="utf-8") as f:
                                    f.write(wrapper_content)
                                try: os.chmod(py_file, 0o755)
                                except Exception: pass
                                log_info(f"[Resolve Sync] Installed BadWords.py at: {py_file}")
                            py_deployed = True
                        except Exception as e:
                            log_warn(f"[Resolve Sync] Could not write BadWords.py to {ud}: {e}")
                    else:
                        if os.path.isfile(py_file):
                            try:
                                os.remove(py_file)
                            except Exception: pass

            # ── 2. BadWords Bridge.lua Deployment ──────────────────────────────────
            primary_installed = False
            mas_sync_logged = False
            for ud in util_dirs:
                is_mas_dir = _is_mas_util_dir(ud)
                if not os.path.isdir(ud):
                    try: os.makedirs(ud, exist_ok=True)
                    except Exception: continue

                lua_file = os.path.join(ud, "BadWords Bridge.lua")
                if is_studio and not is_mas_dir:
                    if os.path.isfile(lua_file):
                        try:
                            os.remove(lua_file)
                            log_info(f"[Resolve Sync] Removed BadWords Bridge.lua (Studio uses native scripting): {lua_file}")
                        except Exception:
                            pass
                else:
                    if lua_src and os.path.isfile(lua_src):
                        # Never delete Bridge.lua from MAS containers; deploy to every existing Resolve dir on macOS & MAS
                        should_deploy_lua = (not primary_installed) or self.is_mac or is_mas_dir
                        if should_deploy_lua:
                            try:
                                bridge_dir = os.path.join(self.install_dir, "bridge")
                                try: os.makedirs(bridge_dir, exist_ok=True)
                                except Exception: pass

                                if is_mas_dir:
                                    try: os.makedirs(os.path.join(ud, "bridge"), exist_ok=True)
                                    except Exception: pass
                                    if not mas_sync_logged:
                                        mas_sync_logged = True
                                        log_info(
                                            "[MAS Sandbox] Deploying BadWords Bridge.lua inside Mac App Store Resolve container "
                                            "(Apple Sandbox blocks BadWords.py menu launch and native Studio API; use Bridge mode or Blackmagic's standalone installer for native mode)."
                                        )

                                with open(lua_src, "r", encoding="utf-8") as lf:
                                    l_code = lf.read()
                                clean_inst = self.install_dir.replace('\\', '/')
                                short_inst = self.get_short_path(self.install_dir).replace('\\', '/') if self.is_win else clean_inst
                                l_code = l_code.replace("__BADWORDS_INSTALL_DIR__", clean_inst)
                                l_code = l_code.replace("__BADWORDS_SHORT_INSTALL_DIR__", short_inst)

                                should_write = force or not os.path.isfile(lua_file)
                                if not should_write and os.path.isfile(lua_file):
                                    try:
                                        with open(lua_file, "r", encoding="utf-8") as ef:
                                            existing_lua = ef.read()
                                        if "__BADWORDS_INSTALL_DIR__" in existing_lua or "__BADWORDS_SHORT_INSTALL_DIR__" in existing_lua or existing_lua != l_code:
                                            should_write = True
                                    except Exception:
                                        if os.path.getmtime(lua_src) > os.path.getmtime(lua_file):
                                            should_write = True
                                if should_write:
                                    with open(lua_file, "w", encoding="utf-8") as lf:
                                        lf.write(l_code)
                                    try: os.chmod(lua_file, 0o755)
                                    except Exception: pass
                                    log_info(f"[Resolve Sync] Installed BadWords Bridge.lua at: {lua_file}")
                                primary_installed = True
                            except Exception as e:
                                log_warn(f"[Resolve Sync] Failed to sync BadWords Bridge.lua to {ud}: {e}")
                        else:
                            if os.path.isfile(lua_file):
                                try:
                                    os.remove(lua_file)
                                    log_info(f"[Resolve Sync] Removed duplicate BadWords Bridge.lua from secondary dir: {lua_file}")
                                except Exception: pass
        except Exception as e:
            log_warn(f"sync_resolve_scripts error: {e}")

    def _test_executable(self, cmd_path):
        try:
            # -version exits cleanly if the binary is valid
            res = subprocess.run(
                [cmd_path, "-version"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                **self.get_subprocess_kwargs(),
            )
            if res.returncode == 0:
                return True
            err_lines = [ln.strip() for ln in (res.stderr or "").splitlines() if ln.strip()]
            err_tail = " | ".join(err_lines[-3:])[-240:] if err_lines else "no stderr"
            log_error(f"[_test_executable] '{cmd_path}' exited rc={res.returncode}: {err_tail}")
            return False
        except Exception as e:
            log_error(f"[_test_executable] '{cmd_path}' failed ({type(e).__name__}): {e}")
            return False

    def get_ffmpeg_cmd(self):
        """
        Returns FFmpeg command (cached per session once verified).
        PRIORITY: Local 'bin' folder > macOS/Linux standard dirs (Homebrew/MacPorts/~/.local/bin) > System PATH.
        # INVARIANT: Always verifies executability via `-version` on ALL platforms (Windows, macOS, Linux)
        # so broken/AV-blocked/stale-dylib binaries fall back cleanly instead of crashing mid-analysis.
        """
        cached = getattr(self, "_cached_ffmpeg_cmd", None)
        if cached:
            if os.path.exists(cached) or shutil.which(cached):
                return cached
            self._cached_ffmpeg_cmd = None

        exe_ext = ".exe" if self.is_win else ""

        # 1. Check Portable Bin Folder (Created by Installer)
        portable_ffmpeg = os.path.join(self.bin_dir, f"ffmpeg{exe_ext}")
        if os.path.exists(portable_ffmpeg):
            # Verify execution permission on Linux and macOS
            if (self.is_linux or self.is_mac) and not os.access(portable_ffmpeg, os.X_OK):
                try:
                    os.chmod(portable_ffmpeg, 0o755)
                except Exception as e:
                    log_error(f"get_ffmpeg_cmd: chmod failed on {portable_ffmpeg}: {e}")
            if self._test_executable(portable_ffmpeg):
                log_info(f"[FFMPEG] Using Portable Binary: {portable_ffmpeg}")
                self._cached_ffmpeg_cmd = portable_ffmpeg
                return portable_ffmpeg
            else:
                log_error(f"[FFMPEG] Portable Binary {portable_ffmpeg} is corrupted or incompatible. Falling back...")

        # 2. Check Standard Unix / macOS GUI-invisible dirs (~/.local/bin, Homebrew, MacPorts)
        if self.is_linux or self.is_mac:
            _os_t = getattr(self, "os_type", None) or ("Darwin" if self.is_mac else "Linux")
            for d in _get_extra_unix_bin_dirs(_os_t):
                cand = os.path.join(d, "ffmpeg")
                if os.path.exists(cand) and os.path.abspath(cand) != os.path.abspath(portable_ffmpeg):
                    if self._test_executable(cand):
                        log_info(f"[FFMPEG] Using Standard Dir Binary: {cand}")
                        self._cached_ffmpeg_cmd = cand
                        return cand

        # 3. System PATH fallback
        sys_ffmpeg = shutil.which("ffmpeg")
        if sys_ffmpeg and self._test_executable(sys_ffmpeg):
            log_info(f"[FFMPEG] Using System Binary: {sys_ffmpeg}")
            self._cached_ffmpeg_cmd = sys_ffmpeg
            return sys_ffmpeg

        log_error("[FFMPEG] Critical: FFmpeg not found anywhere.")
        return None

    def get_ffprobe_cmd(self):
        """
        Returns FFprobe command (cached per session once verified).
        PRIORITY: Local 'bin' folder (or sibling of active ffmpeg) > standard Unix/macOS dirs > System PATH.
        Returns None if ffprobe is not present so callers can fall back to `ffmpeg -i`.
        """
        cached = getattr(self, "_cached_ffprobe_cmd", None)
        if cached:
            if os.path.exists(cached) or shutil.which(cached):
                return cached
            self._cached_ffprobe_cmd = None

        exe_ext = ".exe" if self.is_win else ""
        candidates = [os.path.join(self.bin_dir, f"ffprobe{exe_ext}")]
        ffmpeg_cmd = self.get_ffmpeg_cmd()
        if ffmpeg_cmd and os.path.isabs(ffmpeg_cmd):
            sib = os.path.join(os.path.dirname(ffmpeg_cmd), f"ffprobe{exe_ext}")
            if sib not in candidates:
                candidates.append(sib)
        if self.is_linux or self.is_mac:
            _os_t = getattr(self, "os_type", None) or ("Darwin" if self.is_mac else "Linux")
            for d in _get_extra_unix_bin_dirs(_os_t):
                cand = os.path.join(d, "ffprobe")
                if cand not in candidates:
                    candidates.append(cand)

        for cand in candidates:
            if os.path.exists(cand):
                if (self.is_linux or self.is_mac) and not os.access(cand, os.X_OK):
                    try:
                        os.chmod(cand, 0o755)
                    except Exception as e:
                        log_error(f"get_ffprobe_cmd: chmod failed on {cand}: {e}")
                if self._test_executable(cand):
                    log_info(f"[FFPROBE] Using Binary: {cand}")
                    self._cached_ffprobe_cmd = cand
                    return cand

        sys_ffprobe = shutil.which("ffprobe")
        if sys_ffprobe and self._test_executable(sys_ffprobe):
            log_info(f"[FFPROBE] Using System Binary: {sys_ffprobe}")
            self._cached_ffprobe_cmd = sys_ffprobe
            return sys_ffprobe

        return None

    def get_ffmpeg_missing_i18n_key(self) -> str:
        """Returns the OS-specific i18n error key for missing/broken FFmpeg (Decision 5A)."""
        if self.is_win:
            return "err_ffmpeg_missing_win"
        if self.is_mac:
            return "err_ffmpeg_missing_mac"
        return "err_ffmpeg_missing_linux"

    def get_subprocess_kwargs(self) -> dict:
        """
        Returns cross-platform subprocess kwargs, abstracting Windows startupinfo.
        Strictly suppresses console window creation on Windows (CREATE_NO_WINDOW + SW_HIDE).
        """
        if (self.is_win or os.name == 'nt') and hasattr(subprocess, 'STARTUPINFO'):
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, 'STARTF_USESHOWWINDOW', 0x00000001)
            si.wShowWindow = getattr(subprocess, 'SW_HIDE', 0)
            cf = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
            return {"startupinfo": si, "creationflags": cf}
        return {}

    def get_short_path(self, path: str) -> str:
        """
        On Windows, converts a path containing spaces or non-ASCII characters to its 8.3 short path
        via GetShortPathNameW to ensure total compatibility with C runtimes, OpenMP, and subprocesses.
        If the file itself does not yet exist, converts its parent directory to short path.
        """
        if not path or not self.is_win:
            return path
        try:
            norm_path = os.path.normpath(path)
            import ctypes
            from ctypes import wintypes
            _GetShortPathNameW = ctypes.windll.kernel32.GetShortPathNameW
            _GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
            _GetShortPathNameW.restype = wintypes.DWORD
            buf = ctypes.create_unicode_buffer(1024)
            length = _GetShortPathNameW(norm_path, buf, 1024)
            if length > 1024:
                buf = ctypes.create_unicode_buffer(length)
                length = _GetShortPathNameW(norm_path, buf, length)
            if length > 0 and buf.value:
                return buf.value

            # If path does not exist on disk, attempt to convert existing parent directory
            parent = os.path.dirname(norm_path)
            if parent and parent != norm_path and os.path.exists(parent):
                short_parent = self.get_short_path(parent)
                return os.path.join(short_parent, os.path.basename(norm_path))
        except Exception:
            pass
        return path

    def force_dark_titlebar(self, window_id: int):
        """Forces the native Windows title bar to dark mode via DWM API."""
        if not self.is_win:
            return
        try:
            from ctypes import wintypes
            dwmapi = ctypes.windll.dwmapi
            dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
            hwnd = wintypes.HWND(int(window_id))
            # Attribute 20 (Windows 10 20H1+), fallback to 19; value 1 enables dark mode
            val = ctypes.c_int(1)
            res = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
            if res != 0:
                dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    @staticmethod
    def _configure_topmost_user32():
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        if ctypes.sizeof(ctypes.c_void_p) == 8 and hasattr(user32, "GetWindowLongPtrW"):
            user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
            get_long = user32.GetWindowLongPtrW
        else:
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            get_long = user32.GetWindowLongW
        return user32, get_long

    def is_window_topmost(self, window_id: int) -> bool:
        """Checks the live Win32 WS_EX_TOPMOST window style on Windows."""
        if not self.is_win or not window_id:
            return False
        try:
            from ctypes import wintypes
            _, get_long = self._configure_topmost_user32()
            ex_style = int(get_long(wintypes.HWND(int(window_id)), -20))
            return bool(ex_style & 0x00000008)
        except Exception:
            return False

    def set_always_on_top(self, window_id: int, top: bool) -> bool:
        """
        Sets the window to always on top using native OS API without recreating the Qt window.
        - Windows: SetWindowPos with HWND_TOPMOST / HWND_NOTOPMOST (no SWP_FRAMECHANGED flicker)
        - macOS: NSWindow setLevel: NSFloatingWindowLevel (3) & collection behavior
        - Linux (X11): _NET_WM_STATE_ABOVE via XClientMessageEvent (wmctrl fallback)
        - Linux (Wayland): returns False (compositor prohibits app-forced topmost)
        """
        if self.is_win:
            try:
                from ctypes import wintypes
                user32, _ = self._configure_topmost_user32()
                # HWND_TOPMOST = -1, HWND_NOTOPMOST = -2
                # SWP_NOSIZE(1) | SWP_NOMOVE(2) | SWP_NOACTIVATE(0x10)
                hwnd_insert_after = wintypes.HWND(-1 if top else -2)
                flags = 0x0001 | 0x0002 | 0x0010
                ok = bool(user32.SetWindowPos(
                    wintypes.HWND(int(window_id)),
                    hwnd_insert_after,
                    0, 0, 0, 0, flags,
                ))
                return ok and (self.is_window_topmost(window_id) == bool(top))
            except Exception:
                return False

        elif self.is_mac:
            try:
                import ctypes, ctypes.util
                objc_path = ctypes.util.find_library('objc')
                if not objc_path:
                    return False
                objc = ctypes.cdll.LoadLibrary(objc_path)
                objc.objc_getClass.restype = ctypes.c_void_p
                objc.objc_getClass.argtypes = [ctypes.c_char_p]
                objc.sel_registerName.restype = ctypes.c_void_p
                objc.sel_registerName.argtypes = [ctypes.c_char_p]

                # In Qt on macOS, window_id is an NSView pointer.
                view = ctypes.c_void_p(window_id)
                sel_window = objc.sel_registerName(b"window")
                msgSend_window = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
                nswindow = msgSend_window(view, sel_window)
                if not nswindow:
                    nswindow = view

                # NSNormalWindowLevel = 0, NSFloatingWindowLevel = 3
                sel_setLevel = objc.sel_registerName(b"setLevel:")
                msgSend_setLevel = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long))
                level = ctypes.c_long(3 if top else 0)
                msgSend_setLevel(nswindow, sel_setLevel, level)

                # Ensure collection behavior allows floating across desktop spaces
                sel_setBehavior = objc.sel_registerName(b"setCollectionBehavior:")
                msgSend_setBehavior = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong))
                # NSWindowCollectionBehaviorCanJoinAllSpaces = 1 << 0, NSWindowCollectionBehaviorFullScreenPrimary = 1 << 7, FullScreenAuxiliary = 1 << 8
                behavior = ctypes.c_ulong((1 << 0) | (1 << 8) if top else (1 << 7))
                msgSend_setBehavior(nswindow, sel_setBehavior, behavior)
                return True
            except Exception:
                return False

        elif self.is_linux:
            try:
                from PySide6.QtGui import QGuiApplication
                if QGuiApplication.platformName() == 'wayland':
                    return False
            except Exception:
                pass

            # 1. Direct X11 ClientMessage via XSendEvent (zero subprocess spawn)
            try:
                import ctypes, ctypes.util
                x11_path = ctypes.util.find_library('X11')
                if x11_path:
                    x11 = ctypes.cdll.LoadLibrary(x11_path)
                    x11.XOpenDisplay.restype = ctypes.c_void_p
                    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
                    display = x11.XOpenDisplay(None)
                    if display:
                        try:
                            x11.XDefaultRootWindow.restype = ctypes.c_ulong
                            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
                            x11.XInternAtom.restype = ctypes.c_ulong
                            x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
                            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
                            x11.XFlush.argtypes = [ctypes.c_void_p]
                            x11.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]

                            atom_state = x11.XInternAtom(display, b'_NET_WM_STATE', False)
                            atom_above = x11.XInternAtom(display, b'_NET_WM_STATE_ABOVE', False)
                            root = x11.XDefaultRootWindow(display)

                            class XClientMessageEvent(ctypes.Structure):
                                _fields_ = [
                                    ('type', ctypes.c_int),
                                    ('serial', ctypes.c_ulong),
                                    ('send_event', ctypes.c_int),
                                    ('display', ctypes.c_void_p),
                                    ('window', ctypes.c_ulong),
                                    ('message_type', ctypes.c_ulong),
                                    ('format', ctypes.c_int),
                                    ('data', ctypes.c_long * 5)
                                ]

                            class XEvent(ctypes.Union):
                                _fields_ = [
                                    ('type', ctypes.c_int),
                                    ('xclient', XClientMessageEvent),
                                    ('pad', ctypes.c_long * 24)
                                ]

                            event = XEvent()
                            event.type = 33  # ClientMessage
                            event.xclient.type = 33
                            event.xclient.serial = 0
                            event.xclient.send_event = 1
                            event.xclient.display = display
                            event.xclient.window = window_id
                            event.xclient.message_type = atom_state
                            event.xclient.format = 32
                            event.xclient.data[0] = 1 if top else 0
                            event.xclient.data[1] = atom_above
                            event.xclient.data[2] = 0
                            event.xclient.data[3] = 1
                            event.xclient.data[4] = 0

                            mask = 0x00180000  # SubstructureRedirectMask | SubstructureNotifyMask
                            x11.XSendEvent(display, root, False, mask, ctypes.byref(event))
                            x11.XFlush(display)
                            return True
                        finally:
                            x11.XCloseDisplay(display)
            except Exception:
                pass

            # 2. Fallback to wmctrl if direct libX11 call was unavailable
            try:
                import subprocess, shutil
                if shutil.which('wmctrl'):
                    action = "add" if top else "remove"
                    res = subprocess.run(
                        ['wmctrl', '-i', '-r', hex(window_id), '-b', f'{action},above'],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL
                    )
                    if res.returncode == 0:
                        return True
            except Exception:
                pass
            return False

        return False

    # ==========================
    # FILE MANAGEMENT
    # ==========================

    def get_temp_folder(self):
        os.makedirs(self.temp_dir, exist_ok=True)
        return self.temp_dir

    def get_resolve_temp_folder(self, resolve_handler=None) -> str:
        """
        Returns a DaVinci Resolve-accessible exchange temp directory (for audio render, XML, proxy).
        When Mac App Store Resolve is active, routes into `.../Data/Library/Application Support/BadWords/temp`
        inside the MAS sandbox container so Resolve can read and write exchange files.
        """
        mas_temp = None
        bc = getattr(resolve_handler, "bridge_client", None) if resolve_handler is not None else None
        if bc is not None and hasattr(bc, "get_active_mas_temp_dir"):
            try:
                cand = bc.get_active_mas_temp_dir()
                if isinstance(cand, str) and cand:
                    mas_temp = cand
            except Exception:
                pass

        if not mas_temp and self.is_mac:
            try:
                info = self.get_resolve_installation_info()
                if isinstance(info, dict) and info.get("is_mas"):
                    mas_dirs = get_macos_app_store_resolve_dirs(self.home_dir)
                    if mas_dirs:
                        mas_temp = get_mas_exchange_temp_dir(mas_dirs[0])
            except Exception:
                pass

        if mas_temp:
            try:
                os.makedirs(mas_temp, exist_ok=True)
                self._cached_mas_temp_dir = mas_temp
                if not getattr(self, "_mas_temp_logged", False):
                    self._mas_temp_logged = True
                    log_info(
                        f"[MAS Sandbox] Routing DaVinci Resolve exchange files (audio/XML/proxy) to MAS container: {mas_temp}"
                    )
                return mas_temp
            except Exception as e:
                log_warn(f"[MAS Sandbox] Could not create MAS exchange temp dir {mas_temp}: {e}")

        return self.get_temp_folder()
        
    def get_saves_folder(self):
        os.makedirs(self.saves_dir, exist_ok=True)
        return self.saves_dir

    def get_autosave_dir(self):
        """Returns (and creates) the autosave directory for crash recovery."""
        path = os.path.join(self.saves_dir, "autosave")
        os.makedirs(path, exist_ok=True)
        return path
        
    def get_icon_path(self):
        """
        Returns the path to the branding icon based on the OS.
        Windows uses .ico, Linux/Mac uses .png.
        """
        icon_file = "icon.ico" if self.is_win else "icon.png"
        icon_path = os.path.join(self.install_dir, icon_file)
        
        if os.path.exists(icon_path):
            return icon_path
        return None

    def register_active_temp_path(self, path: str) -> None:
        """Registers a file or folder in temp_dir as actively in use by the open project."""
        if hasattr(self, "_temp_manager") and self._temp_manager:
            self._temp_manager.register_path(path)

    def unregister_active_temp_path(self, path: str) -> None:
        """Unregisters a temporary file or folder when no longer needed by the open project."""
        if hasattr(self, "_temp_manager") and self._temp_manager:
            self._temp_manager.unregister_path(path)

    def register_proxy_temp_path(self, path: str) -> None:
        """Registers a session preview proxy file for protection mid-session and cleanup on exit/cancel."""
        if hasattr(self, "_temp_manager") and self._temp_manager:
            self._temp_manager.register_proxy_path(path)

    def unregister_proxy_temp_path(self, path: str) -> None:
        """Unregisters a session preview proxy file when cancelled, replaced, or deleted."""
        if hasattr(self, "_temp_manager") and self._temp_manager:
            self._temp_manager.unregister_proxy_path(path)

    def get_mas_exchange_cleanup_dirs(self) -> list:
        """Returns existing MAS Resolve exchange temp directories to sweep alongside temp_dir without TCC prompts."""
        dirs = []
        cached = getattr(self, "_cached_mas_temp_dir", None)
        if cached and os.path.isdir(cached):
            dirs.append(os.path.abspath(cached))
        if self.is_mac:
            try:
                for mas_dir in get_macos_app_store_resolve_dirs(self.home_dir):
                    mt = get_mas_exchange_temp_dir(mas_dir)
                    if mt and os.path.isdir(mt):
                        mt_abs = os.path.abspath(mt)
                        if mt_abs not in dirs:
                            dirs.append(mt_abs)
            except Exception:
                pass
        return dirs

    def cleanup_temp(
        self,
        max_age_seconds: int = DEFAULT_TEMP_MAX_AGE_SECONDS,
        close_session: bool = False,
    ):
        """
        Safely clears stale temporary files older than max_age_seconds (default 24 hours).
        Preserves active temp files registered to the current project or other live BadWords sessions.
        Also sweeps MAS Resolve exchange temp directories when present.
        """
        extra_dirs = self.get_mas_exchange_cleanup_dirs()
        if hasattr(self, "_temp_manager") and self._temp_manager:
            self._temp_manager.temp_dir = os.path.abspath(self.temp_dir)
            self._temp_manager.cleanup(
                max_age_seconds=max_age_seconds,
                close_session=close_session,
                log_err_fn=log_error,
                extra_dirs=extra_dirs,
            )
            return
        try:
            if not os.path.exists(self.temp_dir):
                os.makedirs(self.temp_dir, exist_ok=True)
                return
            now = time.time()
            for root, dirs, files in os.walk(self.temp_dir, topdown=False):
                for f in files:
                    fp = os.path.join(root, f)
                    try:
                        if now - os.path.getmtime(fp) > max_age_seconds:
                            os.remove(fp)
                    except Exception:
                        pass
                for d in dirs:
                    dp = os.path.join(root, d)
                    try:
                        os.rmdir(dp)
                    except Exception:
                        pass
        except Exception as e:
            log_error(f"cleanup_temp: failed to clear temp directory {self.temp_dir}: {e}")

    # ==========================
    # VENV & DEPENDENCY CHECKING
    # ==========================

    def get_venv_python_path(self, prefer_windowless: bool = True):
        """
        Returns the path to the Isolated VENV Python executable.
        On Windows, prefers pythonw.exe (windowless GUI subsystem) when prefer_windowless is True
        to guarantee zero console windows or flashes.
        """
        cand_roots = [
            self.install_dir,
            os.path.dirname(self.install_dir),
        ]

        # --- WINDOWS VENV FIX ---
        if self.is_win:
            for root in cand_roots:
                if not root or not os.path.isdir(root):
                    continue
                venv_scripts = os.path.join(root, "venv", "Scripts")
                venv_pythonw = os.path.join(venv_scripts, "pythonw.exe")
                venv_python = os.path.join(venv_scripts, "python.exe")

                if prefer_windowless and os.path.exists(venv_pythonw):
                    return venv_pythonw
                if os.path.exists(venv_python):
                    return venv_python
                if os.path.exists(venv_pythonw):
                    return venv_pythonw

            if prefer_windowless and shutil.which("pythonw"):
                return "pythonw"
            return "python"

        # --- LINUX / MACOS VENV FIX ---
        for root in cand_roots:
            if not root or not os.path.isdir(root):
                continue
            venv_python = os.path.join(root, "venv", "bin", "python3")
            if os.path.exists(venv_python):
                return venv_python

        if hasattr(sys, 'real_prefix') or (hasattr(sys, 'base_prefix') and sys.base_prefix != sys.prefix):
            cand = os.path.join(sys.prefix, "bin", "python3")
            if os.path.exists(cand):
                return cand

        # Fallback to current running Python executable
        return sys.executable

    def check_dependencies(self):
        """
        Checks dependencies via file existence (avoids import crashes).
        Supports both NVIDIA CUDA (faster-whisper) and Vulkan/CPU/MLX (onnxruntime + whisper-server).
        """
        missing = []

        # Check FFmpeg
        if not self.get_ffmpeg_cmd():
            missing.append("FFmpeg")

        def _has_pkg(pkg_name: str) -> bool:
            if self.is_win:
                try:
                    import importlib.util
                    return importlib.util.find_spec(pkg_name) is not None
                except Exception as e:
                    log_error(f"check_dependencies: error checking {pkg_name}: {e}")
                    return False
            venv_lib = os.path.join(self.install_dir, "venv", "lib")
            if os.path.exists(venv_lib):
                py_dirs = [d for d in os.listdir(venv_lib) if d.startswith("python")]
                if py_dirs:
                    site_pkgs = os.path.join(venv_lib, py_dirs[0], "site-packages", pkg_name)
                    if os.path.exists(site_pkgs):
                        return True
            libs_path = os.path.join(self.install_dir, "libs", pkg_name)
            return os.path.exists(libs_path)

        has_ort = _has_pkg("onnxruntime")
        if not has_ort:
            missing.append("onnxruntime (files missing in venv)")

        has_fw = _has_pkg("faster_whisper")
        exe_name = "whisper-server.exe" if self.is_win else "whisper-server"
        wcpp_cand = os.path.join(self.bin_dir, "whisper_cpp", exe_name)
        has_wcpp = os.path.isfile(wcpp_cand) or bool(shutil.which(exe_name))
        if self.has_nvidia_support() and not has_fw:
            missing.append("faster-whisper (files missing in venv)")
        elif not has_fw and not has_wcpp and not self.is_mac:
            missing.append("whisper-server / faster-whisper missing")

        return missing

    def has_vulkan_support(self) -> bool:
        """True when non-NVIDIA Vulkan GPU runtime & whisper.cpp Vulkan backend are available."""
        if self.has_nvidia_support() or self.is_mac:
            return False
        try:
            from engine.wcpp_backend import find_whisper_server_binary, has_vulkan_gpu_support
            srv_bin = find_whisper_server_binary(self.install_dir, self.bin_dir)
            return has_vulkan_gpu_support(srv_bin)
        except Exception:
            return False

    def has_nvidia_support(self):
        """
        Checks if physical NVIDIA hardware is present AND libraries/driver are sufficient.
        CUDA 12 runtime requires NVIDIA driver >= 525 (Windows: >= 528.33, Linux: >= 525.60.13).
        Used by GUI and Engine to determine if 'GPU' mode is safe.
        """
        # 1. Hardware verification (cross-platform with hidden console on Win)
        has_hardware = False
        nvsmi = "nvidia-smi"
        if self.is_win and not shutil.which("nvidia-smi"):
            for cand in [
                os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"),
                r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
            ]:
                if os.path.isfile(cand):
                    nvsmi = cand
                    break
        try:
            res = subprocess.run(
                [nvsmi, '--query-gpu=driver_version', '--format=csv,noheader'], 
                stdout=subprocess.PIPE, 
                stderr=subprocess.PIPE, 
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
                **self.get_subprocess_kwargs()
            )
            out = res.stdout.strip()
            if out:
                first_line = out.split('\n')[0].strip()
                m = re.search(r'(\d+)(?:\.\d+)?', first_line)
                if m:
                    driver_major = int(m.group(1))
                    if driver_major < 525:
                        log_warn(f"[CUDA] NVIDIA GPU detected, but driver version ({first_line}) is below 525 (CUDA 12 minimum required). Kepler/legacy GPUs not supported by CUDA 12. Disabling GPU mode.")
                        return False
            has_hardware = True
        except Exception:
            try:
                res = subprocess.run(
                    [nvsmi], 
                    stdout=subprocess.PIPE, 
                    stderr=subprocess.DEVNULL, 
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=True,
                    **self.get_subprocess_kwargs()
                )
                m = re.search(r'Driver Version:\s*(\d+)', res.stdout)
                if m:
                    driver_major = int(m.group(1))
                    if driver_major < 525:
                        log_warn(f"[CUDA] NVIDIA GPU detected via nvidia-smi, but driver version ({m.group(0)}) is below 525. Disabling GPU mode.")
                        return False
                has_hardware = True
            except Exception:
                has_hardware = False

        if not has_hardware:
            return False

        if self.is_win:
            return True  # On Windows, rely on system drivers if GPU is present and driver >= 525
            
        # 2. Library verification (Linux)
        libs_path = os.path.join(self.install_dir, "libs")
        cublas_path = os.path.join(libs_path, "nvidia", "cublas")
        if os.path.exists(cublas_path):
            return True

        try:
            import importlib.util
            if importlib.util.find_spec("nvidia.cublas") is not None:
                return True
        except Exception:
            pass

        return os.path.exists("/usr/local/cuda") or shutil.which("nvcc") is not None

    def setup_cuda_dll_paths(self) -> list:
        """
        Discovers all NVIDIA CUDA / cuBLAS / cuDNN / NVRTC DLL directories,
        registers them with os.add_dll_directory, and prepends them to os.environ["PATH"]
        to guarantee CTranslate2 succeeds on Windows without crashing SEH.
        Returns the list of discovered DLL directories.
        """
        if not self.is_win or not self.has_nvidia_support():
            return []
        
        discovered_bins = []
        candidates = [
            os.path.join(self.install_dir, "venv", "Lib", "site-packages"),
            os.path.join(self.install_dir, "libs"),
            os.path.join(sys.prefix, "Lib", "site-packages"),
            os.path.join(sys.prefix, "lib", "site-packages"),
        ]
        for p in sys.path:
            if "site-packages" in p and os.path.isdir(p) and p not in candidates:
                candidates.append(p)
                
        for sp in candidates:
            if not sp or not os.path.isdir(sp):
                continue
            nv_base = os.path.join(sp, "nvidia")
            if os.path.isdir(nv_base):
                for sub in ["cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"]:
                    bin_dir = os.path.join(nv_base, sub, "bin")
                    if os.path.isdir(bin_dir) and bin_dir not in discovered_bins:
                        discovered_bins.append(os.path.abspath(bin_dir))
            torch_lib = os.path.join(sp, "torch", "lib")
            if os.path.isdir(torch_lib) and torch_lib not in discovered_bins:
                discovered_bins.append(os.path.abspath(torch_lib))
            cand_bin = os.path.join(sp, "bin")
            if os.path.isdir(cand_bin) and cand_bin not in discovered_bins:
                discovered_bins.append(os.path.abspath(cand_bin))
                        
        if discovered_bins:
            # 1. Prepend and deduplicate os.environ["PATH"] entries preserving order (HF-22)
            current_path = os.environ.get("PATH", "")
            raw_parts = list(discovered_bins) + ([p for p in current_path.split(os.pathsep) if p] if current_path else [])
            deduped_parts = []
            seen_norm = set()
            for part in raw_parts:
                norm_p = os.path.normpath(part)
                norm_key = os.path.normcase(norm_p) if self.is_win else norm_p
                if norm_key not in seen_norm:
                    seen_norm.add(norm_key)
                    deduped_parts.append(part)
            os.environ["PATH"] = os.pathsep.join(deduped_parts)
            
            # 2. Add with os.add_dll_directory
            if hasattr(os, "add_dll_directory"):
                for bd in discovered_bins:
                    try:
                        os.add_dll_directory(bd)
                    except Exception:
                        pass
            log_info(f"[CUDA] Successfully registered {len(discovered_bins)} NVIDIA DLL directories.")
        return discovered_bins

    def is_process_running(self, proc_names: list) -> bool:
        """Fast cross-platform check whether any process matching the given names is running."""
        try:
            import psutil
            names_lower = {n.lower() for n in proc_names}
            for p in psutil.process_iter(['name', 'exe', 'cmdline']):
                try:
                    cands = []
                    pname = (p.info.get('name') or '').lower()
                    if pname:
                        cands.append(pname)
                    pexe = (p.info.get('exe') or '').lower()
                    if pexe:
                        cands.append(os.path.basename(pexe))
                    cmd = p.info.get('cmdline') or []
                    if cmd and isinstance(cmd, (list, tuple)) and cmd[0]:
                        cands.append(os.path.basename(str(cmd[0])).lower())
                    for c in cands:
                        base = c[:-4] if c.endswith('.exe') else c
                        if c in names_lower or base in names_lower:
                            return True
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            return False
        except Exception:
            pass

        # Windows: Use native Toolhelp32 snapshot via ctypes (zero subprocesses, zero window flashes, 0.1ms)
        if self.is_win:
            try:
                import ctypes
                from ctypes import wintypes

                class PROCESSENTRY32W(ctypes.Structure):
                    _fields_ = [
                        ('dwSize', wintypes.DWORD),
                        ('cntUsage', wintypes.DWORD),
                        ('th32ProcessID', wintypes.DWORD),
                        ('th32DefaultHeapID', ctypes.POINTER(ctypes.c_ulong)),
                        ('th32ModuleID', wintypes.DWORD),
                        ('cntThreads', wintypes.DWORD),
                        ('th32ParentProcessID', wintypes.DWORD),
                        ('pcPriClassBase', ctypes.c_long),
                        ('dwFlags', wintypes.DWORD),
                        ('szExeFile', ctypes.c_wchar * 260)
                    ]

                k32 = ctypes.windll.kernel32
                k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
                k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
                k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
                k32.Process32FirstW.restype = wintypes.BOOL
                k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
                k32.Process32NextW.restype = wintypes.BOOL
                k32.CloseHandle.argtypes = [wintypes.HANDLE]
                k32.CloseHandle.restype = wintypes.BOOL

                invalid_handle = wintypes.HANDLE(-1).value
                h = k32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS = 2
                if h and h != invalid_handle:
                    try:
                        pe = PROCESSENTRY32W()
                        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                        if k32.Process32FirstW(h, ctypes.byref(pe)):
                            names_lower = {n.lower() for n in proc_names}
                            while True:
                                exe = pe.szExeFile.lower()
                                if any(exe == n or exe == f'{n}.exe' for n in names_lower):
                                    return True
                                if not k32.Process32NextW(h, ctypes.byref(pe)):
                                    break
                    finally:
                        k32.CloseHandle(h)
                return False
            except Exception:
                return False
        else:
            try:
                import subprocess
                names_lower = {n.lower() for n in proc_names}
                out = subprocess.check_output(
                    ["ps", "-A", "-o", "comm=,args="],
                    stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace"
                )
                for line in out.splitlines():
                    line_s = line.strip()
                    if not line_s:
                        continue
                    low_line = line_s.lower()
                    # Check exact basename of command tokens and macOS .app binary paths (/MacOS/Resolve)
                    if "/macos/resolve" in low_line and ("resolve" in names_lower or "davinci resolve" in names_lower):
                        return True
                    first_tok = line_s.split()[0].lower()
                    if os.path.basename(first_tok) in names_lower:
                        return True
                    for n in names_lower:
                        if f"/{n} " in low_line or low_line.endswith(f"/{n}") or low_line.startswith(f"{n} ") or low_line == n:
                            return True
                return False
            except Exception:
                return False

    def cleanup_stale_bridge_processes(self, resolve_running: bool = True) -> int:
        """
        Terminates orphaned/duplicate `fuscript` processes running `BadWords Bridge.lua`.
        When Resolve is closed, terminates all remaining Bridge processes; when Resolve is
        running and multiple Bridge loops exist, keeps only the newest PID and terminates older ones.
        """
        killed = 0
        try:
            pids = []
            try:
                import psutil
                for p in psutil.process_iter(['pid', 'name', 'cmdline', 'create_time']):
                    try:
                        pname = (p.info.get('name') or '').lower()
                        cmd = p.info.get('cmdline') or []
                        cmd_str = " ".join(str(x) for x in cmd)
                        if ('fuscript' in pname or 'fuscript' in cmd_str.lower()) and 'badwords bridge.lua' in cmd_str.lower():
                            pids.append((float(p.info.get('create_time') or 0.0), int(p.info['pid']), p))
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
            except Exception:
                pids = []

            if not pids and not self.is_win:
                try:
                    import subprocess
                    out = subprocess.check_output(
                        ["ps", "-A", "-o", "pid=,args="],
                        stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace"
                    )
                    for line in out.splitlines():
                        ls = line.strip()
                        if not ls:
                            continue
                        parts = ls.split(None, 1)
                        if len(parts) == 2 and parts[0].isdigit():
                            pid_i = int(parts[0])
                            cmd_l = parts[1].lower()
                            if 'fuscript' in cmd_l and 'badwords bridge.lua' in cmd_l:
                                pids.append((float(pid_i), pid_i, None))
                except Exception:
                    pass

            if not pids:
                return 0
            pids.sort(key=lambda t: (t[0], t[1]))
            stale = pids if not resolve_running else pids[:-1]
            for _ct, pid_i, p_obj in stale:
                if pid_i == os.getpid():
                    continue
                try:
                    if p_obj is not None:
                        p_obj.terminate()
                        try:
                            p_obj.wait(timeout=0.5)
                        except Exception:
                            p_obj.kill()
                    else:
                        import signal
                        os.kill(pid_i, signal.SIGTERM)
                    killed += 1
                except Exception:
                    pass
            if killed > 0:
                log_info(f"[Bridge] Cleaned up {killed} stale/duplicate fuscript Bridge process(es).")
        except Exception:
            pass
        return killed

    def needs_manual_model_install(self):
        """
        Forces model verification/download step on all operating systems.
        HuggingFace hub will quickly skip the download if the model is already cached.
        """
        return True

    @staticmethod
    def _detect_physical_cores_win32() -> int:
        """Detects physical CPU cores on Windows via GetLogicalProcessorInformationEx (no psutil)."""
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.windll.kernel32
            k32.GetLogicalProcessorInformationEx.argtypes = [
                ctypes.c_int,
                ctypes.c_void_p,
                ctypes.POINTER(wintypes.DWORD),
            ]
            k32.GetLogicalProcessorInformationEx.restype = wintypes.BOOL

            RelationProcessorCore = 0
            buf_len = wintypes.DWORD(0)
            k32.GetLogicalProcessorInformationEx(RelationProcessorCore, None, ctypes.byref(buf_len))
            if buf_len.value < 8:
                return 0
            buf = (ctypes.c_ubyte * buf_len.value)()
            if not k32.GetLogicalProcessorInformationEx(RelationProcessorCore, buf, ctypes.byref(buf_len)):
                return 0

            cores = 0
            offset = 0
            total = int(buf_len.value)
            while offset + 8 <= total:
                rel = ctypes.c_uint32.from_buffer(buf, offset).value
                size = ctypes.c_uint32.from_buffer(buf, offset + 4).value
                if size < 8 or offset + size > total:
                    break
                if rel == RelationProcessorCore:
                    cores += 1
                offset += size
            return cores
        except Exception:
            return 0

    @staticmethod
    def _detect_physical_cores_linux(sys_cpu_dir: str = "/sys/devices/system/cpu") -> int:
        """Detects physical CPU cores on Linux via /sys/devices/system/cpu/cpu*/topology/core_id."""
        try:
            if not os.path.isdir(sys_cpu_dir):
                return 0
            unique_cores = set()
            for entry in os.listdir(sys_cpu_dir):
                if not re.match(r"^cpu\d+$", entry):
                    continue
                cpu_path = os.path.join(sys_cpu_dir, entry)
                online_path = os.path.join(cpu_path, "online")
                if os.path.isfile(online_path):
                    try:
                        with open(online_path, "r", encoding="utf-8", errors="ignore") as f:
                            if f.read().strip() == "0":
                                continue
                    except Exception:
                        pass
                core_id_path = os.path.join(cpu_path, "topology", "core_id")
                if not os.path.isfile(core_id_path):
                    continue
                try:
                    with open(core_id_path, "r", encoding="utf-8", errors="ignore") as f:
                        core_id = int(f.read().strip())
                except Exception:
                    continue
                pkg_id = 0
                pkg_path = os.path.join(cpu_path, "topology", "physical_package_id")
                if os.path.isfile(pkg_path):
                    try:
                        with open(pkg_path, "r", encoding="utf-8", errors="ignore") as f:
                            pkg_id = int(f.read().strip())
                    except Exception:
                        pkg_id = 0
                unique_cores.add((pkg_id, core_id))
            return len(unique_cores)
        except Exception:
            return 0

    def get_cpu_topology(self) -> dict:
        """
        Detects CPU topology, specifically handling Apple Silicon asymmetric cores
        (Performance P-cores vs Efficiency E-cores across M1, M2, M3, M4, M5, Pro/Max/Ultra),
        legacy Intel Macs (x86_64), Linux, and Windows without requiring psutil.
        """
        import multiprocessing
        logical = multiprocessing.cpu_count() or 1
        try:
            chip_name = platform.processor() or platform.machine()
        except Exception:
            chip_name = platform.machine()
        topo = {
            "logical_cores": logical,
            "physical_cores": logical,
            "p_cores": logical,
            "e_cores": 0,
            "is_apple_silicon": False,
            "is_rosetta": False,
            "chip_name": chip_name,
        }

        if self.is_mac:
            import subprocess
            def _sysctl_int(param):
                try:
                    out = subprocess.check_output(["sysctl", "-n", param], stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace").strip()
                    return int(out) if out.isdigit() else 0
                except Exception:
                    return 0

            # Rosetta 2 check
            topo["is_rosetta"] = (_sysctl_int("sysctl.proc_translated") == 1)

            # Query Apple Silicon Performance vs Efficiency cores
            # hw.perflevel0 = High Performance cores (P-cores)
            # hw.perflevel1 = Power Efficiency cores (E-cores)
            p_cores = _sysctl_int("hw.perflevel0.physicalcpu")
            if p_cores == 0:
                p_cores = _sysctl_int("hw.perflevel0.logicalcpu")
            e_cores = _sysctl_int("hw.perflevel1.physicalcpu")
            if e_cores == 0:
                e_cores = _sysctl_int("hw.perflevel1.logicalcpu")

            phys = _sysctl_int("hw.physicalcpu")

            # Brand string (e.g. "Apple M4", "Apple M3 Pro", "Intel(R) Core(TM) i9...")
            try:
                brand = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace").strip()
                if brand:
                    topo["chip_name"] = brand
            except Exception:
                pass

            if p_cores > 0:
                topo["is_apple_silicon"] = True
                topo["p_cores"] = p_cores
                topo["e_cores"] = e_cores
                topo["physical_cores"] = phys if phys > 0 else (p_cores + e_cores)
            elif platform.machine() == "arm64" or topo["is_rosetta"]:
                topo["is_apple_silicon"] = True
                topo["physical_cores"] = phys if phys > 0 else logical
                # Fallback: base Apple Silicon chips typically feature 3-4 P-cores
                topo["p_cores"] = max(2, min(4, logical // 2))
                topo["e_cores"] = max(0, logical - topo["p_cores"])
            else:
                # Intel Mac (x86_64): fall back to logical without blind // 2 on small non-HT CPUs
                topo["is_apple_silicon"] = False
                topo["physical_cores"] = phys if phys > 0 else logical
                topo["p_cores"] = topo["physical_cores"]
                topo["e_cores"] = 0
        else:
            # Windows / Linux: native OS physical-core detection first (zero psutil required)
            phys = 0
            if self.is_win:
                phys = self._detect_physical_cores_win32()
            elif self.is_linux:
                phys = self._detect_physical_cores_linux()

            if not phys or phys <= 0:
                try:
                    import psutil
                    ps_phys = psutil.cpu_count(logical=False)
                    if ps_phys and ps_phys > 0:
                        phys = int(ps_phys)
                except Exception:
                    phys = 0

            # Fallback to logical cores without blindly halving (protects 4c/4t CPUs like i5-6500)
            resolved_phys = phys if (phys and phys > 0) else logical
            topo["physical_cores"] = max(1, min(logical, int(resolved_phys)))
            topo["p_cores"] = topo["physical_cores"]

        return topo

    def get_optimal_whisper_threading(
        self, device: str = "cpu", single_worker: bool = False, backend: str = ""
    ) -> dict:
        """
        Computes optimal thread count and worker count for Faster-Whisper / whisper.cpp.
        Prevents thread thrashing, barrier stalls on asymmetric Apple Silicon cores (M1-M5),
        gives single-worker `cpu_fw` (sequential ASR v2 chunks) 1 worker + physical cores - 1
        (leaving 1 core free for GUI/Resolve), and gives single-worker whisper-server the full
        physical core pool.
        """
        topo = self.get_cpu_topology()
        dev_low = str(device or "cpu").lower()
        bk_low = str(backend or "").strip().lower()
        is_cpu_fw = (bk_low == "cpu_fw")
        is_single_wcpp = (bool(single_worker) or ("wcpp" in dev_low) or bk_low in ("wcpp_cpu", "wcpp_vulkan")) and not is_cpu_fw

        # 1. GPU (CUDA on Linux / Windows)
        if "cuda" in dev_low or "gpu" in dev_low or bk_low == "cuda_fw":
            return {
                "cpu_threads": 2,
                "workers": 2,
                "env_threads": "2",
                "reason": "GPU mode (CUDA saturated; 2 CPU helper threads optimal)"
            }

        # 2. Apple Silicon macOS (M1, M2, M3, M4, M5, Pro, Max, Ultra)
        if topo.get("is_apple_silicon"):
            p_cores = max(1, topo.get("p_cores", 4))
            e_cores = topo.get("e_cores", 4)
            if is_single_wcpp or is_cpu_fw:
                return {
                    "cpu_threads": p_cores,
                    "workers": 1,
                    "env_threads": str(p_cores),
                    "reason": f"Apple Silicon single-worker ({topo.get('chip_name', 'ARM64')}): {p_cores} P-core threads ({e_cores} E-cores reserved for OS/UI)"
                }
            # CRITICAL ARCHITECTURAL RULE FOR APPLE SILICON (M1-M5):
            # In matrix multiplication (CTranslate2/OpenMP), if thread count exceeds P-cores,
            # threads spill onto E-cores. Fast P-cores finish in 1.5ms and wait on slow E-cores (barrier stall).
            # Restricting threads exclusively to P-cores yields up to 2-3x faster transcription!
            # All E-cores stay 100% free for macOS WindowServer, DaVinci Resolve & BadWords GUI.
            #
            # DYNAMIC SCALING ACROSS ALL APPLE SILICON TIERS:
            # - Base chips (M1/M2/M3/M4 with 3-4 P-cores, e.g. MacBook Air):
            #     workers = 2, threads = min(4, p_cores)  (proven 49s benchmark on M2 Air)
            # - Pro chips (M1-M4 Pro with 6-8 P-cores):
            #     workers = 2, threads = max(3, p_cores // 2) (e.g. 8 P-cores -> 2 workers * 4 threads = 8 P-cores fully saturated)
            # - Max & Ultra chips (M1-M4 Max / Ultra with 10-24 P-cores):
            #     workers = min(4, max(2, p_cores // 4)), threads = max(3, p_cores // workers)
            #     (e.g. 12 P-cores -> 3 workers * 4 threads = 12 P-cores; 16 P-cores -> 4 workers * 4 threads = 16 P-cores)
            if p_cores <= 4:
                workers = 2
                threads = min(4, p_cores)
            elif p_cores <= 8:
                workers = 2
                threads = max(3, p_cores // 2)
            else:
                workers = min(4, max(2, p_cores // 4))
                threads = max(3, p_cores // workers)

            return {
                "cpu_threads": threads,
                "workers": workers,
                "env_threads": str(threads),
                "reason": f"Apple Silicon ({topo.get('chip_name', 'ARM64')}): {workers} parallel chunk workers with {threads} threads each (total {workers*threads} P-threads saturating {p_cores} P-cores; {e_cores} E-cores reserved for OS/UI)"
            }

        # 3. Intel Mac (x86_64)
        if self.is_mac:
            phys = max(1, topo.get("physical_cores", 4))
            if is_cpu_fw:
                threads = max(3, min(16, phys - 1)) if phys >= 4 else max(1, phys)
                return {
                    "cpu_threads": threads,
                    "workers": 1,
                    "env_threads": str(threads),
                    "reason": f"Intel Mac cpu_fw single-worker: 1 worker x {threads} threads on {phys} physical cores (1 core reserved for OS/UI)"
                }
            if is_single_wcpp:
                threads = max(1, min(16, phys))
                return {
                    "cpu_threads": threads,
                    "workers": 1,
                    "env_threads": str(threads),
                    "reason": f"Intel Mac single-worker: {threads} threads on {phys} physical cores"
                }
            threads = max(1, phys - 1)
            workers = 1 if phys <= 4 else 2
            return {
                "cpu_threads": threads,
                "workers": workers,
                "env_threads": str(threads),
                "reason": f"Intel Mac: {threads} physical cores, leaving 1 core for OS/UI"
            }

        # 4. Linux / Windows on CPU
        logical = topo.get("logical_cores", 4)
        phys = max(1, topo.get("physical_cores", logical))
        if is_cpu_fw:
            # S2B (Doprecyzowanie 2a): ASR v2 runner processes chunks sequentially, so
            # cpu_fw MUST use workers=1 with physical_cores - 1 threads (min 3 on >=4c, max 16),
            # leaving 1 physical core free for GUI/Resolve without HT thrashing.
            threads = max(3, min(16, phys - 1)) if phys >= 4 else max(1, phys)
            return {
                "cpu_threads": threads,
                "workers": 1,
                "env_threads": str(threads),
                "reason": f"cpu_fw single-worker: 1 worker x {threads} threads across {phys} physical cores (1 core reserved for GUI/Resolve)"
            }
        if is_single_wcpp:
            # Single-worker whisper-server (wcpp_cpu/wcpp_vulkan) receives the full physical thread pool
            # (e.g. 4 threads on 4c/4t i5-6500 instead of 1).
            threads = max(1, min(16, phys))
            return {
                "cpu_threads": threads,
                "workers": 1,
                "env_threads": str(threads),
                "reason": f"whisper-server single-worker: {threads} threads across {phys} physical cores"
            }

        # Multi-worker CTranslate2: avoid thread oversubscription across workers
        if phys <= 4:
            workers = 1
            threads = max(1, phys - 1)
        elif phys <= 8:
            # e.g. 6 cores (Ryzen 5 5500): 2 workers * 3 threads = 6 threads (saturating 100% of cores cleanly)
            workers = 2
            threads = max(2, phys // 2)
        else:
            # 10+ cores: 2-3 workers with 3-4 threads each
            workers = min(3, max(2, phys // 4))
            threads = max(3, phys // workers)

        return {
            "cpu_threads": threads,
            "workers": workers,
            "env_threads": str(threads),
            "reason": f"CPU Mode: {workers} workers with {threads} threads each (total {workers*threads} threads on {phys} physical cores; zero thrashing)"
        }

