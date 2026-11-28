"""Fakes the unit tests share: a transport that answers from a script and records what it was sent, for the sync and the async sender."""

from __future__ import annotations

import json
import random
from collections.abc import Mapping
from typing import Any

from conftest import API_KEY, LOGS_TOKEN, METRICS_TOKEN, FakeClock

from watchtower15._core.options import ClientOptions
from watchtower15._core.secrets import Secrets
from watchtower15._http._sender import AsyncSender, Sender, SenderCore
from watchtower15._http._transport import TransportOptions, TransportRequest, TransportResponse
from watchtower15.errors import APIConnectionError

OPTIONS = ClientOptions("https://rest.test/v1", "https://ingest.test", 15.0, 2.0, 2, None)


def reply(status: int = 200, body: object | None = None, headers: Mapping[str, str] | None = None, raw: bytes | None = None) -> TransportResponse:
    payload = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())
    h = {"content-type": "application/json"} if raw is None and body is not None else {}
    h.update({k.lower(): v for k, v in (headers or {}).items()})
    return TransportResponse(status, h, payload)


def problem(status: int, code: str, headers: Mapping[str, str] | None = None, **extra: Any) -> TransportResponse:
    return reply(status, {"code": code, "status": status, "detail": f"{code} detail", **extra}, {"content-type": "application/problem+json", **(headers or {})})


class Script:
    """A script of answers (a `TransportResponse` or an `APIConnectionError`), taken in order; the last one repeats."""

    def __init__(self, *items: TransportResponse | APIConnectionError) -> None:
        self.items = list(items)
        self.requests: list[tuple[str, str, dict[str, str], bytes | None]] = []
        self.options: list[TransportOptions] = []

    def next(self, request: TransportRequest, options: TransportOptions) -> TransportResponse:
        self.requests.append((request.method, request.url, request.all_headers(), request.body))
        self.options.append(options)
        item = self.items.pop(0) if len(self.items) > 1 else self.items[0]
        if isinstance(item, APIConnectionError):
            raise item
        return item


class FakeTransport(Script):
    def send(self, request: TransportRequest, options: TransportOptions) -> TransportResponse:
        return self.next(request, options)

    def close(self) -> None:
        pass


class FakeAsyncTransport(Script):
    async def send(self, request: TransportRequest, options: TransportOptions) -> TransportResponse:
        return self.next(request, options)

    async def aclose(self) -> None:
        pass


def core(clock: FakeClock, secrets: Secrets | None = None, seed: int = 7) -> SenderCore:
    return SenderCore(OPTIONS, secrets or Secrets(API_KEY, METRICS_TOKEN, LOGS_TOKEN, clock), clock, lambda: "watchtower15-python/test", random.Random(seed))


def sync_sender(script: Script, clock: FakeClock, secrets: Secrets | None = None) -> Sender:
    return Sender(core(clock, secrets), script)  # type: ignore[arg-type]


def async_sender(script: Script, clock: FakeClock, secrets: Secrets | None = None) -> AsyncSender:
    return AsyncSender(core(clock, secrets), script)  # type: ignore[arg-type]
