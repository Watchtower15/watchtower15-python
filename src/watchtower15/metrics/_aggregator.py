"""`Aggregator` (Plan WT15-SDK-00014 D17): counts and levels kept in memory by minute and pushed through a sync `Client`, never raising into the application.

Buckets of 60 s, closed 5 s after their end; one push per closed bucket, oldest first, `max_retries=0`, within `max_requests` and 90 s a run; a run in flight makes the next one report
`locked`. The metrics token is the client's (a string, or a callable its secrets resolve only when a flush sends); the aggregator holds none."""

from __future__ import annotations

import atexit
import math
import re
import threading
import time
import weakref
from collections.abc import Mapping
from typing import Any, cast

from watchtower15._clock import Clock
from watchtower15._core import _fork
from watchtower15._generated._house import HOUSE
from watchtower15.errors import ConfigurationError
from watchtower15.metrics._flusher import Flusher
from watchtower15.metrics._report import FlushReport
from watchtower15.metrics._store import Store

_HOUSE = cast("dict[str, Any]", HOUSE["aggregator"])
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
CLOSE_GRACE_S: float = float(_HOUSE["close_grace_s"])
DEADLINE_S: float = float(_HOUSE["deadline_s"])
MAX_BUCKETS_RANGE: tuple[int, int] = (int(_HOUSE["max_buckets_clamp"][0]), int(_HOUSE["max_buckets_clamp"][1]))
MAX_REQUESTS_RANGE: tuple[int, int] = (int(_HOUSE["max_requests_clamp"][0]), int(_HOUSE["max_requests_clamp"][1]))
# The PHP SDK's `Aggregator.php:61-64` clamps the request bounds too; SDK 10's `house` holds only the defaults of these two.
TIMEOUT_RANGE_S = (0.5, 10.0)
CONNECT_TIMEOUT_MIN_S = 0.1
CLAIM_S = 120.0


def _valid_key(key: object) -> bool:
    return isinstance(key, str) and len(key) <= 100 and _KEY.fullmatch(key) is not None


def _at_exit(reference: weakref.ReferenceType[Aggregator]) -> None:
    """The `atexit` hook: one final flush within `close()`'s timeout, if the aggregator still lives."""
    aggregator = reference()
    if aggregator is not None:
        aggregator.close()


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class Aggregator:
    """Counts and gauges for a sync `Client`: `increment()`, `gauge()`, `flush()`, `flush_if_due()` and `close()`."""

    def __init__(
        self,
        client: Any,
        *,
        allow_list: Mapping[str, str] | None = None,
        heartbeat: str | None = None,
        enabled: bool = True,
        max_buckets: int = int(_HOUSE["max_buckets"]),
        max_requests: int = int(_HOUSE["max_requests"]),
        timeout: float = float(_HOUSE["timeout_s"]),
        connect_timeout: float = float(_HOUSE["connect_timeout_s"]),
        flush_interval: float | None = 10.0,
        _clock: Clock | None = None,
    ) -> None:
        if not hasattr(client, "ingest") or not hasattr(client, "_metrics_token_hash") or hasattr(client, "aclose"):
            raise ConfigurationError("An Aggregator needs a sync `Client`: its flusher is a thread, so an `AsyncClient` is refused.")
        self._client = client
        self._clock: Clock = _clock if _clock is not None else client._clock
        self._enabled = bool(enabled)
        max_buckets = int(_clamp(max_buckets, *MAX_BUCKETS_RANGE))
        max_requests = int(_clamp(max_requests, *MAX_REQUESTS_RANGE))
        timeout = _clamp(timeout, *TIMEOUT_RANGE_S)
        connect_timeout = _clamp(connect_timeout, CONNECT_TIMEOUT_MIN_S, timeout)
        self._flush_interval = flush_interval
        problems: list[str] = []
        clean: dict[str, str] | None = None
        if allow_list is not None:
            clean = {}
            for key, kind in allow_list.items():
                if not _valid_key(key):
                    problems.append(f"allow-list entry `{key}` has an invalid key and is disabled")
                elif kind not in ("count", "level"):
                    problems.append(f"allow-list entry `{key}` has a type that is not count or level and is disabled")
                else:
                    clean[key] = kind
        if heartbeat is not None and not _valid_key(heartbeat):
            problems.append(f"the heartbeat key `{heartbeat}` is invalid and the heartbeat is disabled")
            heartbeat = None
        self._allow_list = clean
        self._heartbeat = heartbeat
        self._config_problems = problems
        self._store = Store()
        self._flusher = Flusher(client, self._store, self._clock, clean, heartbeat, problems, self._enabled, max_buckets, max_requests, timeout, connect_timeout, DEADLINE_S, CLOSE_GRACE_S)
        self._thread: threading.Thread | None = None
        self._thread_lock = threading.Lock()
        self._stop = threading.Event()
        self._exit_registered = False
        _fork.register(self)

    def reinit_after_fork(self) -> None:
        """In a forked child: a new lock, empty buckets, a new instance id and no thread (it starts again at the first increment); the parent's counts stay the parent's to send."""
        self._store.reinit_after_fork()
        self._flusher.reinit_after_fork()
        self._thread_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    def _ensure_started(self) -> None:
        """At the first `increment()` or `gauge()` (never at import or construction): register the `atexit` hook once and start the flusher thread unless `flush_interval` is `None`."""
        if self._thread is not None and self._thread.is_alive():
            return
        with self._thread_lock:
            if not self._exit_registered:
                atexit.register(_at_exit, weakref.ref(self))
                self._exit_registered = True
            if self._flush_interval is None or (self._thread is not None and self._thread.is_alive()):
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="watchtower15-metrics", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        interval = float(self._flush_interval or 0)
        while not self._stop.wait(interval):
            self.flush_if_due()

    @property
    def enabled(self) -> bool:
        """Whether the aggregator stores and sends anything."""
        return self._enabled

    @property
    def config_problems(self) -> list[str]:
        """Each allow-list entry and heartbeat key refused at construction; the list a `FlushReport` carries."""
        return list(self._config_problems)

    @property
    def instance_id(self) -> str:
        """This aggregator's instance id (16 random bytes, hex), for diagnostics."""
        return self._store.instance_id

    def _allowed(self, key: str, kind: str) -> bool:
        if self._allow_list is None:
            return True
        if kind == "count" and key == self._heartbeat:
            return True
        return self._allow_list.get(key) == kind

    def _bucket(self) -> int:
        return int(self._clock.now()) // 60

    def _late(self, bucket: int) -> None:
        if self._clock.now() >= (bucket + 1) * 60 + CLOSE_GRACE_S:
            self._store.add_error("late_write")

    def increment(self, key: str, by: int = 1) -> None:
        """Add `by` to the count of `key` in the current minute. A bad key, a negative count or a key outside the allow-list is counted, never raised."""
        if not self._enabled:
            return
        try:
            if not _valid_key(key):
                self._store.add_error("invalid_key")
                return
            if isinstance(by, bool) or not isinstance(by, int):  # pyright: ignore[reportUnnecessaryIsInstance]
                self._store.add_error("invalid_value")
                return
            if by < 0:
                self._store.add_error("negative_count")
                return
            if by == 0:
                return
            if not self._allowed(key, "count"):
                self._store.add_error("not_allowed")
                return
            bucket = self._bucket()
            self._store.increment(bucket, key, by)
            self._late(bucket)
            self._ensure_started()
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            self._store.add_error("store")

    def gauge(self, key: str, value: float) -> None:
        """Set the level of `key` in the current minute (the last value wins). A bad key, a value that is not finite or a key outside the allow-list is counted, never raised."""
        if not self._enabled:
            return
        try:
            if not _valid_key(key):
                self._store.add_error("invalid_key")
                return
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):  # pyright: ignore[reportUnnecessaryIsInstance]
                self._store.add_error("invalid_value")
                return
            if not self._allowed(key, "level"):
                self._store.add_error("not_allowed")
                return
            bucket = self._bucket()
            self._store.set_level(bucket, key, value)
            self._late(bucket)
            self._ensure_started()
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            self._store.add_error("store")

    def flush(self, final: bool = False) -> FlushReport:
        """Push every closed bucket now (`final` also the open one) and report; never raises."""
        try:
            return self._flusher.flush(final)
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return FlushReport("flushed", stop_reason="internal")

    def flush_if_due(self) -> FlushReport | None:
        """Flush when a minute has passed since the last time this was due, else `None`."""
        if not self._enabled:
            return self._flusher.flush()
        try:
            claimed = self._store.claim_once(f"tick:{self._bucket()}", CLAIM_S, self._clock.now())
            return self.flush() if claimed else None
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return FlushReport("flushed", stop_reason="internal")

    def close(self, timeout: float = 10.0) -> FlushReport:
        """Stop the flusher thread and flush once more, the open bucket included; returns the report of that flush.

        When `timeout` passes first (a hung transport), it returns at the timeout with the report of what that flush had sent by then, its stop reason `max_requests`, the buckets
        not yet sent kept."""
        deadline = time.monotonic() + timeout
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(max(0.0, deadline - time.monotonic()))
        if not self._enabled:
            return self.flush(final=True)
        result: list[FlushReport] = []
        worker = threading.Thread(target=lambda: result.append(self.flush(final=True)), name="watchtower15-metrics-close", daemon=True)
        worker.start()
        worker.join(max(0.0, deadline - time.monotonic()))
        if worker.is_alive():
            self._flusher.abort.set()
            return self._flusher.snapshot("max_requests")
        return result[0]
