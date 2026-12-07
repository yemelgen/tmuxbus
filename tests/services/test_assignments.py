import asyncio
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any, NoReturn

import httpx
import pytest
from fastmcp import Client

from contracts import JsonObject
from exceptions import BusError
from server import create_server
from services.assignments import _digest
from services.bus import Bus
from services.research import execute_claimed


@pytest.fixture
def delegated(bus: Bus) -> Bus:
    bus.register_guest("local", "chatgpt")
    return bus


def _assign_task(
    bus: Bus, task: str = "BUS-1", key: str = "assignment-1", instructions: str = "Research safely"
) -> JsonObject:
    with bus.store.connection() as db:
        exists = db.execute(
            "SELECT 1 FROM tasks WHERE workspace='local' AND name=?", (task,)
        ).fetchone()
    if not exists:
        bus.create_task("local", task, "chatgpt")
    return bus.assign_task("local", task, "chatgpt", "worker", instructions, key)


def test_claim_finish_and_results_are_durable_without_client_credentials(delegated: Bus) -> None:
    bus = delegated
    run = _assign_task(bus)
    assert _assign_task(bus)["id"] == run["id"]
    assert bus.get_task("local", "BUS-1")["last_run"]["report_recipient"] == "chatgpt"
    claimed = bus.assignment_state("local", "worker", run["id"], claim_key="conversation-a")
    assert claimed["status"] == "running" and not claimed["replayed"]
    assert bus.assignment_state("local", "worker", run["id"], claim_key="conversation-a")[
        "replayed"
    ]
    with pytest.raises(BusError, match="already claimed"):
        bus.assignment_state("local", "worker", run["id"], claim_key="conversation-b")
    bus.update_task("local", "BUS-1", "worker", activity="Inspecting code", note="Progress")
    done = bus.assignment_state(
        "local", "worker", run["id"], status="done", result="Findings ready"
    )
    assert done["started_at"] and done["finished_at"]
    assert bus.assignment_state(
        "local", "worker", run["id"], status="done", result="Findings ready"
    )["replayed"]
    with pytest.raises(BusError, match="different result"):
        bus.assignment_state("local", "worker", run["id"], status="done", result="Changed")
    restarted = Bus(bus.config, bus.tmux)
    task = restarted.get_task("local", "BUS-1")
    assert task["status"] == "waiting" and task["stage"] == "research"
    assert "authenticated_issuer" not in task["last_run"]
    messages = restarted.read_messages("local", "chatgpt")
    assert len(messages) == 1 and "Findings ready" in messages[0]["body"]
    assert "Findings ready" not in json.dumps(task["history"])


def test_routing_and_project_scope_are_checked(delegated: Bus, tmp_path: Path) -> None:
    bus = delegated
    run = _assign_task(bus)
    for workspace, agent in (("my-project", "worker"), ("local", "coordinator")):
        with pytest.raises(BusError, match="workspace/agent"):
            bus.assignment_state(workspace, agent, run["id"], claim_key="wrong")
    with pytest.raises(BusError, match="Claim"):
        bus.assignment_state("local", "worker", run["id"], status="done", result="Unclaimed")
    current = bus.config.workspaces["local"]
    bus.config.workspaces["local"] = replace(
        current, agents=(replace(current.agents[0], directory=tmp_path.parent / "other"),)
    )
    with pytest.raises(BusError, match="project root changed"):
        bus.assignment_state("local", "worker", run["id"], claim_key="wrong-root")
    with pytest.raises(BusError, match="outside its project root"):
        bus.assign_task("local", "BUS-1", "chatgpt", "worker", "Other project", "other")


def test_team_members_in_separate_directories_share_the_workspace_root(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team = bus.config.workspaces["my-project"]
    worker, coordinator = (
        replace(agent, directory=tmp_path / folder)
        for agent, folder in zip(team.agents, ("backend", "frontend"), strict=True)
    )
    bus.config.workspaces["my-project"] = replace(team, agents=(worker, coordinator))
    bus.create_task("my-project", "BUS-2", "owner", stage="implementation")
    first = bus.assign_task("my-project", "BUS-2", "owner", "worker", "Build the API", "api")
    second = bus.assign_task("my-project", "BUS-2", "owner", "coordinator", "Build the UI", "ui")
    assert first["project_root"] == second["project_root"] == str(tmp_path)
    claimed = bus.assignment_state("my-project", "coordinator", second["id"], claim_key="ui-1")
    monkeypatch.setattr("services.research.execute_assignment", lambda *args: ("done", "Built"))
    status, _ = execute_claimed(bus.config, "my-project", coordinator, claimed, bus.tasks)
    assert status == "done"


def test_instruction_integrity_stale_assignments_and_spec_readiness(delegated: Bus) -> None:
    bus = delegated
    old = _assign_task(bus)
    new = _assign_task(bus, key="replacement", instructions="Updated brief")
    with pytest.raises(BusError, match="superseded"):
        bus.assignment_state("local", "worker", old["id"], claim_key="stale")
    with pytest.raises(BusError, match="spec must be ready"):
        bus.assign_task(
            "local", "BUS-1", "chatgpt", "worker", "Implement", "impl", "implementation"
        )
    with bus.store.connection() as db:
        db.execute("UPDATE task_runs SET instructions='Tampered' WHERE id=?", (new["id"],))
    with pytest.raises(BusError, match="instructions changed"):
        bus.assignment_state("local", "worker", new["id"], claim_key="tampered")


def test_concurrent_claims_start_only_one_conversation(delegated: Bus) -> None:
    bus = delegated
    run = _assign_task(bus)

    def claim(key: str) -> bool:
        try:
            bus.assignment_state("local", "worker", run["id"], claim_key=key)
            return True
        except BusError:
            return False

    with ThreadPoolExecutor(max_workers=5) as executor:
        assert sum(executor.map(claim, [f"conversation-{i}" for i in range(5)])) == 1
    with pytest.raises(BusError, match="active assignment"):
        bus.assign_task("local", "BUS-1", "chatgpt", "worker", "Overlap", "overlap")


def test_cancellation_is_explicit_idempotent_and_reported(delegated: Bus) -> None:
    bus = delegated
    run = _assign_task(bus)
    bus.assignment_state("local", "worker", run["id"], claim_key="claim")
    cancelled = bus.cancel_assignment(
        "local", "worker", run["id"], "chatgpt", "Requirements changed"
    )
    assert cancelled["status"] == "cancelled"
    assert bus.cancel_assignment("local", "worker", run["id"], "chatgpt", "Requirements changed")[
        "replayed"
    ]
    with pytest.raises(BusError, match="no longer executable"):
        bus.assignment_state("local", "worker", run["id"])
    with pytest.raises(BusError, match="running assignment"):
        bus.assignment_state("local", "worker", run["id"], status="done", result="Continue anyway")
    stopped = bus.assignment_state(
        "local", "worker", run["id"], status="stopped", result="Ignored arbitrary payload"
    )
    assert stopped["status"] == "cancelled" and "arbitrary" not in stopped["result"]
    assert len(bus.read_messages("local", "chatgpt")) == 1
    assert bus.get_task("local", "BUS-1")["blocked_reason"] == "Requirements changed"


def test_assignment_and_completion_messages_commit_with_their_records(
    delegated: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus = delegated
    bus.create_task("local", "ATOMIC", "chatgpt")
    enqueue = bus.store.enqueue

    def crash(*args: Any, **kwargs: Any) -> NoReturn:
        raise OSError("simulated failure before notification commit")

    monkeypatch.setattr(bus.store, "enqueue", crash)
    with pytest.raises(OSError):
        bus.assign_task("local", "ATOMIC", "chatgpt", "worker", "Research", "atomic")
    with bus.store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM task_runs WHERE task='ATOMIC'").fetchone()[0] == 0
    monkeypatch.setattr(bus.store, "enqueue", enqueue)
    run = _assign_task(bus, task="ATOMIC", key="atomic")
    bus.assignment_state("local", "worker", run["id"], claim_key="claim")
    monkeypatch.setattr(bus.store, "enqueue", crash)
    with pytest.raises(OSError):
        bus.assignment_state("local", "worker", run["id"], status="done", result="Report")
    assert bus.assignment_state("local", "worker", run["id"])["status"] == "running"
    monkeypatch.setattr(bus.store, "enqueue", enqueue)
    bus.assignment_state("local", "worker", run["id"], status="done", result="Report")
    assert len(bus.read_messages("local", "chatgpt")) == 1


def test_cancellation_rolls_back_task_history_and_message_after_enqueue(
    delegated: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus = delegated
    run = _assign_task(bus)
    bus.assignment_state("local", "worker", run["id"], claim_key="conversation")
    original = bus.get_task("local", "BUS-1")
    enqueue = bus.store.enqueue

    def enqueue_then_fail(*args: Any, **kwargs: Any) -> NoReturn:
        enqueue(*args, **kwargs)
        raise OSError("simulated failure after report insertion")

    monkeypatch.setattr(bus.store, "enqueue", enqueue_then_fail)
    with pytest.raises(OSError, match="after report insertion"):
        bus.cancel_assignment("local", "worker", run["id"], "chatgpt", "Changed requirements")

    assert bus.get_task("local", "BUS-1") == original
    assert bus.assignment_state("local", "worker", run["id"])["status"] == "running"
    assert bus.read_messages("local", "chatgpt") == []


def test_unregistered_actor_is_only_an_audit_label(bus: Bus) -> None:
    bus.create_task("local", "LABEL", "owner-label")
    run = bus.assign_task("local", "LABEL", "owner-label", "worker", "Research", "label")
    assert run["report_recipient"] == ""
    bus.assignment_state("local", "worker", run["id"], claim_key="label")
    bus.assignment_state("local", "worker", run["id"], status="done", result="Done")
    assert bus.read_messages("local", "owner-label") == []


def test_old_grant_state_migrates_execution_context_without_enforcing_identity(
    delegated: Bus, tmp_path: Path
) -> None:
    bus = delegated
    run = _assign_task(bus)
    claimed = bus.assignment_state("local", "worker", run["id"], claim_key="original")
    with bus.store.connection() as db:
        db.executescript("""
            CREATE TABLE bus_clients(id TEXT PRIMARY KEY,address TEXT);
            CREATE TABLE delegation_grants(id TEXT PRIMARY KEY,issuer TEXT,root TEXT);
            CREATE TABLE delegated_runs(run_id INTEGER,grant_id TEXT,instruction_hash TEXT,
                claim_key TEXT,finish_hash TEXT);
            INSERT INTO bus_clients VALUES('old-source','chatgpt');
        """)
        db.execute(
            "INSERT INTO delegation_grants VALUES('old-grant','old-source',?)", (str(tmp_path),)
        )
        db.execute(
            "INSERT INTO delegated_runs VALUES(?,'old-grant',?,'original',NULL)",
            (run["id"], _digest(run["instructions"])),
        )
        db.execute(
            "UPDATE task_runs SET project_root='',report_recipient='',instruction_hash='',"
            "claim_key=NULL WHERE id=?",
            (run["id"],),
        )
        db.execute("UPDATE tasks SET project_root='' WHERE name='BUS-1'")
    restarted = Bus(bus.config, bus.tmux)
    migrated = restarted.assignment_state("local", "worker", run["id"], claim_key="original")
    assert migrated["replayed"] and migrated["project_root"] == str(tmp_path)
    assert (
        migrated["report_recipient"] == "chatgpt"
        and migrated["started_at"] == claimed["started_at"]
    )
    restarted.assignment_state(
        "local", "worker", run["id"], status="done", result="Migrated result"
    )
    assert "Migrated result" in restarted.read_messages("local", "chatgpt")[0]["body"]


def test_orphan_recovery_preserves_history_and_does_not_replay(delegated: Bus) -> None:
    bus = delegated
    run = _assign_task(bus)
    with bus.store.connection() as db:
        db.execute("UPDATE task_runs SET mode='per_task' WHERE id=?", (run["id"],))
    bus.assignments.claim("local", "worker")
    restarted = Bus(bus.config, bus.tmux)
    restarted.assignments.interrupt_orphans("local", "worker")
    assert restarted.assignments.claim("local", "worker") is None
    assert restarted.get_task("local", "BUS-1")["last_run"]["status"] == "interrupted"
    assert "interrupted" in restarted.read_messages("local", "chatgpt")[0]["body"]


def test_cancellation_between_claim_and_launch_never_starts_child(
    delegated: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus = delegated
    run = _assign_task(bus)
    claimed = bus.assignment_state("local", "worker", run["id"], claim_key="managed")
    bus.cancel_assignment("local", "worker", run["id"], "chatgpt", "Stop before launch")

    def forbidden(*args: Any, **kwargs: Any) -> NoReturn:
        raise AssertionError("Cancelled work must not start a process")

    monkeypatch.setattr("services.research.execute_assignment", forbidden)
    status, _ = execute_claimed(
        bus.config, "local", bus.config.workspaces["local"].agents[0], claimed, bus.tasks
    )
    assert status == "stopped" and len(bus.read_messages("local", "chatgpt")) == 1


def test_managed_checkpoint_stops_cancelled_fake_process(delegated: Bus, tmp_path: Path) -> None:
    bus = delegated
    fake = tmp_path / "fake-claude"
    marker = tmp_path / "must-not-exist"
    fake.write_text(
        f"#!{sys.executable}\nimport pathlib,time\ntime.sleep(5)\n"
        f"pathlib.Path({str(marker)!r}).touch()\n"
    )
    fake.chmod(0o755)
    agent = replace(
        bus.config.workspaces["local"].agents[0], command=(str(fake),), context_mode="per_task"
    )
    run = _assign_task(bus)
    claimed = bus.assignment_state("local", "worker", run["id"], claim_key="managed")

    def cancel(_child: subprocess.Popen[str]) -> None:
        bus.cancel_assignment("local", "worker", run["id"], "chatgpt", "Stop process")

    status, _ = execute_claimed(bus.config, "local", agent, claimed, bus.tasks, cancel)
    assert status == "stopped" and not marker.exists()
    assert len(bus.read_messages("local", "chatgpt")) == 1


def test_shared_bearer_supports_all_routine_callers_without_header_changes(delegated: Bus) -> None:
    bus = delegated
    shared = "existing-shared-upstream-test-token"

    async def scenario() -> None:
        app = create_server(bus, shared).http_app(path="/mcp", stateless_http=True)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost"
            ) as client:

                async def call(
                    name: str, args: JsonObject, token: str | None = shared
                ) -> JsonObject | int:
                    headers = {
                        "Accept": "application/json, text/event-stream",
                        "CF-Access-Jwt-Assertion": "edge-verified-test-assertion",
                        "X-Forwarded-Proto": "https",
                    }
                    if token is not None:
                        headers["Authorization"] = f"Bearer {token}"
                    response = await client.post(
                        "/mcp",
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "tools/call",
                            "params": {"name": name, "arguments": args},
                        },
                    )
                    if response.status_code != 200:
                        return response.status_code
                    payload = (
                        response.json()
                        if response.headers["content-type"].startswith("application/json")
                        else json.loads(
                            next(
                                line[6:]
                                for line in response.text.splitlines()
                                if line.startswith("data: ")
                            )
                        )
                    )
                    result = payload["result"]
                    assert not result.get("isError")
                    structured = result.get("structuredContent") or json.loads(
                        result["content"][0]["text"]
                    )
                    assert isinstance(structured, dict)
                    return structured

                assert await call("list_agents", {"workspace": "local"}, None) == 401
                assert await call("list_agents", {"workspace": "local"}, "wrong") == 401
                await call(
                    "create_task", {"workspace": "local", "name": "HTTP", "actor": "chatgpt"}
                )
                run = await call(
                    "assign_task",
                    {
                        "workspace": "local",
                        "name": "HTTP",
                        "actor": "chatgpt",
                        "agent": "worker",
                        "instructions": "Routine research",
                        "idempotency_key": "http",
                    },
                )
                assert isinstance(run, dict)
                # The worker uses the same transport credential and supplies a routing label.
                await call(
                    "claim_assignment",
                    {
                        "workspace": "local",
                        "agent": "worker",
                        "run_id": run["id"],
                        "idempotency_key": "worker-conversation",
                    },
                )
                await call(
                    "finish_assignment",
                    {
                        "workspace": "local",
                        "agent": "worker",
                        "run_id": run["id"],
                        "status": "done",
                        "result": "Shared authenticated result",
                    },
                )
                inbox = await call("read_messages", {"workspace": "local", "agent": "chatgpt"})
                assert isinstance(inbox, dict)
                assert "Shared authenticated result" in inbox["result"][0]["body"]

    asyncio.run(scenario())


def test_tool_contract_has_no_enrollment_grant_or_individual_identity_requirement(
    delegated: Bus,
) -> None:
    async def scenario() -> None:
        async with Client(create_server(delegated)) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            assert "whoami" not in tools
            assert "grant_id" not in tools["assign_task"].inputSchema["properties"]
            assert "agent" in tools["claim_assignment"].inputSchema["properties"]
            assert "cancel_assignment" in tools
            assert not any("credential" in name or "grant" in name for name in tools)

    asyncio.run(scenario())
