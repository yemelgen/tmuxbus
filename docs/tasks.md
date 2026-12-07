# Tasks and workflow

A task is identified by a ticket ID or codename within a workspace. Its record
holds a title, brief, stage, status, assignee, activity, report/PR/evidence links,
open questions, spec reference/readiness, version, timestamps, and recent history.
The server records what agents report; it does not infer deployment from a merge
or independently verify evidence against GitHub, CI, or production.

## Stages

| Stage | Work | Result |
| --- | --- | --- |
| `research` | Gather requirements and evidence from available connectors, prior tasks/reports, code, PRs and relevant production reads | Findings, options, constraints, open questions |
| `spec` | Turn findings into a buildable contract | Scope, expected behavior, approach, acceptance criteria, work/PR split, QA scenarios and resolved decisions |
| `implementation` | Workers implement the ready spec | PRs and relevant verification |
| `review` | Independent code review and bot review; workers address findings and recheck | Review verdict and handled findings |
| `qa` | Exercise behavior end to end against the spec | Test evidence and bugs requiring another pass |
| `release` | Follow changes into production and monitor them | Deployment confirmation and production observations |
| `done` | Agreed delivery and verification are complete | Final evidence and explicitly deferred follow-ups |

Review can be skipped when appropriate. Review → implementation → review and
QA → implementation/review → QA loops are allowed. Addressing Qodo, CodeRabbit
and other bot feedback stays in `review`; use `activity` to describe the current
work, such as "Addressing CodeRabbit findings". Human review and merge authority
remain governed by project instructions.

Status is separate from stage: `queued`, `active`, `waiting`, `blocked`, `done`.
A finished phase waits for handoff; `done` belongs to the overall done stage.
A blocked task requires `blocked_reason`. Completion of a worker subprocess
does not automatically advance the task's stage or release code.

## Research and specs

Research starts with the available sources: requirements, tickets, documents,
prior reports, PRs, and code. Use production evidence read-only and within the
project's guidance. Say which sources were unavailable.

Simple specs stay in the task's existing local report under `reports/`. Shared
specs may go through a draft documentation PR in the context repository. Keep
the path or PR URL in `spec_ref` and attach other evidence with `artifacts`.
Artifacts accumulate without discarding earlier links.

Open scope/product questions must be resolved with the owner before the spec is
ready. Set `open_questions`, record the answers/decisions in notes, and keep the
task blocked or waiting as appropriate. `spec_ready=true` requires a nonempty
spec reference and no open questions. Adding questions or replacing the spec
reference resets readiness. Moving or assigning a research/spec task into
implementation/review/QA/release requires a ready spec.

## MCP example

```python
create_task(
    workspace="my-project",
    name="TASK-123",
    actor="my-project-coordinator",
    title="Investigate the requested behavior",
    description="The goal and ticket links...",
)
assign_task(
    workspace="my-project",
    name="TASK-123",
    actor="my-project-coordinator",
    agent="my-project-researcher",
    stage="research",
    instructions="Gather the evidence, update the report, and identify owner decisions.",
    idempotency_key="TASK-123-research-1",
)
list_tasks(workspace="my-project")
get_task(workspace="my-project", name="TASK-123")
```

These are tool calls. Local read commands also work from the project's folder:

```sh
tmuxbus task list
tmuxbus task list --stage review
tmuxbus task show TASK-123
```

`update_task` accepts `stage`, `status`, `assignee`, `activity`, `blocked_reason`,
`artifacts`, `open_questions`, `spec_ref`, `spec_ready`, and `note`. Supply the
last read `expected_version` to detect a concurrent update rather than overwrite
it. An empty assignee clears the label. `open_questions` replaces the question
list; send an empty list when the owner's recorded answers resolve it. Notes
are append-only history entries. The last 30 events and latest run are returned
by `get_task`.

## Fresh researcher context

`context_mode="per_task"` uses a persistent queue wrapper with a new Claude
process for every assignment. It does not reuse a conversation/session. Role
instructions, explicitly recorded task context, reports, and connected sources
remain available so decisions survive the reset. Normal interactive agents keep
their existing conversation behavior.

The configured worker must be started before it can claim queued work. Starting
it while idle does not launch a model request. Each assignment requires a stable
idempotency key. Reusing it for the same request returns the original run;
changing the instructions requires a new key. A task can have only one queued
or running fresh-context assignment at a time.

If answers are needed, the researcher records its questions and returns. After
the owner answers, record the decisions and assign a new run; it reads the
stored context in a fresh conversation. If the wrapper restarts during a run,
the run is marked interrupted and the task blocked for inspection. It is not
automatically replayed. These guarantees concern process/conversation reuse;
files and the project's durable knowledge base intentionally remain shared.

An owner-selected guest can be registered and assigned the same task instead.
Persistent agents and guests receive assignments through their normal inboxes.
Their own context lifecycle is controlled by those clients; the managed fresh
process guarantee applies to `per_task` profiles.

## Trusted delegated assignments

[Trusted delegation](delegation.md) records persistent owner authorization in
project guidance and preserves the existing shared endpoint authentication.
Authenticated callers may coordinate routine tasks; agent/sender/actor fields
remain routing/audit labels. No individual credential or grant is required.

Read the durable task and verify its exact run, workspace, agent, current stage
and project root. Use `get_assignment` and `claim_assignment` before executing,
then `update_task` for evidence/questions and `finish_assignment` for phase results
and a durable reply. Claim keys belong to one executing conversation; replays do
not authorize repeating work. `done` finishes the phase as waiting; blocked or
stopped work remains on the task board. Use `cancel_assignment` to stop queued or
running work; mandatory client approvals still govern every external action.

A first pane assignment records the task's canonical project root: the workspace
root for a team member working inside it, otherwise that pane's own directory.
Later assignments may go to any pane agent working inside that root, such as
team members in `backend/` and `frontend/`; they cannot move the task to another
project. Results go to the registered
actor's mailbox bound at assignment time. An unregistered actor remains an audit
label, not a report destination. Shared workspace isolation, spec readiness,
resolved questions and fresh-process guarantees continue to apply.
