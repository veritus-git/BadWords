#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
DaVinci Resolve Utility script template for BadWords.
Placeholder __BADWORDS_INSTALL_DIR__ is replaced with the BadWords install path.

Runs as a pure-stdlib entrypoint inside DaVinci Resolve's host Python (any
3.8 - 3.15+ minor version):
- Never loads BadWords's venv site-packages into Resolve (zero CPython/Qt6/CUDA
  ABI conflicts even when Resolve uses Python 3.15 and BadWords uses 3.12).
- Starts an isolated BadWords process in its own venv/binary.
- Hosts the pure-stdlib Python Bridge inside Resolve so DaVinci Resolve Studio
  with External Scripting disabled (or host Python mismatch) and Resolve Free
  (< 21.1) connect automatically over the Bridge IPC protocol.
"""

import builtins
import importlib.util
import os
import subprocess
import sys

for _k in ("resolve", "bmd", "fusion", "fu"):
    if _k in globals() and globals()[_k] is not None:
        setattr(builtins, _k, globals()[_k])
    elif _k in locals() and locals()[_k] is not None:
        setattr(builtins, _k, locals()[_k])

INSTALL_DIR = r"""__BADWORDS_INSTALL_DIR__"""
MAIN_SCRIPT = ""

for _main_cand in (
    os.path.join(INSTALL_DIR, "main.py"),
    os.path.join(INSTALL_DIR, "src", "main.py"),
    os.path.join(os.path.dirname(INSTALL_DIR), "main.py"),
    os.path.join(os.path.dirname(INSTALL_DIR), "src", "main.py"),
):
    if os.path.isfile(_main_cand):
        MAIN_SCRIPT = _main_cand
        break

if not MAIN_SCRIPT:
    MAIN_SCRIPT = os.path.join(INSTALL_DIR, "main.py")


def _clean_env(extra_env=None):
    """Return an isolated subprocess environment stripped of host/Conda Python variables."""
    env = os.environ.copy()
    env["BADWORDS_EMBEDDED"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    if extra_env:
        env.update(extra_env)
    for _var in (
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONEXECUTABLE",
        "__PYVENV_LAUNCHER__",
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
        "CONDA_DEFAULT_ENV",
        "CONDA_PYTHON_EXE",
        "CONDA_SHLVL",
        "CONDA_EXE",
    ):
        env.pop(_var, None)

    _bad_tokens = ("resolve", "conda", "miniconda", "anaconda")
    if sys.platform.startswith("linux") and "LD_LIBRARY_PATH" in env:
        clean_paths = [
            p for p in env["LD_LIBRARY_PATH"].split(os.pathsep)
            if p and not any(tok in p.lower() for tok in _bad_tokens)
        ]
        if clean_paths:
            env["LD_LIBRARY_PATH"] = os.pathsep.join(clean_paths)
        else:
            env.pop("LD_LIBRARY_PATH", None)
    elif sys.platform == "darwin":
        for _dyld_var in ("DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
            if _dyld_var in env:
                clean_paths = [
                    p for p in env[_dyld_var].split(os.pathsep)
                    if p and not any(tok in p.lower() for tok in _bad_tokens)
                ]
                if clean_paths:
                    env[_dyld_var] = os.pathsep.join(clean_paths)
                else:
                    env.pop(_dyld_var, None)
    return env


def _launch_external(extra_env=None):
    """Launch BadWords in its own isolated external process and return its Popen handle."""
    clean_env = _clean_env(extra_env=extra_env)
    cwd = os.path.dirname(MAIN_SCRIPT) if (MAIN_SCRIPT and os.path.isfile(MAIN_SCRIPT)) else INSTALL_DIR
    if not os.path.isdir(cwd):
        cwd = os.path.dirname(INSTALL_DIR)

    sp_kwargs = {}
    if sys.platform.startswith("win"):
        sp_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    if sys.platform == "darwin":
        for _app_cand in (
            os.path.expanduser("~/Applications/BadWords.app"),
            "/Applications/BadWords.app",
        ):
            if os.path.isdir(_app_cand):
                try:
                    proc = subprocess.Popen(["open", "-n", "-W", _app_cand, "--args", "--embedded"], env=clean_env)
                    print("[BadWords] Launched macOS app bundle:", _app_cand)
                    return proc
                except Exception:
                    pass

    for cand in (
        os.path.join(INSTALL_DIR, "BadWords"),
        os.path.join(os.path.dirname(INSTALL_DIR), "BadWords"),
        os.path.join(INSTALL_DIR, "BadWords.exe"),
        os.path.join(os.path.dirname(INSTALL_DIR), "BadWords.exe"),
    ):
        if os.path.isfile(cand) and (sys.platform.startswith("win") or os.access(cand, os.X_OK)):
            try:
                proc = subprocess.Popen([cand, "--embedded"], env=clean_env, cwd=cwd, **sp_kwargs)
                print("[BadWords] Launched standalone binary:", cand)
                return proc
            except Exception:
                pass

    py_cands = (
        os.path.join(INSTALL_DIR, "venv", "Scripts", "pythonw.exe"),
        os.path.join(INSTALL_DIR, "venv", "Scripts", "python.exe"),
        os.path.join(os.path.dirname(INSTALL_DIR), "venv", "Scripts", "pythonw.exe"),
        os.path.join(os.path.dirname(INSTALL_DIR), "venv", "Scripts", "python.exe"),
        os.path.join(INSTALL_DIR, "venv", "bin", "python3"),
        os.path.join(INSTALL_DIR, "venv", "bin", "python"),
        os.path.join(os.path.dirname(INSTALL_DIR), "venv", "bin", "python3"),
        os.path.join(os.path.dirname(INSTALL_DIR), "venv", "bin", "python"),
    )
    py_bin = next((p for p in py_cands if os.path.isfile(p)), None)
    if py_bin and os.path.isfile(MAIN_SCRIPT):
        proc = subprocess.Popen([py_bin, MAIN_SCRIPT, "--embedded"], env=clean_env, cwd=cwd, **sp_kwargs)
        print("[BadWords] Launched external venv process:", MAIN_SCRIPT)
        return proc

    print(
        "[BadWords] BadWords environment not found. Please run the BadWords installer: "
        "https://github.com/veritus-git/BadWords/releases/latest"
    )
    return None


def _detect_venv_version():
    for _v_base in (INSTALL_DIR, os.path.dirname(INSTALL_DIR)):
        _cfg = os.path.join(_v_base, "venv", "pyvenv.cfg")
        if os.path.isfile(_cfg):
            try:
                with open(_cfg, "r", encoding="utf-8") as _f:
                    for _l in _f:
                        if "=" not in _l:
                            continue
                        _key, _val = _l.split("=", 1)
                        if _key.strip().lower() in ("version", "version_info"):
                            _p = [int(x) for x in _val.strip().split(".")[:2] if x.isdigit()]
                            if len(_p) == 2:
                                return tuple(_p)
                            break
            except Exception:
                pass
    return None


def _resolve_host_objects():
    res_obj = globals().get("resolve") or locals().get("resolve") or getattr(builtins, "resolve", None)
    fu_obj = (
        globals().get("fusion")
        or globals().get("fu")
        or locals().get("fusion")
        or locals().get("fu")
        or getattr(builtins, "fusion", None)
        or getattr(builtins, "fu", None)
    )
    bmd_obj = globals().get("bmd") or locals().get("bmd") or getattr(builtins, "bmd", None)

    if res_obj is None and fu_obj is not None:
        try:
            get_res = getattr(fu_obj, "GetResolve", None)
            if callable(get_res):
                res_obj = get_res()
        except Exception:
            pass
    if res_obj is None and bmd_obj is not None:
        try:
            sc_app = getattr(bmd_obj, "scriptapp", None)
            if callable(sc_app):
                res_obj = sc_app("Resolve")
        except Exception:
            pass
    if fu_obj is None and res_obj is not None:
        try:
            fu_fn = getattr(res_obj, "Fusion", None)
            if callable(fu_fn):
                fu_obj = fu_fn()
        except Exception:
            pass
    return res_obj, fu_obj, bmd_obj


def _find_py_bridge_script():
    for _cand in (
        os.path.join(INSTALL_DIR, "api", "resolve_py_bridge.py"),
        os.path.join(INSTALL_DIR, "src", "api", "resolve_py_bridge.py"),
        os.path.join(os.path.dirname(INSTALL_DIR), "api", "resolve_py_bridge.py"),
        os.path.join(os.path.dirname(INSTALL_DIR), "src", "api", "resolve_py_bridge.py"),
    ):
        if os.path.isfile(_cand):
            return _cand
    return None


def _print_bridge_fallback_notice():
    print(
        "[BadWords] Python Bridge unavailable; launching standalone BadWords app. "
        "Note: On DaVinci Resolve Studio, ensure 'External scripting using: Local' is enabled in "
        "Resolve Preferences -> System -> General. On Resolve Free 21.1+ (or if native scripting is unavailable), "
        "run 'Workspace -> Scripts -> BadWords Bridge' inside DaVinci Resolve."
    )


def main():
    _venv_ver = _detect_venv_version()
    _host_ver = sys.version_info[:2]
    _venv_str = f"{_venv_ver[0]}.{_venv_ver[1]}" if _venv_ver else "unknown"
    print(
        f"[BadWords] Host Python ({_host_ver[0]}.{_host_ver[1]}) -> isolated venv Python ({_venv_str})."
    )

    _res_obj, _fu_obj, _bmd_obj = _resolve_host_objects()
    _bridge_path = _find_py_bridge_script()
    _script_dir = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else None

    if (_res_obj is not None or _fu_obj is not None) and _bridge_path:
        try:
            _spec = importlib.util.spec_from_file_location("badwords_resolve_py_bridge", _bridge_path)
            if _spec is None or _spec.loader is None:
                raise RuntimeError(f"Could not create module spec for {_bridge_path}")
            _mod = importlib.util.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
            _mod.serve_resolve_python_bridge(
                resolve=_res_obj,
                fusion=_fu_obj,
                bmd=_bmd_obj,
                install_dir=INSTALL_DIR,
                script_dir=_script_dir,
                launch_callback=lambda: _launch_external({"BADWORDS_PY_BRIDGE": "1"}),
            )
            return
        except Exception as _exc:
            print(f"[BadWords] Python Bridge startup error ({_exc}).")
            _print_bridge_fallback_notice()
            _launch_external()
            return

    if _res_obj is None and _fu_obj is None:
        print("[BadWords] DaVinci Resolve script globals not present; launching BadWords standalone...")
    else:
        _print_bridge_fallback_notice()
    _launch_external()


main()
