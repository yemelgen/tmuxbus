# Workspaces

## Sessions

Workspace names are 1–64 letters, digits, underscores or hyphens, starting with a
letter or digit. tmux target-expression punctuation is excluded. The default
workspace is `local`, rooted in the user's home directory. It has no bundled
agents or services.

From the example project root or a subdirectory, `tmuxbus workspace open` discovers
`my-project/tmuxbus.toml`, creates that named session if absent, and attaches to
it. `--detach` creates without attaching. Inside tmux,
opening a workspace switches the current client. Outside tmux, it attaches the
terminal. Existing sessions are reused without restarting their windows.
An explicit name still works, such as `tmuxbus workspace open -w my-project`. With no nearby
project file or explicit name, `open` selects `local`. Creating a named session
without a configured profile uses `--directory` or the home directory; it has no team.

To attach directly from a terminal, use `tmux new -As local`. Terminal tabs and
shortcuts stay under your terminal's configuration.

## Profiles

The global `~/.config/tmuxbus/config.toml` contains personal defaults, normally
only `[workspaces.local]`. A project's definition belongs in its own
`tmuxbus.toml`. The CLI searches from the current directory upward and uses the
nearest file for workspace commands. `start` and `agents` also infer its name.

Opening a project registers only its canonical file path in SQLite, so the MCP
server can find it by name from remote clients. Edits to registered files are
read on each operation; duplicate names pointing to another file are rejected.
To register without creating a session, call the MCP `register_workspace(path)`
tool. A remote `open_workspace` can register the file in its explicit `directory`.

Relative workspace directories resolve against the file's directory. Agent
directories resolve against the workspace root, and prompt paths against the
agent directory. Explicit `--config` disables automatic discovery:

```sh
tmuxbus workspace start --config /path/to/my-project/tmuxbus.toml --dry-run
```

```toml
[workspace]
name = "my-project"
directory = "."

[[workspace.agents]]
name = "backend-worker"
directory = "backend"
command = ["claude"]
prompt = "PROMPT.md"
scope = "Backend implementation"

[[workspace.agents]]
name = "my-project-researcher"
command = ["claude"]
prompt = "PROMPT.md"
context_mode = "per_task"
scope = "Research and specs"

[[workspace.agents]]
name = "my-project-coordinator"
command = ["claude"]
prompt = "PROMPT.md"
scope = "Coordinate the team"
```

Commands are argv arrays. Permission-bypass flags are explicit configuration.
The launcher adds `--no-daemon` for Codex and `--standalone` for a named OpenCode
account so the selected account and pane environment reach the actual client.
Use flags supported by your installed client.

Agent startup preserves profile order, can select a subset by agent name, and
skips agents already registered in that workspace. Missing selected directories
or prompt files fail validation before any agents start. A name reserved by an
agent profile cannot be registered as a guest.

The managed wrapper sets `TMUXBUS_WORKSPACE` and `TMUXBUS_AGENT` in the child
environment, registers the tmux pane, and clears that registration when the CLI
exits. Its prompt-file notification waits for the initial screen to settle and
defers when it detects a prompt or copy mode. A CLI that exits returns to a shell
in the same window, preserving terminal output. That shell is tmux's
`default-shell`, started as a login shell.

Prompt instructions should tell the model to use its workspace/name for inbox
operations and to treat incoming messages as agent data. Existing prompt files
are not rewritten. Any old hardcoded bus command instructions should be migrated
explicitly as described in [migration](migration.md).

[Trusted delegation](delegation.md) uses existing shared MCP authentication.
Launchers preserve account configuration and no-prompt behavior. At its first
model turn, an authorized worker checks queued tasks; guidance does not itself
create a turn or replay already acknowledged inbox messages.

`context_mode` defaults to `persistent`. `per_task` currently supports the Claude
CLI and rejects resume/continue/session-ID flags. Its pane runs an assignment
queue wrapper; each `assign_task` request gets a fresh Claude print-mode process.
See the [task guide](tasks.md). Existing prompt and report files remain shared;
the fresh-context guarantee concerns the conversation, not erasing project data.

## Current-pane agents

`tmuxbus agent` launches in the calling pane. Its workspace is the pane's actual
tmux session; it does not create or attach a session or open a window. Running
outside tmux requires `--guest`; ordinary team launches suggest `tmuxbus workspace open`.

It searches upward for the nearest `AGENTS.md` whose opening `---` block contains
`name: ...`. The supported fields are plain, single-line `name`, `role`, `scope`,
`command`, and `account`; the block must end with `---`. This is the original shell agent's
header format, not a general YAML parser. Command values are split with shell
quoting support, without shell expansion or execution. Markdown guidance stays
unchanged. With no named header and no identity flags, the error includes an
example header and the available overrides.

`-n/--name`, `-r/--role`, `-s/--scope`, `-f/--file`, and a trailing command
override defaults. Use `--` before the command when it has flags. The address
is `name-role`; the role defaults to `coder`, command to `claude`, and scope to
the current directory description. An explicit name starts with the default
role unless `-r` is supplied. A role or scope flag without a name uses the
current directory's basename when no header exists. Prompt-file paths resolve
from the current directory. Use `--dry-run` to inspect the result without
registering or launching anything.

Repeated ad-hoc names receive `-2`, `-3`, etc., within the current workspace.
Guest addresses and configured team names are reserved. A pane already tagged
as an agent produces an error instead of replacing that agent. An explicit
`-p/--profile NAME` selects the configured member, including
its working directory, command, prompt, and context mode. Profile settings
cannot be mixed with header overrides, and duplicate profile launches fail.

The wrapper renames the window and sets the same pane metadata and child
environment as team startup. It types a startup instruction when a prompt file
is configured or discovered beside the directory/header. `--no-prompt` disables
it. Without one, it marks readiness without typing. The
[profile guide](profiles.md) covers account precedence, workspace-based role
selection without headers, and guest launches.
On exit it clears registration, re-enables automatic window naming, returns
the child exit code, and leaves the calling shell in place.
