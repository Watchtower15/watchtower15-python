"""`client.ingest.metrics.push()`, `.list()` and `client.ingest.logs.push()` (Plan WT15-SDK-00014 D16), sync and async. Caps, ages and the cut length are `_generated/_house.py`'s."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast

from watchtower15._generated._house import HOUSE
from watchtower15._http import _mapper
from watchtower15._http._sender import AsyncSender, Sender, require_credential
from watchtower15._types import RequestOptions
from watchtower15.errors import APIError, ConfigurationError
from watchtower15.ingest import _chunks, _encode
from watchtower15.ingest._result import IngestResult, MetricSourceListing

_CAPS = cast("dict[str, Any]", HOUSE["caps"])
BACKFILL_AGE_DAYS: int = _CAPS["backfill_age_days"]
MAX_METRIC_POINTS: int = _CAPS["metrics"]["max_items"]
MAX_METRIC_BYTES: int = _CAPS["metrics"]["max_bytes"]
MAX_LOG_LINES: int = _CAPS["logs"]["max_items"]
MAX_LOG_BYTES: int = _CAPS["logs"]["max_bytes"]
MAX_TEXT_BYTES: int = _CAPS["message_bytes"]
_METRICS_PATH = "/api/metric-sources/ingest"
_LOGS_PATH = "/api/log-sources/ingest"
_METRICS = "metrics_token"
_LOGS = "logs_token"


def _data(body: Mapping[str, Any]) -> Mapping[str, Any]:
    inner = body.get("data")
    return cast("dict[str, Any]", inner) if isinstance(inner, dict) else {}


def _options(options: RequestOptions | None) -> RequestOptions | None:
    """A caller's key goes in the `idempotency_key` argument, never in `request_options`."""
    if options is not None and "idempotency_key" in options:
        raise ConfigurationError("Pass the key as the `idempotency_key` argument, not in `request_options`.")
    return options


def _metric_items(points: Sequence[object], now: float) -> tuple[list[str], list[bool]]:
    cutoff = now - BACKFILL_AGE_DAYS * 86400
    items: list[str] = []
    old: list[bool] = []
    for index, point in enumerate(points):
        text, backfill = _encode.encode_point(index, point, cutoff)
        items.append(text)
        old.append(backfill)
    return items, old


def _log_items(lines: Sequence[object]) -> list[str]:
    return [_encode.encode_line(index, line, MAX_TEXT_BYTES) for index, line in enumerate(lines)]


class _Base:
    def __init__(self, sender: Sender, ingest_url: str) -> None:
        self._sender = sender
        self._url = ingest_url

    def _push(
        self, kind: str, operation: str, path: str, credential: str, items: list[str], backfill: list[bool], envelope: str, max_items: int, max_bytes: int,
        key: str | None, options: RequestOptions | None,
    ) -> IngestResult:  # fmt: skip
        if not items:
            return IngestResult.empty(kind)
        _chunks.check_caller_key(key)
        chunks = _chunks.plan(items, backfill, envelope, max_items, max_bytes)
        keys = _chunks.Keys(self._sender.core.secrets.token_hash(credential) or "", key, len(chunks))
        run = _chunks.Run(kind)
        for index, chunk in enumerate(chunks):
            chunk_key = keys.of(index, chunk)
            try:
                answer = self._sender.execute(
                    _mapper.INGEST, credential, operation, "POST", self._url + path, "idempotent_write", chunk.body(), {"Content-Type": "application/json", "Idempotency-Key": chunk_key}, options
                )
            except APIError as error:
                run.fail(error)
                raise
            run.add(chunk, chunk_key, answer)
        return run.result()


class MetricsPublisher(_Base):
    """`client.ingest.metrics`."""

    def push(self, points: Sequence[Mapping[str, Any]], *, idempotency_key: str | None = None, request_options: RequestOptions | None = None) -> IngestResult:
        """Send points in chunks of at most 1,000 points and 1,000,000 bytes; a point older than 30 days is keyed by its content so a rebuilt bucket is the same send. `push([])` sends nothing."""
        if not points:
            return IngestResult.empty("metrics")
        require_credential(self._sender.core.secrets, _METRICS, "ingest.metrics.push")
        options = _options(request_options)
        items, backfill = _metric_items(points, self._sender.core.clock.now())
        return self._push("metrics", "ingest.metrics.push", _METRICS_PATH, _METRICS, items, backfill, "points", MAX_METRIC_POINTS, MAX_METRIC_BYTES, idempotency_key, options)

    def list(self, *, request_options: RequestOptions | None = None) -> MetricSourceListing:
        """The metrics of the source behind the token and its limits."""
        require_credential(self._sender.core.secrets, _METRICS, "ingest.metrics.list")
        if request_options is not None and "idempotency_key" in request_options:
            raise ConfigurationError("`idempotency_key` is for a write; ingest.metrics.list is a read.")
        answer = self._sender.execute(_mapper.INGEST, _METRICS, "ingest.metrics.list", "GET", self._url + _METRICS_PATH, "read", None, None, request_options)
        return MetricSourceListing.from_data(_data(answer.data), answer.info)


class LogsPublisher(_Base):
    """`client.ingest.logs`."""

    def push(self, lines: Sequence[Mapping[str, Any]], *, idempotency_key: str | None = None, request_options: RequestOptions | None = None) -> IngestResult:
        """Send lines in chunks of at most 1,000 lines and 5,000,000 bytes. `push([])` sends nothing."""
        if not lines:
            return IngestResult.empty("logs")
        require_credential(self._sender.core.secrets, _LOGS, "ingest.logs.push")
        options = _options(request_options)
        return self._push("logs", "ingest.logs.push", _LOGS_PATH, _LOGS, _log_items(lines), [False] * len(lines), "lines", MAX_LOG_LINES, MAX_LOG_BYTES, idempotency_key, options)


class _AsyncBase:
    def __init__(self, sender: AsyncSender, ingest_url: str) -> None:
        self._sender = sender
        self._url = ingest_url

    async def _push(
        self, kind: str, operation: str, path: str, credential: str, items: list[str], backfill: list[bool], envelope: str, max_items: int, max_bytes: int,
        key: str | None, options: RequestOptions | None,
    ) -> IngestResult:  # fmt: skip
        if not items:
            return IngestResult.empty(kind)
        _chunks.check_caller_key(key)
        chunks = _chunks.plan(items, backfill, envelope, max_items, max_bytes)
        keys = _chunks.Keys(self._sender.core.secrets.token_hash(credential) or "", key, len(chunks))
        run = _chunks.Run(kind)
        for index, chunk in enumerate(chunks):
            chunk_key = keys.of(index, chunk)
            try:
                answer = await self._sender.execute(
                    _mapper.INGEST, credential, operation, "POST", self._url + path, "idempotent_write", chunk.body(), {"Content-Type": "application/json", "Idempotency-Key": chunk_key}, options
                )
            except APIError as error:
                run.fail(error)
                raise
            run.add(chunk, chunk_key, answer)
        return run.result()


class AsyncMetricsPublisher(_AsyncBase):
    """`client.ingest.metrics` on `AsyncClient`."""

    async def push(self, points: Sequence[Mapping[str, Any]], *, idempotency_key: str | None = None, request_options: RequestOptions | None = None) -> IngestResult:
        """`MetricsPublisher.push()`, awaited."""
        if not points:
            return IngestResult.empty("metrics")
        require_credential(self._sender.core.secrets, _METRICS, "ingest.metrics.push")
        options = _options(request_options)
        items, backfill = _metric_items(points, self._sender.core.clock.now())
        return await self._push("metrics", "ingest.metrics.push", _METRICS_PATH, _METRICS, items, backfill, "points", MAX_METRIC_POINTS, MAX_METRIC_BYTES, idempotency_key, options)

    async def list(self, *, request_options: RequestOptions | None = None) -> MetricSourceListing:
        """`MetricsPublisher.list()`, awaited."""
        require_credential(self._sender.core.secrets, _METRICS, "ingest.metrics.list")
        if request_options is not None and "idempotency_key" in request_options:
            raise ConfigurationError("`idempotency_key` is for a write; ingest.metrics.list is a read.")
        answer = await self._sender.execute(_mapper.INGEST, _METRICS, "ingest.metrics.list", "GET", self._url + _METRICS_PATH, "read", None, None, request_options)
        return MetricSourceListing.from_data(_data(answer.data), answer.info)


class AsyncLogsPublisher(_AsyncBase):
    """`client.ingest.logs` on `AsyncClient`."""

    async def push(self, lines: Sequence[Mapping[str, Any]], *, idempotency_key: str | None = None, request_options: RequestOptions | None = None) -> IngestResult:
        """`LogsPublisher.push()`, awaited."""
        if not lines:
            return IngestResult.empty("logs")
        require_credential(self._sender.core.secrets, _LOGS, "ingest.logs.push")
        options = _options(request_options)
        return await self._push("logs", "ingest.logs.push", _LOGS_PATH, _LOGS, _log_items(lines), [False] * len(lines), "lines", MAX_LOG_LINES, MAX_LOG_BYTES, idempotency_key, options)


class IngestServices:
    """`client.ingest`."""

    def __init__(self, sender: Sender, ingest_url: str) -> None:
        self.metrics = MetricsPublisher(sender, ingest_url)
        self.logs = LogsPublisher(sender, ingest_url)


class AsyncIngestServices:
    """`client.ingest` on `AsyncClient`."""

    def __init__(self, sender: AsyncSender, ingest_url: str) -> None:
        self.metrics = AsyncMetricsPublisher(sender, ingest_url)
        self.logs = AsyncLogsPublisher(sender, ingest_url)
