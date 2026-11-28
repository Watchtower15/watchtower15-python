"""Which failures are tried again, and how long to wait (Plan WT15-SDK-00014 D11), by the operation's `retry_policy` and the house constants of `_generated/_house.py`."""

from __future__ import annotations

import random
from typing import Any, Literal, TypeAlias, cast

from watchtower15._generated._house import HOUSE
from watchtower15.errors import APIConnectionError

RetryPolicy: TypeAlias = Literal["connect_only", "idempotent_write", "read"]
_RETRY = cast("dict[str, Any]", HOUSE["retry"])
_CLIENT = cast("dict[str, Any]", HOUSE["client"])

BACKOFF_BASE_S: float = _RETRY["backoff_base_ms"] / 1000
BACKOFF_CAP_S: float = _RETRY["backoff_cap_ms"] / 1000
MAX_RETRY_WAIT_S: float = float(_RETRY["max_retry_wait_s"])
INGEST_429_WAIT_S: float = float(_RETRY["ingest_429_wait_s"])
DEFAULT_MAX_RETRIES: int = _CLIENT["max_retries"]
DEFAULT_TIMEOUT_S: float = _CLIENT["timeout_s"]
DEFAULT_CONNECT_TIMEOUT_S: float = _CLIENT["connect_timeout_s"]
DEFAULT_API_URL: str = _CLIENT["api_url"]
DEFAULT_INGEST_URL: str = _CLIENT["ingest_url"]
_NO_RETRY_CODES = ("daily_limit_reached", "log_volume_limit_reached")


def retry_connection(policy: RetryPolicy, error: APIConnectionError) -> bool:
    """A connection failure: never when the body was too large; `connect_only` only when the request was not sent."""
    if error.response_too_large:
        return False
    return policy != "connect_only" or not error.was_sent


def retry_status(policy: RetryPolicy, status: int, code: str | None) -> bool:
    """A failure answer: 408; 429 but a daily limit or the log stop; 502, 503, 504; and for a keyed write any 5xx. `connect_only` never."""
    if policy == "connect_only":
        return False
    if status == 408:
        return True
    if status == 429:
        return code not in _NO_RETRY_CODES
    if status in (502, 503, 504):
        return True
    return policy == "idempotent_write" and 500 <= status <= 599


def jitter(attempt: int, rng: random.Random) -> float:
    """Full jitter: `random(0, min(cap, base * 2^(attempt-1)))` seconds."""
    return min(BACKOFF_CAP_S, BACKOFF_BASE_S * (2 ** (attempt - 1))) * rng.random()
