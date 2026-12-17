#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: startup/env_guard.py
ROLE: Startup Environment Guard
DESCRIPTION:
Validates Python version compatibility, strips foreign Python/Conda site-packages
paths from sys.path, locates the isolated BadWords venv interpreter, and checks
required packages without importing heavy modules.
"""

import importlib.util
import os
import platform
import re
import sys

from startup import SUPPORTED_MAX_EXCL, SUPPORTED_MIN

HARD_REQUIRED = ("PySide6", "numpy")
SOFT_REQUIRED = ("onnxruntime", "anyascii", "num2words", "pypdf", "certifi", "huggingface_hub")
# S2B 4-tier policy: faster-whisper + av<19 (+ ctranslate2) are required on NvidiaCuda,
# VulkanGpu (Option 1 CPU fallback), and StandardCpu (primary cpu_fw); skipped ONLY on AppleSilicon.
# NVIDIA CUDA libraries are ONLY installed on NvidiaCuda (never on VulkanGpu/StandardCpu).
FASTER_WHISPER_REQUIRED = ("faster_whisper", "av")
MLX_REQUIRED = ("mlx", "mlx_whisper")
NVIDIA_REQUIRED = FASTER_WHISPER_REQUIRED  # legacy alias
PIP_NAMES = {
    "PySide6": "PySide6",
    "numpy": "numpy",
    "onnxruntime": "onnxruntime",
    "anyascii": "anyascii",
    "num2words": "num2words",
    "faster_whisper": "faster-whisper",
    "ctranslate2": "ctranslate2",
    "av": "av<19",
    "mlx": "mlx",
    "mlx_whisper": "mlx-whisper",
    "pypdf": "pypdf",
    "certifi": "certifi",
    "huggingface_hub": "huggingface_hub",
    "nvidia.cublas": "nvidia-cublas-cu12",
    "nvidia.cudnn": "nvidia-cudnn-cu12",
}


def is_macos_below_14_4(sys_plat=None, darwin_release=None, mac_ver=None):
    """Return True on macOS < 14.4 (Darwin < 23.4) where PySide6 >= 6.10 fails dyld."""
    plat = sys.platform if sys_plat is None else str(sys_plat)
    if plat != "darwin":
        return False
    if mac_ver is None and darwin_release is None:
        try:
            mac_ver = platform.mac_ver()[0]
        except Exception:
            mac_ver = ""
        try:
            darwin_release = platform.release()
        except Exception:
            darwin_release = ""
    if mac_ver:
        nums = [int(x) for x in re.findall(r"\d+", str(mac_ver))[:2]]
        if nums:
            return (nums[0], nums[1] if len(nums) > 1 else 0) < (14, 4)
    if darwin_release:
        nums = [int(x) for x in re.findall(r"\d+", str(darwin_release))[:2]]
        if nums:
            return (nums[0], nums[1] if len(nums) > 1 else 0) < (23, 4)
    return False


def pyside6_pip_spec(sys_plat=None, darwin_release=None, mac_ver=None):
    """Return 'PySide6<6.10' on macOS < 14.4, else 'PySide6'."""
    if is_macos_below_14_4(sys_plat=sys_plat, darwin_release=darwin_release, mac_ver=mac_ver):
        return "PySide6<6.10"
    return "PySide6"

_POSIX_VER_RE = re.compile(r"python(\d+)\.(\d+)", re.IGNORECASE)
_WIN_VER_RE = re.compile(r"[Pp]ython(\d)(\d{1,2})(?:[\\/]|$)")


def check_python_version(version_info=None):
    """Return True if Python major.minor is within [3.10, 3.13)."""
    vi = version_info if version_info is not None else sys.version_info
    try:
        pair = (int(vi[0]), int(vi[1]))
    except Exception:
        return False
    return SUPPORTED_MIN <= pair < SUPPORTED_MAX_EXCL


def _extract_path_py_version(entry):
    if not isinstance(entry, str) or not entry:
        return None
    m = _POSIX_VER_RE.search(entry)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    m = _WIN_VER_RE.search(entry)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    return None


def prune_mismatched_version_paths(paths=None, current=None):
    """Remove sys.path entries tagged with a different Python major.minor version."""
    target = sys.path if paths is None else paths
    cur = current if current is not None else sys.version_info[:2]
    cur_pair = (int(cur[0]), int(cur[1]))

    kept = []
    removed = []
    for entry in list(target):
        ver = _extract_path_py_version(entry)
        if ver is not None and ver != cur_pair:
            removed.append(entry)
        else:
            kept.append(entry)

    target[:] = kept
    return removed


def find_venv_python(src_dir):
    """Return the path to BadWords' own venv Python executable, or None.

    Never returns a system/global Python interpreter.
    """
    abs_src = os.path.abspath(src_dir)
    parent_dir = os.path.dirname(abs_src)

    base_prefix = getattr(sys, "base_prefix", sys.prefix)
    if sys.prefix != base_prefix and sys.executable:
        abs_prefix = os.path.abspath(sys.prefix)
        for root in (abs_src, parent_dir):
            try:
                if os.path.commonpath([abs_prefix, root]) == root and os.path.isfile(sys.executable):
                    if sys.platform == "win32" or os.name == "nt":
                        exe_low = os.path.basename(sys.executable).lower()
                        if exe_low in ("pythonw.exe", "badwords.exe"):
                            py_con = os.path.join(os.path.dirname(sys.executable), "python.exe")
                            if os.path.isfile(py_con):
                                return py_con
                    return sys.executable
            except ValueError:
                pass

    is_win = (sys.platform == "win32" or os.name == "nt")
    candidates = []
    for root in (abs_src, parent_dir):
        if is_win:
            candidates.append(os.path.join(root, "venv", "Scripts", "python.exe"))
        else:
            candidates.append(os.path.join(root, "venv", "bin", "python3"))
            candidates.append(os.path.join(root, "venv", "bin", "python"))

    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def missing_packages(names):
    """Check package availability via find_spec without importing heavy modules.
    On macOS < 14.4, also checks PySide6 wheel compatibility (< 6.10) to avoid #014 crash."""
    missing = []
    for name in names:
        try:
            spec = importlib.util.find_spec(name)
        except Exception:
            spec = None
        if spec is None:
            missing.append(name)
        elif name == "PySide6" and sys.platform == "darwin" and is_macos_below_14_4():
            try:
                import importlib.metadata as _im_meta
                ver_s = _im_meta.version("PySide6")
                nums = [int(x) for x in re.findall(r"\d+", ver_s)[:2]]
                if nums and (nums[0], nums[1] if len(nums) > 1 else 0) >= (6, 10):
                    missing.append(name)
            except Exception:
                pass
    return missing
