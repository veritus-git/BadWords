#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: waveform_timeline.py
ROLE: Backward-Compatible Facade for gui.components.waveform
DESCRIPTION:
Thin re-export facade preserving every legacy import and monkeypatch target
(e.g. patch("gui.components.waveform_timeline.WaveformWorker")) while the
implementation lives in the modular gui.components.waveform subpackage.
"""

from gui.components.waveform import (
    WaveformPeaks,
    WaveformExtractor,
    RESOLVE_CLIP_COLORS,
    CUT_VOID_COLOR,
    get_segment_color,
    WaveformWorker,
    WaveformTimelineWidget,
)

__all__ = [
    "WaveformPeaks",
    "WaveformExtractor",
    "RESOLVE_CLIP_COLORS",
    "CUT_VOID_COLOR",
    "get_segment_color",
    "WaveformWorker",
    "WaveformTimelineWidget",
]
