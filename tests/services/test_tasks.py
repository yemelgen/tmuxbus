from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from contracts import JsonObject
from exceptions import BusError
from models.agents import Agent
from services.bus import Bus
from services.tasks import Tasks


def _create_task(bus: Bus, name: str = "TASK-123", stage: str = "research") -> JsonObject:
    return bus.create_task("my-project", name, "owner", description="A concrete goal", stage=stage)


def _add_researcher(bus: Bus) -> None:
    profile = bus.config.workspaces["my-project"]
    agent = Agent("researcher", ("claude",), profile.directory, context_mode="per_task")
    bus.config.workspaces["my-project"] = replace(profile, agents=(*profile.agents, agent))


def test_task_status_is_persistent_and_scoped_by_workspace(bus: Bus) -> None:
    _create_task(bus)
    bus.create_task("local", "TASK-123", "owner", title="Separate task")
    bus.update_task("my-project", "TASK-123", "owner", activity="Reading the ticket")
    restarted = Bus(bus.config, bus.tmux)
    assert restarted.get_task("my-project", "TASK-123")["activity"] == "Reading the ticket"
    assert restarted.get_task("local", "TASK-123")["activity"] == ""


def test_spec_requires_resolved_questions_and_a_document_reference(bus: Bus) -> None:
    _create_task(bus)
    bus.update_task(
        "my-project",
        "TASK-123",
        "researcher",
        stage="spec",
        open_questions=["Which companies are in scope?"],
        spec_ref="reports/TASK-123.md",
    )
    with pytest.raises(BusError, match="Resolve"):
        bus.update_task("my-project", "TASK-123", "researcher", spec_ready=True)
    with pytest.raises(BusError, match="spec must be ready"):
        bus.update_task("my-project", "TASK-123", "coordinator", stage="implementation")
    bus.update_task("my-project", "TASK-123", "owner", open_questions=[], note="All companies")
    bus.update_task("my-project", "TASK-123", "researcher", spec_ready=True)
    result = bus.update_task("my-project", "TASK-123", "coordinator", stage="implementation")
    assert result["spec_ready"] is True
    assert any(
        event["details"]["note"] == "All companies"
        for event in bus.get_task("my-project", "TASK-123")["history"]
        if "note" in event["details"]
    )


def test_ready_spec_without_reference_is_rejected(bus: Bus) -> None:
    _create_task(bus)
    with pytest.raises(BusError, match="reference"):
        bus.update_task("my-project", "TASK-123", "owner", spec_ready=True)


def test_new_questions_clear_spec_readiness(bus: Bus) -> None:
    _create_task(bus)
    bus.update_task("my-project", "TASK-123", "owner", spec_ref="reports/spec.md", spec_ready=True)
    result = bus.update_task(
        "my-project", "TASK-123", "owner", open_questions=["What about retries?"]
    )
    assert result["spec_ready"] is False


def test_review_activity_qa_loops_and_release_evidence(bus: Bus) -> None:
    _create_task(bus, stage="implementation")
    for stage, activity in [
        ("review", "Addressing Qodo feedback"),
        ("qa", "Testing both layouts"),
        ("implementation", "Fixing the QA finding"),
        ("review", "Checking the fix"),
        ("qa", "Rechecking the flow"),
        ("release", "Watching production"),
    ]:
        task = bus.update_task(
            "my-project", "TASK-123", "coordinator", stage=stage, activity=activity
        )
        assert task["stage"] == stage
    task = bus.update_task(
        "my-project",
        "TASK-123",
        "monitor",
        stage="done",
        artifacts=["https://example.com/deploy-evidence"],
    )
    assert task["status"] == "done"
    assert task["artifacts"] == ["https://example.com/deploy-evidence"]


def test_blocked_tasks_require_a_reason_and_filter_correctly(bus: Bus) -> None:
    _create_task(bus)
    with pytest.raises(BusError, match="blocked_reason"):
        bus.update_task("my-project", "TASK-123", "researcher", status="blocked")
    bus.update_task(
        "my-project",
        "TASK-123",
        "researcher",
        status="blocked",
        blocked_reason="Waiting for the owner's scope decision",
        assignee="researcher",
    )
    assert len(bus.list_tasks("my-project", status="blocked", assignee="researcher")) == 1
    assert bus.list_tasks("my-project", stage="qa") == []


def test_optimistic_version_check_prevents_lost_updates(bus: Bus) -> None:
    original = _create_task(bus)
    bus.update_task("my-project", "TASK-123", "owner", note="Scope decision")
    with pytest.raises(BusError, match="changed"):
        bus.update_task(
            "my-project", "TASK-123", "worker", stage="spec", expected_version=original["version"]
        )
    assert bus.get_task("my-project", "TASK-123")["stage"] == "research"


def test_persistent_agents_and_selected_guests_receive_task_assignments_in_their_inbox(
    bus: Bus,
) -> None:
    _create_task(bus, stage="implementation")
    first = bus.assign_task("my-project", "TASK-123", "owner", "worker", "Implement", "worker-key")
    assert first["mode"] == "persistent"
    assert "TASK-123" in bus.read_messages("my-project", "worker")[0]["body"]
    bus.register_guest("my-project", "chosen-guest")
    second = bus.assign_task(
        "my-project", "TASK-123", "owner", "chosen-guest", "Investigate", "guest-key"
    )
    assert second["mode"] == "guest"
    assert len(bus.read_messages("my-project", "chosen-guest")) == 1


def test_assignment_retry_key_does_not_create_duplicate_runs(bus: Bus) -> None:
    _add_researcher(bus)
    _create_task(bus)
    first = bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "key")
    second = bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "key")
    assert first["id"] == second["id"]
    with pytest.raises(BusError, match="different request"):
        bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Different", "key")


def test_concurrent_claims_only_start_a_fresh_assignment_once(bus: Bus) -> None:
    _add_researcher(bus)
    _create_task(bus)
    bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "key")
    with ThreadPoolExecutor(max_workers=6) as executor:
        claims = list(
            executor.map(lambda _: bus.assignments.claim("my-project", "researcher"), range(6))
        )
    assert sum(run is not None for run in claims) == 1
    assert bus.get_task("my-project", "TASK-123")["status"] == "active"


def test_worker_result_returns_to_waiting_and_does_not_advance_the_stage(bus: Bus) -> None:
    _add_researcher(bus)
    _create_task(bus)
    bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "key")
    run = bus.assignments.claim("my-project", "researcher")
    assert run is not None
    bus.assignments.finish(run["id"], "done", "Findings in reports/TASK-123.md")
    task = bus.get_task("my-project", "TASK-123")
    assert task["status"] == "waiting"
    assert task["stage"] == "research"
    assert task["last_run"]["result"] == "Findings in reports/TASK-123.md"


def test_finishing_research_does_not_clear_a_block_waiting_for_user_answers(bus: Bus) -> None:
    _add_researcher(bus)
    _create_task(bus)
    bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "key")
    run = bus.assignments.claim("my-project", "researcher")
    assert run is not None
    bus.update_task(
        "my-project",
        "TASK-123",
        "researcher",
        status="blocked",
        blocked_reason="Need owner answer",
        open_questions=["Which scope?"],
    )
    bus.assignments.finish(run["id"], "done", "Waiting for answers")
    assert bus.get_task("my-project", "TASK-123")["status"] == "blocked"


def test_interrupted_research_is_not_automatically_replayed(bus: Bus) -> None:
    _add_researcher(bus)
    _create_task(bus)
    bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "key")
    bus.assignments.claim("my-project", "researcher")
    bus.assignments.interrupt_orphans("my-project", "researcher")
    assert bus.assignments.claim("my-project", "researcher") is None
    assert bus.get_task("my-project", "TASK-123")["last_run"]["status"] == "interrupted"
    assert bus.get_task("my-project", "TASK-123")["status"] == "blocked"


def test_cancelling_a_queued_research_assignment_allows_a_new_assignment(bus: Bus) -> None:
    _add_researcher(bus)
    _create_task(bus)
    bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "one")
    bus.update_task("my-project", "TASK-123", "owner", status="waiting")
    assert bus.get_task("my-project", "TASK-123")["last_run"]["status"] == "cancelled"
    new_run = bus.assign_task("my-project", "TASK-123", "owner", "researcher", "New brief", "two")
    claimed = bus.assignments.claim("my-project", "researcher")
    assert claimed is not None
    assert claimed["id"] == new_run["id"]


def test_assignment_cannot_bypass_spec_readiness(bus: Bus) -> None:
    _create_task(bus)
    with pytest.raises(BusError, match="spec must be ready"):
        bus.assign_task(
            "my-project", "TASK-123", "owner", "worker", "Implement", "key", stage="implementation"
        )
    assert bus.read_messages("my-project", "worker") == []


def test_artifacts_accumulate_and_replacing_spec_resets_readiness(bus: Bus) -> None:
    _create_task(bus)
    bus.update_task(
        "my-project",
        "TASK-123",
        "owner",
        artifacts=["reports/research.md"],
        spec_ref="reports/spec-v1.md",
        spec_ready=True,
    )
    task = bus.update_task(
        "my-project",
        "TASK-123",
        "owner",
        artifacts=["reports/qa.md"],
        spec_ref="reports/spec-v2.md",
    )
    assert task["artifacts"] == ["reports/research.md", "reports/qa.md"]
    assert task["spec_ready"] is False


def test_assignment_retry_without_stage_uses_original_stage_after_task_moves(bus: Bus) -> None:
    _add_researcher(bus)
    _create_task(bus)
    original = bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "key")
    run = bus.assignments.claim("my-project", "researcher")
    assert run is not None
    bus.assignments.finish(run["id"], "done", "Research complete")
    bus.update_task("my-project", "TASK-123", "owner", stage="spec")
    retry = bus.assign_task("my-project", "TASK-123", "owner", "researcher", "Research", "key")
    assert retry["id"] == original["id"]
    assert bus.get_task("my-project", "TASK-123")["stage"] == "spec"


def test_adding_spec_fields_preserves_existing_task_data(bus: Bus) -> None:
    _create_task(bus)
    with bus.store.connection() as db:
        for column in ("open_questions", "spec_ref", "spec_ready"):
            db.execute(f"ALTER TABLE tasks DROP COLUMN {column}")
    migrated = Tasks(bus.store).get("my-project", "TASK-123")
    assert migrated["description"] == "A concrete goal"
    assert migrated["open_questions"] == []
    assert migrated["spec_ready"] is False
