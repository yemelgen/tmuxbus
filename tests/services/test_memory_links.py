import sqlite3
from pathlib import Path
from typing import Literal

import pytest

from contracts import JsonObject
from exceptions import BusError
from models.memory import Memory, MemorySource, Relationship
from repositories.memory import save_revision
from services.bus import Bus
from services.memory import Memories


def _entry(memories: Memories, scope: str, key: str) -> JsonObject:
    return memories.write(
        scope, "owner", key, key, "A documented decision.", [MemorySource(f"observation:{key}")]
    )


def _link(
    memories: Memories,
    scope: str,
    source: JsonObject,
    target: JsonObject,
    relationship: Relationship = "related_to",
    action: Literal["add", "remove"] = "add",
    key: str = "link",
    include_shared: bool = False,
    reason: str = "Related evidence",
) -> JsonObject:
    return memories.link(
        scope,
        source["id"],
        target["id"],
        "owner",
        key,
        source["version"],
        target["version"],
        relationship,
        reason,
        action,
        include_shared,
    )


def test_links_update_both_versions_and_preserve_removal_history(bus: Bus, tmp_path: Path) -> None:
    memories, scope = bus.memories, str(tmp_path / "project")
    first, second = _entry(memories, scope, "one"), _entry(memories, scope, "two")
    linked = _link(memories, scope, first, second)
    assert linked["source"]["version"] == linked["target"]["version"] == 2
    assert _link(memories, scope, first, second) == linked
    relationships = memories.get(scope, first["id"], section="relationships")["records"]
    assert len(relationships) == 1
    assert relationships[0]["relationship"] == "related_to"
    unchanged = _link(memories, scope, linked["target"], linked["source"], key="reverse")
    assert not unchanged["changed"]
    assert unchanged["source"]["version"] == 2
    removed = _link(
        memories, scope, linked["source"], linked["target"], action="remove", key="unlink"
    )
    assert removed["source"]["version"] == removed["target"]["version"] == 3
    assert memories.get(scope, first["id"], section="relationships")["records"] == []
    events = memories.get(scope, first["id"], section="link_history", limit=1)
    assert events["records"][0]["action"] == "add"
    next_page = memories.get(scope, first["id"], section="link_history", after=events["next_after"])
    assert next_page["records"][0]["action"] == "remove"
    assert len(memories.get(scope, first["id"], section="history")["records"]) == 3


def test_shared_graph_reads_filter_both_endpoints_and_link_reasons(
    bus: Bus, tmp_path: Path
) -> None:
    memories = bus.memories
    first_scope, second_scope = str(tmp_path / "a"), str(tmp_path / "b")
    first = _entry(memories, first_scope, "a")
    second = _entry(memories, second_scope, "b")
    shared = _entry(memories, "shared", "shared")
    with pytest.raises(BusError, match="requested scope"):
        _link(memories, first_scope, first, second)
    with pytest.raises(BusError, match="requested scope"):
        _link(memories, first_scope, first, shared)
    first_link = _link(memories, first_scope, first, shared, include_shared=True)
    second_link = _link(
        memories,
        second_scope,
        second,
        first_link["target"],
        include_shared=True,
        reason="Project B specific evidence",
    )
    assert second_link["changed"]
    assert memories.get("shared", shared["id"], section="relationships")["records"] == []
    visible = memories.get(first_scope, shared["id"], include_shared=True, section="relationships")[
        "records"
    ]
    assert len(visible) == 1
    assert first["id"] in (visible[0]["source_id"], visible[0]["target_id"])
    events = memories.get(first_scope, shared["id"], include_shared=True, section="link_history")[
        "records"
    ]
    assert len(events) == 1
    assert events[0]["reason"] == "Related evidence"
    shared_history = memories.get("shared", shared["id"], section="history")["records"]
    assert all("Project B" not in record["reason"] for record in shared_history)
    with pytest.raises(BusError, match="requested scope"):
        memories.get(first_scope, second["id"], section="history", include_shared=True)


def test_supersedes_rejects_cycles_and_does_not_change_target_status(
    bus: Bus, tmp_path: Path
) -> None:
    memories, scope = bus.memories, str(tmp_path / "project")
    first, second = _entry(memories, scope, "one"), _entry(memories, scope, "two")
    linked = _link(memories, scope, first, second, relationship="supersedes")
    assert linked["target"]["status"] == "active"
    with pytest.raises(BusError, match="cycle"):
        _link(
            memories,
            scope,
            linked["target"],
            linked["source"],
            relationship="supersedes",
            key="cycle",
        )
    with pytest.raises(BusError, match="itself"):
        _link(memories, scope, linked["source"], linked["source"], key="self")
    assert memories.get(scope, first["id"])["memory"]["version"] == 2


def test_graph_failure_rolls_back_both_heads_and_edge_events(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memories, scope = bus.memories, str(tmp_path / "project")
    first, second = _entry(memories, scope, "one"), _entry(memories, scope, "two")
    saved = 0

    def fail_second(db: sqlite3.Connection, entry: Memory) -> None:
        nonlocal saved
        save_revision(db, entry)
        saved += 1
        if saved == 2:
            raise BusError("Injected graph failure")

    with monkeypatch.context() as patch:
        patch.setattr("services.memory_links.save_revision", fail_second)
        with pytest.raises(BusError, match="Injected graph"):
            _link(memories, scope, first, second)
    assert memories.get(scope, first["id"])["memory"] == first
    assert memories.get(scope, second["id"])["memory"] == second
    assert memories.get(scope, first["id"], section="relationships")["records"] == []
    assert memories.get(scope, first["id"], section="link_history")["records"] == []
    assert _link(memories, scope, first, second)["changed"]
