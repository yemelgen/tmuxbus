import sqlite3

from contracts import JsonObject
from exceptions import BusError
from models.tasks import Task, TaskDetail
from repositories import assignments as runs
from repositories import tasks as records
from repositories.bus import Store
from repositories.tasks import read_task, record_event
from services.assignments import Assignments


class Tasks:
    def __init__(self, store: Store) -> None:
        self.store = store
        store.initialize_tasks()
        self.assignments = Assignments(store)

    def create(
        self, workspace: str, name: str, actor: str, title: str, description: str, stage: str
    ) -> Task:
        with self.store.connection() as db:
            try:
                records.insert(db, workspace, name, title or name, description, stage)
            except sqlite3.IntegrityError as error:
                raise BusError(f"Task already exists: {workspace}/{name}") from error
            record_event(db, workspace, name, actor, {"created": True, "stage": stage})
            return read_task(db, workspace, name)

    def get(self, workspace: str, name: str) -> TaskDetail:
        with self.store.connection() as db:
            task = read_task(db, workspace, name)
            return {
                **task,
                "history": records.history(db, workspace, name),
                "last_run": runs.latest(db, workspace, name),
            }

    def list(
        self,
        workspace: str,
        stage: str | None = None,
        status: str | None = None,
        assignee: str | None = None,
        limit: int = 50,
    ) -> list[JsonObject]:
        with self.store.connection() as db:
            results = []
            for entry in records.list_tasks(db, workspace, stage, status, assignee, limit):
                task = dict(entry)
                task.pop("description")
                task.pop("artifacts")
                results.append(task)
            return results

    def update(
        self,
        workspace: str,
        name: str,
        actor: str,
        changes: JsonObject,
        note: str = "",
        expected_version: int | None = None,
    ) -> Task:
        with self.store.transaction(immediate=True) as db:
            current = read_task(db, workspace, name)
            if expected_version is not None and current["version"] != expected_version:
                raise BusError("Task changed; read it again before updating")
            if "artifacts" in changes:
                changes["artifacts"] = list(
                    dict.fromkeys([*current["artifacts"], *changes["artifacts"]])
                )
            if "spec_ref" in changes and changes["spec_ref"] != current["spec_ref"]:
                changes.setdefault("spec_ready", False)
            updated = {**current, **changes}
            if updated["open_questions"]:
                if changes.get("spec_ready"):
                    raise BusError(
                        "Resolve the open questions with the user before marking the spec ready"
                    )
                changes["spec_ready"] = updated["spec_ready"] = False
            if updated["spec_ready"] and not updated["spec_ref"].strip():
                raise BusError("A ready spec requires a local document or context PR reference")
            if (
                current["stage"] in {"research", "spec"}
                and updated["stage"]
                in {
                    "implementation",
                    "review",
                    "qa",
                    "release",
                }
                and not updated["spec_ready"]
            ):
                raise BusError("The spec must be ready before implementation starts")
            if updated["stage"] == "done":
                changes["status"] = updated["status"] = "done"
            if updated["status"] == "done" and updated["stage"] != "done":
                raise BusError(
                    "Use status waiting to finish a phase, or stage done to finish the task"
                )
            if updated["status"] == "blocked" and not updated["blocked_reason"].strip():
                raise BusError("A blocked task requires blocked_reason")
            if updated["status"] != "blocked":
                changes["blocked_reason"] = ""
            records.update_fields(db, workspace, name, changes)
            if updated["status"] in {"active", "waiting", "done", "blocked"}:
                run_status = {
                    "active": "running",
                    "waiting": "done",
                    "done": "done",
                    "blocked": "blocked",
                }[updated["status"]]
                records.update_legacy_runs(db, workspace, name, updated["assignee"], run_status)
            records.cancel_stale_runs(
                db, workspace, name, updated["assignee"], updated["stage"], updated["status"]
            )
            record_event(db, workspace, name, actor, {"changes": changes, "note": note})
            return read_task(db, workspace, name)
