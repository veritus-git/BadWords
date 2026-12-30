#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: language_id.py
ROLE: Core Engine (Shared-Encoder Spoken Language Identification)
DESCRIPTION:
Zero-extra-download, 100% offline spoken language identification for Multilingual
(Experimental) mode. Reuses the already-loaded Whisper model's encoder output
(`encode()` once -> `detect_language(encoder_output)` -> `generate_segments(...,
encoder_output=encoder_output)`) on standard 8-22 s Silero VAD chunks.

Supported on NVIDIA CUDA (`cuda_fw`) and Apple Silicon (`mlx`) GPUs only.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import numpy as np

from config.languages import SUPPORTED_LANGUAGES
from engine.wcpp_backend import normalize_language_code


MULTILINGUAL_LANG_TOKEN = "multilingual"
MULTILINGUAL_SUPPORTED_BACKENDS: Tuple[str, ...] = ("cuda_fw", "mlx")


def is_multilingual_backend_supported(backend: Optional[str]) -> bool:
    """Returns True only for GPU backends validated for shared-encoder Multilingual mode."""
    return str(backend or "").strip().lower() in MULTILINGUAL_SUPPORTED_BACKENDS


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


def _clean_lang_token(raw_tok: Optional[str]) -> Optional[str]:
    """Converts Whisper tokens like '<|pl|>' or plain ISO codes to canonical SUPPORTED_LANGUAGES codes."""
    if not raw_tok:
        return None
    s = str(raw_tok).strip()
    if s.startswith("<|") and s.endswith("|>"):
        s = s[2:-2].strip()
    norm = normalize_language_code(s)
    if norm and norm in SUPPORTED_LANGUAGES:
        return norm
    return None


def _safe_fallback_code(fallback_lang: Optional[str]) -> str:
    norm = normalize_language_code(fallback_lang)
    if norm and norm in SUPPORTED_LANGUAGES:
        return norm
    return "en"


def _clean_sorted_lang_probs(probs_sorted: List[Tuple[str, float]]) -> List[Tuple[str, float]]:
    """Cleans, deduplicates, filters invalid/non-finite entries, and sorts language probabilities desc."""
    cleaned: List[Tuple[str, float]] = []
    seen = set()
    for raw_tok, raw_prob in (probs_sorted or []):
        code = _clean_lang_token(raw_tok)
        if not code or code in seen:
            continue
        try:
            prob = float(raw_prob)
        except (TypeError, ValueError):
            continue
        if not np.isfinite(prob):
            continue
        cleaned.append((code, max(0.0, prob)))
        seen.add(code)
    cleaned.sort(key=lambda kv: kv[1], reverse=True)
    return cleaned


def select_chunk_language_from_probs(
    probs_sorted: List[Tuple[str, float]],
    fallback_lang: str = "en",
    prev_confident_lang: Optional[str] = None,
) -> Tuple[str, float, str]:
    """
    Language-agnostic confidence gating over Whisper encoder language probabilities.

    Returns `(chosen_lang, top1_prob, source)` where `source` is one of:
      - `"lid"`: confident detection (high absolute probability or clear top1/top2 separation)
      - `"context"`: moderate probability matching the previous confident chunk's language
      - `"fallback"`: low confidence; falls back to user-configured `fallback_lang`
    """
    fb = _safe_fallback_code(fallback_lang)
    prev_clean = _clean_lang_token(prev_confident_lang)

    cleaned = _clean_sorted_lang_probs(probs_sorted)
    if not cleaned:
        return fb, 0.0, "fallback"

    top1, p1 = cleaned[0]
    p2 = cleaned[1][1] if len(cleaned) > 1 else 0.0

    # Confident detection (absolute dominance OR strong relative ratio)
    if (p1 >= 0.50 and (p1 - p2) >= 0.20) or (p1 >= 0.38 and (p1 / max(p2, 1e-6)) >= 2.5):
        return top1, p1, "lid"

    # Mild continuation of the previous confident chunk language
    if prev_clean and top1 == prev_clean and p1 >= 0.25:
        return prev_clean, p1, "context"

    return fb, p1, "fallback"


def group_chunk_vad_probe_windows(
    vad_intervals: Optional[List[Tuple[float, float]]],
    pad_s: float,
    pad_e: float,
    max_valid_enc_frames: int,
    min_probe_s: float = 1.8,
    max_probe_s: float = 5.5,
) -> List[Tuple[float, float, int, int]]:
    """
    Groups chunk-local Silero VAD intervals into probe windows for `B_zeros` intra-chunk
    language-switch detection.

    Returns a list of `(loc_a_s, loc_b_s, enc_fa, enc_fb)` tuples at 50 Hz encoder frame
    rate, or `[]` immediately when fewer than 2 valid probe windows exist (avoiding any
    GPU->CPU encoder copy on short or monolithic chunks).
    """
    if not vad_intervals or pad_e <= pad_s + 0.2 or max_valid_enc_frames < 40:
        return []

    win_lo = float(pad_s) + 0.1
    win_hi = float(pad_e) - 0.1
    chunk_dur = float(pad_e) - float(pad_s)

    local_spans: List[Tuple[float, float]] = []
    for vs, ve in vad_intervals:
        vs_f = float(vs)
        ve_f = float(ve)
        if ve_f <= win_lo or vs_f >= win_hi:
            continue
        la = max(0.0, vs_f - float(pad_s))
        lb = min(chunk_dur, ve_f - float(pad_s))
        if lb > la:
            local_spans.append((la, lb))

    if not local_spans:
        return []

    local_spans.sort(key=lambda pair: (pair[0], pair[1]))

    # Group spans separated by short pauses (< 0.35s) up to max_probe_s
    groups: List[List[float]] = [[local_spans[0][0], local_spans[0][1]]]
    for la, lb in local_spans[1:]:
        cur = groups[-1]
        if (la - cur[1]) < 0.35 and (max(cur[1], lb) - cur[0]) <= max_probe_s:
            cur[1] = max(cur[1], lb)
        else:
            groups.append([la, lb])

    # Merge tiny (< 1.4s) orphan islands into an adjacent unit up to 6.8s
    max_merged_s = 6.8
    for _ in range(len(groups)):
        merged_any = False
        for i, (ua, ub) in enumerate(groups):
            if (ub - ua) >= 1.4 or len(groups) < 2:
                continue
            can_left = i > 0 and (ub - groups[i - 1][0]) <= max_merged_s
            can_right = i + 1 < len(groups) and (groups[i + 1][1] - ua) <= max_merged_s
            if not can_left and not can_right:
                continue
            if can_left and can_right:
                left_gap = ua - groups[i - 1][1]
                right_gap = groups[i + 1][0] - ub
                if left_gap < right_gap:
                    merge_left = True
                elif right_gap < left_gap:
                    merge_left = False
                else:
                    merge_left = (ub - groups[i - 1][0]) <= (groups[i + 1][1] - ua)
            else:
                merge_left = can_left

            if merge_left:
                groups[i - 1][1] = max(groups[i - 1][1], ub)
            else:
                groups[i + 1][0] = min(groups[i + 1][0], ua)
            groups.pop(i)
            merged_any = True
            break
        if not merged_any:
            break

    max_frames = int(max_valid_enc_frames)
    windows: List[Tuple[float, float, int, int]] = []
    for ua, ub in groups:
        if (ub - ua) < min_probe_s:
            continue
        fa = max(0, int(round(ua * 50)))
        fb = min(max_frames, int(round(ub * 50)))
        if (fb - fa) < 40:
            continue
        windows.append((ua, ub, fa, fb))

    return windows if len(windows) >= 2 else []


def detect_b_zeros_window_switch(
    probs_sorted: List[Tuple[str, float]],
    chunk_lang: str,
    active_langs: Optional[Iterable[str]] = None,
) -> Tuple[str, float, str]:
    """
    Detects whether a masked `B_zeros` encoder probe window genuinely switched away from
    `chunk_lang` using empirically calibrated two-rule gating:
      - Rule A (Strong Top-1 switch): `l1 != chunk_lang`, `p1 >= 0.55`, `(p1 - p2) >= 0.18`.
        Remains open to all 99 Whisper languages.
      - Rule B (Context-leakage rescued Top-2): `l1 == chunk_lang`, `p1 <= 0.48`,
        `l2 != chunk_lang`:
          * If `active_langs` is provided (non-empty) and `l2` is NOT in `active_langs`,
            require stronger evidence (`p2 >= 0.40` and `p2 >= 2.0 * max(p3, 1e-6)`).
          * Otherwise (`active_langs is None` or `l2` is already active), keep
            `p2 >= 0.24` and `p2 >= 1.5 * max(p3, 1e-6)`.
    """
    chunk_code = _safe_fallback_code(chunk_lang)
    cleaned = _clean_sorted_lang_probs(probs_sorted)
    if not cleaned:
        return chunk_code, 0.0, "chunk"

    active_set = None
    if active_langs is not None:
        norm_active = {_clean_lang_token(x) for x in active_langs}
        norm_active.discard(None)
        if norm_active:
            active_set = norm_active

    l1, p1 = cleaned[0]
    l2, p2 = cleaned[1] if len(cleaned) > 1 else ("", 0.0)
    _l3, p3 = cleaned[2] if len(cleaned) > 2 else ("", 0.0)

    # Rule A: Strong Top-1 switch (open to all supported languages)
    if l1 != chunk_code and p1 >= 0.55 and (p1 - p2) >= 0.18:
        return l1, p1, "lid"

    # Rule B: Context-leakage rescued Top-2 switch
    if l1 == chunk_code and p1 <= 0.48 and l2 and l2 != chunk_code:
        if active_set is not None and l2 not in active_set:
            if p2 >= 0.40 and p2 >= 2.0 * max(p3, 1e-6):
                return l2, p2, "lid_sub"
        elif p2 >= 0.24 and p2 >= 1.5 * max(p3, 1e-6):
            return l2, p2, "lid_sub"

    return chunk_code, (p1 if l1 == chunk_code else 0.0), "chunk"


def _merge_consecutive_runs(runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not runs:
        return []
    merged: List[Dict[str, Any]] = [dict(runs[0], confs=list(runs[0]["confs"]), srcs=list(runs[0]["srcs"]))]
    for r in runs[1:]:
        prev = merged[-1]
        if prev["lang"] == r["lang"]:
            prev["a"] = min(prev["a"], r["a"])
            prev["b"] = max(prev["b"], r["b"])
            prev["speech"] += r["speech"]
            prev["confs"].extend(r["confs"])
            prev["srcs"].extend(r["srcs"])
        else:
            merged.append(dict(r, confs=list(r["confs"]), srcs=list(r["srcs"])))
    return merged


def build_intra_chunk_switch_spans(
    probe_results: List[Tuple[float, float, str, float, str]],
    pad_s: float,
    pad_e: float,
    keep_s: float,
    keep_e: float,
    chunk_lang: str,
    seam_pad_s: float = 0.25,
    min_sub_speech_s: float = 1.8,
) -> List[Tuple[float, float, float, float, str, float, str]]:
    """
    Converts per-window `B_zeros` detections into seam-padded sub-chunk decode spans
    `(sub_pad_s, sub_pad_e, mid_left, mid_right, lang, conf, src)` when a genuine
    intra-chunk language switch is found. Returns `[]` for monolithic chunks.
    """
    if not probe_results or len(probe_results) < 2:
        return []

    chunk_code = _safe_fallback_code(chunk_lang)
    runs: List[Dict[str, Any]] = []
    for loc_a, loc_b, det_lang, det_conf, det_src in probe_results:
        la = float(loc_a)
        lb = float(loc_b)
        if lb <= la:
            continue
        code = _clean_lang_token(det_lang) or chunk_code
        runs.append({
            "a": la,
            "b": lb,
            "speech": lb - la,
            "lang": code,
            "confs": [float(det_conf)],
            "srcs": [str(det_src or "chunk")],
        })
    runs = _merge_consecutive_runs(runs)

    # Absorb any single tiny (< min_sub_speech_s) foreign run flanked by the same
    # language or isolated at an edge into its adjacent run.
    for _ in range(len(runs)):
        if len(runs) < 2:
            break
        absorbed = False
        for i, r in enumerate(runs):
            if r["lang"] == chunk_code or r["speech"] >= min_sub_speech_s:
                continue
            is_edge = (i == 0 or i == len(runs) - 1)
            is_flanked_same = (0 < i < len(runs) - 1 and runs[i - 1]["lang"] == runs[i + 1]["lang"])
            if not (is_edge or is_flanked_same):
                continue
            target_idx = 1 if i == 0 else (i - 1)
            nb = runs[target_idx]
            nb["a"] = min(nb["a"], r["a"])
            nb["b"] = max(nb["b"], r["b"])
            nb["speech"] += r["speech"]
            runs.pop(i)
            runs = _merge_consecutive_runs(runs)
            absorbed = True
            break
        if not absorbed:
            break

    if len(runs) < 2:
        return []
    if not any(r["lang"] != chunk_code and r["speech"] >= min_sub_speech_s for r in runs):
        return []

    pad_s_f = float(pad_s)
    pad_e_f = float(pad_e)
    keep_s_f = float(keep_s)
    keep_e_f = float(keep_e)
    last_idx = len(runs) - 1
    out: List[Tuple[float, float, float, float, str, float, str]] = []
    for i, r in enumerate(runs):
        ga = r["a"]
        gb = r["b"]
        gl = r["lang"]
        g_conf = float(np.mean(r["confs"])) if r["confs"] else 0.0
        if "lid" in r["srcs"]:
            g_src = "lid"
        elif "lid_sub" in r["srcs"]:
            g_src = "lid_sub"
        else:
            g_src = r["srcs"][0] if r["srcs"] else "chunk"

        mid_left = (
            keep_s_f
            if i == 0
            else max(keep_s_f, min(keep_e_f, pad_s_f + 0.5 * (runs[i - 1]["b"] + ga)))
        )
        mid_right = (
            keep_e_f
            if i == last_idx
            else max(mid_left, min(keep_e_f, pad_s_f + 0.5 * (gb + runs[i + 1]["a"])))
        )
        sub_pad_s = pad_s_f if i == 0 else max(pad_s_f, mid_left - seam_pad_s)
        sub_pad_e = pad_e_f if i == last_idx else min(pad_e_f, mid_right + seam_pad_s)
        out.append((sub_pad_s, sub_pad_e, mid_left, mid_right, gl, g_conf, g_src))
    return out


def _build_fw_transcription_options(
    prompt_str: Optional[str],
    hotwords_str: str = "",
    tokenizer: Any = None,
) -> Any:
    """Constructs faster-whisper `TranscriptionOptions` dynamically filtered by signature."""
    from faster_whisper.transcribe import TranscriptionOptions

    suppress_tokens: Any = [-1]
    if tokenizer is not None:
        try:
            from faster_whisper.transcribe import get_suppressed_tokens
            resolved = get_suppressed_tokens(tokenizer, [-1])
            if resolved is not None:
                suppress_tokens = resolved
        except Exception:
            suppress_tokens = [-1]

    desired: Dict[str, Any] = {
        "beam_size": 1,
        "best_of": 5,
        "patience": 1.0,
        "length_penalty": 1.0,
        "repetition_penalty": 1.0,
        "no_repeat_ngram_size": 0,
        "log_prob_threshold": -0.85,
        "no_speech_threshold": 0.70,
        "compression_ratio_threshold": 2.6,
        "condition_on_previous_text": False,
        "prompt_reset_on_temperature": 0.5,
        "temperatures": [0.0],
        "initial_prompt": (prompt_str or None),
        "prefix": None,
        "suppress_blank": True,
        "suppress_tokens": suppress_tokens,
        "without_timestamps": False,
        "max_initial_timestamp": 1.0,
        "word_timestamps": True,
        "prepend_punctuations": "\"'“¿([{-",
        "append_punctuations": "\"'.。,，!！?？:：”)]}、",
        "multilingual": False,
        "max_new_tokens": None,
        "clip_timestamps": [0.0],
        "hallucination_silence_threshold": None,
        "hotwords": (hotwords_str or None),
    }
    valid_params = set(inspect.signature(TranscriptionOptions).parameters.keys())
    filtered = {k: v for k, v in desired.items() if k in valid_params}
    return TranscriptionOptions(**filtered)


def _extract_fw_features(fw_model: Any, chunk_audio: np.ndarray) -> np.ndarray:
    """Extracts Whisper mel features with `chunk_length=30` when supported for exact parity."""
    try:
        return fw_model.feature_extractor(chunk_audio, chunk_length=30)
    except TypeError:
        return fw_model.feature_extractor(chunk_audio)


def _filter_midpoint_words(
    raw_words: List[Dict[str, Any]],
    keep_s: float,
    keep_e: float,
    is_last: bool,
    filter_fn: Optional[Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = None,
) -> List[Dict[str, Any]]:
    """Keeps words whose midpoint falls inside `[keep_s, keep_e)` (or `>= keep_s` on final chunk)."""
    kept: List[Dict[str, Any]] = []
    for w in raw_words:
        ws = float(w["start"])
        we = max(ws + 0.04, float(w["end"]))
        mid = 0.5 * (ws + we)
        if (keep_s <= mid < keep_e) or (is_last and mid >= keep_s):
            kept.append({
                "word": w["word"],
                "start": round(ws, 4),
                "end": round(we, 4),
                "probability": float(w.get("probability", 1.0)),
            })
    if filter_fn is not None and kept:
        kept = filter_fn(kept)
    return kept


def _pad_features_for_encoder(features: np.ndarray, nb_max_frames: int) -> np.ndarray:
    """Pads or trims mel features along the trailing time axis to `nb_max_frames` for Whisper encode()."""
    cur_frames = int(features.shape[-1])
    if cur_frames == nb_max_frames:
        return features
    if cur_frames > nb_max_frames:
        return features[..., :nb_max_frames]
    pad_width = [(0, 0)] * (features.ndim - 1) + [(0, nb_max_frames - cur_frames)]
    return np.pad(features, pad_width, mode="constant")


def transcribe_chunk_fw_shared_encoder(
    fw_model: Any,
    chunk_audio: np.ndarray,
    offset_s: float,
    keep_s: float,
    keep_e: float,
    is_last: bool,
    fallback_lang: str,
    prev_confident_lang: Optional[str],
    prompt_for_lang_fn: Callable[[str], str],
    hotwords_str: str = "",
    filter_fn: Optional[Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = None,
    vad_intervals: Optional[List[Tuple[float, float]]] = None,
    pad_s: Optional[float] = None,
    pad_e: Optional[float] = None,
    sub_spans_out: Optional[List[Dict[str, Any]]] = None,
    sub_transcribe_fn: Optional[Callable[[np.ndarray, float, float, float, bool, str], List[Dict[str, Any]]]] = None,
    active_langs: Optional[Iterable[str]] = None,
) -> Tuple[List[Dict[str, Any]], str, float, str]:
    """
    Single-pass faster-whisper multilingual chunk transcription with optional `B_zeros`
    intra-chunk language-switch splitting:
      1. Extracts mel features for `chunk_audio` (`chunk_length=30` when supported).
      2. Runs `fw_model.encode(seg_feats)` EXACTLY ONCE.
      3. Runs `fw_model.model.detect_language(enc_out)` on that cached encoder output.
      4. When `vad_intervals` yields >= 2 probe windows, runs one batched `B_zeros`
         `detect_language` probe over the masked encoder frames to catch genuine
         mid-chunk language switches without shortening standard 8-22s VAD chunks.
      5. Fast path (no switch): decodes `enc_out` directly with explicit `chosen_lang`.
      6. Switch path: decodes each seam-padded sub-span individually with its own
         explicit language and prompt, tagging each emitted word with `"lang"`.
    """
    fb = _safe_fallback_code(fallback_lang)
    if chunk_audio is None or len(chunk_audio) < 400:
        return [], fb, 0.0, "fallback"

    from faster_whisper.tokenizer import Tokenizer

    eff_pad_s = float(offset_s) if pad_s is None else float(pad_s)
    eff_pad_e = (float(offset_s) + len(chunk_audio) / 16000.0) if pad_e is None else float(pad_e)

    features = _extract_fw_features(fw_model, chunk_audio)
    nb_max = int(getattr(fw_model.feature_extractor, "nb_max_frames", 3000) or 3000)
    # Match faster-whisper generate_segments(): drop trailing padding frame before encoding
    # so enc_out is bit-for-bit identical to WhisperModel.transcribe().
    content_frames = max(0, int(features.shape[-1]) - 1)
    seg_feats = _pad_features_for_encoder(features[..., :content_frames], nb_max)

    # Single encoder pass reused for both language detection and segment decoding
    enc_out = fw_model.encode(seg_feats)
    det_batch = fw_model.model.detect_language(enc_out)
    det_probs = det_batch[0] if (det_batch and isinstance(det_batch, (list, tuple))) else []

    chosen_lang, conf, src = select_chunk_language_from_probs(
        det_probs,
        fallback_lang=fb,
        prev_confident_lang=prev_confident_lang,
    )

    def _decode_fw_slice(
        sl_audio: np.ndarray,
        sl_offset_s: float,
        sl_keep_s: float,
        sl_keep_e: float,
        sl_is_last: bool,
        sl_lang: str,
        sl_features: Optional[np.ndarray] = None,
        sl_enc_out: Any = None,
    ) -> List[Dict[str, Any]]:
        if sl_audio is None or len(sl_audio) < 400:
            return []
        prompt_str = str(prompt_for_lang_fn(sl_lang) or "") if callable(prompt_for_lang_fn) else ""
        tok = Tokenizer(
            fw_model.hf_tokenizer,
            bool(getattr(fw_model.model, "is_multilingual", True)),
            task="transcribe",
            language=sl_lang,
        )
        opts = _build_fw_transcription_options(
            prompt_str or None,
            hotwords_str=hotwords_str,
            tokenizer=tok,
        )
        if sl_features is None:
            sl_features = _extract_fw_features(fw_model, sl_audio)
        if sl_enc_out is None:
            sl_content_frames = max(0, int(sl_features.shape[-1]) - 1)
            sl_seg_feats = _pad_features_for_encoder(sl_features[..., :sl_content_frames], nb_max)
            sl_enc_out = fw_model.encode(sl_seg_feats)
        segs_gen = fw_model.generate_segments(
            sl_features,
            tok,
            opts,
            log_progress=False,
            encoder_output=sl_enc_out,
        )
        out: List[Dict[str, Any]] = []
        for seg in segs_gen:
            seg_words = getattr(seg, "words", None)
            if not seg_words:
                continue
            raw_seg = [
                {
                    "word": w.word,
                    "start": float(w.start) + sl_offset_s,
                    "end": max(float(w.start) + sl_offset_s + 0.04, float(w.end) + sl_offset_s),
                    "probability": float(getattr(w, "probability", 1.0)),
                }
                for w in seg_words
            ]
            seg_kept = _filter_midpoint_words(raw_seg, sl_keep_s, sl_keep_e, sl_is_last, filter_fn=filter_fn)
            if seg_kept:
                for kw in seg_kept:
                    kw["lang"] = sl_lang
                out.extend(seg_kept)
        return out

    # Optional B_zeros intra-chunk switch detection over cached encoder output
    switch_spans: List[Tuple[float, float, float, float, str, float, str]] = []
    if vad_intervals and hasattr(enc_out, "to_device"):
        try:
            max_valid_enc_frames = min(nb_max // 2, max(0, int(features.shape[-1]) // 2))
            probe_wins = group_chunk_vad_probe_windows(
                vad_intervals, eff_pad_s, eff_pad_e, max_valid_enc_frames
            )
            if len(probe_wins) >= 2:
                import ctranslate2

                orig_dev_name = str(getattr(enc_out, "device", "cpu") or "cpu").lower()
                orig_dev_enum = (
                    ctranslate2.Device.cuda if "cuda" in orig_dev_name else ctranslate2.Device.cpu
                )
                cpu_sv = enc_out.to_device(ctranslate2.Device.cpu)
                enc_np = np.array(cpu_sv, copy=True)
                if str(getattr(enc_out, "device", orig_dev_name) or "").lower() != orig_dev_name:
                    enc_out = enc_out.to_device(orig_dev_enum)
                if enc_np.ndim == 3:
                    enc_np = enc_np[0]
                nb_enc_frames, d_model = int(enc_np.shape[0]), int(enc_np.shape[1])
                batch_dtype = enc_np.dtype if enc_np.dtype in (np.float16, np.float32) else np.float32
                batch = np.zeros((len(probe_wins), nb_enc_frames, d_model), dtype=batch_dtype)
                for wi, (_la, _lb, fa, fb_idx) in enumerate(probe_wins):
                    c_fb = min(nb_enc_frames, fb_idx)
                    if c_fb > fa:
                        batch[wi, fa:c_fb, :] = enc_np[fa:c_fb, :]
                sv_batch = ctranslate2.StorageView.from_array(batch)
                if orig_dev_enum != ctranslate2.Device.cpu:
                    sv_batch = sv_batch.to_device(orig_dev_enum)
                win_det_batch = fw_model.model.detect_language(sv_batch)
                probe_results: List[Tuple[float, float, str, float, str]] = []
                for wi, (la, lb, _fa, _fb_idx) in enumerate(probe_wins):
                    w_probs = (
                        win_det_batch[wi]
                        if (win_det_batch and wi < len(win_det_batch))
                        else []
                    )
                    dl, dc, ds = detect_b_zeros_window_switch(
                        w_probs, chosen_lang, active_langs=active_langs
                    )
                    probe_results.append((la, lb, dl, dc, ds))
                switch_spans = build_intra_chunk_switch_spans(
                    probe_results,
                    eff_pad_s,
                    eff_pad_e,
                    keep_s,
                    keep_e,
                    chosen_lang,
                    seam_pad_s=0.25,
                    min_sub_speech_s=1.8,
                )
        except Exception as probe_exc:
            print(f"[ASRv2] B_zeros probe skipped: {probe_exc}", flush=True)
            switch_spans = []

    if not switch_spans:
        words_out = _decode_fw_slice(
            chunk_audio,
            offset_s,
            keep_s,
            keep_e,
            is_last,
            chosen_lang,
            sl_features=features,
            sl_enc_out=enc_out,
        )
        if sub_spans_out is not None:
            sub_spans_out.append({
                "start": round(float(keep_s), 3),
                "end": round(float(keep_e), 3),
                "lang": chosen_lang,
                "confidence": round(float(conf), 3),
                "source": src,
            })
        return words_out, chosen_lang, float(conf), src

    # Intra-chunk switch path: decode each seam-padded sub-span individually
    all_sub_words: List[Dict[str, Any]] = []
    span_word_counts: Dict[str, int] = {}
    span_durs: Dict[str, float] = {}
    last_span_idx = len(switch_spans) - 1
    for s_idx, (sub_ps, sub_pe, sub_ks, sub_ke, sub_lang, sub_conf, sub_src) in enumerate(switch_spans):
        a_i = max(0, int(round((sub_ps - eff_pad_s) * 16000)))
        b_i = min(len(chunk_audio), int(round((sub_pe - eff_pad_s) * 16000)))
        sub_audio = chunk_audio[a_i:b_i]
        sub_is_last = bool(is_last and s_idx == last_span_idx)
        if sub_transcribe_fn is not None:
            sub_words = sub_transcribe_fn(
                sub_audio, sub_ps, sub_ks, sub_ke, sub_is_last, sub_lang
            ) or []
            for kw in sub_words:
                kw["lang"] = sub_lang
        else:
            sub_words = _decode_fw_slice(
                sub_audio, sub_ps, sub_ks, sub_ke, sub_is_last, sub_lang
            )
        all_sub_words.extend(sub_words)
        span_word_counts[sub_lang] = span_word_counts.get(sub_lang, 0) + len(sub_words)
        span_durs[sub_lang] = span_durs.get(sub_lang, 0.0) + max(0.0, sub_ke - sub_ks)
        if sub_spans_out is not None:
            sub_spans_out.append({
                "start": round(float(sub_ks), 3),
                "end": round(float(sub_ke), 3),
                "lang": sub_lang,
                "confidence": round(float(sub_conf), 3),
                "source": sub_src,
            })

    all_sub_words.sort(key=lambda w: (float(w["start"]), float(w["end"])))
    if span_word_counts and max(span_word_counts.values()) > 0:
        dominant_sub_lang = max(span_word_counts.items(), key=lambda kv: kv[1])[0]
    elif span_durs:
        dominant_sub_lang = max(span_durs.items(), key=lambda kv: kv[1])[0]
    else:
        dominant_sub_lang = chosen_lang
    sub_conf_avg = float(np.mean([sp[5] for sp in switch_spans]))
    return all_sub_words, dominant_sub_lang, sub_conf_avg, "lid_split"


def transcribe_chunk_mlx_shared_encoder(
    mlx_model_path: str,
    chunk_audio: np.ndarray,
    offset_s: float,
    keep_s: float,
    keep_e: float,
    is_last: bool,
    fallback_lang: str,
    prev_confident_lang: Optional[str],
    prompt_for_lang_fn: Callable[[str], str],
    hotwords_str: str = "",
    filter_fn: Optional[Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = None,
    mlx_holder: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], str, float, str]:
    """
    Apple Silicon MLX multilingual chunk transcription using the already-downloaded
    Whisper model weights (zero extra download, 100% offline).

    Uses cached `mlx_whisper` model encoder + `detect_language` when available, then
    decodes with explicit `language=chosen_lang` and per-language verbatim prompt.
    """
    fb = _safe_fallback_code(fallback_lang)
    if chunk_audio is None or len(chunk_audio) < 400:
        return [], fb, 0.0, "fallback"

    import mlx_whisper

    holder = mlx_holder if isinstance(mlx_holder, dict) else {}
    chosen_lang = fb
    conf = 0.0
    src = "fallback"

    # Attempt lightweight MLX encoder language detection reusing cached model
    try:
        from mlx_whisper.audio import log_mel_spectrogram, pad_or_trim
        from mlx_whisper.load_models import load_model

        model = holder.get("model")
        if model is None or holder.get("path") != mlx_model_path:
            model = load_model(mlx_model_path)
            holder["model"] = model
            holder["path"] = mlx_model_path

        n_mels = int(getattr(getattr(model, "dims", None), "n_mels", 80) or 80)
        mel = pad_or_trim(log_mel_spectrogram(chunk_audio, n_mels=n_mels), 3000, axis=-2)
        if hasattr(model, "dtype"):
            try:
                mel = mel.astype(model.dtype)
            except Exception:
                pass

        probs_map = None
        if callable(getattr(model, "detect_language", None)):
            det_res = model.detect_language(mel)
            if isinstance(det_res, dict):
                probs_map = det_res
            elif isinstance(det_res, (tuple, list)) and len(det_res) >= 2 and isinstance(det_res[1], dict):
                probs_map = det_res[1]
        else:
            from mlx_whisper.decoding import detect_language as mlx_detect_language
            from mlx_whisper.tokenizer import get_tokenizer

            tok = holder.get("tokenizer")
            if tok is None or holder.get("tok_path") != mlx_model_path:
                is_ml = bool(getattr(model, "is_multilingual", True))
                n_vocab = int(getattr(getattr(model, "dims", None), "n_vocab", 51865) or 51865)
                num_langs = int(getattr(model, "num_languages", 0) or (100 if n_vocab >= 51866 else 99))
                tok = get_tokenizer(is_ml, num_languages=num_langs if is_ml else 0, task="transcribe")
                holder["tokenizer"] = tok
                holder["tok_path"] = mlx_model_path

            _lang_tok, probs_map = mlx_detect_language(model, mel, tok)

        if isinstance(probs_map, dict):
            det_probs = sorted(
                ((str(k), float(v)) for k, v in probs_map.items()),
                key=lambda kv: kv[1],
                reverse=True,
            )
            chosen_lang, conf, src = select_chunk_language_from_probs(
                det_probs,
                fallback_lang=fb,
                prev_confident_lang=prev_confident_lang,
            )
    except Exception as exc:
        print(f"[ASRv2] MLX LID warning: {exc}", flush=True)
        chosen_lang = fb
        conf = 0.0
        src = "fallback"

    prompt_s = str(prompt_for_lang_fn(chosen_lang) or "") if callable(prompt_for_lang_fn) else ""
    combined_prompt = (
        f"{hotwords_str}... {prompt_s}"
        if (hotwords_str and prompt_s)
        else (hotwords_str or prompt_s or None)
    )
    res = mlx_whisper.transcribe(
        chunk_audio,
        path_or_hf_repo=mlx_model_path,
        language=chosen_lang,
        initial_prompt=combined_prompt,
        condition_on_previous_text=False,
        temperature=0.0,
        no_speech_threshold=0.70,
        logprob_threshold=-0.85,
        compression_ratio_threshold=2.6,
        word_timestamps=True,
        verbose=None,
    )

    words_out: List[Dict[str, Any]] = []
    for seg in (res.get("segments") or []):
        raw_w = seg.get("words") or []
        if not raw_w:
            continue
        raw_seg = [
            {
                "word": w.get("word", ""),
                "start": float(w.get("start", 0.0)) + offset_s,
                "end": max(float(w.get("start", 0.0)) + offset_s + 0.04, float(w.get("end", 0.0)) + offset_s),
                "probability": float(w.get("probability", 1.0)),
            }
            for w in raw_w
        ]
        seg_kept = _filter_midpoint_words(raw_seg, keep_s, keep_e, is_last, filter_fn=filter_fn)
        if seg_kept:
            for kw in seg_kept:
                kw["lang"] = chosen_lang
            words_out.extend(seg_kept)

    return words_out, chosen_lang, float(conf), src
