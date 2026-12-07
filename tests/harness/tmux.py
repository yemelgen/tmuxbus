from collections.abc import Sequence
from pathlib import Path

from adapters.tmux import Pane, Tmux
from exceptions import BusError
from models.agents import Agent


class FakeTmux(Tmux):
    def __init__(self) -> None:
        self.running: list[str] = []
        self.agents: list[Pane] = []
        self.notifications: list[tuple[Pane, str]] = []
        self.created: list[tuple[str, Path]] = []
        self.spawned: list[tuple[str, Agent, list[str], str]] = []
        self.ready = True
        self.text = "agent is working"

    def run(self, *args: str, missing_ok: bool = False) -> str:
        raise AssertionError(f"Unexpected tmux command in test double: {args}")

    def attach(self, workspace: str) -> None:
        raise AssertionError("Tests must not attach to a live tmux session")

    def sessions(self) -> list[str]:
        return list(self.running)

    def panes(self) -> list[Pane]:
        return list(self.agents)

    def find(self, workspace: str, agent: str) -> Pane | None:
        matches = [
            pane for pane in self.agents if pane.workspace == workspace and pane.name == agent
        ]
        if len(matches) > 1:
            raise BusError("Multiple panes")
        return matches[0] if matches else None

    def create(self, workspace: str, directory: Path) -> bool:
        if workspace in self.running:
            return False
        self.running.append(workspace)
        self.created.append((workspace, directory))
        return True

    def notice(self, pane: Pane, text: str, allow_starting: bool = False) -> tuple[bool, str]:
        if not self.ready:
            return False, "approval dialog"
        self.notifications.append((pane, text))
        return True, ""

    def capture(self, pane: Pane, lines: int = 80) -> str:
        return self.text

    def spawn(self, workspace: str, agent: Agent, launch: list[str], gate: str) -> Pane:
        self.spawned.append((workspace, agent, launch, gate))
        pane = Pane(f"%{len(self.agents)}", workspace, agent.name)
        self.agents.append(pane)
        return pane


class CurrentTmux(FakeTmux):
    def __init__(self, workspace: str = "local", panes: Sequence[Pane] = ()) -> None:
        super().__init__()
        self.workspace = workspace
        self.registered = ""
        self.existing = list(panes)
        self.calls: list[tuple[str, ...]] = []

    def run(self, *args: str, missing_ok: bool = False) -> str:
        self.calls.append(args)
        if args[-1] == "#{session_name}":
            return self.workspace
        if args[-1] == "#{@agent}":
            return self.registered
        return ""

    def panes(self) -> list[Pane]:
        return self.existing

    def metadata(self, pane: Pane, starting: bool = False) -> None:
        self.registered = pane.name

    def clear(self, pane: Pane) -> None:
        self.registered = ""

    def capture(self, pane: Pane, lines: int = 80) -> str:
        return "before"
