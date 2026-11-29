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

import io
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import urllib.request
import wave
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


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

    try:
        from huggingface_hub import hf_hub_download
        downloaded = hf_hub_download(
            repo_id=WCPP_HF_REPO,
            filename=fname,
            local_dir=target_dir,
        )
        if downloaded and os.path.isfile(downloaded) and os.path.getsize(downloaded) > 1024 * 1024:
            return downloaded
    except ImportError:
        pass

    # Pure-stdlib HTTPS fallback when huggingface_hub is absent in minimal installs
    import urllib.request
    dest_path = os.path.join(target_dir, fname)
    tmp_path = dest_path + ".part"
    url = f"https://huggingface.co/{WCPP_HF_REPO}/resolve/main/{fname}"
    req = urllib.request.Request(url, headers={"User-Agent": "BadWords/4.2"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        with open(tmp_path, "wb") as out_f:
            while True:
                blk = resp.read(1024 * 512)
                if not blk:
                    break
                out_f.write(blk)
    if os.path.isfile(tmp_path) and os.path.getsize(tmp_path) > 1024 * 1024:
        os.replace(tmp_path, dest_path)
        return dest_path
    try:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    except Exception:
        pass
    return None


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


def has_vulkan_gpu_support(bin_path: Optional[str] = None) -> bool:
    """
    Checks whether a non-NVIDIA Vulkan GPU accelerator is likely available.
    Checks for libggml-vulkan next to whisper-server (if supplied) and OS Vulkan
    runtime / hardware adapter presence.
    """
    sys_name = platform.system()
    if sys_name == "Darwin":
        return False

    if bin_path:
        bdir = os.path.dirname(os.path.abspath(bin_path))
        vk_lib = "ggml-vulkan.dll" if sys_name == "Windows" else "libggml-vulkan.so"
        if not os.path.isfile(os.path.join(bdir, vk_lib)):
            return False

    if sys_name == "Windows":
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        if not os.path.isfile(os.path.join(sys32, "vulkan-1.dll")):
            return False
        # Check for AMD / Intel / non-software adapter via registry or vulkaninfo
        vinfo = shutil.which("vulkaninfo")
        if vinfo:
            try:
                kwargs: Dict[str, Any] = {}
                if os.name == "nt":
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
                    si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
                    kwargs = {"startupinfo": si, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
                res = subprocess.run([vinfo, "--summary"], capture_output=True, text=True, timeout=4, **kwargs)
                out = (res.stdout or "").lower()
                if res.returncode == 0 and any(k in out for k in ("amd", "radeon", "intel", "arc", "nvidia", "discrete_gpu", "integrated_gpu")):
                    if "llvmpipe" not in out or ("discrete_gpu" in out or "integrated_gpu" in out):
                        return True
            except Exception:
                pass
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
                            low = str(desc).lower()
                            if any(v in low for v in ("amd", "radeon", "intel", "arc", "iris", "uhd")):
                                return True
                    except OSError:
                        continue
        except Exception:
            pass
        return False

    # Linux Vulkan detection
    has_libvk = any(
        os.path.isfile(p)
        for p in (
            "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
            "/usr/lib64/libvulkan.so.1",
            "/usr/lib/libvulkan.so.1",
            "/lib/x86_64-linux-gnu/libvulkan.so.1",
        )
    )
    if not has_libvk:
        try:
            import ctypes.util
            has_libvk = bool(ctypes.util.find_library("vulkan"))
        except Exception:
            has_libvk = False
    if not has_libvk:
        return False

    # Check DRM vendor PCI IDs (0x1002 = AMD, 0x8086 = Intel) and Vulkan ICD JSONs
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
        return False

    try:
        drm_dir = "/sys/class/drm"
        if os.path.isdir(drm_dir):
            for card in os.listdir(drm_dir):
                vpath = os.path.join(drm_dir, card, "device", "vendor")
                if os.path.isfile(vpath):
                    with open(vpath, "r", encoding="utf-8", errors="ignore") as vf:
                        vid = vf.read().strip().lower()
                    if vid in ("0x1002", "0x8086", "0x10de"):
                        return True
    except Exception:
        pass
    return has_hw_icd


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
    ):
        self.server_bin = server_bin
        self.model_path = model_path
        self.model_name = normalize_wcpp_model_name(model_name)
        self.use_gpu = bool(use_gpu)
        self.threads = max(1, int(threads))
        self.use_dtw = bool(use_dtw)
        self.startup_timeout_s = float(startup_timeout_s)
        self.port: int = 0
        self.proc: Optional[subprocess.Popen] = None
        self.startup_log: str = ""

    def start(self) -> float:
        self.port = find_free_loopback_port()
        bin_dir = os.path.dirname(os.path.abspath(self.server_bin))
        env = os.environ.copy()
        if os.name == "nt" or platform.system() == "Windows":
            env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
        elif platform.system() == "Darwin":
            cur = env.get("DYLD_LIBRARY_PATH", "")
            env["DYLD_LIBRARY_PATH"] = bin_dir + (":" + cur if cur else "")
        else:
            cur = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = bin_dir + (":" + cur if cur else "")

        cmd = [
            self.server_bin,
            "-m", self.model_path,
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
            cwd=bin_dir,
            **sp_kwargs,
        )

        deadline = t0 + self.startup_timeout_s
        ready = False
        while time.perf_counter() < deadline:
            if self.proc.poll() is not None:
                out = self.proc.stdout.read() if self.proc.stdout else ""
                self.startup_log = out
                raise RuntimeError(
                    f"whisper-server exited early (code={self.proc.returncode}): {out[-1200:]}"
                )
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.4):
                    ready = True
                    break
            except OSError:
                time.sleep(0.15)

        if not ready:
            self.stop()
            raise RuntimeError("whisper-server timed out waiting for loopback port")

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
        if len(chunk_audio_16k) < 400:
            return [], lang

        wav_bytes = float32_to_wav_bytes(chunk_audio_16k, sr=16000)
        fields: Dict[str, str] = {
            "temperature": "0.0",
            "temperature_inc": "0.0",
            "response_format": "verbose_json",
        }
        if lang and str(lang).lower() not in ("auto", "none"):
            fields["language"] = str(lang).lower()
        else:
            fields["language"] = "auto"
        if prompt_str:
            fields["prompt"] = prompt_str

        url = f"http://127.0.0.1:{self.port}/inference"
        resp = _multipart_post_json(url, fields, "file", "chunk.wav", wav_bytes)
        det_lang = resp.get("language") or lang
        words = parse_wcpp_verbose_words(resp, offset_s=offset_s, filter_fn=filter_fn)
        return words, det_lang

    def stop(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=4)
                except Exception:
                    self.proc.kill()
                    try:
                        self.proc.wait(timeout=2)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            try:
                if self.proc.stdout:
                    self.proc.stdout.close()
            except Exception:
                pass
            self.proc = None

    def __enter__(self) -> "WhisperCppServer":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()
