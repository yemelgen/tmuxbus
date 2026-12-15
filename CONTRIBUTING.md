# Contributing

Read [Code style](docs/code-style.md) and [Architecture](docs/architecture.md)
before changing code. [AGENTS.md](AGENTS.md) covers agent assignments.

## Setup

Use Python 3.12+, uv and tmux 3.2+ on macOS or Linux.

```sh
uv sync --group dev
```

Run from source. In your editor, choose `.venv/bin/python` and set
`fastmcp-app/` as the source root. Tests need no login. To run the server,
follow the [README](README.md#get-started).

## Making a change

Start a focused branch from an up-to-date `main`. Preserve existing work.
Use a separate worktree if needed.

- Keep unrelated formatting and cleanup out of the diff.
- Update guides, examples and tool descriptions when behavior changes.
- Use generic names and placeholders. Exclude credentials, personal service
  commands, inboxes, IDE settings and generated files.

## Checking your work

For a bug fix, reproduce the failure with a test first. Run affected tests
as you work and the [full checks](docs/development.md#checks) before
submitting code. For documentation alone, check links and examples.

## Commits and pull requests

Use `type(scope): short imperative description` for commit subjects and PR titles.

```text
fix(messaging): preserve pending notices after restart
docs(workspaces): explain project discovery
```

Choose the affected subsystem and a type such as `feat`, `fix`, `refactor`,
`perf`, `docs`, `test`, `build`, `ci`, `chore` or `revert`. For breaking changes,
use `type(scope)!:` and explain how to migrate.

Review the diff and stage only intended files. Use the
[PR template](.github/pull_request_template.md) to explain why the change
matters, what you verified and any gaps. The owner reviews and merges.
Agents need authorization to publish, merge or deploy.
