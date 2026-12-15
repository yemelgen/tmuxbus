# Command line

These examples use the [PATH links](../README.md#commands-from-any-directory).
You can replace `tmuxbus` with `./manage.sh` and `agent` with `./agent.sh`
in the checkout. Add `--help` at any level.

## Workspaces and tasks

Start the worker from the [example project](../examples/workspace.toml)
and attach to its session.

```sh
tmuxbus workspace list
tmuxbus workspace start --dry-run
tmuxbus workspace start worker
tmuxbus workspace agents
tmuxbus workspace open
```

`open` attaches unless you pass `--detach`. Workspace and task commands
use `-w NAME`, then the nearest project file, then `local`.

```sh
tmuxbus task list -w my-project --status active --assignee worker
tmuxbus task show TASK-123 -w my-project
```

The CLI reads tasks. Use [MCP](tasks.md) to create, assign or update them.

## Messages, guests, and panes

Try messaging with two guests. Use a new retry key for each new message.

```sh
tmuxbus guest register writer -w local
tmuxbus guest register reader -w local
tmuxbus message send writer reader "Review the draft" -w local --idempotency-key draft-1
tmuxbus message inbox reader -w local --after-id 0 --limit 20
```

After handling the message, replace `42` with its ID. Reading alone leaves
it in the inbox.

```sh
tmuxbus message ack reader 42 -w local
tmuxbus guest leave reader -w local
tmuxbus guest leave writer -w local
```

For longer sessions, renew each guest every 30 seconds with
`tmuxbus guest heartbeat NAME -w local`. These commands require `-w`
except `tmuxbus message retry`, which defaults to all workspaces.

Inspect a running agent's pane first. Send [text or keys](mcp-tools.md#terminal-input)
as needed.

```sh
tmuxbus pane screen worker -w my-project --lines 80
tmuxbus pane send-keys worker -w my-project --key k --key l
tmuxbus pane send-keys worker -w my-project --key Enter
tmuxbus pane send-keys worker -w my-project --text "Use the test database." --key Enter
```

## Launching clients and configuring accounts

```sh
tmuxbus profile list
tmuxbus mcp setup --dry-run
agent -p worker --dry-run
agent -g -w my-project codex
```

Put launcher flags before the client command, optionally separated by `--`.
The client gets the remaining arguments. See [Profiles](profiles.md) and
[Connections](connecting.md).

## Output

Noninteractive commands write JSON to stdout and diagnostics to stderr.
Usage errors exit with 2, operation failures with 1. Login, attachment and
interactive clients use the terminal.

`--config FILE`, `--state-dir DIR` and `--socket PATH` work at any command
level. The last explicit value wins. See [path rules](configuration.md#precedence-and-paths).

