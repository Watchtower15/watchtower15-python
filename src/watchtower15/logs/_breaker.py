"""The breaker (Plan WT15-SDK-00014 D19): per process and per logs-token hash, since a Python worker is long-lived. A stop or a hold has a reason and an end; when one ends the next push
is a probe (one at a time, for 10 s); a standing reason is reported at most hourly."""

from __future__ import annotations

import threading
from dataclasses import dataclass

from watchtower15._core import _fork

HOUR_MS = 3_600_000


@dataclass(frozen=True, slots=True)
class Breaker:
    """A stop (`volume_limit`) or a hold (`held`) until `until_ms`."""

    until_ms: int
    reason: str


class BreakerStore:
    """The entries and the last time each reason was reported, by token hash."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, Breaker] = {}
        self._reported: dict[tuple[str, str], int] = {}
        _fork.register(self)

    def reinit_after_fork(self) -> None:
        """A forked child starts with no stop, hold or report."""
        self._lock = threading.Lock()
        self._entries, self._reported = {}, {}

    def read(self, key: str, now_ms: int) -> Breaker | None:
        """The entry, its end capped at an hour from now."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            limit = now_ms + HOUR_MS
            if entry.until_ms > limit:
                entry = Breaker(limit, entry.reason)
                self._entries[key] = entry
            return entry

    def open(self, key: str, until_ms: int, reason: str, now_ms: int) -> None:
        """Hold until `until_ms` (at most an hour from now); a later end already held stays."""
        until_ms = min(until_ms, now_ms + HOUR_MS)
        with self._lock:
            current = self._entries.get(key)
            if current is not None and current.until_ms > until_ms:
                return
            self._entries[key] = Breaker(until_ms, reason)

    def clear(self, key: str, until_ms: int) -> None:
        """End a probe: only the entry whose end is `until_ms` is removed."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry.until_ms == until_ms:
                del self._entries[key]

    def last_reported(self, key: str, reason: str) -> int | None:
        with self._lock:
            return self._reported.get((key, reason))

    def mark_reported(self, key: str, reason: str, at_ms: int) -> None:
        with self._lock:
            self._reported[(key, reason)] = at_ms


STORE = BreakerStore()
