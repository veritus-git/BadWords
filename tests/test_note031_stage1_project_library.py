#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Fast regression tests for Note #031 Stage 1: Multi-Project Library & Auto-Save."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtWidgets import QApplication, QDialog

import config
from engine.bws_project import inspect_recovery_candidate, save_bws_archive
from engine.project_library import (
    INDEX_FILENAME,
    ProjectLibrary,
    compute_packet_metrics,
    format_bytes,
    generate_project_id,
    validate_project_id,
)
from handlers.autosave_manager import AutoSaveManager


def _get_app():
    return QApplication.instance() or QApplication([])


def _make_packet(
    name: str = "Episode 1",
    *,
    source_type: str = "file",
    source_files=None,
    words=None,
    meta_audio_duration=None,
    fast_silence: bool = False,
) -> dict:
    if words is None:
        w0 = {"text": "Hello", "start": 0.0, "end": 0.5}
        if meta_audio_duration is not None:
            w0["meta_audio_duration"] = meta_audio_duration
        if fast_silence:
            w0["meta_is_fast_silence"] = True
            w0["text"] = "[Silence Detection Mode]"
        words = [
            w0,
            {"text": "world", "start": 0.6, "end": 1.2},
            {"text": " ", "start": 1.2, "end": 1.3},
            {"text": "(...)", "start": 1.3, "end": 1.4},
            {"text": "secret", "start": 1.4, "end": 1.6, "is_hidden_word": True},
            {"text": "", "type": "silence", "start": 1.6, "end": 2.4},
            {"text": "mumble", "start": 2.4, "end": 2.8, "is_inaudible": True},
        ]
    snap = {"source_type": source_type, "timeline_name": name}
    if source_files is not None:
        snap["source_files"] = list(source_files)
    return {
        "version": config.VERSION,
        "words_data": words,
        "transcription_source": snap,
    }


def _write_fake_bws(path: str, packet: dict, *, resolve_project: str = "") -> int:
    return save_bws_archive(
        path,
        packet,
        resolve_project=resolve_project,
        badwords_version=config.VERSION,
    )


class TestProjectLibraryPure(unittest.TestCase):
    def test_validate_and_generate_project_id(self):
        seen = set()
        for _ in range(25):
            pid = generate_project_id()
            self.assertEqual(validate_project_id(pid), pid)
            self.assertNotIn(pid, seen)
            seen.add(pid)

        for bad in (
            "",
            "abc",
            "a" * 65,
            "../evil",
            "foo/bar",
            "foo\\bar",
            "proj..123",
            "proj_123\x00",
            "proj_123\n",
            "proj 1234",
            12345,
            None,
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                validate_project_id(bad)

    def test_format_bytes(self):
        self.assertEqual(format_bytes(-10), "0 B")
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(int(12.4 * 1024)), "12.4 KB")
        self.assertEqual(format_bytes(int(42.5 * 1024 * 1024)), "42.5 MB")
        self.assertEqual(format_bytes(int(1.2 * 1024 * 1024 * 1024)), "1.2 GB")

    def test_compute_packet_metrics(self):
        pkt = _make_packet(meta_audio_duration=95.456)
        dur, wc = compute_packet_metrics(pkt)
        self.assertEqual(dur, 95.46)
        self.assertEqual(wc, 2)

        # Fallback to max(end) when meta_audio_duration missing
        pkt_end = _make_packet(
            words=[
                {"word": "one", "start": 0.0, "end": 1.0},
                {"word": "two", "start": 1.0, "end": 4.25},
                {"word": "silence", "type": "silence", "start": 4.25, "end": 6.0},
            ]
        )
        dur, wc = compute_packet_metrics(pkt_end)
        self.assertEqual(dur, 6.0)
        self.assertEqual(wc, 2)

        # Fallback to clips_info sum if larger than max end
        pkt_clips = _make_packet(
            words=[
                {
                    "text": "hi",
                    "start": 0.0,
                    "end": 1.0,
                    "clips_info": [{"duration": 10.0}, {"duration": 5.5}],
                }
            ]
        )
        dur, wc = compute_packet_metrics(pkt_clips)
        self.assertEqual(dur, 15.5)
        self.assertEqual(wc, 1)

        # Fast silence session -> 0 words
        pkt_fs = _make_packet(fast_silence=True, meta_audio_duration=30.0)
        dur, wc = compute_packet_metrics(pkt_fs)
        self.assertEqual(dur, 30.0)
        self.assertEqual(wc, 0)

    def test_corrupt_index_self_heals_and_crud_preserves_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = ProjectLibrary(tmp)
            Path(lib.index_path).write_text("{corrupt json!!!", encoding="utf-8")
            self.assertEqual(lib.list_projects(), [])
            self.assertIsNone(lib.get_most_recent_project())

            pid = lib.generate_project_id()
            bws_path = lib.get_bws_path(pid)
            many_files = [f"C:\\media\\clip_{i}.mp4" for i in range(15)]
            pkt = _make_packet("Original TL", source_type="file", source_files=many_files, meta_audio_duration=12.34)
            _write_fake_bws(bws_path, pkt)

            entry = lib.register_or_update_project(
                pid,
                bws_path,
                pkt,
                resolve_project="ShouldBeClearedInFileMode",
                has_source_xml=True,
                has_source_drt=False,
                badwords_version=config.VERSION,
            )
            self.assertEqual(entry["display_name"], "Original TL")
            self.assertFalse(entry["custom_name"])
            self.assertEqual(entry["source_type"], "file")
            self.assertEqual(entry["resolve_project"], "")
            self.assertEqual(len(entry["source_files"]), 10)
            self.assertEqual(entry["source_files"][0], "clip_0.mp4")
            self.assertTrue(entry["has_source_xml"])
            self.assertFalse(entry["has_source_drt"])
            created_at = entry["created_at"]

            # Rename + pin, then reject empty rename
            self.assertFalse(lib.rename_project(pid, "   "))
            self.assertTrue(lib.rename_project(pid, "  My Custom Name  "))
            self.assertTrue(lib.set_pinned(pid, True))

            # Update preserves custom_name, pinned, created_at
            time.sleep(0.01)
            pkt2 = _make_packet("New Derived TL", source_type="resolve", meta_audio_duration=25.0)
            _write_fake_bws(bws_path, pkt2, resolve_project="Client Edit")
            updated = lib.register_or_update_project(
                pid,
                bws_path,
                pkt2,
                resolve_project="Client Edit",
            )
            self.assertEqual(updated["display_name"], "My Custom Name")
            self.assertTrue(updated["custom_name"])
            self.assertTrue(updated["pinned"])
            self.assertEqual(updated["created_at"], created_at)
            self.assertEqual(updated["resolve_project"], "Client Edit")

            self.assertTrue(lib.delete_project(pid))
            self.assertIsNone(lib.get_project(pid))
            self.assertFalse(os.path.exists(bws_path))

    def test_prune_clear_storage_stats_and_most_recent(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = ProjectLibrary(tmp)
            ids = []
            for i in range(5):
                pid = f"proj_test_{i:02d}_abcdef"
                bws_path = lib.get_bws_path(pid)
                pkt = _make_packet(f"TL {i}")
                _write_fake_bws(bws_path, pkt)
                lib.register_or_update_project(pid, bws_path, pkt, max_projects=0)
                ids.append(pid)
                time.sleep(0.005)

            # Pin oldest (0) and protect second-oldest (1)
            self.assertTrue(lib.set_pinned(ids[0], True))
            # max_projects=0 is unlimited
            self.assertEqual(lib.prune_to_limit(0), [])

            # Prune unpinned to 2 while protecting ids[1]: unpinned are [1,2,3,4], oldest unprotected is 2 then 3
            evicted = lib.prune_to_limit(2, protected_ids={ids[1]})
            self.assertEqual(set(evicted), {ids[2], ids[3]})
            self.assertIsNotNone(lib.get_project(ids[0]))  # pinned kept
            self.assertIsNotNone(lib.get_project(ids[1]))  # protected kept
            self.assertIsNotNone(lib.get_project(ids[4]))  # newest kept

            # Most recent ignores pin status
            recent = lib.get_most_recent_project()
            self.assertEqual(recent["project_id"], ids[4])

            stats = lib.get_storage_stats()
            self.assertEqual(stats["total_projects"], 3)
            self.assertEqual(stats["pinned_count"], 1)
            self.assertEqual(stats["unpinned_count"], 2)
            self.assertGreater(stats["total_bytes"], 0)

            # Clear unpinned protects pinned (0) and active protected (1), removes (4)
            deleted, freed = lib.clear_unpinned_projects(protected_ids={ids[1]})
            self.assertEqual(deleted, 1)
            self.assertGreater(freed, 0)
            self.assertIsNotNone(lib.get_project(ids[0]))
            self.assertIsNotNone(lib.get_project(ids[1]))
            self.assertIsNone(lib.get_project(ids[4]))

    def test_reconcile_index_dangling_and_orphan_fast_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = ProjectLibrary(tmp)
            # Dangling entry
            dangling_pid = "proj_dangling_1234"
            with open(lib.index_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "schema_version": 1,
                        "projects": {dangling_pid: {"project_id": dangling_pid, "bws_filename": f"{dangling_pid}.bws"}},
                    },
                    f,
                )

            # Valid orphan with manifest project_name (should NOT decompress project.json)
            orphan_pid = "proj_orphan_5678"
            orphan_path = lib.get_bws_path(orphan_pid)
            _write_fake_bws(orphan_path, _make_packet("Orphan Show"), resolve_project="ShowProj")

            # Invalid orphan (bad zip) and unsafe filename
            Path(os.path.join(tmp, "proj_corrupt_9999.bws")).write_bytes(b"NOT_A_ZIP")
            Path(os.path.join(tmp, "bad name.bws")).write_bytes(b"NOPE")

            read_calls = []
            orig_read = zipfile.ZipFile.read

            def _spy_read(self_zf, name, pwd=None):
                read_calls.append(name)
                return orig_read(self_zf, name, pwd=pwd)

            with patch.object(zipfile.ZipFile, "read", _spy_read):
                changes = lib.reconcile_index()

            self.assertEqual(changes, 2)  # 1 dangling removed + 1 orphan adopted
            self.assertNotIn("project.json", read_calls)
            adopted = lib.get_project(orphan_pid)
            self.assertIsNotNone(adopted)
            self.assertEqual(adopted["display_name"], "Orphan Show")
            self.assertIsNone(lib.get_project(dangling_pid))


class TestAutoSaveAndRecoveryIntegration(unittest.TestCase):
    def _make_mock_engine(self):
        eng = MagicMock()
        eng._get_resolve_project_name.return_value = "Demo Resolve"

        def _fake_save(file_path, packet, **kwargs):
            _write_fake_bws(file_path, packet, resolve_project="Demo Resolve")
            return True

        eng.save_bws.side_effect = _fake_save
        return eng

    def test_library_autosave_single_write_recovery_discard_and_reopen(self):
        _get_app()
        with tempfile.TemporaryDirectory() as tmp:
            saves_dir = os.path.join(tmp, "saves")
            autosave_dir = os.path.join(saves_dir, "autosave")
            lib = ProjectLibrary(os.path.join(saves_dir, "projects"))
            eng = self._make_mock_engine()

            mgr = AutoSaveManager(eng, autosave_dir, project_library=lib, get_max_projects_fn=lambda: 20)
            pid1 = mgr.begin_new_project()
            pkt1 = _make_packet("First Video", meta_audio_duration=10.0)
            mgr._save_worker(pkt1, {})

            # Single write in library, ZERO duplicate recovery.bws
            self.assertFalse(os.path.exists(os.path.join(autosave_dir, "recovery.bws")))
            self.assertTrue(os.path.isfile(lib.get_bws_path(pid1)))
            meta = json.loads(Path(mgr._meta_path).read_text(encoding="utf-8"))
            self.assertEqual(meta["project_id"], pid1)
            self.assertEqual(meta["bws_path"], lib.get_bws_path(pid1))

            # inspect_recovery_candidate discovers library-backed path without decompressing project.json
            read_calls = []
            orig_read = zipfile.ZipFile.read

            def _spy_read(self_zf, name, pwd=None):
                read_calls.append(name)
                return orig_read(self_zf, name, pwd=pwd)

            with patch.object(zipfile.ZipFile, "read", _spy_read):
                cand = inspect_recovery_candidate(autosave_dir)
            self.assertIsNotNone(cand)
            self.assertEqual(cand["project_id"], pid1)
            self.assertEqual(os.path.realpath(cand["save_path"]), os.path.realpath(lib.get_bws_path(pid1)))
            self.assertNotIn("project.json", read_calls)

            # discard_autosave removes recovery metadata WITHOUT deleting library .bws
            self.assertTrue(mgr.discard_autosave())
            self.assertFalse(os.path.exists(mgr._meta_path))
            self.assertTrue(os.path.isfile(lib.get_bws_path(pid1)))

            # New project creates distinct slot
            pid2 = mgr.begin_new_project()
            self.assertNotEqual(pid1, pid2)
            mgr._save_worker(_make_packet("Second Video"), {})
            self.assertEqual(len(lib.list_projects()), 2)

            # Re-opening pid1 updates the SAME slot (zero duplicates)
            mgr.set_active_project_id(pid1)
            lib.rename_project(pid1, "Renamed First")
            mgr._save_worker(_make_packet("First Video Updated"), {})
            self.assertEqual(len(lib.list_projects()), 2)
            self.assertEqual(lib.get_project(pid1)["display_name"], "Renamed First")

            # Path traversal in recovery_meta.json bws_path is strictly rejected
            outside_bws = os.path.join(tmp, "evil_outside.bws")
            _write_fake_bws(outside_bws, _make_packet("Evil"))
            Path(mgr._meta_path).write_text(
                json.dumps({"project_id": "proj_evil_1234", "bws_path": outside_bws, "project_name": "Evil"}),
                encoding="utf-8",
            )
            self.assertIsNone(inspect_recovery_candidate(autosave_dir))

    def test_schedule_immediate_and_stop_flush_pending(self):
        _get_app()
        with tempfile.TemporaryDirectory() as tmp:
            saves_dir = os.path.join(tmp, "saves")
            autosave_dir = os.path.join(saves_dir, "autosave")
            lib = ProjectLibrary(os.path.join(saves_dir, "projects"))
            eng = self._make_mock_engine()
            mgr = AutoSaveManager(eng, autosave_dir, project_library=lib)
            pid = mgr.begin_new_project()

            # Immediate save fires right away without waiting for 3s debounce
            mgr.schedule(lambda: (_make_packet("Immediate"), {}), immediate=True)
            mgr.stop(wait_timeout_s=1.5, flush_pending=False)
            self.assertIsNotNone(lib.get_project(pid))

            # Debounced pending save is flushed on clean shutdown with flush_pending=True
            mgr2 = AutoSaveManager(eng, autosave_dir, project_library=lib)
            pid2 = mgr2.begin_new_project()
            mgr2.schedule(lambda: (_make_packet("Flushed On Exit"), {}))
            self.assertTrue(mgr2.has_pending_save())
            mgr2.stop(wait_timeout_s=1.5, flush_pending=True)
            self.assertIsNotNone(lib.get_project(pid2))

    def test_legacy_two_arg_autosave_still_writes_recovery_bws(self):
        _get_app()
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._make_mock_engine()
            mgr = AutoSaveManager(eng, tmp)
            mgr._save_worker(_make_packet("Legacy"), {})
            self.assertTrue(os.path.isfile(os.path.join(tmp, "recovery.bws")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "recovery_meta.json")))
            self.assertTrue(mgr.has_valid_recovery())


class TestSettingsProjectLibraryAndI18n(unittest.TestCase):
    def test_settings_general_project_library_card_apply_prune_and_clear(self):
        _get_app()
        from gui.dialogs.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            saves_dir = os.path.join(tmp, "saves")
            lib = ProjectLibrary(os.path.join(saves_dir, "projects"))
            ids = []
            for i in range(12):
                pid = f"proj_ui_{i:02d}_abcdef"
                bp = lib.get_bws_path(pid)
                pkt = _make_packet(f"UI Proj {i}")
                _write_fake_bws(bp, pkt)
                lib.register_or_update_project(pid, bp, pkt, max_projects=0)
                ids.append(pid)
                time.sleep(0.002)
            lib.set_pinned(ids[0], True)

            prefs = dict(config.DEFAULT_SETTINGS)
            prefs["gui_lang"] = "en"
            prefs["project_library_max_projects"] = 20

            class _FakeEngine:
                def __init__(self):
                    self.os_doc = SimpleNamespace(
                        install_dir=tmp,
                        saves_dir=saves_dir,
                        log_file=os.path.join(tmp, "debug.log"),
                        user_data={},
                        is_win=False,
                        is_mac=False,
                    )

                def load_preferences(self):
                    return dict(prefs)

                def save_preferences(self, new_p):
                    prefs.update(new_p)

                def get_recommended_whisper_model(self):
                    return "large-v3"

            fake_asm = SimpleNamespace(get_active_project_id=lambda: ids[1])
            fake_main = SimpleNamespace(project_library=lib, autosave_manager=fake_asm)

            dlg = SettingsDialog(_FakeEngine(), parent=None)
            dlg._get_main_window = lambda: fake_main
            try:
                dlg._ensure_page_built(dlg.TAB_GENERAL)
                self.assertEqual(dlg.dropdown_project_library_max_projects.currentText(), "20")
                self.assertIn("12", dlg.lbl_project_library_usage.text())
                self.assertIn("1", dlg.lbl_project_library_usage.text())
                self.assertTrue(dlg.btn_clear_unpinned_projects.isEnabled())

                # Set to Unlimited (0) and verify unsaved diff shows Unlimited
                dlg.dropdown_project_library_max_projects.setText("Unlimited")
                diff, _ = dlg._compute_unsaved_diff()
                self.assertEqual(diff["project_library_max_projects"], (20, 0))
                dlg._apply_settings()
                self.assertEqual(prefs["project_library_max_projects"], 0)
                self.assertEqual(lib.get_storage_stats()["total_projects"], 12)

                # Set to 10 -> Apply persists and prunes oldest unpinned (keeps pinned ids[0] and active ids[1])
                dlg.dropdown_project_library_max_projects.setText("10")
                dlg._apply_settings()
                self.assertEqual(prefs["project_library_max_projects"], 10)
                # 1 pinned + 10 unpinned = 11 total
                self.assertEqual(lib.get_storage_stats()["total_projects"], 11)
                self.assertIsNotNone(lib.get_project(ids[0]))
                self.assertIsNotNone(lib.get_project(ids[1]))

                # Clear unpinned confirms via CustomMsgBox, preserves pinned + active
                with patch("gui.dialogs.settings_dialog.CustomMsgBox") as mock_box:
                    mock_box.return_value.exec.return_value = QDialog.Accepted
                    dlg._on_clear_unpinned_projects()
                stats = lib.get_storage_stats()
                self.assertEqual(stats["total_projects"], 2)
                self.assertEqual(stats["pinned_count"], 1)
                self.assertIsNotNone(lib.get_project(ids[0]))
                self.assertIsNotNone(lib.get_project(ids[1]))
            finally:
                dlg._initial_state = dlg._get_current_state_dict()
                dlg.close()
                dlg.deleteLater()

    def test_i18n_parity_no_long_dashes_and_no_qt_in_engine(self):
        i18n_dir = SRC / "i18n"
        lang_files = sorted(i18n_dir.glob("*.json"))
        self.assertEqual(len(lang_files), 11)
        base_keys = None
        for lf in lang_files:
            raw = lf.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", raw, f"Em-dash in {lf}")
            self.assertNotIn("\u2013", raw, f"En-dash in {lf}")
            keys = set(json.loads(raw).keys())
            if base_keys is None:
                base_keys = keys
            else:
                self.assertEqual(keys, base_keys, f"Key mismatch in {lf.name}")

        proj_lib_src = (SRC / "engine" / "project_library.py").read_text(encoding="utf-8")
        self.assertNotIn("PySide6", proj_lib_src)
        self.assertNotIn("QtCore", proj_lib_src)

        for rel in (
            SRC / "engine" / "project_library.py",
            SRC / "engine" / "bws_project.py",
            SRC / "handlers" / "autosave_manager.py",
            SRC / "gui" / "dialogs" / "settings_tabs" / "general_tab.py",
            SRC / "gui" / "dialogs" / "settings_tabs" / "state_manager.py",
            SRC / "config" / "settings_defaults.py",
            Path(__file__),
        ):
            txt = rel.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", txt, f"Em-dash in {rel}")
            self.assertNotIn("\u2013", txt, f"En-dash in {rel}")


if __name__ == "__main__":
    unittest.main()
