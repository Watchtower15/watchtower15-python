"""G5 and G6 (Plan WT15-SDK-00014 §9), and `me()` with G7's raw half: `request()`, the scan waiter and the client-level raw responses."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from conftest import API_KEY, FakeClock

from watchtower15 import AsyncClient, Client, ConfigurationError, NotFoundError, ServiceUnavailableError, WaiterTimeoutError
from watchtower15._generated.models.MeView import MeView

Handler = Callable[[httpx2.Request], httpx2.Response]


def down() -> httpx2.Response:
    return httpx2.Response(503, json={"code": "down", "status": 503}, headers={"content-type": "application/problem+json"})


async def _wait(value: Any) -> Any:
    return await value


def run(value: Any) -> Any:
    return asyncio.run(_wait(value)) if inspect.isawaitable(value) else value


@pytest.fixture(params=["sync", "async"])
def make(request: pytest.FixtureRequest, clock: FakeClock) -> Callable[..., Any]:
    def build(*answers: httpx2.Response) -> tuple[Any, list[httpx2.Request]]:
        seen: list[httpx2.Request] = []
        queue = list(answers)

        def handler(req: httpx2.Request) -> httpx2.Response:
            seen.append(req)
            return queue.pop(0) if len(queue) > 1 else queue[0]

        if request.param == "sync":
            return Client(api_key=API_KEY, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock), seen
        return AsyncClient(api_key=API_KEY, async_http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)), _clock=clock), seen

    return build


def data(body: Any = None) -> httpx2.Response:
    return httpx2.Response(200, json={"data": {} if body is None else body})


def test_g5_a_get_and_a_delete_put_params_in_the_query_and_a_placeholder_in_the_path(make: Callable[..., Any]) -> None:
    client, seen = make(data({"ports": []}), httpx2.Response(204))
    assert run(client.request("GET", "/servers/{server_uuid}/ports", params={"server_uuid": "a b/1", "limit": 5, "tags": ["x", "y"]})) == {"data": {"ports": []}}
    assert seen[0].url.raw_path == b"/v1/servers/a%20b%2F1/ports?limit=5&tags[]=x&tags[]=y" and "idempotency-key" not in seen[0].headers and seen[0].content == b""
    assert run(client.request("DELETE", "/things/{id}", params={"id": 7, "force": True})) == {"data": None}  # a 204 is a success for any method (REQ-06)
    assert seen[1].url.raw_path == b"/v1/things/7?force=1" and len(seen[1].headers["idempotency-key"]) == 36


def test_g5_a_post_a_put_and_a_patch_send_the_rest_of_params_as_the_json_body(make: Callable[..., Any]) -> None:
    client, seen = make(data(), data(), data(), data())
    run(client.request("post", "/things", params={"name": "n", "size": None}, request_options={"idempotency_key": "my-key"}))
    assert seen[0].headers["idempotency-key"] == "my-key" and json.loads(seen[0].content) == {"name": "n", "size": None} and seen[0].headers["content-type"] == "application/json"
    run(client.request("PUT", "/things/{id}", params={"id": "i", "a": 1}))
    assert json.loads(seen[1].content) == {"a": 1} and "idempotency-key" in seen[1].headers
    run(client.request("PATCH", "/things/{id}", params={"id": "i"}))
    assert "idempotency-key" not in seen[2].headers and seen[2].content == b"" and "content-type" not in seen[2].headers
    run(client.request("POST", "/things"))
    assert seen[3].content == b""


def test_g5_a_post_a_put_and_a_delete_are_retried_with_one_key_a_get_too_and_a_patch_is_not(make: Callable[..., Any], clock: FakeClock) -> None:
    for method in ("POST", "PUT", "DELETE"):
        client, seen = make(down(), data())
        run(client.request(method, "/things", params={"a": 1} if method != "DELETE" else None))
        assert len(seen) == 2 and seen[0].headers["idempotency-key"] == seen[1].headers["idempotency-key"] and seen[0].content == seen[1].content, method
    client, seen = make(down(), data())
    run(client.request("GET", "/things"))
    assert len(seen) == 2
    client, seen = make(down(), data())
    with pytest.raises(ServiceUnavailableError):
        run(client.request("PATCH", "/things/{id}", params={"id": "i"}))
    assert len(seen) == 1


def test_g5_every_refused_form_is_a_configuration_error_and_nothing_is_sent(make: Callable[..., Any]) -> None:
    client, seen = make(data())
    refused = [
        ("GET", "https://evil.example/v1/me", None),
        ("GET", "/../api/me", None),
        ("GET", "/servers?x=1", None),
        ("GET", "/servers#x", None),
        ("GET", "/servers/{server_uuid}", None),
        ("GET", "/servers/{server_uuid}", {"server_uuid": ""}),
        ("GET", "/servers/{server_uuid}", {"server_uuid": True}),
        ("GET", "/servers/{server_uuid}", {"server_uuid": 1.5}),
        ("GET", "/%2e%2e/api/me", None),
        ("GET", "/servers%2F1", None),
        ("GET", "/servers%2f1", None),
        ("GET", "/servers\n", None),
        ("GET", "/servers\x00", None),
        ("GET", "servers", None),
        ("HEAD", "/servers", None),
        ("TRACE", "/servers", None),
    ]
    for method, path, params in refused:
        with pytest.raises(ConfigurationError):
            run(client.request(method, path, params=params))
    with pytest.raises(ConfigurationError, match="idempotency_key"):
        run(client.request("GET", "/servers", request_options={"idempotency_key": "k"}))  # REQ-05
    with pytest.raises(ConfigurationError, match="idempotency_key"):
        run(client.request("PATCH", "/things/{id}", params={"id": "i"}, request_options={"idempotency_key": "k"}))
    with pytest.raises(ConfigurationError, match="timeout"):
        run(client.request("GET", "/servers", request_options={"timeout": 0}))
    assert seen == []
    assert run(client.request("GET", "/servers/{server_uuid}", params={"server_uuid": 5})) == {"data": {}}


def test_g6_the_waiter_polls_until_the_scan_is_neither_queued_nor_running(make: Callable[..., Any], clock: FakeClock) -> None:
    def scan(status: str) -> httpx2.Response:
        return data({"uuid": "s-1", "status": status, **ROW})

    client, seen = make(scan("queued"), scan("running"), scan("completed"))
    result = run(client.scans.wait_until_finished("s-1", timeout=60, poll_interval=5))
    assert result.status == "completed" and len(seen) == 3 and clock.sleeps == [5.0, 5.0]
    client, seen = make(scan("archived"))
    assert run(client.scans.wait_until_finished("s-1")).status == "archived"  # a status added later ends the wait


def test_g6_a_timeout_raises_with_the_last_scan_and_the_last_answers_metadata(make: Callable[..., Any], clock: FakeClock) -> None:
    client, seen = make(httpx2.Response(200, json={"data": {"uuid": "s-1", "status": "running", **ROW}}, headers={"X-Request-Id": "rid-3"}))
    with pytest.raises(WaiterTimeoutError) as caught:
        run(client.scans.wait_until_finished("s-1", timeout=10, poll_interval=5))
    error = caught.value
    assert error.scan.status == "running" and error.code == "waiter_timeout" and error.request_id == "rid-3" and error.status == 200
    assert str(error) == "The scan s-1 was still running after 10 seconds." and len(seen) == 3 and clock.sleeps == [5.0, 5.0]


def test_g6_a_bad_interval_or_timeout_is_refused_before_the_first_poll(make: Callable[..., Any]) -> None:
    client, seen = make(data())
    for kwargs in ({"timeout": 120, "poll_interval": 0}, {"timeout": 120, "poll_interval": -1}, {"timeout": -1, "poll_interval": 5}):
        with pytest.raises(ConfigurationError):
            run(client.scans.wait_until_finished("s-1", **kwargs))
    assert seen == []


def test_the_waiter_surfaces_an_error_of_the_poll(make: Callable[..., Any]) -> None:
    client, _ = make(httpx2.Response(404, json={"code": "not_found", "status": 404}, headers={"content-type": "application/problem+json"}))
    with pytest.raises(NotFoundError):
        run(client.scans.wait_until_finished("nope"))


def test_g7_me_and_the_raw_me_and_request(make: Callable[..., Any]) -> None:
    me = {
        "key": {"created_at": 1_798_761_600_000, "expires_at": 1_798_761_700_000, "last_four": "abcd", "name": "k", "scopes": ["me.view"], "uuid": "k-1"},
        "organisation": {"name": "Org", "uuid": "o-1"},
        "user": {"account_type": "regular", "email": "a@b.example", "name": "A", "uuid": "u-1"},
    }
    limits = {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "58", "X-RateLimit-Reset": "1798761660"}
    client, seen = make(httpx2.Response(200, json={"data": me}, headers=limits), httpx2.Response(200, json={"data": me}, headers=limits), data({"x": 1}))
    model = run(client.me())
    assert isinstance(model, MeView) and model.user.email == "a@b.example" and seen[0].url.path == "/v1/me"
    raw = run(client.with_raw_response.me())
    assert raw.rate_limit is not None and raw.rate_limit.remaining == 58 and raw.rate_limit.reset_at is not None and raw.rate_limit.reset_at.utcoffset() is not None
    assert raw.parse().user.uuid == "u-1" and "idempotency-key" not in seen[1].headers
    with pytest.raises(ConfigurationError, match="idempotency_key"):
        run(client.me(request_options={"idempotency_key": "k"}))
    assert run(client.with_raw_response.request("GET", "/things")).parse() == {"data": {"x": 1}}


ROW = {"completed_at": None, "domain_uuid": "d-1", "error_message": None, "execution_time_ms": None, "outcome": None, "queued_at": None, "scan_type": "dns", "started_at": None}
