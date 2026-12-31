#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: welcome_controller.py
ROLE: Green Zone Decoupled Controller
DESCRIPTION:
Cohesive controller extracted from BadWordsGUI managing the Welcome screen:
- Asynchronous DaVinci Resolve reconnection and timeline/track combo population
- Track selection mirroring and name-to-index resolution
- More Accurate script panel toggle animation
- Fast Silence validation, launch, parameter clamping, persistence, and Editor sync
Also exposes pure, Qt-free, unit-testable helper functions for Point 11 invariants.
"""

from __future__ import annotations

import math
import os
import re
import sys

from PySide6.QtCore import QEasingCurve, QThread, QTimer, QVariantAnimation, Signal


def _is_valid_qobj(obj) -> bool:
    """Return True if a PySide6/Qt wrapper still backs a live C++ QObject."""
    if obj is None:
        return False
    try:
        from shiboken6 import isValid
        return bool(isValid(obj))
    except Exception:
        return True


def _is_thread_running(worker) -> bool:
    """Safe QThread.isRunning() check ignoring unconfigured MagicMock auto-attributes."""
    if worker is None:
        return False
    try:
        return worker.isRunning() is True
    except Exception:
        return False


def _bump_analysis_launch_gen(win) -> int:
    cur = getattr(win, "_analysis_launch_gen", 0)
    if not isinstance(cur, int) or isinstance(cur, bool):
        cur = 0
    nxt = cur + 1
    try:
        win._analysis_launch_gen = nxt
    except Exception:
        pass
    return nxt


def _get_analysis_launch_gen(win) -> int:
    cur = getattr(win, "_analysis_launch_gen", 0)
    return cur if (isinstance(cur, int) and not isinstance(cur, bool)) else 0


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

def _parse_clamped_float(
    raw_text,
    default_val: float,
    min_val: float,
    max_val: float,
) -> float:
    """Parse a float accepting comma or dot decimals; clamp and reject NaN/inf."""
    try:
        s = str(raw_text).strip().replace(",", ".")
        if not s:
            return float(default_val)
        val = float(s)
    except (TypeError, ValueError):
        return float(default_val)
    if not math.isfinite(val):
        return float(default_val)
    return max(float(min_val), min(float(max_val), val))


def parse_fast_silence_params(
    thresh_text,
    pad_text,
    min_dur_text,
    default_thresh: float = -42.0,
    default_pad: float = 0.1,
    default_min_dur: float = 0.2,
) -> tuple[float, float, float]:
    """
    Parse and safely clamp Fast Silence parameters:
    - threshold_db in [-90.0, 0.0]
    - padding_s in [0.0, 2.0]
    - silence_min_dur in [0.05, 10.0]
    Accepts both comma and dot decimal separators and falls back on invalid/NaN/inf input.
    """
    # INVARIANT (Point 11): Clamp Fast Silence numeric inputs to safe bounds and reject NaN/inf.
    thresh_val = _parse_clamped_float(thresh_text, default_thresh, -90.0, 0.0)
    pad_val = _parse_clamped_float(pad_text, default_pad, 0.0, 2.0)
    min_dur_val = _parse_clamped_float(min_dur_text, default_min_dur, 0.05, 10.0)
    return thresh_val, pad_val, min_dur_val


def parse_track_names_to_indices(
    track_names,
    cached_audio_tracks=None,
) -> tuple[list[int], list[str]]:
    """
    Convert track labels (e.g. 'A1', 'Audio 2', 'A3: Mic', or custom track names)
    to sorted unique 1-based integer indices plus any still-unresolved label strings.
    """
    if not track_names:
        return [], []

    indices: list[int] = []
    unresolved_initial: list[str] = []
    for name in track_names:
        name_str = str(name)
        m = re.search(r'(?:A|Audio\s*)(\d+)', name_str, re.IGNORECASE)
        if m:
            indices.append(int(m.group(1)))
        else:
            unresolved_initial.append(name_str)

    still_unresolved: list[str] = []
    a_tracks = list(cached_audio_tracks or [])
    for name_str in unresolved_initial:
        matched = False
        for idx, tname in a_tracks:
            if name_str in (tname, f"A{idx}", f"Audio {idx}"):
                indices.append(int(idx))
                matched = True
                break
        if not matched:
            m_any = re.search(r'\d+', name_str)
            if m_any:
                indices.append(int(m_any.group(0)))
            else:
                still_unresolved.append(name_str)

    return sorted(set(indices)), still_unresolved


def order_timelines_active_first(timelines, current_tl_name: str = "") -> list[str]:
    """Return deduplicated timeline names with current_tl_name placed first if present."""
    deduped: list[str] = []
    seen: set[str] = set()
    for t in (timelines or []):
        if t and t not in seen:
            seen.add(t)
            deduped.append(t)
    if current_tl_name and current_tl_name in seen:
        return [current_tl_name] + [t for t in deduped if t != current_tl_name]
    return deduped


def validate_welcome_source(
    is_file_source: bool,
    source_files,
    is_resolve_connected: bool,
    selected_tl_name: str,
    valid_timelines,
    no_tl_label: str,
    select_label: str = "Select...",
    is_supported_fn=None,
    is_file_fn=None,
) -> tuple[bool, str]:
    """
    Validate the Welcome screen source before leaving Page 0.
    Returns (True, "") when valid, or (False, error_i18n_key) on failure.
    """
    # INVARIANT (Point 11): Validate source strictly BEFORE switching to processing Page 1.
    if is_file_source:
        files = list(source_files or [])
        if not files:
            return False, "msg_file_not_selected"
        check_exists = is_file_fn if is_file_fn is not None else os.path.isfile
        for sf in files:
            if not check_exists(sf):
                return False, "msg_unsupported_file_format"
            if is_supported_fn is not None and not is_supported_fn(sf):
                return False, "msg_unsupported_file_format"
        return True, ""

    if not is_resolve_connected:
        return False, "msg_resolve_not_connected"

    tl_name = str(selected_tl_name or "")
    invalid_labels = {no_tl_label, select_label, "Select..."}
    valid_list = list(valid_timelines or [])
    if not tl_name or tl_name in invalid_labels or (valid_list and tl_name not in valid_list):
        return False, "msg_no_timelines_detected"
    return True, ""


def compute_track_linking_enabled(
    is_file_source: bool,
    is_free_21_1: bool,
    assembly_method: str,
    force_xml_pref: bool,
    default_force_xml: bool = True,
) -> bool:
    """
    Determine whether clip linking toggles are enabled.
    INVARIANT (Point 11 / S5): Clip linking is enabled in File Mode, always on
    DaVinci Resolve Free 21.1+ (even if saved preference says DRT), when
    assembly_method == 'xml', or when assembly_method != 'drt' and force_xml_pref is True.
    """
    if is_file_source or is_free_21_1:
        return True
    method = str(assembly_method or "").strip().lower()
    if method == "xml":
        return True
    if method == "drt":
        return False
    return bool(default_force_xml if force_xml_pref is None else force_xml_pref)


# ---------------------------------------------------------------------------
# WelcomeController
# ---------------------------------------------------------------------------

class WelcomeController:
    """Controller attached to BadWordsGUI for Welcome / Resolve / Fast Silence logic."""

    def __init__(self, win):
        self.win = win

    def _update_source_headers(self):
        win = self.win
        for attr in ("header_source_0", "header_source_1"):
            hdr = getattr(win, attr, None)
            if hdr is not None and _is_valid_qobj(hdr):
                hdr.update_status()
        wp = getattr(win, "welcome_page", None)
        if wp is not None and _is_valid_qobj(wp) and hasattr(wp, "refresh_hub_resolve_status"):
            wp.refresh_hub_resolve_status()

    def _ensure_resolve_source_area_mode(self):
        win = self.win
        rh = getattr(getattr(win, "engine", None), "resolve_handler", None)
        if rh and rh.is_connected() and getattr(win, "current_source_type", "file") == "resolve":
            for attr in ("source_area_0", "source_area_1"):
                sa = getattr(win, attr, None)
                if sa is not None and _is_valid_qobj(sa):
                    sa.set_mode("resolve")

    def refresh_davinci_connection(self):
        """Attempts to reconnect to DaVinci Resolve asynchronously and update headers/combos."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        if getattr(win, "_refreshing_connection", False):
            return
        existing_worker = getattr(win, "_ref_worker", None)
        if existing_worker is not None and _is_valid_qobj(existing_worker) and existing_worker.isRunning():
            return
        win._refreshing_connection = True

        for attr in ("btn_ref_source_0", "btn_ref_source_1"):
            btn = getattr(win, attr, None)
            if btn is not None and _is_valid_qobj(btn):
                btn.setEnabled(False)

        class _RefWorker(QThread):
            def __init__(self, engine):
                super().__init__()
                self._engine = engine

            def run(self):
                if self.isInterruptionRequested():
                    return
                try:
                    rh = getattr(self._engine, "resolve_handler", None)
                    if rh:
                        rh.refresh_context(silent=True)
                except Exception:
                    pass

        win._ref_worker = _RefWorker(win.engine)

        def _on_done():
            win._refreshing_connection = False
            if getattr(win, "_is_closing", False):
                return
            for attr in ("btn_ref_source_0", "btn_ref_source_1"):
                btn = getattr(win, attr, None)
                if btn is not None and _is_valid_qobj(btn):
                    btn.setEnabled(True)
            # INVARIANT (Point 11 / H1): Pass should_refresh=False so _TimelineWorker does not double-ping Resolve.
            win._populate_timeline_track_combos(should_refresh=False)
            self._update_source_headers()
            self._ensure_resolve_source_area_mode()

        win._ref_worker.finished.connect(_on_done)
        win._ref_worker.start()

    def populate_timeline_track_combos(self, *_args, should_refresh: bool = None):
        """
        Queries Resolve for all timelines asynchronously and populates both timeline
        dropdowns (combo_tl_0 / combo_tl_1) without blocking the GUI thread.
        """
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        skip_startup = bool(getattr(win, "_startup_skip_resolve_refresh", False))
        win._startup_skip_resolve_refresh = False
        refresh_resolve = (not skip_startup) if should_refresh is None else bool(should_refresh)

        # INVARIANT (Point 11): Never spawn _timeline_worker or touch Resolve in File Mode.
        if getattr(win, "current_source_type", "resolve") == "file":
            return

        existing_tw = getattr(win, "_timeline_worker", None)
        if existing_tw is not None and _is_valid_qobj(existing_tw) and existing_tw.isRunning():
            return

        for attr in ("btn_ref_tl0", "btn_ref_tl1"):
            btn = getattr(win, attr, None)
            if btn is not None and _is_valid_qobj(btn):
                btn.setEnabled(False)

        combo_tl_0 = getattr(win, "combo_tl_0", None)
        preferred_tl = ""
        if combo_tl_0 is not None and _is_valid_qobj(combo_tl_0) and hasattr(combo_tl_0, "text"):
            try:
                raw_pref = combo_tl_0.text()
                preferred_tl = raw_pref if isinstance(raw_pref, str) else ""
            except Exception:
                preferred_tl = ""

        class _TimelineWorker(QThread):
            data_ready = Signal(list, str, dict)

            def __init__(self, engine, do_refresh: bool = True, pref_tl: str = ""):
                super().__init__()
                self._engine = engine
                self._should_refresh = bool(do_refresh)
                self._preferred_tl = str(pref_tl or "")

            def run(self):
                try:
                    if self.isInterruptionRequested():
                        return
                    rh = getattr(self._engine, "resolve_handler", None)
                    os_doc = getattr(self._engine, "os_doc", None)
                    if not rh:
                        self.data_ready.emit([], "", {})
                        return

                    if os_doc and hasattr(os_doc, "get_resolve_installation_info"):
                        if not os_doc.get_resolve_installation_info().get("installed", False):
                            self.data_ready.emit([], "", {})
                            return

                    refreshed_now = False
                    if self._should_refresh or not getattr(rh, "_initial_connect_done", False):
                        rh.refresh_context(silent=True)
                        refreshed_now = True

                    if self.isInterruptionRequested():
                        return

                    if not rh.is_connected():
                        self.data_ready.emit([], "", {})
                        return

                    if getattr(rh, "backend", None) == "bridge" and (refreshed_now or not self._should_refresh):
                        tls = list(getattr(rh, "bridge_timelines", None) or [])
                        cur_tl = str(getattr(rh, "bridge_timeline_name", "") or "")
                    else:
                        tls = rh.get_all_timelines() or []
                        cur_tl = rh.get_current_timeline_name() or ""

                    tracks_map = {}
                    if tls and not self.isInterruptionRequested():
                        ordered = order_timelines_active_first(tls, cur_tl)
                        target_tl = (
                            self._preferred_tl
                            if (self._preferred_tl and self._preferred_tl in ordered)
                            else ordered[0]
                        )
                        tracks_map[target_tl] = rh.get_audio_tracks(target_tl) or []

                    if not self.isInterruptionRequested():
                        self.data_ready.emit(tls, cur_tl, tracks_map)
                except Exception:
                    if not self.isInterruptionRequested():
                        self.data_ready.emit([], "", {})

        win._timeline_worker = _TimelineWorker(
            win.engine, do_refresh=refresh_resolve, pref_tl=preferred_tl
        )

        def _on_timelines_ready(timelines, current_tl_name, tracks_map):
            if getattr(win, "_is_closing", False):
                return
            try:
                no_tl_label = win.txt("msg_no_timelines_detected")

                if not timelines:
                    for combo_attr in ("combo_tl_0", "combo_tl_1"):
                        combo = getattr(win, combo_attr, None)
                        if combo is not None and _is_valid_qobj(combo):
                            combo.options_list = [no_tl_label]
                            combo.setText(no_tl_label)
                    no_tr_label = win.txt("msg_no_audio_tracks_detected")
                    for tr_attr in ("combo_tr_0", "combo_tr_1"):
                        track_combo = getattr(win, tr_attr, None)
                        if track_combo is not None and _is_valid_qobj(track_combo):
                            track_combo.options_list = []
                            track_combo.selected_items = set()
                            track_combo.setText(no_tr_label)
                    self._update_source_headers()
                    return

                ordered_timelines = order_timelines_active_first(timelines, current_tl_name)

                for combo_attr in ("combo_tl_0", "combo_tl_1"):
                    combo = getattr(win, combo_attr, None)
                    if combo is None or not _is_valid_qobj(combo):
                        continue
                    current_sel = combo.text() if hasattr(combo, "text") else ""
                    combo.options_list = list(ordered_timelines)
                    display = current_sel if (current_sel and current_sel in ordered_timelines) else ordered_timelines[0]
                    combo.blockSignals(True)
                    combo.setText(display)
                    combo.blockSignals(False)

                c_tl0 = getattr(win, "combo_tl_0", None)
                init_tl = (
                    c_tl0.text()
                    if (c_tl0 is not None and _is_valid_qobj(c_tl0) and c_tl0.text() in ordered_timelines)
                    else ordered_timelines[0]
                )
                c_tr0 = getattr(win, "combo_tr_0", None)
                c_tr1 = getattr(win, "combo_tr_1", None)

                # INVARIANT (Point 11): Never call rh.get_audio_tracks synchronously on the GUI thread.
                if init_tl in tracks_map:
                    init_tracks = tracks_map[init_tl]
                    if c_tr0 is not None and _is_valid_qobj(c_tr0):
                        self.apply_audio_tracks_to_combo(init_tl, init_tracks, c_tr0)
                    if c_tr1 is not None and _is_valid_qobj(c_tr1):
                        self.apply_audio_tracks_to_combo(init_tl, init_tracks, c_tr1)
                elif c_tr0 is not None and _is_valid_qobj(c_tr0):
                    self.on_timeline_selected(init_tl, c_tr0, None)

                self._update_source_headers()
                self._ensure_resolve_source_area_mode()
            except Exception as e:
                from osdoc import log_error
                log_error(f"_populate_timeline_track_combos ready error: {e}")

        def _on_worker_finished():
            if getattr(win, "_is_closing", False):
                return
            for attr in ("btn_ref_tl0", "btn_ref_tl1"):
                btn = getattr(win, attr, None)
                if btn is not None and _is_valid_qobj(btn):
                    btn.setEnabled(True)

        win._timeline_worker.data_ready.connect(_on_timelines_ready)
        win._timeline_worker.finished.connect(_on_worker_finished)
        win._timeline_worker.start()

    def apply_audio_tracks_to_combo(self, tl_name, tracks, track_combo):
        if track_combo is None or not _is_valid_qobj(track_combo):
            return
        no_track_label = self.win.txt("msg_no_audio_tracks_detected")
        if not tracks:
            track_combo.options_list = []
            track_combo.selected_items = set()
            track_combo.setText(no_track_label)
        else:
            track_combo.options_list = list(tracks)
            track_combo.selected_items = set(tracks)
            track_combo.setText(self.win.txt("txt_all_tracks"))

    def on_timeline_selected(self, tl_name, track_combo, mirror_tl_combo=None):
        """
        Updates track_combo with audio tracks for tl_name asynchronously and mirrors
        the selection to mirror_tl_combo using blockSignals (never disconnect()).
        """
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        try:
            if tl_name == win.txt("msg_no_timelines_detected"):
                return

            rh = win.engine.resolve_handler
            cached_tracks = getattr(rh, "_tracks_cache", {}).get(tl_name)
            other_track_combo = (
                getattr(win, "combo_tr_1", None)
                if track_combo is getattr(win, "combo_tr_0", None)
                else getattr(win, "combo_tr_0", None)
            )

            if cached_tracks:
                self.apply_audio_tracks_to_combo(tl_name, cached_tracks, track_combo)
                if other_track_combo is not None and _is_valid_qobj(other_track_combo):
                    self.apply_audio_tracks_to_combo(tl_name, cached_tracks, other_track_combo)
            else:
                prev_tw = getattr(win, "_track_worker", None)
                if prev_tw is not None:
                    win._retire_background_worker(prev_tw)
                    win._track_worker = None

                class _TrackWorker(QThread):
                    done = Signal(str, list)

                    def __init__(self, handler, name):
                        super().__init__()
                        self.h = handler
                        self.name = name

                    def run(self):
                        if self.isInterruptionRequested():
                            return
                        try:
                            res = self.h.get_audio_tracks(self.name) or []
                            if not self.isInterruptionRequested():
                                self.done.emit(self.name, res)
                        except Exception:
                            if not self.isInterruptionRequested():
                                self.done.emit(self.name, [])

                win._track_worker = _TrackWorker(rh, tl_name)

                def _on_track_done(name, tr):
                    if getattr(win, "_is_closing", False):
                        return
                    if track_combo is not None and _is_valid_qobj(track_combo):
                        self.apply_audio_tracks_to_combo(name, tr, track_combo)
                    if other_track_combo is not None and _is_valid_qobj(other_track_combo):
                        self.apply_audio_tracks_to_combo(name, tr, other_track_combo)

                win._track_worker.done.connect(_on_track_done)
                win._track_worker.start()

            # INVARIANT (Point 11): Mirror via blockSignals so external valueChanged listeners are preserved.
            if mirror_tl_combo is not None and _is_valid_qobj(mirror_tl_combo):
                if tl_name in getattr(mirror_tl_combo, "options_list", []) and mirror_tl_combo.text() != tl_name:
                    prev_blocked = mirror_tl_combo.blockSignals(True)
                    try:
                        mirror_tl_combo.setText(tl_name)
                    finally:
                        mirror_tl_combo.blockSignals(prev_blocked)
        except Exception as e:
            from osdoc import log_error
            log_error(f"_on_timeline_selected error: {e}")

    def track_names_to_indices(self, tl_name, track_names, allow_resolve_rpc: bool = True) -> list[int]:
        """Converts track labels to sorted unique 1-based integer indices."""
        if not track_names:
            return []
        try:
            indices, unresolved = parse_track_names_to_indices(track_names)
            if unresolved:
                rh = getattr(self.win.engine, "resolve_handler", None)
                a_tracks = []
                if rh is not None:
                    cached = getattr(rh, "_cached_timeline_tracks", None)
                    if isinstance(cached, dict) and tl_name in cached:
                        a_tracks = cached[tl_name][0] or []
                    elif allow_resolve_rpc:
                        a_tracks, _ = rh.get_timeline_tracks(tl_name)
                if a_tracks:
                    indices, _ = parse_track_names_to_indices(track_names, cached_audio_tracks=a_tracks)
            return indices
        except Exception as e:
            from osdoc import log_error
            log_error(f"_track_names_to_indices error: {e}")
            return []

    def on_more_accurate_toggled(self, checked: bool):
        win = self.win
        win.engine.save_preferences({"ai_more_accurate": checked})
        script_container = getattr(win, "script_container", None)
        if script_container is None or not _is_valid_qobj(script_container):
            return

        if checked:
            win._sync_script_edit_height(animated=False)
            script_container.setVisible(True)

        btn_wrapper = getattr(win, "btn_import_wrapper", None)
        has_btn = btn_wrapper is not None and _is_valid_qobj(btn_wrapper)
        start_btn_w = 0
        end_btn_w = 0
        if has_btn:
            btn_wrapper.setMaximumWidth(16777215)
            btn_full_w = btn_wrapper.sizeHint().width()
            start_btn_w = btn_wrapper.width() if btn_wrapper.isVisible() else 0
            end_btn_w = btn_full_w if checked else 0
            if checked:
                btn_wrapper.setMaximumWidth(start_btn_w)
                btn_wrapper.setVisible(True)

        prev_anim = getattr(win, "_script_anim", None)
        if prev_anim is not None and _is_valid_qobj(prev_anim) and prev_anim.state() == QVariantAnimation.Running:
            prev_anim.stop()

        anim = QVariantAnimation(win)
        anim.setDuration(440)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.InOutCubic)
        win._script_anim = anim

        import config
        start_w = script_container.width()
        pad = config.S(10)
        end_w = (config.S(16) + config.S(325) + pad) if checked else 0
        w_settings = config.S(325) + 2 * pad

        def _on_step(v):
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(script_container):
                return
            cur_script_w = int(start_w + (end_w - start_w) * v)
            script_container.setFixedWidth(cur_script_w)
            slider_w = getattr(win, "slider_widget", None)
            if slider_w is not None and _is_valid_qobj(slider_w):
                slider_w.setFixedWidth(w_settings + cur_script_w)
            if has_btn and _is_valid_qobj(btn_wrapper):
                btn_wrapper.setMaximumWidth(int(start_btn_w + (end_btn_w - start_btn_w) * v))

        def _on_finish():
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(script_container):
                return
            script_container.setFixedWidth(end_w)
            slider_w = getattr(win, "slider_widget", None)
            if slider_w is not None and _is_valid_qobj(slider_w):
                slider_w.setFixedWidth(w_settings + end_w)
            if checked:
                win._sync_script_edit_height(animated=False)
            else:
                script_container.setVisible(False)
            if has_btn and _is_valid_qobj(btn_wrapper):
                if not checked:
                    btn_wrapper.setVisible(False)
                btn_wrapper.setMaximumWidth(16777215)

        anim.valueChanged.connect(_on_step)
        anim.finished.connect(_on_finish)
        anim.start()

    def on_fast_silence(self):
        """Fast Silence Cut: validates source, paints Page 1 immediately, then launches worker async."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        if _is_thread_running(getattr(win, "_analysis_worker", None)):
            return
        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        AnalysisWorker = _resolve_main_window_symbol(
            "AnalysisWorker",
            lambda: __import__("handlers.analysis_worker", fromlist=["AnalysisWorker"]).AnalysisWorker,
        )
        SidebarButton = _resolve_main_window_symbol(
            "SidebarButton",
            lambda: __import__("gui.widgets.buttons", fromlist=["SidebarButton"]).SidebarButton,
        )
        from gui.widgets.file_drop_zone import FileDropZone

        is_file_source = getattr(win, "current_source_type", "resolve") == "file"
        source_file_path = None
        source_files = []
        selected_tl_name = ""

        if is_file_source:
            dz1 = getattr(win, "drop_zone_1", None)
            if dz1 is not None and _is_valid_qobj(dz1):
                source_files = dz1.get_files()
                source_file_path = dz1.get_file()
            ok, err_key = validate_welcome_source(
                is_file_source=True,
                source_files=source_files,
                is_resolve_connected=False,
                selected_tl_name="",
                valid_timelines=[],
                no_tl_label=win.txt("msg_no_timelines_detected"),
                is_supported_fn=FileDropZone.is_supported_file,
                is_file_fn=os.path.isfile,
            )
            if not ok:
                if dz1 is not None and _is_valid_qobj(dz1):
                    dz1.shake()
                dlg = CustomMsgBox(win, "BadWords", win.txt(err_key), win.txt("btn_ok"))
                dlg.exec()
                return
        else:
            rh = getattr(win.engine, "resolve_handler", None)
            selected_tl = getattr(win, "combo_tl_1", None)
            selected_tl_name = selected_tl.text() if (selected_tl is not None and _is_valid_qobj(selected_tl)) else ""
            valid_tls = getattr(selected_tl, "options_list", []) if selected_tl is not None else []
            ok, err_key = validate_welcome_source(
                is_file_source=False,
                source_files=[],
                is_resolve_connected=bool(rh and rh.is_connected()),
                selected_tl_name=selected_tl_name,
                valid_timelines=valid_tls,
                no_tl_label=win.txt("msg_no_timelines_detected"),
                select_label=win.txt("txt_select", "Select..."),
            )
            if not ok:
                dlg = CustomMsgBox(win, "BadWords", win.txt(err_key), win.txt("btn_ok"))
                dlg.exec()
                return

        raw_thresh = win.input_fs_thresh.text() if hasattr(win, "input_fs_thresh") else ""
        raw_pad = win.input_fs_pad.text() if hasattr(win, "input_fs_pad") else ""
        raw_min_dur = win.input_fs_min_dur.text() if hasattr(win, "input_fs_min_dur") else ""
        thresh_val, pad_val, min_dur_val = parse_fast_silence_params(
            raw_thresh,
            raw_pad,
            raw_min_dur,
            default_thresh=-42.0,
            default_pad=0.1,
            default_min_dur=0.2,
        )

        # INVARIANT (Point 11 / HF-13): Paint processing Page 1 immediately BEFORE saving prefs or spawning workers.
        win._pre_analysis_panels_state = (
            getattr(win, "_panel_left", None) is not None and win._panel_left.isVisible(),
            getattr(win, "_panel_right", None) is not None and win._panel_right.isVisible(),
        )
        if hasattr(win, "_panel_left"):
            win._panel_left.hide()
        if hasattr(win, "_panel_right"):
            win._panel_right.hide()
        for btn in win.findChildren(SidebarButton):
            btn.set_active(False)

        win.go_to_page(1)
        if hasattr(win, "bar_processing"):
            win.bar_processing.set_value(-1)
        if hasattr(win, "lbl_processing_status"):
            win.lbl_processing_status.setText(win.txt("txt_initializing_fast_silence"))
        if hasattr(win, "btn_cancel_analysis"):
            win.btn_cancel_analysis.setText(win.txt("btn_cancel", "Cancel"))
            win.btn_cancel_analysis.show()
        launch_gen = _bump_analysis_launch_gen(win)
        win.repaint()

        def _launch_fast_silence_async():
            if getattr(win, "_is_closing", False) or not _is_valid_qobj(win):
                return
            if _get_analysis_launch_gen(win) != launch_gen:
                return
            _p = win.engine.load_preferences() or {}
            fs_auto_on = (
                bool(win.tgl_fs_auto_thresh.isChecked())
                if hasattr(win, "tgl_fs_auto_thresh")
                else bool(_p.get("silence_auto_threshold", True))
            )
            _p["silence_auto_threshold"] = fs_auto_on
            _p["silence_threshold_db"] = thresh_val
            _p["ui_spin_pad"] = pad_val
            _p["silence_min_dur"] = min_dur_val
            win.engine.save_preferences(_p)

            win._reset_session_media_state(clear_clips_info=True, clear_bws_extras=True, clear_undo=True)

            selected_tracks_combo = getattr(win, "combo_tr_1", None)
            selected_track_names = list(selected_tracks_combo.selected_items) if selected_tracks_combo else []
            track_indices = [] if is_file_source else self.track_names_to_indices(
                selected_tl_name, selected_track_names, allow_resolve_rpc=False
            )

            curr_tl_name = selected_tl_name
            if not curr_tl_name and not is_file_source:
                rh_cur = getattr(win.engine, "resolve_handler", None)
                if rh_cur:
                    curr_tl_name = rh_cur.get_current_timeline_name()

            win._transcription_source = {
                "source_type": "file" if is_file_source else "resolve",
                "source_file": source_file_path,
                "source_files": source_files if is_file_source else None,
                "timeline_name": curr_tl_name,
                "track_indices": track_indices,
                "track_names": selected_track_names,
                "assembly_track_config": {"audio_mode": "all", "video_mode": "all"},
            }

            dz1_cur = getattr(win, "drop_zone_1", None)
            audio_stream_sel = (
                dz1_cur.get_audio_stream_selection()
                if is_file_source and dz1_cur is not None and hasattr(dz1_cur, "get_audio_stream_selection")
                else {}
            )

            settings = {
                "threshold_db": thresh_val,
                "padding_s": pad_val,
                "silence_min_dur": min_dur_val,
                "silence_auto_threshold": fs_auto_on,
                "silence_vad_guard": bool(_p.get("silence_vad_guard", True)),
                "timeline_name": selected_tl_name or None,
                "track_indices": track_indices or None,
                "_unresolved_track_names": (
                    selected_track_names
                    if (not is_file_source and selected_track_names and not track_indices)
                    else None
                ),
                "source_file": source_file_path,
                "source_files": source_files if is_file_source else None,
                "audio_stream_selection": audio_stream_sel if is_file_source else None,
            }
            win._fs_settings = settings

            prev_aw = getattr(win, "_analysis_worker", None)
            if prev_aw is not None:
                if hasattr(win, "_retire_background_worker"):
                    win._retire_background_worker(prev_aw)
                win._analysis_worker = None

            reset_fn = getattr(win.engine, "reset_analysis_cancel", None)
            if callable(reset_fn):
                reset_fn()
            aw = AnalysisWorker(win.engine, "run_fast_silence_pipeline", settings)
            win._analysis_worker = aw
            # INVARIANT (Point 10C): Guard Qt.QueuedConnection emissions by worker identity
            # so signals posted right before cancel/retire never run after _analysis_worker changes.
            aw.progress.connect(
                lambda v, w=aw: win._on_analysis_progress(v)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.status.connect(
                lambda s, w=aw: win._on_analysis_status(s)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.finished_ok.connect(
                lambda wd, sd, w=aw: win._on_fs_finished(wd, sd)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.error.connect(
                lambda err, w=aw: win._on_analysis_error(err)
                if w is getattr(win, "_analysis_worker", None) and not getattr(win, "_is_closing", False)
                else None
            )
            aw.start(QThread.Priority.LowPriority)

            win._start_async_clips_layout_and_proxy(
                is_file_source, list(source_files or []), selected_tl_name, list(track_indices or [])
            )

        QTimer.singleShot(0, _launch_fast_silence_async)

    def on_fs_finished(self, words_data, segments_data):
        """Called when run_fast_silence_pipeline completes; syncs Editor silence panel state."""
        win = self.win
        if getattr(win, "_is_closing", False):
            return
        CustomMsgBox = _resolve_main_window_symbol(
            "CustomMsgBox",
            lambda: __import__("gui.dialogs.msgbox", fromlist=["CustomMsgBox"]).CustomMsgBox,
        )
        SidebarButton = _resolve_main_window_symbol(
            "SidebarButton",
            lambda: __import__("gui.widgets.buttons", fromlist=["SidebarButton"]).SidebarButton,
        )

        if not words_data:
            lc = getattr(win, "lifecycle_ctrl", None)
            if lc is not None and hasattr(lc, "release_completed_worker"):
                lc.release_completed_worker("_analysis_worker")
            else:
                aw = getattr(win, "_analysis_worker", None)
                if aw is not None and _is_thread_running(aw) and hasattr(win, "_retire_background_worker"):
                    win._retire_background_worker(aw)
                win._analysis_worker = None
            if hasattr(win, "_stop_processing_hints"):
                win._stop_processing_hints()
            for _w_attr in ("_proxy_worker", "_resolve_proxy_worker", "_clips_probe_worker"):
                _w = getattr(win, _w_attr, None)
                if _w is not None:
                    if hasattr(win, "_retire_background_worker"):
                        win._retire_background_worker(_w)
                    setattr(win, _w_attr, None)
            if hasattr(win, "btn_cancel_analysis") and _is_valid_qobj(win.btn_cancel_analysis):
                win.btn_cancel_analysis.hide()
            if hasattr(win, "bar_processing") and _is_valid_qobj(win.bar_processing):
                win.bar_processing.set_value(0)
            dlg = CustomMsgBox(win, win.txt("msg_fast_silence"), win.txt("msg_no_silence_segments_detec"), win.txt("btn_ok"))
            dlg.exec()
            win.go_to_page(0)
            if hasattr(win, "_pre_analysis_panels_state"):
                l_vis, r_vis = win._pre_analysis_panels_state
                if hasattr(win, "_panel_left") and l_vis:
                    win._panel_left.show()
                if hasattr(win, "_panel_right") and r_vis:
                    win._panel_right.show()
            if hasattr(win, "welcome_stack"):
                win.welcome_stack.setCurrentIndex(1)
            return

        info_text = win.txt("msg_silence_detection_mode_active") if hasattr(win, "txt") else "[Silence Detection Mode: Review & Adjust Cuts]"
        if words_data and len(words_data) > 0 and words_data[0].get("text") == "[FAST_SILENCE_TRACK]":
            words_data[0]["text"] = info_text

        # Sync Editor Silence Panel spinboxes & toggles with the Fast Silence parameters used
        fs_settings = getattr(win, "_fs_settings", None) or {}
        if "threshold_db" in fs_settings and hasattr(win, "spin_thresh") and _is_valid_qobj(win.spin_thresh):
            win.spin_thresh.blockSignals(True)
            win.spin_thresh.setText(f"{float(fs_settings['threshold_db']):.1f}")
            win.spin_thresh.blockSignals(False)
        if "padding_s" in fs_settings and hasattr(win, "spin_pad") and _is_valid_qobj(win.spin_pad):
            win.spin_pad.blockSignals(True)
            win.spin_pad.setText(str(fs_settings["padding_s"]))
            win.spin_pad.blockSignals(False)
        if "silence_min_dur" in fs_settings:
            for min_attr in ("spin_silence_min_dur", "spin_min_dur"):
                spin_min = getattr(win, min_attr, None)
                if spin_min is not None and _is_valid_qobj(spin_min):
                    spin_min.blockSignals(True)
                    spin_min.setText(str(fs_settings["silence_min_dur"]))
                    spin_min.blockSignals(False)
        if "silence_auto_threshold" in fs_settings and hasattr(win, "tgl_silence_auto_thresh") and _is_valid_qobj(win.tgl_silence_auto_thresh):
            auto_on = bool(fs_settings["silence_auto_threshold"])
            win.tgl_silence_auto_thresh.blockSignals(True)
            win.tgl_silence_auto_thresh.setChecked(auto_on, animated=False)
            win.tgl_silence_auto_thresh.blockSignals(False)
            if hasattr(win, "_update_silence_auto_thresh_ui"):
                win._update_silence_auto_thresh_ui(auto_on)

        # Synchronize initial silence cut / mark toggles without firing redundant pre-finish signals.
        fs_cut = getattr(win, "tgl_fs_cut", None)
        fs_mark = getattr(win, "tgl_fs_mark", None)
        if hasattr(win, "tgl_silence_cut") and _is_valid_qobj(win.tgl_silence_cut) and fs_cut is not None and _is_valid_qobj(fs_cut):
            prev_b = win.tgl_silence_cut.blockSignals(True)
            try:
                win.tgl_silence_cut.setChecked(fs_cut.isChecked(), animated=False)
            finally:
                win.tgl_silence_cut.blockSignals(prev_b)
        if hasattr(win, "tgl_silence_mark") and _is_valid_qobj(win.tgl_silence_mark) and fs_mark is not None and _is_valid_qobj(fs_mark):
            prev_b = win.tgl_silence_mark.blockSignals(True)
            try:
                win.tgl_silence_mark.setChecked(fs_mark.isChecked(), animated=False)
            finally:
                win.tgl_silence_mark.blockSignals(prev_b)
        if hasattr(win, "_update_silence_container_state"):
            win._update_silence_container_state(animate=False)

        mgr = getattr(win, "autosave_manager", None)
        if mgr is not None and hasattr(mgr, "begin_new_project"):
            mgr.begin_new_project()
            win._skip_next_begin_new_project = True
        win._analysis_autosave_reason = "fast_silence_finished"
        win._next_analysis_is_fast_silence = True
        try:
            win._on_analysis_finished(words_data, segments_data)
        finally:
            win._next_analysis_is_fast_silence = False
            win._skip_next_begin_new_project = False
            win._analysis_autosave_reason = None

        for widget in win.findChildren(SidebarButton):
            if getattr(widget, "activity_id", None) == "silence":
                if not widget.is_active:
                    win._toggle_activity("silence")
                break
