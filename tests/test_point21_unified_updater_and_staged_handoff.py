#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for BadWords Roadmap Point 21:
- Unified single update service (src/engine/updater_service.py)
- Safe two-phase staged update handoff eliminating live overwrite / #035 DLL locks
- Rollback on deployment failure, PID wait & timeout abort safety
- Stale Windows pip ~* temp cleanup & BadWords Bridge.lua refresh
- Early cold-start pending update guard (src/startup/pending_update.py)
- UpdateNotifyDialog dismiss persistence & Restart & Install UX
- Dead legacy update scripts deleted, zero long dashes, 11-lang i18n parity
"""

import importlib.util
import io
import json
import os
import pathlib
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

UPDATER_PATH = ROOT / "setupfiles" / "updater.py"


def _load_updater():
    spec = importlib.util.spec_from_file_location("bw_updater_p21", str(UPDATER_PATH))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _build_fake_install_and_zip(base_dir: pathlib.Path):
    """Creates a realistic fake 4.2.3 BadWords install dir and a real 4.2.5 release zip."""
    inst = base_dir / "BadWords"
    (inst / "engine").mkdir(parents=True)
    (inst / "config").mkdir(parents=True)
    (inst / "saves").mkdir(parents=True)
    (inst / "models").mkdir(parents=True)
    (inst / "setupfiles").mkdir(parents=True)
    (inst / "venv" / "Lib" / "site-packages" / "~umpy").mkdir(parents=True)
    (inst / "venv" / "Lib" / "site-packages" / "~umpy.libs").mkdir(parents=True)

    (inst / "main.py").write_text("# main 4.2.3\n", encoding="utf-8")
    (inst / "osdoc.py").write_text("# osdoc 4.2.3\n", encoding="utf-8")
    (inst / "engine" / "asr_v2.py").write_text("ASR_VER = '4.2.3'\n", encoding="utf-8")
    (inst / "config" / "app_constants.py").write_text('VERSION = "4.2.3"\n', encoding="utf-8")
    (inst / ".version").write_text("4.2.3\n", encoding="utf-8")
    (inst / "settings.json").write_text('{"gui_lang": "en", "custom_keep": 42}\n', encoding="utf-8")
    (inst / "saves" / "proj.bws").write_bytes(b"USER_PROJECT_DATA")
    (inst / "models" / "m.bin").write_bytes(b"MODEL_DATA")
    (inst / "venv" / "Lib" / "site-packages" / "~umpy" / "junk.tmp").write_bytes(b"stale")
    (inst / "venv" / "Lib" / "site-packages" / "~umpy.libs" / "old.dll").write_bytes(b"stale")
    shutil.copy2(UPDATER_PATH, inst / "setupfiles" / "updater.py")

    zip_path = base_dir / "BadWords-4.2.5.zip"
    updater_bytes = UPDATER_PATH.read_bytes()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        root_prefix = "BadWords-4.2.5/"
        zf.writestr(root_prefix + "src/main.py", "# main 4.2.5\n")
        zf.writestr(root_prefix + "src/osdoc.py", "# osdoc 4.2.5\n")
        zf.writestr(root_prefix + "src/engine/asr_v2.py", "ASR_VER = '4.2.5'\n")
        zf.writestr(root_prefix + "src/config/app_constants.py", 'VERSION = "4.2.5"\n')
        zf.writestr(root_prefix + "setupfiles/BadWords Bridge.lua", "-- bridge lua 4.2.5\n")
        zf.writestr(root_prefix + "setupfiles/resolve_wrapper_template.py", "# __BADWORDS_INSTALL_DIR__\n")
        zf.writestr(root_prefix + "setupfiles/updater.py", updater_bytes)

    return inst, zip_path


class TestPoint21UnifiedUpdater(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])
        import config
        config.apply_ui_scaling(mode="manual", pct=100)
        config.apply_dark_app_theme(cls._app)

    def test_dead_legacy_update_scripts_removed(self):
        for rel in (
            "updaters",
            "updaters/update-linux.sh",
            "updaters/update-mac.sh",
            "setupfiles/legacy",
            "setupfiles/legacy/update-windows.bat",
            "setupfiles/update-windows.bat",
            "setupfiles/update-linux.sh",
            "setupfiles/update-mac.sh",
        ):
            self.assertFalse((ROOT / rel).exists(), f"Dead legacy path must be deleted: {rel}")

    def test_two_phase_staged_update_roundtrip_subprocess(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            inst, zip_path = _build_fake_install_and_zip(base)
            zip_url = zip_path.as_uri()

            # Small harness runs the real updater.py CLI with download redirected to our local zip.
            runner = base / "run_upd.py"
            runner.write_text(
                "import importlib.util, sys\n"
                f"spec = importlib.util.spec_from_file_location('upd', {str(inst / 'setupfiles' / 'updater.py')!r})\n"
                "m = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(m)\n"
                f"_real_dl = m.download\n"
                f"m.download = lambda url, dest: _real_dl({zip_url!r}, dest)\n"
                "m.refresh_os_launchers_and_shortcuts = lambda *a, **kw: None\n"
                "m.ensure_ffmpeg = lambda *a, **kw: True\n"
                "sys.argv = ['updater.py'] + sys.argv[1:]\n"
                "m.main()\n",
                encoding="utf-8",
            )

            # Phase 1: --stage-only must NOT alter any live file in inst
            r1 = subprocess.run(
                [sys.executable, str(runner), "--install-dir", str(inst), "--version", "4.2.5",
                 "--stage-only", "--no-self-upgrade", "--skip-models"],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(r1.returncode, 0, msg=f"stage stdout={r1.stdout}\nstderr={r1.stderr}")

            manifest_path = inst / "temp" / "pending_update" / "pending_update.json"
            self.assertTrue(manifest_path.is_file(), "pending_update.json must be created")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], "4.2.5")
            self.assertTrue(pathlib.Path(manifest["updater_script"]).is_file())
            self.assertTrue(pathlib.Path(manifest["extracted_root"]).is_dir())

            # CRITICAL (#035 invariant): live files remain 100% untouched after staging!
            self.assertEqual((inst / "engine" / "asr_v2.py").read_text(encoding="utf-8"), "ASR_VER = '4.2.3'\n")
            self.assertEqual((inst / ".version").read_text(encoding="utf-8").strip(), "4.2.3")
            self.assertTrue((inst / "venv" / "Lib" / "site-packages" / "~umpy").is_dir())

            # Phase 2: --apply-staged --wait-pid 0 swaps files, cleans ~*, preserves user data
            runner2 = base / "run_apply.py"
            runner2.write_text(
                "import importlib.util, sys\n"
                f"spec = importlib.util.spec_from_file_location('upd', {manifest['updater_script']!r})\n"
                "m = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(m)\n"
                "m.refresh_os_launchers_and_shortcuts = lambda *a, **kw: None\n"
                "m.ensure_ffmpeg = lambda *a, **kw: True\n"
                "sys.argv = ['updater.py'] + sys.argv[1:]\n"
                "m.main()\n",
                encoding="utf-8",
            )
            r2 = subprocess.run(
                [sys.executable, str(runner2), "--install-dir", str(inst), "--apply-staged",
                 str(manifest_path), "--wait-pid", "0", "--no-self-upgrade", "--skip-models"],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(r2.returncode, 0, msg=f"apply stdout={r2.stdout}\nstderr={r2.stderr}")

            self.assertEqual((inst / "engine" / "asr_v2.py").read_text(encoding="utf-8"), "ASR_VER = '4.2.5'\n")
            self.assertEqual((inst / "main.py").read_text(encoding="utf-8"), "# main 4.2.5\n")
            self.assertEqual((inst / ".version").read_text(encoding="utf-8").strip(), "4.2.5")
            self.assertFalse((inst / "venv" / "Lib" / "site-packages" / "~umpy").exists())
            self.assertFalse((inst / "venv" / "Lib" / "site-packages" / "~umpy.libs").exists())
            self.assertEqual((inst / "settings.json").read_text(encoding="utf-8"), '{"gui_lang": "en", "custom_keep": 42}\n')
            self.assertEqual((inst / "saves" / "proj.bws").read_bytes(), b"USER_PROJECT_DATA")
            self.assertEqual((inst / "models" / "m.bin").read_bytes(), b"MODEL_DATA")
            self.assertFalse(manifest_path.exists(), "Manifest must be removed after successful apply")

    def test_rollback_restores_previous_code_on_deploy_failure(self):
        updater = _load_updater()
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            inst, zip_path = _build_fake_install_and_zip(base)
            stage_dir = inst / "temp" / "pending_update" / "stage_4.2.5"
            extract_dir = stage_dir / "extracted"
            extract_dir.mkdir(parents=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)
            extracted_root = extract_dir / "BadWords-4.2.5"
            staged_upd = stage_dir / "updater.py"
            shutil.copy2(UPDATER_PATH, staged_upd)
            manifest_path = inst / "temp" / "pending_update" / "pending_update.json"
            manifest_path.write_text(json.dumps({
                "version": "4.2.5",
                "rel_tag": "4.2.5",
                "prev_version": "4.2.3",
                "install_dir": str(inst),
                "stage_dir": str(stage_dir),
                "extracted_root": str(extracted_root),
                "updater_script": str(staged_upd),
            }), encoding="utf-8")

            real_copytree = shutil.copytree
            call_count = {"n": 0}

            def _failing_copytree(src, dst, *args, **kwargs):
                # Allow backup copytree calls; fail on the actual deploy into install_dir
                if pathlib.Path(dst).resolve() == inst.resolve():
                    call_count["n"] += 1
                    raise OSError("Simulated disk full during deploy")
                return real_copytree(src, dst, *args, **kwargs)

            args = MagicMock(
                apply_staged=str(manifest_path),
                wait_pid=0,
                wait_timeout=1.0,
                skip_models=True,
                relaunch=False,
            )
            with patch("shutil.copytree", side_effect=_failing_copytree):
                rc = updater._apply_staged_update(str(inst), args)

            self.assertNotEqual(rc, 0)
            self.assertGreaterEqual(call_count["n"], 1)
            self.assertEqual((inst / "main.py").read_text(encoding="utf-8"), "# main 4.2.3\n")
            self.assertEqual((inst / "engine" / "asr_v2.py").read_text(encoding="utf-8"), "ASR_VER = '4.2.3'\n")
            self.assertTrue(manifest_path.is_file(), "Manifest must remain after failed deploy")

    def test_wait_for_pid_exit_and_timeout_abort_safety(self):
        updater = _load_updater()
        # 1. Short-lived child exits cleanly -> wait_for_pid_exit returns True
        short_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.05)"])
        try:
            self.assertTrue(updater.wait_for_pid_exit(short_proc.pid, timeout_s=3.0))
        finally:
            short_proc.wait(timeout=3.0)

        # 2. Live child process -> --apply-staged aborts non-zero without touching live files
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            inst, zip_path = _build_fake_install_and_zip(base)
            stage_dir = inst / "temp" / "pending_update" / "stage_4.2.5"
            extract_dir = stage_dir / "extracted"
            extract_dir.mkdir(parents=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)
            extracted_root = extract_dir / "BadWords-4.2.5"
            staged_upd = stage_dir / "updater.py"
            shutil.copy2(UPDATER_PATH, staged_upd)
            manifest_path = inst / "temp" / "pending_update" / "pending_update.json"
            manifest_path.write_text(json.dumps({
                "version": "4.2.5",
                "rel_tag": "4.2.5",
                "prev_version": "4.2.3",
                "install_dir": str(inst),
                "stage_dir": str(stage_dir),
                "extracted_root": str(extracted_root),
                "updater_script": str(staged_upd),
            }), encoding="utf-8")

            live_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
            try:
                r = subprocess.run(
                    [sys.executable, str(staged_upd), "--install-dir", str(inst),
                     "--apply-staged", str(manifest_path),
                     "--wait-pid", str(live_proc.pid), "--wait-timeout", "0.1",
                     "--no-self-upgrade", "--skip-models"],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual((inst / "engine" / "asr_v2.py").read_text(encoding="utf-8"), "ASR_VER = '4.2.3'\n")
                self.assertTrue(manifest_path.is_file(), "Manifest must be preserved on timeout abort")
            finally:
                live_proc.terminate()
                live_proc.wait(timeout=3.0)

    def test_deploy_davinci_wrappers_refreshes_existing_bridge_lua_only(self):
        updater = _load_updater()
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            inst = base / "inst"
            (inst / "setupfiles").mkdir(parents=True)
            (inst / "setupfiles" / "resolve_wrapper_template.py").write_text(
                "DIR='__BADWORDS_INSTALL_DIR__'\n", encoding="utf-8"
            )
            (inst / "setupfiles" / "BadWords Bridge.lua").write_text(
                "-- NEW BRIDGE LUA 4.2.5\n", encoding="utf-8"
            )

            free_dir = base / "resolve_free"
            studio_dir = base / "resolve_studio"
            free_dir.mkdir()
            studio_dir.mkdir()
            (free_dir / "BadWords.py").write_text("OLD", encoding="utf-8")
            (free_dir / "BadWords Bridge.lua").write_text("OLD LUA", encoding="utf-8")
            (studio_dir / "BadWords.py").write_text("OLD", encoding="utf-8")
            # studio_dir deliberately has NO BadWords Bridge.lua

            with patch.object(updater, "get_resolve_script_dirs", return_value=[str(free_dir), str(studio_dir)]):
                updater.deploy_davinci_wrappers(str(inst))

            self.assertIn(str(inst).replace("\\", "/"), (free_dir / "BadWords.py").read_text(encoding="utf-8"))
            self.assertIn(str(inst).replace("\\", "/"), (studio_dir / "BadWords.py").read_text(encoding="utf-8"))
            self.assertEqual((free_dir / "BadWords Bridge.lua").read_text(encoding="utf-8"), "-- NEW BRIDGE LUA 4.2.5\n")
            self.assertFalse((studio_dir / "BadWords Bridge.lua").exists(), "Must never plant Bridge.lua on Studio")

    def test_startup_pending_update_guard(self):
        from startup import pending_update

        # 1. Fast no-op when no manifest exists (< 5ms)
        with tempfile.TemporaryDirectory() as td:
            src_dir = pathlib.Path(td) / "src"
            src_dir.mkdir()
            t0 = time.monotonic()
            applied = pending_update.apply_pending_update_if_present(str(src_dir))
            dt_ms = (time.monotonic() - t0) * 1000.0
            self.assertFalse(applied)
            self.assertLess(dt_ms, 5.0)

        # 2. Skips .git dev repo even if manifest exists
        with tempfile.TemporaryDirectory() as td:
            inst = pathlib.Path(td)
            (inst / ".git").mkdir()
            src_dir = inst / "src"
            src_dir.mkdir()
            pdir = inst / "temp" / "pending_update"
            sdir = pdir / "stage_4.2.5"
            sdir.mkdir(parents=True)
            upd = sdir / "updater.py"
            upd.write_text("print('hi')\n", encoding="utf-8")
            (pdir / "pending_update.json").write_text(json.dumps({
                "version": "4.2.5",
                "updater_script": str(upd),
                "stage_dir": str(sdir),
            }), encoding="utf-8")
            with patch("subprocess.run") as mock_run:
                self.assertFalse(pending_update.apply_pending_update_if_present(str(src_dir)))
                mock_run.assert_not_called()

        # 3. Invokes staged updater.py --apply-staged when valid manifest exists
        with tempfile.TemporaryDirectory() as td:
            inst = pathlib.Path(td)
            src_dir = inst / "src"
            src_dir.mkdir()
            pdir = inst / "temp" / "pending_update"
            sdir = pdir / "stage_4.2.5"
            sdir.mkdir(parents=True)
            upd = sdir / "updater.py"
            upd.write_text("print('hi')\n", encoding="utf-8")
            mpath = pdir / "pending_update.json"
            mpath.write_text(json.dumps({
                "version": "4.2.5",
                "updater_script": str(upd),
                "stage_dir": str(sdir),
            }), encoding="utf-8")
            with patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run:
                self.assertTrue(pending_update.apply_pending_update_if_present(str(src_dir)))
                mock_run.assert_called_once()
                cmd = mock_run.call_args.args[0]
                self.assertIn("--apply-staged", cmd)
                self.assertIn(str(mpath), cmd)
                self.assertIn("--wait-pid", cmd)
                self.assertIn("0", cmd)

    def test_updater_service_guards_and_handoff(self):
        import engine.updater_service as us

        # 1. Verified SSL context default (never CERT_NONE)
        ctx = us.build_verified_ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

        # 2. Reject corrupt HTML / invalid Python syntax download
        bad_resp = MagicMock()
        bad_resp.__enter__.return_value = io.BytesIO(b"<html>502 Bad Gateway</html>")
        bad_resp.__exit__.return_value = False
        with patch("urllib.request.urlopen", return_value=bad_resp), \
             patch("subprocess.run") as mock_run:
            ok, err = us.run_inline_updater_script(
                install_dir="/tmp/bw_p21",
                target_ver="4.2.5",
                is_win=False,
                urls=["https://example.invalid/updater.py"],
                os_doc=None,
            )
            self.assertFalse(ok)
            self.assertIn("syntax", err.lower())
            mock_run.assert_not_called()
        self.assertFalse(us.is_update_in_progress())

        # 3. Concurrency guard prevents overlapping updater runs
        entered = threading.Event()
        release = threading.Event()

        def _slow_run(cmd, **kw):
            entered.set()
            release.wait(timeout=3.0)
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="ok\n")

        good_resp = MagicMock()
        good_resp.__enter__.return_value = io.BytesIO(b"print('ok')\n")
        good_resp.__exit__.return_value = False
        results = {}
        with patch("urllib.request.urlopen", return_value=good_resp), \
             patch("subprocess.run", side_effect=_slow_run):
            t = threading.Thread(
                target=lambda: results.setdefault(
                    "first",
                    us.run_inline_updater_script("/tmp/bw_p21", "4.2.5", False, ["https://example.invalid/u.py"]),
                )
            )
            t.start()
            self.assertTrue(entered.wait(timeout=2.0))
            self.assertTrue(us.is_update_in_progress())
            second = us.run_inline_updater_script("/tmp/bw_p21", "4.2.5", False, ["https://example.invalid/u.py"])
            self.assertFalse(second[0])
            self.assertIn("already in progress", second[1].lower())
            release.set()
            t.join(timeout=3.0)
        self.assertEqual(results["first"], (True, ""))
        self.assertFalse(us.is_update_in_progress())

        # 4. Detached handoff: skips Resolve host, skips --relaunch when embedded, one-shot guard
        with tempfile.TemporaryDirectory() as td:
            inst = pathlib.Path(td)
            sdir = inst / "temp" / "pending_update" / "stage_4.2.5"
            sdir.mkdir(parents=True)
            upd = sdir / "updater.py"
            upd.write_text("print('ok')\n", encoding="utf-8")
            us.write_pending_update_manifest(str(inst), {
                "version": "4.2.5",
                "updater_script": str(upd),
                "stage_dir": str(sdir),
            })

            us._handoff_launched = False
            with patch.object(sys, "executable", "/opt/resolve/bin/resolve"), \
                 patch("subprocess.Popen") as mock_popen:
                self.assertFalse(us.launch_staged_update_on_exit(str(inst), is_win=False))
                mock_popen.assert_not_called()

            us._handoff_launched = False
            with patch.dict(os.environ, {"BADWORDS_EMBEDDED": "1"}), \
                 patch("subprocess.Popen") as mock_popen:
                self.assertTrue(us.launch_staged_update_on_exit(str(inst), is_win=False, relaunch=True))
                mock_popen.assert_called_once()
                cmd = mock_popen.call_args.args[0]
                self.assertIn("--apply-staged", cmd)
                self.assertIn("--wait-pid", cmd)
                self.assertNotIn("--relaunch", cmd)
                # Second call must be blocked by one-shot guard
                self.assertFalse(us.launch_staged_update_on_exit(str(inst), is_win=False, relaunch=True))
                self.assertEqual(mock_popen.call_count, 1)

            # Cleanup flag for subsequent tests
            us._handoff_launched = False

    def test_dialogs_dismiss_restart_and_i18n_hygiene(self):
        from PySide6.QtWidgets import QWidget
        from gui.dialogs.update_dialog import UpdateNotifyDialog
        from gui.dialogs.v4_migration_dialog import V4MigrationDialog

        # 1. _on_dismiss persists auto_check_updates=False and auto_update_on_start=False
        parent = QWidget()
        parent.engine = MagicMock()
        parent._settings_dialog = None
        dlg_dismiss = UpdateNotifyDialog(
            parent=parent, lang="en", current_ver="4.2.3", latest_ver="4.2.5",
            gh_url="https://github.com/veritus-git/BadWords/releases/tag/4.2.5",
            gl_url="https://gitlab.com/badwords/BadWords/-/releases",
            is_win=False, is_mac=False, install_dir="/tmp/bw_dismiss_test",
            release_notes="- Test",
        )
        dlg_dismiss.setAttribute(__import__("PySide6.QtCore").QtCore.Qt.WA_DeleteOnClose, False)
        dlg_dismiss._on_dismiss()
        parent.engine.save_preferences.assert_called_once_with({
            "auto_check_updates": False,
            "auto_update_on_start": False,
        })
        dlg_dismiss.close()
        dlg_dismiss.deleteLater()

        # 2. _on_update_done(True, "") shows _btn_restart & hides _btn_primary when staged manifest exists
        with tempfile.TemporaryDirectory() as td:
            inst = pathlib.Path(td)
            sdir = inst / "temp" / "pending_update" / "stage_4.2.5"
            sdir.mkdir(parents=True)
            upd = sdir / "updater.py"
            upd.write_text("print('ok')\n", encoding="utf-8")
            import engine.updater_service as us
            us.write_pending_update_manifest(str(inst), {
                "version": "4.2.5",
                "updater_script": str(upd),
                "stage_dir": str(sdir),
            })
            dlg_staged = UpdateNotifyDialog(
                parent=parent, lang="en", current_ver="4.2.3", latest_ver="4.2.5",
                gh_url="https://github.com/veritus-git/BadWords/releases/tag/4.2.5",
                gl_url="https://gitlab.com/badwords/BadWords/-/releases",
                is_win=False, is_mac=False, install_dir=str(inst),
                release_notes="- Test",
            )
            dlg_staged.setAttribute(__import__("PySide6.QtCore").QtCore.Qt.WA_DeleteOnClose, False)
            with patch.dict(os.environ, {"BADWORDS_EMBEDDED": "0"}):
                dlg_staged._on_update_done(True, "")
            self.assertTrue(dlg_staged._btn_primary.isHidden())
            self.assertFalse(dlg_staged._btn_restart.isHidden())
            self.assertEqual(parent._pending_update_ver, "4.2.5")
            dlg_staged.close()
            dlg_staged.deleteLater()

        parent.deleteLater()

        # 3. V4MigrationDialog instantiates cleanly in EN / PL / ZH
        for lang_code in ("en", "pl", "zh"):
            mdlg = V4MigrationDialog(lang=lang_code)
            mdlg.close()
            mdlg.deleteLater()

        # 4. Zero long dashes in key updater files + all 11 i18n JSON files + exact key parity
        for rel in (
            "setupfiles/updater.py",
            "src/engine/updater_service.py",
            "src/startup/pending_update.py",
            "src/gui/dialogs/update_dialog.py",
            "src/gui/dialogs/v4_migration_dialog.py",
        ):
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("\u2014", txt, f"Found em-dash in {rel}")
            self.assertNotIn("\u2013", txt, f"Found en-dash in {rel}")

        i18n_files = sorted((ROOT / "src" / "i18n").glob("*.json"))
        self.assertEqual(len(i18n_files), 11)
        base_keys = None
        for fp in i18n_files:
            raw = fp.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", raw, f"Found em-dash in {fp.name}")
            self.assertNotIn("\u2013", raw, f"Found en-dash in {fp.name}")
            data = json.loads(raw)
            for k in ("update_notify_staged_ready", "update_notify_btn_restart_now", "update_notify_already_running"):
                self.assertIn(k, data, f"Missing {k} in {fp.name}")
                self.assertTrue(str(data[k]).strip())
            if base_keys is None:
                base_keys = set(data.keys())
            else:
                self.assertEqual(set(data.keys()), base_keys, f"Key mismatch in {fp.name}")

    def test_p0_1_pending_update_skips_resolve_and_fuscript_hosts(self):
        from startup import pending_update

        # 1. With Resolve.exe / fuscript.exe as sys.executable and a valid venv Python, uses venv Python
        with tempfile.TemporaryDirectory() as td:
            inst = pathlib.Path(td)
            src_dir = inst / "src"
            src_dir.mkdir()
            if os.name == "nt":
                venv_py = inst / "venv" / "Scripts" / "python.exe"
            else:
                venv_py = inst / "venv" / "bin" / "python3"
            venv_py.parent.mkdir(parents=True)
            venv_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

            pdir = inst / "temp" / "pending_update"
            sdir = pdir / "stage_4.2.5"
            sdir.mkdir(parents=True)
            upd = sdir / "updater.py"
            upd.write_text("print('ok')\n", encoding="utf-8")
            (pdir / "pending_update.json").write_text(json.dumps({
                "version": "4.2.5",
                "updater_script": str(upd),
                "stage_dir": str(sdir),
            }), encoding="utf-8")

            for host_exe in (
                "C:\\Program Files\\Blackmagic Design\\DaVinci Resolve\\Resolve.exe",
                "/opt/resolve/bin/fuscript",
            ):
                with patch.object(sys, "executable", host_exe), \
                     patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run:
                    self.assertTrue(pending_update.apply_pending_update_if_present(str(src_dir)))
                    mock_run.assert_called_once()
                    invoked_exe = mock_run.call_args.args[0][0]
                    self.assertEqual(pathlib.Path(invoked_exe).resolve(), venv_py.resolve())
                    self.assertNotIn("resolve", os.path.basename(invoked_exe).lower())
                    self.assertNotIn("fuscript", os.path.basename(invoked_exe).lower())

        # 2. Without venv Python and non-Python host exe, refuses to run and logs to stderr
        with tempfile.TemporaryDirectory() as td:
            inst = pathlib.Path(td)
            src_dir = inst / "src"
            src_dir.mkdir()
            pdir = inst / "temp" / "pending_update"
            sdir = pdir / "stage_4.2.5"
            sdir.mkdir(parents=True)
            upd = sdir / "updater.py"
            upd.write_text("print('ok')\n", encoding="utf-8")
            (pdir / "pending_update.json").write_text(json.dumps({
                "version": "4.2.5",
                "updater_script": str(upd),
                "stage_dir": str(sdir),
            }), encoding="utf-8")

            for host_exe in ("/opt/resolve/bin/Resolve.exe", "/opt/resolve/bin/fuscript.exe", "/opt/bw/badwords.exe"):
                err_buf = io.StringIO()
                with patch.object(sys, "executable", host_exe), \
                     patch("startup.env_guard.find_venv_python", return_value=None), \
                     patch("sys.stderr", err_buf), \
                     patch("subprocess.run") as mock_run:
                    self.assertFalse(pending_update.apply_pending_update_if_present(str(src_dir)))
                    mock_run.assert_not_called()
                    self.assertIn("no valid python interpreter", err_buf.getvalue().lower())

    def test_p1_1_apply_staged_does_not_delete_external_stage_dir(self):
        updater = _load_updater()
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            inst, zip_path = _build_fake_install_and_zip(base)

            # External stage dir deliberately OUTSIDE temp/pending_update
            ext_stage = base / "external_important_dir"
            ext_extract = ext_stage / "extracted"
            ext_extract.mkdir(parents=True)
            sentinel = ext_stage / "keep_me.txt"
            sentinel.write_text("DO_NOT_DELETE", encoding="utf-8")
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(ext_extract)
            extracted_root = ext_extract / "BadWords-4.2.5"

            pdir = inst / "temp" / "pending_update"
            pdir.mkdir(parents=True, exist_ok=True)
            manifest_path = pdir / "pending_update.json"
            manifest_path.write_text(json.dumps({
                "version": "4.2.5",
                "rel_tag": "4.2.5",
                "prev_version": "4.2.3",
                "install_dir": str(inst),
                "stage_dir": str(ext_stage),
                "extracted_root": str(extracted_root),
                "updater_script": str(UPDATER_PATH),
            }), encoding="utf-8")

            args = MagicMock(
                apply_staged=str(manifest_path),
                wait_pid=0,
                wait_timeout=1.0,
                skip_models=True,
                relaunch=False,
            )
            with patch.object(updater, "refresh_os_launchers_and_shortcuts", lambda *a, **kw: None), \
                 patch.object(updater, "ensure_ffmpeg", lambda *a, **kw: True):
                rc = updater._apply_staged_update(str(inst), args)

            self.assertEqual(rc, 0)
            self.assertTrue(ext_stage.is_dir(), "External --stage-dir must NEVER be deleted")
            self.assertTrue(sentinel.is_file(), "External files must remain untouched")
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "DO_NOT_DELETE")
            self.assertFalse(manifest_path.exists())

    def test_p1_2_and_p2_1_update_dialog_escaped_ampersand_and_hidden_cancel(self):
        from PySide6.QtWidgets import QWidget
        from gui.dialogs.update_dialog import UpdateNotifyDialog
        from gui.utils import _txt
        import engine.updater_service as us

        parent = QWidget()
        parent.engine = MagicMock()
        parent._settings_dialog = None
        with tempfile.TemporaryDirectory() as td:
            inst = pathlib.Path(td)
            sdir = inst / "temp" / "pending_update" / "stage_4.2.6"
            sdir.mkdir(parents=True)
            upd = sdir / "updater.py"
            upd.write_text("print('ok')\n", encoding="utf-8")
            us.write_pending_update_manifest(str(inst), {
                "version": "4.2.6",
                "updater_script": str(upd),
                "stage_dir": str(sdir),
            })

            for lang_code, expected_btn in (
                ("en", "Restart && Install"),
                ("de", "Neu starten && installieren"),
            ):
                dlg = UpdateNotifyDialog(
                    parent=parent, lang=lang_code, current_ver="4.2.5", latest_ver="4.2.6",
                    gh_url="https://github.com/veritus-git/BadWords/releases/tag/4.2.6",
                    gl_url="https://gitlab.com/badwords/BadWords/-/releases",
                    is_win=False, is_mac=False, install_dir=str(inst),
                    release_notes="- Test",
                )
                dlg.setAttribute(__import__("PySide6.QtCore").QtCore.Qt.WA_DeleteOnClose, False)
                self.assertEqual(dlg._btn_restart.text(), expected_btn)
                with patch.dict(os.environ, {"BADWORDS_EMBEDDED": "0"}):
                    dlg._on_update_done(True, "")
                self.assertTrue(dlg._btn_cancel.isHidden(), f"Cancel must be hidden in staged state ({lang_code})")
                self.assertTrue(dlg._btn_primary.isHidden())
                self.assertFalse(dlg._btn_restart.isHidden())
                self.assertEqual(dlg._btn_dismiss.text(), _txt(lang_code, "btn_close"))
                dlg.close()
                dlg.deleteLater()

        parent.deleteLater()

    def test_p1_3_settings_general_staged_status_is_concise_no_overflow(self):
        from PySide6.QtWidgets import QWidget, QDialog
        from gui.dialogs.settings_tabs.general_tab import GeneralTabMixin
        from gui.utils import _txt
        import config
        import engine.updater_service as us

        # Minimal host exercising GeneralTabMixin._build_page_general directly (< 0.1s)
        class _MiniSettings(GeneralTabMixin, QDialog):
            TAB_GENERAL = 0

            def __init__(self, eng):
                super().__init__()
                self.engine = eng
                self._is_basic_mode = True
                self._advanced_widgets = []
                self._mw = QWidget()
                self.resize(config.S(750), config.S(600))

            def txt(self, key, default=None, **kw):
                return _txt("en", key, default=default) if default is not None else _txt("en", key)

            def _get_main_window(self):
                return self._mw

            def _register_search_entry(self, *a, **kw):
                pass

            def _on_import_settings(self):
                pass

            def _on_export_settings(self):
                pass

            def _open_local_path(self, _p):
                pass

            def _add_card_row(self, card, lbl_key, widget, default, reset_fn, **kw):
                row = QWidget(card)
                row._label_widget = QWidget(row)
                card._lay.addWidget(row)
                return row

            def _update_auto_update_availability(self, enabled, animated=False):
                pass

            def _update_file_proxy_options_availability(self, enabled, animated=False):
                pass

            def _apply_auto_update_dim_opacity(self, val):
                pass

            def _apply_file_proxy_options_opacity(self, val):
                pass

        with tempfile.TemporaryDirectory() as td:
            inst = pathlib.Path(td)
            eng = MagicMock()
            eng.load_preferences.return_value = {"gui_lang": "en", "auto_check_updates": True}
            eng.os_doc.install_dir = str(inst)
            eng.os_doc.is_win = False
            eng.os_doc.log_file = str(inst / "badwords_debug.log")

            dlg = _MiniSettings(eng)
            dlg.show()
            captured = {}
            mock_thr = MagicMock()
            mock_thr.latest_is_prerelease = False
            mock_thr.update_available.connect.side_effect = lambda fn: captured.setdefault("cb", fn)
            mock_thr_cls = MagicMock(return_value=mock_thr)
            with patch("gui.dialogs.settings_tabs.general_tab._dialog_facade", return_value=mock_thr_cls):
                page_gen = dlg._build_page_general({"gui_lang": "en", "auto_check_updates": True})
                page_gen.setParent(dlg)
                self.assertIn("cb", captured)
                captured["cb"]("4.2.6", "https://example.invalid/gh", "https://example.invalid/gl", "")

            # Now simulate staging writing pending_update.json during run_inline_updater_script
            def _fake_stage(**_kw):
                sdir = inst / "temp" / "pending_update" / "stage_4.2.6"
                sdir.mkdir(parents=True, exist_ok=True)
                upd = sdir / "updater.py"
                upd.write_text("print('ok')\n", encoding="utf-8")
                us.write_pending_update_manifest(str(inst), {
                    "version": "4.2.6",
                    "updater_script": str(upd),
                    "stage_dir": str(sdir),
                })
                return (True, "")

            with patch.object(us, "run_inline_updater_script", side_effect=_fake_stage):
                dlg._btn_ver_update.click()
                # Allow worker thread to emit queued signal back to GUI thread
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and dlg._lbl_ver_status.text() != dlg.txt("lbl_ver_pending_restart"):
                    self._app.processEvents()
                    time.sleep(0.01)

            self.assertEqual(dlg._lbl_ver_status.text(), dlg.txt("lbl_ver_pending_restart"))
            self.assertEqual(dlg._lbl_ver_status.property("bw_staged_tooltip"), _txt("en", "update_notify_staged_ready"))
            self.assertLess(
                dlg._lbl_ver_status.sizeHint().width(),
                config.S(520),
                "Pending restart label must stay concise inside the 750px Settings window",
            )
            dlg.close()
            dlg.deleteLater()

    def test_p1_4_main_py_reexecs_or_reloads_on_pending_update_applied(self):
        import ast
        main_src = (ROOT / "src" / "main.py").read_text(encoding="utf-8")
        tree = ast.parse(main_src, feature_version=(3, 8))
        self.assertIn("if pending_update.apply_pending_update_if_present(_SRC):", main_src)
        self.assertIn("_BW_POST_UPDATE_REEXEC", main_src)

        # Extract the exact `if pending_update.apply_pending_update_if_present(_SRC):` block and test all 3 paths
        target_node = next(
            n for n in tree.body
            if isinstance(n, ast.If) and "apply_pending_update_if_present" in ast.get_source_segment(main_src, n.test)
        )
        block_code = compile(ast.Module(body=[target_node], type_ignores=[]), "<main_p21_block>", "exec")

        def _exec_block(plat, exe, env, embedded_flag=None):
            ns = {
                "pending_update": MagicMock(apply_pending_update_if_present=MagicMock(return_value=True)),
                "env_guard": MagicMock(find_venv_python=MagicMock(return_value="/venv/bin/python3")),
                "os": MagicMock(
                    environ=dict(env),
                    path=os.path,
                    execve=MagicMock(),
                ),
                "sys": MagicMock(
                    executable=exe,
                    platform=plat,
                    argv=["main.py", "--foo"],
                    modules={"startup": object(), "startup.env_guard": object(), "keep_me": object()},
                    exit=MagicMock(),
                ),
                "importlib": MagicMock(),
                "_SRC": "/inst/src",
                "__file__": "/inst/src/main.py",
            }
            if embedded_flag is not None:
                ns["os"].environ["BADWORDS_EMBEDDED"] = embedded_flag
            fake_sp = MagicMock()
            with patch.dict(sys.modules, {"subprocess": fake_sp}):
                exec(block_code, ns)
            return ns, fake_sp

        # POSIX standalone -> os.execve with _BW_POST_UPDATE_REEXEC=1
        ns_posix, _ = _exec_block("linux", "/venv/bin/python3", {})
        ns_posix["os"].execve.assert_called_once()
        self.assertEqual(ns_posix["os"].execve.call_args.args[2]["_BW_POST_UPDATE_REEXEC"], "1")

        # Windows standalone -> subprocess.Popen + sys.exit(0)
        ns_win, fake_sp_win = _exec_block("win32", "C:\\bw\\venv\\Scripts\\python.exe", {})
        fake_sp_win.Popen.assert_called_once()
        self.assertEqual(fake_sp_win.Popen.call_args.kwargs["env"]["_BW_POST_UPDATE_REEXEC"], "1")
        ns_win["sys"].exit.assert_called_once_with(0)

        # Embedded Resolve -> no execve, invalidates import caches & reloads startup.*
        ns_emb, _ = _exec_block("linux", "/opt/resolve/bin/fuscript", {}, embedded_flag="1")
        ns_emb["os"].execve.assert_not_called()
        ns_emb["importlib"].invalidate_caches.assert_called_once()

    def test_p2_3_stage_update_falls_back_when_archive_updater_lacks_apply_staged(self):
        updater = _load_updater()
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            inst = base / "BadWords"
            inst.mkdir()
            (inst / ".version").write_text("4.2.5\n", encoding="utf-8")

            old_zip = base / "old_release.zip"
            with zipfile.ZipFile(old_zip, "w") as zf:
                zf.writestr("BadWords-4.2.4/src/main.py", "# old main\n")
                zf.writestr("BadWords-4.2.4/setupfiles/updater.py", "# legacy updater without staged flag\n")

            args = MagicMock(version="4.2.4", stage_dir="")
            with patch.object(updater, "_resolve_target_release", return_value=("4.2.4", old_zip.as_uri(), "local")), \
                 patch.object(updater, "download", side_effect=lambda _u, dst: shutil.copy2(old_zip, dst) or True):
                rc = updater._stage_update(str(inst), args)

            self.assertEqual(rc, 0)
            manifest = json.loads((inst / "temp" / "pending_update" / "pending_update.json").read_text(encoding="utf-8"))
            staged_bytes = pathlib.Path(manifest["updater_script"]).read_bytes()
            self.assertIn(b"--apply-staged", staged_bytes)

    def test_p2_4_close_event_resets_relaunch_after_update_on_cancel(self):
        from PySide6.QtWidgets import QDialog
        from gui.controllers.background_lifecycle_controller import BackgroundLifecycleController

        def _make_win(has_unsaved=False, export_ok=False):
            w = MagicMock()
            w._relaunch_after_update = True
            w._settings_dialog = None
            w.has_unsaved_project_changes.return_value = has_unsaved
            w._on_export_project.return_value = export_ok
            w.txt.side_effect = lambda k, default="": default or k
            return w

        # (a) Quit prompt declined
        w_a = _make_win(has_unsaved=False)
        ev_a = MagicMock()
        with patch("gui.controllers.background_lifecycle_controller._resolve_main_window_symbol",
                   return_value=lambda *a, **kw: MagicMock(exec=MagicMock(return_value=QDialog.Rejected))):
            BackgroundLifecycleController(w_a).close_event(ev_a)
        ev_a.ignore.assert_called_once()
        self.assertFalse(w_a._relaunch_after_update)

        # (b) Unsaved changes dialog cancelled (neither Accepted nor Rejected)
        w_b = _make_win(has_unsaved=True)
        ev_b = MagicMock()
        with patch("gui.controllers.background_lifecycle_controller._resolve_main_window_symbol",
                   return_value=lambda *a, **kw: MagicMock(exec=MagicMock(return_value=2))):
            BackgroundLifecycleController(w_b).close_event(ev_b)
        ev_b.ignore.assert_called_once()
        self.assertFalse(w_b._relaunch_after_update)

        # (c) Save & Quit selected but export cancelled/failed
        w_c = _make_win(has_unsaved=True, export_ok=False)
        ev_c = MagicMock()
        with patch("gui.controllers.background_lifecycle_controller._resolve_main_window_symbol",
                   return_value=lambda *a, **kw: MagicMock(exec=MagicMock(return_value=QDialog.Accepted))):
            BackgroundLifecycleController(w_c).close_event(ev_c)
        ev_c.ignore.assert_called_once()
        self.assertFalse(w_c._relaunch_after_update)

        # (d) Settings dialog has unsaved changes and remains visible
        w_d = _make_win(has_unsaved=False)
        s_dlg = MagicMock()
        s_dlg.isVisible.return_value = True
        s_dlg.has_unsaved_changes.return_value = True
        s_dlg.isMinimized.return_value = False
        w_d._settings_dialog = s_dlg
        ev_d = MagicMock()
        BackgroundLifecycleController(w_d).close_event(ev_d)
        ev_d.ignore.assert_called_once()
        self.assertFalse(w_d._relaunch_after_update)

    def test_p2_5_session_temp_cleanup_preserves_aged_pending_update(self):
        from config.runtime_data import SessionTempManager

        with tempfile.TemporaryDirectory() as td:
            temp_dir = pathlib.Path(td) / "temp"
            pending_stage = temp_dir / "pending_update" / "stage_4.2.6"
            pending_stage.mkdir(parents=True)
            manifest = temp_dir / "pending_update" / "pending_update.json"
            payload = pending_stage / "payload.bin"
            stale_other = temp_dir / "stale_other.tmp"

            manifest.write_text('{"version": "4.2.6"}', encoding="utf-8")
            payload.write_bytes(b"STAGED_UPDATE")
            stale_other.write_bytes(b"OLD_TEMP")

            aged_ts = time.time() - (48 * 3600)
            for fp in (manifest, payload, stale_other):
                os.utime(fp, (aged_ts, aged_ts))

            mgr = SessionTempManager(str(temp_dir))
            mgr.cleanup(max_age_seconds=86400, close_session=False)

            self.assertTrue(manifest.is_file(), "pending_update.json must survive 24h temp cleanup")
            self.assertTrue(payload.is_file(), "Staged payload inside temp/pending_update must survive 24h cleanup")
            self.assertFalse(stale_other.exists(), "Unrelated aged temp file must still be cleaned")


if __name__ == "__main__":
    unittest.main()
