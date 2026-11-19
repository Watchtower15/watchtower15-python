"""The Flask integration (Plan WT15-SDK-00014 D21): `WatchTower15(app)` or `init_app(app)` reads the `WATCHTOWER15_*` config keys (else the environment), `app.extensions["watchtower15"]` holds the
`client` and the `aggregator` (on its own `Client` that holds the metrics token alone, so a bad API key never stops counting), and in `per_request` mode `teardown_request` flushes."""

from __future__ import annotations

import threading
from importlib.metadata import PackageNotFoundError, version
from typing import Any, cast

from flask import Flask

from watchtower15._client import Client
from watchtower15._core import user_agent
from watchtower15.integrations import _common
from watchtower15.integrations.logging import DRAIN_TIMEOUT_S, drain_all
from watchtower15.metrics import Aggregator

EXTENSION = "watchtower15"
KEYS = ("API_KEY", "METRICS_TOKEN", "LOGS_TOKEN", "API_URL", "INGEST_URL", "APP_INFO", "ALLOW_LIST", "HEARTBEAT", "ENABLED", "FLUSH", "FAKE")


class Extension:
    """What `app.extensions["watchtower15"]` holds: the settings and the lazily built `client` and `aggregator`."""

    def __init__(self, settings: _common.Settings) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        self._client: Client | None = None
        self._aggregator: Aggregator | None = None

    @property
    def client(self) -> Client:
        """The shared sync `Client`, built at first use."""
        with self._lock:
            if self._client is None:
                self._client = _common.build_client(self.settings)
            return self._client

    @property
    def aggregator(self) -> Aggregator:
        """The aggregator, on its own `Client` holding the metrics token alone, built at first use."""
        with self._lock:
            if self._aggregator is None:
                self._aggregator = _common.build_aggregator(self.settings)
            return self._aggregator

    def flush_now(self, exc: BaseException | None = None) -> None:
        """The per-request flush (a `teardown_request` hook): the aggregator's final flush if one was built, every handler's drain; never raises."""
        try:
            if self.settings.flush != "per_request":
                return
            if self._aggregator is not None:
                self._aggregator.flush(final=True)
            drain_all()
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return

    def close(self) -> None:
        """Close the aggregator and drain the handlers within 10 s, and close the client."""
        try:
            if self._aggregator is not None:
                self._aggregator.close(timeout=DRAIN_TIMEOUT_S)
            drain_all(DRAIN_TIMEOUT_S)
            if self._client is not None:
                self._client.close()
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return


class WatchTower15:
    """`WatchTower15(app)` or `WatchTower15().init_app(app)`."""

    def __init__(self, app: Flask | None = None) -> None:
        self.extension: Extension | None = None
        if app is not None:
            self.init_app(app)

    def init_app(self, app: Flask) -> Extension:
        """Read the config, register the extension and, in `per_request` mode, the `teardown_request` hook."""
        source = cast("dict[str, Any]", app.config)
        config: dict[str, Any] = {key: source.get(f"WATCHTOWER15_{key}") for key in KEYS}
        flush = config["FLUSH"] or "background"
        settings = _common.resolve(
            api_key=config["API_KEY"],
            metrics_token=config["METRICS_TOKEN"],
            logs_token=config["LOGS_TOKEN"],
            api_url=config["API_URL"],
            ingest_url=config["INGEST_URL"],
            app_info=config["APP_INFO"],
            allow_list=config["ALLOW_LIST"],
            heartbeat=config["HEARTBEAT"],
            enabled=True if config["ENABLED"] is None else bool(config["ENABLED"]),
            flush=flush,
            fake=bool(config["FAKE"]),
        )
        extension = Extension(settings)
        app.extensions[EXTENSION] = extension
        try:
            user_agent.set_framework("flask", version("flask"))
        except PackageNotFoundError:
            pass
        if settings.flush == "per_request":
            app.teardown_request(extension.flush_now)
        self.extension = extension
        return extension
