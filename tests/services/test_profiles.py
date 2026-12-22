import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from commands.parser import parser
from config import load_config
from exceptions import BusError
from services.agent_defaults import directory_agent
from services.agents import run_current_agent
from services.bus import Bus
from services.profiles import Profiles
from tests.harness.agents import dry_run_agent
from tests.harness.tmux import CurrentTmux, FakeTmux


@pytest.fixture
def profiles(bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Profiles:
    monkeypatch.setenv("TMUXBUS_PROFILES_DIR", str(tmp_path / "accounts"))
    return Profiles(bus.store)


def test_short_account_option_leaves_agent_command_arguments_intact() -> None:
    args = parser().parse_args(["agent", "-a", "work", "claude", "--model", "sonnet"])
    assert args.account == "work"
    assert args.command == ["claude", "--model", "sonnet"]


def test_agy_uses_native_account_and_preserves_command_arguments(profiles: Profiles) -> None:
    launch = profiles.prepare(("/opt/bin/agy", "--model", "example-model"), "default")
    assert launch.command == ("/opt/bin/agy", "--model", "example-model")
    assert launch.account == "default"
    assert launch.path is None
    assert profiles.list("agy") == [
        {"client": "agy", "name": "default", "path": None, "managed": False}
    ]
    assert parser().parse_args(["profile", "list", "agy"]).client == "agy"


def test_agy_rejects_named_accounts_without_creating_or_registering_files(
    profiles: Profiles, tmp_path: Path
) -> None:
    with pytest.raises(BusError, match="native account"):
        profiles.create("agy", "work")
    with pytest.raises(BusError, match="native account"):
        profiles.add("agy", "work", tmp_path)
    with pytest.raises(BusError, match="native account"):
        profiles.prepare(("agy",), "work")
    assert not profiles.root.exists()
    with profiles.store.connection() as db:
        assert (
            db.execute("SELECT count(*) FROM client_profiles WHERE client='agy'").fetchone()[0] == 0
        )


def test_agy_login_uses_native_auth_command(
    profiles: Profiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def run(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("services.profiles.subprocess.run", run)
    assert profiles.login("agy", "default") == 0
    assert calls[0][0] == ("agy", "acp", "--login")


@pytest.mark.parametrize(
    "client,expected_flags",
    [
        ("claude", ()),
        ("codex", ()),
        ("opencode", ("--prompt",)),
        ("agy", ("--prompt-interactive",)),
    ],
    ids=["claude", "codex", "opencode", "agy"],
)
def test_guest_prompt_uses_client_interactive_arguments(
    bus: Bus,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client: str,
    expected_flags: tuple[str, ...],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    prompt = tmp_path / "role instructions.md"
    prompt.write_text("Review the project.")
    calls = []

    def run(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("services.agents.subprocess.run", run)
    assert run_current_agent(bus, name="review", command=[client], prompt=prompt, guest=True) == 0
    instruction = f"You are review-researcher. Read {prompt} and follow it."
    assert tuple(calls[0][0][-len(expected_flags) - 1 :]) == (*expected_flags, instruction)
    assert calls[0][1]["env"]["TMUXBUS_GUEST"] == "1"
    assert bus.store.guests("local") == []


def test_account_precedence_is_flag_then_header_then_system_default(tmp_path: Path) -> None:
    assert directory_agent(tmp_path, name="example").account is None
    (tmp_path / "AGENTS.md").write_text(
        "---\nname: example\nrole: maintainer\naccount: work\n---\n"
    )
    assert directory_agent(tmp_path).account == "work"
    assert directory_agent(tmp_path, account="second").account == "second"
    assert directory_agent(tmp_path, account="default").account == "default"


@pytest.mark.parametrize(
    "client", ["claude", "codex", "opencode"], ids=["claude", "codex", "opencode"]
)
def test_create_profile_seeds_mcp_without_copying_credentials(
    profiles: Profiles, client: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUXBUS_API_TOKEN", "never-save-this-token")
    result = profiles.create(client, "work")
    profile_path = result["path"]
    assert profile_path is not None
    path = Path(profile_path)
    assert path == profiles.root / client / "work"
    assert path.stat().st_mode & 0o777 == 0o700
    assert result["managed"] is True
    target = {
        "claude": path / ".claude.json",
        "codex": path / "config.toml",
        "opencode": path / "config/opencode/opencode.json",
    }[client]
    assert "never-save-this-token" not in target.read_text()
    assert target.stat().st_mode & 0o777 == 0o600
    if client == "codex":
        entry = tomllib.loads(target.read_text())["mcp_servers"]["tmuxbus"]
        assert entry["bearer_token_env_var"] == "TMUXBUS_API_TOKEN"
    else:
        data = json.loads(target.read_text())
        entry = (
            data["mcpServers"]["tmuxbus"]
            if client == "claude"
            else data["mcp"]["servers"]["tmuxbus"]
        )
        assert "TMUXBUS_API_TOKEN" in entry["headers"]["Authorization"]
    assert entry["url"] == "http://127.0.0.1:8767/mcp"
    with pytest.raises(BusError, match="already exists"):
        profiles.create(client, "work")


def test_create_profile_at_custom_path_and_point_between_create_and_add(
    profiles: Profiles, tmp_path: Path
) -> None:
    missing = tmp_path / "custom accounts" / "opencode2"
    with pytest.raises(BusError, match="profile create opencode work --path '.*opencode2'"):
        profiles.add("opencode", "work", missing)
    assert not missing.exists()
    assert parser().parse_args(["profile", "create", "opencode", "work"]).path is None
    args = parser().parse_args(["profile", "create", "opencode", "work", "--path", str(missing)])
    result = profiles.create(args.client, args.name, args.path)
    assert result["path"] == str(missing)
    assert result["managed"] is True
    assert missing.stat().st_mode & 0o777 == 0o700
    assert (missing / "config/opencode/opencode.json").is_file()
    assert not profiles.root.exists()
    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(BusError, match="profile add codex second --path"):
        profiles.create("codex", "second", existing)
    assert list(existing.iterdir()) == []


def test_existing_profiles_are_registered_without_modifying_client_files(
    profiles: Profiles, tmp_path: Path
) -> None:
    existing = tmp_path / "existing"
    existing.mkdir()
    credentials = existing / "auth.json"
    credentials.write_text("private data")
    assert profiles.add("codex", "second", existing)["managed"] is False
    assert profiles.add("codex", "second", existing)["path"] == str(existing)
    assert credentials.read_text() == "private data"
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(BusError, match="already points"):
        profiles.add("codex", "second", other)
    with pytest.raises(BusError, match="another profile name"):
        profiles.add("codex", "duplicate", existing)


def test_remove_unregisters_profile_but_keeps_its_files(profiles: Profiles, tmp_path: Path) -> None:
    created = profiles.create("claude", "work")
    profile_path = created["path"]
    assert profile_path is not None
    path = Path(profile_path)
    args = parser().parse_args(["profile", "remove", "claude", "work"])
    assert profiles.remove(args.client, args.name) == created
    assert [profile["name"] for profile in profiles.list("claude")] == ["default"]
    assert (path / ".claude.json").is_file()
    with pytest.raises(BusError, match="No claude account profile 'work'"):
        profiles.remove("claude", "work")
    with pytest.raises(BusError, match="profile add claude work --path"):
        profiles.create("claude", "work")
    assert profiles.add("claude", "work", path)["path"] == str(path)
    stale = tmp_path / "stale"
    stale.mkdir()
    profiles.add("codex", "second", stale)
    stale.rmdir()
    assert profiles.remove("codex", "second")["path"] == str(stale)
    with pytest.raises(BusError, match="system configuration"):
        profiles.remove("claude", "default")


@pytest.mark.parametrize(
    "client,selector",
    [("claude", "CLAUDE_CONFIG_DIR"), ("codex", "CODEX_HOME")],
    ids=["claude", "codex"],
)
def test_system_default_ignores_inherited_account_directory(
    profiles: Profiles, monkeypatch: pytest.MonkeyPatch, client: str, selector: str
) -> None:
    monkeypatch.setenv(selector, "/another-account")
    launch = profiles.prepare((client,))
    assert launch.account == "default"
    assert launch.path is None
    assert selector not in launch.env
    assert os.environ[selector] == "/another-account"


@pytest.mark.parametrize(
    "client,selector",
    [("claude", "CLAUDE_CONFIG_DIR"), ("codex", "CODEX_HOME")],
    ids=["claude", "codex"],
)
def test_account_selection_only_changes_child_environment(
    profiles: Profiles, monkeypatch: pytest.MonkeyPatch, client: str, selector: str
) -> None:
    profile = profiles.create(client, "work")
    monkeypatch.setenv(selector, "/original-account")
    launch = profiles.prepare((client,), "work")
    assert launch.env[selector] == profile["path"]
    assert os.environ[selector] == "/original-account"
    assert launch.account == "work"


def test_named_accounts_do_not_inherit_another_accounts_auth_token(
    profiles: Profiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles.create("claude", "work")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "other-account")
    assert "ANTHROPIC_AUTH_TOKEN" not in profiles.prepare(("claude",), "work").env
    assert profiles.prepare(("claude",)).env["ANTHROPIC_AUTH_TOKEN"] == "other-account"


def test_opencode_isolates_runtime_storage_and_restores_default_for_nested_launch(
    profiles: Profiles, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    profiles.create("opencode", "work")
    keys = [f"XDG_{kind}_HOME" for kind in ("CONFIG", "DATA", "STATE", "CACHE")]
    baseline = {key: str(tmp_path / key) for key in keys}
    for key, value in baseline.items():
        monkeypatch.setenv(key, value)
    selected = profiles.prepare(("opencode",), "work")
    assert "--standalone" in selected.command
    for key, value in baseline.items():
        assert selected.env[key] != value
    with monkeypatch.context() as nested:
        for key, value in selected.env.items():
            nested.setenv(key, value)
        default = profiles.prepare(("opencode",))
    assert {key: default.env[key] for key in keys} == baseline
    assert default.env["TMUXBUS_STATE_DIR"] == str(profiles.store.path.parent)
    assert default.env["TMUXBUS_PROFILES_DIR"] == str(profiles.root)
    assert "--standalone" not in default.command
    with pytest.raises(BusError, match="private server"):
        profiles.prepare(("opencode", "--server", "http://localhost:1234"), "work")


def test_missing_profile_and_unknown_client_fail_before_launch(profiles: Profiles) -> None:
    with pytest.raises(BusError, match="profile create claude missing"):
        profiles.prepare(("claude",), "missing")
    with pytest.raises(BusError, match="require a supported client"):
        profiles.prepare(("claude2",), "work")


def test_profiles_survive_registry_reopen_and_missing_directory_fails(profiles: Profiles) -> None:
    result = profiles.create("claude", "work")
    assert Profiles(profiles.store).get("claude", "work") == result
    profile_path = result["path"]
    assert profile_path is not None
    target = Path(profile_path)
    (target / ".claude.json").unlink()
    target.rmdir()
    with pytest.raises(BusError, match="directory is missing"):
        profiles.prepare(("claude",), "work")


def test_current_pane_account_override_and_dry_run_do_not_launch(
    profiles: Profiles, bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles.create("claude", "work")
    profiles.create("claude", "second")
    (tmp_path / "AGENTS.md").write_text("---\nname: example\naccount: work\n---\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux()
    assert (
        dry_run_agent(
            bus,
        )["account"]
        == "work"
    )
    assert (
        dry_run_agent(
            bus,
            account="second",
        )["account"]
        == "second"
    )
    assert (
        dry_run_agent(
            bus,
            account="default",
        )["account"]
        == "default"
    )
    assert not bus.tmux.registered


def test_guest_outside_tmux_gets_mailbox_and_child_identity(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_tmux: FakeTmux
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    output = tmp_path / "guest.json"
    command = [
        sys.executable,
        "-c",
        "import json,os,pathlib,sys; pathlib.Path(sys.argv[1]).write_text(json.dumps("
        "{key:os.environ[key] for key in ('TMUXBUS_WORKSPACE','TMUXBUS_AGENT','TMUXBUS_GUEST')}))",
        str(output),
    ]
    assert run_current_agent(bus, name="investigation", command=command, guest=True) == 0
    assert json.loads(output.read_text()) == {
        "TMUXBUS_WORKSPACE": "local",
        "TMUXBUS_AGENT": "investigation-researcher",
        "TMUXBUS_GUEST": "1",
    }
    assert bus.store.guests("local") == []
    assert not fake_tmux.created


def test_guest_in_current_pane_is_marked_as_guest_and_never_claims_team_profile(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux("my-project")
    result = dry_run_agent(
        bus,
        guest=True,
    )
    assert result["guest"] is True
    assert result["agent"].startswith("guest-")
    with pytest.raises(BusError, match="cannot claim"):
        dry_run_agent(
            bus,
            guest=True,
            profile="worker",
        )


def test_login_runs_native_flow_in_selected_account_environment(
    profiles: Profiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = profiles.create("codex", "work")
    calls = []

    def run(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("services.profiles.subprocess.run", run)
    assert profiles.login("codex", "work") == 0
    assert calls[0][0] == ("codex", "login")
    assert calls[0][1]["env"]["CODEX_HOME"] == profile["path"]


def test_workspace_agent_can_supply_command_role_and_account_without_header(
    profiles: Profiles, bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles.create("claude", "work")
    directory = tmp_path / "backend"
    directory.mkdir()
    (directory / "AGENTS.md").write_text("# Repository guidance without a role header\n")
    manifest = tmp_path / "tmuxbus.toml"
    manifest.write_text("""
[workspace]
name = "my-project"
directory = "."
[[workspace.agents]]
name = "backend"
role = "worker"
directory = "backend"
command = ["claude", "--model", "sonnet"]
account = "work"
""")
    config = load_config(manifest, bus.config.state_dir)
    assert config.workspace("my-project").agents[0].role == "worker"
    bus.register_workspace(manifest)
    bus.tmux = CurrentTmux("my-project")
    monkeypatch.setenv("TMUX_PANE", "%9")
    monkeypatch.chdir(directory)
    automatic = dry_run_agent(
        bus,
    )
    assert automatic["agent"] == "backend-worker"
    assert automatic["role"] == "worker"
    assert automatic["account"] == "work"
    assert automatic["command"] == ["claude", "--model", "sonnet"]
    explicit = dry_run_agent(
        bus,
        profile="backend-worker",
        account="default",
    )
    assert explicit["account"] == "default"


def test_matching_header_uses_workspace_account_only_for_the_same_client(
    profiles: Profiles, bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles.add("claude", "work", tmp_path)
    (tmp_path / "AGENTS.md").write_text(
        "---\nname: project\nrole: maintainer\ncommand: claude\naccount: default\n---\n"
    )
    manifest = tmp_path / "tmuxbus.toml"
    manifest.write_text("""
[workspace]
name = "local"
[[workspace.agents]]
name = "project"
role = "maintainer"
command = ["claude"]
account = "work"
""")
    bus.register_workspace(manifest)
    bus.tmux = CurrentTmux()
    monkeypatch.setenv("TMUX_PANE", "%9")
    monkeypatch.chdir(tmp_path)
    assert bus.start_agents("local", dry_run=True)[0]["account"] == "work"
    assert dry_run_agent(bus)["account"] == "work"
    assert dry_run_agent(bus, account="default")["account"] == "default"
    assert dry_run_agent(bus, command=["codex"])["account"] == "default"


def test_prompt_file_is_discovered_but_can_be_disabled(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "AGENTS.md").write_text("---\nname: example\n---\n")
    prompt = tmp_path / "PROMPT.md"
    prompt.write_text("Read the role instructions.")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMUX_PANE", "%9")
    bus.tmux = CurrentTmux()
    assert dry_run_agent(
        bus,
    )["prompt"] == str(prompt)
    assert (
        dry_run_agent(
            bus,
            no_prompt=True,
        )["prompt"]
        is None
    )
