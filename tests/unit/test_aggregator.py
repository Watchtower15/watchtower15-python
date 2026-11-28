"""M1 to M6 and M9 (Plan WT15-SDK-00014 §9): the aggregator's buckets, keys, status table, refusals, token callable, threads and flush returns."""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from conftest import API_KEY, METRICS_TOKEN, FakeClock

from watchtower15 import AsyncClient, Client, ConfigurationError
from watchtower15.metrics import Aggregator, FlushReport

T0 = 1_798_761_600.0  # a minute boundary
OK = {"status": "success", "data": {"accepted": True, "points": 1, "rejected": {"too_old": 0}}}
Handler = Callable[[httpx2.Request], httpx2.Response]


def ok() -> httpx2.Response:
    return httpx2.Response(200, json=OK)


def setup(clock: FakeClock, *answers: Any, token: Any = METRICS_TOKEN, **options: Any) -> tuple[Aggregator, list[httpx2.Request]]:
    """An aggregator on a client whose transport answers from `answers` (a Response factory or an exception to raise), the last repeating."""
    seen: list[httpx2.Request] = []
    queue = list(answers) or [ok]

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item() if callable(item) else item

    client = Client(api_key=API_KEY, metrics_token=token, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock)
    return Aggregator(client, flush_interval=None, **options), seen


def points(request: httpx2.Request) -> list[dict[str, Any]]:
    return json.loads(gzip.decompress(request.content))["points"]


def test_m1_a_bucket_closes_only_after_the_five_second_grace_and_each_is_one_push(clock: FakeClock) -> None:
    clock.current = T0
    agg, seen = setup(clock)
    for minute in range(3):
        clock.current = T0 + minute * 60 + 10
        agg.increment("orders.count", 2)
        agg.gauge("queue.depth", 5 + minute)
    clock.current = T0 + 3 * 60 + 4  # second 4 of the next minute: bucket 2 is not closed yet
    first = agg.flush()
    assert (first.status, first.buckets_sent, first.requests, first.points) == ("flushed", 2, 2, 2) and len(seen) == 2
    clock.current = T0 + 3 * 60 + 6  # second 6: now it is
    second = agg.flush()
    assert (second.buckets_sent, second.requests) == (1, 1) and len(seen) == 3
    assert [p["recorded_at"] for r in seen for p in points(r)][::2] == [T0 * 1000 + m * 60_000 for m in range(3)]
    assert points(seen[0]) == [
        {"metric": "orders.count", "value": 2, "recorded_at": int(T0 * 1000), "metric_type": "count"},
        {"metric": "queue.depth", "value": 5.0, "recorded_at": int(T0 * 1000), "metric_type": "level"},
    ]
    assert agg.flush().requests == 0 and len(seen) == 3  # nothing is sent twice


def test_m2_a_bucket_resent_after_a_lost_answer_has_the_same_key_and_the_same_bytes(clock: FakeClock) -> None:
    clock.current = T0 + 10
    lost = httpx2.ConnectError("lost")
    agg, seen = setup(clock, lost, ok)
    agg.increment("orders.count", 3)
    clock.current = T0 + 90
    failed = agg.flush()
    assert failed.stop_reason == "transport" and failed.buckets_sent == 0
    clock.current = T0 + 400  # a later run rebuilds the chunk from the kept bucket
    agg.increment("other", 1)
    assert agg.flush().buckets_sent >= 1
    assert seen[0].headers["idempotency-key"] == seen[1].headers["idempotency-key"] and seen[0].content == seen[1].content
    assert seen[0].content[4:8] == b"\x00\x00\x00\x00"  # the gzip header's time field is 0
    assert seen[0].headers["idempotency-key"].startswith("wt15agg-") and len(seen[0].headers["idempotency-key"]) == len("wt15agg-") + 64


def test_m2_the_open_bucket_sent_by_final_flushes_is_keyed_o0_then_o1(clock: FakeClock) -> None:
    clock.current = T0 + 10
    agg, seen = setup(clock)
    agg.increment("orders.count", 1)
    agg.flush(final=True)
    agg.increment("orders.count", 1)
    agg.flush(final=True)
    assert len(seen) == 2

    def key(request: httpx2.Request, n: int) -> str:
        body = json.dumps(points(request), separators=(",", ":"))
        token_hash = hashlib.sha256(METRICS_TOKEN.encode()).hexdigest()
        material = f"{token_hash}|{hashlib.sha256(agg.instance_id.encode()).hexdigest()}|60|{int(T0) // 60}|0|{hashlib.sha256(body.encode()).hexdigest()}|o{n}"
        return "wt15agg-" + hashlib.sha256(material.encode()).hexdigest()

    assert seen[0].headers["idempotency-key"] == key(seen[0], 0) and seen[1].headers["idempotency-key"] == key(seen[1], 1)
    assert seen[0].headers["idempotency-key"] != seen[1].headers["idempotency-key"]


def status(code: int, body: Any = None, headers: dict[str, str] | None = None) -> Callable[[], httpx2.Response]:
    return lambda: httpx2.Response(code, json=body if body is not None else {"code": "x", "status": code, "detail": "d"}, headers={"content-type": "application/problem+json", **(headers or {})})


@pytest.mark.parametrize(
    ("answer", "stop", "counter", "kept"),
    [
        (status(401), "auth", "auth", True),
        (status(403, {"status": "failure", "code": "forbidden", "message": "no"}), "auth", "auth", True),
        (status(302, headers={"Location": "https://elsewhere.example/x"}), "redirect", "redirect", True),
        (status(429, {"status": "failure", "code": "slow", "message": "no"}, {"Retry-After": "300"}), "transport", "transport", True),
        (status(503), "transport", "transport", True),
        (status(500), "transport", "transport", True),
        (status(408), "transport", "transport", True),
        (httpx2.ConnectError("down"), "transport", "transport", True),
        (status(400, {"status": "failure", "code": "bad", "message": "no"}), None, "dropped_rejected", False),
        (status(404), None, "dropped_rejected", False),
        (status(422, {"status": "failure", "code": "bad", "message": "no"}), None, "dropped_rejected", False),
    ],
)
def test_m3_the_status_table(clock: FakeClock, answer: Any, stop: str | None, counter: str, kept: bool) -> None:
    clock.current = T0 + 10
    agg, seen = setup(clock, answer, ok)
    agg.increment("orders.count", 1)
    clock.current = T0 + 90
    report = agg.flush()
    assert report.stop_reason == stop and report.errors.get(counter, 0) >= 1 and report.requests == 1
    assert report.buckets_sent == 0
    again = agg.flush()
    assert (again.requests == 1) == kept  # a kept bucket is tried again; a dropped chunk is gone
    assert report.chunks_dropped == (0 if kept else 1)


def test_m4_bad_input_is_counted_never_raised_and_nothing_is_stored_or_sent(clock: FakeClock) -> None:
    clock.current = T0 + 10
    agg, seen = setup(clock, allow_list={"orders.count": "count", "queue.depth": "level", "bad key": "count", "x": "gauge"}, heartbeat="bad heartbeat")
    agg.increment("bad key")
    agg.increment("orders.count", -1)
    agg.gauge("queue.depth", float("nan"))
    agg.gauge("queue.depth", float("inf"))
    agg.increment("not.allowed", 1)
    agg.increment("queue.depth", 1)  # a count on a level key
    agg.increment("orders.count", 0)
    clock.current = T0 + 90
    report = agg.flush()
    assert report.errors == {"invalid_key": 1, "negative_count": 1, "invalid_value": 2, "not_allowed": 2} and report.requests == 0 and seen == []
    assert len(report.config_problems) == 3 and "`bad key` has an invalid key" in report.config_problems[0] and "heartbeat key `bad heartbeat`" in " ".join(report.config_problems)
    assert agg.config_problems == report.config_problems
    off, off_seen = setup(clock, enabled=False)
    off.increment("orders.count", 1)
    off.gauge("queue.depth", 1)
    assert off.enabled is False and off.flush() == FlushReport("disabled") and off_seen == []


def test_m4_the_bounds_clamp_and_never_refuse(clock: FakeClock) -> None:
    agg, _ = setup(clock, max_buckets=0, max_requests=100, timeout=60, connect_timeout=5)
    flusher = agg._flusher
    assert (flusher._max_buckets, flusher._max_requests, flusher._timeout, flusher._connect_timeout) == (2, 60, 10.0, 5.0)
    agg, _ = setup(clock, max_buckets=100_000, max_requests=0, timeout=0.01, connect_timeout=5)
    assert (agg._flusher._max_buckets, agg._flusher._max_requests, agg._flusher._timeout, agg._flusher._connect_timeout) == (1440, 1, 0.5, 0.5)
    agg, _ = setup(clock, timeout=1, connect_timeout=5)
    assert (agg._flusher._timeout, agg._flusher._connect_timeout) == (1.0, 1.0)


def test_an_async_client_is_refused(clock: FakeClock) -> None:
    with pytest.raises(ConfigurationError, match="sync `Client`"):
        Aggregator(AsyncClient(api_key=API_KEY, metrics_token=METRICS_TOKEN, _clock=clock))


def test_m5_the_metrics_token_callable_raising_empty_and_meeting_a_401(clock: FakeClock) -> None:
    clock.current = T0 + 10

    def raising() -> str:
        raise RuntimeError("vault down")

    agg, seen = setup(clock, token=raising)
    agg.increment("orders.count", 1)
    clock.current = T0 + 90
    report = agg.flush()
    assert report.stop_reason == "internal" and report.errors["internal"] >= 1 and seen == []
    clock.current = T0 + 10
    agg, seen = setup(clock, token=lambda: "")
    agg.increment("orders.count", 1)
    clock.current = T0 + 90
    report = agg.flush()
    assert report.stop_reason == "config" and report.errors["config"] >= 1 and seen == []
    calls: list[int] = []

    def token() -> str:
        calls.append(1)
        return METRICS_TOKEN

    clock.current = T0 + 10
    agg, seen = setup(clock, status(401), ok, token=token)
    agg.increment("orders.count", 1)
    clock.current = T0 + 150
    assert agg.flush().stop_reason == "auth" and len(calls) == 1
    assert agg.flush().buckets_sent == 1 and len(calls) == 2  # the memo was forgotten after the 401: the callable is asked again


def test_m6_sixteen_threads_count_exactly(clock: FakeClock) -> None:
    clock.current = T0 + 10
    agg, seen = setup(clock)

    def work() -> None:
        for _ in range(10_000):
            agg.increment("orders.count")

    threads = [threading.Thread(target=work) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    clock.current = T0 + 90
    assert agg.flush().points >= 0 and points(seen[0])[0]["value"] == 160_000


def test_m9_flush_if_due_returns_none_until_a_new_minute_and_close_sends_the_open_bucket(clock: FakeClock) -> None:
    clock.current = T0 + 10
    agg, seen = setup(clock)
    agg.increment("orders.count", 1)
    first = agg.flush_if_due()
    assert isinstance(first, FlushReport) and first.requests == 0  # the minute's tick is claimed; the bucket is still open
    assert agg.flush_if_due() is None
    clock.current = T0 + 70
    due = agg.flush_if_due()
    assert isinstance(due, FlushReport) and due.buckets_sent == 1 and len(seen) == 1
    agg.increment("orders.count", 4)
    closing = agg.close()
    assert isinstance(closing, FlushReport) and closing.buckets_sent == 1 and len(seen) == 2 and points(seen[1])[0]["value"] == 4
