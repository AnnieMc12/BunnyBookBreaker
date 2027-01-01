"""Consumes DocOp objects and writes Markdown.

Same input as docx_writer — the walker's DocOp stream — rendered as plain
CommonMark: one blank line between paragraphs, *italic* / **bold** runs,
"> " block quotes, "- " list items, and "* * *" for scene breaks. Kept
deliberately minimal so the files read well raw and feed cleanly into
anything that consumes markdown.
"""

import re
from typing import List, Optional

from epub2docx.html_walker import (
    DocOp, AddHeading, StartParagraph, AddRun, AddSceneBreak, AddImage,
)

# Sentinel for a hard line break (<br>) inside a paragraph
_BREAK = "\x00"

# Characters that would be read as markdown inline syntax
_INLINE_SPECIALS = re.compile(r"([\\*_`])")

# A block that starts like a heading, quote, or list item
_BLOCK_START = re.compile(r"^(#{1,6}\s|>|[-+]\s)")

# …or like a numbered list. Only punctuation can be escaped in markdown, so
# the backslash goes before the dot ("1\\. "), never before the digit.
_NUMBERED_START = re.compile(r"^(\d{1,9})([.)]\s)")


def write_markdown(
    ops: List[DocOp],
    title: str,
    output_path: str,
    subtitle: Optional[str] = None,
):
    """Write a list of DocOp operations to a Markdown file.

    Args:
        ops: List of DocOp objects from the walker.
        title: The chapter title, written as the H1.
        output_path: Path to write the .md file.
        subtitle: Optional italic line under the title (book / chapter number).
    """
    lines = [f"# {_escape_inline(_collapse(title))}", ""]
    if subtitle:
        lines += [f"*{_escape_inline(_collapse(subtitle))}*", ""]
    lines += _render_ops(ops)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")


def append_to_markdown(ops: List[DocOp], output_path: str):
    """Append DocOp operations to an existing Markdown file.

    Used when an EPUB splits a chapter across HTML files and the tail
    belongs to the previous chapter.
    """
    body = "\n".join(_render_ops(ops)).rstrip()
    if not body:
        return
    with open(output_path, "a", encoding="utf-8") as f:
        f.write("\n" + body + "\n")


def _render_ops(ops: List[DocOp]) -> List[str]:
    """Turn the op stream into markdown lines (blocks separated by blanks)."""
    blocks: List[str] = []
    style: Optional[str] = None
    runs: List[AddRun] = []

    def flush():
        nonlocal style, runs
        if style is not None:
            block = _render_block(runs, style)
            if block:
                blocks.append(block)
        style, runs = None, []

    for op in ops:
        if isinstance(op, AddHeading):
            flush()
            text = _collapse(op.text)
            if text:
                level = min(op.level + 1, 6)  # the file's H1 is the chapter title
                blocks.append("#" * level + " " + _escape_inline(text))
        elif isinstance(op, AddImage):
            flush()
            blocks.extend(_render_image(op))
        elif isinstance(op, AddSceneBreak):
            flush()
            blocks.append("* * *")
        elif isinstance(op, StartParagraph):
            flush()
            style = op.style
        elif isinstance(op, AddRun):
            if style is None:
                style = "body_text"  # orphan run
            runs.append(op)
    flush()

    lines: List[str] = []
    for block in blocks:
        lines.append(block)
        lines.append("")
    return lines


def _render_image(op: AddImage) -> List[str]:
    """An image link, with its caption repeated as an italic line beneath.

    The caption lives in the alt text so the link still says what it shows
    when the file is read raw, and on its own line so it is searchable
    prose rather than link syntax.
    """
    if not op.relpath:
        return []
    caption = _collapse(op.caption)
    alt = caption.replace("[", "(").replace("]", ")") or "Illustration"
    blocks = [f"![{alt}]({_url_path(op.relpath)})"]
    if caption:
        blocks.append(f"*{_escape_inline(caption)}*")
    return blocks


def _url_path(relpath: str) -> str:
    """Percent-encode the characters that would break a markdown link."""
    out = []
    for ch in relpath:
        if ch == " ":
            out.append("%20")
        elif ch in "()<>\"'":
            out.append("%%%02X" % ord(ch))
        else:
            out.append(ch)
    return "".join(out)


def _render_block(runs: List[AddRun], style: str) -> str:
    """Render one paragraph's runs according to its semantic style."""
    if style in ("heading", "author_heading"):
        # Headings are rendered from plain text: emphasis inside a heading
        # is publisher styling, not meaning.
        text = _collapse("".join(r.text for r in runs if r.text != "\n"))
        if not text:
            return ""
        marker = "##" if style == "heading" else "###"
        return f"{marker} {_escape_inline(text)}"

    text = _render_runs(runs)
    if not text:
        return ""

    if style == "block_quote":
        return "\n".join("> " + line if line else ">" for line in text.split("\n"))
    if style == "list_item":
        first, *rest = text.split("\n")
        if first.lstrip("\\").startswith(("—", "–", "-")):
            # The publisher already used a dash as the bullet ("— his wife,
            # QUEEN CERSEI"); a second marker would just read "- — his wife".
            return text
        return "\n".join(["- " + first] + ["  " + line for line in rest])
    return text


def _render_runs(runs: List[AddRun]) -> str:
    """Merge adjacent same-format runs, then emit them with emphasis marks."""
    # A plain space between two italic pieces is a seam in the publisher's
    # markup: *A true* *artisan* is one phrase.
    for i in range(1, len(runs) - 1):
        before, gap, after = runs[i - 1:i + 2]
        if (gap.text and gap.text != "\n" and not gap.text.strip()
                and "\n" not in (before.text, after.text)
                and (before.bold, before.italic) == (after.bold, after.italic)):
            runs = runs[:i] + [AddRun(gap.text, before.bold, before.italic)] + runs[i + 1:]

    merged: List[list] = []  # [text, bold, italic]
    for r in runs:
        if r.text == "\n":
            merged.append([_BREAK, False, False])
            continue
        if not r.text:
            continue
        text = re.sub(r"\s+", " ", r.text)  # HTML whitespace collapse
        if (
            merged
            and merged[-1][0] != _BREAK
            and merged[-1][1] == r.bold
            and merged[-1][2] == r.italic
        ):
            merged[-1][0] += text
        else:
            merged.append([text, r.bold, r.italic])

    pieces: List[str] = []
    for text, bold, italic in merged:
        if text == _BREAK:
            pieces.append(_BREAK)
            continue
        core = text.strip()
        if not core:
            pieces.append(" ")
            continue
        lead = text[: len(text) - len(text.lstrip())]
        trail = text[len(text.rstrip()):]
        core = _escape_inline(core)
        if bold and italic:
            core = f"***{core}***"
        elif bold:
            core = f"**{core}**"
        elif italic:
            core = f"*{core}*"
        pieces.append(lead + core + trail)

    text = "".join(pieces)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(rf" *{_BREAK} *", "  \n", text).strip()
    # Collapse runs of breaks / breaks at the edges
    text = re.sub(r"(  \n)+$", "", text).lstrip()
    if text[:1].isdigit():
        text = _NUMBERED_START.sub(r"\1\\\2", text)
    elif _BLOCK_START.match(text):
        text = "\\" + text
    return text


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _escape_inline(text: str) -> str:
    return _INLINE_SPECIALS.sub(r"\\\1", text)
