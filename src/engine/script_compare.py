#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: script_compare.py
ROLE: Core Engine (Script Alignment & Side-by-Side View Model)
DESCRIPTION:
Decoupled, memory-safe script-to-transcript alignment engine and Side-by-Side
layout builder. Uses anchor-guided banded DP (O(S * band) RAM) so multi-hour
recordings, partial-script reads, and long improvisations never OOM or turn red.
Protects user manual colors (Decision 1A), locks, inline word edits, [inaudible]
fragments, hallucinations, and words_data[0] metadata. Designed with a clean
strategy contract (`mode="linear"`, ready for future non-linear GitHub #8 modes).
"""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections import defaultdict
import difflib
import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

from osdoc import log_info


# ==========================================
# CONSTANTS & UNICODE NORMALIZATION
# ==========================================

THRESH_LONG = 0.80
THRESH_MID = 0.75
THRESH_SHORT = 0.70

_EDGE_STRIP_CHARS = ".,?!:;\"'\u201e\u201d\u201c\u2018\u2019\u00ab\u00bb()[]{}\u2026\u2014\u2013"

_PL_DIACRITIC_FOLD = {
    "ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n",
    "ó": "o", "ś": "s", "ź": "z", "ż": "z",
}

_SYMBOL_MAP = {
    "+": "plus",
    "-": "minus",
    "=": "equals",
    "@": "at",
    "#": "hash",
    "*": "star",
    "&": "and",
    "%": "percent",
}

_NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "jeden": "1", "dwa": "2", "trzy": "3", "cztery": "4",
    "pięć": "5", "piec": "5", "sześć": "6", "szesc": "6", "siedem": "7",
    "osiem": "8", "dziewięć": "9", "dziewiec": "9", "dziesięć": "10", "dziesiec": "10",
}

# Shared multilingual stop-word table used by Compare (Phase F retake overlap)
# so high-frequency connectors never trigger false-positive retakes.
MULTILINGUAL_STOP_WORDS = {
    # English
    "the", "it", "and", "to", "you", "is", "a", "an", "in", "on",
    "at", "of", "or", "we", "they", "are", "but", "for", "this",
    "that", "with", "have", "has", "do", "was", "be", "so", "if",
    "not", "just", "its", "i", "my", "he", "she", "our", "your",
    "can", "will", "then", "than", "from", "by", "as", "im",
    "dont", "what", "how", "when", "where", "all", "no", "yes",
    # Polish
    "w", "i", "na", "z", "do", "o", "nie", "to", "się", "sie",
    "je", "jak", "co", "po", "za", "od", "ze", "że", "jest", "ale",
    "ten", "ta", "te", "tym", "tego", "tę", "tej", "ich", "go",
    "tam", "tu", "już", "juz", "tak", "też", "tez", "czy", "bo",
    "mi", "nam", "was", "by", "dla", "przy", "bez", "nad", "pod",
    "przez", "więc", "wiec", "tylko", "jeszcze", "bardzo", "może",
    "moze", "albo", "lub", "gdy", "kiedy", "gdzie", "który", "ktory",
    "która", "ktora", "które", "ktore", "sobie", "mnie", "ciebie",
    "niego", "niej", "nich", "są", "sa", "być", "byc", "był", "byl",
    "była", "byla", "było", "bylo",
    # German
    "der", "die", "das", "ein", "und", "ist", "ich", "du", "er",
    "wir", "sie", "es", "mit", "auf", "fur", "für", "von", "zu", "den",
    "dem", "des", "im", "am", "um", "als", "aus", "bei",
    # French
    "le", "la", "les", "un", "une", "et", "est", "de", "du",
    "en", "il", "je", "ce", "ne", "pas", "que", "qui", "sur",
    # Spanish
    "el", "la", "los", "las", "un", "una", "es", "en", "de",
    "por", "con", "no", "se", "lo", "que", "del", "y", "a", "su",
    "para", "al", "como", "más", "o", "pero", "sus", "le", "me", "si",
    # Italian
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "di", "a",
    "da", "in", "con", "su", "per", "tra", "fra", "e", "o", "ma", "se",
    "che", "non", "mi", "ti", "ci", "vi", "si", "del", "al", "dal", "nel",
    # Portuguese
    "o", "a", "os", "as", "um", "uma", "e", "do", "da", "dos", "das",
    "de", "em", "no", "na", "nos", "nas", "por", "com", "para", "se",
    "não", "me", "te", "lhe", "vos", "que", "ao", "aos", "pelo", "pela",
    # Dutch
    "de", "het", "een", "en", "van", "in", "te", "dat", "die", "is",
    "voor", "met", "op", "zijn", "niet", "aan", "er", "ook", "als",
    "om", "dan", "of", "uit", "door", "over", "maar",
    # Russian
    "и", "в", "не", "на", "я", "быть", "с", "он", "что", "а", "по",
    "это", "она", "этот", "к", "но", "они", "мы", "как", "из", "у",
    "который", "то", "за", "свой", "весь", "год", "от", "так", "о",
    "для", "ты", "же", "все", "тот", "мочь", "вы", "его",
    # Japanese
    "は", "が", "に", "を", "で", "て", "と", "から", "まで", "より", "も", "の", "です", "ます", "する", "した",
    # Chinese
    "的", "了", "和", "是", "就", "都", "而", "及", "与", "着", "或", "一个", "没有", "我们", "你们", "他们", "她", "他", "它", "在", "也", "有",
    # Korean
    "은", "는", "이", "가", "에", "에서", "를", "을", "의", "로", "으로", "과", "와", "도", "고", "다", "입니다", "합니다",
    # Arabic
    "في", "من", "على", "إلى", "أن", "عن", "مع", "هذا", "التي", "كان", "لا", "ما", "أو", "هذه", "بعد", "بين", "هو", "كل", "وقد", "كانت",
}

# Common abbreviations that should not trigger false sentence splits in Side-by-Side view.
_ABBREV_ENDINGS = {
    "np.", "ok.", "dr.", "prof.", "mgr.", "inż.", "itd.", "itp.", "tzn.", "tj.",
    "m.in.", "nr.", "ul.", "al.", "str.", "pkt.", "ust.", "art.", "godz.", "min.", "sek.",
    "e.g.", "i.e.", "vs.", "etc.", "mr.", "mrs.", "ms.", "st.", "no.", "vol.", "fig.", "ca.",
    "z.b.", "bzw.", "usw.", "vgl.", "d.h.", "approx.",
}

_NEG_INF = -1e15


def fold_diacritics_text(text: str) -> str:
    """Folds Polish and general Latin diacritics to base characters for phonetic/fuzzy matching."""
    if not text:
        return ""
    out = []
    for ch in text.lower():
        if ch in _PL_DIACRITIC_FOLD:
            out.append(_PL_DIACRITIC_FOLD[ch])
        else:
            decomp = unicodedata.normalize("NFKD", ch)
            for part in decomp:
                if not unicodedata.combining(part):
                    out.append(part)
    return "".join(out)


def super_clean(text: Any) -> str:
    """Normalizes NFKC, maps common spoken symbols, strips punctuation, and normalizes small number words."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    for sym, word in _SYMBOL_MAP.items():
        s = s.replace(sym, word)
    cleaned = re.sub(r"[^\w]", "", s).replace("_", "")
    return _NUMBER_WORDS.get(cleaned, cleaned)


def tokenize_v5(text: str) -> List[str]:
    """
    Tokenization v5.1 (Unicode-safe):
    1. NFKC normalization + lowercase.
    2. Split on whitespace.
    3. Strip edge punctuation (including Polish quotes, guillemets, dashes, ellipsis)
       while preserving internal punctuation (192.168.0.1, wi-fi, don't, /etc/netplan).
    """
    if not text:
        return []
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\s+", " ", text)
    clean_tokens: List[str] = []
    for raw in text.lower().split():
        stripped = raw.strip(_EDGE_STRIP_CHARS)
        if stripped:
            clean_tokens.append(stripped)
    return clean_tokens


def compute_script_hash(script_text: str) -> str:
    """Canonical normalized fingerprint of script text shared by GUI and Engine."""
    if not script_text:
        return ""
    return " ".join(
        super_clean(w) for w in unicodedata.normalize("NFKC", script_text).split() if super_clean(w)
    )


def has_valid_script_mapping(words_data: Sequence[Dict[str, Any]]) -> bool:
    """Returns True when words_data contains at least one persisted script alignment index."""
    for w in words_data or ():
        if isinstance(w, dict) and (
            w.get("script_word_idx") is not None or w.get("_dp_script_index") is not None
        ):
            return True
    return False


# ==========================================
# FUZZY LOGIC & PHONETICS
# ==========================================

def simplified_metaphone(word: str) -> str:
    """Diacritic-aware lightweight phonetic key for fuzzy comparison."""
    if not word:
        return ""
    s = fold_diacritics_text(word)
    s = re.sub(r"[bfpv]", "1", s)
    s = re.sub(r"[cgjkqsxz]", "2", s)
    s = re.sub(r"[dt]", "3", s)
    s = re.sub(r"l", "4", s)
    s = re.sub(r"[mn]", "5", s)
    s = re.sub(r"r", "6", s)
    if len(s) > 1:
        s = s[0] + re.sub(r"[aeiouy]", "", s[1:])
    s = re.sub(r"(.)\1+", r"\1", s)
    return s


def calculate_similarity(s1: str, s2: str) -> float:
    return difflib.SequenceMatcher(None, s1, s2).quick_ratio()


def check_fuzzy_match(s1: str, s2: str, fuzzy_thresh: float = THRESH_LONG) -> bool:
    """Textual + diacritic-folded + phonetic fuzzy match."""
    c1 = super_clean(s1)
    c2 = super_clean(s2)
    if not c1 or not c2:
        return False
    if c1 == c2:
        return True

    # Diacritic-only difference (e.g. ASR slipped 'zrobic' vs 'zrobić')
    f1 = fold_diacritics_text(c1)
    f2 = fold_diacritics_text(c2)
    if f1 and f1 == f2:
        return True

    sim = max(calculate_similarity(c1, c2), calculate_similarity(f1, f2))
    length = max(len(c1), len(c2))
    min_length = min(len(c1), len(c2))
    if length > 0 and (min_length / length) < 0.4:
        return False

    thresh = fuzzy_thresh
    if length < 4:
        thresh = min(thresh, THRESH_SHORT)
    elif length <= 7:
        thresh = min(thresh, THRESH_MID)

    if sim >= thresh:
        return True

    if sim >= 0.50:
        ph1 = simplified_metaphone(f1)
        ph2 = simplified_metaphone(f2)
        if ph1 and ph2 and ph1 == ph2:
            return True

    return False


# ==========================================
# RESULT CONTAINER & METADATA HELPERS
# ==========================================

class AnalysisResult(list):
    """List subclass carrying missing_indices and alignment_mode for GUI/future #8 callers."""

    def __init__(self, iterable=None, missing_indices: Optional[List[int]] = None, alignment_mode: str = "linear"):
        super().__init__(iterable if iterable else [])
        self.missing_indices: List[int] = list(missing_indices or [])
        self.alignment_mode: str = alignment_mode


def _is_manual_color_protected(word_item: Dict[str, Any]) -> bool:
    """
    INVARIANT (Point 9, Decision 1A): Returns True when a word has an explicit
    non-normal user color override (e.g. Yellow, Green, Violet, Blue, custom marker).
    Eraser ('normal') and None are NOT locked so Compare can re-evaluate them.
    """
    m_stat = word_item.get("manual_status")
    return bool(m_stat and m_stat != "normal")


def _capture_head_metadata(words_data: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Captures project metadata stored on words_data[0] (meta_*, clips_info, proxy_video_path)."""
    if not words_data or not isinstance(words_data[0], dict):
        return {}
    head = words_data[0]
    preserved: Dict[str, Any] = {}
    for k, v in head.items():
        if k.startswith("meta_") or k in ("clips_info", "proxy_video_path"):
            preserved[k] = v
    return preserved


def _restore_head_metadata(words_data: List[Dict[str, Any]], preserved: Dict[str, Any]) -> None:
    """Ensures words_data[0] retains all project metadata after any list mutation."""
    if not preserved or not words_data or not isinstance(words_data[0], dict):
        return
    head = words_data[0]
    for k, v in preserved.items():
        if k not in head:
            head[k] = v


# ==========================================
# ANCHOR-GUIDED BAND COMPUTATION (O(S * band))
# ==========================================

def _compute_anchor_band_bounds(
    s_rev: Sequence[str],
    t_rev: Sequence[str],
    band_radius: int,
) -> Tuple[List[int], List[int]]:
    """
    Computes per-row [j_lo, j_hi] DP band bounds in O((S + T) log(S + T)) time.

    Uses rare exact-match anchors + Longest Increasing Subsequence (LIS) to track
    the real spoken trajectory through the script. This guarantees that:
    - partial-script reads (e.g. recording Chapter 1 of a 3-chapter DOCX) stay inside the band,
    - long mid-recording improvisations/digressions widen ONLY the local bridge row(s),
    - total memory stays O(S * band_radius + T) instead of O(S * T).
    """
    S = len(s_rev)
    T = len(t_rev)
    if S == 0 or T == 0:
        return [0] * (S + 1), [T] * (S + 1)

    # Full band only for tiny documents (< 120K cells); use anchor-guided band for everything larger
    if S * T <= 120_000:
        return [0] * (S + 1), [T] * (S + 1)

    # 1. Collect rare token positions (length >= 3, occurring <= 2 times in script, <= 3 in transcript)
    s_pos: Dict[str, List[int]] = defaultdict(list)
    for idx, tok in enumerate(s_rev, 1):
        if len(tok) >= 3:
            s_pos[tok].append(idx)

    t_pos: Dict[str, List[int]] = defaultdict(list)
    for idx, tok in enumerate(t_rev, 1):
        if len(tok) >= 3:
            t_pos[tok].append(idx)

    pairs: List[Tuple[int, int]] = []
    for tok, s_list in s_pos.items():
        if len(s_list) > 2:
            continue
        t_list = t_pos.get(tok)
        if not t_list or len(t_list) > 3:
            continue
        for si in s_list:
            for tj in t_list:
                pairs.append((si, tj))

    # 2. Compute LIS on j (tie-breaking descending j for equal i so 1-to-1 monotonicity holds)
    anchors: List[Tuple[int, int]] = [(0, 0)]
    if pairs:
        pairs.sort(key=lambda x: (x[0], -x[1]))
        tails_j: List[int] = []
        tails_idx: List[int] = []
        prev_idx: List[int] = [-1] * len(pairs)

        for k, (_si, tj) in enumerate(pairs):
            pos = bisect_left(tails_j, tj)
            if pos == len(tails_j):
                tails_j.append(tj)
                tails_idx.append(k)
            else:
                tails_j[pos] = tj
                tails_idx[pos] = k
            if pos > 0:
                prev_idx[k] = tails_idx[pos - 1]

        lis_rev: List[Tuple[int, int]] = []
        cur = tails_idx[-1]
        while cur != -1:
            lis_rev.append(pairs[cur])
            cur = prev_idx[cur]
        lis_rev.reverse()

        # Filter isolated outlier anchors that violate local density (require >= 3 anchors total)
        if len(lis_rev) >= 3:
            anchors.extend(lis_rev)
    anchors.append((S, T))

    # 3. Piecewise-linear monotone center j_center[i] for i = 0..S
    centers = [0] * (S + 1)
    seg_idx = 0
    num_anchors = len(anchors)
    for i in range(S + 1):
        while seg_idx + 1 < num_anchors - 1 and anchors[seg_idx + 1][0] < i:
            seg_idx += 1
        i0, j0 = anchors[seg_idx]
        i1, j1 = anchors[seg_idx + 1]
        if i1 <= i0:
            c = j1
        else:
            frac = max(0.0, min(1.0, (i - i0) / float(i1 - i0)))
            c = int(round(j0 + frac * (j1 - j0)))
        if i > 0 and c < centers[i - 1]:
            c = centers[i - 1]
        centers[i] = max(0, min(T, c))

    # 4. Build guaranteed-connected [j_lo[i], j_hi[i]] around [centers[i-1] .. centers[i]]
    j_lo = [0] * (S + 1)
    j_hi = [T] * (S + 1)
    # Row 0 stays [0..T] (1 row costs only ~9 bytes * T -> <100 KB)
    j_lo[0] = 0
    j_hi[0] = T
    for i in range(1, S + 1):
        prev_c = centers[i - 1]
        curr_c = centers[i]
        lo = max(0, min(prev_c, curr_c) - band_radius)
        hi = min(T, max(prev_c, curr_c) + band_radius)
        if i == 1:
            lo = 0
        if i == S:
            hi = T
        j_lo[i] = lo
        j_hi[i] = hi

    return j_lo, j_hi


# ==========================================
# COMPARE ENGINE (BANDED LINEAR ALIGNMENT)
# ==========================================

class CompareEngineBase:
    def __init__(self, script_text: str, words_data: List[Dict[str, Any]], algo_settings: Optional[Dict[str, Any]] = None):
        _s = algo_settings or {}
        self.algo_settings = _s
        self.fuzzy_thresh = _s.get("algo_fuzzy_threshold", 80) / 100.0
        self.retake_lookahead = int(_s.get("algo_retake_lookahead", 80))
        self.distance_penalty = float(_s.get("algo_distance_penalty", 2.0))
        self.anchor_depth = int(_s.get("algo_anchor_depth", 3))

        self.words_data = words_data
        self._head_meta = _capture_head_metadata(self.words_data)
        self._sanitize_numbers()
        _restore_head_metadata(self.words_data, self._head_meta)

        self.script_tokens = tokenize_v5(script_text)
        self.script_map: Dict[str, List[int]] = defaultdict(list)
        for idx, word in enumerate(self.script_tokens):
            self.script_map[word].append(idx)

        self.trans_tokens: List[str] = []
        self.trans_indices: List[int] = []

        for idx, w in enumerate(self.words_data):
            if not isinstance(w, dict):
                continue
            # Clear stale alignment coordinates before running fresh comparison
            w.pop("script_word_idx", None)
            w.pop("_dp_script_index", None)

            if (
                w.get("type") in ("silence", "inaudible")
                or w.get("is_inaudible")
                or w.get("_is_hallucination")
            ):
                continue

            # INVARIANT (Point 9, Decision 1A): Protect explicit non-normal manual colors,
            # while allowing post-Eraser manual_status=='normal' words to be re-evaluated.
            if _is_manual_color_protected(w):
                w["status"] = w["manual_status"]
                w["selected"] = True
                w["is_auto"] = False
                w["is_retake"] = False
                w["algo_status"] = None
                w["overlay_suppressed"] = True
            else:
                if w.get("manual_status") == "normal":
                    w["manual_status"] = None
                w["status"] = None
                w["selected"] = False
                w["is_auto"] = False
                w["is_retake"] = False
                w["algo_status"] = None
                w["overlay_suppressed"] = False

            clean = unicodedata.normalize("NFKC", str(w.get("text", ""))).strip(_EDGE_STRIP_CHARS).lower()
            if clean:
                self.trans_tokens.append(clean)
                self.trans_indices.append(idx)

        self.s_len = len(self.script_tokens)
        self.t_len = len(self.trans_tokens)
        self.history_map: Dict[int, int] = {}
        self.trace_map: Dict[int, int] = {}
        self.missing_script_indices: List[int] = []

    def _sanitize_numbers(self) -> None:
        """
        Merges decimal numbers Whisper split into two/three tokens (e.g. `0` + `.5` -> `0.5`).
        Protects locks, manual time/text edits, manual colors, silence, inaudible, and hallucinations.
        """
        if not self.words_data:
            return

        cleaned: List[Dict[str, Any]] = []
        i = 0

        def _is_protected_manual(word_item: Dict[str, Any]) -> bool:
            return bool(
                word_item.get("type") in ("silence", "inaudible")
                or word_item.get("is_inaudible")
                or word_item.get("_is_hallucination")
                or word_item.get("manual_locked_start")
                or word_item.get("manual_locked_end")
                or word_item.get("manual_edited_start")
                or word_item.get("manual_edited_end")
                or word_item.get("manual_time_edited")
                or word_item.get("manual_text_edited")
                or word_item.get("manual_status") is not None
            )

        while i < len(self.words_data):
            w = self.words_data[i]
            if _is_protected_manual(w):
                cleaned.append(w)
                i += 1
                continue

            t1 = str(w.get("text", "")).strip()
            c1 = super_clean(t1)

            if c1 and c1.isdigit() and i + 1 < len(self.words_data):
                next_w = self.words_data[i + 1]
                if not _is_protected_manual(next_w):
                    t2 = str(next_w.get("text", "")).strip()
                    c2 = super_clean(t2)

                    if c2 and c2.isdigit() and len(t2) > 0 and t2[0] in ".,":
                        merged = w.copy()
                        merged["text"] = t1 + t2
                        merged["end"] = next_w.get("end", w.get("end"))
                        cleaned.append(merged)
                        i += 2
                        continue

                    if c2 and c2.isdigit() and len(t1) > 0 and t1[-1] in ".,":
                        merged = w.copy()
                        merged["text"] = t1 + t2
                        merged["end"] = next_w.get("end", w.get("end"))
                        cleaned.append(merged)
                        i += 2
                        continue

                    if not c2 and len(t2) > 0 and t2[0] in ".," and i + 2 < len(self.words_data):
                        next_next_w = self.words_data[i + 2]
                        if not _is_protected_manual(next_next_w):
                            t3 = str(next_next_w.get("text", "")).strip()
                            c3 = super_clean(t3)
                            if c3 and c3.isdigit():
                                merged = w.copy()
                                merged["text"] = t1 + t2 + t3
                                merged["end"] = next_next_w.get("end", w.get("end"))
                                cleaned.append(merged)
                                i += 3
                                continue

            cleaned.append(w)
            i += 1

        self.words_data[:] = cleaned

    def mark_range(self, t_start_idx: int, t_end_idx: int, status: str, is_auto: bool = False) -> None:
        """
        Applies algorithm status to transcript token range [t_start_idx..t_end_idx].

        INVARIANT (Point 9, Decision 1A): Never overwrites an explicit non-normal
        user manual_status; records algo_status underneath while keeping the user's
        manual color and overlay_suppressed=True intact.
        """
        for k in range(t_start_idx, t_end_idx + 1):
            if k >= self.t_len:
                break
            real_idx = self.trans_indices[k]
            w = self.words_data[real_idx]

            algo_val = status if (status != "normal" and is_auto) else None

            if _is_manual_color_protected(w):
                w["algo_status"] = algo_val
                w["status"] = w["manual_status"]
                w["selected"] = True
                w["is_auto"] = False
                w["overlay_suppressed"] = True
                continue

            w["status"] = None
            w["selected"] = False
            w["is_auto"] = False
            w["manual_status"] = None
            w["algo_status"] = None
            w["overlay_suppressed"] = False

            if status != "normal":
                w["status"] = status
                w["selected"] = True
                w["is_auto"] = is_auto
                if is_auto:
                    w["algo_status"] = status

    def _add_trace(self, t_idx: int, s_idx: int) -> None:
        prev_match = (self.trace_map.get(t_idx - 1) == s_idx - 1)
        next_match = False
        if t_idx + 1 < self.t_len and s_idx + 1 < self.s_len:
            if self.super_compare(self.script_tokens[s_idx + 1], self.trans_tokens[t_idx + 1]):
                next_match = True
        if prev_match or next_match:
            self.trace_map[t_idx] = s_idx

    def super_compare(self, s1: str, s2: str) -> bool:
        return super_clean(s1) == super_clean(s2)

    def _fuzzy_match(self, s1: str, s2: str) -> bool:
        return check_fuzzy_match(s1, s2, fuzzy_thresh=self.fuzzy_thresh)

    def get_numeric_sequence_val(self, tokens: Sequence[str], start_idx: int) -> Tuple[str, int]:
        buffer = ""
        count = 0
        limit = min(len(tokens), start_idx + 10)
        for k in range(start_idx, limit):
            word = tokens[k]
            if not any(c.isdigit() for c in word):
                break
            buffer += "".join(filter(str.isdigit, word))
            count += 1
        return buffer, count


class CompareEngine(CompareEngineBase):
    def __init__(self, script_text: str, words_data: List[Dict[str, Any]], algo_settings: Optional[Dict[str, Any]] = None):
        super().__init__(script_text, words_data, algo_settings)

    def run(self) -> AnalysisResult:
        log_info(f"--- STARTING BANDED DP ALIGNMENT (Script: {self.s_len}, Trans: {self.t_len}) ---")

        for j in range(self.t_len):
            self.mark_range(j, j, "bad", is_auto=True)

        if self.s_len == 0 or self.t_len == 0:
            _restore_head_metadata(self.words_data, self._head_meta)
            return AnalysisResult(self.words_data, missing_indices=self.missing_script_indices, alignment_mode="linear")

        s_norm = [super_clean(w) for w in self.script_tokens]
        t_norm = [super_clean(w) for w in self.trans_tokens]

        s_rev = s_norm[::-1]
        t_rev = t_norm[::-1]

        S = self.s_len
        T = self.t_len

        # Precompute folded strings, phonetic keys, and char-count multisets ONCE in O(S + T)
        # so the banded DP inner loop does ZERO regexes and ZERO Unicode normalization.
        def _build_token_cache(rev_tokens: Sequence[str]):
            cache = []
            for w in rev_tokens:
                f = fold_diacritics_text(w)
                lw = len(f)
                ph = simplified_metaphone(f) if lw >= 2 else ""
                cnt: Dict[str, int] = {}
                for ch in f:
                    cnt[ch] = cnt.get(ch, 0) + 1
                cache.append((w, f, lw, f[0] if lw else "", f[-1] if lw else "", ph, cnt))
            return cache

        s_cache = _build_token_cache(s_rev)
        t_cache = _build_token_cache(t_rev)
        fuzzy_thresh_val = self.fuzzy_thresh

        def _quick_ratio_counts(cnt1: Dict[str, int], l1: int, cnt2: Dict[str, int], l2: int) -> float:
            matches = 0
            if len(cnt1) <= len(cnt2):
                for ch, c1 in cnt1.items():
                    c2 = cnt2.get(ch)
                    if c2:
                        matches += c1 if c1 < c2 else c2
            else:
                for ch, c2 in cnt2.items():
                    c1 = cnt1.get(ch)
                    if c1:
                        matches += c1 if c1 < c2 else c2
            return (2.0 * matches) / (l1 + l2)

        def _check_fuzzy_precomp(
            f1: str, l1: int, ph1: str, cnt1: Dict[str, int],
            f2: str, l2: int, ph2: str, cnt2: Dict[str, int],
        ) -> bool:
            if not l1 or not l2:
                return False
            if f1 == f2:
                return True
            max_l = l1 if l1 >= l2 else l2
            min_l = l2 if l1 >= l2 else l1
            if (min_l / max_l) < 0.4:
                return False
            sim = _quick_ratio_counts(cnt1, l1, cnt2, l2)
            thresh = fuzzy_thresh_val
            if max_l < 4:
                if thresh > THRESH_SHORT:
                    thresh = THRESH_SHORT
            elif max_l <= 7:
                if thresh > THRESH_MID:
                    thresh = THRESH_MID
            if sim >= thresh:
                return True
            if sim >= 0.50 and ph1 and ph1 == ph2:
                return True
            return False

        fuzzy_combo_memo: Dict[Tuple[str, str], bool] = {}

        def _check_fuzzy_combo(f_target: str, l_target: int, ph_target: str, cnt_target: Dict[str, int], combo_f: str) -> bool:
            lc = len(combo_f)
            if not lc or not l_target:
                return False
            if f_target == combo_f:
                return True
            max_l = l_target if l_target >= lc else lc
            min_l = lc if l_target >= lc else l_target
            if (min_l / max_l) < 0.4:
                return False
            key = (f_target, combo_f)
            cached = fuzzy_combo_memo.get(key)
            if cached is not None:
                return cached
            cnt_c: Dict[str, int] = {}
            for ch in combo_f:
                cnt_c[ch] = cnt_c.get(ch, 0) + 1
            sim = _quick_ratio_counts(cnt_target, l_target, cnt_c, lc)
            thresh = fuzzy_thresh_val
            if max_l < 4:
                if thresh > THRESH_SHORT:
                    thresh = THRESH_SHORT
            elif max_l <= 7:
                if thresh > THRESH_MID:
                    thresh = THRESH_MID
            if sim >= thresh:
                fuzzy_combo_memo[key] = True
                return True
            if sim >= 0.50 and ph_target and ph_target == simplified_metaphone(combo_f):
                fuzzy_combo_memo[key] = True
                return True
            fuzzy_combo_memo[key] = False
            return False

        # INVARIANT (Point 9): Anchor-guided banded DP storage (O(S * band) RAM, never O(S * T)).
        band_radius = min(250, max(120, int(T * 0.12)))
        j_lo, j_hi = _compute_anchor_band_bounds(s_rev, t_rev, band_radius)

        # Compact per-row typed arrays (9 bytes per in-band cell: 8-byte float64 + 1-byte uint8)
        dp_rows: List[array] = []
        ptr_rows: List[array] = []

        # Row 0 (all j in 0..T)
        row0_dp = array("d", (-1.0 * j for j in range(T + 1)))
        row0_ptr = array("B", (2 for _ in range(T + 1)))
        row0_ptr[0] = 0
        dp_rows.append(row0_dp)
        ptr_rows.append(row0_ptr)

        for i in range(1, S + 1):
            lo = j_lo[i]
            hi = j_hi[i]
            width = hi - lo + 1
            r_dp = array("d", (_NEG_INF for _ in range(width)))
            r_ptr = array("B", (0 for _ in range(width)))
            if lo == 0:
                r_dp[0] = -5.0 * i
                r_ptr[0] = 3
            dp_rows.append(r_dp)
            ptr_rows.append(r_ptr)

        def _get_dp(ri: int, rj: int) -> float:
            if rj < 0 or ri < 0:
                return _NEG_INF
            lo = j_lo[ri]
            if lo <= rj <= j_hi[ri]:
                return dp_rows[ri][rj - lo]
            return _NEG_INF

        def _get_ptr(ri: int, rj: int) -> int:
            if rj < 0 or ri < 0:
                return 0
            lo = j_lo[ri]
            if lo <= rj <= j_hi[ri]:
                return ptr_rows[ri][rj - lo]
            return 0

        for i in range(1, S + 1):
            s_word, s_fold, s_len, s_first, s_last, s_ph, s_cnt = s_cache[i - 1]
            lo = j_lo[i]
            hi = j_hi[i]
            cur_dp = dp_rows[i]
            cur_ptr = ptr_rows[i]
            prev_dp = dp_rows[i - 1]
            prev_lo = j_lo[i - 1]
            prev_hi = j_hi[i - 1]

            j_start = max(1, lo)
            for j in range(j_start, hi + 1):
                t_word, t_fold, t_len, t_first, t_last, t_ph, t_cnt = t_cache[j - 1]

                is_exact = False
                is_fuzzy = False
                best_k_exact = 0
                best_k_fuzzy = 0
                best_s_exact = 0
                best_s_fuzzy = 0
                base_is_fuzzy = False

                if s_word == t_word and s_word != "":
                    is_exact = True
                else:
                    if s_len > 3 and t_len > 3 and t_fold in s_fold:
                        is_fuzzy = True
                        base_is_fuzzy = True
                    elif _check_fuzzy_precomp(s_fold, s_len, s_ph, s_cnt, t_fold, t_len, t_ph, t_cnt):
                        is_fuzzy = True
                        base_is_fuzzy = True

                    if s_len > 3 and t_len < s_len:
                        if t_first == s_first or t_last == s_last or (t_len > 3 and t_fold in s_fold):
                            combo = t_word
                            combo_f = t_fold
                            min_combo_l = max(2, int(s_len * 0.65))
                            for k in range(1, 12):
                                if j - 1 - k >= 0:
                                    nxt_w, nxt_f = t_cache[j - 1 - k][0], t_cache[j - 1 - k][1]
                                    combo = combo + nxt_w
                                    combo_f = combo_f + nxt_f
                                    if len(combo_f) > s_len + 5:
                                        break
                                    if s_word == combo:
                                        is_exact = True
                                        best_k_exact = k
                                        break
                                    elif not base_is_fuzzy and len(combo_f) >= min_combo_l and _check_fuzzy_combo(s_fold, s_len, s_ph, s_cnt, combo_f):
                                        is_fuzzy = True
                                        best_k_fuzzy = k

                    if not is_exact and t_len > 3 and s_len < t_len:
                        if s_first == t_first or s_last == t_last or (s_len > 3 and s_fold in t_fold):
                            combo_s = s_word
                            combo_sf = s_fold
                            min_combo_sl = max(2, int(t_len * 0.65))
                            for k in range(1, 12):
                                if i - 1 - k >= 0:
                                    nxt_sw, nxt_sf = s_cache[i - 1 - k][0], s_cache[i - 1 - k][1]
                                    combo_s = combo_s + nxt_sw
                                    combo_sf = combo_sf + nxt_sf
                                    if len(combo_sf) > t_len + 5:
                                        break
                                    if combo_s == t_word:
                                        is_exact = True
                                        best_s_exact = k
                                        break
                                    elif not base_is_fuzzy and len(combo_sf) >= min_combo_sl and _check_fuzzy_combo(t_fold, t_len, t_ph, t_cnt, combo_sf):
                                        is_fuzzy = True
                                        best_s_fuzzy = k

                recency_bonus = (T - j) * 0.005

                score_skip_t = (cur_dp[j - 1 - lo] - 0.5) if (j - 1 >= lo) else _NEG_INF
                score_skip_s = (prev_dp[j - prev_lo] - 2.0) if (prev_lo <= j <= prev_hi) else _NEG_INF

                if not is_exact and not is_fuzzy:
                    if score_skip_t >= score_skip_s:
                        cur_dp[j - lo] = score_skip_t
                        cur_ptr[j - lo] = 2
                    else:
                        cur_dp[j - lo] = score_skip_s
                        cur_ptr[j - lo] = 3
                    continue

                if is_exact:
                    walk_i = i - 1 - best_s_exact
                    walk_j = j - 1 - best_k_exact
                    base_prev = _get_dp(walk_i, walk_j)
                    if base_prev > _NEG_INF * 0.5:
                        wi = walk_i
                        while wi > 0 and _get_ptr(wi, walk_j) == 3:
                            wi -= 1
                        contiguity = 15.0 if _get_ptr(wi, walk_j) >= 10 else 0.0
                        score_exact = (
                            base_prev + 10.0 + contiguity + recency_bonus
                            + (best_k_exact * 2.0) + (best_s_exact * 2.0)
                        )
                    else:
                        score_exact = _NEG_INF
                else:
                    score_exact = _NEG_INF

                if is_fuzzy:
                    walk_i = i - 1 - best_s_fuzzy
                    walk_j = j - 1 - best_k_fuzzy
                    base_prev = _get_dp(walk_i, walk_j)
                    if base_prev > _NEG_INF * 0.5:
                        wi = walk_i
                        while wi > 0 and _get_ptr(wi, walk_j) == 3:
                            wi -= 1
                        contiguity = 15.0 if _get_ptr(wi, walk_j) >= 10 else 0.0
                        score_fuzzy = (
                            base_prev + 5.0 + contiguity + recency_bonus
                            + (best_k_fuzzy * 5.0) + (best_s_fuzzy * 5.0)
                        )
                    else:
                        score_fuzzy = _NEG_INF
                else:
                    score_fuzzy = _NEG_INF

                best_score = _NEG_INF
                best_ptr = 2 if score_skip_t >= score_skip_s else 3

                if score_exact > _NEG_INF * 0.5:
                    best_score = score_exact
                    best_ptr = (30 + best_s_exact) if best_s_exact > 0 else (10 + best_k_exact)

                if score_fuzzy > best_score:
                    best_score = score_fuzzy
                    best_ptr = (40 + best_s_fuzzy) if best_s_fuzzy > 0 else (20 + best_k_fuzzy)

                if score_skip_t >= best_score:
                    best_score = score_skip_t
                    best_ptr = 2

                if score_skip_s > best_score:
                    best_score = score_skip_s
                    best_ptr = 3

                cur_dp[j - lo] = best_score
                cur_ptr[j - lo] = best_ptr

        # Backtracking from (S, T) -> (0, 0)
        i = S
        j = T
        match_pairs: List[Tuple[int, int, int]] = []

        while i > 0 or j > 0:
            if i == 0:
                j -= 1
                continue
            if j == 0:
                actual_s = S - i
                self.missing_script_indices.append(actual_s)
                i -= 1
                continue

            p = _get_ptr(i, j)
            if 10 <= p < 20:
                k = p - 10
                actual_s = S - i
                for step in range(k + 1):
                    actual_t = T - (j - step)
                    match_pairs.append((actual_t, actual_s, 0))
                i -= 1
                j -= (k + 1)
            elif 20 <= p < 30:
                k = p - 20
                actual_s = S - i
                for step in range(k + 1):
                    actual_t = T - (j - step)
                    match_pairs.append((actual_t, actual_s, 1))
                i -= 1
                j -= (k + 1)
            elif 30 <= p < 40:
                k = p - 30
                actual_t = T - j
                for step in range(k + 1):
                    actual_s = S - (i - step)
                    match_pairs.append((actual_t, actual_s, 0))
                i -= (k + 1)
                j -= 1
            elif p >= 40:
                k = p - 40
                actual_t = T - j
                for step in range(k + 1):
                    actual_s = S - (i - step)
                    match_pairs.append((actual_t, actual_s, 1))
                i -= (k + 1)
                j -= 1
            elif p == 2:
                j -= 1
            elif p == 3:
                actual_s = S - i
                self.missing_script_indices.append(actual_s)
                i -= 1
            else:
                # Safety fallback if an unreachable cell is ever encountered
                if j > 0:
                    j -= 1
                else:
                    self.missing_script_indices.append(S - i)
                    i -= 1

        for t_idx, s_idx, p in match_pairs:
            if p == 0:
                self.mark_range(t_idx, t_idx, "normal")
            else:
                self.mark_range(t_idx, t_idx, "typo", is_auto=True)
            self._add_trace(t_idx, s_idx)

        self.match_pairs = match_pairs
        self.missing_script_indices.sort()
        self._phase_f_retake_detection(match_pairs)
        self._phase_h_smooth_statuses(match_pairs)

        # INVARIANT (Point 9): Persist clean non-underscore script_word_idx (plus _dp_script_index alias)
        # BEFORE Phase G so .bws save/load, Undo snapshots, Side-by-Side, and future #8 modes share one contract.
        for t_idx, s_idx, _p in match_pairs:
            if 0 <= t_idx < self.t_len:
                real_t_idx = self.trans_indices[t_idx]
                if 0 <= real_t_idx < len(self.words_data):
                    self.words_data[real_t_idx]["script_word_idx"] = s_idx
                    self.words_data[real_t_idx]["_dp_script_index"] = s_idx

        if self.algo_settings and self.algo_settings.get("run_phase_g", False):
            self._phase_g_merge_combos(match_pairs)

        _restore_head_metadata(self.words_data, self._head_meta)
        return AnalysisResult(
            self.words_data,
            missing_indices=self.missing_script_indices,
            alignment_mode="linear",
        )

    def _phase_f_retake_detection(self, match_pairs: List[Tuple[int, int, int]]) -> None:
        """
        PHASE F: Post-DP retake detection & single-word short-noise suppression.
        Respects non-normal manual_status overrides via mark_range and explicit guards.
        """
        if not match_pairs or self.t_len == 0:
            return

        matched_t_indices = set()
        for t_idx, _s_idx, _p in match_pairs:
            matched_t_indices.add(t_idx)
        for k in range(self.t_len):
            real_idx = self.trans_indices[k]
            w = self.words_data[real_idx]
            eff = w.get("algo_status") if _is_manual_color_protected(w) else w.get("status")
            if eff in (None, "normal", "typo"):
                matched_t_indices.add(k)

        raw_gaps = []
        current_gap = []
        for k in range(self.t_len):
            if k not in matched_t_indices:
                current_gap.append(k)
            else:
                if current_gap:
                    good_before = []
                    for j in range(current_gap[0] - 1, max(current_gap[0] - 26, -1), -1):
                        if j >= 0 and j in matched_t_indices:
                            good_before.append(j)
                        else:
                            break
                    good_before.reverse()

                    good_after = []
                    skip_budget = 3
                    for j in range(k, min(k + 40, self.t_len)):
                        if j in matched_t_indices:
                            good_after.append(j)
                            if len(good_after) >= 25:
                                break
                        else:
                            skip_budget -= 1
                            if skip_budget < 0:
                                break
                    raw_gaps.append((current_gap[:], good_before, good_after))
                    current_gap = []
        if current_gap:
            good_before = []
            for j in range(current_gap[0] - 1, max(current_gap[0] - 26, -1), -1):
                if j >= 0 and j in matched_t_indices:
                    good_before.append(j)
                else:
                    break
            good_before.reverse()
            raw_gaps.append((current_gap[:], good_before, []))

        merged_gaps = []
        i = 0
        while i < len(raw_gaps):
            gap_indices, good_before, good_after = raw_gaps[i]
            while i + 1 < len(raw_gaps):
                next_gap_indices, _, next_good_after = raw_gaps[i + 1]
                if gap_indices and next_gap_indices:
                    bridge_size = next_gap_indices[0] - gap_indices[-1] - 1
                    if bridge_size <= 3:
                        bridge = list(range(gap_indices[-1] + 1, next_gap_indices[0]))
                        gap_indices = gap_indices + bridge + next_gap_indices
                        good_after = next_good_after
                        i += 1
                        continue
                break
            merged_gaps.append((gap_indices, good_before, good_after))
            i += 1

        STOP_SET = MULTILINGUAL_STOP_WORDS
        FWD_OVERLAP_THRESHOLD = 0.55
        BWD_OVERLAP_THRESHOLD = 0.65

        def get_words_from_indices(indices):
            words = []
            for idx in indices:
                if 0 <= idx < self.t_len:
                    cleaned = super_clean(self.trans_tokens[idx])
                    if cleaned:
                        words.append(cleaned)
            return words

        def content_overlap_ratio(gap_words, ref_words, min_ratio_needed=0.0):
            if not gap_words or not ref_words:
                return 0.0, 0
            ref_content = {rw for rw in ref_words if len(rw) > 1 and rw not in STOP_SET}
            if not ref_content:
                return 0.0, 0
            gap_unique = [gw for gw in set(gap_words) if len(gw) > 1 and gw not in STOP_SET]
            total_content = len(gap_unique)
            if total_content == 0:
                return 0.0, 0
            # Fast upper-bound prune: exact+fuzzy matches cannot exceed min(total_content, len(ref_content)*3)
            # and for huge digressions (e.g. 500 words vs 25 ref words) overlap ratio cannot reach threshold.
            if min_ratio_needed > 0.0 and total_content > 60 and (len(ref_content) / total_content) < (min_ratio_needed * 0.5):
                return 0.0, 0
            matched_content = 0
            for gw in gap_unique:
                if gw in ref_content:
                    matched_content += 1
                else:
                    for rw in ref_content:
                        if check_fuzzy_match(gw, rw, fuzzy_thresh=self.fuzzy_thresh):
                            matched_content += 1
                            break
            return matched_content / max(1, total_content), matched_content

        def prefix_match_count(gap_words, ref_words):
            pm = 0
            for idx in range(min(len(gap_words), len(ref_words))):
                if gap_words[idx] == ref_words[idx] or check_fuzzy_match(gap_words[idx], ref_words[idx], fuzzy_thresh=self.fuzzy_thresh):
                    pm += 1
                else:
                    break
            return pm

        for gap_indices, good_before_idx, good_after_idx in merged_gaps:
            if not gap_indices:
                continue
            gap_words = get_words_from_indices(gap_indices)
            content_gap = [w for w in gap_words if len(w) > 1 and w not in STOP_SET]
            if not content_gap:
                continue

            good_after_words = get_words_from_indices(good_after_idx)
            good_before_words = get_words_from_indices(good_before_idx)
            is_retake = False

            if good_after_words:
                fwd_ratio, fwd_matched = content_overlap_ratio(
                    gap_words, good_after_words, min_ratio_needed=FWD_OVERLAP_THRESHOLD
                )
                fwd_prefix = prefix_match_count(gap_words, good_after_words)
                unique_content = len(set(content_gap))

                if fwd_ratio >= FWD_OVERLAP_THRESHOLD and fwd_matched >= 2:
                    is_retake = True
                if fwd_prefix >= 3:
                    is_retake = True
                if fwd_prefix >= 2 and unique_content <= 6:
                    is_retake = True
                if unique_content <= 2 and fwd_matched >= 1:
                    is_retake = True

                # INVARIANT (Point 9): Bound trailing retake scan to the last 40 words of a gap
                # so 500+ word off-script digressions stay O(1) instead of O(G^2) quadratic hang.
                if not is_retake and len(gap_words) >= 4:
                    after_content = [w for w in good_after_words if len(w) > 1 and w not in STOP_SET]
                    if after_content:
                        tail_scan_start = max(0, len(gap_words) - 40)
                        for start_pos in range(tail_scan_start, len(gap_words) - 2):
                            tail = gap_words[start_pos:]
                            if prefix_match_count(tail, good_after_words) >= 2:
                                is_retake = True
                                break
                            tail_content = [w for w in tail if len(w) > 1 and w not in STOP_SET]
                            if len(tail_content) >= 2:
                                tail_ratio, tail_matched = content_overlap_ratio(
                                    tail, good_after_words, min_ratio_needed=0.60
                                )
                                if tail_ratio >= 0.60 and tail_matched >= 2:
                                    tail_first_matches = tail[0] in good_after_words or any(
                                        len(rw) > 1 and check_fuzzy_match(tail[0], rw, fuzzy_thresh=self.fuzzy_thresh)
                                        for rw in good_after_words
                                    )
                                    if tail_first_matches:
                                        is_retake = True
                                        break

            if not is_retake and good_before_words and len(content_gap) >= 4:
                bwd_ratio, bwd_matched = content_overlap_ratio(
                    gap_words, good_before_words, min_ratio_needed=BWD_OVERLAP_THRESHOLD
                )
                bwd_prefix = prefix_match_count(gap_words, good_before_words)
                if bwd_ratio >= BWD_OVERLAP_THRESHOLD and bwd_matched >= 4:
                    is_retake = True
                if bwd_prefix >= 4:
                    is_retake = True

            if is_retake:
                for idx in gap_indices:
                    if 0 <= idx < self.t_len:
                        self.mark_range(idx, idx, "repeat", is_auto=True)
                        real_idx = self.trans_indices[idx]
                        self.words_data[real_idx]["is_retake"] = True

        # Single-word noise suppression (never modifies protected manual colors)
        for k in range(self.t_len):
            real_idx = self.trans_indices[k]
            w = self.words_data[real_idx]
            if _is_manual_color_protected(w):
                continue

            if w.get("status") == "repeat":
                pass
            elif w.get("status") == "bad":
                text_len = len(re.sub(r"[^\w]", "", str(w.get("text", ""))))
                if text_len > 3 or w.get("is_filler"):
                    continue
            else:
                continue

            cur_time = w.get("start", 0) or 0
            prev_marked = False
            next_marked = False
            if k > 0:
                prev_w = self.words_data[self.trans_indices[k - 1]]
                if prev_w.get("status") in ("bad", "repeat") and abs(cur_time - (prev_w.get("start", 0) or 0)) < 3.0:
                    prev_marked = True
            if k < self.t_len - 1:
                next_w = self.words_data[self.trans_indices[k + 1]]
                if next_w.get("status") in ("bad", "repeat") and abs((next_w.get("start", 0) or 0) - cur_time) < 3.0:
                    next_marked = True

            if not prev_marked and not next_marked:
                w["status"] = None
                w["selected"] = False
                w["is_auto"] = False
                w["algo_status"] = None
                w["is_retake"] = False

    def _phase_h_smooth_statuses(self, match_pairs: List[Tuple[int, int, int]]) -> None:
        """
        Phase H: Downgrades 'repeat' blocks with zero fuzzy match against the nearby
        script window to 'bad'. Never overwrites protected manual colors.
        """
        real_idx_to_s = {self.trans_indices[t]: s for t, s, _p in match_pairs}
        words = self.words_data

        i = 0
        while i < len(words):
            w = words[i]
            eff_status = w.get("algo_status") if _is_manual_color_protected(w) else w.get("status")
            if eff_status == "repeat" and w.get("type") != "silence":
                start = i
                while i < len(words):
                    wi = words[i]
                    wi_eff = wi.get("algo_status") if _is_manual_color_protected(wi) else wi.get("status")
                    if wi_eff == "repeat":
                        i += 1
                    else:
                        break
                end = i

                nearest_s = -1
                for fw in range(end, len(words)):
                    if fw in real_idx_to_s:
                        nearest_s = real_idx_to_s[fw]
                        break
                if nearest_s == -1:
                    for bw in range(start - 1, -1, -1):
                        if bw in real_idx_to_s:
                            nearest_s = real_idx_to_s[bw]
                            break
                if nearest_s == -1:
                    nearest_s = 0

                s_start = max(0, nearest_s - 15)
                s_end = min(len(self.script_tokens), nearest_s + 15)

                window_text = re.sub(r"[^\w\s]", "", " ".join(self.script_tokens[s_start:s_end]).lower())
                block_text = re.sub(
                    r"[^\w\s]",
                    "",
                    " ".join(str(words[j].get("text", "")) for j in range(start, end)).lower(),
                )

                has_match = False
                if block_text and window_text:
                    sm = difflib.SequenceMatcher(None, block_text, window_text)
                    match = sm.find_longest_match(0, len(block_text), 0, len(window_text))
                    coverage = match.size / len(block_text) if block_text else 0.0
                    if coverage > 0.3 or match.size >= 5:
                        has_match = True

                if not has_match:
                    window_words = set(window_text.split())
                    for bw in block_text.split():
                        if len(bw) >= 2 and bw in window_words:
                            has_match = True
                            break

                if not has_match:
                    for j in range(start, end):
                        wj = words[j]
                        if wj.get("type") in ("silence", "inaudible") or wj.get("is_inaudible"):
                            continue
                        wj["algo_status"] = "bad"
                        if not _is_manual_color_protected(wj):
                            wj["status"] = "bad"
                            wj["selected"] = True
                            wj["is_auto"] = True
            else:
                i += 1

    def _phase_g_merge_combos(self, match_pairs: List[Tuple[int, int, int]]) -> None:
        """
        Merges split technical/compound transcript tokens mapped to a single script word
        and optionally snaps spelling to the script token. Never touches locked, edited,
        or manually colored words, and never merges across pauses/stutters on normal prose.
        """
        s_to_t: Dict[int, List[int]] = defaultdict(list)
        for t_idx, s_idx, _p in match_pairs:
            s_to_t[s_idx].append(t_idx)

        merge_groups = []
        for s_idx, t_indices in s_to_t.items():
            if not t_indices:
                continue
            t_indices.sort()

            script_raw_chk = self.script_tokens[s_idx]
            is_tech_chk = bool(
                re.search(r"[/.\\+\-_@#*]|\b[a-zA-Z]+[0-9]+|[0-9]+[a-zA-Z]+", script_raw_chk)
            )

            is_contiguous = True
            for idx in range(1, len(t_indices)):
                if t_indices[idx] != t_indices[idx - 1] + 1:
                    is_contiguous = False
                    break
                if not is_tech_chk:
                    r_prev = self.trans_indices[t_indices[idx - 1]]
                    r_curr = self.trans_indices[t_indices[idx]]
                    if r_curr != r_prev + 1:
                        is_contiguous = False
                        break
                    w_prev = self.words_data[r_prev]
                    w_curr = self.words_data[r_curr]
                    prev_txt = str(w_prev.get("text", "")).strip()
                    curr_txt = str(w_curr.get("text", "")).strip()
                    gap_s = float(w_curr.get("start", 0.0)) - float(w_prev.get("end", 0.0))
                    if gap_s >= 0.35 or prev_txt.endswith("...") or curr_txt.startswith("..."):
                        is_contiguous = False
                        break

            if is_contiguous:
                merge_groups.append((s_idx, t_indices))

        merge_groups.sort(key=lambda x: x[1][0], reverse=True)

        for s_idx, t_indices in merge_groups:
            real_indices = [self.trans_indices[t] for t in t_indices]
            first_real = real_indices[0]
            last_real = real_indices[-1]

            # INVARIANT (Points 8 & 9): Never merge or auto-correct locked, manually time/text-edited,
            # or manually colored words.
            if any(
                self.words_data[r].get("manual_locked_start")
                or self.words_data[r].get("manual_locked_end")
                or self.words_data[r].get("manual_edited_start")
                or self.words_data[r].get("manual_edited_end")
                or self.words_data[r].get("manual_time_edited")
                or self.words_data[r].get("manual_text_edited")
                or _is_manual_color_protected(self.words_data[r])
                for r in real_indices
            ):
                continue

            merged = self.words_data[first_real].copy()
            if len(t_indices) > 1:
                combo_text = ""
                for r in real_indices:
                    w_text = str(self.words_data[r].get("text", ""))
                    if combo_text and not w_text.startswith(" ") and not w_text.startswith("-"):
                        combo_text += " " + w_text
                    else:
                        combo_text += w_text
                merged["text"] = combo_text
            else:
                combo_text = str(merged.get("text", ""))

            if "start" in self.words_data[first_real]:
                merged["start"] = self.words_data[first_real]["start"]
            merged["end"] = self.words_data[last_real].get(
                "end", self.words_data[last_real].get("start", 0.0)
            )

            script_raw = self.script_tokens[s_idx]
            is_tech = bool(re.search(r"[/.\\+\-_@#*]|\b[a-zA-Z]+[0-9]+|[0-9]+[a-zA-Z]+", script_raw))
            script_digits = re.sub(r"\D", "", script_raw)
            combo_digits = re.sub(r"\D", "", combo_text)

            p_val = next((p for t, s, p in match_pairs if s == s_idx and t in t_indices), 1)
            should_autocorrect = False
            if p_val == 0 and len(t_indices) > 1:
                should_autocorrect = True
            elif is_tech and p_val == 1:
                s_fp = super_clean(script_raw)
                c_fp = super_clean(combo_text)
                if s_fp and c_fp:
                    ratio = difflib.SequenceMatcher(None, s_fp, c_fp).ratio()
                    is_path = "/" in script_raw or "\\" in script_raw
                    if is_path:
                        if ratio >= 0.75:
                            should_autocorrect = True
                    else:
                        if ratio >= 0.80 and script_digits == combo_digits:
                            should_autocorrect = True

            if should_autocorrect:
                merged["text"] = script_raw
                merged["status"] = None
                merged["is_auto"] = False
                merged["algo_status"] = None

            self.words_data[first_real:last_real + 1] = [merged]


def run_script_comparison(
    script_text: str,
    words_data: List[Dict[str, Any]],
    *,
    mode: str = "linear",
    algo_settings: Optional[Dict[str, Any]] = None,
) -> AnalysisResult:
    """
    Canonical script-to-transcript comparison entry point.

    `mode="linear"` runs the banded linear CompareEngine. The explicit strategy
    signature is intentionally kept clean so future non-linear / storyboard modes
    (GitHub #8) can plug into the exact same contract without touching callers.
    """
    engine = CompareEngine(script_text, words_data, algo_settings=algo_settings)
    return engine.run()


def compare_script_to_transcript(
    script_text: str,
    words_data: List[Dict[str, Any]],
    algo_settings: Optional[Dict[str, Any]] = None,
) -> AnalysisResult:
    return run_script_comparison(script_text, words_data, mode="linear", algo_settings=algo_settings)


def calculate_script_missing_ranges(text_content: str, missing_indices: Sequence[int]) -> List[Tuple[int, int]]:
    """Maps missing word indices to character ranges in raw script text."""
    if not missing_indices or not text_content:
        return []
    tokens_map = []
    for m in re.finditer(r"\S+", text_content):
        clean = m.group().strip(_EDGE_STRIP_CHARS)
        if clean:
            tokens_map.append(m)
    ranges = []
    for idx in missing_indices:
        if 0 <= idx < len(tokens_map):
            m = tokens_map[idx]
            ranges.append((m.start(), m.end()))
    return ranges


# ==========================================
# SIDE-BY-SIDE VIEW ALIGNMENT
# ==========================================

def _split_paragraph_into_sentences(para: str) -> List[str]:
    """
    Splits a single paragraph into sentences using Unicode uppercase detection
    while avoiding false breaks after common abbreviations (np., ok., dr., etc.)
    and short list numbers (1., 2.).
    """
    if not para:
        return []
    tokens = para.split(" ")
    sentences: List[str] = []
    cur: List[str] = []

    for idx, tok in enumerate(tokens):
        cur.append(tok)
        if idx + 1 >= len(tokens):
            continue
        nxt = tokens[idx + 1]
        if not nxt:
            continue
        # Next token must start with an uppercase Unicode letter, digit, or opening quote + uppercase
        nxt_core = nxt.lstrip("\"'(\u201e\u201c\u00ab[")
        if not nxt_core or not (nxt_core[0].isupper() or nxt_core[0].isdigit()):
            continue

        stripped_end = tok.rstrip("\"'”»)]}")
        if not stripped_end:
            continue
        if stripped_end.endswith("...") or stripped_end.endswith("\u2026"):
            continue
        if stripped_end[-1] not in (".", "!", "?", "\u3002", "\uff1f", "\uff01"):
            continue

        low_tok = stripped_end.lower()
        # Do not split on known abbreviations or numbered list items like "1." / "2."
        if low_tok in _ABBREV_ENDINGS:
            continue
        if stripped_end.endswith(".") and stripped_end[:-1].isdigit() and len(stripped_end) <= 4:
            continue
        # Single-letter initial like "J." or "A."
        if stripped_end.endswith(".") and len(stripped_end) == 2 and stripped_end[0].isalpha():
            continue

        sentences.append(" ".join(cur).strip())
        cur = []

    if cur:
        sentences.append(" ".join(cur).strip())
    return [s for s in sentences if s]


def _script_lines_for_side_by_side(script_text: str) -> List[str]:
    """
    Splits the script into logical rows for Side-by-Side display:
    - Preserves double newlines (paragraphs).
    - Collapses single hard wraps inside a paragraph.
    - Splits paragraphs into sentences with Unicode-aware abbreviation protection.
    - Subdivides very long sentences at logical pauses (>= 12 words).
    """
    if not script_text:
        return []
    text = unicodedata.normalize("NFKC", script_text).replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = re.split(r"\n\s*\n", text)
    final_rows: List[str] = []

    for para in paragraphs:
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue

        for sentence in _split_paragraph_into_sentences(para):
            sentence = sentence.strip()
            if not re.search(r"\w", sentence):
                continue

            chunks = re.split(r"([,;:\u2014\u2013]+|\.{2,}|\u2026)\s+", sentence)
            sub_rows: List[str] = []
            curr_str = ""
            curr_words = 0

            i = 0
            while i < len(chunks):
                text_part = chunks[i]
                punct_part = chunks[i + 1] if i + 1 < len(chunks) else ""
                segment = text_part + punct_part
                seg_words = len(segment.split())

                if curr_words == 0:
                    curr_str = segment
                    curr_words = seg_words
                elif curr_words >= 12:
                    sub_rows.append(curr_str.strip())
                    curr_str = segment
                    curr_words = seg_words
                else:
                    curr_str += " " + segment
                    curr_words += seg_words
                i += 2

            if curr_str:
                if curr_words < 3 and sub_rows:
                    sub_rows[-1] += " " + curr_str.strip()
                else:
                    sub_rows.append(curr_str.strip())

            for r in sub_rows:
                if re.search(r"\w", r):
                    final_rows.append(r)

    if not final_rows:
        return [script_text.strip()] if script_text.strip() else []
    return final_rows


def _tokens_from_words_data(words_data: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Extracts displayable tokens for Side-by-Side alignment.

    INVARIANT (Point 9, Decision 3A): Preserves [inaudible] / (...) tokens so they
    remain visible in Side-by-Side view and respect the 'Show inaudible fragments' toggle.
    """
    tokens: List[Dict[str, Any]] = []
    prev_was_inaud = False
    for idx, w in enumerate(words_data or ()):
        if not isinstance(w, dict):
            continue
        if w.get("type") == "silence":
            continue
        is_inaud = bool(w.get("is_inaudible") or w.get("type") == "inaudible")
        if is_inaud:
            # Collapse contiguous inaudible runs into a single (...) token, matching normal view
            if prev_was_inaud:
                continue
            prev_was_inaud = True
            tokens.append({
                "text": "(...)",
                "clean": "",
                "status": w.get("status"),
                "word_id": w.get("id", idx),
                "is_segment_start": w.get("is_segment_start", False),
                "is_inaudible": True,
                "start": w.get("start", 0.0),
                "original_word": w,
            })
            continue

        clean = super_clean(w.get("text", ""))
        if clean:
            prev_was_inaud = False
            tokens.append({
                "text": str(w.get("text", "")).strip(),
                "clean": clean,
                "status": w.get("status"),
                "word_id": w.get("id", idx),
                "is_segment_start": w.get("is_segment_start", False),
                "is_inaudible": False,
                "start": w.get("start", 0.0),
                "original_word": w,
            })
    return tokens


def _side_by_side_text_from_transcript_tokens(tokens: Sequence[Dict[str, Any]]) -> str:
    if not tokens:
        return ""
    parts: List[str] = []
    prev_repeat = False
    for tok in tokens:
        is_repeat = tok.get("status") == "repeat"
        if is_repeat and parts and not prev_repeat:
            parts.append("\n")
        elif parts and parts[-1] != "\n":
            parts.append(" ")
        parts.append(tok.get("text", ""))
        prev_repeat = is_repeat
    return "".join(parts).strip()


def build_side_by_side_alignment(script_text: str, words_data: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Builds aligned rows for the Side-by-Side comparison view using the persisted
    `script_word_idx` (or legacy `_dp_script_index`) contract.
    """
    script_lines = _script_lines_for_side_by_side(script_text)
    trans_tokens = _tokens_from_words_data(words_data)

    if not script_lines and not trans_tokens:
        return []

    script_tokens = []
    for line_idx, line in enumerate(script_lines):
        for match in re.finditer(r"\S+", line):
            raw = match.group(0)
            clean = super_clean(raw)
            if clean:
                script_tokens.append({"text": raw, "clean": clean, "line": line_idx})

    if not script_tokens and not trans_tokens:
        return []

    trans_line_map = [-1] * len(trans_tokens)

    for ti, t in enumerate(trans_tokens):
        if t.get("is_inaudible"):
            continue
        orig_word = t.get("original_word", {})
        s_idx = orig_word.get("script_word_idx")
        if s_idx is None:
            s_idx = orig_word.get("_dp_script_index")

        # Use algo_status when user manually painted a matched word so manual colors don't break alignment
        eff_status = orig_word.get("algo_status") if _is_manual_color_protected(orig_word) else t.get("status")
        if s_idx is not None and 0 <= s_idx < len(script_tokens) and eff_status not in ("bad", "repeat"):
            trans_line_map[ti] = script_tokens[s_idx]["line"]

    # Identify short 'bad' blocks (<= 3 words) to keep inline instead of splitting into improv rows
    for ti in range(len(trans_tokens)):
        trans_tokens[ti]["is_inline_bad"] = False

    bad_blocks = []
    current_block = []
    for ti, t in enumerate(trans_tokens):
        orig_word = t.get("original_word", {})
        eff_status = orig_word.get("algo_status") if _is_manual_color_protected(orig_word) else t.get("status")
        if not t.get("is_inaudible") and eff_status == "bad":
            current_block.append(ti)
        else:
            if current_block:
                bad_blocks.append(current_block)
                current_block = []
    if current_block:
        bad_blocks.append(current_block)

    for block in bad_blocks:
        if len(block) <= 3:
            for ti in block:
                trans_tokens[ti]["is_inline_bad"] = True

    def _is_pure_long_bad(tok: Dict[str, Any]) -> bool:
        if tok.get("is_inaudible"):
            return False
        ow = tok.get("original_word", {})
        eff = ow.get("algo_status") if _is_manual_color_protected(ow) else tok.get("status")
        return eff == "bad" and not tok.get("is_inline_bad")

    def _is_attachable(tok: Dict[str, Any]) -> bool:
        if tok.get("is_inaudible") or tok.get("is_inline_bad"):
            return True
        ow = tok.get("original_word", {})
        eff = ow.get("algo_status") if _is_manual_color_protected(ow) else tok.get("status")
        return eff == "repeat"

    # Backward-fill attaches retakes, inline errors, and [inaudible] runs to the upcoming matched line
    last_matched_line = -1
    for ti in range(len(trans_tokens) - 1, -1, -1):
        tok = trans_tokens[ti]
        if _is_pure_long_bad(tok):
            continue
        if trans_line_map[ti] != -1:
            last_matched_line = trans_line_map[ti]
        elif _is_attachable(tok) and last_matched_line != -1:
            trans_line_map[ti] = last_matched_line

    # Forward-fill handles trailing retakes / [inaudible] at EOF
    last_matched_line = -1
    for ti, tok in enumerate(trans_tokens):
        if _is_pure_long_bad(tok):
            continue
        if trans_line_map[ti] != -1:
            last_matched_line = trans_line_map[ti]
        elif _is_attachable(tok) and trans_line_map[ti] == -1 and last_matched_line != -1:
            trans_line_map[ti] = last_matched_line

    # Bridge-fill keeps isolated tokens between two chunks of the same line together
    for ti, tok in enumerate(trans_tokens):
        if trans_line_map[ti] != -1 or _is_pure_long_bad(tok):
            continue
        prev_line = -1
        for pi in range(ti - 1, -1, -1):
            if trans_line_map[pi] != -1:
                prev_line = trans_line_map[pi]
                break
        next_line = -1
        for ni in range(ti + 1, len(trans_tokens)):
            if trans_line_map[ni] != -1:
                next_line = trans_line_map[ni]
                break
        if prev_line != -1 and prev_line == next_line:
            trans_line_map[ti] = prev_line
        elif not _is_pure_long_bad(tok):
            if prev_line != -1:
                trans_line_map[ti] = prev_line
            elif next_line != -1:
                trans_line_map[ti] = next_line

    groups: List[Tuple[int, List[Dict[str, Any]]]] = []
    current_line = None
    current_toks: List[Dict[str, Any]] = []
    for ti, tok in enumerate(trans_tokens):
        line = trans_line_map[ti]
        if line == current_line:
            current_toks.append(tok)
        else:
            if current_toks:
                groups.append((current_line, current_toks))
            current_line = line
            current_toks = [tok]
    if current_toks:
        groups.append((current_line, current_toks))

    used_script_lines = {line_idx for line_idx, _ in groups if line_idx is not None and line_idx != -1}
    final_rows: List[Dict[str, Any]] = []
    emitted_script_lines = set()

    for line_idx, toks in groups:
        if line_idx is not None and line_idx != -1:
            for sl in range(line_idx):
                if sl not in emitted_script_lines and sl not in used_script_lines:
                    final_rows.append({
                        "script_text": script_lines[sl],
                        "transcript_tokens": [],
                        "transcript_text": "",
                        "script_kind": "missing",
                        "transcript_kind": "missing_gap",
                    })
                    emitted_script_lines.add(sl)

        if line_idx is None or line_idx == -1:
            final_rows.append({
                "script_text": "",
                "transcript_tokens": toks,
                "transcript_text": " ".join(t.get("text", "") for t in toks),
                "script_kind": "improv_gap",
                "transcript_kind": "improv",
                "_is_interruption": True,
            })
        else:
            is_interruption = line_idx in emitted_script_lines
            if is_interruption:
                script_line_text = ""
            else:
                script_line_text = script_lines[line_idx] if line_idx < len(script_lines) else ""
                emitted_script_lines.add(line_idx)
            final_rows.append({
                "script_text": script_line_text,
                "transcript_tokens": toks,
                "transcript_text": " ".join(t.get("text", "") for t in toks),
                "script_kind": "normal",
                "transcript_kind": "normal",
                "_is_interruption": is_interruption,
            })

    for sl in range(len(script_lines)):
        if sl not in emitted_script_lines:
            final_rows.append({
                "script_text": script_lines[sl],
                "transcript_tokens": [],
                "transcript_text": "",
                "script_kind": "missing",
                "transcript_kind": "missing_gap",
            })

    def is_clean_normal(r: Dict[str, Any]) -> bool:
        if r.get("script_kind") != "normal":
            return False
        for t in r.get("transcript_tokens", []):
            if t.get("status") in ("bad", "repeat"):
                return False
        return True

    merged_rows: List[Dict[str, Any]] = []
    for row in final_rows:
        if merged_rows and row["script_kind"] == "missing" and merged_rows[-1]["script_kind"] == "missing":
            merged_rows[-1]["script_text"] += "\n\n" + row["script_text"]
        elif merged_rows and row["script_kind"] == "improv_gap" and merged_rows[-1]["script_kind"] == "improv_gap":
            merged_rows[-1]["transcript_tokens"].extend(row["transcript_tokens"])
            if merged_rows[-1]["transcript_text"] and row["transcript_text"]:
                merged_rows[-1]["transcript_text"] += " " + row["transcript_text"]
            else:
                merged_rows[-1]["transcript_text"] += row["transcript_text"]
        elif merged_rows and is_clean_normal(row) and is_clean_normal(merged_rows[-1]):
            sentence_count = merged_rows[-1]["script_text"].count("\n\n") + 1
            if sentence_count < 2:
                merged_rows[-1]["script_text"] += "\n\n" + row["script_text"]
                merged_rows[-1]["transcript_tokens"].extend(row["transcript_tokens"])
                if merged_rows[-1]["transcript_text"] and row["transcript_text"]:
                    merged_rows[-1]["transcript_text"] += " " + row["transcript_text"]
                else:
                    merged_rows[-1]["transcript_text"] += row["transcript_text"]
            else:
                merged_rows.append(row)
        else:
            merged_rows.append(row)

    return merged_rows
