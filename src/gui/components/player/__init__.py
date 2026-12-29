#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Subpackage: gui.components.player
Focused helpers extracted from AudioPreviewWidget (Roadmap Point 13):
- timeline_clock: pure O(log C) cut-skip math, clean_ops mapping, karaoke index, SMPTE/MM:SS formatters
- audio_routing: WSOLA time-stretch, PCM encode/decode, soft limiter, Linux pactl volume routing
- dock_controls: resize handle, toggle buttons, QSS builder, control bar builder & symmetric balancer
"""

from .timeline_clock import (
    CutTimelineCache,
    build_cut_cache,
    raw_to_final_time,
    final_to_raw_time,
    compute_seek_slider_value,
    find_cut_for_skip,
    audio_to_original_time,
    original_to_audio_time,
    build_highlight_index,
    find_highlight_word_index,
    format_smpte_timecode,
    format_mmss,
)
from .audio_routing import (
    MAX_VOLUME_PCT,
    _WsolaTimeStretch,
    decode_pcm_to_float32,
    encode_float32_to_pcm,
    apply_boost_soft_limiter,
    find_linux_sink_input_ids,
    set_linux_sink_input_volume,
)
from .dock_controls import (
    _DockResizeHandle,
    PreviewToggleBtn,
    build_audio_preview_stylesheet,
    balance_controls_sides,
    build_dock_controls,
)

__all__ = [
    "CutTimelineCache",
    "build_cut_cache",
    "raw_to_final_time",
    "final_to_raw_time",
    "compute_seek_slider_value",
    "find_cut_for_skip",
    "audio_to_original_time",
    "original_to_audio_time",
    "build_highlight_index",
    "find_highlight_word_index",
    "format_smpte_timecode",
    "format_mmss",
    "MAX_VOLUME_PCT",
    "_WsolaTimeStretch",
    "decode_pcm_to_float32",
    "encode_float32_to_pcm",
    "apply_boost_soft_limiter",
    "find_linux_sink_input_ids",
    "set_linux_sink_input_volume",
    "_DockResizeHandle",
    "PreviewToggleBtn",
    "build_audio_preview_stylesheet",
    "balance_controls_sides",
    "build_dock_controls",
]
