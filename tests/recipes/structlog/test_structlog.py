"""L5 (Plan WT15-SDK-00014 §9): structlog through the standard library reaches the handler once per line, formatted (the documented recipe)."""

from __future__ import annotations

import logging

import structlog
from conftest import Shipped

from watchtower15 import Client
from watchtower15.integrations.logging import WatchTower15Handler


def test_a_structlog_line_reaches_the_shipper_once_and_formatted(client: Client, shipped: Shipped) -> None:
    handler = WatchTower15Handler(client, flush_interval=None, stream="orders")
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=[structlog.stdlib.add_log_level],
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, structlog.processors.KeyValueRenderer(key_order=["event", "order_id"])],
        )
    )
    root = logging.getLogger("structlog-recipe")
    root.propagate = False
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    structlog.configure(
        processors=[structlog.stdlib.add_log_level, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )
    try:
        structlog.get_logger("structlog-recipe").info("order placed", order_id=42)
        structlog.get_logger("structlog-recipe").error("order failed", order_id=43)
        report = handler.drain()
    finally:
        root.removeHandler(handler)
        structlog.reset_defaults()
    assert report.lines_sent == 2
    lines = shipped.lines()
    assert [line["message"] for line in lines] == ["event='order placed' order_id=42 level='info'", "event='order failed' order_id=43 level='error'"]
    assert [line["log_level"] for line in lines] == ["info", "error"] and {line["stream_name"] for line in lines} == {"orders"}
