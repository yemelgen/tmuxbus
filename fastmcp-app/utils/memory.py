"""Memory validation, serialization, and response shaping."""

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any

from contracts import JsonObject
from exceptions import BusError
from models.memory import MEMORY_KINDS, MEMORY_STATUSES, Memory, MemorySource, SourceRecord
from utils.validation import clean_text

RESPONSE_BYTES = 262144


def encode(value: object) -> str:
    try:
        result = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        result.encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as error:
        raise BusError("Memory arguments must be valid UTF-8 JSON") from error
    return result


def timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def text(value: str, label: str, maximum: int, multiline: bool = False) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise BusError(f"{label} must contain 1..{maximum} characters")
    if not multiline:
        clean_text(value, label)
    elif any(
        (ord(char) < 32 and char not in "\n\r\t") or 127 <= ord(char) <= 159 for char in value
    ):
        raise BusError(f"{label} contains unsupported control characters")
    return value


def labels(values: list[str], label: str) -> list[str]:
    if not isinstance(values, list) or len(values) > 20:
        raise BusError(f"Provide at most 20 {label}")
    return sorted({text(text(value, label, 64).strip().casefold(), label, 64) for value in values})


def sources(values: list[MemorySource]) -> list[SourceRecord]:
    if not isinstance(values, list) or not 1 <= len(values) <= 20:
        raise BusError("Provide 1..20 evidence sources")
    result: list[SourceRecord] = []
    for source in values:
        if not isinstance(source, MemorySource):
            raise BusError("Sources must contain a reference, optional observed_at, and excerpt")
        text(source.reference, "Source reference", 2048)
        if not isinstance(source.excerpt, str) or len(source.excerpt) > 2000:
            raise BusError("Source excerpts must contain at most 2000 characters")
        if source.excerpt:
            text(source.excerpt, "Source excerpt", 2000, multiline=True)
        observed = source.observed_at
        if observed is not None:
            try:
                parsed = datetime.fromisoformat(observed.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    raise ValueError("Missing timezone")
                observed = parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")
            except (ValueError, TypeError, AttributeError) as error:
                raise BusError(
                    "Source observed_at must be an ISO timestamp with a timezone"
                ) from error
        result.append(
            SourceRecord(reference=source.reference, observed_at=observed, excerpt=source.excerpt)
        )
    return result


def validate_entry(entry: Memory) -> None:
    text(entry["title"], "Memory title", 200)
    text(entry["content"], "Memory content", 32768, multiline=True)
    if len(entry["content"].encode("utf-8")) > 32768:
        raise BusError("Memory content must fit in 32 KiB of UTF-8")
    if entry["kind"] not in MEMORY_KINDS or entry["status"] not in MEMORY_STATUSES:
        raise BusError("Unsupported memory kind or status")
    review = entry.get("review_date")
    if review is not None and not isinstance(review, str):
        raise BusError("Review date must be YYYY-MM-DD")
    if review:
        try:
            if date.fromisoformat(review).isoformat() != review:
                raise ValueError("Use YYYY-MM-DD")
        except (ValueError, TypeError) as error:
            raise BusError("Review date must be YYYY-MM-DD") from error
    entry["review_date"] = review or None
    if len(encode(entry).encode("utf-8")) > 65536:
        raise BusError("A memory entry, including sources, must fit in 64 KiB")


def memory_from_mapping(data: Mapping[str, Any]) -> Memory:
    return Memory(
        id=data["id"],
        scope=data["scope"],
        version=data["version"],
        status=data["status"],
        kind=data["kind"],
        title=data["title"],
        content=data["content"],
        sources=data["sources"],
        tags=data["tags"],
        entities=data["entities"],
        review_date=data["review_date"],
        author=data["author"],
        updated_by=data["updated_by"],
        created_at=data["created_at"],
        updated_at=data["updated_at"],
        reason=data["reason"],
    )


def present(entry: Memory) -> JsonObject:
    review = entry["review_date"]
    state = "unknown"
    if review:
        state = (
            "review_due" if review <= datetime.now(UTC).date().isoformat() else "review_scheduled"
        )
    return {**entry, "freshness": state}


def check_version(entry: Memory, expected_version: int) -> None:
    if (
        not isinstance(expected_version, int)
        or isinstance(expected_version, bool)
        or expected_version != entry["version"]
    ):
        raise BusError("Memory changed; read it again before updating")


def revised(entry: Memory, actor: str, reason: str, changes: JsonObject | None = None) -> Memory:
    return memory_from_mapping(
        {
            **entry,
            **(changes or {}),
            "version": entry["version"] + 1,
            "updated_by": actor,
            "updated_at": timestamp(),
            "reason": reason,
        }
    )


def bounded_records(records: list[JsonObject], base: JsonObject, limit: int) -> JsonObject:
    """Bound pages by both count and UTF-8 size without truncating evidence."""
    result: list[JsonObject] = []
    size = len(encode(base).encode("utf-8"))
    for record in records[:limit]:
        record_size = len(encode(record).encode("utf-8")) + 1
        if size + record_size > RESPONSE_BYTES - 1024:
            break
        result.append(record)
        size += record_size
    return {**base, "records": result, "has_more": len(records) > len(result)}
