#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: pending_update.py
ROLE: Early Startup Guard (Point 21 - Stdlib-Only, Python 3.8+ Parseable)
DESCRIPTION:
Runs BEFORE osdoc, PySide6, numpy, engine, or gui are imported.
If a previous session staged an update in temp/pending_update/pending_update.json
and was killed before the exit handoff completed, applies it cleanly before any
app DLLs are mapped into memory.
Fast path (< 1ms) when no pending update manifest exists.
"""

import json
import os
import subprocess
import sys
import time

PENDING_UPDATE_FILENAME = "pending_update.json"
PENDING_UPDATE_LOCK_FILENAME = "pending_update.lock"

_NON_PYTHON_HOST_EXES = (
    "resolve",
    "resolve.exe",
    "fuscript",
    "fuscript.exe",
    "fscript",
    "fscript.exe",
    "badwords",
    "badwords.exe",
)


def _is_non_python_host_exe(exe_path):
    if not exe_path or not isinstance(exe_path, str):
        return True
    return os.path.basename(exe_path).lower() in _NON_PYTHON_HOST_EXES


def _resolve_python_executable(src_dir, install_dir):
    """
    Resolve a real Python interpreter suitable for running updater.py.
    Prefers BadWords' own venv Python over sys.executable so embedded Resolve
    hosts (Resolve.exe / fuscript.exe) or native launchers never get invoked.
    """
    try:
        from startup import env_guard
        for root in (install_dir, src_dir):
            cand = env_guard.find_venv_python(root)
            if cand and os.path.isfile(cand) and not _is_non_python_host_exe(cand):
                return cand
    except Exception:
        pass

    is_win = (os.name == "nt" or sys.platform == "win32")
    for root in (install_dir, src_dir):
        if is_win:
            cands = (os.path.join(root, "venv", "Scripts", "python.exe"),)
        else:
            cands = (
                os.path.join(root, "venv", "bin", "python3"),
                os.path.join(root, "venv", "bin", "python"),
            )
        for cand in cands:
            if os.path.isfile(cand) and not _is_non_python_host_exe(cand):
                return cand

    if sys.executable and not _is_non_python_host_exe(sys.executable):
        return sys.executable
    return None


def _resolve_install_dir(src_dir):
    abs_src = os.path.abspath(src_dir)
    if os.path.basename(abs_src) == "src":
        return os.path.dirname(abs_src)
    return abs_src


def _is_dev_git_repo(install_dir):
    parent_dir = os.path.dirname(install_dir)
    return (
        os.path.exists(os.path.join(install_dir, ".git"))
        or os.path.exists(os.path.join(parent_dir, ".git"))
    )


def _is_pid_alive(pid):
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False
    # Treat Linux zombie/dead processes (not yet reaped by parent) as exited.
    stat_path = "/proc/{}/stat".format(pid)
    if os.path.isfile(stat_path):
        try:
            with open(stat_path, "r", encoding="utf-8", errors="ignore") as sf:
                raw = sf.read()
            rparen = raw.rfind(")")
            if rparen != -1:
                rest = raw[rparen + 1:].lstrip()
                if rest and rest[0] in ("Z", "X"):
                    return False
        except Exception:
            pass
    return True


def _read_lock_pid(lock_path):
    try:
        with open(lock_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return int(data.get("pid") or 0)
    except Exception:
        pass
    return 0


def _wait_for_active_lock(lock_path, timeout_s=30.0):
    if not os.path.isfile(lock_path):
        return
    deadline = time.monotonic() + float(timeout_s)
    my_pid = os.getpid()
    while time.monotonic() < deadline:
        if not os.path.isfile(lock_path):
            return
        holder_pid = _read_lock_pid(lock_path)
        if holder_pid <= 0 or holder_pid == my_pid or not _is_pid_alive(holder_pid):
            return
        time.sleep(0.15)


def apply_pending_update_if_present(src_dir):
    """
    Checks for a staged update manifest before any third-party imports run.
    Returns True if a staged updater run succeeded and applied the update.
    """
    # INVARIANT (Point 21): Must remain 100% stdlib-only and Python 3.8+ parseable.
    # Runs before PySide6/numpy/engine/gui imports so no DLLs or sys.modules are locked.
    if not src_dir:
        return False
    install_dir = _resolve_install_dir(src_dir)
    if _is_dev_git_repo(install_dir):
        return False

    pending_dir = os.path.join(install_dir, "temp", "pending_update")
    manifest_path = os.path.join(pending_dir, PENDING_UPDATE_FILENAME)
    if not os.path.isfile(manifest_path):
        return False

    lock_path = os.path.join(pending_dir, PENDING_UPDATE_LOCK_FILENAME)
    _wait_for_active_lock(lock_path, timeout_s=30.0)

    # Re-check after waiting: detached exit updater may have finished and removed manifest.
    if not os.path.isfile(manifest_path):
        return False

    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
    except Exception:
        return False

    if not isinstance(manifest, dict):
        return False

    updater_script = manifest.get("updater_script")
    extracted_root = manifest.get("extracted_root")
    stage_dir = manifest.get("stage_dir")
    if not isinstance(updater_script, str) or not os.path.isfile(updater_script):
        return False
    if not (
        (isinstance(extracted_root, str) and os.path.isdir(extracted_root))
        or (isinstance(stage_dir, str) and os.path.isdir(stage_dir))
    ):
        return False

    sp_kwargs = {}
    if os.name == "nt":
        sp_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        sp_kwargs["startupinfo"] = si

    py_exe = _resolve_python_executable(src_dir, install_dir)
    if not py_exe:
        try:
            sys.stderr.write(
                "[BadWords] Pending update found, but no valid Python interpreter "
                "could be resolved (refusing to invoke non-Python host executable).\n"
            )
        except Exception:
            pass
        return False

    cmd = [
        py_exe,
        updater_script,
        "--install-dir", install_dir,
        "--apply-staged", manifest_path,
        "--wait-pid", "0",
    ]
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=600,
            **sp_kwargs
        )
        return res.returncode == 0
    except Exception:
        return False
