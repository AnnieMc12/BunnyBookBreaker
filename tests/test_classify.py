"""Tests for spine-item classification (epub_parser._classify_item)."""

import unittest

from epub2docx.epub_parser import _classify_item
from epub2docx.constants import FRONT_MATTER_KEYWORDS, BACK_MATTER_KEYWORDS

# A body long enough to not trip the short-content heuristics
PROSE_BODY = ("<html><body><p>" + "word " * 60 + "</p></body></html>").encode()


class TestChapterTitlesSurvive(unittest.TestCase):
    """Labels that merely contain a keyword are real chapters, not matter."""

    def test_keyword_inside_title_is_chapter(self):
        for label in [
            "Contents of the Vault",
            "The Deep",
            "Deep Water",
            "Notes from Underground",
            "Index Case",
            "A Deadly Preface",
            "The Introduction of Mr. Pratt",
            "Introduction and Notes on the Preface",
            "Acknowledgements, Index, and Also by the Author",
        ]:
            self.assertEqual(
                _classify_item("x9", label, PROSE_BODY), "chapter", label
            )


class TestRealMatterStillClassified(unittest.TestCase):
    def test_front_matter_labels(self):
        cases = {
            "Dedication": "dedication",
            "Epigraph": "epigraph",
            "Prologue": "prologue",
            "Introduction": "introduction",
            "Intro": "introduction",
            "Foreword": "foreword",
            "Preface": "preface",
            "Acknowledgments": "acknowledgments",
            "Acknowledgements": "acknowledgments",
            "Copyright": "copyright",
            "Copyright Page": "copyright",
            "Title Page": "title_page",
            "Table of Contents": "toc",
            "Contents": "toc",
            "About the Author": "about_the_author",
            "Also by Jane Doe": "also_by",
        }
        for label, expected in cases.items():
            self.assertEqual(
                _classify_item("x9", label, PROSE_BODY), expected, label
            )

    def test_back_matter_labels(self):
        for label in ["Epilogue", "Afterword", "Appendix", "Glossary",
                      "Index", "Bibliography", "Notes"]:
            self.assertEqual(
                _classify_item("x9", label, PROSE_BODY), "back_matter", label
            )


class TestDeterminism(unittest.TestCase):
    def test_keyword_tables_are_ordered(self):
        # Sets made classification depend on per-process hash randomization;
        # the tables must stay ordered sequences.
        self.assertIsInstance(FRONT_MATTER_KEYWORDS, list)
        self.assertIsInstance(BACK_MATTER_KEYWORDS, list)


class TestPartDividerSpineIds(unittest.TestCase):
    """'p1'-style spine IDs must not skip contentful chapters (2.4)."""

    def test_contentful_p_id_is_chapter(self):
        self.assertEqual(_classify_item("p12", None, PROSE_BODY), "chapter")

    def test_part_label_still_divider(self):
        self.assertEqual(
            _classify_item("p1", "Part One", PROSE_BODY), "part_divider"
        )

    def test_short_body_still_skipped(self):
        tiny = b"<html><body><p>PART ONE</p></body></html>"
        self.assertIn(
            _classify_item("p1", None, tiny), ("image_only", "half_title")
        )


if __name__ == "__main__":
    unittest.main()
