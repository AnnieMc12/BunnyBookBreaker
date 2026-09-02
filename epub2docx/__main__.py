"""Allow `python -m epub2docx …` to run the command-line converter."""

from epub2docx.cli import main

raise SystemExit(main())
