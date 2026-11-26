"""The live suite V1 to V14 (Plan WT15-SDK-00014 §3.6): the Python SDK against the stack's /v1 and ingest, as user-1 in demo-org."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote

import httpx2
import pytest
from conftest import LISTS, RUN, ZERO, busy, busy_async, env, until

from watchtower15 import AsyncClient, Client, ConfigurationError, InvalidRequestError, NotFoundError, PermissionDeniedError, RateLimitError
from watchtower15.integrations.logging import WatchTower15Handler
from watchtower15.metrics import Aggregator

# the two operations that read one log line: no line is known here, so the zero uuid is asked and the answer is the API's 422 of a missing one
LOG_LINE_OPS = ("public.logs.context", "public.logs.view")

FIRST: dict[str, str] = {}


def strip_window(value: Any) -> Any:
    """A window answered for a relative period ends at the call's own clock, so two calls differ in it alone: it is left out of the comparison."""
    if isinstance(value, dict):
        return {k: strip_window(v) for k, v in value.items() if k != "window"}
    if isinstance(value, list):
        return [strip_window(v) for v in value]
    return value


def first_difference(a: Any, b: Any, path: str = "") -> str:
    """Where two decoded values first differ, for the assertion's message."""
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                return f"{path}/{key}: {'missing in decoded' if key not in a else 'missing in envelope'}"
            found = first_difference(a[key], b[key], f"{path}/{key}")
            if found:
                return found
        return ""
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{path}: {len(a)} decoded rows, {len(b)} in the envelope"
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            found = first_difference(x, y, f"{path}[{i}]")
            if found:
                return found
        return ""
    return "" if a == b else f"{path}: decoded {a!r}, envelope {b!r}"


def shape(value: Any) -> Any:
    """A value reduced to its structure: the keys, and the type of each leaf (a number is a number)."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(v) for v in value]
    return "number" if isinstance(value, (int, float)) and not isinstance(value, bool) else type(value).__name__


def first_uuid(client: Client, area: str) -> str:
    if area not in FIRST:
        rows = getattr(client, area).list(limit=1).data
        FIRST[area] = rows[0].uuid if rows else ""
    return FIRST[area]


def test_v1_me_answers_demo_org_and_the_keys_scopes(client: Client) -> None:
    me = client.me()
    assert me.organisation.uuid == env("WT15_IT_ORGANISATION_UUID") and len(me.key.scopes) > 0


def test_v2_every_get_operation_answers_what_the_server_sent(client: Client, ir: dict[str, Any]) -> None:
    domain = first_uuid(client, "domains")
    enums = {e["name"]: [v["value"] for v in e["values"]] for e in ir["enums"]}
    checked = 0
    for op in (o for o in ir["operations"] if o["document"] == "v1" and o["method"] == "GET"):
        zero = False
        ids: list[str] = []
        for p in op["path_params"]:
            value = ""
            if p["name"] == "scan_uuid":
                scans = client.domains.scans(domain, type="dns", limit=1).data if domain else []
                value = scans[0].uuid if scans else ""
            elif p["name"] in LISTS:
                value = first_uuid(client, LISTS[p["name"]])
            elif p["type"]["kind"] == "enum":
                value = (enums.get(p["type"]["enum"]) or [""])[0]
            if value == "":
                value, zero = ZERO, True
            ids.append(value)
        params: dict[str, Any] = {"limit": 1} if op["paged"] and any(q["name"] == "limit" for q in op["query_params"]) else {}
        for q in (x for x in op["query_params"] if x.get("required")):
            if q["name"] == "entity_type":
                params["entity_type"] = "server"
            elif q["name"] == "entity_uuid":
                server = first_uuid(client, "servers")
                params["entity_uuid"] = server or ZERO
                zero = zero or server == ""
            elif op["id"] in LOG_LINE_OPS and q["name"] in ("uuid", "at"):
                # a log entry's neighbours: no entry is known here, so the zero uuid is asked and the answer is the 422 of a missing one
                params[q["name"]] = ZERO if q["name"] == "uuid" else "2026-01-01T00:00:00Z"
                zero = True
            else:
                value = (enums.get(q["type"].get("enum", "")) or [None])[0] if q["type"]["kind"] == "enum" else None
                assert value is not None, f"{op['id']}: the required parameter {q['name']} has no rule"
                params[q["name"]] = value
        if op["id"] == "public.me.view":
            call: Any = lambda: client.me()  # noqa: E731
        else:
            area, action = "_".join(op["area_words"]), "_".join(op["action_words"]) + ("_" if "_".join(op["action_words"]) in ("import",) else "")
            method = getattr(getattr(client, area), action)
            call = lambda: method(*ids, **params)  # noqa: E731, B023
        if zero:
            with pytest.raises(InvalidRequestError if op["id"] in LOG_LINE_OPS else NotFoundError):  # a missing log line is the API's 422 on `uuid`
                call()
        else:
            path = op["path"]
            for p, v in zip(op["path_params"], ids, strict=True):
                path = path.replace("{" + p["name"] + "}", quote(v, safe=""))
            before = client.request("GET", path, params=params)
            decoded = call()
            envelope = client.request("GET", path, params=params)
            rows = decoded.data if hasattr(decoded, "has_next_page") else decoded
            as_data: Any = [r.to_dict() for r in rows] if isinstance(rows, list) else (rows.to_dict() if hasattr(rows, "to_dict") else rows)
            again = client.request("GET", path, params=params)
            # a live count (log groups) moves while the stack ingests: compare only an answer that stood still across the decoded call
            if strip_window(before["data"]) == strip_window(envelope["data"]) == strip_window(again["data"]):
                assert strip_window(as_data) == strip_window(envelope["data"]), f"{op['id']} {first_difference(strip_window(as_data), strip_window(envelope['data']))}"
            else:  # the server's own answer moves between two calls (a count of minutes since, a relative window): only its structure can be held
                assert shape(strip_window(as_data)) == shape(strip_window(envelope["data"])), f"{op['id']} (a time-varying answer) {first_difference(shape(as_data), shape(envelope['data']))}"
        checked += 1
    assert checked > 50


def test_v3_iterating_reads_the_same_first_five_servers_as_one_page_of_five(client: Client) -> None:
    via_paging: list[str] = []
    for server in client.servers.list(limit=2):
        via_paging.append(server.uuid)
        if len(via_paging) == 5:
            break
    one_page = [s.uuid for s in client.servers.list(limit=5).data]
    assert via_paging and via_paging == one_page[: len(via_paging)]


def test_v4_the_apis_refusals_are_the_typed_errors(client: Client, narrow: Client) -> None:
    with pytest.raises(NotFoundError):
        client.servers.view("1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed")
    with pytest.raises(InvalidRequestError):
        client.servers.list(cursor="not-a-cursor")
    with pytest.raises(PermissionDeniedError):
        narrow.domains.list()


def test_v5_the_last_open_incident_is_acknowledged_twice_then_resolved(client: Client) -> None:
    open_incidents = list(client.incidents.list(status=["open"], limit=50))
    if len(open_incidents) < 2:
        pytest.fail(
            "the seed's open incidents are used up: each run resolves one in each of PHP's, Node's and this suite "
            "(SDK 11 §3.6: AlarmingScenarioSeeder seeds three); run make backend-migrate-fresh-seed"
        )
    uuid = open_incidents[-1].uuid  # the last, never the first, which Node's V5 takes at the same time
    assert client.incidents.acknowledge(uuid).changed is True
    assert client.incidents.acknowledge(uuid).changed is False
    resolved = client.incidents.resolve(uuid)
    assert resolved.changed is True and resolved.resolution is not None


def test_v6_an_expiry_scan_is_keyed_repeated_refused_with_a_fresh_key_and_waited_for(client: Client) -> None:
    scan = None
    uuid = ""
    cooling = 0
    for domain in client.domains.list():
        uuid = domain.uuid
        try:
            scan = client.domains.run_scan(uuid, "expiry", request_options={"idempotency_key": f"sdk-it-python-{RUN}-{uuid}"})
            break
        except RateLimitError:
            cooling += 1
    if scan is None:
        pytest.fail(f"every domain is cooling from an earlier run ({cooling}): wait ten minutes or re-seed")
    again = client.domains.with_raw_response.run_scan(uuid, "expiry", request_options={"idempotency_key": f"sdk-it-python-{RUN}-{uuid}"})
    assert again.parse().scan_uuid == scan.scan_uuid and again.replayed is True
    with pytest.raises(RateLimitError) as refused:
        client.domains.run_scan(uuid, "expiry", request_options={"idempotency_key": f"sdk-it-python-{RUN}-{uuid}-fresh"})
    assert refused.value.retry_after is not None and 1 <= refused.value.retry_after <= 600
    done = client.scans.wait_until_finished(scan.scan_uuid, timeout=180)
    assert done.status not in ("queued", "running")


def test_v7_request_answers_what_the_generated_method_does(client: Client) -> None:
    server = first_uuid(client, "servers")
    assert server != ""
    envelope = client.request("GET", "/servers/{server_uuid}/ports", params={"server_uuid": server})
    generated = client.servers.ports(server)
    assert envelope["data"] == [p.to_dict() for p in generated.data]


def test_v8_metrics_are_pushed_twice_with_one_key_and_listed(client: Client) -> None:
    key = f"sdk-it-python-metrics-{RUN}"
    points = [{"metric": "sdk.it.python.push", "metric_type": "count", "value": 3}, {"metric": "sdk.it.python.level", "metric_type": "level", "value": 812}]
    first = busy("V8", lambda: client.ingest.metrics.push(points, idempotency_key=key))
    second = client.ingest.metrics.push(points, idempotency_key=key)
    for result in (first, second):  # a new key is created awaiting approval and stores nothing, so the repeat is refused the same way
        assert result.accepted is False and result.count == 0 and result.sent == 2
        assert result.rejected["metric_awaiting_approval"] == 2 and result.rejected_total() == 2
    assert first.batch_ids
    listed = {m.key: m.status for m in client.ingest.metrics.list().metrics}
    for name in ("sdk.it.python.push", "sdk.it.python.level"):
        assert listed.get(name)


def test_v9_logs_are_pushed_under_one_key_twice_and_found_once_each(client: Client) -> None:
    key = f"sdk-it-python-logs-{RUN}"
    lines = [
        {"message": f"sdk-it-python {RUN} first", "log_level": "info", "stream_name": "sdk-it-python"},
        {"message": f"sdk-it-python {RUN} second", "log_level": "info", "stream_name": "sdk-it-python"},
    ]
    first = client.ingest.logs.push(lines, idempotency_key=key)
    second = client.ingest.logs.push(lines, idempotency_key=key)
    assert first.accepted is True and first.count == 2 and second.batch_ids == first.batch_ids
    found = until(
        lambda: [m.message for m in client.logs.search(source_uuids=[env("WT15_IT_LOG_SOURCE_UUID")], streams=["sdk-it-python"], search=RUN, period="1h").data],
        lambda messages: len(messages) >= 2,
    )
    assert len([m for m in found if "first" in m]) == 1 and len([m for m in found if "second" in m]) == 1


def test_v10_an_ingest_token_in_the_api_key_slot_is_refused_before_any_request() -> None:
    with pytest.raises(ConfigurationError):
        Client(api_key=env("WT15_METRICS_TOKEN"))


def test_v11_an_aggregator_on_the_metrics_token_flushes_a_final_report_and_the_metric_is_listed(client: Client) -> None:
    busy(
        "V11",
        lambda: client.ingest.metrics.push(
            [{"metric": "sdk.it.python.agg", "metric_type": "count", "value": 1}, {"metric": "sdk.it.python.heartbeat", "metric_type": "count", "value": 1}],
            idempotency_key=f"sdk-it-python-register-{RUN}",
        ),
    )
    aggregator = Aggregator(client, heartbeat="sdk.it.python.heartbeat", allow_list={"sdk.it.python.agg": "count", "sdk.it.python.heartbeat": "count"}, flush_interval=None)
    aggregator.increment("sdk.it.python.agg", 2)
    report = aggregator.flush(final=True)
    assert report.status == "flushed" and report.buckets_sent >= 1 and report.stop_reason is None
    assert set(report.rejected) <= {"metric_awaiting_approval"}  # its points are either stored or refused for approval, no other reason
    assert "sdk.it.python.agg" in [m.key for m in client.ingest.metrics.list().metrics]
    aggregator.close()


def test_v12_a_log_handler_ships_a_line_that_log_search_then_finds(client: Client) -> None:
    handler = WatchTower15Handler(client, stream="sdk-it-python", flush_interval=None)
    logger = logging.Logger("sdk-it-python-live", logging.INFO)
    logger.addHandler(handler)
    logger.info("sdk-it-python %s from the handler", RUN)
    report = handler.drain()
    assert report.lines_sent == 1 and report.not_sent == {}
    found = until(
        lambda: [m.message for m in client.logs.search(source_uuids=[env("WT15_IT_LOG_SOURCE_UUID")], streams=["sdk-it-python"], search=f"{RUN} from the handler", period="1h").data],
        lambda messages: any("from the handler" in m for m in messages),
    )
    assert any("from the handler" in m for m in found)


def test_v13_the_async_client_answers_v1_and_v3_and_pushes_a_point(async_http: httpx2.AsyncClient, client: Client) -> None:
    async def main() -> None:
        async_client = AsyncClient.from_environment(async_http_client=async_http)
        me = await async_client.me()
        assert me.organisation.uuid == env("WT15_IT_ORGANISATION_UUID") and me.key.scopes
        via_paging: list[str] = []
        async for server in async_client.servers.list(limit=2):
            via_paging.append(server.uuid)
            if len(via_paging) == 5:
                break
        page = await async_client.servers.list(limit=5)
        assert via_paging and via_paging == [s.uuid for s in page.data][: len(via_paging)]
        key = f"sdk-it-python-async-{RUN}"
        points = [{"metric": "sdk.it.python.async", "metric_type": "count", "value": 1}]
        first = await busy_async("V13", lambda: async_client.ingest.metrics.push(points, idempotency_key=key))
        second = await async_client.ingest.metrics.push(points, idempotency_key=key)
        for result in (first, second):
            assert result.accepted is False and result.count == 0 and result.sent == 1 and result.rejected["metric_awaiting_approval"] == 1
        assert first.batch_ids
        await async_http.aclose()

    asyncio.run(main())
    assert {m.key: m.status for m in client.ingest.metrics.list().metrics}.get("sdk.it.python.async")


def test_v14_the_user_agent_names_watchtower15_python(client: Client) -> None:
    assert client._user_agent.build().startswith("watchtower15-python/")  # type: ignore[attr-defined]
    assert client.with_raw_response.me().status_code == 200
