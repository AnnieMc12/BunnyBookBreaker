"""Sets an earlier conversion aside before a book is converted again.

Bunny never deletes anything. Converting a book a second time used to write
over the first set of chapters, and any chapter whose title had changed was
left lying next to the new ones, so the folder held two books shuffled
together. Now the earlier files move into "Previous conversions/<time>/"
first. Whatever comes out byte-for-byte the same is not kept twice.

Only files the earlier conversion wrote are touched — they are listed in its
CONVERSION NOTES.txt. Anything else in the folder belongs to the reader.
"""

import filecmp
import json
import os
from datetime import datetime
from typing import List, Optional

from epub2docx.image_extractor import MANIFEST_NAME

NOTES_NAME = "CONVERSION NOTES.txt"
PREVIOUS_FOLDER = "Previous conversions"


def _listed_files(book_dir: str) -> List[str]:
    """The files the last conversion says it wrote, plus its own records."""
    names = []
    in_list = False
    with open(os.path.join(book_dir, NOTES_NAME), encoding="utf-8") as f:
        for line in f:
            text = line.rstrip("\n")
            if text == "FILES CREATED":
                in_list = True
            elif in_list and text.startswith("  "):
                names.append(text[2:])
            elif in_list and not text.strip():
                break
    try:
        with open(os.path.join(book_dir, MANIFEST_NAME), encoding="utf-8") as f:
            manifest = json.load(f)
        folder = manifest.get("images_folder") or ""
        for image in manifest.get("images", []):
            if folder and image.get("file"):
                names.append(os.path.join(folder, image["file"]))
        names.append(MANIFEST_NAME)
    except (OSError, ValueError):
        pass
    names.append(NOTES_NAME)
    root = os.path.abspath(book_dir)
    return [
        n for n in dict.fromkeys(names)
        if os.path.abspath(os.path.join(root, n)).startswith(root + os.sep)
    ]


def set_aside(book_dir: str) -> Optional[str]:
    """Move an earlier conversion's files out of the way.

    Returns the folder they went to, or None if there was nothing to move.
    """
    if not os.path.isfile(os.path.join(book_dir, NOTES_NAME)):
        return None
    base = os.path.join(book_dir, PREVIOUS_FOLDER,
                        datetime.now().strftime("%Y-%m-%d %H%M%S"))
    target, n = base, 2
    while os.path.exists(target):
        target, n = f"{base} ({n})", n + 1

    for name in _listed_files(book_dir):
        src = os.path.join(book_dir, name)
        if not os.path.isfile(src):
            continue
        dst = os.path.join(target, name)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
        _remove_if_empty(os.path.dirname(src), stop_at=book_dir)
    return target if os.path.isdir(target) else None


def drop_duplicates(book_dir: str, target: str) -> int:
    """Drop set-aside files that the new conversion reproduced exactly.

    Returns how many genuinely different files are still set aside. The
    notes carry a date, so on their own they don't count as a difference.
    """
    kept = []
    for folder, _, files in os.walk(target):
        for name in files:
            old = os.path.join(folder, name)
            new = os.path.join(book_dir, os.path.relpath(old, target))
            if os.path.isfile(new) and filecmp.cmp(old, new, shallow=False):
                os.remove(old)
            else:
                kept.append(old)
    notes = os.path.join(target, NOTES_NAME)
    if kept == [notes] and os.path.isfile(os.path.join(book_dir, NOTES_NAME)):
        os.remove(notes)
        kept = []
    for folder, _, _ in os.walk(target, topdown=False):
        _remove_if_empty(folder, stop_at=book_dir)
    _remove_if_empty(os.path.dirname(target), stop_at=book_dir)
    return len(kept)


def _remove_if_empty(folder: str, stop_at: str):
    if os.path.abspath(folder) == os.path.abspath(stop_at):
        return
    try:
        os.rmdir(folder)   # refuses unless the folder is empty
    except OSError:
        pass
