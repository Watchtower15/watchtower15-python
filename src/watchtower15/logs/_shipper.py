"""`LogShipper` (Plan WT15-SDK-00014 D19, the PHP SDK's): one `ingest.logs.push()` per batch with its own bounds, the breaker per process and token hash, the failure table of SDK 05
and at most one report per flush through the `watchtower15` logger with `extra={"wt15_report": True}`."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

from watchtower15._clock import Clock, SystemClock
from watchtower15._types import RequestOptions
from watchtower15.errors import (
    APIConnectionError,
    APIError,
    ConfigurationError,
    InvalidPayloadError,
    LogVolumeLimitError,
    RateLimitError,
    UnexpectedResponseError,
)
from watchtower15.logs import _guard
from watchtower15.logs._breaker import HOUR_MS, STORE, Breaker, BreakerStore

HOLD_MS = 60_000
PROBE_MS = 10_000
_STREAM = re.compile(r"[A-Za-z0-9._/@:+-]{1,255}")
OPTIONS: RequestOptions = {"timeout": 3.0, "connect_timeout": 1.0, "max_retries": 1, "max_retry_wait": 2.0}
_REPORT_LOGGER = "watchtower15"


@dataclass(frozen=True, slots=True)
class LogFlushReport:
    """What a flush did: how many lines were sent, how many were not by reason, and the report lines it wrote."""

    lines_sent: int = 0
    not_sent: dict[str, int] = field(default_factory=dict[str, int])
    reports: list[str] = field(default_factory=list[str])


class LogShipper:
    """Ships batches of lines through a client; never raises into the application."""

    def __init__(self, client: Any | Callable[[], Any] | None = None, *, clock: Clock | None = None, store: BreakerStore | None = None) -> None:
        self._client = client
        self._built: Any | None = None
        self._clock = clock
        self._store = store if store is not None else STORE

    def _now_ms(self) -> int:
        clock = self._clock if self._clock is not None else SystemClock()
        return int(clock.now() * 1000)

    def _resolve(self) -> Any:
        """The client: the one given, the one the callable returns, or `Client.from_environment()` built now and kept; a `ConfigurationError` is the caller's to count."""
        if self._built is not None:
            return self._built
        source = self._client
        if source is None:
            from watchtower15._client import Client

            self._built = Client.from_environment()
        elif callable(source) and not hasattr(source, "ingest"):
            self._built = cast("Callable[[], Any]", source)()
        else:
            self._built = source
        if self._clock is None:
            self._clock = getattr(self._built, "_clock", None)
        return self._built

    def ship(self, lines: Sequence[Mapping[str, Any]]) -> LogFlushReport:
        """Ship one batch of lines (`message`, `log_level`, `logged_at`, `stream_name`); returns what happened and never raises."""
        if not lines:
            return LogFlushReport()
        counts: dict[str, int] = {}
        standing: set[str] = set()
        run: dict[str, Any] = {"until": None, "key": "none", "sent": 0}
        with _guard.sending():
            try:
                self._run(list(lines), counts, standing, run)
            except Exception:  # noqa: BLE001 -- nothing reaches the application
                self._add(counts, "internal", len(lines) - sum(counts.values()) - run["sent"])
            try:
                written = self._report(counts, standing, run["until"], run["key"])
            except Exception:  # noqa: BLE001 -- nothing reaches the application
                written = []
        return LogFlushReport(run["sent"], counts, written)

    def flush(self, lines: Sequence[Mapping[str, Any]] = ()) -> LogFlushReport:
        """`ship()` of the lines given (kept for the shape of D19: a handler's queue is its own)."""
        return self.ship(lines)

    def _run(self, lines: list[Mapping[str, Any]], counts: dict[str, int], standing: set[str], run: dict[str, Any]) -> None:
        try:
            client = self._resolve()
        except ConfigurationError:
            counts["config"] = len(lines)
            standing.add("config")
            return
        except Exception:  # noqa: BLE001 -- a failing callable is counted `config`, as PHP's closure is
            counts["config"] = len(lines)
            standing.add("config")
            return
        digest = client._logs_token_hash()
        if digest is None:
            counts["missing_token"] = len(lines)
            standing.add("missing_token")
            return
        run["key"] = digest
        now = self._now_ms()
        entry = self._store.read(digest, now)
        if entry is not None and entry.until_ms > now:
            reason = "volume_limit" if entry.reason == "volume_limit" else "held"
            counts[reason] = len(lines)
            standing.add(reason)
            return
        send: list[dict[str, Any]] = []
        for line in lines:
            if str(line.get("message", "")).strip() == "":
                counts["invalid_payload"] = counts.get("invalid_payload", 0) + 1
                continue
            data = dict(line)
            stream = data.get("stream_name")
            if stream is not None and _STREAM.fullmatch(str(stream)) is None:
                del data["stream_name"]
            send.append(data)
        if not send:
            return
        probe_until: int | None = None
        if isinstance(entry, Breaker):
            probe_until = now + PROBE_MS
            self._store.open(digest, probe_until, entry.reason, now)
        opened = self._push(client, send, digest, counts, standing, run)
        if not opened and probe_until is not None:
            self._store.clear(digest, probe_until)

    def _push(self, client: Any, send: list[dict[str, Any]], digest: str, counts: dict[str, int], standing: set[str], run: dict[str, Any]) -> bool:
        total = len(send)
        try:
            result = client.ingest.logs.push(send, request_options=OPTIONS)
            run["sent"] = result.sent
            return False
        except Exception as error:  # noqa: BLE001 -- every failure is a row of the table
            return self._failed(error, total, digest, counts, standing, run)

    def _failed(self, error: Exception, total: int, digest: str, counts: dict[str, int], standing: set[str], run: dict[str, Any]) -> bool:
        """SDK 05's failure table: the reason and the lines it counts, the stop or hold it opens (`True` when one was opened)."""
        if isinstance(error, InvalidPayloadError):
            self._add(counts, "invalid_payload", total)
            return False
        if isinstance(error, ConfigurationError):
            self._add(counts, "config", total)
            standing.add("config")
            return False
        if not isinstance(error, APIError):
            self._add(counts, "internal", total)
            return False
        now = self._now_ms()
        unsent = max(0, total - (error.partial_result.sent if error.partial_result is not None else 0))
        run["sent"] = total - unsent
        if isinstance(error, LogVolumeLimitError):
            self._add(counts, "volume_limit", unsent)
            if error.retry_after is not None:
                until = now + error.retry_after * 1000
            elif error.resumes_at is not None:
                until = int(error.resumes_at.timestamp() * 1000)
            else:
                until = now + HOUR_MS
            run["until"] = self._open(digest, min(until, now + HOUR_MS), "volume_limit")
            return True
        if isinstance(error, RateLimitError):
            self._add(counts, "rate_limited", unsent)
            run["until"] = self._open(digest, now + (error.retry_after * 1000 if error.retry_after is not None else HOLD_MS), "held")
            return True
        if isinstance(error, APIConnectionError):
            self._add(counts, "connection", unsent)
            run["until"] = self._open(digest, now + HOLD_MS, "held")
            return True
        status = error.status
        reason = "internal" if status is None else f"rejected_{status}"
        self._add(counts, reason, unsent)
        if status is not None and (status == 403 or status >= 500):
            run["until"] = self._open(digest, now + HOLD_MS, "held")
            return True
        if status is not None and (isinstance(error, UnexpectedResponseError) or status < 400 or status == 404):
            standing.add(reason)  # a misconfigured ingest URL or an answer the SDK cannot read: no hold, reported once an hour
        return False

    @staticmethod
    def _add(counts: dict[str, int], reason: str, lines: int) -> None:
        if lines > 0:
            counts[reason] = counts.get(reason, 0) + lines

    def _open(self, digest: str, until_ms: int, reason: str) -> int:
        now = self._now_ms()
        self._store.open(digest, until_ms, reason, now)
        return min(until_ms, now + HOUR_MS)

    def _report(self, counts: dict[str, int], standing: set[str], until_ms: int | None, key: str) -> list[str]:
        """At most one report line a flush through the `watchtower15` logger; a standing reason at most hourly."""
        if not counts:
            return []
        now = self._now_ms()
        due: dict[str, int] = {}
        for reason, lines in counts.items():
            if reason not in standing:
                due[reason] = lines
                continue
            last = self._store.last_reported(key, reason)
            if last is None or now - last >= HOUR_MS:
                due[reason] = lines
                self._store.mark_reported(key, reason, now)
        if not due:
            return []
        message = "WatchTower15 logs: lines not sent: " + ", ".join(f"{reason} {lines}" for reason, lines in due.items())
        extra: dict[str, Any] = {"wt15_report": True, "wt15_lines": due}
        if until_ms is not None:
            at = datetime.fromtimestamp(until_ms // 1000, UTC)
            extra["wt15_until"] = at.strftime("%Y-%m-%dT%H:%M:%S") + f".{until_ms % 1000:03d}Z"
        logging.getLogger(_REPORT_LOGGER).warning(message, extra=extra)
        return [message]
