#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: algorithms.py
ROLE: Core Module (Facade & Shared Text/GUI Helpers)
DESCRIPTION:
Unified entry point for script reading (`engine.script_reader`), script comparison
and Side-by-Side layout (`engine.script_compare`), Standalone v6.1 repeat detection
(`engine.standalone_analyzer`), auto-filler syncing, and transcript status propagation.
"""

import difflib
import re
import unicodedata

from osdoc import log_info

from engine.script_reader import (
    ScriptReadResult,
    read_docx_file,
    read_pdf_file,
    read_script_file,
    read_txt_file,
)
from engine.script_compare import (
    AnalysisResult,
    CompareEngine,
    CompareEngineBase,
    MULTILINGUAL_STOP_WORDS,
    THRESH_LONG,
    THRESH_MID,
    THRESH_SHORT,
    _script_lines_for_side_by_side,
    _side_by_side_text_from_transcript_tokens,
    _tokens_from_words_data,
    build_side_by_side_alignment,
    calculate_script_missing_ranges,
    calculate_similarity,
    check_fuzzy_match,
    compare_script_to_transcript,
    compute_script_hash,
    fold_diacritics_text,
    has_valid_script_mapping,
    run_script_comparison,
    simplified_metaphone,
    super_clean,
    tokenize_v5,
)

# ==========================================
# CONSTANTS & SHARED TEXT HELPERS
# ==========================================

STOP_WORDS = {
    "a", "an", "the", "in", "on", "at", "to", "of", "i", "you",
    "he", "she", "it", "we", "they", "is", "are", "and", "or",
}

_PL_DIACRITIC_FOLD = {
    "ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n",
    "ó": "o", "ś": "s", "ź": "z", "ż": "z",
}

_TRAILING_CLOSING_CHARS = "\"'\u201d\u201e\u00bb\u2019)]}"
_SENTENCE_END_PUNCT = (".", "?", "!", "\u3002", "\uff1f", "\uff01")


def normalize_token_edges(text) -> str:
    """Strips leading/trailing Unicode punctuation (quotes, dashes, ellipsis, brackets) and lowercases."""
    t = str(text or "").strip().lower()
    return re.sub(r"^[^\w]+|[^\w]+$", "", t)


def fold_base_letter(ch: str) -> str:
    """Folds Polish and general Latin diacritics to their base ASCII letter for partial-word matching."""
    if not ch:
        return ""
    c = ch[0].lower()
    if c in _PL_DIACRITIC_FOLD:
        return _PL_DIACRITIC_FOLD[c]
    decomposed = unicodedata.normalize("NFKD", c)
    for part in decomposed:
        if not unicodedata.combining(part):
            return part
    return c


def ends_sentence_punct(text) -> bool:
    """Returns True when a token ends a completed sentence (including inside closing quotes/brackets),
    while excluding trailing ellipses ('...' or Unicode ellipsis) used for stutters/hesitations."""
    raw = str(text or "").strip()
    if not raw:
        return False
    stripped = raw.rstrip(_TRAILING_CLOSING_CHARS)
    if not stripped:
        return False
    if stripped.endswith("...") or stripped.endswith("\u2026"):
        return False
    return stripped.endswith(_SENTENCE_END_PUNCT)


# ==========================================
# LEGACY COMPATIBILITY WRAPPERS
# ==========================================

def read_docx_text(path: str) -> str:
    """Compatibility wrapper delegating to `engine.script_reader.read_docx_file`."""
    res = read_docx_file(path)
    if res.ok:
        return res.text
    detail = f": {res.error_detail}" if res.error_detail else ""
    return f"[Error reading .docx] {res.error_code}{detail}"


def read_pdf_text(path: str) -> str:
    """Compatibility wrapper delegating to `engine.script_reader.read_pdf_file`."""
    res = read_pdf_file(path)
    if res.ok:
        return res.text
    if res.error_code == "missing_pypdf":
        return "[Error] pypdf library missing."
    detail = f": {res.error_detail}" if res.error_detail else ""
    return f"[Error reading PDF] {res.error_code}{detail}"


def sanitize_hallucinations(transcript_words):
    """
    Legacy Stage 9 compatibility helper (ASR v2 uses engine.asr_v2.sanitize_hallucinations_safe).
    Removes rapid technical hallucination loops: same word repeating > 3 times
    consecutively with each occurrence < 0.2s. Keeps first 2 instances, drops the rest.
    """
    if not transcript_words:
        return transcript_words

    cleaned = []
    i = 0
    total_dropped = 0

    while i < len(transcript_words):
        w = transcript_words[i]
        raw_text = re.sub(r"[^\w]", "", w.get("text", "")).lower()
        if not raw_text:
            cleaned.append(w)
            i += 1
            continue

        run_count = 1
        while i + run_count < len(transcript_words):
            cand_text = re.sub(r"[^\w]", "", transcript_words[i + run_count].get("text", "")).lower()
            if cand_text == raw_text:
                run_count += 1
            else:
                break

        if run_count > 3:
            all_short = all(
                (transcript_words[i + k].get("end", 0) - transcript_words[i + k].get("start", 0)) < 0.2
                for k in range(run_count)
            )
            if all_short:
                cleaned.extend(transcript_words[i:i + 2])
                total_dropped += run_count - 2
                i += run_count
                continue

        cleaned.append(w)
        i += 1

    if total_dropped > 0:
        log_info(f"Sanitizer removed {total_dropped} hallucinated words.")

    return cleaned


def apply_debug_rgb_pattern(words_data):
    """
    Debug Mode: Colors entire transcript in Red-Green-Blue cycle.
    Used to test timestamp alignment and timeline cut precision.
    """
    pattern = ["bad", "typo", "repeat"]
    cycle_idx = 0
    log_info("[DEBUG] Applying RGB Pattern to all words...")

    for w in words_data:
        if w.get("type") in ["silence", "inaudible"]:
            continue
        status = pattern[cycle_idx % 3]
        w["status"] = status
        w["selected"] = True
        w["manual_status"] = status
        w["is_auto"] = False
        cycle_idx += 1

    return AnalysisResult(words_data, missing_indices=[])


def absorb_inaudible_into_repeats(words_data):
    """
    INVARIANT (Point 8): Deliberate no-op compatibility stub.
    Preserves [inaudible] / (...) fragments intact across Compare and Standalone
    runs so brown/manual markings are never absorbed into blue repeats.
    """
    return words_data


def _fuzzy_word_eq(a, b):
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1 or max(la, lb) < 4:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.70


def analyze_repeats(words_data, show_inaudible=True, algo_settings=None, audio_path=None):
    """
    Standalone Human Error & Repeat Detector v6.1 PURE (Point 8 Cemented).
    Delegates to `engine.standalone_analyzer.analyze_standalone_v6`.
    """
    if not words_data:
        return words_data, 0
    if algo_settings is None:
        algo_settings = {}
    from engine.standalone_analyzer import analyze_standalone_v6

    sensitivity = algo_settings.get("algo_standalone_sensitivity", "balanced")
    return analyze_standalone_v6(
        words_data,
        audio_path=audio_path,
        sensitivity=sensitivity,
        algo_settings=algo_settings,
    )


# ==========================================
# GUI LOGIC HELPERS (Decoupled Logic)
# ==========================================

def apply_auto_filler_logic(words_data, fillers, is_enabled):
    """
    Applies or clears automatic filler-word markings in place.

    INVARIANT (Point 8, Decision 5A):
    - Touches ONLY filler-related flags/states; NEVER wipes non-filler auto marks
      ('repeat', 'typo', Compare 'bad', or '[inaudible]') when toggled OFF or when
      the filler list is edited and saved.
    - Synchronizes word['is_filler'] with the active filler list so added fillers
      persist through _calculate_visual_layer and removed fillers never come back.
    - Respects manual_status (both manual colors and Eraser 'normal').
    """
    if not words_data:
        return words_data

    fillers_set = {
        normalize_token_edges(f)
        for f in (fillers or [])
        if normalize_token_edges(f)
    }

    for w in words_data:
        if not isinstance(w, dict):
            continue
        if (
            w.get("type") in ("silence", "inaudible")
            or w.get("is_inaudible")
            or w.get("_is_hallucination")
        ):
            continue

        clean_text = normalize_token_edges(w.get("text", ""))
        matches_filler = bool(clean_text and clean_text in fillers_set)
        was_filler = bool(w.get("is_filler"))
        m_stat = w.get("manual_status")

        w["is_filler"] = matches_filler

        if is_enabled and matches_filler:
            if not m_stat:
                if w.get("algo_status") in (None, "normal", "bad"):
                    w["algo_status"] = "bad"
                w["status"] = "bad"
                w["is_auto"] = True
                w["selected"] = True
                w["overlay_suppressed"] = False
        elif was_filler:
            if not m_stat and w.get("is_auto") and w.get("status") == "bad":
                if w.get("algo_status") == "bad":
                    w["algo_status"] = None
                fallback = w.get("algo_status") if w.get("algo_status") in ("repeat", "typo", "bad") else None
                w["status"] = fallback
                w["is_auto"] = bool(fallback)
                w["selected"] = fallback in ("bad", "inaudible", "typo", "repeat")

    return words_data


def propagate_status_change(words_data, target_id, new_status):
    """
    Calculates which words need status updates based on 'inaudible' grouping.
    Returns a list of tuples: (word_id, final_status).
    Also updates 'manual_status' to allow base-layer persistence.

    INVARIANT (Point 8): Resolves target_id safely by word['id'] (with O(1) fast path
    when list index matches id, and index fallback for legacy callers passing list index)
    and expands across contiguous inaudible/silence runs.
    """
    updates = []
    if not words_data or target_id is None:
        return updates

    target_idx = None
    if isinstance(target_id, int) and 0 <= target_id < len(words_data):
        target_idx = target_id
    else:
        for i, cand in enumerate(words_data):
            if isinstance(cand, dict) and cand.get("id") == target_id:
                target_idx = i
                break

    if target_idx is None:
        return updates

    target_w = words_data[target_idx]

    if target_w.get("is_inaudible") or target_w.get("type") == "inaudible":
        start = target_idx
        while start > 0:
            prev = words_data[start - 1]
            if prev.get("is_inaudible") or prev.get("type") in ("silence", "inaudible"):
                start -= 1
            else:
                break

        end = target_idx
        while end < len(words_data) - 1:
            nxt = words_data[end + 1]
            if nxt.get("is_inaudible") or nxt.get("type") in ("silence", "inaudible"):
                end += 1
            else:
                break

        for i in range(start, end + 1):
            w = words_data[i]
            if w.get("is_inaudible") or w.get("type") == "inaudible":
                w["status"] = new_status
                w["manual_status"] = new_status
                w["is_auto"] = False
                w["selected"] = new_status in ["bad", "inaudible", "typo", "repeat"]
                updates.append((w.get("id", i), new_status))
    else:
        target_w["status"] = new_status
        target_w["manual_status"] = new_status
        target_w["is_auto"] = False
        target_w["selected"] = new_status in ["bad", "inaudible", "typo", "repeat"]
        updates.append((target_w.get("id", target_idx), new_status))

    return updates
