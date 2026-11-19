"""One flush run (Plan WT15-SDK-00014 D17, the PHP SDK's `Flusher`): the closed buckets, oldest first, one push per bucket within `max_requests` and 90 s, with a key that is the same
for the same bucket however many times it is rebuilt; what a failure means for the bucket and for the run is the status table of SDK 03 D13."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import Any

from watchtower15._clock import Clock
from watchtower15.errors import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    ConfigurationError,
    InvalidPayloadError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    UnexpectedResponseError,
)
from watchtower15.metrics._report import FlushReport
from watchtower15.metrics._store import Store

_LOG = logging.getLogger("watchtower15")
CHUNK_POINTS = 1000
KEY_PREFIX = "wt15agg-"


class Run:
    """The tallies of one run."""

    def __init__(self) -> None:
        self.buckets_sent = 0
        self.buckets_empty = 0
        self.buckets_dropped = 0
        self.chunks_dropped = 0
        self.requests = 0
        self.points = 0
        self.rejected: dict[str, int] = {}
        self.stop: str | None = None
        self.heartbeat_added = False


class Flusher:
    """Reads the store, pushes what is due through the client, and reports."""

    def __init__(
        self,
        client: Any,
        store: Store,
        clock: Clock,
        allow_list: dict[str, str] | None,
        heartbeat: str | None,
        config_problems: list[str],
        enabled: bool,
        max_buckets: int,
        max_requests: int,
        timeout: float,
        connect_timeout: float,
        deadline: float,
        grace: float,
    ) -> None:
        self._client = client
        self._store = store
        self._clock = clock
        self._allow_list = allow_list
        self._heartbeat = heartbeat
        self._problems = config_problems
        self._enabled = enabled
        self._max_buckets = max_buckets
        self._max_requests = max_requests
        self._timeout = timeout
        self._connect_timeout = connect_timeout
        self._deadline = deadline
        self._grace = grace
        self._run_lock = threading.Lock()
        self.abort = threading.Event()
        self.live: Run | None = None

    def reinit_after_fork(self) -> None:
        """The run lock of a forked child is new: the parent's may be held by a thread that does not exist here."""
        self._run_lock = threading.Lock()
        self.abort = threading.Event()
        self.live = None

    def flush(self, final: bool = False) -> FlushReport:
        """One run. `final` also sends the open bucket (a process about to end); `abort` ends the run early, as a `close()` timeout does."""
        if not self._enabled:
            return FlushReport("disabled", config_problems=list(self._problems))
        if not self._run_lock.acquire(blocking=False):
            return FlushReport("locked", errors=self._store.take_errors(), config_problems=list(self._problems))
        self.abort.clear()
        run = Run()
        self.live = run
        try:
            try:
                self._work(run, final)
            except Exception:  # noqa: BLE001 -- a flush never raises
                run.stop = "internal"
                self._store.add_error("internal")
            report = self._report(run, self._store.take_errors())
        finally:
            self._run_lock.release()
        self._warn(report)
        return report

    def _work(self, run: Run, final: bool) -> None:
        started = int(self._clock.now())
        current = started // 60
        if self._heartbeat is not None:
            self._store.increment(current, self._heartbeat, 1)
            run.heartbeat_added = True
        last = self._store.last_flushed
        newest = current if final else (started - int(60 + self._grace)) // 60
        low_to = current - self._max_buckets - 1
        low_from = current - self._max_buckets - 60 if last is None else max(last + 1, current - self._max_buckets - 60)
        for bucket in range(low_from, low_to + 1):  # below the window: dropped, never sent
            counts, levels = self._store.read(bucket)
            if counts or levels:
                self._store.forget(bucket)
                self._store.add_error("dropped_age")
                run.buckets_dropped += 1
        if low_from <= low_to:
            self._store.mark_flushed(low_to)
            last = low_to
        start = current - self._max_buckets if last is None else max(last + 1, current - self._max_buckets)
        for bucket in range(start, newest + 1):
            open_bucket = final and bucket == current
            points = self._points(bucket)
            if not points:
                if not open_bucket:
                    self._store.forget(bucket)
                    self._store.mark_flushed(bucket)
                run.buckets_empty += 1
                continue
            if run.requests >= self._max_requests or self._elapsed(started) >= self._deadline or self.abort.is_set():
                run.stop = "max_requests"
                return
            sent = False
            for index in range(0, len(points), CHUNK_POINTS):
                if self._elapsed(started) >= self._deadline or self.abort.is_set():
                    run.stop = "max_requests"
                    return
                outcome = self._send(run, bucket, index // CHUNK_POINTS, points[index : index + CHUNK_POINTS], open_bucket)
                if outcome == "done":
                    sent = True
                elif outcome != "dropped":
                    run.stop = outcome
                    return
            if open_bucket:
                self._store.clear(bucket)  # sent open: its points are gone but it is not closed (more may arrive, keyed `|o<n>`), so it is not marked flushed
            else:
                self._store.forget(bucket)
                self._store.mark_flushed(bucket)
            if sent:
                run.buckets_sent += 1

    def _elapsed(self, started: int) -> int:
        return int(self._clock.now()) - started

    def _send(self, run: Run, bucket: int, index: int, chunk: list[dict[str, Any]], open_bucket: bool) -> str:
        try:
            body = json.dumps(chunk, separators=(",", ":"))
            token_hash = self._client._metrics_token_hash()
            material = f"{token_hash}|{hashlib.sha256(self._store.instance_id.encode()).hexdigest()}|60|{bucket}|{index}|{hashlib.sha256(body.encode()).hexdigest()}"
            if open_bucket:
                material += f"|o{self._store.next_open_send(bucket)}"
            key = KEY_PREFIX + hashlib.sha256(material.encode()).hexdigest()
            run.requests += 1
            result = self._client.ingest.metrics.push(chunk, idempotency_key=key, request_options={"timeout": self._timeout, "connect_timeout": self._connect_timeout, "max_retries": 0})
            run.points += result.count
            for reason, n in result.rejected.items():
                if n > 0:
                    run.rejected[reason] = run.rejected.get(reason, 0) + n
            return "done"
        except Exception as error:  # noqa: BLE001 -- every failure is a status of the table
            return self._outcome(run, error)

    def _outcome(self, run: Run, error: Exception) -> str:
        """SDK 03 D13's status table: what a failed push means for the chunk and the run."""
        if isinstance(error, (ValueError, TypeError)) and not isinstance(error, ConfigurationError) or isinstance(error, InvalidPayloadError):
            return self._drop_chunk(run)
        if isinstance(error, AuthenticationError):
            self._store.add_error("auth")
            return "auth"
        if isinstance(error, ConfigurationError):
            self._store.add_error("config")
            return "config"
        if isinstance(error, UnexpectedResponseError):
            if error.status is not None and 300 <= error.status <= 399:
                self._store.add_error("redirect")
                return "redirect"
            self._store.add_error("transport")
            return "transport"
        if isinstance(error, (APIConnectionError, RateLimitError, ServerError, ServiceUnavailableError)):
            self._store.add_error("transport")
            return "transport"
        if isinstance(error, APIError):
            if error.status == 408:
                self._store.add_error("transport")
                return "transport"
            if error.status is not None and 400 <= error.status <= 499:
                return self._drop_chunk(run)
        self._store.add_error("internal")
        return "internal"

    def _drop_chunk(self, run: Run) -> str:
        self._store.add_error("dropped_rejected")
        run.chunks_dropped += 1
        return "dropped"

    def _points(self, bucket: int) -> list[dict[str, Any]]:
        counts, levels = self._store.read(bucket)
        at = bucket * 60 * 1000
        points: dict[str, dict[str, Any]] = {}
        for key, total in counts.items():
            if total != 0:
                points[key] = {"metric": key, "value": total, "recorded_at": at, "metric_type": (self._allow_list or {}).get(key, "count")}
        for key, value in levels.items():
            if key in counts:
                self._store.add_error("type_conflict")
                continue
            points[key] = {"metric": key, "value": value, "recorded_at": at, "metric_type": (self._allow_list or {}).get(key, "level")}
        return [points[key] for key in sorted(points)]

    def _report(self, run: Run, errors: dict[str, int], stop: str | None = None) -> FlushReport:
        return FlushReport(
            "flushed",
            run.buckets_sent,
            run.buckets_empty,
            run.buckets_dropped,
            run.chunks_dropped,
            run.requests,
            run.points,
            run.rejected,
            stop or run.stop,
            errors,
            list(self._problems),
            run.heartbeat_added,
        )

    def _warn(self, report: FlushReport) -> None:
        if not report.errors and report.stop_reason is None and not report.rejected and not report.config_problems:
            return
        _LOG.warning(
            "WatchTower15 metrics flush needs attention.",
            extra={
                "stop_reason": report.stop_reason,
                "errors": report.errors,
                "rejected": report.rejected,
                "config_problems": report.config_problems,
                "requests": report.requests,
                "points": report.points,
            },
        )

    def snapshot(self, stop: str) -> FlushReport:
        """What the run in flight has done so far, as a report that stopped for `stop` (a `close()` whose timeout passed first)."""
        run = self.live or Run()
        return self._report(run, self._store.take_errors(), stop)

    def store_failure_report(self) -> FlushReport:
        """The report of a store that cannot be read (an in-memory store never fails: kept for the shape of the PHP SDK's)."""
        return FlushReport("flushed", stop_reason="store", errors=self._store.take_errors(), config_problems=list(self._problems))
