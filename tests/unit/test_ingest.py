"""I1 to I6 (Plan WT15-SDK-00014 §9): chunking, keys, refusals, the log cut, a failing chunk and the `response` of an ingest call; sync and async on httpx2's mock transport."""

from __future__ import annotations

import asyncio
import gzip
import inspect
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from conftest import API_KEY, LOGS_TOKEN, METRICS_TOKEN, FakeClock

from watchtower15 import AsyncClient, Client, ConfigurationError, IngestResult, InvalidPayloadError, InvalidRequestError, MetricSourceListing
from watchtower15.ingest import METRIC_REJECTION_REASONS

Handler = Callable[[httpx2.Request], httpx2.Response]
OK_METRICS = {"status": "success", "data": {"accepted": True, "batch_id": "b", "points": 1, "rejected": {"too_old": 1}}}


async def _wait(value: Any) -> Any:
    return await value


def run(value: Any) -> Any:
    return asyncio.run(_wait(value)) if inspect.isawaitable(value) else value


@pytest.fixture(params=["sync", "async"])
def make(request: pytest.FixtureRequest, clock: FakeClock) -> Callable[..., Any]:
    def build(*answers: httpx2.Response) -> tuple[Any, list[httpx2.Request]]:
        seen: list[httpx2.Request] = []
        queue = list(answers) or [httpx2.Response(200, json=OK_METRICS)]

        def handler(req: httpx2.Request) -> httpx2.Response:
            seen.append(req)
            return queue.pop(0) if len(queue) > 1 else queue[0]

        kwargs = {"api_key": API_KEY, "metrics_token": METRICS_TOKEN, "logs_token": LOGS_TOKEN, "_clock": clock}
        if request.param == "sync":
            return Client(http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), **kwargs), seen
        return AsyncClient(async_http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)), **kwargs), seen

    return build


def point(i: int = 0, **extra: Any) -> dict[str, Any]:
    return {"metric": f"orders.count{i}", "value": 1, "metric_type": "count", **extra}


def body(req: httpx2.Request) -> dict[str, Any]:
    return json.loads(gzip.decompress(req.content))


def test_i1_2500_points_are_three_chunks_in_order_and_an_empty_push_sends_nothing(make: Callable[..., Any]) -> None:
    client, seen = make()
    result = run(client.ingest.metrics.push([point(i) for i in range(2500)]))
    assert isinstance(result, IngestResult) and result.chunks == 3 and result.sent == 2500 and len(seen) == 3
    sizes = [len(body(r)["points"]) for r in seen]
    assert sizes == [1000, 1000, 500] and body(seen[1])["points"][0]["metric"] == "orders.count1000"
    assert all(r.headers["content-type"] == "application/json" and "content-encoding" not in r.headers for r in seen)
    assert result.rejected["too_old"] == 3 and result.rejected_total() == 3 and set(METRIC_REJECTION_REASONS) <= set(result.rejected)
    assert result.accepted and result.count == 3 and result.batch_ids == ["b", "b", "b"]
    assert run(client.ingest.metrics.push([])) == IngestResult.empty("metrics") and len(seen) == 3
    assert run(client.ingest.logs.push([])).chunks == 0 and len(seen) == 3


def test_i1_a_chunk_is_cut_by_its_bytes_and_one_item_over_the_cap_is_refused_before_sending(make: Callable[..., Any]) -> None:
    client, seen = make()
    big = [point(i, tag="x" * 400_000) for i in range(5)]
    result = run(client.ingest.metrics.push(big))
    assert result.chunks == 3 and [len(body(r)["points"]) for r in seen] == [2, 2, 1]
    seen.clear()
    with pytest.raises(InvalidPayloadError, match=r"Item 1 is \d+ bytes encoded, over the 1000000-byte cap"):
        run(client.ingest.metrics.push([point(0), point(1, tag="x" * 1_000_001)]))
    assert seen == []


def test_i2_keys_a_fresh_nonce_per_call_a_content_key_for_old_points_and_a_callers_key(make: Callable[..., Any], clock: FakeClock) -> None:
    client, seen = make()
    run(client.ingest.metrics.push([point()]))
    run(client.ingest.metrics.push([point()]))
    assert seen[0].headers["idempotency-key"] != seen[1].headers["idempotency-key"] and seen[0].headers["idempotency-key"].startswith("wt15py-")
    old = datetime.fromtimestamp(clock.now(), UTC) - timedelta(days=31)
    run(client.ingest.metrics.push([point(recorded_at=old)]))
    run(client.ingest.metrics.push([point(recorded_at=old)]))
    assert seen[2].headers["idempotency-key"] == seen[3].headers["idempotency-key"] and seen[2].content == seen[3].content  # one content key, the same bytes
    run(client.ingest.metrics.push([point(recorded_at=datetime.fromtimestamp(clock.now(), UTC) - timedelta(days=29))]))
    run(client.ingest.metrics.push([point(recorded_at=datetime.fromtimestamp(clock.now(), UTC) - timedelta(days=29))]))
    assert seen[4].headers["idempotency-key"] != seen[5].headers["idempotency-key"]
    seen.clear()
    run(client.ingest.metrics.push([point(i) for i in range(2500)], idempotency_key="my-key"))
    assert [r.headers["idempotency-key"] for r in seen] == ["my-key/0", "my-key/1", "my-key/2"]
    seen.clear()
    run(client.ingest.metrics.push([point()], idempotency_key="one"))
    assert seen[0].headers["idempotency-key"] == "one"
    for bad in ("k" * 101, "has space", "", "café"):
        with pytest.raises(InvalidPayloadError, match="1 to 100 printable ASCII"):
            run(client.ingest.metrics.push([point()], idempotency_key=bad))
    run(client.ingest.metrics.push([point()], idempotency_key="k" * 100))
    with pytest.raises(ConfigurationError, match="`idempotency_key` argument"):
        run(client.ingest.metrics.push([point()], request_options={"idempotency_key": "x"}))


def test_i3_refusals_name_the_index_and_nothing_is_sent(make: Callable[..., Any]) -> None:
    client, seen = make()
    cases: list[tuple[list[Any], str]] = [
        ([point(), {"metric": "m", "value": 1}], "Point 1 needs `metric_type`"),
        ([point(), {"metric": "m", "value": 1, "metric_type": "gauge"}], "Point 1 has `metric_type` that is not"),
        ([{"metric": "m", "value": float("nan"), "metric_type": "count"}], "Point 0 has a `value` that is not finite"),
        ([{"metric": "m\ud800", "value": 1, "metric_type": "count"}], "Point 0 cannot be encoded as JSON"),
        ([point(recorded_at=datetime(2027, 1, 1))], "Point 0 has a naive `recorded_at`"),
        ([point(), "a string"], "Point 1 must be a mapping"),
        ([None], "Point 0 must be a mapping"),
    ]
    for points, message in cases:
        with pytest.raises(InvalidPayloadError, match=message):
            run(client.ingest.metrics.push(points))
    with pytest.raises(InvalidPayloadError, match="Line 0 must be a mapping"):
        run(client.ingest.logs.push([None]))
    with pytest.raises(InvalidPayloadError, match="Line 1 needs a `message` that is not blank"):
        run(client.ingest.logs.push([{"message": "ok"}, {"message": "   "}]))
    with pytest.raises(InvalidPayloadError, match="Line 0 has a naive `logged_at`"):
        run(client.ingest.logs.push([{"message": "ok", "logged_at": datetime(2027, 1, 1)}]))
    assert seen == []


def test_i3_a_point_with_neither_metric_nor_metric_uuid_is_sent_and_the_server_counts_it_rejected(make: Callable[..., Any]) -> None:
    client, seen = make(httpx2.Response(200, json={"status": "success", "data": {"accepted": True, "points": 0, "rejected": {"ambiguous_identifier": 1}}}))
    result = run(client.ingest.metrics.push([{"metric_type": "count", "value": 1}]))
    assert len(seen) == 1 and result.rejected["ambiguous_identifier"] == 1


def test_i3_a_lone_surrogate_in_a_log_line_is_sent_as_u_fffd_and_datetimes_are_encoded(make: Callable[..., Any]) -> None:
    client, seen = make(httpx2.Response(200, json={"status": "success", "data": {"accepted": True, "lines": 1}}))
    at = datetime(2027, 1, 2, 3, 4, 5, 678901, tzinfo=UTC)
    result = run(client.ingest.logs.push([{"message": "bad \ud800 here", "level": "info", "logged_at": at}]))
    sent = body(seen[0])["lines"][0]
    assert sent["message"] == "bad � here" and sent["logged_at"] == "2027-01-02T03:04:05.678Z" and result.kind == "logs" and result.count == 1
    run(client.ingest.metrics.push([point(recorded_at=at)]))
    assert body(seen[1])["points"][0]["recorded_at"] == 1_798_859_045_678


def test_i4_a_70000_byte_message_is_cut_on_a_character_boundary(make: Callable[..., Any]) -> None:
    client, seen = make(httpx2.Response(200, json={"status": "success", "data": {"accepted": True, "lines": 1}}))
    message = "a" * 65_535 + "€" + "b" * 4_470  # the euro sign straddles the 65,536-byte cut
    assert len(message.encode()) > 70_000
    run(client.ingest.logs.push([{"message": message, "raw_line": message}]))
    sent = body(seen[0])["lines"][0]
    assert len(sent["message"].encode()) <= 65_536 and sent["message"] == "a" * 65_535 and "�" not in sent["message"] and len(sent["raw_line"].encode()) <= 65_536


def test_i5_chunk_2_of_3_answering_422_raises_with_chunk_1_as_the_partial_result(make: Callable[..., Any]) -> None:
    fail = httpx2.Response(422, json={"status": "failure", "code": "idempotency_key_reused", "message": "no"})
    client, seen = make(httpx2.Response(200, json=OK_METRICS), fail)
    with pytest.raises(InvalidRequestError) as caught:
        run(client.ingest.metrics.push([point(i) for i in range(2500)]))
    assert len(seen) == 2
    partial = caught.value.partial_result
    assert isinstance(partial, IngestResult) and partial.chunks == 1 and partial.sent == 1000 and len(partial.idempotency_keys) == 1 and partial.response is not None
    client, seen = make(fail)
    with pytest.raises(InvalidRequestError) as first:
        run(client.ingest.metrics.push([point()]))
    assert first.value.partial_result is None


def test_i6_the_response_is_the_last_answers_and_none_when_nothing_was_sent(make: Callable[..., Any]) -> None:
    limits = {"X-Request-Id": "rid-9", "X-RateLimit-Limit": "100", "X-RateLimit-Remaining": "7", "X-RateLimit-Reset": "1798761660"}
    listing = {"status": "success", "data": {"metrics": [{"uuid": "u", "key": "orders", "type": "count", "status": "active"}, 3], "limits": {"max_metrics": 100, "used": 4}}}
    client, seen = make(httpx2.Response(200, json=OK_METRICS, headers=limits), httpx2.Response(200, json=listing, headers=limits))
    result = run(client.ingest.metrics.push([point()]))
    assert result.response is not None and result.response.request_id == "rid-9" and result.response.rate_limit is not None and result.response.rate_limit.remaining == 7
    found = run(client.ingest.metrics.list())
    assert isinstance(found, MetricSourceListing) and found.response is not None and found.response.request_id == "rid-9"
    assert [m.to_dict() for m in found.metrics] == [{"uuid": "u", "key": "orders", "type": "count", "status": "active"}] and (found.max_metrics, found.used) == (100, 4)
    assert found.to_dict()["limits"]["used"] == 4 and seen[1].method == "GET" and seen[1].url.path == "/api/metric-sources/ingest" and seen[1].headers["authorization"] == f"Bearer {METRICS_TOKEN}"
    assert run(client.ingest.metrics.push([])).response is None
    with pytest.raises(ConfigurationError, match="read"):
        run(client.ingest.metrics.list(request_options={"idempotency_key": "k"}))


def test_a_missing_token_is_refused_naming_the_argument_and_the_variable(clock: FakeClock) -> None:
    client = Client(api_key=API_KEY, _clock=clock)
    with pytest.raises(ConfigurationError, match="WT15_METRICS_TOKEN"):
        client.ingest.metrics.push([point()])
    with pytest.raises(ConfigurationError, match="WT15_LOGS_TOKEN"):
        client.ingest.logs.push([{"message": "x"}])


def test_the_metrics_token_may_be_a_callable_called_when_a_push_is_about_to_be_sent(clock: FakeClock) -> None:
    calls: list[int] = []

    def token() -> str:
        calls.append(1)
        return METRICS_TOKEN

    seen: list[httpx2.Request] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(req)
        return httpx2.Response(200, json=OK_METRICS)

    client = Client(metrics_token=token, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock)
    assert calls == []
    client.ingest.metrics.push([point()])
    client.ingest.metrics.push([point()])
    assert len(calls) == 1 and seen[0].headers["authorization"] == f"Bearer {METRICS_TOKEN}"
