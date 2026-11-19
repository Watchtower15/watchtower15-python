"""Base URLs (Plan WT15-SDK-00014 D6): `https`, or `http` for `localhost`, `127.0.0.1` and `[::1]` only; no user-info, query or fragment; a trailing `/` dropped."""

from __future__ import annotations

from urllib.parse import urlsplit

from watchtower15.errors import ConfigurationError

_LOOPBACK = ("localhost", "127.0.0.1", "::1")


def base_url(value: str, argument: str) -> str:
    """The URL of `argument`, checked and without a trailing `/`."""
    url = value.strip()
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 -- reading it raises ValueError for a port that is not a number
    except ValueError:
        raise ConfigurationError(f"`{argument}` is not a URL.") from None
    if not parts.scheme or not host:
        raise ConfigurationError(f"`{argument}` is not a URL.")
    scheme = parts.scheme.lower()
    if scheme != "https" and not (scheme == "http" and host.lower() in _LOOPBACK):
        raise ConfigurationError(f"`{argument}` must use https (http is accepted for localhost, 127.0.0.1 and [::1] only).")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment or "?" in url or "#" in url or "@" in parts.netloc:
        raise ConfigurationError(f"`{argument}` must not carry user-info, a query or a fragment.")
    return url.rstrip("/")
