#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
PACKAGE: gui.controllers
ROLE: Green Zone Decoupled Controllers
DESCRIPTION:
Focused controllers extracted from BadWordsGUI to keep main_window.py modular.
"""

from .editor_stats_controller import (
    EditorStatsController,
    LEGEND_CUT_KEYS,
    LEGEND_MEANINGS,
    LEGEND_OP_KEYS,
    build_auto_cut_alias_set,
    build_safe_transcript_filename,
    build_transcript_plaintext,
    calculate_visual_layer_pure,
    compute_legend_stats,
    compute_silence_stats,
    compute_text_cut_preview,
    format_duration_short,
    is_status_auto_cut,
    legend_key_for_op,
    normalize_color_aliases,
    rebuild_word_segments,
)
from .workspace_controller import (
    WorkspaceController,
    clamp_window_rect_to_screen,
    classify_marker_entries,
    compute_sidebar_layout_order,
    compute_sidebar_panel_width,
    normalize_shortcut_sequence,
)
from .welcome_controller import (
    WelcomeController,
    compute_track_linking_enabled,
    order_timelines_active_first,
    parse_fast_silence_params,
    parse_track_names_to_indices,
    validate_welcome_source,
)
from .background_lifecycle_controller import (
    BackgroundLifecycleController,
    compute_clips_layout,
    is_analysis_busy,
    parse_proxy_height,
    plan_startup_checks,
    resolve_language_code,
    resolve_model_key,
    sanitize_status_island_title,
)

__all__ = [
    "BackgroundLifecycleController",
    "EditorStatsController",
    "LEGEND_CUT_KEYS",
    "LEGEND_MEANINGS",
    "LEGEND_OP_KEYS",
    "WelcomeController",
    "WorkspaceController",
    "build_auto_cut_alias_set",
    "build_safe_transcript_filename",
    "build_transcript_plaintext",
    "calculate_visual_layer_pure",
    "clamp_window_rect_to_screen",
    "classify_marker_entries",
    "compute_clips_layout",
    "compute_sidebar_layout_order",
    "compute_sidebar_panel_width",
    "compute_silence_stats",
    "compute_text_cut_preview",
    "compute_track_linking_enabled",
    "format_duration_short",
    "is_analysis_busy",
    "is_status_auto_cut",
    "legend_key_for_op",
    "normalize_color_aliases",
    "normalize_shortcut_sequence",
    "order_timelines_active_first",
    "parse_fast_silence_params",
    "parse_proxy_height",
    "parse_track_names_to_indices",
    "plan_startup_checks",
    "rebuild_word_segments",
    "resolve_language_code",
    "resolve_model_key",
    "sanitize_status_island_title",
    "validate_welcome_source",
]
