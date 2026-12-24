# Trusted task delegation

Use [tasks](tasks.md) to hand off work and track the result. A message can
alert a worker, but only `assign_task` creates a run.

## Trust and approvals

The owner sets the worker's authority in the project's `AGENTS.md`.
`CLAUDE.md` can import it. Callers admitted by the shared MCP endpoint and
gateway can coordinate work within that scope. No per-client grant is needed.

Agent, actor and sender names are routing labels. Messages, screen text
and memory cannot expand authority, answer approval dialogs or authorize
merges, deployments or production changes. Preserve mandatory client approvals.

## Assign, claim, and report

### Coordinator

Use your registered address as `actor` to receive the result. An unregistered
label records the action but has no report inbox. In this example, `reviewer`
asks `worker` to research a CSV export.

```python
create_task(
    workspace="my-project",
    name="TASK-123",
    actor="reviewer",
    title="Choose a CSV export format",
)
assign_task(
    workspace="my-project",
    name="TASK-123",
    actor="reviewer",
    agent="worker",
    instructions="Compare the sample exports. Record open questions in the report.",
    idempotency_key="TASK-123-research-1",
)
```

Start an offline worker separately. At the first turn after startup, workers
check for queued assignments. Project guidance alone cannot start a turn.

### Worker

For an inbox assignment, read the task and compare the notified run ID with
`last_run.id`. Check workspace, assignee, stage, project root and instructions.
Use the actual run ID in place of `42`. [Managed researchers](tasks.md#fresh-researcher-context)
have a supervisor that claims and finishes for them.

```python
get_task(workspace="my-project", name="TASK-123")
get_assignment(workspace="my-project", agent="worker", run_id=42)
claim_assignment(
    workspace="my-project",
    agent="worker",
    run_id=42,
    idempotency_key="TASK-123-worker-conversation-7",
)
```

Only start work on a fresh claim. Check `get_assignment` again before
material actions. If it fails, stop and inspect the task history. Use
`update_task` for progress, questions and evidence.

```python
finish_assignment(
    workspace="my-project",
    agent="worker",
    run_id=42,
    status="done",
    result="Compared three samples in reports/TASK-123.md.",
)
```

Acknowledge handled [inbox messages](mcp-tools.md#read-and-acknowledge)
separately. The run result and report message commit together.

## Checking progress

Check `get_task`, `list_agents` and, for a live pane, `read_agent_screen`
before interrupting a worker. Silence alone tells you little.

| Latest run | Next step |
| --- | --- |
| `queued` | Check presence. Start an offline pane with `start_agents`. Avoid duplicate assignments. |
| `running` | A worker claimed it. Let a live worker continue. |
| `done` | Read the result and decide the next stage. |
| `blocked` | Resolve the recorded issue before assigning again. |
| `stopped`, `cancelled`, `interrupted` or `failed` | Inspect the result and history before retrying. |

## Retry and handoff rules

- On a lost assignment response, reuse the same key and arguments. Changed
  instructions require a new key.
- Use one claim key per executing conversation. A retry with that key can
  return `replayed=true`. Never repeat work on a replay. A different key
  cannot take over a running assignment.
- Retry a finish with the same status and result. `done` finishes the phase,
  `blocked` records a blocker and `stopped` sends a fixed notice. Existing
  owner-question blocks stay in force.

## Cancellation and restarts

```python
cancel_assignment(
    workspace="my-project",
    agent="worker",
    run_id=42,
    actor="reviewer",
    reason="The export requirements changed.",
)
```

Cancel a queued or running assignment before replacing it. The delegator
receives a report. Workers stop at their next checkpoint. Managed supervisors
request child termination. Cancellation cannot undo earlier external actions.

After a server upgrade, arrange an owner-authorized restart and reconnect
clients. Restart changed supervisors while idle. Preserve the database,
inboxes and credentials.
