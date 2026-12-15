import subprocess
from pathlib import Path
from typing import Any

import pytest

from adapters.tmux import Pane, Tmux
from exceptions import BusError
from models.agents import Agent


class _Runner:
    def __init__(
        self, screen: str = "working", status: str = "local\tworker\t0\t0", error: str | None = None
    ) -> None:
        self.calls: list[list[str]] = []
        self.screen = screen
        self.status = status
        self.error = error

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if self.error:
            return subprocess.CompletedProcess(args, 1, "", self.error)
        if "capture-pane" in args:
            output = self.screen
        elif "display-message" in args:
            output = self.status
        elif "new-window" in args:
            output = "%1"
        else:
            output = ""
        return subprocess.CompletedProcess(args, 0, output, "")


@pytest.mark.parametrize(
    "screen",
    [
        "❯ 1. Yes\n  2. No",
        "› 1. Allow this command",
        "│ › Yes, and don't ask again",
        "  No, and tell Codex what to do differently",
        "Do you want to proceed?",
        "Would you like to run the following command?",
        "Allow this tool to execute? [y/N]",
        "Permission required",
        "Proceed? [y/N]",
    ],
    ids=[
        "numbered-selection",
        "command-approval",
        "remember-approval",
        "deny-approval",
        "proceed",
        "run-command",
        "allow-tool",
        "permission",
        "yes-no",
    ],
)
def test_dialog_never_receives_automatic_notices(tmp_path: Path, screen: str) -> None:
    runner = _Runner(screen=screen)
    tmux = Tmux(tmp_path, runner=runner)
    assert tmux.notice(Pane("%1", "local", "worker"), "notice")[0] is False
    assert not any("send-keys" in call for call in runner.calls)


def test_startup_menu_only_defers_automatic_input(tmp_path: Path) -> None:
    runner = _Runner(screen="› 1. Blue", status="local\tworker\t0\t0\t0")
    tmux = Tmux(tmp_path, runner=runner)
    pane = Pane("%1", "local", "worker")
    assert tmux.check_input(pane, allow_starting=True)[0]
    assert not tmux.notice(pane, "startup", allow_starting=True)[0]
    assert not any("send-keys" in call for call in runner.calls)


@pytest.mark.parametrize(
    "status",
    [
        "local\tworker\t1\t0",
        "local\tworker\t0\t1",
        "other\tworker\t0\t0",
        "local\tsomeone-else\t0\t0",
        "local\tworker\t0\t0\t0",
    ],
    ids=["copy-mode", "dead", "wrong-workspace", "wrong-agent", "starting"],
)
def test_changed_dead_and_copy_mode_panes_never_receive_keys(tmp_path: Path, status: str) -> None:
    runner = _Runner(status=status)
    tmux = Tmux(tmp_path, runner=runner)
    assert tmux.notice(Pane("%1", "local", "worker"), "notice")[0] is False
    assert not any("send-keys" in call for call in runner.calls)


def test_notification_is_literal_and_enter_is_separate(tmp_path: Path) -> None:
    runner = _Runner()
    tmux = Tmux(tmp_path, socket="/tmp/private.sock", runner=runner)
    assert tmux.notice(Pane("%1", "local", "worker"), "# inbox")[0] is True
    sends = [call for call in runner.calls if "send-keys" in call]
    assert sends == [
        ["tmux", "-S", "/tmp/private.sock", "send-keys", "-t", "%1", "-l", "--", "# inbox"],
        ["tmux", "-S", "/tmp/private.sock", "send-keys", "-t", "%1", "Enter"],
    ]


def test_submit_waits_past_client_paste_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class PasteGuardRunner(_Runner):
        def __init__(self) -> None:
            super().__init__()
            self.elapsed = 0
            self.pasted_at: float | None = None
            self.submitted = False

        def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if "send-keys" in args:
                if "-l" in args:
                    self.pasted_at = self.elapsed
                elif args[-1] == "Enter":
                    assert self.pasted_at is not None
                    self.submitted = self.elapsed - self.pasted_at > 0.12
            return super().__call__(args, **kwargs)

    runner = PasteGuardRunner()
    monkeypatch.setattr(
        "adapters.tmux.time.sleep",
        lambda seconds: setattr(runner, "elapsed", runner.elapsed + seconds),
    )
    tmux = Tmux(tmp_path, runner=runner)
    assert tmux.notice(Pane("%1", "local", "worker"), "# startup prompt")[0]
    assert runner.submitted


def test_dialog_appearing_after_paste_does_not_receive_enter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = _Runner()
    monkeypatch.setattr(
        "adapters.tmux.time.sleep", lambda _: setattr(runner, "screen", "❯ 1. Yes\n  2. No")
    )
    tmux = Tmux(tmp_path, runner=runner)
    assert not tmux.notice(Pane("%1", "local", "worker"), "# startup prompt")[0]
    sends = [call for call in runner.calls if "send-keys" in call]
    assert len(sends) == 1
    assert "-l" in sends[0]


def test_permission_denial_is_not_reported_as_no_running_agents(tmp_path: Path) -> None:
    tmux = Tmux(tmp_path, runner=_Runner(error="Operation not permitted"))
    with pytest.raises(BusError, match="Operation not permitted"):
        tmux.panes()


def test_screen_byte_limit_handles_unicode(tmp_path: Path) -> None:
    tmux = Tmux(tmp_path, runner=_Runner(screen="🙂" * 40000))
    text = tmux.capture(Pane("%1", "local", "worker"), 1)
    assert len(text.encode("utf-8")) == 65536
    assert text == "🙂" * 16384


def test_missing_server_has_empty_roster(tmp_path: Path) -> None:
    tmux = Tmux(tmp_path, runner=_Runner(error="no server running on /tmp/socket"))
    assert tmux.panes() == []


def test_start_targets_named_session_and_registers_before_releasing_gate(tmp_path: Path) -> None:
    runner = _Runner()
    tmux = Tmux(tmp_path, runner=runner)
    tmux.spawn("my-project", Agent("worker", ("claude",), tmp_path), ["tmuxbus"], "gate")
    assert runner.calls[0][runner.calls[0].index("-t") + 1] == "=my-project:"
    assert runner.calls[0][-1].endswith('; exec "$SHELL" -l')
    assert runner.calls[-1] == ["tmux", "wait-for", "-S", "gate"]
    assert all("set-option" in call for call in runner.calls[1:-1])
