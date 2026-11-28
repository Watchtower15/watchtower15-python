#!/usr/bin/env python3
"""The published smoke (Plan WT15-SDK-00014 D26, §3.6): run in a fresh virtual environment holding `watchtower15` installed with each extra, from PyPI or from the wheel a build just wrote.

Offline: `import` of the package and every integration module, `Client()` with no credential, every `/v1` area of the IR an attribute of both clients (`me` the method `me()`,
`scans.wait_until_finished` a method), `request()` with no key raising `ConfigurationError` naming `WT15_API_KEY`, and `python -m watchtower15 --version`. Only when `WT15_API_KEY` is set (the
recipe passes the key from an env file by name): a read-only walk of the default `api_url`, statuses and counts only. The IR is read from the file `WT15_SMOKE_IR` names: the package's operation
table is internal. Nothing here names a private host or path."""

from __future__ import annotations

import importlib
import json
import keyword
import os
import subprocess
import sys

MODULES = (
    "watchtower15",
    "watchtower15.errors",
    "watchtower15.types",
    "watchtower15.metrics",
    "watchtower15.logs",
    "watchtower15.testing",
    "watchtower15.integrations.logging",
    "watchtower15.integrations.django",
    "watchtower15.integrations.fastapi",
    "watchtower15.integrations.flask",
    "watchtower15.integrations.celery",
)


def ok(text: str) -> None:
    print(f"ok   {text}")


def fail(text: str) -> None:
    print(f"FAIL {text}")
    raise SystemExit(1)


def read_ir() -> dict[str, object]:
    path = os.environ.get("WT15_SMOKE_IR", "")
    if path == "":
        fail("WT15_SMOKE_IR is not set: the smoke reads the IR from the file the recipe names there")
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        fail(f"WT15_SMOKE_IR ({path}) cannot be read: the smoke needs the IR")
    raise SystemExit(1)


def snake(words: list[str]) -> str:
    name = "_".join(words)
    return name + "_" if keyword.iskeyword(name) else name


def main() -> None:
    ir = read_ir()
    for module in MODULES:
        importlib.import_module(module)
    ok(f"import of {len(MODULES)} modules")
    import watchtower15
    from watchtower15 import AsyncClient, Client, ConfigurationError

    saved = os.environ.pop("WT15_API_KEY", None)
    try:
        client, async_client = Client(), AsyncClient()
        ok("new Client() builds")
        areas: dict[str, list[str]] = {}
        for op in ir["operations"]:  # type: ignore[attr-defined]
            if op["document"] == "v1":
                areas.setdefault(snake(op["area_words"]), []).append(snake(op["action_words"]))
        total = 0
        for area, actions in sorted(areas.items()):
            for who, c in (("Client", client), ("AsyncClient", async_client)):
                if area == "me":
                    if not callable(getattr(c, "me", None)):
                        fail(f"{who} has no me() method")
                    continue
                service = getattr(c, area, None)
                missing = [a for a in actions if not callable(getattr(service, a, None))]
                if service is None or missing:
                    fail(f"{who}.{area} lacks {missing or 'the area'}")
            total += len(actions)
            ok(f"area {area} ({len(actions)} operations)")
        if not callable(getattr(client.scans, "wait_until_finished", None)) or not callable(getattr(async_client.scans, "wait_until_finished", None)):
            fail("scans.wait_until_finished is not a method")
        ok(f"{total} operations in {len(areas)} areas, on both clients")
        try:
            client.request("GET", "/me")
            fail("request() with no key did not refuse")
        except ConfigurationError as error:
            if "WT15_API_KEY" not in str(error):
                fail("request() with no key refused without naming WT15_API_KEY")
        ok("request() with no key raises ConfigurationError naming WT15_API_KEY")
    finally:
        if saved is not None:
            os.environ["WT15_API_KEY"] = saved
    version = subprocess.run([sys.executable, "-m", "watchtower15", "--version"], capture_output=True, text=True, check=False)
    if version.returncode != 0 or not version.stdout.startswith("watchtower15-python/"):
        fail(f"python -m watchtower15 --version answered {version.returncode}")
    ok(f"python -m watchtower15 --version: {version.stdout.splitlines()[0]}")
    print(f"smoke: offline checks passed ({watchtower15.__version__})")
    if saved is None:
        print("smoke: passed")
        return
    live = Client(api_key=saved)
    me = live.with_raw_response.me()
    ok(f"me(): HTTP {me.status_code}")
    count = 0
    for op in ir["operations"]:  # type: ignore[attr-defined]
        if op["document"] == "v1" and op["method"] == "GET" and op["paged"] and not op["path_params"] and not any(q.get("required") for q in op["query_params"]):
            page = getattr(getattr(live, snake(op["area_words"])), snake(op["action_words"]))(limit=1)
            ok(f"{op['id']}: {len(page.data)} row(s)")
            count += 1
    ok(f"{count} list operations read at limit=1")
    seen = 0
    for _server in live.servers.list(limit=1):
        seen += 1
        if seen == 3:
            break
    ok(f"iterating servers.list(limit=1) gave {seen} item(s)")
    ok(f"request('GET', '/me'): {'data' in live.request('GET', '/me')}")
    print("smoke: passed")


if __name__ == "__main__":
    main()
