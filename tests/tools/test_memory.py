import asyncio

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from server import create_server
from services.bus import Bus


def test_memory_mcp_roundtrip_and_contracts(bus: Bus) -> None:
    async def scenario() -> None:
        async with Client(create_server(bus)) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            for name in ("search_memory", "get_memory"):
                assert tools[name].annotations.readOnlyHint
            for name in ("write_memory", "update_memory", "archive_memory", "link_memories"):
                assert tools[name].annotations.idempotentHint
                assert "idempotency_key" in tools[name].inputSchema["required"]
            assert "expected_version" in tools["update_memory"].inputSchema["required"]
            assert tools["write_memory"].inputSchema["properties"]["sources"]["maxItems"] == 20
            assert "scope" in tools["get_memory"].inputSchema["required"]
            arguments = {
                "scope": "shared",
                "actor": "owner",
                "idempotency_key": "decision",
                "title": "Local indexing",
                "content": "Keep embeddings on the local host.",
                "kind": "decision",
                "sources": [{"reference": "conversation:design#local-only"}],
                "tags": ["LOCAL"],
            }
            written = await client.call_tool("write_memory", arguments)
            entry = written.structured_content
            assert entry is not None
            assert entry["version"] == 1
            assert entry["tags"] == ["local"]
            retry = await client.call_tool("write_memory", arguments)
            assert retry.structured_content == entry
            found = await client.call_tool(
                "search_memory", {"scope": "shared", "query": "embeddings"}
            )
            assert found.structured_content is not None
            assert found.structured_content["records"][0]["id"] == entry["id"]
            edit_args = {
                "scope": "shared",
                "memory_id": entry["id"],
                "actor": "owner",
                "idempotency_key": "clarify",
                "expected_version": 1,
                "reason": "Clarify evidence",
                "content": "Load local model files without downloading them.",
                "sources": [
                    {"reference": "file:docs/memory.md", "excerpt": "No automatic downloads."}
                ],
            }
            changed = await client.call_tool("update_memory", edit_args)
            assert changed.structured_content is not None
            assert changed.structured_content["version"] == 2
            with pytest.raises(ToolError, match="changed"):
                await client.call_tool("update_memory", {**edit_args, "idempotency_key": "stale"})
            history = await client.call_tool(
                "get_memory", {"scope": "shared", "memory_id": entry["id"], "section": "history"}
            )
            assert history.structured_content is not None
            assert len(history.structured_content["records"]) == 2
            second = await client.call_tool(
                "write_memory", {**arguments, "idempotency_key": "related", "title": "Model files"}
            )
            assert second.structured_content is not None
            target_id = second.structured_content["id"]
            linked = await client.call_tool(
                "link_memories",
                {
                    "scope": "shared",
                    "source_id": entry["id"],
                    "target_id": target_id,
                    "actor": "owner",
                    "idempotency_key": "link",
                    "source_version": 2,
                    "target_version": 1,
                    "relationship": "depends_on",
                    "reason": "Model requirement",
                },
            )
            assert linked.structured_content is not None
            assert linked.structured_content["source"]["version"] == 3
            archived = await client.call_tool(
                "archive_memory",
                {
                    "scope": "shared",
                    "memory_id": entry["id"],
                    "actor": "owner",
                    "idempotency_key": "archive",
                    "expected_version": 3,
                    "reason": "Replaced",
                },
            )
            assert archived.structured_content is not None
            assert archived.structured_content["status"] == "archived"
            found = await client.call_tool("search_memory", {"scope": "shared"})
            assert found.structured_content is not None
            assert [record["id"] for record in found.structured_content["records"]] == [target_id]

    asyncio.run(scenario())


def test_mcp_requires_explicit_shared_reads_and_validates_evidence(bus: Bus) -> None:
    async def scenario() -> None:
        async with Client(create_server(bus)) as client:
            args = {
                "scope": "shared",
                "actor": "owner",
                "idempotency_key": "shared",
                "title": "A shared decision",
                "content": "A reported claim.",
                "sources": [{"reference": "observation:review"}],
            }
            entry = await client.call_tool("write_memory", args)
            assert entry.structured_content is not None
            with pytest.raises(ToolError, match="requested scope"):
                await client.call_tool(
                    "get_memory",
                    {"scope": "my-project", "memory_id": entry.structured_content["id"]},
                )
            visible = await client.call_tool(
                "get_memory",
                {
                    "scope": "my-project",
                    "memory_id": entry.structured_content["id"],
                    "include_shared": True,
                },
            )
            assert visible.structured_content is not None
            assert visible.structured_content["memory"]["scope"] == "shared"
            with pytest.raises(ToolError):
                await client.call_tool("write_memory", {**args, "sources": []})
            with pytest.raises(ToolError):
                await client.call_tool(
                    "write_memory", {**args, "sources": [{"reference": "test", "unknown": True}]}
                )

    asyncio.run(scenario())
