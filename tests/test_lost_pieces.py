"""Ways a book used to lose something without saying so.

Most came from a code review on New Year's Eve 2026 by a reader who had never
seen the program run, and was right nearly every time.
"""

import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lxml import etree

from epub2docx import styles
from epub2docx.chapter_splitter import opens_in_capitals
from epub2docx.converter import convert_batch
from test_real_books import PROSE, BookTest, make_epub

LONG = PROSE * 4


def restyle(path, css, page_css=None):
    """Give every page of a test book a stylesheet."""
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["s.css"] = css.encode()
    files["c.opf"] = files["c.opf"].replace(
        b"</manifest>", b'<item id="css" href="s.css" media-type="text/css"/></manifest>')
    for name in files:
        if name.endswith(".xhtml"):
            files[name] = files[name].replace(
                b"<head>", b'<head><link rel="stylesheet" href="s.css"/>')
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


class TestStylesheets(BookTest):
    def convert_styled(self, body, css):
        make_epub(self.epub, [("Chapter 1", body + PROSE)])
        restyle(self.epub, css)
        from epub2docx.converter import convert_single_epub
        self.assertTrue(convert_single_epub(self.epub, ocr_enabled=False))
        return self.read()

    def test_italics_from_a_class(self):
        text = self.convert_styled(
            '<p>He <span class="it">thought so</span> and <em>meant it</em>.</p>',
            "@media amzn-mobi { .it { font-style: normal } } .it { font-style: italic }")
        self.assertIn("He *thought so* and *meant it*.", text)

    def test_italics_inside_an_italic_paragraph_stand_up_straight(self):
        text = self.convert_styled(
            '<p class="letter">Dear <em>Mother</em>, I am well.</p>',
            "p.letter { font-style: italic } p.letter em { font-style: normal }")
        self.assertIn("*Dear* Mother*, I am well.*", text)

    def test_a_container_passes_its_italics_down(self):
        text = self.convert_styled(
            '<div class="log">Loose words<p>Day one.</p></div><p>Plain.</p>',
            ".log { font: italic 1em serif }")
        self.assertIn("*Loose words*", text)
        self.assertIn("*Day one.*", text)
        self.assertIn("\nPlain.", text)

    def test_inline_style(self):
        text = self.convert_styled(
            '<p>The <span style="font-style: italic">Falcon</span> flew.</p>', "")
        self.assertIn("The *Falcon* flew.", text)

    def test_a_styled_drop_cap_is_still_one_word(self):
        text = self.convert_styled(
            '<p><span class="dc">T</span>HE NIGHT was cold.</p>'
            '<p><span class="dc">\u201cI</span> know.</p><p>A<b>CKNOWLEDGMENTS</b></p>'
            '<p><b>DRAMATIS</b> P<b>ERSONAE</b></p>',
            ".dc { font-weight: bold }")
        self.assertIn("\nTHE NIGHT was cold.", text)
        self.assertIn("\n\u201cI know.", text)
        self.assertIn("**ACKNOWLEDGMENTS**", text)
        self.assertIn("**DRAMATIS PERSONAE**", text)

    def test_italics_in_pieces_are_joined(self):
        text = self.convert_styled(
            '<p><i class="a">A true</i> <i class="a">artisan</i>. <i>So</i>, <i>rich</i>!</p>', "")
        self.assertIn("*A true artisan*. *So*, *rich*!", text)

    def test_selectors(self):
        body = etree.fromstring(
            '<body><div class="a"><p id="x"><span class="b c">t</span></p></div></body>')
        span = body.find(".//span")
        for css, italic in (("div.a > p .b", True), ("div > span", False), (".b.c", True),
                            (".b.d", False), ("#x span", True), ("p:hover span", False),
                            (".b { font-style: normal } span.b", True)):
            span.attrib.pop(styles.MARK, None)
            styles.mark_styles(body, styles.parse_css(css + " { font-style: italic }"))
            self.assertEqual("i" in span.get(styles.MARK, ""), italic, css)


class TestSkippedPages(BookTest):
    def names(self):
        return " | ".join(self.chapters())

    def test_a_chapter_sharing_a_file_with_its_part(self):
        self.convert([("Part One", "<h1>Part One</h1>" + LONG), ("Chapter 2", LONG),
                      ("Part of the Problem", LONG), ("Part Two", "<h1>Part Two</h1>"),
                      ("Chapter 4", LONG)])
        self.assertEqual(len(self.chapters()), 4)
        self.assertIn("Part of the Problem", self.names())
        self.assertNotIn("Part Two", self.names())

    def test_a_whole_book_called_title_page(self):
        self.assertTrue(self.convert([("Title Page", LONG)]))
        self.assertEqual(len(self.chapters()), 1)

    def test_a_one_line_chapter(self):
        fish = "<h2>Vardaman</h2><p>My mother is a fish.</p>"
        self.convert([("Darl", LONG), ("Vardaman", fish), ("Tull", LONG),
                      ("Test Book", "<p>Test Book. A novel, in three parts.</p>"),
                      ("Part the End", "<h2>Thirteen Years Later</h2><p>Dooku and Qui-Gon</p>")])
        self.assertEqual(len(self.chapters()), 3)
        self.assertIn("My mother is a fish.", self.read(self.chapters()[1]))

    def test_nothing_converted_is_a_problem(self):
        self.assertFalse(self.convert([("Copyright", "<p>Copyright 1999</p>")]))

    def test_an_opening_before_chapter_one(self):
        numbered = "".join(f"<p>{n}</p>" + PROSE * 30 for n in range(1, 5))
        for lead in ("<p>For Mum</p>", "<p>For Mum</p>" + PROSE * 10):
            self.convert([(None, lead + numbered)])
            self.assertEqual(len(self.chapters()), 5)
            self.assertEqual(self.chapters()[0], "00 - Front Matter.md")
            self.assertIn("For Mum", self.read())
            self.assertIn("Chapter 1", self.chapters()[1])

    def test_full_page_pictures(self):
        make_epub(self.epub, [(None, '<img src="cover.jpg"/>'), ("Map", '<img src="map.jpg"/>'),
                              (None, '<img src="logo.jpg"/>'), ("Chapter 1", LONG)])
        with zipfile.ZipFile(self.epub, "a") as z:
            for name, size in (("cover", 50_000), ("map", 40_000), ("logo", 900)):
                z.writestr(name + ".jpg", b"\xff\xd8\xff" + name.encode() * (size // 4))
        with zipfile.ZipFile(self.epub) as z:
            files = {n: z.read(n) for n in z.namelist()}
        files["c.opf"] = files["c.opf"].replace(b"</manifest>", b"".join(
            b'<item id="%s" href="%s.jpg" media-type="image/jpeg"/>' % (n, n)
            for n in (b"cover", b"map", b"logo")) + b"</manifest>")
        with zipfile.ZipFile(self.epub, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        from epub2docx.converter import convert_single_epub
        convert_single_epub(self.epub, ocr_enabled=False)
        self.assertEqual(self.chapters()[-1], "01 - Maps and Pictures.md")
        self.assertIn("## Map", self.read(self.chapters()[-1]))
        self.assertEqual(os.listdir(os.path.join(self.out, "Test Book images")), ["Map_01.jpg"])


class TestCapitals(unittest.TestCase):
    def test_openings(self):
        for text in ("JAINA PAID ATTENTION to her uncle as he", "A KNOCK AT the wooden door startled her",
                     "THE T-23 HAD never been so crowded, but"):
            self.assertTrue(opens_in_capitals(text), text)

    def test_not_openings(self):
        for text in ("HC-100 resembled a droid Ken had studied about",
                     "TIE fighters screamed over the ridge and away",
                     "CLICK!! The screen went black. It was the end",
                     "I AM", "I walked down to the river that morning"):
            self.assertFalse(opens_in_capitals(text), text)

    def test_headings_beat_capitals(self):
        from epub2docx.chapter_splitter import detect_chapters
        page = "".join(f"<h2>{t}</h2>" + "<p>text</p>" * 20
                       + "<p>THE END CAME and everyone ducked down again.</p>" + "<p>text</p>" * 9
                       for t in ("The Storm", "Landfall", "Old Friends", "Homeward"))
        self.assertEqual(detect_chapters(etree.fromstring(f"<body>{page}</body>"))[1], "headings")


class TestCancelling(BookTest):
    def test_cancelling_the_last_book_is_not_a_failure(self):
        make_epub(self.epub, [("Chapter 1", LONG), ("Chapter 2", LONG)])
        asked = []
        result = convert_batch(self.dir, ocr_enabled=False,
                               cancel_check=lambda: asked.append(1) or len(asked) > 2)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["failed"], 0)


if __name__ == "__main__":
    unittest.main()
