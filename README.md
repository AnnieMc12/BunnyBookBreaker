# Bunny Book Breaker

```
       /)  /)
      ( ^.^ )    Bunny Book Breaker
      (")_(")    EPUB to Markdown / DOCX Converter
```

Splits EPUBs into one file per chapter — Markdown by default, Word if you
prefer — so a book can be reread, searched, and analysed a chapter at a time.
Comes with a bunny-themed PyQt6 GUI and a command-line entry point that does
the same job without Qt.

Each EPUB becomes a folder next to it, named after the book, holding one file
per chapter plus the front and back matter that is worth keeping (dedication,
prologue, epilogue, appendices, acknowledgments, author's notes). Covers,
title pages, copyright pages, tables of contents, ad cards and "praise for"
pages are skipped. A `CONVERSION NOTES.txt` in each folder lists every file
written, everything skipped, and anything the converter was unsure about. If
more than a tenth of a book was skipped, it says so loudly.

## Install

```
pip install -r requirements.txt
```

Python 3.10+. `tesseract-ocr` is optional; with it installed the converter can
read chapter titles that are images.

## Command line

```
python -m epub2docx "Books/A Game Of Thrones.epub"     # one book, Markdown
python -m epub2docx Books/                             # every EPUB under a folder
python -m epub2docx --format docx Books/               # Word instead
python -m epub2docx --format both --dry-run Books/     # preview, write nothing
```

Options: `--format {md,docx,both}`, `--dry-run`, `--no-ocr`,
`--no-pov-ordinals`, `--no-images`, `--image-folder NAME`,
`--trust-ocr-headings`, `--stamp-headings TITLES.json`, `-q`.

Bunny never deletes anything. Your EPUBs are only read. If a book has been
converted before, any earlier chapter that differs from the new one moves
into a `Previous conversions` folder inside the book's folder instead of being
written over, so edits you made to it are safe.

## GUI

```
python run.py
```

Pick a folder, choose an output format, hit the big pink button.

## What a chapter file looks like

```
02 - Chapter 1 - Bran I.md
```

```markdown
# Bran I

*A Game Of Thrones — Chapter 1*

The morning had dawned clear and cold, with a crispness that hinted at the
end of summer. …
```

Files carry a running number so they sort in reading order, then the chapter
number, then the title. In a book whose chapter titles recur (POV names —
Bran, Catelyn, Bran, …) recurring titles are numbered the way readers refer
to them: Bran I, Bran II, Catelyn I. One-off titles ("The Kraken's
Daughter") are left alone. Turn this off with `--no-pov-ordinals`.

Italics and bold survive as `*text*` / `**text**`, including the ones a
publisher only set in the stylesheet; block quotes, lists and
scene breaks (`* * *`) are rendered as such. Chapter-opening drop caps and
ornament images are folded away.

## Illustrated books

A novel has nothing worth keeping but its words. An illustrated reference
book is a different animal: the pictures are a large part of the content, and
the section headings are pictures *of* words. Both are handled.

Every image is counted across the whole book first. An image used several
times and only a few kilobytes in size is page furniture — the bullet glyph
in a hanging list, a rule, the ornament at the head of every sidebar — and is
dropped, except that a glyph leading a line of text marks that line as the
list item it always was. Everything else is an illustration: it is written
into one folder beside the chapter files and linked from the markdown at the
place it appeared.

Illustrations are named from their captions. "A Nebula-class Star Destroyer
(John Artman)" becomes `ANebulaClassStarDestroyer_JohnArtman.jpg` — the
parenthesised credit split off after an underscore, acronyms left alone, a
shouted diagram label title-cased so `AAT ARMORED ASSAULT TANK` is
`AATArmoredAssaultTank` and not a wall of capitals. An image with no caption
is named for the section it sits in, numbered. The folder is
`<Book> images` unless `--image-folder` says otherwise, and
`IMAGE MANIFEST.json` records every image, its original name, its caption,
its artist and the chapter file it came from.

Maps, plates and timelines often have a page to themselves, outside any
chapter. Those are gathered into a last file called `Maps and Pictures`.

### Headings that are pictures

A section heading set as artwork carries its title nowhere in the text, and
OCR is not good enough to be believed on display lettering — tesseract reads
THE ALSAKAN CONFLICTS as "THE ALSAWAN CONFLICTS" and is 92% sure of it. A
wrong heading is worse than a missing one, because nothing downstream can
tell it is wrong.

So the heading image is extracted like any other and the heading becomes a
placeholder naming it:

```markdown
## [HEADING IMAGE: HeadingImage012.jpg]
```

The section break survives, and the gap is addressable instead of silent.
`IMAGE MANIFEST.json` lists each one under `unresolved_headings`. Reading
those pictures is the one step in the whole conversion that needs eyes rather
than rules, so it happens outside the program: hand back a JSON object of
`{image filename: heading text}` and

```
python -m epub2docx --stamp-headings titles.json "Books/The Essential Guide to Warfare"
```

stamps them in and updates the manifest. Books whose heading images are plain
type, where OCR does work, can skip all that with `--trust-ocr-headings`.

## How it decides what a spine item is

Each item in the EPUB's spine is classified from, in order: an author's-note
label ("A Note on Chronology"), its spine ID (`prl`, `c01`, `app2`, `ack` —
publisher prefixes like `b02-` are ignored), its table-of-contents label
(exact keyword matches only; "Contents of the Vault" is a chapter), and
finally its size (near-empty items are dividers). A page that would be skipped
for its name alone is kept if it's far too long to be what it's called: a
"Part One" or "Title Page" with a chapter in it is a chapter. The first TOC entry that
points at a file names it — nested entries pointing at anchors inside the
same file do not overwrite the parent.

Old single-file Calibre conversions with no chapter structure get split by
textual heuristics (chapter numbers counting upwards, headings, ALL-CAPS
openings, horizontal rules). Anything before the first chapter goes in a
`Front Matter` file. A book the
publisher already split one chapter per file never goes through that path.

## Tests

```
python -m unittest discover -s tests
```
