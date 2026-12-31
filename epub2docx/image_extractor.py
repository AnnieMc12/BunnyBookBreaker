"""Classifies, names, and writes out the images an EPUB embeds.

Every earlier pass of Bunny threw <img> elements away. That is fine for a
novel, where the only images are a chapter ornament and the publisher's
colophon, and fatal for an illustrated reference book, where the pictures
*are* a large part of the content and the section headings are pictures of
words.

This module does three jobs:

* **Census.** Count how often each image is used across the whole book and
  how big it is. An image used several times and only a few kilobytes in
  size is furniture — a bullet glyph, a rule, the ornament at the top of
  every sidebar — not an illustration.
* **Naming.** Turn a caption into a filename. "A Nebula-class Star
  Destroyer (John Artman)" becomes ``ANebulaClassStarDestroyer_JohnArtman``,
  the parenthesised credit split off after an underscore. Captions with no
  credit keep just the subject; images with no caption at all are named
  after the section they sit in, numbered.
* **Writing.** Copy the bytes into one folder beside the chapter files and
  hand back the relative path the markdown should point at.
"""

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

# An image reused this often and this small is page furniture, not content.
DECORATIVE_MIN_USES = 3
DECORATIVE_MAX_BYTES = 60_000

# "…the siege of Christophsis (Paul Youll)" -> subject, credit
_CREDIT_RE = re.compile(r"^(?P<subject>.*\S)\s*\((?P<credit>[^()]{2,80})\)[.\s]*$", re.S)

# A credit is a person or a studio, not a parenthetical aside. Reject
# anything that reads like a sentence fragment.
_NOT_A_CREDIT = re.compile(r"\b(see|left|right|above|below|top|bottom|inset|detail|cont)\b", re.I)

_FILENAME_MAX = 110

# What a heading whose words could not be read out of the picture looks
# like in the markdown, and the pattern that finds it again later.
HEADING_PLACEHOLDER = "[HEADING IMAGE: {name}]"
HEADING_PLACEHOLDER_RE = re.compile(r"\[HEADING IMAGE: ([^\]]+)\]")

MANIFEST_NAME = "IMAGE MANIFEST.json"


# Short words that are words, not acronyms, even when a caption SHOUTS them.
_SHORT_WORDS = {
    "the", "and", "of", "a", "an", "in", "on", "to", "for", "at", "by", "or",
    "its", "his", "her", "new", "old", "war", "all", "one", "two", "six",
    "ten", "up", "off", "out", "who", "was", "are", "not", "sea", "air",
    "ion", "gun", "jet", "map", "key", "red", "sun", "sky", "ice", "top",
    "end", "day", "men", "man", "low", "big", "far", "arm", "eye", "way",
    "age", "law", "son", "god", "bay", "car", "cut", "run", "set", "sub",
    "few", "new", "own", "use", "war", "win", "you", "her", "him", "our",
}


def camel_case(text: str) -> str:
    """Squash a phrase into CamelCase suitable for a filename.

    Accents are folded and apostrophes are dropped rather than split on, so
    "Xim's Eibon Scimitar" reads as XimsEibonScimitar. Every other run of
    non-alphanumerics is a word boundary.

    Acronyms are kept only where keeping them is safe. In a normally cased
    caption an all-caps token is an acronym by contrast ("A TIE Fighter over
    Endor"). In a caption that SHOUTS THE WHOLE LABEL — which is how this
    book sets its diagram tags — there is no contrast to read, so a token is
    treated as an acronym only if it carries a digit or is short and not an
    ordinary English word: AAT ARMORED ASSAUT TANK becomes
    AATArmoredAssautTank, not AATARMOREDASSAUTTANK.
    """
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("&", " And ")
    text = text.replace("'", "")
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", text) if p]
    letters = [c for c in text if c.isalpha()]
    shouty = bool(letters) and sum(c.isupper() for c in letters) / len(letters) >= 0.8

    out = []
    for p in parts:
        if not p.isupper():
            out.append(p[:1].upper() + p[1:])
            continue
        if not shouty:
            out.append(p)                      # an acronym among cased words
        elif any(c.isdigit() for c in p):
            out.append(p)                      # B1, ARC170, Z95
        elif len(p) <= 3 and p.lower() not in _SHORT_WORDS:
            out.append(p)                      # AAT, YVH, MTT, HQ
        else:
            out.append(p.capitalize())
    return "".join(out)[:_FILENAME_MAX]


def split_credit(caption: str) -> Tuple[str, str]:
    """Split "Subject (Artist)" into ("Subject", "Artist").

    Returns ``(caption, "")`` when the caption has no trailing credit, or
    when the parenthetical is plainly not an artist name.
    """
    caption = " ".join((caption or "").split())
    m = _CREDIT_RE.match(caption)
    if not m:
        return caption, ""
    subject = m.group("subject").strip(" .,")
    credit = m.group("credit").strip()
    if not subject or _NOT_A_CREDIT.search(credit) or len(credit.split()) > 6:
        return caption, ""
    return subject, credit


def survey_images(spine_items, images: Dict[str, bytes]) -> Tuple[Dict[str, int], Set[str]]:
    """Count image uses across the book and pick out the decorative ones.

    Args:
        spine_items: The parsed spine (anything with ``.content_bytes``).
        images: href -> bytes, as the parser collected them.

    Returns:
        ``(uses, decorative)`` — a count per image basename, and the set of
        basenames that are page furniture rather than illustration.
    """
    uses: Dict[str, int] = {}
    for item in spine_items:
        try:
            text = item.content_bytes.decode("utf-8", "ignore")
        except Exception:
            continue
        for src in re.findall(r"<img[^>]+src=[\"']([^\"']+)[\"']", text, re.I):
            key = os.path.basename(src)
            uses[key] = uses.get(key, 0) + 1

    sizes = {os.path.basename(k): len(v) for k, v in images.items()}
    decorative = {
        name for name, count in uses.items()
        if count >= DECORATIVE_MIN_USES
        and sizes.get(name, DECORATIVE_MAX_BYTES + 1) <= DECORATIVE_MAX_BYTES
    }
    return uses, decorative


def lookup_image(src: str, images: Dict[str, bytes]) -> Optional[bytes]:
    """Find an image's bytes from an HTML src, tolerating path mismatches."""
    if not src:
        return None
    src = src.split("#")[0].split("?")[0]
    if src in images:
        return images[src]
    basename = os.path.basename(src)
    for key, data in images.items():
        if os.path.basename(key) == basename:
            return data
    for prefix in ("OEBPS/", "OEBPS/OEBPS/", "OPS/", "Text/", ""):
        if prefix + src in images:
            return images[prefix + src]
    for key, data in images.items():
        if key.endswith(src) or key.endswith("/" + src):
            return data
    return None


@dataclass
class ImageRef:
    """One image the conversion decided to keep."""
    src: str            # the src as the HTML wrote it
    filename: str       # what it is called in the images folder
    relpath: str        # what the markdown points at
    caption: str = ""
    artist: str = ""
    origin: str = ""    # the chapter file it appears in
    role: str = "illustration"   # or "heading"


class ImageLibrary:
    """Names images, hands back relative paths, and writes the folder."""

    def __init__(self, images: Dict[str, bytes], folder_name: str,
                 decorative: Optional[Set[str]] = None,
                 output_dir: Optional[str] = None):
        self.images = images
        self.folder_name = folder_name
        self.decorative = decorative or set()
        # When an output directory is known, images are written the moment
        # they are claimed rather than at the end of the book: the DOCX
        # writer embeds each illustration by reading it off disk, so the
        # file has to exist by the time that chapter is written.
        self.output_dir = output_dir
        self.refs: Dict[str, ImageRef] = {}   # basename of src -> ref
        self._written: Set[str] = set()
        self._taken: Set[str] = set()
        self._counters: Dict[str, int] = {}

    # -- classification ------------------------------------------------
    def is_decorative(self, src: str) -> bool:
        return os.path.basename(src or "") in self.decorative

    def has_bytes(self, src: str) -> bool:
        return lookup_image(src, self.images) is not None

    # -- naming --------------------------------------------------------
    def register(self, src: str, caption: str = "", label: str = "",
                 origin: str = "", role: str = "illustration",
                 name_hint: str = "") -> Optional[str]:
        """Claim a name for an image and return the markdown-relative path.

        Called once per distinct image; calling again with the same src
        returns the path already assigned, so an image reused in two
        chapters is written once and linked twice.
        """
        key = os.path.basename(src or "")
        if not key:
            return None
        if key in self.refs:
            return self.refs[key].relpath
        if lookup_image(src, self.images) is None:
            return None

        subject, artist = split_credit(caption)
        ext = os.path.splitext(key)[1] or ".jpg"

        if name_hint:
            base, artist = camel_case(name_hint), ""
        elif subject:
            base = camel_case(subject)
            if artist:
                base = f"{base}_{camel_case(artist)}"
        else:
            stem = camel_case(label) or "Figure"
            self._counters[stem] = self._counters.get(stem, 0) + 1
            base = f"{stem}_{self._counters[stem]:02d}"
        if not base:
            base = camel_case(os.path.splitext(key)[0]) or "Image"

        name = self._unique(base, ext)
        ref = ImageRef(
            src=src, filename=name, relpath=f"{self.folder_name}/{name}",
            caption=" ".join((caption or "").split()), artist=artist,
            origin=origin, role=role,
        )
        self.refs[key] = ref
        if self.output_dir:
            self._write_one(ref, self.output_dir)
        return ref.relpath

    def _unique(self, base: str, ext: str) -> str:
        candidate = base + ext
        n = 2
        while candidate.lower() in self._taken:
            candidate = f"{base}_{n}{ext}"
            n += 1
        self._taken.add(candidate.lower())
        return candidate

    # -- output --------------------------------------------------------
    def write(self, output_dir: Optional[str] = None) -> List[str]:
        """Make sure every registered image is on disk; return filenames."""
        target = output_dir or self.output_dir
        if not self.refs or not target:
            return []
        for ref in self.refs.values():
            self._write_one(ref, target)
        return sorted(self._written)

    def _write_one(self, ref: ImageRef, output_dir: str):
        if ref.filename in self._written:
            return
        data = lookup_image(ref.src, self.images)
        if data is None:
            return
        folder = os.path.join(output_dir, self.folder_name)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, ref.filename), "wb") as f:
            f.write(data)
        self._written.add(ref.filename)

    def path_on_disk(self, output_dir: str, relpath: str) -> str:
        return os.path.join(output_dir, *relpath.split("/"))


    def assign_origin(self, start: int, origin: str):
        """Name the output file for every image registered since ``start``."""
        for ref in list(self.refs.values())[start:]:
            if not ref.origin:
                ref.origin = origin


def write_manifest(output_dir: str, book: str, library: "ImageLibrary",
                   unresolved: List[dict]) -> str:
    """Record what was extracted, and what still needs a pair of eyes.

    The unresolved list is the handoff: every section heading that is a
    picture whose words neither the alt text nor OCR could produce. Each
    entry names the image file (sitting in the images folder) and the
    placeholder left in the markdown, which is all a later pass needs in
    order to read the picture and stamp the real heading in.
    """
    import json

    payload = {
        "book": book,
        "images_folder": library.folder_name,
        "images": [
            {
                "file": ref.filename,
                "source": ref.src,
                "caption": ref.caption,
                "artist": ref.artist,
                "in": ref.origin,
                "role": ref.role,
            }
            for ref in library.refs.values()
        ],
        "unresolved_headings": unresolved,
    }
    path = os.path.join(output_dir, MANIFEST_NAME)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    return path
