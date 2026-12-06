# watchtower15

The WatchTower15 SDK for Python: the public REST API, custom-metric and log ingest, an aggregator, a `logging` handler, and integrations for Django, FastAPI, Flask and Celery. Sync and async, fully typed.

```sh
pip install watchtower15
pip install "watchtower15[django]"   # or [fastapi], [flask], [celery]
```

Python 3.11 or later. The only dependency of the core is `httpx2`; each extra adds its framework's floor.

## Quick start

```python
from watchtower15 import Client

client = Client(api_key="wt15ak_...")      # or Client.from_environment()
print(client.me())
scan = client.scans.view("<scan uuid>")
```

```python
import asyncio
from watchtower15 import AsyncClient

async def main() -> None:
    async with AsyncClient.from_environment() as client:
        print(await client.me())

asyncio.run(main())
```

Metrics and logs:

```python
import logging
from watchtower15 import Client
from watchtower15.integrations.logging import WatchTower15Handler
from watchtower15.metrics import Aggregator

client = Client.from_environment()
metrics = Aggregator(client, allow_list={"checkout_total": "count"})
metrics.increment("checkout_total")

logging.getLogger().addHandler(WatchTower15Handler(client))
```

## Paging

A list method answers a page: `data`, `total` and `meta`, `has_next_page()` and `get_next_page()`, and iterating it walks every item of every page, fetching the next page only when it reaches it. Most lists page by number: a page carries `current_page`, `per_page` and `last_page`, and the next one is asked for with `page`, the same params kept (`per_page` sets the page size; `limit` is the same). Log search and a service's scans and runs page by time: a page carries `next_cursor`, sent back as `cursor`. `has_next_page()`, `get_next_page()` and iteration follow whichever form the answer has.

### Paging in 1.0.1

The API's page lists moved from `cursor` and `next_cursor` to `page` and `per_page`, and answer `current_page`, `per_page`, `last_page` and `total`; log search and a service's scans and runs keep their cursor. 1.0.1 reads both forms, and a page gains `current_page`, `per_page` and `last_page`. The list methods' params lose `cursor` and gain `page` and `per_page`. 1.0.0 sees no `next_cursor` on a page list and stops after its first page, without an error: upgrade. WatchTower15 ships this as a patch, although the policy below makes a change to the params a major release, because the API changed its lists.

## The three credentials

| Credential | Argument | Variable | Used for |
|---|---|---|---|
| API key | `api_key` | `WT15_API_KEY` | the REST API |
| Metrics token | `metrics_token` | `WT15_METRICS_TOKEN` | custom-metric ingest |
| Logs token | `logs_token` | `WT15_LOGS_TOKEN` | log ingest |

`WT15_API_URL` and `WT15_INGEST_URL` override the two hosts. Each credential is checked locally for its shape, and one given as the wrong kind is refused before any request. A host with the WatchTower15 agent installed is better served by the agent's file tail for logs.

## Guides

<https://developer.watchtower15.com/sdks/python/>: [configuration](https://developer.watchtower15.com/sdks/python/configuration/), [the REST API](https://developer.watchtower15.com/sdks/python/api/), [custom metrics](https://developer.watchtower15.com/sdks/python/metrics/), [logs](https://developer.watchtower15.com/sdks/python/logs/), [Django](https://developer.watchtower15.com/sdks/python/django/), [FastAPI](https://developer.watchtower15.com/sdks/python/fastapi/), [Flask](https://developer.watchtower15.com/sdks/python/flask/), [Celery](https://developer.watchtower15.com/sdks/python/celery/), [servers, workers and serverless](https://developer.watchtower15.com/sdks/python/deployment/) and [testing your integration](https://developer.watchtower15.com/sdks/python/testing/).

**Read-only split: pull requests are not accepted.** This repository is split from a private monorepo on each published release; a change made here would be overwritten. Report a problem by email to contact@watchtower15.com.

## Changes in 1.0.6

1.0.6 follows the public API's listing and search standard: `domains` loses its `registrar` filter, the Audit list takes `search`, and every `search`
is 3 characters or more.

## Changes in 1.0.5

1.0.5 follows the public API's retirement of the single-check path: a Service is judged on its runs alone, and the fields and the
endpoint that served the old check results are gone. WatchTower15 chose to ship the removals as a patch, although the policy below
makes such a change a major release, because the API removed them and 1.0.4's Services types no longer described a Service or a
test run.

- **Removed.** `services.scans()` (`GET /v1/services/{service_uuid}/scans`), the `ServicesScansItem` and `ServicesScansMeta` models
  and the `ServicesScansType` enum. `latest_reachability` and `latest_response` (and their `Services…LatestReachability` and
  `Services…LatestResponse` types) are gone from every Service type. `result` (the `Services…TestRunsStartNewResult`,
  `…StartSavedResult` and `…ViewResult` types) is gone from a test run. `with_parameters` is gone from
  `services.collector_preview()`.
- **Changed.** A Service carries `last_run` instead: `at`, `duration_ms`, `verdict` (`failing`, `passing`, `pending` or `refused`),
  `failed_reason`, `failed_reason_text` and `failed_step` (`name`, `position`, `uuid`).
- **Added.** `free`, a new value of the `AccountType` enum (the organisation's billing source: the Free plan).

## Support policy

- **Python.** Every Python minor from 3.11 is supported until its own end of life (python.org's dates; 3.11's is October 2027). Dropping one is a minor release, announced in the release before it. A new minor joins the tested matrix by its general availability (3.16: October 2027). The free-threaded build is tested from 3.14.
- **Frameworks.** Django 5.2 LTS and 6.x; FastAPI 0.133 and later on Starlette 1.0; Flask 3; Celery 5 from 5.3.1. A version is dropped in the first minor release after its own support ends; a new major joins in a minor release.
- **Versions.** Semantic Versioning, independent of the API's `v1`. A new API operation is a minor release; a change to the SDK's own signatures or types is a major one; a generated name never changes. One distribution, extras included, at one version.
- **Typing.** The package is typed (`py.typed`) and checked with pyright in strict mode, the framework integrations included (against Django's and Celery's community stubs and FastAPI's, Starlette's and Flask's own types).
- **Tested.** As `make sdk-tests LANG=python` runs them:

  | Cell | Python | Line |
  |---|---|---|
  | core | 3.11 (httpx2 at its floor) and 3.15 | the unit suite, the conformance suite |
  | core, free-threaded | 3.14t | the free-threaded recipe |
  | `[django]` | 3.11 and 3.15 | Django 5.2 and Django 6 |
  | `[fastapi]` | 3.11 and 3.15 | FastAPI 0.133 with Starlette 1.0.0, and the newest |
  | `[flask]` | 3.11 and 3.15 | Flask 3.0.0 and the newest |
  | `[celery]` | 3.11 and 3.15 | Celery 5.3.1 and the newest |
  | recipes | 3.15 | structlog, loguru, gunicorn |

- **Security fixes** ship in the newest minor as a patch release at once; report a vulnerability to the address in `SECURITY.md`.

## What becomes public

This folder's whole history: its commit subjects and their authors, in the public repository `watchtower15/watchtower15-python`.
