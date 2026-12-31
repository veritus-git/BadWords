#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: background_lifecycle_controller.py
ROLE: Green Zone Decoupled Controller (Point 10C)
DESCRIPTION:
Cohesive controller extracted from BadWordsGUI managing:
- Temporary status banners, UI live-transcription & Resolve-proxy locks
- Background QThread retirement & session media isolation
- ASR v2 analysis launch, streaming chunk/progress updates, cancel & error recovery
- Clips layout probing, File Mode proxy & DaVinci Resolve timeline proxy lifecycle
- Asynchronous .bws project import & FFmpeg silence recomputation
- Serialized post-startup checks (telemetry, v4 migration, crash recovery, updates) & idle settings preload
- Deterministic cross-platform shutdown (closeEvent)
Also exposes pure, Qt-free helpers for Point 10C invariants.
"""

from __future__ import annotations

import copy
import gc
import json
import os
import random
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import warnings

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPropertyAnimation,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

import config
from gui.widgets.buttons import SidebarButton
from handlers.analysis_worker import (
    AnalysisWorker,
    BackgroundProxyWorker,
    ClipsProbeWorker,
    ProjectImportWorker,
    ResolveTimelineProxyWorker,
    SilenceDetectWorker,
)


def _is_valid_qobj(obj) -> bool:
    """Return True if a PySide6 wrapper still backs a live C++ QObject (or non-Qt stub)."""
    if obj is None:
        return False
    try:
        from shiboken6 import isValid
        return bool(isValid(obj))
    except Exception:
        return True


def _is_thread_running(worker) -> bool:
    """Safe QThread.isRunning() check that ignores unconfigured MagicMock auto-attributes."""
    if worker is None:
        return False
    try:
        return worker.isRunning() is True
    except Exception:
        return False


def _resolve_main_window_symbol(name: str, fallback_factory):
    """
    Resolve a symbol through sys.modules['gui.main_window'] first so existing
    tests that monkeypatch gui.main_window.<Symbol> continue working 100%.
    """
    mw_mod = sys.modules.get("gui.main_window")
    if mw_mod is not None and hasattr(mw_mod, name):
        return getattr(mw_mod, name)
    return fallback_factory()


# ---------------------------------------------------------------------------
# Pure, Qt-free helpers (directly unit-testable)
# ---------------------------------------------------------------------------

_ISLAND_PCT_RE = re.compile(r"[\s:\u2022\u2013\u2014-]*\d+%\s*$")


from engine.proxy_presets import parse_proxy_height as _preset_parse_proxy_height


def parse_proxy_height(res_str: str) -> int:
    """Convert a UI proxy resolution string ('360p', '480p', '720p', '1080p') into pixel height."""
    return _preset_parse_proxy_height(res_str)


def compute_clips_layout(clips_info: list) -> list[dict]:
    """Compute cumulative timeline clip boundary dicts from probed clip metadata."""
    layout: list[dict] = []
    cur_t = 0.0
    for c in (clips_info or []):
        if not isinstance(c, dict):
            continue
        dur = max(0.0, float(c.get("duration") or 0.0))
        name = c.get("name") or os.path.basename(str(c.get("path") or ""))
        layout.append({
            "name": name,
            "start": cur_t,
            "end": cur_t + dur,
            "start_s": cur_t,
            "end_s": cur_t + dur,
        })
        cur_t += dur
    return layout


def resolve_model_key(raw_model: str) -> str:
    """Normalize a raw/UI Whisper model preference string into a canonical backend model key."""
    raw = str(raw_model or "").strip()
    if not raw:
        return "large-v3"
    low = raw.lower()
    if "turbo" in low:
        return "large-v3-turbo"
    if "large" in low:
        return "large-v3"
    return raw.split()[0].lower()


def resolve_language_code(raw_lang: str, supported_languages: dict, multilingual_label: str = None) -> str:
    """Map a localized/display language name or ISO code to a Whisper language code, 'multilingual', or 'auto'."""
    raw = str(raw_lang or "").strip()
    if not raw or raw.lower() == "auto":
        return "auto"
    raw_low = raw.lower()
    if raw_low == "multilingual" or (multilingual_label and raw_low == str(multilingual_label).strip().lower()):
        return "multilingual"
    for code, name in (supported_languages or {}).items():
        if str(name).strip().lower() == raw_low or str(code).strip().lower() == raw_low:
            return str(code)
    return "auto"


def is_analysis_busy(
    is_live_transcribing: bool,
    worker_running: bool,
    legacy_thread_running: bool = False,
) -> bool:
    """Return True when live streaming, AnalysisWorker, or legacy analyze_thread is active."""
    return bool(is_live_transcribing or worker_running or legacy_thread_running)


def sanitize_status_island_title(text: str) -> str:
    """Strip trailing percentage badges and separators from TopStatusIsland title strings."""
    return _ISLAND_PCT_RE.sub("", str(text or "")).strip()


def plan_startup_checks(
    telemetry_opt_in,
    auto_crash_report,
    v4_notified: bool,
    has_crash_recovery: bool,
    update_notify: bool,
) -> list[str]:
    """Return the strictly serialized order of post-startup check steps."""
    steps: list[str] = []
    if telemetry_opt_in is None:
        steps.append("telemetry_popup")
    else:
        if telemetry_opt_in is True:
            steps.append("telemetry_ping")
        if auto_crash_report is None:
            steps.append("crash_report_consent")
    if not v4_notified:
        steps.append("v4_migration_notice")
    if has_crash_recovery:
        steps.append("crash_recovery")
    if update_notify:
        steps.append("update_check")
    return steps


# ---------------------------------------------------------------------------
# BackgroundLifecycleController
# ---------------------------------------------------------------------------

class BackgroundLifecycleController:
    """Owns background workers, temporary status, startup check sequencing, and safe shutdown."""

    def __init__(self, win):
        self.win = win

    def _make_timer(self, single_shot: bool = True) -> QTimer:
        win = self.win
        tmr = QTimer(win) if isinstance(win, QObject) else QTimer()
        tmr.setSingleShot(single_shot)
        return tmr

    def _call_hook(self, win_method_name: str, fallback_fn, *args, **kwargs):
        """
        Invoke a method on `self.win` so unit tests patching BadWordsGUI.* or win.*
        intercept calls, while safely falling back for MagicMock/SimpleNamespace stubs.
        """
        win = self.win
        if getattr(type(win), "__module__", "").startswith("unittest.mock"):
            children = getattr(win, "_mock_children", None) or {}
            d = getattr(win, "__dict__", None) or {}
            if win_method_name in children or win_method_name in d:
                fn = getattr(win, win_method_name, None)
                if callable(fn):
                    return fn(*args, **kwargs)
            return fallback_fn(*args, **kwargs)
        fn = getattr(win, win_method_name, None)
        if callable(fn):
            return fn(*args, **kwargs)
        return fallback_fn(*args, **kwargs)

    # ------------------------------------------------------------------
    # 1. Temporary Status & UI Locks
    # ------------------------------------------------------------------

    def show_temporary_status(self, msg, duration_ms: int = 5000):
        """Show a temporary message on lbl_analysis_duration, restoring previous text after timeout."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        lbl = getattr(win, "lbl_analysis_duration", None)
        if lbl is None or not _is_valid_qobj(lbl):
            return

        lbl.setText(msg)
        lbl.setVisible(True)

        def _restore():
            # INVARIANT (Point 10C): Guard destroyed widget / closing window during scale rebuild or shutdown.
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                return
            lbl_now = getattr(win, "lbl_analysis_duration", None)
            if lbl_now is None or not _is_valid_qobj(lbl_now):
                return
            raw_time = getattr(win, "_last_analysis_time_raw", None)
            if raw_time:
                if len(raw_time) > 0 and raw_time[0].isdigit():
                    lbl_now.setText(win.txt("txt_analyzed_in").replace("{time}", raw_time))
                else:
                    lbl_now.setText(raw_time)
                lbl_now.setVisible(True)
            else:
                lbl_now.setVisible(False)

        tmr = getattr(win, "_status_timer", None)
        if tmr is None or not _is_valid_qobj(tmr):
            tmr = self._make_timer(single_shot=True)
            win._status_timer = tmr
        else:
            tmr.stop()
            try:
                tmr.timeout.disconnect()
            except Exception:
                pass
        tmr.timeout.connect(_restore)
        tmr.start(duration_ms)

    def stop_processing_hints(self):
        """Stop Page 1 rotating hint timers and fade animations cleanly."""
        win = self.win
        if hasattr(win, "_hint_timer") and win._hint_timer is not None:
            try:
                win._hint_timer.stop()
            except Exception:
                pass
            win._hint_timer = None
        for _aref in ("_hint_anim_out", "_hint_anim_in"):
            _a = getattr(win, _aref, None)
            if _a is not None:
                try:
                    _a.stop()
                except Exception:
                    pass
            setattr(win, _aref, None)
        lbl = getattr(win, "lbl_first_run_hint", None)
        if lbl is not None and _is_valid_qobj(lbl):
            lbl.hide()
        op = getattr(win, "_hint_opacity", None)
        if op is not None and _is_valid_qobj(op):
            try:
                op.setOpacity(0.0)
            except Exception:
                pass

    def set_live_transcription_lock(self, locked: bool):
        """Lock actions requiring a complete transcript while keeping marking tools responsive."""
        win = self.win
        win._is_live_transcribing = bool(locked)

        # INVARIANT (Point 10C): When unlocking after live transcription, preserve the
        # Resolve proxy assemble lock if a background Resolve proxy render is active.
        if hasattr(win, "btn_assemble") and win.btn_assemble is not None:
            if locked:
                win.btn_assemble.set_assemble_enabled(False, win.txt("status_transcribing"))
            elif getattr(win, "_is_rendering_resolve_proxy", False):
                self.set_resolve_proxy_assemble_lock(True)
            else:
                win.btn_assemble.set_assemble_enabled(True)

        tb = getattr(win, "_title_bar", None)
        if tb is not None and _is_valid_qobj(tb):
            if hasattr(tb, "btn_menu_project"):
                tb.btn_menu_project.setEnabled(not locked)
            if hasattr(tb, "btn_menu_edit"):
                tb.btn_menu_edit.setEnabled(not locked)

        if hasattr(win, "btn_analyze_standalone"):
            win.btn_analyze_standalone.setEnabled(not locked)
        if hasattr(win, "btn_analyze_compare"):
            if locked:
                win.btn_analyze_compare.setEnabled(False)
            else:
                has_text = bool(getattr(win, "text_script", None) and win.text_script.toPlainText().strip())
                win.btn_analyze_compare.setEnabled(has_text)
        if hasattr(win, "btn_side_by_side_compare"):
            if locked:
                win.btn_side_by_side_compare.setEnabled(False)
            else:
                has_text = bool(getattr(win, "text_script", None) and win.text_script.toPlainText().strip())
                win.btn_side_by_side_compare.setEnabled(has_text)
        if hasattr(win, "btn_import_script"):
            win.btn_import_script.setEnabled(not locked)
        if hasattr(win, "btn_clear_script"):
            win.btn_clear_script.setEnabled(not locked)
        if hasattr(win, "btn_clear_transcript"):
            win.btn_clear_transcript.setEnabled(not locked)
        if hasattr(win, "text_script"):
            win.text_script.setReadOnly(locked)

    def set_resolve_proxy_assemble_lock(self, locked: bool):
        """Lock Assemble while DaVinci Resolve renders timeline proxy so Deliver never clashes with XML/DRT import."""
        win = self.win
        win._is_rendering_resolve_proxy = bool(locked)
        btn = getattr(win, "btn_assemble", None)
        if btn is None:
            return
        if getattr(win, "_is_live_transcribing", False):
            return
        if locked:
            btn.set_assemble_enabled(
                False,
                win.txt("status_waiting_resolve_proxy", "Rendering video proxy..."),
            )
            btn.setToolTip(
                win.txt(
                    "tt_assemble_locked_proxy",
                    "Assembly is paused while DaVinci Resolve finishes rendering the timeline video preview proxy.",
                )
            )
        else:
            btn.set_assemble_enabled(True)
            btn.setToolTip("")

    # ------------------------------------------------------------------
    # 2. Worker Retirement & Session Isolation
    # ------------------------------------------------------------------

    def retire_background_worker(self, worker, *, cancel_worker: bool = True) -> None:
        """
        Safely retire a background QThread without blocking the GUI thread on .wait().
        When cancel_worker=False (post-completion ref release), retains the worker in
        _retiring_workers until QThread.finished fires without cancelling/disconnecting prematurely.
        """
        if worker is None:
            return
        win = self.win
        if cancel_worker:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                for sig_name in (
                    "ready", "proxy_ready", "proxy_failed", "proxy_cancelled", "progress",
                    "status", "chunk_ready", "finished_ok", "error", "done", "data_ready",
                    "finished_success", "finished_error", "status_updated", "detected", "failed",
                    "update_available",
                ):
                    sig = getattr(worker, sig_name, None)
                    if sig is not None:
                        try:
                            sig.disconnect()
                        except Exception:
                            pass
            try:
                if hasattr(worker, "cancel"):
                    worker.cancel()
                worker.requestInterruption()
            except Exception:
                pass
        try:
            if _is_thread_running(worker):
                pool = getattr(win, "_retiring_workers", None)
                if not isinstance(pool, list):
                    pool = []
                    win._retiring_workers = pool
                if worker not in pool:
                    pool.append(worker)

                def _cleanup(w=worker):
                    try:
                        p = getattr(win, "_retiring_workers", None)
                        if isinstance(p, list) and w in p:
                            p.remove(w)
                    except Exception:
                        pass
                    try:
                        if _is_valid_qobj(w):
                            w.deleteLater()
                    except Exception:
                        pass

                worker.finished.connect(_cleanup)
                # INVARIANT (Point 10C / TOCTOU): Re-check immediately after connect() in case
                # the OS thread exited between _is_thread_running() and finished.connect().
                if not _is_thread_running(worker):
                    _cleanup()
            else:
                try:
                    if _is_valid_qobj(worker):
                        worker.deleteLater()
                except Exception:
                    pass
        except Exception:
            pass

    def release_completed_worker(self, attr_name: str, expected_worker=None) -> None:
        """
        # INVARIANT (Point 10C): Never drop the sole Python reference to a parentless QThread
        # inside its completion/error slot while isRunning() is True; retain in _retiring_workers
        # until QThread.finished fires to prevent SIGABRT (0xC0000409).
        """
        win = self.win
        w = getattr(win, attr_name, None)
        if w is None:
            return
        if expected_worker is not None and w is not expected_worker:
            return
        if _is_thread_running(w):
            self.retire_background_worker(w, cancel_worker=False)
        else:
            try:
                if _is_valid_qobj(w):
                    w.deleteLater()
            except Exception:
                pass
        try:
            setattr(win, attr_name, None)
        except Exception:
            pass

    def delete_proxy_file_now(self, proxy_path: str):
        """Immediately detach player (if holding file), unregister tracking, and delete proxy_path."""
        if not proxy_path or not isinstance(proxy_path, (str, os.PathLike)):
            return
        win = self.win
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap is not None and hasattr(ap, "release_media_for_file"):
            ap.release_media_for_file(proxy_path)
        proxies_set = getattr(win, "_session_generated_proxies", None)
        if isinstance(proxies_set, set):
            proxies_set.discard(os.path.abspath(proxy_path))
        os_doc = getattr(getattr(win, "engine", None), "os_doc", None)
        if os_doc is not None:
            if hasattr(os_doc, "unregister_proxy_temp_path"):
                os_doc.unregister_proxy_temp_path(proxy_path)
            elif hasattr(os_doc, "unregister_active_temp_path"):
                os_doc.unregister_active_temp_path(proxy_path)
        try:
            if os.path.isfile(proxy_path):
                os.remove(proxy_path)
        except Exception:
            pass

    def reset_session_media_state(
        self,
        clear_clips_info: bool = True,
        clear_bws_extras: bool = True,
        clear_undo: bool = True,
    ):
        """Stop leftover media/proxy/silence workers and clear stale session state across project switches."""
        win = self.win
        self._call_hook("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        win._proxy_render_cancelled = False
        win._file_proxy_hint_dismissed = False
        win._last_proxy_retry_ctx = None
        for _w_attr in ("_resolve_proxy_worker", "_proxy_worker", "_clips_probe_worker", "_silence_detect_worker"):
            _w = getattr(win, _w_attr, None)
            if _w is not None:
                self._call_hook("_retire_background_worker", self.retire_background_worker, _w)
                setattr(win, _w_attr, None)

        old_proxy = getattr(getattr(win, "engine", None), "current_proxy_video_path", None)
        if clear_clips_info and old_proxy and isinstance(old_proxy, (str, os.PathLike)):
            proxies_set = getattr(win, "_session_generated_proxies", None) or set()
            if isinstance(proxies_set, set) and os.path.abspath(old_proxy) in proxies_set:
                self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, old_proxy)

        if hasattr(win, "engine") and win.engine is not None:
            win.engine.current_proxy_video_path = None
            win.engine.current_analysis_audio_path = None
            win.engine.last_audio_path = None
            if hasattr(win.engine, "clear_silence_profile_cache"):
                win.engine.clear_silence_profile_cache()
            if clear_clips_info:
                win.engine.current_clips_info = None

        win._current_clips_layout = []
        if clear_bws_extras:
            win._assembly_recipe = None
            win._media_inventory = None
            win._extracted_drt_path = None
            win._extracted_xml_path = None

        ap = getattr(win, "audio_preview", None)
        if ap is not None:
            try:
                if getattr(ap, "player", None) is not None:
                    from PySide6.QtCore import QUrl
                    ap.player.stop()
                    ap.player.setSource(QUrl())
            except Exception:
                pass
            ap.original_audio_path = None
            ap._source_audio_path = None
            ap._source_video_path = None
            ap.clean_ops = None
            ap_wf = getattr(ap, "waveform_timeline", None)
            if ap_wf is not None and hasattr(ap_wf, "reset_view_for_new_session"):
                ap_wf.reset_view_for_new_session()

        wf = getattr(win, "waveform_timeline", None)
        if wf is not None and wf is not getattr(ap, "waveform_timeline", None) and hasattr(wf, "reset_view_for_new_session"):
            wf.reset_view_for_new_session()

        if clear_undo and getattr(win, "undo_manager", None) is not None:
            win.undo_manager.clear()

        if getattr(win, "_is_sbs_active", False):
            self._call_hook("_exit_side_by_side", lambda: None)
        win._sbs_last_script_hash = None

    # ------------------------------------------------------------------
    # 3. ASR v2 Analysis Lifecycle
    # ------------------------------------------------------------------

    def on_start_analysis(self):
        """Validate Welcome inputs, paint Page 1 immediately, and launch AnalysisWorker asynchronously."""
        win = self.win
        # INVARIANT (Point 10C): Ignore double-clicks while an active AnalysisWorker is already running.
        if _is_thread_running(getattr(win, "_analysis_worker", None)):
            return

        msgbox_cls = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )

        # -- Language validation --
        def _shake_invalid_dropdown(combo_widget, anim_attr: str):
            if combo_widget is None:
                return
            _err_ss = (
                f"QPushButton {{"
                f" background-color: #1e1e1e;"
                f" color: #d4d4d4;"
                f" text-align: left;"
                f" padding: 0px {config.S(8)}px;"
                f" border: 1px solid #ed4245;"
                f" border-radius: {config.S(3)}px;"
                f" min-height: {config.S(20)}px;"
                f" max-height: {config.S(30)}px;"
                f" height: {config.S(30)}px;"
                f" font-family: '{config.UI_FONT_NAME}', sans-serif;"
                f" font-size: {config.FS_PX(9.5)}px;"
                f"}}"
                f"QPushButton:hover {{ border-color: #ed4245; }}"
            )
            combo_widget.setStyleSheet(_err_ss)

            if not hasattr(combo_widget, "_orig_pos") or combo_widget._orig_pos is None:
                combo_widget._orig_pos = combo_widget.pos()
            pos = combo_widget._orig_pos
            delta = config.S(6)
            anim = QPropertyAnimation(combo_widget, b"pos", win if isinstance(win, QObject) else None)
            anim.setDuration(300)
            anim.setKeyValueAt(0, pos)
            anim.setKeyValueAt(0.2, pos + QPoint(delta, 0))
            anim.setKeyValueAt(0.4, pos - QPoint(delta, 0))
            anim.setKeyValueAt(0.6, pos + QPoint(delta, 0))
            anim.setKeyValueAt(0.8, pos - QPoint(delta, 0))
            anim.setKeyValueAt(1, pos)

            def _on_shake_done(w=combo_widget):
                if hasattr(w, "_orig_pos") and w._orig_pos is not None:
                    w.move(w._orig_pos)
                    w._orig_pos = None

            anim.finished.connect(_on_shake_done)
            anim.start()
            setattr(win, anim_attr, anim)

            QTimer.singleShot(
                1250,
                lambda c=combo_widget: c._update_text_alignment(c.text()) if _is_valid_qobj(c) else None,
            )

        raw_lang_txt = win._combo_lang.text() if hasattr(win, "_combo_lang") else ""
        _ml_lbl = getattr(win, "_multilingual_lang_label", "") or (win.txt("opt_lang_multilingual") if hasattr(win, "txt") else "")
        _is_multilingual_sel = bool(
            raw_lang_txt.strip()
            and ((_ml_lbl and raw_lang_txt == _ml_lbl) or raw_lang_txt.strip().lower() == "multilingual")
        )
        _valid_lang_names = set(config.SUPPORTED_LANGUAGES.values())
        _lang_is_valid = _is_multilingual_sel or (bool(raw_lang_txt.strip()) and raw_lang_txt in _valid_lang_names)

        if not _lang_is_valid:
            if hasattr(win, "_combo_lang"):
                _shake_invalid_dropdown(win._combo_lang, "_lang_shake_anim")
            return

        if _is_multilingual_sel:
            sup_fn = getattr(win.engine, "get_multilingual_support_status", None)
            _ml_sup = True
            if callable(sup_fn):
                try:
                    _sup_res = sup_fn()
                    if isinstance(_sup_res, (tuple, list)) and len(_sup_res) >= 1:
                        _ml_sup = bool(_sup_res[0])
                except Exception:
                    _ml_sup = True
            if not _ml_sup:
                msgbox_cls(win, "BadWords", win.txt("msg_multilingual_unsupported_backend"), win.txt("btn_ok")).exec()
                return

        if _is_multilingual_sel and hasattr(win, "_combo_fallback_lang"):
            _fb_txt = win._combo_fallback_lang.text() if win._combo_fallback_lang is not None else ""
            if not _fb_txt.strip() or _fb_txt not in _valid_lang_names:
                _shake_invalid_dropdown(win._combo_fallback_lang, "_fallback_lang_shake_anim")
                return

        # -- Script / Scenario validation --
        _script_is_required = hasattr(win, "tgl_more_accurate") and win.tgl_more_accurate.isChecked()
        _script_text = win.welcome_script_edit.toPlainText().strip() if hasattr(win, "welcome_script_edit") else ""
        if _script_is_required and not _script_text:
            if hasattr(win, "welcome_script_edit"):
                _saved_script_ss = win.welcome_script_edit.styleSheet()
                if not hasattr(win.welcome_script_edit, "_orig_normal_ss") or not win.welcome_script_edit._orig_normal_ss:
                    win.welcome_script_edit._orig_normal_ss = _saved_script_ss
                _orig_script_ss = win.welcome_script_edit._orig_normal_ss
                _err_script_ss = f'''
                    QTextEdit {{
                        background-color: #1e1e1e; color: #d4d4d4;
                        border: 1px solid #ed4245; border-radius: {config.S(4)}px;
                        padding: {config.S(6)}px {config.S(10)}px; outline: none; font-family: '{config.UI_FONT_NAME}';
                        font-size: {config.FS_PX(9.5)}px;
                    }}
                    QTextEdit:focus {{ border: 1px solid #ed4245; }}
                '''
                win.welcome_script_edit.setStyleSheet(_err_script_ss)

                target_widget = win.script_content_widget if hasattr(win, "script_content_widget") else win.welcome_script_edit
                parent_widget = win.script_container if hasattr(win, "script_container") else win

                if not hasattr(target_widget, "_orig_pos") or target_widget._orig_pos is None:
                    target_widget._orig_pos = target_widget.pos()
                pos = target_widget._orig_pos
                delta = config.S(6)
                anim = QPropertyAnimation(target_widget, b"pos", parent_widget if isinstance(parent_widget, QObject) else None)
                anim.setDuration(300)
                anim.setKeyValueAt(0, pos)
                anim.setKeyValueAt(0.2, pos + QPoint(delta, 0))
                anim.setKeyValueAt(0.4, pos - QPoint(delta, 0))
                anim.setKeyValueAt(0.6, pos + QPoint(delta, 0))
                anim.setKeyValueAt(0.8, pos - QPoint(delta, 0))
                anim.setKeyValueAt(1, pos)

                def _on_script_shake_done():
                    if hasattr(target_widget, "_orig_pos") and target_widget._orig_pos is not None:
                        target_widget.move(target_widget._orig_pos)
                        target_widget._orig_pos = None

                anim.finished.connect(_on_script_shake_done)
                anim.start()
                win._script_shake_anim = anim

                _script_edit_ref = win.welcome_script_edit
                QTimer.singleShot(
                    1250,
                    lambda w=_script_edit_ref, ss=_orig_script_ss: w.setStyleSheet(ss) if _is_valid_qobj(w) else None,
                )
            return

        # -- Source validation --
        is_file_source = getattr(win, "current_source_type", "resolve") == "file"
        source_file_path = None
        source_files = []
        if is_file_source:
            if hasattr(win, "drop_zone_0"):
                source_files = win.drop_zone_0.get_files()
                source_file_path = win.drop_zone_0.get_file()
            if not source_files:
                if hasattr(win, "drop_zone_0"):
                    win.drop_zone_0.shake()
                msgbox_cls(win, "BadWords", win.txt("msg_file_not_selected"), win.txt("btn_ok")).exec()
                return
            from gui.widgets.file_drop_zone import FileDropZone
            for sf in source_files:
                if not os.path.isfile(sf) or not FileDropZone.is_supported_file(sf):
                    if hasattr(win, "drop_zone_0"):
                        win.drop_zone_0.shake()
                    msgbox_cls(win, "BadWords", win.txt("msg_unsupported_file_format"), win.txt("btn_ok")).exec()
                    return
        else:
            rh = getattr(win.engine, "resolve_handler", None)
            if not rh or not rh.is_connected():
                msgbox_cls(win, "BadWords", win.txt("msg_resolve_not_connected"), win.txt("btn_ok")).exec()
                return
            selected_tl = getattr(win, "combo_tl_0", None)
            selected_tl_name = selected_tl.text() if selected_tl else ""
            no_tl = win.txt("msg_no_timelines_detected")
            select_txt = win.txt("txt_select", "Select...")
            valid_tls = getattr(selected_tl, "options_list", []) if selected_tl else []
            if not selected_tl_name or selected_tl_name in (no_tl, select_txt, "Select...") or (valid_tls and selected_tl_name not in valid_tls):
                msgbox_cls(win, "BadWords", win.txt("msg_no_timelines_detected"), win.txt("btn_ok")).exec()
                return

        # Monotonic generation token prevents cancelled singleShot(0) from launching a zombie worker
        win._analysis_launch_gen = int(getattr(win, "_analysis_launch_gen", 0) or 0) + 1
        my_gen = win._analysis_launch_gen

        # 1. Hide side panels (saving pre-analysis state) and paint Page 1 IMMEDIATELY (HF-13)
        win._pre_analysis_panels_state = (
            getattr(win, "_panel_left", None) is not None and win._panel_left.isVisible(),
            getattr(win, "_panel_right", None) is not None and win._panel_right.isVisible(),
        )
        if hasattr(win, "_panel_left"):
            win._panel_left.hide()
        if hasattr(win, "_panel_right"):
            win._panel_right.hide()

        if hasattr(win, "findChildren"):
            for btn in win.findChildren(SidebarButton):
                btn.set_active(False)

        # 2. Switch stack to index 1 (Processing page with full-screen progress bar and hints)
        win.go_to_page(1)

        if hasattr(win, "bar_processing"):
            win.bar_processing.set_value(-1)
        if hasattr(win, "lbl_processing_status"):
            win.lbl_processing_status.setText(win.txt("status_whisper_init", "Initializing transcription..."))
        if hasattr(win, "btn_cancel_analysis"):
            win.btn_cancel_analysis.setText(win.txt("btn_cancel", "Cancel"))
            win.btn_cancel_analysis.show()

        # First-run hint: fast filesystem-only check (zero subprocess / CUDA probe on GUI thread)
        _prefs_hint = win.engine.load_preferences() or {}
        model_key = resolve_model_key(_prefs_hint.get("model") or "large-v3")
        _candidate_folders = {
            win.engine.model_cache_folder(model_key, False, backend="cuda_fw"),
            win.engine.model_cache_folder(model_key, False, backend="wcpp_cpu"),
            win.engine.model_cache_folder(model_key, True, backend="mlx"),
        }
        _is_first_model_run = not any(
            os.path.exists(os.path.join(win.engine.models_dir, fld, ".badwords_initialized"))
            for fld in _candidate_folders
            if fld
        )

        self.stop_processing_hints()

        if hasattr(win, "lbl_first_run_hint"):
            if _is_first_model_run:
                _hint_keys = [f"first_run_hint_{i}" for i in range(1, 11)]
            else:
                _hint_keys = [f"analysis_hint_{i}" for i in range(1, 11)]

            _shuffled = _hint_keys[:]
            random.shuffle(_shuffled)
            win._hint_cycle_idx = 0
            win._hint_cycle_keys = _shuffled

            def _fade_to_next_hint():
                if not hasattr(win, "lbl_first_run_hint") or not hasattr(win, "_hint_opacity"):
                    return

                def _do_swap():
                    if not _is_valid_qobj(win) or getattr(win, "_is_closing", False):
                        return
                    try:
                        key = win._hint_cycle_keys[win._hint_cycle_idx % len(win._hint_cycle_keys)]
                        win.lbl_first_run_hint.setText(win.txt(key))
                        win._hint_cycle_idx += 1
                    except Exception:
                        pass
                    if _is_valid_qobj(win._hint_opacity):
                        anim_in = QPropertyAnimation(win._hint_opacity, b"opacity")
                        anim_in.setDuration(600)
                        anim_in.setStartValue(0.0)
                        anim_in.setEndValue(1.0)
                        anim_in.setEasingCurve(QEasingCurve.OutQuad)
                        anim_in.start()
                        win._hint_anim_in = anim_in

                if _is_valid_qobj(win._hint_opacity):
                    anim_out = QPropertyAnimation(win._hint_opacity, b"opacity")
                    anim_out.setDuration(500)
                    anim_out.setStartValue(1.0)
                    anim_out.setEndValue(0.0)
                    anim_out.setEasingCurve(QEasingCurve.InQuad)
                    anim_out.finished.connect(_do_swap)
                    anim_out.start()
                    win._hint_anim_out = anim_out

            first_key = _shuffled[0]
            win.lbl_first_run_hint.setText(win.txt(first_key))
            win._hint_cycle_idx = 1
            win.lbl_first_run_hint.show()
            if hasattr(win, "_hint_opacity") and _is_valid_qobj(win._hint_opacity):
                anim_first_in = QPropertyAnimation(win._hint_opacity, b"opacity")
                anim_first_in.setDuration(700)
                anim_first_in.setStartValue(0.0)
                anim_first_in.setEndValue(1.0)
                anim_first_in.setEasingCurve(QEasingCurve.OutQuad)
                anim_first_in.start()
                win._hint_anim_in = anim_first_in

            win._hint_timer = self._make_timer(single_shot=False)
            win._hint_timer.timeout.connect(_fade_to_next_hint)
            win._hint_timer.start(10500)

        # Paint Processing page + indeterminate bar IMMEDIATELY before session reset/worker launch
        if hasattr(win, "repaint"):
            win.repaint()

        def _launch_analysis_async():
            # INVARIANT (Point 10C): Cancel/close before deferred timer fires aborts cleanly.
            if getattr(win, "_is_closing", False) or int(getattr(win, "_analysis_launch_gen", 0) or 0) != my_gen:
                return
            if not _is_valid_qobj(win):
                return

            win._transcription_start_time = time.time()

            # Reset previous session media/workers/undo state off the initial click frame
            self._call_hook(
                "_reset_session_media_state",
                self.reset_session_media_state,
                clear_clips_info=True,
                clear_bws_extras=True,
                clear_undo=True,
            )
            if is_file_source:
                selected_tl_name_local = ""
                selected_track_names_local = []
                win._transcription_source = {
                    "source_type": "file",
                    "source_files": list(source_files or []),
                    "timeline_name": os.path.basename(source_files[0]) if source_files else "File",
                    "track_names": [],
                    "track_indices": [],
                    "all_tracks": True,
                }
            else:
                selected_tl_local = getattr(win, "combo_tl_0", None)
                selected_tl_name_local = selected_tl_local.text() if selected_tl_local else ""
                no_tl_local = win.txt("msg_no_timelines_detected")
                if selected_tl_name_local == no_tl_local:
                    selected_tl_name_local = ""
                selected_tracks_combo_local = getattr(win, "combo_tr_0", None)
                selected_track_names_local = list(selected_tracks_combo_local.selected_items) if selected_tracks_combo_local else []
                win._transcription_source = {
                    "source_type": "resolve",
                    "timeline_name": selected_tl_name_local,
                }

            raw_lang = win._combo_lang.text() if hasattr(win, "_combo_lang") else "Auto"
            _ml_lbl_launch = getattr(win, "_multilingual_lang_label", "") or (win.txt("opt_lang_multilingual") if hasattr(win, "txt") else "")
            lang_code = resolve_language_code(raw_lang, config.SUPPORTED_LANGUAGES, multilingual_label=_ml_lbl_launch)

            _current_prefs = win.engine.load_preferences() or {}
            fb_code = None
            if lang_code == "multilingual":
                from engine.language_id import resolve_default_fallback_language
                raw_fb = win._combo_fallback_lang.text() if hasattr(win, "_combo_fallback_lang") else ""
                resolved_fb = resolve_language_code(raw_fb, config.SUPPORTED_LANGUAGES)
                fb_code = (
                    resolved_fb
                    if resolved_fb in config.SUPPORTED_LANGUAGES
                    else resolve_default_fallback_language(_current_prefs)
                )
            model = resolve_model_key(_current_prefs.get("model") or "large-v3")

            _device_val = str(_current_prefs.get("device", "auto") or "auto").upper()
            if _device_val == "AUTO":
                _device_val = "Auto"

            _auto_fillers_on = (
                win.tgl_auto_filler.isChecked()
                if hasattr(win, "tgl_auto_filler")
                else bool(_current_prefs.get("auto_filler_enabled", True))
            )
            _active_fillers = (
                list(_current_prefs.get("filler_words", config.DEFAULT_BAD_WORDS))
                if _auto_fillers_on
                else []
            )
            # INVARIANT (Point 9, Decision 6A): Only send expected_script into ASR v2 hotwords
            # and post-transcription auto-compare when the Welcome script toggle is ON.
            _use_welcome_script = bool(hasattr(win, "tgl_more_accurate") and win.tgl_more_accurate.isChecked())
            _expected_script_txt = (
                win.text_script.toPlainText()
                if (_use_welcome_script and hasattr(win, "text_script"))
                else ""
            )

            # INVARIANT: Never block GUI thread with synchronous Resolve Bridge RPCs when Analyze starts.
            track_indices = [] if is_file_source else win._track_names_to_indices(
                selected_tl_name_local, selected_track_names_local, allow_resolve_rpc=False
            )
            audio_stream_sel = (
                win.drop_zone_0.get_audio_stream_selection()
                if is_file_source and hasattr(win, "drop_zone_0") and hasattr(win.drop_zone_0, "get_audio_stream_selection")
                else {}
            )
            settings = {
                "lang": lang_code,
                "model": model,
                "model_manually_selected": bool(_current_prefs.get("model_manually_selected", False)),
                "device": _device_val,
                "filler_words": _active_fillers,
                "timeline_name": selected_tl_name_local or None,
                "track_indices": track_indices or None,
                "_unresolved_track_names": (
                    selected_track_names_local
                    if (not is_file_source and selected_track_names_local and not track_indices)
                    else None
                ),
                "expected_script": _expected_script_txt,
                "source_file": source_file_path,
                "source_files": source_files if is_file_source else None,
                "audio_stream_selection": audio_stream_sel if is_file_source else None,
            }
            if fb_code:
                settings["fallback_lang"] = fb_code

            prev_aw = getattr(win, "_analysis_worker", None)
            if prev_aw is not None:
                self._call_hook("_retire_background_worker", self.retire_background_worker, prev_aw)
                win._analysis_worker = None

            reset_fn = getattr(win.engine, "reset_analysis_cancel", None)
            if callable(reset_fn):
                reset_fn()

            aw_cls = _resolve_main_window_symbol("AnalysisWorker", lambda: AnalysisWorker)
            win._analysis_worker = aw_cls(win.engine, "run_analysis_pipeline", settings)
            win._analysis_worker.progress.connect(getattr(win, "_on_analysis_progress", self.on_analysis_progress))
            win._analysis_worker.status.connect(getattr(win, "_on_analysis_status", self.on_analysis_status))
            win._analysis_worker.chunk_ready.connect(getattr(win, "_on_analysis_chunk_ready", self.on_analysis_chunk_ready))
            win._analysis_worker.finished_ok.connect(getattr(win, "_on_analysis_finished", self.on_analysis_finished))
            win._analysis_worker.error.connect(getattr(win, "_on_analysis_error", self.on_analysis_error))
            win._analysis_worker.start(QThread.Priority.LowPriority)

            self._call_hook(
                "_start_async_clips_layout_and_proxy",
                self.start_async_clips_layout_and_proxy,
                is_file_source,
                list(source_files or []),
                selected_tl_name_local,
                list(track_indices or []),
            )

        QTimer.singleShot(0, _launch_analysis_async)

    def on_cancel_analysis(self):
        """
        Cleanly cancel active model download, audio extraction, or live transcription
        from Page 1 Cancel button or TopStatusIsland stop icon and return to Welcome screen.
        """
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        win._analysis_launch_gen = int(getattr(win, "_analysis_launch_gen", 0) or 0) + 1
        self._call_hook("_stop_processing_hints", self.stop_processing_hints)

        # INVARIANT (#033): Cancel AnalysisWorker BEFORE cancelling engine subprocesses
        # so the worker thread never observes EOF before seeing _is_cancelled == True.
        aw = getattr(win, "_analysis_worker", None)
        if aw is not None:
            self._call_hook("_retire_background_worker", self.retire_background_worker, aw)
            win._analysis_worker = None
        if hasattr(win, "engine") and win.engine is not None:
            cancel_eng = getattr(win.engine, "request_cancel_analysis", None)
            if callable(cancel_eng):
                try:
                    cancel_eng()
                except Exception:
                    pass

        self._call_hook("_set_live_transcription_lock", self.set_live_transcription_lock, False)
        win._user_modified_auto_cut_during_stream = False

        if hasattr(win, "top_island") and win.top_island is not None and _is_valid_qobj(win.top_island):
            win.top_island.slide_out()

        wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
        slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
        if wf_tl is not None and _is_valid_qobj(wf_tl):
            wf_tl.set_transcription_progress(None)
        if slider is not None and _is_valid_qobj(slider):
            slider.set_transcription_progress(None)

        if hasattr(win, "text_canvas") and win.text_canvas is not None and _is_valid_qobj(win.text_canvas):
            try:
                win.text_canvas.load_data([])
                win.text_canvas._is_streaming = False
            except Exception:
                pass

        self._call_hook(
            "_reset_session_media_state",
            self.reset_session_media_state,
            clear_clips_info=True,
            clear_bws_extras=True,
            clear_undo=True,
        )
        tb = getattr(win, "_title_bar", None)
        if tb is not None and _is_valid_qobj(tb) and hasattr(tb, "deactivate_transcription_mode"):
            try:
                tb.deactivate_transcription_mode()
            except Exception:
                pass

        win.go_to_page(0)
        if hasattr(win, "_pre_analysis_panels_state"):
            l_vis, r_vis = win._pre_analysis_panels_state
            if hasattr(win, "_panel_left") and l_vis:
                win._panel_left.show()
            if hasattr(win, "_panel_right") and r_vis:
                win._panel_right.show()

    def prepare_editor_for_live_transcription(self, pct: int = 0):
        """Transition Page 1 -> Page 2 as soon as live transcription starts streaming words."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        if win._stack.currentIndex() != 2:
            self._call_hook("_stop_processing_hints", self.stop_processing_hints)
            win.go_to_page(2)

            if hasattr(win, "text_canvas") and _is_valid_qobj(win.text_canvas):
                win.text_canvas.prepare_for_streaming()

            if not (hasattr(win, "_panel_left") and win._panel_left.isVisible()):
                win._toggle_activity("script_analysis")
            if not (hasattr(win, "_panel_right") and win._panel_right.isVisible()):
                win._toggle_activity("main_panel")

            # Apply default Red auto-cut once at stream start; respect user changes during stream
            win._user_modified_auto_cut_during_stream = False
            default_auto_cut = list(getattr(config, "DEFAULT_SETTINGS", {}).get("auto_cut_colors", ["Violet"]))
            win._apply_project_auto_cut_colors(default_auto_cut, refresh_preview=False)

            is_file_source = getattr(win, "current_source_type", "resolve") == "file"
            if is_file_source:
                file_paths = getattr(win.drop_zone_0, "get_files", lambda: [])() if hasattr(win, "drop_zone_0") else []
                selected_tl_name = os.path.basename(file_paths[0]) if file_paths else "File"
                if len(file_paths) > 1:
                    selected_tl_name = f"{selected_tl_name} (+{len(file_paths) - 1})"
                tracks_str = win.txt("lbl_file_mode_source", "File Mode")
            else:
                selected_tl = getattr(win, "combo_tl_0", None)
                selected_tl_name = selected_tl.text() if selected_tl else ""
                selected_tracks_combo = getattr(win, "combo_tr_0", None)
                if not selected_tracks_combo:
                    tracks_str = win.txt("txt_all")
                else:
                    tracks = list(selected_tracks_combo.selected_items)
                    if not tracks or (len(tracks) == len(selected_tracks_combo.options_list)):
                        tracks_str = win.txt("txt_all")
                    else:
                        tracks_str = ", ".join(sorted(tracks))

            if hasattr(win, "_title_bar") and _is_valid_qobj(win._title_bar):
                win._title_bar.activate_transcription_mode()
                win._title_bar.set_source_info(selected_tl_name, tracks_str)

            self._call_hook("_set_live_transcription_lock", self.set_live_transcription_lock, True)

            active_wav = getattr(win.engine, "current_analysis_audio_path", None) or getattr(win.engine, "last_audio_path", None)
            if active_wav and os.path.exists(active_wav):
                ap = getattr(win, "audio_preview", None)
                if ap is not None and _is_valid_qobj(ap):
                    ap.show()
                    ap.content_widget.show()
                    ap.controls_widget.show()
                    ap.slider_seek.show()
                    ap._apply_modularity_state()
                    if hasattr(ap, "waveform_timeline") and _is_valid_qobj(ap.waveform_timeline):
                        ap.waveform_timeline.load_from_audio(
                            active_wav,
                            clip_name=f"A1: {selected_tl_name or 'Timeline Audio'}",
                        )
                        if hasattr(win, "_current_clips_layout") and win._current_clips_layout:
                            ap.waveform_timeline.set_clips_layout(win._current_clips_layout)

            if hasattr(win, "top_island") and _is_valid_qobj(win.top_island):
                win.top_island.show_progress(win.txt("status_transcribing", "Transcribing..."), percent=pct)

    def on_analysis_chunk_ready(self, chunk_info):
        """Stream decoded ASR v2 word chunks onto text_canvas, waveform, and TopStatusIsland."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        if isinstance(chunk_info, dict) and chunk_info.get("reset_stream"):
            tc = getattr(win, "text_canvas", None)
            if tc is not None and _is_valid_qobj(tc) and getattr(tc, "_is_streaming", False):
                tc.prepare_for_streaming()
            wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
            slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
            if wf_tl is not None and _is_valid_qobj(wf_tl):
                wf_tl.set_words_data([], streaming_mode=True)
                wf_tl.set_transcription_progress(0.0)
            if slider is not None and _is_valid_qobj(slider):
                slider.set_transcription_progress(0.0)
            if hasattr(win, "top_island") and _is_valid_qobj(win.top_island):
                win.top_island.update_percent(-1)
            return

        pct = chunk_info.get("percent", -1)
        words = chunk_info.get("words", [])
        chunk_audio = chunk_info.get("audio_path")

        if pct >= 0 and hasattr(win, "_stack") and win._stack.currentIndex() == 1:
            win._update_processing_progress(pct)

        if words and hasattr(win, "_stack") and win._stack.currentIndex() != 2:
            self._call_hook("_prepare_editor_for_live_transcription", self.prepare_editor_for_live_transcription, pct=pct)

        if hasattr(win, "top_island") and _is_valid_qobj(win.top_island):
            win.top_island.update_percent(pct)

        tc = getattr(win, "text_canvas", None)
        if tc is not None and _is_valid_qobj(tc) and words:
            tc.load_streamed_words(words)

        wf_tl = getattr(win, "waveform_timeline", None)
        if not wf_tl and hasattr(win, "audio_preview") and hasattr(win.audio_preview, "waveform_timeline"):
            wf_tl = win.audio_preview.waveform_timeline
        if wf_tl is not None and _is_valid_qobj(wf_tl):
            if chunk_audio and not getattr(wf_tl, "_audio_path", None):
                wf_tl.load_from_audio(chunk_audio)
            if hasattr(win, "_current_clips_layout") and win._current_clips_layout and not wf_tl._clips_layout:
                wf_tl.set_clips_layout(win._current_clips_layout)
            live_words = tc.words_data if (tc is not None and _is_valid_qobj(tc) and tc.words_data) else words
            if live_words:
                wf_tl.set_words_data(live_words, streaming_mode=True)

            end_s = float(chunk_info.get("end", 0.0))
            dur = getattr(wf_tl, "_duration", 0.0)
            cur_trans_t = end_s
            if cur_trans_t <= 0.0 and pct > 0 and dur > 0:
                cur_trans_t = (pct / 100.0) * dur

            if cur_trans_t > 0.0:
                wf_tl.set_transcription_progress(cur_trans_t)
                slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
                if slider is not None and _is_valid_qobj(slider) and dur > 0:
                    slider.set_transcription_progress(min(1.0, cur_trans_t / dur))

    def on_analysis_progress(self, val):
        """Update Page 1 bar, TopStatusIsland percentage, and live streaming boundary."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        if hasattr(win, "_update_processing_progress"):
            win._update_processing_progress(val)
        ti = getattr(win, "top_island", None)
        if ti is not None and _is_valid_qobj(ti) and getattr(ti, "_state", "") == "working":
            ti.update_percent(val)

        if getattr(win, "_is_live_transcribing", False) and val >= 0:
            wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
            slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
            ratio = val / 100.0
            if slider is not None and _is_valid_qobj(slider):
                slider.set_transcription_progress(ratio)
            if wf_tl is not None and _is_valid_qobj(wf_tl) and getattr(wf_tl, "_duration", 0.0) > 0:
                trans_t = ratio * wf_tl._duration
                curr_t = getattr(wf_tl, "_transcribed_until_s", None)
                if curr_t is None or trans_t > curr_t:
                    wf_tl.set_transcription_progress(trans_t)

    def on_analysis_status(self, msg):
        """Update Page 1 status label and TopStatusIsland status text."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        lbl = getattr(win, "lbl_processing_status", None)
        if lbl is not None and _is_valid_qobj(lbl):
            lbl.setText(msg)
        ti = getattr(win, "top_island", None)
        if ti is not None and _is_valid_qobj(ti) and getattr(ti, "_state", "") == "working":
            ti.set_status(msg)

    def on_analysis_error(self, err):
        """Recover cleanly from an ASR v2 worker error (even mid-stream), unlocking UI and retiring stale workers."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        self.release_completed_worker("_analysis_worker")
        self._call_hook("_stop_processing_hints", self.stop_processing_hints)

        wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
        slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
        if wf_tl is not None and _is_valid_qobj(wf_tl):
            wf_tl.set_transcription_progress(None)
        if slider is not None and _is_valid_qobj(slider):
            slider.set_transcription_progress(None)

        for _w_attr in ("_proxy_worker", "_resolve_proxy_worker", "_clips_probe_worker"):
            _w = getattr(win, _w_attr, None)
            if _w is not None:
                self._call_hook("_retire_background_worker", self.retire_background_worker, _w)
                setattr(win, _w_attr, None)

        tc = getattr(win, "text_canvas", None)
        if tc is not None and _is_valid_qobj(tc) and getattr(tc, "_is_streaming", False):
            try:
                tc.load_data([])
            except Exception:
                pass
            try:
                tc._is_streaming = False
            except Exception:
                pass

        tb = getattr(win, "_title_bar", None)
        if tb is not None and _is_valid_qobj(tb) and hasattr(tb, "deactivate_transcription_mode"):
            try:
                tb.deactivate_transcription_mode()
            except Exception:
                pass

        ti = getattr(win, "top_island", None)
        if ti is not None and _is_valid_qobj(ti):
            ti.set_error(str(err))

        self._call_hook("_set_live_transcription_lock", self.set_live_transcription_lock, False)

        lbl = getattr(win, "lbl_processing_status", None)
        if lbl is not None and _is_valid_qobj(lbl):
            lbl.setText(win.txt("status_error_prefix", "Error: {err}").replace("{err}", str(err)))

        from osdoc import log_error
        log_error(f"_on_analysis_error: {err}")

        win.go_to_page(0)
        if hasattr(win, "_sync_multilingual_ui"):
            try:
                win._sync_multilingual_ui(animated=False)
            except Exception:
                pass
        if hasattr(win, "_pre_analysis_panels_state"):
            l_vis, r_vis = win._pre_analysis_panels_state
            if hasattr(win, "_panel_left") and l_vis:
                win._panel_left.show()
            if hasattr(win, "_panel_right") and r_vis:
                win._panel_right.show()

        msgbox_cls = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        msgbox_cls(win, win.txt("msg_analysis_failed", "Analysis Failed"), str(err), win.txt("btn_ok", "OK")).exec()

    def on_analysis_finished(self, words_data, segments_data):
        """Finalize editor, usage stats, silence panel, titlebar, waveform, and background proxies."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        self._call_hook("_stop_processing_hints", self.stop_processing_hints)
        self.release_completed_worker("_analysis_worker")

        msgbox_cls = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )

        if not words_data:
            self._call_hook("_set_live_transcription_lock", self.set_live_transcription_lock, False)
            wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
            slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
            if wf_tl is not None and _is_valid_qobj(wf_tl):
                wf_tl.set_transcription_progress(None)
            if slider is not None and _is_valid_qobj(slider):
                slider.set_transcription_progress(None)
            for _w_attr in ("_proxy_worker", "_resolve_proxy_worker", "_clips_probe_worker"):
                _w = getattr(win, _w_attr, None)
                if _w is not None:
                    self._call_hook("_retire_background_worker", self.retire_background_worker, _w)
                    setattr(win, _w_attr, None)
            tc = getattr(win, "text_canvas", None)
            if tc is not None and _is_valid_qobj(tc) and getattr(tc, "_is_streaming", False):
                try:
                    tc.load_data([])
                except Exception:
                    pass
                try:
                    tc._is_streaming = False
                except Exception:
                    pass
            tb = getattr(win, "_title_bar", None)
            if tb is not None and _is_valid_qobj(tb) and hasattr(tb, "deactivate_transcription_mode"):
                try:
                    tb.deactivate_transcription_mode()
                except Exception:
                    pass
            if hasattr(win, "top_island") and _is_valid_qobj(win.top_island):
                win.top_island.slide_out()
            if hasattr(win, "btn_assemble") and not getattr(win, "_is_rendering_resolve_proxy", False):
                win.btn_assemble.set_assemble_enabled(True)
            msgbox_cls(
                win,
                win.txt("msg_no_speech_detected_title", "No speech detected"),
                win.txt(
                    "msg_no_speech_detected_desc",
                    "No spoken words were detected in this audio. Check that the selected audio track contains speech and is not muted, or use Fast Silence mode to cut pauses only.",
                ),
                win.txt("btn_ok", "OK"),
            ).exec()
            win.go_to_page(0)
            if hasattr(win, "_pre_analysis_panels_state"):
                l_vis, r_vis = win._pre_analysis_panels_state
                if hasattr(win, "_panel_left") and l_vis:
                    win._panel_left.show()
                if hasattr(win, "_panel_right") and r_vis:
                    win._panel_right.show()
            return

        # Note #029: Record purely local all-time usage stats once per completed run.
        _is_fs_run = bool(getattr(win, "_next_analysis_is_fast_silence", False))
        win._next_analysis_is_fast_silence = False
        try:
            from engine.usage_stats import record_analysis_usage as _record_usage
            _os_doc = getattr(getattr(win, "engine", None), "os_doc", None)
            _record_usage(_os_doc, words_data, is_fast_silence=_is_fs_run)
            if hasattr(win, "_refresh_welcome_usage_badge"):
                win._refresh_welcome_usage_badge()
        except Exception as _ue:
            from osdoc import log_error as _log_error
            _log_error(f"Could not record local usage stats: {_ue}")

        win.go_to_page(2)

        if words_data and isinstance(words_data[0], dict) and hasattr(win, "_update_silence_auto_thresh_ui"):
            _meta_auto_mode = words_data[0].get("meta_silence_auto_mode")
            _meta_auto_db = words_data[0].get("meta_silence_auto_threshold_db")
            if _meta_auto_mode is None:
                _p_sil = win.engine.load_preferences() or {}
                _meta_auto_mode = bool(_p_sil.get("silence_auto_threshold", True))
            if hasattr(win, "tgl_silence_auto_thresh"):
                win.tgl_silence_auto_thresh.blockSignals(True)
                win.tgl_silence_auto_thresh.setChecked(bool(_meta_auto_mode), animated=False)
                win.tgl_silence_auto_thresh.blockSignals(False)
            win._update_silence_auto_thresh_ui(bool(_meta_auto_mode), computed_db=_meta_auto_db)
        if hasattr(win, "_update_silence_container_state"):
            win._update_silence_container_state(animate=False)

        if hasattr(win, "top_island") and _is_valid_qobj(win.top_island):
            win.top_island.set_completed(win.txt("msg_transcription_complete", "Transcription complete"))

        self._call_hook("_set_live_transcription_lock", self.set_live_transcription_lock, False)

        if not (hasattr(win, "_panel_left") and win._panel_left.isVisible()):
            win._toggle_activity("script_analysis")
        if not (hasattr(win, "_panel_right") and win._panel_right.isVisible()):
            win._toggle_activity("main_panel")

        is_file_source = getattr(win, "current_source_type", "resolve") == "file"
        selected_tracks_combo = None
        if is_file_source:
            file_paths = getattr(win.drop_zone_0, "get_files", lambda: [])() if hasattr(win, "drop_zone_0") else []
            selected_tl_name = os.path.basename(file_paths[0]) if file_paths else "File"
            if len(file_paths) > 1:
                selected_tl_name = f"{selected_tl_name} (+{len(file_paths)-1})"
            tracks_str = win.txt("lbl_file_mode_source", "File Mode")
        else:
            selected_tl = getattr(win, "combo_tl_0", None)
            selected_tl_name = selected_tl.text() if selected_tl else ""
            selected_tracks_combo = getattr(win, "combo_tr_0", None)
            if not selected_tracks_combo:
                tracks_str = win.txt("txt_all")
            else:
                tracks = list(selected_tracks_combo.selected_items)
                if not tracks or (len(tracks) == len(selected_tracks_combo.options_list)):
                    tracks_str = win.txt("txt_all")
                else:
                    tracks_str = ", ".join(sorted(tracks))

        if hasattr(win, "_title_bar") and _is_valid_qobj(win._title_bar):
            win._title_bar.activate_transcription_mode()
            win._title_bar.set_source_info(selected_tl_name, tracks_str)

        if platform_system_is_darwin():
            base_title = config.TRANS.get(getattr(win, "lang", "en"), config.TRANS["en"]).get("title", config.APP_NAME)
            if hasattr(win, "setWindowTitle"):
                win.setWindowTitle(f"{base_title} - {selected_tl_name}" if selected_tl_name else base_title)
            if hasattr(win, "_mac_action_timeline"):
                win._mac_menu_project.menuAction().setVisible(True)
                win._mac_menu_transcript.menuAction().setVisible(True)
                win._mac_menu_source.menuAction().setVisible(True)
                win._mac_menu_edits.menuAction().setVisible(True)
                win._mac_action_timeline.setText(
                    win.txt("menu_timeline", "Timeline: {name}").format(name=selected_tl_name)
                )
                win._mac_action_track.setText(
                    win.txt("menu_track", "Track: {name}").format(name=tracks_str)
                )

        if is_file_source:
            file_paths = getattr(win.drop_zone_0, "get_files", lambda: [])() if hasattr(win, "drop_zone_0") else []
            prev_snap = getattr(win, "_transcription_source", None) or {}
            first_video_height = 0
            for ci in (getattr(win.engine, "current_clips_info", None) or []):
                if isinstance(ci, dict) and ci.get("has_video") and ci.get("height"):
                    try:
                        first_video_height = int(ci.get("height") or 0)
                    except Exception:
                        first_video_height = 0
                    break
            if first_video_height <= 0:
                try:
                    first_video_height = int(prev_snap.get("first_video_height") or 0)
                except Exception:
                    first_video_height = 0
            win._transcription_source = {
                "source_type": "file",
                "source_files": file_paths,
                "timeline_name": selected_tl_name,
                "track_names": [],
                "track_indices": [],
                "all_tracks": True,
            }
            if first_video_height > 0:
                win._transcription_source["first_video_height"] = first_video_height
        else:
            all_tracks_available = list(selected_tracks_combo.options_list) if selected_tracks_combo else []
            selected_track_names = list(selected_tracks_combo.selected_items) if selected_tracks_combo else []
            track_indices = win._track_names_to_indices(selected_tl_name, selected_track_names)

            source_files = []
            try:
                if getattr(win, "resolve_handler", None):
                    source_files = win.resolve_handler.get_timeline_source_files(selected_tl_name, track_indices)
            except Exception:
                pass

            win._transcription_source = {
                "source_type": "resolve",
                "timeline_name": selected_tl_name,
                "track_names": selected_track_names,
                "track_indices": track_indices,
                "all_tracks": (not selected_track_names) or (len(selected_track_names) >= len(all_tracks_available)),
                "source_files": source_files,
            }

        try:
            prefs = win.engine.load_preferences() or {}
            prefs["transcription_source"] = win._transcription_source
            win.engine.save_preferences(prefs)
        except Exception as _e:
            from osdoc import log_error as _log_error
            _log_error(f"Could not persist transcription_source: {_e}")

        if not getattr(win, "_user_modified_auto_cut_during_stream", False):
            default_auto_cut = list(getattr(config, "DEFAULT_SETTINGS", {}).get("auto_cut_colors", ["Violet"]))
            win._apply_project_auto_cut_colors(default_auto_cut, refresh_preview=False)
        win._user_modified_auto_cut_during_stream = False

        win._populate_editor(words_data, segments_data)
        if not (words_data and isinstance(words_data[0], dict) and words_data[0].get("meta_audio_path")):
            win._refresh_cut_preview()

        if hasattr(win, "w_track_options") and win.w_track_options is not None:
            win.w_track_options.refresh_tracks(allow_rpc=False)
            if (
                not is_file_source
                and getattr(win.w_track_options, "is_expanded", False)
                and hasattr(win.w_track_options, "_start_async_tracks_fetch")
            ):
                win.w_track_options._start_async_tracks_fetch()

        if is_file_source:
            snap_files = list((getattr(win, "_transcription_source", None) or {}).get("source_files") or [])
            has_ready_proxy = bool(
                getattr(win.engine, "current_proxy_video_path", None)
                and os.path.isfile(win.engine.current_proxy_video_path)
            )
            if snap_files and not has_ready_proxy and not getattr(win, "_proxy_render_cancelled", False):
                self._call_hook("_maybe_start_background_proxy", self.maybe_start_background_proxy, snap_files)
        else:
            if hasattr(win.engine, "resolve_handler") and win.engine.resolve_handler:
                snap = getattr(win, "_transcription_source", None)
                if isinstance(snap, dict) and snap.get("is_complex_video") is None:
                    try:
                        snap["is_complex_video"] = bool(
                            win.engine.resolve_handler.has_complex_timeline_video(selected_tl_name)
                        )
                    except Exception:
                        pass

        if hasattr(win, "audio_preview") and win.audio_preview is not None:
            win.audio_preview.check_audio_availability()

        wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
        slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
        if wf_tl is not None and _is_valid_qobj(wf_tl):
            wf_tl.set_transcription_progress(None)
            if hasattr(win, "_current_clips_layout") and win._current_clips_layout:
                wf_tl.set_clips_layout(win._current_clips_layout)
            tc = getattr(win, "text_canvas", None)
            final_words_ref = tc.words_data if (tc is not None and getattr(tc, "words_data", None)) else words_data
            if final_words_ref:
                wf_tl.set_words_data(final_words_ref)
            wf_tl._needs_pixmap_rebuild = True
            wf_tl.update()
        if slider is not None and _is_valid_qobj(slider):
            slider.set_transcription_progress(None)

        if getattr(win.engine, "sbs_cache", None):
            win._sbs_last_script_hash = win.engine.sbs_cache.get("hash")
            if hasattr(win, "text_canvas"):
                win.text_canvas.sbs_rows = win.engine.sbs_cache.get("rows", [])
            win.engine.sbs_cache = None

        if hasattr(win, "_transcription_start_time") and hasattr(win, "lbl_analysis_duration"):
            elapsed = int(time.time() - win._transcription_start_time)
            mins = elapsed // 60
            secs = elapsed % 60
            win._last_analysis_time_raw = f"{mins}:{secs:02d}"
            win.lbl_analysis_duration.setText(win.txt("txt_analyzed_in").replace("{time}", win._last_analysis_time_raw))
            win.lbl_analysis_duration.setVisible(True)
            if hasattr(win, "p_main") and win.p_main:
                win.p_main.resizeEvent(None)

        if hasattr(win, "_sync_multilingual_ui"):
            try:
                win._sync_multilingual_ui(animated=False)
            except Exception:
                pass
        self._call_hook(
            "_maybe_start_resolve_timeline_proxy",
            self.maybe_start_resolve_timeline_proxy,
            selected_tl_name,
        )

    # ------------------------------------------------------------------
    # 4. Clips Layout & File / Resolve Proxy
    # ------------------------------------------------------------------

    def start_async_clips_layout_and_proxy(
        self,
        is_file_source: bool,
        source_files: list,
        selected_tl_name: str,
        track_indices: list,
    ):
        """Run media ffprobe / Resolve clip-layout discovery & File Mode proxy auto-start on a background QThread."""
        win = self.win
        win._current_clips_layout = []
        video_exts = (".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm")
        if is_file_source:
            if not source_files:
                return
            # INVARIANT (#023): Single local video files MUST still run async probe + proxy auto-start.
            if len(source_files) == 1:
                only_ext = os.path.splitext(str(source_files[0] or ""))[1].lower()
                if only_ext not in video_exts:
                    return

        prev_probe = getattr(win, "_clips_probe_worker", None)
        if prev_probe is not None:
            self._call_hook("_retire_background_worker", self.retire_background_worker, prev_probe)
            win._clips_probe_worker = None

        worker = ClipsProbeWorker(win.engine, is_file_source, source_files, selected_tl_name, track_indices)

        def _on_probe_ready(layout, clips_info):
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                return
            if worker is not getattr(win, "_clips_probe_worker", None):
                return
            win._current_clips_layout = layout or []
            wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
            if wf_tl is not None and _is_valid_qobj(wf_tl):
                wf_tl.set_clips_layout(win._current_clips_layout)
            if is_file_source and source_files:
                snap = getattr(win, "_transcription_source", None)
                if isinstance(snap, dict) and clips_info:
                    for ci in clips_info:
                        if isinstance(ci, dict) and ci.get("has_video") and ci.get("height"):
                            snap["first_video_height"] = int(ci.get("height") or 0)
                            break
                if not getattr(win, "_proxy_render_cancelled", False):
                    self._call_hook("_maybe_start_background_proxy", self.maybe_start_background_proxy, source_files)
                ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
                if ap and hasattr(ap, "check_audio_availability"):
                    ap.check_audio_availability()
            self.release_completed_worker("_clips_probe_worker", expected_worker=worker)

        worker.ready.connect(_on_probe_ready)
        win._clips_probe_worker = worker
        worker.start()

    def detect_and_store_clips_layout(
        self,
        is_file_source: bool,
        source_files: list,
        selected_tl_name: str,
        track_indices: list,
    ):
        """Extract and store clip boundaries for multi-clip visual layout on the timeline ribbon."""
        win = self.win
        layout = []
        try:
            if is_file_source and source_files and len(source_files) > 1:
                clips_info = getattr(win.engine, "current_clips_info", None)
                if not clips_info:
                    clips_info = win.engine.probe_media_files(source_files)
                    win.engine.current_clips_info = clips_info
                layout = compute_clips_layout(clips_info)
            elif not is_file_source and hasattr(win.engine, "resolve_handler") and win.engine.resolve_handler:
                layout = win.engine.resolve_handler.get_timeline_clips_layout(selected_tl_name, track_indices)
        except Exception as e:
            from osdoc import log_warn
            log_warn(f"_detect_and_store_clips_layout: {e}")

        win._current_clips_layout = layout
        wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
        if wf_tl is not None and _is_valid_qobj(wf_tl):
            wf_tl.set_clips_layout(layout)

    def maybe_start_background_proxy(self, source_files: list, force_enable: bool = False):
        """Start background FFmpeg File Mode preview proxy when clip count/resolution qualifies."""
        win = self.win
        if not source_files or getattr(win, "_is_closing", False):
            return
        video_exts = (".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm")
        video_files = [sf for sf in source_files if sf and os.path.isfile(sf) and os.path.splitext(sf)[1].lower() in video_exts]
        if not video_files:
            return

        clips_info = getattr(win.engine, "current_clips_info", None) or []
        prefs = win.engine.load_preferences() if hasattr(win.engine, "load_preferences") else {}
        file_proxy_enabled = bool(prefs.get("file_mode_proxy_enabled", config.DEFAULT_SETTINGS["file_mode_proxy_enabled"])) or bool(force_enable)
        file_proxy_threshold = str(prefs.get("file_mode_proxy_threshold", config.DEFAULT_SETTINGS["file_mode_proxy_threshold"]) or "above_1080p").lower()
        file_proxy_res = str(prefs.get("file_mode_proxy_resolution", config.DEFAULT_SETTINGS["file_mode_proxy_resolution"]) or "360p").lower()
        target_height = parse_proxy_height(file_proxy_res)

        is_multi_video = len(video_files) > 1
        first_vid_height = 0
        for ci in clips_info:
            if isinstance(ci, dict) and ci.get("has_video"):
                try:
                    first_vid_height = int(ci.get("height") or 0)
                except Exception:
                    first_vid_height = 0
                break
        if first_vid_height <= 0:
            snap = getattr(win, "_transcription_source", None) or {}
            try:
                first_vid_height = int(snap.get("first_video_height") or 0)
            except Exception:
                first_vid_height = 0
        meets_threshold = bool(
            len(video_files) == 1
            and (bool(force_enable) or config.video_meets_proxy_threshold(first_vid_height, file_proxy_threshold))
        )

        if not is_multi_video:
            if not meets_threshold or not file_proxy_enabled:
                return

        allow_single = bool(meets_threshold)
        existing_w = getattr(win, "_proxy_worker", None)
        if (
            _is_thread_running(existing_w)
            and not getattr(existing_w, "_is_cancelled", False)
            and list(getattr(existing_w, "source_files", None) or []) == list(source_files)
            and int(getattr(existing_w, "target_height", 0) or 0) == int(target_height)
            and bool(getattr(existing_w, "allow_single_clip", False)) == bool(allow_single)
        ):
            return

        win._proxy_render_cancelled = False
        win._last_proxy_retry_ctx = {
            "kind": "file",
            "source_files": list(source_files),
            "target_height": target_height,
            "allow_single_clip": allow_single,
        }

        old_proxy = getattr(win.engine, "current_proxy_video_path", None)
        if old_proxy:
            win.engine.current_proxy_video_path = None
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, old_proxy)

        temp_dir = win.engine.os_doc.get_temp_folder()
        os.makedirs(temp_dir, exist_ok=True)
        proxy_path = os.path.join(temp_dir, f"bw_proxy_{os.getpid()}_{int(time.time() * 1000)}.mp4")
        if not hasattr(win, "_session_generated_proxies") or not isinstance(win._session_generated_proxies, set):
            win._session_generated_proxies = set()
        win._session_generated_proxies.add(os.path.abspath(proxy_path))
        if hasattr(win.engine.os_doc, "register_proxy_temp_path"):
            win.engine.os_doc.register_proxy_temp_path(proxy_path)
        elif hasattr(win.engine.os_doc, "register_active_temp_path"):
            win.engine.os_doc.register_active_temp_path(proxy_path)

        if hasattr(win, "_proxy_worker") and win._proxy_worker is not None:
            self._call_hook("_retire_background_worker", self.retire_background_worker, win._proxy_worker)
            win._proxy_worker = None

        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_loading(True, win.txt("msg_proxy_initializing", "Initializing render..."))

        bg_cls = _resolve_main_window_symbol("BackgroundProxyWorker", lambda: BackgroundProxyWorker)
        fps = clips_info[0].get("fps", 30.0) if clips_info else 30.0
        win._proxy_worker = bg_cls(
            win.engine,
            clips_info,
            proxy_path,
            target_fps=fps,
            source_files=list(source_files),
            target_height=target_height,
            allow_single_clip=allow_single,
        )
        win._proxy_worker.progress.connect(getattr(win, "_on_proxy_progress", self.on_proxy_progress))
        win._proxy_worker.proxy_ready.connect(getattr(win, "_on_bg_proxy_ready", self.on_bg_proxy_ready))
        win._proxy_worker.proxy_failed.connect(getattr(win, "_on_bg_proxy_failed", self.on_bg_proxy_failed))
        win._proxy_worker.proxy_cancelled.connect(
            lambda: self._call_hook("_on_proxy_cancelled", self.on_proxy_cancelled, is_resolve=False)
        )
        win._proxy_worker.start(QThread.Priority.LowPriority)

    def on_proxy_progress(self, pct: int):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget") and _is_valid_qobj(ap.video_preview_widget):
            ap.video_preview_widget.set_loading_progress(pct)

    def on_proxy_cancelled(self, is_resolve: bool = False):
        win = self.win
        if is_resolve:
            self._call_hook("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
            self.release_completed_worker("_resolve_proxy_worker")
        else:
            self.release_completed_worker("_proxy_worker")
        win._proxy_render_cancelled = True
        old_proxy = getattr(getattr(win, "engine", None), "current_proxy_video_path", None)
        if old_proxy:
            win.engine.current_proxy_video_path = None
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, old_proxy)
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget") and _is_valid_qobj(ap.video_preview_widget):
            ap.video_preview_widget.show_proxy_cancelled(
                win.txt("msg_proxy_cancelled", "Proxy render cancelled."),
                win.txt("btn_retry_proxy_render", "Retry render"),
            )

    def on_bg_proxy_failed(self, err_msg: str):
        from osdoc import log_warn
        win = self.win
        self.release_completed_worker("_proxy_worker")
        log_warn(f"Background file proxy failed: {err_msg}")
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "check_audio_availability"):
            ap.check_audio_availability()

    def cancel_active_proxy_render(self):
        win = self.win
        win._proxy_render_cancelled = True
        w_bg = getattr(win, "_proxy_worker", None)
        if _is_thread_running(w_bg):
            w_bg.cancel()
        w_res = getattr(win, "_resolve_proxy_worker", None)
        if _is_thread_running(w_res):
            w_res.cancel()
            self._call_hook("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget") and _is_valid_qobj(ap.video_preview_widget):
            ap.video_preview_widget.show_proxy_cancelled(
                win.txt("msg_proxy_cancelled", "Proxy render cancelled."),
                win.txt("btn_retry_proxy_render", "Retry render"),
            )

    def retry_last_proxy_render(self):
        win = self.win
        win._proxy_render_cancelled = False
        ctx = getattr(win, "_last_proxy_retry_ctx", None) or {}
        if ctx.get("kind") == "resolve":
            self._call_hook("_maybe_start_resolve_timeline_proxy", self.maybe_start_resolve_timeline_proxy, ctx.get("timeline_name"))
            return
        if ctx.get("kind") == "file" and ctx.get("source_files"):
            self._call_hook(
                "_maybe_start_background_proxy",
                self.maybe_start_background_proxy,
                ctx["source_files"],
                force_enable=bool(ctx.get("allow_single_clip")),
            )
            return
        snap = getattr(win, "_transcription_source", None) or {}
        if snap.get("source_type") == "resolve":
            self._call_hook("_maybe_start_resolve_timeline_proxy", self.maybe_start_resolve_timeline_proxy, snap.get("timeline_name"))
        elif snap.get("source_files"):
            self._call_hook("_maybe_start_background_proxy", self.maybe_start_background_proxy, snap["source_files"], force_enable=True)

    def enable_file_proxy_from_preview(self):
        """Decision 1A: User clicked Enable proxy (360p) on the >1080p hint bar."""
        win = self.win
        win._file_proxy_hint_dismissed = True
        try:
            prefs = win.engine.load_preferences() if hasattr(win.engine, "load_preferences") else {}
            prefs["file_mode_proxy_enabled"] = True
            if hasattr(win.engine, "save_preferences"):
                win.engine.save_preferences(prefs)
            dlg = getattr(win, "_settings_dialog", None)
            if dlg is not None and hasattr(dlg, "tgl_file_mode_proxy"):
                dlg.tgl_file_mode_proxy.setChecked(True, animated=False)
                if hasattr(dlg, "_update_file_proxy_options_availability"):
                    dlg._update_file_proxy_options_availability(True, animated=False)
        except Exception:
            pass
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget") and _is_valid_qobj(ap.video_preview_widget):
            ap.video_preview_widget.show_file_proxy_hint(False)
        snap = getattr(win, "_transcription_source", None) or {}
        sfiles = list(snap.get("source_files") or [])
        if sfiles:
            self._call_hook("_maybe_start_background_proxy", self.maybe_start_background_proxy, sfiles, force_enable=True)

    def on_bg_proxy_ready(self, proxy_path: str):
        win = self.win
        self.release_completed_worker("_proxy_worker")
        snap = getattr(win, "_transcription_source", None) or {}
        if snap.get("source_type") != "file" or getattr(win, "_proxy_render_cancelled", False):
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, proxy_path)
            return
        prev = getattr(win.engine, "current_proxy_video_path", None)
        if prev and os.path.abspath(prev) != os.path.abspath(proxy_path):
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, prev)
        win.engine.current_proxy_video_path = proxy_path
        if not hasattr(win, "_session_generated_proxies") or not isinstance(win._session_generated_proxies, set):
            win._session_generated_proxies = set()
        win._session_generated_proxies.add(os.path.abspath(proxy_path))
        if hasattr(win.engine.os_doc, "register_proxy_temp_path"):
            win.engine.os_doc.register_proxy_temp_path(proxy_path)
        elif hasattr(win.engine.os_doc, "register_active_temp_path"):
            win.engine.os_doc.register_active_temp_path(proxy_path)
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap:
            ap.set_background_proxy_video(proxy_path)

    def open_resolve_proxy_settings(self):
        """Open Settings directly to DaVinci Resolve -> Timeline Video Preview Proxy controls."""
        win = self.win
        dlg = win._get_settings_dialog()
        if hasattr(dlg, "open_section"):
            dlg.open_section("resolve_proxy")
        if hasattr(dlg, "present"):
            dlg.present()
        else:
            dlg.show()
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()

    def maybe_start_resolve_timeline_proxy(self, selected_tl_name: str = None):
        """Start background timeline video proxy render in DaVinci Resolve if enabled and timeline is complex."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        snap_type = (getattr(win, "_transcription_source", None) or {}).get("source_type")
        is_file_source = (snap_type == "file") if snap_type else (getattr(win, "current_source_type", "resolve") == "file")
        if is_file_source:
            return

        # INVARIANT (Point 10C): Check BOTH _analysis_worker AND legacy analyze_thread so Resolve
        # Deliver never competes with active transcription.
        if is_analysis_busy(
            bool(getattr(win, "_is_live_transcribing", False)),
            _is_thread_running(getattr(win, "_analysis_worker", None)),
            _is_thread_running(getattr(win, "analyze_thread", None)),
        ):
            return

        prefs = win.engine.load_preferences() if hasattr(win.engine, "load_preferences") else {}
        if not prefs.get("resolve_render_timeline_proxy", config.DEFAULT_SETTINGS["resolve_render_timeline_proxy"]):
            ap = getattr(win, "audio_preview", None)
            if ap and hasattr(ap, "refresh_resolve_proxy_banner"):
                ap.refresh_resolve_proxy_banner()
            return

        if not hasattr(win.engine, "resolve_handler") or not win.engine.resolve_handler:
            return

        tl_name = selected_tl_name or (
            win._transcription_source.get("timeline_name")
            if hasattr(win, "_transcription_source") and win._transcription_source
            else None
        )
        if not tl_name and hasattr(win, "combo_tl_0") and win.combo_tl_0:
            tl_name = win.combo_tl_0.text()

        try:
            from osdoc import log_info
            is_complex = win.engine.resolve_handler.has_complex_timeline_video(tl_name)
            log_info(f"_maybe_start_resolve_timeline_proxy: tl_name='{tl_name}', is_complex={is_complex}")
            if not is_complex:
                return
        except Exception as e:
            from osdoc import log_warn
            log_warn(f"has_complex_timeline_video error: {e}")
            return

        from osdoc import get_resolve_exchange_temp_dir
        temp_dir = get_resolve_exchange_temp_dir(win.engine.os_doc, getattr(win.engine, "resolve_handler", None))
        os.makedirs(temp_dir, exist_ok=True)
        unique_id = f"BW_tl_proxy_{os.getpid()}_{int(time.time())}"

        prev_res = getattr(win, "_resolve_proxy_worker", None)
        if prev_res is not None:
            self._call_hook("_retire_background_worker", self.retire_background_worker, prev_res)
            win._resolve_proxy_worker = None

        win._proxy_render_cancelled = False
        win._last_proxy_retry_ctx = {"kind": "resolve", "timeline_name": tl_name}
        old_proxy = getattr(win.engine, "current_proxy_video_path", None)
        if old_proxy:
            win.engine.current_proxy_video_path = None
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, old_proxy)

        ap = getattr(win, "audio_preview", None)
        if ap and hasattr(ap, "video_preview_widget") and _is_valid_qobj(ap.video_preview_widget):
            msg = win.txt("msg_proxy_initializing", "Initializing render...")
            ap.video_preview_widget.show_loading(True, msg)

        self._call_hook("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, True)

        res_cls = _resolve_main_window_symbol("ResolveTimelineProxyWorker", lambda: ResolveTimelineProxyWorker)
        res_worker = res_cls(win.engine, tl_name, temp_dir, unique_id)
        win._resolve_proxy_worker = res_worker
        res_worker.progress.connect(getattr(win, "_on_proxy_progress", self.on_proxy_progress))
        res_worker.proxy_ready.connect(getattr(win, "_on_resolve_proxy_ready", self.on_resolve_proxy_ready))
        res_worker.proxy_failed.connect(getattr(win, "_on_resolve_proxy_failed", self.on_resolve_proxy_failed))
        res_worker.proxy_cancelled.connect(
            lambda: self._call_hook("_on_proxy_cancelled", self.on_proxy_cancelled, is_resolve=True)
        )

        def _on_resolve_worker_finished(w=res_worker):
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                return
            cur_w = getattr(win, "_resolve_proxy_worker", None)
            if cur_w is not w or _is_thread_running(cur_w):
                return
            self._call_hook("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)

        res_worker.finished.connect(_on_resolve_worker_finished)
        res_worker.start()

    def on_resolve_proxy_ready(self, proxy_path: str):
        win = self.win
        self.release_completed_worker("_resolve_proxy_worker")
        self._call_hook("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        snap = getattr(win, "_transcription_source", None) or {}
        if snap.get("source_type") == "file" or getattr(win, "_proxy_render_cancelled", False):
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, proxy_path)
            return
        prev = getattr(win.engine, "current_proxy_video_path", None)
        if prev and os.path.abspath(prev) != os.path.abspath(proxy_path):
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, prev)
        win.engine.current_proxy_video_path = proxy_path
        if not hasattr(win, "_session_generated_proxies") or not isinstance(win._session_generated_proxies, set):
            win._session_generated_proxies = set()
        win._session_generated_proxies.add(os.path.abspath(proxy_path))
        if hasattr(win.engine.os_doc, "register_proxy_temp_path"):
            win.engine.os_doc.register_proxy_temp_path(proxy_path)
        elif hasattr(win.engine.os_doc, "register_active_temp_path"):
            win.engine.os_doc.register_active_temp_path(proxy_path)
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap:
            ap.set_background_proxy_video(proxy_path)

    def on_resolve_proxy_failed(self, err_msg: str):
        from osdoc import log_warn
        win = self.win
        self.release_completed_worker("_resolve_proxy_worker")
        self._call_hook("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        log_warn(f"Resolve timeline proxy failed: {err_msg}")
        ap = getattr(win, "audio_preview", None)
        if ap and hasattr(ap, "video_preview_widget") and _is_valid_qobj(ap.video_preview_widget):
            ap.video_preview_widget.show_loading(False)
            ap.video_preview_widget.show_placeholder(True, win.txt("lbl_davinci_timeline", "DaVinci Resolve Timeline"))

    # ------------------------------------------------------------------
    # 5. Background .bws Import & Silence Recompute
    # ------------------------------------------------------------------

    def on_import_project(self, override_path=None, *, is_recovery: bool = False):
        """Open/load a .bws or legacy .json project off the GUI thread via ProjectImportWorker."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        try:
            win._importing_from_recovery = bool(is_recovery or getattr(win, "_importing_from_recovery", False))
            path = override_path
            if not path:
                saves_dir = getattr(
                    win.engine.os_doc,
                    "saves_dir",
                    os.path.join(win.engine.os_doc.install_dir, "saves"),
                )
                os.makedirs(saves_dir, exist_ok=True)
                path, _ = QFileDialog.getOpenFileName(
                    win,
                    win.txt("btn_import_project"),
                    saves_dir,
                    "BadWords Save (*.bws);;JSON Files (*.json)",
                )
            if not path:
                win._importing_from_recovery = False
                win._pending_library_project_id = None
                return

            win._pre_import_stack_idx = win._stack.currentIndex() if hasattr(win, "_stack") else 0
            # INVARIANT (Point 19): Capture panel visibility BEFORE go_to_page(1) hides sidebars
            # so cancelled or failed imports restore the exact prior workspace layout.
            win._pre_import_panels_state = (
                bool(getattr(win, "_panel_left", None) is not None and _is_valid_qobj(win._panel_left) and win._panel_left.isVisible()),
                bool(getattr(win, "_panel_right", None) is not None and _is_valid_qobj(win._panel_right) and win._panel_right.isVisible()),
            )

            import_txt = win.txt("status_importing_project") if hasattr(win, "txt") else "Loading project..."
            if hasattr(win, "lbl_processing_status") and _is_valid_qobj(win.lbl_processing_status):
                win.lbl_processing_status.setText(import_txt)
            if hasattr(win, "lbl_first_run_hint") and _is_valid_qobj(win.lbl_first_run_hint):
                win.lbl_first_run_hint.hide()
            if hasattr(win, "btn_cancel_analysis") and _is_valid_qobj(win.btn_cancel_analysis):
                win.btn_cancel_analysis.hide()
            if hasattr(win, "bar_processing") and _is_valid_qobj(win.bar_processing):
                win.bar_processing.set_value(-1)
            if hasattr(win, "go_to_page"):
                win.go_to_page(1)
            QApplication.processEvents()

            prev_imp = getattr(win, "_import_worker", None)
            if prev_imp is not None:
                self._call_hook("_retire_background_worker", self.retire_background_worker, prev_imp)
                win._import_worker = None

            imp_cls = _resolve_main_window_symbol("_ProjectImportWorker", lambda: ProjectImportWorker)
            imp_worker = imp_cls(win.engine, path)
            win._import_worker = imp_worker

            def _on_import_status(s):
                if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                    return
                if hasattr(win, "lbl_processing_status") and _is_valid_qobj(win.lbl_processing_status):
                    win.lbl_processing_status.setText(s)
                self._call_hook("_show_temporary_status", self.show_temporary_status, s)

            def _on_import_err(err, w=imp_worker):
                if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                    return
                win._importing_from_recovery = False
                win._pending_library_project_id = None
                self.release_completed_worker("_import_worker", expected_worker=w)
                if hasattr(win, "bar_processing") and _is_valid_qobj(win.bar_processing):
                    win.bar_processing.set_value(0)
                if hasattr(win, "go_to_page"):
                    win.go_to_page(getattr(win, "_pre_import_stack_idx", 0))
                left_was_vis, right_was_vis = getattr(win, "_pre_import_panels_state", (False, False))
                if getattr(win, "_panel_left", None) is not None and _is_valid_qobj(win._panel_left):
                    win._panel_left.setVisible(bool(left_was_vis))
                if getattr(win, "_panel_right", None) is not None and _is_valid_qobj(win._panel_right):
                    win._panel_right.setVisible(bool(right_was_vis))
                self._call_hook("_show_temporary_status", self.show_temporary_status, f"Import error: {err}")
                msgbox_cls = _resolve_main_window_symbol(
                    "CustomMsgBox",
                    lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
                )
                msgbox_cls(win, win.txt("lbl_error"), f"{win.txt('msg_load_project_failed')}:\n{err}", win.txt("btn_ok")).exec()

            imp_worker.status_updated.connect(_on_import_status)
            imp_worker.finished_error.connect(_on_import_err)
            imp_worker.finished_success.connect(getattr(win, "_apply_imported_project", self.apply_imported_project))
            imp_worker.start()

        except Exception as e:
            from osdoc import log_error as _le
            _le(f"_on_import_project initialization error: {e}")

    def apply_imported_project(self, state: dict, meta: dict):
        """Apply loaded project state on GUI thread, validating media/timeline before wiping active session."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        msgbox_cls = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        overlay_cls = _resolve_main_window_symbol("WorkspaceWarningOverlay", lambda: None)

        try:
            if hasattr(win, "bar_processing") and _is_valid_qobj(win.bar_processing):
                win.bar_processing.set_value(0)
            self.release_completed_worker("_import_worker")

            bws_extras = meta.get("bws_extras")
            missing_media = meta.get("missing_media", [])
            target_name = meta.get("target_name", "")

            found_tl = meta.get("found_tl")
            is_exact = meta.get("is_exact", False)
            exists_by_name = meta.get("exists_by_name", False)

            if (
                found_tl is None
                and not exists_by_name
                and bws_extras
                and bws_extras.get("timeline_fingerprint")
                and getattr(win, "resolve_handler", None)
                and win.resolve_handler.is_connected()
            ):
                try:
                    found_tl, is_exact = win.resolve_handler.find_timeline_by_fingerprint(
                        bws_extras["timeline_fingerprint"], preferred_name=target_name
                    )
                    if not (found_tl and is_exact) and target_name:
                        exists_by_name = win.resolve_handler.timeline_exists(target_name)
                except Exception as _fe:
                    from osdoc import log_error as _le
                    _le(f"fingerprint matching fallback error: {_fe}")

            from_main_window = getattr(win, "_pre_import_stack_idx", 0) != 2

            prev_source = getattr(win, "_transcription_source", None)
            prev_source_type = getattr(win, "current_source_type", "resolve")
            prev_recipe = getattr(win, "_assembly_recipe", None)
            prev_inventory = getattr(win, "_media_inventory", None)
            prev_drt = getattr(win, "_extracted_drt_path", None)
            prev_xml = getattr(win, "_extracted_xml_path", None)
            prev_left_vis = bool(hasattr(win, "_panel_left") and win._panel_left is not None and win._panel_left.isVisible())
            prev_right_vis = bool(hasattr(win, "_panel_right") and win._panel_right is not None and win._panel_right.isVisible())

            def _restore_prev_on_cancel():
                win._importing_from_recovery = False
                win._pending_library_project_id = None
                win._transcription_source = prev_source
                win.current_source_type = prev_source_type
                win._assembly_recipe = prev_recipe
                win._media_inventory = prev_inventory
                win._extracted_drt_path = prev_drt
                win._extracted_xml_path = prev_xml
                win.go_to_page(getattr(win, "_pre_import_stack_idx", 0))
                left_was_vis, right_was_vis = getattr(
                    win, "_pre_import_panels_state", (prev_left_vis, prev_right_vis)
                )
                if getattr(win, "_panel_left", None) is not None and _is_valid_qobj(win._panel_left):
                    win._panel_left.setVisible(bool(left_was_vis))
                if getattr(win, "_panel_right", None) is not None and _is_valid_qobj(win._panel_right):
                    win._panel_right.setVisible(bool(right_was_vis))

            imported_snapshot = state.get("transcription_source")
            if not imported_snapshot and "settings" in state:
                imported_snapshot = (state.get("settings") or {}).get("transcription_source")

            if imported_snapshot:
                win._transcription_source = imported_snapshot
                snap_st = imported_snapshot.get("source_type")
                if snap_st in ("file", "resolve"):
                    win.current_source_type = snap_st
                elif imported_snapshot.get("source_file") or imported_snapshot.get("source_files"):
                    win.current_source_type = "file"
                else:
                    win.current_source_type = "resolve"
                track_names = imported_snapshot.get("track_names", [])
                all_tl_tracks = imported_snapshot.get("all_tracks", True)
                tracks_str = win.txt("txt_all") if (not track_names or all_tl_tracks) else ", ".join(sorted(track_names))
            else:
                win._transcription_source = None
                win.current_source_type = "resolve"
                tracks_str = win.txt("txt_all")

            # Validate BWS extras BEFORE wiping active session
            if bws_extras:
                win._assembly_recipe = bws_extras.get("assembly_recipe")
                win._media_inventory = bws_extras.get("media_inventory")
                win._extracted_drt_path = bws_extras.get("drt_path")
                win._extracted_xml_path = bws_extras.get("xml_path")

                if missing_media and overlay_cls is not None:
                    files_str = ""
                    for m in missing_media[:5]:
                        files_str += f"- {m.get('basename', 'Unknown')}\n"
                    if len(missing_media) > 5:
                        files_str += f"... [+ {len(missing_media)-5}]\n"

                    msg_text = win.txt("bws_media_missing_desc").replace("{files}", files_str.strip())
                    msg_box = overlay_cls(
                        win._stack,
                        win.txt("bws_media_missing_title"),
                        msg_text,
                        win.txt("bws_btn_continue"),
                        btn_cancel_text=win.txt("btn_cancel"),
                    )
                    if msg_box.exec() != QDialog.Accepted:
                        _restore_prev_on_cancel()
                        return

                if (
                    bws_extras.get("timeline_fingerprint")
                    and getattr(win, "resolve_handler", None)
                    and win.resolve_handler.is_connected()
                ):
                    if found_tl and is_exact:
                        if target_name and target_name != found_tl and win._transcription_source is not None:
                            win._transcription_source["timeline_name"] = found_tl
                            if hasattr(win, "_title_bar"):
                                win._title_bar.set_source_info(found_tl, tracks_str)
                    elif overlay_cls is not None:
                        cand_import_path = win._extracted_drt_path or getattr(win, "_extracted_xml_path", None)
                        if exists_by_name:
                            msg_box = overlay_cls(
                                win._stack,
                                win.txt("bws_timeline_changed_title"),
                                win.txt("bws_timeline_changed_desc").format(tl=target_name),
                                win.txt("bws_btn_continue"),
                                btn_reject_text=win.txt("bws_btn_import_drt") if cand_import_path else None,
                                btn_cancel_text=win.txt("btn_cancel"),
                            )
                            res = msg_box.exec()
                            if res == -1:
                                _restore_prev_on_cancel()
                                return
                            if res != QDialog.Accepted and cand_import_path:
                                win._import_bws_timeline_fallback(target_name, tracks_str)
                        elif cand_import_path:
                            msg_box = overlay_cls(
                                win._stack,
                                win.txt("bws_missing_timeline_title"),
                                win.txt("bws_missing_timeline_desc").format(tl=target_name),
                                win.txt("bws_btn_import_drt"),
                                btn_cancel_text=win.txt("btn_cancel"),
                            )
                            res = msg_box.exec()
                            if res == -1:
                                _restore_prev_on_cancel()
                                return
                            if res == QDialog.Accepted:
                                win._import_bws_timeline_fallback(target_name, tracks_str)

            # Committed to loading the imported project: isolate from previous session
            self._call_hook(
                "_reset_session_media_state",
                self.reset_session_media_state,
                clear_clips_info=True,
                clear_bws_extras=not bool(bws_extras),
                clear_undo=True,
            )

            imported_auto_cut = state.get("auto_cut_colors")
            if not isinstance(imported_auto_cut, list):
                imported_auto_cut = []
            win._apply_project_auto_cut_colors(imported_auto_cut, refresh_preview=False)

            analysis_time = state.get("analysis_time", "")
            if analysis_time and hasattr(win, "lbl_analysis_duration"):
                time_match = re.search(r"\d+:\d+", analysis_time)
                raw_time = time_match.group(0) if time_match else analysis_time
                win._last_analysis_time_raw = raw_time
                if len(raw_time) > 0 and raw_time[0].isdigit():
                    win.lbl_analysis_duration.setText(win.txt("txt_analyzed_in").replace("{time}", raw_time))
                else:
                    win.lbl_analysis_duration.setText(raw_time)
                win.lbl_analysis_duration.setVisible(True)
            elif hasattr(win, "lbl_analysis_duration"):
                win.lbl_analysis_duration.setVisible(False)

            words = state.get("words_data", []) or []
            if words and isinstance(words[0], dict) and hasattr(win, "engine") and win.engine is not None:
                imp_clips = words[0].get("clips_info")
                snap_src = win._transcription_source or {}
                snap_files = snap_src.get("source_files") or ([snap_src["source_file"]] if snap_src.get("source_file") else [])
                needs_heal = (
                    (not imp_clips and getattr(win, "current_source_type", "resolve") == "file" and bool(snap_files))
                    or any(float(c.get("duration") or 0.0) <= 0.0 for c in (imp_clips or []) if isinstance(c, dict))
                )
                if needs_heal and hasattr(win.engine, "heal_clips_info"):
                    try:
                        imp_prefs = win.engine.load_preferences() if hasattr(win.engine, "load_preferences") else {}
                        imp_clips = win.engine.heal_clips_info(
                            imp_clips,
                            words_data=words,
                            source_files=snap_files,
                            prefs=imp_prefs,
                        )
                        if imp_clips:
                            words[0]["clips_info"] = imp_clips
                    except Exception:
                        pass
                if imp_clips:
                    win.engine.current_clips_info = copy.deepcopy(imp_clips)
                    if len(imp_clips) > 1:
                        win._current_clips_layout = compute_clips_layout(imp_clips)
                imp_proxy = words[0].get("proxy_video_path")
                if imp_proxy and os.path.isfile(imp_proxy):
                    win.engine.current_proxy_video_path = imp_proxy

            sbs_cache = state.get("sbs_cache")
            if sbs_cache:
                win._sbs_last_script_hash = sbs_cache.get("hash")
                if hasattr(win, "text_canvas"):
                    win.text_canvas.sbs_rows = sbs_cache.get("rows", [])
            else:
                win._sbs_last_script_hash = None
                if hasattr(win, "text_canvas"):
                    win.text_canvas.sbs_rows = []

            if hasattr(win, "text_script") and "script_content" in state:
                win.text_script.setPlainText(state["script_content"] or "")
                if not sbs_cache and state.get("script_content") and state.get("words_data"):
                    import algorithms as _alg
                    if _alg.has_valid_script_mapping(state["words_data"]):
                        win._sbs_last_script_hash = _alg.compute_script_hash(state["script_content"])

            if hasattr(win, "text_canvas"):
                win.show_hidden_start = True
                win.text_canvas.load_data(state.get("words_data", []))
                win._show_transcript_view()

            saved_chapters = state.get("chapters", [])
            saved_current_idx = state.get("current_chapter_idx", -1)
            if saved_chapters:
                win._chapters = saved_chapters
                if not (
                    isinstance(saved_current_idx, int)
                    and not isinstance(saved_current_idx, bool)
                    and 0 <= saved_current_idx < len(saved_chapters)
                ):
                    saved_current_idx = 0
                win._current_chapter_idx = saved_current_idx
            else:
                win._chapters = [{
                    "name": win.txt("titlebar_original"),
                    "tl_name": win._transcription_source.get("timeline_name", "") if getattr(win, "_transcription_source", None) else "",
                    "words": copy.deepcopy(state.get("words_data", [])),
                }]
                win._current_chapter_idx = 0

            if win._chapters and hasattr(win, "_title_bar") and hasattr(win._title_bar, "chapter_dropdown"):
                win._title_bar.chapter_dropdown.options_list = [ch["name"] for ch in win._chapters]
                if 0 <= win._current_chapter_idx < len(win._chapters):
                    win._title_bar.chapter_dropdown.setText(win._chapters[win._current_chapter_idx]["name"])
                win._title_bar.update_dropdown_placement()

            if hasattr(win, "audio_preview"):
                extracted_audio = bws_extras.get("audio_path") if bws_extras else None
                if not extracted_audio:
                    words = state.get("words_data", [])
                    if words and words[0].get("meta_audio_path"):
                        extracted_audio = words[0].get("meta_audio_path")

                if win.current_source_type == "file":
                    imp_snap = getattr(win, "_transcription_source", None) or {}
                    imp_files = [
                        sf for sf in (imp_snap.get("source_files") or [])
                        if sf and os.path.isfile(sf)
                    ]
                    if imp_files and not getattr(win.engine, "current_proxy_video_path", None):
                        self._call_hook("_maybe_start_background_proxy", self.maybe_start_background_proxy, imp_files)

                if extracted_audio and os.path.exists(extracted_audio):
                    win.audio_preview.original_audio_path = extracted_audio
                    if hasattr(win.audio_preview, "waveform_timeline"):
                        win.audio_preview.waveform_timeline.load_from_audio(extracted_audio)
                        if getattr(win, "_current_clips_layout", None):
                            win.audio_preview.waveform_timeline.set_clips_layout(win._current_clips_layout)
                        win.audio_preview.waveform_timeline.set_words_data(state.get("words_data", []))
                    win.audio_preview.check_audio_availability()
                elif not from_main_window:
                    win.audio_preview.check_audio_availability()

            if not (
                hasattr(win, "audio_preview")
                and hasattr(win.audio_preview, "waveform_timeline")
                and (bws_extras.get("audio_path") if bws_extras else (state.get("words_data") and state["words_data"][0].get("meta_audio_path")))
            ):
                win._refresh_cut_preview()

            is_file_imp = win.current_source_type == "file"
            if hasattr(win, "btn_assemble") and win.btn_assemble is not None:
                win.btn_assemble.set_export_mode(is_file_imp)
            if hasattr(win, "_update_assembly_file_mode"):
                win._update_assembly_file_mode(is_file_imp)

            if getattr(win, "_transcription_source", None):
                snap = win._transcription_source
                tl_name = snap.get("timeline_name", "")
                track_names = snap.get("track_names", [])
                all_tl_tracks = snap.get("all_tracks", True)
                tracks_str = win.txt("txt_all") if (not track_names or all_tl_tracks) else ", ".join(sorted(track_names))
                if hasattr(win, "_title_bar"):
                    win._title_bar.activate_transcription_mode()
                    win._title_bar.set_source_info(tl_name, tracks_str)

            if from_main_window:
                if hasattr(win, "go_to_page"):
                    win.go_to_page(2)
                if hasattr(win, "btn_nav_script") and not getattr(win.btn_nav_script, "is_active", False):
                    win._toggle_activity("script_analysis")
                if hasattr(win, "btn_nav_main") and not getattr(win.btn_nav_main, "is_active", False):
                    win._toggle_activity("main_panel")

            is_rec = bool(getattr(win, "_importing_from_recovery", False))
            win._importing_from_recovery = False
            tracker = getattr(win, "project_dirty_tracker", None)
            if tracker is not None and hasattr(tracker, "mark_loaded"):
                tracker.mark_loaded(
                    saved_path=None if is_rec else meta.get("imported_path"),
                    is_recovery=is_rec,
                )

            pending_pid = getattr(win, "_pending_library_project_id", None)
            win._pending_library_project_id = None
            asm_mgr = getattr(win, "autosave_manager", None)
            if asm_mgr is not None:
                if pending_pid and hasattr(asm_mgr, "set_active_project_id"):
                    try:
                        asm_mgr.set_active_project_id(pending_pid)
                    except ValueError:
                        if hasattr(asm_mgr, "begin_new_project"):
                            asm_mgr.begin_new_project()
                elif hasattr(asm_mgr, "begin_new_project"):
                    new_pid = asm_mgr.begin_new_project()
                    # Register external .bws/.json imports in the library without marking project dirty (Point 19).
                    if new_pid and hasattr(asm_mgr, "schedule") and callable(getattr(win, "_build_autosave_payload", None)):
                        try:
                            asm_mgr.schedule(win._build_autosave_payload, immediate=True)
                        except TypeError:
                            asm_mgr.schedule(win._build_autosave_payload)

        except Exception as e:
            win._importing_from_recovery = False
            win._pending_library_project_id = None
            from osdoc import log_error
            log_error(f"Failed to load project: {e}\n{traceback.format_exc()}")
            msgbox_cls(win, win.txt("lbl_error"), f"{win.txt('msg_load_project_failed')}:\n{e}", win.txt("btn_ok")).exec()

    def trigger_silence_recompute(self):
        """Debounced trigger for FFmpeg silence detection when threshold changes."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        tmr = getattr(win, "_silence_debounce_timer", None)
        if tmr is None or not _is_valid_qobj(tmr):
            tmr = self._make_timer(single_shot=True)
            tmr.timeout.connect(getattr(win, "_run_silence_recompute", self.run_silence_recompute))
            win._silence_debounce_timer = tmr
        tmr.start(350)

    def run_silence_recompute(self):
        """Asynchronously run FFmpeg silence detection on active audio, retiring stale workers without blocking."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        canvas = getattr(win, "text_canvas", None)
        if not canvas or not canvas.words_data:
            return

        active_wav = None
        if canvas.words_data and len(canvas.words_data) > 0:
            active_wav = canvas.words_data[0].get("meta_audio_path")
        if not active_wav or not os.path.isfile(active_wav):
            active_wav = getattr(win.engine, "current_analysis_audio_path", None) or getattr(win.engine, "last_audio_path", None)
        if (not active_wav or not os.path.isfile(active_wav)) and hasattr(win, "audio_preview"):
            active_wav = getattr(win.audio_preview, "original_audio_path", None)

        if not active_wav or not os.path.isfile(active_wav):
            win._refresh_cut_preview()
            return

        prefs = win.engine.load_preferences() or {}
        thresh_val = None
        pending_sil = getattr(win, "_pending_silence_prefs", None)
        if isinstance(pending_sil, dict) and "panel_silence_threshold_db" in pending_sil:
            try:
                thresh_val = float(pending_sil["panel_silence_threshold_db"])
            except Exception:
                thresh_val = None
        if thresh_val is None and hasattr(win, "spin_thresh") and win.spin_thresh is not None:
            try:
                thresh_val = float(win.spin_thresh.text().replace(",", ".").strip())
            except Exception:
                thresh_val = None
        if thresh_val is None:
            thresh_val = float(prefs.get("panel_silence_threshold_db", prefs.get("silence_threshold_db", -42.0)))
        min_dur_val = float(prefs.get("silence_min_dur", 0.2))
        pad_s = float(prefs.get("ui_spin_pad", 0.05))
        auto_thresh = (
            bool(win.tgl_silence_auto_thresh.isChecked())
            if hasattr(win, "tgl_silence_auto_thresh")
            else bool(prefs.get("silence_auto_threshold", True))
        )
        use_vad = bool(prefs.get("silence_vad_guard", True))

        prev_worker = getattr(win, "_silence_detect_worker", None)
        if prev_worker is not None:
            self._call_hook("_retire_background_worker", self.retire_background_worker, prev_worker)
            win._silence_detect_worker = None

        worker = SilenceDetectWorker(win.engine, active_wav, thresh_val, min_dur_val, pad_s, auto_thresh, use_vad)

        def _on_detected(new_silences, sil_meta):
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                return
            # INVARIANT (Point 10C): Ignore stale results from superseded silence workers.
            if worker is not getattr(win, "_silence_detect_worker", None):
                return
            # INVARIANT (Point 14): Preserve existing valid silence cuts on transient detection errors.
            if isinstance(sil_meta, dict) and sil_meta.get("error"):
                from osdoc import log_warn
                log_warn(f"Silence recompute failed, preserving existing silences: {sil_meta.get('error')}")
                self.release_completed_worker("_silence_detect_worker", expected_worker=worker)
                return
            if canvas and _is_valid_qobj(canvas) and canvas.words_data and isinstance(canvas.words_data[0], dict):
                canvas.words_data[0]["meta_global_silence"] = new_silences
                if isinstance(sil_meta, dict):
                    if sil_meta.get("auto_threshold_db") is not None:
                        canvas.words_data[0]["meta_silence_auto_threshold_db"] = sil_meta.get("auto_threshold_db")
                    if sil_meta.get("noise_floor_db") is not None:
                        canvas.words_data[0]["meta_silence_noise_floor_db"] = sil_meta.get("noise_floor_db")
                    if sil_meta.get("speech_p85_db") is not None:
                        canvas.words_data[0]["meta_silence_speech_p85_db"] = sil_meta.get("speech_p85_db")
                    canvas.words_data[0]["meta_silence_threshold_used_db"] = sil_meta.get("threshold_used_db")
                    canvas.words_data[0]["meta_silence_auto_mode"] = bool(auto_thresh)
                    if auto_thresh and hasattr(win, "_update_silence_auto_thresh_ui"):
                        win._update_silence_auto_thresh_ui(True, computed_db=sil_meta.get("auto_threshold_db"))
                if callable(getattr(win, "mark_project_dirty", None)):
                    win.mark_project_dirty("silence_recompute")
            win._refresh_cut_preview()
            self.release_completed_worker("_silence_detect_worker", expected_worker=worker)

        worker.detected.connect(_on_detected)
        win._silence_detect_worker = worker
        worker.start()

    # ------------------------------------------------------------------
    # 6. Serialized Post-Startup Checks, Updates & Idle Settings Preload
    # ------------------------------------------------------------------

    def schedule_startup_checks(self):
        """
        Schedule strictly serialized post-startup checks:
        500ms -> check_telemetry() -> 150ms -> _check_crash_recovery() -> 800ms -> _start_update_check().
        """
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return

        for t_attr in ("_startup_telemetry_timer", "_startup_crash_timer", "_startup_update_timer"):
            t_old = getattr(win, t_attr, None)
            if t_old is not None and _is_valid_qobj(t_old):
                try:
                    t_old.stop()
                except Exception:
                    pass

        t_tel = getattr(win, "_startup_telemetry_timer", None)
        if t_tel is None or not _is_valid_qobj(t_tel):
            t_tel = self._make_timer(single_shot=True)
            win._startup_telemetry_timer = t_tel
        else:
            try:
                t_tel.timeout.disconnect()
            except Exception:
                pass

        t_crash = getattr(win, "_startup_crash_timer", None)
        if t_crash is None or not _is_valid_qobj(t_crash):
            t_crash = self._make_timer(single_shot=True)
            win._startup_crash_timer = t_crash
        else:
            try:
                t_crash.timeout.disconnect()
            except Exception:
                pass

        t_upd = getattr(win, "_startup_update_timer", None)
        if t_upd is None or not _is_valid_qobj(t_upd):
            t_upd = self._make_timer(single_shot=True)
            win._startup_update_timer = t_upd
        else:
            try:
                t_upd.timeout.disconnect()
            except Exception:
                pass

        mw_cls = _resolve_main_window_symbol("BadWordsGUI", lambda: None)

        def _capture_startup_cb(method_name: str, fallback_fn):
            # INVARIANT (Point 10C): Preserve callbacks patched only for the duration of
            # `with patch.object(BadWordsGUI, ...): win = BadWordsGUI(...)` (mirroring QTimer.singleShot).
            if mw_cls is not None and isinstance(win, mw_cls):
                bound = getattr(win, method_name, None)
                if callable(bound):
                    bound_func = getattr(bound, "__func__", bound)
                    if getattr(bound_func, "__qualname__", "") != f"BadWordsGUI.{method_name}":
                        return bound
            return lambda: self._call_hook(method_name, fallback_fn)

        tel_cb = _capture_startup_cb("check_telemetry", self.check_telemetry)
        crash_cb = _capture_startup_cb("_check_crash_recovery", self.check_crash_recovery)
        upd_cb = _capture_startup_cb("_start_update_check", self.start_update_check)

        def _step_update():
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                return
            upd_cb()

        def _step_crash():
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                return
            try:
                crash_cb()
            except Exception as exc:
                from osdoc import log_error
                log_error(f"Startup crash recovery check failed: {exc}")
            finally:
                if not getattr(win, "_is_closing", False) and _is_valid_qobj(win):
                    t_upd.start(800)

        def _step_telemetry():
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                return
            try:
                tel_cb()
            except Exception as exc:
                from osdoc import log_error
                log_error(f"Startup telemetry check failed: {exc}")
            finally:
                if not getattr(win, "_is_closing", False) and _is_valid_qobj(win):
                    t_crash.start(150)

        t_tel.timeout.connect(_step_telemetry)
        t_crash.timeout.connect(_step_crash)
        t_upd.timeout.connect(_step_update)
        t_tel.start(500)

    def check_telemetry(self):
        """Show first-launch consent for new users or dedicated crash-report prompt for existing users."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        try:
            prev_lang = getattr(win, "lang", None)
            dialog_shown = False
            opt_in = win.engine.os_doc.get_telemetry_pref("telemetry_opt_in")
            auto_crash = win.engine.os_doc.get_telemetry_pref("auto_crash_report")

            if opt_in is None:
                tp_cls = _resolve_main_window_symbol(
                    "TelemetryPopup",
                    lambda: __import__("gui.components.dialogs", fromlist=["TelemetryPopup"]).TelemetryPopup,
                )
                dialog_shown = True
                tp_cls(win.engine, parent=win).exec()
            else:
                if opt_in is True:
                    win.engine.send_telemetry_ping("app_started")
                if auto_crash is None:
                    cr_cls = _resolve_main_window_symbol(
                        "CrashReportConsentDialog",
                        lambda: __import__("gui.components.dialogs", fromlist=["CrashReportConsentDialog"]).CrashReportConsentDialog,
                    )
                    dialog_shown = True
                    cr_cls(win.engine, parent=win).exec()

            if (
                dialog_shown
                and prev_lang is not None
                and not getattr(win, "_is_closing", False)
                and _is_valid_qobj(win)
                and callable(getattr(win, "isVisible", None))
                and win.isVisible()
                and callable(getattr(win, "rebuild_ui_for_scale", None))
            ):
                prefs = win.engine.load_preferences() or {}
                if isinstance(prefs, dict):
                    new_lang = prefs.get("gui_lang")
                    if new_lang and new_lang != prev_lang and new_lang in config.TRANS:
                        win.rebuild_ui_for_scale()
        except Exception as exc:
            from osdoc import log_error
            log_error(f"check_telemetry failed: {exc}")
        finally:
            if not getattr(win, "_is_closing", False) and _is_valid_qobj(win):
                self._call_hook("check_v4_migration_notice", self.check_v4_migration_notice)

    def check_v4_migration_notice(self):
        """Show V4MigrationDialog once if upgrading from 3.x to 4.0.0 via legacy updater."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        try:
            prefs = win.engine.load_preferences() or {}
            if prefs.get("v4_migration_notified", True):
                return

            dirs_to_check = [win.engine.os_doc.install_dir, os.path.dirname(win.engine.os_doc.install_dir)]
            for d in dirs_to_check:
                marker = os.path.join(d, ".v4_migration_notified")
                if os.path.isfile(marker):
                    win.engine.save_preferences({"v4_migration_notified": True})
                    return

            from gui.dialogs.v4_migration_dialog import V4MigrationDialog
            lang = prefs.get("gui_lang", "en")
            V4MigrationDialog(lang=lang, parent=win).exec()

            win.engine.save_preferences({"v4_migration_notified": True})
            for d in dirs_to_check:
                try:
                    with open(os.path.join(d, ".v4_migration_notified"), "w", encoding="utf-8") as f:
                        f.write("1\n")
                except Exception:
                    pass
        except Exception as e:
            from osdoc import log_error
            log_error(f"check_v4_migration_notice failed: {e}")

    def check_crash_recovery(self):
        """Check for an unclean previous exit and offer recovery unless user already started work."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return

        from engine.bws_project import inspect_recovery_candidate

        autosave_dir = win.engine.os_doc.get_autosave_dir()
        flag_path = os.path.join(autosave_dir, ".clean_exit")
        cand = inspect_recovery_candidate(
            autosave_dir,
            default_project_name=win.txt("lbl_untitled_project", "Untitled Project"),
        )

        st = getattr(win, "_stack", None)
        on_busy_page = False
        if st is not None and hasattr(st, "currentIndex"):
            try:
                on_busy_page = int(st.currentIndex()) in (1, 2)
            except Exception:
                on_busy_page = False

        if cand is not None and not on_busy_page:
            try:
                proj_name = cand["project_name"]
                timestamp = cand["timestamp"]
                msg_text = win.txt("msg_crash_desc").format(project=proj_name, time=timestamp)

                overlay_cls = _resolve_main_window_symbol("WorkspaceWarningOverlay", lambda: None)
                if overlay_cls is not None:
                    msg_box = overlay_cls(
                        win._stack,
                        win.txt("msg_crash_title"),
                        msg_text,
                        win.txt("btn_restore"),
                        btn_cancel_text=win.txt("btn_discard"),
                    )
                    if msg_box.exec() == QDialog.Accepted:
                        win._importing_from_recovery = True
                        win._pending_library_project_id = cand.get("project_id") or None
                        self._call_hook("_on_import_project", self.on_import_project, override_path=cand["save_path"])
                    else:
                        asm_mgr = getattr(win, "autosave_manager", None)
                        if asm_mgr is not None and hasattr(asm_mgr, "discard_autosave"):
                            asm_mgr.discard_autosave()
            except Exception as e:
                win._importing_from_recovery = False
                win._pending_library_project_id = None
                from osdoc import log_error
                log_error(f"Failed to check crash recovery: {e}")

        try:
            if os.path.exists(flag_path):
                os.remove(flag_path)
        except Exception:
            pass

    def open_update_dialog(self, latest_ver: str, gh_url: str, gl_url: str):
        """Open UpdateNotifyDialog manually (e.g. from settings version card)."""
        self._call_hook("_show_update_dialog", self.show_update_dialog, latest_ver, gh_url, gl_url, is_manual=True)

    def start_update_check(self):
        """Start background update-check thread if enabled and not already running."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        if _is_thread_running(getattr(win, "_update_thread", None)):
            return
        try:
            prefs = win.engine.load_preferences() or {}
            notify = bool(prefs.get("auto_check_updates", True))
            auto = bool(prefs.get("auto_update_on_start", False))
            include_beta = bool(prefs.get("update_include_beta", False))

            if not notify:
                return

            upd_thr_cls = _resolve_main_window_symbol(
                "UpdateCheckThread",
                lambda: __import__("gui.components.dialogs", fromlist=["UpdateCheckThread"]).UpdateCheckThread,
            )
            parent_obj = win if isinstance(win, QObject) else None
            win._update_thread = upd_thr_cls(config.VERSION, include_beta=include_beta, parent=parent_obj)

            if auto:
                win._update_thread.update_available.connect(getattr(win, "_do_silent_auto_update", self.do_silent_auto_update))
            else:
                win._update_thread.update_available.connect(getattr(win, "_show_update_dialog", self.show_update_dialog))

            win._update_thread.start()
        except Exception as e:
            from osdoc import log_error
            log_error(f"[UpdateCheck] Failed to start check thread: {e}")
            try:
                from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                if is_technical_update_error(str(e)):
                    send_nonfatal_technical_report(
                        "Updater failure (startup check)",
                        str(e),
                        tb_text=traceback.format_exc(),
                    )
            except Exception:
                pass

    def do_silent_auto_update(self, latest_ver: str, gh_url: str, gl_url: str, release_notes: str = ""):
        """Run update script in a background daemon thread without blocking GUI or Resolve IPC."""
        win = self.win
        from osdoc import log_info, log_error
        from engine.updater_service import is_update_in_progress, run_inline_updater_script
        from gui.utils import safe_emit

        if is_update_in_progress():
            log_info("[AutoUpdate] Skipping silent auto-update because another update is already running.")
            return

        log_info(f"[AutoUpdate] Silent auto-update to {latest_ver} starting in background...")

        upd_dlg_cls = _resolve_main_window_symbol(
            "UpdateNotifyDialog",
            lambda: __import__("gui.components.dialogs", fromlist=["UpdateNotifyDialog"]).UpdateNotifyDialog,
        )

        is_win = win.engine.os_doc.is_win
        urls = [upd_dlg_cls._UPDATE_SCRIPT, upd_dlg_cls._UPDATE_SCRIPT_GL]
        install_dir = getattr(win.engine.os_doc, "install_dir", "")

        class _Bridge(QObject):
            done = Signal(bool, str)

        _bridge = _Bridge(win if isinstance(win, QObject) else None)

        def _notify_done(success: bool, err: str) -> None:
            # INVARIANT (#032): Main window may close/destroy _bridge while silent update runs.
            if safe_emit(_bridge, _bridge.done, success, err):
                return
            if success:
                log_info(f"[AutoUpdate] Update to {latest_ver} applied silently (window closed).")
            else:
                log_error(f"[AutoUpdate] Silent update failed (window closed): {err}")

        def _on_done(success, err):
            if not _is_valid_qobj(win) or getattr(win, "_is_closing", False):
                if success:
                    log_info(f"[AutoUpdate] Update to {latest_ver} applied silently (window closed).")
                else:
                    log_error(f"[AutoUpdate] Silent update failed (window closed): {err}")
                return
            if success:
                log_info(f"[AutoUpdate] Update to {latest_ver} applied silently. Restart to load new version.")
                win._pending_update_ver = latest_ver
                self._call_hook("_show_auto_update_done", self.show_auto_update_done, latest_ver)
            else:
                log_error(f"[AutoUpdate] Silent update failed: {err}")
                try:
                    from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                    if is_technical_update_error(err):
                        send_nonfatal_technical_report(
                            "Updater failure (silent)",
                            err,
                            extra_context={"target_version": latest_ver},
                        )
                except Exception:
                    pass

        _bridge.done.connect(_on_done)

        def _worker():
            success, err = run_inline_updater_script(
                install_dir=install_dir,
                target_ver=latest_ver,
                is_win=is_win,
                urls=urls,
                os_doc=getattr(win.engine, "os_doc", None),
                stage_only=True,
                log_prefix="[AutoUpdate]",
            )
            _notify_done(success, err)

        threading.Thread(target=_worker, daemon=True).start()

    def show_auto_update_done(self, latest_ver: str):
        """Show a non-blocking notice: update staged/applied, please restart."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        try:
            from engine.updater_service import has_pending_update
            msgbox_cls = _resolve_main_window_symbol(
                "CustomMsgBox",
                lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
            )
            inst_dir = getattr(getattr(getattr(win, "engine", None), "os_doc", None), "install_dir", "")
            msg_key = "update_notify_staged_ready" if (isinstance(inst_dir, str) and has_pending_update(inst_dir)) else "update_notify_success"
            msgbox_cls(win, win.txt("update_notify_title"), win.txt(msg_key), win.txt("btn_ok")).exec()
        except Exception as e:
            from osdoc import log_error
            log_error(f"[AutoUpdate] Could not show restart notice: {e}")

    def show_update_dialog(
        self,
        latest_ver: str,
        gh_url: str,
        gl_url: str,
        release_notes: str = "",
        is_manual: bool = False,
    ):
        """Show UpdateNotifyDialog on the GUI thread (deferring automatic popups while Page 1 is loading)."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return

        if not is_manual:
            from engine.updater_service import is_update_in_progress
            if getattr(win, "_pending_update_ver", None) == latest_ver or is_update_in_progress():
                return
            st = getattr(win, "_stack", None)
            on_loading = False
            if st is not None and hasattr(st, "currentIndex"):
                try:
                    on_loading = int(st.currentIndex()) == 1
                except Exception:
                    on_loading = False
            if on_loading:
                tmr = getattr(win, "_deferred_update_timer", None)
                if tmr is None or not _is_valid_qobj(tmr):
                    tmr = self._make_timer(single_shot=True)
                    win._deferred_update_timer = tmr
                else:
                    tmr.stop()
                    try:
                        tmr.timeout.disconnect()
                    except Exception:
                        pass
                tmr.timeout.connect(
                    lambda lv=latest_ver, gu=gh_url, gl=gl_url, rn=release_notes: self.show_update_dialog(
                        lv, gu, gl, release_notes=rn, is_manual=False
                    )
                )
                tmr.start(1500)
                return

        try:
            from gui.dialogs.update_dialog import is_prerelease_version
            upd_dlg_cls = _resolve_main_window_symbol(
                "UpdateNotifyDialog",
                lambda: __import__("gui.components.dialogs", fromlist=["UpdateNotifyDialog"]).UpdateNotifyDialog,
            )
            is_win = win.engine.os_doc.is_win
            is_mac = getattr(win.engine.os_doc, "is_mac", False)
            install_dir = win.engine.os_doc.install_dir
            is_pre = bool(getattr(getattr(win, "_update_thread", None), "latest_is_prerelease", False)) or is_prerelease_version(latest_ver)
            ver_notes = list(getattr(getattr(win, "_update_thread", None), "version_notes", None) or [])
            dlg = upd_dlg_cls(
                parent=win,
                lang=win.lang,
                current_ver=config.VERSION,
                latest_ver=latest_ver,
                gh_url=gh_url,
                gl_url=gl_url,
                is_win=is_win,
                is_mac=is_mac,
                install_dir=install_dir,
                release_notes=release_notes,
                is_prerelease=is_pre,
                version_notes=ver_notes or None,
            )
            dlg.exec()
        except Exception as e:
            from osdoc import log_error
            log_error(f"[UpdateCheck] Failed to show update dialog: {e}")

    def is_analysis_active_for_preload(self) -> bool:
        """True while AI analysis, Fast Silence, project import, or shutdown is active."""
        win = self.win
        if getattr(win, "_is_closing", False) or getattr(win, "_is_live_transcribing", False):
            return True
        if _is_thread_running(getattr(win, "_analysis_worker", None)):
            return True
        if _is_thread_running(getattr(win, "_import_worker", None)):
            return True
        st = getattr(win, "_stack", None)
        if st is not None:
            try:
                if st.currentIndex() == 1:
                    return True
            except Exception:
                pass
        return False

    def start_idle_settings_preload(self):
        """Quietly construct and preload SettingsDialog ~1s after MainWindow shows (never during analysis)."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        if getattr(win, "_settings_dialog", None) is not None:
            return
        if self.is_analysis_active_for_preload():
            tmr = getattr(win, "_settings_preload_timer", None)
            if tmr is None or not _is_valid_qobj(tmr):
                tmr = self._make_timer(single_shot=True)
                tmr.timeout.connect(getattr(win, "_start_idle_settings_preload", self.start_idle_settings_preload))
                win._settings_preload_timer = tmr
            tmr.start(1500)
            return
        self._call_hook("_preload_settings", self.preload_settings, incremental=True)

    def preload_settings(self, incremental: bool = False):
        """Build SettingsDialog tabs in RAM synchronously or incrementally."""
        win = self.win
        if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
            return
        try:
            sd_cls = _resolve_main_window_symbol(
                "SettingsDialog",
                lambda: __import__("gui.components.dialogs", fromlist=["SettingsDialog"]).SettingsDialog,
            )
            if not hasattr(win, "_settings_dialog") or win._settings_dialog is None:
                win._settings_dialog = sd_cls(win.engine, win)
                win._settings_dialog.finished.connect(win._on_settings_dialog_finished)
            dlg = win._settings_dialog
            if dlg is None:
                return
            if not incremental:
                for i in range(dlg.category_list.count()):
                    dlg._ensure_page_built(i)
                return

            win._settings_preload_next_idx = 1

            def _build_next_preload_page():
                if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                    return
                d = getattr(win, "_settings_dialog", None)
                if d is None or not _is_valid_qobj(d) or not hasattr(d, "category_list") or not hasattr(d, "_ensure_page_built"):
                    return
                if d.isVisible():
                    return
                if self.is_analysis_active_for_preload():
                    stmr = getattr(win, "_settings_preload_step_timer", None)
                    if stmr is not None and _is_valid_qobj(stmr):
                        stmr.start(1000)
                    return
                total = d.category_list.count()
                idx = getattr(win, "_settings_preload_next_idx", 1)
                while idx < total and idx in getattr(d, "_built_pages", set()):
                    idx += 1
                if idx < total:
                    d._ensure_page_built(idx)
                    win._settings_preload_next_idx = idx + 1
                    stmr = getattr(win, "_settings_preload_step_timer", None)
                    if stmr is not None and _is_valid_qobj(stmr) and win._settings_preload_next_idx < total:
                        stmr.start(35)

            stmr = getattr(win, "_settings_preload_step_timer", None)
            if stmr is None or not _is_valid_qobj(stmr):
                stmr = self._make_timer(single_shot=True)
                stmr.timeout.connect(_build_next_preload_page)
                win._settings_preload_step_timer = stmr
            stmr.start(35)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 7. Safe Cross-Platform Shutdown (closeEvent)
    # ------------------------------------------------------------------

    def close_event(self, event):
        """
        Safely shut down timers, animations, background QThreads, AudioPreview/Waveform workers,
        AutoSaveManager, TopStatusIsland, QMediaPlayer, and temp proxies before accepting close.
        """
        win = self.win
        dlg = getattr(win, "_settings_dialog", None)
        if dlg is not None and _is_valid_qobj(dlg) and dlg.isVisible() and hasattr(dlg, "has_unsaved_changes") and dlg.has_unsaved_changes():
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()
            dlg.close()
            if dlg.isVisible():
                win._relaunch_after_update = False
                event.ignore()
                return

        msgbox_cls = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        has_unsaved_fn = getattr(win, "has_unsaved_project_changes", None)
        has_unsaved = bool(callable(has_unsaved_fn) and has_unsaved_fn() is True)
        if has_unsaved:
            msg_box = msgbox_cls(
                win,
                win.txt("msg_quit_unsaved_title", "Unsaved Project Changes"),
                win.txt(
                    "msg_quit_unsaved_desc",
                    "You have unsaved changes in your project. Would you like to export a .bws backup before quitting?",
                ),
                win.txt("btn_save_and_quit", "Save & Quit"),
                win.txt("btn_quit_without_saving", "Quit Without Saving"),
                btn_cancel_text=win.txt("btn_cancel", "Cancel"),
            )
            res = msg_box.exec()
            if res == QDialog.Accepted:
                saved_ok = bool(win._on_export_project())
                if not saved_ok:
                    win._relaunch_after_update = False
                    event.ignore()
                    return
            elif res == QDialog.Rejected:
                pass
            else:
                win._relaunch_after_update = False
                event.ignore()
                return
        else:
            msg_box = msgbox_cls(win, win.txt("msg_quit_title"), win.txt("msg_quit_desc"), win.txt("btn_yes"), win.txt("btn_no"))
            if msg_box.exec() != QDialog.Accepted:
                win._relaunch_after_update = False
                event.ignore()
                return

        win._is_closing = True
        win._analysis_launch_gen = int(getattr(win, "_analysis_launch_gen", 0) or 0) + 1

        # Persist macOS window fullscreen / maximized / normal geometry for next launch
        if sys.platform == "darwin" and hasattr(win, "engine") and win.engine:
            try:
                is_fs = bool(win.isFullScreen())
                is_max = bool(win.isMaximized())
                if not is_fs and not is_max:
                    scr = win.screen() or QGuiApplication.primaryScreen()
                    if scr is not None:
                        avail = scr.availableGeometry()
                        fg = win.frameGeometry()
                        if (
                            avail.height() > 0
                            and fg.height() >= avail.height() - 12
                            and fg.width() >= avail.width() - 240
                            and abs(fg.right() - avail.right()) <= 16
                        ):
                            is_max = True
                save_payload = {
                    "mac_window_fullscreen": is_fs,
                    "mac_window_maximized": (not is_fs) and is_max,
                }
                if not is_fs and not is_max:
                    g = win.geometry()
                    if g.width() >= config.S(640) and g.height() >= config.S(460):
                        save_payload["mac_window_geometry"] = [g.x(), g.y(), g.width(), g.height()]
                else:
                    ng = getattr(win, "_default_normal_rect", None) or win.normalGeometry()
                    if ng and ng.isValid() and ng.width() >= config.S(640) and ng.height() >= config.S(460):
                        save_payload["mac_window_geometry"] = [ng.x(), ng.y(), ng.width(), ng.height()]
                win.engine.save_preferences(save_payload)
            except Exception:
                pass

        # Flush any debounced Silence Panel slider preferences before tearing down timers
        flush_sil = getattr(win, "_flush_pending_silence_prefs", None)
        if callable(flush_sil):
            try:
                flush_sil()
            except Exception:
                pass

        # Stop all managed timers and animations on MainWindow
        for _tmr_attr in (
            "_bridge_watch_timer",
            "_settings_preload_timer",
            "_settings_preload_step_timer",
            "_status_timer",
            "_silence_debounce_timer",
            "_silence_pref_save_timer",
            "_silence_preview_timer",
            "_hint_timer",
            "_hint_anim_out",
            "_hint_anim_in",
            "_startup_telemetry_timer",
            "_startup_crash_timer",
            "_startup_update_timer",
            "_deferred_update_timer",
            "_assembly_start_timer",
            "_screen_scale_timer",
        ):
            _tmr = getattr(win, _tmr_attr, None)
            if _tmr is not None and _is_valid_qobj(_tmr):
                try:
                    _tmr.stop()
                except Exception:
                    pass

        ti = getattr(win, "top_island", None)
        if ti is not None and _is_valid_qobj(ti) and hasattr(ti, "stop_and_cleanup"):
            try:
                ti.stop_and_cleanup()
            except Exception:
                pass

        asm_mgr = getattr(win, "autosave_manager", None)
        if asm_mgr is not None and hasattr(asm_mgr, "stop"):
            try:
                has_words = bool(getattr(getattr(win, "text_canvas", None), "words_data", None))
                has_pending = bool(
                    hasattr(asm_mgr, "has_pending_save") and asm_mgr.has_pending_save() is True
                )
                if has_words and has_pending:
                    try:
                        asm_mgr.stop(wait_timeout_s=1.5, flush_pending=True)
                    except TypeError:
                        asm_mgr.stop()
                else:
                    asm_mgr.stop()
            except Exception:
                pass

        # INVARIANT (#033): Cancel AnalysisWorker and proxy workers BEFORE terminating
        # engine subprocesses so workers never race on EOF and fire false crash reports.
        for _pre_cancel_attr in ("_analysis_worker", "_proxy_worker", "_resolve_proxy_worker"):
            _pw = getattr(win, _pre_cancel_attr, None)
            if _pw is not None:
                try:
                    if hasattr(_pw, "cancel"):
                        _pw.cancel()
                    _pw.requestInterruption()
                except Exception:
                    pass

        if hasattr(win, "engine") and win.engine is not None:
            _cancel_eng = getattr(win.engine, "request_cancel_analysis", None)
            if callable(_cancel_eng):
                try:
                    _cancel_eng()
                except Exception:
                    pass
            _cancel_cmp = getattr(win.engine, "cancel_compare_subprocess", None)
            if callable(_cancel_cmp):
                try:
                    _cancel_cmp()
                except Exception:
                    pass
            _cancel_sa = getattr(win.engine, "cancel_standalone_subprocess", None)
            if callable(_cancel_sa):
                try:
                    _cancel_sa()
                except Exception:
                    pass
            _rh_close = getattr(win.engine, "resolve_handler", None)
            _bc_close = getattr(_rh_close, "bridge_client", None) if _rh_close is not None else None
            if _bc_close is not None and hasattr(_bc_close, "request_cancel"):
                try:
                    _bc_close.request_cancel()
                except Exception:
                    pass
            if _rh_close is not None and hasattr(_rh_close, "shutdown"):
                try:
                    _rh_close.shutdown(timeout_secs=0.5)
                except Exception:
                    pass

        # Stop widget-owned workers (DropZone, TrackOptions, AudioPreview, WaveformTimeline)
        for _dz_attr in ("drop_zone_0", "drop_zone_1"):
            _dz_obj = getattr(win, _dz_attr, None)
            if _dz_obj is not None and hasattr(_dz_obj, "stop_probe_worker"):
                try:
                    _dz_obj.stop_probe_worker(wait_ms=1000)
                except Exception:
                    pass

        _to_close = getattr(win, "w_track_options", None)
        if _to_close is not None and hasattr(_to_close, "stop_track_worker"):
            try:
                _to_close.stop_track_worker(wait_ms=300)
            except Exception:
                pass

        ap_close = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap_close is not None and _is_valid_qobj(ap_close):
            ut_ap = getattr(ap_close, "update_timer", None)
            if ut_ap is not None and _is_valid_qobj(ut_ap):
                try:
                    ut_ap.stop()
                except Exception:
                    pass
            if hasattr(ap_close, "_teardown_audio_buffer_output"):
                try:
                    ap_close._teardown_audio_buffer_output()
                except Exception:
                    pass
            if hasattr(ap_close, "_teardown_boost_sink"):
                try:
                    ap_close._teardown_boost_sink()
                except Exception:
                    pass
            fetch_th = getattr(ap_close, "_fetch_thread", None)
            if _is_thread_running(fetch_th):
                try:
                    if hasattr(fetch_th, "cancel"):
                        fetch_th.cancel()
                    fetch_th.requestInterruption()
                    if not fetch_th.wait(500):
                        fetch_th.terminate()
                        fetch_th.wait(200)
                except Exception:
                    pass
            try:
                if fetch_th is not None and (_is_thread_running(fetch_th) or isinstance(fetch_th, QThread)):
                    ap_close._fetch_thread = None
            except Exception:
                pass

        seen_wf_ids = set()
        for wf_cand in (
            getattr(ap_close, "waveform_timeline", None) if ap_close is not None else None,
            getattr(win, "waveform_timeline", None),
        ):
            if wf_cand is None or not _is_valid_qobj(wf_cand) or id(wf_cand) in seen_wf_ids:
                continue
            seen_wf_ids.add(id(wf_cand))
            wf_w = getattr(wf_cand, "_worker", None)
            if _is_thread_running(wf_w):
                try:
                    wf_w.requestInterruption()
                    if not wf_w.wait(1500):
                        wf_w.terminate()
                        wf_w.wait(200)
                except Exception:
                    pass
            try:
                wf_cand._worker = None
            except Exception:
                pass
            for wf_rw in list(getattr(wf_cand, "_retiring_workers", []) or []):
                if _is_thread_running(wf_rw):
                    try:
                        wf_rw.requestInterruption()
                        if not wf_rw.wait(800):
                            wf_rw.terminate()
                            wf_rw.wait(200)
                    except Exception:
                        pass
            if hasattr(wf_cand, "_retiring_workers"):
                try:
                    wf_cand._retiring_workers = []
                except Exception:
                    pass

        # Disconnect signals on ALL background workers BEFORE joining
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for _w_attr, _sig_names in (
                ("_analysis_worker", ("progress", "status", "chunk_ready", "finished_ok", "error", "finished")),
                ("_proxy_worker", ("progress", "proxy_ready", "proxy_failed", "proxy_cancelled", "finished")),
                ("_clips_probe_worker", ("ready", "finished")),
                ("_resolve_proxy_worker", ("progress", "proxy_ready", "proxy_failed", "proxy_cancelled", "finished")),
                ("_ref_worker", ("finished",)),
                ("_timeline_worker", ("data_ready", "finished")),
                ("_track_worker", ("done", "finished")),
                ("_standalone_worker", ("finished_ok", "failed", "finished")),
                ("_analyze_thread", ("finished_ok", "finished")),
                ("_sbs_thread", ("finished_ok", "finished")),
                ("_import_worker", ("status_updated", "finished_success", "finished_error", "finished")),
                ("_silence_detect_worker", ("detected", "finished")),
                ("_assembly_thread", ("finished",)),
                ("_assembly_sigs", ("status", "finished")),
                ("_update_thread", ("update_available", "finished")),
            ):
                _w_obj = getattr(win, _w_attr, None)
                if _w_obj is not None:
                    for _sn in _sig_names:
                        _sig_obj = getattr(_w_obj, _sn, None)
                        if _sig_obj is not None:
                            try:
                                _sig_obj.disconnect()
                            except Exception:
                                pass
        win._assembly_sigs = None

        # Join all QThreads in strict safe order
        # INVARIANT: _ref_worker must be joined BEFORE _timeline_worker.
        for _th_attr in (
            "_analysis_worker",
            "_proxy_worker",
            "_clips_probe_worker",
            "_resolve_proxy_worker",
            "_ref_worker",
            "_timeline_worker",
            "_track_worker",
            "_standalone_worker",
            "_analyze_thread",
            "_sbs_thread",
            "_import_worker",
            "_silence_detect_worker",
            "_assembly_thread",
        ):
            _th = getattr(win, _th_attr, None)
            if _th is not None:
                try:
                    if _is_thread_running(_th):
                        if hasattr(_th, "cancel"):
                            _th.cancel()
                        _th.requestInterruption()
                        if not _th.wait(2000):
                            _th.terminate()
                            _th.wait(300)
                except Exception:
                    pass
                setattr(win, _th_attr, None)

        _ut = getattr(win, "_update_thread", None)
        if _ut is not None:
            try:
                if _is_thread_running(_ut):
                    _ut.requestInterruption()
                    if not _ut.wait(300):
                        mw_cls = _resolve_main_window_symbol("BadWordsGUI", lambda: None)
                        holder = mw_cls if mw_cls is not None else BackgroundLifecycleController
                        pool = getattr(holder, "_detached_bg_threads", None)
                        if pool is None:
                            pool = []
                            holder._detached_bg_threads = pool
                        _ut.setParent(None)
                        pool.append(_ut)
                        _ut.finished.connect(lambda t=_ut, p=pool: p.remove(t) if t in p else None)
            except Exception:
                pass
            win._update_thread = None

        for _rw in list(getattr(win, "_retiring_workers", []) or []):
            try:
                if _rw is not None and _is_thread_running(_rw):
                    if hasattr(_rw, "cancel"):
                        _rw.cancel()
                    _rw.requestInterruption()
                    if not _rw.wait(800):
                        _rw.terminate()
                        _rw.wait(200)
            except Exception:
                pass
        if hasattr(win, "_retiring_workers"):
            win._retiring_workers = []

        if getattr(win, "_settings_dialog", None) is not None:
            try:
                if hasattr(win._settings_dialog, "_stop_background_tasks"):
                    win._settings_dialog._stop_background_tasks()
                win._settings_dialog.hide()
                win._settings_dialog.deleteLater()
            except Exception:
                pass
            win._settings_dialog = None

        # Unhook global signals and event filters during teardown
        app_inst = QApplication.instance()
        if app_inst is not None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                try:
                    app_inst.focusChanged.disconnect(win._on_app_focus_changed)
                except Exception:
                    pass
            if hasattr(win, "_global_app_filter") and win._global_app_filter:
                try:
                    app_inst.removeEventFilter(win._global_app_filter)
                except Exception:
                    pass
                win._global_app_filter = None
            if isinstance(win, QObject):
                try:
                    app_inst.removeEventFilter(win)
                except Exception:
                    pass

        # Detach QMediaPlayer before deleting session proxy files (Decision 2A: Windows file lock release)
        if ap_close is not None and hasattr(ap_close, "detach_player"):
            try:
                ap_close.detach_player()
            except Exception:
                pass
        for _p_path in list(getattr(win, "_session_generated_proxies", ()) or ()):
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, _p_path)
        cur_p = getattr(getattr(win, "engine", None), "current_proxy_video_path", None)
        if cur_p:
            self._call_hook("_delete_proxy_file_now", self.delete_proxy_file_now, cur_p)

        # Write clean exit flag atomically
        tmp_flag = None
        try:
            autosave_dir = win.engine.os_doc.get_autosave_dir()
            os.makedirs(autosave_dir, exist_ok=True)
            flag_path = os.path.join(autosave_dir, ".clean_exit")
            tmp_flag = f"{flag_path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp_flag, "w", encoding="utf-8") as f:
                f.write("ok")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_flag, flag_path)
            tmp_flag = None
        except Exception:
            pass
        finally:
            if tmp_flag and os.path.exists(tmp_flag):
                try:
                    os.remove(tmp_flag)
                except Exception:
                    pass

        if hasattr(win, "_dwm_cloak"):
            try:
                win._dwm_cloak(True)
            except Exception:
                pass
        event.accept()
        if getattr(win, "closeEvent_callback", None):
            win.closeEvent_callback()
        else:
            # INVARIANT (Point 21): Fallback exit handoff when no AppController callback is wired.
            try:
                os_doc_close = getattr(getattr(win, "engine", None), "os_doc", None)
                inst_dir = getattr(os_doc_close, "install_dir", "") if os_doc_close is not None else ""
                if isinstance(inst_dir, str) and inst_dir:
                    from engine.updater_service import launch_staged_update_on_exit
                    launch_staged_update_on_exit(
                        install_dir=inst_dir,
                        is_win=bool(getattr(os_doc_close, "is_win", os.name == "nt")),
                        os_doc=os_doc_close,
                        relaunch=bool(getattr(win, "_relaunch_after_update", False)),
                    )
            except Exception:
                pass


def platform_system_is_darwin() -> bool:
    """Thin helper checking Darwin platform safely."""
    import platform
    return platform.system() == "Darwin"
