#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: __init__.py
ROLE: GUI Widget
DESCRIPTION:
Python package initialization file.
"""

from .buttons import QPushButton, MarqueeRadioButton, ToggleSwitch, ShortcutCaptureButton, MouseShortcutCaptureButton, AnimatedPlayerButton, AudioToggleTab, SidebarButton, CustomDropdown, TitleDropdown, SpeedDropdown, MultiSelectDropdown, SearchableDropdown, AssembleArrowButton, AssembleSplitButton, TrackSquareCheckbox
from .tooltip import (
    IDETooltip,
    TooltipSpec,
    TooltipScheduler,
    TOOLTIP_DELAY_MS,
    TOOLTIP_MAX_WIDTH,
    TOOLTIP_RAW_MAX_WIDTH,
    set_tooltip_spec,
    get_tooltip_spec,
    register_tooltip_formatter,
    format_tooltip_key,
    resolve_tooltip_widget,
)
from .labels import QLabel, MarqueeLabel
from .layouts import FlowLayout, MainPanelWidget
from .progress_bar import LiquidProgressBar
from .language_selector import _LangPickerDialog
from .splitters import GripHandle, GripSplitter
from .text_edits import WrappingPlaceholderTextEdit, SBSTextEdit
from .sliders import JumpSlider
