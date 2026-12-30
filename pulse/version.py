"""Name, version and repository: the single source for all of them."""

import sys

APP_NAME = "GSB Pulse Hardened"
__version__ = "3.2.3"
REPOSITORY = "sublimisking/gsb-pulse-hardened"


def windows_name() -> str:
    build = sys.getwindowsversion().build
    return f"Windows {11 if build >= 22000 else 10} ({build})"
