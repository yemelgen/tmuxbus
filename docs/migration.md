# Migrating existing agent scripts

tmuxbus leaves existing sessions, dotfiles, prompts and `~/.agent-bus/`
inboxes alone. Drain old inboxes with the old tools before switching.

## Default workspace

The default session is `local`. To keep the windows of an existing session,
rename it **before** creating `local`. First check that the name is free.

```sh
tmux list-sessions
tmux rename-session -t '=old-session' local
```

To create or attach to `local` instead, run `tmux new -As local`.

The optional [services hook](../examples/local-services.tmux.conf) runs
only when tmux creates `local`. Before installing it, set up the
[PATH links](../README.md#commands-from-any-directory) and replace the
placeholder service. Reattaching or reloading the config won't rerun it.

## Project teams

Copy [team.toml](../examples/team.toml) to the project root as `tmuxbus.toml`.
Adjust names, directories, commands and prompt paths. Keep personal defaults
in the global config. From the project root, check the plan.

```sh
tmuxbus workspace start --dry-run
```

Existing agents stay in their sessions. Avoid starting duplicate workers.
Use `agent` in the current pane or `tmuxbus workspace start my-project-reviewer`
for a new window. See [Workspaces](workspaces.md).

## Messaging and tasks

[Connect the client](connecting.md) and update hardcoded prompt instructions.
Existing tagged panes can reuse their registration.

| Old command | MCP replacement |
| --- | --- |
| `agent-list` | `list_agents` |
| `agent-send` | `send_message` with a registered sender |
| `agent-read` | `read_messages`, then `acknowledge_messages` after handling |

Include the workspace in each call. [Guest clients](mcp-tools.md#guest-presence)
need their own address. Messages carry information. Assign work through
[the task board](tasks.md) within the project's delegation rules.
