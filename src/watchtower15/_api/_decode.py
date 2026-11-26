"""The decoders the generated surface composes, and the encoder a model's `to_dict()` and a request body use (Plan WT15-SDK-00014 D8, D24)."""

from __future__ import annotations

import enum
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, TypeVar, cast

from watchtower15.errors import ConfigurationError

T = TypeVar("T")


def identity(value: Any) -> Any:
    """The value as the wire carries it."""
    return value


def instant(value: Any) -> datetime:
    """Epoch milliseconds as a timezone-aware UTC `datetime`."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"an instant is epoch milliseconds, not {type(value).__name__}")
    return datetime.fromtimestamp(value / 1000, UTC)


def optional(decoder: Callable[[Any], T]) -> Callable[[Any], T | None]:
    """A decoder that lets `None` through."""

    def decode(value: Any) -> T | None:
        return None if value is None else decoder(value)

    return decode


def lenient(decoder: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """A decoder that lets `None` through and answers `Any`: a field the server left out, or sent as `null`, is `None` (as the PHP SDK's hydration is); a wrong type still raises."""

    def decode(value: Any) -> Any:
        return None if value is None else decoder(value)

    return decode


def list_of(decoder: Callable[[Any], T]) -> Callable[[Any], list[T]]:
    """A decoder of a JSON array."""

    def decode(value: Any) -> list[T]:
        if not isinstance(value, list):
            raise TypeError(f"an array is expected, not {type(value).__name__}")
        return [decoder(item) for item in cast("list[Any]", value)]

    return decode


def dict_of(decoder: Callable[[Any], T]) -> Callable[[Any], dict[str, T]]:
    """A decoder of a JSON object whose values share one shape."""

    def decode(value: Any) -> dict[str, T]:
        if not isinstance(value, dict):
            raise TypeError(f"an object is expected, not {type(value).__name__}")
        return {str(k): decoder(v) for k, v in cast("dict[Any, Any]", value).items()}

    return decode


def tuple_of(*decoders: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """A decoder of a fixed-length array, each member by its own decoder."""

    def decode(value: Any) -> tuple[Any, ...]:
        if not isinstance(value, (list, tuple)) or len(cast("Sequence[Any]", value)) != len(decoders):
            raise TypeError(f"an array of {len(decoders)} members is expected")
        return tuple(d(v) for d, v in zip(decoders, cast("Sequence[Any]", value), strict=True))

    return decode


def epoch_ms(value: datetime) -> int:
    """An instant as epoch milliseconds; a naive one is refused (it would mean the host's zone)."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ConfigurationError("A datetime must be timezone-aware: a naive one would mean the host's zone.")
    return int(value.timestamp() * 1000)


def encode(value: object) -> Any:
    """A value back to the wire: an instant as epoch milliseconds, a model by its `to_dict()`, an enum by its value, containers by their members."""
    if isinstance(value, datetime):
        return epoch_ms(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return cast("Callable[[], Any]", to_dict)()
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(k): encode(v) for k, v in cast("Mapping[Any, Any]", value).items()}
    if isinstance(value, (list, tuple)):
        return [encode(v) for v in cast("Sequence[Any]", value)]
    return value
