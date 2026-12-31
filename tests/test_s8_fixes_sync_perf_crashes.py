#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression suite for Stabilization Session S8:
- #015 macOS QApplication singleton reuse after startup self_heal dialogs
- #016 UTF-8 + errors='replace' on all text=True subprocess calls (Win11 cp1252 fix)
- Audio playback clock sync anchored to real QMediaPlayer.position() & buffering/seek guards
- Non-blocking SettingsDialog (incremental tab build, async AI probe, icon cache, lazy audio scan),
  FileDropZone async duration probe, and MainWindow non-blocking Analyze / worker retirement.
"""

import ast
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ["_BW_AUTO_HEAL_ATTEMPTED"] = "1"

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QCoreApplication, Qt, QThread
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])


class TestS8CrashFixesSyncAndPerf(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gui.dialogs.update_dialog import UpdateCheckThread
        UpdateCheckThread._checked = True
        UpdateCheckThread._cached_result = ("4.2.0", "https://github.com", "https://gitlab.com", "")

    # ------------------------------------------------------------------ #
    # #015: macOS QApplication singleton reuse after startup dialogs
    # ------------------------------------------------------------------ #
    def test_015_ensure_qt_app_and_main_reuses_singleton(self):
        from startup import native_dialogs

        qt_app = native_dialogs._ensure_qt_app(QApplication)
        self.assertIsNotNone(qt_app)
        self.assertIs(qt_app, QApplication.instance())

        # Verify _ensure_qt_app creates and retains _QT_APP_REF when none exists yet
        fake_cls = MagicMock()
        fake_cls.instance.return_value = None
        fake_inst = MagicMock()
        fake_cls.return_value = fake_inst
        prev_ref = native_dialogs._QT_APP_REF
        try:
            created = native_dialogs._ensure_qt_app(fake_cls)
            self.assertIs(created, fake_inst)
            self.assertIs(native_dialogs._QT_APP_REF, fake_inst)
        finally:
            native_dialogs._QT_APP_REF = prev_ref

        # Verify main.py checks QApplication.instance() before constructing QApplication(sys.argv)
        main_src = (SRC / "main.py").read_text(encoding="utf-8")
        self.assertIn("existing_app = QApplication.instance()", main_src)
        self.assertIn("isinstance(existing_app, QApplication)", main_src)
        existing = QApplication.instance()
        reused = existing if (existing is not None and isinstance(existing, QApplication)) else QApplication([])
        self.assertIs(reused, _APP)

    # ------------------------------------------------------------------ #
    # #016: AST audit + cp1252 invalid byte 0x81 safe subprocess decode
    # ------------------------------------------------------------------ #
    def test_016_all_text_subprocesses_force_utf8_replace(self):
        missing = []
        for base in (SRC, ROOT / "setupfiles"):
            for py_file in sorted(base.rglob("*.py")):
                tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    fn = getattr(node.func, "attr", "") or getattr(node.func, "id", "")
                    if fn not in ("run", "Popen", "check_output", "check_call"):
                        continue
                    kw = {k.arg: k.value for k in node.keywords if k.arg}
                    is_text = (
                        isinstance(kw.get("text"), ast.Constant) and kw["text"].value is True
                    ) or (
                        isinstance(kw.get("universal_newlines"), ast.Constant)
                        and kw["universal_newlines"].value is True
                    )
                    if not is_text:
                        continue
                    enc_ok = (
                        isinstance(kw.get("encoding"), ast.Constant)
                        and str(kw["encoding"].value).lower() == "utf-8"
                    )
                    err_ok = (
                        isinstance(kw.get("errors"), ast.Constant)
                        and str(kw["errors"].value).lower() in ("replace", "ignore")
                    )
                    if not (enc_ok and err_ok):
                        missing.append(f"{py_file.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(missing, [], f"Unsafe text=True subprocess calls found: {missing}")

    def test_016_ffmpeg_invalid_cp1252_byte_0x81_does_not_crash(self):
        import subprocess
        from engine.audio_engine import AudioEngine
        from osdoc import OSDoctor
        from api.resolve_handler import ResolveHandler

        osdoc = OSDoctor()
        eng = AudioEngine(osdoc, ResolveHandler(osdoc))

        # Run a real Python subprocess writing raw 0x81 byte to stderr (crashes cp1252 without utf-8+replace)
        fake_py_script = (
            "import sys; "
            "sys.stderr.buffer.write(b'bad \\x81 metadata\\n'); "
            "sys.stderr.buffer.flush(); "
            "sys.exit(1)"
        )
        orig_run = subprocess.run

        def _fake_ffmpeg_run(cmd, *args, **kwargs):
            # Force cp1252-like strict default if caller forgot encoding/errors
            self.assertEqual(kwargs.get("encoding"), "utf-8")
            self.assertEqual(kwargs.get("errors"), "replace")
            return orig_run([sys.executable, "-c", fake_py_script], *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            src_a = pathlib.Path(td) / "a.wav"
            src_b = pathlib.Path(td) / "b.wav"
            src_a.write_bytes(b"RIFF")
            src_b.write_bytes(b"RIFF")
            eng.ffmpeg_cmd = "ffmpeg"
            with patch("subprocess.run", side_effect=_fake_ffmpeg_run):
                # Single-clip path must decode 0x81 cleanly (return False, NEVER raise UnicodeDecodeError)
                ok1 = eng.extract_and_concat_source_audio([{"path": str(src_a)}], os.path.join(td, "out.wav"))
                self.assertFalse(ok1)
                # Multi-clip path must also decode 0x81 cleanly
                ok2 = eng.extract_and_concat_source_audio(
                    [{"path": str(src_a)}, {"path": str(src_b)}], os.path.join(td, "out2.wav")
                )
                self.assertFalse(ok2)

    def test_subprocess_kwargs_no_stdin_key_on_windows(self):
        import subprocess
        import types
        import osdoc

        class _FakeSI:
            def __init__(self):
                self.dwFlags = 0
                self.wShowWindow = 0

        fake_sp = types.SimpleNamespace(
            STARTUPINFO=_FakeSI,
            STARTF_USESHOWWINDOW=1,
            SW_HIDE=0,
            CREATE_NO_WINDOW=0x08000000,
            DEVNULL=subprocess.DEVNULL,
        )
        with patch.object(osdoc, "sys", types.SimpleNamespace(platform="win32")), \
             patch.object(osdoc, "subprocess", fake_sp):
            kw = osdoc.get_subprocess_kwargs()
        self.assertNotIn("stdin", kw)
        self.assertIn("startupinfo", kw)
        self.assertIn("creationflags", kw)
        # Must compose cleanly with callers that explicitly pass stdin=subprocess.DEVNULL
        def _capture_run(*args, **kwargs):
            return kwargs
        merged = _capture_run(["cmd"], stdin=subprocess.DEVNULL, **kw)
        self.assertEqual(merged["stdin"], subprocess.DEVNULL)

    # ------------------------------------------------------------------ #
    # Audio playback clock sync (player.position() anchor, priming, seek, buffering)
    # ------------------------------------------------------------------ #
    def test_audio_clock_sync_priming_bounded_lead_and_seek_settle(self):
        from gui.components.audio_preview import AudioPreviewWidget

        mock_engine = MagicMock()
        mock_engine.os_doc.get_temp_folder.return_value = tempfile.gettempdir()
        mock_engine.load_preferences.return_value = {"gui_lang": "en"}
        fake_mw = MagicMock()
        fake_mw.engine = mock_engine
        fake_mw.text_canvas.words_data = []
        fake_mw.txt.side_effect = lambda k, default=None, **kw: str(default or k)

        ap = AudioPreviewWidget(None, main_window=fake_mw)
        try:
            ap.duration_ms = 20000
            ap.original_duration_ms = 20000
            ap.timeline_duration_s = 20.0
            ap.waveform_timeline._duration = 20.0
            ap.playback_rate = 1.0
            ap._sync_active_word = MagicMock()
            ap._update_ui_for_time = MagicMock()

            fake_state = {"val": QMediaPlayer.PlaybackState.PlayingState}
            fake_pos_ms = {"val": 2000}
            ap.player = MagicMock()
            ap.player.playbackState.side_effect = lambda: fake_state["val"]
            ap.player.position.side_effect = lambda: fake_pos_ms["val"]
            ap.player.playbackRate.return_value = 1.0
            ap.player.duration.return_value = 20000
            ap.player.mediaStatus.return_value = QMediaPlayer.MediaStatus.LoadedMedia

            # 1. Start playback at 2.0s: while player hasn't started advancing (priming),
            #    wall clock elapsed by 0.5s MUST NOT run playhead ahead of 2.0s!
            ap._start_pos_s = 2.0
            ap._at_timeline_end = False
            ap._start_playback_now()
            ap._clock_anchor_wall_t = time.monotonic() - 0.500
            t_priming = ap._get_audio_t()
            self.assertAlmostEqual(t_priming, 2.0, delta=0.02)

            # 2. First hardware positionChanged fires -> priming ends, VSync interpolation bounded to <= 65ms
            fake_pos_ms["val"] = 2050
            ap._on_player_position_changed(2050)
            ap._clock_anchor_wall_t = time.monotonic() - 0.500  # Simulate audio stall / large jitter
            t_bounded = ap._get_audio_t()
            self.assertLessEqual(t_bounded, 2.050 + 0.070)
            self.assertGreaterEqual(t_bounded, 2.050)

            # 3. Buffering media freezes clock cleanly at anchored audio time
            ap.player.mediaStatus.return_value = QMediaPlayer.MediaStatus.BufferingMedia
            ap._on_media_status_changed(QMediaPlayer.MediaStatus.BufferingMedia)
            t_buf = ap._get_audio_t()
            self.assertAlmostEqual(t_buf, 2.050, delta=0.02)

            # 4. Seek to 10.0s sets _seek_settling=True and ignores stale pre-seek positionChanged(2100)
            ap.player.mediaStatus.return_value = QMediaPlayer.MediaStatus.LoadedMedia
            ap.set_position_ms(10000)
            self.assertTrue(ap._seek_settling)
            ap._on_player_position_changed(2100)  # stale pre-seek hardware callback
            self.assertAlmostEqual(ap._get_audio_t(), 10.0, delta=0.02)

            # Hardware catches up to target window (10020ms) -> seek settles and playhead tracks it
            fake_pos_ms["val"] = 10020
            ap._on_player_position_changed(10020)
            self.assertFalse(ap._seek_settling)
            self.assertAlmostEqual(ap._get_audio_t(), 10.020, delta=0.02)
        finally:
            ap.close()
            ap.deleteLater()
            QCoreApplication.processEvents()

    # ------------------------------------------------------------------ #
    # UI Responsiveness: SettingsDialog, FileDropZone, MainWindow
    # ------------------------------------------------------------------ #
    def test_settings_dialog_nonblocking_incremental_build_and_icon_cache(self):
        from api.resolve_handler import ResolveHandler
        from engine.audio_engine import AudioEngine
        from gui.components.titlebar import CustomTitleBar
        from gui.dialogs.settings_dialog import SettingsDialog
        from osdoc import OSDoctor

        osdoc = OSDoctor()
        eng = AudioEngine(osdoc, ResolveHandler(osdoc))
        eng.prewarm_backend_cache("auto")

        # Warm icon cache with first dialog open, then assert subsequent opens don't freeze
        with patch("gui.components.audio_preview.get_available_audio_outputs", side_effect=AssertionError("Cold audio scan ran synchronously!")):
            import gui.components.audio_preview as _ap_mod
            prev_cache = _ap_mod._AUDIO_OUTPUTS_CACHE
            _ap_mod._AUDIO_OUTPUTS_CACHE = None
            try:
                dlg = SettingsDialog(eng)
                dlg.show()
                QCoreApplication.processEvents()
                # showEvent must build ONLY the active page (idx 0) synchronously, not all 9 tabs
                self.assertIn(0, dlg._built_pages)
                self.assertLess(len(dlg._built_pages), 9)
                self.assertGreater(len(CustomTitleBar._pix_cache), 0)
                dlg.close()
                QCoreApplication.processEvents()
            finally:
                _ap_mod._AUDIO_OUTPUTS_CACHE = prev_cache

    def test_file_drop_zone_and_worker_retire_nonblocking(self):
        from gui.widgets.file_drop_zone import FileDropZone
        from gui.main_window import BadWordsGUI

        zone = FileDropZone()
        with tempfile.TemporaryDirectory() as td:
            f = pathlib.Path(td) / "clip.wav"
            f.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")

            def _slow_probe(_path):
                time.sleep(0.25)
                return 12.5

            with patch.object(FileDropZone, "_probe_duration_sec", staticmethod(_slow_probe)):
                t0 = time.perf_counter()
                zone.set_files([str(f)])
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(elapsed_ms, 50.0, f"Drop zone blocked GUI thread for {elapsed_ms:.1f} ms")
                # Let async duration worker finish before exiting test
                deadline = time.perf_counter() + 1.5
                while time.perf_counter() < deadline and str(f) not in zone._durations_sec_cache:
                    time.sleep(0.02)
                    QCoreApplication.processEvents()
                self.assertIn(str(f), zone._durations_sec_cache)
                self.assertAlmostEqual(zone._durations_sec_cache[str(f)], 12.5, places=1)
        zone.close()

        # Verify _retire_background_worker does NOT block GUI thread waiting on slow QThread
        class _SlowThread(QThread):
            def __init__(self):
                super().__init__()
                self.cancel_called = False

            def cancel(self):
                self.cancel_called = True

            def run(self):
                time.sleep(0.25)

        fake_win = MagicMock()
        fake_win._retiring_workers = []
        slow_thread = _SlowThread()
        slow_thread.start()

        t_r0 = time.perf_counter()
        BadWordsGUI._retire_background_worker(fake_win, slow_thread)
        retire_ms = (time.perf_counter() - t_r0) * 1000.0
        self.assertLess(retire_ms, 40.0, f"Worker retirement blocked GUI for {retire_ms:.1f} ms")
        self.assertTrue(slow_thread.cancel_called)
        self.assertIn(slow_thread, fake_win._retiring_workers)
        for w in list(fake_win._retiring_workers):
            w.wait(2000)


if __name__ == "__main__":
    unittest.main()
