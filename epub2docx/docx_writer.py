"""Consumes DocOp objects and writes a python-docx Document."""

import logging
import os

from docx import Document
from docx.shared import Pt, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH

from epub2docx.html_walker import (
    DocOp, AddHeading, StartParagraph, AddRun, AddSceneBreak, AddImage,
)
from typing import List

logger = logging.getLogger(__name__)

# Widest an embedded illustration is allowed to print
_IMAGE_WIDTH = Inches(5.5)


def write_docx(ops: List[DocOp], title: str, output_path: str):
    """Write a list of DocOp operations to a DOCX file.

    Args:
        ops: List of DocOp objects from the walker.
        title: The document/chapter title (used as Heading 1).
        output_path: Path to write the .docx file.
    """
    doc = Document()

    # Set default font
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)

    # Add document title
    heading = doc.add_heading(title, level=1)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER

    _write_ops(doc, ops, os.path.dirname(os.path.abspath(output_path)))
    doc.save(output_path)


def append_to_docx(ops: List[DocOp], output_path: str):
    """Append additional DocOp operations to an existing DOCX file.

    Used when an EPUB splits a chapter across multiple HTML files and
    the converter needs to add the continuation to the already-written
    chapter file.

    Args:
        ops: List of DocOp objects to append.
        output_path: Path to the existing .docx file.
    """
    doc = Document(output_path)
    _write_ops(doc, ops, os.path.dirname(os.path.abspath(output_path)))
    doc.save(output_path)


def _write_ops(doc, ops: List[DocOp], base_dir: str = ""):
    """Apply a list of DocOp operations to an open Document.

    Args:
        doc: An open python-docx Document.
        ops: The walker's op stream.
        base_dir: Folder the image relpaths resolve against — the same
            folder the .docx is written into, since the images folder is
            its sibling.
    """
    current_para = None

    for op in ops:
        if isinstance(op, AddHeading):
            p = doc.add_heading(op.text, level=op.level)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            current_para = None

        elif isinstance(op, AddImage):
            _add_image(doc, op, base_dir)
            current_para = None

        elif isinstance(op, AddSceneBreak):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.add_run("* * *")
            p.paragraph_format.space_before = Pt(12)
            p.paragraph_format.space_after = Pt(12)
            current_para = None

        elif isinstance(op, StartParagraph):
            current_para = _new_paragraph(doc, op.style)

        elif isinstance(op, AddRun):
            if current_para is None:
                # Orphan run - create a default paragraph
                current_para = _new_paragraph(doc, "body_text")

            if op.text == "\n":
                current_para.add_run("\n")
            elif op.text:
                run = current_para.add_run(op.text)
                if op.italic:
                    run.font.italic = True
                if op.bold:
                    run.font.bold = True


def _add_image(doc, op: AddImage, base_dir: str):
    """Embed an illustration, falling back to its caption if it won't load."""
    path = os.path.join(base_dir, *op.relpath.split("/")) if op.relpath else ""
    placed = False
    if path and os.path.exists(path):
        try:
            doc.add_picture(path, width=_IMAGE_WIDTH)
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            placed = True
        except Exception as e:  # unsupported format, corrupt bytes
            logger.warning("Could not embed %s: %s", path, e)
    if op.caption:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(op.caption if placed else f"[Illustration] {op.caption}")
        run.font.italic = True
        run.font.size = Pt(10)
        p.paragraph_format.space_after = Pt(8)


def _new_paragraph(doc, style: str):
    """Create a paragraph with the given semantic style applied."""
    if style == "list_item":
        try:
            para = doc.add_paragraph(style="List Bullet")
        except KeyError:
            para = doc.add_paragraph()
            para.paragraph_format.left_indent = Inches(0.25)
        para.paragraph_format.space_after = Pt(2)
        return para

    para = doc.add_paragraph()
    _apply_paragraph_style(para, style)
    return para


def _apply_paragraph_style(para, style: str):
    """Apply formatting to a paragraph based on its semantic style."""
    if style == "body_text":
        para.paragraph_format.first_line_indent = Inches(0.3)
        para.paragraph_format.space_after = Pt(2)

    elif style == "opening_text":
        para.paragraph_format.first_line_indent = Inches(0)
        para.paragraph_format.space_after = Pt(2)

    elif style == "heading":
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_before = Pt(18)
        para.paragraph_format.space_after = Pt(12)

    elif style == "author_heading":
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_after = Pt(12)

    elif style == "block_quote":
        para.paragraph_format.left_indent = Inches(0.5)
        para.paragraph_format.space_after = Pt(4)

    elif style == "dedication":
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_after = Pt(6)

    elif style == "epigraph":
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_after = Pt(6)

    else:
        # Unknown style - use body text defaults
        para.paragraph_format.first_line_indent = Inches(0.3)
        para.paragraph_format.space_after = Pt(2)
