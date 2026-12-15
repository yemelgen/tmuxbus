# tmuxbus

A local MCP message bus for agents running in tmux. Each workspace is a tmux
session with its own agents, inboxes, and tasks. SQLite keeps messages and task
history across restarts; tmux sends short notices when an inbox needs attention.

## Get started

Requires Python 3.12+, uv, and tmux 3.2+ on macOS or Linux. Run these commands
from your tmuxbus checkout, wherever you put it:

```sh
uv sync --group dev
cp -n env.template .env
./manage.sh init
./start-mcp.sh
```

Run `./manage.sh mcp setup` to configure supported clients and registered account
profiles at user scope; add `--dry-run` to preview the targets.

Clients connect to `http://127.0.0.1:8767/mcp`. All clients use the same HTTP
server. See [Connecting clients](docs/connecting.md) for setup and authentication.

Launchers use the checkout's `.venv` and `.env`, including through symlinks.
There is no package build. See [Configuration](docs/configuration.md) for paths,
environment variables, and defaults.

## Commands from any directory

Optionally add these links from the checkout root. Choose a directory on your
PATH; this example uses `~/.local/bin`:

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/manage.sh" "$HOME/.local/bin/tmuxbus"
ln -s "$PWD/start-mcp.sh" "$HOME/.local/bin/start-tmuxbus"
ln -s "$PWD/agent.sh" "$HOME/.local/bin/agent"
```

The examples below use those command names. You can also invoke the scripts
by their actual paths. See the [CLI guide](docs/cli.md) for commands.

## Workspaces and teams

Copy [examples/workspace.toml](examples/workspace.toml) into your project's root
as `tmuxbus.toml`. Set its name, directories, and commands, then run from that
project:

```sh
tmuxbus workspace open
tmuxbus workspace start --dry-run
tmuxbus workspace start
```

`workspace open` creates or attaches to the workspace. `workspace start` launches its configured
agents in new windows. [examples/team.toml](examples/team.toml) shows a larger
team with backend and frontend workers, QA, review, monitoring, and a researcher.
Adapt its directories and prompt files before starting it.

Project definitions stay in their project; global config holds personal defaults
such as `local`. No personal services start automatically. See
[Workspaces](docs/workspaces.md) for discovery and team settings.

## Start an agent in your current pane

Inside tmux, `agent` keeps the current pane and session. A named header in your
project's `AGENTS.md` supplies defaults:

```markdown
---
name: my-project
role: maintainer
scope: Maintain this project
command: claude
---
```

```sh
agent
agent -a work claude
agent -p backend-worker
agent -g -a second claude
```

The header gives the first launch the address `my-project-maintainer`.
`-p` selects a configured team member; `-g` launches a guest. Startup text comes
from a prompt file when one exists; `--no-prompt` disables it. See
[Agent profiles](docs/profiles.md) for accounts, flags, and guest behavior.

## Messages and tasks

Guests register an address through MCP. Pane agents use their launcher identity.
Every operation names a workspace:

```python
register_guest(workspace="my-project", name="researcher")
send_message(
    workspace="my-project",
    sender="researcher",
    recipient="my-project-coordinator",
    text="Findings are ready.",
    idempotency_key="findings-1",
)
read_messages(workspace="my-project", agent="researcher")
acknowledge_messages(workspace="my-project", agent="researcher", ids=[42])
```

Reading does not acknowledge. Messages to offline team members stay queued.
Message contents never become terminal input, and sender names do not grant
user approval. This is a single-owner service for trusted clients.

Guests without panes renew presence every 30 seconds and leave when finished;
the local guest launcher handles this automatically. Unused entries are cleaned
up while unread mail and active work keep their addresses. See
[Guest presence](docs/mcp-tools.md#guest-presence).

For direct interaction, check `read_agent_screen`, then use `send_keys` to navigate
menus, answer questions or press Enter. See [Terminal input](docs/mcp-tools.md#terminal-input)
for examples, delivery status and approval boundaries.

Tasks track stages, status, assignments, evidence, and questions. Dedicated
`per_task` researchers start a fresh Claude process for each assignment. Use
`tmuxbus task list` for progress, or see [Tasks](docs/tasks.md),
[MCP tools](docs/mcp-tools.md), and [Trusted delegation](docs/delegation.md).

Shared [agent memory](docs/memory.md) keeps project decisions and lessons with
evidence, revision history, and keyword search. Cross-project knowledge uses an
explicit shared scope. Optional local Qwen embeddings add semantic recall;
keyword search remains available without a model or external service.

## Development

See [Contributing](CONTRIBUTING.md), [Code style](docs/code-style.md), and
[Development](docs/development.md) for setup and checks.
[Architecture](docs/architecture.md) explains the delivery and trust contracts;
[Migration](docs/migration.md) covers older agent scripts.

MIT licensed. See [LICENSE.txt](LICENSE.txt).
