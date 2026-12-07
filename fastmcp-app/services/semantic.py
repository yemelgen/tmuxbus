"""Background local indexing and scoped hybrid keyword/vector retrieval."""

import logging
import sqlite3
import threading
from collections.abc import Callable

import repositories.memory_search as memory_search
from adapters.llama import LocalQwen
from config import EmbeddingSettings
from contracts import JsonObject
from db.vectors import load_vectors
from exceptions import BusError
from models.embeddings import Embedder
from models.memory import EmbeddedChunk
from repositories import memory_vectors as vectors
from repositories.bus import Store
from repositories.memory_jobs import MemoryJobs
from services.indexing import keep_claim
from utils.memory import bounded_records

logger = logging.getLogger(__name__)
CANDIDATES = 200


class MemorySemantic:
    def __init__(
        self,
        store: Store,
        settings: EmbeddingSettings | None,
        factory: Callable[[EmbeddingSettings, threading.Event], Embedder] = LocalQwen,
    ) -> None:
        self.store = store
        self.settings = settings
        self.factory = factory
        self.backend: Embedder | None = None
        self.jobs: MemoryJobs | None = None
        self.state = "not_configured" if settings is None else "not_started"
        self.reason: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def activate(self, backend: Embedder) -> None:
        jobs = MemoryJobs(self.store, backend.fingerprint)
        with jobs.connection() as db:
            load_vectors(db)
        jobs.register(backend.metadata)
        self.jobs = jobs
        self.backend = backend
        self.state = "ready"
        self.reason = None

    def process_one(self) -> bool:
        jobs, backend = self.jobs, self.backend
        if jobs is None or backend is None:
            return False
        job = jobs.claim()
        if job is None:
            return False
        try:
            chunks: list[EmbeddedChunk] = []
            with keep_claim(jobs, job) as lost:
                for chunk in backend.chunks(job.content):
                    if lost.is_set() or self._stop.is_set() or not jobs.renew(job):
                        jobs.retry(job)
                        return True
                    chunks.append(chunk)
                    if len(chunks) > 147:
                        raise BusError("Embedding runtime exceeded the chunk limit")
                if not lost.is_set() and not self._stop.is_set():
                    jobs.publish(job, chunks)
                else:
                    jobs.retry(job)
        except Exception:
            jobs.retry(job)
            logger.warning("Local memory indexing failed; its durable job will retry")
        return True

    def start(self) -> None:
        if self.settings is None or (self._thread is not None and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="memory-index", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        assert self.settings is not None
        while not self._stop.is_set():
            backend: Embedder | None = None
            try:
                self.state = "loading"
                with self.store.connection() as db:
                    load_vectors(db)
                backend = self.factory(self.settings, self._stop)
                if self._stop.is_set():
                    break
                self.activate(backend)
                while not self._stop.is_set():
                    if not backend.alive:
                        raise BusError("Local embedding runtime stopped")
                    if not self.process_one():
                        self._stop.wait(1)
            except Exception as error:
                self.state = "unavailable"
                self.reason = (
                    str(error) if isinstance(error, BusError) else "Local model startup failed"
                )
                logger.warning("Local semantic memory unavailable; keyword search remains active")
            finally:
                self.backend = None
                if backend is not None:
                    backend.close()
            self._stop.wait(30)

    def stop(self) -> None:
        self._stop.set()
        backend, self.backend = self.backend, None
        if backend is not None:
            backend.close()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.state = "stopped" if self.settings is not None else "not_configured"

    def query(self, text: str) -> tuple[Embedder | None, list[float] | None, str | None]:
        backend = self.backend
        if not text.strip():
            return None, None, None
        if backend is None:
            return (
                None,
                None,
                self.reason
                or (
                    "Local embeddings are not configured"
                    if self.settings is None
                    else "Local embedding model is not ready"
                ),
            )
        try:
            return backend, backend.query(text), None
        except Exception as error:
            reason = str(error) if isinstance(error, BusError) else "Local query embedding failed"
            return None, None, reason

    def search(
        self,
        db: sqlite3.Connection,
        scopes: list[str],
        query: str,
        kind: str | None,
        tags: list[str],
        entities: list[str],
        limit: int,
        offset: int,
        backend: Embedder,
        vector: list[float],
    ) -> JsonObject:
        semantic = vectors.candidates(
            db, scopes, backend.fingerprint, vector, kind, tags, entities, CANDIDATES
        )
        keywords = memory_search.candidates(db, scopes, query, kind, tags, entities, CANDIDATES - 1)
        scores: dict[str, float] = {}
        entries: dict[str, JsonObject] = {}
        for channel in (keywords, semantic):
            for rank, entry in enumerate(channel, 1):
                identifier = entry["id"]
                scores[identifier] = scores.get(identifier, 0) + 1 / (60 + rank)
                if identifier in entries:
                    entries[identifier]["match"].update(entry["match"])
                    entries[identifier]["match"]["mode"] = "hybrid"
                else:
                    entries[identifier] = entry
        ordered = sorted(entries, key=lambda identifier: (-scores[identifier], identifier))
        ranked = [
            {**entries[identifier], "rank_score": scores[identifier]} for identifier in ordered
        ]
        pending = vectors.pending(db, scopes, backend.fingerprint)
        result = bounded_records(
            ranked[offset:],
            {
                "scopes": scopes,
                "mode": "hybrid",
                "semantic_status": "ready",
                "pending_embeddings": pending,
                "model_fingerprint": backend.fingerprint,
                "candidate_limit": CANDIDATES,
                "fallback_reason": "Some memories await embeddings" if pending else None,
            },
            limit,
        )
        result["next_offset"] = offset + len(result["records"]) if result["has_more"] else None
        return result
