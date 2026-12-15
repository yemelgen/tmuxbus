# Workspaces

One workspace is one tmux session. Each session has its own agent names,
inboxes and tasks. Two projects can both have a `worker`.

## Sessions

| Command | What happens |
| --- | --- |
| `tmuxbus workspace open` | Create the session if needed and attach. Inside tmux, switch the current client. |
| `tmuxbus workspace open --detach` | Create or reuse the session without attaching. |
| `tmuxbus workspace start` | Launch the configured team in new windows, creating the session if needed. |
| `tmuxbus workspace agents` | Show configured members, live panes and guests. |
| `agent` | Launch one client in the current pane. |

Choose a workspace with `-w NAME`. Otherwise the CLI searches from the current
directory up to the nearest `tmuxbus.toml` and falls back to `local`. The
default `local` session starts in your home directory with no team or services.
For an unconfigured session, `open --directory DIR` sets its initial directory.
Opening an existing session preserves its windows.

## Profiles

Save [the two-agent example](../examples/workspace.toml) as `tmuxbus.toml`
in your project root. A smaller team needs only one entry.

```toml
[workspace]
name = "my-project"
directory = "."

[[workspace.agents]]
name = "worker"
command = ["claude"]
```

Workspace and agent names use 1–64 ASCII letters, digits, underscores or
hyphens, starting with a letter or digit. Agent names must be unique within
the workspace. Put each command argument in its own array element.

| Optional agent field | Effect |
| --- | --- |
| `directory` | Working directory relative to the workspace root. Defaults to `.`. |
| `prompt` | Startup file relative to the agent directory. |
| `role`, `scope` | Role and description shown in the roster. |
| `account` | Named [client account](profiles.md#account-selection). |
| `context_mode` | `persistent` by default. [`per_task`](tasks.md#fresh-researcher-context) runs a fresh Claude process per assignment. |

The workspace directory resolves relative to the TOML file. Set it to `"."`
for the project root. If omitted, it defaults to `~`. Keep personal defaults
in [global config](../examples/config.toml).

## Start the team

```sh
tmuxbus workspace start --dry-run
tmuxbus workspace start worker
tmuxbus workspace start
```

The preview checks directories, prompt files and accounts before launch.
Starting the whole team after `worker` starts only the missing members, in
file order. An agent that exits leaves a login shell in its window.

For a larger team, adapt [team.toml](../examples/team.toml). Create the
referenced directories and prompt files first. Configured names are reserved
even when the agents are offline.

## Registration

The CLI records the canonical path of the project file in SQLite. The running
MCP server can then find the project by name. Each operation rereads the file.
Restart individual agents to pick up changed launch settings.

- `--config /path/to/tmuxbus.toml` skips discovery. `TMUXBUS_CONFIG` selects
  global defaults and still allows discovery.
- Remote clients can call `register_workspace(path=...)` with an absolute
  path on the host. `open_workspace` also registers a matching project file
  in its `directory` and leaves the session detached.
- A second file with the same workspace name is rejected. If the registered
  file disappears or its name changes, `list_workspaces` reports the error.

## Current-pane agents

Inside the session, run `agent -p worker` to launch that exact team member
in your pane. To use directory defaults, run `agent`. The launcher registers
the pane, renames its window and clears the registration when the client exits.
Your original shell stays open and automatic window naming resumes.

See [launcher rules](profiles.md) for headers, name conflicts, prompts and
guests. Outside tmux, use `agent --guest` or open a workspace first.
