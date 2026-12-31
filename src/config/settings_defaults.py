#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: settings_defaults.py
ROLE: Configuration
DESCRIPTION:
Default values for user settings.
"""

import platform

from config.app_constants import VERSION, get_system_font_name

# ==========================================
# USER DATA DEFAULTS (user.json)
# Stores user identity and consent state only.
# ==========================================
DEFAULT_USER_DATA = {
    "uuid": None,               # Hashed machine UUID for telemetry (anonymous)
    "telemetry_opt_in": None,   # None = not yet asked, True/False = user decision
    "telemetry_geo": True,      # Whether to include country/city in telemetry ping
    "last_pinged_version": "",  # Version string of the last successful telemetry ping
    "auto_crash_report": None,  # None = not yet asked, True/False = automatic error reporting
    # Purely local, informational all-time counters (never uploaded, zero limits)
    "local_usage_stats": {
        "audio_seconds": 0.0,
        "sessions": 0,
        "words": 0,
        "est_tokens": 0,
    },
}

# ==========================================
# APPLICATION SETTINGS DEFAULTS (settings.json)
# Stores persistent UI and engine preferences.
# DO NOT include track/timeline/model selections here - those belong to main UI state.
# ==========================================
DEFAULT_SETTINGS = {
    "settings_version":     VERSION,
    # ── Transcript / Editor ──────────────────────────────────────────────────
    "editor_font_family":   get_system_font_name(),
    "editor_font_size":     12,
    "editor_line_height":   7,
    "transcript_font_size":   12,       # legacy alias kept for compatibility
    "transcript_line_height": 12,       # legacy alias kept for compatibility
    "view_mode":            "segmented",
    "transcript_layout":    "segmented",
    "settings_view_mode":   "basic",
    "show_panel_headers":   True,
    "show_hidden_word_markers": True,
    # ── Mouse marking modes ──────────────────────────────────────────────────
    "mouse_lmb_mode":       "text",         # "text" (Notepad-style text selection), "box", "brush"
    # ── Chunking ────────────────────────────────────────────────────────────
    "chunk_punct_count":    1,
    "chunk_max_words":      15,
    "chunk_lookahead":      3,
    "chunk_min_chars":      7,
    "chunk_min_words":      7,
    "inaud_min_dur":        0.02,
    # ── Audio sync & Waveform ───────────────────────────────────────────────
    "offset":               0.133,
    "pad":                  0.0,
    "show_word_bounds":     True,
    # ── Silence detection ───────────────────────────────────────────────────
    "silence_auto_threshold": True, # P10/P85 auto-calibrated silence threshold (Decision 1A)
    "silence_vad_guard":      True, # Optional local Silero VAD quiet-speech protection (Decision 2A)
    "silence_min_dur":      0.2,    # Minimum silence duration (seconds) for silence detection
    "silence_threshold_db": -42.0,  # Manual silence threshold in dB (when Auto-threshold is OFF)
    "ui_spin_thresh":       -42.0,
    "ui_spin_pad":          0.1,
    "fs_cut_mode":          True,
    "fs_mark_mode":         False,
    "sync_davinci_chapter": True,
    # ── AI / Whisper ────────────────────────────────────────────────────────
    "model":                "large-v3",
    "model_manually_selected": False,
    "compute_type":         "int8",
    "ai_compute_type":      "Auto",
    "device":               "auto",
    "multilingual_fallback_lang":   "",
    "multilingual_fallback_manual": False,
    "ai_initial_prompt":    "",
    "ai_vad_filter":        False,
    "ai_beam_size":             1,
    "ai_temperature":           0.0,
    "ai_condition_on_prev":     False,
    "ai_logprob_threshold":     -0.8,
    "ai_no_speech_threshold":   0.7,
    "ai_patience":              1.0,
    "ai_compression_ratio_threshold": 2.4,
    "ai_no_repeat_ngram_size":  0,
    "ai_length_penalty":        1.0,
    "ai_repetition_penalty":    1.0,
    # ── App / UI ────────────────────────────────────────────────────────────
    "gui_lang":             "en",
    "audio_output_device":  "auto",
    "always_on_top":        False,
    "hidden_panels":        [],
    "accent_color":         "green",
    "app_icon":             "default",
    # ── Algorithm tuning ────────────────────────────────────────────────────
    "algo_fuzzy_threshold":   75,
    "algo_retake_lookahead":  80,
    "algo_distance_penalty":  2.0,
    "algo_anchor_depth":      3,
    "algo_standalone_sensitivity": "balanced",
    # ── Keyboard shortcuts ───────────────────────────────────────────────────
    "shortcuts": {
        "mark_red":        "1",
        "mark_blue":       "2",
        "mark_green":      "3",
        "mark_eraser":     "4",
        "jump_to_word":    "opt_ctrl_lmb",
        "play_stop":       "Space",
        "shuttle_reverse": "J",
        "shuttle_stop":    "K",
        "shuttle_forward": "L",
        "skip_backward":   "Left",
        "skip_forward":    "Right",
        "search":          "Ctrl+F",
        "open_settings":   "Escape",
        "timeline_zoom_in":            "Ctrl+=",
        "timeline_zoom_out":           "Ctrl+-",
        "timeline_zoom_fit":           "Shift+Z",
        "timeline_playhead_to_cursor": "C",
        "timeline_toggle_snap":        "N",
        "timeline_prev_word":          ",",
        "timeline_next_word":          ".",
        "timeline_go_start":           "Home",
        "timeline_go_end":             "End",
    },
    "timeline_snap_enabled": True,
    "timeline_dock_height":  0,
    "timeline_track_height": 0,
    "preview_keep_centered": True,
    "preview_audio_volume":  100,
    # ── Custom markers & default color cuts ─────────────────────────────────
    "custom_markers":       [],
    "auto_cut_colors":      ["Violet"],
    # ── Assembly / XML Pipeline ──────────────────────────────────────────────
    # False (default): audio tracks are re-mapped sequentially (A1, A2, A3...)
    # True: original source track indices are preserved in the output timeline
    "xml_preserve_track_order": False,
    # True (default): always assemble using the FCP7 XML pipeline (supports track linking & 100% online clips)
    # False: use native .drt (retains Fusion comps & Resolve generators, but cannot link cut tracks; Studio only)
    "force_xml_assembly": True,
    "timeline_assembly_method": "xml",
    # ── UI Scaling (75% to 150%) ─────────────────────────────────────────────
    "ui_scale_mode": "auto",
    "ui_scale_pct": 100,
    # True (default): automatically link matching video & audio originating from the same media clip
    "link_av_clips": True,
    # False (default): link all video and audio tracks together across each cut slice
    "link_all_cut_tracks": False,
    # ── DaVinci Timeline Video Preview ───────────────────────────────────────
    # False (default, Decision 1B): users opt in via Settings (or the Video Preview link)
    # to render a timeline video proxy in DaVinci Resolve (360p by default, configurable codec/resolution).
    "resolve_render_timeline_proxy": False,
    "resolve_proxy_resolution": "360p",
    "resolve_proxy_codec": "auto",

    # ── Local Files Mode Preview Proxy ───────────────────────────────────────
    # False (default, Decision 1A): play original local files directly and show
    # a subtle preview banner for >1080p videos offering 360p proxy generation.
    # file_mode_proxy_threshold controls which single-file videos get proxies when enabled:
    #   'all' | 'above_720p' | 'above_1080p' (default) | 'above_1440p'
    "file_mode_proxy_enabled": False,
    "file_mode_proxy_threshold": "above_1080p",
    "file_mode_proxy_resolution": "360p",
    # ── Project Library (Note #031 Stage 1) ──────────────────────────────────
    # Maximum number of unpinned auto-saved projects kept in saves/projects/.
    # Pinned projects and the active project are never evicted. 0 = Unlimited.
    "project_library_max_projects": 20,
    # ── Transcript timestamps ───────────────────────────────────────────────
    # False (default): timestamps rounded to nearest second, e.g. [01:08]
    # True: full millisecond precision, e.g. [01:07.986]
    "timestamp_precise": False,
    # ── Auto Updates ─────────────────────────────────────────────────────────
    # True (default): check for new releases on GitHub/GitLab at every startup.
    "auto_check_updates": True,
    # True: silently download and apply updates BEFORE loading BadWords (blocking).
    "auto_update_on_start": False,
    # False (default): notify only about stable releases unless already running a -beta build.
    "update_include_beta": False,
    # ── Model Run History ─────────────────────────────────────────────────────
    # Dict mapping model name → True if it was ever successfully run this install.
    # Used to show "first run" hints when loading a model for the first time.
    "models_run_history": {},
    # ── Assembly & Silence Options ───────────────────────────────────────────
    "mark_inaudible":       False,
    "show_inaudible":       True,
    "silence_cut":          False,
    "silence_mark":         False,
    "silence_cut_pct":      100.0,  # % of total pause time to remove, longest pauses first
    "silence_min_clip":     0.0,    # Min kept piece (s) between two silence cuts; 0 = off
    "silence_keep":         0.1,    # Pause (s) left in place at every silence cut
    "panel_silence_min_dur": 0.2,   # Post-transcript silence duration filter in Silence panel (seconds)
    "panel_silence_threshold_db": -42.0, # Post-transcript silence threshold in Silence panel (dB)
    # ── Milestone / Migration Notices ─────────────────────────────────────────
    "v4_migration_notified": True,
    # ── Standalone Export Dialog (File Mode) ─────────────────────────────────
    "export_format":          "fcp7_xml",
    "export_fps":             24.0,
    "export_resolution":      "original",
    "export_preserve_audio":  True,
    "export_convert_nle_wav": True,
    "export_dest_dir":        "",
    # ── macOS Window State ───────────────────────────────────────────────────
    "mac_window_fullscreen": False,
    "mac_window_maximized":  True,
    "mac_window_geometry":   None,
}



# Keys in DEFAULT_SETTINGS whose change requires an application restart.
RESTART_REQUIRED_KEYS = ["compute_type", "device", "gui_lang", "ai_compute_type", "app_icon"]


def select_recommended_whisper_model(
    backend: str,
    total_ram_gb: float = 16.0,
    is_legacy_igpu: bool = False,
) -> str:
    """
    Decision 1A (updated for S2B): Always defaults to `large-v3` across every backend
    (`cuda_fw`, `mlx`, `wcpp_vulkan`, `cpu_fw`, `wcpp_cpu`) and RAM tier so transcription
    quality stays consistent across platforms. Users can still choose a lighter model
    manually in Settings, and LowMemoryError guards critically low free RAM.
    """
    return "large-v3"


FILE_MODE_PROXY_THRESHOLDS = ("all", "above_720p", "above_1080p", "above_1440p")


def video_meets_proxy_threshold(video_height: int, threshold: str = "above_1080p") -> bool:
    """
    Returns True when a single local video with pixel height `video_height` should
    trigger background proxy generation under `threshold`:
      - 'all': every video clip regardless of resolution
      - 'above_720p': videos taller than 720px (1080p, 1440p, 4K+)
      - 'above_1080p' (default): videos taller than 1080px (1440p, 4K+)
      - 'above_1440p': videos taller than 1440px (4K+)
    """
    tok = str(threshold or "above_1080p").strip().lower()
    if tok == "all":
        return True
    try:
        h = int(video_height or 0)
    except Exception:
        h = 0
    if tok == "above_720p":
        return h > 720
    if tok == "above_1440p":
        return h > 1440
    return h > 1080


