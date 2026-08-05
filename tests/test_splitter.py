"""Tests for chapter_splitter.split_body structure preservation (1.5)."""

import unittest

from lxml import etree

from epub2docx.chapter_splitter import split_body, _get_block_elements
from epub2docx.html_walker import walk_body, AddRun


def _text_of(ops) -> str:
    return "".join(op.text for op in ops if isinstance(op, AddRun))


def _chapter_html(n: int) -> str:
    paras = "".join(f"<p>Chapter {n} paragraph {i}.</p>" for i in range(10))
    return f"<div class='chap'><h2>Chapter {n}</h2>{paras}<ul><li>note {n}</li></ul></div>"


class TestSplitPreservesStructure(unittest.TestCase):
    def test_wrappers_survive_when_breaks_align(self):
        # Three chapter divs inside one wrapper div: breaks fall on
        # child boundaries, so the slice path must keep the <ul> that the
        # old flat copy dropped.
        body = etree.fromstring(
            "<body><div>"
            + _chapter_html(1) + _chapter_html(2) + _chapter_html(3)
            + "</div></body>"
        )
        blocks = _get_block_elements(body)
        breaks = [i for i, b in enumerate(blocks)
                  if (b.tag.split('}')[-1]) == "h2"]
        subs = split_body(body, breaks)
        self.assertEqual(len(subs), 3)
        for n, sub in enumerate(subs, start=1):
            text = _text_of(walk_body(sub.elements)[0])
            self.assertIn(f"Chapter {n} paragraph 0.", text)
            self.assertIn(f"note {n}", text)          # list item preserved
            self.assertNotIn(f"note {n + 1}", text)   # no bleed-over

    def test_misaligned_breaks_fall_back_without_duplication(self):
        # All paragraphs directly inside one div — breaks land mid-child,
        # so the splitter must fall back to the flat copy.
        paras = "".join(
            f"<p>CHAPTER OPENING {n} continues with plenty of prose here.</p>"
            + "".join(f"<p>Body {n}-{i}.</p>" for i in range(9))
            for n in range(3)
        )
        body = etree.fromstring(f"<body>{paras}</body>")
        breaks = [0, 10, 20]
        subs = split_body(body, breaks)
        self.assertEqual(len(subs), 3)
        for n, sub in enumerate(subs):
            text = _text_of(walk_body(sub.elements)[0])
            self.assertIn(f"CHAPTER OPENING {n}", text)
            self.assertEqual(sub.paragraph_count, 10)
            for other in range(3):
                if other != n:
                    self.assertNotIn(f"CHAPTER OPENING {other}", text)


if __name__ == "__main__":
    unittest.main()
