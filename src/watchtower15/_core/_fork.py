"""The at-fork registry (Plan WT15-SDK-00014 D18): every object that holds a lock, a thread or a connection registers here when it is made, and a forked child renews them all.

`os.register_at_fork(after_in_child=…)` is registered once, when the first object registers (where the platform has `fork`). An object's `reinit_after_fork()` gives it new locks, empty
buffers, no thread (started again lazily) and a new instance id; a lock the parent held at the fork, such as the token memo's while the parent's flusher sat in a slow callable, would otherwise
never be released in the child. `watchtower15.reinit_after_fork()` does the same by hand for servers that fork without Python's hooks (uWSGI without `lazy-apps`)."""

from __future__ import annotations

import os
import threading
import weakref
from typing import Protocol


class Renewable(Protocol):
    """What registers: an object that can take new locks and start clean."""

    def reinit_after_fork(self) -> None: ...


_registry: weakref.WeakSet[Renewable] = weakref.WeakSet()
_hooked = False
_guard = threading.Lock()


def register(obj: Renewable) -> None:
    """Add a live object to the registry; the first call registers the at-fork hook."""
    global _hooked
    _registry.add(obj)
    if not _hooked:
        with _guard:
            if not _hooked and hasattr(os, "register_at_fork"):
                os.register_at_fork(after_in_child=reinit_all)
            _hooked = True


def registered() -> list[Renewable]:
    """The live registered objects, for tests."""
    return list(_registry)


def reinit_all() -> None:
    """Renew every registered object: the registry's own guard first, as the parent may have held it."""
    global _guard
    _guard = threading.Lock()
    for obj in list(_registry):
        obj.reinit_after_fork()
