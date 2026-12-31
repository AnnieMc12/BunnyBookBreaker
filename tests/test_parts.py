"""Tests for books written in Parts (no chapter markup), Calibre size-split
continuations, front matter that used to become "Chapter 1", and headings
that are really displayed text.

The end-to-end cases build small EPUBs with ebooklib in a temp folder and
run the real converter over them.
"""

import os
import tempfile
import unittest

from ebooklib import epub

from epub2docx.constants import CHAPTER_HEADING_PATTERN
from epub2docx.converter import convert_single_epub, _part_title
from epub2docx.epub_parser import (
    _classify_item, _reclassify_leading_matter, is_chapter_item, SpineItem,
    leading_heading, parse_epub,
)
from epub2docx.html_walker import walk_body, AddHeading, StartParagraph
from epub2docx.title_resolver import looks_like_title
from lxml import etree


def _html(body: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head>'
        f"<body>{body}</body></html>"
    ).encode()


PROSE = "<p>" + "word " * 80 + "</p>"
LONG_PROSE = "".join(f"<p>Paragraph {i} of the story goes here and on.</p>" for i in range(120))


class TestChapterHeadingPattern(unittest.TestCase):
    def test_chapter_shaped_headings(self):
        for h in ["ONE", "Chapter 12", "CHAPTER TWELVE", "12", "XII",
                  "Twelve: The Crater", "THREE — The Garden", "Ch. 4"]:
            self.assertTrue(CHAPTER_HEADING_PATTERN.match(h), h)

    def test_subheadings_are_not_chapters(self):
        for h in ["Three Months Later", "YOU MUST LEAVE HERE IMMEDIATELY.",
                  "Intersection", "One Hundred Years of Solitude"]:
            self.assertFalse(CHAPTER_HEADING_PATTERN.match(h), h)


class TestLooksLikeTitle(unittest.TestCase):
    def test_titles(self):
        for t in ["Three Months Later", "Cocoon", "PART ONE", "Chapter 12",
                  "The Kraken’s Daughter", "Who Goes There?", "II.", "Chapter 3."]:
            self.assertTrue(looks_like_title(t), t)

    def test_displayed_text_is_not_a_title(self):
        self.assertFalse(looks_like_title("YOU MUST LEAVE HERE IMMEDIATELY."))
        self.assertFalse(looks_like_title("“Run,” she said."))
        self.assertFalse(looks_like_title("x" * 81))
        self.assertFalse(looks_like_title(""))
        self.assertFalse(looks_like_title(None))

    def test_walker_demotes_sentence_heading_to_quote(self):
        tree = etree.fromstring(_html(
            "<p>A note appeared:</p><h2>YOU MUST LEAVE HERE IMMEDIATELY.</h2>"
            "<h2>Three Months Later</h2><p>Text.</p>"
        ))
        body = tree.find(".//{http://www.w3.org/1999/xhtml}body")
        ops, _, _ = walk_body(body)
        headings = [op.text for op in ops if isinstance(op, AddHeading)]
        quotes = [op for op in ops if isinstance(op, StartParagraph) and op.style == "block_quote"]
        self.assertEqual(headings, ["Three Months Later"])
        self.assertEqual(len(quotes), 1)


class TestPartTitle(unittest.TestCase):
    def test_shapes(self):
        self.assertEqual(
            _part_title("Part One - Intersection"),
            ("Part One", "Part One: Intersection", "Part One - Intersection"),
        )
        self.assertEqual(
            _part_title("PART THREE: AGGRESSION"),
            ("Part Three", "Part Three: Aggression", "Part Three - Aggression"),
        )
        self.assertEqual(
            _part_title("Part 4 — Consecration"),
            ("Part 4", "Part 4: Consecration", "Part 4 - Consecration"),
        )
        self.assertEqual(_part_title("PART TWO"), ("Part Two", "Part Two", "Part Two"))


class TestFrontMatterClassification(unittest.TestCase):
    def test_cast_list_labels(self):
        for label in ["Dramatis Personae", "DRAMATIS PERSONAE", "Cast of Characters"]:
            self.assertEqual(_classify_item("id9", label, _html(PROSE)), "cast_list", label)
        self.assertEqual(_classify_item("id9", "Map", _html("<img src='m.jpg'/>")), "image_only")

    def test_unlabelled_page_classified_by_its_heading(self):
        page = _html("<h1>DRAMATIS<br/>PERSONAE</h1>" + PROSE)
        self.assertEqual(leading_heading(page), "DRAMATIS PERSONAE")
        self.assertEqual(_classify_item("id9", None, page), "cast_list")
        self.assertEqual(_classify_item("id9", None, _html("<h1>ACKNOWLEDGMENTS</h1>" + PROSE)),
                         "acknowledgments")
        self.assertEqual(_classify_item("id9", None, _html("<h1>PART ONE</h1>")), "part_divider")
        # A real chapter with a heading is still a chapter
        self.assertEqual(_classify_item("id9", None, _html("<h1>ONE</h1>" + PROSE)), "chapter")

    def test_leading_unlabelled_chapters_become_front_matter(self):
        blurb = SpineItem("col1", "col1.htm", None, "chapter", _html("<p><em>A blurb.</em></p>" + PROSE))
        prologue = SpineItem("prl", "prl.htm", "Prologue", "prologue", _html(PROSE))
        body = SpineItem("id5", "id5.htm", None, "chapter", _html(PROSE))
        items = [blurb, prologue, body]
        _reclassify_leading_matter(items)
        self.assertEqual([i.classification for i in items], ["front_matter", "prologue", "chapter"])

    def test_single_file_dump_left_alone(self):
        only = SpineItem("id1", "id1.htm", None, "chapter", _html(PROSE))
        items = [only]
        _reclassify_leading_matter(items)
        self.assertEqual(only.classification, "chapter")

    def test_is_chapter_item(self):
        self.assertTrue(is_chapter_item(SpineItem("c01", "c01.htm", None, "chapter", b""), None))
        self.assertTrue(is_chapter_item(SpineItem("id7", "x.htm", "Cocoon", "chapter", b""), None))
        self.assertTrue(is_chapter_item(SpineItem("id7", "x.htm", None, "chapter", b""), "TWELVE"))
        self.assertFalse(is_chapter_item(SpineItem("id7", "x.htm", None, "chapter", b""), "Three Months Later"))
        self.assertFalse(is_chapter_item(SpineItem("id7", "x.htm", None, "chapter", b""), None))


# ── End-to-end fixtures ─────────────────────────────────────────────

def _make_epub(path: str, items):
    """items: list of (uid, filename, ncx_label or None, body_html)."""
    book = epub.EpubBook()
    book.set_identifier("test")
    book.set_title("Test Book")
    book.set_language("en")
    book.add_author("Tester")
    spine = []
    toc = []
    for uid, fname, label, body in items:
        it = epub.EpubHtml(uid=uid, file_name=fname, title=label or uid)
        it.content = _html(body)
        book.add_item(it)
        spine.append(it)
        if label:
            toc.append(epub.Link(fname, label, uid))
    book.toc = toc
    book.spine = spine
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(path, book)


def _convert(items, name="book"):
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, name + ".epub")
    _make_epub(path, items)
    ok = convert_single_epub(path, ocr_enabled=False, output_format="md")
    out = os.path.join(tmp, name)
    files = sorted(f for f in os.listdir(out) if f.endswith(".md")) if os.path.isdir(out) else []
    return ok, out, files


class TestPartStructuredBook(unittest.TestCase):
    def test_parts_without_chapters_become_part_files(self):
        items = [
            ("tp", "tp.xhtml", "Title Page", "<p>Test Book</p>"),
            ("blurb", "blurb.xhtml", None, "<p><em>Back-cover blurb about the book that runs on for a while and a while longer to pass the length check, so it is not mistaken for a half-title page.</em></p>"),
            ("cast", "cast.xhtml", None, "<h1>DRAMATIS<br/>PERSONAE</h1>" + PROSE),
            ("prl", "prl.xhtml", "Prologue", PROSE),
            ("p1", "p1.xhtml", "Part One - Intersection", "<h1>PART ONE</h1>"),
            ("p1t", "p1t.xhtml", None, "<h1>INTERSECTION</h1>"),
            ("b1", "b1.xhtml", None, "<h2>Three Months Later</h2>" + LONG_PROSE),
            ("p2", "p2.xhtml", "Part Two", "<h1>PART TWO</h1>"),
            ("p2t", "p2t.xhtml", None, "<h1>DESTINATION</h1>"),
            ("b2a", "b2a.xhtml", None, LONG_PROSE),
            ("b2b", "b2b.xhtml", None, "<h2>YOU MUST LEAVE HERE IMMEDIATELY.</h2>" + PROSE),
            ("epl", "epl.xhtml", "Epilogue", PROSE),
        ]
        ok, out, files = _convert(items)
        self.assertTrue(ok)
        self.assertEqual(files, [
            "00 - Dramatis Personae.md",
            "01 - Prologue.md",
            "02 - Part One - Intersection.md",
            "03 - Part Two - Destination.md",
            "04 - Epilogue.md",
        ])
        part_one = open(os.path.join(out, files[2]), encoding="utf-8").read()
        self.assertTrue(part_one.startswith("# Part One: Intersection\n\n*Test Book — Part One*"))
        self.assertIn("### Three Months Later", part_one)
        part_two = open(os.path.join(out, files[3]), encoding="utf-8").read()
        self.assertTrue(part_two.startswith("# Part Two: Destination"))
        self.assertIn("Paragraph 119 of the story", part_two)
        self.assertIn("> YOU MUST LEAVE HERE IMMEDIATELY.", part_two)
        self.assertNotIn("Chapter", "".join(files))

    def test_short_cast_list_is_kept(self):
        # Unlike a section-divider page, a 30-word cast list is content.
        items = [
            ("cast", "cast.xhtml", "Dramatis Personae", "<p>Han Solo; captain (male human)</p><p>Leia Organa Solo; Jedi (female human)</p>"),
            ("prl", "prl.xhtml", "Prologue", PROSE),
            ("c01", "c01.xhtml", "Chapter One", "<h1>ONE</h1>" + PROSE),
        ]
        ok, out, files = _convert(items)
        self.assertEqual(files, ["00 - Dramatis Personae.md", "01 - Prologue.md", "02 - Chapter One.md"])

    def test_prologue_after_epilogue_is_an_excerpt(self):
        items = [
            ("c01", "c01.xhtml", "Chapter One", "<h1>ONE</h1>" + PROSE),
            ("epl", "epl.xhtml", "Epilogue", PROSE),
            ("prl01", "prl01.xhtml", None, "<h1>PROLOGUE</h1>" + PROSE),
        ]
        ok, out, files = _convert(items)
        self.assertEqual(files, ["00 - Chapter One.md", "01 - Epilogue.md", "02 - Excerpt - Prologue.md"])

    def test_long_unlabelled_page_before_body_is_front_matter(self):
        items = [
            ("blurb", "blurb.xhtml", None, "<p><em>A long jacket blurb.</em></p>" + PROSE),
            ("prl", "prl.xhtml", "Prologue", PROSE),
            ("c01", "c01.xhtml", "Chapter One", "<h1>ONE</h1>" + PROSE),
        ]
        ok, out, files = _convert(items)
        self.assertTrue(ok)
        self.assertEqual(files, ["00 - Front Matter.md", "01 - Prologue.md", "02 - Chapter One.md"])

    def test_parts_with_labelled_chapters_unchanged(self):
        items = [
            ("prl", "prl.xhtml", "Prologue", PROSE),
            ("p1", "p1.xhtml", "Part One - Vision", "<h1>PART ONE</h1>"),
            ("c01", "c01.xhtml", "Chapter One", "<h1>ONE</h1>" + PROSE),
            ("c02", "c02.xhtml", "Chapter Two", "<h1>TWO</h1>" + PROSE),
            ("p2", "p2.xhtml", "Part Two - Passage", "<h1>PART TWO</h1>"),
            ("c03", "c03.xhtml", "Chapter Three", "<h1>THREE</h1>" + PROSE),
            ("epl", "epl.xhtml", "Epilogue", PROSE),
        ]
        ok, out, files = _convert(items)
        self.assertTrue(ok)
        self.assertEqual(files, [
            "00 - Prologue.md", "01 - Chapter One.md", "02 - Chapter Two.md",
            "03 - Chapter Three.md", "04 - Epilogue.md",
        ])


class TestSplitContinuation(unittest.TestCase):
    def test_calibre_split_tail_is_appended(self):
        items = [
            ("c01a", "x_c01_r1_split_000.xhtml", "Chapter One", "<h1>ONE</h1>" + LONG_PROSE),
            ("c01b", "x_c01_r1_split_001.xhtml", None, "<p>The tail of chapter one.</p>" + PROSE),
            ("c02", "x_c02_r1.xhtml", "Chapter Two", "<h1>TWO</h1>" + PROSE),
        ]
        ok, out, files = _convert(items)
        self.assertTrue(ok)
        self.assertEqual(files, ["00 - Chapter One.md", "01 - Chapter Two.md"])
        one = open(os.path.join(out, files[0]), encoding="utf-8").read()
        self.assertIn("The tail of chapter one.", one)

    def test_shared_stem_does_not_merge(self):
        # Every file in a Calibre dump is "index_split_NNN": the stem means
        # nothing, so unlabelled files keep their own identity.
        items = [
            ("a", "index_split_000.xhtml", "Chapter One", "<h1>ONE</h1>" + PROSE),
            ("b", "index_split_001.xhtml", None, "<h1>TWO</h1>" + PROSE),
            ("c", "index_split_002.xhtml", None, "<h1>THREE</h1>" + PROSE),
            ("d", "index_split_003.xhtml", None, "<h1>FOUR</h1>" + PROSE),
            ("e", "index_split_004.xhtml", None, "<h1>FIVE</h1>" + PROSE),
        ]
        ok, out, files = _convert(items)
        self.assertTrue(ok)
        self.assertEqual(len(files), 5)


if __name__ == "__main__":
    unittest.main()
