#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Regression tests for Session S6B:
- Decision 5A: Beta / Pre-release update channel across app, updater.py, and setup.py
- Decision 5A CI/website protection: sync_website_release.py hard block & workflows
- Decision 5A bootstrap scripts: windows-setup.ps1 pure ASCII/no BOM, prerelease filtering, tag setup.py
- Decision 7A: Intel Mac x86_64 vs Apple Silicon arm64 classification & no arm64 binary download
- Dead remnants cleanup: snap_max / mouse_rmb_mode removed, i18n parity & fr/it sec_sc_timeline
"""

import ast
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _load_module(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestS6BBetaChannelSemverAndFlows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def test_semver_ordering_across_updater_setup_and_thread(self):
        updater = _load_module("bw_updater_s6b", "setupfiles/updater.py")
        setup_cli = _load_module("bw_setup_s6b", "setupfiles/setup.py")
        from gui.dialogs.update_dialog import UpdateCheckThread

        ordered = [
            "4.1.2",
            "4.2.0-alpha",
            "4.2.0-alpha.2",
            "4.2.0-beta",
            "4.2.0-beta.2",
            "4.2.0-rc.1",
            "4.2.0",
        ]
        for label, fn in (
            ("updater.parse_version", updater.parse_version),
            ("setup.parse_version_key", setup_cli.parse_version_key),
            ("UpdateCheckThread._parse_version", UpdateCheckThread._parse_version),
        ):
            keys = [fn(v) for v in ordered]
            self.assertEqual(
                keys,
                sorted(keys),
                f"{label} failed SemVer prerelease ordering: {list(zip(ordered, keys))}",
            )
            # Explicit critical check from S6B spec:
            self.assertLess(fn("4.1.2"), fn("4.2.0-beta"), label)
            self.assertLess(fn("4.2.0-beta"), fn("4.2.0-beta.2"), label)
            self.assertLess(fn("4.2.0-beta.2"), fn("4.2.0"), label)

    def test_updater_tag_tuple_roundtrip(self):
        updater = _load_module("bw_updater_s6b_t", "setupfiles/updater.py")
        self.assertTrue(updater.is_prerelease_tag("v4.2.0-beta"))
        self.assertTrue(updater.is_prerelease_tag("4.2.0-rc.1"))
        self.assertFalse(updater.is_prerelease_tag("v4.1.2"))
        self.assertLess(
            updater.parse_tag_tuple("v4.2.0-beta"),
            updater.parse_tag_tuple("v4.2.0-beta.2"),
        )
        self.assertLess(
            updater.parse_tag_tuple("v4.2.0-beta.2"),
            updater.parse_tag_tuple("v4.2.0"),
        )

    def test_decision_5a_channel_selection_in_update_check_thread(self):
        from gui.dialogs.update_dialog import UpdateCheckThread

        gh_releases_list = [
            {
                "tag_name": "v4.2.0-beta.2",
                "prerelease": True,
                "draft": False,
                "body": "- Beta 2 testing build",
                "html_url": "https://github.com/veritus-git/BadWords/releases/tag/v4.2.0-beta.2",
            },
            {
                "tag_name": "v4.1.3",
                "prerelease": False,
                "draft": False,
                "body": "- Stable hotfix 4.1.3",
                "html_url": "https://github.com/veritus-git/BadWords/releases/tag/v4.1.3",
            },
        ]
        gh_latest_stable = {
            "tag_name": "v4.1.3",
            "prerelease": False,
            "draft": False,
            "body": "- Stable hotfix 4.1.3",
            "html_url": "https://github.com/veritus-git/BadWords/releases/tag/v4.1.3",
        }

        def _mock_fetch(url, timeout=8):
            if url == UpdateCheckThread._GH_RELEASES_API:
                return gh_releases_list
            if url == UpdateCheckThread._GH_API:
                return gh_latest_stable
            raise RuntimeError(f"unexpected URL {url}")

        # 1. Stable user (4.1.2) + toggle OFF -> receives ONLY stable 4.1.3, ignores 4.2.0-beta.2
        UpdateCheckThread._reset_cache_for_tests() if hasattr(UpdateCheckThread, "_reset_cache_for_tests") else None
        with patch.object(UpdateCheckThread, "_checked", False), \
             patch.object(UpdateCheckThread, "_cached_result", None), \
             patch.object(UpdateCheckThread, "_cached_include_beta", None), \
             patch.object(UpdateCheckThread, "_fetch_json", side_effect=_mock_fetch):
            th = UpdateCheckThread("4.1.2", include_beta=False)
            seen = []
            th.update_available.connect(lambda *a: seen.append(a))
            th.run()
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][0], "4.1.3")
            self.assertFalse(th.latest_is_prerelease)

        # 2. Stable user (4.1.2) + toggle ON -> sees 4.2.0-beta.2 with prerelease=True and GitHub body
        with patch.object(UpdateCheckThread, "_checked", False), \
             patch.object(UpdateCheckThread, "_cached_result", None), \
             patch.object(UpdateCheckThread, "_cached_include_beta", None), \
             patch.object(UpdateCheckThread, "_fetch_json", side_effect=_mock_fetch):
            th = UpdateCheckThread("4.1.2", include_beta=True)
            seen = []
            th.update_available.connect(lambda *a: seen.append(a))
            th.run()
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][0], "4.2.0-beta.2")
            self.assertIn("Beta 2 testing build", seen[0][3])
            self.assertTrue(th.latest_is_prerelease)

        # 3. Running beta user (4.2.0-beta) + toggle OFF -> automatically follows beta channel to 4.2.0-beta.2
        with patch.object(UpdateCheckThread, "_checked", False), \
             patch.object(UpdateCheckThread, "_cached_result", None), \
             patch.object(UpdateCheckThread, "_cached_include_beta", None), \
             patch.object(UpdateCheckThread, "_fetch_json", side_effect=_mock_fetch):
            th = UpdateCheckThread("4.2.0-beta", include_beta=False)
            seen = []
            th.update_available.connect(lambda *a: seen.append(a))
            th.run()
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][0], "4.2.0-beta.2")
            self.assertTrue(th.latest_is_prerelease)

        # 4. Running beta user (4.2.0-beta.2) when final 4.2.0 ships -> sees 4.2.0 stable even with toggle OFF
        with patch.object(UpdateCheckThread, "_checked", False), \
             patch.object(UpdateCheckThread, "_cached_result", None), \
             patch.object(UpdateCheckThread, "_cached_include_beta", None), \
             patch.object(UpdateCheckThread, "_fetch_json", return_value=[
                 {"tag_name": "v4.2.0", "prerelease": False, "draft": False, "body": "- Final 4.2.0 release", "html_url": "https://github.com/veritus-git/BadWords/releases/tag/v4.2.0"},
                 {"tag_name": "v4.2.0-beta.2", "prerelease": True, "draft": False, "body": "- Beta 2", "html_url": ""},
             ]):
            th = UpdateCheckThread("4.2.0-beta.2", include_beta=False)
            seen = []
            th.update_available.connect(lambda *a: seen.append(a))
            th.run()
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][0], "4.2.0")
            self.assertFalse(th.latest_is_prerelease)

    def test_remote_release_notes_priority_and_notify_dialog_state(self):
        from gui.dialogs.update_dialog import load_curated_release_notes, UpdateNotifyDialog

        # Remote release notes must take strict priority over local release_notes.json
        notes = load_curated_release_notes(
            "- Brand new remote S6B fix",
            target_version="4.2.0-beta.2",
            current_version="4.1.2",
        )
        self.assertEqual(notes, "- Brand new remote S6B fix")

        # When remote body is empty and target != current, never return stale local notes
        empty_for_newer = load_curated_release_notes(
            "",
            target_version="4.2.1",
            current_version="4.1.2",
        )
        self.assertEqual(empty_for_newer, "")

        # Real UpdateNotifyDialog instantiation (BETA variant)
        dlg = UpdateNotifyDialog(
            parent=None,
            lang="en",
            current_ver="4.1.2",
            latest_ver="4.2.0-beta.2",
            gh_url="https://github.com/veritus-git/BadWords/releases/tag/v4.2.0-beta.2",
            gl_url="https://gitlab.com/badwords/BadWords/-/releases",
            is_win=False,
            is_mac=False,
            install_dir=str(ROOT),
            release_notes="- Beta 2 improvements",
            is_prerelease=True,
        )
        try:
            self.assertEqual(dlg._current_ver, "4.1.2")
            self.assertEqual(dlg._latest_ver, "4.2.0-beta.2")
            self.assertTrue(dlg._is_prerelease)
            self.assertEqual(dlg._release_notes, "- Beta 2 improvements")
            self.assertTrue(hasattr(dlg, "_btn_gh_notes"))
            dlg.show()
            self._app.processEvents()
        finally:
            dlg.close()
            dlg.deleteLater()
            self._app.processEvents()

    def test_all_three_update_paths_forward_target_version_to_updater(self):
        # Single unified update service forwards --version and --stage-only
        svc_src = (ROOT / "src/engine/updater_service.py").read_text(encoding="utf-8")
        ast.parse(svc_src, filename="src/engine/updater_service.py")
        self.assertTrue("'--version'" in svc_src or '"--version"' in svc_src)
        self.assertTrue("'--stage-only'" in svc_src or '"--stage-only"' in svc_src)

        # All 3 entrypoints delegate to run_inline_updater_script with target_ver=
        for rel_path in (
            "src/gui/dialogs/update_dialog.py",
            "src/gui/controllers/background_lifecycle_controller.py",
            "src/gui/dialogs/settings_tabs/general_tab.py",
        ):
            src = (ROOT / rel_path).read_text(encoding="utf-8")
            ast.parse(src, filename=rel_path)
            self.assertIn("run_inline_updater_script(", src, f"Missing delegation in {rel_path}")
            self.assertIn("target_ver=", src, f"Missing target_ver= forwarding in {rel_path}")

        mw_src = (ROOT / "src/gui/main_window.py").read_text(encoding="utf-8")
        ast.parse(mw_src, filename="src/gui/main_window.py")
        self.assertIn("do_silent_auto_update(", mw_src)


class TestS6BCiWebsiteProtectionAndBootstraps(unittest.TestCase):
    def test_sync_website_release_hard_blocks_prereleases(self):
        sync_mod = _load_module("bw_sync_website_s6b", "scripts/sync_website_release.py")
        self.assertTrue(sync_mod.is_prerelease_version("4.2.0-beta"))
        self.assertTrue(sync_mod.is_prerelease_version("v4.2.0-rc.1"))
        self.assertTrue(sync_mod.is_prerelease_version("4.2.0-alpha"))
        self.assertFalse(sync_mod.is_prerelease_version("4.1.2"))

        with self.assertRaises(ValueError):
            sync_mod.sync_all("4.2.0-beta", "2026-12-02", fetch_sizes=False, bump_cache=False)

        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "sync_website_release.py"), "--version", "4.2.0-beta", "--date", "2026-12-02", "--no-fetch-sizes", "--no-bump-cache"],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
        )
        self.assertEqual(proc.returncode, 2)

    def test_github_workflows_prerelease_and_concurrency_guards(self):
        build_wf = (ROOT / ".github/workflows/build-installer.yml").read_text(encoding="utf-8")
        self.assertIn("concurrency:", build_wf)
        self.assertNotIn("types: [published, created]", build_wf)
        self.assertIn("types: [published]", build_wf)
        self.assertIn("prerelease: ${{ contains(github.ref_name, '-') || github.event.release.prerelease == true }}", build_wf)

        sync_wf = (ROOT / ".github/workflows/sync-website.yml").read_text(encoding="utf-8")
        self.assertIn("concurrency:", sync_wf)
        self.assertIn("github.event.release.prerelease != true", sync_wf)
        self.assertIn("!contains(github.event.release.tag_name, '-')", sync_wf)

        inst_test_wf = (ROOT / ".github/workflows/installer_test.yml").read_text(encoding="utf-8")
        self.assertIn("concurrency:", inst_test_wf)
        self.assertIn("libegl1", inst_test_wf)
        self.assertIn("libgl1", inst_test_wf)
        self.assertIn("PySide6.QtCore, PySide6.QtWidgets", inst_test_wf)

    def test_bootstrap_scripts_ascii_prerelease_filter_and_syntax(self):
        win_bytes = (ROOT / "setupfiles/windows-setup.ps1").read_bytes()
        self.assertFalse(win_bytes.startswith(b"\xef\xbb\xbf"), "windows-setup.ps1 must NOT have UTF-8 BOM")
        non_ascii = [(i, b) for i, b in enumerate(win_bytes) if b >= 128]
        self.assertEqual(non_ascii, [], f"windows-setup.ps1 must be pure ASCII, found bytes: {non_ascii[:10]}")
        win_txt = win_bytes.decode("ascii")
        self.assertIn("prerelease", win_txt)
        self.assertIn("/$ref/setupfiles/setup.py", win_txt)
        self.assertIn("--version", win_txt)

        bash_bin = "bash"
        if sys.platform == "win32":
            import shutil
            cands = [
                shutil.which("bash"),
                r"C:\Program Files\Git\bin\bash.exe",
                r"C:\Program Files\Git\usr\bin\bash.exe",
            ]
            bash_bin = next(
                (c for c in cands if c and os.path.isfile(c) and "system32\\bash.exe" not in c.lower()),
                None,
            )

        for sh_rel in ("setupfiles/linux-setup.sh", "setupfiles/mac-setup.sh"):
            sh_path = ROOT / sh_rel
            sh_txt = sh_path.read_text(encoding="utf-8")
            self.assertIn("prerelease", sh_txt, f"Missing prerelease filter in {sh_rel}")
            self.assertIn("/setupfiles/setup.py", sh_txt)
            self.assertIn("--version", sh_txt)
            if bash_bin:
                target_arg = sh_rel if sys.platform == "win32" else str(sh_path)
                res = subprocess.run([bash_bin, "-n", target_arg], cwd=str(ROOT), capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"bash -n failed for {sh_rel}: {res.stderr}")


class TestS6BIntelMacAndDeadRemnantsCleanup(unittest.TestCase):
    def test_intel_mac_x86_64_detection_and_no_arm64_binary_download(self):
        setup_cli = _load_module("bw_setup_mac_s6b", "setupfiles/setup.py")
        updater = _load_module("bw_updater_mac_s6b", "setupfiles/updater.py")
        from startup import self_heal
        from engine.transcription import TranscriptionMixin

        # setup.py
        self.assertFalse(setup_cli._is_apple_silicon_host(sys_plat="darwin", machine="x86_64", check_rosetta=False))
        self.assertTrue(setup_cli._is_apple_silicon_host(sys_plat="darwin", machine="arm64", check_rosetta=False))
        self.assertFalse(setup_cli._is_apple_silicon_host(sys_plat="linux", machine="aarch64", check_rosetta=False))
        with patch.object(setup_cli, "_is_apple_silicon_host", return_value=False), \
             patch.object(setup_cli, "download", side_effect=AssertionError("Must NOT download arm64 whisper-server on Intel Mac")):
            self.assertFalse(setup_cli._ensure_wcpp_binary("/tmp/bw_nonexistent_bin", False, "darwin"))

        # updater.py
        self.assertFalse(updater.is_apple_silicon_host(sys_plat="darwin", machine="x86_64", check_rosetta=False))
        self.assertTrue(updater.is_apple_silicon_host(sys_plat="darwin", machine="arm64", check_rosetta=False))

        # self_heal.py
        self_heal_ast = ast.parse((ROOT / "src/startup/self_heal.py").read_text(encoding="utf-8"))
        self.assertIsNotNone(self_heal_ast)
        with patch.object(sys, "platform", "darwin"), \
             patch("platform.machine", return_value="x86_64"), \
             patch.object(self_heal.subprocess, "run", side_effect=OSError("sysctl stub")), \
             patch.object(self_heal.urllib.request, "urlopen", side_effect=AssertionError("Must NOT fetch arm64 whisper-server on Intel Mac")):
            self.assertFalse(self_heal._is_apple_silicon())
            self.assertFalse(self_heal.ensure_whisper_server_binary(str(SRC_DIR)))

        # transcription.py: Intel Mac x86_64 never tries to run MLX; Apple Silicon arm64 does if importable
        import types
        import tempfile

        class _DummyTx(TranscriptionMixin):
            def __init__(self, libs_dir):
                self.os_doc = types.SimpleNamespace(is_mac=True)
                self.libs_dir = libs_dir

        with tempfile.TemporaryDirectory() as tmp_libs:
            os.makedirs(os.path.join(tmp_libs, "mlx"), exist_ok=True)
            os.makedirs(os.path.join(tmp_libs, "mlx_whisper"), exist_ok=True)
            tx = _DummyTx(tmp_libs)
            with patch("platform.machine", return_value="x86_64"):
                self.assertFalse(tx.mlx_available())

            with patch("platform.machine", return_value="arm64"):
                self.assertTrue(tx.mlx_available())

    def test_dead_remnants_removed_and_i18n_complete(self):
        from config.settings_defaults import DEFAULT_SETTINGS

        self.assertIn("update_include_beta", DEFAULT_SETTINGS)
        self.assertIs(DEFAULT_SETTINGS["update_include_beta"], False)
        self.assertNotIn("snap_max", DEFAULT_SETTINGS)
        self.assertNotIn("mouse_rmb_mode", DEFAULT_SETTINGS)

        # audio_engine uses helper rather than hardcoded 'medium' fallback
        audio_txt = (ROOT / "src/engine/audio_engine.py").read_text(encoding="utf-8")
        self.assertNotIn("prefs.get('model', 'medium')", audio_txt)
        self.assertNotIn('prefs.get("model", "medium")', audio_txt)

        en_keys = set(json.loads((ROOT / "src/i18n/en.json").read_text(encoding="utf-8")).keys())
        self.assertNotIn("lbl_mouse_rmb_mode", en_keys)
        self.assertNotIn("tt_mouse_rmb_mode", en_keys)
        for req_k in (
            "lbl_update_include_beta",
            "tt_update_include_beta",
            "update_notify_beta_sub",
            "update_beta_warning",
            "update_view_release_notes_gh",
        ):
            self.assertIn(req_k, en_keys)

        fr_data = json.loads((ROOT / "src/i18n/fr.json").read_text(encoding="utf-8"))
        it_data = json.loads((ROOT / "src/i18n/it.json").read_text(encoding="utf-8"))
        self.assertEqual(fr_data["sec_sc_timeline"], "Chronologie (DaVinci Resolve)")
        self.assertEqual(it_data["sec_sc_timeline"], "Linea temporale (DaVinci Resolve)")


if __name__ == "__main__":
    unittest.main()
