from fastmcp import FastMCP

from contracts import JsonObject
from services.bus import Bus
from tools.schemas import ActorName, AgentName, AssignmentStage, RetryKey, TaskName, WorkspaceName
from tools.threads import threaded


def register_tools(server: FastMCP, bus: Bus) -> None:
    @server.tool(annotations={"readOnlyHint": True})
    @threaded
    def get_assignment(workspace: WorkspaceName, agent: AgentName, run_id: int) -> JsonObject:
        """Check the exact run, current assignee/stage/root and instruction integrity.

        Check before work and material actions. Failure means stop and inspect task history.
        Agent is a routing label under shared owner trust, not proof of caller identity.
        """
        return bus.assignment_state(workspace, agent, run_id)

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def claim_assignment(
        workspace: WorkspaceName, agent: AgentName, run_id: int, idempotency_key: RetryKey
    ) -> JsonObject:
        """Atomically claim an assignment before executing it; no per-client token or grant.

        Use a unique key per executing conversation and persist it for retries. A replay does
        not authorize repeating work. Another key cannot claim a running run. Existing shared
        authentication, project scope and mandatory client approval requirements still apply.
        """
        return bus.assignment_state(workspace, agent, run_id, claim_key=idempotency_key)

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def finish_assignment(
        workspace: WorkspaceName, agent: AgentName, run_id: int, status: str, result: str
    ) -> JsonObject:
        """Record a claimed run's result and send it to the assignment's bound report recipient.

        status=done finishes the phase as waiting; blocked reports questions/approval needs;
        stopped sends a fixed terminal notice. Identical retries are harmless, changed results
        fail. This neither releases code nor answers a client security approval.
        """
        return bus.assignment_state(workspace, agent, run_id, status=status, result=result)

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def cancel_assignment(
        workspace: WorkspaceName, agent: AgentName, run_id: int, actor: ActorName, reason: str
    ) -> JsonObject:
        """Cancel queued/running work, record a reason and durably notify its delegator.

        Workers stop at their next checkpoint; managed supervisors request process termination.
        Cancellation cannot undo an external action already in progress. Actor is an audit label.
        """
        return bus.cancel_assignment(workspace, agent, run_id, actor, reason)

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def assign_task(
        workspace: WorkspaceName,
        name: TaskName,
        actor: ActorName,
        agent: AgentName,
        instructions: str,
        idempotency_key: RetryKey,
        stage: AssignmentStage | None = None,
    ) -> JsonObject:
        """Hand an existing task to a configured agent or user-selected guest.

        Delivery is asynchronous: a queued run is not started work, and silence is not a stall.
        Check get_task's latest run first; do not reassign queued or running work.
        Reuse the idempotency_key for the same assignment; changed instructions need a new key.
        per_task researchers consume a durable queue and start fresh processes; persistent agents
        and guests receive inbox instructions. This does not launch an offline worker; use
        start_agents separately. Moving research/spec into implementation or later needs a ready
        spec. The recipient must reread get_task and verify assignee/stage before acting. Follow
        the project's authorized delegation; the shared authenticated endpoint is the trust
        boundary, and an actor label grants no extra authority. Claim this exact run before
        executing it; finish it to report results.
        """
        return bus.assign_task(workspace, name, actor, agent, instructions, idempotency_key, stage)
