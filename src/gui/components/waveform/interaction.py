#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: waveform/interaction.py
ROLE: WaveformInteractionMixin (wheel, mouse, drag, hit-test, context menu, hover tooltips)
"""

from __future__ import annotations

import bisect
import copy
import html
import math
import os
import sys
import time
from typing import Optional, List, Dict, Any, Tuple

import numpy as np
from PySide6.QtCore import Qt, QRectF, QPointF, QPoint, QLineF, Signal, QThread, QTimer, QSize
from PySide6.QtGui import (
    QPainter,
    QColor,
    QPen,
    QBrush,
    QPainterPath,
    QPixmap,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget, QSizePolicy, QMenu

import config
from engine.waveform import WaveformPeaks, WaveformExtractor
from gui.utils import get_vector_icon, get_vector_pixmap
from osdoc import log_info, log_error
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

class WaveformInteractionMixin:
    """Pointer, wheel, context-menu & hover mixin for WaveformTimelineWidget."""

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        sb_h = config.S(8)
        m_x = config.S(8)
        if hasattr(self, 'scrollbar'):
            self.scrollbar.setGeometry(
                m_x,
                self.height() - sb_h - config.S(2),
                max(10, self.width() - 2 * m_x),
                sb_h,
            )
            self._sync_scrollbar()
        self._needs_pixmap_rebuild = True

    def wheelEvent(self, event) -> None:
        """
        DaVinci Resolve Official Reference Manual Wheel Controls (2A):
        - Alt + Wheel (macOS Option + Wheel): Horizontal Zoom centered on cursor
          (NOTE: Qt6 swaps vertical wheel into angleDelta().x() when Alt is held on Linux/macOS,
          so we ALWAYS read wheel_delta = dy if dy != 0 else dx!)
        - Shift + Wheel: Vertical Track / Clip Height Zoom inside the timeline workspace
        - Ctrl + Wheel / plain Wheel / horizontal trackpad: Horizontal Pan left/right
        """
        dy = event.angleDelta().y()
        dx = event.angleDelta().x()
        wheel_delta = dy if dy != 0 else dx
        if wheel_delta == 0 or self._duration <= 0:
            return

        self._hide_bw_tooltip()
        mods = event.modifiers()

        # 1. Shift + Wheel -> Vertical Audio Track Height Zoom (DaVinci Resolve 1:1)
        if (mods & Qt.ShiftModifier) and not (mods & Qt.ControlModifier):
            steps = wheel_delta / 120.0
            self.adjust_track_height(steps * float(config.S(16)))
            event.accept()
            return

        # 2. Alt + Wheel -> Horizontal Zoom centered at cursor (DaVinci Resolve 1:1; NEVER breaks Keep centered!)
        if mods & Qt.AltModifier:
            clip_rect = self._get_clip_rect()
            pos_x = event.position().x()
            rx = clip_rect.x()
            rw = clip_rect.width()
            vis_dur = self.visible_duration()
            cursor_ratio = max(0.0, min(1.0, (pos_x - rx) / max(1.0, rw)))
            t_cursor = self._view_start_time + cursor_ratio * vis_dur

            steps = wheel_delta / 120.0
            factor = 1.28 ** steps
            self.set_zoom(self._zoom_level * factor, center_time=t_cursor)
            event.accept()
            return

        # 3. Ctrl + Wheel / plain Wheel / horizontal trackpad -> Horizontal Pan (2A)
        pan_delta = dx if (dx != 0 and abs(dx) >= abs(dy)) else dy
        if pan_delta == 0:
            return
        vis_dur = self.visible_duration()
        if self._zoom_level > 1.01:
            steps = pan_delta / 120.0
            pan_s = -(steps * vis_dur * 0.14)
            self.scroll_to_time(self._view_start_time + pan_s)
            self._on_user_manual_viewport_nav()
        event.accept()

    def keyPressEvent(self, event) -> None:
        # Timeline shortcuts are handled solely by configurable Settings QShortcuts
        # in BadWordsGUI so user remappings never collide with hardcoded keys.
        super().keyPressEvent(event)


    def _hit_word_span_at(self, pos: QPointF) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Returns (word_idx, word_dict) if cursor is over a visible word span or close to its trailing end."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None
        pad = float(config.S(12))
        for rect, w_idx, w_obj in self._word_span_hitboxes:
            if rect.adjusted(-2.0, 0.0, pad, 0.0).contains(pos):
                return (w_idx, w_obj)
        return None

    def _hit_silence_span_at(self, pos: QPointF) -> Optional[Dict[str, Any]]:
        """Returns active silence segment dict if cursor is inside a silence_cut or silence_mark block."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None
        for rect, seg in self._silence_span_hitboxes:
            if rect.contains(pos):
                return seg
        return None

    def _hit_suppressed_span_at(self, pos: QPointF) -> Optional[Dict[str, Any]]:
        """Returns suppressed silence override dict if cursor is over a kept-audio suppressed silence span."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None
        for rect, ov in self._suppressed_span_hitboxes:
            if rect.adjusted(-2.0, -4.0, 2.0, 0.0).contains(pos):
                return ov
        return None

    def _hit_hidden_word_at(self, pos: QPointF) -> Optional[Dict[str, Any]]:
        """Returns hidden-word entry dict if cursor is over a bottom-edge hidden-word dashed cue."""
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None
        for rect, entry in self._hidden_word_hitboxes:
            if rect.adjusted(-2.0, -4.0, 2.0, 2.0).contains(pos):
                return entry
        return None

    def _hit_test_boundary(self, pos: QPointF) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Returns ('padlock'|'line', handle) if cursor hits an ABOVE-waveform padlock or a clip boundary line."""
        # 1. Check ABOVE-waveform padlock badges first (inside Top Ruler lane!)
        for rect, handle in self._padlock_hitboxes:
            if rect.contains(pos):
                return ("padlock", handle)

        # 2. Check boundary lines inside the clip ribbon with generous 10px targeting
        clip_rect = self._get_clip_rect()
        if not clip_rect.contains(pos):
            return None

        best_dist = float(config.S(10))
        best_handle: Optional[Dict[str, Any]] = None
        for hx, handle in self._line_hitboxes:
            dist = abs(pos.x() - hx)
            if dist <= best_dist:
                best_dist = dist
                best_handle = handle
        if best_handle is not None:
            return ("line", best_handle)
        return None

    def _show_word_in_transcript(self, word_obj: Optional[Dict[str, Any]]) -> None:
        """Scrolls the transcript view directly to word_obj and flashes a visual highlight."""
        if not word_obj:
            return
        self.show_in_transcript_requested.emit(word_obj)
        mw = self.main_window
        if mw is not None and hasattr(mw, "scroll_to_word_in_transcript"):
            mw.scroll_to_word_in_transcript(word_obj)
        elif mw is not None and hasattr(mw, "text_canvas") and hasattr(mw.text_canvas, "scroll_and_highlight_word"):
            mw.text_canvas.scroll_and_highlight_word(word_obj)

    def build_boundary_context_menu(
        self,
        handle: Optional[Dict[str, Any]] = None,
        word_obj: Optional[Dict[str, Any]] = None,
        silence_seg: Optional[Dict[str, Any]] = None,
        suppressed_ov: Optional[Dict[str, Any]] = None,
        click_time_s: Optional[float] = None,
        hidden_entry: Optional[Dict[str, Any]] = None,
    ) -> QMenu:
        """Builds dark BadWords context menu for waveform silence blocks, boundary lines, padlocks, and word spans."""
        menu = QMenu(self)
        menu.setObjectName("WaveformBoundaryMenu")
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: #1e1e1e;
                color: #e6e6e6;
                border: 1px solid #323232;
                border-radius: {config.S(6)}px;
                padding: {config.S(4)}px;
            }}
            QMenu::item {{
                padding: {config.S(6)}px {config.S(14)}px;
                border-radius: {config.S(4)}px;
            }}
            QMenu::item:selected {{
                background-color: #273b2f;
                color: #ffffff;
            }}
            QMenu::item:disabled {{
                color: #666666;
            }}
            QMenu::separator {{
                height: 1px;
                background: #2c2c2c;
                margin: {config.S(4)}px {config.S(6)}px;
            }}
        """)

        mw = self.main_window
        txt_fn = getattr(mw, "txt", lambda _k, d="": d)

        # Resolve silence target from either direct silence handle or clicked silence block
        if handle is not None and handle.get("is_silence"):
            silence_seg = handle.get("silence_seg") or silence_seg
        target_word = word_obj or (handle.get("primary_word") if (handle and not handle.get("is_silence")) else None)

        # Case 1: Active silence block (cut or mark)
        if silence_seg is not None:
            ov_id = silence_seg.get("silence_override_id")
            ov_mode = silence_seg.get("silence_override_mode")
            is_locked = bool(silence_seg.get("silence_locked", False))

            lock_lbl = (
                txt_fn("ctx_unlock_silence", "Unlock silence block")
                if is_locked
                else txt_fn("ctx_lock_silence", "Lock silence block")
            )
            act_slock = menu.addAction(lock_lbl)
            act_slock.setData("toggle_silence_lock")
            act_slock.triggered.connect(lambda _=False, s=silence_seg: self.toggle_lock_silence_segment(s))

            if ov_mode == "manual" and ov_id:
                act_rm = menu.addAction(txt_fn("ctx_remove_manual_silence", "Remove manual silence block"))
                act_rm.setData("remove_manual_silence")
                act_rm.triggered.connect(lambda _=False, oid=ov_id: self.reset_silence_override(oid))
            else:
                sup_key = "ctx_unmark_silence" if self._silence_mark_mode else "ctx_keep_silence_audio"
                sup_def = "Don't mark this silence" if self._silence_mark_mode else "Keep this audio (don't cut silence)"
                act_sup = menu.addAction(txt_fn(sup_key, sup_def))
                act_sup.setData("suppress_silence")
                act_sup.triggered.connect(lambda _=False, s=silence_seg: self.suppress_silence_segment(s))

                if ov_mode == "edited" and ov_id:
                    act_sreset = menu.addAction(txt_fn("ctx_reset_silence_auto", "Reset to automatic silence"))
                    act_sreset.setData("reset_silence_override")
                    act_sreset.triggered.connect(lambda _=False, oid=ov_id: self.reset_silence_override(oid))

        # Case 2: Suppressed silence region (kept green audio with dashed cue)
        elif suppressed_ov is not None:
            ov_id = suppressed_ov.get("id")
            if ov_id:
                act_rest = menu.addAction(txt_fn("ctx_restore_silence_auto", "Restore automatic silence"))
                act_rest.setData("restore_suppressed_silence")
                act_rest.triggered.connect(lambda _=False, oid=ov_id: self.restore_suppressed_silence(oid))

        # Case 2.5: Hidden-from-text word dashed cue on bottom edge
        if hidden_entry is not None and hidden_entry.get("id"):
            if menu.actions():
                menu.addSeparator()
            canvas = getattr(mw, "text_canvas", None) if mw is not None else None
            canvas_locked = bool(
                canvas is not None
                and hasattr(canvas, "_is_word_edit_locked_streaming")
                and canvas._is_word_edit_locked_streaming()
            )
            is_transcribing = bool(
                (mw and getattr(mw, "_is_live_transcribing", False))
                or canvas_locked
            )
            h_txt = str(hidden_entry.get("text", "")).strip() or "(...)"
            if len(h_txt) > 22:
                h_txt = h_txt[:21] + "..."
            rest_tpl = txt_fn("ctx_restore_word", 'Restore "{word}" to transcript')
            rest_lbl = rest_tpl.replace("{word}", h_txt) if "{word}" in rest_tpl else f"{rest_tpl}: {h_txt}"
            act_rh = menu.addAction(
                get_vector_icon("restore", size=max(12, config.S(14)), color="#5ce192"),
                rest_lbl,
            )
            act_rh.setData("restore_hidden_word")
            act_rh.setEnabled(not is_transcribing)

            def _restore_hidden(_=False, eid=hidden_entry.get("id")):
                mw_in = self.main_window
                if mw_in is not None and hasattr(mw_in, "text_canvas") and hasattr(mw_in.text_canvas, "restore_hidden_word"):
                    mw_in.text_canvas.restore_hidden_word(eid)

            act_rh.triggered.connect(_restore_hidden)

        # Case 3: Word span / word boundary actions
        if target_word is not None and silence_seg is None:
            if menu.actions():
                menu.addSeparator()
            word_txt = str(target_word.get("text", "")).strip() or "(...)"
            if len(word_txt) > 22:
                word_txt = word_txt[:21] + "..."
            show_tpl = txt_fn("ctx_show_in_transcript", "Show '{word}' in transcript")
            show_lbl = show_tpl.replace("{word}", word_txt) if "{word}" in show_tpl else f"{show_tpl}: {word_txt}"
            act_show = menu.addAction(show_lbl)
            act_show.setData("show_in_transcript")
            act_show.triggered.connect(lambda _=False, w=target_word: self._show_word_in_transcript(w))

        if handle is not None and not handle.get("is_silence"):
            if menu.actions():
                menu.addSeparator()
            is_locked = bool(handle.get("is_locked"))
            lock_lbl = (
                txt_fn("ctx_unlock_boundary", "Unlock boundary")
                if is_locked
                else txt_fn("ctx_lock_boundary", "Lock boundary")
            )
            act_lock = menu.addAction(lock_lbl)
            act_lock.setData("toggle_lock")
            act_lock.triggered.connect(lambda _=False, h=handle: self._toggle_padlock_handle(h))

            can_reset = self._handle_can_reset(handle)
            act_reset = menu.addAction(txt_fn("ctx_reset_word_timing", "Reset boundary to BadWords default"))
            act_reset.setData("reset_timing")
            act_reset.setEnabled(can_reset)
            act_reset.triggered.connect(lambda _=False, h=handle: self.reset_boundary_to_original(h))

        # Case 4: Add manual silence block on any non-silence area
        if silence_seg is None and suppressed_ov is None and click_time_s is not None and self._words_data:
            if menu.actions():
                menu.addSeparator()
            act_add_sil = menu.addAction(txt_fn("ctx_add_silence_here", "Add silence block here"))
            act_add_sil.setData("add_manual_silence")
            act_add_sil.triggered.connect(lambda _=False, ct=click_time_s: self.add_manual_silence_at(ct))

        if menu.actions():
            menu.addSeparator()
        act_fit = menu.addAction(txt_fn("ctx_zoom_fit", "Zoom to fit (Shift+Z)"))
        act_fit.setData("zoom_fit")
        act_fit.triggered.connect(self.zoom_fit)
        return menu

    def mousePressEvent(self, event) -> None:
        self._hide_bw_tooltip()
        pos = event.position()

        # Middle Mouse Button -> smooth 1:1 horizontal pan anywhere
        if event.button() == Qt.MiddleButton and self._duration > 0 and self._zoom_level > 1.01:
            self._is_panning = True
            self._pan_start_x = pos.x()
            self._pan_start_view_t = self._view_start_time
            self._on_user_manual_viewport_nav()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return

        # Right Mouse Button -> Context menu for silence block / suppressed silence / boundary / word / add silence
        if event.button() == Qt.RightButton and self._duration > 0:
            is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
            if not is_transcribing:
                hit = self._hit_test_boundary(pos)
                handle = hit[1] if hit is not None else None
                silence_seg = handle.get("silence_seg") if (handle and handle.get("is_silence")) else self._hit_silence_span_at(pos)
                suppressed_ov = None if silence_seg is not None else self._hit_suppressed_span_at(pos)
                hidden_entry = self._hit_hidden_word_at(pos)
                span = self._hit_word_span_at(pos)
                word_obj = (
                    handle.get("primary_word")
                    if (handle is not None and not handle.get("is_silence"))
                    else (span[1] if span is not None else None)
                )
                clip_rect = self._get_clip_rect()
                click_t = None
                if clip_rect.contains(pos) and clip_rect.width() > 0:
                    vis_dur = self.visible_duration()
                    click_t = max(0.0, min(self._duration, self._view_start_time + ((pos.x() - clip_rect.x()) / clip_rect.width()) * vis_dur))
                menu = self.build_boundary_context_menu(
                    handle=handle,
                    word_obj=word_obj,
                    silence_seg=silence_seg,
                    suppressed_ov=suppressed_ov,
                    click_time_s=click_t,
                    hidden_entry=hidden_entry,
                )
                g_pos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                menu.exec(g_pos)
                event.accept()
                return

        if event.button() == Qt.LeftButton and self._duration > 0:
            ruler_rect = self._get_ruler_rect()
            clip_rect = self._get_clip_rect()
            is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))

            # 1. Check ABOVE-waveform padlock click first (inside ruler lane)
            if not is_transcribing:
                hit = self._hit_test_boundary(pos)
                if hit is not None:
                    kind, handle = hit
                    if kind == "padlock":
                        self._toggle_padlock_handle(handle)
                        event.accept()
                        return
                    if kind == "line":
                        # Hard-lock protection: locked boundaries CANNOT be moved by anyone until explicitly unlocked
                        if handle.get("is_locked"):
                            event.accept()
                            return
                        self._auto_lock_timer.stop()
                        if handle.get("is_silence"):
                            pre_sil = copy.deepcopy(self._get_silence_overrides())
                            self._active_drag = {
                                "handle": handle,
                                "pre_silence": pre_sil,
                                "moved": False,
                                "press_x": pos.x(),
                            }
                        else:
                            pre_snap = self._capture_timing_undo(handle["targets"], extra_words=self._handle_extra_undo_words(handle))
                            self._active_drag = {
                                "handle": handle,
                                "pre_undo": pre_snap,
                                "moved": False,
                                "press_x": pos.x(),
                            }
                        self._snap_indicator = None
                        self.setCursor(Qt.SplitHCursor)
                        event.accept()
                        return

            # 2. Clicking anywhere in Top Ruler OR workspace/clip ribbon scrubs/jumps playhead smoothly
            work_rect = self._get_work_rect()
            if ruler_rect.contains(pos) or work_rect.contains(pos) or clip_rect.contains(pos):
                self._is_scrubbing = True
                self.scrub_started.emit()
                is_jump = bool(event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))
                self._update_from_mouse_x(pos.x(), sync_resolve=is_jump)
                event.accept()
                return

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        pos_x = pos.x()
        self._hover_pos = pos
        ruler_rect = self._get_ruler_rect()
        work_rect = self._get_work_rect()
        clip_rect = self._get_clip_rect()

        # 1. Active MMB smooth 1:1 pan
        if self._is_panning and self._duration > 0:
            rw = max(1.0, clip_rect.width())
            vis_dur = self.visible_duration()
            dt = -((pos_x - self._pan_start_x) / rw) * vis_dur
            self.scroll_to_time(self._pan_start_view_t + dt)
            self._on_user_manual_viewport_nav()
            self.setCursor(Qt.ClosedHandCursor)
            return

        # 2. Active boundary drag (zero-lag 60-144 FPS + magnetic snapping; hold Alt to bypass snap)
        if self._active_drag is not None and self._duration > 0:
            if not self._active_drag.get("moved"):
                # INVARIANT (Point 14): Do not mutate timestamps or create meta_silence_overrides
                # on sub-pixel (< 1.0px) click jitter before an actual drag begins.
                if abs(pos_x - self._active_drag["press_x"]) < 1.0:
                    return
                self._active_drag["moved"] = True
            rw = max(1.0, clip_rect.width())
            vis_dur = self.visible_duration()
            raw_t = self._view_start_time + ((pos_x - clip_rect.x()) / rw) * vis_dur
            bypass_snap = bool(event.modifiers() & (Qt.AltModifier | Qt.ShiftModifier))
            snapped_t, snap_info = self._snap_boundary_time(
                self._active_drag["handle"], raw_t, vis_dur, rw, bypass_snap=bypass_snap
            )
            self._snap_indicator = snap_info
            self._apply_handle_time(
                self._active_drag["handle"],
                snapped_t,
                arm_grace=True,
                defer_recalc=True,
            )
            self._hover_x = pos_x
            self.setCursor(Qt.SplitHCursor)
            return

        # 3. Active playhead scrubbing
        if self._is_scrubbing and self._duration > 0:
            self._hover_x = pos_x
            self._update_from_mouse_x(pos_x, sync_resolve=False)
            return

        # 3.5. Active hold-C cursor following (smooth 60-144 FPS visual + 16ms throttled seek)
        if getattr(self, "_cursor_follow_active", False) and self._duration > 0:
            in_tl = ruler_rect.contains(pos) or work_rect.contains(pos) or clip_rect.contains(pos)
            if in_tl:
                self._hover_x = pos_x
                self._apply_cursor_follow_x(pos_x)
                self.setCursor(Qt.PointingHandCursor if ruler_rect.contains(pos) else Qt.ArrowCursor)
                return

        # 4. Hover inspection (padlocks in ruler, boundary lines & 1A word/suppressed spans in clip, background scrub line)
        in_interactive = ruler_rect.contains(pos) or work_rect.contains(pos) or clip_rect.contains(pos)
        if in_interactive:
            self._hover_x = pos_x if (clip_rect.contains(pos) or work_rect.contains(pos) or ruler_rect.contains(pos)) else None
            is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
            old_word_idx = self._hover_word_idx
            old_sup_id = self._hover_suppressed_id
            old_hid_id = self._hover_hidden_word_id
            span = None if is_transcribing else self._hit_word_span_at(pos)
            self._hover_word_idx = span[0] if span is not None else None
            sup_ov = None if is_transcribing else self._hit_suppressed_span_at(pos)
            self._hover_suppressed_id = sup_ov.get("id") if sup_ov is not None else None
            hid_ov = None if is_transcribing else self._hit_hidden_word_at(pos)
            self._hover_hidden_word_id = hid_ov.get("id") if hid_ov is not None else None

            hit = None if is_transcribing else self._hit_test_boundary(pos)
            if hit is not None:
                hkind, handle = hit
                self._hover_handle = {"kind": hkind, "handle": handle}
                if not handle.get("is_silence"):
                    self._hover_word_idx = int(handle.get("idx", self._hover_word_idx or 0))
                if hkind == "padlock":
                    self.setCursor(Qt.PointingHandCursor)
                elif handle.get("is_locked"):
                    self.setCursor(Qt.ArrowCursor)
                else:
                    self.setCursor(Qt.SplitHCursor)
                g_pt = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                tip_key = f"{hkind}:{handle['id']}:{handle.get('is_locked')}:{handle.get('is_edited')}"
                self._schedule_bw_tooltip(tip_key, self._boundary_tooltip(handle, hkind == "padlock"), g_pt)
            elif hid_ov is not None:
                self._hover_handle = None
                self.setCursor(Qt.PointingHandCursor)
                g_pt = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                mw = self.main_window
                txt_fn = getattr(mw, "txt", lambda _k, d="": d)
                h_txt = str(hid_ov.get("text", "")).strip() or "(...)"
                if len(h_txt) > 36:
                    h_txt = h_txt[:35] + "..."
                tpl = txt_fn(
                    "tt_waveform_hidden_word",
                    'Hidden from text (audio unchanged): "{text}" - right-click to restore',
                )
                self._schedule_bw_tooltip(
                    f"hid:{hid_ov.get('id')}",
                    tpl.replace("{text}", html.escape(h_txt)),
                    g_pt,
                )
            elif sup_ov is not None:
                self._hover_handle = None
                self.setCursor(Qt.ArrowCursor)
                g_pt = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                mw = self.main_window
                txt_fn = getattr(mw, "txt", lambda _k, d="": d)
                self._schedule_bw_tooltip(
                    f"sup:{sup_ov.get('id')}",
                    txt_fn("tt_silence_suppressed", "Kept audio (silence disabled) - right-click to restore automatic silence"),
                    g_pt,
                )
            else:
                if self._hover_handle is not None or old_sup_id is not None or old_hid_id is not None:
                    self._hover_handle = None
                    self._hide_bw_tooltip()
                elif old_word_idx != self._hover_word_idx:
                    self._hide_bw_tooltip()
                self.setCursor(Qt.PointingHandCursor if ruler_rect.contains(pos) else Qt.ArrowCursor)
            self.update()
        else:
            changed = (
                (self._hover_x is not None)
                or (self._hover_handle is not None)
                or (self._hover_word_idx is not None)
                or (self._hover_suppressed_id is not None)
                or (self._hover_hidden_word_id is not None)
            )
            self._hover_x = None
            self._hover_word_idx = None
            self._hover_suppressed_id = None
            self._hover_hidden_word_id = None
            if self._hover_handle is not None:
                self._hover_handle = None
            self._hide_bw_tooltip()
            self.setCursor(Qt.ArrowCursor)
            if changed:
                self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MiddleButton and self._is_panning:
            self._is_panning = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
            return

        if event.button() == Qt.LeftButton and self._active_drag is not None:
            drag = self._active_drag
            self._active_drag = None
            self._snap_indicator = None
            if drag.get("moved"):
                if drag["handle"].get("is_silence"):
                    self._push_silence_undo(drag.get("pre_silence") or [])
                else:
                    self._push_timing_undo(drag.get("pre_undo") or {})
                self._finalize_drag_timing()
            else:
                self.update()
            hit = self._hit_test_boundary(event.position())
            self.setCursor(
                Qt.SplitHCursor if (hit and hit[0] == "line" and not hit[1].get("is_locked")) else Qt.ArrowCursor
            )
            event.accept()
            return

        if event.button() == Qt.LeftButton and self._is_scrubbing:
            self._is_scrubbing = False
            self.scrub_finished.emit()
            if self._duration > 0:
                is_jump = bool(event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))
                self._update_from_mouse_x(event.position().x(), sync_resolve=is_jump)
            clip_rect = self._get_clip_rect()
            ruler_rect = self._get_ruler_rect()
            if not (clip_rect.contains(event.position()) or ruler_rect.contains(event.position())):
                self._hover_x = None
            self.update()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hide_bw_tooltip()
        if not self._is_scrubbing and self._active_drag is None and not self._is_panning:
            changed = (
                (self._hover_x is not None)
                or (self._hover_handle is not None)
                or (self._hover_word_idx is not None)
                or (self._hover_suppressed_id is not None)
                or (self._hover_hidden_word_id is not None)
            )
            self._hover_x = None
            self._hover_pos = None
            self._hover_handle = None
            self._hover_word_idx = None
            self._hover_suppressed_id = None
            self._hover_hidden_word_id = None
            self.setCursor(Qt.ArrowCursor)
            if changed:
                self.update()

    def _update_from_mouse_x(self, mouse_x: float, sync_resolve: bool = False) -> None:
        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        rw = clip_rect.width()
        if rw <= 0 or self._duration <= 0:
            return

        vis_dur = self.visible_duration()
        pct = max(0.0, min(1.0, (mouse_x - rx) / rw))
        target_t = self._view_start_time + (pct * vis_dur)
        target_t = max(0.0, min(self._duration, target_t))

        is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
        if is_transcribing and self._transcribed_until_s is not None:
            target_t = min(self._transcribed_until_s, target_t)
        self._playhead_time = target_t
        self.update()

        # Local immediate seek (60-144 FPS playback / video frame update)
        self.seek_requested.emit(target_t, sync_resolve)

        # DaVinci Resolve seek: ONLY when explicit shortcut (Ctrl + click) was triggered!
        if sync_resolve and self.main_window and hasattr(self.main_window, "_jump_playhead"):
            self.main_window._jump_playhead(target_t)

