"""Memory records and revisions on the caller's transaction."""

import json
import sqlite3

from contracts import JsonObject
from exceptions import BusError
from models.memory import (
    LinkEvent,
    Memory,
    MemoryLink,
)
from repositories.memory_jobs import queue_revision
from utils.memory import encode, memory_from_mapping, validate_entry


def find_mutation(
    db: sqlite3.Connection, scope: str, actor: str, retry_key: str
) -> tuple[str, JsonObject] | None:
    row = db.execute(
        "SELECT digest,result FROM memory_mutations WHERE scope=? AND actor=? AND retry_key=?",
        (scope, actor, retry_key),
    ).fetchone()
    return (row["digest"], json.loads(row["result"])) if row else None


def save_mutation(
    db: sqlite3.Connection, scope: str, actor: str, retry_key: str, digest: str, result: JsonObject
) -> None:
    db.execute(
        "INSERT INTO memory_mutations VALUES (?,?,?,?,?)",
        (scope, actor, retry_key, digest, encode(result)),
    )


def rebuild_search(db: sqlite3.Connection) -> int:
    db.execute("DELETE FROM memory_search")
    rows = db.execute("SELECT snapshot FROM memory_items WHERE status='active'").fetchall()
    for row in rows:
        entry = memory_from_snapshot(row["snapshot"])
        db.execute(
            "INSERT INTO memory_search VALUES (?,?,?,?,?)",
            (
                entry["id"],
                entry["scope"],
                entry["title"],
                entry["content"],
                " ".join([*entry["tags"], *entry["entities"]]),
            ),
        )
    return len(rows)


def memory_from_snapshot(snapshot: str) -> Memory:
    return memory_from_mapping(json.loads(snapshot))


def link_from_row(row: sqlite3.Row) -> MemoryLink:
    return MemoryLink(
        id=row["id"],
        source_id=row["source_id"],
        target_id=row["target_id"],
        relationship=row["relationship"],
        active=row["active"],
    )


def link_event_from_row(row: sqlite3.Row) -> LinkEvent:
    return LinkEvent(
        id=row["id"],
        link_id=row["link_id"],
        action=row["action"],
        actor=row["actor"],
        reason=row["reason"],
        source_version=row["source_version"],
        target_version=row["target_version"],
        created_at=row["created_at"],
        source_id=row["source_id"],
        target_id=row["target_id"],
        relationship=row["relationship"],
    )


def read_memory(db: sqlite3.Connection, memory_id: str, scopes: list[str]) -> Memory:
    row = db.execute("SELECT scope,snapshot FROM memory_items WHERE id=?", (memory_id,)).fetchone()
    if row is None or row["scope"] not in scopes:
        raise BusError("Memory not found in the requested scope")
    return memory_from_snapshot(row["snapshot"])


def save_revision(db: sqlite3.Connection, entry: Memory) -> None:
    """Save the head, immutable evidence, associations, and FTS view atomically."""
    validate_entry(entry)
    snapshot = encode(entry)
    db.execute(
        "INSERT INTO memory_items(id,scope,version,status,kind,title,content,snapshot) "
        "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
        "version=excluded.version,status=excluded.status,kind=excluded.kind,"
        "title=excluded.title,content=excluded.content,snapshot=excluded.snapshot",
        (
            entry["id"],
            entry["scope"],
            entry["version"],
            entry["status"],
            entry["kind"],
            entry["title"],
            entry["content"],
            snapshot,
        ),
    )
    db.execute(
        "INSERT INTO memory_revisions VALUES (?,?,?)", (entry["id"], entry["version"], snapshot)
    )
    for position, source in enumerate(entry["sources"]):
        db.execute(
            "INSERT INTO memory_sources VALUES (?,?,?,?,?,?)",
            (
                entry["id"],
                entry["version"],
                position,
                source["reference"],
                source["observed_at"],
                source["excerpt"],
            ),
        )
    for entity in entry["entities"]:
        db.execute(
            "INSERT INTO memory_entities(scope,name) VALUES (?,?) ON CONFLICT DO NOTHING",
            (entry["scope"], entity),
        )
        db.execute(
            "INSERT INTO memory_entity_refs SELECT ?,?,id FROM memory_entities "
            "WHERE scope=? AND name=?",
            (entry["id"], entry["version"], entry["scope"], entity),
        )
    db.execute("DELETE FROM memory_search WHERE memory_id=?", (entry["id"],))
    db.execute("DELETE FROM memory_tags WHERE memory_id=?", (entry["id"],))
    db.executemany(
        "INSERT INTO memory_tags VALUES (?,?)", [(entry["id"], tag) for tag in entry["tags"]]
    )
    if entry["status"] == "active":
        db.execute(
            "INSERT INTO memory_search VALUES (?,?,?,?,?)",
            (
                entry["id"],
                entry["scope"],
                entry["title"],
                entry["content"],
                " ".join([*entry["tags"], *entry["entities"]]),
            ),
        )
    queue_revision(db, entry)
