"""`WatchTower15Middleware` (Plan WT15-SDK-00014 D20): sync and async capable; in `per_request` mode (serverless) it flushes the aggregator and drains the log handlers after each response, in
`background` mode it does nothing. On the async path that flush blocks, so it runs in a worker thread and is awaited before the response is handed back: the event loop serves its other
requests meanwhile, and a Lambda invocation still ends after the flush."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from asgiref.sync import iscoroutinefunction, markcoroutinefunction

from watchtower15.errors import ConfigurationError
from watchtower15.integrations.django import _shared
from watchtower15.integrations.logging import drain_all


def flush_now() -> None:
    """The per-request flush: the aggregator's final flush (if one was built) and every log handler's drain; it never raises."""
    try:
        if _shared.config().flush != "per_request":
            return
        aggregator = _shared.built_aggregator()
        if aggregator is not None:
            aggregator.flush(final=True)
        drain_all()
    except ConfigurationError:
        return
    except Exception:  # noqa: BLE001 -- nothing reaches the application
        return


class WatchTower15Middleware:
    """Flushes after each response in `per_request` mode."""

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Callable[[Any], Any]) -> None:
        self.get_response = get_response
        if iscoroutinefunction(get_response):  # pyright: ignore[reportDeprecated] -- asgiref's one is Django's documented test, correct on 3.11 where inspect's lacks the marker
            markcoroutinefunction(self)

    def __call__(self, request: Any) -> Any:
        if iscoroutinefunction(self.get_response):  # pyright: ignore[reportDeprecated] -- as above
            return self.__acall__(request)
        response = self.get_response(request)
        flush_now()
        return response

    async def __acall__(self, request: Any) -> Any:
        awaitable: Awaitable[Any] = self.get_response(request)
        response = await awaitable
        await asyncio.to_thread(flush_now)
        return response
