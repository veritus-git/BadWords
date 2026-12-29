#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: transcription_canvas.py
ROLE: GUI Component Facade (Green Zone)
DESCRIPTION:
Public facade for TranscriptionCanvas composed from focused mixins under
gui.components.canvas/. Preserves 100% backward-compatible imports for
TranscriptionCanvas, merge_manual_marks_into_words, and _InlineWordEdit.
"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QWidget

from .canvas import (
    CanvasInlineEditMixin,
    CanvasInteractionMixin,
    CanvasLayoutMixin,
    CanvasPainterMixin,
    _InlineWordEdit,
    merge_manual_marks_into_words,
)


class TranscriptionCanvas(
    CanvasLayoutMixin,
    CanvasPainterMixin,
    CanvasInlineEditMixin,
    CanvasInteractionMixin,
    QWidget,
):
    """Main canvas displaying analyzed word segments."""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.words_data = []
        self.setCursor(Qt.ArrowCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._last_dragged_id = -1
        # Eliminate system background erase and double-buffering compositing stalls on X11/Linux
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)

        # Selection & marking state (marquee box + brush + linear text select)
        self._is_box_selecting = False
        self._selection_start_pos = None
        self._selection_current_pos = None
        self._active_box_btn = None
        self._is_painting = False
        self._active_paint_btn = None
        self._is_text_selecting = False
        self._active_text_btn = None
        self._text_selection_start_word_id = None
        self._text_selection_current_word_id = None
        self._current_undo_action = None
        self._inline_container = None
        self._inline_editor = None
        self._inline_edit_word = None
        self._inline_committing = False
        self._located_word_id = None
        self._located_timer = QTimer(self)
        self._located_timer.setSingleShot(True)
        self._located_timer.setInterval(1800)
        self._located_timer.timeout.connect(self._clear_located_word_highlight)
        self.manual_edits = {}

        # Viewport culling & spatial index caches (Point 12B)
        self._cached_visible_words = []
        self._hidden_marker_hitboxes = []
        self._hovered_hidden_marker_idx = -1
        self._last_hidden_tip_key = None
        self._y_bucket_h = 256
        self._y_buckets = {}
        self._hidden_y_buckets = {}
        self._separator_ys = []
        self._vis_id_to_idx = {}
        self._words_id_to_idx = {}
        self._spatial_index_sig = None
        self._brush_auto_cut_set = None

        # word id -> 'cut' (next Assemble drops it) or 'jump' (a pause before it is cut out)
        self._cut_preview = {}

        # Cached fonts, metrics, and preferences to eliminate disk I/O in paint/layout
        self._cached_prefs = {}
        self._cached_editor_font = None
        self._cached_bold_font = None
        self._cached_metrics = None
        self._cached_ts_font = None
        self._cached_ts_metrics = None
        self._cached_space_w = 0
        self._cached_line_height = 0

        # Streamed chunk transcription engine state
        self._is_streaming = False
        self._target_streamed_words = []
        self._stream_timer = QTimer(self)
        self._stream_timer.setInterval(33)
        self._stream_timer.timeout.connect(self._process_streaming_tick)


__all__ = [
    "TranscriptionCanvas",
    "merge_manual_marks_into_words",
    "_InlineWordEdit",
]
