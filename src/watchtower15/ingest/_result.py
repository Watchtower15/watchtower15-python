"""What a publisher returns (Plan WT15-SDK-00014 D16): an `IngestResult` for a push, a `MetricSourceListing` for `list()`, each with the `response` of the last answer (D14)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from watchtower15._generated._ingest import INGEST
from watchtower15._http._response import ResponseInfo

METRIC_REJECTION_REASONS: tuple[str, ...] = tuple(cast("list[str]", INGEST["rejection_reasons"]))


@dataclass(frozen=True, slots=True)
class IngestResult:
    """The outcome of a push: whether it was accepted, how many points or lines the server counted, how many were sent, what it rejected (every metric reason present, at 0 when absent)."""

    kind: str
    accepted: bool
    count: int
    sent: int
    rejected: dict[str, int]
    batch_ids: list[str]
    idempotency_keys: list[str]
    chunks: int
    raw: list[dict[str, Any]]
    response: ResponseInfo | None = None

    @staticmethod
    def empty(kind: str) -> IngestResult:
        """A push of nothing: nothing was sent, so `response` is `None`."""
        return IngestResult(kind, False, 0, 0, dict.fromkeys(METRIC_REJECTION_REASONS, 0) if kind == "metrics" else {}, [], [], 0, [])

    def rejected_total(self) -> int:
        """Every point the server rejected, over every reason."""
        return sum(self.rejected.values())


@dataclass(frozen=True, slots=True)
class SourceMetric:
    """One metric of the source."""

    uuid: str
    key: str
    type: str
    status: str

    def to_dict(self) -> dict[str, str]:
        return {"uuid": self.uuid, "key": self.key, "type": self.type, "status": self.status}


def _text(source: Mapping[str, Any], key: str) -> str:
    value = source.get(key, "")
    return "" if isinstance(value, (dict, list)) or value is None else str(value)


@dataclass(frozen=True, slots=True)
class MetricSourceListing:
    """The metrics of a source and its limits."""

    metrics: list[SourceMetric]
    max_metrics: int | None
    used: int | None
    response: ResponseInfo | None = None
    _raw: dict[str, Any] = field(default_factory=dict[str, Any], repr=False, compare=False)

    @staticmethod
    def from_data(data: Mapping[str, Any], response: ResponseInfo | None = None) -> MetricSourceListing:
        listed: Any = data.get("metrics")
        metrics: list[SourceMetric] = []
        if isinstance(listed, list):
            for item in cast("list[Any]", listed):
                if isinstance(item, dict):
                    entry = cast("dict[str, Any]", item)
                    metrics.append(SourceMetric(_text(entry, "uuid"), _text(entry, "key"), _text(entry, "type"), _text(entry, "status")))
        limits = data.get("limits")
        limits = cast("dict[str, Any]", limits) if isinstance(limits, dict) else {}
        maximum, used = limits.get("max_metrics"), limits.get("used")
        return MetricSourceListing(
            metrics,
            maximum if isinstance(maximum, int) and not isinstance(maximum, bool) else None,
            used if isinstance(used, int) and not isinstance(used, bool) else None,
            response,
            dict(data),
        )

    def to_dict(self) -> dict[str, Any]:
        """The answer's mapping, as the server sent it."""
        return dict(self._raw)
