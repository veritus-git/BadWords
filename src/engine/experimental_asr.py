#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: experimental_asr.py
ROLE: Experimental ASR Lab (Branch: exp/asr-engine-lab)
DESCRIPTION:
Self-contained experimental speech recognition and word-alignment engines for
in-app A/B comparison against the legacy BadWords pipeline:
  - og_legacy:         Current BadWords pipeline (FFmpeg normalize + -42dB + beam=1)
  - exp_silero_opt:    Silero VAD ONNX (15-26s) + tuned Whisper + hotwords_v2 + safe sanitizer
  - exp_dsp_snap:      Exp 1 + pure-NumPy 2.5ms acoustic onset/offset boundary snapper
  - exp_wav2vec2_onnx: Exp 1 + pure-ONNX (onnxruntime) CTC Viterbi forced alignment (zero PyTorch)
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


# =============================================================================
# 1. ENGINE PROFILE REGISTRY
# =============================================================================

EXP_ENGINE_PROFILES: List[Dict[str, Any]] = [
    {
        "id": "og_legacy",
        "label": "OG: BadWords Legacy (Current)",
        "short_label": "OG Legacy",
        "suggested_offset_ms": 133,
        "description": "Original pipeline: FFmpeg normalize, -42dB silence chunks, beam=1, legacy [x4] compressor.",
    },
    {
        "id": "exp_silero_opt",
        "label": "Exp 1: Whisper Opt + Silero VAD",
        "short_label": "Exp 1: Silero VAD",
        "suggested_offset_ms": 133,
        "description": "Raw audio + Silero VAD (0.20, 15-26s) + beam=3 + temp fallback + hotwords + safe retake preservation.",
    },
    {
        "id": "exp_dsp_snap",
        "label": "Exp 2: Whisper Opt + DSP Snap",
        "short_label": "Exp 2: DSP Snap",
        "suggested_offset_ms": 0,
        "description": "Exp 1 + pure-NumPy 2.5ms waveform onset/offset boundary snapper (zero extra models).",
    },
    {
        "id": "exp_wav2vec2_onnx",
        "label": "Exp 3: Whisper Opt + wav2vec2 ONNX",
        "short_label": "Exp 3: wav2vec2 ONNX",
        "suggested_offset_ms": 0,
        "description": "Exp 1 + pure onnxruntime CTC forced alignment (surgical word bounds, zero PyTorch).",
    },
]

_PROFILE_BY_ID: Dict[str, Dict[str, Any]] = {p["id"]: p for p in EXP_ENGINE_PROFILES}
_PROFILE_BY_LABEL: Dict[str, Dict[str, Any]] = {p["label"]: p for p in EXP_ENGINE_PROFILES}


def get_engine_profile(engine_id: Optional[str]) -> Dict[str, Any]:
    """Returns profile dict for an engine id, defaulting safely to og_legacy."""
    key = str(engine_id or "og_legacy").strip()
    return _PROFILE_BY_ID.get(key, EXP_ENGINE_PROFILES[0])


def get_engine_labels() -> List[str]:
    """Ordered dropdown labels for Welcome UI."""
    return [p["label"] for p in EXP_ENGINE_PROFILES]


def engine_id_from_label(label: Optional[str]) -> str:
    """Maps dropdown label (or raw id) back to a canonical engine id."""
    s = str(label or "").strip()
    if s in _PROFILE_BY_ID:
        return s
    if s in _PROFILE_BY_LABEL:
        return _PROFILE_BY_LABEL[s]["id"]
    return "og_legacy"


def is_experimental_engine(engine_id: Optional[str]) -> bool:
    return get_engine_profile(engine_id)["id"] != "og_legacy"


# =============================================================================
# 2. CLEAN PER-LANGUAGE VERBATIM PROMPTS & HOTWORDS V2
# =============================================================================

CLEAN_EXP_PROMPTS: Dict[str, str] = {
    "en": (
        "Um, uh... th-the, the, the... I mean... I mean, it is... it is just... "
        "wha... what... o-o-ok. So, so, so... mhm."
    ),
    "pl": (
        "Yyy, eee... t-t-to, to, to... znaczy... znaczy, no... no właśnie... "
        "k-k-kiedy... o-o-okej. Więc, więc, więc... yhm."
    ),
}


def get_clean_verbatim_prompt(lang: Optional[str], user_custom_prompt: str, fallback_fn) -> str:
    """Returns clean verbatim prompt for experimental engines (fixes EN 'yyy' bug)."""
    if user_custom_prompt and user_custom_prompt.strip():
        return user_custom_prompt.strip()
    if lang:
        code = str(lang).lower().strip()
        if code in CLEAN_EXP_PROMPTS:
            return CLEAN_EXP_PROMPTS[code]
    return fallback_fn(lang, "")


_STOPWORDS_CAP = {
    "The", "This", "That", "These", "Those", "There", "Here", "When", "Where",
    "What", "Which", "While", "Who", "Why", "How", "And", "But", "For", "Nor",
    "With", "From", "Into", "About", "After", "Before", "Because", "Since",
    "Today", "Tomorrow", "Yesterday", "Now", "Then", "Just", "Also", "Very",
    "Really", "Okay", "Well", "Let", "Lets", "Make", "Take", "Click", "Start",
    "One", "Two", "Three", "Four", "Five", "First", "Second", "Third",
    "Dzisiaj", "Teraz", "Kiedy", "Gdzie", "Dlaczego", "Jak", "Ale", "Wiec",
    "Więc", "Albo", "Lub", "Czy", "Nie", "Tak", "Jest", "Byl", "Był", "Bedzie",
    "Będzie", "Mozna", "Można", "Trzeba", "Dobrze", "Okej", "Tutaj", "Tam",
    "Potem", "Nagle", "Jeszcze", "Tylko", "Bardzo", "Prosto",
}


def extract_hotwords_v2(text: str, max_chars: int = 480) -> str:
    """
    Extracts proper nouns, multi-word brand/product names, CamelCase identifiers,
    alphanumeric model codes, acronyms, and file/path tokens for faster-whisper's
    dedicated `hotwords` parameter (kept completely separate from initial_prompt).
    """
    if not text or not text.strip():
        return ""

    candidates: List[str] = []

    # 1. Alphanumeric technical tokens (e.g. GTX, 1080Ti, 1080, CTranslate2, v3, RTX4090)
    candidates.extend(re.findall(
        r"\b(?:[A-Za-z]+[0-9]+[A-Za-z0-9._-]*|[0-9]+[A-Za-z]+[A-Za-z0-9._-]*)\b", text
    ))
    # 2. CamelCase words (e.g. BadWords, DaVinci, DeepFilterNet, MacBook, PySide6)
    candidates.extend(re.findall(r"\b[A-Za-z]*[a-z][A-Z][A-Za-z0-9]*\b", text))
    # 3. Acronyms / all-caps (e.g. GPU, CPU, ONNX, VAD, CUDA, FPS, XML, DRT, API, MLX)
    candidates.extend(re.findall(r"\b[A-Z]{2,}[0-9]*\b", text))
    # 4. Multi-word capitalized phrases (e.g. DaVinci Resolve, NVIDIA GeForce, GTX 1080 Ti)
    for m in re.finditer(
        r"\b([A-Z][A-Za-z0-9]+(?:\s+(?:[A-Z][A-Za-z0-9]*|[0-9]+[A-Za-z]*)){1,3})\b",
        text,
    ):
        phrase = m.group(1).strip()
        first_tok = phrase.split()[0]
        if first_tok not in _STOPWORDS_CAP:
            candidates.append(phrase)
    # 5. Mid-sentence capitalized proper nouns (not following sentence-ending punctuation)
    for m in re.finditer(r"(?<![.!?:\n]\s)(?<!^)\b([A-Z][a-z]{2,}[A-Za-z0-9]*)\b", text):
        tok = m.group(1)
        if tok not in _STOPWORDS_CAP:
            candidates.append(tok)
    # 6. File extensions & technical dotted names (e.g. settings.json, faster-whisper)
    candidates.extend(re.findall(
        r"\b[\w-]+\.(?:yaml|yml|txt|conf|exe|sh|json|xml|csv|log|py|js|cpp|h|com|org|net|io|pl|ogg|wav|mov|mp4|drt)\b",
        text,
    ))
    candidates.extend(re.findall(r"\b[a-zA-Z]+-[a-zA-Z0-9-]+\b", text))

    # Deduplicate preserving informative specificity (longer / multi-word first)
    seen_lower = set()
    cleaned: List[str] = []
    for raw in candidates:
        item = raw.strip(".,!?\"'()[]{}:;-")
        if len(item) < 2 or item.isnumeric():
            continue
        low = item.lower()
        if low in seen_lower or item in _STOPWORDS_CAP:
            continue
        seen_lower.add(low)
        cleaned.append(item)

    cleaned.sort(key=lambda s: (-len(s.split()), -len(s), s.lower()))

    selected: List[str] = []
    total_len = 0
    for item in cleaned:
        add_len = len(item) + (2 if selected else 0)
        if total_len + add_len > max_chars:
            continue
        selected.append(item)
        total_len += add_len

    return ", ".join(selected)


# =============================================================================
# 3. SAFE HALLUCINATION SANITIZER (FIXES LEGACY [x4] RETAKE COLLAPSE)
# =============================================================================

def sanitize_hallucinations_safe(raw_words: List[Dict[str, Any]], quick: bool = False) -> List[Dict[str, Any]]:
    """
    Replaces BadWords' aggressive [x4] compressor for experimental engines.
    Genuine human retakes (e.g. 3-4 takes of 'When you click start' spoken at normal
    human cadence with pauses) are NEVER collapsed.
    Only rapid, robotic Whisper decoding loops are collapsed:
      - 1-gram repeated >= 6 times with avg token duration < 0.25s (or >= 10x any speed)
      - 2..5-gram repeated >= 5 times with rapid avg duration < 0.20s/word (or >= 8x any speed)
    """
    words = [w.copy() for w in raw_words]
    if not words:
        return words

    def _norm(txt: str) -> str:
        return re.sub(r"[^\w\s'-]", "", str(txt or "").strip()).lower()

    start_i = max(0, len(words) - 80) if quick else 0
    for n in range(1, 6):
        i = start_i
        while i <= len(words) - n * 2:
            ngram = [_norm(w.get("word", "")) for w in words[i : i + n]]
            if not any(ngram):
                i += 1
                continue

            repeats = 1
            curr_idx = i + n
            while curr_idx <= len(words) - n:
                next_ngram = [_norm(w.get("word", "")) for w in words[curr_idx : curr_idx + n]]
                if next_ngram == ngram:
                    repeats += 1
                    curr_idx += n
                else:
                    break

            min_rapid_rep = 6 if n == 1 else 5
            hard_rep = 10 if n == 1 else 8

            should_collapse = False
            if repeats >= hard_rep:
                should_collapse = True
            elif repeats >= min_rapid_rep:
                span_s = max(
                    0.0,
                    float(words[curr_idx - 1].get("end", 0.0)) - float(words[i].get("start", 0.0)),
                )
                total_toks = repeats * n
                avg_tok_s = span_s / max(1, total_toks)
                # Real human retakes take ~0.28s-0.80s per word + pauses between takes;
                # Whisper hallucination loops pack tokens rapidly (<0.20-0.24s/tok).
                max_loop_tok_s = 0.24 if n == 1 else 0.20
                if avg_tok_s <= max_loop_tok_s:
                    should_collapse = True

            if should_collapse:
                merged_text = " ".join(str(w.get("word", "")).strip() for w in words[i : i + n])
                merged = words[i].copy()
                merged["word"] = f"{merged_text} [x{repeats}]"
                merged["end"] = words[curr_idx - 1].get("end", merged.get("end", 0.0))
                merged["_is_hallucination"] = True
                words[i:curr_idx] = [merged]

            i += 1

    return words


# =============================================================================
# 4. LOCAL MODEL CACHE DISCOVERY (DEV ZERO-REDOWNLOAD)
# =============================================================================

def get_extra_whisper_model_dirs(primary_models_dir: str) -> List[str]:
    """
    Returns ordered list of candidate HF cache dirs (primary first, plus local dev
    caches if present) so dev-branch testing reuses existing Whisper weights without
    re-downloading gigabytes.
    """
    dirs: List[str] = []
    if primary_models_dir:
        dirs.append(primary_models_dir)
    env_extra = os.environ.get("BADWORDS_EXTRA_MODELS_DIR", "").strip()
    if env_extra and os.path.isdir(env_extra) and env_extra not in dirs:
        dirs.append(env_extra)
    # Dev scratch cache (created during Stage 2 benchmark; completely outside git repo)
    scratch_cache = (
        "/home/linux/.gemini/antigravity/brain/"
        "6a262b69-a219-4bd9-996c-82327df84d49/scratch/models"
    )
    if os.path.isdir(scratch_cache) and scratch_cache not in dirs:
        dirs.append(scratch_cache)
    return dirs


def find_whisper_models_dir(model_folder_name: str, primary_models_dir: str) -> str:
    """Finds which cache directory already holds `model_folder_name`, else returns primary."""
    for d in get_extra_whisper_model_dirs(primary_models_dir):
        snaps = os.path.join(d, model_folder_name, "snapshots")
        if os.path.isdir(snaps):
            for rev in os.listdir(snaps):
                rev_dir = os.path.join(snaps, rev)
                if os.path.isfile(os.path.join(rev_dir, "model.bin")):
                    return d
    return primary_models_dir


def get_wav2vec2_onnx_dirs(primary_models_dir: str) -> List[str]:
    """Candidate directories for quantized INT8 wav2vec2 ONNX aligner files."""
    dirs: List[str] = []
    env_dir = os.environ.get("BADWORDS_WAV2VEC2_DIR", "").strip()
    if env_dir and os.path.isdir(env_dir):
        dirs.append(env_dir)
    if primary_models_dir:
        cand = os.path.join(primary_models_dir, "wav2vec2_onnx")
        if os.path.isdir(cand) and cand not in dirs:
            dirs.append(cand)
    scratch_onnx = (
        "/home/linux/.gemini/antigravity/brain/"
        "6a262b69-a219-4bd9-996c-82327df84d49/scratch/models/wav2vec2_onnx"
    )
    if os.path.isdir(scratch_onnx) and scratch_onnx not in dirs:
        dirs.append(scratch_onnx)
    return dirs


# =============================================================================
# 5. DSP WAVEFORM BOUNDARY SNAPPER (PURE NUMPY, ZERO EXTRA MODELS)
# =============================================================================

def snap_words_dsp(words: List[Dict[str, Any]], audio_16k: np.ndarray, sr: int = 16000) -> List[Dict[str, Any]]:
    """
    Refines Whisper word boundaries using fine 2.5ms broadband RMS + high-frequency
    (>2 kHz) fricative energy envelopes directly from the 16kHz audio array.
    - Snaps pause-initial or pre-speech early Whisper starts onto true acoustic onset
      with a 25ms pre-roll cushion (protects unvoiced s/t/k/p attacks).
    - Trims abnormally stretched word tails back to acoustic decay + 35ms cushion.
    - Leaves smooth continuous mid-sentence transitions undisturbed.
    - Stamps `word_rms_db` metadata on every word.
    """
    if not words or audio_16k is None or len(audio_16k) < sr // 10:
        return words

    hop = max(1, int(sr * 0.0025))   # 2.5 ms resolution (40 samples @ 16kHz)
    win = max(hop, int(sr * 0.010))  # 10 ms analysis window
    n_frames = max(1, (len(audio_16k) - win) // hop + 1)

    # Vectorized broadband RMS + first-difference HF (~>2kHz sibilants/plosives)
    idx = np.arange(n_frames)[:, None] * hop + np.arange(win)[None, :]
    frames = audio_16k[idx]
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    rms_db = 20.0 * np.log10(rms + 1e-9)

    diff_frames = np.diff(frames, axis=1)
    hf_rms = np.sqrt(np.mean(diff_frames * diff_frames, axis=1) + 1e-12)
    hf_db = 20.0 * np.log10(hf_rms + 1e-9)

    # Adaptive speech level reference (85th percentile of active audio > -55 dB)
    active = rms_db[rms_db > -55.0]
    speech_p85 = float(np.percentile(active, 85)) if len(active) > 20 else -20.0
    onset_rms_thr = max(-52.0, speech_p85 - 24.0)
    hf_active = hf_db[rms_db > -55.0]
    hf_p85 = float(np.percentile(hf_active, 85)) if len(hf_active) > 20 else -24.0
    onset_hf_thr = max(-56.0, hf_p85 - 26.0)

    is_voiced = (rms_db >= onset_rms_thr) | (hf_db >= onset_hf_thr)
    dt = hop / float(sr)
    total_dur = len(audio_16k) / float(sr)

    def _t2f(t: float) -> int:
        return max(0, min(n_frames - 1, int(round(t / dt))))

    out = [dict(w) for w in words]
    for i, w in enumerate(out):
        ws = float(w.get("start", 0.0))
        we = float(w.get("end", ws + 0.05))
        if we < ws:
            we = ws + 0.02

        f0 = _t2f(ws)
        f1 = max(f0 + 1, _t2f(we))
        seg_rms = rms_db[f0 : min(n_frames, f1 + 1)]
        w["word_rms_db"] = round(float(np.max(seg_rms)) if len(seg_rms) else -90.0, 1)

        prev_end = float(out[i - 1]["end"]) if i > 0 else 0.0
        next_start = float(out[i + 1]["start"]) if i + 1 < len(out) else total_dur
        gap_before = ws - prev_end
        gap_after = next_start - we

        # 1. Onset snapping: snap when word starts after a pause (>= 100ms) OR
        #    Whisper placed the start inside silence while real energy starts later.
        search_from_t = max(prev_end, ws - (0.08 if gap_before >= 0.10 else 0.02))
        search_to_t = min(we - 0.02, ws + 0.55) if (we - ws) > 0.12 else min(next_start - 0.02, ws + 0.25)
        if gap_before >= 0.10 or (not is_voiced[f0] and (we - ws) >= 0.18):
            sf0 = _t2f(search_from_t)
            sf1 = _t2f(max(search_from_t, search_to_t))
            if sf1 > sf0:
                # Find first sustained voiced run (>= 3 consecutive 2.5ms frames = 7.5ms)
                sub = is_voiced[sf0 : sf1 + 1]
                onset_rel = None
                run = 0
                for k, v in enumerate(sub):
                    if v:
                        run += 1
                        if run >= 3:
                            onset_rel = k - 2
                            break
                    else:
                        run = 0
                if onset_rel is not None:
                    true_onset_t = (sf0 + onset_rel) * dt
                    # 25ms pre-roll safety cushion bounded by previous word end
                    snapped_s = max(prev_end, true_onset_t - 0.025)
                    if snapped_s < we - 0.03:
                        ws = snapped_s

        # 2. Tail trimming: if word spans > 0.45s and ends in silence before a gap,
        #    pull end back to real acoustic decay + 35ms cushion.
        if (we - ws) > 0.45 and gap_after >= 0.08 and not is_voiced[_t2f(we)]:
            tf0 = _t2f(ws + 0.05)
            tf1 = _t2f(we)
            if tf1 > tf0:
                sub = is_voiced[tf0 : tf1 + 1]
                voiced_idxs = np.nonzero(sub)[0]
                if len(voiced_idxs) > 0:
                    last_voiced_t = (tf0 + int(voiced_idxs[-1])) * dt
                    snapped_e = min(we, last_voiced_t + 0.035)
                    if snapped_e > ws + 0.05:
                        we = snapped_e

        w["start"] = round(max(0.0, ws), 4)
        w["end"] = round(max(w["start"] + 0.02, min(total_dur, we)), 4)

    # Final monotonic non-overlap guard
    for i in range(1, len(out)):
        if out[i]["start"] < out[i - 1]["end"]:
            mid = round(0.5 * (out[i]["start"] + out[i - 1]["end"]), 4)
            out[i - 1]["end"] = max(out[i - 1]["start"] + 0.02, mid)
            out[i]["start"] = max(out[i - 1]["end"], out[i]["start"])
            if out[i]["end"] <= out[i]["start"]:
                out[i]["end"] = round(out[i]["start"] + 0.02, 4)

    return out


# =============================================================================
# 6. PURE-ONNX + PURE-NUMPY WAV2VEC2 CTC FORCED ALIGNER (ZERO PYTORCH)
# =============================================================================

_EN_UNITS = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
]
_EN_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]

_PL_UNITS = [
    "zero", "jeden", "dwa", "trzy", "cztery", "pięć", "sześć", "siedem", "osiem", "dziewięć",
    "dziesięć", "jedenaście", "dwanaście", "trzynaście", "czternaście", "piętnaście",
    "szesnaście", "siedemnaście", "osiemnaście", "dziewiętnaście",
]
_PL_TENS = [
    "", "", "dwadzieścia", "trzydzieści", "czterdzieści",
    "pięćdziesiąt", "sześćdziesiąt", "siedemdziesiąt", "osiemdziesiąt", "dziewięćdziesiąt",
]
_PL_HUNDREDS = [
    "", "sto", "dwieście", "trzysta", "czterysta",
    "pięćset", "sześćset", "siedemset", "osiemset", "dziewięćset",
]


def _int_to_words_en(n: int) -> str:
    if n < 0:
        return "minus " + _int_to_words_en(-n)
    if n < 20:
        return _EN_UNITS[n]
    if n < 100:
        return _EN_TENS[n // 10] + ("" if n % 10 == 0 else " " + _EN_UNITS[n % 10])
    if n == 1080:
        return "ten eighty"
    if n == 1020:
        return "ten twenty"
    if n == 2026:
        return "twenty twenty six"
    if 1000 <= n <= 2099 and (n % 100) != 0 and (n // 100) != 20:
        return _int_to_words_en(n // 100) + " " + _int_to_words_en(n % 100)
    if n < 1000:
        rem = n % 100
        return _EN_UNITS[n // 100] + " hundred" + ("" if rem == 0 else " " + _int_to_words_en(rem))
    if n < 10000:
        rem = n % 1000
        return _EN_UNITS[n // 1000] + " thousand" + ("" if rem == 0 else " " + _int_to_words_en(rem))
    return " ".join(_EN_UNITS[int(d)] for d in str(n))


def _int_to_words_pl(n: int) -> str:
    if n < 0:
        return "minus " + _int_to_words_pl(-n)
    if n < 20:
        return _PL_UNITS[n]
    if n < 100:
        return _PL_TENS[n // 10] + ("" if n % 10 == 0 else " " + _PL_UNITS[n % 10])
    if n < 1000:
        rem = n % 100
        return _PL_HUNDREDS[n // 100] + ("" if rem == 0 else " " + _int_to_words_pl(rem))
    if n < 2000:
        rem = n % 1000
        return "tysiąc" + ("" if rem == 0 else " " + _int_to_words_pl(rem))
    if n < 5000:
        rem = n % 1000
        return _PL_UNITS[n // 1000] + " tysiące" + ("" if rem == 0 else " " + _int_to_words_pl(rem))
    return " ".join(_PL_UNITS[int(d)] for d in str(n))


def _expand_digits_for_ctc(word_text: str, lang: str) -> str:
    """Expands integer tokens (e.g. '1080', '10', '4') into spoken characters so CTC aligns numbers."""
    conv = _int_to_words_pl if lang == "pl" else _int_to_words_en

    def _repl(m):
        try:
            return " " + conv(int(m.group(0))) + " "
        except Exception:
            return " "

    return re.sub(r"\d+", _repl, word_text)


def _ctc_viterbi_align(log_probs: np.ndarray, token_ids: List[int], blank_id: int) -> List[Tuple[int, int, float]]:
    """
    Pure-NumPy CTC forced alignment (Viterbi trellis over log-probabilities).
    `log_probs`: shape (T, V) float32
    `token_ids`: list of N target character token IDs (non-blank)
    Returns list of (start_frame, end_frame, avg_prob) for each token in token_ids.
    """
    T, _ = log_probs.shape
    N = len(token_ids)
    if N == 0 or T < N:
        return []

    # Expanded CTC state sequence: [b, c0, b, c1, b, ..., c_{N-1}, b], length S = 2*N + 1
    S = 2 * N + 1
    states = np.full(S, blank_id, dtype=np.int32)
    states[1::2] = np.asarray(token_ids, dtype=np.int32)

    neg_inf = -1e30
    trellis = np.full((T, S), neg_inf, dtype=np.float64)
    backptr = np.zeros((T, S), dtype=np.int32)

    trellis[0, 0] = log_probs[0, states[0]]
    if S > 1:
        trellis[0, 1] = log_probs[0, states[1]]

    # Precompute skip-blank mask (can jump s-2 -> s when s is odd and states[s] != states[s-2])
    idx_all = np.arange(S)
    can_skip = np.zeros(S, dtype=bool)
    for s in range(2, S):
        if (s % 2 == 1) and (states[s] != states[s - 2]):
            can_skip[s] = True

    for t in range(1, T):
        prev = trellis[t - 1]
        emit = log_probs[t, states]

        # Option 0: stay at s
        best_val = prev.copy()
        best_src = idx_all.copy()

        # Option 1: advance from s - 1
        cand1 = np.empty(S, dtype=np.float64)
        cand1[0] = neg_inf
        cand1[1:] = prev[:-1]
        better1 = cand1 > best_val
        best_val = np.where(better1, cand1, best_val)
        best_src = np.where(better1, idx_all - 1, best_src)

        # Option 2: skip blank from s - 2 (only allowed on distinct consecutive chars)
        cand2 = np.full(S, neg_inf, dtype=np.float64)
        cand2[2:] = prev[:-2]
        better2 = can_skip & (cand2 > best_val)
        best_val = np.where(better2, cand2, best_val)
        best_src = np.where(better2, idx_all - 2, best_src)

        trellis[t] = best_val + emit
        backptr[t] = best_src

    # Backtrack from best valid ending state (last char or final blank)
    cur_s = S - 1
    if S >= 2 and trellis[T - 1, S - 2] > trellis[T - 1, S - 1]:
        cur_s = S - 2

    path = np.empty(T, dtype=np.int32)
    for t in range(T - 1, -1, -1):
        path[t] = cur_s
        cur_s = int(backptr[t, cur_s])

    # Extract frame spans for each target token state s = 2*k + 1
    spans: List[Tuple[int, int, float]] = []
    for k in range(N):
        target_s = 2 * k + 1
        frames_k = np.nonzero(path == target_s)[0]
        if len(frames_k) > 0:
            sf = int(frames_k[0])
            ef = int(frames_k[-1]) + 1
            prob = float(np.exp(np.mean(log_probs[frames_k, token_ids[k]])))
            spans.append((sf, ef, prob))
        else:
            spans.append((-1, -1, 0.0))
    return spans


def align_words_wav2vec2_onnx(
    words: List[Dict[str, Any]],
    audio_16k: np.ndarray,
    lang: Optional[str],
    onnx_dirs: List[str],
    sr: int = 16000,
    preroll_s: float = 0.025,
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Runs pure-ONNX (`onnxruntime`) wav2vec2 CTC forced alignment on transcribed words.
    Zero PyTorch dependency. Automatically falls back to DSP snapping if the language's
    ONNX model isn't found.
    Returns: (aligned_words, used_onnx_bool)
    """
    import json
    if not words or audio_16k is None or len(audio_16k) < sr // 10:
        return words, False

    lang_key = "pl" if str(lang or "").lower().startswith("pl") else "en"
    model_path = None
    meta_path = None
    for d in onnx_dirs:
        mp = os.path.join(d, f"wav2vec2_{lang_key}_int8.onnx")
        jp = os.path.join(d, f"wav2vec2_{lang_key}_meta.json")
        if os.path.isfile(mp) and os.path.isfile(jp):
            model_path = mp
            meta_path = jp
            break

    if not model_path or not meta_path:
        return snap_words_dsp(words, audio_16k, sr=sr), False

    try:
        import onnxruntime as ort
    except Exception:
        return snap_words_dsp(words, audio_16k, sr=sr), False

    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)

    vocab: Dict[str, int] = meta["vocab"]
    blank_id = int(meta.get("pad_token_id", 0))
    delim_tok = meta.get("word_delimiter_token", "|")
    delim_id = vocab.get(delim_tok)
    do_normalize = bool(meta.get("do_normalize", True))
    is_upper_vocab = any(k.isupper() for k in vocab.keys() if len(k) == 1 and k.isalpha())

    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = max(1, min(6, os.cpu_count() or 4))
    sess_opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(model_path, sess_options=sess_opts, providers=["CPUExecutionProvider"])

    total_dur = len(audio_16k) / float(sr)
    out = [dict(w) for w in words]

    # Group words into utterance windows (~<= 16s) split at natural pauses >= 0.40s
    groups: List[List[int]] = []
    cur_grp: List[int] = []
    for idx, w in enumerate(out):
        if not cur_grp:
            cur_grp = [idx]
            continue
        prev_e = float(out[cur_grp[-1]].get("end", 0.0))
        grp_s = float(out[cur_grp[0]].get("start", 0.0))
        cur_s = float(w.get("start", prev_e))
        cur_e = float(w.get("end", cur_s))
        if (cur_s - prev_e >= 0.40 and (prev_e - grp_s) >= 2.0) or (cur_e - grp_s >= 16.0):
            groups.append(cur_grp)
            cur_grp = [idx]
        else:
            cur_grp.append(idx)
    if cur_grp:
        groups.append(cur_grp)

    for grp in groups:
        g_start = max(0.0, float(out[grp[0]].get("start", 0.0)) - 0.35)
        g_end = min(total_dur, float(out[grp[-1]].get("end", g_start + 0.5)) + 0.35)
        if g_end - g_start < 0.08:
            continue

        s0 = int(round(g_start * sr))
        s1 = int(round(g_end * sr))
        chunk = audio_16k[s0:s1].astype(np.float32, copy=False)
        if len(chunk) < 400:
            continue

        if do_normalize:
            mean = float(np.mean(chunk))
            var = float(np.var(chunk))
            chunk = (chunk - mean) / float(np.sqrt(var + 1e-7))

        logits = sess.run(None, {"input_values": chunk[None, :]})[0][0]  # (T, V)
        # Stable log-softmax in pure NumPy
        max_l = np.max(logits, axis=-1, keepdims=True)
        lse = max_l + np.log(np.sum(np.exp(logits - max_l), axis=-1, keepdims=True) + 1e-12)
        log_probs = (logits - lse).astype(np.float32)
        T = log_probs.shape[0]
        if T < 2:
            continue
        frame_dur = (len(chunk) / float(sr)) / float(T)

        # Build token sequence and map each word to its token slice
        token_ids: List[int] = []
        word_tok_ranges: List[Tuple[int, int, int]] = []  # (word_idx, tok_start, tok_end)

        for w_idx in grp:
            raw_txt = str(out[w_idx].get("word", "")).strip()
            expanded = _expand_digits_for_ctc(raw_txt, lang_key)
            norm_txt = expanded.upper() if is_upper_vocab else expanded.lower()
            w_toks: List[int] = []
            for ch in norm_txt:
                if ch in vocab and vocab[ch] != blank_id and ch != delim_tok:
                    w_toks.append(vocab[ch])
                elif ch.isspace() and delim_id is not None and w_toks and w_toks[-1] != delim_id:
                    w_toks.append(delim_id)
            while w_toks and delim_id is not None and w_toks[-1] == delim_id:
                w_toks.pop()

            if w_toks:
                if token_ids and delim_id is not None:
                    token_ids.append(delim_id)
                ts = len(token_ids)
                token_ids.extend(w_toks)
                te = len(token_ids)
                word_tok_ranges.append((w_idx, ts, te))

        if not token_ids or T < len(token_ids):
            continue

        spans = _ctc_viterbi_align(log_probs, token_ids, blank_id)
        if not spans:
            continue

        for w_idx, ts, te in word_tok_ranges:
            valid = [sp for sp in spans[ts:te] if sp[0] >= 0]
            if not valid:
                continue
            sf = valid[0][0]
            ef = valid[-1][1]
            new_s = g_start + sf * frame_dur
            new_e = g_start + ef * frame_dur
            # Apply gentle pre-roll cushion so crisp unvoiced attacks (s/t/p/k) aren't clipped at 0ms offset
            new_s = max(0.0, new_s - preroll_s)
            new_e = min(total_dur, max(new_s + 0.03, new_e + 0.015))
            out[w_idx]["start"] = round(new_s, 4)
            out[w_idx]["end"] = round(new_e, 4)
            out[w_idx]["_ctc_aligned"] = True

    # Strict monotonic non-overlap enforcement across ALL words (including any OOV fallback)
    for i in range(1, len(out)):
        prev_s = float(out[i - 1]["start"])
        prev_e = float(out[i - 1]["end"])
        cur_s = float(out[i]["start"])
        cur_e = float(out[i]["end"])
        if cur_s < prev_e:
            # Prefer keeping the aligned start of word i by trimming word i-1's tail cushion
            if prev_s + 0.025 <= cur_s:
                out[i - 1]["end"] = round(cur_s, 4)
            else:
                mid = round(0.5 * (prev_e + cur_s), 4)
                out[i - 1]["end"] = max(round(prev_s + 0.02, 4), mid)
                out[i]["start"] = max(out[i - 1]["end"], cur_s)
        if float(out[i]["end"]) <= float(out[i]["start"]):
            out[i]["end"] = round(float(out[i]["start"]) + 0.03, 4)

    return out, True


# =============================================================================
# 7. SUBPROCESS RUNNER SCRIPT GENERATOR FOR EXPERIMENTAL ENGINES
# =============================================================================

def build_experimental_runner_script(
    *,
    engine_id: str,
    safe_audio_path: str,
    safe_json_path: str,
    safe_models_dir: str,
    safe_libs_dir: str,
    safe_bin_dir: str,
    src_dir: str,
    model_size: str,
    lang: Optional[str],
    fw_device: str,
    compute_type: str,
    initial_prompt_str: str,
    hotwords_str: str,
    optimal_cpu_threads: int,
    model_cpu_threads: int,
    worker_cnt: int,
    is_mac: bool,
    cuda_preinit_code: str,
    av_compat_code: str,
    hf_win_snippet: str,
    onnx_dirs: List[str],
) -> str:
    """
    Generates the isolated Python subprocess script for Exp 1 / Exp 2 / Exp 3.
    Speaks BadWords' exact stdout protocol (CHUNK_PROGRESS, CHUNK_STREAM, FW_ERROR).
    """
    return f"""# -*- coding: utf-8 -*-
import sys, os, json, time
import numpy as np

if sys.platform == 'win32':
    try:
        if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

os.environ["PATH"] = {repr(safe_bin_dir)} + os.pathsep + os.environ.get("PATH", "")
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUTF8"] = "1"
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
os.environ["OMP_WAIT_POLICY"] = "PASSIVE"
os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HOME"] = {repr(safe_models_dir)}
os.environ["OMP_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["MKL_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["OPENBLAS_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
os.environ["NUMEXPR_NUM_THREADS"] = {repr(str(optimal_cpu_threads))}
{f'os.environ["VECLIB_MAXIMUM_THREADS"] = {repr(str(optimal_cpu_threads))}' if is_mac else ""}

libs_dir = {repr(safe_libs_dir)}
if os.path.exists(libs_dir) and libs_dir not in sys.path:
    sys.path.insert(0, libs_dir)
src_dir = {repr(src_dir)}
if os.path.exists(src_dir) and src_dir not in sys.path:
    sys.path.insert(0, src_dir)

{cuda_preinit_code}
{av_compat_code}
{hf_win_snippet}

def _build_silero_chunks(audio_16k, sr=16000, min_dur=15.0, max_dur=26.0, overlap_s=1.5):
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    total_s = len(audio_16k) / float(sr)
    if total_s <= max_dur:
        return [(0.0, total_s, 0.0, total_s)]
    vad_opts = VadOptions(
        threshold=0.20,
        min_speech_duration_ms=100,
        min_silence_duration_ms=250,
        speech_pad_ms=350,
    )
    ts = get_speech_timestamps(audio_16k, vad_options=vad_opts, sampling_rate=sr)
    if not ts:
        return [(0.0, total_s, 0.0, total_s)]

    islands = [(seg["start"] / float(sr), seg["end"] / float(sr)) for seg in ts]
    clusters = []
    i = 0
    while i < len(islands):
        c_start = islands[i][0]
        j = i
        best_j = i
        best_gap = -1.0
        while j < len(islands) and (islands[j][1] - c_start) <= max_dur:
            dur = islands[j][1] - c_start
            if j == len(islands) - 1:
                best_j = j
                break
            gap = islands[j + 1][0] - islands[j][1]
            if dur >= min_dur and gap > best_gap:
                best_gap = gap
                best_j = j
            elif best_gap < 0:
                best_j = j
            j += 1
        c_end = islands[best_j][1]
        clusters.append((c_start, c_end))
        i = best_j + 1

    # Add safe overlap for Whisper context while tracking non-overlapping keep windows
    out = []
    for idx, (cs, ce) in enumerate(clusters):
        prev_ce = clusters[idx - 1][1] if idx > 0 else 0.0
        next_cs = clusters[idx + 1][0] if idx + 1 < len(clusters) else total_s
        keep_s = 0.0 if idx == 0 else 0.5 * (prev_ce + cs)
        keep_e = total_s if idx + 1 == len(clusters) else 0.5 * (ce + next_cs)
        pad_s = max(0.0, cs - (overlap_s if idx > 0 else 0.35))
        pad_e = min(total_s, ce + (overlap_s if idx + 1 < len(clusters) else 0.35))
        out.append((pad_s, pad_e, keep_s, keep_e))
    return out

try:
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    from engine.experimental_asr import snap_words_dsp, align_words_wav2vec2_onnx

    engine_id = {repr(engine_id)}
    model_size = {repr(model_size)}
    target_device = {repr(fw_device)}
    target_compute = {repr(compute_type)}
    lang_arg = {repr(lang) if lang and str(lang).lower() != 'auto' else 'None'}
    initial_prompt_str = {repr(initial_prompt_str)}
    hotwords_str = {repr(hotwords_str)}
    onnx_dirs = {repr(onnx_dirs)}

    print(f"[ExpLab:{{engine_id}}] Loading Faster-Whisper {{model_size}} on {{target_device}} ({{target_compute}})...", flush=True)
    model = WhisperModel(
        model_size,
        device=target_device,
        compute_type=target_compute,
        cpu_threads={model_cpu_threads},
        num_workers={worker_cnt},
        download_root={repr(safe_models_dir)},
    )

    print("[ExpLab] Decoding raw 16kHz audio and running Silero VAD...", flush=True)
    audio_array = decode_audio({repr(safe_audio_path)}, sampling_rate=16000)
    chunks = _build_silero_chunks(audio_array, sr=16000)
    total_chunks = len(chunks)
    total_dur = max(0.1, len(audio_array) / 16000.0)
    print(f"[ExpLab] Silero VAD built {{total_chunks}} smart chunk(s) over {{total_dur:.2f}}s.", flush=True)

    all_words = []
    detected_lang = lang_arg or "en"
    stream_seq = 0

    for c_idx, (pad_s, pad_e, keep_s, keep_e) in enumerate(chunks):
        s_idx = int(round(pad_s * 16000))
        e_idx = int(round(pad_e * 16000))
        chunk_audio = audio_array[s_idx:e_idx]
        if len(chunk_audio) == 0:
            continue
        print(f"[ExpLab] Chunk {{c_idx+1}}/{{total_chunks}}: {{pad_s:.2f}}s-{{pad_e:.2f}}s (keep {{keep_s:.2f}}s-{{keep_e:.2f}}s)", flush=True)

        tx_kwargs = dict(
            beam_size=3,
            patience=1.0,
            language=lang_arg,
            initial_prompt=initial_prompt_str or None,
            condition_on_previous_text=False,
            vad_filter=False,
            temperature=(0.0, 0.2, 0.4, 0.6),
            no_speech_threshold=0.85,
            log_prob_threshold=-1.2,
            compression_ratio_threshold=2.8,
            no_repeat_ngram_size=0,
            word_timestamps=True,
        )
        if hotwords_str:
            tx_kwargs["hotwords"] = hotwords_str

        segments_gen, info = model.transcribe(chunk_audio, **tx_kwargs)
        if c_idx == 0 and getattr(info, "language", None):
            detected_lang = info.language

        for seg in segments_gen:
            seg_words = []
            if seg.words:
                for w in seg.words:
                    ws = float(w.start) + pad_s
                    we = float(w.end) + pad_s
                    mid = 0.5 * (ws + we)
                    if keep_s <= mid < keep_e or (c_idx == total_chunks - 1 and mid >= keep_s):
                        seg_words.append({{
                            "word": w.word,
                            "start": round(ws, 4),
                            "end": round(we, 4),
                            "probability": float(getattr(w, "probability", 1.0)),
                        }})
            if seg_words:
                all_words.extend(seg_words)
                pct = min(92 if engine_id != "exp_silero_opt" else 98, int((seg_words[-1]["end"] / total_dur) * 92))
                print(f"CHUNK_PROGRESS: {{pct}}", flush=True)
                seg_obj = {{
                    "start": seg_words[0]["start"],
                    "end": seg_words[-1]["end"],
                    "text": "".join(x["word"] for x in seg_words),
                    "words": seg_words,
                }}
                chunk_payload = {{
                    "idx": stream_seq,
                    "total": -1,
                    "start": seg_obj["start"],
                    "end": seg_obj["end"],
                    "segments": [seg_obj],
                    "percent": pct,
                }}
                stream_seq += 1
                print(f"CHUNK_STREAM: {{json.dumps(chunk_payload)}}", flush=True)

    # Sort monotonically by start time
    all_words.sort(key=lambda x: (x["start"], x["end"]))

    align_note = "whisper_dtw"
    if engine_id == "exp_dsp_snap":
        print("[ExpLab] Running pure-NumPy 2.5ms DSP waveform boundary snapper...", flush=True)
        all_words = snap_words_dsp(all_words, audio_array, sr=16000)
        align_note = "dsp_2.5ms"
    elif engine_id == "exp_wav2vec2_onnx":
        print(f"[ExpLab] Running pure-ONNX wav2vec2 CTC forced alignment (lang={{detected_lang}})...", flush=True)
        all_words, used_onnx = align_words_wav2vec2_onnx(
            all_words, audio_array, detected_lang, onnx_dirs=onnx_dirs, sr=16000, preroll_s=0.025
        )
        align_note = "wav2vec2_onnx_int8" if used_onnx else "dsp_fallback"
        print(f"[ExpLab] Alignment finished: {{align_note}}", flush=True)

    print("CHUNK_PROGRESS: 99", flush=True)

    output_segments = []
    if all_words:
        output_segments.append({{
            "start": all_words[0]["start"],
            "end": all_words[-1]["end"],
            "text": "".join(x["word"] for x in all_words),
            "words": all_words,
        }})

    final_data = {{
        "segments": output_segments,
        "language": detected_lang,
        "exp_engine_id": engine_id,
        "exp_align_method": align_note,
    }}
    with open({repr(safe_json_path)}, "w", encoding="utf-8") as f:
        json.dump(final_data, f)
    print("CHUNK_PROGRESS: 100", flush=True)
    print("Transcription Done.", flush=True)

except Exception as e:
    print(f"FW_ERROR: {{e}}", flush=True)
    import traceback
    traceback.print_exc()
    sys.exit(1)
"""
