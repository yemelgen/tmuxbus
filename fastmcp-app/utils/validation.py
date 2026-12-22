"""Shared bus names and safe single-line text."""

import re

from exceptions import BusError

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


def valid_name(value: str) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise BusError(
            "Names must be 1–64 letters, digits, underscores or hyphens, starting alphanumeric"
        )
    return value


def agent_address(name: str, role: str) -> str:
    """Build one address for both workspace profiles and directory launches."""
    valid_name(name)
    if not role or name.endswith(f"-{role}"):
        return name
    return valid_name(f"{name}-{role}")


def clean_text(value: str, label: str) -> str:
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise BusError(f"{label} must not contain control characters")
    return value
