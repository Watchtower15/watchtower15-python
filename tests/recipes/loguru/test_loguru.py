"""L5 (Plan WT15-SDK-00014 §9): loguru's `logger.add(WatchTower15Handler(...))` reaches the handler once per line, formatted (the documented recipe)."""

from __future__ import annotations

from conftest import Shipped
from loguru import logger

from watchtower15 import Client
from watchtower15.integrations.logging import WatchTower15Handler


def test_a_loguru_line_reaches_the_shipper_once_and_formatted(client: Client, shipped: Shipped) -> None:
    handler = WatchTower15Handler(client, flush_interval=None, stream="orders")
    logger.remove()
    sink = logger.add(handler, format="{level} {message}", level="INFO")
    try:
        logger.info("order placed {n}", n=42)
        logger.warning("order slow")
        logger.debug("not shipped")
        logger.bind(user="u-1").error("order failed")
        report = handler.drain()
    finally:
        logger.remove(sink)
    assert report.lines_sent == 3
    lines = shipped.lines()
    assert [line["message"] for line in lines] == ["INFO order placed 42", "WARNING order slow", "ERROR order failed"]
    assert [line["log_level"] for line in lines] == ["info", "warning", "error"] and {line["stream_name"] for line in lines} == {"orders"}
