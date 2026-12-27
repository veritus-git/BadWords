#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: file_drop_zone.py
ROLE: GUI Widget
DESCRIPTION:
Modern, responsive Drag & Drop and Multi-File Queue widget for standalone media import (video/audio).
Maintains strict fixed height (118px) to guarantee pixel-perfect stability of the welcome view layout.
Supports single-file and multi-file sequential queues, reordering, deletion, and fast duration probing.
"""

import os
import subprocess
from PySide6.QtCore import Qt, Signal, QSize, QPoint, QThread
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFileDialog, QSizePolicy, QScrollArea, QFrame
)
from PySide6.QtGui import QPainter, QPainterPath, QColor, QPen, QFont, QCursor

import config
from gui.utils import _txt, get_svg_icon, get_vector_icon


def _is_valid_qobj(obj) -> bool:
    """Return True if a PySide6/Qt wrapper still backs a live C++ QObject."""
    if obj is None:
        return False
    try:
        from shiboken6 import isValid
        return bool(isValid(obj))
    except Exception:
        return True


# Keep unparented running ffprobe QThreads alive until finished so slow probes never SIGABRT Qt on teardown.
_ACTIVE_PROBE_WORKERS: set = set()


def _probe_media_meta_pure(file_path: str, dur_cache=None, stream_cache=None) -> tuple[float, list | None]:
    """Thread-safe ffprobe / ffmpeg -i lookup that never mutates widget state."""
    if isinstance(dur_cache, dict) and isinstance(stream_cache, dict):
        if file_path in dur_cache and file_path in stream_cache:
            return dur_cache[file_path], stream_cache[file_path]
    dur = 0.0
    streams = None
    try:
        import json as _json
        from osdoc import get_subprocess_kwargs, get_ffprobe_cmd, get_ffmpeg_cmd
        sp_kwargs = get_subprocess_kwargs()
        ffprobe_bin = get_ffprobe_cmd()
        if ffprobe_bin:
            cmd = [
                ffprobe_bin, "-v", "error",
                "-show_entries", "format=duration:stream=index,codec_type,channels,channel_layout:stream_tags=title,language",
                "-of", "json", file_path
            ]
            res = subprocess.run(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", timeout=10, **sp_kwargs
            )
            if res.returncode == 0 and res.stdout.strip():
                pdata = _json.loads(res.stdout.strip())
                fmt = pdata.get("format") or {}
                if fmt.get("duration"):
                    try:
                        dur = max(0.0, float(fmt["duration"]))
                    except (TypeError, ValueError):
                        dur = 0.0
                a_streams = []
                for s in pdata.get("streams") or []:
                    if s.get("codec_type") == "audio":
                        tags = s.get("tags") or {}
                        a_streams.append({
                            "stream_index": len(a_streams),
                            "channels": max(1, int(s.get("channels", 2) or 2)),
                            "channel_layout": s.get("channel_layout") or "",
                            "title": str(tags.get("title") or "").strip(),
                            "language": str(tags.get("language") or "").strip(),
                        })
                streams = a_streams
                return dur, streams

        ffmpeg_bin = get_ffmpeg_cmd()
        if ffmpeg_bin:
            import assembler as _asm
            res_ff = subprocess.run(
                [ffmpeg_bin, "-nostdin", "-i", file_path],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", timeout=10, **sp_kwargs
            )
            parsed = _asm.parse_ffmpeg_probe_stderr(res_ff.stderr or "")
            dur = float(parsed.get("duration") or 0.0)
            streams = list(parsed.get("audio_streams") or [])
            return dur, streams
    except Exception:
        pass
    return dur, streams


class FileDropZone(QWidget):
    """
    Modern Drag & Drop + Browse box supporting single and multiple files.
    Always maintains a fixed height of config.S(118) to preserve Welcome Screen geometry.
    """
    file_selected = Signal(str)
    files_changed = Signal(list)
    audio_streams_changed = Signal(dict)

    SUPPORTED_AUDIO_EXTENSIONS = (
        ".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg", ".aiff", ".wma", ".opus"
    )
    SUPPORTED_VIDEO_EXTENSIONS = (
        ".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".mts", ".wmv", ".flv"
    )
    SUPPORTED_EXTENSIONS = SUPPORTED_AUDIO_EXTENSIONS + SUPPORTED_VIDEO_EXTENSIONS

    @classmethod
    def is_supported_file(cls, file_path: str) -> bool:
        if not file_path:
            return False
        ext = os.path.splitext(file_path)[1].lower()
        return ext in cls.SUPPORTED_EXTENSIONS

    def __init__(self, parent=None, lang: str = None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setObjectName("file_drop_zone")
        self.setFixedHeight(config.S(118))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        if lang:
            self._lang = lang
        elif parent and hasattr(parent, 'current_lang'):
            self._lang = parent.current_lang
        elif parent and hasattr(parent, '_lang'):
            self._lang = parent._lang
        else:
            try:
                import osdoc
                prefs = osdoc.load_preferences() or {}
                self._lang = prefs.get("gui_lang", "en")
            except Exception:
                self._lang = "en"

        self._files: list[str] = []
        self._current_file: str = ""
        self._is_drag_active: bool = False
        self._durations_cache: dict[str, str] = {}
        self._durations_sec_cache: dict[str, float] = {}
        self._audio_streams_cache: dict[str, list] = {}
        self._selected_audio_streams: dict[str, object] = {}  # abs_path -> int (0-based) or "all"
        self._peer_zone = None
        self._syncing_peer = False
        self.setCursor(Qt.ArrowCursor)

        self._build_ui()
        self._update_state()

    def _build_ui(self):
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(config.S(10), config.S(8), config.S(10), config.S(8))
        self.main_layout.setSpacing(0)
        self.main_layout.setAlignment(Qt.AlignCenter)

        # ── State 1: Empty Container (0 files) ───────────────────────────────
        self.empty_container = QWidget(self)
        self.empty_container.setStyleSheet("background: transparent;")
        empty_l = QVBoxLayout(self.empty_container)
        empty_l.setContentsMargins(0, 0, 0, 0)
        empty_l.setSpacing(config.S(4))
        empty_l.setAlignment(Qt.AlignCenter)

        self.lbl_icon = QLabel()
        self.lbl_icon.setAlignment(Qt.AlignCenter)
        self.lbl_icon.setStyleSheet("background: transparent; border: none;")
        self._update_empty_icon(is_hover=False)
        empty_l.addWidget(self.lbl_icon)

        self.lbl_prompt = QLabel()
        self.lbl_prompt.setAlignment(Qt.AlignCenter)
        self.lbl_prompt.setStyleSheet(
            f"color: #a0a0a0; font-family: '{config.UI_FONT_NAME}'; "
            f"font-size: {config.FS_PX(8.5)}px; font-weight: 500; background: transparent; border: none;"
        )
        empty_l.addWidget(self.lbl_prompt)

        self.lbl_subprompt = QLabel()
        self.lbl_subprompt.setAlignment(Qt.AlignCenter)
        self.lbl_subprompt.setCursor(Qt.PointingHandCursor)
        self.lbl_subprompt.setStyleSheet(
            f"color: #1a7a3e; font-family: '{config.UI_FONT_NAME}'; "
            f"font-size: {config.FS_PX(8.0)}px; font-weight: bold; background: transparent; border: none;"
        )
        empty_l.addWidget(self.lbl_subprompt)

        self.main_layout.addWidget(self.empty_container)

        # ── State 2: Single File Container (1 file) ───────────────────────────
        self.selected_container = QWidget(self)
        self.selected_container.setStyleSheet("background: transparent;")
        sel_l = QHBoxLayout(self.selected_container)
        sel_l.setContentsMargins(0, 0, 0, 0)
        sel_l.setSpacing(config.S(10))
        sel_l.setAlignment(Qt.AlignVCenter)

        self.lbl_file_icon = QLabel()
        self.lbl_file_icon.setFixedSize(config.S(32), config.S(32))
        self.lbl_file_icon.setAlignment(Qt.AlignCenter)
        self.lbl_file_icon.setStyleSheet("background: transparent; border: none;")
        sel_l.addWidget(self.lbl_file_icon)

        v_details = QVBoxLayout()
        v_details.setContentsMargins(0, 0, 0, 0)
        v_details.setSpacing(config.S(2))
        v_details.setAlignment(Qt.AlignVCenter)

        h_title_row = QHBoxLayout()
        h_title_row.setContentsMargins(0, 0, 0, 0)
        h_title_row.setSpacing(config.S(6))

        self.lbl_badge = QLabel()
        self.lbl_badge.setFixedHeight(config.S(16))
        self.lbl_badge.setStyleSheet(
            f"background-color: #1a3a24; color: #38c172; border: 1px solid #1a7a3e; "
            f"border-radius: {config.S(3)}px; padding: 0 {config.S(4)}px; "
            f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(7.5)}px; font-weight: bold;"
        )
        h_title_row.addWidget(self.lbl_badge)

        self.lbl_filename = QLabel()
        self.lbl_filename.setStyleSheet(
            f"color: #ffffff; font-family: '{config.UI_FONT_NAME}'; "
            f"font-size: {config.FS_PX(9.0)}px; font-weight: bold; background: transparent; border: none;"
        )
        h_title_row.addWidget(self.lbl_filename, 1)
        v_details.addLayout(h_title_row)

        self.lbl_file_info = QLabel()
        self.lbl_file_info.setStyleSheet(
            f"color: #888888; font-family: '{config.UI_FONT_NAME}'; "
            f"font-size: {config.FS_PX(8.0)}px; background: transparent; border: none;"
        )
        v_details.addWidget(self.lbl_file_info)

        # Compact audio stream selector (shown ONLY when single file has >=2 audio streams, Decision 3A)
        self.audio_track_row = QWidget(self.selected_container)
        self.audio_track_row.setStyleSheet("background: transparent; border: none;")
        h_track = QHBoxLayout(self.audio_track_row)
        h_track.setContentsMargins(0, config.S(3), 0, 0)
        h_track.setSpacing(config.S(6))

        self.lbl_audio_track = QLabel(_txt(self._lang, "lbl_audio_track_select", "Audio track:"))
        self.lbl_audio_track.setStyleSheet(
            f"color: #a0a0a0; font-family: '{config.UI_FONT_NAME}'; "
            f"font-size: {config.FS_PX(7.8)}px; font-weight: 500; background: transparent; border: none;"
        )
        h_track.addWidget(self.lbl_audio_track, 0)

        from gui.widgets.buttons import CustomDropdown
        self.combo_audio_track = CustomDropdown([], parent=self.audio_track_row)
        self.combo_audio_track.setFixedHeight(config.S(22))
        self.combo_audio_track.setMinimumWidth(config.S(120))
        self.combo_audio_track.valueChanged.connect(self._on_single_audio_track_changed)
        h_track.addWidget(self.combo_audio_track, 1)
        self.audio_track_row.hide()
        v_details.addWidget(self.audio_track_row)

        sel_l.addLayout(v_details, 1)

        # Actions in single-file mode (+ Add more and Clear)
        h_single_actions = QHBoxLayout()
        h_single_actions.setContentsMargins(0, 0, 0, 0)
        h_single_actions.setSpacing(config.S(6))

        self.btn_add_more_single = QPushButton()
        self.btn_add_more_single.setFixedSize(config.S(24), config.S(24))
        self.btn_add_more_single.setCursor(Qt.PointingHandCursor)
        self.btn_add_more_single.setToolTip(_txt(self._lang, "tt_add_more_files", "Add more files to sequence"))
        _plus_norm = get_vector_icon("plus", size=config.S(12), color="#38c172")
        _plus_hov = get_vector_icon("plus", size=config.S(12), color="#ffffff")
        self.btn_add_more_single.setIcon(_plus_norm)
        self.btn_add_more_single.setIconSize(QSize(config.S(12), config.S(12)))
        self.btn_add_more_single.enterEvent = lambda e, b=self.btn_add_more_single, ic=_plus_hov: (b.setIcon(ic), QPushButton.enterEvent(b, e))
        self.btn_add_more_single.leaveEvent = lambda e, b=self.btn_add_more_single, ic=_plus_norm: (b.setIcon(ic), QPushButton.leaveEvent(b, e))
        self.btn_add_more_single.setStyleSheet(f"""
            QPushButton {{
                background-color: #242424; color: #38c172;
                border: 1px solid #3a3a3a; border-radius: {config.S(12)}px;
                padding: 0;
            }}
            QPushButton:hover {{
                background-color: #1a3a24; border-color: #38c172; color: #ffffff;
            }}
        """)
        self.btn_add_more_single.clicked.connect(lambda: self.browse_files(append=True))
        h_single_actions.addWidget(self.btn_add_more_single)

        self.btn_clear = QPushButton()
        self.btn_clear.setFixedSize(config.S(24), config.S(24))
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.setToolTip(_txt(self._lang, "tt_clear_file", "Clear file / Choose another"))
        _x_norm = get_vector_icon("close", size=config.S(10), color="#888888")
        _x_hov = get_vector_icon("close", size=config.S(10), color="#ff5555")
        self.btn_clear.setIcon(_x_norm)
        self.btn_clear.setIconSize(QSize(config.S(10), config.S(10)))
        self.btn_clear.enterEvent = lambda e, b=self.btn_clear, ic=_x_hov: (b.setIcon(ic), QPushButton.enterEvent(b, e))
        self.btn_clear.leaveEvent = lambda e, b=self.btn_clear, ic=_x_norm: (b.setIcon(ic), QPushButton.leaveEvent(b, e))
        self.btn_clear.setStyleSheet(f"""
            QPushButton {{
                background-color: #242424; color: #888888;
                border: 1px solid #3a3a3a; border-radius: {config.S(12)}px;
                padding: 0;
            }}
            QPushButton:hover {{
                background-color: #381e1e; color: #ff5555; border-color: #ff5555;
            }}
        """)
        self.btn_clear.clicked.connect(self.clear_files)
        h_single_actions.addWidget(self.btn_clear)

        sel_l.addLayout(h_single_actions)
        self.main_layout.addWidget(self.selected_container)

        # ── State 3: Multi-File Queue Container (>1 files) ───────────────────
        self.multi_container = QWidget(self)
        self.multi_container.setStyleSheet("background: transparent;")
        multi_l = QVBoxLayout(self.multi_container)
        multi_l.setContentsMargins(0, 0, 0, 0)
        multi_l.setSpacing(config.S(4))

        # Top summary bar
        h_multi_top = QHBoxLayout()
        h_multi_top.setContentsMargins(0, 0, 0, 0)
        h_multi_top.setSpacing(config.S(6))

        self.lbl_multi_summary = QLabel()
        self.lbl_multi_summary.setStyleSheet(
            f"color: #a0a0a0; font-family: '{config.UI_FONT_NAME}'; "
            f"font-size: {config.FS_PX(8.0)}px; font-weight: bold; background: transparent;"
        )
        h_multi_top.addWidget(self.lbl_multi_summary, 1)

        self.btn_multi_add = QPushButton(f"+ {_txt(self._lang, 'btn_add', 'Add')}")
        self.btn_multi_add.setCursor(Qt.PointingHandCursor)
        self.btn_multi_add.setStyleSheet(f"""
            QPushButton {{
                background-color: #1a3a24; color: #38c172; border: 1px solid #1a7a3e;
                border-radius: {config.S(3)}px; padding: {config.S(2)}px {config.S(6)}px;
                font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(7.5)}px; font-weight: bold;
            }}
            QPushButton:hover {{ background-color: #214a2f; color: #ffffff; }}
        """)
        self.btn_multi_add.clicked.connect(lambda: self.browse_files(append=True))
        h_multi_top.addWidget(self.btn_multi_add)

        self.btn_multi_clear = QPushButton(_txt(self._lang, "btn_clear", "Clear"))
        self.btn_multi_clear.setCursor(Qt.PointingHandCursor)
        self.btn_multi_clear.setStyleSheet(f"""
            QPushButton {{
                background-color: #242424; color: #888888; border: 1px solid #3a3a3a;
                border-radius: {config.S(3)}px; padding: {config.S(2)}px {config.S(6)}px;
                font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(7.5)}px;
            }}
            QPushButton:hover {{ background-color: #381e1e; color: #ff5555; border-color: #ff5555; }}
        """)
        self.btn_multi_clear.clicked.connect(self.clear_files)
        h_multi_top.addWidget(self.btn_multi_clear)

        multi_l.addLayout(h_multi_top)

        # Scrollable items area
        self.scroll_area = QScrollArea(self.multi_container)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFixedHeight(config.S(74))
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll_area.setStyleSheet(f"""
            QScrollArea {{
                background: transparent; border: none;
            }}
            QScrollBar:vertical {{
                background: transparent; width: {config.S(5)}px; margin: 0;
            }}
            QScrollBar::handle:vertical {{
                background: #3a3a3a; border-radius: {config.S(2)}px; min-height: {config.S(16)}px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: #505050;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px; background: transparent;
            }}
        """)

        self.scroll_widget = QWidget()
        self.scroll_widget.setStyleSheet("background: transparent;")
        self.items_layout = QVBoxLayout(self.scroll_widget)
        self.items_layout.setContentsMargins(0, 0, config.S(2), 0)
        self.items_layout.setSpacing(config.S(3))
        self.scroll_area.setWidget(self.scroll_widget)

        multi_l.addWidget(self.scroll_area)
        self.main_layout.addWidget(self.multi_container)

    def set_texts(self, prompt: str = None, subprompt: str = None, add_txt: str = None, clear_txt: str = None, queue_txt: str = None, lang: str = None):
        """Sets localized prompt and control texts."""
        if lang:
            self._lang = lang
        if prompt: self.lbl_prompt.setText(prompt)
        if subprompt: self.lbl_subprompt.setText(subprompt)
        if add_txt and hasattr(self, 'btn_multi_add'):
            self.btn_multi_add.setText(f"+ {add_txt}" if not add_txt.startswith("+") else add_txt)
        if clear_txt and hasattr(self, 'btn_multi_clear'):
            self.btn_multi_clear.setText(clear_txt)
        if hasattr(self, 'btn_add_more_single') and hasattr(self, '_lang'):
            self.btn_add_more_single.setToolTip(_txt(self._lang, "tt_add_more_files", "Add more files to sequence"))
        if hasattr(self, 'btn_clear') and hasattr(self, '_lang'):
            self.btn_clear.setToolTip(_txt(self._lang, "tt_clear_file", "Clear file / Choose another"))
        if hasattr(self, 'lbl_audio_track') and hasattr(self, '_lang'):
            self.lbl_audio_track.setText(_txt(self._lang, "lbl_audio_track_select", "Audio track:"))
        if queue_txt:
            self._queue_prefix = queue_txt

    def _update_empty_icon(self, is_hover: bool = False):
        color = "#1a7a3e" if is_hover else "#707070"
        svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
          <path d="M12 15V3m0 0l-4 4m4-4l4 4" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M4 17v2a2 2 0 002 2h12a2 2 0 002-2v-2" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>'''
        icon = get_svg_icon(svg, config.S(20))
        self.lbl_icon.setPixmap(icon.pixmap(config.S(20), config.S(20)))

    def _update_file_icon(self, ext: str):
        ext_lower = ext.lower()
        is_audio = ext_lower in self.SUPPORTED_AUDIO_EXTENSIONS
        color = "#38c172" if not is_audio else "#4a9eff"
        if is_audio:
            svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
              <path d="M9 18V5l12-2v13" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
              <circle cx="6" cy="18" r="3" stroke="{color}" stroke-width="1.8"/>
              <circle cx="18" cy="16" r="3" stroke="{color}" stroke-width="1.8"/>
            </svg>'''
        else:
            svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
              <rect x="2" y="4" width="20" height="16" rx="2" stroke="{color}" stroke-width="1.8"/>
              <path d="M7 4v16M17 4v16M2 12h20M2 8h5M2 16h5M17 8h5M17 16h5" stroke="{color}" stroke-width="1.5"/>
            </svg>'''
        icon = get_svg_icon(svg, config.S(24))
        self.lbl_file_icon.setPixmap(icon.pixmap(config.S(24), config.S(24)))

    def _format_audio_stream_label(self, stream_idx: int, stream_info: dict) -> str:
        """Formats a concise human-readable audio track label (e.g. 'Track 2 (Mono - Mic)')."""
        ch = int(stream_info.get("channels", 2) or 2)
        ch_lbl = "Mono" if ch == 1 else ("Stereo" if ch == 2 else f"{ch}ch")
        title = str(stream_info.get("title") or "").strip()
        lang = str(stream_info.get("language") or "").strip()
        if title and title.lower() not in ("und", "unknown", "soundhandler"):
            info = f"{ch_lbl} - {title[:18]}"
        elif lang and lang.lower() not in ("und", "unknown"):
            info = f"{ch_lbl} - {lang.upper()}"
        else:
            info = ch_lbl
        tmpl = _txt(self._lang, "lbl_audio_track_item", "Track {idx} ({info})")
        try:
            return tmpl.format(idx=stream_idx + 1, info=info)
        except Exception:
            return f"Track {stream_idx + 1} ({info})"

    def link_peer(self, other_zone):
        """Link two FileDropZone instances so files, stream selections, and probe caches stay synced without duplicate ffprobe workers."""
        if other_zone is None or other_zone is self:
            return
        self._peer_zone = other_zone
        other_zone._peer_zone = self
        # Share cache dictionaries directly so probe metadata is computed at most once.
        other_zone._durations_cache = self._durations_cache
        other_zone._durations_sec_cache = self._durations_sec_cache
        other_zone._audio_streams_cache = self._audio_streams_cache

    def _prune_audio_stream_selections(self):
        """Remove stream selections for files no longer in the queue."""
        valid_set = set(self._files)
        stale = [k for k in self._selected_audio_streams.keys() if k not in valid_set]
        for k in stale:
            self._selected_audio_streams.pop(k, None)

    def _sync_peer_files(self):
        peer = getattr(self, "_peer_zone", None)
        if peer is None or getattr(self, "_syncing_peer", False) or not _is_valid_qobj(peer):
            return
        if peer._files == self._files:
            return
        peer._syncing_peer = True
        try:
            # Share any newly written entries if caches were replaced.
            if peer._durations_cache is not self._durations_cache:
                peer._durations_cache.update(self._durations_cache)
            if peer._durations_sec_cache is not self._durations_sec_cache:
                peer._durations_sec_cache.update(self._durations_sec_cache)
            if peer._audio_streams_cache is not self._audio_streams_cache:
                peer._audio_streams_cache.update(self._audio_streams_cache)
            peer.set_files(list(self._files), emit=False, probe=False)
            peer.set_audio_stream_selection(self.get_audio_stream_selection(), emit=False)
        finally:
            peer._syncing_peer = False

    def _sync_peer_streams(self):
        peer = getattr(self, "_peer_zone", None)
        if peer is None or getattr(self, "_syncing_peer", False) or not _is_valid_qobj(peer):
            return
        peer._syncing_peer = True
        try:
            peer.set_audio_stream_selection(self.get_audio_stream_selection(), emit=False)
        finally:
            peer._syncing_peer = False

    def stop_probe_worker(self, wait_ms: int = 500):
        """Cleanly cancel and detach any active background ffprobe worker without Qt parent teardown SIGABRT."""
        self._probe_gen = int(getattr(self, "_probe_gen", 0)) + 1
        worker = getattr(self, "_dur_probe_worker", None)
        self._dur_probe_worker = None
        if worker is not None and _is_valid_qobj(worker):
            try:
                if worker.isRunning():
                    worker.requestInterruption()
                    if wait_ms > 0:
                        worker.wait(int(wait_ms))
            except RuntimeError:
                pass

    def _on_single_audio_track_changed(self, text: str):
        if not self._current_file:
            return
        mapping = getattr(self, "_single_track_label_to_spec", {})
        if text in mapping:
            self._selected_audio_streams[self._current_file] = mapping[text]
            self._sync_peer_streams()
            self.audio_streams_changed.emit(self.get_audio_stream_selection())

    def _refresh_single_audio_track_ui(self, file_path: str, sz_str: str = ""):
        """Updates the single-file info label (including 'No audio' badge) and multi-stream dropdown."""
        if not file_path or len(self._files) != 1 or self._files[0] != file_path:
            self.audio_track_row.hide()
            return
        streams = self._audio_streams_cache.get(file_path)
        dur_str = self._durations_cache.get(file_path, "")
        parts = [p for p in (dur_str, sz_str) if p]
        if streams is not None and len(streams) == 0:
            no_aud = _txt(self._lang, "lbl_no_audio_track_badge", "No audio")
            parts.append(no_aud)
            self.lbl_file_info.setStyleSheet(
                f"color: #d49b38; font-family: '{config.UI_FONT_NAME}'; "
                f"font-size: {config.FS_PX(8.0)}px; font-weight: 500; background: transparent; border: none;"
            )
            self.lbl_file_info.setToolTip(_txt(self._lang, "err_no_audio_track", "The selected file does not contain an audio track."))
        else:
            self.lbl_file_info.setStyleSheet(
                f"color: #888888; font-family: '{config.UI_FONT_NAME}'; "
                f"font-size: {config.FS_PX(8.0)}px; background: transparent; border: none;"
            )
            self.lbl_file_info.setToolTip("")
        if parts:
            self.lbl_file_info.setText(" • ".join(parts))

        if streams is not None and len(streams) >= 2:
            labels = []
            lbl_to_spec = {}
            spec_to_lbl = {}
            for i, st in enumerate(streams):
                lbl = self._format_audio_stream_label(i, st)
                labels.append(lbl)
                lbl_to_spec[lbl] = i
                spec_to_lbl[i] = lbl
            mix_lbl = _txt(self._lang, "lbl_audio_track_all_mixed", "All tracks (mixed)")
            labels.append(mix_lbl)
            lbl_to_spec[mix_lbl] = "all"
            spec_to_lbl["all"] = mix_lbl
            self._single_track_label_to_spec = lbl_to_spec

            cur_spec = self._selected_audio_streams.get(file_path, 0)
            if cur_spec not in spec_to_lbl:
                cur_spec = 0
                self._selected_audio_streams[file_path] = 0

            self.combo_audio_track.blockSignals(True)
            self.combo_audio_track.options_list = list(labels)
            self.combo_audio_track.setText(spec_to_lbl[cur_spec])
            self.combo_audio_track.blockSignals(False)
            self.audio_track_row.show()
        else:
            self.audio_track_row.hide()

    def _probe_media_meta(self, file_path: str) -> tuple[float, list | None]:
        """Fast off-thread probe returning (duration_sec, audio_streams_list_or_None)."""
        dur_cache = getattr(self, "_durations_sec_cache", None)
        if not isinstance(dur_cache, dict):
            dur_cache = {}
            self._durations_sec_cache = dur_cache
        stream_cache = getattr(self, "_audio_streams_cache", None)
        if not isinstance(stream_cache, dict):
            stream_cache = {}
            self._audio_streams_cache = stream_cache
        dur, streams = _probe_media_meta_pure(file_path, dur_cache, stream_cache)
        dur_cache[file_path] = dur
        if streams is not None:
            stream_cache[file_path] = streams
        return dur, streams

    def _probe_duration_sec(self, file_path: str) -> float:
        """Fast cached ffprobe / ffmpeg -i duration lookup in seconds."""
        dur, _ = FileDropZone._probe_media_meta(self, file_path)
        return dur

    def _probe_duration_str(self, file_path: str) -> str:
        """Quick ffprobe duration string lookup (e.g. 04:12)."""
        if file_path in self._durations_cache:
            return self._durations_cache[file_path]
        dur_s = self._probe_duration_sec(file_path)
        if dur_s > 0:
            m = int(dur_s // 60)
            s = int(dur_s % 60)
            h = int(m // 60)
            m = m % 60
            formatted = f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
            self._durations_cache[file_path] = formatted
            return formatted
        self._durations_cache[file_path] = ""
        return ""

    def _update_state(self, allow_probe: bool = True):
        """Switches between Empty (0), Single File (1), and Multi Queue (2+) containers."""
        # Sanitize files: retain only existing files
        valid_files = [f for f in self._files if os.path.isfile(f)]
        if len(valid_files) != len(self._files):
            self._files = valid_files
        self._prune_audio_stream_selections()

        count = len(self._files)
        self._current_file = self._files[0] if count > 0 else ""

        if count == 0:
            self.selected_container.hide()
            self.multi_container.hide()
            self.empty_container.show()
            self.setCursor(Qt.ArrowCursor)

        elif count == 1:
            self.empty_container.hide()
            self.multi_container.hide()
            self.selected_container.show()
            self.setCursor(Qt.ArrowCursor)

            filename = os.path.basename(self._current_file)
            ext = os.path.splitext(filename)[1].lstrip('.').upper() or "FILE"

            is_audio = ("." + ext.lower()) in self.SUPPORTED_AUDIO_EXTENSIONS
            badge_color = "#4a9eff" if is_audio else "#38c172"
            badge_bg = "#14253a" if is_audio else "#1a3a24"
            badge_border = "#1a4a7e" if is_audio else "#1a7a3e"

            self.lbl_badge.setText(ext)
            self.lbl_badge.setStyleSheet(
                f"background-color: {badge_bg}; color: {badge_color}; border: 1px solid {badge_border}; "
                f"border-radius: {config.S(3)}px; padding: 0 {config.S(4)}px; "
                f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(7.5)}px; font-weight: bold;"
            )

            display_name = filename if len(filename) <= 32 else filename[:16] + "..." + filename[-12:]
            self.lbl_filename.setText(display_name)
            self.lbl_filename.setToolTip(self._current_file)

            self._update_file_icon("." + ext)

            try:
                sz_bytes = os.path.getsize(self._current_file)
                if sz_bytes >= 1024 * 1024 * 1024:
                    sz_str = f"{sz_bytes / (1024**3):.2f} GB"
                elif sz_bytes >= 1024 * 1024:
                    sz_str = f"{sz_bytes / (1024**2):.1f} MB"
                else:
                    sz_str = f"{sz_bytes / 1024:.0f} KB"
            except Exception:
                sz_str = _txt(self._lang, "lbl_unknown_size", "Unknown size")

            if self._current_file in self._durations_cache and self._current_file in self._audio_streams_cache:
                self._refresh_single_audio_track_ui(self._current_file, sz_str=sz_str)
            else:
                self.audio_track_row.hide()
                self.lbl_file_info.setStyleSheet(
                    f"color: #888888; font-family: '{config.UI_FONT_NAME}'; "
                    f"font-size: {config.FS_PX(8.0)}px; background: transparent; border: none;"
                )
                self.lbl_file_info.setText(sz_str)
                if allow_probe:
                    self._start_async_duration_probe([self._current_file], single_sz_str=sz_str)

        else:
            # Multi-file queue mode
            self.empty_container.hide()
            self.selected_container.hide()
            self.multi_container.show()
            self.setCursor(Qt.ArrowCursor)

            # Rebuild queue list
            while self.items_layout.count():
                it = self.items_layout.takeAt(0)
                w = it.widget()
                if w:
                    w.deleteLater()

            q_lbl = getattr(self, '_queue_prefix', None) or _txt(self._lang, "lbl_queue", "Queue")
            missing_probe = [
                fp for fp in self._files
                if fp not in self._durations_sec_cache or fp not in self._audio_streams_cache
            ]
            if not missing_probe:
                total_sec = sum(self._durations_sec_cache.get(fp, 0.0) for fp in self._files)
                tm = int(total_sec // 60)
                ts = int(total_sec % 60)
                th = int(tm // 60)
                tm = tm % 60
                tot_str = f"{th:02d}:{tm:02d}:{ts:02d}" if th > 0 else f"{tm:02d}:{ts:02d}"
                self.lbl_multi_summary.setText(f"{q_lbl}: {count} • {tot_str}")
            else:
                self.lbl_multi_summary.setText(f"{q_lbl}: {count}")
                if allow_probe:
                    self._start_async_duration_probe(list(self._files))

            for idx, fp in enumerate(self._files):
                row = self._create_queue_row(idx, fp, count)
                self.items_layout.addWidget(row)

            self.items_layout.addStretch(1)

        self.update()

    def _start_async_duration_probe(self, files_to_probe: list, single_sz_str: str = "") -> None:
        """Probes media durations and audio streams off the GUI thread so dropping files never freezes UI."""
        # INVARIANT: Never call blocking ffprobe (_probe_media_meta) synchronously on the GUI thread when files are dropped.
        if not files_to_probe:
            return
        self._probe_gen = int(getattr(self, "_probe_gen", 0)) + 1
        cur_gen = self._probe_gen

        dur_snap = dict(self._durations_sec_cache)
        stream_snap = dict(self._audio_streams_cache)
        inst_dict = getattr(self, "__dict__", {})
        custom_dur_fn = (
            self._probe_duration_sec
            if ("_probe_duration_sec" in inst_dict or FileDropZone._probe_duration_sec is not _ORIG_PROBE_DURATION_SEC)
            else None
        )
        custom_meta_fn = (
            self._probe_media_meta
            if ("_probe_media_meta" in inst_dict or FileDropZone._probe_media_meta is not _ORIG_PROBE_MEDIA_META)
            else None
        )
        files_copy = list(files_to_probe)

        class _DurationProbeWorker(QThread):
            done = Signal(int, dict, dict)

            def run(self):
                dur_map = {}
                stream_map = {}
                for fp in files_copy:
                    if self.isInterruptionRequested():
                        return
                    try:
                        if custom_meta_fn is not None:
                            d_s, a_streams = custom_meta_fn(fp)
                            dur_map[fp] = float(d_s or 0.0)
                            if a_streams is not None:
                                stream_map[fp] = a_streams
                        elif custom_dur_fn is not None:
                            dur_map[fp] = float(custom_dur_fn(fp) or 0.0)
                        else:
                            d_s, a_streams = _probe_media_meta_pure(fp, dur_snap, stream_snap)
                            dur_map[fp] = float(d_s or 0.0)
                            if a_streams is not None:
                                stream_map[fp] = a_streams
                    except RuntimeError:
                        return
                    except Exception:
                        dur_map[fp] = 0.0
                if not self.isInterruptionRequested():
                    self.done.emit(cur_gen, dur_map, stream_map)

        old_w = getattr(self, "_dur_probe_worker", None)
        if old_w is not None and _is_valid_qobj(old_w):
            try:
                if old_w.isRunning():
                    old_w.requestInterruption()
            except RuntimeError:
                pass
        # INVARIANT (Point 11): Keep probe worker unparented (parent=None) in _ACTIVE_PROBE_WORKERS
        # so Qt parent destruction cannot SIGABRT while a slow ffprobe is still running.
        worker = _DurationProbeWorker(None)
        _ACTIVE_PROBE_WORKERS.add(worker)
        self._dur_probe_worker = worker

        def _on_done(gen: int, res_map: dict, stream_map: dict):
            if not _is_valid_qobj(self):
                return
            if gen != getattr(self, "_probe_gen", 0):
                return
            for fp, dur_s in (res_map or {}).items():
                self._durations_sec_cache[fp] = dur_s
                if dur_s > 0:
                    m = int(dur_s // 60)
                    s = int(dur_s % 60)
                    h = int(m // 60)
                    m = m % 60
                    self._durations_cache[fp] = f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
                else:
                    self._durations_cache[fp] = ""
            for fp, st_list in (stream_map or {}).items():
                self._audio_streams_cache[fp] = st_list
            if len(self._files) == 1 and self._files[0] == self._current_file:
                self._refresh_single_audio_track_ui(self._current_file, sz_str=single_sz_str)
            elif len(self._files) > 1:
                self._update_state(allow_probe=False)
            # Propagate probe results to linked peer without spawning a duplicate ffprobe thread.
            peer = getattr(self, "_peer_zone", None)
            if peer is not None and _is_valid_qobj(peer) and peer._files:
                if peer._durations_cache is not self._durations_cache:
                    peer._durations_cache.update(self._durations_cache)
                if peer._durations_sec_cache is not self._durations_sec_cache:
                    peer._durations_sec_cache.update(self._durations_sec_cache)
                if peer._audio_streams_cache is not self._audio_streams_cache:
                    peer._audio_streams_cache.update(self._audio_streams_cache)
                if len(peer._files) == 1 and peer._files[0] in (res_map or {}):
                    peer._refresh_single_audio_track_ui(peer._files[0], sz_str=single_sz_str)
                elif len(peer._files) > 1 and any(fp in (res_map or {}) for fp in peer._files):
                    peer._update_state(allow_probe=False)

        def _clear_worker_ref(w=worker):
            _ACTIVE_PROBE_WORKERS.discard(w)
            try:
                if _is_valid_qobj(self) and getattr(self, "_dur_probe_worker", None) is w:
                    self._dur_probe_worker = None
            except RuntimeError:
                pass

        worker.done.connect(_on_done)
        worker.finished.connect(_clear_worker_ref)
        worker.finished.connect(worker.deleteLater)
        worker.start(QThread.Priority.LowPriority)

    def _create_queue_row(self, idx: int, file_path: str, total_count: int) -> QWidget:
        """Builds a single compact row inside the multi-file scroll queue."""
        row_widget = QFrame()
        row_widget.setFixedHeight(config.S(22))
        row_widget.setStyleSheet(f"""
            QFrame {{
                background-color: #212121;
                border: 1px solid #2e2e2e;
                border-radius: {config.S(3)}px;
            }}
            QFrame:hover {{
                border-color: #3e3e3e;
                background-color: #262626;
            }}
        """)

        r_lay = QHBoxLayout(row_widget)
        r_lay.setContentsMargins(config.S(4), 0, config.S(4), 0)
        r_lay.setSpacing(config.S(4))

        # Reorder buttons: Up and Down
        btn_up = QPushButton()
        btn_up.setFixedSize(config.S(14), config.S(14))
        btn_up.setCursor(Qt.PointingHandCursor if idx > 0 else Qt.ArrowCursor)
        btn_up.setEnabled(idx > 0)
        _up_norm = get_vector_icon("chevron_up", size=config.S(9), color="#888888" if idx > 0 else "#3a3a3a")
        _up_hov = get_vector_icon("chevron_up", size=config.S(9), color="#38c172")
        btn_up.setIcon(_up_norm)
        btn_up.setIconSize(QSize(config.S(9), config.S(9)))
        if idx > 0:
            btn_up.enterEvent = lambda e, b=btn_up, ic=_up_hov: (b.setIcon(ic), QPushButton.enterEvent(b, e))
            btn_up.leaveEvent = lambda e, b=btn_up, ic=_up_norm: (b.setIcon(ic), QPushButton.leaveEvent(b, e))
        btn_up.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0; }")
        btn_up.clicked.connect(lambda _, i=idx: self.move_file(i, i - 1))
        r_lay.addWidget(btn_up)

        btn_down = QPushButton()
        btn_down.setFixedSize(config.S(14), config.S(14))
        btn_down.setCursor(Qt.PointingHandCursor if idx < total_count - 1 else Qt.ArrowCursor)
        btn_down.setEnabled(idx < total_count - 1)
        _dn_norm = get_vector_icon("chevron_down", size=config.S(9), color="#888888" if idx < total_count - 1 else "#3a3a3a")
        _dn_hov = get_vector_icon("chevron_down", size=config.S(9), color="#38c172")
        btn_down.setIcon(_dn_norm)
        btn_down.setIconSize(QSize(config.S(9), config.S(9)))
        if idx < total_count - 1:
            btn_down.enterEvent = lambda e, b=btn_down, ic=_dn_hov: (b.setIcon(ic), QPushButton.enterEvent(b, e))
            btn_down.leaveEvent = lambda e, b=btn_down, ic=_dn_norm: (b.setIcon(ic), QPushButton.leaveEvent(b, e))
        btn_down.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0; }")
        btn_down.clicked.connect(lambda _, i=idx: self.move_file(i, i + 1))
        r_lay.addWidget(btn_down)

        # Extension badge
        ext = os.path.splitext(file_path)[1].lstrip('.').upper() or "FILE"
        is_audio = ("." + ext.lower()) in self.SUPPORTED_AUDIO_EXTENSIONS
        b_col = "#4a9eff" if is_audio else "#38c172"
        b_bg = "#14253a" if is_audio else "#1a3a24"

        badge = QLabel(ext)
        badge.setFixedHeight(config.S(14))
        badge.setStyleSheet(f"""
            background-color: {b_bg}; color: {b_col};
            border-radius: {config.S(2)}px; padding: 0 {config.S(3)}px;
            font-size: {config.FS_PX(6.5)}px; font-weight: bold; font-family: '{config.UI_FONT_NAME}';
            border: none;
        """)
        r_lay.addWidget(badge)

        # Filename
        fname = os.path.basename(file_path)
        lbl_name = QLabel(fname)
        lbl_name.setToolTip(file_path)
        lbl_name.setStyleSheet(f"""
            color: #d4d4d4; font-size: {config.FS_PX(7.5)}px;
            font-family: '{config.UI_FONT_NAME}'; background: transparent; border: none;
        """)
        r_lay.addWidget(lbl_name, 1)

        # Multi-stream track cycle pill or No-audio badge (Decisions 3A & 4A)
        cached_streams = self._audio_streams_cache.get(file_path)
        if cached_streams is not None and len(cached_streams) == 0:
            lbl_no_aud = QLabel(_txt(self._lang, "lbl_no_audio_track_badge", "No audio"))
            lbl_no_aud.setFixedHeight(config.S(14))
            lbl_no_aud.setToolTip(_txt(self._lang, "tt_no_audio_track_queue", "This file has no audio track. In a multi-file queue it will be padded with matching silence."))
            lbl_no_aud.setStyleSheet(f"""
                background-color: #362814; color: #d49b38;
                border-radius: {config.S(2)}px; padding: 0 {config.S(4)}px;
                font-size: {config.FS_PX(6.5)}px; font-weight: bold; font-family: '{config.UI_FONT_NAME}';
                border: 1px solid #59411b;
            """)
            r_lay.addWidget(lbl_no_aud)
        elif cached_streams is not None and len(cached_streams) >= 2:
            cur_spec = self._selected_audio_streams.get(file_path, 0)
            if cur_spec == "all":
                pill_txt = "Mix"
                pill_tip = _txt(self._lang, "lbl_audio_track_all_mixed", "All tracks (mixed)")
            else:
                try:
                    s_i = max(0, min(int(cur_spec), len(cached_streams) - 1))
                except (TypeError, ValueError):
                    s_i = 0
                pill_txt = f"A{s_i + 1}"
                pill_tip = self._format_audio_stream_label(s_i, cached_streams[s_i])

            btn_tr = QPushButton(pill_txt)
            btn_tr.setFixedHeight(config.S(15))
            btn_tr.setCursor(Qt.PointingHandCursor)
            btn_tr.setToolTip(f"{_txt(self._lang, 'lbl_audio_track_select', 'Audio track:')} {pill_tip}")
            btn_tr.setStyleSheet(f"""
                QPushButton {{
                    background-color: #193022; color: #38c172; border: 1px solid #1a7a3e;
                    border-radius: {config.S(2)}px; padding: 0 {config.S(4)}px;
                    font-size: {config.FS_PX(6.5)}px; font-weight: bold; font-family: '{config.UI_FONT_NAME}';
                }}
                QPushButton:hover {{ background-color: #214a2f; color: #ffffff; }}
            """)

            def _cycle_stream(_checked=False, fp=file_path, n_st=len(cached_streams)):
                cur = self._selected_audio_streams.get(fp, 0)
                if cur == "all":
                    nxt = 0
                elif isinstance(cur, int) and cur + 1 < n_st:
                    nxt = cur + 1
                else:
                    nxt = "all"
                self._selected_audio_streams[fp] = nxt
                self._update_state(allow_probe=False)
                self._sync_peer_streams()
                self.audio_streams_changed.emit(self.get_audio_stream_selection())

            btn_tr.clicked.connect(_cycle_stream)
            r_lay.addWidget(btn_tr)

        # Duration (use cached string only - NEVER synchronously block GUI thread!)
        dur_str = self._durations_cache.get(file_path, "")
        if dur_str:
            lbl_dur = QLabel(dur_str)
            lbl_dur.setStyleSheet(f"""
                color: #888888; font-size: {config.FS_PX(7.0)}px;
                font-family: '{config.UI_FONT_NAME}'; background: transparent; border: none;
            """)
            r_lay.addWidget(lbl_dur)

        # Remove single clip button
        btn_del = QPushButton()
        btn_del.setFixedSize(config.S(14), config.S(14))
        btn_del.setCursor(Qt.PointingHandCursor)
        btn_del.setToolTip(_txt(self._lang, "tt_remove_clip_from_queue", "Remove this clip from queue"))
        _del_norm = get_vector_icon("close", size=config.S(8), color="#707070")
        _del_hov = get_vector_icon("close", size=config.S(8), color="#ff5555")
        btn_del.setIcon(_del_norm)
        btn_del.setIconSize(QSize(config.S(8), config.S(8)))
        btn_del.enterEvent = lambda e, b=btn_del, ic=_del_hov: (b.setIcon(ic), QPushButton.enterEvent(b, e))
        btn_del.leaveEvent = lambda e, b=btn_del, ic=_del_norm: (b.setIcon(ic), QPushButton.leaveEvent(b, e))
        btn_del.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0; }")
        btn_del.clicked.connect(lambda _, i=idx: self.remove_file(i))
        r_lay.addWidget(btn_del)

        return row_widget

    # ── Queue Modification APIs ───────────────────────────────────────────────
    def get_file(self) -> str:
        """Returns the first file path (for backward compatibility)."""
        return self._files[0] if self._files else ""

    def get_files(self) -> list[str]:
        """Returns the complete ordered list of media files in the queue."""
        return list(self._files)

    def get_audio_stream_selection(self) -> dict:
        """Returns a copy of {abs_file_path: stream_idx_or_'all'} for current queue files."""
        return {
            fp: self._selected_audio_streams.get(fp, 0)
            for fp in self._files
            if fp in self._selected_audio_streams
        }

    def set_audio_stream_selection(self, selection: dict, emit: bool = False):
        """Applies external stream selection map (used to sync drop_zone_0 <-> drop_zone_1)."""
        if not isinstance(selection, dict):
            return
        changed = False
        valid_set = set(self._files)
        for fp, spec in selection.items():
            if fp in valid_set and self._selected_audio_streams.get(fp) != spec:
                self._selected_audio_streams[fp] = spec
                changed = True
        if changed:
            self._update_state(allow_probe=False)
            if emit:
                self.audio_streams_changed.emit(self.get_audio_stream_selection())

    def set_file(self, file_path: str):
        """Sets a single file, replacing the existing queue."""
        if file_path:
            self.set_files([file_path])
        else:
            self.clear_files()

    def set_files(self, file_paths: list[str], emit: bool = True, probe: bool = True):
        """Replaces the queue with the provided list of files."""
        valid = []
        for fp in file_paths:
            if fp and os.path.isfile(fp) and self.is_supported_file(fp):
                abs_p = os.path.abspath(fp)
                if abs_p not in valid:
                    valid.append(abs_p)

        if not valid and file_paths:
            self.shake()
            return

        self._files = valid
        self._prune_audio_stream_selections()
        self._update_state(allow_probe=probe)
        if emit:
            self._sync_peer_files()
            self.file_selected.emit(self.get_file())
            self.files_changed.emit(self.get_files())

    def add_files(self, file_paths: list[str]):
        """Appends new files to the existing queue."""
        added = False
        has_invalid = False
        for fp in file_paths:
            if fp and os.path.isfile(fp) and self.is_supported_file(fp):
                abs_p = os.path.abspath(fp)
                if abs_p not in self._files:
                    self._files.append(abs_p)
                    added = True
            else:
                has_invalid = True

        if added:
            self._update_state(allow_probe=True)
            self._sync_peer_files()
            self.file_selected.emit(self.get_file())
            self.files_changed.emit(self.get_files())
        elif file_paths and has_invalid:
            # INVARIANT (Point 11): Shake when invalid/unsupported paths were dropped, not on pure duplicates.
            self.shake()

    def remove_file(self, index: int):
        """Removes a file at the specified index."""
        if 0 <= index < len(self._files):
            removed = self._files.pop(index)
            self._selected_audio_streams.pop(removed, None)
            self._prune_audio_stream_selections()
            self._update_state(allow_probe=False)
            self._sync_peer_files()
            self.file_selected.emit(self.get_file())
            self.files_changed.emit(self.get_files())

    def move_file(self, from_idx: int, to_idx: int):
        """Reorders a file in the queue."""
        if 0 <= from_idx < len(self._files) and 0 <= to_idx < len(self._files):
            item = self._files.pop(from_idx)
            self._files.insert(to_idx, item)
            self._update_state(allow_probe=False)
            self._sync_peer_files()
            self.files_changed.emit(self.get_files())

    def clear_file(self):
        self.clear_files()

    def clear_files(self):
        """Empties the queue."""
        if not self._files:
            return
        self._files.clear()
        self._selected_audio_streams.clear()
        self._update_state(allow_probe=False)
        self._sync_peer_files()
        self.file_selected.emit("")
        self.files_changed.emit([])

    # ── Mouse & Drag-Drop Interaction ─────────────────────────────────────────
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self._files:
            self.browse_files(append=False)
        super().mousePressEvent(event)

    def browse_files(self, append: bool = False):
        video_patterns = " ".join(f"*{ext}" for ext in self.SUPPORTED_VIDEO_EXTENSIONS)
        audio_patterns = " ".join(f"*{ext}" for ext in self.SUPPORTED_AUDIO_EXTENSIONS)
        all_patterns = f"{video_patterns} {audio_patterns}"
        media_txt = _txt(self._lang, "lbl_media_files", "Media files")
        video_txt = _txt(self._lang, "lbl_video_files", "Video files")
        audio_txt = _txt(self._lang, "lbl_audio_files", "Audio files")
        dialog_title = _txt(self._lang, "dlg_choose_media_files", "Select video or audio files")
        filters = (
            f"{media_txt} ({all_patterns});;"
            f"{video_txt} ({video_patterns});;"
            f"{audio_txt} ({audio_patterns})"
        )
        paths, _ = QFileDialog.getOpenFileNames(
            self, dialog_title, "", filters
        )
        if paths:
            if append:
                self.add_files(paths)
            else:
                self.set_files(paths)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for u in urls:
                fp = u.toLocalFile()
                if fp and self.is_supported_file(fp):
                    event.acceptProposedAction()
                    self._is_drag_active = True
                    self._update_empty_icon(is_hover=True)
                    self.update()
                    return
        event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for u in urls:
                fp = u.toLocalFile()
                if fp and self.is_supported_file(fp):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragLeaveEvent(self, event):
        self._is_drag_active = False
        self._update_empty_icon(is_hover=False)
        self.update()
        event.accept()

    def dropEvent(self, event):
        self._is_drag_active = False
        self._update_empty_icon(is_hover=False)
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            collected = []
            for u in urls:
                fp = u.toLocalFile()
                if fp and os.path.isfile(fp) and self.is_supported_file(fp):
                    collected.append(fp)

            if collected:
                if self._files:
                    self.add_files(collected)
                else:
                    self.set_files(collected)
                event.acceptProposedAction()
                self.update()
                return
            else:
                self.shake()
        event.ignore()

    def shake(self):
        """Triggers horizontal shake animation and red border flash on validation failure."""
        from PySide6.QtCore import QPropertyAnimation, QPoint, QTimer
        self._shake_err_border = True
        self.update()

        if not hasattr(self, '_orig_pos') or self._orig_pos is None:
            self._orig_pos = self.pos()
        pos = self._orig_pos
        delta = config.S(6)
        anim = QPropertyAnimation(self, b"pos", self.parent())
        anim.setDuration(300)
        anim.setKeyValueAt(0, pos)
        anim.setKeyValueAt(0.2, pos + QPoint(delta, 0))
        anim.setKeyValueAt(0.4, pos - QPoint(delta, 0))
        anim.setKeyValueAt(0.6, pos + QPoint(delta, 0))
        anim.setKeyValueAt(0.8, pos - QPoint(delta, 0))
        anim.setKeyValueAt(1, pos)

        def _on_done():
            if not _is_valid_qobj(self):
                return
            if hasattr(self, '_orig_pos') and self._orig_pos is not None:
                self.move(self._orig_pos)
                self._orig_pos = None
            QTimer.singleShot(900, lambda: self._clear_shake_err() if _is_valid_qobj(self) else None)

        anim.finished.connect(_on_done)
        anim.start()
        self._shake_anim = anim

    def _clear_shake_err(self):
        if not _is_valid_qobj(self):
            return
        self._shake_err_border = False
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        rect = self.rect()
        w = float(rect.width())
        h = float(rect.height())
        r = float(config.S(4))

        if getattr(self, '_shake_err_border', False):
            bg_color = QColor("#221414")
            border_color = QColor("#ed4245")
            pen_style = Qt.SolidLine
            pen_w = 1.5
        elif self._is_drag_active:
            bg_color = QColor("#142d1e")
            border_color = QColor("#1a7a3e")
            pen_style = Qt.SolidLine
            pen_w = 2.0
        elif self._files:
            bg_color = QColor("#1a1a1a")
            border_color = QColor("#3a3a3a")
            pen_style = Qt.SolidLine
            pen_w = 1.0
        else:
            bg_color = QColor("#1a1a1a")
            border_color = QColor("#3a3a3a")
            pen_style = Qt.DashLine
            pen_w = 1.2

        path = QPainterPath()
        path.addRoundedRect(0.0, 0.0, w, h, r, r)
        p.fillPath(path, bg_color)

        pen = QPen(border_color, pen_w, pen_style)
        if pen_style == Qt.DashLine:
            pen.setDashPattern([4, 4])
        p.setPen(pen)

        half_w = pen_w / 2.0
        outline = QPainterPath()
        outline.addRoundedRect(half_w, half_w, w - pen_w, h - pen_w, r, r)
        p.drawPath(outline)

        p.end()


_ORIG_PROBE_DURATION_SEC = FileDropZone._probe_duration_sec
_ORIG_PROBE_MEDIA_META = FileDropZone._probe_media_meta
