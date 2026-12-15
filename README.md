# tmuxbus

tmuxbus is a local MCP server and CLI for agents in tmux. Each session has
a task board and an inbox for each agent. Send a message and the recipient
gets a short notice in their pane. If they're offline, the message waits
in SQLite.

## Get started

You'll need Python 3.12+, uv and tmux 3.2+ on macOS or Linux.
From the checkout, preview which client accounts tmuxbus will configure.
Skip `init` if you already have a global config.

```sh
uv sync --group dev
/bin/cp -n env.template .env
./manage.sh init
./manage.sh mcp setup --dry-run
```

Apply the changes and start the server in the foreground.

```sh
./manage.sh mcp setup
./start-mcp.sh
```

Leave this terminal open. Restart your clients and check that they can call
`list_workspaces`. They share one server at `http://127.0.0.1:8767/mcp`.
Use [authenticated access](docs/connecting.md#remote-access) for remote clients.
Everyone with access can read inboxes and send terminal input.

## Commands from any directory

In a second terminal, run these from the checkout if `~/.local/bin` is on
your `PATH`. You can also use the scripts by their full paths.

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/manage.sh" "$HOME/.local/bin/tmuxbus"
ln -s "$PWD/start-mcp.sh" "$HOME/.local/bin/start-tmuxbus"
ln -s "$PWD/agent.sh" "$HOME/.local/bin/agent"
```

## Workspaces and teams

Copy [examples/workspace.toml](examples/workspace.toml) to your project root
as `tmuxbus.toml`. It defines a Claude worker and a Codex reviewer. Adjust the
commands for your installed clients. From that project, preview the team,
start it in separate windows and attach.

```sh
tmuxbus workspace start --dry-run
tmuxbus workspace start
tmuxbus workspace open
```

## Start an agent in your current pane

For a single agent, run `agent -n demo claude` in an existing tmux pane.
It registers as `demo-coder`. Use `agent -p worker` for a configured member
that isn't already running.

## Messages and tasks

Use `send_message` for a note and `assign_task` to track who picked up the
work and what they found. Try [messaging between two guests](docs/cli.md#messages-guests-and-panes)
without a model login.

## Guides

| Task | Guide |
| --- | --- |
| Run commands or define a team | [CLI](docs/cli.md) · [Workspaces](docs/workspaces.md) |
| Set up clients and accounts | [Connections](docs/connecting.md) · [Profiles](docs/profiles.md) · [Environment](docs/configuration.md) |
| Send messages or keystrokes | [MCP tools](docs/mcp-tools.md) |
| Assign work or save decisions | [Tasks](docs/tasks.md) · [Delegation](docs/delegation.md) · [Memory](docs/memory.md) |
| Replace older scripts | [Migration](docs/migration.md) |

## Development

[Contributing](CONTRIBUTING.md) · [Architecture](docs/architecture.md) ·
[Code style](docs/code-style.md) · [Checks](docs/development.md#checks)

[MIT license](LICENSE.txt)
