import hashlib
import json
import sqlite3
import uuid

from exceptions import BusError
from models.tasks import Assignment
from repositories import assignments as runs
from repositories.bus import Store
from repositories.tasks import read_task, record_event


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Assignments:
    def __init__(self, store: Store) -> None:
        self.store = store

    @staticmethod
    def _read(db: sqlite3.Connection, run_id: int) -> Assignment:
        run = runs.get(db, run_id)
        if run is None:
            raise BusError("Unknown assignment")
        return run

    def assign(
        self,
        workspace: str,
        name: str,
        actor: str,
        agent: str,
        stage: str,
        mode: str,
        instructions: str,
        key: str,
        project_root: str = "",
        report_recipient: str = "",
        report_is_guest: bool = False,
    ) -> Assignment:
        with self.store.transaction(immediate=True) as db:
            current = read_task(db, workspace, name)
            previous = runs.find_run(db, workspace, actor, key)
            if previous:
                if any(
                    previous.get(field) != value
                    for field, value in {
                        "task": name,
                        "agent": agent,
                        "stage": stage,
                        "instructions": instructions,
                        "mode": mode,
                        "project_root": project_root or current["project_root"],
                        "report_recipient": report_recipient,
                    }.items()
                ):
                    raise BusError(
                        "Assignment idempotency key already used for a different request"
                    )
                return previous
            if report_is_guest:
                self.store.read_guest(db, workspace, report_recipient)
            active = runs.has_active(db, workspace, name)
            if active:
                raise BusError("Task already has an active assignment")
            if current["stage"] == "done":
                raise BusError("Reopen the task before assigning more work")
            if (
                current["stage"] in {"research", "spec"}
                and stage in {"implementation", "review", "qa", "release"}
                and not current["spec_ready"]
            ):
                raise BusError("The spec must be ready before implementation starts")
            if current["project_root"] and project_root and current["project_root"] != project_root:
                raise BusError("Task cannot be assigned outside its project root")
            project_root = current["project_root"] or project_root
            runs.cancel_queued(db, workspace, name)
            run_id = runs.insert(
                db,
                workspace,
                name,
                actor,
                agent,
                stage,
                mode,
                instructions,
                key,
                project_root,
                report_recipient,
                _digest(instructions),
            )
            if mode != "per_task":
                self.store.enqueue(
                    workspace,
                    actor,
                    agent,
                    f"Task {name}, stage {stage}, assignment {run_id}. Read get_task and verify "
                    "you are still its assignee before starting. Claim this exact run before work."
                    f"\n\n{instructions}",
                    f"tmuxbus-task-assignment:{run_id}",
                    mode == "guest",
                    connection=db,
                )
            runs.assign_task(db, workspace, name, stage, agent, project_root)
            record_event(
                db,
                workspace,
                name,
                actor,
                {
                    "assigned_to": agent,
                    "stage": stage,
                    "run": run_id,
                    "project_root": project_root,
                    "instruction_hash": _digest(instructions),
                },
            )
            return self._read(db, run_id)

    def find_run(self, workspace: str, actor: str, key: str) -> Assignment | None:
        with self.store.connection() as db:
            row = runs.find_run(db, workspace, actor, key)
            return row

    def lookup(self, workspace: str, agent: str, run_id: int) -> Assignment | None:
        """Read a scoped run before checking its registered project directory."""
        with self.store.connection() as db:
            row = runs.lookup(db, workspace, agent, run_id)
            return row

    def _run(
        self, db: sqlite3.Connection, workspace: str, agent: str, run_id: int, current: bool = True
    ) -> Assignment:
        row = runs.lookup(db, workspace, agent, run_id)
        if row is None:
            raise BusError("Unknown assignment in this workspace/agent")
        run = row
        if current:
            task = read_task(db, workspace, run["task"])
            latest = runs.latest_id(db, workspace, run["task"])
            if (task["assignee"], task["stage"]) != (agent, run["stage"]) or latest != run_id:
                raise BusError("Assignment was superseded or reassigned")
            if task["project_root"] != run["project_root"]:
                raise BusError("Assignment project root changed")
            if _digest(run["instructions"]) != run["instruction_hash"]:
                raise BusError("Assignment instructions changed after submission")
        return run

    def _claim(self, db: sqlite3.Connection, run: Assignment, key: str) -> Assignment:
        if run["status"] == "running" and run["claim_key"] == key:
            return {**run, "replayed": True}
        if run["status"] != "queued":
            raise BusError("Assignment is already claimed, cancelled, or completed")
        task = read_task(db, run["workspace"], run["task"])
        if task["status"] != "queued":
            raise BusError("Task is no longer queued for this assignment")
        runs.claim(db, run, key)
        record_event(db, run["workspace"], run["task"], run["agent"], {"started_run": run["id"]})
        return {
            **self._read(db, run["id"]),
            "replayed": False,
        }

    def _finish(
        self, db: sqlite3.Connection, run: Assignment, status: str, result: str
    ) -> Assignment:
        result_hash = _digest(json.dumps([status, result]))
        if run["finish_hash"]:
            if run["finish_hash"] != result_hash:
                raise BusError("Assignment already finished with a different result")
            return {**run, "replayed": True}
        if run["status"] != "running":
            if status == "stopped" and run["status"] == "cancelled":
                return {**run, "replayed": True}
            raise BusError("Only a claimed running assignment may finish")
        task_status = "waiting" if status == "done" else "blocked"
        blocked_reason = (
            "" if status == "done" else f"Assignment {run['id']} {status}; inspect its result"
        )
        runs.finish(db, run, status, result, result_hash, task_status, blocked_reason)
        self._report(db, run, status, result)
        record_event(
            db,
            run["workspace"],
            run["task"],
            run["agent"],
            {"finished_run": run["id"], "result_status": status, "result_hash": result_hash},
        )
        return {
            **self._read(db, run["id"]),
            "replayed": False,
        }

    def _report(self, db: sqlite3.Connection, run: Assignment, status: str, result: str) -> None:
        if run["report_recipient"]:
            guest = bool(self.store.guest_exists(db, run["workspace"], run["report_recipient"]))
            self.store.enqueue(
                run["workspace"],
                run["agent"],
                run["report_recipient"],
                f"Task {run['task']}, assignment {run['id']}: {status}.\n\n{result}",
                f"tmuxbus-task-result:{run['id']}",
                guest,
                connection=db,
            )

    def assignment_state(
        self,
        workspace: str,
        agent: str,
        run_id: int,
        claim_key: str | None = None,
        status: str | None = None,
        result: str = "",
    ) -> Assignment:
        if type(run_id) is not int or run_id < 1:
            raise BusError("Provide a positive assignment run_id")
        if claim_key is not None and not 1 <= len(claim_key) <= 200:
            raise BusError("Claim requires a stable key of 1–200 characters")
        if status is not None and status not in {"done", "blocked", "stopped"}:
            raise BusError("Finish status is done, blocked, or stopped")
        if status is not None and (not result.strip() or len(result) > 65536 or "\0" in result):
            raise BusError("Assignment result must contain 1–65536 characters without NULs")
        with self.store.transaction(immediate=True) as db:
            run = self._run(db, workspace, agent, run_id, current=status != "stopped")
            if status is not None:
                if not run["claim_key"]:
                    raise BusError("Claim the assignment before reporting its result")
                if status == "stopped":
                    result = "Worker stopped; assignment requires owner attention."
                return self._finish(db, run, status, result)
            if claim_key is not None:
                return self._claim(db, run, claim_key)
            task = read_task(db, workspace, run["task"])
            expected = {"queued": "queued", "running": "active"}.get(run["status"])
            if expected is None or task["status"] != expected:
                raise BusError("Assignment is no longer executable")
            return run

    def cancel(
        self, workspace: str, agent: str, run_id: int, actor: str, reason: str
    ) -> Assignment:
        if not reason.strip() or len(reason) > 4000:
            raise BusError("Cancellation requires a reason of 1–4000 characters")
        with self.store.transaction(immediate=True) as db:
            run = self._run(db, workspace, agent, run_id, current=False)
            if run["status"] == "cancelled":
                return {**run, "replayed": True}
            if run["status"] not in {"queued", "running"}:
                raise BusError("Assignment has already finished")
            result = "Assignment cancelled; stop work and inspect task history."
            runs.cancel(db, run, result, reason)
            self._report(db, run, "cancelled", result)
            record_event(
                db, workspace, run["task"], actor, {"cancelled_run": run_id, "reason": reason}
            )
            return {
                **self._read(db, run_id),
                "replayed": False,
            }

    def claim(self, workspace: str, agent: str) -> Assignment | None:
        with self.store.transaction(immediate=True) as db:
            row = runs.next_queued(db, workspace, agent)
            if row is None:
                return None
            run = self._run(db, workspace, agent, row["id"])
            return self._claim(db, run, uuid.uuid4().hex)

    def finish(self, run_id: int, status: str, result: str) -> Assignment:
        with self.store.transaction(immediate=True) as db:
            row = runs.get(db, run_id)
            if row is None:
                raise BusError("Unknown assignment")
            return self._finish(db, row, status, result[-65536:])

    def interrupt_orphans(self, workspace: str, agent: str) -> None:
        with self.store.connection() as db:
            ids = runs.running_ids(db, workspace, agent)
        for run_id in ids:
            self.finish(
                run_id,
                "interrupted",
                "Worker restarted; assign a new run after reviewing prior artifacts",
            )
