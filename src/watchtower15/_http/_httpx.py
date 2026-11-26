"""The default transports, on httpx2 (Plan WT15-SDK-00014 D4): no redirect is followed, the body is read as a stream and aborted past 16 MiB, TLS verification is always on (a private
CA through an injected client's `verify`). `was_sent` is false on a connect error or a connect timeout, true otherwise.

httpx2's exceptions hold the request, `Authorization` included, and `raise ... from None` still leaves one in `__context__`: so the attempt returns its outcome and the error is raised
outside the `except` block, with nothing chained and no frame of the raised error holding a credential."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NoReturn

import httpx2

from watchtower15._core import _fork
from watchtower15._http._transport import TransportOptions, TransportRequest, TransportResponse
from watchtower15.errors import APIConnectionError, APITimeoutError

MAX_BODY_BYTES = 16 * 1024 * 1024
_NOT_SENT = (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout, httpx2.UnsupportedProtocol, httpx2.ProxyError)


@dataclass(frozen=True, slots=True)
class _Failure:
    """What an attempt that got no answer returns (never the exception itself)."""

    was_sent: bool
    timeout: bool
    too_large: bool
    reason: str


def _headers(response: httpx2.Response) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in response.headers.multi_items():
        key = name.lower()
        out[key] = f"{out[key]}, {value}" if key in out else value
    return out


def _failure(error: Exception) -> _Failure:
    was_sent = not isinstance(error, _NOT_SENT)
    timeout = isinstance(error, httpx2.TimeoutException)
    return _Failure(was_sent, timeout, False, type(error).__name__)


def _raise(failure: _Failure) -> NoReturn:
    if failure.too_large:
        raise APIConnectionError("WatchTower15 API: the response is larger than 16 MiB and was not read.", was_sent=True, response_too_large=True, reason="response_too_large")
    if failure.timeout:
        raise APITimeoutError(f"WatchTower15 API: the request timed out ({failure.reason}).", was_sent=failure.was_sent, reason=failure.reason)
    raise APIConnectionError(f"WatchTower15 API: no answer ({failure.reason}).", was_sent=failure.was_sent, reason=failure.reason)


class HttpxTransport:
    """The synchronous default."""

    def __init__(self, client: httpx2.Client | None = None) -> None:
        self._owns = client is None
        self._client = client if client is not None else httpx2.Client(follow_redirects=False)
        _fork.register(self)

    def reinit_after_fork(self) -> None:
        """In a forked child: a new httpx2 client, the inherited one dropped without being closed (closing would shut sockets the parent still uses). An injected client stays the caller's."""
        if self._owns:
            self._client = httpx2.Client(follow_redirects=False)

    def _attempt(self, request: TransportRequest, options: TransportOptions) -> TransportResponse | _Failure:
        headers = request.all_headers()
        timeout = httpx2.Timeout(options.timeout, connect=options.connect_timeout)
        try:
            with self._client.stream(request.method, request.url, headers=headers, content=request.body, timeout=timeout, follow_redirects=False) as response:
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BODY_BYTES:
                        return _Failure(True, False, True, "response_too_large")
                    chunks.append(chunk)
                return TransportResponse(response.status_code, _headers(response), b"".join(chunks))
        except Exception as error:  # noqa: BLE001 -- every httpx2 failure is an answer-less attempt; nothing of it is kept
            return _failure(error)

    def send(self, request: TransportRequest, options: TransportOptions) -> TransportResponse:
        outcome = self._attempt(request, options)
        if isinstance(outcome, _Failure):
            _raise(outcome)
        return outcome

    def close(self) -> None:
        if self._owns:
            self._client.close()


class AsyncHttpxTransport:
    """The asynchronous default."""

    def __init__(self, client: httpx2.AsyncClient | None = None) -> None:
        self._owns = client is None
        self._client = client if client is not None else httpx2.AsyncClient(follow_redirects=False)
        _fork.register(self)

    def reinit_after_fork(self) -> None:
        """In a forked child: a new httpx2 client, the inherited one dropped without being closed. An injected client stays the caller's."""
        if self._owns:
            self._client = httpx2.AsyncClient(follow_redirects=False)

    async def _attempt(self, request: TransportRequest, options: TransportOptions) -> TransportResponse | _Failure:
        headers = request.all_headers()
        timeout = httpx2.Timeout(options.timeout, connect=options.connect_timeout)
        try:
            async with self._client.stream(request.method, request.url, headers=headers, content=request.body, timeout=timeout, follow_redirects=False) as response:
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_BODY_BYTES:
                        return _Failure(True, False, True, "response_too_large")
                    chunks.append(chunk)
                return TransportResponse(response.status_code, _headers(response), b"".join(chunks))
        except Exception as error:  # noqa: BLE001 -- see HttpxTransport._attempt
            return _failure(error)

    async def send(self, request: TransportRequest, options: TransportOptions) -> TransportResponse:
        outcome = await self._attempt(request, options)
        if isinstance(outcome, _Failure):
            _raise(outcome)
        return outcome

    async def aclose(self) -> None:
        if self._owns:
            await self._client.aclose()
