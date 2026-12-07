"""Revisioned local memory operations, independent of agent and mailbox lifetime."""

import hashlib
import logging
import sqlite3
import uuid
from collections.abc import Callable
from typing import Literal

import repositories.memory_search as memory_search
from config import EmbeddingSettings
from contracts import JsonObject
from db.migrations import initialize_memory
from exceptions import BusError
from models.memory import (
    Memory,
    MemoryFields,
    MemoryKind,
    MemorySection,
    MemorySource,
    Relationship,
)
from repositories import memory as records
from repositories.bus import Store
from repositories.memory import read_memory, save_revision
from services.memory_links import change_link
from services.semantic import MemorySemantic
from utils.memory import check_version, encode, labels, present, revised, sources, text, timestamp
from utils.validation import valid_name

logger = logging.getLogger(__name__)


class Memories:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.available = False
        try:
            with self.store.connection(foreign_keys=True) as db:
                initialize_memory(db)
        except sqlite3.OperationalError as error:
            if "no such module: fts5" not in str(error):
                raise
            logger.warning("Shared memory unavailable: this SQLite build lacks FTS5")
        else:
            self.available = True
        self.semantic = MemorySemantic(store, EmbeddingSettings.from_environment())

    def _require_available(self) -> None:
        if not self.available:
            raise BusError("Shared memory requires SQLite FTS5; other bus tools remain available")

    def _mutate(
        self,
        scope: str,
        actor: str,
        retry_key: str,
        request: JsonObject,
        operation: Callable[[sqlite3.Connection], JsonObject],
    ) -> JsonObject:
        self._require_available()
        valid_name(actor)
        text(retry_key, "Retry key", 128)
        serialized = encode(request)
        if len(serialized.encode("utf-8")) > 131072:
            raise BusError("Memory mutation arguments must fit in 128 KiB")
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        with self.store.transaction(immediate=True, foreign_keys=True) as db:
            prior = records.find_mutation(db, scope, actor, retry_key)
            if prior is not None:
                if prior[0] != digest:
                    raise BusError("Retry key was already used with different memory arguments")
                result = prior[1]
                return result
            result = operation(db)
            records.save_mutation(db, scope, actor, retry_key, digest, result)
            return result

    def write(
        self,
        scope: str,
        actor: str,
        retry_key: str,
        title: str,
        content: str,
        evidence: list[MemorySource],
        kind: MemoryKind = "fact",
        tags: list[str] | None = None,
        entities: list[str] | None = None,
        review_date: str | None = None,
    ) -> JsonObject:
        fields: MemoryFields = {
            "title": title,
            "content": content,
            "kind": kind,
            "sources": sources(evidence),
            "tags": labels(tags or [], "tags"),
            "entities": labels(entities or [], "entities"),
            "review_date": review_date,
        }

        def create(db: sqlite3.Connection) -> JsonObject:
            now = timestamp()
            entry: Memory = {
                **fields,
                "id": uuid.uuid4().hex,
                "scope": scope,
                "version": 1,
                "status": "active",
                "author": actor,
                "updated_by": actor,
                "created_at": now,
                "updated_at": now,
                "reason": "Created",
            }
            save_revision(db, entry)
            return present(entry)

        return self._mutate(scope, actor, retry_key, {"operation": "write", **fields}, create)

    def update(
        self,
        scope: str,
        memory_id: str,
        actor: str,
        retry_key: str,
        expected_version: int,
        reason: str,
        changes: JsonObject,
        *,
        archive: bool = False,
    ) -> JsonObject:
        text(reason, "Change reason", 2000, multiline=True)
        allowed = {
            "title",
            "content",
            "kind",
            "status",
            "sources",
            "tags",
            "entities",
            "review_date",
        }
        if not isinstance(changes, dict) or set(changes) - allowed or not changes:
            raise BusError("Supply supported memory fields to update")
        fields = dict(changes)
        if "sources" in fields:
            fields["sources"] = sources(fields["sources"])
        for label in ("tags", "entities"):
            if label in fields:
                fields[label] = labels(fields[label], label)

        def apply(db: sqlite3.Connection) -> JsonObject:
            entry = read_memory(db, memory_id, [scope])
            check_version(entry, expected_version)
            entry = revised(entry, actor, reason, fields)
            save_revision(db, entry)
            return present(entry)

        return self._mutate(
            scope,
            actor,
            retry_key,
            {
                "operation": "archive" if archive else "update",
                "id": memory_id,
                "expected_version": expected_version,
                "reason": reason,
                "changes": fields,
            },
            apply,
        )

    def link(
        self,
        scope: str,
        source_id: str,
        target_id: str,
        actor: str,
        retry_key: str,
        source_version: int,
        target_version: int,
        relationship: Relationship,
        reason: str,
        action: Literal["add", "remove"] = "add",
        include_shared: bool = False,
    ) -> JsonObject:
        text(reason, "Link reason", 2000, multiline=True)
        scopes = self._scopes(scope, include_shared)
        request = {
            "operation": "link",
            "source_id": source_id,
            "target_id": target_id,
            "source_version": source_version,
            "target_version": target_version,
            "relationship": relationship,
            "reason": reason,
            "action": action,
            "include_shared": include_shared,
        }
        return self._mutate(
            scope,
            actor,
            retry_key,
            request,
            lambda db: change_link(
                db,
                scopes,
                source_id,
                target_id,
                relationship,
                action,
                source_version,
                target_version,
                actor,
                reason,
            ),
        )

    @staticmethod
    def _scopes(scope: str, include_shared: bool) -> list[str]:
        return [scope, "shared"] if include_shared and scope != "shared" else [scope]

    def get(
        self,
        scope: str,
        memory_id: str,
        include_shared: bool = False,
        section: MemorySection = "current",
        limit: int = 10,
        after: int = 0,
    ) -> JsonObject:
        self._require_available()
        with self.store.transaction(foreign_keys=True) as db:
            return memory_search.get(
                db, self._scopes(scope, include_shared), memory_id, section, limit, after
            )

    def search(
        self,
        scope: str,
        query: str,
        include_shared: bool = False,
        kind: MemoryKind | None = None,
        tags: list[str] | None = None,
        entities: list[str] | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> JsonObject:
        self._require_available()
        # Validate before model work, and never hold a read transaction during inference.
        memory_search.validate_search(query, limit, offset)
        backend, vector, reason = self.semantic.query(query)
        with self.store.transaction(foreign_keys=True) as db:
            if backend is not None and vector is not None:
                try:
                    return self.semantic.search(
                        db,
                        self._scopes(scope, include_shared),
                        query,
                        kind,
                        tags or [],
                        entities or [],
                        limit,
                        offset,
                        backend,
                        vector,
                    )
                except (BusError, sqlite3.Error) as error:
                    reason = (
                        str(error) if isinstance(error, BusError) else "Vector search unavailable"
                    )
            result = memory_search.search(
                db,
                self._scopes(scope, include_shared),
                query,
                kind,
                tags or [],
                entities or [],
                limit,
                offset,
            )
            result.update(semantic_status=self.semantic.state, fallback_reason=reason)
            return result

    def rebuild_search(self) -> int:
        """Rebuild keyword search from current records without touching history."""
        self._require_available()
        with self.store.transaction(immediate=True, foreign_keys=True) as db:
            return records.rebuild_search(db)
