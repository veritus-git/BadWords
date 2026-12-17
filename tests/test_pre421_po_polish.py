#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Pre-release 4.2.1 PO Feedback Verification Suite:
1. HF 2.x Xet dual-bar download progress (no 50% stall / jump to 99% across
   hf_progress, transcription fw_downloader, wcpp_backend, and asr_v2 aligner).
2. CustomDropdown smooth disable/enable opacity interpolation (real Qt Fusion
   pixel luminance check + visual PNG strips in tests/artifacts/).
3. Pure-stdlib Python Resolve Bridge (`src/api/resolve_py_bridge.py`) + isolated
   wrapper (`setupfiles/resolve_wrapper_template.py`): AST stdlib-only check,
   `request.lua` chunk roundtrips, live `ResolveBridgeClient` <-> `ResolvePythonBridge`
   mailbox RPCs, `Stop`/`Owner`/`Probe` handshake, and child-process exit rules.
"""

import ast
import io
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BADWORDS_DEV"] = "1"
os.environ["_BW_AUTO_HEAL_ATTEMPTED"] = "1"

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
ARTIFACTS_DIR = REPO_ROOT / "tests" / "artifacts"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import Qt, QEvent, QPointF
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QLabel, QWidget

import config
from gui.dialogs.settings_dialog import SettingsDialog
from gui.dialogs.update_dialog import UpdateCheckThread
from gui.widgets.buttons import CustomDropdown

_APP = QApplication.instance() or QApplication([])
config.apply_dark_app_theme(_APP)


def _prune_old_artifacts(days: float = 2.0) -> None:
    if not ARTIFACTS_DIR.is_dir():
        return
    cutoff = time.time() - days * 86400.0
    for p in ARTIFACTS_DIR.glob("*.png"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
        except Exception:
            pass


def _make_settings_engine(tmp_dir: Path, extra_prefs: dict = None):
    prefs = dict(config.DEFAULT_SETTINGS)
    prefs.update({
        "gui_lang": "en",
        "ui_scale_mode": "manual",
        "ui_scale_pct": 100,
        "settings_view_mode": "basic",
        "auto_check_updates": False,
        "resolve_render_timeline_proxy": True,
    })
    if extra_prefs:
        prefs.update(extra_prefs)
    store = dict(prefs)

    eng = MagicMock()
    eng.load_preferences.side_effect = lambda: dict(store)
    eng.save_preferences.side_effect = lambda d: store.update(d)
    eng.check_model_exists.return_value = True
    eng.model_cache_folder.return_value = "models--Systran--faster-whisper-large-v3"
    eng.txt.side_effect = lambda k, default=None: default or k
    eng.os_doc = types.SimpleNamespace(
        is_mac=False,
        is_win=False,
        is_linux=True,
        is_dev=True,
        install_dir=str(SRC_DIR),
        app_data_dir=str(tmp_dir),
        get_temp_folder=lambda: str(tmp_dir),
        get_resolve_installation_info=lambda: {"installed": False, "edition": "Free", "is_21_1_or_newer": False},
    )
    eng.resolve_handler = types.SimpleNamespace(
        is_free_21_1_or_newer=lambda: False,
        get_resolve_edition_info=lambda: {"installed": False, "edition": "Free", "is_21_1_or_newer": False},
    )
    return eng


class TestPre421POPolish(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. HF 2.x Xet Dual-Bar Download Progress (No 50% Stall -> 99%)
    # ------------------------------------------------------------------
    def test_01_hf_progress_dual_bar_base_no_50pct_stall(self):
        from engine.hf_progress import is_transfer_progress_bar, make_silent_tqdm_class
        from engine.transcription import TranscriptionMixin

        # Verify bar classification across HF 2.x signatures
        self.assertTrue(is_transfer_progress_bar({"name": "huggingface_hub.snapshot_download.transfer"}))
        self.assertTrue(is_transfer_progress_bar({"desc": "Downloading bytes", "bar_format": "{desc}: {bar}| {n_fmt:>5}B{postfix:>12}"}))
        self.assertTrue(is_transfer_progress_bar({"desc": "model.bin: downloading bytes"}))
        self.assertFalse(is_transfer_progress_bar({"desc": "Reconstructing (incomplete total...)", "bar_format": "{l_bar}{bar}| {n_fmt:>5}B / {total_fmt:>5}B"}))

        # Test generated fw_downloader script `_BwSilentTqdm` with HF 2.x snapshot_download flow
        tm = TranscriptionMixin()
        with tempfile.TemporaryDirectory() as td:
            tm.models_dir = td
            tm.libs_dir = td
            tm.os_doc = MagicMock()
            tm.os_doc.models_dir = td
            tm.os_doc.libs_dir = td
            tm.os_doc.get_temp_folder.return_value = td
            tm.os_doc.get_short_path.side_effect = lambda p: p
            tm.os_doc.get_subprocess_kwargs.return_value = {}
            tm.os_doc.is_win = False
            tm._FASTER_WHISPER_MODEL_REPOS = {"base": "Systran/faster-whisper-base"}
            tm._get_python_executable = lambda: sys.executable
            tm._is_analysis_cancelled = lambda: False
            tm._register_subprocess = lambda _p: None
            tm._terminate_subprocess = lambda _p: None
            tm.txt = lambda k, d="": d or k

            captured_cmds = []

            class _FakeProc:
                returncode = 0
                stdout = io.StringIO("DL_PROGRESS: 100\n")
                def wait(self):
                    return 0

            with patch("engine.transcription.subprocess.Popen", side_effect=lambda cmd, **_kw: (captured_cmds.append(list(cmd)), _FakeProc())[1]):
                self.assertTrue(tm.download_whisper_model_interactive("base", backend="cuda_fw"))

            self.assertEqual(Path(captured_cmds[0][2]).name, "model_downloader.py")
            from engine.hf_progress import make_silent_tqdm_class
            emitted = []
            dl_state = {"last_pct": -1, "tqdm_active": False}
            def _emit(p):
                if p > dl_state["last_pct"]:
                    dl_state["last_pct"] = p
                    emitted.append(p)
            tqdm_cls = make_silent_tqdm_class(
                dl_state,
                _emit,
                expected_bytes=148_000_000.0,
                main_threshold=10_000_000.0,
                min_byte_total=1024 * 1024.0,
            )

            # Simulate HF 2.6.0 snapshot_download creating BOTH bars with identical total = 148 MB
            tx_bar = tqdm_cls(desc="Downloading bytes", total=0, unit="B", bar_format="{desc}: {bar}| {n_fmt:>5}B{postfix:>12}")
            rec_bar = tqdm_cls(desc="Reconstructing (incomplete total...)", total=0, unit="B", bar_format="{l_bar}{bar}| {n_fmt:>5}B / {total_fmt:>5}B")
            fetch_bar = tqdm_cls(desc="Fetching 5 files", total=5)
            # _AggregatedTqdm adds 148 MB to BOTH totals
            rec_bar.total += 148_000_000
            tx_bar.total += 148_000_000
            rec_bar.refresh()

            # Stepwise network transfer with delayed disk reconstruction + _update_transfer_bar 1.25x growth
            for _ in range(10):
                tx_bar.update(14_800_000)
            fetch_bar.update(1)  # file-count bar must not pollute byte percentages

            # Must progress smoothly above 50% (reaches ~95%), NOT get stuck at 50%!
            self.assertGreater(max(emitted), 85, f"Progress stalled at ~50%: {emitted}")
            self.assertTrue(all(a < b for a, b in zip(emitted, emitted[1:])), f"Must be strictly monotonic: {emitted}")

            # When disk reconstruction finishes all 148 MB -> climbs 95 -> 99
            rec_bar.update(148_000_000)
            self.assertEqual(emitted[-1], 99)

        # Also test make_silent_tqdm_class (used by wcpp_backend & asr_v2) against tx_tot 1.25x inflation BEFORE total_bytes arrives
        dl_state = {"last_pct": -1, "tqdm_active": False, "file_bars": {}, "transfer_bars": {}, "lock": threading.Lock()}
        wcpp_emitted = []

        def _emit(p):
            if p > dl_state["last_pct"]:
                dl_state["last_pct"] = p
                wcpp_emitted.append(p)

        wcls = make_silent_tqdm_class(dl_state, _emit, expected_bytes=85_000_000.0)
        r_bar = wcls(desc="ggml-base-q8_0.bin: reconstructing file", total=0, unit="B")
        t_bar = wcls(desc="ggml-base-q8_0.bin: downloading bytes", total=0, unit="B", bar_format="{desc}: {bar}| {n_fmt:>5}B")
        # Before total_bytes is known, _update_transfer_bar sets tx_bar.total = n * 1.25 (~25 MB for 20 MB downloaded)
        t_bar.total = 25_000_000
        t_bar.update(20_000_000)
        self.assertLessEqual(wcpp_emitted[-1], 30, f"Premature jump on tx 1.25x expansion before real total: {wcpp_emitted}")
        # Now real total_bytes arrives on reconstruction bar
        r_bar.total = 85_000_000
        r_bar.refresh()
        t_bar.total = 85_000_000
        t_bar.update(60_000_000)
        self.assertGreater(wcpp_emitted[-1], 80, f"WCPP dual bar failed to pass 80%: {wcpp_emitted}")
        r_bar.update(85_000_000)
        self.assertEqual(wcpp_emitted[-1], 99)

        # Plain HTTP single bar (legacy HF / non-xet) still works 0..99%
        http_state = {"last_pct": -1, "tqdm_active": False, "file_bars": {}, "transfer_bars": {}, "lock": threading.Lock()}
        http_emitted = []
        hcls = make_silent_tqdm_class(http_state, lambda p: http_emitted.append(p), expected_bytes=148_000_000.0)
        hb = hcls(desc="model.bin", total=148_000_000, unit="B")
        hb.update(74_000_000)
        self.assertEqual(http_emitted[-1], 50)
        hb.update(74_000_000)
        self.assertEqual(http_emitted[-1], 99)

    # ------------------------------------------------------------------
    # 2. CustomDropdown Smooth Disable Opacity + Pixel Luminance + PNGs
    # ------------------------------------------------------------------
    def test_02_custom_dropdown_smooth_fade_pixel_luminance_and_png(self):
        _prune_old_artifacts()
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

        dd = CustomDropdown(["360p (640x360)", "720p (1280x720)"])
        dd.setText("360p (640x360)")
        dd.setFixedSize(220, 30)

        # Standalone disabled still uses #606060
        dd.setEnabled(False)
        self.assertIn("#606060", dd.styleSheet())
        dd.setEnabled(True)
        dd.set_opacity(1.0)

        # Capture text pixel luminance across op = 1.0, 0.92 (enabled), 0.88 (disabled), 0.68 (disabled), 0.50 (disabled), 0.35 (disabled)
        sample_ops = [1.0, 0.92, 0.88, 0.68, 0.50, 0.35]
        max_lums = []
        frame_pixmaps = []

        container = QWidget()
        container.setFixedSize(360, 44)
        container.setStyleSheet("background-color: #242424;")
        lbl = QLabel("Timeline Proxy Resolution", container)
        lbl.setGeometry(12, 7, 120, 30)
        dd.setParent(container)
        dd.move(136, 7)

        for op in sample_ops:
            is_translucent = op < 0.9
            dd.setEnabled(not is_translucent)
            dd.set_opacity(op)
            # Match SettingsDialog label blend formula directly toward #242424
            r = int(round(0xe4 * op + 0x24 * (1.0 - op)))
            g = int(round(0xe4 * op + 0x24 * (1.0 - op)))
            b = int(round(0xe4 * op + 0x24 * (1.0 - op)))
            lbl.setStyleSheet(f"font-size: 12px; color: #{r:02x}{g:02x}{b:02x}; background: transparent;")
            if op == 0.68:
                self.assertNotIn("#606060", dd.styleSheet())
                # Blocked when opacity < 0.9
                with patch("gui.widgets.buttons.QFrame") as mock_frame:
                    ev = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(10, 10), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
                    dd.mousePressEvent(ev)
                    mock_frame.assert_not_called()

            _APP.processEvents()
            pm = container.grab()
            frame_pixmaps.append((op, pm))

            # Measure brightest text pixel inside dropdown area (x: 142..260, y: 12..32)
            img = dd.grab().toImage().convertToFormat(QImage.Format_ARGB32)
            brightest = 0
            for yy in range(6, img.height() - 6):
                for xx in range(6, min(110, img.width() - 6)):
                    c = QColor(img.pixel(xx, yy))
                    lum = max(c.red(), c.green(), c.blue())
                    if lum > brightest:
                        brightest = lum
            max_lums.append(brightest)

        dd.setParent(None)
        dd.deleteLater()
        container.deleteLater()

        # Verify smooth monotonic transition and zero snap across 0.92 -> 0.88!
        self.assertTrue(
            all(a >= b for a, b in zip(max_lums, max_lums[1:])),
            f"Dropdown luminance must decrease monotonically: {list(zip(sample_ops, max_lums))}",
        )
        delta_across_threshold = abs(max_lums[1] - max_lums[2])  # 0.92 -> 0.88
        self.assertLess(
            delta_across_threshold,
            15,
            f"Dropdown snapped across 0.90 enabled/disabled boundary (0.92={max_lums[1]}, 0.88={max_lums[2]}): {max_lums}",
        )
        self.assertGreater(max_lums[3] - max_lums[-1], 35, f"Mid-fade 0.68 should be clearly brighter than 0.35: {max_lums}")

        # Save combined visual strip PNG
        strip_w, strip_h = 360, len(frame_pixmaps) * 48
        strip = QImage(strip_w, strip_h, QImage.Format_ARGB32)
        strip.fill(QColor("#1c1c1c"))
        p = QPainter(strip)
        for idx, (op, pm) in enumerate(frame_pixmaps):
            p.drawPixmap(0, idx * 48, pm)
            p.setPen(QColor("#a0a0a0"))
            p.drawText(6, idx * 48 + 14, f"{op:.2f}")
        p.end()
        strip_path = ARTIFACTS_DIR / "dropdown_opacity_frames.png"
        self.assertTrue(strip.save(str(strip_path)))

        # Also render SettingsDialog DaVinci tab in enabled, mid-fade (0.68), and disabled states
        with tempfile.TemporaryDirectory() as td:
            eng = _make_settings_engine(Path(td), extra_prefs={"resolve_render_timeline_proxy": True})
            UpdateCheckThread._checked = True
            dlg = SettingsDialog(eng, None)
            dlg._ensure_page_built(SettingsDialog.TAB_DAVINCI)
            dlg.category_list.setCurrentRow(SettingsDialog.TAB_DAVINCI)
            dlg.resize(920, 680)
            dlg.show()
            _APP.processEvents()

            for fname, op_val in (
                ("settings_proxy_enabled.png", 1.0),
                ("settings_proxy_midfade.png", 0.68),
                ("settings_proxy_disabled.png", 0.35),
            ):
                if hasattr(dlg, "_proxy_opts_anim"):
                    dlg._proxy_opts_anim.stop()
                old_blk = dlg.tgl_resolve_render_timeline_proxy.blockSignals(True)
                dlg.tgl_resolve_render_timeline_proxy.setChecked(op_val >= 0.9, animated=False)
                dlg.tgl_resolve_render_timeline_proxy.blockSignals(old_blk)
                dlg._apply_proxy_options_opacity(op_val)
                _APP.processEvents()
                self.assertTrue(dlg.grab().save(str(ARTIFACTS_DIR / fname)))

            if hasattr(dlg, "_proxy_opts_anim"):
                dlg._proxy_opts_anim.stop()
            old_blk = dlg.tgl_resolve_render_timeline_proxy.blockSignals(True)
            dlg.tgl_resolve_render_timeline_proxy.setChecked(True, animated=False)
            dlg.tgl_resolve_render_timeline_proxy.blockSignals(old_blk)
            dlg._dirty = False
            dlg.hide()
            dlg.close()
            dlg.deleteLater()

    # ------------------------------------------------------------------
    # 3. Pure-Stdlib Python Resolve Bridge + Wrapper Template
    # ------------------------------------------------------------------
    def test_03_python_bridge_ast_parser_mailbox_rpcs_and_wrapper(self):
        from api.resolve_bridge import ResolveBridgeClient
        from api import resolve_py_bridge as pyb

        # 3a. AST verification: pure stdlib only & NEVER DeleteAllRenderJobs
        pyb_path = SRC_DIR / "api" / "resolve_py_bridge.py"
        pyb_src = pyb_path.read_text(encoding="utf-8")
        tree = ast.parse(pyb_src, filename=str(pyb_path))
        stdlib_mods = getattr(sys, "stdlib_module_names", set())
        if stdlib_mods:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, stdlib_mods, f"Non-stdlib import '{top}' in resolve_py_bridge.py")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertIn(top, stdlib_mods, f"Non-stdlib import-from '{top}' in resolve_py_bridge.py")
        self.assertNotIn("DeleteAllRenderJobs", pyb_src)

        # 3b. request.lua parser roundtrips against ResolveBridgeClient._encode_request
        for payload in (
            {"func": "Ping"},
            {"func": "DeleteClipsByColor", "color_name": "consumed = true", "new_timeline": False},
            {"func": "TestUtf8", "text": "\n\r\nZa\u017c\u00f3\u0142\u0107 g\u0119\u015bl\u0105 ]=] ]==] \u4e2d\u6587", "blob": "X" * 130_000},
        ):
            body_json = json.dumps(payload, ensure_ascii=False)
            lua_req = ResolveBridgeClient._encode_request("req_42", body_json)
            parsed = pyb.parse_request_lua(lua_req)
            self.assertIsNotNone(parsed, f"Failed to parse encoded request for {payload['func']}")
            self.assertEqual(parsed["id"], "req_42")
            self.assertNotIn("consumed", parsed)
            self.assertEqual(json.loads(parsed["body"]), payload)

        self.assertEqual(
            pyb.parse_request_lua('return { id = "99", consumed = true }'),
            {"id": "99", "consumed": True},
        )

        # 3c. Wrapper template keeps native in-process default when Python versions match,
        #     and activates Python Bridge ONLY on host Python ABI mismatch or exec() fallback.
        tmpl_src = (REPO_ROOT / "setupfiles" / "resolve_wrapper_template.py").read_text(encoding="utf-8")
        compile(tmpl_src, "BadWords.py", "exec")
        self.assertIn("[BadWords] Host Python (", tmpl_src)
        self.assertIn("BADWORDS_PY_BRIDGE", tmpl_src)
        self.assertIn("serve_resolve_python_bridge", tmpl_src)
        idx_abi = tmpl_src.index("if _is_abi_incompatible:")
        idx_else = tmpl_src.index("\nelse:", idx_abi)
        idx_sp = tmpl_src.index("sys.path.insert(0, _sp_dir)")
        self.assertLess(idx_abi, idx_else)
        self.assertGreater(idx_sp, idx_else, "venv site-packages must NOT be injected in _is_abi_incompatible branch")

        def _run_wrapper_sim(venv_ver_str: str, main_py_body: str):
            with tempfile.TemporaryDirectory() as wtd:
                wroot = Path(wtd)
                (wroot / "venv" / "Lib" / "site-packages").mkdir(parents=True)
                (wroot / "venv" / "pyvenv.cfg").write_text(f"version = {venv_ver_str}\n", encoding="utf-8")
                (wroot / "main.py").write_text(main_py_body, encoding="utf-8")
                (wroot / "api").mkdir(parents=True)
                (wroot / "api" / "resolve_py_bridge.py").write_text(
                    "import pathlib\n"
                    "def serve_resolve_python_bridge(**kw):\n"
                    "    pathlib.Path(__file__).with_name('bridge_called.flag').write_text(str(bool(kw.get('launch_callback'))), encoding='utf-8')\n"
                    "    return True\n",
                    encoding="utf-8",
                )
                code_str = tmpl_src.replace("__BADWORDS_INSTALL_DIR__", str(wroot).replace("\\", "/"))
                ns = {
                    "__name__": "__main__",
                    "__file__": str(wroot / "BadWords.py"),
                    "resolve": object(),
                    "fusion": object(),
                    "bmd": object(),
                }
                orig_path = list(sys.path)
                orig_argv = list(sys.argv)
                orig_emb = os.environ.get("BADWORDS_EMBEDDED")
                import builtins as _bi
                orig_bi = {k: getattr(_bi, k, None) for k in ("resolve", "fusion", "bmd", "fu")}
                try:
                    exec(compile(code_str, str(wroot / "BadWords.py"), "exec"), ns)
                    sp_injected = any(str(wroot / "venv") in p for p in sys.path)
                finally:
                    sys.path[:] = orig_path
                    sys.argv[:] = orig_argv
                    if orig_emb is None:
                        os.environ.pop("BADWORDS_EMBEDDED", None)
                    else:
                        os.environ["BADWORDS_EMBEDDED"] = orig_emb
                    for k, v in orig_bi.items():
                        if v is None:
                            if hasattr(_bi, k):
                                delattr(_bi, k)
                        else:
                            setattr(_bi, k, v)
                bridge_called = (wroot / "api" / "bridge_called.flag").is_file()
                return bridge_called, sp_injected, (wroot / "inproc.flag").is_file()

        cur_ver = f"{sys.version_info[0]}.{sys.version_info[1]}.0"
        # Matching Python: executes in-process, NEVER starts Python Bridge
        b_called, _sp, ran_inproc = _run_wrapper_sim(
            cur_ver,
            "import pathlib; pathlib.Path(__file__).with_name('inproc.flag').write_text('ok')\n",
        )
        self.assertTrue(ran_inproc, "Matching Python version must run BadWords in-process by default")
        self.assertFalse(b_called, "Matching Python version must NOT start external Python Bridge")

        # Mismatching Python (e.g. host vs venv 3.99): starts Python Bridge, NEVER touches venv/site-packages
        b_called_mm, sp_mm, ran_inproc_mm = _run_wrapper_sim(
            "3.99.0",
            "import pathlib; pathlib.Path(__file__).with_name('inproc.flag').write_text('ok')\n",
        )
        self.assertFalse(ran_inproc_mm, "ABI mismatch must NOT exec BadWords in-process")
        self.assertFalse(sp_mm, "ABI mismatch must NOT add venv/site-packages to sys.path")
        self.assertTrue(b_called_mm, "ABI mismatch must invoke serve_resolve_python_bridge")

        # Matching Python where in-process exec() raises: cleanly falls back to Python Bridge
        b_called_fb, _sp_fb, _ = _run_wrapper_sim(
            cur_ver,
            "raise RuntimeError('simulated in-process boom')\n",
        )
        self.assertTrue(b_called_fb, "In-process exec exception must fall back to Python Bridge")

        # 3d. Live end-to-end ResolveBridgeClient <-> ResolvePythonBridge over real temp mailbox
        with tempfile.TemporaryDirectory() as td:
            mb_dir = Path(td) / "bridge"
            mb_dir.mkdir(parents=True, exist_ok=True)
            prefs_dir = Path(td) / "Fusion" / "Profiles" / "Default"
            prefs_dir.mkdir(parents=True, exist_ok=True)
            prefs_file = prefs_dir / "Fusion.prefs"
            prefs_file.write_text("{\n\tGlobal = {\n\t},\n}\n", encoding="utf-8")

            exported_paths = []
            deleted_jobs = []
            deleted_timelines = []
            jumped_tc = []

            class _FakeClip:
                def __init__(self, name, start, dur, color="", file_path="/tmp/footage.mov"):
                    self._name = name
                    self._start = start
                    self._dur = dur
                    self._color = color
                    self._fp = file_path
                    self.reapplied_color = None
                def GetName(self): return self._name
                def GetStart(self): return self._start
                def GetDuration(self): return self._dur
                def GetEnd(self): return self._start + self._dur
                def GetLeftOffset(self): return 0
                def GetClipColor(self): return self._color
                def SetClipColor(self, c):
                    self.reapplied_color = c
                    return True
                def GetMediaPoolItem(self):
                    clip_self = self
                    class _MPI:
                        def GetName(self): return clip_self._name
                        def GetClipProperty(self, k=None):
                            props = {"File Path": clip_self._fp, "Clip Name": clip_self._name, "Type": "Video"}
                            return props if k is None else props.get(k, "")
                    return _MPI()

            fake_clip = _FakeClip("Interview.mov", 100, 240, color="Violet")

            class _FakeTL:
                def __init__(self, name="MainTL"):
                    self._name = name
                    self.deleted_calls = []
                def GetName(self): return self._name
                def SetName(self, n): self._name = n
                def GetSetting(self, k): return "24" if k == "timelineFrameRate" else ""
                def GetStartFrame(self): return 100
                def GetTrackCount(self, tt): return 1
                def GetTrackName(self, tt, i): return f"{tt.title()} {i}"
                def GetTrackSubType(self, tt, i): return "stereo" if tt == "audio" else ""
                def GetTrackColor(self, tt, i): return "Blue"
                def GetItemListInTrack(self, tt, i): return [fake_clip]
                def SetCurrentTimecode(self, tc):
                    jumped_tc.append(tc)
                    return True
                def DuplicateTimeline(self, name=None):
                    return _FakeTL(name or (self._name + " - Cut"))
                def DeleteClips(self, items, ripple=True):
                    self.deleted_calls.append((len(items), ripple))
                    return True
                def Export(self, out_p, etype, esub):
                    exported_paths.append((out_p, etype))
                    return True

            main_tl = _FakeTL("MainTL")
            tl_mpi = MagicMock()
            tl_mpi.GetName.return_value = "MainTL"
            tl_mpi.GetClipProperty.side_effect = lambda k=None: {"Type": "Timeline"} if k is None else ("Timeline" if k == "Type" else "")

            root_folder = MagicMock()
            root_folder.GetClipList.return_value = [tl_mpi]
            root_folder.GetSubFolderList.return_value = []

            mp = MagicMock()
            mp.GetRootFolder.return_value = root_folder
            mp.CreateEmptyTimeline.side_effect = lambda n: _FakeTL(n)
            mp.ImportTimelineFromFile.side_effect = lambda p, *a: _FakeTL("ImportedTL")
            mp.DeleteTimelines.side_effect = lambda tls: deleted_timelines.extend(t.GetName() for t in tls) or True

            proj = MagicMock()
            proj.GetName.return_value = "PyBridgeProj"
            proj.GetTimelineCount.return_value = 1
            proj.GetTimelineByIndex.return_value = main_tl
            proj.GetCurrentTimeline.return_value = main_tl
            proj.GetMediaPool.return_value = mp
            proj.GetRenderFormats.return_value = {"MP4": "mp4"}
            proj.GetRenderCodecs.return_value = {"H.264": "H264"}
            proj.SetCurrentRenderFormatAndCodec.return_value = True
            proj.GetCurrentRenderFormatAndCodec.return_value = {"format": "mp4", "codec": "H264"}
            proj.AddRenderJob.return_value = "job_123"
            proj.StartRendering.return_value = True
            proj.IsRenderingInProgress.return_value = True
            proj.GetRenderJobStatus.return_value = {"JobStatus": "Rendering", "CompletionPercentage": 42}
            proj.DeleteRenderJob.side_effect = lambda jid: deleted_jobs.append(jid) or True

            pm = MagicMock()
            pm.GetCurrentProject.return_value = proj

            resolve_obj = MagicMock()
            resolve_obj.GetProjectManager.return_value = pm
            resolve_obj.GetProductName.return_value = "DaVinci Resolve Studio"
            resolve_obj.GetVersionString.return_value = "20.2.1"
            resolve_obj.OpenPage.return_value = True
            resolve_obj.EXPORT_DRT = 1
            resolve_obj.EXPORT_FCP_7_XML = 3
            resolve_obj.EXPORT_NONE = 0

            fusion_prefs = {}

            class _FakeFusion:
                def SetPrefs(self, k, v):
                    fusion_prefs[k] = v
                def GetPrefs(self, k):
                    return fusion_prefs.get(k)
                def SavePrefs(self):
                    return True
                def GetResolve(self):
                    return resolve_obj

            fu_obj = _FakeFusion()

            server = pyb.ResolvePythonBridge(resolve=resolve_obj, fusion=fu_obj, install_dir=str(td))
            server.mailbox_dir = str(mb_dir)
            server.all_mailbox_dirs = [str(mb_dir)]
            self.assertTrue(server.publish_online())
            self.assertTrue((mb_dir / "bridge_status.json").is_file())

            srv_thread = threading.Thread(target=server.serve, kwargs={"poll_interval": 0.01}, daemon=True)
            srv_thread.start()

            try:
                client = ResolveBridgeClient(install_dir=str(td))
                client.mailbox_dir = mb_dir
                client.request_file = mb_dir / "request.lua"
                client.request_tmp = mb_dir / "request.tmp"
                with patch.object(client, "find_fusion_prefs_path", return_value=prefs_file), \
                     patch.object(client, "refresh_mailbox_dir", return_value=mb_dir):

                    ping_res = client.call("Ping", timeout_secs=4.0)
                    self.assertTrue(ping_res["ok"])
                    self.assertEqual(ping_res["message"], "Pong")
                    self.assertEqual(ping_res["backend"], "python")

                    info = client.call("GetTimelineInfo", timeout_secs=4.0)
                    self.assertEqual(info["project"], "PyBridgeProj")
                    self.assertEqual(info["current_timeline"], "MainTL")

                    self.assertTrue(client.call("GetAudioTracks", timeout_secs=4.0)["ok"])
                    self.assertTrue(client.call("GetTimelineTracks", timeout_secs=4.0)["ok"])
                    da = client.call("GetDirectAudioInfo", timeout_secs=4.0)
                    self.assertEqual(len(da["clips"]), 2)  # 1 audio + 1 video
                    self.assertTrue(client.call("CheckComplexVideo", timeout_secs=4.0)["ok"])

                    ar = client.call("StartAudioRender", {"export_path": str(td), "unique_id": "a1"}, timeout_secs=4.0)
                    self.assertEqual(ar["job_id"], "job_123")
                    self.assertEqual(client.call("PollAudioRender", {"job_id": "job_123"}, timeout_secs=4.0)["progress"], 42.0)
                    self.assertTrue(client.call("CancelAudioRender", {"job_id": "job_123"}, timeout_secs=4.0)["ok"])

                    pr = client.call("StartVideoProxyRender", {"export_path": str(td), "unique_id": "p1"}, timeout_secs=4.0)
                    self.assertEqual(pr["job_id"], "job_123")
                    self.assertEqual(client.call("PollVideoProxyRender", {"job_id": "job_123"}, timeout_secs=4.0)["state"], "rendering")
                    self.assertTrue(client.call("CancelVideoProxyRender", {"job_id": "job_123"}, timeout_secs=4.0)["ok"])

                    # Invariant: DeleteRenderJob used, NEVER DeleteAllRenderJobs
                    self.assertGreaterEqual(len(deleted_jobs), 2)
                    proj.DeleteAllRenderJobs.assert_not_called()

                    self.assertTrue(client.call("ExportTimelineXml", {"output_path": "/tmp/a.xml"}, timeout_secs=4.0)["ok"])
                    self.assertTrue(client.call("ExportTimelineDrt", {"output_path": "/tmp/a.drt"}, timeout_secs=4.0)["ok"])
                    self.assertEqual(len(exported_paths), 2)
                    self.assertTrue(client.call("ImportTimelineXml", {"xml_path": "/tmp/a.xml", "timeline_name": "ImpX"}, timeout_secs=4.0)["ok"])
                    self.assertTrue(client.call("ImportTimelineDrt", {"drt_path": "/tmp/a.drt", "timeline_name": "ImpD"}, timeout_secs=4.0)["ok"])
                    self.assertTrue(client.call("SetCurrentTimeline", {"timeline_name": "MainTL"}, timeout_secs=4.0)["ok"])
                    self.assertTrue(client.call("JumpToSeconds", {"seconds": 1.0, "fps": 24.0}, timeout_secs=4.0)["ok"])
                    self.assertTrue(jumped_tc)
                    self.assertTrue(client.call("OpenPage", {"page_name": "edit"}, timeout_secs=4.0)["ok"])
                    recol = client.call("ReapplyClipColors", {"color_schedule": [{"start_frame": 0, "color": "blue"}]}, timeout_secs=4.0)
                    self.assertGreaterEqual(recol["applied"], 1)
                    self.assertEqual(fake_clip.reapplied_color, "Blue")
                    self.assertTrue(client.call("AssembleNestedTimeline", {"source_timeline_name": "MainTL", "new_timeline_name": "Cut", "ops": [{"s": 0, "e": 50}]}, timeout_secs=4.0)["ok"])
                    struct = client.call("GetTimelineStructure", timeout_secs=4.0)
                    self.assertTrue(struct["ok"])
                    delc = client.call("DeleteClipsByColor", {"color_name": "Violet", "new_timeline": True}, timeout_secs=4.0)
                    self.assertEqual(delc["deleted"], 2)  # 1 video + 1 audio track item
                    self.assertTrue(client.call("DeleteTimelineByName", {"timeline_name": "MainTL"}, timeout_secs=4.0)["ok"])
                    self.assertIn("MainTL", deleted_timelines)

                    # Clean shutdown via Exit RPC
                    ex = client.call("Exit", timeout_secs=4.0)
                    self.assertTrue(ex["ok"])
            finally:
                srv_thread.join(timeout=3.0)

            self.assertFalse(srv_thread.is_alive())
            self.assertFalse((mb_dir / "bridge_status.json").is_file())
            self.assertEqual(fusion_prefs.get("Global.BadWordsBridge.Status"), "Offline")

            # 3e. Stop / Owner superseding handshake
            s1 = pyb.ResolvePythonBridge(resolve=resolve_obj, fusion=fu_obj, install_dir=str(td))
            s1.mailbox_dir = str(mb_dir)
            s1.all_mailbox_dirs = [str(mb_dir)]
            self.assertTrue(s1.publish_online())
            t1 = threading.Thread(target=s1.serve, kwargs={"poll_interval": 0.01}, daemon=True)
            t1.start()
            s2 = pyb.ResolvePythonBridge(resolve=resolve_obj, fusion=fu_obj, install_dir=str(td))
            s2.mailbox_dir = str(mb_dir)
            s2.all_mailbox_dirs = [str(mb_dir)]
            self.assertTrue(s2.publish_online())
            t1.join(timeout=2.0)
            self.assertFalse(t1.is_alive(), "Older bridge must exit when superseded by newer instance")
            s2.cleanup_offline()

            # 3f. Child process exit rules
            class _FakeChild:
                def __init__(self, rc):
                    self.returncode = rc
                def poll(self):
                    return self.returncode

            # Quick exit rc=0 (<2.5s single-instance handoff) keeps Bridge alive until stop_event
            s_handoff = pyb.ResolvePythonBridge(resolve=resolve_obj, fusion=fu_obj, install_dir=str(td))
            s_handoff.mailbox_dir = str(mb_dir)
            s_handoff.all_mailbox_dirs = [str(mb_dir)]
            s_handoff.publish_online()
            stop_ev = threading.Event()
            t_ho = threading.Thread(
                target=s_handoff.serve,
                kwargs={"child_proc": _FakeChild(0), "stop_event": stop_ev, "poll_interval": 0.01},
                daemon=True,
            )
            t_ho.start()
            time.sleep(0.15)
            self.assertTrue(t_ho.is_alive(), "rc=0 fast handoff must keep Bridge running")
            stop_ev.set()
            t_ho.join(timeout=2.0)

            # Quick failure rc=1 exits immediately
            s_fail = pyb.ResolvePythonBridge(resolve=resolve_obj, fusion=fu_obj, install_dir=str(td))
            s_fail.mailbox_dir = str(mb_dir)
            s_fail.all_mailbox_dirs = [str(mb_dir)]
            s_fail.publish_online()
            t_fail = threading.Thread(
                target=s_fail.serve,
                kwargs={"child_proc": _FakeChild(1), "poll_interval": 0.01},
                daemon=True,
            )
            t_fail.start()
            t_fail.join(timeout=2.0)
            self.assertFalse(t_fail.is_alive(), "rc=1 failure must exit Bridge cleanly")


if __name__ == "__main__":
    unittest.main()
