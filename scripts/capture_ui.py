#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Universal BadWords UI Screenshot & Mockup Generator (`scripts/capture_ui.py`).

Renders real PySide6 widgets under QT_QPA_PLATFORM=offscreen with:
- Real .bws project loading (default: .dev_workspace/mockup_assets/demo.bws)
  including real words_data, audio/source.flac waveform extraction, markers,
  script_content, and clips_info (.ogg NLE metadata).
- Real optional video frame injection (auto-detecting demo_frame.{png,jpg,jpeg,webp}
  in .dev_workspace/mockup_assets/, or rendering a clean 16:9 dark-studio fallback
  without modifying demo_frame.png.placeholder).
- Arbitrary window dimensions (--width, --height, or --res 1080p|1440p|4k; default 1920x1080 Full HD),
  UI scale (--scale), language (--lang), and full UI state control (welcome modes, processing,
  editor panels, Side-by-Side, playhead, zoom, word selection, video preview states, search, dialogs).
- Isolated capture of ANY widget (--element <alias | activity | attr.path | objectName[#idx]> [--pad N]),
  live widget discovery (--inspect), and exact pixel crop (--crop x,y,w,h).
- Two output modes:
  - raw (default): razor-sharp PNG with zero background, border, or shadow.
  - reddit: RGBA PNG with transparent background, subtle rounded corners, and a
    soft feathered outer shadow so dark UI separates cleanly on light or dark Reddit themes.
"""

from __future__ import annotations

import argparse
import copy
import os
import shutil
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_SCRIPT_DIR, ".."))
_SRC_DIR = os.path.join(_REPO_ROOT, "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

DEFAULT_MOCKUP_DIR = os.path.join(_REPO_ROOT, ".dev_workspace", "mockup_assets")
DEFAULT_BWS_PATH = os.path.join(DEFAULT_MOCKUP_DIR, "demo.bws")
SUPPORTED_FRAME_NAMES = (
    "demo_frame.png",
    "demo_frame.jpg",
    "demo_frame.jpeg",
    "demo_frame.webp",
)

SETTINGS_TAB_MAP: Dict[str, int] = {
    "general": 0,
    "appearance": 1,
    "editor": 2,
    "davinci": 3,
    "shortcuts": 4,
    "custom_markers": 5,
    "markers": 5,
    "ai_engine": 6,
    "ai": 6,
    "support": 7,
    "about": 8,
}

AVAILABLE_VIEWS: Dict[str, str] = {
    "welcome": "Welcome screen (Page 0; supports --source-mode file|resolve, --resolve-connected, --more-accurate)",
    "processing": "Analysis progress screen (Page 1; supports --progress 0..100)",
    "editor": "Main transcript + waveform editor (Page 2; loads .bws by default)",
    "side_by_side": "Side-by-Side Script Comparison view (requires script_content)",
    "export_dialog": "Standalone ExportTimeline dialog (shows .ogg -> .wav notice when .ogg source present)",
    "settings": "Settings dialog (use --settings-tab <name_or_0..8> and --advanced/--basic)",
    "settings_general": "Settings dialog - General tab",
    "settings_appearance": "Settings dialog - Appearance tab",
    "settings_editor": "Settings dialog - Editor tab",
    "settings_davinci": "Settings dialog - DaVinci Resolve tab",
    "settings_shortcuts": "Settings dialog - Shortcuts tab",
    "settings_custom_markers": "Settings dialog - Custom Markers tab",
    "settings_ai_engine": "Settings dialog - AI Engine tab",
    "settings_support": "Settings dialog - Support tab",
    "settings_about": "Settings dialog - About tab",
    "update_dialog": "UpdateNotifyDialog (supports --beta, --multi-version, --update-markdown, --update-staged)",
    "v4_migration_dialog": "V4MigrationDialog milestone update notice",
    "telemetry": "TelemetryPopup consent dialog",
}

RESOLUTION_PRESETS: Dict[str, Tuple[int, int]] = {
    "720p": (1280, 720),
    "1600": (1600, 960),
    "1080p": (1920, 1080),
    "fhd": (1920, 1080),
    "1440p": (2560, 1440),
    "qhd": (2560, 1440),
    "4k": (3840, 2160),
    "2160p": (3840, 2160),
}

DEFAULT_WIN_WIDTH = 1920
DEFAULT_WIN_HEIGHT = 1080

ELEMENT_ALIASES: Dict[str, str] = {
    "waveform_timeline": "AudioPreview -> WaveformTimelineWidget (alias: wt, timeline)",
    "video_preview": "AudioPreview -> VideoPreviewWidget (alias: video)",
    "audio_preview": "Full bottom media dock (alias: dock, preview_dock)",
    "playback_controls": "Bottom dock transport bar (alias: controls)",
    "transcript": "Center TranscriptionCanvas scroll area (alias: text_canvas, canvas)",
    "sidebar_left": "Left vertical activity icon bar",
    "sidebar_right": "Right vertical activity icon bar",
    "panel_left": "Left docked activity panel container (alias: activity_left)",
    "panel_right": "Right docked activity panel container (alias: activity_right)",
    "panel_script": "Left Script Comparison activity panel (auto-opens if needed)",
    "panel_silence": "Left Silence Reduction activity panel (auto-opens if needed)",
    "panel_fillers": "Left Filler Words activity panel (auto-opens if needed)",
    "panel_main": "Right Workspace & Markers activity panel (auto-opens if needed)",
    "panel_assembly": "Right Timeline Assembly activity panel (auto-opens if needed)",
    "panel_colors": "Right Custom Marker Colors activity panel (auto-opens if needed)",
    "top_bar": "CustomTitleBar (alias: titlebar)",
    "status_island": "TopStatusIsland notification pill",
    "search_overlay": "SearchOverlayWidget inside transcript",
    "editor_area": "Central QStackedWidget (alias: stack)",
    "nle_notice": "ExportDialog NLE .ogg/.opus warning banner",
    "settings_sidebar": "SettingsDialog left category sidebar",
    "notes_card": "UpdateNotifyDialog release notes card",
    "hub_cards_row": "Welcome Hub 3 action cards row",
    "hub_card_resolve": "Welcome Hub DaVinci Resolve card",
    "hub_card_file": "Welcome Hub Local file card",
    "hub_card_continue": "Welcome Hub Continue last project card",
    "hub_import_bar": "Welcome Hub Import .bws/.json bar",
    "hub_recent_section": "Welcome Hub Recent projects section",
    "hub_recent_table": "Welcome Hub Recent projects table",
    "hub_search_input": "Welcome Hub search filter input",
}

_ACTIVITY_ELEMENT_MAP: Dict[str, str] = {
    "panel_script": "script_analysis",
    "script_analysis": "script_analysis",
    "panel_silence": "silence",
    "silence": "silence",
    "panel_fillers": "fillers",
    "fillers": "fillers",
    "panel_main": "main_panel",
    "main_panel": "main_panel",
    "panel_assembly": "assembly",
    "assembly": "assembly",
    "panel_colors": "colors",
    "colors": "colors",
}

_ELEMENT_ALIAS_SYNONYMS: Dict[str, str] = {
    "wt": "waveform_timeline",
    "timeline": "waveform_timeline",
    "video": "video_preview",
    "dock": "audio_preview",
    "preview_dock": "audio_preview",
    "controls": "playback_controls",
    "text_canvas": "transcript",
    "canvas": "transcript",
    "activity_left": "panel_left",
    "activity_right": "panel_right",
    "titlebar": "top_bar",
    "stack": "editor_area",
}


def discover_video_frame_path(
    explicit_path: Optional[str] = None,
    mockup_dir: str = DEFAULT_MOCKUP_DIR,
) -> Optional[str]:
    """Finds an explicit or local mockup video frame image, ignoring *.placeholder files."""
    if explicit_path:
        p = os.path.abspath(explicit_path)
        if os.path.isfile(p) and not p.endswith(".placeholder") and os.path.getsize(p) > 0:
            return p
    if mockup_dir and os.path.isdir(mockup_dir):
        for fname in SUPPORTED_FRAME_NAMES:
            cand = os.path.join(mockup_dir, fname)
            if os.path.isfile(cand) and os.path.getsize(cand) > 0:
                return cand
    return None


def generate_studio_fallback_frame(width: int = 1280, height: int = 720):
    """
    Renders a clean, minimalist 16:9 dark-studio camera frame (no placeholder text)
    for audio-only .bws projects when no demo_frame.{png,jpg,webp} exists.
    """
    from PySide6.QtCore import Qt, QPointF, QRectF
    from PySide6.QtGui import (
        QColor,
        QImage,
        QLinearGradient,
        QPainter,
        QPainterPath,
        QPen,
        QRadialGradient,
    )

    w = max(320, int(width))
    h = max(180, int(height))
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(QColor("#0d1014"))

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)

    # 1. Moody studio wall backdrop gradient
    bg = QLinearGradient(0, 0, w, h)
    bg.setColorAt(0.0, QColor("#11161d"))
    bg.setColorAt(0.55, QColor("#181f27"))
    bg.setColorAt(1.0, QColor("#0b0d11"))
    p.fillRect(0, 0, w, h, bg)

    # 2. Soft practical studio bokeh & emerald/amber accent lights (out-of-focus background)
    emerald_glow = QRadialGradient(QPointF(w * 0.80, h * 0.28), w * 0.36)
    emerald_glow.setColorAt(0.0, QColor(35, 165, 89, 52))
    emerald_glow.setColorAt(0.45, QColor(24, 110, 62, 24))
    emerald_glow.setColorAt(1.0, QColor(12, 16, 20, 0))
    p.fillRect(0, 0, w, h, emerald_glow)

    amber_glow = QRadialGradient(QPointF(w * 0.22, h * 0.36), w * 0.32)
    amber_glow.setColorAt(0.0, QColor(218, 138, 72, 46))
    amber_glow.setColorAt(0.5, QColor(150, 88, 42, 18))
    amber_glow.setColorAt(1.0, QColor(12, 16, 20, 0))
    p.fillRect(0, 0, w, h, amber_glow)

    # Subtle out-of-focus LED light strip on back wall
    p.save()
    strip_rect = QRectF(w * 0.72, h * 0.16, w * 0.012, h * 0.42)
    strip_grad = QLinearGradient(strip_rect.topLeft(), strip_rect.bottomLeft())
    strip_grad.setColorAt(0.0, QColor(54, 210, 122, 0))
    strip_grad.setColorAt(0.3, QColor(54, 210, 122, 115))
    strip_grad.setColorAt(0.7, QColor(42, 180, 102, 95))
    strip_grad.setColorAt(1.0, QColor(42, 180, 102, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(strip_grad)
    p.drawRoundedRect(strip_rect, w * 0.006, w * 0.006)
    p.restore()

    # Soft circular bokeh spots
    for bx, by, br, col in (
        (0.14, 0.24, 0.045, QColor(235, 165, 95, 22)),
        (0.28, 0.18, 0.028, QColor(235, 185, 130, 18)),
        (0.84, 0.42, 0.036, QColor(64, 205, 130, 20)),
        (0.68, 0.20, 0.022, QColor(120, 185, 225, 16)),
    ):
        rad = w * br
        bg_b = QRadialGradient(QPointF(w * bx, h * by), rad)
        bg_b.setColorAt(0.0, col)
        bg_b.setColorAt(0.75, QColor(col.red(), col.green(), col.blue(), max(4, col.alpha() // 2)))
        bg_b.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(w * bx - rad, h * by - rad, rad * 2.0, rad * 2.0), bg_b)

    # 3. Acoustic wall slats (subtle vertical studio depth lines)
    p.save()
    slat_pen = QPen(QColor(255, 255, 255, 10), max(1.0, w * 0.0015))
    p.setPen(slat_pen)
    for i in range(6):
        sx = w * (0.08 + i * 0.035)
        p.drawLine(QPointF(sx, h * 0.10), QPointF(sx, h * 0.72))
    p.restore()

    # 4. Minimalist talking-head silhouette (subtle rim-lit shoulders & head)
    cx = w * 0.54
    key_glow = QRadialGradient(QPointF(cx - w * 0.04, h * 0.42), w * 0.22)
    key_glow.setColorAt(0.0, QColor(255, 215, 180, 22))
    key_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(0, 0, w, h, key_glow)

    torso = QPainterPath()
    torso.moveTo(cx - w * 0.20, h * 0.94)
    torso.cubicTo(cx - w * 0.19, h * 0.67, cx - w * 0.11, h * 0.62, cx, h * 0.62)
    torso.cubicTo(cx + w * 0.11, h * 0.62, cx + w * 0.19, h * 0.67, cx + w * 0.20, h * 0.94)
    torso.closeSubpath()

    torso_grad = QLinearGradient(cx - w * 0.15, h * 0.62, cx + w * 0.18, h * 0.94)
    torso_grad.setColorAt(0.0, QColor("#252d36"))
    torso_grad.setColorAt(0.5, QColor("#181d23"))
    torso_grad.setColorAt(1.0, QColor("#101318"))
    p.setPen(QPen(QColor(70, 200, 128, 42), max(1.2, w * 0.0016)))
    p.setBrush(torso_grad)
    p.drawPath(torso)

    head_r_x = w * 0.068
    head_r_y = h * 0.145
    head_cy = h * 0.43
    head_grad = QLinearGradient(cx - head_r_x, head_cy - head_r_y, cx + head_r_x, head_cy + head_r_y)
    head_grad.setColorAt(0.0, QColor("#303842"))
    head_grad.setColorAt(0.6, QColor("#1c2128"))
    head_grad.setColorAt(1.0, QColor("#12151a"))
    p.setPen(QPen(QColor(225, 165, 110, 48), max(1.2, w * 0.0015)))
    p.setBrush(head_grad)
    p.drawEllipse(QPointF(cx, head_cy), head_r_x, head_r_y)

    # 5. Studio boom arm + condenser mic on left edge (authentic podcast / creator shot)
    p.save()
    arm_pen = QPen(QColor("#111418"), max(3.0, w * 0.008), Qt.SolidLine, Qt.RoundCap)
    p.setPen(arm_pen)
    p.drawLine(QPointF(w * 0.06, h * 0.95), QPointF(w * 0.22, h * 0.66))
    p.drawLine(QPointF(w * 0.22, h * 0.66), QPointF(w * 0.34, h * 0.58))

    mic_rect = QRectF(w * 0.33, h * 0.52, w * 0.045, h * 0.12)
    p.translate(mic_rect.center())
    p.rotate(-22.0)
    local_mic = QRectF(-mic_rect.width() * 0.5, -mic_rect.height() * 0.5, mic_rect.width(), mic_rect.height())
    p.setPen(QPen(QColor("#363d47"), max(1.0, w * 0.0014)))
    p.setBrush(QColor("#171b20"))
    p.drawRoundedRect(local_mic, w * 0.012, w * 0.012)
    # Subtle green mic LED dot
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#2fd072"))
    p.drawEllipse(QPointF(0.0, local_mic.bottom() - h * 0.018), w * 0.0032, w * 0.0032)
    p.restore()

    # 6. Desk edge + subtle cinematic vignette
    desk_grad = QLinearGradient(0, h * 0.80, 0, h)
    desk_grad.setColorAt(0.0, QColor(10, 12, 16, 0))
    desk_grad.setColorAt(0.35, QColor(12, 14, 18, 220))
    desk_grad.setColorAt(1.0, QColor(8, 9, 12, 255))
    p.fillRect(0, int(h * 0.80), w, h - int(h * 0.80), desk_grad)

    vig = QRadialGradient(QPointF(w * 0.5, h * 0.48), w * 0.68)
    vig.setColorAt(0.55, QColor(0, 0, 0, 0))
    vig.setColorAt(1.0, QColor(0, 0, 0, 130))
    p.fillRect(0, 0, w, h, vig)

    p.end()
    return img


def _build_demo_hub_projects() -> List[Dict[str, Any]]:
    """Realistic in-memory demo projects for Welcome Hub screenshots."""
    import time as _time
    now = _time.time()
    return [
        {
            "project_id": "proj_demo_interview_pinned",
            "display_name": "Wywiad z reżyserem - Odcinek 12",
            "source_type": "resolve",
            "resolve_project": "Podcast Studio S2",
            "timeline_name": "Ep12_Main_Cut_v3",
            "source_files": [],
            "duration_s": 2534.0,
            "word_count": 6420,
            "saved_at": now - 7200,
            "saved_at_str": "2026-12-31 15:48:00",
            "size_bytes": 18400000,
            "pinned": True,
        },
        {
            "project_id": "proj_demo_podcast_recent",
            "display_name": "Podcast Episode 14 - Rough Cut",
            "source_type": "resolve",
            "resolve_project": "Podcast Episode 14",
            "timeline_name": "Main Edit Timeline",
            "source_files": [],
            "duration_s": 1842.0,
            "word_count": 4815,
            "saved_at": now - 900,
            "saved_at_str": "2026-12-31 17:38:00",
            "size_bytes": 12900000,
            "pinned": False,
        },
        {
            "project_id": "proj_demo_local_4k",
            "display_name": "Recenzja_Kamery_4K.mp4",
            "source_type": "file",
            "resolve_project": "",
            "timeline_name": "",
            "source_files": ["Recenzja_Kamery_4K.mp4"],
            "duration_s": 612.0,
            "word_count": 1490,
            "saved_at": now - 86400,
            "saved_at_str": "2026-12-30 16:12:00",
            "size_bytes": 7650000,
            "pinned": False,
        },
        {
            "project_id": "proj_demo_local_multiclip",
            "display_name": "Kurs Montażu - Moduł 3 (3 klipy)",
            "source_type": "file",
            "resolve_project": "",
            "timeline_name": "",
            "source_files": ["intro_camA.mov", "lesson_part1.mov", "outro_camA.mov"],
            "duration_s": 3918.0,
            "word_count": 9240,
            "saved_at": now - 259200,
            "saved_at_str": "2026-12-28 11:25:00",
            "size_bytes": 31200000,
            "pinned": False,
        },
    ]


class _DemoProjectLibrary:
    """In-memory ProjectLibrary stub for Welcome Hub screenshot captures."""

    def __init__(self, items: List[Dict[str, Any]]):
        self._items = [dict(x) for x in (items or [])]

    def list_projects(self, *, pinned_first: bool = False) -> List[Dict[str, Any]]:
        out = [dict(x) for x in self._items]
        if pinned_first:
            out.sort(key=lambda e: (-int(bool(e.get("pinned", False))), -float(e.get("saved_at") or 0.0)))
        else:
            out.sort(key=lambda e: -float(e.get("saved_at") or 0.0))
        return out

    def get_most_recent_project(self) -> Optional[Dict[str, Any]]:
        out = self.list_projects(pinned_first=False)
        return out[0] if out else None

    def get_project(self, project_id: str) -> Optional[Dict[str, Any]]:
        for x in self._items:
            if x.get("project_id") == project_id:
                return dict(x)
        return None


def _build_mock_words() -> List[Dict[str, Any]]:
    """Built-in fallback transcript data used only when --mock is set or .bws is missing."""
    return [
        {"id": 0, "meta_lang": "en", "meta_asr_version": 2, "meta_audio_duration": 14.0, "text": "Hey", "start": 0.2, "end": 0.45, "status": "normal", "is_segment_start": True},
        {"id": 1, "text": "everyone,", "start": 0.46, "end": 0.9, "status": "normal"},
        {"id": 2, "text": "um", "start": 0.95, "end": 1.2, "status": "bad", "selected": True, "is_auto": True, "algo_status": "bad"},
        {"id": 3, "text": "today", "start": 1.6, "end": 1.9, "status": "repeat", "selected": True, "is_auto": True, "algo_status": "repeat"},
        {"id": 4, "text": "we", "start": 1.92, "end": 2.1, "status": "repeat", "selected": True, "is_auto": True, "algo_status": "repeat"},
        {"id": 5, "text": "today", "start": 2.5, "end": 2.75, "status": "normal"},
        {"id": 6, "text": "we're", "start": 2.76, "end": 2.98, "status": "normal"},
        {"id": 7, "text": "cleaning", "start": 3.0, "end": 3.4, "status": "normal"},
        {"id": 8, "text": "up", "start": 3.42, "end": 3.6, "status": "normal"},
        {"id": 9, "text": "dead", "start": 3.65, "end": 3.95, "status": "normal"},
        {"id": 10, "text": "air", "start": 3.98, "end": 4.2, "status": "normal"},
        {"id": 11, "text": "fast.", "start": 4.25, "end": 4.6, "status": "normal"},
        {"id": 12, "text": "Let's", "start": 5.4, "end": 5.65, "status": "normal", "is_segment_start": True},
        {"id": 13, "text": "cut", "start": 5.66, "end": 5.95, "status": "normal"},
        {"id": 14, "text": "all", "start": 5.96, "end": 6.2, "status": "normal"},
        {"id": 15, "text": "those", "start": 6.22, "end": 6.45, "status": "normal"},
        {"id": 16, "text": "retakes", "start": 6.48, "end": 6.95, "status": "typo", "selected": True, "algo_status": "typo"},
        {"id": 17, "text": "and", "start": 7.0, "end": 7.2, "status": "normal"},
        {"id": 18, "text": "pauses", "start": 7.22, "end": 7.55, "status": "normal"},
        {"id": 19, "text": "automatically.", "start": 7.6, "end": 8.2, "status": "normal"},
        {"id": 20, "text": "Once", "start": 9.1, "end": 9.4, "status": "normal", "is_segment_start": True},
        {"id": 21, "text": "it", "start": 9.42, "end": 9.55, "status": "normal"},
        {"id": 22, "text": "looks", "start": 9.56, "end": 9.85, "status": "normal"},
        {"id": 23, "text": "good,", "start": 9.86, "end": 10.2, "status": "normal"},
        {"id": 24, "text": "uh", "start": 10.35, "end": 10.6, "status": "bad", "selected": True, "is_auto": True, "algo_status": "bad"},
        {"id": 25, "text": "just", "start": 10.75, "end": 11.0, "status": "normal"},
        {"id": 26, "text": "hit", "start": 11.02, "end": 11.2, "status": "normal"},
        {"id": 27, "text": "Assemble", "start": 11.22, "end": 11.75, "status": "normal"},
        {"id": 28, "text": "or", "start": 11.78, "end": 11.95, "status": "normal"},
        {"id": 29, "text": "export", "start": 11.98, "end": 12.35, "status": "normal"},
        {"id": 30, "text": "to", "start": 12.36, "end": 12.5, "status": "normal"},
        {"id": 31, "text": "Resolve.", "start": 12.52, "end": 13.1, "status": "normal"},
    ]


def _build_mock_peaks():
    import numpy as np
    from engine.waveform import WaveformPeaks

    n_pts = 5600
    t_arr = np.linspace(0.0, 14.0, n_pts, dtype=np.float32)
    env = (np.abs(np.sin(t_arr * 1.9)) * 0.55 + np.abs(np.cos(t_arr * 6.3)) * 0.20).astype(np.float32)
    env[480:660] *= 0.04
    env[1820:2150] *= 0.04
    env[3280:3640] *= 0.04
    return WaveformPeaks(
        peaks_min=-env,
        peaks_max=env,
        peaks_rms=env * 0.55,
        duration=14.0,
        sample_rate=16000,
        points_per_second=400,
    )


def _create_isolated_engine(
    tmp_dir: str,
    *,
    lang: str = "en",
    scale: int = 100,
    resolve_connected: bool = False,
    advanced_settings: bool = False,
):
    """Creates a real AudioEngine bound to an isolated temp OSDoctor and mocked ResolveHandler."""
    import config
    from engine.audio_engine import AudioEngine

    prefs = dict(config.DEFAULT_SETTINGS)
    prefs["gui_lang"] = lang
    prefs["settings_view_mode"] = "advanced" if advanced_settings else "basic"
    prefs["timeline_assembly_method"] = "xml"
    prefs["force_xml_assembly"] = True
    prefs["auto_check_updates"] = False
    prefs["ui_scale_mode"] = "manual"
    prefs["ui_scale_pct"] = int(scale)
    prefs["show_timeline_preview"] = True
    prefs["show_video_preview"] = True
    saved = dict(prefs)

    os_doc = MagicMock()
    os_doc.is_win = False
    os_doc.is_mac = False
    os_doc.is_dev = True
    os_doc.repo_root = _REPO_ROOT
    os_doc.install_dir = tmp_dir
    os_doc.app_data_dir = tmp_dir
    os_doc.home_dir = tmp_dir
    os_doc.saves_dir = os.path.join(tmp_dir, "saves")
    os_doc.temp_dir = os.path.join(tmp_dir, "temp")
    os_doc.models_dir = os.path.join(tmp_dir, "models")
    os_doc.bin_dir = os.path.join(tmp_dir, "bin")
    os_doc.log_file = os.path.join(tmp_dir, "badwords_debug.log")
    os_doc.settings_file = os.path.join(tmp_dir, "settings.json")
    os_doc.settings = saved
    os_doc.user_data = {"telemetry_opt_in": False, "telemetry_geo": False, "auto_crash_report": True}
    os.makedirs(os_doc.saves_dir, exist_ok=True)
    os.makedirs(os.path.join(tmp_dir, "bin"), exist_ok=True)
    os.makedirs(os_doc.temp_dir, exist_ok=True)
    os.makedirs(os_doc.models_dir, exist_ok=True)
    autosave_dir = os.path.join(tmp_dir, "autosave")
    os.makedirs(autosave_dir, exist_ok=True)

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    ffprobe_bin = shutil.which("ffprobe")
    os_doc.get_autosave_dir.return_value = autosave_dir
    os_doc.get_temp_folder.return_value = os_doc.temp_dir
    os_doc.get_venv_python_path.return_value = sys.executable
    os_doc.get_ffmpeg_cmd.return_value = ffmpeg_bin
    os_doc.get_ffprobe_cmd.return_value = ffprobe_bin
    os_doc.get_short_path.side_effect = lambda p: p
    os_doc.has_nvidia_support.return_value = False
    os_doc.get_resolve_edition_info.return_value = {"edition": "Studio", "is_21_1_or_newer": False}
    os_doc.get_resolve_installation_info.return_value = {"installed": True, "edition": "Studio"}
    os_doc.get_telemetry_pref.return_value = True
    os_doc.get_all_prefs.side_effect = lambda: dict(saved)
    os_doc.save_all_prefs.side_effect = lambda d: saved.update(d)
    os_doc.get_subprocess_kwargs.return_value = {}
    os_doc.is_window_topmost.return_value = False
    os_doc.set_always_on_top.return_value = False
    os_doc.register_active_temp_path.return_value = None

    rh = MagicMock()
    rh.fps = 24.0
    rh.is_connected.return_value = bool(resolve_connected)
    rh.is_bridge_connected.return_value = bool(resolve_connected)
    rh.is_free_21_1_or_newer.return_value = False
    rh.get_current_project_name.return_value = "Podcast Episode 14" if resolve_connected else ""
    rh.get_all_timelines.return_value = ["Main Edit Timeline", "A-Roll Rough Cut"]
    rh.get_current_timeline_name.return_value = "Main Edit Timeline"
    rh.get_timeline_tracks.return_value = ["A1 - Dialogue", "A2 - SFX", "V1 - Camera A"]
    rh.get_timeline_start_frame.return_value = 0
    rh.get_timeline_fps.return_value = 24.0
    rh.get_audio_track_subtypes.return_value = []

    engine = AudioEngine(os_doc, rh)
    engine.current_lang = lang
    engine.ffmpeg_cmd = ffmpeg_bin
    engine._saved_prefs = saved
    return engine


def _patch_offscreen_screen(app, width: int, height: int):
    """
    Qt's offscreen plugin defaults primaryScreen() to 800x800, which skews sidebar aspect
    ratios and clamps dialogs in fit_dialog_to_screen(). Provide a realistic desktop screen.
    """
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QScreen

    if not hasattr(QScreen, "_bw_orig_geometry"):
        QScreen._bw_orig_geometry = QScreen.geometry
        QScreen._bw_orig_available_geometry = QScreen.availableGeometry

    scr_w = max(1920, int(width) + 80)
    scr_h = max(1080, int(height) + 80)
    QScreen.geometry = lambda self: QRect(0, 0, scr_w, scr_h)
    QScreen.availableGeometry = lambda self: QRect(0, 0, scr_w, scr_h - 40)
    app.processEvents()


def _create_main_window(engine):
    from gui.main_window import BadWordsGUI

    orig = (
        BadWordsGUI._populate_timeline_track_combos,
        BadWordsGUI.check_telemetry,
        BadWordsGUI._start_update_check,
        BadWordsGUI._preload_settings,
        BadWordsGUI._check_crash_recovery,
    )
    BadWordsGUI._populate_timeline_track_combos = lambda self: None
    BadWordsGUI.check_telemetry = lambda self: None
    BadWordsGUI._start_update_check = lambda self: None
    BadWordsGUI._preload_settings = lambda self: None
    BadWordsGUI._check_crash_recovery = lambda self: None
    try:
        win = BadWordsGUI(engine, engine.resolve_handler)
    finally:
        (
            BadWordsGUI._populate_timeline_track_combos,
            BadWordsGUI.check_telemetry,
            BadWordsGUI._start_update_check,
            BadWordsGUI._preload_settings,
            BadWordsGUI._check_crash_recovery,
        ) = orig
    return win


def _cleanup_main_window(app, win):
    from PySide6.QtCore import QTimer
    # Stop every QTimer owned by the window (e.g. HF-14 _settings_preload_timer,
    # _bridge_watch_timer, update_timer, autosave) so closed capture windows never
    # fire background SettingsDialog preloads during multi-capture test runs.
    try:
        for tmr in win.findChildren(QTimer):
            try:
                tmr.stop()
            except Exception:
                pass
    except Exception:
        pass
    for attr in ("_settings_preload_timer", "_settings_preload_step_timer", "_bridge_watch_timer", "_hint_timer"):
        tmr = getattr(win, attr, None)
        if tmr is not None:
            try:
                tmr.stop()
            except Exception:
                pass
    try:
        if getattr(win, "_settings_dialog", None) is not None:
            win._settings_dialog.close()
            win._settings_dialog.deleteLater()
            win._settings_dialog = None
    except Exception:
        pass
    try:
        if getattr(win, "autosave_manager", None) is not None and getattr(win.autosave_manager, "_timer", None):
            win.autosave_manager._timer.stop()
    except Exception:
        pass
    try:
        wt = getattr(win, "waveform_timeline", None)
        if wt is not None and getattr(wt, "_worker", None) is not None and wt._worker.isRunning():
            wt._worker.requestInterruption()
            wt._worker.wait(1000)
    except Exception:
        pass
    try:
        ap = getattr(win, "audio_preview", None)
        if ap is not None and getattr(ap, "player", None) is not None:
            ap.player.stop()
            from PySide6.QtCore import QUrl
            ap.player.setSource(QUrl())
            ap.player.setAudioOutput(None)
            ap.player.setVideoSink(None)
    except Exception:
        pass
    app.removeEventFilter(win)
    if getattr(win, "_global_app_filter", None):
        app.removeEventFilter(win._global_app_filter)
    win.setUpdatesEnabled(False)
    win.hide()
    win.closeEvent = lambda e: e.accept()
    win.close()
    win.deleteLater()
    app.processEvents()


def _resolve_bws_source(args) -> Optional[str]:
    if getattr(args, "mock", False):
        return None
    if getattr(args, "bws", None):
        p = os.path.abspath(args.bws)
        if not os.path.isfile(p):
            raise FileNotFoundError(f".bws project file not found: {p}")
        return p
    if os.path.isfile(DEFAULT_BWS_PATH):
        return DEFAULT_BWS_PATH
    return None


def _load_project_into_window(app, win, engine, bws_path: Optional[str], tmp_dir: str):
    """
    Loads either a real .bws archive (via engine.load_bws + _apply_imported_project +
    synchronous WaveformExtractor) or clean built-in mock data into BadWordsGUI.
    Returns (project_state, bws_extras).
    """
    from engine.waveform import WaveformExtractor

    if bws_path:
        from gui.components.waveform_timeline import WaveformTimelineWidget

        project_state, _segments, bws_extras = engine.load_bws(bws_path)
        meta = {
            "bws_extras": bws_extras,
            "missing_media": [],
            "target_name": (project_state.get("transcription_source") or {}).get("timeline_name", ""),
        }
        win._pre_import_stack_idx = 0
        # Suppress async WaveformWorker during import so we extract synchronously without thread races
        orig_load_from_audio = WaveformTimelineWidget.load_from_audio
        WaveformTimelineWidget.load_from_audio = lambda self, *a, **kw: None
        try:
            win._apply_imported_project(project_state, meta)
        finally:
            WaveformTimelineWidget.load_from_audio = orig_load_from_audio

        wt = getattr(win.audio_preview, "waveform_timeline", None)
        audio_path = bws_extras.get("audio_path")
        if wt is not None:
            if audio_path and os.path.isfile(audio_path):
                peaks = WaveformExtractor.extract_from_file(
                    audio_path,
                    points_per_second=400,
                    cache_dir=tmp_dir,
                    ffmpeg_cmd=engine.ffmpeg_cmd,
                )
                if peaks is not None:
                    wt._audio_path = audio_path
                    tl_name = (project_state.get("transcription_source") or {}).get("timeline_name", "")
                    if tl_name:
                        wt._clip_name = tl_name
                    wt._on_peaks_ready(peaks, audio_path)
            wt.set_words_data(project_state.get("words_data", []))
        app.processEvents()
        return project_state, bws_extras

    # Built-in fallback data (--mock or missing demo.bws)
    words = _build_mock_words()
    peaks = _build_mock_peaks()
    project_state = {
        "words_data": words,
        "script_content": (
            "Hey everyone, today we're cleaning up dead air fast.\n"
            "Let's cut all those retakes and pauses automatically.\n"
            "Once it looks good, just hit Assemble or export to Resolve."
        ),
        "auto_cut_colors": ["Violet"],
        "transcription_source": {
            "source_type": "file",
            "source_files": ["sample_recording.mov"],
            "timeline_name": "sample_recording.mov",
            "track_names": [],
            "all_tracks": True,
        },
        "analysis_time": "0:08",
    }
    win._transcription_source = project_state["transcription_source"]
    win.current_source_type = "file"
    win._apply_project_auto_cut_colors(["Violet"], refresh_preview=False)
    if hasattr(win, "text_script"):
        win.text_script.setText(project_state["script_content"])
    if hasattr(win, "_title_bar"):
        win._title_bar.activate_transcription_mode()
        win._title_bar.set_source_info("sample_recording.mov", win.txt("txt_all"))
    win.text_canvas.load_data(words)
    wt = win.audio_preview.waveform_timeline
    wt._audio_path = "mock_sample.flac"
    wt._clip_name = "sample_recording.mov"
    wt._on_peaks_ready(peaks, "mock_sample.flac")
    wt.set_words_data(words)
    win.audio_preview.controls_widget.show()
    win.audio_preview.show()
    win.go_to_page(2)
    app.processEvents()
    return project_state, {"audio_path": None}


def _apply_video_frame_and_state(win, args, mockup_dir: str) -> None:
    """Applies requested video state and injects custom/detected/fallback 16:9 frame into VideoPreviewWidget."""
    from PySide6.QtGui import QImage

    ap = getattr(win, "audio_preview", None)
    if ap is None:
        return
    vp = getattr(ap, "video_preview_widget", None)
    if vp is None:
        return

    req_state = (getattr(args, "video_state", None) or "auto").lower()
    if getattr(args, "hide_video", False):
        req_state = "hidden"
    elif getattr(args, "show_video", False) and req_state == "auto":
        req_state = "frame"

    if req_state == "hidden":
        ap.show_video = False
        ap._pref_show_video = False
        if hasattr(ap, "btn_toggle_video"):
            ap.btn_toggle_video.blockSignals(True)
            ap.btn_toggle_video.setChecked(False)
            ap.btn_toggle_video.blockSignals(False)
        ap._apply_modularity_state()
        return

    if req_state == "audio-only":
        ap._is_audio_only_source = True
        ap.show_video = False
        if hasattr(ap, "btn_toggle_video"):
            ap.btn_toggle_video.blockSignals(True)
            ap.btn_toggle_video.setChecked(False)
            ap.btn_toggle_video.blockSignals(False)
        vp.show_loading(False)
        vp.show_placeholder(True, win.txt("lbl_audio_only", "Audio Only"))
        ap._apply_modularity_state()
        return

    # Load explicit or auto-detected frame
    frame_path = discover_video_frame_path(getattr(args, "video_frame", None), mockup_dir=mockup_dir)
    if req_state == "auto" and not frame_path:
        # PO rule: when no demo_frame.* exists in mockup_assets, hide Video Preview completely
        ap._is_audio_only_source = True
        ap.show_video = False
        ap._pref_show_video = False
        if hasattr(ap, "btn_toggle_video"):
            ap.btn_toggle_video.blockSignals(True)
            ap.btn_toggle_video.setChecked(False)
            ap.btn_toggle_video.blockSignals(False)
        ap._apply_modularity_state()
        return

    # All remaining states display the 16:9 monitor
    ap._is_audio_only_source = False
    ap.show_video = True
    ap._pref_show_video = True
    if hasattr(ap, "btn_toggle_video"):
        ap.btn_toggle_video.blockSignals(True)
        ap.btn_toggle_video.setChecked(True)
        ap.btn_toggle_video.blockSignals(False)
    ap._apply_modularity_state()

    if req_state == "loading":
        vp.show_loading(True, win.txt("msg_proxy_initializing", "Initializing render..."))
        return
    if req_state == "progress":
        pct = max(0, min(100, int(getattr(args, "progress", 42) or 42)))
        vp.set_loading_progress(pct, win.txt("lbl_generating_preview", "Generating preview..."))
        return
    if req_state == "cancelled":
        vp.show_proxy_cancelled(
            win.txt("msg_proxy_cancelled", "Proxy render cancelled."),
            win.txt("btn_retry_proxy_render", "Retry render"),
        )
        return
    if req_state == "resolve-disabled":
        vp.show_proxy_disabled_banner(True)
        return

    img = None
    if frame_path:
        loaded = QImage(frame_path)
        if not loaded.isNull():
            img = loaded
    if img is None:
        img = generate_studio_fallback_frame(1280, 720)

    vp.show_loading(False)
    vp.show_proxy_disabled_banner(False)
    vp.show_placeholder(False)
    if vp.video_widget is not None:
        vp.video_widget._frame_image = img
        vp.video_widget.show()
        vp.video_widget.update()
    if req_state == "file-4k-hint":
        vp.show_file_proxy_hint(True, resolution="360p")
    else:
        vp.show_file_proxy_hint(False)


def _set_activity_panels(win, left_panel: str, right_panel: str):
    """Sets left and right activity panels cleanly without stale state."""
    from gui.widgets.buttons import SidebarButton

    for panel_attr, is_right, target in (
        ("_panel_left", False, (left_panel or "none").strip().lower()),
        ("_panel_right", True, (right_panel or "none").strip().lower()),
    ):
        panel_widget = getattr(win, panel_attr, None)
        if panel_widget is None:
            continue
        # Close currently active button on this side if needed
        active_id = None
        for btn in win.findChildren(SidebarButton):
            if btn.is_right_side == is_right and btn.is_active:
                active_id = btn.activity_id
                break
        if target in ("none", "off", "closed", ""):
            if active_id is not None:
                win._toggle_activity(active_id)
            elif panel_widget.isVisible():
                panel_widget.hide()
        elif target in getattr(win, "activities", {}):
            if active_id != target:
                win._toggle_activity(target)


def _parse_word_selection(spec: str) -> Optional[Tuple[int, int]]:
    if not spec:
        return None
    s = str(spec).strip()
    if "-" in s:
        parts = s.split("-", 1)
        return int(parts[0].strip()), int(parts[1].strip())
    if "," in s:
        ids = [int(p.strip()) for p in s.split(",") if p.strip()]
        if ids:
            return min(ids), max(ids)
    val = int(s)
    return val, val


def _apply_editor_options(app, win, args, mockup_dir: str, default_left: str = "silence", default_right: str = "main_panel"):
    ap = getattr(win, "audio_preview", None)
    wt = getattr(ap, "waveform_timeline", None) if ap else None

    if ap is not None:
        if getattr(args, "show_timeline", False):
            ap.show_timeline = True
            if hasattr(ap, "btn_toggle_timeline"):
                ap.btn_toggle_timeline.setChecked(True)
        elif getattr(args, "hide_timeline", False):
            ap.show_timeline = False
            if hasattr(ap, "btn_toggle_timeline"):
                ap.btn_toggle_timeline.setChecked(False)

        if getattr(args, "dock_height", None):
            ap._custom_media_height = int(args.dock_height)

        if getattr(args, "word_bounds", False) and hasattr(ap, "btn_word_bounds"):
            ap.btn_word_bounds.setChecked(True)
            ap.toggle_word_bounds()
        elif getattr(args, "no_word_bounds", False) and hasattr(ap, "btn_word_bounds"):
            ap.btn_word_bounds.setChecked(False)
            ap.toggle_word_bounds()

        if getattr(args, "skip_cuts", False) and hasattr(ap, "btn_skip_cuts"):
            ap.btn_skip_cuts.setChecked(True)
            ap.toggle_skip_cuts()
        elif getattr(args, "no_skip_cuts", False) and hasattr(ap, "btn_skip_cuts"):
            ap.btn_skip_cuts.setChecked(False)
            ap.toggle_skip_cuts()

        if getattr(args, "snap", False) and hasattr(ap, "btn_snap_magnet"):
            ap.btn_snap_magnet.setChecked(True)
            ap.toggle_snap()
        elif getattr(args, "no_snap", False) and hasattr(ap, "btn_snap_magnet"):
            ap.btn_snap_magnet.setChecked(False)
            ap.toggle_snap()

    if getattr(args, "cut_silence", False) and hasattr(win, "tgl_silence_cut"):
        win.tgl_silence_cut.setChecked(True, animated=False)
    elif getattr(args, "no_cut_silence", False) and hasattr(win, "tgl_silence_cut"):
        win.tgl_silence_cut.setChecked(False, animated=False)

    # Apply requested active marker tool (e.g. red/blue/green/eraser)
    marker_req = (getattr(args, "marker", None) or "").strip().lower()
    if marker_req and hasattr(win, "marker_btn_group") and win.marker_btn_group is not None:
        marker_map = {"red": "bad", "blue": "repeat", "green": "typo", "eraser": "eraser"}
        target_status = marker_map.get(marker_req, marker_req)
        for btn in win.marker_btn_group.buttons():
            if str(btn.property("status_id") or "").lower() == target_status:
                btn.setChecked(True)
                break

    # Apply pinned favorites into Workspace & Markers (e.g. cut_violet,show_typos,show_inaudible)
    favs_spec = getattr(args, "favorites", None)
    if favs_spec and hasattr(win, "_pin_buttons"):
        pin_ids = [p.strip() for p in str(favs_spec).split(",") if p.strip()]
        existing_favs = getattr(win, "_favorite_proxies", {}) or {}
        for fid in pin_ids:
            if fid in win._pin_buttons and fid not in existing_favs:
                win._pin_buttons[fid].click()
                existing_favs = getattr(win, "_favorite_proxies", {}) or {}

    left_p = args.left_panel if args.left_panel is not None else default_left
    right_p = args.right_panel if args.right_panel is not None else default_right
    _set_activity_panels(win, left_p, right_p)

    _apply_video_frame_and_state(win, args, mockup_dir=mockup_dir)

    playhead = float(args.playhead) if args.playhead is not None else 0.0
    if wt is not None and wt._duration > 0:
        playhead = max(0.0, min(wt._duration, playhead))
        wt.set_playhead_time(playhead)
        zoom = float(args.zoom) if args.zoom is not None else 1.0
        if zoom > 1.0:
            wt.set_zoom(zoom, center_time=playhead)
            if args.view_start is not None:
                wt.scroll_to_time(float(args.view_start))
        else:
            wt.set_zoom(1.0, center_time=0.0)

    if ap is not None:
        ap._start_pos_s = playhead
        ap._cut_cache_ver = -1
        if hasattr(ap, "lbl_timecode"):
            ap.lbl_timecode.setText(ap._format_timecode(playhead))
        ap._refresh_seek_time_labels(playhead)
        if hasattr(ap, "_update_highlight_at_time"):
            ap._update_highlight_at_time(playhead)
        ap.update_seek_margins()

    app.processEvents()

    # Reflow transcript canvas for final center width after panels settle
    if hasattr(win, "text_canvas") and win.text_canvas:
        win.text_canvas._calculate_layout()
        if getattr(args, "scroll_top", False) and hasattr(win, "scroll_area"):
            win.scroll_area.verticalScrollBar().setValue(0)
        elif getattr(args, "scroll_word", None) is not None and hasattr(win, "scroll_area"):
            target_id = int(args.scroll_word)
            for w in win.text_canvas.words_data:
                if w.get("id") == target_id and w.get("_rect"):
                    y = max(0, int(w["_rect"].top()) - 80)
                    win.scroll_area.verticalScrollBar().setValue(y)
                    break

        sel = _parse_word_selection(args.select_words) if getattr(args, "select_words", None) else None
        if sel is not None:
            win.text_canvas._is_text_selecting = True
            win.text_canvas._text_selection_start_word_id = sel[0]
            win.text_canvas._text_selection_current_word_id = sel[1]

        box_sel = _parse_word_selection(args.box_select) if getattr(args, "box_select", None) else None
        if box_sel is not None:
            from PySide6.QtCore import QPoint

            rects = [
                w["_rect"]
                for w in win.text_canvas.words_data
                if box_sel[0] <= int(w.get("id", -1)) <= box_sel[1] and w.get("_rect") is not None
            ]
            if rects:
                min_x = int(min(r.left() for r in rects)) - 6
                min_y = int(min(r.top() for r in rects)) - 4
                max_x = int(max(r.right() for r in rects)) + 6
                max_y = int(max(r.bottom() for r in rects)) + 4
                win.text_canvas._is_box_selecting = True
                win.text_canvas._selection_start_pos = QPoint(min_x, min_y)
                win.text_canvas._selection_current_pos = QPoint(max_x, max_y)

        win.text_canvas.update()

    if getattr(args, "search", None) and hasattr(win, "search_overlay"):
        try:
            win.search_overlay.open_search()
            if hasattr(win.search_overlay, "input_search"):
                win.search_overlay.input_search.setText(str(args.search))
        except Exception:
            pass

    app.processEvents()
    if wt is not None:
        wt.repaint()
        app.processEvents()


def _enter_side_by_side_sync(app, win, args, mockup_dir: str):
    """Enters Side-by-Side Script Comparison synchronously with no timer lag."""
    import algorithms

    script_text = win.text_script.toPlainText().strip() if hasattr(win, "text_script") else ""
    if not script_text:
        script_text = (
            "Today I want to show you how to set up a clean rough cut.\n"
            "Let's compare the original script directly against the spoken transcript."
        )
        win.text_script.setText(script_text)

    win._is_sbs_active = True
    for btn_attr in (
        "text_script",
        "btn_import_script",
        "btn_clear_script",
        "btn_analyze_compare",
        "btn_analyze_standalone",
        "btn_side_by_side_compare",
    ):
        w = getattr(win, btn_attr, None)
        if w is not None:
            w.hide()
    if hasattr(win, "btn_exit_sbs_text"):
        win.btn_exit_sbs_text.show()

    # Right panel defaults to none in SBS unless user explicitly requested one
    right_p = args.right_panel if args.right_panel is not None else "none"
    left_p = args.left_panel if args.left_panel is not None else "none"
    _set_activity_panels(win, left_p, right_p)

    # Populate _dp_script_index alignment when not pre-cached in .bws
    cur_words = copy.deepcopy(win.text_canvas.words_data or [])
    if cur_words and not any("_dp_script_index" in w for w in cur_words if isinstance(w, dict)):
        updated_words = win.engine.run_comparison_analysis(script_text, cur_words)
        for w in (updated_words or []):
            if isinstance(w, dict) and not (w.get("is_inaudible") or w.get("type") == "inaudible"):
                win._calculate_visual_layer(w)
        win.text_canvas.words_data = updated_words
        if getattr(win, "waveform_timeline", None) is not None:
            win.waveform_timeline.set_words_data(updated_words)

    rows = algorithms.build_side_by_side_alignment(script_text, win.text_canvas.words_data)
    win.text_canvas.is_sbs_mode = True
    win.text_canvas.sbs_rows = rows
    win.editor_view_stack.setCurrentIndex(0)

    _apply_editor_options(app, win, args, mockup_dir=mockup_dir, default_left=left_p, default_right=right_p)


def _find_element_widget(root, element_name: str):
    """
    Finds ANY target widget on root by:
      1. Semantic alias (e.g. waveform_timeline, video_preview, nle_notice)
      2. Activity panel name (e.g. panel_silence, panel_colors, panel_assembly) - auto-opens it
      3. Dotted Python attribute path on root (e.g. btn_assemble, audio_preview.btn_play)
      4. Qt objectName (optionally with #index, e.g. DockPillGroup#1)
    """
    from PySide6.QtWidgets import QWidget

    key = str(element_name or "").strip()
    norm = _ELEMENT_ALIAS_SYNONYMS.get(key.lower(), key.lower())

    direct_map = {
        "waveform_timeline": lambda r: getattr(getattr(r, "audio_preview", None), "waveform_timeline", None) or getattr(r, "waveform_timeline", None),
        "video_preview": lambda r: getattr(getattr(r, "audio_preview", None), "video_preview_widget", None),
        "audio_preview": lambda r: getattr(r, "audio_preview", None),
        "playback_controls": lambda r: getattr(getattr(r, "audio_preview", None), "controls_widget", None),
        "transcript": lambda r: getattr(r, "scroll_area", None) or getattr(r, "text_canvas", None),
        "sidebar_left": lambda r: getattr(r, "_sidebar_left", None),
        "sidebar_right": lambda r: getattr(r, "_sidebar_right", None),
        "panel_left": lambda r: getattr(r, "_panel_left", None),
        "panel_right": lambda r: getattr(r, "_panel_right", None),
        "top_bar": lambda r: getattr(r, "_title_bar", None) or getattr(r, "_tb", None),
        "status_island": lambda r: getattr(r, "top_island", None),
        "search_overlay": lambda r: getattr(r, "search_overlay", None),
        "editor_area": lambda r: getattr(r, "_stack", None),
        "nle_notice": lambda r: getattr(r, "nle_notice_banner", None),
        "settings_sidebar": lambda r: r.findChild(QWidget, "SettingsLeftPanel"),
        "notes_card": lambda r: r.findChild(QWidget, "notes_card"),
        "hub_cards_row": lambda r: r.findChild(QWidget, "hub_cards_row"),
        "hub_card_resolve": lambda r: r.findChild(QWidget, "hub_card_resolve"),
        "hub_card_file": lambda r: r.findChild(QWidget, "hub_card_file"),
        "hub_card_continue": lambda r: r.findChild(QWidget, "hub_card_continue"),
        "hub_import_bar": lambda r: r.findChild(QWidget, "hub_import_bar"),
        "hub_recent_section": lambda r: r.findChild(QWidget, "hub_recent_section"),
        "hub_recent_table": lambda r: r.findChild(QWidget, "hub_recent_table"),
        "hub_search_input": lambda r: r.findChild(QWidget, "hub_search_input"),
    }

    if norm in direct_map:
        w = direct_map[norm](root)
        if w is not None:
            return w

    # Auto-open and return any specific left/right activity panel
    if norm in _ACTIVITY_ELEMENT_MAP and hasattr(root, "activities") and hasattr(root, "_toggle_activity"):
        act_id = _ACTIVITY_ELEMENT_MAP[norm]
        act_widget = root.activities.get(act_id)
        if act_widget is not None:
            from gui.widgets.buttons import SidebarButton

            is_active = any(
                btn.activity_id == act_id and btn.is_active
                for btn in root.findChildren(SidebarButton)
            )
            if not is_active:
                root._toggle_activity(act_id)
            return act_widget

    # Try dotted attribute path on root (e.g. btn_assemble, audio_preview.slider_vol)
    cur = root
    attr_ok = True
    for part in key.split("."):
        if hasattr(cur, part):
            cur = getattr(cur, part)
        else:
            attr_ok = False
            break
    if attr_ok and isinstance(cur, QWidget):
        return cur

    # Support objectName#index disambiguation (e.g. DockPillGroup#0, DockPillGroup#1)
    obj_name = key
    obj_idx: Optional[int] = None
    if "#" in key:
        head, tail = key.rsplit("#", 1)
        if tail.isdigit():
            obj_name = head
            obj_idx = int(tail)

    matches = [
        child for child in root.findChildren(QWidget)
        if child.objectName() == obj_name
    ]
    if not matches:
        matches = [
            child for child in root.findChildren(QWidget)
            if child.objectName().lower() == obj_name.lower()
        ]
    if matches:
        if obj_idx is not None:
            if 0 <= obj_idx < len(matches):
                return matches[obj_idx]
            raise ValueError(
                f"Element index #{obj_idx} out of range for '{obj_name}' (found {len(matches)} matches)."
            )
        visible_matches = [m for m in matches if m.isVisible()]
        return visible_matches[0] if visible_matches else matches[0]

    raise ValueError(
        f"Unknown element '{element_name}'. Run --list or --inspect --view <view> to discover aliases, attr paths, and objectNames."
    )


def _inspect_widgets(root) -> None:
    """Prints all visible widgets on root with attribute paths, objectNames, classes, and geometry."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QWidget

    attr_by_id: Dict[int, List[str]] = {}
    for attr_name in dir(root):
        if attr_name.startswith("__"):
            continue
        try:
            val = getattr(root, attr_name)
        except Exception:
            continue
        if isinstance(val, QWidget):
            attr_by_id.setdefault(id(val), []).append(attr_name)
            for sub_name in dir(val):
                if sub_name.startswith("__"):
                    continue
                try:
                    sub_val = getattr(val, sub_name)
                except Exception:
                    continue
                if isinstance(sub_val, QWidget):
                    attr_by_id.setdefault(id(sub_val), []).append(f"{attr_name}.{sub_name}")

    obj_counts: Dict[str, int] = {}
    rows: List[str] = []
    for child in root.findChildren(QWidget):
        if not child.isVisible() or child.width() <= 0 or child.height() <= 0:
            continue
        pos = child.mapTo(root, QPoint(0, 0))
        oname = child.objectName()
        oname_disp = "-"
        if oname:
            idx = obj_counts.get(oname, 0)
            obj_counts[oname] = idx + 1
            oname_disp = f"{oname}" if idx == 0 else f"{oname}#{idx}"
        attrs = attr_by_id.get(id(child), [])
        attr_disp = ",".join(attrs[:2]) if attrs else "-"
        cls_name = child.__class__.__name__
        txt = ""
        if hasattr(child, "text") and callable(child.text):
            try:
                raw_t = str(child.text() or "").strip().replace("\n", " ")
                if raw_t:
                    txt = raw_t[:28]
            except Exception:
                pass
        rows.append(
            f"  {cls_name:24s} | rect=({pos.x():4d},{pos.y():4d},{child.width():4d},{child.height():4d}) | "
            f"obj={oname_disp:26s} | attr={attr_disp:30s}" + (f" | {txt!r}" if txt else "")
        )

    print(f"=== Visible Widgets on {root.__class__.__name__} ({root.width()}x{root.height()}) ===")
    for r in rows:
        try:
            print(r)
        except BrokenPipeError:
            return


def _grab_target_pixmap(app, root, element_name: Optional[str], pad: int = 0):
    from PySide6.QtCore import QPoint, QRect

    app.processEvents()
    if not element_name:
        return root.grab()

    target = _find_element_widget(root, element_name)
    if not target.isVisible():
        target.show()
        app.processEvents()
    target.repaint()
    app.processEvents()

    if pad > 0:
        win_pix = root.grab()
        top_left = target.mapTo(root, QPoint(0, 0))
        crop_rect = QRect(
            top_left.x() - pad,
            top_left.y() - pad,
            target.width() + 2 * pad,
            target.height() + 2 * pad,
        ).intersected(QRect(0, 0, win_pix.width(), win_pix.height()))
        if crop_rect.isValid() and crop_rect.width() > 0 and crop_rect.height() > 0:
            return win_pix.copy(crop_rect)
    return target.grab()


def _parse_crop(crop_str: Optional[str]):
    if not crop_str:
        return None
    parts = [int(p.strip()) for p in str(crop_str).split(",")]
    if len(parts) != 4 or parts[2] <= 0 or parts[3] <= 0:
        raise ValueError(f"Invalid --crop '{crop_str}'. Expected x,y,w,h with w>0 and h>0.")
    return tuple(parts)


def _gaussian_kernel_1d(sigma: float):
    import numpy as np

    radius = max(1, int(round(sigma * 3.0)))
    x = np.arange(-radius, radius + 1, dtype=np.float32)
    k = np.exp(-(x * x) / (2.0 * sigma * sigma))
    k /= np.sum(k)
    return k, radius


def _blur_2d_separable(arr, sigma: float):
    import numpy as np

    k, rad = _gaussian_kernel_1d(sigma)
    h, w = arr.shape
    padded_x = np.pad(arr, ((0, 0), (rad, rad)), mode="constant", constant_values=0.0)
    tmp = np.zeros_like(arr, dtype=np.float32)
    for idx, weight in enumerate(k):
        tmp += weight * padded_x[:, idx:idx + w]
    padded_y = np.pad(tmp, ((rad, rad), (0, 0)), mode="constant", constant_values=0.0)
    out = np.zeros_like(arr, dtype=np.float32)
    for idx, weight in enumerate(k):
        out += weight * padded_y[idx:idx + h, :]
    return out


def apply_output_mode(
    pixmap,
    mode: str = "raw",
    radius: int = 10,
    shadow_pad: int = 24,
):
    """
    Formats a captured QPixmap into final QImage:
    - raw: clean sharp pixels without outer background, border, or shadow.
    - reddit: RGBA image with transparent canvas, rounded corners, and a soft
      feathered outer shadow that separates dark UI from both light and dark Reddit backgrounds.
    """
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
    import numpy as np

    src_img = pixmap.toImage().convertToFormat(QImage.Format_RGBA8888)
    if mode == "raw":
        return src_img

    w = src_img.width()
    h = src_img.height()
    r = max(0, min(int(radius), w // 4, h // 4))
    pad = max(8, int(shadow_pad))

    # 1. Clip UI screenshot cleanly to rounded rectangle (with subtle 1px inner edge for dark themes)
    clipped = QImage(w, h, QImage.Format_RGBA8888)
    clipped.fill(QColor(0, 0, 0, 0))
    cp = QPainter(clipped)
    cp.setRenderHint(QPainter.Antialiasing, True)
    cp.setRenderHint(QPainter.SmoothPixmapTransform, True)
    clip_path = QPainterPath()
    if r > 0:
        clip_path.addRoundedRect(QRectF(0.0, 0.0, float(w), float(h)), float(r), float(r))
    else:
        clip_path.addRect(QRectF(0.0, 0.0, float(w), float(h)))
    cp.setClipPath(clip_path)
    cp.drawImage(0, 0, src_img)
    cp.setClipping(False)
    if r > 0:
        cp.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
        cp.drawRoundedRect(QRectF(0.5, 0.5, float(w) - 1.0, float(h) - 1.0), float(r), float(r))
    else:
        cp.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
        cp.drawRect(QRectF(0.5, 0.5, float(w) - 1.0, float(h) - 1.0))
    cp.end()

    # 2. Build smooth Gaussian drop shadow mask on transparent outer canvas
    out_w = w + 2 * pad
    out_h = h + 2 * pad
    offset_y = max(1, min(4, pad // 6))

    mask_img = QImage(out_w, out_h, QImage.Format_Grayscale8)
    mask_img.fill(0)
    mp = QPainter(mask_img)
    mp.setRenderHint(QPainter.Antialiasing, True)
    mp.setPen(Qt.NoPen)
    mp.setBrush(QColor(255, 255, 255))
    if r > 0:
        mp.drawRoundedRect(QRectF(float(pad), float(pad + offset_y), float(w), float(h)), float(r), float(r))
    else:
        mp.drawRect(QRectF(float(pad), float(pad + offset_y), float(w), float(h)))
    mp.end()

    ptr = mask_img.bits()
    bpl = mask_img.bytesPerLine()
    buf = np.frombuffer(ptr, dtype=np.uint8).reshape((out_h, bpl))[:, :out_w]
    mask_f = buf.astype(np.float32) / 255.0

    sigma = max(4.0, float(pad) * 0.34)
    if out_w * out_h > 400_000 and sigma >= 4.0:
        # Smooth C++ 2x downscale -> separable blur -> smooth C++ upscale (identical soft shadow, ~8x faster at 2K)
        sw = max(16, out_w // 2)
        sh = max(16, out_h // 2)
        small_mask = mask_img.scaled(sw, sh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        s_ptr = small_mask.bits()
        s_bpl = small_mask.bytesPerLine()
        s_buf = np.frombuffer(s_ptr, dtype=np.uint8).reshape((sh, s_bpl))[:, :sw]
        s_blur = _blur_2d_separable(s_buf.astype(np.float32) / 255.0, sigma=sigma / 2.0)
        s_u8 = np.clip(s_blur * 255.0, 0.0, 255.0).astype(np.uint8)
        s_qimg = QImage(s_u8.data, sw, sh, sw, QImage.Format_Grayscale8).copy()
        up_img = s_qimg.scaled(out_w, out_h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        u_ptr = up_img.bits()
        u_bpl = up_img.bytesPerLine()
        blurred = np.frombuffer(u_ptr, dtype=np.uint8).reshape((out_h, u_bpl))[:, :out_w].astype(np.float32) / 255.0
    else:
        blurred = _blur_2d_separable(mask_f, sigma=sigma)

    # Guarantee outermost 1px rim is strictly transparent (alpha == 0)
    blurred[0, :] = 0.0
    blurred[-1, :] = 0.0
    blurred[:, 0] = 0.0
    blurred[:, -1] = 0.0

    shadow_alpha = np.clip(blurred * 0.46 * 255.0, 0.0, 255.0).astype(np.uint8)

    shadow_rgba = np.zeros((out_h, out_w, 4), dtype=np.uint8)
    shadow_rgba[:, :, 3] = shadow_alpha
    out_img = QImage(shadow_rgba.data, out_w, out_h, out_w * 4, QImage.Format_RGBA8888).copy()

    # 3. Composite clipped UI screenshot onto the soft shadow canvas
    fp = QPainter(out_img)
    fp.setCompositionMode(QPainter.CompositionMode_SourceOver)
    fp.drawImage(pad, pad, clipped)
    fp.end()
    return out_img


def _snap_toggle_switches(root) -> None:
    """Completes any in-flight ToggleSwitch property animations before grabbing pixels."""
    try:
        from PySide6.QtGui import QColor
        from gui.widgets.buttons import ToggleSwitch
        import config

        for ts in root.findChildren(ToggleSwitch):
            if getattr(ts, "_anim_group", None):
                ts._anim_group.stop()
            if getattr(ts, "_color_anim", None):
                ts._color_anim.stop()
            checked = bool(getattr(ts, "_is_checked", False))
            ts._bg_color = QColor("#1ed760") if checked else QColor("#555555")
            thumb_size = config.S(16)
            ts._thumb_x = float(max(config.S(2), ts.width() - thumb_size - config.S(2))) if checked else float(config.S(2))
            ts.update()
    except Exception:
        pass


def _save_final_capture(
    app,
    root,
    out_path: Optional[str],
    *,
    element: Optional[str] = None,
    pad: int = 0,
    crop: Optional[Tuple[int, int, int, int]] = None,
    mode: str = "raw",
    radius: int = 10,
    shadow_pad: int = 24,
    inspect: bool = False,
) -> bool:
    from PySide6.QtCore import QRect

    _snap_toggle_switches(root)
    app.processEvents()
    if inspect:
        _inspect_widgets(root)
    if not out_path:
        return True

    pix = _grab_target_pixmap(app, root, element_name=element, pad=pad)
    if crop is not None:
        cx, cy, cw, ch = crop
        rect = QRect(cx, cy, cw, ch).intersected(QRect(0, 0, pix.width(), pix.height()))
        if not rect.isValid() or rect.width() <= 0 or rect.height() <= 0:
            raise ValueError(f"Crop {crop} is outside captured image bounds ({pix.width()}x{pix.height()}).")
        pix = pix.copy(rect)

    final_img = apply_output_mode(pix, mode=mode, radius=radius, shadow_pad=shadow_pad)
    parent_dir = os.path.dirname(os.path.abspath(out_path))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    return bool(final_img.save(out_path, "PNG"))


def _capture_view(
    app,
    engine,
    view: str,
    out_path: Optional[str],
    args,
    tmp_dir: str,
    bws_path: Optional[str],
    mockup_dir: str,
) -> bool:
    from gui.dialogs.export_dialog import ExportDialog
    from gui.dialogs.settings_dialog import SettingsDialog
    from gui.dialogs.telemetry_popup import TelemetryPopup
    from gui.dialogs.update_dialog import UpdateCheckThread, UpdateNotifyDialog

    crop = _parse_crop(getattr(args, "crop", None))
    win_w = int(args.width) if args.width is not None else DEFAULT_WIN_WIDTH
    win_h = int(args.height) if args.height is not None else DEFAULT_WIN_HEIGHT
    do_inspect = bool(getattr(args, "inspect", False))

    if view in ("welcome", "processing", "editor", "side_by_side"):
        win = _create_main_window(engine)
        try:
            win.showNormal()
            win.resize(win_w, win_h)
            win.show()
            app.processEvents()

            if view == "welcome":
                wp = getattr(win, "welcome_page", None)
                explicit_stage = getattr(args, "welcome_stage", None)
                if explicit_stage:
                    stage = explicit_stage.lower()
                elif (
                    getattr(args, "fast_silence", False)
                    or getattr(args, "more_accurate", False)
                    or getattr(args, "source_mode", None) is not None
                ):
                    stage = "config"
                else:
                    stage = "hub"

                mode = (getattr(args, "source_mode", None) or "file").lower()
                if wp is not None and hasattr(wp, "_apply_source_mode"):
                    wp._apply_source_mode(mode, animated=False)
                if getattr(args, "fast_silence", False) and wp is not None and hasattr(wp, "switch_workspace_instant"):
                    wp.switch_workspace_instant(1)
                if getattr(args, "more_accurate", False) and hasattr(win, "tgl_more_accurate"):
                    win.tgl_more_accurate.setChecked(True)
                    if hasattr(win, "script_container"):
                        win.script_container.setVisible(True)

                if stage == "hub" and wp is not None and hasattr(wp, "welcome_hub"):
                    demo_projects = []
                    if not getattr(args, "welcome_empty", False):
                        demo_projects = _build_demo_hub_projects()
                    win.project_library = _DemoProjectLibrary(demo_projects)
                    wp.show_hub(animated=False)
                elif wp is not None and hasattr(wp, "show_config"):
                    wp.show_config(
                        source_mode=mode,
                        workspace_idx=(1 if getattr(args, "fast_silence", False) else 0),
                        animated=False,
                    )
                win.go_to_page(0)
                if stage == "hub" and wp is not None and hasattr(wp, "show_hub"):
                    wp.show_hub(animated=False)
                app.processEvents()
            elif view == "processing":
                win.go_to_page(1)
                if hasattr(win, "bar_processing"):
                    pct = float(args.progress if args.progress is not None else 54)
                    win.bar_processing.set_value(pct)
                app.processEvents()
            elif view == "editor":
                _load_project_into_window(app, win, engine, bws_path=bws_path, tmp_dir=tmp_dir)
                _apply_editor_options(app, win, args, mockup_dir=mockup_dir)
            elif view == "side_by_side":
                _load_project_into_window(app, win, engine, bws_path=bws_path, tmp_dir=tmp_dir)
                _enter_side_by_side_sync(app, win, args, mockup_dir=mockup_dir)

            return _save_final_capture(
                app,
                win,
                out_path,
                element=getattr(args, "element", None),
                pad=int(getattr(args, "pad", 0) or 0),
                crop=crop,
                mode=args.mode,
                radius=int(args.radius),
                shadow_pad=int(args.shadow_pad),
                inspect=do_inspect,
            )
        finally:
            _cleanup_main_window(app, win)

    if view == "export_dialog":
        win = _create_main_window(engine)
        try:
            win.showNormal()
            win.resize(win_w, win_h)
            state, _ = _load_project_into_window(app, win, engine, bws_path=bws_path, tmp_dir=tmp_dir)
            words = state.get("words_data", []) or []
            clips_info = copy.deepcopy(getattr(engine, "current_clips_info", None) or [])
            if not clips_info and words and isinstance(words[0], dict):
                clips_info = copy.deepcopy(words[0].get("clips_info") or [])
            if not clips_info:
                clips_info = [{
                    "index": 0,
                    "path": "sample_audio.ogg",
                    "duration": float((words[0].get("meta_audio_duration") if words else 14.0) or 14.0),
                    "offset": 0.0,
                    "has_video": False,
                    "fps": 24.0,
                    "width": 1920,
                    "height": 1080,
                }]
            prefs = engine.load_preferences() or {}
            ops, _ = engine.calculate_timeline_structure_with_cuts(words, 24.0, prefs)
            dlg = ExportDialog(win, engine, clips_info, ops, words_data=words, parent=None)
            dlg.setAttribute(__import__("PySide6.QtCore").QtCore.Qt.WA_DeleteOnClose, False)
            try:
                if hasattr(dlg, "txt_dest_dir") and ".dev_workspace" in (dlg.txt_dest_dir.text() or ""):
                    dlg.txt_dest_dir.setText(os.path.join(os.path.expanduser("~"), "Videos", "BadWords_Exports"))
                if getattr(args, "_explicit_size", False) and args.width is not None and args.height is not None:
                    dlg.resize(int(args.width), int(args.height))
                dlg.show()
                app.processEvents()
                return _save_final_capture(
                    app,
                    dlg,
                    out_path,
                    element=getattr(args, "element", None),
                    pad=int(getattr(args, "pad", 0) or 0),
                    crop=crop,
                    mode=args.mode,
                    radius=int(args.radius),
                    shadow_pad=int(args.shadow_pad),
                    inspect=do_inspect,
                )
            finally:
                dlg.closeEvent = lambda e: e.accept()
                dlg.close()
                dlg.deleteLater()
                app.processEvents()
        finally:
            _cleanup_main_window(app, win)

    if view == "settings" or view.startswith("settings_"):
        UpdateCheckThread._checked = True
        UpdateCheckThread._cached_result = None
        if view == "settings":
            tab_arg = str(getattr(args, "settings_tab", None) or "general").strip().lower()
            if tab_arg.isdigit():
                tab_idx = max(0, min(8, int(tab_arg)))
            else:
                tab_idx = SETTINGS_TAB_MAP.get(tab_arg, 0)
        else:
            tab_key = view[len("settings_"):]
            tab_idx = SETTINGS_TAB_MAP.get(tab_key, 0)

        dlg = SettingsDialog(engine)
        try:
            if getattr(args, "advanced", False) and hasattr(dlg, "tgl_advanced_mode"):
                dlg.tgl_advanced_mode.setChecked(True)
            elif getattr(args, "basic", False) and hasattr(dlg, "tgl_advanced_mode"):
                dlg.tgl_advanced_mode.setChecked(False)
            if hasattr(dlg, "_ensure_page_built"):
                dlg._ensure_page_built(tab_idx)
            dlg.category_list.setCurrentRow(tab_idx)
            if getattr(args, "_explicit_size", False) and args.width is not None and args.height is not None:
                dlg.resize(int(args.width), int(args.height))
            else:
                import config
                dlg.resize(config.S(1020), config.S(700))
            dlg.show()
            app.processEvents()
            return _save_final_capture(
                app,
                dlg,
                out_path,
                element=getattr(args, "element", None),
                pad=int(getattr(args, "pad", 0) or 0),
                crop=crop,
                mode=args.mode,
                radius=int(args.radius),
                shadow_pad=int(args.shadow_pad),
                inspect=do_inspect,
            )
        finally:
            if hasattr(dlg, "_stop_background_tasks"):
                dlg._stop_background_tasks()
            dlg._mac_closed = True
            dlg.closeEvent = lambda e: e.accept()
            dlg.close()
            dlg.deleteLater()
            app.processEvents()

    if view == "update_dialog":
        import config

        is_multi = bool(getattr(args, "multi_version", False))
        cur_ver = "4.2.0" if is_multi else config.VERSION
        is_beta = bool(getattr(args, "beta", False))
        if is_beta:
            latest_ver = "4.3.0-beta.1"
        elif is_multi:
            latest_ver = "4.2.3"
        else:
            import re as _re
            _m = _re.match(r"^(\d+)\.(\d+)\.(\d+)", str(cur_ver or "").strip().lstrip("vV"))
            latest_ver = f"{_m.group(1)}.{_m.group(2)}.{int(_m.group(3)) + 1}" if _m else "4.2.6"
        md_notes = ""
        if getattr(args, "update_markdown", None) and os.path.isfile(args.update_markdown):
            md_notes = open(args.update_markdown, "r", encoding="utf-8").read()
        if not md_notes:
            md_notes = (
                "## Highlights\n"
                "- **Proxy auto-start:** Single-video local projects now start preview rendering automatically.\n"
                "- **Release notes formatting:** Cleaner Markdown headings, inline code pills, and `< vX.Y.Z >` history.\n"
                "> Tip: Open `Settings -> General` to review update preferences."
            )
        version_notes = None
        if getattr(args, "multi_version", False):
            version_notes = [
                {"version": "4.2.1", "url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.1", "notes": "- Improved Resolve 21.1.2 Bridge stability and custom drive discovery."},
                {"version": "4.2.2", "url": "https://github.com/veritus-git/BadWords/releases/tag/4.2.2", "notes": "- Fixed initial video preview black frame and added configurable `>1080p` proxy thresholds."},
                {"version": latest_ver, "url": f"https://github.com/veritus-git/BadWords/releases/tag/{latest_ver}", "notes": md_notes},
            ]
        dlg = UpdateNotifyDialog(
            parent=None,
            lang=args.lang,
            current_ver=cur_ver,
            latest_ver=latest_ver,
            gh_url=f"https://github.com/veritus-git/BadWords/releases/tag/{latest_ver}",
            gl_url="https://gitlab.com/badwords/BadWords",
            is_win=False,
            is_mac=False,
            install_dir=tmp_dir,
            release_notes=md_notes,
            is_prerelease=is_beta,
            version_notes=version_notes,
        )
        dlg.setAttribute(__import__("PySide6.QtCore").QtCore.Qt.WA_DeleteOnClose, False)
        try:
            if getattr(args, "update_staged", False):
                from gui.utils import _txt, fit_dialog_to_screen
                import config as _cfg
                dlg._lbl_status.setText(
                    _txt(
                        args.lang,
                        "update_notify_staged_ready",
                        default="Update downloaded and ready! It will finish installing automatically when you restart BadWords.",
                    )
                )
                dlg._lbl_status.setStyleSheet(
                    f"color: #39ff7a; font-size: {_cfg.FS_PX(10)}px; font-style: normal;"
                )
                dlg._lbl_status.show()
                dlg._btn_primary.hide()
                dlg._btn_cancel.hide()
                dlg._btn_restart.show()
                dlg._btn_dismiss.setText(_txt(args.lang, "btn_close"))
                dlg._btn_dismiss.setEnabled(True)
                fit_dialog_to_screen(dlg, _cfg.S(660), _cfg.S(500))
                app.processEvents()
            if getattr(args, "_explicit_size", False) and args.width is not None and args.height is not None:
                dlg.resize(int(args.width), int(args.height))
            dlg.show()
            app.processEvents()
            return _save_final_capture(
                app,
                dlg,
                out_path,
                element=getattr(args, "element", None),
                pad=int(getattr(args, "pad", 0) or 0),
                crop=crop,
                mode=args.mode,
                radius=int(args.radius),
                shadow_pad=int(args.shadow_pad),
                inspect=do_inspect,
            )
        finally:
            dlg.closeEvent = lambda e: e.accept()
            dlg.close()
            dlg.deleteLater()
            app.processEvents()

    if view == "v4_migration_dialog":
        from gui.dialogs.v4_migration_dialog import V4MigrationDialog

        dlg = V4MigrationDialog(lang=args.lang, parent=None)
        try:
            if getattr(args, "_explicit_size", False) and args.width is not None and args.height is not None:
                dlg.resize(int(args.width), int(args.height))
            dlg.show()
            app.processEvents()
            return _save_final_capture(
                app,
                dlg,
                out_path,
                element=getattr(args, "element", None),
                pad=int(getattr(args, "pad", 0) or 0),
                crop=crop,
                mode=args.mode,
                radius=int(args.radius),
                shadow_pad=int(args.shadow_pad),
                inspect=do_inspect,
            )
        finally:
            dlg.close()
            dlg.deleteLater()
            app.processEvents()

    if view == "telemetry":
        pop = TelemetryPopup(engine, parent=None)
        pop.setAttribute(__import__("PySide6.QtCore").QtCore.Qt.WA_DeleteOnClose, False)
        try:
            if getattr(args, "_explicit_size", False) and args.width is not None and args.height is not None:
                pop.resize(int(args.width), int(args.height))
            pop.show()
            app.processEvents()
            return _save_final_capture(
                app,
                pop,
                out_path,
                element=getattr(args, "element", None),
                pad=int(getattr(args, "pad", 0) or 0),
                crop=crop,
                mode=args.mode,
                radius=int(args.radius),
                shadow_pad=int(args.shadow_pad),
                inspect=do_inspect,
            )
        finally:
            pop.close()
            pop.deleteLater()
            app.processEvents()

    raise ValueError(f"Unsupported view: {view}")


def print_catalog():
    """Prints a concise, self-documenting catalog for AI agents."""
    frame_found = discover_video_frame_path()
    print("=== BadWords UI Mockup & Capture Generator ===")
    print(f"Default .bws : {DEFAULT_BWS_PATH} ({'FOUND' if os.path.isfile(DEFAULT_BWS_PATH) else 'missing -> --mock fallback'})")
    print(f"Video frame  : {frame_found if frame_found else 'none -> Video Preview hidden in auto mode'}")
    print("\nViews (--view <name> or --views <v1> <v2> ...):")
    for k, desc in AVAILABLE_VIEWS.items():
        print(f"  {k:24s} {desc}")
    print("\nElement Aliases (--element <alias | attr.path | objectName[#idx]>):")
    for k, desc in ELEMENT_ALIASES.items():
        print(f"  {k:24s} {desc}")
    print("  * Any Python attribute path (e.g. btn_assemble, audio_preview.slider_vol)")
    print("  * Any Qt objectName (e.g. ProxyStatusCard, DockPillGroup#1)")
    print("  * Run '--view <view> --inspect' to print EVERY visible widget, rect, attr, and objectName!")
    print("\nEditor & State Controls:")
    print("  --res PRESET             720p | 1600 | 1080p/fhd (raw default) | 1440p/qhd (2K public/reddit default) | 4k/2160p")
    print("  --width N --height N     Custom window size (overrides --res; dialogs use natural size unless set)")
    print("  --scale 75..200          UI scaling % (auto-matches 1080p proportions at 2K=133% / 4K=200% if omitted)")
    print("  --lang CODE              UI language across all 11 locales (default en)")
    print("  --bws PATH | --mock      Load custom .bws archive or force built-in mock data")
    print("  --video-frame PATH       Custom video frame image (PNG/JPG/WEBP)")
    print("  --video-state STATE      auto | frame | audio-only | loading | progress | cancelled | resolve-disabled | file-4k-hint | hidden")
    print("  --left-panel NAME        none | script_analysis | silence | fillers")
    print("  --right-panel NAME       none | main_panel | assembly | colors")
    print("  --marker COLOR           Active marker tool: red | blue | green | eraser")
    print("  --favorites IDS          Pin Assembly controls to Workspace (e.g. cut_violet,show_inaudible,mark_inaudible,show_typos)")
    print("  --playhead SEC           Timeline playhead position in seconds")
    print("  --zoom FLOAT             Timeline zoom factor (>= 1.0, e.g. 5.0)")
    print("  --view-start SEC         Optional timeline viewport start time in seconds")
    print("  --select-words SPEC      Simulate active text-selection drag across word IDs (e.g. 15-22)")
    print("  --box-select SPEC        Simulate active marquee box selection over word IDs (e.g. 15-22)")
    print("  --scroll-word ID         Scroll transcript so word ID is visible (--scroll-top keeps top aligned)")
    print("  --word-bounds/--no-word-bounds, --skip-cuts/--no-skip-cuts, --snap/--no-snap, --cut-silence/--no-cut-silence")
    print("  --search QUERY           Open transcript search overlay with query")
    print("  --source-mode MODE       Welcome screen mode: file | resolve (optional --resolve-connected, --more-accurate)")
    print("  --settings-tab NAME|IDX  Settings tab when --view settings")
    print("  --advanced / --basic     Settings mode toggle")
    print("  --beta / --multi-version UpdateNotifyDialog modes")
    print("\nOutput & Cropping Modes:")
    print("  --inspect                Print all visible widgets on the target view (no --out needed)")
    print("  --out PATH               Output directory OR exact .png file path (for single view)")
    print("  --pad PX                 Include surrounding window context margin around --element")
    print("  --crop X,Y,W,H           Exact pixel crop rectangle after grabbing view/element")
    print("  --mode raw | reddit      raw (default: exact sharp pixels) | reddit (transparent alpha + rounded corners + soft outer shadow)")
    print("  --radius PX              Corner radius in reddit mode (default 10; 0 for square)")
    print("  --shadow-pad PX          Outer transparent shadow padding in reddit mode (default 24)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Universal BadWords UI screenshot & mockup generator (real .bws, element crops, RAW & Reddit modes)."
    )
    parser.add_argument("--list", action="store_true", help="List all available views, elements, states, and exit.")
    parser.add_argument("--inspect", action="store_true", help="Print all visible widgets (class, rect, objectName, attr) on the selected view.")
    parser.add_argument("--out", help="Output directory OR exact .png file path (for single view).")
    parser.add_argument("--view", help="Single preset view to capture.")
    parser.add_argument(
        "--views",
        nargs="+",
        choices=list(AVAILABLE_VIEWS.keys()),
        help="One or more preset views to capture (legacy compatible).",
    )
    parser.add_argument("--res", choices=list(RESOLUTION_PRESETS.keys()), default=None, help="Resolution preset (default: 1080p = 1920x1080).")
    parser.add_argument("--width", type=int, default=None, help="Window width in px (default 1920 for main window).")
    parser.add_argument("--height", type=int, default=None, help="Window height in px (default 1080 for main window).")
    parser.add_argument("--scale", type=int, default=None, help="UI scale percentage 75..200 (auto 133%% at 2K / 200%% at 4K if omitted).")
    parser.add_argument("--lang", default="en", help="UI locale code (default en).")

    parser.add_argument("--bws", default=None, help="Path to .bws project (defaults to .dev_workspace/mockup_assets/demo.bws).")
    parser.add_argument("--mock", action="store_true", help="Force built-in mock data instead of loading .bws.")
    parser.add_argument("--video-frame", default=None, help="Custom image path for VideoPreviewWidget.")
    parser.add_argument(
        "--video-state",
        default="auto",
        choices=["auto", "frame", "audio-only", "loading", "progress", "cancelled", "resolve-disabled", "file-4k-hint", "hidden"],
        help="VideoPreviewWidget state.",
    )

    parser.add_argument("--source-mode", choices=["file", "resolve"], default=None, help="Welcome screen source mode.")
    parser.add_argument("--welcome-stage", choices=["hub", "config"], default=None, help="Welcome screen stage: hub (default) or config.")
    parser.add_argument("--welcome-empty", action="store_true", help="Force empty Recent Projects list in Welcome Hub.")
    parser.add_argument("--resolve-connected", action="store_true", help="Simulate connected DaVinci Resolve.")
    parser.add_argument("--fast-silence", action="store_true", help="Show Fast Silence tab on Welcome screen.")
    parser.add_argument("--more-accurate", action="store_true", help="Expand script box on welcome screen.")
    parser.add_argument("--progress", type=float, default=None, help="Progress value 0..100 for processing or proxy card.")

    parser.add_argument("--left-panel", default=None, help="Left panel: none | script_analysis | silence | fillers.")
    parser.add_argument("--right-panel", default=None, help="Right panel: none | main_panel | assembly | colors.")
    parser.add_argument("--marker", default=None, help="Active marker tool: red | blue | green | eraser.")
    parser.add_argument("--favorites", default=None, help="Comma-separated Assembly favorite IDs to pin (e.g. cut_violet,show_inaudible,show_typos).")
    parser.add_argument("--playhead", type=float, default=None, help="Playhead position in seconds.")
    parser.add_argument("--zoom", type=float, default=None, help="Timeline zoom factor (>= 1.0).")
    parser.add_argument("--view-start", type=float, default=None, help="Timeline viewport start time in seconds.")
    parser.add_argument("--select-words", default=None, help="Select word IDs in transcript (e.g. 15-22 or 4,5,6).")
    parser.add_argument("--box-select", default=None, help="Simulate active marquee selection box around word IDs (e.g. 15-22).")
    parser.add_argument("--scroll-word", type=int, default=None, help="Scroll transcript to word ID.")
    parser.add_argument("--scroll-top", action="store_true", help="Keep transcript scroll at top (row 0).")
    parser.add_argument("--dock-height", type=int, default=None, help="Override bottom dock media height in px.")
    parser.add_argument("--search", default=None, help="Open search overlay with query string.")

    parser.add_argument("--show-video", action="store_true", help="Force video monitor visible.")
    parser.add_argument("--hide-video", action="store_true", help="Hide video monitor.")
    parser.add_argument("--show-timeline", action="store_true", help="Force waveform timeline visible.")
    parser.add_argument("--hide-timeline", action="store_true", help="Hide waveform timeline.")
    parser.add_argument("--word-bounds", action="store_true", help="Enable word boundary overlay lines.")
    parser.add_argument("--no-word-bounds", action="store_true", help="Disable word boundary overlay lines.")
    parser.add_argument("--skip-cuts", action="store_true", help="Enable Skip Cuts toggle.")
    parser.add_argument("--no-skip-cuts", action="store_true", help="Disable Skip Cuts toggle.")
    parser.add_argument("--snap", action="store_true", help="Enable timeline magnetic snap.")
    parser.add_argument("--no-snap", action="store_true", help="Disable timeline magnetic snap.")
    parser.add_argument("--cut-silence", action="store_true", help="Enable silence cut toggle.")
    parser.add_argument("--no-cut-silence", action="store_true", help="Disable silence cut toggle.")

    parser.add_argument("--settings-tab", default=None, help="Settings tab name or index 0..8.")
    parser.add_argument("--advanced", action="store_true", help="Show Settings in Advanced mode.")
    parser.add_argument("--basic", action="store_true", help="Show Settings in Basic mode.")
    parser.add_argument("--beta", action="store_true", help="Show BETA badge in UpdateNotifyDialog.")
    parser.add_argument("--multi-version", action="store_true", help="Show < vX.Y.Z > version switcher in UpdateNotifyDialog.")
    parser.add_argument("--update-markdown", default=None, help="Markdown file for UpdateNotifyDialog body.")
    parser.add_argument("--update-staged", action="store_true", help="Show staged Restart & Install state in UpdateNotifyDialog.")

    parser.add_argument("--element", default=None, help="Capture isolated widget by alias, activity name, attr.path, or objectName[#idx].")
    parser.add_argument("--pad", type=int, default=0, help="Context padding in px around --element inside parent window.")
    parser.add_argument("--crop", default=None, help="Manual pixel crop rect: x,y,w,h.")
    parser.add_argument("--mode", choices=["raw", "reddit"], default="raw", help="Output mode: raw (default) or reddit (alpha + soft shadow).")
    parser.add_argument("--radius", type=int, default=10, help="Corner radius in px for reddit mode (default 10).")
    parser.add_argument("--shadow-pad", type=int, default=24, help="Outer transparent shadow padding in px for reddit mode (default 24).")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list:
        print_catalog()
        return 0

    if not args.out and not args.inspect:
        parser.error("--out is required unless --list or --inspect is used.")

    args._explicit_size = (args.width is not None and args.height is not None)

    eff_res = args.res
    if not eff_res and args.mode == "reddit" and args.width is None and args.height is None:
        eff_res = "1440p"
    if eff_res:
        pw, ph = RESOLUTION_PRESETS[eff_res]
        if args.width is None:
            args.width = pw
        if args.height is None:
            args.height = ph

    if args.view:
        if args.view not in AVAILABLE_VIEWS:
            parser.error(f"Unknown --view '{args.view}'. Use --list to see valid views.")
        views = [args.view]
    elif args.views:
        views = list(args.views)
    elif args.element:
        views = ["editor"]
    elif args.inspect:
        views = ["editor"]
    else:
        views = ["welcome"]

    if args.out and args.out.lower().endswith(".png") and len(views) > 1:
        parser.error("When --out is a .png file path, specify only one view.")

    from PySide6.QtWidgets import QApplication
    import config

    app = QApplication.instance() or QApplication([])
    target_w = args.width or DEFAULT_WIN_WIDTH
    target_h = args.height or DEFAULT_WIN_HEIGHT
    _patch_offscreen_screen(app, target_w, target_h)
    if args.scale is not None:
        scale_pct = max(75, min(200, int(args.scale)))
    elif target_w >= 2560:
        # Match 1920x1080 visual proportions at 2K (133%) / 4K (200%) for razor-sharp HiDPI captures
        scale_pct = max(100, min(200, int(round(100.0 * float(target_w) / 1920.0))))
    else:
        scale_pct = 100
    config.apply_ui_scaling(mode="manual", pct=scale_pct)
    if not app.property("_bw_dark_theme_applied"):
        config.apply_dark_app_theme(app)
        app.setProperty("_bw_dark_theme_applied", True)

    bws_path = _resolve_bws_source(args)
    mockup_dir = os.path.dirname(bws_path) if bws_path else DEFAULT_MOCKUP_DIR

    with tempfile.TemporaryDirectory() as tmp_dir:
        engine = _create_isolated_engine(
            tmp_dir,
            lang=args.lang,
            scale=scale_pct,
            resolve_connected=bool(args.resolve_connected),
            advanced_settings=bool(args.advanced),
        )
        for idx, view in enumerate(views, start=1):
            out_file: Optional[str] = None
            if args.out:
                if args.out.lower().endswith(".png"):
                    out_file = args.out
                else:
                    os.makedirs(args.out, exist_ok=True)
                    suffix = f"{view}_{args.element}" if args.element else view
                    out_file = os.path.join(args.out, f"screenshot_{idx}_{suffix}.png")

            ok = _capture_view(
                app,
                engine,
                view=view,
                out_path=out_file,
                args=args,
                tmp_dir=tmp_dir,
                bws_path=bws_path,
                mockup_dir=mockup_dir,
            )
            if not ok:
                raise RuntimeError(f"Failed to save capture for view={view} -> {out_file}")
            if out_file:
                print(f"Saved [{args.mode}]: {out_file}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
