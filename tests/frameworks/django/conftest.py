"""A bare Django project for the integration's tests: the app installed, the middleware in the chain, two views."""

from __future__ import annotations

import socket
from typing import Any

import pytest


def pytest_configure() -> None:
    import django
    from django.conf import settings

    if not settings.configured:
        settings.configure(
            SECRET_KEY="tests",
            DEBUG=False,
            ALLOWED_HOSTS=["*"],
            INSTALLED_APPS=["watchtower15.integrations.django"],
            MIDDLEWARE=["watchtower15.integrations.django.WatchTower15Middleware"],
            ROOT_URLCONF="urls",
            USE_TZ=True,
            WATCHTOWER15={},
        )
        django.setup()


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    real = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"a test tried to connect to {address!r}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
