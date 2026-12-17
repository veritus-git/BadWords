#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


class TestPre420StabilizationHotfix(unittest.TestCase):
    def test_1_bridge_fast_file_response_and_lua_guards(self):
        from api.resolve_bridge import ResolveBridgeClient

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            mb = td_p / "bridge"
            mb.mkdir(parents=True, exist_ok=True)
            prefs_file = td_p / "Fusion.prefs"
            prefs_file.write_text('{\n\tGlobal = {\n\t\tBadWordsBridge = {\n\t\t\tStatus = "Online",\n\t\t},\n\t},\n}\n', encoding="utf-8")

            client = ResolveBridgeClient(install_dir=td_p)
            client.mailbox_dir = mb
            client.request_file = mb / "request.lua"
            client.request_tmp = mb / "request.tmp"
            client.find_fusion_prefs_path = lambda home_dir=None: prefs_file

            # Simulate Lua responder writing instant file response_<rid>.json WITHOUT touching Fusion.prefs
            def _responder():
                deadline = time.time() + 3.0
                while time.time() < deadline:
                    if client.request_file.is_file():
                        txt = client.request_file.read_text(encoding="utf-8")
                        import re
                        m = re.search(r'id\s*=\s*"([^"]+)"', txt)
                        if m:
                            rid = m.group(1)
                            (mb / f"ack_{rid}.txt").write_text(rid, encoding="utf-8")
                            (mb / f"response_{rid}.json").write_text('{"ok": true, "message": "Pong"}', encoding="utf-8")
                            try:
                                client.request_file.unlink()
                            except Exception:
                                pass
                            return
                    time.sleep(0.01)

            t = threading.Thread(target=_responder, daemon=True)
            t.start()
            res = client.call("Ping", timeout_secs=2.0)
            t.join(timeout=2.0)
            self.assertEqual(res.get("message"), "Pong")
            # Confirm temp ack/response files were cleaned up
            self.assertEqual(list(mb.glob("response_*.json")), [])
            self.assertEqual(list(mb.glob("ack_*.txt")), [])

        lua_src = (REPO_ROOT / "setupfiles" / "BadWords Bridge.lua").read_text(encoding="utf-8")
        self.assertIn("Superseded by newer Bridge instance before request read", lua_src)
        self.assertIn('response_" .. tostring(id) .. ".json', lua_src)
        self.assertIn("importSourceClips = false", lua_src)

    def test_2_resolve_xml_sequence_name_patch_and_exploded_stereo_guard(self):
        from api.resolve_handler import ResolveHandler

        rh = ResolveHandler.__new__(ResolveHandler)
        xml_in = """<?xml version="1.0" encoding="UTF-8"?>
<xmeml version="5">
  <sequence id="seq-1">
    <name>test timeline v2</name>
    <duration>240</duration>
    <rate><timebase>60</timebase><ntsc>FALSE</ntsc></rate>
    <media>
      <video><track></track></video>
      <audio>
        <track>
          <clipitem id="c1">
            <name>clip.wav</name>
            <duration>240</duration>
            <start>0</start><end>240</end><in>0</in><out>240</out>
            <file id="f1"><name>clip.wav</name><pathurl>file://localhost/tmp/clip.wav</pathurl><media><audio><channelcount>2</channelcount></audio></media></file>
            <sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>
            <link><linkclipref>c1</linkclipref><mediatype>audio</mediatype></link>
            <link><linkclipref>c2</linkclipref><mediatype>audio</mediatype></link>
          </clipitem>
        </track>
        <track>
          <clipitem id="c2">
            <name>clip.wav</name>
            <duration>240</duration>
            <start>0</start><end>240</end><in>0</in><out>240</out>
            <file id="f1"/>
            <sourcetrack><mediatype>audio</mediatype><trackindex>2</trackindex></sourcetrack>
            <link><linkclipref>c1</linkclipref><mediatype>audio</mediatype></link>
            <link><linkclipref>c2</linkclipref><mediatype>audio</mediatype></link>
          </clipitem>
        </track>
      </audio>
    </media>
  </sequence>
</xmeml>"""
        with tempfile.TemporaryDirectory() as td:
            src_p = os.path.join(td, "src.xml")
            out_p = os.path.join(td, "cut.xml")
            with open(src_p, "w", encoding="utf-8") as f:
                f.write(xml_in)
            ok, _sched = rh.apply_ops_cuts_to_timeline_xml(
                src_p,
                [{"s": 0, "e": 120, "type": "normal"}],
                out_p,
                tl_start_frame=0,
                audio_track_subtypes={1: "stereo"},
                new_timeline_name="test timeline v2 BadWords Edit 1",
            )
            self.assertTrue(ok)
            root = ET.parse(out_p).getroot()
            self.assertEqual(root.findtext(".//sequence/name"), "test timeline v2 BadWords Edit 1")
            # Exploded 2-XML-track stereo pair with 1 logical subtype must stay paired via groupindex
            links = root.findall(".//audio/track/clipitem/link/groupindex")
            self.assertTrue(len(links) >= 2, "Exploded stereo pair should preserve groupindex links")

    def test_3_proxy_defaults_720p_codec_and_preview_green_link_banner(self):
        import config
        from api.resolve_handler import ResolveHandler
        from PySide6.QtWidgets import QApplication
        from gui.components.video_preview import VideoPreviewWidget

        self.assertFalse(config.DEFAULT_SETTINGS["resolve_render_timeline_proxy"])
        self.assertEqual(config.DEFAULT_SETTINGS["resolve_proxy_resolution"], "360p")
        self.assertEqual(config.DEFAULT_SETTINGS["resolve_proxy_codec"], "auto")
        self.assertFalse(config.DEFAULT_SETTINGS["file_mode_proxy_enabled"])
        self.assertEqual(config.DEFAULT_SETTINGS["file_mode_proxy_resolution"], "360p")
        self.assertEqual(ResolveHandler._resolve_proxy_dimensions("360p"), (640, 360))
        self.assertEqual(ResolveHandler._resolve_proxy_dimensions("720p"), (1280, 720))
        self.assertEqual(ResolveHandler._resolve_proxy_dimensions("1080p"), (1920, 1080))
        self.assertIn("prores422proxy", ResolveHandler._user_proxy_codec_tokens("prores_proxy"))

        app = QApplication.instance() or QApplication([])
        vp = VideoPreviewWidget()
        fired = []
        vp.open_proxy_settings_requested.connect(lambda: fired.append(True))
        vp.show_proxy_disabled_banner(True, "Proxy disabled", "Enable in Settings -> DaVinci Resolve")
        self.assertFalse(vp.proxy_disabled_banner.isHidden())
        self.assertIn("#23a559", vp.lbl_proxy_settings_link.text())
        vp.lbl_proxy_settings_link.linkActivated.emit("open_proxy_settings")
        self.assertEqual(fired, [True])
        vp.deleteLater()
        app.processEvents()

    def test_4_volume_150_cap_and_boost_sink_restart_after_reset(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtMultimedia import QAudioFormat, QAudio
        from gui.components.audio_preview import AudioPreviewWidget

        app = QApplication.instance() or QApplication([])
        w = AudioPreviewWidget(None, None)
        self.assertEqual(w.slider_vol.maximum(), 150)
        self.assertAlmostEqual(w.slider_vol._center_mark_ratio, 100.0 / 150.0, places=3)

        # Simulate >100% sink after pause/stop (_reset_boost_sink puts sink in StoppedState & clears _audio_sink_io)
        fmt = QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)

        fake_io_restarted = MagicMock()
        fake_io_restarted.isOpen.return_value = True
        fake_sink = MagicMock()
        stopped_state = getattr(getattr(QAudio, "State", QAudio), "StoppedState", 2)
        fake_sink.state.return_value = stopped_state
        fake_sink.start.return_value = fake_io_restarted

        w._audio_sink = fake_sink
        w._sink_format = fmt
        w._audio_sink_io = MagicMock()
        w._reset_boost_sink()
        self.assertIsNone(w._audio_sink_io)

        ok = w._ensure_boost_sink(fmt)
        self.assertTrue(ok)
        fake_sink.start.assert_called_once()
        self.assertIs(w._audio_sink_io, fake_io_restarted)
        w.close()
        w.deleteLater()
        app.processEvents()

    def test_5_multistream_ogg_to_wav_preserves_tracks(self):
        import assembler
        from osdoc import get_ffmpeg_cmd

        ffmpeg_bin = get_ffmpeg_cmd()
        if not ffmpeg_bin:
            self.skipTest("FFmpeg not available")

        with tempfile.TemporaryDirectory() as td:
            ogg_path = os.path.join(td, "two_tracks.ogg")
            # Create an OGG file with TWO independent mono audio streams (stream 0 = 440Hz, stream 1 = 880Hz)
            gen_cmd = [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
                "-f", "lavfi", "-i", "sine=frequency=880:duration=1.0",
                "-map", "0:a", "-map", "1:a",
                "-c:a", "libvorbis",
                ogg_path,
            ]
            res = subprocess.run(gen_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if res.returncode != 0 or not os.path.isfile(ogg_path):
                self.skipTest(f"Could not generate 2-stream OGG: {res.stderr}")

            clips = [{"path": ogg_path, "name": "two_tracks.ogg", "offset": 0.0, "duration": 1.0, "has_video": False}]
            ok, updated, err = assembler.convert_nle_incompatible_clips_to_wav(
                clips, td, ffmpeg_bin=ffmpeg_bin, media_folder_name="test_multi"
            )
            self.assertTrue(ok, err)
            self.assertEqual(updated[0]["audio_channels"], 2, "2-stream OGG must preserve both tracks as 2 channels in WAV")

            xml_out = os.path.join(td, "out.xml")
            ok_xml, msg_xml = assembler.build_standalone_fcp7_xml(
                updated, [{"s": 0, "e": 24, "type": "normal"}], xml_out,
                fps=24.0, preserve_audio_tracks=True
            )
            self.assertTrue(ok_xml, msg_xml)
            root = ET.parse(xml_out).getroot()
            tracks = root.findall(".//sequence/media/audio/track")
            self.assertEqual(len(tracks), 2)
            self.assertEqual(tracks[0].findtext("clipitem/sourcetrack/trackindex"), "1")
            self.assertEqual(tracks[1].findtext("clipitem/sourcetrack/trackindex"), "2")

    def test_6_hf13_zero_import_model_cache_folder_and_hf15_progress(self):
        from engine.transcription import TranscriptionMixin
        import sys as _sys

        # Ensure model_cache_folder never triggers faster_whisper import
        prev_fw = _sys.modules.pop("faster_whisper", None)
        prev_fw_u = _sys.modules.pop("faster_whisper.utils", None)
        try:
            tm = TranscriptionMixin()
            folder = tm.model_cache_folder("large-v3", use_mlx=False)
            self.assertEqual(folder, "models--Systran--faster-whisper-large-v3")
            self.assertNotIn("faster_whisper", _sys.modules)
        finally:
            if prev_fw is not None:
                _sys.modules["faster_whisper"] = prev_fw
            if prev_fw_u is not None:
                _sys.modules["faster_whisper.utils"] = prev_fw_u

        # Verify setup.py --version does not skip interactive menu
        setup_src = (REPO_ROOT / "setupfiles" / "setup.py").read_text(encoding="utf-8")
        self.assertNotIn("elif ARGS.install or ARGS.version:", setup_src)
        self.assertIn('elif ARGS.install or getattr(ARGS, "non_interactive", False):', setup_src)

    def test_7_hf15_silent_tqdm_hf_xet_methods_and_aggregate_progress(self):
        from engine.transcription import TranscriptionMixin
        import ast
        import io as _io

        # Inspect generated fw_downloader script syntax & verify _BwSilentTqdm supports hf_xet methods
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
            tm._FASTER_WHISPER_MODEL_REPOS = {"large-v3": "Systran/faster-whisper-large-v3"}
            tm._get_python_executable = lambda: sys.executable
            tm._is_analysis_cancelled = lambda: False
            tm._register_subprocess = lambda _p: None
            tm._terminate_subprocess = lambda _p: None
            tm.txt = lambda k, d="": d or k

            captured_cmds = []

            class _DummyProc:
                returncode = 0
                stdout = _io.StringIO("DL_PROGRESS: 25\nDL_PROGRESS: 100\n")
                def wait(self):
                    return 0

            def _capture_popen(cmd, **_kw):
                captured_cmds.append(list(cmd))
                return _DummyProc()

            with patch("engine.transcription.subprocess.Popen", side_effect=_capture_popen):
                ok = tm.download_whisper_model_interactive("large-v3", backend="cuda_fw")

            self.assertTrue(ok)
            self.assertEqual(len(captured_cmds), 1)
            dl_mod_path = Path(captured_cmds[0][2])
            self.assertEqual(dl_mod_path.name, "model_downloader.py")
            dl_src = dl_mod_path.read_text(encoding="utf-8")
            ast.parse(dl_src)
            self.assertIn("st_blocks", dl_src)

            from engine.hf_progress import make_silent_tqdm_class
            hf_prog_src = (dl_mod_path.parent / "hf_progress.py").read_text(encoding="utf-8")
            self.assertIn("def set_postfix_str", hf_prog_src)
            self.assertIn("def format_dict", hf_prog_src)

            emitted = []
            dl_state = {"last_pct": -1, "tqdm_active": False}
            def _emit(p):
                if p > dl_state["last_pct"]:
                    dl_state["last_pct"] = p
                    emitted.append(p)
            cls = make_silent_tqdm_class(
                dl_state,
                _emit,
                expected_bytes=3_090_000_000.0,
                main_threshold=10_000_000.0,
                min_byte_total=1024 * 1024.0,
            )
            small_bar = cls(total=2_000_000, unit="B")
            small_bar.update(2_000_000)
            small_bar.set_postfix_str(str(small_bar.format_dict.get("rate")), refresh=False)
            # Small 2 MB bar against large-v3 (~3.09 GB) must NOT jump straight to 99%
            self.assertTrue(all(p < 5 for p in emitted), f"Unexpected jump: {emitted}")

    def test_8_bridge_zombie_cleanup_and_proxy_transcription_guard(self):
        from osdoc import OSDoctor
        import types

        # A. OSDoctor.cleanup_stale_bridge_processes keeps newest when Resolve running, removes all when Resolve stopped
        fake_procs = []
        for idx, (pid_v, ctime) in enumerate([(101, 10.0), (102, 20.0), (103, 30.0)]):
            p = MagicMock()
            p.info = {
                "pid": pid_v,
                "name": "fuscript",
                "cmdline": ["fuscript", "-q", "-l", "Lua", "/opt/BadWords Bridge.lua"],
                "create_time": ctime,
            }
            fake_procs.append(p)

        doc = OSDoctor.__new__(OSDoctor)
        doc.is_win = False
        import psutil
        with patch.object(psutil, "process_iter", return_value=fake_procs):
            killed = doc.cleanup_stale_bridge_processes(resolve_running=True)
        self.assertEqual(killed, 2)
        fake_procs[0].terminate.assert_called_once()
        fake_procs[1].terminate.assert_called_once()
        fake_procs[2].terminate.assert_not_called()

        for p in fake_procs:
            p.terminate.reset_mock()
        with patch.object(psutil, "process_iter", return_value=fake_procs):
            killed_all = doc.cleanup_stale_bridge_processes(resolve_running=False)
        self.assertEqual(killed_all, 3)

        # B. Lua Bridge never deletes request.lua without Ack and exits when Fusion disconnects
        lua_src = (REPO_ROOT / "setupfiles" / "BadWords Bridge.lua").read_text(encoding="utf-8")
        self.assertIn("dead_fu_checks", lua_src)
        self.assertIn("local ack_ok = bridge_ack(req.id, req_dir)", lua_src)
        self.assertIn("if not ack_ok then", lua_src)

        # C. Proxy must NOT start while live transcription is active
        from gui.main_window import BadWordsGUI
        fake_win = MagicMock(spec=BadWordsGUI)
        fake_win._transcription_source = {"source_type": "resolve", "timeline_name": "TL1"}
        fake_win._is_live_transcribing = True
        fake_win.analyze_thread = None
        fake_win.engine = MagicMock()
        BadWordsGUI._maybe_start_resolve_timeline_proxy(fake_win)
        fake_win.engine.load_preferences.assert_not_called()


if __name__ == "__main__":
    unittest.main()
