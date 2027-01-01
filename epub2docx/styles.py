"""Reads italics and bold out of a book's stylesheets.

Plenty of publishers never write <i>. They write <span class="calibre9"> and
say in the stylesheet that calibre9 is italic, so a converter that only knows
the tags turns every thought and ship's name into plain text without noticing.

This works out which elements a reader would show in italics or bold and
leaves a mark on them for the walker. It understands the selectors books
really use (tags, classes, ids, and one inside another) and ignores the rest.
"""

import os
import re
from typing import Dict, List, NamedTuple, Optional, Tuple

MARK = "data-bbb-style"     # "i", "b", "ib", or "" for neither

# "T", or "\u201cT": all there is in a drop cap
ONE_LETTER = re.compile(r"^\s*[\"'\u201c\u2018]?[^\W\d_]\s*$")

_BLOCKS = {"body", "div", "section", "article", "aside", "main", "header",
           "footer", "figure", "figcaption", "center", "p", "ul", "ol", "li",
           "blockquote", "table", "thead", "tbody", "tfoot", "tr", "td", "th",
           "caption", "dl", "dt", "dd", "pre",
           "h1", "h2", "h3", "h4", "h5", "h6"}

_COMPOUND = re.compile(r"(?P<tag>[a-zA-Z][\w-]*|\*)?(?P<rest>(?:[.#][\w-]+)*)")
_BOLD = re.compile(r"^(?:bold|bolder|[6-9]00)$")
_NOT_BOLD = re.compile(r"^(?:normal|lighter|[1-5]00)$")


class Look(NamedTuple):
    """What a rule says about italics and bold; None is no opinion."""
    italic: Optional[bool]
    bold: Optional[bool]


class Rule(NamedTuple):
    parts: list          # [(combinator, tag, classes, ids)], last one first
    weight: Tuple[int, int, int]
    look: Look


def _read_look(declarations: str) -> Look:
    italic = bold = None
    for declaration in declarations.split(";"):
        name, _, value = declaration.partition(":")
        name = name.strip().lower()
        words = value.lower().replace("!important", " ").split()
        if not words:
            continue
        if name == "font-style":
            if words[0] in ("italic", "oblique"):
                italic = True
            elif words[0] == "normal":
                italic = False
        elif name == "font-weight":
            if _BOLD.match(words[0]):
                bold = True
            elif _NOT_BOLD.match(words[0]):
                bold = False
        elif name == "font" and words[0] not in ("inherit", "initial"):
            # The shorthand resets whatever it doesn't mention
            italic = any(w in ("italic", "oblique") for w in words)
            bold = any(_BOLD.match(w) for w in words)
    return Look(italic, bold)


def _read_selector(text: str):
    """Parse "div.letter p > span.x"; None if it uses anything fancier."""
    parts, combinator = [], None
    for token in text.replace(">", " > ").split():
        if token == ">":
            combinator = ">"
            continue
        m = _COMPOUND.fullmatch(token)
        if not m or not token:
            return None
        rest = re.findall(r"([.#])([\w-]+)", m.group("rest"))
        tag = (m.group("tag") or "*").lower()
        parts.append((combinator or " ", tag,
                      {n for k, n in rest if k == "."},
                      {n for k, n in rest if k == "#"}))
        combinator = None
    if not parts or combinator:
        return None
    weight = (sum(len(p[3]) for p in parts), sum(len(p[2]) for p in parts),
              sum(p[1] != "*" for p in parts))
    return parts[::-1], weight


def parse_css(css: str) -> List[Rule]:
    """The rules in a stylesheet that touch italics or bold, in order."""
    css = re.sub(r"/\*.*?\*/|<!--|-->", "", css, flags=re.S)
    css = re.sub(r"@(?:import|charset|namespace)[^;{]*;", "", css)
    # @media and friends hold rules for some other device
    css = re.sub(r"@[\w-]+[^{}]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    rules = []
    for selectors, declarations in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        look = _read_look(declarations)
        if look == Look(None, None):
            continue
        for selector in selectors.split(","):
            parsed = _read_selector(selector)
            if parsed:
                rules.append(Rule(*parsed, look))
    return rules


def page_rules(raw: str, sheets: Dict[str, List[Rule]]) -> List[Rule]:
    """The rules one page uses: its linked stylesheets, then its own."""
    rules: List[Rule] = []
    for tag in re.findall(r"<link\b[^>]*>", raw, re.I):
        m = re.search(r"href\s*=\s*[\"']([^\"']+)", tag, re.I)
        if m:
            rules += sheets.get(sheet_name(m.group(1)), [])
    for css in re.findall(r"<style\b[^>]*>(.*?)</style>", raw, re.S | re.I):
        rules += parse_css(css)
    return rules


def sheet_name(href: str) -> str:
    return os.path.basename(href.split("?")[0].split("#")[0]).lower()


def _tag(elem) -> str:
    return elem.tag.split("}")[-1].lower() if isinstance(elem.tag, str) else ""


def _is(elem, part) -> bool:
    _, tag, classes, ids = part
    return ((tag == "*" or tag == _tag(elem))
            and (not classes or classes <= set(elem.get("class", "").split()))
            and (not ids or elem.get("id") in ids))


def _matches(elem, parts) -> bool:
    if not _is(elem, parts[0]):
        return False
    if len(parts) == 1:
        return True
    parent = elem.getparent()
    if parts[0][0] == ">":
        return parent is not None and _matches(parent, parts[1:])
    while parent is not None:
        if _matches(parent, parts[1:]):
            return True
        parent = parent.getparent()
    return False


def _own_look(elem, rules: List[Rule]) -> Look:
    italic = bold = None
    hits = sorted((r.weight, n) for n, r in enumerate(rules) if _matches(elem, r.parts))
    for _, n in hits:
        look = rules[n].look
        italic = look.italic if look.italic is not None else italic
        bold = look.bold if look.bold is not None else bold
    if elem.get("style"):
        look = _read_look(elem.get("style"))
        italic = look.italic if look.italic is not None else italic
        bold = look.bold if look.bold is not None else bold
    return Look(italic, bold)


def mark_styles(body, rules: List[Rule]) -> None:
    """Mark each element whose italics or bold the tags alone don't show."""
    if not rules and not any(e.get("style") for e in body.iter() if _tag(e)):
        return
    # Look up rules by their last piece, so a big stylesheet stays quick
    by_key: Dict[str, List[int]] = {}
    for n, rule in enumerate(rules):
        _, tag, classes, _ = rule.parts[0]
        key = "." + next(iter(classes)) if classes else tag
        by_key.setdefault(key, []).append(n)

    def candidates(elem):
        keys = ["*", _tag(elem)] + ["." + c for c in elem.get("class", "").split()]
        return [rules[n] for n in sorted({n for k in keys for n in by_key.get(k, ())})]

    stack = [(body, False, False)]
    while stack:
        elem, italic, bold = stack.pop()
        tag = _tag(elem)
        if not tag:
            continue
        # What the walker would make of the tag by itself
        plain = (italic or tag in ("i", "em"), bold or tag in ("b", "strong"))
        own = _own_look(elem, candidates(elem))
        now = (plain[0] if own.italic is None else own.italic,
               plain[1] if own.bold is None else own.bold)
        if now[1] and not plain[1] and ONE_LETTER.match("".join(elem.itertext())):
            now = (now[0], False)       # a drop cap, not a stressed "I" or "A"
        # A block starts a paragraph afresh, so it has to say what it inherits
        if now != plain or (tag in _BLOCKS and any(now)):
            elem.set(MARK, "i" * now[0] + "b" * now[1])
        stack += [(child, *now) for child in elem]
