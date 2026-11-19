"""F3 and F5 for Flask (Plan WT15-SDK-00014 §9): `init_app`, the config keys and the environment, `teardown_request` in `per_request` mode, a bad API key beside a good metrics token. The `fake`
half comes with the fakes (row 9.1)."""

from __future__ import annotations

import zlib
from importlib.metadata import version
from typing import Any

import pytest
from conftest import Wire
from flask import Flask

from watchtower15 import Client, ConfigurationError
from watchtower15._core import user_agent
from watchtower15.integrations.flask import Extension, WatchTower15

METRICS_TOKEN = "wt15ms_" + "b" * 64
LOGS_TOKEN = "wt15ls_" + "c" * 64


def api_key() -> str:
    body = "a" * 64
    number = zlib.crc32(body.encode())
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    out = ""
    while number > 0:
        out = chars[number % 62] + out
        number //= 62
    return "wt15ak_" + body + out.rjust(6, "0")


def make(**config: Any) -> Flask:
    app = Flask(__name__)
    app.config.update({"WATCHTOWER15_API_KEY": api_key(), "WATCHTOWER15_METRICS_TOKEN": METRICS_TOKEN, "WATCHTOWER15_ALLOW_LIST": {"orders.count": "count"}, **config})

    @app.get("/ping")
    def ping() -> str:
        extension: Extension = app.extensions["watchtower15"]
        extension.aggregator.increment("orders.count")
        return "pong"

    return app


def test_init_app_registers_the_extension_names_the_framework_and_builds_nothing(wire: Wire) -> None:
    app = make()
    wt15 = WatchTower15()
    extension = wt15.init_app(app)
    assert app.extensions["watchtower15"] is extension and wt15.extension is extension and wire.requests == []
    assert user_agent.UserAgent().build().endswith(f" flask/{version('flask')}")
    assert extension._client is None and extension._aggregator is None  # lazy
    client = extension.client
    assert extension.client is client and isinstance(client, Client) and "api_key='wt15ak_…" in repr(client)
    aggregator = extension.aggregator
    assert extension.aggregator is aggregator and aggregator._client is not client  # on its own Client
    assert WatchTower15(make()).extension is not None


def test_the_environment_fills_what_the_config_leaves_out(wire: Wire, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WT15_API_KEY", api_key())
    monkeypatch.setenv("WT15_LOGS_TOKEN", LOGS_TOKEN)
    app = Flask(__name__)
    app.config["WATCHTOWER15_METRICS_TOKEN"] = METRICS_TOKEN
    extension = WatchTower15(app).extension
    assert extension is not None
    text = repr(extension.client)
    assert "api_key='wt15ak_…" in text and "metrics_token='wt15ms_…" in text and "logs_token='wt15ls_…" in text


def test_per_request_flushes_on_teardown_and_background_does_nothing(wire: Wire) -> None:
    app = make(WATCHTOWER15_FLUSH="per_request")
    WatchTower15(app)
    assert app.test_client().get("/ping").data == b"pong"
    assert wire.requests and wire.requests[0]["body"]["points"][0]["metric"] == "orders.count"
    quiet = make()
    WatchTower15(quiet)
    before = len(wire.requests)
    assert quiet.test_client().get("/ping").data == b"pong"
    assert len(wire.requests) == before
    quiet.extensions["watchtower15"].close()


def test_a_bad_flush_value_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="background"):
        WatchTower15(make(WATCHTOWER15_FLUSH="sometimes"))


def test_f5_a_bad_api_key_does_not_stop_counting_and_flushing(wire: Wire) -> None:
    app = make(WATCHTOWER15_API_KEY="wt15ak_bad", WATCHTOWER15_FLUSH="per_request")
    extension = WatchTower15(app).extension
    assert extension is not None
    with pytest.raises(ConfigurationError, match="api_key"):
        _ = extension.client
    assert app.test_client().get("/ping").data == b"pong"
    assert wire.requests and not extension.aggregator._client._secrets.has("api_key")  # type: ignore[attr-defined]


def test_fake_true_binds_the_fakes(wire: Wire) -> None:
    from watchtower15.testing import FakeAggregator, FakeClient

    app = make(WATCHTOWER15_FAKE=True, WATCHTOWER15_FLUSH="per_request")
    extension = WatchTower15(app).extension
    assert extension is not None and isinstance(extension.client, FakeClient) and isinstance(extension.aggregator, FakeAggregator)
    assert app.test_client().get("/ping").data == b"pong"
    extension.aggregator.assert_incremented("orders.count")  # type: ignore[attr-defined]
    assert extension.aggregator.client.pushed_points()[0]["metric"] == "orders.count" and wire.requests == []  # type: ignore[attr-defined]
