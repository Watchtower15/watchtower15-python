"""`WatchTower15Handler`, a `logging.Handler` that ships records to a log source (Plan WT15-SDK-00014 D19).

`emit()` only formats and enqueues, never blocks on the network and never raises; a daemon sender thread, started at the first record, drains the queue in batches through a `LogShipper`.
It never recurses: a record of the `watchtower15` logger, one carrying `wt15_report` and any record emitted on a thread while it is sending for a handler is dropped in the handler's
`filter()`, never in `emit()`: `Handler.handle()` calls the filters before it takes the handler's lock and `emit()` only under it, and `logging.shutdown` holds that lock across `flush()`
and `close()`, so a guard in `emit()` would leave the sender thread's report waiting on the lock while the main thread drains. The sender thread never takes the handler's lock."""

from __future__ import annotations

import json
import logging
import threading
import time
import weakref
from collections import deque
from collections.abc import Callable
from typing import Any

from watchtower15._core import _fork
from watchtower15.logs import _guard
from watchtower15.logs._shipper import LogFlushReport, LogShipper

_STANDARD = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime", "taskName"}
_LEVELS = ((50, "critical"), (40, "error"), (30, "warning"), (20, "info"))
DRAIN_TIMEOUT_S = 10.0
_handlers: weakref.WeakSet[WatchTower15Handler] = weakref.WeakSet()


def drain_all(timeout: float | None = None) -> list[LogFlushReport]:
    """Drain every live handler (a serverless invocation's end, `per_request` mode); each report, never raising."""
    return [handler.drain(timeout) for handler in list(_handlers)]


def level_name(levelno: int) -> str:
    """The nearest standard level at or below `levelno`; anything under `DEBUG` is `debug`."""
    for floor, name in _LEVELS:
        if levelno >= floor:
            return name
    return "debug"


class _Guard(logging.Filter):
    """Drops what the handler must never ship: the `watchtower15` logger's own records, report records and records emitted while a thread is sending (D19)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "watchtower15" or record.name.startswith("watchtower15."):
            return False
        if getattr(record, "wt15_report", False):
            return False
        return not _guard.busy()


class WatchTower15Handler(logging.Handler):
    """Ship log records to a WatchTower15 log source.

    `client` is a `Client`, a callable returning one (called at each flush, its failure counted `config`) or `None`: then `Client.from_environment()` is built at the first flush and kept,
    never at construction, so a malformed `WT15_*` value never raises from `addHandler()`; its `ConfigurationError` is counted `config` at that flush and the next flush builds it again.
    `flush_interval=None` starts no sender thread: records wait in the queue for `drain()`, `flush()` or `close()`."""

    def __init__(
        self,
        client: Any | Callable[[], Any] | None = None,
        *,
        stream: str | None = None,
        level: int = logging.NOTSET,
        batch_size: int = 100,
        flush_interval: float | None = 1.0,
        max_queue: int = 10_000,
        include_extra: bool = False,
        _clock: Any | None = None,
    ) -> None:
        super().__init__(level)
        self.addFilter(_Guard())
        self._stream = stream
        self._batch_size = max(1, int(batch_size))
        self._flush_interval = flush_interval
        self._max_queue = max(1, int(max_queue))
        self._include_extra = include_extra
        self._clock = _clock
        self._shipper = LogShipper(client, clock=_clock)
        self._queue: deque[dict[str, Any]] = deque()
        self._queue_lock = threading.Lock()
        self._ship_lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._overflow = 0
        self._internal = 0
        _fork.register(self)
        _handlers.add(self)

    def reinit_after_fork(self) -> None:
        """In a forked child: new locks, an empty queue and no thread (started again at the first record)."""
        self._queue_lock = threading.Lock()
        self._ship_lock = threading.Lock()
        self._queue.clear()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = None
        self._overflow = self._internal = 0

    def _line(self, record: logging.LogRecord) -> dict[str, Any]:
        message = self.format(record)
        if self._include_extra:
            extras = {k: v for k, v in record.__dict__.items() if k not in _STANDARD}
            if extras:
                message += " " + json.dumps(extras, default=str, ensure_ascii=False)
        created = self._clock.now() if self._clock is not None else record.created  # the injected clock when given: the conformance runner and the fakes move it
        line: dict[str, Any] = {"message": message, "log_level": level_name(record.levelno), "logged_at": int(created * 1000)}
        line["stream_name"] = self._stream if self._stream is not None else record.name
        return line

    def emit(self, record: logging.LogRecord) -> None:
        """Format and enqueue; never blocks on the network and never raises."""
        try:
            line = self._line(record)
            with self._queue_lock:
                if len(self._queue) >= self._max_queue:
                    self._overflow += 1
                    return
                self._queue.append(line)
                full = len(self._queue) >= self._batch_size
            self._ensure_thread()
            if full:
                self._wake.set()
        except Exception:  # noqa: BLE001 -- emit() never raises
            self.handleError(record)

    def handleError(self, record: logging.LogRecord) -> None:
        """A failure inside `emit()` is counted `internal`, never printed."""
        self._internal += 1

    def _ensure_thread(self) -> None:
        if self._flush_interval is None or (self._thread is not None and self._thread.is_alive()):
            return
        with self._queue_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stopping.clear()
            self._thread = threading.Thread(target=self._send_loop, name="watchtower15-logs", daemon=True)
            self._thread.start()

    def _send_loop(self) -> None:
        interval = float(self._flush_interval or 0)
        while not self._stopping.is_set():
            self._wake.wait(interval)
            self._wake.clear()
            self._drain_once(None)

    def _take(self, limit: int | None) -> list[dict[str, Any]]:
        with self._queue_lock:
            count = len(self._queue) if limit is None else min(limit, len(self._queue))
            return [self._queue.popleft() for _ in range(count)]

    def _drain_once(self, deadline: float | None) -> LogFlushReport:
        """Ship what is queued in batches, on this thread, marked as sending; stops at `deadline`."""
        sent = 0
        not_sent: dict[str, int] = {}
        reports: list[str] = []
        with self._ship_lock, _guard.sending():
            with self._queue_lock:
                overflow, self._overflow = self._overflow, 0
                internal, self._internal = self._internal, 0
            for reason, n in (("overflow", overflow), ("internal", internal)):
                if n:
                    not_sent[reason] = n
            while deadline is None or time.monotonic() < deadline:
                batch = self._take(self._batch_size)
                if not batch:
                    break
                report = self._shipper.ship(batch)
                sent += report.lines_sent
                reports.extend(report.reports)
                for reason, n in report.not_sent.items():
                    not_sent[reason] = not_sent.get(reason, 0) + n
        return LogFlushReport(sent, not_sent, reports)

    def drain(self, timeout: float | None = None) -> LogFlushReport:
        """Ship everything queued now, within `timeout` (10 s by default); returns what happened and never raises."""
        try:
            return self._drain_once(time.monotonic() + (DRAIN_TIMEOUT_S if timeout is None else timeout))
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return LogFlushReport()

    def flush(self, timeout: float | None = None) -> None:
        """`logging.Handler.flush()`: `drain()` with its report dropped, so the override keeps the standard library's type."""
        self.drain(timeout)

    def close(self) -> None:
        """Stop the sender thread and drain once more; then the standard library's `close()`."""
        self._stopping.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(DRAIN_TIMEOUT_S)
        self.drain()
        super().close()
