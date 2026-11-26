"""Pages (Plan WT15-SDK-00014 D13): a paged operation returns a `SyncPage` whose iteration walks every item across pages; `AsyncClient` returns an `AsyncPaginator`,
whose `await` gives the first `AsyncPage` and whose `async for` walks every item. The next page is fetched only when the current one is used up, with the same parameters plus `cursor`."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Generator, Iterator
from typing import TYPE_CHECKING, Any, Generic, TypeVar

if TYPE_CHECKING:
    from watchtower15._http._response import APIResponse, ResponseInfo

T = TypeVar("T")
_LAST = "No next page expected; check `has_next_page()` before calling `get_next_page()`."


class SyncPage(Generic[T]):
    """One page of a paged operation; iterating it walks every item across pages."""

    def __init__(
        self,
        data: list[T],
        next_cursor: str | None,
        total: int | None,
        meta: Any,
        response: ResponseInfo,
        fetch: Callable[[str], APIResponse[SyncPage[T]]],
        pace: Callable[[ResponseInfo], None],
    ) -> None:
        self.data = data
        self.next_cursor = next_cursor
        self.total = total
        self.meta = meta
        self.response = response
        self._fetch = fetch
        self._pace = pace

    def has_next_page(self) -> bool:
        """Whether the answer named a next cursor."""
        return self.next_cursor is not None

    def get_next_page(self) -> SyncPage[T]:
        """The next page, fetched now with the same parameters plus `cursor`; the rate limit is paced first (D13)."""
        if self.next_cursor is None:
            raise RuntimeError(_LAST)
        self._pace(self.response)
        return self._fetch(self.next_cursor).parse()

    def iter_pages(self) -> Iterator[SyncPage[T]]:
        """This page and every page after it."""
        page = self
        while True:
            yield page
            if not page.has_next_page():
                return
            page = page.get_next_page()

    def __iter__(self) -> Iterator[T]:
        for page in self.iter_pages():
            yield from page.data

    def __len__(self) -> int:
        return len(self.data)


class AsyncPage(Generic[T]):
    """One page of a paged operation on `AsyncClient`."""

    def __init__(
        self,
        data: list[T],
        next_cursor: str | None,
        total: int | None,
        meta: Any,
        response: ResponseInfo,
        fetch: Callable[[str], Awaitable[APIResponse[AsyncPage[T]]]],
        pace: Callable[[ResponseInfo], Awaitable[None]],
    ) -> None:
        self.data = data
        self.next_cursor = next_cursor
        self.total = total
        self.meta = meta
        self.response = response
        self._fetch = fetch
        self._pace = pace

    def has_next_page(self) -> bool:
        """Whether the answer named a next cursor."""
        return self.next_cursor is not None

    async def get_next_page(self) -> AsyncPage[T]:
        """The next page, fetched now with the same parameters plus `cursor`; the rate limit is paced first (D13)."""
        if self.next_cursor is None:
            raise RuntimeError(_LAST)
        await self._pace(self.response)
        return (await self._fetch(self.next_cursor)).parse()

    async def iter_pages(self) -> AsyncIterator[AsyncPage[T]]:
        """This page and every page after it."""
        page = self
        while True:
            yield page
            if not page.has_next_page():
                return
            page = await page.get_next_page()

    async def __aiter__(self) -> AsyncIterator[T]:
        async for page in self.iter_pages():
            for item in page.data:
                yield item

    def __len__(self) -> int:
        return len(self.data)


class AsyncPaginator(Generic[T]):
    """What a paged call on `AsyncClient` returns: `await` gives the first `AsyncPage`, `async for` walks every item."""

    def __init__(self, fetch: Callable[[], Awaitable[APIResponse[AsyncPage[T]]]]) -> None:
        self._fetch = fetch

    async def _first(self) -> AsyncPage[T]:
        return (await self._fetch()).parse()

    def __await__(self) -> Generator[Any, None, AsyncPage[T]]:
        return self._first().__await__()

    async def __aiter__(self) -> AsyncIterator[T]:
        async for item in await self._first():
            yield item
