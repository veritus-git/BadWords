#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
PACKAGE: canvas
ROLE: GUI Component Subpackage (Green Zone)
DESCRIPTION:
Modularized transcription canvas helpers and mixins.
"""

from .helpers import (
    format_segment_timestamp,
    detect_rtl_mode,
    merge_manual_marks_into_words,
    filter_visible_words,
    merge_strikethrough_runs,
    compute_split_timestamps,
    find_search_matches,
    resolve_word_list_index,
    collect_inaudible_run_indices,
    group_hidden_words_by_seam,
)
from .layout import CanvasLayoutMixin
from .painter import CanvasPainterMixin
from .inline_edit import _InlineWordEdit, CanvasInlineEditMixin
from .interaction import CanvasInteractionMixin

__all__ = [
    "format_segment_timestamp",
    "detect_rtl_mode",
    "merge_manual_marks_into_words",
    "filter_visible_words",
    "merge_strikethrough_runs",
    "compute_split_timestamps",
    "find_search_matches",
    "resolve_word_list_index",
    "collect_inaudible_run_indices",
    "group_hidden_words_by_seam",
    "CanvasLayoutMixin",
    "CanvasPainterMixin",
    "_InlineWordEdit",
    "CanvasInlineEditMixin",
    "CanvasInteractionMixin",
]
