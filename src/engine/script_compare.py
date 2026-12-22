#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: script_compare.py
ROLE: Core Engine (Compare v2.5 "Signal + Script" Alignment & Side-by-Side View Model)
DESCRIPTION:
Language-agnostic, memory-safe script-to-transcript alignment engine (v2.5) combining:
  1. True Damerau-Levenshtein edit distance (eliminating bag-of-chars anagram false positives)
     + universal morphological stem + multilingual phonetic equivalence (Decision 3A)
  2. Bidirectional (symmetric) multilingual spoken-number/year/decimal/percent expansion via
     `num2words` (script digits <-> spoken words AND spoken script words <-> Whisper digits)
  3. Unicode CJK script-boundary tokenization (Japanese/Chinese without spaces, zero dictionaries)
  4. Anchor-guided banded DP (O(S * band) RAM) with Affine-Gap penalties (preventing retake
     puncturing and protecting complete takes against aborted later fragments, Decision 4A)
  5. Layered phonetic-stream gap refiner (rescues split phonetic brand/tech names like
     `Nginx` <-> `Engine X`, `CTranslate2` <-> `see translate two`, `PySide6` <-> `Pie Side 6`
     only inside leftover bounded gaps, with zero regression risk on Pass 1 matches)
  6. Local adjacent word-swap guard (`szybki i prosty` -> `prosty i szybki` marked green typo
     instead of red cut) + bracketed director-cue (`[B-ROLL]`, `[PAUZA]`) filtering (Decision 2A)
  7. Streaming O(1)-RAM WAV acoustic sidecar (`AcousticStreamReader` from Standalone v6.1) +
     Whisper word confidence (`prob`) for quiet off-mic aside separation and slip rescue
  8. Pure information-theoretic Zipf/IDF weighting, protected short-word stutters, lightweight
     out-of-order paragraph recovery, and strict protection of manual colors/locks/edits/[inaudible].
"""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
import difflib
import math
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from osdoc import log_info

try:
    from anyascii import anyascii as _anyascii  # type: ignore
except Exception:
    _anyascii = None

try:
    from num2words import num2words as _num2words  # type: ignore
except Exception:
    _num2words = None


# ==========================================
# CONSTANTS & UNICODE NORMALIZATION
# ==========================================

THRESH_LONG = 0.80
THRESH_MID = 0.75
THRESH_SHORT = 0.70

_EDGE_STRIP_CHARS = ".,?!:;\"'\u201e\u201d\u201c\u2018\u2019\u00ab\u00bb()[]{}\u2026\u2014\u2013-"

_PL_DIACRITIC_FOLD = {
    "ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n",
    "ó": "o", "ś": "s", "ź": "z", "ż": "z",
}

# Only internal technical symbols (NEVER edge hyphens like '-this' or 'prze-')
_INTERNAL_SYMBOL_MAP = {
    "+": "plus",
    "=": "equals",
    "@": "at",
    "#": "hash",
    "*": "star",
    "&": "and",
    "%": "percent",
}

# Small fallback map only used when `num2words` is unavailable
_FALLBACK_NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "jeden": "1", "dwa": "2", "trzy": "3", "cztery": "4",
    "pięć": "5", "piec": "5", "sześć": "6", "szesc": "6", "siedem": "7",
    "osiem": "8", "dziewięć": "9", "dziewiec": "9", "dziesięć": "10", "dziesiec": "10",
}

# Language-universal spoken words for the Unicode '%' symbol and decimal separator
_PERCENT_SPOKEN_STEMS = {
    "percent", "procent", "prozent", "pourcent", "porciento", "cento", "protsent", "vidsotk",
}
_DECIMAL_SEP_STEMS = {
    "point", "dot", "comma", "przecinek", "kropka", "komma", "virgule", "coma", "virgola", "zapyat", "koma",
}

# Supported num2words language codes
_NUM2WORDS_LANG_MAP = {
    "en": "en", "pl": "pl", "de": "de", "es": "es", "fr": "fr",
    "it": "it", "nl": "nl", "pt": "pt", "ru": "ru", "uk": "uk",
    "cs": "cz", "tr": "tr", "sv": "sv", "no": "no", "da": "da",
    "fi": "fi", "hu": "hu", "ro": "ro", "sr": "sr", "sl": "sl",
    "ar": "ar", "ja": "ja", "ko": "ko", "vi": "vi", "id": "id",
}

# Legacy compatibility export (Compare v2 core uses corpus Zipf/IDF, not static stop-word lists)
MULTILINGUAL_STOP_WORDS = {
    "the", "it", "and", "to", "you", "is", "a", "an", "in", "on", "at", "of", "or",
    "w", "i", "na", "z", "do", "o", "nie", "to", "się", "sie", "że", "jest", "ale",
}

# Common abbreviations that should not trigger false sentence splits in Side-by-Side view.
_ABBREV_ENDINGS = {
    "np.", "ok.", "dr.", "prof.", "mgr.", "inż.", "itd.", "itp.", "tzn.", "tj.",
    "m.in.", "nr.", "ul.", "al.", "str.", "pkt.", "ust.", "art.", "godz.", "min.", "sek.",
    "e.g.", "i.e.", "vs.", "etc.", "mr.", "mrs.", "ms.", "st.", "no.", "vol.", "fig.", "ca.",
    "z.b.", "bzw.", "usw.", "vgl.", "d.h.", "approx.",
}

_NEG_INF = -1e15
_SENTENCE_END_PUNCT = (".", "!", "?", "\u3002", "\uff1f", "\uff01")
_NUMERIC_TOKEN_RE = re.compile(
    r"^(?P<prefix>[$€£¥])?(?P<num>\d+(?:[.,]\d+)?)(?P<suffix>%|°|st|nd|rd|th|r)?$",
    re.IGNORECASE,
)
# Bounded bracketed director cues in scripts (e.g. [B-ROLL: ...], [PAUZA 2s], [MUZYKA]).
# Capped to single-line <= 160 chars so an unclosed '[' can never swallow the rest of a script.
_DIRECTOR_CUE_RE = re.compile(r"\[[^\[\]\n]{1,160}\]")
_CJK_PUNCT_STRIP = "\u3000\u3001\u3002\uff0c\uff0e\uff01\uff1f\uff1a\uff1b\u300c\u300d\u300e\u300f\u3010\u3011\uff08\uff09"
_EDGE_STRIP_ALL = _EDGE_STRIP_CHARS + _CJK_PUNCT_STRIP


def _is_cjk_char(ch: str) -> bool:
    """True for Han/Hiragana/Katakana characters in space-less East Asian scripts."""
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x3040 <= cp <= 0x309F
        or 0x30A0 <= cp <= 0x30FF
        or 0xF900 <= cp <= 0xFAFF
    )


def _has_cjk(text: str) -> bool:
    return any(_is_cjk_char(ch) for ch in (text or ""))


def _mask_director_cues(text: str) -> str:
    """Replaces balanced `[...]` director cues with equal-length spaces, preserving char offsets."""
    if not text or "[" not in text:
        return text or ""
    return _DIRECTOR_CUE_RE.sub(lambda m: " " * len(m.group(0)), text)


def _is_director_cue_only_line(line: str) -> bool:
    """True when a script row contains `[...]` director notes and zero spoken words outside brackets."""
    if not line or "[" not in line:
        return False
    if not _DIRECTOR_CUE_RE.search(line):
        return False
    remainder = _DIRECTOR_CUE_RE.sub(" ", line)
    return not bool(re.search(r"\w", remainder))


def _iter_alignment_tokens(text: str, strip_director_cues: bool = True) -> List[Tuple[str, int, int]]:
    """
    Canonical script tokenizer returning `(token_lower, start_idx, end_idx)` tuples.
    INVARIANT (Compare v2.5): Shared across `tokenize_v5`, `calculate_script_missing_ranges`,
    and `build_side_by_side_alignment` so script_word_idx aligns 1-to-1 everywhere.
    - Masks `[...]` director cues without shifting character offsets.
    - Splits space-less CJK (Japanese/Chinese) runs into per-character units while keeping
      contiguous Latin/digit tokens intact (`今日はDaVinci` -> `今`, `日`, `は`, `davinci`).
    """
    if not text:
        return []
    work = _mask_director_cues(text) if strip_director_cues else text
    out: List[Tuple[str, int, int]] = []
    for m in re.finditer(r"\S+", work):
        raw = m.group(0)
        b_start = m.start()
        b_end = m.end()
        # Trim leading edge punctuation while advancing char offset
        l_idx = 0
        r_idx = len(raw)
        while l_idx < r_idx and raw[l_idx] in _EDGE_STRIP_ALL:
            l_idx += 1
        while r_idx > l_idx and raw[r_idx - 1] in _EDGE_STRIP_ALL:
            r_idx -= 1
        if l_idx >= r_idx:
            continue
        core = raw[l_idx:r_idx]
        c_start = b_start + l_idx
        c_end = b_start + r_idx

        if not _has_cjk(core):
            out.append((core.lower(), c_start, c_end))
            continue

        # CJK-aware split: emit each CJK char individually and keep non-CJK runs contiguous
        i = 0
        n_core = len(core)
        while i < n_core:
            ch = core[i]
            if _is_cjk_char(ch):
                out.append((ch, c_start + i, c_start + i + 1))
                i += 1
            elif ch in _EDGE_STRIP_ALL:
                i += 1
            else:
                j = i
                while j < n_core and not _is_cjk_char(core[j]) and core[j] not in _CJK_PUNCT_STRIP:
                    j += 1
                sub = core[i:j].strip(_EDGE_STRIP_ALL)
                if sub:
                    sub_off = core.find(sub, i, j)
                    s_pos = c_start + (sub_off if sub_off >= 0 else i)
                    out.append((sub.lower(), s_pos, s_pos + len(sub)))
                i = j
    return out


def fold_diacritics_text(text: str) -> str:
    """Folds Polish, European, and non-Latin scripts into a clean lowercase ASCII-like base string."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    out = []
    for ch in s:
        if ch in _PL_DIACRITIC_FOLD:
            out.append(_PL_DIACRITIC_FOLD[ch])
        elif ord(ch) < 128:
            out.append(ch)
        else:
            decomp = unicodedata.normalize("NFKD", ch)
            kept = [part for part in decomp if not unicodedata.combining(part)]
            if kept and ord(kept[0]) < 128:
                out.append("".join(kept))
            elif _anyascii is not None:
                out.append(_anyascii(ch).lower())
            else:
                out.append(ch)
    return "".join(out)


def super_clean(text: Any) -> str:
    """
    Normalizes NFKC, strips edge punctuation/stutter-hyphens FIRST (so '-this,' becomes
    'this', never 'minusthis'), maps internal tech symbols (+, =, @, #, *, &, %),
    and normalizes basic standalone number words.
    """
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).strip().lower()
    # INVARIANT (Compare v2): Strip leading/trailing punctuation and stutter dashes BEFORE symbol mapping
    # so '-this,' -> 'this' and 'prze-' -> 'prze' instead of turning '-' into 'minus'.
    s = s.strip(_EDGE_STRIP_ALL)
    if not s:
        return ""
    for sym, word in _INTERNAL_SYMBOL_MAP.items():
        if sym in s:
            s = s.replace(sym, word)
    cleaned = re.sub(r"[^\w]", "", s).replace("_", "")
    return _FALLBACK_NUMBER_WORDS.get(cleaned, cleaned)


def tokenize_v5(text: str) -> List[str]:
    """
    Tokenization v5.3 (Unicode, CJK & Director-Cue safe):
    1. NFKC normalization + lowercase.
    2. Masks `[...]` director cues (e.g. `[B-ROLL]`, `[PAUZA 2s]`) so they never distort alignment.
    3. Splits CJK space-less runs cleanly into character units while keeping Latin/digit words intact.
    4. Strips edge punctuation while preserving internal tech punctuation (`192.168.0.1`, `50%`, `23,976`).
    """
    if not text:
        return []
    norm = unicodedata.normalize("NFKC", text)
    return [tok for tok, _s, _e in _iter_alignment_tokens(norm, strip_director_cues=True)]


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
# TRUE EDIT DISTANCE, STEMS & PHONETICS
# ==========================================

def damerau_levenshtein_similarity(s1: str, s2: str) -> float:
    """
    Exact Optimal String Alignment (Damerau-Levenshtein) similarity in [0.0, 1.0].
    Eliminates bag-of-characters anagram false positives (e.g. 'stali' vs 'listę', 'do' vs 'od').
    """
    if s1 == s2:
        return 1.0
    l1, l2 = len(s1), len(s2)
    if l1 == 0 or l2 == 0:
        return 0.0
    max_l = l1 if l1 >= l2 else l2

    # Fast length-difference bound
    if abs(l1 - l2) / max_l > 0.65:
        return 0.0

    # 2-row + prev-prev-row DP (O(min(l1, l2)) memory, tiny strings ~3-15 chars)
    prev2 = None
    prev1 = list(range(l2 + 1))
    for i in range(1, l1 + 1):
        curr = [i] + [0] * l2
        c1 = s1[i - 1]
        for j in range(1, l2 + 1):
            c2 = s2[j - 1]
            cost = 0 if c1 == c2 else 1
            ins = curr[j - 1] + 1
            dele = prev1[j] + 1
            sub = prev1[j - 1] + cost
            best = ins if ins < dele else dele
            if sub < best:
                best = sub
            if prev2 is not None and i > 1 and j > 1 and c1 == s2[j - 2] and s1[i - 2] == c2:
                trans = prev2[j - 2] + cost
                if trans < best:
                    best = trans
            curr[j] = best
        prev2 = prev1
        prev1 = curr
    return 1.0 - (prev1[l2] / max_l)


def simplified_metaphone(word: str) -> str:
    """
    Multilingual diacritic- and digraph-aware phonetic key.
    Handles Polish/Slavic/European homophones (morze/może, ch/h, rz/ż, ó/u, sz/sh, ph/f, tion/shun).
    """
    if not word:
        return ""
    s = unicodedata.normalize("NFKC", str(word)).lower()
    # Preserve Polish/Slavic phonetic equivalences BEFORE generic folding
    s = s.replace("rz", "z").replace("ż", "z").replace("ź", "z")
    s = s.replace("ch", "h").replace("ó", "u")
    s = s.replace("sz", "S").replace("sh", "S").replace("sch", "S")
    s = s.replace("cz", "C").replace("dz", "Z").replace("dż", "Z").replace("dź", "Z")
    s = s.replace("ph", "f").replace("tion", "Sn").replace("sion", "Sn")
    s = s.replace("ck", "k").replace("qu", "k").replace("w", "v")
    s = fold_diacritics_text(s)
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


def common_prefix_len(a: str, b: str) -> int:
    lim = len(a) if len(a) < len(b) else len(b)
    i = 0
    while i < lim and a[i] == b[i]:
        i += 1
    return i


def is_inflection_or_stem_match(f1: str, f2: str) -> bool:
    """
    Language-agnostic morphological stem check (works for Polish declensions,
    English -ed/-ing/-s, German/French/Spanish inflections with zero dictionaries).
    """
    l1, l2 = len(f1), len(f2)
    if l1 < 4 or l2 < 4:
        return False
    max_l = l1 if l1 >= l2 else l2
    min_l = l2 if l1 >= l2 else l1
    if (min_l / max_l) < 0.55:
        return False
    cpl = common_prefix_len(f1, f2)
    # e.g. 'sprawdz' vs 'sprawdzmy' (cpl=7/9=0.78), 'ustawienie' vs 'ustawienia' (cpl=9/10=0.90),
    # 'dwudziesty' vs 'dwudziestym' (cpl=10/11=0.91), 'export' vs 'exported' (cpl=6/8=0.75)
    return (cpl >= 5 and (cpl / max_l) >= 0.60) or (cpl >= 4 and (cpl / max_l) >= 0.72)


def _ortho_homophone_norm(word: str) -> str:
    """
    Normalizes only genuine orthographic homophone digraphs (rz/ż/ź, ch/h, ó/u, ph/f, ck/k, qu/k)
    WITHOUT stripping vowels or collapsing doubled letters (so 'helo' vs 'hello' stays a green typo).
    """
    s = unicodedata.normalize("NFKC", str(word or "")).lower()
    s = s.replace("rz", "z").replace("ż", "z").replace("ź", "z")
    s = s.replace("ch", "h").replace("ó", "u")
    s = s.replace("ph", "f").replace("ck", "k").replace("qu", "k")
    return fold_diacritics_text(s)


def is_true_homophone(w1: str, _ph1: str, w2: str, _ph2: str) -> bool:
    """
    Decision 3A: Recognizes genuine ASR orthographic homophones ('morze' vs 'może',
    'chleb' vs 'hleb', 'mórz' vs 'móż', 'phone' vs 'fone') while keeping spelling typos
    ('helo' vs 'hello') and inflectional changes ('export' vs 'exported', 'ustawienia' vs
    'ustawienie') as green typos.
    """
    if not w1 or not w2:
        return False
    n1 = _ortho_homophone_norm(w1)
    n2 = _ortho_homophone_norm(w2)
    return bool(n1 and n1 == n2)


def calculate_similarity(s1: str, s2: str) -> float:
    return damerau_levenshtein_similarity(s1, s2)


def check_fuzzy_match(s1: str, s2: str, fuzzy_thresh: float = THRESH_LONG) -> bool:
    """True Damerau-Levenshtein + morphological stem + phonetic fuzzy match (anagram-safe)."""
    c1 = super_clean(s1)
    c2 = super_clean(s2)
    if not c1 or not c2:
        return False
    if c1 == c2:
        return True

    f1 = fold_diacritics_text(c1)
    f2 = fold_diacritics_text(c2)
    if f1 and f1 == f2:
        return True

    l1, l2 = len(f1), len(f2)
    max_l = l1 if l1 >= l2 else l2
    min_l = l2 if l1 >= l2 else l1
    if max_l > 0 and (min_l / max_l) < 0.45:
        return False

    # Reject short 2-3 letter transpositions/anagrams ('od' vs 'do', 'na' vs 'an')
    if max_l <= 3:
        return False

    sim = damerau_levenshtein_similarity(f1, f2)
    thresh = fuzzy_thresh
    if max_l <= 7:
        thresh = min(thresh, THRESH_MID)

    if sim >= thresh:
        return True

    if is_inflection_or_stem_match(f1, f2):
        return True

    if sim >= 0.62:
        ph1 = simplified_metaphone(c1)
        ph2 = simplified_metaphone(c2)
        if ph1 and ph2 and ph1 == ph2:
            return True

    return False


# ==========================================
# MULTILINGUAL NUMBER EXPANSION (num2words)
# ==========================================

def _detect_script_language(script_text: str, explicit_lang: Optional[str] = None) -> str:
    """Resolves num2words language code from Whisper meta_language or lightweight Unicode heuristic."""
    if explicit_lang:
        code = str(explicit_lang).strip().lower().split("-")[0].split("_")[0]
        if code in _NUM2WORDS_LANG_MAP:
            return _NUM2WORDS_LANG_MAP[code]
    if not script_text:
        return "en"
    sample = script_text[:4000]
    if any(ch in sample for ch in "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ"):
        return "pl"
    if any(ch in sample for ch in "äöüßÄÖÜ"):
        return "de"
    if any(ch in sample for ch in "їєґЇЄҐ"):
        return "uk"
    if any("\u0400" <= ch <= "\u04ff" for ch in sample):
        return "ru"
    if any(ch in sample for ch in "çéèêëàâîïôùûÇ"):
        return "fr"
    if any(ch in sample for ch in "ñ¿¡"):
        return "es"
    return "en"


def _num2words_tokens(val: Any, lang: str, to: str = "cardinal") -> List[str]:
    if _num2words is None:
        return []
    try:
        phrase = _num2words(val, lang=lang, to=to)
    except Exception:
        return []
    # Split hyphens & whitespace into folded tokens (e.g. 'twenty-six' -> ['twenty', 'six'])
    raw_toks = re.split(r"[\s\-]+", str(phrase).strip())
    out = []
    for rt in raw_toks:
        f = fold_diacritics_text(re.sub(r"[^\w]", "", rt))
        if f and f != "and":  # 'two thousand (and) twenty six' -> allow optional 'and'
            out.append(f)
    return out


def _expand_numeric_script_token(raw_token: str, lang: str) -> List[List[str]]:
    """
    Expands a numeric script token ('2026', '50%', '15', '2500', '23,976', '23.976')
    into candidate spoken token sequences (folded) for multi-word exact DP matching.
    Returns [] for non-numeric tokens.
    """
    tok = unicodedata.normalize("NFKC", str(raw_token or "")).strip(".,?!:;\"'\u201e\u201d()[]{}")
    m = _NUMERIC_TOKEN_RE.match(tok)
    if not m:
        return []

    num_str = m.group("num")
    suffix = (m.group("suffix") or "").lower()
    has_pct = (suffix == "%")
    is_decimal = ("." in num_str or "," in num_str)

    langs_to_try = [lang]
    if lang != "en":
        langs_to_try.append("en")

    variants: List[List[str]] = []
    seen: Set[Tuple[str, ...]] = set()

    def _add(seq: List[str]) -> None:
        if not seq or len(seq) > 12:
            return
        t = tuple(seq)
        if t not in seen:
            seen.add(t)
            variants.append(seq)

    for cur_lang in langs_to_try:
        if is_decimal:
            norm_dec = num_str.replace(",", ".")
            int_part_s, frac_part_s = norm_dec.split(".", 1)
            try:
                f_val = float(norm_dec)
                int_val = int(int_part_s)
            except ValueError:
                continue

            # 1. Standard num2words decimal reading ('dwadziescia trzy przecinek dziewiecset siedemdziesiat szesc')
            full_dec = _num2words_tokens(f_val, cur_lang, "cardinal")
            if full_dec:
                _add(full_dec)
                if has_pct:
                    _add(full_dec + ["__PCT__"])

            # 2. Digit-by-digit fractional reading ('dwadziescia trzy przecinek dziewiec siedem szesc')
            int_toks = _num2words_tokens(int_val, cur_lang, "cardinal")
            digit_toks: List[str] = []
            for dch in frac_part_s:
                if dch.isdigit():
                    dt = _num2words_tokens(int(dch), cur_lang, "cardinal")
                    if dt:
                        digit_toks.extend(dt)
            if int_toks and digit_toks:
                _add(int_toks + ["__DEC__"] + digit_toks)
                _add(int_toks + digit_toks)
                if has_pct:
                    _add(int_toks + ["__DEC__"] + digit_toks + ["__PCT__"])
            # 3. Fractional read as integer ('23,976' -> int + sep + 976)
            try:
                frac_int_toks = _num2words_tokens(int(frac_part_s), cur_lang, "cardinal")
                if int_toks and frac_int_toks:
                    _add(int_toks + ["__DEC__"] + frac_int_toks)
                    if has_pct:
                        _add(int_toks + ["__DEC__"] + frac_int_toks + ["__PCT__"])
            except ValueError:
                pass
        else:
            try:
                i_val = int(num_str)
            except ValueError:
                continue
            if i_val > 999_999_999:
                continue

            card = _num2words_tokens(i_val, cur_lang, "cardinal")
            if card:
                _add(card)
                if has_pct:
                    _add(card + ["__PCT__"])
                    # Also handle case where Whisper wrote '50' + 'procent' / 'percent'
                    _add([num_str, "__PCT__"])

            # Ordinal form (crucial for Polish/European years/dates: 'w 2026 roku' -> 'dwa tysiace dwudziestym szostym')
            if 1 <= i_val <= 3000:
                ord_toks = _num2words_tokens(i_val, cur_lang, "ordinal")
                if ord_toks:
                    _add(ord_toks)
                # Polish/Slavic year reading often uses cardinal thousands + ordinal tens/units
                if i_val >= 1900 and i_val <= 2099:
                    year_toks = _num2words_tokens(i_val, cur_lang, "year")
                    if year_toks:
                        _add(year_toks)
                    rem = i_val % 100
                    base_th = i_val - rem
                    if rem > 0:
                        th_toks = _num2words_tokens(base_th, cur_lang, "cardinal")
                        rem_ord = _num2words_tokens(rem, cur_lang, "ordinal")
                        if th_toks and rem_ord:
                            _add(th_toks + rem_ord)

    return variants


def _match_number_variant_word(variant_tok: str, trans_fold: str) -> bool:
    """
    Matches one token of a num2words expansion against an inflected or digit-normalized spoken token.
    Handles Slavic/European case inflections (e.g. Polish `sto` <-> `stu`, `dwa` <-> `dwóch`/`dwie`,
    `pięć` <-> `pięciu`, `siedem` <-> `siedmiu`, `osiem` <-> `ośmiu`, `dwieście` <-> `dwustu`,
    `dwudziesty` <-> `dwudziestym`) without matching compound numerals (`osiem` != `osiemset`,
    `pięć` != `pięćdziesiąt`) or unrelated words (`pięć` != `pies`, `sto` != `start`).
    """
    if not trans_fold:
        return False
    if variant_tok == "__PCT__":
        return any(trans_fold.startswith(st) for st in _PERCENT_SPOKEN_STEMS)
    if variant_tok == "__DEC__":
        return any(trans_fold.startswith(st) for st in _DECIMAL_SEP_STEMS)
    if variant_tok == trans_fold:
        return True
    # Also match small-number digit forms normalized by super_clean ('dwa' <-> '2', 'nine' <-> '9')
    mapped_v = _FALLBACK_NUMBER_WORDS.get(variant_tok)
    if mapped_v and mapped_v == trans_fold:
        return True

    lv, lt = len(variant_tok), len(trans_fold)
    max_l = lv if lv >= lt else lt
    min_l = lt if lv >= lt else lv
    if min_l < 3 or (min_l / max_l) < 0.55:
        return False

    cv = re.sub(r"[aeiouy]", "", variant_tok)
    ct = re.sub(r"[aeiouy]", "", trans_fold)
    cpl = common_prefix_len(variant_tok, trans_fold)

    # 1. Inflected longer number words (e.g. 'dwudziesty' <-> 'dwudziestym', 'szosty' <-> 'szostym')
    # Guarded by consonant count delta <= 1 so compound numbers ('osiem' vs 'osiemset') never collide.
    if min_l >= 5:
        if is_inflection_or_stem_match(variant_tok, trans_fold) and abs(len(cv) - len(ct)) <= 1:
            return True
        if damerau_levenshtein_similarity(variant_tok, trans_fold) >= 0.72 and abs(len(cv) - len(ct)) <= 1:
            return True
    elif lv >= 4 and lt >= 4:
        if is_inflection_or_stem_match(variant_tok, trans_fold) and abs(len(cv) - len(ct)) <= 1:
            return True

    # 2. Pure vowel-change / short case-inflection match: same starting prefix (>= 2) AND
    # identical consonant skeleton (catches 'sto'<->'stu', 'dwa'<->'dwie', 'piec'<->'pieciu',
    # 'siedem'<->'siedmiu', 'osiem'<->'osmiu' while rejecting 'sto'<->'start' and 'piec'<->'pies').
    if cpl >= 2 and cv and cv == ct and abs(lv - lt) <= 2:
        return True

    # 3. Slavic oblique case suffixes ('-ch' on 'dwa'<->'dwoch', ordinal stem 'dwusetny'<->'dwustu')
    if cpl >= 2 and cv and len(cv) >= 2:
        if ct == cv + "ch" and abs(lv - lt) <= 2:
            return True
        if cpl >= 4 and (cv.startswith(ct) or ct.startswith(cv)) and abs(len(cv) - len(ct)) <= 1 and len(ct) >= 4:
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
    if not words_data or not isinstance(words_data[0], dict):
        return {}
    head = words_data[0]
    return {
        k: v for k, v in head.items()
        if k.startswith("meta_") or k in ("clips_info", "proxy_video_path")
    }


def _restore_head_metadata(words_data: List[Dict[str, Any]], preserved: Dict[str, Any]) -> None:
    if not preserved or not words_data or not isinstance(words_data[0], dict):
        return
    head = words_data[0]
    for k, v in preserved.items():
        if k not in head:
            head[k] = v


def _ends_sentence_clean(raw_text: str) -> bool:
    s = str(raw_text or "").strip().rstrip("\"'”»)]}")
    if not s or s.endswith("...") or s.endswith("\u2026"):
        return False
    return s.endswith(_SENTENCE_END_PUNCT)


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
    Uses rare exact-match LIS anchors so partial-script reads and long digressions
    stay connected in O(S * band_radius + T) RAM.
    """
    S = len(s_rev)
    T = len(t_rev)
    if S == 0 or T == 0:
        return [0] * (S + 1), [T] * (S + 1)

    if S * T <= 120_000:
        return [0] * (S + 1), [T] * (S + 1)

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

        if len(lis_rev) >= 3:
            anchors.extend(lis_rev)
    anchors.append((S, T))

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

    j_lo = [0] * (S + 1)
    j_hi = [T] * (S + 1)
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
# COMPARE ENGINE V2 ("SIGNAL + SCRIPT")
# ==========================================

class CompareEngineBase:
    def __init__(
        self,
        script_text: str,
        words_data: List[Dict[str, Any]],
        algo_settings: Optional[Dict[str, Any]] = None,
        audio_path: Optional[str] = None,
        lang: Optional[str] = None,
    ):
        _s = algo_settings or {}
        self.algo_settings = _s
        self.fuzzy_thresh = _s.get("algo_fuzzy_threshold", 80) / 100.0
        self.retake_lookahead = int(_s.get("algo_retake_lookahead", 80))
        self.distance_penalty = float(_s.get("algo_distance_penalty", 2.0))
        self.anchor_depth = int(_s.get("algo_anchor_depth", 3))
        self.script_text = script_text or ""

        self.words_data = words_data
        self._head_meta = _capture_head_metadata(self.words_data)
        self._sanitize_numbers()
        _restore_head_metadata(self.words_data, self._head_meta)

        # Resolve audio path & language from arguments or words_data[0] metadata
        resolved_audio = audio_path or self._head_meta.get("meta_audio_path")
        self.audio_path = resolved_audio if (resolved_audio and os.path.isfile(str(resolved_audio))) else None
        resolved_lang = lang or self._head_meta.get("meta_language")
        self.lang = _detect_script_language(self.script_text, explicit_lang=resolved_lang)

        self.script_tokens = tokenize_v5(self.script_text)
        self.script_map: Dict[str, List[int]] = defaultdict(list)
        for idx, word in enumerate(self.script_tokens):
            self.script_map[word].append(idx)

        self.trans_tokens: List[str] = []
        self.trans_indices: List[int] = []

        for idx, w in enumerate(self.words_data):
            if not isinstance(w, dict):
                continue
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

            clean = unicodedata.normalize("NFKC", str(w.get("text", ""))).strip(_EDGE_STRIP_ALL).lower()
            if clean:
                self.trans_tokens.append(clean)
                self.trans_indices.append(idx)

        self.s_len = len(self.script_tokens)
        self.t_len = len(self.trans_tokens)
        self.history_map: Dict[int, int] = {}
        self.trace_map: Dict[int, int] = {}
        self.missing_script_indices: List[int] = []
        self._rel_db_by_t: List[float] = [0.0] * self.t_len
        self._info_w: Dict[str, float] = {}
        self._compute_corpus_idf()

    def _compute_corpus_idf(self) -> None:
        """
        Pure information-theoretic Zipf + IDF weighting over script + transcript tokens.
        Replaces hardcoded stop-word lists across all 99 Whisper languages.
        """
        all_folded: List[str] = []
        for tok in self.script_tokens:
            f = fold_diacritics_text(super_clean(tok))
            if f:
                all_folded.append(f)
        for tok in self.trans_tokens:
            f = fold_diacritics_text(super_clean(tok))
            if f:
                all_folded.append(f)

        n = len(all_folded)
        if n == 0:
            return
        counts = Counter(all_folded)
        max_idf = math.log((n + 2.0) / 2.0)
        for f, df in counts.items():
            lf = len(f)
            rel_freq = df / max(1, n)
            idf = math.log((n + 2.0) / (df + 1.0))
            idf_norm = (idf / max_idf) if max_idf > 1e-6 else 0.5
            if lf <= 1:
                len_w = 0.14
            elif lf == 2:
                len_w = 0.28
            elif lf == 3:
                len_w = 0.50
            elif lf == 4:
                len_w = 0.78
            else:
                len_w = 1.00
            freq_pen = 0.35 if (df >= 3 and rel_freq >= 0.018 and lf <= 4) else (0.55 if (df >= 5 and rel_freq >= 0.022) else 1.0)
            self._info_w[f] = len_w * (0.45 + 0.95 * idf_norm) * freq_pen

    def _is_glue_token(self, folded: str) -> bool:
        if not folded:
            return True
        if any(ch.isdigit() for ch in folded):
            return False
        w = self._info_w.get(folded, 0.8)
        return w < 0.45

    def _populate_acoustic_rel_db(self) -> None:
        """
        Computes O(1)-RAM per-word relative loudness (dB vs 60s rolling median voice level)
        using Standalone v6.1's AcousticStreamReader. Gracefully no-ops when WAV is absent.
        """
        if not self.audio_path or self.t_len == 0:
            return
        try:
            from engine.standalone_analyzer import AcousticStreamReader
        except Exception:
            return

        with AcousticStreamReader(self.audio_path) as reader:
            if not reader.available:
                return
            raw_db: List[Optional[float]] = [None] * self.t_len
            times: List[float] = [0.0] * self.t_len
            for k in range(self.t_len):
                w = self.words_data[self.trans_indices[k]]
                s_t = w.get("start")
                e_t = w.get("end")
                if s_t is not None and e_t is not None and float(e_t) > float(s_t) + 0.03:
                    times[k] = float(s_t)
                    raw_db[k] = reader.get_rms_db(float(s_t), float(e_t))

            valid_all = [d for d in raw_db if d is not None and d > -65.0]
            if not valid_all:
                return
            valid_all.sort()
            global_med = valid_all[len(valid_all) // 2]

            # Rolling 60-second baseline window
            left = 0
            right = 0
            for k in range(self.t_len):
                d = raw_db[k]
                if d is None:
                    self._rel_db_by_t[k] = 0.0
                    continue
                tk = times[k]
                while left < k and (tk - times[left]) > 30.0:
                    left += 1
                while right < self.t_len and (times[right] - tk) <= 30.0:
                    right += 1
                win = [raw_db[idx] for idx in range(left, right) if raw_db[idx] is not None and raw_db[idx] > -65.0]
                if len(win) >= 5:
                    win.sort()
                    base_db = win[len(win) // 2]
                else:
                    base_db = global_med
                self._rel_db_by_t[k] = float(d - base_db)

    def _sanitize_numbers(self) -> None:
        """
        Merges genuinely split decimal numbers (e.g. `0` + `.5` -> `0.5`, `23.` + `976` -> `23.976`).

        INVARIANT (Compare v2): NEVER merge numbers across an ellipsis stutter (`1020... 1080`),
        across a pause >= 0.25s, or when either word is locked/edited/manually colored.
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

        def _has_ellipsis(txt: str) -> bool:
            return ("..." in txt) or ("\u2026" in txt) or (".." in txt)

        def _small_gap(w1: Dict[str, Any], w2: Dict[str, Any]) -> bool:
            e1 = w1.get("end")
            s2 = w2.get("start")
            if e1 is None or s2 is None:
                return True
            return (float(s2) - float(e1)) < 0.25

        while i < len(self.words_data):
            w = self.words_data[i]
            if _is_protected_manual(w):
                cleaned.append(w)
                i += 1
                continue

            t1 = str(w.get("text", "")).strip()
            c1 = super_clean(t1)

            if c1 and c1.isdigit() and not _has_ellipsis(t1) and i + 1 < len(self.words_data):
                next_w = self.words_data[i + 1]
                if not _is_protected_manual(next_w) and _small_gap(w, next_w):
                    t2 = str(next_w.get("text", "")).strip()
                    c2 = super_clean(t2)

                    if not _has_ellipsis(t2):
                        # Case 1: `0` and `.5`
                        if c2 and c2.isdigit() and len(t2) > 1 and t2[0] in ".," and t2[1].isdigit():
                            merged = w.copy()
                            merged["text"] = t1 + t2
                            merged["end"] = next_w.get("end", w.get("end"))
                            cleaned.append(merged)
                            i += 2
                            continue

                        # Case 3: `0.` and `5` (ONLY single trailing dot/comma, never `1020...`!)
                        if c2 and c2.isdigit() and len(t1) > 1 and t1[-1] in ".," and t1[-2].isdigit():
                            merged = w.copy()
                            merged["text"] = t1 + t2
                            merged["end"] = next_w.get("end", w.get("end"))
                            cleaned.append(merged)
                            i += 2
                            continue

                        # Case 2: `0` and `.` and `5`
                        if not c2 and t2 in (".", ",") and i + 2 < len(self.words_data):
                            next_next_w = self.words_data[i + 2]
                            if not _is_protected_manual(next_next_w) and _small_gap(next_w, next_next_w):
                                t3 = str(next_next_w.get("text", "")).strip()
                                c3 = super_clean(t3)
                                if c3 and c3.isdigit() and not _has_ellipsis(t3):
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
    def __init__(
        self,
        script_text: str,
        words_data: List[Dict[str, Any]],
        algo_settings: Optional[Dict[str, Any]] = None,
        audio_path: Optional[str] = None,
        lang: Optional[str] = None,
    ):
        super().__init__(script_text, words_data, algo_settings=algo_settings, audio_path=audio_path, lang=lang)

    def _run_dp_slice(
        self,
        s_tokens_raw: Sequence[str],
        t_tokens_raw: Sequence[str],
        t_word_objs: Sequence[Dict[str, Any]],
        t_rel_dbs: Sequence[float],
    ) -> Tuple[List[Tuple[int, int, int]], List[int]]:
        """
        Runs anchor-guided banded Affine-Gap DP on a (script, transcript) slice.
        Returns (match_pairs [(t_idx, s_idx, p_kind)], missing_script_indices).
        p_kind: 0 = exact/homophone/number match (WHITE), 1 = fuzzy/inflection typo (GREEN).
        """
        S = len(s_tokens_raw)
        T = len(t_tokens_raw)
        if S == 0 or T == 0:
            return [], list(range(S))

        s_norm = [super_clean(w) for w in s_tokens_raw]
        t_norm = [super_clean(w) for w in t_tokens_raw]
        s_rev = s_norm[::-1]
        t_rev = t_norm[::-1]
        s_raw_rev = list(s_tokens_raw)[::-1]
        t_raw_rev = list(t_tokens_raw)[::-1]

        def _build_token_cache(rev_norm: Sequence[str]):
            cache = []
            for w in rev_norm:
                f = fold_diacritics_text(w)
                lw = len(f)
                ph = simplified_metaphone(w) if lw >= 2 else ""
                cnt: Dict[str, int] = {}
                for ch in f:
                    cnt[ch] = cnt.get(ch, 0) + 1
                is_cjk = _has_cjk(w)
                cache.append((w, f, lw, f[0] if lw else "", f[-1] if lw else "", ph, cnt, is_cjk))
            return cache

        s_cache = _build_token_cache(s_rev)
        t_cache = _build_token_cache(t_rev)

        # Precompute spoken number variants BIDIRECTIONALLY (Compare v2.5):
        # 1) Script digits -> spoken transcript words ('2026' <-> 'dwa tysiace dwudziestym szostym')
        # 2) Whisper digits -> spoken script words ('w dwa tysiace dwudziestym szostym' <-> '2026', '23.976', '50%')
        s_num_variants: List[List[List[str]]] = [
            _expand_numeric_script_token(raw_tok, self.lang) if any(ch.isdigit() for ch in raw_tok) else []
            for raw_tok in s_raw_rev
        ]
        t_num_variants: List[List[List[str]]] = [
            _expand_numeric_script_token(raw_tok, self.lang) if any(ch.isdigit() for ch in raw_tok) else []
            for raw_tok in t_raw_rev
        ]

        # Per-transcript-token quality adjustment & sentence/pause boundary flags:
        # INVARIANT (Compare v2.5):
        # 1. Never add a noisy Whisper `prob >= 0.75` bonus (causes Take 1 to beat final Take 2).
        # 2. Penalize off-mic whispers and truncated ellipsis/dash cutoffs ('line...', 'file...').
        # 3. Track sentence endings (., ?, !) and >= 0.65s pauses BEFORE each word so DP awards
        #    full +15.0 contiguity INSIDE a sentence (preventing Franken-splices like Take 1 start +
        #    Take 2 tail), but reduced +4.0 contiguity across sentence/pause boundaries so cutting a
        #    failed Take 1 right after the previous sentence's period is never penalized!
        t_qual_rev: List[float] = []
        t_break_after_rev: List[bool] = []
        for idx_rev in range(T):
            orig_t = T - 1 - idx_rev
            w_obj = t_word_objs[orig_t]
            rdb = float(t_rel_dbs[orig_t]) if orig_t < len(t_rel_dbs) else 0.0
            raw_t = str(w_obj.get("text", "") or "").strip()
            q_bonus = 0.0
            if rdb <= -6.0:
                q_bonus -= 2.2  # off-mic / under-breath penalty
            if raw_t.endswith("...") or raw_t.endswith("\u2026") or raw_t.endswith("-"):
                q_bonus -= 2.5
            t_qual_rev.append(q_bonus)

            has_break = _ends_sentence_clean(raw_t)
            if not has_break and orig_t + 1 < T:
                nxt_obj = t_word_objs[orig_t + 1]
                e_cur = w_obj.get("end")
                s_nxt = nxt_obj.get("start")
                if e_cur is not None and s_nxt is not None and (float(s_nxt) - float(e_cur)) >= 0.65:
                    has_break = True
            t_break_after_rev.append(has_break)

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

        pair_memo: Dict[Tuple[str, str], int] = {}

        def _classify_pair(
            w1: str, f1: str, l1: int, ph1: str, cnt1: Dict[str, int],
            w2: str, f2: str, l2: int, ph2: str, cnt2: Dict[str, int],
        ) -> int:
            """
            Returns 2 for exact/diacritic/homophone match (WHITE),
                    1 for true order-sensitive edit/stem typo match (GREEN),
                    0 for mismatch.
            """
            if not l1 or not l2:
                return 0
            if f1 == f2:
                return 2
            max_l = l1 if l1 >= l2 else l2
            min_l = l2 if l1 >= l2 else l1
            if (min_l / max_l) < 0.45:
                return 0
            # Reject 2-3 char transpositions/anagrams ('od' vs 'do')
            if max_l <= 3:
                return 0
            # Fast upper-bound prune via character counts before memo/order-sensitive similarity
            ub = _quick_ratio_counts(cnt1, l1, cnt2, l2)
            if ub < 0.55:
                return 0

            key = (w1, w2)
            cached = pair_memo.get(key)
            if cached is not None:
                return cached

            # Decision 3A: True orthographic homophone (e.g. 'morze' vs 'może') -> WHITE exact match
            if ph1 and ph1 == ph2 and is_true_homophone(w1, ph1, w2, ph2):
                pair_memo[key] = 2
                return 2

            # Fast order-sensitive SequenceMatcher.ratio() (rejects anagrams like 'stali' vs 'liste' = 0.40)
            sim = difflib.SequenceMatcher(None, f1, f2).ratio()
            thresh = fuzzy_thresh_val if max_l > 7 else min(fuzzy_thresh_val, THRESH_MID)
            if sim >= thresh:
                pair_memo[key] = 1
                return 1
            if is_inflection_or_stem_match(f1, f2):
                pair_memo[key] = 1
                return 1
            if sim >= 0.62 and ph1 and ph1 == ph2:
                pair_memo[key] = 1
                return 1
            # Single-transposition Damerau-Levenshtein check only when lengths match and ratio is close
            if l1 == l2 and sim >= 0.58 and damerau_levenshtein_similarity(f1, f2) >= thresh:
                pair_memo[key] = 1
                return 1

            pair_memo[key] = 0
            return 0

        fuzzy_combo_memo: Dict[Tuple[str, str], bool] = {}

        def _check_fuzzy_combo(f_target: str, l_target: int, ph_target: str, cnt_target: Dict[str, int], combo_f: str) -> bool:
            lc = len(combo_f)
            if not lc or not l_target or max(lc, l_target) <= 3:
                return False
            if f_target == combo_f:
                return True
            max_l = l_target if l_target >= lc else lc
            min_l = lc if l_target >= lc else l_target
            if (min_l / max_l) < 0.45:
                return False
            key = (f_target, combo_f)
            cached = fuzzy_combo_memo.get(key)
            if cached is not None:
                return cached
            cnt_c: Dict[str, int] = {}
            for ch in combo_f:
                cnt_c[ch] = cnt_c.get(ch, 0) + 1
            if _quick_ratio_counts(cnt_target, l_target, cnt_c, lc) < 0.52:
                fuzzy_combo_memo[key] = False
                return False
            sim = damerau_levenshtein_similarity(f_target, combo_f)
            thresh = fuzzy_thresh_val if max_l > 7 else min(fuzzy_thresh_val, THRESH_MID)
            res = bool(
                sim >= thresh
                or is_inflection_or_stem_match(f_target, combo_f)
                or (sim >= 0.62 and ph_target and ph_target == simplified_metaphone(combo_f))
            )
            fuzzy_combo_memo[key] = res
            return res

        band_radius = min(140, max(72, int(T * 0.06)))
        j_lo, j_hi = _compute_anchor_band_bounds(s_rev, t_rev, band_radius)

        dp_rows: List[array] = []
        ptr_rows: List[array] = []

        row0_dp = array("d", (-0.5 * j for j in range(T + 1)))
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
                # INVARIANT (Compare v2.5): Keep trailing-script-skip penalty (-2.0) symmetric
                # with interior score_skip_s (-2.0) so the final spoken word before an unread
                # trailing paragraph is never sacrificed to avoid a steeper j=0 penalty.
                r_dp[0] = -2.0 * i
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

        # INVARIANT (Compare v2.5): Strong recency preference so the FINAL complete take always
        # beats earlier duplicate takes (even across 1-state affine gap-open), while still letting
        # a complete Take 1 easily beat a short aborted Take 2 fragment (Decision 4A).
        recency_scale = min(0.10, 120.0 / max(1, T))

        for i in range(1, S + 1):
            s_word, s_fold, s_len, s_first, s_last, s_ph, s_cnt, s_is_cjk = s_cache[i - 1]
            num_vars = s_num_variants[i - 1]
            lo = j_lo[i]
            hi = j_hi[i]
            cur_dp = dp_rows[i]
            cur_ptr = ptr_rows[i]
            prev_dp = dp_rows[i - 1]
            prev_lo = j_lo[i - 1]
            prev_hi = j_hi[i - 1]

            j_start = max(1, lo)
            for j in range(j_start, hi + 1):
                t_word, t_fold, t_len, t_first, t_last, t_ph, t_cnt, t_is_cjk = t_cache[j - 1]
                t_num_vars = t_num_variants[j - 1]

                is_exact = False
                is_fuzzy = False
                is_swap2 = False
                best_k_exact = 0
                best_k_fuzzy = 0
                best_s_exact = 0
                best_s_fuzzy = 0
                base_is_fuzzy = False

                # Check 2-word adjacent transposition ('it will' <-> 'will it', 'szybszy prosty' <-> 'prosty szybszy')
                # directly inside DP so a clean final take with one swapped word-pair beats an earlier aborted take!
                if i >= 2 and j >= 2 and s_fold and t_fold and s_fold != t_fold:
                    if s_fold == t_cache[j - 2][1] and s_cache[i - 2][1] == t_fold:
                        is_swap2 = True

                if s_word == t_word and s_word != "":
                    is_exact = True
                else:
                    pair_cls = _classify_pair(s_word, s_fold, s_len, s_ph, s_cnt, t_word, t_fold, t_len, t_ph, t_cnt)
                    if pair_cls == 2:
                        is_exact = True
                    elif pair_cls == 1:
                        is_fuzzy = True
                        base_is_fuzzy = True
                    elif s_len > 3 and t_len > 3 and (t_fold in s_fold) and (t_len / s_len) >= 0.55:
                        is_fuzzy = True
                        base_is_fuzzy = True

                    # Spoken multilingual number expansion (script digits -> spoken transcript words)
                    if not is_exact and num_vars:
                        best_num_k = -1
                        for var_seq in num_vars:
                            vlen = len(var_seq)
                            if vlen == 0 or j - vlen < 0:
                                continue
                            # Check forward sequence: t_rev[j-1] is actual_t, t_rev[j-1-step] is actual_t + step
                            if not _match_number_variant_word(var_seq[0], t_fold):
                                continue
                            ok_all = True
                            for step in range(1, vlen):
                                if not _match_number_variant_word(var_seq[step], t_cache[j - 1 - step][1]):
                                    ok_all = False
                                    break
                            if ok_all and (vlen - 1) > best_num_k:
                                best_num_k = vlen - 1
                        if best_num_k >= 0:
                            is_exact = True
                            best_k_exact = best_num_k

                    # Reverse spoken multilingual number expansion (Compare v2.5: spoken script words -> Whisper digits)
                    if not is_exact and t_num_vars:
                        best_num_s = -1
                        for var_seq in t_num_vars:
                            vlen = len(var_seq)
                            if vlen == 0 or i - vlen < 0:
                                continue
                            if not _match_number_variant_word(var_seq[0], s_fold):
                                continue
                            ok_all = True
                            for step in range(1, vlen):
                                if not _match_number_variant_word(var_seq[step], s_cache[i - 1 - step][1]):
                                    ok_all = False
                                    break
                            if ok_all and (vlen - 1) > best_num_s:
                                best_num_s = vlen - 1
                        if best_num_s >= 0:
                            is_exact = True
                            best_s_exact = best_num_s

                    # Split-word transcript combo (e.g. 'da' + 'vinci' -> 'davinci', '/etc' + '/netplan' -> '/etc/netplan', or CJK chars)
                    if not is_exact and (s_len > 3 or (s_is_cjk and s_len >= 2)) and t_len < s_len:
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
                                    if s_word == combo or s_fold == combo_f:
                                        is_exact = True
                                        best_k_exact = k
                                        break
                                    elif not s_is_cjk and not base_is_fuzzy and len(combo_f) >= min_combo_l and _check_fuzzy_combo(s_fold, s_len, s_ph, s_cnt, combo_f):
                                        is_fuzzy = True
                                        best_k_fuzzy = k

                    # Merged transcript word vs split script words (e.g. 'badwords' vs 'bad' + 'words', or CJK '使い方' vs '使'+'い'+'方')
                    if not is_exact and (t_len > 3 or (t_is_cjk and t_len >= 2)) and s_len < t_len:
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
                                    if combo_s == t_word or combo_sf == t_fold:
                                        is_exact = True
                                        best_s_exact = k
                                        break
                                    elif not t_is_cjk and not base_is_fuzzy and len(combo_sf) >= min_combo_sl and _check_fuzzy_combo(t_fold, t_len, t_ph, t_cnt, combo_sf):
                                        is_fuzzy = True
                                        best_s_fuzzy = k

                # INVARIANT (Compare v2.5): Balanced Affine-Gap penalty (0.70 gap-open, 0.25 gap-extend)
                # prevents puncturing long retakes while letting a later complete Take 2 cleanly beat
                # an earlier duplicate Take 1 in single-state DP.
                if j - 1 >= lo:
                    prev_left_ptr = cur_ptr[j - 1 - lo]
                    skip_t_pen = 0.25 if prev_left_ptr == 2 else 0.70
                    score_skip_t = cur_dp[j - 1 - lo] - skip_t_pen
                else:
                    score_skip_t = _NEG_INF

                if prev_lo <= j <= prev_hi:
                    score_skip_s = prev_dp[j - prev_lo] - 2.0
                else:
                    score_skip_s = _NEG_INF

                if not is_exact and not is_fuzzy and not is_swap2:
                    if score_skip_t >= score_skip_s:
                        cur_dp[j - lo] = score_skip_t
                        cur_ptr[j - lo] = 2
                    else:
                        cur_dp[j - lo] = score_skip_s
                        cur_ptr[j - lo] = 3
                    continue

                recency_bonus = (T - j) * recency_scale
                qual_bonus = t_qual_rev[j - 1]
                # Contiguity is full (+15.0) inside a continuous sentence, and lighter (+4.0) across
                # a sentence-ending period or >=0.65s pause so DP prefers cutting a failed Take 1 cleanly
                # at the sentence boundary instead of Franken-splicing Take 1 start + Take 2 tail.
                contig_val = 4.0 if t_break_after_rev[j - 1] else 15.0

                if is_exact:
                    walk_i = i - 1 - best_s_exact
                    walk_j = j - 1 - best_k_exact
                    base_prev = _get_dp(walk_i, walk_j)
                    if base_prev > _NEG_INF * 0.5:
                        wi = walk_i
                        while wi > 0 and _get_ptr(wi, walk_j) == 3:
                            wi -= 1
                        contiguity = contig_val if _get_ptr(wi, walk_j) >= 10 else 0.0
                        score_exact = (
                            base_prev + 10.0 + contiguity + recency_bonus + qual_bonus
                            + (best_k_exact * 3.0) + (best_s_exact * 2.5)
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
                        contiguity = contig_val if _get_ptr(wi, walk_j) >= 10 else 0.0
                        score_fuzzy = (
                            base_prev + 5.5 + contiguity + recency_bonus + qual_bonus
                            + (best_k_fuzzy * 5.0) + (best_s_fuzzy * 5.0)
                        )
                    else:
                        score_fuzzy = _NEG_INF
                else:
                    score_fuzzy = _NEG_INF

                if is_swap2:
                    base_prev_sw = _get_dp(i - 2, j - 2)
                    if base_prev_sw > _NEG_INF * 0.5:
                        wi = i - 2
                        while wi > 0 and _get_ptr(wi, j - 2) == 3:
                            wi -= 1
                        contig_sw = contig_val if _get_ptr(wi, j - 2) >= 10 else 0.0
                        # Matches 2 swapped words (both green typo, keeping sentence contiguous without Franken-splicing)
                        score_swap2 = (
                            base_prev_sw + 14.0 + contig_sw + 12.0
                            + (2.0 * recency_bonus) + qual_bonus + t_qual_rev[j - 2]
                        )
                    else:
                        score_swap2 = _NEG_INF
                else:
                    score_swap2 = _NEG_INF

                best_score = _NEG_INF
                best_ptr = 2 if score_skip_t >= score_skip_s else 3

                if score_exact > _NEG_INF * 0.5:
                    best_score = score_exact
                    # Encode ptr in uint8: 10..29 exact multi-t (k<=19), 30..49 fuzzy multi-t, 50..69 exact multi-s, 70..89 fuzzy multi-s, 90 swap2
                    if best_s_exact > 0:
                        best_ptr = 50 + min(19, best_s_exact)
                    else:
                        best_ptr = 10 + min(19, best_k_exact)

                if score_fuzzy > best_score:
                    best_score = score_fuzzy
                    if best_s_fuzzy > 0:
                        best_ptr = 70 + min(19, best_s_fuzzy)
                    else:
                        best_ptr = 30 + min(19, best_k_fuzzy)

                if score_swap2 > best_score:
                    best_score = score_swap2
                    best_ptr = 90

                if score_skip_t >= best_score:
                    best_score = score_skip_t
                    best_ptr = 2

                if score_skip_s > best_score:
                    best_score = score_skip_s
                    best_ptr = 3

                cur_dp[j - lo] = best_score
                cur_ptr[j - lo] = best_ptr

        # Backtrack (S, T) -> (0, 0)
        i = S
        j = T
        match_pairs: List[Tuple[int, int, int]] = []
        missing_s: List[int] = []

        while i > 0 or j > 0:
            if i == 0:
                j -= 1
                continue
            if j == 0:
                missing_s.append(S - i)
                i -= 1
                continue

            p = _get_ptr(i, j)
            if 10 <= p < 30:
                k = p - 10
                actual_s = S - i
                for step in range(k + 1):
                    actual_t = T - (j - step)
                    match_pairs.append((actual_t, actual_s, 0))
                i -= 1
                j -= (k + 1)
            elif 30 <= p < 50:
                k = p - 30
                actual_s = S - i
                for step in range(k + 1):
                    actual_t = T - (j - step)
                    match_pairs.append((actual_t, actual_s, 1))
                i -= 1
                j -= (k + 1)
            elif 50 <= p < 70:
                k = p - 50
                actual_t = T - j
                for step in range(k + 1):
                    actual_s = S - (i - step)
                    match_pairs.append((actual_t, actual_s, 0))
                i -= (k + 1)
                j -= 1
            elif 70 <= p < 90:
                k = p - 70
                actual_t = T - j
                for step in range(k + 1):
                    actual_s = S - (i - step)
                    match_pairs.append((actual_t, actual_s, 1))
                i -= (k + 1)
                j -= 1
            elif p == 90:
                actual_s0 = S - i
                actual_s1 = S - (i - 1)
                actual_t0 = T - j
                actual_t1 = T - (j - 1)
                match_pairs.append((actual_t0, actual_s1, 1))
                match_pairs.append((actual_t1, actual_s0, 1))
                i -= 2
                j -= 2
            elif p == 2:
                j -= 1
            elif p == 3:
                missing_s.append(S - i)
                i -= 1
            else:
                if j > 0:
                    j -= 1
                else:
                    missing_s.append(S - i)
                    i -= 1

        missing_s.sort()
        return match_pairs, missing_s

    def _recover_out_of_order_blocks(self, match_pairs: List[Tuple[int, int, int]]) -> List[Tuple[int, int, int]]:
        """
        Decision 2A: Lightweight out-of-order paragraph/section recovery.
        When a speaker reads an intact block (>= 4 words) out of sequence (e.g. records
        Intro at the end or swaps Section 2 & 3), aligns that unmatched transcript span
        against the matching missing script span instead of cutting the whole section red.
        Runs in O(1) when everything already matched linearly.
        """
        if len(self.missing_script_indices) < 4 or self.t_len < 4:
            return match_pairs

        matched_t = {t_idx for t_idx, _s, _p in match_pairs}

        # Collect contiguous unmatched transcript spans (>= 4 tokens)
        t_spans: List[Tuple[int, int]] = []
        k = 0
        while k < self.t_len:
            if k not in matched_t:
                st = k
                while k < self.t_len and k not in matched_t:
                    k += 1
                if (k - st) >= 4:
                    t_spans.append((st, k))
            else:
                k += 1
        if not t_spans:
            return match_pairs

        # Collect contiguous missing script spans (>= 4 tokens)
        s_spans: List[Tuple[int, int]] = []
        miss = sorted(set(self.missing_script_indices))
        idx = 0
        while idx < len(miss):
            st_s = miss[idx]
            prev_s = st_s
            idx += 1
            while idx < len(miss) and miss[idx] <= prev_s + 2:
                prev_s = miss[idx]
                idx += 1
            en_s = prev_s + 1
            if (en_s - st_s) >= 4:
                s_spans.append((st_s, en_s))
        if not s_spans:
            return match_pairs

        # Precompute folded token sets per span for fast overlap screening
        s_sets = [
            {fold_diacritics_text(super_clean(self.script_tokens[si])) for si in range(sa, sb) if super_clean(self.script_tokens[si])}
            for sa, sb in s_spans
        ]
        t_sets = [
            {fold_diacritics_text(super_clean(self.trans_tokens[ti])) for ti in range(ta, tb) if super_clean(self.trans_tokens[ti])}
            for ta, tb in t_spans
        ]

        # Score candidate (t_span, s_span) pairs greedily by IDF-weighted overlap
        candidates: List[Tuple[float, int, int]] = []
        for ti_s, t_set in enumerate(t_sets):
            if len(t_set) < 3:
                continue
            for si_s, s_set in enumerate(s_sets):
                if len(s_set) < 3:
                    continue
                inter = t_set & s_set
                if len(inter) < 4:
                    continue
                min_len = min(len(t_set), len(s_set))
                cov = len(inter) / max(1, min_len)
                if cov >= 0.55:
                    w_score = sum(self._info_w.get(tok, 0.8) for tok in inter)
                    candidates.append((w_score, ti_s, si_s))

        if not candidates:
            return match_pairs

        candidates.sort(key=lambda x: x[0], reverse=True)
        used_t_spans: Set[int] = set()
        used_s_spans: Set[int] = set()
        recovered_s: Set[int] = set()
        extra_pairs: List[Tuple[int, int, int]] = []

        for _score, ti_s, si_s in candidates:
            if ti_s in used_t_spans or si_s in used_s_spans:
                continue
            ta, tb = t_spans[ti_s]
            sa, sb = s_spans[si_s]

            sub_s = self.script_tokens[sa:sb]
            sub_t = self.trans_tokens[ta:tb]
            sub_objs = [self.words_data[self.trans_indices[tk]] for tk in range(ta, tb)]
            sub_dbs = self._rel_db_by_t[ta:tb]

            sub_pairs, _sub_miss = self._run_dp_slice(sub_s, sub_t, sub_objs, sub_dbs)
            # Require at least 4 aligned words covering >= 50% of the matched script block
            if len(sub_pairs) >= 4 and (len({sp for _, sp, _ in sub_pairs}) / max(1, sb - sa)) >= 0.50:
                used_t_spans.add(ti_s)
                used_s_spans.add(si_s)
                for loc_t, loc_s, p_val in sub_pairs:
                    glob_t = ta + loc_t
                    glob_s = sa + loc_s
                    extra_pairs.append((glob_t, glob_s, p_val))
                    recovered_s.add(glob_s)

        if extra_pairs:
            match_pairs = list(match_pairs) + extra_pairs
            self.missing_script_indices = [s for s in self.missing_script_indices if s not in recovered_s]
        return match_pairs

    def _phonetic_stream_skeleton(self, text: str) -> str:
        """
        Language-agnostic phonetic sound-stream skeleton (zero word dictionaries).
        Maps universal Latin/Slavic/European spelling variants into a compact consonant+digit
        sound stream so split brand/tech names align across spaces (`Nginx` <-> `Engine X`,
        `PySide6` <-> `Pie Side 6`, `CTranslate2` <-> `see translate two`).
        """
        s = fold_diacritics_text(text)
        s = re.sub(r"[^a-z0-9]", "", s)
        if not s:
            return ""
        s = s.replace("ph", "f").replace("ck", "k").replace("qu", "k").replace("ch", "h")
        s = s.replace("rz", "z").replace("sh", "S").replace("sz", "S").replace("sch", "S")
        s = s.replace("cz", "C").replace("tion", "Sn").replace("sion", "Sn")
        s = s.replace("x", "ks").replace("w", "v")
        s = re.sub(r"c(?=[eiy])", "s", s)
        s = s.replace("c", "k")
        s = re.sub(r"g(?=[eiy])", "j", s)
        s = re.sub(r"(.)\1+", r"\1", s)
        skel = re.sub(r"[aeiouy]", "", s)
        skel = re.sub(r"(.)\1+", r"\1", skel)
        return skel

    def _expand_embedded_digits_variants(self, raw_tokens: Sequence[str]) -> List[str]:
        """Generates concatenated raw + spoken-digit variants for alphanumeric brand tokens (e.g. `CTranslate2` -> `ctranslatetwo`)."""
        base = "".join(super_clean(t) for t in raw_tokens if super_clean(t))
        if not base:
            return []
        variants = [base]
        if any(ch.isdigit() for ch in base) and _num2words is not None:
            def _sub_num(m: re.Match) -> str:
                try:
                    val = int(m.group(0))
                    if val <= 9999:
                        toks = _num2words_tokens(val, self.lang, "cardinal")
                        if toks:
                            return "".join(toks)
                except Exception:
                    pass
                return m.group(0)

            expanded_lang = re.sub(r"\d+", _sub_num, base)
            if expanded_lang and expanded_lang not in variants:
                variants.append(expanded_lang)
            if self.lang != "en":
                def _sub_num_en(m: re.Match) -> str:
                    try:
                        val = int(m.group(0))
                        if val <= 9999:
                            toks = _num2words_tokens(val, "en", "cardinal")
                            if toks:
                                return "".join(toks)
                    except Exception:
                        pass
                    return m.group(0)

                expanded_en = re.sub(r"\d+", _sub_num_en, base)
                if expanded_en and expanded_en not in variants:
                    variants.append(expanded_en)
        return variants

    def _extract_canonical_digits(self, raw_tokens: Sequence[str]) -> str:
        """Extracts digits (including small spoken digits normalized by super_clean) for contradiction guarding."""
        parts = []
        for t in raw_tokens:
            c = super_clean(t)
            if c:
                parts.extend(re.findall(r"\d+", c))
        return "".join(parts)

    def _refine_phonetic_stream_gaps(self, match_pairs: List[Tuple[int, int, int]]) -> List[Tuple[int, int, int]]:
        """
        INVARIANT (Compare v2.5 - Layered Cascade): Runs ONLY inside bounded leftover gaps
        (1..8 unmatched transcript tokens vs 1..8 missing script tokens) between Pass 1 anchors.
        Never touches already-matched Pass 1 words. Rescues split phonetic brand/tech names
        (`Nginx` <-> `Engine X`, `CTranslate2` <-> `see translate two`, `PySide6` <-> `Pie Side 6`)
        while blocking digit contradictions (`100` vs `500`, `PySide5` vs `PySide6`).
        """
        if not match_pairs or not self.missing_script_indices:
            return match_pairs

        # Sort unique anchors by t_idx (keep monotonically increasing s_idx pairs)
        by_t: Dict[int, int] = {}
        for t_idx, s_idx, _p in match_pairs:
            if t_idx not in by_t or s_idx < by_t[t_idx]:
                by_t[t_idx] = s_idx
        anchors = sorted(by_t.items())

        # Build bounded gap intervals [(t_lo, t_hi, s_lo, s_hi)]
        gap_windows: List[Tuple[int, int, int, int]] = []
        # Leading gap
        if anchors:
            t0, s0 = anchors[0]
            if 0 < t0 <= 8 and 0 < s0 <= 8:
                gap_windows.append((0, t0, 0, s0))
            for idx in range(len(anchors) - 1):
                ta, sa = anchors[idx]
                tb, sb = anchors[idx + 1]
                if tb > ta + 1 and sb > sa + 1:
                    if (tb - ta - 1) <= 8 and (sb - sa - 1) <= 8:
                        gap_windows.append((ta + 1, tb, sa + 1, sb))
            tl, sl = anchors[-1]
            if 0 < (self.t_len - 1 - tl) <= 8 and 0 < (self.s_len - 1 - sl) <= 8:
                gap_windows.append((tl + 1, self.t_len, sl + 1, self.s_len))

        if not gap_windows:
            return match_pairs

        matched_t = {t for t, _, _ in match_pairs}
        matched_s = {s for _, s, _ in match_pairs}
        added: List[Tuple[int, int, int]] = []
        rescued_s: Set[int] = set()

        for t_lo, t_hi, s_lo, s_hi in gap_windows:
            t_gap = [t for t in range(t_lo, t_hi) if t not in matched_t]
            s_gap = [s for s in range(s_lo, s_hi) if s not in matched_s]
            if not t_gap or not s_gap:
                continue

            # Greedily match contiguous script sub-spans (preferring 1 script token vs 1..4 transcript tokens)
            ti = 0
            si = 0
            while si < len(s_gap) and ti < len(t_gap):
                s_idx = s_gap[si]
                s_raw = self.script_tokens[s_idx]
                s_vars = self._expand_embedded_digits_variants([s_raw])
                s_skels = [self._phonetic_stream_skeleton(v) for v in s_vars if self._phonetic_stream_skeleton(v)]
                s_digs = self._extract_canonical_digits([s_raw])

                best_span = 0
                best_sim = 0.0
                if s_skels and max(len(sk) for sk in s_skels) >= 3:
                    max_take = min(4, len(t_gap) - ti)
                    for span_len in range(1, max_take + 1):
                        t_slice_idx = t_gap[ti:ti + span_len]
                        t_raws = [self.trans_tokens[tk] for tk in t_slice_idx]
                        t_digs = self._extract_canonical_digits(t_raws)
                        # Strict digit contradiction guard ('PySide5' vs 'Pie Side 6' or '100' vs '500')
                        if s_digs and t_digs and s_digs != t_digs:
                            continue
                        t_vars = self._expand_embedded_digits_variants(t_raws)
                        t_skels = [self._phonetic_stream_skeleton(v) for v in t_vars if self._phonetic_stream_skeleton(v)]
                        for s_sk in s_skels:
                            for t_sk in t_skels:
                                if not s_sk or not t_sk:
                                    continue
                                mn, mx = (len(s_sk), len(t_sk)) if len(s_sk) <= len(t_sk) else (len(t_sk), len(s_sk))
                                if (mn / mx) < 0.55:
                                    continue
                                sim = damerau_levenshtein_similarity(s_sk, t_sk)
                                # Exact phonetic match bonus; require >= 0.78 for multi-word rescue (or 0.75 with >= 5 skeleton chars)
                                min_req = 0.75 if mx >= 5 else 0.80
                                if sim >= min_req and sim > best_sim:
                                    best_sim = sim
                                    best_span = span_len

                if best_span > 0:
                    p_kind = 0 if (best_span == 1 and fold_diacritics_text(super_clean(s_raw)) == fold_diacritics_text(super_clean(self.trans_tokens[t_gap[ti]]))) else 1
                    for off in range(best_span):
                        tk = t_gap[ti + off]
                        added.append((tk, s_idx, p_kind))
                        matched_t.add(tk)
                    matched_s.add(s_idx)
                    rescued_s.add(s_idx)
                    ti += best_span
                    si += 1
                else:
                    si += 1

        if added:
            self.missing_script_indices = [s for s in self.missing_script_indices if s not in rescued_s]
            return list(match_pairs) + added
        return match_pairs

    def _rescue_local_word_swaps(self, match_pairs: List[Tuple[int, int, int]]) -> List[Tuple[int, int, int]]:
        """
        INVARIANT (Compare v2.5): Detects local 2..4-word adjacent transpositions
        (e.g. script `szybki i prosty` vs spoken `prosty i szybki`) and marks the swapped
        words GREEN (`typo`) instead of cutting one half RED (`bad`) or gluing a false combo.
        Only fires when the local window's folded word multiset is a 100% exact permutation.
        """
        if not self.missing_script_indices or self.t_len < 2 or self.s_len < 2:
            return match_pairs

        # Map current matches
        t_to_pairs: Dict[int, List[Tuple[int, int, int]]] = defaultdict(list)
        s_to_pairs: Dict[int, List[Tuple[int, int, int]]] = defaultdict(list)
        for pair in match_pairs:
            t_to_pairs[pair[0]].append(pair)
            s_to_pairs[pair[1]].append(pair)

        # Build monotonic anchor list of confident exact matches (p == 0),
        # grouping multi-script exact matches like '50%' -> [s_lo..s_hi] into (t, s_lo, s_hi)
        # so adjacent swaps right after '50%' or '2026' still see a crisp boundary anchor.
        exact_by_t: Dict[int, List[int]] = defaultdict(list)
        for t, s, p in match_pairs:
            if p == 0:
                exact_by_t[t].append(s)

        monotonic_anchors: List[Tuple[int, int, int]] = []
        last_s_hi = -1
        for t in sorted(exact_by_t.keys()):
            s_lo = min(exact_by_t[t])
            s_hi = max(exact_by_t[t])
            if s_lo > last_s_hi:
                monotonic_anchors.append((t, s_lo, s_hi))
                last_s_hi = s_hi

        # Sentinel bookends: each entry is (t, s_lo, s_hi)
        bookends = [(-1, -1, -1)] + monotonic_anchors + [(self.t_len, self.s_len, self.s_len)]

        new_pairs = list(match_pairs)
        rescued_s: Set[int] = set()
        modified = False

        # Check both direct gaps (step=1) and single-anchor-bridged gaps (step=2,
        # e.g. when Pass 1 matched one swapped word 'szybszy' as p=0 leaving 'prosty i'
        # unmatched on the left and 'i prosty' missing on the right).
        consumed_bookends: Set[int] = set()
        for step in (1, 2):
            for idx in range(len(bookends) - step):
                if idx in consumed_bookends or (idx + step) in consumed_bookends:
                    continue
                ta, _sa_lo, sa_hi = bookends[idx]
                tb, sb_lo, _sb_hi = bookends[idx + step]
                t_span = list(range(ta + 1, tb))
                s_span = list(range(sa_hi + 1, sb_lo))
                if not (2 <= len(t_span) <= 4 and len(t_span) == len(s_span)):
                    continue
                # Only act if at least one transcript token is unmatched OR one script token is missing
                if all(t in t_to_pairs for t in t_span) and all(s in s_to_pairs for s in s_span):
                    continue

                t_folds = [fold_diacritics_text(super_clean(self.trans_tokens[t])) for t in t_span]
                s_folds = [fold_diacritics_text(super_clean(self.script_tokens[s])) for s in s_span]
                if not all(t_folds) or not all(s_folds):
                    continue
                # Require exact multiset permutation (zero risk of matching unrelated words!)
                if Counter(t_folds) != Counter(s_folds):
                    continue

                # Replace any partial/glued/crossed pairs inside this window with clean 1-to-1 permutation pairs
                t_set = set(t_span)
                s_set = set(s_span)
                new_pairs = [p for p in new_pairs if p[0] not in t_set and p[1] not in s_set]

                used_s_local: Set[int] = set()
                for loc_i, tk in enumerate(t_span):
                    tf = t_folds[loc_i]
                    if s_folds[loc_i] == tf and s_span[loc_i] not in used_s_local:
                        sk = s_span[loc_i]
                        used_s_local.add(sk)
                        new_pairs.append((tk, sk, 0))
                        rescued_s.add(sk)
                    else:
                        for loc_j, sk in enumerate(s_span):
                            if sk not in used_s_local and s_folds[loc_j] == tf:
                                used_s_local.add(sk)
                                new_pairs.append((tk, sk, 1))
                                rescued_s.add(sk)
                                break
                for mid in range(idx + 1, idx + step):
                    consumed_bookends.add(mid)
                # Refresh maps so step=2 does not double-process an already-resolved step=1 window
                for tk in t_span:
                    t_to_pairs[tk] = [(tk, tk, 1)]
                for sk in s_span:
                    s_to_pairs[sk] = [(sk, sk, 1)]
                modified = True

        if modified:
            self.missing_script_indices = [s for s in self.missing_script_indices if s not in rescued_s]
            return new_pairs
        return match_pairs

    def _rescue_low_confidence_1to1_slips(self, match_pairs: List[Tuple[int, int, int]]) -> List[Tuple[int, int, int]]:
        """
        Rescues isolated 1-to-1 Whisper mishearings (low prob < 0.70) sandwiched between
        two matched script neighbors (s-1, s+1) as green typos instead of red cuts.
        """
        if len(match_pairs) < 2:
            return match_pairs
        sorted_p = sorted(match_pairs, key=lambda x: x[0])
        matched_t = {t for t, _, _ in sorted_p}
        matched_s = {s for _, s, _ in sorted_p}
        added: List[Tuple[int, int, int]] = []

        for idx in range(len(sorted_p) - 1):
            t1, s1, _ = sorted_p[idx]
            t2, s2, _ = sorted_p[idx + 1]
            if (t2 - t1) == 2 and (s2 - s1) == 2:
                tm = t1 + 1
                sm = s1 + 1
                if tm in matched_t or sm in matched_s:
                    continue
                w_obj = self.words_data[self.trans_indices[tm]]
                prob = float(w_obj.get("prob", w_obj.get("probability", 1.0)) or 1.0)
                if prob >= 0.72:
                    continue
                f_t = fold_diacritics_text(super_clean(self.trans_tokens[tm]))
                f_s = fold_diacritics_text(super_clean(self.script_tokens[sm]))
                if f_t and f_s and (
                    damerau_levenshtein_similarity(f_t, f_s) >= 0.50
                    or simplified_metaphone(f_t) == simplified_metaphone(f_s)
                ):
                    added.append((tm, sm, 1))
                    if sm in self.missing_script_indices:
                        self.missing_script_indices.remove(sm)

        if added:
            return list(match_pairs) + added
        return match_pairs

    def run(self) -> AnalysisResult:
        log_info(f"--- STARTING COMPARE V2.5 SIGNAL+SCRIPT (Script: {self.s_len}, Trans: {self.t_len}, Lang: {self.lang}) ---")

        for j in range(self.t_len):
            self.mark_range(j, j, "bad", is_auto=True)

        if self.s_len == 0 or self.t_len == 0:
            _restore_head_metadata(self.words_data, self._head_meta)
            return AnalysisResult(self.words_data, missing_indices=self.missing_script_indices, alignment_mode="linear")

        # Populate O(1)-RAM acoustic loudness baseline when WAV is available
        self._populate_acoustic_rel_db()

        t_word_objs = [self.words_data[self.trans_indices[k]] for k in range(self.t_len)]
        match_pairs, self.missing_script_indices = self._run_dp_slice(
            self.script_tokens, self.trans_tokens, t_word_objs, self._rel_db_by_t
        )

        # Decision 2A: Recover out-of-order intact paragraphs/blocks before retake classification
        match_pairs = self._recover_out_of_order_blocks(match_pairs)
        # Compare v2.5: Rescue local 2..4-word transpositions ('prosty i szybki' -> green typo)
        match_pairs = self._rescue_local_word_swaps(match_pairs)
        # Compare v2.5: Layered phonetic-stream refiner ONLY inside leftover bounded gaps
        match_pairs = self._refine_phonetic_stream_gaps(match_pairs)
        # Rescue 1-to-1 low-confidence Whisper slips sandwiched between matched neighbors
        match_pairs = self._rescue_low_confidence_1to1_slips(match_pairs)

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
        # ONLY on matched words that remain kept/typo (never on words downgraded to bad/repeat).
        for t_idx, s_idx, _p in match_pairs:
            if 0 <= t_idx < self.t_len:
                real_t_idx = self.trans_indices[t_idx]
                if 0 <= real_t_idx < len(self.words_data):
                    w_obj = self.words_data[real_t_idx]
                    eff = w_obj.get("algo_status") if _is_manual_color_protected(w_obj) else w_obj.get("status")
                    if eff not in ("bad", "repeat"):
                        w_obj["script_word_idx"] = s_idx
                        w_obj["_dp_script_index"] = s_idx

        if self.algo_settings and self.algo_settings.get("run_phase_g", False):
            self._phase_g_merge_combos(match_pairs)

        _restore_head_metadata(self.words_data, self._head_meta)
        return AnalysisResult(
            self.words_data,
            missing_indices=self.missing_script_indices,
            alignment_mode="linear",
        )

    def _split_gap_into_prosodic_subclauses(self, gap_indices: List[int]) -> List[List[int]]:
        """
        Splits a long unmatched gap into prosodic sub-clauses at sentence boundaries (./?/?!),
        long pauses (>= 0.55s), or off-mic loudness shifts (<= -5.5 dB vs normal voice)
        so failed retakes (BLUE) are cleanly separated from quiet under-breath asides (RED).
        """
        if len(gap_indices) < 4:
            return [gap_indices]

        clauses: List[List[int]] = []
        cur: List[int] = []
        for idx_pos, t_k in enumerate(gap_indices):
            cur.append(t_k)
            if idx_pos + 1 >= len(gap_indices):
                continue
            next_k = gap_indices[idx_pos + 1]
            w_cur = self.words_data[self.trans_indices[t_k]]
            w_nxt = self.words_data[self.trans_indices[next_k]]

            raw_cur = str(w_cur.get("text", "") or "").strip()
            e_cur = w_cur.get("end")
            s_nxt = w_nxt.get("start")
            pause_s = (float(s_nxt) - float(e_cur)) if (e_cur is not None and s_nxt is not None) else 0.0

            db_cur = self._rel_db_by_t[t_k] if t_k < len(self._rel_db_by_t) else 0.0
            db_nxt = self._rel_db_by_t[next_k] if next_k < len(self._rel_db_by_t) else 0.0
            loudness_shift = abs(db_cur - db_nxt) >= 5.5 and (min(db_cur, db_nxt) <= -5.0)

            if len(cur) >= 2 and (_ends_sentence_clean(raw_cur) or pause_s >= 0.65 or loudness_shift):
                clauses.append(cur)
                cur = []
        if cur:
            clauses.append(cur)
        return clauses if clauses else [gap_indices]

    def _phase_f_retake_detection(self, match_pairs: List[Tuple[int, int, int]]) -> None:
        """
        PHASE F (Compare v2): Safe retake classification & short-word stutter protection.
        - NEVER absorbs high-information matched words or crosses sentence/pause boundaries
          (fixes false cutting of '1080 Ti.' and 'or when you' on demo.bws).
        - Uses pure corpus IDF (zero hardcoded stop-word lists).
        - Splits gaps into prosodic/acoustic sub-clauses so quiet under-breath asides stay
          RED while preceding failed takes become BLUE.
        - Protects short-word stutters ('or... or', 'w... w', 'prze-', 'th -th') from F.2 suppression.
        """
        if not match_pairs or self.t_len == 0:
            return

        matched_t_indices: Set[int] = set()
        t_to_s: Dict[int, int] = {}
        for t_idx, s_idx, _p in match_pairs:
            matched_t_indices.add(t_idx)
            t_to_s[t_idx] = s_idx
        for k in range(self.t_len):
            real_idx = self.trans_indices[k]
            w = self.words_data[real_idx]
            eff = w.get("algo_status") if _is_manual_color_protected(w) else w.get("status")
            if eff in (None, "normal", "typo"):
                matched_t_indices.add(k)

        raw_gaps = []
        current_gap: List[int] = []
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
                    # Allow scanning past earlier sibling failed takes (e.g. Take 1 -> Take 2 -> Final Take 3)
                    # while remaining strictly O(1) bounded to at most 60 tokens ahead.
                    skip_budget = 25
                    for j in range(k, min(k + 60, self.t_len)):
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

        # INVARIANT (Compare v2): Safe gap merging ONLY across <= 2 low-information glue tokens
        # inside the same clause. NEVER swallow high-IDF content words, numbers, sentence endings,
        # or words separated by >= 0.40s pauses (protects '1080 Ti.' and 'or when you').
        def _is_safe_absorbable_bridge(bridge_indices: List[int]) -> bool:
            if not bridge_indices or len(bridge_indices) > 2:
                return False
            for bi in bridge_indices:
                w_b = self.words_data[self.trans_indices[bi]]
                raw_b = str(w_b.get("text", "") or "").strip()
                if _ends_sentence_clean(raw_b):
                    return False
                f_b = fold_diacritics_text(super_clean(self.trans_tokens[bi]))
                if not self._is_glue_token(f_b):
                    return False
                # Never absorb a matched bridge separated by a clear pause from the next gap
                if bi + 1 < self.t_len:
                    w_nxt = self.words_data[self.trans_indices[bi + 1]]
                    e_b = w_b.get("end")
                    s_n = w_nxt.get("start")
                    if e_b is not None and s_n is not None and (float(s_n) - float(e_b)) >= 0.40:
                        return False
            return True

        merged_gaps = []
        i = 0
        while i < len(raw_gaps):
            gap_indices, good_before, good_after = raw_gaps[i]
            while i + 1 < len(raw_gaps):
                next_gap_indices, _, next_good_after = raw_gaps[i + 1]
                if gap_indices and next_gap_indices:
                    bridge = list(range(gap_indices[-1] + 1, next_gap_indices[0]))
                    if _is_safe_absorbable_bridge(bridge):
                        gap_indices = gap_indices + bridge + next_gap_indices
                        good_after = next_good_after
                        i += 1
                        continue
                break
            merged_gaps.append((gap_indices, good_before, good_after))
            i += 1

        FWD_OVERLAP_THRESHOLD = 0.55
        BWD_OVERLAP_THRESHOLD = 0.65

        def get_folded_from_indices(indices: Sequence[int]) -> List[str]:
            out = []
            for idx in indices:
                if 0 <= idx < self.t_len:
                    f = fold_diacritics_text(super_clean(self.trans_tokens[idx]))
                    if f:
                        out.append(f)
            return out

        def content_overlap_ratio(gap_words: List[str], ref_words: List[str], min_ratio_needed: float = 0.0) -> Tuple[float, int]:
            if not gap_words or not ref_words:
                return 0.0, 0
            ref_content = {rw for rw in ref_words if len(rw) > 1 and not self._is_glue_token(rw)}
            if not ref_content:
                ref_content = {rw for rw in ref_words if len(rw) > 1}
            if not ref_content:
                return 0.0, 0
            gap_unique = [gw for gw in set(gap_words) if len(gw) > 1 and not self._is_glue_token(gw)]
            if not gap_unique:
                gap_unique = [gw for gw in set(gap_words) if len(gw) > 1]
            total_content = len(gap_unique)
            if total_content == 0:
                return 0.0, 0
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

        def prefix_match_count(gap_words: List[str], ref_words: List[str]) -> int:
            pm = 0
            for idx in range(min(len(gap_words), len(ref_words))):
                if gap_words[idx] == ref_words[idx] or check_fuzzy_match(gap_words[idx], ref_words[idx], fuzzy_thresh=self.fuzzy_thresh):
                    pm += 1
                else:
                    break
            return pm

        def _is_stutter_of_next(gap_idx: int) -> bool:
            """True when an unmatched token stutters/truncates the immediately following token ('or... or', 'w... w', 'th -th -this', 'prze- przejdźmy')."""
            if gap_idx + 1 >= self.t_len:
                return False
            w_cur = self.words_data[self.trans_indices[gap_idx]]
            raw_cur = str(w_cur.get("text", "") or "").strip()
            f_cur = fold_diacritics_text(super_clean(self.trans_tokens[gap_idx]))
            f_nxt = fold_diacritics_text(super_clean(self.trans_tokens[gap_idx + 1]))
            if not f_cur or not f_nxt:
                return False
            if f_cur == f_nxt:
                return True
            if (raw_cur.endswith("...") or raw_cur.endswith("\u2026") or raw_cur.endswith("-") or raw_cur.startswith("-")):
                if f_nxt.startswith(f_cur) or (len(f_cur) >= 2 and f_cur.startswith(f_nxt[:2])):
                    return True
            return False

        def _classify_subclause_as_retake(
            sub_indices: List[int],
            good_before_words: List[str],
            good_after_words: List[str],
        ) -> bool:
            if not sub_indices:
                return False
            # Short stutter run (1-3 words like 'th -th', 'or...', 'w...', 'prze-')
            if len(sub_indices) <= 3 and any(_is_stutter_of_next(idx) for idx in sub_indices):
                return True

            gap_words = get_folded_from_indices(sub_indices)
            if not gap_words:
                return False

            # Acoustic off-mic aside guard: a quiet under-breath clause with NO strong overlap
            # against the next good take stays RED ('bad'), never promoted to BLUE retake.
            sub_dbs = [self._rel_db_by_t[idx] for idx in sub_indices if idx < len(self._rel_db_by_t)]
            is_quiet_aside = bool(sub_dbs) and (sum(sub_dbs) / len(sub_dbs)) <= -5.5

            content_gap = [w for w in gap_words if len(w) > 1 and not self._is_glue_token(w)]
            if not content_gap:
                # All-glue gap (e.g. 'is, um' or 'to, to') -> retake only if exact prefix repeats good_after
                return bool(good_after_words and prefix_match_count(gap_words, good_after_words) >= 2)

            if good_after_words:
                fwd_ratio, fwd_matched = content_overlap_ratio(
                    gap_words, good_after_words, min_ratio_needed=FWD_OVERLAP_THRESHOLD
                )
                fwd_prefix = prefix_match_count(gap_words, good_after_words)
                unique_content = len(set(content_gap))

                if fwd_ratio >= FWD_OVERLAP_THRESHOLD and fwd_matched >= 2:
                    return True
                if fwd_prefix >= 3:
                    return True
                if fwd_prefix >= 2 and unique_content <= 6 and not is_quiet_aside:
                    return True
                if unique_content <= 2 and fwd_matched >= 1 and not is_quiet_aside:
                    return True

                # INVARIANT (Point 9): Bound trailing retake scan to last 40 words (O(1) on 500+ word digressions)
                if len(gap_words) >= 4 and not is_quiet_aside:
                    tail_scan_start = max(0, len(gap_words) - 40)
                    for start_pos in range(tail_scan_start, len(gap_words) - 2):
                        tail = gap_words[start_pos:]
                        if prefix_match_count(tail, good_after_words) >= 2:
                            return True
                        tail_content = [w for w in tail if len(w) > 1 and not self._is_glue_token(w)]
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
                                    return True

            if good_before_words and not is_quiet_aside:
                bwd_prefix = prefix_match_count(gap_words, good_before_words)
                if bwd_prefix >= 3:
                    return True
                if len(content_gap) >= 2:
                    bwd_ratio, bwd_matched = content_overlap_ratio(
                        gap_words, good_before_words, min_ratio_needed=BWD_OVERLAP_THRESHOLD
                    )
                    if bwd_ratio >= BWD_OVERLAP_THRESHOLD and bwd_matched >= 2:
                        return True

            return False

        for gap_indices, good_before_idx, good_after_idx in merged_gaps:
            if not gap_indices:
                continue
            good_after_words = get_folded_from_indices(good_after_idx)
            good_before_words = get_folded_from_indices(good_before_idx)

            # Split long gaps at prosodic/acoustic boundaries so a failed take followed by a
            # quiet aside ("Kurcze za szybko jeszcze raz.") gets BLUE on the take and RED on the aside.
            subclauses = self._split_gap_into_prosodic_subclauses(gap_indices)
            for sub in subclauses:
                if _classify_subclause_as_retake(sub, good_before_words, good_after_words):
                    for idx in sub:
                        if 0 <= idx < self.t_len:
                            self.mark_range(idx, idx, "repeat", is_auto=True)
                            real_idx = self.trans_indices[idx]
                            self.words_data[real_idx]["is_retake"] = True

        # Single-word noise suppression (NEVER suppresses stutters, ellipsis/dash cutoffs, or protected manual colors!)
        for k in range(self.t_len):
            real_idx = self.trans_indices[k]
            w = self.words_data[real_idx]
            if _is_manual_color_protected(w):
                continue

            raw_txt = str(w.get("text", "") or "").strip()
            # INVARIANT (Compare v2): Never suppress explicit short stutters ('or... or', 'w... w', 'prze-', 'th')
            if (
                raw_txt.endswith("...")
                or raw_txt.endswith("\u2026")
                or raw_txt.endswith("-")
                or raw_txt.startswith("-")
                or _is_stutter_of_next(k)
            ):
                if w.get("status") == "bad" and _is_stutter_of_next(k):
                    self.mark_range(k, k, "repeat", is_auto=True)
                    w["is_retake"] = True
                continue
            if k > 0:
                f_cur = fold_diacritics_text(super_clean(self.trans_tokens[k]))
                f_prv = fold_diacritics_text(super_clean(self.trans_tokens[k - 1]))
                if f_cur and f_cur == f_prv:
                    continue

            if w.get("status") == "repeat":
                pass
            elif w.get("status") == "bad":
                text_len = len(re.sub(r"[^\w]", "", raw_txt))
                # INVARIANT (Compare v2.5): Never suppress unmatched numeric/digit tokens
                # (e.g. wrong version '6' vs 'PySide5', wrong year/price) as short-word noise!
                if text_len > 3 or w.get("is_filler") or any(ch.isdigit() for ch in raw_txt):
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
        script window to 'bad'. Never overwrites protected manual colors or verified
        prefix stutters ('th -th', 'or...').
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

                # Preserve explicit short stutter cutoffs ('th -th', 'or...', 'w...', 'prze-')
                block_raws = [str(words[j].get("text", "") or "").strip() for j in range(start, end)]
                if len(block_raws) <= 3 and any(
                    r.endswith(("...", "\u2026", "-")) or r.startswith("-") for r in block_raws
                ):
                    continue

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

                window_text = fold_diacritics_text(
                    re.sub(r"[^\w\s]", "", " ".join(self.script_tokens[s_start:s_end]).lower())
                )
                block_text = fold_diacritics_text(
                    re.sub(
                        r"[^\w\s]",
                        "",
                        " ".join(str(words[j].get("text", "")) for j in range(start, end)).lower(),
                    )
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
        (e.g. '/etc' + '/netplan' -> '/etc/netplan'). NEVER merges multi-word spoken numbers
        ('dwa tysiace dwudziestym szostym' stays natural spoken tokens for word-level waveform
        alignment!), and NEVER touches locked, edited, or manually colored words.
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
            # INVARIANT (Compare v2): Never merge multi-word spoken number expansions ('2026', '50%', '23,976')
            # into a single giant word token, so waveform word boundaries stay intact!
            if _NUMERIC_TOKEN_RE.match(script_raw_chk) and len(t_indices) > 1:
                continue
            # INVARIANT (Compare v2.5): Never merge CJK tokens into a single block so Japanese/Chinese
            # per-word timestamps and waveform cuts stay intact.
            if _has_cjk(script_raw_chk) or any(_has_cjk(self.trans_tokens[t]) for t in t_indices):
                continue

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
                    ratio = damerau_levenshtein_similarity(s_fp, c_fp)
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
    audio_path: Optional[str] = None,
    lang: Optional[str] = None,
) -> AnalysisResult:
    """
    Canonical script-to-transcript comparison entry point (Compare v2 "Signal + Script").

    `mode="linear"` runs the anchor-guided banded Affine-Gap + WAV + out-of-order block
    CompareEngine. The explicit strategy signature stays cleanly ready for future GitHub #8 modes.
    """
    engine = CompareEngine(
        script_text,
        words_data,
        algo_settings=algo_settings,
        audio_path=audio_path,
        lang=lang,
    )
    return engine.run()


def compare_script_to_transcript(
    script_text: str,
    words_data: List[Dict[str, Any]],
    algo_settings: Optional[Dict[str, Any]] = None,
    audio_path: Optional[str] = None,
    lang: Optional[str] = None,
) -> AnalysisResult:
    return run_script_comparison(
        script_text,
        words_data,
        mode="linear",
        algo_settings=algo_settings,
        audio_path=audio_path,
        lang=lang,
    )


def calculate_script_missing_ranges(text_content: str, missing_indices: Sequence[int]) -> List[Tuple[int, int]]:
    if not missing_indices or not text_content:
        return []
    tokens_map = _iter_alignment_tokens(text_content, strip_director_cues=True)
    ranges = []
    for idx in missing_indices:
        if 0 <= idx < len(tokens_map):
            _tok, st, en = tokens_map[idx]
            ranges.append((st, en))
    return ranges


# ==========================================
# SIDE-BY-SIDE VIEW ALIGNMENT
# ==========================================

def _split_paragraph_into_sentences(para: str) -> List[str]:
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
        nxt_core = nxt.lstrip("\"'(\u201e\u201c\u00ab[")
        if not nxt_core or not (nxt_core[0].isupper() or nxt_core[0].isdigit()):
            continue

        stripped_end = tok.rstrip("\"'”»)]}")
        if not stripped_end:
            continue
        if stripped_end.endswith("...") or stripped_end.endswith("\u2026"):
            continue
        if stripped_end[-1] not in _SENTENCE_END_PUNCT:
            continue

        low_tok = stripped_end.lower()
        if low_tok in _ABBREV_ENDINGS:
            continue
        if stripped_end.endswith(".") and stripped_end[:-1].isdigit() and len(stripped_end) <= 4:
            continue
        if stripped_end.endswith(".") and len(stripped_end) == 2 and stripped_end[0].isalpha():
            continue

        sentences.append(" ".join(cur).strip())
        cur = []

    if cur:
        sentences.append(" ".join(cur).strip())
    return [s for s in sentences if s]


def _script_lines_for_side_by_side(script_text: str) -> List[str]:
    if not script_text:
        return []
    text = unicodedata.normalize("NFKC", script_text).replace("\r\n", "\n").replace("\r", "\n")

    # Separate standalone bracketed director-cue lines (e.g. `[B-ROLL: ...]`, `[PAUZA 2s]`)
    # even when only separated by a single newline so they get clean muted rows in Side-by-Side.
    blocks: List[Tuple[bool, str]] = []
    cur_lines: List[str] = []
    for raw_line in text.split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            if cur_lines:
                blocks.append((False, " ".join(cur_lines)))
                cur_lines = []
        elif _is_director_cue_only_line(stripped):
            if cur_lines:
                blocks.append((False, " ".join(cur_lines)))
                cur_lines = []
            blocks.append((True, stripped))
        else:
            cur_lines.append(stripped)
    if cur_lines:
        blocks.append((False, " ".join(cur_lines)))

    final_rows: List[str] = []

    for is_cue_block, para in blocks:
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        if is_cue_block:
            final_rows.append(para)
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

    INVARIANT (Point 9, Decision 3A): Preserves collapsed [inaudible] / (...) runs so they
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
    director_note_lines: Set[int] = set()
    for line_idx, line in enumerate(script_lines):
        if _is_director_cue_only_line(line):
            director_note_lines.add(line_idx)
            continue
        for tok, _st, _en in _iter_alignment_tokens(line, strip_director_cues=True):
            clean = super_clean(tok)
            if clean:
                script_tokens.append({"text": tok, "clean": clean, "line": line_idx})

    if not script_tokens and not trans_tokens and not director_note_lines:
        return []

    trans_line_map = [-1] * len(trans_tokens)

    for ti, t in enumerate(trans_tokens):
        if t.get("is_inaudible"):
            continue
        orig_word = t.get("original_word", {})
        s_idx = orig_word.get("script_word_idx")
        if s_idx is None:
            s_idx = orig_word.get("_dp_script_index")

        eff_status = orig_word.get("algo_status") if _is_manual_color_protected(orig_word) else t.get("status")
        if s_idx is not None and 0 <= s_idx < len(script_tokens) and eff_status not in ("bad", "repeat"):
            trans_line_map[ti] = script_tokens[s_idx]["line"]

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

    last_matched_line = -1
    for ti in range(len(trans_tokens) - 1, -1, -1):
        tok = trans_tokens[ti]
        if _is_pure_long_bad(tok):
            continue
        if trans_line_map[ti] != -1:
            last_matched_line = trans_line_map[ti]
        elif _is_attachable(tok) and last_matched_line != -1:
            trans_line_map[ti] = last_matched_line

    last_matched_line = -1
    for ti, tok in enumerate(trans_tokens):
        if _is_pure_long_bad(tok):
            continue
        if trans_line_map[ti] != -1:
            last_matched_line = trans_line_map[ti]
        elif _is_attachable(tok) and trans_line_map[ti] == -1 and last_matched_line != -1:
            trans_line_map[ti] = last_matched_line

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
                    if sl in director_note_lines:
                        final_rows.append({
                            "script_text": script_lines[sl],
                            "transcript_tokens": [],
                            "transcript_text": "",
                            "script_kind": "director_note",
                            "transcript_kind": "director_note",
                        })
                    else:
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
            if sl in director_note_lines:
                final_rows.append({
                    "script_text": script_lines[sl],
                    "transcript_tokens": [],
                    "transcript_text": "",
                    "script_kind": "director_note",
                    "transcript_kind": "director_note",
                })
            else:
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
