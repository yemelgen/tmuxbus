"""A user-level MCP configuration target and its setup result."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NotRequired, TypedDict


@dataclass(frozen=True)
class MCPConfig:
    client: str
    account: str
    path: Path
    env: dict[str, str]


class SetupResult(TypedDict):
    client: str
    account: str
    path: str
    status: Literal["planned", "configured", "unchanged", "skipped", "error"]
    detail: NotRequired[str]
