import sqlite3
from collections.abc import Collection
from contextlib import nullcontext
from pathlib import Path

from constants import GUEST_CLEANUP_GRACE_SECONDS, GUEST_HEARTBEAT_SECONDS, GUEST_LEASE_SECONDS
from contracts import JsonObject
from db.database import Database
from exceptions import BusError

_GUEST_FIELDS = (
    "*, COALESCE(lease_expires_at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), 0) AS running"
)


class Store(Database):
    @staticmethod
    def guest_exists(db: sqlite3.Connection, workspace: str, name: str) -> bool:
        return (
            db.execute(
                "SELECT 1 FROM guests WHERE workspace=? AND name=?", (workspace, name)
            ).fetchone()
            is not None
        )

    def register_guest(
        self, workspace: str, name: str, scope: str, exclusive: bool = False
    ) -> JsonObject:
        """Start or refresh a lease; an exclusive lease refuses while another is live."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if exclusive:
                held = db.execute(
                    "SELECT lease_expires_at FROM guests WHERE workspace=? AND name=? "
                    "AND lease_expires_at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
                    (workspace, name),
                ).fetchone()
                if held:
                    raise BusError(
                        f"Guest {workspace}/{name} already has a live holder until {held[0]}. "
                        "Attach after that time; the current holder renews with heartbeat_guest."
                    )
            db.execute(
                """
                INSERT INTO guests (workspace, name, scope, lease_expires_at)
                VALUES (?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?))
                ON CONFLICT (workspace, name) DO UPDATE SET
                    scope=excluded.scope, last_seen=strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                    lease_expires_at=excluded.lease_expires_at, disconnected_at=NULL
            """,
                (workspace, name, scope, f"+{GUEST_LEASE_SECONDS} seconds"),
            )
            return self.read_guest(db, workspace, name)

    @staticmethod
    def read_guest(db: sqlite3.Connection, workspace: str, name: str) -> JsonObject:
        row = db.execute(
            f"SELECT {_GUEST_FIELDS} FROM guests WHERE workspace=? AND name=?",
            (workspace, name),
        ).fetchone()
        if row is None:
            raise BusError(f"No registered non-pane guest {workspace}/{name}")
        return Store._guest_record(row)

    @staticmethod
    def _guest_record(row: sqlite3.Row) -> JsonObject:
        return {
            **dict(row),
            "kind": "guest",
            "running": bool(row["running"]),
            "heartbeat_interval_seconds": GUEST_HEARTBEAT_SECONDS,
        }

    def heartbeat_guest(self, workspace: str, name: str) -> JsonObject:
        with self.connection() as db:
            db.execute(
                "UPDATE guests SET last_seen=strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
                "lease_expires_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?), "
                "disconnected_at=NULL WHERE workspace=? AND name=?",
                (f"+{GUEST_LEASE_SECONDS} seconds", workspace, name),
            )
            return self.read_guest(db, workspace, name)

    def leave_guest(self, workspace: str, name: str, keep: bool = False) -> JsonObject:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE guests SET lease_expires_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
                "disconnected_at=COALESCE(disconnected_at,strftime('%Y-%m-%dT%H:%M:%fZ', 'now')) "
                "WHERE workspace=? AND name=?",
                (workspace, name),
            )
            if not keep:
                self._prune_guests(db, workspace, name)
            retained = db.execute(
                "SELECT 1 FROM guests WHERE workspace=? AND name=?", (workspace, name)
            ).fetchone()
            removed = not (keep or retained)
            return {"workspace": workspace, "name": name, "running": False, "removed": removed}

    def ensure_guest(self, workspace: str, name: str, scope: str) -> None:
        """Record an offline configured guest so its mail keeps it registered without its entry."""
        with self.connection() as db:
            db.execute(
                "INSERT INTO guests (workspace, name, scope) VALUES (?, ?, ?) "
                "ON CONFLICT DO NOTHING",
                (workspace, name, scope),
            )

    def guest_workspaces(self) -> list[str]:
        with self.connection() as db:
            return [row[0] for row in db.execute("SELECT DISTINCT workspace FROM guests")]

    def prune_guests(self, kept: Collection[tuple[str, str]] = ()) -> int:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._prune_guests(db, kept=kept)

    @staticmethod
    def _prune_guests(
        db: sqlite3.Connection,
        workspace: str | None = None,
        name: str | None = None,
        kept: Collection[tuple[str, str]] = (),
    ) -> int:
        """Drop inactive registrations only; preserve mail, assignment/report and kept addresses."""
        pairs = ",".join("(?, ?)" for _ in kept)
        exclusion = f"AND (workspace, name) NOT IN (VALUES {pairs})" if kept else ""
        return db.execute(
            f"""
            DELETE FROM guests
            WHERE (? IS NULL OR workspace=?) AND (? IS NULL OR name=?)
                AND (disconnected_at IS NOT NULL OR
                    COALESCE(lease_expires_at,last_seen) <=
                    strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?))
                AND NOT EXISTS (
                    SELECT 1 FROM messages m WHERE m.workspace=guests.workspace
                    AND (m.recipient=guests.name OR m.sender=guests.name)
                    AND m.acknowledged_at IS NULL
                )
                AND NOT EXISTS (
                    SELECT 1 FROM task_runs r WHERE r.workspace=guests.workspace
                    AND (r.agent=guests.name OR r.report_recipient=guests.name)
                    AND r.status IN ('queued','running')
                )
                {exclusion}
            """,
            (
                workspace,
                workspace,
                name,
                name,
                f"-{GUEST_CLEANUP_GRACE_SECONDS} seconds",
                *(value for pair in kept for value in pair),
            ),
        ).rowcount

    def guests(self, workspace: str) -> list[JsonObject]:
        with self.connection() as db:
            return [
                self._guest_record(row)
                for row in db.execute(
                    f"SELECT {_GUEST_FIELDS} FROM guests WHERE workspace=? ORDER BY name",
                    (workspace,),
                )
            ]

    def register_profile(self, workspace: str, path: Path) -> None:
        with self.connection() as db:
            db.execute(
                "INSERT INTO workspace_profiles (workspace, path) VALUES (?, ?) "
                "ON CONFLICT DO NOTHING",
                (workspace, str(path)),
            )
            existing = db.execute(
                "SELECT path FROM workspace_profiles WHERE workspace=?", (workspace,)
            ).fetchone()[0]
            if existing != str(path):
                raise BusError(f"Workspace {workspace} is already registered at {existing}")

    def profiles(self) -> dict[str, Path]:
        with self.connection() as db:
            return {
                row["workspace"]: Path(row["path"])
                for row in db.execute("SELECT * FROM workspace_profiles ORDER BY workspace")
            }

    def enqueue(
        self,
        workspace: str,
        sender: str,
        recipient: str,
        body: str,
        idempotency_key: str | None,
        guest: bool,
        connection: sqlite3.Connection | None = None,
    ) -> JsonObject:
        with nullcontext(connection) if connection is not None else self.connection() as db:
            if connection is None:
                db.execute("BEGIN IMMEDIATE")
            if guest:
                self.read_guest(db, workspace, recipient)
            db.execute(
                """
                INSERT INTO messages
                    (workspace, sender, recipient, body, idempotency_key, wake_status)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
            """,
                (
                    workspace,
                    sender,
                    recipient,
                    body,
                    idempotency_key,
                    "guest" if guest else "pending",
                ),
            )
            if idempotency_key is None:
                row = db.execute("SELECT * FROM messages WHERE id=last_insert_rowid()").fetchone()
            else:
                row = db.execute(
                    """
                    SELECT * FROM messages WHERE workspace=? AND sender=? AND idempotency_key=?
                """,
                    (workspace, sender, idempotency_key),
                ).fetchone()
            if row["recipient"] != recipient or row["body"] != body:
                raise BusError("Idempotency key already used for a different message")
            return dict(row)

    def inbox(
        self,
        workspace: str,
        agent: str,
        limit: int = 50,
        after_id: int = 0,
        include_acknowledged: bool = False,
    ) -> list[JsonObject]:
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    """
                SELECT * FROM messages WHERE workspace=? AND recipient=? AND id>?
                    AND (? OR acknowledged_at IS NULL) ORDER BY id LIMIT ?
            """,
                    (workspace, agent, after_id, include_acknowledged, limit),
                )
            ]

    def acknowledge(self, workspace: str, agent: str, ids: list[int]) -> int:
        ids = list(set(ids))
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.connection() as db:
            found = db.execute(
                f"""
                SELECT COUNT(*) FROM messages WHERE workspace=? AND recipient=?
                    AND id IN ({placeholders})
            """,
                (workspace, agent, *ids),
            ).fetchone()[0]
            if found != len(ids):
                raise BusError("One or more messages do not belong to this workspace and inbox")
            return db.execute(
                f"""
                UPDATE messages SET acknowledged_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE workspace=? AND recipient=? AND acknowledged_at IS NULL
                    AND id IN ({placeholders})
            """,
                (workspace, agent, *ids),
            ).rowcount

    def pending(self, workspace: str | None = None, limit: int = 200) -> list[JsonObject]:
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    """
                SELECT * FROM messages WHERE wake_status='pending' AND acknowledged_at IS NULL
                    AND (? IS NULL OR workspace=?)
                ORDER BY COALESCE(wake_attempted_at, ''), id LIMIT ?
            """,
                    (workspace, workspace, limit),
                )
            ]

    def wake_result(self, ids: list[int], status: str, detail: str | None) -> None:
        with self.connection() as db:
            db.executemany(
                """UPDATE messages SET wake_status=?, wake_detail=?,
                    wake_attempted_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id=?""",
                [(status, detail, message_id) for message_id in ids],
            )
