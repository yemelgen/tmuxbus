"""Persisted task and assignment records, separate from MCP input schemas."""

from typing import NotRequired, TypedDict

from contracts import JsonObject

STAGES = ("research", "spec", "implementation", "review", "qa", "release", "done")
STATUSES = ("queued", "active", "waiting", "blocked", "done")


class Task(TypedDict):
    workspace: str
    name: str
    title: str
    description: str
    stage: str
    status: str
    assignee: str | None
    activity: str
    blocked_reason: str
    artifacts: list[str]
    open_questions: list[str]
    spec_ref: str
    spec_ready: bool
    version: int
    created_at: str
    updated_at: str
    project_root: str


class Assignment(TypedDict):
    id: int
    workspace: str
    task: str
    agent: str
    actor: str
    stage: str
    mode: str
    instructions: str
    idempotency_key: str
    status: str
    result: str
    created_at: str
    started_at: str | None
    finished_at: str | None
    project_root: str
    report_recipient: str
    instruction_hash: str
    claim_key: str | None
    finish_hash: str | None
    replayed: NotRequired[bool]


class TaskEvent(TypedDict):
    id: int
    workspace: str
    task: str
    actor: str
    details: JsonObject
    created_at: str


class TaskDetail(Task):
    history: list[TaskEvent]
    last_run: Assignment | None
