"""End-to-end tests: build small EPUBs, convert them, read what comes out.

Each of these is a way a real book went wrong.
"""

import contextlib
import io
import os
import tempfile
import unittest
import warnings
import zipfile

from epub2docx import cli
from epub2docx.chapter_splitter import detect_chapters, parse_chapter_marker
from epub2docx.converter import convert_single_epub
from epub2docx.previous import PREVIOUS_FOLDER

warnings.filterwarnings("ignore")

PROSE = "<p>" + "The quick brown fox jumped over the lazy dog. " * 12 + "</p>"


def make_epub(path, pages, title="Test Book"):
    """pages: list of (toc label or None, body html or raw page bytes)."""
    ids = [f"p{i:02d}" for i in range(1, len(pages) + 1)]
    manifest = "".join(
        f'<item id="{i}" href="{i}.xhtml" media-type="application/xhtml+xml"/>'
        for i in ids)
    spine = "".join(f'<itemref idref="{i}"/>' for i in ids)
    nav = "".join(
        f'<navPoint id="n{i}" playOrder="{n}"><navLabel><text>{label}</text>'
        f'</navLabel><content src="{i}.xhtml"/></navPoint>'
        for n, (i, (label, _)) in enumerate(zip(ids, pages), 1) if label)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:'
                   'xmlns:container"><rootfiles><rootfile full-path="c.opf" '
                   'media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("c.opf",
                   '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
                   'unique-identifier="i"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   f'<dc:title>{title}</dc:title><dc:identifier id="i">x</dc:identifier>'
                   '<dc:language>en</dc:language></metadata><manifest>'
                   '<item id="ncx" href="t.ncx" media-type="application/x-dtbncx+xml"/>'
                   f'{manifest}</manifest><spine toc="ncx">{spine}</spine></package>')
        z.writestr("t.ncx",
                   '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                   f'<navMap>{nav}</navMap></ncx>')
        for i, (_, page) in zip(ids, pages):
            if isinstance(page, str):
                page = ('<html xmlns="http://www.w3.org/1999/xhtml"><head><title/></head>'
                        f'<body>{page}</body></html>').encode("utf-8")
            z.writestr(f"{i}.xhtml", page)


class BookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.epub = os.path.join(self.dir, "Book.epub")
        self.out = os.path.join(self.dir, "Book")

    def convert(self, pages, **kw):
        make_epub(self.epub, pages)
        return convert_single_epub(self.epub, ocr_enabled=False, **kw)

    def chapters(self):
        return sorted(f for f in os.listdir(self.out) if f.endswith(".md"))

    def read(self, name=None):
        with open(os.path.join(self.out, name or self.chapters()[0]),
                  encoding="utf-8") as f:
            return f.read()


class TestText(BookTest):
    def test_comments_neither_crash_nor_leak(self):
        page = "<!-- top -->" + PROSE + "<p>Before<!-- NOTE TO SETTER --> after.</p>"
        self.assertTrue(self.convert([("Chapter 1", page)] * 3))
        self.assertIn("Before after.", self.read())
        self.assertNotIn("NOTE", self.read())

    def test_styled_pieces_of_a_word_stay_together(self):
        page = "<p><b>T</b><span>hey ran.</span></p><p><span>W</span><span>hen</span></p>"
        self.convert([("One Thing", page + PROSE)])
        self.assertIn("They ran.", self.read())
        self.assertIn("When", self.read())

    def test_loose_text_beside_paragraphs_survives(self):
        self.convert([("One Thing",
                       f"<div>He said <i>never</i> again.{PROSE}Then he left.</div>")])
        self.assertIn("He said *never* again.", self.read())
        self.assertIn("Then he left.", self.read())

    def test_rule_is_a_scene_break(self):
        self.convert([("One Thing", f"<hr/>{PROSE}<hr/><hr/>{PROSE}<hr/>")])
        self.assertEqual(self.read().count("* * *"), 1)

    def test_numbered_line_is_escaped_properly(self):
        self.convert([("One Thing", "<p>1. Look at the map.</p>" + PROSE)])
        self.assertIn("1\\. Look at the map.", self.read())

    def test_self_closing_anchor_does_not_swallow_the_page(self):
        self.convert([("One Thing", '<p><a id="x"/>Opening line.</p>' + PROSE)])
        self.assertIn("Opening line.", self.read())

    def test_old_windows_encoding(self):
        page = ("<html><body><p>He said \x93don\x92t\x94 \x97 twice.</p>"
                + PROSE + "</body></html>").encode("latin-1")
        self.convert([("One Thing", page)])
        self.assertIn("He said \u201cdon\u2019t\u201d \u2014 twice.", self.read())


class TestBrokenContents(BookTest):
    def test_unreadable_table_of_contents(self):
        from unittest import mock
        from epub2docx import epub_parser
        real = epub_parser.epub.read_epub

        def picky(path, options=None):
            if not (options or {}).get("ignore_ncx"):
                raise IndexError("list index out of range")
            return real(path, options)

        with mock.patch.object(epub_parser.epub, "read_epub", picky):
            self.assertTrue(self.convert([(None, PROSE)] * 3))
        self.assertEqual(len(self.chapters()), 3)


class TestNumberedChapters(BookTest):
    def page(self, numbers, per=10):
        return "".join(
            f"<p>{n}</p>" + "".join(
                f"<p>Words for {n}, line {i}.</p>" for i in range(per))
            for n in numbers)

    def test_bare_numbers_split_the_book(self):
        self.convert([(None, self.page(range(1, 11)))])
        names = self.chapters()
        self.assertEqual(len(names), 10)
        self.assertEqual(names[6], "06 - Chapter 7.md")
        text = self.read(names[6])
        self.assertIn("Words for 7, line 0.", text)
        self.assertNotIn("Words for 8", text)
        self.assertNotIn("\n7\n", text)      # the marker became the title

    def test_printed_number_wins_over_a_missing_one(self):
        self.convert([(None, self.page([1, 2, 4, 5, 6, 7, 8, 9]))])
        self.assertIn("02 - Chapter 4.md", self.chapters())

    def test_second_file_carries_on(self):
        self.convert([(None, self.page(range(1, 9))),
                      (None, "<p>End of eight.</p>" + self.page(range(9, 17)))])
        self.assertEqual(len(self.chapters()), 16)
        self.assertIn("End of eight.", self.read("07 - Chapter 8.md"))

    def test_book_calibre_cut_in_half(self):
        # Both halves share a stem, which used to mean "glue the second on"
        make_epub(self.epub, [(None, self.page(range(1, 9))),
                              (None, "<p>End of eight.</p>" + self.page(range(9, 17)))])
        fixed = self.epub + ".tmp"
        with zipfile.ZipFile(self.epub) as a, zipfile.ZipFile(fixed, "w") as b:
            for name in a.namelist():
                data = a.read(name)
                for n in (1, 2):
                    old, new = f"p{n:02d}.xhtml", f"whole_split_{n:03d}.xhtml"
                    name = name.replace(old, new)
                    data = data.replace(f'"{old}"'.encode(), f'"{new}"'.encode())
                b.writestr(name, data)
        os.replace(fixed, self.epub)
        convert_single_epub(self.epub, ocr_enabled=False)
        self.assertEqual(len(self.chapters()), 16)
        self.assertIn("End of eight.", self.read("07 - Chapter 8.md"))

    def test_contents_list_is_not_chapters(self):
        from lxml import etree
        body = etree.fromstring(
            "<body>" + "".join(f"<p>{n}</p>" for n in range(1, 30))
            + "".join(f"<p>prose {i} goes on.</p>" for i in range(90)) + "</body>")
        self.assertIsNone(detect_chapters(body))

    def test_reading_markers(self):
        for text, want in (("7", (7, None)), ("VII", (7, None)), ("XL", (40, None)),
                           ("Twenty-One", (21, None)), ("Chapter 3.", (3, None)),
                           ("Chapter Four: The Hunt", (4, "The Hunt")),
                           ("I am seven", (None, None)), ("1138 men", (None, None)),
                           ("mix", (None, None)), ("", (None, None))):
            self.assertEqual(parse_chapter_marker(text), want, text)


class TestNothingIsLost(BookTest):
    def book(self, word):
        return [(f"{word} {i}", PROSE) for i in range(1, 13)]

    def set_aside(self):
        root = os.path.join(self.out, PREVIOUS_FOLDER)
        return [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs]

    def test_the_epub_is_still_there(self):
        self.convert(self.book("Old"))
        self.assertTrue(os.path.exists(self.epub))
        self.assertFalse(hasattr(cli.build_parser().parse_args(["x"]), "delete_original"))

    def test_renamed_chapters_do_not_pile_up(self):
        self.convert(self.book("Old"))
        self.convert(self.book("New"))
        self.assertEqual(len(self.chapters()), 12)
        self.assertTrue(all("New" in n for n in self.chapters()))
        self.assertEqual(sum("Old" in p for p in self.set_aside()), 12)

    def test_edited_chapter_is_kept(self):
        self.convert(self.book("Old"))
        name = self.chapters()[3]
        with open(os.path.join(self.out, name), "a", encoding="utf-8") as f:
            f.write("my own note")
        self.convert(self.book("Old"))
        self.assertNotIn("my own note", self.read(name))
        kept = [p for p in self.set_aside() if os.path.basename(p) == name]
        self.assertEqual(len(kept), 1)
        with open(kept[0], encoding="utf-8") as f:
            self.assertIn("my own note", f.read())

    def test_same_again_leaves_no_clutter(self):
        self.convert(self.book("Old"))
        self.convert(self.book("Old"))
        self.assertFalse(os.path.exists(os.path.join(self.out, PREVIOUS_FOLDER)))

    def test_readers_own_files_are_not_touched(self):
        self.convert(self.book("Old"))
        mine = os.path.join(self.out, "my notes.md")
        with open(mine, "w") as f:
            f.write("hands off")
        self.convert(self.book("New"))
        self.assertTrue(os.path.exists(mine))


class TestBatch(BookTest):
    def test_one_bad_book_does_not_stop_the_rest(self):
        with open(os.path.join(self.dir, "A bad.epub"), "wb") as f:
            f.write(b"not a zip")
        for n in ("B", "C"):
            make_epub(os.path.join(self.dir, n + ".epub"), [("One", PROSE)])
        real = cli.convert_single_epub

        def fragile(path, **kw):
            if "B" in os.path.basename(path):
                raise TypeError("surprise")
            return real(path, **kw)

        out = io.StringIO()
        cli.convert_single_epub = fragile
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = cli.main(["-q", self.dir])
        finally:
            cli.convert_single_epub = real
        self.assertEqual(code, 1)
        self.assertTrue(os.path.isdir(os.path.join(self.dir, "C")))
        self.assertIn("needs a look: B.epub", out.getvalue())
        self.assertIn("1/3 succeeded", out.getvalue())


if __name__ == "__main__":
    unittest.main()
