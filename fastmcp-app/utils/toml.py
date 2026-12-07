"""Serialize values read by tomllib as TOML inline values."""

import json
import math
from datetime import date, datetime, time

from exceptions import BusError


def inline(value: object) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(inline(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{ "
            + ", ".join(f"{inline(key)} = {inline(item)}" for key, item in value.items())
            + " }"
        )
    raise BusError("Unsupported native configuration value")
