import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from contracts import JsonObject
from exceptions import BusError
from models.memory import Memory, MemorySource
from repositories.memory import save_revision
from services.bus import Bus
from services.memory import Memories
from utils.memory import encode


@pytest.fixture
def memories(bus: Bus) -> Memories:
    return bus.memories


@pytest.fixture
def project(tmp_path: Path) -> str:
    return str(tmp_path / "project")


def _write(
    memories: Memories,
    scope: str,
    key: str = "decision",
    title: str = "Local embeddings",
    content: str = "Use a local model for embedding generation.",
    **fields: Any,
) -> JsonObject:
    return memories.write(
        scope,
        "owner",
        key,
        title,
        content,
        [
            MemorySource(
                "conversation:design#decision", "2026-11-20T09:00:00+02:00", "Keep it local."
            )
        ],
        **fields,
    )


def test_memory_persists_evidence_and_history_independently_of_guests(
    bus: Bus, memories: Memories, project: str
) -> None:
    entry = _write(
        memories, project, kind="decision", entities=["Search"], review_date="2026-01-01"
    )
    bus.register_guest("local", "temporary")
    bus.leave_guest("local", "temporary")
    changed = memories.update(
        project,
        entry["id"],
        "reviewer",
        "clarify",
        1,
        "Clarify the decision",
        {"content": "Load the embedding model from a local directory."},
    )
    assert changed["version"] == 2
    assert changed["sources"][0]["observed_at"] == "2026-11-20T07:00:00Z"
    assert changed["author"] == "owner"
    assert changed["updated_by"] == "reviewer"
    assert changed["freshness"] == "review_due"
    reopened = Bus(bus.config, bus.tmux).memories
    assert reopened.get(project, entry["id"])["memory"] == changed
    history = reopened.get(project, entry["id"], section="history", limit=1)
    assert history["records"] == [entry]
    assert history["next_after"] == 1
    assert reopened.get(project, entry["id"], section="history", after=history["next_after"])[
        "records"
    ] == [changed]
    with bus.store.connection() as db:
        assert db.execute("SELECT count(*) FROM memory_sources").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM memory_entity_refs").fetchone()[0] == 2


def test_keyword_search_scopes_before_limit_and_filters_current_labels(
    memories: Memories, project: str
) -> None:
    expected = _write(memories, project, tags=["Local"], entities=["Search"], kind="decision")
    _write(memories, project + "-other", "other", "Local embeddings local local local")
    shared = _write(memories, "shared", "shared")
    assert [row["id"] for row in memories.search(project, "local", limit=1)["records"]] == [
        expected["id"]
    ]
    results = memories.search(
        project, 'local: OR "embeddings" (', kind="decision", tags=["LOCAL"], entities=["SEARCH"]
    )
    assert results["records"][0]["id"] == expected["id"]
    assert "content" not in results["records"][0]
    assert results["mode"] == "keyword"
    assert memories.search(project, "local", tags=["remote"])["records"] == []
    assert {row["id"] for row in memories.search(project, "local", True)["records"]} == {
        expected["id"],
        shared["id"],
    }
    with pytest.raises(BusError, match="requested scope"):
        memories.get(project, shared["id"])
    memories.update(
        project,
        expected["id"],
        "owner",
        "retag",
        1,
        "Use the current component name",
        {"entities": ["Indexing"], "tags": []},
    )
    assert memories.search(project, "", entities=["search"])["records"] == []
    assert memories.search(project, "", entities=["indexing"])["records"]
    assert memories.search(project, ":::")["records"] == []


def test_update_retry_returns_original_result_after_intervening_edit(
    memories: Memories, project: str
) -> None:
    entry = _write(memories, project)
    first = memories.update(project, entry["id"], "owner", "edit", 1, "Clarify", {"title": "A"})
    latest = memories.update(
        project, entry["id"], "owner", "edit-again", 2, "Clarify", {"title": "B"}
    )
    assert (
        memories.update(project, entry["id"], "owner", "edit", 1, "Clarify", {"title": "A"})
        == first
    )
    assert memories.get(project, entry["id"])["memory"] == latest
    with pytest.raises(BusError, match="different memory arguments"):
        memories.update(project, entry["id"], "owner", "edit", 1, "Clarify", {"title": "C"})
    with pytest.raises(BusError, match="changed"):
        memories.update(project, entry["id"], "owner", "stale", 1, "Clarify", {"title": "C"})
    with pytest.raises(BusError, match="different memory arguments"):
        _write(memories, project, content="Another decision")


def test_archive_restore_and_superseded_status_keep_history_and_update_search(
    memories: Memories, project: str
) -> None:
    entry = _write(memories, project)
    archived = memories.update(
        project,
        entry["id"],
        "owner",
        "archive",
        1,
        "No longer useful",
        {"status": "archived"},
        archive=True,
    )
    assert memories.search(project, "")["records"] == []
    assert memories.get(project, entry["id"])["memory"] == archived
    restored = memories.update(
        project,
        entry["id"],
        "owner",
        "restore",
        2,
        "Useful again",
        {"status": "active", "review_date": "2035-01-01"},
    )
    assert restored["freshness"] == "review_scheduled"
    assert memories.search(project, "local")["records"][0]["version"] == 3
    superseded = memories.update(
        project,
        entry["id"],
        "owner",
        "supersede",
        3,
        "New evidence",
        {"status": "superseded", "review_date": ""},
    )
    assert superseded["review_date"] is None
    assert superseded["freshness"] == "unknown"
    assert memories.search(project, "")["records"] == []
    assert len(memories.get(project, entry["id"], section="history")["records"]) == 4


def test_failure_rolls_back_head_evidence_fts_and_retry_record(
    memories: Memories, project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _write(memories, project)

    def fail_after_save(db: sqlite3.Connection, changed: Memory) -> None:
        save_revision(db, changed)
        raise BusError("Injected write failure")

    with monkeypatch.context() as patch:
        patch.setattr("services.memory.save_revision", fail_after_save)
        with pytest.raises(BusError, match="Injected"):
            memories.update(
                project, entry["id"], "owner", "edit", 1, "Correction", {"content": "Remote"}
            )
    assert memories.get(project, entry["id"])["memory"] == entry
    assert memories.search(project, "local")["records"]
    assert not memories.search(project, "remote")["records"]
    assert len(memories.get(project, entry["id"], section="history")["records"]) == 1
    assert (
        memories.update(
            project, entry["id"], "owner", "edit", 1, "Correction", {"content": "Remote"}
        )["version"]
        == 2
    )


def test_concurrent_revisions_have_one_winner_and_concurrent_retries_create_once(
    memories: Memories, project: str
) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        created = list(pool.map(lambda _: _write(memories, project), range(4)))
    assert len({entry["id"] for entry in created}) == 1
    entry = created[0]

    def update(number: int) -> str:
        try:
            memories.update(
                project,
                entry["id"],
                "owner",
                f"edit-{number}",
                1,
                "Concurrent revision",
                {"title": f"Revision {number}"},
            )
        except BusError:
            return "conflict"
        return "saved"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(update, (1, 2))) == ["conflict", "saved"]
    assert len(memories.get(project, entry["id"], section="history")["records"]) == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"content": "я" * 20000},
        {"title": ""},
        {"kind": "guess"},
        {"review_date": "2026-02-30"},
        {"review_date": False},
        {"scope": "shared"},
        {"tags": ["a"] * 21},
        {"tags": ["ß" * 64]},
        {"content": "\ud800"},
        {"status": "deleted"},
        {"sources": [MemorySource("evidence", "2026-11-01T00:00:00")]},
    ],
    ids=[
        "utf8-bytes",
        "empty-title",
        "kind",
        "date",
        "date-type",
        "scope",
        "tags",
        "normalized-tag-length",
        "invalid-utf8",
        "status",
        "timezone",
    ],
)
def test_invalid_revision_does_not_change_memory(
    memories: Memories, project: str, changes: JsonObject
) -> None:
    entry = _write(memories, project)
    with pytest.raises(BusError):
        memories.update(project, entry["id"], "owner", "invalid", 1, "Invalid input", changes)
    assert memories.get(project, entry["id"])["memory"] == entry


def test_pages_obey_byte_cap_without_truncating_content(memories: Memories, project: str) -> None:
    entry = _write(memories, project, content="x" * 32000)
    for version in range(1, 11):
        memories.update(
            project,
            entry["id"],
            "owner",
            f"revision-{version}",
            version,
            "History fixture",
            {"content": str(version) + "x" * 31999},
        )
    first = memories.get(project, entry["id"], section="history", limit=50)
    assert len(encode(first).encode("utf-8")) <= 262144
    assert first["has_more"]
    assert len(first["records"][-1]["content"]) == 32000
    second = memories.get(project, entry["id"], section="history", after=first["next_after"])
    assert first["records"][-1]["version"] + 1 == second["records"][0]["version"]
    assert len(first["records"]) + len(second["records"]) == 11


def test_search_index_rebuild_preserves_history_and_archival(
    memories: Memories, project: str
) -> None:
    active = _write(memories, project)
    archived = _write(memories, project, "obsolete")
    memories.update(project, archived["id"], "owner", "archive", 1, "Old", {"status": "archived"})
    with memories.store.connection() as db:
        db.execute("DELETE FROM memory_search")
    assert not memories.search(project, "local")["records"]
    assert memories.rebuild_search() == 1
    assert memories.search(project, "local")["records"][0]["id"] == active["id"]
    assert len(memories.get(project, archived["id"], section="history")["records"]) == 2


def test_missing_fts_disables_only_memory(bus: Bus, monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(db: sqlite3.Connection) -> None:
        raise sqlite3.OperationalError("no such module: fts5")

    monkeypatch.setattr("services.memory.initialize_memory", unavailable)
    restarted = Bus(bus.config, bus.tmux)
    assert not restarted.memories.available
    restarted.register_guest("local", "still-works")
    assert restarted.list_agents("local")[-1]["name"] == "still-works"
    with pytest.raises(BusError, match="requires SQLite FTS5"):
        restarted.memories.search("shared", "test")


def test_scope_uses_manifest_root_and_canonical_aliases_not_agent_directory(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "manifest-root"
    root.mkdir()
    (root / "nested").mkdir()
    manifest = root / "tmuxbus.toml"
    manifest.write_text('[workspace]\nname="registered"\ndirectory="nested"\n')
    bus.register_workspace(manifest)
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    monkeypatch.chdir(root / "nested")
    assert bus.memory_scope("registered") == str(root)
    assert bus.memory_scope(str(alias)) == str(root)
    entry = _write(bus.memories, bus.memory_scope("registered"))
    assert bus.memories.get(bus.memory_scope(str(alias)), entry["id"])["memory"] == entry
    with pytest.raises(BusError, match="Unknown memory project"):
        bus.memory_scope("unknown")
    manifest.unlink()
    with pytest.raises(BusError, match="missing"):
        bus.memory_scope("registered")
