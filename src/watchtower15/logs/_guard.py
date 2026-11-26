"""The recursion guard of the log handler (Plan WT15-SDK-00014 D19): a thread-local flag set while a thread is sending for a handler, so every record emitted meanwhile on that thread
(the report, the HTTP library's debug lines) is dropped by the handler's filter."""

from __future__ import annotations

import threading
from types import TracebackType

_local = threading.local()


def busy() -> bool:
    """Whether this thread is sending for a handler."""
    return bool(getattr(_local, "depth", 0))


class sending:  # noqa: N801 -- used as `with sending():`
    """Mark this thread as sending for the length of the block (nesting counts)."""

    def __enter__(self) -> None:
        _local.depth = getattr(_local, "depth", 0) + 1

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        _local.depth -= 1
