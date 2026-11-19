"""M7 and M8 (Plan WT15-SDK-00014 §9): `fork`, the flusher thread, `close()` with a hung transport and `atexit`."""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from collections.abc import Callable
from typing import Any
from unittest import mock

import httpx2
import pytest
from conftest import API_KEY, METRICS_TOKEN, FakeClock

import watchtower15
from watchtower15 import Client
from watchtower15._core import _fork
from watchtower15.metrics import Aggregator

T0 = 1_798_761_600.0
OK = {"status": "success", "data": {"accepted": True, "points": 1, "rejected": {}}}
pytestmark = [
    pytest.mark.skipif(not hasattr(os, "fork"), reason="the platform has no fork"),
    pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning"),
]
LOOPBACK = {"api_url": "http://127.0.0.1:9/v1", "ingest_url": "http://127.0.0.1:9"}  # a default transport must reach nothing real: a closed loopback port


def in_child(work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Run `work` in a forked child and return what it reports; a child that hangs is killed after 15 s."""
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        status = 0
        try:
            signal.alarm(15)
            out = work()
        except BaseException as error:  # noqa: BLE001 -- the child reports whatever happened
            out = {"error": repr(error)}
            status = 1
        os.write(write, json.dumps(out).encode())
        os._exit(status)
    os.close(write)
    data = b""
    while chunk := os.read(read, 65536):
        data += chunk
    os.close(read)
    os.waitpid(pid, 0)
    return json.loads(data)


def test_m7_a_forked_child_starts_clean_and_the_parent_is_unchanged(clock: FakeClock) -> None:
    clock.current = T0 + 10
    client = Client(api_key=API_KEY, metrics_token=METRICS_TOKEN, _clock=clock, **LOOPBACK)
    agg = Aggregator(client, flush_interval=60.0)
    agg.increment("orders.count", 5)
    assert agg._thread is not None and agg._thread.name == "watchtower15-metrics"
    parent_instance = agg.instance_id
    parent_http = client._sender._transport._client  # type: ignore[attr-defined]
    parent_lock = client._secrets._provider_lock
    parent_store_lock = agg._store.lock
    parent_http_id = id(parent_http)

    def child() -> dict[str, Any]:
        counts, levels = agg._store.read(int(T0) // 60)
        http = client._sender._transport._client  # type: ignore[attr-defined]
        agg.increment("orders.count", 1)
        return {
            "instance_changed": agg.instance_id != parent_instance,
            "empty": counts == {} and levels == {},
            "no_thread": agg._thread is not None and agg._thread.name == "watchtower15-metrics" and agg._thread.is_alive(),  # started again by the increment above
            "http_renewed": http is not parent_http and id(http) != parent_http_id,
            "secrets_lock_new": client._secrets._provider_lock is not parent_lock,
            "store_lock_new": agg._store.lock is not parent_store_lock,
            "counts_after": agg._store.read(int(T0) // 60)[0],
        }

    seen = in_child(child)
    assert seen["instance_changed"] and seen["empty"] and seen["http_renewed"] and seen["secrets_lock_new"] and seen["store_lock_new"]
    assert seen["no_thread"] is True and seen["counts_after"] == {"orders.count": 1}
    assert agg.instance_id == parent_instance and agg._store.read(int(T0) // 60)[0] == {"orders.count": 5}  # the parent's counts stay the parent's to send
    assert client._sender._transport._client is parent_http and not parent_http.is_closed  # type: ignore[attr-defined]
    agg._stop.set()


def test_m7_the_child_has_no_thread_until_its_first_increment(clock: FakeClock) -> None:
    clock.current = T0 + 10
    agg = Aggregator(Client(api_key=API_KEY, metrics_token=METRICS_TOKEN, _clock=clock, **LOOPBACK), flush_interval=60.0)
    agg.increment("orders.count")

    def child() -> dict[str, Any]:
        before = agg._thread
        agg.increment("orders.count")
        return {"none_before": before is None, "started": agg._thread is not None and agg._thread.is_alive()}

    assert in_child(child) == {"none_before": True, "started": True}
    agg._stop.set()


def test_m7_reinit_after_fork_by_hand_does_the_same(clock: FakeClock) -> None:
    clock.current = T0 + 10
    agg = Aggregator(Client(api_key=API_KEY, metrics_token=METRICS_TOKEN, _clock=clock, **LOOPBACK), flush_interval=60.0)
    agg.increment("orders.count", 2)
    old = agg.instance_id
    old_lock = agg._store.lock
    watchtower15.reinit_after_fork()
    assert agg.instance_id != old and agg._store.lock is not old_lock and agg._store.read(int(T0) // 60) == ({}, {}) and agg._thread is None


def test_m7_a_fork_while_the_parents_flusher_is_inside_a_slow_callable_does_not_block_the_child(clock: FakeClock) -> None:
    release = threading.Event()
    entered = threading.Event()
    parent_pid = os.getpid()

    def slow_token() -> str:
        if os.getpid() == parent_pid:
            entered.set()
            release.wait(20)
        return METRICS_TOKEN

    client = Client(api_key=API_KEY, metrics_token=slow_token, _clock=clock, **LOOPBACK)
    parent_lock = client._secrets._provider_lock
    holder = threading.Thread(target=client._metrics_token_hash, daemon=True)
    holder.start()
    assert entered.wait(5) and parent_lock.locked()

    def child() -> dict[str, Any]:
        started = time.monotonic()
        digest = client._metrics_token_hash()  # calls the callable itself, without waiting on the parent's call
        return {"lock_new": client._secrets._provider_lock is not parent_lock, "seconds": time.monotonic() - started, "ok": len(digest) == 64}

    seen = in_child(child)
    release.set()
    holder.join(5)
    assert seen["lock_new"] and seen["ok"] and seen["seconds"] < 5


def test_m7_every_registered_object_renews_its_lock_in_the_child(clock: FakeClock) -> None:
    client = Client(api_key=API_KEY, metrics_token=METRICS_TOKEN, _clock=clock, **LOOPBACK)
    agg = Aggregator(client, flush_interval=None)
    assert client._secrets in _fork.registered() and agg in _fork.registered() and client._sender._transport in _fork.registered()  # type: ignore[attr-defined]
    locks = [agg._flusher._run_lock, agg._store.lock, client._secrets._provider_lock]

    def child() -> dict[str, Any]:
        return {"all_new": all(a is not b for a, b in zip(locks, [agg._flusher._run_lock, agg._store.lock, client._secrets._provider_lock], strict=True))}

    assert in_child(child) == {"all_new": True}


def threads() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith("watchtower15-metrics")]


def test_m8_no_thread_at_construction_nor_ever_with_no_flush_interval(clock: FakeClock) -> None:
    clock.current = T0 + 10
    client = Client(api_key=API_KEY, metrics_token=METRICS_TOKEN, _clock=clock, **LOOPBACK)
    before = threads()
    agg = Aggregator(client, flush_interval=60.0)
    assert threads() == before  # not at construction
    none = Aggregator(client, flush_interval=None)
    none.increment("orders.count")
    none.gauge("queue.depth", 1)
    assert threads() == before and none._thread is None  # never with flush_interval=None
    agg.increment("orders.count")
    assert len(threads()) == len(before) + 1  # started at the first increment, a daemon
    assert agg._thread is not None and agg._thread.daemon
    agg.close(timeout=2)
    assert not (agg._thread and agg._thread.is_alive())


def test_m8_close_with_a_hung_transport_returns_at_its_timeout_with_what_was_sent(clock: FakeClock) -> None:
    clock.current = T0 + 10
    hang = threading.Event()
    calls: list[int] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(1)
        hang.wait(30)
        return httpx2.Response(200, json=OK)

    client = Client(api_key=API_KEY, metrics_token=METRICS_TOKEN, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock)
    agg = Aggregator(client, flush_interval=None)
    agg.increment("orders.count", 3)
    started = time.monotonic()
    report = agg.close(timeout=0.4)
    assert time.monotonic() - started < 5 and report.stop_reason == "max_requests" and report.buckets_sent == 0 and report.requests == 1 and len(calls) == 1
    hang.set()


def test_m8_atexit_runs_one_final_flush(clock: FakeClock) -> None:
    clock.current = T0 + 10
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=OK)

    client = Client(api_key=API_KEY, metrics_token=METRICS_TOKEN, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)), _clock=clock)
    agg = Aggregator(client, flush_interval=None)
    with mock.patch("atexit.register") as register:
        agg.increment("orders.count", 2)
        agg.increment("orders.count", 2)
    assert register.call_count == 1  # registered once, at first use
    hook, args = register.call_args.args[0], register.call_args.args[1:]
    hook(*args)
    assert len(seen) == 1
