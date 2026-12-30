#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: engine/hardware.py
ROLE: Unified AI Hardware Detection & Verification (Point 6)
DESCRIPTION:
Single stdlib-only source of truth for cross-platform ASR v2 hardware probing:
  - Isolated BadWords venv Python resolution (safe under BadWords.exe / Resolve)
  - NVIDIA GPU driver (>= 525), compute capability, cuBLAS/cuDNN DLL discovery & CUDA probe
  - Apple Silicon (arm64 vs Rosetta 2) & Intel Mac detection
  - Physical CPU core & topology detection (Win32 / Linux sysfs / macOS sysctl, zero psutil)
  - Host total & available RAM measurement (zero psutil, zero deprecated wmic)
  - Windows VC++ 2015-2022 runtime verification (msvcp140.dll >= 14.40.33810.0 for ONNX/Qt)
  - Fast Vulkan discrete-GPU pre-check with fallback to Vulkan ctypes probe

# INVARIANT: Must remain 100% stdlib-only and Python 3.8 syntax-compatible so
src/startup/self_heal.py can import it safely before third-party packages exist.
"""

import ctypes
import multiprocessing
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple


MIN_NVIDIA_DRIVER_MAJOR = 525
MIN_VULKAN_VRAM_BYTES = 5_800_000_000
MIN_VCPP_QUAD = (14, 40, 33810, 0)
VC_REDIST_X64_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"

_CACHE_LOCK = threading.Lock()
_NVIDIA_DRIVER_CACHE: Optional[Dict[str, Any]] = None
_CUDA_PROBE_CACHE: Dict[Tuple[str, str], Tuple[bool, str]] = {}
_APPLE_HOST_CACHE: Optional[Dict[str, Any]] = None
_VCPP_STATUS_CACHE: Optional[Dict[str, Any]] = None


def reset_hardware_caches() -> None:
    """Clears all cached hardware probe results (used in tests and manual re-probe)."""
    global _NVIDIA_DRIVER_CACHE, _APPLE_HOST_CACHE, _VCPP_STATUS_CACHE
    with _CACHE_LOCK:
        _NVIDIA_DRIVER_CACHE = None
        _CUDA_PROBE_CACHE.clear()
        _APPLE_HOST_CACHE = None
        _VCPP_STATUS_CACHE = None
    try:
        from engine import wcpp_backend
        wcpp_backend.reset_vulkan_probe_cache()
    except Exception:
        pass
    try:
        from engine import asr_v2
        asr_v2.reset_onnxruntime_health_cache()
    except Exception:
        pass


def is_subprocess_mocked(runner: Optional[Callable] = None) -> bool:
    """Returns True when subprocess.run (or custom runner) is monkeypatched in unit tests."""
    fn = runner if runner is not None else subprocess.run
    mod = getattr(fn, "__module__", "") or ""
    return mod != "subprocess"


def get_hidden_subprocess_kwargs() -> Dict[str, Any]:
    """Cross-platform subprocess kwargs suppressing Windows console windows."""
    if (sys.platform == "win32" or os.name == "nt") and hasattr(subprocess, "STARTUPINFO"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        return {
            "startupinfo": si,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            "stdin": subprocess.DEVNULL,
        }
    return {}


def _is_windows_store_python_stub(path: str) -> bool:
    if not path:
        return False
    low = str(path).replace("/", "\\").lower()
    return "\\microsoft\\windowsapps\\" in low


def _is_usable_python_binary(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    if _is_windows_store_python_stub(path):
        return False
    base = os.path.basename(path).lower()
    if base.startswith(("resolve", "fuscript", "badwords")):
        return False
    return base.startswith("python") or base in ("py", "py.exe")


def resolve_isolated_python_executable(
    install_dir: str = "",
    prefer_console: bool = True,
) -> str:
    """
    Resolves a real Python interpreter for out-of-process hardware/ONNX probes.
    # INVARIANT: Never returns BadWords.exe / BadWords / Resolve / fuscript or
    Windows Store WindowsApps stubs. Always prefers BadWords' isolated venv Python
    so standalone Windows/Linux/macOS installs without system Python work reliably.
    """
    is_win = (sys.platform == "win32" or os.name == "nt")

    # 1. Check active sys.executable first when it is already a real Python binary
    cur_exe = sys.executable or ""
    if _is_usable_python_binary(cur_exe):
        if is_win and prefer_console and os.path.basename(cur_exe).lower() == "pythonw.exe":
            sib = os.path.join(os.path.dirname(cur_exe), "python.exe")
            if os.path.isfile(sib):
                return sib
        return cur_exe

    # 2. Discover BadWords' own private venv relative to install_dir, sys.prefix, or this module
    roots: List[str] = []
    if install_dir:
        abs_inst = os.path.abspath(install_dir)
        roots.extend([abs_inst, os.path.dirname(abs_inst)])
    if cur_exe:
        exe_dir = os.path.dirname(os.path.abspath(cur_exe))
        roots.extend([exe_dir, os.path.dirname(exe_dir)])
    if sys.prefix:
        abs_pref = os.path.abspath(sys.prefix)
        roots.extend([abs_pref, os.path.dirname(abs_pref)])
    mod_src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    roots.extend([mod_src, os.path.dirname(mod_src)])

    seen: List[str] = []
    for root in roots:
        if not root or root in seen or not os.path.isdir(root):
            continue
        seen.append(root)
        if is_win:
            order = ("python.exe", "pythonw.exe") if prefer_console else ("pythonw.exe", "python.exe")
            for sub in (os.path.join(root, "venv", "Scripts"), os.path.join(root, "Scripts")):
                for name in order:
                    cand = os.path.join(sub, name)
                    if os.path.isfile(cand):
                        return cand
        else:
            for sub in (os.path.join(root, "venv", "bin"), os.path.join(root, "bin")):
                for name in ("python3", "python"):
                    cand = os.path.join(sub, name)
                    if os.path.isfile(cand):
                        return cand

    # 3. Last resort: system PATH Python, rejecting WindowsApps stubs
    for cand_name in ("python3", "python"):
        found = shutil.which(cand_name)
        if found and _is_usable_python_binary(found):
            return found

    return ""


# =============================================================================
# 1. APPLE SILICON / ROSETTA 2 / CPU TOPOLOGY / RAM
# =============================================================================

def detect_apple_silicon_host(
    sys_plat: Optional[str] = None,
    machine: Optional[str] = None,
    check_rosetta: bool = True,
    runner: Optional[Callable] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Canonical macOS architecture detector distinguishing:
      - Native Apple Silicon (`is_apple_silicon=True, is_native_arm64=True, is_rosetta=False`)
      - Apple Silicon under Rosetta 2 (`is_apple_silicon=True, is_native_arm64=False, is_rosetta=True`)
      - Intel Mac x86_64 (`is_apple_silicon=False, is_native_arm64=False, is_rosetta=False`)
    """
    plat = sys.platform if sys_plat is None else str(sys_plat)
    is_mac = (plat == "darwin" or plat.lower() == "darwin")
    use_cache = (
        sys_plat is None
        and machine is None
        and check_rosetta
        and runner is None
        and not force
        and not is_subprocess_mocked()
    )
    if use_cache:
        with _CACHE_LOCK:
            if _APPLE_HOST_CACHE is not None:
                return dict(_APPLE_HOST_CACHE)

    if not is_mac:
        res = {
            "is_mac": False,
            "is_apple_silicon": False,
            "is_native_arm64": False,
            "is_rosetta": False,
            "chip_name": "",
        }
        if use_cache:
            with _CACHE_LOCK:
                _APPLE_HOST_CACHE = dict(res)
        return res

    mach = (platform.machine() if machine is None else str(machine)).strip().lower()
    is_native_arm64 = mach in ("arm64", "aarch64")
    is_rosetta = False
    chip_name = ""
    run_fn = runner if runner is not None else subprocess.run

    if check_rosetta or is_native_arm64:
        try:
            r_brand = run_fn(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            if r_brand.returncode == 0 and r_brand.stdout:
                chip_name = r_brand.stdout.strip()
        except Exception:
            pass

    if not is_native_arm64 and check_rosetta:
        try:
            r_tr = run_fn(
                ["sysctl", "-n", "sysctl.proc_translated"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            if r_tr.returncode == 0 and (r_tr.stdout or "").strip() == "1":
                is_rosetta = True
        except Exception:
            pass

    is_apple_si = bool(is_native_arm64 or is_rosetta or ("apple" in chip_name.lower()))
    res = {
        "is_mac": True,
        "is_apple_silicon": is_apple_si,
        "is_native_arm64": is_native_arm64,
        "is_rosetta": is_rosetta,
        "chip_name": chip_name or ("Apple Silicon" if is_apple_si else "Intel Mac"),
    }
    if use_cache:
        with _CACHE_LOCK:
            _APPLE_HOST_CACHE = dict(res)
    return res


def detect_physical_cores_win32() -> int:
    """Detects physical CPU cores on Windows via GetLogicalProcessorInformationEx (no psutil)."""
    try:
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.GetLogicalProcessorInformationEx.argtypes = [
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k32.GetLogicalProcessorInformationEx.restype = wintypes.BOOL

        relation_processor_core = 0
        buf_len = wintypes.DWORD(0)
        k32.GetLogicalProcessorInformationEx(relation_processor_core, None, ctypes.byref(buf_len))
        if buf_len.value < 8:
            return 0
        buf = (ctypes.c_ubyte * buf_len.value)()
        if not k32.GetLogicalProcessorInformationEx(relation_processor_core, buf, ctypes.byref(buf_len)):
            return 0

        cores = 0
        offset = 0
        total = int(buf_len.value)
        while offset + 8 <= total:
            rel = ctypes.c_uint32.from_buffer(buf, offset).value
            size = ctypes.c_uint32.from_buffer(buf, offset + 4).value
            if size < 8 or offset + size > total:
                break
            if rel == relation_processor_core:
                cores += 1
            offset += size
        return cores
    except Exception:
        return 0


def detect_physical_cores_linux(sys_cpu_dir: str = "/sys/devices/system/cpu") -> int:
    """Detects physical CPU cores on Linux via /sys/devices/system/cpu/cpu*/topology/core_id."""
    try:
        if not os.path.isdir(sys_cpu_dir):
            return 0
        unique_cores = set()
        for entry in os.listdir(sys_cpu_dir):
            if not re.match(r"^cpu\d+$", entry):
                continue
            cpu_path = os.path.join(sys_cpu_dir, entry)
            online_path = os.path.join(cpu_path, "online")
            if os.path.isfile(online_path):
                try:
                    with open(online_path, "r", encoding="utf-8", errors="ignore") as f:
                        if f.read().strip() == "0":
                            continue
                except Exception:
                    pass
            core_id_path = os.path.join(cpu_path, "topology", "core_id")
            if not os.path.isfile(core_id_path):
                continue
            try:
                with open(core_id_path, "r", encoding="utf-8", errors="ignore") as f:
                    core_id = int(f.read().strip())
            except Exception:
                continue
            pkg_id = 0
            pkg_path = os.path.join(cpu_path, "topology", "physical_package_id")
            if os.path.isfile(pkg_path):
                try:
                    with open(pkg_path, "r", encoding="utf-8", errors="ignore") as f:
                        pkg_id = int(f.read().strip())
                except Exception:
                    pkg_id = 0
            unique_cores.add((pkg_id, core_id))
        return len(unique_cores)
    except Exception:
        return 0


def get_cpu_topology(
    is_mac: Optional[bool] = None,
    is_win: Optional[bool] = None,
    is_linux: Optional[bool] = None,
    win32_fn: Optional[Callable[[], int]] = None,
    linux_fn: Optional[Callable[[], int]] = None,
) -> Dict[str, Any]:
    """
    Detects CPU topology across Windows, Linux, Apple Silicon (P-cores vs E-cores),
    and Intel Mac without requiring psutil.
    """
    sys_name = platform.system()
    mac = (sys_name == "Darwin") if is_mac is None else bool(is_mac)
    win = (sys_name == "Windows") if is_win is None else bool(is_win)
    lin = (sys_name == "Linux") if is_linux is None else bool(is_linux)

    logical = multiprocessing.cpu_count() or 1
    try:
        chip_name = platform.processor() or platform.machine()
    except Exception:
        chip_name = platform.machine()

    topo: Dict[str, Any] = {
        "logical_cores": logical,
        "physical_cores": logical,
        "p_cores": logical,
        "e_cores": 0,
        "is_apple_silicon": False,
        "is_rosetta": False,
        "chip_name": chip_name,
    }

    if mac:
        def _sysctl_int(param: str) -> int:
            try:
                out = subprocess.check_output(
                    ["sysctl", "-n", param],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2,
                ).strip()
                return int(out) if out.isdigit() else 0
            except Exception:
                return 0

        topo["is_rosetta"] = (_sysctl_int("sysctl.proc_translated") == 1)
        p_cores = _sysctl_int("hw.perflevel0.physicalcpu") or _sysctl_int("hw.perflevel0.logicalcpu")
        e_cores = _sysctl_int("hw.perflevel1.physicalcpu") or _sysctl_int("hw.perflevel1.logicalcpu")
        phys = _sysctl_int("hw.physicalcpu")

        try:
            brand = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            ).strip()
            if brand:
                topo["chip_name"] = brand
        except Exception:
            pass

        if p_cores > 0:
            topo["is_apple_silicon"] = True
            topo["p_cores"] = p_cores
            topo["e_cores"] = e_cores
            topo["physical_cores"] = phys if phys > 0 else (p_cores + e_cores)
        elif platform.machine().lower() in ("arm64", "aarch64") or topo["is_rosetta"]:
            topo["is_apple_silicon"] = True
            topo["physical_cores"] = phys if phys > 0 else logical
            topo["p_cores"] = max(2, min(4, logical // 2))
            topo["e_cores"] = max(0, logical - topo["p_cores"])
        else:
            topo["is_apple_silicon"] = False
            topo["physical_cores"] = phys if phys > 0 else logical
            topo["p_cores"] = topo["physical_cores"]
            topo["e_cores"] = 0
        return topo

    phys = 0
    if win:
        phys = int((win32_fn or detect_physical_cores_win32)() or 0)
    elif lin:
        phys = int((linux_fn or detect_physical_cores_linux)() or 0)

    if not phys or phys <= 0:
        try:
            import psutil  # optional
            ps_phys = psutil.cpu_count(logical=False)
            if ps_phys and ps_phys > 0:
                phys = int(ps_phys)
        except Exception:
            phys = 0

    # INVARIANT: Never blindly halve logical cores on fallback (protects 4c/4t CPUs like i5-6500).
    resolved_phys = phys if (phys and phys > 0) else logical
    topo["physical_cores"] = max(1, min(logical, int(resolved_phys)))
    topo["p_cores"] = topo["physical_cores"]
    return topo


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _win32_memory_status() -> Optional[Tuple[int, int]]:
    """Returns (total_bytes, avail_bytes) via Win32 GlobalMemoryStatusEx (zero subprocesses)."""
    # INVARIANT (#034): On Windows, VirtualAlloc / NumPy allocations fail when remaining
    # commit charge (ullAvailPageFile) is exhausted even if ullAvailPhys looks free.
    # Cap avail_bytes by ullAvailPageFile whenever ullTotalPageFile > 0.
    try:
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            avail_phys = int(stat.ullAvailPhys)
            if int(stat.ullTotalPageFile) > 0:
                avail_bytes = min(avail_phys, int(stat.ullAvailPageFile))
            else:
                avail_bytes = avail_phys
            return int(stat.ullTotalPhys), avail_bytes
    except Exception:
        pass
    return None


def get_system_ram_gb() -> float:
    """Returns total physical host RAM in GB without requiring psutil or deprecated wmic."""
    try:
        import psutil
        return float(psutil.virtual_memory().total) / (1024.0 ** 3)
    except Exception:
        pass

    try:
        sys_name = platform.system()
        if sys_name == "Windows":
            mem = _win32_memory_status()
            if mem is not None and mem[0] > 0:
                return float(mem[0]) / (1024.0 ** 3)
        elif sys_name == "Linux":
            with open("/proc/meminfo", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        return float(int(line.split()[1])) / (1024.0 ** 2)
        elif sys_name == "Darwin":
            res = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            if res.returncode == 0 and res.stdout.strip().isdigit():
                return float(int(res.stdout.strip())) / (1024.0 ** 3)
    except Exception:
        pass
    return 8.0


def get_available_ram_gb() -> Optional[float]:
    """Returns currently available/free host RAM in GB without requiring psutil (or None if unknown)."""
    psutil_avail_gb: Optional[float] = None
    try:
        import psutil
        psutil_avail_gb = float(psutil.virtual_memory().available) / (1024.0 ** 3)
    except Exception:
        psutil_avail_gb = None

    try:
        sys_name = platform.system()
        if sys_name == "Windows":
            mem = _win32_memory_status()
            if mem is not None:
                win32_avail_gb = float(mem[1]) / (1024.0 ** 3)
                if psutil_avail_gb is not None:
                    return min(psutil_avail_gb, win32_avail_gb)
                return win32_avail_gb
            return psutil_avail_gb
        if psutil_avail_gb is not None:
            return psutil_avail_gb
        if sys_name == "Linux":
            mem_avail = None
            mem_free = None
            with open("/proc/meminfo", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        mem_avail = float(int(line.split()[1])) / (1024.0 ** 2)
                        break
                    if line.startswith("MemFree:"):
                        mem_free = float(int(line.split()[1])) / (1024.0 ** 2)
            return mem_avail if mem_avail is not None else mem_free
        elif sys_name == "Darwin":
            ps_res = subprocess.run(
                ["sysctl", "-n", "hw.pagesize"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            page_size = int(ps_res.stdout.strip()) if ps_res.returncode == 0 and ps_res.stdout.strip().isdigit() else 4096
            vm_res = subprocess.run(
                ["vm_stat"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            if vm_res.returncode == 0:
                avail_pages = 0
                for line in vm_res.stdout.splitlines():
                    low = line.lower()
                    if low.startswith(("pages free:", "pages inactive:", "pages speculative:")):
                        nums = re.findall(r"(\d+)", line)
                        if nums:
                            avail_pages += int(nums[-1])
                if avail_pages > 0:
                    return float(avail_pages * page_size) / (1024.0 ** 3)
    except Exception:
        pass
    return None


# =============================================================================
# 2. WINDOWS VC++ 2015-2022 RUNTIME CHECK (ONNX / PySide6)
# =============================================================================

def read_pe_version_quad(path: str) -> Optional[Tuple[int, int, int, int]]:
    """Stdlib-only Win32 version.dll PE file version reader."""
    if os.name != "nt" or not path or not os.path.isfile(path):
        return None
    try:
        from ctypes import wintypes

        ver_dll = ctypes.windll.version
        dummy = wintypes.DWORD(0)
        size = ver_dll.GetFileVersionInfoSizeW(ctypes.c_wchar_p(path), ctypes.byref(dummy))
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver_dll.GetFileVersionInfoW(ctypes.c_wchar_p(path), 0, size, buf):
            return None

        class _VSFixedFileInfo(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        ptr = ctypes.c_void_p()
        length = wintypes.UINT(0)
        if not ver_dll.VerQueryValueW(buf, ctypes.c_wchar_p("\\"), ctypes.byref(ptr), ctypes.byref(length)):
            return None
        if not ptr.value or length.value < ctypes.sizeof(_VSFixedFileInfo):
            return None
        info = ctypes.cast(ptr, ctypes.POINTER(_VSFixedFileInfo)).contents
        return (
            (info.dwFileVersionMS >> 16) & 0xFFFF,
            info.dwFileVersionMS & 0xFFFF,
            (info.dwFileVersionLS >> 16) & 0xFFFF,
            info.dwFileVersionLS & 0xFFFF,
        )
    except Exception:
        return None


def check_windows_vcpp_status(
    system32_dir: Optional[str] = None,
    version_reader: Optional[Callable[[str], Optional[Tuple[int, int, int, int]]]] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Checks presence of VC++ 2015-2022 runtime DLLs and msvcp140.dll >= 14.40.33810.0.
    Required on Windows for onnxruntime (Silero VAD + CTC aligners) and modern PySide6.
    """
    use_cache = (system32_dir is None and version_reader is None and not force)
    if use_cache:
        with _CACHE_LOCK:
            if _VCPP_STATUS_CACHE is not None:
                return dict(_VCPP_STATUS_CACHE)

    if os.name != "nt" and system32_dir is None:
        res = {"ok": True, "missing_dlls": [], "msvcp_ver": None, "reason": ""}
        if use_cache:
            with _CACHE_LOCK:
                _VCPP_STATUS_CACHE = dict(res)
        return res

    sys32 = system32_dir or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    required = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll")
    missing_dlls = [dll for dll in required if not os.path.isfile(os.path.join(sys32, dll))]
    msvcp_path = os.path.join(sys32, "msvcp140.dll")
    reader = version_reader or read_pe_version_quad
    ver = reader(msvcp_path) if os.path.isfile(msvcp_path) else None

    if missing_dlls:
        res = {
            "ok": False,
            "missing_dlls": missing_dlls,
            "msvcp_ver": ver,
            "reason": "missing " + ", ".join(missing_dlls),
        }
    elif ver is not None and tuple(ver[:4]) < MIN_VCPP_QUAD:
        ver_str = ".".join(str(x) for x in ver[:4])
        res = {
            "ok": False,
            "missing_dlls": [],
            "msvcp_ver": ver,
            "reason": "msvcp140.dll {0} < 14.40.33810.0".format(ver_str),
        }
    else:
        res = {"ok": True, "missing_dlls": [], "msvcp_ver": ver, "reason": ""}

    if use_cache:
        with _CACHE_LOCK:
            _VCPP_STATUS_CACHE = dict(res)
    return res


# =============================================================================
# 3. NVIDIA DRIVER, CUDA DLL DISCOVERY & CUDA RUNTIME PROBE
# =============================================================================

def maybe_nvidia_hardware() -> bool:
    """Zero-subprocess check for NVIDIA driver indicator on Windows/Linux (always False on macOS)."""
    if sys.platform == "darwin":
        return False
    if sys.platform == "win32" or os.name == "nt":
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        return os.path.isfile(os.path.join(sys32, "nvcuda.dll")) or os.path.isfile(
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"
        )
    return (
        os.path.exists("/dev/nvidia0")
        or os.path.exists("/proc/driver/nvidia")
        or os.path.exists("/usr/lib/wsl/lib/libcuda.so.1")
    )


def find_nvidia_smi() -> Optional[str]:
    """Locates nvidia-smi binary without spawning any subprocess."""
    if sys.platform == "darwin":
        return None
    found = shutil.which("nvidia-smi")
    if found:
        return found
    if sys.platform == "win32" or os.name == "nt":
        for cand in (
            os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"),
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ):
            if os.path.isfile(cand):
                return cand
    return None


def read_linux_nvidia_driver_major_fast() -> Optional[int]:
    """Zero-subprocess Linux kernel module version read (/proc/driver/nvidia/version)."""
    if os.name == "nt" or sys.platform == "darwin":
        return None
    if not os.path.isfile("/proc/driver/nvidia/version"):
        return None
    try:
        with open("/proc/driver/nvidia/version", "r", encoding="utf-8", errors="ignore") as vf:
            m = re.search(r"Kernel Module\s+(\d+)(?:\.(\d+))?", vf.read())
            if m:
                return int(m.group(1))
    except Exception:
        pass
    return None


def _parse_nvidia_query_line(line: str) -> Tuple[str, Optional[int], str, str]:
    """
    Parses either:
      - '551.86, NVIDIA GeForce RTX 3060, 8.6'
      - '535.104.05' (legacy single-field output / unit test mocks)
    Returns (driver_str, driver_major, gpu_name, compute_cap).
    """
    parts = [p.strip() for p in (line or "").split(",")]
    driver_str = ""
    driver_major = None
    gpu_name = ""
    compute_cap = ""

    if parts:
        m = re.search(r"(\d+(?:\.\d+)*)", parts[0])
        if m:
            driver_str = m.group(1)
            maj_m = re.match(r"^(\d+)", driver_str)
            if maj_m:
                driver_major = int(maj_m.group(1))
    if len(parts) >= 2 and parts[1]:
        gpu_name = parts[1]
    if len(parts) >= 3 and re.match(r"^\d+\.\d+$", parts[2]):
        compute_cap = parts[2]

    return driver_str, driver_major, gpu_name, compute_cap


def probe_nvidia_driver_info(
    force: bool = False,
    timeout_s: float = 5.0,
    runner: Optional[Callable] = None,
    is_mac: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Unified, cached NVIDIA hardware & driver probe (CUDA 12 requires driver >= 525).
    # INVARIANT: Never spawns nvidia-smi on macOS.
    # INVARIANT: Always passes an explicit timeout to nvidia-smi so a hung driver
    can never block startup, Settings, or analysis indefinitely.
    """
    global _NVIDIA_DRIVER_CACHE
    mac = (sys.platform == "darwin") if is_mac is None else bool(is_mac)
    empty = {
        "present": False,
        "driver_str": "",
        "driver_major": None,
        "gpu_name": "",
        "compute_cap": "",
        "cuda_12_ok": False,
    }
    if mac:
        return dict(empty)

    mocked = is_subprocess_mocked(runner)
    use_cache = (not force) and (runner is None) and (not mocked) and (is_mac is None)
    if use_cache:
        with _CACHE_LOCK:
            if _NVIDIA_DRIVER_CACHE is not None:
                return dict(_NVIDIA_DRIVER_CACHE)

    run_fn = runner if runner is not None else subprocess.run
    nvsmi = find_nvidia_smi() or "nvidia-smi"
    sp_kwargs = get_hidden_subprocess_kwargs()

    # Zero-subprocess short-circuit on real systems without any NVIDIA hint or nvidia-smi binary
    if not mocked and find_nvidia_smi() is None and not maybe_nvidia_hardware():
        if use_cache:
            with _CACHE_LOCK:
                _NVIDIA_DRIVER_CACHE = dict(empty)
        return dict(empty)

    info = dict(empty)
    got_nvsmi = False

    # 1. Single combined query (driver_version, name, compute_cap) with safe fallback
    for query_args in (
        ["--query-gpu=driver_version,name,compute_cap", "--format=csv,noheader"],
        ["--query-gpu=driver_version", "--format=csv,noheader"],
    ):
        try:
            res = run_fn(
                [nvsmi] + query_args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                **sp_kwargs,
            )
            out = (getattr(res, "stdout", "") or "").strip()
            rc = getattr(res, "returncode", 1)
            if rc == 0 and out:
                first_line = out.splitlines()[0].strip()
                if "is not a valid field" in first_line.lower():
                    continue
                drv_s, drv_maj, g_name, c_cap = _parse_nvidia_query_line(first_line)
                if drv_maj is not None or g_name:
                    info["present"] = True
                    info["driver_str"] = drv_s
                    info["driver_major"] = drv_maj
                    info["gpu_name"] = g_name
                    info["compute_cap"] = c_cap
                    info["cuda_12_ok"] = bool(drv_maj is None or drv_maj >= MIN_NVIDIA_DRIVER_MAJOR)
                    got_nvsmi = True
                    break
            elif rc == 0:
                continue
            else:
                # Non-zero rc on first query: only retry simpler query if stderr hints unknown field
                err_s = (getattr(res, "stderr", "") or "").lower()
                if "field" in err_s or "query" in err_s:
                    continue
                break
        except FileNotFoundError:
            break
        except Exception:
            break

    # 2. Fallback to bare `nvidia-smi` banner if query syntax failed on legacy driver
    if not got_nvsmi and (mocked or find_nvidia_smi() is not None):
        try:
            res2 = run_fn(
                [nvsmi],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                **sp_kwargs,
            )
            out2 = getattr(res2, "stdout", "") or ""
            if getattr(res2, "returncode", 1) == 0 and out2:
                m = re.search(r"Driver Version:\s*(\d+(?:\.\d+)*)", out2)
                if m:
                    drv_s = m.group(1)
                    drv_maj = int(drv_s.split(".")[0])
                    info["present"] = True
                    info["driver_str"] = drv_s
                    info["driver_major"] = drv_maj
                    info["cuda_12_ok"] = (drv_maj >= MIN_NVIDIA_DRIVER_MAJOR)
                    got_nvsmi = True
        except Exception:
            pass

    # 3. Linux kernel module fallback (/proc/driver/nvidia/version) when nvidia-smi is absent
    if not got_nvsmi and os.name != "nt" and not mocked:
        fast_maj = read_linux_nvidia_driver_major_fast()
        if fast_maj is not None:
            info["present"] = True
            info["driver_str"] = str(fast_maj)
            info["driver_major"] = fast_maj
            info["cuda_12_ok"] = (fast_maj >= MIN_NVIDIA_DRIVER_MAJOR)

    if use_cache:
        with _CACHE_LOCK:
            _NVIDIA_DRIVER_CACHE = dict(info)
    return dict(info)


def discover_cuda_dll_dirs(
    install_dir: str = "",
    libs_dir: str = "",
    is_win: Optional[bool] = None,
) -> List[str]:
    """
    Discovers NVIDIA CUDA / cuBLAS / cuDNN / NVRTC library directories inside
    BadWords' venv/libs without touching or loading any DLL eagerly.
    """
    win = (sys.platform == "win32" or os.name == "nt") if is_win is None else bool(is_win)
    discovered: List[str] = []
    candidates: List[str] = []

    if libs_dir:
        candidates.append(libs_dir)
    if install_dir:
        if win:
            candidates.append(os.path.join(install_dir, "venv", "Lib", "site-packages"))
            candidates.append(os.path.join(os.path.dirname(install_dir), "venv", "Lib", "site-packages"))
        else:
            for base in (install_dir, os.path.dirname(install_dir)):
                vlib = os.path.join(base, "venv", "lib")
                if os.path.isdir(vlib):
                    try:
                        for d in os.listdir(vlib):
                            if d.startswith("python"):
                                candidates.append(os.path.join(vlib, d, "site-packages"))
                    except Exception:
                        pass
        candidates.append(os.path.join(install_dir, "libs"))

    if win:
        candidates.extend([
            os.path.join(sys.prefix, "Lib", "site-packages"),
            os.path.join(sys.prefix, "lib", "site-packages"),
        ])
    for p in sys.path:
        if p and "site-packages" in p and os.path.isdir(p) and p not in candidates:
            candidates.append(p)

    for sp in candidates:
        if not sp or not os.path.isdir(sp):
            continue
        nv_base = os.path.join(sp, "nvidia")
        if os.path.isdir(nv_base):
            if win:
                for sub in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
                    bdir = os.path.join(nv_base, sub, "bin")
                    if os.path.isdir(bdir):
                        ab = os.path.abspath(bdir)
                        if ab not in discovered:
                            discovered.append(ab)
            else:
                for root, dirs, _files in os.walk(nv_base):
                    if "lib" in dirs:
                        lp = os.path.abspath(os.path.join(root, "lib"))
                        if lp not in discovered:
                            discovered.append(lp)
        if win:
            for extra in (os.path.join(sp, "torch", "lib"), os.path.join(sp, "bin")):
                if os.path.isdir(extra):
                    ae = os.path.abspath(extra)
                    if ae not in discovered:
                        discovered.append(ae)
    return discovered


def probe_cuda_runtime(
    python_exe: str,
    libs_dir: str = "",
    install_dir: str = "",
    is_mac: Optional[bool] = None,
    is_win: Optional[bool] = None,
    is_linux: Optional[bool] = None,
    cuda_preinit_code: str = "",
    cuda_bins: Optional[List[str]] = None,
    force: bool = False,
    timeout_s: float = 10.0,
) -> Tuple[bool, str]:
    """
    Validates in a short isolated subprocess whether ctranslate2 CUDA, cuBLAS, and cuDNN
    can initialize cleanly on the GPU. Cached per session when unmocked so analysis never
    pays the probe cost twice.
    """
    sys_name = platform.system()
    mac = (sys_name == "Darwin") if is_mac is None else bool(is_mac)
    win = (sys_name == "Windows") if is_win is None else bool(is_win)
    lin = (sys_name == "Linux") if is_linux is None else bool(is_linux)

    if mac:
        return False, "macOS does not support CUDA"

    py_exe = python_exe or resolve_isolated_python_executable(install_dir=install_dir, prefer_console=True)
    if not py_exe:
        return False, "no Python executable available for CUDA probe"

    mocked = is_subprocess_mocked()
    cache_key = (os.path.abspath(py_exe) if os.path.sep in py_exe else py_exe, os.path.abspath(libs_dir) if libs_dir else "")
    if not force and not mocked:
        with _CACHE_LOCK:
            if cache_key in _CUDA_PROBE_CACHE:
                return _CUDA_PROBE_CACHE[cache_key]

    env = os.environ.copy()
    if win:
        bins = list(cuda_bins) if cuda_bins is not None else discover_cuda_dll_dirs(install_dir=install_dir, libs_dir=libs_dir, is_win=True)
        if bins:
            env["PATH"] = os.pathsep.join(bins) + os.pathsep + env.get("PATH", "")
    elif lin:
        so_dirs = discover_cuda_dll_dirs(install_dir=install_dir, libs_dir=libs_dir, is_win=False)
        if so_dirs:
            cur_ld = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = ":".join(so_dirs) + ((":" + cur_ld) if cur_ld else "")

    probe_script = f"""
import sys, os
libs_dir = {repr(libs_dir or "")}
if libs_dir and os.path.exists(libs_dir) and libs_dir not in sys.path:
    sys.path.insert(0, libs_dir)

{cuda_preinit_code}

try:
    import ctranslate2
    cnt = ctranslate2.get_cuda_device_count()
    if cnt <= 0:
        print('NO_CUDA_DEVICES')
        sys.exit(2)
    types = ctranslate2.get_supported_compute_types('cuda')
    if not types:
        print('NO_COMPUTE_TYPES')
        sys.exit(3)
    if sys.platform.startswith('win'):
        import ctypes
        cublas_ok = False
        for dll_name in ('cublas64_12.dll', 'cublas64_11.dll'):
            try:
                ctypes.CDLL(dll_name)
                cublas_ok = True
                break
            except Exception:
                pass
        if not cublas_ok:
            print('CUBLAS_MISSING: Library cublas64_12.dll or cublas64_11.dll is not found or cannot be loaded')
            sys.exit(4)
        cudnn_ok = False
        for dll_name in ('cudnn_ops64_9.dll', 'cudnn_ops_infer64_8.dll', 'cudnn64_9.dll', 'cudnn64_8.dll'):
            try:
                ctypes.CDLL(dll_name)
                cudnn_ok = True
                break
            except Exception:
                pass
        if not cudnn_ok:
            print('CUDNN_MISSING: Library cudnn_ops64_9.dll / cudnn_ops_infer64_8.dll is not found or cannot be loaded')
            sys.exit(5)
    elif sys.platform.startswith('linux'):
        import ctypes
        cublas_ok = False
        for so_name in ('libcublas.so.12', 'libcublas.so.11', 'libcublas.so'):
            try:
                ctypes.CDLL(so_name)
                cublas_ok = True
                break
            except Exception:
                pass
        if not cublas_ok:
            print('CUBLAS_MISSING: Library libcublas.so.12 or libcublas.so.11 is not found or cannot be loaded')
            sys.exit(4)
        cudnn_ok = False
        for so_name in ('libcudnn_ops.so.9', 'libcudnn_ops_infer.so.8', 'libcudnn.so.9', 'libcudnn.so.8', 'libcudnn.so'):
            try:
                ctypes.CDLL(so_name)
                cudnn_ok = True
                break
            except Exception:
                pass
        if not cudnn_ok:
            print('CUDNN_MISSING: Library libcudnn_ops.so.9 / libcudnn.so.8 is not found or cannot be loaded')
            sys.exit(5)
    print('CUDA_OK')
    sys.exit(0)
except Exception as e:
    print(f'CUDA_INIT_ERROR: {{e}}')
    sys.exit(1)
"""

    try:
        res = subprocess.run(
            [py_exe, "-c", probe_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            **get_hidden_subprocess_kwargs(),
        )
        out = (res.stdout or "").strip()
        if res.returncode == 0 and "CUDA_OK" in out:
            outcome = (True, "")
        else:
            err_line = out if out else ((res.stderr or "").strip() or f"exit code {res.returncode}")
            outcome = (False, err_line)
    except Exception as exc:
        outcome = (False, str(exc))

    if not mocked:
        with _CACHE_LOCK:
            _CUDA_PROBE_CACHE[cache_key] = outcome
    return outcome


# =============================================================================
# 4. FAST VULKAN ADAPTER PRE-CHECK (SHARED BY SELF-HEAL & RUNTIME)
# =============================================================================

def has_vulkan_adapter_fast(
    probe_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> bool:
    """
    Decision 4A (S2B + Point 6): True ONLY for modern dedicated AMD/Intel Vulkan GPUs (>= 6 GB VRAM).
    Uses zero-subprocess OS inspection first (Windows winreg 64-bit qwMemorySize, Linux /sys/class/drm)
    so startup stays instant on NVIDIA and CPU-only machines.
    # INVARIANT: If Windows registry shows a modern discrete AMD/Intel GPU name whose driver omitted
    `HardwareInformation.qwMemorySize`, fall back to `probe_vulkan_gpu_info()` instead of silently
    rejecting a valid discrete GPU.
    """
    if sys.platform == "darwin":
        return False
    try:
        from engine.wcpp_backend import (
            is_eligible_vulkan_gpu,
            is_modern_discrete_vulkan_name,
            probe_vulkan_gpu_info,
        )
    except Exception:
        return False

    vk_probe = probe_fn or probe_vulkan_gpu_info

    if sys.platform == "win32" or os.name == "nt":
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        if not os.path.isfile(os.path.join(sys32, "vulkan-1.dll")):
            return False
        needs_runtime_probe = False
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
            ) as key:
                num = winreg.QueryInfoKey(key)[0]
                for i in range(num):
                    try:
                        sub_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sub_name) as sk:
                            desc, _ = winreg.QueryValueEx(sk, "DriverDesc")
                            desc_s = str(desc)
                            vram_bytes = None
                            try:
                                raw_qw, _ = winreg.QueryValueEx(sk, "HardwareInformation.qwMemorySize")
                                if isinstance(raw_qw, int):
                                    vram_bytes = int(raw_qw)
                                elif isinstance(raw_qw, (bytes, bytearray)) and len(raw_qw) >= 8:
                                    vram_bytes = int.from_bytes(raw_qw[:8], "little", signed=False)
                            except OSError:
                                vram_bytes = None
                            if is_eligible_vulkan_gpu(None, desc_s, vram_bytes):
                                return True
                            if vram_bytes is None and is_modern_discrete_vulkan_name(desc_s):
                                needs_runtime_probe = True
                    except OSError:
                        continue
            if needs_runtime_probe:
                info = vk_probe(force=False)
                return bool(info.get("available", False))
            return False
        except Exception:
            info = vk_probe(force=False)
            return bool(info.get("available", False))

    # Linux zero-subprocess fast pre-check
    has_vk_lib = any(
        os.path.isfile(p)
        for p in (
            "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
            "/usr/lib/libvulkan.so.1",
            "/usr/lib64/libvulkan.so.1",
            "/lib/x86_64-linux-gnu/libvulkan.so.1",
        )
    )
    if not has_vk_lib or not os.path.isdir("/sys/class/drm"):
        return False

    has_candidate_drm = False
    try:
        for card in os.listdir("/sys/class/drm"):
            if not re.match(r"^card\d+$", card):
                continue
            dev_dir = os.path.join("/sys/class/drm", card, "device")
            vfile = os.path.join(dev_dir, "vendor")
            if not os.path.isfile(vfile):
                continue
            with open(vfile, "r", encoding="utf-8", errors="ignore") as vf:
                vendor = vf.read().strip().lower()
            if vendor not in ("0x1002", "0x8086"):
                continue
            mem_known = False
            mem_ok = False
            for mf in ("mem_info_vram_total", "lmem_total_bytes"):
                mp = os.path.join(dev_dir, mf)
                if os.path.isfile(mp):
                    with open(mp, "r", encoding="utf-8", errors="ignore") as f:
                        raw = f.read().strip()
                        if raw.isdigit():
                            mem_known = True
                            mem_ok = int(raw) >= MIN_VULKAN_VRAM_BYTES
                            break
            if (not mem_known) or mem_ok:
                has_candidate_drm = True
                break
    except Exception:
        return False

    if not has_candidate_drm:
        return False

    info = vk_probe(force=False)
    return bool(info.get("available", False))
