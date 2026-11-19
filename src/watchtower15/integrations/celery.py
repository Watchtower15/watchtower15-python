"""The Celery integration (Plan WT15-SDK-00014 D21): `install(app, aggregator=None, handler=None, flush="background")` builds no client of its own: it flushes the aggregator and the handler it
is given (in a Django project's worker, Django's `aggregator()`; `None` flushes nothing of that kind). It connects `worker_process_init` (`reinit_after_fork()` and the framework
`celery/<version>`, ignored in a Django project's worker, whose `django/<version>` came first, D7), `worker_process_shutdown` and `worker_shutdown` (the final flush, bounded) and, for
`flush="per_task"`, `task_postrun`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import celery as celery_package
from celery import Celery
from celery.signals import task_postrun, worker_process_init, worker_process_shutdown, worker_shutdown

from watchtower15._core import _fork, user_agent
from watchtower15.errors import ConfigurationError
from watchtower15.integrations.logging import DRAIN_TIMEOUT_S, WatchTower15Handler
from watchtower15.metrics import Aggregator

FLUSH_MODES = ("background", "per_task")


class Installation:
    """What `install()` connected: `uninstall()` disconnects it."""

    def __init__(self, aggregator: Aggregator | None, handler: WatchTower15Handler | None, flush: str) -> None:
        self.aggregator = aggregator
        self.handler = handler
        self.flush = flush
        self._connected: list[tuple[Any, Callable[..., None]]] = []

    def connect(self, signal: Any, receiver: Callable[..., None]) -> None:
        signal.connect(receiver, weak=False)
        self._connected.append((signal, receiver))

    def final_flush(self) -> None:
        """The aggregator's final flush and the handler's drain, each bounded by 10 s; never raises."""
        try:
            if self.aggregator is not None:
                self.aggregator.close(timeout=DRAIN_TIMEOUT_S)
            if self.handler is not None:
                self.handler.drain(DRAIN_TIMEOUT_S)
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return

    def per_task_flush(self) -> None:
        """A task's end (`flush="per_task"`): the aggregator's final flush, not closing it, and the handler's drain."""
        try:
            if self.aggregator is not None:
                self.aggregator.flush(final=True)
            if self.handler is not None:
                self.handler.drain()
        except Exception:  # noqa: BLE001 -- nothing reaches the application
            return

    def uninstall(self) -> None:
        """Disconnect every signal `install()` connected."""
        for signal, receiver in self._connected:
            signal.disconnect(receiver)
        self._connected.clear()


def install(app: Celery, aggregator: Aggregator | None = None, handler: WatchTower15Handler | None = None, flush: str = "background") -> Installation:
    """Connect the worker's lifecycle to the aggregator and the handler given."""
    if flush not in FLUSH_MODES:
        raise ConfigurationError("`flush` must be `background` or `per_task`.")
    installation = Installation(aggregator, handler, flush)

    def on_process_init(**_: Any) -> None:
        _fork.reinit_all()
        user_agent.set_framework("celery", celery_package.__version__)

    def on_shutdown(**_: Any) -> None:
        installation.final_flush()

    def on_postrun(**_: Any) -> None:
        installation.per_task_flush()

    installation.connect(worker_process_init, on_process_init)
    installation.connect(worker_process_shutdown, on_shutdown)
    installation.connect(worker_shutdown, on_shutdown)
    if flush == "per_task":
        installation.connect(task_postrun, on_postrun)
    return installation
