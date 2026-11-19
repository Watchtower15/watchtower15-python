"""Shared by the FastAPI tests: a mock wire that records each request's path, thread and body, and the guard against any connection beyond loopback."""

from __future__ import annotations

import gzip
import json
import socket
import threading
from collections.abc import Iterator
from functools import partial
from typing import Any

import httpx2
import pytest

from watchtower15 import Client
from watchtower15._core import user_agent
from watchtower15.integrations import _common
from watchtower15.logs._breaker import STORE

OK_METRICS = {"status": "success", "data": {"accepted": True, "points": 1, "rejected": {}}}


class Wire:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(gzip.decompress(request.content)) if request.content else None
        self.requests.append({"path": request.url.path, "thread": threading.get_ident(), "body": body, "agent": request.headers.get("user-agent", "")})
        return httpx2.Response(200, json=OK_METRICS)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Iterator[Wire]:
    wire = Wire()
    monkeypatch.setattr(_common, "Client", partial(Client, http_client=httpx2.Client(transport=httpx2.MockTransport(wire.handler))))
    for name in ("WT15_API_KEY", "WT15_METRICS_TOKEN", "WT15_LOGS_TOKEN", "WT15_API_URL", "WT15_INGEST_URL"):
        monkeypatch.delenv(name, raising=False)
    STORE.reinit_after_fork()
    user_agent.reset_framework()
    yield wire


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    real = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"a test tried to connect to {address!r}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
