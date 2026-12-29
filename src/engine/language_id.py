#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: language_id.py
ROLE: Core Engine (Pre-Whisper ONNX Spoken Language Identification)
DESCRIPTION:
Lightweight pure-onnxruntime + numpy spoken language identification engine for
Multilingual (Experimental) mode. Classifies each VAD utterance unit BEFORE
Whisper runs so every Whisper chunk receives an explicit ISO-639-1 language code
(never `language=None` / `"auto"`). Zero PyTorch/librosa/faster-whisper dependency.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from config.languages import SUPPORTED_LANGUAGES
from engine.asr_v2 import (
    _detect_physical_cpu_cores,
    _split_oversized_cluster,
    get_aligner_cache_dir,
    probe_onnxruntime_health,
)
from engine.wcpp_backend import normalize_language_code


MULTILINGUAL_LANG_TOKEN = "multilingual"

LID_MODEL_SPEC: Dict[str, Any] = {
    "repo_id": "onnx-community/whisper-base",
    "dir_name": "whisper-base-lid-ONNX",
    "approx_bytes": 77_000_000,
    "required_files": (
        "onnx/encoder_model_quantized.onnx",
        "onnx/decoder_model_quantized.onnx",
        "added_tokens.json",
        "preprocessor_config.json",
        "config.json",
    ),
}

_MIN_ONNX_BYTES = 5_000_000


def resolve_default_fallback_language(
    prefs: Optional[dict],
    gui_lang: Optional[str] = None,
) -> str:
    """
    Resolves the effective fallback ISO-639-1 language code for Multilingual mode:
      - If `multilingual_fallback_manual` is True and `multilingual_fallback_lang`
        is a supported Whisper language, returns that manual selection.
      - Otherwise follows `gui_lang` (or `prefs['gui_lang']`), falling back to 'en'.
    """
    p = prefs if isinstance(prefs, dict) else {}
    if bool(p.get("multilingual_fallback_manual", False)):
        norm = normalize_language_code(p.get("multilingual_fallback_lang"))
        if norm and norm in SUPPORTED_LANGUAGES:
            return norm
    raw_gl = gui_lang if gui_lang else p.get("gui_lang")
    gl = normalize_language_code(raw_gl or "en")
    if gl and gl in SUPPORTED_LANGUAGES:
        return gl
    return "en"


def get_lid_model_dir(primary_models_dir: str) -> str:
    """Returns the local cache directory path for the whisper-base ONNX LID model."""
    return os.path.join(get_aligner_cache_dir(primary_models_dir), LID_MODEL_SPEC["dir_name"])


def is_lid_model_cached(primary_models_dir: str) -> bool:
    """
    Pure zero-subprocess filesystem check returning True iff every required file
    for the whisper-base ONNX LID model exists and ONNX weights are >= 5 MB.
    """
    if not primary_models_dir:
        return False
    base = get_lid_model_dir(primary_models_dir)
    if not os.path.isdir(base):
        return False
    for rel in LID_MODEL_SPEC["required_files"]:
        fp = os.path.join(base, rel.replace("/", os.sep))
        if not os.path.isfile(fp):
            return False
        if rel.endswith(".onnx") and os.path.getsize(fp) < _MIN_ONNX_BYTES:
            return False
    return True


def find_lid_model_dir(primary_models_dir: str) -> Optional[str]:
    """Returns the local LID model directory if fully cached, else None."""
    if is_lid_model_cached(primary_models_dir):
        return get_lid_model_dir(primary_models_dir)
    return None


def ensure_lid_model(
    primary_models_dir: str,
    status_callback: Optional[Callable[[str], None]] = None,
    progress_callback: Optional[Callable[[int], None]] = None,
    timeout_s: float = 15.0,
    is_cancelled_cb: Optional[Callable[[], bool]] = None,
) -> Optional[str]:
    """
    Ensures the lightweight quantized whisper-base ONNX LID model is cached locally
    under `models/aligners/whisper-base-lid-ONNX/`.
    Emits `DL_STATUS: lid` and `DL_PROGRESS: 0..100` for parent UI progress parsing.
    Returns local directory on success, or None on failure / offline / cancel.
    """
    existing = find_lid_model_dir(primary_models_dir)
    if existing:
        return existing
    if not primary_models_dir:
        return None
    if is_cancelled_cb and is_cancelled_cb():
        return None

    target_dir = get_lid_model_dir(primary_models_dir)
    try:
        os.makedirs(target_dir, exist_ok=True)
    except Exception:
        return None

    if status_callback:
        try:
            status_callback(LID_MODEL_SPEC["repo_id"])
        except Exception:
            pass
    print("DL_STATUS: lid", flush=True)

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
    prev_etag_to = os.environ.get("HF_HUB_ETAG_TIMEOUT")
    prev_dl_to = os.environ.get("HF_HUB_DOWNLOAD_TIMEOUT")
    eff_timeout = max(3.0, float(timeout_s or 15.0))
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "0"
    os.environ["TQDM_DISABLE"] = "1"
    os.environ["HF_HUB_ETAG_TIMEOUT"] = str(int(eff_timeout))
    os.environ["HF_HUB_DOWNLOAD_TIMEOUT"] = str(int(eff_timeout))

    approx_bytes = float(LID_MODEL_SPEC.get("approx_bytes") or 77_000_000)
    dl_state: Dict[str, Any] = {
        "last_pct": -1,
        "tqdm_active": False,
        "stop": False,
        "bars": {},
        "lock": threading.Lock(),
    }

    def _emit_pct(pct: int) -> None:
        p = max(0, min(100, int(pct)))
        if p > dl_state["last_pct"]:
            dl_state["last_pct"] = p
            print(f"DL_PROGRESS: {p}", flush=True)
            if progress_callback is not None:
                try:
                    progress_callback(p)
                except Exception:
                    pass

    def _byte_watcher() -> None:
        base_sz = None
        while not dl_state["stop"]:
            time.sleep(0.4)
            if dl_state["stop"] or dl_state["tqdm_active"]:
                continue
            try:
                total_sz = 0
                for root_d, _dirs, files in os.walk(target_dir):
                    for fn in files:
                        if fn.endswith((".lock", ".json", ".txt")):
                            continue
                        fp = os.path.join(root_d, fn)
                        try:
                            if os.path.islink(fp):
                                continue
                            st = os.stat(fp)
                            blocks = getattr(st, "st_blocks", None)
                            if blocks is not None:
                                sz = min(st.st_size, int(blocks) * 512)
                            else:
                                sz = st.st_size
                            total_sz += sz
                        except Exception:
                            pass
                if base_sz is None:
                    base_sz = total_sz
                delta_sz = max(0, total_sz - base_sz)
                if delta_sz > 0 and approx_bytes > 0:
                    _emit_pct(min(99, int((delta_sz * 100.0) / approx_bytes)))
            except Exception:
                pass

    try:
        watcher = threading.Thread(target=_byte_watcher, name="bw-lid-byte-watcher", daemon=True)
        watcher.start()
        try:
            from engine.hf_progress import make_silent_tqdm_class

            _LidSilentTqdm = make_silent_tqdm_class(
                dl_state,
                _emit_pct,
                expected_bytes=approx_bytes,
                main_threshold=4_000_000.0,
                min_byte_total=256 * 1024.0,
            )

            from huggingface_hub import snapshot_download
            patterns = list(LID_MODEL_SPEC["required_files"])
            try:
                snapshot_download(
                    repo_id=LID_MODEL_SPEC["repo_id"],
                    allow_patterns=patterns,
                    local_dir=target_dir,
                    tqdm_class=_LidSilentTqdm,
                )
            except TypeError:
                snapshot_download(
                    repo_id=LID_MODEL_SPEC["repo_id"],
                    allow_patterns=patterns,
                    local_dir=target_dir,
                )
            dl_state["stop"] = True
            _emit_pct(100)
        except Exception:
            dl_state["stop"] = True
            return None
        finally:
            dl_state["stop"] = True
    finally:
        print("DL_STATUS: model", flush=True)
        for env_k, prev_v in (
            ("HF_HUB_DISABLE_PROGRESS_BARS", prev_hf_pb),
            ("TQDM_DISABLE", prev_tqdm),
            ("HF_HUB_ETAG_TIMEOUT", prev_etag_to),
            ("HF_HUB_DOWNLOAD_TIMEOUT", prev_dl_to),
        ):
            if prev_v is None:
                os.environ.pop(env_k, None)
            else:
                os.environ[env_k] = prev_v

    return target_dir if is_lid_model_cached(primary_models_dir) else None


# =============================================================================
# PURE-NUMPY EXACT WHISPER 80-BIN SLANEY LOG-MEL EXTRACTOR
# =============================================================================

_WHISPER_SR = 16000
_WHISPER_N_FFT = 400
_WHISPER_HOP = 160
_WHISPER_N_MELS = 80
_WHISPER_N_SAMPLES = 480000  # 30 seconds at 16 kHz
_WHISPER_N_FRAMES = 3000


def _build_slaney_mel_filters(
    sr: int = _WHISPER_SR,
    n_fft: int = _WHISPER_N_FFT,
    n_mels: int = _WHISPER_N_MELS,
) -> np.ndarray:
    """
    Constructs the exact Slaney-normalized 80-bin mel filterbank used by Whisper
    without librosa or PyTorch. Guards log() with 1e-12 to emit zero RuntimeWarnings.
    """
    f_min = 0.0
    f_max = sr / 2.0
    min_log_hz = 1000.0
    f_sp = 200.0 / 3.0
    min_log_mel = min_log_hz / f_sp
    logstep = float(np.log(6.4) / 27.0)

    def _hz_to_mel(freqs: np.ndarray) -> np.ndarray:
        f = np.asarray(freqs, dtype=np.float64)
        lin = f / f_sp
        log_part = min_log_mel + np.log(np.maximum(f, 1e-12) / min_log_hz) / logstep
        return np.where(f >= min_log_hz, log_part, lin)

    def _mel_to_hz(mels: np.ndarray) -> np.ndarray:
        m = np.asarray(mels, dtype=np.float64)
        lin = f_sp * m
        exp_part = min_log_hz * np.exp(logstep * (m - min_log_mel))
        return np.where(m >= min_log_mel, exp_part, lin)

    mel_min = float(_hz_to_mel(np.array([f_min]))[0])
    mel_max = float(_hz_to_mel(np.array([f_max]))[0])
    mel_pts = np.linspace(mel_min, mel_max, n_mels + 2, dtype=np.float64)
    filter_freqs = _mel_to_hz(mel_pts)
    fft_freqs = np.linspace(0.0, f_max, n_fft // 2 + 1, dtype=np.float64)

    filter_diff = np.diff(filter_freqs)
    slopes = filter_freqs[:, None] - fft_freqs[None, :]
    down_slopes = (-slopes[:-2]) / np.maximum(filter_diff[:-1, None], 1e-12)
    up_slopes = slopes[2:] / np.maximum(filter_diff[1:, None], 1e-12)
    fb = np.maximum(0.0, np.minimum(down_slopes, up_slopes))

    enorm = 2.0 / np.maximum(filter_freqs[2 : n_mels + 2] - filter_freqs[:n_mels], 1e-12)
    fb *= enorm[:, None]
    return fb.astype(np.float32)


_MEL_FB: np.ndarray = _build_slaney_mel_filters(_WHISPER_SR, _WHISPER_N_FFT, _WHISPER_N_MELS)
_HANN_WIN: np.ndarray = np.hanning(_WHISPER_N_FFT + 1)[:-1].astype(np.float32)


def compute_whisper_log_mel_30s(audio_16k: np.ndarray) -> np.ndarray:
    """
    Computes exact Whisper 30-second log-mel spectrogram features of shape `[1, 80, 3000]`
    in float32 using pure NumPy.
    """
    arr = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
    if len(arr) >= _WHISPER_N_SAMPLES:
        padded = arr[:_WHISPER_N_SAMPLES]
    else:
        padded = np.zeros(_WHISPER_N_SAMPLES, dtype=np.float32)
        if len(arr) > 0:
            padded[: len(arr)] = arr

    half_n_fft = _WHISPER_N_FFT // 2
    if len(padded) > half_n_fft:
        sig = np.pad(padded, (half_n_fft, half_n_fft), mode="reflect")
    else:
        sig = np.pad(padded, (half_n_fft, half_n_fft), mode="constant")

    frames = np.lib.stride_tricks.sliding_window_view(sig, _WHISPER_N_FFT)[::_WHISPER_HOP]
    frames = frames[:_WHISPER_N_FRAMES]
    if frames.shape[0] < _WHISPER_N_FRAMES:
        pad_rows = _WHISPER_N_FRAMES - frames.shape[0]
        frames = np.pad(frames, ((0, pad_rows), (0, 0)), mode="constant")

    windowed = frames * _HANN_WIN[None, :]
    spec = np.fft.rfft(windowed, axis=-1)
    mag2 = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float32, copy=False)

    mel = _MEL_FB @ mag2.T
    log_spec = np.log10(np.maximum(mel, 1e-10))
    max_val = float(np.max(log_spec))
    log_spec = np.maximum(log_spec, max_val - 8.0)
    log_spec = (log_spec + 4.0) / 4.0
    return log_spec[None, :, :].astype(np.float32, copy=False)


# =============================================================================
# ONNX WHISPER-BASE SPOKEN LANGUAGE IDENTIFIER
# =============================================================================

class WhisperTinyOnnxLid:
    """
    Lightweight pure-onnxruntime spoken language classifier backed by
    `onnx-community/whisper-base` quantized encoder + single-step decoder.
    """

    def __init__(self, models_dir: str = "", explicit_dir: Optional[str] = None):
        self.available = False
        self.enc_sess = None
        self.dec_sess = None
        self.sot_id: int = 50258
        self.lang_codes: List[str] = []
        self.lang_ids: np.ndarray = np.zeros((0,), dtype=np.int64)
        self._dec_output_names: Optional[List[str]] = None

        ort_ok, ort_reason = probe_onnxruntime_health()
        if not ort_ok:
            print(f"[LID] {ort_reason}", flush=True)
            return

        model_dir = explicit_dir if explicit_dir else find_lid_model_dir(models_dir)
        if not model_dir or not os.path.isdir(model_dir):
            return

        enc_path = os.path.join(model_dir, "onnx", "encoder_model_quantized.onnx")
        dec_path = os.path.join(model_dir, "onnx", "decoder_model_quantized.onnx")
        tokens_path = os.path.join(model_dir, "added_tokens.json")
        if not (os.path.isfile(enc_path) and os.path.isfile(dec_path) and os.path.isfile(tokens_path)):
            return

        try:
            with open(tokens_path, "r", encoding="utf-8") as f:
                added = json.load(f)

            self.sot_id = int(added["<|startoftranscript|>"])
            codes: List[str] = []
            ids: List[int] = []
            for tok, tok_id in added.items():
                if isinstance(tok, str) and tok.startswith("<|") and tok.endswith("|>"):
                    code = tok[2:-2]
                    if code in SUPPORTED_LANGUAGES:
                        codes.append(code)
                        ids.append(int(tok_id))
            if not codes:
                return
            self.lang_codes = codes
            self.lang_ids = np.asarray(ids, dtype=np.int64)

            import onnxruntime as ort
            opts = ort.SessionOptions()
            phys_cores = _detect_physical_cpu_cores()
            opts.intra_op_num_threads = max(1, min(6, phys_cores))
            opts.inter_op_num_threads = 1
            opts.log_severity_level = 4

            self.enc_sess = ort.InferenceSession(enc_path, sess_options=opts, providers=["CPUExecutionProvider"])
            self.dec_sess = ort.InferenceSession(dec_path, sess_options=opts, providers=["CPUExecutionProvider"])
            dec_outs = [o.name for o in self.dec_sess.get_outputs()]
            self._dec_output_names = ["logits"] if "logits" in dec_outs else None
            self.available = True
        except Exception as exc:
            print(f"[LID] Failed to initialize WhisperTinyOnnxLid: {exc}", flush=True)
            self.close()

    def detect_language(
        self,
        audio_16k: np.ndarray,
        sr: int = 16000,
        fallback_lang: str = "en",
    ) -> Tuple[str, float, float, List[Tuple[str, float]]]:
        """
        Classifies the spoken language of `audio_16k`.
        Returns `(best_lang, top1_prob, top2_prob, top3_list)`.
        """
        fb = normalize_language_code(fallback_lang) or "en"
        if fb not in SUPPORTED_LANGUAGES:
            fb = "en"
        if not self.available or self.enc_sess is None or self.dec_sess is None:
            return fb, 0.0, 0.0, []
        if audio_16k is None or len(audio_16k) < int(0.15 * sr):
            return fb, 0.0, 0.0, []

        seg = np.asarray(audio_16k[: 15 * sr], dtype=np.float32)
        feats = compute_whisper_log_mel_30s(seg)
        hs = self.enc_sess.run(None, {"input_features": feats})[0]

        dec_inputs = {
            "input_ids": np.array([[self.sot_id]], dtype=np.int64),
            "encoder_hidden_states": hs,
        }
        logits_full = self.dec_sess.run(self._dec_output_names, dec_inputs)[0]
        logits = np.asarray(logits_full[0, 0], dtype=np.float64)
        lang_logits = logits[self.lang_ids]
        shifted = lang_logits - np.max(lang_logits)
        exp_l = np.exp(shifted)
        probs = exp_l / np.maximum(np.sum(exp_l), 1e-12)

        order = np.argsort(-probs)
        top3: List[Tuple[str, float]] = [
            (self.lang_codes[int(idx)], float(probs[int(idx)]))
            for idx in order[:3]
        ]
        if not top3:
            return fb, 0.0, 0.0, []

        top1_lang, top1_prob = top3[0]
        top2_prob = top3[1][1] if len(top3) > 1 else 0.0
        # whisper-base groups Cantonese under Mandarin 'zh'
        if fb == "yue" and top1_lang == "zh":
            top1_lang = "yue"
            top3 = [("yue" if c == "zh" else c, p) for c, p in top3]
        return top1_lang, top1_prob, top2_prob, top3

    def close(self) -> None:
        """Releases ONNX Runtime encoder/decoder sessions cleanly."""
        self.enc_sess = None
        self.dec_sess = None
        self.available = False


WhisperOnnxLid = WhisperTinyOnnxLid


# =============================================================================
# MULTILINGUAL VAD CHUNKING & CONFIDENCE GATING
# =============================================================================

def _safe_lang_code(lang: Optional[str], fallback: str = "en") -> str:
    norm = normalize_language_code(lang)
    if norm and norm.lower() not in ("auto", "none", MULTILINGUAL_LANG_TOKEN):
        return norm
    fb_norm = normalize_language_code(fallback)
    if fb_norm and fb_norm.lower() not in ("auto", "none", MULTILINGUAL_LANG_TOKEN):
        return fb_norm
    return "en"


def build_multilingual_vad_chunks(
    audio_16k: np.ndarray,
    vad_intervals: List[Tuple[float, float]],
    lid_detector: Any,
    fallback_lang: str = "en",
    sr: int = 16000,
    min_dur: float = 8.0,
    max_dur: float = 22.0,
) -> Tuple[List[Tuple[float, float, float, float, str, float, str]], List[Dict[str, Any]]]:
    """
    Classifies speech islands with `lid_detector` BEFORE Whisper and builds
    strictly language-homogeneous chunks bounded at midpoints between clusters.

    Returns `(chunks_out, lang_meta)`:
      - `chunks_out`: `[(pad_s, pad_e, keep_s, keep_e, chunk_lang, confidence, source), ...]`
      - `lang_meta`: `[{"start": ..., "end": ..., "lang": ..., "confidence": ..., "source": ...}, ...]`
    """
    if audio_16k is None or len(audio_16k) == 0 or not vad_intervals:
        return [], []

    total_s = len(audio_16k) / float(sr)
    if total_s <= 0.0:
        return [], []

    fb = _safe_lang_code(fallback_lang, "en")

    # Sort and clamp VAD intervals
    cleaned_iv: List[Tuple[float, float]] = []
    for raw_s, raw_e in vad_intervals:
        s0 = max(0.0, float(raw_s))
        e0 = min(total_s, float(raw_e))
        if e0 > s0 + 0.02:
            cleaned_iv.append((s0, e0))
    if not cleaned_iv:
        return [], []
    cleaned_iv.sort(key=lambda x: (x[0], x[1]))

    # Step 1: Subdivide any single raw island > 15.0s, then group tiny intra-phrase gaps (< 0.35s) up to 12.0s
    split_iv: List[Tuple[float, float]] = []
    for s0, e0 in cleaned_iv:
        if (e0 - s0) > 15.0:
            split_iv.extend(_split_oversized_cluster(s0, e0, 15.0))
        else:
            split_iv.append((s0, e0))

    units: List[Dict[str, Any]] = []
    cur_s, cur_e = split_iv[0]
    for ns, ne in split_iv[1:]:
        gap = ns - cur_e
        if gap < 0.35 and (ne - cur_s) <= 12.0:
            cur_e = max(cur_e, ne)
        else:
            units.append({"start": cur_s, "end": cur_e})
            cur_s, cur_e = ns, ne
    units.append({"start": cur_s, "end": cur_e})

    # Step 2 & 3: Score each utterance unit and apply confidence gating
    for u in units:
        us, ue = u["start"], u["end"]
        dur = max(0.0, ue - us)
        a0 = max(0, int(round(us * sr)))
        a1 = min(len(audio_16k), int(round(ue * sr)))
        u_audio = audio_16k[a0:a1] if a1 > a0 else np.zeros((0,), dtype=np.float32)

        raw_top1_lang, top1_p, top2_p, top3 = lid_detector.detect_language(
            u_audio, sr=sr, fallback_lang=fb
        )
        top1_lang = _safe_lang_code(raw_top1_lang, fb)
        top1_p = float(top1_p or 0.0)
        top2_p = float(top2_p or 0.0)
        top3_clean: List[Tuple[str, float]] = [
            (_safe_lang_code(c, fb), float(p)) for c, p in (top3 or [])
        ]

        confident = False
        if dur >= 1.5:
            confident = (
                (top1_p >= 0.50 and (top1_p - top2_p) >= 0.20)
                or (top1_p >= 0.38 and (top1_p / max(top2_p, 1e-6)) >= 2.5)
            )
        elif dur >= 0.8:
            confident = (top1_p >= 0.72 and (top1_p - top2_p) >= 0.35)
        else:
            confident = False

        u["dur"] = dur
        u["top1_lang"] = top1_lang
        u["top1_prob"] = top1_p
        u["top2_prob"] = top2_p
        u["top3"] = top3_clean
        if confident:
            u["lang"] = top1_lang
            u["source"] = "lid"
        else:
            u["lang"] = None
            u["source"] = None

    # Step 3b: Language-agnostic recording-level corroboration
    # Demote isolated low-evidence outlier languages (e.g. stutter/breath artifacts)
    # unless backed by duration, repeated units, or an unmistakable standalone switch.
    total_voiced_s = sum(float(u["dur"]) for u in units)
    lang_conf_dur: Dict[str, float] = {}
    lang_conf_count: Dict[str, int] = {}
    lang_has_strong_single: Dict[str, bool] = {}
    for u in units:
        if u["source"] == "lid" and u["lang"] is not None:
            L = u["lang"]
            lang_conf_dur[L] = lang_conf_dur.get(L, 0.0) + float(u["dur"])
            lang_conf_count[L] = lang_conf_count.get(L, 0) + 1
            if (
                float(u["dur"]) >= 2.0
                and float(u["top1_prob"]) >= 0.85
                and (float(u["top1_prob"]) - float(u["top2_prob"])) >= 0.55
            ):
                lang_has_strong_single[L] = True

    corroborated_langs = set()
    for L in lang_conf_dur:
        if (
            total_voiced_s < 12.0
            or lang_conf_dur[L] >= 3.5
            or lang_conf_count.get(L, 0) >= 2
            or lang_has_strong_single.get(L, False)
        ):
            corroborated_langs.add(L)

    for u in units:
        if u["source"] == "lid" and u["lang"] not in corroborated_langs:
            u["lang"] = None
            u["source"] = None

    # Step 4: Resolve uncertain units (context -> corroborated prior -> fallback)
    n_u = len(units)
    for i, u in enumerate(units):
        if u["lang"] is not None:
            continue

        prev_idx = None
        for j in range(i - 1, -1, -1):
            if units[j]["source"] == "lid":
                prev_idx = j
                break
        next_idx = None
        for j in range(i + 1, n_u):
            if units[j]["source"] == "lid":
                next_idx = j
                break

        gap_left = (u["start"] - units[prev_idx]["end"]) if prev_idx is not None else float("inf")
        gap_right = (units[next_idx]["start"] - u["end"]) if next_idx is not None else float("inf")

        # 4a. Same-language flanking measuring actual inter-unit silence pauses
        # (so consecutive uncertain/demoted units between anchors do not inflate gap_left/gap_right)
        if prev_idx is not None and next_idx is not None and units[prev_idx]["lang"] == units[next_idx]["lang"]:
            max_step_gap = max(
                float(units[k + 1]["start"]) - float(units[k]["end"])
                for k in range(prev_idx, next_idx)
            )
            total_bridge_span = float(units[next_idx]["start"]) - float(units[prev_idx]["end"])
            if max_step_gap <= 6.0 and total_bridge_span <= 15.0:
                u["lang"] = units[prev_idx]["lang"]
                u["source"] = "context"
                continue

        # 4b. Uncertain unit whose top1_lang is already corroborated in this recording
        if u["top1_lang"] in corroborated_langs:
            u["lang"] = u["top1_lang"]
            u["source"] = "context"
            continue

        top3_map: Dict[str, float] = {}
        for c, p in u["top3"]:
            top3_map[c] = max(top3_map.get(c, 0.0), p)

        # 4c. Adjacent corroborated neighbor within <= 2.5s
        demoted_short_outlier = bool(
            corroborated_langs
            and float(u["dur"]) < 2.0
            and u["top1_lang"] not in corroborated_langs
        )

        def _adj_ok(n_idx: Optional[int], gap: float) -> bool:
            if n_idx is None or gap > 2.5:
                return False
            n_lang = units[n_idx]["lang"]
            return (
                u["dur"] < 1.2
                or demoted_short_outlier
                or top3_map.get(n_lang, 0.0) >= 0.10
                or u["top1_prob"] < 0.35
            )

        left_ok = _adj_ok(prev_idx, gap_left)
        right_ok = _adj_ok(next_idx, gap_right)

        if left_ok and right_ok:
            chosen = prev_idx if gap_left <= gap_right else next_idx
            u["lang"] = units[chosen]["lang"]
            u["source"] = "context"
        elif left_ok:
            u["lang"] = units[prev_idx]["lang"]
            u["source"] = "context"
        elif right_ok:
            u["lang"] = units[next_idx]["lang"]
            u["source"] = "context"
        # 4d. One-sided edge quiet breath/outro within <= 5.0s with low top1 probability
        elif (prev_idx is not None) != (next_idx is not None) and u["top1_prob"] < 0.35:
            edge_idx = prev_idx if prev_idx is not None else next_idx
            edge_gap = gap_left if prev_idx is not None else gap_right
            if edge_gap <= 5.0:
                u["lang"] = units[edge_idx]["lang"]
                u["source"] = "context"
            else:
                u["lang"] = fb
                u["source"] = "fallback"
        else:
            u["lang"] = fb
            u["source"] = "fallback"

    # Step 5: Language-aware chunk merging (never merge across different languages)
    runs: List[List[Dict[str, Any]]] = []
    for u in units:
        u_lang = _safe_lang_code(u["lang"], fb)
        u["lang"] = u_lang
        if runs and runs[-1][0]["lang"] == u_lang:
            runs[-1].append(u)
        else:
            runs.append([u])

    hard_cap = max(float(max_dur), 26.5)
    clusters: List[Dict[str, Any]] = []

    for run in runs:
        run_lang = run[0]["lang"]
        run_clusters: List[Dict[str, Any]] = []
        i = 0
        while i < len(run):
            c_start = run[i]["start"]
            j = i
            candidates: List[int] = []
            while j < len(run) and (run[j]["end"] - c_start) <= max_dur:
                candidates.append(j)
                j += 1
            if not candidates:
                candidates = [i]

            if candidates[-1] == len(run) - 1:
                best_j = candidates[-1]
            else:
                optimal = [
                    k for k in candidates
                    if (run[k]["end"] - c_start) >= min_dur
                    and (run[k + 1]["start"] - run[k]["end"]) >= 0.45
                ]
                safe = [
                    k for k in candidates
                    if (run[k + 1]["start"] - run[k]["end"]) >= 0.30
                ]
                pool = optimal or safe or candidates
                best_j = max(pool, key=lambda k: run[k + 1]["start"] - run[k]["end"])

            slice_units = run[i : best_j + 1]
            run_clusters.append({
                "start": slice_units[0]["start"],
                "end": slice_units[-1]["end"],
                "lang": run_lang,
                "units": slice_units,
            })
            i = best_j + 1

        # Orphan merge (< 4.0s) strictly within the same language run up to 26.5s
        merged_run: List[Dict[str, Any]] = []
        for cl in run_clusters:
            cl_dur = cl["end"] - cl["start"]
            if merged_run:
                prev_dur = merged_run[-1]["end"] - merged_run[-1]["start"]
                comb_dur = cl["end"] - merged_run[-1]["start"]
                if (cl_dur < 4.0 or prev_dur < 4.0) and comb_dur <= 26.5:
                    merged_run[-1]["end"] = cl["end"]
                    merged_run[-1]["units"].extend(cl["units"])
                    continue
            merged_run.append(cl)

        for cl in merged_run:
            us = cl["units"]
            total_w = sum(max(0.05, float(x["dur"])) for x in us)
            avg_conf = sum(max(0.05, float(x["dur"])) * float(x["top1_prob"]) for x in us) / max(total_w, 1e-6)
            sources = {x["source"] for x in us}
            if "lid" in sources:
                cl_src = "lid"
            elif "context" in sources:
                cl_src = "context"
            else:
                cl_src = "fallback"

            if (cl["end"] - cl["start"]) > hard_cap:
                for ps, pe in _split_oversized_cluster(cl["start"], cl["end"], max_dur):
                    clusters.append({
                        "start": ps,
                        "end": pe,
                        "lang": run_lang,
                        "confidence": avg_conf,
                        "source": cl_src,
                    })
            else:
                clusters.append({
                    "start": cl["start"],
                    "end": cl["end"],
                    "lang": run_lang,
                    "confidence": avg_conf,
                    "source": cl_src,
                })

    chunks_out: List[Tuple[float, float, float, float, str, float, str]] = []
    lang_meta: List[Dict[str, Any]] = []
    n_cl = len(clusters)
    for idx, cl in enumerate(clusters):
        cs, ce = float(cl["start"]), float(cl["end"])
        prev_ce = float(clusters[idx - 1]["end"]) if idx > 0 else 0.0
        next_cs = float(clusters[idx + 1]["start"]) if idx + 1 < n_cl else total_s
        mid_left = 0.0 if idx == 0 else 0.5 * (prev_ce + cs)
        mid_right = total_s if idx + 1 == n_cl else 0.5 * (ce + next_cs)
        pad_s = max(mid_left, cs - 0.20) if idx > 0 else max(0.0, cs - 0.25)
        pad_e = min(mid_right, ce + 0.20) if idx + 1 < n_cl else min(total_s, ce + 0.25)

        c_lang = _safe_lang_code(cl["lang"], fb)
        c_conf = float(cl["confidence"])
        c_src = str(cl["source"])
        chunks_out.append((pad_s, pad_e, mid_left, mid_right, c_lang, c_conf, c_src))
        lang_meta.append({
            "start": round(mid_left, 3),
            "end": round(mid_right, 3),
            "lang": c_lang,
            "confidence": round(c_conf, 3),
            "source": c_src,
        })

    return chunks_out, lang_meta
