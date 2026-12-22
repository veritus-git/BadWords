#!/usr/bin/env python3
#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for GitHub Issue #22:
- CI automated SHA256SUMS.txt generation & GitHub Artifact Attestation in build-installer.yml
- Windows 11 Smart App Control (SAC) detection and safe fallback in setupfiles/windows-setup.ps1
- Smart App Control / --no-native-launcher shortcut & launch handling in setupfiles/setup.py
- Clear Smart App Control vs SmartScreen and checksum documentation across README/guide/website
"""

import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent


def _load_setup_module(name: str = "bw_setup_issue22"):
    path = ROOT / "setupfiles" / "setup.py"
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    # Prevent argparse from picking up unittest CLI flags
    with patch.object(sys, "argv", [str(path)]):
        spec.loader.exec_module(mod)
    return mod


class TestIssue22ChecksumsAndAttestationCI(unittest.TestCase):
    def test_build_installer_workflow_generates_sha256sums_and_attestation(self):
        import yaml

        wf_path = ROOT / ".github" / "workflows" / "build-installer.yml"
        wf_text = wf_path.read_text(encoding="utf-8")
        wf_data = yaml.safe_load(wf_text)

        self.assertIsInstance(wf_data, dict)
        perms = wf_data.get("permissions", {})
        self.assertEqual(perms.get("contents"), "write")
        self.assertEqual(perms.get("id-token"), "write")
        self.assertEqual(perms.get("attestations"), "write")

        jobs = wf_data.get("jobs", {})
        self.assertIn("build", jobs)
        self.assertIn("publish-checksums", jobs)

        pub = jobs["publish-checksums"]
        self.assertIn("build", pub.get("needs", []))
        pub_perms = pub.get("permissions", {})
        self.assertEqual(pub_perms.get("contents"), "write")
        self.assertEqual(pub_perms.get("id-token"), "write")
        self.assertEqual(pub_perms.get("attestations"), "write")

        steps = pub.get("steps", [])
        uses_list = [s.get("uses", "") for s in steps]
        self.assertTrue(any(u.startswith("actions/download-artifact@") for u in uses_list))
        self.assertTrue(any(u.startswith("actions/attest-build-provenance@") for u in uses_list))
        self.assertTrue(any(u.startswith("softprops/action-gh-release@") for u in uses_list))

        self.assertIn("SHA256SUMS.txt", wf_text)
        self.assertIn("sha256sum", wf_text)
        self.assertIn("release-assets/*", wf_text)
        self.assertIn(
            "prerelease: ${{ contains(github.ref_name, '-') || github.event.release.prerelease == true }}",
            wf_text,
        )


class TestIssue22WindowsBootstrapSmartAppControl(unittest.TestCase):
    def test_windows_setup_ps1_pure_ascii_and_sac_detection(self):
        ps_path = ROOT / "setupfiles" / "windows-setup.ps1"
        raw = ps_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "windows-setup.ps1 must not have UTF-8 BOM")
        non_ascii = [(i, b) for i, b in enumerate(raw) if b >= 128]
        self.assertEqual(non_ascii, [], f"windows-setup.ps1 must remain pure ASCII: {non_ascii[:10]}")

        txt = raw.decode("ascii")
        self.assertIn("function Test-SmartAppControlEnabled", txt)
        self.assertIn("VerifiedAndReputablePolicyState", txt)
        self.assertIn(r"HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy", txt)
        self.assertIn("--no-native-launcher", txt)

        # SAC check MUST happen before attempting remote binary download / execution
        sac_call_idx = txt.index("if (Test-SmartAppControlEnabled)")
        dl_idx = txt.index("Downloading BadWords Setup...")
        self.assertLess(
            sac_call_idx,
            dl_idx,
            "Smart App Control check must precede downloading/launching badwords-setup-windows.exe",
        )
        # In safe mode, prefer main's setup.py (with --version <tag> --no-native-launcher)
        self.assertIn('$SetupRefs = @("main")', txt)


class TestIssue22SetupPySmartAppControlSafeMode(unittest.TestCase):
    def setUp(self):
        self.setup_mod = _load_setup_module("bw_setup_issue22_case")

    def test_is_windows_smart_app_control_enabled_registry_states(self):
        mod = self.setup_mod

        class _FakeKey:
            def __init__(self, val):
                self._val = val

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def _make_winreg(ret_val=None, exc=None):
            fake = types.SimpleNamespace(HKEY_LOCAL_MACHINE=0x80000002)

            def _open_key(*args, **kwargs):
                if exc:
                    raise exc
                return _FakeKey(ret_val)

            def _query_val(key, name):
                if name != "VerifiedAndReputablePolicyState":
                    raise FileNotFoundError(name)
                return (key._val, 4)

            fake.OpenKey = _open_key
            fake.QueryValueEx = _query_val
            return fake

        with patch.object(mod.os, "name", "posix"):
            self.assertFalse(mod._is_windows_smart_app_control_enabled())

        with patch.object(mod.os, "name", "nt"):
            with patch.dict(sys.modules, {"winreg": _make_winreg(ret_val=1)}):
                self.assertTrue(mod._is_windows_smart_app_control_enabled())
            with patch.dict(sys.modules, {"winreg": _make_winreg(ret_val=0)}):
                self.assertFalse(mod._is_windows_smart_app_control_enabled())
            with patch.dict(sys.modules, {"winreg": _make_winreg(ret_val=2)}):
                self.assertFalse(mod._is_windows_smart_app_control_enabled())
            with patch.dict(sys.modules, {"winreg": _make_winreg(exc=FileNotFoundError("missing"))}):
                self.assertFalse(mod._is_windows_smart_app_control_enabled())

    def test_should_use_native_windows_launcher_matrix(self):
        mod = self.setup_mod
        with patch.object(mod.os, "name", "nt"), \
             patch.object(mod, "_is_windows_smart_app_control_enabled", return_value=False), \
             patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BADWORDS_NO_NATIVE_LAUNCHER", None)
            mod.ARGS.no_native_launcher = False
            self.assertTrue(mod._should_use_native_windows_launcher())

            mod.ARGS.no_native_launcher = True
            self.assertFalse(mod._should_use_native_windows_launcher())
            mod.ARGS.no_native_launcher = False

        with patch.object(mod.os, "name", "nt"), \
             patch.object(mod, "_is_windows_smart_app_control_enabled", return_value=True):
            mod.ARGS.no_native_launcher = False
            self.assertFalse(mod._should_use_native_windows_launcher())

        with patch.object(mod.os, "name", "nt"), \
             patch.object(mod, "_is_windows_smart_app_control_enabled", return_value=False), \
             patch.dict(os.environ, {"BADWORDS_NO_NATIVE_LAUNCHER": "1"}):
            mod.ARGS.no_native_launcher = False
            self.assertFalse(mod._should_use_native_windows_launcher())

    def test_create_os_shortcuts_uses_signed_pythonw_under_sac(self):
        mod = self.setup_mod
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp) / "BadWords"
            (install_dir / "src").mkdir(parents=True)
            (install_dir / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")
            (install_dir / "assets" / "icons").mkdir(parents=True)
            (install_dir / "assets" / "icons" / "icon_default.ico").write_bytes(b"ICO")
            (install_dir / "setupfiles" / "windows").mkdir(parents=True)
            # Even when an unsigned BadWords.exe candidate exists locally, SAC safe mode must NOT use it
            (install_dir / "setupfiles" / "windows" / "BadWords.exe").write_bytes(b"MZ" + b"\x00" * 12000)

            captured_cmds = []

            def _fake_run(cmd, *args, **kwargs):
                captured_cmds.append(cmd)
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch.object(mod.os, "name", "nt"), \
                 patch.object(mod, "_should_use_native_windows_launcher", return_value=False), \
                 patch.object(mod, "_unblock_tree_windows"), \
                 patch.object(mod, "_sp_hidden_kwargs", return_value={}), \
                 patch.object(mod.subprocess, "run", side_effect=_fake_run), \
                 patch.object(mod, "log_info"):
                mod._create_os_shortcuts(str(install_dir), create_desktop=True, create_menu=True)

            self.assertFalse(
                (install_dir / "BadWords.exe").exists(),
                "SAC safe mode must not copy unsigned BadWords.exe into install_dir",
            )
            self.assertTrue(captured_cmds, "Expected PowerShell shortcut creation call")
            ps_script = " ".join(captured_cmds[0])
            self.assertIn("pythonw.exe", ps_script)
            self.assertIn("main.py", ps_script)
            self.assertIn("icon_default.ico,0", ps_script)
            self.assertNotIn("BadWords.exe", ps_script)

    def test_launch_badwords_skips_or_falls_back_from_unsigned_exe(self):
        mod = self.setup_mod
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp)
            (install_dir / "BadWords.exe").write_bytes(b"MZ")
            (install_dir / "venv" / "Scripts").mkdir(parents=True)
            (install_dir / "venv" / "Scripts" / "pythonw.exe").write_bytes(b"MZ")
            (install_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")

            # Case 1: SAC safe mode skips BadWords.exe completely
            launched = []
            with patch.object(mod.os, "name", "nt"), \
                 patch.object(mod, "_should_use_native_windows_launcher", return_value=False), \
                 patch.object(mod.subprocess, "Popen", side_effect=lambda cmd, **kw: launched.append(cmd)):
                self.assertTrue(mod._launch_badwords(str(install_dir)))

            self.assertEqual(len(launched), 1)
            self.assertTrue(launched[0][0].endswith("pythonw.exe"))
            self.assertTrue(launched[0][1].endswith("main.py"))

            # Case 2: Native mode enabled, but OS blocks BadWords.exe with OSError (e.g. WinError 4551)
            launched2 = []

            def _popen_block_exe(cmd, **kw):
                launched2.append(cmd)
                if cmd[0].endswith("BadWords.exe"):
                    raise OSError(4551, "Application Control policy has blocked this file")
                return object()

            with patch.object(mod.os, "name", "nt"), \
                 patch.object(mod, "_should_use_native_windows_launcher", return_value=True), \
                 patch.object(mod.subprocess, "Popen", side_effect=_popen_block_exe):
                self.assertTrue(mod._launch_badwords(str(install_dir)))

            self.assertEqual(len(launched2), 2)
            self.assertTrue(launched2[0][0].endswith("BadWords.exe"))
            self.assertTrue(launched2[1][0].endswith("pythonw.exe"))

    def test_updater_skips_badwords_exe_download_under_sac(self):
        path = ROOT / "setupfiles" / "updater.py"
        spec = importlib.util.spec_from_file_location("bw_updater_issue22", str(path))
        upd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(upd)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(upd.os, "name", "nt"), \
                 patch.object(upd, "_is_windows_smart_app_control_enabled", return_value=True), \
                 patch.object(upd, "ensure_windows_launcher_exe", side_effect=AssertionError("Must not download BadWords.exe under SAC")):
                upd.refresh_os_launchers_and_shortcuts(tmp, rel_tag="4.2.3")
            self.assertFalse((Path(tmp) / "BadWords.exe").exists())


class TestIssue22DocsAndWebsiteConsistency(unittest.TestCase):
    def test_docs_distinguish_sac_from_smartscreen_and_mention_sha256(self):
        targets = [
            ROOT / "README.md",
            ROOT / "docs" / "guide" / "02-installation.md",
            ROOT / "website" / "download" / "windows" / "index.html",
            ROOT / "website" / "docs" / "index.html",
        ]
        for path in targets:
            txt = path.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", txt, f"Em-dash found in {path}")
            self.assertNotIn("\u2013", txt, f"En-dash found in {path}")
            self.assertIn("Smart App Control", txt, f"Missing Smart App Control guidance in {path}")
            self.assertTrue(
                ("SHA256SUMS.txt" in txt) or ("SHA-256" in txt),
                f"Missing checksum reference in {path}",
            )


if __name__ == "__main__":
    unittest.main()
