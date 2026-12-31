#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Builds website/docs/index.html and website/assets/img/docs/*.webp from docs/guide/*.md.

Preserves the exact dark-theme layout, left navigation sidebar, client-side search
(#docsSearchInput / #docsSearchMeta / #docsEmptyState / data-keywords), lightbox
image preview, SEO/OpenGraph metadata, and deterministic ?v= cache-busting tokens.
"""

from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import markdown
from bs4 import BeautifulSoup, NavigableString, Tag
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GUIDE_DIR = REPO_ROOT / "docs" / "guide"
DEFAULT_OUT_HTML = REPO_ROOT / "website" / "docs" / "index.html"
DEFAULT_OUT_IMG_DIR = REPO_ROOT / "website" / "assets" / "img" / "docs"
APP_CONSTANTS = REPO_ROOT / "src" / "config" / "app_constants.py"
STYLES_CSS = REPO_ROOT / "website" / "assets" / "css" / "styles.css"
MAIN_JS = REPO_ROOT / "website" / "assets" / "js" / "main.js"
BANNER_SVG = REPO_ROOT / "website" / "assets" / "img" / "banner.svg"
OG_IMAGE = REPO_ROOT / "website" / "assets" / "img" / "og-image.png"

_CALLOUT_PREFIX_RE = re.compile(r"^\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*", re.I)
_CHAPTER_FILENAME_RE = re.compile(r"^\d{2}-.*\.md$", re.I)
_ASSET_CACHE_TOKEN_RE = re.compile(r"((?:styles\.css|main\.js)\?v=)[A-Za-z0-9._-]+")


def _normalize_asset_cache_tokens(html: str) -> str:
    """Normalize CI-stamped CSS/JS ?v= cache-bust tokens for strict content sync checks."""
    return _ASSET_CACHE_TOKEN_RE.sub(r"\1<CACHE_TOKEN>", html)

_BADGE_MAP = {
    "1 - Red": "badge-red",
    "2 - Blue": "badge-blue",
    "3 - Green": "badge-green",
}


@dataclass
class DocChapter:
    filename: str
    path: Path
    title: str
    nav_title: str
    slug: str
    keywords: str
    order: int
    body_md: str


def sanitize_ascii_dashes(text: str) -> str:
    return text.replace("\u2014", "-").replace("\u2013", "-")


def assert_no_long_dashes(text: str, context: str) -> None:
    if "\u2014" in text or "\u2013" in text:
        raise ValueError(f"Long dash (em/en dash) found in {context}")


def read_app_version() -> str:
    txt = APP_CONSTANTS.read_text(encoding="utf-8")
    m = re.search(r'^_DEFAULT_VERSION\s*=\s*"([^"]+)"', txt, re.M)
    if not m:
        raise RuntimeError("Could not locate _DEFAULT_VERSION in src/config/app_constants.py")
    return m.group(1).lstrip("vV").strip()


def file_hash_token(path: Path, length: int = 10, fallback: str = "20261208") -> str:
    if not path.is_file():
        return fallback
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest[:length]


_HTML_META_RE = re.compile(
    r"^\s*<!--\s*\n?\s*doc-meta:\s*\n(.*?)-->\s*",
    re.S,
)


def parse_frontmatter(raw_text: str, filename: str) -> Tuple[Dict[str, str], str]:
    """
    Parses leading metadata from either a GitHub-invisible HTML comment block
    (`<!--\\ndoc-meta:\\n...\\n-->`) or YAML frontmatter (`--- ... ---`), and returns (meta, body).
    """
    m_html = _HTML_META_RE.match(raw_text)
    if m_html:
        fm_text = m_html.group(1)
        body_text = raw_text[m_html.end() :].lstrip("\r\n")
    else:
        lines = raw_text.splitlines(keepends=True)
        if not lines or lines[0].strip() != "---":
            raise ValueError(f"{filename} is missing leading doc-meta comment or YAML frontmatter")

        end_idx = None
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                end_idx = idx
                break
        if end_idx is None:
            raise ValueError(f"{filename} has unclosed YAML frontmatter")

        fm_text = "".join(lines[1:end_idx])
        body_text = "".join(lines[end_idx + 1 :]).lstrip("\r\n")

    meta: Dict[str, str] = {}
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(fm_text) or {}
        if isinstance(loaded, dict):
            meta = {str(k).strip(): str(v).strip() for k, v in loaded.items() if v is not None}
    except ImportError:
        for line in fm_text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or ":" not in stripped:
                continue
            k, v = stripped.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")

    return meta, body_text


def load_chapters(guide_dir: Path) -> List[DocChapter]:
    if not guide_dir.is_dir():
        raise FileNotFoundError(f"Guide directory not found: {guide_dir}")

    chapters: List[DocChapter] = []
    seen_slugs = set()

    for md_path in sorted(guide_dir.iterdir()):
        if not md_path.is_file() or not _CHAPTER_FILENAME_RE.match(md_path.name):
            continue
        raw = md_path.read_text(encoding="utf-8")
        assert_no_long_dashes(raw, str(md_path))
        meta, body = parse_frontmatter(raw, md_path.name)

        title = meta.get("title") or md_path.stem
        order_str = meta.get("order") or md_path.name[:2]
        order = int(order_str)
        nav_title = meta.get("nav_title") or f"{order}. {title}"
        slug = meta.get("slug") or re.sub(r"[^a-z0-9-]+", "-", title.lower()).strip("-")
        keywords = meta.get("keywords", "")

        if not slug:
            raise ValueError(f"Empty slug in {md_path.name}")
        if slug in seen_slugs:
            raise ValueError(f"Duplicate slug '{slug}' in {md_path.name}")
        seen_slugs.add(slug)

        chapters.append(
            DocChapter(
                filename=md_path.name,
                path=md_path,
                title=title,
                nav_title=nav_title,
                slug=slug,
                keywords=keywords,
                order=order,
                body_md=body,
            )
        )

    chapters.sort(key=lambda c: (c.order, c.filename))
    if not chapters:
        raise RuntimeError(f"No numbered guide chapters (NN-*.md) found in {guide_dir}")
    return chapters


def _load_img_manifest(out_img_dir: Path) -> Dict[str, Dict[str, object]]:
    mf_path = out_img_dir / "manifest.json"
    if mf_path.is_file():
        try:
            data = json.loads(mf_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_img_manifest(out_img_dir: Path, manifest: Dict[str, Dict[str, object]]) -> None:
    out_img_dir.mkdir(parents=True, exist_ok=True)
    mf_path = out_img_dir / "manifest.json"
    serialized = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    if not mf_path.is_file() or mf_path.read_text(encoding="utf-8") != serialized:
        mf_path.write_text(serialized, encoding="utf-8")


def _convert_image_to_webp(
    src_path: Path,
    out_img_dir: Path,
    used_names: Dict[Path, str],
    manifest: Optional[Dict[str, Dict[str, object]]] = None,
    *,
    dry_run: bool = False,
    dirty_images: Optional[List[str]] = None,
) -> Tuple[str, int, int, str]:
    """
    Converts a source image to crisp lossless WebP in out_img_dir and returns
    (webp_filename, width, height, sha8_token). Skips re-encoding if src_sha256
    matches manifest.json so CI runners with different libwebp builds stay clean.
    When dry_run=True, never writes to disk and records out-of-sync images in dirty_images.
    """
    resolved = src_path.resolve()
    if resolved not in used_names:
        stem = re.sub(r"[^a-z0-9_-]+", "-", resolved.stem.lower()).strip("-") or "image"
        cand = f"{stem}.webp"
        existing_targets = set(used_names.values())
        if cand in existing_targets:
            short_h = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:6]
            cand = f"{stem}-{short_h}.webp"
        used_names[resolved] = cand

    webp_name = used_names[resolved]
    if not dry_run:
        out_img_dir.mkdir(parents=True, exist_ok=True)
    dest_path = out_img_dir / webp_name
    src_sha256 = hashlib.sha256(resolved.read_bytes()).hexdigest()

    entry = (manifest or {}).get(webp_name) if manifest is not None else None
    if (
        dest_path.is_file()
        and isinstance(entry, dict)
        and entry.get("src_sha256") == src_sha256
        and isinstance(entry.get("width"), int)
        and isinstance(entry.get("height"), int)
    ):
        existing_bytes = dest_path.read_bytes()
        token = hashlib.sha256(existing_bytes).hexdigest()[:8]
        return webp_name, int(entry["width"]), int(entry["height"]), token

    with Image.open(resolved) as im:
        width, height = im.size
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        target_im = im.convert("RGBA" if has_alpha else "RGB")
        from io import BytesIO

        buf = BytesIO()
        target_im.save(buf, format="WEBP", lossless=True, quality=100, method=6)
        new_bytes = buf.getvalue()

    if not dest_path.is_file() or dest_path.read_bytes() != new_bytes:
        if dry_run:
            if dirty_images is not None:
                dirty_images.append(webp_name)
        else:
            dest_path.write_bytes(new_bytes)

    if manifest is not None and not dry_run:
        manifest[webp_name] = {
            "src_sha256": src_sha256,
            "width": width,
            "height": height,
        }

    token = hashlib.sha256(new_bytes).hexdigest()[:8]
    return webp_name, width, height, token


def _transform_chapter_html(
    raw_html: str,
    chapter: DocChapter,
    slug_map: Dict[str, str],
    out_img_dir: Path,
    used_images: Dict[Path, str],
    img_manifest: Optional[Dict[str, Dict[str, object]]] = None,
    img_url_prefix: str = "/assets/img/docs",
    *,
    dry_run: bool = False,
    dirty_images: Optional[List[str]] = None,
) -> str:
    soup = BeautifulSoup(raw_html, "html.parser")

    # 0. Drop leading <h1> from chapter body if present (section wrapper emits <h2>{nav_title}</h2>)
    for child in list(soup.contents):
        if isinstance(child, NavigableString) and not str(child).strip():
            continue
        if isinstance(child, Tag) and child.name == "h1":
            child.decompose()
        break

    # 1. Blockquotes -> .docs-callout (strip GitHub [!NOTE]/[!TIP]/... tags)
    for bq in list(soup.find_all("blockquote")):
        first_p = bq.find("p")
        if first_p:
            # Strip [!NOTE] prefix from first text node
            for child in list(first_p.contents):
                if isinstance(child, NavigableString):
                    cleaned = _CALLOUT_PREFIX_RE.sub("", str(child))
                    child.replace_with(cleaned)
                    break
            # Clean leading whitespace / <br> after stripping [!NOTE]
            while first_p.contents and (
                (isinstance(first_p.contents[0], NavigableString) and not str(first_p.contents[0]).strip())
                or (isinstance(first_p.contents[0], Tag) and first_p.contents[0].name == "br")
            ):
                first_p.contents[0].extract()
        div = soup.new_tag("div", attrs={"class": "docs-callout"})
        inner_children = list(bq.contents)
        # If single <p>, unwrap it directly inside .docs-callout to match site style
        p_tags = [c for c in inner_children if isinstance(c, Tag) and c.name == "p"]
        non_ws = [
            c for c in inner_children
            if not (isinstance(c, NavigableString) and not str(c).strip())
        ]
        if len(p_tags) == 1 and len(non_ws) == 1:
            for item in list(p_tags[0].contents):
                div.append(item)
        else:
            for item in inner_children:
                div.append(item)
        bq.replace_with(div)

    # 2. Relative .md links -> #slug, badwords.dev internal links -> relative /path
    for a_tag in list(soup.find_all("a")):
        href = (a_tag.get("href") or "").strip()
        if not href:
            continue

        if href.startswith("https://badwords.dev"):
            path_part = href[len("https://badwords.dev") :] or "/"
            a_tag["href"] = path_part
            classes = list(a_tag.get("class") or [])
            for cls in ("text-emerald", "font-semibold"):
                if cls not in classes:
                    classes.append(cls)
            a_tag["class"] = classes
            continue

        if href.startswith(("http://", "https://", "mailto:")):
            a_tag["target"] = "_blank"
            a_tag["rel"] = "noopener noreferrer"
            classes = list(a_tag.get("class") or [])
            for cls in ("text-emerald", "font-semibold"):
                if cls not in classes:
                    classes.append(cls)
            a_tag["class"] = classes
            continue

        # Relative markdown chapter link (e.g. 03-davinci-resolve.md or ./03-davinci-resolve.md#section)
        base_href, _, _frag = href.partition("#")
        base_name = os.path.basename(base_href)
        if base_name in slug_map:
            a_tag["href"] = f"#{slug_map[base_name]}"
            classes = list(a_tag.get("class") or [])
            for cls in ("text-emerald", "font-semibold"):
                if cls not in classes:
                    classes.append(cls)
            a_tag["class"] = classes

    # 3. Standalone images -> .tilt-stage + lightbox trigger + WebP conversion
    for img in list(soup.find_all("img")):
        src = (img.get("src") or "").strip()
        if not src:
            continue
        alt = (img.get("alt") or chapter.title).strip()

        if src.startswith("/assets/img/"):
            img_url = src
            w_attr = img.get("width")
            h_attr = img.get("height")
            w_val = int(w_attr) if w_attr and str(w_attr).isdigit() else None
            h_val = int(h_attr) if h_attr and str(h_attr).isdigit() else None
        else:
            src_file = (chapter.path.parent / src).resolve()
            if not src_file.is_file():
                raise FileNotFoundError(
                    f"Image referenced in {chapter.filename} does not exist: {src} ({src_file})"
                )
            webp_name, w_val, h_val, tok = _convert_image_to_webp(
                src_file,
                out_img_dir,
                used_images,
                img_manifest,
                dry_run=dry_run,
                dirty_images=dirty_images,
            )
            img_url = f"{img_url_prefix}/{webp_name}?v={tok}"

        # Keep native crispness for smaller dialogs/crops (<1000px) so CSS never upscales them
        stage_attrs = {"class": "tilt-stage mt-5"}
        if w_val and w_val < 1000:
            stage_attrs["style"] = f"max-width:{w_val}px;"
        stage = soup.new_tag("div", attrs=stage_attrs)
        btn = soup.new_tag(
            "button",
            attrs={
                "type": "button",
                "data-lightbox-src": img_url,
                "data-lightbox-caption": alt,
                "class": "lightbox-trigger tilt-shot",
            },
        )
        new_img_attrs = {"src": img_url, "alt": alt, "loading": "lazy"}
        if w_val and h_val:
            new_img_attrs["width"] = str(w_val)
            new_img_attrs["height"] = str(h_val)
        new_img = soup.new_tag("img", attrs=new_img_attrs)
        btn.append(new_img)
        stage.append(btn)

        parent = img.parent
        if parent and parent.name == "p" and len([c for c in parent.contents if not (isinstance(c, NavigableString) and not str(c).strip())]) == 1:
            parent.replace_with(stage)
        else:
            img.replace_with(stage)

    # 4. Inline <kbd> -> <span class="kbd">, inline <code> -> <code class="kbd">
    for kbd in list(soup.find_all("kbd")):
        span = soup.new_tag("span", attrs={"class": "kbd"})
        span.string = kbd.get_text()
        kbd.replace_with(span)

    for code in list(soup.find_all("code")):
        if code.parent and code.parent.name == "pre":
            continue
        classes = list(code.get("class") or [])
        if "kbd" not in classes:
            classes.append("kbd")
        code["class"] = classes

    # 5. Color marker badges (**1 - Red**, **2 - Blue**, **3 - Green**)
    for strong in list(soup.find_all("strong")):
        txt = strong.get_text().strip()
        if txt in _BADGE_MAP:
            span = soup.new_tag("span", attrs={"class": _BADGE_MAP[txt]})
            span.string = txt
            strong.replace_with(span)

    # 6. Demote body headings (h1/h2 -> h3, h3 -> h4) and assign stable anchors
    seen_sub_ids: Dict[str, int] = {}
    for h_tag in list(soup.find_all(["h1", "h2", "h3", "h4"])):
        if h_tag.name in ("h1", "h2"):
            h_tag.name = "h3"
        elif h_tag.name == "h3":
            h_tag.name = "h4"
        elif h_tag.name == "h4":
            h_tag.name = "h5"
        if h_tag.name in ("h3", "h4") and not h_tag.get("id"):
            sub_slug = re.sub(r"[^a-z0-9]+", "-", h_tag.get_text().lower()).strip("-") or "topic"
            base_id = f"{chapter.slug}-{sub_slug}"
            n = seen_sub_ids.get(base_id, 0) + 1
            seen_sub_ids[base_id] = n
            h_tag["id"] = base_id if n == 1 else f"{base_id}-{n}"

    # 7. Tables -> <div class="table-wrap mt-4"><table class="compare-table" style="min-width:460px;">
    for tbl in list(soup.find_all("table")):
        tbl["class"] = ["compare-table"]
        tbl["style"] = "min-width:460px;"
        wrap = soup.new_tag("div", attrs={"class": "table-wrap mt-4"})
        tbl.replace_with(wrap)
        wrap.append(tbl)

    return soup.decode_contents().strip()


def build_docs_html(
    *,
    guide_dir: Path = DEFAULT_GUIDE_DIR,
    out_html: Path = DEFAULT_OUT_HTML,
    out_img_dir: Path = DEFAULT_OUT_IMG_DIR,
    bump_cache: str = "",
    version_override: str = "",
    clean_orphans: bool = True,
    dry_run: bool = False,
) -> Dict[str, object]:
    version = (version_override or read_app_version()).lstrip("vV").strip()
    chapters = load_chapters(guide_dir)
    slug_map = {ch.filename: ch.slug for ch in chapters}
    used_images: Dict[Path, str] = {}
    dirty_images: List[str] = []
    img_manifest = _load_img_manifest(out_img_dir)

    md_converter = markdown.Markdown(
        extensions=["tables", "fenced_code", "sane_lists"],
        output_format="html",
    )

    nav_links_html: List[str] = []
    sections_html: List[str] = []

    for idx, ch in enumerate(chapters):
        md_converter.reset()
        raw_section_html = md_converter.convert(ch.body_md)
        body_html = _transform_chapter_html(
            raw_section_html,
            ch,
            slug_map,
            out_img_dir,
            used_images,
            img_manifest,
            dry_run=dry_run,
            dirty_images=dirty_images,
        )
        active_cls = ' class="is-active"' if idx == 0 else ""
        nav_links_html.append(
            f'              <a href="#{html_lib.escape(ch.slug)}"{active_cls}>{html_lib.escape(ch.nav_title)}</a>'
        )
        sections_html.append(
            f'            <section id="{html_lib.escape(ch.slug)}" data-keywords="{html_lib.escape(ch.keywords)}">\n'
            f'              <h2>{html_lib.escape(ch.nav_title)}</h2>\n'
            f'{_indent_block(body_html, 14)}\n'
            f'            </section>'
        )

    active_webp = set(used_images.values())
    if clean_orphans and out_img_dir.is_dir():
        for existing in list(out_img_dir.iterdir()):
            if existing.is_file() and existing.suffix.lower() == ".webp" and existing.name not in active_webp:
                if dry_run:
                    dirty_images.append(existing.name)
                else:
                    existing.unlink()
    if not dry_run:
        if clean_orphans:
            img_manifest = {k: v for k, v in img_manifest.items() if k in active_webp}
        if active_webp or (out_img_dir / "manifest.json").is_file():
            _save_img_manifest(out_img_dir, img_manifest)

    css_token = bump_cache or file_hash_token(STYLES_CSS, 10, "20261208")
    js_token = bump_cache or file_hash_token(MAIN_JS, 10, "20261208")
    banner_token = file_hash_token(BANNER_SVG, 8, "20261127k")
    og_token = file_hash_token(OG_IMAGE, 8, "20261127n")

    section_count = len(chapters)
    nav_block = "\n".join(nav_links_html)
    sections_block = "\n\n".join(sections_html)

    full_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>BadWords v{version} Documentation &amp; User Guide</title>
  <meta name="description" content="Official manual for BadWords v{version}: installation, Standalone Mode, DaVinci Resolve 19-22+ Free/Studio Lua Bridge, local AI models, silence tuning, and XML/OTIO/EDL export." />
  <meta name="keywords" content="BadWords documentation, BadWords user guide, DaVinci Resolve rough cut, local AI video editor, silence removal, filler words, FCP7 XML export, faster-whisper, whisper.cpp, mlx-whisper" />
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1" />
  <link rel="canonical" href="https://badwords.dev/docs" />

  <meta property="og:type" content="article" />
  <meta property="og:site_name" content="BadWords" />
  <meta property="og:title" content="BadWords v{version} Documentation &amp; User Manual" />
  <meta property="og:description" content="Official manual for BadWords v4: Standalone Mode, DaVinci Resolve 21.1+ Bridge, Silence Tuning, Script Diff, and XML/OTIO/EDL export." />
  <meta property="og:url" content="https://badwords.dev/docs" />
  <meta property="og:image" content="https://badwords.dev/assets/img/og-image.png?v={og_token}" />

  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="BadWords v{version} Documentation" />
  <meta name="twitter:description" content="Official manual for local AI rough cutting in BadWords v4." />
  <meta name="twitter:image" content="https://badwords.dev/assets/img/og-image.png?v={og_token}" />

  <link rel="icon" href="/favicon.ico" sizes="any" />
  <link rel="apple-touch-icon" sizes="180x180" href="/assets/img/apple-touch-icon.png" />
  <meta name="theme-color" content="#161616" />

  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="/assets/css/styles.css?v={css_token}" />

  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    "itemListElement": [
      {{ "@type": "ListItem", "position": 1, "name": "Home", "item": "https://badwords.dev/" }},
      {{ "@type": "ListItem", "position": 2, "name": "Documentation", "item": "https://badwords.dev/docs" }}
    ]
  }}
  </script>
</head>
<body>
  <header class="site-header">
    <div class="container header-inner">
      <a href="/" class="brand-link"><img src="/assets/img/banner.svg?v={banner_token}" alt="BadWords" width="136" height="28" class="brand-logo" /></a>
      <nav class="desktop-nav" aria-label="Primary Navigation">
        <a href="/features">Features</a>
        <a href="/compare">Compare</a>
        <a href="/davinci-resolve">DaVinci Resolve</a>
        <a href="/docs" class="is-active">Docs</a>
        <a href="/changelog">Changelog</a>
      </nav>
      <div class="header-actions">
        <a href="https://github.com/veritus-git/BadWords" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-secondary">
          <svg width="16" height="16" fill="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path fill-rule="evenodd" clip-rule="evenodd" d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z" /></svg>
          <span>GitHub</span>
        </a>
        <a href="/download" class="btn btn-sm btn-primary">Download Free</a>
      </div>
      <button id="mobileMenuBtn" type="button" aria-label="Toggle navigation menu" aria-expanded="false" class="mobile-menu-btn">
        <svg id="menuIconOpen" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 6h16M4 12h16M4 18h16" /></svg>
        <svg id="menuIconClose" class="hidden" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12" /></svg>
      </button>
    </div>
    <div id="mobileMenuPanel" class="mobile-menu-panel hidden">
      <div class="mobile-menu-links">
        <a href="/features" class="mobile-link">Features</a>
        <a href="/compare" class="mobile-link">Compare</a>
        <a href="/davinci-resolve" class="mobile-link">DaVinci Resolve</a>
        <a href="/docs" class="mobile-link is-active">Documentation</a>
        <a href="/changelog" class="mobile-link">Changelog</a>
        <a href="https://github.com/veritus-git/BadWords" target="_blank" rel="noopener noreferrer">GitHub</a>
        <div class="mt-3"><a href="/download" class="btn btn-md btn-primary" style="width:100%;">Download Free</a></div>
      </div>
    </div>
  </header>

  <main>
    <section class="section-subhero glow-top-center">
      <div class="container">
        <nav class="breadcrumb" aria-label="Breadcrumb">
          <a href="/">Home</a><span>/</span><span>Documentation</span>
        </nav>
        <p class="eyebrow">Official Manual - v{version}</p>
        <h1 class="h1-page">BadWords Documentation</h1>
        <p class="lead">
          Complete reference for BadWords v{version}: installation, Standalone File Mode, DaVinci Resolve Free 21.1+ Lua Bridge, local AI models, live silence tuning, script diffing, and multi-NLE XML export.
        </p>
      </div>
    </section>

    <section class="section section-alt" style="padding-top:2.75rem;">
      <div class="container">
        <div class="docs-layout">
          <aside class="docs-sidebar" aria-label="Documentation Navigation">
            <label for="docsSearchInput" class="sr-only">Search documentation</label>
            <div class="docs-search-wrap">
              <input id="docsSearchInput" type="search" placeholder="Search docs (e.g. Bridge, XML, CUDA)..." class="docs-search-input" />
              <button id="docsSearchClear" type="button" aria-label="Clear search" class="docs-search-clear hidden">x</button>
            </div>
            <div id="docsSearchMeta" class="docs-search-meta">All {section_count} sections - press / to search</div>

            <nav class="docs-nav">
{nav_block}
            </nav>
          </aside>

          <article class="docs-article">
            <div id="docsSearchResults" class="docs-search-results hidden" aria-live="polite"></div>
            <div id="docsEmptyState" class="card card-lg hidden" style="margin-bottom:2rem;">
              <p class="text-bright font-semibold">No documentation sections matched your search.</p>
              <p class="mt-1 text-sm text-muted">Try keywords like <code class="kbd">Bridge</code>, <code class="kbd">XML</code>, <code class="kbd">silence</code>, <code class="kbd">MLX</code>, or <code class="kbd">shortcuts</code>.</p>
            </div>

{sections_block}
          </article>
        </div>
      </div>
    </section>
  </main>

  <footer class="site-footer">
    <div class="container">
      <div class="footer-grid">
        <div>
          <a href="/" class="brand-link"><img src="/assets/img/banner.svg?v={banner_token}" alt="BadWords" width="128" height="26" class="brand-logo" /></a>
          <p class="mt-3 text-sm text-muted" style="max-width:20rem;">Free, 100% local open-source AI rough cut studio for DaVinci Resolve, Premiere Pro, and Final Cut Pro.</p>
        </div>
        <div>
          <h3 class="footer-heading">Product</h3>
          <ul class="footer-links">
            <li><a href="/features">Features</a></li>
            <li><a href="/compare">Compare Alternatives</a></li>
            <li><a href="/davinci-resolve">DaVinci Resolve Guide</a></li>
            <li><a href="/changelog">Changelog (v1 - v4)</a></li>
          </ul>
        </div>
        <div>
          <h3 class="footer-heading">Download &amp; Docs</h3>
          <ul class="footer-links">
            <li><a href="/download/windows">Windows Setup</a></li>
            <li><a href="/download/mac">macOS Setup</a></li>
            <li><a href="/download/linux">Linux Setup</a></li>
            <li><a href="/docs">Documentation (v{version})</a></li>
          </ul>
        </div>
        <div>
          <h3 class="footer-heading">Community &amp; Contact</h3>
          <ul class="footer-links">
            <li><a href="https://www.youtube.com/@badwordsapp" target="_blank" rel="noopener noreferrer">YouTube (@badwordsapp)</a></li>
            <li><a href="https://www.tiktok.com/@badwords" target="_blank" rel="noopener noreferrer">TikTok (@badwords)</a></li>
            <li><a href="https://www.reddit.com/r/badwordsapp" target="_blank" rel="noopener noreferrer">Reddit (r/badwordsapp)</a></li>
            <li><a href="https://buymeacoffee.com/badwords" target="_blank" rel="noopener noreferrer">Support - Buy Me a Coffee</a></li>
            <li><a href="https://github.com/veritus-git/BadWords" target="_blank" rel="noopener noreferrer">GitHub &amp; Issues</a></li>
            <li><a href="mailto:badwords.git@gmail.com">badwords.git@gmail.com</a></li>
            <li><a href="/privacy">Privacy Policy</a></li>
          </ul>
        </div>
      </div>
      <div class="footer-bottom">
        <span>BadWords v{version} - MIT Open Source (c) 2026 Szymon Wolarz</span>
        <span>Not affiliated with Blackmagic Design.</span>
      </div>
    </div>
  </footer>

  <div id="lightboxModal" class="lightbox-modal" role="dialog" aria-modal="true" aria-labelledby="lightboxCaption">
    <div class="lightbox-inner">
      <div class="lightbox-top">
        <p id="lightboxCaption" class="mono-meta" style="margin:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;"></p>
        <button id="lightboxCloseBtn" type="button" aria-label="Close fullscreen preview" class="btn btn-sm btn-surface font-mono">Esc</button>
      </div>
      <div class="lightbox-frame"><img id="lightboxImg" src="" alt="" /></div>
    </div>
  </div>
  <script src="/assets/js/main.js?v={js_token}" defer></script>
</body>
</html>
"""

    full_html = sanitize_ascii_dashes(full_html)
    assert_no_long_dashes(full_html, str(out_html))

    if not dry_run:
        out_html.parent.mkdir(parents=True, exist_ok=True)
        if not out_html.is_file() or out_html.read_text(encoding="utf-8") != full_html:
            out_html.write_text(full_html, encoding="utf-8")

    return {
        "version": version,
        "sections": len(chapters),
        "images": len(used_images),
        "out_html": str(out_html),
        "html": full_html,
        "images_out_of_sync": bool(dirty_images),
        "dirty_images": dirty_images,
    }


def _indent_block(text: str, spaces: int) -> str:
    prefix = " " * spaces
    return "\n".join(prefix + line if line else "" for line in text.splitlines())


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile docs/guide/*.md into website/docs/index.html")
    parser.add_argument("--guide-dir", type=Path, default=DEFAULT_GUIDE_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_HTML)
    parser.add_argument("--img-dir", type=Path, default=DEFAULT_OUT_IMG_DIR)
    parser.add_argument("--bump-cache", default="", help="Override CSS/JS ?v= token")
    parser.add_argument("--version", default="", help="Override version label")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if website/docs/index.html is out of sync")
    args = parser.parse_args()

    if args.check:
        before = args.out.read_text(encoding="utf-8") if args.out.is_file() else ""
        res = build_docs_html(
            guide_dir=args.guide_dir,
            out_html=args.out,
            out_img_dir=args.img_dir,
            bump_cache=args.bump_cache,
            version_override=args.version,
            dry_run=True,
        )
        if args.bump_cache:
            html_mismatch = before != res["html"]
        else:
            html_mismatch = _normalize_asset_cache_tokens(before) != _normalize_asset_cache_tokens(res["html"])
        if html_mismatch or res["images_out_of_sync"]:
            print("Docs HTML/images are out of sync (run without --check to update).", file=sys.stderr)
            return 1
        print(f"Docs OK ({res['sections']} sections, {res['images']} images)")
        return 0

    res = build_docs_html(
        guide_dir=args.guide_dir,
        out_html=args.out,
        out_img_dir=args.img_dir,
        bump_cache=args.bump_cache,
        version_override=args.version,
    )
    print(f"Built {res['out_html']} (v{res['version']}, {res['sections']} sections, {res['images']} images)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
