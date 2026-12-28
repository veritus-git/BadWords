#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Fast regression tests for the unified IDETooltip engine."""

from __future__ import annotations

import array
import glob
import json
import os
import re
import sys
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QHideEvent, QImage, QMouseEvent, QPainter, QWheelEvent, QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget
import shiboken6

import config
from gui.dialogs.overlay import GlobalAppFilter
from gui.utils import init_embedded_fonts
from gui.widgets.tooltip import (
    IDETooltip,
    TOOLTIP_BG,
    TOOLTIP_BORDER,
    TOOLTIP_DELAY_MS,
    TOOLTIP_MAX_WIDTH,
    TooltipScheduler,
    TooltipSpec,
    format_tooltip_key,
    get_tooltip_spec,
    normalize_plain_text,
    register_tooltip_formatter,
    resolve_tooltip_widget,
    set_tooltip_spec,
)
from gui.widgets.tooltip_specs import build_combined_source_info_spec


def _load_locale(lang: str) -> dict:
    with open(os.path.join(_SRC, "i18n", f"{lang}.json"), encoding="utf-8") as f:
        return json.load(f)


def _measure_inner_margins(tip: IDETooltip) -> tuple[int, int, int, int]:
    """Renders tip into a QImage and returns (left, right, top, bottom) inner padding in px."""
    w, h = tip.width(), tip.height()
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(QColor(TOOLTIP_BG))
    p = QPainter(img)
    try:
        tip.render(p, QPoint(0, 0))
    finally:
        p.end()

    bpl = img.bytesPerLine()
    mv = memoryview(img.constBits())
    bg_rgb = QColor(TOOLTIP_BG).rgb()
    bdr_rgb = QColor(TOOLTIP_BORDER).rgb()
    inner_w = w - 2
    bg_row_bytes = (array.array("I", [bg_rgb]) * inner_w).tobytes()

    min_x, min_y, max_x, max_y = w, h, -1, -1
    for y in range(1, h - 1):
        off = y * bpl + 4
        row_bytes = mv[off:off + inner_w * 4].tobytes()
        if row_bytes == bg_row_bytes:
            continue
        row_u32 = array.array("I")
        row_u32.frombytes(row_bytes)
        for i, px in enumerate(row_u32):
            if px != bg_rgb and px != bdr_rgb:
                x = i + 1
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
    if max_x < min_x:
        raise AssertionError("No visible content pixels found in rendered tooltip")
    left_m = min_x - 1
    right_m = (w - 2) - max_x
    top_m = min_y - 1
    bottom_m = (h - 2) - max_y
    return left_m, right_m, top_m, bottom_m


def _set_scale(pct: int) -> None:
    config.set_ui_scale(pct)


class TestUnifiedTooltip(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        init_embedded_fonts()
        cls.en = _load_locale("en")
        cls.pl = _load_locale("pl")
        cls.zh = _load_locale("zh")
        _set_scale(100)

    def tearDown(self) -> None:
        _set_scale(100)

    def test_pixel_margin_symmetry_across_content_and_scales(self) -> None:
        tip = IDETooltip()
        model_spec = format_tooltip_key("tt_model_size_info", lambda k: self.en.get(k, k))
        source_spec = format_tooltip_key("tt_source_info_free", lambda k: self.en.get(k, k))
        samples = [
            ("short", "100%"),
            ("en_med", "Toggle Magnetic Snapping (N)"),
            ("pl_diacritics", "Zażółć gęślą jaźń - ąęółżźćń"),
            ("zh", self.zh["tt_chunk_lookahead"]),
            ("en_long", self.en["tt_auto_crash_report"]),
            ("spec_model", model_spec),
            ("spec_source", source_spec),
        ]
        for scale_pct in (75, 100, 150, 200):
            _set_scale(scale_pct)
            for name, content in samples:
                tip.prepare_content(content)
                lm, rm, tm, bm = _measure_inner_margins(tip)
                self.assertLessEqual(
                    abs(lm - rm),
                    1,
                    f"Horizontal margin asymmetry at {scale_pct}% for {name}: L={lm} R={rm}",
                )
                self.assertLessEqual(
                    abs(tm - bm),
                    1,
                    f"Vertical margin asymmetry at {scale_pct}% for {name}: T={tm} B={bm}",
                )

    def test_width_cap_and_short_shrink_wrap(self) -> None:
        tip = IDETooltip()
        _set_scale(100)
        tip.prepare_content("100%")
        self.assertLess(tip.width(), config.S(80))

        tip.prepare_content("Clear all markings")
        self.assertLess(tip.height(), config.S(34), "Short label must stay on one line")

        tip.prepare_content(self.en["tt_auto_crash_report"])
        self.assertLessEqual(tip.width(), config.S(TOOLTIP_MAX_WIDTH))

        tip.prepare_content(self.pl["tt_more_accurate"])
        self.assertLessEqual(tip.width(), config.S(TOOLTIP_MAX_WIDTH))

    def test_balanced_wrapping_avoids_wide_dead_space(self) -> None:
        tip = IDETooltip()
        _set_scale(100)
        tip.prepare_content(self.en["tt_auto_crash_report"])
        # Balanced wrapping should tighten width compared to hitting max cap while leaving an orphan
        self.assertLessEqual(tip.width(), config.S(TOOLTIP_MAX_WIDTH))
        lm, rm, tm, bm = _measure_inner_margins(tip)
        self.assertLessEqual(abs(lm - rm), 1)
        self.assertLessEqual(abs(tm - bm), 1)

    def test_plain_text_normalization_and_literal_chars(self) -> None:
        self.assertEqual(normalize_plain_text("Hello\nworld<br>again\r\nnow"), "Hello world again now")
        self.assertEqual(normalize_plain_text("决定算法在\n超出后\n继续"), "决定算法在超出后继续")
        self.assertEqual(normalize_plain_text("a < 10 & b > 5"), "a < 10 & b > 5")
        tip = IDETooltip()
        tip.prepare_content("Value < 10 & > 2\nnext line<br>end")
        self.assertIn("< 10 & > 2", tip._doc.toPlainText())
        self.assertNotIn("\n", tip._doc.toPlainText())

    def test_forced_spec_and_raw_override_api(self) -> None:
        w = QWidget()
        spec = TooltipSpec(
            title="Header",
            paragraphs=("First paragraph wraps neatly.",),
            section_title="Items:",
            bullets=(("Tiny:", "~75 MB"), "Plain bullet"),
            note="Footnote text.",
            max_width=360,
        )
        set_tooltip_spec(w, spec)
        self.assertEqual(get_tooltip_spec(w), spec)

        set_tooltip_spec(w, lambda: TooltipSpec(title="Dynamic"))
        self.assertEqual(get_tooltip_spec(w).title, "Dynamic")

        register_tooltip_formatter("tt_custom_test_key", lambda fn: TooltipSpec(title=fn("k")))
        self.assertEqual(format_tooltip_key("tt_custom_test_key", lambda _k: "OK").title, "OK")

        combined = build_combined_source_info_spec(
            "tt_source_info_free",
            lambda k: self.en.get(k, k),
            include_mas_note=True,
        )
        self.assertIsNotNone(combined)
        self.assertEqual(len(combined.extra_sections), 2)

        tip = IDETooltip()
        tip.prepare_content("<!-- raw width=280 --><b>Raw</b><br>Line two")
        lm, rm, tm, bm = _measure_inner_margins(tip)
        self.assertLessEqual(abs(lm - rm), 1)
        self.assertLessEqual(abs(tm - bm), 1)
        self.assertLessEqual(tip.width(), config.S(280) + 4)

    def test_multimonitor_negative_coord_clamping(self) -> None:
        tip = IDETooltip()
        fake_scr = MagicMock()
        fake_scr.availableGeometry.return_value = QRect(-1920, -1080, 1920, 1080)
        with patch("gui.widgets.tooltip.QGuiApplication.screenAt", return_value=fake_scr):
            tip.show_global("Clamped tooltip", QPoint(-10, -5))
            self.assertGreaterEqual(tip.x(), -1920)
            self.assertLessEqual(tip.x() + tip.width(), 0)
            self.assertGreaterEqual(tip.y(), -1080)
            self.assertLessEqual(tip.y() + tip.height(), 0)

            anchor = QWidget()
            anchor.setGeometry(-1915, -500, 40, 40)
            tip.show_at(anchor, "Left edge flip", is_right_side=True)
            self.assertGreaterEqual(tip.x(), -1920)
            self.assertLessEqual(tip.x() + tip.width(), 0)
            anchor.deleteLater()
        tip.hide()

    def test_global_app_filter_behavior(self) -> None:
        tip = MagicMock()
        tip.isVisible.return_value = False
        gf = GlobalAppFilter(tip)

        managed = QWidget()
        managed._bw_tooltip_managed = True
        managed.setToolTip("Should not double-fire")
        managed.show()
        gf.eventFilter(managed, QEvent(QEvent.Type.Enter))
        self.assertFalse(gf.tooltip_timer.isActive())
        self.assertTrue(gf.eventFilter(managed, QEvent(QEvent.Type.ToolTip)))

        unmanaged = QWidget()
        unmanaged.setToolTip("Hello")
        unmanaged.show()
        gf.eventFilter(unmanaged, QEvent(QEvent.Type.Enter))
        self.assertTrue(gf.tooltip_timer.isActive())
        self.assertEqual(gf.tooltip_timer.interval(), TOOLTIP_DELAY_MS)
        self.assertTrue(gf.eventFilter(unmanaged, QEvent(QEvent.Type.ToolTip)))

        for ev in (
            QEvent(QEvent.Type.Leave),
            QEvent(QEvent.Type.Hide),
            QEvent(QEvent.Type.WindowDeactivate),
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Escape, Qt.NoModifier),
        ):
            gf.eventFilter(unmanaged, QEvent(QEvent.Type.Enter))
            gf.eventFilter(unmanaged, ev)
            self.assertFalse(gf.tooltip_timer.isActive())
            tip.hide.assert_called()

        managed.deleteLater()
        unmanaged.deleteLater()

    def test_top_status_island_uses_real_ide_tooltip(self) -> None:
        from gui.components.top_status_island import TopStatusIsland
        host = QWidget()
        host.show()
        mw = MagicMock()
        mw.shared_tooltip = IDETooltip()
        mw.txt = lambda k, d="": d or k
        island = TopStatusIsland(host, mw)
        island._state = "working"
        island._stop_hovered = True
        island.show()
        with patch.object(mw.shared_tooltip, "show_global") as mock_show:
            island._show_stop_tooltip()
            mock_show.assert_called_once()
        island.hide()
        mw.shared_tooltip.hide()
        host.deleteLater()

    def test_tooltip_scheduler_reuse_and_cancel(self) -> None:
        sched = TooltipScheduler()
        w = QWidget()
        w.show()
        tip = resolve_tooltip_widget(w)
        sched.schedule_global(w, "k1", "Hello", QPoint(100, 100), delay_ms=500, tip_widget=tip)
        self.assertTrue(sched._timer.isActive())
        sched.cancel(w)
        self.assertFalse(sched._timer.isActive())
        w.deleteLater()

    def test_global_app_filter_managed_child_cancels_parent_timer(self) -> None:
        tip = MagicMock()
        tip.isVisible.return_value = False
        gf = GlobalAppFilter(tip)

        parent = QWidget()
        parent.setToolTip("Parent tip")
        parent.show()
        child = QWidget(parent)
        child._bw_tooltip_managed = True
        child.show()

        gf.eventFilter(parent, QEvent(QEvent.Type.Enter))
        self.assertTrue(gf.tooltip_timer.isActive())
        self.assertIs(gf.active_widget, parent)
        self.assertEqual(gf.current_text, "Parent tip")

        gf.eventFilter(child, QEvent(QEvent.Type.Enter))
        self.assertFalse(gf.tooltip_timer.isActive())
        self.assertIsNone(gf.active_widget)
        self.assertEqual(gf.current_text, "")
        tip.hide.assert_not_called()

        parent.deleteLater()

    def test_global_app_filter_do_show_handles_deleted_tooltip(self) -> None:
        real_tip = IDETooltip()
        gf = GlobalAppFilter(real_tip)
        w = QWidget()
        w.setToolTip("Hello")
        w.show()
        gf.eventFilter(w, QEvent(QEvent.Type.Enter))
        shiboken6.delete(real_tip)
        # Must safely no-op without raising RuntimeError
        gf._do_show()
        w.deleteLater()

    def test_sidebar_and_assemble_hide_cached_fallback_tooltip(self) -> None:
        from gui.widgets.assemble_button import AssembleSplitButton
        from gui.widgets.buttons import SidebarButton

        host = QWidget()
        host.show()

        # Verify resolve_tooltip_widget(create=False) never allocates a new widget
        import gui.widgets.tooltip as tt_mod
        saved_fallbacks = dict(tt_mod._FALLBACK_TOOLTIPS)
        tt_mod._FALLBACK_TOOLTIPS.clear()
        try:
            self.assertIsNone(resolve_tooltip_widget(host, create=False))

            sb = SidebarButton("", "Test", "main_panel", tooltip_widget=None, parent=host)
            sb.show()
            fallback = resolve_tooltip_widget(sb, create=True)
            self.assertIsNotNone(fallback)
            fallback.show_global("Visible", QPoint(50, 50))
            self.assertTrue(fallback.isVisible())
            sb._hide_tooltip()
            self.assertFalse(fallback.isVisible())

            fake_gui = MagicMock()
            fake_gui.shared_tooltip = None
            fake_gui.txt = lambda k, d="": d or k
            asm = AssembleSplitButton("Assemble", fake_gui, parent=host)
            asm.set_assemble_enabled(False)
            asm.show()
            fallback.show_global("Locked", QPoint(50, 50))
            self.assertTrue(fallback.isVisible())
            asm._hide_locked_tooltip()
            self.assertFalse(fallback.isVisible())

            # Arrow enterEvent + eventFilter must not double-call show_global when already visible
            fallback.show_global("Locked", QPoint(50, 50))
            with patch.object(fallback, "show_global") as mock_sg:
                asm._schedule_locked_tooltip()
                asm._schedule_locked_tooltip()
                self.assertEqual(mock_sg.call_count, 1)
            asm._hide_locked_tooltip()
        finally:
            for v in tt_mod._FALLBACK_TOOLTIPS.values():
                try:
                    v.hide()
                except Exception:
                    pass
            tt_mod._FALLBACK_TOOLTIPS.clear()
            tt_mod._FALLBACK_TOOLTIPS.update(saved_fallbacks)
            host.deleteLater()

    def test_whitespace_specs_collapse_and_single_tuple_bullet(self) -> None:
        tip = IDETooltip()
        empty_specs = [
            TooltipSpec(note="   "),
            TooltipSpec(paragraphs=("", "  ")),
            TooltipSpec(bullets=("", "   ")),
            TooltipSpec(bullets=((" ", "  "),)),
            TooltipSpec(bullets=(("  ",),)),
            TooltipSpec(extra_sections=((" ", ("  ",)),)),
        ]
        for sp in empty_specs:
            self.assertTrue(sp.is_empty(), f"Expected empty for {sp!r}")
            tip.prepare_content(sp)
            self.assertIsNone(tip._doc)
            self.assertEqual(tip.width(), 0)
            self.assertEqual(tip.height(), 0)

        html_empty = TooltipSpec(paragraphs=("<b>  </b>", "<br>"))
        tip.prepare_content(html_empty)
        self.assertIsNone(tip._doc)
        self.assertEqual(tip.width(), 0)
        self.assertEqual(tip.height(), 0)

        single_tuple_spec = TooltipSpec(bullets=(("OnlyLbl",),))
        self.assertFalse(single_tuple_spec.is_empty())
        tip.prepare_content(single_tuple_spec)
        self.assertIsNotNone(tip._doc)
        plain = tip._doc.toPlainText()
        self.assertIn("OnlyLbl", plain)
        self.assertNotIn("('OnlyLbl',)", plain)
        self.assertEqual(tip.text(), "OnlyLbl")

    def test_top_status_island_hover_timer_and_cancel(self) -> None:
        from gui.components.top_status_island import TopStatusIsland
        host = QWidget()
        host.show()
        mw = MagicMock()
        mw.shared_tooltip = IDETooltip()
        mw.txt = lambda k, d="": d or k
        island = TopStatusIsland(host, mw)
        island._state = "working"
        island._stop_rect = QRectF(120.0, 4.0, 16.0, 16.0)
        island.resize(200, 24)
        island.show()

        ev = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(128.0, 12.0),
            QPointF(128.0, 12.0),
            Qt.NoButton,
            Qt.NoButton,
            Qt.NoModifier,
        )
        island.mouseMoveEvent(ev)
        self.assertTrue(island._stop_hovered)
        self.assertTrue(island._stop_tooltip_timer.isActive())
        self.assertEqual(island._stop_tooltip_timer.interval(), TOOLTIP_DELAY_MS)

        island.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertFalse(island._stop_hovered)
        self.assertFalse(island._stop_tooltip_timer.isActive())

        island.mouseMoveEvent(ev)
        self.assertTrue(island._stop_tooltip_timer.isActive())
        island.hideEvent(QHideEvent())
        self.assertFalse(island._stop_tooltip_timer.isActive())

        mw.shared_tooltip.hide()
        host.deleteLater()

    def test_all_11_locales_parity_clean_and_no_long_dashes(self) -> None:
        files = sorted(glob.glob(os.path.join(_SRC, "i18n", "*.json")))
        self.assertEqual(len(files), 11)
        bad_re = re.compile(r"(\r|\n|<br|<b>|<i>|<!-- raw|<raw|<p|</p|<div)", re.I)
        keysets = {}
        for path in files:
            lang = os.path.basename(path)[:-5]
            with open(path, encoding="utf-8") as f:
                raw = f.read()
            self.assertNotIn("\u2014", raw, f"Em-dash found in {lang}.json")
            self.assertNotIn("\u2013", raw, f"En-dash found in {lang}.json")
            d = json.loads(raw)
            keysets[lang] = set(d.keys())
            for k, v in d.items():
                if isinstance(v, str) and (k.startswith("tt_") or k.startswith("tooltip_")):
                    self.assertIsNone(
                        bad_re.search(v),
                        f"Dirty tooltip string in {lang}.json key={k}: {v!r}",
                    )
        base = keysets["en"]
        for lang, ks in keysets.items():
            self.assertEqual(ks, base, f"Locale {lang} key mismatch vs en")


if __name__ == "__main__":
    unittest.main()
