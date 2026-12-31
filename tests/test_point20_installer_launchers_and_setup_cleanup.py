#!/usr/bin/env python3
# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""Fast regression tests for Roadmap Point 20:
- Modularized Rust installer engine (engine.rs < 1600 lines + 6 submodules)
- Dead setupfiles/pe_patcher.py removal and zero dangling references
- Hardened native C launchers (Windows, Linux, macOS)
- Bootstrap scripts (Windows pure ASCII/no BOM, Linux ARM64 guard, macOS quarantine strip)
- setupfiles/setup.py safety guards, wrapper/shortcut cleanup, and macOS CLT check
- CI workflows (true macOS Universal2 lipo build, cargo test gate)
"""

import glob
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_SUBMODULES = (
    "safety.rs",
    "hardware.rs",
    "deploy.rs",
    "media_tools.rs",
    "python_env.rs",
    "resolve.rs",
)


def _load_setup_module(name: str = "bw_setup_point20"):
    path = REPO_ROOT / "setupfiles" / "setup.py"
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    with patch.object(sys, "argv", [str(path)]):
        spec.loader.exec_module(mod)
    return mod


class TestPoint20RustEngineModularization(unittest.TestCase):
    def test_engine_rs_slimmed_and_submodules_present(self):
        engine_root = REPO_ROOT / "installer" / "src" / "engine.rs"
        self.assertTrue(engine_root.is_file())
        root_text = engine_root.read_text(encoding="utf-8")
        root_lines = root_text.splitlines()
        self.assertLess(
            len(root_lines),
            1600,
            f"installer/src/engine.rs should be < 1600 lines, got {len(root_lines)}",
        )
        self.assertNotIn("\u2014", root_text)
        self.assertNotIn("\u2013", root_text)

        engine_dir = REPO_ROOT / "installer" / "src" / "engine"
        self.assertTrue(engine_dir.is_dir())
        for sub in EXPECTED_SUBMODULES:
            p = engine_dir / sub
            self.assertTrue(p.is_file(), f"Missing submodule: {p}")
            txt = p.read_text(encoding="utf-8")
            lines = txt.splitlines()
            self.assertGreaterEqual(len(lines), 2)
            self.assertIn("Copyright (c) 2026 Szymon Wolarz", lines[0])
            self.assertIn("MIT License", lines[1])
            self.assertNotIn("\u2014", txt, f"Em-dash found in {sub}")
            self.assertNotIn("\u2013", txt, f"En-dash found in {sub}")

        # Verify include_str! targets in resolve.rs exist
        resolve_txt = (engine_dir / "resolve.rs").read_text(encoding="utf-8")
        self.assertIn('include_str!("../../../setupfiles/resolve_wrapper_template.py")', resolve_txt)
        self.assertIn('include_str!("../../../setupfiles/BadWords Bridge.lua")', resolve_txt)
        self.assertTrue((REPO_ROOT / "setupfiles" / "resolve_wrapper_template.py").is_file())
        self.assertTrue((REPO_ROOT / "setupfiles" / "BadWords Bridge.lua").is_file())
        self.assertIn("fraunhofer_aac.dll", resolve_txt)
        self.assertIn("get_file_version_quad", resolve_txt)

    def test_point20_safety_and_os_invariants_in_rust(self):
        safety_txt = (REPO_ROOT / "installer" / "src" / "engine" / "safety.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn is_same_or_nested_dir", safety_txt)
        engine_txt = (REPO_ROOT / "installer" / "src" / "engine.rs").read_text(encoding="utf-8")
        self.assertIn("is_same_or_nested_dir(&from_dir, &to_dir)", engine_txt)
        self.assertIn("is_git_repo_dir(&from_dir)", engine_txt)
        self.assertIn("is_git_repo_dir(&target_dir)", engine_txt)

        media_txt = (REPO_ROOT / "installer" / "src" / "engine" / "media_tools.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn linux_ffmpeg_urls_for_arch", media_txt)
        self.assertIn("linuxarm64-gpl.tar.xz", media_txt)

        win_os = (REPO_ROOT / "installer" / "src" / "os" / "windows.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn is_smart_app_control_enabled", win_os)
        self.assertIn("pub fn should_use_native_windows_launcher_from_flags", win_os)
        self.assertIn("known_folder_path(CSIDL_DESKTOPDIRECTORY)", win_os)
        self.assertIn("known_folder_path(CSIDL_PROGRAMS)", win_os)

        linux_os = (REPO_ROOT / "installer" / "src" / "os" / "linux.rs").read_text(encoding="utf-8")
        self.assertIn("badwords_linux_launcher_{}.c", linux_os)

        macos_os = (REPO_ROOT / "installer" / "src" / "os" / "macos.rs").read_text(encoding="utf-8")
        self.assertIn("xcode-select", macos_os)
        self.assertNotIn("-fobjc-arc", macos_os)
        self.assertIn("badwords_macos_launcher_{}.c", macos_os)
        self.assertIn("com.apple.quarantine", macos_os)


class TestPoint20DeadCodeAndNativeLaunchers(unittest.TestCase):
    def test_pe_patcher_deleted_with_zero_references(self):
        self.assertFalse((REPO_ROOT / "setupfiles" / "pe_patcher.py").exists())
        for folder in ("src", "setupfiles", "installer"):
            base = REPO_ROOT / folder
            for root, dirs, files in os.walk(base):
                dirs[:] = [d for d in dirs if d not in ("__pycache__", "target")]
                for fname in files:
                    if not fname.endswith((".py", ".rs", ".c", ".sh", ".ps1", ".toml", ".lua")):
                        continue
                    fp = Path(root) / fname
                    text = fp.read_text(encoding="utf-8", errors="ignore")
                    self.assertNotIn("pe_patcher", text, f"Stale reference to pe_patcher in {fp}")

    def test_native_c_launchers_hardened(self):
        win_c = (REPO_ROOT / "setupfiles" / "windows" / "launcher.c").read_text(encoding="utf-8")
        self.assertGreaterEqual(win_c.count("t_dur < 15000"), 2)
        self.assertGreaterEqual(win_c.count("cur_len + 4 < MAX_ENV_LEN"), 2)
        self.assertNotIn("\u2014", win_c)
        self.assertNotIn("\u2013", win_c)

        linux_c = (REPO_ROOT / "setupfiles" / "linux" / "launcher.c").read_text(encoding="utf-8")
        self.assertIn("/usr/lib/aarch64-linux-gnu", linux_c)
        self.assertIn("XDG_DATA_HOME", linux_c)
        self.assertIn(".local/share/BadWords", linux_c)
        self.assertNotIn("\u2014", linux_c)
        self.assertNotIn("\u2013", linux_c)

        mac_c = (REPO_ROOT / "setupfiles" / "macos" / "launcher.c").read_text(encoding="utf-8")
        self.assertIn("Library/Application Support/BadWords", mac_c)
        self.assertNotIn('strstr(base_prefix, "/bin")', mac_c)
        self.assertIn('strcmp(base_prefix + bl - 4, "/bin") == 0', mac_c)
        self.assertNotIn("\u2014", mac_c)
        self.assertNotIn("\u2013", mac_c)

    def test_bootstrap_scripts(self):
        ps1_path = REPO_ROOT / "setupfiles" / "windows-setup.ps1"
        raw = ps1_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "windows-setup.ps1 must be BOM-free")
        raw.decode("ascii")

        linux_sh = (REPO_ROOT / "setupfiles" / "linux-setup.sh").read_text(encoding="utf-8")
        arch_idx = linux_sh.index('if [ "$ARCH" != "x86_64" ]; then')
        dl_idx = linux_sh.index("Downloading BadWords Setup for Linux...")
        self.assertLess(arch_idx, dl_idx)

        mac_sh = (REPO_ROOT / "setupfiles" / "mac-setup.sh").read_text(encoding="utf-8")
        self.assertIn("xattr -d com.apple.quarantine", mac_sh)
        self.assertIn("invoke_python_fallback", mac_sh)


class TestPoint20SetupPyParityAndSafety(unittest.TestCase):
    def setUp(self):
        self.mod = _load_setup_module("bw_setup_point20_case")

    def test_do_uninstall_removes_all_wrappers_and_blocks_unsafe_or_git(self):
        mod = self.mod
        with tempfile.TemporaryDirectory() as td:
            scripts_dir = os.path.join(td, "ResolveScripts")
            util_dir = os.path.join(scripts_dir, "Utility")
            os.makedirs(util_dir)
            for wf in ("BadWords Bridge.lua", "BadWords.lua", "BadWords.py", "Badwords.py"):
                with open(os.path.join(util_dir, wf), "w", encoding="utf-8") as f:
                    f.write("# stub\n")

            # Fake git repo must NEVER be deleted
            git_repo = os.path.join(td, "FakeRepo")
            os.makedirs(os.path.join(git_repo, ".git"))
            keep_file = os.path.join(git_repo, "main.py")
            with open(keep_file, "w", encoding="utf-8") as f:
                f.write("# keep\n")

            with patch.object(mod, "_remove_os_shortcuts"), patch.object(mod, "log_step"), \
                 patch.object(mod, "log_ok"), patch.object(mod, "log_warn"):
                errs = mod._do_uninstall([util_dir], [os.sep, git_repo])

            for wf in ("BadWords Bridge.lua", "BadWords.lua", "BadWords.py", "Badwords.py"):
                self.assertFalse(os.path.exists(os.path.join(util_dir, wf)), f"{wf} should be removed")
            self.assertTrue(os.path.isfile(keep_file), "Git repo file must remain intact")
            self.assertTrue(any("protected" in e.lower() for e in errs))
            self.assertTrue(any("git" in e.lower() for e in errs))

    def test_remove_os_shortcuts_macos_and_linux(self):
        mod = self.mod
        with tempfile.TemporaryDirectory() as fake_home:
            # Linux cleanup test
            apps = os.path.join(fake_home, ".local", "share", "applications")
            lbin = os.path.join(fake_home, ".local", "bin")
            dt_pl = os.path.join(fake_home, "Pulpit")
            os.makedirs(apps)
            os.makedirs(lbin)
            os.makedirs(dt_pl)
            linux_targets = [
                os.path.join(apps, "badwords.desktop"),
                os.path.join(apps, "badwords-uninstall.desktop"),
                os.path.join(lbin, "badwords"),
                os.path.join(dt_pl, "BadWords.desktop"),
                os.path.join(dt_pl, "badwords.desktop"),
            ]
            for p in linux_targets:
                with open(p, "w", encoding="utf-8") as f:
                    f.write("x")

            with patch.object(mod.os, "name", "posix"), \
                 patch.object(mod.sys, "platform", "linux"), \
                 patch.object(mod.os.path, "expanduser", return_value=fake_home), \
                 patch.object(mod.shutil, "which", return_value=None):
                mod._remove_os_shortcuts()

            for p in linux_targets:
                self.assertFalse(os.path.exists(p), f"Linux shortcut should be removed: {p}")

            # macOS cleanup test
            mac_app = os.path.join(fake_home, "Applications", "BadWords.app")
            mac_dt_app = os.path.join(fake_home, "Desktop", "BadWords.app")
            mac_dt_file = os.path.join(fake_home, "Desktop", "BadWords")
            os.makedirs(mac_app)
            os.makedirs(os.path.dirname(mac_dt_app), exist_ok=True)
            with open(mac_dt_file, "w", encoding="utf-8") as f:
                f.write("x")
            os.symlink(mac_app, mac_dt_app)

            with patch.object(mod.os, "name", "posix"), \
                 patch.object(mod.sys, "platform", "darwin"), \
                 patch.object(mod.os.path, "expanduser", return_value=fake_home):
                mod._remove_os_shortcuts()

            self.assertFalse(os.path.exists(mac_app))
            self.assertFalse(os.path.lexists(mac_dt_app))
            self.assertFalse(os.path.exists(mac_dt_file))

    def test_create_os_shortcuts_macos_flat_main_py_and_clt_check(self):
        mod = self.mod
        with tempfile.TemporaryDirectory() as td:
            fake_home = os.path.join(td, "home")
            install_dir = os.path.join(td, "BadWords")
            os.makedirs(fake_home)
            os.makedirs(os.path.join(install_dir, "venv", "bin"))
            flat_main = os.path.join(install_dir, "main.py")
            with open(flat_main, "w", encoding="utf-8") as f:
                f.write("print('ok')\n")
            with open(os.path.join(install_dir, "venv", "bin", "python3"), "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")

            calls = []

            def fake_run(cmd, *args, **kwargs):
                calls.append(list(cmd))
                res = MagicMock()
                # Simulate macOS without Xcode Command Line Tools
                res.returncode = 1 if cmd and cmd[0] == "xcode-select" else 0
                return res

            with patch.object(mod.os, "name", "posix"), \
                 patch.object(mod.sys, "platform", "darwin"), \
                 patch.object(mod.os.path, "expanduser", return_value=fake_home), \
                 patch.object(mod.subprocess, "run", side_effect=fake_run):
                mod._create_os_shortcuts(install_dir, create_desktop=False, create_menu=True)

            cfg_path = os.path.join(fake_home, "Applications", "BadWords.app", "Contents", "Resources", "BadWords.cfg")
            self.assertTrue(os.path.isfile(cfg_path))
            cfg_txt = Path(cfg_path).read_text(encoding="utf-8")
            self.assertIn(f"MAIN_PY={flat_main}", cfg_txt)
            self.assertNotIn(os.path.join(install_dir, "src", "main.py"), cfg_txt)
            # Must check xcode-select -p and NOT invoke clang when CLT missing
            self.assertTrue(any(c[:2] == ["xcode-select", "-p"] for c in calls))
            self.assertFalse(any(c and os.path.basename(c[0]) in ("clang", "cc", "gcc") for c in calls))
            self.assertTrue(any(c[:3] == ["xattr", "-dr", "com.apple.quarantine"] for c in calls))


class TestPoint20CiWorkflows(unittest.TestCase):
    def test_build_installer_true_universal2_and_cargo_test_gate(self):
        build_wf = (REPO_ROOT / ".github" / "workflows" / "build-installer.yml").read_text(encoding="utf-8")
        self.assertIn("aarch64-apple-darwin,x86_64-apple-darwin", build_wf)
        self.assertIn("cargo build --release --target aarch64-apple-darwin", build_wf)
        self.assertIn("cargo build --release --target x86_64-apple-darwin", build_wf)
        self.assertIn("lipo -create", build_wf)
        self.assertIn("lipo -info", build_wf)
        self.assertIn("grep -q arm64", build_wf)
        self.assertIn("grep -q x86_64", build_wf)
        self.assertIn("+crt-static", build_wf)
        self.assertIn("SHA256SUMS.txt", build_wf)

        test_wf = (REPO_ROOT / ".github" / "workflows" / "installer_test.yml").read_text(encoding="utf-8")
        self.assertIn("cargo test --manifest-path installer/Cargo.toml", test_wf)
        test_idx = test_wf.index("cargo test --manifest-path installer/Cargo.toml")
        compile_idx = test_wf.index("Compile BadWords Installer")
        self.assertLess(test_idx, compile_idx)


if __name__ == "__main__":
    unittest.main()
