#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: ai_engine_tab.py
ROLE: GUI Dialog Tab Mixin
DESCRIPTION:
AI Engine tab builder, async hardware probe, model status, and silence threshold dimming.
"""

import os
import sys

from PySide6.QtCore import (
    Qt, QPoint, QRect, QSize, QTimer, Signal, QObject, QVariantAnimation, QEasingCurve, QUrl, QEvent
)
from PySide6.QtGui import (
    QFont, QFontMetrics, QGuiApplication, QDesktopServices, QColor, QPixmap
)
from PySide6.QtWidgets import (
    QApplication, QDialog, QLabel, QPushButton, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QSizePolicy, QFrame, QScrollArea, QStackedWidget, QLineEdit,
    QButtonGroup, QTextEdit
)

import config
from gui.widgets.buttons import (
    QPushButton, ToggleSwitch, ShortcutCaptureButton,
    MouseShortcutCaptureButton, CustomDropdown, SearchableDropdown,
    ReloadButton, CloseIconButton, SquareIconButton, CustomNumberInput,
    AssemblyModeSelector,
)
from gui.widgets.layouts import FlowLayout
from gui.widgets.sliders import JumpSlider
from gui.widgets.labels import QLabel
from gui.widgets.text_edits import WrappingPlaceholderTextEdit
from gui.widgets.delegates import MarqueeItemDelegate
from gui.utils import (
    _txt, _app_icon, _center_on_screen, get_svg_icon, create_info_icon,
    get_vector_pixmap, is_valid_qobj, safe_emit,
)
from gui.dialogs.msgbox import CustomMsgBox as _DefaultCustomMsgBox
from gui.dialogs.update_dialog import UpdateCheckThread as _DefaultUpdateCheckThread
from gui.dialogs.marker_dialog import MarkerDialog as _DefaultMarkerDialog
from gui.dialogs.unsaved_changes_dialog import UnsavedChangesDialog as _DefaultUnsavedChangesDialog
from gui.dialogs.overlay import MarkerDragZone, MarkerRowWidget
from gui.dialogs.settings_widgets import (
    SETTINGS_VIEWPORT_BG, SETTINGS_CARD_BG, SETTINGS_CARD_BORDER,
    SETTINGS_DIVIDER_COL, SETTINGS_INPUT_BG, SETTINGS_INPUT_BORDER,
    SVG_SHIELD, SVG_COFFEE, SVG_GRIP_DOTS, SVG_SEARCH_EMPTY, SVG_TRASH, SVG_CHEVRON_RIGHT,
    SVG_LOCAL_STATS,
    SettingsPageHeader, SettingsSectionLabel, SettingsRowWidget, SettingsCard,
    SettingsSearchBar, SearchResultCard, AttachmentThumbCard, SupportDropZone,
    ScreenshotPreviewDialog, save_clipboard_image_temp, scope_transparent,
    fold_accents, highlight_text_html, score_search_entry,
)

_is_valid_qobj = is_valid_qobj
_MAX_SUPPORT_SCREENSHOTS = 5


def _dialog_facade(name: str, fallback):
    """Resolves patchable dialog classes through gui.dialogs.settings_dialog for test parity."""
    mod = sys.modules.get("gui.dialogs.settings_dialog")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return fallback
from gui.dialogs.settings_tabs import (
    _blend_hex, _get_system_font_families, _is_segmented_text,
    _is_continuous_text, _get_mouse_mode_from_text, _IdeHoverTooltipFilter,
)


class AIEngineTabMixin:

    def _normalize_model_key(self, raw_val: str) -> str:
        val = str(raw_val or "large-v3").strip().lower()
        for key, i18n_k, en_lbl in (
            ("large-v3-turbo", "opt_model_turbo", "Large v3 Turbo"),
            ("large-v3", "opt_model_large_v3", "Large v3"),
            ("medium", "opt_model_medium", "Medium"),
            ("small", "opt_model_small", "Small"),
            ("base", "opt_model_base", "Base"),
            ("tiny", "opt_model_tiny", "Tiny"),
        ):
            if val == key or val == self.txt(i18n_k, en_lbl).strip().lower():
                return key
        if "turbo" in val:
            return "large-v3-turbo"
        if "large" in val:
            return "large-v3"
        for k in ("medium", "small", "base", "tiny"):
            if k in val:
                return k
        return "large-v3"

    def _model_display_text(self, model_key: str) -> str:
        norm = self._normalize_model_key(model_key)
        mapping = {
            "large-v3": self.txt("opt_model_large_v3", "Large v3 (Recommended)"),
            "large-v3-turbo": self.txt("opt_model_turbo", "Large v3 Turbo (Faster)"),
            "medium": self.txt("opt_model_medium", "Medium (Balanced)"),
            "small": self.txt("opt_model_small", "Small (Fast CPU)"),
            "base": self.txt("opt_model_base", "Base (Draft only)"),
            "tiny": self.txt("opt_model_tiny", "Tiny (Test only)"),
        }
        return mapping.get(norm, mapping["large-v3"])

    def _format_hw_status_from_decision(self, dec: dict) -> tuple:
        """
        Formats a concise, localized single-line active AI engine status from a
        resolved hardware decision dict.
        Returns (text, icon_name, icon_color, text_color).
        """
        if not isinstance(dec, dict):
            return ("", "info", "#9aa0a6", "#9aa0a6")
        rc = str(dec.get("reason_code") or "").strip().lower()
        gpu = str(dec.get("gpu_name") or "").strip() or "GPU"
        drv = str(dec.get("driver_version") or "").strip() or "?"
        vram_val = float(dec.get("vram_gb") or 0.0)
        vram_s = f"{vram_val:.1f}" if vram_val > 0 else "?"

        if rc == "cuda_active":
            txt = self.txt("hw_status_cuda_active", "Active engine: {gpu} (NVIDIA CUDA)").format(gpu=gpu)
            return (txt, "check", "#4caf50", "#6fcf77")
        if rc == "vulkan_active":
            txt = self.txt("hw_status_vulkan_active", "Active engine: {gpu} (Vulkan GPU)").format(gpu=gpu)
            return (txt, "check", "#4caf50", "#6fcf77")
        if rc == "mlx_active":
            txt = self.txt("hw_status_mlx_active", "Active engine: {gpu} (Apple Silicon MLX)").format(gpu=gpu)
            return (txt, "check", "#4caf50", "#6fcf77")
        if rc == "mlx_cpu_active":
            txt = self.txt("hw_status_mlx_cpu_active", "Active engine: CPU (Apple Silicon MLX CPU)")
            return (txt, "info", "#9aa0a6", "#b8bdc2")
        if rc == "manual_cpu":
            txt = self.txt("hw_status_manual_cpu", "Active engine: CPU (selected manually)")
            return (txt, "info", "#9aa0a6", "#b8bdc2")
        if rc == "nvidia_driver_too_old":
            txt = self.txt(
                "hw_status_nvidia_driver_old",
                "Active engine: CPU - NVIDIA driver {driver} is below required 525+",
            ).format(driver=drv)
            return (txt, "warning", "#f5b041", "#e8c78a")
        if rc == "nvidia_cuda_init_failed":
            txt = self.txt(
                "hw_status_nvidia_cuda_failed",
                "Active engine: CPU - NVIDIA CUDA libraries unavailable",
            )
            return (txt, "warning", "#f5b041", "#e8c78a")
        if rc == "vulkan_igpu_or_legacy":
            txt = self.txt(
                "hw_status_vulkan_igpu",
                "Active engine: CPU - integrated/legacy GPU ({gpu})",
            ).format(gpu=gpu)
            return (txt, "info", "#f5b041", "#e8c78a")
        if rc == "vulkan_low_vram":
            txt = self.txt(
                "hw_status_vulkan_low_vram",
                "Active engine: CPU - GPU ({gpu}) has {vram} GB VRAM (< 6 GB required)",
            ).format(gpu=gpu, vram=vram_s)
            return (txt, "warning", "#f5b041", "#e8c78a")
        if rc == "vulkan_runtime_missing":
            txt = self.txt(
                "hw_status_vulkan_runtime_missing",
                "Active engine: CPU - Vulkan runtime missing for {gpu}",
            ).format(gpu=gpu)
            return (txt, "warning", "#f5b041", "#e8c78a")
        if rc == "intel_mac_cpu":
            txt = self.txt("hw_status_intel_mac", "Active engine: CPU (Intel Mac)")
            return (txt, "info", "#9aa0a6", "#b8bdc2")
        if rc == "rosetta_cpu":
            txt = self.txt("hw_status_rosetta", "Active engine: CPU (macOS Rosetta 2 mode)")
            return (txt, "warning", "#f5b041", "#e8c78a")
        if rc == "mlx_unavailable":
            txt = self.txt("hw_status_mlx_unavailable", "Active engine: CPU - Apple Silicon MLX runtime unavailable")
            return (txt, "warning", "#f5b041", "#e8c78a")
        txt = self.txt("hw_status_no_gpu", "Active engine: CPU - no supported discrete GPU detected")
        return (txt, "info", "#9aa0a6", "#b8bdc2")

    _MODEL_APPROX_DOWNLOAD_SIZES = {
        "large-v3": "3.1 GB",
        "large-v3-turbo": "1.6 GB",
        "medium": "1.5 GB",
        "small": "500 MB",
        "base": "150 MB",
        "tiny": "80 MB",
    }

    def _apply_compute_type_opacity(self, applicable: bool):
        """Decision 4A: Dim and disable Compute Type when active backend does not use CTranslate2 (MLX/Vulkan)."""
        self._apply_rows_dim_opacity(
            [("_row_ai_compute", None, "dropdown_compute", "disable")],
            1.0 if applicable else 0.35,
        )

    def _update_hw_status_row(self, dec: dict = None):
        """Updates the single-line active AI hardware status indicator and Compute Type applicability."""
        wrap = getattr(self, "_hw_status_wrap", None)
        lbl_icon = getattr(self, "_lbl_hw_status_icon", None)
        lbl_text = getattr(self, "_lbl_hw_status_text", None)
        if dec is None:
            if wrap is not None:
                wrap.setVisible(False)
            return
        if wrap is not None and lbl_icon is not None and lbl_text is not None:
            txt, ico, ico_col, txt_col = self._format_hw_status_from_decision(dec)
            if txt:
                lbl_icon.setPixmap(get_vector_pixmap(ico, config.S(14), ico_col))
                lbl_text.setText(txt)
                lbl_text.setStyleSheet(
                    f"color: {txt_col}; font-size: {config.FS_PX(8.8)}px; font-weight: 600; background: transparent; border: none;"
                )
                wrap.setVisible(True)
            else:
                wrap.setVisible(False)
        self._apply_compute_type_opacity(bool(dec.get("compute_type_applicable", True)))

    def _update_vcpp_warning_banner(self):
        """Decision 3A: Show subtle VC++/ONNX warning banner on Windows only when VC++ < 14.40 or ONNX fallback active."""
        wrap = getattr(self, "_vcpp_warning_wrap", None)
        if wrap is None:
            return
        show_vcpp = False
        try:
            from engine.hardware import check_windows_vcpp_status
            vcpp_st = check_windows_vcpp_status()
            if not vcpp_st.get("ok", True):
                show_vcpp = True
        except Exception:
            pass
        if not show_vcpp:
            try:
                from engine import asr_v2
                cached_ort = getattr(asr_v2, "_ORT_HEALTH_CACHE", None)
                if isinstance(cached_ort, tuple) and cached_ort and cached_ort[0] is False:
                    if getattr(asr_v2, "_ORT_VCPP_ISSUE_FLAG", False):
                        show_vcpp = True
            except Exception:
                pass
        wrap.setVisible(show_vcpp)

    def _update_cpu_warning_banner(self, device_text=None):
        """Shows CPU-only warning banner, active hardware status row, and VC++ banner."""
        wrap = getattr(self, "_cpu_warning_wrap", None)
        raw = str(
            device_text
            if device_text is not None
            else (self.dropdown_device.text() if hasattr(self, "dropdown_device") else "Auto")
        ).strip().lower()
        cache = getattr(self, "_cached_ai_backend_by_device", None)
        if not isinstance(cache, dict):
            cache = {}
            self._cached_ai_backend_by_device = cache
        dec_cache = getattr(self, "_cached_ai_decision_by_device", None)
        if not isinstance(dec_cache, dict):
            dec_cache = {}
            self._cached_ai_decision_by_device = dec_cache

        show_warn = False
        active_dec = None
        if raw == "cpu":
            dev_key = "cpu"
            if dev_key in dec_cache:
                active_dec = dec_cache[dev_key]
                bk = str(active_dec.get("backend") or "cpu_fw").lower()
                cache[dev_key] = bk
            else:
                mlx_fn = getattr(self.engine, "mlx_available", None)
                has_fw_fn = getattr(self.engine, "_has_faster_whisper", None)
                is_mlx_only = False
                try:
                    is_mlx_only = bool(callable(mlx_fn) and mlx_fn() and (not callable(has_fw_fn) or not has_fw_fn()))
                except Exception:
                    is_mlx_only = False
                if is_mlx_only:
                    bk = "mlx_cpu"
                    active_dec = {"backend": "mlx_cpu", "device_mode": "CPU", "reason_code": "mlx_cpu_active", "compute_type_applicable": False}
                else:
                    bk = "cpu_fw"
                    active_dec = {"backend": "cpu_fw", "device_mode": "CPU", "reason_code": "manual_cpu", "compute_type_applicable": True}
                cache[dev_key] = bk
                dec_cache[dev_key] = active_dec
            show_warn = True
        else:
            dev_key = raw or "auto"
            if dev_key in cache:
                bk = str(cache[dev_key] or "").lower()
                active_dec = dec_cache.get(dev_key)
                show_warn = bk in ("cpu_fw", "wcpp_cpu", "mlx_cpu")
            else:
                cached_dec_fn = getattr(self.engine, "get_cached_hardware_decision", None)
                cached_dec = cached_dec_fn(dev_key) if callable(cached_dec_fn) else None
                cached_fn = getattr(self.engine, "get_cached_transcription_backend", None)
                cached_res = cached_fn(dev_key) if callable(cached_fn) else None
                if isinstance(cached_dec, dict) and cached_dec.get("backend"):
                    bk = str(cached_dec.get("backend") or "").lower()
                    mode = str(cached_dec.get("device_mode") or "").upper()
                    cache[dev_key] = bk
                    dec_cache[dev_key] = dict(cached_dec)
                    active_dec = dict(cached_dec)
                    if mode == "CPU" or bk in ("cpu_fw", "wcpp_cpu", "mlx_cpu"):
                        show_warn = True
                elif isinstance(cached_res, (tuple, list)) and len(cached_res) >= 2:
                    bk, mode = str(cached_res[0] or "").lower(), str(cached_res[1] or "").upper()
                    if bk:
                        cache[dev_key] = bk
                    if mode == "CPU" or bk in ("cpu_fw", "wcpp_cpu", "mlx_cpu"):
                        show_warn = True
                else:
                    resolve_fn = getattr(self.engine, "resolve_transcription_backend", None)
                    resolve_dec_fn = getattr(self.engine, "resolve_hardware_decision", None)
                    is_real_audio_engine = type(self.engine).__name__ == "AudioEngine" and not hasattr(resolve_fn, "assert_called")
                    if callable(resolve_fn) and not is_real_audio_engine:
                        try:
                            if callable(resolve_dec_fn) and not hasattr(resolve_fn, "assert_called"):
                                dec = resolve_dec_fn(dev_key)
                                if isinstance(dec, dict) and dec.get("backend"):
                                    bk = str(dec.get("backend") or "").lower()
                                    mode = str(dec.get("device_mode") or "").upper()
                                    cache[dev_key] = bk
                                    dec_cache[dev_key] = dict(dec)
                                    active_dec = dict(dec)
                                    if mode == "CPU" or bk in ("cpu_fw", "wcpp_cpu", "mlx_cpu"):
                                        show_warn = True
                            if active_dec is None:
                                res = resolve_fn(dev_key)
                                if isinstance(res, (tuple, list)) and len(res) >= 2:
                                    bk, mode = str(res[0] or "").lower(), str(res[1] or "").upper()
                                    if bk:
                                        cache[dev_key] = bk
                                    if mode == "CPU" or bk in ("cpu_fw", "wcpp_cpu", "mlx_cpu"):
                                        show_warn = True
                        except Exception:
                            pass
                    elif callable(resolve_fn):
                        # Never block GUI thread with NVIDIA/CUDA/Vulkan subprocess probes; resolve in QThread
                        self._start_async_ai_backend_probe(dev_key)
        if wrap is not None:
            wrap.setVisible(show_warn)
        self._update_hw_status_row(active_dec)
        self._update_vcpp_warning_banner()

    def _start_async_ai_backend_probe(self, dev_key: str):
        """Resolves ASR backend off the GUI thread when cold-opening Settings -> AI Engine."""
        key = str(dev_key or "auto").strip().lower() or "auto"
        if getattr(self, "_ai_probe_inflight_key", None) == key:
            return
        self._ai_probe_inflight_key = key
        from PySide6.QtCore import QThread

        eng = self.engine

        class _AiProbeWorker(QThread):
            done = Signal(str, str, str, object)

            def run(self):
                bk, mode = "cpu_fw", "CPU"
                dec_obj = None
                try:
                    prewarm_fn = getattr(eng, "prewarm_backend_cache", None)
                    res = prewarm_fn(key) if callable(prewarm_fn) else eng.resolve_transcription_backend(key)
                    if isinstance(res, (tuple, list)) and len(res) >= 2:
                        bk = str(res[0] or "cpu_fw").lower()
                        mode = str(res[1] or "CPU").upper()
                    get_dec_fn = getattr(eng, "get_cached_hardware_decision", None)
                    if callable(get_dec_fn):
                        dec_obj = get_dec_fn(key)
                except Exception:
                    pass
                self.done.emit(key, bk, mode, dec_obj)

        w = _AiProbeWorker(self)
        self._ai_probe_thread = w

        def _on_probe_done(k, bk, mode, dec_obj):
            if not _is_valid_qobj(self):
                return
            self._ai_probe_inflight_key = None
            cache = getattr(self, "_cached_ai_backend_by_device", None)
            if not isinstance(cache, dict):
                cache = {}
                self._cached_ai_backend_by_device = cache
            cache[k] = bk
            dec_cache = getattr(self, "_cached_ai_decision_by_device", None)
            if not isinstance(dec_cache, dict):
                dec_cache = {}
                self._cached_ai_decision_by_device = dec_cache
            if isinstance(dec_obj, dict):
                dec_cache[k] = dict(dec_obj)
            try:
                cur_dev = (self.dropdown_device.text() if hasattr(self, "dropdown_device") else "Auto").strip().lower() or "auto"
                if cur_dev == k:
                    wrap = getattr(self, "_cpu_warning_wrap", None)
                    if wrap is not None:
                        wrap.setVisible(mode == "CPU" or bk in ("cpu_fw", "wcpp_cpu", "mlx_cpu"))
                    self._update_hw_status_row(dec_cache.get(k))
                    self._update_vcpp_warning_banner()
                    self._update_model_status_label(device_text=cur_dev)
                    if hasattr(self, "_sync_multilingual_fallback_visibility"):
                        self._sync_multilingual_fallback_visibility(device_text=cur_dev)
                    mw = self._get_main_window()
                    if mw is not None and hasattr(mw, "_sync_multilingual_ui"):
                        try:
                            mw._sync_multilingual_ui(animated=False)
                        except Exception:
                            pass
            except RuntimeError:
                pass

        w.done.connect(_on_probe_done)
        w.finished.connect(w.deleteLater)
        w.start(QThread.Priority.LowPriority)

    def _update_model_status_label(self, model_key=None, device_text=None):
        """
        Pure filesystem (zero-subprocess) local cache check for the selected Whisper model
        on AI Engine tab, showing localized downloaded vs internet-required (~X GB) badge.
        """
        lbl_icon = getattr(self, "_lbl_model_status_icon", None)
        lbl_text = getattr(self, "_lbl_model_status_text", None)
        wrap = getattr(self, "_model_status_wrap", None)
        if lbl_icon is None or lbl_text is None:
            return

        if model_key is not None:
            norm_key = self._normalize_model_key(model_key)
        elif hasattr(self, "dropdown_model") and self.dropdown_model is not None:
            prop_key = self.dropdown_model.property("model_key")
            norm_key = self._normalize_model_key(prop_key or self.dropdown_model.text())
        else:
            norm_key = "large-v3"

        raw_dev = str(
            device_text
            if device_text is not None
            else (self.dropdown_device.text() if hasattr(self, "dropdown_device") else "Auto")
        ).strip().lower() or "auto"

        cache = getattr(self, "_cached_ai_backend_by_device", {})
        bk = cache.get(raw_dev) if isinstance(cache, dict) else None
        if not bk:
            if raw_dev == "cpu":
                bk = "cpu_fw"
            else:
                mlx_fn = getattr(self.engine, "mlx_available", None)
                try:
                    bk = "mlx" if (callable(mlx_fn) and mlx_fn()) else "cpu_fw"
                except Exception:
                    bk = "cpu_fw"
        use_mlx = bk in ("mlx", "mlx_cpu")

        exists_local = False
        check_fn = getattr(self.engine, "check_model_exists", None)
        if callable(check_fn):
            try:
                exists_local = bool(check_fn(norm_key, use_mlx=use_mlx, backend=bk))
            except Exception:
                exists_local = False

        if exists_local:
            lbl_icon.setPixmap(get_vector_pixmap("check", config.S(14), "#4caf50"))
            lbl_text.setText(self.txt("status_model_downloaded_local", "Downloaded locally"))
            lbl_text.setStyleSheet(
                f"color: #6fcf77; font-size: {config.FS_PX(8.8)}px; font-weight: 600; background: transparent; border: none;"
            )
        else:
            size_str = self._MODEL_APPROX_DOWNLOAD_SIZES.get(norm_key, "3.1 GB")
            lbl_icon.setPixmap(get_vector_pixmap("warning", config.S(14), "#f5b041"))
            tpl = self.txt(
                "status_model_needs_download",
                "Requires internet connection to download on next analysis (~{size})",
            )
            lbl_text.setText(tpl.format(size=size_str))
            lbl_text.setStyleSheet(
                f"color: #e8c78a; font-size: {config.FS_PX(8.8)}px; background: transparent; border: none;"
            )

        if wrap is not None:
            wrap.setProperty("model_downloaded", exists_local)
            wrap.setProperty("model_key", norm_key)

    def _sync_multilingual_fallback_visibility(self, prefs=None, device_text=None):
        """Shows Fallback language row + its divider ONLY when Multilingual mode is active and supported."""
        row = getattr(self, "_multilingual_fallback_row", None)
        if row is None or not _is_valid_qobj(row):
            return
        divider = getattr(self, "_multilingual_fallback_divider", None)
        cur_prefs = prefs if isinstance(prefs, dict) else (self.engine.load_preferences() or {})
        if isinstance(prefs, dict) and "lang" in prefs:
            raw_lang_val = prefs.get("lang", "")
        else:
            raw_lang_val = (self.engine.load_preferences() or {}).get("lang", "")
        lang_is_ml = str(raw_lang_val or "").strip().lower() == "multilingual"
        dev_str = (
            device_text
            if device_text is not None
            else (self.dropdown_device.text() if hasattr(self, "dropdown_device") and self.dropdown_device is not None else cur_prefs.get("device", "auto"))
        )
        supported = False
        sup_fn = getattr(self.engine, "get_multilingual_support_status", None)
        if callable(sup_fn):
            try:
                res = sup_fn(raw_device=dev_str)
                if isinstance(res, (tuple, list)) and len(res) >= 1:
                    supported = bool(res[0])
            except TypeError:
                try:
                    res = sup_fn()
                    if isinstance(res, (tuple, list)) and len(res) >= 1:
                        supported = bool(res[0]) and str(dev_str or "").strip().lower() != "cpu"
                except Exception:
                    supported = False
            except Exception:
                supported = False
        else:
            supported = str(dev_str or "").strip().lower() != "cpu"

        visible = bool(lang_is_ml and supported)
        row._is_conditionally_hidden = not visible
        row.setVisible(visible)
        if divider is not None and _is_valid_qobj(divider):
            divider.setVisible(visible)

    def _build_page_ai_engine(self, prefs):
        self._current_building_page_idx = self.TAB_AI_ENGINE
        page_ai = QWidget()
        scope_transparent(page_ai, border_none=False)
        l_ai = QVBoxLayout(page_ai)
        l_ai.setContentsMargins(config.S(24), config.S(20), config.S(24), config.S(24))
        l_ai.setSpacing(config.S(12))

        l_ai.addWidget(SettingsPageHeader(self.txt("tab_ai_engine"), self.txt("hdr_ai_engine_sub"), parent=page_ai))

        # Card 1: Whisper Model & Hardware (Basic + Advanced for Model/Hardware; Compute Type Advanced)
        l_ai.addWidget(SettingsSectionLabel(self.txt("sec_ai_hardware"), page_ai))
        card_hw = SettingsCard(parent=page_ai)

        self._model_manually_selected = bool(prefs.get('model_manually_selected', False))
        recommended_model = 'large-v3'
        try:
            rec_fn = getattr(self.engine, 'get_recommended_whisper_model', None)
            if callable(rec_fn):
                rec_val = rec_fn()
                if isinstance(rec_val, str) and rec_val.strip():
                    recommended_model = self._normalize_model_key(rec_val)
        except Exception:
            recommended_model = 'large-v3'

        _model_specs = [
            ("large-v3", "opt_model_large_v3", "Large v3 (Recommended)"),
            ("large-v3-turbo", "opt_model_turbo", "Large v3 Turbo (Faster)"),
            ("medium", "opt_model_medium", "Medium (Balanced)"),
            ("small", "opt_model_small", "Small (Fast CPU)"),
            ("base", "opt_model_base", "Base (Draft only)"),
            ("tiny", "opt_model_tiny", "Tiny (Test only)"),
        ]
        _model_labels = [self.txt(ik, fb) for _mk, ik, fb in _model_specs]
        self.dropdown_model = CustomDropdown(_model_labels, parent=card_hw)
        self.dropdown_model.setFixedHeight(config.S(30))
        if self._model_manually_selected:
            saved_model_key = self._normalize_model_key(prefs.get('model', recommended_model))
        else:
            saved_model_key = recommended_model
        self.dropdown_model.setProperty("model_key", saved_model_key)
        self.dropdown_model.setText(self._model_display_text(saved_model_key))
        if (
            not self._model_manually_selected
            and hasattr(self, '_initial_state')
            and isinstance(self._initial_state, dict)
        ):
            self._initial_state['model'] = saved_model_key
            self._initial_state['model_manually_selected'] = False

        def _on_model_dropdown_changed(val_txt: str):
            self._model_manually_selected = True
            norm = self._normalize_model_key(val_txt)
            self.dropdown_model.setProperty("model_key", norm)
            self._update_model_status_label(model_key=norm)

        def _revert_model(def_key: str):
            self._model_manually_selected = False
            norm = self._normalize_model_key(def_key)
            self.dropdown_model.setProperty("model_key", norm)
            self.dropdown_model.setText(self._model_display_text(norm))
            self._update_model_status_label(model_key=norm)

        self.dropdown_model.valueChanged.connect(_on_model_dropdown_changed)
        self._add_card_row(
            card_hw, "lbl_ai_model", self.dropdown_model, recommended_model, _revert_model,
            info_key="tt_ai_model", is_advanced=False, add_divider_above=False,
            section_key="sec_ai_hardware", tab_key="tab_ai_engine",
            options_keys=[ik for _mk, ik, _fb in _model_specs],
            keywords_en="whisper model large-v3 turbo medium small base tiny accuracy speed",
        )

        # S6A: Local model availability badge (zero-subprocess filesystem check)
        self._model_status_wrap = QWidget(card_hw)
        self._model_status_wrap.setObjectName("ModelStatusWrap")
        scope_transparent(self._model_status_wrap)
        ms_l = QHBoxLayout(self._model_status_wrap)
        ms_l.setContentsMargins(config.S(16), config.S(0), config.S(16), config.S(4))
        ms_l.setSpacing(config.S(7))

        self._lbl_model_status_icon = QLabel(self._model_status_wrap)
        self._lbl_model_status_icon.setFixedSize(config.S(15), config.S(15))
        self._lbl_model_status_icon.setAlignment(Qt.AlignCenter)
        self._lbl_model_status_icon.setStyleSheet("background: transparent; border: none;")
        ms_l.addWidget(self._lbl_model_status_icon, 0, Qt.AlignVCenter)

        self._lbl_model_status_text = QLabel("", self._model_status_wrap)
        self._lbl_model_status_text.setWordWrap(True)
        self._lbl_model_status_text.setStyleSheet(
            f"color: #9aa0a6; font-size: {config.FS_PX(8.8)}px; background: transparent; border: none;"
        )
        ms_l.addWidget(self._lbl_model_status_text, 1)
        card_hw._lay.addWidget(self._model_status_wrap)

        # Plain-language note explaining why Large v3 is default and when to pick lighter models
        note_wrap = QWidget(card_hw)
        scope_transparent(note_wrap)
        note_l = QVBoxLayout(note_wrap)
        note_l.setContentsMargins(config.S(16), config.S(2), config.S(16), config.S(10))
        lbl_model_guide = QLabel(
            self.txt(
                "note_ai_model_guide",
                "Large v3 is recommended for crisp word cuts and pause edges. Lighter models save disk space and run faster on CPU-only PCs, with lower accuracy on quiet or rapid speech.",
            ),
            note_wrap,
        )
        lbl_model_guide.setWordWrap(True)
        lbl_model_guide.setStyleSheet(
            f"color: #9aa0a6; font-size: {config.FS_PX(8.5)}px; background: transparent;"
        )
        note_l.addWidget(lbl_model_guide)
        card_hw._lay.addWidget(note_wrap)

        _device_items = ["Auto", "CPU", "GPU"]
        self.dropdown_device = CustomDropdown(_device_items, parent=card_hw)
        self.dropdown_device.setFixedHeight(config.S(30))
        saved_device = prefs.get('device', 'auto').upper()
        if saved_device == 'AUTO':
            saved_device = 'Auto'
        self.dropdown_device.setText(saved_device if saved_device in _device_items else 'Auto')

        def _revert_device(val_str: str):
            self.dropdown_device.setValue(val_str)
            self._update_cpu_warning_banner(val_str)
            self._update_model_status_label(device_text=val_str)
            if hasattr(self, "_sync_multilingual_fallback_visibility"):
                self._sync_multilingual_fallback_visibility(device_text=val_str)

        self._add_card_row(
            card_hw, "lbl_device", self.dropdown_device, 'Auto', _revert_device,
            info_key="tt_ai_device", is_advanced=False, add_divider_above=True,
            section_key="sec_ai_hardware", tab_key="tab_ai_engine",
            options_static=_device_items, keywords_en="device cpu gpu cuda vulkan mlx hardware",
        )

        # Point 6 (Decision 2A): Single-line active AI hardware status (vector SVG, zero emojis)
        self._hw_status_wrap = QWidget(card_hw)
        scope_transparent(self._hw_status_wrap)
        hw_st_l = QHBoxLayout(self._hw_status_wrap)
        hw_st_l.setContentsMargins(config.S(16), 0, config.S(16), config.S(8))
        hw_st_l.setSpacing(config.S(7))

        self._lbl_hw_status_icon = QLabel(self._hw_status_wrap)
        self._lbl_hw_status_icon.setFixedSize(config.S(14), config.S(14))
        self._lbl_hw_status_icon.setAlignment(Qt.AlignCenter)
        self._lbl_hw_status_icon.setStyleSheet("background: transparent; border: none;")
        hw_st_l.addWidget(self._lbl_hw_status_icon, 0, Qt.AlignVCenter)

        self._lbl_hw_status_text = QLabel("", self._hw_status_wrap)
        self._lbl_hw_status_text.setWordWrap(True)
        self._lbl_hw_status_text.setStyleSheet(
            f"color: #b8bdc2; font-size: {config.FS_PX(8.8)}px; font-weight: 600; background: transparent; border: none;"
        )
        hw_st_l.addWidget(self._lbl_hw_status_text, 1)
        self._hw_status_wrap.setVisible(False)
        card_hw._lay.addWidget(self._hw_status_wrap)

        # S2B: Subtle CPU-only warning banner (vector SVG icon, zero emojis, ASCII '-' only).
        # Shown when Device is set to CPU or Auto resolves to CPU (no supported discrete GPU / Apple Silicon).
        self._cpu_warning_wrap = QWidget(card_hw)
        scope_transparent(self._cpu_warning_wrap)
        cpu_wrap_l = QVBoxLayout(self._cpu_warning_wrap)
        cpu_wrap_l.setContentsMargins(config.S(16), config.S(2), config.S(16), config.S(12))
        cpu_wrap_l.setSpacing(0)

        self._cpu_warning_banner = QFrame(self._cpu_warning_wrap)
        self._cpu_warning_banner.setObjectName("CpuWarningBanner")
        self._cpu_warning_banner.setStyleSheet(
            f"#CpuWarningBanner {{"
            f"  background-color: rgba(245, 176, 65, 0.10);"
            f"  border: 1px solid rgba(245, 176, 65, 0.32);"
            f"  border-radius: {config.S(6)}px;"
            f"}}"
        )
        banner_l = QHBoxLayout(self._cpu_warning_banner)
        banner_l.setContentsMargins(config.S(12), config.S(9), config.S(12), config.S(9))
        banner_l.setSpacing(config.S(10))

        self._lbl_cpu_warning_icon = QLabel(self._cpu_warning_banner)
        self._lbl_cpu_warning_icon.setPixmap(get_vector_pixmap("warning", config.S(16), "#f5b041"))
        self._lbl_cpu_warning_icon.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self._lbl_cpu_warning_icon.setStyleSheet("background: transparent; border: none;")
        self._lbl_cpu_warning_icon.setFixedWidth(config.S(18))
        banner_l.addWidget(self._lbl_cpu_warning_icon, 0, Qt.AlignTop)

        self._lbl_cpu_warning_text = QLabel(
            self.txt(
                "banner_ai_cpu_only_warning",
                "CPU mode keeps full Large v3 accuracy, but transcription is significantly slower and not recommended for long recordings. For faster processing on CPU, you can manually pick a lighter model above (e.g. Small or Medium).",
            ),
            self._cpu_warning_banner,
        )
        self._lbl_cpu_warning_text.setWordWrap(True)
        self._lbl_cpu_warning_text.setStyleSheet(
            f"color: #e8c78a; font-size: {config.FS_PX(8.8)}px; background: transparent; border: none;"
        )
        banner_l.addWidget(self._lbl_cpu_warning_text, 1)

        cpu_wrap_l.addWidget(self._cpu_warning_banner)
        card_hw._lay.addWidget(self._cpu_warning_wrap)

        # Point 6 (Decision 3A): Subtle Windows VC++ / ONNX fallback warning banner (hidden when healthy)
        self._vcpp_warning_wrap = QWidget(card_hw)
        scope_transparent(self._vcpp_warning_wrap)
        vcpp_wrap_l = QVBoxLayout(self._vcpp_warning_wrap)
        vcpp_wrap_l.setContentsMargins(config.S(16), config.S(2), config.S(16), config.S(12))
        vcpp_wrap_l.setSpacing(0)

        self._vcpp_warning_banner = QFrame(self._vcpp_warning_wrap)
        self._vcpp_warning_banner.setObjectName("VcppWarningBanner")
        self._vcpp_warning_banner.setStyleSheet(
            f"#VcppWarningBanner {{"
            f"  background-color: rgba(245, 176, 65, 0.10);"
            f"  border: 1px solid rgba(245, 176, 65, 0.32);"
            f"  border-radius: {config.S(6)}px;"
            f"}}"
        )
        vcpp_l = QHBoxLayout(self._vcpp_warning_banner)
        vcpp_l.setContentsMargins(config.S(12), config.S(9), config.S(12), config.S(9))
        vcpp_l.setSpacing(config.S(10))

        self._lbl_vcpp_warning_icon = QLabel(self._vcpp_warning_banner)
        self._lbl_vcpp_warning_icon.setPixmap(get_vector_pixmap("warning", config.S(16), "#f5b041"))
        self._lbl_vcpp_warning_icon.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self._lbl_vcpp_warning_icon.setStyleSheet("background: transparent; border: none;")
        self._lbl_vcpp_warning_icon.setFixedWidth(config.S(18))
        vcpp_l.addWidget(self._lbl_vcpp_warning_icon, 0, Qt.AlignTop)

        self._lbl_vcpp_warning_text = QLabel(
            self.txt(
                "banner_ai_vcpp_warning",
                "Microsoft Visual C++ 2015-2022 Redistributable (x64) is missing or outdated. Transcription works safely in fallback mode, but millisecond word alignment is disabled. Install or update VC++ 2015-2022 from Microsoft to restore full cut accuracy.",
            ),
            self._vcpp_warning_banner,
        )
        self._lbl_vcpp_warning_text.setWordWrap(True)
        self._lbl_vcpp_warning_text.setStyleSheet(
            f"color: #e8c78a; font-size: {config.FS_PX(8.8)}px; background: transparent; border: none;"
        )
        vcpp_l.addWidget(self._lbl_vcpp_warning_text, 1)

        vcpp_wrap_l.addWidget(self._vcpp_warning_banner)
        self._vcpp_warning_wrap.setVisible(False)
        card_hw._lay.addWidget(self._vcpp_warning_wrap)

        def _on_device_changed(val_str: str):
            self._update_cpu_warning_banner(val_str)
            self._update_model_status_label(device_text=val_str)
            if hasattr(self, "_sync_multilingual_fallback_visibility"):
                self._sync_multilingual_fallback_visibility(device_text=val_str)

        self.dropdown_device.valueChanged.connect(_on_device_changed)

        _compute_items = ["Auto", "float16", "int8", "float32", "int8_float16", "int8_float32"]
        self.dropdown_compute = CustomDropdown(_compute_items, parent=card_hw)
        self.dropdown_compute.setFixedHeight(config.S(30))
        saved_compute = prefs.get('ai_compute_type', 'Auto')
        self.dropdown_compute.setText(saved_compute if saved_compute in _compute_items else 'Auto')
        self._row_ai_compute = self._add_card_row(
            card_hw, "lbl_compute_type", self.dropdown_compute, 'Auto', self.dropdown_compute.setValue,
            info_key="tt_ai_compute_type", is_advanced=True,
            section_key="sec_ai_hardware", tab_key="tab_ai_engine",
            options_static=_compute_items, keywords_en="compute type precision float16 int8 float32",
        )

        self._update_cpu_warning_banner(self.dropdown_device.text())
        self._update_model_status_label(
            model_key=saved_model_key,
            device_text=self.dropdown_device.text(),
        )

        # Multilingual fallback language (Basic + Advanced)
        from engine.language_id import resolve_default_fallback_language
        _fb_lang_names = list(config.SUPPORTED_LANGUAGES.values())
        self.dropdown_multilingual_fallback = SearchableDropdown(_fb_lang_names, parent=card_hw)
        self.dropdown_multilingual_fallback.setFixedHeight(config.S(30))
        self._multilingual_fallback_manual = bool(prefs.get("multilingual_fallback_manual", False))
        _ui_fb_code = resolve_default_fallback_language(
            {"gui_lang": prefs.get("gui_lang", "en"), "multilingual_fallback_manual": False}
        )
        _ui_fb_label = config.SUPPORTED_LANGUAGES.get(_ui_fb_code, "English")
        _eff_fb_code = resolve_default_fallback_language(prefs)
        _eff_fb_label = config.SUPPORTED_LANGUAGES.get(_eff_fb_code, _ui_fb_label)
        self.dropdown_multilingual_fallback.setText(_eff_fb_label)
        self.dropdown_multilingual_fallback.setProperty(
            "fallback_lang_code", _eff_fb_code if self._multilingual_fallback_manual else ""
        )

        def _on_multilingual_fallback_changed(val_txt: str):
            val_low = str(val_txt or "").strip().lower()
            fb_iso = next(
                (k for k, v in config.SUPPORTED_LANGUAGES.items() if str(v).strip().lower() == val_low or str(k).strip().lower() == val_low),
                "",
            )
            if fb_iso:
                self._multilingual_fallback_manual = True
                self.dropdown_multilingual_fallback.setProperty("fallback_lang_code", fb_iso)

        def _revert_multilingual_fallback(_def_val: str):
            self._multilingual_fallback_manual = False
            cur_p = self.engine.load_preferences() or {}
            def_code = resolve_default_fallback_language(
                {"gui_lang": cur_p.get("gui_lang", "en"), "multilingual_fallback_manual": False}
            )
            def_lbl = config.SUPPORTED_LANGUAGES.get(def_code, "English")
            self.dropdown_multilingual_fallback.setProperty("fallback_lang_code", "")
            self.dropdown_multilingual_fallback.blockSignals(True)
            self.dropdown_multilingual_fallback.setText(def_lbl)
            self.dropdown_multilingual_fallback.blockSignals(False)

        self.dropdown_multilingual_fallback.valueChanged.connect(_on_multilingual_fallback_changed)
        self._multilingual_fallback_row = self._add_card_row(
            card_hw,
            "lbl_multilingual_fallback",
            self.dropdown_multilingual_fallback,
            _ui_fb_label,
            _revert_multilingual_fallback,
            info_key="tt_multilingual_fallback",
            is_advanced=False,
            add_divider_above=True,
            section_key="sec_ai_hardware",
            tab_key="tab_ai_engine",
            keywords_en="multilingual fallback language detection experimental",
        )
        self._multilingual_fallback_divider = getattr(self._multilingual_fallback_row, "_divider_widget", None)
        self._sync_multilingual_fallback_visibility(prefs=prefs, device_text=self.dropdown_device.text())

        l_ai.addWidget(card_hw)

        # Card 2: Audio Pre-Processing & Silence VAD (FFmpeg) - Advanced only
        l_ai.addSpacing(config.S(4))
        self._lbl_sec_audio = SettingsSectionLabel(self.txt("hdr_audio_preprocessing"), page_ai)
        l_ai.addWidget(self._lbl_sec_audio)
        self._card_ai_audio = SettingsCard(parent=page_ai)
        card_audio = self._card_ai_audio

        def_auto_thr = bool(config.DEFAULT_SETTINGS.get('silence_auto_threshold', True))
        self.tgl_silence_auto_thresh = ToggleSwitch(parent=card_audio)
        self.tgl_silence_auto_thresh.setChecked(bool(prefs.get('silence_auto_threshold', def_auto_thr)), animated=False)
        self._add_card_row(
            card_audio, "lbl_auto_silence_threshold", self.tgl_silence_auto_thresh, def_auto_thr,
            lambda v: self.tgl_silence_auto_thresh.setChecked(bool(v)),
            info_key="tt_auto_silence_threshold", is_advanced=True, add_divider_above=False,
            section_key="hdr_audio_preprocessing", tab_key="tab_ai_engine",
            keywords_en="auto silence threshold p10 p85 highpass hysteresis",
        )

        def_vad_guard = bool(config.DEFAULT_SETTINGS.get('silence_vad_guard', True))
        self.tgl_silence_vad_guard = ToggleSwitch(parent=card_audio)
        self.tgl_silence_vad_guard.setChecked(bool(prefs.get('silence_vad_guard', def_vad_guard)), animated=False)
        self._add_card_row(
            card_audio, "lbl_silence_vad_guard", self.tgl_silence_vad_guard, def_vad_guard,
            lambda v: self.tgl_silence_vad_guard.setChecked(bool(v)),
            info_key="tt_silence_vad_guard", is_advanced=True,
            section_key="hdr_audio_preprocessing", tab_key="tab_ai_engine",
            keywords_en="silence silero vad protect quiet speech whisper",
        )

        def_thresh = config.DEFAULT_SETTINGS.get('silence_threshold_db', -42.0)
        self.spin_silence_thresh = CustomNumberInput(float(prefs.get('silence_threshold_db', def_thresh)), -80.0, -10.0, step=1.0, decimals=1, parent=card_audio)
        self._row_silence_thresh = self._add_card_row(
            card_audio, "lbl_silence_threshold_db", self.spin_silence_thresh, def_thresh, self.spin_silence_thresh.setValue,
            info_key="tt_silence_threshold_db", is_advanced=True,
            section_key="hdr_audio_preprocessing", tab_key="tab_ai_engine",
            keywords_en="silence threshold db ffmpeg audio",
        )
        self.lbl_silence_thresh = self._row_silence_thresh._label_widget

        self._silence_thresh_anim = QVariantAnimation(self)
        self._silence_thresh_anim.setDuration(220)
        self._silence_thresh_anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._silence_thresh_anim.valueChanged.connect(self._apply_silence_thresh_opacity)
        self._curr_silence_thresh_op = 0.35 if self.tgl_silence_auto_thresh.isChecked() else 1.0

        self.tgl_silence_auto_thresh.toggled.connect(
            lambda auto_on: self._update_silence_thresh_availability(auto_on, animated=True)
        )
        self._update_silence_thresh_availability(self.tgl_silence_auto_thresh.isChecked(), animated=False)

        def_pad = config.DEFAULT_SETTINGS.get('ui_spin_pad', 0.1)
        self.spin_silence_pad = CustomNumberInput(float(prefs.get('ui_spin_pad', def_pad)), 0.0, 2.0, step=0.05, decimals=2, parent=card_audio)
        self._add_card_row(
            card_audio, "lbl_padding_s", self.spin_silence_pad, def_pad, self.spin_silence_pad.setValue,
            info_key="tt_silence_keep", is_advanced=True,
            section_key="hdr_audio_preprocessing", tab_key="tab_ai_engine",
            keywords_en="silence padding keep buffer seconds",
        )

        def_min_dur = config.DEFAULT_SETTINGS.get('silence_min_dur', 0.2)
        self.spin_silence_min_dur = CustomNumberInput(float(prefs.get('silence_min_dur', def_min_dur)), 0.05, 5.0, step=0.05, decimals=2, parent=card_audio)
        self._add_card_row(
            card_audio, "lbl_min_silence_dur", self.spin_silence_min_dur, def_min_dur, self.spin_silence_min_dur.setValue,
            info_key="tt_min_silence_dur", is_advanced=True,
            section_key="hdr_audio_preprocessing", tab_key="tab_ai_engine",
            keywords_en="min silence duration seconds",
        )

        l_ai.addWidget(card_audio)

        # Card 3: Whisper Decoding Parameters - Advanced only
        l_ai.addSpacing(config.S(4))
        self._lbl_sec_whisper = SettingsSectionLabel(self.txt("sec_ai_whisper"), page_ai)
        l_ai.addWidget(self._lbl_sec_whisper)
        self._card_ai_whisper = SettingsCard(parent=page_ai)
        card_wh = self._card_ai_whisper

        for adv_w in (self._lbl_sec_audio, card_audio, self._lbl_sec_whisper, card_wh):
            self._advanced_widgets.append(adv_w)
            if getattr(self, '_is_basic_mode', True):
                adv_w.setVisible(False)

        prompt_wrap = QWidget(card_wh)
        scope_transparent(prompt_wrap)
        pl_w = QVBoxLayout(prompt_wrap)
        pl_w.setContentsMargins(config.S(16), config.S(12), config.S(16), config.S(12))
        pl_w.setSpacing(config.S(6))

        lbl_prompt = QLabel(self.txt("lbl_initial_prompt"), prompt_wrap)
        lbl_prompt.setStyleSheet(f"color: #d8d8d8; font-size: {config.FS_PX(9.5)}px; background: transparent;")
        pl_w.addWidget(lbl_prompt)

        self.textedit_prompt = WrappingPlaceholderTextEdit()
        self.textedit_prompt.setMaximumHeight(config.S(78))
        saved_prompt = prefs.get('ai_initial_prompt', '').strip()
        auto_prompt = config.get_whisper_prompt_for_lang(prefs.get('lang', 'Auto'), gui_lang=prefs.get('gui_lang', 'en'))
        self.textedit_prompt.setPlaceholderText(auto_prompt)
        if saved_prompt and not config.is_default_whisper_prompt(saved_prompt):
            self.textedit_prompt.setPlainText(saved_prompt)
        else:
            self.textedit_prompt.setPlainText("")
        self.textedit_prompt.setStyleSheet(f"""
            QTextEdit {{
                background-color: {SETTINGS_INPUT_BG};
                color: #e0e0e0;
                border: 1px solid {SETTINGS_INPUT_BORDER};
                border-radius: {config.S(4)}px;
                padding: {config.S(6)}px {config.S(8)}px;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(9.5)}px;
            }}
        """)
        pl_w.addWidget(self.textedit_prompt)
        card_wh._lay.addWidget(prompt_wrap)

        self._register_search_entry(
            self.TAB_AI_ENGINE, prompt_wrap,
            title_key="lbl_initial_prompt", section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            is_advanced=True, keywords_en="whisper initial prompt verbatim fillers",
        )

        self.chk_vad_filter = ToggleSwitch(parent=card_wh)
        self.chk_vad_filter.setChecked(bool(prefs.get('ai_vad_filter', False)), animated=False)
        self._add_card_row(
            card_wh, "lbl_vad_filter", self.chk_vad_filter, False,
            lambda v: self.chk_vad_filter.setChecked(v, animated=True),
            info_key="tt_ai_vad_filter", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="vad voice activity detection silero",
        )

        self.chk_condition_prev = ToggleSwitch(parent=card_wh)
        self.chk_condition_prev.setChecked(bool(prefs.get('ai_condition_on_prev', False)), animated=False)
        self._add_card_row(
            card_wh, "lbl_condition_prev", self.chk_condition_prev, False,
            lambda v: self.chk_condition_prev.setChecked(v, animated=True),
            info_key="tt_ai_condition_prev", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="condition previous text context loop",
        )

        def_beam = config.DEFAULT_SETTINGS.get('ai_beam_size', 1)
        self.spin_beam_size = CustomNumberInput(int(prefs.get('ai_beam_size', def_beam)), 1, 10, step=1, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_beam_size", self.spin_beam_size, def_beam, self.spin_beam_size.setValue,
            info_key="tt_ai_beam_size", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="beam size search whisper",
        )

        def_temp = config.DEFAULT_SETTINGS.get('ai_temperature', 0.0)
        self.spin_temperature = CustomNumberInput(float(prefs.get('ai_temperature', def_temp)), 0.0, 1.0, step=0.1, decimals=2, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_temperature", self.spin_temperature, def_temp, self.spin_temperature.setValue,
            info_key="tt_ai_temperature", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="temperature sampling whisper",
        )

        def_logprob = config.DEFAULT_SETTINGS.get('ai_logprob_threshold', -0.8)
        self.spin_logprob = CustomNumberInput(float(prefs.get('ai_logprob_threshold', def_logprob)), -3.0, 0.0, step=0.1, decimals=2, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_logprob", self.spin_logprob, def_logprob, self.spin_logprob.setValue,
            info_key="tt_ai_logprob", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="logprob threshold whisper",
        )

        def_nospeech = config.DEFAULT_SETTINGS.get('ai_no_speech_threshold', 0.7)
        self.spin_no_speech = CustomNumberInput(float(prefs.get('ai_no_speech_threshold', def_nospeech)), 0.0, 1.0, step=0.1, decimals=2, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_no_speech", self.spin_no_speech, def_nospeech, self.spin_no_speech.setValue,
            info_key="tt_ai_no_speech", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="no speech threshold whisper",
        )

        def_patience = config.DEFAULT_SETTINGS.get('ai_patience', 1.0)
        self.spin_patience = CustomNumberInput(float(prefs.get('ai_patience', def_patience)), 0.0, 10.0, step=0.1, decimals=2, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_patience", self.spin_patience, def_patience, self.spin_patience.setValue,
            info_key="tt_ai_patience", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="patience beam search whisper",
        )

        def_comp = config.DEFAULT_SETTINGS.get('ai_compression_ratio_threshold', 2.4)
        self.spin_compression = CustomNumberInput(float(prefs.get('ai_compression_ratio_threshold', def_comp)), 0.0, 100.0, step=0.1, decimals=2, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_compression_ratio", self.spin_compression, def_comp, self.spin_compression.setValue,
            info_key="tt_ai_compression_ratio", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="compression ratio hallucination whisper",
        )

        def_no_rep = config.DEFAULT_SETTINGS.get('ai_no_repeat_ngram_size', 0)
        self.spin_no_repeat = CustomNumberInput(int(prefs.get('ai_no_repeat_ngram_size', def_no_rep)), 0, 100, step=1, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_no_repeat_ngram", self.spin_no_repeat, def_no_rep, self.spin_no_repeat.setValue,
            info_key="tt_ai_no_repeat_ngram", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="no repeat ngram whisper",
        )

        self.spin_length_penalty = CustomNumberInput(float(prefs.get('ai_length_penalty', 1.0)), 0.0, 10.0, step=0.1, decimals=2, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_length_penalty", self.spin_length_penalty, 1.0, self.spin_length_penalty.setValue,
            info_key="tt_ai_length_penalty", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="length penalty whisper",
        )

        self.spin_repetition_penalty = CustomNumberInput(float(prefs.get('ai_repetition_penalty', 1.0)), 1.0, 10.0, step=0.1, decimals=2, parent=card_wh)
        self._add_card_row(
            card_wh, "lbl_repetition_penalty", self.spin_repetition_penalty, 1.0, self.spin_repetition_penalty.setValue,
            info_key="tt_ai_repetition_penalty", is_advanced=True,
            section_key="sec_ai_whisper", tab_key="tab_ai_engine",
            keywords_en="repetition penalty whisper",
        )

        l_ai.addWidget(card_wh)
        l_ai.addStretch(1)
        return page_ai

    def _apply_silence_thresh_opacity(self, val: float):
        self._curr_silence_thresh_op = float(val)
        self._apply_rows_dim_opacity(
            [('_row_silence_thresh', 'lbl_silence_thresh', 'spin_silence_thresh', 'block')],
            val,
        )

    def _update_silence_thresh_availability(self, auto_on: bool, animated: bool = False):
        blocked = bool(auto_on)
        spin = getattr(self, 'spin_silence_thresh', None)
        if spin is not None and hasattr(spin, 'set_blocked'):
            spin.set_blocked(blocked)
        target_op = 0.35 if blocked else 1.0
        if animated and self.isVisible() and hasattr(self, '_silence_thresh_anim'):
            self._silence_thresh_anim.stop()
            self._silence_thresh_anim.setStartValue(self._curr_silence_thresh_op)
            self._silence_thresh_anim.setEndValue(target_op)
            self._silence_thresh_anim.start()
        else:
            if hasattr(self, '_silence_thresh_anim'):
                self._silence_thresh_anim.stop()
            self._curr_silence_thresh_op = target_op
            self._apply_silence_thresh_opacity(target_op)
