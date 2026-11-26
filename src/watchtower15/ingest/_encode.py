"""The points and lines of a push as JSON, and the refusals made before anything is sent (Plan WT15-SDK-00014 D16): `InvalidPayloadError` naming the index."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, cast

from watchtower15.errors import InvalidPayloadError
from watchtower15.ingest import _utf8

METRIC_TYPES = ("count", "level")
_DIGITS = re.compile(r"\d{10,}")


def _mapping(item: object, label: str, index: int) -> dict[str, Any]:
    if isinstance(item, Mapping):
        return dict(cast("Mapping[str, Any]", item))
    to_dict = getattr(item, "to_dict", None)
    if callable(to_dict):
        result = cast("Any", to_dict())
        if isinstance(result, Mapping):
            return dict(cast("Mapping[str, Any]", result))
    raise InvalidPayloadError(f"{label} {index} must be a mapping.")


def _aware(value: datetime, label: str, index: int, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidPayloadError(f"{label} {index} has a naive `{field}`: a datetime must be timezone-aware.")
    return value


def seconds(value: object) -> int | None:
    """When a point was recorded, in whole seconds, however it was given (a datetime, epoch seconds or milliseconds, a digit string, an ISO date); `None` when absent or unreadable."""
    if isinstance(value, datetime):
        return int(value.timestamp()) if value.tzinfo is not None else None
    if isinstance(value, str) and _DIGITS.fullmatch(value):
        value = int(value)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value / 1000 if value >= 100_000_000_000 else value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return int((parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp())
    return None


def dumps(value: object) -> str:
    """Compact JSON, UTF-8 characters kept, no `NaN` or `Infinity`."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def encode_point(index: int, point: object, cutoff: float) -> tuple[str, bool]:
    """One metric point as JSON, and whether it is older than the cutoff (so its chunk is keyed by content)."""
    data = _mapping(point, "Point", index)
    has_uuid = data.get("metric_uuid") not in (None, "")
    metric_type = data.get("metric_type")
    if metric_type is None and not has_uuid:
        raise InvalidPayloadError(f"Point {index} needs `metric_type` (`count` or `level`).")
    if metric_type is not None and metric_type not in METRIC_TYPES:
        raise InvalidPayloadError(f"Point {index} has `metric_type` that is not `count` or `level`.")
    value = data.get("value")
    if isinstance(value, float) and not math.isfinite(value):
        raise InvalidPayloadError(f"Point {index} has a `value` that is not finite.")
    recorded = data.get("recorded_at")
    at = seconds(recorded)
    old = at is not None and at < cutoff
    if isinstance(recorded, datetime):
        data["recorded_at"] = int(_aware(recorded, "Point", index, "recorded_at").timestamp() * 1000)
    try:
        text = dumps(data)
        text.encode("utf-8")
    except (ValueError, TypeError, UnicodeEncodeError) as error:
        raise InvalidPayloadError(f"Point {index} cannot be encoded as JSON: {error}.") from None
    return text, old


def encode_line(index: int, line: object, max_text_bytes: int) -> str:
    """One log line as JSON: a non-blank `message`, lone surrogates replaced, `message` and `raw_line` cut, a `datetime` as RFC 3339 UTC with milliseconds."""
    data = _mapping(line, "Line", index)
    message = data.get("message")
    if not isinstance(message, str) or message.strip() == "":
        raise InvalidPayloadError(f"Line {index} needs a `message` that is not blank.")
    data["message"] = _utf8.cut(message, max_text_bytes)
    raw = data.get("raw_line")
    if isinstance(raw, str):
        data["raw_line"] = _utf8.cut(raw, max_text_bytes)
    logged = data.get("logged_at")
    if isinstance(logged, datetime):
        at = _aware(logged, "Line", index, "logged_at").astimezone(UTC)
        data["logged_at"] = at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"
    for key, value in list(data.items()):
        if isinstance(value, str):
            data[key] = _utf8.scrub(value)
    try:
        return dumps(data)
    except (ValueError, TypeError) as error:
        raise InvalidPayloadError(f"Line {index} cannot be encoded as JSON: {error}.") from None
