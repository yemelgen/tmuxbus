# Contributing

Read [Code style](docs/code-style.md) and [Architecture](docs/architecture.md)
before changing code. [AGENTS.md](AGENTS.md) covers agent-specific guidance.

## Setup

You need Python 3.12+, uv, and tmux 3.2+ on macOS or Linux.

```sh
uv sync --group dev
```

Run from source; this project deliberately has no package build. For an IDE,
select `.venv/bin/python` and mark `fastmcp-app/` as the source root. Keep IDE
settings local.

To run the server, copy `env.template` to `.env` and follow the
[README](README.md). Tests use temporary configuration and need no login.

## Making a change

Start a focused branch from an up-to-date `main` in a clean checkout:

```sh
git switch main
git pull --ff-only
git switch -c fix/message-retry
```

If the checkout already has work in progress, preserve it. Use a separate
worktree when needed. Keep behavior changes, cleanup, and formatting focused
on the task. Update docs and examples when a public contract changes.

Use generic project names and placeholder credentials in examples. Personal
service commands, account data, inboxes, and generated files stay out of commits.

## Checking your work

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
bash -n manage.sh start-mcp.sh agent.sh
```

Run affected tests while working, then the full checks for code changes.
For a bug fix, show that the regression test fails without the fix. A doc-only
change needs accurate examples and working links, not new tests.

Tests must use disposable state and fake clients. Real tmux checks use a
separate socket and an empty config. Never use paid model requests as fixtures.
See [Development](docs/development.md) for details.

## Commits and pull requests

Use `type(scope): short imperative description` for commit subjects and PR
titles. Types include `feat`, `fix`, `refactor`, `perf`, `docs`, `test`, `build`,
`ci`, `chore`, and `revert`. Pick the affected subsystem, such as `messaging`,
`tasks`, `agents`, `profiles`, `tmux`, or `repo`.

```text
fix(messaging): preserve pending notices after restart
docs(workspaces): explain project discovery
```

Explain why in the commit body when the subject is not enough. For a breaking
change, use `type(scope)!:` and describe the incompatibility and migration.

Review the diff and stage only intended files. When submitting a PR, use the
[template](.github/pull_request_template.md): explain the behavior change and
give actual test evidence. Mention remaining gaps; check only verified items.
The owner reviews and merges. Repository guidance does not itself authorize
an agent to push, publish, merge, or deploy.
