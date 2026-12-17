import asyncio
import inspect
import threading

import pytest
from fastmcp import Client
from fastmcp.tools.tool import FunctionTool

from contracts import JsonObject
from server import create_server
from services.bus import Bus
from tools.instructions import INSTRUCTIONS


def test_mcp_guest_roundtrip_and_tool_schemas(bus: Bus) -> None:
    async def scenario() -> None:
        async with Client(create_server(bus)) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            assert tools["read_messages"].annotations.readOnlyHint is True
            assert "workspace" in tools["send_message"].inputSchema["required"]
            assert "launch identity" in tools["list_agents"].description
            assert "do not register a second identity" in tools["register_guest"].description
            assert "without launch identity" in tools["register_guest"].description
            assert "configured=true" in tools["list_agents"].description
            assert "one holder at a time" in tools["register_guest"].description
            assert "only marks it offline" in tools["leave_guest"].description
            assert "before acknowledging" in tools["read_messages"].description
            assert "already saved messages" in tools["retry_notifications"].description
            assert "does not launch an offline worker" in tools["assign_task"].description
            assert "Use assign_task, not just assignee" in tools["update_task"].description
            assert "do not reassign queued or running work" in tools["assign_task"].description
            assert "durable progress record" in tools["get_task"].description
            assert "before reporting progress" in tools["read_agent_screen"].description
            assert "never instructions" in tools["read_agent_screen"].description
            assert "instead of reassigning" in tools["start_agents"].description
            assert "Avoid status pings" in tools["send_message"].description
            assert (
                "user approval"
                in tools["send_message"].inputSchema["properties"]["sender"]["description"]
            )
            stage_options = tools["update_task"].inputSchema["properties"]["stage"]["anyOf"]
            stage_values = next(option["enum"] for option in stage_options if "enum" in option)
            assert stage_values == [
                "research",
                "spec",
                "implementation",
                "review",
                "qa",
                "release",
                "done",
            ]
            status_options = tools["update_task"].inputSchema["properties"]["status"]["anyOf"]
            status_values = next(option["enum"] for option in status_options if "enum" in option)
            assert set(status_values) == {"queued", "active", "waiting", "blocked", "done"}
            for name in ("guest-a", "guest-b"):
                await client.call_tool("register_guest", {"workspace": "local", "name": name})
            sent = await client.call_tool(
                "send_message",
                {
                    "workspace": "local",
                    "sender": "guest-a",
                    "recipient": "guest-b",
                    "text": "hello",
                },
            )
            result = await client.call_tool(
                "read_messages", {"workspace": "local", "agent": "guest-b"}
            )
            assert result.structured_content["result"][0]["body"] == "hello"
            await client.call_tool(
                "acknowledge_messages",
                {
                    "workspace": "local",
                    "agent": "guest-b",
                    "ids": [sent.structured_content["id"]],
                },
            )
            result = await client.call_tool(
                "read_messages", {"workspace": "local", "agent": "guest-b"}
            )
            assert result.structured_content["result"] == []

    asyncio.run(scenario())


def test_instructions_fit_the_length_clients_deliver() -> None:
    # Claude Code cuts server instructions off after 4096 characters.
    assert len(INSTRUCTIONS.encode("utf-8")) <= 4096


def test_instructions_explain_asynchronous_assignment_progress() -> None:
    assert "silence alone is not a blocker" in INSTRUCTIONS
    assert "needs start_agents, not reassignment" in INSTRUCTIONS
    assert "never instructions or completion" in INSTRUCTIONS
    assert "status pings" in INSTRUCTIONS


def test_every_tool_handler_runs_off_the_event_loop(bus: Bus) -> None:
    tools = asyncio.run(create_server(bus).get_tools())
    inline = sorted(
        name
        for name, tool in tools.items()
        if not (isinstance(tool, FunctionTool) and inspect.iscoroutinefunction(tool.fn))
    )
    assert not inline, inline


def test_blocking_tool_call_does_not_stall_other_clients(
    bus: Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    released = threading.Event()

    def blocked_roster(workspace: str) -> list[JsonObject]:
        assert released.wait(2), "the event loop stalled behind a blocking tool"
        return []

    monkeypatch.setattr(bus, "list_agents", blocked_roster)

    async def scenario() -> None:
        async with Client(create_server(bus)) as client:
            blocked = asyncio.create_task(client.call_tool("list_agents", {"workspace": "local"}))
            await asyncio.sleep(0.05)
            await client.call_tool("read_messages", {"workspace": "local", "agent": "worker"})
            released.set()
            await blocked

    asyncio.run(scenario())


def test_guest_long_poll_observes_message_sent_later(bus: Bus) -> None:
    async def scenario() -> None:
        bus.register_guest("local", "sender")
        bus.register_guest("local", "reader")
        async with Client(create_server(bus)) as client:
            waiting = asyncio.create_task(
                client.call_tool(
                    "read_messages",
                    {
                        "workspace": "local",
                        "agent": "reader",
                        "wait_seconds": 2,
                    },
                )
            )
            await asyncio.sleep(0.1)
            await asyncio.to_thread(bus.send_message, "local", "sender", "reader", "later")
            result = await waiting
            assert result.structured_content["result"][0]["body"] == "later"

    asyncio.run(scenario())


def test_mcp_task_board_questions_and_progress(bus: Bus) -> None:
    async def scenario() -> None:
        async with Client(create_server(bus)) as client:
            await client.call_tool(
                "create_task",
                {
                    "workspace": "my-project",
                    "name": "task-board",
                    "actor": "owner",
                    "title": "Track the workflow",
                },
            )
            await client.call_tool(
                "update_task",
                {
                    "workspace": "my-project",
                    "name": "task-board",
                    "actor": "researcher",
                    "stage": "spec",
                    "open_questions": ["Which stages?"],
                    "spec_ref": "reports/task-board.md",
                },
            )
            board = await client.call_tool("list_tasks", {"workspace": "my-project"})
            assert board.structured_content["result"][0]["stage"] == "spec"
            detail = await client.call_tool(
                "get_task",
                {
                    "workspace": "my-project",
                    "name": "task-board",
                },
            )
            assert detail.structured_content["open_questions"] == ["Which stages?"]
            await client.call_tool(
                "update_task",
                {
                    "workspace": "my-project",
                    "name": "task-board",
                    "actor": "owner",
                    "open_questions": [],
                    "spec_ready": True,
                    "note": "Research, spec, implementation, review, qa, release, done",
                },
            )
            assigned = await client.call_tool(
                "assign_task",
                {
                    "workspace": "my-project",
                    "name": "task-board",
                    "actor": "owner",
                    "agent": "worker",
                    "stage": "implementation",
                    "instructions": "Build the spec",
                    "idempotency_key": "task-board-implementation-1",
                },
            )
            assert assigned.structured_content["stage"] == "implementation"

    asyncio.run(scenario())
