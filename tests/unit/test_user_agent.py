"""C8 and C9 (Plan WT15-SDK-00014 §9): the `User-Agent` with a branch version, a framework, `app_info`, a second framework; a `Deprecation` header twice."""

from __future__ import annotations

import logging
import sys
from unittest import mock

import pytest
from conftest import FakeClock
from helpers import FakeTransport, reply, sync_sender

from watchtower15 import Client
from watchtower15._core import user_agent
from watchtower15._core.user_agent import UserAgent
from watchtower15._http import _deprecation

PY = f"python/{sys.version_info.major}.{sys.version_info.minor}"


def built(version: str, framework: tuple[str, str] | None = None, app_info: str | None = None) -> str:
    agent = UserAgent(app_info)
    if framework:
        agent.use_framework(*framework)
    with mock.patch.object(user_agent, "package_version", lambda: version):
        return agent.build()


def test_c8_the_header_names_the_sdk_python_the_framework_and_the_application() -> None:
    assert built("1.0.0") == f"watchtower15-python/1.0.0 {PY}"
    assert built("v1.2.3") == f"watchtower15-python/1.2.3 {PY}"
    assert built("dev-feature/WT15-X 1", ("django", "5.2.8"), "billing/2.4.1") == f"watchtower15-python/dev-feature-WT15-X-1 {PY} django/5.2.8 billing/2.4.1"
    assert built("1.0.0", app_info="billing/2.4.1") == f"watchtower15-python/1.0.0 {PY} billing/2.4.1"
    assert len(built("9" * 80).split(" ")[0]) == len("watchtower15-python/") + 44
    assert built("") == f"watchtower15-python/dev {PY}"


def test_c8_the_first_framework_stays_and_a_later_one_is_ignored(caplog: pytest.LogCaptureFixture) -> None:
    agent = UserAgent()
    agent.use_framework("django", "5.2.8")
    with caplog.at_level(logging.DEBUG, logger="watchtower15"):
        agent.use_framework("celery", "5.4.0")
    assert agent.build().endswith("django/5.2.8") and "celery" not in agent.build()
    assert any(r.levelno == logging.DEBUG and "celery/5.4.0 is ignored" in r.getMessage() for r in caplog.records)
    with pytest.raises(ValueError):
        agent.use_framework("Bad Name", "1")
    with pytest.raises(ValueError):
        agent.use_framework("ok", "1 2")


def test_c8_a_client_sends_its_header_with_every_request(clock: FakeClock) -> None:
    client = Client(app_info="billing/2.4.1")
    client._use_framework("flask", "3.0.0")
    assert client._user_agent.build().endswith(" flask/3.0.0 billing/2.4.1")
    script = FakeTransport(reply(200, {"data": 1}))
    sender = sync_sender(script, clock)
    sender.execute("v1", "api_key", "public.test.op", "GET", "https://rest.test/v1/x", "read")
    assert script.requests[0][2]["User-Agent"] == "watchtower15-python/test"


def test_c9_a_deprecation_header_is_one_warning_per_operation(clock: FakeClock, caplog: pytest.LogCaptureFixture) -> None:
    _deprecation.reset()
    script = FakeTransport(reply(200, {"data": 1}, {"Deprecation": "true", "Sunset": "Sat, 01 Jan 2028 00:00:00 GMT", "Link": '<https://x/y>; rel="sunset"'}))
    sender = sync_sender(script, clock)
    with caplog.at_level(logging.INFO, logger="watchtower15"):
        sender.execute("v1", "api_key", "public.old.op", "GET", "https://rest.test/v1/x", "read")
        sender.execute("v1", "api_key", "public.old.op", "GET", "https://rest.test/v1/x", "read")
        sender.execute("v1", "api_key", "public.other.op", "GET", "https://rest.test/v1/x", "read")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert [r.getMessage() for r in warnings] == [
        "WatchTower15 operation public.old.op is deprecated or has a sunset date.",
        "WatchTower15 operation public.other.op is deprecated or has a sunset date.",
    ]
    assert warnings[0].sunset == "Sat, 01 Jan 2028 00:00:00 GMT" and warnings[0].link == ['<https://x/y>; rel="sunset"']  # type: ignore[attr-defined]
    _deprecation.reset()


def test_the_package_logger_carries_a_null_handler() -> None:
    assert any(isinstance(h, logging.NullHandler) for h in logging.getLogger("watchtower15").handlers)
