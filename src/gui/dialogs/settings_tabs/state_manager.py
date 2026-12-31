#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: state_manager.py
ROLE: GUI Dialog Tab Mixin
DESCRIPTION:
Settings state snapshot/restore, apply, unsaved-diff dialog, import/export, and defaults reset.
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


class SettingsStateMixin:

    def _safe_get(self, attr_name, default_val, method_name="value"):
        try:
            widget = getattr(self, attr_name)
            return getattr(widget, method_name)()
        except (RuntimeError, AttributeError):
            return default_val

    def _safe_set(self, attr_name, value, method_name="setValue"):
        try:
            if hasattr(self, attr_name):
                widget = getattr(self, attr_name)
                getattr(widget, method_name)(value)
        except (RuntimeError, AttributeError):
            pass

    def _get_current_state_dict(self):
        old_prefs = self.engine.load_preferences() or {}
        is_basic = getattr(self, '_is_basic_mode', old_prefs.get('settings_view_mode', 'basic') == 'basic')

        try:
            checked_btn = self.icon_group.checkedButton()
            icon_val = checked_btn.property("icon_name") if checked_btn else "default"
        except (RuntimeError, AttributeError):
            icon_val = old_prefs.get('app_icon', 'default')

        try:
            val = self.dropdown_lang.text()
            lang_code = next((k for k, v in config.SUPPORTED_LANGS.items() if v == val), old_prefs.get('gui_lang', 'en'))
        except (RuntimeError, AttributeError):
            lang_code = old_prefs.get('gui_lang', 'en')

        view_mode_val = self._safe_get('combo_view', '', 'currentText')
        prop_mode = self.combo_view.property("view_mode_key") if hasattr(self, 'combo_view') and self.combo_view else None
        if prop_mode in ('segmented', 'continuous'):
            view_mode = prop_mode
        elif _is_segmented_text(view_mode_val):
            view_mode = 'segmented'
        elif _is_continuous_text(view_mode_val):
            view_mode = 'continuous'
        else:
            view_mode = old_prefs.get('view_mode', 'segmented')

        lmb_text = self._safe_get('combo_mouse_lmb', '', 'currentText')
        prop_lmb = self.combo_mouse_lmb.property("mouse_mode_key") if hasattr(self, 'combo_mouse_lmb') and self.combo_mouse_lmb else None
        lmb_mode = prop_lmb if prop_lmb in ('text', 'box', 'brush') else _get_mouse_mode_from_text(lmb_text, old_prefs.get('mouse_lmb_mode', 'text'))
        if lmb_mode not in ('text', 'box', 'brush'):
            lmb_mode = 'text'

        prop_sens = self.combo_standalone_sensitivity.property("sensitivity_key") if hasattr(self, 'combo_standalone_sensitivity') and self.combo_standalone_sensitivity else None
        standalone_sens = prop_sens if prop_sens in ('conservative', 'balanced', 'aggressive') else old_prefs.get('algo_standalone_sensitivity', 'balanced')

        # Merge shortcuts across _pending_shortcuts and Shortcuts tab
        shortcuts_dict = dict(old_prefs.get('shortcuts', {}))
        shortcuts_dict.update(getattr(self, '_pending_shortcuts', {}))
        try:
            for k, v in getattr(self, 'shortcut_inputs', {}).items():
                shortcuts_dict[k] = v.get_sequence()
            for k, v in getattr(self, 'custom_marker_shortcut_inputs', {}).items():
                shortcuts_dict[k] = v.get_sequence()
        except (RuntimeError, AttributeError):
            pass

        _raw_ud = getattr(getattr(self.engine, 'os_doc', None), 'user_data', None)
        _ud = _raw_ud if isinstance(_raw_ud, dict) else {}
        telem_fallback = bool(_ud.get('telemetry_opt_in', old_prefs.get('telemetry_opt_in', False)))
        raw_geo = _ud.get('telemetry_geo', old_prefs.get('telemetry_geo'))
        geo_fallback = True if raw_geo is None else bool(raw_geo)
        raw_crash = _ud.get('auto_crash_report', old_prefs.get('auto_crash_report'))
        crash_fallback = True if raw_crash is None else bool(raw_crash)

        try:
            if hasattr(self, 'dropdown_audio_device') and self.dropdown_audio_device is not None:
                if callable(getattr(self, '_refresh_audio_device_map', None)):
                    self._refresh_audio_device_map(allow_scan=False)
                cur_lbl = self.dropdown_audio_device.text()
                audio_dev_id = getattr(self, '_audio_device_id_by_label', {}).get(
                    cur_lbl,
                    self.dropdown_audio_device.property("audio_device_id") or old_prefs.get('audio_output_device', 'auto')
                )
            else:
                audio_dev_id = old_prefs.get('audio_output_device', 'auto')
        except (RuntimeError, AttributeError):
            audio_dev_id = old_prefs.get('audio_output_device', 'auto')

        state = {
            'gui_lang':           lang_code,
            'audio_output_device': str(audio_dev_id or 'auto'),
            'settings_view_mode': 'basic' if is_basic else 'advanced',
            'app_icon':           icon_val,
            'shortcuts':          shortcuts_dict,
            'custom_markers':     list(getattr(self, 'current_custom_markers', old_prefs.get('custom_markers', []))),
            'telemetry_opt_in':   self._safe_get('chk_telemetry_opt_in', telem_fallback, 'isChecked'),
            'telemetry_geo':      self._safe_get('chk_telemetry_geo', geo_fallback, 'isChecked'),
            'auto_crash_report':  self._safe_get('chk_auto_crash_report', crash_fallback, 'isChecked'),
            'view_mode':          view_mode,
            'mouse_lmb_mode':     lmb_mode,
            'algo_standalone_sensitivity': standalone_sens,
            'editor_font_family': self._safe_get('combo_font', old_prefs.get('editor_font_family', config.UI_FONT_NAME), 'currentText'),
            'editor_font_size':   self._safe_get('spin_fsize', old_prefs.get('editor_font_size', 12), 'value'),
            'editor_line_height': self._safe_get('spin_lheight', old_prefs.get('editor_line_height', 7), 'value'),
            'ui_scale_mode':      getattr(self, '_ui_scale_mode', old_prefs.get('ui_scale_mode', 'auto')),
            'ui_scale_pct':       self._safe_get('slider_ui_scale', old_prefs.get('ui_scale_pct', 100), 'value'),
            'sync_davinci_chapter': self._safe_get('chk_sync_davinci', old_prefs.get('sync_davinci_chapter', True), 'isChecked'),
            'xml_preserve_track_order': self._safe_get('tgl_xml_preserve_track_order', old_prefs.get('xml_preserve_track_order', config.DEFAULT_SETTINGS['xml_preserve_track_order']), 'isChecked'),
            'force_xml_assembly':   self._safe_get('tgl_force_xml_assembly', old_prefs.get('force_xml_assembly', config.DEFAULT_SETTINGS['force_xml_assembly']), 'isChecked'),
            'timeline_assembly_method': "xml" if self._safe_get('tgl_force_xml_assembly', old_prefs.get('force_xml_assembly', config.DEFAULT_SETTINGS['force_xml_assembly']), 'isChecked') else "drt",
            'link_av_clips':        self._safe_get('tgl_link_av_clips', old_prefs.get('link_av_clips', config.DEFAULT_SETTINGS['link_av_clips']), 'isChecked'),
            'link_all_cut_tracks':  self._safe_get('tgl_link_all_cut_tracks', old_prefs.get('link_all_cut_tracks', config.DEFAULT_SETTINGS['link_all_cut_tracks']), 'isChecked'),
            'resolve_render_timeline_proxy': self._safe_get('tgl_resolve_render_timeline_proxy', old_prefs.get('resolve_render_timeline_proxy', config.DEFAULT_SETTINGS['resolve_render_timeline_proxy']), 'isChecked'),
            'resolve_proxy_resolution': getattr(self, '_proxy_res_label_to_key', {}).get(
                self._safe_get('dropdown_proxy_res', '', 'currentText'),
                old_prefs.get('resolve_proxy_resolution', config.DEFAULT_SETTINGS['resolve_proxy_resolution']),
            ),
            'resolve_proxy_codec': getattr(self, '_proxy_codec_label_to_key', {}).get(
                self._safe_get('dropdown_proxy_codec', '', 'currentText'),
                old_prefs.get('resolve_proxy_codec', config.DEFAULT_SETTINGS['resolve_proxy_codec']),
            ),
            'file_mode_proxy_enabled': self._safe_get('tgl_file_mode_proxy', old_prefs.get('file_mode_proxy_enabled', config.DEFAULT_SETTINGS['file_mode_proxy_enabled']), 'isChecked'),
            'file_mode_proxy_threshold': getattr(self, '_file_proxy_thresh_label_to_key', {}).get(
                self._safe_get('dropdown_file_proxy_threshold', '', 'currentText'),
                old_prefs.get('file_mode_proxy_threshold', config.DEFAULT_SETTINGS['file_mode_proxy_threshold']),
            ),
            'file_mode_proxy_resolution': getattr(self, '_file_proxy_res_label_to_key', {}).get(
                self._safe_get('dropdown_file_proxy_res', '', 'currentText'),
                old_prefs.get('file_mode_proxy_resolution', config.DEFAULT_SETTINGS['file_mode_proxy_resolution']),
            ),
            'project_library_max_projects': getattr(self, '_proj_lib_limit_label_to_val', {}).get(
                self._safe_get('dropdown_project_library_max_projects', '', 'currentText'),
                old_prefs.get('project_library_max_projects', config.DEFAULT_SETTINGS.get('project_library_max_projects', 20)),
            ),
            'timestamp_precise':    self._safe_get('tgl_timestamp_precise', old_prefs.get('timestamp_precise', config.DEFAULT_SETTINGS['timestamp_precise']), 'isChecked'),
            'show_panel_headers':   self._safe_get('tgl_show_panel_headers', old_prefs.get('show_panel_headers', True), 'isChecked'),
            'auto_check_updates':      self._safe_get('tgl_auto_check_updates', old_prefs.get('auto_check_updates', True), 'isChecked'),
            'auto_update_on_start':   self._safe_get('tgl_auto_update_on_start', old_prefs.get('auto_update_on_start', False), 'isChecked'),
            'update_include_beta':    self._safe_get('tgl_update_include_beta', old_prefs.get('update_include_beta', False), 'isChecked'),
            'always_on_top':          self._safe_get('chk_ontop', old_prefs.get('always_on_top', False), 'isChecked'),
            'model':                  (self.dropdown_model.property("model_key") if hasattr(self, 'dropdown_model') and self.dropdown_model else None) or self._normalize_model_key(old_prefs.get('model', 'large-v3')),
            'model_manually_selected': bool(getattr(self, '_model_manually_selected', old_prefs.get('model_manually_selected', False))),
            'device':                 self._safe_get('dropdown_device', old_prefs.get('device', 'auto'), 'currentText').lower(),
            'multilingual_fallback_manual': bool(getattr(self, '_multilingual_fallback_manual', old_prefs.get('multilingual_fallback_manual', False))),
            'multilingual_fallback_lang': (
                (self.dropdown_multilingual_fallback.property("fallback_lang_code") or "")
                if hasattr(self, 'dropdown_multilingual_fallback') and self.dropdown_multilingual_fallback is not None
                else str(old_prefs.get('multilingual_fallback_lang', '') or '')
            ),
        }

        if not is_basic:
            state.update({
                'ai_compute_type':    self._safe_get('dropdown_compute', old_prefs.get('ai_compute_type', 'Auto'), 'currentText'),
                'ai_initial_prompt':  self._safe_get('textedit_prompt', old_prefs.get('ai_initial_prompt', ''), 'toPlainText'),
                'chunk_max_words':    self._safe_get('spin_chunk_max', old_prefs.get('chunk_max_words', 15), 'value'),
                'chunk_lookahead':    self._safe_get('spin_chunk_look', old_prefs.get('chunk_lookahead', 3), 'value'),
                'chunk_min_chars':    self._safe_get('spin_chunk_min', old_prefs.get('chunk_min_chars', 7), 'value'),
                'algo_fuzzy_threshold':  self._safe_get('spin_fuzzy', old_prefs.get('algo_fuzzy_threshold', config.DEFAULT_SETTINGS.get('algo_fuzzy_threshold', 75)), 'value'),
                'algo_retake_lookahead': self._safe_get('spin_lookahead', old_prefs.get('algo_retake_lookahead', 80), 'value'),
                'algo_distance_penalty': self._safe_get('spin_penalty', old_prefs.get('algo_distance_penalty', 2.0), 'value'),
                'algo_anchor_depth':     self._safe_get('spin_anchor', old_prefs.get('algo_anchor_depth', 3), 'value'),
                'ai_vad_filter':            self._safe_get('chk_vad_filter', old_prefs.get('ai_vad_filter', False), 'isChecked'),
                'ai_beam_size':             self._safe_get('spin_beam_size', old_prefs.get('ai_beam_size', 1), 'value'),
                'ai_temperature':           self._safe_get('spin_temperature', old_prefs.get('ai_temperature', 0.0), 'value'),
                'ai_condition_on_prev':     self._safe_get('chk_condition_prev', old_prefs.get('ai_condition_on_prev', False), 'isChecked'),
                'ai_logprob_threshold':     self._safe_get('spin_logprob', old_prefs.get('ai_logprob_threshold', -0.8), 'value'),
                'ai_no_speech_threshold':   self._safe_get('spin_no_speech', old_prefs.get('ai_no_speech_threshold', 0.7), 'value'),
                'ai_patience':              self._safe_get('spin_patience', old_prefs.get('ai_patience', 1.0), 'value'),
                'ai_compression_ratio_threshold': self._safe_get('spin_compression', old_prefs.get('ai_compression_ratio_threshold', 2.4), 'value'),
                'ai_no_repeat_ngram_size':  self._safe_get('spin_no_repeat', old_prefs.get('ai_no_repeat_ngram_size', 0), 'value'),
                'ai_length_penalty':        self._safe_get('spin_length_penalty', old_prefs.get('ai_length_penalty', config.DEFAULT_SETTINGS.get('ai_length_penalty', 1.0)), 'value'),
                'ai_repetition_penalty':    self._safe_get('spin_repetition_penalty', old_prefs.get('ai_repetition_penalty', config.DEFAULT_SETTINGS.get('ai_repetition_penalty', 1.0)), 'value'),
                'silence_auto_threshold':   self._safe_get('tgl_silence_auto_thresh', old_prefs.get('silence_auto_threshold', True), 'isChecked'),
                'silence_vad_guard':        self._safe_get('tgl_silence_vad_guard', old_prefs.get('silence_vad_guard', True), 'isChecked'),
                'silence_threshold_db':     self._safe_get('spin_silence_thresh', old_prefs.get('silence_threshold_db', -42.0), 'value'),
                'ui_spin_pad':              self._safe_get('spin_silence_pad', old_prefs.get('ui_spin_pad', 0.1), 'value'),
                'silence_min_dur':          self._safe_get('spin_silence_min_dur', old_prefs.get('silence_min_dur', 0.2), 'value'),
            })
        else:
            advanced_keys = [
                "ai_compute_type", "ai_initial_prompt", "chunk_max_words", "chunk_lookahead",
                "chunk_min_chars", "algo_fuzzy_threshold", "algo_retake_lookahead", "algo_distance_penalty",
                "algo_anchor_depth", "ai_vad_filter", "ai_beam_size", "ai_temperature",
                "ai_condition_on_prev", "ai_logprob_threshold", "ai_no_speech_threshold", "ai_patience",
                "ai_compression_ratio_threshold", "ai_no_repeat_ngram_size", "ai_length_penalty",
                "ai_repetition_penalty", "silence_auto_threshold", "silence_vad_guard",
                "silence_threshold_db", "ui_spin_pad", "silence_min_dur"
            ]
            for key in advanced_keys:
                state[key] = old_prefs.get(key, config.DEFAULT_SETTINGS.get(key))
        return state

    def _reload_preferences(self):
        try:
            prefs = self.engine.load_preferences() or {}
            self._restore_state_dict(prefs)
            self._initial_state = self._get_current_state_dict()
        except Exception:
            pass

    def _restore_state_dict(self, state, include_advanced: bool = None):
        def _g(k, d):
            v = state.get(k)
            return v if v is not None else d

        is_basic = _g('settings_view_mode', 'basic') == 'basic'
        telem_on = bool(_g('telemetry_opt_in', False))
        self._safe_set('chk_telemetry_opt_in', telem_on, 'setChecked')
        self._safe_set('chk_telemetry_geo', bool(_g('telemetry_geo', True)), 'setChecked')
        if hasattr(self, '_update_geo_availability'):
            self._update_geo_availability(telem_on, animated=False)
        self._safe_set('chk_auto_crash_report', bool(_g('auto_crash_report', True)), 'setChecked')

        try:
            if hasattr(self, 'icon_group'):
                icon_name = _g('app_icon', 'default')
                for btn in self.icon_group.buttons():
                    if btn.property("icon_name") == icon_name:
                        btn.setChecked(True)
                        break
        except RuntimeError:
            pass

        try:
            lang_code = _g('gui_lang', 'en')
            self._safe_set('dropdown_lang', config.SUPPORTED_LANGS.get(lang_code, 'English'), 'setText')
        except Exception:
            pass

        try:
            audio_dev_id = str(_g('audio_output_device', config.DEFAULT_SETTINGS.get('audio_output_device', 'auto')) or 'auto').strip() or 'auto'
            if hasattr(self, 'dropdown_audio_device') and self.dropdown_audio_device is not None:
                if callable(getattr(self, '_refresh_audio_device_map', None)):
                    self._refresh_audio_device_map(allow_scan=False)
                self.dropdown_audio_device.setProperty("audio_device_id", audio_dev_id)
                dev_lbl = getattr(self, '_audio_device_label_by_id', {}).get(
                    audio_dev_id,
                    self.txt("opt_audio_device_auto", "Auto (System Default)")
                )
                self.dropdown_audio_device.setText(dev_lbl)
        except Exception:
            pass

        view_mode = _g('view_mode', 'segmented')
        if hasattr(self, 'combo_view') and self.combo_view is not None:
            self.combo_view.options_list = [self.txt("opt_continuous_flow"), self.txt("opt_segmented_blocks")]
            self.combo_view.setProperty("view_mode_key", view_mode)
        self._safe_set('combo_view', self.txt("opt_segmented_blocks") if view_mode == 'segmented' else self.txt("opt_continuous_flow"), 'setText')
        if hasattr(self, '_update_chunking_availability'):
            self._update_chunking_availability(view_mode == 'segmented', animated=False)

        lmb_mode = _g('mouse_lmb_mode', 'text')
        if lmb_mode not in ('text', 'box', 'brush'):
            lmb_mode = 'text'
        if hasattr(self, 'combo_mouse_lmb') and self.combo_mouse_lmb is not None:
            self.combo_mouse_lmb.setProperty("mouse_mode_key", lmb_mode)
            lmb_map = {'text': self.txt("opt_mouse_text"), 'box': self.txt("opt_mouse_box"), 'brush': self.txt("opt_mouse_brush")}
            self._safe_set('combo_mouse_lmb', lmb_map.get(lmb_mode, self.txt("opt_mouse_text")), 'setText')

        sens_key = str(_g('algo_standalone_sensitivity', 'balanced') or 'balanced').strip().lower()
        if sens_key not in ('conservative', 'balanced', 'aggressive'):
            sens_key = 'balanced'
        if hasattr(self, 'combo_standalone_sensitivity') and self.combo_standalone_sensitivity is not None:
            sens_map = {
                'conservative': self.txt("opt_sens_conservative"),
                'balanced': self.txt("opt_sens_balanced"),
                'aggressive': self.txt("opt_sens_aggressive"),
            }
            self.combo_standalone_sensitivity.options_list = [
                sens_map['conservative'], sens_map['balanced'], sens_map['aggressive']
            ]
            self.combo_standalone_sensitivity.setProperty("sensitivity_key", sens_key)
            self._safe_set('combo_standalone_sensitivity', sens_map[sens_key], 'setText')

        self._safe_set('combo_font', _g('editor_font_family', config.UI_FONT_NAME), 'setText')
        self._safe_set('spin_fsize', _g('editor_font_size', 12), 'setValue')
        self._safe_set('spin_lheight', _g('editor_line_height', 7), 'setValue')

        # Fixed: Always on top belongs to Basic mode too, so restore regardless of is_basic!
        self._safe_set('chk_ontop', bool(_g('always_on_top', False)), 'setChecked')

        restored_mode = str(_g('ui_scale_mode', 'auto')).strip().lower()
        self._ui_scale_mode = restored_mode if restored_mode in ('auto', 'manual') else 'auto'
        restored_os = int(config.detect_os_scale_pct(self.screen()))
        restored_pct = restored_os if self._ui_scale_mode == 'auto' else int(_g('ui_scale_pct', restored_os))
        self._updating_scale_slider = True
        try:
            self._safe_set('slider_ui_scale', max(config.UI_SCALE_MIN, min(config.UI_SCALE_MAX, restored_pct)), 'setValue')
        finally:
            self._updating_scale_slider = False
        if hasattr(self, '_refresh_scale_label') and callable(self._refresh_scale_label):
            self._refresh_scale_label(restored_pct, self._ui_scale_mode == 'auto')

        self.current_custom_markers = _g('custom_markers', [])
        sc_state = dict(_g('shortcuts', {}) or {})
        self._pending_shortcuts = dict(sc_state)

        try:
            for k, v in sc_state.items():
                if k in getattr(self, 'shortcut_inputs', {}):
                    self.shortcut_inputs[k].set_sequence(v)
        except RuntimeError:
            pass

        try:
            if hasattr(self, '_markers_layout') and self._markers_layout is not None:
                self._refresh_markers_list()
        except Exception:
            pass

        try:
            for k, v in sc_state.items():
                if k in getattr(self, 'custom_marker_shortcut_inputs', {}):
                    self.custom_marker_shortcut_inputs[k].set_sequence(v)
        except RuntimeError:
            pass

        self._check_shortcut_conflicts()

        self._safe_set('chk_sync_davinci', _g('sync_davinci_chapter', True), 'setChecked')
        self._safe_set('tgl_xml_preserve_track_order', _g('xml_preserve_track_order', config.DEFAULT_SETTINGS['xml_preserve_track_order']), 'setChecked')
        asm_method = str(_g('timeline_assembly_method', '')).strip().lower()
        force_xml = (asm_method == 'xml') if asm_method in ('xml', 'drt') else bool(_g('force_xml_assembly', config.DEFAULT_SETTINGS['force_xml_assembly']))
        # INVARIANT: Resolve Free 21.1+ always forces XML and keeps DRT locked disabled.
        is_free_21_1 = bool(getattr(self, '_is_resolve_free_21_1', False))
        if is_free_21_1:
            force_xml = True
        self._safe_set('tgl_force_xml_assembly', force_xml, 'setChecked')
        if is_free_21_1 and hasattr(self, 'w_assembly_selector') and self.w_assembly_selector is not None:
            self.w_assembly_selector.set_drt_disabled(True, self.txt("tt_assembly_drt_disabled_free"))
            self.w_assembly_selector.set_mode("xml")
        if hasattr(self, '_update_linking_availability'):
            self._update_linking_availability(force_xml, animated=False)
        self._safe_set('tgl_link_av_clips', _g('link_av_clips', config.DEFAULT_SETTINGS['link_av_clips']), 'setChecked')
        self._safe_set('tgl_link_all_cut_tracks', _g('link_all_cut_tracks', config.DEFAULT_SETTINGS['link_all_cut_tracks']), 'setChecked')
        proxy_on = bool(_g('resolve_render_timeline_proxy', config.DEFAULT_SETTINGS['resolve_render_timeline_proxy']))
        self._safe_set('tgl_resolve_render_timeline_proxy', proxy_on, 'setChecked')
        if hasattr(self, 'dropdown_proxy_res') and hasattr(self, '_proxy_res_key_to_label'):
            res_k = str(_g('resolve_proxy_resolution', config.DEFAULT_SETTINGS['resolve_proxy_resolution']) or '360p').lower()
            self.dropdown_proxy_res.setText(self._proxy_res_key_to_label.get(res_k, self._proxy_res_key_to_label['360p']))
        if hasattr(self, 'dropdown_proxy_codec') and hasattr(self, '_proxy_codec_key_to_label'):
            cod_k = str(_g('resolve_proxy_codec', config.DEFAULT_SETTINGS['resolve_proxy_codec']) or 'auto').lower()
            self.dropdown_proxy_codec.setText(self._proxy_codec_key_to_label.get(cod_k, self._proxy_codec_key_to_label['auto']))
        if hasattr(self, '_update_proxy_options_availability'):
            self._update_proxy_options_availability(proxy_on, animated=False)
        file_proxy_on = bool(_g('file_mode_proxy_enabled', config.DEFAULT_SETTINGS['file_mode_proxy_enabled']))
        self._safe_set('tgl_file_mode_proxy', file_proxy_on, 'setChecked')
        if hasattr(self, 'dropdown_file_proxy_threshold') and hasattr(self, '_file_proxy_thresh_key_to_label'):
            fthr_k = str(_g('file_mode_proxy_threshold', config.DEFAULT_SETTINGS['file_mode_proxy_threshold']) or 'above_1080p').lower()
            self.dropdown_file_proxy_threshold.setText(self._file_proxy_thresh_key_to_label.get(fthr_k, self._file_proxy_thresh_key_to_label['above_1080p']))
        if hasattr(self, 'dropdown_file_proxy_res') and hasattr(self, '_file_proxy_res_key_to_label'):
            fres_k = str(_g('file_mode_proxy_resolution', config.DEFAULT_SETTINGS['file_mode_proxy_resolution']) or '360p').lower()
            self.dropdown_file_proxy_res.setText(self._file_proxy_res_key_to_label.get(fres_k, self._file_proxy_res_key_to_label['360p']))
        if hasattr(self, '_update_file_proxy_options_availability'):
            self._update_file_proxy_options_availability(file_proxy_on, animated=False)
        if hasattr(self, 'dropdown_project_library_max_projects') and hasattr(self, '_proj_lib_limit_val_to_label'):
            raw_pl_lim = _g('project_library_max_projects', config.DEFAULT_SETTINGS.get('project_library_max_projects', 20))
            try:
                pl_lim = 20 if isinstance(raw_pl_lim, bool) else int(raw_pl_lim)
            except (TypeError, ValueError):
                pl_lim = 20
            self.dropdown_project_library_max_projects.setText(
                self._proj_lib_limit_val_to_label.get(pl_lim, self._proj_lib_limit_val_to_label.get(20, '20'))
            )
        if hasattr(self, '_refresh_project_library_usage'):
            self._refresh_project_library_usage()
        self._safe_set('tgl_timestamp_precise', _g('timestamp_precise', config.DEFAULT_SETTINGS['timestamp_precise']), 'setChecked')
        self._safe_set('tgl_show_panel_headers', _g('show_panel_headers', True), 'setChecked')
        auto_chk = bool(_g('auto_check_updates', True))
        self._safe_set('tgl_auto_check_updates', auto_chk, 'setChecked')
        self._safe_set('tgl_auto_update_on_start', bool(_g('auto_update_on_start', False)) if auto_chk else False, 'setChecked')
        self._safe_set('tgl_update_include_beta', bool(_g('update_include_beta', False)), 'setChecked')
        if hasattr(self, '_update_auto_update_availability'):
            self._update_auto_update_availability(auto_chk, animated=False)
        if hasattr(self, '_sync_ver_card_state') and callable(self._sync_ver_card_state):
            cur_st = self._lbl_ver_status.text() if hasattr(self, '_lbl_ver_status') else ""
            if (not auto_chk) or (cur_st in (self.txt("msg_updates_disabled"), "...")):
                self._sync_ver_card_state(auto_chk)

        self._model_manually_selected = bool(_g('model_manually_selected', False))
        model_val = self._normalize_model_key(_g('model', 'large-v3'))
        if not self._model_manually_selected:
            try:
                rec_fn = getattr(self.engine, 'get_recommended_whisper_model', None)
                if callable(rec_fn):
                    rec_val = rec_fn()
                    if isinstance(rec_val, str) and rec_val.strip():
                        model_val = self._normalize_model_key(rec_val)
            except Exception:
                pass
        if hasattr(self, 'dropdown_model') and self.dropdown_model is not None:
            self.dropdown_model.setProperty("model_key", model_val)
            self._safe_set('dropdown_model', self._model_display_text(model_val), 'setText')

        dev_val = _g('device', 'Auto').upper()
        if dev_val == 'AUTO':
            dev_val = 'Auto'
        self._safe_set('dropdown_device', dev_val, 'setText')
        self._update_cpu_warning_banner(dev_val)
        self._update_model_status_label(model_key=model_val, device_text=dev_val)

        if hasattr(self, 'dropdown_multilingual_fallback') and self.dropdown_multilingual_fallback is not None:
            from engine.language_id import resolve_default_fallback_language
            fb_manual = bool(_g('multilingual_fallback_manual', False))
            self._multilingual_fallback_manual = fb_manual
            eff_fb_code = resolve_default_fallback_language({
                'gui_lang': _g('gui_lang', 'en'),
                'multilingual_fallback_lang': _g('multilingual_fallback_lang', ''),
                'multilingual_fallback_manual': fb_manual,
            })
            self.dropdown_multilingual_fallback.setProperty("fallback_lang_code", eff_fb_code if fb_manual else "")
            self.dropdown_multilingual_fallback.blockSignals(True)
            self.dropdown_multilingual_fallback.setText(config.SUPPORTED_LANGUAGES.get(eff_fb_code, 'English'))
            self.dropdown_multilingual_fallback.blockSignals(False)
        if hasattr(self, '_sync_multilingual_fallback_visibility'):
            try:
                self._sync_multilingual_fallback_visibility(prefs=state, device_text=dev_val)
            except Exception:
                pass

        if include_advanced or (include_advanced is None and not is_basic):
            self._safe_set('dropdown_compute', _g('ai_compute_type', 'Auto'), 'setText')
            self._safe_set('textedit_prompt', _g('ai_initial_prompt', ''), 'setPlainText')
            self._safe_set('spin_chunk_max', _g('chunk_max_words', 15), 'setValue')
            self._safe_set('spin_chunk_look', _g('chunk_lookahead', 3), 'setValue')
            self._safe_set('spin_chunk_min', _g('chunk_min_chars', 7), 'setValue')
            self._safe_set('chk_vad_filter', _g('ai_vad_filter', False), 'setChecked')
            self._safe_set('spin_beam_size', _g('ai_beam_size', 1), 'setValue')
            self._safe_set('spin_temperature', _g('ai_temperature', 0.0), 'setValue')
            self._safe_set('chk_condition_prev', _g('ai_condition_on_prev', False), 'setChecked')
            self._safe_set('spin_logprob', _g('ai_logprob_threshold', -0.8), 'setValue')
            self._safe_set('spin_no_speech', _g('ai_no_speech_threshold', 0.7), 'setValue')
            self._safe_set('spin_patience', _g('ai_patience', 1.0), 'setValue')
            self._safe_set('spin_compression', _g('ai_compression_ratio_threshold', 2.4), 'setValue')
            self._safe_set('spin_no_repeat', _g('ai_no_repeat_ngram_size', 0), 'setValue')
            self._safe_set('spin_length_penalty', _g('ai_length_penalty', 1.0), 'setValue')
            self._safe_set('spin_repetition_penalty', _g('ai_repetition_penalty', 1.0), 'setValue')
            self._safe_set('spin_fuzzy', _g('algo_fuzzy_threshold', config.DEFAULT_SETTINGS.get('algo_fuzzy_threshold', 75)), 'setValue')
            self._safe_set('spin_lookahead', _g('algo_retake_lookahead', 80), 'setValue')
            self._safe_set('spin_penalty', _g('algo_distance_penalty', 2.0), 'setValue')
            self._safe_set('spin_anchor', _g('algo_anchor_depth', 3), 'setValue')
            self._safe_set('tgl_silence_auto_thresh', bool(_g('silence_auto_threshold', True)), 'setChecked')
            self._safe_set('tgl_silence_vad_guard', bool(_g('silence_vad_guard', True)), 'setChecked')
            self._safe_set('spin_silence_thresh', _g('silence_threshold_db', -42.0), 'setValue')
            if hasattr(self, '_update_silence_thresh_availability'):
                self._update_silence_thresh_availability(bool(_g('silence_auto_threshold', True)), animated=False)
            self._safe_set('spin_silence_pad', _g('ui_spin_pad', 0.1), 'setValue')
            self._safe_set('spin_silence_min_dur', _g('silence_min_dur', 0.2), 'setValue')

    def _apply_settings(self):
        old_prefs = self.engine.load_preferences() or {}
        new_prefs = self._get_current_state_dict()

        selected_device = new_prefs.get('device', 'auto')
        selected_compute = new_prefs.get('ai_compute_type', 'Auto')
        old_compute = old_prefs.get('ai_compute_type', 'Auto')
        old_device = old_prefs.get('device', 'auto')

        compute_changed = (selected_compute != old_compute) or (selected_device != old_device)
        if selected_compute.lower() != 'auto' and compute_changed:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                is_supported = self.engine.verify_hardware_compute(selected_device, selected_compute)
            finally:
                QApplication.restoreOverrideCursor()

            if not is_supported:
                _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, self.txt('msg_compute_fail_title'), self.txt('msg_compute_fail_desc'), self.txt('btn_close')).exec()
                return

        _defs = dict(getattr(config, 'DEFAULT_USER_DATA', {}))
        _defs.update(getattr(config, 'DEFAULT_SETTINGS', {}))
        restart_needed = any(
            new_prefs.get(k) != old_prefs.get(k, _defs.get(k))
            for k in config.RESTART_REQUIRED_KEYS
            if k in new_prefs
        )

        self.engine.save_preferences(new_prefs)
        self.initial_prefs = self.engine.load_preferences() or {}
        self._initial_state = self._get_current_state_dict()

        main_win = self._get_main_window()

        if 'project_library_max_projects' in new_prefs:
            lib = getattr(self, '_get_project_library', lambda: None)()
            if lib is not None and hasattr(lib, 'prune_to_limit'):
                try:
                    raw_lim = new_prefs.get('project_library_max_projects', 20)
                    new_lim = 20 if isinstance(raw_lim, bool) else int(raw_lim)
                    protected_ids = getattr(self, '_get_active_project_ids', lambda: set())()
                    lib.prune_to_limit(new_lim, protected_ids=protected_ids)
                except Exception:
                    pass
            if hasattr(self, '_refresh_project_library_usage'):
                self._refresh_project_library_usage()

        if main_win and hasattr(main_win, '_sync_multilingual_ui'):
            try:
                main_win._sync_multilingual_ui(animated=False)
            except Exception:
                pass

        if main_win and hasattr(main_win, 'audio_preview') and main_win.audio_preview:
            if new_prefs.get('audio_output_device', 'auto') != old_prefs.get('audio_output_device', 'auto'):
                target_audio_dev = new_prefs.get('audio_output_device', 'auto')
                self._pending_audio_device_rebind = target_audio_dev
                if not getattr(self, '_defer_audio_rebind_until_close', False):
                    ap_ref = main_win.audio_preview
                    def _deferred_rebind(preview=ap_ref, dev=target_audio_dev):
                        if _is_valid_qobj(preview):
                            try:
                                preview.apply_audio_output_device(dev, force_rebind=True)
                            except Exception:
                                pass
                    self._pending_audio_device_rebind = None
                    QTimer.singleShot(0, _deferred_rebind)

        if main_win and hasattr(main_win, 'text_canvas'):
            main_win.text_canvas.invalidate_font_cache()
            main_win.text_canvas._calculate_layout()
            main_win.text_canvas.update()

        if main_win and hasattr(main_win, 'update_silence_panel_ranges'):
            main_win.update_silence_panel_ranges()

        if main_win and hasattr(main_win, 'set_panel_headers_visible'):
            main_win.set_panel_headers_visible(new_prefs.get('show_panel_headers', True))

        if main_win and hasattr(main_win, 'w_track_options'):
            try:
                main_win.w_track_options.load_config()
            except Exception:
                pass

        if main_win and hasattr(main_win, '_apply_dynamic_shortcuts'):
            try:
                main_win._apply_dynamic_shortcuts()
            except Exception:
                pass

        aot_changed = new_prefs.get('always_on_top', False) != bool(old_prefs.get('always_on_top', False))
        if aot_changed:
            is_top = bool(new_prefs.get('always_on_top'))
            if main_win:
                if hasattr(main_win, '_apply_always_on_top'):
                    main_win._apply_always_on_top(is_top)
                else:
                    main_win.setWindowFlag(Qt.WindowStaysOnTopHint, is_top)
                    main_win.show()
            self.set_always_on_top_state(is_top)

        new_mode = str(new_prefs.get('ui_scale_mode', 'auto')).strip().lower()
        if new_mode not in ('auto', 'manual'):
            new_mode = 'auto'
        new_pct = int(new_prefs.get('ui_scale_pct', 100))
        old_mode = str(old_prefs.get('ui_scale_mode', 'auto')).strip().lower()
        old_pct = int(old_prefs.get('ui_scale_pct', 100))
        scale_changed = (
            (new_mode != old_mode)
            or (new_mode == 'manual' and new_pct != old_pct)
            or (new_mode != getattr(config, 'UI_SCALE_MODE', 'auto'))
            or (new_mode == 'manual' and new_pct != int(getattr(config, 'UI_SCALE_PERCENT', 100)))
        )
        if scale_changed:
            self._apply_live_ui_scale(new_mode, None if new_mode == 'auto' else new_pct)

        # Clean property-based Saved! feedback (keeps rounded corners & bold font!)
        if hasattr(self, 'btn_apply') and self.btn_apply is not None:
            btn_ref = self.btn_apply
            btn_ref.setText(self.txt("txt_saved"))
            btn_ref.setProperty("saved", True)
            btn_ref.style().unpolish(btn_ref)
            btn_ref.style().polish(btn_ref)

            def restore_btn(b=btn_ref):
                if not (_is_valid_qobj(self) and _is_valid_qobj(b)):
                    return
                try:
                    if getattr(self, 'btn_apply', None) is b:
                        b.setText(self.txt("btn_apply"))
                        b.setProperty("saved", False)
                        b.style().unpolish(b)
                        b.style().polish(b)
                except RuntimeError:
                    pass
            QTimer.singleShot(1500, restore_btn)

        if restart_needed:
            lang = old_prefs.get('gui_lang', 'en')
            target = config.TRANS.get(lang, config.TRANS['en'])
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
                self,
                target.get('tool_settings', 'Settings'),
                target.get('msg_restart_required', 'Changes applied. Full effect will be visible on next launch.'),
                target.get('btn_ok', 'OK')
            ).exec()

    def _compute_unsaved_diff(self):
        """Returns (diff_dict, new_prefs) comparing current UI state against initial snapshot."""
        old_prefs = getattr(self, '_initial_state', self.engine.load_preferences() or {})
        new_prefs = self._get_current_state_dict()
        diff = {}
        for k, new_val in new_prefs.items():
            if k in ('ui_scale_mode', 'ui_scale_pct', 'model_manually_selected', 'multilingual_fallback_manual'):
                continue
            old_val = old_prefs.get(k)
            if old_val is None:
                old_val = config.DEFAULT_SETTINGS.get(k)
                if old_val is None:
                    if k == 'app_icon': old_val = 'default'
                    elif k == 'gui_lang': old_val = 'en'
                    elif k == 'hidden_panels': old_val = []
                    elif k == 'custom_markers': old_val = []

            if k == 'shortcuts':
                old_dict = old_val if isinstance(old_val, dict) else {}
                for sub_k, sub_new in new_val.items():
                    sub_old = old_dict.get(sub_k, '')
                    if sub_old != sub_new:
                        diff[f"shortcuts.{sub_k}"] = (sub_old, sub_new)
            else:
                is_different = False
                if isinstance(old_val, (int, float)) and isinstance(new_val, (int, float)):
                    if abs(float(old_val) - float(new_val)) > 1e-5:
                        is_different = True
                elif str(new_val) != str(old_val) and new_val != old_val:
                    try:
                        if abs(float(old_val) - float(new_val)) < 1e-5:
                            is_different = False
                        else:
                            is_different = True
                    except (ValueError, TypeError):
                        is_different = True
                if is_different:
                    diff[k] = (old_val, new_val)

        old_mode = str(old_prefs.get('ui_scale_mode', 'auto')).strip().lower()
        new_mode = str(new_prefs.get('ui_scale_mode', 'auto')).strip().lower()
        old_pct = int(old_prefs.get('ui_scale_pct', 100))
        new_pct = int(new_prefs.get('ui_scale_pct', 100))
        if new_mode == 'auto':
            if old_mode != 'auto':
                badge = self.txt('ui_scale_system_badge')
                if badge == 'ui_scale_system_badge':
                    badge = 'System'
                cur_os = int(config.detect_os_scale_pct(self.screen()))
                diff['ui_scale_mode'] = (f"{old_pct}%", f"{cur_os}% ({badge})")
        elif old_mode != 'manual' or new_pct != old_pct:
            diff['ui_scale_pct'] = (old_pct, f"{new_pct}%")

        return diff, new_prefs

    def has_unsaved_changes(self) -> bool:
        try:
            diff, _ = self._compute_unsaved_diff()
            return bool(diff)
        except Exception:
            return False

    def reject(self):
        diff, new_prefs = self._compute_unsaved_diff()
        if diff:
            key_name_map = {
                'shortcuts': f"{self.txt('tab_shortcuts')}",
                'gui_lang': f"{self.txt('tab_general')}: {self.txt('lbl_language')}",
                'app_icon': f"{self.txt('tab_general')}: {self.txt('lbl_app_icon')}",
                'settings_view_mode': f"{self.txt('tab_general')}: {self.txt('lbl_view_mode')}",
                'show_panel_headers': f"{self.txt('tab_general')}: {self.txt('lbl_show_panel_headers')}",
                'auto_check_updates': f"{self.txt('tab_general')}: {self.txt('lbl_auto_check_updates')}",
                'auto_update_on_start': f"{self.txt('tab_general')}: {self.txt('lbl_auto_update_on_start')}",
                'update_include_beta': f"{self.txt('tab_general')}: {self.txt('lbl_update_include_beta')}",

                'ui_scale_mode': f"{self.txt('tab_appearance')}: {self.txt('lbl_ui_scaling')}",
                'ui_scale_pct': f"{self.txt('tab_appearance')}: {self.txt('lbl_ui_scaling')}",
                'always_on_top': f"{self.txt('tab_appearance')}: {self.txt('lbl_always_on_top')}",
                'editor_font_family': f"{self.txt('tab_appearance')}: {self.txt('lbl_transcript_font')}",
                'editor_font_size': f"{self.txt('tab_appearance')}: {self.txt('lbl_font_size_pt')}",
                'editor_line_height': f"{self.txt('tab_appearance')}: {self.txt('lbl_line_spacing_px')}",

                'view_mode': f"{self.txt('tab_editor')}: {self.txt('lbl_display_mode')}",
                'mouse_lmb_mode': f"{self.txt('tab_editor')}: {self.txt('lbl_mouse_lmb_mode')}",
                'chunk_max_words': f"{self.txt('tab_editor')}: {self.txt('lbl_chunk_max_words')}",
                'chunk_lookahead': f"{self.txt('tab_editor')}: {self.txt('lbl_chunk_lookahead')}",
                'chunk_min_chars': f"{self.txt('tab_editor')}: {self.txt('lbl_chunk_min_chars')}",
                'timestamp_precise': f"{self.txt('tab_editor')}: {self.txt('lbl_timestamp_precise')}",

                'force_xml_assembly': f"{self.txt('tab_davinci')}: {self.txt('lbl_assembly_method')}",
                'timeline_assembly_method': f"{self.txt('tab_davinci')}: {self.txt('lbl_assembly_method')}",
                'xml_preserve_track_order': f"{self.txt('tab_davinci')}: {self.txt('lbl_xml_preserve_track_order')}",
                'link_av_clips': f"{self.txt('tab_davinci')}: {self.txt('lbl_link_av_clips')}",
                'link_all_cut_tracks': f"{self.txt('tab_davinci')}: {self.txt('lbl_link_all_cut_tracks')}",
                'sync_davinci_chapter': f"{self.txt('tab_davinci')}: {self.txt('chk_sync_davinci')}",
                'resolve_render_timeline_proxy': f"{self.txt('tab_davinci')}: {self.txt('lbl_resolve_render_timeline_proxy')}",
                'resolve_proxy_resolution': f"{self.txt('tab_davinci')}: {self.txt('lbl_resolve_proxy_resolution')}",
                'resolve_proxy_codec': f"{self.txt('tab_davinci')}: {self.txt('lbl_resolve_proxy_codec')}",
                'file_mode_proxy_enabled': f"{self.txt('tab_general')}: {self.txt('lbl_file_mode_proxy_enabled')}",
                'file_mode_proxy_threshold': f"{self.txt('tab_general')}: {self.txt('lbl_file_mode_proxy_threshold')}",
                'file_mode_proxy_resolution': f"{self.txt('tab_general')}: {self.txt('lbl_file_mode_proxy_resolution')}",
                'project_library_max_projects': f"{self.txt('tab_general')}: {self.txt('lbl_project_library_max_projects', 'Maximum auto-saved projects')}",
                'audio_output_device': f"{self.txt('tab_general')}: {self.txt('lbl_audio_output_device')}",
                'algo_standalone_sensitivity': f"{self.txt('tab_editor')}: {self.txt('lbl_standalone_sensitivity')}",
                'algo_fuzzy_threshold': f"{self.txt('tab_editor')}: {self.txt('lbl_fuzzy_threshold', 'Fuzzy match threshold')}",
                'algo_retake_lookahead': f"{self.txt('tab_editor')}: {self.txt('lbl_retake_lookahead', 'Retake lookahead')}",
                'algo_distance_penalty': f"{self.txt('tab_editor')}: {self.txt('lbl_distance_penalty', 'Distance penalty')}",
                'algo_anchor_depth': f"{self.txt('tab_editor')}: {self.txt('lbl_anchor_depth', 'Anchor depth')}",
                'custom_markers': f"{self.txt('tab_custom_markers')}: {self.txt('sec_dav_markers')}",

                'model': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_ai_model')}",
                'device': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_device')}",
                'multilingual_fallback_lang': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_multilingual_fallback')}",
                'ai_compute_type': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_compute_type')}",
                'silence_auto_threshold': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_auto_silence_threshold')}",
                'silence_vad_guard': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_silence_vad_guard')}",
                'silence_threshold_db': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_silence_threshold_db')}",
                'ui_spin_pad': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_padding_s')}",
                'silence_min_dur': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_min_silence_dur')}",
                'ai_initial_prompt': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_initial_prompt')}",
                'ai_vad_filter': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_vad_filter')}",
                'ai_condition_on_prev': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_condition_prev')}",
                'ai_beam_size': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_beam_size')}",
                'ai_temperature': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_temperature')}",
                'ai_logprob_threshold': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_logprob')}",
                'ai_no_speech_threshold': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_no_speech')}",
                'ai_patience': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_patience')}",
                'ai_compression_ratio_threshold': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_compression_ratio')}",
                'ai_no_repeat_ngram_size': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_no_repeat_ngram')}",
                'ai_length_penalty': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_length_penalty')}",
                'ai_repetition_penalty': f"{self.txt('tab_ai_engine')}: {self.txt('lbl_repetition_penalty')}",

                'telemetry_opt_in': f"{self.txt('tab_about')}: {self.txt('chk_telemetry_opt_in')}",
                'telemetry_geo': f"{self.txt('tab_about')}: {self.txt('chk_telemetry_geo')}",
                'auto_crash_report': f"{self.txt('tab_about')}: {self.txt('chk_auto_crash_report')}",
            }

            for diff_k in diff.keys():
                if diff_k.startswith('shortcuts.'):
                    sub_k = diff_k.split('.', 1)[1]
                    if sub_k.startswith('custom_marker_'):
                        m_name = sub_k[len('custom_marker_'):]
                        fmt = self.txt('shortcut_custom_marker_fmt')
                        sub_name = fmt.format(name=m_name) if fmt != 'shortcut_custom_marker_fmt' else f'Switch to "{m_name}" Marker'
                    else:
                        sub_name = self.txt(f"shortcut_{sub_k}")
                        if sub_name == f"shortcut_{sub_k}":
                            sub_name = sub_k.replace('_', ' ').title()
                    key_name_map[diff_k] = f"{self.txt('tab_shortcuts')}: {sub_name}"

            display_diff = dict(diff)
            if 'project_library_max_projects' in display_diff:
                unlim_txt = self.txt('opt_project_library_unlimited', 'Unlimited')
                old_pl, new_pl = display_diff['project_library_max_projects']
                old_fmt = unlim_txt if str(old_pl) == '0' else old_pl
                new_fmt = unlim_txt if str(new_pl) == '0' else new_pl
                display_diff['project_library_max_projects'] = (old_fmt, new_fmt)

            dlg = _dialog_facade('UnsavedChangesDialog', _DefaultUnsavedChangesDialog)(self, display_diff, key_name_map)
            if dlg.exec() == QDialog.Accepted:
                save_needed = False
                for k, action in dlg.decisions.items():
                    if action == 'discard':
                        if k.startswith('shortcuts.'):
                            sub_k = k.split('.', 1)[1]
                            new_prefs['shortcuts'][sub_k] = diff[k][0]
                        elif k in ('ui_scale_mode', 'ui_scale_pct'):
                            snap = getattr(self, '_initial_state', self.engine.load_preferences() or {})
                            new_prefs['ui_scale_mode'] = snap.get('ui_scale_mode', 'auto')
                            new_prefs['ui_scale_pct'] = snap.get('ui_scale_pct', 100)
                        else:
                            new_prefs[k] = diff[k][0]
                    else:
                        save_needed = True

                self._restore_state_dict(new_prefs)
                if save_needed:
                    self._defer_audio_rebind_until_close = True
                    try:
                        self._apply_settings()
                    finally:
                        self._defer_audio_rebind_until_close = False
                self._finish_close(0)
            else:
                return
        else:
            self._finish_close(0)

    def _restore_all_defaults(self):
        msg_box = _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
            self,
            self.txt('msg_restore_title'),
            self.txt('msg_restore_desc'),
            self.txt('btn_yes'),
            self.txt('btn_no'),
            checkbox_text=self.txt('chk_delete_custom_markers'),
            checkbox_checked=False
        )
        if msg_box.exec() == QDialog.Accepted:
            self._ensure_all_pages_built()
            old_prefs = self.engine.load_preferences() or {}
            delete_markers = msg_box.is_checkbox_checked()
            default_state = dict(config.DEFAULT_SETTINGS)
            default_state['gui_lang'] = old_prefs.get('gui_lang', 'en')
            default_state['settings_view_mode'] = old_prefs.get('settings_view_mode', 'basic')
            default_state['shortcuts'] = dict(config.DEFAULT_SETTINGS.get('shortcuts', {}))

            if not delete_markers:
                kept_markers = list(old_prefs.get('custom_markers', []))
                default_state['custom_markers'] = kept_markers
                old_sc = old_prefs.get('shortcuts', {}) or {}
                for m in kept_markers:
                    mk = f"custom_marker_{m.get('name', '')}"
                    if mk in old_sc:
                        default_state['shortcuts'][mk] = old_sc[mk]
            else:
                default_state['custom_markers'] = []
                self.current_custom_markers = []

            self.engine.save_preferences(default_state)

            # Reset user-privacy toggles in user.json without leaking DEFAULT_USER_DATA keys into settings.json
            os_doc = getattr(self.engine, 'os_doc', None)
            if os_doc is not None and hasattr(os_doc, 'set_telemetry_pref'):
                try:
                    os_doc.set_telemetry_pref("telemetry_opt_in", False)
                    os_doc.set_telemetry_pref("telemetry_geo", True)
                    os_doc.set_telemetry_pref("auto_crash_report", True)
                except Exception:
                    pass

            restore_payload = dict(default_state)
            restore_payload['telemetry_opt_in'] = False
            restore_payload['telemetry_geo'] = True
            restore_payload['auto_crash_report'] = True

            self.initial_prefs = self.engine.load_preferences() or {}
            self._restore_state_dict(restore_payload, include_advanced=True)
            if delete_markers:
                self._save_markers_and_refresh_main()
            if hasattr(self, '_initial_state') and isinstance(self._initial_state, dict):
                self._initial_state = self._get_current_state_dict()
            self._apply_live_ui_scale('auto', None)
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, self.txt('msg_title_settings'), self.txt('msg_restart_required'), self.txt('btn_ok')).exec()
            try:
                self._refresh_markers_list()
            except Exception:
                pass

    def _on_export_settings(self):
        import json
        from PySide6.QtWidgets import QFileDialog
        dest, _ = QFileDialog.getSaveFileName(self, self.txt("btn_export_settings"), "badwords_settings.json", "JSON files (*.json)")
        if not dest:
            return
        try:
            self._ensure_all_pages_built()
            user_keys = set(getattr(config, 'DEFAULT_USER_DATA', {}).keys()) | {'telemetry_opt_in', 'telemetry_geo', 'auto_crash_report'}
            merged = dict(config.DEFAULT_SETTINGS)
            disk_prefs = self.engine.load_preferences() or {}
            for k, v in disk_prefs.items():
                if k not in user_keys:
                    merged[k] = v
            cur_state = self._get_current_state_dict()
            for k, v in cur_state.items():
                if k not in user_keys:
                    merged[k] = v

            atomic_write = getattr(getattr(config, 'runtime_data', None), 'atomic_write_json', None)
            if callable(atomic_write):
                atomic_write(dest, merged)
            else:
                with open(dest, 'w', encoding='utf-8') as f:
                    json.dump(merged, f, indent=4, ensure_ascii=False)
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
                self,
                self.txt("msg_settings_export_title"),
                self.txt("msg_settings_export_ok", path=dest),
                self.txt("btn_ok"),
            ).exec()
        except Exception as e:
            from osdoc import log_error
            log_error(f"Export settings failed: {e}")
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
                self,
                self.txt("msg_settings_export_title"),
                self.txt("msg_settings_export_err", error=str(e)),
                self.txt("btn_ok"),
            ).exec()

    def _on_import_settings(self):
        import json
        from PySide6.QtWidgets import QFileDialog
        src, _ = QFileDialog.getOpenFileName(self, self.txt("btn_import_settings"), "", "JSON files (*.json)")
        if not src:
            return
        try:
            with open(src, 'r', encoding='utf-8') as f:
                raw = json.load(f)
        except Exception as e:
            from osdoc import log_error
            log_error(f"Import settings failed: {e}")
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
                self,
                self.txt("msg_settings_import_title"),
                self.txt("msg_settings_import_err", error=str(e)),
                self.txt("btn_ok"),
            ).exec()
            return

        valid_keys = set(getattr(config, 'DEFAULT_SETTINGS', {}).keys()) | {'gui_lang', 'custom_markers', 'shortcuts', 'app_icon'}
        if not isinstance(raw, dict) or not (set(raw.keys()) & valid_keys):
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(self, self.txt("msg_settings_import_title"), self.txt("msg_settings_import_invalid"), self.txt("btn_ok")).exec()
            return

        # INVARIANT: Never import DEFAULT_USER_DATA consent keys into settings.json; telemetry flags belong strictly to user.json.
        user_keys = set(getattr(config, 'DEFAULT_USER_DATA', {}).keys()) | {'telemetry_opt_in', 'telemetry_geo', 'auto_crash_report'}
        clean_cfg = dict(getattr(config, 'DEFAULT_SETTINGS', {}))
        for k, v in raw.items():
            if k not in user_keys:
                clean_cfg[k] = v

        try:
            self.engine.save_preferences(clean_cfg)
            os_doc = getattr(self.engine, 'os_doc', None)
            if os_doc is not None:
                os_doc.settings = dict(clean_cfg)
            self._ensure_all_pages_built()
            self._restore_state_dict(clean_cfg, include_advanced=True)
            self._save_markers_and_refresh_main()
            self._initial_state = self._get_current_state_dict()
        except Exception as e:
            from osdoc import log_error
            log_error(f"Apply imported settings failed: {e}")
            _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
                self,
                self.txt("msg_settings_import_title"),
                self.txt("msg_settings_import_err", error=str(e)),
                self.txt("btn_ok"),
            ).exec()
            return

        lang = (self.engine.load_preferences() or {}).get('gui_lang', clean_cfg.get('gui_lang', 'en'))
        target = config.TRANS.get(lang, config.TRANS['en'])
        _dialog_facade('CustomMsgBox', _DefaultCustomMsgBox)(
            self,
            target.get('msg_settings_import_title', target.get('msg_title_language_changed', 'Import Settings')),
            target.get('msg_settings_import_ok', target.get('msg_restart_lang', 'Settings imported. Please restart BadWords to apply all changes.')),
            target.get('btn_ok', 'OK')
        ).exec()
        self.reject()
