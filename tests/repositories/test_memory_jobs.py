import threading
import time
from pathlib import Path

import pytest

from contracts import JsonObject
from exceptions import BusError
from models.memory import EmbeddedChunk, MemorySource
from repositories.memory_jobs import MemoryJobs
from services.bus import Bus
from services.indexing import keep_claim
from tests.harness.embeddings import FakeEmbedder


def _write(bus: Bus, key: str = "decision") -> JsonObject:
    return bus.memories.write(
        "shared",
        "owner",
        key,
        "Idempotent writes",
        "Retry with a stable key.",
        [MemorySource("observation:design")],
    )


def test_register_backfills_existing_memory_and_new_revisions_queue_atomically(bus: Bus) -> None:
    entry = _write(bus)
    backend = FakeEmbedder()
    jobs = MemoryJobs(bus.store, backend.fingerprint)
    jobs.register(backend.metadata)
    first = jobs.claim()
    assert first is not None
    assert jobs.publish(first, backend.chunks(first.content))
    edited = bus.memories.update(
        "shared", entry["id"], "owner", "edit", 1, "Different lesson", {"content": "Database WAL"}
    )
    with jobs.connection() as db:
        assert db.execute("SELECT count(*) FROM memory_vectors").fetchone()[0] == 0
    second = jobs.claim()
    assert second is not None
    assert second.version == edited["version"]
    assert second.content_hash != first.content_hash
    assert not jobs.publish(first, backend.chunks(first.content))
    assert jobs.publish(second, backend.chunks(second.content))


def test_archive_and_model_switch_fence_old_claims(bus: Bus) -> None:
    entry = _write(bus)
    old = FakeEmbedder()
    jobs = MemoryJobs(bus.store, old.fingerprint)
    jobs.register(old.metadata)
    old_job = jobs.claim()
    assert old_job is not None
    newer = FakeEmbedder("two")
    current = MemoryJobs(bus.store, newer.fingerprint)
    current.register(newer.metadata)
    assert not jobs.publish(old_job, old.chunks(old_job.content))
    new_job = current.claim()
    assert new_job is not None
    bus.memories.update(
        "shared", entry["id"], "owner", "archive", 1, "Retired", {"status": "archived"}
    )
    assert not current.publish(new_job, newer.chunks(new_job.content))
    assert current.claim() is None


def test_expired_lease_cannot_publish_and_a_restart_reclaims_it(bus: Bus) -> None:
    _write(bus)
    backend = FakeEmbedder()
    jobs = MemoryJobs(bus.store, backend.fingerprint)
    jobs.register(backend.metadata)
    original = jobs.claim()
    assert original is not None
    with jobs.connection() as db:
        db.execute("UPDATE memory_index_jobs SET lease_expires_at=0 WHERE id=?", (original.id,))
    assert not jobs.renew(original)
    restarted = MemoryJobs(bus.store, backend.fingerprint)
    claimed = restarted.claim()
    assert claimed is not None
    assert claimed.claim_token != original.claim_token
    assert not jobs.publish(original, backend.chunks(original.content))
    assert restarted.publish(claimed, backend.chunks(claimed.content))


def test_slow_inference_keeps_its_lease_without_holding_a_write_lock(
    bus: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("repositories.memory_jobs.LEASE_SECONDS", 0.6)
    _write(bus)
    backend = FakeEmbedder()
    jobs = MemoryJobs(bus.store, backend.fingerprint)
    jobs.register(backend.metadata)
    job = jobs.claim()
    assert job is not None
    with keep_claim(jobs, job) as lost:
        threading.Event().wait(0.8)
        assert not lost.is_set()
        assert jobs.claim() is None
        _write(bus, "another")
        assert jobs.publish(job, backend.chunks(job.content))


def test_metadata_only_edits_reuse_vectors_without_new_inference(bus: Bus) -> None:
    entry = _write(bus)
    backend = FakeEmbedder()
    jobs = MemoryJobs(bus.store, backend.fingerprint)
    jobs.register(backend.metadata)
    job = jobs.claim()
    assert job is not None
    assert jobs.publish(job, backend.chunks(job.content))
    bus.memories.update(
        "shared",
        entry["id"],
        "owner",
        "review",
        1,
        "Schedule review",
        {"review_date": "2035-01-01"},
    )
    assert jobs.claim() is None
    with jobs.connection() as db:
        assert db.execute("SELECT version FROM memory_vectors").fetchone()[0] == 2


def test_failure_backoff_and_missing_vector_rebuild(bus: Bus) -> None:
    _write(bus)
    backend = FakeEmbedder()
    jobs = MemoryJobs(bus.store, backend.fingerprint)
    jobs.register(backend.metadata)
    job = jobs.claim()
    assert job is not None
    jobs.retry(job)
    assert jobs.claim() is None
    with jobs.connection() as db:
        assert db.execute("SELECT available_at FROM memory_index_jobs").fetchone()[0] > time.time()
        db.execute("UPDATE memory_index_jobs SET available_at=0")
    retried = jobs.claim()
    assert retried is not None
    assert jobs.publish(retried, backend.chunks(retried.content))
    with jobs.connection() as db:
        db.execute("DELETE FROM memory_vectors")
    jobs.register(backend.metadata)
    assert jobs.claim() is not None


@pytest.mark.parametrize(
    "vector",
    [[0.0] * 1024, [float("nan")] * 1024, [1.0] * 32],
    ids=["zero", "non-finite", "wrong-dimensions"],
)
def test_invalid_embedding_cannot_partially_publish(bus: Bus, vector: list[float]) -> None:
    _write(bus)
    backend = FakeEmbedder()
    jobs = MemoryJobs(bus.store, backend.fingerprint)
    jobs.register(backend.metadata)
    job = jobs.claim()
    assert job is not None
    with pytest.raises(BusError):
        jobs.publish(job, [EmbeddedChunk("excerpt", vector)])
    with jobs.connection() as db:
        assert db.execute("SELECT count(*) FROM memory_vectors").fetchone()[0] == 0


def test_semantic_schema_addition_preserves_keyword_memory(bus: Bus, tmp_path: Path) -> None:
    entry = _write(bus)
    with bus.store.connection() as db:
        for table in ("memory_vectors", "memory_index_jobs", "memory_embedding_models"):
            db.execute(f"DROP TABLE {table}")
    restarted = Bus(bus.config, bus.tmux)
    assert restarted.memories.get("shared", entry["id"])["memory"] == entry
    assert restarted.memories.search("shared", "retry")["records"][0]["id"] == entry["id"]
