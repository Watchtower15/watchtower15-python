"""`client.scans`: the generated area and the waiter beside it (Plan WT15-SDK-00014 D15)."""

from __future__ import annotations

from watchtower15._generated.models.ScansView import ScansView
from watchtower15._generated.resources.scans import AsyncScans as GeneratedAsyncScans
from watchtower15._generated.resources.scans import Scans as GeneratedScans
from watchtower15._types import RequestOptions
from watchtower15.errors import ConfigurationError, WaiterTimeoutError

_IN_PROGRESS = ("queued", "running")


def _check(timeout: float, poll_interval: float) -> None:
    """A `poll_interval` of 0 or less, or a negative `timeout`, is refused before the first poll (WAIT-04)."""
    if isinstance(poll_interval, bool) or not poll_interval > 0:
        raise ConfigurationError("`poll_interval` must be above 0.")
    if isinstance(timeout, bool) or not timeout >= 0:
        raise ConfigurationError("`timeout` must not be negative.")


def _message(scan: ScansView, timeout: float) -> str:
    return f"The scan {scan.uuid} was still {scan.status} after {timeout:g} seconds."


class Scans(GeneratedScans):
    """The generated `scans` area with `wait_until_finished()`."""

    def wait_until_finished(self, scan_uuid: str, *, timeout: float = 120.0, poll_interval: float = 5.0, request_options: RequestOptions | None = None) -> ScansView:
        """Poll until the scan's `status` is neither `queued` nor `running`, else `WaiterTimeoutError`; the polls wait and the deadline is read on the client's clock."""
        _check(timeout, poll_interval)
        clock = self._runner.clock
        deadline = clock.now() + timeout
        while True:
            raw = self.with_raw_response.view(scan_uuid, request_options=request_options)
            scan = raw.parse()
            if scan.status not in _IN_PROGRESS:
                return scan
            if clock.now() + poll_interval > deadline:
                raise WaiterTimeoutError(_message(scan, timeout), scan=scan, response=raw)
            clock.sleep(poll_interval)


class AsyncScans(GeneratedAsyncScans):
    """The generated `scans` area for `AsyncClient` with `wait_until_finished()`."""

    async def wait_until_finished(self, scan_uuid: str, *, timeout: float = 120.0, poll_interval: float = 5.0, request_options: RequestOptions | None = None) -> ScansView:
        """Poll until the scan's `status` is neither `queued` nor `running`, else `WaiterTimeoutError`."""
        _check(timeout, poll_interval)
        clock = self._runner.clock
        deadline = clock.now() + timeout
        while True:
            raw = await self.with_raw_response.view(scan_uuid, request_options=request_options)
            scan = raw.parse()
            if scan.status not in _IN_PROGRESS:
                return scan
            if clock.now() + poll_interval > deadline:
                raise WaiterTimeoutError(_message(scan, timeout), scan=scan, response=raw)
            await clock.async_sleep(poll_interval)
