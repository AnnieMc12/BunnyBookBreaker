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


class TestWalkBodyCoverage(unittest.TestCase):
    """Non-<p> block content must not vanish (review item 1.4)."""

    def test_loose_div_text(self):
        ops = walk_body(_body("<div>Loose text in a div.</div>"))[0]
        self.assertIn("Loose text in a div.", _text_of(ops))

    def test_list_items(self):
        ops = walk_body(_body(
            "<ul><li>First item</li><li>Second item</li></ul>"
        ))[0]
        text = _text_of(ops)
        self.assertIn("First item", text)
        self.assertIn("Second item", text)
        styles = [o.style for o in ops if isinstance(o, StartParagraph)]
        self.assertEqual(styles, ["list_item", "list_item"])

    def test_blockquote(self):
        ops = walk_body(_body("<blockquote>A quoted line.</blockquote>"))[0]
        self.assertIn("A quoted line.", _text_of(ops))
        styles = [o.style for o in ops if isinstance(o, StartParagraph)]
        self.assertEqual(styles, ["block_quote"])

    def test_blockquote_with_paragraphs(self):
        ops = walk_body(_body(
            "<blockquote><p>First quoted.</p><p>Second quoted.</p></blockquote>"
        ))[0]
        self.assertIn("First quoted.", _text_of(ops))
        styles = [o.style for o in ops if isinstance(o, StartParagraph)]
        self.assertEqual(styles, ["block_quote", "block_quote"])

    def test_nested_div_paragraphs(self):
        ops = walk_body(_body(
            "<div><div><p>Nested prose.</p></div></div>"
        ))[0]
        self.assertIn("Nested prose.", _text_of(ops))

    def test_table_cells_flattened(self):
        ops = walk_body(_body(
            "<table><tr><td>Cell one</td><td><p>Cell two</p></td></tr></table>"
        ))[0]
        text = _text_of(ops)
        self.assertIn("Cell one", text)
        self.assertIn("Cell two", text)

    def test_unhandled_tag_with_text_is_reported(self):
        _, _, unhandled = walk_body(_body(
            "<video>fallback text inside unknown block</video>"
        ))
        self.assertIn("video", unhandled)

    def test_namespaced_elements(self):
        body = etree.fromstring(
            '<body xmlns="http://www.w3.org/1999/xhtml">'
            "<div><p>Namespaced prose.</p></div></body>"
        )
        self.assertIn("Namespaced prose.", _text_of(walk_body(body)[0]))


if __name__ == "__main__":
    unittest.main()
