"""The client's options and the bounds both a client and one call are held to (Plan WT15-SDK-00014 D6, D7, D9)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TypeGuard

from watchtower15.errors import ConfigurationError

_APP_INFO = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._+-]+")


def _number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_timeout(value: object, name: str = "timeout") -> float:
    """`0 < timeout <= 300`."""
    if not _number(value) or not 0 < value <= 300:
        raise ConfigurationError(f"`{name}` must be above 0 and at most 300 seconds.")
    return float(value)


def check_connect_timeout(value: object, timeout: float, name: str = "connect_timeout") -> float:
    """`0 < connect_timeout <= timeout`."""
    if not _number(value) or not 0 < value <= timeout:
        raise ConfigurationError(f"`{name}` must be above 0 and not above `timeout`.")
    return float(value)


def check_max_retries(value: object, name: str = "max_retries") -> int:
    """`0 <= max_retries <= 10`."""
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 10:
        raise ConfigurationError(f"`{name}` must be between 0 and 10.")
    return value


def check_max_retry_wait(value: object, name: str = "max_retry_wait") -> float:
    """`max_retry_wait` of 0 or more seconds (a per-call option)."""
    if not _number(value) or value < 0:
        raise ConfigurationError(f"`{name}` must be 0 or more seconds.")
    return float(value)


def check_app_info(value: str | None) -> str | None:
    """`name/version`, letters, digits and `._+-` only."""
    if value is None:
        return None
    if not isinstance(value, str) or _APP_INFO.fullmatch(value) is None:  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ConfigurationError("`app_info` must look like `name/version`, with letters, digits and `._+-` only.")
    return value


@dataclass(frozen=True, slots=True)
class ClientOptions:
    """What a client was built with, besides its credentials."""

    api_url: str
    ingest_url: str
    timeout: float
    connect_timeout: float
    max_retries: int
    app_info: str | None
