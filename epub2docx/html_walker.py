"""Walks an lxml HTML element tree and emits document operations.

The walker does NOT call python-docx directly. Instead it produces a list
of DocOp dataclass objects that the docx_writer consumes. This keeps
parsing and writing independently testable.
"""

import os
import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Set

from epub2docx.styles import MARK, ONE_LETTER
from epub2docx.constants import (
    CSS_CLASS_ROLES, CLASS_PATTERN_ROLES, DROPPED_CLASSES,
)


# --- Document operation types ---

@dataclass
class DocOp:
    """Base class for document operations."""
    pass


@dataclass
class AddHeading(DocOp):
    text: str = ""
    level: int = 1
    image_src: str = ""   # set when the heading is a picture of its own words
    image_alt: str = ""   # that image's alt text, if the publisher wrote any


@dataclass
class StartParagraph(DocOp):
    style: str = "body_text"  # matches CSS_CLASS_ROLES values


@dataclass
class AddRun(DocOp):
    text: str = ""
    bold: bool = False
    italic: bool = False


@dataclass
class AddImage(DocOp):
    """An illustration kept from the source, with its caption if it had one."""
    src: str = ""          # the src exactly as the HTML wrote it
    relpath: str = ""      # where the writer should point (images folder)
    caption: str = ""


@dataclass
class AddSceneBreak(DocOp):
    pass


@dataclass
class ImagePolicy:
    """How a walk should treat <img> elements.

    Disabled (the default) reproduces Bunny's old behaviour: images are
    dropped and only their text survives. Enabled, the walker emits an
    AddImage for every illustration and asks ``register`` to name it.

    ``decorative`` holds the basenames the census judged to be page
    furniture — a bullet glyph, a rule, the ornament at the head of every
    sidebar. Alone in a paragraph they are dropped; leading a paragraph
    that has text, they mean the paragraph is a list item, which is what
    a hanging-indent list with a glyph bullet actually is.
    """
    enabled: bool = False
    decorative: Set[str] = field(default_factory=set)
    label: str = ""        # section this walk is in, for unnamed images
    register: Optional[Callable] = None   # (src, caption, label) -> relpath

    def is_decorative(self, src: str) -> bool:
        return os.path.basename(src or "") in self.decorative

    def claim(self, src: str, caption: str) -> Optional[str]:
        if not self.register:
            return None
        return self.register(src, caption, self.label)


# --- Walker ---

def _tag(elem):
    """Get the local tag name, stripping any namespace.

    Comments and processing instructions have a callable for a .tag; they
    are not elements and have no name, so they get an empty one rather
    than blowing up whichever caller happened to reach them first.
    """
    t = elem.tag
    if not isinstance(t, str):
        return ""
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
    # Nothing named it; fall back to what the class name looks like.
    for pattern, role in CLASS_PATTERN_ROLES:
        if pattern.search(cls):
            return role
    return None


def _is_dropped(elem):
    """True for rendering scaffolding that is not content at any level."""
    return any(c.lower() in DROPPED_CLASSES
               for c in elem.attrib.get("class", "").split())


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


_CAPTION_CLASS = re.compile(r"caption|figcap", re.I)


def _is_caption(elem):
    """A caption block, by mapped role, class name, or <figcaption>."""
    if _tag(elem) == "figcaption":
        return True
    return _get_role(elem) == "caption" or bool(
        _CAPTION_CLASS.search(elem.attrib.get("class", "")))


def _img_srcs(elem):
    return [c.attrib.get("src", "") for c in elem.iter()
            if isinstance(c.tag, str) and _tag(c) == "img"]


def plan_images(body, policy: "ImagePolicy"):
    """Annotate the tree so the walk can pair images with their captions.

    Publishers set a caption as a sibling block right after the image
    ("<p class=center><img></p><p class=caption>…"), so the pairing needs
    a look at the next sibling — awkward inside a recursive descent. This
    pre-pass marks the image with its caption text and marks the caption
    block as already consumed, and the walk then needs no lookahead.
    """
    if not policy or not policy.enabled:
        return
    for parent in body.iter():
        if not isinstance(parent.tag, str):
            continue
        kids = [c for c in parent if isinstance(c.tag, str)]
        for i, elem in enumerate(kids):
            if _tag(elem) in _HEADING_TAGS:
                continue
            srcs = [s for s in _img_srcs(elem) if not policy.is_decorative(s)]
            if not srcs or "".join(elem.itertext()).strip():
                continue
            nxt = kids[i + 1] if i + 1 < len(kids) else None
            if nxt is None or not _is_caption(nxt):
                continue
            text = " ".join("".join(nxt.itertext()).split())
            if not text:
                continue
            for child in elem.iter():
                if isinstance(child.tag, str) and _tag(child) == "img" \
                        and child.attrib.get("src", "") == srcs[0]:
                    child.set("data-bbb-caption", text)
                    break
            nxt.set("data-bbb-consumed", "1")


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
                 "br", "img"}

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


def walk_body(body, images: Optional[ImagePolicy] = None
              ) -> tuple[List[DocOp], List[str], List[str]]:
    """Walk an HTML <body> element and emit document operations.

    Args:
        body: An lxml Element for the <body> tag (already sanitized).
        images: Optional ImagePolicy. Without one, images are dropped as
            they always were; with one enabled, illustrations survive as
            AddImage ops and image-only headings keep their src so the
            caller can resolve the words out of the picture.

    Returns:
        A tuple of (DocOp list, unknown CSS class names, unhandled block
        tags that contained text — content the caller should surface in
        the conversion notes rather than lose silently).
    """
    ops: List[DocOp] = []
    unknown_classes: List[str] = []
    unhandled_tags: set = set()

    policy = images or ImagePolicy()
    plan_images(body, policy)

    _walk_children(body, ops, unknown_classes, unhandled_tags, None, policy)

    # A rule at the very end closes the chapter; it doesn't break a scene
    while ops and isinstance(ops[-1], AddSceneBreak):
        ops.pop()

    return ops, sorted(set(unknown_classes)), sorted(unhandled_tags)


def _walk_block(elem, ops, unknown_classes, unhandled_tags, style=None,
                policy=None):
    """Dispatch one block-level element, recursing into containers."""
    if not isinstance(elem.tag, str):  # comments, processing instructions
        return
    tag = _tag(elem)

    if tag in _IGNORED_TAGS or _is_dropped(elem):
        return

    if tag == "hr":
        # A rule between passages is a scene break. One straight after the
        # title, or doubled up, is decoration.
        if ops and not isinstance(ops[-1], (AddSceneBreak, AddHeading)):
            ops.append(AddSceneBreak())
        return

    if tag in _HEADING_TAGS:
        unknown_classes.extend(_collect_unknown_classes(elem))
        text = _extract_full_text(elem).strip()
        level = int(tag[1])
        if text and not _looks_like_title(text):
            # Displayed text set as a heading for emphasis — a sign, a
            # note, an order shouted across a hangar. It reads as a quote,
            # not as a section of the book.
            _emit_paragraph(elem, ops, "block_quote", policy)
            return
        if text:
            ops.append(AddHeading(text=text, level=level))
            if policy and policy.enabled:
                policy.label = text
        elif policy and policy.enabled:
            # A heading that is a picture of its own words. Keep the src
            # so the caller can read the title out of the image instead
            # of losing the section break entirely.
            imgs = [c for c in elem.iter()
                    if isinstance(c.tag, str) and _tag(c) == "img"
                    and not policy.is_decorative(c.attrib.get("src", ""))]
            if imgs:
                ops.append(AddHeading(
                    text="", level=level,
                    image_src=imgs[0].attrib.get("src", ""),
                    image_alt=imgs[0].attrib.get("alt", ""),
                ))
        return

    if tag == "p" or tag in _INLINE_TAGS:
        unknown_classes.extend(_collect_unknown_classes(elem))
        _emit_paragraph(elem, ops, style, policy)
        return

    if tag in ("ul", "ol"):
        for child in elem:
            _walk_block(child, ops, unknown_classes, unhandled_tags,
                        style="list_item", policy=policy)
        return

    if tag == "li":
        _emit_mixed(elem, ops, unknown_classes, unhandled_tags,
                    style or "list_item", policy)
        return

    if tag == "blockquote":
        _emit_mixed(elem, ops, unknown_classes, unhandled_tags,
                    style or "block_quote", policy)
        return

    if tag in ("table", "thead", "tbody", "tfoot", "tr", "dl"):
        # Flatten tabular structure: each cell/definition becomes a
        # paragraph. Structure is lost but content is not.
        for child in elem:
            _walk_block(child, ops, unknown_classes, unhandled_tags, style,
                        policy)
        return

    if tag in ("td", "th", "caption", "dt", "dd", "pre", "figcaption"):
        _emit_mixed(elem, ops, unknown_classes, unhandled_tags, style, policy)
        return

    if tag in _CONTAINER_TAGS:
        unknown_classes.extend(_collect_unknown_classes(elem))
        _emit_mixed(elem, ops, unknown_classes, unhandled_tags, style, policy)
        return

    # Anything else is not handled; report it if it holds text so the
    # gap surfaces instead of vanishing.
    if "".join(elem.itertext()).strip():
        unhandled_tags.add(tag)


def _emit_mixed(elem, ops, unknown_classes, unhandled_tags, style, policy=None):
    """Emit an element that may be a paragraph leaf or hold nested blocks."""
    if _has_block_children(elem):
        _walk_children(elem, ops, unknown_classes, unhandled_tags, style, policy)
    else:
        _emit_paragraph(elem, ops, style, policy)


def _walk_children(elem, ops, unknown_classes, unhandled_tags, style, policy):
    """Walk a container's children, giving loose text a paragraph of its own.

    Words can sit directly in a <div> beside its paragraphs, plain or partly
    styled: <div>He said <i>no</i>.<p>…</p></div>. A browser shows such a run
    as one paragraph, so it is gathered into one here.
    """
    loose: List[AddRun] = []
    italic, bold = _look(elem)

    def flush():
        if "".join(r.text for r in loose).strip():
            ops.append(StartParagraph(style=style or "body_text"))
            ops.extend(loose)
        loose.clear()

    if elem.text:
        loose.append(AddRun(text=_prose(elem.text), italic=italic, bold=bold))
    for child in elem:
        tag = _tag(child)
        if tag == "br":
            loose.append(AddRun(text="\n"))
        elif (tag in _INLINE_TAGS and not _get_role(child)
              and not _is_dropped(child)
              and "".join(child.itertext()).strip()
              and not _has_block_children(child)
              and not any(_tag(c) == "img" for c in child.iter())):
            unknown_classes.extend(_collect_unknown_classes(child))
            loose.extend(_styled_runs(child, italic, bold))
        elif tag:
            flush()
            _walk_block(child, ops, unknown_classes, unhandled_tags, style,
                        policy)
        if child.tail:
            loose.append(AddRun(text=_prose(child.tail), italic=italic, bold=bold))
    flush()


def _emit_images(elem, ops, policy) -> bool:
    """Emit AddImage for each illustration in a leaf; report if any was kept.

    Decorative images emit nothing: they are the bullet glyph and the
    ornament, and a reader gains nothing from a link to a 6 KB square.
    """
    kept = False
    for child in elem.iter():
        if not isinstance(child.tag, str) or _tag(child) != "img":
            continue
        src = child.attrib.get("src", "")
        if not src or policy.is_decorative(src):
            continue
        caption = child.attrib.get("data-bbb-caption", "")
        relpath = policy.claim(src, caption)
        if not relpath:
            continue
        ops.append(AddImage(src=src, relpath=relpath, caption=caption))
        kept = True
    return kept


def _emit_paragraph(elem, ops, style=None, policy=None):
    """Emit a leaf element as a single styled paragraph, if it has content."""
    role = _get_role(elem)
    images_on = bool(policy and policy.enabled)

    if images_on and elem.attrib.get("data-bbb-consumed"):
        return   # this block is a caption already attached to its image

    if _is_scene_break(elem):
        ops.append(AddSceneBreak())
        return

    if images_on and not _is_chapter_number(elem):
        _emit_images(elem, ops, policy)

    # Chapter number image - skip (titles handled by title_resolver)
    if _is_chapter_number(elem) or (_has_only_image(elem) and role is None):
        return

    runs = _extract_runs(elem)
    if not "".join(r.text for r in runs).strip():
        return

    # A hanging-indent line that opens with a glyph bullet is a list item,
    # whatever the publisher called the class.
    if images_on and style is None and role in (None, "body_text"):
        first = next((c for c in elem.iter()
                      if isinstance(c.tag, str) and _tag(c) == "img"), None)
        if first is not None and policy.is_decorative(first.attrib.get("src", "")):
            style = "list_item"

    ops.append(StartParagraph(style=style or role or "body_text"))
    ops.extend(runs)


def _looks_like_title(text) -> bool:
    # Imported here rather than at module scope: title_resolver imports
    # nothing from the walker, and keeping it that way costs one lookup.
    from epub2docx.title_resolver import looks_like_title
    return looks_like_title(text)


def _extract_full_text(elem) -> str:
    """Extract all text from an element (ignoring formatting)."""
    parts = []

    def _walk(node):
        if not _tag(node):
            return   # a comment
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
    runs = _styled_runs(elem)
    _plain_drop_cap(runs)
    return runs


def _prose(text: str) -> str:
    """A line ending in the source is a space; only <br> breaks a line."""
    return " " if text == "\n" else text


def _look(elem, italic=False, bold=False):
    """Is this element's text italic, is it bold? Given what's around it.

    A mark left from the stylesheet settles it; otherwise the tag decides.
    """
    mark = elem.get(MARK)
    if mark is not None:
        return "i" in mark, "b" in mark
    tag = _tag(elem)
    return italic or tag in ("em", "i"), bold or tag in ("b", "strong")


def _styled_runs(elem, italic=False, bold=False) -> List[AddRun]:
    """An element's text as runs, each knowing if it is italic or bold."""
    runs: List[AddRun] = []

    def _walk(node, italic, bold):
        # A comment's text is nobody's prose
        if not _tag(node):
            return
        node_italic, node_bold = _look(node, italic, bold)
        if node.text:
            runs.append(AddRun(text=_prose(node.text), italic=node_italic, bold=node_bold))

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
                runs.append(AddRun(text=_prose(child.tail), italic=node_italic, bold=node_bold))

    _walk(elem, italic, bold)
    return runs


def _plain_drop_cap(runs: List[AddRun]):
    """Turn a formatted drop cap back into the first letter of its word.

    Publishers wrap a chapter's first letter in <strong>, <big> or a styled
    <span> ("<strong>T</strong>hey traveled..."), which would otherwise come
    out as a bold "T" glued to "hey". The letter takes the look of whatever
    it's joined to.
    """
    if (len(runs) >= 2 and ONE_LETTER.match(runs[0].text)
            and runs[1].text[:1].isalpha()):
        runs[0] = AddRun(text=runs[0].text, bold=runs[1].bold, italic=runs[1].italic)
    # Small capitals are faked the same way, in the middle of a line:
    # "D<b>RAMATIS</b> P<b>ERSONAE</b>". Hand each letter to its word.
    for i in range(len(runs) - 1):
        text, rest = runs[i].text, runs[i + 1]
        if (re.search(r"(?:^|\s)[^\W\d_]$", text) and text[-1].isupper()
                and rest.text[:2].isalpha() and rest.text[:2].isupper()):
            runs[i] = AddRun(text=text[:-1], bold=runs[i].bold, italic=runs[i].italic)
            runs[i + 1] = AddRun(text=text[-1] + rest.text, bold=rest.bold,
                                 italic=rest.italic)
