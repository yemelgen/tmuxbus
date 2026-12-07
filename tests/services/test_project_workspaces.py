from dataclasses import replace
from pathlib import Path

import pytest

from cli import main
from config import discover_workspace, load_config
from exceptions import BusError
from services.bus import Bus
from tests.harness.tmux import FakeTmux


def manifest(directory: Path, name: str = "project", agent: str = "worker") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "tmuxbus.toml"
    path.write_text(
        f'[workspace]\nname="{name}"\ndirectory="."\n'
        f'[[workspace.agents]]\nname="{agent}"\ncommand=["claude"]\n'
    )
    return path


def test_nearest_workspace_is_discovered_from_subdirectories(tmp_path: Path) -> None:
    parent = manifest(tmp_path / "outer", "outer")
    child = manifest(parent.parent / "inner", "inner")
    nested = child.parent / "backend/app"
    nested.mkdir(parents=True)
    assert discover_workspace(nested) == child
    assert discover_workspace(parent.parent) == parent
    assert discover_workspace(tmp_path) is None


def test_manifest_paths_are_relative_to_the_project(tmp_path: Path) -> None:
    path = manifest(tmp_path / "project")
    config = load_config(path, tmp_path / "state")
    assert config.default_workspace == "project"
    assert config.workspace("project").directory == path.parent
    assert config.workspace("project").agents[0].directory == path.parent


def test_open_without_name_discovers_project_and_registers_for_existing_server(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tmux: FakeTmux
) -> None:
    path = manifest(tmp_path / "project")
    nested = path.parent / "backend"
    nested.mkdir()
    global_config = tmp_path / "global.toml"
    global_config.write_text('[workspaces.local]\ndirectory="~"\n')
    daemon = Bus(replace(bus.config, path=global_config), bus.tmux)
    monkeypatch.setenv("TMUXBUS_CONFIG", str(global_config))
    monkeypatch.setenv("TMUXBUS_STATE_DIR", str(bus.config.state_dir))
    monkeypatch.chdir(nested)
    monkeypatch.setattr("services.bus.Bus", lambda config: Bus(config, bus.tmux))
    assert main(["workspace", "open", "--detach"]) == 0
    assert fake_tmux.created == [("project", path.parent)]
    assert daemon.list_agents("project")[0]["name"] == "worker"
    assert daemon.start_agents("project", dry_run=True)[0]["directory"] == str(path.parent)


def test_explicit_config_overrides_nearest_manifest(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tmux: FakeTmux
) -> None:
    local = manifest(tmp_path / "nearby", "nearby")
    selected = manifest(tmp_path / "selected", "selected")
    monkeypatch.chdir(local.parent)
    monkeypatch.setattr("services.bus.Bus", lambda config: Bus(config, bus.tmux))
    assert (
        main(
            [
                "--config",
                str(selected),
                "--state-dir",
                str(bus.config.state_dir),
                "workspace",
                "open",
                "--detach",
            ]
        )
        == 0
    )
    assert fake_tmux.created[0][0] == "selected"


def test_registered_manifest_is_reloaded_and_missing_file_does_not_fall_back(
    bus: Bus, tmp_path: Path
) -> None:
    path = manifest(tmp_path / "project")
    bus.register_workspace(path)
    assert bus.list_agents("project")[0]["name"] == "worker"
    manifest(path.parent, agent="new-worker")
    assert bus.list_agents("project")[0]["name"] == "new-worker"
    path.unlink()
    assert next(item for item in bus.list_workspaces() if item["name"] == "project")["error"]
    with pytest.raises(BusError, match="missing"):
        bus.start_agents("project")


def test_workspace_names_cannot_silently_point_to_another_project(bus: Bus, tmp_path: Path) -> None:
    first = manifest(tmp_path / "one")
    second = manifest(tmp_path / "two")
    bus.register_workspace(first)
    with pytest.raises(BusError, match="already registered"):
        bus.register_workspace(second)
    assert bus.store.profiles()["project"] == first


def test_remote_open_can_register_an_explicit_project_directory(bus: Bus, tmp_path: Path) -> None:
    path = manifest(tmp_path / "project")
    bus.open_workspace("project", str(path.parent))
    assert bus.store.profiles()["project"] == path
    with pytest.raises(BusError, match="does not match"):
        bus.open_workspace("different", str(path.parent))


@pytest.mark.parametrize(
    "flag",
    ["--continue", "--resume=old", "--session-id=old", "-c", "-r"],
    ids=["continue", "resume", "session-id", "short-continue", "short-resume"],
)
def test_per_task_agents_reject_conversation_reuse_flags(tmp_path: Path, flag: str) -> None:
    path = manifest(tmp_path / "project")
    path.write_text(
        path.read_text().replace('["claude"]', f'["claude", "{flag}"]')
        + 'context_mode="per_task"\n'
    )
    with pytest.raises(BusError, match="resume"):
        load_config(path)
