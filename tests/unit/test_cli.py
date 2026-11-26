"""T3 (Plan WT15-SDK-00014 §9): `python -m watchtower15 test` with nothing set, a malformed key, `--reachability` against a stub, `--json`; and `--version`."""

from __future__ import annotations

import io
import json
import runpy
import sys
from collections.abc import Callable, Mapping

import httpx2
import pytest
from conftest import API_KEY, LOGS_TOKEN, METRICS_TOKEN, FakeClock

from watchtower15._cli import main
from watchtower15._generated._operations import SPEC_VERSION

DATE = "Sat, 02 Jan 2027 03:04:05 GMT"
ME = {
    "key": {"created_at": 1_798_761_600_000, "expires_at": 1_830_297_600_000, "last_four": "abcd", "name": "ci key", "scopes": ["me.view", "servers.view"], "uuid": "k-1"},
    "organisation": {"name": "Org", "uuid": "o-1"},
    "user": {"account_type": "regular", "email": "a@b.example", "name": "A", "uuid": "u-1"},
}
LISTING = {
    "status": "success",
    "data": {"metrics": [{"uuid": "u1", "key": "a", "type": "count", "status": "active"}, {"uuid": "u2", "key": "b", "type": "level", "status": "active"}], "limits": {"max_metrics": 50, "used": 2}},
}


def run(argv: list[str], environ: Mapping[str, str], handler: Callable[[httpx2.Request], httpx2.Response] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    http = httpx2.Client(transport=httpx2.MockTransport(handler)) if handler is not None else None
    clock = FakeClock(1_798_859_045.0 + 7)  # 7 seconds after DATE
    code = main(argv, environ=environ, stdout=out, stderr=err, http_client=http, clock=clock)
    return code, out.getvalue(), err.getvalue()


def good(request: httpx2.Request) -> httpx2.Response:
    if request.url.path == "/v1/me":
        return httpx2.Response(200, json={"data": ME}, headers={"Date": DATE})
    return httpx2.Response(200, json=LISTING, headers={"Date": DATE})


def test_t3_nothing_set_is_exit_2_naming_the_variables() -> None:
    code, out, err = run(["test"], {})
    assert code == 2 and out == "" and all(v in err for v in ("WT15_API_KEY", "WT15_METRICS_TOKEN", "WT15_LOGS_TOKEN")) and "never an application's .env file" in err


def test_t3_a_malformed_or_swapped_credential_is_exit_2_and_masked() -> None:
    code, _, err = run(["test"], {"WT15_API_KEY": "wt15ak_" + "x" * 70})
    assert code == 2 and err.startswith("WT15_API_KEY is malformed:") and "wt15ak_…" in err and "x" * 70 not in err
    code, _, err = run(["test"], {"WT15_API_KEY": METRICS_TOKEN})
    assert code == 2 and "pass it as `metrics_token`" in err and METRICS_TOKEN[8:] not in err
    code, _, err = run(["test"], {"WT15_LOGS_TOKEN": "nonsense"})
    assert code == 2 and "WT15_LOGS_TOKEN is malformed" in err
    code, _, err = run(["test"], {"WT15_API_KEY": API_KEY, "WT15_API_URL": "ftp://x"})
    assert code == 2 and "api_url" in err


def test_t3_every_configured_credential_is_checked_and_the_skew_comes_from_the_date() -> None:
    env = {"WT15_API_KEY": API_KEY, "WT15_METRICS_TOKEN": METRICS_TOKEN, "WT15_LOGS_TOKEN": LOGS_TOKEN}
    code, out, err = run(["test"], env, good)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == '[ok  ] API key: key "ci key", scopes [me.view, servers.view], organisation "Org", expires 2028-01-01; clock skew 7 s'
    assert lines[1] == "[ok  ] Metrics token: metrics: 2 active; 2 of 50 used; clock skew 7 s"
    assert lines[2].startswith("[note] Logs token: format valid; not checked remotely") and lines[-1] == "All checks passed."


@pytest.mark.parametrize(
    ("answer", "status", "text"),
    [
        (
            lambda: httpx2.Response(401, json={"code": "unauthenticated", "status": 401, "detail": "no", "request_id": "r-1"}, headers={"content-type": "application/problem+json"}),
            "refused",
            "refused by WatchTower15 (401) unauthenticated, request r-1",
        ),
        (lambda: httpx2.Response(502, text="<html>", headers={"content-type": "text/html", "cf-ray": "ray-1"}), "proxy", "an edge or proxy answered (502, CF-Ray ray-1)"),
    ],
)
def test_t3_a_failing_check_is_exit_1_with_its_verdict(answer: Callable[[], httpx2.Response], status: str, text: str) -> None:
    code, out, _ = run(["test", "--json"], {"WT15_API_KEY": API_KEY}, lambda request: answer())
    report = json.loads(out)
    assert code == 1 and report["ok"] is False and report["checks"] == [{"name": "api_key", "label": "API key", "status": status, "text": text}]
    code, human, _ = run(["test"], {"WT15_API_KEY": API_KEY}, lambda request: answer())
    assert code == 1 and human.splitlines()[0] == f"[FAIL] API key: {text}" and human.splitlines()[-1] == "A check failed."


def test_t3_a_connection_failure_is_not_reached() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    code, out, _ = run(["test", "--json"], {"WT15_API_KEY": API_KEY, "WT15_MAX": "x"}, refuse)
    check = json.loads(out)["checks"][0]
    assert code == 1 and check["status"] == "not_reached" and check["text"].startswith("not reached (ConnectError)")


def test_t3_reachability_needs_no_credential_and_gives_the_three_verdicts() -> None:
    def stub(request: httpx2.Request) -> httpx2.Response:
        assert "authorization" not in request.headers
        if request.url.path == "/v1/me":
            return httpx2.Response(401, json={"code": "unauthenticated", "status": 401}, headers={"content-type": "application/problem+json"})
        return httpx2.Response(200, text="<html>welcome</html>", headers={"content-type": "text/html", "cf-ray": "abc"})

    code, out, _ = run(["test", "--reachability"], {"WT15_API_URL": "https://api.example/v1", "WT15_INGEST_URL": "https://ingest.example"}, stub)
    lines = out.splitlines()
    assert code == 1 and lines[0] == "[ok  ] API: reached WatchTower15 (api.example, HTTP 401)"
    assert lines[1] == "[FAIL] Ingest: an edge or proxy answered (ingest.example, HTTP 200, text/html, CF-Ray abc)" and lines[-1] == "A check failed."

    def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    code, out, _ = run(["test", "--reachability", "--json"], {}, down)
    assert (
        code == 1 and [c["status"] for c in json.loads(out)["checks"]] == ["not_reached", "not_reached"] and json.loads(out)["checks"][0]["text"] == "not reached (ConnectError): rest.watchtower15.com"
    )

    def reached(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(403, json={"status": "failure", "code": "forbidden", "message": "no"})

    code, out, _ = run(["test", "--reachability"], {}, reached)
    assert code == 0 and out.splitlines()[-1] == "All checks passed."
    code, _, err = run(["test", "--reachability"], {"WT15_API_URL": "ftp://nope"})
    assert code == 2 and err.startswith("A URL variable is malformed")


def test_version_and_usage_and_the_module_entry_point(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    code, out, _ = run(["--version"], {})
    assert code == 0 and out.splitlines()[0].startswith("watchtower15-python/") and out.splitlines()[1] == f"spec {SPEC_VERSION}"
    assert run(["frobnicate"], {})[0] == 2 and run(["test", "--nope"], {})[0] == 2 and run(["help"], {})[0] == 0
    monkeypatch.setattr(sys, "argv", ["watchtower15", "--version"])
    sys.modules.pop("watchtower15.__main__", None)
    with pytest.raises(SystemExit) as caught:
        runpy.run_module("watchtower15", run_name="__main__")
    assert caught.value.code == 0 and "spec " in capsys.readouterr().out
