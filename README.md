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
written, everything skipped, and anything the converter was unsure about.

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
`--no-pov-ordinals`, `--delete-original` (moves the EPUB to the trash after
a clean conversion), `-q`.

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

Italics and bold survive as `*text*` / `**text**`; block quotes, lists and
scene breaks (`* * *`) are rendered as such. Chapter-opening drop caps and
ornament images are folded away.

## How it decides what a spine item is

Each item in the EPUB's spine is classified from, in order: an author's-note
label ("A Note on Chronology"), its spine ID (`prl`, `c01`, `app2`, `ack` —
publisher prefixes like `b02-` are ignored), its table-of-contents label
(exact keyword matches only; "Contents of the Vault" is a chapter), and
finally its size (near-empty items are dividers). The first TOC entry that
points at a file names it — nested entries pointing at anchors inside the
same file do not overwrite the parent.

Old single-file Calibre conversions with no chapter structure get split by
textual heuristics (ALL-CAPS openings, headings, horizontal rules). A book the
publisher already split one chapter per file never goes through that path.

## Tests

```
python -m unittest discover -s tests
```
