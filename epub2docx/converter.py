"""Orchestrates EPUB to Markdown / DOCX conversion for single books and batch folders."""

import os
import re
import logging
from collections import Counter
from pathlib import Path
from typing import Callable, List, Optional

from lxml import etree

from epub2docx.epub_parser import (
    parse_epub, SpineItem, _extract_text_from_html, is_chapter_item,
    leading_heading, PART_PAGE_MAX_WORDS,
)
from epub2docx.sanitizers import sanitize_html
from epub2docx.html_walker import (
    walk_body, AddHeading, AddImage, StartParagraph, AddRun, ImagePolicy,
)
from epub2docx.image_extractor import (
    ImageLibrary, survey_images, lookup_image, write_manifest,
    HEADING_PLACEHOLDER, MANIFEST_NAME,
)
from epub2docx.docx_writer import write_docx, append_to_docx
from epub2docx.md_writer import write_markdown, append_to_markdown
from epub2docx.title_resolver import (
    resolve_title, read_image_text, looks_like_title,
)
from epub2docx.notes_writer import NotesWriter
from epub2docx.previous import set_aside, drop_duplicates, NOTES_NAME, PREVIOUS_FOLDER
from epub2docx.chapter_splitter import should_split, detect_chapters, split_body, extract_orphaned_content
from epub2docx.constants import (
    ILLEGAL_FILENAME_CHARS, MAX_FILENAME_LENGTH, CSS_CLASS_ROLES,
    GENERIC_CHAPTER_PATTERN, USELESS_ALT_TEXT,
)

logger = logging.getLogger(__name__)

# Output formats: markdown, Word, or one of each
OUTPUT_FORMATS = ("md", "docx", "both")

# Classifications that produce output files
OUTPUT_CLASSIFICATIONS = {
    "chapter", "dedication", "epigraph", "prologue", "epilogue",
    "introduction", "foreword", "preface", "front_matter", "back_matter",
    "acknowledgments", "author_note", "about_the_author", "cast_list",
}

# Classifications to skip (no output file)
SKIP_CLASSIFICATIONS = {
    "cover", "title_page", "toc", "image_only", "part_divider", "copyright",
    "table_of_contents", "contents", "half_title", "also_by", "praise",
}

# Human-readable labels for front-matter classifications
CLASSIFICATION_LABELS = {
    "dedication": "Dedication",
    "epigraph": "Epigraph",
    "prologue": "Prologue",
    "epilogue": "Epilogue",
    "introduction": "Introduction",
    "foreword": "Foreword",
    "preface": "Preface",
    "front_matter": "Front Matter",
    "back_matter": "Back Matter",
    "acknowledgments": "Acknowledgments",
    "author_note": "Author's Note",
    "about_the_author": "About the Author",
    "cast_list": "Dramatis Personae",
}

# Longest full path Windows accepts by default, with a little slack
WINDOWS_PATH_MAX = 255

# A front/back-matter spine item shorter than this is a section divider
# ("APPENDIX", "WESTEROS", the teaser page before an excerpt): nothing worth
# a file of its own, but its label names the items that follow it.
DIVIDER_MAX_WORDS = 60

# Skipping more of a book's words than this is worth a warning.
SKIPPED_SHARE_WARNING = 0.10

# Pages that are only a picture (maps, plates, timelines) have no chapter to
# go in, so their pictures are gathered into one file at the end. Smaller
# than this, in bytes, and it's an ornament or the publisher's logo.
PICTURE_MIN_BYTES = 12_000
PICTURES_TITLE = "Maps and Pictures"

# A book with at least this many chapter-classified spine items is already
# split one-chapter-per-file by the publisher. The in-file chapter
# heuristics (ALL-CAPS openings, headings, <hr>) exist for single-file
# Calibre dumps and only do damage on a well-structured EPUB.
PRECHAPTERED_MIN_ITEMS = 10

# A title that recurs at least this often marks a POV-structured book
# (Bran, Catelyn, Bran, …): recurring titles then get ordinals (Bran I, II).
POV_MIN_REPEATS = 3

# Calibre cuts oversized files into "chapter_split_000", "_split_001" …
# The tail of such a cut belongs to the file before it.
SPLIT_SUFFIX = re.compile(r"^(?P<stem>.+)_split_(?P<n>\d+)(?:\.[a-z0-9]+)?$", re.I)

# …unless every file in the book shares one stem ("index_split_000",
# "index_split_001", …), in which case the stem says nothing about which
# file belongs with which and each keeps its own identity.
SPLIT_STEM_MAX_ITEMS = 4

# A Part's subtitle comes off its own title page when the divider's label
# has none. Longer than this and the page is prose, not a title.
PART_SUBTITLE_MAX_WORDS = 8

_SMALL_WORDS = {
    "a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "nor",
    "of", "on", "or", "the", "to", "with",
}
_ROMAN_RE = re.compile(r"^X{0,3}(IX|IV|V?I{0,3})$")


def sanitize_filename(name: str) -> str:
    """Make a filename safe for both Linux and Windows."""
    name = name.replace(":", " -").replace("/", " - ")
    name = ILLEGAL_FILENAME_CHARS.sub("", name)
    name = " ".join(name.split())
    return name.strip(". ")[:MAX_FILENAME_LENGTH].rstrip(". ")


def smart_title_case(text: str) -> str:
    """Title-case a label that is (mostly) uppercase; leave mixed case alone.

    "THE KRAKEN'S DAUGHTER" -> "The Kraken's Daughter"; "CAT OF THE CANALS"
    -> "Cat of the Canals"; roman numerals ("APPENDIX IV") survive; a label
    the publisher already cased ("The Merchant's Man") is returned as is.
    """
    letters = [c for c in text if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) / len(letters) < 0.8:
        return text
    tokens = text.split()
    out = []
    for i, tok in enumerate(tokens):
        core = re.sub(r"[^A-Za-z]", "", tok)
        if core and _ROMAN_RE.match(core):
            out.append(tok.upper())
            continue
        low = tok.lower()
        starts_phrase = i == 0 or tokens[i - 1].endswith((":", "—", "-"))
        last = i == len(tokens) - 1
        if low in _SMALL_WORDS and not starts_phrase and not last:
            out.append(low)
        else:
            out.append(_capitalize_token(low))
    return " ".join(out)


def _capitalize_token(tok: str) -> str:
    chars = list(tok)
    cap_next = True
    for j, c in enumerate(chars):
        if cap_next and c.isalpha():
            chars[j] = c.upper()
            cap_next = False
        elif c in "-/.":
            cap_next = True
    return "".join(chars)


def to_roman(n: int) -> str:
    out = ""
    for value, numeral in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= value:
            out += numeral
            n -= value
    return out


def _tag(elem) -> str:
    t = elem.tag if isinstance(elem.tag, str) else ""
    return t.split("}")[-1] if "}" in t else t


def _has_role(elem, role: str) -> bool:
    for c in elem.attrib.get("class", "").split():
        if CSS_CLASS_ROLES.get(c) == role:
            return True
    return False


def _find_heading_text(body) -> Optional[str]:
    """First <h1>-<h3> or heading-classed paragraph with text, collapsed."""
    for elem in body.iter():
        if not isinstance(elem.tag, str):
            continue
        tag = _tag(elem)
        if tag in ("h1", "h2", "h3") or (tag == "p" and _has_role(elem, "heading")):
            text = _text_with_breaks(elem)
            if text:
                return text
    return None


def _text_with_breaks(elem) -> str:
    """Collapse an element's text, treating <br> as a space.

    itertext() emits nothing for a line break, so a two-line heading came
    out as "The Star Wars Librarypublished by Del Rey Books".
    """
    parts = []
    for node in elem.iter():
        if isinstance(node.tag, str) and _tag(node) == "br":
            parts.append(" ")
        else:
            if node.text:
                parts.append(node.text)
        if node is not elem and node.tail:
            parts.append(node.tail)
    return " ".join("".join(parts).split())


def _word_count(body) -> int:
    return len("".join(body.itertext()).split())


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _strip_leading_title(ops: list, candidates) -> list:
    """Drop an opening heading that merely repeats the file's title.

    Chapter files get their own H1, so a body that starts with <h1>BRAN</h1>
    (or a heading-classed "BRAN" paragraph) would show the name twice.
    """
    wanted = {_norm(c) for c in candidates if c}
    if not ops or not wanted:
        return ops
    first = ops[0]
    if isinstance(first, AddHeading):
        return ops[1:] if _norm(first.text) in wanted else ops
    if isinstance(first, StartParagraph) and first.style in ("heading", "author_heading"):
        end = 1
        while end < len(ops) and isinstance(ops[end], AddRun):
            end += 1
        text = "".join(op.text for op in ops[1:end])
        if _norm(text) in wanted:
            return ops[end:]
    return ops


# Below this, tesseract's own confidence says it is guessing. Above it,
# it is often still wrong on display type — which is why an OCR reading is
# only stamped into a heading when the caller explicitly asks for it.
OCR_HEADING_MIN_CONFIDENCE = 80.0


def _parse_html(content):
    """Parse spine-item bytes as XML, falling back to the HTML parser."""
    try:
        return etree.fromstring(content)
    except Exception:
        try:
            return etree.fromstring(content, etree.HTMLParser(encoding="utf-8"))
        except Exception:
            return None


def _find_body(tree):
    """The <body> of a parsed spine item, namespaced or not."""
    ns = {"x": "http://www.w3.org/1999/xhtml"}
    body = tree.find(".//x:body", ns)
    if body is None:
        body = tree.find(".//body")
    if body is None:
        return tree
    return body


def _starts_with_image(body) -> bool:
    """Does this page open with a picture rather than with words?

    A Part's title page is usually one piece of artwork, sometimes with
    the Part's name set beneath it.
    """
    for elem in body.iter():
        if not isinstance(elem.tag, str):
            continue
        tag = _tag(elem)
        if tag == "img":
            return True
        if tag in ("p", "h1", "h2", "h3", "h4", "div", "blockquote", "li",
                   "table") and "".join(elem.itertext()).strip():
            return False
    return False


def _split_stem(href: Optional[str]) -> Optional[str]:
    """The stem shared by the pieces of one file Calibre cut for size."""
    if not href:
        return None
    m = SPLIT_SUFFIX.match(os.path.basename(href))
    if m:
        return m.group("stem").casefold()
    return None


def _part_title(label: str):
    """Split a Part label into (number, display title, file label).

    "Part One - Intersection" -> ("Part One", "Part One: Intersection",
    "Part One - Intersection"). A Part with no subtitle is all three.
    """
    text = " ".join(label.replace("\u2014", "-").replace("\u2013", "-").split())
    m = re.match(r"^(part\s+[^\s:.\-]+)\s*(?:[:.\-]\s*|\s+)?(.*)$", text, re.I)
    if not m:
        base = smart_title_case(text)
        return base, base, base
    number = smart_title_case(m.group(1))
    subtitle = smart_title_case(m.group(2).strip(" -:."))
    if not subtitle:
        return number, number, number
    return number, f"{number}: {subtitle}", f"{number} - {subtitle}"


def _resolve_image_headings(ops, library, images, ocr_enabled, pending,
                            trust_ocr=False):
    """Give every picture-of-a-heading some words, or a placeholder.

    A section heading set as artwork carries its title nowhere in the
    text. Alt text supplies it when the publisher bothered to write any.
    Otherwise the picture has to be read, and OCR is not good enough to be
    believed on display lettering: it returns "THE ALSAWAN CONFLICTS" for
    THE ALSAKAN CONFLICTS and is 92% sure. A wrong heading is worse than a
    missing one, because nothing downstream can tell it is wrong.

    So by default the reading is recorded as a hint and the heading
    becomes a placeholder naming the extracted image — the section break
    survives, the gap is addressable, and a later pass that can actually
    look at the picture fills it in. Books whose heading images are plain
    type, where OCR does work, can opt in with trust_ocr.
    """
    out = []
    for op in ops:
        if not (isinstance(op, AddHeading) and not op.text and op.image_src):
            out.append(op)
            continue

        text, method = "", ""
        guess, confidence = "", 0.0
        alt = (op.image_alt or "").strip()
        if alt and alt.lower() not in USELESS_ALT_TEXT:
            text, method = alt, "alt text"
        elif ocr_enabled and trust_ocr:
            # Only worth the seconds per image when the caller intends to
            # believe the result; otherwise the picture goes straight to
            # the pass that can actually look at it.
            data = lookup_image(op.image_src, images)
            if data:
                read, confidence = read_image_text(data)
                guess = read or ""
                if guess and trust_ocr and confidence >= OCR_HEADING_MIN_CONFIDENCE:
                    text, method = guess, f"OCR ({confidence:.0f}%)"

        if text:
            out.append(AddHeading(text=text, level=op.level,
                                  image_src=op.image_src))
            pending["resolved"].append((text, method))
            continue

        relpath = library.register(
            op.image_src, role="heading",
            name_hint="HeadingImage_%03d" % (len(pending["unresolved"])
                                             + pending["offset"] + 1),
        )
        if not relpath:
            out.append(op)   # no bytes for it; drop the heading as before
            continue
        name = os.path.basename(relpath)
        placeholder = HEADING_PLACEHOLDER.format(name=name)
        entry = {"image": name, "placeholder": placeholder}
        if guess:
            entry["ocr_guess"] = guess
            entry["ocr_confidence"] = round(confidence, 1)
        pending["unresolved"].append(entry)
        out.append(AddHeading(text=placeholder, level=op.level,
                              image_src=op.image_src))
    return out


def _write_output(ops, md_title, subtitle, docx_title, out_base, output_format) -> List[str]:
    """Write one chapter in the requested format(s); return the filenames.

    Markdown gets the bare title as H1 ("Bran I") with the book and chapter
    number as an italic line under it; DOCX keeps its single heading
    ("Chapter 1: Bran I").
    """
    written = []
    if output_format in ("md", "both"):
        write_markdown(ops, md_title, out_base + ".md", subtitle=subtitle)
        written.append(os.path.basename(out_base) + ".md")
    if output_format in ("docx", "both"):
        write_docx(ops, docx_title, out_base + ".docx")
        written.append(os.path.basename(out_base) + ".docx")
    return written


def _append_output(ops, out_base, output_format):
    if output_format in ("md", "both"):
        append_to_markdown(ops, out_base + ".md")
    if output_format in ("docx", "both"):
        append_to_docx(ops, out_base + ".docx")


def _format_names(output_format: str) -> str:
    return {"md": ".md", "docx": ".docx", "both": ".md + .docx"}[output_format]


def convert_single_epub(
    epub_path: str,
    ocr_enabled: bool = True,
    dry_run: bool = False,
    output_format: str = "md",
    pov_ordinals: bool = True,
    extract_images: bool = True,
    image_folder: Optional[str] = None,
    trust_ocr_headings: bool = False,
    on_progress: Optional[Callable] = None,
    cancel_check: Optional[Callable] = None,
) -> bool:
    """Convert a single EPUB file into a folder of chapter files.

    Args:
        epub_path: Path to the .epub file.
        ocr_enabled: Whether to attempt OCR for image-based titles.
        dry_run: Report every decision (files, skips, detected splits)
            without writing anything.
        output_format: "md", "docx", or "both".
        pov_ordinals: In a book whose chapter titles recur (POV names),
            number them: Bran I, Bran II …
        extract_images: Keep the book's illustrations — write them into a
            folder beside the chapter files, named from their captions,
            and link them from the markdown. A novel has nothing to keep;
            an illustrated reference book is mostly this.
        image_folder: Name for that folder (default "<Book> images").
        trust_ocr_headings: Stamp tesseract's reading straight into a
            heading that exists only as artwork. Off by default: on
            stylised display type OCR returns confident nonsense, and a
            wrong heading is worse than a placeholder that says so.
        on_progress: Callback(message: str) for progress updates.
        cancel_check: Callable that returns True if conversion should be cancelled.

    Returns:
        True if the whole book converted; False if it was cancelled, or if
        any piece of it could not be read or written.
    """
    if output_format not in OUTPUT_FORMATS:
        raise ValueError(f"output_format must be one of {OUTPUT_FORMATS}")

    epub_path = str(Path(epub_path).resolve())

    def log(msg):
        logger.info(msg)
        if on_progress:
            on_progress(msg)

    def cancelled():
        return cancel_check and cancel_check()

    def stop_early() -> bool:
        """Record what got written, so the next run knows it is partial."""
        log("Cancelled.")
        if not dry_run:
            notes.add_issue("Cancelled partway: this book is incomplete.")
            notes.write(os.path.join(output_dir, NOTES_NAME))
        return False

    # Determine output folder
    epub_name = Path(epub_path).stem
    output_dir = str(Path(epub_path).parent / epub_name)

    if dry_run:
        log(f"[DRY RUN] Analyzing: {Path(epub_path).name} ({_format_names(output_format)})")
    else:
        log(f"Converting: {Path(epub_path).name} ({_format_names(output_format)})")

    try:
        parsed = parse_epub(epub_path)
    except Exception as e:
        log(f"ERROR: Failed to parse EPUB: {e}")
        return False

    # An earlier conversion of this book moves aside; it is never deleted
    # or written over.
    previous = None
    if not dry_run:
        os.makedirs(output_dir, exist_ok=True)
        previous = set_aside(output_dir)

    notes = NotesWriter(
        book_title=Path(epub_path).name,
        author=parsed.author,
    )
    # Book title for the subtitle line. Publisher metadata sometimes carries
    # a series tail ("A Dance with Dragons: A Song of Ice and Fire: Book
    # Five"); when the file is named after the plain title, prefer that.
    book_title = " ".join((parsed.title or epub_name).split())
    if ":" in book_title and book_title.casefold().startswith(epub_name.casefold()):
        book_title = epub_name

    # ── Images ───────────────────────────────────────────────────────
    # One census over the whole book decides which images are
    # illustrations and which are furniture; a bullet glyph can only be
    # recognised as one by noticing it is used forty-odd times.
    image_uses, decorative = ({}, set())
    library = None
    if extract_images and parsed.images:
        image_uses, decorative = survey_images(parsed.spine_items, parsed.images)
        folder = image_folder or f"{sanitize_filename(book_title)} images"
        library = ImageLibrary(parsed.images, folder, decorative,
                               output_dir=None if dry_run else output_dir)
        log(f"  {len(parsed.images)} image(s) in the book; "
            f"{len(decorative)} treated as page furniture")
    image_policy = ImagePolicy(
        enabled=library is not None,
        decorative=decorative,
        register=(lambda src, caption, label: library.register(
            src, caption=caption, label=label)) if library else None,
    )
    unresolved_headings: List[dict] = []

    def begin_item(label: str):
        """Start tracking the images and picture-headings of one output file."""
        image_policy.label = label or ""
        return (len(library.refs) if library else 0,
                {"resolved": [], "unresolved": [],
                 "offset": len(unresolved_headings)})

    def finish_item(mark, pending, filename):
        """Now that the file has a name, record which images came from it."""
        if library:
            library.assign_origin(mark, filename)
        for entry in pending["unresolved"]:
            entry["in"] = filename
            unresolved_headings.append(entry)

    def walk_with_images(element, label="", drop_banner=False):
        """Walk one item's body, then give its picture-headings words.

        ``drop_banner`` removes a leading level-1 heading that is only a
        picture, for a file whose title the NCX already supplied: that
        image is the chapter's title plate, and keeping it would put a
        placeholder immediately under the heading it duplicates.
        """
        mark, pending = begin_item(label)
        ops, unknown, unhandled = walk_body(element, images=image_policy)
        if drop_banner:
            for i, op in enumerate(ops):
                if isinstance(op, AddHeading) and op.level == 1 \
                        and op.image_src and not op.text:
                    ops = ops[:i] + ops[i + 1:]
                    break
        if library:
            ops = _resolve_image_headings(
                ops, library, parsed.images, ocr_enabled, pending,
                trust_ocr=trust_ocr_headings)
        return ops, unknown, unhandled, mark, pending

    # ── Pre-pass over the spine ──────────────────────────────────────
    # Word counts decide dividers and the filename zero-padding; chapter
    # titles decide whether this is a POV-structured book.
    words_by_id = {
        item.item_id: len(_extract_text_from_html(item.content_bytes).split())
        for item in parsed.spine_items
    }
    headings_by_id = {
        item.item_id: leading_heading(item.content_bytes)
        for item in parsed.spine_items
    }
    chapter_items = [it for it in parsed.spine_items if it.classification == "chapter"]
    marked_chapters = [
        it for it in chapter_items
        if is_chapter_item(it, headings_by_id.get(it.item_id))
    ]
    part_dividers = [it for it in parsed.spine_items
                     if it.classification == "part_divider"]

    # A book written in Parts rather than chapters: the publisher marked no
    # chapter anywhere — no labels, no c01 IDs, no "ONE" headings — but did
    # mark Parts. Each Part becomes one file and the unlabelled body files
    # inside it are appended to that file, which is how such a book reads:
    # stitched-together novellas, not numbered chapters.
    part_book = bool(part_dividers) and not marked_chapters
    if not part_book:
        # Otherwise a Part's page is skipped, which is only right if the
        # Part's name is all there is on it.
        for it in part_dividers:
            if words_by_id[it.item_id] > PART_PAGE_MAX_WORDS:
                it.classification = "chapter"
        chapter_items = [it for it in parsed.spine_items
                         if it.classification == "chapter"]
    prechaptered = part_book or len(chapter_items) >= PRECHAPTERED_MIN_ITEMS

    stem_counts = Counter(
        stem for stem in (_split_stem(it.href) for it in parsed.spine_items)
        if stem
    )

    if part_book:
        log(f"  Part-structured book ({len(part_dividers)} Parts, "
            f"no chapter markup): one file per Part")

    def _title_hint(item: SpineItem) -> Optional[str]:
        label = (item.ncx_label or "").strip()
        if label and not GENERIC_CHAPTER_PATTERN.match(label):
            return smart_title_case(label)
        return None

    title_totals = Counter(t for t in map(_title_hint, chapter_items) if t)
    pov_book = pov_ordinals and bool(title_totals) and max(title_totals.values()) >= POV_MIN_REPEATS
    title_seen: Counter = Counter()

    def _plans_output(it: SpineItem) -> bool:
        if part_book and it.classification == "part_divider":
            return True
        if part_book and it.classification == "chapter":
            return False   # folded into the Part it sits in
        return (
            it.classification not in SKIP_CLASSIFICATIONS
            and words_by_id[it.item_id] > 0
            and not (it.classification in ("back_matter", "front_matter")
                     and words_by_id[it.item_id] < DIVIDER_MAX_WORDS)
        )

    expected_outputs = sum(1 for it in parsed.spine_items if _plans_output(it))
    pad = max(2, len(str(max(expected_outputs - 1, 0))))

    if pov_book:
        recurring = ", ".join(f"{t} ×{n}" for t, n in title_totals.most_common(6))
        log(f"  POV-structured book ({recurring} …): numbering recurring titles")

    file_counter = 0
    chapter_counter = 0
    hard_failures = 0  # Parse/write errors — content may be missing
    part_counter = 0
    last_chapter_base = None  # Output path (no extension) of the last chapter
    last_output_base = None   # …of the last file written, whatever it was
    last_output_label = None
    current_part_base = None  # The Part file unlabelled bodies belong to
    seen_epilogue = False
    section_prefix = None  # Label of the last front/back-matter divider

    def next_filename(label: str) -> str:
        # Windows refuses paths over 260 characters, which a long title in a
        # deep folder reaches easily.
        prefix = f"{file_counter:0{pad}d} - "
        room = WINDOWS_PATH_MAX - len(output_dir) - len(prefix) - len("/.docx")
        return prefix + sanitize_filename(label)[:max(room, 30)].rstrip(". ")

    def chapter_names(chapter_num: int, raw_title: str):
        """Return (display_title, file_label, ordinal_title) for a chapter."""
        base = smart_title_case(raw_title.strip())
        # A label that leads with this chapter's own number ("11 Empire
        # Triumphant") would otherwise come out as "Chapter 11: 11. Empire
        # Triumphant".
        base = re.sub(r"^%d\s*[.:—-]?\s+" % chapter_num, "", base).strip() or base
        if base.lower().startswith("chapter"):
            return base, base, base
        title = base
        if pov_book and (" " not in base or title_totals[base] > 1):
            title_seen[base] += 1
            title = f"{base} {to_roman(title_seen[base])}"
        return f"Chapter {chapter_num}: {title}", f"Chapter {chapter_num} - {title}", title

    def _append_continuation(item, body, target_base, target_label, why) -> bool:
        """Append this item's text to an earlier file; True on success."""
        nonlocal hard_failures
        ops, _, _, mark, pending = walk_with_images(
            body, target_label or "", drop_banner=False)
        if not ops:
            return False
        paragraphs = sum(1 for op in ops if isinstance(op, StartParagraph))
        name = os.path.basename(target_base)
        if dry_run:
            log(f"  Would append {item.item_id} ({paragraphs} paragraphs) "
                f"to {name}: {why}")
            finish_item(mark, pending, name + ".md")
            return True
        try:
            _append_output(ops, target_base, output_format)
        except Exception as e:
            notes.add_issue(f"Failed to append {item.item_id} to {name}: {e}")
            log(f"  ERROR appending {item.item_id}: {e}")
            hard_failures += 1
            return False
        finish_item(mark, pending, name + ".md")
        log(f"  Appended {item.item_id} ({paragraphs} paragraphs) to {name}")
        notes.add_issue(f"{item.item_id}: appended to {name} — {why}.")
        return True

    def _part_subtitle_from(index: int) -> Optional[str]:
        """A Part's own title page supplies the subtitle its label lacks."""
        for nxt in parsed.spine_items[index + 1:index + 3]:
            if nxt.classification in ("chapter", "part_divider"):
                return None
            heading = headings_by_id.get(nxt.item_id)
            if heading and len(heading.split()) <= PART_SUBTITLE_MAX_WORDS \
                    and looks_like_title(heading):
                return heading
            if words_by_id.get(nxt.item_id, 0) > PART_SUBTITLE_MAX_WORDS * 3:
                return None
        return None

    for index, item in enumerate(parsed.spine_items):
        if cancelled():
            return stop_early()

        classification = item.classification

        # ── A Part divider opens a file of its own ───────────────────
        if part_book and classification == "part_divider":
            label = (item.ncx_label or "").strip() or \
                headings_by_id.get(item.item_id) or f"Part {part_counter + 1}"
            number, display, file_label = _part_title(label)
            if display == number:
                subtitle = _part_subtitle_from(index)
                if subtitle:
                    number, display, file_label = _part_title(
                        f"{number} - {subtitle}")
            tree = _parse_html(item.content_bytes)
            ops = []
            if tree is not None:
                body = _find_body(tree)
                sanitize_html(body)
                ops, _, _, mark, pending = walk_with_images(body, display)
                # The divider page usually says "PART ONE" in its own
                # markup; the file is already called that.
                ops = _strip_leading_title(
                    ops, (label, number, display, file_label))
            else:
                mark, pending = begin_item(display)

            part_counter += 1
            out_base = os.path.join(output_dir, next_filename(file_label))
            filename = os.path.basename(out_base) + _format_names(output_format)
            finish_item(mark, pending, os.path.basename(out_base) + ".md")
            log(f"  Part divider {item.item_id}: '{display}'")
            notes.add_issue(
                f"{item.item_id} (part_divider): '{label}' — this Part is one "
                f"file; the unlabelled body files inside it are appended to it."
            )
            if dry_run:
                log(f"  Would create: {filename}")
                notes.add_file(filename)
            else:
                try:
                    for name in _write_output(
                            ops, display, f"{book_title} — {number}", display,
                            out_base, output_format):
                        notes.add_file(name)
                    log(f"  Created: {filename}")
                except Exception as e:
                    notes.add_issue(f"Failed to write {filename}: {e}")
                    log(f"  ERROR writing {filename}: {e}")
                    hard_failures += 1
                    continue
            file_counter += 1
            current_part_base = out_base
            last_output_base = out_base
            last_output_label = display
            last_chapter_base = out_base
            continue

        # Skip non-content items
        if classification in SKIP_CLASSIFICATIONS:
            notes.add_skipped(
                f"{item.item_id} ({classification}): "
                f"NCX='{item.ncx_label or 'N/A'}'"
            )
            if dry_run:
                log(f"  Would skip {item.item_id} ({classification}), "
                    f"NCX='{item.ncx_label or 'N/A'}'")
            continue

        if classification not in ("back_matter", "front_matter"):
            section_prefix = None

        # Parse HTML content
        tree = _parse_html(item.content_bytes)
        if tree is None:
            notes.add_issue(f"Failed to parse HTML for {item.item_id}")
            hard_failures += 1
            continue
        body = _find_body(tree)

        # Sanitize
        sanitize_html(body)

        # Check if this spine item contains multiple chapters that
        # need splitting (common in poorly-structured EPUBs where
        # the entire book is packed into one or two HTML files).
        # Never on a book the publisher already split by chapter.
        detected = None
        if classification == "chapter" and not prechaptered and should_split(body):
            detected = detect_chapters(
                body, is_first_content=(chapter_counter == 0))
        # Calibre's second half of a book holds chapters of its own. Printed
        # numbers prove it; the weaker clues don't outrank "same file, cut".
        has_own_chapters = detected is not None and detected[1] == "numbered"

        # ── Text that belongs to a file already written ──────────────
        # Calibre cuts oversized files in two; the tail carries no label
        # and belongs to the piece before it.
        stem = _split_stem(item.href)
        prev_stem = _split_stem(parsed.spine_items[index - 1].href) if index else None
        if (
            classification == "chapter"
            and not (item.ncx_label or "").strip()
            and last_output_base is not None
            and stem and stem == prev_stem
            and stem_counts[stem] <= SPLIT_STEM_MAX_ITEMS
            and not has_own_chapters
        ):
            if _append_continuation(
                item, body, last_output_base, last_output_label,
                "continuation of the previous file (Calibre split it for size)",
            ):
                continue

        # Inside a Part, an unlabelled body file is more of that Part.
        if (
            part_book
            and classification == "chapter"
            and current_part_base is not None
            and not is_chapter_item(item, headings_by_id.get(item.item_id))
        ):
            if _append_continuation(
                item, body, current_part_base, last_output_label,
                "unlabelled text inside the same Part",
            ):
                continue
            notes.add_skipped(
                f"{item.item_id}: No text content extracted (Part body)")
            continue

        if detected is not None:
            break_indices, split_strategy = detected
            # This spine item contains multiple chapters — split and
            # process each one individually.

            # First, check for orphaned content before the first break.
            # This happens when the EPUB splits mid-chapter across HTML
            # files — the tail of the previous chapter ends up here.
            orphan = extract_orphaned_content(body, break_indices)
            if orphan is not None and last_chapter_base is None:
                # Nothing came before this, so it's the book's own opening:
                # a dedication, an epigraph, a prologue.
                ops, _, _, mark, pending = walk_with_images(
                    orphan.elements, "Front Matter")
                if ops:
                    out_base = os.path.join(output_dir, next_filename("Front Matter"))
                    filename = os.path.basename(out_base) + _format_names(output_format)
                    finish_item(mark, pending, os.path.basename(out_base) + ".md")
                    notes.add_issue(
                        f"{item.item_id}: {orphan.paragraph_count} paragraph(s) "
                        f"before the first chapter kept as '{filename}'.")
                    try:
                        if dry_run:
                            notes.add_file(filename)
                            log(f"  Would create: {filename}")
                        else:
                            for name in _write_output(
                                    ops, "Front Matter", book_title, "Front Matter",
                                    out_base, output_format):
                                notes.add_file(name)
                            log(f"  Created: {filename}")
                        file_counter += 1
                    except Exception as e:
                        notes.add_issue(f"Failed to write {filename}: {e}")
                        log(f"  ERROR writing {filename}: {e}")
                        hard_failures += 1
            elif orphan is not None:
                orphan_ops, _, _, o_mark, o_pending = walk_with_images(
                    orphan.elements, os.path.basename(last_chapter_base))
                if orphan_ops:
                    if dry_run:
                        log(f"  Would append {orphan.paragraph_count} orphaned "
                            f"paragraphs to previous chapter")
                    else:
                        finish_item(o_mark, o_pending,
                                    os.path.basename(last_chapter_base) + ".md")
                        try:
                            _append_output(orphan_ops, last_chapter_base, output_format)
                            log(f"  Appended {orphan.paragraph_count} orphaned "
                                f"paragraphs to previous chapter")
                            notes.add_issue(
                                f"{item.item_id}: {orphan.paragraph_count} paragraphs "
                                f"before first chapter marker appended to previous chapter "
                                f"(EPUB split mid-chapter across HTML files)."
                            )
                        except Exception as e:
                            notes.add_issue(
                                f"Failed to append orphaned content to "
                                f"{last_chapter_base}: {e}"
                            )
                            hard_failures += 1

            sub_chapters = split_body(body, break_indices,
                                      numbered=split_strategy == "numbered")
            log(f"  {'Would split' if dry_run else 'Split'} {item.item_id} "
                f"into {len(sub_chapters)} chapters "
                f"(strategy: {split_strategy})")
            if dry_run:
                for i, sub_ch in enumerate(sub_chapters, start=1):
                    first_line = " ".join(
                        "".join(sub_ch.elements.itertext()).split()
                    )[:70]
                    log(f"    {i:2d}. [{sub_ch.paragraph_count} paras] {first_line}")
            notes.add_issue(
                f"{item.item_id}: Detected {len(sub_chapters)} internal "
                f"chapters via textual heuristics ({split_strategy}). "
                f"Split into separate files."
            )

            for sub_ch in sub_chapters:
                if cancelled():
                    return stop_early()

                ops, unknown_classes, unhandled_tags, mark, pending = \
                    walk_with_images(sub_ch.elements, sub_ch.title or "")

                if unknown_classes:
                    notes.add_issue(
                        f"{item.item_id} (sub-chapter): Unknown CSS classes: "
                        f"{unknown_classes}. Treated as body text."
                    )
                if unhandled_tags:
                    notes.add_issue(
                        f"{item.item_id} (sub-chapter): Unhandled HTML tags "
                        f"with text content: {unhandled_tags}. That content "
                        f"was NOT converted."
                    )

                if not ops:
                    continue

                # A printed chapter number beats our own count
                chapter_counter = sub_ch.number or chapter_counter + 1
                chapter_num = chapter_counter

                # Use the sub-chapter's detected title, or fall back
                raw_title = sub_ch.title or f"Chapter {chapter_num}"
                display_title, file_label, md_title = chapter_names(chapter_num, raw_title)
                ops = _strip_leading_title(ops, (raw_title, md_title))
                subtitle = f"{book_title} — Chapter {chapter_num}"
                out_base = os.path.join(output_dir, next_filename(file_label))
                filename = os.path.basename(out_base) + _format_names(output_format)

                finish_item(mark, pending, os.path.basename(out_base) + ".md")
                if dry_run:
                    log(f"  Would create: {filename}")
                    notes.add_file(filename)
                    file_counter += 1
                    last_chapter_base = out_base
                    continue
                try:
                    for name in _write_output(ops, md_title, subtitle, display_title,
                                              out_base, output_format):
                        notes.add_file(name)
                    log(f"  Created: {filename}")
                    file_counter += 1
                    last_chapter_base = out_base
                    last_output_base, last_output_label = out_base, md_title
                except Exception as e:
                    notes.add_issue(f"Failed to write {filename}: {e}")
                    log(f"  ERROR writing {filename}: {e}")
                    hard_failures += 1
            continue

        # ── Normal path: one spine item = one output file ────────────
        word_count = words_by_id.get(item.item_id) or _word_count(body)
        heading_text = _find_heading_text(body)

        if classification in ("back_matter", "front_matter") and word_count < DIVIDER_MAX_WORDS:
            # Section divider ("APPENDIX", "Excerpt from …" teaser page):
            # no file, but its label names the unlabelled items after it.
            label = (item.ncx_label or "").strip() or heading_text
            if label:
                section_prefix = smart_title_case(label)
            notes.add_skipped(
                f"{item.item_id} ({classification}): section divider "
                f"'{label or 'N/A'}' ({word_count} words)"
            )
            if dry_run:
                log(f"  Would skip {item.item_id} ({classification}), "
                    f"section divider '{label or 'N/A'}'")
            continue

        ncx_known = bool((item.ncx_label or "").strip()) and not (
            classification == "chapter"
            and GENERIC_CHAPTER_PATTERN.match((item.ncx_label or "").strip())
        )
        ops, unknown_classes, unhandled_tags, mark, pending = walk_with_images(
            body,
            smart_title_case((item.ncx_label or "").strip()) or heading_text or "",
            drop_banner=ncx_known,
        )

        if unknown_classes:
            notes.add_issue(
                f"{item.item_id}: Unknown CSS classes: {unknown_classes}. "
                f"Treated as body text."
            )
        if unhandled_tags:
            notes.add_issue(
                f"{item.item_id}: Unhandled HTML tags with text content: "
                f"{unhandled_tags}. That content was NOT converted."
            )

        # Skip if no content was extracted
        if not ops:
            notes.add_skipped(
                f"{item.item_id}: No text content extracted "
                f"(classification={classification})"
            )
            continue

        # Determine title and filename
        if classification == "chapter":
            chapter_counter += 1
            chapter_num = chapter_counter

            # Resolve the real chapter title
            raw_title, method = resolve_title(
                spine_index=chapter_num,
                ncx_label=item.ncx_label,
                body_element=body,
                epub_images=parsed.images,
                ocr_enabled=ocr_enabled,
            )

            if method == "ocr":
                notes.add_issue(
                    f"Chapter {chapter_num}: Title '{raw_title}' resolved via OCR."
                )
            elif method == "fallback":
                notes.add_issue(
                    f"Chapter {chapter_num}: Could not determine subtitle. "
                    f"Using generic title. Image-based title may exist."
                )

            display_title, file_label, md_title = chapter_names(chapter_num, raw_title)
            subtitle = f"{book_title} — Chapter {chapter_num}"
            title_candidates = (raw_title, item.ncx_label, heading_text, md_title)
        else:
            # Front/back matter — prefer NCX label, then the item's own
            # heading (prefixed by the section it sits in), then the
            # classification label.
            ncx = (item.ncx_label or "").strip()
            if ncx:
                label = smart_title_case(ncx)
            elif heading_text:
                label = smart_title_case(heading_text)
                if section_prefix:
                    label = f"{section_prefix} - {label}"
            elif section_prefix:
                label = section_prefix
            else:
                label = CLASSIFICATION_LABELS.get(
                    classification, classification.replace("_", " ").title()
                )
            # A prologue after the epilogue is not this book's prologue: it
            # is the teaser chapter for the next one.
            if seen_epilogue and classification in (
                "prologue", "foreword", "introduction", "preface",
                "front_matter", "epigraph",
            ):
                notes.add_issue(
                    f"{item.item_id}: '{label}' after the epilogue — "
                    f"treated as an excerpt from another book."
                )
                label = f"Excerpt - {label}"
            display_title = md_title = file_label = label
            subtitle = book_title
            title_candidates = (label, ncx, heading_text)

        ops = _strip_leading_title(ops, title_candidates)
        if not ops:
            notes.add_skipped(
                f"{item.item_id}: Nothing but its own title "
                f"(classification={classification})"
            )
            continue

        out_base = os.path.join(output_dir, next_filename(file_label))
        filename = os.path.basename(out_base) + _format_names(output_format)
        finish_item(mark, pending, os.path.basename(out_base) + ".md")

        if dry_run:
            log(f"  Would create: {filename}")
            notes.add_file(filename)
            file_counter += 1
            last_output_base, last_output_label = out_base, md_title
            if classification == "chapter":
                last_chapter_base = out_base
            if classification == "epilogue":
                seen_epilogue = True
            continue
        try:
            for name in _write_output(ops, md_title, subtitle, display_title,
                                      out_base, output_format):
                notes.add_file(name)
            log(f"  Created: {filename}")
            file_counter += 1
            last_output_base, last_output_label = out_base, md_title
            if classification == "chapter":
                last_chapter_base = out_base
            if classification == "epilogue":
                seen_epilogue = True
        except Exception as e:
            notes.add_issue(f"Failed to write {filename}: {e}")
            log(f"  ERROR writing {filename}: {e}")
            hard_failures += 1

    # ── Pictures that had a page to themselves ───────────────────────
    if library and file_counter:
        ops = []
        mark = len(library.refs)
        for index, item in enumerate(parsed.spine_items):
            if item.classification != "image_only" or index == 0:
                continue     # the first page is the cover
            tree = _parse_html(item.content_bytes)
            if tree is None:
                continue
            label = smart_title_case((item.ncx_label or "").strip())
            found = []
            for img in _find_body(tree).iter():
                src = img.get("src", "") if _tag(img) == "img" else ""
                data = lookup_image(src, parsed.images)
                if (not data or len(data) < PICTURE_MIN_BYTES
                        or library.is_decorative(src)
                        or os.path.basename(src) in library.refs):
                    continue
                relpath = library.register(src, label=label or "Picture")
                found.append(AddImage(src=src, relpath=relpath))
            if found and label:
                ops.append(AddHeading(text=label, level=1))
            ops += found
        if ops:
            count = sum(isinstance(op, AddImage) for op in ops)
            out_base = os.path.join(output_dir, next_filename(PICTURES_TITLE))
            filename = os.path.basename(out_base) + _format_names(output_format)
            library.assign_origin(mark, os.path.basename(out_base) + ".md")
            notes.add_issue(f"{count} picture(s) that had a page to themselves "
                            f"are in '{filename}'.")
            try:
                if dry_run:
                    notes.add_file(filename)
                    log(f"  Would create: {filename}")
                else:
                    for name in _write_output(ops, PICTURES_TITLE, book_title,
                                              PICTURES_TITLE, out_base, output_format):
                        notes.add_file(name)
                    log(f"  Created: {filename}")
                file_counter += 1
            except Exception as e:
                notes.add_issue(f"Failed to write {filename}: {e}")
                log(f"  ERROR writing {filename}: {e}")
                hard_failures += 1

    # ── Did the book come through? ───────────────────────────────────
    total_words = sum(words_by_id.values())
    skipped_words = sum(words_by_id[it.item_id] for it in parsed.spine_items
                        if it.classification in SKIP_CLASSIFICATIONS
                        and not (part_book and it.classification == "part_divider"))
    if not file_counter:
        log("  PROBLEM: nothing in this book could be converted.")
        notes.add_issue("Nothing was converted: no page looked like part of the book.")
        hard_failures += 1
    elif skipped_words > total_words * SKIPPED_SHARE_WARNING:
        share = f"{100 * skipped_words / total_words:.0f}%"
        log(f"  CHECK THIS ONE: {share} of the book's words were skipped.")
        notes.add_issue(f"{share} of the book's words are in the skipped "
                        f"sections listed above. Make sure none of them matter.")

    # ── Images and the manifest ──────────────────────────────────────
    if library and library.refs:
        captioned = sum(1 for r in library.refs.values() if r.caption)
        headings = sum(1 for r in library.refs.values() if r.role == "heading")
        if dry_run:
            log(f"  Would extract {len(library.refs)} image(s) into "
                f"'{library.folder_name}' ({captioned} named from captions, "
                f"{headings} unread section heading(s))")
        else:
            written = library.write(output_dir)   # anything not yet flushed
            manifest = write_manifest(
                output_dir, book_title, library, unresolved_headings)
            log(f"  Images: {len(written)} written to '{library.folder_name}' "
                f"({captioned} named from captions)")
            notes.add_issue(
                f"Extracted {len(written)} image(s) into "
                f"'{library.folder_name}'. {captioned} were named from their "
                f"captions; the rest from the section they appear in. "
                f"See {MANIFEST_NAME}."
            )
            if unresolved_headings:
                log(f"  {len(unresolved_headings)} section heading(s) are "
                    f"pictures whose words could not be read — placeholders "
                    f"left in the text, listed in {MANIFEST_NAME}")
                notes.add_issue(
                    f"{len(unresolved_headings)} section heading(s) exist only "
                    f"as artwork and neither alt text nor OCR could read them. "
                    f"Each is extracted to '{library.folder_name}' and left in "
                    f"the markdown as '[HEADING IMAGE: <file>]'. Run "
                    f"`python -m epub2docx --stamp-headings titles.json "
                    f"\"{os.path.basename(output_dir)}\"` with a mapping of "
                    f"image filename to heading text to fill them in."
                )

    if dry_run:
        log(f"  Dry run done: {file_counter} file(s) would be created "
            f"({chapter_counter} chapters), {len(notes.issues)} issue(s). "
            f"Nothing was written.")
        return hard_failures == 0

    # Write conversion notes
    notes.write(os.path.join(output_dir, NOTES_NAME))
    log(f"  Notes: {NOTES_NAME} ({len(notes.issues)} issues)")
    if previous:
        changed = drop_duplicates(output_dir, previous)
        if changed:
            log(f"  {changed} file(s) from the last conversion that differ are "
                f"in '{PREVIOUS_FOLDER}/{os.path.basename(previous)}'")

    if hard_failures:
        log(f"  PROBLEM: {hard_failures} piece(s) of this book could not be "
            f"written — see {NOTES_NAME}")
    log(f"  Done: {file_counter} files created ({chapter_counter} chapters).")
    return hard_failures == 0


def find_epubs(root_folder: str) -> list:
    """Recursively find all .epub files in a folder."""
    epubs = []
    for dirpath, dirnames, filenames in os.walk(root_folder):
        for f in sorted(filenames):
            if f.lower().endswith(".epub"):
                epubs.append(os.path.join(dirpath, f))
    return epubs


def convert_batch(
    root_folder: str,
    ocr_enabled: bool = True,
    dry_run: bool = False,
    output_format: str = "md",
    pov_ordinals: bool = True,
    extract_images: bool = True,
    image_folder: Optional[str] = None,
    trust_ocr_headings: bool = False,
    on_progress: Optional[Callable] = None,
    on_book_start: Optional[Callable] = None,
    on_book_done: Optional[Callable] = None,
    cancel_check: Optional[Callable] = None,
) -> dict:
    """Convert all EPUB files found in a folder tree.

    Args:
        root_folder: Root directory to search for .epub files.
        ocr_enabled: Whether to attempt OCR for image-based titles.
        dry_run: Report decisions without writing anything.
        output_format: "md", "docx", or "both".
        pov_ordinals: Number recurring chapter titles (Bran I, Bran II …).
        extract_images: Keep each book's illustrations (see
            convert_single_epub).
        image_folder: Name for the images folder.
        trust_ocr_headings: Stamp OCR readings into picture-headings.
        on_progress: Callback(message: str) for log messages.
        on_book_start: Callback(book_path: str, index: int, total: int).
        on_book_done: Callback(book_path: str, success: bool).
        cancel_check: Callable returning True if batch should stop.

    Returns:
        Dict with keys: "total", "succeeded", "failed", "cancelled".
    """
    epubs = find_epubs(root_folder)
    total = len(epubs)
    succeeded = 0
    failed = 0

    if on_progress:
        on_progress(f"Found {total} EPUB file(s) in {root_folder}")

    for i, epub_path in enumerate(epubs):
        if cancel_check and cancel_check():
            if on_progress:
                on_progress("Batch cancelled.")
            return {"total": total, "succeeded": succeeded, "failed": failed, "cancelled": True}

        if on_book_start:
            on_book_start(epub_path, i, total)

        ok = False
        try:
            ok = convert_single_epub(
                epub_path,
                ocr_enabled=ocr_enabled,
                dry_run=dry_run,
                output_format=output_format,
                pov_ordinals=pov_ordinals,
                extract_images=extract_images,
                image_folder=image_folder,
                trust_ocr_headings=trust_ocr_headings,
                on_progress=on_progress,
                cancel_check=cancel_check,
            )
            if ok:
                succeeded += 1
            elif not (cancel_check and cancel_check()):
                failed += 1
        except Exception as e:
            if on_progress:
                on_progress(f"ERROR: {Path(epub_path).name}: {e}")
            failed += 1

        if on_book_done:
            on_book_done(epub_path, ok)

    if succeeded + failed < total:      # stopped partway through the last one
        if on_progress:
            on_progress("Batch cancelled.")
        return {"total": total, "succeeded": succeeded, "failed": failed, "cancelled": True}

    if on_progress:
        on_progress(f"Batch complete: {succeeded}/{total} succeeded, {failed} failed.")

    return {"total": total, "succeeded": succeeded, "failed": failed, "cancelled": False}
