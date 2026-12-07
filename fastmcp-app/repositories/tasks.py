import json
import sqlite3

from contracts import JsonObject
from exceptions import BusError
from models.tasks import Assignment, Task, TaskEvent

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


def insert(
    db: sqlite3.Connection, workspace: str, name: str, title: str, description: str, stage: str
) -> None:
    db.execute(
        "INSERT INTO tasks (workspace,name,title,description,stage) VALUES (?,?,?,?,?)",
        (workspace, name, title, description, stage),
    )


def history(db: sqlite3.Connection, workspace: str, name: str) -> list[TaskEvent]:
    return [
        event_from_row(row)
        for row in db.execute(
            "SELECT * FROM task_events WHERE workspace=? AND task=? ORDER BY id DESC LIMIT 30",
            (workspace, name),
        )
    ]


def list_tasks(
    db: sqlite3.Connection,
    workspace: str,
    stage: str | None,
    status: str | None,
    assignee: str | None,
    limit: int,
) -> list[Task]:
    rows = db.execute(
        "SELECT name FROM tasks WHERE workspace=? "
        "AND (? IS NULL OR stage=?) AND (? IS NULL OR status=?) "
        "AND (? IS NULL OR assignee=?) ORDER BY updated_at DESC, name",
        (workspace, stage, stage, status, status, assignee, assignee),
    )
    result = []
    for row in rows:
        result.append(read_task(db, workspace, row["name"]))
        if len(result) >= limit:
            break
    return result


def update_fields(db: sqlite3.Connection, workspace: str, name: str, changes: JsonObject) -> None:
    for key, value in changes.items():
        if key not in {
            "stage",
            "status",
            "assignee",
            "activity",
            "blocked_reason",
            "artifacts",
            "open_questions",
            "spec_ref",
            "spec_ready",
        }:
            raise BusError(f"Unsupported task field: {key}")
        db.execute(
            f"UPDATE tasks SET {key}=? WHERE workspace=? AND name=?",
            (
                json.dumps(value) if key in {"artifacts", "open_questions"} else value,
                workspace,
                name,
            ),
        )
    db.execute(
        f"UPDATE tasks SET version=version+1, updated_at={NOW} WHERE workspace=? AND name=?",
        (workspace, name),
    )


def update_legacy_runs(
    db: sqlite3.Connection, workspace: str, name: str, assignee: str | None, status: str
) -> None:
    db.execute(
        "UPDATE task_runs SET status=? WHERE workspace=? AND task=? AND agent=? "
        "AND mode!='per_task' AND status IN ('queued','running','blocked') AND instruction_hash=''",
        (status, workspace, name, assignee),
    )


def cancel_stale_runs(
    db: sqlite3.Connection, workspace: str, name: str, assignee: str | None, stage: str, status: str
) -> None:
    db.execute(
        f"UPDATE task_runs SET status='cancelled', finished_at={NOW} "
        "WHERE workspace=? AND task=? AND status='queued' "
        "AND (agent!=COALESCE(?, '') OR stage!=? OR ?!='queued')",
        (workspace, name, assignee, stage, status),
    )


def read_task(db: sqlite3.Connection, workspace: str, name: str) -> Task:
    row = db.execute(
        "SELECT * FROM tasks WHERE workspace=? AND name=?", (workspace, name)
    ).fetchone()
    if row is None:
        raise BusError(f"Unknown task {workspace}/{name}")
    return Task(
        workspace=row["workspace"],
        name=row["name"],
        title=row["title"],
        description=row["description"],
        stage=row["stage"],
        status=row["status"],
        assignee=row["assignee"],
        activity=row["activity"],
        blocked_reason=row["blocked_reason"],
        artifacts=json.loads(row["artifacts"]),
        open_questions=json.loads(row["open_questions"]),
        spec_ref=row["spec_ref"],
        spec_ready=bool(row["spec_ready"]),
        version=row["version"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        project_root=row["project_root"],
    )


def assignment_from_row(row: sqlite3.Row) -> Assignment:
    return Assignment(
        id=row["id"],
        workspace=row["workspace"],
        task=row["task"],
        agent=row["agent"],
        actor=row["actor"],
        stage=row["stage"],
        mode=row["mode"],
        instructions=row["instructions"],
        idempotency_key=row["idempotency_key"],
        status=row["status"],
        result=row["result"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        project_root=row["project_root"],
        report_recipient=row["report_recipient"],
        instruction_hash=row["instruction_hash"],
        claim_key=row["claim_key"],
        finish_hash=row["finish_hash"],
    )


def event_from_row(row: sqlite3.Row) -> TaskEvent:
    return TaskEvent(
        id=row["id"],
        workspace=row["workspace"],
        task=row["task"],
        actor=row["actor"],
        details=json.loads(row["details"]),
        created_at=row["created_at"],
    )


def record_event(
    db: sqlite3.Connection, workspace: str, task: str, actor: str, details: JsonObject
) -> None:
    db.execute(
        "INSERT INTO task_events (workspace, task, actor, details) VALUES (?, ?, ?, ?)",
        (workspace, task, actor, json.dumps(details)),
    )
