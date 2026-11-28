"""A `Deprecation` or `Sunset` header on an answer is logged once per operation per process, at WARNING on the `watchtower15` logger (Plan WT15-SDK-00014 D6)."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Mapping

_LOG = logging.getLogger("watchtower15")
_SEEN: set[str] = set()
_LOCK = threading.Lock()
_REL = re.compile(r'rel="?(deprecation|sunset)"?', re.IGNORECASE)


def check(operation: str, headers: Mapping[str, str]) -> None:
    """Log the first deprecation or sunset notice of an operation; the headers' names are lower-cased."""
    deprecation = headers.get("deprecation", "")
    sunset = headers.get("sunset", "")
    if not deprecation and not sunset:
        return
    with _LOCK:
        if operation in _SEEN:
            return
        _SEEN.add(operation)
    links = [part.strip() for part in headers.get("link", "").split(",") if _REL.search(part)]
    _LOG.warning(
        "WatchTower15 operation %s is deprecated or has a sunset date.",
        operation,
        extra={"operation": operation, "deprecation": deprecation, "sunset": sunset, "link": links},
    )


def reset() -> None:
    """Forget what was logged (for tests)."""
    with _LOCK:
        _SEEN.clear()
