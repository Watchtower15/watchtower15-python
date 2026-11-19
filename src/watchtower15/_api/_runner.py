"""The operations runners, what a client's areas call (Plan WT15-SDK-00014 D24, row 4.1). Row 3.3 holds the constructors the clients need; the bodies come with rows 3.4 and 4.1."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, TypeVar

from watchtower15._api._page import AsyncPage, SyncPage
from watchtower15._http._response import APIResponse
from watchtower15._http._sender import AsyncSender, Sender
from watchtower15._types import RequestOptions

T = TypeVar("T")


class SyncOperationsRunner:
    """Runs an operation for `Client`: the path and query, the body, the key, the policy, the decode."""

    def __init__(self, sender: Sender) -> None:
        self._sender = sender

    def call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None) -> APIResponse[T]:
        raise NotImplementedError

    def page(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, item: Callable[[Any], T], meta: Callable[[Any], Any] | None
    ) -> APIResponse[SyncPage[T]]:
        raise NotImplementedError

    def close(self) -> None:
        """Release the connections."""
        self._sender.close()


class AsyncOperationsRunner:
    """Runs an operation for `AsyncClient`."""

    def __init__(self, sender: AsyncSender) -> None:
        self._sender = sender

    def call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None) -> Awaitable[APIResponse[T]]:
        raise NotImplementedError

    def page(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, item: Callable[[Any], T], meta: Callable[[Any], Any] | None
    ) -> Awaitable[APIResponse[AsyncPage[T]]]:
        raise NotImplementedError

    async def aclose(self) -> None:
        """Release the connections."""
        await self._sender.aclose()
