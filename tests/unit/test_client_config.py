"""C1 (Plan WT15-SDK-00014 §9): each argument at and past its bounds, an unknown override, `from_environment()` with blanks and overrides. The per-call
`request_options` case lands at row 4.1. C4: base URLs."""

from __future__ import annotations

import pytest
from conftest import API_KEY, LOGS_TOKEN, METRICS_TOKEN

from watchtower15 import AsyncClient, Client, ConfigurationError


@pytest.mark.parametrize("cls", [Client, AsyncClient])
def test_each_bound_is_held_at_and_past_its_edge(cls: type[Client] | type[AsyncClient]) -> None:
    cls(timeout=300, connect_timeout=300, max_retries=10)
    cls(timeout=0.001, connect_timeout=0.001, max_retries=0)
    for kwargs, name in [
        ({"timeout": 0}, "timeout"),
        ({"timeout": 300.5}, "timeout"),
        ({"timeout": True}, "timeout"),
        ({"timeout": float("nan")}, "timeout"),
        ({"connect_timeout": 0}, "connect_timeout"),
        ({"timeout": 5, "connect_timeout": 5.5}, "connect_timeout"),
        ({"max_retries": -1}, "max_retries"),
        ({"max_retries": 11}, "max_retries"),
        ({"max_retries": 1.5}, "max_retries"),
        ({"app_info": "no-slash"}, "app_info"),
        ({"app_info": "name/ver sion"}, "app_info"),
    ]:
        with pytest.raises(ConfigurationError, match=f"`{name}`"):
            cls(**kwargs)  # type: ignore[arg-type]
    assert cls(app_info="billing/2.4.1") is not None


def test_a_configuration_error_is_also_a_value_error() -> None:
    with pytest.raises(ValueError):
        Client(timeout=0)


def test_the_constructor_reads_no_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WT15_API_KEY", API_KEY)
    assert "api_key='wt15ak_" not in repr(Client())


def test_from_environment_reads_the_variables_blanks_are_absent_overrides_win(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ["WT15_API_KEY", "WT15_METRICS_TOKEN", "WT15_LOGS_TOKEN", "WT15_API_URL", "WT15_INGEST_URL"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WT15_API_KEY", f"  {API_KEY}\n")
    monkeypatch.setenv("WT15_METRICS_TOKEN", "   ")
    monkeypatch.setenv("WT15_LOGS_TOKEN", LOGS_TOKEN)
    monkeypatch.setenv("WT15_API_URL", "http://localhost:8080/v1/")
    client = Client.from_environment()
    text = repr(client)
    assert "api_key='wt15ak_…" in text and "metrics_token=None" in text and "logs_token='wt15ls_…" in text
    assert "api_url='http://localhost:8080/v1'" in text and "ingest_url='https://api.watchtower15.com'" in text
    over = Client.from_environment(logs_token=LOGS_TOKEN, api_url="https://example.test/v1", timeout=3)
    assert "api_url='https://example.test/v1'" in repr(over)
    with pytest.raises(ConfigurationError, match="no argument `nope`"):
        Client.from_environment(nope=1)
    monkeypatch.setenv("WT15_API_KEY", METRICS_TOKEN)
    with pytest.raises(ConfigurationError, match=r"pass it as `metrics_token` \(WT15_METRICS_TOKEN\), not `api_key`"):
        Client.from_environment()
    assert isinstance(AsyncClient.from_environment(api_key=API_KEY), AsyncClient)
    with pytest.raises(ConfigurationError, match="no argument `http_client`"):
        AsyncClient.from_environment(http_client=object())


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://localhost", "http://localhost"),
        ("http://127.0.0.1:8080/v1", "http://127.0.0.1:8080/v1"),
        ("http://[::1]:8080/v1", "http://[::1]:8080/v1"),
        ("https://example.com/v1/", "https://example.com/v1"),
        ("  https://example.com  ", "https://example.com"),
    ],
)
def test_c4_a_base_url_is_accepted_and_loses_its_trailing_slash(url: str, expected: str) -> None:
    assert f"api_url={expected!r}" in repr(Client(api_url=url))


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/v1",
        "https://user:pass@example.com/v1",
        "https://user@example.com",
        "https://example.com/v1?x=1",
        "https://example.com/v1#frag",
        "not a url",
        "",
        "ftp://example.com",
        "https://example.com:notaport",
    ],
)
def test_c4_a_base_url_is_refused(url: str) -> None:
    with pytest.raises(ConfigurationError, match="`api_url`"):
        Client(api_url=url)
    with pytest.raises(ConfigurationError, match="`ingest_url`"):
        Client(ingest_url=url)
