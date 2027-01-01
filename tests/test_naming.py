"""Tests for title casing, POV ordinals, NCX label precedence, and title dedupe."""

import unittest

from epub2docx.converter import (
    smart_title_case, to_roman, sanitize_filename, _strip_leading_title,
)
from epub2docx.epub_parser import _build_ncx_labels
from epub2docx.html_walker import AddHeading, StartParagraph, AddRun


class TestSmartTitleCase(unittest.TestCase):
    def test_all_caps_labels(self):
        cases = {
            "BRAN": "Bran",
            "THE KRAKEN’S DAUGHTER": "The Kraken’s Daughter",
            "CAT OF THE CANALS": "Cat of the Canals",
            "A NOTE ON CHRONOLOGY": "A Note on Chronology",
            "APPENDIX IV: BEYOND THE NARROW SEA": "Appendix IV: Beyond the Narrow Sea",
            "APPENDIX: THE KINGS AND THEIR COURTS": "Appendix: The Kings and Their Courts",
            "THE WILDLINGS, OR THE FREE FOLK": "The Wildlings, or the Free Folk",
            "KING-BEYOND-THE-WALL": "King-Beyond-The-Wall",
        }
        for raw, expected in cases.items():
            self.assertEqual(smart_title_case(raw), expected, raw)

    def test_mixed_case_left_alone(self):
        for label in ["The Merchant’s Man", "A Cavil on Chronology", "Tyrion",
                      "Chapter 12", "House Arryn"]:
            self.assertEqual(smart_title_case(label), label)

    def test_mostly_caps_still_cased(self):
        # A stray lowercase article does not disqualify a caps label
        self.assertEqual(
            smart_title_case("the WILDLINGS, or THE FREE FOLK"),
            "The Wildlings, or the Free Folk",
        )


class TestRoman(unittest.TestCase):
    def test_sequence(self):
        self.assertEqual(
            [to_roman(n) for n in range(1, 16)],
            ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
             "XI", "XII", "XIII", "XIV", "XV"],
        )


class TestSanitizeFilename(unittest.TestCase):
    def test_colon_becomes_dash(self):
        self.assertEqual(
            sanitize_filename("Appendix I: The Kings"), "Appendix I - The Kings"
        )

    def test_trailing_dots_and_spaces_dropped(self):
        self.assertEqual(
            sanitize_filename("Meanwhile, Back on the Wall . . ."),
            "Meanwhile, Back on the Wall",
        )


class TestNcxFirstWins(unittest.TestCase):
    """Nested TOC entries into the same file must not rename the parent."""

    class _Link:
        def __init__(self, title, href):
            self.title, self.href = title, href

    class _Book:
        def __init__(self, toc):
            self.toc = toc

    def test_parent_label_kept(self):
        L = self._Link
        toc = [
            L("BRAN", "c01.htm"),
            (L("APPENDIX", "app.htm"), [
                L("HOUSE STARK", "app.htm#rh1"),
                L("THE OLD DYNASTY", "app.htm#rh9"),
            ]),
        ]
        labels, second = _build_ncx_labels(self._Book(toc))
        self.assertEqual(second, {"app.htm": "HOUSE STARK"})
        self.assertEqual(labels["app.htm"], "APPENDIX")
        self.assertEqual(labels["c01.htm"], "BRAN")


class TestStripLeadingTitle(unittest.TestCase):
    def test_heading_tag_duplicate_dropped(self):
        ops = [AddHeading(text="BRAN", level=1), StartParagraph(), AddRun(text="The morning")]
        self.assertEqual(_strip_leading_title(ops, ("BRAN", "Bran I")), ops[1:])

    def test_heading_styled_paragraph_dropped(self):
        ops = [StartParagraph(style="heading"), AddRun(text="ARYA", bold=True),
               StartParagraph(), AddRun(text="At Winterfell")]
        self.assertEqual(_strip_leading_title(ops, ("ARYA",)), ops[2:])

    def test_unrelated_heading_kept(self):
        ops = [AddHeading(text="HOUSE STARK", level=2), StartParagraph(), AddRun(text="x")]
        self.assertEqual(_strip_leading_title(ops, ("Appendix",)), ops)


if __name__ == "__main__":
    unittest.main()
