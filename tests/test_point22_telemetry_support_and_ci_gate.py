#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression tests for Point 22:
  - Telemetry service (consent, dedup, install marker, geoip, DEV guard, live HTTP roundtrip)
  - Support diagnostics packager & multipart relay (tail-256KB scrubbing, ZIP cap, zero temp leaks)
  - Cross-OS local path opener & temp clipboard screenshot cleanup
  - startup/crash_report.py Python 3.8 AST + read-only Installed fallback hint
  - TelemetryPopup & CrashReportConsentDialog offscreen Qt lifecycle, clamping, 11-lang dash/emoji audit
  - BackgroundLifecycleController.check_telemetry live language refresh hook
  - run_tests.py --list/--changed mapping & .github/workflows YAML/CI gate validation
  - setupfiles/asr_sync.py _check_silero_cached host isolation
"""

import ast
import glob
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch

import yaml

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
SETUPFILES_DIR = os.path.join(REPO_ROOT, "setupfiles")

for _p in (SRC_DIR, SETUPFILES_DIR, REPO_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")
os.environ.setdefault("BADWORDS_DEV", "1")

import asr_sync
import config
from engine import support_service, telemetry_service
from startup import crash_report


class _FakeOSDoc:
    def __init__(self, root_dir, user_prefs=None, is_dev_mode=False):
        self.install_dir = root_dir
        self.data_dir = root_dir
        self.home_dir = os.path.join(root_dir, "home")
        os.makedirs(self.home_dir, exist_ok=True)
        self.os_type = "Linux"
        self.is_win = False
        self.is_mac = False
        self.is_dev_mode = is_dev_mode
        self.log_file = os.path.join(root_dir, "badwords_debug.log")
        self.user_file = os.path.join(root_dir, "user.json")
        self.settings_file = os.path.join(root_dir, "settings.json")
        self.legacy_pref_file = os.path.join(root_dir, "pref.json")
        self._prefs = dict(user_prefs or {})

    def get_telemetry_pref(self, key):
        alias = {"analytics_uuid": "uuid", "telemetry_allow_geo": "telemetry_geo"}
        return self._prefs.get(alias.get(key, key))

    def set_telemetry_pref(self, key, value):
        alias = {"analytics_uuid": "uuid", "telemetry_allow_geo": "telemetry_geo"}
        self._prefs[alias.get(key, key)] = value

    def get_resolve_installation_info(self):
        return {"edition": "Studio", "version": "21.1.0"}


class _RecordingServer:
    """Tiny local HTTPServer helper returning configurable status codes."""

    def __init__(self, status_code=200):
        self.status_code = status_code
        self.requests = []
        self.gate = None
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                parent.requests.append((self.path, dict(self.headers), body))
                if parent.gate is not None:
                    parent.gate.wait(timeout=2.0)
                self.send_response(parent.status_code)
                self.end_headers()
                if parent.status_code == 200:
                    self.wfile.write(b'{"status":1}')

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class TestTelemetryService(unittest.TestCase):
    def test_opt_in_and_install_marker_and_payload_schema(self):
        for truthy in (True, "True", "true", 1, "1"):
            self.assertTrue(telemetry_service.is_telemetry_opted_in(truthy))
        for falsy in (False, "False", "false", 0, "0", None, "", "yes"):
            self.assertFalse(telemetry_service.is_telemetry_opted_in(falsy))

        with tempfile.TemporaryDirectory() as tmp:
            # First ever ping -> New Install and creates marker
            t1 = telemetry_service.resolve_install_type(None, tmp, "BadWords", "4.2.0", write_marker=True)
            self.assertEqual(t1, "New Install")
            marker = os.path.join(tmp, ".badwords_installed")
            self.assertTrue(os.path.isfile(marker))

            # Reinstall with cleared last_ping but existing marker -> Update
            t2 = telemetry_service.resolve_install_type(None, tmp, "BadWords", "4.2.1", write_marker=True)
            self.assertEqual(t2, "Update")

            # Existing last_ping -> Update
            t3 = telemetry_service.resolve_install_type("4.1.0", tmp, "BadWords", "4.2.1", write_marker=False)
            self.assertEqual(t3, "Update")

        payload_nogeo = telemetry_service.build_telemetry_payload(
            event_name="app_started",
            uuid_str="abc-123",
            current_version="4.2.0",
            os_type="Linux",
            install_type="New Install",
            allow_geo=False,
            api_key="phc_test",
            app_name="BadWords",
            is_dev_env=False,
        )
        self.assertEqual(payload_nogeo["distinct_id"], "abc-123")
        self.assertEqual(payload_nogeo["properties"]["distinct_id"], "abc-123")
        self.assertEqual(payload_nogeo["properties"]["$app_name"], "BadWords")
        self.assertEqual(payload_nogeo["properties"]["$app_version"], "4.2.0")
        self.assertEqual(payload_nogeo["properties"]["$lib"], "urllib_python")
        self.assertIs(payload_nogeo["properties"]["$geoip_disable"], True)
        self.assertNotIn("is_dev_env", payload_nogeo["properties"])

        payload_geo_dev = telemetry_service.build_telemetry_payload(
            event_name="app_started",
            uuid_str=telemetry_service.LEGACY_DEV_UUID,
            current_version="4.2.0",
            os_type="Linux",
            install_type="Update",
            allow_geo=True,
            api_key="phc_test",
            is_dev_env=False,
        )
        self.assertNotIn("$geoip_disable", payload_geo_dev["properties"])
        self.assertIs(payload_geo_dev["properties"]["is_dev_env"], True)

    def test_dev_suppression_force_override_and_live_http_roundtrip(self):
        srv = _RecordingServer(status_code=200)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os_doc = _FakeOSDoc(
                    tmp,
                    user_prefs={
                        "telemetry_opt_in": True,
                        "telemetry_geo": False,
                        "uuid": "unit-test-uuid",
                    },
                    is_dev_mode=False,
                )
                eng = types.SimpleNamespace(os_doc=os_doc, _telemetry_pinging=False)

                # 1. DEV mode suppresses outbound HTTP by default
                with patch.dict(os.environ, {"BADWORDS_DEV": "1", "BADWORDS_FORCE_TELEMETRY_SEND": "", "BADWORDS_FORCE_INSTALLED": ""}):
                    th = telemetry_service.send_telemetry_ping_async(eng, "app_started", allow_dev=False)
                    self.assertIsNone(th)
                self.assertEqual(len(srv.requests), 0)

                # 2. BADWORDS_FORCE_TELEMETRY_SEND=1 overrides DEV suppression and HTTP 200 persists last_pinged_version
                with patch.dict(os.environ, {"BADWORDS_DEV": "1", "BADWORDS_FORCE_TELEMETRY_SEND": "1", "BADWORDS_FORCE_INSTALLED": ""}):
                    with patch.object(config, "POSTHOG_HOST", srv.url), patch.object(config, "POSTHOG_API_KEY", "phc_local_test"):
                        th = telemetry_service.send_telemetry_ping_async(eng, "app_started", allow_dev=False)
                        self.assertIsNotNone(th)
                        th.join(timeout=3.0)

                self.assertEqual(len(srv.requests), 1)
                path, _hdrs, raw = srv.requests[0]
                self.assertEqual(path, "/capture/")
                data = json.loads(raw.decode("utf-8"))
                self.assertEqual(data["distinct_id"], "unit-test-uuid")
                self.assertIs(data["properties"]["$geoip_disable"], True)
                self.assertIs(data["properties"]["is_dev_env"], True)
                self.assertEqual(os_doc.get_telemetry_pref("last_pinged_version"), config.VERSION)

                # 3. Same version is deduplicated and never re-sent
                with patch.object(config, "POSTHOG_HOST", srv.url), patch.object(config, "POSTHOG_API_KEY", "phc_local_test"):
                    th_dup = telemetry_service.send_telemetry_ping_async(eng, "app_started", allow_dev=True)
                    self.assertIsNone(th_dup)
                self.assertEqual(len(srv.requests), 1)

                # 4. HTTP 500 does NOT mark last_pinged_version
                os_doc.set_telemetry_pref("last_pinged_version", "0.0.1")
                srv.status_code = 500
                with patch.object(config, "POSTHOG_HOST", srv.url), patch.object(config, "POSTHOG_API_KEY", "phc_local_test"):
                    th_err = telemetry_service.send_telemetry_ping_async(eng, "app_started", allow_dev=True)
                    self.assertIsNotNone(th_err)
                    th_err.join(timeout=3.0)
                self.assertEqual(len(srv.requests), 2)
                self.assertEqual(os_doc.get_telemetry_pref("last_pinged_version"), "0.0.1")

                # 5. Concurrency guard blocks second simultaneous thread
                srv.status_code = 200
                srv.gate = threading.Event()
                with patch.object(config, "POSTHOG_HOST", srv.url), patch.object(config, "POSTHOG_API_KEY", "phc_local_test"):
                    th_a = telemetry_service.send_telemetry_ping_async(eng, "app_started", allow_dev=True)
                    th_b = telemetry_service.send_telemetry_ping_async(eng, "app_started", allow_dev=True)
                    self.assertIsNotNone(th_a)
                    self.assertIsNone(th_b)
                    srv.gate.set()
                    th_a.join(timeout=3.0)
                self.assertFalse(eng._telemetry_pinging)
                self.assertEqual(os_doc.get_telemetry_pref("last_pinged_version"), config.VERSION)
        finally:
            srv.close()

    def test_allow_geo_string_falsy_and_offline_first_launch_marker(self):
        srv = _RecordingServer(status_code=500)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                # 1. Offline first launch (HTTP 500) with string "false" allow_geo
                os_doc = _FakeOSDoc(
                    tmp,
                    user_prefs={
                        "telemetry_opt_in": True,
                        "telemetry_geo": "false",
                        "uuid": "offline-first-uuid",
                    },
                    is_dev_mode=False,
                )
                eng = types.SimpleNamespace(os_doc=os_doc, _telemetry_pinging=False)
                marker = os.path.join(os_doc.home_dir, ".badwords_installed")

                with patch.dict(os.environ, {"BADWORDS_DEV": "", "BADWORDS_FORCE_INSTALLED": "1", "BADWORDS_FORCE_TELEMETRY_SEND": ""}):
                    with patch.object(config, "POSTHOG_HOST", srv.url), patch.object(config, "POSTHOG_API_KEY", "phc_local_test"):
                        th1 = telemetry_service.send_telemetry_ping_async(eng, "app_started", allow_dev=False)
                        self.assertIsNotNone(th1)
                        th1.join(timeout=3.0)

                self.assertEqual(len(srv.requests), 1)
                data1 = json.loads(srv.requests[0][2].decode("utf-8"))
                self.assertEqual(data1["properties"]["install_type"], "New Install")
                self.assertIs(data1["properties"]["$geoip_disable"], True)
                # Failed HTTP 500 must NOT create marker or set last_pinged_version
                self.assertFalse(os.path.exists(marker))
                self.assertIsNone(os_doc.get_telemetry_pref("last_pinged_version"))

                # 2. Retry on HTTP 200 with string "0" allow_geo STILL reports New Install and NOW creates marker
                os_doc.set_telemetry_pref("telemetry_allow_geo", "0")
                srv.status_code = 200
                with patch.dict(os.environ, {"BADWORDS_DEV": "", "BADWORDS_FORCE_INSTALLED": "1", "BADWORDS_FORCE_TELEMETRY_SEND": ""}):
                    with patch.object(config, "POSTHOG_HOST", srv.url), patch.object(config, "POSTHOG_API_KEY", "phc_local_test"):
                        th2 = telemetry_service.send_telemetry_ping_async(eng, "app_started", allow_dev=False)
                        self.assertIsNotNone(th2)
                        th2.join(timeout=3.0)

                self.assertEqual(len(srv.requests), 2)
                data2 = json.loads(srv.requests[1][2].decode("utf-8"))
                self.assertEqual(data2["properties"]["install_type"], "New Install")
                self.assertIs(data2["properties"]["$geoip_disable"], True)
                self.assertTrue(os.path.isfile(marker))
                self.assertEqual(os_doc.get_telemetry_pref("last_pinged_version"), config.VERSION)
        finally:
            srv.close()

    def test_preferences_mixin_delegates_to_telemetry_service(self):
        from engine.preferences import PreferencesMixin

        class _Eng(PreferencesMixin):
            pass

        e = _Eng()
        with patch("engine.telemetry_service.send_telemetry_ping_async") as mock_send:
            e.send_telemetry_ping("custom_event", allow_dev=True)
            mock_send.assert_called_once_with(e, event_name="custom_event", allow_dev=True)


class TestSupportServiceAndPathOpener(unittest.TestCase):
    def test_support_zip_scrubbing_fallback_log_cap_and_live_http_post(self):
        srv = _RecordingServer(status_code=204)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os_doc = _FakeOSDoc(tmp)
                # Leave os_doc.log_file pointing at a missing file so fallback discovery kicks in
                os_doc.log_file = os.path.join(tmp, "missing_custom.log")
                fallback_log = os.path.join(tmp, "badwords_debug.log")
                secret_prefix = "x" * (300 * 1024)
                with open(fallback_log, "w", encoding="utf-8") as lf:
                    lf.write(secret_prefix + "\n")
                    lf.write("File /home/alice/Videos/Private_Client.mp4 email alice@example.com\n")
                    lf.write("Webhook https://discord.com/api/webhooks/123456/secret_tok\n")

                with open(os_doc.user_file, "w", encoding="utf-8") as uf:
                    json.dump({"user_path": "/Users/bob/Movies/SecretTake.mov", "email": "bob@corp.org"}, uf)
                with open(os_doc.settings_file, "w", encoding="utf-8") as sf:
                    json.dump({"gui_lang": "en", "last_media": r"C:\Users\Carol\Clips\Raw.wav"}, sf)

                shot_path = os.path.join(tmp, "shot.png")
                with open(shot_path, "wb") as im:
                    im.write(b"fake_raw_png_bytes")

                # 1. Empty webhook returns (True, "") without HTTP
                ok_empty, _ = support_service.submit_support_report(
                    webhook_url="",
                    version="4.2.0",
                    cat_tag="Bug",
                    raw_title="No webhook",
                    body="body",
                    os_doc=os_doc,
                )
                self.assertTrue(ok_empty)
                self.assertEqual(len(srv.requests), 0)

                # 2. Live multipart POST with resized JPEG screenshot & full scrubbing
                ok, detail = support_service.submit_support_report(
                    webhook_url=srv.url + "/",
                    version="4.2.0",
                    cat_tag="Bug",
                    raw_title="Timeline freeze",
                    body="Repro steps here",
                    email="reporter@example.com",
                    os_doc=os_doc,
                    attachments=[shot_path],
                    ui_scale_pct=125,
                    ui_scale_mode="manual",
                    image_resizer=lambda _p: b"\xff\xd8\xff\xe0RESIZED_JPEG",
                )
                self.assertTrue(ok, detail)
                self.assertEqual(len(srv.requests), 1)

                _path, hdrs, raw = srv.requests[0]
                self.assertIn(b"**Wersja:** 4.2.0", raw)
                self.assertIn(b"[Bug] Timeline freeze", raw)
                ct = hdrs.get("Content-Type") or hdrs.get("Content-type") or ""
                boundary = ct.split("boundary=", 1)[1].strip().encode("ascii")
                zip_start = raw.index(b"PK\x03\x04")
                zip_end = raw.index(b"\r\n--" + boundary, zip_start)
                zf = zipfile.ZipFile(io.BytesIO(raw[zip_start:zip_end]))
                names = zf.namelist()
                self.assertIn("system_info.txt", names)
                self.assertIn("badwords_debug.log", names)
                self.assertIn("user.json", names)
                self.assertIn("settings.json", names)
                self.assertIn("screenshot_1.jpg", names)
                self.assertTrue(zf.read("screenshot_1.jpg").startswith(b"\xff\xd8\xff\xe0"))

                log_txt = zf.read("badwords_debug.log").decode("utf-8")
                self.assertLessEqual(len(log_txt), crash_report._MAX_LOG_BYTES + 1024)
                self.assertNotIn("Private_Client", log_txt)
                self.assertNotIn("alice@example.com", log_txt)
                self.assertNotIn("secret_tok", log_txt)

                user_txt = zf.read("user.json").decode("utf-8")
                self.assertNotIn("SecretTake", user_txt)
                self.assertNotIn("bob@corp.org", user_txt)

                settings_txt = zf.read("settings.json").decode("utf-8")
                self.assertNotIn("Carol", settings_txt)
                self.assertNotIn("Raw.wav", settings_txt)

                # 3. ZIP size cap rejects oversized attachment cleanly
                big_shot = os.path.join(tmp, "big.bin")
                with open(big_shot, "wb") as bf:
                    bf.write(os.urandom(120_000))
                capped = support_service.build_support_zip_bytes(
                    cat_tag="Bug",
                    os_doc=os_doc,
                    attachments=[big_shot],
                    version="4.2.0",
                    max_zip_bytes=60_000,
                )
                self.assertLessEqual(len(capped), 60_000)
                with zipfile.ZipFile(io.BytesIO(capped)) as czf:
                    self.assertNotIn("screenshot_1.bin", czf.namelist())
        finally:
            srv.close()

    def test_open_local_path_cross_platform_and_temp_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing_file = os.path.join(tmp, "exists.log")
            with open(existing_file, "w", encoding="utf-8") as f:
                f.write("ok")
            missing_log = os.path.join(tmp, "not_yet.log")
            missing_all = os.path.join(tmp, "no_such_dir", "missing.log")

            # Missing parent returns False without calling openers
            self.assertFalse(support_service.open_local_path_cross_platform(missing_all, qt_open_fn=lambda _p: True))

            # Non-existent log falls back to parent directory
            seen_qt = []
            self.assertTrue(
                support_service.open_local_path_cross_platform(
                    missing_log, qt_open_fn=lambda p: (seen_qt.append(p) or True)
                )
            )
            self.assertEqual(seen_qt, [tmp])

            # Windows fallback
            with patch.object(os, "startfile", create=True) as mock_sf:
                self.assertTrue(
                    support_service.open_local_path_cross_platform(
                        existing_file, is_win=True, is_mac=False, qt_open_fn=lambda _p: False
                    )
                )
                mock_sf.assert_called_once_with(existing_file)

            # macOS fallback uses open + DEVNULL + start_new_session=True
            with patch("engine.support_service.subprocess.Popen") as mock_popen:
                self.assertTrue(
                    support_service.open_local_path_cross_platform(
                        existing_file, is_win=False, is_mac=True, qt_open_fn=lambda _p: False
                    )
                )
                args, kw = mock_popen.call_args
                self.assertEqual(args[0], ["open", existing_file])
                self.assertEqual(kw["stdin"], subprocess.DEVNULL)
                self.assertEqual(kw["stdout"], subprocess.DEVNULL)
                self.assertEqual(kw["stderr"], subprocess.DEVNULL)
                self.assertIs(kw["start_new_session"], True)

            # Linux fallback uses xdg-open + DEVNULL + start_new_session=True
            with patch("engine.support_service.subprocess.Popen") as mock_popen:
                self.assertTrue(
                    support_service.open_local_path_cross_platform(
                        existing_file, is_win=False, is_mac=False, qt_open_fn=lambda _p: False
                    )
                )
                args, kw = mock_popen.call_args
                self.assertEqual(args[0], ["xdg-open", existing_file])
                self.assertEqual(kw["stdin"], subprocess.DEVNULL)
                self.assertIs(kw["start_new_session"], True)

            # cleanup_temp_files + SettingsDialog._stop_background_tasks preserves draft on hide
            tmp_shot = os.path.join(tmp, "paste.png")
            tmp_inflight = os.path.join(tmp, "inflight.png")
            with open(tmp_shot, "wb") as f:
                f.write(b"img")
            with open(tmp_inflight, "wb") as f:
                f.write(b"img2")
            from gui.dialogs.settings_dialog import SettingsDialog

            dummy_dlg = types.SimpleNamespace(
                _bg_build_timer=None,
                _temp_clipboard_images=[tmp_shot, tmp_inflight],
                _inflight_support_attachments={tmp_inflight},
            )
            SettingsDialog._stop_background_tasks(dummy_dlg)
            self.assertTrue(os.path.exists(tmp_shot))
            self.assertTrue(os.path.exists(tmp_inflight))
            self.assertEqual(dummy_dlg._temp_clipboard_images, [tmp_shot, tmp_inflight])

            # Destroy cleanup deletes non-in-flight temp files while keeping in-flight ones safe
            cleanup_fn = SettingsDialog._make_temp_image_destroy_cleanup(dummy_dlg)
            cleanup_fn()
            self.assertFalse(os.path.exists(tmp_shot))
            self.assertTrue(os.path.exists(tmp_inflight))
            self.assertEqual(dummy_dlg._temp_clipboard_images, [tmp_inflight])

            # Once in-flight finishes, destroy cleanup deletes the remaining file
            dummy_dlg._inflight_support_attachments.discard(tmp_inflight)
            cleanup_fn()
            self.assertFalse(os.path.exists(tmp_inflight))
            self.assertEqual(dummy_dlg._temp_clipboard_images, [])


class TestCrashReportAndSileroIsolation(unittest.TestCase):
    def test_sanitize_crash_text_redacts_email_matching_username(self):
        sample = (
            "Opening /home/secretuser/Desktop/client_movie.mov for "
            "secretuser@private.io webhook https://discord.com/api/webhooks/999/tok123"
        )
        scrubbed = crash_report.sanitize_crash_text(sample)
        self.assertNotIn("secretuser", scrubbed)
        self.assertNotIn("private.io", scrubbed)
        self.assertNotIn("tok123", scrubbed)
        self.assertIn("<EMAIL_REDACTED>", scrubbed)
        self.assertIn("<WEBHOOK_REDACTED>", scrubbed)

    def test_crash_report_py38_ast_and_readonly_installed_fallback(self):
        cr_path = os.path.join(SRC_DIR, "startup", "crash_report.py")
        with open(cr_path, "r", encoding="utf-8") as f:
            ast.parse(f.read(), filename=cr_path, feature_version=(3, 8))

        with tempfile.TemporaryDirectory() as tmp:
            ro_src = os.path.join(tmp, "ProgramFiles", "BadWords", "src")
            os.makedirs(ro_src, exist_ok=True)
            fake_profile = os.path.join(tmp, "UserProfile", "BadWords")
            with patch.dict(os.environ, {"BADWORDS_FORCE_INSTALLED": "1", "BADWORDS_DEV": ""}), \
                 patch.object(crash_report, "_user_profile_fallback_dir", return_value=fake_profile), \
                 patch.object(os, "access", side_effect=lambda p, _m: os.path.abspath(p).startswith(os.path.abspath(fake_profile))):
                hint = crash_report.primary_log_hint(src_dir=ro_src)
                self.assertEqual(hint, os.path.join(fake_profile, "badwords_debug.log"))
                self.assertFalse(os.path.exists(fake_profile))  # hint must be side-effect free

                writable = crash_report._resolve_writable_data_dir(src_dir=ro_src)
                self.assertEqual(writable, fake_profile)

    def test_silero_cached_never_leaks_host_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            models_dir = os.path.join(tmp, "models")
            os.makedirs(models_dir, exist_ok=True)
            fake_spec = types.SimpleNamespace(submodule_search_locations=[tmp])
            with patch("importlib.util.find_spec", return_value=fake_spec):
                self.assertFalse(asr_sync._check_silero_cached(models_dir))

            # Target install_dir's own venv asset IS detected
            venv_asset = os.path.join(tmp, "venv", "lib", "python3.12", "site-packages", "faster_whisper", "assets", "silero_vad_v6.onnx")
            os.makedirs(os.path.dirname(venv_asset), exist_ok=True)
            with open(venv_asset, "wb") as f:
                f.write(b"0" * 120_000)
            self.assertTrue(asr_sync._check_silero_cached(models_dir))

            # Aligners path directly inside models_dir IS detected
            os.remove(venv_asset)
            self.assertFalse(asr_sync._check_silero_cached(models_dir))
            aligner_asset = os.path.join(models_dir, "aligners", "silero_vad_v6.onnx")
            os.makedirs(os.path.dirname(aligner_asset), exist_ok=True)
            with open(aligner_asset, "wb") as f:
                f.write(b"0" * 120_000)
            self.assertTrue(asr_sync._check_silero_cached(models_dir))

    def test_zero_long_dashes_in_touched_files(self):
        touched = [
            "src/engine/telemetry_service.py",
            "src/engine/support_service.py",
            "src/engine/preferences.py",
            "src/gui/dialogs/settings_tabs/support_about_tabs.py",
            "src/gui/dialogs/settings_dialog.py",
            "src/startup/crash_report.py",
            "src/gui/dialogs/telemetry_popup.py",
            "src/gui/controllers/background_lifecycle_controller.py",
            "setupfiles/asr_sync.py",
            "run_tests.py",
            ".github/workflows/app_ci.yml",
            "tests/test_point22_telemetry_support_and_ci_gate.py",
        ]
        for rel in touched:
            full = os.path.join(REPO_ROOT, rel)
            with open(full, encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("\u2013", text, f"Forbidden en-dash in {rel}")
            self.assertNotIn("\u2014", text, f"Forbidden em-dash in {rel}")


class TestConsentDialogsAndLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def _make_engine(self, lang="en"):
        prefs = {"gui_lang": lang}
        os_doc = _FakeOSDoc(tempfile.mkdtemp(prefix="bw_p22_"), user_prefs={})
        eng = MagicMock()
        eng.os_doc = os_doc
        eng.load_preferences.side_effect = lambda: dict(prefs)
        eng.save_preferences.side_effect = lambda d: prefs.update(d)
        return eng

    def test_telemetry_popup_timer_cancel_lang_switch_and_narrow_clamp(self):
        from PySide6.QtCore import QRect
        from gui.dialogs.telemetry_popup import TelemetryPopup
        from gui.dialogs.crash_report_dialog import CrashReportConsentDialog

        eng = self._make_engine("en")
        fake_screen = MagicMock()
        fake_screen.availableGeometry.return_value = QRect(0, 0, 500, 720)
        with patch("gui.dialogs.telemetry_popup.QGuiApplication.primaryScreen", return_value=fake_screen), \
             patch.object(TelemetryPopup, "screen", return_value=fake_screen):
            dlg = TelemetryPopup(eng)
            self.assertLessEqual(dlg.width(), 460)
            dlg._on_lang_selected("pl")
            self.assertEqual(eng.load_preferences()["gui_lang"], "pl")
            dlg.show()
            self._app.processEvents()
            # Trigger animated disable-all timer, then close mid-animation
            dlg._on_no(immediate=False)
            self.assertTrue(dlg._disable_all_timer.isActive())
            dlg.close()
            self.assertFalse(dlg._disable_all_timer.isActive())
            self.assertIs(eng.os_doc.get_telemetry_pref("telemetry_opt_in"), False)
            self.assertIs(eng.os_doc.get_telemetry_pref("auto_crash_report"), False)
            self._app.processEvents()

        # Verify CrashReportConsentDialog save path
        eng2 = self._make_engine("en")
        cr = CrashReportConsentDialog(eng2)
        cr._on_yes()
        self.assertIs(eng2.os_doc.get_telemetry_pref("auto_crash_report"), True)

    def test_check_telemetry_refreshes_main_window_language_after_consent(self):
        from gui.controllers.background_lifecycle_controller import BackgroundLifecycleController

        prefs = {"gui_lang": "en"}
        os_doc = _FakeOSDoc(tempfile.mkdtemp(prefix="bw_p22_lc_"), user_prefs={"telemetry_opt_in": None})
        eng = MagicMock()
        eng.os_doc = os_doc
        eng.load_preferences.side_effect = lambda: dict(prefs)

        class _FakePopup:
            def __init__(self, _engine, parent=None):
                pass
            def exec(self):
                prefs["gui_lang"] = "de"
                return 1

        win = MagicMock()
        win.lang = "en"
        win._is_closing = False
        win.engine = eng
        win.isVisible.return_value = True

        with patch("gui.main_window.TelemetryPopup", _FakePopup):
            BackgroundLifecycleController(win).check_telemetry()
        win.rebuild_ui_for_scale.assert_called_once()

    def test_support_clipboard_temp_lifecycle_remove_fail_inflight_and_success(self):
        from PySide6.QtWidgets import QWidget
        from gui.dialogs.settings_tabs.support_about_tabs import SupportAboutTabsMixin
        from gui.utils import _txt

        class _Host(SupportAboutTabsMixin, QWidget):
            TAB_SUPPORT = 7

            def __init__(self, eng):
                super().__init__()
                self.engine = eng
                self._temp_clipboard_images = []
                self._inflight_support_attachments = set()

            def txt(self, key, default=None, **kwargs):
                return _txt("en", key, default=default, **kwargs)

            def _register_search_entry(self, *args, **kwargs):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            eng = self._make_engine("en")
            host = _Host(eng)
            page = host._build_page_support({})
            host.input_support_title.setText("Crash on export")
            host.input_support_body.setPlainText("Steps to repro")

            f_rm = os.path.join(tmp, "rm.png")
            f_send = os.path.join(tmp, "send.png")
            f_new = os.path.join(tmp, "new_draft.png")
            for fp in (f_rm, f_send, f_new):
                with open(fp, "wb") as f:
                    f.write(b"png")

            # 1. Removing a non-in-flight temp screenshot deletes it immediately
            host._temp_clipboard_images.extend([f_rm, f_send])
            host.support_attachments.extend([f_rm, f_send])
            host._render_attachments_fn()
            card_rm = host.l_attachments_list.itemAt(0).widget()
            card_rm.removeRequested.emit(f_rm)
            self.assertFalse(os.path.exists(f_rm))
            self.assertNotIn(f_rm, host._temp_clipboard_images)
            self.assertTrue(os.path.exists(f_send))

            # 2. Failed upload keeps temp screenshot intact for retry
            with patch("engine.support_service.submit_support_report", return_value=(False, "offline")), \
                 patch("gui.dialogs.settings_dialog.CustomMsgBox") as mock_box:
                mock_box.return_value.exec.return_value = 0
                host.btn_send_report.click()
                deadline = time.time() + 3.0
                while not host.btn_send_report.isEnabled() and time.time() < deadline:
                    self._app.processEvents()
                    time.sleep(0.01)
            self.assertTrue(os.path.exists(f_send))
            self.assertIn(f_send, host._temp_clipboard_images)
            self.assertNotIn(f_send, host._inflight_support_attachments)

            # 3. In-flight upload protects f_send from removal, then success deletes ONLY f_send (keeps f_new)
            started = threading.Event()
            release = threading.Event()

            def _slow_submit(**_kw):
                started.set()
                release.wait(timeout=3.0)
                return True, "ok"

            with patch("engine.support_service.submit_support_report", side_effect=_slow_submit):
                host.btn_send_report.click()
                self.assertTrue(started.wait(timeout=2.0))
                self.assertIn(f_send, host._inflight_support_attachments)
                # Simulate user pasting a second-draft screenshot mid-upload
                host._temp_clipboard_images.append(f_new)
                host.support_attachments.append(f_new)
                # Attempting to remove f_send while in-flight must NOT unlink it on disk
                host._render_attachments_fn()
                emitted_inflight_remove = False
                for idx in range(host.l_attachments_list.count()):
                    w = host.l_attachments_list.itemAt(idx).widget()
                    if getattr(w, "image_path", None) == f_send:
                        w.removeRequested.emit(f_send)
                        emitted_inflight_remove = True
                        break
                self.assertTrue(emitted_inflight_remove)
                self.assertTrue(os.path.exists(f_send))
                self.assertIn(f_send, host._temp_clipboard_images)
                release.set()

                deadline = time.time() + 3.0
                while not host.btn_send_report.isEnabled() and time.time() < deadline:
                    self._app.processEvents()
                    time.sleep(0.01)

            self.assertFalse(os.path.exists(f_send))
            self.assertNotIn(f_send, host._temp_clipboard_images)
            self.assertNotIn(f_send, host._inflight_support_attachments)
            self.assertTrue(os.path.exists(f_new))
            self.assertIn(f_new, host._temp_clipboard_images)
            self.assertIn(f_new, host.support_attachments)

            page.deleteLater()
            host.deleteLater()
            self._app.processEvents()

    def test_all_11_locales_zero_emojis_and_zero_long_dashes(self):
        files = sorted(glob.glob(os.path.join(SRC_DIR, "i18n", "*.json")))
        self.assertEqual(len(files), 11)
        emoji_re = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF]")
        with open(os.path.join(SRC_DIR, "i18n", "en.json"), encoding="utf-8") as fh:
            en_keys = set(json.load(fh).keys())
        for fp in files:
            with open(fp, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(set(data.keys()), en_keys, f"Key mismatch in {fp}")
            for k, v in data.items():
                if isinstance(v, str):
                    self.assertNotIn("\u2013", v, f"en-dash in {fp}:{k}")
                    self.assertNotIn("\u2014", v, f"em-dash in {fp}:{k}")
                    self.assertIsNone(emoji_re.search(v), f"emoji in {fp}:{k}")


class TestRunnerAndCIGate(unittest.TestCase):
    def test_run_tests_list_and_changed_workflow_mapping(self):
        res = subprocess.run(
            [sys.executable, os.path.join(REPO_ROOT, "run_tests.py"), "--list"],
            cwd=REPO_ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("tests/test_point22_telemetry_support_and_ci_gate.py", res.stdout)

        import run_tests
        all_files = sorted(glob.glob(os.path.join(REPO_ROOT, "tests", "test_*.py")))
        fake_git = types.SimpleNamespace(stdout=" M .github/workflows/app_ci.yml\n M run_tests.py\n")
        with patch.object(run_tests.subprocess, "run", return_value=fake_git):
            selected = [os.path.basename(p) for p in run_tests._discover_changed_test_files(all_files)]
        self.assertIn("test_point22_telemetry_support_and_ci_gate.py", selected)
        self.assertIn("test_s6b_beta_channel_ci_intel_mac.py", selected)
        self.assertIn("test_point20_installer_launchers_and_setup_cleanup.py", selected)

    def test_all_workflows_valid_yaml_and_app_ci_gates(self):
        wf_dir = os.path.join(REPO_ROOT, ".github", "workflows")
        for name in ("app_ci.yml", "build-installer.yml", "installer_test.yml", "sync-website.yml"):
            with open(os.path.join(wf_dir, name), encoding="utf-8") as fh:
                raw = fh.read()
            parsed = yaml.safe_load(raw)
            self.assertIsInstance(parsed, dict, f"Invalid YAML in {name}")
            self.assertIn("concurrency", parsed, f"Missing concurrency in {name}")

        with open(os.path.join(wf_dir, "app_ci.yml"), encoding="utf-8") as fh:
            app_ci = fh.read()
        self.assertIn("feature_version=(3, 8)", app_ci)
        self.assertIn("i18n", app_ci)
        self.assertIn("run_tests.py --workers 4", app_ci)
        self.assertIn("build_website_docs.py --check", app_ci)
        self.assertIn("psutil", app_ci)
        self.assertIn("docs/guide/**", app_ci)
        self.assertIn("ubuntu-22.04", app_ci)
        self.assertIn("windows-latest", app_ci)
        self.assertIn("macos-latest", app_ci)
        self.assertIn("ffmpeg-7.1.1-essentials_build.zip", app_ci)
        self.assertIn("huggingface_hub", app_ci)
        self.assertIn("faster-whisper", app_ci)


if __name__ == "__main__":
    unittest.main()
