"""The WatchTower15 SDK for Python."""

from __future__ import annotations

import logging
from importlib.metadata import PackageNotFoundError, version

from watchtower15._client import AsyncClient, Client
from watchtower15._core.credentials import CredentialFormat
from watchtower15._http._response import APIResponse, RateLimit, ResponseInfo
from watchtower15._types import NOT_GIVEN, NotGiven, RequestOptions
from watchtower15.errors import ConfigurationError, UnexpectedResponseError, WatchTower15Error

logging.getLogger("watchtower15").addHandler(logging.NullHandler())  # the library convention: a host application configures logging

try:
    __version__ = version("watchtower15")
except PackageNotFoundError:  # not installed, as in a source checkout on the path
    __version__ = "dev"

__all__ = [
    "NOT_GIVEN",
    "APIResponse",
    "AsyncClient",
    "Client",
    "ConfigurationError",
    "CredentialFormat",
    "NotGiven",
    "RateLimit",
    "RequestOptions",
    "ResponseInfo",
    "UnexpectedResponseError",
    "WatchTower15Error",
    "__version__",
]
