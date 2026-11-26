"""C5, C6 and C7 (Plan WT15-SDK-00014 §9): the error table, the retries per policy, the body cap and a redirect; and C3's after-a-401 and after-a-connect-error half."""

from __future__ import annotations

import asyncio
import inspect
import traceback
from typing import Any

import httpx2
import pytest
from conftest import API_KEY, METRICS_TOKEN, FakeClock
from helpers import FakeAsyncTransport, FakeTransport, async_sender, problem, reply, sync_sender

from watchtower15._core.secrets import API, LOGS, METRICS, Secrets
from watchtower15._generated._error_map import ERROR_MAP
from watchtower15._http._httpx import MAX_BODY_BYTES, HttpxTransport
from watchtower15._http._policy import RetryPolicy
from watchtower15._http._response import ResponseInfo
from watchtower15._http._sender import Sender, SenderCore
from watchtower15.errors import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    ConfigurationError,
    DailyLimitError,
    InvalidRequestError,
    LimitReachedError,
    LogVolumeLimitError,
    NotFoundError,
    PayloadTooLargeError,
    PaymentRequiredError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    UnexpectedResponseError,
)

OK = reply(200, {"data": {"ok": True}})
INGEST_OK = reply(200, {"status": "success", "data": {}})


def run(call: Any) -> Any:
    """Await a coroutine, so one test body serves both senders."""
    return asyncio.run(call) if inspect.iscoroutine(call) else call


def execute(sender: Any, *, api: str = "v1", credential: str = API, policy: RetryPolicy = "read", method: str = "GET", body: bytes | None = None, **kwargs: Any) -> Any:
    return run(sender.execute(api, credential, "public.test.op", method, "https://rest.test/v1/things", policy, body, **kwargs))


@pytest.fixture(params=["sync", "async"])
def make(request: pytest.FixtureRequest, clock: FakeClock) -> Any:
    def build(*items: Any, secrets: Secrets | None = None) -> tuple[Any, Any]:
        if request.param == "sync":
            script = FakeTransport(*items)
            return sync_sender(script, clock, secrets), script
        script_a = FakeAsyncTransport(*items)
        return async_sender(script_a, clock, secrets), script_a

    return build


KINDS = {
    "unexpected_response": UnexpectedResponseError,
    "invalid_request": InvalidRequestError,
    "authentication": AuthenticationError,
    "payment_required": PaymentRequiredError,
    "permission": PermissionDeniedError,
    "not_found": NotFoundError,
    "payload_too_large": PayloadTooLargeError,
    "limit_reached": LimitReachedError,
    "daily_limit": DailyLimitError,
    "rate_limit": RateLimitError,
    "log_volume_limit": LogVolumeLimitError,
    "service_unavailable": ServiceUnavailableError,
    "server": ServerError,
    "api": APIStatusError,
}


def answer_for(row: dict[str, Any]) -> Any:
    status, code = row["status"], row["code"]
    headers = {"X-Request-Id": "req-1", "Retry-After": "7", "CF-Ray": "ray-9"}
    if status == "not_json":
        return reply(502, raw=b"<html>bad gateway</html>", headers={"Content-Type": "text/html; charset=utf-8", **headers})
    if status == "3xx":
        return reply(302, raw=b"", headers={"Location": "https://elsewhere.example/a/b?x=1", **headers})
    status = {"other_5xx": 500, "other_4xx": 409}.get(status, status)
    if row["api"] == "ingest":
        return reply(status, {"status": "failure", "code": code, "message": f"{code} message", "data": {"resumes_at": 1_798_765_200_000} if code else None}, headers)
    return problem(status, code or "some_code", headers, limit=5, used=5, errors=[{"field": "x"}])


def test_c5_every_row_of_the_error_table_becomes_the_class_of_d10(make: Any) -> None:
    rows = [r for r in ERROR_MAP["rows"] if r["status"] != "no_answer"]  # type: ignore[union-attr, index]
    assert len(rows) >= 30
    for row in rows:
        sender, _ = make(answer_for(row))
        with pytest.raises(KINDS[row["kind"]]) as caught:
            execute(sender, api=row["api"], policy="connect_only", options={"max_retries": 0})
        error = caught.value
        assert isinstance(error, APIStatusError) and isinstance(error.response, ResponseInfo), row
        assert error.operation == "public.test.op", row
        if row["status"] != "3xx":
            assert error.retry_after == 7 and isinstance(error.retry_after, int), row
        assert error.headers and error.status is not None, row
        if row["kind"] == "unexpected_response":
            assert isinstance(error, UnexpectedResponseError)
            assert (error.cf_ray == "ray-9") or row["status"] == "3xx", row
        elif row["kind"] != "api" or row["code"] is not None:
            assert error.request_id in ("req-1",) or error.request_id is None, row


def test_c5_problem_fields_and_the_edge_page(make: Any) -> None:
    sender, _ = make(problem(422, "limit_reached", limit=10, used=10, request_id="rid-1"))
    with pytest.raises(LimitReachedError) as caught:
        execute(sender)
    error = caught.value
    assert (error.status, error.code, error.limit, error.used, error.request_id) == (422, "limit_reached", 10, 10, "rid-1")
    assert str(error) == "WatchTower15 API: limit_reached detail (HTTP 422, limit_reached, request rid-1)"
    assert error.problem["limit"] == 10
    sender, _ = make(problem(422, "other", errors={"name": ["required"]}))
    with pytest.raises(InvalidRequestError) as bad:
        execute(sender)
    assert bad.value.errors == {"name": ["required"]}
    sender, _ = make(reply(502, raw=b"<html>", headers={"content-type": "text/html", "cf-ray": "abc-LHR"}))
    with pytest.raises(UnexpectedResponseError) as edge:
        execute(sender)
    assert str(edge.value) == "WatchTower15 API: an edge or proxy answered, not WatchTower15 (HTTP 502, text/html, CF-Ray abc-LHR)."
    assert edge.value.content_type == "text/html"
    sender, _ = make(reply(200, {"nope": 1}))  # a 2xx without the success shape is not WatchTower15's
    with pytest.raises(UnexpectedResponseError):
        execute(sender)


def test_c5_the_log_stop_resumes_at_a_utc_instant(make: Any) -> None:
    for at in (1_798_765_200_000, "1798765200000"):
        sender, _ = make(reply(429, {"status": "failure", "code": "log_volume_limit_reached", "message": "stopped", "data": {"resumes_at": at}}))
        with pytest.raises(LogVolumeLimitError) as caught:
            execute(sender, api="ingest", credential=LOGS, policy="idempotent_write")
        resumes = caught.value.resumes_at
        assert resumes is not None and resumes.utcoffset() is not None and int(resumes.timestamp() * 1000) == 1_798_765_200_000
    sender, _ = make(reply(429, {"status": "failure", "code": "log_volume_limit_reached", "message": "stopped", "data": {"resumes_at": "soon"}}))
    with pytest.raises(LogVolumeLimitError) as none:
        execute(sender, api="ingest", credential=LOGS)
    assert none.value.resumes_at is None


def waits(clock: FakeClock) -> list[float]:
    return clock.sleeps


def test_c6_a_read_retries_408_429_and_5xx_gateway_errors_within_the_jitter_bound(make: Any, clock: FakeClock) -> None:
    sender, script = make(reply(408, {"code": "timeout", "status": 408}), problem(502, "bad_gateway"), reply(200, {"data": 1}))
    assert execute(sender, options={"max_retries": 2}).data == {"data": 1}
    assert len(script.requests) == 3 and len(clock.sleeps) == 2
    assert 0 <= clock.sleeps[0] <= 0.5 and 0 <= clock.sleeps[1] <= 1.0


def test_c6_429_waits_retry_after_and_a_daily_limit_is_not_retried(make: Any, clock: FakeClock) -> None:
    sender, script = make(reply(429, {"code": "slow_down", "status": 429}, {"Retry-After": "3"}), OK)
    execute(sender)
    assert clock.sleeps == [3.0]
    sender, script = make(problem(429, "daily_limit_reached"), OK)
    clock.sleeps.clear()
    with pytest.raises(DailyLimitError):
        execute(sender)
    assert len(script.requests) == 1 and clock.sleeps == []
    sender, script = make(problem(429, "slow_down"), OK)
    execute(sender)
    assert 0 <= clock.sleeps[-1] <= 0.5


def test_c6_an_ingest_429_without_retry_after_waits_a_minute_and_a_wait_over_the_cap_is_raised(make: Any, clock: FakeClock) -> None:
    sender, script = make(reply(429, {"status": "failure", "code": "throttled", "message": "slow"}), INGEST_OK)
    execute(sender, api="ingest", credential=LOGS, policy="idempotent_write", method="POST", body=b"{}")
    assert clock.sleeps == [60.0] and len(script.requests) == 2
    clock.sleeps.clear()
    sender, script = make(reply(429, {"code": "slow_down", "status": 429}, {"Retry-After": "120"}), OK)
    with pytest.raises(RateLimitError) as caught:
        execute(sender)
    assert caught.value.retry_after == 120 and clock.sleeps == [] and len(script.requests) == 1
    sender, _ = make(reply(429, {"code": "slow_down", "status": 429}, {"Retry-After": "120"}), OK)
    assert execute(sender, options={"max_retry_wait": 200}).data == {"data": {"ok": True}}
    assert clock.sleeps == [120.0]


def test_c6_a_500_is_retried_on_a_keyed_write_and_never_on_a_read_or_connect_only(make: Any, clock: FakeClock) -> None:
    sender, script = make(problem(500, "boom"), OK)
    with pytest.raises(ServerError):
        execute(sender)
    assert len(script.requests) == 1
    sender, script = make(problem(500, "boom"), problem(503, "down"), OK)
    key = {"Idempotency-Key": "k-1"}
    assert execute(sender, policy="idempotent_write", method="POST", body=b'{"a":1}', headers=key).data["data"] == {"ok": True}
    assert len(script.requests) == 3 and len({(m, u, tuple(sorted(h.items())), b) for m, u, h, b in script.requests}) == 1  # the same bytes and key each time
    sender, script = make(problem(503, "down"), OK)
    with pytest.raises(ServiceUnavailableError):
        execute(sender, policy="connect_only", method="PATCH", body=b"{}")
    assert len(script.requests) == 1


def test_c6_connection_failures_follow_the_policy(make: Any, clock: FakeClock) -> None:
    refused = APIConnectionError("no connect", was_sent=False, reason="ConnectError")
    reset = APIConnectionError("read error", was_sent=True, reason="ReadError")
    sender, script = make(refused, OK)
    assert execute(sender, policy="connect_only", method="PATCH", body=b"{}").data["data"] == {"ok": True}
    assert len(script.requests) == 2 and len(clock.sleeps) == 1
    sender, script = make(reset, OK)
    with pytest.raises(APIConnectionError) as caught:
        execute(sender, policy="connect_only", method="PATCH", body=b"{}")
    assert caught.value.was_sent and len(script.requests) == 1 and caught.value.operation == "public.test.op"
    sender, script = make(APITimeoutError("slow", was_sent=True, reason="ReadTimeout"), OK)
    assert execute(sender).data["data"] == {"ok": True}  # a read is tried again after a timeout
    sender, script = make(APIConnectionError("too big", was_sent=True, response_too_large=True), OK)
    with pytest.raises(APIConnectionError):
        execute(sender)
    assert len(script.requests) == 1  # a body that was too large is not tried again


def test_c6_retries_stop_at_max_retries_and_a_204_is_a_success_when_allowed(make: Any, clock: FakeClock) -> None:
    sender, script = make(problem(503, "down"))
    with pytest.raises(ServiceUnavailableError):
        execute(sender, options={"max_retries": 2})
    assert len(script.requests) == 3 and len(clock.sleeps) == 2
    sender, script = make(reply(204, raw=b""))
    assert execute(sender, method="DELETE", policy="idempotent_write", no_content_is_success=True).data == {"data": None}
    sender, script = make(reply(204, raw=b""))
    with pytest.raises(UnexpectedResponseError):
        execute(sender)


def test_c6_per_call_options_are_held_to_the_clients_bounds(make: Any) -> None:
    sender, script = make(OK)
    for options, name in [
        ({"timeout": 0}, "timeout"),
        ({"timeout": 301}, "timeout"),
        ({"connect_timeout": 20}, "connect_timeout"),
        ({"max_retries": 11}, "max_retries"),
        ({"max_retry_wait": -1}, "max_retry_wait"),
    ]:
        with pytest.raises(ConfigurationError, match=name):
            execute(sender, options=options)  # type: ignore[arg-type]
    assert script.requests == []
    execute(sender, options={"timeout": 5, "connect_timeout": 1})
    assert (script.options[0].timeout, script.options[0].connect_timeout) == (5, 1)


def test_the_credential_is_required_and_resolved_before_anything_is_sent(make: Any, clock: FakeClock) -> None:
    sender, script = make(OK, secrets=Secrets(None, None, None, clock))
    with pytest.raises(ConfigurationError, match=r"`api_key`.*WT15_API_KEY"):
        execute(sender)
    with pytest.raises(ConfigurationError, match=r"`metrics_token`.*WT15_METRICS_TOKEN"):
        execute(sender, api="ingest", credential=METRICS)
    with pytest.raises(ConfigurationError, match=r"`logs_token`.*WT15_LOGS_TOKEN"):
        execute(sender, api="ingest", credential=LOGS)
    assert script.requests == []
    sender, script = make(OK)
    execute(sender)
    assert script.requests[0][2]["Authorization"] == f"Bearer {API_KEY}" and script.requests[0][2]["Accept"] == "application/json"


def test_a_401_on_the_metrics_token_forgets_its_memo(make: Any, clock: FakeClock) -> None:
    calls = []

    def provider() -> str:
        calls.append(1)
        return METRICS_TOKEN

    secrets = Secrets(None, provider, None, clock)
    sender, _ = make(INGEST_OK, reply(401, {"status": "failure", "code": "unauthenticated", "message": "no"}), INGEST_OK, secrets=secrets)
    execute(sender, api="ingest", credential=METRICS, policy="idempotent_write", method="POST", body=b"{}")
    assert len(calls) == 1
    with pytest.raises(AuthenticationError):
        execute(sender, api="ingest", credential=METRICS, policy="idempotent_write", method="POST", body=b"{}")
    execute(sender, api="ingest", credential=METRICS, policy="idempotent_write", method="POST", body=b"{}")
    assert len(calls) == 2


def httpx_sender(handler: Any, clock: FakeClock) -> Sender:
    transport = HttpxTransport(httpx2.Client(transport=httpx2.MockTransport(handler), follow_redirects=False))
    return Sender(sender_core(clock), transport)


def sender_core(clock: FakeClock) -> SenderCore:
    from helpers import core

    return core(clock)


def test_c7_a_body_over_16_mib_is_response_too_large_and_never_retried(clock: FakeClock) -> None:
    hits = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        hits.append(1)
        return httpx2.Response(200, content=b"x" * (MAX_BODY_BYTES + 1), headers={"content-type": "application/json"})

    sender = httpx_sender(handler, clock)
    with pytest.raises(APIConnectionError) as caught:
        execute(sender)
    assert caught.value.response_too_large and caught.value.was_sent and len(hits) == 1 and clock.sleeps == []
    assert caught.value.__cause__ is None and caught.value.__context__ is None


def test_c7_a_redirect_is_not_followed_and_names_only_the_location_host(clock: FakeClock) -> None:
    hits = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        hits.append(str(request.url))
        return httpx2.Response(302, headers={"Location": "https://evil.example/secret/path?token=abc"})

    sender = httpx_sender(handler, clock)
    with pytest.raises(UnexpectedResponseError) as caught:
        execute(sender)
    assert hits == ["https://rest.test/v1/things"]
    assert str(caught.value) == "WatchTower15 API: redirect not followed (HTTP 302, to evil.example)."
    assert "secret" not in str(caught.value) and "token" not in str(caught.value)


def test_the_httpx_transport_reports_connect_failures_as_not_sent_and_read_failures_as_sent(clock: FakeClock) -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    def stall(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    with pytest.raises(APIConnectionError) as connect:
        execute(httpx_sender(refuse, clock), policy="connect_only", options={"max_retries": 0})
    assert connect.value.was_sent is False and not isinstance(connect.value, APITimeoutError)
    with pytest.raises(APITimeoutError) as read:
        execute(httpx_sender(stall, clock), options={"max_retries": 0})
    assert read.value.was_sent is True


def frames_text(error: BaseException) -> str:
    return "\n".join(repr(value) for frame, _ in traceback.walk_tb(error.__traceback__) for value in frame.f_locals.values())


def assert_no_credential(error: BaseException) -> None:
    everything = "\n".join([str(error), repr(error), repr(vars(error)), frames_text(error)])
    for secret in (API_KEY, API_KEY[7:], "Bearer"):
        assert secret not in everything
    assert error.__cause__ is None and error.__context__ is None


def test_c3_no_credential_in_an_error_after_a_401_or_a_connect_error(clock: FakeClock) -> None:
    def deny(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["authorization"] == f"Bearer {API_KEY}"
        return httpx2.Response(401, json={"code": "unauthenticated", "status": 401, "detail": "no"}, headers={"content-type": "application/problem+json"})

    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    with pytest.raises(AuthenticationError) as unauthorised:
        execute(httpx_sender(deny, clock), policy="connect_only", options={"max_retries": 0})
    assert_no_credential(unauthorised.value)
    with pytest.raises(APIConnectionError) as unreachable:
        execute(httpx_sender(refuse, clock), policy="connect_only", options={"max_retries": 0})
    assert_no_credential(unreachable.value)
