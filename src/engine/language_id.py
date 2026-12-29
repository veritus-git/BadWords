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
from typing import Any, Callable, Dict, List, Optional, Tuple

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

    if not cleaned:
        return fb, 0.0, "fallback"

    cleaned.sort(key=lambda kv: kv[1], reverse=True)
    top1, p1 = cleaned[0]
    p2 = cleaned[1][1] if len(cleaned) > 1 else 0.0

    # Confident detection (absolute dominance OR strong relative ratio)
    if (p1 >= 0.50 and (p1 - p2) >= 0.20) or (p1 >= 0.38 and (p1 / max(p2, 1e-6)) >= 2.5):
        return top1, p1, "lid"

    # Mild continuation of the previous confident chunk language
    if prev_clean and top1 == prev_clean and p1 >= 0.25:
        return prev_clean, p1, "context"

    return fb, p1, "fallback"


def _build_fw_transcription_options(
    prompt_str: Optional[str],
    hotwords_str: str = "",
) -> Any:
    """Constructs faster-whisper `TranscriptionOptions` dynamically filtered by signature."""
    from faster_whisper.transcribe import TranscriptionOptions

    desired: Dict[str, Any] = {
        "beam_size": 1,
        "best_of": 1,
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
        "suppress_tokens": [-1],
        "without_timestamps": False,
        "max_initial_timestamp": 1.0,
        "word_timestamps": True,
        "prepend_punctuations": "\"'“¿([{-",
        "append_punctuations": "\"'.。,，!！?？:：”)]}、",
        "multilingual": False,
        "max_new_tokens": None,
        "clip_timestamps": "0",
        "hallucination_silence_threshold": None,
        "hotwords": (hotwords_str or None),
    }
    valid_params = set(inspect.signature(TranscriptionOptions).parameters.keys())
    filtered = {k: v for k, v in desired.items() if k in valid_params}
    return TranscriptionOptions(**filtered)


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
) -> Tuple[List[Dict[str, Any]], str, float, str]:
    """
    Single-pass faster-whisper multilingual chunk transcription:
      1. Extracts mel features for `chunk_audio`.
      2. Runs `fw_model.encode(seg_feats)` EXACTLY ONCE.
      3. Runs `fw_model.model.detect_language(enc_out)` on that cached encoder output.
      4. Gates language probabilities via `select_chunk_language_from_probs`.
      5. Decodes with `fw_model.generate_segments(..., encoder_output=enc_out)` using
         explicit `language=chosen_lang` and per-language verbatim prompt.
    """
    fb = _safe_fallback_code(fallback_lang)
    if chunk_audio is None or len(chunk_audio) < 400:
        return [], fb, 0.0, "fallback"

    from faster_whisper.tokenizer import Tokenizer

    features = fw_model.feature_extractor(chunk_audio)
    nb_max = int(getattr(fw_model.feature_extractor, "nb_max_frames", 3000) or 3000)
    seg_feats = _pad_features_for_encoder(features, nb_max)

    # Single encoder pass reused for both language detection and segment decoding
    enc_out = fw_model.encode(seg_feats)
    det_batch = fw_model.model.detect_language(enc_out)
    det_probs = det_batch[0] if (det_batch and isinstance(det_batch, (list, tuple))) else []

    chosen_lang, conf, src = select_chunk_language_from_probs(
        det_probs,
        fallback_lang=fb,
        prev_confident_lang=prev_confident_lang,
    )

    prompt_str = ""
    if callable(prompt_for_lang_fn):
        prompt_str = str(prompt_for_lang_fn(chosen_lang) or "")

    tok = Tokenizer(
        fw_model.hf_tokenizer,
        bool(getattr(fw_model.model, "is_multilingual", True)),
        task="transcribe",
        language=chosen_lang,
    )
    opts = _build_fw_transcription_options(prompt_str or None, hotwords_str=hotwords_str)
    segs_gen = fw_model.generate_segments(
        features,
        tok,
        opts,
        log_progress=False,
        encoder_output=enc_out,
    )

    words_out: List[Dict[str, Any]] = []
    for seg in segs_gen:
        seg_words = getattr(seg, "words", None)
        if not seg_words:
            continue
        raw_seg = [
            {
                "word": w.word,
                "start": float(w.start) + offset_s,
                "end": max(float(w.start) + offset_s + 0.04, float(w.end) + offset_s),
                "probability": float(getattr(w, "probability", 1.0)),
            }
            for w in seg_words
        ]
        seg_kept = _filter_midpoint_words(raw_seg, keep_s, keep_e, is_last, filter_fn=filter_fn)
        if seg_kept:
            words_out.extend(seg_kept)

    return words_out, chosen_lang, float(conf), src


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
            words_out.extend(seg_kept)

    return words_out, chosen_lang, float(conf), src
