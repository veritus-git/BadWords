#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for crash report #032:
RuntimeError: Signal source has been deleted when background updater/support
threads emit Qt signals after WA_DeleteOnClose dialog or window destruction.
"""

import io
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import config  # noqa: E402
from gui.utils import is_valid_qobj, safe_emit  # noqa: E402


class _TestEmitter(QObject):
    done = Signal(bool, str)


class _FakeHttpResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _flush_qt_deletions(rounds: int = 4) -> None:
    app = QApplication.instance()
    if app is None:
        return
    for _ in range(rounds):
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()


def _make_dialog():
    from gui.dialogs.update_dialog import UpdateNotifyDialog

    return UpdateNotifyDialog(
        parent=None,
        lang="en",
        current_ver="4.2.2",
        latest_ver="4.2.3",
        gh_url="https://github.com/veritus-git/BadWords/releases/tag/4.2.3",
        gl_url="https://gitlab.com/badwords/BadWords/-/releases",
        is_win=False,
        is_mac=False,
        install_dir="/tmp/bw_test_install",
        release_notes="- Bug fixes",
    )


class TestCrash032SignalLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])
        config.apply_ui_scaling(mode="manual", pct=100)
        config.apply_dark_app_theme(cls._app)

    def _run_with_captured_thread_exceptions(self, fn):
        captured = []
        prev_hook = threading.excepthook

        def _hook(args):
            captured.append(args)

        threading.excepthook = _hook
        try:
            fn()
        finally:
            threading.excepthook = prev_hook
        return captured

    def test_safe_emit_live_deleted_and_error_cases(self):
        # 1. Live QObject receives signal and returns True
        emitter = _TestEmitter()
        received = []
        emitter.done.connect(lambda ok, err: received.append((ok, err)))
        self.assertTrue(safe_emit(emitter, emitter.done, True, ""))
        self.assertEqual(received, [(True, "")])

        # 2. Deleted QObject returns False without raising
        emitter.deleteLater()
        _flush_qt_deletions()
        self.assertFalse(is_valid_qobj(emitter))
        self.assertFalse(safe_emit(emitter, emitter.done, False, "after delete"))

        # 3. Simulated RuntimeError("Signal source has been deleted") returns False
        fake_owner = MagicMock()
        fake_sig = MagicMock()
        fake_sig.emit.side_effect = RuntimeError("Signal source has been deleted")
        self.assertFalse(safe_emit(fake_owner, fake_sig, True, ""))

        # 4. Unrelated RuntimeError on a live QObject still propagates
        live = _TestEmitter()
        boom_sig = MagicMock()
        boom_sig.emit.side_effect = RuntimeError("boom")
        with self.assertRaisesRegex(RuntimeError, "boom"):
            safe_emit(live, boom_sig, False, "err")
        live.deleteLater()
        _flush_qt_deletions()

    def _reproduce_update_dialog_closed_mid_worker(
        self,
        *,
        returncode=0,
        download_bytes=b"print('ok')",
        run_exc=None,
        expected_log_substr="",
    ):
        started_evt = threading.Event()
        release_evt = threading.Event()
        worker_threads = []
        real_thread = threading.Thread

        def _capturing_thread(*args, **kwargs):
            t = real_thread(*args, **kwargs)
            worker_threads.append(t)
            return t

        def _fake_urlopen(url, timeout=20, context=None):
            if download_bytes is None:
                started_evt.set()
                release_evt.wait(timeout=3.0)
                raise OSError("network offline")
            return _FakeHttpResp(download_bytes)

        def _fake_run(cmd, **kwargs):
            started_evt.set()
            release_evt.wait(timeout=3.0)
            if run_exc is not None:
                raise run_exc
            return subprocess.CompletedProcess(cmd, returncode=returncode, stdout="updater line\n")

        logs_info = []
        logs_err = []

        def _scenario():
            dlg = _make_dialog()
            dlg.show()
            _flush_qt_deletions(2)
            with (
                patch("threading.Thread", side_effect=_capturing_thread),
                patch("urllib.request.urlopen", side_effect=_fake_urlopen),
                patch("subprocess.run", side_effect=_fake_run),
                patch("osdoc.log_info", side_effect=lambda msg: logs_info.append(str(msg))),
                patch("osdoc.log_error", side_effect=lambda msg: logs_err.append(str(msg))),
                patch("startup.crash_report.send_nonfatal_technical_report"),
            ):
                dlg._on_update_now()
                self.assertTrue(started_evt.wait(timeout=2.0), "worker did not reach sync point")
                dlg.close()
                _flush_qt_deletions()
                self.assertFalse(is_valid_qobj(dlg), "WA_DeleteOnClose dialog must be destroyed")
                release_evt.set()
                for t in worker_threads:
                    t.join(timeout=3.0)
                    self.assertFalse(t.is_alive(), "worker thread failed to exit")

        captured = self._run_with_captured_thread_exceptions(_scenario)
        self.assertEqual(captured, [], f"Uncaught thread exceptions: {captured}")
        all_logs = "\n".join(logs_info + logs_err)
        if expected_log_substr:
            self.assertIn(expected_log_substr, all_logs)

    def test_update_dialog_closed_mid_worker_success(self):
        self._reproduce_update_dialog_closed_mid_worker(
            returncode=0,
            expected_log_substr="Auto-update completed successfully (dialog closed).",
        )

    def test_update_dialog_closed_mid_worker_failure_exit_code(self):
        self._reproduce_update_dialog_closed_mid_worker(
            returncode=1,
            expected_log_substr="Auto-update failed (dialog closed): Exit code 1",
        )

    def test_update_dialog_closed_mid_worker_download_failure(self):
        self._reproduce_update_dialog_closed_mid_worker(
            download_bytes=None,
            expected_log_substr="Auto-update failed (dialog closed): Could not download update script",
        )

    def test_update_dialog_closed_mid_worker_exception(self):
        self._reproduce_update_dialog_closed_mid_worker(
            run_exc=OSError("disk full"),
            expected_log_substr="Auto-update failed (dialog closed): disk full",
        )

    def test_update_dialog_live_happy_and_error_paths(self):
        dlg = _make_dialog()
        try:
            dlg.show()
            _flush_qt_deletions(2)
            with patch("startup.crash_report.send_nonfatal_technical_report"):
                dlg._on_update_done(True, "")
            self.assertTrue(dlg._btn_primary.isHidden())
            self.assertTrue(dlg._btn_dismiss.isEnabled())
            self.assertTrue(dlg._lbl_status.text())
        finally:
            dlg.close()
            _flush_qt_deletions()

        dlg2 = _make_dialog()
        try:
            dlg2.show()
            _flush_qt_deletions(2)
            with patch("startup.crash_report.send_nonfatal_technical_report"):
                dlg2._on_update_done(False, "Exit code 1")
            self.assertTrue(dlg2._btn_primary.isEnabled())
            self.assertTrue(dlg2._btn_dismiss.isEnabled())
            self.assertTrue(dlg2._lbl_status.text())
        finally:
            dlg2.close()
            _flush_qt_deletions()

    def test_update_dialog_on_update_done_after_delete_is_safe(self):
        dlg = _make_dialog()
        dlg.show()
        _flush_qt_deletions(2)
        dlg.close()
        _flush_qt_deletions()
        self.assertFalse(is_valid_qobj(dlg))
        with (
            patch("osdoc.log_info"),
            patch("osdoc.log_error"),
        ):
            # Must not raise RuntimeError on deleted QDialog
            dlg._on_update_done(True, "")
            dlg._on_update_done(False, "Exit code 1")

    def test_silent_auto_update_closed_window_no_thread_exception(self):
        from gui.main_window import BadWordsGUI

        started_evt = threading.Event()
        release_evt = threading.Event()
        worker_threads = []
        real_thread = threading.Thread

        def _capturing_thread(*args, **kwargs):
            t = real_thread(*args, **kwargs)
            worker_threads.append(t)
            return t

        def _fake_urlopen(url, timeout=20, context=None):
            return _FakeHttpResp(b"print('ok')")

        def _fake_run(cmd, **kwargs):
            started_evt.set()
            release_evt.wait(timeout=3.0)
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="ok\n")

        logs_info = []
        logs_err = []

        def _scenario():
            fake_win = _TestEmitter()
            fake_win._is_closing = False
            fake_win._show_auto_update_done = MagicMock()
            fake_win.engine = MagicMock()
            fake_win.engine.os_doc.is_win = False
            fake_win.engine.os_doc.install_dir = "/tmp/bw_test_install"
            fake_win.engine.os_doc.get_subprocess_kwargs.return_value = {}

            with (
                patch("threading.Thread", side_effect=_capturing_thread),
                patch("urllib.request.urlopen", side_effect=_fake_urlopen),
                patch("subprocess.run", side_effect=_fake_run),
                patch("osdoc.log_info", side_effect=lambda msg: logs_info.append(str(msg))),
                patch("osdoc.log_error", side_effect=lambda msg: logs_err.append(str(msg))),
            ):
                BadWordsGUI._do_silent_auto_update(
                    fake_win,
                    "4.2.3",
                    "https://github.com/veritus-git/BadWords/releases/tag/4.2.3",
                    "https://gitlab.com/badwords/BadWords/-/releases",
                )
                self.assertTrue(started_evt.wait(timeout=2.0), "silent worker did not reach sync point")
                fake_win._is_closing = True
                fake_win.deleteLater()
                _flush_qt_deletions()
                self.assertFalse(is_valid_qobj(fake_win))
                release_evt.set()
                for t in worker_threads:
                    t.join(timeout=3.0)
                    self.assertFalse(t.is_alive())

        captured = self._run_with_captured_thread_exceptions(_scenario)
        self.assertEqual(captured, [], f"Uncaught thread exceptions: {captured}")
        self.assertIn("applied silently (window closed).", "\n".join(logs_info + logs_err))

    def test_sibling_settings_dialog_emit_sites_guarded(self):
        # Lightweight structural + behavioral check without booting full SettingsDialog
        sd_parts = [ROOT / "src" / "gui" / "dialogs" / "settings_dialog.py"]
        tabs_dir = ROOT / "src" / "gui" / "dialogs" / "settings_tabs"
        if tabs_dir.is_dir():
            sd_parts.extend(sorted(tabs_dir.glob("*.py")))
        src = "\n".join(p.read_text(encoding="utf-8") for p in sd_parts)
        self.assertNotIn("_bridge.done.emit(", src)
        self.assertNotIn("signals.finished.emit(", src)
        self.assertIn("safe_emit(_bridge, _bridge.done,", src)
        self.assertIn("safe_emit(signals, signals.finished,", src)
        self.assertIn("_is_valid_qobj = is_valid_qobj", src)

        # Simulate background thread emitting on deleted support/inline-update QObject
        captured = []

        def _scenario():
            bridge = _TestEmitter()
            bridge.deleteLater()
            _flush_qt_deletions()
            self.assertFalse(is_valid_qobj(bridge))
            t = threading.Thread(target=lambda: safe_emit(bridge, bridge.done, True, ""))
            t.start()
            t.join(timeout=2.0)

        captured = self._run_with_captured_thread_exceptions(_scenario)
        self.assertEqual(captured, [], f"Uncaught thread exceptions: {captured}")


if __name__ == "__main__":
    unittest.main()
