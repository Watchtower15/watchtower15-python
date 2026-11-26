"""The query string of an operation (Plan WT15-SDK-00014 D9): keys sorted; `None` and `NOT_GIVEN` left out, in a list too; a list as `name[]=v` once per item; a `bool` as `1` or `0`;
an `int` as `str()` writes it; a `float` with an integral value without its `.0`, any other by `repr()`; a `datetime` as epoch milliseconds (a naive one refused); an enum by its value;
a string by `urllib.parse.quote(v, safe="")`; any other value refused naming the parameter. A name is percent-encoded as a string value is."""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import cast
from urllib.parse import quote

from watchtower15._api._decode import epoch_ms
from watchtower15._types import NotGiven
from watchtower15.errors import ConfigurationError


def _scalar(name: str, value: object) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)
    if isinstance(value, str):
        return quote(value, safe="")
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ConfigurationError(f"The parameter `{name}` must be a timezone-aware datetime: a naive one would mean the host's zone.")
        return str(epoch_ms(value))
    if isinstance(value, enum.Enum):
        return quote(str(value.value), safe="")
    raise ConfigurationError(f"The parameter `{name}` must be a string, a number, a boolean, a date or a list of them.")


def build(params: Mapping[str, object]) -> str:
    """The query string, without its `?`; empty when nothing is left."""
    parts: list[str] = []
    for name in sorted(params):
        value = params[name]
        if value is None or isinstance(value, NotGiven):
            continue
        key = quote(name, safe="")
        if isinstance(value, (list, tuple)):
            for item in cast("Sequence[object]", value):
                if item is not None and not isinstance(item, NotGiven):
                    parts.append(f"{key}[]={_scalar(name, item)}")
            continue
        parts.append(f"{key}={_scalar(name, value)}")
    return "&".join(parts)
