"""The settings, the lazy shared accessors and the process state of the Django integration (Plan WT15-SDK-00014 D20). Nothing here builds anything at import or in `ready()`: the clients and the
aggregator are made at first use, and `settings` is read then."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from watchtower15._client import AsyncClient, Client
from watchtower15._core import environment
from watchtower15.errors import ConfigurationError
from watchtower15.metrics import Aggregator

FLUSH_MODES = ("background", "per_request")


@dataclass(frozen=True, slots=True)
class Config:
    """`settings.WATCHTOWER15`, read once."""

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


_lock = threading.RLock()
_config: Config | None = None
_client: Client | None = None
_async_client: AsyncClient | None = None
_aggregator: Aggregator | None = None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() != "" else None


def config() -> Config:
    """The settings, with the credentials and URLs falling back to the environment; refuses a `flush` that is neither `background` nor `per_request`."""
    global _config
    with _lock:
        if _config is None:
            from django.conf import settings

            raw: Any = getattr(settings, "WATCHTOWER15", None) or {}
            if not isinstance(raw, Mapping):
                raise ConfigurationError("`settings.WATCHTOWER15` must be a dict.")
            values = cast("Mapping[str, Any]", raw)
            env = environment.read()
            metrics = cast("Mapping[str, Any]", values.get("metrics") or {})
            flush = values.get("flush", "background")
            if flush not in FLUSH_MODES:
                raise ConfigurationError("`settings.WATCHTOWER15['flush']` must be `background` or `per_request`.")
            allow = metrics.get("allow_list")
            _config = Config(
                api_key=_text(values.get("api_key")) or env.get("api_key"),
                metrics_token=_text(values.get("metrics_token")) or env.get("metrics_token"),
                logs_token=_text(values.get("logs_token")) or env.get("logs_token"),
                api_url=_text(values.get("api_url")) or env.get("api_url"),
                ingest_url=_text(values.get("ingest_url")) or env.get("ingest_url"),
                app_info=_text(values.get("app_info")),
                allow_list=cast("Mapping[str, str]", allow) if isinstance(allow, Mapping) else None,
                heartbeat=_text(metrics.get("heartbeat")),
                enabled=bool(metrics.get("enabled", True)),
                flush=cast("str", flush),
                fake=bool(values.get("fake", False)),
            )
        return _config


def _options(cfg: Config) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if cfg.api_url:
        out["api_url"] = cfg.api_url
    if cfg.ingest_url:
        out["ingest_url"] = cfg.ingest_url
    if cfg.app_info:
        out["app_info"] = cfg.app_info
    return out


def client() -> Client:
    """The shared sync `Client` built from `settings.WATCHTOWER15` (the environment fills what the settings leave out), at first use."""
    global _client
    with _lock:
        if _client is None:
            cfg = config()
            if cfg.fake:
                from watchtower15.testing import FakeClient

                _client = FakeClient()
                return _client
            _client = Client(api_key=cfg.api_key, metrics_token=cfg.metrics_token, logs_token=cfg.logs_token, **_options(cfg))
        return _client


def async_client() -> AsyncClient:
    """The shared `AsyncClient`, built at first use."""
    global _async_client
    with _lock:
        if _async_client is None:
            cfg = config()
            if cfg.fake:
                from watchtower15.testing import AsyncFakeClient

                _async_client = AsyncFakeClient()
                return _async_client
            _async_client = AsyncClient(api_key=cfg.api_key, metrics_token=cfg.metrics_token, logs_token=cfg.logs_token, **_options(cfg))
        return _async_client


def aggregator() -> Aggregator:
    """The shared `Aggregator`, on its own `Client` that holds the metrics token alone, so a bad API key never stops counting; with `flush="per_request"` it starts no thread."""
    global _aggregator
    with _lock:
        if _aggregator is None:
            cfg = config()
            if cfg.fake:
                from watchtower15.testing import FakeAggregator

                _aggregator = FakeAggregator(allow_list=cfg.allow_list, heartbeat=cfg.heartbeat, enabled=cfg.enabled, flush_interval=None)
                return _aggregator
            own = Client(metrics_token=cfg.metrics_token, **_options(cfg))
            _aggregator = Aggregator(own, allow_list=cfg.allow_list, heartbeat=cfg.heartbeat, enabled=cfg.enabled, flush_interval=None if cfg.flush == "per_request" else 10.0)
        return _aggregator


def built_aggregator() -> Aggregator | None:
    """The aggregator if one was built; the middleware never builds one just to flush it."""
    return _aggregator


def reset() -> None:
    """Forget the settings and every shared object (for tests and for settings changed at run time); the old aggregator is closed, nothing else is."""
    global _config, _client, _async_client, _aggregator
    with _lock:
        old = _aggregator
        _config = _client = _async_client = _aggregator = None
    if old is not None:
        old.close(timeout=2.0)
