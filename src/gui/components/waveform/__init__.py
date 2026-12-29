#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: waveform/__init__.py
ROLE: Waveform Timeline Subpackage Public Exports
"""

from engine.waveform import WaveformPeaks, WaveformExtractor
from .geometry import (
    RESOLVE_CLIP_COLORS,
    CUT_VOID_COLOR,
    get_segment_color,
    choose_ruler_step,
    compute_visual_gain,
    compute_waveform_columns,
    build_filled_timeline_segments,
    WaveformWorker,
)
from .widget import WaveformTimelineWidget

__all__ = [
    "WaveformPeaks",
    "WaveformExtractor",
    "RESOLVE_CLIP_COLORS",
    "CUT_VOID_COLOR",
    "get_segment_color",
    "choose_ruler_step",
    "compute_visual_gain",
    "compute_waveform_columns",
    "build_filled_timeline_segments",
    "WaveformWorker",
    "WaveformTimelineWidget",
]
