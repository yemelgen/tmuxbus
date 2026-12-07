"""Account metadata and prepared native client launches."""

from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict


class AccountProfile(TypedDict):
    client: str
    name: str
    path: str | None
    managed: bool


@dataclass(frozen=True)
class Launch:
    command: tuple[str, ...]
    env: dict[str, str]
    client: str
    account: str
    path: Path | None
