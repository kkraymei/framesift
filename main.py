"""Frozen executable entry point; no server or browser is involved."""
from framesift.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
