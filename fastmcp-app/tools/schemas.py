from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from adapters.tmux import TERMINAL_KEY_PATTERN
from models.tasks import STAGES, STATUSES

TerminalKey = Annotated[str, Field(pattern=TERMINAL_KEY_PATTERN)]

WorkspaceName = Annotated[
    str,
    Field(description="Target workspace/session from your launch identity or user/task context."),
]

AgentName = Annotated[
    str,
    Field(description="Agent address within the specified workspace; look it up with list_agents."),
]

ActorName = Annotated[
    str,
    Field(
        description="Your own sender/audit label; it does not confer user approval or authority."
    ),
]

TaskName = Annotated[
    str,
    Field(description="Stable ticket ID or task codename within the specified workspace."),
]

RetryKey = Annotated[
    str,
    Field(description="Stable caller-chosen key. Reuse it only when retrying the same request."),
]

TaskStage = Annotated[
    str,
    Field(
        description="Workflow phase, distinct from task status.",
        json_schema_extra={"enum": list(STAGES)},
    ),
]

AssignmentStage = Annotated[
    str,
    Field(
        description="Current work phase; completed tasks cannot be assigned.",
        json_schema_extra={"enum": list(STAGES[:-1])},
    ),
]

TaskStatus = Annotated[
    str,
    Field(
        description="Progress within the current stage.", json_schema_extra={"enum": list(STATUSES)}
    ),
]

MemoryScope = Annotated[
    str,
    Field(
        min_length=1,
        max_length=4096,
        description="Registered project workspace, absolute root on the bus host, or shared. "
        "Explicit context selection, not a per-client permission boundary.",
    ),
]

MemoryID = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]

MemoryVersion = Annotated[
    int, Field(ge=1, strict=True, description="Current entry version; reread on conflict.")
]

MemoryTitle = Annotated[str, Field(min_length=1, max_length=200)]

MemoryContent = Annotated[
    str, Field(min_length=1, max_length=32768, description="At most 32 KiB UTF-8.")
]

MemoryReason = Annotated[str, Field(min_length=1, max_length=2000)]

MemoryLabels = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=64)]], Field(max_length=20)
]


class MemoryEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: Annotated[str, Field(min_length=1, max_length=2048)]
    observed_at: Annotated[str | None, Field(max_length=64)] = None
    excerpt: Annotated[str, Field(max_length=2000)] = ""


MemoryEvidenceList = Annotated[list[MemoryEvidence], Field(min_length=1, max_length=20)]
