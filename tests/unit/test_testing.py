"""T1 and T2 (Plan WT15-SDK-00014 §9): the fakes."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from watchtower15 import CredentialFormat, NotFoundError
from watchtower15.testing import FAKE_API_KEY, AsyncFakeClient, FakeAggregator, FakeClient, MockTransport

VIEW = {"active": True, "created_at": 1_798_761_600_000, "name": "ops", "signing_secret_rotated_at": None, "signing_secret_set": False, "type": "slack", "uuid": "u-1"}


def test_t1_a_fake_client_with_nothing_queued_raises_naming_the_operation_and_a_queued_answer_is_used() -> None:
    client = FakeClient()
    assert all(CredentialFormat.is_api_key(FAKE_API_KEY) for _ in (0,)) and "FakeClient" in repr(client)
    with pytest.raises(AssertionError, match=r"nothing is queued for public\.alarmChannels\.view"):
        client.alarm_channels.view("u-1")
    client.queue("public.alarmChannels.view", VIEW)
    assert client.alarm_channels.view("u-1").name == "ops"
    client.queue("public.alarmChannels.view", MockTransport.problem(404, "not_found"))
    with pytest.raises(NotFoundError):
        client.alarm_channels.view("u-2")
    assert client.fake_clock.sleeps == []  # never sleeps: the 404 is not retried, and a retried one would move the fake clock


def test_t1_calls_and_assertions() -> None:
    client = FakeClient()
    client.assert_not_called()
    client.queue("public.alarmChannels.list", MockTransport.json({"data": [], "next_cursor": None}))
    list(client.alarm_channels.list(limit=5, include_total=True))
    client.assert_called("public.alarmChannels.list", times=1)
    client.assert_called("public.alarmChannels.list", where={"limit": "5"})
    client.assert_called("public.alarmChannels.list", where=lambda call: call.query.get("include_total") == ["1"])
    with pytest.raises(AssertionError, match="was not called"):
        client.assert_called("public.alarmChannels.view")
    with pytest.raises(AssertionError, match="expected 2 time"):
        client.assert_called("public.alarmChannels.list", times=2)
    with pytest.raises(AssertionError, match="with those parameters"):
        client.assert_called("public.alarmChannels.list", where={"limit": "6"})
    with pytest.raises(AssertionError, match="nothing should have been called"):
        client.assert_not_called()
    assert client.calls()[0].headers["Authorization"].startswith("Bearer wt15ak_…") and FAKE_API_KEY[8:] not in str(client.calls()[0].headers)


def test_t1_pushes_are_answered_and_recorded() -> None:
    client = FakeClient()
    client.assert_nothing_pushed()
    with pytest.raises(AssertionError, match="nothing was pushed"):
        client.assert_pushed()
    result = client.ingest.metrics.push([{"metric": "orders.count", "value": 3, "metric_type": "count"}])
    client.ingest.logs.push([{"message": "hello", "level": "info"}])
    assert result.accepted and result.count == 1
    assert client.pushed_points()[0]["metric"] == "orders.count" and client.pushed_lines()[0]["message"] == "hello"
    client.assert_pushed()
    client.assert_pushed("metrics")
    client.assert_pushed("logs")
    with pytest.raises(AssertionError, match="something was pushed"):
        client.assert_nothing_pushed()


def test_t1_the_async_fake_client() -> None:
    async def main() -> None:
        client = AsyncFakeClient()
        with pytest.raises(AssertionError, match=r"nothing is queued for public\.alarmChannels\.view"):
            await client.alarm_channels.view("u-1")
        client.queue("public.alarmChannels.view", VIEW)
        assert (await client.alarm_channels.view("u-1")).name == "ops"
        await client.ingest.metrics.push([{"metric": "a", "value": 1, "metric_type": "count"}])
        client.assert_called("public.alarmChannels.view", times=2)  # the call that found nothing queued was made too
        assert client.pushed_points()[0]["metric"] == "a" and client.fake_clock.sleeps == []

    asyncio.run(main())


def test_t2_a_fake_aggregator_with_the_system_clock_sends_the_open_bucket_to_its_fake_client() -> None:
    aggregator = FakeAggregator(allow_list={"orders.count": "count", "queue.depth": "level"})
    aggregator.assert_nothing_recorded()
    aggregator.increment("orders.count", 2)
    aggregator.increment("orders.count")
    aggregator.gauge("queue.depth", 7)
    assert aggregator.increments() == [("orders.count", 2), ("orders.count", 1)] and aggregator.gauges() == [("queue.depth", 7)]
    aggregator.assert_incremented("orders.count")
    aggregator.assert_incremented("orders.count", by=2, times=1)
    aggregator.assert_gauge_set("queue.depth", 7)
    for call, message in (
        (lambda: aggregator.assert_incremented("nope"), "nope was expected incremented"),
        (lambda: aggregator.assert_gauge_set("queue.depth", 8), "expected set to 8"),
        (lambda: aggregator.assert_nothing_recorded(), "nothing should have been recorded"),
    ):
        with pytest.raises(AssertionError, match=message):
            call()
    report = aggregator.flush()  # always final: the open bucket is sent now
    assert report.buckets_sent == 1 and report.requests == 1
    points: list[dict[str, Any]] = aggregator.client.pushed_points()
    assert {p["metric"]: p["value"] for p in points} == {"orders.count": 3, "queue.depth": 7.0}
