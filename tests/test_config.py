from pathlib import Path

import pytest

from config import load_config
from exceptions import BusError
from models.agents import Guest


def test_config_resolves_agent_paths_relative_to_workspace(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("""
[workspaces.team]
directory = "project"
[[workspaces.team.agents]]
name = "worker"
directory = "backend"
command = ["claude", "--flag"]
prompt = "PROMPT.md"
""")
    agent = load_config(path).workspace("team").agents[0]
    assert agent.directory == tmp_path / "project/backend"
    assert agent.prompt == tmp_path / "project/backend/PROMPT.md"


def test_roles_distinguish_agents_with_the_same_base_name(tmp_path: Path) -> None:
    path = tmp_path / "tmuxbus.toml"
    path.write_text("""
[workspace]
name = "team"
[[workspace.agents]]
name = "project"
role = "maintainer"
command = ["claude"]
[[workspace.agents]]
name = "project"
role = "researcher"
command = ["codex"]
[[workspace.agents]]
name = "project-qa"
role = "qa"
command = ["claude"]
[[workspace.agents]]
name = "worker"
command = ["claude"]
""")
    agents = load_config(path).workspace("team").agents
    assert [agent.name for agent in agents] == [
        "project-maintainer",
        "project-researcher",
        "project-qa",
        "worker",
    ]


@pytest.mark.parametrize(
    "extra",
    [
        '[[workspace.agents]]\nname="project-qa"\ncommand=["claude"]',
        '[[workspace.guests]]\nname="project-qa"',
    ],
)
def test_duplicate_addresses_are_rejected_after_adding_the_role(tmp_path: Path, extra: str) -> None:
    path = tmp_path / "tmuxbus.toml"
    path.write_text(
        '[workspace]\nname="team"\n[[workspace.agents]]\n'
        'name="project"\nrole="qa"\ncommand=["claude"]\n' + extra
    )
    with pytest.raises(BusError, match="Duplicate .*team/project-qa"):
        load_config(path)


def test_project_file_declares_configured_guests(tmp_path: Path) -> None:
    path = tmp_path / "tmuxbus.toml"
    path.write_text("""
[workspace]
name = "team"

[[workspace.guests]]
name = "research-queue"
scope = "Research queue"
""")
    profile = load_config(path).workspace("team")
    assert profile.guests == (Guest("research-queue", "Research queue"),)
    assert profile.agents == ()


@pytest.mark.parametrize(
    "text",
    [
        "typo = true",
        "[workspaces.team]\ncommands = []",
        '[workspaces.team]\nagents = "wrong"',
        '[workspaces.team]\n[[workspaces.team.agents]]\nname="worker"\ncommand="claude"',
        '[workspaces.team]\n[[workspaces.team.agents]]\nname=["worker"]\ncommand=["claude"]',
        '[workspaces.team]\nguests = "queue"',
        '[workspaces.team]\n[[workspaces.team.guests]]\nname="queue"\ncommand=["claude"]',
        '[workspaces.team]\n[[workspaces.team.guests]]\nname="queue"\nscope=1',
        '[workspaces.team]\n[[workspaces.team.guests]]\nname="queue"\nscope="Shared\\nqueue"',
        '[workspaces.team]\n[[workspaces.team.guests]]\nname="a queue"',
        '[workspaces.team]\n[[workspaces.team.agents]]\nname="queue"\ncommand=["claude"]\n'
        '[[workspaces.team.guests]]\nname="queue"',
        '[workspaces.team]\n[[workspaces.team.guests]]\nname="queue"\n'
        '[[workspaces.team.guests]]\nname="queue"',
    ],
    ids=[
        "unknown-section",
        "unknown-field",
        "agents-not-list",
        "command-not-list",
        "invalid-agent-name",
        "guests-not-list",
        "guest-command",
        "guest-scope-not-string",
        "guest-scope-control-character",
        "invalid-guest-name",
        "guest-shares-agent-name",
        "duplicate-guest",
    ],
)
def test_bad_config_fails_explicitly(tmp_path: Path, text: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(BusError):
        load_config(path)
