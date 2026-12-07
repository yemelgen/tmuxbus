"""Memory records and value types shared by persistence, search, and indexing."""

from dataclasses import dataclass
from typing import Literal, TypedDict, get_args

MemoryKind = Literal["decision", "constraint", "convention", "lesson", "fact"]
MemoryStatus = Literal["active", "superseded", "archived"]
Relationship = Literal["supports", "contradicts", "supersedes", "depends_on", "related_to"]
MemorySection = Literal["current", "history", "relationships", "link_history"]
MEMORY_KINDS = get_args(MemoryKind)
MEMORY_STATUSES = get_args(MemoryStatus)
RELATIONSHIPS = get_args(Relationship)


@dataclass(frozen=True)
class MemorySource:
    reference: str
    observed_at: str | None = None
    excerpt: str = ""


class SourceRecord(TypedDict):
    reference: str
    observed_at: str | None
    excerpt: str


class MemoryFields(TypedDict):
    kind: MemoryKind
    title: str
    content: str
    sources: list[SourceRecord]
    tags: list[str]
    entities: list[str]
    review_date: str | None


class Memory(MemoryFields):
    id: str
    scope: str
    version: int
    status: MemoryStatus
    author: str
    updated_by: str
    created_at: str
    updated_at: str
    reason: str


class MemoryLink(TypedDict):
    id: int
    source_id: str
    target_id: str
    relationship: Relationship
    active: int


class LinkEvent(TypedDict):
    id: int
    link_id: int
    action: str
    actor: str
    reason: str
    source_version: int
    target_version: int
    created_at: str
    source_id: str
    target_id: str
    relationship: Relationship


@dataclass(frozen=True)
class IndexJob:
    id: int
    memory_id: str
    version: int
    model: str
    content_hash: str
    claim_token: str
    content: str
    attempts: int


@dataclass(frozen=True)
class EmbeddedChunk:
    excerpt: str
    vector: list[float]
