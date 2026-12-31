#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: telemetry_service.py
ROLE: Core Engine Telemetry Service (Point 22)
DESCRIPTION:
Pure stdlib (plus optional certifi CA bundle) anonymous telemetry service for
PostHog capture pings. Zero Qt imports and zero heavy HTTP dependencies.
"""

import json
import os
import ssl
import threading
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple, Union

# INVARIANT (Point 22): Telemetry pings require explicit telemetry_opt_in consent,
# send at most once per BadWords VERSION, suppress outbound HTTP in DEV checkouts
# (.git or BADWORDS_DEV=1, unless allow_dev=True or BADWORDS_FORCE_TELEMETRY_SEND=1),
# and use stdlib urllib.request with verified TLS (certifi -> system CA store).

LEGACY_DEV_UUID = "762c22f5-0dbe-8238-43d4-31c0d0d33d5a"
DEFAULT_POSTHOG_HOST = "https://eu.i.posthog.com"

_GUARD_LOCK = threading.Lock()


def is_telemetry_opted_in(val: Any) -> bool:
    """Return True only when telemetry_opt_in represents explicit user consent."""
    if isinstance(val, bool):
        return val
    return val in ("True", "true", 1, "1")


def is_dev_environment(os_doc: Any = None) -> bool:
    """Return True when running from a DEV checkout or with BADWORDS_DEV=1."""
    if os.environ.get("BADWORDS_FORCE_INSTALLED") == "1":
        return False
    if os.environ.get("BADWORDS_DEV") == "1":
        return True
    if os_doc is not None and bool(getattr(os_doc, "is_dev_mode", False)):
        return True

    install_dir = getattr(os_doc, "install_dir", None) if os_doc is not None else None
    if install_dir and isinstance(install_dir, (str, os.PathLike)):
        base = os.path.abspath(install_dir)
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parent = os.path.dirname(base)
    return os.path.exists(os.path.join(base, ".git")) or os.path.exists(os.path.join(parent, ".git"))


def resolve_install_type(
    last_ping: Optional[str],
    home_dir: Optional[str],
    app_name: str,
    current_version: str,
    write_marker: bool = True,
) -> str:
    """Identify whether this ping represents a 'New Install' or 'Update' via home marker."""
    app_clean = (app_name or "badwords").lower().replace(" ", "")
    global_marker = os.path.join(home_dir, f".{app_clean}_installed") if home_dir else ""

    if not last_ping:
        if global_marker and os.path.exists(global_marker):
            return "Update"
        if write_marker and global_marker:
            try:
                with open(global_marker, "w", encoding="utf-8") as fh:
                    fh.write(str(current_version))
            except Exception:
                pass
        return "New Install"

    if write_marker and global_marker and not os.path.exists(global_marker):
        try:
            with open(global_marker, "w", encoding="utf-8") as fh:
                fh.write(str(current_version))
        except Exception:
            pass
    return "Update"


def build_telemetry_payload(
    event_name: str,
    uuid_str: str,
    current_version: str,
    os_type: str,
    install_type: str,
    allow_geo: bool,
    api_key: str,
    app_name: str = "BadWords",
    is_dev_env: bool = False,
) -> Dict[str, Any]:
    """Build PostHog capture payload preserving top-level and property distinct_id."""
    safe_uuid = uuid_str or "unknown"
    safe_app = app_name or "BadWords"
    properties: Dict[str, Any] = {
        "distinct_id": safe_uuid,
        "app_name": safe_app,
        "$app_name": safe_app,
        "version": current_version,
        "$app_version": current_version,
        "os": os_type,
        "install_type": install_type,
        "$lib": "urllib_python",
    }
    if not allow_geo:
        properties["$geoip_disable"] = True
    if is_dev_env or safe_uuid == LEGACY_DEV_UUID:
        properties["is_dev_env"] = True

    return {
        "api_key": api_key,
        "event": event_name,
        "distinct_id": safe_uuid,
        "properties": properties,
    }


def build_ssl_context() -> ssl.SSLContext:
    """Create a verified TLS context using certifi when available, else system CA store."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def post_telemetry_payload(
    payload: Dict[str, Any],
    host: str = DEFAULT_POSTHOG_HOST,
    timeout: int = 10,
) -> Tuple[bool, Union[int, str]]:
    """POST telemetry JSON payload to PostHog /capture/ using stdlib urllib.request."""
    base_host = (host or DEFAULT_POSTHOG_HOST).rstrip("/")
    url = f"{base_host}/capture/"
    data = json.dumps(payload).encode("utf-8")
    # Omit User-Agent and send Accept: */* to avoid Cloudflare edge blocks.
    headers = {
        "Content-Type": "application/json",
        "Accept": "*/*",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    ctx = build_ssl_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as response:
            code = response.getcode()
            if code == 200:
                return True, code
            return False, code
    except urllib.error.HTTPError as he:
        return False, he.code
    except Exception as exc:
        return False, str(exc)


def _get_loggers():
    try:
        from osdoc import log_info, log_error
        return log_info, log_error
    except Exception:
        return (lambda _msg: None), (lambda _msg: None)


def send_telemetry_ping_async(
    engine: Any,
    event_name: str = "app_started",
    allow_dev: bool = False,
) -> Optional[threading.Thread]:
    """
    Asynchronously send a single telemetry ping per version after verifying consent,
    DEV suppression, API key presence, and concurrency guard.
    Returns the spawned daemon Thread, or None if skipped.
    """
    import config

    log_info, log_error = _get_loggers()
    os_doc = getattr(engine, "os_doc", None)
    if os_doc is None:
        return None

    try:
        opt_in = os_doc.get_telemetry_pref("telemetry_opt_in")
        if not is_telemetry_opted_in(opt_in):
            log_info("Telemetry: Waiting for user consent or consent declined.")
            return None

        current_version = getattr(config, "VERSION", "Unknown")
        last_ping = os_doc.get_telemetry_pref("last_pinged_version")
        if last_ping == current_version:
            log_info(f"Telemetry: Ping for version {current_version} already sent. Skipping.")
            return None

        dev_env = is_dev_environment(os_doc)
        if dev_env and not allow_dev and os.environ.get("BADWORDS_FORCE_TELEMETRY_SEND") != "1":
            log_info("Telemetry: Suppressing outbound ping in DEV environment.")
            return None

        api_key = getattr(config, "POSTHOG_API_KEY", "")
        if not api_key or "TUTAJ_WKLEISZ" in api_key:
            log_info("Telemetry skip: Default/Empty API Key in config.")
            return None

        with _GUARD_LOCK:
            if getattr(engine, "_telemetry_pinging", False):
                log_info("Telemetry: Ping attempt already in progress. Skipping duplicate thread.")
                return None
            engine._telemetry_pinging = True

        app_name = getattr(config, "APP_NAME", "BadWords")
        host = getattr(config, "POSTHOG_HOST", DEFAULT_POSTHOG_HOST)
        home_dir = getattr(os_doc, "home_dir", "")
        os_type = getattr(os_doc, "os_type", "unknown")
        uuid_str = os_doc.get_telemetry_pref("analytics_uuid") or "unknown"
        allow_geo = is_telemetry_opted_in(os_doc.get_telemetry_pref("telemetry_allow_geo"))

        install_type = resolve_install_type(
            last_ping=last_ping,
            home_dir=home_dir,
            app_name=app_name,
            current_version=current_version,
            write_marker=False,
        )

        payload = build_telemetry_payload(
            event_name=event_name,
            uuid_str=uuid_str,
            current_version=current_version,
            os_type=os_type,
            install_type=install_type,
            allow_geo=allow_geo,
            api_key=api_key,
            app_name=app_name,
            is_dev_env=dev_env,
        )
        if payload["properties"].get("is_dev_env"):
            log_info("Telemetry: DEV environment recognized; ping flagged with is_dev_env.")

        def _ping_thread():
            try:
                ok, detail = post_telemetry_payload(payload, host=host, timeout=10)
                if ok and detail == 200:
                    os_doc.set_telemetry_pref("last_pinged_version", current_version)
                    if not dev_env and home_dir:
                        app_clean = (app_name or "badwords").lower().replace(" ", "")
                        global_marker = os.path.join(home_dir, f".{app_clean}_installed")
                        if not os.path.exists(global_marker):
                            try:
                                with open(global_marker, "w", encoding="utf-8") as fh:
                                    fh.write(str(current_version))
                            except Exception:
                                pass
                    log_info(f"Telemetry ping sent successfully ({install_type} - {current_version}).")
                else:
                    log_error(f"Telemetry ping failed with HTTP result: {detail}")
            except Exception as exc:
                log_error(f"Telemetry ping HTTP request failed: {exc}")
            finally:
                with _GUARD_LOCK:
                    engine._telemetry_pinging = False

        th = threading.Thread(target=_ping_thread, name="BadWords-TelemetryPing", daemon=True)
        th.start()
        return th
    except Exception as exc:
        with _GUARD_LOCK:
            engine._telemetry_pinging = False
        log_error(f"Telemetry initialization failed: {exc}")
        return None
