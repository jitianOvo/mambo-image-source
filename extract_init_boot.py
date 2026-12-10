"""Compatibility entry point; use extractor.py for the current CLI."""
from extractor import main

if __name__ == '__main__':
    raise SystemExit(main())
