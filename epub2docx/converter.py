"""Orchestrates EPUB to Markdown / DOCX conversion for single books and batch folders."""

import os
import re
import logging
from collections import Counter
from pathlib import Path
from typing import Callable, List, Optional

from lxml import etree

from epub2docx.epub_parser import parse_epub, SpineItem, _extract_text_from_html
from epub2docx.sanitizers import sanitize_html
from epub2docx.html_walker import (
    walk_body, AddHeading, StartParagraph, AddRun,
)
from epub2docx.docx_writer import write_docx, append_to_docx
from epub2docx.md_writer import write_markdown, append_to_markdown
from epub2docx.title_resolver import resolve_title
from epub2docx.notes_writer import NotesWriter
from epub2docx.chapter_splitter import should_split, detect_chapters, split_body, extract_orphaned_content
from epub2docx.constants import (
    ILLEGAL_FILENAME_CHARS, MAX_FILENAME_LENGTH, CSS_CLASS_ROLES,
    GENERIC_CHAPTER_PATTERN,
)

try:
    from send2trash import send2trash
except ImportError:
    send2trash = None

logger = logging.getLogger(__name__)

# Output formats: markdown, Word, or one of each
OUTPUT_FORMATS = ("md", "docx", "both")

# Classifications that produce output files
OUTPUT_CLASSIFICATIONS = {
    "chapter", "dedication", "epigraph", "prologue", "epilogue",
    "introduction", "foreword", "preface", "front_matter", "back_matter",
    "acknowledgments", "author_note", "about_the_author",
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
}

# A front/back-matter spine item shorter than this is a section divider
# ("APPENDIX", "WESTEROS", the teaser page before an excerpt): nothing worth
# a file of its own, but its label names the items that follow it.
DIVIDER_MAX_WORDS = 60

# A book with at least this many chapter-classified spine items is already
# split one-chapter-per-file by the publisher. The in-file chapter
# heuristics (ALL-CAPS openings, headings, <hr>) exist for single-file
# Calibre dumps and only do damage on a well-structured EPUB.
PRECHAPTERED_MIN_ITEMS = 10

# A title that recurs at least this often marks a POV-structured book
# (Bran, Catelyn, Bran, …): recurring titles then get ordinals (Bran I, II).
POV_MIN_REPEATS = 3

_SMALL_WORDS = {
    "a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "nor",
    "of", "on", "or", "the", "to", "with",
}
_ROMAN_RE = re.compile(r"^X{0,3}(IX|IV|V?I{0,3})$")


def sanitize_filename(name: str) -> str:
    """Make a filename safe for both Linux and Windows."""
    name = name.replace(":", " -")
    name = ILLEGAL_FILENAME_CHARS.sub("", name)
    name = " ".join(name.split())
    name = name.strip(". ")
    if len(name) > MAX_FILENAME_LENGTH:
        name = name[:MAX_FILENAME_LENGTH]
    return name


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
            text = " ".join("".join(elem.itertext()).split())
            if text:
                return text
    return None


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
    delete_original: bool = False,
    dry_run: bool = False,
    output_format: str = "md",
    pov_ordinals: bool = True,
    on_progress: Optional[Callable] = None,
    cancel_check: Optional[Callable] = None,
) -> bool:
    """Convert a single EPUB file into a folder of chapter files.

    Args:
        epub_path: Path to the .epub file.
        ocr_enabled: Whether to attempt OCR for image-based titles.
        delete_original: Whether to delete the original EPUB after conversion.
        dry_run: Report every decision (files, skips, detected splits)
            without writing or deleting anything.
        output_format: "md", "docx", or "both".
        pov_ordinals: In a book whose chapter titles recur (POV names),
            number them: Bran I, Bran II …
        on_progress: Callback(message: str) for progress updates.
        cancel_check: Callable that returns True if conversion should be cancelled.

    Returns:
        True if conversion succeeded, False if it failed or was cancelled.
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

    if not dry_run:
        os.makedirs(output_dir, exist_ok=True)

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

    # ── Pre-pass over the spine ──────────────────────────────────────
    # Word counts decide dividers and the filename zero-padding; chapter
    # titles decide whether this is a POV-structured book.
    words_by_id = {
        item.item_id: len(_extract_text_from_html(item.content_bytes).split())
        for item in parsed.spine_items
    }
    chapter_items = [it for it in parsed.spine_items if it.classification == "chapter"]
    prechaptered = len(chapter_items) >= PRECHAPTERED_MIN_ITEMS

    def _title_hint(item: SpineItem) -> Optional[str]:
        label = (item.ncx_label or "").strip()
        if label and not GENERIC_CHAPTER_PATTERN.match(label):
            return smart_title_case(label)
        return None

    title_totals = Counter(t for t in map(_title_hint, chapter_items) if t)
    pov_book = pov_ordinals and bool(title_totals) and max(title_totals.values()) >= POV_MIN_REPEATS
    title_seen: Counter = Counter()

    expected_outputs = sum(
        1 for it in parsed.spine_items
        if it.classification not in SKIP_CLASSIFICATIONS
        and words_by_id[it.item_id] > 0
        and not (it.classification in ("back_matter", "front_matter")
                 and words_by_id[it.item_id] < DIVIDER_MAX_WORDS)
    )
    pad = max(2, len(str(max(expected_outputs - 1, 0))))

    if pov_book:
        recurring = ", ".join(f"{t} ×{n}" for t, n in title_totals.most_common(6))
        log(f"  POV-structured book ({recurring} …): numbering recurring titles")

    file_counter = 0
    chapter_counter = 0
    hard_failures = 0  # Parse/write errors — content may be missing
    last_chapter_base = None  # Output path (no extension) of the last chapter
    section_prefix = None  # Label of the last front/back-matter divider

    def next_filename(label: str) -> str:
        return f"{file_counter:0{pad}d} - {sanitize_filename(label)}"

    def chapter_names(chapter_num: int, raw_title: str):
        """Return (display_title, file_label, ordinal_title) for a chapter."""
        base = smart_title_case(raw_title.strip())
        if base.lower().startswith("chapter"):
            return base, base, base
        title = base
        if pov_book and (" " not in base or title_totals[base] > 1):
            title_seen[base] += 1
            title = f"{base} {to_roman(title_seen[base])}"
        return f"Chapter {chapter_num}: {title}", f"Chapter {chapter_num} - {title}", title

    for item in parsed.spine_items:
        if cancelled():
            log("Cancelled.")
            return False

        classification = item.classification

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
        try:
            tree = etree.fromstring(item.content_bytes)
        except Exception:
            try:
                parser = etree.HTMLParser()
                tree = etree.fromstring(item.content_bytes, parser)
            except Exception as e:
                notes.add_issue(f"Failed to parse HTML for {item.item_id}: {e}")
                hard_failures += 1
                continue

        # Find body
        ns = {"x": "http://www.w3.org/1999/xhtml"}
        body = tree.find(".//x:body", ns)
        if body is None:
            body = tree.find(".//body")
        if body is None:
            # Try using the root element
            body = tree

        # Sanitize
        sanitize_html(body)

        # Check if this spine item contains multiple chapters that
        # need splitting (common in poorly-structured EPUBs where
        # the entire book is packed into one or two HTML files).
        # Never on a book the publisher already split by chapter.
        if classification == "chapter" and not prechaptered and should_split(body):
            is_first_content = (chapter_counter == 0)
            detected = detect_chapters(body, is_first_content=is_first_content)
        else:
            detected = None

        if detected is not None:
            break_indices, split_strategy = detected
            # This spine item contains multiple chapters — split and
            # process each one individually.

            # First, check for orphaned content before the first break.
            # This happens when the EPUB splits mid-chapter across HTML
            # files — the tail of the previous chapter ends up here.
            orphan = extract_orphaned_content(body, break_indices)
            if orphan is not None and last_chapter_base is not None:
                orphan_ops, _, _ = walk_body(orphan.elements)
                if orphan_ops:
                    if dry_run:
                        log(f"  Would append {orphan.paragraph_count} orphaned "
                            f"paragraphs to previous chapter")
                    else:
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

            sub_chapters = split_body(body, break_indices)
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
                    log("Cancelled.")
                    return False

                ops, unknown_classes, unhandled_tags = walk_body(sub_ch.elements)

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

                chapter_counter += 1
                chapter_num = chapter_counter

                # Use the sub-chapter's detected title, or fall back
                raw_title = sub_ch.title or f"Chapter {chapter_num}"
                display_title, file_label, md_title = chapter_names(chapter_num, raw_title)
                ops = _strip_leading_title(ops, (raw_title, md_title))
                subtitle = f"{book_title} — Chapter {chapter_num}"
                out_base = os.path.join(output_dir, next_filename(file_label))
                filename = os.path.basename(out_base) + _format_names(output_format)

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

        ops, unknown_classes, unhandled_tags = walk_body(body)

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

        if dry_run:
            log(f"  Would create: {filename}")
            notes.add_file(filename)
            file_counter += 1
            if classification == "chapter":
                last_chapter_base = out_base
            continue
        try:
            for name in _write_output(ops, md_title, subtitle, display_title,
                                      out_base, output_format):
                notes.add_file(name)
            log(f"  Created: {filename}")
            file_counter += 1
            if classification == "chapter":
                last_chapter_base = out_base
        except Exception as e:
            notes.add_issue(f"Failed to write {filename}: {e}")
            log(f"  ERROR writing {filename}: {e}")
            hard_failures += 1

    # Delete original if requested — but only when the conversion looks
    # trustworthy: at least one real chapter written and no parse/write
    # failures. A single surviving file out of thirty chapters is not
    # success, and the source must outlive any conversion that lost content.
    if delete_original and dry_run:
        if file_counter > 0 and chapter_counter > 0 and hard_failures == 0:
            log(f"  Would move original to trash: {Path(epub_path).name}")
        else:
            log(f"  Would KEEP original (failures or no chapters): "
                f"{Path(epub_path).name}")
    elif delete_original:
        if file_counter > 0 and chapter_counter > 0 and hard_failures == 0:
            try:
                if send2trash is not None:
                    send2trash(epub_path)
                    log(f"  Moved original to trash: {Path(epub_path).name}")
                else:
                    os.remove(epub_path)
                    log(f"  Deleted original: {Path(epub_path).name}")
            except Exception as e:
                log(f"  WARNING: Could not delete original: {e}")
        else:
            log(f"  Kept original ({hard_failures} failure(s), "
                f"{chapter_counter} chapter(s)): {Path(epub_path).name}")
            notes.add_issue(
                "Original EPUB was NOT deleted: conversion had failures or "
                "produced no chapters."
            )

    if dry_run:
        log(f"  Dry run done: {file_counter} file(s) would be created "
            f"({chapter_counter} chapters), {len(notes.issues)} issue(s). "
            f"Nothing was written.")
        return True

    # Write conversion notes
    notes_path = os.path.join(output_dir, "CONVERSION NOTES.txt")
    notes.write(notes_path)
    log(f"  Notes: CONVERSION NOTES.txt ({len(notes.issues)} issues)")

    log(f"  Done: {file_counter} files created ({chapter_counter} chapters).")
    return True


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
    delete_original: bool = False,
    dry_run: bool = False,
    output_format: str = "md",
    pov_ordinals: bool = True,
    on_progress: Optional[Callable] = None,
    on_book_start: Optional[Callable] = None,
    on_book_done: Optional[Callable] = None,
    cancel_check: Optional[Callable] = None,
) -> dict:
    """Convert all EPUB files found in a folder tree.

    Args:
        root_folder: Root directory to search for .epub files.
        ocr_enabled: Whether to attempt OCR for image-based titles.
        delete_original: Whether to delete originals after conversion.
        dry_run: Report decisions without writing or deleting anything.
        output_format: "md", "docx", or "both".
        pov_ordinals: Number recurring chapter titles (Bran I, Bran II …).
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
                delete_original=delete_original,
                dry_run=dry_run,
                output_format=output_format,
                pov_ordinals=pov_ordinals,
                on_progress=on_progress,
                cancel_check=cancel_check,
            )
            if ok:
                succeeded += 1
            else:
                failed += 1
        except Exception as e:
            if on_progress:
                on_progress(f"ERROR: {Path(epub_path).name}: {e}")
            failed += 1

        if on_book_done:
            on_book_done(epub_path, ok)

    if on_progress:
        on_progress(f"Batch complete: {succeeded}/{total} succeeded, {failed} failed.")

    return {"total": total, "succeeded": succeeded, "failed": failed, "cancelled": False}
