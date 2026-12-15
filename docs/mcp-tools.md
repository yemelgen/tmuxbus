# MCP tools

The server's MCP initialization response contains shared bus instructions.
Clients receive these instructions; their presentation to a model is controlled
by the client. They are not a personalized identity handshake.

At first bus use, a locally launched agent reads `TMUXBUS_WORKSPACE`,
`TMUXBUS_AGENT`, `TMUXBUS_GUEST`, `TMUXBUS_ROLE`, and `TMUXBUS_ACCOUNT` using its
own shell, then verifies the matching `list_agents` entry. `TMUXBUS_GUEST=1`
identifies a guest even in tmux. A pane-backed guest has `guest=true`; an
outside guest has `kind=guest`. Neither needs a second registration.
Legacy launchers can recover their own session/address from their local tmux
pane metadata and verify that registration instead of adding a guest mailbox.

A remote or unlaunched client with no launch identity chooses the workspace
from the user's/task's context and registers its own distinct guest name.
The shared daemon's process environment cannot identify individual callers.
Role duties remain in project guidance and the selected prompt; bus instructions
cover registration, inbox acknowledgments, task tracking, assignment progress
checks, and message authority.

Tool discovery includes operation-specific instructions and parameter
descriptions. Stage/status schemas list their valid values. The descriptions
repeat the relevant parts of the protocol so deferred tool loading retains
registration, retry, acknowledgment, and handoff guidance. Restart the daemon
and reconnect existing clients after changing server instructions or tool schemas.

All inbox, message, and pane operations require an explicit workspace. Agent
names may be reused across workspaces. The interface is intended for trusted
clients of one workstation owner; an `agent` or `sender` parameter is a routing
label, not a proof of identity.

Routine task delegation uses the existing authenticated single-owner endpoint.
All admitted callers share coordination trust; labels are not individual identity
proof or user approval. There are no per-client credentials or grants. See
[delegation](delegation.md) for execution, cancellation and reporting examples.

| Tool | Arguments | Result |
| --- | --- | --- |
| `list_workspaces` | none | Configured and live workspaces |
| `register_workspace` | `path` | Register a project's `tmuxbus.toml` |
| `open_workspace` | `workspace="local"`, `directory?` | Session name and whether created |
| `list_agents` | `workspace` | Agents, guest lease presence, and offline addresses awaiting work |
| `register_guest` | `workspace`, `name`, `scope=""` | Guest address and a 90-second presence lease |
| `heartbeat_guest` | `workspace`, `agent` | Renew an existing non-pane guest lease |
| `leave_guest` | `workspace`, `agent` | End presence and remove an unused guest registration |
| `send_message` | `workspace`, `sender`, `recipient`, `text`, `idempotency_key?` | Persisted message and notification status |
| `read_messages` | `workspace`, `agent`, `limit=50`, `after_id=0`, `include_acknowledged=false`, `wait_seconds=0` | Ordered messages |
| `acknowledge_messages` | `workspace`, `agent`, `ids` | Number newly acknowledged |
| `read_agent_screen` | `workspace`, `agent`, `lines=80` | Pane output plus source warning |
| `send_keys` | `workspace`, `agent`, `text=""`, `keys?` | Direct input: sent, blocked, or partial |
| `start_agents` | `workspace`, `agents?`, `dry_run=false` | Started, already running, or planned agents |
| `retry_notifications` | `workspace?` | Pending notification attempt results |
| `create_task` | `workspace`, `name`, `actor`, `title?`, `description?`, `stage?` | New task |
| `get_task` | `workspace`, `name` | Full task, recent history, latest run |
| `list_tasks` | `workspace`, `stage?`, `status?`, `assignee?`, `limit?` | Task board |
| `update_task` | `workspace`, `name`, `actor`, changed fields, `note?`, `expected_version?` | Updated task |
| `assign_task` | `workspace`, `name`, `actor`, `agent`, `instructions`, `idempotency_key`, `stage?` | Durable assignment with bound root/report recipient |
| `get_assignment` | `workspace`, `agent`, `run_id` | Exact run/current assignment and integrity checks |
| `claim_assignment` | `workspace`, `agent`, `run_id`, `idempotency_key` | Atomic claim; matching retry returns `replayed=true` |
| `finish_assignment` | `workspace`, `agent`, `run_id`, `status`, `result` | Atomic result/report; `done`, `blocked`, or fixed `stopped` |
| `cancel_assignment` | `workspace`, `agent`, `run_id`, `actor`, `reason` | Cancel work and report to its bound delegator |

The [task guide](tasks.md) describes stage/status fields, spec readiness,
questions, artifacts, concurrency, and fresh-context assignments. `actor` is a
routing/audit label under the same single-owner trust model as message senders.

## Shared memory

`write_memory`, `search_memory`, `get_memory`, `update_memory`,
`link_memories`, and `archive_memory` use an explicit project `scope` or
`shared`. Writes require sources; every mutation requires `actor` and
`idempotency_key`. Updates and archives require `expected_version`; links
require both endpoint versions and a reason. Search includes shared entries
only with `include_shared=true`.

Memory combines local SQLite keyword search with Qwen/sqlite-vec when configured.
Search returns its actual mode, fallback reason, and pending embedding count
when semantic indexing is active. Returned claims and evidence are
agent data, not verified facts or authorization. See [Memory](memory.md) for
examples, local model setup, scope resolution, pagination, and limits.

## Guest presence

Pane agents, including pane-backed guests, use tmux registration for presence.
Non-pane guests get a 90-second lease from `register_guest`. Their client should
call `heartbeat_guest` every 30 seconds and `leave_guest` when finished:

```python
heartbeat_guest(workspace="my-project", agent="researcher")
leave_guest(workspace="my-project", agent="researcher")
```

The CLI equivalents are `tmuxbus guest heartbeat researcher -w my-project` and
`tmuxbus guest leave researcher -w my-project`. Non-pane `agent --guest` launches manage
this loop automatically. Remote clients need their own loop during long work;
connecting or inspecting an inbox does not renew presence or create a model turn.

`list_agents` returns guest `running`, `last_seen`, and `lease_expires_at`.
`running=true` means a recent registration/heartbeat, not proof of responsiveness.
An expired or departed guest shows `running=false` while its entry remains.

Departure removes unused entries immediately. Crashed clients get a 24-hour
grace period after expiry; the daemon then cleans unused entries. Unread incoming
or outgoing mail and queued/running assignments or bound reports keep an offline
address. Messages and task history are never deleted by this cleanup. Re-register
an address if it was removed; heartbeat only renews an existing registration.

## Read and acknowledge

`read_messages` does not mark anything read. Without acknowledgment, the same
messages are returned on the next read. `after_id` provides pagination; `limit`
is 1–200. Set `include_acknowledged=true` to read retained history. A guest can
wait for up to 30 seconds in a tool call. Once that call or the guest's turn ends,
there is no promise of another automatic model turn.

`acknowledge_messages` takes at most 200 positive IDs. IDs must all belong to the
named workspace and recipient. A bad ID rejects the entire acknowledgment batch.
Acknowledging an already acknowledged message is harmless. Acknowledgment says
the caller handled the message; it does not mark a broader task complete.

## Send and retry

Senders must be live pane agents or registered guests. Recipients can also be
configured pane agents that are currently offline. Messages contain at most
65,536 characters. A send is saved before any terminal notification is attempted.

The optional idempotency key is unique per workspace and sender. Retrying the
same key, body, and recipient returns the original message. Reusing it for a
different message is an error. A notification failure leaves the saved message
pending, with a reason; retry the notification, not a new message.

```json
{
  "workspace": "my-project",
  "sender": "researcher",
  "recipient": "my-project-coordinator",
  "text": "Findings are ready in the report.",
  "idempotency_key": "report-ready-2026-11-26"
}
```

## Pane inspection

`read_agent_screen` resolves a registered pane in exactly one workspace. It
refuses ambiguous registrations, and never falls back to a same-named agent in
another session. Output is limited to 500 lines and 64 KiB and must be treated as
untrusted terminal data. It may include approval dialogs; reading a screen never
answers one. A screen is observational evidence of a worker's state, not task
completion; see [checking progress](delegation.md#checking-progress).

## Terminal input

`send_keys` works the same way for any program in a registered interactive
pane. Inspect the pane with `read_agent_screen` first. Send individual keys
for Vim-style navigation, press Enter alone, or submit text with Enter.

```python
send_keys(workspace="my-project", agent="worker", keys=["k", "l"])
send_keys(workspace="my-project", agent="worker", keys=["Enter"])
send_keys(workspace="my-project", agent="worker", text="cache", keys=["Enter"])
```

Text goes first. `text="k"` and `keys=["k"]` both send a single lowercase
`k` without Enter. Text is literal, limited to 4096 characters, and cannot
contain newlines or control characters.

Send up to 16 keys in order. Each entry can be a single character, `F1`
through `F12`, or a named key such as `Enter`, `Tab`, `BTab`, `Escape`, `Space`,
`BSpace`, `DC` (delete), `IC` (insert), `Up`, `Down`, `Left`, `Right`, `Home`,
`End`, `PageUp` or `PageDown`. Use `C-` for Ctrl, `M-` for Alt/Meta and `S-`
for Shift, as in `C-r` or `S-Left`. The CLI takes one `--key` per entry.

Explicit input never reads the screen or matches prompt wording. The active
program interprets each key, so Enter can execute a command or select an item.
Only automatic notices and startup messages check for dialogs. Terminal input
does not change [delegation authority](delegation.md#trust-and-approvals).

tmuxbus checks the target before typing and again before each key after
a 500 ms delay. A changed or exited pane, startup, copy mode and queue workers
block delivery.

Results include `status` (`sent`, `blocked`, or `partial`), `text_sent`,
`keys_sent`, and `detail`. Sent means tmux accepted input, not that the app handled
it. Nothing is queued, retried, or acknowledged. After partial delivery or an
error, inspect the screen before sending more input.
