"""The environment a client built by `from_environment()` reads (Plan WT15-SDK-00014 D6): the first non-empty value of each variable after trimming."""

from __future__ import annotations

import os
from collections.abc import Mapping

VARIABLES = {
    "api_key": "WT15_API_KEY",
    "metrics_token": "WT15_METRICS_TOKEN",
    "logs_token": "WT15_LOGS_TOKEN",
    "api_url": "WT15_API_URL",
    "ingest_url": "WT15_INGEST_URL",
}


def read(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Each variable of `VARIABLES` that is set and not blank, keyed by the client's argument name."""
    source = os.environ if environ is None else environ
    values: dict[str, str] = {}
    for argument, variable in VARIABLES.items():
        value = source.get(variable)
        if value is not None and value.strip() != "":
            values[argument] = value
    return values
