#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: waveform/painter.py
ROLE: WaveformPainterMixin (ruler, cached silhouette, Point 12B coalescing, padlocks)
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

class WaveformPainterMixin:
    """Rendering mixin for WaveformTimelineWidget."""

    def _get_ruler_rect(self) -> QRectF:
        """Top Time Ruler + dedicated Padlock Lane sitting cleanly above the waveform workspace."""
        m_x = float(config.S(8))
        ruler_h = float(config.S(36))
        available_w = max(10.0, float(self.width()) - 2.0 * m_x)
        return QRectF(m_x, float(config.S(2)), available_w, ruler_h)

    def _get_work_rect(self) -> QRectF:
        """Full timeline workspace area between the bottom of the time ruler and the horizontal scrollbar."""
        m_x = float(config.S(8))
        h = float(self.height())
        ruler = self._get_ruler_rect()
        work_top = ruler.bottom() + float(config.S(4))
        sb_h = float(config.S(14)) if (hasattr(self, "scrollbar") and self.scrollbar.isVisible()) else float(config.S(6))
        avail_h = max(float(config.S(44)), h - work_top - sb_h)
        available_w = max(10.0, float(self.width()) - 2.0 * m_x)
        return QRectF(m_x, work_top, available_w, avail_h)

    def _get_clip_rect(self) -> QRectF:
        """
        Calculates the vertically centered Fairlight audio clip ribbon inside the workspace.
        Expanded/shrunk symmetrically around the vertical center via Shift+Scroll.
        """
        work_rect = self._get_work_rect()
        desired_h = float(max(config.S(54), getattr(self, "_track_clip_height", config.S(112))))
        clip_h = min(work_rect.height(), desired_h)
        clip_y = work_rect.top() + (work_rect.height() - clip_h) / 2.0
        return QRectF(work_rect.x(), clip_y, work_rect.width(), clip_h)

    def _paint_time_ruler(
        self,
        painter: QPainter,
        ruler_rect: QRectF,
        vis_dur: float,
        t_start: float,
        work_rect: Optional[QRectF] = None,
    ) -> None:
        """Renders crisp NLE time ruler ticks/labels AND subtle vertical background grid lines across the timeline."""
        rx = ruler_rect.x()
        ry = ruler_rect.y()
        rw = ruler_rect.width()
        rh = ruler_rect.height()

        # Neutral dark charcoal ruler strip matching BadWords palette (#151515 / #2a2a2a)
        painter.fillRect(QRectF(0.0, 0.0, float(self.width()), ruler_rect.bottom() + 1.0), QColor("#151515"))
        painter.setPen(QPen(QColor("#2a2a2a"), 1.0))
        painter.drawLine(QPointF(0.0, ruler_rect.bottom() + 1.0), QPointF(float(self.width()), ruler_rect.bottom() + 1.0))

        if self._duration <= 0 or vis_dur <= 0 or rw <= 20:
            return

        # Choose clean NLE major tick interval based on pixels per second
        px_per_sec = rw / vis_dur
        min_major_px = float(config.S(78))
        major_step, minor_divs = choose_ruler_step(px_per_sec, min_major_px)
        minor_step = major_step / float(minor_divs)

        ctrl_right_guard = rx + rw - float(config.S(4))

        ruler_font = config.make_font("JetBrains Mono", 7.2)
        if not ruler_font.exactMatch():
            ruler_font = config.make_font("Consolas", 7.2)
        painter.setFont(ruler_font)
        fm = painter.fontMetrics()

        first_minor = math.floor(t_start / minor_step) * minor_step
        t_end = t_start + vis_dur
        n_ticks = int(math.ceil((t_end - first_minor) / minor_step)) + 2
        n_ticks = min(n_ticks, 600)

        minor_pen = QPen(QColor("#2e2e2e"), 1.0)
        major_pen = QPen(QColor("#4e4e4e"), 1.0)
        bg_major_pen = QPen(QColor(255, 255, 255, 14), 1.0)
        grid_top = ruler_rect.bottom() + 2.0
        grid_bot = work_rect.bottom() if work_rect is not None else float(self.height()) - float(config.S(6))
        label_col = QColor("#8e8e8e")
        last_lbl_right = -1e9

        for k in range(n_ticks):
            tick_t = first_minor + k * minor_step
            if tick_t < t_start - 1e-6 or tick_t > t_end + 1e-6:
                continue
            tx = rx + ((tick_t - t_start) / vis_dur) * rw
            if tx < rx or tx > rx + rw:
                continue
            ratio_major = tick_t / major_step
            is_major = abs(ratio_major - round(ratio_major)) < 1e-3

            if is_major:
                # Subtle background grid line spanning the timeline workspace on major ticks only (clean, uncrowded)
                if grid_bot > grid_top:
                    painter.setPen(bg_major_pen)
                    painter.drawLine(QPointF(tx, grid_top), QPointF(tx, grid_bot))
                painter.setPen(major_pen)
                painter.drawLine(QPointF(tx, ry + rh - float(config.S(8))), QPointF(tx, ry + rh))
                if tx + float(config.S(34)) < ctrl_right_guard and tx >= last_lbl_right + float(config.S(6)):
                    t_pos = max(0.0, tick_t)
                    mm = int(t_pos // 60)
                    ss = t_pos - mm * 60.0
                    if major_step < 1.0:
                        lbl = f"{mm:02d}:{ss:04.1f}" if major_step >= 0.1 else f"{mm:02d}:{ss:05.2f}"
                    else:
                        lbl = f"{mm:02d}:{int(round(ss)) % 60:02d}"
                        if int(round(ss)) >= 60:
                            lbl = f"{mm + 1:02d}:00"
                    tw = float(fm.horizontalAdvance(lbl))
                    painter.setPen(label_col)
                    painter.drawText(QPointF(tx + float(config.S(3)), ry + float(config.S(10))), lbl)
                    last_lbl_right = tx + float(config.S(3)) + tw
            else:
                painter.setPen(minor_pen)
                painter.drawLine(QPointF(tx, ry + rh - float(config.S(4))), QPointF(tx, ry + rh))

    def _rebuild_waveform_pixmap(self) -> None:
        """
        Pre-renders the Time Ruler, background grid, Fairlight clip background, vectorized NumPy waveform
        silhouette, cut hatching, and bottom clip badge into a QPixmap.
        Caches horizontal backdrop & unit-height waveform silhouette separately so vertical Shift+Scroll
        executes in <1ms without re-running NumPy reduction or QPolygonF construction.
        """
        w = max(1, self.width())
        h = max(1, self.height())
        dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 1.0

        pixmap = QPixmap(int(w * dpr), int(h * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        ruler_rect = self._get_ruler_rect()
        work_rect = self._get_work_rect()
        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()
        radius = float(config.S(4))

        vis_dur = self.visible_duration()
        t_start = self._view_start_time
        t_end = t_start + vis_dur

        # 1. Neutral dark charcoal timeline track well + Top Time Ruler + Background Grid (cached horizontally)
        bg_key = (
            w,
            h,
            round(float(dpr), 3),
            round(float(self._duration), 6),
            round(float(t_start), 6),
            round(float(vis_dur), 6),
            int(hasattr(self, "scrollbar") and self.scrollbar.isVisible()),
        )
        if self._bg_backdrop_pixmap is None or self._bg_backdrop_key != bg_key:
            bg_pm = QPixmap(int(w * dpr), int(h * dpr))
            bg_pm.setDevicePixelRatio(dpr)
            bg_pm.fill(Qt.transparent)
            bg_p = QPainter(bg_pm)
            bg_p.setRenderHint(QPainter.Antialiasing, True)
            bg_p.setRenderHint(QPainter.TextAntialiasing, True)
            bg_p.fillRect(QRectF(0, 0, w, h), QColor("#181818"))
            self._paint_time_ruler(bg_p, ruler_rect, vis_dur, t_start, work_rect=work_rect)
            bg_p.end()
            self._bg_backdrop_pixmap = bg_pm
            self._bg_backdrop_key = bg_key
        painter.drawPixmap(0, 0, self._bg_backdrop_pixmap)

        # 2. Fairlight Audio Clip Ribbon
        clip_path = QPainterPath()
        clip_path.addRoundedRect(clip_rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        # 3. Draw Solid Timeline Segments (DaVinci Resolve Style Solid Colors, O(log S + vis) with pixel-LOD coalescing)
        segments = self._timeline_segments
        seg_ends = getattr(self, "_seg_ends", None)
        norm_col = RESOLVE_CLIP_COLORS["normal"]
        if not segments:
            painter.fillRect(clip_rect, norm_col)
            vis_start_idx = 0
        else:
            if seg_ends is None or len(seg_ends) != len(segments):
                seg_ends = [float(s["end_s"]) for s in segments]
                self._seg_ends = seg_ends
            vis_start_idx = bisect.bisect_right(seg_ends, t_start)

            cut_base_col = QColor(36, 38, 42)
            cut_bevel_col = QColor(24, 25, 28)
            norm_rgb = norm_col.rgb()
            cut_base_rgb = cut_base_col.rgb()
            scale_x = rw / vis_dur
            n_segs = len(segments)

            # INVARIANT (Point 12B): Paint continuous normal base fill ONCE, then coalesce overlapping
            # / sub-pixel spans by pixel column so zoomed-out 5h timelines emit <= ~width draw calls
            # instead of 17,500+ alternating fillRect/drawLine/setPen calls (448ms -> <20ms).
            painter.fillRect(clip_rect, norm_col)

            # Cache lighter/darker bevel pens per RGB once
            pen_cache = getattr(self, "_seg_bevel_pen_cache", None)
            if pen_cache is None:
                pen_cache = {}
                self._seg_bevel_pen_cache = pen_cache

            # Draw non-normal spans with column-bucketed deduplication when zoomed out
            dense_thresh = min(int(rw * 0.35), 250)
            is_dense = (n_segs - vis_start_idx) > dense_thresh
            # First quick upper-bound check using bisect on right edge
            if is_dense:
                vis_end_idx = bisect.bisect_right(seg_ends, t_end)
                is_dense = (vis_end_idx - vis_start_idx) > dense_thresh

            if is_dense:
                # Track drawn spans per (is_cut, rgb): collapse adjacent sub-pixel touches into at most ~rw rects
                col_buckets = {}
                for idx_s in range(vis_start_idx, n_segs):
                    seg = segments[idx_s]
                    seg_s = seg["start_s"]
                    if seg_s >= t_end:
                        break
                    seg_e = seg["end_s"]
                    if seg_e <= t_start:
                        continue
                    is_cut = seg["is_cut"]
                    if is_cut:
                        key_rgb = cut_base_rgb
                        cur_col = cut_base_col
                    else:
                        cur_col = seg["color"]
                        key_rgb = cur_col.rgb()
                        if key_rgb == norm_rgb:
                            continue
                    s0 = t_start if seg_s < t_start else seg_s
                    s1 = t_end if seg_e > t_end else seg_e
                    px0 = int((s0 - t_start) * scale_x)
                    px1 = int((s1 - t_start) * scale_x)
                    if px1 < px0:
                        px1 = px0
                    b_info = col_buckets.get(key_rgb)
                    if b_info is None:
                        col_buckets[key_rgb] = [is_cut, cur_col, [[px0, px1]]]
                    else:
                        spans = b_info[2]
                        last_sp = spans[-1]
                        if px0 <= last_sp[1] + 1:
                            if px1 > last_sp[1]:
                                last_sp[1] = px1
                        else:
                            spans.append([px0, px1])

                # Draw non-cut accent colors first, cut slate base last so cut regions always stay muted
                ordered_keys = sorted(col_buckets.keys(), key=lambda k: 1 if col_buckets[k][0] else 0)
                for key_rgb in ordered_keys:
                    is_cut, cur_col, spans = col_buckets[key_rgb]
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(cur_col)
                    for px0, px1 in spans:
                        painter.drawRect(QRectF(rx + px0, ry, max(1.0, float(px1 - px0 + 1)), rh))
                # Single crisp top/bottom bevel pass across clip_rect for zoomed-out timeline
                norm_pens = pen_cache.get(norm_rgb)
                if norm_pens is None:
                    norm_pens = (QPen(norm_col.lighter(112), 1.0), QPen(norm_col.darker(118), 1.0))
                    pen_cache[norm_rgb] = norm_pens
                painter.setPen(norm_pens[0])
                painter.drawLine(QPointF(rx, ry), QPointF(rx + rw, ry))
                painter.setPen(norm_pens[1])
                painter.drawLine(QPointF(rx, ry + rh), QPointF(rx + rw, ry + rh))
            else:
                run_is_cut = False
                run_rgb = None
                run_x0 = 0.0
                run_x1 = 0.0
                run_col = None
                cut_bevel_pen = QPen(cut_bevel_col, 1.0)

                def _flush_solid_run():
                    if run_rgb is None:
                        return
                    rw_span = max(1.0, run_x1 - run_x0)
                    painter.fillRect(QRectF(run_x0, ry, rw_span, rh), run_col)
                    if run_is_cut:
                        painter.setPen(cut_bevel_pen)
                        painter.drawLine(QPointF(run_x0, ry), QPointF(run_x1, ry))
                        painter.drawLine(QPointF(run_x0, ry + rh), QPointF(run_x1, ry + rh))
                    else:
                        pens = pen_cache.get(run_rgb)
                        if pens is None:
                            pens = (QPen(run_col.lighter(112), 1.0), QPen(run_col.darker(118), 1.0))
                            pen_cache[run_rgb] = pens
                        painter.setPen(pens[0])
                        painter.drawLine(QPointF(run_x0, ry), QPointF(run_x1, ry))
                        painter.setPen(pens[1])
                        painter.drawLine(QPointF(run_x0, ry + rh), QPointF(run_x1, ry + rh))

                for idx_s in range(vis_start_idx, n_segs):
                    seg = segments[idx_s]
                    seg_s = seg["start_s"]
                    if seg_s >= t_end:
                        break
                    seg_e = seg["end_s"]
                    if seg_e <= t_start:
                        continue
                    is_cut = seg["is_cut"]
                    if is_cut:
                        cur_rgb = cut_base_rgb
                        cur_col = cut_base_col
                    else:
                        cur_col = seg["color"]
                        cur_rgb = cur_col.rgb()
                        if cur_rgb == norm_rgb:
                            _flush_solid_run()
                            run_rgb = None
                            continue
                    s0 = t_start if seg_s < t_start else seg_s
                    s1 = t_end if seg_e > t_end else seg_e
                    x0 = rx + (s0 - t_start) * scale_x
                    x1 = rx + (s1 - t_start) * scale_x
                    if run_rgb == cur_rgb and run_is_cut == is_cut and x0 <= run_x1 + 0.5:
                        if x1 > run_x1:
                            run_x1 = x1
                    else:
                        _flush_solid_run()
                        run_is_cut = is_cut
                        run_rgb = cur_rgb
                        run_x0 = x0
                        run_x1 = x1
                        run_col = cur_col
                _flush_solid_run()

        # 4. Subtle horizontal audio midline (0dB baseline)
        mid_y = ry + rh / 2.0
        midline_pen = QPen(QColor(22, 54, 38, 140), 1.0, Qt.SolidLine)
        painter.setPen(midline_pen)
        painter.drawLine(QPointF(rx, mid_y), QPointF(rx + rw, mid_y))

        # 5. Cached Vectorized NumPy Waveform Silhouette (rebuilt ONLY on horizontal pan/zoom or width/peaks change)
        if self._peaks is not None and self._peaks.num_points > 0 and self._duration > 0:
            wf_ref_h = max(256, int(work_rect.height()))
            wf_key = (
                id(self._peaks),
                int(self._peaks.num_points),
                int(round(rw)),
                wf_ref_h,
                round(float(dpr), 3),
                round(float(t_start), 6),
                round(float(vis_dur), 6),
            )
            if self._wf_unit_pixmap is None or self._wf_unit_key != wf_key:
                num_cols = max(1, int(rw))
                peaks_max = np.asarray(self._peaks.peaks_max, dtype=np.float32)
                peaks_min = np.asarray(self._peaks.peaks_min, dtype=np.float32)
                cols = np.arange(num_cols, dtype=np.float64)
                x_vals = cols + 0.5
                v_max, v_min = compute_waveform_columns(self._peaks, t_start, t_end, num_cols)

                # Purely visual auto-gain for quiet recordings (zero audio modification):
                # Normal/loud recordings (p99 >= 0.35) stay at 1.0x; quiet mics scale up to 16x
                # so speech peaks are clearly readable on the timeline while silence stays flat.
                peaks_id = id(self._peaks)
                if getattr(self, "_wf_visual_gain_peaks_id", None) != peaks_id:
                    self._wf_visual_gain = compute_visual_gain(peaks_max, peaks_min)
                    self._wf_visual_gain_peaks_id = peaks_id
                vis_gain = float(getattr(self, "_wf_visual_gain", 1.0))

                if vis_gain > 1.001:
                    v_max_vis = np.clip(v_max * vis_gain, -1.0, 1.0)
                    v_min_vis = np.clip(v_min * vis_gain, -1.0, 1.0)
                    quiet_floor = 0.004
                else:
                    v_max_vis = v_max
                    v_min_vis = v_min
                    quiet_floor = 0.002

                abs_max = np.abs(v_max_vis)
                abs_min = np.abs(v_min_vis)
                quiet = (abs_max < quiet_floor) & (abs_min < quiet_floor)
                s_max = np.where(abs_max < 1e-4, 0.0, np.sign(v_max_vis) * np.power(np.maximum(abs_max, 1e-8), 0.65))
                s_min = np.where(abs_min < 1e-4, 0.0, np.sign(v_min_vis) * np.power(np.maximum(abs_min, 1e-8), 0.65))
                s_max = np.where(quiet, 0.003, s_max)
                s_min = np.where(quiet, -0.003, s_min)

                ref_mid_y = float(wf_ref_h) / 2.0
                ref_half_h = (float(wf_ref_h) / 2.0) * 0.64
                y_top = ref_mid_y - (s_max * ref_half_h)
                y_bot = ref_mid_y - (s_min * ref_half_h)
                thin = (y_bot - y_top) < 1.0
                y_top = np.where(thin, ref_mid_y - 0.5, y_top)
                y_bot = np.where(thin, ref_mid_y + 0.5, y_bot)

                x_list = x_vals.tolist()
                yt_list = y_top.tolist()
                yb_list = y_bot.tolist()

                wf_poly = QPolygonF()
                wf_poly.reserve(num_cols * 2)
                for xv, ytv in zip(x_list, yt_list):
                    wf_poly.append(QPointF(xv, ytv))
                for idx_r in range(num_cols - 1, -1, -1):
                    wf_poly.append(QPointF(x_list[idx_r], yb_list[idx_r]))

                wf_pm = QPixmap(int(max(1.0, rw) * dpr), int(wf_ref_h * dpr))
                wf_pm.setDevicePixelRatio(dpr)
                wf_pm.fill(Qt.transparent)
                wp = QPainter(wf_pm)
                wp.setRenderHint(QPainter.Antialiasing, True)
                wp.setPen(Qt.NoPen)
                wp.setBrush(QBrush(QColor("#f0fcf6")))
                wp.drawPolygon(wf_poly)
                wp.end()

                self._wf_unit_pixmap = wf_pm
                self._wf_unit_key = wf_key

            painter.drawPixmap(
                QRectF(rx, ry, rw, rh),
                self._wf_unit_pixmap,
                QRectF(0.0, 0.0, max(1.0, rw) * dpr, float(wf_ref_h) * dpr),
            )
            painter.setPen(QPen(QColor("#f0fcf6"), 1.0))
            painter.drawLine(QPointF(rx, mid_y), QPointF(rx + rw, mid_y))

            # Clean cut overlay: mute waveform to dark slate and apply zoom-dependent progressive hatching
            # Zoom-based smooth Anti-Moiré Level-Of-Detail:
            # - Fully zoomed out (zoom < 1.8): hatching alpha = 0 (100% invisible, perfectly clean matte grey)
            # - Zoom 1.8 to 5.0: hatching alpha smoothly fades in proportionally
            # - Zoom >= 5.0: hatching reaches steady subtle alpha (150 out of 255)
            zoom = float(getattr(self, "_zoom_level", 1.0))
            fade_factor = max(0.0, min(1.0, (zoom - 1.8) / (5.0 - 1.8)))
            hatch_alpha = int(fade_factor * 150)

            n_segs = len(segments)
            mute_col = QColor(36, 38, 42, 190)
            seam_pen = QPen(QColor(48, 50, 56, 220), 1.0)
            if hatch_alpha <= 5:
                # INVARIANT (Point 12B): Zoomed-out fast path merges adjacent/sub-pixel cut spans
                # and eliminates per-segment save/setClipRect/restore (408ms -> <20ms on 5h recordings).
                merged_x0 = None
                merged_x1 = 0.0
                seam_xs = []
                for idx_s in range(vis_start_idx, n_segs):
                    seg = segments[idx_s]
                    seg_s = seg["start_s"]
                    if seg_s >= t_end:
                        break
                    if not seg["is_cut"]:
                        continue
                    seg_e = seg["end_s"]
                    if seg_e <= t_start:
                        continue
                    s0 = t_start if seg_s < t_start else seg_s
                    s1 = t_end if seg_e > t_end else seg_e
                    x0 = rx + ((s0 - t_start) / vis_dur) * rw
                    x1 = rx + ((s1 - t_start) / vis_dur) * rw
                    if (x1 - x0) >= 2.0:
                        seam_xs.append(x0)
                        seam_xs.append(x1)
                    if merged_x0 is None:
                        merged_x0 = x0
                        merged_x1 = x1
                    elif x0 <= merged_x1 + 0.5:
                        if x1 > merged_x1:
                            merged_x1 = x1
                    else:
                        painter.fillRect(QRectF(merged_x0, ry, max(1.0, merged_x1 - merged_x0), rh), mute_col)
                        merged_x0 = x0
                        merged_x1 = x1
                if merged_x0 is not None:
                    painter.fillRect(QRectF(merged_x0, ry, max(1.0, merged_x1 - merged_x0), rh), mute_col)
                if seam_xs:
                    painter.setPen(seam_pen)
                    for sx in seam_xs:
                        painter.drawLine(QPointF(sx, ry), QPointF(sx, ry + rh))
            else:
                step_px = max(4, int(round(config.S(10.0))))
                dpr_key = round(float(dpr), 2)
                hatch_key = (step_px, hatch_alpha, dpr_key)
                hatch_cache = getattr(self, "_hatch_brush_cache", None)
                if hatch_cache is None:
                    hatch_cache = {}
                    self._hatch_brush_cache = hatch_cache
                hatch_brush = hatch_cache.get(hatch_key)
                if hatch_brush is None:
                    tile_px = max(1, int(round(step_px * dpr_key)))
                    tile = QPixmap(tile_px, tile_px)
                    tile.setDevicePixelRatio(dpr_key)
                    tile.fill(Qt.transparent)
                    tp = QPainter(tile)
                    tp.setRenderHint(QPainter.Antialiasing, True)
                    tp.setPen(QPen(QColor(68, 72, 80, hatch_alpha), 1.0, Qt.SolidLine, Qt.FlatCap))
                    s_f = float(step_px)
                    # Draw wrapped 45-degree diagonal lines so the tile repeats seamlessly
                    tp.drawLine(QPointF(-s_f, s_f), QPointF(s_f, -s_f))
                    tp.drawLine(QPointF(0.0, s_f), QPointF(s_f, 0.0))
                    tp.drawLine(QPointF(0.0, 2.0 * s_f), QPointF(2.0 * s_f, 0.0))
                    tp.end()
                    hatch_brush = QBrush(tile)
                    hatch_cache[hatch_key] = hatch_brush

                # Merge touching cut spans & batch paint mute + seamless hatch tile + seam lines (zero per-segment save/clip/restore)
                merged_spans = []
                seam_lines = []
                m_x0 = None
                m_x1 = 0.0
                scale_x_h = rw / vis_dur
                for idx_s in range(vis_start_idx, n_segs):
                    seg = segments[idx_s]
                    seg_s = seg["start_s"]
                    if seg_s >= t_end:
                        break
                    if not seg["is_cut"]:
                        continue
                    seg_e = seg["end_s"]
                    if seg_e <= t_start:
                        continue
                    s0 = t_start if seg_s < t_start else seg_s
                    s1 = t_end if seg_e > t_end else seg_e
                    x0 = rx + (s0 - t_start) * scale_x_h
                    x1 = rx + (s1 - t_start) * scale_x_h
                    seam_lines.append(QLineF(x0, ry, x0, ry + rh))
                    seam_lines.append(QLineF(x1, ry, x1, ry + rh))
                    if m_x0 is None:
                        m_x0 = x0
                        m_x1 = x1
                    elif x0 <= m_x1 + 0.5:
                        if x1 > m_x1:
                            m_x1 = x1
                    else:
                        merged_spans.append(QRectF(m_x0, ry, max(1.0, m_x1 - m_x0), rh))
                        m_x0 = x0
                        m_x1 = x1
                if m_x0 is not None:
                    merged_spans.append(QRectF(m_x0, ry, max(1.0, m_x1 - m_x0), rh))

                if merged_spans:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(mute_col)
                    for sp_rect in merged_spans:
                        painter.drawRect(sp_rect)
                    painter.setBrush(hatch_brush)
                    for sp_rect in merged_spans:
                        painter.drawRect(sp_rect)
                if seam_lines:
                    painter.setPen(seam_pen)
                    painter.drawLines(seam_lines)

            painter.restore()
        else:
            # Subtle waiting text
            painter.setPen(QColor("#4e735b"))
            placeholder_font = config.make_font(config.UI_FONT_NAME, 9, italic=True)
            painter.setFont(placeholder_font)
            txt = self.main_window.txt("lbl_timeline_ready", "A1: Ready for timeline audio") if self.main_window and hasattr(self.main_window, "txt") else "A1: Ready for timeline audio"
            painter.drawText(clip_rect, Qt.AlignCenter, txt)
            painter.restore()

        # Ribbon outer border
        border_pen = QPen(QColor("#245437"), 1.0)
        painter.setPen(border_pen)
        painter.drawPath(clip_path)

        # 6. Multi-Clip Boundaries, Gaps, Rounded Corner Fillets, and Clip Labels
        badge_font = config.make_font(config.UI_FONT_NAME, 8)
        painter.setFont(badge_font)

        if self._clips_layout and len(self._clips_layout) > 0:
            corner_r = float(config.S(3.0))
            bg_notch_col = QColor("#141418")

            for i, clip in enumerate(self._clips_layout):
                c_start = float(clip.get("start_s", clip.get("start", 0.0)))
                c_end = float(clip.get("end_s", clip.get("end", self._duration)))
                c_name = clip.get("name", f"Clip {i+1}")
                if c_end <= t_start or c_start >= t_end:
                    continue

                cx0 = rx + ((max(t_start, c_start) - t_start) / vis_dur) * rw
                cx1 = rx + ((min(t_end, c_end) - t_start) / vis_dur) * rw
                cw = max(2.0, cx1 - cx0)

                # Vertical boundary seam line between clips (visible gap / divider)
                seam_pen = QPen(bg_notch_col, float(config.S(1.8)))
                painter.setPen(seam_pen)
                if c_start > max(0.005, t_start) and cx0 < rx + rw:
                    painter.drawLine(QPointF(cx0, ry), QPointF(cx0, ry + rh))
                if c_end < min(self._duration - 0.005, t_end) and cx1 > rx:
                    painter.drawLine(QPointF(cx1, ry), QPointF(cx1, ry + rh))

                # Delicate rounded corners (fillets) at clip intersections (matching DaVinci Resolve)
                if c_start > max(0.005, t_start) and cx0 < rx + rw:
                    # Top-left fillet of this clip
                    p_tl = QPainterPath()
                    p_tl.moveTo(cx0 + corner_r, ry)
                    p_tl.lineTo(cx0, ry)
                    p_tl.lineTo(cx0, ry + corner_r)
                    p_tl.arcTo(QRectF(cx0, ry, 2 * corner_r, 2 * corner_r), 180, -90)
                    painter.fillPath(p_tl, bg_notch_col)

                    # Bottom-left fillet of this clip
                    p_bl = QPainterPath()
                    p_bl.moveTo(cx0 + corner_r, ry + rh)
                    p_bl.lineTo(cx0, ry + rh)
                    p_bl.lineTo(cx0, ry + rh - corner_r)
                    p_bl.arcTo(QRectF(cx0, ry + rh - 2 * corner_r, 2 * corner_r, 2 * corner_r), 180, 90)
                    painter.fillPath(p_bl, bg_notch_col)

                if c_end < min(self._duration - 0.005, t_end) and cx1 > rx:
                    # Top-right fillet of this clip
                    p_tr = QPainterPath()
                    p_tr.moveTo(cx1 - corner_r, ry)
                    p_tr.lineTo(cx1, ry)
                    p_tr.lineTo(cx1, ry + corner_r)
                    p_tr.arcTo(QRectF(cx1 - 2 * corner_r, ry, 2 * corner_r, 2 * corner_r), 0, 90)
                    painter.fillPath(p_tr, bg_notch_col)

                    # Bottom-right fillet of this clip
                    p_br = QPainterPath()
                    p_br.moveTo(cx1 - corner_r, ry + rh)
                    p_br.lineTo(cx1, ry + rh)
                    p_br.lineTo(cx1, ry + rh - corner_r)
                    p_br.arcTo(QRectF(cx1 - 2 * corner_r, ry + rh - 2 * corner_r, 2 * corner_r, 2 * corner_r), 0, -90)
                    painter.fillPath(p_br, bg_notch_col)

                # Check for overlap with next clip (minimum 50ms overlap to ignore float precision jitter)
                if i < len(self._clips_layout) - 1:
                    next_c = self._clips_layout[i + 1]
                    next_start = float(next_c.get("start_s", next_c.get("start", 0.0)))
                    if next_start < (c_end - 0.05):
                        # Overlap crossing!
                        ox0 = rx + ((max(t_start, next_start) - t_start) / vis_dur) * rw
                        ox1 = rx + ((min(t_end, c_end) - t_start) / vis_dur) * rw
                        ow = max(1.0, ox1 - ox0)
                        if ow > 0:
                            o_rect = QRectF(ox0, ry, ow, rh)
                            painter.fillRect(o_rect, QBrush(QColor(255, 255, 255, 30), Qt.CrossPattern))
                            painter.setPen(QPen(QColor(255, 255, 255, 130), 1.0, Qt.DotLine))
                            painter.drawLine(QPointF(ox0, ry), QPointF(ox0, ry + rh))
                            painter.drawLine(QPointF(ox1, ry), QPointF(ox1, ry + rh))

                # Draw clip title badge with text eliding to avoid overflow
                if c_name and cw > config.S(30):
                    fm = painter.fontMetrics()
                    avail_tw = cw - float(config.S(12))
                    if avail_tw > float(config.S(15)):
                        elided_name = fm.elidedText(c_name, Qt.ElideRight, int(avail_tw))
                        painter.setPen(QColor(245, 245, 245, 220))
                        painter.drawText(QPointF(cx0 + float(config.S(6)), ry + rh - float(config.S(6))), elided_name)
        else:
            clip_label = str(self._clip_name) if self._clip_name else ""
            if clip_label:
                painter.setPen(QColor(245, 245, 245, 230))
                painter.drawText(QPointF(rx + float(config.S(8)), ry + rh - float(config.S(6))), clip_label)

        painter.end()

        self._waveform_pixmap = pixmap
        self._needs_pixmap_rebuild = False

    # -------------------------------------------------------------------------
    # Qt Event Handlers
    # -------------------------------------------------------------------------


    def paintEvent(self, event) -> None:
        if self._needs_pixmap_rebuild or self._waveform_pixmap is None:
            self._rebuild_waveform_pixmap()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        # 1. Blit pre-rendered ruler + waveform pixmap (ultra-fast, ~0.05ms)
        if self._waveform_pixmap is not None:
            painter.drawPixmap(0, 0, self._waveform_pixmap)

        ruler_rect = self._get_ruler_rect()
        work_rect = self._get_work_rect()
        clip_rect = self._get_clip_rect()
        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()
        work_bot = work_rect.bottom()

        # 1.5 Live Transcription Greyout Overlay (active ONLY while transcription is in progress)
        is_transcribing = bool(self.main_window and getattr(self.main_window, '_is_live_transcribing', False))
        if is_transcribing and self._duration > 0 and self._transcribed_until_s is not None and self._transcribed_until_s < self._duration:
            vis_dur = self.visible_duration()
            t_start = self._view_start_time
            t_end = t_start + vis_dur
            prog_t = self._transcribed_until_s

            if prog_t < t_end:
                prog_x = rx + ((prog_t - t_start) / vis_dur) * rw
                untrans_left = max(rx, prog_x)
                untrans_w = (rx + rw) - untrans_left
                if untrans_w > 0:
                    painter.fillRect(QRectF(untrans_left, ry, untrans_w, rh), QColor(22, 22, 26, 215))

                if rx <= prog_x <= rx + rw:
                    pen_trans = QPen(QColor(65, 65, 75, 230), float(config.S(1.5)), Qt.SolidLine)
                    painter.setPen(pen_trans)
                    painter.drawLine(QPointF(prog_x, ry), QPointF(prog_x, ry + rh))

        # 1.6 Live Interactive Word Boundaries + Hover Span + ABOVE-Waveform SVG Padlocks
        self._paint_word_boundaries(painter, clip_rect, ruler_rect)

        # 1.7 Magnetic Snap Guide Glow during active boundary drag
        if self._active_drag is not None and self._snap_indicator is not None and self._duration > 0:
            snap_t, _snap_kind = self._snap_indicator
            vis_dur = self.visible_duration()
            t_start = self._view_start_time
            if t_start <= snap_t <= t_start + vis_dur:
                sx = rx + ((snap_t - t_start) / vis_dur) * rw
                painter.setPen(QPen(QColor(82, 230, 255, 210), float(config.S(1.4)), Qt.DotLine))
                painter.drawLine(QPointF(sx, ruler_rect.bottom()), QPointF(sx, work_bot))

        # 2. Draw DaVinci Resolve Style Playhead (head anchored cleanly in Top Ruler above clip)
        if self._duration > 0:
            vis_dur = self.visible_duration()
            t_start = self._view_start_time
            t_end = t_start + vis_dur

            if t_start <= self._playhead_time <= t_end:
                pct = (self._playhead_time - t_start) / vis_dur
                playhead_x = rx + (pct * rw)

                hw = float(config.S(6.0))
                stem_h = float(config.S(6.0))
                head_h = float(config.S(12.0))
                head_top = ruler_rect.bottom() - head_h + float(config.S(2.0))

                head_poly = QPolygonF([
                    QPointF(playhead_x - hw, head_top),
                    QPointF(playhead_x + hw, head_top),
                    QPointF(playhead_x + hw, head_top + stem_h),
                    QPointF(playhead_x, head_top + head_h),
                    QPointF(playhead_x - hw, head_top + stem_h),
                ])

                # Vertical hairline extending from ruler chevron down across workspace & centered clip
                line_pen = QPen(QColor("#ff3824"), config.S(1.5))
                painter.setPen(line_pen)
                painter.drawLine(QPointF(playhead_x, head_top + head_h), QPointF(playhead_x, work_bot))

                painter.setPen(QPen(QColor("#a82315"), config.S(0.8)))
                painter.setBrush(QBrush(QColor("#ff3824")))
                painter.drawPolygon(head_poly)

            # Live scrubbing / boundary drag / hover timecode readout pill
            if self._active_drag is not None or self._is_scrubbing or self._hover_x is not None:
                if self._active_drag is not None:
                    hover_t = float(self._active_drag["handle"].get("time", self._playhead_time))
                    hm, hs = divmod(int(hover_t), 60)
                    hms3 = int(round((hover_t - int(hover_t)) * 1000.0)) % 1000
                    snap_suffix = ""
                    if self._snap_indicator is not None:
                        snap_map = {
                            "playhead": "SNAP",
                            "orig": "ORIG",
                            "cut": "SNAP",
                            "valley": "SNAP",
                        }
                        snap_suffix = f"  [{snap_map.get(self._snap_indicator[1], 'SNAP')}]"
                    tc_str = f"{hm:02d}:{hs:02d}.{hms3:03d}{snap_suffix}"
                    tip_border = QColor("#52c8ff") if self._snap_indicator else QColor("#23a559")
                    tip_bg = QColor(20, 20, 20, 238)
                    tip_fg = QColor("#f0f0f0")
                else:
                    hover_t = self._playhead_time if self._is_scrubbing else (
                        max(0.0, min(self._duration, t_start + ((self._hover_x - rx) / rw) * vis_dur))
                        if self._hover_x is not None else self._playhead_time
                    )
                    hm, hs = divmod(int(hover_t), 60)
                    hms = int((hover_t - int(hover_t)) * 100)
                    tc_str = f"{hm:02d}:{hs:02d}.{hms:02d}"
                    tip_border = QColor(255, 255, 255, 52) if self._is_scrubbing else QColor(255, 255, 255, 36)
                    tip_bg = QColor(22, 22, 22, 234)
                    tip_fg = QColor("#e6e6e6")

                tc_font = config.make_font("JetBrains Mono", 7.6)
                if not tc_font.exactMatch():
                    tc_font = config.make_font("Consolas", 7.6)
                painter.setFont(tc_font)
                fm = painter.fontMetrics()
                box_w = fm.horizontalAdvance(tc_str) + config.S(12)
                box_h = fm.height() + config.S(4)

                tip_pct = (hover_t - t_start) / vis_dur
                tip_center_x = rx + (tip_pct * rw)
                tip_x = max(rx + 2, min(rx + rw - box_w - 2, tip_center_x - box_w / 2.0))
                tip_y = max(ry + 2, ry + rh - box_h - float(config.S(5)))
                tip_rect = QRectF(tip_x, tip_y, box_w, box_h)

                tip_path = QPainterPath()
                tip_path.addRoundedRect(tip_rect, config.S(4), config.S(4))
                painter.fillPath(tip_path, tip_bg)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(tip_border, 1.0))
                painter.drawPath(tip_path)

                painter.setPen(tip_fg)
                painter.drawText(tip_rect, Qt.AlignCenter, tc_str)

    # -------------------------------------------------------------------------
    # Interactive Word Boundaries, Magnetic Snapping, Reset & Padlocks
    # -------------------------------------------------------------------------


    def _boundary_tooltip(self, handle: Dict[str, Any], is_padlock: bool = False) -> str:
        mw = self.main_window
        txt_fn = getattr(mw, "txt", lambda _k, d="": d)
        if handle.get("is_silence"):
            if is_padlock or handle.get("is_locked"):
                return txt_fn("tt_silence_bound_locked", "Locked silence cut (click padlock to unlock; protected from sliders)")
            if handle.get("is_edited"):
                return txt_fn(
                    "tt_silence_bound_edited",
                    "Manual silence boundary (protected from sliders - drag to adjust, RMB to lock or reset)",
                )
            return txt_fn(
                "tt_silence_bound_drag",
                "Drag horizontally to adjust silence cut (automatically protected from sliders; RMB for options)",
            )

        is_end = (handle.get("kind") == "end")
        owner = handle.get("owner_label") or handle.get("label") or ""
        t_val = float(handle.get("time", 0.0))
        mm, ss = divmod(int(t_val), 60)
        ms3 = int(round((t_val - int(t_val)) * 1000.0)) % 1000
        t_str = f"{mm:02d}:{ss:02d}.{ms3:03d}"

        if is_padlock or handle.get("is_locked"):
            return txt_fn("tt_word_bound_locked", "Locked boundary (click padlock to unlock; RMB for options)")

        if is_end and owner:
            from gui.utils import localize_shortcut_text
            base = txt_fn("tt_word_end_drag", "End of '{word}' ({time}) - Drag to adjust (hold Alt to disable snap)")
            return localize_shortcut_text(base.replace("{word}", owner).replace("{time}", t_str))

        from gui.utils import localize_shortcut_text
        if handle.get("is_edited"):
            return localize_shortcut_text(txt_fn(
                "tt_word_bound_edited",
                "Manually adjusted boundary - Drag to adjust (hold Alt to disable snap, RMB to lock or reset)",
            ))
        return localize_shortcut_text(txt_fn("tt_word_bound_drag", "Drag horizontally to adjust word boundary (hold Alt to disable snap, RMB for options)"))

    def _paint_word_boundaries(self, painter: QPainter, clip_rect: QRectF, ruler_rect: QRectF) -> None:
        """
        Draws 1A cut boundaries (always active for silence edges & outer color-cut edges;
        all word boundaries & labels when Word cuts is ON), 2A protected amber silence edges,
        subtle dashed cues for suppressed silences, and crisp SVG padlocks ABOVE the waveform.
        """
        self._padlock_hitboxes.clear()
        self._line_hitboxes.clear()
        self._word_span_hitboxes.clear()
        self._silence_span_hitboxes.clear()
        self._suppressed_span_hitboxes.clear()
        self._hidden_word_hitboxes.clear()

        if self._duration <= 0 or not self._words_data:
            return

        vis_dur = self.visible_duration()
        rx = clip_rect.x()
        ry = clip_rect.y()
        rw = clip_rect.width()
        rh = clip_rect.height()
        t_start = self._view_start_time
        t_end = t_start + vis_dur

        word_handles = self._collect_word_handles(vis_dur, t_start, t_end, rx, rw)
        sil_handles = self._collect_silence_handles(vis_dur, t_start, t_end, rx, rw)

        # Register active silence block hitboxes for RMB context menu
        for seg in self._timeline_segments:
            ss, se = float(seg["start_s"]), float(seg["end_s"])
            if ss > t_end:
                break
            if se < t_start:
                continue
            if seg.get("type") not in ("silence_cut", "silence_mark"):
                continue
            sx0 = max(rx, rx + ((ss - t_start) / vis_dur) * rw)
            sx1 = min(rx + rw, rx + ((se - t_start) / vis_dur) * rw)
            if sx1 > sx0:
                self._silence_span_hitboxes.append((QRectF(sx0, ry, max(float(config.S(6)), sx1 - sx0), rh), seg))

        # Collect suppressed silence overlays (when global silence cut or mark mode is ON)
        suppressed_ovs = [
            ov for ov in self._get_silence_overrides()
            if isinstance(ov, dict) and ov.get("mode") == "suppressed"
        ] if self._silence_active_mode else []

        active_id = self._active_drag["handle"]["id"] if self._active_drag else None
        active_word_idx = self._active_drag["handle"].get("idx") if self._active_drag else None
        hover_id = self._hover_handle["handle"]["id"] if self._hover_handle else None
        hover_kind = self._hover_handle.get("kind") if self._hover_handle else None
        hover_word_idx = self._hover_word_idx
        if self._hover_handle is not None and not self._hover_handle["handle"].get("is_silence"):
            hover_word_idx = self._hover_handle["handle"].get("idx")
        if active_word_idx is not None and active_word_idx >= 0:
            hover_word_idx = active_word_idx

        # Register visible word-span hitboxes for hover reveal (1A) and RMB "Show in transcript"
        if self._show_word_bounds:
            for h in word_handles:
                if h["kind"] == "end":
                    continue
                wx0 = max(rx, float(h["word_x0"]))
                wx1 = min(rx + rw, float(h["word_x1"]))
                if wx1 > rx and wx0 < rx + rw:
                    span_rect = QRectF(wx0, ry, max(float(config.S(6)), wx1 - wx0), rh)
                    self._word_span_hitboxes.append((span_rect, int(h["idx"]), h["primary_word"]))

        # --- Pass A: Inside Clip Ribbon (word-span highlight, suppressed cues, lines, pills) ---
        painter.save()
        painter.setClipRect(clip_rect)

        # 1A: Subtle word-span highlight + top bracket for hovered / dragged word (when Word cuts is ON)
        if self._show_word_bounds and hover_word_idx is not None and hover_word_idx >= 0:
            for h in word_handles:
                if h["kind"] != "end" and int(h["idx"]) == int(hover_word_idx):
                    sx0 = max(rx, float(h["word_x0"]))
                    sx1 = min(rx + rw, float(h["word_x1"]))
                    if sx1 > sx0 + 1.0:
                        painter.fillRect(QRectF(sx0, ry, sx1 - sx0, rh), QColor(92, 225, 146, 22))
                        painter.setPen(QPen(QColor(92, 225, 146, 170), float(config.S(2.0))))
                        painter.drawLine(QPointF(sx0, ry + 1.0), QPointF(sx1, ry + 1.0))
                    break

        # Suppressed ("Don't cut / don't mark") silence subtle dashed cue on top edge of kept green clip
        for ov in suppressed_ovs:
            os_s = float(ov.get("orig_s", ov.get("s", 0.0)))
            oe_s = float(ov.get("orig_e", ov.get("e", 0.0)))
            if oe_s <= os_s or oe_s < t_start or os_s > t_end:
                continue
            sx0 = max(rx, rx + ((os_s - t_start) / vis_dur) * rw)
            sx1 = min(rx + rw, rx + ((oe_s - t_start) / vis_dur) * rw)
            if sx1 <= sx0 + 1.0:
                continue
            is_hov_sup = (self._hover_suppressed_id == ov.get("id"))
            sup_rect = QRectF(sx0, ry, max(float(config.S(8)), sx1 - sx0), rh)
            self._suppressed_span_hitboxes.append((sup_rect, ov))
            if is_hov_sup:
                painter.fillRect(QRectF(sx0, ry, sx1 - sx0, rh), QColor(245, 176, 65, 20))
            dash_col = QColor(245, 176, 65, 225 if is_hov_sup else 145)
            dash_pen = QPen(dash_col, max(1.4, float(config.S(1.5))), Qt.DashLine)
            painter.setPen(dash_pen)
            y_top = ry + float(config.S(2.0))
            painter.drawLine(QPointF(sx0, y_top), QPointF(sx1, y_top))
            tick_h = float(config.S(5.0))
            painter.setPen(QPen(dash_col, max(1.2, float(config.S(1.2))), Qt.SolidLine))
            painter.drawLine(QPointF(sx0, ry + 1.0), QPointF(sx0, ry + 1.0 + tick_h))
            painter.drawLine(QPointF(sx1, ry + 1.0), QPointF(sx1, ry + 1.0 + tick_h))

        # Hidden-from-text word dashed cue on BOTTOM edge of clip ribbon (never overlaps amber top silence cues)
        hidden_entries = []
        if self._words_data and isinstance(self._words_data[0], dict):
            raw_hidden = self._words_data[0].get("meta_hidden_words")
            if isinstance(raw_hidden, list):
                hidden_entries = [h for h in raw_hidden if isinstance(h, dict)]
        for he in hidden_entries:
            hs_s = float(he.get("start", 0.0))
            he_s = float(he.get("end", hs_s))
            if he_s < hs_s:
                he_s = hs_s
            if he_s < t_start or hs_s > t_end:
                continue
            hx0 = max(rx, rx + ((hs_s - t_start) / vis_dur) * rw)
            hx1 = min(rx + rw, rx + ((he_s - t_start) / vis_dur) * rw)
            if hx1 - hx0 < float(config.S(6.0)):
                mid_hx = 0.5 * (hx0 + hx1)
                hx0 = max(rx, mid_hx - float(config.S(4.0)))
                hx1 = min(rx + rw, mid_hx + float(config.S(4.0)))
            if hx1 <= hx0 + 1.0:
                continue
            is_hov_hid = (self._hover_hidden_word_id == he.get("id"))
            hid_rect = QRectF(hx0, ry + rh - float(config.S(18.0)), max(float(config.S(8.0)), hx1 - hx0), float(config.S(18.0)))
            self._hidden_word_hitboxes.append((hid_rect, he))
            if is_hov_hid:
                painter.fillRect(QRectF(hx0, ry, hx1 - hx0, rh), QColor(92, 225, 146, 22))
            dash_col = QColor(92, 225, 146, 225) if is_hov_hid else QColor(154, 164, 178, 135)
            dash_pen = QPen(dash_col, max(1.4, float(config.S(1.5))), Qt.DashLine)
            painter.setPen(dash_pen)
            y_bot = ry + rh - float(config.S(2.0))
            painter.drawLine(QPointF(hx0, y_bot), QPointF(hx1, y_bot))
            tick_h = float(config.S(5.0))
            painter.setPen(QPen(dash_col, max(1.2, float(config.S(1.2))), Qt.SolidLine))
            painter.drawLine(QPointF(hx0, y_bot), QPointF(hx0, y_bot - tick_h))
            painter.drawLine(QPointF(hx1, y_bot), QPointF(hx1, y_bot - tick_h))

        # Live silence drag preview band (buttery 144 FPS feedback before mouse-release pixmap rebuild)
        if self._active_drag is not None and self._active_drag["handle"].get("is_silence"):
            dh = self._active_drag["handle"]
            seg = dh["silence_seg"]
            ds0 = float(seg.get("start_s", 0.0))
            ds1 = float(seg.get("end_s", 0.0))
            dx0 = max(rx, rx + ((ds0 - t_start) / vis_dur) * rw)
            dx1 = min(rx + rw, rx + ((ds1 - t_start) / vis_dur) * rw)
            if dx1 > dx0:
                painter.fillRect(QRectF(dx0, ry, dx1 - dx0, rh), QColor(92, 225, 146, 26))

        w_font = config.make_font(config.UI_FONT_NAME, 7.5, bold=True)
        painter.setFont(w_font)
        w_fm = painter.fontMetrics()
        pill_h = float(w_fm.height() + config.S(3))
        last_label_right_x = -1e9

        padlock_queue: List[Tuple[float, Dict[str, Any], bool, bool, bool]] = []

        # Paint word boundaries (all words when Word cuts ON; outer color-cut edges only when OFF)
        for h in word_handles:
            hx = float(h["x"])
            if hx < rx - float(config.S(28)) or hx > rx + rw + float(config.S(28)):
                continue

            is_dragging = (active_id == h["id"])
            is_hovered_line = (hover_id == h["id"] and hover_kind == "line")
            is_hovered_lock = (hover_id == h["id"] and hover_kind == "padlock")
            is_locked = bool(h["is_locked"])
            is_edited = bool(h.get("is_edited"))
            cut_only = bool(h.get("cut_edges_only"))

            if rx - 2.0 <= hx <= rx + rw + 2.0:
                self._line_hitboxes.append((hx, h))

            # When Word cuts is OFF, keep untouched color-cut borders visually clean until hovered/edited/locked
            if cut_only and not (is_dragging or is_hovered_line or is_hovered_lock or is_locked or is_edited):
                continue

            if (is_dragging or is_hovered_line) and not is_locked:
                line_col = QColor(92, 225, 146, 245)
                line_w = max(2.0, float(config.S(2.0)))
                pill_text_col = QColor("#e9fff2")
                pill_border_col = QColor("#5ce192")
            elif is_locked or is_edited:
                line_col = QColor(245, 176, 65, 245 if is_locked else 205)
                line_w = max(1.4, float(config.S(1.45 if is_locked else 1.3)))
                pill_text_col = QColor("#ffe3a8")
                pill_border_col = QColor(245, 176, 65, 175 if is_locked else 130)
            else:
                line_col = QColor(232, 240, 246, 175)
                line_w = max(1.0, float(config.S(1.1)))
                pill_text_col = QColor(232, 240, 246, 235)
                pill_border_col = None

            if not (rx <= hx <= rx + rw):
                continue

            if is_dragging or is_hovered_line:
                painter.fillRect(QRectF(hx - float(config.S(3)), ry, float(config.S(6)), rh), QColor(92, 225, 146, 42))

            painter.setPen(QPen(line_col, line_w, Qt.SolidLine))
            painter.drawLine(QPointF(hx, ry), QPointF(hx, ry + rh))

            if is_dragging or is_hovered_line:
                tab_w = float(config.S(7))
                tab_h = float(config.S(5))
                tab_rect = QRectF(hx - tab_w / 2.0, ry + 1.0, tab_w, tab_h)
                painter.fillRect(tab_rect, line_col)

            lbl_txt = h.get("label", "")
            if lbl_txt and hx >= last_label_right_x + float(config.S(3)):
                next_x = rx + rw
                if h.get("next_anchor_s") is not None:
                    next_x = rx + ((float(h["next_anchor_s"]) - t_start) / vis_dur) * rw
                avail_w = min(float(config.S(105)), next_x - hx - float(config.S(3)))
                if avail_w >= float(config.S(20)):
                    elided = w_fm.elidedText(lbl_txt, Qt.ElideRight, int(avail_w - config.S(4)))
                    tw = float(w_fm.horizontalAdvance(elided) + config.S(6))
                    pill_rect = QRectF(hx + 2.0, ry + float(config.S(3)), tw, pill_h)
                    painter.fillRect(pill_rect, QColor(14, 16, 20, 200))
                    if pill_border_col is not None:
                        painter.setPen(QPen(pill_border_col, 1.0))
                        painter.drawRect(pill_rect)
                    painter.setPen(pill_text_col)
                    painter.drawText(pill_rect, Qt.AlignCenter, elided)
                    last_label_right_x = hx + 2.0 + tw

            if is_locked:
                padlock_queue.append((hx, h, True, False, is_hovered_lock))

        # Paint silence cut & silence mark edge handles (always active; amber if protected/edited/manual)
        queued_sil_padlocks = set()
        for sh in sil_handles:
            hx = float(sh["x"])
            if rx - 2.0 <= hx <= rx + rw + 2.0:
                self._line_hitboxes.append((hx, sh))

            is_dragging = (active_id == sh["id"])
            is_hovered_line = (hover_id == sh["id"] and hover_kind == "line")
            is_hovered_lock = (hover_id == sh["id"] and hover_kind == "padlock")
            is_locked = bool(sh["is_locked"])
            is_edited = bool(sh.get("is_edited"))

            if is_locked and sh["kind"] == "silence_start":
                pad_key = sh.get("override_id") or sh["id"]
                if pad_key not in queued_sil_padlocks:
                    queued_sil_padlocks.add(pad_key)
                    mid_x = 0.5 * (float(sh["seg_x0"]) + float(sh["seg_x1"]))
                    if rx <= mid_x <= rx + rw:
                        padlock_queue.append((mid_x, sh, True, False, is_hovered_lock))

            if not (is_dragging or is_hovered_line or is_hovered_lock or is_locked or is_edited):
                continue
            if not (rx <= hx <= rx + rw):
                continue

            if (is_dragging or is_hovered_line) and not is_locked:
                line_col = QColor(92, 225, 146, 245)
                line_w = max(2.0, float(config.S(2.0)))
            else:
                line_col = QColor(245, 176, 65, 240 if is_locked else 195)
                line_w = max(1.4, float(config.S(1.45 if is_locked else 1.25)))

            if is_dragging or is_hovered_line:
                painter.fillRect(QRectF(hx - float(config.S(3)), ry, float(config.S(6)), rh), QColor(92, 225, 146, 42))

            painter.setPen(QPen(line_col, line_w, Qt.SolidLine))
            painter.drawLine(QPointF(hx, ry), QPointF(hx, ry + rh))

            if is_dragging or is_hovered_line:
                tab_w = float(config.S(7))
                tab_h = float(config.S(5))
                painter.fillRect(QRectF(hx - tab_w / 2.0, ry + 1.0, tab_w, tab_h), line_col)

        painter.restore()

        # --- Pass B: ABOVE-Waveform Large Crisp Vector SVG Padlocks (inside Top Ruler Lane) ---
        if padlock_queue:
            padlock_queue.sort(key=lambda item: item[0])
            dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 2.0
            dpr = max(2.0, float(dpr or 2.0))
            badge_sz = float(config.S(20))
            ico_px = max(12, int(round(config.S(14))))
            ctrl_left_guard = rx + rw - float(config.S(2))
            by = ruler_rect.bottom() - badge_sz - float(config.S(2))

            placed_right = -1e9
            for hx, h, is_locked, is_grace, is_hovered_lock in padlock_queue:
                bx = max(rx + 1.0, min(ctrl_left_guard - badge_sz - 1.0, hx - badge_sz / 2.0))
                if bx < placed_right + float(config.S(2)):
                    bx = min(ctrl_left_guard - badge_sz - 1.0, placed_right + float(config.S(2)))
                if bx + badge_sz > ctrl_left_guard:
                    continue
                placed_right = bx + badge_sz

                badge_rect = QRectF(bx, by, badge_sz, badge_sz)
                b_col = QColor("#5ce192") if is_hovered_lock else QColor("#f5b041")

                stem_col = QColor(b_col)
                stem_col.setAlpha(235 if is_hovered_lock else 145)
                painter.setPen(QPen(stem_col, max(1.1, float(config.S(1.1)))))
                painter.drawLine(QPointF(hx, badge_rect.bottom()), QPointF(hx, clip_rect.top()))

                badge_path = QPainterPath()
                badge_path.addRoundedRect(badge_rect, config.S(5), config.S(5))
                bg_fill = QColor(24, 34, 28, 245) if is_hovered_lock else QColor(24, 21, 16, 242)
                painter.fillPath(badge_path, bg_fill)
                painter.setPen(QPen(b_col, 1.35 if is_hovered_lock else 1.15))
                painter.drawPath(badge_path)

                icon_name = "lock_open" if (is_grace and not is_locked) else "lock_closed"
                pm = get_vector_pixmap(icon_name, size=ico_px, color=b_col.name(), dpr=dpr)
                ix = bx + (badge_sz - ico_px) / 2.0
                iy = by + (badge_sz - ico_px) / 2.0
                painter.drawPixmap(QPointF(ix, iy), pm)

                hit_pad = float(config.S(3))
                self._padlock_hitboxes.append((
                    badge_rect.adjusted(-hit_pad, -hit_pad, hit_pad, hit_pad),
                    h,
                ))

