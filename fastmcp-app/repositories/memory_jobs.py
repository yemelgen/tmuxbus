"""Durable embedding jobs and fenced publication using ordinary SQLite tables."""

import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from contracts import JsonObject
from exceptions import BusError
from models.embeddings import content_hash, embedding_text, vector_blob
from models.memory import EmbeddedChunk, IndexJob, Memory
from repositories.bus import Store

LEASE_SECONDS = 90


def queue_revision(db: sqlite3.Connection, entry: Memory) -> None:
    """Invalidate obsolete work and queue active models in the caller's transaction."""
    db.execute(
        "UPDATE memory_index_jobs SET status='obsolete',claim_token=NULL,lease_expires_at=NULL "
        "WHERE memory_id=? AND (version!=? OR ?!='active')",
        (entry["id"], entry["version"], entry["status"]),
    )
    if entry["status"] != "active":
        db.execute("DELETE FROM memory_vectors WHERE memory_id=?", (entry["id"],))
        return
    digest = content_hash(entry)
    # Metadata-only revisions can reuse existing vectors without running the model.
    db.execute(
        "INSERT OR IGNORE INTO memory_vectors "
        "SELECT memory_id,?,model,content_hash,chunk,excerpt,vector FROM memory_vectors "
        "WHERE memory_id=? AND content_hash=?",
        (entry["version"], entry["id"], digest),
    )
    db.execute(
        "DELETE FROM memory_vectors WHERE memory_id=? AND (version!=? OR content_hash!=?)",
        (entry["id"], entry["version"], digest),
    )
    db.execute(
        "INSERT INTO memory_index_jobs(memory_id,version,model,content_hash) "
        "SELECT ?,?,fingerprint,? FROM memory_embedding_models e WHERE active=1 "
        "AND NOT EXISTS (SELECT 1 FROM memory_vectors v WHERE v.memory_id=? "
        "AND v.version=? AND v.model=e.fingerprint AND v.content_hash=?) "
        "ON CONFLICT(memory_id,version,model) DO UPDATE SET status='pending',"
        "claim_token=NULL,lease_expires_at=NULL,available_at=0,error='' "
        "WHERE memory_index_jobs.status IN ('done','obsolete')",
        (entry["id"], entry["version"], digest, entry["id"], entry["version"], digest),
    )


class MemoryJobs:
    def __init__(self, store: Store, model: str) -> None:
        self.store = store
        self.model = model

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with self.store.connection() as db:
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def register(self, metadata: JsonObject) -> None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE memory_embedding_models SET active=0")
            db.execute(
                "INSERT INTO memory_embedding_models VALUES (?,?,1) "
                "ON CONFLICT(fingerprint) DO UPDATE SET active=1",
                (self.model, json.dumps(metadata, sort_keys=True)),
            )
            db.execute(
                "UPDATE memory_index_jobs SET status='obsolete',claim_token=NULL,"
                "lease_expires_at=NULL WHERE model!=? AND status IN ('pending','running')",
                (self.model,),
            )
        after = ""
        while True:
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                rows = db.execute(
                    "SELECT id,snapshot FROM memory_items WHERE status='active' AND id>? "
                    "ORDER BY id LIMIT 100",
                    (after,),
                ).fetchall()
                if not rows:
                    return
                for row in rows:
                    entry: Memory = json.loads(row["snapshot"])
                    queue_revision(db, entry)
                after = rows[-1]["id"]

    def claim(self) -> IndexJob | None:
        now = time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT j.*,m.snapshot FROM memory_index_jobs j "
                "JOIN memory_items m ON m.id=j.memory_id AND m.version=j.version "
                "JOIN memory_embedding_models e ON e.fingerprint=j.model "
                "WHERE j.model=? AND e.active=1 AND m.status='active' AND "
                "((j.status='pending' AND j.available_at<=?) OR "
                "(j.status='running' AND j.lease_expires_at<=?)) ORDER BY j.id LIMIT 1",
                (self.model, now, now),
            ).fetchone()
            if row is None:
                return None
            token = uuid.uuid4().hex
            db.execute(
                "UPDATE memory_index_jobs SET status='running',claim_token=?,lease_expires_at=?,"
                "attempts=attempts+1,error='' WHERE id=?",
                (token, now + LEASE_SECONDS, row["id"]),
            )
            entry: Memory = json.loads(row["snapshot"])
            return IndexJob(
                row["id"],
                row["memory_id"],
                row["version"],
                row["model"],
                row["content_hash"],
                token,
                embedding_text(entry),
                row["attempts"] + 1,
            )

    @staticmethod
    def _owned(db: sqlite3.Connection, job: IndexJob) -> bool:
        row = db.execute(
            "SELECT m.snapshot FROM memory_index_jobs j JOIN memory_items m ON m.id=j.memory_id "
            "JOIN memory_embedding_models e ON e.fingerprint=j.model "
            "WHERE j.id=? AND j.claim_token=? AND j.status='running' AND j.lease_expires_at>? "
            "AND m.version=j.version AND m.status='active' AND e.active=1",
            (job.id, job.claim_token, time.time()),
        ).fetchone()
        if row is None:
            return False
        entry: Memory = json.loads(row["snapshot"])
        return content_hash(entry) == job.content_hash

    def renew(self, job: IndexJob) -> bool:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._owned(db, job):
                return False
            db.execute(
                "UPDATE memory_index_jobs SET lease_expires_at=? WHERE id=?",
                (time.time() + LEASE_SECONDS, job.id),
            )
            return True

    def publish(self, job: IndexJob, chunks: list[EmbeddedChunk]) -> bool:
        if not chunks or len(chunks) > 147:
            raise BusError("Embedding job must produce 1..147 bounded chunks")
        rows = []
        for index, chunk in enumerate(chunks):
            if not isinstance(chunk.excerpt, str) or len(chunk.excerpt) > 500:
                raise BusError("Embedding excerpts must contain at most 500 characters")
            rows.append(
                (
                    job.memory_id,
                    job.version,
                    job.model,
                    job.content_hash,
                    index,
                    chunk.excerpt,
                    vector_blob(chunk.vector),
                )
            )
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._owned(db, job):
                return False
            db.execute(
                "DELETE FROM memory_vectors WHERE memory_id=? AND model=?",
                (job.memory_id, job.model),
            )
            db.executemany("INSERT INTO memory_vectors VALUES (?,?,?,?,?,?,?)", rows)
            db.execute(
                "UPDATE memory_index_jobs SET status='done',claim_token=NULL,"
                "lease_expires_at=NULL,error='' WHERE id=?",
                (job.id,),
            )
            return True

    def retry(self, job: IndexJob) -> None:
        with self.connection() as db:
            db.execute(
                "UPDATE memory_index_jobs SET status='pending',claim_token=NULL,"
                "lease_expires_at=NULL,available_at=?,error='Local embedding generation failed' "
                "WHERE id=? AND claim_token=? AND status='running'",
                (time.time() + min(300, 2 ** min(job.attempts, 8)), job.id, job.claim_token),
            )

    def pending(self) -> int:
        with self.connection() as db:
            return int(
                db.execute(
                    "SELECT count(*) FROM memory_index_jobs WHERE model=? "
                    "AND status IN ('pending','running')",
                    (self.model,),
                ).fetchone()[0]
            )
