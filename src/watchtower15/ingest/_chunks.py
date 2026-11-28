"""Chunks and keys of a push (Plan WT15-SDK-00014 D16): items cut by count and by UTF-8 bytes, each chunk gzipped with a fixed header and keyed, and the answers folded into an `IngestResult`."""

from __future__ import annotations

import gzip
import hashlib
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from watchtower15._http._response import ResponseInfo
from watchtower15._http._sender import Answer
from watchtower15.errors import APIError, InvalidPayloadError
from watchtower15.ingest._result import IngestResult

_KEY = re.compile(r"[!-~]{1,100}")
KEY_PREFIX = "wt15py-"


@dataclass(frozen=True, slots=True)
class Chunk:
    """One request: its JSON, its item count, and whether it holds a point old enough to be keyed by its content alone."""

    json: str
    count: int
    backfill: bool

    def body(self) -> bytes:
        """`gzip` at level 6 with the header's time at 0, so a chunk rebuilt later is the same bytes (AGG-04); no `Content-Encoding` is sent."""
        return gzip.compress(self.json.encode("utf-8"), compresslevel=6, mtime=0)


def check_caller_key(key: str | None) -> None:
    """A caller's key is 1 to 100 visible ASCII characters with no space (ING-07), else `InvalidPayloadError` before anything is sent."""
    if key is not None and (not isinstance(key, str) or _KEY.fullmatch(key) is None):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise InvalidPayloadError("The idempotency key must be 1 to 100 printable ASCII characters, with no space.")


def plan(items: Sequence[str], backfill: Sequence[bool], envelope: str, max_items: int, max_bytes: int) -> list[Chunk]:
    """Cut `items` (each already JSON text) into chunks: at most `max_items` each and `{"<envelope>":[...]}` at most `max_bytes` UTF-8 bytes; one item over the cap is refused."""
    opening = '{"' + envelope + '":['
    overhead = len(opening.encode("utf-8")) + 2
    sizes = [len(item.encode("utf-8")) for item in items]
    for index, size in enumerate(sizes):
        if size + overhead > max_bytes:
            raise InvalidPayloadError(f"Item {index} is {size} bytes encoded, over the {max_bytes}-byte cap of one request.")
    chunks: list[Chunk] = []
    current: list[str] = []
    total = overhead
    old = False
    for index, item in enumerate(items):
        add = sizes[index] + (0 if not current else 1)
        if current and (len(current) >= max_items or total + add > max_bytes):
            chunks.append(Chunk(opening + ",".join(current) + "]}", len(current), old))
            current, total, old, add = [], overhead, False, sizes[index]
        current.append(item)
        total += add
        old = old or bool(backfill[index])
    chunks.append(Chunk(opening + ",".join(current) + "]}", len(current), old))
    return chunks


class Keys:
    """The `Idempotency-Key` of each chunk of one call."""

    def __init__(self, token_hash: str, caller_key: str | None, chunks: int) -> None:
        self._token_hash = token_hash
        self._caller = caller_key
        self._chunks = chunks
        self._nonce = os.urandom(16).hex()

    def of(self, index: int, chunk: Chunk) -> str:
        """A caller's key as given for one chunk and `<key>/<index>` for several; else `wt15py-` and the SHA-256 of the token's hash, the index and the chunk's hash, with the call's nonce
        unless the chunk holds a point older than the backfill age (then the key is its content's, so a rebuilt bucket is keyed as its first send)."""
        if self._caller is not None:
            return self._caller if self._chunks == 1 else f"{self._caller}/{index}"
        material = f"{self._token_hash}\n{index}\n{hashlib.sha256(chunk.json.encode('utf-8')).hexdigest()}"
        if not chunk.backfill:
            material += "\n" + self._nonce
        return KEY_PREFIX + hashlib.sha256(material.encode("utf-8")).hexdigest()


class Run:
    """The answers of one call, folded as they arrive; a failing chunk raises with what the chunks before it did."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.accepted = False
        self.count = 0
        self.sent = 0
        self.rejected = IngestResult.empty(kind).rejected
        self.batch_ids: list[str] = []
        self.keys: list[str] = []
        self.raw: list[dict[str, Any]] = []
        self.done = 0
        self.response: ResponseInfo | None = None

    def add(self, chunk: Chunk, key: str, answer: Answer) -> None:
        """Fold in the answer of one chunk."""
        inner = answer.data.get("data")
        data: dict[str, Any] = cast("dict[str, Any]", inner) if isinstance(inner, dict) else {}
        self.done += 1
        self.sent += chunk.count
        self.accepted = self.accepted or data.get("accepted") is True
        number = data.get("points" if self.kind == "metrics" else "lines", 0)
        self.count += number if isinstance(number, int) and not isinstance(number, bool) else 0
        batch = data.get("batch_id")
        if isinstance(batch, str):
            self.batch_ids.append(batch)
        self.keys.append(key)
        self.raw.append(data)
        self.response = answer.info
        rejected = data.get("rejected")
        if self.kind == "metrics" and isinstance(rejected, dict):
            for reason, value in rejected.items():  # pyright: ignore[reportUnknownVariableType]
                if isinstance(reason, str) and isinstance(value, int) and not isinstance(value, bool):
                    self.rejected[reason] = self.rejected.get(reason, 0) + value

    def result(self) -> IngestResult:
        return IngestResult(self.kind, self.accepted, self.count, self.sent, self.rejected, self.batch_ids, self.keys, self.done, self.raw, self.response)

    def fail(self, error: APIError) -> None:
        """Attach what the chunks before the failing one did, when any were sent."""
        if self.done > 0:
            error.partial_result = self.result()
