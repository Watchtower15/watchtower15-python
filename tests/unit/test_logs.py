"""L1 to L4 and L6 (Plan WT15-SDK-00014 §9): the failure table and the breaker, the recursion guard, overflow and `emit()` timing, the level map and the handler's drain."""

from __future__ import annotations

import gzip
import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from conftest import API_KEY, LOGS_TOKEN, FakeClock

from watchtower15 import Client, ConfigurationError
from watchtower15.integrations.logging import WatchTower15Handler, level_name
from watchtower15.logs import LogFlushReport, LogShipper
from watchtower15.logs._breaker import STORE, BreakerStore

T0 = 1_798_761_600.0
OK = {"status": "success", "data": {"accepted": True, "lines": 1}}


def answer(code: int, body: Any = None, headers: dict[str, str] | None = None) -> Callable[[], httpx2.Response]:
    return lambda: httpx2.Response(code, json=body if body is not None else {"status": "failure", "code": "x", "message": "m"}, headers=headers)


def ok() -> httpx2.Response:
    return httpx2.Response(200, json=OK)


def make_client(clock: FakeClock, *answers: Any, token: str | None = LOGS_TOKEN) -> tuple[Client, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []
    queue = list(answers) or [ok]

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item()

    return Client(api_key=API_KEY, logs_token=token, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock), seen


def line(text: str = "hello", **extra: Any) -> dict[str, Any]:
    return {"message": text, "log_level": "info", "logged_at": int(T0 * 1000), **extra}


def shipper(clock: FakeClock, *answers: Any, token: str | None = LOGS_TOKEN) -> tuple[LogShipper, list[httpx2.Request], list[logging.LogRecord]]:
    client, seen = make_client(clock, *answers, token=token)
    reports: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            reports.append(record)

    capture = Capture()
    logging.getLogger("watchtower15").addHandler(capture)
    logging.getLogger("watchtower15").setLevel(logging.DEBUG)
    return LogShipper(client, clock=clock, store=BreakerStore()), seen, reports


@pytest.fixture(autouse=True)
def clean_logger() -> Any:
    STORE.reinit_after_fork()  # no stop or hold survives from another test
    yield
    logging.getLogger("watchtower15").handlers = [h for h in logging.getLogger("watchtower15").handlers if isinstance(h, logging.NullHandler)]


def test_l1_a_sent_batch_is_counted_and_blank_messages_and_bad_stream_names_are_handled(clock: FakeClock) -> None:
    ship, seen, reports = shipper(clock)
    report = ship.ship([line("a", stream_name="web/app"), line("   "), line("b", stream_name="bad stream!")])
    assert isinstance(report, LogFlushReport) and report.lines_sent == 2 and report.not_sent == {"invalid_payload": 1} and len(reports) == 1
    sent = json.loads(gzip.decompress(seen[0].content))["lines"]
    assert [x["message"] for x in sent] == ["a", "b"] and sent[0]["stream_name"] == "web/app" and "stream_name" not in sent[1]
    assert seen[0].headers["authorization"] == f"Bearer {LOGS_TOKEN}" and "idempotency-key" in seen[0].headers
    assert ship.ship([]) == LogFlushReport()


def test_l1_a_missing_token_and_a_failing_client_are_standing_reasons_reported_at_most_hourly(clock: FakeClock) -> None:
    ship, seen, reports = shipper(clock, token=None)
    first = ship.ship([line(), line()])
    assert first.not_sent == {"missing_token": 2} and len(first.reports) == 1 and seen == []
    second = ship.ship([line()])
    assert second.not_sent == {"missing_token": 1} and second.reports == [] and len(reports) == 1  # standing: not reported again within the hour
    clock.advance(3601)
    assert len(ship.ship([line()]).reports) == 1

    def bad() -> Client:
        raise ConfigurationError("no")

    failing = LogShipper(bad, clock=clock, store=BreakerStore())
    assert failing.ship([line(), line(), line()]).not_sent == {"config": 3}


@pytest.mark.parametrize(
    ("answer_", "reason", "hold_s"),
    [
        (answer(429, {"status": "failure", "code": "log_volume_limit_reached", "message": "stop", "data": {"resumes_at": int((T0 + 600) * 1000)}}), "volume_limit", 600),
        (answer(429, {"status": "failure", "code": "log_volume_limit_reached", "message": "stop"}, {"Retry-After": "120"}), "volume_limit", 120),
        (answer(429, {"status": "failure", "code": "log_volume_limit_reached", "message": "stop"}), "volume_limit", 3600),
        (answer(429, {"status": "failure", "code": "slow", "message": "no"}, {"Retry-After": "2"}), "rate_limited", 2),
        (httpx2.ConnectError("down"), "connection", 60),
        (answer(500), "rejected_500", 60),
        (answer(403), "rejected_403", 60),
    ],
)
def test_l1_the_breaker_opens_for_each_stop_and_hold_and_closes_after_a_probe(clock: FakeClock, answer_: Any, reason: str, hold_s: int) -> None:
    clock.current = T0
    up = {"now": False}
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if up["now"]:
            return ok()
        if isinstance(answer_, Exception):
            raise answer_
        return answer_()

    client = Client(api_key=API_KEY, logs_token=LOGS_TOKEN, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock)
    reports: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            reports.append(record)

    logging.getLogger("watchtower15").addHandler(Capture())
    ship = LogShipper(client, clock=clock, store=BreakerStore())
    first = ship.ship([line(), line()])
    assert first.not_sent == {reason: 2} and first.lines_sent == 0 and len(first.reports) == 1 and "wt15_until" in next(r for r in reports if r.__dict__.get("wt15_report")).__dict__
    attempts = len(seen)
    held = ship.ship([line()])  # while the stop or hold lasts, lines are counted without a send
    assert held.not_sent in ({"volume_limit": 1}, {"held": 1}) and len(seen) == attempts
    up["now"] = True
    clock.advance(hold_s + 1)
    probe = ship.ship([line(), line()])
    assert probe.lines_sent == 2 and probe.not_sent == {} and len(seen) > attempts  # the probe went through and closed the breaker
    assert ship.ship([line()]).lines_sent == 1


def test_l1_a_rejection_without_a_hold_and_an_unreadable_answer(clock: FakeClock) -> None:
    ship, seen, _ = shipper(clock, answer(400, {"status": "failure", "code": "bad", "message": "no"}))
    first = ship.ship([line()])
    assert first.not_sent == {"rejected_400": 1} and len(first.reports) == 1
    again = ship.ship([line()])
    assert len(seen) == 2 and again.not_sent == {"rejected_400": 1} and len(again.reports) == 1  # a 400 is reported each time and holds nothing
    ship404, _, _ = shipper(clock, answer(404, {"status": "failure", "code": "nf", "message": "no"}))
    one = ship404.ship([line()])
    two = ship404.ship([line()])
    assert one.not_sent == {"rejected_404": 1} and len(one.reports) == 1 and two.reports == []  # standing: once an hour
    edge = LogShipper(make_client(clock, lambda: httpx2.Response(502, text="<html>", headers={"content-type": "text/html"}))[0], clock=clock, store=BreakerStore())
    result = edge.ship([line()])
    assert result.not_sent == {"rejected_502": 1}


def test_l2_the_handler_drops_its_own_report_and_the_http_librarys_debug_records(clock: FakeClock) -> None:
    client, seen = make_client(clock, httpx2.ConnectError("down"))
    handler = WatchTower15Handler(client, flush_interval=None, _clock=clock)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        logging.getLogger("app").info("one")
        logging.getLogger("watchtower15").warning("own")
        logging.getLogger("watchtower15.x").warning("own too")
        logging.getLogger("app").warning("report-like", extra={"wt15_report": True})
        report = handler.drain()
        # while the thread is sending, every record it emits is dropped by the filter, the HTTP library's debug among them
        assert report.lines_sent == 0 and report.not_sent == {"connection": 1} and len(report.reports) == 1
        assert len(handler._queue) == 0
        with __import__("watchtower15.logs._guard", fromlist=["sending"]).sending():
            logging.getLogger("httpx2").debug("connect_tcp.started host='x'")
        assert len(handler._queue) == 0
        logging.getLogger("httpx2").debug("outside a send, an ordinary record")
        assert len(handler._queue) == 1
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
        handler.close()


def test_l2_the_report_is_dropped_by_the_filter_without_waiting_on_the_handlers_lock(clock: FakeClock) -> None:
    client, _ = make_client(clock, httpx2.ConnectError("down"))
    handler = WatchTower15Handler(client, flush_interval=None, _clock=clock)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.WARNING)
    try:
        logging.getLogger("app").error("queued")
        done = threading.Event()
        timings: dict[str, float] = {}

        def shutdown_like() -> None:
            started = time.monotonic()
            handler.acquire()  # as logging.shutdown does: the handler's lock held across flush() and close()
            try:
                handler.flush()
                handler.close()
            finally:
                handler.release()
            timings["seconds"] = time.monotonic() - started
            done.set()

        thread = threading.Thread(target=shutdown_like, daemon=True)
        thread.start()
        assert done.wait(5), "flush() and close() must return before their timeout: the report is dropped at once by the filter"
        assert timings["seconds"] < 5 and len(handler._queue) == 0
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)


def test_l3_10001_records_with_ingest_down_keep_10000_and_emit_never_waits_on_the_network(clock: FakeClock) -> None:
    release = threading.Event()

    def hang(request: httpx2.Request) -> httpx2.Response:
        release.wait(30)
        return httpx2.Response(200, json=OK)

    client = Client(api_key=API_KEY, logs_token=LOGS_TOKEN, http_client=httpx2.Client(transport=httpx2.MockTransport(hang)), _clock=clock)
    handler = WatchTower15Handler(client, flush_interval=60.0, batch_size=100_000, _clock=clock)
    logger = logging.getLogger("l3")
    logger.propagate = False
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        started = time.monotonic()
        for i in range(10_001):
            logger.info("record %d", i)
        elapsed = time.monotonic() - started
        assert elapsed < 5 and len(handler._queue) == 10_000 and handler._overflow == 1
    finally:
        logger.removeHandler(handler)
        release.set()
    report = handler.drain()
    assert report.not_sent.get("overflow") == 1


@pytest.mark.parametrize(
    ("levelno", "name"),
    [
        (logging.CRITICAL, "critical"),
        (logging.ERROR, "error"),
        (logging.WARNING, "warning"),
        (logging.INFO, "info"),
        (logging.DEBUG, "debug"),
        (25, "info"),
        (45, "error"),
        (5, "debug"),
        (0, "debug"),
        (60, "critical"),
    ],
)
def test_l4_the_level_map(levelno: int, name: str) -> None:
    assert level_name(levelno) == name


def test_l4_exc_info_extras_and_stream_names(clock: FakeClock) -> None:
    handler = WatchTower15Handler(make_client(clock)[0], flush_interval=None, include_extra=True, stream="web/app", _clock=clock)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger = logging.getLogger("l4")
    logger.propagate = False
    logger.addHandler(handler)
    logger.setLevel(5)
    try:
        try:
            raise ValueError("boom")
        except ValueError:
            logger.exception("failed %s", "now", extra={"user": "u-1", "n": 3})
        logger.log(5, "low")
        logger.log(25, "mid")
    finally:
        logger.removeHandler(handler)
    first, low, mid = list(handler._queue)
    assert (
        first["log_level"] == "error" and first["message"].startswith("ERROR failed now\nTraceback") and "ValueError: boom" in first["message"] and first["message"].endswith('{"user": "u-1", "n": 3}')
    )
    assert first["stream_name"] == "web/app" and isinstance(first["logged_at"], int) and first["logged_at"] > 1_000_000_000_000
    assert (low["log_level"], mid["log_level"]) == ("debug", "info")
    bare = WatchTower15Handler(make_client(clock)[0], flush_interval=None, _clock=clock)
    other = logging.getLogger("l4.named")
    other.propagate = False
    other.addHandler(bare)
    other.warning("w")
    other.removeHandler(bare)
    assert bare._queue[0]["stream_name"] == "l4.named" and "{" not in bare._queue[0]["message"]


def test_l6_flush_interval_none_starts_no_thread_and_drain_ships_one_push_in_three_chunks(clock: FakeClock) -> None:
    client, seen = make_client(clock, lambda: httpx2.Response(200, json=OK))
    before = [t.name for t in threading.enumerate() if t.name == "watchtower15-logs"]
    handler = WatchTower15Handler(client, flush_interval=None, batch_size=5_000, _clock=clock)
    logger = logging.getLogger("l6")
    logger.propagate = False
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        for i in range(2_500):
            logger.info("line %d", i)
    finally:
        logger.removeHandler(handler)
    assert [t.name for t in threading.enumerate() if t.name == "watchtower15-logs"] == before and handler._thread is None
    report = handler.drain()
    assert report.lines_sent == 2_500 and report.not_sent == {} and len(seen) == 3
    assert [len(json.loads(gzip.decompress(r.content))["lines"]) for r in seen] == [1000, 1000, 500]
    assert handler.flush() is None


def test_l6_a_handler_with_no_client_and_a_malformed_key_is_built_without_raising_and_counts_config(clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WT15_API_KEY", "wt15ak_malformed")
    handler = WatchTower15Handler(flush_interval=None, _clock=clock)
    logger = logging.getLogger("l6b")
    logger.propagate = False
    logger.addHandler(handler)
    logger.warning("hello")
    first = handler.drain()
    assert first.not_sent == {"config": 1} and first.lines_sent == 0
    logger.warning("again")
    assert handler.drain().not_sent == {"config": 1}  # the next flush builds the client again
    logger.removeHandler(handler)
    handler.close()
