"""What a flush returns (Plan WT15-SDK-00014 D17), as the PHP SDK's `FlushReport`."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class FlushReport:
    """The outcome of one flush: `status` is `flushed`, `locked` (another run was in flight) or `disabled`; `stop_reason` says why a run stopped early (`max_requests`, `auth`, `config`,
    `redirect`, `transport`, `internal`); `errors` are the counters of what was refused or dropped since the last report, by reason."""

    status: str
    buckets_sent: int = 0
    buckets_empty: int = 0
    buckets_dropped: int = 0
    chunks_dropped: int = 0
    requests: int = 0
    points: int = 0
    rejected: dict[str, int] = field(default_factory=dict[str, int])
    stop_reason: str | None = None
    errors: dict[str, int] = field(default_factory=dict[str, int])
    config_problems: list[str] = field(default_factory=list[str])
    heartbeat_added: bool = False

    def to_dict(self) -> dict[str, Any]:
        """The report as a mapping, keyed as the PHP SDK's `toArray()`."""
        return {
            "status": self.status,
            "buckets_sent": self.buckets_sent,
            "buckets_empty": self.buckets_empty,
            "buckets_dropped": self.buckets_dropped,
            "chunks_dropped": self.chunks_dropped,
            "requests": self.requests,
            "points": self.points,
            "rejected": dict(self.rejected),
            "stop_reason": self.stop_reason,
            "errors": dict(self.errors),
            "config_problems": list(self.config_problems),
            "heartbeat_added": self.heartbeat_added,
        }
