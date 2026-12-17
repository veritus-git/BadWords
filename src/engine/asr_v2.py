#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: asr_v2.py
ROLE: Core Engine (Production ASR v2 Pipeline)
DESCRIPTION:
Unified production ASR v2 speech recognition and alignment pipeline:
  - Raw 16kHz audio decoding (FFmpeg + pure-Python wave fallback)
  - Pure-ONNX Silero VAD zero-overlap smart chunking (8-22s) with NumPy energy fallback
  - Deterministic greedy decoding across 4 backends (NVIDIA CUDA faster-whisper,
    AMD/Intel Vulkan whisper.cpp, CPU whisper.cpp/faster-whisper, Apple Silicon MLX)
  - Multi-layer hallucination & drop armor: LoopGuard, adaptive VADGuard,
    multilingual phantom phrase filter, safe retake sanitizer, phantom echo dedup
  - Hybrid ONNX CTC Forced Aligner:
      * English -> onnx-community/wav2vec2-base-960h-ONNX (95.2 MB, MIT)
      * Other languages (on demand) -> onnx-community/mms-300m-1130-forced-aligner-ONNX (317.3 MB)
      * Offline graceful degradation -> +133ms Whisper bias compensation
  - Acoustic-pause CTC window splitting, Internal-Silence Valley Guard (>= 180ms),
    and Adaptive Waveform Zero-Energy Edge Walker for pause-bordering words.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.request
import wave
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from engine.wcpp_backend import normalize_language_code

try:
    from config.settings_defaults import select_recommended_whisper_model
except Exception:
    def select_recommended_whisper_model(
        backend: str, total_ram_gb: float = 16.0, is_legacy_igpu: bool = False
    ) -> str:
        return "large-v3"


# =============================================================================
# 1. CLEAN PER-LANGUAGE VERBATIM PROMPTS & HOTWORDS V2
# =============================================================================

WHISPER_BIAS_OFFSET_S = 0.133

SILERO_VAD_URLS = (
    "https://raw.githubusercontent.com/SYSTRAN/faster-whisper/master/faster_whisper/assets/silero_vad_v6.onnx",
    "https://huggingface.co/Systran/faster-whisper-small/resolve/main/silero_vad_v6.onnx",
)

ALIGNER_SPECS: Dict[str, Dict[str, Any]] = {
    "en": {
        "repo_id": "onnx-community/wav2vec2-base-960h-ONNX",
        "dir_name": "wav2vec2-base-960h-ONNX",
        "is_mms_fa": False,
        "approx_bytes": 96_000_000,
        "required_files": (
            "config.json",
            "preprocessor_config.json",
            "vocab.json",
            "onnx/model_quantized.onnx",
        ),
    },
    "mms_fa": {
        "repo_id": "onnx-community/mms-300m-1130-forced-aligner-ONNX",
        "dir_name": "mms-300m-1130-forced-aligner-ONNX",
        "is_mms_fa": True,
        "approx_bytes": 320_000_000,
        "required_files": (
            "config.json",
            "preprocessor_config.json",
            "vocab.json",
            "onnx/model_quantized.onnx",
        ),
    },
}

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


def get_clean_verbatim_prompt(lang: Optional[str], user_custom_prompt: str, fallback_fn: Callable) -> str:
    """Returns per-language verbatim prompt (honors user custom prompt first)."""
    if user_custom_prompt and user_custom_prompt.strip():
        return user_custom_prompt.strip()
    return fallback_fn(lang, "")


def extract_hotwords_v2(text: str, max_chars: int = 480) -> str:
    """
    Extracts hard structural technical tokens (paths, filenames, shortcuts,
    alphanumeric model codes, IP/MAC addresses, CamelCase identifiers) FIRST,
    followed by acronyms (>= 4 chars) and same-line proper nouns.
    """
    if not text or not text.strip():
        return ""

    hard_tech: List[str] = []
    soft_names: List[str] = []

    hard_tech.extend(re.findall(r"(?<!\w)(?:/[a-zA-Z0-9_.-]+)+", text))
    hard_tech.extend(re.findall(
        r"\b[\w-]+\.(?:yaml|yml|txt|conf|exe|sh|json|xml|csv|log|py|js|cjs|cpp|h|com|org|net|io|pl|ogg|wav|mov|mp4|drt)\b",
        text,
    ))
    hard_tech.extend(re.findall(r"(?<![\w/])[a-zA-Z0-9_]+[-+*/#]+[a-zA-Z0-9_]*(?![\w/])", text))
    hard_tech.extend(re.findall(r"(?<!\w)/[0-9]{1,3}\b", text))
    hard_tech.extend(re.findall(
        r"\b(?:[A-Za-z]+[0-9]+[A-Za-z0-9._-]*|[0-9]+[A-Za-z]+[A-Za-z0-9._-]*)\b", text
    ))
    hard_tech.extend(re.findall(r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b", text))
    hard_tech.extend(re.findall(r"\b(?:[A-Fa-f0-9]{1,4}:){7}[A-Fa-f0-9]{1,4}\b", text))
    hard_tech.extend(re.findall(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}(?:[0-9A-Fa-f]{2})\b", text))
    hard_tech.extend(re.findall(r"\b[A-Za-z]*[a-z][A-Z][A-Za-z0-9]*\b", text))
    # Acronyms require >= 4 chars so short tokens (TAB/IP/OK) never trigger loops
    hard_tech.extend(re.findall(r"\b[A-Z]{4,}[0-9]*\b", text))

    # Multi-word capitalized phrases on the same line only (never cross newlines)
    for m in re.finditer(
        r"\b([A-Z][A-Za-z0-9]+(?:[ \t]+(?:[A-Z][A-Za-z0-9]*|[0-9]+[A-Za-z]*)){1,3})\b",
        text,
    ):
        phrase = m.group(1).strip()
        first_tok = phrase.split()[0]
        if first_tok not in _STOPWORDS_CAP:
            soft_names.append(phrase)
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
# 2. HALLUCINATION SANITIZER, ECHO DEDUP, LOOP GUARD & ADAPTIVE VAD GUARD
# =============================================================================

_PHANTOM_HALLUC_PHRASES = (
    # English
    "thank you",
    "thanks for watching",
    "thank you for watching",
    "thanks for listening",
    "please subscribe",
    "subtitles by",
    "captions by",
    "transcribed by",
    "amara.org",
    # Polish
    "zdjęcia i montaż",
    "zdjecia i montaz",
    "napisy stworzone",
    "napisy przygotował",
    "dziękuję za uwagę",
    "dziekuje za uwage",
    "dzięki za oglądanie",
    "dzieki za ogladanie",
    "zapraszam do subskrypcji",
    # German
    "vielen dank fürs zuschauen",
    "danke fürs zuschauen",
    "vielen dank für ihre aufmerksamkeit",
    "untertitel im auftrag",
    "untertitel von",
    # Spanish
    "gracias por ver",
    "gracias por escuchar",
    "subtítulos por",
    "subtitulos realizados",
    "suscríbete al canal",
    # French
    "merci d'avoir regardé",
    "merci de votre attention",
    "sous-titres réalisés",
    "sous-titrage",
    "abonnez-vous",
    # Italian
    "grazie per la visione",
    "grazie per l'ascolto",
    "sottotitoli creati",
    "iscriviti al canale",
    # Portuguese
    "obrigado por assistir",
    "obrigada por assistir",
    "legendas pela comunidade",
    "inscreva-se no canal",
    # Dutch
    "bedankt voor het kijken",
    "ondertitels ingediend",
    "abonneer je op",
    # Ukrainian
    "дякую за увагу",
    "дякую за перегляд",
    "субтитри зроблені",
    "підписуйтесь на канал",
    # Russian
    "спасибо за просмотр",
    "спасибо за внимание",
    "субтитры сделал",
    "субтитры подогнал",
    "подписывайтесь на канал",
    # Japanese / Korean / Chinese
    "ご視聴ありがとうございました",
    "ご視聴ありがとうございます",
    "チャンネル登録よろしく",
    "시청해주셔서 감사합니다",
    "구독과 좋아요",
    "感谢观看",
    "謝謝觀看",
    "请订阅",
    "請訂閱",
    "字幕由",
)


def filter_phantom_and_unintelligible_segment(seg_words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Drops Whisper segments that are low-confidence unintelligible guesses or classic
    outro/subtitle hallucinations across supported languages, letting BadWords render
    an honest '(...)' inaudible block instead of fake words.
    """
    if not seg_words:
        return []

    # Strip non-speech bracketed / parenthesized stage markers (e.g. [music], [applause], (music))
    _stage_re = re.compile(r"^[\[\(]\s*[^\]\)]+\s*[\]\)]$")
    cleaned = [w for w in seg_words if not _stage_re.match(str(w.get("word", "")).strip())]
    if not cleaned:
        return []
    seg_words = cleaned

    probs = [float(w.get("probability", 1.0)) for w in seg_words]
    avg_prob = sum(probs) / max(1, len(probs))
    min_prob = min(probs)

    if avg_prob < 0.35:
        return []
    if len(seg_words) <= 3 and avg_prob < 0.48:
        return []

    joined = " ".join(str(w.get("word", "")) for w in seg_words).lower()
    norm_seg = re.sub(r"[^\w\s']", " ", joined)
    norm_seg = re.sub(r"\s+", " ", norm_seg).strip()
    compact_seg = re.sub(r"\s+", "", norm_seg)
    has_phantom = any((p in norm_seg) or (p in joined) or (p in compact_seg) for p in _PHANTOM_HALLUC_PHRASES)
    if has_phantom:
        if len(seg_words) <= 8 or min_prob < 0.45 or avg_prob < 0.72:
            return []

    return seg_words


def dedup_phantom_echo_words(words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Merges Whisper segment-boundary phantom echoes where one spoken word was split
    across two adjacent segments with near-zero gap and uncertain probability.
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
    Finds robotic Whisper decoding loop ranges (start_idx, end_idx_exclusive) before
    CTC alignment. Genuine 2x-4x human retakes are NOT flagged.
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

            min_rapid = 5
            hard_rep = 8 if n == 1 else 6
            is_loop = False
            if repeats >= hard_rep:
                is_loop = True
            elif repeats >= min_rapid:
                span_s = max(
                    0.0,
                    float(raw_words[curr - 1].get("end", 0.0)) - float(raw_words[i].get("start", 0.0)),
                )
                avg_tok_s = span_s / max(1, repeats * n)
                # S2B (Doprecyzowanie 5a): multi-word 5x repeats collapse only when robotic
                # (avg_tok_s <= 0.45 s/token), preserving slow human 5x retakes with 1-2s pauses.
                if avg_tok_s <= (0.28 if n == 1 else 0.45):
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
    Collapses only rapid, robotic Whisper decoding loops into `[xN]` while never
    collapsing genuine 2x-4x human retakes spoken at normal cadence.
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
            hard_rep = 10 if n == 1 else 6

            should_collapse = False
            if repeats >= hard_rep:
                should_collapse = True
            elif repeats >= min_rapid_rep:
                span_s = max(
                    0.0,
                    float(words[curr_idx - 1].get("end", 0.0)) - float(words[i].get("start", 0.0)),
                )
                avg_tok_s = span_s / max(1, repeats * n)
                # S2B (Doprecyzowanie 5a): multi-word 5x repeats collapse only when robotic
                # (avg_tok_s <= 0.45 s/token), preserving slow human 5x retakes with 1-2s pauses.
                max_loop_tok_s = 0.24 if n == 1 else 0.45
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


def compute_speech_rms_p85(audio_16k: np.ndarray, sr: int = 16000) -> float:
    """Computes the 85th-percentile active speech RMS dB level across the recording."""
    if audio_16k is None or len(audio_16k) < sr // 10:
        return -20.0
    hop = max(1, int(sr * 0.020))  # 20ms frames for fast O(N) scan
    n_frames = len(audio_16k) // hop
    if n_frames < 5:
        rms = float(np.sqrt(np.mean(audio_16k * audio_16k) + 1e-12))
        return float(20.0 * np.log10(rms + 1e-9))
    frames = audio_16k[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    rms_db = 20.0 * np.log10(rms + 1e-9)
    active = rms_db[rms_db > -65.0]
    if len(active) < 8:
        return float(np.percentile(rms_db, 85))
    return float(np.percentile(active, 85))


def adaptive_vad_rms_threshold(speech_p85: float) -> float:
    """
    Adaptive speech energy threshold relative to recording speech level:
    max(-58.0, min(-38.0, speech_p85 - 22.0)).
    Protects quiet microphones (~ -45 dB) while ignoring room noise on loud mics.
    """
    return float(max(-58.0, min(-38.0, float(speech_p85) - 22.0)))


def find_uncovered_vad_gaps(
    chunk_words: List[Dict[str, Any]],
    vad_intervals: List[Tuple[float, float]],
    keep_s: float,
    keep_e: float,
    audio_16k: np.ndarray,
    sr: int = 16000,
    min_gap_s: float = 1.25,
    speech_p85_db: Optional[float] = None,
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """
    Compares transcribed words inside [keep_s, keep_e) against Silero VAD intervals
    to recover speech dropped by Whisper, gated by an adaptive RMS threshold relative
    to file speech level so quiet microphones are protected without breath false alarms.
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

    covered: List[Tuple[float, float]] = []
    for idx, w in enumerate(chunk_words):
        if idx in loop_idx_set:
            continue
        ws = float(w.get("start", 0.0))
        we = float(w.get("end", ws))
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

    raw_gaps.sort()
    merged_gaps: List[Tuple[float, float]] = []
    for gs, ge in raw_gaps:
        if not merged_gaps or gs > merged_gaps[-1][1] + 0.70:
            merged_gaps.append((gs, ge))
        else:
            merged_gaps[-1] = (merged_gaps[-1][0], max(merged_gaps[-1][1], ge))

    if speech_p85_db is None:
        c0 = max(0, int(round(keep_s * sr)))
        c1 = min(len(audio_16k), int(round(keep_e * sr)))
        speech_p85_db = compute_speech_rms_p85(audio_16k[c0:c1] if c1 > c0 else audio_16k, sr=sr)
    rms_thr_db = adaptive_vad_rms_threshold(speech_p85_db)

    valid_gaps: List[Tuple[float, float]] = []
    for gs, ge in merged_gaps:
        if (ge - gs) < min_gap_s:
            continue
        a0 = max(0, int(round(gs * sr)))
        a1 = min(len(audio_16k), int(round(ge * sr)))
        if a1 <= a0 + 160:
            continue
        seg = audio_16k[a0:a1]
        # Evaluate 20ms frame 85th-percentile RMS so silence margins around a quiet word
        # do not drag the whole window average below threshold.
        hop = max(1, int(sr * 0.020))
        nf = len(seg) // hop
        if nf >= 4:
            fr = seg[: nf * hop].reshape(nf, hop)
            fr_rms = np.sqrt(np.mean(fr * fr, axis=1) + 1e-12)
            seg_speech_db = float(np.percentile(20.0 * np.log10(fr_rms + 1e-9), 85))
        else:
            seg_speech_db = 20.0 * float(np.log10(float(np.sqrt(np.mean(seg * seg) + 1e-12)) + 1e-9))

        if seg_speech_db > rms_thr_db:
            valid_gaps.append((gs, ge))

    return valid_gaps, loop_time_spans


# =============================================================================
# 3. AUDIO DECODING & PURE-ONNX SILERO VAD (ZERO FASTER-WHISPER REQUIREMENT)
# =============================================================================

def decode_audio_16k(audio_path: str, ffmpeg_cmd: Optional[str] = None) -> np.ndarray:
    """
    Decodes any WAV/media file into a 16kHz mono float32 array in [-1, 1].
    Works completely without PyAV/faster-whisper using FFmpeg or pure Python wave.
    """
    if not audio_path or not os.path.isfile(audio_path):
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    # 1. Fast zero-spawn path when already 16kHz mono 16-bit PCM WAV
    if audio_path.lower().endswith(".wav"):
        try:
            with wave.open(audio_path, "rb") as wf:
                if wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == 16000:
                    raw = wf.readframes(wf.getnframes())
                    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        except Exception:
            pass

    # 2. FFmpeg high-quality resampled pipe (zero disk I/O, zero PyAV needed)
    exe = ffmpeg_cmd or "ffmpeg"
    try:
        sp_kwargs: Dict[str, Any] = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
            sp_kwargs = {
                "startupinfo": si,
                "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                "stdin": subprocess.DEVNULL,
            }
        res = subprocess.run(
            [exe, "-nostdin", "-threads", "0", "-i", audio_path, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **sp_kwargs,
        )
        if res.returncode == 0 and res.stdout:
            return np.frombuffer(res.stdout, dtype=np.float32).copy()
    except Exception:
        pass

    # 3. Pure-Python wave resampling fallback (e.g. 48kHz -> 16kHz PCM WAV)
    try:
        with wave.open(audio_path, "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr_in = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
            if sw == 2 and raw:
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if ch > 1:
                    arr = arr.reshape(-1, ch).mean(axis=1)
                if sr_in == 16000:
                    return arr
                if sr_in == 48000:
                    trim = len(arr) - (len(arr) % 3)
                    return arr[:trim].reshape(-1, 3).mean(axis=1).astype(np.float32)
                x_old = np.linspace(0.0, 1.0, len(arr), endpoint=False)
                n_new = max(1, int(round(len(arr) * 16000.0 / float(sr_in))))
                x_new = np.linspace(0.0, 1.0, n_new, endpoint=False)
                return np.interp(x_new, x_old, arr).astype(np.float32)
    except Exception:
        pass

    # 4. Last-resort faster_whisper.audio fallback if installed
    try:
        from faster_whisper.audio import decode_audio
    except ImportError as exc:
        raise RuntimeError(
            f"Unable to decode audio '{audio_path}': FFmpeg failed or is unavailable and faster-whisper is not installed."
        ) from exc
    return decode_audio(audio_path, sampling_rate=16000)


_ORT_HEALTH_LOCK = threading.Lock()
_ORT_HEALTH_CACHE: Optional[Tuple[bool, str]] = None
_ORT_VCPP_ISSUE_FLAG: bool = False


def reset_onnxruntime_health_cache() -> None:
    """Clears the cached ONNX Runtime health probe result (used in tests)."""
    global _ORT_HEALTH_CACHE, _ORT_VCPP_ISSUE_FLAG
    with _ORT_HEALTH_LOCK:
        _ORT_HEALTH_CACHE = None
        _ORT_VCPP_ISSUE_FLAG = False


def get_onnxruntime_health_status(force: bool = False) -> Dict[str, Any]:
    """Returns structured ONNX Runtime health status including Windows VC++ diagnostic hint."""
    ok, reason = probe_onnxruntime_health(force=force)
    with _ORT_HEALTH_LOCK:
        vcpp_flag = bool(_ORT_VCPP_ISSUE_FLAG)
    if not ok and not vcpp_flag and (os.name == "nt" or sys.platform == "win32"):
        try:
            from engine.hardware import check_windows_vcpp_status
            if not check_windows_vcpp_status().get("ok", True):
                vcpp_flag = True
        except Exception:
            pass
    return {
        "ok": bool(ok),
        "is_vcpp_issue": bool((not ok) and vcpp_flag),
        "reason": str(reason or ""),
    }


def probe_onnxruntime_health(force: bool = False, timeout_s: float = 10.0) -> Tuple[bool, str]:
    """
    Runs a fast, cached out-of-process health probe for `onnxruntime` before the
    main/runner process loads Silero VAD or ONNX CTC aligners.
    Protects against native 0xC0000005 access violations (e.g. outdated msvcp140.dll
    < 14.40 / missing VC++ 2015-2022 Redistributable on Windows) and enables clean
    fallback to energy VAD + +133 ms Whisper alignment.
    # INVARIANT: Uses hardware.resolve_isolated_python_executable() so probes invoked
    from native BadWords.exe / BadWords never fail on clean PCs without system Python.
    """
    global _ORT_HEALTH_CACHE, _ORT_VCPP_ISSUE_FLAG
    with _ORT_HEALTH_LOCK:
        if _ORT_HEALTH_CACHE is not None and not force:
            return _ORT_HEALTH_CACHE

        if importlib.util.find_spec("onnxruntime") is None:
            _ORT_VCPP_ISSUE_FLAG = False
            _ORT_HEALTH_CACHE = (False, "onnxruntime is not installed")
            return _ORT_HEALTH_CACHE

        from engine.hardware import resolve_isolated_python_executable

        py_exe = resolve_isolated_python_executable(prefer_console=True)
        if not py_exe:
            _ORT_VCPP_ISSUE_FLAG = False
            _ORT_HEALTH_CACHE = (False, "no Python executable available for onnxruntime probe")
            return _ORT_HEALTH_CACHE

        probe_code = (
            "import onnxruntime as ort; "
            "opts = ort.SessionOptions(); "
            "opts.log_severity_level = 4; "
            "_ = ort.get_available_providers(); "
            "print('ORT_OK:' + str(getattr(ort, '__version__', 'unknown')))"
        )
        env = os.environ.copy()
        py_paths = [os.fspath(p) for p in sys.path if isinstance(p, (str, os.PathLike)) and p]
        if py_paths:
            cur_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = os.pathsep.join(py_paths) + (os.pathsep + cur_pp if cur_pp else "")
        env["KMP_DUPLICATE_LIB_OK"] = "TRUE"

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
                env=env,
                **sp_kwargs,
            )
            out_s = (res.stdout or "").strip()
            err_s = (res.stderr or "").strip()
            if res.returncode == 0 and "ORT_OK:" in out_s:
                _ORT_VCPP_ISSUE_FLAG = False
                _ORT_HEALTH_CACHE = (True, out_s)
                return _ORT_HEALTH_CACHE

            rc_hex = f"0x{res.returncode & 0xFFFFFFFF:08X}" if res.returncode is not None else "unknown"
            detail = (err_s or out_s or f"exit={res.returncode} ({rc_hex})")[-400:]
            is_vcpp_hint = (
                res.returncode in (3221225477, -1073741819, 3221225781, -1073741515)
                or "msvcp140" in detail.lower()
                or "vcruntime" in detail.lower()
                or "dll" in detail.lower()
            )
            _ORT_VCPP_ISSUE_FLAG = bool(is_vcpp_hint)
            if is_vcpp_hint:
                msg = (
                    f"ONNX Runtime probe crashed ({rc_hex}: {detail}). "
                    "Please install/update Microsoft Visual C++ 2015-2022 Redistributable (x64 >= 14.40 / msvcp140.dll)."
                )
            else:
                msg = f"ONNX Runtime probe failed ({rc_hex}: {detail})."
            _ORT_HEALTH_CACHE = (False, msg)
            return _ORT_HEALTH_CACHE
        except Exception as exc:
            _ORT_VCPP_ISSUE_FLAG = False
            _ORT_HEALTH_CACHE = (False, f"ONNX Runtime probe exception: {exc}")
            return _ORT_HEALTH_CACHE


def get_aligner_cache_dir(primary_models_dir: str) -> str:
    env_dir = os.environ.get("BADWORDS_ALIGNERS_DIR", "").strip()
    if env_dir:
        return env_dir
    return os.path.join(primary_models_dir or ".", "aligners")


def find_silero_vad_onnx(primary_models_dir: str = "") -> Optional[str]:
    """Finds cached silero_vad_v6.onnx in aligners cache or faster_whisper assets."""
    env_p = os.environ.get("BADWORDS_SILERO_VAD_PATH", "").strip()
    if env_p and os.path.isfile(env_p) and os.path.getsize(env_p) > 100_000:
        return env_p

    if primary_models_dir:
        cand = os.path.join(get_aligner_cache_dir(primary_models_dir), "silero_vad_v6.onnx")
        if os.path.isfile(cand) and os.path.getsize(cand) > 100_000:
            return cand

    # Reuse bundled asset from faster_whisper WITHOUT importing heavy faster_whisper/ctranslate2
    try:
        spec = importlib.util.find_spec("faster_whisper")
        if spec and spec.submodule_search_locations:
            fw_dir = list(spec.submodule_search_locations)[0]
            cand = os.path.join(fw_dir, "assets", "silero_vad_v6.onnx")
            if os.path.isfile(cand) and os.path.getsize(cand) > 100_000:
                return cand
    except Exception:
        pass
    return None


def ensure_silero_vad_onnx(primary_models_dir: str, download_if_missing: bool = True) -> Optional[str]:
    """Locates or atomically downloads silero_vad_v6.onnx (~1.25 MB, MIT)."""
    existing = find_silero_vad_onnx(primary_models_dir)
    if existing:
        return existing
    if not download_if_missing or not primary_models_dir:
        return None

    align_dir = get_aligner_cache_dir(primary_models_dir)
    os.makedirs(align_dir, exist_ok=True)
    dest = os.path.join(align_dir, "silero_vad_v6.onnx")
    tmp = dest + ".tmp"

    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()

    for url in SILERO_VAD_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "BadWords-ASR-v2"})
            chunks = []
            with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
                total_b = int(resp.headers.get("Content-Length") or 0)
                got_b = 0
                last_p = -1
                while True:
                    blk = resp.read(1024 * 128)
                    if not blk:
                        break
                    chunks.append(blk)
                    got_b += len(blk)
                    if total_b > 0:
                        p = min(99, int((got_b * 100) / total_b))
                        if p >= last_p + 10:
                            last_p = p
                            print(f"DL_PROGRESS: {p}", flush=True)
            data = b"".join(chunks)
            if len(data) > 500_000:
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, dest)
                print("DL_PROGRESS: 100", flush=True)
                return dest
        except Exception:
            if os.path.isfile(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass
    return None


class SileroVadOnnx:
    """Pure-onnxruntime Silero VAD v6 runner (zero PyTorch, zero faster-whisper)."""

    def __init__(self, onnx_path: str):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        opts.log_severity_level = 4
        self.sess = ort.InferenceSession(onnx_path, sess_options=opts, providers=["CPUExecutionProvider"])

    def speech_probs(
        self,
        audio_16k: np.ndarray,
        num_samples: int = 512,
        context_size: int = 64,
        batch_sz: int = 4096,
    ) -> np.ndarray:
        """
        Streams audio in bounded batches so even 4h+ recordings (450k+ frames)
        never copy/pad the full array or allocate a giant (450000, 576) buffer (~1 GB).
        """
        audio_f = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
        n_samples = len(audio_f)
        if n_samples == 0:
            return np.zeros((0,), dtype=np.float32)

        total_frames = (n_samples + num_samples - 1) // num_samples
        batch_sz = max(1, int(batch_sz))

        h = np.zeros((1, 1, 128), dtype=np.float32)
        c = np.zeros((1, 1, 128), dtype=np.float32)
        prev_tail = np.zeros((context_size,), dtype=np.float32)
        outputs: List[np.ndarray] = []

        for start_f in range(0, total_frames, batch_sz):
            end_f = min(total_frames, start_f + batch_sz)
            n_b = end_f - start_f
            s0 = start_f * num_samples
            s1 = min(n_samples, end_f * num_samples)
            raw_slice = audio_f[s0:s1]

            needed = n_b * num_samples
            if len(raw_slice) == needed:
                frames_b = raw_slice.reshape(n_b, num_samples)
            else:
                buf = np.zeros((needed,), dtype=np.float32)
                buf[: len(raw_slice)] = raw_slice
                frames_b = buf.reshape(n_b, num_samples)

            ctx_b = np.empty((n_b, context_size), dtype=np.float32)
            ctx_b[0] = prev_tail
            if n_b > 1:
                ctx_b[1:] = frames_b[:-1, -context_size:]
            prev_tail = frames_b[-1, -context_size:].copy()

            batch_in = np.concatenate([ctx_b, frames_b], axis=1)
            if batch_in.dtype != np.float32:
                batch_in = batch_in.astype(np.float32)
            out, h, c = self.sess.run(None, {"input": batch_in, "h": h, "c": c})
            outputs.append(np.asarray(out, dtype=np.float32).reshape(-1))

        return np.concatenate(outputs, axis=0) if len(outputs) > 1 else outputs[0]


def _speech_timestamps_from_probs(
    speech_probs: np.ndarray,
    audio_length_samples: int,
    sr: int = 16000,
    threshold: float = 0.25,
    min_speech_duration_ms: int = 120,
    min_silence_duration_ms: int = 250,
    speech_pad_ms: int = 200,
) -> List[Tuple[float, float]]:
    """Hysteresis speech-interval extractor matching Silero VAD segmentation."""
    win_samples = 512
    neg_threshold = max(threshold - 0.15, 0.01)
    min_speech_samples = sr * min_speech_duration_ms / 1000.0
    min_silence_samples = sr * min_silence_duration_ms / 1000.0
    speech_pad_samples = sr * speech_pad_ms / 1000.0

    triggered = False
    speeches: List[Dict[str, int]] = []
    cur: Dict[str, int] = {}
    temp_end = 0

    for i, prob in enumerate(speech_probs):
        if prob >= threshold and temp_end:
            temp_end = 0
        if prob >= threshold and not triggered:
            triggered = True
            cur["start"] = win_samples * i
            continue
        if prob < neg_threshold and triggered:
            if not temp_end:
                temp_end = win_samples * i
            if (win_samples * i) - temp_end >= min_silence_samples:
                cur["end"] = temp_end
                if (cur["end"] - cur["start"]) > min_speech_samples:
                    speeches.append(cur)
                cur = {}
                temp_end = 0
                triggered = False

    if cur and (audio_length_samples - cur["start"]) > min_speech_samples:
        cur["end"] = audio_length_samples
        speeches.append(cur)

    for i, sp in enumerate(speeches):
        if i == 0:
            sp["start"] = int(max(0, sp["start"] - speech_pad_samples))
        if i != len(speeches) - 1:
            sil_dur = speeches[i + 1]["start"] - sp["end"]
            if sil_dur < 2 * speech_pad_samples:
                sp["end"] += int(sil_dur // 2)
                speeches[i + 1]["start"] = int(max(0, speeches[i + 1]["start"] - sil_dur // 2))
            else:
                sp["end"] = int(min(audio_length_samples, sp["end"] + speech_pad_samples))
                speeches[i + 1]["start"] = int(max(0, speeches[i + 1]["start"] - speech_pad_samples))
        else:
            sp["end"] = int(min(audio_length_samples, sp["end"] + speech_pad_samples))

    return [(sp["start"] / float(sr), sp["end"] / float(sr)) for sp in speeches]


def _energy_vad_timestamps(audio_16k: np.ndarray, sr: int = 16000) -> List[Tuple[float, float]]:
    """Offline fallback adaptive RMS VAD when Silero ONNX is unavailable."""
    if audio_16k is None or len(audio_16k) == 0:
        return []
    if float(np.max(np.abs(audio_16k))) < 1e-6:
        return []
    win = 512
    n_f = len(audio_16k) // win
    if n_f < 4:
        return [(0.0, len(audio_16k) / float(sr))]
    fr = audio_16k[: n_f * win].reshape(n_f, win)
    rms_db = 20.0 * np.log10(np.sqrt(np.mean(fr * fr, axis=1) + 1e-12) + 1e-9)
    p85 = compute_speech_rms_p85(audio_16k, sr=sr)
    thr = adaptive_vad_rms_threshold(p85)
    probs = np.where(rms_db > thr, 0.85, 0.02).astype(np.float32)
    return _speech_timestamps_from_probs(probs, len(audio_16k), sr=sr)


def _split_oversized_cluster(cs: float, ce: float, max_dur: float) -> List[Tuple[float, float]]:
    """Splits a single continuous > max_dur island into <= max_dur slices to avoid OOM/hangs."""
    if (ce - cs) <= max_dur:
        return [(cs, ce)]
    parts: List[Tuple[float, float]] = []
    cur = cs
    step = max(8.0, float(max_dur))
    while cur < ce:
        nxt = min(ce, cur + step)
        if (ce - nxt) < 4.0 and (nxt - cur) > 8.0 and (ce - cur) <= step + 4.0:
            nxt = ce
        parts.append((cur, nxt))
        cur = nxt
    return parts


def build_silero_vad_chunks(
    audio_16k: np.ndarray,
    sr: int = 16000,
    min_dur: float = 8.0,
    max_dur: float = 22.0,
    models_dir: str = "",
) -> Tuple[List[Tuple[float, float, float, float]], List[Tuple[float, float]]]:
    """
    Splits audio into zero-overlap smart 8-22s chunks at natural Silero VAD speech pauses,
    merging < 4.0s orphan islands up to 26.5s and bounding slices strictly at midpoints
    between speech clusters so seam duplicates never happen.
    For 100% silence (zero speech islands), returns ([], []) instead of one multi-hour chunk.
    """
    if audio_16k is None or len(audio_16k) == 0:
        return [], []
    total_s = len(audio_16k) / float(sr)
    if total_s <= 0.0:
        return [], []
    islands: List[Tuple[float, float]] = []
    silero_ran_ok = False

    vad_path = ensure_silero_vad_onnx(models_dir, download_if_missing=bool(models_dir))
    if vad_path:
        ort_ok, ort_reason = probe_onnxruntime_health()
        if not ort_ok:
            print(f"[ASRv2] {ort_reason} Falling back to energy VAD.", flush=True)
        else:
            try:
                vad_model = SileroVadOnnx(vad_path)
                probs = vad_model.speech_probs(audio_16k)
                islands = _speech_timestamps_from_probs(
                    probs,
                    len(audio_16k),
                    sr=sr,
                    threshold=0.25,
                    min_speech_duration_ms=120,
                    min_silence_duration_ms=250,
                    speech_pad_ms=200,
                )
                silero_ran_ok = True
            except Exception:
                islands = []
                silero_ran_ok = False

    if not silero_ran_ok:
        islands = _energy_vad_timestamps(audio_16k, sr=sr)

    if not islands:
        return [], []

    if total_s <= max_dur:
        return [(0.0, total_s, 0.0, total_s)], islands

    clusters: List[Tuple[float, float]] = []
    i = 0
    while i < len(islands):
        c_start = islands[i][0]
        j = i
        candidates: List[int] = []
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

        clusters.append((c_start, islands[best_j][1]))
        i = best_j + 1

    # Merge tiny < 4.0s orphan clusters into nearest neighbor so Whisper retains context
    merged_clusters: List[Tuple[float, float]] = []
    for cs, ce in clusters:
        if merged_clusters and (ce - cs) < 4.0 and (ce - merged_clusters[-1][0]) <= 26.5:
            merged_clusters[-1] = (merged_clusters[-1][0], ce)
        elif merged_clusters and (merged_clusters[-1][1] - merged_clusters[-1][0]) < 4.0 and (ce - merged_clusters[-1][0]) <= 26.5:
            merged_clusters[-1] = (merged_clusters[-1][0], ce)
        else:
            merged_clusters.append((cs, ce))

    # Subdivide any single oversized island > max(max_dur, 26.5) so chunks stay <= max_dur
    bounded_clusters: List[Tuple[float, float]] = []
    hard_cap = max(float(max_dur), 26.5)
    for cs, ce in merged_clusters:
        if (ce - cs) > hard_cap:
            bounded_clusters.extend(_split_oversized_cluster(cs, ce, max_dur))
        else:
            bounded_clusters.append((cs, ce))
    clusters = bounded_clusters

    out: List[Tuple[float, float, float, float]] = []
    for idx, (cs, ce) in enumerate(clusters):
        prev_ce = clusters[idx - 1][1] if idx > 0 else 0.0
        next_cs = clusters[idx + 1][0] if idx + 1 < len(clusters) else total_s
        mid_left = 0.0 if idx == 0 else 0.5 * (prev_ce + cs)
        mid_right = total_s if idx + 1 == len(clusters) else 0.5 * (ce + next_cs)
        pad_s = max(mid_left, cs - 0.20) if idx > 0 else max(0.0, cs - 0.25)
        pad_e = min(mid_right, ce + 0.20) if idx + 1 < len(clusters) else min(total_s, ce + 0.25)
        out.append((pad_s, pad_e, mid_left, mid_right))
    return out, islands


# =============================================================================
# 4. HYBRID ONNX ALIGNER DISTRIBUTION (EN wav2vec2-960h + ON-DEMAND MMS-FA)
# =============================================================================

def resolve_aligner_spec(lang: Optional[str]) -> Dict[str, Any]:
    """Selects EN wav2vec2-base-960h-ONNX (MIT) for English, MMS-FA-ONNX for all other languages."""
    code = normalize_language_code(lang) or "en"
    if code == "en":
        return ALIGNER_SPECS["en"]
    return ALIGNER_SPECS["mms_fa"]


def is_aligner_cached(lang: Optional[str], primary_models_dir: str) -> bool:
    """Returns True if all required quantized ONNX + tokenizer/config files are cached."""
    spec = resolve_aligner_spec(lang)
    base = os.path.join(get_aligner_cache_dir(primary_models_dir), spec["dir_name"])
    if not os.path.isdir(base):
        return False
    for rel in spec["required_files"]:
        fp = os.path.join(base, rel.replace("/", os.sep))
        if not os.path.isfile(fp):
            return False
        if rel.endswith(".onnx") and os.path.getsize(fp) < 1_000_000:
            return False
    return True


def find_onnx_aligner_dir(lang: Optional[str], primary_models_dir: str) -> Optional[str]:
    """Returns local directory containing model_quantized.onnx + vocab/config if cached."""
    if is_aligner_cached(lang, primary_models_dir):
        spec = resolve_aligner_spec(lang)
        return os.path.join(get_aligner_cache_dir(primary_models_dir), spec["dir_name"])
    return None


def ensure_onnx_aligner_model(
    lang: Optional[str],
    primary_models_dir: str,
    status_callback: Optional[Callable[[str], None]] = None,
    progress_callback: Optional[Callable[[int], None]] = None,
) -> Optional[str]:
    """
    Ensures the hybrid ONNX aligner model for `lang` is cached locally in models/aligners/.
    Downloads cleanly from HuggingFace with snapshot_download + byte-watcher fallback;
    emits DL_PROGRESS lines and invokes progress_callback(0..100). Returns None if offline.
    """
    existing = find_onnx_aligner_dir(lang, primary_models_dir)
    if existing:
        return existing

    spec = resolve_aligner_spec(lang)
    target_dir = os.path.join(get_aligner_cache_dir(primary_models_dir), spec["dir_name"])
    try:
        os.makedirs(target_dir, exist_ok=True)
    except Exception:
        return None

    if status_callback:
        try:
            status_callback(spec["repo_id"])
        except Exception:
            pass
    print("DL_STATUS: aligner", flush=True)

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
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "0"
    os.environ["TQDM_DISABLE"] = "1"

    approx_bytes = float(spec.get("approx_bytes") or 96_000_000)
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

    def _aligner_byte_watcher() -> None:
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

    downloaded_ok = False
    watcher = threading.Thread(target=_aligner_byte_watcher, daemon=True)
    watcher.start()
    try:
        from engine.hf_progress import make_silent_tqdm_class

        _OnnxSilentTqdm = make_silent_tqdm_class(
            dl_state,
            _emit_pct,
            expected_bytes=approx_bytes,
            main_threshold=10_000_000.0,
            min_byte_total=512 * 1024.0,
        )

        from huggingface_hub import snapshot_download
        patterns = list(spec["required_files"])
        try:
            snapshot_download(
                repo_id=spec["repo_id"],
                allow_patterns=patterns,
                local_dir=target_dir,
                tqdm_class=_OnnxSilentTqdm,
            )
        except TypeError:
            snapshot_download(
                repo_id=spec["repo_id"],
                allow_patterns=patterns,
                local_dir=target_dir,
            )
        dl_state["stop"] = True
        _emit_pct(100)
        downloaded_ok = True
    except Exception:
        dl_state["stop"] = True
        downloaded_ok = False
    finally:
        dl_state["stop"] = True
        print("DL_STATUS: model", flush=True)
        if prev_hf_pb is None:
            os.environ.pop("HF_HUB_DISABLE_PROGRESS_BARS", None)
        else:
            os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = prev_hf_pb
        if prev_tqdm is None:
            os.environ.pop("TQDM_DISABLE", None)
        else:
            os.environ["TQDM_DISABLE"] = prev_tqdm

    if not downloaded_ok:
        # Pure-stdlib HTTPS fallback (with certifi SSL context and guaranteed .part cleanup)
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()

        for rel in spec["required_files"]:
            dest_fp = os.path.join(target_dir, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dest_fp), exist_ok=True)
            if os.path.isfile(dest_fp) and os.path.getsize(dest_fp) > 0:
                continue
            tmp_fp = dest_fp + ".part"
            url = f"https://huggingface.co/{spec['repo_id']}/resolve/main/{rel}"
            replaced = False
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "BadWords/4.2"})
                with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
                    total_b = int(resp.headers.get("Content-Length") or 0)
                    got_b = 0
                    last_p = -1
                    with open(tmp_fp, "wb") as out_f:
                        while True:
                            blk = resp.read(1024 * 512)
                            if not blk:
                                break
                            out_f.write(blk)
                            got_b += len(blk)
                            if total_b > 0 and rel.endswith(".onnx"):
                                p = min(99, int((got_b * 100) / total_b))
                                if p >= last_p + 2:
                                    last_p = p
                                    print(f"DL_PROGRESS: {p}", flush=True)
                os.replace(tmp_fp, dest_fp)
                replaced = True
                if rel.endswith(".onnx"):
                    print("DL_PROGRESS: 100", flush=True)
            except BaseException:
                return None
            finally:
                if not replaced:
                    try:
                        if os.path.exists(tmp_fp):
                            os.remove(tmp_fp)
                    except Exception:
                        pass

    return target_dir if is_aligner_cached(lang, primary_models_dir) else None


# =============================================================================
# 5. MULTILINGUAL ROMANIZATION, DIGIT EXPANSION & PURE-NUMPY CTC VITERBI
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

_FALLBACK_TRANSLIT_MAP = str.maketrans({
    "ł": "l", "Ł": "L",
    "ø": "o", "Ø": "O",
    "æ": "ae", "Æ": "AE",
    "œ": "oe", "Œ": "OE",
    "ß": "ss",
    "đ": "d", "Đ": "D",
    "ð": "d", "Ð": "D",
    "þ": "th", "Þ": "TH",
    "ı": "i", "İ": "I",
    "’": "'", "‘": "'", "ʼ": "'", "`": "'",
    # Cyrillic phonetic fallback when anyascii is absent
    "а": "a", "б": "b", "в": "v", "г": "g", "ґ": "g", "д": "d", "е": "e", "ё": "yo",
    "є": "ye", "ж": "zh", "з": "z", "и": "i", "і": "i", "ї": "yi", "й": "y", "к": "k",
    "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
})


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


def romanize_for_ctc(text: str) -> str:
    """
    Romanizes arbitrary language text to plain ASCII letters/apostrophes for MMS-FA
    while strictly preserving Polish 'ł -> l' and stripping accents safely.
    """
    if not text:
        return ""
    pre = str(text).replace("ł", "l").replace("Ł", "L")
    try:
        from anyascii import anyascii
        rom = anyascii(pre)
        if rom:
            return rom
    except Exception:
        pass
    trans = pre.lower().translate(_FALLBACK_TRANSLIT_MAP)
    nfkd = unicodedata.normalize("NFKD", trans)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def expand_digits_and_romanize_for_ctc(word_text: str, lang: str) -> str:
    """Expands integer tokens using num2words (or EN/PL fallback) and romanizes to CTC characters."""
    txt = re.sub(r"[/\\._+-]+", " ", str(word_text or ""))
    short_lang = normalize_language_code(lang) or "en"

    try:
        from num2words import num2words as _n2w
    except Exception:
        _n2w = None

    def _conv_int(val: int) -> str:
        if _n2w is not None and len(str(abs(val))) <= 9:
            try:
                return _n2w(val, lang=short_lang)
            except Exception:
                pass
        if short_lang == "pl":
            return _int_to_words_pl(val)
        return _int_to_words_en(val)

    def _repl(m):
        try:
            return " " + _conv_int(int(m.group(0))) + " "
        except Exception:
            return " "

    expanded = re.sub(r"\d+", _repl, txt)
    return romanize_for_ctc(expanded)


def _ctc_viterbi_align(log_probs: np.ndarray, token_ids: List[int], blank_id: int) -> List[Tuple[int, int, float]]:
    """
    Pure-NumPy CTC forced alignment (Viterbi trellis over log-probabilities).
    Returns (start_frame, end_frame, avg_prob) for each target token id.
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


# =============================================================================
# 6. ADAPTIVE WAVEFORM ENVELOPE, INTERNAL-SILENCE GUARD & PAUSE-BORDER WALKER
# =============================================================================

def _compute_adaptive_activity_mask(
    audio_slice: np.ndarray,
    sr: int = 16000,
) -> Tuple[np.ndarray, np.ndarray, float, float]:
    """
    Computes 2.5ms broadband RMS dB and adaptive boolean speech-activity mask
    using local noise floor + speech_p85 (broadband RMS + >2 kHz fricative HF energy).
    """
    hop = max(1, int(sr * 0.0025))   # 2.5 ms step
    win = max(hop, int(sr * 0.010))  # 10 ms window
    dt = hop / float(sr)
    half_win = 0.5 * (win / float(sr))

    if audio_slice is None or len(audio_slice) < win + hop * 2:
        return np.array([-90.0]), np.array([False]), dt, half_win

    n_frames = (len(audio_slice) - win) // hop + 1
    idx = np.arange(n_frames)[:, None] * hop + np.arange(win)[None, :]
    frames = audio_slice[idx]
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    rms_db = 20.0 * np.log10(rms + 1e-9)

    diff_frames = np.diff(frames, axis=1)
    hf_rms = np.sqrt(np.mean(diff_frames * diff_frames, axis=1) + 1e-12)
    hf_db = 20.0 * np.log10(hf_rms + 1e-9)

    active_ref = rms_db[rms_db > -72.0]
    speech_p85 = float(np.percentile(active_ref, 85)) if len(active_ref) > 10 else -20.0
    hf_ref = hf_db[rms_db > -72.0]
    hf_p85 = float(np.percentile(hf_ref, 85)) if len(hf_ref) > 10 else -24.0

    quiet_mask = rms_db < (speech_p85 - 15.0)
    if np.count_nonzero(quiet_mask) >= 10:
        noise_floor = max(-82.0, min(-48.0, float(np.percentile(rms_db[quiet_mask], 20))))
        hf_floor = max(-84.0, min(-50.0, float(np.percentile(hf_db[quiet_mask], 20))))
    else:
        noise_floor = -68.0
        hf_floor = -70.0

    sil_rms_thr = max(-72.0, min(-44.0, max(noise_floor + 10.0, speech_p85 - 30.0)))
    sil_hf_thr = max(-74.0, min(-46.0, max(hf_floor + 10.0, hf_p85 - 30.0)))
    is_active = (rms_db >= sil_rms_thr) | (hf_db >= sil_hf_thr)
    return rms_db, is_active, dt, half_win


def _find_dead_silence_valleys(
    is_active: np.ndarray,
    win_s: float,
    dt: float,
    half_win: float,
    span_s: float,
    span_e: float,
    min_silence_s: float = 0.18,
) -> List[Tuple[float, float]]:
    """Returns contiguous inactive (dead silence) intervals >= min_silence_s inside [span_s, span_e]."""
    n_frames = len(is_active)
    if n_frames < 4 or span_e <= span_s + min_silence_s:
        return []

    def _t2f(t: float) -> int:
        return max(0, min(n_frames - 1, int(round((t - win_s - half_win) / dt))))

    def _f2t(f: int) -> float:
        return win_s + f * dt + half_win

    f0 = _t2f(span_s)
    f1 = _t2f(span_e)
    min_frames = max(1, int(round(min_silence_s / dt)))

    valleys: List[Tuple[float, float]] = []
    i = f0
    while i <= f1:
        if not is_active[i]:
            j = i
            while j <= f1 and not is_active[j]:
                j += 1
            if (j - i) >= min_frames:
                vs = max(span_s, _f2t(i))
                ve = min(span_e, _f2t(j))
                if ve - vs >= min_silence_s:
                    valleys.append((vs, ve))
            i = j
        else:
            i += 1
    return valleys


def _apply_internal_silence_guard(
    spans_list: List[Dict[str, Any]],
    is_active: np.ndarray,
    win_s: float,
    dt: float,
    half_win: float,
    min_internal_sil_s: float = 0.18,
) -> None:
    """
    Internal-Silence Valley Guard (fixes cross-pause vowel theft):
    No single spoken word contains >= 180ms of dead silence in its middle.
    If a word span [ctc_s, ctc_e] contains a >= 180ms dead-silence valley separating
    two genuine voiced islands, return the leading voiced island to the previous word
    (if contiguous) and snap the current word's start to the voiced island AFTER the pause.
    Operates in-place on `spans_list` items having keys `ctc_s`, `ctc_e`.
    """
    n_frames = len(is_active)
    if n_frames < 8 or not spans_list:
        return

    def _t2f(t: float) -> int:
        return max(0, min(n_frames - 1, int(round((t - win_s - half_win) / dt))))

    min_voiced_frames = max(2, int(round(0.020 / dt)))  # >= 20ms genuine speech island

    for idx, cur in enumerate(spans_list):
        cs = float(cur["ctc_s"])
        ce = float(cur["ctc_e"])
        if ce - cs < min_internal_sil_s + 0.06:
            continue

        valleys = _find_dead_silence_valleys(
            is_active, win_s, dt, half_win,
            cs + 0.03, ce - 0.03,
            min_silence_s=min_internal_sil_s,
        )
        if not valleys:
            continue

        # Inspect longest dead-silence valley splitting [cs, ce]
        sil_s, sil_e = max(valleys, key=lambda v: v[1] - v[0])
        f_cs = _t2f(cs)
        f_sil_s = _t2f(sil_s)
        f_sil_e = _t2f(sil_e)
        f_ce = _t2f(ce)

        lead_voiced = int(np.count_nonzero(is_active[f_cs : max(f_cs, f_sil_s + 1)]))
        trail_voiced = int(np.count_nonzero(is_active[f_sil_e : max(f_sil_e, f_ce + 1)]))

        if lead_voiced >= min_voiced_frames and trail_voiced >= min_voiced_frames:
            # Give the leading voiced island before the pause back to the previous word
            if idx > 0:
                prev = spans_list[idx - 1]
                prev_e = float(prev["ctc_e"])
                if cs <= prev_e + 0.12 and sil_s > prev_e:
                    prev["ctc_e"] = round(min(sil_s + 0.012, sil_e), 4)
            # Snap current word cleanly to the voiced island AFTER the pause
            cur["ctc_s"] = round(max(cs, sil_e), 4)
            if cur["ctc_e"] <= cur["ctc_s"]:
                cur["ctc_e"] = round(cur["ctc_s"] + 0.04, 4)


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
    Rescues a word whose CTC span stretched across an internal pause/stutter by
    locating the true voiced burst inside [ws, we] closest to Whisper's span.
    """
    total_dur = len(audio_16k) / float(sr)
    pad_s = max(0.0, min(ws, raw_ws) - 0.15)
    pad_e = min(total_dur, max(we, raw_we) + 0.15)
    a0 = int(round(pad_s * sr))
    a1 = int(round(pad_e * sr))
    if a1 - a0 < int(sr * 0.05):
        return raw_ws, raw_we

    _, is_voiced, dt, _ = _compute_adaptive_activity_mask(audio_16k[a0:a1], sr=sr)
    n_f = len(is_voiced)
    if n_f < 6:
        return raw_ws, raw_we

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
            if (j - i) >= 4:
                islands.append((pad_s + i * dt, pad_s + j * dt))
            i = j
        else:
            i += 1

    if not islands:
        return raw_ws, raw_we

    target_mid = 0.5 * (raw_ws + raw_we)
    in_span = [isl for isl in islands if isl[1] >= ws - 0.05 and isl[0] <= we + 0.05]
    cands = in_span or islands
    best = max(cands, key=lambda isl: (isl[1] <= we + 0.08, -abs(0.5 * (isl[0] + isl[1]) - max(target_mid, we - 0.25))))
    new_s = max(0.0, best[0] - preroll_s)
    new_e = min(total_dur, max(new_s + 0.04, best[1] + 0.02))
    return round(new_s, 4), round(new_e, 4)


def _refine_pause_border_edges_waveform(
    words: List[Dict[str, Any]],
    audio_16k: np.ndarray,
    sr: int = 16000,
) -> List[Dict[str, Any]]:
    """
    Adaptive Waveform Zero-Energy Edge Walker for pause-bordering words ONLY (gap >= 120ms).
    Continuous mid-sentence words (gap < 120ms) remain 100% untouched (0.0ms shift).
    """
    if not words or audio_16k is None or len(audio_16k) < sr // 10:
        return words

    total_dur = len(audio_16k) / float(sr)
    win_s = max(0.0, float(words[0].get("start", 0.0)) - 0.35)
    win_e = min(total_dur, float(words[-1].get("end", win_s + 0.5)) + 0.35)
    a0 = int(round(win_s * sr))
    a1 = int(round(win_e * sr))
    if a1 - a0 < int(sr * 0.03):
        return words

    _, is_active, dt, half_win = _compute_adaptive_activity_mask(audio_16k[a0:a1], sr=sr)
    n_frames = len(is_active)
    if n_frames < 8:
        return words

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

        if gap_before >= 0.12:
            f_s = _t2f(ws)
            if is_active[f_s]:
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

        if gap_after >= 0.12:
            f_e = _t2f(we)
            if is_active[f_e]:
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

        # Inward dead-silence edge trim for stretched word boxes (>= 0.22s):
        # When CTC glues >= 140 ms of flat dead silence onto a word's start or end
        # (even when adjacent to a neighbor so gap < 0.12s), tighten the silent edge
        # back onto the actual voiced envelope with safe 25ms/30ms consonant margins.
        if (we - ws) >= 0.22:
            f_s_cur = _t2f(ws)
            f_e_cur = _t2f(we)
            if not is_active[f_s_cur]:
                f_lim_s = _t2f(we - 0.05)
                act_run = 0
                found_onset_f = None
                for k in range(f_s_cur, f_lim_s + 1):
                    if is_active[k]:
                        act_run += 1
                        if act_run >= 3:
                            found_onset_f = k - 2
                            break
                    else:
                        act_run = 0
                if found_onset_f is not None:
                    onset_t = _f2t(found_onset_f)
                    if (onset_t - ws) >= 0.14:
                        new_s = min(we - 0.05, onset_t - 0.025)
                        if new_s > ws:
                            ws = new_s

            if (we - ws) >= 0.22 and not is_active[f_e_cur]:
                f_lim_e = _t2f(ws + 0.05)
                act_run = 0
                found_offset_f = None
                for k in range(f_e_cur, f_lim_e - 1, -1):
                    if is_active[k]:
                        act_run += 1
                        if act_run >= 3:
                            found_offset_f = k + 2
                            break
                    else:
                        act_run = 0
                if found_offset_f is not None:
                    offset_t = _f2t(found_offset_f)
                    if (we - offset_t) >= 0.14:
                        new_e = max(ws + 0.05, offset_t + 0.030)
                        if new_e < we:
                            we = new_e

        w["start"] = round(max(0.0, ws), 4)
        w["end"] = round(min(total_dur, max(w["start"] + 0.03, we)), 4)

    return words


def apply_whisper_bias_compensation(
    words: List[Dict[str, Any]],
    total_dur: float,
    bias_s: float = WHISPER_BIAS_OFFSET_S,
) -> List[Dict[str, Any]]:
    """
    Applies BadWords' +133ms Whisper bias compensation cleanly when ONNX alignment
    is unavailable or aborted on a noisy window.
    """
    out = [dict(w) for w in words]
    for w in out:
        orig_s = float(w.get("start", 0.0))
        orig_e = float(w.get("end", orig_s + 0.04))
        comp_s = min(max(0.0, total_dur - 0.03), max(0.0, orig_s + bias_s))
        comp_e = min(total_dur, max(comp_s + 0.04, orig_e + 0.08))
        w["start"] = round(comp_s, 4)
        w["end"] = round(comp_e, 4)
        w["_ctc_aligned"] = "whisper_fallback"
    return out


def _detect_physical_cpu_cores() -> int:
    """
    Detects physical CPU core count without requiring psutil (reusing osdoc's
    native Win32/Linux sysfs helpers and macOS sysctl) so ONNX intra-op threads
    never oversubscribe SMT/HT logical cores (e.g. 4 threads on 4c/8t Ryzen 3500U).
    """
    import platform as _plat

    logical = max(1, int(os.cpu_count() or 4))
    phys = 0
    sys_name = _plat.system()
    try:
        import osdoc as _osdoc
        if sys_name == "Windows":
            phys = int(_osdoc.OSDoctor._detect_physical_cores_win32() or 0)
        elif sys_name == "Linux":
            phys = int(_osdoc.OSDoctor._detect_physical_cores_linux() or 0)
    except Exception:
        phys = 0

    if phys <= 0 and sys_name == "Darwin":
        try:
            r = subprocess.run(
                ["sysctl", "-n", "hw.physicalcpu"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2,
            )
            if r.returncode == 0 and r.stdout.strip().isdigit():
                phys = int(r.stdout.strip())
        except Exception:
            phys = 0

    if phys <= 0:
        try:
            import psutil
            ps_phys = psutil.cpu_count(logical=False)
            if ps_phys and ps_phys > 0:
                phys = int(ps_phys)
        except Exception:
            phys = 0

    return max(1, min(logical, phys)) if phys > 0 else logical


class Wav2Vec2OnnxAligner:
    """
    Preloaded pure-ONNX CTC forced aligner (0 MB GPU VRAM).
    Uses EN `wav2vec2-base-960h-ONNX` (MIT) or multilingual `mms-300m-1130-forced-aligner-ONNX`
    with acoustic-pause CTC window splitting, Internal-Silence Valley Guard, calibrated
    confidence/stretch armor, and adaptive waveform pause-border edge walking.
    """

    def __init__(
        self,
        lang: Optional[str],
        models_dir: str = "",
        preroll_s: float = 0.025,
        auto_download: bool = False,
        explicit_dir: Optional[str] = None,
    ):
        import json

        norm_lang = normalize_language_code(lang) or "en"
        self.lang_raw = norm_lang
        self.lang_key = norm_lang
        self.preroll_s = float(preroll_s)
        self.available = False
        self.sess = None
        self.vocab: Dict[str, int] = {}
        self.blank_id = 0
        self.delim_tok = "|"
        self.delim_id: Optional[int] = None
        self.do_normalize = True
        self.is_upper_vocab = False
        self.is_mms_fa = (resolve_aligner_spec(self.lang_raw)["is_mms_fa"])

        ort_ok, ort_reason = probe_onnxruntime_health()
        if not ort_ok:
            print(f"[ASRv2] {ort_reason} Falling back to +133 ms Whisper alignment.", flush=True)
            return

        model_dir = explicit_dir
        if not model_dir and models_dir:
            if auto_download:
                model_dir = ensure_onnx_aligner_model(self.lang_raw, models_dir)
            else:
                model_dir = find_onnx_aligner_dir(self.lang_raw, models_dir)

        if not model_dir or not os.path.isdir(model_dir):
            return

        model_path = os.path.join(model_dir, "onnx", "model_quantized.onnx")
        vocab_path = os.path.join(model_dir, "vocab.json")
        cfg_path = os.path.join(model_dir, "config.json")
        pre_path = os.path.join(model_dir, "preprocessor_config.json")

        if not (os.path.isfile(model_path) and os.path.isfile(vocab_path)):
            return

        try:
            import onnxruntime as ort
            with open(vocab_path, "r", encoding="utf-8") as f:
                self.vocab = json.load(f)
            cfg = {}
            if os.path.isfile(cfg_path):
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
            pre = {}
            if os.path.isfile(pre_path):
                with open(pre_path, "r", encoding="utf-8") as f:
                    pre = json.load(f)

            # MMS-FA has "<blank>": 0 and no "|" delimiter; wav2vec2-base has "<pad>": 0 and "|": 4
            if "<blank>" in self.vocab:
                self.blank_id = int(self.vocab["<blank>"])
            else:
                self.blank_id = int(cfg.get("pad_token_id", self.vocab.get("<pad>", 0)))

            self.delim_tok = pre.get("word_delimiter_token", "|")
            self.delim_id = self.vocab.get(self.delim_tok)
            self.is_mms_fa = self.delim_id is None or ("<blank>" in self.vocab)
            self.do_normalize = bool(pre.get("do_normalize", True))
            self.is_upper_vocab = any(k.isupper() for k in self.vocab.keys() if len(k) == 1 and k.isalpha())

            sess_opts = ort.SessionOptions()
            phys_cores = _detect_physical_cpu_cores()
            sess_opts.intra_op_num_threads = max(1, min(6, phys_cores))
            sess_opts.inter_op_num_threads = 1
            sess_opts.log_severity_level = 4
            self.sess = ort.InferenceSession(model_path, sess_options=sess_opts, providers=["CPUExecutionProvider"])
            self.available = True
        except Exception:
            self.available = False
            self.sess = None

    def _split_ctc_groups(
        self,
        out: List[Dict[str, Any]],
        is_active: np.ndarray,
        win_s: float,
        dt: float,
        half_win: float,
    ) -> List[Tuple[List[int], float]]:
        """
        Splits words into tight CTC alignment windows (<= 12s) at Whisper gaps >= 0.25s
        AND at real acoustic dead-silence pauses (>= 250ms on waveform, especially after .?!).
        Returns list of (word_indices, floor_start_bound_s).
        """
        groups: List[Tuple[List[int], float]] = []
        cur_grp: List[int] = []
        cur_floor_s: float = 0.0

        for idx, w in enumerate(out):
            if not cur_grp:
                cur_grp = [idx]
                continue

            prev_idx = cur_grp[-1]
            prev_w = out[prev_idx]
            prev_s = float(prev_w.get("start", 0.0))
            prev_e = float(prev_w.get("end", prev_s))
            grp_s = float(out[cur_grp[0]].get("start", 0.0))
            cur_s = float(w.get("start", prev_e))
            cur_e = float(w.get("end", cur_s))

            should_split = False
            new_floor_s = 0.0

            if (cur_s - prev_e >= 0.25 and (prev_e - grp_s) >= 0.8) or (cur_e - grp_s >= 12.0):
                should_split = True
                if cur_s - prev_e >= 0.25:
                    new_floor_s = 0.5 * (prev_e + cur_s)
            else:
                # Acoustic-Pause CTC Window Split: check audio waveform between words
                # (especially after sentence punctuation or when rough timestamps stretch across a pause)
                prev_txt = str(prev_w.get("word", "")).strip()
                has_punct = prev_txt.endswith((".", "?", "!"))
                probe_s = max(prev_s + 0.03, prev_e - 0.25)
                probe_e = min(cur_e - 0.03, cur_s + (0.50 if has_punct else 0.30))
                if probe_e - probe_s >= 0.25:
                    valleys = _find_dead_silence_valleys(
                        is_active, win_s, dt, half_win,
                        probe_s, probe_e, min_silence_s=0.25,
                    )
                    if valleys and ((prev_e - grp_s) >= 0.45 or has_punct):
                        best_v = max(valleys, key=lambda v: v[1] - v[0])
                        should_split = True
                        new_floor_s = 0.5 * (best_v[0] + best_v[1])

            if should_split:
                groups.append((cur_grp, cur_floor_s))
                cur_grp = [idx]
                cur_floor_s = new_floor_s
            else:
                cur_grp.append(idx)

        if cur_grp:
            groups.append((cur_grp, cur_floor_s))
        return groups

    def align_words(
        self,
        words: List[Dict[str, Any]],
        audio_16k: np.ndarray,
        sr: int = 16000,
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """
        Aligns a list of words against 16kHz audio using ONNX CTC forced alignment,
        Internal-Silence Valley Guard, MMS-FA calibrated armor, and Adaptive Waveform
        Zero-Energy Edge Walking on pause borders.
        """
        if not words or audio_16k is None or len(audio_16k) < sr // 10:
            return words, self.available

        total_dur = len(audio_16k) / float(sr)
        if not self.available or self.sess is None:
            return apply_whisper_bias_compensation(words, total_dur=total_dur), False

        out = [dict(w) for w in words]
        raw_orig = [
            (
                float(w.get("start", 0.0)),
                max(float(w.get("start", 0.0)) + 0.04, float(w.get("end", 0.0))),
            )
            for w in out
        ]

        # Precompute adaptive 2.5ms activity mask once over the local slice spanning `words`
        slice_win_s = max(0.0, min(s for s, _ in raw_orig) - 0.35)
        slice_win_e = min(total_dur, max(e for _, e in raw_orig) + 0.35)
        sa0 = int(round(slice_win_s * sr))
        sa1 = int(round(slice_win_e * sr))
        _, is_active, dt, half_win = _compute_adaptive_activity_mask(audio_16k[sa0:sa1], sr=sr)

        # Calibrated confidence thresholds: MMS-FA INT8 outputs slightly softer CTC peaks
        min_trust_prob = 0.06 if self.is_mms_fa else 0.12
        min_ok_prob = 0.04 if self.is_mms_fa else 0.10

        groups = self._split_ctc_groups(out, is_active, slice_win_s, dt, half_win)

        for g_idx, (grp, floor_s) in enumerate(groups):
            next_grp_floor_s = groups[g_idx + 1][1] if (g_idx + 1 < len(groups)) else 0.0
            raw_g_start = float(out[grp[0]].get("start", 0.0))
            raw_g_end = max(raw_g_start + 0.04, float(out[grp[-1]].get("end", raw_g_start + 0.5)))

            g_start = max(0.0, raw_g_start - 0.30)
            if floor_s > 0.0:
                g_start = max(g_start, floor_s - 0.05)
            g_end = min(total_dur, raw_g_end + 0.30)
            if next_grp_floor_s > 0.0:
                g_end = min(g_end, next_grp_floor_s + 0.05)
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
            word_tok_ranges: List[Tuple[int, int, int, int]] = []

            for w_idx in grp:
                raw_txt = str(out[w_idx].get("word", "")).strip()
                expanded = expand_digits_and_romanize_for_ctc(raw_txt, self.lang_key)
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
                fb = apply_whisper_bias_compensation([out[k] for k in grp], total_dur=total_dur)
                for k, fw in zip(grp, fb):
                    out[k] = fw
                continue

            # Impossible speaking density (> 25 chars/sec) -> fallback safely with +133ms
            if len(token_ids) > int(0.50 * T):
                fb = apply_whisper_bias_compensation([out[k] for k in grp], total_dur=total_dur)
                for k, fw in zip(grp, fb):
                    out[k] = fw
                continue

            spans = _ctc_viterbi_align(log_probs, token_ids, self.blank_id)
            if not spans:
                continue

            raw_ctc_items: List[Dict[str, Any]] = []
            unmapped_idxs: List[int] = []
            for w_idx, ts, te, n_chars in word_tok_ranges:
                valid = [sp for sp in spans[ts:te] if sp[0] >= 0]
                if not valid:
                    unmapped_idxs.append(w_idx)
                    continue
                sf = valid[0][0]
                ef = valid[-1][1]
                avg_prob = float(np.mean([sp[2] for sp in valid]))
                raw_ctc_items.append({
                    "w_idx": w_idx,
                    "n_chars": n_chars,
                    "avg_prob": avg_prob,
                    "ctc_s": g_start + sf * frame_dur,
                    "ctc_e": g_start + ef * frame_dur,
                })

            # Internal-Silence Valley Guard BEFORE per-word stretch evaluation!
            _apply_internal_silence_guard(
                raw_ctc_items, is_active, slice_win_s, dt, half_win, min_internal_sil_s=0.18
            )

            proposed: List[Tuple[int, float, float, Any]] = []
            bad_in_window = len(unmapped_idxs)

            for item in raw_ctc_items:
                w_idx = item["w_idx"]
                n_chars = item["n_chars"]
                avg_prob = item["avg_prob"]
                ctc_s = float(item["ctc_s"])
                ctc_e = float(item["ctc_e"])
                ctc_dur = max(0.0, ctc_e - ctc_s)
                orig_s, orig_e = raw_orig[w_idx]

                max_ok_dur = max(1.15, 0.14 * n_chars + 0.45)
                is_stretched = ctc_dur > max_ok_dur
                is_wild_drift = (abs(ctc_s - orig_s) > 1.35 and avg_prob < min_trust_prob)
                is_squashed = (ctc_dur <= 0.030 and n_chars >= 3)
                is_very_low_conf = (avg_prob < min_ok_prob and n_chars >= 3)

                if is_stretched or is_wild_drift or is_squashed or is_very_low_conf:
                    bad_in_window += 1
                    resc_s, resc_e = _rescue_stretched_word_dsp(
                        ctc_s, ctc_e, orig_s, orig_e, audio_16k, sr=sr, preroll_s=self.preroll_s
                    )
                    proposed.append((w_idx, resc_s, resc_e, "dsp_rescued"))
                else:
                    new_s = max(0.0, ctc_s - self.preroll_s)
                    new_e = min(total_dur, max(new_s + 0.03, ctc_e + 0.015))
                    proposed.append((w_idx, round(new_s, 4), round(new_e, 4), True))

            n_tok_words = max(1, len(word_tok_ranges))
            if (bad_in_window >= 3) or (n_tok_words >= 4 and (bad_in_window / float(n_tok_words)) >= 0.25):
                fb = apply_whisper_bias_compensation([out[k] for k in grp], total_dur=total_dur)
                for k, fw in zip(grp, fb):
                    out[k] = fw
            else:
                for w_idx, ns, ne, tag in proposed:
                    out[w_idx]["start"] = ns
                    out[w_idx]["end"] = ne
                    out[w_idx]["_ctc_aligned"] = tag
                for w_idx in unmapped_idxs:
                    fb = apply_whisper_bias_compensation([out[w_idx]], total_dur=total_dur)[0]
                    out[w_idx] = fb

        out = _refine_pause_border_edges_waveform(out, audio_16k, sr=sr)

        # Strict monotonic non-overlap across all words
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


# =============================================================================
# 7. UNIFIED 4-BACKEND SUBPROCESS RUNNER SCRIPT GENERATOR
# =============================================================================

def build_asr_v2_runner_script(
    *,
    backend: str,
    safe_audio_path: str,
    safe_json_path: str,
    safe_models_dir: str,
    safe_libs_dir: str,
    safe_bin_dir: str,
    src_dir: str,
    install_dir: str,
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
    ffmpeg_cmd: str = "ffmpeg",
    mlx_repo: str = "",
    is_dedicated_gpu: Optional[bool] = None,
) -> str:
    """
    Generates the unified ASR v2 subprocess runner across all 4 production backends:
      - `cuda_fw`:     NVIDIA GPU via faster-whisper CUDA + async CPU ONNX aligner
      - `cpu_fw`:      CPU fallback via faster-whisper CPU + synchronous CPU ONNX aligner
      - `wcpp_vulkan`: AMD/Intel GPU via whisper-server Vulkan + async CPU ONNX aligner only on dedicated GPU
      - `wcpp_cpu`:    CPU-only via whisper-server -ng + synchronous CPU ONNX aligner
      - `mlx`:         Apple Silicon M1-M5 via mlx-whisper + async CPU ONNX aligner
    """
    is_gpu_backend = backend in ("cuda_fw", "wcpp_vulkan", "mlx")
    if is_dedicated_gpu is None:
        if backend in ("cuda_fw", "mlx"):
            use_async_align = True
        elif backend == "wcpp_vulkan":
            try:
                from engine.wcpp_backend import is_vulkan_igpu
                use_async_align = not is_vulkan_igpu()
            except Exception:
                use_async_align = False
        else:
            use_async_align = False
    else:
        use_async_align = bool(is_dedicated_gpu) and is_gpu_backend

    return f"""# -*- coding: utf-8 -*-
import sys, os, json, time, signal, atexit, threading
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
if libs_dir and os.path.exists(libs_dir) and libs_dir not in sys.path:
    sys.path.insert(0, libs_dir)
src_dir = {repr(src_dir)}
if src_dir and os.path.exists(src_dir) and src_dir not in sys.path:
    sys.path.insert(0, src_dir)

{cuda_preinit_code}
{av_compat_code}
{hf_win_snippet}

try:
    from engine.asr_v2 import (
        decode_audio_16k,
        build_silero_vad_chunks,
        compute_speech_rms_p85,
        Wav2Vec2OnnxAligner,
        ensure_onnx_aligner_model,
        apply_whisper_bias_compensation,
        find_uncovered_vad_gaps,
        detect_hallucination_loop_spans,
        filter_phantom_and_unintelligible_segment,
        dedup_phantom_echo_words,
        normalize_language_code,
    )

    backend = {repr(backend)}
    model_size = {repr(model_size)}
    target_device = {repr(fw_device)}
    target_compute = {repr(compute_type)}
    _raw_lang = {repr(lang) if lang and str(lang).lower() not in ('auto', 'none') else 'None'}
    lang_arg = normalize_language_code(_raw_lang) if _raw_lang else None
    initial_prompt_str = {repr(initial_prompt_str)}
    hotwords_str = {repr(hotwords_str)}
    models_dir = {repr(safe_models_dir)}
    install_dir = {repr(install_dir)}
    bin_dir = {repr(safe_bin_dir)}
    ffmpeg_cmd = {repr(ffmpeg_cmd)}
    mlx_repo = {repr(mlx_repo)}
    is_gpu_mode = {repr(is_gpu_backend)}
    use_async_align = {repr(use_async_align)}

    t_start_all = time.perf_counter()
    print(f"[ASRv2] Decoding raw 16kHz audio...", flush=True)
    audio_array = decode_audio_16k({repr(safe_audio_path)}, ffmpeg_cmd=ffmpeg_cmd)
    total_dur = max(0.1, len(audio_array) / 16000.0)
    speech_p85_db = compute_speech_rms_p85(audio_array, sr=16000)
    chunks, vad_intervals = build_silero_vad_chunks(
        audio_array, sr=16000, min_dur=8.0, max_dur=22.0, models_dir=models_dir
    )
    total_chunks = len(chunks)
    print(f"[ASRv2] Built {{total_chunks}} Silero VAD chunk(s), {{len(vad_intervals)}} island(s) (speech_p85={{speech_p85_db:.1f}} dB).", flush=True)

    # Preload ONNX aligner once into CPU RAM if language is already known
    preloaded_aligner = None
    if lang_arg:
        ensure_onnx_aligner_model(lang_arg, models_dir)
        preloaded_aligner = Wav2Vec2OnnxAligner(lang=lang_arg, models_dir=models_dir, preroll_s=0.025)
        print(f"[ASRv2] Preloaded ONNX aligner (lang={{lang_arg}}, available={{preloaded_aligner.available}}).", flush=True)

    # Load selected transcription backend
    fw_model = None
    mlx_model_path = None
    wcpp_model_path = None
    wcpp_bin = None
    srv_state = {{
        "srv": None,
        "backend": backend,
        "is_gpu": is_gpu_mode,
        "use_async_align": use_async_align,
    }}

    def _stop_active_server():
        _s = srv_state.get("srv")
        if _s is not None:
            srv_state["srv"] = None
            try:
                _s.stop()
            except Exception:
                pass

    atexit.register(_stop_active_server)

    def _on_term_signal(_signum, _frame):
        _stop_active_server()
        raise SystemExit(1)

    for _sig_name in ("SIGTERM", "SIGINT"):
        _sig_val = getattr(signal, _sig_name, None)
        if _sig_val is not None:
            try:
                signal.signal(_sig_val, _on_term_signal)
            except Exception:
                pass

    def _start_parent_watchdog():
        ppid_raw = os.environ.get("BADWORDS_PARENT_PID", "").strip()
        if not ppid_raw.isdigit():
            return
        ppid = int(ppid_raw)
        if ppid <= 1:
            return

        def _watch(parent_pid):
            if os.name == "nt":
                try:
                    import ctypes
                    from ctypes import wintypes
                    k32 = ctypes.windll.kernel32
                    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                    k32.OpenProcess.restype = wintypes.HANDLE
                    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                    k32.WaitForSingleObject.restype = wintypes.DWORD
                    k32.CloseHandle.argtypes = [wintypes.HANDLE]
                    k32.CloseHandle.restype = wintypes.BOOL
                    h_parent = k32.OpenProcess(0x00100000, False, parent_pid)
                    if h_parent:
                        try:
                            # Wait infinitely for parent process termination
                            rc_w = k32.WaitForSingleObject(h_parent, 0xFFFFFFFF)
                            if rc_w == 0:
                                _stop_active_server()
                                os._exit(1)
                        finally:
                            k32.CloseHandle(h_parent)
                        return
                except Exception:
                    pass
            while True:
                time.sleep(1.0)
                if os.name != "nt":
                    if os.getppid() != parent_pid:
                        _stop_active_server()
                        os._exit(1)

        t = threading.Thread(target=_watch, args=(ppid,), name="bw-parent-watchdog", daemon=True)
        t.start()

    _start_parent_watchdog()

    t_load_start = time.perf_counter()
    if backend in ("cuda_fw", "cpu_fw"):
        from faster_whisper import WhisperModel
        print(f"[ASRv2] Loading Faster-Whisper {{model_size}} on {{target_device}} ({{target_compute}})...", flush=True)
        fw_model = WhisperModel(
            model_size,
            device=target_device,
            compute_type=target_compute,
            cpu_threads={model_cpu_threads},
            num_workers={worker_cnt},
            download_root=models_dir,
        )
    elif backend in ("mlx", "mlx_cpu"):
        from huggingface_hub import snapshot_download
        import mlx_whisper
        if backend == "mlx_cpu":
            import mlx.core as mx
            mx.set_default_device(mx.cpu)
            print(f"[ASRv2] Loading Apple Silicon MLX model {{mlx_repo}} on CPU...", flush=True)
        else:
            print(f"[ASRv2] Loading Apple Silicon MLX model {{mlx_repo}}...", flush=True)
        mlx_model_path = snapshot_download(mlx_repo, cache_dir=models_dir)
    elif backend in ("wcpp_vulkan", "wcpp_cpu"):
        from engine.wcpp_backend import (
            find_whisper_server_binary,
            ensure_wcpp_model_file,
            WhisperCppServer,
        )
        wcpp_bin = find_whisper_server_binary(install_dir=install_dir, bin_dir=bin_dir)
        if not wcpp_bin:
            raise RuntimeError("whisper-server binary not found in bin/whisper_cpp")
        wcpp_model_path = ensure_wcpp_model_file(model_size, models_dir)
        if not wcpp_model_path:
            raise RuntimeError(f"whisper.cpp model file missing for {{model_size}}")
        use_vk = (backend == "wcpp_vulkan")
        use_dtw_flag = (preloaded_aligner is not None and not preloaded_aligner.available)
        wcpp_srv = WhisperCppServer(
            server_bin=wcpp_bin,
            model_path=wcpp_model_path,
            model_name=model_size,
            use_gpu=use_vk,
            threads={model_cpu_threads},
            use_dtw=use_dtw_flag,
            lang=lang_arg,
            no_language_probabilities=bool(lang_arg),
        )
        try:
            load_dt = wcpp_srv.start()
            srv_state["srv"] = wcpp_srv
            print(f"[ASRv2] whisper-server ({{'Vulkan' if use_vk else 'CPU'}}) ready in {{load_dt:.2f}}s.", flush=True)
        except Exception as vk_err:
            if use_vk:
                wcpp_srv.stop()
                import importlib.util as _ilu
                if _ilu.find_spec("faster_whisper") is not None:
                    print(f"[ASRv2] Vulkan whisper-server failed ({{vk_err}}); handing off to parent cpu_fw fallback...", flush=True)
                    raise
                print(f"[ASRv2] Vulkan whisper-server failed ({{vk_err}}); falling back to whisper.cpp CPU (-ng)...", flush=True)
                wcpp_srv = WhisperCppServer(
                    server_bin=wcpp_bin,
                    model_path=wcpp_model_path,
                    model_name=model_size,
                    use_gpu=False,
                    threads={model_cpu_threads},
                    use_dtw=use_dtw_flag,
                    lang=lang_arg,
                    no_language_probabilities=bool(lang_arg),
                )
                wcpp_srv.start()
                srv_state["srv"] = wcpp_srv
                srv_state["backend"] = "wcpp_cpu"
                srv_state["is_gpu"] = False
                srv_state["use_async_align"] = False
            else:
                raise

    t_load_s = max(0.0, time.perf_counter() - t_load_start)
    timing_acc = {{"infer": 0.0, "align": 0.0}}

    def _run_slice_raw(s_t, e_t, keep_s, keep_e, is_last, cur_lang, prompt_s, hot_s):
        s_idx = max(0, int(round(s_t * 16000)))
        e_idx = min(len(audio_array), int(round(e_t * 16000)))
        chunk_audio = audio_array[s_idx:e_idx]
        if len(chunk_audio) < 400:
            return [], cur_lang

        cur_backend = srv_state["backend"]
        if cur_backend in ("cuda_fw", "cpu_fw"):
            tx_kwargs = dict(
                beam_size=1,
                patience=1.0,
                language=cur_lang,
                initial_prompt=prompt_s or None,
                condition_on_previous_text=False,
                vad_filter=False,
                temperature=0.0,
                no_speech_threshold=0.70,
                log_prob_threshold=-0.85,
                compression_ratio_threshold=2.6,
                no_repeat_ngram_size=0,
                word_timestamps=True,
            )
            if hot_s:
                tx_kwargs["hotwords"] = hot_s
            segs_gen, info = fw_model.transcribe(chunk_audio, **tx_kwargs)
            det_l = getattr(info, "language", None) or cur_lang
            det_l = normalize_language_code(det_l) or det_l
            words_out = []
            for seg in segs_gen:
                if not seg.words:
                    continue
                seg_kept = []
                for w in seg.words:
                    ws = float(w.start) + s_t
                    we = max(ws + 0.04, float(w.end) + s_t)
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
            return words_out, det_l

        if cur_backend in ("mlx", "mlx_cpu"):
            import mlx_whisper
            combined_prompt = f"{{hot_s}}... {{prompt_s}}" if (hot_s and prompt_s) else (hot_s or prompt_s or None)
            res = mlx_whisper.transcribe(
                chunk_audio,
                path_or_hf_repo=mlx_model_path,
                language=cur_lang,
                initial_prompt=combined_prompt,
                condition_on_previous_text=False,
                temperature=0.0,
                no_speech_threshold=0.70,
                logprob_threshold=-0.85,
                compression_ratio_threshold=2.6,
                word_timestamps=True,
                verbose=None,
            )
            det_l = res.get("language") or cur_lang
            det_l = normalize_language_code(det_l) or det_l
            words_out = []
            for seg in res.get("segments", []):
                raw_w = seg.get("words") or []
                seg_kept = []
                for w in raw_w:
                    ws = float(w.get("start", 0.0)) + s_t
                    we = max(ws + 0.04, float(w.get("end", ws)) + s_t)
                    mid = 0.5 * (ws + we)
                    if (keep_s <= mid < keep_e) or (is_last and mid >= keep_s):
                        seg_kept.append({{
                            "word": w.get("word", ""),
                            "start": round(ws, 4),
                            "end": round(we, 4),
                            "probability": float(w.get("probability", 1.0)),
                        }})
                seg_kept = filter_phantom_and_unintelligible_segment(seg_kept)
                if seg_kept:
                    words_out.extend(seg_kept)
            return words_out, det_l

        # whisper.cpp (Vulkan or CPU -ng)
        combined_prompt = f"{{hot_s}}... {{prompt_s}}" if (hot_s and prompt_s) else (hot_s or prompt_s or "")
        try:
            raw_words, det_l = srv_state["srv"].transcribe_chunk(
                chunk_audio, offset_s=s_t, lang=cur_lang, prompt_str=combined_prompt,
                filter_fn=filter_phantom_and_unintelligible_segment,
            )
        except Exception as srv_err:
            if cur_backend == "wcpp_vulkan":
                print(f"[ASRv2] whisper-server Vulkan inference failed ({{srv_err}}); retrying on CPU (-ng)...", flush=True)
                from engine.wcpp_backend import WhisperCppServer
                srv_state["srv"].stop()
                wcpp_cpu_srv = WhisperCppServer(
                    server_bin=wcpp_bin,
                    model_path=wcpp_model_path,
                    model_name=model_size,
                    use_gpu=False,
                    threads={model_cpu_threads},
                    use_dtw=use_dtw_flag,
                    lang=lang_arg,
                    no_language_probabilities=bool(lang_arg),
                )
                wcpp_cpu_srv.start()
                srv_state["srv"] = wcpp_cpu_srv
                srv_state["backend"] = "wcpp_cpu"
                srv_state["is_gpu"] = False
                srv_state["use_async_align"] = False
                raw_words, det_l = wcpp_cpu_srv.transcribe_chunk(
                    chunk_audio, offset_s=s_t, lang=cur_lang, prompt_str=combined_prompt,
                    filter_fn=filter_phantom_and_unintelligible_segment,
                )
            else:
                raise
        kept = []
        for w in raw_words:
            mid = 0.5 * (w["start"] + w["end"])
            if (keep_s <= mid < keep_e) or (is_last and mid >= keep_s):
                kept.append(w)
        det_l = normalize_language_code(det_l) or det_l
        return kept, det_l

    def _run_slice(s_t, e_t, keep_s, keep_e, is_last, cur_lang, prompt_s, hot_s):
        _t0 = time.perf_counter()
        try:
            return _run_slice_raw(s_t, e_t, keep_s, keep_e, is_last, cur_lang, prompt_s, hot_s)
        finally:
            timing_acc["infer"] += max(0.0, time.perf_counter() - _t0)

    detected_lang = lang_arg or "en"
    align_state = {{
        "aligner": preloaded_aligner,
        "used_onnx": bool(preloaded_aligner and preloaded_aligner.available),
        "last_word_end": 0.0,
        "all_words": [],
        "stream_seq": 0,
    }}

    def _align_and_emit_chunk(chunk_words, det_lang_for_chunk, keep_e_for_pct):
        if not chunk_words:
            return
        words_proc = sorted(chunk_words, key=lambda x: (x["start"], x["end"]))
        if align_state["aligner"] is None:
            ensure_onnx_aligner_model(det_lang_for_chunk, models_dir)
            align_state["aligner"] = Wav2Vec2OnnxAligner(
                lang=det_lang_for_chunk, models_dir=models_dir, preroll_s=0.025
            )
        _t_al0 = time.perf_counter()
        words_proc, used_onnx = align_state["aligner"].align_words(words_proc, audio_array, sr=16000)
        timing_acc["align"] += max(0.0, time.perf_counter() - _t_al0)
        if used_onnx:
            align_state["used_onnx"] = True
        else:
            words_proc = apply_whisper_bias_compensation(words_proc, total_dur=total_dur)

        words_proc = dedup_phantom_echo_words(words_proc)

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

    recovered_gaps_total = 0
    effective_lang = lang_arg
    try:
        align_pool = ThreadPoolExecutor(max_workers=1) if srv_state["use_async_align"] else None
        pending_futures = []
        try:
            for c_idx, (pad_s, pad_e, keep_s, keep_e) in enumerate(chunks):
                is_last = (c_idx == total_chunks - 1)
                print(f"[ASRv2] Chunk {{c_idx+1}}/{{total_chunks}}: {{pad_s:.2f}}s-{{pad_e:.2f}}s", flush=True)

                chunk_words, det_l = _run_slice(
                    pad_s, pad_e, keep_s, keep_e, is_last,
                    effective_lang, initial_prompt_str, hotwords_str
                )
                if effective_lang is None and det_l and (chunk_words or c_idx == 0):
                    norm_det = normalize_language_code(det_l) or det_l
                    detected_lang = norm_det
                    if chunk_words:
                        effective_lang = norm_det
                    # In Auto mode, ensure aligner is resolved on first speech chunk
                    if align_state["aligner"] is None:
                        ensure_onnx_aligner_model(detected_lang, models_dir)
                        align_state["aligner"] = Wav2Vec2OnnxAligner(
                            lang=detected_lang, models_dir=models_dir, preroll_s=0.025
                        )
                        align_state["used_onnx"] = bool(align_state["aligner"].available)

                # 1. LoopGuard BEFORE alignment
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
                    chunk_words = [w for idx_w, w in enumerate(chunk_words) if idx_w not in bad_idxs]

                    for ls, le in loop_time_ranges:
                        if (le - ls) >= 1.2:
                            rec_pad_s = max(keep_s, ls - 0.25)
                            rec_pad_e = min(keep_e, le + 0.25)
                            rec_w, _ = _run_slice(
                                rec_pad_s, rec_pad_e, ls - 0.10, le + 0.10, False,
                                detected_lang, "", ""
                            )
                            if rec_w and not detect_hallucination_loop_spans(rec_w):
                                chunk_words.extend(rec_w)
                                chunk_words.sort(key=lambda x: (x["start"], x["end"]))
                                recovered_gaps_total += 1

                # 2. Adaptive VAD Coverage Guard
                uncovered_gaps, _ = find_uncovered_vad_gaps(
                    chunk_words, vad_intervals, keep_s, keep_e, audio_array,
                    sr=16000, min_gap_s=2.0, speech_p85_db=speech_p85_db
                )
                if uncovered_gaps:
                    chunk_vad_dur = sum(max(0.0, min(keep_e, ve) - max(keep_s, vs)) for vs, ve in vad_intervals)
                    uncov_dur = sum(ge - gs for gs, ge in uncovered_gaps)
                    if chunk_vad_dur >= 4.0 and uncov_dur >= 0.70 * chunk_vad_dur:
                        chunk_words = []
                        uncovered_gaps, _ = find_uncovered_vad_gaps(
                            [], vad_intervals, keep_s, keep_e, audio_array,
                            sr=16000, min_gap_s=2.0, speech_p85_db=speech_p85_db
                        )

                    for gs, ge in uncovered_gaps:
                        rec_pad_s = max(keep_s, gs - 0.15)
                        rec_pad_e = min(keep_e, ge + 0.15)
                        rec_words, _ = _run_slice(
                            rec_pad_s, rec_pad_e, gs - 0.05, ge + 0.05, False,
                            detected_lang, initial_prompt_str, hotwords_str
                        )
                        rec_loops = detect_hallucination_loop_spans(rec_words)
                        rec_cov = sum(max(0.0, float(w["end"]) - float(w["start"])) for w in rec_words) if not rec_loops else 0.0
                        if not rec_words or rec_loops or rec_cov < 0.25 * (ge - gs):
                            rec_words_fb, _ = _run_slice(
                                rec_pad_s, rec_pad_e, gs - 0.05, ge + 0.05, False,
                                detected_lang, "", ""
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

                if align_pool is not None and srv_state["use_async_align"]:
                    pending_futures.append(
                        align_pool.submit(_align_and_emit_chunk, chunk_words, detected_lang, keep_e)
                    )
                else:
                    # Synchronous alignment on CPU backends avoids thread/L3 contention
                    _align_and_emit_chunk(chunk_words, detected_lang, keep_e)

            for fut in pending_futures:
                fut.result()
        finally:
            if align_pool is not None:
                align_pool.shutdown(wait=True)
    finally:
        if srv_state["srv"] is not None:
            srv_state["srv"].stop()

    all_words = align_state["all_words"]
    if align_state["used_onnx"]:
        al_spec = "mms_fa_onnx_int8" if (align_state["aligner"] and align_state["aligner"].is_mms_fa) else "wav2vec2_onnx_int8"
    else:
        al_spec = "whisper_fallback_133ms"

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
        "asr_version": 2,
        "asr_backend": srv_state["backend"],
        "asr_align_method": al_spec,
        "asr_vad_recovered_gaps": recovered_gaps_total,
    }}
    with open({repr(safe_json_path)}, "w", encoding="utf-8") as f:
        json.dump(final_data, f)
    print(
        f"[ASRv2] Finished ({{srv_state['backend']}}, {{al_spec}}, recovered={{recovered_gaps_total}}) "
        f"in {{time.perf_counter()-t_start_all:.2f}}s "
        f"(load={{t_load_s:.1f}}s, infer={{timing_acc['infer']:.1f}}s, align={{timing_acc['align']:.1f}}s).",
        flush=True,
    )
    print("CHUNK_PROGRESS: 100", flush=True)
    print("Transcription Done.", flush=True)

except Exception as e:
    print(f"FW_ERROR: {{e}}", flush=True)
    import traceback
    traceback.print_exc()
    sys.exit(1)
"""
