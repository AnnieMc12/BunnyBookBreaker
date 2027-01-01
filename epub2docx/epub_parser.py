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

from epub2docx import styles
from epub2docx.constants import (
    FRONT_MATTER_KEYWORDS,
    BACK_MATTER_KEYWORDS,
    AUTHOR_NOTE_KEYWORDS,
    LABEL_FILLER_WORDS,
    SPINE_ID_PATTERNS,
    SPINE_ID_PREFIX,
    CHAPTER_HEADING_PATTERN,
    CHAPTER_ID_PATTERN,
    PART_HEADING_PATTERN,
)

# Classifications that mark where the book proper begins. Unlabelled
# chapter-classified items before the first of these (or before the first
# item the publisher marked as a chapter) are front matter — a jacket blurb,
# a cast list, a map caption — not "Chapter 1".
BODY_ANCHOR_CLASSIFICATIONS = {
    "prologue", "part_divider", "introduction", "foreword", "preface",
}


# A "Part One" page with more on it than this has a chapter on it too.
PART_PAGE_MAX_WORDS = 150

# A page that is skipped for what it's called has to be about the size that
# sort of page is. Longer than this, in words, and the name is wrong. Part
# dividers are the converter's to judge: in a book made of Parts, the Part's
# own page is where its text starts.
MOST_WORDS = {
    "cover": 150, "title_page": 150,
    "toc": 3000, "copyright": 3000, "praise": 3000, "also_by": 3000,
}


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
    try:
        book = epub.read_epub(epub_path)
    except Exception:
        # Older versions of ebooklib give up on the whole book when its
        # table of contents is empty or broken. The chapters are still there.
        book = epub.read_epub(epub_path, {"ignore_ncx": True})
        book.toc = book.toc or []

    # Extract metadata
    title = _get_metadata(book, "title") or "Unknown Title"
    author = _get_metadata(book, "creator") or ""

    # Build NCX label lookup: href -> label
    ncx_labels, second_labels = _build_ncx_labels(book)

    # Build image lookup: href -> bytes
    images = {}
    for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
        images[item.get_name()] = item.get_content()

    sheets = {}
    for item in book.get_items_of_type(ebooklib.ITEM_STYLE):
        css = item.get_content()
        if isinstance(css, bytes):
            css = css.decode("utf-8", "replace")
        sheets[styles.sheet_name(item.get_name())] = styles.parse_css(css)

    # Classify spine items. Chapter numbering is owned entirely by the
    # converter (it can split one spine item into many chapters).
    spine_items = []

    for item_id, linear in book.spine:
        item = book.get_item_with_id(item_id)
        if item is None:
            continue

        href = item.get_name()
        ncx_label = ncx_labels.get(href)
        content = _clean_page(item, sheets)

        classification = _classify_item(item_id, ncx_label, content, title)
        words = len(_extract_text_from_html(content).split())
        if classification == "part_divider" and words > PART_PAGE_MAX_WORDS \
                and second_labels.get(href):
            # "Part One" and its first chapter share a file. The chapter is
            # what the file holds.
            ncx_label = second_labels[href]
            classification = _classify_item(item_id, ncx_label, content, title)
        if words > MOST_WORDS.get(classification, words):
            # Called a title page, but there's a book in it
            if classification in ("cover", "title_page", "toc"):
                ncx_label = None
            classification = "chapter"

        spine_items.append(SpineItem(
            item_id=item_id,
            href=href,
            ncx_label=ncx_label,
            classification=classification,
            content_bytes=content,
        ))

    _reclassify_leading_matter(spine_items)

    return ParsedEpub(
        title=title,
        author=author,
        spine_items=spine_items,
        images=images,
    )


def _clean_page(item, sheets=None) -> bytes:
    """A spine item's markup, as the publisher wrote it.

    ebooklib's own get_content() re-indents the page. Where a paragraph
    holds nothing but styled pieces (<span>T</span><span>he</span>) that puts
    white space between them and "The" comes out "T he". So the raw file is
    parsed here instead and written back without any indenting.

    Comments and processing instructions go too: they are notes between
    typesetters, and their text used to surface in the middle of a sentence.

    Only the body is kept, so anything the stylesheet makes italic or bold is
    marked on the elements themselves before the page's head is let go.
    """
    raw = getattr(item, "content", None)
    if not isinstance(raw, (bytes, str)) or not raw:
        return item.get_content()
    if isinstance(raw, bytes):
        raw = _decode_page(raw)
    # An encoding declaration is meaningless (and an error) in decoded text
    raw = re.sub(r"^\s*<\?xml[^>]*\?>", "", raw.lstrip("\ufeff"), count=1)
    # The HTML parser reads <a id="x"/> as an anchor that is never closed,
    # and <title/> as a title that swallows the page.
    raw = re.sub(
        r"<(a|span|p|div|i|b|em|strong|title|script|style)((?:\s[^<>]*)?)/>",
        r"<\1\2></\1>", raw, flags=re.I)
    try:
        tree = etree.fromstring(raw, etree.HTMLParser())
        body = tree.find(".//body") if tree is not None else None
    except Exception:
        body = None
    if body is None:
        return item.get_content()

    for node in list(body.iter(etree.Comment, etree.ProcessingInstruction)):
        _remove_keeping_tail(node)

    styles.mark_styles(body, styles.page_rules(raw, sheets or {}))

    # Rebuild a bare page. Attributes on <body> were never kept before and
    # are layout, not content.
    page = etree.Element("html")
    new_body = etree.SubElement(page, "body")
    new_body.text = body.text
    if body.get(styles.MARK):
        new_body.set(styles.MARK, body.get(styles.MARK))
    for child in list(body):
        new_body.append(child)
    markup = etree.tostring(page, encoding="unicode")
    return markup.replace(
        "<html>",
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops">', 1,
    ).encode("utf-8")


def _decode_page(raw: bytes) -> str:
    """Decode a page: UTF-8, then whatever it claims to be, then cp1252."""
    declared = re.search(rb"(?:encoding|charset)=[\"']?([\w-]+)", raw[:1024])
    encodings = ["utf-8-sig"]
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encodings.insert(0, "utf-16")
    if declared:
        encodings.append(declared.group(1).decode("ascii"))
    encodings.append("cp1252")
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _remove_keeping_tail(node):
    """Take a node out of the tree but leave the text that follows it."""
    parent = node.getparent()
    if parent is None:
        return
    prev = node.getprevious()
    if prev is not None:
        prev.tail = (prev.tail or "") + (node.tail or "")
    else:
        parent.text = (parent.text or "") + (node.tail or "")
    parent.remove(node)


def _get_metadata(book, key: str) -> Optional[str]:
    """Extract a Dublin Core metadata value."""
    vals = book.get_metadata("DC", key)
    if vals:
        return vals[0][0]
    return None


def _build_ncx_labels(book) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Map each href to its NCX/TOC label, and to the next label after that.

    The first TOC entry that points at a file wins. Nested entries usually
    point at anchors inside the same file ("Appendix" -> app.htm, then
    "House Stark" -> app.htm#rh2 …); letting those overwrite the parent
    turned every appendix into a chapter named after its last subsection.
    """
    labels: Dict[str, str] = {}
    second: Dict[str, str] = {}

    def add(href, title):
        href = href.split("#")[0] if href else ""
        if href and title:
            if href in labels:
                second.setdefault(href, title)
            else:
                labels[href] = title

    def _walk_toc(toc_items):
        for item in toc_items:
            if isinstance(item, tuple):
                section, children = item
                add(section.href, section.title)
                _walk_toc(children)
            else:
                add(item.href, item.title)

    # Depending on its version, ebooklib hands back an empty or one-line
    # table of contents bare instead of in a list.
    toc = book.toc
    if not isinstance(toc, (list, tuple)):
        toc = [toc] if toc else []
    elif isinstance(toc, tuple) and len(toc) == 2 and isinstance(toc[1], (list, tuple)):
        toc = [toc]
    _walk_toc(toc)
    return labels, second


def _classify_item(item_id: str, ncx_label: Optional[str], content: bytes,
                   book_title: str = "") -> str:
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
        if PART_HEADING_PATTERN.match(label_lower):
            return "part_divider"

        # Check for chapter labels
        if re.match(r"^(chapter|ch\.?)\s*\d+", label_lower, re.I):
            return "chapter"

    # No usable label: the page's own heading may say what it is
    # ("DRAMATIS PERSONAE", "ACKNOWLEDGMENTS", "PROLOGUE").
    heading = leading_heading(content)
    if heading:
        heading_lower = heading.strip().lower()
        for keywords in (AUTHOR_NOTE_KEYWORDS, FRONT_MATTER_KEYWORDS, BACK_MATTER_KEYWORDS):
            classification = _match_label_keyword(heading_lower, keywords)
            if classification:
                return classification
        if re.match(r"^part\s+\S+$", heading_lower) \
                and PART_HEADING_PATTERN.match(heading_lower):
            return "part_divider"

    # Check content: if it's mostly images with little text, it's likely a divider
    text_content = _extract_text_from_html(content)
    if len(text_content.strip()) < 20:
        return "image_only"

    # If the text content is very short, it's likely a half-title page,
    # series page, or similar front matter — not a real chapter.
    # Real chapters have substantial prose; half-titles just have the
    # book title, series name, and/or author.
    if len(text_content.strip()) < 200:
        if _is_tiny_chapter(text_content, ncx_label, book_title):
            return "chapter"
        return "half_title"

    # Default: treat as a chapter (better to include than skip)
    return "chapter"


def _is_tiny_chapter(text: str, label: Optional[str], book_title: str) -> bool:
    """Tell a one-line chapter ("My mother is a fish.") from a title page.

    The chapter is listed in the table of contents under a name that isn't
    the book's, and says something: a sentence, past its own heading.
    """
    label = _normalize_label(label or "")
    if not label or label in _normalize_label(book_title):
        return False
    rest = " ".join(text.split())
    words = _normalize_label(rest)
    if words.startswith(label):
        rest = rest[len(label):]
    return (len(rest.split()) >= 3
            and bool(re.search(r"[.!?\u2026][\"'\u2019\u201d)]*$", rest))
            and not re.search(r"\bby\s+[A-Z]", rest))


def is_chapter_item(item: SpineItem, heading: Optional[str]) -> bool:
    """Is this chapter-classified item marked as a chapter by the publisher?

    A label in the table of contents, a chapter-shaped spine ID (c01) or a
    chapter-shaped heading at the top of the body ("ONE", "Chapter 12",
    "Twelve: The Crater") all count. A body with none of those is just
    text — a Part's contents, or the tail of a file Calibre cut for size.
    """
    if item.ncx_label and item.ncx_label.strip():
        return True
    if CHAPTER_ID_PATTERN.match(SPINE_ID_PREFIX.sub("", item.item_id)):
        return True
    return bool(heading and CHAPTER_HEADING_PATTERN.match(heading.strip()))


def _reclassify_leading_matter(spine_items: List[SpineItem]) -> None:
    """Unlabelled 'chapters' before the book proper begins are front matter.

    The default classification is "chapter" (better to keep text than lose
    it), which turns a jacket blurb or an unlabelled cast list at the front
    of the book into "Chapter 1". Anything chapter-classified that sits
    before the first prologue, Part divider, or publisher-marked chapter is
    reclassified as front matter instead. A book with no such anchor at all
    (a single-file dump) is left alone.
    """
    anchor = None
    for i, item in enumerate(spine_items):
        if item.classification in BODY_ANCHOR_CLASSIFICATIONS:
            anchor = i
            break
        if item.classification == "chapter" and is_chapter_item(
            item, leading_heading(item.content_bytes)
        ):
            anchor = i
            break
    if anchor is None:
        return
    for item in spine_items[:anchor]:
        if item.classification == "chapter":
            item.classification = "front_matter"


def element_text(elem) -> str:
    """All text in an element, whitespace collapsed, with a <br> counting
    as a space ("DRAMATIS<br/>PERSONAE" is two words, not one)."""
    parts = []

    def walk(e):
        if e.text:
            parts.append(e.text)
        for child in e:
            tag = child.tag if isinstance(child.tag, str) else ""
            if tag.split("}")[-1].lower() == "br":
                parts.append(" ")
            else:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(elem)
    return " ".join("".join(parts).split())


def leading_heading(content: bytes) -> Optional[str]:
    """Text of the first <h1>-<h3> in a spine item, whitespace collapsed."""
    tree = _parse_leniently(content)
    if tree is None:
        return None
    for elem in tree.iter():
        tag = elem.tag if isinstance(elem.tag, str) else ""
        tag = tag.split("}")[-1].lower()
        if tag in ("h1", "h2", "h3"):
            text = element_text(elem)
            if text:
                return text
    return None


def _parse_leniently(content: bytes):
    try:
        return etree.fromstring(content)
    except Exception:
        try:
            return etree.fromstring(content, etree.HTMLParser(encoding="utf-8"))
        except Exception:
            return None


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
