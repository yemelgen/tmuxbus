# Code style

## Formatting and layout

Use Python 3.12+ syntax, four spaces, double quotes and a 100-character
line limit. Let Ruff handle formatting and imports. Wrap prose naturally.

Keep source in `fastmcp-app/` and tests in `tests/`. Run from source without
a package build or nested `src/`. Avoid `from __future__ import annotations`.
Keep package initializers small. Import from concrete modules. Group related
functions, with constants and record types near the top.

## Names and types

- Annotate parameters and returns, including tests and helpers. Omit `self`
  and `cls`. Use built-in collections, `T | None` and concrete fixture types
  such as `Path`, `Bus` and `pytest.MonkeyPatch`.
- Use typed records for stable shapes and `JsonObject` for variable payloads.
  Reserve `Any` for genuinely dynamic values such as malformed test inputs.
  Avoid blanket type ignores.
- Prefix internal names with `_`. Use predicates for booleans (`is_ready`),
  verbs for flags (`include_acknowledged`), `_at` for timestamps and units
  for durations (`wait_seconds`).
- Preserve existing CLI, MCP, environment and database field names.

## Comments and docstrings

Explain non-obvious constraints. Keep change history in commits.
MCP descriptions are client documentation. Spell out identity, retries,
acknowledgments, approvals and handoffs where relevant. Preserve Unicode
that a terminal or parser relies on.

## Errors and logging

Catch exceptions where you can recover, record failure or raise an
actionable `BusError`. Use `finally` for cleanup. Log once, where you
handle the error, with `logging.getLogger(__name__)`.

Include workspace, agent, task or run details when useful. Never log credentials
or login state. Write diagnostics to stderr and CLI result JSON to stdout.

## Boundaries

Follow the [layer map](architecture.md#layers). Keep MCP validation in
`tools/schemas.py` and handlers in their domain modules. Put SQL in
`repositories/` or `db/` and schema changes in `db/migrations.py`.
Pass the service's transaction connection to all participating helpers.

Keep terminal operations in `adapters/tmux.py`. Pass subprocess arguments
as lists. Quote arguments when tmux requires shell text.

## Tests

Test observable behavior and failure cases. Parametrize cases that differ
only in data and give them readable IDs. Use separate tests for different
assertions. Patch names where the code looks them up.

Import test helpers at module scope with package-qualified names such as
`tests.harness.tmux`. Avoid shadowing application packages or shared fixtures.
Application entry points may defer imports. Exercise the command that loads
them when moving code. See [Development](development.md) for safe fixtures.
