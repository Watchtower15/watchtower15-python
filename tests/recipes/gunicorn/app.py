"""The recipe's WSGI app (Plan WT15-SDK-00014 F6): a client and an aggregator built at import, in the master (`preload_app`), and a `me()` made at import against a stub; each request makes its own."""

from __future__ import annotations

import json
import os
import zlib
from collections.abc import Callable, Iterable
from typing import Any

from watchtower15 import Client
from watchtower15.metrics import Aggregator

STUB = os.environ["WT15_TEST_STUB"]


def _api_key() -> str:
    body = "a" * 64
    number = zlib.crc32(body.encode())
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    out = ""
    while number > 0:
        out = chars[number % 62] + out
        number //= 62
    return "wt15ak_" + body + out.rjust(6, "0")


client = Client(api_key=_api_key(), metrics_token="wt15ms_" + "b" * 64, api_url=f"{STUB}/v1", ingest_url=STUB)
client.me()  # at import, in the master: the parent's pool now holds a keep-alive connection
aggregator = Aggregator(client, allow_list={"jobs.done": "count"}, flush_interval=None)
MASTER_PID = os.getpid()
MASTER_INSTANCE = aggregator.instance_id


def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
    client.me()  # this worker's own request, on this worker's own connection
    payload = json.dumps({"pid": os.getpid(), "instance": aggregator.instance_id, "master_pid": MASTER_PID, "master_instance": MASTER_INSTANCE}).encode()
    start_response("200 OK", [("Content-Type", "application/json"), ("Content-Length", str(len(payload)))])
    return [payload]
