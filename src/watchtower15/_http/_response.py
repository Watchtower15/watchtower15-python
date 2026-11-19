"""What an answer carries besides its data (the seam, Plan WT15-SDK-00014 D14)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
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
