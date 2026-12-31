#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Fast regression suite for Point 19 (.bws v2, autosave, crash recovery, dirty tracking, unsaved dialogs)."""

from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import wave
import zipfile

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QStackedWidget, QWidget

import config
from engine.audio_engine import AudioEngine
from engine.bws_project import (
    BWS_SCHEMA_VERSION,
    BWS_ZIP_COMMENT,
    ProjectDirtyTracker,
    atomic_write_json,
    build_media_inventory,
    cross_os_basename,
    derive_project_display_name,
    format_unsaved_setting_value,
    inspect_recovery_candidate,
    load_bws_archive,
    normalize_loaded_project_state,
    optimize_words_for_save,
    prepare_project_state_for_save,
    relocate_media_paths_in_state,
    sanitize_project_filename_stem,
    save_bws_archive,
    verify_and_relocate_media_inventory,
)
from engine.preferences import PreferencesMixin
from gui.controllers.background_lifecycle_controller import BackgroundLifecycleController
from gui.dialogs.unsaved_changes_dialog import UnsavedChangesDialog
from gui.main_window import WorkspaceWarningOverlay
from handlers.autosave_manager import AutoSaveManager

_app = QApplication.instance() or QApplication([])


def _write_synthetic_wav(path: str, duration_s: float = 1.5, sr: int = 16000) -> str:
    nframes = int(round(duration_s * sr))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(nframes):
            sample = int(8000.0 * math.sin(2.0 * math.pi * 440.0 * i / sr))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))
    return path


class _MiniEngine(PreferencesMixin):
    def __init__(self, temp_dir: str, autosave_dir: str, ffmpeg_cmd: str = "ffmpeg"):
        self.temp_dir = temp_dir
        self.autosave_dir = autosave_dir
        self.ffmpeg_cmd = ffmpeg_cmd
        self.resolve_handler = None
        self.os_doc = SimpleNamespace(
            get_temp_folder=lambda: self.temp_dir,
            get_autosave_dir=lambda: self.autosave_dir,
            register_active_temp_path=lambda p: None,
            get_subprocess_kwargs=lambda: {},
        )

    def load_preferences(self):
        return {"gui_lang": "en", "auto_cut_colors": ["Violet"]}

    def _get_resolve_project_name(self):
        return "TestResolveProj"

    def _convert_wav_to_flac(self, src_wav: str, dst_flac: str) -> bool:
        res = subprocess.run(
            [self.ffmpeg_cmd, "-nostdin", "-y", "-i", src_wav, "-acodec", "flac", "-compression_level", "1", dst_flac],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        return res.returncode == 0 and os.path.exists(dst_flac)


def _find_ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


class TestPoint19BwsAutosaveRecoveryUnsaved(unittest.TestCase):
    def test_01_bws_v2_roundtrip_asr_v2_chapters_and_no_mutation(self):
        ffmpeg = _find_ffmpeg()
        if not ffmpeg:
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory() as tmp:
            temp_dir = os.path.join(tmp, "temp")
            autosave_dir = os.path.join(tmp, "autosave")
            os.makedirs(temp_dir, exist_ok=True)
            os.makedirs(autosave_dir, exist_ok=True)
            wav_path = _write_synthetic_wav(os.path.join(tmp, "source.wav"), duration_s=0.6)
            drt_path = os.path.join(tmp, "source.drt")
            xml_path = os.path.join(tmp, "source.xml")
            Path(drt_path).write_bytes(b"FAKE_DRT_PAYLOAD")
            Path(xml_path).write_text("<xmeml version='5'></xmeml>", encoding="utf-8")

            eng = _MiniEngine(temp_dir, autosave_dir, ffmpeg_cmd=ffmpeg)
            w0 = {
                "word": "Hello",
                "start": 0.123456,
                "end": 0.456789,
                "orig_start": 0.111111,
                "orig_end": 0.499999,
                "anchor_start": 0.120001,
                "seg_start": 0.100009,
                "seg_end": 0.600001,
                "is_segment_start": True,
                "meta_asr_version": 2,
                "meta_audio_duration": 0.6,
                "meta_audio_path": wav_path,
                "meta_silence_overrides": [{"s": 0.0, "e": 0.1, "status": "cut"}],
                "meta_global_silence": True,
                "clips_info": [{"path": "/orig/a.mp4", "duration": 0.6}],
                "proxy_video_path": "/orig/proxy.mp4",
                "manual_locked_start": True,
                "manual_locked_end": True,
                "manual_edited_start": True,
                "manual_edited_end": False,
                "manual_text_edited": True,
                "is_hidden_word": False,
                "is_inaudible": False,
                "lang": "en",
                "manual_status": "bad",
                "algo_status": "keep",
                "overlay_suppressed": False,
                "fillers": ["uh"],
                "_is_hallucination": True,
                "_ui_rect": (10, 20, 30, 40),
            }
            orig_snapshot = copy.deepcopy(w0)
            packet = {
                "words_data": [w0],
                "chapters": [
                    {"name": "Original", "words": [w0]},
                    {"name": "Chapter 2", "words": [copy.deepcopy(w0)]},
                ],
                "current_chapter_idx": 99,
                "auto_cut_colors": [],
                "transcription_source": {
                    "timeline_name": "Ep 12: Final Cut?",
                    "source_type": "resolve",
                },
            }
            recipe = {"type": "wave_concat", "fps": 24.0, "ops": [{"s": 0, "e": 10, "type": "keep"}]}
            bws_path = os.path.join(tmp, "out.bws")
            ok = eng.save_bws(
                bws_path,
                packet,
                audio_path=wav_path,
                drt_path=drt_path,
                xml_path=xml_path,
                assembly_recipe=recipe,
                timeline_fingerprint="fp_123",
                media_inventory=build_media_inventory([wav_path]),
            )
            self.assertTrue(ok)
            # Zero in-place mutation of caller word dict
            self.assertEqual(w0, orig_snapshot)
            self.assertIn("_ui_rect", w0)
            self.assertEqual(w0["meta_audio_path"], wav_path)

            with zipfile.ZipFile(bws_path, "r") as zf:
                self.assertEqual(zf.comment, BWS_ZIP_COMMENT)
                self.assertIn("audio/source.flac", zf.namelist())
                self.assertIn("timeline/source.drt", zf.namelist())
                self.assertIn("timeline/source.xml", zf.namelist())
                self.assertIn("recipes/assembly_ops.json", zf.namelist())
                self.assertIn("manifest.json", zf.namelist())

            loaded, segs, extras = eng.load_bws(bws_path)
            self.assertEqual(loaded["bws_schema_version"], BWS_SCHEMA_VERSION)
            self.assertEqual(loaded["auto_cut_colors"], [])
            self.assertEqual(loaded["current_chapter_idx"], 0)
            self.assertEqual(len(segs), 1)
            lw = loaded["words_data"][0]
            self.assertNotIn("_ui_rect", lw)
            self.assertTrue(lw["_is_hallucination"])
            self.assertEqual(lw["start"], 0.1235)
            self.assertEqual(lw["orig_start"], 0.1111)
            self.assertEqual(lw["orig_end"], 0.5)
            self.assertEqual(lw["meta_asr_version"], 2)
            self.assertEqual(lw["meta_audio_duration"], 0.6)
            self.assertEqual(lw["meta_silence_overrides"], w0["meta_silence_overrides"])
            self.assertTrue(lw["meta_global_silence"])
            self.assertEqual(lw["clips_info"], w0["clips_info"])
            self.assertTrue(lw["manual_locked_start"])
            self.assertTrue(lw["manual_text_edited"])
            self.assertEqual(lw["manual_status"], "bad")
            self.assertEqual(lw["fillers"], ["uh"])
            # Audio path injected into BOTH words_data AND every chapter
            self.assertEqual(lw["meta_audio_path"], extras["audio_path"])
            self.assertEqual(loaded["chapters"][1]["words"][0]["meta_audio_path"], extras["audio_path"])
            # Chapters rounded consistently to 4 decimals (not 3)
            self.assertEqual(loaded["chapters"][1]["words"][0]["start"], 0.1235)
            self.assertTrue(os.path.isfile(extras["drt_path"]))
            self.assertTrue(os.path.isfile(extras["xml_path"]))
            self.assertEqual(extras["assembly_recipe"], recipe)

    def test_02_legacy_41x_backward_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy_path = os.path.join(tmp, "legacy41.bws")
            legacy_payload = {
                "version": "4.1.2",
                "words_data": [
                    {"word": "Legacy", "start": 1.0, "end": 1.5, "is_segment_start": True}
                ],
            }
            with zipfile.ZipFile(legacy_path, "w") as zf:
                zf.writestr("project.json", json.dumps(legacy_payload))

            state, segs, _extras = load_bws_archive(legacy_path, tmp)
            self.assertEqual(len(segs), 1)
            self.assertEqual(state["auto_cut_colors"], [])
            # MUST NOT synthesize meta_asr_version=2 on 4.1.x projects
            self.assertNotIn("meta_asr_version", state["words_data"][0])

    def test_03_atomic_writes_corrupt_bws_zip_slip_and_unique_extract_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_dir = os.path.join(tmp, "temp")
            os.makedirs(temp_dir, exist_ok=True)

            # Atomic JSON save
            jp = os.path.join(tmp, "proj.json")
            atomic_write_json(jp, {"words_data": [{"word": "ok"}]}, compact=True)
            self.assertEqual(json.loads(Path(jp).read_text(encoding="utf-8"))["words_data"][0]["word"], "ok")
            self.assertEqual([p for p in os.listdir(tmp) if p.endswith(".tmp")], [])

            # Existing valid .bws must remain intact if save fails mid-write
            valid_bws = os.path.join(tmp, "good.bws")
            save_bws_archive(valid_bws, {"words_data": [{"word": "safe"}]})
            with patch("engine.bws_project.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    save_bws_archive(valid_bws, {"words_data": [{"word": "bad"}]})
            loaded, _, _ = load_bws_archive(valid_bws, temp_dir)
            self.assertEqual(loaded["words_data"][0]["word"], "safe")
            self.assertEqual([p for p in os.listdir(tmp) if p.endswith(".tmp")], [])

            # Corrupt/truncated binary .bws raises ValueError & leaks zero bws_import_* dirs
            before_dirs = set(os.listdir(temp_dir))
            corrupt_bws = os.path.join(tmp, "corrupt.bws")
            Path(corrupt_bws).write_bytes(b"PK\x03\x04TRUNCATED_GARBAGE")
            with self.assertRaises(ValueError):
                load_bws_archive(corrupt_bws, temp_dir)
            self.assertEqual(set(os.listdir(temp_dir)), before_dirs)

            # Zip Slip traversal member ignored safely
            slip_bws = os.path.join(tmp, "slip.bws")
            evil_target = os.path.join(tmp, "evil.txt")
            with zipfile.ZipFile(slip_bws, "w") as zf:
                zf.writestr("../evil.txt", "pwned")
                zf.writestr("project.json", json.dumps({"words_data": [{"word": "clean"}]}))
            loaded_slip, _, extras1 = load_bws_archive(slip_bws, temp_dir)
            _, _, extras2 = load_bws_archive(slip_bws, temp_dir)
            self.assertFalse(os.path.exists(evil_target))
            self.assertEqual(loaded_slip["words_data"][0]["word"], "clean")
            self.assertNotEqual(extras1["extract_dir"], extras2["extract_dir"])

    def test_04_cross_machine_media_relocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            win_orig = r"C:\Users\Szymon\Videos\clip_01.mp4"
            self.assertEqual(cross_os_basename(win_orig), "clip_01.mp4")
            self.assertEqual(cross_os_basename(r"\\srv\share\sub\clip_02.mov"), "clip_02.mov")
            self.assertEqual(cross_os_basename("/Users/szymon/clip_03.wav"), "clip_03.wav")

            local_media = os.path.join(tmp, "clip_01.mp4")
            content = b"MEDIA_CONTENT_" * 400
            Path(local_media).write_bytes(content)
            inv = build_media_inventory([local_media])
            inv[0]["path"] = win_orig  # Simulate saved on Windows PC

            missing, changed, relocated = verify_and_relocate_media_inventory(inv, search_dirs=[tmp])
            self.assertEqual(missing, [])
            self.assertEqual(changed, [])
            self.assertEqual(relocated, {win_orig: local_media})

            state = {
                "transcription_source": {"source_file": win_orig, "source_files": [win_orig]},
                "words_data": [{"word": "hi", "clips_info": [{"path": win_orig, "original_path": win_orig}]}],
            }
            cnt = relocate_media_paths_in_state(state, relocated)
            self.assertEqual(cnt, 4)
            self.assertEqual(state["transcription_source"]["source_file"], local_media)
            self.assertEqual(state["words_data"][0]["clips_info"][0]["path"], local_media)

            # Filename stem sanitization
            self.assertEqual(sanitize_project_filename_stem('My:Bad*Name?.mp4.'), "My_Bad_Name_.mp4")
            self.assertEqual(derive_project_display_name({"transcription_source": {"source_files": [win_orig]}}), "clip_01.mp4")

    def test_05_execute_assembly_recipe_real_ffmpeg_clamps_fractional_fps(self):
        ffmpeg = _find_ffmpeg()
        if not ffmpeg:
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory() as tmp:
            temp_dir = os.path.join(tmp, "temp")
            os.makedirs(temp_dir, exist_ok=True)
            wav_path = _write_synthetic_wav(os.path.join(tmp, "src.wav"), duration_s=1.0, sr=16000)
            src_flac = os.path.join(tmp, "src.flac")
            subprocess.run(
                [ffmpeg, "-nostdin", "-y", "-i", wav_path, "-acodec", "flac", src_flac],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
            )
            out_flac = os.path.join(tmp, "cut.flac")
            eng = AudioEngine.__new__(AudioEngine)
            eng.ffmpeg_cmd = ffmpeg
            eng.os_doc = SimpleNamespace(
                get_temp_folder=lambda: temp_dir,
                get_subprocess_kwargs=lambda: {},
            )
            # Intentional slight fractional FPS overshoot past 1.0s EOF
            recipe = {"type": "wave_concat", "fps": 24000.0 / 1001.0, "ops": [{"s": 2, "e": 26, "type": "keep"}]}
            self.assertTrue(eng.execute_assembly_recipe(recipe, src_flac, out_flac))
            self.assertTrue(os.path.isfile(out_flac) and os.path.getsize(out_flac) > 0)
            # No leaked temp WAVs
            self.assertEqual([f for f in os.listdir(temp_dir) if f.startswith("bws_asm_")], [])

    def test_06_autosave_manager_xml_forwarding_and_crash_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            autosave_dir = os.path.join(tmp, "autosave")
            os.makedirs(autosave_dir, exist_ok=True)
            captured = {}

            class _FakeEng:
                def save_bws(self, path, packet, **kwargs):
                    captured.update(kwargs)
                    save_bws_archive(path, packet, xml_path=kwargs.get("xml_path"))

                def _get_resolve_project_name(self):
                    return ""

            xml_file = os.path.join(tmp, "tl.xml")
            Path(xml_file).write_text("<xmeml/>", encoding="utf-8")

            mgr = AutoSaveManager(_FakeEng(), autosave_dir)
            file_packet = {
                "words_data": [{"word": "hi"}],
                "transcription_source": {"source_type": "file", "source_files": ["/tmp/interview_final.mp4"]},
            }
            mgr._save_worker(file_packet, {"xml_path": xml_file})
            self.assertEqual(captured["xml_path"], xml_file)
            self.assertTrue(mgr.has_valid_recovery())

            meta = json.loads(Path(mgr._meta_path).read_text(encoding="utf-8"))
            self.assertEqual(meta["project_name"], "interview_final.mp4")
            self.assertRegex(meta["timestamp"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

            # Corrupt recovery_meta.json -> valid recovery.bws still recovers!
            Path(mgr._meta_path).write_text("{BROKEN_JSON", encoding="utf-8")
            cand = inspect_recovery_candidate(autosave_dir, default_project_name="Untitled Project")
            self.assertIsNotNone(cand)
            self.assertEqual(cand["project_name"], "interview_final.mp4")

            # Discard removes both files
            self.assertTrue(mgr.discard_autosave())
            self.assertFalse(os.path.exists(mgr._save_path))
            self.assertFalse(os.path.exists(mgr._meta_path))
            self.assertFalse(mgr.has_valid_recovery())

            # 0-byte or corrupt recovery.bws ignored
            Path(mgr._save_path).write_bytes(b"")
            self.assertIsNone(inspect_recovery_candidate(autosave_dir))
            Path(mgr._save_path).write_bytes(b"NOT_A_ZIP_OR_JSON")
            self.assertIsNone(inspect_recovery_candidate(autosave_dir))

    def test_07_dirty_tracker_and_close_event_3_button_guard(self):
        t = ProjectDirtyTracker()
        self.assertFalse(t.is_dirty)
        t.mark_loaded(saved_path="/a.bws", is_recovery=False)
        self.assertFalse(t.is_dirty)
        t.mark_dirty("edit")
        self.assertTrue(t.is_dirty)
        t.mark_clean("/b.bws")
        self.assertFalse(t.is_dirty)
        self.assertEqual(t.last_saved_path, "/b.bws")
        # Crash recovery starts dirty until exported
        t.mark_loaded(saved_path=None, is_recovery=True)
        self.assertTrue(t.is_dirty)

        with tempfile.TemporaryDirectory() as tmp:
            win = MagicMock()
            win._is_closing = False
            win._settings_dialog = None
            win.engine.os_doc.get_autosave_dir.return_value = tmp
            win.has_unsaved_project_changes.return_value = True
            win.txt.side_effect = lambda k, d="": d or k
            win._on_export_project.return_value = False
            ctrl = BackgroundLifecycleController(win)

            # Save & Quit where user cancels save dialog -> abort close
            ev = MagicMock()
            with patch("gui.main_window.CustomMsgBox") as mb:
                mb.return_value.exec.return_value = QDialog.Accepted
                ctrl.close_event(ev)
            ev.ignore.assert_called_once()
            self.assertFalse(win._is_closing)

            # Cancel (2) -> abort close
            ev2 = MagicMock()
            with patch("gui.main_window.CustomMsgBox") as mb:
                mb.return_value.exec.return_value = 2
                ctrl.close_event(ev2)
            ev2.ignore.assert_called_once()

            # Quit Without Saving (Rejected) -> accept close & atomic .clean_exit
            ev3 = MagicMock()
            win._retiring_workers = []
            win.audio_preview = None
            win.waveform_timeline = None
            win.autosave_manager = None
            win.top_island = None
            win.closeEvent_callback = None
            with patch("gui.main_window.CustomMsgBox") as mb:
                mb.return_value.exec.return_value = QDialog.Rejected
                ctrl.close_event(ev3)
            ev3.accept.assert_called_once()
            self.assertTrue((Path(tmp) / ".clean_exit").is_file())

    def test_08_unsaved_dialog_formatting_and_warning_overlay_escape(self):
        tr = lambda k, d="": {"btn_yes": "Yes", "btn_no": "No"}.get(k, d or k)
        s_bool, tt_bool = format_unsaved_setting_value(True, tr)
        self.assertEqual((s_bool, tt_bool), ("Yes", None))

        markers = [{"name": "Hook", "color": "Blue"}, {"name": "B-Roll", "color": "Yellow"}]
        s_mk, _ = format_unsaved_setting_value(markers, tr)
        self.assertEqual(s_mk, "Hook, B-Roll")
        self.assertNotIn("{", s_mk)

        long_prompt = "This is a very long Whisper initial prompt describing terminology and speaker names."
        s_long, tt_long = format_unsaved_setting_value(long_prompt, tr, max_len=28)
        self.assertTrue(s_long.endswith("..."))
        self.assertLessEqual(len(s_long), 28)
        self.assertEqual(tt_long, long_prompt)

        parent = QWidget()
        parent.txt = lambda k, d="": config.TRANS["en"].get(k, d or k)
        parent.lang = "en"
        dlg = UnsavedChangesDialog(
            parent,
            {"custom_markers": ([], markers), "ai_initial_prompt": ("", long_prompt)},
            {"custom_markers": "Custom Markers: List", "ai_initial_prompt": "AI Engine: Initial Prompt"},
        )
        dlg.show()
        _app.processEvents()
        labels = [l.text() for l in dlg.findChildren(QLabel)]
        self.assertIn("Hook, B-Roll", labels)
        self.assertFalse(any(t.endswith("\n\n") for t in labels))
        dlg.close()
        parent.close()

        # WorkspaceWarningOverlay Escape key returns -1 when Cancel button exists
        stack = QStackedWidget()
        ov = WorkspaceWarningOverlay(stack, "Title", "Desc", "Accept", btn_cancel_text="Cancel")
        QTimer.singleShot(20, lambda: _app.sendEvent(ov, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)))
        res = ov.exec()
        self.assertEqual(res, -1)

    def test_09_real_demo_bws_roundtrip_if_available(self):
        demo_bws = ROOT / ".dev_workspace" / "mockup_assets" / "demo.bws"
        if not demo_bws.is_file():
            self.skipTest("demo.bws not present")
        with tempfile.TemporaryDirectory() as tmp:
            temp_dir = os.path.join(tmp, "temp")
            os.makedirs(temp_dir, exist_ok=True)
            state1, segs1, extras1 = load_bws_archive(str(demo_bws), temp_dir)
            self.assertGreater(len(state1.get("words_data", [])), 0)
            self.assertGreater(len(segs1), 0)
            resaved = os.path.join(tmp, "resaved.bws")
            prepared = prepare_project_state_for_save(
                state1, version=config.VERSION, fallback_auto_cut_colors=[], strip_audio_path=True
            )
            save_bws_archive(
                resaved,
                prepared,
                flac_path=extras1.get("audio_path"),
                drt_path=extras1.get("drt_path"),
                xml_path=extras1.get("xml_path"),
                assembly_recipe=extras1.get("assembly_recipe"),
                timeline_fingerprint=extras1.get("timeline_fingerprint"),
                media_inventory=extras1.get("media_inventory"),
            )
            state2, segs2, _ = load_bws_archive(resaved, temp_dir)
            self.assertEqual(len(state2["words_data"]), len(state1["words_data"]))
            self.assertEqual(len(segs2), len(segs1))

    def test_10_import_cancel_and_error_restore_sidebar_visibility_and_reset_recovery_flag(self):
        class _FakePanel:
            def __init__(self, visible: bool):
                self._vis = visible

            def isVisible(self):
                return self._vis

            def setVisible(self, v: bool):
                self._vis = bool(v)

            def hide(self):
                self._vis = False

            def show(self):
                self._vis = True

        class _FakeStack:
            def __init__(self, idx: int = 2):
                self._idx = idx

            def currentIndex(self):
                return self._idx

        captured_worker = {}

        class _FakeSignal:
            def __init__(self):
                self._slots = []

            def connect(self, fn):
                self._slots.append(fn)

            def emit(self, *args):
                for fn in list(self._slots):
                    fn(*args)

        class _FakeWorker:
            def __init__(self, engine, path):
                self.status_updated = _FakeSignal()
                self.finished_error = _FakeSignal()
                self.finished_success = _FakeSignal()
                captured_worker["w"] = self

            def start(self):
                pass

        win = MagicMock()
        win._is_closing = False
        win._stack = _FakeStack(2)
        win._panel_left = _FakePanel(True)
        win._panel_right = _FakePanel(True)
        win._import_worker = None
        win._importing_from_recovery = True
        win.txt.side_effect = lambda k, d="": d or k
        win.engine.os_doc.saves_dir = "/tmp"
        win.current_source_type = "resolve"
        win._transcription_source = {"timeline_name": "TL1"}

        def _go_to_page(idx):
            win._stack._idx = idx
            if idx == 1:
                win._panel_left.hide()
                win._panel_right.hide()

        win.go_to_page.side_effect = _go_to_page
        ctrl = BackgroundLifecycleController(win)

        # Case A: User cancels file dialog -> _importing_from_recovery reset to False
        with patch("gui.controllers.background_lifecycle_controller.QFileDialog.getOpenFileName", return_value=("", "")):
            ctrl.on_import_project(override_path=None, is_recovery=True)
        self.assertFalse(win._importing_from_recovery)

        # Case B: on_import_project -> go_to_page(1) hides sidebars -> _on_import_err restores both True
        with patch("gui.main_window._ProjectImportWorker", _FakeWorker), \
             patch("gui.main_window.CustomMsgBox") as mb:
            mb.return_value.exec.return_value = QDialog.Accepted
            ctrl.on_import_project(override_path="/tmp/fake.bws", is_recovery=True)
            self.assertFalse(win._panel_left.isVisible())
            self.assertFalse(win._panel_right.isVisible())
            captured_worker["w"].finished_error.emit("boom")
        self.assertEqual(win._stack.currentIndex(), 2)
        self.assertTrue(win._panel_left.isVisible())
        self.assertTrue(win._panel_right.isVisible())
        self.assertFalse(win._importing_from_recovery)

        # Case C: on_import_project -> go_to_page(1) hides sidebars -> apply_imported_project cancel restores both True
        with patch("gui.main_window._ProjectImportWorker", _FakeWorker), \
             patch("gui.main_window.WorkspaceWarningOverlay") as ov_cls:
            ov_cls.return_value.exec.return_value = -1
            ctrl.on_import_project(override_path="/tmp/fake.bws", is_recovery=False)
            self.assertFalse(win._panel_left.isVisible())
            self.assertFalse(win._panel_right.isVisible())
            ctrl.apply_imported_project(
                {"words_data": [{"word": "x"}]},
                {"bws_extras": {"media_inventory": []}, "missing_media": [{"basename": "miss.mp4"}]},
            )
        self.assertEqual(win._stack.currentIndex(), 2)
        self.assertTrue(win._panel_left.isVisible())
        self.assertTrue(win._panel_right.isVisible())

    def test_11_inspect_recovery_candidate_skips_project_json_decompression_when_meta_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            autosave_dir = os.path.join(tmp, "autosave")
            os.makedirs(autosave_dir, exist_ok=True)
            save_path = os.path.join(autosave_dir, "recovery.bws")
            meta_path = os.path.join(autosave_dir, "recovery_meta.json")
            state = {
                "words_data": [{"word": "hi"}],
                "transcription_source": {"source_type": "file", "source_files": ["/tmp/fast_check.mp4"]},
            }
            save_bws_archive(save_path, state)
            with zipfile.ZipFile(save_path, "r") as zf:
                man = json.loads(zf.read("manifest.json").decode("utf-8"))
                self.assertEqual(man.get("project_name"), "fast_check.mp4")

            # Complete recovery_meta.json -> ZipFile.read must NOT be called
            atomic_write_json(
                meta_path,
                {"project_name": "fast_check.mp4", "timestamp": "2026-12-31 00:30:00", "saved_at": 1700000000.0},
            )
            with patch.object(zipfile.ZipFile, "read", side_effect=AssertionError("Must not decompress ZIP entries!")) as read_spy:
                cand = inspect_recovery_candidate(autosave_dir)
                self.assertIsNotNone(cand)
                self.assertEqual(cand["project_name"], "fast_check.mp4")
                self.assertEqual(cand["timestamp"], "2026-12-31 00:30:00")
                read_spy.assert_not_called()

            # ZIP without project.json is still rejected fast
            bad_zip = os.path.join(autosave_dir, "recovery.bws")
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("other.txt", "nope")
            self.assertIsNone(inspect_recovery_candidate(autosave_dir))

            # Valid recovery.bws with corrupt meta still falls back using manifest project_name (not project.json)
            save_bws_archive(save_path, state)
            Path(meta_path).write_text("{CORRUPT", encoding="utf-8")
            read_names = []
            orig_read = zipfile.ZipFile.read

            def _spy_read(self_zf, name, pwd=None):
                read_names.append(name if isinstance(name, str) else name.filename)
                return orig_read(self_zf, name, pwd)

            with patch.object(zipfile.ZipFile, "read", _spy_read):
                cand2 = inspect_recovery_candidate(autosave_dir)
            self.assertIsNotNone(cand2)
            self.assertEqual(cand2["project_name"], "fast_check.mp4")
            self.assertIn("manifest.json", read_names)
            self.assertNotIn("project.json", read_names)


if __name__ == "__main__":
    unittest.main()
