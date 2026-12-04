"""G2 and G3 (Plan WT15-SDK-00014 §9): iterating three pages, sync and async; `get_next_page()` on the last; pacing on the fake clock."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from conftest import API_KEY, FakeClock

from watchtower15 import AsyncClient, Client, RateLimitError
from watchtower15._api._page import AsyncPage, SyncPage

ITEM = {"active": True, "created_at": 1_798_761_600_000, "name": "n", "signing_secret_rotated_at": None, "signing_secret_set": False, "type": "slack", "uuid": "u"}


def pages(*cursors: str | None, headers: dict[str, str] | None = None) -> tuple[Callable[[httpx2.Request], httpx2.Response], list[httpx2.Request]]:
    """An answer per request, by the order of the cursors: page `i` holds one item named `i` and names `cursors[i]` next."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        index = len(seen) - 1
        return httpx2.Response(200, json={"data": [{**ITEM, "name": f"item-{index}"}], "next_cursor": cursors[index], "total": 3}, headers=headers)

    return handler, seen


def page_form(last_page: int) -> tuple[Callable[[httpx2.Request], httpx2.Response], list[httpx2.Request]]:
    """A page list (Plan WT15-API-00031 D8): one item per page, `current_page` taken from the `page` asked for (1 when none), `last_page` as given, no `next_cursor`."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        number = int(request.url.params.get("page", "1"))
        data = [{**ITEM, "name": f"item-{number}"}] if number <= last_page else []
        return httpx2.Response(200, json={"data": data, "current_page": number, "per_page": 1, "last_page": last_page, "total": last_page})

    return handler, seen


def client(handler: Callable[[httpx2.Request], httpx2.Response], clock: FakeClock) -> Client:
    return Client(api_key=API_KEY, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock)


def aclient(handler: Callable[[httpx2.Request], httpx2.Response], clock: FakeClock) -> AsyncClient:
    return AsyncClient(api_key=API_KEY, async_http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)), _clock=clock)


def test_g2_iterating_walks_every_item_with_the_cursor_and_the_same_parameters(clock: FakeClock) -> None:
    handler, seen = pages("c1", "c2", None)
    names = [m.name for m in client(handler, clock).alarm_channels.list(limit=1)]
    assert names == ["item-0", "item-1", "item-2"]
    assert [r.url.query for r in seen] == [b"limit=1", b"cursor=c1&limit=1", b"cursor=c2&limit=1"]


def test_g2_pages_are_lazy_and_carry_data_next_cursor_total_and_the_response(clock: FakeClock) -> None:
    handler, seen = pages("c1", "c2", None)
    page = client(handler, clock).alarm_channels.list()
    assert isinstance(page, SyncPage) and len(seen) == 1 and len(page) == 1
    assert page.next_cursor == "c1" and page.total == 3 and page.has_next_page() and page.response.status_code == 200
    taken = next(iter(page))
    assert taken.name == "item-0" and len(seen) == 1  # the first page's first item: no second fetch yet
    last = list(page.iter_pages())[-1]
    assert len(seen) == 3 and not last.has_next_page() and last.next_cursor is None
    with pytest.raises(RuntimeError, match="No next page expected"):
        last.get_next_page()


def test_g2_async_walks_every_item_and_awaits_to_the_first_page(clock: FakeClock) -> None:
    async def main() -> None:
        handler, seen = pages("c1", "c2", None)
        c = aclient(handler, clock)
        assert [m.name async for m in c.alarm_channels.list(limit=1)] == ["item-0", "item-1", "item-2"]
        assert [r.url.query for r in seen] == [b"limit=1", b"cursor=c1&limit=1", b"cursor=c2&limit=1"]
        handler2, seen2 = pages("c1", None, None)
        first = await aclient(handler2, clock).alarm_channels.list()
        assert isinstance(first, AsyncPage) and first.has_next_page() and len(seen2) == 1 and first.total == 3
        second = await first.get_next_page()
        assert not second.has_next_page() and len(seen2) == 2
        with pytest.raises(RuntimeError, match="No next page expected"):
            await second.get_next_page()
        collected: list[Any] = [page async for page in first.iter_pages()]
        assert len(collected) == 2

    asyncio.run(main())


def reset_in(seconds: int, clock: FakeClock) -> dict[str, str]:
    return {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(clock.now()) + seconds)}


def test_g3_pacing_waits_for_a_reset_within_the_cap_and_raises_without_sending_past_it(clock: FakeClock) -> None:
    handler, seen = pages("c1", None, headers=reset_in(30, clock))
    items = list(client(handler, clock).alarm_channels.list())
    assert len(items) == 2 and clock.sleeps == [30.0]
    handler, seen = pages("c1", None, headers=reset_in(90, clock))
    page = client(handler, clock).alarm_channels.list()
    with pytest.raises(RateLimitError) as caught:
        page.get_next_page()
    assert len(seen) == 1 and caught.value.retry_after == 90 and caught.value.code == "rate_limited" and caught.value.status == 429
    assert "next page was not requested" in str(caught.value) and clock.sleeps == [30.0]
    handler, seen = pages("c1", None, headers=reset_in(90, clock))
    page = client(handler, clock).alarm_channels.list(request_options={"max_retry_wait": 120})
    page.get_next_page()
    assert len(seen) == 2 and clock.sleeps[-1] == 90.0


def test_g3_remaining_above_zero_or_a_past_reset_waits_for_nothing(clock: FakeClock) -> None:
    handler, _ = pages("c1", None, headers={"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "5", "X-RateLimit-Reset": str(int(clock.now()) + 30)})
    assert len(list(client(handler, clock).alarm_channels.list())) == 2 and clock.sleeps == []
    handler, _ = pages("c1", None, headers=reset_in(-5, clock))
    assert len(list(client(handler, clock).alarm_channels.list())) == 2 and clock.sleeps == []


def test_g3_async_pacing_waits_on_the_fake_clock(clock: FakeClock) -> None:
    async def main() -> None:
        handler, seen = pages("c1", None, headers=reset_in(30, clock))
        assert [m.name async for m in aclient(handler, clock).alarm_channels.list()] == ["item-0", "item-1"]
        assert clock.sleeps == [30.0]
        handler, seen = pages("c1", None, headers=reset_in(90, clock))
        first = await aclient(handler, clock).alarm_channels.list()
        with pytest.raises(RateLimitError):
            await first.get_next_page()
        assert len(seen) == 1

    asyncio.run(main())


def test_g2_a_page_list_is_walked_by_page_to_last_page_with_the_same_parameters(clock: FakeClock) -> None:
    handler, seen = page_form(3)
    page = client(handler, clock).alarm_channels.list(per_page=1)
    assert (page.current_page, page.per_page, page.last_page, page.next_cursor, page.total) == (1, 1, 3, None, 3) and page.has_next_page()
    assert [m.name for m in page] == ["item-1", "item-2", "item-3"]
    assert [r.url.query for r in seen] == [b"per_page=1", b"page=2&per_page=1", b"page=3&per_page=1"]
    last = list(page.iter_pages())[-1]
    assert not last.has_next_page() and last.current_page == 3
    with pytest.raises(RuntimeError, match="No next page expected"):
        last.get_next_page()


def test_g2_an_empty_page_list_is_one_call_and_async_follows_page(clock: FakeClock) -> None:
    handler, seen = page_form(0)
    assert list(client(handler, clock).alarm_channels.list()) == [] and len(seen) == 1

    async def main() -> None:
        handler2, seen2 = page_form(2)
        c = aclient(handler2, clock)
        assert [m.name async for m in c.alarm_channels.list(per_page=1)] == ["item-1", "item-2"]
        assert [r.url.query for r in seen2] == [b"per_page=1", b"page=2&per_page=1"]

    asyncio.run(main())
