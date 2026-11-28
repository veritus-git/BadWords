#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: lab_offset_bar.py
ROLE: GUI Component (Experimental ASR Lab)
DESCRIPTION:
Compact live calibration strip mounted above the waveform timeline in the Editor.
Allows real-time adjustment of the global cut offset (-150ms to +300ms) with
instant 60 FPS waveform cut preview, word-boundary overlay toggle, silence-snap
toggle, and active ASR engine badge.
"""

from __future__ import annotations

from typing import Optional, List, Dict, Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

import config
from engine.experimental_asr import get_engine_profile
from gui.widgets.sliders import JumpSlider


class LabOffsetBarWidget(QFrame):
    """Live ASR Lab bar for real-time offset tuning and word-cut inspection."""

    MIN_MS = -150
    MAX_MS = 300

    def __init__(self, parent: Optional[QWidget] = None, main_window: Optional[QWidget] = None):
        super().__init__(parent)
        self.main_window = main_window
        self._syncing = False
        self._pending_offset_s: Optional[float] = None

        self.setObjectName("LabOffsetBar")
        self.setFixedHeight(config.S(32))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(250)
        self._save_timer.timeout.connect(self._flush_offset_save)

        self.setStyleSheet(f"""
            QFrame#LabOffsetBar {{
                background-color: #16181a;
                border-top: 1px solid #26292d;
                border-bottom: 1px solid #26292d;
            }}
            QLabel#LabBadge {{
                background-color: #1f3327;
                color: #4ade80;
                border: 1px solid #2c573c;
                border-radius: {config.S(3)}px;
                padding: {config.S(1)}px {config.S(7)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(8.0)}px;
                font-weight: 600;
            }}
            QLabel#LabLabel {{
                color: #9e9e9e;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(8.5)}px;
                font-weight: 500;
                background: transparent;
            }}
            QLabel#LabReadout {{
                color: #f0f0f0;
                font-family: "JetBrains Mono", "Consolas", "Courier New", monospace;
                font-size: {config.FS_PX(8.8)}px;
                font-weight: 700;
                background-color: #1f2226;
                border: 1px solid #32363c;
                border-radius: {config.S(3)}px;
                padding: {config.S(1)}px {config.S(6)}px;
            }}
            QPushButton.LabPreset {{
                background-color: #202327;
                color: #c8c8c8;
                border: 1px solid #353940;
                border-radius: {config.S(3)}px;
                padding: {config.S(2)}px {config.S(7)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(8.0)}px;
                font-weight: 600;
            }}
            QPushButton.LabPreset:hover {{
                background-color: #2b3036;
                color: #ffffff;
                border-color: #4b525c;
            }}
            QPushButton.LabPreset:pressed {{
                background-color: #1a7a3e;
                color: #ffffff;
                border-color: #2ecc71;
            }}
            QPushButton.LabToggle {{
                background-color: #202327;
                color: #9a9a9a;
                border: 1px solid #353940;
                border-radius: {config.S(3)}px;
                padding: {config.S(2)}px {config.S(8)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(8.0)}px;
                font-weight: 600;
            }}
            QPushButton.LabToggle:hover {{
                color: #ffffff;
                border-color: #505862;
            }}
            QPushButton.LabToggle:checked {{
                background-color: #1c3d29;
                color: #5ce192;
                border: 1px solid #2e7d4f;
            }}
        """)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(config.S(16), 0, config.S(16), 0)
        lay.setSpacing(config.S(8))

        self.lbl_badge = QLabel("LAB: OG Legacy")
        self.lbl_badge.setObjectName("LabBadge")
        self.lbl_badge.setToolTip("Active ASR engine used for this transcript")
        lay.addWidget(self.lbl_badge)

        lay.addSpacing(config.S(4))

        self.lbl_offset = QLabel("Offset:")
        self.lbl_offset.setObjectName("LabLabel")
        lay.addWidget(self.lbl_offset)

        self.slider_offset = JumpSlider(Qt.Horizontal, self)
        self.slider_offset.setRange(self.MIN_MS, self.MAX_MS)
        self.slider_offset.setSingleStep(1)
        self.slider_offset.setPageStep(10)
        self.slider_offset.setMinimumWidth(config.S(140))
        self.slider_offset.setMaximumWidth(config.S(260))
        self.slider_offset.setToolTip("Global cut timing shift in milliseconds (live waveform + Skip Cuts)")
        self.slider_offset.valueChanged.connect(self._on_slider_changed)
        lay.addWidget(self.slider_offset, 1)

        self.lbl_readout = QLabel("+133 ms")
        self.lbl_readout.setObjectName("LabReadout")
        self.lbl_readout.setAlignment(Qt.AlignCenter)
        self.lbl_readout.setFixedWidth(config.S(64))
        lay.addWidget(self.lbl_readout)

        self.btn_preset_0 = QPushButton("0 ms")
        self.btn_preset_0.setProperty("class", "LabPreset")
        self.btn_preset_0.setCursor(Qt.PointingHandCursor)
        self.btn_preset_0.setFixedHeight(config.S(21))
        self.btn_preset_0.setToolTip("Set live offset to 0 ms (best for wav2vec2 / DSP Snap)")
        self.btn_preset_0.clicked.connect(lambda: self.set_offset_ms(0))
        lay.addWidget(self.btn_preset_0)

        self.btn_preset_133 = QPushButton("+133 ms")
        self.btn_preset_133.setProperty("class", "LabPreset")
        self.btn_preset_133.setCursor(Qt.PointingHandCursor)
        self.btn_preset_133.setFixedHeight(config.S(21))
        self.btn_preset_133.setToolTip("Set live offset to +133 ms (BadWords classic Whisper compensation)")
        self.btn_preset_133.clicked.connect(lambda: self.set_offset_ms(133))
        lay.addWidget(self.btn_preset_133)

        lay.addStretch(1)

        self.btn_word_bounds = QPushButton("Word cuts")
        self.btn_word_bounds.setProperty("class", "LabToggle")
        self.btn_word_bounds.setCheckable(True)
        self.btn_word_bounds.setChecked(True)
        self.btn_word_bounds.setCursor(Qt.PointingHandCursor)
        self.btn_word_bounds.setFixedHeight(config.S(21))
        self.btn_word_bounds.setToolTip("Show word cut anchors and labels on zoomed waveform")
        self.btn_word_bounds.toggled.connect(self._on_word_bounds_toggled)
        lay.addWidget(self.btn_word_bounds)

        self.btn_snap = QPushButton("Silence snap")
        self.btn_snap.setProperty("class", "LabToggle")
        self.btn_snap.setCheckable(True)
        self.btn_snap.setChecked(True)
        self.btn_snap.setCursor(Qt.PointingHandCursor)
        self.btn_snap.setFixedHeight(config.S(21))
        self.btn_snap.setToolTip("Toggle 250ms silence magnet (turn OFF to inspect pure raw word offset)")
        self.btn_snap.toggled.connect(self._on_snap_toggled)
        lay.addWidget(self.btn_snap)

        self.sync_from_prefs()

    def _format_ms(self, ms: int) -> str:
        if ms > 0:
            return f"+{ms} ms"
        return f"{ms} ms"

    def set_engine_label(self, engine_id: Optional[str], align_note: str = "") -> None:
        prof = get_engine_profile(engine_id)
        label = f"LAB: {prof['short_label']}"
        if align_note == "dsp_fallback":
            label += " (DSP)"
        self.lbl_badge.setText(label)
        self.lbl_badge.setToolTip(prof.get("description", label))

    def set_engine_from_words(self, words_data: Optional[List[Dict[str, Any]]]) -> None:
        if words_data and isinstance(words_data[0], dict):
            eng_id = words_data[0].get("meta_exp_engine")
            align_note = str(words_data[0].get("meta_exp_align") or "")
            if eng_id:
                self.set_engine_label(eng_id, align_note)
                prefs = self._load_prefs()
                is_ctc = (align_note == "wav2vec2_onnx_int8")
                snap_on = bool(prefs.get("exp_lab_force_snap_ctc", False)) if is_ctc else (not bool(prefs.get("exp_lab_disable_snap", False)))
                self._syncing = True
                try:
                    self.btn_snap.setChecked(snap_on)
                finally:
                    self._syncing = False
                return
        prefs = self._load_prefs()
        self.set_engine_label(prefs.get("exp_asr_engine", "og_legacy"))

    def _load_prefs(self) -> Dict[str, Any]:
        if self.main_window and hasattr(self.main_window, "engine") and self.main_window.engine:
            try:
                return self.main_window.engine.load_preferences() or {}
            except Exception:
                return {}
        return {}

    def sync_from_prefs(self) -> None:
        prefs = self._load_prefs()
        offset_s = float(prefs.get("offset", 0.133))
        ms = max(self.MIN_MS, min(self.MAX_MS, int(round(offset_s * 1000.0))))
        show_bounds = bool(prefs.get("exp_show_word_bounds", True))
        snap_enabled = not bool(prefs.get("exp_lab_disable_snap", False))

        self._syncing = True
        try:
            self.slider_offset.setValue(ms)
            self.lbl_readout.setText(self._format_ms(ms))
            self.btn_word_bounds.setChecked(show_bounds)
            self.btn_snap.setChecked(snap_enabled)
            self.set_engine_label(prefs.get("exp_asr_engine", "og_legacy"))
        finally:
            self._syncing = False

    def set_offset_ms(self, ms: int) -> None:
        clamped = max(self.MIN_MS, min(self.MAX_MS, int(ms)))
        self.slider_offset.setValue(clamped)

    def _on_slider_changed(self, ms: int) -> None:
        self.lbl_readout.setText(self._format_ms(ms))
        if self._syncing:
            return
        offset_s = round(ms / 1000.0, 4)
        self._pending_offset_s = offset_s
        self._apply_live_pref("offset", offset_s, debounce_save=True)

    def _on_word_bounds_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        mw = self.main_window
        if mw and hasattr(mw, "engine") and mw.engine:
            if hasattr(mw.engine, "set_live_pref_override"):
                mw.engine.set_live_pref_override("exp_show_word_bounds", bool(checked))
            try:
                mw.engine.save_preferences({"exp_show_word_bounds": bool(checked)})
            except Exception:
                pass
        wf = self._get_waveform()
        if wf and hasattr(wf, "set_show_word_bounds"):
            wf.set_show_word_bounds(bool(checked))

    def _on_snap_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        disable_snap = not bool(checked)
        mw = self.main_window
        if mw and hasattr(mw, "engine") and mw.engine and hasattr(mw.engine, "set_live_pref_override"):
            mw.engine.set_live_pref_override("exp_lab_force_snap_ctc", bool(checked))
            try:
                mw.engine.save_preferences({"exp_lab_force_snap_ctc": bool(checked)})
            except Exception:
                pass
        self._apply_live_pref("exp_lab_disable_snap", disable_snap, debounce_save=False)

    def _get_waveform(self):
        mw = self.main_window
        if not mw:
            return None
        ap = getattr(mw, "audio_preview", None)
        if ap and hasattr(ap, "waveform_timeline"):
            return ap.waveform_timeline
        return getattr(mw, "waveform_timeline", None)

    def _apply_live_pref(self, key: str, value: Any, debounce_save: bool = False) -> None:
        mw = self.main_window
        if mw and hasattr(mw, "engine") and mw.engine:
            if hasattr(mw.engine, "set_live_pref_override"):
                mw.engine.set_live_pref_override(key, value)
            if debounce_save:
                self._save_timer.start()
            else:
                try:
                    mw.engine.save_preferences({key: value})
                except Exception:
                    pass

        if mw and hasattr(mw, "_refresh_cut_preview"):
            mw._refresh_cut_preview()
        else:
            wf = self._get_waveform()
            if wf:
                wf._recalculate_cut_ranges()
                wf._needs_pixmap_rebuild = True
                wf.update()

    def _flush_offset_save(self) -> None:
        if self._pending_offset_s is None:
            return
        val = self._pending_offset_s
        self._pending_offset_s = None
        mw = self.main_window
        if mw and hasattr(mw, "engine") and mw.engine:
            try:
                mw.engine.save_preferences({"offset": val})
            except Exception:
                pass
