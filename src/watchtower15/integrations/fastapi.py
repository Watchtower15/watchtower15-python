"""The FastAPI integration (Plan WT15-SDK-00014 D21): `wt15 = WatchTower15(...)`, `FastAPI(lifespan=wt15.lifespan)` or `wt15.lifespan_around(app_lifespan)`, `Depends(wt15.client)` for the
shared `AsyncClient`, `wt15.aggregator` on its own sync `Client` holding the metrics token alone, and an ASGI middleware for `per_request` mode (Mangum on Lambda)."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Mapping, MutableMapping
from types import TracebackType
from typing import Any, Protocol

import fastapi

from watchtower15._client import AsyncClient
from watchtower15._core import user_agent
from watchtower15.integrations import _common
from watchtower15.integrations.logging import DRAIN_TIMEOUT_S, drain_all
from watchtower15.metrics import Aggregator

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]


class _App(Protocol):
    async def __call__(self, scope: Scope, receive: Callable[[], Any], send: Callable[[Message], Any]) -> None: ...


class WatchTower15:
    """One configuration shared by an application: the `AsyncClient`, the aggregator and the lifespan that closes them."""

    def __init__(
        self,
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
    ) -> None:
        self.settings = _common.resolve(
            api_key=api_key,
            metrics_token=metrics_token,
            logs_token=logs_token,
            api_url=api_url,
            ingest_url=ingest_url,
            app_info=app_info,
            allow_list=allow_list,
            heartbeat=heartbeat,
            enabled=enabled,
            flush=flush,
            fake=fake,
        )
        self._lock = threading.RLock()
        self._client: AsyncClient | None = None
        self._aggregator: Aggregator | None = None
        user_agent.set_framework("fastapi", fastapi.__version__)

    def client(self) -> AsyncClient:
        """The shared `AsyncClient`, built at first use: `Depends(wt15.client)`."""
        with self._lock:
            if self._client is None:
                self._client = _common.build_async_client(self.settings)
            return self._client

    @property
    def aggregator(self) -> Aggregator:
        """The aggregator, on its own sync `Client` that holds the metrics token alone (an `AsyncClient` is refused by it), built at first use."""
        with self._lock:
            if self._aggregator is None:
                self._aggregator = _common.build_aggregator(self.settings)
            return self._aggregator

    def lifespan(self, app: Any) -> _Lifespan:
        """`FastAPI(lifespan=wt15.lifespan)`: nothing at startup; at shutdown the aggregator and the log handlers are closed within 10 s off the event loop and the `AsyncClient` is closed."""
        return _Lifespan(self, None, app)

    def lifespan_around(self, app_lifespan: Callable[[Any], Any]) -> Callable[[Any], _Lifespan]:
        """Wrap the application's own lifespan: ours is entered first and left last."""
        return lambda app: _Lifespan(self, app_lifespan, app)

    def flush_now(self) -> None:
        """The per-request flush: the aggregator's final flush (if one was built) and every handler's drain; never raises."""
        try:
            if self.settings.flush != "per_request":
                return
            if self._aggregator is not None:
                self._aggregator.flush(final=True)
            drain_all()
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return

    async def aclose(self) -> None:
        """Close the shared `AsyncClient` if one was built."""
        client = self._client
        if client is not None:
            await client.aclose()

    def shutdown(self) -> None:
        """Close what was built: the aggregator and the handlers within 10 s (a blocking call: off the event loop)."""
        try:
            if self._aggregator is not None:
                self._aggregator.close(timeout=DRAIN_TIMEOUT_S)
            drain_all(DRAIN_TIMEOUT_S)
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return


class _Lifespan:
    """The lifespan's async context manager."""

    def __init__(self, wt15: WatchTower15, inner: Callable[[Any], Any] | None, app: Any) -> None:
        self._wt15 = wt15
        self._inner = inner(app) if inner is not None else None

    async def __aenter__(self) -> Any:
        return await self._inner.__aenter__() if self._inner is not None else None

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        try:
            if self._inner is not None:
                await self._inner.__aexit__(exc_type, exc, tb)
        finally:
            await asyncio.to_thread(self._wt15.shutdown)
            await self._wt15.aclose()


class WatchTower15Middleware:
    """An ASGI middleware for `per_request` mode: after the application's call it flushes in a worker thread and waits for it, so a Lambda invocation (Mangum) ends after the flush and the event
    loop serves its other requests meanwhile: `app.add_middleware(WatchTower15Middleware, wt15=wt15)`."""

    def __init__(self, app: _App, wt15: WatchTower15) -> None:
        self.app = app
        self.wt15 = wt15

    async def __call__(self, scope: Scope, receive: Callable[[], Any], send: Callable[[Message], Any]) -> None:
        try:
            await self.app(scope, receive, send)
        finally:
            if scope.get("type") == "http" and self.wt15.settings.flush == "per_request":
                await asyncio.to_thread(self.wt15.flush_now)
