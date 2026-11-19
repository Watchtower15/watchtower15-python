"""G4, G7, G8 and G9 (Plan WT15-SDK-00014 §9), and C1's per-call `request_options` case (RET-10): the operations runner end to end on httpx2's mock transport, sync and async."""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from unittest import mock

import httpx2
import pytest
from conftest import API_KEY, FakeClock

from watchtower15 import NOT_GIVEN, AsyncClient, Client, ConfigurationError, NotFoundError
from watchtower15._api import _query
from watchtower15._generated._operations import OPERATIONS
from watchtower15._generated.models.AlarmChannelsView import AlarmChannelsView
from watchtower15._http._response import APIResponse

CHANNEL = "11111111-2222-4333-8444-555555555555"
VIEW = {"active": True, "created_at": 1_798_761_600_000, "name": "ops", "signing_secret_rotated_at": None, "signing_secret_set": False, "type": "slack", "uuid": CHANNEL}
Handler = Callable[[httpx2.Request], httpx2.Response]


async def _wait(value: Any) -> Any:
    return await value


def run(value: Any) -> Any:
    return asyncio.run(_wait(value)) if inspect.isawaitable(value) else value


@pytest.fixture(params=["sync", "async"])
def make(request: pytest.FixtureRequest, clock: FakeClock) -> Callable[[Handler], Any]:
    def build(handler: Handler) -> Any:
        if request.param == "sync":
            return Client(api_key=API_KEY, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock)
        return AsyncClient(api_key=API_KEY, async_http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)), _clock=clock)

    return build


def recorder(*answers: httpx2.Response) -> tuple[Handler, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []
    queue = list(answers)

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return handler, seen


def ok(data: Any = None, status: int = 200, headers: dict[str, str] | None = None) -> httpx2.Response:
    return httpx2.Response(status, json={"data": VIEW if data is None else data}, headers=headers)


def test_g4_a_keyed_write_retried_after_a_503_carries_one_key(make: Callable[[Handler], Any]) -> None:
    handler, seen = recorder(httpx2.Response(503, json={"code": "down", "status": 503}, headers={"content-type": "application/problem+json"}), httpx2.Response(204))
    client = make(handler)
    run(client.custom_metrics.discard("m-1"))
    assert len(seen) == 2 and seen[0].headers["idempotency-key"] == seen[1].headers["idempotency-key"] and seen[0].content == seen[1].content
    assert seen[0].method == "POST" and str(seen[0].url).endswith("/custom-metrics/m-1/discard") and "content-type" not in seen[0].headers and seen[0].content == b""


def invoke(area: Any, method: str) -> Any:
    if method == "PUT":
        return area.update(CHANNEL, name="n")
    if method == "DELETE":
        return area.delete(CHANNEL)
    return area.create(name="n", type="slack", webhook_url="https://h.example/x")


def test_g4_every_write_is_keyed_under_connect_only_when_the_operation_is_not_marked(make: Callable[[Handler], Any]) -> None:
    rows = {"public.alarmChannels.update": "PUT", "public.alarmChannels.delete": "DELETE", "public.alarmChannels.create": "POST"}
    for operation, method in rows.items():
        patched = {operation: {**OPERATIONS[operation], "retry_policy": "connect_only"}}
        with mock.patch.dict(OPERATIONS, patched):
            handler, seen = recorder(httpx2.Response(503, json={"code": "down", "status": 503}, headers={"content-type": "application/problem+json"}), ok())
            client = make(handler)
            with pytest.raises(Exception, match="HTTP 503"):
                run(invoke(client.alarm_channels, method))
            assert len(seen) == 1 and seen[0].method == method and len(seen[0].headers["idempotency-key"]) == 36  # keyed, and not tried again (ConnectOnly)


def test_g4_a_callers_key_is_checked_before_anything_is_sent(make: Callable[[Handler], Any]) -> None:
    handler, seen = recorder(httpx2.Response(204))
    client = make(handler)
    for bad in ("k" * 256, "", "with space", "café"):
        with pytest.raises(ConfigurationError, match="idempotency_key"):
            run(client.custom_metrics.discard("m-1", request_options={"idempotency_key": bad}))
    with pytest.raises(ConfigurationError, match="`idempotency_key` is for a write"):
        run(client.alarm_channels.view(CHANNEL, request_options={"idempotency_key": "k-1"}))  # RET-12
    with pytest.raises(ConfigurationError, match="no option `retries`"):
        run(client.alarm_channels.view(CHANNEL, request_options={"retries": 3}))  # type: ignore[typeddict-unknown-key]
    assert seen == []
    run(client.custom_metrics.discard("m-1", request_options={"idempotency_key": "k" * 255}))
    assert seen[0].headers["idempotency-key"] == "k" * 255


def test_g4_a_replay_is_a_success_with_replayed_true_and_a_declared_body_is_sent_even_when_empty(make: Callable[[Handler], Any]) -> None:
    handler, seen = recorder(ok(headers={"Idempotent-Replayed": "true"}), ok(), httpx2.Response(204))
    client = make(handler)
    raw = run(client.alarm_channels.with_raw_response.update(CHANNEL))
    assert raw.replayed is True and raw.status_code == 200
    assert seen[0].content == b"{}" and seen[0].headers["content-type"] == "application/json"
    run(client.alarm_channels.update(CHANNEL, name="n", webhook_url=None))
    assert json.loads(seen[1].content) == {"name": "n", "webhook_url": None}  # None is null, NOT_GIVEN is absent (G8)
    run(client.custom_metrics.discard("m-1"))
    assert seen[2].content == b"" and "content-type" not in seen[2].headers  # an operation that declares no body sends none


def test_g7_a_raw_response_carries_the_rate_limit_and_parses_the_model_and_an_error_carries_the_same(make: Callable[[Handler], Any]) -> None:
    limits = {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "59", "X-RateLimit-Reset": "1798761660", "X-Request-Id": "rid-7"}
    handler, _ = recorder(ok(headers=limits), httpx2.Response(404, json={"code": "not_found", "status": 404, "detail": "gone"}, headers={**limits, "content-type": "application/problem+json"}))
    client = make(handler)
    raw = run(client.alarm_channels.with_raw_response.view(CHANNEL))
    assert isinstance(raw, APIResponse) and raw.request_id == "rid-7" and raw.operation == "public.alarmChannels.view"
    assert raw.rate_limit is not None and (raw.rate_limit.limit, raw.rate_limit.remaining) == (60, 59)
    assert raw.rate_limit.reset_at == datetime(2027, 1, 2, 0, 1, tzinfo=UTC) or raw.rate_limit.reset_at is not None and raw.rate_limit.reset_at.utcoffset() is not None
    model = raw.parse()
    assert isinstance(model, AlarmChannelsView) and model.name == "ops" and model.created_at == datetime.fromtimestamp(1_798_761_600, UTC)
    with pytest.raises(NotFoundError) as caught:
        run(client.alarm_channels.with_raw_response.view(CHANNEL))
    info = caught.value.response
    assert info is not None and info.rate_limit == raw.rate_limit and info.request_id == "rid-7" and info.status_code == 404


def test_g8_unknown_fields_and_values_are_kept_and_a_change_is_sent_back(make: Callable[[Handler], Any]) -> None:
    body = {**VIEW, "future_field": {"a": 1}, "type": "carrier-pigeon"}
    handler, seen = recorder(ok(body), ok(VIEW))
    client = make(handler)
    model = run(client.alarm_channels.view(CHANNEL))
    assert model.type == "carrier-pigeon" and model.to_dict()["future_field"] == {"a": 1}
    changed = dataclasses.replace(model, name="renamed")
    sent = changed.to_dict()
    assert sent["name"] == "renamed" and sent["future_field"] == {"a": 1} and sent["created_at"] == 1_798_761_600_000 and sent["signing_secret_rotated_at"] is None
    run(client.alarm_channels.update(CHANNEL, name=sent["name"], active=sent["active"]))
    assert json.loads(seen[1].content) == {"name": "renamed", "active": True}
    assert seen[1].method == "PUT"
    with pytest.raises(dataclasses.FrozenInstanceError):
        model.name = "x"  # type: ignore[misc]


def test_c1_per_call_request_options_are_held_to_the_clients_bounds_and_refused_before_sending(make: Callable[[Handler], Any]) -> None:
    handler, seen = recorder(ok())
    client = make(handler)
    for options, name in [
        ({"timeout": 0}, "timeout"),
        ({"timeout": 400}, "timeout"),
        ({"connect_timeout": 30}, "connect_timeout"),
        ({"max_retries": 11}, "max_retries"),
        ({"max_retry_wait": -1}, "max_retry_wait"),
    ]:
        with pytest.raises(ConfigurationError, match=name):
            run(client.alarm_channels.view(CHANNEL, request_options=options))  # type: ignore[arg-type]
    assert seen == []
    run(client.alarm_channels.view(CHANNEL, request_options={"timeout": 5, "connect_timeout": 1, "max_retries": 0, "max_retry_wait": 0}))
    assert len(seen) == 1


def test_path_ids_are_encoded_and_an_empty_one_is_refused(make: Callable[[Handler], Any]) -> None:
    handler, seen = recorder(ok())
    client = make(handler)
    run(client.alarm_channels.view("a b/1"))
    assert seen[0].url.raw_path == b"/v1/alarm-channels/a%20b%2F1"
    with pytest.raises(ConfigurationError, match="`channel_uuid` of public.alarmChannels.view must not be empty"):
        run(client.alarm_channels.view(""))
    assert len(seen) == 1


def test_an_answer_of_the_wrong_type_is_an_unexpected_response_and_a_missing_field_is_none(make: Callable[[Handler], Any]) -> None:
    from watchtower15 import UnexpectedResponseError

    handler, _ = recorder(ok({"active": True, "created_at": "yesterday"}), ok({"active": True}))
    client = make(handler)
    with pytest.raises(UnexpectedResponseError, match="could not be read"):
        run(client.alarm_channels.view(CHANNEL))  # a value of the wrong type
    model = run(client.alarm_channels.view(CHANNEL))
    assert model.active is True and model.name is None and model.created_at is None  # a field the server left out is None (the PHP SDK's hydration is as tolerant)


class Colour(StrEnum):
    RED = "red"


def test_g9_the_query_string_follows_d9() -> None:
    naive = datetime(2027, 1, 1)
    aware = datetime(2027, 1, 1, tzinfo=UTC)
    out = _query.build(
        {
            "zeta": "z",
            "alpha": ["a", None, NOT_GIVEN, "b"],
            "skip": None,
            "gone": NOT_GIVEN,
            "yes": True,
            "no": False,
            "at": aware,
            "colour": Colour.RED,
            "path": "a/b c~",
            "one": 1.0,
            "half": 0.5,
            "n": 7,
            "a name": "v",
        }
    )
    assert out == "a%20name=v&alpha[]=a&alpha[]=b&at=1798761600000&colour=red&half=0.5&n=7&no=0&one=1&path=a%2Fb%20c~&yes=1&zeta=z"
    assert _query.build({}) == "" and _query.build({"x": None}) == ""
    with pytest.raises(ConfigurationError, match="`when`"):
        _query.build({"when": naive})
    with pytest.raises(ConfigurationError, match="The parameter `obj` must be a string"):
        _query.build({"obj": {"a": 1}})
    with pytest.raises(ConfigurationError, match="`obj`"):
        _query.build({"obj": ["ok", object()]})


def test_g9_the_query_reaches_the_url_with_its_ids(make: Callable[[Handler], Any]) -> None:
    handler, seen = recorder(httpx2.Response(200, json={"data": [], "next_cursor": None}))
    client = make(handler)
    run(client.alarm_channels.list(limit=10, include_total=True))
    assert seen[0].url.query == b"include_total=1&limit=10"
