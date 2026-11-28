"""The test project's views: a sync one and an async one, each counting through the shared aggregator and logging a line."""

from __future__ import annotations

import logging
import threading
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.urls import path

from watchtower15.integrations import django as wt15

LOOP_THREADS: list[int] = []


def sync_view(request: HttpRequest) -> HttpResponse:
    wt15.aggregator().increment("orders.count")
    logging.getLogger("app").warning("sync view")
    return HttpResponse("sync")


async def async_view(request: HttpRequest) -> HttpResponse:
    LOOP_THREADS.append(threading.get_ident())
    wt15.aggregator().increment("orders.count")
    logging.getLogger("app").warning("async view")
    return HttpResponse("async")


urlpatterns: list[Any] = [path("sync/", sync_view), path("async/", async_view)]
