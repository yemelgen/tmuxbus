import hashlib
import sqlite3


def initialize_memory(db: sqlite3.Connection) -> None:
    """Initialize optional memory independently of message/task migrations."""
    db.execute("CREATE VIRTUAL TABLE temp.memory_probe USING fts5(content)")
    db.execute("DROP TABLE temp.memory_probe")
    db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS memory_items (
            id TEXT PRIMARY KEY,
            scope TEXT NOT NULL,
            version INTEGER NOT NULL,
            status TEXT NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            snapshot TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS memory_scope ON memory_items(scope,status,id);
        CREATE TABLE IF NOT EXISTS memory_revisions (
            memory_id TEXT NOT NULL REFERENCES memory_items(id),
            version INTEGER NOT NULL,
            snapshot TEXT NOT NULL,
            PRIMARY KEY(memory_id,version)
        );
        CREATE TABLE IF NOT EXISTS memory_sources (
            memory_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            position INTEGER NOT NULL,
            reference TEXT NOT NULL,
            observed_at TEXT,
            excerpt TEXT NOT NULL,
            PRIMARY KEY(memory_id,version,position),
            FOREIGN KEY(memory_id,version) REFERENCES memory_revisions(memory_id,version)
        );
        CREATE TABLE IF NOT EXISTS memory_entities (
            id INTEGER PRIMARY KEY,
            scope TEXT NOT NULL,
            name TEXT NOT NULL,
            UNIQUE(scope,name)
        );
        CREATE TABLE IF NOT EXISTS memory_entity_refs (
            memory_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            entity_id INTEGER NOT NULL REFERENCES memory_entities(id),
            PRIMARY KEY(memory_id,version,entity_id),
            FOREIGN KEY(memory_id,version) REFERENCES memory_revisions(memory_id,version)
        );
        CREATE TABLE IF NOT EXISTS memory_tags (
            memory_id TEXT NOT NULL REFERENCES memory_items(id),
            tag TEXT NOT NULL,
            PRIMARY KEY(memory_id,tag)
        );
        CREATE TABLE IF NOT EXISTS memory_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT NOT NULL REFERENCES memory_items(id),
            target_id TEXT NOT NULL REFERENCES memory_items(id),
            relationship TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            UNIQUE(source_id,target_id,relationship),
            CHECK(source_id != target_id)
        );
        CREATE INDEX IF NOT EXISTS memory_incoming ON memory_links(target_id,active,id);
        CREATE TABLE IF NOT EXISTS memory_link_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            link_id INTEGER NOT NULL REFERENCES memory_links(id),
            action TEXT NOT NULL,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL,
            source_version INTEGER NOT NULL,
            target_version INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memory_mutations (
            scope TEXT NOT NULL,
            actor TEXT NOT NULL,
            retry_key TEXT NOT NULL,
            digest TEXT NOT NULL,
            result TEXT NOT NULL,
            PRIMARY KEY(scope,actor,retry_key)
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_search USING fts5(
            memory_id UNINDEXED, scope UNINDEXED, title, content, labels
        );
        CREATE TABLE IF NOT EXISTS memory_embedding_models (
            fingerprint TEXT PRIMARY KEY,
            metadata TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS memory_index_jobs (
            id INTEGER PRIMARY KEY,
            memory_id TEXT NOT NULL REFERENCES memory_items(id),
            version INTEGER NOT NULL,
            model TEXT NOT NULL REFERENCES memory_embedding_models(fingerprint),
            content_hash TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            claim_token TEXT,
            lease_expires_at REAL,
            available_at REAL NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT '',
            UNIQUE(memory_id,version,model)
        );
        CREATE INDEX IF NOT EXISTS memory_index_queue
            ON memory_index_jobs(model,status,available_at,id);
        CREATE TABLE IF NOT EXISTS memory_vectors (
            memory_id TEXT NOT NULL REFERENCES memory_items(id),
            version INTEGER NOT NULL,
            model TEXT NOT NULL REFERENCES memory_embedding_models(fingerprint),
            content_hash TEXT NOT NULL,
            chunk INTEGER NOT NULL,
            excerpt TEXT NOT NULL,
            vector BLOB NOT NULL,
            PRIMARY KEY(memory_id,version,model,chunk)
        );
        COMMIT;
    """)


def initialize_messages(db: sqlite3.Connection) -> None:
    """Create message and profile tables without touching existing records."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS guests (
            workspace TEXT NOT NULL,
            name TEXT NOT NULL,
            scope TEXT NOT NULL,
            last_seen TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            lease_expires_at TEXT,
            disconnected_at TEXT,
            PRIMARY KEY (workspace, name)
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace TEXT NOT NULL,
            sender TEXT NOT NULL,
            recipient TEXT NOT NULL,
            body TEXT NOT NULL,
            idempotency_key TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            acknowledged_at TEXT,
            wake_status TEXT NOT NULL DEFAULT 'pending',
            wake_detail TEXT,
            wake_attempted_at TEXT,
            UNIQUE (workspace, sender, idempotency_key)
        );
        CREATE INDEX IF NOT EXISTS inbox
            ON messages (workspace, recipient, acknowledged_at, id);
        CREATE TABLE IF NOT EXISTS workspace_profiles (
            workspace TEXT PRIMARY KEY,
            path TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS client_profiles (
            client TEXT NOT NULL,
            name TEXT NOT NULL,
            path TEXT NOT NULL,
            managed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (client, name),
            UNIQUE (client, path)
        );
    """)
    db.execute("BEGIN IMMEDIATE")
    columns = {row[1] for row in db.execute("PRAGMA table_info(guests)")}
    for column in ("lease_expires_at", "disconnected_at"):
        if column not in columns:
            db.execute(f"ALTER TABLE guests ADD COLUMN {column} TEXT")


def initialize_tasks(db: sqlite3.Connection) -> None:
    """Create task tables and migrate persisted assignment context."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS tasks (
            workspace TEXT NOT NULL,
            name TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            stage TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'waiting',
            assignee TEXT,
            activity TEXT NOT NULL DEFAULT '',
            blocked_reason TEXT NOT NULL DEFAULT '',
            artifacts TEXT NOT NULL DEFAULT '[]',
            open_questions TEXT NOT NULL DEFAULT '[]',
            spec_ref TEXT NOT NULL DEFAULT '',
            spec_ready INTEGER NOT NULL DEFAULT 0,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            PRIMARY KEY (workspace, name)
        );
        CREATE TABLE IF NOT EXISTS task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace TEXT NOT NULL,
            task TEXT NOT NULL,
            actor TEXT NOT NULL,
            details TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS task_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace TEXT NOT NULL,
            task TEXT NOT NULL,
            agent TEXT NOT NULL,
            actor TEXT NOT NULL,
            stage TEXT NOT NULL,
            mode TEXT NOT NULL,
            instructions TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            result TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            started_at TEXT,
            finished_at TEXT,
            UNIQUE (workspace, actor, idempotency_key)
        );
        CREATE INDEX IF NOT EXISTS task_queue
            ON task_runs (workspace, agent, mode, status, id);
    """)
    db.execute("BEGIN IMMEDIATE")
    columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
    for column, definition in {
        "open_questions": "TEXT NOT NULL DEFAULT '[]'",
        "spec_ref": "TEXT NOT NULL DEFAULT ''",
        "spec_ready": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        if column not in columns:
            db.execute(f"ALTER TABLE tasks ADD COLUMN {column} {definition}")

    task_columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
    if "project_root" not in task_columns:
        db.execute("ALTER TABLE tasks ADD COLUMN project_root TEXT NOT NULL DEFAULT ''")
    run_columns = {row[1] for row in db.execute("PRAGMA table_info(task_runs)")}
    for column, definition in {
        "project_root": "TEXT NOT NULL DEFAULT ''",
        "report_recipient": "TEXT NOT NULL DEFAULT ''",
        "instruction_hash": "TEXT NOT NULL DEFAULT ''",
        "claim_key": "TEXT",
        "finish_hash": "TEXT",
    }.items():
        if column not in run_columns:
            db.execute(f"ALTER TABLE task_runs ADD COLUMN {column} {definition}")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if {"delegated_runs", "delegation_grants", "bus_clients"} <= tables:
        # Preserve existing execution context without retaining per-client authority.
        for old in db.execute(
            "SELECT d.*,g.root,c.address FROM delegated_runs d "
            "JOIN delegation_grants g ON g.id=d.grant_id "
            "JOIN bus_clients c ON c.id=g.issuer"
        ).fetchall():
            db.execute(
                "UPDATE task_runs SET project_root=COALESCE(NULLIF(project_root,''),?),"
                "report_recipient=COALESCE(NULLIF(report_recipient,''),?),"
                "instruction_hash=COALESCE(NULLIF(instruction_hash,''),?),"
                "claim_key=COALESCE(claim_key,?),finish_hash=COALESCE(finish_hash,?) "
                "WHERE id=?",
                (
                    old["root"],
                    old["address"],
                    old["instruction_hash"],
                    old["claim_key"],
                    old["finish_hash"],
                    old["run_id"],
                ),
            )
    for row in db.execute(
        "SELECT id,instructions FROM task_runs WHERE instruction_hash=''"
    ).fetchall():
        db.execute(
            "UPDATE task_runs SET instruction_hash=? WHERE id=?",
            (hashlib.sha256(row["instructions"].encode()).hexdigest(), row["id"]),
        )
    db.execute(
        "UPDATE tasks SET project_root=COALESCE((SELECT project_root FROM task_runs r "
        "WHERE r.workspace=tasks.workspace AND r.task=tasks.name AND r.project_root!='' "
        "ORDER BY id DESC LIMIT 1),'') WHERE project_root=''"
    )
