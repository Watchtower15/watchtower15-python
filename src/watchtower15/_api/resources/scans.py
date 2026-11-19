"""`client.scans`: the generated area and the waiter beside it (the seam, Plan WT15-SDK-00014 D15); the waiters' bodies come with row 4.3."""

from __future__ import annotations

from watchtower15._generated.models.ScansView import ScansView
from watchtower15._generated.resources.scans import AsyncScans as GeneratedAsyncScans
from watchtower15._generated.resources.scans import Scans as GeneratedScans
from watchtower15._types import RequestOptions


class Scans(GeneratedScans):
    """The generated `scans` area with `wait_until_finished()`."""

    def wait_until_finished(self, scan_uuid: str, *, timeout: float = 120.0, poll_interval: float = 5.0, request_options: RequestOptions | None = None) -> ScansView:
        """Poll until the scan's `status` is neither `queued` nor `running`, else `WaiterTimeoutError`."""
        raise NotImplementedError


class AsyncScans(GeneratedAsyncScans):
    """The generated `scans` area for `AsyncClient` with `wait_until_finished()`."""

    async def wait_until_finished(self, scan_uuid: str, *, timeout: float = 120.0, poll_interval: float = 5.0, request_options: RequestOptions | None = None) -> ScansView:
        """Poll until the scan's `status` is neither `queued` nor `running`, else `WaiterTimeoutError`."""
        raise NotImplementedError
