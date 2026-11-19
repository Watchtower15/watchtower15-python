"""Runs one request through the retries and the error mapper (Plan WT15-SDK-00014 D4, D10, D11). It is the only place that asks for `Authorization`, and never holds the token: a request
carries a callable that the transport calls in its own frame (D6). `Sender` is for `Client`, `AsyncSender` for `AsyncClient`; the decisions are one object, `Call`."""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from watchtower15._clock import Clock
from watchtower15._core.options import ClientOptions, check_connect_timeout, check_max_retries, check_max_retry_wait, check_timeout
from watchtower15._core.secrets import API, LOGS, METRICS, Secrets
from watchtower15._http import _deprecation, _mapper
from watchtower15._http._policy import INGEST_429_WAIT_S, MAX_RETRY_WAIT_S, RetryPolicy, jitter, retry_connection, retry_status
from watchtower15._http._response import ResponseInfo, response_info
from watchtower15._http._transport import AsyncTransport, Transport, TransportOptions, TransportRequest, TransportResponse
from watchtower15._types import RequestOptions
from watchtower15.errors import APIConnectionError, APIError, AuthenticationError, ConfigurationError

_LOG = logging.getLogger("watchtower15")
_NEEDS = {
    API: "No API key is configured: pass `api_key` or set WT15_API_KEY.",
    METRICS: "No metric source token is configured: pass `metrics_token` or set WT15_METRICS_TOKEN.",
    LOGS: "No log source token is configured: pass `logs_token` or set WT15_LOGS_TOKEN.",
}


def require_credential(secrets: Secrets, kind: str, operation: str) -> None:
    """Refuse, naming the argument and the variable, when the credential of the kind is not configured; a callable is called now and its refusal raised."""
    if not secrets.has(kind):
        raise ConfigurationError(_NEEDS[kind] + f" ({operation})")
    secrets.get(kind)


@dataclass(frozen=True, slots=True)
class Answer:
    """A success: the decoded object (`{"data": None}` for a 204), the status and headers, the answer's metadata."""

    status: int
    headers: Mapping[str, str]
    data: dict[str, Any]
    info: ResponseInfo


class Call:
    """One call's state: its resolved bounds, its request, its attempt count and what to do after each outcome."""

    def __init__(
        self,
        core: SenderCore,
        api: str,
        credential: str,
        operation: str,
        policy: RetryPolicy,
        request: TransportRequest,
        transport_options: TransportOptions,
        max_retries: int,
        max_wait: float,
        no_content_is_success: bool,
    ) -> None:
        self._core = core
        self.api = api
        self.credential = credential
        self.operation = operation
        self.policy: RetryPolicy = policy
        self.request = request
        self.transport_options = transport_options
        self.max_retries = max_retries
        self.max_wait = max_wait
        self.no_content_is_success = no_content_is_success
        self.attempt = 0

    def on_connection_error(self, error: APIConnectionError) -> float | None:
        """The wait before the next attempt, or `None` when the error is raised."""
        error.operation = self.operation
        if self.attempt <= self.max_retries and retry_connection(self.policy, error):
            wait = jitter(self.attempt, self._core.rng)
            self._log(f"connection: {error.reason}", wait)
            return wait
        return None

    def on_response(self, response: TransportResponse) -> Answer | float | APIError:
        """A success; or the wait before the next attempt; or the error to raise."""
        core = self._core
        info = response_info(response.status_code, response.headers, self.operation)
        _deprecation.check(self.operation, response.headers)
        if self.no_content_is_success and response.status_code == 204 and response.body == b"":
            return Answer(204, response.headers, {"data": None}, info)
        if _mapper.is_success(response, self.api):
            return Answer(response.status_code, response.headers, _mapper.decode_object(response.body) or {}, info)
        status = response.status_code
        if self.attempt <= self.max_retries and retry_status(self.policy, status, _mapper.code_of(_mapper.decode_object(response.body))):
            after = _mapper.retry_after(response.headers, core.clock.now())
            wait = float(after) if after is not None else (INGEST_429_WAIT_S if status == 429 and self.api == _mapper.INGEST else jitter(self.attempt, core.rng))
            if wait <= self.max_wait:
                self._log(f"HTTP {status}", wait)
                return wait
        failure = _mapper.map_error(response, self.api, self.operation, core.clock.now(), info)
        if isinstance(failure, AuthenticationError) and self.credential == METRICS:
            core.secrets.forget_metrics_memo()
        return failure

    def _log(self, reason: str, wait: float) -> None:
        _LOG.info("WatchTower15 retry of %s (%s), attempt %d, waiting %.3f s.", self.operation, reason, self.attempt, wait)


class SenderCore:
    """What both senders share: the options, the credentials, the clock, the jitter source and the `User-Agent`."""

    def __init__(self, options: ClientOptions, secrets: Secrets, clock: Clock, user_agent: Callable[[], str], rng: random.Random | None = None) -> None:
        self.options = options
        self.secrets = secrets
        self.clock = clock
        self.user_agent = user_agent
        self.rng = rng if rng is not None else random.Random()

    def begin(
        self,
        api: str,
        credential: str,
        operation: str,
        method: str,
        url: str,
        policy: RetryPolicy,
        body: bytes | None,
        headers: Mapping[str, str] | None,
        options: RequestOptions | None,
        no_content_is_success: bool,
    ) -> Call:
        """Resolve the call's bounds (held to the client's, RET-10), check the credential is configured (a callable is called now, and its refusal raised) and build the request."""
        opts: Mapping[str, Any] = options if options is not None else {}
        timeout = check_timeout(opts["timeout"], "request_options timeout") if "timeout" in opts else self.options.timeout
        # a per-call `timeout` below the client's connect timeout lowers it with it; only an explicit `connect_timeout` above the timeout is refused
        connect_timeout = check_connect_timeout(opts["connect_timeout"], timeout, "request_options connect_timeout") if "connect_timeout" in opts else min(self.options.connect_timeout, timeout)
        if connect_timeout > timeout:
            raise ConfigurationError("The request option `connect_timeout` must not exceed the timeout that applies.")
        max_retries = check_max_retries(opts["max_retries"], "request_options max_retries") if "max_retries" in opts else self.options.max_retries
        max_wait = check_max_retry_wait(opts["max_retry_wait"], "request_options max_retry_wait") if "max_retry_wait" in opts else MAX_RETRY_WAIT_S
        if not self.secrets.has(credential):
            raise ConfigurationError(_NEEDS[credential] + f" ({operation})")
        self.secrets.get(credential)  # resolves a callable and refuses a bad one before anything is sent; the value is not kept here
        secrets = self.secrets
        request = TransportRequest(method, url, {"User-Agent": self.user_agent(), "Accept": "application/json", **(headers or {})}, body, lambda: secrets.get(credential))
        return Call(self, api, credential, operation, policy, request, TransportOptions(timeout, connect_timeout), max_retries, max_wait, no_content_is_success)


class Sender:
    """The synchronous sender."""

    def __init__(self, core: SenderCore, transport: Transport) -> None:
        self.core = core
        self._transport = transport

    @property
    def transport(self) -> Transport:
        """The transport (the CLI's reachability probe sends through it)."""
        return self._transport

    def close(self) -> None:
        """Release the transport's connections."""
        self._transport.close()

    def execute(
        self,
        api: str,
        credential: str,
        operation: str,
        method: str,
        url: str,
        policy: RetryPolicy,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        options: RequestOptions | None = None,
        no_content_is_success: bool = False,
    ) -> Answer:
        """Send, retry per the policy, and answer a success or raise the mapped error."""
        call = self.core.begin(api, credential, operation, method, url, policy, body, headers, options, no_content_is_success)
        while True:
            call.attempt += 1
            try:
                response = self._transport.send(call.request, call.transport_options)
            except APIConnectionError as error:
                wait = call.on_connection_error(error)
                if wait is None:
                    raise
                self.core.clock.sleep(wait)
                continue
            outcome = call.on_response(response)
            if isinstance(outcome, APIError):
                raise outcome
            if isinstance(outcome, Answer):
                return outcome
            self.core.clock.sleep(outcome)


class AsyncSender:
    """The asynchronous sender: the same decisions, awaited."""

    def __init__(self, core: SenderCore, transport: AsyncTransport) -> None:
        self.core = core
        self._transport = transport

    async def aclose(self) -> None:
        """Release the transport's connections."""
        await self._transport.aclose()

    async def execute(
        self,
        api: str,
        credential: str,
        operation: str,
        method: str,
        url: str,
        policy: RetryPolicy,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        options: RequestOptions | None = None,
        no_content_is_success: bool = False,
    ) -> Answer:
        """Send, retry per the policy, and answer a success or raise the mapped error."""
        call = self.core.begin(api, credential, operation, method, url, policy, body, headers, options, no_content_is_success)
        while True:
            call.attempt += 1
            try:
                response = await self._transport.send(call.request, call.transport_options)
            except APIConnectionError as error:
                wait = call.on_connection_error(error)
                if wait is None:
                    raise
                await self.core.clock.async_sleep(wait)
                continue
            outcome = call.on_response(response)
            if isinstance(outcome, APIError):
                raise outcome
            if isinstance(outcome, Answer):
                return outcome
            await self.core.clock.async_sleep(outcome)
