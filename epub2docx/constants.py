"""Known CSS class mappings, front-matter keywords, and classification patterns."""

import re

# CSS class -> semantic role mapping
# Seeded from Shatterpoint, common publisher patterns, and the Bantam/Random
# House house style used by the A Song of Ice and Fire EPUBs (tx, cotx1, ct,
# corn, indent/nonindent, aph, bmh …). Unknown classes fall back to
# "body_text" and get logged.
CSS_CLASS_ROLES = {
    # Body text
    "tx": "body_text",
    "text": "body_text",
    "body": "body_text",
    "p": "body_text",
    "para": "body_text",
    "indent": "body_text",
    "hanging": "body_text",
    "hanging0": "body_text",
    "hanging1": "body_text",
    "center": "body_text",
    "center1": "body_text",
    "right": "body_text",
    "block": "body_text",
    "ausig": "body_text",
    # Appendix / genealogy entries (flush, hanging, bulleted lineage lines)
    "bl": "body_text",
    "bsl": "body_text",
    "asl": "body_text",
    "al": "body_text",
    "ul": "body_text",
    "apul": "body_text",
    "apbl": "body_text",
    "aph1": "body_text",
    "aph2": "body_text",
    "aph3": "body_text",
    "aph4": "body_text",
    "aph5": "body_text",
    "aph6": "body_text",
    "bl_hanging": "body_text",
    "bl_nonindent": "body_text",
    "bl_indent": "body_text",
    "bl_center": "body_text",
    # Opening paragraph (no indent, sometimes drop cap)
    "cotx": "opening_text",
    "cotx1": "opening_text",
    "first": "opening_text",
    "initial": "opening_text",
    "nonindent": "opening_text",
    "tx1": "opening_text",
    "bmtx1": "opening_text",
    "aptx1": "opening_text",
    # Scene breaks
    "ls": "scene_break",
    "space-break": "scene_break",
    "sb": "scene_break",
    "asterism": "scene_break",
    "ornamental-break": "scene_break",
    "section-break": "scene_break",
    # Chapter number / chapter ornament (usually an image)
    "cn": "chapter_number",
    "chapter-number": "chapter_number",
    "chap-num": "chapter_number",
    "corn": "chapter_number",
    "corn2": "chapter_number",
    "ill": "chapter_number",
    # Headings
    "h": "heading",
    "fmh": "heading",
    "fmh1": "heading",
    "ct": "heading",
    "chapter-title": "heading",
    "chap-head": "heading",
    "chapter": "heading",
    "chapter0": "heading",
    "chapter1": "heading",
    "subchapter": "heading",
    "abmh": "heading",
    "pt": "heading",
    "pn": "heading",
    "bmh": "heading",
    "bmsh": "heading",
    "aph": "heading",
    "apsh": "heading",
    "acmh": "heading",
    "rr": "heading",
    "bobst": "heading",
    # Author / subheading
    "fmah": "author_heading",
    # Block quotes / extracts
    "ext": "block_quote",
    "extract": "block_quote",
    "extract2": "block_quote",
    "extvc": "block_quote",
    "bl_extract": "block_quote",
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
    "dropcaps": "ignore_wrapper",
    "section": "ignore_wrapper",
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
    ("cast of characters", "cast_list", False),
    ("dramatis personae", "cast_list", False),
    ("list of characters", "cast_list", False),
    ("principal characters", "cast_list", False),
    ("about the author", "about_the_author", True),
    ("other books by", "also_by", True),
    ("acknowledgements", "acknowledgments", False),
    ("acknowledgments", "acknowledgments", False),
    ("introduction", "introduction", False),
    ("title page", "title_page", False),
    ("dedication", "dedication", False),
    ("praise for", "praise", True),
    ("copyright", "copyright", False),
    ("epigraph", "epigraph", False),
    ("prologue", "prologue", False),
    ("foreword", "foreword", False),
    ("contents", "toc", False),
    ("books by", "also_by", True),
    ("preface", "preface", False),
    ("also by", "also_by", True),
    ("praise", "praise", False),
    ("intro", "introduction", False),
    ("toc", "toc", False),
]

# Back-matter keywords, same shape. Most map to the generic back_matter
# classification; the epilogue gets its own so it is labelled as one.
BACK_MATTER_KEYWORDS = [
    ("about the author", "back_matter", True),
    ("bibliography", "back_matter", False),
    ("excerpt from", "back_matter", True),
    ("appendix", "back_matter", True),
    ("afterword", "back_matter", False),
    ("epilogue", "epilogue", False),
    ("glossary", "back_matter", False),
    ("excerpt", "back_matter", False),
    ("also by", "back_matter", True),
    ("index", "back_matter", False),
    ("notes", "back_matter", False),
]

# Author's notes that sit among the chapters ("A Note on Chronology", the
# "Meanwhile, back on the Wall…" afterword in A Feast for Crows). These are
# checked BEFORE the spine-ID patterns because publishers sometimes give such
# a note an ordinary chapter ID (c46); the label is the stronger signal. Kept
# deliberately narrow so a chapter that happens to be called "A Note Left on
# the Table" is not swallowed.
AUTHOR_NOTE_KEYWORDS = [
    ("a note on chronology", "author_note", False),
    ("a cavil on chronology", "author_note", False),
    ("note on chronology", "author_note", False),
    ("a note from the author", "author_note", True),
    ("note from the author", "author_note", True),
    ("a note to the reader", "author_note", True),
    ("note to the reader", "author_note", True),
    ("author's note", "author_note", True),
    ("authors note", "author_note", True),
    ("meanwhile back on the wall", "author_note", False),
]

# Label words that may trail an exact keyword match without changing it
# ("Copyright Page", "Contents Page")
LABEL_FILLER_WORDS = {"page", "pages"}

# Multi-book publisher prefixes on spine IDs ("b02-app", "b01-c01"): strip
# these before pattern matching so the patterns below see "app" / "c01".
SPINE_ID_PREFIX = re.compile(r"^b\d+[-_]", re.I)

# Spine ID patterns for classification
SPINE_ID_PATTERNS = [
    (re.compile(r"^(cvi|cover)$", re.I), "cover"),
    (re.compile(r"^(tp|title[-_]?page)$", re.I), "title_page"),
    (re.compile(r"^(toc|contents)$", re.I), "toc"),
    (re.compile(r"^(ded|dedication)$", re.I), "dedication"),
    (re.compile(r"^(ep|epigraph)$", re.I), "epigraph"),
    (re.compile(r"^(prl|prologue)$", re.I), "prologue"),
    (re.compile(r"^(epl|epilogue)$", re.I), "epilogue"),
    (re.compile(r"^fm\d*$", re.I), "front_matter"),
    (re.compile(r"^(bm|app|appendix)\d*$", re.I), "back_matter"),
    (re.compile(r"^(ack|acknowledgment|acknowledgments)$", re.I), "acknowledgments"),
    (re.compile(r"^(cop|copyright)$", re.I), "copyright"),
    (re.compile(r"^(ata|about[-_]?the[-_]?author)$", re.I), "about_the_author"),
    # "adc" = ad card (other books by this author); "qts" = praise quotes
    (re.compile(r"^(adc|qts|also[-_]?by|praise)$", re.I), "also_by"),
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
# A heading shaped like a chapter marker: "ONE", "Chapter 12", "XII",
# "Twelve: The Crater". Used to tell a real chapter from a page that merely
# opens with a heading ("Three Months Later"), which is a scene marker
# inside a Part, not a chapter of its own.
_NUMBER_WORDS = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
    r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)"
)
_NUMBER = r"(?:\d+|[ivxlc]+|" + _NUMBER_WORDS + r"(?:[-\s]" + _NUMBER_WORDS + r")?)"
_ORDINAL = (r"(?:" + _NUMBER + r"|first|second|third|fourth|fifth|sixth|"
            r"seventh|eighth|ninth|tenth|last)")
CHAPTER_HEADING_PATTERN = re.compile(
    r"^(?:chapter|ch\.?)\s*" + _NUMBER + r"\b|^" + _NUMBER + r"\s*(?:$|[:.\-–—|]\s*\S)",
    re.I,
)

# "Part One", "Part II: The Fall" — not "Part of the Problem".
PART_HEADING_PATTERN = re.compile(r"^part\s+(?:the\s+)?" + _ORDINAL + r"\b", re.I)

# A spine ID the publisher shaped like a chapter: c01, ch_7, chapter12.
CHAPTER_ID_PATTERN = re.compile(r"^(?:c|ch|chap|chapter)[-_]?\d+", re.I)

# A line that ends the way a sentence ends — displayed text set as a
# heading ("YOU MUST LEAVE HERE IMMEDIATELY."), not a title.
SENTENCE_END_PATTERN = re.compile(r"[.…][\'\"”’)]*\s*$")

# Longer than this and it is a paragraph wearing a heading's clothes.
MAX_TITLE_LENGTH = 80

USELESS_ALT_TEXT = {"image", "img", "cover", ""}

# Classes whose whole subtree is rendering scaffolding, not content. The
# Kindle-format converters leave a padding div in every text box whose
# literal text is "This should not be visible" — and it is not, in a
# reader, but a plain HTML walk picks it up as a paragraph.
DROPPED_CLASSES = {"kf8textboxpadding", "kindle-padding", "hide", "hidden"}

# Class-name patterns for roles no fixed list can keep up with. Publishers
# invent a new name for a sidebar in every book (textbox, textbox1,
# textboxGreen, sidebar-body …) but they all mean the same thing: this is
# set off from the running text.
CLASS_PATTERN_ROLES = (
    (re.compile(r"(^|[-_])fig(ure)?cap|caption", re.I), "caption"),
    (re.compile(r"textbox|sidebar|side-bar|pull-?quote", re.I), "block_quote"),
)
