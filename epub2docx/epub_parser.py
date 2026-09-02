"""Opens an EPUB file and classifies its spine items.

Provides structured access to the book's content, metadata,
NCX navigation labels, images, and classified spine items.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import ebooklib
from ebooklib import epub
from lxml import etree

from epub2docx.constants import (
    FRONT_MATTER_KEYWORDS,
    BACK_MATTER_KEYWORDS,
    AUTHOR_NOTE_KEYWORDS,
    LABEL_FILLER_WORDS,
    SPINE_ID_PATTERNS,
    SPINE_ID_PREFIX,
)


@dataclass
class SpineItem:
    """A classified item from the EPUB spine."""
    item_id: str
    href: str
    ncx_label: Optional[str]
    classification: str  # "chapter", "dedication", "part_divider", etc.
    content_bytes: bytes = field(repr=False)


@dataclass
class ParsedEpub:
    """The result of parsing an EPUB file."""
    title: str
    author: str
    spine_items: List[SpineItem]
    images: Dict[str, bytes]  # href -> image bytes


def parse_epub(epub_path: str) -> ParsedEpub:
    """Parse an EPUB file and classify its spine items.

    Args:
        epub_path: Path to the .epub file.

    Returns:
        A ParsedEpub with classified spine items and image data.
    """
    book = epub.read_epub(epub_path)

    # Extract metadata
    title = _get_metadata(book, "title") or "Unknown Title"
    author = _get_metadata(book, "creator") or ""

    # Build NCX label lookup: href -> label
    ncx_labels = _build_ncx_labels(book)

    # Build image lookup: href -> bytes
    images = {}
    for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
        images[item.get_name()] = item.get_content()

    # Classify spine items. Chapter numbering is owned entirely by the
    # converter (it can split one spine item into many chapters).
    spine_items = []

    for item_id, linear in book.spine:
        item = book.get_item_with_id(item_id)
        if item is None:
            continue

        href = item.get_name()
        ncx_label = ncx_labels.get(href)
        content = item.get_content()

        classification = _classify_item(item_id, ncx_label, content)

        spine_items.append(SpineItem(
            item_id=item_id,
            href=href,
            ncx_label=ncx_label,
            classification=classification,
            content_bytes=content,
        ))

    return ParsedEpub(
        title=title,
        author=author,
        spine_items=spine_items,
        images=images,
    )


def _get_metadata(book, key: str) -> Optional[str]:
    """Extract a Dublin Core metadata value."""
    vals = book.get_metadata("DC", key)
    if vals:
        return vals[0][0]
    return None


def _build_ncx_labels(book) -> Dict[str, str]:
    """Build a mapping of href -> NCX/TOC label.

    The first TOC entry that points at a file wins. Nested entries usually
    point at anchors inside the same file ("Appendix" -> app.htm, then
    "House Stark" -> app.htm#rh2 …); letting those overwrite the parent
    turned every appendix into a chapter named after its last subsection.
    """
    labels = {}

    def _walk_toc(toc_items):
        for item in toc_items:
            if isinstance(item, tuple):
                section, children = item
                # Section itself
                href = section.href.split("#")[0] if section.href else ""
                if href and section.title:
                    labels.setdefault(href, section.title)
                _walk_toc(children)
            else:
                href = item.href.split("#")[0] if item.href else ""
                if href and item.title:
                    labels.setdefault(href, item.title)

    _walk_toc(book.toc)
    return labels


def _classify_item(item_id: str, ncx_label: Optional[str], content: bytes) -> str:
    """Classify a spine item based on its ID, NCX label, and content."""

    # Author's notes first: publishers sometimes give "A Note on Chronology"
    # or the "Meanwhile, back on the Wall…" afterword an ordinary chapter
    # ID (c46), so the label has to be consulted before the ID patterns.
    if ncx_label:
        classification = _match_label_keyword(
            ncx_label.strip().lower(), AUTHOR_NOTE_KEYWORDS
        )
        if classification:
            return classification

    # Check spine ID against known patterns, ignoring a multi-book
    # publisher prefix ("b02-app" -> "app").
    bare_id = SPINE_ID_PREFIX.sub("", item_id)
    for pattern, classification in SPINE_ID_PATTERNS:
        if pattern.match(bare_id):
            return classification

    # Check NCX label against front-matter keywords
    if ncx_label:
        label_lower = ncx_label.strip().lower()
        for keywords in (FRONT_MATTER_KEYWORDS, BACK_MATTER_KEYWORDS):
            classification = _match_label_keyword(label_lower, keywords)
            if classification:
                return classification

        # Check for part dividers
        if re.match(r"^part\s+", label_lower, re.I):
            return "part_divider"

        # Check for chapter labels
        if re.match(r"^(chapter|ch\.?)\s*\d+", label_lower, re.I):
            return "chapter"

    # Check content: if it's mostly images with little text, it's likely a divider
    text_content = _extract_text_from_html(content)
    if len(text_content.strip()) < 20:
        return "image_only"

    # If the text content is very short, it's likely a half-title page,
    # series page, or similar front matter — not a real chapter.
    # Real chapters have substantial prose; half-titles just have the
    # book title, series name, and/or author.
    if len(text_content.strip()) < 200:
        return "half_title"

    # Default: treat as a chapter (better to include than skip)
    return "chapter"


def _normalize_label(label: str) -> str:
    """Lowercase a label and strip punctuation for keyword matching."""
    return " ".join(re.findall(r"[a-z0-9']+", label.lower()))


def _match_label_keyword(label: str, keywords) -> Optional[str]:
    """Match a label against (keyword, classification, allow_suffix) rules.

    A keyword matches only when it accounts for the whole label: either the
    normalized label equals the keyword, any extra trailing words are generic
    filler ("Copyright Page"), or the rule allows an arbitrary suffix
    ("Also by Jane Doe"). A keyword merely appearing inside a longer title
    ("Contents of the Vault", "Notes from Underground") is not a match —
    those are real chapters.
    """
    normalized = _normalize_label(label)
    if not normalized:
        return None
    for keyword, classification, allow_suffix in keywords:
        if normalized == keyword:
            return classification
        if normalized.startswith(keyword + " "):
            remainder = normalized[len(keyword):].split()
            if allow_suffix or all(w in LABEL_FILLER_WORDS for w in remainder):
                return classification
    return None


def _extract_text_from_html(content: bytes) -> str:
    """Quick text extraction from HTML bytes."""
    try:
        tree = etree.fromstring(content)
        return etree.tostring(tree, method="text", encoding="unicode")
    except Exception:
        try:
            # Try with HTML parser for malformed content
            parser = etree.HTMLParser()
            tree = etree.fromstring(content, parser)
            return etree.tostring(tree, method="text", encoding="unicode")
        except Exception:
            return ""
