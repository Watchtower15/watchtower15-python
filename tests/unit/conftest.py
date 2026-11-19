"""Shared fixtures: credentials of valid shape (fake: made here, never real) and a clock that moves when it is told to."""

from __future__ import annotations

import zlib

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
