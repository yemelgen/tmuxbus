# Tasks and workflow

A task records the work. An assignment is one run by one agent. A task can
have several runs, for example when QA sends a fix back to implementation.

```sh
tmuxbus task list -w my-project --status active --assignee worker
tmuxbus task show TASK-123 -w my-project
```

`list_tasks` returns summaries (default 50, range 1–200). `get_task` adds
the brief, artifacts, last 30 events and `last_run`. Read `last_run.result`
for the worker's report. Verify any claims about CI, merges or production
at the source.

## Stages

**Stage** describes the kind of work. **Status** describes its progress.
For example, a completed review awaiting a decision has `stage="review"`
and `status="waiting"`.

| Stage | What to record |
| --- | --- |
| `research` | Requirements, findings, sources, gaps and open questions |
| `spec` | Scope, owner decisions, acceptance criteria and QA scenarios |
| `implementation` | Changes, pull requests and checks |
| `review` | Verdict, fixes and rechecks, including bot feedback |
| `qa` | Scenarios tested, evidence and remaining bugs |
| `release` | Deployment confirmation and observations |
| `done` | Final evidence and agreed follow-ups |

Review is optional. Return to an earlier stage when needed. Use `activity`
to describe work within a stage.

| Task status | Meaning |
| --- | --- |
| `queued` | Awaiting work |
| `active` | Work is underway |
| `waiting` | Phase finished, ready for handoff |
| `blocked` | Work needs a decision or intervention. Supply `blocked_reason`. |
| `done` | Entire task finished. Set `stage="done"` to close it. |

## Research and specs

1. Create the task with a ticket ID or codename unique in the workspace.
   `research` is the default stage. For existing work, supply its current stage.
2. Keep a short spec in the task report under `reports/`, or link a draft
   documentation PR for a shared spec. Save the path or URL in `spec_ref`.
3. Record unresolved decisions in `open_questions`. Get answers from the
   owner and record them in a note before clearing the questions.

Moving or assigning a research or spec task to implementation, review, QA or
release requires `spec_ready=True`, a nonempty reference and no open questions.
Adding questions clears readiness. Changing the reference resets it by default.

## MCP example

After the owner resolves the last question, read the current version before
updating the task.

```python
task = get_task(workspace="my-project", name="TASK-123")
update_task(
    workspace="my-project",
    name="TASK-123",
    actor="reviewer",
    expected_version=task["version"],
    stage="spec",
    spec_ref="reports/TASK-123.md",
    open_questions=[],
    note="Owner chose CSV export with a header row.",
    spec_ready=True,
    status="waiting",
)
```

On a version conflict, reread the task and reconcile the changes. Omitted
fields stay unchanged. Notes append to history, `artifacts` accumulate and
`open_questions` replaces the whole list. `assignee=""` clears the label.

## Trusted delegated assignments

Use [`assign_task`](delegation.md#assign-claim-and-report) to deliver work.
Changing `assignee` alone creates no run. A worker finishing with `done`
normally leaves the task `waiting` at its current stage.

## Fresh researcher context

For a dedicated research queue, configure `context_mode = "per_task"` in
[the team file](../examples/team.toml). Start the worker once. Its pane
waits for assignments without starting a model while idle.

The supervisor claims each run, starts a fresh Claude process with
`--print --no-session-persistence` and reports the result. Conversation
resume flags are rejected. The child checks the run and returns its findings
to the supervisor. It must not claim or finish the run a second time.

Keep context in reports, task history and [memory](memory.md). When a
decision is missing, record the questions and block the task. After the
owner answers, assign a new run. A supervisor restart marks abandoned runs
`interrupted` for inspection.

Interactive agents and guests use their normal inboxes. Their clients
control conversation reuse.
