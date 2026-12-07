"""Scoped vector candidates and index readiness queries."""

import sqlite3

from contracts import JsonObject
from db.vectors import load_vectors
from exceptions import BusError
from models.embeddings import vector_blob
from repositories.memory import memory_from_snapshot
from repositories.memory_search import filters
from utils.memory import present


def candidates(
    db: sqlite3.Connection,
    scopes: list[str],
    model: str,
    vector: list[float],
    kind: str | None,
    tags: list[str],
    entities: list[str],
    limit: int,
) -> list[JsonObject]:
    load_vectors(db)
    if not db.execute(
        "SELECT 1 FROM memory_embedding_models WHERE fingerprint=? AND active=1",
        (model,),
    ).fetchone():
        raise BusError("The active embedding model changed; retry the search")
    where, params = filters(scopes, kind, tags, entities)
    where.extend(["v.model=?", "length(v.vector)=4096"])
    params.append(model)
    rows = db.execute(
        "SELECT m.id,m.snapshot,v.excerpt,min(vec_distance_cosine(v.vector,?)) AS distance "
        "FROM memory_items m JOIN memory_vectors v ON v.memory_id=m.id AND v.version=m.version "
        f"WHERE {' AND '.join(where)} GROUP BY m.id ORDER BY distance,m.id LIMIT ?",
        (vector_blob(vector), *params, limit),
    ).fetchall()
    result = []
    for row in rows:
        entry = present(memory_from_snapshot(row["snapshot"]))
        entry.pop("content")
        entry["excerpt"] = row["excerpt"]
        entry["match"] = {"mode": "semantic", "cosine_distance": row["distance"]}
        result.append(entry)
    return result


def pending(db: sqlite3.Connection, scopes: list[str], model: str) -> int:
    return int(
        db.execute(
            "SELECT count(*) FROM memory_index_jobs j JOIN memory_items m ON m.id=j.memory_id "
            f"WHERE m.scope IN ({','.join('?' for _ in scopes)}) AND j.model=? "
            "AND j.status IN ('pending','running') "
            "AND j.version=m.version AND m.status='active'",
            (*scopes, model),
        ).fetchone()[0]
    )
