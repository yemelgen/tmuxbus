import asyncio
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, get_args

import pytest
from fastmcp import Client

from adapters.tmux import Pane, TerminalKey, Tmux
from cli import main
from exceptions import BusError
from server import create_server
from services.bus import Bus


class _InputRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.panes = [Pane("%1", "local", "worker")]
        self.status = "local\tworker\t0\t0\t1\t0"
        self.screen = "What should I investigate?"
        self.delays: list[float] = []
        self.on_send: Callable[[list[str]], None] = lambda args: None
        self.fail_key: str | None = None

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        output = ""
        if "list-panes" in args:
            output = "\n".join(
                "\t".join([pane.id, pane.workspace, pane.name, "", "", "", "0", "default"])
                for pane in self.panes
            )
        elif "display-message" in args:
            output = self.status
        elif "capture-pane" in args:
            output = self.screen
        elif "send-keys" in args:
            if args[-1] == self.fail_key:
                return subprocess.CompletedProcess(args, 1, "", "pane no longer exists")
            self.on_send(args)
        return subprocess.CompletedProcess(args, 0, output, "")

    @property
    def sends(self) -> list[list[str]]:
        return [call for call in self.calls if "send-keys" in call]


@pytest.fixture
def terminal(bus: Bus, monkeypatch: pytest.MonkeyPatch) -> _InputRunner:
    runner = _InputRunner()
    bus.tmux = Tmux(bus.config.state_dir, socket="/tmp/test-only.sock", runner=runner)
    monkeypatch.setattr("adapters.tmux.time.sleep", runner.delays.append)
    return runner


def test_terminal_text_is_literal_and_submit_is_delayed(bus: Bus, terminal: _InputRunner) -> None:
    text = "-n $(echo example); Enter café"
    result = bus.send_keys("local", "worker", text, ["Enter"])
    assert result["status"] == "sent"
    assert result["text_sent"] and result["keys_sent"] == ["Enter"]
    assert terminal.sends == [
        ["tmux", "-S", "/tmp/test-only.sock", "send-keys", "-t", "%1", "-l", "--", text],
        ["tmux", "-S", "/tmp/test-only.sock", "send-keys", "-t", "%1", "--", "Enter"],
    ]
    assert terminal.delays == [0.5]
    assert bus.read_messages("local", "worker") == []


def test_text_only_does_not_submit_and_keys_only_preserve_order(
    bus: Bus, terminal: _InputRunner
) -> None:
    result = bus.send_keys("local", "worker", "Investigate caching")
    assert result["text_sent"] and result["keys_sent"] == []
    assert len(terminal.sends) == 1
    result = bus.send_keys("local", "worker", keys=["C-u", "Tab", "Enter"])
    assert result["status"] == "sent" and not result["text_sent"]
    assert result["keys_sent"] == ["C-u", "Tab", "Enter"]
    assert [call[-1] for call in terminal.sends[1:]] == ["C-u", "Tab", "Enter"]
    assert terminal.delays == [0.5, 0.5, 0.5]


@pytest.mark.parametrize(
    "screen",
    [
        "❯ 1. Yes\n  2. No",
        "│ › Yes, and don't ask again",
        "Do you want to proceed?",
        "Would you like to run the following command?",
        "Allow this tool to execute? [y/N]",
        "Permission required",
        "Proceed? [y/N]",
    ],
    ids=[
        "selection",
        "remember-approval",
        "proceed",
        "run-command",
        "allow-tool",
        "permission",
        "yes-no",
    ],
)
def test_detected_dialogs_receive_no_explicit_input(
    bus: Bus, terminal: _InputRunner, screen: str
) -> None:
    terminal.screen = screen
    result = bus.send_keys("local", "worker", "yes", ["Enter"])
    assert result["status"] == "blocked"
    assert not result["text_sent"] and result["keys_sent"] == []
    assert not terminal.sends


@pytest.mark.parametrize(
    "status",
    [
        "local\tworker\t1\t0\t1\t0",
        "local\tworker\t0\t1\t1\t0",
        "other\tworker\t0\t0\t1\t0",
        "local\tanother\t0\t0\t1\t0",
        "local\tworker\t0\t0\t0\t0",
        "local\tworker\t0\t0\t1\t1",
    ],
    ids=["copy-mode", "dead", "changed-workspace", "changed-agent", "starting", "queue-worker"],
)
def test_unavailable_pane_states_receive_no_explicit_input(
    bus: Bus, terminal: _InputRunner, status: str
) -> None:
    terminal.status = status
    assert bus.send_keys("local", "worker", "answer", ["Enter"])["status"] == "blocked"
    assert not terminal.sends


def test_dialog_after_text_stops_before_enter_and_reports_partial_delivery(
    bus: Bus, terminal: _InputRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "adapters.tmux.time.sleep", lambda _: setattr(terminal, "screen", "Permission required")
    )
    result = bus.send_keys("local", "worker", "answer", ["Enter"])
    assert result["status"] == "partial" and result["text_sent"]
    assert result["keys_sent"] == []
    assert len(terminal.sends) == 1 and "-l" in terminal.sends[0]


def test_each_key_rechecks_identity_and_reports_only_delivered_keys(
    bus: Bus, terminal: _InputRunner
) -> None:
    terminal.on_send = lambda _: setattr(terminal, "status", "local\treplacement\t0\t0\t1\t0")
    result = bus.send_keys("local", "worker", keys=["Tab", "Enter"])
    assert result["status"] == "partial" and result["keys_sent"] == ["Tab"]
    assert not result["text_sent"] and len(terminal.sends) == 1


def test_tmux_error_after_text_reports_partial_delivery(bus: Bus, terminal: _InputRunner) -> None:
    terminal.fail_key = "Enter"
    result = bus.send_keys("local", "worker", "answer", ["Enter"])
    assert result["status"] == "partial" and result["text_sent"]
    assert result["keys_sent"] == [] and "no longer exists" in result["detail"]


@pytest.mark.parametrize(
    "text,keys",
    [
        ("", []),
        ("x" * 4097, []),
        ("answer\n", []),
        ("answer\r", []),
        ("answer\t", []),
        ("\x1b[1m", []),
        ("\0", []),
        ("\x7f", []),
        ("\x9b", []),
        ("", ["-R"]),
        ("", ["C-m"]),
        ("", ["Enter"] * 17),
    ],
    ids=[
        "empty",
        "oversized",
        "newline",
        "return",
        "tab",
        "escape",
        "nul",
        "delete",
        "c1",
        "option",
        "alias",
        "too-many-keys",
    ],
)
def test_invalid_input_is_rejected_before_any_terminal_write(
    bus: Bus, terminal: _InputRunner, text: str, keys: Any
) -> None:
    with pytest.raises(BusError):
        bus.send_keys("local", "worker", text, keys)
    assert not terminal.sends


def test_explicit_input_does_not_fall_back_to_other_workspaces_or_guests(
    bus: Bus, terminal: _InputRunner
) -> None:
    terminal.panes = [Pane("%2", "my-project", "worker")]
    with pytest.raises(BusError, match="No running pane"):
        bus.send_keys("local", "worker", "answer")
    bus.register_guest("local", "reader")
    with pytest.raises(BusError, match="No running pane"):
        bus.send_keys("local", "reader", "answer")
    assert not terminal.sends


def test_ambiguous_agent_registration_is_rejected(bus: Bus, terminal: _InputRunner) -> None:
    terminal.panes.append(Pane("%2", "local", "worker"))
    with pytest.raises(BusError, match="Multiple panes"):
        bus.send_keys("local", "worker", "answer")
    assert not terminal.sends


def test_mcp_exposes_named_keys_and_returns_delivery_state(
    bus: Bus, terminal: _InputRunner
) -> None:
    async def scenario() -> None:
        async with Client(create_server(bus)) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            tool = tools["send_keys"]
            assert tool.annotations.destructiveHint is True
            assert tool.annotations.idempotentHint is False
            key_options = tool.inputSchema["properties"]["keys"]["anyOf"]
            key_schema = next(option for option in key_options if option["type"] == "array")
            assert set(key_schema["items"]["enum"]) == set(get_args(TerminalKey))
            result = await client.call_tool(
                "send_keys",
                {"workspace": "local", "agent": "worker", "text": "answer", "keys": ["Enter"]},
            )
            assert result.structured_content["status"] == "sent"
            terminal.screen = "Permission required"
            result = await client.call_tool(
                "send_keys", {"workspace": "local", "agent": "worker", "keys": ["Enter"]}
            )
            assert result.structured_content["status"] == "blocked"
            assert len(terminal.sends) == 2

    asyncio.run(scenario())


def test_cli_returns_delivery_json(
    bus: Bus,
    terminal: _InputRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("services.bus.Bus", lambda config: bus)
    assert (
        main(
            [
                "--config",
                str(tmp_path / "config.toml"),
                "pane",
                "send-keys",
                "worker",
                "--text",
                "answer",
                "--key",
                "Enter",
                "-w",
                "local",
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "sent" and result["keys_sent"] == ["Enter"]
