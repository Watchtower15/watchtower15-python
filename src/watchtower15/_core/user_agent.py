"""The `User-Agent` of every request (Plan WT15-SDK-00014 D7): `watchtower15-python/<version> python/<major.minor>`; row 3.5 adds the framework and `app_info`."""

from __future__ import annotations

import re
import sys
from importlib.metadata import PackageNotFoundError, version

_UNSAFE = re.compile(r"[^0-9A-Za-z.+-]")


def package_version() -> str:
    """The installed distribution's version, `dev` when it is not installed."""
    try:
        return version("watchtower15")
    except PackageNotFoundError:
        return "dev"


def build() -> str:
    """The identifier: the version with a leading `v` removed, any character outside `[0-9A-Za-z.+-]` made `-`, cut to 44."""
    raw = package_version()
    raw = raw[1:] if raw.startswith("v") else raw
    return f"watchtower15-python/{_UNSAFE.sub('-', raw)[:44]} python/{sys.version_info.major}.{sys.version_info.minor}"
