"""Frozen executable entry point; no server or browser is involved."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()  # the scan runs in a second copy of the executable

    from framesift.__main__ import main

    raise SystemExit(main())
