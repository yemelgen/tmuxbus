"""Native-client account metadata stored in SQLite."""

import sqlite3

from models.profiles import AccountProfile


def from_row(row: sqlite3.Row) -> AccountProfile:
    return AccountProfile(
        client=row["client"], name=row["name"], path=row["path"], managed=bool(row["managed"])
    )


def get(db: sqlite3.Connection, client: str, name: str) -> AccountProfile | None:
    row = db.execute(
        "SELECT * FROM client_profiles WHERE client=? AND name=?", (client, name)
    ).fetchone()
    return from_row(row) if row else None


def list_profiles(db: sqlite3.Connection, client: str | None) -> list[AccountProfile]:
    return [
        from_row(row)
        for row in db.execute(
            "SELECT * FROM client_profiles WHERE (? IS NULL OR client=?) ORDER BY client,name",
            (client, client),
        )
    ]


def add(db: sqlite3.Connection, client: str, name: str, path: str, managed: bool) -> AccountProfile:
    db.execute(
        "INSERT INTO client_profiles (client,name,path,managed) VALUES (?,?,?,?) "
        "ON CONFLICT (client,name) DO NOTHING",
        (client, name, path, int(managed)),
    )
    record = get(db, client, name)
    assert record is not None
    return record


def remove(db: sqlite3.Connection, client: str, name: str) -> AccountProfile | None:
    record = get(db, client, name)
    db.execute("DELETE FROM client_profiles WHERE client=? AND name=?", (client, name))
    return record
