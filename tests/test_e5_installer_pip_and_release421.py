#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

import glob
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("BADWORDS_DEV", "1")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)


class TestStageE5InstallerPipLogsAndRelease421(unittest.TestCase):
    def _read_text(self, rel_path: str) -> str:
        full = os.path.join(REPO_ROOT, rel_path)
        with open(full, "r", encoding="utf-8") as f:
            return f.read()

    def test_01_hf19_bootstrap_env_native_error_boxes_and_panic_hook(self):
        linux_sh = self._read_text("setupfiles/linux-setup.sh")
        mac_sh = self._read_text("setupfiles/mac-setup.sh")
        self.assertIn("export BADWORDS_BOOTSTRAP=1", linux_sh)
        self.assertIn("export BADWORDS_BOOTSTRAP=1", mac_sh)

        os_mod_rs = self._read_text("installer/src/os/mod.rs")
        self.assertIn("BADWORDS_BOOTSTRAP", os_mod_rs)
        for tool_name in ("kdialog", "zenity", "xmessage", "osascript"):
            self.assertIn(tool_name, os_mod_rs)

        main_rs = self._read_text("installer/src/main.rs")
        self.assertIn("std::panic::set_hook", main_rs)
        self.assertIn("should_open_interactive_cli_menu", main_rs)
        self.assertIn("Select option [1-5, 0]:", main_rs)

    def test_02_hf20_zh_font_fallback_launch_guide_and_setup_py(self):
        main_rs = self._read_text("installer/src/main.rs")
        i18n_rs = self._read_text("installer/src/i18n.rs")
        setup_py = self._read_text("setupfiles/setup.py")

        self.assertIn("Language::Zh", i18n_rs)
        self.assertIn("Pular (baixar depois)", i18n_rs)
        pt_section = i18n_rs.split("Language::Pt =>")[1].split("Language::Ru =>")[0]
        self.assertNotIn("descargar", pt_section)
        self.assertIn("configure_cjk_fallback_font", main_rs)
        self.assertIn("launch_guide_title", main_rs)
        self.assertIn("How to launch BadWords", setup_py)
        self.assertIn("BadWords Bridge", setup_py)

    def test_03_hf21_updater_uses_python_m_pip_and_engine_dedups_onnxruntime(self):
        updater_py = self._read_text("setupfiles/updater.py")
        self.assertNotIn("venv_pip", updater_py)
        self.assertIn('[venv_py, "-m", "pip"', updater_py)

        engine_rs_parts = [self._read_text("installer/src/engine.rs")]
        for sub_path in sorted(glob.glob(os.path.join(REPO_ROOT, "installer", "src", "engine", "*.rs"))):
            rel = os.path.relpath(sub_path, REPO_ROOT)
            engine_rs_parts.append(self._read_text(rel))
        engine_rs = "\n".join(engine_rs_parts)
        self.assertIn("is_transient_pip_lock_error", engine_rs)
        self.assertIn("create_short_pip_tmp_dir", engine_rs)
        self.assertIn("1500", engine_rs)
        self.assertIn('"TMP"', engine_rs)
        self.assertIn('"TEMP"', engine_rs)
        self.assertIn("skip_pip=true", engine_rs)

        # Verify asr_sync.py with --skip-pip still performs legacy cleanup cleanly without running pip
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            stale_dir = os.path.join(td, "models", "models--Systran--faster-whisper-tiny")
            os.makedirs(stale_dir, exist_ok=True)
            asr_sync = os.path.join(REPO_ROOT, "setupfiles", "asr_sync.py")
            res = subprocess.run(
                [sys.executable, asr_sync, "--install-dir", td, "--tier", "StandardCpu", "--mode", "sync", "--skip-pip"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_04_hf22_setup_cuda_dll_paths_dedup_and_asr_v2_timing_breakdown(self):
        from osdoc import OSDoctor

        with tempfile.TemporaryDirectory() as td:
            cu_bin = os.path.join(td, "venv", "Lib", "site-packages", "nvidia", "cublas", "bin")
            cudnn_bin = os.path.join(td, "venv", "Lib", "site-packages", "nvidia", "cudnn", "bin")
            os.makedirs(cu_bin, exist_ok=True)
            os.makedirs(cudnn_bin, exist_ok=True)

            od = OSDoctor()
            od.is_win = True
            od.install_dir = td
            od.has_nvidia_support = lambda: True

            dup_path = os.pathsep.join([os.path.abspath(cu_bin), os.path.abspath(cudnn_bin), os.path.abspath(cu_bin), "/usr/bin"])
            with patch.dict(os.environ, {"PATH": dup_path}, clear=False):
                discovered = od.setup_cuda_dll_paths()
                parts = os.environ["PATH"].split(os.pathsep)
            self.assertTrue(discovered)
            # Every PATH entry appears at most once
            normed = [os.path.normcase(os.path.normpath(p)) for p in parts]
            self.assertEqual(len(normed), len(set(normed)), f"Duplicate PATH entries found: {parts}")

        asr_src = self._read_text("src/engine/asr_v2_runner.py")
        self.assertIn("load={t_load_s:.1f}s", asr_src)
        self.assertIn("infer={timing_acc['infer']:.1f}s", asr_src)
        self.assertIn("align={timing_acc['align']:.1f}s", asr_src)

    def test_05_release_version_consistency_static_crt_and_clean_ps1(self):
        from config import app_constants

        ver = str(app_constants._DEFAULT_VERSION or "").strip()
        self.assertRegex(ver, r"^\d+\.\d+\.\d+")

        cargo_toml = self._read_text("installer/Cargo.toml")
        self.assertIn(f'version = "{ver}"', cargo_toml)

        rn = json.loads(self._read_text("src/config/release_notes.json"))
        self.assertIsInstance(rn.get("changes"), list)
        self.assertGreaterEqual(len(rn["changes"]), 4)
        for line in rn["changes"]:
            self.assertNotIn("\u2014", line)
            self.assertNotIn("\u2013", line)

        changelog = self._read_text("CHANGELOG.md")
        self.assertIn(f"## [{ver}]", changelog)
        self.assertNotIn("\u2014", changelog.split("## [4.2.0]")[0])
        self.assertNotIn("\u2013", changelog.split("## [4.2.0]")[0])

        # Static CRT invariant on Windows target
        cargo_cfg_path = os.path.join(REPO_ROOT, "installer", ".cargo", "config.toml")
        if os.path.isfile(cargo_cfg_path):
            cargo_cfg = self._read_text("installer/.cargo/config.toml")
            self.assertIn("+crt-static", cargo_cfg)

        # All setupfiles/*.ps1 must be BOM-free pure ASCII
        for ps1 in sorted(glob.glob(os.path.join(REPO_ROOT, "setupfiles", "*.ps1"))):
            with open(ps1, "rb") as f:
                raw = f.read()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM in {ps1}")
            raw.decode("ascii")


if __name__ == "__main__":
    unittest.main()
