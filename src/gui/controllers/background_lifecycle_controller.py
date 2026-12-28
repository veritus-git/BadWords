#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: background_lifecycle_controller.py
ROLE: Green Zone Decoupled Controller (Point 10C)
DESCRIPTION:
Cohesive controller extracted from BadWordsGUI managing:
- Background task lifecycle (ASR v2 analysis, Fast Silence hooks, File & Resolve proxy,
  background .bws project import, debounced silence recompute)
- Temporary status messages & TopStatusIsland orchestration
- Serialized post-startup checks (telemetry, v4 migration, crash recovery, updates)
  and idle settings preload
- Safe cross-platform shutdown (closeEvent)
Also exposes pure, Qt-free, unit-testable helper functions for Point 10C invariants.
"""

from __future__ import annotations

import copy
import json
import os
import platform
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
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPropertyAnimation,
    QThread,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

import config
from gui.utils import is_valid_qobj, safe_emit


def _qt_parent(win) -> Optional[QObject]:
    """Returns win when it is a real QObject, otherwise None (safe for test stubs)."""
    return win if isinstance(win, QObject) else None


def _is_worker_running(worker) -> bool:
    """Safely checks whether a QThread worker is currently running (avoids MagicMock truthiness traps)."""
    if worker is None:
        return False
    is_running_fn = getattr(worker, "isRunning", None)
    if not callable(is_running_fn):
        return False
    try:
        return is_running_fn() is True
    except Exception:
        return False


def _resolve_main_window_symbol(name: str, fallback_factory):
    """
    Resolve a symbol through sys.modules['gui.main_window'] first so existing
    unit tests that patch gui.main_window.CustomMsgBox / AnalysisWorker keep working.
    """
    mw_mod = sys.modules.get("gui.main_window")
    if mw_mod is not None and hasattr(mw_mod, name):
        return getattr(mw_mod, name)
    return fallback_factory()


# ---------------------------------------------------------------------------
# Pure, Qt-free helper functions (directly unit-testable)
# ---------------------------------------------------------------------------

def parse_proxy_height(res_str: str) -> int:
    """Parses a resolution label like '360p'/'720p'/'1080p' to pixel height (default 360)."""
    r = str(res_str or "360p").strip().lower()
    return {"360p": 360, "480p": 480, "720p": 720, "1080p": 1080}.get(r, 360)


def compute_clips_layout(clips_info: list) -> list[dict]:
    """Builds timeline clip boundary descriptors for multi-clip inputs."""
    if not clips_info or len(clips_info) <= 1:
        return []
    cur_t = 0.0
    layout: list[dict] = []
    for c in clips_info:
        if not isinstance(c, dict):
            continue
        dur = float(c.get("duration", 0.0) or 0.0)
        name = c.get("name") or os.path.basename(str(c.get("path", "") or ""))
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
    """Normalizes UI/preference Whisper model strings into canonical model keys."""
    raw = str(raw_model or "large-v3").strip()
    if not raw:
        return "large-v3"
    low = raw.lower()
    if "turbo" in low:
        return "large-v3-turbo"
    if "large" in low:
        return "large-v3"
    return raw.split()[0].lower()


def resolve_language_code(raw_lang: str, supported_languages: dict) -> str:
    """Maps a localized/display language name or code to its ISO language code (or 'auto')."""
    raw = str(raw_lang or "").strip()
    if not raw or raw.lower() == "auto":
        return "auto"
    low = raw.lower()
    for code, name in (supported_languages or {}).items():
        if str(name).lower() == low or str(code).lower() == low:
            return str(code)
    return "auto"


def is_analysis_busy(
    is_live_transcribing: bool,
    worker_running: bool,
    legacy_thread_running: bool = False,
) -> bool:
    """Returns True when either modern _analysis_worker or legacy analyze_thread is active."""
    return bool(is_live_transcribing or worker_running or legacy_thread_running)


def sanitize_status_island_title(text: str) -> str:
    """Strips redundant trailing percentage suffixes from TopStatusIsland status titles."""
    return re.sub(r'[\s:\u2022\u2013\u2014-]*\d+%\s*$', '', str(text or "")).strip()


def plan_startup_checks(
    telemetry_opt_in,
    auto_crash_report,
    v4_notified: bool,
    has_crash_recovery: bool,
    update_notify: bool,
) -> list[str]:
    """
    Determines the serialized post-startup check sequence so popups and checks
    never race or stack on top of each other.
    """
    steps: list[str] = []
    if telemetry_opt_in is None:
        steps.append("telemetry_popup")
    else:
        if telemetry_opt_in is True:
            steps.append("telemetry_ping")
        if auto_crash_report is None:
            steps.append("crash_consent_dialog")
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
    """Owns background worker lifecycles, TopStatusIsland coordination, startup checks, and closeEvent."""

    def __init__(self, win):
        self.win = win

    def _call_win(self, method_name: str, fallback_fn, *args, **kwargs):
        """
        Calls a method via win so monkeypatches on BadWordsGUI or test doubles work,
        while falling back to fallback_fn on unconfigured MagicMock or SimpleNamespace stubs.
        """
        from unittest.mock import NonCallableMock
        win = self.win
        if isinstance(win, NonCallableMock):
            children = getattr(win, "_mock_children", {})
            raw_dict = getattr(win, "__dict__", {})
            if method_name in children or method_name in raw_dict:
                fn = getattr(win, method_name, None)
                if callable(fn):
                    return fn(*args, **kwargs)
            return fallback_fn(*args, **kwargs)
        fn = getattr(win, method_name, None)
        if callable(fn):
            return fn(*args, **kwargs)
        return fallback_fn(*args, **kwargs)

    # ------------------------------------------------------------------
    # 1. Temporary Status & UI Locks
    # ------------------------------------------------------------------

    def show_temporary_status(self, msg, duration_ms: int = 5000):
        """Shows a temporary message on lbl_analysis_duration, restoring previous text after timeout."""
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        lbl = getattr(win, "lbl_analysis_duration", None)
        if lbl is None or not is_valid_qobj(lbl):
            return

        lbl.setText(msg)
        lbl.setVisible(True)

        def _restore():
            # INVARIANT (Point 10C): Guard both win and lbl_analysis_duration against deletion
            # during scale rebuilds or window close so delayed status timers never raise RuntimeError.
            if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
                return
            lbl_cur = getattr(win, "lbl_analysis_duration", None)
            if lbl_cur is None or not is_valid_qobj(lbl_cur):
                return
            raw_time = getattr(win, "_last_analysis_time_raw", None)
            if raw_time:
                if len(raw_time) > 0 and raw_time[0].isdigit():
                    lbl_cur.setText(win.txt("txt_analyzed_in").replace("{time}", raw_time))
                else:
                    lbl_cur.setText(raw_time)
                lbl_cur.setVisible(True)
            else:
                lbl_cur.setVisible(False)

        tmr = getattr(win, "_status_timer", None)
        if tmr is None or not is_valid_qobj(tmr):
            tmr = QTimer(_qt_parent(win))
            tmr.setSingleShot(True)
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
        """Stops Page 1 rotating hint timers and animations cleanly."""
        win = self.win
        ht = getattr(win, "_hint_timer", None)
        if ht is not None:
            try:
                ht.stop()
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
        lbl_hint = getattr(win, "lbl_first_run_hint", None)
        if lbl_hint is not None and is_valid_qobj(lbl_hint):
            lbl_hint.hide()
            hop = getattr(win, "_hint_opacity", None)
            if hop is not None and is_valid_qobj(hop):
                hop.setOpacity(0.0)

    def set_live_transcription_lock(self, locked: bool):
        """Locks all actions that require a complete transcript while keeping marking mode functional."""
        win = self.win
        win._is_live_transcribing = bool(locked)

        # 1. Assemble Button (respect Resolve proxy lock if proxy render is still active!)
        if hasattr(win, "btn_assemble") and win.btn_assemble is not None:
            if locked:
                win.btn_assemble.set_assemble_enabled(False, win.txt("status_transcribing"))
            elif getattr(win, "_is_rendering_resolve_proxy", False):
                self._call_win("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, True)
            else:
                win.btn_assemble.set_assemble_enabled(True)

        # 2. Titlebar Menus: Export/Import Project and Chapters locked; Export txt / copy kept enabled
        tb = getattr(win, "_title_bar", None)
        if tb is not None:
            if hasattr(tb, "btn_menu_project") and tb.btn_menu_project is not None:
                tb.btn_menu_project.setEnabled(not locked)
            if hasattr(tb, "btn_menu_edit") and tb.btn_menu_edit is not None:
                tb.btn_menu_edit.setEnabled(not locked)

        # 3. Left Script Panel: Re-analysis, import, and clearing locked during stream
        if hasattr(win, "btn_analyze_standalone") and win.btn_analyze_standalone is not None:
            win.btn_analyze_standalone.setEnabled(not locked)
        if hasattr(win, "btn_analyze_compare") and win.btn_analyze_compare is not None:
            if locked:
                win.btn_analyze_compare.setEnabled(False)
            else:
                has_text = bool(getattr(win, "text_script", None) and win.text_script.toPlainText().strip())
                win.btn_analyze_compare.setEnabled(has_text)
        if hasattr(win, "btn_side_by_side_compare") and win.btn_side_by_side_compare is not None:
            if locked:
                win.btn_side_by_side_compare.setEnabled(False)
            else:
                has_text = bool(getattr(win, "text_script", None) and win.text_script.toPlainText().strip())
                win.btn_side_by_side_compare.setEnabled(has_text)
        if hasattr(win, "btn_import_script") and win.btn_import_script is not None:
            win.btn_import_script.setEnabled(not locked)
        if hasattr(win, "btn_clear_script") and win.btn_clear_script is not None:
            win.btn_clear_script.setEnabled(not locked)
        if hasattr(win, "btn_clear_transcript") and win.btn_clear_transcript is not None:
            win.btn_clear_transcript.setEnabled(not locked)
        if hasattr(win, "text_script") and win.text_script is not None:
            win.text_script.setReadOnly(locked)

    def set_resolve_proxy_assemble_lock(self, locked: bool):
        """Decision 2A: Lock Assemble button while DaVinci Resolve renders timeline proxy."""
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

    def retire_background_worker(self, worker) -> None:
        """Cancels a background QThread without blocking the GUI thread on .wait()."""
        if worker is None:
            return
        win = self.win
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for sig_name in (
                "ready", "proxy_ready", "proxy_failed", "proxy_cancelled",
                "progress", "status", "chunk_ready", "finished_ok", "error",
                "done", "data_ready", "finished_success", "finished_error",
                "status_updated", "detected", "failed", "finished",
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
            if worker.isRunning():
                pool = getattr(win, "_retiring_workers", None)
                if not isinstance(pool, list):
                    pool = []
                    win._retiring_workers = pool
                pool.append(worker)

                def _cleanup(w=worker):
                    try:
                        p = getattr(win, "_retiring_workers", None)
                        if isinstance(p, list) and w in p:
                            p.remove(w)
                    except Exception:
                        pass
                    try:
                        w.deleteLater()
                    except Exception:
                        pass

                worker.finished.connect(_cleanup)
        except Exception:
            pass

    def delete_proxy_file_now(self, proxy_path: str):
        """Immediately detaches player (if holding file), unregisters tracking, and deletes proxy_path."""
        if not proxy_path or not isinstance(proxy_path, (str, os.PathLike)):
            return
        win = self.win
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap is not None and hasattr(ap, "release_media_for_file"):
            try:
                ap.release_media_for_file(proxy_path)
            except Exception:
                pass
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
        """Stops leftover media/proxy/silence workers and clears stale session state across project switches."""
        win = self.win
        self._call_win("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        win._proxy_render_cancelled = False
        win._file_proxy_hint_dismissed = False
        win._last_proxy_retry_ctx = None
        for _w_attr in ("_resolve_proxy_worker", "_proxy_worker", "_clips_probe_worker", "_silence_detect_worker"):
            _w = getattr(win, _w_attr, None)
            if _w is not None:
                self._call_win("_retire_background_worker", self.retire_background_worker, _w)
                setattr(win, _w_attr, None)

        old_proxy = getattr(getattr(win, "engine", None), "current_proxy_video_path", None)
        if clear_clips_info and old_proxy and isinstance(old_proxy, (str, os.PathLike)):
            proxies_set = getattr(win, "_session_generated_proxies", None) or set()
            if os.path.abspath(old_proxy) in proxies_set:
                self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, old_proxy)

        eng = getattr(win, "engine", None)
        if eng is not None:
            eng.current_proxy_video_path = None
            eng.current_analysis_audio_path = None
            eng.last_audio_path = None
            if hasattr(eng, "clear_silence_profile_cache"):
                eng.clear_silence_profile_cache()
            if clear_clips_info:
                eng.current_clips_info = None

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

        if getattr(win, "_is_sbs_active", False) and hasattr(win, "_exit_side_by_side"):
            win._exit_side_by_side()
        win._sbs_last_script_hash = None

    # ------------------------------------------------------------------
    # 3. ASR v2 Analysis Lifecycle
    # ------------------------------------------------------------------

    def on_start_analysis(self):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        # Guard against double-click while an analysis worker is already running
        if _is_worker_running(getattr(win, "_analysis_worker", None)):
            return

        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        SidebarButton = _resolve_main_window_symbol(
            "SidebarButton",
            lambda: __import__("gui.widgets.buttons", fromlist=["SidebarButton"]).SidebarButton,
        )
        AnalysisWorker = _resolve_main_window_symbol(
            "AnalysisWorker",
            lambda: __import__("handlers.analysis_worker", fromlist=["AnalysisWorker"]).AnalysisWorker,
        )

        # -- Language validation --
        raw_lang_txt = win._combo_lang.text() if hasattr(win, "_combo_lang") else ""
        _lang_is_valid = raw_lang_txt.strip() and raw_lang_txt in set(config.SUPPORTED_LANGUAGES.values())

        if not _lang_is_valid:
            if hasattr(win, "_combo_lang"):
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
                win._combo_lang.setStyleSheet(_err_ss)

                if not hasattr(win._combo_lang, "_orig_pos") or win._combo_lang._orig_pos is None:
                    win._combo_lang._orig_pos = win._combo_lang.pos()
                pos = win._combo_lang._orig_pos
                delta = config.S(6)
                anim = QPropertyAnimation(win._combo_lang, b"pos", _qt_parent(win))
                anim.setDuration(300)
                anim.setKeyValueAt(0, pos)
                anim.setKeyValueAt(0.2, pos + QPoint(delta, 0))
                anim.setKeyValueAt(0.4, pos - QPoint(delta, 0))
                anim.setKeyValueAt(0.6, pos + QPoint(delta, 0))
                anim.setKeyValueAt(0.8, pos - QPoint(delta, 0))
                anim.setKeyValueAt(1, pos)

                def _on_lang_shake_done():
                    if hasattr(win._combo_lang, "_orig_pos") and win._combo_lang._orig_pos is not None:
                        win._combo_lang.move(win._combo_lang._orig_pos)
                        win._combo_lang._orig_pos = None

                anim.finished.connect(_on_lang_shake_done)
                anim.start()
                win._lang_shake_anim = anim

                _lang_combo_ref = win._combo_lang
                QTimer.singleShot(
                    1250,
                    lambda c=_lang_combo_ref: c._update_text_alignment(c.text()) if is_valid_qobj(c) else None,
                )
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
                parent_widget = win.script_container if hasattr(win, "script_container") else _qt_parent(win)

                if not hasattr(target_widget, "_orig_pos") or target_widget._orig_pos is None:
                    target_widget._orig_pos = target_widget.pos()
                pos = target_widget._orig_pos
                delta = config.S(6)
                anim = QPropertyAnimation(target_widget, b"pos", parent_widget)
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
                    lambda w=_script_edit_ref, ss=_orig_script_ss: w.setStyleSheet(ss) if is_valid_qobj(w) else None,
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
                dlg = CustomMsgBox(win, "BadWords", win.txt("msg_file_not_selected"), win.txt("btn_ok"))
                dlg.exec()
                return
            from gui.widgets.file_drop_zone import FileDropZone
            for sf in source_files:
                if not os.path.isfile(sf) or not FileDropZone.is_supported_file(sf):
                    if hasattr(win, "drop_zone_0"):
                        win.drop_zone_0.shake()
                    dlg = CustomMsgBox(win, "BadWords", win.txt("msg_unsupported_file_format"), win.txt("btn_ok"))
                    dlg.exec()
                    return
        else:
            rh = getattr(win.engine, "resolve_handler", None)
            if not rh or not rh.is_connected():
                dlg = CustomMsgBox(win, "BadWords", win.txt("msg_resolve_not_connected"), win.txt("btn_ok"))
                dlg.exec()
                return
            selected_tl = getattr(win, "combo_tl_0", None)
            selected_tl_name = selected_tl.text() if selected_tl else ""
            no_tl = win.txt("msg_no_timelines_detected")
            select_txt = win.txt("txt_select", "Select...")
            valid_tls = getattr(selected_tl, "options_list", []) if selected_tl else []
            if (
                not selected_tl_name
                or selected_tl_name in (no_tl, select_txt, "Select...")
                or (valid_tls and selected_tl_name not in valid_tls)
            ):
                dlg = CustomMsgBox(win, "BadWords", win.txt("msg_no_timelines_detected"), win.txt("btn_ok"))
                dlg.exec()
                return

        # Monotonic generation counter prevents cancelled pre-launch singleShot(0) from spawning zombies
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

        # First-run hint: fast filesystem-only check (ZERO subprocess / CUDA probe on GUI thread)
        _prefs_hint = win.engine.load_preferences() or {}
        model_key = resolve_model_key(_prefs_hint.get("model"))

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

        self._call_win("_stop_processing_hints", self.stop_processing_hints)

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
                if getattr(win, "_is_closing", False) or not hasattr(win, "lbl_first_run_hint"):
                    return
                if not hasattr(win, "_hint_opacity"):
                    return

                def _do_swap():
                    try:
                        key = win._hint_cycle_keys[win._hint_cycle_idx % len(win._hint_cycle_keys)]
                        win.lbl_first_run_hint.setText(win.txt(key))
                        win._hint_cycle_idx += 1
                    except Exception:
                        pass
                    anim_in = QPropertyAnimation(win._hint_opacity, b"opacity")
                    anim_in.setDuration(600)
                    anim_in.setStartValue(0.0)
                    anim_in.setEndValue(1.0)
                    anim_in.setEasingCurve(QEasingCurve.OutQuad)
                    anim_in.start()
                    win._hint_anim_in = anim_in

                anim_out = QPropertyAnimation(win._hint_opacity, b"opacity")
                anim_out.setDuration(500)
                anim_out.setStartValue(1.0)
                anim_out.setEndValue(0.0)
                anim_out.setEasingCurve(QEasingCurve.InQuad)
                anim_out.finished.connect(_do_swap)
                anim_out.start()
                win._hint_anim_out = anim_out

            win.lbl_first_run_hint.setText(win.txt(_shuffled[0]))
            win._hint_cycle_idx = 1
            win.lbl_first_run_hint.show()
            if hasattr(win, "_hint_opacity"):
                anim_first_in = QPropertyAnimation(win._hint_opacity, b"opacity")
                anim_first_in.setDuration(700)
                anim_first_in.setStartValue(0.0)
                anim_first_in.setEndValue(1.0)
                anim_first_in.setEasingCurve(QEasingCurve.OutQuad)
                anim_first_in.start()
                win._hint_anim_in = anim_first_in

            win._hint_timer = QTimer(_qt_parent(win))
            win._hint_timer.timeout.connect(_fade_to_next_hint)
            win._hint_timer.start(10500)

        if hasattr(win, "repaint"):
            win.repaint()

        def _launch_analysis_async():
            # INVARIANT (Point 10C): Abort cleanly if closed or cancelled before singleShot(0) fired.
            if getattr(win, "_is_closing", False) or getattr(win, "_analysis_launch_gen", 0) != my_gen:
                return
            win._transcription_start_time = time.time()

            # Retire any prior analysis worker cleanly before starting a new one
            prior_aw = getattr(win, "_analysis_worker", None)
            if prior_aw is not None:
                self._call_win("_retire_background_worker", self.retire_background_worker, prior_aw)
                win._analysis_worker = None

            self._call_win(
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
            lang_code = resolve_language_code(raw_lang, config.SUPPORTED_LANGUAGES)

            _current_prefs = win.engine.load_preferences() or {}
            model = resolve_model_key(_current_prefs.get("model"))

            _device_val = _current_prefs.get("device", "auto").upper()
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

            reset_fn = getattr(win.engine, "reset_analysis_cancel", None)
            if callable(reset_fn):
                reset_fn()
            aw = AnalysisWorker(win.engine, "run_analysis_pipeline", settings)
            win._analysis_worker = aw
            # INVARIANT (Point 10C): Guard Qt.QueuedConnection cross-thread emissions by worker
            # identity; signal.disconnect() alone cannot purge events already posted to the GUI
            # event queue before cancellation/retirement.
            aw.progress.connect(
                lambda val, w=aw: (getattr(win, "_on_analysis_progress", None) or self.on_analysis_progress)(val)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.status.connect(
                lambda msg, w=aw: (getattr(win, "_on_analysis_status", None) or self.on_analysis_status)(msg)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.chunk_ready.connect(
                lambda ch, w=aw: (getattr(win, "_on_analysis_chunk_ready", None) or self.on_analysis_chunk_ready)(ch)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.finished_ok.connect(
                lambda wd, sd, w=aw: (getattr(win, "_on_analysis_finished", None) or self.on_analysis_finished)(wd, sd)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.error.connect(
                lambda err, w=aw: (getattr(win, "_on_analysis_error", None) or self.on_analysis_error)(err)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.start(QThread.Priority.LowPriority)

            self._call_win(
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
        Point 7 (Decision 1A): Cleanly cancels active model download, audio extraction,
        or live transcription from Page 1 Cancel button or TopStatusIsland stop icon
        and returns cleanly to the Welcome screen.
        """
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        win._analysis_launch_gen = int(getattr(win, "_analysis_launch_gen", 0) or 0) + 1
        self._call_win("_stop_processing_hints", self.stop_processing_hints)

        # INVARIANT (#033): Cancel AnalysisWorker BEFORE cancelling engine subprocesses
        # so the worker thread never observes EOF before seeing _is_cancelled == True.
        aw = getattr(win, "_analysis_worker", None)
        if aw is not None:
            self._call_win("_retire_background_worker", self.retire_background_worker, aw)
            win._analysis_worker = None
        if getattr(win, "engine", None) is not None:
            cancel_eng = getattr(win.engine, "request_cancel_analysis", None)
            if callable(cancel_eng):
                try:
                    cancel_eng()
                except Exception:
                    pass

        self._call_win("_set_live_transcription_lock", self.set_live_transcription_lock, False)
        win._user_modified_auto_cut_during_stream = False

        if hasattr(win, "top_island") and win.top_island is not None:
            win.top_island.slide_out()

        wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
        slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
        if wf_tl:
            wf_tl.set_transcription_progress(None)
        if slider:
            slider.set_transcription_progress(None)

        if hasattr(win, "text_canvas") and win.text_canvas is not None:
            try:
                win.text_canvas.load_data([])
            except Exception:
                pass

        self._call_win(
            "_reset_session_media_state",
            self.reset_session_media_state,
            clear_clips_info=True,
            clear_bws_extras=True,
            clear_undo=True,
        )
        tb = getattr(win, "_title_bar", None)
        if tb is not None and hasattr(tb, "deactivate_transcription_mode"):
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
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        if win._stack.currentIndex() != 2:
            self._call_win("_stop_processing_hints", self.stop_processing_hints)

            win.go_to_page(2)

            if hasattr(win, "text_canvas") and win.text_canvas is not None:
                win.text_canvas.prepare_for_streaming()

            if not (hasattr(win, "_panel_left") and win._panel_left.isVisible()):
                win._toggle_activity("script_analysis")
            if not (hasattr(win, "_panel_right") and win._panel_right.isVisible()):
                win._toggle_activity("main_panel")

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
            win._title_bar.activate_transcription_mode()
            win._title_bar.set_source_info(selected_tl_name, tracks_str)

            self._call_win("_set_live_transcription_lock", self.set_live_transcription_lock, True)

            active_wav = getattr(win.engine, "current_analysis_audio_path", None) or getattr(win.engine, "last_audio_path", None)
            if active_wav and os.path.exists(active_wav):
                ap = getattr(win, "audio_preview", None)
                if ap is not None:
                    ap.show()
                    ap.content_widget.show()
                    ap.controls_widget.show()
                    ap.slider_seek.show()
                    ap._apply_modularity_state()
                    if hasattr(ap, "waveform_timeline"):
                        ap.waveform_timeline.load_from_audio(
                            active_wav,
                            clip_name=f"A1: {selected_tl_name or 'Timeline Audio'}",
                        )
                        if getattr(win, "_current_clips_layout", None):
                            ap.waveform_timeline.set_clips_layout(win._current_clips_layout)

            if hasattr(win, "top_island") and win.top_island is not None:
                win.top_island.show_progress(win.txt("status_transcribing", "Transcribing..."), percent=pct)

    def on_analysis_chunk_ready(self, chunk_info):
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        if isinstance(chunk_info, dict) and chunk_info.get("reset_stream"):
            canvas = getattr(win, "text_canvas", None)
            if canvas is not None and is_valid_qobj(canvas) and getattr(canvas, "_is_streaming", False):
                canvas.prepare_for_streaming()
            wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
            slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
            if wf_tl and is_valid_qobj(wf_tl):
                wf_tl.set_words_data([], streaming_mode=True)
                wf_tl.set_transcription_progress(0.0)
            if slider and is_valid_qobj(slider):
                slider.set_transcription_progress(0.0)
            if hasattr(win, "top_island") and win.top_island is not None:
                win.top_island.update_percent(-1)
            return

        pct = chunk_info.get("percent", -1)
        words = chunk_info.get("words", [])
        chunk_audio = chunk_info.get("audio_path")

        stack = getattr(win, "_stack", None)
        if pct >= 0 and stack is not None and stack.currentIndex() == 1:
            win._update_processing_progress(pct)

        if words and stack is not None and stack.currentIndex() != 2:
            self._call_win("_prepare_editor_for_live_transcription", self.prepare_editor_for_live_transcription, pct=pct)

        if hasattr(win, "top_island") and win.top_island is not None:
            win.top_island.update_percent(pct)

        canvas = getattr(win, "text_canvas", None)
        if canvas is not None and is_valid_qobj(canvas) and words:
            canvas.load_streamed_words(words)

        wf_tl = getattr(win, "waveform_timeline", None)
        if not wf_tl and hasattr(win, "audio_preview") and hasattr(win.audio_preview, "waveform_timeline"):
            wf_tl = win.audio_preview.waveform_timeline
        if wf_tl and is_valid_qobj(wf_tl):
            if chunk_audio and not getattr(wf_tl, "_audio_path", None):
                wf_tl.load_from_audio(chunk_audio)
            if getattr(win, "_current_clips_layout", None) and not getattr(wf_tl, "_clips_layout", None):
                wf_tl.set_clips_layout(win._current_clips_layout)
            live_words = canvas.words_data if (canvas is not None and getattr(canvas, "words_data", None)) else words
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
                if slider and is_valid_qobj(slider) and dur > 0:
                    slider.set_transcription_progress(min(1.0, cur_trans_t / dur))

    def on_analysis_progress(self, val):
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        if hasattr(win, "_update_processing_progress"):
            win._update_processing_progress(val)
        if hasattr(win, "top_island") and getattr(win.top_island, "_state", "") == "working":
            win.top_island.update_percent(val)

        if getattr(win, "_is_live_transcribing", False) and val >= 0:
            wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
            slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
            ratio = val / 100.0
            if slider and is_valid_qobj(slider):
                slider.set_transcription_progress(ratio)
            if wf_tl and is_valid_qobj(wf_tl) and getattr(wf_tl, "_duration", 0.0) > 0:
                trans_t = ratio * wf_tl._duration
                curr_t = getattr(wf_tl, "_transcribed_until_s", None)
                if curr_t is None or trans_t > curr_t:
                    wf_tl.set_transcription_progress(trans_t)

    def on_analysis_status(self, msg):
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        lbl = getattr(win, "lbl_processing_status", None)
        if lbl is not None and is_valid_qobj(lbl):
            lbl.setText(msg)
        if hasattr(win, "top_island") and getattr(win.top_island, "_state", "") == "working":
            win.top_island.set_status(msg)

    def on_analysis_error(self, err):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )

        win._analysis_worker = None
        self._call_win("_stop_processing_hints", self.stop_processing_hints)

        wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
        slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
        if wf_tl:
            wf_tl.set_transcription_progress(None)
        if slider:
            slider.set_transcription_progress(None)

        # Clean up stale proxy/probe workers spawned alongside the failed analysis
        for _w_attr in ("_proxy_worker", "_resolve_proxy_worker", "_clips_probe_worker"):
            _w = getattr(win, _w_attr, None)
            if _w is not None:
                self._call_win("_retire_background_worker", self.retire_background_worker, _w)
                setattr(win, _w_attr, None)

        # Reset live streaming canvas & titlebar if error happened mid-stream on Page 2
        canvas = getattr(win, "text_canvas", None)
        if canvas is not None and getattr(canvas, "_is_streaming", False):
            if hasattr(canvas, "load_data"):
                try:
                    canvas.load_data([])
                except Exception:
                    canvas._is_streaming = False
            else:
                canvas._is_streaming = False

        tb = getattr(win, "_title_bar", None)
        if tb is not None and hasattr(tb, "deactivate_transcription_mode"):
            try:
                tb.deactivate_transcription_mode()
            except Exception:
                pass

        if hasattr(win, "top_island") and win.top_island is not None:
            win.top_island.set_error(str(err))
        self._call_win("_set_live_transcription_lock", self.set_live_transcription_lock, False)

        lbl_status = getattr(win, "lbl_processing_status", None)
        if lbl_status is not None and is_valid_qobj(lbl_status):
            lbl_status.setText(
                win.txt("status_error_prefix", "Error: {err}").replace("{err}", str(err))
            )

        from osdoc import log_error
        log_error(f"_on_analysis_error: {err}")

        win.go_to_page(0)
        if hasattr(win, "_pre_analysis_panels_state"):
            l_vis, r_vis = win._pre_analysis_panels_state
            if hasattr(win, "_panel_left") and l_vis:
                win._panel_left.show()
            if hasattr(win, "_panel_right") and r_vis:
                win._panel_right.show()

        dlg = CustomMsgBox(win, win.txt("msg_analysis_failed", "Analysis Failed"), str(err), win.txt("btn_ok", "OK"))
        dlg.exec()

    def on_analysis_finished(self, words_data, segments_data):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )

        win._analysis_worker = None
        self._call_win("_stop_processing_hints", self.stop_processing_hints)

        if not words_data:
            self._call_win("_set_live_transcription_lock", self.set_live_transcription_lock, False)
            wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
            slider = getattr(win, "slider_seek", None) or getattr(getattr(win, "audio_preview", None), "slider_seek", None)
            if wf_tl:
                wf_tl.set_transcription_progress(None)
            if slider:
                slider.set_transcription_progress(None)
            for _w_attr in ("_proxy_worker", "_resolve_proxy_worker", "_clips_probe_worker"):
                _w = getattr(win, _w_attr, None)
                if _w is not None:
                    self._call_win("_retire_background_worker", self.retire_background_worker, _w)
                    setattr(win, _w_attr, None)
            canvas = getattr(win, "text_canvas", None)
            if canvas is not None and getattr(canvas, "_is_streaming", False):
                if hasattr(canvas, "load_data"):
                    try:
                        canvas.load_data([])
                    except Exception:
                        canvas._is_streaming = False
                else:
                    canvas._is_streaming = False
            tb = getattr(win, "_title_bar", None)
            if tb is not None and hasattr(tb, "deactivate_transcription_mode"):
                try:
                    tb.deactivate_transcription_mode()
                except Exception:
                    pass
            if hasattr(win, "top_island") and win.top_island is not None:
                win.top_island.slide_out()
            if hasattr(win, "btn_assemble") and win.btn_assemble is not None and not getattr(win, "_is_rendering_resolve_proxy", False):
                win.btn_assemble.set_assemble_enabled(True)
            dlg = CustomMsgBox(
                win,
                win.txt("msg_no_speech_detected_title", "No speech detected"),
                win.txt(
                    "msg_no_speech_detected_desc",
                    "No spoken words were detected in this audio. Check that the selected audio track contains speech and is not muted, or use Fast Silence mode to cut pauses only.",
                ),
                win.txt("btn_ok", "OK"),
            )
            dlg.exec()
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

        # Sync Silence Panel Auto-threshold toggle & computed P10/P85 readout with finished pipeline metadata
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

        if hasattr(win, "top_island") and win.top_island is not None:
            win.top_island.set_completed(win.txt("msg_transcription_complete", "Transcription complete"))

        self._call_win("_set_live_transcription_lock", self.set_live_transcription_lock, False)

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

        win._title_bar.activate_transcription_mode()
        win._title_bar.set_source_info(selected_tl_name, tracks_str)

        if platform.system() == "Darwin":
            base_title = config.TRANS[win.lang].get("title", config.APP_NAME)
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
                if win.resolve_handler:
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

        # Decision 3A (E3): New analysis / Fast Silence projects default to Red (Violet) Remove ON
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
                self._call_win("_maybe_start_background_proxy", self.maybe_start_background_proxy, snap_files)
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
        if wf_tl:
            wf_tl.set_transcription_progress(None)
            if getattr(win, "_current_clips_layout", None):
                wf_tl.set_clips_layout(win._current_clips_layout)
            final_words_ref = (
                win.text_canvas.words_data
                if (hasattr(win, "text_canvas") and win.text_canvas.words_data)
                else words_data
            )
            if final_words_ref:
                wf_tl.set_words_data(final_words_ref)
            wf_tl._needs_pixmap_rebuild = True
            wf_tl.update()
        if slider:
            slider.set_transcription_progress(None)

        if getattr(win.engine, "sbs_cache", None):
            win._sbs_last_script_hash = win.engine.sbs_cache.get("hash")
            if hasattr(win, "text_canvas"):
                win.text_canvas.sbs_rows = win.engine.sbs_cache.get("rows", [])
            win.engine.sbs_cache = None

        if hasattr(win, "_transcription_start_time"):
            elapsed = int(time.time() - win._transcription_start_time)
            mins = elapsed // 60
            secs = elapsed % 60
            win._last_analysis_time_raw = f"{mins}:{secs:02d}"
            if hasattr(win, "lbl_analysis_duration") and win.lbl_analysis_duration is not None:
                win.lbl_analysis_duration.setText(win.txt("txt_analyzed_in").replace("{time}", win._last_analysis_time_raw))
                win.lbl_analysis_duration.setVisible(True)
            if hasattr(win, "p_main") and win.p_main:
                win.p_main.resizeEvent(None)

        self._call_win("_maybe_start_resolve_timeline_proxy", self.maybe_start_resolve_timeline_proxy, selected_tl_name)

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
        """Runs media ffprobe / Resolve clip-layout discovery & File Mode proxy auto-start on a background QThread."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        win._current_clips_layout = []
        video_exts = (".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm")
        if is_file_source:
            if not source_files:
                return
            # INVARIANT (#023): Single local video files MUST still run async probe + proxy check.
            if len(source_files) == 1:
                only_ext = os.path.splitext(str(source_files[0] or ""))[1].lower()
                if only_ext not in video_exts:
                    return

        prior_probe = getattr(win, "_clips_probe_worker", None)
        if prior_probe is not None:
            self._call_win("_retire_background_worker", self.retire_background_worker, prior_probe)
            win._clips_probe_worker = None

        from handlers.analysis_worker import ClipsProbeWorker
        worker = ClipsProbeWorker(win.engine, is_file_source, source_files, selected_tl_name, track_indices)

        def _on_probe_ready(layout, clips_info):
            if getattr(win, "_is_closing", False):
                return
            if worker is not getattr(win, "_clips_probe_worker", None):
                return
            win._current_clips_layout = layout or []
            wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
            if wf_tl:
                wf_tl.set_clips_layout(win._current_clips_layout)
            if is_file_source and source_files:
                snap = getattr(win, "_transcription_source", None)
                if isinstance(snap, dict) and clips_info:
                    for ci in clips_info:
                        if isinstance(ci, dict) and ci.get("has_video") and ci.get("height"):
                            snap["first_video_height"] = int(ci.get("height") or 0)
                            break
                if not getattr(win, "_proxy_render_cancelled", False):
                    self._call_win("_maybe_start_background_proxy", self.maybe_start_background_proxy, source_files)
                ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
                if ap and hasattr(ap, "check_audio_availability"):
                    ap.check_audio_availability()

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
        """Extracts and stores clip boundaries for multi-clip visual layout on the timeline ribbon."""
        win = self.win
        layout: list[dict] = []
        try:
            if is_file_source and source_files and len(source_files) > 1:
                clips_info = getattr(win.engine, "current_clips_info", None)
                if not clips_info:
                    clips_info = win.engine.probe_media_files(source_files)
                    win.engine.current_clips_info = clips_info
                layout = compute_clips_layout(clips_info)
            elif not is_file_source and getattr(win.engine, "resolve_handler", None):
                layout = win.engine.resolve_handler.get_timeline_clips_layout(selected_tl_name, track_indices)
        except Exception as e:
            from osdoc import log_warn
            log_warn(f"_detect_and_store_clips_layout: {e}")

        win._current_clips_layout = layout
        wf_tl = getattr(win, "waveform_timeline", None) or getattr(getattr(win, "audio_preview", None), "waveform_timeline", None)
        if wf_tl:
            wf_tl.set_clips_layout(layout)

    def maybe_start_background_proxy(self, source_files: list, force_enable: bool = False):
        win = self.win
        if getattr(win, "_is_closing", False) or not source_files:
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
            _is_worker_running(existing_w)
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
            self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, old_proxy)

        temp_dir = win.engine.os_doc.get_temp_folder()
        os.makedirs(temp_dir, exist_ok=True)
        proxy_path = os.path.join(temp_dir, f"bw_proxy_{os.getpid()}_{int(time.time() * 1000)}.mp4")
        if not hasattr(win, "_session_generated_proxies") or win._session_generated_proxies is None:
            win._session_generated_proxies = set()
        win._session_generated_proxies.add(os.path.abspath(proxy_path))
        if hasattr(win.engine.os_doc, "register_proxy_temp_path"):
            win.engine.os_doc.register_proxy_temp_path(proxy_path)
        elif hasattr(win.engine.os_doc, "register_active_temp_path"):
            win.engine.os_doc.register_active_temp_path(proxy_path)

        if getattr(win, "_proxy_worker", None) is not None:
            self._call_win("_retire_background_worker", self.retire_background_worker, win._proxy_worker)
            win._proxy_worker = None

        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_loading(True, win.txt("msg_proxy_initializing", "Initializing render..."))

        BackgroundProxyWorker = _resolve_main_window_symbol(
            "BackgroundProxyWorker",
            lambda: __import__("handlers.analysis_worker", fromlist=["BackgroundProxyWorker"]).BackgroundProxyWorker,
        )
        fps = clips_info[0].get("fps", 30.0) if clips_info else 30.0
        pw = BackgroundProxyWorker(
            win.engine,
            clips_info,
            proxy_path,
            target_fps=fps,
            source_files=list(source_files),
            target_height=target_height,
            allow_single_clip=allow_single,
        )
        win._proxy_worker = pw
        pw.progress.connect(
            lambda pct, w=pw: (getattr(win, "_on_proxy_progress", None) or self.on_proxy_progress)(pct)
            if w is getattr(win, "_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        pw.proxy_ready.connect(
            lambda p, w=pw: (getattr(win, "_on_bg_proxy_ready", None) or self.on_bg_proxy_ready)(p)
            if w is getattr(win, "_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        pw.proxy_failed.connect(
            lambda err, w=pw: (getattr(win, "_on_bg_proxy_failed", None) or self.on_bg_proxy_failed)(err)
            if w is getattr(win, "_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        pw.proxy_cancelled.connect(
            lambda w=pw: self._call_win("_on_proxy_cancelled", self.on_proxy_cancelled, is_resolve=False)
            if w is getattr(win, "_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        pw.start(QThread.Priority.LowPriority)

    def on_proxy_progress(self, pct: int):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.set_loading_progress(pct)

    def on_proxy_cancelled(self, is_resolve: bool = False):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        if is_resolve:
            self._call_win("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        win._proxy_render_cancelled = True
        old_proxy = getattr(getattr(win, "engine", None), "current_proxy_video_path", None)
        if old_proxy:
            win.engine.current_proxy_video_path = None
            self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, old_proxy)
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_proxy_cancelled(
                win.txt("msg_proxy_cancelled", "Proxy render cancelled."),
                win.txt("btn_retry_proxy_render", "Retry render"),
            )

    def on_bg_proxy_failed(self, err_msg: str):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        from osdoc import log_warn
        log_warn(f"Background file proxy failed: {err_msg}")
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "check_audio_availability"):
            ap.check_audio_availability()

    def cancel_active_proxy_render(self):
        win = self.win
        win._proxy_render_cancelled = True
        w_bg = getattr(win, "_proxy_worker", None)
        if _is_worker_running(w_bg):
            w_bg.cancel()
        w_res = getattr(win, "_resolve_proxy_worker", None)
        if _is_worker_running(w_res):
            w_res.cancel()
            self._call_win("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        ap = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_proxy_cancelled(
                win.txt("msg_proxy_cancelled", "Proxy render cancelled."),
                win.txt("btn_retry_proxy_render", "Retry render"),
            )

    def retry_last_proxy_render(self):
        win = self.win
        win._proxy_render_cancelled = False
        ctx = getattr(win, "_last_proxy_retry_ctx", None) or {}
        if ctx.get("kind") == "resolve":
            self._call_win("_maybe_start_resolve_timeline_proxy", self.maybe_start_resolve_timeline_proxy, ctx.get("timeline_name"))
            return
        if ctx.get("kind") == "file" and ctx.get("source_files"):
            self._call_win(
                "_maybe_start_background_proxy",
                self.maybe_start_background_proxy,
                ctx["source_files"],
                force_enable=bool(ctx.get("allow_single_clip")),
            )
            return
        snap = getattr(win, "_transcription_source", None) or {}
        if snap.get("source_type") == "resolve":
            self._call_win("_maybe_start_resolve_timeline_proxy", self.maybe_start_resolve_timeline_proxy, snap.get("timeline_name"))
        elif snap.get("source_files"):
            self._call_win("_maybe_start_background_proxy", self.maybe_start_background_proxy, snap["source_files"], force_enable=True)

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
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_file_proxy_hint(False)
        snap = getattr(win, "_transcription_source", None) or {}
        sfiles = list(snap.get("source_files") or [])
        if sfiles:
            self._call_win("_maybe_start_background_proxy", self.maybe_start_background_proxy, sfiles, force_enable=True)

    def on_bg_proxy_ready(self, proxy_path: str):
        win = self.win
        if getattr(win, "_is_closing", False):
            self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, proxy_path)
            return
        snap = getattr(win, "_transcription_source", None) or {}
        if snap.get("source_type") != "file" or getattr(win, "_proxy_render_cancelled", False):
            self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, proxy_path)
            return
        prev = getattr(win.engine, "current_proxy_video_path", None)
        if prev and os.path.abspath(prev) != os.path.abspath(proxy_path):
            self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, prev)
        win.engine.current_proxy_video_path = proxy_path
        if not hasattr(win, "_session_generated_proxies") or win._session_generated_proxies is None:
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
        """Opens Settings directly to DaVinci Resolve -> Timeline Video Preview Proxy controls."""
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
        """Starts background timeline video proxy render in DaVinci Resolve if enabled and timeline is complex."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        snap_type = (getattr(win, "_transcription_source", None) or {}).get("source_type")
        is_file_source = (snap_type == "file") if snap_type else (getattr(win, "current_source_type", "resolve") == "file")
        if is_file_source:
            return

        # Never compete with GPU/CPU transcription; check BOTH _analysis_worker and legacy analyze_thread
        if is_analysis_busy(
            bool(getattr(win, "_is_live_transcribing", False)),
            _is_worker_running(getattr(win, "_analysis_worker", None)),
            _is_worker_running(getattr(win, "analyze_thread", None)),
        ):
            return

        prefs = win.engine.load_preferences() if hasattr(win.engine, "load_preferences") else {}
        if not prefs.get("resolve_render_timeline_proxy", config.DEFAULT_SETTINGS["resolve_render_timeline_proxy"]):
            ap = getattr(win, "audio_preview", None)
            if ap and hasattr(ap, "refresh_resolve_proxy_banner"):
                ap.refresh_resolve_proxy_banner()
            return

        if not getattr(win.engine, "resolve_handler", None):
            return

        tl_name = selected_tl_name or (
            win._transcription_source.get("timeline_name")
            if getattr(win, "_transcription_source", None)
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

        existing_rw = getattr(win, "_resolve_proxy_worker", None)
        if existing_rw is not None:
            self._call_win("_retire_background_worker", self.retire_background_worker, existing_rw)
            win._resolve_proxy_worker = None

        win._proxy_render_cancelled = False
        win._last_proxy_retry_ctx = {"kind": "resolve", "timeline_name": tl_name}
        old_proxy = getattr(win.engine, "current_proxy_video_path", None)
        if old_proxy:
            win.engine.current_proxy_video_path = None
            self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, old_proxy)

        ap = getattr(win, "audio_preview", None)
        if ap and hasattr(ap, "video_preview_widget"):
            msg = win.txt("msg_proxy_initializing", "Initializing render...")
            ap.video_preview_widget.show_loading(True, msg)

        self._call_win("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, True)

        ResolveTimelineProxyWorker = _resolve_main_window_symbol(
            "ResolveTimelineProxyWorker",
            lambda: __import__("handlers.analysis_worker", fromlist=["ResolveTimelineProxyWorker"]).ResolveTimelineProxyWorker,
        )
        rw = ResolveTimelineProxyWorker(win.engine, tl_name, temp_dir, unique_id)
        win._resolve_proxy_worker = rw
        rw.progress.connect(
            lambda pct, w=rw: (getattr(win, "_on_proxy_progress", None) or self.on_proxy_progress)(pct)
            if w is getattr(win, "_resolve_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        rw.proxy_ready.connect(
            lambda p, w=rw: (getattr(win, "_on_resolve_proxy_ready", None) or self.on_resolve_proxy_ready)(p)
            if w is getattr(win, "_resolve_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        rw.proxy_failed.connect(
            lambda err, w=rw: (getattr(win, "_on_resolve_proxy_failed", None) or self.on_resolve_proxy_failed)(err)
            if w is getattr(win, "_resolve_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        rw.proxy_cancelled.connect(
            lambda w=rw: self._call_win("_on_proxy_cancelled", self.on_proxy_cancelled, is_resolve=True)
            if w is getattr(win, "_resolve_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        rw.finished.connect(
            lambda w=rw: self._call_win("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
            if w is getattr(win, "_resolve_proxy_worker", None) and not getattr(win, "_is_closing", False)
            else None
        )
        rw.start()

    def on_resolve_proxy_ready(self, proxy_path: str):
        win = self.win
        self._call_win("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        snap = getattr(win, "_transcription_source", None) or {}
        if getattr(win, "_is_closing", False) or snap.get("source_type") == "file" or getattr(win, "_proxy_render_cancelled", False):
            self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, proxy_path)
            return
        prev = getattr(win.engine, "current_proxy_video_path", None)
        if prev and os.path.abspath(prev) != os.path.abspath(proxy_path):
            self._call_win("_delete_proxy_file_now", self.delete_proxy_file_now, prev)
        win.engine.current_proxy_video_path = proxy_path
        if not hasattr(win, "_session_generated_proxies") or win._session_generated_proxies is None:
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
        win = self.win
        self._call_win("_set_resolve_proxy_assemble_lock", self.set_resolve_proxy_assemble_lock, False)
        if getattr(win, "_is_closing", False):
            return
        from osdoc import log_warn
        log_warn(f"Resolve timeline proxy failed: {err_msg}")
        ap = getattr(win, "audio_preview", None)
        if ap and hasattr(ap, "video_preview_widget"):
            ap.video_preview_widget.show_loading(False)
            ap.video_preview_widget.show_placeholder(True, win.txt("lbl_davinci_timeline", "DaVinci Resolve Timeline"))

    # ------------------------------------------------------------------
    # 5. Background .bws Import & Silence Recompute
    # ------------------------------------------------------------------

    def on_import_project(self, override_path=None):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        ProjectImportWorker = _resolve_main_window_symbol(
            "_ProjectImportWorker",
            lambda: __import__("handlers.analysis_worker", fromlist=["ProjectImportWorker"]).ProjectImportWorker,
        )
        try:
            path = override_path
            if not path:
                saves_dir = getattr(win.engine.os_doc, "saves_dir", os.path.join(win.engine.os_doc.install_dir, "saves"))
                os.makedirs(saves_dir, exist_ok=True)
                path, _ = QFileDialog.getOpenFileName(
                    win if isinstance(win, QObject) else None,
                    win.txt("btn_import_project"),
                    saves_dir,
                    "BadWords Save (*.bws);;JSON Files (*.json)",
                )
            if not path:
                return

            win._pre_import_stack_idx = win._stack.currentIndex() if hasattr(win, "_stack") else 0

            import_txt = win.txt("status_importing_project") if hasattr(win, "txt") else "Loading project..."
            if hasattr(win, "lbl_processing_status") and is_valid_qobj(win.lbl_processing_status):
                win.lbl_processing_status.setText(import_txt)
            if hasattr(win, "lbl_first_run_hint") and is_valid_qobj(win.lbl_first_run_hint):
                win.lbl_first_run_hint.hide()
            if hasattr(win, "btn_cancel_analysis") and is_valid_qobj(win.btn_cancel_analysis):
                win.btn_cancel_analysis.hide()
            if hasattr(win, "bar_processing") and is_valid_qobj(win.bar_processing):
                win.bar_processing.set_value(-1)
            if hasattr(win, "go_to_page"):
                win.go_to_page(1)
            QApplication.processEvents()

            prior_imp = getattr(win, "_import_worker", None)
            if prior_imp is not None:
                self._call_win("_retire_background_worker", self.retire_background_worker, prior_imp)
                win._import_worker = None

            iw = ProjectImportWorker(win.engine, path)
            win._import_worker = iw

            def _on_import_status(s):
                if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
                    return
                lbl_s = getattr(win, "lbl_processing_status", None)
                if lbl_s is not None and is_valid_qobj(lbl_s):
                    lbl_s.setText(s)
                self._call_win("_show_temporary_status", self.show_temporary_status, s)

            def _on_import_err(err):
                if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
                    return
                if hasattr(win, "bar_processing") and is_valid_qobj(win.bar_processing):
                    win.bar_processing.set_value(0)
                if hasattr(win, "go_to_page"):
                    win.go_to_page(getattr(win, "_pre_import_stack_idx", 0))
                self._call_win("_show_temporary_status", self.show_temporary_status, f"Import error: {err}")
                dlg = CustomMsgBox(win, win.txt("lbl_error"), f"{win.txt('msg_load_project_failed')}:\n{err}", win.txt("btn_ok"))
                dlg.exec()

            iw.status_updated.connect(
                lambda s, w=iw: _on_import_status(s)
                if w is getattr(win, "_import_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            iw.finished_error.connect(
                lambda err, w=iw: _on_import_err(err)
                if w is getattr(win, "_import_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            iw.finished_success.connect(
                lambda st, mt, w=iw: (getattr(win, "_apply_imported_project", None) or self.apply_imported_project)(st, mt)
                if w is getattr(win, "_import_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            iw.start()
        except Exception as e:
            from osdoc import log_error as _le
            _le(f"_on_import_project initialization error: {e}")

    def apply_imported_project(self, state: dict, meta: dict):
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        WorkspaceWarningOverlay = _resolve_main_window_symbol(
            "WorkspaceWarningOverlay",
            lambda: __import__("gui.main_window", fromlist=["WorkspaceWarningOverlay"]).WorkspaceWarningOverlay,
        )
        try:
            if hasattr(win, "bar_processing") and is_valid_qobj(win.bar_processing):
                win.bar_processing.set_value(0)
            if getattr(win, "_import_worker", None) is not None:
                try:
                    win._import_worker.wait(1000)
                except Exception:
                    pass
                win._import_worker = None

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

            def _restore_prev_on_cancel():
                win._transcription_source = prev_source
                win.current_source_type = prev_source_type
                win._assembly_recipe = prev_recipe
                win._media_inventory = prev_inventory
                win._extracted_drt_path = prev_drt
                win._extracted_xml_path = prev_xml
                win.go_to_page(getattr(win, "_pre_import_stack_idx", 0))
                if hasattr(win, "_panel_left"):
                    win._panel_left.hide()
                if hasattr(win, "_panel_right"):
                    win._panel_right.hide()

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

            if bws_extras:
                win._assembly_recipe = bws_extras.get("assembly_recipe")
                win._media_inventory = bws_extras.get("media_inventory")
                win._extracted_drt_path = bws_extras.get("drt_path")
                win._extracted_xml_path = bws_extras.get("xml_path")

                if missing_media:
                    files_str = ""
                    for m in missing_media[:5]:
                        files_str += f"- {m.get('basename', 'Unknown')}\n"
                    if len(missing_media) > 5:
                        files_str += f"... [+ {len(missing_media)-5}]\n"

                    msg_text = win.txt("bws_media_missing_desc").replace("{files}", files_str.strip())
                    msg_box = WorkspaceWarningOverlay(
                        win._stack,
                        win.txt("bws_media_missing_title"),
                        msg_text,
                        win.txt("bws_btn_continue"),
                        btn_cancel_text=win.txt("btn_cancel"),
                    )
                    if msg_box.exec() != QDialog.Accepted:
                        _restore_prev_on_cancel()
                        return

                if bws_extras.get("timeline_fingerprint") and getattr(win, "resolve_handler", None) and win.resolve_handler.is_connected():
                    if found_tl and is_exact:
                        if target_name and target_name != found_tl and win._transcription_source is not None:
                            win._transcription_source["timeline_name"] = found_tl
                            if hasattr(win, "_title_bar"):
                                win._title_bar.set_source_info(found_tl, tracks_str)
                    else:
                        cand_import_path = win._extracted_drt_path or getattr(win, "_extracted_xml_path", None)
                        if exists_by_name:
                            msg_box = WorkspaceWarningOverlay(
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
                            msg_box = WorkspaceWarningOverlay(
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

            # Committed to loading the imported project: isolate from previous session media/workers/undo
            self._call_win(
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
            if words and isinstance(words[0], dict) and getattr(win, "engine", None) is not None:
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
                    layout = compute_clips_layout(imp_clips)
                    if layout:
                        win._current_clips_layout = layout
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
                # INVARIANT (Point 8): Keep leading filler/hallucination tokens visible after .bws import.
                win.show_hidden_start = True
                win.text_canvas.load_data(state.get("words_data", []))
                win._show_transcript_view()

            saved_chapters = state.get("chapters", [])
            saved_current_idx = state.get("current_chapter_idx", -1)
            if saved_chapters:
                win._chapters = saved_chapters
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
                        self._call_win("_maybe_start_background_proxy", self.maybe_start_background_proxy, imp_files)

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
        except Exception as e:
            from osdoc import log_error
            log_error(f"Failed to load project: {e}\n{traceback.format_exc()}")
            dlg = CustomMsgBox(win, win.txt("lbl_error"), f"{win.txt('msg_load_project_failed')}:\n{e}", win.txt("btn_ok"))
            dlg.exec()

    def trigger_silence_recompute(self):
        """Debounced trigger for FFmpeg silence detection when threshold changes."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        if not hasattr(win, "_silence_debounce_timer") or win._silence_debounce_timer is None:
            win._silence_debounce_timer = QTimer(_qt_parent(win))
            win._silence_debounce_timer.setSingleShot(True)
            win._silence_debounce_timer.timeout.connect(
                getattr(win, "_run_silence_recompute", None) or self.run_silence_recompute
            )
        win._silence_debounce_timer.start(350)

    def run_silence_recompute(self):
        """Asynchronously runs FFmpeg silence detection on active audio with current threshold and baseline min_dur."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        canvas = getattr(win, "text_canvas", None)
        if not canvas or not getattr(canvas, "words_data", None):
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
            self._call_win("_retire_background_worker", self.retire_background_worker, prev_worker)
            win._silence_detect_worker = None

        from handlers.analysis_worker import SilenceDetectWorker
        worker = SilenceDetectWorker(win.engine, active_wav, thresh_val, min_dur_val, pad_s, auto_thresh, use_vad)

        def _on_detected(new_silences, sil_meta):
            # INVARIANT (Point 10C): Ignore stale results from retired workers or closing window.
            if getattr(win, "_is_closing", False) or worker is not getattr(win, "_silence_detect_worker", None):
                return
            if canvas and getattr(canvas, "words_data", None) and isinstance(canvas.words_data[0], dict):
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
            win._refresh_cut_preview()

        worker.detected.connect(_on_detected)
        win._silence_detect_worker = worker
        worker.start()

    # ------------------------------------------------------------------
    # 6. Serialized Post-Startup Checks, Updates & Idle Settings Preload
    # ------------------------------------------------------------------

    def schedule_startup_checks(self):
        """
        Schedules telemetry/v4-notice -> crash recovery -> update check sequentially
        using managed single-shot timers so modal popups never overlap.
        """
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        parent = _qt_parent(win)

        for attr in ("_startup_telemetry_timer", "_startup_crash_timer", "_startup_update_timer"):
            old_t = getattr(win, attr, None)
            if old_t is not None:
                try:
                    old_t.stop()
                except Exception:
                    pass

        t_tel = QTimer(parent)
        t_tel.setSingleShot(True)
        t_crash = QTimer(parent)
        t_crash.setSingleShot(True)
        t_upd = QTimer(parent)
        t_upd.setSingleShot(True)

        win._startup_telemetry_timer = t_tel
        win._startup_crash_timer = t_crash
        win._startup_update_timer = t_upd

        # Capture bound callables at schedule time so temporary __init__ patches
        # (e.g. `with patch.object(BadWordsGUI, 'check_telemetry', ...): win = BadWordsGUI(...)`)
        # stay honored when the timers fire later.
        tel_fn = getattr(win, "check_telemetry", None)
        crash_fn = getattr(win, "_check_crash_recovery", None)
        upd_fn = getattr(win, "_start_update_check", None)

        def _step_telemetry():
            if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
                return
            if callable(tel_fn):
                tel_fn()
            else:
                self._call_win("check_telemetry", self.check_telemetry)
            if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
                return
            if is_valid_qobj(t_crash):
                t_crash.start(150)

        def _step_crash_recovery():
            if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
                return
            if callable(crash_fn):
                crash_fn()
            else:
                self._call_win("_check_crash_recovery", self.check_crash_recovery)
            if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
                return
            if is_valid_qobj(t_upd):
                t_upd.start(800)

        def _step_update_check():
            if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
                return
            if callable(upd_fn):
                upd_fn()
            else:
                self._call_win("_start_update_check", self.start_update_check)

        t_tel.timeout.connect(_step_telemetry)
        t_crash.timeout.connect(_step_crash_recovery)
        t_upd.timeout.connect(_step_update_check)
        t_tel.start(500)

    def check_telemetry(self):
        """Show first-launch consent for new users or dedicated crash-report prompt for existing users."""
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        TelemetryPopup = _resolve_main_window_symbol(
            "TelemetryPopup",
            lambda: __import__("gui.components.dialogs", fromlist=["TelemetryPopup"]).TelemetryPopup,
        )
        CrashReportConsentDialog = _resolve_main_window_symbol(
            "CrashReportConsentDialog",
            lambda: __import__("gui.components.dialogs", fromlist=["CrashReportConsentDialog"]).CrashReportConsentDialog,
        )
        parent = _qt_parent(win)

        opt_in = win.engine.os_doc.get_telemetry_pref("telemetry_opt_in")
        auto_crash = win.engine.os_doc.get_telemetry_pref("auto_crash_report")

        if opt_in is None:
            popup = TelemetryPopup(win.engine, parent=parent)
            popup.exec()
        else:
            if opt_in is True:
                win.engine.send_telemetry_ping("app_started")
            if auto_crash is None:
                dlg = CrashReportConsentDialog(win.engine, parent=parent)
                dlg.exec()

        if getattr(win, "_is_closing", False):
            return
        self._call_win("check_v4_migration_notice", self.check_v4_migration_notice)

    def check_v4_migration_notice(self):
        """Show V4MigrationDialog once if upgrading from 3.x to 4.0.0 via legacy updater."""
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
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
            dlg = V4MigrationDialog(lang=lang, parent=_qt_parent(win))
            dlg.exec()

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
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        WorkspaceWarningOverlay = _resolve_main_window_symbol(
            "WorkspaceWarningOverlay",
            lambda: __import__("gui.main_window", fromlist=["WorkspaceWarningOverlay"]).WorkspaceWarningOverlay,
        )
        autosave_dir = win.engine.os_doc.get_autosave_dir()
        flag_path = os.path.join(autosave_dir, ".clean_exit")
        meta_path = os.path.join(autosave_dir, "recovery_meta.json")
        save_path = os.path.join(autosave_dir, "recovery.bws")

        crashed = False
        if not os.path.exists(flag_path) and os.path.exists(meta_path) and os.path.exists(save_path):
            crashed = True

        if crashed:
            # Skip modal overlay if user already started analyzing / editing
            stack = getattr(win, "_stack", None)
            cur_idx = 0
            if stack is not None and callable(getattr(stack, "currentIndex", None)):
                try:
                    cur_idx = int(stack.currentIndex())
                except Exception:
                    cur_idx = 0
            if cur_idx not in (1, 2):
                try:
                    with open(meta_path, "r", encoding="utf-8") as f:
                        meta = json.load(f)

                    proj_name = meta.get("project_name", "Unknown")
                    timestamp = meta.get("timestamp", "Unknown time")

                    msg_text = win.txt("msg_crash_desc").format(project=proj_name, time=timestamp)
                    msg_box = WorkspaceWarningOverlay(
                        win._stack,
                        win.txt("msg_crash_title"),
                        msg_text,
                        win.txt("btn_restore"),
                        btn_cancel_text=win.txt("btn_discard"),
                    )
                    if msg_box.exec() == QDialog.Accepted:
                        win._on_import_project(override_path=save_path)
                except Exception as e:
                    from osdoc import log_error
                    log_error(f"Failed to check crash recovery: {e}")

        try:
            if os.path.exists(flag_path):
                os.remove(flag_path)
        except Exception:
            pass

    def open_update_dialog(self, latest_ver: str, gh_url: str, gl_url: str):
        """Open UpdateNotifyDialog manually (e.g. from settings version card)."""
        self.show_update_dialog(latest_ver, gh_url, gl_url, is_manual=True)

    def start_update_check(self):
        """Start background update-check thread."""
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        if _is_worker_running(getattr(win, "_update_thread", None)):
            return
        UpdateCheckThread = _resolve_main_window_symbol(
            "UpdateCheckThread",
            lambda: __import__("gui.components.dialogs", fromlist=["UpdateCheckThread"]).UpdateCheckThread,
        )
        try:
            prefs = win.engine.load_preferences() or {}
            notify = bool(prefs.get("auto_check_updates", True))
            auto = bool(prefs.get("auto_update_on_start", False))
            include_beta = bool(prefs.get("update_include_beta", False))

            if not notify:
                return

            ut = UpdateCheckThread(config.VERSION, include_beta=include_beta, parent=_qt_parent(win))
            win._update_thread = ut

            if auto:
                ut.update_available.connect(getattr(win, "_do_silent_auto_update", None) or self.do_silent_auto_update)
            else:
                ut.update_available.connect(getattr(win, "_show_update_dialog", None) or self.show_update_dialog)

            ut.start()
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
        """Run update script in a background daemon thread without blocking GUI or killing Resolve API."""
        win = self.win
        from osdoc import log_info, log_error
        UpdateNotifyDialog = _resolve_main_window_symbol(
            "UpdateNotifyDialog",
            lambda: __import__("gui.components.dialogs", fromlist=["UpdateNotifyDialog"]).UpdateNotifyDialog,
        )

        log_info(f"[AutoUpdate] Silent auto-update to {latest_ver} starting in background...")

        is_win = win.engine.os_doc.is_win
        urls = [UpdateNotifyDialog._UPDATE_SCRIPT, UpdateNotifyDialog._UPDATE_SCRIPT_GL]
        install_dir = getattr(win.engine.os_doc, "install_dir", "")
        if hasattr(win.engine.os_doc, "get_venv_python_path"):
            venv_py = win.engine.os_doc.get_venv_python_path()
        elif is_win:
            venv_py = os.path.join(install_dir, "venv", "Scripts", "pythonw.exe")
            if not os.path.isfile(venv_py):
                venv_py = os.path.join(install_dir, "venv", "Scripts", "python.exe")
        else:
            venv_py = os.path.join(install_dir, "venv", "bin", "python3")
        if not os.path.isfile(venv_py):
            venv_py = sys.executable

        sp_kwargs = win.engine.os_doc.get_subprocess_kwargs() if hasattr(win.engine, "os_doc") else {}
        if not sp_kwargs and is_win:
            sp_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
            sp_kwargs["startupinfo"] = si

        class _Bridge(QObject):
            done = Signal(bool, str)

        _bridge = _Bridge(_qt_parent(win))

        def _notify_done(success: bool, err: str) -> None:
            # INVARIANT (#032): Main window may close/destroy _bridge while silent update runs.
            if safe_emit(_bridge, _bridge.done, success, err):
                return
            if success:
                log_info(f"[AutoUpdate] Update to {latest_ver} applied silently (window closed).")
            else:
                log_error(f"[AutoUpdate] Silent update failed (window closed): {err}")

        def _on_done(success, err):
            if not is_valid_qobj(win) or getattr(win, "_is_closing", False):
                if success:
                    log_info(f"[AutoUpdate] Update to {latest_ver} applied silently (window closed).")
                else:
                    log_error(f"[AutoUpdate] Silent update failed (window closed): {err}")
                return
            if success:
                log_info(f"[AutoUpdate] Update to {latest_ver} applied silently. Restart to load new version.")
                win._pending_update_ver = latest_ver
                self._call_win("_show_auto_update_done", self.show_auto_update_done, latest_ver)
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
            tmp = None
            try:
                try:
                    import certifi
                    ctx = ssl.create_default_context(cafile=certifi.where())
                except Exception:
                    ctx = ssl.create_default_context()
                content = None
                for url in urls:
                    try:
                        with urllib.request.urlopen(url, timeout=20, context=ctx) as r:
                            content = r.read()
                        break
                    except Exception:
                        continue
                if not content:
                    _notify_done(False, "Could not download update script.")
                    return
                fd, tmp = tempfile.mkstemp(suffix=".py", prefix="bw_autoupd_")
                with os.fdopen(fd, "wb") as fh:
                    fh.write(content)

                cmd = [venv_py, tmp]
                if install_dir:
                    cmd.extend(["--install-dir", install_dir])
                if latest_ver and str(latest_ver).strip():
                    cmd.extend(["--version", str(latest_ver).strip()])

                result = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    encoding="utf-8",
                    errors="replace",
                    timeout=600,
                    **sp_kwargs,
                )
                for line in (result.stdout or "").splitlines():
                    log_info(f"[AutoUpdate] {line}")
                _notify_done(
                    result.returncode == 0,
                    f"Exit code {result.returncode}" if result.returncode != 0 else "",
                )
            except subprocess.TimeoutExpired:
                _notify_done(False, "Timeout (>10 min)")
            except Exception as e:
                _notify_done(False, str(e))
            finally:
                if tmp:
                    try:
                        os.remove(tmp)
                    except Exception:
                        pass

        threading.Thread(target=_worker, daemon=True).start()

    def show_auto_update_done(self, latest_ver: str):
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        try:
            title = win.txt("update_notify_title")
            msg = win.txt("update_notify_success")
            ok = win.txt("btn_ok")
            CustomMsgBox(win, title, msg, ok).exec()
        except Exception as e:
            from osdoc import log_error
            log_error(f"[AutoUpdate] Could not show restart notice: {e}")

    def show_update_dialog(self, latest_ver: str, gh_url: str, gl_url: str, release_notes: str = "", is_manual: bool = False):
        """Show the UpdateNotifyDialog on the main (GUI) thread, deferring if Page 1 processing is active."""
        win = self.win
        if getattr(win, "_is_closing", False) or not is_valid_qobj(win):
            return
        if not is_manual:
            stack = getattr(win, "_stack", None)
            if stack is not None and callable(getattr(stack, "currentIndex", None)):
                try:
                    if int(stack.currentIndex()) == 1:
                        tmr = getattr(win, "_deferred_update_timer", None)
                        if tmr is None or not is_valid_qobj(tmr):
                            tmr = QTimer(_qt_parent(win))
                            tmr.setSingleShot(True)
                            win._deferred_update_timer = tmr
                        else:
                            tmr.stop()
                            try:
                                tmr.timeout.disconnect()
                            except Exception:
                                pass
                        tmr.timeout.connect(
                            lambda lv=latest_ver, gh=gh_url, gl=gl_url, rn=release_notes: self.show_update_dialog(
                                lv, gh, gl, rn, is_manual=False
                            )
                        )
                        tmr.start(1500)
                        return
                except Exception:
                    pass

        UpdateNotifyDialog = _resolve_main_window_symbol(
            "UpdateNotifyDialog",
            lambda: __import__("gui.components.dialogs", fromlist=["UpdateNotifyDialog"]).UpdateNotifyDialog,
        )
        try:
            from gui.dialogs.update_dialog import is_prerelease_version
            is_win = win.engine.os_doc.is_win
            is_mac = getattr(win.engine.os_doc, "is_mac", False)
            install_dir = win.engine.os_doc.install_dir
            ut = getattr(win, "_update_thread", None)
            is_pre = bool(getattr(ut, "latest_is_prerelease", False)) or is_prerelease_version(latest_ver)
            ver_notes = list(getattr(ut, "version_notes", None) or [])
            dlg = UpdateNotifyDialog(
                parent=_qt_parent(win),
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
        """True while AI analysis, Fast Silence, or .bws import is running or shutting down."""
        win = self.win
        if getattr(win, "_is_closing", False) or getattr(win, "_is_live_transcribing", False):
            return True
        if _is_worker_running(getattr(win, "_analysis_worker", None)):
            return True
        if _is_worker_running(getattr(win, "_import_worker", None)):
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
        """Quietly constructs and preloads SettingsDialog ~1s after MainWindow shows."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        if getattr(win, "_settings_dialog", None) is not None:
            return
        if self._call_win("_is_analysis_active_for_preload", self.is_analysis_active_for_preload):
            tmr = getattr(win, "_settings_preload_timer", None)
            if tmr is None:
                tmr = QTimer(_qt_parent(win))
                tmr.setSingleShot(True)
                tmr.timeout.connect(getattr(win, "_start_idle_settings_preload", None) or self.start_idle_settings_preload)
                win._settings_preload_timer = tmr
            tmr.start(1500)
            return
        self._call_win("_preload_settings", self.preload_settings, incremental=True)

    def preload_settings(self, incremental: bool = False):
        win = self.win
        SettingsDialog = _resolve_main_window_symbol(
            "SettingsDialog",
            lambda: __import__("gui.components.dialogs", fromlist=["SettingsDialog"]).SettingsDialog,
        )
        try:
            if not hasattr(win, "_settings_dialog") or win._settings_dialog is None:
                win._settings_dialog = SettingsDialog(win.engine, _qt_parent(win))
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
                if getattr(win, "_is_closing", False):
                    return
                d = getattr(win, "_settings_dialog", None)
                if d is None or not hasattr(d, "category_list") or not hasattr(d, "_ensure_page_built"):
                    return
                if d.isVisible():
                    return
                if self._call_win("_is_analysis_active_for_preload", self.is_analysis_active_for_preload):
                    stmr = getattr(win, "_settings_preload_step_timer", None)
                    if stmr is not None:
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
                    if stmr is not None and win._settings_preload_next_idx < total:
                        stmr.start(35)

            stmr = getattr(win, "_settings_preload_step_timer", None)
            if stmr is None:
                stmr = QTimer(_qt_parent(win))
                stmr.setSingleShot(True)
                stmr.timeout.connect(_build_next_preload_page)
                win._settings_preload_step_timer = stmr
            stmr.start(35)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 7. Safe Cross-Platform Shutdown (closeEvent)
    # ------------------------------------------------------------------

    def close_event(self, event):
        win = self.win
        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        QAppCls = _resolve_main_window_symbol("QApplication", lambda: QApplication)

        # INVARIANT: If Settings is open with unsaved changes, block closing BOTH until resolved.
        dlg = getattr(win, "_settings_dialog", None)
        if dlg is not None and dlg.isVisible() and hasattr(dlg, "has_unsaved_changes") and dlg.has_unsaved_changes():
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()
            dlg.close()
            if dlg.isVisible():
                event.ignore()
                return

        msg_box = CustomMsgBox(
            _qt_parent(win),
            win.txt("msg_quit_title"),
            win.txt("msg_quit_desc"),
            win.txt("btn_yes"),
            win.txt("btn_no"),
        )
        if msg_box.exec() != QDialog.Accepted:
            event.ignore()
            return

        win._is_closing = True
        win._analysis_launch_gen = int(getattr(win, "_analysis_launch_gen", 0) or 0) + 1

        # Persist macOS window fullscreen / maximized / normal geometry for next launch
        if sys.platform == "darwin" and getattr(win, "engine", None):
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

        # Stop all managed timers and animations on win
        for _tmr_attr in (
            "_bridge_watch_timer",
            "_settings_preload_timer",
            "_settings_preload_step_timer",
            "_status_timer",
            "_silence_debounce_timer",
            "_hint_timer",
            "_hint_anim_out",
            "_hint_anim_in",
            "_startup_telemetry_timer",
            "_startup_crash_timer",
            "_startup_update_timer",
            "_deferred_update_timer",
            "_assembly_start_timer",
            "_screen_scale_timer",
            "_lang_shake_anim",
            "_script_shake_anim",
        ):
            _tmr = getattr(win, _tmr_attr, None)
            if _tmr is not None:
                try:
                    _tmr.stop()
                except Exception:
                    pass

        ws_ctrl = getattr(win, "workspace_ctrl", None)
        if ws_ctrl is not None:
            _att_tmr = getattr(ws_ctrl, "_action_tt_timer", None)
            if _att_tmr is not None:
                try:
                    _att_tmr.stop()
                except Exception:
                    pass

        top_island = getattr(win, "top_island", None)
        if top_island is not None and hasattr(top_island, "stop_and_cleanup"):
            try:
                top_island.stop_and_cleanup()
            except Exception:
                pass

        autosave_mgr = getattr(win, "autosave_manager", None)
        if autosave_mgr is not None and hasattr(autosave_mgr, "stop"):
            try:
                autosave_mgr.stop()
            except Exception:
                pass

        # INVARIANT (#033): Mark AnalysisWorker and proxy workers cancelled/interrupted BEFORE
        # terminating engine subprocesses so workers never race on EOF and fire bogus crash reports.
        for _cancel_first_attr in ("_analysis_worker", "_proxy_worker", "_resolve_proxy_worker"):
            _w_first = getattr(win, _cancel_first_attr, None)
            if _w_first is not None:
                try:
                    if hasattr(_w_first, "cancel"):
                        _w_first.cancel()
                    _w_first.requestInterruption()
                except Exception:
                    pass

        eng = getattr(win, "engine", None)
        if eng is not None:
            _cancel_eng = getattr(eng, "request_cancel_analysis", None)
            if callable(_cancel_eng):
                try:
                    _cancel_eng()
                except Exception:
                    pass
            if hasattr(eng, "cancel_compare_subprocess"):
                try:
                    eng.cancel_compare_subprocess()
                except Exception:
                    pass
            _rh_close = getattr(eng, "resolve_handler", None)
            _bc_close = getattr(_rh_close, "bridge_client", None) if _rh_close is not None else None
            if _bc_close is not None and hasattr(_bc_close, "request_cancel"):
                try:
                    _bc_close.request_cancel()
                except Exception:
                    pass

        # Stop widget-owned workers before destroying Qt widgets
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
                _to_close.stop_track_worker(wait_ms=0)
            except Exception:
                pass

        ap_close = getattr(win, "audio_preview", None) or getattr(win, "media_preview_bar", None)
        if ap_close is not None:
            try:
                if getattr(ap_close, "update_timer", None) is not None:
                    ap_close.update_timer.stop()
            except Exception:
                pass
            if hasattr(ap_close, "_teardown_boost_sink"):
                try:
                    ap_close._teardown_boost_sink()
                except Exception:
                    pass

        # Stop waveform_timeline worker & retiring pool on both audio_preview.waveform_timeline and win.waveform_timeline
        _wf_seen = set()
        for _wt in (
            getattr(ap_close, "waveform_timeline", None) if ap_close is not None else None,
            getattr(win, "waveform_timeline", None),
        ):
            if _wt is None or id(_wt) in _wf_seen:
                continue
            _wf_seen.add(id(_wt))
            try:
                if hasattr(_wt, "_hide_bw_tooltip"):
                    _wt._hide_bw_tooltip()
                _wt_w = getattr(_wt, "_worker", None)
                if _wt_w is not None and _wt_w.isRunning():
                    _wt_w.requestInterruption()
                    _wt_w.wait(1500)
                for _rw in list(getattr(_wt, "_retiring_workers", []) or []):
                    if _rw is not None and _rw.isRunning():
                        _rw.requestInterruption()
                        _rw.wait(500)
                if hasattr(_wt, "_retiring_workers"):
                    _wt._retiring_workers = []
            except Exception:
                pass

        # Disconnect worker signals BEFORE joining so _RefWorker cannot spawn _TimelineWorker mid-shutdown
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
                ("_update_thread", ("update_available", "up_to_date", "check_failed", "finished")),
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

        # Cleanly cancel and join background QThreads so Qt never aborts on teardown (0xC0000409 / SIGABRT)
        # INVARIANT: _ref_worker must be joined BEFORE _timeline_worker.
        for _th_attr in (
            "_analysis_worker", "_proxy_worker", "_clips_probe_worker",
            "_resolve_proxy_worker", "_ref_worker", "_timeline_worker",
            "_track_worker", "_standalone_worker", "_analyze_thread", "_sbs_thread",
            "_import_worker", "_silence_detect_worker", "_assembly_thread",
        ):
            _th = getattr(win, _th_attr, None)
            if _th is not None:
                try:
                    if _th.isRunning():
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
                if _ut.isRunning():
                    _ut.requestInterruption()
                    if not _ut.wait(300):
                        from gui.main_window import BadWordsGUI
                        pool = getattr(BadWordsGUI, "_detached_bg_threads", None)
                        if pool is None:
                            pool = []
                            BadWordsGUI._detached_bg_threads = pool
                        _ut.setParent(None)
                        pool.append(_ut)
                        _ut.finished.connect(lambda t=_ut, p=pool: p.remove(t) if t in p else None)
            except Exception:
                pass
            win._update_thread = None

        for _rw in list(getattr(win, "_retiring_workers", []) or []):
            try:
                if _rw is not None and _rw.isRunning():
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

        app_inst = QAppCls.instance()
        if app_inst is not None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                try:
                    app_inst.focusChanged.disconnect(win._on_app_focus_changed)
                except Exception:
                    pass
            if getattr(win, "_global_app_filter", None):
                try:
                    app_inst.removeEventFilter(win._global_app_filter)
                except Exception:
                    pass
                win._global_app_filter = None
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
            self.delete_proxy_file_now(_p_path)
        cur_p = getattr(getattr(win, "engine", None), "current_proxy_video_path", None)
        if cur_p:
            self.delete_proxy_file_now(cur_p)

        # Write clean exit flag
        try:
            flag_path = os.path.join(win.engine.os_doc.get_autosave_dir(), ".clean_exit")
            with open(flag_path, "w", encoding="utf-8") as f:
                f.write("ok")
        except Exception:
            pass

        if hasattr(win, "_dwm_cloak"):
            win._dwm_cloak(True)
        event.accept()
        if getattr(win, "closeEvent_callback", None):
            win.closeEvent_callback()
