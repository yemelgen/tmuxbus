# Code style

Keep code easy to read and small enough to maintain.
See [Contributing](../CONTRIBUTING.md) for the
workflow and [Architecture](architecture.md) for module responsibilities.

## Formatting and layout

Ruff handles formatting and imports. Use 100-character lines, four spaces,
double quotes, and Python 3.12+ syntax. Wrap prose naturally; do not stretch
comments or docstrings to fill the limit.

Organize `fastmcp-app/` by layer: `tools/` for MCP presentation, `commands/`
for CLI arguments and help, `services/`
for workflows, `repositories/` for record queries, `models/` for typed values,
and `adapters/` for external systems. SQLite connections and migrations live
in `db/`; validation and response helpers live in `utils/`. Configuration,
logging, defaults, entry points, and shared definitions stay at the source root.
Keep tests under root `tests/`, grouped by the application layer they cover;
real process and protocol checks belong in `tests/integration/`. Keep package
initializers lightweight, with explicit imports from concrete modules.
Do not add a package build, nested `src/`, or `from __future__ import annotations`.
Keep constants and record types near the top, related functions together,
and helpers near their callers. Prefer a clear reading order over moving
working code to satisfy a rigid ordering rule.

## Names and types

Use concrete names and a leading underscore for implementation details.
Annotate function parameters and return values, including tests and helpers;
omit `self` and `cls`. Give fixtures concrete types such as `Path`, `Bus`, and
`pytest.MonkeyPatch`. Prefer built-in collections and `T | None`. Ruff checks
annotations, and `uv run mypy` checks application and test code in strict mode.

Use concrete record types when their shape is stable. `JsonObject` describes
payloads whose fields vary by operation; keep that dynamic boundary explicit.
`models/` defines persisted record shapes and value objects;
persistence helpers convert SQLite rows and snapshots into those models.
Keep MCP input validation in `tools/schemas.py`.
`Any` also fits callbacks that deliberately accept malformed or patched test
inputs. Do not add blanket type ignores to make a check pass.

Name boolean values as clear predicates, such as `is_ready` or `has_messages`.
Action flags keep their verbs, such as `include_acknowledged`. Timestamps
normally end in `_at`; durations state their units, such as `wait_seconds`.
Keep existing database, CLI, environment, and MCP field names compatible.

## Comments and docstrings

Names should explain ordinary code. Add comments for constraints or traps the
code cannot explain; put change history in commits. Use a short docstring when
the name and signature need help. Add detail only for a meaningful contract.

MCP descriptions are client documentation. Keep identity, retry, acknowledgment,
approval, and task handoff rules explicit even when that needs more text.
Use plain English in documentation and messages. Preserve Unicode where it
is part of a terminal protocol or something the parser must recognize.

## Errors and logging

Catch an exception when you can recover, record failure state, or translate it
into an actionable `BusError`. Otherwise let it propagate. Use `finally` for
cleanup. Log a failure where it is handled; avoid logging and re-raising the
same error through every layer.

Use `logging.getLogger(__name__)` in each module that logs. Add workspace,
agent, task, or run context when useful. Keep CLI JSON on stdout and operational
logs on stderr. Never log credentials or client login state.

## Boundaries

CLI and MCP entry points call the shared service layer. Keep FastMCP parameter
schemas in `tools/schemas.py` and tool handlers in their `tools/` domain modules.
Services coordinate workflows through repositories and adapters. Neither imports
services or tools, and models perform no I/O. Keep SQL in `repositories/` and
`db/`, with schema changes in `db/migrations.py`. Services own task and memory
transactions; repository helpers reuse their connection when records, history,
and messages must commit together.
Terminal operations belong in `adapters/tmux.py`. Keep subprocess arguments as lists;
quote carefully where a tmux command requires shell text.

Preserve save-before-notify delivery, explicit acknowledgment, retry keys,
exact assignment claims, and guarded terminal input. Sender labels route work;
they do not grant user approval. See [Architecture](architecture.md).

## Tests

Test observable behavior and meaningful failure cases. Use `tmp_path`, shared
fixtures, and fake collaborators; name local fixture variants distinctly.
Parametrize cases that differ only in data, with readable IDs. Keep cases
with different assertions separate.

Keep reusable doubles and helpers in `tests/harness/`, with scenario fixtures
in `tests/conftest.py`. Import helpers through their package-qualified module,
such as `tests.harness.embeddings`; test packages must not shadow application
packages. Give local fixture variants distinct names. Test imports belong at
module scope; application entry points may defer imports until their command
needs a dependency.

A regression test must fail without the fix. Patch where a name is looked up.
Exercise deferred imports and subprocess entry points when moving modules;
successful imports alone do not prove the launchers work.

Do not add tests that repeat the implementation or merely restate a doc edit.
See [Development](development.md) for safe integration checks.
