"""Known CSS class mappings, front-matter keywords, and classification patterns."""

import re

# CSS class -> semantic role mapping
# These are seeded from Shatterpoint and common publisher patterns.
# Unknown classes fall back to "body_text" and get logged.
CSS_CLASS_ROLES = {
    # Body text
    "tx": "body_text",
    "text": "body_text",
    "body": "body_text",
    "p": "body_text",
    "para": "body_text",
    # Opening paragraph (no indent, sometimes drop cap)
    "cotx": "opening_text",
    "first": "opening_text",
    "initial": "opening_text",
    # Scene breaks
    "ls": "scene_break",
    "space-break": "scene_break",
    "sb": "scene_break",
    "asterism": "scene_break",
    "ornamental-break": "scene_break",
    "section-break": "scene_break",
    # Chapter number (usually an image)
    "cn": "chapter_number",
    "chapter-number": "chapter_number",
    "chap-num": "chapter_number",
    # Headings
    "h": "heading",
    "fmh": "heading",
    "fmh1": "heading",
    "ct": "heading",
    "chapter-title": "heading",
    "chap-head": "heading",
    # Author / subheading
    "fmah": "author_heading",
    # Block quotes / extracts
    "ext": "block_quote",
    "extract": "block_quote",
    "blockquote": "block_quote",
    "bq": "block_quote",
    "quote": "block_quote",
    # Dedication
    "ded": "dedication",
    "dedication": "dedication",
    # Epigraph
    "epi": "epigraph",
    "epigraph": "epigraph",
    # Calibre / rendering noise (ignore styling, treat content as body)
    "calibre1": "ignore_wrapper",
    "calibre2": "ignore_wrapper",
    "calibre3": "ignore_wrapper",
    "calibre4": "ignore_wrapper",
    "calibre5": "ignore_wrapper",
    "calibre6": "ignore_wrapper",
    "calibre7": "ignore_wrapper",
    "cover": "ignore_wrapper",
    "cover1": "ignore_wrapper",
}

# Front-matter keywords for spine item classification (case-insensitive).
# Ordered lists of (keyword, classification, allow_suffix) — ordered so
# matching is deterministic (sets would make ties depend on hash order),
# longest first so the most specific keyword wins. A keyword matches only
# when the whole normalized label is the keyword (plus generic filler like
# "page"), except allow_suffix entries which match as a label prefix
# ("Also by Jane Doe"). Substring matching is forbidden here: it eats real
# chapters ("Contents of the Vault", "A Deadly Preface").
FRONT_MATTER_KEYWORDS = [
    ("table of contents", "toc", False),
    ("about the author", "about_the_author", True),
    ("acknowledgements", "acknowledgments", False),
    ("acknowledgments", "acknowledgments", False),
    ("introduction", "introduction", False),
    ("title page", "title_page", False),
    ("dedication", "dedication", False),
    ("copyright", "copyright", False),
    ("epigraph", "epigraph", False),
    ("prologue", "prologue", False),
    ("foreword", "foreword", False),
    ("contents", "toc", False),
    ("preface", "preface", False),
    ("also by", "also_by", True),
    ("intro", "introduction", False),
    ("toc", "toc", False),
]

# Back-matter keywords, same shape; all map to the back_matter classification
BACK_MATTER_KEYWORDS = [
    ("about the author", "back_matter", True),
    ("bibliography", "back_matter", False),
    ("appendix", "back_matter", False),
    ("afterword", "back_matter", False),
    ("epilogue", "back_matter", False),
    ("glossary", "back_matter", False),
    ("also by", "back_matter", True),
    ("index", "back_matter", False),
    ("notes", "back_matter", False),
]

# Label words that may trail an exact keyword match without changing it
# ("Copyright Page", "Contents Page")
LABEL_FILLER_WORDS = {"page", "pages"}

# Spine ID patterns for classification
SPINE_ID_PATTERNS = [
    (re.compile(r"^(tp|title[-_]?page)$", re.I), "title_page"),
    (re.compile(r"^(toc|contents)$", re.I), "toc"),
    (re.compile(r"^(ded|dedication)$", re.I), "dedication"),
    (re.compile(r"^(ep|epigraph)$", re.I), "epigraph"),
    (re.compile(r"^fm\d*$", re.I), "front_matter"),
    (re.compile(r"^bm\d*$", re.I), "back_matter"),
    (re.compile(r"^(ack|acknowledgment)$", re.I), "acknowledgments"),
    (re.compile(r"^(cop|copyright)$", re.I), "copyright"),
    # No "^p\d+$" -> part_divider rule here: some toolchains use p1, p2…
    # for ordinary content pages, and part_divider is skipped entirely.
    # Real part dividers are still caught by their "Part …" NCX label or
    # near-empty body in _classify_item.
    (re.compile(r"^(c|ch|chapter)[-_]?(\d+)$", re.I), "chapter"),
]

# Characters illegal in filenames on Windows
ILLEGAL_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*]')

# Max filename length (conservative for both platforms)
MAX_FILENAME_LENGTH = 200

# Generic chapter label pattern (indicates the real title might be elsewhere)
GENERIC_CHAPTER_PATTERN = re.compile(r"^(chapter|ch\.?)\s*\d+\s*$", re.I)

# Image alt-text values that are useless
USELESS_ALT_TEXT = {"image", "img", "cover", ""}
