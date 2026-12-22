# Agent launcher and account profiles

Run `agent` (or `tmuxbus agent`) in the pane where you want the client.

| Option | Selects | Example |
| --- | --- | --- |
| `-p`, `--profile` | A team member in `tmuxbus.toml` | `agent -p worker` |
| `-a`, `--account` | A login for the chosen client | `agent -p worker -a work` |
| `-f`, `--file` | A startup prompt | `agent -n demo -f review.md claude` |

Pass `--dry-run` before the client command to check the address, directory,
account and prompt without launching.

## Account selection

The first available setting wins.

1. `-a NAME`. Use `-a default` to force the client's native account.
2. The selected workspace agent's `account`. A matching directory launch
   also uses this setting when it runs the same client.
3. The nearest named `AGENTS.md` header's `account`.
4. The client's native account.

Accounts belong to a client. `claude/work` and `codex/work` are separate.
A missing named account stops the launch.

## Current directory defaults

Put a header at the top of `AGENTS.md` to run `agent` from that directory
or a subdirectory.

```markdown
---
name: my-project
role: maintainer
scope: Maintain this project
command: claude
---
```

Running `agent` now registers `my-project-maintainer`. The launcher reads single-line fields
from the nearest header with a `name`. You can add `account: work`. The
`command` field accepts quoted arguments without shell expansion.

- Addresses follow `name-role`. The role defaults to `coder`, the scope
  describes the current directory and the command defaults to `claude`.
- Override the name, role or scope with `-n`, `-r` or `-s`. Pass a command
  last. `-n` resets the role to `coder` unless you pass `-r`. With no header,
  `-r` or `-s` alone uses the directory name.
- Repeated directory launches get `-2`, `-3` and so on, skipping reserved
  and occupied addresses. Exit the current agent before reusing its pane.

### Share an address with a workspace agent

For the header above, set `name = "my-project"` and `role = "maintainer"`
in the workspace agent and point its `directory` at the folder containing
that header. Both launchers use `my-project-maintainer`. This works for
persistent agents, including from a subdirectory that inherits the header.

- `agent -a work` uses the shared address if free. It keeps the current
  directory, header defaults and launch flags. An extra pane gets a suffix.
- `tmuxbus workspace start my-project-maintainer` skips an occupied address.
  `agent -p my-project-maintainer` requires the exact address to be free.
  Both use the configured launch settings.

Guests, explicit `-n` or `-r` overrides and headers in other directories cannot
claim a team's address. Configured guests and `per_task` workers stay reserved.

## Headerless workspace agents

With no named header or identity overrides, `agent` looks for a team entry
in the current directory, then in each parent. The nearest match wins.
If two agents share that directory, choose one with `agent -p worker`.

`-p` keeps the exact team address, directory, command, role and prompt.
You can override the account or disable the prompt. Other launch overrides
and `--guest` conflict with an explicit profile. An automatically selected
entry accepts a trailing command and `-f`.

## Storage and login

```sh
tmuxbus profile list
tmuxbus profile create claude work
tmuxbus profile login claude work
tmuxbus profile add codex work --path ~/.codex-work
tmuxbus mcp setup codex -a work
```

`create` makes a private directory and adds the MCP connection. Use `--path`
for a new location or `add` for an existing directory. `login` opens the
client's own sign-in flow. SQLite stores profile metadata. Clients manage
credentials.

`tmuxbus profile remove codex work` unregisters the account and prints its
path. Files, login state and running agents stay intact. Use `add` to restore
the registration. Removal works even if the directory is gone. The `default`
account cannot be removed.

| Client | How the child process selects an account |
| --- | --- |
| Claude | `CLAUDE_CONFIG_DIR` |
| Codex | `CODEX_HOME` and `--no-daemon` |
| OpenCode | Separate XDG config, data, state and cache directories with `--standalone`. Named accounts cannot use `--server`. |
| Antigravity (`agy`) | Native account only. Use `tmuxbus profile login agy default`. |

Additional profiles default to `~/.local/share/tmuxbus/profiles/CLIENT/ACCOUNT`.
Launches clear inherited account selectors. Named accounts also clear common
client token variables. Nested launches restore the original XDG paths and
share the same bus. See [Configuration](configuration.md).

## Roles, prompts, and guests

Directory launches look for `PROMPT.md` in the current directory, then beside
the named header. Team entries use their configured `prompt`. `-f FILE`
resolves from the current directory. Without a file, or with `--no-prompt`,
the launcher types nothing.

```sh
agent -g -w my-project codex
agent -g -n audit -f review.md claude
```

`-g` creates a guest outside the team, even in tmux. The default address is
`guest-<id>-researcher`. Use `-n` and `-r` to customize it. Guests skip
automatic prompts unless you specify `-f`.

In tmux, the current session determines the workspace. Outside tmux, choose
one with `-w`. The launcher manages [guest presence](mcp-tools.md#guest-presence)
while the client polls for mail. AGY uses `--prompt-interactive` for a guest
prompt outside tmux.
