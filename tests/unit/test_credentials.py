"""C2 (Plan WT15-SDK-00014 §9): valid, truncated, mis-checksummed and swapped credentials; a token with a space and a newline around it; a metrics-token callable
returning a valid token, `""`, an API key, and raising. C3's repr, pickle and deepcopy halves; its after-a-401 half lands at row 3.4."""

from __future__ import annotations

import copy
import pickle

import pytest
from conftest import API_KEY, LOGS_TOKEN, METRICS_TOKEN, METRICS_TOKEN_2, FakeClock, make_api_key

from watchtower15 import AsyncClient, Client, ConfigurationError, CredentialFormat
from watchtower15._core.secrets import METRICS, Secrets


def test_the_three_shapes_are_checked() -> None:
    assert CredentialFormat.is_api_key(API_KEY) and CredentialFormat.is_metrics_token(METRICS_TOKEN) and CredentialFormat.is_logs_token(LOGS_TOKEN)
    assert not CredentialFormat.is_api_key(API_KEY[:-1])  # truncated
    assert not CredentialFormat.is_api_key(API_KEY[:-1] + ("0" if API_KEY[-1] != "0" else "1"))  # mis-checksummed
    assert not CredentialFormat.is_api_key(API_KEY.upper())
    assert not CredentialFormat.is_metrics_token(METRICS_TOKEN + "0") and not CredentialFormat.is_logs_token(METRICS_TOKEN) and not CredentialFormat.is_api_key(None)
    assert CredentialFormat.is_api_key(make_api_key("0"))


def test_a_credential_is_masked_to_its_prefix_and_four_characters() -> None:
    assert CredentialFormat.mask(API_KEY) == "wt15ak_…" + API_KEY[-10:-6]
    assert CredentialFormat.mask(METRICS_TOKEN) == "wt15ms_…" + METRICS_TOKEN[-4:]
    assert CredentialFormat.mask("something else entirely") == "…"
    assert CredentialFormat.kind_of("wt15ls_x") == "logs_token" and CredentialFormat.kind_of("x") is None


def test_valid_credentials_are_accepted_and_a_token_is_trimmed() -> None:
    client = Client(api_key=f" \t{API_KEY}\n ", metrics_token=f"\x0b{METRICS_TOKEN}\0", logs_token=LOGS_TOKEN)  # CRED-06
    assert "api_key='wt15ak_…" in repr(client)
    assert Client(api_key="  \n", metrics_token="", logs_token=None)._secrets.has("api_key") is False  # blanks are absent


def test_swapped_and_malformed_credentials_are_refused_naming_the_kind_and_the_argument() -> None:
    with pytest.raises(ConfigurationError, match=r"a metric source token \(`wt15ms_….{4}`\): pass it as `metrics_token` \(WT15_METRICS_TOKEN\), not `api_key`"):
        Client(api_key=METRICS_TOKEN)
    with pytest.raises(ConfigurationError, match=r"pass it as `logs_token` \(WT15_LOGS_TOKEN\), not `metrics_token`"):
        Client(metrics_token=LOGS_TOKEN)
    with pytest.raises(ConfigurationError, match=r"pass it as `api_key` \(WT15_API_KEY\), not `logs_token`"):
        Client(logs_token=API_KEY)
    with pytest.raises(ConfigurationError, match="`api_key` .* is not the shape of an API key"):
        Client(api_key=API_KEY[:-2])
    with pytest.raises(ConfigurationError, match="`logs_token` .* is not the shape of a log source token"):
        Client(logs_token="not-a-token")
    with pytest.raises(ConfigurationError) as caught:
        Client(api_key=API_KEY[:-2])
    assert API_KEY[8:40] not in str(caught.value)


def secrets_with(provider: object, clock: FakeClock) -> Secrets:
    return Secrets(None, provider, None, clock)  # type: ignore[arg-type]


def test_a_callable_is_resolved_once_when_needed_and_kept_300_seconds(clock: FakeClock) -> None:
    calls: list[int] = []

    def provider() -> str:
        calls.append(1)
        return METRICS_TOKEN if len(calls) == 1 else METRICS_TOKEN_2

    secrets = secrets_with(provider, clock)
    assert secrets.has(METRICS) and calls == []  # never called by construction
    assert secrets.get(METRICS) == METRICS_TOKEN and secrets.get(METRICS) == METRICS_TOKEN and len(calls) == 1
    clock.advance(300)
    assert secrets.get(METRICS) == METRICS_TOKEN and len(calls) == 1
    clock.advance(0.5)
    assert secrets.get(METRICS) == METRICS_TOKEN_2 and len(calls) == 2
    secrets.forget_metrics_memo()  # a 401
    assert secrets.get(METRICS) == METRICS_TOKEN_2 and len(calls) == 3
    assert secrets.token_hash(METRICS) is not None and len(calls) == 3


def test_a_callable_returning_nothing_usable_is_refused_masked_and_not_kept(clock: FakeClock) -> None:
    results = iter(["", API_KEY, "   ", METRICS_TOKEN])
    secrets = secrets_with(lambda: next(results), clock)
    with pytest.raises(ConfigurationError, match="returned an empty token"):
        secrets.get(METRICS)
    with pytest.raises(ConfigurationError, match=r"not a metric source token\. This is an API key \(`wt15ak_….{4}`\)") as caught:
        secrets.get(METRICS)
    assert API_KEY[8:40] not in str(caught.value)
    with pytest.raises(ConfigurationError):
        secrets.get(METRICS)
    assert secrets.get(METRICS) == METRICS_TOKEN  # a refused value is never kept: the callable is asked again


def test_a_callable_that_raises_lets_its_own_error_through(clock: FakeClock) -> None:
    def provider() -> str:
        raise RuntimeError("vault is down")

    with pytest.raises(RuntimeError, match="vault is down"):
        secrets_with(provider, clock).get(METRICS)


def test_c3_a_client_shows_masked_forms_and_a_callable_unresolved_then_masked(clock: FakeClock) -> None:
    def my_token() -> str:
        return METRICS_TOKEN

    client = Client(api_key=API_KEY, metrics_token=my_token, logs_token=LOGS_TOKEN, _clock=clock)
    text = repr(client)
    assert "metrics_token='<callable test_c3_a_client_shows_masked_forms_and_a_callable_unresolved_then_masked.<locals>.my_token, unresolved>'" in text
    for secret in (API_KEY, METRICS_TOKEN, LOGS_TOKEN):
        assert secret not in text and secret[7:] not in text
    client._secrets.get(METRICS)
    assert "metrics_token='wt15ms_…" in repr(client) and METRICS_TOKEN not in repr(client)
    assert API_KEY not in repr(client._secrets) and METRICS_TOKEN not in repr(client._secrets)


@pytest.mark.parametrize("cls", [Client, AsyncClient])
def test_c3_a_client_is_not_picklable_or_copyable(cls: type[Client] | type[AsyncClient]) -> None:
    client = cls(api_key=API_KEY)
    for protocol in range(pickle.HIGHEST_PROTOCOL + 1):
        with pytest.raises(TypeError, match="a Client holds credentials and is not picklable"):
            pickle.dumps(client, protocol)
    with pytest.raises(TypeError, match="not picklable"):
        copy.deepcopy(client)
    with pytest.raises(TypeError, match="not picklable"):
        copy.copy(client)
    with pytest.raises(TypeError):
        pickle.dumps(client._secrets)


def test_a_client_is_a_context_manager() -> None:
    with Client() as client:
        assert isinstance(client, Client)
