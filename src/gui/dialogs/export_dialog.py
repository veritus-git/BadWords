#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: export_dialog.py
ROLE: GUI Dialog
DESCRIPTION:
Modern, frameless modal dialog for exporting standalone timeline edits to industry-standard
timeline formats (Final Cut Pro 7 XML, OpenTimelineIO .otio, Apple FCPXML, CMX 3600 EDL).
Allows frame rate and resolution overrides, audio track preservation, and folder destination selection.
All generated XML/OTIO files strictly reference original media files on disk (never proxies).
"""

import os
import re
import threading
import time
from PySide6.QtCore import Qt, QUrl, QSize, QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget,
    QFrame, QLineEdit, QFileDialog, QSizePolicy, QScrollArea
)
from PySide6.QtGui import QDesktopServices, QCursor, QPixmap, QPainter

import config
from gui.components.mixins import FramelessWindowMixin, _BaseDialog, _HAS_QFRAMELESS
from gui.components.titlebar import CustomTitleBar
from gui.widgets.buttons import CustomDropdown, ToggleSwitch
from gui.widgets.labels import IDETooltip
from gui.dialogs.msgbox import CustomMsgBox
from gui.utils import (
    _app_icon, _txt, _center_on_screen, fit_dialog_to_screen,
    create_info_icon, render_svg_pixmap, get_vector_pixmap,
    get_export_icon, get_export_pixmap, get_layout_icon_path,
)
from engine.frame_math import get_exact_fps
import assembler


class _ExportWorker(QThread):
    """Runs NLE audio conversion, timeline serialization, or direct media cutting off the GUI thread."""
    finished_signal = Signal(bool, str)
    progress_signal = Signal(int)

    def __init__(
        self,
        fmt_id: str,
        clips_info: list,
        ops: list,
        out_path: str,
        dest_dir: str,
        seq_name: str,
        target_fps: float,
        width: int,
        height: int,
        preserve_audio: bool,
        link_all: bool,
        link_av: bool,
        convert_nle: bool,
        ffmpeg_bin: str,
        parent=None,
    ):
        super().__init__(parent)
        self.fmt_id = fmt_id
        self.clips_info = clips_info
        self.ops = ops
        self.out_path = out_path
        self.dest_dir = dest_dir
        self.seq_name = seq_name
        self.target_fps = target_fps
        self.width = width
        self.height = height
        self.preserve_audio = preserve_audio
        self.link_all = link_all
        self.link_av = link_av
        self.convert_nle = convert_nle
        self.ffmpeg_bin = ffmpeg_bin
        self._cancel_event = threading.Event()

    def request_cancel(self):
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def run(self):
        ok = False
        msg = ""
        try:
            export_clips_info = self.clips_info
            if self.fmt_id == "direct_media":
                ok, msg = assembler.assemble_direct_media(
                    clips_info=export_clips_info,
                    ops=self.ops,
                    output_path=self.out_path,
                    fps=self.target_fps,
                    width=self.width,
                    height=self.height,
                    callback_progress=lambda pct: self.progress_signal.emit(int(pct)),
                    ffmpeg_cmd=self.ffmpeg_bin,
                    cancel_cb=self.is_cancelled,
                )
                if self.is_cancelled():
                    self.finished_signal.emit(False, "Cancelled")
                    return
                self.finished_signal.emit(bool(ok), str(msg or ""))
                return

            if self.convert_nle:
                conv_ok, conv_clips, conv_err = assembler.convert_nle_incompatible_clips_to_wav(
                    self.clips_info,
                    self.dest_dir,
                    ffmpeg_bin=self.ffmpeg_bin,
                    media_folder_name=self.seq_name,
                    cancel_cb=self.is_cancelled,
                )
                if self.is_cancelled() or str(conv_err or "") == "Cancelled":
                    self.finished_signal.emit(False, "Cancelled")
                    return
                if not conv_ok:
                    self.finished_signal.emit(False, str(conv_err or "Audio conversion failed."))
                    return
                export_clips_info = conv_clips

            if self.is_cancelled():
                self.finished_signal.emit(False, "Cancelled")
                return

            if self.fmt_id == "fcp7_xml":
                ok, msg = assembler.build_standalone_fcp7_xml(
                    export_clips_info,
                    self.ops,
                    self.out_path,
                    fps=self.target_fps,
                    width=self.width,
                    height=self.height,
                    preserve_audio_tracks=self.preserve_audio,
                    timeline_name=self.seq_name,
                    link_all_tracks=self.link_all,
                    link_av_clips=self.link_av,
                )
            elif self.fmt_id == "otio":
                ok, msg = assembler.build_standalone_otio(
                    export_clips_info,
                    self.ops,
                    self.out_path,
                    fps=self.target_fps,
                    width=self.width,
                    height=self.height,
                    preserve_audio_tracks=self.preserve_audio,
                    timeline_name=self.seq_name,
                )
            elif self.fmt_id == "fcpxml":
                ok, msg = assembler.build_standalone_fcpxml(
                    export_clips_info,
                    self.ops,
                    self.out_path,
                    fps=self.target_fps,
                    width=self.width,
                    height=self.height,
                    preserve_audio_tracks=self.preserve_audio,
                    timeline_name=self.seq_name,
                )
            elif self.fmt_id == "edl":
                ok, msg = assembler.build_standalone_edl(
                    export_clips_info,
                    self.ops,
                    self.out_path,
                    fps=self.target_fps,
                    preserve_audio_tracks=self.preserve_audio,
                    timeline_name=self.seq_name,
                )
            self.finished_signal.emit(bool(ok), str(msg or ""))
        except Exception as exc:
            if self.is_cancelled():
                self.finished_signal.emit(False, "Cancelled")
            else:
                self.finished_signal.emit(False, str(exc))


class ExportDialog(FramelessWindowMixin, _BaseDialog):
    """
    Modal export dialog for Standalone (File) Mode in BadWords.
    """
    def __init__(self, parent_gui, engine, clips_info: list, ops: list, words_data: list = None, parent=None):
        super().__init__(parent or parent_gui)
        self.parent_gui = parent_gui
        self.engine = engine
        self.clips_info = clips_info or []
        self.ops = ops or []
        self.words_data = words_data or []
        self._export_worker = None

        prefs = engine.load_preferences() if engine else {}
        self._lang = prefs.get("gui_lang", "en") if prefs else "en"
        if self._lang not in config.TRANS:
            self._lang = "en"

        self.frameless_init(is_popup=True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setWindowModality(Qt.ApplicationModal)
        self.setWindowIcon(_app_icon())

        from gui.widgets.tooltip import resolve_tooltip_widget
        self._local_tooltip = resolve_tooltip_widget(parent_gui if parent_gui is not None else self)
        parent_w = parent or parent_gui

        self._init_metadata()
        self._build_ui()
        dlg_h = config.S(486) if self._has_nle_incompat_audio else config.S(390)
        fit_dialog_to_screen(self, config.S(560), dlg_h, reference_window=parent_w)

    def _t(self, key: str, default: str = "") -> str:
        if hasattr(self.parent_gui, "txt"):
            return self.parent_gui.txt(key, default)
        return _txt(self._lang, key, default)

    def _init_metadata(self):
        """Analyzes clips_info and saved export_* prefs to initialize FPS, resolution, format, toggles, and folder."""
        prefs = {}
        if self.engine:
            try:
                prefs = self.engine.load_preferences() or {}
            except Exception:
                prefs = {}

        valid_formats = {"fcp7_xml", "otio", "fcpxml", "edl", "direct_media"}
        saved_fmt = str(prefs.get("export_format") or "fcp7_xml").strip().lower()
        self.saved_format_id = saved_fmt if saved_fmt in valid_formats else "fcp7_xml"
        self._has_any_video = any(bool(c.get("has_video")) for c in self.clips_info)

        video_fps_list = [get_exact_fps(c["fps"]) for c in self.clips_info if c.get("has_video") and c.get("fps", 0) > 0]
        if video_fps_list:
            first_fps = get_exact_fps(video_fps_list[0])
            if all(abs(f - first_fps) < 0.05 for f in video_fps_list):
                self.default_fps = round(first_fps, 3)
                self.fps_hint = self._t("hint_fps_uniform", f"All video clips have {self.default_fps:g} FPS").replace("{fps}", f"{self.default_fps:g}")
            else:
                self.default_fps = round(first_fps, 3)
                details = ", ".join(f"{round(f, 3):g} FPS" for f in video_fps_list[:3])
                self.fps_hint = self._t("hint_fps_mixed", f"Different frame rates detected: {details}").replace("{details}", details)
        else:
            saved_fps = 24.0
            try:
                cand_fps = float(prefs.get("export_fps", 24.0))
                if cand_fps > 0:
                    saved_fps = get_exact_fps(cand_fps)
            except Exception:
                pass
            self.default_fps = round(saved_fps, 3)
            self.fps_hint = ""

        video_clips = [c for c in self.clips_info if c.get("has_video")]
        if video_clips:
            self.default_width = video_clips[0].get("width", 1920)
            self.default_height = video_clips[0].get("height", 1080)
        else:
            self.default_width = 1920
            self.default_height = 1080

        valid_res_keys = {"original", "1920x1080", "3840x2160", "1080x1920", "2560x1440", "1280x720"}
        saved_res = str(prefs.get("export_resolution") or "original").strip().lower()
        self.saved_res_key = saved_res if saved_res in valid_res_keys else "original"

        self.saved_preserve_audio = bool(prefs.get("export_preserve_audio", True))
        self.saved_convert_nle_wav = bool(prefs.get("export_convert_nle_wav", True))

        self._incompat_audio_clips = assembler.find_nle_incompatible_audio_clips(self.clips_info)
        self._has_nle_incompat_audio = bool(self._incompat_audio_clips)

        first_path = (self.clips_info[0].get("original_path") or self.clips_info[0].get("path") or "") if self.clips_info else ""
        if first_path and os.path.isfile(first_path):
            fallback_dir = os.path.dirname(os.path.abspath(first_path))
            base_stem = os.path.splitext(os.path.basename(first_path))[0]
            self.default_seq_name = f"{base_stem}_BadWords_Cut"
        else:
            fallback_dir = os.path.expanduser("~")
            self.default_seq_name = f"BadWords_Timeline_{time.strftime('%Y%m%d_%H%M')}"

        saved_dir = str(prefs.get("export_dest_dir") or "").strip()
        if saved_dir and os.path.isdir(saved_dir):
            self.default_dir = saved_dir
        else:
            self.default_dir = fallback_dir

    def _create_info_icon(self, tooltip_key: str) -> QLabel:
        """Creates a unified (i) info icon that opens the tooltip with explanation and dimming support."""
        tip = getattr(self.parent_gui, 'shared_tooltip', None) or getattr(self, '_local_tooltip', None)
        return create_info_icon(tooltip_key, txt_fn=self._t, tooltip_widget=tip, parent=self)

    def _render_svg_icon(self, svg_name: str, height: int, color: str, dpr: float = 2.0) -> QPixmap:
        """Renders an SVG asset with custom fill color into a HighDPI QPixmap."""
        p = get_layout_icon_path(svg_name)
        pix = render_svg_pixmap(p, height=height, color=color, dpr=dpr, is_file=True)
        if not pix.isNull():
            return pix
        kind = "warning" if "exclamation" in svg_name else "question"
        return get_vector_pixmap(kind, size=height, color=color, dpr=dpr)

    def _build_ui(self):
        self.setStyleSheet(f"""
            QDialog, ExportDialog {{ background-color: {config.BG_COLOR}; }}
            #MainInnerFrame {{
                background-color: {config.BG_COLOR};
                border: 1px solid #2e2e2e;
                border-radius: 0px;
            }}
            QLabel {{
                border: none;
                background: transparent;
            }}
            QLabel#lbl_title {{
                color: #ffffff;
                font-size: {config.FS_PX(12.5)}px;
                font-weight: bold;
                font-family: "{config.UI_FONT_NAME}";
            }}
            QLabel#lbl_sub {{
                color: #888888;
                font-size: {config.FS_PX(8.5)}px;
                font-family: "{config.UI_FONT_NAME}";
            }}
            QLineEdit {{
                background-color: #1a1a1a;
                color: #ffffff;
                border: 1px solid #333333;
                border-radius: {config.S(4)}px;
                padding: {config.S(4)}px {config.S(8)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9)}px;
            }}
            QLineEdit:focus {{
                border-color: #38c172;
            }}
        """)

        outer_l = QVBoxLayout(self)
        outer_l.setContentsMargins(0, 0, 0, 0)

        self.inner_frame = QFrame(self)
        self.inner_frame.setObjectName("MainInnerFrame")
        outer_l.addWidget(self.inner_frame)

        root_l = QVBoxLayout(self.inner_frame)
        root_l.setContentsMargins(0, 0, 0, 0)
        root_l.setSpacing(0)

        # Title bar
        self._tb = CustomTitleBar(self, self._lang, parent=self.inner_frame)
        if _HAS_QFRAMELESS and getattr(self, '_is_win', False) and hasattr(self, 'setTitleBar'):
            self.setTitleBar(self._tb)
        self._tb.btn_min.hide()
        self._tb.btn_max.hide()
        self._tb.set_title(self._t("dlg_export_title", "Export Timeline"))
        root_l.addWidget(self._tb)

        # Body container
        container = QWidget(self.inner_frame)
        c_lay = QVBoxLayout(container)
        c_lay.setContentsMargins(config.S(22), config.S(12), config.S(22), config.S(14))
        c_lay.setSpacing(config.S(9))

        # Header titles
        h_row = QVBoxLayout()
        h_row.setSpacing(config.S(2))
        lbl_h = QLabel(self._t("dlg_export_title", "Export Timeline"))
        lbl_h.setObjectName("lbl_title")
        h_row.addWidget(lbl_h)
        lbl_sub = QLabel(self._t("dlg_export_desc", "Select export format and sequence parameters"))
        lbl_sub.setObjectName("lbl_sub")
        h_row.addWidget(lbl_sub)
        c_lay.addLayout(h_row)

        c_lay.addSpacing(config.S(3))

        label_w = config.S(145)

        # ── 1. Export Format (Dropdown) ───────────────────────────────────────
        r_fmt = QHBoxLayout()
        r_fmt.setSpacing(config.S(8))
        lbl_fmt = QLabel(self._t("lbl_export_format", "Export format:"))
        lbl_fmt.setFixedWidth(label_w)
        lbl_fmt.setStyleSheet(f"color: #bbbbbb; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';")
        r_fmt.addWidget(lbl_fmt)

        direct_label = (
            self._t("fmt_direct_video", "Direct Video Cut (.mp4)")
            if self._has_any_video
            else self._t("fmt_direct_audio", "Direct Audio Cut (.wav)")
        )
        self.format_items = [
            ("fcp7_xml",     "Final Cut Pro 7 XML (.xml)"),
            ("otio",         "OpenTimelineIO (.otio)"),
            ("fcpxml",       "Apple FCPXML (.fcpxml)"),
            ("edl",          "CMX 3600 EDL (.edl)"),
            ("direct_media", direct_label),
        ]
        self.format_labels = [name for _, name in self.format_items]
        self.combo_fmt = CustomDropdown(self.format_labels)
        self.combo_fmt.setProperty("pad_right", config.S(28))
        init_fmt_label = next(
            (fname for fid, fname in self.format_items if fid == self.saved_format_id),
            self.format_labels[0],
        )
        self.combo_fmt.setText(init_fmt_label)
        self.combo_fmt.setFixedHeight(config.S(28))
        self.combo_fmt.valueChanged.connect(self._on_format_changed)
        r_fmt.addWidget(self.combo_fmt, 1)

        # Tooltip icon indicator (question mark or exclamation) placed literally INSIDE the dropdown area in the right corner!
        self.info_fmt = QLabel(self.combo_fmt)
        self.info_fmt.setFixedSize(config.S(16), config.S(20))
        self.info_fmt.setAlignment(Qt.AlignCenter)
        self.info_fmt.setCursor(Qt.PointingHandCursor)
        self.info_fmt._bw_tooltip_managed = True

        fmt_inner_layout = QHBoxLayout(self.combo_fmt)
        fmt_inner_layout.setContentsMargins(0, 0, config.S(8), 0)
        fmt_inner_layout.setSpacing(0)
        fmt_inner_layout.addStretch()
        fmt_inner_layout.addWidget(self.info_fmt, 0, Qt.AlignRight | Qt.AlignVCenter)

        from PySide6.QtCore import QTimer
        from gui.widgets.tooltip import TOOLTIP_DELAY_MS, resolve_tooltip_widget

        _fmt_tt_timer = QTimer(self.info_fmt)
        _fmt_tt_timer.setSingleShot(True)
        _fmt_tt_timer.setInterval(TOOLTIP_DELAY_MS)

        def _fmt_tip_widget():
            return getattr(self.parent_gui, 'shared_tooltip', None) or resolve_tooltip_widget(self)

        def _show_fmt_tip():
            if not self.info_fmt.isVisible():
                return
            txt = getattr(self.info_fmt, 'custom_tooltip_text', '')
            if txt:
                tip = _fmt_tip_widget()
                if tip:
                    tip.show_global(txt, QCursor.pos())

        def _hide_fmt_tip():
            _fmt_tt_timer.stop()
            tip = _fmt_tip_widget()
            if tip:
                tip.hide()

        _fmt_tt_timer.timeout.connect(_show_fmt_tip)

        def _on_fmt_enter(e):
            tip = _fmt_tip_widget()
            if tip is not None and tip.isVisible():
                _fmt_tt_timer.stop()
                _show_fmt_tip()
            else:
                _fmt_tt_timer.start(TOOLTIP_DELAY_MS)

        def _on_fmt_leave(e):
            _hide_fmt_tip()

        def _on_fmt_hide(e):
            _hide_fmt_tip()
            type(self.info_fmt).hideEvent(self.info_fmt, e)

        def _on_fmt_wheel(e):
            _hide_fmt_tip()
            type(self.info_fmt).wheelEvent(self.info_fmt, e)

        def _on_fmt_press(e):
            _hide_fmt_tip()
            self.combo_fmt.click()

        self.info_fmt.enterEvent = _on_fmt_enter
        self.info_fmt.leaveEvent = _on_fmt_leave
        self.info_fmt.hideEvent = _on_fmt_hide
        self.info_fmt.wheelEvent = _on_fmt_wheel
        self.info_fmt.mousePressEvent = _on_fmt_press
        c_lay.addLayout(r_fmt)

        # ── 2. Sequence Name ──────────────────────────────────────────────────
        r_name = QHBoxLayout()
        r_name.setSpacing(config.S(8))
        lbl_name = QLabel(self._t("lbl_export_seq_name", "Sequence name:"))
        lbl_name.setFixedWidth(label_w)
        lbl_name.setStyleSheet(f"color: #bbbbbb; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';")
        r_name.addWidget(lbl_name)

        self.txt_seq_name = QLineEdit(self.default_seq_name)
        self.txt_seq_name.setFixedHeight(config.S(28))
        r_name.addWidget(self.txt_seq_name, 1)
        c_lay.addLayout(r_name)

        # ── 3. Timeline Frame Rate ────────────────────────────────────────────
        r_fps = QHBoxLayout()
        r_fps.setSpacing(config.S(8))
        lbl_fps = QLabel(self._t("lbl_export_fps", "Timeline frame rate:"))
        lbl_fps.setFixedWidth(label_w)
        lbl_fps.setStyleSheet(f"color: #bbbbbb; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';")
        r_fps.addWidget(lbl_fps)

        self.fps_options = ["23.976", "24", "25", "29.97", "30", "50", "59.94", "60"]
        def_fps_str = f"{self.default_fps:g}"
        if def_fps_str not in self.fps_options:
            self.fps_options.append(def_fps_str)

        self.combo_fps = CustomDropdown(self.fps_options)
        self.combo_fps.setText(def_fps_str)
        self.combo_fps.setFixedHeight(config.S(28))
        r_fps.addWidget(self.combo_fps, 1)
        c_lay.addLayout(r_fps)

        if self.fps_hint:
            lbl_f_hint = QLabel(self.fps_hint)
            lbl_f_hint.setStyleSheet(f"color: #38c172; font-size: {config.FS_PX(7.5)}px; font-style: italic; margin-left: {label_w + config.S(8)}px;")
            c_lay.addWidget(lbl_f_hint)

        # ── 4. Timeline Resolution ────────────────────────────────────────────
        r_res = QHBoxLayout()
        r_res.setSpacing(config.S(8))
        self.lbl_res = QLabel(self._t("lbl_export_res", "Timeline resolution:"))
        self.lbl_res.setFixedWidth(label_w)
        self.lbl_res.setStyleSheet(f"color: #bbbbbb; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';")
        r_res.addWidget(self.lbl_res)

        self.res_items = [
            ("original",  f"{self.default_width} x {self.default_height} ({self._t('lbl_res_original', 'Original')})"),
            ("1920x1080", "1920 x 1080 (Full HD 16:9)"),
            ("3840x2160", "3840 x 2160 (4K UHD 16:9)"),
            ("1080x1920", f"1080 x 1920 ({self._t('lbl_res_vertical', 'Vertical / Shorts 9:16')})"),
            ("2560x1440", "2560 x 1440 (2K QHD 16:9)"),
            ("1280x720",  "1280 x 720 (HD 16:9)"),
        ]
        self.res_options = [label for _, label in self.res_items]
        self.combo_res = CustomDropdown(self.res_options)
        init_res_label = next(
            (label for rkey, label in self.res_items if rkey == self.saved_res_key),
            self.res_options[0],
        )
        self.combo_res.setText(init_res_label)
        self.combo_res.setFixedHeight(config.S(28))
        r_res.addWidget(self.combo_res, 1)
        c_lay.addLayout(r_res)

        # ── 5. Audio Track Preservation (with Info Icon) ──────────────────────
        self.w_audio_container = QWidget()
        self.w_audio_container.setObjectName("w_audio_container")
        self.w_audio_container.setStyleSheet("#w_audio_container { background: transparent; border: none; }")
        r_audio = QHBoxLayout(self.w_audio_container)
        r_audio.setContentsMargins(0, 0, 0, 0)
        r_audio.setSpacing(config.S(6))

        self.lbl_aud = QLabel(self._t("lbl_export_preserve_audio", "Preserve original audio tracks (A1, A2...)"))
        self.lbl_aud.setStyleSheet(f"color: #bbbbbb; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';")
        r_audio.addWidget(self.lbl_aud)

        # (i) Information icon with comprehensive explanation tooltip
        self.info_aud = self._create_info_icon("tt_export_preserve_audio")
        r_audio.addWidget(self.info_aud)
        r_audio.addStretch(1)

        self.tgl_audio = ToggleSwitch()
        self._audio_pref = self.saved_preserve_audio
        self.tgl_audio.setChecked(self._audio_pref, animated=False)
        r_audio.addWidget(self.tgl_audio)
        c_lay.addWidget(self.w_audio_container)

        self.tgl_audio.toggled.connect(self._on_audio_toggled)

        # ── 5B. Unsupported NLE Audio (.ogg / .opus / .wma) Banner + WAV Auto-Convert ─
        if self._has_nle_incompat_audio:
            incompat_exts = ", ".join(sorted({
                os.path.splitext(str(c.get("original_path") or c.get("path") or ""))[1].lower()
                for c in self._incompat_audio_clips
                if (c.get("original_path") or c.get("path"))
            }))
            self.nle_notice_banner = QFrame()
            self.nle_notice_banner.setObjectName("nleNoticeBanner")
            self.nle_notice_banner.setStyleSheet(f"""
                QFrame#nleNoticeBanner {{
                    background-color: rgba(255, 170, 0, 0.08);
                    border: 1px solid rgba(255, 170, 0, 0.45);
                    border-radius: {config.S(4)}px;
                }}
            """)
            b_lay = QHBoxLayout(self.nle_notice_banner)
            b_lay.setContentsMargins(config.S(10), config.S(7), config.S(10), config.S(7))
            b_lay.setSpacing(config.S(8))

            dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 2.0
            self.nle_notice_icon = QLabel()
            self.nle_notice_icon.setFixedSize(config.S(16), config.S(16))
            self.nle_notice_icon.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
            self.nle_notice_icon.setPixmap(self._render_svg_icon("exclamation-icon.svg", config.S(14), "#ffaa00", dpr))
            b_lay.addWidget(self.nle_notice_icon, 0, Qt.AlignTop)

            notice_tmpl = self._t(
                "lbl_export_nle_audio_notice",
                "Source file ({exts}) is not natively supported by DaVinci Resolve and many video editors. Keep auto-conversion enabled so the exported timeline links to compatible 48 kHz .wav copies."
            )
            self.lbl_nle_notice = QLabel(notice_tmpl.replace("{exts}", incompat_exts or ".ogg"))
            self.lbl_nle_notice.setWordWrap(True)
            self.lbl_nle_notice.setStyleSheet(f"color: #ffd580; font-size: {config.FS_PX(8)}px; font-family: '{config.UI_FONT_NAME}';")
            b_lay.addWidget(self.lbl_nle_notice, 1)
            c_lay.addWidget(self.nle_notice_banner)

            w_nle_conv = QWidget()
            w_nle_conv.setObjectName("w_nle_conv")
            w_nle_conv.setStyleSheet("#w_nle_conv { background: transparent; border: none; }")
            self.w_nle_conv = w_nle_conv
            r_conv = QHBoxLayout(w_nle_conv)
            r_conv.setContentsMargins(0, 0, 0, 0)
            r_conv.setSpacing(config.S(6))

            self.lbl_convert_nle = QLabel(self._t("lbl_export_convert_nle_wav", "Convert unsupported audio to .wav for NLE"))
            self.lbl_convert_nle.setStyleSheet(f"color: #bbbbbb; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';")
            r_conv.addWidget(self.lbl_convert_nle)

            self.info_convert_nle = self._create_info_icon("tt_export_convert_nle_wav")
            r_conv.addWidget(self.info_convert_nle)
            r_conv.addStretch(1)

            self._convert_nle_pref = self.saved_convert_nle_wav
            self.tgl_convert_nle_wav = ToggleSwitch()
            self.tgl_convert_nle_wav.setChecked(self._convert_nle_pref, animated=False)
            self.tgl_convert_nle_wav.toggled.connect(self._on_convert_nle_toggled)
            r_conv.addWidget(self.tgl_convert_nle_wav)
            c_lay.addWidget(w_nle_conv)

        # ── 6. Destination Folder ─────────────────────────────────────────────
        r_dest = QHBoxLayout()
        r_dest.setSpacing(config.S(8))

        lbl_dst = QLabel(self._t("lbl_export_dest", "Output folder:"))
        lbl_dst.setFixedWidth(label_w)
        lbl_dst.setStyleSheet(f"color: #bbbbbb; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';")
        r_dest.addWidget(lbl_dst)

        self.txt_dest_dir = QLineEdit(self.default_dir)
        self.txt_dest_dir.setFixedHeight(config.S(28))
        r_dest.addWidget(self.txt_dest_dir, 1)

        btn_browse = QPushButton(self._t("btn_browse", "Browse..."))
        btn_browse.setCursor(Qt.PointingHandCursor)
        btn_browse.setFixedHeight(config.S(28))
        btn_browse.setStyleSheet(f"""
            QPushButton {{
                background-color: #242424; color: #ffffff; border: 1px solid #3a3a3a;
                border-radius: {config.S(4)}px; padding: 0px {config.S(12)}px;
                font-family: "{config.UI_FONT_NAME}"; font-size: {config.FS_PX(8.5)}px;
            }}
            QPushButton:hover {{ background-color: #333333; }}
        """)
        btn_browse.clicked.connect(self._on_browse_dest)
        r_dest.addWidget(btn_browse)
        c_lay.addLayout(r_dest)

        c_lay.addSpacing(config.S(8))

        # ── Bottom Action Buttons ─────────────────────────────────────────────
        h_actions = QHBoxLayout()
        h_actions.setSpacing(config.S(10))
        h_actions.addStretch()

        self.btn_cancel = QPushButton(self._t("btn_cancel", "Cancel"))
        btn_cancel = self.btn_cancel
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedHeight(config.S(32))
        btn_cancel.setStyleSheet(f"""
            QPushButton {{
                background-color: #242424; color: #a0a0a0; border: 1px solid #3a3a3a;
                border-radius: {config.S(4)}px; padding: 0px {config.S(18)}px;
                font-family: "{config.UI_FONT_NAME}"; font-size: {config.FS_PX(9)}px; font-weight: bold;
            }}
            QPushButton:hover {{ color: #ffffff; background-color: #2d2d2d; }}
        """)
        btn_cancel.clicked.connect(self.reject)
        h_actions.addWidget(btn_cancel)

        self.btn_export = QPushButton()
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setFixedHeight(config.S(32))
        self.btn_export.setMinimumWidth(config.S(115))
        self.btn_export.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.btn_export.setStyleSheet(f"""
            QPushButton {{
                background-color: #1a7a3e; color: #ffffff; border: none;
                border-radius: {config.S(4)}px; padding: 0px;
                font-family: "{config.UI_FONT_NAME}"; font-size: {config.FS_PX(9.5)}px; font-weight: bold;
            }}
            QPushButton:hover {{ background-color: #219653; }}
        """)

        btn_exp_lay = QHBoxLayout(self.btn_export)
        btn_exp_lay.setContentsMargins(config.S(16), 0, config.S(16), 0)
        btn_exp_lay.setSpacing(config.S(8))
        btn_exp_lay.addStretch(1)

        self.lbl_btn_export_text = QLabel(self._t("btn_export", "Export"))
        self.lbl_btn_export_text.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.lbl_btn_export_text.setStyleSheet(f"color: #ffffff; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; font-weight: bold; background: transparent; border: none;")
        btn_exp_lay.addWidget(self.lbl_btn_export_text)

        self.lbl_btn_export_icon = QLabel()
        self.lbl_btn_export_icon.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.lbl_btn_export_icon.setStyleSheet("background: transparent; border: none;")
        self.lbl_btn_export_icon.setPixmap(get_export_pixmap(config.S(11), "#ffffff"))
        btn_exp_lay.addWidget(self.lbl_btn_export_icon)
        btn_exp_lay.addStretch(1)
        self._btn_exp_lay = btn_exp_lay
        self._sync_export_button_width()

        self.btn_export.clicked.connect(self._on_execute_export)
        h_actions.addWidget(self.btn_export)

        c_lay.addLayout(h_actions)

        scroll = QScrollArea(self.inner_frame)
        scroll.setObjectName("ExportScroll")
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea#ExportScroll, QScrollArea#ExportScroll > QWidget > QWidget {"
            " background: transparent; border: none; }"
        )
        scroll.setWidget(container)
        root_l.addWidget(scroll, 1)

        self._update_audio_toggle_state(animate=False)
        self._update_format_hint()

    def _get_selected_format_id(self) -> str:
        selected_text = self.combo_fmt.text() if hasattr(self, 'combo_fmt') else ""
        for fid, fname in self.format_items:
            if fname == selected_text:
                return fid
        return "fcp7_xml"

    def _on_format_changed(self, text: str):
        self._update_audio_toggle_state(animate=True)
        self._update_format_hint()

    def _update_format_hint(self):
        """Updates format SVG icon (question mark vs exclamation) and tooltip."""
        if not hasattr(self, 'info_fmt') or not self.info_fmt:
            return
        fmt_id = self._get_selected_format_id()
        num_clips = len(self.clips_info)
        has_video = any(bool(c.get("has_video")) for c in self.clips_info)
        has_mixed = any(bool(c.get("has_video")) for c in self.clips_info) and any(not bool(c.get("has_video")) for c in self.clips_info)
        dpr = self.devicePixelRatioF() if hasattr(self, 'devicePixelRatioF') else 2.0

        if fmt_id == "fcp7_xml":
            hint_text = self._t("hint_fmt_fcp7_xml", "Recommended universal format. Full clip linking, split tracks and mixed media support.")
            pix = self._render_svg_icon("question-mark-sign-icon.svg", config.S(13), "#38c172", dpr)
        elif fmt_id == "otio":
            hint_text = self._t("hint_fmt_otio", "Modern open standard (Pixar/ASWF). Supports all tracks and media without native clip linking per OTIO v1 spec.")
            pix = self._render_svg_icon("question-mark-sign-icon.svg", config.S(13), "#888888", dpr)
        elif fmt_id == "fcpxml":
            hint_text = self._t("hint_fmt_fcpxml", "Dedicated for Final Cut Pro X. In DaVinci Resolve, external audio files (.wav) may need to be imported into Media Pool first.")
            pix = self._render_svg_icon("question-mark-sign-icon.svg", config.S(13), "#888888", dpr)
        elif fmt_id == "edl":
            if not has_video:
                hint_text = self._t("hint_fmt_edl_audio_warning", "DaVinci Resolve does not support importing CMX 3600 EDL lists for audio-only projects. For audio files (.wav), choose FCP 7 XML (.xml) or OpenTimelineIO (.otio)!")
                pix = self._render_svg_icon("exclamation-icon.svg", config.S(13), "#ffaa00", dpr)
            elif num_clips > 1 or has_mixed:
                hint_text = self._t("hint_fmt_edl_warning", "CMX 3600 EDL is a tape format (1 video track, stereo). For multiple or mixed media, FCP 7 XML or OTIO is recommended!")
                pix = self._render_svg_icon("exclamation-icon.svg", config.S(13), "#ffaa00", dpr)
            else:
                hint_text = self._t("hint_fmt_edl", "Traditional CMX 3600 EDL format for a single clip. Limited to 1 video track and stereo audio.")
                pix = self._render_svg_icon("question-mark-sign-icon.svg", config.S(13), "#888888", dpr)

        elif fmt_id == "direct_media":
            hint_text = self._t(
                "hint_fmt_direct_media",
                "Renders a ready-to-share cut video (.mp4) or audio (.wav) file directly via FFmpeg. Frame-accurate across mixed clip rates and resolutions.",
            )
            pix = self._render_svg_icon("question-mark-sign-icon.svg", config.S(13), "#38c172", dpr)

        self.info_fmt.setPixmap(pix)
        self.info_fmt.custom_tooltip_text = hint_text
        self.info_fmt.setToolTip("")

    def _on_audio_toggled(self, checked: bool):
        if self._get_selected_format_id() == "fcp7_xml":
            self._audio_pref = checked

    def _on_convert_nle_toggled(self, checked: bool):
        if self._get_selected_format_id() != "direct_media":
            self._convert_nle_pref = checked

    def _sync_export_button_width(self):
        if not hasattr(self, "btn_export") or not self.btn_export:
            return
        lay = getattr(self, "_btn_exp_lay", None)
        if lay is not None:
            lay.activate()
            hint_w = lay.sizeHint().width()
        else:
            hint_w = 0
        self.btn_export.setMinimumWidth(max(config.S(115), hint_w + config.S(4)))

    def _update_audio_toggle_state(self, animate: bool = True):
        fmt_id = self._get_selected_format_id()
        is_supported = (fmt_id == "fcp7_xml")
        is_direct_audio_only = (fmt_id == "direct_media" and not self._has_any_video)
        is_nle_conv_supported = (fmt_id != "direct_media")

        self.w_audio_container.setEnabled(is_supported)
        self.w_audio_container.setAttribute(Qt.WA_TransparentForMouseEvents, not is_supported)

        # Update label color (full opacity #bbbbbb vs 35% dimmed #555555)
        lbl_color = "#bbbbbb" if is_supported else "#555555"
        self.lbl_aud.setStyleSheet(
            f"color: {lbl_color}; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';"
        )

        # Update info icon dimming (smooth opacity animation)
        if hasattr(self, 'info_aud'):
            if hasattr(self.info_aud, 'set_dimmed'):
                self.info_aud.set_dimmed(not is_supported, animated=animate)
            else:
                self.info_aud.setEnabled(is_supported)

        # Update toggle switch
        self.tgl_audio.setEnabled(is_supported)
        if hasattr(self.tgl_audio, "set_opacity"):
            self.tgl_audio.set_opacity(1.0 if is_supported else 0.35)
        self.tgl_audio.blockSignals(True)
        if is_supported:
            self.tgl_audio.setChecked(self._audio_pref, animated=animate)
        else:
            self.tgl_audio.setChecked(False, animated=animate)
        self.tgl_audio.blockSignals(False)
        self.tgl_audio.update()

        # Dim resolution dropdown only for audio-only direct media export
        if hasattr(self, "combo_res") and self.combo_res is not None:
            res_enabled = not is_direct_audio_only
            self.combo_res.setEnabled(res_enabled)
            self.combo_res.setAttribute(Qt.WA_TransparentForMouseEvents, not res_enabled)
            if hasattr(self.combo_res, "set_opacity"):
                self.combo_res.set_opacity(1.0 if res_enabled else 0.35)
        if hasattr(self, "lbl_res") and self.lbl_res is not None:
            res_color = "#bbbbbb" if not is_direct_audio_only else "#555555"
            self.lbl_res.setStyleSheet(
                f"color: {res_color}; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';"
            )

        # Dim NLE .ogg/.opus/.wma -> .wav conversion option and banner for direct media export
        if hasattr(self, "nle_notice_banner") and self.nle_notice_banner is not None:
            if is_nle_conv_supported:
                self.nle_notice_banner.setStyleSheet(f"""
                    QFrame#nleNoticeBanner {{
                        background-color: rgba(255, 170, 0, 0.08);
                        border: 1px solid rgba(255, 170, 0, 0.45);
                        border-radius: {config.S(4)}px;
                    }}
                """)
            else:
                self.nle_notice_banner.setStyleSheet(f"""
                    QFrame#nleNoticeBanner {{
                        background-color: rgba(255, 170, 0, 0.03);
                        border: 1px solid rgba(255, 170, 0, 0.16);
                        border-radius: {config.S(4)}px;
                    }}
                """)
        if hasattr(self, "nle_notice_icon") and self.nle_notice_icon is not None:
            dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 2.0
            ic_color = "#ffaa00" if is_nle_conv_supported else "#6a5425"
            self.nle_notice_icon.setPixmap(self._render_svg_icon("exclamation-icon.svg", config.S(14), ic_color, dpr))
        if hasattr(self, "lbl_nle_notice") and self.lbl_nle_notice is not None:
            n_color = "#ffd580" if is_nle_conv_supported else "#6f644d"
            self.lbl_nle_notice.setStyleSheet(
                f"color: {n_color}; font-size: {config.FS_PX(8)}px; font-family: '{config.UI_FONT_NAME}';"
            )
        if hasattr(self, "w_nle_conv") and self.w_nle_conv is not None:
            self.w_nle_conv.setEnabled(is_nle_conv_supported)
            self.w_nle_conv.setAttribute(Qt.WA_TransparentForMouseEvents, not is_nle_conv_supported)
        if hasattr(self, "lbl_convert_nle") and self.lbl_convert_nle is not None:
            conv_color = "#bbbbbb" if is_nle_conv_supported else "#555555"
            self.lbl_convert_nle.setStyleSheet(
                f"color: {conv_color}; font-size: {config.FS_PX(8.5)}px; font-family: '{config.UI_FONT_NAME}';"
            )
        if hasattr(self, "info_convert_nle") and self.info_convert_nle is not None:
            if hasattr(self.info_convert_nle, "set_dimmed"):
                self.info_convert_nle.set_dimmed(not is_nle_conv_supported, animated=animate)
            else:
                self.info_convert_nle.setEnabled(is_nle_conv_supported)
        if hasattr(self, "tgl_convert_nle_wav") and self.tgl_convert_nle_wav is not None:
            self.tgl_convert_nle_wav.setEnabled(is_nle_conv_supported)
            if hasattr(self.tgl_convert_nle_wav, "set_opacity"):
                self.tgl_convert_nle_wav.set_opacity(1.0 if is_nle_conv_supported else 0.35)
            self.tgl_convert_nle_wav.blockSignals(True)
            if is_nle_conv_supported:
                self.tgl_convert_nle_wav.setChecked(getattr(self, "_convert_nle_pref", self.saved_convert_nle_wav), animated=animate)
            else:
                self.tgl_convert_nle_wav.setChecked(False, animated=animate)
            self.tgl_convert_nle_wav.blockSignals(False)
            self.tgl_convert_nle_wav.update()

    def _on_browse_dest(self):
        folder = QFileDialog.getExistingDirectory(self, self._t("lbl_export_dest", "Save location:"), self.txt_dest_dir.text())
        if folder:
            self.txt_dest_dir.setText(folder)

    def _get_selected_resolution_key(self) -> str:
        selected_text = self.combo_res.text() if hasattr(self, 'combo_res') else ""
        for rkey, label in getattr(self, 'res_items', []):
            if label == selected_text:
                return rkey
        return "original"

    def _save_export_preferences(
        self,
        fmt_id: str,
        target_fps: float,
        res_key: str,
        convert_nle: bool,
        dest_dir: str,
    ):
        """Persists ExportDialog selections into settings.json (Decision D7)."""
        if not self.engine or not hasattr(self.engine, "save_preferences"):
            return
        try:
            prefs = {}
            if hasattr(self.engine, "load_preferences"):
                prefs = dict(self.engine.load_preferences() or {})
            prefs["export_format"] = fmt_id
            prefs["export_fps"] = float(target_fps)
            prefs["export_resolution"] = res_key
            prefs["export_preserve_audio"] = bool(self._audio_pref)
            if hasattr(self, "tgl_convert_nle_wav"):
                prefs["export_convert_nle_wav"] = bool(getattr(self, "_convert_nle_pref", convert_nle))
            if dest_dir and os.path.isdir(dest_dir):
                prefs["export_dest_dir"] = dest_dir
            self.engine.save_preferences(prefs)
        except Exception:
            pass

    def _parse_resolution(self) -> tuple[int, int]:
        txt = self.combo_res.text()
        try:
            part = txt.split('(')[0].strip()
            w_str, h_str = part.split('x')
            return int(w_str.strip()), int(h_str.strip())
        except Exception:
            return self.default_width, self.default_height

    def _restore_export_button(self):
        """Restores Export and Cancel button states after worker completion or error."""
        if hasattr(self, "btn_export") and self.btn_export:
            self.btn_export.setEnabled(True)
        if hasattr(self, "lbl_btn_export_text") and self.lbl_btn_export_text:
            self.lbl_btn_export_text.setText(self._t("btn_export", "Export"))
        if hasattr(self, "lbl_btn_export_icon") and self.lbl_btn_export_icon:
            self.lbl_btn_export_icon.show()
        self._sync_export_button_width()
        if hasattr(self, "btn_cancel") and self.btn_cancel:
            self.btn_cancel.setEnabled(True)

    def _on_execute_export(self):
        """Builds and writes the selected timeline file in a background QThread."""
        if self._export_worker is not None and self._export_worker.isRunning():
            return

        selected_text = self.combo_fmt.text()
        fmt_id = "fcp7_xml"
        for fid, fname in self.format_items:
            if fname == selected_text:
                fmt_id = fid
                break

        ext_map = {
            "fcp7_xml":     ".xml",
            "otio":         ".otio",
            "fcpxml":       ".fcpxml",
            "edl":          ".edl",
            "direct_media": ".mp4" if self._has_any_video else ".wav",
        }
        ext = ext_map.get(fmt_id, ".xml")

        seq_name = self.txt_seq_name.text().strip() or "BadWords_Sequence"
        safe_file_stem = re.sub(r'[\\/:*?"<>|]+', "_", seq_name).strip(" .") or "BadWords_Sequence"
        dest_dir = self.txt_dest_dir.text().strip()
        if not dest_dir:
            err_dlg = CustomMsgBox(
                self,
                self._t("dlg_export_error", "Export Error"),
                self._t("msg_export_invalid_dir", "The selected output folder could not be created or accessed. Please choose a valid folder."),
                self._t("btn_ok", "OK"),
            )
            err_dlg.exec()
            return
        if not os.path.isdir(dest_dir):
            try:
                os.makedirs(dest_dir, exist_ok=True)
            except Exception:
                err_dlg = CustomMsgBox(
                    self,
                    self._t("dlg_export_error", "Export Error"),
                    self._t("msg_export_invalid_dir", "The selected output folder could not be created or accessed. Please choose a valid folder."),
                    self._t("btn_ok", "OK"),
                )
                err_dlg.exec()
                return

        out_filename = f"{safe_file_stem}{ext}"
        out_path = os.path.join(dest_dir, out_filename)

        # Overwrite protection: prompt user before replacing an existing file
        if os.path.exists(out_path):
            exists_box = CustomMsgBox(
                self,
                title=self._t("dlg_file_exists_title", "File already exists"),
                message=self._t("dlg_file_exists_msg", "File \"{name}\" already exists in the selected folder.\nDo you want to overwrite it or rename?").format(name=out_filename),
                btn_yes_text=self._t("btn_overwrite", "Overwrite"),
                btn_no_text=self._t("btn_rename", "Rename"),
                btn_cancel_text=self._t("btn_cancel", "Cancel")
            )
            ret = exists_box.exec()
            if ret == QDialog.Rejected:
                # User chose "Rename" -> abort export, focus txt_seq_name and select all
                self.txt_seq_name.setFocus()
                self.txt_seq_name.selectAll()
                return
            elif ret != QDialog.Accepted:
                # User chose "Cancel" or closed the modal -> abort export
                return

        try:
            target_fps = float(self.combo_fps.text())
        except Exception:
            target_fps = self.default_fps

        width, height = self._parse_resolution()
        res_key = self._get_selected_resolution_key()
        preserve_audio = self.tgl_audio.isChecked() and (fmt_id == "fcp7_xml")

        prefs = self.engine.load_preferences() if self.engine else {}
        prefs = dict(prefs or {})
        if self.clips_info and not prefs.get("audio_duration_s"):
            total_clips_dur = sum(float(c.get("duration", 0.0) or 0.0) for c in self.clips_info)
            if total_clips_dur > 0:
                prefs["audio_duration_s"] = total_clips_dur

        # Recalculate or adapt ops for target_fps if needed
        ops = self.ops
        if hasattr(self.engine, 'calculate_timeline_structure') and self.words_data:
            ops = self.engine.calculate_timeline_structure(self.words_data, target_fps, prefs)

        link_all = prefs.get("link_all_cut_tracks", False)
        link_av = prefs.get("link_av_clips", True)

        convert_nle = bool(
            fmt_id != "direct_media"
            and self._has_nle_incompat_audio
            and hasattr(self, "tgl_convert_nle_wav")
            and self.tgl_convert_nle_wav.isChecked()
        )
        self._save_export_preferences(fmt_id, target_fps, res_key, convert_nle, dest_dir)
        ffmpeg_bin = "ffmpeg"
        os_doc = getattr(self.engine, "os_doc", None) if self.engine else None
        if os_doc and hasattr(os_doc, "get_ffmpeg_cmd"):
            ffmpeg_bin = os_doc.get_ffmpeg_cmd() or "ffmpeg"

        self.btn_export.setEnabled(False)
        if hasattr(self, "btn_cancel") and self.btn_cancel:
            self.btn_cancel.setEnabled(True)
        self.lbl_btn_export_text.setText(self._t("btn_exporting", "Exporting..."))
        self.lbl_btn_export_icon.hide()
        self._sync_export_button_width()
        QApplication.processEvents()

        try:
            worker = _ExportWorker(
                fmt_id=fmt_id,
                clips_info=self.clips_info,
                ops=ops,
                out_path=out_path,
                dest_dir=dest_dir,
                seq_name=seq_name,
                target_fps=target_fps,
                width=width,
                height=height,
                preserve_audio=preserve_audio,
                link_all=link_all,
                link_av=link_av,
                convert_nle=convert_nle,
                ffmpeg_bin=ffmpeg_bin,
                parent=self,
            )
            self._export_worker = worker
            self._active_export_ctx = (out_path, dest_dir, target_fps)
            worker.progress_signal.connect(self._on_export_progress)
            worker.finished_signal.connect(self._on_export_finished)
            worker.start()
        except Exception as exc:
            self._export_worker = None
            self._restore_export_button()
            err_dlg = CustomMsgBox(
                self,
                self._t("dlg_export_error", "Export Error"),
                f"{self._t('msg_export_failed', 'Failed to export timeline:')}\n{exc}",
                self._t("btn_ok", "OK")
            )
            err_dlg.exec()

    def _on_export_progress(self, pct: int):
        if hasattr(self, "lbl_btn_export_text") and self.lbl_btn_export_text:
            base = self._t("btn_exporting", "Exporting...")
            self.lbl_btn_export_text.setText(f"{base} {max(0, min(100, int(pct)))}%")
            self._sync_export_button_width()

    def _on_export_finished(self, ok: bool, msg: str):
        worker = self._export_worker
        was_cancelled = (str(msg or "") == "Cancelled") or (
            worker is not None and hasattr(worker, "is_cancelled") and worker.is_cancelled()
        )
        out_path, dest_dir, target_fps = getattr(self, "_active_export_ctx", ("", "", self.default_fps))
        accepted = False
        try:
            if worker is not None:
                worker.wait(2000)
                worker.deleteLater()
            self._export_worker = None
            self._restore_export_button()

            if was_cancelled:
                return
            if ok:
                succ_dlg = CustomMsgBox(
                    self,
                    self._t("dlg_export_title", "Export Complete"),
                    f"{self._t('msg_export_success', 'Timeline successfully exported!')}\n\n{out_path}",
                    self._t("btn_open_folder", "Open Folder"),
                    btn_no_text=self._t("btn_close", "Close")
                )
                if succ_dlg.exec():
                    QDesktopServices.openUrl(QUrl.fromLocalFile(dest_dir))
                accepted = True
                self.accept()
            else:
                err_dlg = CustomMsgBox(
                    self,
                    self._t("dlg_export_error", "Export Error"),
                    f"{self._t('msg_export_failed', 'Failed to export timeline:')}\n{msg}",
                    self._t("btn_ok", "OK")
                )
                err_dlg.exec()
        finally:
            if not accepted:
                self._restore_export_button()
                self._export_worker = None

    def reject(self):
        if self._export_worker is not None and self._export_worker.isRunning():
            if hasattr(self._export_worker, "request_cancel"):
                self._export_worker.request_cancel()
            if hasattr(self, "btn_cancel") and self.btn_cancel:
                self.btn_cancel.setEnabled(False)
            return
        tip = getattr(self.parent_gui, 'shared_tooltip', None) or getattr(self, '_local_tooltip', None)
        if tip:
            tip.hide()
        super().reject()

    def accept(self):
        tip = getattr(self.parent_gui, 'shared_tooltip', None) or getattr(self, '_local_tooltip', None)
        if tip:
            tip.hide()
        super().accept()

    def closeEvent(self, event):
        if self._export_worker is not None and self._export_worker.isRunning():
            if hasattr(self._export_worker, "request_cancel"):
                self._export_worker.request_cancel()
            self._export_worker.wait(5000)
        tip = getattr(self.parent_gui, 'shared_tooltip', None) or getattr(self, '_local_tooltip', None)
        if tip:
            tip.hide()
        super().closeEvent(event)

    def hideEvent(self, event):
        tip = getattr(self.parent_gui, 'shared_tooltip', None) or getattr(self, '_local_tooltip', None)
        if tip:
            tip.hide()
        super().hideEvent(event)
