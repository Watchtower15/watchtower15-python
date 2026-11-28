"""What the FastAPI and Flask integrations share (Plan WT15-SDK-00014 D21): the settings, the environment fallback, and the two ways a client is built: the shared one, and the
aggregator's own, which holds the metrics token alone so a bad API key never stops counting."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from watchtower15._client import AsyncClient, Client
from watchtower15._core import environment
from watchtower15.errors import ConfigurationError
from watchtower15.metrics import Aggregator

FLUSH_MODES = ("background", "per_request")


@dataclass(frozen=True, slots=True)
class Settings:
    """The integration's settings, the credentials and URLs filled from the environment where left out."""

    api_key: str | None
    metrics_token: str | None
    logs_token: str | None
    api_url: str | None
    ingest_url: str | None
    app_info: str | None
    allow_list: Mapping[str, str] | None
    heartbeat: str | None
    enabled: bool
    flush: str
    fake: bool

    def options(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.api_url:
            out["api_url"] = self.api_url
        if self.ingest_url:
            out["ingest_url"] = self.ingest_url
        if self.app_info:
            out["app_info"] = self.app_info
        return out


def _text(value: str | None) -> str | None:
    return value if isinstance(value, str) and value.strip() != "" else None


def resolve(
    *,
    api_key: str | None = None,
    metrics_token: str | None = None,
    logs_token: str | None = None,
    api_url: str | None = None,
    ingest_url: str | None = None,
    app_info: str | None = None,
    allow_list: Mapping[str, str] | None = None,
    heartbeat: str | None = None,
    enabled: bool = True,
    flush: str = "background",
    fake: bool = False,
) -> Settings:
    """Settings from arguments, the environment filling what they leave out; a `flush` that is neither `background` nor `per_request` is refused."""
    if flush not in FLUSH_MODES:
        raise ConfigurationError("`flush` must be `background` or `per_request`.")
    env = environment.read()
    return Settings(
        _text(api_key) or env.get("api_key"),
        _text(metrics_token) or env.get("metrics_token"),
        _text(logs_token) or env.get("logs_token"),
        _text(api_url) or env.get("api_url"),
        _text(ingest_url) or env.get("ingest_url"),
        _text(app_info),
        allow_list,
        _text(heartbeat),
        bool(enabled),
        flush,
        bool(fake),
    )


def build_client(settings: Settings) -> Client:
    if settings.fake:
        from watchtower15.testing import FakeClient

        return FakeClient()
    return Client(api_key=settings.api_key, metrics_token=settings.metrics_token, logs_token=settings.logs_token, **settings.options())


def build_async_client(settings: Settings) -> AsyncClient:
    if settings.fake:
        from watchtower15.testing import AsyncFakeClient

        return AsyncFakeClient()
    return AsyncClient(api_key=settings.api_key, metrics_token=settings.metrics_token, logs_token=settings.logs_token, **settings.options())


def build_aggregator(settings: Settings) -> Aggregator:
    """On its own `Client` with the metrics token alone; with `flush="per_request"` it starts no thread."""
    if settings.fake:
        from watchtower15.testing import FakeAggregator

        return FakeAggregator(allow_list=settings.allow_list, heartbeat=settings.heartbeat, enabled=settings.enabled, flush_interval=None)
    own = Client(metrics_token=settings.metrics_token, **settings.options())
    return Aggregator(own, allow_list=settings.allow_list, heartbeat=settings.heartbeat, enabled=settings.enabled, flush_interval=None if settings.flush == "per_request" else 10.0)
