#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: engine/standalone_analyzer.py
ROLE: Core Yellow/Engine Module - Standalone v6.1 PURE ("Signal + Sequence Engine")
DESCRIPTION:
Language-agnostic, non-LLM retake, stutter, aborted-tail, interregnum-bridge,
and abandoned-fragment analyzer combining:
  1. Pure information theory (Zipf's Law of Abbreviation + Recording-Adaptive IDF)
  2. Unicode diacritic folding + inflectional common-stem matching (works across all 99 languages)
  3. Banded DNA local self-alignment (O(N) linear-time with inverted index)
  4. Streaming O(1)-RAM NumPy WAV acoustic sidecar:
       - 48-dim log-mel word acoustic fingerprint (rescues Whisper mishearings)
       - 60-second rolling local RMS loudness baseline (off-mic / under-breath drop)
       - Volume-invariant MFCC C2..C13 + lowpassed F0 pitch (multi-speaker podcast guard)
  5. Global non-overlapping resolution + 4-stage Chaos Circuit Breaker

ZERO hardcoded language dictionaries, ZERO hardcoded slate/swear regex lists.
"""

import difflib
import math
import os
import re
import wave
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from osdoc import log_info


# =====================================================================
# 1. STREAMING ACOUSTIC SIDECAR (Pure NumPy, O(1) RAM, 100% Language-Free)
# =====================================================================

class AcousticStreamReader:
    """
    O(1)-RAM streaming WAV analyzer for Standalone v6.1.
    Reads ONLY small time slices on demand (never loads a multi-hour WAV into memory).
    Provides:
      - Per-slice RMS loudness in dB (for off-mic / under-breath detection)
      - 48-dim log-mel word envelope fingerprint (for Shazam-like acoustic word similarity)
      - Volume-invariant MFCC C2..C13 + lowpassed voiced pitch F0 (for multi-speaker podcast guard)
    Gracefully disables itself when audio_path is missing or unreadable.
    """

    def __init__(self, wav_path: Optional[str]):
        self.available = False
        self.wav_path = wav_path
        self._wf = None
        self.sr = 0
        self.nch = 1
        self.sw = 2
        self.nframes = 0
        self._rms_cache: Dict[Tuple[int, int], float] = {}
        self._word_fp_cache: Dict[Tuple[int, int], Optional[np.ndarray]] = {}
        self._voice_sig_cache: Dict[Tuple[int, int], Tuple[Optional[np.ndarray], Optional[float]]] = {}
        self._dct_mat_20_12: Optional[np.ndarray] = None

        if wav_path and os.path.isfile(wav_path):
            try:
                wf = wave.open(wav_path, "rb")
                self._wf = wf
                self.sr = wf.getframerate()
                self.nch = wf.getnchannels()
                self.sw = wf.getsampwidth()
                self.nframes = wf.getnframes()
                if self.sr >= 8000 and self.nframes > 0 and self.sw in (1, 2, 4):
                    self.available = True
                    k = np.arange(2, 14, dtype=np.float32)[:, None]
                    n = np.arange(20, dtype=np.float32)[None, :]
                    self._dct_mat_20_12 = np.cos(math.pi / 20.0 * (n + 0.5) * k).astype(np.float32)
            except Exception:
                self.close()

    def close(self):
        if self._wf is not None:
            try:
                self._wf.close()
            except Exception:
                pass
            self._wf = None
        self.available = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _read_mono_slice(self, start_s: float, end_s: float, max_dur_s: float = 4.0) -> Optional[np.ndarray]:
        if not self.available or self._wf is None:
            return None
        s_s = max(0.0, float(start_s))
        e_s = max(s_s, float(end_s))
        if (e_s - s_s) > max_dur_s:
            e_s = s_s + max_dur_s
        i0 = max(0, min(self.nframes, int(round(s_s * self.sr))))
        i1 = max(i0, min(self.nframes, int(round(e_s * self.sr))))
        count = i1 - i0
        if count <= 0:
            return None
        try:
            self._wf.setpos(i0)
            raw = self._wf.readframes(count)
        except Exception:
            return None
        if not raw:
            return None
        if self.sw == 2:
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif self.sw == 4:
            arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            arr = np.frombuffer(raw, dtype=np.uint8).astype(np.float32) / 128.0 - 1.0
        if self.nch > 1:
            n_complete = (len(arr) // self.nch) * self.nch
            arr = arr[:n_complete].reshape(-1, self.nch).mean(axis=1)
        return arr

    def get_rms_db(self, start_s: float, end_s: float) -> Optional[float]:
        if not self.available:
            return None
        key = (int(round(start_s * 100)), int(round(end_s * 100)))
        if key in self._rms_cache:
            return self._rms_cache[key]
        arr = self._read_mono_slice(start_s, end_s, max_dur_s=2.5)
        if arr is None or len(arr) == 0:
            return None
        val = float(20.0 * np.log10(np.sqrt(np.mean(arr * arr) + 1e-12) + 1e-9))
        self._rms_cache[key] = val
        return val

    def _word_fingerprint(self, start_s: float, end_s: float) -> Optional[np.ndarray]:
        if not self.available:
            return None
        key = (int(round(start_s * 200)), int(round(end_s * 200)))
        if key in self._word_fp_cache:
            return self._word_fp_cache[key]
        arr = self._read_mono_slice(start_s, end_s, max_dur_s=1.5)
        if arr is None or len(arr) < 128:
            self._word_fp_cache[key] = None
            return None
        n_bands = 12
        slices = np.array_split(arr, 4)
        feats = []
        hi_freq = min(6000.0, self.sr / 2.0 - 1.0)
        edges = np.geomspace(100.0, max(300.0, hi_freq), n_bands + 1)
        for sl in slices:
            if len(sl) < 32:
                feats.extend([0.0] * n_bands)
                continue
            spec = np.abs(np.fft.rfft(sl * np.hanning(len(sl)))) ** 2
            freqs = np.fft.rfftfreq(len(sl), 1.0 / self.sr)
            for b in range(n_bands):
                m = (freqs >= edges[b]) & (freqs < edges[b + 1])
                v = float(np.mean(spec[m])) if np.any(m) else 1e-12
                feats.append(math.log10(v + 1e-12))
        vec = np.array(feats, dtype=np.float32)
        vec = vec - float(np.mean(vec))
        norm = float(np.linalg.norm(vec))
        out = (vec / norm) if norm > 1e-6 else None
        self._word_fp_cache[key] = out
        return out

    def word_acoustic_similarity(self, w1: dict, w2: dict) -> Optional[float]:
        if not self.available:
            return None
        s1, e1 = w1.get("start"), w1.get("end")
        s2, e2 = w2.get("start"), w2.get("end")
        if s1 is None or e1 is None or s2 is None or e2 is None:
            return None
        if (e1 - s1) < 0.08 or (e2 - s2) < 0.08:
            return None
        fp1 = self._word_fingerprint(s1, e1)
        fp2 = self._word_fingerprint(s2, e2)
        if fp1 is None or fp2 is None:
            return None
        return float(np.dot(fp1, fp2))

    def voice_signature(self, start_s: float, end_s: float) -> Tuple[Optional[np.ndarray], Optional[float]]:
        """
        Extracts volume-invariant & tilt-invariant MFCC (C2..C13) + lowpassed median voiced pitch F0 (Hz)
        for multi-speaker podcast protection. Cached per span.
        """
        if not self.available:
            return None, None
        key = (int(round(start_s * 50)), int(round(end_s * 50)))
        if key in self._voice_sig_cache:
            return self._voice_sig_cache[key]
        arr = self._read_mono_slice(start_s, end_s, max_dur_s=3.0)
        if arr is None or len(arr) < int(0.08 * self.sr):
            self._voice_sig_cache[key] = (None, None)
            return None, None

        frame = int(0.032 * self.sr)
        hop = frame // 2
        n_f = (len(arr) - frame) // hop + 1
        if n_f <= 0:
            self._voice_sig_cache[key] = (None, None)
            return None, None

        idxs = np.linspace(0, n_f - 1, min(n_f, 24), dtype=int)
        win = np.hanning(frame).astype(np.float32)
        freqs = np.fft.rfftfreq(frame, 1.0 / self.sr)
        hi_f = min(6500.0, self.sr / 2.0 - 1.0)
        edges = np.geomspace(85.0, max(400.0, hi_f), 21)
        masks = [(freqs >= edges[b]) & (freqs < edges[b + 1]) for b in range(20)]

        p_step = max(1, self.sr // 8000)
        sr_p = self.sr / p_step
        min_lag = max(2, int(sr_p / 360.0))
        max_lag = int(sr_p / 75.0)
        lp_kern = np.array([1, 2, 3, 4, 5, 4, 3, 2, 1], dtype=np.float32) / 25.0

        mfcc_rows = []
        f0_vals = []
        for fi in idxs:
            sl = arr[fi * hop : fi * hop + frame]
            rms = float(np.sqrt(np.mean(sl * sl)))
            if rms < 0.006:
                continue
            spec = np.abs(np.fft.rfft(sl * win)) ** 2
            log_mel = np.array(
                [math.log(float(np.mean(spec[m])) + 1e-12) if np.any(m) else -27.0 for m in masks],
                dtype=np.float32,
            )
            mfcc = self._dct_mat_20_12 @ log_mel
            mfcc_rows.append(mfcc)

            xd = sl[::p_step]
            if len(xd) > max_lag + 10:
                xd = np.convolve(xd - float(np.mean(xd)), lp_kern, mode="valid")
                xd = xd - float(np.mean(xd))
                corr = np.correlate(xd, xd, mode="full")[len(xd) - 1:]
                c0 = float(corr[0]) / len(xd)
                if c0 > 1e-9:
                    hi = min(len(corr) - 1, max_lag)
                    lags = np.arange(min_lag, hi, dtype=np.float32)
                    sub = corr[min_lag:hi] / np.maximum(1.0, (len(xd) - lags))
                    if len(sub) >= 3:
                        max_val = float(np.max(sub))
                        if max_val / c0 >= 0.45:
                            thresh_pk = 0.78 * max_val
                            chosen_off = int(np.argmax(sub))
                            for off in range(1, len(sub) - 1):
                                if sub[off] >= thresh_pk and sub[off] >= sub[off - 1] and sub[off] >= sub[off + 1]:
                                    chosen_off = off
                                    break
                            pk = min_lag + chosen_off
                            f0_vals.append(float(sr_p / pk))

        mfcc_vec = None
        if mfcc_rows:
            v = np.mean(np.array(mfcc_rows, dtype=np.float32), axis=0)
            norm = float(np.linalg.norm(v))
            if norm > 1e-6:
                mfcc_vec = v / norm
        f0_med = float(np.median(f0_vals)) if len(f0_vals) >= 2 else None
        self._voice_sig_cache[key] = (mfcc_vec, f0_med)
        return mfcc_vec, f0_med

    def is_different_speaker(self, span_a: Tuple[float, float], span_b: Tuple[float, float]) -> bool:
        """
        Returns True when acoustic formant timbre (MFCC C2..C13) and pitch (F0)
        strongly indicate two different speakers (podcast/interview echo guard).
        Ignores quiet off-mic takes (rms drop >= 6 dB) and same-speaker question intonation.
        """
        if not self.available:
            return False
        if (span_a[1] - span_a[0]) < 0.65 or (span_b[1] - span_b[0]) < 0.65:
            return False
        rms_a = self.get_rms_db(span_a[0], span_a[1])
        rms_b = self.get_rms_db(span_b[0], span_b[1])
        if rms_a is not None and rms_b is not None and (rms_a - rms_b) <= -6.0:
            return False
        m1, f1 = self.voice_signature(span_a[0], span_a[1])
        m2, f2 = self.voice_signature(span_b[0], span_b[1])
        if m1 is None or m2 is None:
            return False
        mfcc_cos = float(np.dot(m1, m2))
        if f1 is not None and f2 is not None and f1 > 0 and f2 > 0:
            semitones = abs(12.0 * math.log2(f1 / f2))
            if semitones >= 5.0 and mfcc_cos < 0.68:
                return True
            if semitones >= 7.5 and mfcc_cos < 0.74:
                return True
        if mfcc_cos < 0.18:
            return True
        return False


# =====================================================================
# 2. LANGUAGE-AGNOSTIC TOKEN SIMILARITY, MORPHOLOGY & PREFIX ENGINE
# =====================================================================

def _fold_str(s: str, fold_fn) -> str:
    return "".join(fold_fn(c) if c.isalpha() else c for c in s.lower())


def _is_cjk_token(s: str) -> bool:
    return any(0x2E80 <= ord(c) <= 0x9FFF or 0xAC00 <= ord(c) <= 0xD7AF for c in s)


def _common_prefix_len(a: str, b: str) -> int:
    lim = min(len(a), len(b))
    k = 0
    while k < lim and a[k] == b[k]:
        k += 1
    return k


def _is_aborted_prefix(a_tok: dict, b_tok: dict, df_counts: Counter) -> bool:
    """
    100% language-agnostic aborted spoken prefix detector (ZERO hardcoded word lists).
    Detects: exac->exactly, hol->holds, te->touched, con->config, prze->przejdziemy,
             niesam->niesamowite, einstel->einstellungen, etc.
    """
    af = a_tok["folded"]
    bf = b_tok["folded"]
    la, lb = len(af), len(bf)
    if la < 2 or lb < la + 2:
        return False
    if not bf.startswith(af):
        return False
    if a_tok["ends_dash"] or a_tok["starts_dash"] or a_tok["ends_ellipsis"]:
        return True
    if la >= 4:
        return True
    if a_tok["dur"] is not None and a_tok["dur"] <= 0.105 and (a_tok["pause_after"] >= 0.20 or a_tok["rel_db"] <= -4.0):
        return True
    if df_counts[af] == 1 and (la >= 3 or (a_tok["dur"] is not None and a_tok["dur"] <= 0.13)):
        return True
    return False


def _token_similarity(
    a_tok: dict,
    b_tok: dict,
    df_counts: Counter,
    acoustic: Optional[AcousticStreamReader] = None,
    allow_acoustic: bool = False,
) -> Tuple[float, str]:
    """
    5-channel language-agnostic similarity in [0.0, 1.0]:
      1. Exact / Unicode-folded exact (1.0)
      2. Morphological stem / inflection (0.86 - 0.90) - Polish/Slavic/German/Romance/English
      3. Aborted spoken prefix (0.86) - statistical hapax / acoustic cutoff, zero dictionary
      4. Fuzzy edit + phonetic skeleton (0.75 - 0.88)
      5. Acoustic waveform envelope confirmation (0.76 - 0.82) - rescues Whisper mishearings
    """
    fa, fb = a_tok["folded"], b_tok["folded"]
    if not fa or not fb:
        return 0.0, "none"
    if fa == fb:
        return 1.0, "exact"

    if _is_aborted_prefix(a_tok, b_tok, df_counts):
        return 0.86, "prefix"

    la, lb = len(fa), len(fb)
    max_l, min_l = max(la, lb), min(la, lb)

    lcp = _common_prefix_len(fa, fb)
    if min_l >= 4 and (max_l - min_l) <= 2 and lcp == min_l:
        return 0.90, "stem"
    if lcp >= 5 and (lcp / min_l) >= 0.72 and abs(la - lb) <= 4:
        return 0.86, "stem_flex"
    if min_l >= 2 and max_l <= 4 and lcp >= 2:
        sa = re.sub(r"(.)\1+", r"\1", fa)
        sb = re.sub(r"(.)\1+", r"\1", fb)
        if sa == sb:
            return 0.90, "elongated"

    ratio = 0.0
    if min_l >= 3 and (min_l / max_l) >= 0.55:
        shared_chars = len(set(fa) & set(fb))
        if shared_chars * 2 >= min_l:
            ratio = difflib.SequenceMatcher(None, fa, fb).ratio()
            if max_l >= 4 and abs(la - lb) <= 2 and ratio >= 0.75:
                return min(0.88, ratio), "fuzzy"
            if max_l >= 4 and ratio >= 0.55:
                ph_a = a_tok["phon"]
                ph_b = b_tok["phon"]
                if ph_a and ph_b and (
                    ph_a == ph_b
                    or (len(ph_a) >= 3 and len(ph_b) >= 3 and (ph_a.startswith(ph_b) or ph_b.startswith(ph_a)))
                ):
                    return 0.78, "phonetic"

    if allow_acoustic and acoustic is not None and acoustic.available:
        if min_l >= 3 and abs(la - lb) <= 2 and ratio >= 0.52:
            acos = acoustic.word_acoustic_similarity(a_tok, b_tok)
            if acos is not None:
                if acos >= 0.80 and ratio >= 0.52:
                    return 0.82, "acoustic"
                if acos >= 0.62 and ratio >= 0.60:
                    return 0.76, "acoustic"

    return 0.0, "none"


# =====================================================================
# 3. MAIN PURE STANDALONE V6.1 ENGINE (ZERO HARDCODED WORD LISTS)
# =====================================================================

STANDALONE_SENSITIVITY_PROFILES = {
    "conservative": {
        "retake_min_score": 0.74,
        "paraphrase_min_score": 0.78,
        "enable_abandoned": False,
        "max_tail_words": 4,
        "max_bridge_words": 8,
    },
    "balanced": {
        "retake_min_score": 0.62,
        "paraphrase_min_score": 0.64,
        "enable_abandoned": True,
        "max_tail_words": 7,
        "max_bridge_words": 16,
    },
    "aggressive": {
        "retake_min_score": 0.52,
        "paraphrase_min_score": 0.54,
        "enable_abandoned": True,
        "max_tail_words": 10,
        "max_bridge_words": 22,
    },
}


def analyze_standalone_v6(
    words_data: List[Dict[str, Any]],
    audio_path: Optional[str] = None,
    sensitivity: str = "balanced",
    algo_settings: Optional[Dict[str, Any]] = None,
    return_stats: bool = False,
):
    """
    Standalone v6.1 PURE Signal + Sequence Engine.
    100% language-agnostic (ZERO hardcoded word/phrase/slate/swear lists).

    INVARIANT (Point 8, Decisions 1A, 2A, 4A, 5A, 6A + v6.1 Pure):
    - Marks ONLY earlier failed takes/stutters/aborted tails/bridges/abandoned fragments as BLUE ('repeat');
      final keeper take remains clean.
    - Preserves manual color overrides ('bad', 'typo', 'custom_*'), fillers, hallucinations,
      [inaudible], and word locks while allowing post-Eraser ('normal') words to be re-marked.
    - Streaming WAV analysis uses O(1) RAM and gracefully falls back to text-only if WAV is missing.
    - 60-second Chaos Circuit Breaker + 45s/90w run cap prevent over-cutting chaotic recordings.

    Returns (words_data, blue_count) by default, or (words_data, blue_count, stats) when return_stats=True.
    """
    import algorithms

    empty_stats = {"blue_count": 0, "chaos_windows": 0, "podcast_blocks": 0, "acoustic_enabled": False}
    if not words_data:
        return (words_data, 0, empty_stats) if return_stats else (words_data, 0)

    algo_settings = algo_settings or {}
    sens_key = str(sensitivity or algo_settings.get("algo_standalone_sensitivity", "balanced") or "balanced").strip().lower()
    cfg = STANDALONE_SENSITIVITY_PROFILES.get(sens_key, STANDALONE_SENSITIVITY_PROFILES["balanced"])

    if audio_path is None and isinstance(words_data[0], dict):
        audio_path = words_data[0].get("meta_audio_path")

    # 1. Smart Reset of previous standalone marks (preserving manual overrides, fillers, hallucinations, inaudible)
    for w in words_data:
        if not isinstance(w, dict):
            continue
        if w.get("_is_hallucination") or w.get("type") in ("silence", "inaudible") or w.get("is_inaudible"):
            continue
        if w.get("is_filler"):
            continue
        if w.get("status") == "repeat" or w.get("algo_status") == "repeat":
            w["status"] = w.get("manual_status")
            w["selected"] = bool(w["status"]) and w["status"] != "normal"
            w["is_auto"] = False
            if w.get("algo_status") == "repeat":
                w["algo_status"] = None
            w.pop("algo_reason", None)

    # 2. Build enriched token flow (O(N), with per-word lexical/phonetic cache)
    flow: List[Dict[str, Any]] = []
    inaudible_after: set = set()
    fold_cache: Dict[str, str] = {}
    phon_cache: Dict[str, str] = {}
    fold_fn = algorithms.fold_base_letter

    for idx, w in enumerate(words_data):
        if not isinstance(w, dict):
            continue
        if w.get("type") == "silence":
            continue
        if w.get("type") == "inaudible" or w.get("is_inaudible"):
            if flow:
                inaudible_after.add(len(flow) - 1)
            continue
        if w.get("_is_hallucination"):
            continue

        raw_txt = str(w.get("text", "") or "").strip()
        clean_txt = re.sub(r"[^\w]", "", raw_txt).lower()
        if not clean_txt and not raw_txt:
            continue

        try:
            st = float(w["start"]) if w.get("start") is not None else None
        except (TypeError, ValueError):
            st = None
        try:
            en = float(w["end"]) if w.get("end") is not None else st
        except (TypeError, ValueError):
            en = st
        dur = max(0.01, en - st) if (st is not None and en is not None) else None

        folded = fold_cache.get(clean_txt)
        if folded is None:
            folded = _fold_str(clean_txt, fold_fn)
            fold_cache[clean_txt] = folded
        phon = phon_cache.get(folded)
        if phon is None:
            phon = algorithms.simplified_metaphone(folded)
            phon_cache[folded] = phon

        flow.append({
            "real_idx": idx,
            "raw": raw_txt,
            "clean": clean_txt,
            "folded": folded,
            "phon": phon,
            "is_cjk": _is_cjk_token(folded),
            "start": st,
            "end": en,
            "dur": dur,
            "prob": float(w.get("prob", w.get("probability", 1.0)) or 1.0),
            "is_filler": bool(w.get("is_filler")),
            "ends_sentence": algorithms.ends_sentence_punct(raw_txt),
            "ends_comma": raw_txt.endswith((",", ";", ":", "\u3001", "\uff0c")),
            "ends_question": raw_txt.rstrip("\"'”’)]}").endswith(("?", "\uff1f")),
            "ends_ellipsis": raw_txt.endswith("...") or raw_txt.endswith("\u2026"),
            "ends_dash": raw_txt.endswith(("-", "\u2013", "\u2014")),
            "starts_dash": raw_txt.startswith("-"),
            "pause_after": 0.0,
            "inaud_after": False,
            "rel_db": 0.0,
        })

    n = len(flow)
    if n == 0:
        return (words_data, 0, empty_stats) if return_stats else (words_data, 0)

    # Compute inter-word pauses & adaptive speaker median gap
    small_gaps = []
    for i in range(n - 1):
        flow[i]["inaud_after"] = (i in inaudible_after)
        if flow[i]["end"] is not None and flow[i + 1]["start"] is not None:
            g = max(0.0, flow[i + 1]["start"] - flow[i]["end"])
            flow[i]["pause_after"] = g
            if 0.005 <= g <= 0.45:
                small_gaps.append(g)
    flow[-1]["pause_after"] = 999.0
    median_gap = float(np.median(small_gaps)) if small_gaps else 0.06
    clause_pause_thr = max(0.38, min(0.70, median_gap * 4.5))

    # Pure Information-Theoretic Recording-Adaptive Weight (Zipf's Law of Abbreviation + Local IDF)
    # Works across ALL 99 Whisper languages with ZERO hardcoded word lists.
    df_counts = Counter(t["folded"] for t in flow if t["folded"])
    max_idf = math.log((n + 2.0) / 2.0)
    for t in flow:
        f = t["folded"]
        lf = len(f)
        df = df_counts[f]
        rel_freq = df / max(1, n)
        idf = math.log((n + 2.0) / (df + 1.0)) if f else 0.0
        idf_norm = (idf / max_idf) if max_idf > 1e-6 else 0.5

        if t["is_cjk"]:
            len_w = 0.45 if (lf == 1 and rel_freq >= 0.025) else 1.0
        else:
            if lf <= 1:
                len_w = 0.14
            elif lf == 2:
                len_w = 0.24
            elif lf == 3:
                len_w = 0.42
            elif lf == 4:
                len_w = 0.70
            else:
                len_w = 1.00

        if df >= 3 and rel_freq >= 0.015 and lf <= 4:
            freq_pen = 0.35
        elif df >= 4 and rel_freq >= 0.018:
            freq_pen = 0.48
        else:
            freq_pen = 1.0

        info_w = len_w * (0.45 + 0.95 * idf_norm) * freq_pen
        t["info_w"] = info_w
        t["is_glue"] = (info_w < 0.48) or (not t["is_cjk"] and lf <= 2 and df >= 2)

    # 3. Segment into Prosodic Clauses (Utterances)
    clauses: List[Dict[str, Any]] = []
    cur_start = 0
    for i in range(n):
        cur_len = i - cur_start + 1
        t_cur = flow[i]
        is_tiny_opener = (
            cur_len == 1
            and not t_cur["ends_sentence"]
            and not t_cur["ends_ellipsis"]
            and not t_cur["ends_dash"]
            and (t_cur["is_glue"] or (t_cur["ends_comma"] and len(t_cur["folded"]) <= 6))
        )
        split_here = False
        if i == n - 1:
            split_here = True
        elif t_cur["pause_after"] >= (0.85 if is_tiny_opener else clause_pause_thr):
            split_here = True
        elif t_cur["inaud_after"] and t_cur["pause_after"] >= 0.25:
            split_here = True
        elif t_cur["ends_sentence"]:
            split_here = True
        elif t_cur["ends_ellipsis"] and t_cur["pause_after"] >= 0.15:
            split_here = True

        if split_here:
            c_idx = len(clauses)
            c_toks = flow[cur_start : i + 1]
            last_t = c_toks[-1]
            c_start_s = next((x["start"] for x in c_toks if x["start"] is not None), 0.0)
            c_end_s = next((x["end"] for x in reversed(c_toks) if x["end"] is not None), c_start_s)
            ended_abrupt = bool(
                last_t["ends_ellipsis"]
                or last_t["ends_dash"]
                or (last_t["dur"] is not None and last_t["dur"] <= 0.11 and last_t["pause_after"] >= 0.35 and not last_t["ends_sentence"])
                or (last_t["is_glue"] and last_t["pause_after"] >= 0.45 and not last_t["ends_sentence"])
            )
            ended_clean = bool(last_t["ends_sentence"] and not ended_abrupt)
            has_inaud_or_filler = any(x["is_filler"] or x["inaud_after"] for x in c_toks)
            clauses.append({
                "cid": c_idx,
                "s": cur_start,
                "e": i,
                "len": (i - cur_start + 1),
                "start_s": c_start_s,
                "end_s": c_end_s,
                "pause_after": last_t["pause_after"],
                "ended_abrupt": ended_abrupt,
                "ended_clean": ended_clean,
                "ends_question": last_t["ends_question"],
                "has_inaud_or_filler": has_inaud_or_filler,
                "rms_db": None,
                "rel_db": 0.0,
            })
            for k in range(cur_start, i + 1):
                flow[k]["cid"] = c_idx
            cur_start = i + 1

    stats = {"blue_count": 0, "chaos_windows": 0, "podcast_blocks": 0, "acoustic_enabled": False}

    with AcousticStreamReader(audio_path) as acoustic:
        stats["acoustic_enabled"] = acoustic.available

        if acoustic.available:
            for cl in clauses:
                cl["rms_db"] = acoustic.get_rms_db(cl["start_s"], cl["end_s"])
            valid_rms = [cl["rms_db"] for cl in clauses if cl["rms_db"] is not None and cl["rms_db"] > -75.0]
            global_med = float(np.median(valid_rms)) if valid_rms else -35.0
            left = 0
            right = 0
            m_cl = len(clauses)
            for cl in clauses:
                t_mid = cl["start_s"]
                while left < m_cl and clauses[left]["start_s"] < t_mid - 30.0:
                    left += 1
                while right < m_cl and clauses[right]["start_s"] <= t_mid + 30.0:
                    right += 1
                loc = [clauses[k]["rms_db"] for k in range(left, right) if clauses[k]["rms_db"] is not None and clauses[k]["rms_db"] > -75.0]
                base_db = float(np.median(loc)) if len(loc) >= 5 else global_med
                if cl["rms_db"] is not None:
                    cl["rel_db"] = cl["rms_db"] - base_db
                    for k in range(cl["s"], cl["e"] + 1):
                        flow[k]["rel_db"] = cl["rel_db"]

        candidates: List[Dict[str, Any]] = []

        def _time_gap(idx_a: int, idx_b: int) -> float:
            ea = flow[idx_a]["end"]
            sb = flow[idx_b]["start"]
            if ea is None or sb is None:
                return 0.0
            return max(0.0, sb - ea)

        def _check_podcast_block(s1: int, e1: int, s2: int, e2: int) -> bool:
            if not acoustic.available:
                return False
            t1a, t1b = flow[s1]["start"], flow[e1]["end"]
            t2a, t2b = flow[s2]["start"], flow[e2]["end"]
            if None in (t1a, t1b, t2a, t2b):
                return False
            if acoustic.is_different_speaker((t1a, t1b), (t2a, t2b)):
                stats["podcast_blocks"] += 1
                return True
            return False

        def _is_unstable_bridge_clauses(c_from: int, c_to_excl: int, strong_restart: bool) -> bool:
            if c_from >= c_to_excl:
                return False
            n_br_c = c_to_excl - c_from
            total_w = sum(clauses[k]["len"] for k in range(c_from, c_to_excl))
            if total_w <= 0 or total_w > cfg["max_bridge_words"]:
                return False
            unstable_cnt = 0
            all_short = True
            for k in range(c_from, c_to_excl):
                ck = clauses[k]
                if ck["len"] > 8:
                    all_short = False
                is_u = (
                    ck["ended_abrupt"]
                    or ck["has_inaud_or_filler"]
                    or ck["rel_db"] <= -3.8
                    or ck["ends_question"]
                    or ck["len"] <= 2
                )
                if is_u:
                    unstable_cnt += 1
            if unstable_cnt == n_br_c:
                return True
            first_br = clauses[c_from]
            first_br_is_clean_cont = (
                first_br["ended_clean"]
                and not first_br["has_inaud_or_filler"]
                and first_br["rel_db"] > -3.8
                and bool(flow[first_br["s"]]["raw"] and flow[first_br["s"]]["raw"][0].islower())
            )
            if first_br_is_clean_cont:
                return False
            if strong_restart and all_short and (unstable_cnt >= 1 or total_w <= 8):
                return True
            return False

        # ------------------------------------------------------------------
        # PASS 1: Micro-Disfluencies (100% Language-Free Geometry & Acoustics)
        # ------------------------------------------------------------------
        for i in range(n):
            t = flow[i]
            # 1A. Trailing dash cutoff ("archit-", "prze-")
            if t["ends_dash"] and t["folded"]:
                candidates.append({"s": i, "e": i, "kind": "repeat", "score": 0.96, "reason": "dash_cutoff", "target_s": i + 1})

            # 1B. Leading-hyphen stutter ("th -th -this", "s -s", "I -I", "E -he -he -he")
            if t["starts_dash"] and t["folded"]:
                prev_match = (i > 0) and (
                    flow[i - 1]["folded"] == t["folded"]
                    or _is_aborted_prefix(flow[i - 1], t, df_counts)
                )
                next_match = (i + 1 < n) and (
                    flow[i + 1]["folded"] == t["folded"]
                    or _is_aborted_prefix(t, flow[i + 1], df_counts)
                )
                if prev_match and next_match:
                    candidates.append({"s": i - 1, "e": i, "kind": "repeat", "score": 0.95, "reason": "hyphen_stutter", "target_s": i + 1})
                elif prev_match:
                    if df_counts[t["folded"]] <= 2 and len(t["folded"]) <= 2 and not t["is_cjk"]:
                        candidates.append({"s": i - 1, "e": i, "kind": "repeat", "score": 0.94, "reason": "hyphen_stutter", "target_s": i + 1})
                    else:
                        candidates.append({"s": i - 1, "e": i - 1, "kind": "repeat", "score": 0.94, "reason": "hyphen_stutter", "target_s": i})
                elif next_match:
                    candidates.append({"s": i, "e": i, "kind": "repeat", "score": 0.94, "reason": "hyphen_stutter", "target_s": i + 1})

            # 1C. Ellipsis cutoff ("Log... Look", "s... świat", "z… źródło", "prze... przejdziemy", "Too much... To match")
            if t["ends_ellipsis"] and t["folded"] and i + 1 < n:
                t_next = flow[i + 1]
                p_next = _time_gap(i, i + 1)
                if p_next <= 3.0 and t_next["folded"]:
                    f0 = t["folded"][0]
                    f1 = t_next["folded"][0]
                    sim_1, _ = _token_similarity(t, t_next, df_counts, acoustic, allow_acoustic=True)
                    is_single_letter_stutter = (len(t["folded"]) == 1 and not t["is_cjk"] and len(t_next["folded"]) >= 3)
                    if sim_1 >= 0.74 or (f0 == f1 and (not t["is_glue"] or is_single_letter_stutter or t["folded"] == t_next["folded"])):
                        if i > 0 and i + 2 < n:
                            s_prev, _ = _token_similarity(flow[i - 1], t_next, df_counts, acoustic, allow_acoustic=True)
                            s_curr, _ = _token_similarity(t, flow[i + 2], df_counts, acoustic, allow_acoustic=True)
                            if s_prev >= 0.85 and (s_curr >= 0.72 or f0 == flow[i + 2]["folded"][:1]):
                                candidates.append({"s": i - 1, "e": i, "kind": "repeat", "score": 0.92, "reason": "ellipsis_pair", "target_s": i + 1})
                                continue
                        candidates.append({"s": i, "e": i, "kind": "repeat", "score": 0.88, "reason": "ellipsis_cutoff", "target_s": i + 1})
                    elif i + 2 < n and t_next["is_glue"] and _time_gap(i, i + 2) <= 2.5:
                        t2 = flow[i + 2]
                        if not t2["is_glue"] and t2["folded"]:
                            sim_2, _ = _token_similarity(t, t2, df_counts, acoustic, allow_acoustic=True)
                            if sim_2 >= 0.74 or (len(t["folded"]) >= 2 and t2["folded"].startswith(t["folded"][:2])):
                                if i > 0 and _token_similarity(flow[i - 1], t_next, df_counts)[0] >= 0.85:
                                    candidates.append({"s": i - 1, "e": i, "kind": "repeat", "score": 0.90, "reason": "ellipsis_pair", "target_s": i + 1})
                                else:
                                    candidates.append({"s": i, "e": i, "kind": "repeat", "score": 0.84, "reason": "ellipsis_cutoff", "target_s": i + 2})
                    if len(t["folded"]) <= 4 and df_counts[t["folded"]] == 1 and i >= 2 and p_next >= 0.5:
                        if flow[i - 2]["folded"] == t_next["folded"] and flow[i - 1]["is_glue"]:
                            candidates.append({"s": i - 2, "e": i, "kind": "repeat", "score": 0.88, "reason": "ellipsis_clause_restart", "target_s": i + 1})

            # 1D. Direct 1-word stutter ("to to", "to... to", "I I")
            if i + 1 < n and t["folded"] and t["folded"] == flow[i + 1]["folded"]:
                if not t["ends_sentence"] and _time_gap(i, i + 1) <= 3.0:
                    candidates.append({"s": i, "e": i, "kind": "repeat", "score": 0.93, "reason": "stutter_1w", "target_s": i + 1})

            # 1E. Immediate back-to-back phrase restart (gap == 0, 2..4 words)
            for L in (4, 3, 2):
                if i + 2 * L <= n and _time_gap(i + L - 1, i + L) <= 3.5:
                    f_a0 = flow[i]["folded"]
                    f_b0 = flow[i + L]["folded"]
                    if f_a0 != f_b0 and f_a0[:2] != f_b0[:2]:
                        continue
                    if L == 2 and flow[i + L - 1]["ends_sentence"]:
                        continue
                    all_ok = True
                    for k in range(L):
                        if flow[i + k]["folded"] == flow[i + L + k]["folded"]:
                            continue
                        sim_k, _ = _token_similarity(flow[i + k], flow[i + L + k], df_counts, acoustic, allow_acoustic=(k == L - 1))
                        if sim_k < 0.85:
                            all_ok = False
                            break
                    if all_ok:
                        if not _check_podcast_block(i, i + L - 1, i + L, i + 2 * L - 1):
                            candidates.append({"s": i, "e": i + L - 1, "kind": "repeat", "score": 0.95, "reason": "exact_restart", "target_s": i + L})
                        break

            # 1F. Immediate repeated-frame aborted-prefix chain
            for step in (2, 3):
                j = i + step
                if j + 1 < n and _time_gap(j - 1, j) <= 2.5:
                    if flow[i]["folded"] == flow[j]["folded"]:
                        frame_eq = 1
                        if step == 3 and j + 2 < n and flow[i + 1]["folded"] == flow[j + 1]["folded"]:
                            frame_eq = 2
                        inter_ok = True
                        prefix_hits = 0
                        for off in range(1, step):
                            t_mid = flow[i + off]
                            fm = t_mid["folded"]
                            matched_mid = False
                            for look_k in range(j + 1, min(n, j + 7)):
                                fk = flow[look_k]["folded"]
                                min_pref = 1 if (frame_eq >= 2 and off == step - 1) else 2
                                is_strict_pref = (
                                    len(fm) >= min_pref
                                    and len(fk) >= len(fm) + 2
                                    and fk.startswith(fm)
                                    and (min_pref == 1 or df_counts[fm] <= 2 or len(fm) >= 3 or flow[look_k - 1]["folded"] == flow[i + off - 1]["folded"])
                                )
                                if fm == fk or is_strict_pref or _is_aborted_prefix(t_mid, flow[look_k], df_counts):
                                    matched_mid = True
                                    if is_strict_pref or _is_aborted_prefix(t_mid, flow[look_k], df_counts):
                                        prefix_hits += 1
                                    break
                            if not matched_mid:
                                inter_ok = False
                                break
                        if inter_ok and prefix_hits >= 1:
                            candidates.append({"s": i, "e": j - 1, "kind": "repeat", "score": 0.94, "reason": "prefix_stutter_chain", "target_s": j})

        # ------------------------------------------------------------------
        # PASS 2: Banded Smith-Waterman DNA Tandem Repeat Finder + Pure Bridge/Tail Absorption
        # ------------------------------------------------------------------
        MAX_LOOK_WORDS = int(algo_settings.get("algo_retake_lookahead", 65))
        MAX_LOOK_SECS = 45.0

        inv_index: Dict[str, List[int]] = defaultdict(list)
        for i, t in enumerate(flow):
            if t["folded"]:
                inv_index["w:" + t["folded"]].append(i)
                if not t["is_glue"] and len(t["phon"]) >= 2:
                    inv_index["p:" + t["phon"]].append(i)
                if not t["is_glue"] and len(t["folded"]) >= 4:
                    inv_index["pre:" + t["folded"][:4]].append(i)

        def _banded_sw_align(i0: int, j0: int) -> Tuple[int, int, int, int, float, int]:
            max_i = min(j0, i0 + 24)
            max_j = min(n, j0 + 26)
            ci, cj = i0, j0
            best_i, best_j = i0, j0
            matched_total = 0
            matched_content = 0
            matched_info_w = 0.0
            exact_matches = 0
            mismatches = 0

            while ci < max_i and cj < max_j:
                if flow[ci]["is_filler"] and ci > i0:
                    ci += 1
                    continue
                if flow[cj]["is_filler"] and cj > j0:
                    cj += 1
                    continue
                if ci + 1 < max_i and _is_aborted_prefix(flow[ci], flow[ci + 1], df_counts) and flow[ci + 1]["folded"] == flow[cj]["folded"]:
                    ci += 1
                    continue
                sim, kind = _token_similarity(flow[ci], flow[cj], df_counts, acoustic, allow_acoustic=(matched_total >= 1))
                if sim >= 0.74:
                    matched_total += 1
                    if kind in ("exact", "stem", "stem_flex", "elongated"):
                        exact_matches += 1
                    if not flow[ci]["is_glue"] and not flow[cj]["is_glue"]:
                        matched_content += 1
                    matched_info_w += sim * min(flow[ci]["info_w"], flow[cj]["info_w"])
                    ci += 1
                    cj += 1
                    best_i, best_j = ci, cj
                else:
                    max_mm = 1 if matched_total < 4 else 2
                    if mismatches >= max_mm:
                        break
                    recovered = False
                    if ci + 1 < max_i and cj + 1 < max_j:
                        s11, _ = _token_similarity(flow[ci + 1], flow[cj + 1], df_counts, acoustic, allow_acoustic=(matched_total >= 2))
                        if s11 >= 0.76:
                            ci += 1
                            cj += 1
                            mismatches += 1
                            recovered = True
                    if not recovered and cj + 1 < max_j:
                        s01, _ = _token_similarity(flow[ci], flow[cj + 1], df_counts, acoustic, allow_acoustic=(matched_total >= 2))
                        if s01 >= 0.78:
                            cj += 1
                            mismatches += 1
                            recovered = True
                    if not recovered and ci + 1 < max_i:
                        s10, _ = _token_similarity(flow[ci + 1], flow[cj], df_counts, acoustic, allow_acoustic=(matched_total >= 2))
                        if s10 >= 0.78:
                            ci += 1
                            mismatches += 1
                            recovered = True
                    if not recovered and matched_total >= 3 and cj + 2 < max_j:
                        s02, _ = _token_similarity(flow[ci], flow[cj + 2], df_counts, acoustic, allow_acoustic=False)
                        if s02 >= 0.85:
                            cj += 2
                            mismatches += 1
                            recovered = True
                    if not recovered:
                        break
            return best_i, best_j, matched_total, matched_content, matched_info_w, exact_matches

        visited_anchors = set()
        for i in range(n):
            t = flow[i]
            if not t["folded"] or t["ends_dash"]:
                continue
            cand_js = set()
            keys = ["w:" + t["folded"]]
            if not t["is_glue"] and len(t["phon"]) >= 2:
                keys.append("p:" + t["phon"])
            if not t["is_glue"] and len(t["folded"]) >= 4:
                keys.append("pre:" + t["folded"][:4])
            for ky in keys:
                lst = inv_index.get(ky)
                if not lst:
                    continue
                lo, hi = 0, len(lst)
                while lo < hi:
                    mid = (lo + hi) // 2
                    if lst[mid] <= i:
                        lo = mid + 1
                    else:
                        hi = mid
                steps = 0
                for pos in range(lo, len(lst)):
                    j = lst[pos]
                    if j - i > MAX_LOOK_WORDS or steps >= 14:
                        break
                    if _time_gap(i, j) > MAX_LOOK_SECS:
                        break
                    cand_js.add(j)
                    steps += 1

            for j in sorted(cand_js):
                if (i, j) in visited_anchors:
                    continue
                if i + 1 < j and j + 1 < n:
                    f_i1 = flow[i + 1]["folded"]
                    f_j1 = flow[j + 1]["folded"]
                    quick_ok = (f_i1 == f_j1)
                    if not quick_ok and (j + 2 < n and f_i1 == flow[j + 2]["folded"]):
                        quick_ok = True
                    if not quick_ok and (i + 2 < j and flow[i + 2]["folded"] == f_j1):
                        quick_ok = True
                    if not quick_ok and (i + 2 < j and j + 2 < n and flow[i + 2]["folded"] == flow[j + 2]["folded"]):
                        quick_ok = True
                    if not quick_ok and (f_i1[:1] == f_j1[:1] or (len(flow[i + 1]["phon"]) >= 2 and flow[i + 1]["phon"][:2] == flow[j + 1]["phon"][:2])):
                        if _token_similarity(flow[i + 1], flow[j + 1], df_counts)[0] >= 0.74:
                            quick_ok = True
                    if not quick_ok:
                        continue

                best_i, best_j, m_tot, m_cont, m_info, m_exact = _banded_sw_align(i, j)
                if m_tot < 2:
                    continue
                for k in range(1, min(best_i - i, best_j - j)):
                    visited_anchors.add((i + k, j + k))

                gap_words = j - best_i
                pause_s = _time_gap(best_i - 1, j)

                if m_cont == 0:
                    if m_tot >= 5 and m_exact >= 5 and gap_words <= 18 and pause_s <= 18.0:
                        pass
                    elif m_tot == 4 and m_exact >= 4 and gap_words <= 6 and pause_s <= 8.0:
                        pass
                    elif m_tot == 3 and m_exact >= 3 and gap_words <= 2 and pause_s <= 4.0:
                        pass
                    else:
                        continue
                if m_tot == 2 and m_cont < 1:
                    continue
                if m_tot == 2 and (gap_words > 4 or pause_s > 4.5):
                    continue
                if m_tot == 3 and (gap_words > 12 or pause_s > 12.0):
                    continue
                if m_tot >= 4 and pause_s > 30.0:
                    continue

                c_i = flow[i]["cid"]
                c_bi = flow[best_i - 1]["cid"]
                c_j = flow[j]["cid"]
                take1_clause = clauses[c_bi]
                take2_clause = clauses[c_j]
                gap_has_clean_sent = any(flow[k]["ends_sentence"] for k in range(best_i, j))
                take1_clean_end = bool(
                    take1_clause["ended_clean"]
                    or any(flow[k]["ends_sentence"] for k in range(i, best_i))
                    or gap_has_clean_sent
                )

                def _is_near_clause_start(tok_idx: int, cl_s: int) -> bool:
                    if tok_idx == cl_s:
                        return True
                    if tok_idx == cl_s + 1:
                        prev_t = flow[cl_s]
                        return bool(prev_t["is_glue"] or (prev_t["ends_comma"] and len(prev_t["folded"]) <= 6))
                    return False

                i_at_clause_start = _is_near_clause_start(i, clauses[c_i]["s"])
                j_at_clause_start = _is_near_clause_start(j, take2_clause["s"])
                take2_has_new_lead = (
                    j > take2_clause["s"]
                    and not flow[take2_clause["s"]]["ends_comma"]
                    and (not flow[take2_clause["s"]]["is_glue"] or (j - take2_clause["s"]) >= 2)
                )

                if m_cont == 1 and gap_has_clean_sent and not i_at_clause_start and gap_words >= 4:
                    continue

                bridge_unstable = False
                if c_j > c_bi + 1:
                    bridge_unstable = _is_unstable_bridge_clauses(
                        c_bi + 1, c_j, strong_restart=(m_tot >= 4 or take1_clause["ended_abrupt"])
                    )
                elif 0 < gap_words <= cfg["max_bridge_words"] and c_j > c_bi:
                    bridge_unstable = bool(take1_clause["ended_abrupt"] and (m_tot >= 4 or m_exact >= 4))

                score = 0.0
                score += min(0.55, 0.22 * m_info)
                score += 0.26 if (m_cont == 0 and m_tot >= 5 and m_exact >= 5) else 0.0
                score += 0.14 if m_tot >= 4 else (0.08 if m_tot == 3 else 0.0)
                if gap_words == 0:
                    score += 0.18
                elif gap_words <= 3:
                    score += 0.10
                elif gap_words <= 6:
                    score += 0.04
                else:
                    score -= 0.02 * (gap_words - 6)

                if take1_clause["ended_abrupt"]:
                    score += 0.18
                if i_at_clause_start and j_at_clause_start:
                    score += 0.12
                if take2_clause["len"] > (best_i - i) + 2:
                    score += 0.08
                if take1_clause["rel_db"] <= -4.5:
                    score += 0.10
                if bridge_unstable:
                    score += 0.18

                # Pure False-Positive Shields (Zero word lists)
                if take1_clean_end and m_tot <= 3 and not take1_clause["ended_abrupt"] and not bridge_unstable:
                    score -= 0.26
                if take1_clean_end and take2_has_new_lead and m_tot <= 4 and not bridge_unstable:
                    score -= 0.34
                if take1_clean_end and not j_at_clause_start and m_tot <= 4 and not bridge_unstable:
                    score -= 0.26
                if not i_at_clause_start and not j_at_clause_start and gap_words > 2 and m_tot <= 3 and not bridge_unstable:
                    score -= 0.22
                if flow[best_i - 1]["ends_question"] and m_tot <= 3:
                    score -= 0.30
                if c_i == c_j and gap_words >= 3 and m_tot <= 3:
                    score -= 0.24
                # Same pause-free sentence with a comma subclause in the gap
                # (e.g. "To nie jest trudne, bo to nie jest żaden problem.")
                if c_i == c_j and gap_words >= 1 and m_tot <= 3 and m_cont <= 1 and any(flow[k]["ends_comma"] for k in range(best_i - 1, j)):
                    score -= 0.30

                if score < cfg["retake_min_score"]:
                    continue

                if _check_podcast_block(i, best_i - 1, j, best_j - 1):
                    continue

                cut_s = i
                cut_e = best_i - 1

                same_clause = (c_bi == c_j)
                max_safe_end = (j - 1) if same_clause else (take2_clause["s"] - 1)

                c_start_i = clauses[c_i]["s"]
                if c_start_i < i:
                    if bridge_unstable and (i - c_start_i) <= 4:
                        if all(flow[k]["is_glue"] or (flow[k]["ends_comma"] and len(flow[k]["folded"]) <= 6) for k in range(c_start_i, i)):
                            cut_s = c_start_i
                    elif (i - c_start_i) <= 2:
                        if all(flow[k]["is_glue"] or (flow[k]["ends_comma"] and len(flow[k]["folded"]) <= 6) for k in range(c_start_i, i)):
                            if j_at_clause_start or flow[c_start_i]["pause_after"] < 0.35:
                                cut_s = c_start_i

                tail_len = max_safe_end - best_i + 1
                max_tail_allow = cfg["max_bridge_words"] if bridge_unstable else cfg["max_tail_words"]
                if 0 < tail_len <= max_tail_allow:
                    tail_toks = flow[best_i : max_safe_end + 1]
                    tail_last = tail_toks[-1]
                    tail_abrupt = (
                        tail_last["ends_ellipsis"]
                        or tail_last["ends_dash"]
                        or tail_last["starts_dash"]
                        or (tail_last["dur"] is not None and tail_last["dur"] <= 0.14)
                        or tail_last["is_glue"]
                        or tail_last["is_filler"]
                        or tail_last["ends_comma"]
                    )
                    tail_off_mic = False
                    if acoustic.available and tail_toks[0]["start"] is not None and tail_last["end"] is not None:
                        t_rms = acoustic.get_rms_db(tail_toks[0]["start"], tail_last["end"])
                        if t_rms is not None and (t_rms - (take1_clause["rms_db"] or t_rms)) <= -4.0:
                            tail_off_mic = True
                    tail_same_clause = (flow[best_i]["cid"] == c_bi) and (tail_len <= 4)
                    if (
                        bridge_unstable
                        or tail_abrupt
                        or tail_off_mic
                        or (tail_same_clause and j_at_clause_start)
                        or (tail_len <= 3 and m_tot >= 3)
                    ):
                        tail_clean_sents = sum(1 for x in tail_toks if x["ends_sentence"])
                        if bridge_unstable or tail_clean_sents == 0 or tail_len <= 4 or tail_off_mic:
                            cut_e = max_safe_end

                if cut_e >= j:
                    cut_e = j - 1
                if cut_s <= cut_e:
                    candidates.append({
                        "s": cut_s,
                        "e": cut_e,
                        "kind": "repeat",
                        "score": min(1.0, score),
                        "reason": "sw_retake",
                        "target_s": j if same_clause else take2_clause["s"],
                    })

        # ------------------------------------------------------------------
        # PASS 3: Utterance-Level Paraphrase Retakes & Pure Interregnum Bridges
        # ------------------------------------------------------------------
        m_cl = len(clauses)
        cl_content: List[List[Dict[str, Any]]] = []
        cl_keys: List[set] = []
        for cl in clauses:
            c_cont = [flow[k] for k in range(cl["s"], cl["e"] + 1) if not flow[k]["is_glue"]]
            cl_content.append(c_cont)
            ks = set()
            for x in c_cont:
                f = x["folded"]
                if f:
                    ks.add(f)
                    if len(f) >= 3:
                        ks.add("p3:" + f[:3])
                    if len(f) >= 4:
                        ks.add("s3:" + f[-3:])
                if len(x["phon"]) >= 2:
                    ks.add("ph:" + x["phon"])
            cl_keys.append(ks)

        for a in range(m_cl):
            ca = clauses[a]
            if ca["len"] < 3 or ca["len"] > 26:
                continue
            content_a = cl_content[a]
            if not content_a:
                continue
            toks_a = flow[ca["s"] : ca["e"] + 1]
            keys_a = cl_keys[a]

            for b in range(a + 1, min(m_cl, a + 8)):
                cb = clauses[b]
                if cb["start_s"] - ca["end_s"] > 35.0 or (cb["s"] - ca["e"]) > 38:
                    break
                if cb["len"] < 3:
                    continue
                content_b = cl_content[b]
                if not content_b:
                    continue
                toks_b = flow[cb["s"] : cb["e"] + 1]

                if not (keys_a & cl_keys[b]):
                    if not acoustic.available:
                        continue
                    fast_open = any(ta["folded"] == tb["folded"] for ta in toks_a[:3] for tb in toks_b[:4])
                    if not fast_open:
                        continue

                used_b = set()
                matched_w = 0.0
                matched_cnt = 0
                for ta in content_a:
                    best_sim = 0.0
                    best_k = -1
                    for kb, tb in enumerate(content_b):
                        if kb in used_b:
                            continue
                        sim, _ = _token_similarity(ta, tb, df_counts, acoustic, allow_acoustic=True)
                        if sim > best_sim:
                            best_sim = sim
                            best_k = kb
                    if best_sim >= 0.74 and best_k >= 0:
                        used_b.add(best_k)
                        matched_cnt += 1
                        matched_w += best_sim * ta["info_w"]

                total_w_a = sum(x["info_w"] for x in content_a)
                if matched_cnt < 2:
                    last_a = toks_a[-1]
                    if not (
                        matched_cnt == 1
                        and ca["len"] <= 6
                        and (last_a["ends_ellipsis"] or last_a["ends_dash"])
                        and matched_w >= 0.85
                    ):
                        continue
                overlap_a = matched_w / max(1e-6, total_w_a)

                open_hits = 0
                for ta in toks_a[:3]:
                    if any(_token_similarity(ta, tb, df_counts)[0] >= 0.85 for tb in toks_b[:4]):
                        open_hits += 1

                if open_hits == 0 and (matched_cnt < 3 or overlap_a < 0.65):
                    continue

                sent_closed_between = any(clauses[k]["ended_clean"] for k in range(a, b))
                if ca["ended_clean"] and cb["len"] < ca["len"] and overlap_a < 0.75:
                    continue
                if ca["ended_clean"] and cb["ended_clean"] and open_hits >= 2 and overlap_a < 0.62:
                    continue
                if sent_closed_between and not toks_b[0]["ends_comma"] and not any(_token_similarity(toks_b[0], ta, df_counts)[0] >= 0.80 for ta in toks_a[:3]) and overlap_a < 0.75:
                    continue

                p_score = 0.55 * overlap_a + 0.10 * min(3, open_hits)
                if ca["ended_abrupt"]:
                    p_score += 0.18
                if cb["len"] >= ca["len"]:
                    p_score += 0.08
                if ca["rel_db"] <= -4.5:
                    p_score += 0.08
                if b - a > 1:
                    p_score -= 0.04 * (b - a - 1)

                if p_score < cfg["paraphrase_min_score"]:
                    continue

                if _check_podcast_block(ca["s"], ca["e"], cb["s"], cb["e"]):
                    continue

                cut_e = ca["e"]
                if b > a + 1:
                    last_br_idx = b - 1
                    last_br = clauses[last_br_idx]
                    br_end_c = b
                    cb_starts_lower = bool(toks_b[0]["raw"] and toks_b[0]["raw"][0].islower())
                    last_br_matches_prev_head = (
                        a > 0
                        and clauses[a - 1]["len"] <= 2
                        and last_br["len"] <= 3
                        and flow[last_br["s"]]["folded"] == flow[clauses[a - 1]["s"]]["folded"]
                    )
                    last_br_is_take2_head = (
                        (last_br["len"] <= 2 and flow[last_br["s"]]["folded"] == toks_a[0]["folded"])
                        or last_br_matches_prev_head
                        or (
                            cb_starts_lower
                            and not last_br["ended_abrupt"]
                            and not last_br["ended_clean"]
                            and last_br["len"] <= 3
                            and bool(flow[last_br["s"]]["raw"] and flow[last_br["s"]]["raw"][0].isupper())
                        )
                    )
                    if last_br_is_take2_head:
                        br_end_c = last_br_idx
                    if br_end_c > a + 1:
                        strong_paraphrase = (overlap_a >= 0.65 and open_hits >= 1) or ca["ended_abrupt"]
                        if _is_unstable_bridge_clauses(a + 1, br_end_c, strong_restart=strong_paraphrase):
                            cut_e = clauses[br_end_c]["s"] - 1

                candidates.append({
                    "s": ca["s"],
                    "e": cut_e,
                    "kind": "repeat",
                    "score": min(0.95, p_score),
                    "reason": "paraphrase_retake",
                    "target_s": cb["s"],
                })
                break

        # ------------------------------------------------------------------
        # PASS 4: Pure Abandoned Unfinished Fragments (ZERO Word Lists)
        # ------------------------------------------------------------------
        if cfg["enable_abandoned"]:
            for a in range(m_cl - 1):
                ca = clauses[a]
                cb = clauses[a + 1]
                if not (1 <= ca["len"] <= 8):
                    continue
                last_t = flow[ca["e"]]
                next_first = flow[cb["s"]]
                if not last_t["ends_ellipsis"]:
                    continue
                is_clipped_hapax = (not last_t["is_cjk"] and len(last_t["folded"]) <= 4 and df_counts[last_t["folded"]] == 1)
                is_glue_dangler = (last_t["is_glue"] and (last_t["is_cjk"] or len(last_t["folded"]) <= 4))
                if not (is_clipped_hapax or is_glue_dangler):
                    continue
                fresh_restart = bool(
                    (next_first["raw"] and next_first["raw"][0].isupper())
                    or (next_first["is_cjk"] and ca["pause_after"] >= 1.2)
                )
                if (ca["pause_after"] >= 0.90 or last_t["inaud_after"]) and fresh_restart:
                    single_clipped = (ca["len"] == 1 and is_clipped_hapax and not last_t["is_glue"] and (last_t["dur"] is None or last_t["dur"] <= 0.14))
                    if ca["len"] >= 2 or single_clipped:
                        candidates.append({
                            "s": ca["s"],
                            "e": ca["e"],
                            "kind": "repeat",
                            "score": 0.72,
                            "reason": "abandoned_fragment",
                            "target_s": cb["s"],
                        })

        # ------------------------------------------------------------------
        # PASS 5: Global Resolution + 4-Stage Chaos Circuit Breaker
        # ------------------------------------------------------------------
        tok_best: List[Optional[Dict[str, Any]]] = [None] * n
        candidates.sort(key=lambda c: (c["score"], c["e"] - c["s"]), reverse=True)

        for cand in candidates:
            cs, ce = max(0, cand["s"]), min(n - 1, cand["e"])
            if cs > ce:
                continue
            if flow[cs]["start"] is not None and flow[ce]["end"] is not None:
                if (flow[ce]["end"] - flow[cs]["start"]) > 45.0:
                    continue
            for k in range(cs, ce + 1):
                cur = tok_best[k]
                if cur is None or cand["score"] > cur["score"]:
                    tok_best[k] = cand

        # 5B. Hard Keeper Guarantee: never allow a contiguous marked run to eat > 45s or > 90 words
        run_s = None
        for i in range(n + 1):
            is_m = (i < n and tok_best[i] is not None)
            if is_m and run_s is None:
                run_s = i
            elif not is_m and run_s is not None:
                run_e = i - 1
                span_s = (
                    (flow[run_e]["end"] - flow[run_s]["start"])
                    if (flow[run_s]["start"] is not None and flow[run_e]["end"] is not None)
                    else 0.0
                )
                if span_s > 45.0 or (run_e - run_s + 1) > 90:
                    for k in range(run_s, run_e + 1):
                        if tok_best[k]["score"] < 0.90:
                            tok_best[k] = None
                run_s = None

        # 5C. Sliding 60-Second Chaos Circuit Breaker
        STRICT_SAFE_REASONS = {"dash_cutoff", "hyphen_stutter", "stutter_1w"}
        w_left = 0
        for w_right in range(n):
            t_r = flow[w_right]["start"]
            if t_r is None:
                continue
            while w_left < w_right and flow[w_left]["start"] is not None and (t_r - flow[w_left]["start"]) > 60.0:
                w_left += 1
            win_len = w_right - w_left + 1
            win_span_s = (t_r - flow[w_left]["start"]) if flow[w_left]["start"] is not None else 0.0
            is_full_win = (win_len >= 40 and win_span_s >= 25.0) or (w_right == n - 1 and win_len >= 25)
            if is_full_win and (w_right == n - 1 or (w_right % 12 == 0)):
                marked_in_win = [k for k in range(w_left, w_right + 1) if tok_best[k] is not None]
                ratio_m = len(marked_in_win) / win_len
                if ratio_m > 0.65:
                    runs_in_win = 0
                    prev_m = False
                    for k in range(w_left, w_right + 1):
                        cur_m = tok_best[k] is not None
                        if cur_m and not prev_m:
                            runs_in_win += 1
                        prev_m = cur_m
                    if runs_in_win >= 4 or ratio_m > 0.82:
                        stats["chaos_windows"] += 1
                        for k in marked_in_win:
                            if tok_best[k]["reason"] not in STRICT_SAFE_REASONS:
                                tok_best[k] = None
                        rem = [k for k in range(w_left, w_right + 1) if tok_best[k] is not None]
                        if len(rem) / win_len > 0.65:
                            for k in rem:
                                tok_best[k] = None

    # 6. Apply markings safely
    # INVARIANT (Point 8, Decision 2A): Preserve manual color overrides ('bad', 'typo', 'custom_*')
    # while allowing post-Eraser ('normal') words to be re-marked on explicit Standalone re-run.
    blue_count = 0
    for fi, best in enumerate(tok_best):
        if best is None:
            continue
        real_idx = flow[fi]["real_idx"]
        w = words_data[real_idx]
        if w.get("is_filler") or w.get("_is_hallucination"):
            continue
        m_stat = w.get("manual_status")
        if m_stat and m_stat not in ("repeat", "normal"):
            continue
        if m_stat == "normal":
            w["manual_status"] = None
        w["status"] = "repeat"
        w["selected"] = True
        w["is_auto"] = True
        w["algo_status"] = "repeat"
        w["algo_reason"] = best["reason"]
        w["overlay_suppressed"] = False
        blue_count += 1

    stats["blue_count"] = blue_count
    log_info(
        f"[Standalone v6.1] Marked {blue_count} words as retakes/stutters "
        f"(sensitivity={sens_key}, acoustic={stats['acoustic_enabled']}, "
        f"podcast_blocks={stats['podcast_blocks']}, chaos_windows={stats['chaos_windows']})."
    )
    if return_stats:
        return words_data, blue_count, stats
    return words_data, blue_count
