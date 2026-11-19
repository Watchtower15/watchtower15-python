"""F2 and F5 for FastAPI (Plan WT15-SDK-00014 §9): `lifespan`, `lifespan_around`, `Depends(wt15.client)`, shutdown, the ASGI middleware in `per_request` mode, and a bad API key beside a good
metrics token. The `fake=True` half comes with the fakes (row 9.1)."""

from __future__ import annotations

import threading
import time
import zlib
from typing import Any

import fastapi
import httpx2
import pytest
from conftest import Wire
from fastapi import Depends, FastAPI

from watchtower15 import AsyncClient, ConfigurationError
from watchtower15._core import user_agent
from watchtower15.integrations.fastapi import WatchTower15, WatchTower15Middleware


def api_key() -> str:
    body = "a" * 64
    number = zlib.crc32(body.encode())
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    out = ""
    while number > 0:
        out = chars[number % 62] + out
        number //= 62
    return "wt15ak_" + body + out.rjust(6, "0")


METRICS_TOKEN = "wt15ms_" + "b" * 64
LOOPBACK = {"api_url": "http://127.0.0.1:9/v1", "ingest_url": "http://127.0.0.1:9"}


def make(wt15: WatchTower15, **kwargs: Any) -> FastAPI:
    app = FastAPI(**kwargs)
    ids: list[int] = []

    @app.get("/ping")
    async def ping(client: AsyncClient = Depends(wt15.client)) -> dict[str, int]:  # noqa: B008 -- FastAPI's own idiom
        ids.append(id(client))
        wt15.aggregator.increment("orders.count")
        return {"client": id(client), "loop": threading.get_ident()}

    app.state.ids = ids
    return app


def transport(app: FastAPI) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test")


def settings(**extra: Any) -> dict[str, Any]:
    return {"api_key": api_key(), "metrics_token": METRICS_TOKEN, "allow_list": {"orders.count": "count"}, **LOOPBACK, **extra}


@pytest.mark.asyncio
async def test_the_dependency_is_one_shared_async_client_and_the_framework_is_named(wire: Wire) -> None:
    wt15 = WatchTower15(**settings())
    app = make(wt15, lifespan=wt15.lifespan)
    assert user_agent.UserAgent().build().endswith(f" fastapi/{fastapi.__version__}")
    async with app.router.lifespan_context(app), transport(app) as http:
        reply = await http.get("/ping")
        assert reply.status_code == 200, reply.text
        first = reply.json()
        second = (await http.get("/ping")).json()
    assert first["client"] == second["client"] and isinstance(wt15.client(), AsyncClient)


@pytest.mark.asyncio
async def test_lifespan_around_wraps_the_applications_own_and_shutdown_closes_everything_within_ten_seconds(wire: Wire) -> None:
    events: list[str] = []

    class Own:
        def __init__(self, app: Any) -> None:
            self.app = app

        async def __aenter__(self) -> None:
            events.append("own-start")

        async def __aexit__(self, *exc: Any) -> None:
            events.append("own-stop")

    wt15 = WatchTower15(**settings())
    app = make(wt15, lifespan=wt15.lifespan_around(Own))
    started = time.monotonic()
    async with app.router.lifespan_context(app), transport(app) as http:
        await http.get("/ping")
        events.append("served")
    assert events == ["own-start", "served", "own-stop"] and time.monotonic() - started < 10
    assert any("metric" in r["path"] for r in wire.requests)  # the aggregator's final flush at shutdown
    assert wt15.client()._sender._transport._client.is_closed  # type: ignore[attr-defined]  # the AsyncClient was closed
    assert wt15.aggregator._thread is None or not wt15.aggregator._thread.is_alive()


@pytest.mark.asyncio
async def test_per_request_flushes_in_a_worker_thread_and_before_the_middleware_returns(wire: Wire) -> None:
    wt15 = WatchTower15(**settings(flush="per_request"))
    app = make(wt15, lifespan=wt15.lifespan)
    app.add_middleware(WatchTower15Middleware, wt15=wt15)
    async with app.router.lifespan_context(app), transport(app) as http:
        body = (await http.get("/ping")).json()
        assert wire.requests, "the flush finished before the middleware's call returned"
        assert all(r["thread"] != body["loop"] for r in wire.requests) and wire.requests[0]["body"]["points"][0]["metric"] == "orders.count"


@pytest.mark.asyncio
async def test_background_mode_flushes_nothing_per_request(wire: Wire) -> None:
    wt15 = WatchTower15(**settings())
    app = make(wt15)
    app.add_middleware(WatchTower15Middleware, wt15=wt15)
    async with transport(app) as http:
        await http.get("/ping")
    assert wire.requests == []
    wt15.shutdown()


@pytest.mark.asyncio
async def test_f5_a_bad_api_key_does_not_stop_counting_and_flushing(wire: Wire) -> None:
    wt15 = WatchTower15(**settings(api_key="wt15ak_bad", flush="per_request"))
    with pytest.raises(ConfigurationError, match="api_key"):
        wt15.client()
    wt15.aggregator.increment("orders.count", 2)
    wt15.flush_now()
    assert wire.requests and wire.requests[0]["body"]["points"][0]["value"] == 2
    assert not wt15.aggregator._client._secrets.has("api_key")  # type: ignore[attr-defined]


def test_a_bad_flush_value_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="background"):
        WatchTower15(flush="sometimes")


@pytest.mark.asyncio
async def test_fake_true_binds_the_fakes(wire: Wire) -> None:
    from watchtower15.testing import AsyncFakeClient, FakeAggregator

    wt15 = WatchTower15(fake=True, allow_list={"orders.count": "count"}, flush="per_request")
    app = make(wt15, lifespan=wt15.lifespan)
    app.add_middleware(WatchTower15Middleware, wt15=wt15)
    async with app.router.lifespan_context(app), transport(app) as http:
        await http.get("/ping")
    assert isinstance(wt15.client(), AsyncFakeClient) and isinstance(wt15.aggregator, FakeAggregator)
    wt15.aggregator.assert_incremented("orders.count")
    assert wt15.aggregator.client.pushed_points()[0]["metric"] == "orders.count" and wire.requests == []
