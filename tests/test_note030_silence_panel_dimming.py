#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Note #030:
  - JumpSlider offscreen layer compositing so dimmed white dot has zero track bleed-through
  - Frame-0 opacity smoothness when disabling JumpSlider / ReloadButton before fade-out
  - ReloadButton inside QFrame#ActivityPanel keeping visible border and single-dimmed icon
  - Silence panel lower options container & stats label syncing with saved prefs, _bind_prefs,
    _on_fs_finished, _on_analysis_finished, hidden-widget snaps, and showEvent auto-healing
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QFrame, QGraphicsOpacityEffect, QVBoxLayout, QWidget

import config
from gui.panels.silence_panel import build_silence_panel
from gui.utils import _txt
from gui.widgets.buttons import ReloadButton
from gui.widgets.sliders import JumpSlider


def _make_fake_win(prefs: dict):
    class _FakeWin(QWidget):
        def __init__(self, p):
            super().__init__()
            self.lang = "en"
            self.engine = MagicMock()
            self.engine.load_preferences.return_value = dict(p)
            self.saved = {}
            self._pin_buttons = {}
            self._settings_dialog = None
            self._restoring_favorites = False

        def txt(self, key, default=None):
            return _txt("en", key, default or key)

        def _create_info_icon(self, _key):
            return QWidget()

        def _save_single_pref(self, k, v):
            self.saved[k] = v

        def _save_silence_toggles_prefs(self):
            self.saved["ui_tgl_silence_cut"] = self.tgl_silence_cut.isChecked()
            self.saved["ui_tgl_silence_mark"] = self.tgl_silence_mark.isChecked()

        def _trigger_silence_recompute(self):
            pass

        def _refresh_cut_preview(self):
            pass

    return _FakeWin(prefs)


def _grab_image(widget: QWidget):
    return widget.grab().toImage()


class TestNote030SilencePanelDimming(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_01_jump_slider_solid_white_dot_zero_bleedthrough(self):
        # (a) JumpSlider dimmed via set_opacity(0.35) + setEnabled(False)
        host_a = QWidget()
        host_a.setFixedSize(200, 30)
        host_a.setStyleSheet("background-color: #212121;")
        lay_a = QVBoxLayout(host_a)
        lay_a.setContentsMargins(10, 5, 10, 5)
        slider_a = JumpSlider(Qt.Horizontal, host_a)
        slider_a.setRange(0, 100)
        slider_a.setValue(50)
        slider_a.setFixedWidth(180)
        slider_a.set_opacity(0.35)
        slider_a.setEnabled(False)
        lay_a.addWidget(slider_a)
        host_a.show()
        self.app.processEvents()

        # (b) Enabled JumpSlider at 1.0 inside container with QGraphicsOpacityEffect(0.35)
        host_b = QWidget()
        host_b.setFixedSize(200, 30)
        host_b.setStyleSheet("background-color: #212121;")
        lay_b = QVBoxLayout(host_b)
        lay_b.setContentsMargins(10, 5, 10, 5)
        inner_b = QWidget(host_b)
        inner_b.setStyleSheet("background: transparent;")
        inner_lay_b = QVBoxLayout(inner_b)
        inner_lay_b.setContentsMargins(0, 0, 0, 0)
        eff_b = QGraphicsOpacityEffect(inner_b)
        eff_b.setOpacity(0.35)
        inner_b.setGraphicsEffect(eff_b)
        slider_b = JumpSlider(Qt.Horizontal, inner_b)
        slider_b.setRange(0, 100)
        slider_b.setValue(50)
        slider_b.setFixedWidth(180)
        inner_lay_b.addWidget(slider_b)
        lay_b.addWidget(inner_b)
        host_b.show()
        self.app.processEvents()

        img_a = _grab_image(host_a)
        img_b = _grab_image(host_b)

        # Slider is 180px wide starting at x=10; 50% -> dot_x = 10 + 90 = 100; cy = 15
        dot_x = 100
        cy = host_a.height() // 2
        c_a = QColor(img_a.pixel(dot_x, cy))
        c_b = QColor(img_b.pixel(dot_x, cy))

        # Neutral grey center (zero green #1ed760 or dark #383838 track bleed-through)
        self.assertLessEqual(abs(c_a.red() - c_a.green()), 2, f"Green bleed in dot center: {c_a}")
        self.assertLessEqual(abs(c_a.green() - c_a.blue()), 2, f"Blue bleed in dot center: {c_a}")

        # Matches QGraphicsOpacityEffect(0.35) reference within <= 3 per RGB channel
        self.assertLessEqual(abs(c_a.red() - c_b.red()), 3, f"Red mismatch: {c_a} vs {c_b}")
        self.assertLessEqual(abs(c_a.green() - c_b.green()), 3, f"Green mismatch: {c_a} vs {c_b}")
        self.assertLessEqual(abs(c_a.blue() - c_b.blue()), 3, f"Blue mismatch: {c_a} vs {c_b}")

        # Top/center/bottom interior pixels of the dot on slider_a are uniform (no stripe)
        c_top = QColor(img_a.pixel(dot_x, cy - 2))
        c_bot = QColor(img_a.pixel(dot_x, cy + 2))
        self.assertLessEqual(abs(c_a.red() - c_top.red()), 3, f"Top interior differs: {c_a} vs {c_top}")
        self.assertLessEqual(abs(c_a.red() - c_bot.red()), 3, f"Bottom interior differs: {c_a} vs {c_bot}")

        host_a.close()
        host_b.close()

    def test_02_frame0_animation_smoothness_no_snap_when_explicit_opacity_set(self):
        # JumpSlider: set_opacity(1.0) + setEnabled(False) must stay at 1.0 (no snap to 0.35)
        host = QWidget()
        host.setFixedSize(220, 80)
        host.setStyleSheet("background-color: #212121;")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(10, 5, 10, 5)

        s_explicit = JumpSlider(Qt.Horizontal, host)
        s_explicit.setRange(0, 100)
        s_explicit.setValue(50)
        s_explicit.setFixedWidth(180)
        s_explicit.set_opacity(1.0)
        s_explicit.setEnabled(False)

        s_fresh_disabled = JumpSlider(Qt.Horizontal, host)
        s_fresh_disabled.setRange(0, 100)
        s_fresh_disabled.setValue(50)
        s_fresh_disabled.setFixedWidth(180)
        s_fresh_disabled.setEnabled(False)

        lay.addWidget(s_explicit)
        lay.addWidget(s_fresh_disabled)
        host.show()
        self.app.processEvents()

        img_exp = _grab_image(s_explicit)
        img_dis = _grab_image(s_fresh_disabled)

        dot_x = s_explicit.width() // 2
        cy = s_explicit.height() // 2
        c_exp = QColor(img_exp.pixel(dot_x, cy))
        c_dis = QColor(img_dis.pixel(dot_x, cy))

        # Explicit 1.0 stays bright white (> 240), fresh disabled snaps to dimmed (~110)
        self.assertGreater(c_exp.red(), 240, f"Expected full white at frame 0, got {c_exp}")
        self.assertLess(c_dis.red(), 140, f"Expected fresh disabled slider to dim, got {c_dis}")

        # ReloadButton: set_opacity(1.0) + setEnabled(False) stays at 1.0 (no snap to 0.35)
        btn_exp = ReloadButton(size=28, parent=host)
        btn_exp.set_opacity(1.0)
        btn_exp.setEnabled(False)
        btn_fresh = ReloadButton(size=28, parent=host)
        btn_fresh.setEnabled(False)
        lay.addWidget(btn_exp)
        lay.addWidget(btn_fresh)
        self.app.processEvents()

        b_exp_img = _grab_image(btn_exp)
        b_fresh_img = _grab_image(btn_fresh)
        # Border pixel at top-center (x=width//2, y=0)
        bx = btn_exp.width() // 2
        bc_exp = QColor(b_exp_img.pixel(bx, 0))
        bc_fresh = QColor(b_fresh_img.pixel(bx, 0))
        self.assertGreater(bc_exp.red(), bc_fresh.red() + 8,
                           f"Expected explicit-1.0 ReloadButton border brighter than disabled: {bc_exp} vs {bc_fresh}")

        host.close()

    def test_03_reload_button_inside_activity_panel_border_and_dimming(self):
        fw = _make_fake_win({
            "ui_tgl_silence_cut": True,
            "silence_auto_threshold": True,
            "panel_silence_threshold_db": -42.0,
            "silence_min_dur": 0.2,
        })
        panel = build_silence_panel(fw)
        panel.show()
        panel.resize(max(panel.width(), 360), max(panel.sizeHint().height(), 640))
        self.app.processEvents()

        self.assertFalse(fw._rst_thresh.isEnabled())
        panel_img = _grab_image(panel)
        # Border at top-center (x=width//2, y=0) should be noticeably brighter than #212121 (33)
        # Expected blend of #444444 (68) over #212121 (33) at 0.35 is ~45
        bx = fw._rst_thresh.width() // 2
        pt_panel = fw._rst_thresh.mapTo(panel, QPoint(bx, 0))
        top_border = QColor(panel_img.pixel(pt_panel.x(), pt_panel.y()))
        self.assertGreaterEqual(top_border.red(), 40,
                                f"ReloadButton border vanished inside ActivityPanel: {top_border}")

        # Compare against a reference ReloadButton inside an ActivityPanel with QGraphicsOpacityEffect(0.35)
        ref_panel = QFrame()
        ref_panel.setObjectName("ActivityPanel")
        ref_panel.setStyleSheet("QFrame#ActivityPanel { background-color: #212121; border: none; }")
        ref_panel.setFixedSize(80, 60)
        ref_inner = QWidget(ref_panel)
        ref_inner.setStyleSheet("background: transparent;")
        ref_lay = QVBoxLayout(ref_inner)
        ref_eff = QGraphicsOpacityEffect(ref_inner)
        ref_eff.setOpacity(0.35)
        ref_inner.setGraphicsEffect(ref_eff)
        ref_btn = ReloadButton(size=28, parent=ref_inner)
        ref_lay.addWidget(ref_btn)
        ref_panel.show()
        self.app.processEvents()

        ref_panel_img = _grab_image(ref_panel)
        pt_ref = ref_btn.mapTo(ref_panel, QPoint(ref_btn.width() // 2, 0))
        ref_border = QColor(ref_panel_img.pixel(pt_ref.x(), pt_ref.y()))
        self.assertLessEqual(abs(top_border.red() - ref_border.red()), 4,
                             f"ReloadButton border brightness mismatch: {top_border} vs {ref_border}")

        ref_panel.close()
        panel.close()
        fw.close()

    def test_04_silence_container_sync_startup_toggles_hidden_and_show_event(self):
        # 4a. Startup with ui_tgl_silence_cut=True
        fw_cut = _make_fake_win({"ui_tgl_silence_cut": True, "ui_tgl_silence_mark": False})
        p_cut = build_silence_panel(fw_cut)
        self.assertTrue(fw_cut.tgl_silence_cut.isChecked())
        self.assertFalse(fw_cut.tgl_silence_mark.isChecked())
        self.assertAlmostEqual(fw_cut._silence_params_opacity_effect.opacity(), 1.0, places=2)
        self.assertFalse(fw_cut.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertAlmostEqual(fw_cut._silence_stats_opacity_effect.opacity(), 1.0, places=2)
        p_cut.close()
        fw_cut.close()

        # 4b. Startup with ui_tgl_silence_mark=True
        fw_mark = _make_fake_win({"ui_tgl_silence_cut": False, "ui_tgl_silence_mark": True})
        p_mark = build_silence_panel(fw_mark)
        self.assertFalse(fw_mark.tgl_silence_cut.isChecked())
        self.assertTrue(fw_mark.tgl_silence_mark.isChecked())
        self.assertAlmostEqual(fw_mark._silence_params_opacity_effect.opacity(), 1.0, places=2)
        self.assertFalse(fw_mark.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertAlmostEqual(fw_mark._silence_stats_opacity_effect.opacity(), 1.0, places=2)
        p_mark.close()
        fw_mark.close()

        # 4c. Corrupted prefs with both True -> mutually exclusive (cut=True, mark=False), active
        fw_both = _make_fake_win({"ui_tgl_silence_cut": True, "ui_tgl_silence_mark": True})
        p_both = build_silence_panel(fw_both)
        self.assertTrue(fw_both.tgl_silence_cut.isChecked())
        self.assertFalse(fw_both.tgl_silence_mark.isChecked())
        self.assertAlmostEqual(fw_both._silence_params_opacity_effect.opacity(), 1.0, places=2)
        self.assertFalse(fw_both.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))
        p_both.close()
        fw_both.close()

        # 4d. Both False initially -> blocked setChecked(True) + showEvent auto-heals!
        fw_off = _make_fake_win({"ui_tgl_silence_cut": False, "ui_tgl_silence_mark": False})
        p_off = build_silence_panel(fw_off)
        self.assertAlmostEqual(fw_off._silence_params_opacity_effect.opacity(), 0.35, places=2)
        self.assertTrue(fw_off.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))

        fw_off.tgl_silence_cut.blockSignals(True)
        fw_off.tgl_silence_cut.setChecked(True, animated=False)
        fw_off.tgl_silence_cut.blockSignals(False)
        # Before show, opacity is still 0.35; showing triggers _SilencePanelWidget.showEvent auto-heal
        p_off.show()
        self.app.processEvents()
        self.assertAlmostEqual(fw_off._silence_params_opacity_effect.opacity(), 1.0, places=2)
        self.assertFalse(fw_off.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertAlmostEqual(fw_off._silence_stats_opacity_effect.opacity(), 1.0, places=2)

        # 4e. Hidden panel toggle snaps immediately without getting stuck mid-animation
        p_off.hide()
        self.app.processEvents()
        fw_off.tgl_silence_cut.setChecked(False)
        self.assertAlmostEqual(fw_off._silence_params_opacity_effect.opacity(), 0.35, places=2)
        self.assertTrue(fw_off.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))

        fw_off.tgl_silence_mark.setChecked(True)
        self.assertAlmostEqual(fw_off._silence_params_opacity_effect.opacity(), 1.0, places=2)
        self.assertFalse(fw_off.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))

        p_off.close()
        fw_off.close()

    def test_05_real_mainwindow_bind_prefs_syncs_silence_container(self):
        from gui.main_window import BadWordsGUI

        # Build with both False, then run real BadWordsGUI._bind_prefs with ui_tgl_silence_cut=True
        fw = _make_fake_win({"ui_tgl_silence_cut": False, "ui_tgl_silence_mark": False})
        panel = build_silence_panel(fw)
        self.assertAlmostEqual(fw._silence_params_opacity_effect.opacity(), 0.35, places=2)
        self.assertTrue(fw.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))

        fw.engine.load_preferences.return_value = {
            "ui_tgl_silence_cut": True,
            "ui_tgl_silence_mark": False,
        }
        BadWordsGUI._bind_prefs(fw, manage_settings_dialog=False)

        self.assertTrue(fw.tgl_silence_cut.isChecked())
        self.assertFalse(fw.tgl_silence_mark.isChecked())
        self.assertAlmostEqual(fw._silence_params_opacity_effect.opacity(), 1.0, places=2)
        self.assertFalse(fw.w_silence_params_container.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertAlmostEqual(fw._silence_stats_opacity_effect.opacity(), 1.0, places=2)

        panel.close()
        fw.close()

    def test_06_no_double_dimming_when_silence_off_and_auto_thresh_on(self):
        fw = _make_fake_win({
            "ui_tgl_silence_cut": False,
            "ui_tgl_silence_mark": False,
            "silence_auto_threshold": True,
            "panel_silence_threshold_db": -45.0,
            "silence_cut_pct": 50.0,
            "silence_min_dur": 0.2,
        })
        panel = build_silence_panel(fw)
        panel.show()
        panel.resize(max(panel.width(), 360), max(panel.sizeHint().height(), 640))
        self.app.processEvents()

        # State assertions: parent container dims once (0.35), inner row compensated to 1.0
        self.assertAlmostEqual(fw._silence_params_opacity_effect.opacity(), 0.35, places=3)
        self.assertAlmostEqual(fw._thresh_desired_opacity, 0.35, places=3)
        self.assertAlmostEqual(fw._thresh_row_opacity, 1.0, places=3)
        for ctrl in (fw.slider_thresh, fw.spin_thresh, fw._rst_thresh):
            self.assertFalse(ctrl.isEnabled())

        # Keep reference button stored so we can find it reliably
        rst_pct = None
        for child in fw.w_silence_params_container.findChildren(ReloadButton):
            if child is not fw._rst_thresh and abs(child.mapTo(panel, QPoint(0, 0)).y() - fw.spin_silence_cut_pct.mapTo(panel, QPoint(0, 0)).y()) < 10:
                rst_pct = child
                break
        self.assertIsNotNone(rst_pct, "Could not locate Pauses % ReloadButton")

        panel_img = _grab_image(panel)

        # 1. Slider dot center RGB parity (both at 50% midpoint -> dot at width//2, height//2)
        p_t = fw.slider_thresh.mapTo(panel, QPoint(fw.slider_thresh.width() // 2, fw.slider_thresh.height() // 2))
        p_p = fw.slider_silence_cut_pct.mapTo(panel, QPoint(fw.slider_silence_cut_pct.width() // 2, fw.slider_silence_cut_pct.height() // 2))
        self.assertTrue(panel_img.rect().contains(p_t), f"Threshold slider point {p_t} outside {panel_img.rect()}")
        self.assertTrue(panel_img.rect().contains(p_p), f"Pauses slider point {p_p} outside {panel_img.rect()}")
        c_t = QColor(panel_img.pixel(p_t.x(), p_t.y()))
        c_p = QColor(panel_img.pixel(p_p.x(), p_p.y()))
        self.assertGreater(c_t.red(), 90, f"Threshold slider dot is double-dimmed: {c_t}")
        self.assertLessEqual(abs(c_t.red() - c_p.red()), 2, f"Slider dot R mismatch: {c_t} vs {c_p}")
        self.assertLessEqual(abs(c_t.green() - c_p.green()), 2, f"Slider dot G mismatch: {c_t} vs {c_p}")
        self.assertLessEqual(abs(c_t.blue() - c_p.blue()), 2, f"Slider dot B mismatch: {c_t} vs {c_p}")

        # 2. QLineEdit top border & brightest text pixel parity
        sp_t_bd = fw.spin_thresh.mapTo(panel, QPoint(fw.spin_thresh.width() // 2, 0))
        sp_p_bd = fw.spin_silence_cut_pct.mapTo(panel, QPoint(fw.spin_silence_cut_pct.width() // 2, 0))
        c_sp_t_bd = QColor(panel_img.pixel(sp_t_bd.x(), sp_t_bd.y()))
        c_sp_p_bd = QColor(panel_img.pixel(sp_p_bd.x(), sp_p_bd.y()))
        self.assertLessEqual(abs(c_sp_t_bd.red() - c_sp_p_bd.red()), 2,
                             f"Spin border mismatch: {c_sp_t_bd} vs {c_sp_p_bd}")

        def _max_luma_in_rect(widget):
            tl = widget.mapTo(panel, QPoint(2, 2))
            best = 0
            for yy in range(tl.y(), tl.y() + max(1, widget.height() - 4)):
                for xx in range(tl.x(), tl.x() + max(1, widget.width() - 4)):
                    c = QColor(panel_img.pixel(xx, yy))
                    lum = max(c.red(), c.green(), c.blue())
                    if lum > best:
                        best = lum
            return best

        sp_t_txt = _max_luma_in_rect(fw.spin_thresh)
        sp_p_txt = _max_luma_in_rect(fw.spin_silence_cut_pct)
        self.assertLessEqual(abs(sp_t_txt - sp_p_txt), 4,
                             f"Spin text brightness mismatch: {sp_t_txt} vs {sp_p_txt}")

        # 3. ReloadButton top border & icon interior brightness parity (no QIcon.Disabled double-dim!)
        rb_t_bd = fw._rst_thresh.mapTo(panel, QPoint(fw._rst_thresh.width() // 2, 0))
        rb_p_bd = rst_pct.mapTo(panel, QPoint(rst_pct.width() // 2, 0))
        c_rb_t_bd = QColor(panel_img.pixel(rb_t_bd.x(), rb_t_bd.y()))
        c_rb_p_bd = QColor(panel_img.pixel(rb_p_bd.x(), rb_p_bd.y()))
        self.assertLessEqual(abs(c_rb_t_bd.red() - c_rb_p_bd.red()), 2,
                             f"ReloadButton border mismatch: {c_rb_t_bd} vs {c_rb_p_bd}")

        rb_t_icon = _max_luma_in_rect(fw._rst_thresh)
        rb_p_icon = _max_luma_in_rect(rst_pct)
        self.assertLessEqual(abs(rb_t_icon - rb_p_icon), 3,
                             f"ReloadButton icon brightness mismatch (double-dim?): {rb_t_icon} vs {rb_p_icon}")

        panel.close()
        fw.close()

    def test_07_mid_animation_opacity_invariance(self):
        fw = _make_fake_win({
            "ui_tgl_silence_cut": True,
            "ui_tgl_silence_mark": False,
            "silence_auto_threshold": True,
            "panel_silence_threshold_db": -42.0,
            "silence_min_dur": 0.2,
        })
        panel = build_silence_panel(fw)

        # Auto-threshold ON: effective opacity = parent * inner must stay 0.35 across fade frames
        for p in (1.0, 0.675, 0.35, 0.675, 1.0):
            fw._silence_fade_anim.valueChanged.emit(p)
            eff = fw._silence_params_opacity_effect.opacity() * fw._thresh_row_opacity
            self.assertAlmostEqual(eff, 0.35, delta=1e-3,
                                   msg=f"Effective opacity drifted at parent={p}: eff={eff}")

        # Auto-threshold OFF: inner opacity must stay 1.0 across fade frames
        fw._update_silence_auto_thresh_ui(False, animate=False)
        for p in (1.0, 0.675, 0.35, 0.675, 1.0):
            fw._silence_fade_anim.valueChanged.emit(p)
            self.assertAlmostEqual(fw._thresh_row_opacity, 1.0, delta=1e-3,
                                   msg=f"Inner opacity should stay 1.0 when auto OFF at parent={p}")

        panel.close()
        fw.close()

    def test_08_transition_roundtrip_opacity_compensation(self):
        fw = _make_fake_win({
            "ui_tgl_silence_cut": False,
            "ui_tgl_silence_mark": False,
            "silence_auto_threshold": True,
            "panel_silence_threshold_db": -42.0,
            "silence_min_dur": 0.2,
        })
        panel = build_silence_panel(fw)

        # 1. cut OFF + auto ON -> parent 0.35, inner 1.0
        self.assertAlmostEqual(fw._silence_params_opacity_effect.opacity(), 0.35, places=3)
        self.assertAlmostEqual(fw._thresh_row_opacity, 1.0, places=3)

        # 2. cut ON + auto ON -> parent 1.0, inner 0.35
        fw.tgl_silence_cut.setChecked(True)
        fw._update_silence_container_state(animate=False)
        self.assertAlmostEqual(fw._silence_params_opacity_effect.opacity(), 1.0, places=3)
        self.assertAlmostEqual(fw._thresh_row_opacity, 0.35, places=3)

        # 3. cut ON + auto OFF -> parent 1.0, inner 1.0
        fw._update_silence_auto_thresh_ui(False, animate=False)
        self.assertAlmostEqual(fw._silence_params_opacity_effect.opacity(), 1.0, places=3)
        self.assertAlmostEqual(fw._thresh_row_opacity, 1.0, places=3)

        # 4. cut OFF + auto OFF -> parent 0.35, inner 1.0
        fw.tgl_silence_cut.setChecked(False)
        fw._update_silence_container_state(animate=False)
        self.assertAlmostEqual(fw._silence_params_opacity_effect.opacity(), 0.35, places=3)
        self.assertAlmostEqual(fw._thresh_row_opacity, 1.0, places=3)

        panel.close()
        fw.close()


if __name__ == "__main__":
    unittest.main()
