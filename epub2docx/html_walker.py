"""Walks an lxml HTML element tree and emits document operations.

The walker does NOT call python-docx directly. Instead it produces a list
of DocOp dataclass objects that the docx_writer consumes. This keeps
parsing and writing independently testable.
"""

from dataclasses import dataclass, field
from typing import List, Optional

from epub2docx.constants import CSS_CLASS_ROLES


# --- Document operation types ---

@dataclass
class DocOp:
    """Base class for document operations."""
    pass


@dataclass
class AddHeading(DocOp):
    text: str = ""
    level: int = 1


@dataclass
class StartParagraph(DocOp):
    style: str = "body_text"  # matches CSS_CLASS_ROLES values


@dataclass
class AddRun(DocOp):
    text: str = ""
    bold: bool = False
    italic: bool = False


@dataclass
class AddSceneBreak(DocOp):
    pass


# --- Walker ---

def _tag(elem):
    """Get the local tag name, stripping any namespace."""
    t = elem.tag
    return t.split("}")[-1] if "}" in t else t


def _get_role(elem):
    """Map an element's CSS class to a semantic role."""
    cls = elem.attrib.get("class", "").strip()
    if not cls:
        return None
    # An element can have multiple classes; check each
    for c in cls.split():
        role = CSS_CLASS_ROLES.get(c)
        if role and role != "ignore_wrapper":
            return role
    return None


def _is_scene_break(elem):
    """Check if an element represents a scene break."""
    cls = elem.attrib.get("class", "").strip()
    for c in cls.split():
        if CSS_CLASS_ROLES.get(c) == "scene_break":
            return True
    return False


def _is_chapter_number(elem):
    """Check if an element is a chapter number (usually image-based)."""
    cls = elem.attrib.get("class", "").strip()
    for c in cls.split():
        if CSS_CLASS_ROLES.get(c) == "chapter_number":
            return True
    return False


def _has_only_image(elem):
    """Check if a paragraph contains only an image (and maybe anchors)."""
    has_img = any(_tag(child) == "img" for child in elem.iter())
    if not has_img:
        return False
    return not "".join(elem.itertext()).strip()


def _collect_unknown_classes(elem):
    """Return any CSS classes not in our known mapping."""
    cls = elem.attrib.get("class", "").strip()
    unknown = []
    for c in cls.split():
        if c and c not in CSS_CLASS_ROLES:
            unknown.append(c)
    return unknown


# Tags whose subtree is never document content
_IGNORED_TAGS = {"head", "script", "style", "title", "meta", "link", "nav",
                 "hr", "br", "img"}

# Containers we recurse into looking for block content
_CONTAINER_TAGS = {"body", "html", "div", "section", "article", "aside",
                   "main", "header", "footer", "figure", "center"}

# Inline tags: at block position, a leaf holding one paragraph's content
_INLINE_TAGS = {"span", "a", "em", "i", "b", "strong", "small", "u",
                "sup", "sub", "code"}

_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

# Direct children that make an element a container rather than a leaf
_BLOCK_TAGS = _HEADING_TAGS | _CONTAINER_TAGS | {
    "p", "ul", "ol", "li", "blockquote", "table", "pre", "dl",
}


def _has_block_children(elem) -> bool:
    return any(
        isinstance(c.tag, str) and _tag(c) in _BLOCK_TAGS for c in elem
    )


def walk_body(body) -> tuple[List[DocOp], List[str], List[str]]:
    """Walk an HTML <body> element and emit document operations.

    Args:
        body: An lxml Element for the <body> tag (already sanitized).

    Returns:
        A tuple of (DocOp list, unknown CSS class names, unhandled block
        tags that contained text — content the caller should surface in
        the conversion notes rather than lose silently).
    """
    ops: List[DocOp] = []
    unknown_classes: List[str] = []
    unhandled_tags: set = set()

    for child in body:
        _walk_block(child, ops, unknown_classes, unhandled_tags)

    return ops, sorted(set(unknown_classes)), sorted(unhandled_tags)


def _walk_block(elem, ops, unknown_classes, unhandled_tags, style=None):
    """Dispatch one block-level element, recursing into containers."""
    if not isinstance(elem.tag, str):  # comments, processing instructions
        return
    tag = _tag(elem)

    if tag in _IGNORED_TAGS:
        return

    if tag in _HEADING_TAGS:
        unknown_classes.extend(_collect_unknown_classes(elem))
        text = _extract_full_text(elem).strip()
        if text:
            ops.append(AddHeading(text=text, level=int(tag[1])))
        return

    if tag == "p" or tag in _INLINE_TAGS:
        unknown_classes.extend(_collect_unknown_classes(elem))
        _emit_paragraph(elem, ops, style)
        return

    if tag in ("ul", "ol"):
        for child in elem:
            _walk_block(child, ops, unknown_classes, unhandled_tags,
                        style="list_item")
        return

    if tag == "li":
        _emit_mixed(elem, ops, unknown_classes, unhandled_tags,
                    style or "list_item")
        return

    if tag == "blockquote":
        _emit_mixed(elem, ops, unknown_classes, unhandled_tags,
                    style or "block_quote")
        return

    if tag in ("table", "thead", "tbody", "tfoot", "tr", "dl"):
        # Flatten tabular structure: each cell/definition becomes a
        # paragraph. Structure is lost but content is not.
        for child in elem:
            _walk_block(child, ops, unknown_classes, unhandled_tags, style)
        return

    if tag in ("td", "th", "caption", "dt", "dd", "pre", "figcaption"):
        _emit_mixed(elem, ops, unknown_classes, unhandled_tags, style)
        return

    if tag in _CONTAINER_TAGS:
        unknown_classes.extend(_collect_unknown_classes(elem))
        _emit_mixed(elem, ops, unknown_classes, unhandled_tags, style)
        return

    # Anything else is not handled; report it if it holds text so the
    # gap surfaces instead of vanishing.
    if "".join(elem.itertext()).strip():
        unhandled_tags.add(tag)


def _emit_mixed(elem, ops, unknown_classes, unhandled_tags, style):
    """Emit an element that may be a paragraph leaf or hold nested blocks."""
    if _has_block_children(elem):
        # Direct text before the first block child still needs a home
        if elem.text and elem.text.strip():
            ops.append(StartParagraph(style=style or "body_text"))
            ops.append(AddRun(text=elem.text))
        for child in elem:
            _walk_block(child, ops, unknown_classes, unhandled_tags, style)
    else:
        _emit_paragraph(elem, ops, style)


def _emit_paragraph(elem, ops, style=None):
    """Emit a leaf element as a single styled paragraph, if it has content."""
    role = _get_role(elem)

    if _is_scene_break(elem):
        ops.append(AddSceneBreak())
        return

    # Chapter number image - skip (titles handled by title_resolver)
    if _is_chapter_number(elem) or (_has_only_image(elem) and role is None):
        return

    runs = _extract_runs(elem)
    if not "".join(r.text for r in runs).strip():
        return

    ops.append(StartParagraph(style=style or role or "body_text"))
    ops.extend(runs)


def _extract_full_text(elem) -> str:
    """Extract all text from an element (ignoring formatting)."""
    parts = []

    def _walk(node):
        if node.text:
            parts.append(node.text)
        for child in node:
            tag = _tag(child)
            if tag == "br":
                parts.append("\n")
            elif tag == "img":
                pass
            else:
                _walk(child)
            if child.tail:
                parts.append(child.tail)

    _walk(elem)
    return "".join(parts)


def _extract_runs(elem) -> List[AddRun]:
    """Extract text runs with formatting from a paragraph element."""
    runs: List[AddRun] = []

    def _walk(node, italic=False, bold=False):
        tag = _tag(node)

        # Update formatting context
        node_italic = italic
        node_bold = bold
        if tag in ("em", "i"):
            node_italic = True
        if tag in ("b", "strong"):
            node_bold = True

        # This node's direct text
        if node.text:
            runs.append(AddRun(text=node.text, italic=node_italic, bold=node_bold))

        # Process children
        for child in node:
            child_tag = _tag(child)
            if child_tag == "br":
                runs.append(AddRun(text="\n"))
            elif child_tag == "img":
                pass  # Skip images
            else:
                _walk(child, node_italic, node_bold)
            # Tail text after child
            if child.tail:
                runs.append(AddRun(text=child.tail, italic=node_italic, bold=node_bold))

    _walk(elem)

    # Drop-cap normalisation. Publishers wrap a chapter's first letter in
    # <strong>/<big>/<span> ("<strong>T</strong>hey traveled…"), which would
    # otherwise come out as a bold "T" glued to "hey". If the opening run is
    # one formatted letter and the next run continues the same word, strip
    # the formatting so the word reads as one plain run.
    if len(runs) >= 2:
        first, second = runs[0], runs[1]
        letter = first.text.strip()
        if (
            len(letter) == 1 and letter.isalpha()
            and (first.bold or first.italic)
            and second.text[:1].isalpha() and second.text[:1].islower()
        ):
            runs[0] = AddRun(text=first.text, bold=False, italic=False)

    return runs
