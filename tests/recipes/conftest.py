"""Shared by the recipe tests: a client on a mock transport and a handler on it, so a record's journey ends in a request body the test can read."""

from __future__ import annotations

import gzip
import json
import socket
from typing import Any

import httpx2
import pytest

from watchtower15 import Client
from watchtower15.logs._breaker import STORE

LOGS_TOKEN = "wt15ls_" + "c" * 64
OK = {"status": "success", "data": {"accepted": True, "lines": 1}}


class Shipped:
    """The lines of every request the handler's client sent."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []

    def lines(self) -> list[dict[str, Any]]:
        return [line for r in self.requests for line in json.loads(gzip.decompress(r.content))["lines"]]


@pytest.fixture
def shipped() -> Shipped:
    return Shipped()


@pytest.fixture
def client(shipped: Shipped) -> Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        shipped.requests.append(request)
        return httpx2.Response(200, json=OK)

    return Client(logs_token=LOGS_TOKEN, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))


@pytest.fixture(autouse=True)
def clean() -> None:
    STORE.reinit_after_fork()


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    real = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"a test tried to connect to {address!r}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
