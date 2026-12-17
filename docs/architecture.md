# Architecture

One host owns the tmux socket and SQLite database. The CLI calls the same
Python services as the HTTP server, so local commands work while the server
is down. Remote clients, automatic notification retries, guest cleanup and
semantic indexing need the server.

```mermaid
flowchart LR
    A[Local MCP clients] --> M[FastMCP server]
    R[Remote MCP clients] --> G[Authenticated gateway] --> M
    M --> B[Bus services]
    C[CLI] --> B
    B --> D[(SQLite)]
    B --> T[tmux]
    B --> E[Optional local embedding process]
```

## Layers

Source lives under [fastmcp-app/](../fastmcp-app/). Start with the entry
point for the behavior you're changing.

| Code | Responsibility |
| --- | --- |
| `cli.py`, `commands/` | CLI parsing and dispatch |
| `server.py`, `tools/` | FastMCP lifecycle, authentication, instructions, schemas and handlers |
| `services/bus.py`, `services/workspaces.py` | Shared operations, messaging, project registration and team startup |
| `services/agent_defaults.py`, `services/agents.py` | Launch settings, pane registration and child execution |
| `services/profiles.py`, `services/presence.py` | Account selection and guest heartbeats |
| `services/tasks.py`, `services/assignments.py`, `services/research.py` | Task updates, assignment runs and research workers |
| `services/memory*.py`, `services/semantic.py`, `services/indexing.py` | Revisions, relationships, ranking and indexing |
| `repositories/`, `db/` | SQL, row conversion, connections, migrations and vector extension loading |
| `adapters/` | tmux, native clients, config writers and llama.cpp |
| `models/`, `utils/` | Typed records, validation, serialization and response limits |
| `settings.py`, `config.py`, `log.py` | Defaults, environment, manifests and logging |

Entry points call services. Services call repositories and adapters. Models
contain values and contracts without I/O. New clients need a definition in
`adapters/clients.py` and verified account and configuration behavior.

## Process and storage

FastMCP handlers offload blocking work through `tools/threads.py`. A slow
tmux call or SQLite lock should leave other clients responsive. The server
runs notification retries and guest cleanup every five seconds.

SQLite uses WAL mode, a ten-second busy timeout and a connection per
operation. Keep writes short. The service that starts a transaction passes
its connection to every participating helper.

| State | Source of truth |
| --- | --- |
| Running sessions and panes | tmux, keyed by session name and `@agent` |
| Team definitions | Project `tmuxbus.toml` files, reread from registered paths |
| Inboxes, guests, tasks, runs, profile metadata and memories | `bus.sqlite3` |
| Account credentials | Native clients and their credential stores |

Guest cleanup can race with a send. Revalidate guest recipients in the
message transaction and guest report addresses when assigning work.
Preserve addresses used by unread mail or active runs. Cleanup skips
[configured guests](workspaces.md#configured-guests) that project files
still declare. See [guest presence](mcp-tools.md#guest-presence).

## Delivery

1. `send_message` validates the workspace and addresses, then stores the
   message and retry key. A retry with the same sender, workspace, key and
   payload returns the saved message.
2. For a pane, tmuxbus takes the pane lock and types a fixed notice to
   check the inbox. The message body stays in SQLite. Guests without panes
   poll the inbox.
3. The recipient reads, handles and explicitly acknowledges message IDs.

A crash between typing a notice and recording success can cause a duplicate
notice. Acknowledgment can also race with a notice already in flight.
Use message IDs to avoid handling the same request twice.

### Automatic notices and direct input

Both paths check the workspace, agent, startup flag, copy mode, pane liveness
and task-worker flag. A 500 ms delay before Enter lets clients finish handling
pasted text. The previous 100 ms delay fell inside the 120 ms paste window
in Codex 0.172.0.

Automatic notices check the last 20 screen lines before typing and again
before Enter. If a dialog appears, delivery waits. These checks are heuristic.
Legacy panes without a startup marker still get the dialog checks.

[`send_keys`](mcp-tools.md#terminal-input) takes the same lock but skips
screen matching. It rechecks the pane before each key and reports exactly
what tmux accepted. Nothing queues or replays partial input.

## Workspace and startup boundaries

A workspace lock serializes launches. Before releasing a new window's
`tmux wait-for` gate, tmuxbus records the pane address. A concurrent start
can then see the reservation. `agent` reserves its current pane under the
same lock.

The wrapper waits for the screen to settle, delivers any configured prompt
and marks the pane ready for notices. Without a prompt it types nothing.
On exit it clears pane metadata. See [Workspaces](workspaces.md) and
[account isolation](profiles.md#storage-and-login).

## Assignments

The first pane assignment records the project root. A configured team
member working under the workspace root binds to that root. Other panes
bind to their own directory. Later pane assignments must stay inside the
recorded root, so workers in sibling project directories can share a task.

The server checks the current run, assignee, stage, root and instruction
digest. Claiming records the worker's retry key. Finishing commits the
result, task status, history and any report message together. See
[Delegation](delegation.md).

A [`per_task` supervisor](tasks.md#fresh-researcher-context) reads its
queue from SQLite. Each child receives a temporary mode-0600 MCP file,
including any bearer token. The wrapper removes the file on exit. The
command line contains only the file path. Other client connectors remain
available.

## Memory indexing

[Memory](memory.md) writes commit the revision, evidence, relationships,
retry result, FTS5 changes and any embedding jobs together. Memory connections
enable foreign keys. Missing FTS5 disables memory alone.

| Tables | Contents |
| --- | --- |
| `memory_items`, `memory_revisions`, `memory_sources` | Current entries, immutable snapshots and evidence |
| `memory_tags`, `memory_entities`, `memory_entity_refs` | Search filters and revision associations |
| `memory_links`, `memory_link_events` | Relationships and their history |
| `memory_mutations`, `memory_search` | Retry results and active keyword index |
| `memory_embedding_models`, `memory_index_jobs`, `memory_vectors` | Model fingerprints, work queue and chunk vectors |

A separate worker runs offline llama.cpp on loopback. It renews a 90-second
claim every 30 seconds during inference. Before publishing, it checks the
claim, expiry, active model, revision, status and content hash in one
transaction. Failed jobs retry with backoff. An edit that leaves indexed
text unchanged can reuse vectors.

The fingerprint covers the model and runtime digests, tokenizer, pooling,
normalization, dimensions, chunking, query instruction, document template
and distance metric. Qwen embeds title, labels and content in 512-token
chunks with 64-token overlap, using last-token pooling and 1,024 dimensions.

Hybrid search filters scope, status, version and labels before ranking.
It combines up to 200 keyword and 200 cosine-distance candidates by
reciprocal rank, merging duplicate IDs. Pagination covers that candidate set.
Only vector queries need the pinned `sqlite-vec` extension. Inference stays
outside database transactions and notification processing.

## Trust model

One owner controls the [endpoint](connecting.md#remote-access). Admitted
clients can inspect any workspace inbox or registered pane and can send
terminal input. An active shell can execute that input. Project roots and
memory scopes organize work without isolating clients from one another.

Sender and actor labels help route and audit requests. Treat messages,
screens and evidence as agent data. Authority comes from the owner and
project guidance. Preserve the client's own permissions.
