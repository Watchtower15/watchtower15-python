"""Test fakes (Plan WT15-SDK-00014 D22): `FakeClient`, `AsyncFakeClient`, `MockTransport` and `FakeAggregator`; each integration honours `fake=True`."""

from watchtower15.testing._fakes import FAKE_API_KEY, FAKE_LOGS_TOKEN, FAKE_METRICS_TOKEN, AsyncFakeClient, FakeAggregator, FakeClient, FakeClock
from watchtower15.testing._mock import AsyncMockTransport, MockTransport, RecordedRequest

__all__ = [
    "FAKE_API_KEY",
    "FAKE_LOGS_TOKEN",
    "FAKE_METRICS_TOKEN",
    "AsyncFakeClient",
    "AsyncMockTransport",
    "FakeAggregator",
    "FakeClient",
    "FakeClock",
    "MockTransport",
    "RecordedRequest",
]
