"""The operations runners, what a client's areas call (Plan WT15-SDK-00014 D9, D12, D13, D14, D24): the path and query, the body, the key, the policy, the decode, the pages."""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar
from urllib.parse import quote

from watchtower15._api import _decode, _query
from watchtower15._api._page import AsyncPage, SyncPage
from watchtower15._clock import Clock
from watchtower15._generated._operations import OPERATIONS
from watchtower15._http import _mapper
from watchtower15._http._policy import MAX_RETRY_WAIT_S, RetryPolicy
from watchtower15._http._response import APIResponse, ResponseInfo
from watchtower15._http._sender import Answer, AsyncSender, Sender
from watchtower15._types import NotGiven, RequestOptions
from watchtower15.errors import ConfigurationError, RateLimitError, UnexpectedResponseError

T = TypeVar("T")
_OPTION_KEYS = ("timeout", "connect_timeout", "max_retries", "max_retry_wait", "idempotency_key")
_KEY = re.compile(r"[\x21-\x7e]{1,255}")


@dataclass(frozen=True, slots=True)
class Prepared:
    """One operation call, ready for the sender."""

    operation: str
    method: str
    url: str
    policy: RetryPolicy
    body: bytes | None
    headers: Mapping[str, str]
    options: RequestOptions
    no_content_is_success: bool
    shape: str


def check_options(options: RequestOptions | None, *, write: bool, operation: str) -> RequestOptions:
    """Per-call options: only the five keys; a caller's `idempotency_key` only on a write, 1 to 255 visible ASCII characters (RET-12). The bounds are held when the call begins."""
    given: Mapping[str, Any] = options if options is not None else {}
    for key in given:
        if key not in _OPTION_KEYS:
            raise ConfigurationError(f"`request_options` has no option `{key}`; the names are {', '.join(_OPTION_KEYS)}.")
    if "idempotency_key" in given:
        key = given["idempotency_key"]
        if not write:
            raise ConfigurationError(f"`idempotency_key` is for a write; {operation} is a read.")
        if not isinstance(key, str) or _KEY.fullmatch(key) is None:
            raise ConfigurationError("`idempotency_key` must be 1 to 255 visible ASCII characters.")
    return options if options is not None else {}


def prepare(api_url: str, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None) -> Prepared:
    """Build the call of an operation of the table: the path with its ids percent-encoded, the query, the JSON body, the `Idempotency-Key` of every write and the retry policy."""
    row = OPERATIONS.get(operation)
    if row is None:
        raise ConfigurationError(f"The operation {operation} is not in the operation table.")
    write = row["method"] != "GET"
    resolved = check_options(options, write=write, operation=operation)
    path = row["path"]
    for name, value in zip(row["path_params"], path_ids, strict=True):
        if value == "":
            raise ConfigurationError(f"The path argument `{name}` of {operation} must not be empty.")
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    given = {k: v for k, v in params.items() if not isinstance(v, NotGiven)}
    has_body = bool(row["body_params"])
    body_params = {k: given.pop(k) for k in row["body_params"] if k in given}
    headers: dict[str, str] = {}
    if write:
        headers["Idempotency-Key"] = resolved.get("idempotency_key") or str(uuid.uuid4())
    body: bytes | None = None
    if has_body:
        body = json.dumps(_decode.encode(body_params), separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    query = _query.build(given)
    url = api_url + path + ("?" + query if query else "")
    policy: RetryPolicy = row["retry_policy"] if write else "read"
    if write and policy == "read":
        policy = "connect_only"
    return Prepared(operation, row["method"], url, policy, body, headers, resolved, row["status"] == 204 and row["shape"] == "empty", row["shape"])


_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


def _refuse_path(path: str) -> None:
    lowered = path.lower()
    if not path.startswith("/") or "://" in path or ".." in path or "?" in path or "#" in path or "%2e" in lowered or "%2f" in lowered or any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise ConfigurationError(f"The path `{path!r}` must start with `/`, be relative to /v1 and hold no `://`, `..`, `?`, `#`, `%2e`, `%2f` or control character.")


def prepare_request(api_url: str, method: str, path: str, params: Mapping[str, object] | None, options: RequestOptions | None) -> Prepared:
    """`request()` (D15): the path relative to /v1 with each `{name}` filled from `params`, the rest of a GET's or a DELETE's `params` in the query and of any other method's in the JSON body.
    Its keys and policies are set by its method, as it has no operation row: GET under Read; POST, PUT and DELETE keyed under IdempotentWrite; PATCH unkeyed under ConnectOnly."""
    verb = method.upper()
    if verb not in _METHODS:
        raise ConfigurationError(f"`request()` takes one of {', '.join(_METHODS)}, not `{method}`.")
    _refuse_path(path)
    remaining = {k: v for k, v in (params or {}).items() if not isinstance(v, NotGiven)}
    for name in _PLACEHOLDER.findall(path):
        value = remaining.pop(name, None)
        if isinstance(value, bool) or not isinstance(value, (str, int)) or value == "":
            raise ConfigurationError(f"The placeholder `{{{name}}}` of the path needs a value in `params`: a non-empty string or an integer.")
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    write = verb != "GET"
    keyed = verb in ("POST", "PUT", "DELETE")
    given: Mapping[str, Any] = options if options is not None else {}
    if "idempotency_key" in given and not keyed:
        raise ConfigurationError(f"`idempotency_key` is for a POST, a PUT or a DELETE; `request()` sends no key with a {verb}.")
    resolved = check_options(options, write=keyed, operation=f"{verb} {path}")
    headers: dict[str, str] = {}
    if keyed:
        headers["Idempotency-Key"] = resolved.get("idempotency_key") or str(uuid.uuid4())
    body: bytes | None = None
    query = ""
    if verb in ("GET", "DELETE"):
        query = _query.build(remaining)
    elif remaining:
        body = json.dumps(_decode.encode(remaining), separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    policy: RetryPolicy = "read" if not write else ("idempotent_write" if keyed else "connect_only")
    return Prepared(f"{verb} {path}", verb, api_url + path + ("?" + query if query else ""), policy, body, headers, resolved, True, "request")


def _response(answer: Answer, parse: Callable[[], T]) -> APIResponse[T]:
    info = answer.info
    return APIResponse(info.status_code, info.headers, info.request_id, info.operation, info.replayed, info.rate_limit, parse)


def _unreadable(operation: str, info: ResponseInfo) -> UnexpectedResponseError:
    return UnexpectedResponseError(
        f"WatchTower15 API: the answer of {operation} could not be read as its documented shape.",
        status=info.status_code,
        headers=info.headers,
        operation=operation,
        request_id=info.request_id,
        response=info,
    )


def _decode_data(prepared: Prepared, answer: Answer, decoder: Callable[[Any], T] | None) -> T | None:
    if decoder is None:
        return None
    try:
        return decoder(answer.data["data"])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise _unreadable(prepared.operation, answer.info) from None


def _page_parts(prepared: Prepared, answer: Answer, item: Callable[[Any], T], meta: Callable[[Any], Any] | None) -> tuple[list[T], str | None, int | None, int | None, int | None, int | None, Any]:
    body = answer.data
    try:
        items = _decode.list_of(item)(body["data"])
        raw_meta = body.get("meta")
        decoded_meta = meta(raw_meta) if meta is not None and raw_meta is not None else raw_meta
    except (KeyError, TypeError, ValueError, AttributeError):
        raise _unreadable(prepared.operation, answer.info) from None
    # Plan WT15-API-00031 D8: a page list answers `current_page`, `per_page`, `last_page` (the next page is asked for by `page`); a time list answers `next_cursor`
    # (sent back as `cursor`). Whichever the answer carries is followed.
    cursor = body.get("next_cursor")
    return (
        items,
        cursor if isinstance(cursor, str) and cursor != "" else None,
        _integer(body.get("current_page")),
        _integer(body.get("per_page")),
        _integer(body.get("last_page")),
        _integer(body.get("total")),
        decoded_meta,
    )


def _integer(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _next_params(following: str | int) -> dict[str, object]:
    """The parameter that asks for the next page: `page` (a number) on a page list, `cursor` (a string) on a time list."""
    return {"page": following} if isinstance(following, int) else {"cursor": following}


def _pacing_wait(info: ResponseInfo, options: RequestOptions, now: float, operation: str) -> float:
    """D13: when the last answer left no request, the seconds to the reset if it is within `max_retry_wait`; 0 when there is nothing to wait for; else raise without sending."""
    limit = info.rate_limit
    if limit is None or limit.remaining > 0 or limit.reset_at is None:
        return 0.0
    wait = limit.reset_at.timestamp() - now
    if wait <= 0:
        return 0.0
    cap = float(options.get("max_retry_wait", MAX_RETRY_WAIT_S))
    if wait <= cap:
        return wait
    raise RateLimitError(
        f"The rate limit is spent for another {int(wait)} seconds, longer than the {int(cap)} the call waits; the next page was not requested.",
        status=429,
        code="rate_limited",
        request_id=info.request_id,
        headers=info.headers,
        operation=operation,
        retry_after=math.ceil(wait),
        response=info,
    )


class SyncOperationsRunner:
    """Runs an operation for `Client`."""

    def __init__(self, sender: Sender, api_url: str) -> None:
        self._sender = sender
        self._api_url = api_url

    @property
    def clock(self) -> Clock:
        """The client's clock: every wait and every time the SDK reads."""
        return self._sender.core.clock

    def request(self, method: str, path: str, params: Mapping[str, object] | None, options: RequestOptions | None) -> APIResponse[dict[str, Any]]:
        """`client.request()`: the decoded envelope of an operation newer than the installed SDK."""
        answer = self._execute(prepare_request(self._api_url, method, path, params, options))
        return _response(answer, lambda: answer.data)

    def _execute(self, prepared: Prepared) -> Answer:
        return self._sender.execute(
            _mapper.V1, "api_key", prepared.operation, prepared.method, prepared.url, prepared.policy, prepared.body, prepared.headers, prepared.options, prepared.no_content_is_success
        )

    def call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None) -> APIResponse[T]:
        prepared = prepare(self._api_url, operation, path_ids, params, options)
        answer = self._execute(prepared)
        return _response(answer, lambda: _decode_data(prepared, answer, decoder))  # type: ignore[return-value]  # a None decoder answers None, typed T by the overloads

    def page(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, item: Callable[[Any], T], meta: Callable[[Any], Any] | None
    ) -> APIResponse[SyncPage[T]]:
        prepared = prepare(self._api_url, operation, path_ids, params, options)
        answer = self._execute(prepared)
        items, cursor, current_page, per_page, last_page, total, decoded_meta = _page_parts(prepared, answer, item, meta)

        def fetch(following: str | int) -> APIResponse[SyncPage[T]]:
            return self.page(operation, path_ids, {**params, **_next_params(following)}, options, item, meta)

        def pace(info: ResponseInfo) -> None:
            wait = _pacing_wait(info, prepared.options, self._sender.core.clock.now(), operation)
            if wait > 0:
                self._sender.core.clock.sleep(wait)

        return _response(answer, lambda: SyncPage(items, cursor, current_page, per_page, last_page, total, decoded_meta, answer.info, fetch, pace))

    def close(self) -> None:
        """Release the connections."""
        self._sender.close()


class AsyncOperationsRunner:
    """Runs an operation for `AsyncClient`."""

    def __init__(self, sender: AsyncSender, api_url: str) -> None:
        self._sender = sender
        self._api_url = api_url

    @property
    def clock(self) -> Clock:
        """The client's clock: every wait and every time the SDK reads."""
        return self._sender.core.clock

    async def request(self, method: str, path: str, params: Mapping[str, object] | None, options: RequestOptions | None) -> APIResponse[dict[str, Any]]:
        """`client.request()` for `AsyncClient`."""
        answer = await self._execute(prepare_request(self._api_url, method, path, params, options))
        return _response(answer, lambda: answer.data)

    async def _execute(self, prepared: Prepared) -> Answer:
        return await self._sender.execute(
            _mapper.V1, "api_key", prepared.operation, prepared.method, prepared.url, prepared.policy, prepared.body, prepared.headers, prepared.options, prepared.no_content_is_success
        )

    async def call(self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, decoder: Callable[[Any], T] | None) -> APIResponse[T]:
        prepared = prepare(self._api_url, operation, path_ids, params, options)
        answer = await self._execute(prepared)
        return _response(answer, lambda: _decode_data(prepared, answer, decoder))  # type: ignore[return-value]  # a None decoder answers None, typed T by the overloads

    async def page(
        self, operation: str, path_ids: Sequence[str], params: Mapping[str, object], options: RequestOptions | None, item: Callable[[Any], T], meta: Callable[[Any], Any] | None
    ) -> APIResponse[AsyncPage[T]]:
        prepared = prepare(self._api_url, operation, path_ids, params, options)
        answer = await self._execute(prepared)
        items, cursor, current_page, per_page, last_page, total, decoded_meta = _page_parts(prepared, answer, item, meta)

        def fetch(following: str | int) -> Awaitable[APIResponse[AsyncPage[T]]]:
            return self.page(operation, path_ids, {**params, **_next_params(following)}, options, item, meta)

        async def pace(info: ResponseInfo) -> None:
            wait = _pacing_wait(info, prepared.options, self._sender.core.clock.now(), operation)
            if wait > 0:
                await self._sender.core.clock.async_sleep(wait)

        return _response(answer, lambda: AsyncPage(items, cursor, current_page, per_page, last_page, total, decoded_meta, answer.info, fetch, pace))

    async def aclose(self) -> None:
        """Release the connections."""
        await self._sender.aclose()
