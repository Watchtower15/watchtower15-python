"""The version: the installed distribution's, which is the manifest's (Plan WT15-SDK-00014 D2)."""

import re
import tomllib
from pathlib import Path

import watchtower15


def test_the_version_is_the_manifests() -> None:
    manifest = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
    assert watchtower15.__version__ == manifest["project"]["version"]


def test_the_version_is_x_y_z() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", watchtower15.__version__)
