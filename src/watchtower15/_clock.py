"""The clock seam (Plan WT15-SDK-00014 D33), private: every time the SDK reads and every wait it takes goes through one object, so the unit tests, the fakes and
the conformance runner move time without sleeping. Not public API."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable
from typing import Protocol


class Clock(Protocol):
    """`now()` in seconds since the epoch, `sleep()` and `async_sleep()` of a number of seconds."""

    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...

    def async_sleep(self, seconds: float) -> Awaitable[None]: ...


class SystemClock:
    """The default: `time.time`, `time.sleep` and `asyncio.sleep`."""

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def async_sleep(self, seconds: float) -> Awaitable[None]:
        return asyncio.sleep(seconds)
