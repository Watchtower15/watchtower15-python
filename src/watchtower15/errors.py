"""The errors the SDK raises (Plan WT15-SDK-00014 D10): every one is a `WatchTower15Error`; an answer or a failure to get one is an `APIError`.

An `APIError` carries `status`, `code`, `detail`, `request_id`, `headers`, `problem`, `retry_after`, `operation`, `partial_result` and `response` (the answer's `ResponseInfo`,
`None` when nothing answered). httpx2's own exceptions are never chained to one of these: they hold the request, and the request holds the credential."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, cast

from watchtower15._http._response import ResponseInfo


class WatchTower15Error(Exception):
    """The base of everything the SDK raises."""


class ConfigurationError(WatchTower15Error, ValueError):
    """A client, option or credential that is not usable: nothing was sent."""


class InvalidPayloadError(WatchTower15Error, ValueError):
    """Points or lines the SDK refused before sending them."""


class APIError(WatchTower15Error):
    """A failure to get an answer, or an answer that is a failure."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        detail: str | None = None,
        request_id: str | None = None,
        headers: Mapping[str, str] | None = None,
        problem: Mapping[str, Any] | None = None,
        retry_after: int | None = None,
        operation: str = "",
        response: ResponseInfo | None = None,
        partial_result: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.detail = detail
        self.request_id = request_id
        self.headers: Mapping[str, str] = dict(headers) if headers is not None else {}
        self.problem: Mapping[str, Any] = dict(problem) if problem is not None else {}
        self.retry_after = retry_after
        self.operation = operation
        self.response = response
        self.partial_result = partial_result


class APIConnectionError(APIError):
    """No answer: DNS, connect, TLS, a timeout, or a body over the cap. `was_sent` is false only when the request never left."""

    def __init__(self, message: str, *, was_sent: bool, response_too_large: bool = False, operation: str = "", reason: str = "") -> None:
        super().__init__(message, operation=operation)
        self.was_sent = was_sent
        self.response_too_large = response_too_large
        self.reason = reason


class APITimeoutError(APIConnectionError):
    """A connect or read timeout."""


class APIStatusError(APIError):
    """WatchTower15 answered with a failure."""


class UnexpectedResponseError(APIStatusError):
    """An answer that is not WatchTower15's: an edge or proxy's, a redirect, or a success without its shape."""

    def __init__(self, message: str, *, cf_ray: str | None = None, content_type: str | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.cf_ray = cf_ray
        self.content_type = content_type


class AuthenticationError(APIStatusError):
    """401, and an ingest 403: a credential that is missing, wrong or revoked."""


class PermissionDeniedError(APIStatusError):
    """A /v1 403: the key is valid but lacks the permission."""


class NotFoundError(APIStatusError):
    """404."""


class InvalidRequestError(APIStatusError):
    """400, and a 422 that is not a limit: the request was refused."""

    @property
    def errors(self) -> list[Any] | dict[str, Any]:
        """The problem's `errors`, field by field, or an empty list."""
        errors: Any = self.problem.get("errors", [])
        return cast("list[Any] | dict[str, Any]", errors) if isinstance(errors, (list, dict)) else []


class LimitReachedError(APIStatusError):
    """A 422 `limit_reached` or `held_limit_reached`."""

    @property
    def limit(self) -> int | None:
        value = self.problem.get("limit")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @property
    def used(self) -> int | None:
        value = self.problem.get("used")
        return value if isinstance(value, int) and not isinstance(value, bool) else None


class PaymentRequiredError(APIStatusError):
    """402."""


class RateLimitError(APIStatusError):
    """429."""


class DailyLimitError(RateLimitError):
    """429 `daily_limit_reached`: not retried."""


class LogVolumeLimitError(RateLimitError):
    """An ingest 429 `log_volume_limit_reached`: not retried."""

    @property
    def resumes_at(self) -> datetime | None:
        """When the stop lifts, UTC, from `data.resumes_at` when it is an integer or a string of digits (epoch milliseconds), else `None`."""
        data = self.problem.get("data")
        at = data.get("resumes_at") if isinstance(data, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if isinstance(at, bool) or not (isinstance(at, int) or (isinstance(at, str) and at.isascii() and at.isdigit())):
            return None
        return datetime.fromtimestamp(int(at) / 1000, UTC)


class PayloadTooLargeError(APIStatusError):
    """413."""


class ServiceUnavailableError(APIStatusError):
    """503."""


class ServerError(APIStatusError):
    """500 and any other 5xx."""


class WaiterTimeoutError(APIError):
    """`scans.wait_until_finished()` ran out of time: `scan` is the last answer, and the last answer's status, request id and headers ride on the error."""

    def __init__(self, message: str, *, scan: Any | None = None, response: ResponseInfo | None = None) -> None:
        super().__init__(
            message,
            status=response.status_code if response is not None else None,
            code="waiter_timeout",
            request_id=response.request_id if response is not None else None,
            headers=response.headers if response is not None else None,
            operation="public.scans.view",
            response=response,
        )
        self.scan = scan
