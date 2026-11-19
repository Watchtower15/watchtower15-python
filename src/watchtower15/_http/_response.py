"""What an answer carries besides its data (the seam, Plan WT15-SDK-00014 D14)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class RateLimit:
    """The `X-RateLimit-*` headers of an answer; `reset_at` is timezone-aware UTC."""

    limit: int
    remaining: int
    reset_at: datetime | None


@dataclass(frozen=True, slots=True)
class ResponseInfo:
    """An answer's metadata, the same on a success, on a raised `APIError` and on an ingest result."""

    status_code: int
    headers: Mapping[str, str]
    request_id: str | None
    operation: str | None
    replayed: bool
    rate_limit: RateLimit | None


@dataclass(frozen=True, slots=True)
class APIResponse(ResponseInfo, Generic[T]):
    """A `ResponseInfo` with `parse()`, the decoded answer."""

    _parse: Callable[[], T]

    def parse(self) -> T:
        """The decoded answer (a paged call's `SyncPage`, or `AsyncPage` on `AsyncClient`)."""
        return self._parse()


def _numeric(value: str | None) -> bool:
    if value is None or value.strip() == "":
        return False
    try:
        float(value)
    except ValueError:
        return False
    return True


def response_info(status_code: int, headers: Mapping[str, str], operation: str | None) -> ResponseInfo:
    """The `ResponseInfo` of an answer whose header names are lower-cased: `X-Request-Id`, `Idempotent-Replayed` and the `X-RateLimit-*` trio."""
    request_id = headers.get("x-request-id", "")
    limit = headers.get("x-ratelimit-limit")
    rate_limit: RateLimit | None = None
    if _numeric(limit):
        remaining = headers.get("x-ratelimit-remaining")
        reset = headers.get("x-ratelimit-reset")
        rate_limit = RateLimit(
            int(float(limit or "0")),
            int(float(remaining)) if remaining is not None and _numeric(remaining) else 0,
            datetime.fromtimestamp(int(float(reset)), UTC) if reset is not None and _numeric(reset) else None,
        )
    return ResponseInfo(status_code, dict(headers), request_id or None, operation, headers.get("idempotent-replayed", "").lower() == "true", rate_limit)
