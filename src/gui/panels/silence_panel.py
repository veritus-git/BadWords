#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: silence_panel.py
ROLE: GUI Activity Panel
DESCRIPTION:
Sidebar activity panel for audio silence detection live editing parameters,
real-time interactive sliders, animated fade states, and assemble toggles.
"""

from PySide6.QtCore import Qt, QObject, QTimer, QVariantAnimation, QEasingCurve
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QFrame, QGraphicsOpacityEffect
)
import config
from gui.widgets.labels import QLabel
from gui.widgets.buttons import QPushButton, ToggleSwitch, ReloadButton
from gui.widgets.sliders import JumpSlider
from .script_panel import wrap_activity_panel, create_panel_header


class _SilencePanelWidget(QWidget):
    """QWidget for the Silence panel that resyncs container dimming on showEvent."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._on_show_sync = None

    def showEvent(self, event):
        super().showEvent(event)
        cb = getattr(self, "_on_show_sync", None)
        if cb is not None:
            cb()


def _is_qt_valid(obj) -> bool:
    """Return True if a PySide6 wrapper still backs a live C++ QObject."""
    if obj is None:
        return False
    try:
        from shiboken6 import isValid
        return bool(isValid(obj))
    except Exception:
        return True


def _stop_and_dispose_timer(tmr) -> None:
    if not _is_qt_valid(tmr):
        return
    try:
        tmr.stop()
        tmr.deleteLater()
    except RuntimeError:
        pass
    except Exception:
        pass


def build_silence_panel(win) -> QFrame:
    """Build the Silence Detection activity panel and bind widgets to main window."""
    # INVARIANT (Point 14): On UI rebuild (e.g. DPI/scale change), flush pending slider
    # preferences and dispose previous timers BEFORE reloading preferences so user edits
    # are never lost and old timers never leak or fire on deleted widgets.
    prev_flush = getattr(win, "_flush_pending_silence_prefs", None)
    if callable(prev_flush):
        try:
            prev_flush()
        except Exception:
            pass
    for _t_attr in ("_silence_pref_save_timer", "_silence_preview_timer"):
        _stop_and_dispose_timer(getattr(win, _t_attr, None))
        setattr(win, _t_attr, None)

    p_silence = _SilencePanelWidget()
    l_silence = QVBoxLayout(p_silence)
    l_silence.setContentsMargins(config.S(15), config.S(15), config.S(15), config.S(15))
    l_silence.setSpacing(config.S(8))

    header = create_panel_header(
        win,
        "panel_silence_title",
        "panel_silence_desc",
        "Silence Detection",
        "Configure silence thresholds, minimum pause durations, and padding for cutting or marking quiet sections."
    )
    l_silence.addWidget(header)
    
    _sil_input_style = f"""
        QLineEdit {{ background: #1e1e1e; color: #d4d4d4; border: 1px solid #3a3a3a;
        border-radius: {config.S(3)}px; padding: {config.S(2)}px {config.S(6)}px; outline: none;
        font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; }}
        QLineEdit:focus {{ border: 1px solid #1a7a3e; outline: none; }}
    """

    def _create_separator():
        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet("background-color: #383838; margin: 0px; border: none;")
        return div

    _sil_prefs = win.engine.load_preferences() or {}

    _init_sil_cut = bool(_sil_prefs.get('ui_tgl_silence_cut', _sil_prefs.get('silence_cut', False)))
    _init_sil_mark = bool(_sil_prefs.get('ui_tgl_silence_mark', _sil_prefs.get('silence_mark', False)))
    if _init_sil_cut and _init_sil_mark:
        _init_sil_mark = False

    # -- 1. Top Section: Switches ---------------------------------------------
    row_silence_cut = QHBoxLayout()
    lbl_cut = QLabel(win.txt("lbl_detect_and_cut_silence"))
    lbl_cut.setWordWrap(True)
    row_silence_cut.addWidget(lbl_cut)
    row_silence_cut.addStretch()
    info_silence_cut = win._create_info_icon("tt_detect_and_cut_silence")
    row_silence_cut.addWidget(info_silence_cut)
    row_silence_cut.addSpacing(config.S(6))
    win.tgl_silence_cut = ToggleSwitch()
    win.tgl_silence_cut.setChecked(_init_sil_cut, animated=False)
    row_silence_cut.addWidget(win.tgl_silence_cut)
    l_silence.addLayout(row_silence_cut)
    
    row_silence_mark = QHBoxLayout()
    lbl_mark = QLabel(win.txt("lbl_detect_and_mark_silence"))
    lbl_mark.setWordWrap(True)
    row_silence_mark.addWidget(lbl_mark)
    row_silence_mark.addStretch()
    info_silence_mark = win._create_info_icon("tt_detect_and_mark_silence")
    row_silence_mark.addWidget(info_silence_mark)
    row_silence_mark.addSpacing(config.S(6))
    win.tgl_silence_mark = ToggleSwitch()
    win.tgl_silence_mark.setChecked(_init_sil_mark, animated=False)
    row_silence_mark.addWidget(win.tgl_silence_mark)
    l_silence.addLayout(row_silence_mark)

    l_silence.addSpacing(config.S(6))

    # -- 2. Parameters Container (fades / grays out when both toggles OFF) ----
    w_params = QWidget()
    w_params.setStyleSheet("background: transparent;")
    l_params = QVBoxLayout(w_params)
    l_params.setContentsMargins(0, 0, 0, 0)
    l_params.setSpacing(config.S(6))
    win.w_silence_params_container = w_params

    opacity_effect = QGraphicsOpacityEffect(w_params)
    w_params.setGraphicsEffect(opacity_effect)
    win._silence_params_opacity_effect = opacity_effect

    win._silence_fade_anim = QVariantAnimation(w_params)
    win._silence_fade_anim.setDuration(250)
    win._silence_fade_anim.setEasingCurve(QEasingCurve.InOutQuad)

    def _on_params_opacity_changed(val):
        opacity_effect.setOpacity(float(val))
        sync_cb = getattr(win, "_sync_thresh_row_opacity", None)
        if callable(sync_cb):
            sync_cb()

    win._silence_fade_anim.valueChanged.connect(_on_params_opacity_changed)

    # Managed debounced preference saver & 16ms preview coalescer for 60 FPS disk-free dragging
    win._pending_silence_prefs = {}
    win._silence_preview_dirty = False
    _tmr_parent = win if isinstance(win, QObject) else w_params

    win._silence_pref_save_timer = QTimer(_tmr_parent)
    win._silence_pref_save_timer.setSingleShot(True)

    win._silence_preview_timer = QTimer(_tmr_parent)
    win._silence_preview_timer.setSingleShot(True)

    def _flush_pending_silence_prefs():
        tmr = getattr(win, "_silence_pref_save_timer", None)
        if _is_qt_valid(tmr):
            try:
                if tmr.isActive():
                    tmr.stop()
            except RuntimeError:
                pass
        pending = getattr(win, "_pending_silence_prefs", None)
        if not pending:
            return
        snapshot = dict(pending)
        pending.clear()
        eng = getattr(win, "engine", None)
        if eng is not None and hasattr(eng, "save_preferences"):
            try:
                loaded = eng.load_preferences() if hasattr(eng, "load_preferences") else {}
                prefs = dict(loaded) if isinstance(loaded, dict) else {}
                prefs.update(snapshot)
                eng.save_preferences(prefs)
                return
            except Exception:
                pass
        save_one = getattr(win, "_save_single_pref", None)
        if callable(save_one):
            for k, v in snapshot.items():
                save_one(k, v)

    win._flush_pending_silence_prefs = _flush_pending_silence_prefs
    win._silence_pref_save_timer.timeout.connect(_flush_pending_silence_prefs)

    def _flush_silence_preview():
        tmr = getattr(win, "_silence_preview_timer", None)
        if _is_qt_valid(tmr):
            try:
                if tmr.isActive():
                    tmr.stop()
            except RuntimeError:
                pass
        if not getattr(win, "_silence_preview_dirty", False):
            return
        win._silence_preview_dirty = False
        if hasattr(win, "_refresh_cut_preview"):
            win._refresh_cut_preview()

    win._flush_silence_preview = _flush_silence_preview
    win._silence_preview_timer.timeout.connect(_flush_silence_preview)

    def _on_preview_change_debounced():
        win._silence_preview_dirty = True
        tmr = getattr(win, "_silence_preview_timer", None)
        if _is_qt_valid(tmr):
            try:
                if not tmr.isActive():
                    tmr.start(16)
            except RuntimeError:
                pass

    def _param_block(
        label_text,
        key,
        default,
        lo,
        hi,
        scale,
        decimals,
        on_change_callback,
        tooltip_text="",
        *,
        is_preview: bool = False,
    ):
        v_box = QVBoxLayout()
        v_box.setContentsMargins(0, 0, 0, 0)
        v_box.setSpacing(config.S(2))

        lbl = QLabel(label_text)
        lbl.setStyleSheet(f"color: #e0e0e0; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; font-weight: 500;")
        lbl.setWordWrap(True)
        v_box.addWidget(lbl)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(config.S(8))

        def _get_current_lo():
            if key == 'panel_silence_min_dur' and hasattr(win, 'engine') and win.engine:
                prefs = win.engine.load_preferences() or {}
                return max(0.01, float(prefs.get('silence_min_dur', lo)))
            return lo

        curr_lo = _get_current_lo()
        saved_val = float(_sil_prefs.get(key, default))
        saved_val = min(hi, max(curr_lo, saved_val))

        edit = QLineEdit()
        edit.setText(f"{saved_val:.{decimals}f}" if decimals > 0 else str(int(round(saved_val))))
        edit.setFixedWidth(config.S(58))
        edit.setFixedHeight(config.INPUT_HEIGHT)
        edit.setStyleSheet(_sil_input_style)
        if tooltip_text:
            edit.setToolTip(tooltip_text)

        slider = JumpSlider(Qt.Horizontal)
        slider.setRange(int(round(curr_lo * scale)), int(round(hi * scale)))
        slider.setValue(int(round(saved_val * scale)))
        slider.setFixedHeight(config.S(16))
        if tooltip_text:
            slider.setToolTip(tooltip_text)

        _is_syncing = [False]

        def _on_slider(v):
            if _is_syncing[0]:
                return
            _is_syncing[0] = True
            c_lo = _get_current_lo()
            real_val = round(v / float(scale), decimals)
            real_val = min(hi, max(c_lo, real_val))
            edit.setText(f"{real_val:.{decimals}f}" if decimals > 0 else str(int(round(real_val))))
            # INVARIANT (Point 14): Zero synchronous disk writes during slider drag;
            # debounce preference persistence (250ms) and coalesce preview updates (16ms).
            win._pending_silence_prefs[key] = real_val
            _save_tmr = getattr(win, "_silence_pref_save_timer", None)
            if _is_qt_valid(_save_tmr):
                try:
                    _save_tmr.start(250)
                except RuntimeError:
                    pass
            if is_preview:
                _on_preview_change_debounced()
            elif on_change_callback:
                on_change_callback()
            _is_syncing[0] = False

        def _on_slider_released():
            win._flush_pending_silence_prefs()
            if is_preview:
                if getattr(win, "_silence_preview_dirty", False):
                    _flush_silence_preview()
            elif on_change_callback:
                on_change_callback()

        slider.valueChanged.connect(_on_slider)
        slider.sliderReleased.connect(_on_slider_released)

        def _on_edit(val=None):
            if _is_syncing[0]:
                return
            _is_syncing[0] = True
            c_lo = _get_current_lo()
            c_default = c_lo if key == 'panel_silence_min_dur' else default
            if val is None:
                try:
                    val = float(edit.text().replace(',', '.').strip())
                except ValueError:
                    val = c_default
            val = min(hi, max(c_lo, val))
            val = round(val, decimals)
            edit.setText(f"{val:.{decimals}f}" if decimals > 0 else str(int(round(val))))
            slider.setValue(int(round(val * scale)))
            win._pending_silence_prefs.pop(key, None)
            _save_tmr = getattr(win, "_silence_pref_save_timer", None)
            if not win._pending_silence_prefs and _is_qt_valid(_save_tmr):
                try:
                    if _save_tmr.isActive():
                        _save_tmr.stop()
                except RuntimeError:
                    pass
            win._save_single_pref(key, val)
            if is_preview:
                win._silence_preview_dirty = False
                _prev_tmr = getattr(win, "_silence_preview_timer", None)
                if _is_qt_valid(_prev_tmr):
                    try:
                        if _prev_tmr.isActive():
                            _prev_tmr.stop()
                    except RuntimeError:
                        pass
            if on_change_callback:
                on_change_callback()
            _is_syncing[0] = False

        edit.editingFinished.connect(lambda: _on_edit())
        rst = ReloadButton(size=28)
        rst.clicked.connect(lambda: _on_edit(_get_current_lo() if key == 'panel_silence_min_dur' else default))

        row.addWidget(slider, 1)
        row.addWidget(edit, 0)
        row.addWidget(rst, 0)
        v_box.addLayout(row)

        return v_box, edit, slider, rst

    # Callback helpers
    def _on_recompute_change():
        if hasattr(win, '_trigger_silence_recompute'):
            win._trigger_silence_recompute()
        elif hasattr(win, '_refresh_cut_preview'):
            win._refresh_cut_preview()

    def _on_preview_change():
        if hasattr(win, '_refresh_cut_preview'):
            win._refresh_cut_preview()

    # 1. Auto-threshold toggle (P10/P85) - Decision 1A (default ON)
    row_auto_thresh = QHBoxLayout()
    row_auto_thresh.setContentsMargins(0, 0, 0, 0)
    lbl_auto_thresh = QLabel(win.txt("lbl_auto_silence_threshold"))
    lbl_auto_thresh.setStyleSheet(
        f"color: #e0e0e0; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; font-weight: 500;"
    )
    lbl_auto_thresh.setWordWrap(True)
    row_auto_thresh.addWidget(lbl_auto_thresh)
    row_auto_thresh.addStretch()
    info_auto_thresh = win._create_info_icon("tt_auto_silence_threshold")
    row_auto_thresh.addWidget(info_auto_thresh)
    row_auto_thresh.addSpacing(config.S(6))
    win.tgl_silence_auto_thresh = ToggleSwitch()
    _init_auto_thresh = bool(_sil_prefs.get('silence_auto_threshold', True))
    win.tgl_silence_auto_thresh.setChecked(_init_auto_thresh, animated=False)
    row_auto_thresh.addWidget(win.tgl_silence_auto_thresh)
    l_params.addLayout(row_auto_thresh)
    l_params.addSpacing(config.S(4))

    # 1b. Silence threshold (dB): -80.0 to -10.0 dB, default -42.0 dB
    # Decoupled from pre-transcription baseline silence_threshold_db.
    vb_thresh, win.spin_thresh, win.slider_thresh, _rst_thresh = _param_block(
        win.txt("lbl_silence_threshold_db"), 'panel_silence_threshold_db', -42.0, -80.0, -10.0, 1.0, 1,
        _on_recompute_change,
        win.txt("tt_silence_threshold_db")
    )
    win._rst_thresh = _rst_thresh
    win._lbl_silence_thresh = vb_thresh.itemAt(0).widget() if vb_thresh.count() > 0 else None

    def _blend_hex(fg_hex: str, bg_hex: str, op: float) -> str:
        t = max(0.0, min(1.0, float(op)))
        fg, bg = fg_hex.lstrip("#"), bg_hex.lstrip("#")
        r = int(round(int(fg[0:2], 16) * t + int(bg[0:2], 16) * (1.0 - t)))
        g = int(round(int(fg[2:4], 16) * t + int(bg[2:4], 16) * (1.0 - t)))
        b = int(round(int(fg[4:6], 16) * t + int(bg[4:6], 16) * (1.0 - t)))
        return f"#{r:02x}{g:02x}{b:02x}"

    win._thresh_desired_opacity = 0.35 if _init_auto_thresh else 1.0
    win._thresh_row_opacity = win._thresh_desired_opacity

    def _apply_thresh_row_opacity(op: float):
        op = max(0.0, min(1.0, float(op)))
        win._thresh_row_opacity = op
        if win._lbl_silence_thresh is not None:
            lbl_c = _blend_hex("#e0e0e0", "#212121", op)
            win._lbl_silence_thresh.setStyleSheet(
                f"color: {lbl_c}; font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; font-weight: 500;"
            )
        bg_c = _blend_hex("#1e1e1e", "#212121", op)
        txt_c = _blend_hex("#d4d4d4", "#212121", op)
        bd_c = _blend_hex("#3a3a3a", "#212121", op)
        win.spin_thresh.setStyleSheet(
            f"QLineEdit, QLineEdit:disabled {{ background: {bg_c}; color: {txt_c}; border: 1px solid {bd_c}; "
            f"border-radius: {config.S(3)}px; padding: {config.S(2)}px {config.S(6)}px; outline: none; "
            f"font-family: '{config.UI_FONT_NAME}'; font-size: {config.FS_PX(9.5)}px; }} "
            f"QLineEdit:focus {{ border: 1px solid #1a7a3e; outline: none; }}"
        )
        if hasattr(win.slider_thresh, "set_opacity"):
            win.slider_thresh.set_opacity(op)
        if hasattr(win._rst_thresh, "set_opacity"):
            win._rst_thresh.set_opacity(op)

    def _sync_thresh_row_opacity():
        # INVARIANT (#030): Never double-dim the manual threshold row (0.35 * 0.35 = 0.1225).
        # Compensate inner opacity by parent w_params opacity so effective opacity stays constant
        # at desired_eff (e.g. 0.35) both at rest and on every frame of the 250ms fade animation.
        parent_op = max(0.01, float(opacity_effect.opacity()))
        desired_eff = float(getattr(win, "_thresh_desired_opacity", 1.0))
        inner_op = min(1.0, desired_eff / parent_op)
        _apply_thresh_row_opacity(inner_op)

    win._sync_thresh_row_opacity = _sync_thresh_row_opacity

    def _on_thresh_desired_changed(val):
        win._thresh_desired_opacity = max(0.0, min(1.0, float(val)))
        _sync_thresh_row_opacity()

    win._thresh_fade_anim = QVariantAnimation(w_params)
    win._thresh_fade_anim.setDuration(220)
    win._thresh_fade_anim.setEasingCurve(QEasingCurve.InOutQuad)
    win._thresh_fade_anim.valueChanged.connect(_on_thresh_desired_changed)

    def _apply_auto_thresh_visuals(auto_on: bool, computed_db=None, animate: bool = False):
        """
        Smoothly dims ONLY the manual Silence threshold (dB) row (1.0 <-> 0.35 over 220ms)
        without nesting a second QGraphicsOpacityEffect inside w_params, keeping all other
        silence sliders (Pauses %, Min duration, Min clip, Keep pause) at full brightness.
        """
        is_manual = not bool(auto_on)
        target_desired = 1.0 if is_manual else 0.35
        for ctrl in (win.slider_thresh, win.spin_thresh, win._rst_thresh):
            ctrl.setEnabled(is_manual)
            ctrl.setAttribute(Qt.WA_TransparentForMouseEvents, not is_manual)
        win._thresh_fade_anim.stop()
        if animate and w_params.isVisible() and opacity_effect.opacity() > 0.36:
            win._thresh_fade_anim.setStartValue(float(getattr(win, "_thresh_desired_opacity", target_desired)))
            win._thresh_fade_anim.setEndValue(target_desired)
            win._thresh_fade_anim.start()
        else:
            win._thresh_desired_opacity = target_desired
            _sync_thresh_row_opacity()
        if auto_on and computed_db is not None:
            try:
                c_val = round(min(-10.0, max(-80.0, float(computed_db))), 1)
                win.slider_thresh.blockSignals(True)
                win.spin_thresh.blockSignals(True)
                win.slider_thresh.setValue(int(round(c_val * 1.0)))
                win.spin_thresh.setText(f"{c_val:.1f}")
                win.slider_thresh.blockSignals(False)
                win.spin_thresh.blockSignals(False)
            except Exception:
                pass
        elif is_manual:
            # Restore user's manual threshold value when switching back to manual
            try:
                p_now = win.engine.load_preferences() if hasattr(win, 'engine') and win.engine else {}
                m_val = round(min(-10.0, max(-80.0, float(p_now.get('panel_silence_threshold_db', p_now.get('silence_threshold_db', -42.0))))), 1)
                win.slider_thresh.blockSignals(True)
                win.spin_thresh.blockSignals(True)
                win.slider_thresh.setValue(int(round(m_val * 1.0)))
                win.spin_thresh.setText(f"{m_val:.1f}")
                win.slider_thresh.blockSignals(False)
                win.spin_thresh.blockSignals(False)
            except Exception:
                pass

    win._update_silence_auto_thresh_ui = _apply_auto_thresh_visuals

    def _on_auto_thresh_toggled(checked: bool):
        win._save_single_pref('silence_auto_threshold', bool(checked))
        # Keep Welcome Fast Silence toggle in sync if present
        fs_tgl = getattr(win, 'tgl_fs_auto_thresh', None)
        if fs_tgl is not None and fs_tgl.isChecked() != bool(checked):
            fs_tgl.blockSignals(True)
            fs_tgl.setChecked(bool(checked), animated=False)
            fs_tgl.blockSignals(False)
            if hasattr(win, '_update_fs_auto_thresh_ui'):
                win._update_fs_auto_thresh_ui(bool(checked))
        comp_db = None
        canvas = getattr(win, 'text_canvas', None)
        if canvas and getattr(canvas, 'words_data', None) and isinstance(canvas.words_data[0], dict):
            comp_db = canvas.words_data[0].get('meta_silence_auto_threshold_db')
        _apply_auto_thresh_visuals(bool(checked), computed_db=comp_db, animate=True)
        _on_recompute_change()

    win.tgl_silence_auto_thresh.toggled.connect(_on_auto_thresh_toggled)
    _apply_auto_thresh_visuals(_init_auto_thresh)

    l_params.addLayout(vb_thresh)
    l_params.addSpacing(config.S(2))
    l_params.addWidget(_create_separator())
    l_params.addSpacing(config.S(8))

    # 2. Pauzy do usunięcia (%): 0 to 100%, default 100%
    vb_pct, win.spin_silence_cut_pct, win.slider_silence_cut_pct, _rst_pct = _param_block(
        win.txt("lbl_silence_cut_pct"), 'silence_cut_pct', 100.0, 0.0, 100.0, 1.0, 0,
        _on_preview_change,
        win.txt("tt_silence_cut_pct"),
        is_preview=True,
    )
    l_params.addLayout(vb_pct)
    l_params.addSpacing(config.S(2))
    l_params.addWidget(_create_separator())
    l_params.addSpacing(config.S(8))

    # 3. Min. czas trwania ciszy (s): dynamic lower bound bound to pre-transcription setting silence_min_dur!
    base_min_dur = float(_sil_prefs.get('silence_min_dur', 0.20))
    lo_min_dur = max(0.01, base_min_dur)
    hi_min_dur = max(3.00, lo_min_dur + 1.0)
    vb_min_dur, win.spin_silence_min_dur, win.slider_silence_min_dur, win._rst_silence_min_dur = _param_block(
        win.txt("lbl_min_silence_dur"), 'panel_silence_min_dur', lo_min_dur, lo_min_dur, hi_min_dur, 100.0, 2,
        _on_preview_change,
        win.txt("tt_min_silence_dur"),
        is_preview=True,
    )
    l_params.addLayout(vb_min_dur)
    l_params.addSpacing(config.S(2))
    l_params.addWidget(_create_separator())
    l_params.addSpacing(config.S(8))

    # 4. Min. klip między cięciami (s): 0.00 to 5.00 s, default 0.00 s
    vb_min_clip, win.spin_silence_min_clip, win.slider_silence_min_clip, _rst_min_clip = _param_block(
        win.txt("lbl_silence_min_clip"), 'silence_min_clip', 0.00, 0.00, 5.00, 10.0, 2,
        _on_preview_change,
        win.txt("tt_silence_min_clip"),
        is_preview=True,
    )
    l_params.addLayout(vb_min_clip)
    l_params.addSpacing(config.S(2))
    l_params.addWidget(_create_separator())
    l_params.addSpacing(config.S(8))

    # 5. Zostaw przerwę (s): 0.00 to 1.50 s, default 0.10 s
    vb_keep, win.spin_silence_keep, win.slider_silence_keep, _rst_keep = _param_block(
        win.txt("lbl_silence_keep"), 'silence_keep', 0.10, 0.00, 1.50, 100.0, 2,
        _on_preview_change,
        win.txt("tt_silence_keep"),
        is_preview=True,
    )
    l_params.addLayout(vb_keep)

    l_silence.addWidget(w_params, 0)

    # 5. Live stats label outside w_params (no nested graphics effect!) with 0.0 <-> 1.0 opacity
    l_silence.addSpacing(config.S(10))
    win.lbl_silence_stats = QLabel("")
    win.lbl_silence_stats.setWordWrap(True)
    win.lbl_silence_stats.setFixedHeight(config.S(24))
    win.lbl_silence_stats.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    win.lbl_silence_stats.setStyleSheet(f"color: #8a8a8a; font-size: {config.FS_PX(9)}px;")
    l_silence.addWidget(win.lbl_silence_stats)

    stats_opacity = QGraphicsOpacityEffect(win.lbl_silence_stats)
    win.lbl_silence_stats.setGraphicsEffect(stats_opacity)
    win._silence_stats_opacity_effect = stats_opacity

    win._silence_stats_fade_anim = QVariantAnimation(win.lbl_silence_stats)
    win._silence_stats_fade_anim.setDuration(250)
    win._silence_stats_fade_anim.setEasingCurve(QEasingCurve.InOutQuad)
    win._silence_stats_fade_anim.valueChanged.connect(lambda val: stats_opacity.setOpacity(val))

    def _on_stats_fade_finished():
        if not (win.tgl_silence_cut.isChecked() or win.tgl_silence_mark.isChecked()):
            win.lbl_silence_stats.setText("")

    win._silence_stats_fade_anim.finished.connect(_on_stats_fade_finished)

    l_silence.addStretch(1)

    # -- State toggle & fade logic --------------------------------------------
    def _update_container_state(animate=True):
        cut_on = win.tgl_silence_cut.isChecked()
        mark_on = win.tgl_silence_mark.isChecked()
        is_active = cut_on or mark_on

        # INVARIANT (#030): Snap immediately when hidden so mid-animation opacity never sticks.
        if animate and not w_params.isVisible():
            animate = False

        target_params_opacity = 1.0 if is_active else 0.35
        target_stats_opacity = 1.0 if is_active else 0.0

        w_params.setAttribute(Qt.WA_TransparentForMouseEvents, not is_active)

        if animate:
            curr_params = opacity_effect.opacity()
            curr_stats = stats_opacity.opacity()
            win._silence_fade_anim.stop()
            win._silence_stats_fade_anim.stop()

            if abs(curr_params - target_params_opacity) < 1e-4:
                opacity_effect.setOpacity(target_params_opacity)
                _sync_thresh_row_opacity()
            else:
                win._silence_fade_anim.setStartValue(curr_params)
                win._silence_fade_anim.setEndValue(target_params_opacity)
                win._silence_fade_anim.start()

            win._silence_stats_fade_anim.setStartValue(curr_stats)
            win._silence_stats_fade_anim.setEndValue(target_stats_opacity)
            win._silence_stats_fade_anim.start()
        else:
            win._silence_fade_anim.stop()
            win._silence_stats_fade_anim.stop()
            opacity_effect.setOpacity(target_params_opacity)
            _sync_thresh_row_opacity()
            stats_opacity.setOpacity(target_stats_opacity)

    win._update_silence_container_state = _update_container_state

    def _sync_on_show():
        if win._silence_fade_anim.state() == QVariantAnimation.Running:
            return
        is_active = win.tgl_silence_cut.isChecked() or win.tgl_silence_mark.isChecked()
        expected_op = 1.0 if is_active else 0.35
        expected_trans = not is_active
        if (abs(opacity_effect.opacity() - expected_op) > 0.01
                or w_params.testAttribute(Qt.WA_TransparentForMouseEvents) != expected_trans):
            _update_container_state(animate=False)
        elif win._thresh_fade_anim.state() != QVariantAnimation.Running:
            parent_op = max(0.01, float(opacity_effect.opacity()))
            desired_eff = float(getattr(win, "_thresh_desired_opacity", 1.0))
            expected_inner = min(1.0, desired_eff / parent_op)
            if abs(float(getattr(win, "_thresh_row_opacity", 1.0)) - expected_inner) > 0.01:
                _sync_thresh_row_opacity()

    p_silence._on_show_sync = _sync_on_show

    def _on_sil_cut_toggled(checked):
        if checked and win.tgl_silence_mark.isChecked():
            win.tgl_silence_mark.blockSignals(True)
            win.tgl_silence_mark.setChecked(False)
            win.tgl_silence_mark.blockSignals(False)
        if hasattr(win, '_save_silence_toggles_prefs'):
            win._save_silence_toggles_prefs()
        _update_container_state(animate=True)

    def _on_sil_mark_toggled(checked):
        if checked and win.tgl_silence_cut.isChecked():
            win.tgl_silence_cut.blockSignals(True)
            win.tgl_silence_cut.setChecked(False)
            win.tgl_silence_cut.blockSignals(False)
        if hasattr(win, '_save_silence_toggles_prefs'):
            win._save_silence_toggles_prefs()
        _update_container_state(animate=True)

    win.tgl_silence_cut.toggled.connect(_on_sil_cut_toggled)
    win.tgl_silence_mark.toggled.connect(_on_sil_mark_toggled)

    # Set initial state without animation
    _update_container_state(animate=False)

    return wrap_activity_panel(p_silence)


def update_silence_panel_min_dur_range(win):
    """
    Dynamically adjusts panel_silence_min_dur lower bound to match the pre-transcription
    silence_min_dur setting from preferences.
    """
    if not hasattr(win, 'slider_silence_min_dur') or not hasattr(win, 'spin_silence_min_dur'):
        return
    prefs = win.engine.load_preferences() if hasattr(win, 'engine') and win.engine else {}
    base_min_dur = float(prefs.get('silence_min_dur', 0.20))
    lo = max(0.01, base_min_dur)
    hi = max(3.00, lo + 1.0)
    scale = 100.0

    win.slider_silence_min_dur.setRange(int(round(lo * scale)), int(round(hi * scale)))

    current_val = float(prefs.get('panel_silence_min_dur', lo))
    if current_val < lo:
        current_val = lo
        win._save_single_pref('panel_silence_min_dur', current_val)
        win.spin_silence_min_dur.setText(f"{current_val:.2f}")
        win.slider_silence_min_dur.setValue(int(round(current_val * scale)))
        if hasattr(win, '_refresh_cut_preview'):
            win._refresh_cut_preview()
