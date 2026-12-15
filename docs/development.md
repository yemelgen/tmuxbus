# Development

Follow [Contributing](../CONTRIBUTING.md) for setup and [Code style](code-style.md)
for conventions. Run checks from the repository root.

## Checks

```sh
uv sync --group dev --extra memory
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
for script in manage.sh start-mcp.sh agent.sh; do bash -n "$script"; done
```

The `memory` extra includes the pinned SQLite vector extension. You can
omit it for ordinary development. Mypy checks application and test code
in strict mode. Pytest adds `fastmcp-app/` to the import path.

For a shorter run, pass a file or directory.

```sh
uv run pytest -q tests/services/test_messages.py
uv run pytest -q tests/tools
uv run pytest -q tests/integration
```

## Layout

`tests/` mirrors the [application layers](architecture.md#layers).
Root modules cover configuration, environment, logging and architecture.

| Location | Put here |
| --- | --- |
| `tests/conftest.py` | Shared fixtures using `tmp_path` |
| `tests/harness/` | Typed doubles and helpers |
| `tests/paths.py` | Repository paths for subprocess tests |
| `tests/integration/` | Real processes, HTTP and disposable tmux sessions |

Use temporary databases, profiles and fake clients. Keep real inboxes,
personal services, login state and paid model requests out of tests.

## Terminal checks

Use a disposable socket and an empty tmux config (`-f /dev/null`). Pass
`-S PATH` to tmux and `--socket PATH` to tmuxbus on every call. Clean up
only the server and files you created. Tests skip tmux if it is missing.

Check launchers from another directory and through chained symlinks with
spaces. Verify session isolation, registration cleanup, literal text,
standalone keys, copy mode, partial delivery and automatic notice deferral.
For a native client, use a localhost mock provider.

## HTTP and remote checks

Socket tests need local connections. Run a test server on a separate
loopback port. Check missing and incorrect tokens, tool discovery and
guest send, read and acknowledgment. Restart the test server with a
pending message and verify it survives.

Test an [external bridge](connecting.md#remote-access) separately. Keep
authentication in place and leave the owner's daemon and sessions alone.

## Memory checks

Use fake embeddings for scope isolation, ranking, retries, concurrent edits,
archives and links. Include stale revisions, model changes, expired claims,
backoff and shutdown. Verify that keyword search survives missing vector
support and that the bus still works without FTS5. For a manual
[Qwen check](memory.md#model-changes-and-verification), use a disposable database.
