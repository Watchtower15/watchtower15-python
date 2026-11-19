"""The decoders the generated surface composes (the seam, Plan WT15-SDK-00014 D24); bodies come with row 4.1."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, TypeVar

T = TypeVar("T")


def identity(value: Any) -> Any:
    """The value as the wire carries it."""
    raise NotImplementedError


def instant(value: Any) -> datetime:
    """Epoch milliseconds as a timezone-aware UTC `datetime`."""
    raise NotImplementedError


def optional(decoder: Callable[[Any], T]) -> Callable[[Any], T | None]:
    """A decoder that lets `None` through."""
    raise NotImplementedError


def list_of(decoder: Callable[[Any], T]) -> Callable[[Any], list[T]]:
    """A decoder of a JSON array."""
    raise NotImplementedError


def dict_of(decoder: Callable[[Any], T]) -> Callable[[Any], dict[str, T]]:
    """A decoder of a JSON object whose values share one shape."""
    raise NotImplementedError


def tuple_of(*decoders: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """A decoder of a fixed-length array, each member by its own decoder."""
    raise NotImplementedError


def encode(value: object) -> Any:
    """A model field's value back to the wire: an instant as epoch milliseconds, a model by its `to_dict()`."""
    raise NotImplementedError
