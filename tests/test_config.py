from pathlib import Path

import pytest

from config import load_config
from exceptions import BusError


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


@pytest.mark.parametrize(
    "text",
    [
        "typo = true",
        "[workspaces.team]\ncommands = []",
        '[workspaces.team]\nagents = "wrong"',
        '[workspaces.team]\n[[workspaces.team.agents]]\nname="worker"\ncommand="claude"',
        '[workspaces.team]\n[[workspaces.team.agents]]\nname=["worker"]\ncommand=["claude"]',
    ],
    ids=[
        "unknown-section",
        "unknown-field",
        "agents-not-list",
        "command-not-list",
        "invalid-agent-name",
    ],
)
def test_bad_config_fails_explicitly(tmp_path: Path, text: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(BusError):
        load_config(path)
