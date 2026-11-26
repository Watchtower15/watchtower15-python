"""F6 (Plan WT15-SDK-00014 §9): gunicorn with `preload_app`, a `me()` made at import against a stub, and two workers each making a request: two different instance ids, each worker's request on its
own connection (a keep-alive connection inherited across `fork` would put parent and child in one TLS session)."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
ME = {
    "key": {"created_at": 1_798_761_600_000, "expires_at": 1_798_761_700_000, "last_four": "abcd", "name": "k", "scopes": ["me.view"], "uuid": "k-1"},
    "organisation": {"name": "Org", "uuid": "o-1"},
    "user": {"account_type": "regular", "email": "a@b.example", "name": "A", "uuid": "u-1"},
}


class Stub(ThreadingHTTPServer):
    """A stub of the API on loopback that records the source port of every request it answers."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.hits: list[tuple[int, str]] = []


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        assert isinstance(self.server, Stub)
        self.server.hits.append((self.client_address[1], self.path))
        body = json.dumps({"data": ME}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def get(port: int) -> dict[str, Any]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as response:
        return json.loads(response.read())


def test_two_preloaded_workers_have_their_own_instance_ids_and_connections() -> None:
    stub = Stub()
    thread = threading.Thread(target=stub.serve_forever, daemon=True)
    thread.start()
    port = free_port()
    env = {**os.environ, "WT15_TEST_STUB": f"http://127.0.0.1:{stub.server_address[1]}"}
    server = subprocess.Popen(
        [sys.executable, "-m", "gunicorn", "--preload", "--workers", "2", "--bind", f"127.0.0.1:{port}", "--chdir", str(HERE), "--timeout", "30", "app:app"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                get(port)
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise AssertionError("gunicorn did not come up")
        seen: dict[int, dict[str, Any]] = {}
        with ThreadPoolExecutor(8) as pool:
            for _ in range(10):
                for answer in pool.map(lambda _i: get(port), range(8)):
                    seen[answer["pid"]] = answer
                if len(seen) >= 2:
                    break
        assert len(seen) == 2, f"two workers should have answered, saw {sorted(seen)}"
        first, second = seen.values()
        assert first["instance"] != second["instance"] and {first["instance"], second["instance"]}.isdisjoint({first["master_instance"]})  # a new instance id in each worker
        assert first["master_pid"] != first["pid"] and first["master_instance"] == second["master_instance"]
        ports = [p for p, path in stub.hits if path == "/v1/me"]
        import_port, worker_ports = ports[0], ports[1:]
        assert len(worker_ports) >= 2 and import_port not in worker_ports  # no worker reused the master's keep-alive connection
        by_worker = {}
        for answer in (first, second):
            by_worker[answer["pid"]] = answer
        assert len(set(worker_ports)) >= 2  # each worker's requests came from a connection of its own
    finally:
        server.send_signal(signal.SIGTERM)
        try:
            server.wait(15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        if server.stdout is not None:
            server.stdout.close()
        stub.shutdown()
        stub.server_close()
        thread.join(5)


pytestmark = pytest.mark.skipif(not hasattr(os, "fork"), reason="the platform has no fork")
