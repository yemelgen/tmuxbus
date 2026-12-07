import asyncio
import json
import subprocess
import sys
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn

import pytest
from fastmcp import Client

from adapters.tmux import Pane
from cli import main
from contracts import JsonObject
from exceptions import BusError
from server import create_server
from services.agents import run_current_agent
from services.bus import Bus
from tests.harness.tmux import FakeTmux


def _guest_entry(bus: Bus, name: str = "visitor", workspace: str = "local") -> JsonObject:
    return next(item for item in bus.list_agents(workspace) if item["name"] == name)


def _expire_guest(
    bus: Bus, name: str = "visitor", workspace: str = "local", stale: bool = False
) -> None:
    with bus.store.connection() as db:
        db.execute(
            "UPDATE guests SET last_seen=strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?), "
            "lease_expires_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?) "
            "WHERE workspace=? AND name=?",
            (
                "-2 days" if stale else "-91 seconds",
                "-2 days" if stale else "-1 second",
                workspace,
                name,
            ),
        )


def test_registration_expiry_restart_and_heartbeat_preserve_guest_mail(bus: Bus) -> None:
    registered = bus.register_guest("local", "visitor", "Investigate a feature")
    assert registered["running"] is True
    assert registered["heartbeat_interval_seconds"] == 30
    duration = datetime.fromisoformat(registered["lease_expires_at"]) - datetime.fromisoformat(
        registered["last_seen"]
    )
    assert duration.total_seconds() == 90
    bus.register_guest("local", "sender")
    sent = bus.send_message("local", "sender", "visitor", "Keep these findings")
    _expire_guest(bus)
    restarted = Bus(bus.config, bus.tmux)
    expired = _guest_entry(restarted)
    assert expired["running"] is False
    assert restarted.read_messages("local", "visitor")[0]["id"] == sent["id"]
    renewed = restarted.heartbeat_guest("local", "visitor")
    assert renewed["running"] is True
    assert renewed["scope"] == "Investigate a feature"
    assert renewed["last_seen"] > expired["last_seen"]
    assert restarted.read_messages("local", "visitor")[0]["acknowledged_at"] is None


def test_inspection_does_not_renew_a_guests_lease(bus: Bus) -> None:
    bus.register_guest("local", "visitor")
    _expire_guest(bus)
    before = _guest_entry(bus)
    bus.read_messages("local", "visitor")
    bus.acknowledge_messages("local", "visitor", [])
    assert _guest_entry(bus) == before


def test_heartbeat_is_scoped_and_never_creates_mailboxes(bus: Bus) -> None:
    bus.register_guest("local", "visitor")
    for workspace, name in (("my-project", "visitor"), ("local", "missing"), ("local", "worker")):
        with pytest.raises(BusError, match="No registered non-pane guest"):
            bus.heartbeat_guest(workspace, name)
    assert [item["name"] for item in bus.store.guests("local")] == ["visitor"]


def test_existing_guest_schema_migrates_without_claiming_old_guests_are_online(bus: Bus) -> None:
    bus.register_guest("local", "visitor", "Existing scope")
    bus.register_guest("local", "sender")
    sent = bus.send_message("local", "sender", "visitor", "Existing mail")
    with bus.store.connection() as db:
        db.execute("ALTER TABLE guests DROP COLUMN lease_expires_at")
        db.execute("ALTER TABLE guests DROP COLUMN disconnected_at")
    restarted = Bus(bus.config, bus.tmux)
    migrated = _guest_entry(restarted)
    assert migrated["scope"] == "Existing scope"
    assert migrated["lease_expires_at"] is None and migrated["running"] is False
    assert restarted.read_messages("local", "visitor")[0]["id"] == sent["id"]
    assert restarted.heartbeat_guest("local", "visitor")["running"] is True
    assert _guest_entry(Bus(bus.config, bus.tmux))["running"] is True


def test_departure_removes_unused_registration_but_preserves_history(bus: Bus) -> None:
    bus.register_guest("local", "visitor")
    bus.register_guest("local", "sender")
    sent = bus.send_message("local", "sender", "visitor", "Archived finding")
    bus.acknowledge_messages("local", "visitor", [sent["id"]])
    bus.create_task("local", "HISTORY", "visitor")
    assert bus.leave_guest("local", "visitor")["removed"] is True
    assert bus.leave_guest("local", "visitor")["removed"] is True
    assert "visitor" not in {item["name"] for item in bus.list_agents("local")}
    assert bus.read_messages("local", "visitor", include_acknowledged=True)[0]["id"] == sent["id"]
    assert bus.get_task("local", "HISTORY")["history"][0]["actor"] == "visitor"


def test_departure_retains_unread_mail_until_acknowledged(bus: Bus) -> None:
    bus.register_guest("local", "visitor")
    bus.register_guest("local", "sender")
    sent = bus.send_message("local", "sender", "visitor", "Pending finding")
    assert bus.leave_guest("local", "visitor")["removed"] is False
    assert _guest_entry(bus)["running"] is False
    assert bus.prune_guests() == 0
    bus.acknowledge_messages("local", "visitor", [sent["id"]])
    assert bus.prune_guests() == 1
    assert (
        bus.read_messages("local", "visitor", include_acknowledged=True)[0]["body"]
        == "Pending finding"
    )


def test_pending_outgoing_mail_keeps_its_departed_sender_registered(bus: Bus) -> None:
    bus.register_guest("local", "visitor")
    sent = bus.send_message("local", "visitor", "worker", "Please investigate")
    assert bus.leave_guest("local", "visitor")["removed"] is False
    bus.acknowledge_messages("local", "worker", [sent["id"]])
    assert bus.prune_guests() == 1


def test_active_assignment_keeps_a_departed_guest_assignee(bus: Bus) -> None:
    bus.register_guest("local", "visitor")
    bus.create_task("local", "WORK", "owner")
    run = bus.assign_task("local", "WORK", "owner", "visitor", "Investigate", "work")
    notices = bus.read_messages("local", "visitor")
    bus.acknowledge_messages("local", "visitor", [item["id"] for item in notices])
    assert bus.leave_guest("local", "visitor")["removed"] is False
    bus.assignment_state("local", "visitor", run["id"], claim_key="conversation")
    bus.assignment_state("local", "visitor", run["id"], status="done", result="Complete")
    assert bus.prune_guests() == 1
    assert bus.get_task("local", "WORK")["last_run"]["result"] == "Complete"


def test_report_recipient_survives_departure_and_receives_the_final_result(bus: Bus) -> None:
    bus.register_guest("local", "visitor")
    bus.create_task("local", "REPORT", "visitor")
    run = bus.assign_task("local", "REPORT", "visitor", "worker", "Investigate", "report")
    notices = bus.read_messages("local", "worker")
    bus.acknowledge_messages("local", "worker", [item["id"] for item in notices])
    assert bus.leave_guest("local", "visitor")["removed"] is False
    bus.assignment_state("local", "worker", run["id"], claim_key="conversation")
    bus.assignment_state("local", "worker", run["id"], status="done", result="Final result")
    assert bus.prune_guests() == 0
    result = bus.read_messages("local", "visitor")[0]
    assert "Final result" in result["body"]
    bus.acknowledge_messages("local", "visitor", [result["id"]])
    assert bus.prune_guests() == 1


def test_crashed_guests_get_a_grace_period_while_live_and_pending_guests_stay(bus: Bus) -> None:
    for name in ("stale", "recent", "online", "pending"):
        bus.register_guest("local", name)
    _expire_guest(bus, "stale", stale=True)
    _expire_guest(bus, "pending", stale=True)
    bus.send_message("local", "online", "pending", "Do not lose this")
    with bus.store.connection() as db:
        db.execute(
            "UPDATE guests SET lease_expires_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-1 second') "
            "WHERE name='recent'"
        )
    assert bus.prune_guests() == 1
    remaining = {item["name"] for item in bus.store.guests("local")}
    assert remaining == {"recent", "online", "pending"}


def test_cleanup_cannot_leave_a_message_for_an_unregistered_guest(
    bus: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus.register_guest("local", "visitor")
    bus.register_guest("local", "sender")
    enqueue = bus.store.enqueue

    def remove_before_enqueue(*args: Any, **kwargs: Any) -> JsonObject:
        assert bus.leave_guest("local", "visitor")["removed"]
        return enqueue(*args, **kwargs)

    monkeypatch.setattr(bus.store, "enqueue", remove_before_enqueue)
    with pytest.raises(BusError, match="No registered non-pane guest"):
        bus.send_message("local", "sender", "visitor", "Racing with departure")
    assert bus.read_messages("local", "visitor") == []


def test_assignment_rolls_back_if_its_guest_report_recipient_leaves(
    bus: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus.register_guest("local", "visitor")
    bus.create_task("local", "RACE", "visitor")
    assign = bus.assignments.assign

    def leave_before_assign(*args: Any, **kwargs: Any) -> JsonObject:
        assert bus.leave_guest("local", "visitor")["removed"]
        return dict(assign(*args, **kwargs))

    monkeypatch.setattr(bus.assignments, "assign", leave_before_assign)
    with pytest.raises(BusError, match="No registered non-pane guest"):
        bus.assign_task("local", "RACE", "visitor", "worker", "Investigate", "race")
    assert bus.get_task("local", "RACE")["last_run"] is None
    assert bus.read_messages("local", "worker") == []


def test_heartbeat_and_cleanup_serialize_without_resurrecting_a_removed_guest(bus: Bus) -> None:
    bus.register_guest("local", "visitor")
    _expire_guest(bus, stale=True)

    def heartbeat() -> bool:
        try:
            running = bus.heartbeat_guest("local", "visitor")["running"]
            assert isinstance(running, bool)
            return running
        except BusError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        refreshed = executor.submit(heartbeat)
        pruned = executor.submit(bus.prune_guests)
    if refreshed.result():
        assert pruned.result() == 0 and _guest_entry(bus)["running"] is True
    else:
        assert pruned.result() == 1 and bus.store.guests("local") == []


def test_local_guest_launcher_renews_presence_and_removes_unused_entry_on_exit(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setattr("services.presence.GUEST_HEARTBEAT_SECONDS", 0.01)

    def fake_client(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        name = kwargs["env"]["TMUXBUS_AGENT"]
        _expire_guest(bus, name)
        deadline = time.monotonic() + 2
        while not _guest_entry(bus, name)["running"]:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return subprocess.CompletedProcess(command, 7)

    monkeypatch.setattr("services.agents.subprocess.run", fake_client)
    assert run_current_agent(bus, name="investigation", command=[sys.executable], guest=True) == 7
    assert bus.store.guests("local") == []


def test_failed_guest_start_still_cleans_up_presence(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TMUX_PANE", raising=False)

    def fail_to_start(*args: Any, **kwargs: Any) -> NoReturn:
        raise OSError("fake client could not start")

    monkeypatch.setattr("services.agents.subprocess.run", fail_to_start)
    with pytest.raises(OSError, match="could not start"):
        run_current_agent(bus, name="investigation", command=[sys.executable], guest=True)
    assert bus.store.guests("local") == []


def test_pane_guests_keep_pane_presence_and_cannot_leave_through_lease_tools(
    bus: Bus, fake_tmux: FakeTmux
) -> None:
    fake_tmux.agents.append(Pane("%1", "local", "pane-visitor", guest=True))
    with pytest.raises(BusError, match="Pane-backed"):
        bus.leave_guest("local", "pane-visitor")
    pane = _guest_entry(bus, "pane-visitor")
    assert pane["kind"] == "pane" and pane["guest"] and pane["running"]


def test_mcp_presence_tools_and_maintenance_cleanup(bus: Bus) -> None:
    bus.register_guest("local", "stale")
    _expire_guest(bus, "stale", stale=True)

    async def scenario() -> None:
        async with Client(create_server(bus)) as client:
            deadline = asyncio.get_running_loop().time() + 2
            while bus.store.guests("local"):
                assert asyncio.get_running_loop().time() < deadline
                await asyncio.sleep(0.01)
            created = await client.call_tool(
                "register_guest", {"workspace": "local", "name": "visitor"}
            )
            assert created.structured_content["running"] is True
            _expire_guest(bus)
            refreshed = await client.call_tool(
                "heartbeat_guest", {"workspace": "local", "agent": "visitor"}
            )
            assert refreshed.structured_content["running"] is True
            left = await client.call_tool("leave_guest", {"workspace": "local", "agent": "visitor"})
            assert left.structured_content["removed"] is True

    asyncio.run(scenario())


@pytest.mark.parametrize("action", ["heartbeat", "leave"], ids=["renew", "depart"])
def test_cli_guest_presence_commands(
    bus: Bus,
    action: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bus.register_guest("local", "visitor")
    monkeypatch.setattr("services.bus.Bus", lambda config: bus)
    assert (
        main(["--config", str(tmp_path / "config.toml"), "guest", action, "visitor", "-w", "local"])
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["running"] is (action == "heartbeat")
