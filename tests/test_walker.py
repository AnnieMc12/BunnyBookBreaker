"""Tests for html_walker (walk_body and helpers)."""

import unittest

from lxml import etree

from epub2docx.html_walker import (
    _has_only_image, walk_body, AddHeading, AddRun, StartParagraph,
)


def _body(html: str):
    return etree.fromstring(f"<body>{html}</body>")


def _text_of(ops) -> str:
    return "".join(op.text for op in ops if isinstance(op, AddRun))


class TestHasOnlyImage(unittest.TestCase):
    def test_text_plus_image_is_not_image_only(self):
        p = etree.fromstring(
            '<p><span>A full paragraph of real prose that should survive.'
            '</span><img src="x.png"/></p>'
        )
        self.assertFalse(_has_only_image(p))

    def test_tail_text_counts(self):
        p = etree.fromstring('<p><img src="x.png"/>caption after image</p>')
        self.assertFalse(_has_only_image(p))

    def test_bare_image_is_image_only(self):
        p = etree.fromstring('<p><a href="#"><img src="x.png"/></a> </p>')
        self.assertTrue(_has_only_image(p))

    def test_no_image_is_false(self):
        p = etree.fromstring("<p>just text</p>")
        self.assertFalse(_has_only_image(p))


class TestWalkBodyKeepsProse(unittest.TestCase):
    def test_paragraph_with_inline_image_survives(self):
        ops = walk_body(_body(
            '<p><span>Real prose here.</span><img src="orn.png"/></p>'
        ))[0]
        self.assertIn("Real prose here.", _text_of(ops))

    def test_plain_paragraphs_and_headings(self):
        ops = walk_body(_body("<h1>Chapter 1</h1><p>Once upon a time.</p>"))[0]
        self.assertEqual(
            [type(o) for o in ops], [AddHeading, StartParagraph, AddRun]
        )


if __name__ == "__main__":
    unittest.main()
