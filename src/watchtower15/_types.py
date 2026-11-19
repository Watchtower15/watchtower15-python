"""The types the generated surface and the clients share (the seam, Plan WT15-SDK-00014 D8, D24)."""

from __future__ import annotations

from typing import Final, TypeAlias, TypedDict, Union

JsonValue: TypeAlias = Union[None, bool, int, float, str, list["JsonValue"], dict[str, "JsonValue"]]
"""Any JSON value, as the wire carries it."""


class NotGiven:
    """The type of `NOT_GIVEN`: a parameter left out, which is never sent, whereas an explicit `None` is sent as JSON `null`."""

    _instance: NotGiven | None = None

    def __new__(cls) -> NotGiven:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "NOT_GIVEN"


NOT_GIVEN: Final = NotGiven()


class RequestOptions(TypedDict, total=False):
    """Per-call options, held to the same bounds as the client's (D6); `idempotency_key` only on a write (D12)."""

    timeout: float
    connect_timeout: float
    max_retries: int
    max_retry_wait: float
    idempotency_key: str
