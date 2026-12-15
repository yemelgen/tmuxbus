# Agent launcher and account profiles

`agent` launches clients; `tmuxbus` manages workspaces, profiles, messages, and
tasks. These examples use the optional [PATH links](../README.md#commands-from-any-directory).
You can also run `./agent.sh` from the checkout root. It shares its
implementation with `tmuxbus agent` and loads the checkout's `.env`.

## Account selection

```sh
agent claude
agent -a work claude
agent -a second codex
agent --account work opencode
agent agy
```

Names are scoped to a client: `claude/work` and `codex/work` are separate.
Selection is `-a/--account` → selected workspace agent's `account` → named
`AGENTS.md` header's `account` → system default. `-a default` overrides a file's
choice with the system default. Selection affects only the child; no active
account switch is persisted. Missing profiles fail before agent startup.

```markdown
---
name: my-project
role: maintainer
command: claude
account: work
scope: Maintain this project
---
```

## Headerless workspace agents

Team definitions can supply all launch settings in `tmuxbus.toml`:

```toml
[workspace]
name = "my-project"
directory = "."

[[workspace.agents]]
name = "backend-worker"
role = "worker"
directory = "backend"
command = ["claude"]
account = "work"
prompt = "PROMPT.md"
scope = "Backend implementation"
```

Inside the `my-project` session, `agent` from `backend/` or below selects this
entry when no named header overrides directory discovery. The most specific
configured directory wins; ties return the available choices. Select explicitly
from anywhere in that session with `agent -p backend-worker`.
`agent -p backend-worker -a default` overrides only its account.
`-p/--profile` selects the team entry; `-a/--account` selects its client account.
Configured names remain exact; header/manual identities use `name-role`.
`tmuxbus workspace start` uses the same role/account for new team windows. Restart an older
MCP daemon after introducing these fields.

## Storage and login

```sh
tmuxbus profile list
tmuxbus profile create claude work
tmuxbus profile create opencode research --path ~/opencode-research
tmuxbus profile login claude work
tmuxbus profile add codex second --path ~/.codex2
tmuxbus profile remove codex second
tmuxbus mcp setup
```

Creation makes a private directory and seeds the tmuxbus MCP connection. It
uses the profiles directory below unless `--path` names a new directory; an
existing directory is registered with `profile add` instead. Login
runs the client's interactive authentication flow without making model requests.
Adding an existing directory preserves its files. Accounts are not automatically
moved or copied. The registry stores client, name, path, and ownership metadata
in `bus.sqlite3`; clients manage their own credentials and OS credential stores.

Removal unregisters the account and prints its former path. The directory and
its login state stay in place, so `profile add` can restore it; delete the
directory yourself when it is no longer needed. Removal also clears a profile
whose directory was already deleted. Running agents keep their account, while
new launches and `mcp setup` no longer select it. The native `default` cannot
be removed.

`tmuxbus mcp setup` adds or refreshes the bus connection for native defaults and
registered accounts, including directories added with `profiles add`. Use
`mcp setup --dry-run` to preview targets, or `mcp setup claude -a work` for one
account. See [Connecting clients](connecting.md#mcp-configuration) for authentication.

Defaults remain in native locations. Additional accounts use
`TMUXBUS_PROFILES_DIR`, normally `~/.local/share/tmuxbus/profiles`:

```text
profiles/
  claude/work/
  codex/second/
  opencode/work/
    config/
    data/
    state/
    cache/
```

Claude uses `CLAUDE_CONFIG_DIR`; Codex uses `CODEX_HOME` and `--no-daemon`.
OpenCode gets separate XDG directories and `--standalone`; an explicit remote
server conflicts with a named account. System-default launches clear inherited
client account-directory selectors. Named accounts also clear common client
authentication-token variables so a parent's login does not override the choice.
The bus paths are propagated independently of OpenCode's XDG overrides, and
nested launches restore original XDG locations before selecting an account.
Seeded Claude, Codex, and OpenCode MCP configs reference token environment
variables rather than saving their values.

Antigravity (`agy`) currently uses its native account only. `agent agy` and
`agent -a default agy` preserve its normal sign-in. Named AGY accounts are
rejected because the terminal CLI has no verified account-directory selector;
its default credentials are shared through the OS keyring. Use
`tmuxbus profile login agy default` for its native sign-in flow, and register
the bus with `tmuxbus mcp setup agy` or the
[AGY connection command](connecting.md#antigravity-cli-agy).

## Roles, prompts, and guests

`-n`, `-r`, and `-s` override header name, role, and scope. A local `PROMPT.md`,
or one alongside the named header, supplies startup instructions when present.
`-f FILE` overrides it; `--no-prompt` disables it. Without a prompt file, readiness
is registered without typing anything.

```sh
agent -n investigation -r researcher claude
agent -f ./research-prompt.md claude
agent -g -w my-project -a work claude
```

`-g` is the short form of `--guest`; `-w` is the short form of `--workspace`.
Guests get generated
`guest-<id>-researcher` addresses unless given a name/role.
They cannot claim configured team identities and skip automatic team prompts;
use `-f` for guest instructions. In tmux they keep the current session and can
receive pane notifications. Outside tmux a guest mailbox is registered in the
selected workspace; the client polls MCP. No session or
window is created. Children receive `TMUXBUS_WORKSPACE`, `TMUXBUS_AGENT`,
`TMUXBUS_ROLE`, `TMUXBUS_ACCOUNT`, and `TMUXBUS_GUEST`.

Outside tmux, the launcher renews presence every 30 seconds while its child runs.
On exit it stops the heartbeat and removes the guest entry if no unread mail or
active assignment needs it. Crashed guests go offline after 90 seconds and get
a 24-hour cleanup grace period. Messages and task history stay intact. Remote
clients use [guest presence tools](mcp-tools.md#guest-presence) for the same lifecycle.

`-f/--file` selects the startup instruction file.
Outside tmux, AGY receives startup instructions through `--prompt-interactive`,
so it stays interactive after the first turn. Dedicated `per_task` workers
remain Claude-only.
