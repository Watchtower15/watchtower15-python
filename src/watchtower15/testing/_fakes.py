"""`FakeClient`, `AsyncFakeClient` and `FakeAggregator` (Plan WT15-SDK-00014 D22): clients with placeholder credentials of valid shape and a transport of their own, which never sleep and never leave
the process. Ingest pushes are answered with a synthetic accepted envelope, every other operation from `queue(operation_id, response)`. A failed assertion is an `AssertionError`."""

from __future__ import annotations

import zlib
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any, cast

from watchtower15._client import AsyncClient, Client
from watchtower15._clock import SystemClock
from watchtower15._http._transport import TransportResponse
from watchtower15.metrics import Aggregator, FlushReport
from watchtower15.testing._mock import AsyncMockTransport, MockTransport, RecordedRequest

_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _api_key() -> str:
    body = "f" * 64
    number = zlib.crc32(body.encode())
    out = ""
    while number > 0:
        out = _BASE62[number % 62] + out
        number //= 62
    return "wt15ak_" + body + out.rjust(6, "0")


FAKE_API_KEY = _api_key()
FAKE_METRICS_TOKEN = "wt15ms_" + "f" * 64
FAKE_LOGS_TOKEN = "wt15ls_" + "f" * 64


def _items(body: Any, key: str) -> list[dict[str, Any]]:
    """The objects under `key` of a decoded push body."""
    if isinstance(body, dict):
        value: Any = cast("dict[str, Any]", body).get(key, [])
        if isinstance(value, list):
            return [cast("dict[str, Any]", item) for item in cast("list[Any]", value) if isinstance(item, dict)]
    return []


class FakeClock:
    """A clock whose `sleep()` moves `now()` and returns at once."""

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


class _Script:
    """What both fakes share: the per-operation queue, the automatic ingest answers, the call log and its assertions."""

    transport: MockTransport

    def __init__(self, transport: MockTransport) -> None:
        self.transport = transport
        self._queues: dict[str, deque[TransportResponse]] = {}
        transport.answer = self._answer  # type: ignore[method-assign]

    def queue(self, operation_id: str, response: TransportResponse | Mapping[str, Any] | list[Any] | None = None) -> None:
        """Queue the answer of the next call of `operation_id`: a `MockTransport.json(...)`-style response, or a plain value (answered as `{"data": value}`)."""
        answer = response if isinstance(response, TransportResponse) else MockTransport.envelope(response)
        self._queues.setdefault(operation_id, deque()).append(answer)

    def _answer(self, recorded: RecordedRequest) -> TransportResponse:
        if recorded.operation == "ingest.metrics.push":
            return MockTransport.metrics_accepted(len(_items(recorded.body, "points")))
        if recorded.operation == "ingest.logs.push":
            return MockTransport.logs_accepted(len(_items(recorded.body, "lines")))
        queued = self._queues.get(recorded.operation)
        if not queued:
            raise AssertionError(f'FakeClient: nothing is queued for {recorded.operation}: queue("{recorded.operation}", …) before calling it')
        return queued.popleft()

    def calls(self, operation_id: str | None = None) -> list[RecordedRequest]:
        """Every request made, or those of one operation."""
        return [r for r in self.transport.requests if operation_id is None or r.operation == operation_id]

    def assert_called(self, operation_id: str, where: Mapping[str, Any] | Callable[[RecordedRequest], bool] | None = None, times: int | None = None) -> None:
        """Assert the operation was called (`times` times when given) by a call whose parameters (the query and the body) hold `where`'s items, or for which `where` returns true."""
        matching = [r for r in self.calls(operation_id) if where is None or (where(r) if callable(where) else all(r.params.get(k) == v for k, v in where.items()))]
        if times is not None and len(matching) != times:
            raise AssertionError(f"{operation_id} was expected {times} time(s) and was called {len(matching)} time(s){' with those parameters' if where is not None else ''}; calls: {self._summary()}")
        if times is None and not matching:
            raise AssertionError(f"{operation_id} was not called{' with those parameters' if where is not None else ''}; calls: {self._summary()}")

    def assert_not_called(self) -> None:
        """Assert nothing was called."""
        if self.transport.requests:
            raise AssertionError(f"nothing should have been called; calls: {self._summary()}")

    def pushed_points(self) -> list[dict[str, Any]]:
        """Every metric point pushed, in order."""
        return [p for r in self.calls("ingest.metrics.push") for p in _items(r.body, "points")]

    def pushed_lines(self) -> list[dict[str, Any]]:
        """Every log line pushed, in order."""
        return [line for r in self.calls("ingest.logs.push") for line in _items(r.body, "lines")]

    def assert_pushed(self, kind: str | None = None) -> None:
        """Assert a push was made (`metrics` or `logs`, or either)."""
        if not ((kind in (None, "metrics") and self.pushed_points()) or (kind in (None, "logs") and self.pushed_lines())):
            raise AssertionError(f"nothing was pushed{' (' + kind + ')' if kind else ''}; calls: {self._summary()}")

    def assert_nothing_pushed(self) -> None:
        """Assert no point and no line was pushed."""
        if self.pushed_points() or self.pushed_lines():
            raise AssertionError(f"something was pushed: {len(self.pushed_points())} point(s), {len(self.pushed_lines())} line(s)")

    def _summary(self) -> str:
        return ", ".join(r.operation for r in self.transport.requests) or "none"


class FakeClient(Client, _Script):
    """A `Client` on a transport of its own: placeholder credentials of valid shape, no network, no sleeping."""

    def __init__(self, **kwargs: Any) -> None:
        transport = MockTransport()
        self.fake_clock = FakeClock()
        Client.__init__(self, api_key=FAKE_API_KEY, metrics_token=FAKE_METRICS_TOKEN, logs_token=FAKE_LOGS_TOKEN, _clock=self.fake_clock, _transport=transport, **kwargs)
        _Script.__init__(self, transport)

    def __repr__(self) -> str:
        return "FakeClient()"


class AsyncFakeClient(AsyncClient, _Script):
    """An `AsyncClient` on a transport of its own, as `FakeClient`."""

    def __init__(self, **kwargs: Any) -> None:
        transport = AsyncMockTransport()
        self.fake_clock = FakeClock()
        AsyncClient.__init__(self, api_key=FAKE_API_KEY, metrics_token=FAKE_METRICS_TOKEN, logs_token=FAKE_LOGS_TOKEN, _clock=self.fake_clock, _transport=transport, **kwargs)
        _Script.__init__(self, transport)

    def __repr__(self) -> str:
        return "AsyncFakeClient()"


class FakeAggregator(Aggregator):
    """An `Aggregator` that records what it was told and whose `flush()` is always final, into its `FakeClient`."""

    def __init__(self, client: FakeClient | None = None, **kwargs: Any) -> None:
        self.client = client if client is not None else FakeClient()
        kwargs.setdefault("flush_interval", None)
        super().__init__(self.client, _clock=SystemClock(), **kwargs)
        self._increments: list[tuple[str, int]] = []
        self._gauges: list[tuple[str, float]] = []

    def increment(self, key: str, by: int = 1) -> None:
        self._increments.append((key, by))
        super().increment(key, by)

    def gauge(self, key: str, value: float) -> None:
        self._gauges.append((key, value))
        super().gauge(key, value)

    def flush(self, final: bool = False) -> FlushReport:
        return super().flush(final=True)

    def increments(self) -> list[tuple[str, int]]:
        """Every `increment()` as `(key, by)`, in order."""
        return list(self._increments)

    def gauges(self) -> list[tuple[str, float]]:
        """Every `gauge()` as `(key, value)`, in order."""
        return list(self._gauges)

    def assert_incremented(self, key: str, by: int | None = None, times: int | None = None) -> None:
        """Assert `key` was incremented (by `by` when given, `times` times when given)."""
        matching = [n for k, n in self._increments if k == key and (by is None or n == by)]
        if (times is not None and len(matching) != times) or (times is None and not matching):
            raise AssertionError(f"{key} was expected incremented{'' if by is None else ' by ' + str(by)}{'' if times is None else ' ' + str(times) + ' time(s)'}; recorded: {self._increments}")

    def assert_gauge_set(self, key: str, value: float | None = None) -> None:
        """Assert `key` was set as a gauge (to `value` when given)."""
        if not any(k == key and (value is None or v == value) for k, v in self._gauges):
            raise AssertionError(f"{key} was expected set{'' if value is None else ' to ' + str(value)}; recorded: {self._gauges}")

    def assert_nothing_recorded(self) -> None:
        """Assert nothing was incremented or set."""
        if self._increments or self._gauges:
            raise AssertionError(f"nothing should have been recorded; recorded: {self._increments} {self._gauges}")
