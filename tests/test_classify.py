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
        for label in ["Afterword", "Appendix", "Glossary",
                      "Index", "Bibliography", "Notes",
                      "APPENDIX I: THE KINGS AND THEIR COURTS",
                      "Excerpt from A Dance with Dragons"]:
            self.assertEqual(
                _classify_item("x9", label, PROSE_BODY), "back_matter", label
            )

    def test_epilogue_is_its_own_class(self):
        self.assertEqual(_classify_item("x9", "Epilogue", PROSE_BODY), "epilogue")
        self.assertEqual(_classify_item("b03-epl", None, PROSE_BODY), "epilogue")

    def test_praise_and_ad_cards_are_skippable(self):
        self.assertEqual(
            _classify_item("x9", "PRAISE FOR GEORGE R. R. MARTIN", PROSE_BODY), "praise"
        )
        self.assertEqual(
            _classify_item("x9", "Other Books by This Author", PROSE_BODY), "also_by"
        )
        self.assertEqual(_classify_item("adc", None, PROSE_BODY), "also_by")


class TestPublisherPrefixedSpineIds(unittest.TestCase):
    """Random House IDs carry a book prefix: b02-app, b01-c01, b04-ata."""

    def test_prefix_is_ignored(self):
        cases = {
            "b02-app": "back_matter",
            "b03-app2": "back_matter",
            "b02-bm": "back_matter",
            "b01-prl": "prologue",
            "b01-c01": "chapter",
            "b04-ata": "about_the_author",
            "b04-qts": "also_by",
            "b01-cvi": "cover",
        }
        for item_id, expected in cases.items():
            self.assertEqual(
                _classify_item(item_id, None, PROSE_BODY), expected, item_id
            )


class TestAuthorNotes(unittest.TestCase):
    """Author's notes win over a chapter-shaped ID (c46) and go in a note file."""

    def test_note_labels(self):
        for item_id, label in [
            ("b03-fm1", "A NOTE ON CHRONOLOGY"),
            ("col1", "A Cavil on Chronology"),
            ("b04-c46", "MEANWHILE, BACK ON THE WALL . . ."),
            ("c12", "Author's Note"),
        ]:
            self.assertEqual(
                _classify_item(item_id, label, PROSE_BODY), "author_note", label
            )

    def test_note_like_chapter_titles_survive(self):
        self.assertEqual(
            _classify_item("c12", "A Note Left on the Table", PROSE_BODY), "chapter"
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
