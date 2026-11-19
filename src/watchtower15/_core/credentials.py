"""The shapes of the three credentials, checked locally so a wrong or truncated one never reaches a host (Plan WT15-SDK-00014 D6; the PHP SDK's `CredentialFormat`).

The SDK holds its own copies of the prefixes: the backend mints them, and a change to a minted shape ships an SDK release first."""

from __future__ import annotations

import re
import zlib

_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_HEX64 = re.compile(r"[0-9a-f]{64}")
API_KEY_PREFIX = "wt15ak_"
METRICS_TOKEN_PREFIX = "wt15ms_"
LOGS_TOKEN_PREFIX = "wt15ls_"


def _checksum(body: str) -> str:
    number = zlib.crc32(body.encode("ascii"))
    encoded = ""
    while number > 0:
        encoded = _BASE62[number % 62] + encoded
        number //= 62
    return encoded.rjust(6, "0")


def _is_token(value: object, prefix: str) -> bool:
    return isinstance(value, str) and len(value) == 71 and value.startswith(prefix) and _HEX64.fullmatch(value[7:]) is not None


class CredentialFormat:
    """Checks and masks of the three credentials."""

    API_KEY_PREFIX = API_KEY_PREFIX
    METRICS_TOKEN_PREFIX = METRICS_TOKEN_PREFIX
    LOGS_TOKEN_PREFIX = LOGS_TOKEN_PREFIX

    @staticmethod
    def is_api_key(value: object) -> bool:
        """Whether a value is an API key: `wt15ak_`, 64 lower-case hex characters and a 6-character base62 checksum of them."""
        if not isinstance(value, str) or len(value) != 77 or not value.startswith(API_KEY_PREFIX):
            return False
        body = value[7:71]
        return _HEX64.fullmatch(body) is not None and _checksum(body) == value[71:]

    @staticmethod
    def is_metrics_token(value: object) -> bool:
        """Whether a value is a metric source token: `wt15ms_` and 64 lower-case hex characters."""
        return _is_token(value, METRICS_TOKEN_PREFIX)

    @staticmethod
    def is_logs_token(value: object) -> bool:
        """Whether a value is a log source token: `wt15ls_` and 64 lower-case hex characters."""
        return _is_token(value, LOGS_TOKEN_PREFIX)

    @staticmethod
    def kind_of(value: str) -> str | None:
        """What a value is, by its prefix: `api_key`, `metrics_token`, `logs_token`, or `None`."""
        if value.startswith(API_KEY_PREFIX):
            return "api_key"
        if value.startswith(METRICS_TOKEN_PREFIX):
            return "metrics_token"
        if value.startswith(LOGS_TOKEN_PREFIX):
            return "logs_token"
        return None

    @staticmethod
    def mask(value: str) -> str:
        """A masked form: the prefix, `…` and four characters (an API key's are the four before its checksum). A value with no known prefix shows nothing of itself."""
        kind = CredentialFormat.kind_of(value)
        if kind is None:
            return "…"
        if kind == "api_key":
            return API_KEY_PREFIX + "…" + (value[-10:-6] if len(value) >= 17 else "")
        return value[:7] + "…" + (value[-4:] if len(value) >= 11 else "")

    @staticmethod
    def describe(value: str) -> str:
        """A sentence naming what a value is, for a value given in the wrong slot."""
        kind = CredentialFormat.kind_of(value)
        if kind == "api_key":
            return f"an API key (`{CredentialFormat.mask(value)}`)"
        if kind == "metrics_token":
            return f"a metric source token (`{CredentialFormat.mask(value)}`)"
        if kind == "logs_token":
            return f"a log source token (`{CredentialFormat.mask(value)}`)"
        return "an unrecognised value (`…`)"

    @staticmethod
    def variable_for(kind: str) -> str:
        """The environment variable a kind of value belongs in."""
        return {"api_key": "WT15_API_KEY", "metrics_token": "WT15_METRICS_TOKEN"}.get(kind, "WT15_LOGS_TOKEN")

    @staticmethod
    def parameter_for(kind: str) -> str:
        """The argument a kind of value belongs in."""
        return {"api_key": "api_key", "metrics_token": "metrics_token"}.get(kind, "logs_token")
