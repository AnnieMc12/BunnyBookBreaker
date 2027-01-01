"""Detects and splits chapter boundaries within a single HTML body element.

Some EPUBs (especially older Calibre conversions) pack an entire book into
one or two HTML files with no structural chapter markers — no headings, no
page breaks, no CSS classes. This module detects internal chapter boundaries
using textual heuristics and splits the content so the rest of the pipeline
can process each chapter individually.

Detection strategies (checked in order):
0. Chapter numbers standing alone on a line ("7", "Seven", "VII",
   "Chapter 7"), counting upwards.
1. Heading tags (h1-h3) containing chapter-like text.
2. ALL-CAPS opening words — a common print convention where each chapter's
   first paragraph begins with two or more words in uppercase.
3. Horizontal rules used as chapter dividers.
"""

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple
from copy import deepcopy

from lxml import etree


# Minimum paragraph count to consider a spine item for splitting.
# Below this, it's probably just a normal chapter.
MIN_PARAGRAPHS_FOR_SPLIT = 80

# Minimum number of detected breaks to accept a splitting strategy.
# If we only find 1-2, it's more likely scene breaks than chapters.
MIN_CHAPTER_BREAKS = 3

# Minimum paragraphs per chapter — if a detected "chapter" is shorter
# than this, it's probably a false positive and should merge back.
MIN_PARAGRAPHS_PER_CHAPTER = 8


@dataclass
class SubChapter:
    """A chapter detected within a larger HTML body."""
    title: Optional[str]         # Detected title, if any
    elements: list               # The lxml elements belonging to this chapter
    paragraph_count: int         # Number of <p> elements in this chapter
    number: Optional[int] = None  # Printed chapter number, if there was one


def _tag(elem) -> str:
    """Get the local tag name, stripping any namespace."""
    t = elem.tag if isinstance(elem.tag, str) else ""
    return t.split("}")[-1] if "}" in t else t


def _get_text(elem) -> str:
    """Get all text content from an element."""
    return etree.tostring(
        elem, method="text", encoding="unicode", with_tail=False).strip()


def _get_block_elements(body) -> list:
    """Get direct and nested block-level elements (p, h1-h6, hr) in order.

    Returns a list of (element, index_in_parent) tuples preserving
    document order. We walk the body's descendants, collecting only
    the block-level elements that the walker cares about.
    """
    blocks = []
    for elem in body.iter():
        tag = _tag(elem)
        if tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "hr"):
            blocks.append(elem)
    return blocks


_UNITS = ("one two three four five six seven eight nine ten eleven twelve "
          "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60}
_ROMAN = re.compile(r"^(?=[ivxl])(xl|l?x{0,3})(ix|iv|v?i{0,3})$", re.I)
_CHAPTER_LINE = re.compile(
    r"^(?:chapter\s+)([\w-]+(?:\s(?:one|two|three|four|five|six|seven|eight|nine))?)"
    r"\s*[.:\u2014\u2013-]?\s*(.{0,80})$", re.I | re.S)

# A number can go missing to a bad scan; a leap this big is something else.
MAX_NUMBER_GAP = 4


def _to_number(word: str) -> Optional[int]:
    """Read "7", "seven", "twenty-one" or "XXI" as a chapter number."""
    word = " ".join(word.lower().replace("-", " ").split())
    if word.isdigit():
        n = int(word)
        return n if 0 < n <= 200 else None
    if word in _UNITS:
        return _UNITS.index(word) + 1
    tens, _, unit = word.partition(" ")
    if tens in _TENS and (not unit or unit in _UNITS[:9]):
        return _TENS[tens] + (_UNITS.index(unit) + 1 if unit else 0)
    if _ROMAN.match(word):
        values = {"i": 1, "v": 5, "x": 10, "l": 50}
        total = 0
        for a, b in zip(word, word[1:] + " "):
            total += -values[a] if values.get(b, 0) > values[a] else values[a]
        return total
    return None


def parse_chapter_marker(text: str) -> Tuple[Optional[int], Optional[str]]:
    """Read a line that is only a chapter marker as (number, title)."""
    text = " ".join(text.split())
    if not text or len(text) > 100:
        return None, None
    alone = _to_number(text.strip(" .:-\u2014\u2013*"))
    if alone:
        return alone, None
    m = _CHAPTER_LINE.match(text)
    if m:
        number = _to_number(m.group(1))
        if number:
            return number, m.group(2).strip() or None
    return None, None


def _detect_numbered_breaks(blocks: list) -> List[int]:
    """Find chapter numbers that stand alone and count upwards.

    One stray "4." proves nothing, so only the longest run of rising numbers
    counts, with a chapter's worth of paragraphs between each. That also
    rules out a contents page, whose numbers sit on top of each other.
    """
    marks = []
    for i, elem in enumerate(blocks):
        if _tag(elem) == "hr":
            continue
        number, _ = parse_chapter_marker(_get_text(elem))
        if number:
            marks.append((i, number))

    length = [1] * len(marks)
    before = [-1] * len(marks)
    for i, (at, number) in enumerate(marks):
        for j in range(i):
            step = number - marks[j][1]
            if (0 < step <= MAX_NUMBER_GAP
                    and at - marks[j][0] >= MIN_PARAGRAPHS_PER_CHAPTER
                    and length[j] + 1 > length[i]):
                length[i], before[i] = length[j] + 1, j
    if not marks:
        return []
    i = max(range(len(marks)), key=lambda k: length[k])
    chain = []
    while i != -1:
        chain.append(marks[i][0])
        i = before[i]
    return chain[::-1]


def opens_in_capitals(text: str) -> bool:
    """Does a paragraph open the way a printed chapter does: "JAINA PAID
    ATTENTION to her uncle"?

    One capitalised word is no evidence. It's a droid (HC-100), a ship (TIE
    fighters) or a noise (CLICK!!), and books are full of those.
    """
    if len(text) <= 30:
        return False
    capitals, longest = 0, 0
    for word in text.split()[:12]:
        letters = [c for c in word if c.isalpha()]
        if not letters or not all(c.isupper() for c in letters):
            break
        capitals, longest = capitals + 1, max(longest, len(letters))
        if word[-1] in ".!?":
            break       # a shout, not an opening
    return capitals >= 2 and longest >= 2


def _detect_allcaps_breaks(blocks: list) -> List[int]:
    """Detect chapter breaks using the ALL-CAPS first-words convention.

    Many print books (and their EPUB conversions) capitalize the first
    2-3 words of each chapter's opening paragraph. This is distinct from
    scene-break conventions and is usually consistent throughout a book.
    """
    candidates = []
    for i, elem in enumerate(blocks):
        if _tag(elem) != "p":
            continue
        text = _get_text(elem)
        if opens_in_capitals(text):
            candidates.append(i)

    return candidates


def _detect_heading_breaks(blocks: list) -> List[int]:
    """Detect chapter breaks using heading tags (h1-h3)."""
    chapter_heading_re = re.compile(
        r'^(chapter|ch\.?)\s*\d+', re.IGNORECASE
    )
    candidates = []
    for i, elem in enumerate(blocks):
        tag = _tag(elem)
        if tag in ("h1", "h2", "h3"):
            text = _get_text(elem)
            if text and (chapter_heading_re.match(text) or len(text) < 60):
                candidates.append(i)
    return candidates


def _detect_hr_breaks(blocks: list) -> List[int]:
    """Detect chapter breaks using <hr> elements.

    Only considers this strategy if hr elements are relatively sparse
    (likely chapter dividers rather than scene breaks).
    """
    candidates = []
    for i, elem in enumerate(blocks):
        if _tag(elem) == "hr":
            # The chapter starts AFTER the hr, so find the next content element
            if i + 1 < len(blocks):
                candidates.append(i + 1)
    return candidates


def _validate_breaks(breaks: List[int], total_blocks: int) -> List[int]:
    """Filter out likely false positives.

    Removes breaks that would create chapters shorter than
    MIN_PARAGRAPHS_PER_CHAPTER, merging those small sections
    into the preceding chapter.
    """
    if not breaks:
        return breaks

    # Ensure the first break is included (chapter 1 start)
    validated = [breaks[0]]

    for i in range(1, len(breaks)):
        gap = breaks[i] - breaks[i - 1]
        if gap >= MIN_PARAGRAPHS_PER_CHAPTER:
            validated.append(breaks[i])
        # else: skip this break — too close to the previous one

    # Check the last chapter isn't too short
    if len(validated) > 1:
        last_gap = total_blocks - validated[-1]
        if last_gap < MIN_PARAGRAPHS_PER_CHAPTER:
            validated.pop()

    return validated


def should_split(body) -> bool:
    """Quick check: does this body element have enough content to warrant
    attempting a chapter split?

    Call this before the more expensive detect_chapters() to skip
    spine items that are obviously single chapters.
    """
    blocks = _get_block_elements(body)
    p_count = sum(1 for b in blocks if _tag(b) == "p")
    return p_count >= MIN_PARAGRAPHS_FOR_SPLIT


def detect_chapters(
    body, is_first_content: bool = True
) -> Optional[Tuple[List[int], str]]:
    """Detect chapter boundaries within a body element.

    Tries multiple detection strategies and returns the first one
    that produces a plausible result (>= MIN_CHAPTER_BREAKS chapters).

    Args:
        body: An lxml <body> element.
        is_first_content: If True, this is the first content spine item
            in the book. Content before the first detected chapter marker
            will be preserved as chapter 1. If False, pre-marker content
            is assumed to be an orphaned continuation from the previous
            spine item and will only be included if it matches the
            detection pattern.

    Returns:
        A (block indices where chapters start, strategy name) tuple,
        or None if no chapter structure was detected.
    """
    blocks = _get_block_elements(body)
    total = len(blocks)

    if total < MIN_PARAGRAPHS_FOR_SPLIT:
        return None

    # Strategy 0: numbers counting upwards. The strongest evidence there is.
    breaks = _detect_numbered_breaks(blocks)
    if len(breaks) >= MIN_CHAPTER_BREAKS:
        return _ensure_start(breaks, blocks, "numbered", is_first_content), "numbered"

    # Strategy 1: Heading tags
    breaks = _detect_heading_breaks(blocks)
    if len(breaks) >= MIN_CHAPTER_BREAKS:
        validated = _validate_breaks(breaks, total)
        if len(validated) >= MIN_CHAPTER_BREAKS:
            return _ensure_start(validated, blocks, "headings", is_first_content), "headings"

    # Strategy 2: ALL-CAPS openings
    breaks = _detect_allcaps_breaks(blocks)
    if len(breaks) >= MIN_CHAPTER_BREAKS:
        validated = _validate_breaks(breaks, total)
        if len(validated) >= MIN_CHAPTER_BREAKS:
            return _ensure_start(validated, blocks, "allcaps", is_first_content), "allcaps"

    # Strategy 3: Horizontal rules (only if sparse)
    breaks = _detect_hr_breaks(blocks)
    if MIN_CHAPTER_BREAKS <= len(breaks) <= 40:
        validated = _validate_breaks(breaks, total)
        if len(validated) >= MIN_CHAPTER_BREAKS:
            return _ensure_start(validated, blocks, "hr", is_first_content), "hr"

    return None


def _ensure_start(
    breaks: List[int],
    blocks: list,
    strategy: str,
    is_first_content: bool,
) -> List[int]:
    """If the first break isn't at the start, decide whether to prepend 0.

    Content before the first detected marker could be either:
    (a) A real chapter whose opening doesn't use the marker convention
        (e.g., chapter 1 in a book where chapters 2+ use ALL-CAPS).
    (b) Orphaned content from a chapter that started in a previous
        HTML file (the EPUB split mid-chapter across spine items).

    Decision logic:
    - If is_first_content is True and there's substantial pre-break
      content, it's almost certainly chapter 1. Include it.
    - If is_first_content is False, only include if the first block
      matches the detection pattern (confirming it's a real chapter
      start, not a continuation).
    """
    if not breaks or breaks[0] == 0:
        return breaks

    gap = breaks[0]  # Number of blocks before first detected break

    # When the printed numbers start at 1, whatever comes before isn't a
    # chapter. It goes in a file of its own.
    if strategy == "numbered" and parse_chapter_marker(
            _get_text(blocks[breaks[0]]))[0] == 1:
        return breaks

    if is_first_content and gap >= MIN_PARAGRAPHS_PER_CHAPTER:
        # This is the first content in the book and there's enough
        # material before the first marker to be a real chapter.
        return [0] + breaks

    if not is_first_content:
        # For subsequent spine items, only prepend if the opening
        # matches the detection pattern (it's a real chapter start,
        # not an orphaned tail from a mid-chapter HTML split).
        first_text = _get_text(blocks[0]) if blocks else ""
        first_matches = False

        if strategy == "allcaps":
            first_matches = opens_in_capitals(first_text)
        elif strategy == "headings":
            first_matches = (
                _tag(blocks[0]) in ("h1", "h2", "h3") if blocks else False
            )
        elif strategy == "numbered":
            first_matches = False   # a marker at 0 is already a break
        elif strategy == "hr":
            first_matches = _tag(blocks[0]) == "hr" if blocks else False

        if first_matches:
            return [0] + breaks

    return breaks


def _find_split_root(body):
    """Descend through sole-child wrapper containers to the split level.

    Many EPUBs wrap the whole body content in a single <div>; splitting
    the body's direct children would then put everything in one chapter.
    """
    node = body
    while True:
        children = [c for c in node if isinstance(c.tag, str)]
        if (
            len(children) == 1
            and _tag(children[0]) in ("div", "section", "article", "main")
            and not (node.text and node.text.strip())
        ):
            node = children[0]
        else:
            return node


def _extract_title(chapter_blocks: list) -> Optional[str]:
    """Try to extract a chapter title from its first block element."""
    if not chapter_blocks:
        return None
    first = chapter_blocks[0]
    first_text = _get_text(first)

    if _tag(first) in ("h1", "h2", "h3"):
        return first_text
    if first_text:
        # For ALL-CAPS openings, extract the caps portion as a hint
        caps_match = re.match(r'^([A-Z][A-Z\s]{2,}?)(?=[a-z])', first_text)
        if caps_match:
            return caps_match.group(1).strip().title()
    return None


def split_body(body, break_indices: List[int],
               numbered: bool = False) -> List[SubChapter]:
    """Split a body element into sub-chapters at the given break points.

    Preferred strategy: slice the split root's top-level children between
    break points, so wrappers, lists, images, and other non-block content
    around the detected blocks survive the split. That only works when
    every break falls on a boundary between top-level children; when a
    break lands mid-child (e.g. all content inside one element), fall
    back to copying the flat block list.

    Args:
        body: The original lxml <body> element.
        break_indices: Block-element indices where chapters start.
        numbered: The breaks are chapter-number lines. The number is read
            off and the line itself dropped, since it becomes the title.

    Returns:
        A list of SubChapter objects, each containing its own elements
        wrapped in a new <body> element.
    """
    blocks = _get_block_elements(body)
    split_root = _find_split_root(body)
    children = [c for c in split_root if isinstance(c.tag, str)]

    # Map every descendant of each top-level child back to that child
    ancestor_index = {}
    for ci, child in enumerate(children):
        for desc in child.iter():
            ancestor_index[id(desc)] = ci

    def anc(block_idx):
        return ancestor_index.get(id(blocks[block_idx]))

    # Structure-preserving slicing is only safe when every break starts a
    # new top-level child; otherwise adjacent chapters would share content.
    aligned = all(anc(b) is not None for b in break_indices) and all(
        anc(b) != anc(b - 1) for b in break_indices if b > 0
    )
    if not aligned:
        return _split_flat(body, blocks, break_indices, numbered)

    ns = body.nsmap.get(None, "http://www.w3.org/1999/xhtml")
    sub_chapters = []

    for ch_idx, start in enumerate(break_indices):
        is_last = ch_idx + 1 >= len(break_indices)
        end = len(blocks) if is_last else break_indices[ch_idx + 1]

        # Child range: from this chapter's first block's ancestor up to
        # (not including) the next chapter's. The first chapter reaches
        # back to child 0 and the last forward to the end, so leading and
        # trailing non-block content is kept.
        child_start = 0 if start == 0 else anc(start)
        child_end = len(children) if is_last else anc(break_indices[ch_idx + 1])

        new_body = etree.Element(f"{{{ns}}}body" if ns else "body")
        for child in children[child_start:child_end]:
            new_body.append(deepcopy(child))

        chapter_blocks = blocks[start:end]
        sub_chapters.append(_sub_chapter(chapter_blocks, new_body, numbered))

    return sub_chapters


def _sub_chapter(chapter_blocks: list, new_body, numbered: bool) -> SubChapter:
    """Label one chapter's worth of copied elements."""
    title, number = _extract_title(chapter_blocks), None
    if numbered and chapter_blocks:
        number, title = parse_chapter_marker(_get_text(chapter_blocks[0]))
        if number:
            marker = _get_block_elements(new_body)[0]
            marker.getparent().remove(marker)
    return SubChapter(
        title=title,
        elements=new_body,
        paragraph_count=sum(1 for b in chapter_blocks if _tag(b) == "p"),
        number=number,
    )


def _split_flat(body, blocks: list, break_indices: List[int],
                numbered: bool = False) -> List[SubChapter]:
    """Fallback split: copy the flat block list between break points."""
    ns = body.nsmap.get(None, "http://www.w3.org/1999/xhtml")
    sub_chapters = []

    for ch_idx, start in enumerate(break_indices):
        end = break_indices[ch_idx + 1] if ch_idx + 1 < len(break_indices) else len(blocks)
        chapter_blocks = blocks[start:end]

        new_body = etree.Element(f"{{{ns}}}body" if ns else "body")
        for elem in chapter_blocks:
            new_body.append(deepcopy(elem))

        sub_chapters.append(_sub_chapter(chapter_blocks, new_body, numbered))

    return sub_chapters


def extract_orphaned_content(body, break_indices: List[int]) -> Optional[SubChapter]:
    """Extract content before the first chapter break as orphaned content.

    When an EPUB splits mid-chapter across HTML files, the beginning of
    a later file contains the tail of a chapter that started in the
    previous file. This function extracts that orphaned tail so the
    converter can append it to the correct chapter.

    Args:
        body: The lxml <body> element.
        break_indices: The detected chapter break indices.

    Returns:
        A SubChapter containing the orphaned content, or None if the
        first break is at index 0 (no orphaned content).
    """
    if not break_indices or break_indices[0] == 0:
        return None

    blocks = _get_block_elements(body)
    orphaned_blocks = blocks[:break_indices[0]]

    if not orphaned_blocks:
        return None

    ns = body.nsmap.get(None, "http://www.w3.org/1999/xhtml")
    new_body = etree.Element(f"{{{ns}}}body" if ns else "body")
    p_count = 0

    for elem in orphaned_blocks:
        new_body.append(deepcopy(elem))
        if _tag(elem) == "p":
            p_count += 1

    if p_count == 0:
        return None

    return SubChapter(
        title=None,
        elements=new_body,
        paragraph_count=p_count,
    )
