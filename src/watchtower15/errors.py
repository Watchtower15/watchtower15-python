"""The errors the SDK raises (Plan WT15-SDK-00014 D10). Row 2.3 holds the base and the one the generated unions raise; row 3.4 writes the rest of the hierarchy."""

from __future__ import annotations


class WatchTower15Error(Exception):
    """The base of everything the SDK raises."""


class UnexpectedResponseError(WatchTower15Error):
    """An answer the SDK could not read as the operation's documented shape."""


class ConfigurationError(WatchTower15Error, ValueError):
    """A client, option or credential that is not usable: nothing was sent."""
