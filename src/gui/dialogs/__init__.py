#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: __init__.py
ROLE: GUI Dialogs Package
DESCRIPTION:
Package initialization for all dialog components.
"""

from .splash_screen import SplashScreen
from .telemetry_popup import TelemetryPopup
from .crash_report_dialog import CrashReportConsentDialog
from .msgbox import CustomMsgBox
from .update_dialog import UpdateCheckThread, UpdateNotifyDialog
from .marker_dialog import MarkerDialog
from .hidden_words_dialog import HiddenWordsDialog
from .unsaved_changes_dialog import UnsavedChangesDialog
from .settings_dialog import SettingsDialog
from .export_dialog import ExportDialog
from .v4_migration_dialog import V4MigrationDialog
from .overlay import (
    GlobalAppFilter, SidebarDragZone, MarkerDragZone, MarkerRowWidget, AnimatedDimOverlay
)

__all__ = [
    "SplashScreen",
    "TelemetryPopup",
    "CrashReportConsentDialog",
    "CustomMsgBox",
    "UpdateCheckThread",
    "UpdateNotifyDialog",
    "MarkerDialog",
    "HiddenWordsDialog",
    "UnsavedChangesDialog",
    "SettingsDialog",
    "ExportDialog",
    "V4MigrationDialog",
    "GlobalAppFilter",
    "SidebarDragZone",
    "MarkerDragZone",
    "MarkerRowWidget",
    "AnimatedDimOverlay",
]

