import argparse
import json
import sqlite3
from pathlib import Path

import pytest

from cli import main
from commands.parser import parser
from services.bus import Bus


@pytest.mark.parametrize(
    "command",
    [
        ["workspace", "start", "--dry-run"],
        ["task", "list"],
        ["profile", "list"],
        ["mcp", "setup", "--dry-run"],
        ["serve"],
    ],
)
@pytest.mark.parametrize("position", ["before", "group", "after"])
def test_shared_options_work_before_between_and_after_commands(
    command: list[str], position: str, tmp_path: Path
) -> None:
    flags = [
        "--config",
        str(tmp_path / "project config.toml"),
        "--state-dir",
        str(tmp_path / "state"),
        "--socket",
        str(tmp_path / "tmux socket"),
    ]
    index = 0 if position == "before" else 1 if position == "group" else len(command)
    args = parser().parse_args([*command[:index], *flags, *command[index:]])
    assert args.config == tmp_path / "project config.toml"
    assert args.state_dir == tmp_path / "state"
    assert args.socket == str(tmp_path / "tmux socket")


def test_shared_option_precedence_uses_the_last_explicit_value() -> None:
    args = parser().parse_args(
        [
            "--config",
            "first.toml",
            "workspace",
            "--config",
            "second.toml",
            "start",
            "--config",
            "third.toml",
            "--dry-run",
        ]
    )
    assert args.config == Path("third.toml")


@pytest.mark.parametrize(
    "command,workspace,fields",
    [
        (
            ["workspace", "start", "-w", "example", "worker", "--dry-run"],
            "example",
            {"agents": ["worker"]},
        ),
        (["task", "list", "-w", "example"], "example", {}),
        (
            ["message", "ack", "-w", "example", "worker", "1", "2"],
            "example",
            {"agent": "worker", "ids": [1, 2]},
        ),
        (
            ["message", "send", "-w", "example", "owner", "worker", "hello"],
            "example",
            {"sender": "owner", "text": "hello"},
        ),
        (["guest", "register", "-w", "example", "visitor"], "example", {"name": "visitor"}),
        (["task", "-w", "example", "show", "TASK-1"], "example", {"name": "TASK-1"}),
        (["message", "-w", "example", "inbox", "worker"], "example", {"agent": "worker"}),
    ],
)
def test_workspace_flags_do_not_consume_agent_names_or_message_ids(
    command: list[str], workspace: str, fields: dict[str, object]
) -> None:
    args = parser().parse_args(command)
    assert args.workspace == workspace
    assert all(getattr(args, key) == value for key, value in fields.items())


@pytest.mark.parametrize("separator", [False, True])
def test_agent_passthrough_retains_client_options_that_overlap_bus_options(separator: bool) -> None:
    native = [
        "claude",
        "--model",
        "opus",
        "--config",
        "native.toml",
        "--state-dir",
        "native-state",
        "--workspace",
        "native-project",
        "--help",
    ]
    command = [
        "agent",
        "--config",
        "bus.toml",
        "--dry-run",
        *(["--"] if separator else []),
        *native,
    ]
    args = parser().parse_args(command)
    assert args.config == Path("bus.toml") and args.state_dir is None and args.workspace is None
    assert args.command == (["--"] if separator else []) + native


@pytest.mark.parametrize(
    "command",
    [
        ["task", "list", "--status", "invalid"],
        ["task", "list", "--stage", "invalid"],
        ["task", "list", "--limit", "0"],
        ["message", "inbox", "worker", "-w", "local", "--after-id", "-1"],
        ["message", "send", "owner", "worker", "hello"],
        ["guest", "register", "visitor"],
        ["pane", "screen", "worker", "-w", "local", "--lines", "501"],
        ["serve", "--port", "0"],
    ],
)
def test_invalid_usage_fails_before_creating_state(command: list[str], tmp_path: Path) -> None:
    state = tmp_path / "must-not-exist"
    with pytest.raises(SystemExit) as error:
        main(["--state-dir", str(state), *command])
    assert error.value.code == 2
    assert not state.exists()


def test_task_filters_and_json_output(
    bus: Bus, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("services.bus.Bus", lambda config: bus)
    bus.create_task("local", "TASK-1", "owner")
    bus.create_task("local", "TASK-2", "owner")
    bus.update_task("local", "TASK-1", "owner", assignee="worker")
    assert main(["task", "list", "-w", "local", "--assignee", "worker", "--limit", "1"]) == 0
    assert [task["name"] for task in json.loads(capsys.readouterr().out)] == ["TASK-1"]
    assert main(["task", "show", "TASK-1", "-w", "local"]) == 0
    assert json.loads(capsys.readouterr().out)["assignee"] == "worker"


def test_grouped_guest_and_message_commands_preserve_durable_inbox_behavior(
    bus: Bus, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("services.bus.Bus", lambda config: bus)
    bus.register_guest("local", "owner")
    assert main(["guest", "register", "visitor", "-w", "local"]) == 0
    capsys.readouterr()
    send = [
        "message",
        "send",
        "owner",
        "visitor",
        "hello",
        "-w",
        "local",
        "--idempotency-key",
        "same",
    ]
    ids = []
    for _ in range(2):
        assert main(send) == 0
        ids.append(json.loads(capsys.readouterr().out)["id"])
    assert ids[0] == ids[1]
    assert main(["message", "inbox", "visitor", "-w", "local"]) == 0
    messages = json.loads(capsys.readouterr().out)
    assert len(messages) == 1 and messages[0]["body"] == "hello"
    assert main(["message", "ack", "visitor", str(ids[0]), "-w", "local"]) == 0
    assert json.loads(capsys.readouterr().out)["acknowledged"] == 1
    assert main(["message", "inbox", "visitor", "-w", "local"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_init_returns_json_and_profile_listing_does_not_initialize_unrelated_features(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "example.toml"
    assert main(["init", "--config", str(config)]) == 0
    assert json.loads(capsys.readouterr().out) == {"path": str(config), "created": True}
    state = tmp_path / "state"
    assert main(["profile", "list", "--state-dir", str(state), "--config", str(config)]) == 0
    assert all(profile["name"] == "default" for profile in json.loads(capsys.readouterr().out))
    with sqlite3.connect(state / "bus.sqlite3") as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "tasks" not in tables and "memory_items" not in tables


def test_profile_remove_prints_the_unregistered_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    account = tmp_path / "codex account"
    account.mkdir()
    options = ["--state-dir", str(tmp_path / "state"), "--config", str(tmp_path / "none.toml")]
    assert main(["profile", "add", "codex", "second", "--path", str(account), *options]) == 0
    capsys.readouterr()
    assert main(["profile", "remove", "codex", "second", *options]) == 0
    removed = json.loads(capsys.readouterr().out)
    assert removed == {"client": "codex", "name": "second", "path": str(account), "managed": False}
    assert account.is_dir()
    assert main(["profile", "remove", "codex", "second", *options]) == 1
    assert "No codex account profile" in capsys.readouterr().err


def test_public_help_lists_commands_and_hides_the_internal_launcher() -> None:
    help_ = parser().format_help()
    assert "commands:" in help_ and "workspace" in help_ and "message" in help_
    assert "run-agent" not in help_ and "{init," not in help_
    assert "==SUPPRESS==" not in help_
    caller = argparse.Namespace()
    assert parser().parse_args(["workspace", "list"], caller) is caller


@pytest.mark.parametrize(
    "command",
    [
        ["open"],
        ["start"],
        ["workspaces"],
        ["tasks"],
        ["profiles", "list"],
        ["guest", "local", "visitor"],
        ["task", "TASK-1"],
        ["agent", "--team-agent", "worker"],
        ["agent", "--prompt", "file.md"],
        ["workspace", "open", "--cwd", "/tmp"],
        ["message", "inbox", "worker", "-w", "local", "--after", "1"],
        ["message", "send", "owner", "worker", "hello", "-w", "local", "--key", "retry-1"],
    ],
)
def test_removed_compatibility_commands_and_flags_are_not_accepted(command: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        parser().parse_args(command)
    assert error.value.code == 2


@pytest.mark.parametrize(
    ("command", "usage"),
    [
        ([], "usage: tmuxbus [-h]"),
        (["workspace"], "usage: tmuxbus workspace [-h]"),
        (["message", "--config", "config.toml"], "usage: tmuxbus message [-h]"),
        (["profile"], "usage: tmuxbus profile [-h]"),
        (["mcp"], "usage: tmuxbus mcp [-h]"),
    ],
)
def test_commands_without_a_subcommand_print_help(
    command: list[str], usage: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / "must-not-exist"
    with pytest.raises(SystemExit) as error:
        main(["--state-dir", str(state), *command])
    assert error.value.code == 0
    output = capsys.readouterr()
    assert output.out.startswith(usage) and "commands:" in output.out
    assert not output.err
    assert not state.exists()


def test_message_text_and_task_names_are_not_parsed_as_options_or_subcommands() -> None:
    args = parser().parse_args(
        ["message", "send", "owner", "worker", "-w", "local", "--", "--workspace=other"]
    )
    assert args.workspace == "local" and args.text == "--workspace=other"
    args = parser().parse_args(["task", "show", "list"])
    assert args.name == "list" and args.action == "task"


def test_init_does_not_overwrite_existing_config(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    assert main(["--config", str(path), "init"]) == 0
    previous = path.read_text()
    assert main(["--config", str(path), "init"]) == 1
    assert path.read_text() == previous


def test_nonloopback_server_requires_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TMUXBUS_API_TOKEN", raising=False)
    assert main(["--state-dir", str(tmp_path), "serve", "--host", "0.0.0.0"]) == 1
    assert "TMUXBUS_API_TOKEN" in capsys.readouterr().err
