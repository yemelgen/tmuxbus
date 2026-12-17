"""Workspace definitions and resolved agent selections."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Agent:
    name: str
    command: tuple[str, ...]
    directory: Path
    prompt: Path | None = None
    scope: str = ""
    context_mode: str = "persistent"
    account: str | None = None
    role: str = ""


@dataclass(frozen=True)
class Guest:
    """A configured address that an outside client holds with a guest lease."""

    name: str
    scope: str = ""


@dataclass(frozen=True)
class Workspace:
    name: str
    directory: Path
    agents: tuple[Agent, ...] = ()
    guests: tuple[Guest, ...] = ()


@dataclass(frozen=True)
class AgentSelection:
    agent: Agent
    is_configured: bool
    reserved_names: frozenset[str]
