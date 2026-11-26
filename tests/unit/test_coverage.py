"""G1 (Plan WT15-SDK-00014 §3.4): every operation of the pinned spec is a method on both clients (`public.me.view` as `me()`), every enum is open, and `SPEC_VERSION` is the pinned spec's.

The test reads the repository's pinned spec (`../spec/openapi-v1.json` from `python/`): in a checkout that holds only `python/`, as the public repository does, it is skipped.
The three ingest operations map to the publishers."""

from __future__ import annotations

import enum
import json
import keyword
import re
import typing
from pathlib import Path

import pytest

from watchtower15 import AsyncClient, Client
from watchtower15._generated import enums
from watchtower15._generated._operations import OPERATIONS, SPEC_VERSION

SPEC = Path(__file__).resolve().parents[3] / "spec" / "openapi-v1.json"
pytestmark = pytest.mark.skipif(not SPEC.is_file(), reason="the repository's pinned spec is not beside python/")


def snake(name: str) -> str:
    """The word-joined name; a Python keyword takes a trailing underscore (`import` is `import_`)."""
    out = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()
    return out + "_" if keyword.iskeyword(out) else out


def spec_operations() -> dict[str, dict[str, object]]:
    document = json.loads(SPEC.read_text(encoding="utf-8"))
    found: dict[str, dict[str, object]] = {}
    for path, item in document["paths"].items():
        for method, operation in item.items():
            if method in ("get", "post", "put", "patch", "delete"):
                found[operation["operationId"]] = {"method": method.upper(), "path": path}
    return found


def test_the_operation_table_is_the_pinned_specs() -> None:
    assert set(OPERATIONS) == set(spec_operations())
    for operation, row in spec_operations().items():
        assert OPERATIONS[operation]["method"] == row["method"], operation


@pytest.mark.parametrize("cls", [Client, AsyncClient])
def test_every_operation_is_a_method_of_the_client(cls: type[Client] | type[AsyncClient]) -> None:
    client = cls()
    missing: list[str] = []
    for operation in spec_operations():
        _, area, action = operation.split(".")
        if operation == "public.me.view":
            found = callable(getattr(client, "me", None))
        else:
            found = callable(getattr(getattr(client, snake(area), None), snake(action), None))
        if not found:
            missing.append(operation)
    assert missing == []


def test_every_enum_is_open_and_has_its_known_values_beside() -> None:
    aliases = {name: value for name, value in vars(enums).items() if name.endswith("Value") and name != "Value"}
    assert len(aliases) >= 50
    for name, alias in aliases.items():
        assert str in typing.get_args(alias), name  # `Literal[...] | str`: a new value never raises
        known = getattr(enums, name[: -len("Value")])
        assert issubclass(known, enum.StrEnum), name
        assert {m.value for m in known} <= set(typing.get_args(typing.get_args(alias)[0])), name


def test_spec_version_is_the_pinned_specs() -> None:
    document = json.loads(SPEC.read_text(encoding="utf-8"))
    assert SPEC_VERSION == document["info"]["version"]


@pytest.mark.parametrize("cls", [Client, AsyncClient])
def test_the_three_ingest_operations_map_to_the_publishers(cls: type[Client] | type[AsyncClient]) -> None:
    """`metricSources.ingest` is `ingest.metrics.push`, `metricSources.metricsList` is `ingest.metrics.list` and `logSources.ingest` is `ingest.logs.push`."""
    client = cls()
    assert callable(client.ingest.metrics.push) and callable(client.ingest.metrics.list) and callable(client.ingest.logs.push)
