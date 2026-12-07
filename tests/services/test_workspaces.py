from dataclasses import replace
from pathlib import Path

import pytest

from adapters.tmux import Pane
from exceptions import BusError
from services.bus import Bus
from tests.harness.tmux import FakeTmux


def test_workspace_open_is_idempotent_and_never_launches_agents(
    bus: Bus, fake_tmux: FakeTmux
) -> None:
    assert bus.open_workspace("local")["created"] is True
    assert bus.open_workspace("local")["created"] is False
    assert bus.open_workspace("my-project")["created"] is True
    assert [name for name, _ in fake_tmux.created] == ["local", "my-project"]
    assert fake_tmux.spawned == []


def test_existing_workspace_still_opens_after_directory_is_removed(
    bus: Bus, tmp_path: Path, fake_tmux: FakeTmux
) -> None:
    fake_tmux.running.append("my-project")
    assert bus.open_workspace("my-project", str(tmp_path / "removed"))["created"] is False


def test_start_dry_run_does_not_create_session_or_panes(bus: Bus, fake_tmux: FakeTmux) -> None:
    result = bus.start_agents("my-project", dry_run=True)
    assert [item["name"] for item in result] == ["worker", "coordinator"]
    assert fake_tmux.created == []
    assert fake_tmux.spawned == []


def test_start_respects_order_and_workspace_and_skips_existing_agents(
    bus: Bus, fake_tmux: FakeTmux
) -> None:
    fake_tmux.agents.append(Pane("%100", "local", "worker"))
    first = bus.start_agents("my-project")
    second = bus.start_agents("my-project")
    assert [item["name"] for item in first] == ["worker", "coordinator"]
    assert all(item["status"] == "started" for item in first)
    assert all(item["status"] == "already_running" for item in second)
    assert [item[0] for item in fake_tmux.spawned] == ["my-project", "my-project"]


def test_start_selected_agents(bus: Bus) -> None:
    assert [item["name"] for item in bus.start_agents("my-project", ["coordinator"])] == [
        "coordinator"
    ]


def test_unknown_role_has_no_startup_side_effects(bus: Bus, fake_tmux: FakeTmux) -> None:
    with pytest.raises(BusError, match="Unknown agent"):
        bus.start_agents("my-project", ["worker", "typo"])
    assert fake_tmux.created == []
    assert fake_tmux.spawned == []


def test_missing_prompt_validated_before_any_startup(
    bus: Bus, tmp_path: Path, fake_tmux: FakeTmux
) -> None:
    profile = bus.config.workspaces["my-project"]
    missing = replace(profile.agents[1], prompt=tmp_path / "missing.md")
    bus.config.workspaces["my-project"] = replace(profile, agents=(profile.agents[0], missing))
    with pytest.raises(BusError, match="Prompt file"):
        bus.start_agents("my-project")
    assert fake_tmux.created == []


def test_screen_requires_exact_workspace(bus: Bus, fake_tmux: FakeTmux) -> None:
    fake_tmux.agents.append(Pane("%1", "local", "worker"))
    with pytest.raises(BusError, match="No running pane"):
        bus.read_agent_screen("my-project", "worker")
    assert bus.read_agent_screen("local", "worker")["text"] == "agent is working"


@pytest.mark.parametrize(
    "name",
    ["", "-x", "a:b", "a.b", "$(id)", "local\nother", "a" * 65],
    ids=["empty", "leading-hyphen", "colon", "dot", "shell-text", "newline", "too-long"],
)
def test_workspace_name_cannot_be_a_tmux_target_expression(
    bus: Bus, name: str, fake_tmux: FakeTmux
) -> None:
    with pytest.raises(BusError):
        bus.open_workspace(name)
    assert fake_tmux.created == []
