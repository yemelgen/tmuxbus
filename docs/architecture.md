# Architecture

```mermaid
flowchart LR
    A[Pane agents] --> M[Local FastMCP server]
    G[Guest agents] --> M
    R[Remote client] --> B[Authenticated bridge]
    B --> M
    M --> D[(SQLite)]
    M --> T[tmux]
    T --> L[local session]
    T --> C[my-project session]
```

## Layers

Entry points call services; services use repositories, adapters, and models.
Repositories and adapters never import services or MCP handlers.

| Layer | Responsibility |
|---|---|
| `tools/` | MCP handlers, input schemas, authentication, and instructions |
| `commands/` | CLI argument definitions, help, and validation |
| `services/` | Bus workflows, agents, profiles, workspaces, tasks, and memory |
| `repositories/` | SQLite record queries, row conversion, search, and indexing jobs |
| `models/` | Typed records, value objects, and embedding contracts |
| `adapters/` | tmux commands, native client definitions/configuration, and llama.cpp |
| `db/` | Connections, transactions, schema migrations, and extension loading |
| `utils/` | Validation, serialization, and bounded response helpers |

The source root holds `cli.py`, `server.py`, `config.py`, `log.py`, `settings.py`,
and shared constants, contracts, exceptions, locking, and version information.
`settings.py` declares defaults; `config.py` loads the checkout's environment
and resolves paths and manifests. Models perform no database, process, network,
or environment access. Package initializers do not re-export their contents.

## Process and storage

CLI commands and MCP tools share `Bus` in `services/bus.py`. Workspace
registration and team startup live in `services/workspaces.py`; agent settings
resolve in `services/agent_defaults.py` before `services/agents.py` registers
a pane or starts a client. `services/profiles.py` coordinates accounts using
`repositories/profiles.py` and native configuration in `adapters/client_config.py`.
Adding a client starts with `adapters/clients.py` and requires verifying its
native configuration format and account support.

`db/database.py` manages SQLite connections and transactions;
`db/migrations.py` creates and migrates tables. `repositories/bus.py` handles
messages, guests, and workspace registrations. Task and assignment services own
their transactions and pass the same connection to repository helpers. Task
changes, history, and report messages commit together.

`services/memory.py` owns memory transactions and retry handling.
`services/memory_links.py` applies graph rules on that same connection, with
record, evidence, revision, and graph queries in repositories. Scoped FTS5
retrieval and bounded history pages live in `repositories/memory_search.py`.
Missing FTS5 disables memory while ordinary bus operations remain available.

`repositories/memory_jobs.py` queues and fences embedding work;
`services/indexing.py` renews claims during inference. `services/semantic.py`
owns the worker and hybrid ranking, using `repositories/memory_vectors.py`
for vector candidates. `adapters/llama.py` owns an offline, loopback-only
llama.cpp child. Model inference runs outside database transactions and the
notification loop. Ordinary vector tables remain writable without the extension.

`server.py` assembles FastMCP and its background lifecycle. Tool registration
stays in `tools/`, separate from application workflows. Handlers run in worker
threads (`tools/threads.py`), so a tmux pause, SQLite wait, or local model
request in one call does not stall other clients. The CLI uses those same
services directly, with its argument definitions in `commands/`.

The recommended deployment is one long-running Streamable HTTP server on the
workstation that owns tmux. Every connected client reaches the same service.
The CLI uses the same library and SQLite database locally. It does not need a
second server, and it can operate while the HTTP server is stopped. Automatic
notification retries run only while the server is running.

SQLite uses WAL mode, short transactions, parameterized queries, and a busy
timeout. Each operation opens its own connection. The database records guests,
messages, acknowledgments, pane notification status, project-file registrations,
tasks, task events, assignment runs, and revisioned memories. Project/team definitions live in trusted
`tmuxbus.toml` files in their project roots. The database stores their paths,
and registered files are read on demand. Live session/pane state comes from tmux.
Global defaults and daemon environment are loaded at process startup.

Pane presence comes from tmux metadata. Non-pane guests use persisted 90-second
leases, refreshed every 30 seconds by their launcher or remote client. Inspecting
an inbox does not imply the guest is online. Older registrations without a lease
remain offline until refreshed.

Departure removes an unused registration immediately; expired leases get a
24-hour grace period. The daemon checks cleanup alongside notification retries.
Unread mail and active assignment/report addresses prevent removal. Cleanup
never deletes messages or task history, and guest delivery rechecks registration
inside its write transaction to handle concurrent removal.

Task runs also store their instruction digest, claim key, project root, bound
report recipient and result digest. These are execution/coordination safeguards
under the existing single-owner shared endpoint trust model, not individual
identity credentials. Local library/CLI access retains the workstation-owner
boundary. See [delegation](delegation.md) for lifecycle and trust limits.

tmuxbus keeps compatibility with the existing pane metadata: `@agent`,
`@command`, and `@scope`. It resolves an agent by session name plus `@agent`.
The server's own `TMUX_PANE` is never used as the caller's identity. Agent labels
are explicit in tool arguments.

## Delivery

1. Validate workspace, sender, recipient, body, and optional retry key.
2. Commit the message to SQLite.
3. For a pane recipient, attempt a short notification under a per-pane lock.
4. The agent calls `read_messages`, handles the messages, and acknowledges IDs.

`pending` means notification has not been sent. `notified` means tmux received
the notification and Enter. `guest` means the recipient collects messages itself.
None of those states means the model read or completed the task.

Assignment notifications are inserted with their task run in one transaction.
Delegated result records, phase status and result notifications also commit
together. Notification retries only deliver already persisted messages. Exact
run claims and result digests prevent duplicate claims and changed-result retries.

The notification contains only validated workspace/agent names and a fixed
instruction to check the inbox. Message bodies never become typed terminal input.
Notifications are comment-prefixed and contain no message body or shell syntax
supplied by the sender. The pane state checks remain necessary for interactive
applications.

Automatic notices check pane metadata, copy mode and the last 20 screen lines
before typing and again before Enter. Checks for approval and selection prompts are
heuristics, not an atomic guarantee about an arbitrary terminal application.
A 500 ms pause separates the literal text from Enter to outlast client paste
suppression. Codex 0.172.0 suppresses submit for 120 ms after a paste burst;
the earlier 100 ms pause could leave startup text in its composer.
New managed panes defer notifications until the initial screen has settled and
the prompt-file instruction, if any, has been delivered. Legacy pane metadata
without this startup marker keeps the existing notification checks.
Notification status is separate from message acknowledgment. Pending messages
are retried every five seconds, including after a daemon restart. Successfully
notified messages remain in the inbox until acknowledged, but are not repeatedly
typed into the pane.

Delivery is at least once: a crash after typing a notification but before marking
it can cause another notification. Reuse the same sender-scoped idempotency key
when retrying a send to avoid creating another database row. Receivers should
use message IDs when making their own work idempotent. An acknowledged message
can still appear in a notification racing with the acknowledgment.

## Workspace and startup boundaries

One workspace is one session on the configured tmux server/socket. Agent names
may repeat in different workspaces. Messaging stays within the explicitly named
workspace; cross-workspace forwarding is not an implicit default.

Opening a workspace does not launch a team. MCP team startup only uses commands
already present in the local configuration, with an explicit target session.
An interprocess workspace lock serializes duplicate team startups. A tmux
`wait-for` gate holds a newly created agent window until its pane metadata has
been registered, preventing a second startup from missing the registration.

The local `agent` command runs in the calling pane, using its actual tmux session
as the workspace. It reads `AGENTS.md` header defaults or explicit CLI settings,
or a requested configured profile. It reserves its address under the same
workspace lock before starting the child. This local command does not expose
arbitrary process execution through an MCP tool.

The local CLI searches parent directories for the nearest `tmuxbus.toml`, then
registers its canonical path. Duplicate workspace names pointing to a different
project fail explicitly. Missing or renamed registered files produce an error
instead of falling back to an unrelated definition. An already running MCP
server can discover a newly opened project through the shared SQLite registry.

Agents with `context_mode="per_task"` run a queue-reading wrapper in their pane.
`assign_task` saves a durable assignment. The wrapper atomically claims it and
starts a separate Claude subprocess with `--print --no-session-persistence`.
Conversation resume flags are rejected for these profiles. Ordinary inbox
notifications do not type into the wrapper; its assignments come from SQLite.
Results and errors return to the task record. A completed research phase waits
for handoff and does not automatically enter implementation or mark the task done.
Interrupted runs are recorded as interrupted and require a new assignment;
they are not automatically replayed after a worker restart.

The wrapper writes a temporary mode-0600 MCP connection file, including bearer
authentication when configured, and removes it after the child finishes. Tokens
do not appear in subprocess arguments. Existing CLI connectors remain available;
the wrapper does not enable strict MCP configuration.

Terminal applications remain independent of the service. Remote workspace
creation is detached and does not open a GUI window. Ghostty can remain dedicated
to the personal `local` session. Personal service startup lives in a session
creation hook scoped to `local`; the project does not install or source it.

## Trust model

This version serves one workstation owner and their trusted agent clients.
All authenticated clients share workspace-management and inbox access. Sender
names are routing labels, not cryptographically authenticated identities; clients
can inspect any workspace inbox. This is not a multi-user permission boundary.

A token-less loopback server still refuses browser requests from other sites:
`tools/auth.py` rejects any `Origin` header that is neither loopback nor listed
in `TMUXBUS_ALLOWED_ORIGINS`. Other local programs remain trusted.

Messages and captured screens are untrusted data from other agents. Sending a
message never grants user authority or answers an approval dialog. Existing
team instructions determine which coordinator tasks are authorized. `send_keys`
provides explicit input to a registered pane under the same per-pane lock as
notices. It checks identity and readiness before typing and before each
key, reports partial delivery, and never queues or automatically retries input.
Explicit input never captures or parses screen content. The active program
handles the input, which can execute commands or select a menu item. Keep
mandatory client approvals with the human and restrict access to trusted clients.

Captured screens may contain whatever the owner has printed in that registered
pane. Screen inspection is bounded to 500 lines and 64 KiB. It is a terminal
snapshot, not a complete conversation history.

Shared [agent memory](memory.md) stores scoped decisions and evidence locally.
Its six MCP tools provide keyword/hybrid recall and versioned updates.
Memory does not grant authorization or change task readiness.
