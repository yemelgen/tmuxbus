from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import Field

from contracts import JsonObject
from models.memory import MemoryKind, MemorySection, MemorySource, MemoryStatus, Relationship
from services.bus import Bus
from tools.schemas import (
    ActorName,
    MemoryContent,
    MemoryEvidenceList,
    MemoryID,
    MemoryLabels,
    MemoryReason,
    MemoryScope,
    MemoryTitle,
    MemoryVersion,
    RetryKey,
)
from tools.threads import threaded


def register_tools(server: FastMCP, bus: Bus) -> None:
    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def write_memory(
        scope: MemoryScope,
        actor: ActorName,
        idempotency_key: RetryKey,
        title: MemoryTitle,
        content: MemoryContent,
        sources: MemoryEvidenceList,
        kind: MemoryKind = "fact",
        tags: MemoryLabels | None = None,
        entities: MemoryLabels | None = None,
        review_date: str | None = None,
    ) -> JsonObject:
        """Save a decision, lesson, convention, constraint, or fact with identifiable evidence.

        Use a stable retry key for the same write. Project scopes resolve on the bus host;
        shared knowledge requires scope=shared explicitly. No source is fetched. Source
        observed_at needs a timezone; review_date is YYYY-MM-DD. Sources are claims, not
        verification or approval. Memory survives guest departure and workspace restarts.
        """
        return bus.memories.write(
            bus.memory_scope(scope),
            actor,
            idempotency_key,
            title,
            content,
            [MemorySource(**source.model_dump()) for source in sources],
            kind,
            tags,
            entities,
            review_date,
        )

    @server.tool(annotations={"readOnlyHint": True})
    @threaded
    def search_memory(
        scope: MemoryScope,
        query: Annotated[str, Field(max_length=2000)] = "",
        include_shared: bool = False,
        kind: MemoryKind | None = None,
        tags: MemoryLabels | None = None,
        entities: MemoryLabels | None = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        offset: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0,
    ) -> JsonObject:
        """Recall active memories in one project, optionally including shared knowledge.

        Plain text matches any query term; blank text browses the scope. Tags/entities are
        exact, case-insensitive filters, all of which must match. No raw FTS query syntax.
        Results have excerpts, evidence, versions, freshness, and next_offset pagination.
        Ranking does not establish truth. When local Qwen/sqlite-vec are ready, results fuse
        keyword and semantic ranks and report pending embeddings. Otherwise keyword search
        stays available with a fallback reason. Embeddings never use an external model API.
        """
        return bus.memories.search(
            bus.memory_scope(scope), query, include_shared, kind, tags, entities, limit, offset
        )

    @server.tool(annotations={"readOnlyHint": True})
    @threaded
    def get_memory(
        scope: MemoryScope,
        memory_id: MemoryID,
        include_shared: bool = False,
        section: MemorySection = "current",
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        after: Annotated[int, Field(ge=0)] = 0,
    ) -> JsonObject:
        """Read an entry, including archived entries, within the explicit scope.

        The memory field contains current content and evidence. Select history,
        relationships, or link_history to page additional records using next_after.
        History is oldest first. Both endpoints of returned links must be in the requested
        scopes; links never expand reads into another project. Pages also have a byte cap.
        """
        return bus.memories.get(
            bus.memory_scope(scope), memory_id, include_shared, section, limit, after
        )

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def update_memory(
        scope: MemoryScope,
        memory_id: MemoryID,
        actor: ActorName,
        idempotency_key: RetryKey,
        expected_version: MemoryVersion,
        reason: MemoryReason,
        title: MemoryTitle | None = None,
        content: MemoryContent | None = None,
        sources: MemoryEvidenceList | None = None,
        kind: MemoryKind | None = None,
        status: MemoryStatus | None = None,
        tags: MemoryLabels | None = None,
        entities: MemoryLabels | None = None,
        review_date: Annotated[
            str | None,
            Field(description="YYYY-MM-DD; empty string clears it, omission preserves it."),
        ] = None,
    ) -> JsonObject:
        """Revise content, evidence, or status while preserving immutable history.

        Omitted fields stay unchanged; lists replace their prior values. Scope is immutable:
        promotion requires a separate shared entry with provenance. Restore an archived entry
        by setting status=active. An edit does not reverify old sources. Retry the same key
        and arguments after transport failure; reread and reconcile version conflicts.
        """
        changes: JsonObject = {
            key: value
            for key, value in {
                "title": title,
                "content": content,
                "kind": kind,
                "status": status,
                "tags": tags,
                "entities": entities,
                "review_date": review_date,
            }.items()
            if value is not None
        }
        if sources is not None:
            changes["sources"] = [MemorySource(**source.model_dump()) for source in sources]
        return bus.memories.update(
            bus.memory_scope(scope),
            memory_id,
            actor,
            idempotency_key,
            expected_version,
            reason,
            changes,
        )

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def link_memories(
        scope: MemoryScope,
        source_id: MemoryID,
        target_id: MemoryID,
        actor: ActorName,
        idempotency_key: RetryKey,
        source_version: MemoryVersion,
        target_version: MemoryVersion,
        relationship: Relationship,
        reason: MemoryReason,
        action: Literal["add", "remove"] = "add",
        include_shared: bool = False,
    ) -> JsonObject:
        """Add/remove a relationship with current versions and an audit reason.

        Changes increment both endpoint versions atomically. related_to and contradicts
        are symmetric; other links point from source to target. Self-links and supersedes
        cycles fail. A supersedes link does not retire the target: update its status
        explicitly. Project/shared links need include_shared=true; other projects are excluded.
        """
        return bus.memories.link(
            bus.memory_scope(scope),
            source_id,
            target_id,
            actor,
            idempotency_key,
            source_version,
            target_version,
            relationship,
            reason,
            action,
            include_shared,
        )

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def archive_memory(
        scope: MemoryScope,
        memory_id: MemoryID,
        actor: ActorName,
        idempotency_key: RetryKey,
        expected_version: MemoryVersion,
        reason: MemoryReason,
    ) -> JsonObject:
        """Remove an entry from normal recall with a versioned, retry-safe change.

        History and evidence remain readable by ID. This is reversible archival, not secure
        deletion, and it does not remove linked entries, task history, or mailbox data.
        """
        return bus.memories.update(
            bus.memory_scope(scope),
            memory_id,
            actor,
            idempotency_key,
            expected_version,
            reason,
            {"status": "archived"},
            archive=True,
        )
