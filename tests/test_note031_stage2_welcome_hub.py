#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Fast regression tests for Note #031 Stage 2 (Minimalist Welcome Hub)
and Stage 1 P2 hardening fixes.
Target runtime: < 3s (zero full BadWordsGUI instantiation).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QCoreApplication, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QWidget

import config
from engine.bws_project import atomic_write_json, inspect_recovery_candidate
from engine.project_library import ProjectLibrary
from gui.controllers.welcome_controller import WelcomeController
from gui.dialogs.settings_tabs.general_tab import GeneralTabMixin
from gui.views.welcome_hub import (
    ProjectRenameDialog,
    filter_hub_projects,
    format_duration_compact,
    format_saved_at_compact,
    format_word_count_compact,
)
from gui.views.welcome_view import build_welcome_view

_APP = QApplication.instance() or QApplication([])

ALL_LOCALES = ("en", "pl", "de", "es", "fr", "it", "nl", "pt", "ru", "uk", "zh")
HUB_KEYS = (
    "welcome_hub_subtitle",
    "welcome_card_resolve_title",
    "welcome_card_resolve_desc",
    "welcome_card_resolve_not_installed",
    "welcome_card_file_title",
    "welcome_card_file_desc",
    "welcome_card_file_ready",
    "welcome_card_continue_title",
    "welcome_card_continue_desc",
    "welcome_card_continue_empty",
    "welcome_import_bar_title",
    "welcome_import_bar_desc",
    "welcome_recent_title",
    "welcome_recent_search_ph",
    "welcome_recent_empty_title",
    "welcome_recent_empty_desc",
    "welcome_recent_no_match",
    "hub_col_project",
    "hub_col_source",
    "hub_col_length",
    "hub_col_words",
    "hub_col_saved",
    "hub_source_local_file",
    "hub_source_resolve",
    "hub_row_more_actions",
    "btn_back_to_projects",
    "menu_proj_open",
    "menu_proj_pin",
    "menu_proj_unpin",
    "menu_proj_rename",
    "menu_proj_export_copy",
    "menu_proj_delete",
    "dlg_rename_project_title",
    "dlg_rename_project_lbl",
    "dlg_rename_project_ph",
    "msg_delete_project_title",
    "msg_delete_project_desc",
    "msg_export_copy_success",
    "msg_export_copy_failed",
    "msg_delete_project_failed",
)


def _make_min_bws(path: str, name: str = "Demo") -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pkt = {
        "version": config.VERSION,
        "words_data": [{"id": 0, "text": "Hello", "start": 0.0, "end": 0.5, "meta_audio_duration": 12.0}],
        "transcription_source": {"source_type": "file", "source_files": [f"{name}.mp4"], "timeline_name": name},
    }
    man = {"project_name": name, "timeline_name": name, "badwords_version": config.VERSION}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("project.json", json.dumps(pkt))
        zf.writestr("manifest.json", json.dumps(man))


def _make_packet(name: str, source_type: str = "resolve", resolve_project: str = "StudioProj", dur: float = 120.0):
    return {
        "words_data": [
            {"id": 0, "text": "One", "start": 0.0, "end": 0.4, "meta_audio_duration": dur},
            {"id": 1, "text": "Two", "start": 0.45, "end": 0.9},
        ],
        "transcription_source": {
            "source_type": source_type,
            "timeline_name": name if source_type == "resolve" else "",
            "source_files": [f"{name}.mp4"] if source_type == "file" else [],
        },
    }


class _FakeEngine:
    def __init__(self, prefs=None, resolve_installed=False, resolve_connected=False):
        self._prefs = dict(prefs or {})
        self.os_doc = MagicMock()
        self.os_doc.get_resolve_installation_info.return_value = {
            "installed": resolve_installed,
            "edition": "Studio" if resolve_installed else "None",
        }
        self.resolve_handler = MagicMock()
        self.resolve_handler.is_connected.return_value = resolve_connected
        self.resolve_handler.is_bridge_connected.return_value = False
        self.resolve_handler.get_current_project_name.return_value = "PodcastS2" if resolve_connected else ""
        self.resolve_handler.get_resolve_edition_info.return_value = {
            "installed": resolve_installed,
            "edition": "Studio" if resolve_installed else "None",
            "is_mas": False,
        }
        self.resolve_handler.is_mas_sandbox_active.return_value = False
        self.resolve_handler._cached_timeline_tracks = {}
        self.resolve_handler._tracks_cache = {}
        self.resolve_handler.bridge_client = None

    def load_preferences(self):
        return dict(self._prefs)

    def save_preferences(self, updates):
        if isinstance(updates, dict):
            self._prefs.update(updates)


class _DummyWelcomeWin(QWidget):
    def __init__(self, engine, project_library=None, lang="en"):
        super().__init__()
        self.engine = engine
        self.lang = lang
        self.project_library = project_library
        self.shared_tooltip = None
        self._is_closing = False
        self._rebuilding_scale = False
        self._startup_skip_resolve_refresh = False
        self.welcome_ctrl = WelcomeController(self)
        self.opened_library_ids = []
        self.imported_paths = []
        self.populate_calls = []

    def txt(self, key, default=None):
        trans = config.TRANS.get(self.lang) or config.TRANS.get("en") or {}
        if key in trans:
            return trans[key]
        return (config.TRANS.get("en") or {}).get(key, default if default is not None else key)

    def _create_info_icon(self, tip_key):
        lbl = QLabel("i")
        lbl.custom_tooltip_text = tip_key
        return lbl

    def _save_single_pref(self, key, value):
        self.engine.save_preferences({key: value})

    def _on_settings(self):
        pass

    def _on_import_project(self, override_path=None):
        self.imported_paths.append(override_path)

    def open_library_project(self, project_id):
        self.opened_library_ids.append(project_id)
        return True

    def _on_start_analysis(self):
        pass

    def _on_import_script(self):
        pass

    def _on_fast_silence(self):
        pass

    def _on_more_accurate_toggled(self, checked):
        pass

    def _refresh_davinci_connection(self):
        pass

    def _populate_timeline_track_combos(self, *_args, should_refresh=None):
        self.populate_calls.append(should_refresh)

    def _on_timeline_selected(self, *args):
        pass

    def _sync_script_edit_height(self, animated=False):
        pass


def _make_url_mime(paths: list[str]) -> QMimeData:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
    return mime


class TestStage1P2Hardening(unittest.TestCase):
    def test_clear_unpinned_disabled_when_only_pinned_and_active_remain(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = ProjectLibrary(os.path.join(tmp, "projects"))
            p_pin = os.path.join(lib.library_dir, "proj_pinned_001.bws")
            p_act = os.path.join(lib.library_dir, "proj_active_002.bws")
            p_free = os.path.join(lib.library_dir, "proj_free_003.bws")
            for p in (p_pin, p_act, p_free):
                _make_min_bws(p)
            lib.register_or_update_project("proj_pinned_001", p_pin, _make_packet("Pinned"))
            lib.set_pinned("proj_pinned_001", True)
            lib.register_or_update_project("proj_active_002", p_act, _make_packet("Active"))

            class _TabStub(GeneralTabMixin):
                def __init__(self, library, active_ids):
                    self._lib = library
                    self._active = set(active_ids)
                    self.lbl_project_library_usage = QLabel("")
                    self.btn_clear_unpinned_projects = QPushButton("Clear")

                def _get_project_library(self):
                    return self._lib

                def _get_active_project_ids(self):
                    return set(self._active)

                def txt(self, key, default=""):
                    return default

            stub = _TabStub(lib, {"proj_active_002"})
            stub._refresh_project_library_usage()
            self.assertFalse(stub.btn_clear_unpinned_projects.isEnabled())

            # Adding a second unpinned project enables Clear unpinned
            lib.register_or_update_project("proj_free_003", p_free, _make_packet("Free"))
            stub._refresh_project_library_usage()
            self.assertTrue(stub.btn_clear_unpinned_projects.isEnabled())

    def test_reconcile_index_skips_external_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            ext_dir = os.path.join(tmp, "outside")
            lib_dir = os.path.join(tmp, "projects")
            os.makedirs(ext_dir)
            lib = ProjectLibrary(lib_dir)
            ext_bws = os.path.join(ext_dir, "proj_outside_01.bws")
            _make_min_bws(ext_bws, "Outside")
            link_path = os.path.join(lib_dir, "proj_outside_01.bws")
            try:
                os.symlink(ext_bws, link_path)
            except OSError:
                self.skipTest("Symlinks not permitted in environment")
            changes = lib.reconcile_index()
            self.assertEqual(changes, 0)
            self.assertIsNone(lib.get_project("proj_outside_01"))

    def test_delete_project_returns_false_and_keeps_index_on_oserror(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = ProjectLibrary(os.path.join(tmp, "projects"))
            p1 = lib.get_bws_path("proj_keep_0001")
            _make_min_bws(p1, "Keep")
            lib.register_or_update_project("proj_keep_0001", p1, _make_packet("Keep"))
            with patch("engine.project_library.os.remove", side_effect=OSError("locked")):
                self.assertFalse(lib.delete_project("proj_keep_0001"))
            self.assertIsNotNone(lib.get_project("proj_keep_0001"))

    def test_prune_to_limit_rejects_bool(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = ProjectLibrary(os.path.join(tmp, "projects"))
            for i in range(3):
                pid = f"proj_bool_{i:04d}"
                bp = lib.get_bws_path(pid)
                _make_min_bws(bp, pid)
                lib.register_or_update_project(pid, bp, _make_packet(pid))
            evicted = lib.prune_to_limit(True)
            self.assertEqual(evicted, [])
            self.assertEqual(len(lib.list_projects()), 3)

    def test_inspect_recovery_candidate_rejects_invalid_project_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            saves_dir = os.path.join(tmp, "saves")
            autosave_dir = os.path.join(saves_dir, "autosave")
            proj_dir = os.path.join(saves_dir, "projects")
            os.makedirs(autosave_dir)
            os.makedirs(proj_dir)
            bws_path = os.path.join(proj_dir, "proj_valid_1234.bws")
            _make_min_bws(bws_path, "Safe")
            atomic_write_json(
                os.path.join(autosave_dir, "recovery_meta.json"),
                {
                    "bws_path": bws_path,
                    "project_id": "../evil_escape",
                    "project_name": "Safe",
                    "timestamp": "2026-12-31 12:00:00",
                    "saved_at": time.time(),
                },
            )
            cand = inspect_recovery_candidate(autosave_dir)
            self.assertIsNotNone(cand)
            self.assertIsNone(cand.get("project_id"))


class TestWelcomeHubHelpersAndI18n(unittest.TestCase):
    def test_formatters_and_filter(self):
        self.assertEqual(format_duration_compact(0), "-")
        self.assertEqual(format_duration_compact(125), "2:05")
        self.assertEqual(format_duration_compact(3725), "1:02:05")
        self.assertEqual(format_word_count_compact(0), "-")
        self.assertEqual(format_word_count_compact(1420), "1 420")
        self.assertEqual(format_saved_at_compact({"saved_at_str": "2026-12-31 17:45:12"}), "2026-12-31 17:45")

        items = [
            {"display_name": "Interview Ep1", "resolve_project": "StudioS1", "timeline_name": "Main", "source_files": []},
            {"display_name": "Camera Review", "resolve_project": "", "timeline_name": "", "source_files": ["sony_a7.mp4"]},
        ]
        self.assertEqual(len(filter_hub_projects(items, "sony")), 1)
        self.assertEqual(len(filter_hub_projects(items, "studios1")), 1)
        self.assertEqual(len(filter_hub_projects(items, "")), 2)

    def test_static_invariants_and_11_locale_parity(self):
        import ast
        import io
        import tokenize

        hub_src = (ROOT / "src" / "gui" / "views" / "welcome_hub.py").read_text(encoding="utf-8")
        self.assertNotIn("\u2014", hub_src)
        self.assertNotIn("\u2013", hub_src)
        # Check real code (excluding comments and all docstrings) for forbidden Qt APIs
        tree = ast.parse(hub_src)
        doc_ranges = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
                    dn = node.body[0]
                    doc_ranges.add((dn.lineno, dn.end_lineno))
        code_lines = []
        for tok in tokenize.generate_tokens(io.StringIO(hub_src).readline):
            if tok.type == tokenize.COMMENT:
                continue
            if any(s <= tok.start[0] <= e for s, e in doc_ranges):
                continue
            code_lines.append(tok.string)
        code_joined = " ".join(code_lines)
        self.assertNotIn("QToolTip", code_joined)
        self.assertNotIn("setToolTip", code_joined)
        self.assertNotIn("QGraphicsOpacityEffect", code_joined)

        en_data = json.loads((ROOT / "src" / "i18n" / "en.json").read_text(encoding="utf-8"))
        en_keys = set(en_data.keys())
        for loc in ALL_LOCALES:
            data = json.loads((ROOT / "src" / "i18n" / f"{loc}.json").read_text(encoding="utf-8"))
            self.assertEqual(set(data.keys()), en_keys, f"Key mismatch in {loc}.json")
            for k in HUB_KEYS:
                val = data[k]
                self.assertTrue(isinstance(val, str) and val.strip(), f"Empty {loc}.{k}")
                self.assertNotIn("\u2014", val)
                self.assertNotIn("\u2013", val)
        pl_data = json.loads((ROOT / "src" / "i18n" / "pl.json").read_text(encoding="utf-8"))
        self.assertRegex(pl_data["welcome_card_file_title"], r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")


class TestWelcomeHubWidgetAndIntegration(unittest.TestCase):
    def setUp(self):
        self._orig_scale = config.UI_SCALE_PERCENT
        config.set_ui_scale(100)

    def tearDown(self):
        config.set_ui_scale(self._orig_scale)

    def _populate_lib(self, tmp: str) -> tuple[ProjectLibrary, str, str, str]:
        lib = ProjectLibrary(os.path.join(tmp, "projects"))
        p_old_pin = lib.get_bws_path("proj_old_pinned")
        p_newest = lib.get_bws_path("proj_newest_file")
        p_mid = lib.get_bws_path("proj_mid_resolve")
        for p, nm in ((p_old_pin, "OldPinned"), (p_newest, "NewestFile"), (p_mid, "MidResolve")):
            _make_min_bws(p, nm)
        lib.register_or_update_project("proj_old_pinned", p_old_pin, _make_packet("OldPinned", "resolve"), resolve_project="ShowA")
        lib.set_pinned("proj_old_pinned", True)
        time.sleep(0.01)
        lib.register_or_update_project("proj_mid_resolve", p_mid, _make_packet("MidResolve", "resolve"), resolve_project="ShowB")
        time.sleep(0.01)
        lib.register_or_update_project("proj_newest_file", p_newest, _make_packet("NewestFile", "file"))
        return lib, "proj_old_pinned", "proj_mid_resolve", "proj_newest_file"

    def test_stage_switching_drops_empty_and_resolve_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _FakeEngine(resolve_installed=False, resolve_connected=False)
            lib = ProjectLibrary(os.path.join(tmp, "projects"))
            win = _DummyWelcomeWin(eng, project_library=lib)
            with patch("gui.views.welcome_view.is_embedded_in_resolve", return_value=False):
                page = build_welcome_view(win)
            try:
                page.resize(1280, 800)
                page.show()
                QCoreApplication.processEvents()

                # Default hub stage
                self.assertEqual(page._view_stage, "hub")
                self.assertTrue(page.welcome_hub.isVisible())
                self.assertFalse(page.welcome_root.isVisible())
                self.assertFalse(page.btn_welcome_back.isVisible())
                # Resolve not installed -> dimmed without RPCs
                self.assertFalse(page.welcome_hub.card_resolve.isEnabled())
                self.assertIsNone(page.welcome_hub.card_resolve.graphicsEffect())
                eng.resolve_handler.get_all_timelines.assert_not_called()
                eng.resolve_handler.refresh_context.assert_not_called()
                # Empty library -> continue card disabled, zero opacity effect
                self.assertFalse(page.welcome_hub.card_continue.isEnabled())
                self.assertIsNone(page.welcome_hub.card_continue.graphicsEffect())
                self.assertEqual(len(page.welcome_hub.rows), 0)
                self.assertFalse(hasattr(win, "combo_model"))

                # Click Local file card -> config stage
                page.welcome_hub.card_file.clicked.emit()
                QCoreApplication.processEvents()
                self.assertEqual(page._view_stage, "config")
                self.assertEqual(win.current_source_type, "file")
                self.assertTrue(page.btn_welcome_back.isVisible())

                # Click Back -> hub stage
                page.btn_welcome_back.click()
                QCoreApplication.processEvents()
                self.assertEqual(page._view_stage, "hub")
                self.assertTrue(page.welcome_hub.isVisible())
                self.assertFalse(page.btn_welcome_back.isVisible())

                # Media drop onto Local file card
                media_p = os.path.join(tmp, "sample.wav")
                Path(media_p).write_bytes(b"RIFF")
                with patch.object(win.drop_zone_0, "_start_async_duration_probe"):
                    mime = _make_url_mime([media_p])
                    de = QDragEnterEvent(QPointF(10, 10).toPoint(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                    page.welcome_hub.card_file.dragEnterEvent(de)
                    self.assertTrue(de.isAccepted())
                    drop = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                    page.welcome_hub.card_file.dropEvent(drop)
                    QCoreApplication.processEvents()
                self.assertEqual(page._view_stage, "config")
                self.assertEqual(win.drop_zone_0.get_files(), [os.path.abspath(media_p)])

                # .bws drop onto import bar
                page.show_hub(animated=False)
                bws_drop = os.path.join(tmp, "import_me.bws")
                _make_min_bws(bws_drop, "Imported")
                mime_bws = _make_url_mime([bws_drop])
                drop_bws = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime_bws, Qt.LeftButton, Qt.NoModifier)
                page.welcome_hub.import_bar.dropEvent(drop_bws)
                self.assertEqual(win.imported_paths, [os.path.abspath(bws_drop)])
            finally:
                win.drop_zone_0.stop_probe_worker(wait_ms=200)
                page.deleteLater()
                win.deleteLater()

    def test_populated_library_pin_filter_rename_export_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib, pid_pin, pid_mid, pid_new = self._populate_lib(tmp)
            eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
            win = _DummyWelcomeWin(eng, project_library=lib)
            with patch("gui.views.welcome_view.is_embedded_in_resolve", return_value=False):
                page = build_welcome_view(win)
            try:
                page.resize(1280, 800)
                page.show()
                QCoreApplication.processEvents()

                # Pinned first in table, newest (ignoring pin) on Continue card!
                self.assertEqual([r.project_id for r in page.welcome_hub.rows], [pid_pin, pid_new, pid_mid])
                self.assertTrue(page.welcome_hub.card_continue.isEnabled())
                page.welcome_hub.card_continue.clicked.emit()
                self.assertEqual(win.opened_library_ids, [pid_new])

                # Filter
                page.welcome_hub.search_input.setText("midresolve")
                QCoreApplication.processEvents()
                self.assertEqual([r.project_id for r in page.welcome_hub.rows], [pid_mid])
                page.welcome_hub.search_input.setText("")
                QCoreApplication.processEvents()

                # Unpin
                page.welcome_hub.projectPinRequested.emit(pid_pin, False)
                self.assertEqual([r.project_id for r in page.welcome_hub.rows], [pid_new, pid_mid, pid_pin])

                # Rename via ProjectRenameDialog
                with patch("gui.views.welcome_view.ProjectRenameDialog") as mock_dlg:
                    inst = mock_dlg.return_value
                    inst.exec.return_value = QDialog.Accepted
                    inst.get_new_name.return_value = "Renamed Show"
                    page.welcome_hub.projectRenameRequested.emit(pid_mid)
                self.assertEqual(lib.get_project(pid_mid)["display_name"], "Renamed Show")

                # Export copy
                dest_copy = os.path.join(tmp, "copied.bws")
                with patch("gui.views.welcome_view.QFileDialog.getSaveFileName", return_value=(dest_copy, "BadWords Save (*.bws)")), \
                     patch("gui.dialogs.msgbox.CustomMsgBox") as mock_mb:
                    mock_mb.return_value.exec.return_value = QDialog.Accepted
                    page.welcome_hub.projectExportCopyRequested.emit(pid_new)
                self.assertTrue(os.path.isfile(dest_copy))

                # Delete
                with patch("gui.dialogs.msgbox.CustomMsgBox") as mock_mb:
                    mock_mb.return_value.exec.return_value = QDialog.Accepted
                    page.welcome_hub.projectDeleteRequested.emit(pid_pin)
                self.assertIsNone(lib.get_project(pid_pin))
                self.assertEqual(len(page.welcome_hub.rows), 2)

                # Rename dialog validation
                rdlg = ProjectRenameDialog(win, "Original")
                rdlg.input_name.setText("   ")
                self.assertFalse(rdlg.btn_save.isEnabled())
                rdlg.input_name.setText("  New Title  ")
                self.assertTrue(rdlg.btn_save.isEnabled())
                rdlg._on_save()
                self.assertEqual(rdlg.get_new_name(), "New Title")
                rdlg.deleteLater()
            finally:
                page.deleteLater()
                win.deleteLater()

    def test_hub_scales_no_clipping_and_no_opacity_effect(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib, *_ = self._populate_lib(tmp)
            eng = _FakeEngine(resolve_installed=True, resolve_connected=True)
            for scale in (75, 100, 150, 200):
                config.set_ui_scale(scale)
                win = _DummyWelcomeWin(eng, project_library=lib, lang="pl")
                with patch("gui.views.welcome_view.is_embedded_in_resolve", return_value=False):
                    page = build_welcome_view(win)
                try:
                    page.resize(int(1920), int(1080))
                    page.show()
                    QCoreApplication.processEvents()
                    hub = page.welcome_hub
                    self.assertLessEqual(hub.width(), page.width(), f"Hub clipped horizontally at {scale}%")
                    self.assertIsNone(hub.card_resolve.graphicsEffect())
                    self.assertIsNone(hub.card_file.graphicsEffect())
                    self.assertIsNone(hub.card_continue.graphicsEffect())
                    self.assertIsNone(hub.import_bar.graphicsEffect())
                    for row in hub.rows:
                        self.assertIsNone(row.graphicsEffect())
                finally:
                    page.deleteLater()
                    win.deleteLater()


if __name__ == "__main__":
    unittest.main()
