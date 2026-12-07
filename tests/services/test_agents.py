import json
import signal
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from adapters.tmux import Pane
from exceptions import BusError
from services.agents import run_agent
from services.bus import Bus


class _AgentTmux:
    def __init__(self) -> None:
        self.registered: list[Pane] = []
        self.cleared: list[Pane] = []

    def run(self, *args: Any) -> str:
        return "my-project"

    def capture(self, *args: Any) -> str:
        return "before"

    def metadata(self, pane: Pane, starting: bool = False) -> None:
        self.registered.append(pane)

    def clear(self, pane: Pane) -> None:
        self.cleared.append(pane)


def test_managed_agent_gets_workspace_environment_and_unregisters_on_exit(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "environment.json"
    command = (
        sys.executable,
        "-c",
        "import os,json,pathlib,sys; pathlib.Path(sys.argv[1]).write_text(json.dumps("
        "{key:os.environ[key] for key in ('TMUXBUS_WORKSPACE','TMUXBUS_AGENT')}))",
        str(output),
    )
    profile = bus.config.workspaces["my-project"]
    bus.config.workspaces["my-project"] = replace(
        profile, agents=(replace(profile.agents[0], command=command),)
    )
    fake = _AgentTmux()
    monkeypatch.setattr("services.agents.Tmux", lambda *_: fake)
    monkeypatch.setenv("TMUX_PANE", "%1")
    previous = signal.getsignal(signal.SIGINT)
    assert run_agent(bus.config, "my-project", "worker") == 0
    assert json.loads(output.read_text()) == {
        "TMUXBUS_WORKSPACE": "my-project",
        "TMUXBUS_AGENT": "worker",
    }
    assert fake.registered == fake.cleared
    assert signal.getsignal(signal.SIGINT) == previous


def test_failed_agent_executable_does_not_leave_a_registered_shell(
    bus: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = bus.config.workspaces["my-project"]
    bus.config.workspaces["my-project"] = replace(
        profile, agents=(replace(profile.agents[0], command=("/no/such/tmuxbus-test-agent",)),)
    )
    fake = _AgentTmux()
    monkeypatch.setattr("services.agents.Tmux", lambda *_: fake)
    monkeypatch.setenv("TMUX_PANE", "%1")
    with pytest.raises(FileNotFoundError):
        run_agent(bus.config, "my-project", "worker")
    assert fake.registered == fake.cleared


class _StartupTmux(_AgentTmux):
    """A client whose screen changes once, after optional failing or blocked checks."""

    def __init__(self, failing_checks: int = 0, blocked_checks: int = 0) -> None:
        super().__init__()
        self.captures = 0
        self.checks = 0
        self.failing_checks = failing_checks
        self.blocked_checks = blocked_checks
        self.notices: list[str] = []
        self.ready: list[Pane] = []

    def capture(self, *args: Any) -> str:
        self.captures += 1
        return "before" if self.captures == 1 else "agent ready"

    def check_input(self, *args: Any, **kwargs: Any) -> tuple[bool, str]:
        self.checks += 1
        if self.checks <= self.failing_checks:
            raise BusError("tmux: command failed")
        if self.checks <= self.blocked_checks:
            return False, "pane may be showing an approval or selection dialog"
        return True, ""

    def notice(self, pane: Pane, text: str, **kwargs: Any) -> tuple[bool, str]:
        self.notices.append(text)
        return True, ""

    def mark_ready(self, pane: Pane) -> None:
        self.ready.append(pane)


class _ImmediateEvent:
    def __init__(self) -> None:
        self.stopped = False

    def wait(self, timeout: float | None) -> bool:
        return self.stopped

    def set(self) -> None:
        self.stopped = True


class _ImmediateThread:
    def __init__(self, target: Callable[[], None], daemon: bool) -> None:
        self.target = target

    def start(self) -> None:
        self.target()

    def join(self, timeout: float | None) -> None:
        pass


def _start_without_waiting(monkeypatch: pytest.MonkeyPatch, fake: _StartupTmux) -> None:
    monkeypatch.setattr("services.agents.Tmux", lambda *_: fake)
    monkeypatch.setattr(
        "services.agents.threading", SimpleNamespace(Event=_ImmediateEvent, Thread=_ImmediateThread)
    )
    monkeypatch.setattr(
        "services.agents.subprocess.Popen", lambda *args, **kwargs: SimpleNamespace(wait=lambda: 0)
    )
    monkeypatch.setenv("TMUX_PANE", "%1")


@pytest.mark.parametrize("with_prompt", [False, True], ids=["no-prompt", "prompt-file"])
def test_startup_only_types_when_a_prompt_file_is_configured(
    bus: Bus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_prompt: bool
) -> None:
    if with_prompt:
        prompt = tmp_path / "PROMPT.md"
        prompt.write_text("Follow the project role instructions.")
        profile = bus.config.workspaces["my-project"]
        bus.config.workspaces["my-project"] = replace(
            profile, agents=(replace(profile.agents[0], prompt=prompt),)
        )
    fake = _StartupTmux()
    _start_without_waiting(monkeypatch, fake)
    assert run_agent(bus.config, "my-project", "worker") == 0
    assert len(fake.ready) == 1
    assert len(fake.notices) == int(with_prompt)
    if with_prompt:
        assert f"Read {prompt} and follow it." in fake.notices[0]
    assert fake.registered == fake.cleared


@pytest.mark.parametrize(
    "startup",
    [{"blocked_checks": 700}, {"failing_checks": 3}],
    ids=["dialog-outlasts-fast-polling", "transient-tmux-error"],
)
def test_slow_or_failing_startup_still_becomes_ready(
    bus: Bus, monkeypatch: pytest.MonkeyPatch, startup: dict[str, int]
) -> None:
    fake = _StartupTmux(**startup)
    _start_without_waiting(monkeypatch, fake)
    assert run_agent(bus.config, "my-project", "worker") == 0
    assert len(fake.ready) == 1
