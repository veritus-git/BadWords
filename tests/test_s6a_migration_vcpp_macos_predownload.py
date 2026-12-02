#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Session S6A regression tests:
  - Consistent NVIDIA >= 525 & cublas/cudnn checks across setup, updater, self_heal, osdoc
  - Windows VC++ >= 14.40.33810.0 check (#011)
  - macOS < 14.4 PySide6<6.10 pin & symbol-mismatch auto-downgrade (#014)
  - setup.py whitelist safety, extracted repo_root preference, zero import-time pip rich
  - Decision 2A obsolete artifact/model cleanup per hardware tier & prev_version
  - Decision 3A + 1A model pre-download atomic .part, low disk space & offline soft warnings
  - self_heal SSL certifi context, progress dialog helper, no restart loop on failure
  - Settings AI Engine tab local model status check (zero subprocesses) + 11-lang i18n parity
"""

import glob
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
SETUPFILES_DIR = os.path.join(ROOT_DIR, "setupfiles")

for p in (SRC_DIR, SETUPFILES_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

import asr_sync
import config
from startup import env_guard, self_heal


class TestS6AMigrationVcppMacosPredownload(unittest.TestCase):
    def test_01_setup_py_no_rich_install_on_import_and_extract_pref(self):
        with patch("subprocess.check_call") as m_cc, patch("subprocess.run") as m_run:
            if "setup" in sys.modules:
                del sys.modules["setup"]
            setup_mod = importlib.import_module("setup")
            m_cc.assert_not_called()
            m_run.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = os.path.join(tmp, "repo")
            ext_dir = os.path.join(tmp, "extracted")
            os.makedirs(os.path.join(repo_dir, "setupfiles"), exist_ok=True)
            os.makedirs(os.path.join(ext_dir, "setupfiles"), exist_ok=True)
            chosen_remote = setup_mod.resolve_setup_files_source(repo_dir, ext_dir)
            self.assertEqual(chosen_remote, ext_dir)
            chosen_local = setup_mod.resolve_setup_files_source(repo_dir, None)
            self.assertEqual(chosen_local, repo_dir)

    def test_02_setup_py_whitelist_preserves_launchers_temp_saves_configs(self):
        import setup as setup_mod

        with tempfile.TemporaryDirectory() as tmp:
            inst = os.path.join(tmp, "BadWords")
            for sub in ("gui", "api", "models", "saves", "temp", "venv", "user_clips"):
                os.makedirs(os.path.join(inst, sub), exist_ok=True)

            # Whitelisted obsolete code to clean
            for rel in (
                "main.py",
                "osdoc.py",
                ".version",
                os.path.join("gui", "old_win.py"),
                os.path.join("api", "old_api.py"),
            ):
                with open(os.path.join(inst, rel), "w", encoding="utf-8") as f:
                    f.write("# old\n")

            # Protected files & folders that MUST survive
            protected = [
                "BadWords.exe",
                "BadWords",
                "uninstall.exe",
                "badwords-installer",
                "settings.json",
                "user.json",
                os.path.join("temp", "audio_work.wav"),
                os.path.join("saves", "session.bws"),
                os.path.join("models", "ggml-large-v3.bin"),
                os.path.join("venv", "pyvenv.cfg"),
                os.path.join("user_clips", "interview.mp4"),
            ]
            for rel in protected:
                with open(os.path.join(inst, rel), "w", encoding="utf-8") as f:
                    f.write("keep")

            res = setup_mod.clean_badwords_code_whitelist(inst, allow_git_for_test=True)
            self.assertTrue(res["cleaned"])
            self.assertGreaterEqual(len(res["removed"]), 4)

            self.assertFalse(os.path.exists(os.path.join(inst, "gui")))
            self.assertFalse(os.path.exists(os.path.join(inst, "api")))
            self.assertFalse(os.path.exists(os.path.join(inst, "main.py")))
            self.assertFalse(os.path.exists(os.path.join(inst, ".version")))

            for rel in protected:
                self.assertTrue(os.path.exists(os.path.join(inst, rel)), f"Protected path removed: {rel}")

            with open(os.path.join(SETUPFILES_DIR, "setup.py"), "r", encoding="utf-8") as sf:
                setup_src = sf.read()
            self.assertIn("clean_badwords_code_whitelist(", setup_src)

    def test_03_asr_sync_decision_2a_cleanup_rules(self):
        def _seed_cache(base):
            m = os.path.join(base, "models")
            for d in (
                "models--Systran--faster-whisper-large-v3",
                "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo",
                "whisper_cpp",
            ):
                os.makedirs(os.path.join(m, d), exist_ok=True)
                with open(os.path.join(m, d, "dummy"), "w", encoding="utf-8") as f:
                    f.write("1")
            with open(os.path.join(m, "whisper_cpp", "ggml-large-v3-q5_0.bin"), "wb") as f:
                f.write(b"q5")

        # 1. AppleSilicon: removes faster-whisper/mobius caches + whisper_cpp
        with tempfile.TemporaryDirectory() as tmp:
            _seed_cache(tmp)
            asr_sync.cleanup_obsolete_asr_artifacts(
                tmp, "AppleSilicon", prev_version="4.1.2", allow_git_for_test=True
            )
            self.assertFalse(os.path.exists(os.path.join(tmp, "models", "models--Systran--faster-whisper-large-v3")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "models", "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "models", "whisper_cpp")))

        # 2. VulkanGpu upgrade < 4.2.0 -> 4.2.0: cleans orphaned fw caches & q5_0 once
        with tempfile.TemporaryDirectory() as tmp:
            _seed_cache(tmp)
            asr_sync.cleanup_obsolete_asr_artifacts(
                tmp, "VulkanGpu", prev_version="4.1.2", allow_git_for_test=True, fw_verified=False
            )
            self.assertFalse(os.path.exists(os.path.join(tmp, "models", "models--Systran--faster-whisper-large-v3")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "models", "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "models", "whisper_cpp", "ggml-large-v3-q5_0.bin")))

        # 3. VulkanGpu 4.2.0 -> 4.2.1 (regular 4.2.x update): PRESERVES fallback faster-whisper cache!
        with tempfile.TemporaryDirectory() as tmp:
            _seed_cache(tmp)
            asr_sync.cleanup_obsolete_asr_artifacts(
                tmp, "VulkanGpu", prev_version="4.2.0", allow_git_for_test=True, fw_verified=True
            )
            self.assertTrue(os.path.exists(os.path.join(tmp, "models", "models--Systran--faster-whisper-large-v3")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "models", "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo")))

        # 4. StandardCpu: NEVER wipes faster-whisper caches even from < 4.2.0!
        with tempfile.TemporaryDirectory() as tmp:
            _seed_cache(tmp)
            asr_sync.cleanup_obsolete_asr_artifacts(
                tmp, "StandardCpu", prev_version="4.1.2", allow_git_for_test=True
            )
            self.assertTrue(os.path.exists(os.path.join(tmp, "models", "models--Systran--faster-whisper-large-v3")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "models", "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo")))

    def test_04_macos_below_14_4_pyside6_pin_and_symbol_downgrade(self):
        self.assertTrue(asr_sync.is_macos_below_14_4("darwin", "23.3.0", "14.3.1"))
        self.assertTrue(asr_sync.is_macos_below_14_4("darwin", "22.6.0", ""))
        self.assertFalse(asr_sync.is_macos_below_14_4("darwin", "23.4.0", "14.4"))
        self.assertFalse(asr_sync.is_macos_below_14_4("darwin", "24.1.0", "15.1"))
        self.assertEqual(asr_sync.pyside6_requirement_for_host("darwin", "23.2.0", "14.2"), "PySide6<6.10")
        self.assertEqual(asr_sync.pyside6_requirement_for_host("darwin", "23.4.0", "14.4"), "PySide6")

        self.assertEqual(env_guard.pyside6_pip_spec("darwin", "23.2.0", "14.2"), "PySide6<6.10")
        self.assertEqual(env_guard.pyside6_pip_spec("darwin", "23.4.0", "14.4"), "PySide6")

        with patch.object(sys, "platform", "darwin"), patch.object(
            env_guard, "is_macos_below_14_4", return_value=True
        ), patch("importlib.util.find_spec", return_value=MagicMock()), patch(
            "importlib.metadata.version", return_value="6.12.0"
        ):
            missing = env_guard.missing_packages(["PySide6"])
            self.assertIn("PySide6", missing)

        # Simulated Symbol not found error triggers uninstall + downgrade PySide6<6.10 in setup.py
        import setup as setup_mod

        pip_calls = []
        probe_results = [
            (False, "ImportError: dlopen: Symbol not found: __os_sync_wait_on_address"),
            (True, ""),
        ]

        def _fake_probe(_vpy):
            return probe_results.pop(0)

        def _fake_pip_run(*args, **_kw):
            pip_calls.append(" ".join(str(a) for a in args))
            return True

        with patch.object(sys, "platform", "darwin"), patch.object(
            setup_mod, "_probe_pyside6_widgets_real", side_effect=_fake_probe
        ):
            ok = setup_mod._install_or_downgrade_pyside6("/tmp/fake_vpy", _fake_pip_run)
            self.assertTrue(ok)
        self.assertTrue(any("uninstall -y PySide6" in line for line in pip_calls))
        self.assertTrue(any("PySide6<6.10" in line for line in pip_calls))

    def test_05_windows_vcpp_version_check_14_40(self):
        self.assertFalse(asr_sync.is_vc_runtime_version_ok(None))
        self.assertFalse(asr_sync.is_vc_runtime_version_ok((14, 29, 30133, 0)))
        self.assertFalse(asr_sync.is_vc_runtime_version_ok((14, 38, 33135, 0)))
        self.assertFalse(asr_sync.is_vc_runtime_version_ok((14, 40, 33807, 0)))
        self.assertTrue(asr_sync.is_vc_runtime_version_ok((14, 40, 33810, 0)))
        self.assertTrue(asr_sync.is_vc_runtime_version_ok("14.42.34433.0"))

        with tempfile.TemporaryDirectory() as tmp:
            sys32 = os.path.join(tmp, "System32")
            os.makedirs(sys32, exist_ok=True)
            self.assertFalse(asr_sync.is_windows_vcpp_ready(system32_dir=sys32))
            open(os.path.join(sys32, "vcruntime140.dll"), "wb").close()
            open(os.path.join(sys32, "msvcp140.dll"), "wb").close()
            with patch.object(asr_sync, "get_windows_file_version_quad", return_value=(14, 38, 33135, 0)):
                self.assertFalse(asr_sync.is_windows_vcpp_ready(system32_dir=sys32))
            with patch.object(asr_sync, "get_windows_file_version_quad", return_value=(14, 40, 33810, 0)):
                self.assertTrue(asr_sync.is_windows_vcpp_ready(system32_dir=sys32))

    def test_06_nvidia_525_and_osdoc_no_cuda_setup_without_nvidia(self):
        import setup as setup_mod
        import osdoc

        with patch("shutil.which", return_value="nvidia-smi"), patch("subprocess.run") as m_run:
            m_run.return_value = MagicMock(returncode=0, stdout="470.239.06\n")
            self.assertEqual(setup_mod._nvidia_driver_major_cli(), 470)
            self.assertEqual(self_heal.nvidia_driver_major(), 470)
            # build_repair_command must NOT include nvidia CUDA wheels when driver_major < 525
            cmd = self_heal.build_repair_command(sys.executable, ["faster_whisper"], driver_major=470)
            self.assertNotIn("nvidia-cublas-cu12", cmd)
            self.assertNotIn("nvidia-cudnn-cu12", cmd)

        with patch.object(osdoc.OSDoctor, "has_nvidia_support", return_value=False), patch.object(
            osdoc.OSDoctor, "setup_cuda_dll_paths", wraps=osdoc.OSDoctor.setup_cuda_dll_paths, autospec=True
        ) as spy_cuda:
            doc = osdoc.OSDoctor()
            spy_cuda.assert_not_called()
            self.assertEqual(doc.setup_cuda_dll_paths(), [])

    def test_07_self_heal_ssl_certifi_and_no_restart_loop_on_download_failure(self):
        ctx = self_heal._build_ssl_context()
        self.assertIsNotNone(ctx)

        with tempfile.TemporaryDirectory() as tmp:
            src_d = os.path.join(tmp, "src")
            os.makedirs(src_d, exist_ok=True)
            with patch.dict(os.environ, {"_BW_AUTO_HEAL_ATTEMPTED": "0"}), patch.object(
                self_heal, "_is_dev_mode", return_value=False
            ), patch.object(
                self_heal, "missing_packages", return_value=[]
            ), patch.object(
                self_heal, "find_venv_python", return_value=sys.executable
            ), patch.object(
                self_heal, "has_internet", return_value=True
            ), patch.object(
                self_heal, "_find_whisper_server", return_value=None
            ), patch.object(
                self_heal, "_has_vulkan_adapter", return_value=True
            ), patch.object(
                self_heal, "_maybe_nvidia_hardware", return_value=False
            ), patch.object(
                self_heal, "nvidia_driver_major", return_value=None
            ), patch.object(
                self_heal, "ask_choice", return_value=0
            ), patch.object(
                self_heal, "show_message"
            ), patch.object(
                self_heal, "_run_wcpp_download_with_progress", return_value=(False, "SSL download failed")
            ), patch.object(
                self_heal, "_relaunch_in_venv", side_effect=AssertionError("Must NOT restart in a loop on download failure!")
            ):
                with patch("importlib.util.find_spec", return_value=MagicMock()):
                    self_heal.ensure_components(src_d)

    def test_08_predownload_atomic_part_low_space_offline_and_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Skip
            res_skip = asr_sync.predownload_asr_models(tmp, "StandardCpu", skip_models=True)
            self.assertTrue(res_skip["skipped"])

            # 2. Low disk space soft warning
            res_low = asr_sync.predownload_asr_models(
                tmp, "VulkanGpu", free_bytes_override=128 * 1024 * 1024
            )
            self.assertTrue(res_low["soft_warning"])
            self.assertEqual(res_low["reason"], "low_disk_space")

            # 3. Offline soft warning
            with patch.object(asr_sync, "_has_hf_connectivity", return_value=False):
                res_off = asr_sync.predownload_asr_models(
                    tmp, "VulkanGpu", free_bytes_override=40 * 1024 ** 3
                )
                self.assertTrue(res_off["soft_warning"])
                self.assertEqual(res_off["reason"], "offline")

            # 4. Atomic .part -> rename success for VulkanGpu
            def _fake_dl(url, dest_path, *_a, **_kw):
                os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                with open(dest_path + ".part", "wb") as f:
                    f.write(b"GGML_TEST_PAYLOAD")
                os.replace(dest_path + ".part", dest_path)
                return True

            def _fake_snap(repo_id, cache_dir, **_kw):
                target = os.path.join(cache_dir, "models--" + repo_id.replace("/", "--"), "snapshots", "main")
                os.makedirs(os.path.join(target, "onnx"), exist_ok=True)
                for rel in ("config.json", "vocab.json", "tokenizer_config.json", "preprocessor_config.json", "onnx/model_quantized.onnx"):
                    p = os.path.join(target, rel)
                    with open(p, "wb") as f:
                        f.write(b"ok")

            with patch.object(asr_sync, "_has_hf_connectivity", return_value=True), patch.object(
                asr_sync, "_download_file_atomic", side_effect=_fake_dl
            ), patch.object(asr_sync, "_snapshot_download_with_progress", side_effect=_fake_snap):
                res_ok = asr_sync.predownload_asr_models(
                    tmp, "VulkanGpu", free_bytes_override=40 * 1024 ** 3
                )
                self.assertTrue(res_ok["ok"])
                self.assertTrue(os.path.isfile(os.path.join(tmp, "models", "aligners", "silero_vad_v6.onnx")))
                self.assertTrue(os.path.isfile(os.path.join(tmp, "models", "whisper_cpp", "ggml-large-v3.bin")))
                self.assertFalse(os.path.exists(os.path.join(tmp, "models", "whisper_cpp", "ggml-large-v3.bin.part")))

    def test_09_settings_ai_engine_model_status_no_subprocess_and_pngs(self):
        from PySide6.QtWidgets import QApplication
        from gui.dialogs.settings_dialog import SettingsDialog

        app = QApplication.instance() or QApplication([])
        artifacts_dir = os.path.join(ROOT_DIR, "tests", "artifacts")
        os.makedirs(artifacts_dir, exist_ok=True)

        # Clean up artifacts >= 2 days old per repo hygiene rule
        import time
        cutoff = time.time() - (2 * 86400)
        for fn in os.listdir(artifacts_dir):
            fp = os.path.join(artifacts_dir, fn)
            if os.path.isfile(fp) and fn.endswith(".png") and os.path.getmtime(fp) < cutoff:
                try:
                    os.remove(fp)
                except OSError:
                    pass

        # Variant 1: English UI, large-v3 downloaded locally (green)
        eng_en = MagicMock()
        eng_en.get_recommended_whisper_model.return_value = "large-v3"
        eng_en.resolve_transcription_backend.return_value = ("cuda_fw", "GPU")
        eng_en.mlx_available.return_value = False
        eng_en.check_model_exists.side_effect = lambda m, **kw: (m == "large-v3")
        eng_en.load_preferences.return_value = dict(
            config.DEFAULT_SETTINGS,
            gui_lang="en",
            model="large-v3",
            device="auto",
            auto_check_updates=False,
        )
        dlg_en = SettingsDialog(eng_en)
        try:
            dlg_en.category_list.setCurrentRow(SettingsDialog.TAB_AI_ENGINE)
            dlg_en.resize(960, 660)
            dlg_en.show()
            app.processEvents()
            self.assertEqual(dlg_en._lbl_model_status_text.text(), "Downloaded locally")
            self.assertTrue(dlg_en._model_status_wrap.property("model_downloaded"))

            # Assert switching models NEVER invokes subprocess.run / Popen
            with patch("subprocess.run", side_effect=AssertionError("Subprocess forbidden!")), patch(
                "subprocess.Popen", side_effect=AssertionError("Popen forbidden!")
            ):
                dlg_en.dropdown_model.setValue(dlg_en._model_display_text("large-v3-turbo"))
                app.processEvents()
                self.assertIn("~1.6 GB", dlg_en._lbl_model_status_text.text())
                self.assertIn("Requires internet connection", dlg_en._lbl_model_status_text.text())
                self.assertFalse(dlg_en._model_status_wrap.property("model_downloaded"))

                dlg_en.dropdown_model.setValue(dlg_en._model_display_text("large-v3"))
                app.processEvents()
                self.assertEqual(dlg_en._lbl_model_status_text.text(), "Downloaded locally")

            self.assertTrue(
                dlg_en.grab().save(os.path.join(artifacts_dir, "s6a_settings_ai_engine_local.png"))
            )
        finally:
            dlg_en._initial_state = dlg_en._get_current_state_dict()
            dlg_en.close()
            app.processEvents()

        # Variant 2: Polish UI, selected turbo missing -> warning (~1.6 GB)
        eng_pl = MagicMock()
        eng_pl.get_recommended_whisper_model.return_value = "large-v3"
        eng_pl.resolve_transcription_backend.return_value = ("cpu_fw", "CPU")
        eng_pl.mlx_available.return_value = False
        eng_pl.check_model_exists.side_effect = lambda m, **kw: (m == "large-v3")
        eng_pl.load_preferences.return_value = dict(
            config.DEFAULT_SETTINGS,
            gui_lang="pl",
            model="large-v3-turbo",
            model_manually_selected=True,
            device="auto",
            auto_check_updates=False,
        )
        dlg_pl = SettingsDialog(eng_pl)
        try:
            dlg_pl.category_list.setCurrentRow(SettingsDialog.TAB_AI_ENGINE)
            dlg_pl.resize(960, 660)
            dlg_pl.show()
            app.processEvents()
            txt_pl = dlg_pl._lbl_model_status_text.text()
            self.assertIn("Wymaga połączenia z internetem", txt_pl)
            self.assertIn("~1.6 GB", txt_pl)
            self.assertFalse(dlg_pl._model_status_wrap.property("model_downloaded"))
            self.assertTrue(
                dlg_pl.grab().save(os.path.join(artifacts_dir, "s6a_settings_ai_engine_needs_download_pl.png"))
            )
        finally:
            dlg_pl._initial_state = dlg_pl._get_current_state_dict()
            dlg_pl.close()
            app.processEvents()

    def test_10_i18n_eleven_languages_model_status_parity_and_no_long_dashes(self):
        i18n_dir = os.path.join(SRC_DIR, "i18n")
        files = sorted(glob.glob(os.path.join(i18n_dir, "*.json")))
        self.assertEqual(len(files), 11)
        base_keys = None
        for fp in files:
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
            if base_keys is None:
                base_keys = set(data.keys())
            else:
                self.assertEqual(set(data.keys()), base_keys, f"Key mismatch in {fp}")
            for key in ("status_model_downloaded_local", "status_model_needs_download"):
                val = data.get(key, "")
                self.assertTrue(isinstance(val, str) and len(val.strip()) > 3, f"Empty {key} in {fp}")
                self.assertNotIn("\u2013", val)
                self.assertNotIn("\u2014", val)
            self.assertIn("{size}", data["status_model_needs_download"])


if __name__ == "__main__":
    unittest.main()
