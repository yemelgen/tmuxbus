# Development

See [Contributing](../CONTRIBUTING.md) for setup and workflow,
[Code style](code-style.md) for conventions, and
[Architecture](architecture.md) for module responsibilities.

## Layout

Application code lives in `fastmcp-app/`, organized into `tools/`, `services/`,
`repositories/`, `models/`, `adapters/`, `db/`, and `utils/`. MCP input schemas
live in `tools/schemas.py`; database initialization lives in `db/migrations.py`.
Configuration, logging, defaults, and shared definitions stay at the source root.
Tests, docs, and examples stay at the repository root. Launchers invoke
`cli.py` directly, and managed child launch paths keep using that same entry point.
`tool.uv.package = false` disables package builds, and pytest adds
`fastmcp-app/` to its import path.

`tests/` is a package mirroring the application layers:

| Path | Covers |
|---|---|
| Root test modules | Configuration, environment, logging, and architecture guards |
| `tests/commands/` | CLI arguments, dispatch, and MCP setup |
| `tests/services/` | Agent, workspace, messaging, task, and memory workflows |
| `tests/repositories/` | Durable SQLite indexing jobs and publication |
| `tests/adapters/` | tmux, native client configuration, and the embedding runtime |
| `tests/tools/` | MCP handlers, tool contracts, and authentication |
| `tests/utils/` | JSONC edits and TOML serialization |
| `tests/integration/` | Subprocess launchers, HTTP startup, and disposable tmux sessions |
| `tests/harness/` | Shared doubles and helpers, without test cases |

Shared scenario fixtures live in `tests/conftest.py`. Import doubles from their
concrete harness modules, such as `tests.harness.tmux`. `tests/paths.py` supplies
repository paths for subprocess checks, independent of test nesting.

## Checks

Run from the checkout root:

```sh
uv sync --group dev
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
bash -n manage.sh start-mcp.sh agent.sh
```

For a focused run, pass a test file, for example
`uv run pytest -q tests/services/test_messages.py`. A layer can be run with
`uv run pytest -q tests/tools`; real process checks with
`uv run pytest -q tests/integration`. The full suite includes every folder.

Mypy runs in strict mode across the application and tests. Shared typed doubles
live in `tests/harness/`; they never attach to a real tmux session.
Architecture checks enforce dependency direction and keep SQL in repositories
and database modules.

The suite covers SQLite persistence, concurrent retries, workspace isolation,
acknowledgment, guarded notices, project discovery, profiles, tasks, and fresh
research processes. It also checks FastMCP tools, HTTP authentication, and
launchers from other directories and chained symlinks with spaces.
Terminal input tests cover literal text, named keys, partial delivery, pane
changes, dialog checks, and a disposable real tmux receiver.
Guest presence tests cover lease migration/expiry, automatic launcher heartbeats,
safe cleanup, and races between delivery, assignments, and departure.
Memory checks cover scoped recall, immutable evidence, retries after edits,
concurrent writes, archives, graph boundaries, index rebuilds, rollback, bounded
pages, missing FTS5, and MCP round trips. They need no model or network access.
Use `uv sync --group dev --extra memory` to include sqlite-vec integration
checks. Semantic tests use fake embeddings; native Qwen can be checked manually
with a disposable database. Tests cover model changes, expired claims, slow
inference heartbeats, backoff, multi-chunk retrieval, and runtime shutdown.

Tests use temporary databases, profiles, and fake clients. The real tmux worker
check uses a disposable socket and an empty config; it skips if tmux is missing.
Socket and localhost HTTP tests need an environment that permits those
connections. No test should use real inboxes, personal services, or paid model
requests.

## Terminal checks

Use a disposable tmux socket and `-f /dev/null`. Pass the socket explicitly to
every tmux and tmuxbus command. Clean up only the server and files you create.

Check repeated workspace creation, same-named agents in separate workspaces,
registration cleanup, copy mode, approval prompts, prompt delivery, and explicit
acknowledgment. Fake clients cover automation; native client behavior can use a
localhost mock provider without model charges.

## HTTP and remote checks

Use a separate localhost port and temporary state. Verify missing and incorrect
tokens fail, then check discovery and a guest send/read/ack round trip. Restart
that test daemon and confirm pending messages survive.

An external bridge is a separate manual check. Keep its authentication intact;
do not restart the owner's daemon or change live sessions as a test fixture.
See [Connecting clients](connecting.md).
