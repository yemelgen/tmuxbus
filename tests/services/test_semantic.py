import threading
from pathlib import Path

import pytest

from config import EmbeddingSettings
from contracts import JsonObject
from exceptions import BusError
from models.embeddings import Embedder
from models.memory import EmbeddedChunk, MemorySource
from services.bus import Bus
from services.semantic import MemorySemantic
from tests.harness.embeddings import FakeEmbedder


@pytest.fixture
def semantic(bus: Bus) -> MemorySemantic:
    pytest.importorskip("sqlite_vec")
    semantic = bus.memories.semantic
    semantic.activate(FakeEmbedder())
    return semantic


def _write(
    bus: Bus,
    scope: str,
    key: str,
    content: str,
    tags: list[str] | None = None,
    entities: list[str] | None = None,
) -> JsonObject:
    return bus.memories.write(
        scope,
        "owner",
        key,
        key,
        content,
        [MemorySource("observation:design")],
        tags=tags,
        entities=entities,
    )


def test_hybrid_search_finds_related_meaning_and_reports_index_lag(
    bus: Bus, semantic: MemorySemantic, tmp_path: Path
) -> None:
    scope = str(tmp_path / "project")
    expected = _write(bus, scope, "writes", "Idempotent operations prevent duplicates.")
    _write(bus, scope, "database", "Database concurrency uses SQLite.")
    pending = bus.memories.search(scope, "resend")
    assert pending["pending_embeddings"] == 2
    while semantic.process_one():
        pass
    result = bus.memories.search(scope, "resend")
    assert result["mode"] == "hybrid"
    assert result["records"][0]["id"] == expected["id"]
    assert result["records"][0]["match"]["mode"] == "semantic"
    assert result["pending_embeddings"] == 0
    assert result["model_fingerprint"]
    browse = bus.memories.search(scope, "")
    assert browse["mode"] == "keyword"
    assert browse["fallback_reason"] is None


def test_vector_scope_and_label_filters_apply_before_candidate_limit(
    bus: Bus, semantic: MemorySemantic, tmp_path: Path
) -> None:
    scope, other = str(tmp_path / "a"), str(tmp_path / "b")
    target = _write(
        bus, scope, "target", "Idempotent operations.", tags=["local"], entities=["writes"]
    )
    shared = _write(bus, "shared", "shared", "Idempotent operations.")
    assert semantic.jobs is not None
    backend = FakeEmbedder()
    target_job = semantic.jobs.claim()
    assert target_job is not None
    chunks = backend.chunks(target_job.content)
    chunks[0].vector[1] = 0.1
    assert semantic.jobs.publish(target_job, chunks)
    for index in range(201):
        _write(bus, other, f"other-{index}", "Idempotent operations.")
    while semantic.process_one():
        pass
    result = bus.memories.search(scope, "resend", tags=["LOCAL"], entities=["WRITES"], limit=1)
    assert [row["id"] for row in result["records"]] == [target["id"]]
    visible = bus.memories.search(scope, "resend", include_shared=True)
    assert {row["id"] for row in visible["records"]} == {target["id"], shared["id"]}
    assert not bus.memories.search(scope, "resend", tags=["remote"])["records"]


def test_extension_failure_falls_back_and_does_not_block_edits_or_archives(
    bus: Bus, semantic: MemorySemantic, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _write(bus, "shared", "writes", "Idempotent retry operations.")
    while semantic.process_one():
        pass

    def unavailable(db: object) -> None:
        raise BusError("sqlite-vec unavailable")

    monkeypatch.setattr("repositories.memory_vectors.load_vectors", unavailable)
    result = bus.memories.search("shared", "retry")
    assert result["mode"] == "keyword"
    assert result["fallback_reason"] == "sqlite-vec unavailable"
    bus.memories.update(
        "shared", entry["id"], "owner", "archive", 1, "No longer useful", {"status": "archived"}
    )
    assert not bus.memories.search("shared", "retry")["records"]


def test_unavailable_query_runtime_preserves_keyword_search(
    bus: Bus, semantic: MemorySemantic, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(bus, "shared", "writes", "Idempotent retry operations.")

    def fail(text: str) -> list[float]:
        raise BusError("Local model stopped")

    assert semantic.backend is not None
    monkeypatch.setattr(semantic.backend, "query", fail)
    result = bus.memories.search("shared", "retry")
    assert result["mode"] == "keyword"
    assert result["records"]
    assert result["fallback_reason"] == "Local model stopped"


def test_worker_startup_and_shutdown_do_not_block_keyword_operations(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = threading.Event()
    monkeypatch.setattr("services.semantic.load_vectors", lambda db: None)

    def wait_for_stop(settings: EmbeddingSettings, stop: threading.Event) -> Embedder:
        entered.set()
        stop.wait(10)
        raise BusError("Cancelled startup")

    semantic = MemorySemantic(
        bus.store, EmbeddingSettings(tmp_path / "model.gguf"), factory=wait_for_stop
    )
    bus.memories.semantic = semantic
    semantic.start()
    try:
        assert entered.wait(2)
        _write(bus, "shared", "writes", "Idempotent retry operations.")
        assert bus.memories.search("shared", "retry")["mode"] == "keyword"
    finally:
        semantic.stop()
    assert semantic.state == "stopped"


def test_multi_chunk_memory_is_deduplicated_and_uses_best_excerpt(
    bus: Bus, semantic: MemorySemantic
) -> None:
    entry = _write(bus, "shared", "writes", "Idempotent operations.")
    assert semantic.jobs is not None
    job = semantic.jobs.claim()
    assert job is not None
    backend = FakeEmbedder()
    assert semantic.jobs.publish(
        job,
        [
            EmbeddedChunk("Unrelated database details", backend.query("database")),
            EmbeddedChunk("The relevant idempotent operation", backend.query("resend")),
        ],
    )
    result = bus.memories.search("shared", "resend")
    assert len(result["records"]) == 1
    assert result["records"][0]["id"] == entry["id"]
    assert result["records"][0]["excerpt"] == "The relevant idempotent operation"
