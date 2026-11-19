"""The WatchTower15 SDK for Python."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("watchtower15")
except PackageNotFoundError:  # not installed, as in a source checkout on the path
    __version__ = "dev"

__all__ = ["__version__"]
