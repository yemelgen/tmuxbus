"""Local embedding contracts, model identity, and validated vector storage."""

import hashlib
import json
import math
import struct
from collections.abc import Iterable
from typing import Protocol

from contracts import JsonObject
from exceptions import BusError
from models.memory import EmbeddedChunk, Memory

DIMENSIONS = 1024
CHUNK_TOKENS = 512
CHUNK_OVERLAP = 64
QUERY_INSTRUCTION = (
    "Given a search query, retrieve relevant project decisions, constraints, "
    "conventions, lessons, and facts."
)


class Embedder(Protocol):
    fingerprint: str
    metadata: JsonObject

    @property
    def alive(self) -> bool: ...

    def chunks(self, content: str) -> Iterable[EmbeddedChunk]: ...
    def query(self, query: str) -> list[float]: ...
    def close(self) -> None: ...


def embedding_text(entry: Memory) -> str:
    return "\n".join(
        (entry["title"], " ".join([*entry["tags"], *entry["entities"]]), entry["content"])
    )


def content_hash(entry: Memory) -> str:
    return hashlib.sha256(embedding_text(entry).encode("utf-8")).hexdigest()


def fingerprint(metadata: JsonObject) -> str:
    encoded = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def normalized(vector: list[float]) -> list[float]:
    if (
        not isinstance(vector, list)
        or len(vector) != DIMENSIONS
        or any(isinstance(x, bool) or not isinstance(x, (float, int)) for x in vector)
        or not all(math.isfinite(x) for x in vector)
    ):
        raise BusError("Embedding runtime returned an invalid 1024-dimensional vector")
    norm = math.hypot(*vector)
    if not math.isfinite(norm) or norm == 0:
        raise BusError("Embedding runtime returned a zero or non-finite vector")
    return [x / norm for x in vector]


def vector_blob(vector: list[float]) -> bytes:
    return struct.pack(f"{DIMENSIONS}f", *normalized(vector))
