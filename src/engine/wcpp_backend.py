#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: wcpp_backend.py
ROLE: Core Engine (ASR v2 whisper.cpp Backend)
DESCRIPTION:
Manages whisper.cpp (whisper-server) discovery, Vulkan/CPU backend probing,
GGUF model resolution/download (ggerganov/whisper.cpp), ephemeral loopback
server lifecycle, BPE subword token gluing, and clean process shutdown.
"""

from __future__ import annotations

import collections
import io
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.request
import wave
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


# Full Whisper language name -> ISO-639-1 mapping (plus common aliases & ISO-639-2/3 codes).
WHISPER_LANG_NAME_TO_ISO: Dict[str, str] = {
    "afrikaans": "af", "albanian": "sq", "amharic": "am", "arabic": "ar",
    "armenian": "hy", "assamese": "as", "azerbaijani": "az", "bashkir": "ba",
    "basque": "eu", "belarusian": "be", "bengali": "bn", "bosnian": "bs",
    "breton": "br", "bulgarian": "bg", "burmese": "my", "myanmar": "my",
    "catalan": "ca", "valencian": "ca", "chinese": "zh", "mandarin": "zh",
    "cantonese": "yue", "croatian": "hr", "czech": "cs", "danish": "da",
    "dutch": "nl", "flemish": "nl", "english": "en", "estonian": "et",
    "faroese": "fo", "finnish": "fi", "french": "fr", "galician": "gl",
    "georgian": "ka", "german": "de", "greek": "el", "gujarati": "gu",
    "haitian": "ht", "haitian creole": "ht", "hausa": "ha", "hawaiian": "haw",
    "hebrew": "he", "hindi": "hi", "hungarian": "hu", "icelandic": "is",
    "indonesian": "id", "italian": "it", "japanese": "ja", "javanese": "jw",
    "kannada": "kn", "kazakh": "kk", "khmer": "km", "korean": "ko",
    "lao": "lo", "latin": "la", "latvian": "lv", "lingala": "ln",
    "lithuanian": "lt", "luxembourgish": "lb", "letzeburgesch": "lb",
    "macedonian": "mk", "malagasy": "mg", "malay": "ms", "malayalam": "ml",
    "maltese": "mt", "maori": "mi", "marathi": "mr", "mongolian": "mn",
    "nepali": "ne", "norwegian": "no", "norwegian bokmal": "no", "bokmal": "no",
    "nynorsk": "nn", "norwegian nynorsk": "nn", "occitan": "oc",
    "pashto": "ps", "pushto": "ps", "persian": "fa", "farsi": "fa",
    "polish": "pl", "portuguese": "pt", "brazilian": "pt",
    "punjabi": "pa", "panjabi": "pa", "romanian": "ro", "moldavian": "ro",
    "moldovan": "ro", "russian": "ru", "sanskrit": "sa", "serbian": "sr",
    "shona": "sn", "sindhi": "sd", "sinhala": "si", "sinhalese": "si",
    "slovak": "sk", "slovenian": "sl", "somali": "so", "spanish": "es",
    "castilian": "es", "sundanese": "su", "swahili": "sw", "swedish": "sv",
    "tagalog": "tl", "tajik": "tg", "tamil": "ta", "tatar": "tt",
    "telugu": "te", "thai": "th", "tibetan": "bo", "turkish": "tr",
    "turkmen": "tk", "ukrainian": "uk", "urdu": "ur", "uzbek": "uz",
    "vietnamese": "vi", "welsh": "cy", "yiddish": "yi", "yoruba": "yo",
    # Common 3-letter ISO-639-2/3 aliases
    "eng": "en", "pol": "pl", "deu": "de", "ger": "de", "fra": "fr",
    "fre": "fr", "spa": "es", "ita": "it", "por": "pt", "nld": "nl",
    "dut": "nl", "ukr": "uk", "rus": "ru", "zho": "zh", "chi": "zh",
    "jpn": "ja", "kor": "ko",
}


def normalize_language_code(lang: Optional[str]) -> Optional[str]:
    """
    Normalizes full Whisper language names and locale tags (e.g. 'english', 'Polish',
    'en-US', 'pt_BR') to canonical ISO-639-1 codes ('en', 'pl', 'pt').
    Returns None for empty / 'auto' / 'none'.
    """
    if lang is None:
        return None
    raw = str(lang).strip().lower()
    if not raw or raw in ("auto", "none", "unknown"):
        return None
    if raw in WHISPER_LANG_NAME_TO_ISO:
        return WHISPER_LANG_NAME_TO_ISO[raw]
    # Handle BCP-47 / locale tags like "en-us", "pt_br", "zh-cn"
    if "-" in raw or "_" in raw:
        prefix = re.split(r"[-_]", raw, maxsplit=1)[0].strip()
        if prefix in WHISPER_LANG_NAME_TO_ISO:
            return WHISPER_LANG_NAME_TO_ISO[prefix]
        if prefix and prefix.isalpha() and 2 <= len(prefix) <= 3:
            return prefix
    if raw.isalpha() and 2 <= len(raw) <= 3:
        return raw
    return raw


def _build_ssl_context() -> ssl.SSLContext:
    """Returns an SSLContext backed by certifi CA bundle when available."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _get_short_path_safe(path: str) -> str:
    """
    Best-effort Windows 8.3 short path helper for auxiliary paths (bin_dir, exe).
    Returns original path unchanged on non-Windows or when 8.3 short names are disabled.
    """
    if not path or not (os.name == "nt" or platform.system() == "Windows"):
        return path
    try:
        import ctypes
        from ctypes import wintypes
        norm_path = os.path.normpath(path)
        _GetShortPathNameW = ctypes.windll.kernel32.GetShortPathNameW
        _GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        _GetShortPathNameW.restype = wintypes.DWORD
        buf = ctypes.create_unicode_buffer(1024)
        length = _GetShortPathNameW(norm_path, buf, 1024)
        if length > 1024:
            buf = ctypes.create_unicode_buffer(length)
            length = _GetShortPathNameW(norm_path, buf, length)
        if length > 0 and buf.value:
            return buf.value
    except Exception:
        pass
    return path


def _create_kill_on_close_job(proc: subprocess.Popen) -> Optional[int]:
    """
    On Windows, assigns `proc` to an anonymous Job Object with
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE so the child tree terminates automatically
    if the parent exits, crashes, or closes the handle.
    """
    if not (os.name == "nt" or platform.system() == "Windows"):
        return None
    handle_val = getattr(proc, "_handle", None)
    if not handle_val:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
        JobObjectExtendedLimitInformation = 9

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok_set = kernel32.SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok_set or not kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(int(handle_val))):
            kernel32.CloseHandle(job)
            return None
        return int(job)
    except Exception:
        return None


def _close_job_handle(job_handle: Optional[int]) -> None:
    """Closes a Windows Job Object handle (killing all processes inside it)."""
    if not job_handle or not (os.name == "nt" or platform.system() == "Windows"):
        return
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(wintypes.HANDLE(int(job_handle)))
    except Exception:
        pass


# Official GGML/GGUF quantized weights in HuggingFace repo `ggerganov/whisper.cpp`.
WCPP_HF_REPO = "ggerganov/whisper.cpp"

WCPP_MODEL_FILES: Dict[str, str] = {
    "tiny":           "ggml-tiny-q5_1.bin",
    "base":           "ggml-base-q5_1.bin",
    "small":          "ggml-small-q5_1.bin",
    "medium":         "ggml-medium-q5_0.bin",
    "large":          "ggml-large-v3-q5_0.bin",
    "large-v3":       "ggml-large-v3-q5_0.bin",
    "large-v3-turbo": "ggml-large-v3-turbo-q5_0.bin",
    "turbo":          "ggml-large-v3-turbo-q5_0.bin",
}

WCPP_DTW_NAMES: Dict[str, str] = {
    "tiny":           "tiny",
    "base":           "base",
    "small":          "small",
    "medium":         "medium",
    "large":          "large.v3",
    "large-v3":       "large.v3",
    "large-v3-turbo": "large.v3.turbo",
    "turbo":          "large.v3.turbo",
}


def normalize_wcpp_model_name(model_name: str) -> str:
    raw = str(model_name or "large-v3").strip().lower()
    if "turbo" in raw:
        return "large-v3-turbo"
    if raw == "large" or raw.startswith("large"):
        return "large-v3"
    tok = raw.split()[0] if raw else "large-v3"
    return tok if tok in WCPP_MODEL_FILES else "large-v3"


def get_wcpp_model_filename(model_name: str) -> str:
    return WCPP_MODEL_FILES[normalize_wcpp_model_name(model_name)]


def get_wcpp_models_dir(primary_models_dir: str) -> str:
    return os.path.join(primary_models_dir, "whisper_cpp")


def find_wcpp_model_file(model_name: str, primary_models_dir: str) -> Optional[str]:
    """Locates a cached ggml-*.bin model file inside models/whisper_cpp/."""
    fname = get_wcpp_model_filename(model_name)
    candidates = []
    env_dir = os.environ.get("BADWORDS_WCPP_MODELS_DIR", "").strip()
    if env_dir:
        candidates.append(os.path.join(env_dir, fname))
    if primary_models_dir:
        candidates.append(os.path.join(get_wcpp_models_dir(primary_models_dir), fname))
        candidates.append(os.path.join(primary_models_dir, fname))
    for p in candidates:
        if p and os.path.isfile(p) and os.path.getsize(p) > 1024 * 1024:
            return p
    return None


def ensure_wcpp_model_file(model_name: str, primary_models_dir: str) -> Optional[str]:
    """Ensures the quantized ggml-*.bin model is downloaded into models/whisper_cpp/."""
    existing = find_wcpp_model_file(model_name, primary_models_dir)
    if existing:
        return existing
    target_dir = get_wcpp_models_dir(primary_models_dir)
    os.makedirs(target_dir, exist_ok=True)
    fname = get_wcpp_model_filename(model_name)

    # Disable HF symlinks on Windows non-admin environments
    if os.name == "nt":
        try:
            import huggingface_hub.file_download as _hf_fd
            _hf_fd.are_symlinks_supported = lambda *a, **kw: False
            if hasattr(_hf_fd, "_are_symlinks_supported_in_dir"):
                _hf_fd._are_symlinks_supported_in_dir.clear()
        except Exception:
            pass

    prev_hf_pb = os.environ.get("HF_HUB_DISABLE_PROGRESS_BARS")
    prev_tqdm = os.environ.get("TQDM_DISABLE")
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["TQDM_DISABLE"] = "1"
    try:
        try:
            from huggingface_hub.utils import disable_progress_bars as _hf_disable_pb
            _hf_disable_pb()
        except Exception:
            pass
        from huggingface_hub import hf_hub_download
        downloaded = hf_hub_download(
            repo_id=WCPP_HF_REPO,
            filename=fname,
            local_dir=target_dir,
        )
        if downloaded and os.path.isfile(downloaded) and os.path.getsize(downloaded) > 1024 * 1024:
            return downloaded
    except Exception as hf_err:
        print(f"[WCPP] huggingface_hub download failed ({hf_err}); trying direct HTTPS fallback...", flush=True)
    finally:
        if prev_hf_pb is None:
            os.environ.pop("HF_HUB_DISABLE_PROGRESS_BARS", None)
        else:
            os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = prev_hf_pb
        if prev_tqdm is None:
            os.environ.pop("TQDM_DISABLE", None)
        else:
            os.environ["TQDM_DISABLE"] = prev_tqdm

    # Pure-stdlib HTTPS fallback (with certifi SSL context and guaranteed .part cleanup)
    dest_path = os.path.join(target_dir, fname)
    tmp_path = dest_path + ".part"
    url = f"https://huggingface.co/{WCPP_HF_REPO}/resolve/main/{fname}"
    ctx = _build_ssl_context()
    replaced = False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BadWords/4.2"})
        with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
            total_bytes = 0
            try:
                total_bytes = int(resp.headers.get("Content-Length") or 0)
            except Exception:
                total_bytes = 0
            downloaded_bytes = 0
            last_pct = -1
            with open(tmp_path, "wb") as out_f:
                while True:
                    blk = resp.read(1024 * 512)
                    if not blk:
                        break
                    out_f.write(blk)
                    downloaded_bytes += len(blk)
                    if total_bytes > 0:
                        pct = min(99, int((downloaded_bytes * 100) / total_bytes))
                        if pct >= last_pct + 5:
                            last_pct = pct
                            print(f"DL_PROGRESS: {pct}", flush=True)
        if os.path.isfile(tmp_path) and os.path.getsize(tmp_path) > 1024 * 1024:
            os.replace(tmp_path, dest_path)
            replaced = True
            print("DL_PROGRESS: 100", flush=True)
            return dest_path
        return None
    except Exception as https_err:
        print(f"[WCPP] HTTPS fallback failed: {https_err}", flush=True)
        return None
    finally:
        if not replaced:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass


def find_whisper_server_binary(install_dir: str = "", bin_dir: str = "") -> Optional[str]:
    """Finds the prebuilt whisper-server executable in bin/whisper_cpp/."""
    exe_name = "whisper-server.exe" if (os.name == "nt" or platform.system() == "Windows") else "whisper-server"
    env_bin = os.environ.get("BADWORDS_WHISPER_SERVER", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin

    roots: List[str] = []
    if bin_dir:
        roots.extend([
            os.path.join(bin_dir, "whisper_cpp"),
            bin_dir,
        ])
    if install_dir:
        roots.extend([
            os.path.join(install_dir, "bin", "whisper_cpp"),
            os.path.join(os.path.dirname(install_dir), "bin", "whisper_cpp"),
        ])

    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        direct = os.path.join(root, exe_name)
        if os.path.isfile(direct):
            return direct
        # Allow nested versioned subfolder (e.g. bin/whisper_cpp/whisper-v1.8.4-.../whisper-server)
        try:
            for entry in os.listdir(root):
                sub = os.path.join(root, entry, exe_name)
                if os.path.isfile(sub):
                    return sub
        except Exception:
            pass

    which_bin = shutil.which(exe_name)
    if which_bin and os.path.isfile(which_bin):
        return which_bin
    return None


_VULKAN_PROBE_LOCK = threading.Lock()
_VULKAN_PROBE_CACHE: Optional[Dict[str, Any]] = None

_LEGACY_INTEL_HD_RE = re.compile(
    r"\bintel(?:\(r\)|\(tm\))?\s+(?:"
    r"hd\s+graphics(?:\s+\d{3,4})?"
    r"|uhd\s+graphics\s+6\d{2}"
    r"|iris(?:\(r\)|\(tm\))?(?:\s+(?:pro|plus))?\s+graphics\s+(?:5\d{2}|6\d{3}|6[45]\d)"
    r")\b",
    re.IGNORECASE,
)
_LEGACY_AMD_GCN_RE = re.compile(
    r"\b(?:"
    r"(?:amd\s+)?radeon(?:\(tm\)|\(r\))?\s+hd\b"
    r"|(?:amd\s+)?radeon(?:\(tm\)|\(r\))?\s+r[234579]\b"
    r"|(?:amd\s+)?radeon(?:\(tm\)|\(r\))?\s+(?:kaveri|kabini|mullins|carrizo|stoney|bonaire|hawaii|tahiti|pitcairn|cape\s+verde|oland)\b"
    r")\b",
    re.IGNORECASE,
)
_SOFTWARE_VK_RE = re.compile(
    r"\b(?:llvmpipe|lavapipe|swiftshader|microsoft\s+basic\s+render|softpipe)\b",
    re.IGNORECASE,
)


def is_legacy_vulkan_igpu(adapter_name: str) -> bool:
    """
    Decision 4A: Returns True for old integrated GPUs and legacy pre-RDNA GCN GPUs
    whose Vulkan drivers/compute throughput are slower or more crash-prone than wcpp_cpu
    (e.g. Intel HD Graphics 400-630, Intel UHD 600-630, old AMD Radeon HD / R5 / R7 / R9).
    Modern Intel Iris Xe / Arc and AMD Radeon Vega / RDNA / RX stay allowed.
    """
    name = str(adapter_name or "").strip()
    if not name:
        return False
    low = name.lower()
    if _SOFTWARE_VK_RE.search(low):
        return True
    if "iris" in low and "xe" in low:
        return False
    if "arc" in low and "intel" in low:
        return False
    if _LEGACY_INTEL_HD_RE.search(low):
        return True
    if _LEGACY_AMD_GCN_RE.search(low):
        return True
    return False


def reset_vulkan_probe_cache() -> None:
    """Clears cached Vulkan GPU probe result (used in tests)."""
    global _VULKAN_PROBE_CACHE
    with _VULKAN_PROBE_LOCK:
        _VULKAN_PROBE_CACHE = None


def _run_vulkan_ctypes_probe(timeout_s: float = 5.0) -> Tuple[bool, List[Tuple[int, str]], str]:
    """
    Runs a short out-of-process Vulkan enumeration via ctypes (vkCreateInstance +
    vkEnumeratePhysicalDevices + vkGetPhysicalDeviceProperties) so broken ICD drivers
    cannot crash the main process.
    Returns (probe_ran_ok, [(device_type, device_name), ...], detail_msg).
    """
    import sys

    py_exe = sys.executable or ""
    exe_low = os.path.basename(py_exe).lower()
    if not py_exe or exe_low.startswith(("resolve", "fuscript")) or not ("python" in exe_low or "py" in exe_low):
        py_exe = shutil.which("python3") or shutil.which("python") or ""
    if not py_exe:
        return False, [], "no python executable for Vulkan probe"

    probe_code = (
        "import ctypes, json, platform\n"
        "sys_name = platform.system()\n"
        "lib_name = 'vulkan-1.dll' if sys_name == 'Windows' else 'libvulkan.so.1'\n"
        "vk = ctypes.CDLL(lib_name)\n"
        "class VkAppInfo(ctypes.Structure):\n"
        "    _fields_ = [\n"
        "        ('sType', ctypes.c_uint32), ('pNext', ctypes.c_void_p),\n"
        "        ('pApplicationName', ctypes.c_char_p), ('applicationVersion', ctypes.c_uint32),\n"
        "        ('pEngineName', ctypes.c_char_p), ('engineVersion', ctypes.c_uint32),\n"
        "        ('apiVersion', ctypes.c_uint32),\n"
        "    ]\n"
        "class VkCreateInfo(ctypes.Structure):\n"
        "    _fields_ = [\n"
        "        ('sType', ctypes.c_uint32), ('pNext', ctypes.c_void_p),\n"
        "        ('flags', ctypes.c_uint32), ('pApplicationInfo', ctypes.c_void_p),\n"
        "        ('enabledLayerCount', ctypes.c_uint32), ('ppEnabledLayerNames', ctypes.c_void_p),\n"
        "        ('enabledExtensionCount', ctypes.c_uint32), ('ppEnabledExtensionNames', ctypes.c_void_p),\n"
        "    ]\n"
        "vk.vkCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]\n"
        "vk.vkCreateInstance.restype = ctypes.c_int32\n"
        "vk.vkDestroyInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p]\n"
        "vk.vkEnumeratePhysicalDevices.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]\n"
        "vk.vkEnumeratePhysicalDevices.restype = ctypes.c_int32\n"
        "vk.vkGetPhysicalDeviceProperties.argtypes = [ctypes.c_void_p, ctypes.c_void_p]\n"
        "app = VkAppInfo(0, None, b'BadWords', 1, None, 1, (1 << 22))\n"
        "ci = VkCreateInfo(1, None, 0, ctypes.addressof(app), 0, None, 0, None)\n"
        "inst = ctypes.c_void_p()\n"
        "rc = vk.vkCreateInstance(ctypes.byref(ci), None, ctypes.byref(inst))\n"
        "if rc != 0 or not inst.value:\n"
        "    print('VK_ERR:' + str(rc)); raise SystemExit(2)\n"
        "try:\n"
        "    cnt = ctypes.c_uint32(0)\n"
        "    vk.vkEnumeratePhysicalDevices(inst, ctypes.byref(cnt), None)\n"
        "    devs = []\n"
        "    if cnt.value > 0:\n"
        "        arr = (ctypes.c_void_p * cnt.value)()\n"
        "        rc2 = vk.vkEnumeratePhysicalDevices(inst, ctypes.byref(cnt), arr)\n"
        "        if rc2 in (0, 5):\n"
        "            buf = (ctypes.c_ubyte * 2048)()\n"
        "            for i in range(cnt.value):\n"
        "                vk.vkGetPhysicalDeviceProperties(arr[i], buf)\n"
        "                dt = ctypes.c_uint32.from_buffer(buf, 16).value\n"
        "                dn = bytes(buf[20:276]).split(b'\\x00', 1)[0].decode('utf-8', 'replace').strip()\n"
        "                devs.append([int(dt), dn])\n"
        "    print('VK_OK:' + json.dumps(devs))\n"
        "finally:\n"
        "    vk.vkDestroyInstance(inst, None)\n"
    )
    sp_kwargs: Dict[str, Any] = {}
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        sp_kwargs = {
            "startupinfo": si,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        }
    try:
        res = subprocess.run(
            [py_exe, "-c", probe_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            **sp_kwargs,
        )
        out_s = (res.stdout or "").strip()
        if res.returncode == 0 and "VK_OK:" in out_s:
            payload = out_s.split("VK_OK:", 1)[1].splitlines()[0].strip()
            parsed = json.loads(payload)
            return True, [(int(item[0]), str(item[1])) for item in parsed], "ok"
        detail = (out_s or res.stderr or f"exit={res.returncode}").strip()[-240:]
        return False, [], detail
    except Exception as exc:
        return False, [], str(exc)


def _detect_os_gpu_adapters(sys_name: str) -> List[Tuple[int, str]]:
    """Lightweight fallback adapter discovery via vulkaninfo / registry / Linux DRM."""
    adapters: List[Tuple[int, str]] = []
    vinfo = shutil.which("vulkaninfo")
    if vinfo:
        try:
            kwargs: Dict[str, Any] = {}
            if os.name == "nt":
                si = subprocess.STARTUPINFO()
                si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
                si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
                kwargs = {"startupinfo": si, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
            res = subprocess.run([vinfo, "--summary"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=4, **kwargs)
            if res.returncode == 0 and res.stdout:
                cur_type = 0
                cur_name = ""
                for line in res.stdout.splitlines():
                    low = line.strip().lower()
                    if low.startswith("devicetype"):
                        if "discrete_gpu" in low:
                            cur_type = 2
                        elif "integrated_gpu" in low:
                            cur_type = 1
                        elif "cpu" in low:
                            cur_type = 4
                    elif low.startswith("devicename"):
                        cur_name = line.split("=", 1)[1].strip() if "=" in line else ""
                        if cur_name:
                            adapters.append((cur_type, cur_name))
                            cur_type = 0
                            cur_name = ""
        except Exception:
            pass
    if adapters:
        return adapters

    if sys_name == "Windows":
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
                            name_s = str(desc).strip()
                            low = name_s.lower()
                            if any(v in low for v in ("amd", "radeon", "intel", "arc", "iris", "uhd", "hd graphics")):
                                dtype = 1 if ("intel" in low and "arc" not in low) else 0
                                adapters.append((dtype, name_s))
                    except OSError:
                        continue
        except Exception:
            pass
    return adapters


def probe_vulkan_gpu_info(force: bool = False, timeout_s: float = 5.0) -> Dict[str, Any]:
    """
    Decision 4A: Cached Vulkan hardware probe + legacy iGPU blacklist.
    Returns dict:
      available (bool): True when a modern, non-blacklisted Vulkan GPU responds cleanly
      is_igpu (bool): True when the chosen Vulkan GPU is an integrated GPU
      is_legacy_igpu (bool): True when only blacklisted legacy iGPU(s) were found
      device_name (str): Active GPU device name (or blacklisted name)
      reason (str): Diagnostic summary
    """
    global _VULKAN_PROBE_CACHE
    with _VULKAN_PROBE_LOCK:
        if _VULKAN_PROBE_CACHE is not None and not force:
            return dict(_VULKAN_PROBE_CACHE)

        sys_name = platform.system()
        if sys_name == "Darwin":
            _VULKAN_PROBE_CACHE = {
                "available": False, "is_igpu": False, "is_legacy_igpu": False,
                "device_name": "", "reason": "macOS uses MLX/Metal instead of Vulkan",
            }
            return dict(_VULKAN_PROBE_CACHE)

        has_loader = False
        if sys_name == "Windows":
            sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
            has_loader = os.path.isfile(os.path.join(sys32, "vulkan-1.dll"))
        else:
            has_loader = any(
                os.path.isfile(p)
                for p in (
                    "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
                    "/usr/lib64/libvulkan.so.1",
                    "/usr/lib/libvulkan.so.1",
                    "/lib/x86_64-linux-gnu/libvulkan.so.1",
                )
            )
            if not has_loader:
                try:
                    import ctypes.util
                    has_loader = bool(ctypes.util.find_library("vulkan"))
                except Exception:
                    has_loader = False

        if not has_loader:
            _VULKAN_PROBE_CACHE = {
                "available": False, "is_igpu": False, "is_legacy_igpu": False,
                "device_name": "", "reason": "Vulkan loader library missing",
            }
            return dict(_VULKAN_PROBE_CACHE)

        # Check Linux hardware ICD presence before spawning probe
        if sys_name != "Windows":
            icd_dirs = ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d")
            has_hw_icd = False
            for idir in icd_dirs:
                if os.path.isdir(idir):
                    for fn in os.listdir(idir):
                        low = fn.lower()
                        if any(v in low for v in ("radeon", "amd", "intel", "anv", "radv", "nvidia")) and "lvp" not in low:
                            has_hw_icd = True
                            break
                if has_hw_icd:
                    break
            if not has_hw_icd:
                _VULKAN_PROBE_CACHE = {
                    "available": False, "is_igpu": False, "is_legacy_igpu": False,
                    "device_name": "", "reason": "No hardware Vulkan ICD found",
                }
                return dict(_VULKAN_PROBE_CACHE)

        probe_ok, devices, probe_detail = _run_vulkan_ctypes_probe(timeout_s=timeout_s)
        if not probe_ok:
            _VULKAN_PROBE_CACHE = {
                "available": False, "is_igpu": False, "is_legacy_igpu": False,
                "device_name": "", "reason": f"Vulkan probe failed: {probe_detail}",
            }
            return dict(_VULKAN_PROBE_CACHE)

        if not devices:
            devices = _detect_os_gpu_adapters(sys_name)

        good_discrete: List[str] = []
        good_igpu: List[str] = []
        good_other: List[str] = []
        legacy_names: List[str] = []

        for dev_type, dev_name in devices:
            low = dev_name.lower()
            if dev_type == 4 or _SOFTWARE_VK_RE.search(low):
                continue
            if is_legacy_vulkan_igpu(dev_name):
                legacy_names.append(dev_name)
                continue
            if dev_type == 2:
                good_discrete.append(dev_name)
            elif dev_type == 1 or any(k in low for k in ("intel", "uhd", "iris", "integrated")):
                good_igpu.append(dev_name)
            else:
                good_other.append(dev_name)

        if good_discrete:
            chosen = good_discrete[0]
            _VULKAN_PROBE_CACHE = {
                "available": True, "is_igpu": False, "is_legacy_igpu": False,
                "device_name": chosen, "reason": f"Dedicated Vulkan GPU: {chosen}",
            }
        elif good_other:
            chosen = good_other[0]
            _VULKAN_PROBE_CACHE = {
                "available": True, "is_igpu": False, "is_legacy_igpu": False,
                "device_name": chosen, "reason": f"Vulkan GPU: {chosen}",
            }
        elif good_igpu:
            chosen = good_igpu[0]
            _VULKAN_PROBE_CACHE = {
                "available": True, "is_igpu": True, "is_legacy_igpu": False,
                "device_name": chosen, "reason": f"Modern integrated Vulkan GPU: {chosen}",
            }
        elif legacy_names:
            chosen = legacy_names[0]
            print(f"[WCPP] Legacy iGPU '{chosen}' blacklisted for Vulkan; routing to wcpp_cpu.", flush=True)
            _VULKAN_PROBE_CACHE = {
                "available": False, "is_igpu": True, "is_legacy_igpu": True,
                "device_name": chosen, "reason": f"Legacy iGPU blacklisted: {chosen}",
            }
        else:
            _VULKAN_PROBE_CACHE = {
                "available": False, "is_igpu": False, "is_legacy_igpu": False,
                "device_name": "", "reason": "No hardware Vulkan GPU devices found",
            }
        return dict(_VULKAN_PROBE_CACHE)


def get_vulkan_device_info() -> Dict[str, Any]:
    """Returns cached Vulkan probe metadata (available, is_igpu, is_legacy_igpu, device_name)."""
    return probe_vulkan_gpu_info(force=False)


def is_vulkan_igpu() -> bool:
    """True when the active Vulkan adapter is an integrated GPU (shares RAM/L3 with CPU)."""
    info = probe_vulkan_gpu_info(force=False)
    return bool(info.get("is_igpu", False))


def has_vulkan_gpu_support(bin_path: Optional[str] = None) -> bool:
    """
    Checks whether a non-NVIDIA, non-blacklisted Vulkan GPU accelerator is available.
    Verifies ggml-vulkan next to whisper-server (if supplied) and runs the short cached
    Vulkan hardware probe + legacy iGPU blacklist.
    """
    sys_name = platform.system()
    if sys_name == "Darwin":
        return False

    if bin_path:
        bdir = os.path.dirname(os.path.abspath(bin_path))
        vk_lib = "ggml-vulkan.dll" if sys_name == "Windows" else "libggml-vulkan.so"
        if not os.path.isfile(os.path.join(bdir, vk_lib)):
            return False

    info = probe_vulkan_gpu_info(force=False)
    return bool(info.get("available", False))


def float32_to_wav_bytes(audio_f32: np.ndarray, sr: int = 16000) -> bytes:
    """Encodes a mono float32 array in [-1, 1] as in-memory 16-bit PCM WAV bytes."""
    pcm = np.clip(audio_f32, -1.0, 1.0)
    i16 = (pcm * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(i16.tobytes())
    return buf.getvalue()


def _multipart_post_json(
    url: str,
    fields: Dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    timeout_s: float = 180.0,
) -> Dict[str, Any]:
    boundary = "----BadWordsWcppBoundary987654"
    parts: List[bytes] = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_wcpp_verbose_words(
    resp_json: Dict[str, Any],
    offset_s: float,
    filter_fn=None,
) -> List[Dict[str, Any]]:
    """
    Extracts whole-word timestamps from whisper-server verbose_json response.
    # INVARIANT: Glue BPE subword pieces (tokens not starting with whitespace)
    # into whole words BEFORE CTC alignment, and guard zero-width raw spans
    # (end <= start) so rough whisper.cpp timestamps never trigger false aborts.
    """
    words_out: List[Dict[str, Any]] = []
    segs = resp_json.get("segments") or []
    for seg in segs:
        raw_items = seg.get("words") or []
        if raw_items:
            glued: List[Dict[str, Any]] = []
            for w in raw_items:
                txt = str(w.get("word", ""))
                if not txt:
                    continue
                # Skip special whisper markers such as [_BEG_], [MUSIC], [_EOT_]
                stripped = txt.strip()
                if stripped.startswith("[") and stripped.endswith("]"):
                    continue
                ws = float(w.get("start", 0.0)) + offset_s
                we = float(w.get("end", ws)) + offset_s
                if we <= ws:
                    we = ws + 0.04
                prob = float(w.get("probability", w.get("p", 1.0)))

                if glued and not txt[0].isspace():
                    glued[-1]["word"] += txt
                    glued[-1]["end"] = round(max(glued[-1]["end"], we, glued[-1]["start"] + 0.04), 4)
                    glued[-1]["probability"] = min(glued[-1]["probability"], prob)
                else:
                    glued.append({
                        "word": txt,
                        "start": round(ws, 4),
                        "end": round(max(we, ws + 0.04), 4),
                        "probability": prob,
                    })
            seg_kept = [g for g in glued if g["word"].strip()]
            if filter_fn is not None:
                seg_kept = filter_fn(seg_kept)
            words_out.extend(seg_kept)
        elif str(seg.get("text", "")).strip():
            s0 = float(seg.get("start", 0.0)) + offset_s
            s1 = max(s0 + 0.06, float(seg.get("end", s0 + 0.5)) + offset_s)
            tok_words = str(seg["text"]).strip().split()
            dur = max(0.06, s1 - s0)
            tot_c = sum(max(1, len(x)) for x in tok_words)
            cur = s0
            seg_kept: List[Dict[str, Any]] = []
            for tw in tok_words:
                wd = max(0.04, dur * (max(1, len(tw)) / float(tot_c)))
                seg_kept.append({
                    "word": " " + tw,
                    "start": round(cur, 4),
                    "end": round(cur + wd, 4),
                    "probability": 0.85,
                })
                cur += wd
            if filter_fn is not None:
                seg_kept = filter_fn(seg_kept)
            words_out.extend(seg_kept)
    return words_out


def find_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class WhisperCppServer:
    """
    Manages a preloaded ephemeral loopback `whisper-server` subprocess.
    Never passes `-mc 0` so `--prompt` verbatim priming remains active on every chunk.
    """

    def __init__(
        self,
        server_bin: str,
        model_path: str,
        model_name: str = "large-v3",
        use_gpu: bool = True,
        threads: int = 4,
        use_dtw: bool = False,
        startup_timeout_s: float = 45.0,
        lang: Optional[str] = None,
        no_language_probabilities: Optional[bool] = None,
    ):
        self.server_bin = server_bin
        self.model_path = model_path
        self.model_name = normalize_wcpp_model_name(model_name)
        self.use_gpu = bool(use_gpu)
        self.threads = max(1, int(threads))
        self.use_dtw = bool(use_dtw)
        self.startup_timeout_s = float(startup_timeout_s)
        self.default_lang = normalize_language_code(lang)
        if no_language_probabilities is None:
            self.no_language_probabilities = bool(self.default_lang)
        else:
            self.no_language_probabilities = bool(no_language_probabilities)
        self.port: int = 0
        self.proc: Optional[subprocess.Popen] = None
        self.startup_log: str = ""
        self._stdout_tail: collections.deque = collections.deque(maxlen=250)
        self._stdout_lock = threading.Lock()
        self._drain_thread: Optional[threading.Thread] = None
        self._job_handle: Optional[int] = None

    def _get_stdout_tail(self) -> str:
        with self._stdout_lock:
            return "\n".join(self._stdout_tail)

    def _start_stdout_drain(self) -> None:
        pipe = getattr(self.proc, "stdout", None) if self.proc is not None else None
        if pipe is None:
            return
        buf = self._stdout_tail
        lock = self._stdout_lock
        with lock:
            buf.clear()

        def _drain_stdout():
            try:
                for line in iter(pipe.readline, ""):
                    s = line.rstrip("\r\n")
                    if s:
                        with lock:
                            buf.append(s)
            except Exception:
                pass

        t = threading.Thread(target=_drain_stdout, name="wcpp-stdout-drain", daemon=True)
        t.start()
        self._drain_thread = t

    def start(self) -> float:
        self.port = find_free_loopback_port()
        bin_dir = os.path.dirname(os.path.abspath(self.server_bin))
        safe_bin_dir = _get_short_path_safe(bin_dir)
        safe_server_bin = _get_short_path_safe(self.server_bin)

        # Launch from model's directory with bare ASCII filename to bypass whisper.cpp's
        # std::codecvt_utf8 non-ASCII path bug on Windows drives with 8.3 names disabled.
        model_abs = os.path.abspath(self.model_path)
        model_dir = os.path.dirname(model_abs) or bin_dir
        model_fname = os.path.basename(model_abs)

        env = os.environ.copy()
        if os.name == "nt" or platform.system() == "Windows":
            path_entries = [p for p in (safe_bin_dir, bin_dir) if p]
            env["PATH"] = os.pathsep.join(dict.fromkeys(path_entries)) + os.pathsep + env.get("PATH", "")
        elif platform.system() == "Darwin":
            cur = env.get("DYLD_LIBRARY_PATH", "")
            env["DYLD_LIBRARY_PATH"] = bin_dir + (":" + cur if cur else "")
        else:
            cur = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = bin_dir + (":" + cur if cur else "")

        cmd = [
            safe_server_bin,
            "-m", model_fname,
            "--host", "127.0.0.1",
            "--port", str(self.port),
            "-t", str(self.threads),
            "-bs", "1",
            "-bo", "1",
            "-nf",
            "-nth", "0.70",
            "-lpt", "-0.85",
            "-et", "2.60",
        ]
        if not self.use_gpu:
            cmd.append("-ng")
        if self.default_lang:
            cmd.extend(["-l", self.default_lang])
        if self.no_language_probabilities:
            cmd.append("-nlp")
        if self.use_dtw:
            dtw_tag = WCPP_DTW_NAMES.get(self.model_name, "large.v3")
            cmd.extend(["-dtw", dtw_tag])

        sp_kwargs: Dict[str, Any] = {}
        if os.name == "nt" or platform.system() == "Windows":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
            sp_kwargs = {
                "startupinfo": si,
                "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                "stdin": subprocess.DEVNULL,
            }

        t0 = time.perf_counter()
        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=model_dir,
            **sp_kwargs,
        )
        self._job_handle = _create_kill_on_close_job(self.proc)
        self._start_stdout_drain()

        deadline = t0 + self.startup_timeout_s
        ready = False
        while time.perf_counter() < deadline:
            if self.proc.poll() is not None:
                rc = self.proc.returncode
                if self._drain_thread is not None:
                    self._drain_thread.join(timeout=0.5)
                out = self._get_stdout_tail()
                self.startup_log = out
                self.stop()
                raise RuntimeError(
                    f"whisper-server exited early (code={rc}): {out[-1200:]}"
                )
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.4):
                    ready = True
                    break
            except OSError:
                time.sleep(0.15)

        if not ready:
            if self._drain_thread is not None:
                self._drain_thread.join(timeout=0.3)
            out = self._get_stdout_tail()
            self.startup_log = out
            self.stop()
            tail_msg = f": {out[-1200:]}" if out else ""
            raise RuntimeError(f"whisper-server timed out waiting for loopback port{tail_msg}")

        return time.perf_counter() - t0

    def transcribe_chunk(
        self,
        chunk_audio_16k: np.ndarray,
        offset_s: float,
        lang: Optional[str],
        prompt_str: str,
        filter_fn=None,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        if self.proc is None or self.proc.poll() is not None:
            raise RuntimeError("whisper-server process is not running")
        norm_req_lang = normalize_language_code(lang)
        if len(chunk_audio_16k) < 400:
            return [], norm_req_lang or lang

        wav_bytes = float32_to_wav_bytes(chunk_audio_16k, sr=16000)
        fields: Dict[str, str] = {
            "temperature": "0.0",
            "temperature_inc": "0.0",
            "response_format": "verbose_json",
        }
        if norm_req_lang:
            fields["language"] = norm_req_lang
            fields["no_language_probabilities"] = "true"
        else:
            fields["language"] = "auto"
        if prompt_str:
            fields["prompt"] = prompt_str

        url = f"http://127.0.0.1:{self.port}/inference"
        resp = _multipart_post_json(url, fields, "file", "chunk.wav", wav_bytes)
        raw_det = resp.get("language")
        det_lang = normalize_language_code(raw_det) or norm_req_lang or (raw_det if raw_det else lang)
        words = parse_wcpp_verbose_words(resp, offset_s=offset_s, filter_fn=filter_fn)
        return words, det_lang

    def stop(self) -> None:
        proc = self.proc
        job = self._job_handle
        self._job_handle = None
        if proc is None:
            _close_job_handle(job)
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except Exception:
                    proc.kill()
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            _close_job_handle(job)
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            if self._drain_thread is not None and self._drain_thread.is_alive():
                try:
                    self._drain_thread.join(timeout=1.0)
                except Exception:
                    pass
            self._drain_thread = None
            self.proc = None

    def __enter__(self) -> "WhisperCppServer":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()
