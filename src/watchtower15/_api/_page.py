"""Pages (the seam, Plan WT15-SDK-00014 D13); bodies come with row 4.2."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Generator, Iterator
from typing import TYPE_CHECKING, Any, Generic, TypeVar

if TYPE_CHECKING:
    from watchtower15._http._response import APIResponse

T = TypeVar("T")


class SyncPage(Generic[T]):
    """One page of a paged operation; iterating it walks every item across pages."""

    data: list[T]
    next_cursor: str | None
    total: int | None
    meta: Any

    def has_next_page(self) -> bool:
        """Whether the answer named a next cursor."""
        raise NotImplementedError

    def get_next_page(self) -> SyncPage[T]:
        """The next page, fetched now with the same parameters plus `cursor`."""
        raise NotImplementedError

    def iter_pages(self) -> Iterator[SyncPage[T]]:
        """This page and every page after it."""
        raise NotImplementedError

    def __iter__(self) -> Iterator[T]:
        raise NotImplementedError


class AsyncPage(Generic[T]):
    """One page of a paged operation on `AsyncClient`."""

    data: list[T]
    next_cursor: str | None
    total: int | None
    meta: Any

    def has_next_page(self) -> bool:
        """Whether the answer named a next cursor."""
        raise NotImplementedError

    async def get_next_page(self) -> AsyncPage[T]:
        """The next page, fetched now with the same parameters plus `cursor`."""
        raise NotImplementedError

    def iter_pages(self) -> AsyncIterator[AsyncPage[T]]:
        """This page and every page after it."""
        raise NotImplementedError

    def __aiter__(self) -> AsyncIterator[T]:
        raise NotImplementedError


class AsyncPaginator(Generic[T]):
    """What a paged call on `AsyncClient` returns: `await` gives the first `AsyncPage`, `async for` walks every item."""

    def __init__(self, fetch: Callable[[], Awaitable[APIResponse[AsyncPage[T]]]]) -> None:
        raise NotImplementedError

    def __await__(self) -> Generator[Any, None, AsyncPage[T]]:
        raise NotImplementedError

    def __aiter__(self) -> AsyncIterator[T]:
        raise NotImplementedError
