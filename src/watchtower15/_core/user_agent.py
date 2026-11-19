"""The `User-Agent` of every request (Plan WT15-SDK-00014 D7): `watchtower15-python/<version> python/<major.minor>[ <framework>/<version>][ <app_info>]`.

The framework is set once by an integration (`use_framework()`, internal): the first stays and a later call is ignored, since the header carries one framework and a Django
project's Celery worker loads both integrations."""

from __future__ import annotations

import logging
import re
import sys
from importlib.metadata import PackageNotFoundError, version

_UNSAFE = re.compile(r"[^0-9A-Za-z.+-]")
_FRAMEWORK_NAME = re.compile(r"[a-z0-9-]+")
_FRAMEWORK_VERSION = re.compile(r"[0-9A-Za-z.+-]+")
_LOG = logging.getLogger("watchtower15")


def package_version() -> str:
    """The installed distribution's version, `dev` when it is not installed."""
    try:
        return version("watchtower15")
    except PackageNotFoundError:
        return "dev"


class UserAgent:
    """One client's identifier."""

    def __init__(self, app_info: str | None = None) -> None:
        self._app_info = app_info
        self._framework: str | None = None
        self._built: str | None = None

    def use_framework(self, name: str, framework_version: str) -> None:
        """Name the framework the client runs under; a second call is ignored (a DEBUG line on the `watchtower15` logger)."""
        if _FRAMEWORK_NAME.fullmatch(name) is None or _FRAMEWORK_VERSION.fullmatch(framework_version) is None:
            raise ValueError("The framework name or version has an invalid form.")
        if self._framework is not None:
            _LOG.debug("watchtower15: the framework is already %s; %s/%s is ignored", self._framework, name, framework_version)
            return
        self._framework = f"{name}/{framework_version}"
        self._built = None

    def build(self) -> str:
        """The header: the version with a leading `v` removed, any character outside `[0-9A-Za-z.+-]` made `-`, cut to 44."""
        if self._built is None:
            raw = package_version()
            raw = raw[1:] if raw.startswith("v") else raw
            header = f"watchtower15-python/{_UNSAFE.sub('-', raw)[:44] or 'dev'} python/{sys.version_info.major}.{sys.version_info.minor}"
            if self._framework:
                header += " " + self._framework
            if self._app_info:
                header += " " + self._app_info
            self._built = header
        return self._built
