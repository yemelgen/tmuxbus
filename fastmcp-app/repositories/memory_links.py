"""Memory edges and graph history within the caller's transaction."""

import sqlite3

from models.memory import MemoryLink, Relationship
from repositories.memory import link_from_row


def get(
    db: sqlite3.Connection, source: str, target: str, relationship: Relationship
) -> MemoryLink | None:
    row = db.execute(
        "SELECT * FROM memory_links WHERE source_id=? AND target_id=? AND relationship=?",
        (source, target, relationship),
    ).fetchone()
    return link_from_row(row) if row else None


def would_cycle(db: sqlite3.Connection, source: str, target: str) -> bool:
    return (
        db.execute(
            "WITH RECURSIVE reachable(id) AS (SELECT ? UNION "
            "SELECT l.target_id FROM memory_links l JOIN reachable r ON l.source_id=r.id "
            "WHERE l.relationship='supersedes' AND l.active=1) "
            "SELECT 1 FROM reachable WHERE id=?",
            (target, source),
        ).fetchone()
        is not None
    )


def set_active(
    db: sqlite3.Connection, source: str, target: str, relationship: Relationship, active: int
) -> None:
    db.execute(
        "INSERT INTO memory_links(source_id,target_id,relationship,active) VALUES (?,?,?,?) "
        "ON CONFLICT(source_id,target_id,relationship) DO UPDATE SET active=excluded.active",
        (source, target, relationship, active),
    )


def record_event(
    db: sqlite3.Connection,
    source: str,
    target: str,
    relationship: Relationship,
    action: str,
    actor: str,
    reason: str,
    source_version: int,
    target_version: int,
    created_at: str,
) -> None:
    db.execute(
        "INSERT INTO memory_link_events(link_id,action,actor,reason,source_version,"
        "target_version,created_at) SELECT id,?,?,?,?,?,? FROM memory_links "
        "WHERE source_id=? AND target_id=? AND relationship=?",
        (
            action,
            actor,
            reason,
            source_version,
            target_version,
            created_at,
            source,
            target,
            relationship,
        ),
    )
