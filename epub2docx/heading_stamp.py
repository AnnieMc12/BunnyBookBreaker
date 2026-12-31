"""Fills in the headings Bunny could not read out of a picture.

A book that sets its section headings as artwork leaves Bunny with a
placeholder — ``[HEADING IMAGE: TheHuttsAtWar.jpg]`` — and an entry in
IMAGE MANIFEST.json naming the image file. Reading those words is the one
step in the whole conversion that needs eyes rather than rules, so it
happens outside the program: something (a person, or a model that can look
at an image) produces a mapping of image filename to heading text, and
this module stamps it back in.

Usage:
    python -m epub2docx --stamp-headings titles.json "path/to/book folder"

where titles.json is ``{"TheHuttsAtWar.jpg": "THE HUTTS AT WAR", ...}``.
"""

import json
import os
from typing import Dict, List, Tuple

from epub2docx.image_extractor import (
    HEADING_PLACEHOLDER_RE, MANIFEST_NAME,
)


def load_titles(path: str) -> Dict[str, str]:
    """Read a {image filename: heading text} mapping from JSON."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("titles file must be a JSON object of "
                         "{image filename: heading text}")
    return {os.path.basename(k): str(v).strip() for k, v in data.items() if v}


def stamp_headings(book_dir: str, titles: Dict[str, str]
                   ) -> Tuple[int, List[str]]:
    """Replace heading placeholders in a converted book's markdown.

    Args:
        book_dir: The folder Bunny wrote (chapter files + images folder).
        titles: image filename -> the words in that image.

    Returns:
        ``(stamped, missing)`` — how many placeholders were filled, and
        the image filenames still without a title.
    """
    stamped = 0
    seen: set = set()

    for name in sorted(os.listdir(book_dir)):
        if not name.lower().endswith(".md"):
            continue
        path = os.path.join(book_dir, name)
        with open(path, encoding="utf-8") as f:
            text = f.read()

        def replace(match):
            nonlocal stamped
            image = os.path.basename(match.group(1))
            seen.add(image)
            title = titles.get(image)
            if not title:
                return match.group(0)
            stamped += 1
            return title

        new_text = HEADING_PLACEHOLDER_RE.sub(replace, text)
        if new_text != text:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new_text)

    _update_manifest(book_dir, titles)
    missing = sorted(img for img in seen if img not in titles)
    return stamped, missing


def _update_manifest(book_dir: str, titles: Dict[str, str]):
    """Drop the headings that now have text from the unresolved list."""
    path = os.path.join(book_dir, MANIFEST_NAME)
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return
    remaining = []
    for entry in data.get("unresolved_headings", []):
        image = os.path.basename(entry.get("image", ""))
        if image in titles:
            entry = dict(entry, resolved_to=titles[image])
            data.setdefault("resolved_headings", []).append(entry)
        else:
            remaining.append(entry)
    data["unresolved_headings"] = remaining
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
