from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

from contracts import JsonObject
from services.bus import Bus
from tools.schemas import (
    ActorName,
    AgentName,
    AssignmentStage,
    TaskName,
    TaskStage,
    TaskStatus,
    WorkspaceName,
)
from tools.threads import threaded


def register_tools(server: FastMCP, bus: Bus) -> None:
    @server.tool()
    @threaded
    def create_task(
        workspace: WorkspaceName,
        name: TaskName,
        actor: ActorName,
        title: str = "",
        description: str = "",
        stage: AssignmentStage = "research",
    ) -> JsonObject:
        """Record a shared task identified by a ticket or codename, without assigning work.

        Research is the default stage; existing work can be recorded at its current stage.
        Task names are unique per workspace. Use assign_task for a worker handoff, then get_task
        and update_task for findings, decisions, spec readiness, and progress.
        """
        return bus.create_task(workspace, name, actor, title, description, stage)

    @server.tool(annotations={"readOnlyHint": True})
    @threaded
    def get_task(workspace: WorkspaceName, name: TaskName) -> JsonObject:
        """Read full task context: status/stage, assignee, spec, questions, artifacts, and history.

        Includes recent events, latest assignment, and version. Before starting assigned work,
        verify that its assignee and stage still match you. Use version as expected_version on
        an update to detect conflicting changes rather than overwriting another agent's work.
        The latest run's status and result are the durable progress record: queued is unclaimed,
        running is claimed, and done/blocked/stopped/cancelled/interrupted runs are finished.
        Messages and terminal output do not complete work.
        """
        return bus.get_task(workspace, name)

    @server.tool(annotations={"readOnlyHint": True})
    @threaded
    def list_tasks(
        workspace: WorkspaceName,
        stage: TaskStage | None = None,
        status: TaskStatus | None = None,
        assignee: AgentName | None = None,
        limit: int = 50,
    ) -> list[JsonObject]:
        """Check workspace progress directly without interrupting the coordinator.

        Filter by stage, status, or assignee; limit is 1..200. Entries are summaries, not full
        descriptions/evidence. Follow up with get_task for the spec, findings, and owner decisions.
        """
        return bus.list_tasks(workspace, stage, status, assignee, limit)

    @server.tool()
    @threaded
    def update_task(
        workspace: WorkspaceName,
        name: TaskName,
        actor: ActorName,
        stage: TaskStage | None = None,
        status: TaskStatus | None = None,
        assignee: Annotated[
            str | None, Field(description="Assignee address; empty string clears it.")
        ] = None,
        activity: str | None = None,
        blocked_reason: str | None = None,
        artifacts: list[str] | None = None,
        note: str = "",
        open_questions: Annotated[
            list[str] | None,
            Field(description="Replacement question list; [] clears resolved questions."),
        ] = None,
        spec_ref: Annotated[
            str | None, Field(description="Path or URL of the implementation spec/report/PR.")
        ] = None,
        spec_ready: Annotated[
            bool | None,
            Field(description="Spec ready to implement; needs spec_ref and no open questions."),
        ] = None,
        expected_version: Annotated[
            int | None,
            Field(description="Last get_task version; reread and reconcile on conflict."),
        ] = None,
    ) -> JsonObject:
        """Record task progress, evidence, questions, and actual owner decisions.

        Omitted fields stay unchanged. artifacts accumulate; open_questions replaces the list
        (use [] after recording the owner's answers). Notes append to history. spec_ready=true
        needs a spec_ref and no open questions. Resolve scope/product questions with the user
        before releasing the spec. Changing its reference or adding questions resets readiness.
        Stage follows research, spec, implementation, review, qa, release, done, with feedback
        loops allowed. Status is queued/active/waiting/blocked/done: use waiting for a finished
        phase, blocked with blocked_reason for a blocker, and done only at stage done. Bot
        findings and workers addressing them belong to review. expected_version checks the last
        get_task version; reread on conflict. This records state, not a merge, deployment, or grant
        of approval. Use assign_task, not just assignee, to deliver a new work assignment.
        """
        return bus.update_task(
            workspace,
            name,
            actor,
            stage,
            status,
            assignee,
            activity,
            blocked_reason,
            artifacts,
            note,
            open_questions,
            spec_ref,
            spec_ready,
            expected_version,
        )
