import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from adapters.tmux import Pane
from contracts import JsonObject
from exceptions import BusError
from models.agents import Guest
from services.bus import Bus
from tests.harness.agents import dry_run_agent
from tests.harness.tmux import CurrentTmux, FakeTmux

WORKSPACE = "my-project"
GUEST = "research-queue"


@pytest.fixture(autouse=True)
def configured_guest(bus: Bus) -> None:
    profile = bus.config.workspaces[WORKSPACE]
    bus.config.workspaces[WORKSPACE] = replace(profile, guests=(Guest(GUEST, "Research queue"),))


def _entry(bus: Bus, name: str = GUEST) -> JsonObject:
    return next(item for item in bus.list_agents(WORKSPACE) if item["name"] == name)


def _expire(bus: Bus, name: str = GUEST, stale: bool = False) -> None:
    with bus.store.connection() as db:
        db.execute(
            "UPDATE guests SET last_seen=strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?), "
            "lease_expires_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?) "
            "WHERE workspace=? AND name=?",
            (
                "-2 days" if stale else "-91 seconds",
                "-2 days" if stale else "-1 second",
                WORKSPACE,
                name,
            ),
        )


def _remove_entry(bus: Bus) -> None:
    profile = bus.config.workspaces[WORKSPACE]
    bus.config.workspaces[WORKSPACE] = replace(profile, guests=())


def test_unheld_configured_guest_is_listed_without_presence(bus: Bus) -> None:
    assert _entry(bus) == {
        "workspace": WORKSPACE,
        "name": GUEST,
        "kind": "guest",
        "configured": True,
        "scope": "Research queue",
        "running": False,
        "last_seen": None,
        "lease_expires_at": None,
        "disconnected_at": None,
        "heartbeat_interval_seconds": 30,
    }


def test_mail_waits_while_nobody_holds_the_address(bus: Bus) -> None:
    bus.register_guest(WORKSPACE, "sender")
    sent = bus.send_message(WORKSPACE, "sender", GUEST, "Waiting finding")
    assert sent["wake_status"] == "guest"
    assert bus.read_messages(WORKSPACE, GUEST)[0]["id"] == sent["id"]
    assert _entry(bus)["last_seen"] is None


def test_attaching_preserves_waiting_mail_and_the_configured_scope(bus: Bus) -> None:
    bus.register_guest(WORKSPACE, "sender")
    sent = bus.send_message(WORKSPACE, "sender", GUEST, "Waiting finding")
    attached = bus.register_guest(WORKSPACE, GUEST, "A session's own description")
    assert attached["configured"] is True and attached["running"] is True
    assert attached["scope"] == "Research queue"
    assert attached["last_seen"] is not None
    assert bus.read_messages(WORKSPACE, GUEST)[0]["id"] == sent["id"]


def test_holder_renews_the_lease_with_heartbeats(bus: Bus) -> None:
    bus.register_guest(WORKSPACE, GUEST)
    _expire(bus)
    assert _entry(bus)["running"] is False
    assert bus.heartbeat_guest(WORKSPACE, GUEST)["running"] is True
    assert _entry(bus)["running"] is True


def test_departure_keeps_the_address(bus: Bus) -> None:
    bus.register_guest(WORKSPACE, GUEST)
    assert bus.leave_guest(WORKSPACE, GUEST) == {
        "workspace": WORKSPACE,
        "name": GUEST,
        "running": False,
        "removed": False,
    }
    entry = _entry(bus)
    assert entry["configured"] is True and entry["running"] is False
    assert entry["disconnected_at"] is not None


def test_leaving_an_unheld_address_reports_it_kept(bus: Bus) -> None:
    assert bus.leave_guest(WORKSPACE, GUEST)["removed"] is False
    assert _entry(bus)["configured"] is True


@pytest.mark.parametrize("departed", [True, False], ids=["departed", "crashed"])
def test_cleanup_never_removes_a_configured_guest(bus: Bus, departed: bool) -> None:
    bus.register_guest(WORKSPACE, GUEST)
    if departed:
        bus.leave_guest(WORKSPACE, GUEST)
    _expire(bus, stale=True)
    assert bus.prune_guests() == 0
    assert _entry(bus)["last_seen"] is not None
    bus.register_guest(WORKSPACE, "sender")
    assert bus.send_message(WORKSPACE, "sender", GUEST, "Still addressable")["id"]


def test_second_holder_is_refused_with_the_lease_expiry(bus: Bus) -> None:
    held = bus.register_guest(WORKSPACE, GUEST)
    expiry = re.escape(held["lease_expires_at"])
    with pytest.raises(BusError, match=f"live holder until {expiry}"):
        bus.register_guest(WORKSPACE, GUEST)
    assert _entry(bus)["lease_expires_at"] == held["lease_expires_at"]


def test_concurrent_attaches_admit_one_holder(bus: Bus) -> None:
    def attach() -> bool:
        try:
            return bool(bus.register_guest(WORKSPACE, GUEST)["running"])
        except BusError:
            return False

    with ThreadPoolExecutor(max_workers=4) as executor:
        attached = list(executor.map(lambda _: attach(), range(4)))
    assert attached.count(True) == 1


@pytest.mark.parametrize("released", ["leave", "expiry"], ids=["departed", "expired"])
def test_next_holder_attaches_once_the_lease_ends(bus: Bus, released: str) -> None:
    bus.register_guest(WORKSPACE, GUEST)
    if released == "leave":
        bus.leave_guest(WORKSPACE, GUEST)
    else:
        _expire(bus)
    attached = bus.register_guest(WORKSPACE, GUEST)
    assert attached["running"] is True and attached["disconnected_at"] is None


def test_ad_hoc_pane_agents_are_numbered_away_from_configured_guests(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux(WORKSPACE)
    for guest in (False, True):
        result = dry_run_agent(bus, name="research", role="queue", guest=guest)
        assert result["agent"] == f"{GUEST}-2"


def test_running_pane_with_the_name_holds_the_inbox_until_it_exits(
    bus: Bus, fake_tmux: FakeTmux
) -> None:
    fake_tmux.agents.append(Pane("%1", WORKSPACE, GUEST))
    assert _entry(bus)["kind"] == "pane"
    with pytest.raises(BusError, match="reserved for a pane agent"):
        bus.register_guest(WORKSPACE, GUEST)
    fake_tmux.agents.clear()
    assert _entry(bus)["configured"] is True


def test_team_start_never_launches_a_configured_guest(bus: Bus) -> None:
    planned = bus.start_agents(WORKSPACE, dry_run=True)
    assert [item["name"] for item in planned] == ["worker", "coordinator"]
    with pytest.raises(BusError, match="Unknown agent"):
        bus.start_agents(WORKSPACE, [GUEST], dry_run=True)


def test_assignment_waits_for_a_holder_and_reports_back(bus: Bus) -> None:
    bus.register_guest(WORKSPACE, "owner")
    bus.create_task(WORKSPACE, "RESEARCH", "owner")
    run = bus.assign_task(WORKSPACE, "RESEARCH", "owner", GUEST, "Investigate", "research")
    assert run["mode"] == "guest"
    notice = bus.read_messages(WORKSPACE, GUEST)[0]
    assert notice["wake_status"] == "guest" and "Investigate" in notice["body"]
    bus.register_guest(WORKSPACE, GUEST)
    bus.assignment_state(WORKSPACE, GUEST, run["id"], claim_key="session")
    bus.assignment_state(WORKSPACE, GUEST, run["id"], status="done", result="Findings")
    assert "Findings" in bus.read_messages(WORKSPACE, "owner")[0]["body"]


def test_configured_guest_can_assign_work_and_receive_the_result_offline(bus: Bus) -> None:
    bus.create_task(WORKSPACE, "REVIEW", GUEST)
    run = bus.assign_task(WORKSPACE, "REVIEW", GUEST, "worker", "Review", "review")
    bus.assignment_state(WORKSPACE, "worker", run["id"], claim_key="worker")
    bus.assignment_state(WORKSPACE, "worker", run["id"], status="done", result="Reviewed")
    report = bus.read_messages(WORKSPACE, GUEST)[0]
    assert report["wake_status"] == "guest" and "Reviewed" in report["body"]


def test_removed_entry_falls_back_to_guest_cleanup_and_keeps_mail(bus: Bus) -> None:
    bus.register_guest(WORKSPACE, "sender")
    sent = bus.send_message(WORKSPACE, "sender", GUEST, "Unread when removed")
    _remove_entry(bus)
    assert "configured" not in _entry(bus)
    _expire(bus, stale=True)
    assert bus.prune_guests() == 0
    bus.acknowledge_messages(WORKSPACE, GUEST, [sent["id"]])
    assert bus.prune_guests() == 1
    assert GUEST not in {item["name"] for item in bus.list_agents(WORKSPACE)}
    history = bus.read_messages(WORKSPACE, GUEST, include_acknowledged=True)
    assert history[0]["body"] == "Unread when removed"


def test_removed_entry_departs_like_a_guest(bus: Bus) -> None:
    bus.register_guest(WORKSPACE, GUEST)
    _remove_entry(bus)
    assert bus.leave_guest(WORKSPACE, GUEST)["removed"] is True


def test_unreadable_workspace_file_does_not_block_cleanup(bus: Bus, tmp_path: Path) -> None:
    manifest = tmp_path / "project" / "tmuxbus.toml"
    manifest.parent.mkdir()
    manifest.write_text(
        '[workspace]\nname = "registered"\n\n[[workspace.guests]]\nname = "research-queue"\n'
    )
    bus.register_workspace(manifest)
    bus.register_guest("registered", GUEST)
    bus.leave_guest("registered", GUEST)
    manifest.write_text("[workspace")
    assert bus.prune_guests() == 1
