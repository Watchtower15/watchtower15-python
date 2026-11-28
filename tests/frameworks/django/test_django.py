"""F1 and F5 for Django (Plan WT15-SDK-00014 §9): settings, the environment fallback, the middleware in both modes on sync and async views, a bad API key beside a good metrics token. The
`fake: True` half of F1 comes with the fakes (row 9.1)."""

from __future__ import annotations

import gzip
import json
import logging
import logging.config
import threading
from collections.abc import Iterator
from functools import partial
from typing import Any

import django
import httpx2
import pytest
from django.test import AsyncClient as DjangoAsyncClient
from django.test import Client as DjangoClient
from django.test import override_settings
from urls import LOOP_THREADS

from watchtower15 import AsyncClient, Client, ConfigurationError
from watchtower15._core import user_agent
from watchtower15.integrations import django as wt15
from watchtower15.integrations.django import _shared
from watchtower15.logs._breaker import STORE

API_KEY = "wt15ak_" + "a" * 64
METRICS_TOKEN = "wt15ms_" + "b" * 64
LOGS_TOKEN = "wt15ls_" + "c" * 64
OK_METRICS = {"status": "success", "data": {"accepted": True, "points": 1, "rejected": {}}}
OK_LOGS = {"status": "success", "data": {"accepted": True, "lines": 1}}


def api_key() -> str:
    import zlib

    body = "a" * 64
    number = zlib.crc32(body.encode())
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    out = ""
    while number > 0:
        out = chars[number % 62] + out
        number //= 62
    return "wt15ak_" + body + out.rjust(6, "0")


class Wire:
    """What the mock transport saw: each request's path, the thread it was handled on and its decoded body."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(gzip.decompress(request.content)) if request.content else None
        self.requests.append({"path": request.url.path, "thread": threading.get_ident(), "body": body, "headers": dict(request.headers)})
        return httpx2.Response(200, json=OK_LOGS if "log-sources" in request.url.path else OK_METRICS)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Iterator[Wire]:
    wire = Wire()
    http = partial(httpx2.Client, transport=httpx2.MockTransport(wire.handler))
    monkeypatch.setattr(_shared, "Client", partial(Client, http_client=http()))
    monkeypatch.setattr(_shared, "AsyncClient", partial(AsyncClient, async_http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(wire.handler))))
    for name in ("WT15_API_KEY", "WT15_METRICS_TOKEN", "WT15_LOGS_TOKEN", "WT15_API_URL", "WT15_INGEST_URL"):
        monkeypatch.delenv(name, raising=False)
    STORE.reinit_after_fork()
    LOOP_THREADS.clear()
    wt15.reset()
    yield wire
    wt15.reset()
    logging.getLogger().handlers = [h for h in logging.getLogger().handlers if not isinstance(h, wt15.LogHandler)]


def settings(**overrides: Any) -> Any:
    base: dict[str, Any] = {"api_key": api_key(), "metrics_token": METRICS_TOKEN, "logs_token": LOGS_TOKEN, "metrics": {"allow_list": {"orders.count": "count"}}}
    base.update(overrides)
    return override_settings(WATCHTOWER15=base)


def test_ready_names_the_framework_and_builds_nothing(wire: Wire) -> None:
    assert user_agent.UserAgent().build().endswith(f" django/{django.get_version()}")
    assert _shared._client is None and _shared._aggregator is None and wire.requests == []


def test_the_accessors_are_lazy_shared_and_read_the_settings(wire: Wire) -> None:
    with settings(app_info="shop/1.2.3"):
        assert _shared._client is None
        first = wt15.client()
        assert wt15.client() is first and isinstance(first, Client) and "api_key='wt15ak_…" in repr(first)
        assert first._user_agent.build().endswith("shop/1.2.3")
        shared_async = wt15.async_client()
        assert wt15.async_client() is shared_async and isinstance(shared_async, AsyncClient)
        aggregator = wt15.aggregator()
        assert wt15.aggregator() is aggregator and aggregator.enabled and aggregator._client is not first  # on its own client


def test_the_environment_fills_what_the_settings_leave_out(wire: Wire, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WT15_API_KEY", api_key())
    monkeypatch.setenv("WT15_METRICS_TOKEN", METRICS_TOKEN)
    monkeypatch.setenv("WT15_API_URL", "http://127.0.0.1:9/v1")
    with override_settings(WATCHTOWER15={"logs_token": LOGS_TOKEN}):
        text = repr(wt15.client())
        assert "api_key='wt15ak_…" in text and "metrics_token='wt15ms_…" in text and "logs_token='wt15ls_…" in text and "api_url='http://127.0.0.1:9/v1'" in text
    with override_settings(WATCHTOWER15={"flush": "sometimes"}), pytest.raises(ConfigurationError, match="background"):
        wt15.reset()
        wt15.config()


def test_per_request_flushes_after_a_sync_view(wire: Wire) -> None:
    with settings(flush="per_request"):
        response = DjangoClient().get("/sync/")
        assert response.status_code == 200
        paths = [r["path"] for r in wire.requests]
        assert "/api/metric-sources/ingest" in paths  # the open bucket, sent by the final flush before the response returned
        point = next(r["body"]["points"][0] for r in wire.requests if "metric" in r["path"])
        assert point["metric"] == "orders.count" and point["value"] == 1 and point["metric_type"] == "count"


def test_background_mode_does_nothing_after_a_response(wire: Wire) -> None:
    with settings():
        assert DjangoClient().get("/sync/").status_code == 200
        assert wire.requests == []


@pytest.mark.asyncio
async def test_per_request_flushes_an_async_view_in_another_thread_before_the_response_returns(wire: Wire) -> None:
    with settings(flush="per_request"):
        response = await DjangoAsyncClient().get("/async/")
        assert response.status_code == 200
        assert wire.requests, "the flush finished before the response was handed back"
        assert LOOP_THREADS and all(r["thread"] != LOOP_THREADS[0] for r in wire.requests)  # a worker thread, not the event loop's


def test_the_log_handler_for_logging_ships_through_the_shared_client(wire: Wire) -> None:
    with settings(flush="per_request"):
        logging.config.dictConfig(
            {
                "version": 1,
                "disable_existing_loggers": False,
                "handlers": {"wt15": {"class": "watchtower15.integrations.django.LogHandler", "flush_interval": None}},
                "root": {"handlers": ["wt15"], "level": "WARNING"},
            }
        )
        assert DjangoClient().get("/sync/").status_code == 200
        lines = [line for r in wire.requests if "log-sources" in r["path"] for line in r["body"]["lines"]]
        assert [x["message"] for x in lines] == ["sync view"]


def test_f5_a_bad_api_key_does_not_stop_counting_and_flushing(wire: Wire) -> None:
    with settings(api_key="wt15ak_badkey", flush="per_request"):
        with pytest.raises(ConfigurationError, match="api_key"):
            wt15.client()
        assert DjangoClient().get("/sync/").status_code == 200
        assert any("metric" in r["path"] for r in wire.requests)
        assert wt15.aggregator()._client._secrets.has("api_key") is False and wt15.aggregator()._client._secrets.has("metrics_token")


def test_fake_true_binds_the_fakes(wire: Wire) -> None:
    from watchtower15.testing import AsyncFakeClient, FakeAggregator, FakeClient

    with override_settings(WATCHTOWER15={"fake": True, "flush": "per_request", "metrics": {"allow_list": {"orders.count": "count"}}}):
        logging.config.dictConfig(
            {
                "version": 1,
                "disable_existing_loggers": False,
                "handlers": {"wt15": {"class": "watchtower15.integrations.django.LogHandler", "flush_interval": None}},
                "root": {"handlers": ["wt15"], "level": "WARNING"},
            }
        )
        fake_client, fake_aggregator = wt15.client(), wt15.aggregator()
        assert isinstance(fake_client, FakeClient) and isinstance(wt15.async_client(), AsyncFakeClient) and isinstance(fake_aggregator, FakeAggregator)
        assert DjangoClient().get("/sync/").status_code == 200
        fake_aggregator.assert_incremented("orders.count")
        assert fake_aggregator.client.pushed_points()[0]["metric"] == "orders.count"  # the middleware's final flush reached the fake
        assert [x["message"] for x in fake_client.pushed_lines()] == ["sync view"]
        assert wire.requests == []  # nothing left the process
