# Migrating existing agent scripts

Starting tmuxbus does not change dotfiles, running sessions, prompt files, or
old inboxes. Make each migration explicitly.

## Default workspace

The default workspace is `local`. If your terminal or shell starts a differently
named session, update that target when you are ready. For example:

```sh
tmux new -As local
```

To preserve an existing session's windows, rename it only when the destination
does not already exist:

```sh
tmux rename-session -t '=old-session' local
```

The optional [local services hook](../examples/local-services.tmux.conf) runs
only when a new `local` session is created. It starts `start-tmuxbus`, opens a
placeholder service pane, and creates a shell window. Install the optional
[PATH links](../README.md#commands-from-any-directory) and replace the placeholder
before using it. Reloading the config or attaching again does not rerun the hook.
It is never installed automatically.

## Project teams

Use [examples/team.toml](../examples/team.toml) as a starting point for a
project-local `tmuxbus.toml`. Change its workspace name, directories, commands,
and prompt paths. The coordinator is last; the researcher uses fresh-context
assignments. Keep personal defaults in global config.

From your project, with the optional PATH links installed:

```sh
tmuxbus workspace start --dry-run
tmuxbus workspace open
tmuxbus workspace start
```

Start a subset with `tmuxbus workspace start my-project-reviewer -w my-project`.
Existing agents stay in their original sessions; arrange their shutdown or
relocation before starting replacements.

## Messaging and tasks

Update old prompt instructions to use MCP:

- `agent-list` becomes `list_agents(workspace=...)`.
- `agent-send` becomes `send_message`; register guests first.
- `agent-read` becomes `read_messages`, followed by explicit acknowledgment.

Use the workspace in every call. Preserve existing delegation limits: messages
come from agents and cannot supply user approval. Pane agents reuse their
launcher registration; they do not need another guest mailbox.

Old `~/.agent-bus/` inboxes are not imported or deleted. Drain them with the
old tools before switching; the two stores are independent.

Use `agent.sh`, or its optional `agent` link, for current-pane launches.
`tmuxbus workspace start` opens team members in new windows. Legacy tagged panes remain
discoverable but need the MCP connection and updated instructions to read the
new inbox. See [Tasks](tasks.md) for assignments, reports, and spec handoffs.
