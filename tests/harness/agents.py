from typing import Any

from contracts import JsonObject
from services.agents import run_current_agent
from services.bus import Bus


def dry_run_agent(bus: Bus, **options: Any) -> JsonObject:
    result = run_current_agent(bus, dry_run=True, **options)
    assert isinstance(result, dict)
    return result
