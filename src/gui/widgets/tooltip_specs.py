#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: tooltip_specs.py
ROLE: Structured Tooltip Registry
DESCRIPTION:
Registers clean TooltipSpec builders for the structured (i) information tooltips
using verbatim localized companion keys from src/i18n/*.json.
"""

from __future__ import annotations

from typing import Callable, Optional

from gui.widgets.tooltip import TooltipSpec, register_tooltip_formatter


def _t(txt_fn: Callable[[str], str], key: str) -> str:
    try:
        val = txt_fn(key)
        if isinstance(val, str) and val and val != key:
            return val.strip()
    except Exception:
        pass
    return ""


def _build_model_size_spec(txt_fn: Callable[[str], str]) -> Optional[TooltipSpec]:
    intro = _t(txt_fn, "tt_model_size_info_intro")
    hdr = _t(txt_fn, "tt_model_size_info_disk_hdr")
    note = _t(txt_fn, "tt_model_size_info_note")
    if not intro and not hdr:
        return None
    bullets = []
    for name in ("tiny", "base", "small", "medium", "turbo", "large"):
        lbl = _t(txt_fn, f"tt_model_size_info_b_{name}_lbl")
        val = _t(txt_fn, f"tt_model_size_info_b_{name}_val")
        if lbl or val:
            bullets.append((lbl, val))
    return TooltipSpec(
        paragraphs=(intro,) if intro else (),
        section_title=hdr,
        bullets=tuple(bullets),
        note=note,
        max_width=380,
    )


def _build_source_info_spec(base_key: str) -> Callable[[Callable[[str], str]], Optional[TooltipSpec]]:
    def _builder(txt_fn: Callable[[str], str]) -> Optional[TooltipSpec]:
        intro = _t(txt_fn, f"{base_key}_intro")
        hdr = _t(txt_fn, f"{base_key}_hdr")
        body = _t(txt_fn, f"{base_key}_body")
        if not intro and not body:
            return None
        extra = ((hdr, (body,)),) if (hdr or body) else ()
        return TooltipSpec(
            paragraphs=(intro,) if intro else (),
            extra_sections=extra,
            max_width=400,
        )
    return _builder


def _build_source_mas_spec(txt_fn: Callable[[str], str]) -> Optional[TooltipSpec]:
    hdr = _t(txt_fn, "tt_source_info_mas_note_hdr")
    body = _t(txt_fn, "tt_source_info_mas_note_body")
    if not hdr and not body:
        return None
    return TooltipSpec(
        title=hdr,
        paragraphs=(body,) if body else (),
        max_width=400,
    )


def build_combined_source_info_spec(
    base_key: str,
    txt_fn: Callable[[str], str],
    include_mas_note: bool = False,
) -> Optional[TooltipSpec]:
    """Combines the active source info TooltipSpec with the optional MAS Sandbox section."""
    base_spec = _build_source_info_spec(base_key)(txt_fn)
    if base_spec is None:
        return None
    if not include_mas_note:
        return base_spec
    mas_hdr = _t(txt_fn, "tt_source_info_mas_note_hdr")
    mas_body = _t(txt_fn, "tt_source_info_mas_note_body")
    if not mas_hdr and not mas_body:
        return base_spec
    extra = list(base_spec.extra_sections)
    extra.append((mas_hdr, (mas_body,) if mas_body else ()))
    return TooltipSpec(
        title=base_spec.title,
        paragraphs=base_spec.paragraphs,
        section_title=base_spec.section_title,
        bullets=base_spec.bullets,
        note=base_spec.note,
        max_width=base_spec.max_width,
        extra_sections=tuple(extra),
    )


def _build_why_silence_spec(txt_fn: Callable[[str], str]) -> Optional[TooltipSpec]:
    hdr = _t(txt_fn, "tt_why_silence_options_hidden_hdr")
    p1 = _t(txt_fn, "tt_why_silence_options_hidden_p1")
    p2 = _t(txt_fn, "tt_why_silence_options_hidden_p2")
    note = _t(txt_fn, "tt_why_silence_options_hidden_note")
    if not hdr and not p1:
        return None
    paras = tuple(p for p in (p1, p2) if p)
    return TooltipSpec(title=hdr, paragraphs=paras, note=note, max_width=360)


def _build_paragraphs_spec(keys, max_width: int = 380):
    def _builder(txt_fn: Callable[[str], str]) -> Optional[TooltipSpec]:
        paras = tuple(p for p in (_t(txt_fn, k) for k in keys) if p)
        if not paras:
            return None
        return TooltipSpec(paragraphs=paras, max_width=max_width)
    return _builder


def ensure_default_tooltip_specs() -> None:
    register_tooltip_formatter("tt_model_size_info", _build_model_size_spec)
    register_tooltip_formatter("tt_source_info_free", _build_source_info_spec("tt_source_info_free"))
    register_tooltip_formatter("tt_source_info_studio", _build_source_info_spec("tt_source_info_studio"))
    register_tooltip_formatter("tt_source_info_not_installed", _build_source_info_spec("tt_source_info_not_installed"))
    register_tooltip_formatter("tt_source_info_mas_note", _build_source_mas_spec)
    register_tooltip_formatter("tt_why_silence_options_hidden", _build_why_silence_spec)
    register_tooltip_formatter(
        "tt_more_accurate",
        _build_paragraphs_spec(("tt_more_accurate_p1", "tt_more_accurate_p2", "tt_more_accurate_p3"), max_width=380),
    )
    register_tooltip_formatter(
        "tt_jump_to_word_info",
        _build_paragraphs_spec(("tt_jump_to_word_info_p1", "tt_jump_to_word_info_p2"), max_width=350),
    )
    register_tooltip_formatter(
        "tt_export_preserve_audio",
        _build_paragraphs_spec(("tt_export_preserve_audio_p1", "tt_export_preserve_audio_p2"), max_width=370),
    )


ensure_default_tooltip_specs()
