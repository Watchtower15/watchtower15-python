"""The aggregator's buckets (Plan WT15-SDK-00014 D17): one in-memory store per aggregator, per process, guarded by a lock of its own with no reliance on the GIL. Custom metrics keep every
sample, so two processes' points both count: nothing is shared between processes."""

from __future__ import annotations

import os
import threading


class Store:
    """Counts and levels by minute bucket, the last bucket flushed, the error counters, the claims and the instance id."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.instance_id = os.urandom(16).hex()
        self._counts: dict[int, dict[str, int]] = {}
        self._levels: dict[int, dict[str, float]] = {}
        self._last: int | None = None
        self._errors: dict[str, int] = {}
        self._claims: dict[str, float] = {}
        self._open_sends: dict[int, int] = {}

    def increment(self, bucket: int, key: str, by: int) -> None:
        with self.lock:
            counts = self._counts.setdefault(bucket, {})
            counts[key] = counts.get(key, 0) + by

    def set_level(self, bucket: int, key: str, value: float) -> None:
        with self.lock:
            self._levels.setdefault(bucket, {})[key] = float(value)

    def read(self, bucket: int) -> tuple[dict[str, int], dict[str, float]]:
        """A copy of a bucket's counts and levels."""
        with self.lock:
            return dict(self._counts.get(bucket, {})), dict(self._levels.get(bucket, {}))

    def forget(self, bucket: int) -> None:
        with self.lock:
            self._counts.pop(bucket, None)
            self._levels.pop(bucket, None)
            self._open_sends.pop(bucket, None)

    def clear(self, bucket: int) -> None:
        """Forget a bucket's points but keep its open-send count: the open bucket a final flush sent may still receive points."""
        with self.lock:
            self._counts.pop(bucket, None)
            self._levels.pop(bucket, None)

    def buckets(self) -> list[int]:
        """Every bucket that holds something, oldest first."""
        with self.lock:
            return sorted(set(self._counts) | set(self._levels))

    @property
    def last_flushed(self) -> int | None:
        with self.lock:
            return self._last

    def mark_flushed(self, bucket: int) -> None:
        with self.lock:
            self._last = bucket

    def claim_once(self, name: str, ttl: float, now: float) -> bool:
        """Whether this is the first claim of `name` within `ttl` seconds."""
        with self.lock:
            if self._claims.get(name, 0.0) > now:
                return False
            self._claims[name] = now + ttl
            return True

    def add_error(self, reason: str, by: int = 1) -> None:
        with self.lock:
            self._errors[reason] = self._errors.get(reason, 0) + by

    def take_errors(self) -> dict[str, int]:
        """The counters, then zero."""
        with self.lock:
            taken = {reason: n for reason, n in self._errors.items() if n > 0}
            self._errors = {}
            return taken

    def next_open_send(self, bucket: int) -> int:
        """How many times this bucket was sent open by a final flush before now; counts this send."""
        with self.lock:
            n = self._open_sends.get(bucket, 0)
            self._open_sends[bucket] = n + 1
            return n

    def reinit_after_fork(self) -> None:
        """A forked child starts empty, with a lock of its own and a new instance id (D18)."""
        self.lock = threading.Lock()
        self.instance_id = os.urandom(16).hex()
        self._counts, self._levels, self._last, self._errors, self._claims, self._open_sends = {}, {}, None, {}, {}, {}
