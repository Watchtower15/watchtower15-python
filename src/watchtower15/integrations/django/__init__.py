"""The Django integration (Plan WT15-SDK-00014 D20): `INSTALLED_APPS += ["watchtower15.integrations.django"]`, `settings.WATCHTOWER15`, the lazy shared accessors `client()`,
`async_client()` and `aggregator()`, `WatchTower15Middleware` and `LogHandler` for `LOGGING`.

`LOGGING` is applied before the app registry is ready, so this module imports no model and reads `settings` only at the first send."""

from __future__ import annotations

from typing import Any

from watchtower15.integrations.django._shared import aggregator, async_client, client, config, reset
from watchtower15.integrations.django.middleware import WatchTower15Middleware
from watchtower15.integrations.logging import WatchTower15Handler


class LogHandler(WatchTower15Handler):
    """A `WatchTower15Handler` for `LOGGING` whose client is the shared accessor, so `settings.WATCHTOWER15` reaches it: `{"class": "watchtower15.integrations.django.LogHandler"}`."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(client, **kwargs)


__all__ = ["LogHandler", "WatchTower15Middleware", "aggregator", "async_client", "client", "config", "reset"]
