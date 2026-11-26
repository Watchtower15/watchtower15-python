"""The live suite's shared pieces (Plan WT15-SDK-00014 §3.6): the clients on the stack's CA, the IR the recipe names, and the busy helper.
It runs only through `make sdk-integration-tests LANG=python`, which mints the credentials this reads from the environment and revokes them afterwards.
It reads every URL from its environment and names no private host or path."""

from __future__ import annotations

import json
import os
import ssl
import sys
import time
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from watchtower15 import Client

RUN = os.environ.get("WT15_IT_RUN", "local")
ZERO = "00000000-0000-4000-8000-000000000000"
LISTS = {
    "server_uuid": "servers",
    "domain_uuid": "domains",
    "service_uuid": "services",
    "incident_uuid": "incidents",
    "custom_metric_uuid": "custom_metrics",
    "database_uuid": "databases",
    "server_profile_uuid": "server_profiles",
    "metric_source_uuid": "metric_sources",
    "log_source_uuid": "log_sources",
    "tag_group_uuid": "tag_groups",
}


def env(name: str) -> str:
    value = os.environ.get(name, "")
    if value == "":
        raise RuntimeError(f"{name} is not set: this suite runs only through make sdk-integration-tests LANG=python.")
    return value


def tls() -> ssl.SSLContext:
    """TLS is verified: the stack's mkcert root CA, the file `WT15_IT_CA_FILE` names, is loaded into the context the injected client verifies with."""
    return ssl.create_default_context(cafile=env("WT15_IT_CA_FILE"))


@pytest.fixture(scope="session")
def client() -> Iterator[Client]:
    http = httpx2.Client(verify=tls(), follow_redirects=False)
    yield Client.from_environment(http_client=http)
    http.close()


@pytest.fixture(scope="session")
def narrow() -> Iterator[Client]:
    http = httpx2.Client(verify=tls(), follow_redirects=False)
    yield Client.from_environment(api_key=env("WT15_IT_NARROW_API_KEY"), http_client=http)
    http.close()


@pytest.fixture
def async_http() -> httpx2.AsyncClient:
    """The async client's connection pool: the test closes it inside its own event loop."""
    return httpx2.AsyncClient(verify=tls(), follow_redirects=False)


@pytest.fixture(scope="session")
def ir() -> dict[str, Any]:
    """The IR from the file the recipe names in `WT15_IT_IR`: the package's operation table is internal and holds no `required` flag and no enum."""
    file = os.environ.get("WT15_IT_IR", "")
    if file == "":
        raise RuntimeError("WT15_IT_IR is not set: V2 reads the IR from the file the recipe names there.")
    try:
        return json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError(f"WT15_IT_IR ({file}) cannot be read: V2 needs the IR.") from None


def busy(case: str, push: Callable[[], Any]) -> Any:
    """The busy helper (WT15-GEN-00082's D-OFT7 rule): a push that creates a key takes the organisation row `FOR UPDATE NOWAIT`, and while another transaction holds it the key is refused
    `metric_create_busy` at once, by design. Push again under the same caller key while it is above 0, at most 30 pushes 2 s apart."""
    last: Any = None
    for n in range(1, 31):
        last = push()
        if last.rejected.get("metric_create_busy", 0) == 0:
            if n > 1:
                print(f"{case}: metric_create_busy on {n - 1} push(es), sent again", file=sys.stderr)
            return last
        time.sleep(2)
    raise AssertionError(f"{case}: metric_create_busy on 30 pushes; the last rejected {last.rejected}")


async def busy_async(case: str, push: Callable[[], Awaitable[Any]]) -> Any:
    """The busy helper's async form."""
    import asyncio

    last: Any = None
    for n in range(1, 31):
        last = await push()
        if last.rejected.get("metric_create_busy", 0) == 0:
            if n > 1:
                print(f"{case}: metric_create_busy on {n - 1} push(es), sent again", file=sys.stderr)
            return last
        await asyncio.sleep(2)
    raise AssertionError(f"{case}: metric_create_busy on 30 pushes; the last rejected {last.rejected}")


def until(attempt: Callable[[], Any], ok: Callable[[Any], bool], tries: int = 15, pause: float = 2.0) -> Any:
    last = attempt()
    for _ in range(1, tries):
        if ok(last):
            break
        time.sleep(pause)
        last = attempt()
    return last
