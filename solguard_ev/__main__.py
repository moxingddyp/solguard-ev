"""Allow running `python3 -m solguard_ev ...`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
