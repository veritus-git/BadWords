#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: updater_service.py
ROLE: Core Engine Module (Point 21 - Unified Update Service)
DESCRIPTION:
Single stdlib-only source of truth for in-app update orchestration:
- Concurrency protection across UpdateNotifyDialog, Settings General card, and Silent Auto-Update.
- Pending staged update manifest lookup/validation/cleanup (atomic tmp + os.replace writes).
- Verified SSL context builder (certifi when available, system CA store otherwise).
- Unified run_inline_updater_script() always staging updates (--stage-only) without live overwrites.
- Detached post-exit handoff (launch_staged_update_on_exit) using --apply-staged --wait-pid.
No Qt dependency.
"""

import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.request
from typing import Dict, List, Optional, Tuple

UPDATER_SCRIPT_GH = "https://raw.githubusercontent.com/veritus-git/BadWords/main/setupfiles/updater.py"
UPDATER_SCRIPT_GL = "https://gitlab.com/badwords/BadWords/-/raw/main/setupfiles/updater.py"
PENDING_UPDATE_FILENAME = "pending_update.json"
PENDING_UPDATE_LOCK_FILENAME = "pending_update.lock"

_update_lock = threading.Lock()
_update_in_progress = False

_handoff_lock = threading.Lock()
_handoff_launched = False


def _is_git_repo_dir(install_dir: str) -> bool:
    if not install_dir:
        return False
    abs_dir = os.path.abspath(install_dir)
    parent_dir = os.path.dirname(abs_dir)
    return os.path.exists(os.path.join(abs_dir, ".git")) or os.path.exists(os.path.join(parent_dir, ".git"))


def _hidden_subprocess_kwargs(is_win: bool) -> dict:
    kwargs = {}
    if is_win:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        kwargs["startupinfo"] = si
    return kwargs


def is_update_in_progress() -> bool:
    """Returns True while an in-app updater download/staging run is active."""
    with _update_lock:
        return bool(_update_in_progress)


def get_pending_update_dir(install_dir: str) -> str:
    """Returns the pending update staging directory (isolating .git dev workspaces)."""
    base = os.path.abspath(install_dir) if install_dir else os.getcwd()
    if _is_git_repo_dir(base):
        return os.path.join(base, ".dev_workspace", "temp", "pending_update")
    return os.path.join(base, "temp", "pending_update")


def get_pending_update_manifest_path(install_dir: str) -> str:
    """Returns the path to pending_update.json for install_dir."""
    return os.path.join(get_pending_update_dir(install_dir), PENDING_UPDATE_FILENAME)


def write_pending_update_manifest(install_dir: str, payload: Dict) -> str:
    """Atomically writes pending_update.json using a temporary file, fsync, and os.replace."""
    pending_dir = get_pending_update_dir(install_dir)
    os.makedirs(pending_dir, exist_ok=True)
    manifest_path = os.path.join(pending_dir, PENDING_UPDATE_FILENAME)
    tmp_path = f"{manifest_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, manifest_path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
    return manifest_path


def get_pending_update(install_dir: str) -> Optional[Dict]:
    """
    Loads and validates pending_update.json for install_dir.
    Returns the validated dict, or None if missing, corrupt, or stale.
    """
    if not install_dir:
        return None
    manifest_path = get_pending_update_manifest_path(install_dir)
    if not os.path.isfile(manifest_path):
        return None
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    version = str(data.get("version") or "").strip()
    updater_script = data.get("updater_script")
    if not version or not isinstance(updater_script, str) or not os.path.isfile(updater_script):
        return None
    extracted_root = data.get("extracted_root")
    stage_dir = data.get("stage_dir")
    has_payload_dir = (
        (isinstance(extracted_root, str) and os.path.isdir(extracted_root))
        or (isinstance(stage_dir, str) and os.path.isdir(stage_dir))
    )
    if not has_payload_dir:
        return None
    return data


def has_pending_update(install_dir: str) -> bool:
    """Returns True when a valid staged update is waiting on disk for install_dir."""
    return get_pending_update(install_dir) is not None


def clear_pending_update(install_dir: str) -> None:
    """Removes pending_update.json, lockfile, and any staged payload directory inside pending_dir."""
    if not install_dir:
        return
    pending_dir = os.path.abspath(get_pending_update_dir(install_dir))
    manifest_path = os.path.join(pending_dir, PENDING_UPDATE_FILENAME)
    lock_path = os.path.join(pending_dir, PENDING_UPDATE_LOCK_FILENAME)

    stage_dir = None
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                cand = data.get("stage_dir")
                if isinstance(cand, str) and cand.strip():
                    stage_dir = os.path.abspath(cand)
        except Exception:
            stage_dir = None
        try:
            os.remove(manifest_path)
        except Exception:
            pass

    if stage_dir and stage_dir.startswith(pending_dir + os.sep) and os.path.isdir(stage_dir):
        shutil.rmtree(stage_dir, ignore_errors=True)

    if os.path.isfile(lock_path):
        try:
            os.remove(lock_path)
        except Exception:
            pass


def resolve_venv_python(
    install_dir: str,
    is_win: bool,
    os_doc=None,
    prefer_console: bool = False,
) -> str:
    """Resolves the isolated venv Python executable for running updater.py."""
    venv_py = None
    if not prefer_console and os_doc is not None and callable(getattr(os_doc, "get_venv_python_path", None)):
        try:
            cand = os_doc.get_venv_python_path()
            if isinstance(cand, str) and cand and os.path.isfile(cand):
                venv_py = cand
        except Exception:
            venv_py = None

    if not venv_py and install_dir:
        if is_win:
            order = ("python.exe", "pythonw.exe") if prefer_console else ("pythonw.exe", "python.exe")
            for exe_name in order:
                cand = os.path.join(install_dir, "venv", "Scripts", exe_name)
                if os.path.isfile(cand):
                    venv_py = cand
                    break
        else:
            for exe_name in ("python3", "python"):
                cand = os.path.join(install_dir, "venv", "bin", exe_name)
                if os.path.isfile(cand):
                    venv_py = cand
                    break

    if not venv_py and prefer_console and os_doc is not None and callable(getattr(os_doc, "get_venv_python_path", None)):
        try:
            cand = os_doc.get_venv_python_path()
            if isinstance(cand, str) and cand and os.path.isfile(cand):
                venv_py = cand
        except Exception:
            venv_py = None

    if not venv_py or not os.path.isfile(venv_py):
        venv_py = sys.executable
    return venv_py


def build_verified_ssl_context() -> ssl.SSLContext:
    """Creates a verified SSLContext using certifi CA bundle when installed."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def run_inline_updater_script(
    install_dir: str,
    target_ver: str,
    is_win: bool,
    urls: Optional[List[str]] = None,
    os_doc=None,
    *,
    stage_only: bool = True,
    log_prefix: str = "[Updater]",
) -> Tuple[bool, str]:
    """
    Downloads, syntax-checks, and executes updater.py in a temporary file.

    Returns (success, error_message).
    """
    # INVARIANT (Point 21): All 3 in-app update paths (UpdateNotifyDialog, Settings General card,
    # Silent Auto-Update) MUST flow through this single function and MUST stage updates (--stage-only)
    # instead of overwriting live code/DLLs while BadWords is running.
    global _update_in_progress
    from osdoc import log_info, log_warn

    with _update_lock:
        if _update_in_progress:
            return (False, "An update is already in progress.")
        _update_in_progress = True

    tmp_script = None
    try:
        candidate_urls = list(urls) if urls else [UPDATER_SCRIPT_GH, UPDATER_SCRIPT_GL]
        ctx = build_verified_ssl_context()

        script_content = None
        syntax_failed = False
        for url in candidate_urls:
            try:
                with urllib.request.urlopen(url, timeout=20, context=ctx) as resp:
                    raw_bytes = resp.read()
            except Exception:
                continue
            if not raw_bytes:
                continue
            try:
                compile(raw_bytes, "<updater.py>", "exec")
            except SyntaxError as syn_err:
                syntax_failed = True
                try:
                    log_warn(f"{log_prefix} Rejected invalid updater script from {url}: {syn_err}")
                except Exception:
                    pass
                continue
            script_content = raw_bytes
            break

        if not script_content:
            if syntax_failed:
                return (False, "Could not download update script: failed syntax validation.")
            return (False, "Could not download update script from GitHub or GitLab.")

        fd, tmp_script = tempfile.mkstemp(suffix=".py", prefix="bw_update_")
        with os.fdopen(fd, "wb") as f:
            f.write(script_content)

        venv_py = resolve_venv_python(install_dir, is_win, os_doc=os_doc, prefer_console=False)

        sp_kwargs = {}
        if os_doc is not None and callable(getattr(os_doc, "get_subprocess_kwargs", None)):
            try:
                raw_kw = os_doc.get_subprocess_kwargs()
                if isinstance(raw_kw, dict):
                    sp_kwargs = dict(raw_kw)
            except Exception:
                sp_kwargs = {}
        if not sp_kwargs and is_win:
            sp_kwargs = _hidden_subprocess_kwargs(is_win=True)

        cmd = [venv_py, tmp_script, "--install-dir", install_dir]
        if target_ver and str(target_ver).strip():
            cmd.extend(["--version", str(target_ver).strip()])
        if stage_only:
            cmd.append("--stage-only")

        result = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            **sp_kwargs,
        )

        for line in (result.stdout or "").splitlines():
            log_info(f"{log_prefix} {line}")

        if result.returncode == 0:
            return (True, "")
        return (False, f"Exit code {result.returncode}")

    except subprocess.TimeoutExpired:
        return (False, "Timeout (>10 min) - update may still be running.")
    except Exception as e:
        return (False, str(e))
    finally:
        if tmp_script and os.path.exists(tmp_script):
            try:
                os.remove(tmp_script)
            except Exception:
                pass
        with _update_lock:
            _update_in_progress = False


def launch_staged_update_on_exit(
    install_dir: str,
    is_win: Optional[bool] = None,
    os_doc=None,
    relaunch: bool = False,
    wait_pid: Optional[int] = None,
) -> bool:
    """
    Spawns the detached updater.py --apply-staged process to swap files strictly
    after the current BadWords process exits. Returns True if spawned.
    """
    # INVARIANT (Point 21): Never overwrite live files or run pip while the main BadWords GUI
    # process holds DLLs; spawn detached updater.py --apply-staged with --wait-pid so the swap
    # happens strictly AFTER this process exits.
    global _handoff_launched

    if not install_dir:
        return False

    manifest = get_pending_update(install_dir)
    if manifest is None:
        return False

    with _handoff_lock:
        if _handoff_launched:
            return False

        # Never wait on a long-lived NLE host executable (e.g. DaVinci Resolve).
        exe_name = os.path.basename(sys.executable or "").lower()
        if exe_name in ("resolve", "resolve.exe"):
            try:
                from osdoc import log_info
                log_info("[Updater] Embedded Resolve host detected; deferring staged update to next launch.")
            except Exception:
                pass
            return False

        win_flag = (os.name == "nt") if is_win is None else bool(is_win)
        manifest_path = get_pending_update_manifest_path(install_dir)
        venv_py = resolve_venv_python(install_dir, win_flag, os_doc=os_doc, prefer_console=True)
        target_pid = os.getpid() if wait_pid is None else int(wait_pid)

        cmd = [
            venv_py,
            manifest["updater_script"],
            "--install-dir", install_dir,
            "--apply-staged", manifest_path,
            "--wait-pid", str(target_pid),
            "--wait-timeout", "30",
        ]
        if relaunch and os.environ.get("BADWORDS_EMBEDDED") != "1":
            cmd.append("--relaunch")

        popen_kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if win_flag:
            detached_flag = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            new_group_flag = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            no_win_flag = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            popen_kwargs["creationflags"] = detached_flag | new_group_flag | no_win_flag
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
            popen_kwargs["startupinfo"] = si
        else:
            popen_kwargs["start_new_session"] = True

        try:
            subprocess.Popen(cmd, **popen_kwargs)
            _handoff_launched = True
            try:
                from osdoc import log_info
                log_info(f"[Updater] Launched detached staged update handoff for v{manifest.get('version')}.")
            except Exception:
                pass
            return True
        except Exception as exc:
            try:
                from osdoc import log_error
                log_error(f"[Updater] Failed to launch detached staged update: {exc}")
            except Exception:
                pass
            return False
