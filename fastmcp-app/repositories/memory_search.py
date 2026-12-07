"""Bounded, scoped keyword retrieval and history pages."""

import re
import sqlite3

from contracts import JsonObject
from exceptions import BusError
from models.memory import MEMORY_KINDS, MemorySection
from repositories.memory import (
    link_event_from_row,
    link_from_row,
    memory_from_snapshot,
    read_memory,
)
from utils.memory import bounded_records, labels, present


def _page_number(value: int, label: str, minimum: int, maximum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise BusError(f"{label} must be {minimum}..{maximum}")


def validate_search(query: str, limit: int, offset: int) -> None:
    _page_number(limit, "Limit", 1, 50)
    _page_number(offset, "Offset", 0, 2**63 - 1)
    if not isinstance(query, str) or len(query) > 2000:
        raise BusError("Search text must contain at most 2000 characters")
    if len(re.findall(r"[^\W_]+", query, re.UNICODE)) > 64:
        raise BusError("Search text must contain at most 64 terms")


def filters(
    scopes: list[str],
    kind: str | None,
    tags: list[str],
    entities: list[str],
) -> tuple[list[str], list[object]]:
    if kind is not None and kind not in MEMORY_KINDS:
        raise BusError("Unsupported memory kind")
    where = [f"m.scope IN ({','.join('?' for _ in scopes)})", "m.status='active'"]
    parameters: list[object] = list(scopes)
    if kind:
        where.append("m.kind=?")
        parameters.append(kind)
    for tag in labels(tags, "tags"):
        where.append("EXISTS (SELECT 1 FROM memory_tags t WHERE t.memory_id=m.id AND t.tag=?)")
        parameters.append(tag)
    for entity in labels(entities, "entities"):
        where.append(
            "EXISTS (SELECT 1 FROM memory_entity_refs r JOIN memory_entities e ON e.id=r.entity_id "
            "WHERE r.memory_id=m.id AND r.version=m.version AND e.name=?)"
        )
        parameters.append(entity)
    return where, parameters


def candidates(
    db: sqlite3.Connection,
    scopes: list[str],
    query: str,
    kind: str | None,
    tags: list[str],
    entities: list[str],
    limit: int,
    offset: int = 0,
) -> list[JsonObject]:
    if not isinstance(query, str) or len(query) > 2000:
        raise BusError("Search text must contain at most 2000 characters")
    terms = re.findall(r"[^\W_]+", query, re.UNICODE)
    if len(terms) > 64:
        raise BusError("Search text must contain at most 64 terms")
    where, parameters = filters(scopes, kind, tags, entities)
    table = "memory_items m"
    order = "m.id"
    excerpt = "substr(m.content,1,500)"
    if terms:
        table += " JOIN memory_search ON memory_search.memory_id=m.id"
        where.append("memory_search MATCH ?")
        parameters.append(" OR ".join(f'"{term}"' for term in terms))
        order = "bm25(memory_search,0,0,3,1,2),m.id"
        excerpt = "snippet(memory_search,3,'','',' … ',48)"
    elif query.strip():
        where.append("0")
    rows = db.execute(
        f"SELECT m.snapshot,{excerpt} AS excerpt FROM {table} "
        f"WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ? OFFSET ?",
        (*parameters, limit + 1, offset),
    ).fetchall()
    records = []
    for row in rows:
        entry = present(memory_from_snapshot(row["snapshot"]))
        entry.pop("content")
        entry["excerpt"] = row["excerpt"][:500]
        entry["match"] = {"mode": "keyword", "terms": list(dict.fromkeys(terms))}
        records.append(entry)
    return records


def search(
    db: sqlite3.Connection,
    scopes: list[str],
    query: str,
    kind: str | None,
    tags: list[str],
    entities: list[str],
    limit: int,
    offset: int,
) -> JsonObject:
    validate_search(query, limit, offset)
    records = candidates(db, scopes, query, kind, tags, entities, limit, offset)
    result = bounded_records(
        records,
        {"scopes": scopes, "mode": "keyword", "semantic_status": "not_configured"},
        limit,
    )
    result["next_offset"] = offset + len(result["records"]) if result["has_more"] else None
    return result


def get(
    db: sqlite3.Connection,
    scopes: list[str],
    memory_id: str,
    section: MemorySection,
    limit: int,
    after: int,
) -> JsonObject:
    _page_number(limit, "Limit", 1, 50)
    _page_number(after, "Cursor", 0, 2**63 - 1)
    entry = present(read_memory(db, memory_id, scopes))
    if section not in {"current", "history", "relationships", "link_history"}:
        raise BusError("Unsupported memory section")
    records: list[JsonObject] = []
    cursor = "id"
    if section == "history":
        cursor = "version"
        rows = db.execute(
            "SELECT snapshot FROM memory_revisions WHERE memory_id=? AND version>? "
            "ORDER BY version LIMIT ?",
            (memory_id, after, limit + 1),
        )
        records = [present(memory_from_snapshot(row["snapshot"])) for row in rows]
    elif section in {"relationships", "link_history"}:
        placeholders = ",".join("?" for _ in scopes)
        table = "memory_links l"
        select = "l.*"
        identifier = "l.id"
        extra = "AND l.active=1"
        if section == "link_history":
            table += " JOIN memory_link_events e ON e.link_id=l.id"
            select = "e.*,l.source_id,l.target_id,l.relationship"
            identifier = "e.id"
            extra = ""
        rows = db.execute(
            f"SELECT {select} FROM {table} "
            "JOIN memory_items s ON s.id=l.source_id JOIN memory_items t ON t.id=l.target_id "
            f"WHERE (l.source_id=? OR l.target_id=?) AND s.scope IN ({placeholders}) "
            f"AND t.scope IN ({placeholders}) AND {identifier}>? {extra} "
            f"ORDER BY {identifier} LIMIT ?",
            (memory_id, memory_id, *scopes, *scopes, after, limit + 1),
        )
        records = [
            dict(link_event_from_row(row))
            if section == "link_history"
            else dict(link_from_row(row))
            for row in rows
        ]
    result = bounded_records(records, {"memory": entry, "section": section}, limit)
    result["next_after"] = (
        result["records"][-1][cursor] if result["has_more"] and result["records"] else None
    )
    return result
