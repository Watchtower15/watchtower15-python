"""Both WatchTower15 error shapes (problem+json and the house envelope) turned into the typed hierarchy, by SDK 02's table as the IR holds it (Plan WT15-SDK-00014 D10):
the rows come from `_generated/_error_map.py`, never a hand copy."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, cast
from urllib.parse import urlsplit

from watchtower15._generated._error_map import ERROR_MAP
from watchtower15._http._response import ResponseInfo
from watchtower15._http._transport import TransportResponse
from watchtower15.errors import (
    APIError,
    APIStatusError,
    AuthenticationError,
    DailyLimitError,
    InvalidRequestError,
    LimitReachedError,
    LogVolumeLimitError,
    NotFoundError,
    PayloadTooLargeError,
    PaymentRequiredError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    UnexpectedResponseError,
)

V1 = "v1"
INGEST = "ingest"

_CLASSES: dict[str, type[APIError]] = {
    "unexpected_response": UnexpectedResponseError,
    "invalid_request": InvalidRequestError,
    "authentication": AuthenticationError,
    "payment_required": PaymentRequiredError,
    "permission": PermissionDeniedError,
    "not_found": NotFoundError,
    "payload_too_large": PayloadTooLargeError,
    "limit_reached": LimitReachedError,
    "daily_limit": DailyLimitError,
    "rate_limit": RateLimitError,
    "log_volume_limit": LogVolumeLimitError,
    "service_unavailable": ServiceUnavailableError,
    "server": ServerError,
    "api": APIStatusError,
}


def _rows() -> dict[tuple[str, int | str, str | None], str]:
    rows = cast("list[dict[str, Any]]", ERROR_MAP["rows"])
    return {(r["api"], r["status"], r["code"]): r["kind"] for r in rows}


_TABLE = _rows()


def decode_object(body: bytes) -> dict[str, Any] | None:
    """The body as a JSON object, or `None` when it is empty, not JSON or not an object."""
    if not body:
        return None
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return cast("dict[str, Any]", value) if isinstance(value, dict) else None


def is_success(response: TransportResponse, api: str) -> bool:
    """Whether a 2xx answer has the success shape of its API: ingest's envelope with `status` `success`, /v1's object with `data`."""
    if not 200 <= response.status_code <= 299:
        return False
    body = decode_object(response.body)
    if body is None:
        return False
    return body.get("status") == "success" if api == INGEST else "data" in body


def code_of(body: Mapping[str, Any] | None) -> str | None:
    """The error code of a body: `code`, else `data.code`."""
    if body is None:
        return None
    code = body.get("code")
    if isinstance(code, str):
        return code
    data = body.get("data")
    if isinstance(data, dict):
        inner = cast("dict[str, Any]", data).get("code")
        if isinstance(inner, str):
            return inner
    return None


def retry_after(headers: Mapping[str, str], now: float) -> int | None:
    """Seconds from a `Retry-After` delta or HTTP date, or `None`."""
    value = headers.get("retry-after", "").strip()
    if value == "":
        return None
    if value.isascii() and value.isdigit():
        return int(value)
    try:
        at = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return max(0, int(at.timestamp() - now))


def _kind(api: str, status: int, code: str | None) -> str:
    for key in ((api, status, code), (api, status, None)):
        if key in _TABLE:
            return _TABLE[key]
    return _TABLE[(api, "other_5xx" if status >= 500 else "other_4xx", None)]


def _host(location: str) -> str | None:
    try:
        return urlsplit(location).hostname or None
    except ValueError:
        return None


def map_error(response: TransportResponse, api: str, operation: str, now: float, info: ResponseInfo | None = None) -> APIError:
    """The error an answer that is not a success is."""
    status = response.status_code
    headers = response.headers
    content_type = headers.get("content-type", "")
    cf_ray = headers.get("cf-ray", "")
    header_request_id = headers.get("x-request-id", "")
    wait = retry_after(headers, now)
    common: dict[str, Any] = {"status": status, "headers": headers, "operation": operation, "response": info}
    if 300 <= status <= 399:
        host = _host(headers.get("location", ""))
        return UnexpectedResponseError(f"WatchTower15 API: redirect not followed (HTTP {status}{', to ' + host if host else ''}).", cf_ray=cf_ray or None, content_type=content_type or None, **common)
    body = decode_object(response.body)
    is_problem = body is not None and ("application/problem+json" in content_type.lower() or (isinstance(body.get("code"), str) and isinstance(body.get("status"), int)))
    is_envelope = body is not None and body.get("status") == "failure"
    if body is None or not (is_problem or is_envelope):
        parts = f"HTTP {status}" + (f", {content_type.split(';')[0]}" if content_type else "") + (f", CF-Ray {cf_ray}" if cf_ray else "")
        return UnexpectedResponseError(
            f"WatchTower15 API: an edge or proxy answered, not WatchTower15 ({parts}).",
            cf_ray=cf_ray or None,
            content_type=content_type or None,
            request_id=header_request_id or None,
            retry_after=wait,
            **common,
        )
    code = code_of(body)
    detail = body.get("detail") if isinstance(body.get("detail"), str) else (body.get("message") if isinstance(body.get("message"), str) else None)
    request_id = body.get("request_id") if isinstance(body.get("request_id"), str) and body.get("request_id") else (header_request_id or None)
    if info is not None and info.request_id is None and request_id:
        info = replace(info, request_id=request_id)  # the problem's own `request_id` is the answer's when no header carried one
        common["response"] = info
    parts_list = [f"HTTP {status}"] + ([code] if code else []) + ([f"request {request_id}"] if request_id else [])
    message = f"WatchTower15 API: {detail or 'the request failed'} ({', '.join(parts_list)})"
    cls = _CLASSES[_kind(api, status, code)]
    return cls(message, code=code, detail=detail, request_id=request_id, problem=body, retry_after=wait, **common)


def now_utc(now: float) -> datetime:
    """`now` as a timezone-aware UTC `datetime`."""
    return datetime.fromtimestamp(now, UTC)
