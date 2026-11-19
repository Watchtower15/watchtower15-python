"""`Client` and `AsyncClient` (Plan WT15-SDK-00014 D6): the configuration, the credentials and the areas of the generated `Resources`."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import TracebackType
from typing import TYPE_CHECKING, Any, NoReturn, Self

from watchtower15._api._runner import AsyncOperationsRunner, SyncOperationsRunner
from watchtower15._clock import Clock, SystemClock
from watchtower15._core import environment
from watchtower15._core.options import ClientOptions, check_app_info, check_connect_timeout, check_max_retries, check_timeout
from watchtower15._core.secrets import API, LOGS, METRICS, Secrets, clean
from watchtower15._core.urls import base_url
from watchtower15._core.user_agent import UserAgent
from watchtower15._generated._resources import AsyncResources, Resources
from watchtower15._generated.models.MeView import MeView
from watchtower15._http._httpx import AsyncHttpxTransport, HttpxTransport
from watchtower15._http._policy import DEFAULT_API_URL, DEFAULT_CONNECT_TIMEOUT_S, DEFAULT_INGEST_URL, DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT_S
from watchtower15._http._response import APIResponse
from watchtower15._http._sender import AsyncSender, Sender, SenderCore, require_credential
from watchtower15._http._transport import AsyncTransport, Transport, TransportOptions, TransportRequest, TransportResponse
from watchtower15._types import RequestOptions
from watchtower15.errors import ConfigurationError
from watchtower15.ingest._publishers import AsyncIngestServices, IngestServices

if TYPE_CHECKING:
    import httpx2

_OVERRIDES = ("api_key", "metrics_token", "logs_token", "api_url", "ingest_url", "timeout", "connect_timeout", "max_retries", "app_info", "_clock")


def _build(
    api_key: str | None,
    metrics_token: str | Callable[[], str] | None,
    logs_token: str | None,
    api_url: str,
    ingest_url: str,
    timeout: float,
    connect_timeout: float,
    max_retries: int,
    app_info: str | None,
    clock: Clock,
) -> tuple[ClientOptions, Secrets]:
    """Check every argument in the order the PHP SDK does and make the options and the credentials."""
    timeout = check_timeout(timeout)
    connect_timeout = check_connect_timeout(connect_timeout, timeout)
    max_retries = check_max_retries(max_retries)
    app_info = check_app_info(app_info)
    key = clean(api_key, "api_key", API)
    metrics = clean(metrics_token, "metrics_token", METRICS) if isinstance(metrics_token, str) else metrics_token
    logs = clean(logs_token, "logs_token", LOGS)
    options = ClientOptions(base_url(api_url, "api_url"), base_url(ingest_url, "ingest_url"), timeout, connect_timeout, max_retries, app_info)
    return options, Secrets(key, metrics, logs, clock)


def _overrides(environ: dict[str, str] | None, overrides: dict[str, object], names: tuple[str, ...]) -> dict[str, object]:
    unknown = [name for name in overrides if name not in names]
    if unknown:
        raise ConfigurationError(f"`from_environment()` has no argument `{unknown[0]}`; the names are {', '.join(names)}.")
    values: dict[str, object] = dict(environment.read(environ))
    values.update({name: value for name, value in overrides.items() if value is not None})
    return values


def _repr(kind: str, secrets: Secrets, options: ClientOptions) -> str:
    return f"{kind}(api_key={secrets.masked(API)!r}, metrics_token={secrets.masked(METRICS)!r}, logs_token={secrets.masked(LOGS)!r}, api_url={options.api_url!r}, ingest_url={options.ingest_url!r})"


def _not_picklable() -> NoReturn:
    raise TypeError("a Client holds credentials and is not picklable")


class ClientWithRawResponse:
    """`Client.me()` and `Client.request()` answering an `APIResponse` (D14)."""

    def __init__(self, runner: SyncOperationsRunner) -> None:
        self._runner = runner

    def me(self, *, request_options: RequestOptions | None = None) -> APIResponse[MeView]:
        return self._runner.call("public.me.view", (), {}, request_options, MeView.from_dict)

    def request(self, method: str, path: str, *, params: Mapping[str, object] | None = None, request_options: RequestOptions | None = None) -> APIResponse[dict[str, Any]]:
        return self._runner.request(method, path, params, request_options)


class AsyncClientWithRawResponse:
    """`AsyncClient.me()` and `AsyncClient.request()` answering an `APIResponse`."""

    def __init__(self, runner: AsyncOperationsRunner) -> None:
        self._runner = runner

    async def me(self, *, request_options: RequestOptions | None = None) -> APIResponse[MeView]:
        return await self._runner.call("public.me.view", (), {}, request_options, MeView.from_dict)

    async def request(self, method: str, path: str, *, params: Mapping[str, object] | None = None, request_options: RequestOptions | None = None) -> APIResponse[dict[str, Any]]:
        return await self._runner.request(method, path, params, request_options)


class Client(Resources):
    """The synchronous client. Every credential is optional at construction; an operation that needs one refuses, naming the argument and the variable, when it is used."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        metrics_token: str | Callable[[], str] | None = None,
        logs_token: str | None = None,
        api_url: str = DEFAULT_API_URL,
        ingest_url: str = DEFAULT_INGEST_URL,
        timeout: float = DEFAULT_TIMEOUT_S,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT_S,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx2.Client | None = None,
        app_info: str | None = None,
        _clock: Clock | None = None,
        _transport: Transport | None = None,
    ) -> None:
        clock = _clock if _clock is not None else SystemClock()
        self._options, self._secrets = _build(api_key, metrics_token, logs_token, api_url, ingest_url, timeout, connect_timeout, max_retries, app_info, clock)
        self._clock = clock
        self._user_agent = UserAgent(self._options.app_info)
        self._sender = Sender(SenderCore(self._options, self._secrets, clock, self._user_agent.build), _transport if _transport is not None else HttpxTransport(http_client))
        self._runner = SyncOperationsRunner(self._sender, self._options.api_url)
        self.ingest = IngestServices(self._sender, self._options.ingest_url)
        super().__init__(self._runner)

    @classmethod
    def from_environment(cls, **overrides: object) -> Self:
        """A client from `WT15_API_KEY`, `WT15_METRICS_TOKEN`, `WT15_LOGS_TOKEN`, `WT15_API_URL` and `WT15_INGEST_URL`; a named override wins, an unknown one is refused."""
        values = _overrides(None, overrides, (*_OVERRIDES, "http_client"))
        return cls(**values)  # pyright: ignore[reportArgumentType] -- the names are checked above; each value is checked by __init__

    def _use_framework(self, name: str, framework_version: str) -> None:
        """Internal: an integration names its framework once; the first stays."""
        self._user_agent.use_framework(name, framework_version)

    def me(self, *, request_options: RequestOptions | None = None) -> MeView:
        """The key's identity and organisation (`public.me.view`)."""
        return self._runner.call("public.me.view", (), {}, request_options, MeView.from_dict).parse()

    def request(self, method: str, path: str, *, params: Mapping[str, object] | None = None, request_options: RequestOptions | None = None) -> dict[str, Any]:
        """Call an operation newer than the installed SDK: `path` is relative to `/v1`, each `{name}` is filled from `params`, the rest of a GET's or a DELETE's `params` go in the query and of
        any other method's in the JSON body. A POST, a PUT and a DELETE are keyed and retried; a PATCH is neither. Returns the decoded envelope (`{"data": None}` for a 204)."""
        return self._runner.request(method, path, params, request_options).parse()

    @property
    def with_raw_response(self) -> ClientWithRawResponse:
        """`me()` and `request()` answering an `APIResponse` that also holds the status, headers and rate limit."""
        return ClientWithRawResponse(self._runner)

    def _probe(self, url: str) -> TransportResponse:
        """Internal: one unauthenticated `GET`, never retried and never mapped (the CLI's reachability check); raises `APIConnectionError` when nothing answered."""
        options = self._options
        request = TransportRequest("GET", url, {"User-Agent": self._user_agent.build(), "Accept": "application/json"})
        return self._sender.transport.send(request, TransportOptions(options.timeout, options.connect_timeout))

    def _metrics_token_hash(self) -> str:
        """Internal: `sha256` of the metrics token (a callable is called now), for a key the aggregator derives; refuses when none is configured."""
        require_credential(self._secrets, METRICS, "metrics token hash")
        return self._secrets.token_hash(METRICS) or ""

    def _logs_token_hash(self) -> str | None:
        """Internal: `sha256` of the logs token, or `None` when none is configured (it never raises for a missing credential)."""
        return self._secrets.token_hash(LOGS) if self._secrets.has(LOGS) else None

    def close(self) -> None:
        """Release the connections."""
        self._runner.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.close()

    def __repr__(self) -> str:
        return _repr("Client", self._secrets, self._options)

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        _not_picklable()


class AsyncClient(AsyncResources):
    """The asynchronous client: the same arguments, every call a coroutine."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        metrics_token: str | Callable[[], str] | None = None,
        logs_token: str | None = None,
        api_url: str = DEFAULT_API_URL,
        ingest_url: str = DEFAULT_INGEST_URL,
        timeout: float = DEFAULT_TIMEOUT_S,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT_S,
        max_retries: int = DEFAULT_MAX_RETRIES,
        async_http_client: httpx2.AsyncClient | None = None,
        app_info: str | None = None,
        _clock: Clock | None = None,
        _transport: AsyncTransport | None = None,
    ) -> None:
        clock = _clock if _clock is not None else SystemClock()
        self._options, self._secrets = _build(api_key, metrics_token, logs_token, api_url, ingest_url, timeout, connect_timeout, max_retries, app_info, clock)
        self._clock = clock
        self._user_agent = UserAgent(self._options.app_info)
        self._sender = AsyncSender(SenderCore(self._options, self._secrets, clock, self._user_agent.build), _transport if _transport is not None else AsyncHttpxTransport(async_http_client))
        self._runner = AsyncOperationsRunner(self._sender, self._options.api_url)
        self.ingest = AsyncIngestServices(self._sender, self._options.ingest_url)
        super().__init__(self._runner)

    @classmethod
    def from_environment(cls, **overrides: object) -> Self:
        """`Client.from_environment()` for the asynchronous client."""
        values = _overrides(None, overrides, (*_OVERRIDES, "async_http_client"))
        return cls(**values)  # pyright: ignore[reportArgumentType] -- the names are checked above; each value is checked by __init__

    def _use_framework(self, name: str, framework_version: str) -> None:
        """Internal: an integration names its framework once; the first stays."""
        self._user_agent.use_framework(name, framework_version)

    async def me(self, *, request_options: RequestOptions | None = None) -> MeView:
        """The key's identity and organisation (`public.me.view`)."""
        return (await self._runner.call("public.me.view", (), {}, request_options, MeView.from_dict)).parse()

    async def request(self, method: str, path: str, *, params: Mapping[str, object] | None = None, request_options: RequestOptions | None = None) -> dict[str, Any]:
        """`Client.request()` for the asynchronous client."""
        return (await self._runner.request(method, path, params, request_options)).parse()

    @property
    def with_raw_response(self) -> AsyncClientWithRawResponse:
        """`me()` and `request()` answering an `APIResponse`."""
        return AsyncClientWithRawResponse(self._runner)

    async def aclose(self) -> None:
        """Release the connections."""
        await self._runner.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        await self.aclose()

    def __repr__(self) -> str:
        return _repr("AsyncClient", self._secrets, self._options)

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        _not_picklable()
