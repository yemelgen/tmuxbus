# Command line

Use `./manage.sh` from the checkout, or `tmuxbus` through a PATH link.
`./agent.sh` is a shortcut for `./manage.sh agent`.

```sh
tmuxbus workspace list
tmuxbus workspace open -w my-project
tmuxbus workspace start -w my-project --dry-run
tmuxbus workspace start backend-worker -w my-project
tmuxbus workspace agents -w my-project
tmuxbus task list -w my-project --status active --assignee backend-worker
tmuxbus task show TASK-123 -w my-project
```

`--config FILE`, `--state-dir DIR`, and `--socket PATH` work before the command,
between command levels, or after its arguments. Repeated options use the last
explicit value. For workspace and task commands, `-w/--workspace` overrides
project discovery; without either, the workspace is `local`.

```sh
tmuxbus --config /path/to/tmuxbus.toml workspace start --dry-run
tmuxbus workspace start --config /path/to/tmuxbus.toml --dry-run
```

## Messages, guests, and panes

These operations require an explicit workspace because addresses can repeat
across projects. Retrying notifications without `-w` checks all workspaces.

```sh
tmuxbus guest register researcher -w my-project
tmuxbus guest heartbeat researcher -w my-project
tmuxbus message send researcher backend-worker "Findings are ready" -w my-project --idempotency-key findings-1
tmuxbus message inbox backend-worker -w my-project --after-id 0 --limit 20
tmuxbus message ack backend-worker 42 -w my-project
tmuxbus message retry -w my-project
tmuxbus guest leave researcher -w my-project
tmuxbus pane screen backend-worker -w my-project --lines 80
tmuxbus pane send-keys backend-worker -w my-project --key k --key l
tmuxbus pane send-keys backend-worker -w my-project --key Enter
tmuxbus pane send-keys backend-worker -w my-project --text "Use the test database." --key Enter
```

Reading does not acknowledge messages. Use `--text`, repeat `--key`, or combine
them. [Terminal input](mcp-tools.md#terminal-input) works independently of
the program's prompt wording.

## Launching clients and configuring accounts

```sh
agent -a work claude --model opus
agent -g -w my-project codex
tmuxbus profile list
tmuxbus profile create claude work
tmuxbus profile add codex work --path ~/.codex-work
tmuxbus profile remove codex work
tmuxbus profile login claude work
tmuxbus mcp setup --dry-run
tmuxbus mcp setup codex -a work
```

Put tmuxbus options before the client command. Arguments after `claude`,
`codex`, or another executable belong to that client, including options that
share a tmuxbus name. An optional `--` marks the command boundary explicitly.
`-n` selects the agent name; use `--dry-run` to preview a launch.
See [Profiles](profiles.md) and [Connecting clients](connecting.md).

## Output

Noninteractive commands return JSON on stdout; diagnostics go to stderr.
`init` returns `{"path": "...", "created": true}`. Interactive client launches,
login, and workspace attachment keep their native terminal behavior.
Parser usage errors exit with code 2; operation failures exit with 1.

