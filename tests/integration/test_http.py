import asyncio
import http.client
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

from server import create_server
from services.bus import Bus
from tests.paths import PROJECT_ROOT


def test_http_authentication_and_mcp_initialization(bus: Bus) -> None:
    async def scenario() -> None:
        app = create_server(bus, "test-only-token").http_app(path="/mcp", stateless_http=True)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost"
            ) as client:
                body = {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "tmuxbus-test", "version": "1"},
                    },
                }
                headers = {"Accept": "application/json, text/event-stream"}
                missing = await client.post("/mcp", json=body, headers=headers)
                wrong = await client.post(
                    "/mcp", json=body, headers={**headers, "Authorization": "Bearer wrong"}
                )
                accepted = await client.post(
                    "/mcp",
                    json=body,
                    headers={**headers, "Authorization": "Bearer test-only-token"},
                )
                assert missing.status_code == wrong.status_code == 401
                assert accepted.status_code == 200
                assert "tmuxbus" in accepted.text
                assert "TMUXBUS_GUEST=1" in accepted.text
                assert (
                    "environment variables are not automatically visible to the model"
                    in accepted.text
                )
                assert "its environment, cwd, and TMUX_PANE do not identify you" in accepted.text

    asyncio.run(scenario())


def test_http_server_keeps_custom_handlers_during_startup(tmp_path: Path) -> None:
    root = PROJECT_ROOT
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        port = available.getsockname()[1]
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("TMUXBUS_")
    }
    environment.update(
        TMUXBUS_PYTHON=sys.executable,
        TMUXBUS_API_TOKEN="test-only-token",
        LOG_DIR=str(tmp_path / "logs"),
        LOG_LEVEL="INFO",
        LOG_UNIT="tmuxbus",
        ENVIRONMENT="test",
    )
    with (tmp_path / "stderr").open("w+") as errors, (tmp_path / "stdout").open("w+") as output:
        process = subprocess.Popen(
            [
                str(root / "start-mcp.sh"),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--config",
                str(tmp_path / "config.toml"),
                "--state-dir",
                str(tmp_path / "state"),
                "--socket",
                str(tmp_path / "adapters.tmux.sock"),
            ],
            env=environment,
            stdout=output,
            stderr=errors,
        )
        try:
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "logging-test", "version": "1"},
                    },
                }
            )
            deadline = time.monotonic() + 10
            while True:
                assert process.poll() is None, (tmp_path / "stderr").read_text()
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                try:
                    connection.request(
                        "POST",
                        "/mcp",
                        body,
                        {
                            "Content-Type": "application/json",
                            "Accept": "application/json, text/event-stream",
                            "Authorization": "Bearer test-only-token",
                        },
                    )
                    response = connection.getresponse()
                    assert response.status == 200
                    assert "tmuxbus" in response.read().decode()
                    break
                except ConnectionRefusedError:
                    assert time.monotonic() < deadline, (tmp_path / "stderr").read_text()
                    time.sleep(0.05)
                finally:
                    connection.close()
        finally:
            process.terminate()
            process.wait(timeout=10)
    records = [
        json.loads(line) for line in (tmp_path / "logs/tmuxbus.jsonl").read_text().splitlines()
    ]
    modules = {record["module"] for record in records}
    assert any(name.startswith("fastmcp.") for name in modules)
    assert {"uvicorn.access", "uvicorn.error"} <= modules
    assert "[.]" in (tmp_path / "stderr").read_text()
    assert (tmp_path / "stdout").read_text() == ""
