#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: script_reader.py
ROLE: Core Engine (Script Document Ingestion)
DESCRIPTION:
Cross-platform, Unicode-safe reader for script files (.txt, .docx, .pdf).
Preserves paragraph boundaries, rejoins split Word XML text runs without tearing words,
normalizes PDF ligatures/NFD diacritics/line-break hyphenation, handles multi-encoding
Windows/Linux/macOS text files, and returns structured errors instead of pasting raw
English error strings into the script editor.
"""

from __future__ import annotations

import os
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from typing import Optional


OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# Soft hyphen, zero-width space, BOM
_INVISIBLE_CHARS_RE = re.compile(r"[\u00ad\u200b\u200c\u200d\ufeff]")
# End-of-line word hyphenation in PDFs (e.g. "przy-\nkład" -> "przykład")
_PDF_HYPHEN_WRAP_RE = re.compile(r"([^\W\d_])-[ \t]*\n[ \t]*([^\W\d_])", re.UNICODE)


@dataclass(frozen=True)
class ScriptReadResult:
    """Structured result of reading a script file."""
    ok: bool
    text: str = ""
    error_code: str = ""
    error_detail: str = ""


def _normalize_script_text(raw: str, *, preserve_single_newlines: bool = True) -> str:
    """Normalizes Unicode (NFKC) and whitespace while preserving paragraph boundaries."""
    if not raw:
        return ""
    text = unicodedata.normalize("NFKC", raw)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _INVISIBLE_CHARS_RE.sub("", text)
    # Collapse tabs and non-breaking spaces to normal spaces
    text = text.replace("\u00a0", " ").replace("\t", " ")

    if preserve_single_newlines:
        lines = [re.sub(r"[ ]+", " ", ln).strip() for ln in text.split("\n")]
        # Collapse 3+ blank lines down to a single empty separator line
        out_lines = []
        blank_run = 0
        for ln in lines:
            if not ln:
                blank_run += 1
                if blank_run == 1 and out_lines:
                    out_lines.append("")
            else:
                blank_run = 0
                out_lines.append(ln)
        while out_lines and not out_lines[-1]:
            out_lines.pop()
        return "\n".join(out_lines).strip()

    # Paragraph-preserving wrap join (for PDF pages with hard line wraps)
    paragraphs = re.split(r"\n[ \t]*\n+", text)
    cleaned_paras = []
    for para in paragraphs:
        joined = re.sub(r"[ \t]*\n[ \t]*", " ", para)
        joined = re.sub(r"[ ]+", " ", joined).strip()
        if joined:
            cleaned_paras.append(joined)
    return "\n\n".join(cleaned_paras).strip()


def _rejoin_pdf_hyphenation(page_text: str) -> str:
    """Rejoins words hyphenated across PDF line breaks when continuation starts lowercase."""
    if not page_text:
        return ""

    def _repl(match: re.Match) -> str:
        left_ch = match.group(1)
        right_ch = match.group(2)
        if right_ch.islower():
            return left_ch + right_ch
        return f"{left_ch}-{right_ch}"

    return _PDF_HYPHEN_WRAP_RE.sub(_repl, page_text)


def read_txt_file(path: str) -> ScriptReadResult:
    """Reads a plain-text script with cross-platform encoding fallback (UTF-8, UTF-16, CP1250/1252/1251)."""
    if not path or not os.path.isfile(path):
        return ScriptReadResult(False, error_code="not_found", error_detail=str(path or ""))
    try:
        with open(path, "rb") as f:
            raw_bytes = f.read()
    except OSError as exc:
        return ScriptReadResult(False, error_code="not_found", error_detail=str(exc))

    if not raw_bytes or not raw_bytes.strip():
        return ScriptReadResult(False, error_code="empty_file")

    # Reject obvious binary files (NUL bytes without UTF-16/UTF-32 BOM)
    has_utf16_bom = raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff"))
    has_utf32_bom = raw_bytes.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"))
    if b"\x00" in raw_bytes[:4096] and not (has_utf16_bom or has_utf32_bom):
        return ScriptReadResult(False, error_code="unsupported_format", error_detail="binary_content")

    # INVARIANT (Point 9): Support UTF-8 (with/without BOM), UTF-16, and Windows legacy Polish/EU encodings (cp1250/cp1252/cp1251).
    if has_utf32_bom:
        encodings = ("utf-32",)
    elif has_utf16_bom:
        encodings = ("utf-16",)
    elif raw_bytes.startswith(b"\xef\xbb\xbf"):
        encodings = ("utf-8-sig",)
    else:
        encodings = ("utf-8", "cp1250", "cp1252", "cp1251", "latin-1")

    decoded: Optional[str] = None
    last_err = ""
    for enc in encodings:
        try:
            decoded = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError as exc:
            last_err = str(exc)

    if decoded is None:
        return ScriptReadResult(False, error_code="encoding_error", error_detail=last_err)

    text = _normalize_script_text(decoded, preserve_single_newlines=True)
    if not text:
        return ScriptReadResult(False, error_code="empty_file")
    return ScriptReadResult(True, text=text)


def _extract_docx_paragraph_text(p_elem: ET.Element) -> str:
    """
    Extracts text from a single <w:p> paragraph element.

    INVARIANT (Point 9): Concatenates adjacent <w:t> runs directly without injecting
    spaces so Word spellcheck/formatting split runs (e.g. <w:t>prze</w:t><w:t>praszam</w:t>)
    never tear words in half, while skipping tracked deletions (<w:del>, <w:moveFrom>).
    """
    parts: list[str] = []

    def _walk(node: ET.Element) -> None:
        tag = node.tag
        local = tag.split("}", 1)[1] if "}" in tag else tag

        # Skip deleted / moved-from tracked-change runs and non-body fields
        if local in ("del", "moveFrom", "instrText", "delInstrText"):
            return
        if local == "t":
            if node.text:
                parts.append(node.text)
            return
        if local == "tab":
            parts.append(" ")
            return
        if local in ("br", "cr"):
            parts.append("\n")
            return
        if local == "noBreakHyphen":
            parts.append("-")
            return
        for child in node:
            _walk(child)

    _walk(p_elem)
    return "".join(parts)


def read_docx_file(path: str) -> ScriptReadResult:
    """Reads a .docx script preserving paragraphs and contiguous Word runs."""
    if not path or not os.path.isfile(path):
        return ScriptReadResult(False, error_code="not_found", error_detail=str(path or ""))

    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError as exc:
        return ScriptReadResult(False, error_code="not_found", error_detail=str(exc))

    # Encrypted Office Open XML (.docx with password) and legacy .doc use OLE2 container
    if head.startswith(OLE2_MAGIC):
        return ScriptReadResult(False, error_code="encrypted", error_detail="ole2_encrypted_or_legacy_doc")

    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return ScriptReadResult(False, error_code="corrupt_file", error_detail="missing word/document.xml")
            xml_content = zf.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        return ScriptReadResult(False, error_code="corrupt_file", error_detail=str(exc))
    except OSError as exc:
        return ScriptReadResult(False, error_code="not_found", error_detail=str(exc))

    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError as exc:
        return ScriptReadResult(False, error_code="corrupt_file", error_detail=str(exc))

    paragraphs: list[str] = []
    for elem in root.iter():
        tag = elem.tag
        local = tag.split("}", 1)[1] if "}" in tag else tag
        if local == "p":
            p_txt = _extract_docx_paragraph_text(elem)
            norm_p = _normalize_script_text(p_txt, preserve_single_newlines=True)
            if norm_p:
                paragraphs.append(norm_p)

    full_text = "\n\n".join(paragraphs).strip()
    if not full_text:
        return ScriptReadResult(False, error_code="empty_file")
    return ScriptReadResult(True, text=full_text)


def read_pdf_file(path: str) -> ScriptReadResult:
    """Reads a .pdf script with NFKC normalization, hyphenation rejoining, and encrypted/scanned detection."""
    if not path or not os.path.isfile(path):
        return ScriptReadResult(False, error_code="not_found", error_detail=str(path or ""))

    try:
        import pypdf  # type: ignore
    except ImportError:
        return ScriptReadResult(False, error_code="missing_pypdf")

    try:
        reader = pypdf.PdfReader(path)
    except Exception as exc:
        return ScriptReadResult(False, error_code="corrupt_file", error_detail=str(exc))

    if getattr(reader, "is_encrypted", False):
        decrypted = False
        try:
            res = reader.decrypt("")
            decrypted = bool(res)
        except Exception:
            decrypted = False
        if not decrypted:
            return ScriptReadResult(False, error_code="encrypted", error_detail="pdf_password_protected")

    pages = getattr(reader, "pages", None) or []
    if len(pages) == 0:
        return ScriptReadResult(False, error_code="empty_file")

    page_blocks: list[str] = []
    for page in pages:
        try:
            extracted = page.extract_text() or ""
        except Exception as exc:
            err_l = str(exc).lower()
            if "crypt" in err_l or "password" in err_l:
                return ScriptReadResult(False, error_code="encrypted", error_detail=str(exc))
            return ScriptReadResult(False, error_code="corrupt_file", error_detail=str(exc))
        if not extracted.strip():
            continue
        # Normalize NFKC first (resolves ligatures like 'fi'/'fl' and decomposed NFD diacritics)
        extracted = unicodedata.normalize("NFKC", extracted)
        extracted = extracted.replace("\r\n", "\n").replace("\r", "\n")
        extracted = _INVISIBLE_CHARS_RE.sub("", extracted)
        extracted = _rejoin_pdf_hyphenation(extracted)
        norm_page = _normalize_script_text(extracted, preserve_single_newlines=False)
        if norm_page:
            page_blocks.append(norm_page)

    full_text = "\n\n".join(page_blocks).strip()
    if not full_text:
        # Pages exist, but 0 selectable text -> scanned image-only PDF
        return ScriptReadResult(False, error_code="empty_pdf")
    return ScriptReadResult(True, text=full_text)


def read_script_file(path: str) -> ScriptReadResult:
    """Unified dispatcher for .txt, .docx, and .pdf script files."""
    if not path or not os.path.isfile(path):
        return ScriptReadResult(False, error_code="not_found", error_detail=str(path or ""))
    ext = os.path.splitext(path)[1].lower()
    if ext == ".txt":
        return read_txt_file(path)
    if ext == ".docx":
        return read_docx_file(path)
    if ext == ".pdf":
        return read_pdf_file(path)
    return ScriptReadResult(False, error_code="unsupported_format", error_detail=ext)
