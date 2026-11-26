"""`python -m watchtower15 test` and the console script `watchtower15 test` (Plan WT15-SDK-00014 D23): checks what is configured, reads only the process environment, never a `.env` file.

    test                  the API key with `me()`, the metrics token with `ingest.metrics.list()`, the logs token by its format only, and the clock skew from `Date`
    test --reachability   needs no credential: an unauthenticated `GET <api_url>/me` and `GET` on the metric ingest URL
    test --json           the verdicts as JSON
    --version             the `User-Agent` and the spec's `info.version`

Exit 0 (every check passed), 1 (a check failed), 2 (nothing configured, a malformed variable, or a bad option)."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping, Sequence
from email.utils import parsedate_to_datetime
from typing import IO, Any
from urllib.parse import urlsplit

from watchtower15._client import Client
from watchtower15._clock import Clock, SystemClock
from watchtower15._core import environment
from watchtower15._core.credentials import CredentialFormat
from watchtower15._core.user_agent import UserAgent
from watchtower15._generated._operations import SPEC_VERSION
from watchtower15._http import _mapper
from watchtower15._http._policy import DEFAULT_API_URL, DEFAULT_INGEST_URL
from watchtower15.errors import APIConnectionError, APIError, ConfigurationError, UnexpectedResponseError

CREDENTIALS = (("WT15_API_KEY", "api_key"), ("WT15_METRICS_TOKEN", "metrics_token"), ("WT15_LOGS_TOKEN", "logs_token"))
USAGE = "Usage: watchtower15 test [--reachability] [--json]\n       watchtower15 --version"
Check = dict[str, str]


class _Run:
    def __init__(self, environ: Mapping[str, str], out: IO[str], err: IO[str], http_client: Any | None, clock: Clock) -> None:
        self.environ = environ
        self.out = out
        self.err = err
        self.http_client = http_client
        self.clock = clock

    def say(self, line: str) -> None:
        self.out.write(line + "\n")

    def complain(self, line: str) -> None:
        self.err.write(line + "\n")

    def run(self, argv: Sequence[str]) -> int:
        command = argv[0] if argv else "help"
        flags = list(argv[1:])
        if command == "--version":
            self.say(UserAgent().build())
            self.say(f"spec {SPEC_VERSION}")
            return 0
        if command != "test":
            self.complain(USAGE)
            return 0 if command in ("help", "--help") else 2
        for flag in flags:
            if flag not in ("--reachability", "--json"):
                self.complain(f"Unknown option {flag}")
                return 2
        as_json = "--json" in flags
        return self.reachability(as_json) if "--reachability" in flags else self.test(as_json)

    def test(self, as_json: bool) -> int:
        configured: set[str] = set()
        for variable, kind in CREDENTIALS:
            value = self.environ.get(variable, "").strip()
            if value == "":
                continue
            valid = {"api_key": CredentialFormat.is_api_key, "metrics_token": CredentialFormat.is_metrics_token}.get(kind, CredentialFormat.is_logs_token)(value)
            if not valid:
                actual = CredentialFormat.kind_of(value)
                if actual is not None and actual != kind:
                    why = f"this is {CredentialFormat.describe(value)}: pass it as `{CredentialFormat.parameter_for(actual)}`"
                else:
                    why = f"`{CredentialFormat.mask(value)}` is not the shape of this credential"
                self.complain(f"{variable} is malformed: {why}.")
                return 2
            configured.add(kind)
        if not configured:
            self.complain(
                "Nothing is configured. Set WT15_API_KEY, WT15_METRICS_TOKEN or WT15_LOGS_TOKEN. "
                "This command reads only the process environment, never an application's .env file, so export the variables first."
            )
            return 2
        try:
            values = environment.read(self.environ)
            client = Client(
                api_key=values.get("api_key"),
                metrics_token=values.get("metrics_token"),
                logs_token=values.get("logs_token"),
                api_url=values.get("api_url", DEFAULT_API_URL),
                ingest_url=values.get("ingest_url", DEFAULT_INGEST_URL),
                http_client=self.http_client,
            )
        except ConfigurationError as error:
            self.complain(str(error))
            return 2
        checks: list[Check] = []
        if "api_key" in configured:
            checks.append(self.check("api_key", "API key", lambda: self.api_key_text(client)))
        if "metrics_token" in configured:
            checks.append(self.check("metrics_token", "Metrics token", lambda: self.metrics_text(client)))
        if "logs_token" in configured:
            checks.append(
                {
                    "name": "logs_token",
                    "label": "Logs token",
                    "status": "not_checked_remotely",
                    "text": "format valid; not checked remotely: log ingest has no read-only call, and a test push would store a line and mark the source as receiving",
                }
            )
        ok = all(c["status"] in ("ok", "not_checked_remotely") for c in checks)
        self.report(checks, as_json, ok)
        return 0 if ok else 1

    def api_key_text(self, client: Client) -> tuple[str, Mapping[str, str]]:
        raw = client.with_raw_response.me()
        me = raw.parse()
        expires = me.key.expires_at.strftime("%Y-%m-%d") if me.key.expires_at else "never"
        return f'key "{me.key.name}", scopes [{", ".join(me.key.scopes)}], organisation "{me.organisation.name}", expires {expires}', raw.headers

    def metrics_text(self, client: Client) -> tuple[str, Mapping[str, str]]:
        listing = client.ingest.metrics.list()
        by_status: dict[str, int] = {}
        for metric in listing.metrics:
            by_status[metric.status] = by_status.get(metric.status, 0) + 1
        parts = [f"{n} {status}" for status, n in sorted(by_status.items())]
        text = f"metrics: {', '.join(parts) if parts else 'none'}; {listing.used if listing.used is not None else '?'} of {listing.max_metrics if listing.max_metrics is not None else '?'} used"
        return text, listing.response.headers if listing.response is not None else {}

    def check(self, name: str, label: str, call: Callable[[], tuple[str, Mapping[str, str]]]) -> Check:
        try:
            text, headers = call()
            skew = self.skew(headers)
            return {"name": name, "label": label, "status": "ok", "text": text + (f"; clock skew {skew} s" if skew is not None else "")}
        except APIConnectionError as error:
            return {"name": name, "label": label, "status": "not_reached", "text": f"not reached ({error.reason}): {error}"}
        except UnexpectedResponseError as error:
            ray = f", CF-Ray {error.cf_ray}" if error.cf_ray else ""
            return {"name": name, "label": label, "status": "proxy", "text": f"an edge or proxy answered ({error.status if error.status is not None else '?'}{ray})"}
        except APIError as error:
            code = f" {error.code}" if error.code else ""
            request = f", request {error.request_id}" if error.request_id else ""
            return {"name": name, "label": label, "status": "refused", "text": f"refused by WatchTower15 ({error.status if error.status is not None else '?'}){code}{request}"}
        except Exception as error:  # noqa: BLE001 -- a check never crashes the command
            return {"name": name, "label": label, "status": "failed", "text": f"failed: {type(error).__name__}"}

    def skew(self, headers: Mapping[str, str]) -> int | None:
        date = headers.get("date")
        if not date:
            return None
        try:
            return abs(int(self.clock.now() - parsedate_to_datetime(date).timestamp()))
        except (TypeError, ValueError):
            return None

    def reachability(self, as_json: bool) -> int:
        values = environment.read(self.environ)
        try:
            client = Client(api_url=values.get("api_url", DEFAULT_API_URL), ingest_url=values.get("ingest_url", DEFAULT_INGEST_URL), http_client=self.http_client)
        except ConfigurationError as error:
            self.complain(f"A URL variable is malformed: {error}")
            return 2
        targets = (("api", "API", client._options.api_url + "/me"), ("ingest", "Ingest", client._options.ingest_url + "/api/metric-sources/ingest"))  # pyright: ignore[reportPrivateUsage] -- the CLI is the SDK's own
        checks: list[Check] = []
        ok = True
        for name, label, url in targets:
            host = urlsplit(url).hostname or ""
            try:
                response = client._probe(url)  # pyright: ignore[reportPrivateUsage] -- the CLI is the SDK's own
            except APIConnectionError as error:
                ok = False
                checks.append({"name": name, "label": label, "status": "not_reached", "text": f"not reached ({error.reason}): {host}"})
                continue
            body = _mapper.decode_object(response.body)
            if response.status_code in (401, 403) and body is not None:
                checks.append({"name": name, "label": label, "status": "ok", "text": f"reached WatchTower15 ({host}, HTTP {response.status_code})"})
            else:
                ok = False
                ray = response.headers.get("cf-ray", "")
                kind = response.headers.get("content-type") or "no content type"
                checks.append({"name": name, "label": label, "status": "proxy", "text": f"an edge or proxy answered ({host}, HTTP {response.status_code}, {kind}{', CF-Ray ' + ray if ray else ''})"})
        self.report(checks, as_json, ok)
        return 0 if ok else 1

    def report(self, checks: list[Check], as_json: bool, ok: bool) -> None:
        if as_json:
            self.say(json.dumps({"ok": ok, "checks": checks}, separators=(",", ":")))
            return
        for check in checks:
            mark = "ok  " if check["status"] == "ok" else ("note" if check["status"] == "not_checked_remotely" else "FAIL")
            self.say(f"[{mark}] {check['label']}: {check['text']}")
        self.say("All checks passed." if ok else "A check failed.")


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    stdout: IO[str] | None = None,
    stderr: IO[str] | None = None,
    http_client: Any | None = None,
    clock: Clock | None = None,
) -> int:
    """Run the command line; returns the exit code (0, 1 or 2)."""
    import os

    run = _Run(os.environ if environ is None else environ, stdout or sys.stdout, stderr or sys.stderr, http_client, clock or SystemClock())
    return run.run(list(sys.argv[1:] if argv is None else argv))
