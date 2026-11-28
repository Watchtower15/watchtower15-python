"""The WatchTower15 SDK for Python."""

from __future__ import annotations

import logging
from importlib.metadata import PackageNotFoundError, version

from watchtower15._client import AsyncClient, Client
from watchtower15._core._fork import reinit_all as reinit_after_fork
from watchtower15._core.credentials import CredentialFormat
from watchtower15._http._response import APIResponse, RateLimit, ResponseInfo
from watchtower15._types import NOT_GIVEN, NotGiven, RequestOptions
from watchtower15.errors import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    ConfigurationError,
    DailyLimitError,
    InvalidPayloadError,
    InvalidRequestError,
    LimitReachedError,
    LogVolumeLimitError,
    NotFoundError,
    PayloadTooLargeError,
    PaymentRequiredError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    UnexpectedResponseError,
    WaiterTimeoutError,
    WatchTower15Error,
)
from watchtower15.ingest import IngestResult, MetricSourceListing

logging.getLogger("watchtower15").addHandler(logging.NullHandler())  # the library convention: a host application configures logging

try:
    __version__ = version("watchtower15")
except PackageNotFoundError:  # not installed, as in a source checkout on the path
    __version__ = "dev"

__all__ = [
    "APIConnectionError",
    "APIError",
    "APIResponse",
    "APIStatusError",
    "APITimeoutError",
    "AsyncClient",
    "IngestResult",
    "MetricSourceListing",
    "AuthenticationError",
    "Client",
    "ConfigurationError",
    "CredentialFormat",
    "DailyLimitError",
    "InvalidPayloadError",
    "InvalidRequestError",
    "LimitReachedError",
    "LogVolumeLimitError",
    "NOT_GIVEN",
    "NotFoundError",
    "NotGiven",
    "PayloadTooLargeError",
    "PaymentRequiredError",
    "PermissionDeniedError",
    "RateLimit",
    "RateLimitError",
    "RequestOptions",
    "ResponseInfo",
    "ServerError",
    "ServiceUnavailableError",
    "UnexpectedResponseError",
    "reinit_after_fork",
    "WaiterTimeoutError",
    "WatchTower15Error",
    "__version__",
]
