"""The credentials of one client (Plan WT15-SDK-00014 D6): held in a private object whose `repr()` masks, never on the client or an error. A metrics token may be a
callable: it and its memo live here, resolved when something is about to be sent with the metrics token, kept 300 s on the clock, forgotten on a 401."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable

from watchtower15._clock import Clock
from watchtower15._core import _fork
from watchtower15._core.credentials import CredentialFormat
from watchtower15.errors import ConfigurationError

MEMO_SECONDS = 300
API = "api_key"
METRICS = "metrics_token"
LOGS = "logs_token"

_WHITESPACE = " \t\n\r\0\x0b"


def clean(value: str | None, argument: str, kind: str) -> str | None:
    """A credential trimmed of PHP's whitespace set (CRED-06) and checked against its kind: an empty one is absent, one of another kind is refused naming its kind and the
    right argument, a malformed one is refused naming the shape."""
    if value is None:
        return None
    value = value.strip(_WHITESPACE)
    if value == "":
        return None
    valid = {API: CredentialFormat.is_api_key, METRICS: CredentialFormat.is_metrics_token}.get(kind, CredentialFormat.is_logs_token)(value)
    if valid:
        return value
    actual = CredentialFormat.kind_of(value)
    if actual is not None and actual != kind:
        raise ConfigurationError(f"This is {CredentialFormat.describe(value)}: pass it as `{CredentialFormat.parameter_for(actual)}` ({CredentialFormat.variable_for(actual)}), not `{argument}`.")
    shape = {
        API: "an API key: `wt15ak_`, 64 lower-case hex characters and a 6-character checksum",
        METRICS: "a metric source token: `wt15ms_` and 64 lower-case hex characters",
    }.get(kind, "a log source token: `wt15ls_` and 64 lower-case hex characters")
    raise ConfigurationError(f"`{argument}` (`{CredentialFormat.mask(value)}`) is not the shape of {shape}; check it was pasted whole.")


class Secrets:
    """The credentials and the metrics-token callable with its memo."""

    __slots__ = ("__weakref__", "_api_key", "_clock", "_logs_token", "_memo", "_memo_at", "_metrics", "_provider", "_provider_lock")

    def __init__(self, api_key: str | None, metrics_token: str | Callable[[], str] | None, logs_token: str | None, clock: Clock) -> None:
        self._api_key = api_key
        self._logs_token = logs_token
        self._metrics = metrics_token if isinstance(metrics_token, str) else None
        self._provider = metrics_token if callable(metrics_token) else None
        self._memo: str | None = None
        self._memo_at = 0.0
        self._clock = clock
        self._provider_lock = threading.Lock()
        _fork.register(self)

    def has(self, kind: str) -> bool:
        """Whether a credential of the kind is held (a callable counts for the metrics token)."""
        if kind == API:
            return self._api_key is not None
        if kind == LOGS:
            return self._logs_token is not None
        return self._metrics is not None or self._provider is not None

    def get(self, kind: str) -> str | None:
        """The credential in full: only the sender puts it in `Authorization`. A callable's result is resolved here, checked, and kept for `MEMO_SECONDS`.

        Raises `ConfigurationError` when the callable returns an empty or malformed token or another credential's kind; what the callable itself raises passes through."""
        if kind == API:
            return self._api_key
        if kind == LOGS:
            return self._logs_token
        if self._metrics is not None:
            return self._metrics
        provider = self._provider
        if provider is None:
            return None
        with self._provider_lock:
            now = self._clock.now()
            if self._memo is not None and 0 <= now - self._memo_at <= MEMO_SECONDS:
                return self._memo
            token = provider()
            if not isinstance(token, str) or token.strip(_WHITESPACE) == "":  # pyright: ignore[reportUnnecessaryIsInstance]
                raise ConfigurationError("The metrics token provider returned an empty token.")
            try:
                token = clean(token, "metrics_token", METRICS) or ""
            except ConfigurationError as error:
                raise ConfigurationError(f"The metrics token provider returned a value that is not a metric source token. {error}") from None
            self._memo, self._memo_at = token, now
            return token

    def forget_metrics_memo(self) -> None:
        """A metrics-token request was refused with a 401: the next send calls the callable again."""
        with self._provider_lock:
            self._memo, self._memo_at = None, 0.0

    def token_hash(self, kind: str) -> str | None:
        """`sha256` of the credential: all a publisher holds for a derived idempotency key."""
        value = self.get(kind)
        return None if value is None else hashlib.sha256(value.encode("utf-8")).hexdigest()

    def masked(self, kind: str) -> str | None:
        """The masked form; for a callable not yet resolved, `<callable <its qualified name>, unresolved>`."""
        if kind == API:
            return None if self._api_key is None else CredentialFormat.mask(self._api_key)
        if kind == LOGS:
            return None if self._logs_token is None else CredentialFormat.mask(self._logs_token)
        if self._metrics is not None:
            return CredentialFormat.mask(self._metrics)
        if self._provider is not None:
            if self._memo is None:
                name = getattr(self._provider, "__qualname__", type(self._provider).__qualname__)
                return f"<callable {name}, unresolved>"
            return CredentialFormat.mask(self._memo)
        return None

    def reinit_after_fork(self) -> None:
        """Renew the memo's lock in a forked child (D18): a lock held by a thread that does not exist there would never be released."""
        self._provider_lock = threading.Lock()

    def __repr__(self) -> str:
        return f"Secrets(api_key={self.masked(API)!r}, metrics_token={self.masked(METRICS)!r}, logs_token={self.masked(LOGS)!r})"

    def __reduce__(self) -> str | tuple[object, ...]:
        raise TypeError("credentials are not picklable")
