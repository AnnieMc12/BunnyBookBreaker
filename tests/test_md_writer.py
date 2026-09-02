"""Tests for the Markdown writer and the walker's drop-cap handling."""

import os
import tempfile
import unittest

from lxml import etree

from epub2docx.html_walker import (
    walk_body, AddHeading, StartParagraph, AddRun, AddSceneBreak,
)
from epub2docx.md_writer import write_markdown, append_to_markdown, _render_ops


def _md(ops):
    return "\n".join(_render_ops(ops)).rstrip()


class TestRuns(unittest.TestCase):
    def test_italic_and_bold(self):
        ops = [StartParagraph(), AddRun(text="Her head "), AddRun(text="felt", italic=True),
               AddRun(text=" lumpy, "), AddRun(text="very", bold=True), AddRun(text=".")]
        self.assertEqual(_md(ops), "Her head *felt* lumpy, **very**.")

    def test_whitespace_moves_outside_markers(self):
        ops = [StartParagraph(), AddRun(text="hold still, "), AddRun(text="boy. ", italic=True),
               AddRun(text="Now")]
        self.assertEqual(_md(ops), "hold still, *boy.* Now")

    def test_adjacent_same_format_runs_merge(self):
        ops = [StartParagraph(), AddRun(text="T"), AddRun(text="he morning")]
        self.assertEqual(_md(ops), "The morning")

    def test_html_whitespace_collapses(self):
        ops = [StartParagraph(), AddRun(text="OTHER HOUSES GREAT \n    AND SMALL")]
        self.assertEqual(_md(ops), "OTHER HOUSES GREAT AND SMALL")

    def test_line_break(self):
        ops = [StartParagraph(), AddRun(text="line one"), AddRun(text="\n"), AddRun(text="line two")]
        self.assertEqual(_md(ops), "line one  \nline two")

    def test_specials_escaped(self):
        ops = [StartParagraph(), AddRun(text="a * b _ c")]
        self.assertEqual(_md(ops), "a \\* b \\_ c")

    def test_block_start_escaped(self):
        ops = [StartParagraph(), AddRun(text="# not a heading")]
        self.assertEqual(_md(ops), "\\# not a heading")


class TestBlocks(unittest.TestCase):
    def test_paragraphs_separated_by_blank_line(self):
        ops = [StartParagraph(), AddRun(text="one"), StartParagraph(), AddRun(text="two")]
        self.assertEqual(_md(ops), "one\n\ntwo")

    def test_heading_levels_shift_under_title(self):
        ops = [AddHeading(text="HOUSE STARK", level=2)]
        self.assertEqual(_md(ops), "### HOUSE STARK")

    def test_heading_styled_paragraph(self):
        ops = [StartParagraph(style="heading"), AddRun(text="THE KINGS", bold=True)]
        self.assertEqual(_md(ops), "## THE KINGS")

    def test_scene_break(self):
        ops = [StartParagraph(), AddRun(text="a"), AddSceneBreak(), StartParagraph(), AddRun(text="b")]
        self.assertEqual(_md(ops), "a\n\n* * *\n\nb")

    def test_block_quote_and_list(self):
        ops = [StartParagraph(style="block_quote"), AddRun(text="quoted"),
               StartParagraph(style="list_item"), AddRun(text="item"),
               StartParagraph(style="list_item"), AddRun(text="— his wife, QUEEN CERSEI,")]
        self.assertEqual(_md(ops), "> quoted\n\n- item\n\n— his wife, QUEEN CERSEI,")


class TestFiles(unittest.TestCase):
    def test_write_and_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.md")
            write_markdown([StartParagraph(), AddRun(text="body")], "Bran I", path,
                           subtitle="A Game of Thrones — Chapter 1")
            append_to_markdown([StartParagraph(), AddRun(text="tail")], path)
            with open(path, encoding="utf-8") as f:
                text = f.read()
        self.assertEqual(
            text, "# Bran I\n\n*A Game of Thrones — Chapter 1*\n\nbody\n\ntail\n"
        )


class TestDropCaps(unittest.TestCase):
    def _runs(self, html):
        body = etree.fromstring(f"<body>{html}</body>")
        ops, _, _ = walk_body(body)
        return [op for op in ops if isinstance(op, AddRun)]

    def test_bold_big_first_letter_is_plain(self):
        runs = self._runs("<p><strong><big><big>T</big></big></strong>hey traveled.</p>")
        self.assertFalse(runs[0].bold)
        self.assertEqual("".join(r.text for r in runs), "They traveled.")

    def test_real_bold_letter_kept(self):
        runs = self._runs("<p><strong>A</strong> is for apple.</p>")
        self.assertTrue(runs[0].bold)


if __name__ == "__main__":
    unittest.main()
