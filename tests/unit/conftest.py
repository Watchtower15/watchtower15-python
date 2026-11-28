"""Shared fixtures: credentials of valid shape (fake: made here, never real) and a clock that moves when it is told to."""

from __future__ import annotations

import socket
import zlib
from typing import Any

import pytest

BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def make_api_key(seed: str = "a") -> str:
    body = (seed * 64)[:64]
    number = zlib.crc32(body.encode("ascii"))
    encoded = ""
    while number > 0:
        encoded = BASE62[number % 62] + encoded
        number //= 62
    return "wt15ak_" + body + encoded.rjust(6, "0")


def make_token(prefix: str, seed: str = "b") -> str:
    return prefix + (seed * 64)[:64]


API_KEY = make_api_key("a")
METRICS_TOKEN = make_token("wt15ms_", "b")
METRICS_TOKEN_2 = make_token("wt15ms_", "d")
LOGS_TOKEN = make_token("wt15ls_", "c")


class FakeClock:
    """A clock the test moves: `sleep()` records the wait and moves `now()` by it, returning at once."""

    def __init__(self, now: float = 1_798_761_600.0) -> None:
        self.current = now
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.current += seconds

    async def async_sleep(self, seconds: float) -> None:
        self.sleep(seconds)

    def advance(self, seconds: float) -> None:
        self.current += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """A unit test reaches loopback or nothing: a connection to any other address fails the test (a default transport must never carry a test to a real host)."""
    real = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"a test tried to connect to {address!r}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
