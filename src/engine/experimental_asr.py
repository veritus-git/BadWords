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
  - exp_silero_opt:    Silero VAD ONNX (12-20s) + tuned Whisper + VAD recovery guard + safe sanitizer
  - exp_dsp_snap:      Exp 1 + pure-NumPy 2.5ms acoustic onset/offset boundary snapper
  - exp_wav2vec2_onnx: Exp 1 + preloaded pure-ONNX (onnxruntime) CTC forced aligner
                       with per-chunk async streaming (CPU ONNX parallel with GPU Whisper)
                       and per-word drift/stretch armor (zero PyTorch).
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
        "description": "Raw audio + zero-overlap Silero VAD (8-22s) + deterministic beam=1 + VAD guard + hotwords + safe retakes.",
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
        "description": "Exp 1 + preloaded async per-chunk onnxruntime CTC aligner with drift/stretch armor (0ms offset).",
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
    Extracts hard structural technical tokens (paths, filenames, shortcuts,
    alphanumeric model codes, IP/MAC addresses, CamelCase identifiers) FIRST,
    followed by acronyms and proper nouns, for faster-whisper's dedicated
    `hotwords` parameter (kept completely separate from initial_prompt).
    """
    if not text or not text.strip():
        return ""

    hard_tech: List[str] = []
    soft_names: List[str] = []

    # 1. System paths and URLs (e.g. /etc/netplan, /usr/share/doc/netplan/examples/static.yaml)
    hard_tech.extend(re.findall(r"(?<!\w)(?:/[a-zA-Z0-9_.-]+)+", text))
    # 2. Files, domains & extensions (e.g. 50-cloud-init.yaml, static.yaml, google.com)
    hard_tech.extend(re.findall(
        r"\b[\w-]+\.(?:yaml|yml|txt|conf|exe|sh|json|xml|csv|log|py|js|cjs|cpp|h|com|org|net|io|pl|ogg|wav|mov|mp4|drt)\b",
        text,
    ))
    # 3. Special character clusters (e.g. CTRL+K, CTRL+O, 50-cloud-init, C++, C#, /24)
    hard_tech.extend(re.findall(r"(?<![\w/])[a-zA-Z0-9_]+[-+*/#]+[a-zA-Z0-9_]*(?![\w/])", text))
    hard_tech.extend(re.findall(r"(?<!\w)/[0-9]{1,3}\b", text))
    # 4. Alphanumeric technical tokens (e.g. 1080Ti, CTranslate2, enp3s0, eno1, eth0)
    hard_tech.extend(re.findall(
        r"\b(?:[A-Za-z]+[0-9]+[A-Za-z0-9._-]*|[0-9]+[A-Za-z]+[A-Za-z0-9._-]*)\b", text
    ))
    # 5. IPv4 / IPv6 / MAC addresses
    hard_tech.extend(re.findall(r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b", text))
    hard_tech.extend(re.findall(r"\b(?:[A-Fa-f0-9]{1,4}:){7}[A-Fa-f0-9]{1,4}\b", text))
    hard_tech.extend(re.findall(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}(?:[0-9A-Fa-f]{2})\b", text))
    # 6. CamelCase identifiers (e.g. BadWords, DaVinci, DeepFilterNet, MacBook, PySide6)
    hard_tech.extend(re.findall(r"\b[A-Za-z]*[a-z][A-Z][A-Za-z0-9]*\b", text))
    # 7. Acronyms / all-caps (require >= 4 chars to avoid short trap words like TAB/IP/OK triggering loops)
    hard_tech.extend(re.findall(r"\b[A-Z]{4,}[0-9]*\b", text))

    # 8. Multi-word capitalized phrases ON THE SAME LINE ONLY (never cross newlines!)
    for m in re.finditer(
        r"\b([A-Z][A-Za-z0-9]+(?:[ \t]+(?:[A-Z][A-Za-z0-9]*|[0-9]+[A-Za-z]*)){1,3})\b",
        text,
    ):
        phrase = m.group(1).strip()
        first_tok = phrase.split()[0]
        if first_tok not in _STOPWORDS_CAP:
            soft_names.append(phrase)
    # 9. Mid-sentence capitalized proper nouns (same line only)
    for m in re.finditer(r"(?<![.!?:\n][ \t])(?<![\n^])\b([A-Z][a-z]{2,}[A-Za-z0-9]*)\b", text):
        tok = m.group(1)
        if tok not in _STOPWORDS_CAP:
            soft_names.append(tok)

    def _dedup_sort(raw_items: List[str], seen_lower: set) -> List[str]:
        out_list: List[str] = []
        for raw in raw_items:
            item = raw.strip(".,!?\"'()[]{}:;-")
            if len(item) < 2 or item.isnumeric():
                continue
            low = item.lower()
            if low in seen_lower or item in _STOPWORDS_CAP:
                continue
            seen_lower.add(low)
            out_list.append(item)
        out_list.sort(key=lambda s: (-len(s), s.lower()))
        return out_list

    seen: set = set()
    ordered = _dedup_sort(hard_tech, seen) + _dedup_sort(soft_names, seen)

    selected: List[str] = []
    total_len = 0
    for item in ordered:
        add_len = len(item) + (2 if selected else 0)
        if total_len + add_len > max_chars:
            continue
        selected.append(item)
        total_len += add_len

    return ", ".join(selected)


# =============================================================================
# 3. SAFE HALLUCINATION SANITIZER & LOOP DETECTOR
# =============================================================================

_PHANTOM_HALLUC_PHRASES = (
    "thank you",
    "thanks for watching",
    "thank you for watching",
    "thanks for listening",
    "please subscribe",
    "subtitles by",
    "amara.org",
    "zdjęcia i montaż",
    "napisy stworzone",
    "dziękuję za uwagę",
    "dzięki za oglądanie",
)


def filter_phantom_and_unintelligible_segment(seg_words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Drops Whisper segments that are clearly unintelligible guesses or classic
    YouTube phantom hallucinations ('Thank you.', 'Thanks for watching.'),
    letting BadWords render an honest '(...)' inaudible marker instead of fake words.
    """
    if not seg_words:
        return []

    probs = [float(w.get("probability", 1.0)) for w in seg_words]
    avg_prob = sum(probs) / max(1, len(probs))
    min_prob = min(probs)

    # 1. Whole segment is low-confidence mumbling/noise -> omit so BadWords marks '(...)'
    if avg_prob < 0.35:
        return []
    if len(seg_words) <= 3 and avg_prob < 0.48:
        return []

    # 2. Classic phantom phrases ('That's it. Thank you. Thank you.', 'Thanks for watching!')
    norm_seg = re.sub(r"[^\w\s]", " ", " ".join(str(w.get("word", "")) for w in seg_words).lower())
    norm_seg = re.sub(r"\s+", " ", norm_seg).strip()
    has_phantom = any(p in norm_seg for p in _PHANTOM_HALLUC_PHRASES)
    if has_phantom:
        # Drop if short/isolated or if any word in the segment was uncertain (prob < 0.45)
        if len(seg_words) <= 8 or min_prob < 0.45 or avg_prob < 0.72:
            return []

    return seg_words


def dedup_phantom_echo_words(words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Merges Whisper segment-boundary phantom echoes where a single spoken word was
    split across two segments and emitted twice back-to-back with near-zero gap
    (e.g. ' copy.' 185.601-185.727s + ' Copy.' 185.727-185.898s, total 0.297s).
    Genuine human repetitions have either a pause > 45ms, physically realistic
    combined duration (> max(0.38s, 0.105s * chars)), or high confidence on both.
    """
    if not words or len(words) < 2:
        return words

    def _norm(w: Dict[str, Any]) -> str:
        return re.sub(r"[^\w]+", "", str(w.get("word", "")).lower())

    out: List[Dict[str, Any]] = [dict(words[0])]
    for raw_w in words[1:]:
        cur = dict(raw_w)
        prev = out[-1]
        n1 = _norm(prev)
        n2 = _norm(cur)

        if n1 and n1 == n2 and len(n1) >= 3:
            p_s = float(prev.get("start", 0.0))
            p_e = float(prev.get("end", p_s))
            c_s = float(cur.get("start", p_e))
            c_e = float(cur.get("end", c_s))
            gap = c_s - p_e
            combined_dur = c_e - p_s
            max_impossible_double = max(0.38, 0.105 * len(n1))

            p1 = float(prev.get("probability", 1.0))
            p2 = float(cur.get("probability", 1.0))
            a1 = prev.get("_ctc_aligned")
            a2 = cur.get("_ctc_aligned")
            uncertain_or_rescued = (
                min(p1, p2) < 0.65
                or a1 in ("dsp_rescued", "whisper_fallback")
                or a2 in ("dsp_rescued", "whisper_fallback")
            )

            if gap <= 0.045 and combined_dur <= max_impossible_double and uncertain_or_rescued:
                prev["end"] = round(max(p_e, c_e), 4)
                prev["probability"] = max(p1, p2)
                if a1 is True or a2 is True:
                    prev["_ctc_aligned"] = True
                continue

        out.append(cur)
    return out


def detect_hallucination_loop_spans(raw_words: List[Dict[str, Any]]) -> List[Tuple[int, int]]:
    """
    Finds index ranges (start_idx, end_idx_exclusive) inside raw_words that are
    obvious Whisper decoding loops (e.g. '-k' x111 or 'Khm,' x6).
    Genuine 2x-4x human retakes are NOT flagged.
    """
    if not raw_words:
        return []

    def _norm(txt: str) -> str:
        return re.sub(r"[^\w\s'-]", "", str(txt or "").strip()).lower()

    spans: List[Tuple[int, int]] = []
    used = [False] * len(raw_words)

    for n in range(1, 5):
        i = 0
        while i <= len(raw_words) - n * 2:
            if any(used[i : i + n]):
                i += 1
                continue
            ngram = [_norm(w.get("word", "")) for w in raw_words[i : i + n]]
            if not any(ngram):
                i += 1
                continue
            repeats = 1
            curr = i + n
            while curr <= len(raw_words) - n and not any(used[curr : curr + n]):
                if [_norm(w.get("word", "")) for w in raw_words[curr : curr + n]] == ngram:
                    repeats += 1
                    curr += n
                else:
                    break

            min_rapid = 5 if n == 1 else 5
            hard_rep = 8 if n == 1 else 7
            is_loop = False
            if repeats >= hard_rep:
                is_loop = True
            elif repeats >= min_rapid:
                span_s = max(
                    0.0,
                    float(raw_words[curr - 1].get("end", 0.0)) - float(raw_words[i].get("start", 0.0)),
                )
                avg_tok_s = span_s / max(1, repeats * n)
                if avg_tok_s <= (0.28 if n == 1 else 0.20):
                    is_loop = True

            if is_loop:
                spans.append((i, curr))
                for k in range(i, curr):
                    used[k] = True
                i = curr
            else:
                i += 1
    return spans


def sanitize_hallucinations_safe(raw_words: List[Dict[str, Any]], quick: bool = False) -> List[Dict[str, Any]]:
    """
    Replaces BadWords' aggressive [x4] compressor for experimental engines.
    Genuine human retakes (e.g. 3-4 takes of 'When you click start' spoken at normal
    human cadence with pauses) are NEVER collapsed.
    Only rapid, robotic Whisper decoding loops are collapsed.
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
# 4. SILERO VAD COVERAGE GUARD (AUTO-RECOVERY FOR DROPPED WHISPER CHUNKS)
# =============================================================================

def find_uncovered_vad_gaps(
    chunk_words: List[Dict[str, Any]],
    vad_intervals: List[Tuple[float, float]],
    keep_s: float,
    keep_e: float,
    audio_16k: np.ndarray,
    sr: int = 16000,
    min_gap_s: float = 1.25,
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """
    Compares transcribed words inside [keep_s, keep_e) against Silero VAD speech
    intervals to detect speech spans that Whisper silently skipped (timestamp jump)
    or corrupted with a hallucination loop.

    Returns:
      - uncovered_gaps: list of (gap_start_s, gap_end_s) >= min_gap_s needing recovery
      - loop_time_spans: list of (start_s, end_s) belonging to detected loop tokens
    """
    loop_idx_spans = detect_hallucination_loop_spans(chunk_words)
    loop_idx_set = set()
    loop_time_spans: List[Tuple[float, float]] = []
    for a, b in loop_idx_spans:
        for k in range(a, b):
            loop_idx_set.add(k)
        ls = float(chunk_words[a].get("start", 0.0))
        le = float(chunk_words[b - 1].get("end", ls))
        loop_time_spans.append((ls, le))

    # Build covered time spans from healthy (non-loop) words with +/- 0.45s margin
    covered: List[Tuple[float, float]] = []
    for idx, w in enumerate(chunk_words):
        if idx in loop_idx_set:
            continue
        ws = float(w.get("start", 0.0))
        we = float(w.get("end", ws))
        # Ignore pathologically stretched single words (> 3.0s) from masking missing speech
        if (we - ws) > 3.0:
            covered.append((max(keep_s, ws - 0.35), min(keep_e, ws + 0.85)))
            covered.append((max(keep_s, we - 0.85), min(keep_e, we + 0.35)))
        else:
            covered.append((max(keep_s, ws - 0.45), min(keep_e, we + 0.45)))

    covered.sort()
    merged_cov: List[Tuple[float, float]] = []
    for cs, ce in covered:
        if not merged_cov or cs > merged_cov[-1][1]:
            merged_cov.append((cs, ce))
        else:
            merged_cov[-1] = (merged_cov[-1][0], max(merged_cov[-1][1], ce))

    # Subtract covered intervals from each VAD speech interval inside [keep_s, keep_e)
    raw_gaps: List[Tuple[float, float]] = []
    for vs, ve in vad_intervals:
        s0 = max(keep_s, vs)
        e0 = min(keep_e, ve)
        if e0 - s0 < min_gap_s:
            continue
        cur = s0
        for cs, ce in merged_cov:
            if ce <= cur:
                continue
            if cs >= e0:
                break
            if cs > cur:
                raw_gaps.append((cur, cs))
            cur = max(cur, ce)
        if e0 > cur:
            raw_gaps.append((cur, e0))

    # Merge nearby uncovered gaps (separated by < 0.7s) and verify audible RMS > -48 dB
    raw_gaps.sort()
    merged_gaps: List[Tuple[float, float]] = []
    for gs, ge in raw_gaps:
        if not merged_gaps or gs > merged_gaps[-1][1] + 0.70:
            merged_gaps.append((gs, ge))
        else:
            merged_gaps[-1] = (merged_gaps[-1][0], max(merged_gaps[-1][1], ge))

    valid_gaps: List[Tuple[float, float]] = []
    for gs, ge in merged_gaps:
        if (ge - gs) < min_gap_s:
            continue
        a0 = max(0, int(round(gs * sr)))
        a1 = min(len(audio_16k), int(round(ge * sr)))
        if a1 <= a0 + 160:
            continue
        seg = audio_16k[a0:a1]
        rms_db = 20.0 * float(np.log10(float(np.sqrt(np.mean(seg * seg) + 1e-12)) + 1e-9))
        # Require genuine audible speech energy (> -42 dB) so quiet breaths/room tone never trigger re-pass
        if rms_db > -42.0:
            valid_gaps.append((gs, ge))

    return valid_gaps, loop_time_spans


# =============================================================================
# 5. LOCAL MODEL CACHE DISCOVERY (DEV ZERO-REDOWNLOAD)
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
# 6. DSP WAVEFORM BOUNDARY SNAPPER (PURE NUMPY, ZERO EXTRA MODELS)
# =============================================================================

def _compute_local_voiced_envelope(audio_16k: np.ndarray, sr: int = 16000) -> Tuple[np.ndarray, np.ndarray, float]:
    """Computes 2.5ms broadband RMS dB and boolean voiced mask over an audio slice."""
    hop = max(1, int(sr * 0.0025))   # 2.5 ms
    win = max(hop, int(sr * 0.010))  # 10 ms
    if len(audio_16k) < win:
        return np.array([-90.0]), np.array([False]), hop / float(sr)
    n_frames = max(1, (len(audio_16k) - win) // hop + 1)
    idx = np.arange(n_frames)[:, None] * hop + np.arange(win)[None, :]
    frames = audio_16k[idx]
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    rms_db = 20.0 * np.log10(rms + 1e-9)

    diff_frames = np.diff(frames, axis=1)
    hf_rms = np.sqrt(np.mean(diff_frames * diff_frames, axis=1) + 1e-12)
    hf_db = 20.0 * np.log10(hf_rms + 1e-9)

    active = rms_db[rms_db > -55.0]
    speech_p85 = float(np.percentile(active, 85)) if len(active) > 10 else -20.0
    onset_rms_thr = max(-52.0, speech_p85 - 24.0)
    hf_active = hf_db[rms_db > -55.0]
    hf_p85 = float(np.percentile(hf_active, 85)) if len(hf_active) > 10 else -24.0
    onset_hf_thr = max(-56.0, hf_p85 - 26.0)

    is_voiced = (rms_db >= onset_rms_thr) | (hf_db >= onset_hf_thr)
    return rms_db, is_voiced, hop / float(sr)


def _rescue_stretched_word_dsp(
    ws: float,
    we: float,
    raw_ws: float,
    raw_we: float,
    audio_16k: np.ndarray,
    sr: int = 16000,
    preroll_s: float = 0.025,
) -> Tuple[float, float]:
    """
    Rescues a word that CTC stretched across an internal pause/stutter (e.g. 'CIDR'
    spanning 2.54s because Whisper dropped a stuttered 'C... using').
    Locates the cleanest voiced burst inside [ws, we] closest to Whisper's own span
    and trims away the leading silence/dropped-stutter gap.
    """
    total_dur = len(audio_16k) / float(sr)
    pad_s = max(0.0, min(ws, raw_ws) - 0.15)
    pad_e = min(total_dur, max(we, raw_we) + 0.15)
    a0 = int(round(pad_s * sr))
    a1 = int(round(pad_e * sr))
    if a1 - a0 < int(sr * 0.05):
        return raw_ws, raw_we

    _, is_voiced, dt = _compute_local_voiced_envelope(audio_16k[a0:a1], sr=sr)
    n_f = len(is_voiced)
    if n_f < 6:
        return raw_ws, raw_we

    # Extract contiguous voiced islands (bridging brief <60ms consonant dips)
    bridge_f = max(1, int(round(0.060 / dt)))
    filled = is_voiced.copy()
    i = 0
    while i < n_f:
        if not filled[i]:
            j = i
            while j < n_f and not filled[j]:
                j += 1
            if i > 0 and j < n_f and (j - i) <= bridge_f:
                filled[i:j] = True
            i = j
        else:
            i += 1

    islands: List[Tuple[float, float]] = []
    i = 0
    while i < n_f:
        if filled[i]:
            j = i
            while j < n_f and filled[j]:
                j += 1
            if (j - i) >= 4:  # >= 10ms voiced burst
                islands.append((pad_s + i * dt, pad_s + j * dt))
            i = j
        else:
            i += 1

    if not islands:
        return raw_ws, raw_we

    # Pick the voiced island closest to the END of the stretched span (where the true
    # final spoken word sits before the next word, e.g. 'CIDR' right before 'notation')
    target_mid = 0.5 * (raw_ws + raw_we)
    in_span = [isl for isl in islands if isl[1] >= ws - 0.05 and isl[0] <= we + 0.05]
    cands = in_span or islands
    # Prefer the last voiced island if the stretch was caused by a dropped pre-stutter
    best = max(cands, key=lambda isl: (isl[1] <= we + 0.08, -abs(0.5 * (isl[0] + isl[1]) - max(target_mid, we - 0.25))))
    new_s = max(0.0, best[0] - preroll_s)
    new_e = min(total_dur, max(new_s + 0.04, best[1] + 0.02))
    return round(new_s, 4), round(new_e, 4)


def snap_words_dsp(words: List[Dict[str, Any]], audio_16k: np.ndarray, sr: int = 16000) -> List[Dict[str, Any]]:
    """
    Refines Whisper word boundaries using fine 2.5ms broadband RMS + high-frequency
    (>2 kHz) fricative energy envelopes directly from the 16kHz audio array.
    Operates cleanly on either a full track or a single streaming chunk.
    """
    if not words or audio_16k is None or len(audio_16k) < sr // 10:
        return words

    total_dur = len(audio_16k) / float(sr)
    # Slice local audio region around the provided words so per-chunk snapping is O(chunk_dur)
    win_s = max(0.0, float(words[0].get("start", 0.0)) - 0.6)
    win_e = min(total_dur, float(words[-1].get("end", win_s + 0.5)) + 0.6)
    a0 = int(round(win_s * sr))
    a1 = int(round(win_e * sr))
    if a1 - a0 < int(sr * 0.05):
        return words

    rms_db, is_voiced, dt = _compute_local_voiced_envelope(audio_16k[a0:a1], sr=sr)
    n_frames = len(rms_db)

    def _t2f(t: float) -> int:
        return max(0, min(n_frames - 1, int(round((t - win_s) / dt))))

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

        prev_end = float(out[i - 1]["end"]) if i > 0 else win_s
        next_start = float(out[i + 1]["start"]) if i + 1 < len(out) else total_dur
        gap_before = ws - prev_end
        gap_after = next_start - we

        search_from_t = max(prev_end, ws - (0.08 if gap_before >= 0.10 else 0.02))
        search_to_t = min(we - 0.02, ws + 0.55) if (we - ws) > 0.12 else min(next_start - 0.02, ws + 0.25)
        if gap_before >= 0.10 or (not is_voiced[f0] and (we - ws) >= 0.18):
            sf0 = _t2f(search_from_t)
            sf1 = _t2f(max(search_from_t, search_to_t))
            if sf1 > sf0:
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
                    true_onset_t = win_s + (sf0 + onset_rel) * dt
                    snapped_s = max(prev_end, true_onset_t - 0.025)
                    if snapped_s < we - 0.03:
                        ws = snapped_s

        if (we - ws) > 0.45 and gap_after >= 0.08 and not is_voiced[_t2f(we)]:
            tf0 = _t2f(ws + 0.05)
            tf1 = _t2f(we)
            if tf1 > tf0:
                sub = is_voiced[tf0 : tf1 + 1]
                voiced_idxs = np.nonzero(sub)[0]
                if len(voiced_idxs) > 0:
                    last_voiced_t = win_s + (tf0 + int(voiced_idxs[-1])) * dt
                    snapped_e = min(we, last_voiced_t + 0.035)
                    if snapped_e > ws + 0.05:
                        we = snapped_e

        w["start"] = round(max(0.0, ws), 4)
        w["end"] = round(max(w["start"] + 0.02, min(total_dur, we)), 4)

    for i in range(1, len(out)):
        if out[i]["start"] < out[i - 1]["end"]:
            mid = round(0.5 * (out[i]["start"] + out[i - 1]["end"]), 4)
            out[i - 1]["end"] = max(out[i - 1]["start"] + 0.02, mid)
            out[i]["start"] = max(out[i - 1]["end"], out[i]["start"])
            if out[i]["end"] <= out[i]["start"]:
                out[i]["end"] = round(out[i]["start"] + 0.02, 4)

    return out


# =============================================================================
# 7. PRELOADED PURE-ONNX WAV2VEC2 CTC FORCED ALIGNER WITH PER-WORD ARMOR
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
    """Expands integer tokens and path separators into spoken tokens for CTC alignment."""
    txt = re.sub(r"[/\\._+-]+", " ", str(word_text or ""))
    conv = _int_to_words_pl if lang == "pl" else _int_to_words_en

    def _repl(m):
        try:
            return " " + conv(int(m.group(0))) + " "
        except Exception:
            return " "

    return re.sub(r"\d+", _repl, txt)


def _ctc_viterbi_align(log_probs: np.ndarray, token_ids: List[int], blank_id: int) -> List[Tuple[int, int, float]]:
    """
    Pure-NumPy CTC forced alignment (Viterbi trellis over log-probabilities).
    Returns list of (start_frame, end_frame, avg_prob) for each target character token.
    """
    T, _ = log_probs.shape
    N = len(token_ids)
    if N == 0 or T < N:
        return []

    S = 2 * N + 1
    states = np.full(S, blank_id, dtype=np.int32)
    states[1::2] = np.asarray(token_ids, dtype=np.int32)

    neg_inf = -1e30
    trellis = np.full((T, S), neg_inf, dtype=np.float64)
    backptr = np.zeros((T, S), dtype=np.int32)

    trellis[0, 0] = log_probs[0, states[0]]
    if S > 1:
        trellis[0, 1] = log_probs[0, states[1]]

    idx_all = np.arange(S)
    can_skip = np.zeros(S, dtype=bool)
    for s in range(2, S):
        if (s % 2 == 1) and (states[s] != states[s - 2]):
            can_skip[s] = True

    for t in range(1, T):
        prev = trellis[t - 1]
        emit = log_probs[t, states]

        best_val = prev.copy()
        best_src = idx_all.copy()

        cand1 = np.empty(S, dtype=np.float64)
        cand1[0] = neg_inf
        cand1[1:] = prev[:-1]
        better1 = cand1 > best_val
        best_val = np.where(better1, cand1, best_val)
        best_src = np.where(better1, idx_all - 1, best_src)

        cand2 = np.full(S, neg_inf, dtype=np.float64)
        cand2[2:] = prev[:-2]
        better2 = can_skip & (cand2 > best_val)
        best_val = np.where(better2, cand2, best_val)
        best_src = np.where(better2, idx_all - 2, best_src)

        trellis[t] = best_val + emit
        backptr[t] = best_src

    cur_s = S - 1
    if S >= 2 and trellis[T - 1, S - 2] > trellis[T - 1, S - 1]:
        cur_s = S - 2

    path = np.empty(T, dtype=np.int32)
    for t in range(T - 1, -1, -1):
        path[t] = cur_s
        cur_s = int(backptr[t, cur_s])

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


def _refine_pause_border_edges_waveform(
    words: List[Dict[str, Any]],
    audio_16k: np.ndarray,
    sr: int = 16000,
) -> List[Dict[str, Any]]:
    """
    Adaptive Waveform Zero-Energy Edge Walker for pause-bordering CTC words ONLY.
    - Leaves continuous mid-sentence words (gap < 120ms) 100% untouched.
    - Adapts its silence floor to the local chunk's noise floor + speech level
      so it works identically on quiet studio mics and noisier rooms.
    - Gently walks slightly-late CTC word starts backwards (e.g. 'isn't' onset
      clipped by 30-40ms) and slightly-early CTC word ends forwards (e.g. 'server'
      trailing 'r') to the true local silence boundary (max 120ms shift).
    """
    if not words or audio_16k is None or len(audio_16k) < sr // 10:
        return words

    total_dur = len(audio_16k) / float(sr)
    win_s = max(0.0, float(words[0].get("start", 0.0)) - 0.35)
    win_e = min(total_dur, float(words[-1].get("end", win_s + 0.5)) + 0.35)
    a0 = int(round(win_s * sr))
    a1 = int(round(win_e * sr))
    hop = max(1, int(sr * 0.0025))   # 2.5 ms step
    win = max(hop, int(sr * 0.010))  # 10 ms RMS window
    if a1 - a0 < win + hop * 4:
        return words

    seg = audio_16k[a0:a1]
    n_frames = (len(seg) - win) // hop + 1
    if n_frames < 8:
        return words

    idx = np.arange(n_frames)[:, None] * hop + np.arange(win)[None, :]
    frames = seg[idx]
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    rms_db = 20.0 * np.log10(rms + 1e-9)

    diff_frames = np.diff(frames, axis=1)
    hf_rms = np.sqrt(np.mean(diff_frames * diff_frames, axis=1) + 1e-12)
    hf_db = 20.0 * np.log10(hf_rms + 1e-9)

    active_ref = rms_db[rms_db > -55.0]
    speech_p85 = float(np.percentile(active_ref, 85)) if len(active_ref) > 10 else -20.0
    hf_ref = hf_db[rms_db > -55.0]
    hf_p85 = float(np.percentile(hf_ref, 85)) if len(hf_ref) > 10 else -24.0

    quiet_mask = rms_db < (speech_p85 - 15.0)
    if np.count_nonzero(quiet_mask) >= 10:
        noise_floor = max(-82.0, min(-48.0, float(np.percentile(rms_db[quiet_mask], 20))))
        hf_floor = max(-84.0, min(-50.0, float(np.percentile(hf_db[quiet_mask], 20))))
    else:
        noise_floor = -68.0
        hf_floor = -70.0

    sil_rms_thr = max(-60.0, min(-44.0, max(noise_floor + 12.0, speech_p85 - 30.0)))
    sil_hf_thr = max(-62.0, min(-46.0, max(hf_floor + 12.0, hf_p85 - 30.0)))
    is_active = (rms_db >= sil_rms_thr) | (hf_db >= sil_hf_thr)

    dt = hop / float(sr)
    half_win = 0.5 * (win / float(sr))

    def _t2f(t: float) -> int:
        return max(0, min(n_frames - 1, int(round((t - win_s - half_win) / dt))))

    def _f2t(f: int) -> float:
        return win_s + f * dt + half_win

    n_words = len(words)
    orig_bounds = [(float(w.get("start", 0.0)), float(w.get("end", 0.0))) for w in words]

    for i, w in enumerate(words):
        ws, we = orig_bounds[i]
        if we <= ws:
            continue

        prev_end = float(words[i - 1]["end"]) if i > 0 else max(0.0, ws - 0.25)
        next_start = orig_bounds[i + 1][0] if i + 1 < n_words else min(total_dur, we + 0.25)
        gap_before = ws - prev_end
        gap_after = next_start - we

        # 1. Leading edge: ONLY if this word genuinely borders a pause (>= 120ms)
        if gap_before >= 0.12:
            f_s = _t2f(ws)
            if is_active[f_s]:
                # CTC landed slightly LATE inside speech (e.g. 'isn't' onset): walk backwards
                # to the true silence floor (3 consecutive silent frames = 7.5ms).
                min_t = max(prev_end + 0.025, ws - 0.12)
                f_min = _t2f(min_t)
                sil_run = 0
                found_onset_f = None
                for k in range(f_s - 1, f_min - 1, -1):
                    if not is_active[k]:
                        sil_run += 1
                        if sil_run >= 3:
                            found_onset_f = k + 3
                            break
                    else:
                        sil_run = 0
                if found_onset_f is not None:
                    new_s = max(prev_end + 0.015, _f2t(found_onset_f) - 0.018)
                    if new_s < ws:
                        ws = new_s
            elif (we - ws) >= 0.16:
                # CTC landed EARLY inside >= 45ms of dead silence: trim gently forward
                # while keeping a generous 25ms cushion before onset so quiet plosives stay safe.
                max_t = min(we - 0.06, ws + 0.12)
                f_max = _t2f(max_t)
                act_run = 0
                found_onset_f = None
                for k in range(f_s, f_max + 1):
                    if is_active[k]:
                        act_run += 1
                        if act_run >= 3:
                            found_onset_f = k - 2
                            break
                    else:
                        act_run = 0
                if found_onset_f is not None:
                    onset_t = _f2t(found_onset_f)
                    if onset_t - ws >= 0.045:
                        new_s = min(we - 0.05, onset_t - 0.025)
                        if new_s > ws:
                            ws = new_s

        # 2. Trailing edge: ONLY if this word genuinely borders a pause (>= 120ms)
        if gap_after >= 0.12:
            f_e = _t2f(we)
            if is_active[f_e]:
                # CTC ended slightly EARLY while trailing sound still decays: walk forwards
                # to the true silence floor (3 consecutive silent frames = 7.5ms).
                max_t = min(next_start - 0.025, we + 0.12)
                f_max = _t2f(max_t)
                sil_run = 0
                found_sil_f = None
                for k in range(f_e + 1, f_max + 1):
                    if not is_active[k]:
                        sil_run += 1
                        if sil_run >= 3:
                            found_sil_f = k - 2
                            break
                    else:
                        sil_run = 0
                if found_sil_f is not None:
                    new_e = min(next_start - 0.015, _f2t(found_sil_f) + 0.012)
                    if new_e > we:
                        we = new_e

        w["start"] = round(max(0.0, ws), 4)
        w["end"] = round(min(total_dur, max(w["start"] + 0.03, we)), 4)

    return words


class Wav2Vec2OnnxAligner:
    """
    Preloaded, reusable pure-ONNX wav2vec2 CTC forced aligner.
    Designed to stay resident in RAM across an entire transcription session and
    align each chunk on CPU concurrently while GPU Whisper processes the next chunk.
    Includes per-word drift & stretch armor with localized DSP rescue.
    """

    def __init__(self, lang: Optional[str], onnx_dirs: List[str], preroll_s: float = 0.025):
        import json

        self.lang_key = "pl" if str(lang or "").lower().startswith("pl") else "en"
        self.preroll_s = float(preroll_s)
        self.available = False
        self.sess = None
        self.vocab: Dict[str, int] = {}
        self.blank_id = 0
        self.delim_tok = "|"
        self.delim_id: Optional[int] = None
        self.do_normalize = True
        self.is_upper_vocab = False

        model_path = None
        meta_path = None
        for d in onnx_dirs:
            mp = os.path.join(d, f"wav2vec2_{self.lang_key}_int8.onnx")
            jp = os.path.join(d, f"wav2vec2_{self.lang_key}_meta.json")
            if os.path.isfile(mp) and os.path.isfile(jp):
                model_path = mp
                meta_path = jp
                break

        if not model_path or not meta_path:
            return

        try:
            import onnxruntime as ort
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            self.vocab = meta["vocab"]
            self.blank_id = int(meta.get("pad_token_id", 0))
            self.delim_tok = meta.get("word_delimiter_token", "|")
            self.delim_id = self.vocab.get(self.delim_tok)
            self.do_normalize = bool(meta.get("do_normalize", True))
            self.is_upper_vocab = any(k.isupper() for k in self.vocab.keys() if len(k) == 1 and k.isalpha())

            sess_opts = ort.SessionOptions()
            # Keep 1-2 CPU threads free for GPU feeder & UI IPC while saturating remaining cores
            cpu_cnt = os.cpu_count() or 4
            sess_opts.intra_op_num_threads = max(1, min(6, cpu_cnt - 1))
            sess_opts.inter_op_num_threads = 1
            providers = ["CPUExecutionProvider"]
            self.sess = ort.InferenceSession(model_path, sess_options=sess_opts, providers=providers)
            self.available = True
        except Exception:
            self.available = False
            self.sess = None

    def align_words(
        self,
        words: List[Dict[str, Any]],
        audio_16k: np.ndarray,
        sr: int = 16000,
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """
        Aligns a list of words (either one streaming chunk or a whole file) using tight
        utterance chunking (<= 12s, split at >= 0.28s pauses) + per-word stretch/drift armor.
        """
        if not words or audio_16k is None or len(audio_16k) < sr // 10:
            return words, self.available
        if not self.available or self.sess is None:
            return snap_words_dsp(words, audio_16k, sr=sr), False

        total_dur = len(audio_16k) / float(sr)
        out = [dict(w) for w in words]
        raw_orig = [(float(w.get("start", 0.0)), float(w.get("end", 0.0))) for w in out]

        # Armor 1: Tight utterance grouping (split at any pause >= 0.28s or max 12s window)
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
            if (cur_s - prev_e >= 0.28 and (prev_e - grp_s) >= 1.2) or (cur_e - grp_s >= 12.0):
                groups.append(cur_grp)
                cur_grp = [idx]
            else:
                cur_grp.append(idx)
        if cur_grp:
            groups.append(cur_grp)

        for grp in groups:
            g_start = max(0.0, float(out[grp[0]].get("start", 0.0)) - 0.30)
            g_end = min(total_dur, float(out[grp[-1]].get("end", g_start + 0.5)) + 0.30)
            if g_end - g_start < 0.08:
                continue

            s0 = int(round(g_start * sr))
            s1 = int(round(g_end * sr))
            chunk = audio_16k[s0:s1].astype(np.float32, copy=False)
            if len(chunk) < 400:
                continue

            if self.do_normalize:
                mean = float(np.mean(chunk))
                var = float(np.var(chunk))
                chunk = (chunk - mean) / float(np.sqrt(var + 1e-7))

            logits = self.sess.run(None, {"input_values": chunk[None, :]})[0][0]
            max_l = np.max(logits, axis=-1, keepdims=True)
            lse = max_l + np.log(np.sum(np.exp(logits - max_l), axis=-1, keepdims=True) + 1e-12)
            log_probs = (logits - lse).astype(np.float32)
            T = log_probs.shape[0]
            if T < 2:
                continue
            frame_dur = (len(chunk) / float(sr)) / float(T)

            token_ids: List[int] = []
            word_tok_ranges: List[Tuple[int, int, int, int]] = []  # (w_idx, ts, te, n_chars)

            for w_idx in grp:
                raw_txt = str(out[w_idx].get("word", "")).strip()
                expanded = _expand_digits_for_ctc(raw_txt, self.lang_key)
                norm_txt = expanded.upper() if self.is_upper_vocab else expanded.lower()
                w_toks: List[int] = []
                for ch in norm_txt:
                    if ch in self.vocab and self.vocab[ch] != self.blank_id and ch != self.delim_tok:
                        w_toks.append(self.vocab[ch])
                    elif ch.isspace() and self.delim_id is not None and w_toks and w_toks[-1] != self.delim_id:
                        w_toks.append(self.delim_id)
                while w_toks and self.delim_id is not None and w_toks[-1] == self.delim_id:
                    w_toks.pop()

                if w_toks:
                    if token_ids and self.delim_id is not None:
                        token_ids.append(self.delim_id)
                    ts = len(token_ids)
                    token_ids.extend(w_toks)
                    te = len(token_ids)
                    n_chars = sum(1 for t in w_toks if t != self.delim_id)
                    word_tok_ranges.append((w_idx, ts, te, max(1, n_chars)))

            if not token_ids or T < len(token_ids):
                continue

            # Pre-check: impossible speaking density (> 25 chars/sec) means Whisper text
            # does not fit this audio window - keep Whisper timestamps safely with +133ms comp!
            if len(token_ids) > int(0.50 * T):
                for w_idx in grp:
                    orig_s, orig_e = raw_orig[w_idx]
                    comp_s = min(total_dur - 0.03, max(0.0, orig_s + 0.133))
                    comp_e = min(total_dur, max(comp_s + 0.04, orig_e + 0.08))
                    out[w_idx]["start"] = round(comp_s, 4)
                    out[w_idx]["end"] = round(comp_e, 4)
                    out[w_idx]["_ctc_aligned"] = "whisper_fallback"
                continue

            spans = _ctc_viterbi_align(log_probs, token_ids, self.blank_id)
            if not spans:
                continue

            proposed: List[Tuple[int, float, float, Any, bool]] = []
            bad_in_window = 0

            for w_idx, ts, te, n_chars in word_tok_ranges:
                valid = [sp for sp in spans[ts:te] if sp[0] >= 0]
                if not valid:
                    bad_in_window += 1
                    continue
                sf = valid[0][0]
                ef = valid[-1][1]
                avg_prob = float(np.mean([sp[2] for sp in valid]))
                ctc_s = g_start + sf * frame_dur
                ctc_e = g_start + ef * frame_dur
                ctc_dur = max(0.0, ctc_e - ctc_s)

                orig_s, orig_e = raw_orig[w_idx]

                # Per-word stretch, squash & drift sanity check.
                # Trust confident wav2vec2 (avg_prob >= 0.12) even if Whisper drifted > 1s,
                # because Whisper itself often emits wild timestamps on pauses/retakes.
                max_ok_dur = max(1.15, 0.14 * n_chars + 0.45)
                is_stretched = ctc_dur > max_ok_dur
                is_wild_drift = (abs(ctc_s - orig_s) > 1.35 and avg_prob < 0.12)
                is_squashed = (ctc_dur <= 0.030 and n_chars >= 3)
                is_very_low_conf = (avg_prob < 0.10 and n_chars >= 3)

                if is_stretched or is_wild_drift or is_squashed or is_very_low_conf:
                    bad_in_window += 1
                    resc_s, resc_e = _rescue_stretched_word_dsp(
                        ctc_s, ctc_e, orig_s, orig_e, audio_16k, sr=sr, preroll_s=self.preroll_s
                    )
                    proposed.append((w_idx, resc_s, resc_e, "dsp_rescued", True))
                else:
                    new_s = max(0.0, ctc_s - self.preroll_s)
                    new_e = min(total_dur, max(new_s + 0.03, ctc_e + 0.015))
                    proposed.append((w_idx, round(new_s, 4), round(new_e, 4), True, False))

            # Window-Level Abort Guard: if >= 25% of words (or >= 3 words) failed alignment
            # in this window, DO NOT corrupt the window! Keep original Whisper timestamps
            # (with +0.133s Whisper-bias compensation so they align smoothly at 0ms offset).
            n_tok_words = max(1, len(word_tok_ranges))
            if (bad_in_window >= 3) or (n_tok_words >= 4 and (bad_in_window / float(n_tok_words)) >= 0.25):
                for w_idx in grp:
                    orig_s, orig_e = raw_orig[w_idx]
                    comp_s = min(total_dur - 0.03, max(0.0, orig_s + 0.133))
                    comp_e = min(total_dur, max(comp_s + 0.04, orig_e + 0.08))
                    out[w_idx]["start"] = round(comp_s, 4)
                    out[w_idx]["end"] = round(comp_e, 4)
                    out[w_idx]["_ctc_aligned"] = "whisper_fallback"
            else:
                for w_idx, ns, ne, tag, _ in proposed:
                    out[w_idx]["start"] = ns
                    out[w_idx]["end"] = ne
                    out[w_idx]["_ctc_aligned"] = tag

        # Armor 2.5: Adaptive Waveform Zero-Energy Edge Walker (pause-bordering words ONLY).
        # Gently walks clipped CTC starts backwards (e.g. "isn't" onset) and clipped ends
        # forwards to the chunk's local adaptive silence floor without touching continuous
        # mid-sentence words, working identically in quiet studio and noisy room mics.
        out = _refine_pause_border_edges_waveform(out, audio_16k, sr=sr)

        # Armor 3: Strict monotonic non-overlap enforcement across all words
        for i in range(1, len(out)):
            prev_s = float(out[i - 1]["start"])
            prev_e = float(out[i - 1]["end"])
            cur_s = float(out[i]["start"])
            if cur_s < prev_e:
                if prev_s + 0.025 <= cur_s:
                    out[i - 1]["end"] = round(cur_s, 4)
                else:
                    mid = round(0.5 * (prev_e + cur_s), 4)
                    out[i - 1]["end"] = max(round(prev_s + 0.02, 4), mid)
                    out[i]["start"] = max(out[i - 1]["end"], cur_s)
            if float(out[i]["end"]) <= float(out[i]["start"]):
                out[i]["end"] = round(float(out[i]["start"]) + 0.03, 4)

        return out, True


def align_words_wav2vec2_onnx(
    words: List[Dict[str, Any]],
    audio_16k: np.ndarray,
    lang: Optional[str],
    onnx_dirs: List[str],
    sr: int = 16000,
    preroll_s: float = 0.025,
) -> Tuple[List[Dict[str, Any]], bool]:
    """One-shot convenience wrapper around Wav2Vec2OnnxAligner."""
    aligner = Wav2Vec2OnnxAligner(lang=lang, onnx_dirs=onnx_dirs, preroll_s=preroll_s)
    return aligner.align_words(words, audio_16k, sr=sr)


# =============================================================================
# 8. SUBPROCESS RUNNER SCRIPT GENERATOR (ARMORED + ASYNC PER-CHUNK STREAMING)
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
    - Silero VAD builds smart 12-20s chunks AND keeps the exact speech interval map.
    - Per-chunk VAD Coverage Guard automatically recovers any >= 1.25s speech region
      skipped by Whisper (timestamp jumps or loop collapses).
    - Preloaded Wav2Vec2OnnxAligner runs asynchronously on CPU in a dedicated worker
      thread while GPU Whisper processes the next chunk, streaming ALREADY-ALIGNED
      0ms-precision chunks live to the BadWords UI with near-zero extra wait!
    """
    return f"""# -*- coding: utf-8 -*-
import sys, os, json, time
from concurrent.futures import ThreadPoolExecutor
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

def _build_silero_chunks(audio_16k, sr=16000, min_dur=8.0, max_dur=22.0):
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    total_s = len(audio_16k) / float(sr)
    vad_opts = VadOptions(
        threshold=0.25,
        min_speech_duration_ms=120,
        min_silence_duration_ms=250,
        speech_pad_ms=200,
    )
    ts = get_speech_timestamps(audio_16k, vad_options=vad_opts, sampling_rate=sr)
    if not ts:
        return [(0.0, total_s, 0.0, total_s)], [(0.0, total_s)]

    islands = [(seg["start"] / float(sr), seg["end"] / float(sr)) for seg in ts]
    if total_s <= max_dur:
        return [(0.0, total_s, 0.0, total_s)], islands

    # Cluster into 8-22s groups split cleanly at the largest natural silence pause
    # (same clean non-overlapping philosophy as OG BadWords -> ZERO seam duplicates!)
    clusters = []
    i = 0
    while i < len(islands):
        c_start = islands[i][0]
        j = i
        candidates = []
        while j < len(islands) and (islands[j][1] - c_start) <= max_dur:
            candidates.append(j)
            j += 1
        if not candidates:
            candidates = [i]

        if candidates[-1] == len(islands) - 1:
            best_j = candidates[-1]
        else:
            optimal = [
                k for k in candidates
                if (islands[k][1] - c_start) >= min_dur and (islands[k + 1][0] - islands[k][1]) >= 0.45
            ]
            safe = [k for k in candidates if (islands[k + 1][0] - islands[k][1]) >= 0.30]
            pool = optimal or safe or candidates
            best_j = max(pool, key=lambda k: islands[k + 1][0] - islands[k][1])

        c_end = islands[best_j][1]
        clusters.append((c_start, c_end))
        i = best_j + 1

    # Merge tiny < 4.0s orphan clusters (e.g. a 1.2s isolated stumble like 'The conq...')
    # into their nearest neighbor so Whisper always has sentence context and avoids
    # phantom 'Thank you.' hallucinations!
    merged_clusters = []
    for cs, ce in clusters:
        if merged_clusters and (ce - cs) < 4.0 and (ce - merged_clusters[-1][0]) <= 26.5:
            merged_clusters[-1] = (merged_clusters[-1][0], ce)
        elif merged_clusters and (merged_clusters[-1][1] - merged_clusters[-1][0]) < 4.0 and (ce - merged_clusters[-1][0]) <= 26.5:
            merged_clusters[-1] = (merged_clusters[-1][0], ce)
        else:
            merged_clusters.append((cs, ce))
    clusters = merged_clusters

    # Non-overlapping slices bounded strictly by midpoints of inter-cluster silence pauses
    out = []
    for idx, (cs, ce) in enumerate(clusters):
        prev_ce = clusters[idx - 1][1] if idx > 0 else 0.0
        next_cs = clusters[idx + 1][0] if idx + 1 < len(clusters) else total_s
        mid_left = 0.0 if idx == 0 else 0.5 * (prev_ce + cs)
        mid_right = total_s if idx + 1 == len(clusters) else 0.5 * (ce + next_cs)
        # Keep tiny clean silence margin (<= 0.20s) WITHOUT ever crossing into adjacent cluster speech!
        pad_s = max(mid_left, cs - 0.20) if idx > 0 else max(0.0, cs - 0.25)
        pad_e = min(mid_right, ce + 0.20) if idx + 1 < len(clusters) else min(total_s, ce + 0.25)
        out.append((pad_s, pad_e, mid_left, mid_right))
    return out, islands


def _run_whisper_slice(model, audio_array, s_t, e_t, keep_s, keep_e, is_last, lang_arg, prompt_str, hotwords_str, allow_temp_fallback=False):
    s_idx = max(0, int(round(s_t * 16000)))
    e_idx = min(len(audio_array), int(round(e_t * 16000)))
    chunk_audio = audio_array[s_idx:e_idx]
    if len(chunk_audio) < 400:
        return [], lang_arg
    # Deterministic beam=1 + temp=0.0 preserves stutters/retakes (like 'file. And it...'),
    # eliminates random sampling drift across runs, prevents 'Thanks for watching!' outro
    # hallucinations, and runs ~2x faster than beam=3!
    tx_kwargs = dict(
        beam_size=1,
        patience=1.0,
        language=lang_arg,
        initial_prompt=prompt_str or None,
        condition_on_previous_text=False,
        vad_filter=False,
        temperature=(0.0, 0.2) if allow_temp_fallback else 0.0,
        no_speech_threshold=0.70,
        log_prob_threshold=-0.85,
        compression_ratio_threshold=2.6,
        no_repeat_ngram_size=0,
        word_timestamps=True,
    )
    if hotwords_str:
        tx_kwargs["hotwords"] = hotwords_str

    segments_gen, info = model.transcribe(chunk_audio, **tx_kwargs)
    det_lang = getattr(info, "language", None) or lang_arg
    words_out = []
    for seg in segments_gen:
        if not seg.words:
            continue
        seg_kept = []
        for w in seg.words:
            ws = float(w.start) + s_t
            we = float(w.end) + s_t
            mid = 0.5 * (ws + we)
            if (keep_s <= mid < keep_e) or (is_last and mid >= keep_s):
                seg_kept.append({{
                    "word": w.word,
                    "start": round(ws, 4),
                    "end": round(we, 4),
                    "probability": float(getattr(w, "probability", 1.0)),
                }})
        seg_kept = filter_phantom_and_unintelligible_segment(seg_kept)
        if seg_kept:
            words_out.extend(seg_kept)
    return words_out, det_lang


try:
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    from engine.experimental_asr import (
        snap_words_dsp,
        Wav2Vec2OnnxAligner,
        find_uncovered_vad_gaps,
        detect_hallucination_loop_spans,
        filter_phantom_and_unintelligible_segment,
        dedup_phantom_echo_words,
    )

    engine_id = {repr(engine_id)}
    model_size = {repr(model_size)}
    target_device = {repr(fw_device)}
    target_compute = {repr(compute_type)}
    lang_arg = {repr(lang) if lang and str(lang).lower() != 'auto' else 'None'}
    initial_prompt_str = {repr(initial_prompt_str)}
    hotwords_str = {repr(hotwords_str)}
    onnx_dirs = {repr(onnx_dirs)}

    t_start_all = time.perf_counter()
    print(f"[ExpLab:{{engine_id}}] Loading Faster-Whisper {{model_size}} on {{target_device}} ({{target_compute}})...", flush=True)
    model = WhisperModel(
        model_size,
        device=target_device,
        compute_type=target_compute,
        cpu_threads={model_cpu_threads},
        num_workers={worker_cnt},
        download_root={repr(safe_models_dir)},
    )

    # Preload wav2vec2 ONNX into RAM once (0 MB GPU VRAM) if language is already known
    preloaded_aligner = None
    if engine_id == "exp_wav2vec2_onnx" and lang_arg:
        t_al = time.perf_counter()
        preloaded_aligner = Wav2Vec2OnnxAligner(lang=lang_arg, onnx_dirs=onnx_dirs, preroll_s=0.025)
        print(f"[ExpLab] Preloaded wav2vec2 ONNX (lang={{lang_arg}}, ok={{preloaded_aligner.available}}) in {{time.perf_counter()-t_al:.2f}}s", flush=True)

    print("[ExpLab] Decoding raw 16kHz audio and running Silero VAD...", flush=True)
    audio_array = decode_audio({repr(safe_audio_path)}, sampling_rate=16000)
    chunks, vad_intervals = _build_silero_chunks(audio_array, sr=16000, min_dur=8.0, max_dur=22.0)
    total_chunks = len(chunks)
    total_dur = max(0.1, len(audio_array) / 16000.0)
    print(f"[ExpLab] Silero VAD built {{total_chunks}} smart chunk(s) & {{len(vad_intervals)}} speech island(s) over {{total_dur:.2f}}s.", flush=True)

    detected_lang = lang_arg or "en"
    align_state = {{
        "aligner": preloaded_aligner,
        "used_onnx": bool(preloaded_aligner and preloaded_aligner.available),
        "last_word_end": 0.0,
        "all_words": [],
        "stream_seq": 0,
    }}

    def _align_and_emit_chunk(c_idx, chunk_words, det_lang_for_chunk, keep_e_for_pct):
        if not chunk_words:
            return
        words_proc = sorted(chunk_words, key=lambda x: (x["start"], x["end"]))

        if engine_id == "exp_dsp_snap":
            words_proc = snap_words_dsp(words_proc, audio_array, sr=16000)
        elif engine_id == "exp_wav2vec2_onnx":
            if align_state["aligner"] is None:
                align_state["aligner"] = Wav2Vec2OnnxAligner(lang=det_lang_for_chunk, onnx_dirs=onnx_dirs, preroll_s=0.025)
            words_proc, used_onnx = align_state["aligner"].align_words(words_proc, audio_array, sr=16000)
            if used_onnx:
                align_state["used_onnx"] = True

        # Merge Whisper segment-boundary phantom echoes (e.g. single spoken 'copy' split into 'copy.' + 'Copy.')
        words_proc = dedup_phantom_echo_words(words_proc)

        # Cross-chunk monotonic boundary guard
        prev_end = align_state["last_word_end"]
        for w in words_proc:
            if w["start"] < prev_end:
                w["start"] = round(prev_end, 4)
            if w["end"] <= w["start"]:
                w["end"] = round(w["start"] + 0.03, 4)
            prev_end = w["end"]
        if words_proc:
            align_state["last_word_end"] = prev_end
            align_state["all_words"].extend(words_proc)

            pct = min(98, int((min(total_dur, keep_e_for_pct) / total_dur) * 98))
            print(f"CHUNK_PROGRESS: {{pct}}", flush=True)
            seg_obj = {{
                "start": words_proc[0]["start"],
                "end": words_proc[-1]["end"],
                "text": "".join(x["word"] for x in words_proc),
                "words": words_proc,
            }}
            chunk_payload = {{
                "idx": align_state["stream_seq"],
                "total": total_chunks,
                "start": seg_obj["start"],
                "end": seg_obj["end"],
                "segments": [seg_obj],
                "percent": pct,
            }}
            align_state["stream_seq"] += 1
            print(f"CHUNK_STREAM: {{json.dumps(chunk_payload)}}", flush=True)

    # Single ordered background thread for CPU ONNX/DSP alignment so GPU never waits!
    recovered_gaps_total = 0
    with ThreadPoolExecutor(max_workers=1) as align_pool:
        pending_futures = []

        for c_idx, (pad_s, pad_e, keep_s, keep_e) in enumerate(chunks):
            is_last = (c_idx == total_chunks - 1)
            print(f"[ExpLab] Chunk {{c_idx+1}}/{{total_chunks}}: {{pad_s:.2f}}s-{{pad_e:.2f}}s (keep {{keep_s:.2f}}s-{{keep_e:.2f}}s)", flush=True)

            chunk_words, det_l = _run_whisper_slice(
                model, audio_array, pad_s, pad_e, keep_s, keep_e, is_last,
                lang_arg, initial_prompt_str, hotwords_str
            )
            if c_idx == 0 and det_l:
                detected_lang = det_l

            # 1. UNCONDITIONALLY strip Whisper hallucination loops (e.g. 'TAB, x74') BEFORE
            #    wav2vec2 alignment! Never let a loop crush real words in an aligner window.
            pre_loop_spans = detect_hallucination_loop_spans(chunk_words)
            if pre_loop_spans:
                loop_time_ranges = []
                bad_idxs = set()
                for la, lb in pre_loop_spans:
                    for k in range(la, lb):
                        bad_idxs.add(k)
                    loop_time_ranges.append((
                        float(chunk_words[la]["start"]),
                        float(chunk_words[lb - 1]["end"]),
                    ))
                print(f"[ExpLab:LoopGuard] Stripped {{len(bad_idxs)}} looped hallucination token(s) in chunk {{c_idx+1}}: {{loop_time_ranges}}", flush=True)
                chunk_words = [w for idx_w, w in enumerate(chunk_words) if idx_w not in bad_idxs]

                # Attempt one clean deterministic recovery WITHOUT hotwords/stutter prompt on the stripped span.
                # If recovery still loops or fails, leave it empty so BadWords shows honest '(...)' inaudible!
                for ls, le in loop_time_ranges:
                    if (le - ls) >= 1.2:
                        rec_pad_s = max(keep_s, ls - 0.25)
                        rec_pad_e = min(keep_e, le + 0.25)
                        rec_w, _ = _run_whisper_slice(
                            model, audio_array, rec_pad_s, rec_pad_e, ls - 0.10, le + 0.10, False,
                            detected_lang, "", "", allow_temp_fallback=False
                        )
                        if rec_w and not detect_hallucination_loop_spans(rec_w):
                            chunk_words.extend(rec_w)
                            chunk_words.sort(key=lambda x: (x["start"], x["end"]))
                            recovered_gaps_total += 1
                            print(f"[ExpLab:LoopGuard] Cleanly recovered {{len(rec_w)}} word(s) after loop strip!", flush=True)

            # 2. Per-Chunk Self-Healing VAD Coverage Guard:
            # Automatically recovers genuine >= 2.0s audible speech drops
            # (strictly > -42dB & >= 2.0s so short breaths/pauses never trigger false hallucinations!)
            uncovered_gaps, loop_spans = find_uncovered_vad_gaps(
                chunk_words, vad_intervals, keep_s, keep_e, audio_array, sr=16000, min_gap_s=2.0
            )
            if uncovered_gaps:
                # If Whisper skipped > 70% of the chunk's speech, its few remaining words are
                # often time-shifted outro hallucinations - discard them and recover full VAD span.
                chunk_vad_dur = sum(max(0.0, min(keep_e, ve) - max(keep_s, vs)) for vs, ve in vad_intervals)
                uncov_dur = sum(ge - gs for gs, ge in uncovered_gaps)
                if chunk_vad_dur >= 4.0 and uncov_dur >= 0.70 * chunk_vad_dur:
                    chunk_words = []
                    uncovered_gaps, loop_spans = find_uncovered_vad_gaps(
                        [], vad_intervals, keep_s, keep_e, audio_array, sr=16000, min_gap_s=2.0
                    )

                for gs, ge in uncovered_gaps:
                    rec_pad_s = max(keep_s, gs - 0.15)
                    rec_pad_e = min(keep_e, ge + 0.15)
                    print(f"[ExpLab:VADGuard] Recovering skipped speech {{gs:.2f}}s-{{ge:.2f}}s ({{ge-gs:.2f}}s)...", flush=True)
                    rec_words, _ = _run_whisper_slice(
                        model, audio_array, rec_pad_s, rec_pad_e, gs - 0.05, ge + 0.05, False,
                        detected_lang, initial_prompt_str, hotwords_str, allow_temp_fallback=False
                    )
                    rec_loops = detect_hallucination_loop_spans(rec_words)
                    rec_cov = sum(max(0.0, float(w["end"]) - float(w["start"])) for w in rec_words) if not rec_loops else 0.0
                    if not rec_words or rec_loops or rec_cov < 0.25 * (ge - gs):
                        print(f"[ExpLab:VADGuard] Retrying {{gs:.2f}}s-{{ge:.2f}}s without stuttering prompt/hotwords...", flush=True)
                        rec_words_fb, _ = _run_whisper_slice(
                            model, audio_array, rec_pad_s, rec_pad_e, gs - 0.05, ge + 0.05, False,
                            detected_lang, "", "", allow_temp_fallback=False
                        )
                        if rec_words_fb and not detect_hallucination_loop_spans(rec_words_fb):
                            rec_words = rec_words_fb
                        else:
                            rec_words = []
                    if rec_words:
                        chunk_words = [
                            w for w in chunk_words
                            if not (gs <= 0.5 * (float(w["start"]) + float(w["end"])) <= ge)
                        ]
                        chunk_words.extend(rec_words)
                        recovered_gaps_total += 1
                        print(f"[ExpLab:VADGuard] Recovered {{len(rec_words)}} word(s) in {{gs:.2f}}s-{{ge:.2f}}s!", flush=True)

            # Submit chunk immediately to background CPU ONNX/DSP aligner while GPU starts next chunk!
            pending_futures.append(
                align_pool.submit(_align_and_emit_chunk, c_idx, chunk_words, detected_lang, keep_e)
            )

        # Wait only for the tail alignment future(s) to finish
        for fut in pending_futures:
            fut.result()

    all_words = align_state["all_words"]
    if engine_id == "exp_dsp_snap":
        align_note = "dsp_2.5ms"
    elif engine_id == "exp_wav2vec2_onnx":
        align_note = "wav2vec2_onnx_int8" if align_state["used_onnx"] else "dsp_fallback"
    else:
        align_note = "whisper_dtw"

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
        "exp_vad_recovered_gaps": recovered_gaps_total,
    }}
    with open({repr(safe_json_path)}, "w", encoding="utf-8") as f:
        json.dump(final_data, f)
    print(f"[ExpLab] Finished {{engine_id}} ({{align_note}}, recovered_gaps={{recovered_gaps_total}}) in {{time.perf_counter()-t_start_all:.2f}}s.", flush=True)
    print("CHUNK_PROGRESS: 100", flush=True)
    print("Transcription Done.", flush=True)

except Exception as e:
    print(f"FW_ERROR: {{e}}", flush=True)
    import traceback
    traceback.print_exc()
    sys.exit(1)
"""
