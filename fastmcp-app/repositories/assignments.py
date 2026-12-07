"""Assignment queries on the caller's task transaction."""

import sqlite3

from models.tasks import Assignment
from repositories.tasks import NOW, assignment_from_row


def find_run(db: sqlite3.Connection, workspace: str, actor: str, key: str) -> Assignment | None:
    row = db.execute(
        "SELECT * FROM task_runs WHERE workspace=? AND actor=? AND idempotency_key=?",
        (workspace, actor, key),
    ).fetchone()
    return assignment_from_row(row) if row else None


def lookup(db: sqlite3.Connection, workspace: str, agent: str, run_id: int) -> Assignment | None:
    row = db.execute(
        "SELECT * FROM task_runs WHERE workspace=? AND agent=? AND id=?",
        (workspace, agent, run_id),
    ).fetchone()
    return assignment_from_row(row) if row else None


def get(db: sqlite3.Connection, run_id: int) -> Assignment | None:
    row = db.execute("SELECT * FROM task_runs WHERE id=?", (run_id,)).fetchone()
    return assignment_from_row(row) if row else None


def latest(db: sqlite3.Connection, workspace: str, task: str) -> Assignment | None:
    row = db.execute(
        "SELECT * FROM task_runs WHERE workspace=? AND task=? ORDER BY id DESC LIMIT 1",
        (workspace, task),
    ).fetchone()
    return assignment_from_row(row) if row else None


def latest_id(db: sqlite3.Connection, workspace: str, task: str) -> int | None:
    value = db.execute(
        "SELECT MAX(id) FROM task_runs WHERE workspace=? AND task=?", (workspace, task)
    ).fetchone()[0]
    return int(value) if value is not None else None


def has_active(db: sqlite3.Connection, workspace: str, task: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM task_runs WHERE workspace=? AND task=? "
            "AND (status='running' OR (mode='per_task' AND status='queued'))",
            (workspace, task),
        ).fetchone()
        is not None
    )


def cancel_queued(db: sqlite3.Connection, workspace: str, task: str) -> None:
    db.execute(
        f"UPDATE task_runs SET status='cancelled',finished_at={NOW} "
        "WHERE workspace=? AND task=? AND status='queued'",
        (workspace, task),
    )


def insert(
    db: sqlite3.Connection,
    workspace: str,
    task: str,
    actor: str,
    agent: str,
    stage: str,
    mode: str,
    instructions: str,
    key: str,
    project_root: str,
    report_recipient: str,
    instruction_hash: str,
) -> int:
    cursor = db.execute(
        "INSERT INTO task_runs (workspace,task,actor,agent,stage,mode,instructions,"
        "idempotency_key,project_root,report_recipient,instruction_hash) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            workspace,
            task,
            actor,
            agent,
            stage,
            mode,
            instructions,
            key,
            project_root,
            report_recipient,
            instruction_hash,
        ),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def assign_task(
    db: sqlite3.Connection,
    workspace: str,
    task: str,
    stage: str,
    agent: str,
    project_root: str,
) -> None:
    db.execute(
        f"UPDATE tasks SET stage=?,status='queued',assignee=?,project_root=?,activity='',"
        f"blocked_reason='',version=version+1,updated_at={NOW} WHERE workspace=? AND name=?",
        (stage, agent, project_root, workspace, task),
    )


def claim(db: sqlite3.Connection, run: Assignment, key: str) -> None:
    db.execute(
        f"UPDATE task_runs SET status='running',claim_key=?,started_at={NOW} WHERE id=?",
        (key, run["id"]),
    )
    db.execute(
        f"UPDATE tasks SET status='active',version=version+1,updated_at={NOW} "
        "WHERE workspace=? AND name=?",
        (run["workspace"], run["task"]),
    )


def finish(
    db: sqlite3.Connection,
    run: Assignment,
    status: str,
    result: str,
    result_hash: str,
    task_status: str,
    blocked_reason: str,
) -> None:
    db.execute(
        f"UPDATE task_runs SET status=?,result=?,finish_hash=?,finished_at={NOW} WHERE id=?",
        (status, result, result_hash, run["id"]),
    )
    db.execute(
        f"UPDATE tasks SET status=?,blocked_reason=?,version=version+1,updated_at={NOW} "
        "WHERE workspace=? AND name=? AND assignee=? AND stage=? AND status='active' "
        "AND ?=(SELECT MAX(id) FROM task_runs WHERE workspace=? AND task=?)",
        (
            task_status,
            blocked_reason,
            run["workspace"],
            run["task"],
            run["agent"],
            run["stage"],
            run["id"],
            run["workspace"],
            run["task"],
        ),
    )


def cancel(db: sqlite3.Connection, run: Assignment, result: str, reason: str) -> None:
    db.execute(
        f"UPDATE task_runs SET status='cancelled',result=?,finished_at={NOW} WHERE id=?",
        (result, run["id"]),
    )
    db.execute(
        "UPDATE tasks SET status='blocked',blocked_reason=?,"
        f"version=version+1,updated_at={NOW} "
        "WHERE workspace=? AND name=? AND assignee=? AND stage=? "
        "AND ?=(SELECT MAX(id) FROM task_runs WHERE workspace=? AND task=?)",
        (
            reason,
            run["workspace"],
            run["task"],
            run["agent"],
            run["stage"],
            run["id"],
            run["workspace"],
            run["task"],
        ),
    )


def next_queued(db: sqlite3.Connection, workspace: str, agent: str) -> Assignment | None:
    row = db.execute(
        "SELECT r.* FROM task_runs r JOIN tasks t "
        "ON t.workspace=r.workspace AND t.name=r.task "
        "WHERE r.workspace=? AND r.agent=? AND r.mode='per_task' AND r.status='queued' "
        "AND t.assignee=r.agent AND t.stage=r.stage AND t.status='queued' "
        "ORDER BY r.id LIMIT 1",
        (workspace, agent),
    ).fetchone()
    return assignment_from_row(row) if row else None


def running_ids(db: sqlite3.Connection, workspace: str, agent: str) -> list[int]:
    return [
        row[0]
        for row in db.execute(
            "SELECT id FROM task_runs WHERE workspace=? AND agent=? "
            "AND mode='per_task' AND status='running'",
            (workspace, agent),
        )
    ]
