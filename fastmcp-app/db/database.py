"""SQLite connection lifecycle and transaction boundaries."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from db.migrations import initialize_messages, initialize_tasks


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            initialize_messages(db)
        path.chmod(0o600)

    def initialize_tasks(self) -> None:
        with self.connection() as db:
            initialize_tasks(db)

    @contextmanager
    def connection(self, *, foreign_keys: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if foreign_keys:
                db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def transaction(
        self, *, immediate: bool = False, foreign_keys: bool = False
    ) -> Iterator[sqlite3.Connection]:
        with self.connection(foreign_keys=foreign_keys) as db:
            db.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield db
