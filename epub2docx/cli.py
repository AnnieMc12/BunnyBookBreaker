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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m epub2docx",
        description="Bunny Book Breaker — split EPUBs into one file per chapter.",
    )
    parser.add_argument(
        "paths", nargs="+",
        help=".epub files and/or folders (folders are searched recursively)",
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
        "--delete-original", action="store_true",
        help="move each EPUB to the trash after a clean conversion",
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
    for i, epub_path in enumerate(epubs, start=1):
        print(f"[{i}/{len(epubs)}] {Path(epub_path).name}")
        ok = convert_single_epub(
            epub_path,
            ocr_enabled=not args.no_ocr,
            delete_original=args.delete_original,
            dry_run=args.dry_run,
            output_format=args.format,
            pov_ordinals=not args.no_pov_ordinals,
            on_progress=progress,
        )
        succeeded += bool(ok)

    print(f"Done: {succeeded}/{len(epubs)} succeeded."
          + (" (dry run — nothing written)" if args.dry_run else ""))
    return 0 if succeeded == len(epubs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
