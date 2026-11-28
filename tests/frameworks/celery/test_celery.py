"""F4 and F5 for Celery (Plan WT15-SDK-00014 §9): `install()` and the worker lifecycle, a Django project's worker loading both integrations, and Django's aggregator with a bad API key. The signals
a prefork worker sends are sent by hand; the real pool's `fork` is M7's and the gunicorn recipe's."""

from __future__ import annotations

import logging
import zlib

import celery
import httpx2
import pytest
from celery import Celery
from celery.signals import task_postrun, worker_process_init, worker_process_shutdown, worker_shutdown
from conftest import Wire

from watchtower15 import Client, ConfigurationError
from watchtower15._core import user_agent
from watchtower15.integrations.celery import install
from watchtower15.integrations.logging import WatchTower15Handler
from watchtower15.metrics import Aggregator

METRICS_TOKEN = "wt15ms_" + "b" * 64
LOGS_TOKEN = "wt15ls_" + "c" * 64


def api_key() -> str:
    body = "a" * 64
    number = zlib.crc32(body.encode())
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    out = ""
    while number > 0:
        out = chars[number % 62] + out
        number //= 62
    return "wt15ak_" + body + out.rjust(6, "0")


def aggregator(wire: Wire, **kwargs: object) -> Aggregator:
    http = httpx2.Client(transport=httpx2.MockTransport(wire.handler))
    return Aggregator(Client(metrics_token=METRICS_TOKEN, http_client=http), allow_list={"jobs.done": "count"}, flush_interval=None, **kwargs)  # type: ignore[arg-type]


def test_f4_a_worker_process_is_reinitialised_and_names_celery(wire: Wire) -> None:
    agg = aggregator(wire)
    agg.increment("jobs.done", 3)
    before = agg.instance_id
    installation = install(Celery("t"), aggregator=agg)
    try:
        worker_process_init.send(sender=None)
        assert agg.instance_id != before and agg._store.read(0) == ({}, {})  # a new instance id, empty buckets
        assert user_agent.UserAgent().build().endswith(f" celery/{celery.__version__}")
    finally:
        installation.uninstall()


def test_f4_a_final_flush_runs_at_worker_process_shutdown_and_worker_shutdown(wire: Wire) -> None:
    agg = aggregator(wire)
    installation = install(Celery("t"), aggregator=agg)
    try:
        agg.increment("jobs.done", 2)
        worker_process_shutdown.send(sender=None, pid=1, exitcode=0)
        assert len(wire.requests) == 1 and wire.requests[0]["body"]["points"][0]["metric"] == "jobs.done"
        agg.increment("jobs.done", 5)
        worker_shutdown.send(sender=None)
        assert len(wire.requests) == 2
    finally:
        installation.uninstall()


def test_f4_nothing_is_flushed_per_task_unless_asked_and_a_handler_is_drained(wire: Wire) -> None:
    agg = aggregator(wire)
    handler = WatchTower15Handler(Client(logs_token=LOGS_TOKEN, http_client=httpx2.Client(transport=httpx2.MockTransport(wire.handler))), flush_interval=None)
    quiet = install(Celery("t"), aggregator=agg, handler=handler)
    try:
        agg.increment("jobs.done")
        task_postrun.send(sender=None)
        assert wire.requests == []
    finally:
        quiet.uninstall()
    busy = install(Celery("t"), aggregator=agg, handler=handler, flush="per_task")
    logger = logging.getLogger("celery-test")
    logger.propagate = False
    logger.addHandler(handler)
    try:
        logger.warning("task line")
        task_postrun.send(sender=None)
        paths = [r["path"] for r in wire.requests]
        assert "/api/metric-sources/ingest" in paths
    finally:
        logger.removeHandler(handler)
        busy.uninstall()
    with pytest.raises(ConfigurationError, match="per_task"):
        install(Celery("t"), flush="sometimes")


def test_f4_a_django_projects_worker_loading_both_integrations_keeps_django_in_the_user_agent(wire: Wire) -> None:
    django = pytest.importorskip("django")
    from django.conf import settings

    if not settings.configured:
        settings.configure(SECRET_KEY="t", INSTALLED_APPS=["watchtower15.integrations.django"], WATCHTOWER15={"metrics_token": METRICS_TOKEN, "metrics": {"allow_list": {"jobs.done": "count"}}})
        django.setup()
    user_agent.reset_framework()
    user_agent.set_framework("django", django.get_version())  # Django's ready() comes first in such a worker
    installation = install(Celery("t"))
    try:
        worker_process_init.send(sender=None)  # no error; celery/<version> is ignored: the first framework stays
        built = user_agent.UserAgent().build()
        assert built.endswith(f" django/{django.get_version()}") and "celery/" not in built
    finally:
        installation.uninstall()


def test_f5_celery_is_given_djangos_aggregator_and_flushes_it_at_worker_process_shutdown(wire: Wire, monkeypatch: pytest.MonkeyPatch) -> None:
    django = pytest.importorskip("django")
    from functools import partial

    from django.conf import settings
    from django.test import override_settings

    from watchtower15.integrations import django as wt15
    from watchtower15.integrations.django import _shared

    if not settings.configured:
        settings.configure(SECRET_KEY="t", INSTALLED_APPS=["watchtower15.integrations.django"], WATCHTOWER15={})
        django.setup()
    monkeypatch.setattr(_shared, "Client", partial(Client, http_client=httpx2.Client(transport=httpx2.MockTransport(wire.handler))))
    wt15.reset()
    with override_settings(WATCHTOWER15={"api_key": "wt15ak_bad", "metrics_token": METRICS_TOKEN, "metrics": {"allow_list": {"jobs.done": "count"}}}):
        with pytest.raises(ConfigurationError, match="api_key"):
            wt15.client()
        agg = wt15.aggregator()
        installation = install(Celery("t"), aggregator=agg)
        try:
            agg.increment("jobs.done", 4)
            worker_process_shutdown.send(sender=None, pid=1, exitcode=0)
            assert wire.requests and wire.requests[0]["body"]["points"][0]["value"] == 4
        finally:
            installation.uninstall()
            wt15.reset()
