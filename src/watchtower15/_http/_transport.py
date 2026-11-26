"""The transport seam (Plan WT15-SDK-00014 D4): `send(request, options) -> response`. `HttpxTransport` and `AsyncHttpxTransport` are the defaults; the fakes implement the protocols.

A request carries its credential as a callable (`authorization`), never as a header value: the sender never holds the token in a frame, so no traceback of a raised error can show it."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class TransportOptions:
    """The two bounds of one attempt, in seconds."""

    timeout: float
    connect_timeout: float


@dataclass(frozen=True, slots=True)
class TransportRequest:
    """One request. `headers` never holds `Authorization`: `all_headers()` adds it, at the moment a transport needs it."""

    method: str
    url: str
    headers: Mapping[str, str]
    body: bytes | None = None
    authorization: Callable[[], str | None] | None = field(default=None, repr=False)

    def all_headers(self) -> dict[str, str]:
        """The headers with `Authorization: Bearer <token>`: call it in the frame that sends, and let it go."""
        out = dict(self.headers)
        token = self.authorization() if self.authorization is not None else None
        if token is not None:
            out["Authorization"] = "Bearer " + token
        return out


@dataclass(frozen=True, slots=True)
class TransportResponse:
    """What came back: the status, the headers (names lower-cased, repeated ones joined by `, `) and the whole body."""

    status_code: int
    headers: Mapping[str, str]
    body: bytes


class Transport(Protocol):
    """Sends one request and returns its answer, or raises `APIConnectionError` (`was_sent` false for a connect error or connect timeout)."""

    def send(self, request: TransportRequest, options: TransportOptions) -> TransportResponse: ...

    def close(self) -> None: ...


class AsyncTransport(Protocol):
    """`Transport` for `AsyncClient`."""

    async def send(self, request: TransportRequest, options: TransportOptions) -> TransportResponse: ...

    async def aclose(self) -> None: ...
