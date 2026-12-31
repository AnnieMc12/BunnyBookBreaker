"""Command-line entry point: python -m epub2docx [options] PATH [PATH ...]

Runs the same converter as the GUI without Qt. Paths may be .epub files or
folders (searched recursively). Output goes next to each EPUB, in a folder
named after it, exactly as the GUI does.
"""

import argparse
import sys
import warnings
from pathlib import Path

from epub2docx.converter import convert_single_epub, find_epubs, OUTPUT_FORMATS
from epub2docx.heading_stamp import load_titles, stamp_headings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m epub2docx",
        description="Bunny Book Breaker — split EPUBs into one file per chapter.",
    )
    parser.add_argument(
        "paths", nargs="+",
        help=".epub files and/or folders (folders are searched recursively); "
             "with --stamp-headings, converted book folders instead",
    )
    parser.add_argument(
        "--format", choices=OUTPUT_FORMATS, default="md",
        help="output format (default: md)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="show what would be written without writing anything",
    )
    parser.add_argument(
        "--no-ocr", action="store_true",
        help="don't OCR image-based chapter titles",
    )
    parser.add_argument(
        "--no-pov-ordinals", action="store_true",
        help="don't number recurring chapter titles (Bran I, Bran II …)",
    )
    parser.add_argument(
        "--no-images", action="store_true",
        help="don't keep the book's illustrations (they are kept by default, "
             "written to a folder beside the chapter files and named from "
             "their captions)",
    )
    parser.add_argument(
        "--image-folder", metavar="NAME",
        help="name for that folder (default: \"<Book> images\")",
    )
    parser.add_argument(
        "--trust-ocr-headings", action="store_true",
        help="stamp tesseract's reading straight into headings that exist "
             "only as artwork. Off by default: on stylised lettering OCR "
             "returns confident nonsense, so the words are left as a "
             "placeholder for something that can actually look at the image",
    )
    parser.add_argument(
        "--stamp-headings", metavar="TITLES.json",
        help="don't convert anything; fill the heading placeholders in the "
             "already-converted book folders named by PATHS, using a JSON "
             "object of {image filename: heading text}",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true",
        help="only print one line per book",
    )
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    # ebooklib warns about a future default on every open; not useful here
    warnings.filterwarnings("ignore", module="ebooklib")

    if args.stamp_headings:
        return _stamp(args)

    epubs = []
    for raw in args.paths:
        path = Path(raw)
        if path.is_dir():
            epubs.extend(find_epubs(str(path)))
        elif path.is_file() and path.suffix.lower() == ".epub":
            epubs.append(str(path))
        else:
            print(f"Skipping {raw}: not an .epub file or a folder", file=sys.stderr)

    if not epubs:
        print("No EPUBs found.", file=sys.stderr)
        return 2

    progress = (lambda msg: None) if args.quiet else print
    succeeded = 0
    problems = []
    for i, epub_path in enumerate(epubs, start=1):
        print(f"[{i}/{len(epubs)}] {Path(epub_path).name}")
        try:
            ok = convert_single_epub(
                epub_path,
                ocr_enabled=not args.no_ocr,
                dry_run=args.dry_run,
                output_format=args.format,
                pov_ordinals=not args.no_pov_ordinals,
                extract_images=not args.no_images,
                image_folder=args.image_folder,
                trust_ocr_headings=args.trust_ocr_headings,
                on_progress=progress,
            )
        except Exception as e:
            # One bad book must not cost the rest of the batch.
            print(f"    ERROR: {type(e).__name__}: {e}", file=sys.stderr)
            ok = False
        if ok:
            succeeded += 1
        else:
            problems.append(Path(epub_path).name)

    print(f"Done: {succeeded}/{len(epubs)} succeeded."
          + (" (dry run — nothing written)" if args.dry_run else ""))
    for name in problems:
        print(f"    needs a look: {name}")
    return 0 if succeeded == len(epubs) else 1


def _stamp(args) -> int:
    """Fill heading placeholders in already-converted book folders."""
    try:
        titles = load_titles(args.stamp_headings)
    except Exception as e:
        print(f"Could not read {args.stamp_headings}: {e}", file=sys.stderr)
        return 2

    problems = 0
    for raw in args.paths:
        folder = Path(raw)
        if not folder.is_dir():
            print(f"Skipping {raw}: not a converted book folder", file=sys.stderr)
            problems += 1
            continue
        stamped, missing = stamp_headings(str(folder), titles)
        print(f"{folder.name}: {stamped} heading(s) filled in"
              + (f", {len(missing)} still without a title" if missing else ""))
        for name in missing:
            print(f"    still unread: {name}")
        problems += bool(missing)
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
