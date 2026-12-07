"""Graph mutations within the memory operation's existing transaction."""

import sqlite3
from typing import Literal

from contracts import JsonObject
from exceptions import BusError
from models.memory import RELATIONSHIPS, Relationship
from repositories import memory_links as links
from repositories.memory import read_memory, save_revision
from utils.memory import check_version, present, revised, timestamp


def change_link(
    db: sqlite3.Connection,
    scopes: list[str],
    source_id: str,
    target_id: str,
    relationship: Relationship,
    action: Literal["add", "remove"],
    source_version: int,
    target_version: int,
    actor: str,
    reason: str,
) -> JsonObject:
    if source_id == target_id:
        raise BusError("A memory cannot link to itself")
    if relationship not in RELATIONSHIPS or action not in {"add", "remove"}:
        raise BusError("Unsupported memory relationship or action")
    source = read_memory(db, source_id, scopes)
    target = read_memory(db, target_id, scopes)
    check_version(source, source_version)
    check_version(target, target_version)
    edge_source, edge_target = source_id, target_id
    if relationship in {"related_to", "contradicts"}:
        edge_source, edge_target = sorted((source_id, target_id))
    edge = links.get(db, edge_source, edge_target, relationship)
    active = int(action == "add")
    changed = (edge is not None and edge["active"] != active) or (edge is None and active == 1)
    if changed:
        if action == "add" and relationship == "supersedes":
            cycle = links.would_cycle(db, source_id, target_id)
            if cycle:
                raise BusError("This supersedes link would create a cycle")
        links.set_active(db, edge_source, edge_target, relationship, active)
        # Shared revisions must not copy a project's link reason into another scope.
        revision_reason = f"Relationship {action}: {relationship}; see scoped link history"
        source = revised(source, actor, revision_reason)
        target = revised(target, actor, revision_reason)
        save_revision(db, source)
        save_revision(db, target)
        versions = {source_id: source["version"], target_id: target["version"]}
        links.record_event(
            db,
            edge_source,
            edge_target,
            relationship,
            action,
            actor,
            reason,
            versions[edge_source],
            versions[edge_target],
            timestamp(),
        )
    edge = links.get(db, edge_source, edge_target, relationship)
    return {
        "source": present(source),
        "target": present(target),
        "link": edge,
        "changed": bool(changed),
    }
