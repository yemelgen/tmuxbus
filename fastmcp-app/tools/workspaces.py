from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

from contracts import JsonObject
from services.bus import Bus
from tools.schemas import AgentName, WorkspaceName
from tools.threads import threaded


def register_tools(server: FastMCP, bus: Bus) -> None:
    @server.tool(annotations={"readOnlyHint": True})
    @threaded
    def list_workspaces() -> list[JsonObject]:
        """Discover configured workspaces and live tmux sessions without creating anything.

        Use this to find available targets, not to infer which client is calling. A registered
        project with a missing or invalid manifest reports its error instead of using defaults.
        """
        return bus.list_workspaces()

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def register_workspace(
        path: Annotated[
            str, Field(description="Absolute path to tmuxbus.toml on the server's filesystem.")
        ],
    ) -> JsonObject:
        """Register a server-local project manifest for named and remote workspace operations.

        Stores its canonical path, not a copy; later operations reread the file. Does not start
        a session or agents. Reusing a workspace name for a different file fails explicitly.
        """
        return bus.register_workspace(path)

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def open_workspace(
        workspace: WorkspaceName = "local",
        directory: Annotated[
            str | None, Field(description="Optional project directory on the server.")
        ] = None,
    ) -> JsonObject:
        """Create the selected tmux session if absent, preserving existing windows.

        An explicit project directory can register its matching tmuxbus.toml. This MCP call
        does not attach a terminal or open a GUI tab. Use start_agents to launch the configured
        team; opening a workspace alone does not start it.
        """
        return bus.open_workspace(workspace, directory)

    @server.tool(annotations={"idempotentHint": True})
    @threaded
    def start_agents(
        workspace: WorkspaceName,
        agents: list[AgentName] | None = None,
        dry_run: bool = False,
    ) -> list[JsonObject]:
        """Launch configured workspace agents in new tmux windows, skipping running names.

        agents selects full addresses (name-role when a role is set). Omit it for the whole team.
        A directory launch using the same address counts as running. Numbered extra panes have
        separate addresses.
        New launches use the manifest's command, account, role, directory, and prompt.
        dry_run previews without launching. A regular start may create the target session.
        It leaves your terminal detached and creates no guest registrations or assignments.
        Start an offline assignee with queued work instead of reassigning it.
        """
        return bus.start_agents(workspace, agents, dry_run)
