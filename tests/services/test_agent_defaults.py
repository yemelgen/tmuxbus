import json
import shlex
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from adapters.tmux import Pane
from config import Config
from exceptions import BusError
from models.agents import Agent, Guest, Workspace
from services.agent_defaults import directory_agent, read_header, resolve_agent
from services.agents import run_current_agent
from services.bus import Bus
from services.profiles import Profiles
from tests.harness.agents import dry_run_agent
from tests.harness.tmux import CurrentTmux, FakeTmux


def test_nearest_named_header_supplies_defaults_and_quoted_command(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "---\nname: example\nrole: maintainer\nscope: Example project\n"
        'command: example-cli --model "a model"\n---\n# Guidance\n'
    )
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "AGENTS.md").write_text("# Additional guidance\n")
    agent = directory_agent(nested)
    assert agent.name == "example-maintainer"
    assert agent.command == ("example-cli", "--model", "a model")
    assert agent.scope == "Example project"
    assert agent.directory == nested


def test_explicit_parameters_override_header(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "---\nname: default\nrole: maintainer\nscope: Default scope\ncommand: claude\n---\n"
    )
    agent = directory_agent(
        tmp_path, "guest", "researcher", "Investigation", command=["codex", "--no-daemon"]
    )
    assert agent.name == "guest-researcher"
    assert agent.scope == "Investigation"
    assert agent.command == ("codex", "--no-daemon")
    assert directory_agent(tmp_path, name="other").name == "other-coder"


def test_missing_header_explains_required_name_and_commands(tmp_path: Path) -> None:
    with pytest.raises(BusError, match="Add this at the top of AGENTS.md") as error:
        directory_agent(tmp_path)
    assert "tmuxbus agent -n NAME" in str(error.value)
    assert "command: claude" in str(error.value)


def test_header_without_closing_delimiter_is_an_actionable_error(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("---\nname: example\n")
    with pytest.raises(BusError, match="Close the AGENTS.md header"):
        read_header(tmp_path)


def test_current_agent_requires_tmux_and_does_not_start_a_workspace(
    bus: Bus, monkeypatch: pytest.MonkeyPatch, fake_tmux: FakeTmux
) -> None:
    monkeypatch.delenv("TMUX_PANE", raising=False)
    with pytest.raises(BusError, match="tmuxbus workspace open"):
        run_current_agent(bus)
    assert not fake_tmux.created


def test_current_agent_uses_current_session_and_preserves_child_exit_status(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "child.json"
    code = (
        "import os,json,pathlib,sys; pathlib.Path(sys.argv[1]).write_text(json.dumps("
        "{key:os.environ[key] for key in ('TMUXBUS_WORKSPACE','TMUXBUS_AGENT')})); sys.exit(7)"
    )
    command = shlex.join([sys.executable, "-c", code, str(output)])
    (tmp_path / "AGENTS.md").write_text(
        f"---\nname: project\nrole: maintainer\ncommand: {command}\n---\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux("local")
    assert run_current_agent(bus) == 7
    assert json.loads(output.read_text()) == {
        "TMUXBUS_WORKSPACE": "local",
        "TMUXBUS_AGENT": "project-maintainer",
    }
    assert not bus.tmux.registered
    assert ("rename-window", "-t", "%9", "project-maintainer") in bus.tmux.calls


def test_current_agent_dry_run_suffixes_duplicates_only_in_current_session(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux(
        "personal",
        [Pane("%1", "personal", "project-coder"), Pane("%2", "other", "project-coder-2")],
    )
    result = dry_run_agent(
        bus,
        name="project",
    )
    assert result["workspace"] == "personal"
    assert result["agent"] == "project-coder-2"
    assert not bus.tmux.registered
    assert not any(call[0] == "rename-window" for call in bus.tmux.calls)


def test_current_agent_refuses_an_already_registered_pane(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux()
    bus.tmux.registered = "existing"
    with pytest.raises(BusError, match="already registered"):
        run_current_agent(bus, name="new")
    assert bus.tmux.registered == "existing"


def test_configured_profile_can_run_in_current_pane_without_a_header(
    bus: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux("my-project")
    result = dry_run_agent(
        bus,
        profile="worker",
    )
    assert result["agent"] == "worker"
    assert result["workspace"] == "my-project"
    assert result["command"] == ["claude"]
    with pytest.raises(BusError, match="on its own"):
        dry_run_agent(
            bus,
            profile="worker",
            role="other",
        )


def test_directory_launch_shares_the_workspace_address_and_numbers_extra_panes(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    nested = root / "src"
    nested.mkdir(parents=True)
    (root / "AGENTS.md").write_text("---\nname: project\nrole: maintainer\ncommand: claude\n---\n")
    (root / "PROMPT.md").write_text("Project instructions")
    member = Agent("project-maintainer", ("codex",), root, role="maintainer")
    bus.config.workspaces["local"] = Workspace("local", tmp_path, (member,))
    Profiles(bus.store).add("claude", "second", tmp_path)
    monkeypatch.chdir(nested)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux()

    plan = bus.start_agents("local", dry_run=True)
    first = dry_run_agent(bus, account="second")
    assert first["agent"] == plan[0]["name"] == "project-maintainer"
    assert first["account"] == "second"
    assert first["command"] == ["claude"]
    assert first["directory"] == str(nested)
    assert first["prompt"] == str(root / "PROMPT.md")

    bus.tmux.existing.append(Pane("%1", "local", member.name))
    assert bus.start_agents("local", dry_run=True)[0]["status"] == "already_running"
    assert dry_run_agent(bus)["agent"] == "project-maintainer-2"
    with pytest.raises(BusError, match="already running"):
        dry_run_agent(bus, profile=member.name)

    bus.config.workspaces["local"] = Workspace(
        "local", tmp_path, (member,), (Guest("project-maintainer-2"),)
    )
    assert dry_run_agent(bus)["agent"] == "project-maintainer-3"


@pytest.mark.parametrize("conflict", ["directory", "role", "per_task", "guest"])
def test_header_match_protects_unrelated_and_managed_profiles(
    tmp_path: Path, bus: Bus, conflict: str
) -> None:
    (tmp_path / "AGENTS.md").write_text("---\nname: project\nrole: maintainer\n---\n")
    member = Agent("project-maintainer", ("claude",), tmp_path, role="maintainer")
    if conflict == "directory":
        member = replace(member, directory=tmp_path.parent)
    elif conflict == "role":
        member = replace(member, role="reviewer")
    elif conflict == "per_task":
        member = replace(member, context_mode="per_task")
    bus.config.workspaces["local"] = Workspace("local", tmp_path, (member,))
    with pytest.raises(BusError, match="configured team name"):
        if conflict == "guest":
            resolve_agent(
                bus.config, "local", tmp_path, name="project", role="maintainer", guest=True
            )
        else:
            resolve_agent(bus.config, "local", tmp_path)


def test_explicit_name_cannot_impersonate_a_configured_team_name(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = bus.config.workspaces["local"]
    bus.config.workspaces["local"] = replace(
        profile, agents=(replace(profile.agents[0], name="project-coder"),)
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux()
    with pytest.raises(BusError, match="use --profile project-coder"):
        dry_run_agent(
            bus,
            name="project",
        )


def test_launch_resolution_uses_requested_directory_without_creating_runtime_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    nested = project / "backend"
    nested.mkdir(parents=True)
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    (unrelated / "AGENTS.md").write_text("---\nname: unrelated\ncommand: wrong-client\n---\n")
    monkeypatch.chdir(unrelated)
    general = Agent("general", ("claude",), project)
    backend = Agent("backend-worker", ("codex",), nested, account="work")
    config = Config(
        project / "tmuxbus.toml",
        project / "state",
        None,
        {"project": Workspace("project", project, (general, backend))},
    )

    selection = resolve_agent(config, "project", nested, account="default")

    assert selection.agent.name == "backend-worker"
    assert selection.agent.command == ("codex",)
    assert selection.agent.account == "default"
    assert selection.is_configured
    assert not config.state_dir.exists()
