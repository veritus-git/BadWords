#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: workspace_controller.py
ROLE: Green Zone Controller (Point 10B)
DESCRIPTION:
Decoupled controller owning workspace sidebars, activity switching, splitter width
management, screen/page switching, marker radio buttons, clear-transcript action,
shortcuts (including NLE and InlineWordEditBox isolation), event filtering, and
always-on-top / maximize / initial window geometry helpers.
"""

import sys
from typing import Iterable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QRect, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QCursor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:
    import shiboken6
    _shiboken_is_valid = shiboken6.isValid
except Exception:
    _shiboken_is_valid = None

import config
from gui.widgets.buttons import MarqueeRadioButton, SidebarButton
from gui.widgets.splitters import GripSplitter


def _is_qt_valid(obj) -> bool:
    """Returns False if a PySide6 C++ wrapper has already been destroyed."""
    if obj is None:
        return False
    if _shiboken_is_valid is not None:
        try:
            return bool(_shiboken_is_valid(obj))
        except RuntimeError:
            return False
        except TypeError:
            return True
    return True


# ---------------------------------------------------------------------------
# Pure, Qt-free helpers (zero GUI access, zero disk I/O)
# ---------------------------------------------------------------------------

def compute_sidebar_panel_width(
    win_w: int,
    win_h: int,
    screen_aspect: float,
    content_min_w: int = 0,
) -> int:
    """
    Computes responsive sidebar panel width from window size, display aspect ratio,
    scaled design baseline, and central workspace protection.
    # INVARIANT: Narrower display/window aspect ratios (16:10, 3:2, half-screen) narrow
    # side panels instead of widening them, and two open panels never starve center canvas.
    """
    w = max(640, int(win_w or 1280))
    h = max(480, int(win_h or 720))
    win_aspect = float(w) / float(h)
    scr_aspect = float(screen_aspect or 1.778)
    eff_aspect = min(scr_aspect, win_aspect) if win_aspect < scr_aspect else scr_aspect

    # Proportional base (280px at 1920px wide), bounded by scaled tokens
    base_raw = int(round(w * (280.0 / 1920.0)))
    base_w = max(config.S(210), min(config.S(340), base_raw))

    if eff_aspect < 1.68:
        # Narrower monitors (16:10 = 1.60, 3:2 = 1.50, 4:3 = 1.33, half-screen split)
        aspect_mult = max(0.76, min(0.96, eff_aspect / (16.0 / 9.0)))
    elif eff_aspect > 1.95:
        # Ultrawide displays (21:9+): modest breathing room without bloating sidebars
        aspect_mult = min(1.10, 1.0 + (eff_aspect - (16.0 / 9.0)) * 0.10)
    else:
        aspect_mult = 1.0

    desired = int(round(base_w * aspect_mult))
    min_cw = max(config.S(200), int(content_min_w or config.S(260)))
    # Preserve at least 42% width for the central workspace when both panels are open
    max_panel_w = max(config.S(180), int(w * 0.29))
    return max(min(min_cw, max_panel_w), min(max_panel_w, max(desired, min(min_cw, max_panel_w))))


def compute_sidebar_layout_order(
    left_saved,
    right_saved,
    available_ids: Iterable[str],
    default_right_ids: Iterable[str],
) -> tuple[list[str], list[str]]:
    """
    Pure layout ordering helper for left/right sidebar activity buttons.
    Never mutates input lists; safely ignores non-list inputs, duplicates,
    and unknown activity IDs. Keeps 'colors' after 'assembly' whenever both
    are on the right side.
    """
    avail_list = list(available_ids or ())
    avail_set = set(avail_list)
    default_right_set = set(default_right_ids or ())

    left_in = list(left_saved) if isinstance(left_saved, (list, tuple)) else []
    right_in = list(right_saved) if isinstance(right_saved, (list, tuple)) else []

    assigned: set[str] = set()
    left_out: list[str] = []
    right_out: list[str] = []

    for act_id in left_in:
        if isinstance(act_id, str) and act_id in avail_set and act_id not in assigned:
            left_out.append(act_id)
            assigned.add(act_id)

    for act_id in right_in:
        if isinstance(act_id, str) and act_id in avail_set and act_id not in assigned:
            right_out.append(act_id)
            assigned.add(act_id)

    for act_id in avail_list:
        if act_id not in assigned:
            if act_id in default_right_set:
                right_out.append(act_id)
            else:
                left_out.append(act_id)
            assigned.add(act_id)

    if "colors" in right_out and "assembly" in right_out:
        if right_out.index("colors") < right_out.index("assembly"):
            right_out.remove("colors")
            right_out.append("colors")

    return left_out, right_out


def normalize_shortcut_sequence(seq: str) -> str:
    """Trims whitespace and normalizes a shortcut string for case-insensitive comparison."""
    return str(seq or "").strip().lower()


def classify_marker_entries(custom_markers) -> list[dict]:
    """
    Validates saved custom marker entries defensively and classifies each into
    {name, color, status_id, is_davinci_disabled}.
    """
    if not isinstance(custom_markers, (list, tuple)):
        return []
    result: list[dict] = []
    for cm in custom_markers:
        if not isinstance(cm, dict):
            continue
        raw_name = cm.get("name", "")
        if not isinstance(raw_name, str):
            continue
        name = raw_name.strip()
        if not name:
            continue
        raw_color = cm.get("color", "")
        color = str(raw_color) if raw_color is not None else ""
        result.append({
            "name": name,
            "color": color,
            "status_id": f"custom_{color}",
            "is_davinci_disabled": color.lower() in ("green", "blue"),
        })
    return result


def _rects_intersect(
    a: tuple[int, int, int, int],
    b: tuple[int, int, int, int],
) -> bool:
    return (
        a[0] < b[0] + b[2]
        and a[0] + a[2] > b[0]
        and a[1] < b[1] + b[3]
        and a[1] + a[3] > b[1]
    )


def _as_valid_rect(rect) -> Optional[tuple[int, int, int, int]]:
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        return None
    try:
        x, y, w, h = (int(v) for v in rect)
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return (x, y, w, h)


def clamp_window_rect_to_screen(
    saved_geo,
    screen_rects: Iterable,
    fallback_rect,
    min_w: int,
    min_h: int,
) -> Optional[tuple[int, int, int, int]]:
    """
    Clamps a saved (x, y, w, h) window geometry onto the intersecting screen rect,
    or onto fallback_rect when no connected screen intersects (e.g. disconnected monitor).
    Returns None if saved_geo is invalid, smaller than (min_w, min_h), or no target rect exists.
    """
    cand = _as_valid_rect(saved_geo)
    if cand is None:
        return None
    gx, gy, gw, gh = cand
    if gw < int(min_w) or gh < int(min_h):
        return None

    target_rect: Optional[tuple[int, int, int, int]] = None
    for sr in screen_rects or ():
        valid_sr = _as_valid_rect(sr)
        if valid_sr is not None and _rects_intersect(cand, valid_sr):
            target_rect = valid_sr
            break

    if target_rect is None:
        target_rect = _as_valid_rect(fallback_rect)
    if target_rect is None:
        return None

    sx, sy, sw, sh = target_rect
    w_clamped = min(gw, sw)
    h_clamped = min(gh, sh)
    x_clamped = max(sx, min(gx, sx + sw - w_clamped))
    y_clamped = max(sy, min(gy, sy + sh - h_clamped))
    return (x_clamped, y_clamped, w_clamped, h_clamped)


# ---------------------------------------------------------------------------
# WorkspaceController
# ---------------------------------------------------------------------------

class WorkspaceController:
    """Owns workspace sidebars, page switching, markers, shortcuts, event filtering, and window modes."""

    def __init__(self, win):
        self.win = win

    # ------------------------------------------------------------------
    # Sidebars, Activities, Splitter & Panel Headers
    # ------------------------------------------------------------------

    def build_sidebars(self, run_crash_check: bool = True):
        """Left and right vertical activity bars with clean ASCII fallback labels (zero emojis)."""
        win = self.win
        from gui.dialogs.overlay import SidebarDragZone

        win._sidebar_left = QFrame(win)
        win._sidebar_left.setFixedWidth(config.SIDEBAR_WIDTH)
        win._sidebar_left.setStyleSheet(f"QFrame {{ background-color: {config.SIDEBAR_BG}; border: none; }}")
        left_layout = QVBoxLayout(win._sidebar_left)
        left_layout.setContentsMargins(0, config.S(6), 0, config.S(6))
        left_layout.setSpacing(config.S(6))
        left_layout.setAlignment(Qt.AlignHCenter)

        win._drag_zone_left = SidebarDragZone(win._sidebar_left)
        drag_layout_left = win._drag_zone_left.layout()
        drag_layout_left.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        left_layout.addWidget(win._drag_zone_left)

        win.btn_nav_script = SidebarButton("SC", win.txt("tool_script_analysis"), "script_analysis", tooltip_widget=win.shared_tooltip)
        win.btn_nav_script.clicked.connect(lambda: win._toggle_activity("script_analysis"))
        drag_layout_left.addWidget(win.btn_nav_script, 0, Qt.AlignHCenter)

        win.btn_nav_silence = SidebarButton("SI", win.txt("tool_silence"), "silence", tooltip_widget=win.shared_tooltip)
        win.btn_nav_silence.clicked.connect(lambda: win._toggle_activity("silence"))
        drag_layout_left.addWidget(win.btn_nav_silence, 0, Qt.AlignHCenter)

        win.btn_nav_fillers = SidebarButton("FL", win.txt("tool_filler_words"), "fillers", tooltip_widget=win.shared_tooltip)
        win.btn_nav_fillers.clicked.connect(lambda: win._toggle_activity("fillers"))
        drag_layout_left.addWidget(win.btn_nav_fillers, 0, Qt.AlignHCenter)

        win.btn_nav_settings = SidebarButton("ST", win.txt("tool_settings"), "settings", tooltip_widget=win.shared_tooltip, is_draggable=False)
        win.btn_nav_settings.clicked.connect(lambda: win._on_settings())
        left_layout.addWidget(win.btn_nav_settings, 0, Qt.AlignHCenter)

        win._sidebar_left.hide()

        win._sidebar_right = QFrame(win)
        win._sidebar_right.setFixedWidth(config.SIDEBAR_WIDTH)
        win._sidebar_right.setStyleSheet(f"QFrame {{ background-color: {config.SIDEBAR_BG}; border: none; }}")
        right_layout = QVBoxLayout(win._sidebar_right)
        right_layout.setContentsMargins(0, config.S(6), 0, config.S(6))
        right_layout.setSpacing(config.S(6))
        right_layout.setAlignment(Qt.AlignHCenter)

        win._drag_zone_right = SidebarDragZone(win._sidebar_right)
        drag_layout_right = win._drag_zone_right.layout()
        drag_layout_right.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        right_layout.addWidget(win._drag_zone_right)

        win.btn_nav_main = SidebarButton("MN", win.txt("tool_main_panel"), "main_panel", tooltip_widget=win.shared_tooltip, is_right_side=True)
        win.btn_nav_main.clicked.connect(lambda: win._toggle_activity("main_panel"))
        drag_layout_right.addWidget(win.btn_nav_main, 0, Qt.AlignHCenter)

        win.btn_nav_assembly = SidebarButton("AS", win.txt("tool_assembly"), "assembly", tooltip_widget=win.shared_tooltip, is_right_side=True)
        win.btn_nav_assembly.clicked.connect(lambda: win._toggle_activity("assembly"))
        drag_layout_right.addWidget(win.btn_nav_assembly, 0, Qt.AlignHCenter)

        win.btn_nav_colors = SidebarButton("CL", win.txt("tool_colors"), "colors", tooltip_widget=win.shared_tooltip, is_right_side=True)
        win.btn_nav_colors.clicked.connect(lambda: win._toggle_activity("colors"))
        drag_layout_right.addWidget(win.btn_nav_colors, 0, Qt.AlignHCenter)

        win._sidebar_right.hide()
        win._restore_sidebar_layout()

    def build_central_workspace(self):
        """Main container incorporating sidebars, panels, central stack, and bottom media preview."""
        win = self.win
        main_container = QWidget()
        main_container.setObjectName("MainContainer")
        main_container.setAttribute(Qt.WA_StyledBackground, True)
        main_container.setStyleSheet(f"#MainContainer {{ background-color: {config.BG_COLOR}; }}")
        main_layout = QHBoxLayout(main_container)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Build Panels
        win._panel_left = QFrame()
        win._panel_left.setMinimumWidth(config.S(150))
        win._panel_left.setObjectName("leftPanel")
        win._panel_left.setStyleSheet(f"QFrame#leftPanel {{ background-color: {config.BG_COLOR}; }} QFrame#ActivityPanel {{ background-color: #212121; border-radius: {config.S(6)}px; }}")
        QVBoxLayout(win._panel_left).setContentsMargins(0, 0, 0, 0)
        win._panel_left.hide()

        win._stack = QStackedWidget()
        win._stack.setObjectName("stack")
        win._stack.setStyleSheet(f"QStackedWidget#stack {{ background-color: {config.BG_COLOR}; }}")
        win._stack.addWidget(win._build_welcome_screen())   # index 0
        win._stack.addWidget(win._build_page_processing())  # index 1
        win._stack.addWidget(win._build_page_editor())      # index 2
        win._stack.setCurrentIndex(0)

        win._panel_right = QFrame()
        win._panel_right.setMinimumWidth(config.S(150))
        win._panel_right.setObjectName("rightPanel")
        win._panel_right.setStyleSheet(f"QFrame#rightPanel {{ background-color: {config.BG_COLOR}; }} QFrame#ActivityPanel {{ background-color: #212121; border-radius: {config.S(6)}px; }}")
        QVBoxLayout(win._panel_right).setContentsMargins(0, 0, 0, 0)
        win._panel_right.hide()

        win.activities = {}
        win.active_activity = None
        win._build_activities()

        if hasattr(win, 'welcome_script_edit') and hasattr(win, 'text_script'):
            def sync_scripts(source, target):
                if source.toPlainText() != target.toPlainText():
                    target.setPlainText(source.toPlainText())

            win.welcome_script_edit.textChanged.connect(lambda: sync_scripts(win.welcome_script_edit, win.text_script))
            win.text_script.textChanged.connect(lambda: sync_scripts(win.text_script, win.welcome_script_edit))
            if win.text_script.toPlainText():
                win.welcome_script_edit.setPlainText(win.text_script.toPlainText())

        # Splitter layout for panels and stack
        win._main_h_splitter = GripSplitter(Qt.Horizontal)
        win._main_h_splitter.setChildrenCollapsible(False)
        win._main_h_splitter.addWidget(win._panel_left)
        win._main_h_splitter.addWidget(win._stack)
        win._main_h_splitter.addWidget(win._panel_right)
        win._main_h_splitter.setStretchFactor(0, 0)
        win._main_h_splitter.setStretchFactor(1, 1)
        win._main_h_splitter.setStretchFactor(2, 0)

        win._main_h_splitter.setHandleWidth(config.S(6))
        win._main_h_splitter.setStyleSheet("QSplitter { border: none; background: transparent; }")

        main_layout.addWidget(win._sidebar_left)
        main_layout.addWidget(win._main_h_splitter)
        main_layout.addWidget(win._sidebar_right)

        # CSD: add content area under the title bar in the root frame
        win._root_layout.addWidget(main_container, 1)

        # Full-width Bottom Media Preview & Playback Dock
        from gui.components.audio_preview import AudioPreviewWidget
        win.audio_preview = AudioPreviewWidget(win._root_frame, win)
        win.waveform_timeline = getattr(win.audio_preview, 'waveform_timeline', None)
        win._root_layout.addWidget(win.audio_preview, 0)
        win._main_h_splitter.splitterMoved.connect(lambda *_: win.audio_preview.update_seek_margins())

        win.setCentralWidget(win._root_frame)
        win.go_to_page(0)

    def build_activities(self):
        """Instantiates all 6 activity panels and connects their primary signals."""
        win = self.win
        from gui.panels import (
            build_assembly_panel,
            build_colors_panel,
            build_fillers_panel,
            build_main_workspace_panel,
            build_script_panel,
            build_silence_panel,
        )
        win._favorite_proxies = {}
        win._pin_buttons = {}

        win.activities["script_analysis"] = build_script_panel(win)
        win.activities["silence"] = build_silence_panel(win)
        win.activities["fillers"] = build_fillers_panel(win)
        win.activities["main_panel"] = build_main_workspace_panel(win)
        win.activities["colors"] = build_colors_panel(win)
        win.activities["assembly"] = build_assembly_panel(win)

        win.btn_analyze_standalone._bw_tooltip_managed = True
        win.btn_clear_transcript._bw_tooltip_managed = True
        win.btn_analyze_standalone.installEventFilter(win)
        win.btn_clear_transcript.installEventFilter(win)

        # Signal Connections
        win.btn_import_script.clicked.connect(win._on_import_script)
        win.btn_clear_script.clicked.connect(win._on_clear_script)
        win.btn_analyze_compare.clicked.connect(win._on_analyze_compare)
        win.btn_side_by_side_compare.clicked.connect(win._on_side_by_side_compare)
        win.btn_analyze_standalone.clicked.connect(win._on_analyze_standalone)
        win.tgl_auto_filler.toggled.connect(win._on_auto_filler_toggled)
        win.btn_assemble.assembleClicked.connect(win._on_assemble)

    def toggle_activity(self, activity_id: str):
        """Opens, switches, or closes a sidebar activity panel safely."""
        win = self.win
        # INVARIANT (Point 10B): Ignore unknown activity IDs safely without raising KeyError.
        if activity_id not in getattr(win, 'activities', {}):
            return

        target_btn = None
        target_splitter = None
        all_sidebar_btns = win.findChildren(SidebarButton)

        for widget in all_sidebar_btns:
            if widget.activity_id == activity_id:
                target_btn = widget
                target_splitter = win._panel_right if widget.is_right_side else win._panel_left
                break

        if not target_btn or not target_splitter:
            return

        activity_widget = win.activities[activity_id]
        is_already_active = target_btn.is_active

        if is_already_active:
            target_splitter.hide()
            target_btn.set_active(False)
            remaining = None
            for widget in all_sidebar_btns:
                if widget is not target_btn and getattr(widget, 'is_active', False):
                    remaining = widget.activity_id
                    break
            win.active_activity = remaining
            current_page = win._stack.currentWidget()
            if current_page and hasattr(current_page, 'resizeEvent'):
                current_page.resizeEvent(None)
            if hasattr(win, 'audio_preview') and win.audio_preview:
                win.audio_preview.update_seek_margins()
                QTimer.singleShot(0, win.audio_preview.update_seek_margins)
        else:
            for widget in all_sidebar_btns:
                if widget.is_right_side == target_btn.is_right_side:
                    widget.set_active(False)

            target_btn.set_active(True)
            win.active_activity = activity_id
            layout = target_splitter.layout()

            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().hide()
                    item.widget().setParent(None)

            layout.addWidget(activity_widget)
            activity_widget.show()

            was_hidden = not target_splitter.isVisible()
            target_splitter.show()
            if was_hidden:
                sizes = win._main_h_splitter.sizes()
                win_w = max(640, win.width())
                win_h = max(480, win.height())

                screen = win.screen() or QGuiApplication.primaryScreen()
                if screen:
                    s_geo = screen.geometry()
                    screen_aspect = float(s_geo.width()) / float(s_geo.height()) if s_geo.height() > 0 else (16.0 / 9.0)
                else:
                    screen_aspect = float(win_w) / float(win_h)

                min_content_w = config.S(250)
                try:
                    content_w = getattr(activity_widget, '_content_widget', activity_widget)
                    if content_w and content_w.layout():
                        min_content_w = max(min_content_w, content_w.layout().minimumSize().width())
                except Exception:
                    pass

                target_w = compute_sidebar_panel_width(
                    win_w=win_w,
                    win_h=win_h,
                    screen_aspect=screen_aspect,
                    content_min_w=min_content_w,
                )

                if target_splitter == win._panel_left:
                    diff = target_w - sizes[0]
                    sizes[0] = target_w
                    sizes[1] = max(0, sizes[1] - diff)
                elif target_splitter == win._panel_right:
                    diff = target_w - sizes[2]
                    sizes[2] = target_w
                    sizes[1] = max(0, sizes[1] - diff)
                win._main_h_splitter.setSizes(sizes)
                win._update_open_panel_widths()
                current_page = win._stack.currentWidget()
                if current_page and hasattr(current_page, 'resizeEvent'):
                    current_page.resizeEvent(None)
            if hasattr(win, 'audio_preview') and win.audio_preview:
                win.audio_preview.update_seek_margins()
                QTimer.singleShot(0, win.audio_preview.update_seek_margins)

    def save_sidebar_layout(self):
        """Persists left/right sidebar activity ordering into preferences."""
        win = self.win
        prefs = dict(win.engine.load_preferences() or {})

        left_order = []
        for i in range(win._drag_zone_left.layout().count()):
            w = win._drag_zone_left.layout().itemAt(i).widget()
            if isinstance(w, SidebarButton):
                left_order.append(w.activity_id)

        right_order = []
        for i in range(win._drag_zone_right.layout().count()):
            w = win._drag_zone_right.layout().itemAt(i).widget()
            if isinstance(w, SidebarButton):
                right_order.append(w.activity_id)

        prefs['sidebar_left'] = left_order
        prefs['sidebar_right'] = right_order
        win.engine.save_preferences(prefs)

    def restore_sidebar_layout(self):
        """Restores left/right sidebar order using compute_sidebar_layout_order without mutating prefs."""
        win = self.win
        prefs = win.engine.load_preferences() or {}
        left_saved = prefs.get('sidebar_left', [])
        right_saved = prefs.get('sidebar_right', [])

        if not left_saved and not right_saved:
            return

        btns_map: dict[str, SidebarButton] = {}
        available_ids: list[str] = []
        default_right_ids: list[str] = []
        for dz in (win._drag_zone_left, win._drag_zone_right):
            layout = dz.layout()
            for i in range(layout.count()):
                w = layout.itemAt(i).widget()
                if isinstance(w, SidebarButton):
                    btns_map[w.activity_id] = w
                    available_ids.append(w.activity_id)
                    if getattr(w, 'is_right_side', False):
                        default_right_ids.append(w.activity_id)

        left_order, right_order = compute_sidebar_layout_order(
            left_saved, right_saved, available_ids, default_right_ids
        )

        for dz in (win._drag_zone_left, win._drag_zone_right):
            layout = dz.layout()
            for i in reversed(range(layout.count())):
                w = layout.itemAt(i).widget()
                if isinstance(w, SidebarButton):
                    layout.removeWidget(w)

        for act_id in left_order:
            btn = btns_map[act_id]
            btn.is_right_side = False
            win._drag_zone_left.layout().addWidget(btn, 0, Qt.AlignHCenter)

        for act_id in right_order:
            btn = btns_map[act_id]
            btn.is_right_side = True
            win._drag_zone_right.layout().addWidget(btn, 0, Qt.AlignHCenter)

    def update_open_panel_widths(self):
        """Keeps open sidebar panel widths proportional to aspect ratio and never starves central canvas."""
        win = self.win
        if not hasattr(win, '_main_h_splitter') or win._main_h_splitter is None:
            return
        left_open = getattr(win, '_panel_left', None) is not None and win._panel_left.isVisible()
        right_open = getattr(win, '_panel_right', None) is not None and win._panel_right.isVisible()
        if not left_open and not right_open:
            return
        sizes = win._main_h_splitter.sizes()
        if len(sizes) != 3:
            return
        orig_sizes = list(sizes)
        win_w = max(640, win.width())
        win_h = max(480, win.height())
        screen = win.screen() or QGuiApplication.primaryScreen()
        if screen:
            sg = screen.geometry()
            scr_aspect = float(sg.width()) / float(sg.height()) if sg.height() > 0 else (16.0 / 9.0)
        else:
            scr_aspect = float(win_w) / float(win_h)
        min_center = max(config.S(300), int(win_w * 0.42))
        avail_for_sides = max(0, win_w - min_center)
        if left_open and right_open:
            max_each = avail_for_sides // 2
            sizes[0] = min(sizes[0], max_each) if sizes[0] > 0 else compute_sidebar_panel_width(win_w, win_h, scr_aspect)
            sizes[2] = min(sizes[2], max_each) if sizes[2] > 0 else compute_sidebar_panel_width(win_w, win_h, scr_aspect)
            sizes[1] = max(min_center, win_w - sizes[0] - sizes[2])
        elif left_open and sizes[0] > avail_for_sides:
            sizes[0] = avail_for_sides
            sizes[1] = max(min_center, win_w - sizes[0])
        elif right_open and sizes[2] > avail_for_sides:
            sizes[2] = avail_for_sides
            sizes[1] = max(min_center, win_w - sizes[2])
        if sizes != orig_sizes:
            win._main_h_splitter.setSizes(sizes)

    def set_panel_headers_visible(self, visible: bool) -> None:
        """Show or hide all sidebar panel headers (titles, descriptions, dividers) safely."""
        win = self.win
        if not hasattr(win, 'prefs') or not isinstance(win.prefs, dict):
            win.prefs = {}
        vis = bool(visible)
        win.prefs['show_panel_headers'] = vis
        alive_headers = []
        # INVARIANT (Point 10B): Always check shiboken6.isValid before touching cached panel headers.
        for h in getattr(win, '_panel_headers', []):
            if not _is_qt_valid(h):
                continue
            try:
                h.setVisible(vis)
                alive_headers.append(h)
            except RuntimeError:
                pass
        win._panel_headers = alive_headers
        has_items = bool(getattr(win, '_legend_has_items', False))
        for w_name, cond in (
            ('header_legend', vis),
            ('lbl_legend_title', vis),
            ('lbl_legend_hint', vis and has_items),
            ('div_legend', vis and has_items),
        ):
            w = getattr(win, w_name, None)
            if w is None:
                continue
            if not _is_qt_valid(w):
                setattr(win, w_name, None)
                continue
            try:
                w.setVisible(cond)
            except RuntimeError:
                setattr(win, w_name, None)

    def animate_script_edit_height(self, target_h: int, duration: int = 260):
        """Animates welcome_script_edit height smoothly."""
        win = self.win
        if not hasattr(win, 'welcome_script_edit'):
            return
        if getattr(win, '_script_h_anim', None) and win._script_h_anim.state() == QVariantAnimation.Running:
            win._script_h_anim.stop()

        start_h = win.welcome_script_edit.height()
        if start_h == target_h or duration <= 0:
            win.welcome_script_edit.setFixedHeight(target_h)
            return

        anim = QVariantAnimation(win)
        anim.setDuration(duration)
        anim.setStartValue(start_h)
        anim.setEndValue(target_h)
        anim.setEasingCurve(QEasingCurve.InOutCubic)
        anim.valueChanged.connect(lambda h: win.welcome_script_edit.setFixedHeight(int(h)))

        def _on_finish():
            win.welcome_script_edit.setFixedHeight(target_h)

        anim.finished.connect(_on_finish)
        win._script_h_anim = anim
        anim.start()

    def sync_script_edit_height(self, animated: bool = False, duration: int = 0):
        """Synchronizes welcome_script_edit height with its adjacent welcome-screen anchor."""
        win = self.win
        if not hasattr(win, 'welcome_script_edit'):
            return
        try:
            parent_ref = getattr(win, 'slider_widget', None)
            ref_widget = getattr(win, 'tgl_more_accurate', None) or getattr(win, 'w_row_acc', None)
            target_h = 0
            if (
                _is_qt_valid(ref_widget)
                and _is_qt_valid(parent_ref)
                and _is_qt_valid(win.welcome_script_edit)
                and win.welcome_script_edit.parentWidget() is not None
                and parent_ref.isAncestorOf(ref_widget)
                and parent_ref.isAncestorOf(win.welcome_script_edit)
            ):
                bottom_pt = ref_widget.mapTo(parent_ref, QPoint(0, ref_widget.height()))
                top_y = win.welcome_script_edit.mapTo(parent_ref, QPoint(0, 0)).y()
                if top_y <= 0:
                    top_y = config.S(18) + config.S(4)
                calc_h = bottom_pt.y() - top_y
                if calc_h > config.S(50):
                    target_h = calc_h

            if not target_h:
                is_standalone = getattr(win, 'is_standalone', True)
                target_h = config.S(333) if is_standalone else config.S(267)

            if target_h > config.S(50):
                if animated and duration > 0:
                    win.animate_script_edit_height(target_h, duration)
                elif win.welcome_script_edit.height() != target_h:
                    win.welcome_script_edit.setFixedHeight(target_h)
        except Exception as e:
            from osdoc import log_error
            log_error(f"_sync_script_edit_height error: {e}")

    # ------------------------------------------------------------------
    # Screen / Page Switching
    # ------------------------------------------------------------------

    def go_to_page(self, index: int):
        """Switches the central QStackedWidget to index and synchronizes chrome and shortcuts."""
        win = self.win
        if index != 2:
            win._cancel_cursor_follow()
        win._stack.setCurrentIndex(index)
        if hasattr(win, 'top_island') and getattr(win.top_island, 'isVisible', lambda: False)():
            win.top_island._ensure_z_order()
        if index != 2:
            if hasattr(win, '_sidebar_left') and win._sidebar_left:
                win._sidebar_left.hide()
            if hasattr(win, '_sidebar_right') and win._sidebar_right:
                win._sidebar_right.hide()
            if hasattr(win, '_panel_left') and win._panel_left:
                win._panel_left.hide()
            if hasattr(win, '_panel_right') and win._panel_right:
                win._panel_right.hide()
            if hasattr(win, 'audio_preview') and win.audio_preview:
                win.audio_preview.hide()
            if hasattr(win, 'slider_seek') and win.slider_seek:
                win.slider_seek.hide()
            if hasattr(win, '_title_bar') and hasattr(win._title_bar, 'deactivate_transcription_mode'):
                win._title_bar.deactivate_transcription_mode()
            if getattr(win, '_is_mac', False):
                if hasattr(win, '_mac_menu_project'):
                    win._mac_menu_project.menuAction().setVisible(False)
                    win._mac_menu_transcript.menuAction().setVisible(False)
                    win._mac_menu_source.menuAction().setVisible(False)
                    win._mac_menu_edits.menuAction().setVisible(False)
            if index == 0:
                wp = getattr(win, 'welcome_page', None)
                if wp is not None and _is_qt_valid(wp) and hasattr(wp, 'refresh_hub'):
                    wp.refresh_hub()
        else:
            if hasattr(win, '_sidebar_left') and win._sidebar_left:
                win._sidebar_left.show()
            if hasattr(win, '_sidebar_right') and win._sidebar_right:
                win._sidebar_right.show()
            if hasattr(win, 'audio_preview') and win.audio_preview:
                win.audio_preview.check_audio_availability()
                win.audio_preview.update_seek_geometry()
            if hasattr(win, '_title_bar') and hasattr(win._title_bar, 'activate_transcription_mode'):
                if getattr(win, '_transcription_source', None):
                    win._title_bar.activate_transcription_mode()
            if hasattr(win, 'btn_assemble'):
                src = getattr(win, '_transcription_source', {}) or {}
                is_file = (
                    (src.get('source_type') == 'file')
                    if src.get('source_type')
                    else (getattr(win, 'current_source_type', 'resolve') == 'file')
                )
                win.btn_assemble.set_export_mode(is_file)
                if hasattr(win, '_update_assembly_file_mode'):
                    win._update_assembly_file_mode(is_file)
            if getattr(win, '_is_mac', False):
                if hasattr(win, '_mac_menu_project'):
                    win._mac_menu_project.menuAction().setVisible(True)
                    win._mac_menu_transcript.menuAction().setVisible(True)
                    win._mac_menu_source.menuAction().setVisible(True)
                    win._mac_menu_edits.menuAction().setVisible(True)
        win._update_shortcut_enabled_states()

    # ------------------------------------------------------------------
    # Marker Radio Buttons & Clear Transcript
    # ------------------------------------------------------------------

    def build_marker_radio_buttons(self):
        """Rebuilds marker radio buttons preserving the previous selection whenever possible."""
        win = self.win
        prev_status_id: Optional[str] = None
        prev_text: Optional[str] = None
        old_group = getattr(win, 'marker_btn_group', None)
        if _is_qt_valid(old_group):
            try:
                checked_btn = old_group.checkedButton()
                if _is_qt_valid(checked_btn):
                    prev_status_id = checked_btn.property("status_id")
                    prev_text = checked_btn.text()
            except RuntimeError:
                pass

        # Clear layout
        while win.markers_layout.count():
            item = win.markers_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        def style_rb(rb, color):
            ind_sz = config.S(15)
            ind_rad = max(2, ind_sz // 2)
            rb.setStyleSheet(f"""
                QRadioButton {{
                    color: {color};
                    font-size: {config.FS_PX(11)}px;
                    font-weight: bold;
                    background: transparent;
                    padding: {config.S(2)}px {config.S(5)}px;
                }}
                QRadioButton::indicator {{
                    width: {ind_sz}px; height: {ind_sz}px;
                    border-radius: {ind_rad}px;
                    border: 2px solid #555;
                    background: #1a1a1a;
                }}
                QRadioButton::indicator:checked {{
                    border: 2px solid #555;
                    background: qradialgradient(
                        cx:0.5, cy:0.5, radius:0.5,
                        fx:0.5, fy:0.5,
                        stop:0 {color},
                        stop:0.4 {color},
                        stop:0.5 #1a1a1a,
                        stop:1 #1a1a1a
                    );
                }}
            """)

        win.marker_btn_group = QButtonGroup(win)

        rb_red = MarqueeRadioButton(win.txt("rad_red_cut_filler"))
        rb_red.setProperty("status_id", "bad")
        style_rb(rb_red, config.WORD_BAD_BG)

        rb_blue = MarqueeRadioButton(win.txt("rad_blue_retake"))
        rb_blue.setProperty("status_id", "repeat")
        style_rb(rb_blue, config.WORD_REPEAT_BG)

        rb_green = MarqueeRadioButton(win.txt("rad_green_typo"))
        rb_green.setProperty("status_id", "typo")
        style_rb(rb_green, config.WORD_TYPO_BG)

        rb_eraser = MarqueeRadioButton(win.txt("rad_eraser_clear"))
        rb_eraser.setProperty("status_id", "eraser")
        style_rb(rb_eraser, "#aaaaaa")

        all_buttons: list[MarqueeRadioButton] = []
        for rb in (rb_red, rb_blue, rb_green):
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
            win.markers_layout.addWidget(rb)
            win.marker_btn_group.addButton(rb)
            all_buttons.append(rb)

        prefs = win.engine.load_preferences() or {}
        for entry in classify_marker_entries(prefs.get('custom_markers', [])):
            name = entry["name"]
            color = entry["color"]
            translated_color = win.txt(f"resolve_color_{color.lower()}")
            rb = MarqueeRadioButton(f"{translated_color} ({name})")
            rb.setProperty("status_id", entry["status_id"])
            style_rb(rb, config.RESOLVE_COLORS_HEX.get(color, '#ffffff'))
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
            if entry["is_davinci_disabled"]:
                rb.setEnabled(False)
                rb.setToolTip(win.txt("tooltip_disabled_davinci_colors"))
                style_rb(rb, '#666666')
            win.markers_layout.addWidget(rb)
            win.marker_btn_group.addButton(rb)
            all_buttons.append(rb)

        rb_eraser.setCursor(Qt.CursorShape.PointingHandCursor)
        win.markers_layout.addWidget(rb_eraser)
        win.marker_btn_group.addButton(rb_eraser)
        all_buttons.append(rb_eraser)

        win.rb_mark_bad = rb_red
        win.rb_mark_repeat = rb_blue
        win.rb_mark_typo = rb_green
        win.rb_mark_inaudible = rb_eraser  # closest available; no dedicated inaudible radio

        # INVARIANT (Point 10B): Restore previously selected marker if it still exists and is enabled;
        # otherwise fall back cleanly to rb_red so a rebuild/Settings close never silently drops selection.
        restored = None
        if prev_status_id:
            is_custom = str(prev_status_id).startswith("custom_")
            for rb in all_buttons:
                if not rb.isEnabled() or rb.property("status_id") != prev_status_id:
                    continue
                if is_custom:
                    if prev_text and rb.text() == prev_text:
                        restored = rb
                        break
                else:
                    restored = rb
                    break
        if restored is not None:
            restored.setChecked(True)
        else:
            rb_red.setChecked(True)

    def on_add_custom_marker(self):
        """Opens Settings directly on the Custom Markers section."""
        win = self.win
        dlg = win._get_settings_dialog()
        if hasattr(dlg, "open_section"):
            dlg.open_section("custom_markers")
        else:
            markers_label = dlg.txt("tab_custom_markers")
            for i in range(dlg.category_list.count()):
                if dlg.category_list.item(i).text() == markers_label:
                    dlg.stack.setCurrentIndex(i)
                    dlg.category_list.setCurrentRow(i)
                    break
        if hasattr(dlg, 'present'):
            dlg.present()
        else:
            dlg.show()
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()
        win._update_shortcut_enabled_states()

    def on_clear_transcript(self):
        """Clears all markings across the transcript in a single Undo-safe action."""
        win = self.win
        if not hasattr(win, 'text_canvas') or not win.text_canvas.words_data:
            return

        import gui.dialogs.msgbox as _msgbox_mod
        _orig_cls = _msgbox_mod.CustomMsgBox
        _mw_mod = sys.modules.get("gui.main_window")
        _mw_cls = getattr(_mw_mod, "CustomMsgBox", None) if _mw_mod is not None else None
        if (
            _mw_cls is not None
            and _mw_cls is not _orig_cls
            and isinstance(_orig_cls, type)
            and issubclass(_orig_cls, QWidget)
        ):
            CustomMsgBox = _mw_cls
        else:
            CustomMsgBox = _orig_cls
        msg_box = CustomMsgBox(win, win.txt("msg_clear_title"), win.txt("msg_clear_desc"), win.txt("btn_yes"), win.txt("btn_no"))
        if msg_box.exec() == QDialog.Accepted:
            undo_action = {"type": "paint", "changes": {}}
            for w in win.text_canvas.words_data:
                if w.get('type') == 'silence':
                    continue
                has_inaud = bool(w.get('is_inaudible') or w.get('type') == 'inaudible')
                has_auto_base = bool(
                    w.get('is_filler') or w.get('_is_hallucination') or w.get('is_bad')
                )
                needs_suppress = (has_inaud or has_auto_base) and not w.get('overlay_suppressed', False)

                if (
                    w.get('status') not in (None, 'normal')
                    or w.get('manual_status') is not None
                    or w.get('algo_status') is not None
                    or w.get('is_auto')
                    or w.get('selected')
                    or needs_suppress
                ):
                    undo_action["changes"][w['id']] = {
                        'status': w.get('status'),
                        'manual_status': w.get('manual_status'),
                        'algo_status': w.get('algo_status'),
                        'is_auto': w.get('is_auto'),
                        'selected': w.get('selected'),
                        'overlay_suppressed': w.get('overlay_suppressed', False),
                    }
                    w['status'] = None
                    w['manual_status'] = None
                    w['algo_status'] = None
                    w['is_auto'] = False
                    w['selected'] = False
                    # INVARIANT (Point 8, Decision 4A): Clear All suppresses fillers, hallucinations,
                    # and inaudible overlays so every word genuinely clears to white (Undo-safe).
                    if has_inaud or has_auto_base:
                        w['overlay_suppressed'] = True

                    win._calculate_visual_layer(w)

            if hasattr(win, 'undo_manager') and undo_action["changes"]:
                win.undo_manager.push(undo_action)

            win.text_canvas.update()
            if hasattr(win, '_refresh_cut_preview'):
                win._refresh_cut_preview()
            elif hasattr(win, 'waveform_timeline') and win.waveform_timeline:
                win.waveform_timeline.set_words_data(win.text_canvas.words_data)

    # ------------------------------------------------------------------
    # Shortcuts, NLE Keys, InlineWordEditBox Isolation & Event Filtering
    # ------------------------------------------------------------------

    def is_input_widget(self, w=None) -> bool:
        """
        Returns True when keyboard focus belongs to an editable control or
        an active InlineWordEditBox / visible SearchContainer.
        """
        win = self.win
        if w is None:
            w = QApplication.focusWidget()
        if w is None or not _is_qt_valid(w):
            return False
        if isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)):
            return True

        is_button = isinstance(w, QAbstractButton)
        cur = w
        while cur is not None and _is_qt_valid(cur):
            obj_name = cur.objectName()
            if obj_name in ('InlineWordEditBox', 'InlineWordEdit'):
                return True
            if obj_name == 'SearchContainer':
                if not is_button or cur.isVisible():
                    return True
            if not is_button:
                meta = cur.metaObject()
                while meta:
                    cname = meta.className()
                    if any(k in cname for k in ('Edit', 'Input', 'Spin', 'Text', 'Search')):
                        return True
                    meta = meta.superClass()
            if cur is win:
                break
            cur = cur.parentWidget()
        return False

    def update_shortcut_enabled_states(self):
        """Enables/disables global, editor-only, and hardcoded shortcuts based on focus and page."""
        win = self.win
        active_win = QApplication.activeWindow()
        focus_w = QApplication.focusWidget()
        modal_w = QApplication.activeModalWidget()

        settings_dlg = getattr(win, '_settings_dialog', None)
        if not _is_qt_valid(settings_dlg):
            settings_dlg = None

        in_settings = bool(
            settings_dlg is not None and (
                (hasattr(settings_dlg, 'isVisible') and settings_dlg.isVisible() and active_win is settings_dlg)
                or (_is_qt_valid(focus_w) and (focus_w is settings_dlg or settings_dlg.isAncestorOf(focus_w)))
            )
        )
        canvas = getattr(win, 'text_canvas', None)
        in_inline = bool(
            canvas is not None and (
                getattr(canvas, '_inline_editor', None) is not None
                or getattr(canvas, '_inline_container', None) is not None
            )
        )
        in_other_win = bool(
            (active_win is not None and active_win is not win)
            or (_is_qt_valid(focus_w) and focus_w.window() is not win)
            or (modal_w is not None and modal_w is not win)
        )
        active = win.isActiveWindow() and active_win is win
        in_input = win._is_input_widget(focus_w)
        enable_shortcuts = active and not in_input and not in_settings and not in_inline and not in_other_win

        is_editor_page = bool(hasattr(win, '_stack') and win._stack.currentIndex() == 2)
        if not enable_shortcuts or not is_editor_page:
            win._cancel_cursor_follow()

        # INVARIANT (Point 10B): ALL editor-only dynamic shortcuts MUST be in _editor_only_shortcuts
        # and disabled when not on the Editor page (index 2).
        editor_only = getattr(win, '_editor_only_shortcuts', ())
        for sc in getattr(win, '_active_shortcuts', []):
            if not _is_qt_valid(sc):
                continue
            try:
                sc.setEnabled(enable_shortcuts and (is_editor_page or sc not in editor_only))
            except RuntimeError:
                pass

        # INVARIANT (Point 10B): Hardcoded editor shortcuts (Undo/Redo/Export) are enabled ONLY
        # on the Editor page so Welcome/Processing pages never trigger stale Undo/Redo/Export.
        for attr in ('sc_undo', 'sc_redo', 'sc_redo_y', 'sc_redo_shift_z', 'sc_export'):
            sc = getattr(win, attr, None)
            if _is_qt_valid(sc):
                try:
                    sc.setEnabled(enable_shortcuts and is_editor_page)
                except RuntimeError:
                    pass

        for attr in ('sc_mac_prefs', 'sc_mac_min'):
            sc = getattr(win, attr, None)
            if _is_qt_valid(sc):
                try:
                    sc.setEnabled(enable_shortcuts)
                except RuntimeError:
                    pass

    def get_configured_shortcuts_dict(self) -> dict:
        """Returns the current shortcuts dict from in-memory settings or preferences."""
        win = self.win
        os_doc = getattr(getattr(win, 'engine', None), 'os_doc', None)
        settings_dict = getattr(os_doc, 'settings', None) if os_doc is not None else None
        if isinstance(settings_dict, dict) and isinstance(settings_dict.get('shortcuts'), dict):
            return settings_dict.get('shortcuts', {})
        if getattr(win, 'engine', None) is not None:
            try:
                prefs = win.engine.load_preferences() or {}
                if isinstance(prefs.get('shortcuts'), dict):
                    return prefs.get('shortcuts', {})
            except Exception:
                pass
        return {}

    def cancel_cursor_follow(self) -> None:
        """Cancels any active hold-C cursor-follow session on the waveform timeline."""
        win = self.win
        if getattr(win, '_cursor_follow_active_key', None) is not None:
            win._cursor_follow_active_key = None
        wt = getattr(win, 'waveform_timeline', None)
        if wt is not None and getattr(wt, '_cursor_follow_active', False):
            try:
                wt.end_cursor_follow()
            except Exception:
                pass

    def setup_hardcoded_shortcuts(self):
        """Registers core Undo/Redo/Export (and macOS Preferences/Minimize) QShortcuts."""
        win = self.win

        win.sc_export = QShortcut(QKeySequence.Save, win, context=Qt.ApplicationShortcut)
        win.sc_export.activated.connect(win._on_export_project)

        win.sc_undo = QShortcut(QKeySequence.Undo, win, context=Qt.ApplicationShortcut)
        win.sc_undo.activated.connect(win.undo_manager.undo)

        win.sc_redo = QShortcut(QKeySequence.Redo, win, context=Qt.ApplicationShortcut)
        win.sc_redo.activated.connect(win.undo_manager.redo)

        win.sc_redo_y = QShortcut(QKeySequence("Ctrl+Y"), win, context=Qt.ApplicationShortcut)
        win.sc_redo_y.activated.connect(win.undo_manager.redo)

        win.sc_redo_shift_z = QShortcut(QKeySequence("Ctrl+Shift+Z"), win, context=Qt.ApplicationShortcut)
        win.sc_redo_shift_z.activated.connect(win.undo_manager.redo)

        if getattr(win, '_is_mac', False):
            win.sc_mac_prefs = QShortcut(QKeySequence.Preferences, win, context=Qt.ApplicationShortcut)
            win.sc_mac_prefs.activated.connect(win._on_settings)
            win.sc_mac_min = QShortcut(QKeySequence("Ctrl+M"), win, context=Qt.ApplicationShortcut)
            win.sc_mac_min.activated.connect(win.showMinimized)

    def apply_dynamic_shortcuts(self):
        """
        Builds (or rebuilds) all dynamic QShortcuts from saved preferences.
        Clears previously registered shortcuts first to prevent duplicates.
        """
        win = self.win

        for sc in getattr(win, '_active_shortcuts', []):
            if not _is_qt_valid(sc):
                continue
            try:
                sc.setEnabled(False)
                sc.setKey(QKeySequence())
                sc.setParent(None)
                sc.deleteLater()
            except RuntimeError:
                pass
        win._active_shortcuts = []
        win._editor_only_shortcuts = set()

        prefs = win.engine.load_preferences() or {}
        shortcuts = {**config.DEFAULT_SETTINGS.get('shortcuts', {}), **prefs.get('shortcuts', {})}

        def _make(seq, slot, editor_only: bool = False, auto_repeat: bool = True):
            """Registers one QShortcut with ApplicationShortcut context."""
            if not seq or seq in ('', 'Ctrl+RMB'):
                return
            try:
                sc = QShortcut(QKeySequence(seq), win, context=Qt.ApplicationShortcut)
                if hasattr(sc, 'setAutoRepeat'):
                    sc.setAutoRepeat(bool(auto_repeat))
                sc.activated.connect(slot)
                win._active_shortcuts.append(sc)
                if editor_only:
                    win._editor_only_shortcuts.add(sc)
            except Exception:
                pass

        # search - editor only, open/toggle search overlay
        _make(shortcuts.get('search', 'Ctrl+F'), win.search_overlay.toggle_search, editor_only=True, auto_repeat=False)

        # open_settings - global non-editor shortcut; Escape closes expanded search_overlay FIRST
        open_settings_seq = shortcuts.get('open_settings', 'Escape')

        def _on_open_settings_shortcut():
            if normalize_shortcut_sequence(open_settings_seq) in ('escape', 'esc'):
                so = getattr(win, 'search_overlay', None)
                if _is_qt_valid(so) and so.property("expanded"):
                    so.close_search()
                    return
            win._on_settings()

        _make(open_settings_seq, _on_open_settings_shortcut, editor_only=False, auto_repeat=False)

        # Connect focusChanged to the real bound method on win so closeEvent cleanly disconnects it
        app = QApplication.instance()
        if app and not getattr(win, '_focus_signal_connected', False):
            app.focusChanged.connect(win._on_app_focus_changed)
            win._focus_signal_connected = True

        def safe_toggle_play():
            if win._is_input_widget():
                return
            if hasattr(win, 'audio_preview') and win.audio_preview.is_preview_active():
                win.audio_preview.toggle_play()

        def safe_shuttle_reverse():
            if win._is_input_widget():
                return
            if hasattr(win, 'audio_preview') and win.audio_preview.is_preview_active():
                win.audio_preview.shuttle_reverse()

        def safe_shuttle_stop():
            if win._is_input_widget():
                return
            if hasattr(win, 'audio_preview') and win.audio_preview.is_preview_active():
                win.audio_preview.shuttle_stop()

        def safe_shuttle_forward():
            if win._is_input_widget():
                return
            if hasattr(win, 'audio_preview') and win.audio_preview.is_preview_active():
                win.audio_preview.shuttle_forward()

        def safe_skip_backward():
            if win._is_input_widget():
                return
            if hasattr(win, 'audio_preview') and win.audio_preview.is_preview_active():
                win.audio_preview.skip_backward()

        def safe_skip_forward():
            if win._is_input_widget():
                return
            if hasattr(win, 'audio_preview') and win.audio_preview.is_preview_active():
                win.audio_preview.skip_forward()

        def _active_waveform():
            if win._is_input_widget():
                return None
            wt = getattr(win, 'waveform_timeline', None)
            if wt is not None and wt.isVisible() and getattr(wt, '_duration', 0.0) > 0:
                return wt
            return None

        def safe_timeline_zoom_in():
            wt = _active_waveform()
            if wt is not None:
                wt.zoom_in()

        def safe_timeline_zoom_out():
            wt = _active_waveform()
            if wt is not None:
                wt.zoom_out()

        def safe_timeline_zoom_fit():
            wt = _active_waveform()
            if wt is not None:
                wt.zoom_fit()

        def safe_timeline_prev_word():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_to_adjacent_word(-1)

        def safe_timeline_next_word():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_to_adjacent_word(1)

        def safe_timeline_home():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_to_start(sync_resolve=False)

        def safe_timeline_end():
            wt = _active_waveform()
            if wt is not None:
                wt.jump_to_end(sync_resolve=False)

        def safe_timeline_toggle_snap():
            if win._is_input_widget():
                return
            if not hasattr(win, '_stack') or win._stack.currentIndex() != 2:
                return
            ap = getattr(win, 'audio_preview', None)
            if ap is not None and hasattr(ap, 'btn_snap_magnet'):
                ap.btn_snap_magnet.setChecked(not ap.btn_snap_magnet.isChecked())
                ap.toggle_snap()
            else:
                wt = _active_waveform()
                if wt is not None:
                    wt.set_snap_enabled(not getattr(wt, '_snap_enabled', True))

        _make(shortcuts.get('play_stop', 'Space'), safe_toggle_play, editor_only=True, auto_repeat=False)
        _make(shortcuts.get('shuttle_reverse', 'J'), safe_shuttle_reverse, editor_only=True)
        _make(shortcuts.get('shuttle_stop', 'K'), safe_shuttle_stop, editor_only=True)
        _make(shortcuts.get('shuttle_forward', 'L'), safe_shuttle_forward, editor_only=True)
        _make(shortcuts.get('skip_backward', 'Left'), safe_skip_backward, editor_only=True)
        _make(shortcuts.get('skip_forward', 'Right'), safe_skip_forward, editor_only=True)

        # Configurable DaVinci Resolve 1:1 Timeline Shortcuts
        sc_zoom_in = shortcuts.get('timeline_zoom_in', 'Ctrl+=')
        _make(sc_zoom_in, safe_timeline_zoom_in, editor_only=True)
        if sc_zoom_in == 'Ctrl+=':
            _make('Ctrl++', safe_timeline_zoom_in, editor_only=True)
        _make(shortcuts.get('timeline_zoom_out', 'Ctrl+-'), safe_timeline_zoom_out, editor_only=True)
        _make(shortcuts.get('timeline_zoom_fit', 'Shift+Z'), safe_timeline_zoom_fit, editor_only=True)
        # Note: timeline_playhead_to_cursor ('C') is handled dynamically in eventFilter for tap + hold-C
        _make(shortcuts.get('timeline_toggle_snap', 'N'), safe_timeline_toggle_snap, editor_only=True, auto_repeat=False)
        _make(shortcuts.get('timeline_prev_word', ','), safe_timeline_prev_word, editor_only=True)
        _make(shortcuts.get('timeline_next_word', '.'), safe_timeline_next_word, editor_only=True)
        _make(shortcuts.get('timeline_go_start', 'Home'), safe_timeline_home, editor_only=True)
        _make(shortcuts.get('timeline_go_end', 'End'), safe_timeline_end, editor_only=True)

        def _check_rb(rb):
            """Selects the given marker radio button only if valid, enabled, and not typing."""
            def _do():
                if win._is_input_widget():
                    return
                if not _is_qt_valid(rb):
                    return
                try:
                    # INVARIANT (Point 10B): Never allow shortcuts to select disabled Green/Blue custom markers.
                    if not rb.isEnabled():
                        return
                    rb.setChecked(True)
                except RuntimeError:
                    pass
            return _do

        if hasattr(win, 'rb_mark_bad'):
            _make(shortcuts.get('mark_red', '1'), _check_rb(win.rb_mark_bad), editor_only=True, auto_repeat=False)
        if hasattr(win, 'rb_mark_repeat'):
            _make(shortcuts.get('mark_blue', '2'), _check_rb(win.rb_mark_repeat), editor_only=True, auto_repeat=False)
        if hasattr(win, 'rb_mark_typo'):
            _make(shortcuts.get('mark_green', '3'), _check_rb(win.rb_mark_typo), editor_only=True, auto_repeat=False)
        if hasattr(win, 'rb_mark_inaudible'):
            _make(shortcuts.get('mark_eraser', '4'), _check_rb(win.rb_mark_inaudible), editor_only=True, auto_repeat=False)

        for entry in classify_marker_entries(prefs.get('custom_markers', [])):
            name = entry['name']
            s_key = f'custom_marker_{name}'
            seq = shortcuts.get(s_key, '')
            if not seq:
                continue
            target_status_id = entry['status_id']
            rb_target = None
            if hasattr(win, 'marker_btn_group') and _is_qt_valid(win.marker_btn_group):
                for rb in win.marker_btn_group.buttons():
                    try:
                        if rb.property('status_id') == target_status_id and rb.text().endswith(f'({name})'):
                            rb_target = rb
                            break
                    except RuntimeError:
                        pass
            if rb_target is not None:
                _make(seq, _check_rb(rb_target), editor_only=True, auto_repeat=False)

        win._update_shortcut_enabled_states()

    def handle_event_filter(self, watched: QObject, event: QEvent) -> Optional[bool]:
        """
        Handles hold-C cursor-follow, editor-gated playback fallback keys, and
        sidebar action button tooltips. Returns True/False if handled, None otherwise.
        Always dispatches helper calls through win so lightweight test hosts work seamlessly.
        """
        win = self.win
        etype = event.type()
        if etype == QEvent.Type.WindowDeactivate:
            win._cancel_cursor_follow()
        elif etype == QEvent.Type.KeyRelease:
            held_key = getattr(win, '_cursor_follow_active_key', None)
            if held_key is not None:
                if hasattr(event, 'isAutoRepeat') and event.isAutoRepeat():
                    return True
                try:
                    kval = int(event.key())
                    if kval == held_key or kval in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
                        if kval == held_key:
                            win._cancel_cursor_follow()
                            return True
                        # If a modifier-based combo (e.g. Shift+C) lost its modifier, end follow too
                        scs = win._get_configured_shortcuts_dict()
                        c_seq = str(scs.get('timeline_playhead_to_cursor', 'C') or '').strip()
                        if '+' in c_seq:
                            win._cancel_cursor_follow()
                except Exception:
                    win._cancel_cursor_follow()
        elif etype == QEvent.Type.KeyPress:
            if not win.isActiveWindow() or QApplication.activeWindow() is not win:
                return None
            if QApplication.activeModalWidget() is not None:
                return None
            if win._is_input_widget():
                return None
            canvas = getattr(win, 'text_canvas', None)
            if canvas is not None and (
                getattr(canvas, '_inline_editor', None) is not None
                or getattr(canvas, '_inline_container', None) is not None
            ):
                return None
            try:
                scs = win._get_configured_shortcuts_dict()
                key_val = event.key()
                mods = event.modifiers()
                mod_val = mods.value if hasattr(mods, 'value') else int(mods)
                kp_mask = Qt.KeypadModifier.value if hasattr(Qt.KeypadModifier, 'value') else int(Qt.KeypadModifier)
                combo = key_val | (mod_val & ~kp_mask)
                seq_str = QKeySequence(combo).toString()
                norm_seq = normalize_shortcut_sequence(seq_str)

                # HF-07: Dynamic tap / hold Playhead-to-Cursor shortcut (default 'C')
                is_editor_page = bool(hasattr(win, '_stack') and win._stack.currentIndex() == 2)
                c_key = normalize_shortcut_sequence(scs.get('timeline_playhead_to_cursor', 'C'))
                if is_editor_page and c_key and norm_seq and norm_seq == c_key:
                    wt = getattr(win, 'waveform_timeline', None)
                    if wt is not None and wt.isVisible() and getattr(wt, '_duration', 0.0) > 0:
                        if hasattr(event, 'isAutoRepeat') and event.isAutoRepeat():
                            return True
                        if getattr(win, '_cursor_follow_active_key', None) is None:
                            win._cursor_follow_active_key = int(key_val)
                            wt.begin_cursor_follow()
                        return True

                if is_editor_page and hasattr(win, 'audio_preview') and getattr(win.audio_preview, 'is_preview_active', lambda: False)():
                    play_key = normalize_shortcut_sequence(scs.get('play_stop', 'Space'))
                    back_key = normalize_shortcut_sequence(scs.get('skip_backward', 'Left'))
                    fwd_key = normalize_shortcut_sequence(scs.get('skip_forward', 'Right'))

                    if play_key and norm_seq == play_key:
                        if hasattr(event, 'isAutoRepeat') and event.isAutoRepeat():
                            return True
                        win.audio_preview.toggle_play()
                        return True
                    elif back_key and norm_seq == back_key:
                        win.audio_preview.skip_backward()
                        return True
                    elif fwd_key and norm_seq == fwd_key:
                        win.audio_preview.skip_forward()
                        return True
            except Exception:
                pass
        elif etype == QEvent.Type.Enter:
            btn_standalone = getattr(win, 'btn_analyze_standalone', None)
            btn_clear = getattr(win, 'btn_clear_transcript', None)
            if watched in (btn_standalone, btn_clear):
                from PySide6.QtCore import QTimer
                from gui.widgets.tooltip import TOOLTIP_DELAY_MS
                if getattr(self, '_action_tt_timer', None) is None:
                    self._action_tt_timer = QTimer(win)
                    self._action_tt_timer.setSingleShot(True)
                    self._action_tt_timer.timeout.connect(self._flush_action_tooltip)
                self._action_tt_target = watched
                self._action_tt_key = "tooltip_standalone" if watched == btn_standalone else "tooltip_clear_all_markings"
                self._action_tt_right = (watched == btn_clear)
                tip = getattr(win, 'shared_tooltip', None)
                if tip is not None and tip.isVisible():
                    self._action_tt_timer.stop()
                    self._flush_action_tooltip()
                else:
                    self._action_tt_timer.start(TOOLTIP_DELAY_MS)
        elif etype in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            if watched in (getattr(win, 'btn_analyze_standalone', None), getattr(win, 'btn_clear_transcript', None)):
                t = getattr(self, '_action_tt_timer', None)
                if t is not None:
                    t.stop()
                self._action_tt_target = None
                tip = getattr(win, 'shared_tooltip', None)
                if tip is not None:
                    tip.hide()

        return None

    def _flush_action_tooltip(self):
        win = self.win
        watched = getattr(self, '_action_tt_target', None)
        tip = getattr(win, 'shared_tooltip', None)
        if watched is None or tip is None:
            return
        try:
            if not watched.isVisible():
                return
            tip.show_at(watched, win.txt(self._action_tt_key), is_right_side=self._action_tt_right)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Always-on-Top, Maximization & Window Helpers
    # ------------------------------------------------------------------

    def enforce_native_always_on_top(self):
        """Re-applies native always-on-top state after window state transitions."""
        win = self.win
        try:
            enable = bool(getattr(win, '_always_on_top_active', False))
            if win.isVisible() and win.testAttribute(Qt.WA_WState_Created):
                os_doc = getattr(getattr(win, 'engine', None), 'os_doc', None)
                if os_doc:
                    win_id = int(win.winId())
                    if getattr(os_doc, 'is_win', False) and hasattr(os_doc, 'is_window_topmost'):
                        if os_doc.is_window_topmost(win_id) != enable:
                            os_doc.set_always_on_top(win_id, enable)
                    elif enable:
                        os_doc.set_always_on_top(win_id, True)
        except Exception:
            pass

    def apply_always_on_top(self, enable: bool):
        """Toggles always-on-top natively when available with Qt flag fallback."""
        win = self.win
        enable = bool(enable)
        win._always_on_top_active = enable
        native_ok = False
        try:
            win_id = int(win.winId()) if win.testAttribute(Qt.WA_WState_Created) else 0
            if win_id and hasattr(win, 'engine') and hasattr(win.engine, 'os_doc'):
                native_ok = bool(win.engine.os_doc.set_always_on_top(win_id, enable))
        except Exception:
            native_ok = False

        if not native_ok or not win.isVisible():
            win.setWindowFlag(Qt.WindowStaysOnTopHint, enable)
            if win.isVisible():
                if win.isMaximized():
                    win.showMaximized()
                elif win.isFullScreen():
                    win.showFullScreen()
                else:
                    win.show()
                if win.testAttribute(Qt.WA_WState_Created) and hasattr(win, 'engine') and hasattr(win.engine, 'os_doc'):
                    try:
                        win.engine.os_doc.set_always_on_top(int(win.winId()), enable)
                    except Exception:
                        pass

        dlg = getattr(win, '_settings_dialog', None)
        if dlg is not None and hasattr(dlg, 'set_always_on_top_state'):
            dlg.set_always_on_top_state(win._always_on_top_active)

    def maximize_on_active_screen(self, show: bool = True):
        """
        Prepares default normal geometry on the cursor's monitor and maximizes cleanly.
        On macOS, restores Fullscreen Space, Maximized, or clamped saved custom geometry.
        """
        win = self.win
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        is_mac = (sys.platform == "darwin")
        default_ratio = 0.80 if is_mac else 0.70

        win.init_normal_geometry(
            saved_w=None,
            saved_h=None,
            screen=screen,
            ratio=default_ratio,
            min_w=config.S(640),
            min_h=config.S(460),
            apply_geometry=True,
            always_restore_default=False,
        )

        if is_mac:
            prefs = win.engine.load_preferences() or {}
            win._mac_saved_fullscreen = bool(prefs.get("mac_window_fullscreen", False))
            win._mac_saved_maximized = bool(prefs.get("mac_window_maximized", True))
            saved_geo = prefs.get("mac_window_geometry")
            screen_rects = []
            for s in QGuiApplication.screens():
                ag = s.availableGeometry()
                screen_rects.append((ag.left(), ag.top(), ag.width(), ag.height()))
            fallback_rect = None
            if screen is not None:
                sg = screen.availableGeometry()
                fallback_rect = (sg.left(), sg.top(), sg.width(), sg.height())
            clamped = clamp_window_rect_to_screen(
                saved_geo,
                screen_rects,
                fallback_rect,
                config.S(640),
                config.S(460),
            )
            if clamped is not None:
                clamped_rect = QRect(*clamped)
                win.setGeometry(clamped_rect)
                win._default_normal_rect = clamped_rect
                win._default_normal_size = clamped_rect.size()
            if show:
                win.show_initial_window()
        else:
            if show:
                win.showMaximized()

    def show_initial_window(self):
        """Shows the main window cleanly at startup."""
        win = self.win
        if sys.platform == "darwin":
            if getattr(win, "_mac_saved_fullscreen", False):
                win.show()
                QTimer.singleShot(50, win.showFullScreen)
            elif getattr(win, "_mac_saved_maximized", True):
                win.showMaximized()
            else:
                win.show()
        else:
            win.showMaximized()

    def on_settings(self, initial_section: str = None):
        """Opens independent Settings window cleanly (non-modal so Alt+Tab works freely)."""
        win = self.win
        dlg = win._get_settings_dialog()
        if initial_section and hasattr(dlg, 'open_section'):
            dlg.open_section(initial_section)
        if hasattr(dlg, 'present'):
            dlg.present()
        else:
            dlg.show()
            if dlg.isMinimized():
                dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()
        win._update_shortcut_enabled_states()

    def scroll_to_word_in_transcript(self, word_obj):
        """Locates word_obj in the transcript canvas, centers it vertically, and flashes halo."""
        win = self.win
        canvas = getattr(win, 'text_canvas', None)
        if canvas is not None and hasattr(canvas, 'scroll_and_highlight_word'):
            return canvas.scroll_and_highlight_word(word_obj)
        return False
