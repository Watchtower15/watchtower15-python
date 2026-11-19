"""The bases of the generated areas and the runner protocols they call (the seam, Plan WT15-SDK-00014 D24); bodies come with row 4.1."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol, TypeVar, overload

from watchtower15._api._page import AsyncPage, AsyncPaginator, SyncPage
from watchtower15._http._response import APIResponse
from watchtower15._types import RequestOptions

T = TypeVar("T")


class OperationRunner(Protocol):
    """What the sync areas call (implemented by `_api/_runner.py`, never by the client's class)."""

    def call(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None
    ) -> APIResponse[T]: ...

    def page(
        self,
        operation: str,
        path_ids: Sequence[str],
        params: Mapping[str, object],
        options: RequestOptions | None,
        item: Callable[[Any], T],
        meta: Callable[[Any], Any] | None,
    ) -> APIResponse[SyncPage[T]]: ...


class AsyncOperationRunner(Protocol):
    """What the async areas call."""

    def call(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None
    ) -> Awaitable[APIResponse[T]]: ...

    def page(
        self,
        operation: str,
        path_ids: Sequence[str],
        params: Mapping[str, object],
        options: RequestOptions | None,
        item: Callable[[Any], T],
        meta: Callable[[Any], Any] | None,
    ) -> Awaitable[APIResponse[AsyncPage[T]]]: ...


class SyncAPIResource:
    """The base of every generated sync area."""

    _runner: OperationRunner

    def __init__(self, runner: OperationRunner) -> None:
        self._runner = runner

    @overload
    def _call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: None) -> None: ...

    @overload
    def _call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T]) -> T: ...

    def _call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None) -> T | None:
        raise NotImplementedError

    @overload
    def _call_raw(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: None) -> APIResponse[None]: ...

    @overload
    def _call_raw(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T]
    ) -> APIResponse[T]: ...

    def _call_raw(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None
    ) -> APIResponse[T] | APIResponse[None]:
        raise NotImplementedError

    def _page(
        self,
        operation: str,
        path_ids: Sequence[str],
        params: Mapping[str, object],
        options: RequestOptions | None,
        item: Callable[[Any], T],
        meta: Callable[[Any], Any] | None,
    ) -> SyncPage[T]:
        raise NotImplementedError

    def _page_raw(
        self,
        operation: str,
        path_ids: Sequence[str],
        params: Mapping[str, object],
        options: RequestOptions | None,
        item: Callable[[Any], T],
        meta: Callable[[Any], Any] | None,
    ) -> APIResponse[SyncPage[T]]:
        raise NotImplementedError


class AsyncAPIResource:
    """The base of every generated async area."""

    _runner: AsyncOperationRunner

    def __init__(self, runner: AsyncOperationRunner) -> None:
        self._runner = runner

    @overload
    async def _call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: None) -> None: ...

    @overload
    async def _call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T]) -> T: ...

    async def _call(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None
    ) -> T | None:
        raise NotImplementedError

    @overload
    async def _call_raw(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: None
    ) -> APIResponse[None]: ...

    @overload
    async def _call_raw(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T]
    ) -> APIResponse[T]: ...

    async def _call_raw(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None
    ) -> APIResponse[T] | APIResponse[None]:
        raise NotImplementedError

    def _page(
        self,
        operation: str,
        path_ids: Sequence[str],
        params: Mapping[str, object],
        options: RequestOptions | None,
        item: Callable[[Any], T],
        meta: Callable[[Any], Any] | None,
    ) -> AsyncPaginator[T]:
        raise NotImplementedError

    async def _page_raw(
        self,
        operation: str,
        path_ids: Sequence[str],
        params: Mapping[str, object],
        options: RequestOptions | None,
        item: Callable[[Any], T],
        meta: Callable[[Any], Any] | None,
    ) -> APIResponse[AsyncPage[T]]:
        raise NotImplementedError
