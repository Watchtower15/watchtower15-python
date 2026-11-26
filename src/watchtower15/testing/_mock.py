"""`MockTransport` (Plan WT15-SDK-00014 D22): a transport that answers from what a test queued and records every request it was sent, `Authorization` masked and a body decoded."""

from __future__ import annotations

import gzip
import json
import re
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

from watchtower15._core.credentials import CredentialFormat
from watchtower15._generated._operations import OPERATIONS
from watchtower15._http._transport import TransportOptions, TransportRequest, TransportResponse

INGEST_OPERATIONS = {
    ("POST", "/api/metric-sources/ingest"): "ingest.metrics.push",
    ("GET", "/api/metric-sources/ingest"): "ingest.metrics.list",
    ("POST", "/api/log-sources/ingest"): "ingest.logs.push",
}
_PLACEHOLDER = re.compile(r"\{[^{}]+\}")
_TEMPLATES = [(row["method"], re.compile("^" + _PLACEHOLDER.sub("[^/]+", re.escape(row["path"]).replace(r"\{", "{").replace(r"\}", "}")) + "$"), operation) for operation, row in OPERATIONS.items()]


def operation_of(method: str, path: str) -> str:
    """The operation id of a request: a `/v1` operation of the table, an ingest publisher, or `unknown`; `path` has its API prefix removed (`/v1`)."""
    base = path[3:] if path.startswith("/v1/") else path
    if (method, path) in INGEST_OPERATIONS:
        return INGEST_OPERATIONS[(method, path)]
    for verb, pattern, operation in _TEMPLATES:
        if verb == method and pattern.match(base):
            return operation
    return "unknown"


@dataclass(frozen=True, slots=True)
class RecordedRequest:
    """One request the transport was sent: `Authorization` masked, the body decoded (a gzipped ingest body included), the operation named."""

    operation: str
    method: str
    url: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: Any | None
    options: TransportOptions
    params: dict[str, Any] = field(default_factory=dict[str, Any])


def record(request: TransportRequest, options: TransportOptions) -> RecordedRequest:
    """Describe a request for assertions; never keeps the token."""
    parts = urlsplit(request.url)
    headers = {key: value for key, value in request.headers.items()}
    token = request.authorization() if request.authorization is not None else None
    if token is not None:
        headers["Authorization"] = "Bearer " + CredentialFormat.mask(token)
    body: Any | None = None
    if request.body:
        raw = request.body
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw
    query: dict[str, list[str]] = parse_qs(parts.query, keep_blank_values=True)
    params: dict[str, Any] = {k: (v[0] if len(v) == 1 else v) for k, v in query.items()}
    as_object: Any = body
    if isinstance(as_object, dict):
        params.update(cast("dict[str, Any]", as_object))
    return RecordedRequest(operation_of(request.method, parts.path), request.method, request.url, parts.path, query, headers, body, options, params)


class MockTransport:
    """A sync transport answering from a queue (`append()`), recording what it was sent in `requests`. An empty queue is an `AssertionError` naming the request."""

    def __init__(self) -> None:
        self.requests: list[RecordedRequest] = []
        self._queue: deque[TransportResponse] = deque()

    def append(self, response: TransportResponse) -> MockTransport:
        """Queue an answer for the next request."""
        self._queue.append(response)
        return self

    @staticmethod
    def json(body: Any, status: int = 200, headers: Mapping[str, str] | None = None) -> TransportResponse:
        """An answer with a JSON body."""
        return TransportResponse(status, {"content-type": "application/json", **{k.lower(): v for k, v in (headers or {}).items()}}, json.dumps(body).encode())

    @staticmethod
    def envelope(data: Any, status: int = 200, headers: Mapping[str, str] | None = None) -> TransportResponse:
        """A /v1 success: `{"data": …}`."""
        return MockTransport.json({"data": data}, status, headers)

    @staticmethod
    def problem(status: int, code: str, detail: str = "", headers: Mapping[str, str] | None = None) -> TransportResponse:
        """A /v1 failure: `application/problem+json`."""
        return MockTransport.json({"code": code, "status": status, "detail": detail or code}, status, {"content-type": "application/problem+json", **(headers or {})})

    @staticmethod
    def metrics_accepted(points: int = 1, rejected: Mapping[str, int] | None = None) -> TransportResponse:
        """A metrics ingest success."""
        return MockTransport.json({"status": "success", "data": {"accepted": True, "batch_id": "fake-batch", "points": points, "rejected": dict(rejected or {})}})

    @staticmethod
    def logs_accepted(lines: int = 1) -> TransportResponse:
        """A logs ingest success."""
        return MockTransport.json({"status": "success", "data": {"accepted": True, "batch_id": "fake-batch", "lines": lines}})

    def answer(self, recorded: RecordedRequest) -> TransportResponse:
        """The answer for a recorded request: the next queued one."""
        if not self._queue:
            raise AssertionError(f"MockTransport: no answer is queued for {recorded.operation} ({recorded.method} {recorded.path})")
        return self._queue.popleft()

    def send(self, request: TransportRequest, options: TransportOptions) -> TransportResponse:
        recorded = record(request, options)
        self.requests.append(recorded)
        return self.answer(recorded)

    def close(self) -> None:
        return


class AsyncMockTransport(MockTransport):
    """`MockTransport` for `AsyncClient`."""

    async def send(self, request: TransportRequest, options: TransportOptions) -> TransportResponse:  # type: ignore[override]
        recorded = record(request, options)
        self.requests.append(recorded)
        return self.answer(recorded)

    async def aclose(self) -> None:
        return
